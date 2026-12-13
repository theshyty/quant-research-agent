"""在统一日线账户中比较调仓、离场、仓位与风险配置。仅供已授权的同窗研究。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math

import numpy as np
import pandas as pd

from ...account.simulator import AccountConfig, _exec_price_panel, run_daily_backtest


@dataclass(frozen=True)
class Variant:
    """一组预先锁定的对照条件。比例按小数，期限按交易日，None 表示关闭。"""

    name: str
    top_k: int
    rebalance: int = 1
    gross: float = 1.0
    max_hold: int | None = None
    exit_rank: int | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    trailing: float | None = None
    trend_days: int | None = None
    vol_target: float | None = None
    vol_window: int = 20
    market_drawdown: float | None = None
    reduced_weight: float = 0.5
    inverse_vol: bool = False

    def __post_init__(self):
        for k in ("top_k", "rebalance", "vol_window", "max_hold", "exit_rank", "trend_days"):
            v = getattr(self, k)
            if v is None and k in ("max_hold", "exit_rank", "trend_days"):
                continue
            if type(v) is not int or v < (2 if k in ("vol_window", "trend_days") else 1):
                raise ValueError(f"{k} 交易日数或名次无效")
        if not self.name.strip() or self.exit_rank is not None and self.exit_rank < self.top_k:
            raise ValueError("对照须有名称，退出名次不得小于入选名次")
        for k in (
            "gross",
            "reduced_weight",
            "stop_loss",
            "take_profit",
            "trailing",
            "market_drawdown",
            "vol_target",
        ):
            v = getattr(self, k)
            if v is None and k not in ("gross", "reduced_weight"):
                continue
            if type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1:
                raise ValueError(f"无效比例 {k}")
            if v == 0 and k not in ("gross", "reduced_weight"):
                raise ValueError("触发阈值须为正")


def _controller(panel, benchmark, scores, rule, config):
    prices = panel["adj_close"]
    fill = _exec_price_panel(panel, config.execution_clock) * prices / panel["close"]
    moving = prices.rolling(rule.trend_days).mean() if rule.trend_days else None
    risk = prices.pct_change(fill_method=None).rolling(rule.vol_window).std() if rule.inverse_vol else None
    market_vol = benchmark.pct_change(fill_method=None).rolling(rule.vol_window).std() * math.sqrt(252)
    drawdown = 1 - benchmark / benchmark.cummax()
    trace, pending = [], {}

    def decide(ctx):
        date = ctx["signal_date"]
        i = prices.index.get_loc(date)
        held = ctx["positions"]
        eligible = scores.loc[date]
        ranked = eligible[eligible.index.isin(ctx["buyable_sids"]) & np.isfinite(eligible)].sort_values(
            ascending=False, kind="stable"
        )
        ranks = {sid: k for k, sid in enumerate(ranked.index, 1)}
        for sid in list(pending):
            if sid not in held:
                pending.pop(sid)
        for sid, entry in ctx["entry_dates"].items():
            j = prices.index.get_loc(entry)
            current, start = prices.at[date, sid], fill.at[entry, sid]
            peak = prices[sid].iloc[j : i + 1].max()
            change = current / start - 1 if start > 0 else np.nan
            tests = [
                (rule.max_hold and i - j + 1 >= rule.max_hold, "time"),
                (rule.exit_rank and ranks.get(sid, np.inf) > rule.exit_rank, "rank"),
                (rule.stop_loss and change <= -rule.stop_loss, "stop_loss"),
                (rule.take_profit and change >= rule.take_profit, "take_profit"),
                (rule.trailing and current <= max(start, peak) * (1 - rule.trailing), "trailing"),
                (moving is not None and current < moving.at[date, sid], "trend"),
            ]
            for hit, reason in tests:
                if hit:
                    pending.setdefault(sid, reason)
                    break
        if len(trace) % rule.rebalance == 0:
            # 名次缓冲要在重新选股时保留，否则每次调仓仍会立即卖出跌出前 K 的股票。
            held_over = [s for s in held if s not in pending] if rule.exit_rank else []
            entrants = [
                s for s in ranked.index
                if s not in pending and s not in held_over
                and (moving is None or prices.at[date, s] >= moving.at[date, s])
            ]
            keep = (held_over + entrants)[:rule.top_k]
        else:
            keep = [s for s in held if s not in pending]
        gross = rule.gross
        if rule.vol_target:
            vol = market_vol.at[date]
            gross *= min(1.0, rule.vol_target / vol) if vol > 0 else (1.0 if vol == 0 else 0.0)
        if rule.market_drawdown and drawdown.at[date] >= rule.market_drawdown:
            gross *= rule.reduced_weight
        weights = pd.Series(1.0, index=keep, dtype=float)
        if risk is not None:
            vol = risk.loc[date, keep]
            weights = (1 / vol.where(vol > 0)).fillna(0.0)
        if weights.sum() > 0:
            weights *= gross / weights.sum()
        trace.append(dict(date=date, target=float(weights.sum()), exits=pending.copy()))
        return weights.to_dict()

    return decide, trace


def _after_exit(orders, prices):
    # 只在模拟器返回后核算。减仓、尾部不成熟和缺失不得当成完整退出或零收益。
    holdings, rows = {}, []
    for trade in orders.itertuples():
        sid = trade.sid
        holdings[sid] = holdings.get(sid, 0) + (trade.qty if trade.side == "BUY" else -trade.qty)
        if holdings[sid] == 0:
            i = prices.index.get_loc(trade.trade_date)
            r = None
            if i + 10 < len(prices):
                start, end = prices[sid].iloc[[i, i + 10]]
                if np.isfinite([start, end]).all() and min(start, end) > 0:
                    r = float(end / start - 1)
            rows.append(dict(sid=sid, exit_date=trade.trade_date, post_exit_10d=r))
    return rows


def run_variants(
    panel: dict,
    benchmark: pd.Series,
    scores: pd.DataFrame,
    rules: list[Variant],
    *,
    config: AccountConfig,
    first_trade_date: str,
) -> dict:
    """同一账户逐臂回放。信号只读截至 T 日，T+1 成交，返回净值、成交、拒单及撤离后 10 日表现。"""
    close = panel["close"]
    if not rules or len({r.name for r in rules}) != len(rules):
        raise ValueError("对照组为空或重名")
    if (
        not close.columns.is_unique
        or not benchmark.index.equals(close.index)
        or not close.index.is_unique
        or not close.index.is_monotonic_increasing
        or not np.isfinite(benchmark).all()
        or (benchmark <= 0).any()
        or any(
            not close.index.equals(x.index) or not close.columns.equals(x.columns)
            for x in (scores, panel["adj_close"])
        )
    ):
        raise ValueError("信号、价格或基准的轴或数值无效")
    result = {}
    for rule in rules:
        decide, trace = _controller(panel, benchmark, scores, rule, config)
        account = run_daily_backtest(panel, benchmark, decide, config, first_trade_date=first_trade_date)
        account.update(
            variant=asdict(rule),
            decision_trace=trace,
            post_exit_10d=_after_exit(account["orders_df"], panel["adj_close"]),
        )
        result[rule.name] = account
    return result
