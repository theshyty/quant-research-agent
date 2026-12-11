"""100 万元 Top10 / Top20 集中持仓诊断；不替代历史批次自己的撮合器。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from math import isfinite, sqrt

import numpy as np
import pandas as pd

from engine.account.simulator import AccountConfig, run_daily_backtest

CHECK_WINDOWS = ("full", "test_cont", "test_standalone")
COMPARISON_CONTEXT = ("window_start", "window_end", "account_mode", "anchor_date", "annualization_intervals", "execution_clock_id")


@dataclass(frozen=True)
class SmallAccountPreset:
    name: str
    target_count: int
    max_single_weight: float
    max_industry_weight: float
    buffer_count: int
    initial_cash: float = 1_000_000.0
    min_commission: float = 5.0
    min_order_notional: float = 5_000.0
    cash_reserve_ratio: float = 0.02
    valuation_warn_ratio: float = 0.10
    valuation_halt_ratio: float = 0.15


SMALL_ACCOUNT_PRESETS = {
    preset.name: preset for preset in (
        SmallAccountPreset("Small100W_Top10", 10, 0.15, 0.35, 30),
        SmallAccountPreset("Small100W_Top20", 20, 0.10, 0.30, 60),
    )
}


def build_small_account_config(preset_name: str) -> tuple[AccountConfig, dict]:
    preset = SMALL_ACCOUNT_PRESETS[preset_name]
    config = AccountConfig(
        initial_cash=preset.initial_cash, cash_reserve_ratio=preset.cash_reserve_ratio,
        max_single_weight=preset.max_single_weight, min_commission=preset.min_commission,
        min_order_notional=preset.min_order_notional, main_buy_lot=100, star_buy_lot=200,
        enforce_trade_day_buy_mask=True,
    )
    return config, {
        "target_count": preset.target_count, "buffer_count": preset.buffer_count,
        "max_single_weight": preset.max_single_weight, "max_industry_weight": preset.max_industry_weight,
        "valuation_warn_ratio": preset.valuation_warn_ratio, "valuation_halt_ratio": preset.valuation_halt_ratio,
    }


def concentration_valuation_tier(peak: float) -> str:
    if peak <= 0.05:
        return "low_0_to_5pct"
    if peak <= 0.10:
        return "elevated_5_to_10pct"
    if peak <= 0.15:
        return "high_10_to_15pct"
    return "severe_over_15pct"


def _default_targets(ctx: dict) -> dict[str, float]:
    ranked = ctx["ranked_sids"]
    limit = ctx["constraints"]["target_count"]
    retained = [sid for sid in ranked[:ctx["constraints"]["buffer_count"]] if sid in ctx["positions"]]
    candidates = (sid for sid in ranked if sid in ctx["buyable_sids"])
    selected = list(dict.fromkeys((*retained, *candidates)))[:limit]
    weight = ctx["stock_budget_weight"] / limit
    return dict.fromkeys(selected, weight)


def _window_metrics(account, benchmark_levels, window, start, end, preceding, config, target_count):
    nav = account["nav_df"]
    sample = nav.loc[start:end]
    basis = nav.at[preceding, "nav_upper"] if preceding in nav.index else config.initial_cash
    paths = {bound: np.r_[basis, sample[f"nav_{bound}"]] for bound in ("lower", "upper")}
    years = len(sample) / 252.0
    cagrs = {bound: float((path[-1] / path[0]) ** (1.0 / years) - 1.0) for bound, path in paths.items()}
    lower = paths["lower"]
    returns = lower[1:] / lower[:-1] - 1.0
    volatility = float(returns.std(ddof=1)) if len(returns) > 1 else 0.0
    drawdown = float((lower / np.maximum.accumulate(lower) - 1.0).min())
    orders = account["orders_df"]
    if not orders.empty:
        orders = orders[orders["trade_date"].between(start, end)]
    notionals = orders.groupby("trade_date")["notional"].sum().reindex(sample.index, fill_value=0.0) if not orders.empty else 0.0
    prior = pd.Series(paths["upper"][:-1], index=sample.index)
    turnover = float((notionals / (2.0 * prior)).mean() * 252.0)
    fees = float(orders["fee"].sum()) if not orders.empty else 0.0
    commission_floor = None if orders.empty else float(
        (config.min_commission - orders["notional"] * config.commission_rate).clip(lower=0.0).sum()
    )
    ratio = sample["unquoted_ratio"]
    peak = float(ratio.max())
    metrics = {
        "window_start": start, "window_end": end,
        "account_mode": "standalone" if window == "test_standalone" else "continuous",
        "anchor_date": preceding, "annualization_intervals": len(sample), "execution_clock_id": "account_sim_open_proxy",
        "initial_cash_cny": config.initial_cash, "target_count": target_count,
        "slippage_mult": config.slippage_mult, "valuation_days": len(sample), "st_buys": 0,
        "cagr_lower": cagrs["lower"], "cagr_upper": cagrs["upper"],
        "max_drawdown_lower": drawdown, "sharpe_lower": float(returns.mean() / volatility * sqrt(252)) if volatility else None,
        "calmar_lower": cagrs["lower"] / -drawdown if drawdown < 0 else None,
        "avg_holdings": float(sample["n_positions"].mean()),
        "turnover_ann": turnover, "cost_cny": fees,
        "trade_count": len(orders), "min_commission_increment_cny": commission_floor,
        "min_commission_increment_share_of_fees": commission_floor / fees if fees > 0 else None,
        "unquoted_peak_ratio": peak, "days_over_5pct": int(ratio.gt(0.05).sum()),
        "days_over_10pct": int(ratio.gt(0.10).sum()), "valuation_tier": concentration_valuation_tier(peak),
    }
    for index_code, benchmark in benchmark_levels.items():
        benchmark_cagr = (benchmark.at[end] / benchmark.at[preceding]) ** (1.0 / years) - 1.0
        metrics[f"excess_{index_code.lower()}_lower"] = float(cagrs["lower"] - benchmark_cagr)
    return metrics


MIN_ANNUAL_RETENTION = .70
MAX_SHARPE_DROP = .25
MAX_DRAWDOWN_WIDEN = .05


def _comparison(main: dict, small: dict) -> dict:
    def number(record, key):
        value = record.get(key)
        return value if type(value) in (float, int) and isfinite(value) else None

    def difference(key, *, absolute=False):
        base, check = number(main, key), number(small, key)
        if base is None or check is None:
            return None
        return abs(check) - abs(base) if absolute else check - base

    def retained_ratio(key):
        base, check = number(main, key), number(small, key)
        return check / base if base is not None and base > 0 and check is not None else None

    cagr_keep = retained_ratio("cagr_lower")
    sharpe_change = difference("sharpe_lower")
    drawdown_change = difference("max_drawdown_lower", absolute=True)
    turnover_ratio = retained_ratio("turnover_ann")
    fee_share = number(small, "min_commission_increment_share_of_fees")
    peak = number(small, "unquoted_peak_ratio")
    st_buys = small.get("st_buys")
    st_ok = st_buys == 0 if type(st_buys) is int else None
    checks = [
        None if cagr_keep is None else cagr_keep >= MIN_ANNUAL_RETENTION,
        None if sharpe_change is None else sharpe_change >= -MAX_SHARPE_DROP - 1e-12,
        None if drawdown_change is None else drawdown_change <= MAX_DRAWDOWN_WIDEN + 1e-12,
        None if turnover_ratio is None else turnover_ratio <= 1.50,
        None if fee_share is None else 0 <= fee_share <= 0.20,
        None if peak is None else 0 <= peak <= 0.15,
        st_ok,
    ]
    return {
        "cagr_retention": cagr_keep, "cagr_change": difference("cagr_lower"), "sharpe_change": sharpe_change,
        "drawdown_deepening": drawdown_change, "turnover_increase": None if turnover_ratio is None else turnover_ratio - 1.0,
        "turnover_change": difference("turnover_ann"), "min_commission_increment_share_of_fees": fee_share,
        "unquoted_peak_ratio": peak, "valuation_tier": None if peak is None else concentration_valuation_tier(peak),
        "verdict": "threshold_not_met" if False in checks else "insufficient_evidence" if None in checks else "robust",
    }


def evaluate_small_account_robustness(
    main_metrics: dict, top10_metrics: dict, top20_metrics: dict, *, diagnostic_only: bool = False,
) -> dict:
    """同窗、同下界口径比较；也接受三份单窗指标。指增诊断标记不覆盖数值判定。"""
    single_window = any("cagr_lower" in record for record in (main_metrics, top10_metrics, top20_metrics))
    if single_window:
        main_metrics, top10_metrics, top20_metrics = (
            {"full": record} for record in (main_metrics, top10_metrics, top20_metrics)
        )
    windows = ("full",) if single_window else tuple(
        window for window in CHECK_WINDOWS if window != "test_standalone" or main_metrics.get(window) is not None
    )
    verdicts = {}
    for arm, readings in (("top10", top10_metrics), ("top20", top20_metrics)):
        comparisons = {}
        for window in windows:
            main, small = main_metrics.get(window, {}), readings.get(window, {})
            for key in COMPARISON_CONTEXT:
                if key in main and key in small and main[key] != small[key]:
                    raise ValueError(f"{arm}.{window}.{key} 与主账户不一致")
            comparisons[window] = _comparison(main, small)
        results = {record["verdict"] for record in comparisons.values()}
        verdict = ("threshold_not_met" if "threshold_not_met" in results else
                   "insufficient_evidence" if "insufficient_evidence" in results else "robust")
        verdicts[arm] = {"verdict": verdict, "windows": comparisons}
    passing = tuple(arm for arm, record in verdicts.items() if record["verdict"] == "robust")
    label = {
        ("top10", "top20"): "both_robust", ("top10",): "only_top10_robust", ("top20",): "only_top20_robust",
    }.get(passing)
    if label is None:
        label = "insufficient_evidence" if any(
            record["verdict"] == "insufficient_evidence" for record in verdicts.values()
        ) else "threshold_not_met"
    return {"verdict": label, "diagnostic_only": diagnostic_only, **verdicts}


def run_small_account_suite(
    panel: Mapping[str, pd.DataFrame],
    benchmark: pd.Series | Mapping[str, pd.Series],
    rankings: Mapping[str, Sequence[str]],
    industry: Mapping[str, str] | pd.DataFrame,
    *,
    decide_fn: Callable[[dict], Mapping[str, float]] | None = None,
    full_window: tuple[str, str] | None = None,
    test_window: tuple[str, str] | None = None,
    include_standalone: bool = True,
    main_metrics: dict | None = None,
    diagnostic_only: bool = False,
) -> dict:
    """输入 v9 ISO 交易日、信号日排名和当时可知行业；回调按上下文决定退出/权重，不跨账户保留状态。

    默认等权加名次缓冲。执行日可买性仅在撮合使用；无法卖出的旧仓继续占实际行业和持股额度。
    `full_window` / `test_window` 为估值日（含首尾），面板保留首个执行日前的预热交易日。
    返回可单独写入注册表的小账户证据及原始逐日/逐笔账本。历史撮合、基准和切分必须由原批次适配。
    """
    close = panel["close"]
    dates = close.index
    if len(dates) < 2 or not dates.is_unique or not dates.is_monotonic_increasing or any(
        not isinstance(label, str) or date.fromisoformat(label).isoformat() != label for label in dates
    ):
        raise ValueError("面板需包含有序、唯一 ISO 交易日及首个执行日前的信号日")
    if not close.columns.is_unique or any(not isinstance(sid, str) for sid in close.columns):
        raise ValueError("面板证券代码必须为唯一字符串")
    required_panels = ("close", "open", "high", "low", "is_st", "eligible", "traded", "limit_up", "limit_down", "total_turnover")
    for key in required_panels:
        frame = panel[key]
        if not frame.index.equals(dates) or not frame.columns.equals(close.columns):
            raise ValueError(f"{key} 与 close 面板轴不一致")
    full = full_window or (dates[1], dates[-1])
    test = test_window or full
    if any(day not in dates[1:] for day in (*full, *test)) or not full[0] <= test[0] <= test[1] <= full[1]:
        raise ValueError("估值窗口必须落在可执行交易日，且 Full 覆盖 Test")
    bench_map = {"H00852": benchmark} if isinstance(benchmark, pd.Series) else benchmark
    if "H00852" not in bench_map or set(bench_map) - {"H00852", "H00300"}:
        raise ValueError("基准需提供 H00852，可另外提供 H00300")
    full_anchor = dates[dates.get_loc(full[0]) - 1]
    bench_levels = {}
    for code, series in bench_map.items():
        values = series.reindex(dates[dates.slice_indexer(full_anchor, full[1])]).astype(float)
        if not np.isfinite(values).all() or not values.gt(0).all():
            raise ValueError(f"{code} 缺少估值窗口或前一日的有效基准点位")
        bench_levels[code] = values

    def group(sid, signal_day):
        label = industry.at[signal_day, sid] if isinstance(industry, pd.DataFrame) else industry.get(sid)
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"{signal_day} {sid} 缺少事前行业，不能验证行业上限")
        return label

    def replay(config, constraints, mode, bounds):
        def target_weights(ctx):
            signal_day = ctx["signal_date"]
            ranked = tuple(rankings[signal_day])
            if len(set(ranked)) != len(ranked) or any(sid not in close.columns for sid in ranked):
                raise ValueError(f"{signal_day} 排名含重复项或未知证券")
            intent = (decide_fn or _default_targets)({
                **ctx, "ranked_sids": ranked, "constraints": constraints.copy(), "account_mode": mode,
                "stock_budget_weight": 1.0 - config.cash_reserve_ratio,
            })
            seen_weights = {}
            targets = {}
            for sid, weight in intent.items():
                if not isfinite(weight) or weight < 0:
                    raise ValueError(f"{signal_day} {sid} 目标权重须有限且非负")
                if not weight or (sid not in ctx["buyable_sids"] and sid not in ctx["positions"]):
                    continue
                label = group(sid, signal_day)
                room = constraints["max_industry_weight"] - seen_weights.get(label, 0.0)
                allowed = min(weight, room, config.max_single_weight)
                if allowed > 0:
                    targets[sid] = allowed
                    seen_weights[label] = seen_weights.get(label, 0.0) + allowed
                if len(targets) == constraints["target_count"]:
                    break
            return targets

        def limit_buy(ctx):
            sid, signal_day = ctx["sid"], ctx["signal_date"]
            positions = ctx["position_values"]
            if sid not in positions and len(positions) >= constraints["target_count"]:
                return 0.0
            label = group(sid, signal_day)
            used = sum(value for held, value in positions.items() if group(held, signal_day) == label)
            room = ctx["equity_est"] * constraints["max_industry_weight"] - used
            return max(0.0, room)

        clipped_panel = {key: panel[key].loc[:bounds[1]] for key in required_panels}
        account = run_daily_backtest(
            clipped_panel, bench_levels["H00852"], target_weights, config,
            first_trade_date=bounds[0], buy_notional_limit=limit_buy,
        )
        nav = account["nav_df"]
        nav["nav_upper"] = nav["nav"]
        nav["nav_lower"] = (nav["nav_upper"] - nav["unquoted_value"]).clip(lower=1.0)
        nav["unquoted_ratio"] = nav["unquoted_value"] / nav["nav_upper"]
        return account

    evidence = {"status": "completed", "diagnostic_only": diagnostic_only}
    ledgers = {}
    for arm, preset_name in (("top10", "Small100W_Top10"), ("top20", "Small100W_Top20")):
        config, constraints = build_small_account_config(preset_name)
        continuous = replay(config, constraints, "continuous", full)
        ledgers[arm] = {"continuous": continuous}
        windows = {"full": (continuous, full), "test_cont": (continuous, test)}
        if include_standalone:
            standalone = replay(config, constraints, "standalone", test)
            ledgers[arm]["standalone"] = standalone
            windows["test_standalone"] = (standalone, test)
        evidence[arm] = {
            name: _window_metrics(ledger, bench_levels, name, *bounds, dates[dates.get_loc(bounds[0]) - 1], config,
                                  constraints["target_count"])
            for name, (ledger, bounds) in windows.items()
        }
        for ledger in ledgers[arm].values():
            peak = float(ledger["nav_df"]["unquoted_ratio"].max())
            ledger["valuation"]["valuation_tier"] = concentration_valuation_tier(peak)
    evidence["robustness"] = evaluate_small_account_robustness(
        main_metrics or {}, evidence["top10"], evidence["top20"], diagnostic_only=diagnostic_only,
    )
    return {"small_account_100w": evidence, "ledgers": ledgers}
