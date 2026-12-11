"""v9 自包含 A 股日线连续账户回测引擎（内置双层 ST 硬防线 + 分级双界估值，零旧版本依赖）。"""

from __future__ import annotations

from dataclasses import dataclass
from math import floor
from typing import Callable

import numpy as np
import pandas as pd

from engine.account.guards import build_tradable_buy_universe, assert_no_st_buys, two_bound_nav_summary


@dataclass(frozen=True)
class AccountConfig:
    initial_cash: float = 10_000_000.0
    cash_reserve_ratio: float = 0.02
    max_single_weight: float | None = 0.05
    commission_rate: float = 0.00025
    min_commission: float = 5.0
    slippage_mult: float = 1.0
    max_adv_participation: float = 0.05
    min_buy_price: float = 2.0
    min_buy_adv20: float = 20_000_000.0
    min_order_notional: float = 20_000.0
    main_buy_lot: int = 100
    star_buy_lot: int | None = None
    enforce_trade_day_buy_mask: bool = False
    execution_clock: str = "open"  # "open" (Clock A) | "vwap" (Clock B) | "close" (Clock C)

    @classmethod
    def pure_alpha(cls, **overrides) -> "AccountConfig":
        """第一步‘纯净裸跑’预设：仅保留 A 级交易所物理铁律，松绑单票上限/股价/成交额硬门槛。"""
        base = dict(
            max_single_weight=None,
            min_buy_price=0.0,
            min_buy_adv20=0.0,
            execution_clock="vwap",
        )
        base.update(overrides)
        return cls(**base)


def _stamp_duty_rate(trade_date: str) -> float:
    return 0.0005 if trade_date >= "2023-08-28" else 0.0010


def _transfer_fee_rate(trade_date: str) -> float:
    return 0.00001 if trade_date >= "2022-04-29" else 0.00002


def _buy_lot_shares(sid: str, raw_shares: float, config: AccountConfig = AccountConfig()) -> int:
    if raw_shares <= 0:
        return 0
    if sid.startswith("688") or (config.star_buy_lot is not None and sid.startswith("689")):
        if config.star_buy_lot is None:
            return floor(raw_shares) if raw_shares >= 200 else 0
        lot = config.star_buy_lot
    else:
        lot = config.main_buy_lot
    return floor(raw_shares / lot) * lot


def _impact_bps(notional: float, window_vol_cny: float, slippage_mult: float) -> float:
    if window_vol_cny <= 0:
        return 5.0 * slippage_mult
    p = min(1.0, notional / window_vol_cny)
    u = min(1.0, max(0.0, (p - 0.01) / 0.04))
    slip = (1.0 + u) * slippage_mult
    impact = 3.0 * u
    return slip + impact


def _limit_hit_panel(panel: dict[str, pd.DataFrame], side: str) -> pd.DataFrame:
    """兼容布尔涨跌停掩码与数值涨跌停价矩阵（同时支持 RV-20261203 与 2016–2022 历史库）。"""
    hit_key = f"{side}_hit"
    if hit_key in panel:
        return panel[hit_key].fillna(False).astype(bool)
    raw = panel[side]
    if all(pd.api.types.is_bool_dtype(dt) or dt == object for dt in raw.dtypes):
        vals = raw.dropna(how="all")
        if vals.empty or pd.api.types.is_bool_dtype(raw.dtypes.iloc[0]):
            return raw.fillna(False).astype(bool)
    num = raw.astype(float)
    # 若矩阵只含 0/1（旧布尔编码转浮点），直接按布尔处理；否则按真实涨跌停价格比对
    finite_vals = num.to_numpy()
    finite_vals = finite_vals[np.isfinite(finite_vals)]
    if finite_vals.size > 0 and np.all((finite_vals == 0.0) | (finite_vals == 1.0)):
        return num.fillna(0.0).astype(bool)
    close_px = panel["close"].astype(float)
    if side == "limit_up":
        return (num.gt(0.0) & (close_px >= num - 0.005)).fillna(False)
    return (num.gt(0.0) & (close_px <= num + 0.005)).fillna(False)


def _exec_price_panel(panel: dict[str, pd.DataFrame], clock: str) -> pd.DataFrame:
    if clock == "open":
        return panel["open"].astype(float)
    if clock == "vwap":
        if "avg_price" in panel:
            return panel["avg_price"].astype(float).combine_first(panel["open"].astype(float))
        return panel["open"].astype(float)
    if clock == "close":
        return panel["close"].astype(float)
    raise ValueError(f"不支持的撮合时钟 execution_clock={clock}，可选 'open'/'vwap'/'close'")


def run_daily_backtest(
    panel: dict[str, pd.DataFrame],
    benchmark: pd.Series,
    decide_fn: Callable[[dict], dict[str, float]],
    config: AccountConfig = AccountConfig(),
    *,
    first_trade_date: str | None = None,
    buy_notional_limit: Callable[[dict], float] | None = None,
) -> dict:
    """运行连续日线真实账户回测。

    decide_fn(ctx) 在每个信号日 T 收盘后调用，接收：
      - signal_date, trade_date, cash, positions(dict[sid->shares]),
        entry_dates(dict[sid->str]), buyable_sids(set[str]), equity_est(float)
    返回目标权重 dict[sid -> target_weight]（仅针对非 ST 可买股；持仓转 ST 由引擎硬接管最高优先级清仓）。
    first_trade_date 可保留盘前历史供滚动计算，不从该日期前继承持仓。
    buy_notional_limit 仅在撮合阶段调用，以卖出后实际余仓（含不可卖旧仓）约束买单金额。
    """
    dates = list(panel["close"].index)
    first_idx = 1 if first_trade_date is None else dates.index(first_trade_date)
    if not 1 <= first_idx < len(dates):
        raise ValueError("首个执行日必须有前一交易日供生成信号")
    buy_universe = build_tradable_buy_universe(
        panel, min_price=config.min_buy_price, min_adv20=config.min_buy_adv20
    )
    is_st = panel["is_st"].fillna(True).astype(bool)
    traded = panel["traded"].fillna(False).astype(bool)
    open_px = _exec_price_panel(panel, config.execution_clock)
    high_px = panel["high"].astype(float)
    low_px = panel["low"].astype(float)
    close_px = panel["close"].astype(float)
    limit_up = _limit_hit_panel(panel, "limit_up")
    limit_down = _limit_hit_panel(panel, "limit_down")
    adv20 = panel["total_turnover"].astype(float).rolling(20, min_periods=10).mean()

    cash = float(config.initial_cash)
    positions: dict[str, int] = {}
    sellable: dict[str, int] = {}
    entry_dates: dict[str, str] = {}
    last_known_px: dict[str, float] = {}
    pending_st_exits: set[str] = set()

    nav_rows = []
    order_rows = []
    total_fees = 0.0
    total_turnover = 0.0

    for idx in range(first_idx - 1, len(dates) - 1):
        sig_d = dates[idx]
        trd_d = dates[idx + 1]

        # 更新上一已知有效收盘价
        c_row = close_px.loc[sig_d]
        for sid in positions:
            v = c_row.get(sid, np.nan)
            if np.isfinite(v) and v > 0 and (not config.enforce_trade_day_buy_mask or traded.at[sig_d, sid]):
                last_known_px[sid] = float(v)

        equity_est = cash + sum(positions[s] * last_known_px.get(s, 0.0) for s in positions)
        buyable_today = set(buy_universe.columns[buy_universe.loc[sig_d].to_numpy()])

        # T+1 可卖股数解锁
        for s, sh in positions.items():
            sellable[s] = sh

        # 调用策略决策函数
        raw_targets = decide_fn({
            "signal_date": sig_d,
            "trade_date": trd_d,
            "cash": cash,
            "positions": dict(positions),
            "entry_dates": dict(entry_dates),
            "buyable_sids": buyable_today,
            "equity_est": equity_est,
        }) or {}

        # === 双层 ST 硬防线 ===
        # 第一层：目标买入池 100% 剔除信号日或执行日 ST 股
        clean_targets: dict[str, float] = {}
        for sid, w in raw_targets.items():
            if w <= 0:
                continue
            if sid not in buyable_today and not (config.enforce_trade_day_buy_mask and sid in positions):
                continue
            if bool(is_st.at[sig_d, sid]) or bool(is_st.at[trd_d, sid]):
                continue
            w_val = float(w)
            if config.max_single_weight is not None:
                w_val = min(w_val, config.max_single_weight)
            clean_targets[sid] = w_val

        # 归一化不超过 (1 - cash_reserve_ratio)
        w_sum = sum(clean_targets.values())
        max_stock_w = 1.0 - config.cash_reserve_ratio
        if w_sum > max_stock_w and w_sum > 0:
            scale = max_stock_w / w_sum
            clean_targets = {s: w * scale for s, w in clean_targets.items()}

        # 第二层：持仓突转 ST 强制最高优先级清仓（强制目标权重=0）
        forced_st_exits = {
            s for s in list(positions)
            if bool(is_st.at[sig_d, s]) or bool(is_st.at[trd_d, s])
        }
        if config.enforce_trade_day_buy_mask:
            pending_st_exits.update(forced_st_exits)
            forced_st_exits = pending_st_exits.copy()
        for s in forced_st_exits:
            clean_targets.pop(s, None)

        # === 执行卖出（先 ST 强制清仓，再常规减仓/清仓） ===
        sell_list = sorted(forced_st_exits) + [s for s in sorted(positions) if s not in forced_st_exits]
        for sid in sell_list:
            cur_sh = positions.get(sid, 0)
            avail_sh = sellable.get(sid, 0)
            if cur_sh <= 0 or avail_sh <= 0:
                continue
            if not bool(traded.at[trd_d, sid]):
                continue
            opx = float(open_px.at[trd_d, sid])
            cpx = float(close_px.at[trd_d, sid])
            hpx = float(high_px.at[trd_d, sid])
            lpx = float(low_px.at[trd_d, sid])
            is_ld = bool(limit_down.at[trd_d, sid])

            # 缺开盘价但当日正常交易时，保守回退至收盘价退出，防止锁死成僵尸股
            exec_px = opx if (np.isfinite(opx) and opx > 0) else cpx
            if not (np.isfinite(exec_px) and exec_px > 0):
                continue

            # 若一字跌停封死（high == low 且跌停），无法卖出；若盘中开板（high > low），允许 ST/常规退出
            sealed_down = is_ld and np.isfinite(hpx) and np.isfinite(lpx) and (hpx <= lpx * 1.0001)
            if sealed_down:
                continue

            tgt_w = clean_targets.get(sid, 0.0)
            tgt_sh = 0 if sid in forced_st_exits or tgt_w <= 0 else int(floor((equity_est * tgt_w) / exec_px))
            sell_sh = min(avail_sh, max(0, cur_sh - tgt_sh))
            if sell_sh <= 0:
                continue

            win_vol = float(adv20.at[sig_d, sid]) * 0.10 if np.isfinite(adv20.at[sig_d, sid]) else 1e7
            max_sh = int(floor((win_vol * config.max_adv_participation) / exec_px))
            if sid not in forced_st_exits and max_sh > 0:
                sell_sh = min(sell_sh, max_sh)
            if sell_sh <= 0:
                continue

            notional = sell_sh * exec_px
            if sid not in forced_st_exits and tgt_sh > 0 and notional < config.min_order_notional:
                continue

            comm = max(config.min_commission, notional * config.commission_rate)
            duty = notional * _stamp_duty_rate(trd_d)
            xfer = notional * _transfer_fee_rate(trd_d)
            imp = notional * _impact_bps(notional, win_vol, config.slippage_mult) / 10_000.0
            fee = comm + duty + xfer + imp

            cash += notional - fee
            total_fees += fee
            total_turnover += notional
            positions[sid] -= sell_sh
            sellable[sid] -= sell_sh
            if positions[sid] <= 0:
                positions.pop(sid, None)
                sellable.pop(sid, None)
                entry_dates.pop(sid, None)
                pending_st_exits.discard(sid)
            order_rows.append({
                "signal_date": sig_d, "trade_date": trd_d, "sid": sid, "side": "SELL",
                "qty": sell_sh, "price": exec_px, "notional": notional, "fee": fee, "commission": comm,
                "reason": "ST_FORCE_EXIT" if sid in forced_st_exits else "REBALANCE",
            })

        # === 执行买入（仅允许非 ST 可买池，严禁使用未到账违规超买） ===
        buy_budget = max(0.0, cash - equity_est * config.cash_reserve_ratio)
        for sid, tgt_w in sorted(clean_targets.items(), key=lambda kv: -kv[1]):
            if buy_budget < config.min_order_notional:
                break
            if not bool(traded.at[trd_d, sid]):
                continue
            if bool(is_st.at[trd_d, sid]):
                continue
            if config.enforce_trade_day_buy_mask and (sid not in buyable_today or not buy_universe.at[trd_d, sid]):
                continue
            opx = float(open_px.at[trd_d, sid])
            hpx = float(high_px.at[trd_d, sid])
            lpx = float(low_px.at[trd_d, sid])
            if not (np.isfinite(opx) and opx > 0):
                continue
            sealed_up = bool(limit_up.at[trd_d, sid]) and np.isfinite(hpx) and np.isfinite(lpx) and (hpx <= lpx * 1.0001)
            if sealed_up:
                continue

            cur_val = positions.get(sid, 0) * opx
            need_val = equity_est * tgt_w - cur_val
            if need_val < config.min_order_notional:
                continue

            win_vol = float(adv20.at[sig_d, sid]) * 0.10 if np.isfinite(adv20.at[sig_d, sid]) else 1e7
            cap_val = win_vol * config.max_adv_participation
            alloc_val = min(need_val, buy_budget, cap_val)
            if buy_notional_limit is not None:
                position_values = {}
                for held_sid, shares in positions.items():
                    mark = open_px.at[trd_d, held_sid]
                    if not (traded.at[trd_d, held_sid] and np.isfinite(mark) and mark > 0):
                        mark = last_known_px[held_sid]
                    position_values[held_sid] = shares * mark
                alloc_val = min(alloc_val, buy_notional_limit({
                    "signal_date": sig_d, "trade_date": trd_d, "sid": sid,
                    "position_values": position_values, "equity_est": equity_est,
                }))
            buy_sh = _buy_lot_shares(sid, alloc_val / (opx * 1.002), config)
            if buy_sh <= 0:
                continue

            notional = buy_sh * opx
            if notional < config.min_order_notional:
                continue
            comm = max(config.min_commission, notional * config.commission_rate)
            xfer = notional * _transfer_fee_rate(trd_d)
            imp = notional * _impact_bps(notional, win_vol, config.slippage_mult) / 10_000.0
            fee = comm + xfer + imp
            if notional + fee > (buy_budget if config.enforce_trade_day_buy_mask else cash):
                continue

            cash -= notional + fee
            buy_budget -= notional + fee
            total_fees += fee
            total_turnover += notional
            if sid not in positions:
                entry_dates[sid] = trd_d
            positions[sid] = positions.get(sid, 0) + buy_sh
            last_known_px[sid] = opx
            order_rows.append({
                "signal_date": sig_d, "trade_date": trd_d, "sid": sid, "side": "BUY",
                "qty": buy_sh, "price": opx, "notional": notional, "fee": fee, "commission": comm, "reason": "SIGNAL_BUY",
            })

        # === 日终估值（区分有报价市值 vs 未报价暂估市值） ===
        quoted_val = 0.0
        unquoted_val = 0.0
        c_trd = close_px.loc[trd_d]
        for sid, sh in positions.items():
            px = float(c_trd.get(sid, np.nan))
            if np.isfinite(px) and px > 0 and bool(traded.at[trd_d, sid]):
                last_known_px[sid] = px
                quoted_val += sh * px
            else:
                unquoted_val += sh * last_known_px.get(sid, 0.0)

        nav_rows.append({
            "date": trd_d,
            "cash": cash,
            "quoted_value": quoted_val,
            "unquoted_value": unquoted_val,
            "nav": cash + quoted_val + unquoted_val,
            "n_positions": len(positions),
        })

    nav_df = pd.DataFrame(nav_rows).set_index("date")
    orders_df = pd.DataFrame(order_rows)
    st_check = assert_no_st_buys(orders_df, is_st)
    if not st_check["passed"]:
        raise AssertionError(f"双层 ST 防线被击穿：{st_check}")

    val_summary = two_bound_nav_summary(nav_df["nav"], nav_df["unquoted_value"], benchmark)
    years = max((len(nav_df) - 1) / 252.0, 1e-6)
    avg_nav = float(nav_df["nav"].mean())
    ann_one_way_turnover = (total_turnover / (2.0 * max(avg_nav, 1.0))) / years

    return {
        "nav_df": nav_df,
        "orders_df": orders_df,
        "st_buy_check": st_check,
        "valuation": val_summary,
        "total_fees_cny": round(total_fees, 2),
        "ann_one_way_turnover": round(ann_one_way_turnover, 2),
        "median_positions": float(nav_df["n_positions"].median()),
        "max_positions": int(nav_df["n_positions"].max()),
    }
