"""因子规范第 5 节。精验与登记使用同一套冻结规则，只接收已获准的汇总证据。"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import date
import json
import math
from numbers import Real
import operator
from pathlib import Path

from ..validation.registry import digest as _digest


VERSION = "v9-admission-1"
ALPHA_A = "alpha_track_a_all_weather"
ALPHA_B = "alpha_track_b_conditional_regime"
CATEGORY = {ALPHA_A: "alpha_rank", ALPHA_B: "alpha_rank", "risk_control_core": "risk_control",
            "crowding_core": "crowding", "market_regime": "market_regime"}
COMPARE = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "=": operator.eq}


def _text(row, key, options=None):
    value = row.get(key)
    if not isinstance(value, str) or not value.strip() or (options is not None and value not in options):
        raise ValueError(f"{key} 缺失或取值无效" + (f"，允许 {tuple(options)}" if options else ""))
    return value


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ValueError(f"{name} 须为有限数")
    return value


def _object(row, key):
    if not isinstance(row, dict) or not isinstance(row.get(key), dict):
        raise ValueError(f"缺少对象 {key}")
    return row[key]


def long_side_inputs(g10, g1, covered_equal, h00852):
    """同日配对后计算三种均差。四个向量必须已对齐，缺一项则整日不计。"""
    daily = []
    for row in zip(g10, g1, covered_equal, h00852, strict=True):
        if any(x is None or (isinstance(x, Real) and math.isnan(x)) for x in row):
            continue
        top, bottom, covered, index = (_number(x, "分组或基准收益") for x in row)
        daily.append((top - covered, top - bottom, top - index))
    names = ("mean_g10_minus_covered", "mean_g10_minus_g1", "mean_g10_minus_h00852")
    return {"paired_days": len(daily), **{
        key: math.fsum(values[i] for values in daily) / len(daily) if daily else None
        for i, key in enumerate(names)}}


def long_side_shares(summary):
    """多头贡献以覆盖股等权为参照。指数贡献只供比较，分母不正时均不可判定。"""
    n = summary.get("paired_days")
    if type(n) is not int or n < 0:
        raise ValueError("paired_days 需要非负整数")
    spread = _number(summary.get("mean_g10_minus_g1"), "mean_g10_minus_g1") if n else None
    shares = {}
    for base, suffix in (("covered_ew", "covered"), ("h00852", "h00852")):
        key = f"mean_g10_minus_{suffix}"
        numerator = _number(summary.get(key), key) if n else None
        shares[f"long_share_{base}"] = (_number(numerator / spread, key)
                                          if n and spread > 0 else None)
    return shares


def _dates(spec):
    # 允许既有登记的两种日期对格式。交易日历和逐日到期边界由切分入口复核。
    split = _object(spec, "train_dev_test_split")
    segments = {}
    for name in ("Train", "Dev", "Test", "Full"):
        pair = split.get(name)
        if name == "Full" and name not in split:
            pair = [segments["Train"][0], segments["Test"][1]]
        if isinstance(pair, dict):
            pair = pair.get("dates")
        if not isinstance(pair, list) or len(pair) != 2 or not all(
            isinstance(d, str) and date.fromisoformat(d).isoformat() == d for d in pair
        ) or pair[0] > pair[1]:
            raise ValueError(f"{name} 需要有效起止日期")
        segments[name] = pair.copy()
    if (segments["Train"][1] >= segments["Dev"][0] or segments["Dev"][1] >= segments["Test"][0]
            or segments["Full"] != [segments["Train"][0], segments["Test"][1]]):
        raise ValueError("Train/Dev/Test 重叠、逆序或 Full 与切分不一致")
    return segments


def admission_plan(spec: dict) -> dict:
    """在揭晓前将身份、指标口径、硬门与必备段写成一份可登记的规则清单。"""
    if not isinstance(spec, dict):
        raise ValueError("因子定义须为 JSON 对象")
    if spec.get("benchmark", "H00852") != "H00852":
        raise ValueError("本套原判据使用 H00852；自定义基准可作诊断，不能套用为标准准入")
    tier = _text(spec, "admission_tier", CATEGORY)
    category = _text(spec, "factor_category", (CATEGORY[tier],))
    scope = _text(spec, "value_scope", ("market",) if category == "market_regime" else (
        ("stock", "industry", "market") if category == "crowding" else ("stock",)))
    horizon = spec.get("primary_horizon")
    if type(horizon) is not int or horizon not in (1, 3, 5, 10, 20, 40, 60, 120):
        raise ValueError("primary_horizon 须为 1、3、5、10、20、40、60 或 120")
    if type(spec.get("direction")) is not int or spec["direction"] not in (-1, 1):
        raise ValueError("direction 必须是 +1 或 -1")
    periods = _dates(spec)
    for s in ("Train", "Dev", "Test"):
        start, end = map(date.fromisoformat, periods[s])
        if (end - start).days < horizon + 1:
            raise ValueError(f"{s} 没有成熟的 T+1+H 信号")
    for left, right in (("Train", "Dev"), ("Dev", "Test")):
        if (date.fromisoformat(periods[right][0]) - date.fromisoformat(periods[left][1])).days <= horizon:
            raise ValueError("隔离不足主期限")
    choices = spec.get("admission_choices", {})
    if not isinstance(choices, dict):
        raise ValueError("admission_choices 必须是对象")
    valid_choices = {
        ALPHA_A: {"confirmation", "replace_id", "cluster_id"},
        ALPHA_B: {"calibrated_on", "contrast_method", "observable_source", "periodicity"},
        "risk_control_core": {"tail_metric", "portfolio_metric", "novelty", "intervention"},
        "crowding_core": {"use", "tail_metric", "portfolio_metric", "calibrated_on"},
        "market_regime": {"observable_source", "hysteresis_rule", "state_target", "risk_adjusted_metric",
                          "max_switch_rate"},
    }
    unknown = choices.keys() - valid_choices[tier] - {"source_sha256"}
    if unknown:
        raise ValueError(f"未识别的申报条件 {sorted(unknown)}")
    if "source_sha256" in choices:
        source = _text(choices, "source_sha256")
        if len(source) != 64 or any(c not in "0123456789abcdef" for c in source):
            raise ValueError("source_sha256 应为小写 SHA-256")
    identity = {k: _text(spec, k) for k in ("factor_id", "formula", "batch_id")}
    identity.update(factor_category=category, value_scope=scope, admission_tier=tier, direction=spec["direction"],
                    primary_horizon=horizon, windows=spec.get("windows", []))
    if "roles" in spec:
        roles = _object(spec, "roles")
        for role in ("decision_maker", "executor", "reviewer"):
            _text(roles, role)
        identity["roles"] = deepcopy(roles)
    # 在计划里展开实际生效的阈值。后续判定逐条复用，报告不再另写近似条件。
    rules, required = {}, {}
    derived = {"retention", "long_share_covered_ew", "year_win_rate", "on_minus_off",
               "score_ratio", "dynamic_minus_static"}

    def need(segment, *keys):
        required.setdefault(segment, set()).update(keys)

    def gate(group, segment, metric, op, threshold):
        if metric not in derived:
            need(segment, metric)
        rules.setdefault(group, []).append([segment, metric, op, threshold])

    if tier == ALPHA_A:
        for s in ("Train", "Dev", "Test"):
            gate("direction", s, "rank_ic", ">", 0)
        gate("direction", "Test", "retention", ">=", .5)
        for key, floor in (("rank_ic", .02), ("rank_ic_ir", 1.5), ("orth_resid_rank_ic_ir", .60),
                           ("nw_t", 3. if choices.get("confirmation") == "formal" else 2.5)):
            gate("strength", "Full", key, ">=", floor)
        if "confirmation" in choices:
            _text(choices, "confirmation", ("formal", "standard"))
        need("Full", "complete_years", "positive_complete_years")
        gate("stability", "Full", "year_win_rate", ">=", .80)
        gate("stability", "Full", "drop_top_quarter_ic", ">", 0)
        gate("stability", "Full", "drop_top_quarter_nw_t", ">=", 2.5)
        for s in ("Full", "Test"):
            gate("stability", s, "month_win_rate", ">=", .60)
            need(s, "paired_days", "mean_g10_minus_covered", "mean_g10_minus_g1", "mean_g10_minus_h00852")
            gate("long_only", s, "g10_ann_excess_h00852", ">=", .04)
            gate("long_only", s, "monotonicity", ">=", .70)
            gate("long_only", s, "long_share_covered_ew", ">=", .35)
        gate("recent", "Full", "complete_recent_months", "=", 12)
        gate("recent", "Full", "recent_12m_rank_ic", ">", 0)
        gate("recent", "Full", "recent_12m_g10_excess_h00852", ">=", 0)
        if "replace_id" in choices or "cluster_id" in choices:
            if _text(choices, "replace_id") == identity["factor_id"]:
                raise ValueError("不能替代自身")
            _text(choices, "cluster_id")
            need("Full", "candidate_score", "representative_score", "candidate_cluster_id",
                 "representative_cluster_id", "representative_id")
            gate("novelty", "Full", "score_ratio", ">=", 1.15)
        else:
            for s in ("Full", "Test"):
                gate("novelty", s, "max_abs_corr", "<", .70)

    elif tier == ALPHA_B:
        if (spec.get("off_behavior") != "zero_weight" or spec.get("transform_type") != "conditional"
                or not isinstance(spec.get("tags"), list) or not {"条件周期生效", "状态门控"} <= set(spec["tags"])):
            raise ValueError("条件因子未绑定条件标签、conditional 或 zero_weight")
        identity.update(applicable_regime=_text(spec, "applicable_regime"), off_behavior="zero_weight")
        _text(choices, "calibrated_on", ("Train", "Dev", "Train+Dev"))
        _text(choices, "contrast_method", ("block_bootstrap", "permutation"))
        _text(choices, "observable_source")
        if _text(choices, "periodicity", ("rotation", "monthly")) == "monthly":
            gate("periodicity", "Full", "month_win_rate", ">=", .45)
            gate("periodicity", "Full", "month_win_rate", "<=", .60)
        else:
            gate("periodicity", "Full", "on_minus_off", ">", 0)
            gate("periodicity", "Full", "contrast_p", "<", .05)
        gate("on_strength", "Full", "on_share", ">=", .25)
        gate("on_strength", "Full", "on_segments", ">=", 3)
        for s in ("Full", "Test"):
            group = "on_strength" if s == "Full" else "replication"
            gate(group, s, "on_rank_ic_ir", ">=", 1.5)
            gate(group, s, "on_nw_t", ">=", 2.5)
            gate(group, s, "on_g10_ann_excess_h00852", ">=", .05)
            need(s, "on_rank_ic", "off_rank_ic")
            gate("replication", s, "on_minus_off", ">", 0)
            gate("replication", s, "contrast_p", "<", .05)
        gate("gating", "Test", "observed_off_weight_abs_max", "=", 0)
        gate("gating", "Test", "observed_missing_gate_weight_abs_max", "=", 0)

    elif category == "risk_control":
        tail = _text(choices, "tail_metric", ("extreme_auc", "brier_skill", "tail_volatility_delta",
                                              "tail_excess_h00852", "tail_excess_ew"))
        benefit = _text(choices, "portfolio_metric", ("drawdown_improvement", "sharpe_delta", "calmar_delta"))
        novelty = _text(choices, "novelty", ("low_corr", "tail_improvement"))
        _text(choices, "intervention", ("exclude", "inverse_risk"))
        for s in ("Train", "Dev", "Test"):
            gate("tail", s, "high_risk_share", ">=", .10)
            gate("tail", s, "high_risk_share", "<=", .20)
            if tail.startswith("tail_excess"):
                gate("tail", s, tail, "<=", -.05)
            elif tail == "extreme_auc":
                gate("tail", s, tail, ">=", .60)
            else:
                gate("tail", s, tail, ">", 0)
                if tail == "tail_volatility_delta":
                    gate("tail", s, "tail_p", "<", .05)
            if benefit == "drawdown_improvement":
                gate("portfolio", s, benefit, ">=", .015)
            else:
                gate("portfolio", s, benefit, ">", 0)
                gate("portfolio", s, "benefit_p", "<", .05)
            gate("portfolio", s, "annual_net_delta", ">=", -.002)
            if novelty == "low_corr":
                gate("novelty", s, "max_abs_corr", "<", .75)
            else:
                gate("novelty", s, "tail_improvement", ">", 0)
                gate("novelty", s, "tail_improvement_p", "<", .05)

    elif category == "crowding":
        use = _text(choices, "use", ("tail_exclusion", "modulation"))
        if use == "tail_exclusion":
            if "calibrated_on" in choices:
                raise ValueError("calibrated_on 仅用于状态调节型拥挤")
            if scope == "market" or horizon not in (5, 10, 20):
                raise ValueError("拥挤排除限个股或行业的 H5/H10/H20")
            tail = _text(choices, "tail_metric", ("tail_excess_h00852", "downside_vol_delta", "crash_prob_delta"))
            metric = _text(choices, "portfolio_metric", ("drawdown_improvement", "sharpe_delta"))
            for s in ("Dev", "Test"):
                gate("tail", s, "crowded_share", ">=", .10)
                gate("tail", s, "crowded_share", "<=", .20)
                gate("tail", s, tail, "<" if tail == "tail_excess_h00852" else ">", 0)
                gate("tail", s, "tail_p", "<", .05)
                gate("exclusion", s, metric, ">", 0)
        else:
            if "tail_metric" in choices:
                raise ValueError("tail_metric 仅用于尾部排除型拥挤")
            _text(choices, "calibrated_on", ("Train", "Dev", "Train+Dev"))
            metric = _text(choices, "portfolio_metric", ("drawdown_improvement", "sharpe_delta", "ic_ir_delta"))
            gate("modulation", "Test", metric, ">", 0)
            gate("modulation", "Test", "benefit_p", "<", .05)

    else:
        _text(choices, "observable_source")
        _text(choices, "hysteresis_rule")
        _text(choices, "state_target", ("volatility", "drawdown", "factor", "style"))
        _text(choices, "risk_adjusted_metric", ("sharpe", "calmar"))
        limit = _number(choices.get("max_switch_rate"), "max_switch_rate")
        if not 0 < limit < 1:
            raise ValueError("须事前指定 (0,1) 内的最大切换频率")
        gate("observable", "Test", "future_input_count", "=", 0)
        gate("state", "Test", "state_p", "<", .05)
        gate("state", "Test", "switch_rate", "<=", limit)
        need("Test", "a_full", "b_dynamic", "c_static")
        gate("utility", "Test", "dynamic_minus_static", ">", 0)

    # 完整计划和指纹一起返回。事前冻结和登记时都可复算，防止只改某一项阈值。
    for key in ("allowed_uses", "forbidden_uses", "view_version"):
        if key in spec:
            identity[key] = spec[key]
    plan = {
        "rule_version": VERSION, "identity": identity, "periods": periods, "choices": choices,
        "direction_basis": "aligned_once", "benchmark": "H00852", "return_unit": "decimal",
        "nw_lag": horizon - 1, "gates": rules, "required": {k: sorted(v) for k, v in required.items()},
    }
    if tier == ALPHA_A:
        plan.update(long_numerator="mean(G10-covered_equal)", long_denominator="mean(G10-G1)",
                    long_sample="same_valid_dates", long_periods=["Full", "Test"])
    # 原始定义的窗口、用途和判据可能被下一折复用修改。冻结结果不得引用这些可变对象。
    return {"plan": deepcopy(plan), "plan_sha256": _digest(plan)}


def _check_context(row, expected, location):
    """兼容只填写原必备项的材料。附带的因子、样本及判据标识不能与冻结清单矛盾。"""
    # 部分旧清单没有视图或折次。若多个分段自行申明，仍须相互一致。
    for key in ("family_id", "fold", "view_version", "view_sha256", "implementation_sha256", "formula_sha256"):
        if key in row:
            expected.setdefault(key, row[key])
    for key, value in expected.items():
        if key in row and (type(row[key]) is not type(value) or row[key] != value):
            raise ValueError(f"{location}.{key} 与冻结清单不一致")


def _observations(plan, evidence, context):
    """只使用冻结规则指定段的主期限统计量，派生比例均在这里复算。"""
    segments = _object(evidence, "segments")
    if set(segments) != set(plan["required"]):
        raise ValueError(f"主评样本段须为 {list(plan['required'])}，附加诊断另列")
    values = {}
    for segment, required in plan["required"].items():
        row = _object(segments, segment)
        _check_context(row, context, segment)
        if row.get("segment", segment) != segment:
            raise ValueError(f"{segment}.segment 与冻结清单不一致")
        if row.get("dates") != plan["periods"][segment] or "horizon" not in row:
            raise ValueError(f"{segment} 样本日期或主期限不一致")
        if "nw_lag" not in row and any(k.endswith("nw_t") for k in required):
            raise ValueError(f"{segment} Newey-West 滞后必须为 H−1")
        n = row.get("n_days")
        start, end = map(date.fromisoformat, row["dates"])
        if type(n) is not int or not 0 < n <= (end - start).days - row["horizon"]:
            raise ValueError(f"{segment} 缺少有效样本日数 n_days")
        metrics = values[segment] = {}
        for key in required:
            if key in {"candidate_cluster_id", "representative_cluster_id", "representative_id"}:
                expected = plan["choices"]["replace_id" if key == "representative_id" else "cluster_id"]
                metrics[key] = _text(row, key, (expected,))
                continue
            x = _number(row.get(key), f"{segment}.{key}")
            if key.endswith(("_days", "_years", "_segments", "_months", "_count")) and (
                    type(x) is not int or x < 0 or x > n):
                raise ValueError(f"{segment}.{key} 计数无效")
            if (key.endswith(("_p", "_share", "_rate")) or key in {"extreme_auc", "max_abs_corr"}) and not 0 <= x <= 1:
                raise ValueError(f"{segment}.{key} 超出 [0,1]")
            if key in {"rank_ic", "drop_top_quarter_ic", "monotonicity", "recent_12m_rank_ic",
                       "on_rank_ic", "off_rank_ic"} and abs(x) > 1:
                raise ValueError(f"{segment}.{key} 超出 [-1,1]")
            metrics[key] = x
        if "paired_days" in required:
            metrics.update(long_side_shares(metrics))
        if "complete_years" in required:
            years, positive = metrics["complete_years"], metrics["positive_complete_years"]
            if years > end.year - start.year + 1 or positive > years:
                raise ValueError("正向完整年份不能多于全部完整年份")
            if metrics["complete_recent_months"] > (end.year - start.year) * 12 + end.month - start.month:
                raise ValueError("完整近月数超过可用月份")
            metrics["year_win_rate"] = positive / years if years else None
        if "representative_score" in required:
            old = metrics["representative_score"]
            metrics["score_ratio"] = _number(metrics["candidate_score"] / old, "score_ratio") if old > 0 else None
        if "on_rank_ic" in required:
            metrics["on_minus_off"] = metrics["on_rank_ic"] - metrics["off_rank_ic"]
        if "a_full" in required:
            metrics["dynamic_minus_static"] = _number(metrics["b_dynamic"] - metrics["c_static"], "dynamic_minus_static")
            metrics["dynamic_minus_full"] = _number(metrics["b_dynamic"] - metrics["a_full"], "dynamic_minus_full")
    if plan["identity"]["admission_tier"] == ALPHA_A:
        if segments["Full"]["n_days"] < sum(segments[s]["n_days"] for s in ("Train", "Dev", "Test")):
            raise ValueError("Full 样本日数小于独立分段日数之和")
        dev = values["Dev"]["rank_ic"]
        values["Test"]["retention"] = _number(values["Test"]["rank_ic"] / dev, "retention") if dev > 0 else None
    return values


def review_eligibility(gates: dict) -> dict:
    """仅对事前定义的软指标容许缺一成，按逐项计数。未知数值、硬门均不可豁免。"""
    hard, soft = [], []
    for group, details in gates.items():
        for check in details["checks"]:
            metric = check["metric"]
            name = f"{group}/{check['segment']}/{metric}"
            if (group in {"direction", "gating", "observable"} or metric in
                    {"on_segments", "complete_recent_months", "observed_off_weight_abs_max", "future_input_count"}
                    or check["actual"] is None or not math.isfinite(check["actual"])):
                if not check["passed"]:
                    hard.append(name)
            else:
                soft.append((name, check["passed"]))
    failed = [name for name, ok in soft if not ok]
    return dict(hard_failures=hard, soft_failures=failed, soft_total=len(soft),
                soft_passed=len(soft)-len(failed),
                eligible=bool(soft and not hard and len(failed) * 10 <= len(soft)))


def evaluate_admission(spec: dict) -> dict:
    """按同一规则精验。未达标与口径缺失分开处理，终审决定不覆盖机械结果。"""
    frozen = admission_plan(spec)
    evidence = _object(spec, "admission_evidence")
    plan = _object(evidence, "plan")
    if frozen["plan_sha256"] != evidence.get("plan_sha256") or _digest(plan) != frozen["plan_sha256"]:
        raise ValueError("准入规则、公式身份、方向、主期限、切分或指纹与冻结计划不符")
    source = plan["choices"].get("source_sha256")
    if source is not None and source != spec.get("implementation_sha256"):
        raise ValueError("源文件与事前登记的 source_sha256 不一致")
    # 外层证据摘要可重算，不能靠它判断逐段拼接时有没有混入另一个因子或样本。
    context = dict(plan["identity"], plan_sha256=frozen["plan_sha256"], horizon=spec["primary_horizon"])
    _check_context(spec, context, "spec")
    for key in ("rule_version", "benchmark", "return_unit", "direction_basis", "nw_lag",
                "long_numerator", "long_denominator", "long_sample"):
        if key in plan:
            context[key] = plan[key]
    _check_context(evidence, context, "admission_evidence")
    evidence_hash = _digest(evidence)
    values = _observations(plan, evidence, context)
    gates = {}
    for group, terms in plan["gates"].items():
        checks = []
        for segment, metric, op, threshold in terms:
            actual = values[segment][metric]
            ok = actual is not None and math.isfinite(actual) and COMPARE[op](actual, threshold)
            checks.append({"segment": segment, "metric": metric, "actual": actual,
                           "op": op, "threshold": threshold, "passed": bool(ok)})
        gates[group] = {"passed": all(c["passed"] for c in checks), "checks": checks}

    # 专项、拒绝和未裁决都与机械结果同时列示，严禁把专项标成标准准入。
    decision = spec.get("admission_decision")
    if decision is not None:
        decision = _object(spec, "admission_decision")
        _check_context(decision, context, "admission_decision")
        roles = _object(spec, "roles")
        for role in ("decision_maker", "executor", "reviewer"):
            _text(roles, role)
        _text(decision, "reviewer", (roles["reviewer"],))
        _text(decision, "decision_id")
        _text(decision, "decision", ("admit", "exception", "reject"))
        _text(decision, "reason")
        _text(decision, "scope")
        if decision.get("evidence_sha256") != evidence_hash:
            raise ValueError("终审对应的精验证据指纹不一致")
    passed = all(g["passed"] for g in gates.values())
    review = review_eligibility(gates)
    review["status"] = ("full_pass" if passed else "pending_user_review" if review["eligible"]
                        and (not decision or decision["decision"] != "reject") else "failed")
    return {"rule_version": VERSION, "factor_id": spec["factor_id"], "primary_horizon": spec["primary_horizon"],
            "plan_sha256": frozen["plan_sha256"], "evidence_sha256": evidence_hash, "values": values,
            "gates": gates, "review": review, "passed": passed, "pass_count": sum(g["passed"] for g in gates.values()),
            "decision": deepcopy(decision),
            "benchmark_verified": spec.get("benchmark_verified") is True,
            "synthetic": spec.get("synthetic", False),
            "standard_admission": bool(passed and decision and decision["decision"] == "admit"
                                       and spec.get("benchmark_verified") is True and not spec.get("synthetic", False))}


def validate_admission(spec: dict) -> dict:
    """登记入口重新计算全部门槛，不相信调用方提交的通过标志。"""
    result = evaluate_admission(spec)
    if not result["passed"]:
        failed = [k for k, item in result["gates"].items() if not item["passed"]]
        raise ValueError(f"准入机械判定未通过 {failed}")
    if not result["standard_admission"]:
        raise ValueError("缺少匹配的审核批准或已核实基准；合成、专项及拒绝不能登记为标准通过")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="因子事前规则清单、精验判定与标准登记复核")
    parser.add_argument("--spec", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="生成需要事前锁定的口径和指纹")
    mode.add_argument("--validate", action="store_true", help="复核登记条件及审批指纹")
    mode.add_argument("--queue", type=Path, help="复算后另存到指定待审目录")
    parser.add_argument("--out", type=Path, help="新建输出文件。默认打印到终端")
    args = parser.parse_args(argv)
    try:
        spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
        run = admission_plan if args.plan else validate_admission if args.validate else evaluate_admission
        result = run(spec)
        if args.queue:
            from ...review_queue import queue_review
            result["review_file"] = str(queue_review("factor", result, args.spec, args.queue))
        content = json.dumps(result, allow_nan=False, ensure_ascii=False, indent=2)
        if args.out:
            with args.out.open("x", encoding="utf-8") as handle:
                handle.write(content + "\n")
        else:
            print(content)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 0 if args.plan or result["passed"] or result["review"]["status"] == "pending_user_review" else 1


if __name__ == "__main__":
    raise SystemExit(main())
