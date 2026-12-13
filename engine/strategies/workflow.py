"""单家族研究的阶段复核。只读取本批输入。"""

from math import isclose

import pandas as pd
import pyarrow.parquet as pq

from .admission.objectives import objective, protection, review_case
from .admission.strategy_admission import assess_v93, audit_development
from .development.screening import screen_candidates
from .registration.freeze import final_card, registered, save_seal, verify_seal
from .registration.records import read_daily_ledger, read_json, read_oos
from .selection.independence import select_independent


def _levels(path, end, *, require_sliced=False):
    """只解码获准前缀。输入为独立两列 H00852 收盘表，须含起算锚点。"""
    days, levels = [], []
    with path.open("rb", buffering=0) as f:
        if f.readline().decode("utf-8-sig").strip() != "date,H00852":
            raise ValueError("基准表头须为 date,H00852")
        for line in f:
            stamp, _, value = line.partition(b",")
            day = stamp.decode("ascii")
            if day > end:
                break
            days.append(day)
            levels.append(float(value))
            if day == end:
                if require_sliced and f.tell() != path.stat().st_size:
                    raise ValueError("封存前请先将 dev_levels.csv 裁切到开发截止日")
                break
    if not days or days[-1] != end:
        raise ValueError(f"基准未覆盖获准末日 {end}")
    return pd.Series(levels, index=days, name="H00852")


def _dev_ledger(path, dates, *, peer=False):
    # 先读日期列。混入其他窗口时不打开账户收益列。
    with pq.ParquetFile(path) as data:
        schema = data.schema_arrow
        indices = (schema.pandas_metadata or {}).get("index_columns", [])
        name = "date" if "date" in schema.names else indices[0] if len(indices) == 1 else None
        if not isinstance(name, str) or name not in schema.names:
            raise ValueError("开发日表须使用 date 列或日期索引")
        observed = pd.Index(data.read(columns=[name])[name].to_pandas()).astype(str)
        if not observed.equals(dates):
            if peer:
                return None
            raise ValueError(f"{path.name} 日期与登记的 Dev 不符")
    return read_daily_ledger(path)


def _paper(batch, initial):
    paper = read_json(batch / "paper.json")
    roles = {row["id"]: row.get("role", "candidate") for row in paper}
    if any(roles.get(k) != role for k, role in initial["arms"].items()):
        raise ValueError("纸面记录须包括正式家族各臂，角色与初始卡相符")
    return paper


def screen(batch):
    initial, plan = registered(batch)
    return screen_candidates(_paper(batch, initial), plan["policy"])


def develop(batch):
    initial, plan = registered(batch)
    a, b = initial["split"]["dev"]
    levels = _levels(batch / "dev_levels.csv", b)
    dates = levels.loc[a:b].index
    trials = _dev_ledger(batch / "trial_returns.parquet", dates)
    audit, market = audit_development(initial, trials, levels)
    accounts = read_json(batch / "accounts.json")
    policy = objective(initial)
    protected = policy["kind"] != "return"
    comparison = {k: protection(trials[k], trials[initial["reference"]], policy)
                  for k in plan["priority"]} if protected else {}
    # 正式家族的年化超额只取真实费后日账。允许另列其他纸面路径的完整复核。
    for account in accounts:
        key = account["id"]
        account.pop("objective_pass", None)
        if protected and key in comparison:
            account["objective_pass"] = comparison[key]["passed"]
        if initial["arms"].get(key) != "candidate":
            continue
        annual = float((trials[key] - market).mean() * 252)
        declared = account.get("net_excess")
        if declared is not None and (type(declared) not in (int, float)
                                     or not isclose(declared, annual, abs_tol=1e-12)):
            raise ValueError(f"{key} 声明超额与逐日账户不符")
        account["net_excess"] = annual
    # 有日账但没有复核结论属于待核验，不能列作尚未模拟。
    recorded = {row["id"] for row in accounts}
    for key in plan["priority"]:
        if key not in recorded:
            accounts.append({"id": key, "net_excess": float((trials[key] - market).mean() * 252)})
    paper = _paper(batch, initial)
    if (batch / "screen.json").is_file() and read_json(batch / "screen.json") != screen_candidates(paper, plan["policy"]):
        raise ValueError("纸面分层记录已改变，须核对原抽检安排")
    pairing = screen_candidates(paper, plan["policy"], accounts)
    passed = [k for k in plan["priority"] if k in pairing["passed_ids"]]
    reasons = []
    if not passed:
        reasons.append("D1_no_confirmed_candidate")
    if audit["F2"] and not protected:
        reasons.append("F2")
        passed = []
    if audit["plateau"] and not protected:
        passed = [k for k in passed if k == initial["fallback_candidate"]]
        if not passed:
            reasons.append("plateau_fallback")
    selection = None
    if plan["queue"] == "new":
        peer_file = batch / "active_returns.parquet"
        if plan["active"] and peer_file.is_file():
            # 缺列或日历不符时让 D3 逐对标为待核，不能从现役名单删掉该对象。
            active = _dev_ledger(peer_file, dates, peer=True)
            if active is not None:
                if not set(active.columns).issubset(plan["active"]):
                    raise ValueError("现役日表含未登记的对照")
                trials = pd.concat([trials, active], axis=1)
        selection = select_independent(trials, market, priority=passed, active=plan["active"],
                                       taxonomy=plan["taxonomy"], budget=plan["budget"], min_days=plan["min_days"])
        ready = selection["selected_ids"]
    else:
        ready = passed[:plan["budget"]]
    if passed and not ready:
        reasons.append("D3_no_representative_or_budget")
    return {"queue": plan["queue"], "ready_ids": ready, "blockers": reasons, "pairing": pairing,
            "overfitting_audit": audit, "selection": selection, "objective": policy, "protection": comparison}


def seal(batch):
    initial, plan = registered(batch)
    card = final_card(batch, initial, plan)
    result = develop(batch)
    if card["nominee"] not in result["ready_ids"]:
        raise ValueError("提名尚未通过开发复核，请查看 dev 的阻断原因及逐对明细")
    # 封存逐字节计算哈希，只允许使用已裁到 Dev 末日的基准文件。
    _levels(batch / "dev_levels.csv", initial["split"]["dev"][1], require_sliced=True)
    return save_seal(batch, plan, result)


def compose_analytics(account, review_result):
    """合并逐笔核查与统计复算，保留额外压力诊断并拒绝陈旧或冲突的结论。"""
    for key in ("provenance", "leakage_audit", "delisted_audit", "interval_analytics", "stock_pnl_extremes",
                "robustness_diagnostics", "deploy_labels"):
        if not isinstance(account.get(key), dict) or not account[key]:
            raise ValueError(f"账户分析缺少 {key}")
    base = dict(account)
    extra = base.pop("overfitting_audit", {})
    if "execution_lag_sensitivity" not in extra:
        raise ValueError("须另附执行延迟诊断")
    combined = dict(review_result)
    if (base.keys() & combined.keys()) - {"admission_version"}:
        raise ValueError("账户底表含旧评级或预测复核，不能覆盖既有结论")
    if base.get("admission_version", combined["admission_version"]) != combined["admission_version"]:
        raise ValueError("账户分析版本不符")
    audit = combined["overfitting_audit"]
    if (extra.keys() & audit.keys()) - {"extreme_exclusion"}:
        raise ValueError("账户诊断与本次复算字段重名，请保留原始诊断")
    extreme = extra.get("extreme_exclusion", {})
    if "Full" in extreme and extreme["Full"] != audit["extreme_exclusion"]["Full"]:
        raise ValueError("Full 极值核查不一致")
    combined["overfitting_audit"] = {**extra, **audit,
                                      "extreme_exclusion": {**extreme, **audit["extreme_exclusion"]}}
    combined["capital_applicability"] = base["deploy_labels"]
    return {**base, **combined}


def review(batch, seal_sha256, *, forward_end=None):
    """只消费封存材料和已授权的结果表，输出需合并进 analytics 的部分。"""
    if not isinstance(seal_sha256, str) or not seal_sha256:
        raise ValueError("复核须提供外部保存的封存指纹")
    card = verify_seal(batch, seal_sha256)
    end = forward_end or card["split"]["test"][1]
    if forward_end is not None and forward_end not in card["forward_checks"]:
        raise ValueError("前向复核日不在冻结计划中")
    levels = _levels(batch / "review_levels.csv", end)
    dev = _levels(batch / "dev_levels.csv", card["split"]["dev"][1])
    if not dev.equals(levels.loc[:dev.index[-1]]):
        raise ValueError("复核基准与开发时冻结的前缀不一致")
    checks = read_json(batch / "checks.json")
    if checks["extreme_full"].get("synthetic_placeholder") is True and card.get("synthetic_demo") is not True:
        raise ValueError("真实复核须提供外部极值校准，不能沿用演练占位")
    oos = read_oos(batch, card, forward_end)
    result = assess_v93(card, card["nominee"], read_daily_ledger(batch / "trial_returns.parquet"),
                        levels, oos, prediction_checks=checks["prediction_checks"],
                        extreme_full=checks["extreme_full"], history=checks.get("history"))
    audit = result["overfitting_audit"]
    audit["extreme_exclusion"] = {"Full": checks["extreme_full"]}
    if checks.get("history") is not None:
        audit["historical_oos_2016_2020"] = checks["history"]
    result.update(synthetic_demo=card.get("synthetic_demo") is True,
                  research_eligibility=result["admission_review"]["status"],
                  research_authorization=False, registry_written=False,
                  independent_count=None, capital_applicability=None)
    result["user_review"] = review_case(result["admission_review"])
    result["user_review"]["seal_sha256"] = seal_sha256
    result["user_review"]["research_card_sha256"] = read_json(batch / "seal.json")["sha256"]["research_card.json"]
    return result
