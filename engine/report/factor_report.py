"""原版因子看板的自备输入与快照接口；仅 Parquet 读写需要 pandas/PyArrow。"""

from collections import Counter
from copy import deepcopy
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re

from .factor_payload import clean_json, excel_payload, report_catalog
from .factor_usage import ACTIVE, WATCH, DORMANT, USAGES, USAGE_LABELS, select_pool


SCHEMA = "factor-report-v1"
FILES = ("catalog", "monthly_metrics", "horizon_decay", "corr_matrix", "clusters")
NUMERIC = (
    "ic_mean rank_ic_mean ic_ir rank_ic_ir ic_tstat rank_ic_tstat monthly_ic_win_rate "
    "recent_12m_rank_ic recent_12m_rank_ic_ir recent_6m_rank_ic recent_12m_g10_excess "
    "recent_12m_month_win_rate g10_excess_sharpe g10_ann_return g10_ann_excess_h00852 "
    "group_monotonicity long_side_share best_horizon half_life_days autocorr_1d avg_coverage "
    "group_g10_label_coverage style_corr_log_float_cap style_corr_turnover20 style_corr_volatility20 "
    "orth_resid_rank_ic orth_resid_rank_ic_ir max_corr_with_core n_days monthly_valid_count composite_score"
).split()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 键：{key}")
        result[key] = value
    return result


def _load_json(content):
    def invalid(value):
        raise ValueError(f"JSON 不允许 {value}")
    return json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique, parse_constant=invalid)


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 须为非空字符串")
    return value


def _day(value, name):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"{name} 须为 YYYY-MM-DD")
    return value


def _number(value, name, *, missing=True):
    if value is None and missing:
        return
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{name} 须为有限数值或明确缺失")


def _no_infinity(value):
    if isinstance(value, dict):
        for item in value.values():
            _no_infinity(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _no_infinity(item)
    elif hasattr(value, "tolist"):
        _no_infinity(value.tolist())
    elif isinstance(value, float) and math.isinf(value):
        raise ValueError("统计输入含正负无穷；缺失请留空")


def _records(table):
    rows = table.to_dict("records") if hasattr(table, "to_dict") else table
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("统计表须为 DataFrame 或字典数组")
    _no_infinity(rows)
    return clean_json(deepcopy(rows))


def _validate(source):
    if not isinstance(source, dict) or source.get("schema") != SCHEMA:
        raise ValueError("需要 factor-report-v1 快照")
    _text(source.get("version"), "version")
    catalog = source.get("catalog")
    if not isinstance(catalog, dict) or not isinstance(catalog.get("meta"), dict) or not isinstance(catalog.get("factors"), list):
        raise ValueError("catalog 须含 meta 与 factors")
    meta = catalog["meta"]
    if _day(meta.get("start"), "meta.start") > _day(meta.get("end"), "meta.end"):
        raise ValueError("报表窗口倒置")
    if meta.get("main_horizon") is not None and (type(meta["main_horizon"]) is not int or meta["main_horizon"] < 1):
        raise ValueError("meta.main_horizon 须为正整数或空值")
    ids = []
    for row in catalog["factors"]:
        if not isinstance(row, dict):
            raise ValueError("factors 每项须为对象")
        for key in ("factor_id", "cn_name", "formula"):
            _text(row.get(key), key)
        if type(row.get("direction")) is not int or row["direction"] not in (-1, 1):
            raise ValueError("direction 须为 1 或 -1")
        ids.append(row["factor_id"])
        for key in NUMERIC:
            _number(row.get(key), key)
        if row.get("evaluation_horizon") is not None and (type(row["evaluation_horizon"]) is not int or row["evaluation_horizon"] < 1):
            raise ValueError("evaluation_horizon 须为正整数或空值")
        for key in ("lifecycle_status", "strategy_bucket", "formula", "cn_name"):
            if key in row:
                _text(row[key], key)
        for key in ("tags", "parents", "allowed_uses", "forbidden_uses"):
            values = row.get(key, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError(f"{key} 须为字符串数组")
        groups = row.get("group_mean_returns", [])
        if not isinstance(groups, list):
            raise ValueError("group_mean_returns 须为数组")
        for value in groups:
            _number(value, "group_mean_returns")
        for key in ("is_cluster_rep", "half_life_right_censored"):
            if key in row and type(row[key]) is not bool:
                raise ValueError(f"{key} 须为布尔值")
    if len(set(ids)) != len(ids):
        raise ValueError("factor_id 重复")
    known = set(ids)
    for table_name, keys in (("monthly", ("factor_id", "month")), ("horizons", ("factor_id", "horizon"))):
        rows = source.get(table_name)
        if not isinstance(rows, list):
            raise ValueError(f"{table_name} 须为数组")
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("factor_id"), str) or row["factor_id"] not in known:
                raise ValueError(f"{table_name} 引用了未知因子")
            if table_name == "monthly":
                month = row.get("month")
                if not isinstance(month, str) or re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month) is None:
                    raise ValueError("month 须为 YYYY-MM")
                if not meta["start"][:7] <= month <= meta["end"][:7]:
                    raise ValueError("月表超出声明数据窗口")
                if type(row.get("is_complete_month")) is not bool:
                    raise ValueError("is_complete_month 须为布尔值")
            elif type(row.get("horizon")) is not int or row["horizon"] < 1:
                raise ValueError("horizon 须为正整数")
            key = tuple(row[k] for k in keys)
            if key in seen:
                raise ValueError(f"{table_name} 主键重复")
            seen.add(key)
            for field in ("rank_ic", "g10_excess_h00852", "cumulative_rank_ic", "rank_ic_ir", "rank_ic_ir_overlap_adjusted", "n_days"):
                _number(row.get(field), f"{table_name}.{field}")
        source[table_name] = sorted(rows, key=lambda row: tuple(row[k] for k in keys))
    yearly = catalog.setdefault("yearly_metrics", [])
    if not isinstance(yearly, list):
        raise ValueError("yearly_metrics 须为数组")
    seen = set()
    for row in yearly:
        if not isinstance(row, dict):
            raise ValueError("yearly_metrics 每项须为对象")
        year = str(row.get("year"))
        if not isinstance(row.get("factor_id"), str) or row["factor_id"] not in known or re.fullmatch(r"\d{4}", year) is None:
            raise ValueError("逐年表因子或年份无效")
        if not meta["start"][:4] <= year <= meta["end"][:4]:
            raise ValueError("逐年表超出声明窗口")
        row["year"] = year
        key = row["factor_id"], year
        if key in seen:
            raise ValueError("逐年表主键重复")
        seen.add(key)
        for field in ("rank_ic", "g10_excess_h00852", "n_days"):
            _number(row.get(field), f"yearly_metrics.{field}")
    matrix = source.get("matrix")
    if not isinstance(matrix, dict) or set(matrix) != {"ids", "values"}:
        raise ValueError("matrix 须包含 ids 与 values")
    axes, values = matrix["ids"], matrix["values"]
    if not isinstance(axes, list) or not all(isinstance(fid, str) for fid in axes) or len(set(axes)) != len(axes) or set(axes) != known:
        raise ValueError("相关矩阵标识与目录不同")
    if not isinstance(values, list) or len(values) != len(axes) or any(not isinstance(row, list) or len(row) != len(axes) for row in values):
        raise ValueError("相关矩阵须为同标识方阵")
    for i, row in enumerate(values):
        for j, value in enumerate(row):
            _number(value, "matrix")
            if value is not None and abs(value) > 1 + 1e-9:
                raise ValueError("相关系数超出 [-1,1]")
            if i == j and (value is None or abs(value - 1) > 1e-9):
                raise ValueError("相关矩阵对角线须为 1")
            other = values[j][i]
            _number(other, "matrix")
            if (value is None) != (other is None) or value is not None and abs(value - other) > 1e-9:
                raise ValueError("相关矩阵不对称")
    positions = {fid: i for i, fid in enumerate(axes)}
    source["matrix"] = {"ids": ids, "values": [[values[positions[a]][positions[b]] for b in ids] for a in ids]}
    clusters = source.get("clusters")
    if not isinstance(clusters, list):
        raise ValueError("clusters 须为数组")
    cluster_ids, memberships = set(), {}
    for cluster in clusters:
        if not isinstance(cluster, dict):
            raise ValueError("clusters 每项须为对象")
        ident = _text(cluster.get("cluster_id"), "cluster_id")
        members_, representatives = cluster.get("members"), cluster.get("representatives")
        if ident in cluster_ids or not isinstance(members_, list) or not members_ or not all(isinstance(fid, str) for fid in members_) or len(set(members_)) != len(members_):
            raise ValueError("相关簇标识或成员重复/为空")
        cluster_ids.add(ident)
        if (not set(members_) <= known or not isinstance(representatives, list)
                or not all(isinstance(fid, str) for fid in representatives)
                or len(set(representatives)) != len(representatives) or not set(representatives) <= set(members_)):
            raise ValueError("相关簇引用未知因子或代表不在成员内")
        if type(cluster.get("n_members")) is not int or cluster["n_members"] != len(members_):
            raise ValueError("相关簇成员数不一致")
        for fid in members_:
            if fid in memberships:
                raise ValueError("因子重复属于不同相关簇")
            memberships[fid] = ident
        for key in ("mean_abs_corr", "min_abs_corr"):
            _number(cluster.get(key), key)
    for row in catalog["factors"]:
        if row.get("cluster_id") is not None and memberships.get(row["factor_id"]) != row["cluster_id"]:
            raise ValueError("目录相关簇与成员表不一致")
        if row.get("is_cluster_rep") and not any(row["factor_id"] in c["representatives"] for c in clusters):
            raise ValueError("目录代表标识与相关簇代表不一致")
    json.dumps(source, ensure_ascii=False, allow_nan=False)
    return source


def source_from_tables(catalog, monthly, horizons, matrix, clusters, *, version, provenance=None):
    """供自己的读取函数调用；结果与 load_source 相同，不保存活动文件句柄。"""
    _text(version, "version")
    _no_infinity(catalog)
    if hasattr(matrix, "columns") and hasattr(matrix, "index"):
        rows, columns = list(matrix.index), list(matrix.columns)
        if len(set(rows)) != len(rows) or len(set(columns)) != len(columns) or set(rows) != set(columns):
            raise ValueError("相关矩阵行列标识不同或重复")
        aligned = matrix.loc[rows, rows]
        _no_infinity(aligned.to_numpy())
        matrix = {"ids": rows, "values": clean_json(aligned.to_numpy())}
    if isinstance(clusters, dict):
        clusters = clusters.get("clusters")
    snapshot = {"schema": SCHEMA, "version": version, "catalog": clean_json(deepcopy(catalog)),
                "monthly": _records(monthly), "horizons": _records(horizons),
                "matrix": clean_json(deepcopy(matrix)), "clusters": clean_json(deepcopy(clusters)),
                "provenance": deepcopy(provenance or {})}
    return _validate(snapshot)


def load_source(directory, manifest):
    """只读取清单声明的同目录/子目录文件，返回可独立恢复的 JSON 快照。"""
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        raise ValueError("清单 schema 须为 factor-report-v1")
    _text(manifest.get("version"), "version")
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(FILES):
        raise ValueError("files 须完整声明 catalog/monthly_metrics/horizon_decay/corr_matrix/clusters")
    directory = Path(directory).resolve()
    contents, provenance = {}, {}
    for key in FILES:
        ref = _text(files[key], key)
        path = Path(ref)
        if path.is_absolute() or re.match(r"^[A-Za-z]:", ref):
            raise ValueError("输入清单只能使用相对路径")
        path = (directory / path).resolve()
        if not path.is_relative_to(directory):
            raise ValueError("输入路径超出清单目录")
        content = path.read_bytes()
        contents[key] = content
        provenance[key] = {"file": ref, "sha256": sha256(content).hexdigest(), "bytes": len(content)}
    import pandas as pd
    catalog = _load_json(contents["catalog"])
    clusters = _load_json(contents["clusters"])
    monthly = pd.read_parquet(BytesIO(contents["monthly_metrics"]))
    horizons = pd.read_parquet(BytesIO(contents["horizon_decay"]))
    matrix = pd.read_parquet(BytesIO(contents["corr_matrix"]))
    if "factor_id" in matrix.columns:
        matrix = matrix.set_index("factor_id")
    return source_from_tables(catalog, monthly, horizons, matrix, clusters,
                              version=manifest["version"], provenance=provenance)


def members(source):
    """原 factor_id 到原版行；不使用渲染 ID，不依赖对象键的输入顺序。"""
    snapshot = _validate(deepcopy(source))
    return {row["factor_id"]: deepcopy(row) for row in snapshot["catalog"]["factors"]}


def _row_defaults(row, meta):
    result = {key: None for key in NUMERIC}
    result.update({"strategy_bucket": "用途待核", "lifecycle_status": "⚪ 证据待补", "lifecycle_reason": "未提供正式状态证据",
                   "source_tier": "使用者输入", "parents": [], "tags": [], "transform_type": "原始定义",
                   "group_mean_returns": [], "cluster_id": None, "is_cluster_rep": False,
                   "half_life_right_censored": False, "first_valid_signal_date": None,
                   "closest_core_factor_id": None, "logic_1line": "未提供逻辑说明"})
    result.update(deepcopy(row))
    result["evaluation_horizon"] = row.get("evaluation_horizon", meta.get("main_horizon"))
    result["evaluation_groups"] = len(result["group_mean_returns"])
    result["report_basis"] = row.get("report_basis") or (
        f"{meta.get('return_clock', '标签时钟未提供')}；基准：{meta.get('benchmark', '未提供')}；"
        f"H={result['evaluation_horizon'] if result['evaluation_horizon'] is not None else '未提供'}，组数={result['evaluation_groups']}。"
    )
    result["_pool_blocked"] = not (isinstance(row.get("admission_tier"), str) and row["admission_tier"].strip()
                                     and (row.get("allowed_uses") or row.get("usage_note") or row.get("applicable_usage")))
    if result["_pool_blocked"]:
        result["allowed_uses"] = []
        result["lifecycle_status"] = "⚪ 证据待补"
        result["lifecycle_reason"] = "未提供审批档位与用途依据，不自动入选推荐池"
    return result


def _personal(row):
    if not isinstance(row, dict):
        raise ValueError("个人记录须为对象")
    for key in ("id", "version", "name", "formula"):
        _text(row.get(key), key)
    if type(row.get("direction")) is not int or row["direction"] not in (-1, 1):
        raise ValueError("个人记录 direction 无效")
    if type(row.get("horizon")) is not int or row["horizon"] < 1:
        raise ValueError("个人记录 horizon 无效")
    if not isinstance(row.get("tags", []), list) or not all(isinstance(tag, str) for tag in row.get("tags", [])):
        raise ValueError("个人记录 tags 须为字符串数组")
    value = _row_defaults({"factor_id": row["id"], "cn_name": row["name"], "formula": row["formula"],
                           "direction": row["direction"], "tags": row.get("tags", []), "logic_1line": row.get("notes", "仅提供定义"),
                           "source_tier": row.get("source", "个人登记"), "evaluation_horizon": row["horizon"]}, {})
    value.update(report_kind="definition", record_version=row["version"], _pool_blocked=True,
                 report_basis=f"个人定义；H{row['horizon']}。未提供逐月、衰减、基准超额、相关簇与审批证据。")
    summary = row.get("summary")
    if summary is not None:
        if not isinstance(summary, dict) or summary.get("kind") != "factor_diagnostics":
            raise ValueError("个人因子结果须为 factor_eval 摘要")
        groups = summary.get("groups")
        if type(groups) is not int or groups < 2 or summary.get("horizon") != row["horizon"] or summary.get("direction") != row["direction"]:
            raise ValueError("诊断摘要期限、方向或组数与个人定义不同")
        if (not isinstance(summary.get("ic"), dict) or not {"mean", "n_obs"} <= summary["ic"].keys()
                or not isinstance(summary.get("group_returns"), dict)):
            raise ValueError("诊断摘要缺少 ic 或 group_returns")
        for group in range(1, groups + 1):
            values = summary["group_returns"].get(f"group_{group}")
            if not isinstance(values, dict) or "mean" not in values:
                raise ValueError(f"诊断摘要 group_{group} 缺少均值")
        value.update(report_kind="diagnostic", rank_ic_mean=summary["ic"]["mean"], n_days=summary["ic"]["n_obs"],
                     diagnostic_hac_t=summary["ic"].get("hac_t"),
                     group_mean_returns=[summary["group_returns"][f"group_{i}"]["mean"] for i in range(1, groups + 1)],
                     evaluation_groups=groups,
                     report_basis=f"个人诊断 H{row['horizon']} / {groups}组；提供方声明成熟标签，时钟与基准未认证。HAC lag={summary['ic'].get('maxlags', '未提供')}；原版年化IR、基准超额、逐月、衰减和审批未提供。")
        coverage = summary.get("coverage", {})
        value["report_basis"] += f"共同样本 {coverage.get('common_rows', '未提供')} / 有分数资格样本 {coverage.get('scored_eligible_rows', '未提供')}。"
    for item in value["group_mean_returns"]:
        _number(item, "个人分组收益")
    for key in ("rank_ic_mean", "diagnostic_hac_t", "n_days"):
        _number(value.get(key), key)
    return value


def render(rows, source=None):
    """从内存快照与 v5 个人记录返回原版 HTML 和原版五表载荷，不再读取数据源。"""
    if not isinstance(rows, list):
        raise ValueError("rows 须为个人记录数组")
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError("个人记录须为对象")
    snapshot = _validate(deepcopy(source)) if source is not None else None
    catalog = deepcopy(snapshot["catalog"]) if snapshot else {"meta": {}, "factors": [], "yearly_metrics": []}
    meta = catalog["meta"]
    meta.setdefault("start", "未提供")
    meta.setdefault("end", "未提供")
    meta.setdefault("view_version", snapshot["version"] if snapshot else "personal-records")
    meta.setdefault("benchmark", "未提供")
    meta.setdefault("return_clock", "未提供统一标签时钟")
    meta.setdefault("recent_window", "以各条记录及所给逐月表为准")
    meta.setdefault("orthogonalization", "未提供正交化依据")
    meta.setdefault("correlation_definition", "以提供方相关矩阵为准；缺证不推断")
    meta["scope_note"] = f"完整源窗口 {meta['start']} 至 {meta['end']}；基准 {meta['benchmark']}。本页可含不同期限和分组口径，逐项查看说明。状态来自输入，未在此重审。"
    if meta.get("synthetic"):
        meta["scope_note"] += " 纯合成输入，状态与审批字段仅用于演示。"
    monthly, horizons = deepcopy(snapshot["monthly"]) if snapshot else [], deepcopy(snapshot["horizons"]) if snapshot else []
    clusters = deepcopy(snapshot["clusters"]) if snapshot else []
    matrix = deepcopy(snapshot["matrix"]["values"]) if snapshot else []
    factors = [_row_defaults(raw, meta) for raw in catalog["factors"]]
    seen, display_ids = set(), {row["factor_id"] for row in factors}
    for row in sorted(rows, key=lambda r: (str(r.get("id")), str(r.get("version")))):
        item = _personal(row)
        key = row["id"], row["version"]
        if key in seen:
            raise ValueError("个人记录 id + version 重复")
        seen.add(key)
        base = row["id"] + "@" + row["version"]
        ident, suffix = base, 1
        while ident in display_ids:
            ident = base + f" [个人{suffix}]"
            suffix += 1
        display_ids.add(ident)
        item["factor_id"] = ident
        factors.append(item)
        for matrix_row in matrix:
            matrix_row.append(None)
        matrix.append([None] * (len(factors) - 1) + [1.0])
    catalog["factors"] = factors
    pools = {role: select_pool(factors, matrix, usage=role) for role in USAGES}
    catalog = report_catalog(catalog, pools)
    counts = Counter(row["lifecycle_status"] for row in catalog["factors"])
    details = {row["factor_id"]: {"monthly": [m for m in monthly if m["factor_id"] == row["factor_id"]],
                                 "horizons": [h for h in horizons if h["factor_id"] == row["factor_id"]]}
               for row in catalog["factors"]}
    payload = {"meta": meta, "factors": catalog["factors"], "details": details, "clusters": clusters,
               "usage_labels": USAGE_LABELS, "pool_counts": {role: len(pool) for role, pool in pools.items()},
               "yearly_metrics": catalog["yearly_metrics"], "matrix": matrix,
               "counts": {"active": counts[ACTIVE], "watch": counts[WATCH], "dormant": counts[DORMANT]}}
    embedded = json.dumps(clean_json(payload), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    embedded = embedded.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    template = Path(__file__).with_name("factor_dashboard.html").read_text(encoding="utf-8")
    return template.replace("__FACTOR_DATA__", embedded), clean_json(excel_payload(catalog, monthly, clusters, pools["linear"]))


def demo_source(directory):
    """向已有空目录写入五项完整合成输入及清单；不复制真实研究结果。"""
    directory = Path(directory)
    if not directory.is_dir() or any(directory.iterdir()):
        raise ValueError("demo_source 需要一个已有的空目录")
    import pandas as pd
    meta = {"view_version": "synthetic-complete-report", "start": "2023-01-01", "end": "2024-12-31",
            "benchmark": "SYNTH 合成基准", "main_horizon": 5, "group_count": 10,
            "return_clock": "合成 T+1 收盘至 T+1+H 收盘，非真实交易", "recent_window": "合成完整月份至 2024-12",
            "return_aggregation": "合成预先计算的分组统计，不来自真实证券", "filter_policy": "合成资格，未作真实PIT认证",
            "ir_definition": "合成日度 RankIC_IR，年化口径仅演示", "orthogonalization": "合成正交化示意，未运行真实回归",
            "correlation_definition": "合成相关矩阵，用于展示列对齐", "synthetic": True, "point_in_time_certified": False}
    factors, monthly, horizons, yearly, clusters = [], [], [], [], []
    for i, (category, allowed, tier) in enumerate([
        ("alpha_rank", ["linear", "tree"], "alpha_track_a_all_weather"),
        ("risk_control", ["risk_filter"], "risk_control_core"),
        ("crowding", ["crowding_filter"], "crowding_core"),
    ], 1):
        fid = f"SYN-{i:02d}"
        row = {key: .01 * i for key in NUMERIC}
        row.update(factor_id=fid, cn_name=f"合成因子{i}", formula=f"synthetic_feature_{i}", direction=1,
                   lifecycle_status=ACTIVE, lifecycle_reason="合成审批字段，仅展示分用途处理", strategy_bucket="合成登记桶",
                   factor_category=category, admission_tier=tier, allowed_uses=allowed, forbidden_uses=[],
                   usage_note="合成用途证据；第一项允许树模型，全部仅作界面验证", primary_horizon=5,
                   tags=["合成", "报表验证"], parents=[], source_tier="纯合成输入", transform_type="raw",
                   logic_1line="预先填写的合成统计，不代表真实因子", cluster_id=f"C{i}", is_cluster_rep=True,
                   composite_score=.9 - i * .1, group_mean_returns=[(g - 4.5) * .001 * i for g in range(10)],
                   n_days=480, monthly_valid_count=24, best_horizon=5, half_life_days=10.0,
                   half_life_right_censored=False, first_valid_signal_date="2023-01-02", closest_core_factor_id=None)
        factors.append(row)
        clusters.append({"cluster_id": f"C{i}", "n_members": 1, "representatives": [fid], "members": [fid], "mean_abs_corr": 1.0, "min_abs_corr": 1.0})
        for k, month in enumerate(pd.period_range("2023-01", "2024-12", freq="M"), 1):
            value = .02 * i * math.sin(k / 3)
            monthly.append({"factor_id": fid, "month": str(month), "rank_ic": value, "ic": value * .9,
                            "ic_ir_ann": .5, "rank_ic_ir_ann": .6, "g10_ret": .01, "g10_excess_h00852": value / 3,
                            "ls_ret": .02, "coverage": .9, "n_days": 20, "n_sessions": 21, "n_mature_label_sessions": 20,
                            "cumulative_rank_ic": value * k, "is_complete_month": True, "missing_reason": ""})
        for horizon in (1, 3, 5, 10, 20, 40, 60, 120):
            horizons.append({"factor_id": fid, "horizon": horizon, "rank_ic": .03 * i / math.sqrt(horizon),
                             "rank_ic_ir": .8, "ic_tstat": 1.5, "rank_ic_ir_overlap_adjusted": .8 / math.sqrt(horizon),
                             "g10_excess_h00852": .02 * i, "n_days": 480})
        for year in ("2023", "2024"):
            yearly.append({"factor_id": fid, "year": year, "rank_ic": .02 * i, "rank_ic_ir": .8,
                           "g10_excess_h00852": .025 * i, "n_days": 240})
    catalog = {"schema": "v9-factor-bank-1", "meta": meta, "factors": factors, "yearly_metrics": yearly}
    ids = [row["factor_id"] for row in factors]
    matrix = pd.DataFrame([[1., .1, -.2], [.1, 1., .15], [-.2, .15, 1.]], index=pd.Index(ids, name="factor_id"), columns=ids)
    manifest = {"schema": SCHEMA, "version": "synthetic-v1", "files": {
        "catalog": "catalog.json", "monthly_metrics": "monthly_metrics.parquet", "horizon_decay": "horizon_decay.parquet",
        "corr_matrix": "corr_matrix.parquet", "clusters": "clusters.json"}}
    for name, value in (("catalog.json", catalog), ("clusters.json", {"clusters": clusters}), ("report.json", manifest)):
        with (directory / name).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    pd.DataFrame(monthly).to_parquet(directory / "monthly_metrics.parquet", index=False)
    pd.DataFrame(horizons).to_parquet(directory / "horizon_decay.parquet", index=False)
    matrix.to_parquet(directory / "corr_matrix.parquet")
    return manifest
