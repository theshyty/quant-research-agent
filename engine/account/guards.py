from __future__ import annotations
import numpy as np
import pandas as pd


def build_tradable_buy_universe(
    panel: dict[str, pd.DataFrame],
    *,
    min_price: float = 2.0,
    min_adv20: float = 20_000_000.0,
) -> pd.DataFrame:
    """生成 v9 强制双层 ST 防线的【第一层：事前选股买入池掩码】。

    A 级物理铁律（永久保留）：
    1. is_st == True（ST / *ST / 退市整理期，绝对禁止主动买入！）
    2. 非 eligible 或停牌/未交易或存在未决复权

    B 级策略软约束（可通过设 <= 0 在‘纯净裸跑’阶段松绑，不再全局写死）：
    3. min_price > 0 时排除信号日收盘 < min_price（默认 2.0 元）
    4. min_adv20 > 0 时排除过去 20 日均成交额 < min_adv20（默认 2,000 万元）
    """
    is_st = panel["is_st"].fillna(True).astype(bool)
    eligible = panel["eligible"].fillna(False).astype(bool)
    traded = panel["traded"].fillna(False).astype(bool)
    mask = (~is_st) & eligible & traded
    if min_price > 0:
        close = panel["close"].astype(float)
        mask = mask & close.ge(min_price)
    if min_adv20 > 0:
        adv20 = panel["total_turnover"].astype(float).rolling(20, min_periods=10).mean()
        mask = mask & adv20.ge(min_adv20)
    return mask


def assert_no_st_buys(orders_df: pd.DataFrame, is_st_panel: pd.DataFrame) -> dict:
    """买单在信号日和成交日都须有明确状态。无法核验与已确认 ST 分开计数。"""
    if orders_df.empty:
        return {"passed": True, "st_buy_count": 0, "unverified_buy_count": 0}
    side_col = "side" if "side" in orders_df.columns else None
    buys = orders_df[orders_df[side_col].str.upper() == "BUY"] if side_col else orders_df[orders_df["qty"] > 0]
    violations, unverified = [], []
    for _, row in buys.iterrows():
        sid = row.get("sid", row.get("symbol"))
        missing, hits = [], []
        for col in ("signal_date", "trade_date" if "trade_date" in row else "date"):
            day = row.get(col)
            state = None
            if pd.notna(sid) and pd.notna(day) and sid in is_st_panel.columns and day in is_st_panel.index:
                state = is_st_panel.at[day, sid]
            if pd.isna(state) or state not in (0, 1):
                missing.append(col)
            elif state:
                hits.append({"sid": sid, "date": str(day), "col": col})
        if missing:
            unverified.append({"sid": str(sid), "unverified_fields": missing})
        if hits:
            violations.append(hits[0])
    return {
        "passed": not (violations or unverified),
        "st_buy_count": len(violations),
        "unverified_buy_count": len(unverified),
        "sample_violations": violations[:10],
        "sample_unverified": unverified[:10],
    }


def two_bound_nav_summary(
    nav_mark_to_last: pd.Series,
    unquoted_value: pd.Series,
    benchmark: pd.Series,
) -> dict:
    """v9 分级估值与双界收益计算：严禁因 <=2% 退市残渣作废整条净值。"""
    nav_upper = nav_mark_to_last.astype(float)
    unq = unquoted_value.reindex(nav_upper.index).fillna(0.0).astype(float)
    ratio = (unq / nav_upper.replace(0.0, np.nan)).fillna(0.0)
    peak_ratio = float(ratio.max())

    # 保守下界：未报价持仓全部按归零计损
    nav_lower = (nav_upper - unq).clip(lower=1.0)
    bench = benchmark.reindex(nav_upper.index).astype(float)

    if len(nav_upper) < 2:
        raise ValueError("收益区间至少需要期初锚点和一个估值日")
    endpoints = bench.iloc[[0, -1]]
    if not np.isfinite(endpoints).all() or not endpoints.gt(0).all():
        raise ValueError("基准缺少期初锚点或期末的有效点位")
    years = (len(nav_upper) - 1) / 252.0

    def _stats(nav: pd.Series, base_nav0: float) -> dict:
        cagr = float((nav.iloc[-1] / base_nav0) ** (1.0 / years) - 1.0)
        dd = float((nav / nav.cummax() - 1.0).min())
        bench_cagr = float((bench.iloc[-1] / bench.iloc[0]) ** (1.0 / years) - 1.0)
        return {"cagr": round(cagr, 6), "excess_cagr": round(cagr - bench_cagr, 6), "max_dd": round(dd, 6)}

    if peak_ratio <= 0.02:
        tier = "🟢 绿灯(≤2%，净值完全有效)"
    elif peak_ratio <= 0.05:
        tier = "🟡 黄灯(2%–5%，输出双界区间并标黄)"
    else:
        tier = "🔴 红灯(>5%，触发金丝雀熔断)"

    nav0 = float(nav_upper.iloc[0])
    return {
        "valuation_tier": tier,
        "unquoted_peak_ratio": round(peak_ratio, 6),
        "lower_bound_zero_writeoff": _stats(nav_lower, nav0),
        "upper_bound_last_price": _stats(nav_upper, nav0),
    }
