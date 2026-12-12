"""纯输入的盘前资格、双日 ST 证据与双界估值；不读取私有行情。"""
from __future__ import annotations

import numpy as np
import pandas as pd


def build_tradable_buy_universe(
    panel: dict[str, pd.DataFrame],
    *,
    min_price: float = 0.0,
    min_adv20: float = 0.0,
) -> pd.DataFrame:
    """事前仅允许已确认非 ST、具备资格且有交易的股票。价格和成交额软筛显式传正值才启用。"""
    if not np.isfinite([min_price, min_adv20]).all():
        raise ValueError("价格和成交额筛选值须为有限数")
    mask = (panel["is_st"].eq(0) & panel["eligible"].eq(1) & panel["traded"].eq(1)).fillna(False)
    if min_price > 0:
        close = panel["close"].astype(float)
        mask = mask & close.ge(min_price)
    if min_adv20 > 0:
        adv20 = panel["total_turnover"].astype(float).rolling(20, min_periods=10).mean()
        mask = mask & adv20.ge(min_adv20)
    return mask


def _buy_rows(orders: pd.DataFrame) -> pd.DataFrame:
    """账户两侧成交量均为正。仅在无 side 的旧格式中用数量符号推断方向。"""
    if not orders.columns.is_unique or not {"side", "qty"}.intersection(orders.columns):
        raise ValueError("成交记录须有明确方向且列名唯一")
    if "qty" in orders:
        qty = pd.to_numeric(orders["qty"], errors="coerce")
        if (pd.api.types.is_bool_dtype(qty) or qty.isna().any()
                or not np.isfinite(qty).all() or (qty % 1 != 0).any()):
            raise ValueError("qty 须为有限整数")
        if "status" in orders:
            status = orders["status"].astype("string").str.strip().str.lower()
            if ((status.isin(["filled", "partial"]) & qty.eq(0))
                    | (status.eq("unfilled") & qty.ne(0))).any():
                raise ValueError("成交状态与 qty 矛盾")
        if "side" not in orders:
            return orders.loc[qty > 0]
    side = orders["side"].astype("string").str.strip().str.upper()
    if not side.isin(["BUY", "SELL"]).all():
        raise ValueError("side 须为 BUY 或 SELL")
    buy = side.eq("BUY")
    if "qty" in orders:
        if (buy & qty.lt(0)).any():
            raise ValueError("BUY 与负数 qty 矛盾")
        buy &= qty.gt(0)
    return orders.loc[buy]


def _days(values, field: str) -> pd.DatetimeIndex:
    days = pd.DatetimeIndex(pd.to_datetime(values, format="%Y-%m-%d", errors="coerce"))
    if days.hasnans or days.tz is not None or not days.equals(days.normalize()):
        raise ValueError(f"{field} 缺失或不是有效交易日日期")
    return days


def _assert_no_st_buys(orders_df: pd.DataFrame, is_st_panel: pd.DataFrame) -> dict:
    """逐笔核对买入双日。证据缺失或冲突抛错，已证实的违规按买入笔数计。"""
    if not len(orders_df):
        return {"passed": True, "st_buy_count": 0}
    buys = _buy_rows(orders_df)
    if not len(buys):
        return {"passed": True, "st_buy_count": 0, "sample_violations": []}
    asset_col = "sid" if "sid" in buys else "symbol"
    trade_col = "trade_date" if "trade_date" in buys else "date"
    if not {asset_col, "signal_date", trade_col}.issubset(buys):
        raise ValueError("买入记录缺少证券、信号日或成交日")
    assets = buys[asset_col]
    if assets.isna().any() or assets.astype(str).str.strip().eq("").any():
        raise ValueError("买入证券为空")
    if asset_col == "sid" and "symbol" in buys and not assets.eq(buys["symbol"]).fillna(False).all():
        raise ValueError("sid 与 symbol 矛盾")
    signals = _days(buys["signal_date"], "signal_date")
    trades = _days(buys[trade_col], trade_col)
    if "date" in buys and trade_col != "date" and not trades.equals(_days(buys["date"], "date")):
        raise ValueError("trade_date 与 date 矛盾")
    if not (signals < trades).all():
        raise ValueError("买入信号日须早于成交日")

    calendar = _days(is_st_panel.index, "ST 面板日期")
    if not calendar.is_unique or not is_st_panel.columns.is_unique:
        raise ValueError("ST 面板日期或证券重复")
    cols = is_st_panel.columns.get_indexer(assets)
    if (cols < 0).any():
        raise ValueError("ST 面板未覆盖买入证券")
    flags = is_st_panel.to_numpy(copy=False)
    blocked = np.zeros(len(buys), dtype=bool)
    violations = []
    for field, days in (("signal_date", signals), (trade_col, trades)):
        rows = calendar.get_indexer(days)
        if (rows < 0).any():
            raise ValueError(f"ST 面板未覆盖 {field}")
        values = pd.Series(flags[rows, cols])
        if not values.isin([0, 1]).all():
            raise ValueError(f"{field} 的 ST 状态缺失或不是 0/1")
        hit = values.to_numpy(dtype=bool)
        for i in np.flatnonzero(hit & ~blocked)[:10 - len(violations)]:
            violations.append({"sid": assets.iloc[i], "date": days[i].date().isoformat(), "col": field})
        blocked |= hit
    return {
        "passed": not blocked.any(),
        "st_buy_count": int(blocked.sum()),
        "sample_violations": violations,
    }


def assert_no_st_buys(orders_df: pd.DataFrame, is_st_panel: pd.DataFrame) -> dict:
    """保留公开版的缺证计数接口，按现行规则拒绝矛盾日期、方向、数量与状态。"""
    try:
        return {**_assert_no_st_buys(orders_df, is_st_panel), "unverified_buy_count": 0}
    except (ValueError, TypeError) as exc:
        try:
            count = len(_buy_rows(orders_df))
        except (ValueError, TypeError):
            count = len(orders_df)
        return {"passed": False, "st_buy_count": 0, "unverified_buy_count": count,
                "sample_violations": [], "sample_unverified": [{"reason": str(exc)}]}



def two_bound_nav_summary(
    nav_mark_to_last: pd.Series,
    unquoted_value: pd.Series,
    benchmark: pd.Series,
) -> dict:
    """v9 分级估值与双界收益计算：严禁因 <=2% 退市残渣作废整条净值。"""
    nav_upper = nav_mark_to_last.astype(float)
    days = nav_upper.index
    if (len(days) < 2 or days.hasnans or not days.is_monotonic_increasing or not days.is_unique
            or not unquoted_value.index.is_unique or not benchmark.index.is_unique):
        raise ValueError("估值日须唯一、非空且按先后排列")
    # 竞价账户的权益序列以纯现金本金开头，未报价明细从首个实际估值日开始。
    # 只识别恰好少一个前置锚点的格式，缺任一估值日均不能补零。
    if len(days) > 1 and unquoted_value.index.equals(days[1:]):
        unquoted_value = pd.concat([pd.Series([0.], index=days[:1]), unquoted_value])
    unq = unquoted_value.reindex(days).astype(float)
    bench = benchmark.reindex(days).astype(float)
    if (not np.isfinite([nav_upper, unq, bench]).all() or (nav_upper <= 0).any()
            or (bench <= 0).any() or (unq < 0).any() or (unq > nav_upper).any()):
        raise ValueError("账户权益、未报价市值或基准缺失或越界")
    peak_ratio = float((unq / nav_upper).max())
    nav_lower = nav_upper - unq

    years = max((len(nav_upper) - 1) / 252.0, 1e-6)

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
