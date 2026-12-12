"""对自己的费后收益做候选诊断，可选地核对样本外证据。全程离线。"""

from __future__ import annotations

import argparse
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd

from .overfit.diagnostics import compute_trial_dsr
from .strategy_lib.statistics import (
    compare_many_v92,
    evidence,
    information_ratio_diagnostic,
    trial_audit,
    trial_audit_v93,
)


def _unique(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise ValueError(f"JSON 字段重复: {key}")
        obj[key] = value
    return obj


def _read_json(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError(f"{path} 应为 JSON 对象")
    return data


def _daily_file(path, *, round_trip=False):
    """读取一日一行的宽表。拒绝重复列，防止 CSV 自动给重名方案改名。"""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            header = next(csv.reader(stream), [])
        if len(set(header)) != len(header) or any(not k.strip() for k in header):
            raise ValueError("CSV 列名重复或为空")
        # v9.3 逐列按写入的浮点数复原，避免近似路径被解析器提前合并。
        converters = {name: float for name in header if name != "date"} if round_trip else None
        table = pd.read_csv(path, dtype={"date": str}, converters=converters)
    elif path.suffix.lower() in (".parquet", ".pq"):
        table = pd.read_parquet(path)
    else:
        raise ValueError("仅支持 CSV 或 Parquet")
    if "date" in table.columns:
        table = table.set_index("date")
    elif table.index.name != "date" and not isinstance(table.index, pd.DatetimeIndex):
        raise ValueError("需要 date 列或命名为 date 的交易日索引")
    return table


def _calendar(table):
    if not isinstance(table, pd.DataFrame) or table.empty or not table.columns.is_unique:
        raise ValueError("输入须为非空且列名唯一的表")
    data = table.copy()
    if isinstance(data.index, pd.DatetimeIndex):
        if not data.index.equals(data.index.normalize()):
            raise ValueError("date 只能包含交易日期")
        data.index = data.index.strftime("%Y-%m-%d")
    else:
        data.index = data.index.astype(str)
    if not data.index.is_unique or not data.index.is_monotonic_increasing:
        raise ValueError("日期必须唯一并按交易日升序排列")
    if any(date.fromisoformat(d).isoformat() != d for d in data.index):
        raise ValueError("date 应为 YYYY-MM-DD")
    return data


def _check_returns(table):
    for name, values in table.items():
        # True/False 经 float 转换后会变为 100%/0%，不能作为收益进入统计。
        if (pd.api.types.is_bool_dtype(values) or pd.api.types.is_complex_dtype(values)
                or (values.dtype == object and values.map(
                    lambda x: isinstance(x, (bool, np.bool_, complex, np.complexfloating))).any())):
            raise ValueError(f"{name} 须为日收益小数，不接受布尔值或复数")


def diagnose(trials, roles, selected, blocks=12, *, benchmark=None, benchmark_name="H00852", version=None):
    """Dev 全量账本留在输入侧。全部候选使用同一组完整日期，禁止自动补缺或增删试验。"""
    trials = _calendar(trials)
    if type(blocks) is not int or blocks not in (12, 16):
        raise ValueError("登记诊断支持 12 或 16 块")
    if not isinstance(roles, dict) or set(roles) != set(trials.columns):
        raise ValueError("角色清单和试验列必须一一对应")
    if any(not isinstance(k, str) or not k.strip() or not isinstance(v, str)
           or v not in {"candidate", "baseline", "diagnostic"} for k, v in roles.items()):
        raise ValueError("每个试验应指定 candidate、baseline 或 diagnostic")
    if "roles" in trials.attrs and trials.attrs["roles"] != roles:
        raise ValueError("外部角色与 Parquet 中的角色记录不符")
    if set(roles) & {"date", "window", "excess"}:
        raise ValueError("date、window、excess 为预留字段，请更换试验列名")
    if roles.get(selected) != "candidate":
        raise ValueError("selected 必须是事前指定的候选列")
    _check_returns(trials)
    if not np.isfinite(trials.to_numpy(dtype=float)).all() or (trials.astype(float) < -1).any().any():
        raise ValueError("账本必须是完整的同窗日收益小数，不允许缺失或小于 -100%")
    if version is None:
        version = "v9.3" if benchmark is not None else "v9.2"
    if version == "v9.3":
        if not isinstance(benchmark, pd.Series) or not isinstance(benchmark_name, str) or not benchmark_name.strip():
            raise ValueError("v9.3 需提供带日期的完整基准日收益和基准名称")
        daily = _calendar(benchmark.to_frame("benchmark_return"))["benchmark_return"]
        report = trial_audit_v93(trials, roles, daily, blocks)
        # 先保留首个完全相同的账户路径，再以同一基准、同一日历计算有效秩和 DSR。
        paths = report["path_map"]
        excess = trials[list(dict.fromkeys(paths.values()))].astype(float).sub(daily.astype(float), axis=0)
        dsr = compute_trial_dsr(excess, paths[selected], report["N_eff"], full_precision=True)
        ratio = information_ratio_diagnostic({"test": trials[selected]}, {"test": daily})
        report.update(statistics_version=version, benchmark=benchmark_name, selected_trial=selected,
                      information_ratio_diagnostic=ratio, dsr=dsr, input_days=len(trials),
                      dev_range=[trials.index[0], trials.index[-1]], admission=None,
                      status="diagnostics_only", research_authorization=False)
        return report
    if version != "v9.2" or benchmark is not None or benchmark_name != "H00852":
        raise ValueError("支持 v9.3 超额诊断或 v9.2 原始收益复现，v9.2 不接收基准")
    # 只去掉开头不足整块的日期。全部列在原账本保留，DSR 与 CSCV 使用同一窗口。
    offset = len(trials) % blocks
    used = trials.iloc[offset:].astype(float)
    report = trial_audit(used, roles, blocks)
    report["pbo_cscv"]["trimmed_leading_days"] = offset
    report["pbo_cscv"].setdefault("excluded_benchmark_dates", [])
    candidates = used[[name for name in used if roles[name] == "candidate"]]
    cscv = report["pbo_cscv"]
    report["pbo_cscv"] = dict(sorted(cscv.items()))
    report["F2"] = cscv["n_oos_nonpositive"] * 10 >= 3 * cscv["n_splits"]
    report["plateau"] = cscv["pbo"] >= .50 and not report["F2"]
    dsr = compute_trial_dsr(candidates, selected, report["N_eff"], full_precision=True)
    report.update(statistics_version=version, selected_trial=selected, dsr=dsr, input_days=len(trials),
                  dev_range=[trials.index[0], trials.index[-1]],
                  admission=None, status="diagnostics_only", research_authorization=False)
    return report


def _field(checks, name, kind):
    value = checks.get(name)
    if kind == "number":
        if type(value) not in (int, float) or not np.isfinite(float(value)):
            raise ValueError(f"{name} 须为有限数值")
    elif type(value) is not kind or (kind is int and value < 0):
        raise ValueError(f"请提供有效的 {name}")
    return value


def assess(report, oos, checks):
    """用已核验的账户及审计字段检查 §7。只给出复核建议，不写策略库或签发。"""
    if report.get("statistics_version", "v9.2") != "v9.2":
        raise ValueError("旧版补充证据仅适用 v9.2，v9.3 请使用 python -m engine.strategies review")
    if not isinstance(checks, dict) or checks.get("selected") != report["selected_trial"]:
        raise ValueError("补充证据须对应 selected 候选")
    selected = report["selected_trial"]
    # 这些是外部审计的输入，缺项不能默认为通过。
    count = lambda key: _field(checks, key, int)
    flag = lambda key: _field(checks, key, bool)
    number = lambda key: _field(checks, key, "number")
    unquoted = [number("s1_unquoted_peak"), number("s4_unquoted_peak")]
    if not all(0 <= fraction <= 1 for fraction in unquoted):
        raise ValueError("未报价峰值须使用 0 至 1 的小数")
    model = _field(checks, "model_bundle", str)
    if model not in ("verified", "exempt", "failed"):
        raise ValueError("model_bundle 应为 verified、exempt 或 failed")
    if model == "exempt" and not _field(checks, "exemption_reason", str).strip():
        raise ValueError("需提供模型包豁免依据")
    card = _field(checks, "research_card_sha256", str)
    leak_rows = sum(count(k) for k in ("embargo_rows", "test_rows", "history_rows"))
    gates = {
        "H1": count("st_buys") + count("unverified_buys") == 0,
        "H2": count("delisted_at_buy_count") == 0,
        "H3": max(unquoted) <= .05,
        "H4": flag("ledger_reconciled"),
        "H5": flag("point_in_time_checked") and leak_rows == 0,
        "H6": bool(re.fullmatch(r"[0-9a-fA-F]{64}", card)) and report["roles"] == checks.get("arms"),
        "H7": model in ("verified", "exempt"),
    }
    result = {"hard_gates": gates, "failed_gates": [k for k, ok in gates.items() if not ok],
              "research_card_sha256": card, "grade": None, "status": "blocked",
              "research_authorization": False}
    if result["failed_gates"]:
        return result

    # 合并范围只按调用方提交的冻结日期，不能用 Dev 充当独立样本。
    data = _calendar(oos)
    if not {"window", "excess"}.issubset(data.columns):
        raise ValueError("样本外表需要 date、window、excess")
    _check_returns(data.drop(columns="window"))
    if not data["window"].isin(["history", "test", "forward"]).all() or "test" not in set(data["window"]):
        raise ValueError("样本外窗口必须有 test，仅能追加 history 和 forward")
    segments = {k: v for k, v in data.groupby("window", sort=False, observed=True)}
    bounds = {k: [v.index[0], v.index[-1], len(v)] for k, v in segments.items()}
    if (bounds != checks.get("windows") or
            any(type(row[2]) is not int for row in checks["windows"].values())):
        raise ValueError("样本外窗口与预登记起止或观测日数不符")
    dev_start, dev_end = report["dev_range"]
    if bounds["test"][0] <= dev_end or ("history" in bounds and bounds["history"][1] >= dev_start):
        raise ValueError("history 须早于 Dev，test 须晚于 Dev")
    if "history" not in bounds and not _field(checks, "history_unavailable_reason", str).strip():
        raise ValueError("缺少历史样本时须说明不适用原因")
    if not _field(checks, "benchmark", str).strip():
        raise ValueError("须标明日超额基准")
    mechanism = _field(checks, "mechanism", str)
    stats = evidence({k: frame["excess"] for k, frame in segments.items()},
                     count("N_test"), report["N_eff"], bool(mechanism.strip()))

    # 只有已启用的 F1 才阻断。未测历史段的 F3 明示为空。
    mode = _field(checks, "f1_mode", str)
    if mode not in ("shadow", "enforced"):
        raise ValueError("f1_mode 须为 shadow 或 enforced")
    red = min(number("stock_best_1pct"), number("day_best_1pct")) <= 0
    flags = {"F1": red and mode == "enforced", "F2": bool(report["F2"]),
             "F3": stats["F3"] if "history" in bounds else None}
    labels = {"capacity_50m": number("s4_excess") > 0,
              "small_account_top10": flag("top10_robust"),
              "small_account_top20": flag("top20_robust"),
              "exec_sensitive": number("lag_retention") < .30,
              "era_untested": "history" not in bounds}
    caps = [k for k, hit in flags.items() if hit]
    if flag("primary_metric_changed_after_dev"):
        caps.append("primary_metric_changed_after_dev")
    if not flag("predictions_checked"):
        caps.append("predictions_unconfirmed")
    grade = stats["grade"]
    status = "closed" if grade == "E0" else "watch" if grade == "E1" or caps else "eligible_for_review"
    # 不将历史未测表述为反转检验已通过。
    stats["F3"] = flags["F3"]
    result.update(status=status, grade=grade, evidence=stats, benchmark=checks["benchmark"],
                  red_flags=flags, f1_report={"mode": mode, "red": red},
                  status_caps=caps, deploy_labels=labels)

    if "baseline" not in checks and set(data) != {"window", "excess"}:
        raise ValueError("未指定 baseline 时仅提供 window 与 excess，避免遗漏对照")
    if "baseline" in checks:
        # 对照使用同窗的账户日净收益。不能拿日超额序列代替账户做回撤比较。
        baseline = _field(checks, "baseline", str)
        roles = report["roles"]
        if roles.get(baseline) != "baseline" or baseline not in data or selected not in data:
            raise ValueError("对照须提供已登记基线及选定候选的同窗账户净收益")
        columns = [c for c in data if c not in ("window", "excess", baseline)]
        if any(roles.get(c) != "candidate" for c in columns):
            raise ValueError("附加对照列必须是已登记的候选臂")
        result["comparisons"] = compare_many_v92(
            {col: {k: f[col] for k, f in segments.items()} for col in columns},
            {k: f[baseline] for k, f in segments.items()}, metric=_field(checks, "primary_metric", str))
    return result


def _example():
    """示例只生成固定种子的虚构日收益，日期为工作日示意。"""
    rng = np.random.default_rng(29)
    roles = {"A": "candidate", "B": "candidate", "Base": "baseline", "Cost": "diagnostic"}
    dev = pd.bdate_range("2023-01-02", periods=120, name="date").strftime("%Y-%m-%d")
    trials = pd.DataFrame(rng.normal(.0003, .01, (120, 4)), columns=list(roles), index=dev)
    days = pd.bdate_range("2024-01-02", periods=80, name="date").strftime("%Y-%m-%d")
    base = rng.normal(.0001, .007, len(days))
    extra = rng.normal(.0002, .003, len(days))
    oos = pd.DataFrame({"window": "test", "excess": extra, "A": base + extra, "Base": base}, index=days)
    checks = {
        "synthetic_only": True, "selected": "A", "arms": roles,
        "research_card_sha256": hashlib.sha256(b"synthetic-card").hexdigest(),
        "st_buys": 0, "unverified_buys": 0, "delisted_at_buy_count": 0,
        "s1_unquoted_peak": 0., "s4_unquoted_peak": .01, "ledger_reconciled": True,
        "embargo_rows": 0, "test_rows": 0, "history_rows": 0, "point_in_time_checked": True,
        "model_bundle": "exempt", "exemption_reason": "synthetic fixture, no trained model",
        "windows": {"test": [days[0], days[-1], len(days)]}, "N_test": 2,
        "benchmark": "synthetic Base", "mechanism": "", "predictions_checked": False,
        "history_unavailable_reason": "synthetic example only",
        "primary_metric_changed_after_dev": False, "f1_mode": "shadow",
        "stock_best_1pct": -.001, "day_best_1pct": .002, "s4_excess": -.003,
        "top10_robust": False, "top20_robust": True, "lag_retention": .2,
        "baseline": "Base", "primary_metric": "annual_excess",
    }
    return trials, roles, oos, checks


def _dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="用合成数据生成所有输入样例和报告")
    demo.add_argument("--out", type=Path, required=True, help="新的输出目录")
    run = commands.add_parser("run", help="诊断自己的开发期日收益，可附样本外证据")
    run.add_argument("--trials", type=Path, required=True, help="date 和各方案费后日收益，CSV/Parquet")
    run.add_argument("--roles", type=Path, help="试验列名到角色的 JSON，Parquet 已登记角色时可省")
    run.add_argument("--selected", required=True, help="事前选定的候选列名")
    run.add_argument("--blocks", type=int, choices=(12, 16), default=12)
    run.add_argument("--version", choices=("v9.2", "v9.3"), help="带基准默认 v9.3，无基准按 v9.2 复现")
    run.add_argument("--benchmark", type=Path, help="v9.3 逐日基准，date,benchmark_return 两列")
    run.add_argument("--benchmark-name", help="基准名称，默认 H00852，其他基准仅作诊断")
    run.add_argument("--oos", type=Path, help="可选样本外日收益表，与 --checks 同时提供")
    run.add_argument("--checks", type=Path, help="已审计字段 JSON，与 --oos 同时提供")
    run.add_argument("--out", type=Path, required=True, help="新的输出目录")
    args = cli.parse_args(argv)

    try:
        if args.command == "demo":
            trials, roles, oos, checks = _example()
            report = diagnose(trials, roles, "A")
        else:
            if bool(args.oos) != bool(args.checks):
                raise ValueError("--oos 和 --checks 须一起提供")
            if args.benchmark_name is not None and args.benchmark is None:
                raise ValueError("--benchmark-name 需要 --benchmark")
            if args.oos and (args.benchmark or args.version == "v9.3"):
                raise ValueError("--oos 只适用于 v9.2，v9.3 请使用 python -m engine.strategies review")
            benchmark = None
            if args.benchmark:
                table = _daily_file(args.benchmark, round_trip=True)
                if list(table) != ["benchmark_return"]:
                    raise ValueError("基准文件需要 date 和 benchmark_return 两列")
                benchmark = table["benchmark_return"]
            trials = _daily_file(args.trials, round_trip=benchmark is not None)
            roles = _read_json(args.roles) if args.roles else trials.attrs.get("roles")
            name = "H00852" if args.benchmark_name is None else args.benchmark_name
            report = diagnose(trials, roles, args.selected, args.blocks, benchmark=benchmark,
                              benchmark_name=name, version=args.version)
            oos = _daily_file(args.oos) if args.oos else None
            checks = _read_json(args.checks) if args.checks else None
        if checks is not None:
            report["admission"] = assess(report, oos, checks)
            report["status"] = report["admission"]["status"]
            report["synthetic_only"] = checks.get("synthetic_only") is True
        if trials.attrs.get("synthetic_only") is True:
            report["synthetic_only"] = True
        # 先完成计算和序列化，再创建新目录。绝不覆盖使用者的账本。
        content = _dump(report)
        args.out.mkdir(parents=True, exist_ok=False)
        if args.command == "demo":
            trials.to_csv(args.out / "trials.csv", index_label="date")
            oos.to_csv(args.out / "oos.csv", index_label="date")
            (args.out / "roles.json").write_text(_dump(roles), encoding="utf-8")
            (args.out / "checks.json").write_text(_dump(checks), encoding="utf-8")
        (args.out / "report.json").write_text(content, encoding="utf-8")
        print(_dump({"status": report["status"], "n_candidates": report["n_candidates"],
                     "statistics_version": report["statistics_version"],
                     "N_eff": report["N_eff"], "F2": report["F2"],
                     "synthetic_only": report.get("synthetic_only", False),
                     "report": str(args.out / "report.json")}), end="")
        return 0
    except (ValueError, TypeError, KeyError, OSError, OverflowError, ImportError) as exc:
        print(f"strategy_eval: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
