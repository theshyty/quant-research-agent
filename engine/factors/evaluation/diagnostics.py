"""在冻结的逐日对照收益和可选持仓截面上评价增量。无行情读取、交易模拟或准入裁决。"""

import argparse
from collections import defaultdict
from datetime import date
import json
from pathlib import Path

import numpy as np
from scipy.stats import rankdata


from ..validation.registry import HORIZONS, digest


def _vector(values, n, name, *, missing=False, lower=None):
    if not isinstance(values, list) or len(values) != n or any(
            type(x) not in (float, int) and not (missing and x is None) for x in values):
        raise ValueError(f"{name} 必须与冻结轴等长，数值不得用布尔或字符串代替")
    result = np.asarray(values, dtype=float)
    if np.isinf(result).any() or (not missing and np.isnan(result).any()) or (
            lower is not None and (result < lower).any()):
        raise ValueError(f"{name} 存在越界或无效值")
    return result


def _annual(r):
    """输入为同一交易日历逐日收益，不能将 H 日重叠标签当作日收益。"""
    return np.expm1(np.log1p(r).mean(axis=-1) * 252)


def _arm(arm, n, tail):
    """费用以日初权益为分母，净值已扣费时只反推或核对毛收益。"""
    gross = _vector(arm["gross"], n, "gross") if "gross" in arm else None
    net = _vector(arm["net"], n, "net") if "net" in arm else None
    fees = {}
    for item in ("buy_cost", "sell_cost", "slippage"):
        fees[item] = _vector(arm.get(item, [None] * n), n, item, missing=True, lower=0.)
    complete = all(np.isfinite(x).all() for x in fees.values())
    if gross is None and (net is None or not complete):
        raise ValueError("缺少毛收益时，须提供已扣费净收益和完整费用")
    if complete:
        total = sum(fees.values())
        if gross is None:
            gross = net + total
        if net is None:
            net = gross - total
        elif not np.allclose(gross - total, net, rtol=0, atol=1e-10):
            raise ValueError("净收益和逐项费用不能核平")
    else:
        net = None
    if (gross <= -1).any() or (net is not None and (net <= -1).any()):
        raise ValueError("日收益不满足正净值条件")
    turnover = _vector(arm["one_way_turnover"], n, "one_way_turnover", lower=0)
    held = _vector([arm.get("actual_holding_days")], 1, "actual_holding_days", lower=0, missing=True)[0]
    report = dict(gross_ann_pct=float(_annual(gross) * 100),
                  actual_holding_days=float(held) if np.isfinite(held) else None,
                  fee_sum_bp={k: float(v.sum() * 10000) if np.isfinite(v).all() else None for k, v in fees.items()},
                  one_way_turnover_ann=float(turnover.mean() * 252), net_ann_pct=None,
                  max_drawdown_pct=None, worst_tail_mean_pct=None, missing_costs=not complete)
    if net is not None:
        nav = np.r_[1., np.cumprod(1 + net)]
        report.update(net_ann_pct=float(_annual(net) * 100),
                      max_drawdown_pct=float((1. - nav / np.maximum.accumulate(nav)).max() * 100))
        if tail:
            report["worst_tail_mean_pct"] = float(np.sort(net)[:int(np.ceil(n * tail))].mean() * 100)
    return report, net


def _pairs(names, summaries, net, n, sampling):
    """各臂共用同一组移动时间块，按日配对后比较几何年化。样本不足不伪造区间。"""
    block, reps = sampling["block_days"], sampling["resamples"]
    if type(reps) is not int or reps < 2 or type(sampling["seed"]) is not int or sampling["seed"] < 0:
        raise ValueError("重抽次数和非负种子须事前冻结")
    rng = np.random.default_rng(sampling["seed"])
    eligible = {arm: xs for arm, xs in net.items() if xs is not None}
    distribution = {key: [] for key in names}
    if n >= 2 * block:
        for offset in range(0, reps, 128):
            size = min(reps - offset, 128)
            starts = rng.integers(0, n - block + 1, size=(size, (n + block - 1) // block))
            idx = (starts[:, :, None] + np.arange(block)).reshape(size, -1)[:, :n]
            ann = {arm: _annual(xs[idx]) * 100 for arm, xs in eligible.items()}
            for key, (new, old) in names.items():
                if new in ann and old in ann:
                    distribution[key].extend(ann[new] - ann[old])
    result = {}
    for key, (new, old) in names.items():
        a, b = summaries[new], summaries[old]
        gross = a["gross_ann_pct"] - b["gross_ann_pct"]
        pair = dict(new=new, baseline=old, gross_delta_pp=gross, net_delta_pp=None, net_delta_interval95_pp=None,
                    fee_drag_delta_pp=None, drawdown_improvement_pp=None, worst_tail_improvement_pp=None,
                    turnover_delta=a["one_way_turnover_ann"] - b["one_way_turnover_ann"],
                    paired_net_days=0, complete_blocks=n // block)
        if new in eligible and old in eligible:
            delta = a["net_ann_pct"] - b["net_ann_pct"]
            pair.update(net_delta_pp=delta, fee_drag_delta_pp=gross - delta, paired_net_days=n,
                        drawdown_improvement_pp=b["max_drawdown_pct"] - a["max_drawdown_pct"])
            if a["worst_tail_mean_pct"] is not None:
                pair["worst_tail_improvement_pp"] = a["worst_tail_mean_pct"] - b["worst_tail_mean_pct"]
            if distribution[key]:
                pair["net_delta_interval95_pp"] = np.quantile(distribution[key], [.025, .975]).tolist()
            else:
                pair["reason"] = "少于两个完整时间块，区间待积累"
        else:
            pair["reason"] = "费用记录不完整，无法确认费后增量"
        result[key] = pair
    return result


def _weights(weights):
    if not weights or not all(isinstance(k, str) and k.strip() for k in weights):
        raise ValueError("需提供有编号的基线权重")
    w = _vector(list(weights.values()), len(weights), "factor_weights", lower=0)
    if not np.isclose(w.sum(), 1, atol=1e-10, rtol=0) or not (w > 0).all():
        raise ValueError("冻结的因子权重须为正，且总预算为 1")
    return weights


def _design(task, group, n):
    """对照角色按用途确定。只核对已冻结的实际信号权重，不补造替换臂。"""
    category, arms = task["factor_category"], group["arms"]
    if category == "market_regime":
        if set(arms) != {"full", "dynamic", "static"}:
            raise ValueError("市场状态须提供满仓、动态和等暴露静态三臂")
        exposure = {k: _vector(v["exposure"], n, "exposure", lower=0) for k, v in arms.items()}
        if any((x > 1).any() for x in exposure.values()) or not np.allclose(exposure["full"], 1) or not (
                np.allclose(exposure["static"], exposure["dynamic"].mean(), atol=1e-8, rtol=0)):
            raise ValueError("静态仓位必须逐日等于动态平均暴露，满仓臂为 1")
        return {"dynamic_vs_static": ("dynamic", "static"), "dynamic_vs_full": ("dynamic", "full")}
    if category == "alpha_rank":
        names = {"added": ("added", "base")}
        allowed = {"base", "added", "replaced", "base_full"}
        if not {"base", "added"} <= arms.keys() or not arms.keys() <= allowed:
            raise ValueError("选股须含共同样本基线和增配，可附实际替换与原池全样本")
        base = _weights(arms["base"]["factor_weights"])
        if "base_full" in arms and arms["base_full"]["factor_weights"] != base:
            raise ValueError("原池全样本与共同样本基线须为同一权重")
        candidate, w = task["factor_id"], task["candidate_weight"]
        if candidate in base or type(w) not in (int, float) or not 0 < w < 1:
            raise ValueError("候选不得已在基线内，且须有事前指定的增配预算")
        for name in ("added", "replaced"):
            if name not in arms:
                continue
            actual = _weights(arms[name]["factor_weights"])
            if name == "added":
                expected = {k: (1 - w) * v for k, v in base.items()}
            else:
                old = group.get("replaced_id")
                if old not in base or abs(base[old] - w) > 1e-10:
                    raise ValueError("实际替换对象与预算不一致")
                expected = {k: v for k, v in base.items() if k != old}
                names[name] = (name, "base")
            expected[candidate] = w
            if actual.keys() != expected.keys() or any(abs(v - actual[k]) > 1e-10 for k, v in expected.items()):
                raise ValueError("信号权重不满足同预算配对")
    elif category in ("risk_control", "crowding"):
        if not {"base", "filtered"} <= arms.keys() <= {"base", "filtered", "base_full"}:
            raise ValueError("风险或拥挤度评价须有原池和过滤/调权臂")
        names = {"filtered": ("filtered", "base")}
    else:
        raise ValueError("未识别用途")
    if "base_full" in arms:
        names["coverage_effect"] = ("base", "base_full")
    return names


def _styles(group, dates, coverage, names):
    """同日比较横截面信号秩相关和实际持仓暴露；欠缺截面时不由因子权重推断持仓。"""
    data = group.get("sections", [])
    if not data:
        return {"status": "缺逐股截面，信号、持仓与同风格组内增量不可估计"}
    days = {d: i for i, d in enumerate(dates)}
    seen = set()
    exposures = defaultdict(list)
    changes = defaultdict(list)
    within = defaultdict(list)
    industry_days = 0
    for section in data:
        d, sids = section["date"], section["sids"]
        if d not in days or d in seen or len(set(sids)) != len(sids) or any(
                not isinstance(s, str) or not s.strip() for s in sids):
            raise ValueError("截面日期须唯一且在本组日历中，证券编号须为不重复的字符串")
        seen.add(d)
        i, n = days[d], len(sids)
        if n != coverage["full"][i]:
            raise ValueError("截面证券数与原池覆盖不符")
        scores = {k: _vector(v, n, k, missing=True) for k, v in section["signals"].items()}
        if "candidate" not in scores or not (scores.keys() - {"candidate"}) <= group["arms"].keys():
            raise ValueError("风格证据缺候选信号或包含未登记的对照臂")
        common = np.isfinite(scores["candidate"])
        if common.sum() != coverage["common"][i] or any(
                not np.isfinite(x[common]).all() for x in scores.values()):
            raise ValueError("候选有效数或各臂共同样本不一致")
        weights = {k: _vector(v, n, k, lower=0.) for k, v in section.get("holdings", {}).items()}
        if not weights.keys() <= group["arms"].keys() or any(x.sum() > 1 + 1e-10 for x in weights.values()):
            raise ValueError("持仓臂缺少对应收益，或持仓权重超过预算")
        metrics = defaultdict(dict)
        for style in ("volatility", "stock_turnover", "market_cap"):
            if style not in section:
                continue
            x = _vector(section[style], n, style, lower=0, missing=True)
            valid = np.isfinite(x)
            mask = common & valid
            if mask.sum() >= 2 and np.ptp(x[mask]) > 0:
                # 直接累加居中秩的乘积，避免本机 NumPy 二维 BLAS 与运行库冲突。
                rank = rankdata(x[mask]) - (mask.sum() + 1) * .5
                for arm, score in scores.items():
                    if np.ptp(score[mask]) > 0:
                        srank = rankdata(score[mask]) - (mask.sum() + 1) * .5
                        metrics["signal_rank." + style][arm] = float(
                            (rank * srank).sum() / np.sqrt((rank ** 2).sum() * (srank ** 2).sum()))
            # 实仓以有效股票池百分位减 0.5 表示，现金暴露为零。持有缺值股票时该日留空。
            if valid.sum() >= 2 and np.ptp(x[valid]) > 0:
                rank = (rankdata(x[valid]) - .5) / valid.sum() - .5
                for arm, weight in weights.items():
                    if not weight[~valid].any():
                        metrics["position_rank." + style][arm] = float((weight[valid] * rank).sum())

        industries = section.get("industry")
        if industries is not None:
            if len(industries) != n:
                raise ValueError("行业标签需与证券轴等长")
            if all(isinstance(s, str) and s.strip() for s in industries):
                industry_days += 1
                industry = np.asarray(industries)
                for label in sorted(set(industries)):
                    mask = industry == label
                    for arm, weight in weights.items():
                        metrics["industry_weight." + label][arm] = float(weight[mask].sum())
                    active = mask[common]
                    if active.any():
                        for arm, score in scores.items():
                            rank = (rankdata(score[common]) - .5) / common.sum() - .5
                            metrics["industry_signal." + label][arm] = float(rank[active].mean())
        for metric, values in metrics.items():
            for arm, value in values.items():
                exposures[arm, metric].append(value)
            for key, (new, old) in names.items():
                if new in values and old in values:
                    changes[key, metric].append(values[new] - values[old])

        # 用同日同风格可比股票的等权收益扣除共同波动。仅作毛贡献分解，不重复年化或扣费。
        buckets = section.get("style_group")
        if buckets is not None:
            if not group.get("style_rule") or len(buckets) != n:
                raise ValueError("同风格比较需要冻结分组规则及同轴标签")
            r = _vector(section["stock_return"], n, "stock_return", missing=True)
            residual = np.full(n, np.nan)
            for bucket in {x for x in buckets if isinstance(x, str) and x.strip()}:
                matched = (np.asarray(buckets, dtype=object) == bucket) & common & np.isfinite(r)
                if matched.sum() >= 2:
                    residual[matched] = r[matched] - r[matched].mean()
            valid = np.isfinite(residual)
            for key, (new, old) in names.items():
                if key == "coverage_effect" or new not in weights or old not in weights:
                    continue
                diff = weights[new] - weights[old]
                if valid.any() and not np.any(diff[~valid]):
                    within[key].append(float((diff[valid] * residual[valid]).sum() * 10000))

    def summarize(values):
        return dict(mean=float(np.mean(values)), days=len(values))

    items = [{"arm": arm, "metric": metric, **summarize(v)} for (arm, metric), v in sorted(exposures.items())]
    delta = [{"pair": key, "metric": metric, **summarize(v)} for (key, metric), v in sorted(changes.items())]
    return dict(observed_days=len(seen), industry_days=industry_days, industry_status="有记录" if industry_days else "不可用",
                exposures=items, paired_changes=delta, style_rule=group.get("style_rule"),
                within_style_gross_daily_bp={k: summarize(v) for k, v in within.items()} or None)


def _exclusions(events, dates):
    """新增剔除相对于替代去向的逐笔毛贡献。重复命中不重复计算。"""
    if events is None:
        return {"status": "缺排雷反事实成交证据"}
    seen = set()
    repeated, missed, saved = 0, 0., 0.
    for item in events:
        key = item["date"], item["sid"]
        if key in seen or key[0] not in dates or type(item["already_excluded"]) is not bool:
            raise ValueError("排雷事件日期、证券重复或既有排除状态无效")
        seen.add(key)
        if item["already_excluded"]:
            repeated += 1
            continue
        w, kept, replacement = _vector([item[k] for k in ("weight", "if_kept", "substitute")], 3, "排雷记录")
        if not 0 < w <= 1:
            raise ValueError("反事实持仓权重越界")
        gain = (replacement - kept) * w * 10000
        missed += max(0., -gain)
        saved += max(0., gain)
    return dict(newly_excluded=len(events) - repeated, already_excluded=repeated,
                avoided_loss_bp=float(saved), missed_gain_bp=float(missed))


def evaluate(task):
    """只比较事前列出的用途、期限和对照臂。未提供的期限和真实替换均显式留空。"""
    dates, category = task["dates"], task["factor_category"]
    n = len(dates)
    if not n or sorted(set(dates)) != dates or any(date.fromisoformat(d).isoformat() != d for d in dates):
        raise ValueError("须提供完整、唯一且递增的日收益交易日历")
    for key in ("factor_id", "plan_id", "execution_rule", "cost_rule"):
        if not isinstance(task[key], str) or not task[key].strip():
            raise ValueError(f"{key} 不能为空")
    if task["evidence"] not in ("simulation", "ledger_summary") or (
            task["evidence"] == "ledger_summary" and not task.get("ledger_ref")):
        raise ValueError("声明成交账本摘要时须有可追溯的账本引用")
    main_h = task["primary_horizon"]
    if type(main_h) is not int or main_h not in HORIZONS or type(task["lookback_days"]) is not int or task["lookback_days"] < 1:
        raise ValueError("事前主期限或回看天数无效")
    tail = task.get("tail_probability")
    if (tail is not None or category in ("risk_control", "crowding")) and (
            type(tail) not in (int, float) or not 0 < tail < 1):
        raise ValueError("尾部分析必须指定有效的尾部比例")
    sampling, groups = task["bootstrap"], task["groups"]
    if not groups or type(sampling["block_days"]) is not int:
        raise ValueError("必须有成组收益及预定重抽块长")
    results = {f"H{h}": dict(role="主比较" if h == main_h else "诊断", pools={}) for h in HORIZONS}
    clocks = {}
    # 每个组和各臂的元数据都服从已冻结的交易日历与费用规则。
    plan = {k: task[k] for k in ("dates", "cost_rule", "execution_rule", "plan_id")}
    for group in groups:
        h, pool = group["horizon"], group["pool"]
        if type(h) is not int or h not in HORIZONS or pool not in ("mixed", "matched"):
            raise ValueError("比较组须指定受支持的期限和原混合池或同周期子池")
        buckets = results[f"H{h}"]["pools"]
        if pool in buckets or not group.get("baseline_id") or sampling["block_days"] < h:
            raise ValueError("同期限同池重复、缺冻结基线或时间块短于预测期")
        interval, phase = group["rebalance_every"], group["phase"]
        if type(phase) is not int or type(interval) is not int or not 0 <= phase < interval or phase >= n:
            raise ValueError("调仓周期或首个调仓相位无效")
        if clocks.setdefault(h, (interval, phase)) != (interval, phase):
            raise ValueError("同期限两种参考池必须采用同一调仓周期和相位")
        names = _design(task, group, n)
        if category == "alpha_rank" and pool == "matched":
            base = group["arms"]["base"]["factor_weights"]
            if any(type(group["member_horizons"].get(fid)) is not int or group["member_horizons"][fid] != h for fid in base):
                raise ValueError("同周期子池内存在未核定或其他期限的因子")
        coverage = {key: _vector(group[f"{key}_count"], n, key, lower=0) for key in ("common", "full")}
        if any((x % 1).any() for x in coverage.values()) or (
                coverage["common"] > coverage["full"]).any() or not coverage["common"].any():
            raise ValueError("原池与共同样本数不符或没有任何共同股票日")
        arm_results, net = {}, {}
        if any(k in group and group[k] != v for k, v in plan.items()):
            raise ValueError("比较组与冻结计划的交易日历或执行口径冲突")
        shared = plan | {k: group[k] for k in ("baseline_id", "pool", "horizon", "rebalance_every",
                                               "phase", "common_count", "full_count")}
        # 原池全样本单独用于估算覆盖效应，其股票集合本来就可不同。
        paired = [v for k, v in group["arms"].items() if k != "base_full"]
        if "universe_id" in group or any("universe_id" in arm for arm in paired):
            universe = group.get("universe_id", paired[0].get("universe_id"))
            if not universe or any(arm.get("universe_id", group.get("universe_id")) != universe for arm in paired):
                raise ValueError("配对臂的共同股票集合不一致或缺少对应标识")
        for key, arm in group["arms"].items():
            if any(k in arm and arm[k] != v for k, v in shared.items()):
                raise ValueError(f"{key} 臂的时间、样本或执行口径不一致")
            arm_results[key], net[key] = _arm(arm, n, tail)
        result = dict(baseline_id=group["baseline_id"], rebalance_every=interval, phase=phase,
                      rebalance_dates=dates[phase::interval], days=n, common_stock_days=int(coverage["common"].sum()),
                      full_stock_days=int(coverage["full"].sum()),
                      coverage=float(coverage["common"].sum() / coverage["full"].sum()),
                      zero_common_days=int((coverage["common"] == 0).sum()),
                      arms=arm_results, comparisons=_pairs(names, arm_results, net, n, sampling),
                      style=_styles(group, dates, coverage, names))
        if category != "market_regime":
            result["coverage_effect_status"] = "已配对" if "base_full" in arm_results else "缺原池全样本臂，覆盖效应未知"
        if category == "alpha_rank":
            result["replacement_status"] = "已配对" if "replaced" in names else "缺实际替换臂，替换增量未知"
            result["replaced_id"] = group.get("replaced_id") if "replaced" in names else None
            result["factor_weights"] = {key: arm["factor_weights"] for key, arm in group["arms"].items()}
        if category == "crowding":
            result["exclusions"] = _exclusions(group.get("exclusions"), dates)
        buckets[pool] = result
    for item in results.values():
        item["missing_pools"] = [p for p in ("mixed", "matched") if p not in item["pools"]]
        if set(item["pools"]) == {"mixed", "matched"}:
            mixed, matched = (item["pools"][p]["comparisons"] for p in ("mixed", "matched"))
            item["matched_minus_mixed_delta_pp"] = {
                p: matched[p]["net_delta_pp"] - mixed[p]["net_delta_pp"]
                for p in sorted(set(mixed) & set(matched))
                if p != "coverage_effect" and None not in (mixed[p]["net_delta_pp"], matched[p]["net_delta_pp"])}
    return dict(input_sha256=digest(task),
                scope="模拟诊断" if task["evidence"] == "simulation" else "所提供成交账本摘要，未在此复算成交",
                first_day=dates[0], last_day=dates[-1], horizons=results,
                **{k: v for k, v in task.items() if k in (
                    "factor_id", "factor_category", "plan_id", "lookback_days", "primary_horizon", "candidate_weight",
                    "cost_rule", "execution_rule", "ledger_ref", "bootstrap", "tail_probability")})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="冻结的逐日比较证据 JSON")
    parser.add_argument("--out", type=Path, required=True, help="新建评价 JSON 文件")
    args = parser.parse_args(argv)
    result = evaluate(json.loads(args.input.read_text(encoding="utf-8-sig")))
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
