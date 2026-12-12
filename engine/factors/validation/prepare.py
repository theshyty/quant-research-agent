"""把同折的候选、快筛结果与事前精验清单对齐成草稿。无取数、批准或登记操作。"""

import argparse
from copy import deepcopy
import json
from pathlib import Path

from ..evaluation.admission import admission_plan
from ..screening.scores import load_candidate_spec
from .registry import digest, formula_token


def prepare_request(plan, fold, members, candidates):
    if (type(fold) is not int or fold <= 0 or not isinstance(members, list) or not members
            or not all(isinstance(s, str) and s.strip() for s in members) or len(set(members)) != len(members)):
        raise ValueError("须指定折次和不重复的实际基线成员")
    selected, seen = [], set(members)
    for spec, screen, rules in candidates:
        fid = spec["factor_id"]
        family = spec.get("family_id") or spec.get("family")
        if (fid in seen or spec["batch_id"] != plan["batch_id"] or not family
                or screen.get("batch_id") != plan["batch_id"] or screen.get("factor_id") != fid
                or screen.get("family") != family or screen.get("formula_sha256") != formula_token(spec)
                or screen.get("plan_sha256") != digest(plan) or screen.get("fold") != fold
                or screen.get("evidence") != "development_only" or "Test" in screen
                or screen.get("horizon") != spec["primary_horizon"]
                or screen.get("factor_category") != spec["factor_category"]):
            raise ValueError(f"{fid} 与快筛、候选或基线不匹配")
        if rules != admission_plan(spec):
            raise ValueError(f"{fid} 的精验清单已变更")
        periods = rules["plan"]["periods"]
        if "folds" in plan:
            if fold > len(plan["folds"]) or any(
                    periods[k] != plan["folds"][fold - 1][k] for k in ("Train", "Dev", "Test")):
                raise ValueError(f"{fid} 的精验日期与原切分不符")
        for part in ("Train", "Dev"):
            start, end = periods[part]
            if part == "Dev":
                end = plan.get("screen_date", end)
            if [screen[part]["start"], screen[part]["end"]] != [start, end]:
                raise ValueError(f"{fid} 的 {part} 边界不一致")
        seen.add(fid)
        # 快筛的 plan_sha256 是切分指纹。精验批准同名字段必须使用精验规则的指纹。
        selected.append(dict(factor_id=fid, family=family, formula_sha256=screen["formula_sha256"],
                             plan_sha256=rules["plan_sha256"], screen_sha256=digest(screen),
                             periods={k: periods[k] for k in ("Train", "Dev", "Test")}))
    if not selected:
        raise ValueError("未提供候选")
    return dict(batch_id=plan["batch_id"], owner=plan["owner"], decision_id=None, fold=fold,
                roles=deepcopy(plan["roles"]), split_plan=deepcopy(plan), baseline_members=list(members), candidates=selected)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--fold", type=int, required=True)
    parser.add_argument("--baseline", type=Path, required=True, help="实际基线成员编号的 JSON 数组")
    parser.add_argument("--candidate", nargs=3, action="append", type=Path, required=True,
                        metavar=("SPEC", "SCREEN", "RULES"), help="每个候选指定一组定义、快筛结果、事前精验清单")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))

    packets = [(load_candidate_spec(s), read(f), read(r)) for s, f, r in args.candidate]
    result = prepare_request(read(args.plan), args.fold, read(args.baseline), packets)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, allow_nan=False, indent=2)
    print("已生成未批准草稿。须先由 决策者 核对完整名单、折次与基线，并提供真实决定编号。")


if __name__ == "__main__":
    main()
