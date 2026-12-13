"""按登记用途选择候选，区分使用许可、登记期限和事后诊断期限。"""

import re

import math
from numbers import Real

# 从原版分用途模块提取，常量独立保留，避免引入计算引擎与 Torch。
ACTIVE, WATCH, DORMANT = "🟢 在役核心", "🟡 衰减观察", "🔴 休眠归档"
ALPHA_TRACK_B = "alpha_track_b_conditional_regime"
CONDITIONAL_BUCKET = "条件周期-状态门控"
HORIZONS = (1, 3, 5, 10, 20, 40, 60, 120)


def _finite(value):
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)


USAGE_LABELS = {
    "linear": "线性选股排序",
    "tree": "树模型特征",
    "risk_filter": "风险过滤",
    "crowding_filter": "拥挤排除",
    "regime": "状态调节",
    "conditional": "条件选股",
}
USAGES = tuple(USAGE_LABELS)


def resolve_usage(usage, bucket):
    """旧接口指定条件桶时仍可查看绑定清单，默认池始终只做线性排序。"""
    if usage is None:
        return "conditional" if bucket == CONDITIONAL_BUCKET else "linear"
    if usage not in USAGES:
        raise ValueError(f"未知的推荐用途 {usage}")
    return usage


def usage_profile(row):
    """将存量裁决和新登记字段转成同一口径。不把自动产生的分桶或观测峰值当作许可。"""
    if row.get("report_kind") in ("definition", "diagnostic"):
        return {"strategy_bucket": "个人定义与诊断", "primary_horizon": row.get("evaluation_horizon"),
                "horizon_evidence": "个人记录声明，未作准入核验", "approved_horizons": [],
                "diagnostic_horizon": None, "allowed_uses": [], "forbidden_uses": list(USAGES),
                "linear_exclusions": [], "usage_review": True,
                "usage_reason": "缺少正式审批、用途、相关簇和推荐池证据；不自动入选"}
    category, tier = row.get("factor_category"), row.get("admission_tier")
    notes = "。".join(str(row.get(key) or "") for key in ("usage_note", "applicable_usage"))
    reasons = []
    sets = {}
    for key in ("allowed_uses", "forbidden_uses"):
        values = row.get(key, [])
        if not isinstance(values, (list, tuple)) or any(x not in USAGES for x in values):
            reasons.append(f"{key} 需要已知用途列表")
            values = []
        sets[key] = set(values)
    forbidden = sets["forbidden_uses"]

    # 存量明确禁用的文字优先于任何通用档位。结构化新记录必须与类别、门控一致。
    # “禁止同时重复加权”允许作为替代项，必须保留指定互斥关系。
    exclusive = list(dict.fromkeys(re.findall(r"V9-[A-Z0-9-]+", notes))) if "同时重复加权" in notes else []
    individual = "。".join(part for part in re.split("[；，。]", notes) if "同时重复加权" not in part or not exclusive)
    if re.search(r"(?:禁止|严禁|不适用|不用于|不作为|不得|排除)[^。；，]{0,14}线性|多头排序用途排除|不按多头排序|(?:仅|只)(?:用于|作为|限于)(?:树模型|浅树|GBDT)(?:特征)?(?:[。；，]|$)", individual, re.I):
        forbidden.add("linear")
    if re.search(r"(?:禁止|严禁|不适用|不用于|不作为|不得)[^。；，]{0,16}(?:GBDT|树模型|浅树)", notes, re.I):
        forbidden.add("tree")
    if re.search(r"(?:不作为|禁止|不适用)[^。；，]{0,24}调节器", notes):
        forbidden.add("regime")

    conditional = (tier == ALPHA_TRACK_B or row.get("off_behavior") is not None
                   or (category == "alpha_rank" and (row.get("applicable_regime") is not None
                       or row.get("transform_type") == "conditional" or "状态门控" in (row.get("tags") or []))))
    if conditional:
        inferred = {"conditional"}
        forbidden.update(set(USAGES) - inferred)
        gate = row.get("applicable_regime")
        if category != "alpha_rank" or not isinstance(gate, str) or not gate.strip() or row.get("off_behavior") != "zero_weight":
            reasons.append("条件因子缺少有效状态绑定或关闭归零约定")
    elif category == "alpha_rank":
        inferred = {"linear"}
        forbidden.update(("risk_filter", "crowding_filter", "regime", "conditional"))
    elif category == "risk_control":
        inferred = {"risk_filter"}
        forbidden.update(("linear", "crowding_filter", "conditional"))
    elif category == "crowding":
        # 拥挤状态调节与尾部排除是两条准入路径，只有双轨裁决才默认同时开放。
        inferred = set()
        if "admission_choices" in row:
            choices = row["admission_choices"]
            track = choices.get("use") if isinstance(choices, dict) else None
            if track == "tail_exclusion":
                inferred.add("crowding_filter")
                forbidden.add("regime")
            elif track == "modulation":
                inferred.add("regime")
                forbidden.add("crowding_filter")
            else:
                reasons.append("拥挤准入用途未锁定")
        elif tier in ("crowding_dual_pass", "拥挤踩踏预警与反转状态调节"):
            inferred.update(("crowding_filter", "regime"))
        elif tier in ("crowding_core", "个股高位派发踩踏排雷", "crowding_tail_warning") or str(tier).startswith("crowding_track1_"):
            inferred.add("crowding_filter")
        elif str(tier).startswith("crowding_track2_"):
            inferred.add("regime")
        forbidden.update(("linear", "risk_filter", "conditional"))
    elif category == "market_regime":
        inferred = {"regime"}
        forbidden.update(set(USAGES) - inferred)
    elif category is None:
        inferred = set()
    else:
        inferred = set()
        reasons.append("未识别的因子类别")
    if (not conditional and category in ("alpha_rank", "risk_control", "crowding")
            and re.search("树模型|GBDT|浅树", notes, re.I) and "tree" not in forbidden):
        inferred.add("tree")

    allowed = sets["allowed_uses"] if "allowed_uses" in row else inferred
    if "allowed_uses" in row and allowed & forbidden:
        reasons.append("有明确许可与禁用冲突")
    if "conditional" in allowed and not conditional:
        reasons.append("缺少状态开关")
    if category == "alpha_rank" and str(tier).startswith(("crowding_", "risk_control_")):
        reasons.append("选股类别与准入档位冲突")
    if category in ("risk_control", "crowding") and str(tier).startswith(("alpha_", "tier_a_")):
        reasons.append("辅助类别与选股档位冲突")
    if ((category == "risk_control" and str(tier).startswith("crowding_"))
            or (category == "crowding" and str(tier).startswith("risk_control_"))):
        reasons.append("风控与拥挤准入档位冲突")
    allowed = allowed - forbidden
    if not allowed and not reasons:
        reasons.append("未确认可用角色")

    # 只对明确登记的期限归桶。保留历史终审的单期与多期差异，不从窗口名猜测。
    primary = row.get("primary_horizon")
    source = "事前登记" if primary is not None else "主期限未登记"
    approved = []
    if tier == "alpha_track_a_leader_flow_h20_reviewed":
        approved = [20]
    elif tier == "tier_a_all_weather_h10_h20":
        approved = [10, 20]
    elif "H5 与 H20 均通过" in notes:
        approved = [5, 20]
    elif re.search(r"主评\s*H5\b", notes):
        approved = [5]
    if primary is not None and (type(primary) is not int or primary not in HORIZONS):
        reasons.append("登记期限不合法")
        primary = None
    elif primary is not None and approved and primary not in approved:
        reasons.append("登记期限与终审不一致")
    elif primary is None and len(approved) == 1:
        primary = approved[0]
        source = "历史终审"
    elif primary is None and approved:
        source = "多期终审，未指定唯一主期"

    if reasons:
        allowed = set()
        bucket = "用途待核"
    elif conditional:
        bucket = CONDITIONAL_BUCKET
    elif "linear" not in allowed:
        bucket = "辅助-风控择时" if category != "alpha_rank" else "选股-模型特征"
    elif primary is not None:
        bucket = f"选股-预测H{primary}"
    elif approved:
        bucket = "选股-多期(" + "/".join(f"H{x}" for x in approved) + ")"
    else:
        bucket = "选股-主期限待核"
    return {
        "strategy_bucket": bucket,
        "primary_horizon": primary,
        "horizon_evidence": source,
        "approved_horizons": approved,
        "diagnostic_horizon": row.get("best_horizon"),
        "allowed_uses": [key for key in USAGES if key in allowed],
        "forbidden_uses": [key for key in USAGES if key in forbidden],
        "linear_exclusions": exclusive,
        "usage_review": bool(reasons),
        "usage_reason": "，".join(reasons) if reasons else (
            "按登记用途" if "allowed_uses" in row else "按存量类别、终审与用途说明"),
    }


def strategy_bucket_for(row):
    """供入库和重建使用，不修改已有目录。"""
    return usage_profile(row)["strategy_bucket"]


def select_pool(rows, matrix, bucket="all", max_corr=.50, status="active", top_k=None, *,
                usage=None, regime_states=None, information_period=None):
    """先按用途与状态选出候选，再执行代表、相关性和数量限制。"""
    usage = resolve_usage(usage, bucket)
    if not 0 < max_corr <= 1 or (top_k is not None and (type(top_k) is not int or top_k < 1)):
        raise ValueError("相关性限额应在 (0,1]，可选数量上限应为正整数")
    matrix = matrix.tolist() if hasattr(matrix, "tolist") else matrix
    if not isinstance(matrix, list) or len(matrix) != len(rows) or any(len(row) != len(rows) for row in matrix):
        raise ValueError("相关矩阵与因子数量不符")
    if len({row["factor_id"] for row in rows}) != len(rows):
        raise ValueError("推荐候选的因子编号重复")
    if information_period is not None:
        if information_period not in ("短线", "偏短线", "中线", "长线"):
            raise ValueError("未知信息周期")
        from ..factors.signals.periods import classify
        rows = [dict(row) for row in rows]
        classify(rows)
    status_name = {"active": ACTIVE, "watch": WATCH, "dormant": DORMANT, "all": None}[status]
    states = {} if regime_states is None else regime_states
    if not isinstance(states, dict) or any(type(value) is not bool for value in states.values()):
        raise ValueError("体制状态须为编号到布尔值的映射")
    profiles = {}
    for i, row in enumerate(rows):
        if information_period and row["information_period"] != information_period:
            continue
        if row.get("_pool_blocked"):
            continue
        if (status_name is not None and row["lifecycle_status"] != status_name) or not row["is_cluster_rep"]:
            continue
        profile = usage_profile(row)
        if usage not in profile["allowed_uses"] or (bucket != "all" and bucket != profile["strategy_bucket"]):
            continue
        if not _finite(row["composite_score"]):
            raise ValueError(f"{row['factor_id']} 的综合分无效，无法对候选排序")
        if usage == "conditional":
            gate = row["applicable_regime"]
            profile["gate_state"] = ("ON" if states[gate] else "OFF") if gate in states else "UNKNOWN"
        profiles[i] = profile

    # 先选开启项，避免关闭项抢占名额或阻断同簇的可用信号。
    order = sorted(profiles, key=lambda i: (profiles[i].get("gate_state", "ON") != "ON",
                                           -rows[i]["composite_score"], rows[i]["factor_id"]))
    selected = []
    clusters = set()
    for i in order:
        row = rows[i]
        if row["cluster_id"] in clusters:
            continue
        if usage == "linear" and any(
                row["factor_id"] in profiles[j]["linear_exclusions"]
                or rows[j]["factor_id"] in profiles[i]["linear_exclusions"] for j in selected):
            continue
        if any(not _finite(matrix[i][j]) or abs(matrix[i][j]) >= max_corr for j in selected):
            continue
        selected.append(i)
        clusters.add(row["cluster_id"])
        if top_k is not None and len(selected) == top_k:
            break

    # 模型特征和排雷清单不领取线性权重。条件权重仅在已开启的子集内归一。
    weights = {}
    for i in selected:
        enabled = usage == "linear" or profiles[i].get("gate_state") == "ON"
        weights[i] = max(rows[i]["composite_score"], 1e-8) if enabled else 0.
    total = sum(weights.values())
    output = []
    for i in selected:
        row = rows[i]
        item = {key: row.get(key) for key in ("factor_id", "cn_name", "direction", "cluster_id",
                                             "rank_ic_ir", "g10_ann_excess_h00852", "recent_12m_rank_ic",
                                             "formula", "tags", "factor_category", "admission_tier",
                                             "usage_note", "applicable_usage")}
        if "admission_choices" in row:
            item["admission_choices"] = row["admission_choices"]
        item.update(profiles[i])
        item.update(usage=usage, suggested_weight=float(weights[i] / total) if total else 0.,
                    recommended_lane=USAGE_LABELS[usage],
                    score_normalization=("按登记方向对齐，逐日截面秩转至 [-1,1]"
                                         if usage in ("linear", "conditional") else "保留登记原值，按专用规则接入"))
        if usage == "conditional":
            item.update(applicable_regime=row["applicable_regime"], off_behavior=row["off_behavior"])
            item["recommended_lane"] += "，仅绑定体制开启时生效"
        output.append(item)
    return output
