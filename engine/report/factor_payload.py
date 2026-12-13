"""从原版因子报表提取的五表载荷；仅把输入、动态窗口与缺项处理参数化。"""

import json
import math
from pathlib import Path

from .factor_usage import USAGE_LABELS, USAGES, resolve_usage, usage_profile


def clean_json(value):
    if isinstance(value, dict):
        return {str(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(v) for v in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "tolist"):
        return clean_json(value.tolist())
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def write_json(path, value):
    Path(path).write_text(json.dumps(clean_json(value), ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def write_pool(path, pool, *, view_version, bucket="all", status="active", max_corr=.50, top_k=None, usage=None):
    usage = resolve_usage(usage, bucket)
    if any(r["usage"] != usage or usage not in r["allowed_uses"] or usage in r["forbidden_uses"] for r in pool):
        raise ValueError("推荐池条目与导出用途冲突")
    if any(r["suggested_weight"] and usage != "linear" and
           (usage != "conditional" or r.get("gate_state") != "ON") for r in pool):
        raise ValueError("非排序因子及未开启的条件因子权重必须为零")
    policy = {
        "linear": "组内综合分归一，权重只用于对齐方向后的线性排序",
        "conditional": "仅在明确开启的体制内归一，关闭和未知均为零",
    }.get(usage, "专用候选清单，线性权重全部为零")
    write_json(path, {"view_version": view_version, "bucket": bucket, "status": status,
                      "usage": usage, "usage_label": USAGE_LABELS[usage],
                      "max_abs_pair_corr_strict": max_corr, "requested_top_k": top_k, "actual_count": len(pool),
                      "weight_policy": policy, "selection_is_out_of_sample": False,
                      "factors": pool})


def report_catalog(catalog, pools):
    """离线看板和 Excel 用同一份有效分桶、用途与各池结果，保留历史目录原值。"""
    by_role = {role: {item["factor_id"]: item for item in members} for role, members in pools.items()}
    rows = []
    from ..factors.signals.periods import classify
    items = [dict(item) for item in catalog["factors"]]
    classify(items)
    for original, stored in zip(catalog["factors"], items, strict=True):
        fid = stored["factor_id"]
        row = {**stored, "registered_bucket": original["strategy_bucket"], **usage_profile(stored)}
        row["selected_uses"] = [role for role in USAGES if fid in by_role[role]]
        row["linear_weight"] = by_role["linear"].get(fid, {}).get("suggested_weight", 0.)
        row["gate_state"] = by_role["conditional"].get(fid, {}).get("gate_state")
        for field in ("allowed_uses", "forbidden_uses", "selected_uses"):
            row[field + "_label"] = "、".join(USAGE_LABELS[key] for key in row[field]) or "—"
        row["approved_horizons_label"] = "/".join(f"H{x}" for x in row["approved_horizons"]) or "—"
        rows.append(row)
    return {**catalog, "factors": rows}


def excel_payload(catalog, monthly, clusters, pool):
    rows = sorted(catalog["factors"], key=lambda r: (r.get("composite_score") is None, -(r.get("composite_score") or 0), r["factor_id"]))
    columns = [
        ("中文名", "cn_name", "text", 34), ("因子ID", "factor_id", "text", 34),
        ("状态灯", "lifecycle_status", "text", 20), ("策略分桶", "strategy_bucket", "text", 28),
        ("RankIC_IR（年化）", "rank_ic_ir", "0.00", 18),
        ("最高组相对声明基准年化超额", "g10_ann_excess_h00852", "0.0%", 25),
        ("近12月RankIC", "recent_12m_rank_ic", "0.0000", 18),
        ("最大核心相关性", "max_corr_with_core", "0.00", 18),
        ("动态簇", "cluster_id", "text", 12), ("簇代表", "is_cluster_rep", "text", 12),
        ("一句话逻辑", "logic_1line", "text", 62), ("多标签", "tags", "text", 34),
        ("来源层", "source_tier", "text", 18), ("父因子", "parents", "text", 35),
        ("变换类型", "transform_type", "text", 20), ("公式", "formula", "text", 65),
        ("方向", "direction", "0", 10), ("IC均值", "ic_mean", "0.0000", 14),
        ("RankIC均值", "rank_ic_mean", "0.0000", 16), ("IC_IR（年化）", "ic_ir", "0.00", 16),
        ("IC_t值（NW修正）", "ic_tstat", "0.00", 20), ("RankIC_t值（NW修正）", "rank_ic_tstat", "0.00", 22),
        ("逐月RankIC胜率", "monthly_ic_win_rate", "0.0%", 18),
        ("近12月RankIC_IR", "recent_12m_rank_ic_ir", "0.00", 20),
        ("近6月RankIC", "recent_6m_rank_ic", "0.0000", 18),
        ("近12月多头超额", "recent_12m_g10_excess", "0.0%", 20),
        ("近12月RankIC月胜率", "recent_12m_month_win_rate", "0.0%", 22),
        ("最高组超额夏普（持有期调整）", "g10_excess_sharpe", "0.00", 26),
        ("最高组年化毛收益", "g10_ann_return", "0.0%", 20),
        ("分组单调性", "group_monotonicity", "0.00", 18), ("多头贡献（声明基准口径）", "long_side_share", "0.0%", 26),
        ("诊断峰值H", "best_horizon", "0", 15), ("半衰期（交易日）", "half_life_days", "0.0", 21),
        ("半衰期右删失（所给网格）", "half_life_right_censored", "text", 24),
        ("日度截面自相关", "autocorr_1d", "0.00", 20), ("日均信号覆盖率", "avg_coverage", "0.0%", 20),
        ("最高组标签覆盖率", "group_g10_label_coverage", "0.0%", 19),
        ("对数流通市值暴露", "style_corr_log_float_cap", "0.00", 22),
        ("20日换手暴露", "style_corr_turnover20", "0.00", 19),
        ("20日波动暴露", "style_corr_volatility20", "0.00", 19),
        ("正交残差RankIC", "orth_resid_rank_ic", "0.0000", 20),
        ("正交残差RankIC_IR", "orth_resid_rank_ic_ir", "0.00", 23),
        ("最相似在役因子", "closest_core_factor_id", "text", 36),
        ("有效交易日数", "n_days", "0", 18), ("有效完整月份", "monthly_valid_count", "0", 18),
        ("首次可评价信号日", "first_valid_signal_date", "text", 22),
        ("状态原因", "lifecycle_reason", "text", 52), ("代表综合分", "composite_score", "0.000", 18),
    ]
    columns[4:4] = [
        ("默认线性权重", "linear_weight", "0.00%", 18),
        ("各池实际入选", "selected_uses_label", "text", 34),
        ("允许用途", "allowed_uses_label", "text", 34),
        ("禁用用途", "forbidden_uses_label", "text", 62),
        ("用途待核", "usage_review", "text", 15),
        ("依据或拦截原因", "usage_reason", "text", 38),
        ("登记主期限H", "primary_horizon", "0", 16),
        ("主期限依据", "horizon_evidence", "text", 32),
        ("终审多期或单期", "approved_horizons_label", "text", 20),
        ("状态绑定或适用条件", "applicable_regime", "text", 48),
        ("信息周期", "information_period", "text", 18),
        ("信息窗口", "information_window", "text", 22),
        ("条件开关", "gate_state", "text", 15),
        ("关闭行为", "off_behavior", "text", 18),
        ("线性互斥项", "linear_exclusions", "text", 42),
        ("原始分桶", "registered_bucket", "text", 26),
    ]
    columns += [("评价期限H", "evaluation_horizon", "0", 16),
                ("评价分组数", "evaluation_groups", "0", 16),
                ("评价口径与缺项", "report_basis", "text", 68),
                ("摘要HAC t（声明口径）", "diagnostic_hac_t", "0.00", 24)]
    group_count = max((len(r.get("group_mean_returns") or []) for r in rows), default=0)
    years = sorted({str(y["year"]) for y in catalog.get("yearly_metrics", [])})
    for g in range(1, group_count + 1):
        columns.append((f"G{g}平均标签收益", f"g{g}", "0.00%", 19))
    for year in years:
        columns += [(f"{year} RankIC", f"rank_{year}", "0.0000", 18),
                    (f"{year} 最高组超额", f"excess_{year}", "0.0%", 18)]
    yearly = {(y["factor_id"], str(y["year"])): y for y in catalog["yearly_metrics"]}
    values = []
    for row in rows:
        flat = dict(row)
        flat.update({f"g{i + 1}": v for i, v in enumerate(row["group_mean_returns"])})
        for year in years:
            item = yearly.get((row["factor_id"], str(year)), {})
            flat.update({f"rank_{year}": item.get("rank_ic"), f"excess_{year}": item.get("g10_excess_h00852")})
        record = []
        for _, key, _, _ in columns:
            v = flat.get(key)
            if isinstance(v, list):
                v = "、".join(v)
            if isinstance(v, bool):
                v = "是" if v else "否"
            record.append(v)
        values.append(record)
    sheets = [{"name": "Sheet1_因子综合体检", "title": "因子综合体检", "headers": [c[0] for c in columns],
               "formats": [c[2] for c in columns], "widths": [c[3] for c in columns], "rows": values,
               "note": "标签时钟、期限、分组数和基准见各行口径及数据说明；缺证留空。主期限空白表示未登记。条件状态 UNKNOWN 时权重为零，允许用途不代表入选。"}]
    monthly_rows = monthly.to_dict("records") if hasattr(monthly, "to_dict") else monthly
    months = sorted({m["month"] for m in monthly_rows if m.get("is_complete_month")})
    indexed = {(m["factor_id"], m["month"]): m for m in monthly_rows}
    for number, key, title in ((2, "rank_ic", "逐月RankIC矩阵"), (3, "g10_excess_h00852", "逐月G10超额矩阵")):
        matrix = [[r["cn_name"], r["factor_id"], *[indexed.get((r["factor_id"], m), {}).get(key) for m in months]] for r in rows]
        sheets.append({"name": f"Sheet{number}_{title}", "title": title, "headers": ["中文名", "因子ID", *months],
                       "formats": ["text", "text"] + ["0.000" if number == 2 else "0.0%"] * len(months),
                       "widths": [34, 34] + [12] * len(months), "rows": matrix, "heatmap": True,
                       "note": "按信号归属月，仅统计已到期标签，最新月天数可能不足；绿色为正、红色为负；暖机缺失留空，不补零。"})
    names = {r["factor_id"]: r["cn_name"] for r in rows}
    sheets.append({"name": "Sheet4_动态相关性簇", "title": "按真实秩相关去冗余", "headers": ["簇号", "成员数", "最强代表", "平均簇内绝对相关", "最低簇内绝对相关", "成员ID"],
                   "formats": ["text", "0", "text", "0.00", "0.00", "text"], "widths": [14, 12, 60, 24, 24, 95],
                   "rows": [[c["cluster_id"], c["n_members"], "、".join(names[f] for f in c["representatives"]),
                             c["mean_abs_corr"], c["min_abs_corr"], "、".join(c["members"])] for c in clusters],
                   "note": catalog["meta"].get("correlation_definition", "相关矩阵口径未提供") + "；" + catalog["meta"].get("cluster_definition", "聚类口径未提供") + "。相关性簇不表示统计独立。"})
    position = {r["factor_id"]: i + 7 for i, r in enumerate(rows)}
    main_keys = [c[1] for c in columns]
    def link(fid, key):
        col = main_keys.index(key) + 2
        return {"formula": f"='Sheet1_因子综合体检'!{excel_col(col)}{position[fid]}"}
    pool_values = [[link(p["factor_id"], "cn_name"), p["factor_id"], p["suggested_weight"],
                    link(p["factor_id"], "strategy_bucket"), link(p["factor_id"], "cluster_id"),
                    link(p["factor_id"], "rank_ic_ir"), link(p["factor_id"], "g10_ann_excess_h00852"),
                    link(p["factor_id"], "recent_12m_rank_ic"), p["recommended_lane"], p["primary_horizon"],
                    p["diagnostic_horizon"], p["horizon_evidence"]] for p in pool]
    sheets.append({"name": "Sheet5_策略分桶推荐池", "title": "线性选股推荐池", "headers": ["中文名", "因子ID", "建议权重", "策略分桶", "动态簇", "RankIC_IR", "G10年化超额", "近12月RankIC", "建议用途", "登记主期限H", "诊断峰值H", "主期限依据"],
                   "formats": ["text", "text", "0.00%", "text", "text", "0.00", "0.0%", "0.0000", "text", "0", "0", "text"],
                   "widths": [34, 34, 14, 28, 14, 16, 19, 19, 22, 16, 16, 32], "rows": pool_values,
                   "note": f"仅在役簇代表，两两绝对相关低于 0.50。默认不限项数，实际 {len(pool)} 项。其他用途见首表的各池实际入选列。"})
    return {"sheets": sheets, "meta": catalog["meta"]}


def excel_col(number):
    value = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        value = chr(65 + remainder) + value
    return value


def finish_excel(path, sheets):
    """原报告的路径兼容层；不作为任意第三方工作簿的修复工具。"""
    from .factor_excel import finish_excel as finish_bytes
    target = Path(path)
    target.write_bytes(finish_bytes(target.read_bytes(), sheets))
