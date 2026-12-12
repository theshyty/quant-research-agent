"""开发区内按用途、期限、阈值距离分层抽检。只处理已披露的候选和复核判定。"""

import argparse
from collections import defaultdict
from datetime import date
import json
import math
from pathlib import Path
import random
import re

from scipy.stats import hypergeom

from ..validation.registry import HORIZONS, digest


def _number(value, field):
    if type(value) not in (float, int) or not (math.isfinite(value) and value >= 0):
        raise ValueError(f"{field} 须为非负有限数")
    return value


def _screen_scope(task):
    """整份快筛输出须来自同一开发前缀。纯八列的离线小样仍可使用，不能与完整凭证混用。"""
    fields = ("batch_id", "fold", "plan_sha256", "evidence")
    rows = task["candidates"]
    if not any(set(fields).intersection(row) or "Dev" in row for row in rows):
        return {}
    context = {k: rows[0].get(k) for k in fields}
    if (not isinstance(context["batch_id"], str) or not context["batch_id"].strip()
            or type(context["fold"]) is not int or context["fold"] < 1
            or not isinstance(context["plan_sha256"], str)
            or not re.fullmatch("[0-9a-f]{64}", context["plan_sha256"])
            or context["evidence"] != "development_only"):
        raise ValueError("快筛结果缺批次、折次、切分指纹或开发区凭证")
    for row in rows:
        if (type(row.get("fold")) is not int or any(row.get(k) != v or task.get(k, v) != v
                                                  for k, v in context.items())):
            raise ValueError("抽检母集混入不同批次、折次、切分版本或用途")
        dev = row.get("Dev", {})
        if (not isinstance(dev, dict) or "Test" in row or dev.get("start") != task["dev_period"][0]
                or dev.get("end") != task["screen_date"]
                or dev.get("primary", {}).get("H", row["horizon"]) != row["horizon"]):
            raise ValueError("快筛输出的开发前缀、主期限或证据范围不符")
    return context


def draw(task):
    """固定母集和抽样规则，随机不放回抽取。评审队列不附快筛结果。"""
    dates = task["calendar"]
    if not dates or sorted(set(dates)) != dates or any(date.fromisoformat(x).isoformat() != x for x in dates):
        raise ValueError("交易日历须为递增、不重复的 ISO 日期")
    day = {d: i for i, d in enumerate(dates)}
    dev_a, dev_b = task["dev_period"]
    start, end = task["review_period"]
    screen = task["screen_date"]
    test = task["test_start"]
    if not all(x in day for x in (dev_a, dev_b, screen, start, end, test)) or not (
            dev_a <= screen < start <= end <= dev_b < test):
        raise ValueError("快筛和后续复核均须在开发期内，复核不得进入正式测试")
    if not isinstance(task["review_rule"], str) or not task["review_rule"].strip():
        raise ValueError("须冻结同一套复核规则及版本")
    quota = task["quota_per_stratum"]
    if type(task["seed"]) is not int or set(quota) != {"pass", "reject"} or any(
            type(x) is not int or x < 0 for x in quota.values()):
        raise ValueError("须冻结整数种子和各通过层、拒绝层的非负整数抽样上限")
    cutoff = _number(task["near_cutoff"], "near_cutoff")
    if not task["candidates"]:
        raise ValueError("须提供快筛候选全集")
    context = _screen_scope(task)
    token = digest(task)

    # 同一编号的不同实现各保留一次。相同公式、相同期限的别名不能多次进入分母。
    fields = ("factor_id", "family", "formula_sha256", "horizon", "factor_category", "passed", "distance", "screen_date")
    unique, aliases = {}, []
    for entry in sorted(task["candidates"], key=lambda r: r["factor_id"]):
        row = {k: entry[k] for k in fields}
        if any(not isinstance(row[k], str) or not row[k].strip() for k in ("factor_id", "family")) or not (
                re.fullmatch("[0-9a-f]{64}", row["formula_sha256"]) and row["screen_date"] == screen):
            raise ValueError("候选缺编号、家族、公式版本或快筛日期不一致")
        h = row["horizon"]
        if type(h) is not int or h not in HORIZONS or row["factor_category"] not in (
                "alpha_rank", "risk_control", "crowding", "market_regime"):
            raise ValueError("候选期限或用途无效")
        if row["passed"] is None:
            if row["distance"] is not None:
                raise ValueError("待专项复核记录不能附快筛距离")
        elif type(row["passed"]) is not bool:
            raise ValueError("passed 只接受布尔值或留空待专项复核")
        else:
            _number(row["distance"], "distance")
        key = (row["formula_sha256"], h)
        if key in unique:
            if any(row[k] != unique[key][k] for k in fields[1:]):
                raise ValueError("同一公式和期限重复但判定、用途或家族冲突")
            aliases.append(dict(duplicate=row["factor_id"], retained=unique[key]["factor_id"],
                                formula_sha256=key[0], horizon=h))
            continue
        unique[key] = row

    groups = defaultdict(list)
    pending = []
    for row in unique.values():
        if row["passed"] is None:
            pending.append(row)
            continue
        zone = "near" if row["distance"] <= cutoff else "far"
        decision = "pass" if row["passed"] else "reject"
        groups[(row["factor_category"], row["horizon"], zone, decision)].append(row)
    max_h = max((key[1] for key in groups), default=0)
    if min(day[start] - day[screen] - 1, day[test] - day[dev_b] - 1) < max_h or (
            max_h and day[end] - day[start] < 1 + max_h):
        raise ValueError("快筛至复核、开发至正式测试的隔离带不足，或复核标签无法在段内成熟")

    # 确定抽中概率并留下未抽中的分母。按匿名编号打乱复核顺序。
    rng = random.Random(task["seed"])
    strata, queue = [], []
    for (category, h, zone, decision), candidates in sorted(groups.items()):
        candidates.sort(key=lambda r: r["formula_sha256"])
        size = min(len(candidates), quota[decision])
        picked = []
        for r in rng.sample(candidates, size):
            # 完整快筛的复核号绑定整份冻结记录，避免同种子、同公式的旧折回执串入新折。
            rid = digest([token if context else task["seed"], r["formula_sha256"], h])
            picked.append(rid)
            queue.append(dict(review_id=rid, **{k: r[k] for k in fields[:5]}))
        strata.append(dict(factor_category=category, horizon=h, zone=zone, decision=decision,
                           population=len(candidates), sampled=size, probability=size / len(candidates),
                           selected=picked))
    queue.sort(key=lambda r: r["review_id"])
    packet = dict(freeze_sha256=token, review_rule=task["review_rule"],
                  review_period=task["review_period"], candidates=queue)
    return dict(freeze_sha256=token, task=task, unique_units=len(unique), aliases=aliases,
                pending_special_review=pending, strata=strata, review_queue=packet)


def _count_interval(pop, n, k, tail):
    """通过超几何分布反演总体合格数，保留有限总体、不放回和全查的离散性。"""
    if n == pop:
        return k, k
    low, high = k, k + pop - n
    while low < high:
        mid = (low + high) // 2
        if hypergeom.sf(k - 1, pop, mid, n) >= tail:
            high = mid
        else:
            low = mid + 1
    lower = low
    low, high = k, k + pop - n
    while low < high:
        mid = (low + high + 1) // 2
        if hypergeom.cdf(k, pop, mid, n) >= tail:
            low = mid
        else:
            high = mid - 1
    return lower, low


def estimate(frozen, reviews):
    """按入样概率倒数估计合格数量，复核未完成时不假设随机缺失。"""
    task = frozen["task"]
    if draw(task) != frozen or reviews["freeze_sha256"] != frozen["freeze_sha256"] or (
            reviews["review_rule"] != task["review_rule"] or reviews["review_period"] != task["review_period"]):
        raise ValueError("复核凭证与冻结母集、种子、抽样结果、规则或区间不符")
    first, last = task["review_period"]
    dates = {x: i for i, x in enumerate(task["calendar"])}
    chosen = {r["review_id"]: r for r in frozen["review_queue"]["candidates"]}
    results = {}
    for r in reviews["results"]:
        rid = r["review_id"]
        if rid not in chosen or rid in results or type(r["qualified"]) is not bool:
            raise ValueError("复核结果须来自抽中单位、逐条唯一且判定为布尔值")
        # 回执可以只填复核号，另附身份、规则和版本时必须与对应候选及批次相符。
        if (any(r.get(k, v) != v for k, v in chosen[rid].items()) or
                any(r.get(k, reviews[k]) != reviews[k] for k in ("freeze_sha256", "review_rule", "review_period"))):
            raise ValueError("复核行与抽中的候选身份、期限或冻结规则冲突")
        a, b, exit_day = r["first_signal"], r["last_signal"], r["last_exit"]
        if not all(x in dates for x in (a, b, exit_day)) or not (first <= a <= b < exit_day <= last) or (
                dates[exit_day] != dates[b] + chosen[rid]["horizon"] + 1):
            raise ValueError("复核信号或 T+1+H 退出界限与冻结开发后段不符")
        _number(r["elapsed_seconds"], "elapsed_seconds")
        results[rid] = r

    # 每一层的置信区间分摊总计 5% 双侧错误率，端点合并为两个比率的保守区间。
    strata = frozen["strata"]
    tail = .025 / max(1, sum(0 < s["sampled"] < s["population"] for s in strata))
    report = []
    for s in strata:
        completed = [results[i] for i in s["selected"] if i in results]
        pop, n = s["population"], s["sampled"]
        k = sum(r["qualified"] for r in completed)
        complete = n > 0 and len(completed) == n
        report.append(dict(**{k: v for k, v in s.items() if k != "selected"},
                           reviewed=len(completed), sampled_pending=n - len(completed),
                           unreviewed=pop - len(completed), observed_qualified=k,
                           estimated_qualified=k * pop / n if complete else None,
                           qualified_interval_95=_count_interval(pop, n, k, tail) if complete else None,
                           seconds=sum(x["elapsed_seconds"] for x in completed)))

    # 漏检率的分母是所有合格候选，误杀占比的分母是所有被拒候选。
    rejected = sum(r["population"] for r in report if r["decision"] == "reject")
    population = sum(r["population"] for r in report)
    out = dict(freeze_sha256=frozen["freeze_sha256"], scope="仅开发区影子复核，不能自动入库或解锁测试",
               strata=report, unique_units=frozen["unique_units"], duplicate_rows=len(frozen["aliases"]),
               pending_special_review=len(frozen["pending_special_review"]), population=population,
               rejected=rejected, sampled=len(chosen), reviewed=len(results), unreviewed=population - len(results),
               sampled_pending=len(chosen) - len(results), seconds=sum(r["seconds"] for r in report),
               estimated_false_negatives=None, estimated_qualified=None, miss_rate=None, miss_interval_95=None,
               qualified_among_rejected=None, rejected_interval_95=None, missing_reasons=[])
    if not report or any(r["estimated_qualified"] is None for r in report):
        out["missing_reasons"].append("没有可抽检单位、存在未覆盖层或有抽中项未完成复核，无法作总体推断")
        return out
    fn = sum(r["estimated_qualified"] for r in report if r["decision"] == "reject")
    total = sum(r["estimated_qualified"] for r in report)
    out.update(estimated_false_negatives=fn, estimated_qualified=total)
    fn_lo, fn_hi = (sum(r["qualified_interval_95"][i] for r in report if r["decision"] == "reject") for i in (0, 1))
    tp_lo, tp_hi = (sum(r["qualified_interval_95"][i] for r in report if r["decision"] == "pass") for i in (0, 1))
    if total:
        out.update(miss_rate=fn / total, miss_interval_95=[
            fn_lo / (fn_lo + tp_hi) if fn_lo + tp_hi else 1.,
            fn_hi / (fn_hi + tp_lo) if fn_hi + tp_lo else 0.])
    else:
        out["missing_reasons"].append("估计合格总数为零，漏检率不可估计")
    if rejected:
        out.update(qualified_among_rejected=fn / rejected,
                   rejected_interval_95=[fn_lo / rejected, fn_hi / rejected])
    else:
        out["missing_reasons"].append("无被拒单位，误杀占比不可估计")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    sample = commands.add_parser("draw", help="冻结母集，产生独立复核队列")
    sample.add_argument("--input", type=Path, required=True)
    sample.add_argument("--queue", type=Path, required=True)
    audit = commands.add_parser("estimate", help="复核结束后计算漏检率及误杀占比")
    audit.add_argument("--frozen", type=Path, required=True)
    audit.add_argument("--reviews", type=Path, required=True)
    for sub in (sample, audit):
        sub.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.action == "draw":
        result = draw(json.loads(args.input.read_text(encoding="utf-8-sig")))
        if args.out.exists() or args.queue.resolve() == args.out.resolve():
            parser.error("冻结记录和队列须使用不同新文件")
        with args.queue.open("x", encoding="utf-8") as stream:
            json.dump(result["review_queue"], stream, ensure_ascii=False, allow_nan=False, indent=2)
    else:
        result = estimate(json.loads(args.frozen.read_text(encoding="utf-8-sig")),
                          json.loads(args.reviews.read_text(encoding="utf-8-sig")))
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
