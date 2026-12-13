"""为已裁切的日线表对齐财报生效日和收盘估值。调用者提供交易日历和版本来源。"""

REPORT = tuple(
    (
        "roe_ttm adjusted_roe_ttm roa_ttm roic_ttm gross_margin_ttm net_margin_ttm "
        "revenue_ttm_yoy parent_profit_ttm_yoy adjusted_parent_profit_ttm_yoy "
        "parent_profit_quarter_yoy ocf_to_profit_ttm ocf_to_assets_ttm accruals_to_assets_ttm"
    ).split()
)
CLOSE = tuple("pe_ttm pb_lf ps_ttm pcf_ttm ep_ttm bp_lf dividend_yield_ttm".split())
FIELDS = REPORT + CLOSE

def align_fundamentals(dates, assets, *, reports=None, valuations=None, clock):
    """返回按日期和证券排列的字段面板。财报以首个盘前可用交易日标记，每条是完整版本。"""
    import pandas as pd
    import numpy as np
    from datetime import date

    days, symbols = pd.Index(dates), pd.Index(assets)
    if clock not in {"preopen", "after_close"} or (reports is None and valuations is None):
        raise ValueError("请指定时钟及至少一类输入")
    if (days.empty or symbols.empty or not days.is_unique or not days.is_monotonic_increasing
            or not symbols.is_unique or any(not isinstance(x, str) or not x.strip() for x in symbols)
            or any(not isinstance(x, str) or date.fromisoformat(x).isoformat() != x for x in days)):
        raise ValueError("交易日须规范、唯一且升序，证券须为唯一字符串")
    result = {}
    for table, key, allowed in ((reports, "effective_date", REPORT), (valuations, "date", CLOSE)):
        if table is None:
            continue
        fields = [field for field in allowed if field in table]
        if (not fields or not table.columns.is_unique or not {key, "sid"} <= set(table)
                or set(table) - {key, "sid", *fields} or table.duplicated([key, "sid"]).any()
                or not table[key].isin(days).all() or not table["sid"].isin(symbols).all()):
            raise ValueError(f"请核对 {key}、sid、字段归属、唯一性及授权日期")
        rows = table.reset_index(drop=True)
        if rows.empty:
            for field in fields:
                result[field] = pd.DataFrame(index=days, columns=symbols, dtype=float)
            continue
        # 只延续版本号。更正公告中的空值必须覆盖旧值，不能按字段向前填充。
        positions = (rows[[key, "sid"]].assign(pos=range(len(rows)))
                     .pivot(index=key, columns="sid", values="pos").reindex(index=days, columns=symbols))
        if key == "effective_date":
            positions = positions.ffill()
        elif clock == "preopen":
            positions = positions.shift(1)
        ix = positions.fillna(-1).to_numpy(dtype=int)
        for field in fields:
            values = pd.to_numeric(rows[field], errors="raise").to_numpy(dtype=float, na_value=np.nan)
            if np.isinf(values).any():
                raise ValueError(f"{field} 含无穷值")
            result[field] = pd.DataFrame(np.r_[values, np.nan][ix], index=days, columns=symbols)
    return result
