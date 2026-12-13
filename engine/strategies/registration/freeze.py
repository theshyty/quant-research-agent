"""两次冻结只落本批证据。外部应另存两份回执的 SHA-256 及授权记录。"""

from datetime import datetime, timezone
import json
from pathlib import Path

from ..admission.strategy_admission import count_test, validate_design
from ..development.screening import screen_candidates
from .records import file_sha256, read_json


def write_new(path, data):
    body = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(body + "\n")


def _hashes(batch, names):
    return {name: file_sha256(batch / name) for name in names}


def register(batch):
    """冻结事前研究卡与研究计划。该阶段不打开行情或账户。"""
    initial, plan = read_json(batch / "initial_card.json"), read_json(batch / "plan.json")
    validate_design(initial)
    participants = plan.get("participants")
    if not isinstance(participants, dict) or any(
        not isinstance(participants.get(key), str) or not participants[key].strip()
        for key in ("decision_maker", "executor", "reviewer", "decision_id")
    ):
        raise ValueError("participants 须登记决策者、执行者、审核者与决定编号")
    if plan["queue"] not in ("new", "replacement", "portfolio"):
        raise ValueError("请分开登记新增、替换与组合研究")
    if plan["queue"] != "new" and not str(plan.get("target") or "").strip():
        raise ValueError("替换或组合研究须列目标")
    if type(plan["budget"]) is not int or plan["budget"] < 0:
        raise ValueError("测试预算必须是非负整数")
    priority = plan["priority"]
    candidates = {k for k, role in initial["arms"].items() if role == "candidate"}
    if not isinstance(priority, list) or len(priority) != len(candidates) or set(priority) != candidates:
        raise ValueError("优先序须逐项覆盖家族候选")
    if plan["queue"] == "new":
        active = plan["active"]
        if (not isinstance(active, list) or len(set(active)) != len(active)
                or set(initial["arms"]).intersection(active)
                or type(plan["min_days"]) is not int or plan["min_days"] < 2):
            raise ValueError("请核对现役名单、同批已选名单和最少共同交易日")
    screen_candidates([], plan["policy"])
    info = {"registered_utc": datetime.now(timezone.utc).isoformat(), "participants": participants,
            "sha256": _hashes(batch, ["initial_card.json", "plan.json"])}
    write_new(batch / "registration.json", info)
    return {"registration_sha256": file_sha256(batch / "registration.json"), **info}


def registered(batch):
    expected = read_json(batch / "registration.json")["sha256"]
    if _hashes(batch, ["initial_card.json", "plan.json"]) != expected:
        raise ValueError("初始研究卡或计划与登记时不一致")
    return read_json(batch / "initial_card.json"), read_json(batch / "plan.json")


def final_card(batch, initial, plan):
    card = read_json(batch / "research_card.json")
    if card.get("objective") != initial.get("objective"):
        raise ValueError("不得事后追加或修改保护目标")
    for key, value in initial.items():
        # 允许开放字段留到开发结束时填写，已指定的内容不能改。
        if value is None and key in ("nominee", "design_cutoff", "test_candidates"):
            continue
        if json.dumps(card.get(key), ensure_ascii=False) != json.dumps(value, ensure_ascii=False):
            raise ValueError(f"最终卡改动了初始登记 {key}")
    validate_design(card)
    count_test(card, card["nominee"])
    if len(card["test_candidates"]) > plan["budget"]:
        raise ValueError("本组定案人数超过登记预算")
    return card


def _materials(batch, plan):
    names = ["initial_card.json", "plan.json", "registration.json", "research_card.json",
             "paper.json", "accounts.json", "trial_returns.parquet", "dev_levels.csv"]
    if plan["queue"] == "new" and plan["active"]:
        names.append("active_returns.parquet")
    # 只对清单中文件逐字节取指纹，不递归扫描其他目录或寻找样本外数据。
    for kind in ("code", "inputs", "parameters", "signals"):
        files = plan["artifacts"][kind]
        if not isinstance(files, list) or not files:
            raise ValueError(f"缺少封存材料 {kind}")
        for name in files:
            if (not isinstance(name, str) or not name or Path(name).anchor or ".." in Path(name).parts
                    or not (batch / name).resolve().is_relative_to(batch.resolve())):
                raise ValueError(f"封存材料必须在本批目录内 {name}")
            key = (batch / name).resolve().relative_to(batch.resolve()).as_posix().lower()
            if key in {"checks.json", "review_levels.csv", "oos_excess.parquet", "review.json"} or (
                key.startswith("forward_") and key.endswith(".parquet")
            ):
                raise ValueError("开发封存清单不能包含样本外材料")
            names.append(name)
    return _hashes(batch, names)


def save_seal(batch, plan, development):
    info = {"sealed_utc": datetime.now(timezone.utc).isoformat(), "sha256": _materials(batch, plan),
            "development": development}
    write_new(batch / "seal.json", info)
    return {"seal_sha256": file_sha256(batch / "seal.json"),
            "research_card_sha256": info["sha256"]["research_card.json"]}


def verify_seal(batch, expected=None):
    if expected is not None and file_sha256(batch / "seal.json") != expected:
        raise ValueError("封存回执与外部保存的指纹不符")
    initial, plan = registered(batch)
    seal = read_json(batch / "seal.json")
    if _materials(batch, plan) != seal["sha256"]:
        raise ValueError("封存后研究卡或输入已变更")
    card = final_card(batch, initial, plan)
    if card["nominee"] not in seal["development"]["ready_ids"]:
        raise ValueError("提名不在已封存的待验证名单")
    return card
