"""v9.3 §3、D1。先按冻结方案安排开发期复核，再配对同配置费后账户。"""

from math import isfinite
from random import Random
import re


def _indexed(rows, name):
    """保留登记顺序，避免字典构造时静默覆盖重复试验。"""
    if not isinstance(rows, list):
        raise ValueError(f"{name} 必须为记录列表")
    result = {}
    for row in rows:
        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key.strip() or key in result:
            raise ValueError(f"{name} 需要非空且唯一的 id")
        result[key] = row
    return result


def _number(value, label):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"{label} 须为有限数值")
    return value


def _plan(paper, policy):
    """只接触纸面信息。两层独立抽取，单层预算变动不会改变另一层样本。"""
    if not isinstance(policy, dict):
        raise ValueError("缺少预登记的纸面筛选方案")
    for key in ("seed", "near_budget", "far_budget"):
        if type(policy.get(key)) is not int or policy[key] < 0:
            raise ValueError(f"{key} 须为非负整数")
    near = _number(policy.get("near_min"), "near_min")
    high = _number(policy.get("pass_min"), "pass_min")
    if near >= high:
        raise ValueError("near_min 须小于 pass_min")

    groups = {"pass": [], "near": [], "far": []}
    first, aliases = {}, {}
    for key, row in paper.items():
        role = row.get("role", "candidate")
        if role not in ("candidate", "baseline", "diagnostic"):
            raise ValueError(f"{key} 的试验角色无效")
        ir = row.get("paper_ir")
        if role == "candidate" or ir is not None:
            _number(ir, f"{key}.paper_ir")
        # 仅接受上游已核实的完整结构指纹，不从纸面或账户收益推断别名。
        fingerprint = row.get("structure_sha256")
        if fingerprint is not None and (not isinstance(fingerprint, str)
                                        or not re.fullmatch("[0-9a-fA-F]{64}", fingerprint)):
            raise ValueError(f"{key} 的 structure_sha256 无效")
        if role != "candidate":
            continue
        if fingerprint is not None:
            original = first.setdefault(fingerprint.lower(), key)
            if original != key:
                aliases[key] = original
                continue
        group = "pass" if ir >= high else "near" if ir >= near else "far"
        groups[group].append(key)

    review = sorted(groups["pass"], key=lambda k: -paper[k]["paper_ir"])
    for group in ("near", "far"):
        pool = groups[group]
        rng = Random(f"{policy['seed']}/{group}")
        review.extend(rng.sample(pool, min(policy[f"{group}_budget"], len(pool))))
    return groups, review, aliases


def _outcome(key, trial, account):
    """空值表示证据未核验。机制及登记增量由同配置账户的上游复核提供。"""
    if account is None:
        return "not_simulated"
    digest = account.get("structure_sha256")
    if digest is not None and (not isinstance(digest, str) or not trial.get("structure_sha256")
                               or digest.lower() != trial["structure_sha256"].lower()):
        raise ValueError(f"{key} 账户与纸面结构指纹不符")
    net = account.get("net_excess")
    if net is not None:
        _number(net, f"{key}.net_excess")
    checks = [account.get(k) for k in ("mechanism_pass", "increment_pass")]
    if any(v is not None and type(v) is not bool for v in checks):
        raise ValueError(f"{key} 机制和增量结论须为布尔或 null")
    if net is None or None in checks:
        return "unverified"
    benefit = account.get("objective_pass", net > 0)
    return "passed" if benefit is True and all(checks) else "failed"


def screen_candidates(paper: list[dict], policy: dict, accounts: list[dict] | None = None) -> dict:
    """D1 复核安排与同配置账户配对。两阶段使用原登记顺序、种子、分层和预算。

    paper 含 id、paper_ir，可选 role 与已核实的结构指纹 structure_sha256。
    policy 含 seed、pass_min、near_min、near_budget、far_budget。下界含等号。
    accounts 含 id、net_excess、mechanism_pass、increment_pass。未模拟省略该行。
    按唯一路径分别报配对和随机抽检计数，不估计总体错杀率。passed_ids 仅供开发复核。
    """
    trials = _indexed(paper, "paper")
    groups, review, aliases = _plan(trials, policy)
    actual = _indexed([] if accounts is None else accounts, "accounts")
    if actual.keys() - trials.keys():
        raise ValueError("账户包含未登记的试验 id")
    strata = {k: group for group, members in groups.items() for k in members}
    selected = set(review)
    rows, paired = [], {}
    for key, trial in trials.items():
        path = aliases.get(key, key)
        group = strata.get(path)
        account = actual.get(key)
        status = _outcome(key, trial, account)
        fields = {k: (account or {}).get(k) for k in ("net_excess", "mechanism_pass", "increment_pass")}
        rows.append({"id": key, "role": trial.get("role", "candidate"), "paper_ir": trial.get("paper_ir"),
                     "structure_sha256": trial.get("structure_sha256"), "group": group,
                     "selected": key in selected, "status": status if group else "non_candidate", **fields})
        if group and account is not None:
            # 结构别名只计一次，以首个实测完整的 id 报告，不给未模拟的原名代签。
            prior = paired.get(path)
            if prior is None or prior["status"] == "unverified":
                paired[path] = rows[-1]
            elif status != "unverified" and any(prior[k] != v for k, v in fields.items()):
                raise ValueError(f"{key} 与同一结构的完整账户结果不一致")

    passed = {path: row["id"] for path, row in paired.items() if row["status"] == "passed"}
    pending = {path for path, row in paired.items() if row["status"] == "unverified"}
    complete = paired.keys() - pending
    summaries = {}
    for group, members in groups.items():
        paths = set(members)
        scheduled = paths & selected
        sampled = scheduled if group != "pass" else set()
        missed = paths & passed.keys() if group != "pass" else set()
        summaries[group] = {
            "population": len(paths), "selected": len(scheduled), "not_selected": len(paths - selected),
            "sampled": len(sampled), "sampled_paired": len(sampled & complete),
            "sampled_missed": len(sampled & missed), "paired": len(paths & complete),
            "missed": len(missed), "passed": len(paths & passed.keys()),
            "unverified": len(paths & pending), "not_simulated": len(paths - paired.keys()),
        }
    counts = {k: sum(group[k] for group in summaries.values()) for k in summaries["pass"]}
    counts.update(trials=len(trials), candidates=len(strata) + len(aliases), unique_candidates=len(strata))
    frozen = {k: policy[k] for k in ("seed", "near_min", "pass_min", "near_budget", "far_budget")}
    return {"policy": frozen, "review_ids": review, "passed_ids": list(passed.values()),
            "groups": summaries, "rows": rows, "aliases": aliases, "counts": counts}
