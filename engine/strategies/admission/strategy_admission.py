"""v9.3 正式准入的计算部分。仅读入调用方提供的冻结证据，不操作策略库。"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from ...strategy_lib import statistics as stats


VERSION = "v9.3"


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("须用 YYYY-MM-DD 记录日期")
    return value


def _daily(frame, name):
    if not isinstance(frame, (pd.Series, pd.DataFrame)) or frame.empty:
        raise ValueError(f"{name} 不能为空")
    if not frame.index.is_monotonic_increasing or not frame.index.is_unique or frame.index.hasnans:
        raise ValueError(f"{name} 日期须严格升序且不重复")
    for day in frame.index:
        _day(day)


def count_test(card, selected):
    """逐次记入和本 Test 有交集的既往定案机会。当前批次按封存清单计数。"""
    start, end = card["split"]["test"]
    if not card["split"]["dev"][1] <= _day(card["design_cutoff"]) < start:
        raise ValueError("设计使用过的行情延伸至 Test，不能作为独立证据")
    if card["nominee"] != selected:
        raise ValueError("不允许在 Test 揭晓后改选其他候选")
    tested = card["test_candidates"]
    if (not isinstance(tested, list) or selected not in tested or len(set(tested)) != len(tested)
            or any(card["arms"].get(k) != "candidate" for k in tested)):
        raise ValueError("Test 清单须逐项登记唯一候选并包含拟定案者")
    reference = card["reference"]
    if reference is not None:
        if card["arms"][reference] == "candidate" and reference not in tested:
            raise ValueError("可定案底仓须计入 Test 清单")
        if not any(name != reference for name in tested):
            raise ValueError("登记同窗比较须有挑战者")
    ledger = card["prior_tests"]
    if not isinstance(ledger, list):
        raise ValueError("prior_tests 必须为冻结的历次使用清单")
    previous, used = 0, set()
    for opening in ledger:
        key, n = opening["id"], opening["count"]
        a, b = _day(opening["start"]), _day(opening["end"])
        if (not isinstance(key, str) or not key.strip() or key in used or type(n) is not int
                or n < 1 or not a <= b or b < start or a > end):
            raise ValueError("既往 Test 账目须有唯一编号、重叠日期和正整数候选数")
        previous += n
        used.add(key)
    if (type(card["N_test_prior"]) is not int or card["N_test_prior"] != previous
            or type(card["test_use"]) is not int or card["test_use"] != len(used) + 1):
        raise ValueError("N_test_prior 或 test_use 与历次 Test 记录不符")
    return previous + len(tested)


def _history(card, oos, summary):
    """整段纳入或隔离。是否可合并只取决于事前可用性和估值质量。"""
    mode = card["history_policy"]
    history = oos.loc[oos["window"].eq("history")]
    if mode == "unavailable":
        if (summary is not None or not history.empty or not isinstance(card.get("history_reason"), str)
                or not card["history_reason"].strip()):
            raise ValueError("历史不可复放须说明缺失字段，不能同时提交历史窗")
        return "unavailable"
    if mode not in ("independent", "diagnostic") or history.empty or not isinstance(summary, dict):
        raise ValueError("需要按冻结的 history_policy 完整提交历史复放记录")
    first, last = card["history_dates"]
    if (not "2016-01-04" <= first < last <= "2020-12-31"
            or [history.index[0], history.index[-1]] != [first, last]
            or not "2016-01-04" <= summary["window_start"] <= first <= last <= summary["window_end"] <= "2020-12-31"
            or type(summary["n_returns"]) is not int or len(history) != summary["n_returns"]
            or len(history) != card["history_n_returns"]):
        raise ValueError("历史收益日期或笔数与事前登记和复放汇总不符")
    peak = summary["unquoted_peak_ratio"]
    if (type(peak) not in (int, float) or not 0 <= peak <= 1
            or abs(peak - float(history["unquoted_ratio"].max())) > 1e-12):
        raise ValueError("历史未报价峰值与逐日记录不符")
    if history["unquoted_ratio"].max() > .05:
        return "valuation_excluded"
    return "used_in_research" if mode == "diagnostic" else "included"


def _ordered_windows(card, oos, levels, history):
    """连续 Test 必选。前向只允许预登记的累计窗口，绝不从有利片段中挑日子。"""
    _daily(oos, "样本外底表")
    columns = ["net_return", "benchmark_return", "excess", "unquoted_ratio"]
    if (not oos.columns.is_unique or any(t.kind not in "iuf" for t in oos[columns].dtypes)
            or not oos["window"].isin(["history", "test", "forward"]).all()
            or not np.isfinite(oos[columns].to_numpy(dtype=float)).all()
            or not oos["unquoted_ratio"].between(0, 1).all()
            or (oos[["net_return", "benchmark_return"]] <= -1).any().any()
            or not np.allclose(oos["net_return"] - oos["benchmark_return"], oos["excess"], rtol=0, atol=1e-12)):
        raise ValueError("样本外窗口、逐日费后收益、基准、未报价或超额有误")
    state = _history(card, oos, history)
    test_start, test_end = card["split"]["test"]
    windows = {"test": [test_start, test_end]}
    dates = card["forward_checks"]
    later = oos.loc[oos["window"].eq("forward")]
    looks = 0
    if not later.empty:
        end = later.index[-1]
        if end not in dates:
            raise ValueError("只能在已登记的前向检查日重新评级")
        looks = dates.index(end) + 1
        windows["forward"] = [card["forward_start"], end]
    # 锚点在窗口前一日。首个可见的基准水平不能被当作首日收益。
    market = levels.pct_change(fill_method=None)
    for window, (start, end) in windows.items():
        data = oos.loc[oos["window"].eq(window)]
        ref = market.loc[start:end]
        if (data.empty or [data.index[0], data.index[-1]] != [start, end]
                or not data.index.equals(ref.index) or not np.isfinite(ref).all()
                or not np.allclose(ref, data["benchmark_return"], rtol=0, atol=1e-12)):
            raise ValueError(f"{window} 缺交易日、前日锚或逐日基准不同")
        if data["unquoted_ratio"].max() > .05:
            raise ValueError(f"H3 {window} 未报价峰值超过 5%")
    if state == "included":
        windows["history"] = card["history_dates"]
    return {k: oos.loc[oos["window"].eq(k)] for k in windows}, state, looks


def _paired(card, selected, windows):
    """同一基线的挑战者一起复算，不能只交其中一个显著结果。"""
    metric = card["primary_metric"]
    reference = card["reference"]
    if reference is None:
        return {}

    def series(name):
        column = "net_return" if name == selected else "arm__" + name
        if any(column not in frame or frame[column].dtype.kind not in "iuf" for frame in windows.values()):
            raise ValueError(f"同窗对照缺少数值日收益 {column}")
        return {k: frame[column] for k, frame in windows.items()}

    alternatives = {name: series(name) for name in card["test_candidates"] if name != reference}
    return stats.compare_many(alternatives, series(reference), metric, seed=card["seed"])


def validate_design(card):
    """只核验开工时可知的内容。最终提名和实测值留到封存时。"""
    from .objectives import objective
    objective(card)
    if card.get("benchmark", "H00852") != "H00852":
        raise ValueError("v9.3 研究复核需使用 H00852，其他基准请使用 engine.strategy_eval 单独诊断")
    if card["admission_version"] != VERSION:
        raise ValueError("登记卡准入版本不符")
    for field in ("hypothesis", "kill_criteria", "premortem", "expected_effect"):
        if not card[field] or (isinstance(card[field], str) and not card[field].strip()):
            raise ValueError(f"登记卡缺少 {field}")
    risks = card["premortem"]
    if isinstance(risks, list) and (len(risks) < 3 or any(not str(x or "").strip() for x in risks)):
        raise ValueError("失败预演须写明至少三项风险和核对方法")
    if not isinstance(card["mechanism"], str) or type(card["seed"]) is not int or card["seed"] < 0:
        raise ValueError("mechanism 须为文本（可为空），seed 须为非负整数")
    predictions = card["predictions"]
    if (not isinstance(predictions, list) or len(predictions) < 3
            or any(not isinstance(x, str) or not x.strip() for x in predictions)
            or len({x.strip() for x in predictions}) != len(predictions)
            or type(card["non_return_prediction"]) is not int
            or not 0 <= card["non_return_prediction"] < len(predictions)):
        raise ValueError("至少三项不同预测，须标明非收益预测的下标")
    roles = card["arms"]
    if (not isinstance(roles, dict) or "candidate" not in roles.values()
            or any(not isinstance(k, str) or not k.strip() or v not in ("candidate", "baseline", "diagnostic")
                   for k, v in roles.items())):
        raise ValueError("须按顺序登记试验角色和至少一个候选")
    if card["fallback_candidate"] is not None and roles.get(card["fallback_candidate"]) != "candidate":
        raise ValueError("高原回退须是已实测的候选或 null")
    if type(card["blocks"]) is not int or card["blocks"] not in (12, 16):
        raise ValueError("v9.3 须预先指定 12 或 16 块")
    if type(card["horizon_days"]) is not int or card["horizon_days"] < 1:
        raise ValueError("隔离期须按正整数个交易日登记")
    if card["primary_metric"] not in ("annual_excess", "sharpe", "cdar"):
        raise ValueError("主判据仅限 annual_excess、sharpe、cdar，IR 仅供诊断")
    if card["reference"] is None:
        if card["primary_metric"] != "annual_excess":
            raise ValueError("无同窗基线的独立研究以年化超额为主判据")
    elif roles.get(card["reference"]) not in ("baseline", "candidate"):
        raise ValueError("同窗对照须使用登记基线或可定案底仓")
    split = card["split"]
    train_start, train_end = map(_day, split["train"])
    dev_start, dev_end = map(_day, split["dev"])
    gap_start, gap_end = map(_day, split["embargo"])
    test_start, test_end = map(_day, split["test"])
    if not train_start <= train_end < dev_start <= dev_end < gap_start <= gap_end < test_start <= test_end:
        raise ValueError("训练、开发、隔离及连续测试日期不合法")
    if card["history_policy"] == "unavailable":
        if not isinstance(card.get("history_reason"), str) or not card["history_reason"].strip():
            raise ValueError("无法复放时须事先说明缺失字段")
    elif card["history_policy"] in ("independent", "diagnostic"):
        if type(card.get("history_n_returns")) is not int or card["history_n_returns"] < 2:
            raise ValueError("须事先登记历史收益笔数")
        start, end = map(_day, card["history_dates"])
        if not "2016-01-04" <= start < end <= "2020-12-31":
            raise ValueError("历史复放日期超界")
    else:
        raise ValueError("须事先登记历史样本适用性")
    dates = card["forward_checks"]
    if not isinstance(dates, list) or dates != sorted(set(dates)):
        raise ValueError("前向检查日须事前登记、严格递增")
    if dates and not test_end < _day(card["forward_start"]) <= _day(dates[0]):
        raise ValueError("前向起点必须晚于 Test，且不晚于首次检查日")
    for day in dates:
        _day(day)


def audit_development(card, trials, benchmark_levels, *, sealed=False):
    """开发和正式复算共用同一基准口径。开发输入只能到 Dev 末日。"""
    _daily(benchmark_levels, "H00852")
    if (not isinstance(benchmark_levels, pd.Series) or benchmark_levels.dtype.kind not in "iuf"
            or benchmark_levels.isna().any() or not np.isfinite(benchmark_levels).all()
            or (benchmark_levels <= 0).any()):
        raise ValueError("基准水平须为正且有限")
    split = card["split"]
    train_end = split["train"][1]
    dev_start, dev_end = split["dev"]
    gap_start, gap_end = split["embargo"]
    days = benchmark_levels.index
    horizon = card["horizon_days"]
    if not sealed and days[-1] != dev_end:
        raise ValueError("开发基准必须准确截止 Dev 末日")
    if (train_end not in days or ((days > train_end) & (days < dev_start)).sum() < horizon
            or sealed and (gap_start not in days or gap_end not in days
                           or ((days >= gap_start) & (days <= gap_end)).sum() < horizon)):
        raise ValueError("前后两段隔离均须覆盖持有或标签期限")
    roles = card["arms"]
    if list(trials.columns) != list(roles) or trials.attrs.get("roles", roles) != roles:
        raise ValueError("试验列、顺序及角色须与冻结登记卡对应")
    dev = benchmark_levels.pct_change(fill_method=None).loc[dev_start:dev_end]
    if dev.empty or [dev.index[0], dev.index[-1]] != [dev_start, dev_end]:
        raise ValueError("基准未覆盖完整 Dev")
    ref = card["reference"]
    if ref is not None:
        control = trials[ref]
        if (control.dtype.kind not in "iuf" or control.isna().any()
                or not np.isfinite(control).all() or (control <= -1).any()):
            raise ValueError("登记的同窗对照缺少有效的开发账户日收益")
    audit = stats.trial_audit_v93(trials, roles, dev, card["blocks"])
    return audit, dev


def assess_v93(card, selected, trials, benchmark_levels, oos, *, prediction_checks, extreme_full, history=None):
    """复算一个已冻结候选的定案数据。缺证抛错，研究证据不足返回明确原因。

    benchmark_levels 是包含前日锚的 H00852 收盘水平，oos 是带窗名的收益底表。
    输出合并进 analytics，另补账户、成交和部署证据。此函数不授予 active。
    """
    validate_design(card)
    predictions = card["predictions"]
    if (not isinstance(prediction_checks, list) or len(predictions) != len(prediction_checks)
            or any(v is not None and type(v) is not bool for v in prediction_checks)):
        raise ValueError("须按登记顺序逐项核对全部预测")
    n_test = count_test(card, selected)
    audit, dev = audit_development(card, trials, benchmark_levels, sealed=True)
    audit["dev_annual_excess"] = float(252 * (trials[selected] - dev).mean())
    fallback = card["fallback_candidate"]
    windows, hist_state, looks = _ordered_windows(card, oos, benchmark_levels, history)
    # 每次预定复核计入本组全部可选者，不能只在首次跨线时记一次。
    n_test += looks * len(card["test_candidates"])
    ev = stats.evidence({k: frame["excess"] for k, frame in windows.items()},
                        n_test, audit["N_eff"], mechanism=bool(card["mechanism"].strip()))
    ev.update(history_state=hist_state, forward_looks=looks,
              dsr_scale="1/sqrt(n_obs-1)", benchmark="H00852")
    paired = _paired(card, selected, windows)

    # F1 用未舍入的校准年化超额重判，不能排除单侧不利结果。
    f1 = False
    for name in ("stock_best_1pct", "day_best_1pct"):
        row = extreme_full["core"][name]
        value = row["adjusted_annual_excess"]
        if (type(value) not in (int, float) or not np.isfinite(value)
                or row["grade"] not in ("red", "green", "yellow")
                or (row["grade"] == "red") != (value <= 0)):
            raise ValueError("极值检验分级与校准后超额不符")
        f1 |= value <= 0
    if extreme_full["F1"] is not f1:
        raise ValueError("F1 与两项核心剔除结果不符")
    flags = {"F1": f1, "F2": audit["F2"], "F3": ev["F3"]}
    blockers = []
    if audit["dev_annual_excess"] <= 0:
        blockers.append("dev_nonpositive")
    if audit["plateau"] and selected != fallback:
        blockers.append("plateau_fallback")
    if 2 * prediction_checks.count(True) <= len(predictions):
        blockers.append("prediction_majority")
    if selected in paired and paired[selected]["decision"] != "采纳":
        blockers.append("comparison")
    if ev["grade"] in ("E0", "E1"):
        blockers.append(ev["grade"])
    blockers.extend(name for name, hit in flags.items() if hit)
    from .objectives import objective, protection
    policy = objective(card)
    extra = {}
    if policy["kind"] != "return":
        ref = card["reference"]
        profiles = {"dev": protection(trials[selected], trials[ref], policy)}
        for name, frame in windows.items():
            profiles[name] = protection(frame["net_return"], frame["arm__" + ref], policy)
        extra["objective"] = dict(policy=policy, reference=ref, windows=profiles)
        if not all(item["passed"] for item in profiles.values()):
            blockers.append("protection_target")
    status = "closed" if ev["grade"] == "E0" else "watch" if blockers else "eligible_for_review"
    return {
        "admission_version": VERSION, "prediction_checks": prediction_checks,
        "overfitting_audit": audit, "evidence": ev, "red_flags": flags,
        "admission_review": {"selected": selected, "status": status, "blockers": blockers,
                             "first_blocker": blockers[0] if blockers else None, "paired": paired, **extra},
    }
