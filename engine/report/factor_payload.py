import json
from pathlib import Path
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED
import numpy as np


def clean_json(value):
    if isinstance(value, dict):
        return {str(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [clean_json(v) for v in value]
    if isinstance(value, np.ndarray):
        return clean_json(value.tolist())
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def write_json(path, value):
    Path(path).write_text(json.dumps(clean_json(value), ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def write_pool(path, pool, *, view_version, bucket="all", status="active", max_corr=.50, top_k=30):
    write_json(path, {"view_version": view_version, "bucket": bucket, "status": status,
                      "max_abs_pair_corr_strict": max_corr, "requested_top_k": top_k, "actual_count": len(pool),
                      "weight_policy": "综合分归一化；信号须按登记direction转成有符号截面秩；不是实盘资金仓位",
                      "factors": pool})


def excel_payload(catalog, monthly, clusters, pool):
    rows = sorted(catalog["factors"], key=lambda r: (-r["composite_score"], r["factor_id"]))
    columns = [
        ("中文名", "cn_name", "text", 34), ("因子ID", "factor_id", "text", 34),
        ("状态灯", "lifecycle_status", "text", 20), ("策略分桶", "strategy_bucket", "text", 28),
        ("RankIC_IR（年化）", "rank_ic_ir", "0.00", 18),
        ("G10相对H00852年化超额", "g10_ann_excess_h00852", "0.0%", 25),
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
        ("G10超额夏普（持有期调整）", "g10_excess_sharpe", "0.00", 26),
        ("G10年化毛收益", "g10_ann_return", "0.0%", 20),
        ("分组单调性", "group_monotonicity", "0.00", 18), ("多头超额占多空收益", "long_side_share", "0.0%", 24),
        ("最佳期限H", "best_horizon", "0", 15), ("半衰期（交易日）", "half_life_days", "0.0", 21),
        ("半衰期右删失≥20日", "half_life_right_censored", "text", 24),
        ("日度截面自相关", "autocorr_1d", "0.00", 20), ("日均信号覆盖率", "avg_coverage", "0.0%", 20),
        ("G10标签覆盖率", "group_g10_label_coverage", "0.0%", 19),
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
    for g in range(1, 11):
        columns.append((f"G{g}平均5日收益", f"g{g}", "0.00%", 19))
    for year in range(2021, 2027):
        columns += [(f"{year} RankIC", f"rank_{year}", "0.0000", 18),
                    (f"{year} G10超额", f"excess_{year}", "0.0%", 18)]
    yearly = {(y["factor_id"], str(y["year"])): y for y in catalog["yearly_metrics"]}
    values = []
    for row in rows:
        flat = dict(row)
        flat.update({f"g{i + 1}": v for i, v in enumerate(row["group_mean_returns"])})
        for year in range(2021, 2027):
            item = yearly[(row["factor_id"], str(year))]
            flat.update({f"rank_{year}": item["rank_ic"], f"excess_{year}": item["g10_excess_h00852"]})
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
               "note": "T+1收盘至T+1+H收盘；主期限H5；收益为未扣成本的重叠队列诊断，按1/H折算。归桶比较IR/√H。近6/12月截至2026-11。"}]
    months = sorted(monthly.loc[monthly["is_complete_month"], "month"].unique())
    indexed = monthly.set_index(["factor_id", "month"])
    for number, key, title in ((2, "rank_ic", "逐月RankIC矩阵"), (3, "g10_excess_h00852", "逐月G10超额矩阵")):
        matrix = [[r["cn_name"], r["factor_id"], *[indexed.loc[(r["factor_id"], m), key] for m in months]] for r in rows]
        sheets.append({"name": f"Sheet{number}_{title}", "title": title, "headers": ["中文名", "因子ID", *months],
                       "formats": ["text", "text"] + ["0.000" if number == 2 else "0.0%"] * len(months),
                       "widths": [34, 34] + [12] * len(months), "rows": matrix, "heatmap": True,
                       "note": "按信号归属月，仅统计已到期标签，最新月天数可能不足；绿色为正、红色为负；暖机缺失留空，不补零。"})
    names = {r["factor_id"]: r["cn_name"] for r in rows}
    sheets.append({"name": "Sheet4_动态相关性簇", "title": "按真实秩相关去冗余", "headers": ["簇号", "成员数", "最强代表", "平均簇内绝对相关", "最低簇内绝对相关", "成员ID"],
                   "formats": ["text", "0", "text", "0.00", "0.00", "text"], "widths": [14, 12, 60, 24, 24, 95],
                   "rows": [[c["cluster_id"], c["n_members"], "、".join(names[f] for f in c["representatives"]),
                             c["mean_abs_corr"], c["min_abs_corr"], "、".join(c["members"])] for c in clusters],
                   "note": "共同股票精确Spearman的逐日均值；complete-linkage，|相关性|≥0.70。相关性簇不表示统计独立。"})
    position = {r["factor_id"]: i + 7 for i, r in enumerate(rows)}
    main_keys = [c[1] for c in columns]
    def link(fid, key):
        col = main_keys.index(key) + 2
        return {"formula": f"='Sheet1_因子综合体检'!{excel_col(col)}{position[fid]}"}
    pool_values = [[link(p["factor_id"], "cn_name"), p["factor_id"], p["suggested_weight"],
                    link(p["factor_id"], "strategy_bucket"), link(p["factor_id"], "cluster_id"),
                    link(p["factor_id"], "rank_ic_ir"), link(p["factor_id"], "g10_ann_excess_h00852"),
                    link(p["factor_id"], "recent_12m_rank_ic"), p["recommended_lane"]] for p in pool]
    sheets.append({"name": "Sheet5_策略分桶推荐池", "title": "低相关在役因子推荐池", "headers": ["中文名", "因子ID", "建议权重", "策略分桶", "动态簇", "RankIC_IR", "G10年化超额", "近12月RankIC", "建议对接档位"],
                   "formats": ["text", "text", "0.0%", "text", "text", "0.00", "0.0%", "0.0000", "text"],
                   "widths": [34, 34, 14, 28, 14, 16, 19, 19, 30], "rows": pool_values,
                   "note": f"仅在役簇代表，任意两项|相关性|<0.50；当前{len(pool)}项。权重和名单是生成时快照，修改规则后用CLI刷新。"})
    return {"sheets": sheets, "meta": catalog["meta"]}


def excel_col(number):
    value = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        value = chr(65 + remainder) + value
    return value


def finish_excel(path, sheets):
    """补齐导出器未暴露的冻结窗格、打印与Excel计算选项，全部在内存改包。"""
    namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", namespace)
    q = lambda s: f"{{{namespace}}}{s}"
    content = BytesIO(Path(path).read_bytes())
    output = BytesIO()
    with ZipFile(content) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/workbook.xml":
                root = ET.fromstring(data)
                calc = root.find(q("calcPr"))
                if calc is None:
                    calc = ET.SubElement(root, q("calcPr"))
                calc.attrib.update(calcMode="autoNoTable", iterate="1", iterateCount="100", iterateDelta="0.001", fullCalcOnLoad="1")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            elif item.filename == "xl/styles.xml":
                root = ET.fromstring(data)
                for font in root.findall(f"{q('fonts')}/{q('font')}"):
                    name = font.find(q("name"))
                    if name is not None:
                        name.set("val", "Microsoft YaHei")
                for style in root.findall(f"{q('cellXfs')}/{q('xf')}") + root.findall(f"{q('cellStyleXfs')}/{q('xf')}"):
                    alignment = style.find(q("alignment"))
                    if alignment is None:
                        alignment = ET.SubElement(style, q("alignment"))
                    alignment.set("vertical", "center")
                    style.set("applyAlignment", "1")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            elif item.filename.startswith("xl/theme/") and item.filename.endswith(".xml"):
                root = ET.fromstring(data)
                drawing = "http://schemas.openxmlformats.org/drawingml/2006/main"
                ET.register_namespace("a", drawing)
                for font in root.findall(".//a:majorFont/a:latin", {"a": drawing}) + root.findall(".//a:minorFont/a:latin", {"a": drawing}):
                    font.set("typeface", "Microsoft YaHei")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            elif item.filename.startswith("xl/worksheets/sheet") and item.filename.endswith(".xml"):
                root = ET.fromstring(data)
                views = root.find(q("sheetViews"))
                if views is not None:
                    view = views.find(q("sheetView"))
                    view.set("showGridLines", "0")
                    for child in list(view):
                        if child.tag in (q("pane"), q("selection")):
                            view.remove(child)
                    view.insert(0, ET.Element(q("pane"), {"xSplit": "3", "ySplit": "6", "topLeftCell": "D7", "activePane": "bottomRight", "state": "frozen"}))
                    ET.SubElement(view, q("selection"), {"pane": "bottomRight", "activeCell": "D7", "sqref": "D7"})
                margins = root.find(q("pageMargins"))
                if margins is not None:
                    margins.attrib.update(left="0.25", right="0.25", top="0.25", bottom="0.25")
                setup = root.find(q("pageSetup"))
                if setup is not None:
                    setup.attrib.update(orientation="landscape", fitToWidth="1", fitToHeight="0")
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            target.writestr(item, data)
    Path(path).write_bytes(output.getvalue())
