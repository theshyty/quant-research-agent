"""按一份冻结任务单回放连续账户并诊断候选。仅运行一轮，不自动提出新规则或登记入库。"""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd

from .account.simulator import AccountConfig, run_daily_backtest
from .strategy_eval import _read_json, diagnose


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _digest(path):
    value = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def _relative(path, root):
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:  # Windows 跨盘路径
        return path.resolve().as_posix()


def _demo(out, bundle, test):
    """价格、基准和角色均为固定合成输入。日期只是工作日序列。"""
    days = pd.bdate_range("2023-12-04", periods=141).strftime("%Y-%m-%d")
    sids = ["000001", "600001", "000003", "600003"]
    rng = np.random.default_rng(172)
    benchmark = 1000 * np.cumprod(1 + rng.normal(0, .005, len(days)))
    rows = []
    for i, sid in enumerate(sids):
        previous = 12 + 3 * i
        for day, level in zip(days, benchmark):
            opening = round(previous * (1 + rng.uniform(-.015, .015)), 2)
            close = round(opening * (1 + rng.uniform(-.022, .022)), 2)
            rows.append([day, sid, opening, close, 150_000_000, 1, 1, 0,
                         round(previous * 1.1, 2), round(previous * .9, 2), round(level, 4)])
            previous = close
    market = pd.DataFrame(rows, columns=[
        "date", "sid", "open", "close", "total_turnover", "eligible", "traded", "is_st",
        "limit_up", "limit_down", "benchmark",
    ])
    market.sort_values(["date", "sid"]).to_csv(out / "market.csv", index=False, lineterminator="\n")
    signal = None
    if bundle is not None:
        signal = {
            "bundle": _relative(bundle, out), "arm": "A", "horizon": 5, "weight": .8,
            "view_version": "synthetic-view-v1", "view_sha256": sha256(b"synthetic-view-v1").hexdigest(),
            "manifest_sha256": _digest(bundle / "manifest.json"),
        }
    return {
        "schema": "strategy-replay-v1", "decision": "replay_once", "decision_by": "offline_fixture",
        "id": "demo-linked" if signal else "demo-standalone", "version": "1",
        "name": "合成账户 · 可选信号" if signal else "合成账户 · 预设目标权重",
        "synthetic": True, "market": "market.csv", "market_sha256": _digest(out / "market.csv"),
        "benchmark": "Synthetic Index", "first_trade_date": days[21], "last_trade_date": days[-1],
        "test": test, "blocks": 12, "selected": "A",
        "statistics_version": "v9.3",
        "account": {
            "initial_cash": 1_000_000, "cash_reserve_ratio": .02, "min_order_notional": 1000,
            "commission_rate": .00025, "min_commission": 5, "slippage_mult": 1,
            "max_adv_participation": .05, "execution_clock": "open",
        },
        "arms": {
            "A": {"role": "candidate", "weights": {"000001": .45, "600001": .45}},
            "B": {"role": "candidate", "weights": {"000003": .45, "600003": .45}},
            "Base": {"role": "baseline", "weights": {sid: .225 for sid in sids}},
        },
        "signal": signal,
    }


def _keys(obj, expected, label):
    if not isinstance(obj, dict) or set(obj) != set(expected.split()):
        raise ValueError(f"{label} 必须准确提供以下字段 {expected}")


def _number(value):
    return type(value) in (int, float) and np.isfinite(float(value))


def _date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期必须为 YYYY-MM-DD")
    return value


def _decision(task):
    version_field = " statistics_version" if isinstance(task, dict) and "statistics_version" in task else ""
    _keys(task, "schema decision decision_by id version name synthetic market market_sha256 benchmark "
          "first_trade_date last_trade_date test blocks selected account arms signal" + version_field, "task")
    version = task.get("statistics_version", "v9.2")
    if version not in ("v9.2", "v9.3"):
        raise ValueError("statistics_version 仅支持 v9.2 或 v9.3；旧任务缺省为 v9.2")
    if task["schema"] != "strategy-replay-v1" or task["decision"] != "replay_once":
        raise ValueError("需要 strategy-replay-v1 和明确的 replay_once 决定")
    for key in ("id", "version", "name", "market", "benchmark", "decision_by", "selected"):
        if not isinstance(task[key], str) or not task[key] or task[key].strip() != task[key]:
            raise ValueError(f"{key} 必须是非空字符串且无首尾空白")
    if type(task["synthetic"]) is not bool or type(task["blocks"]) is not int or task["blocks"] not in (12, 16):
        raise ValueError("synthetic 须为布尔值，blocks 须为 12 或 16")
    if _date(task["first_trade_date"]) > _date(task["last_trade_date"]):
        raise ValueError("执行日期窗口逆序")
    test = task["test"]
    if test is not None:
        if not isinstance(test, list) or len(test) != 2 or _date(test[0]) > _date(test[1]):
            raise ValueError("test 需为 null 或预留 Test 闭区间")
        if test[0] <= task["last_trade_date"]:
            raise ValueError("预留 Test 必须晚于整个开发回放区间")

    params = task["account"]
    _keys(params, "initial_cash cash_reserve_ratio min_order_notional commission_rate min_commission "
          "slippage_mult max_adv_participation execution_clock", "account")
    if params["execution_clock"] != "open":
        raise ValueError("此回放只支持下一交易日开盘撮合")
    if any(not _number(v) or v < 0 for k, v in params.items() if k != "execution_clock"):
        raise ValueError("账户参数必须是非负有限数")
    if (params["initial_cash"] <= 1 or params["cash_reserve_ratio"] >= 1
            or not 0 < params["max_adv_participation"] <= 1 or params["commission_rate"] >= 1):
        raise ValueError("初始资金、现金预留、参与率或佣金率越界")
    config = AccountConfig.pure_alpha(**params, enforce_trade_day_buy_mask=True)
    arms = task["arms"]
    if not isinstance(arms, dict):
        raise ValueError("arms 必须是对象")
    roles = {}
    for name, arm in arms.items():
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name) or name in {"date", "window", "excess"}:
            raise ValueError(f"无效或保留的试验列名 {name}")
        _keys(arm, "role weights", name)
        if arm["role"] not in ("candidate", "baseline", "diagnostic"):
            raise ValueError(f"未知试验角色 {name}")
        roles[name] = arm["role"]
        weights = arm["weights"]
        if (not isinstance(weights, dict) or any(not _number(v) or v < 0 for v in weights.values())
                or sum(weights.values()) > 1 - config.cash_reserve_ratio + 1e-12):
            raise ValueError(f"{name} 权重须非负，合计不得超过扣除现金预留后的仓位")
    if list(roles.values()).count("candidate") < (1 if version == "v9.3" else 2):
        raise ValueError("v9.3 至少需要一个候选；v9.2 至少需要两个候选")
    if version == "v9.2" and "baseline" not in roles.values():
        raise ValueError("v9.2 回放至少需要一个基线账户")
    if roles.get(task["selected"]) != "candidate":
        raise ValueError("selected 必须事前指定一个候选")
    return config, roles


def _market(path, task):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            header = next(csv.reader(stream), [])
        if len(set(header)) != len(header):
            raise ValueError("行情 CSV 含重名列")
        data = pd.read_csv(path, dtype={"date": str, "sid": str})
    elif path.suffix.lower() in (".parquet", ".pq"):
        data = pd.read_parquet(path)
    else:
        raise ValueError("行情只支持 CSV 或 Parquet")
    flags = ["eligible", "traded", "is_st"]
    numeric = ["open", "close", "total_turnover", "limit_up", "limit_down", "benchmark"]
    fields = ["date", "sid", *flags, *numeric]
    if not data.columns.is_unique or set(fields) - set(data):
        raise ValueError(f"行情须包含唯一列 {fields}")
    data = data[fields].copy()
    if (data.empty or data[["date", "sid", *flags, "benchmark"]].isna().any().any()
            or data.duplicated(["date", "sid"]).any()):
        raise ValueError("行情不能为空、缺少日期/证券/状态/基准或重复 date + sid")
    if not all(isinstance(sid, str) and sid.strip() == sid and sid for sid in data["sid"].unique()):
        raise ValueError("sid 必须是保留前导零的非空字符串")
    data["date"] = data["date"].astype(str)
    for day in data["date"].unique():
        _date(day)
    start, end = task["first_trade_date"], task["last_trade_date"]
    data = data.loc[data["date"] <= end].copy()
    dates = sorted(data["date"].unique())
    if start not in dates or end not in dates or dates.index(start) < 1:
        raise ValueError("行情须覆盖执行起止日及首个执行日前一交易日")
    if len(dates) - dates.index(start) < task["blocks"] * 5:
        raise ValueError("开发期交易日不足，每个 CSCV 块至少需要 5 日")
    if len(data) != len(dates) * data["sid"].nunique():
        raise ValueError("每个交易日须有完整的证券面板")
    if not data[flags].isin([0, 1]).all().all():
        raise ValueError("eligible、traded、is_st 只接受 0 或 1")
    if any(pd.api.types.is_bool_dtype(data[key]) or pd.api.types.is_complex_dtype(data[key]) for key in numeric):
        raise ValueError("价格、金额和基准不能为布尔值或复数")
    data[numeric] = data[numeric].astype(float)
    # 缺报价、限价或历史成交额交给账户留下受阻证据，不换价、不填容量。
    if (np.isinf(data[numeric].to_numpy()).any() or (data[numeric] < 0).any().any()
            or (data[["open", "close", "benchmark"]] <= 0).any().any()
            or ((data["limit_down"] > 0) & (data["limit_down"] >= data["limit_up"])).any()
            or (data["traded"].astype(bool) & (data["total_turnover"] == 0)).any()):
        raise ValueError("价格、成交额、限价或基准点位无效")
    traded = data["traded"].astype(bool)
    for key in ("open", "close"):
        known = data[[key, "limit_down", "limit_up"]].notna().all(axis=1) & data["limit_down"].gt(0) & data["limit_up"].gt(0)
        if (traded & known & ~data[key].between(data["limit_down"], data["limit_up"])).any():
            raise ValueError(f"{key} 越过当日限价")
    if data.groupby("date")["benchmark"].nunique().gt(1).any():
        raise ValueError("同一交易日的基准点位不一致")
    benchmark = data.groupby("date")["benchmark"].first()
    grid = data.set_index(["date", "sid"]).sort_index()
    panel = {key: grid[key].unstack("sid") for key in [*flags, *numeric[:-1]]}
    for arm in task["arms"].values():
        if set(arm["weights"]) - set(panel["close"].columns):
            raise ValueError("目标权重引用了行情中不存在的证券")
    return panel, benchmark


def _signals(task, root, panel, receipt):
    """可选。按每条信号自己的下一交易日检查时钟，拒绝把晚到的分数回填到早先的开盘。"""
    from .handoff import read

    spec = task["signal"]
    _keys(spec, "bundle arm horizon weight view_version view_sha256 manifest_sha256", "signal")
    if (not isinstance(spec["arm"], str) or spec["arm"] not in task["arms"]
            or task["arms"][spec["arm"]]["role"] != "candidate"):
        raise ValueError("信号只能覆盖指定的候选")
    if (not _number(spec["weight"]) or not 0 < spec["weight"] <= 1 - task["account"]["cash_reserve_ratio"]
            or type(spec["horizon"]) is not int or spec["horizon"] <= 0):
        raise ValueError("信号权重或期限无效")
    if not all(isinstance(spec[k], str) and spec[k].strip() for k in ("bundle", "view_version", "view_sha256")):
        raise ValueError("交接需要 bundle、view_version、view_sha256")
    bundle = root / spec["bundle"]
    if _digest(bundle / "manifest.json") != spec["manifest_sha256"]:
        raise ValueError("交接清单与任务冻结的文件指纹不一致")
    start, end = task["test"] or (None, None)
    scores = read(bundle, purpose="development", horizon=spec["horizon"],
                  expected_view_version=spec["view_version"], expected_view_sha256=spec["view_sha256"],
                  test_start=start, test_end=end)
    receipt["inputs"]["handoff"] = scores.attrs["handoff_verification"]
    if scores["sid"].isna().any() or not scores["sid"].isin(panel["close"].columns).all():
        raise ValueError("映射需要本行情覆盖的证券级信号")
    days = list(panel["close"].index)
    first = days.index(task["first_trade_date"])
    execution = dict(zip(days[first - 1:-1], days[first:]))
    targets = {}
    for day, group in scores.groupby("signal_date"):
        if day not in execution:
            raise ValueError(f"信号日 {day} 未对应开发期内的下一交易日")
        opening = f"{execution[day]}T09:30:00+08:00"
        if any(datetime.fromisoformat(value) > datetime.fromisoformat(opening)
               for value in group["earliest_use_at"]):
            raise ValueError(f"{day} 的下一开盘早于 earliest_use_at，拒绝使用")
        first_row = group.sort_values(["score", "sid"], ascending=[False, True]).iloc[0]
        targets[day] = {
            "arm": spec["arm"], "signal_date": day, "trade_date": execution[day],
            "earliest_use_at": first_row["earliest_use_at"], "order_at": opening,
            "sid": first_row["sid"], "score": float(first_row["score"]), "weight": spec["weight"],
        }
    receipt["execution"]["signal_days_checked"] = len(targets)
    return targets


def _replay(task, panel, bench, config, targets, receipt):
    """同窗独立启动各账户。每天以未报价归零的下界净值计算费后日收益。"""
    arms = receipt["execution"]["arms"]
    orders, unfilled, pending, returns = [], [], [], {}
    selected_nav = None
    dates = list(bench.index)
    anchor = dates[dates.index(task["first_trade_date"]) - 1]
    for name, arm in task["arms"].items():
        def decide(context):
            target = targets.get(context["signal_date"])
            if target and target["arm"] == name:
                return {target["sid"]: target["weight"]}
            return arm["weights"]

        result = run_daily_backtest(panel, bench, decide, config, first_trade_date=task["first_trade_date"])
        daily = result["nav_df"]
        lower = (daily["nav"] - daily["unquoted_value"]).clip(lower=1.0)
        nav = pd.concat([pd.Series({anchor: 1.0}), lower / config.initial_cash])
        returns[name] = nav.pct_change(fill_method=None).iloc[1:]
        if name == task["selected"]:
            selected_nav = nav
        fills = result["orders_df"]
        if not fills.empty:
            orders.append(fills.assign(arm=name))
        if not result["unfilled_df"].empty:
            unfilled.append(result["unfilled_df"].assign(arm=name))
        pending.extend({"arm": name, "sid": sid, "shares": shares, "as_of": task["last_trade_date"],
                        "reason": "ST_FORCE_EXIT_PENDING"}
                       for sid, shares in result["pending_st_exit_shares"].items())
        arms[name] = {
            "orders": len(fills), "total_fees_cny": result["total_fees_cny"],
            "st_check": result["st_buy_check"], "valuation": result["valuation"],
            "unfilled": len(result["unfilled_df"]), "pending_st_exits": result["pending_st_exits"],
            "pending_st_exit_shares": result["pending_st_exit_shares"],
            "capacity_basis": result["capacity_basis"], "execution_clock": result["execution_clock"],
        }
    columns = ["arm", "signal_date", "trade_date", "sid", "side", "qty", "price",
               "notional", "fee", "commission", "reason", "execution_clock", "capacity_observations"]
    ledger = pd.concat(orders, ignore_index=True)[columns] if orders else pd.DataFrame(columns=columns)
    blocked_columns = ["arm", "signal_date", "trade_date", "sid", "side", "reason", "execution_clock", "forced_exit"]
    blocked = pd.concat(unfilled, ignore_index=True)[blocked_columns] if unfilled else pd.DataFrame(columns=blocked_columns)
    pending = pd.DataFrame(pending, columns=["arm", "sid", "shares", "as_of", "reason"])
    return pd.DataFrame(returns), selected_nav, ledger, blocked, pending


def _record(task, roles):
    params = task["account"]
    rules = "按预设权重于下一交易日开盘调整。" + json.dumps(task["arms"], ensure_ascii=False)
    signal = task["signal"]
    if signal:
        rules += (f" {signal['arm']} 遇期限 {signal['horizon']} 的信号时仅配最高分，目标权重 "
                  f"{signal['weight']}，同分按代码升序。其余日期回到预设权重。")
    record = {
        "id": task["id"], "version": task["version"], "name": task["name"], "rules": rules,
        "benchmark": task["benchmark"],
        "cost": (f"佣金率 {params['commission_rate']}，最低 {params['min_commission']} 元。"
                 f"印花税及过户费按模拟器日期表，滑点倍数 {params['slippage_mult']}，另计参与率冲击。"),
        "roles": roles, "selected": task["selected"], "start": task["first_trade_date"],
        "end": task["last_trade_date"], "tags": ["offline-replay", "dev"],
        "source": f"strategy-replay-v1 · {task['decision_by']} · market SHA-256 {task['market_sha256']}",
        "notes": "仅开发期账户回放，净值从期初 1 起算，未报价持仓按归零下界估值。未作研究准入。",
        "synthetic": task["synthetic"], "report_file": "report.json", "nav_file": "nav.csv",
    }
    if "statistics_version" in task:
        record["statistics_version"] = task["statistics_version"]
    return record


def execute(out, *, task_path=None, bundle=None, test=None):
    """写入新目录。可处理的任务失败保留停止回执，调用者据此重新决策。"""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    receipt = {
        "status": "stopped", "inputs": {}, "decision": None, "execution": {"arms": {}},
        "failures": [], "stop_reason": "invalid_or_failed_task", "research_authorization": False,
        "next_decision": "请决策者检查失败原因，另发有效任务单。不会自行补值、替换候选或重试。",
    }
    stage = "task"
    try:
        if task_path is None:
            task = _demo(out, bundle, test)
            root = out
        else:
            task_path = Path(task_path)
            receipt["inputs"]["source_task_sha256"] = _digest(task_path)
            task = _read_json(task_path)
            root = task_path.parent
        config, roles = _decision(task)
        receipt["decision"] = {k: task[k] for k in ("id", "version", "decision", "decision_by", "selected", "synthetic")}
        receipt["decision"]["roles"] = roles
        receipt["decision"]["statistics_version"] = task.get("statistics_version", "v9.2")
        stage = "market"
        source = root / task["market"]
        market_hash = _digest(source)
        receipt["inputs"]["market_sha256"] = market_hash
        if market_hash != task["market_sha256"]:
            raise ValueError("market_sha256 与冻结任务不一致")
        panel, bench = _market(source, task)
        receipt["inputs"].update(market_days=len(bench), securities=panel["close"].shape[1],
                                 dev_range=[task["first_trade_date"], task["last_trade_date"]])
        stage = "handoff"
        targets = _signals(task, root, panel, receipt) if task["signal"] is not None else {}
        # 调整副本的相对路径，避免把外部行情或交接包复制进结果目录。
        task["market"] = _relative(source, out)
        if task["signal"] is not None:
            task["signal"]["bundle"] = _relative(root / task["signal"]["bundle"], out)
        _write(out / "task.json", task)
        receipt["inputs"]["task_sha256"] = _digest(out / "task.json")
        stage = "account"
        trials, nav, orders, unfilled, pending = _replay(task, panel, bench, config, targets, receipt)
        stage = "diagnostics"
        benchmark_returns = bench.pct_change(fill_method=None).reindex(trials.index)
        version = task.get("statistics_version", "v9.2")
        report = diagnose(trials, roles, task["selected"], blocks=task["blocks"], version=version,
                          **({"benchmark": benchmark_returns, "benchmark_name": task["benchmark"]}
                             if version == "v9.3" else {}))
        report["synthetic_only"] = task["synthetic"]
        stage = "outputs"
        trials.to_csv(out / "trials.csv", index_label="date", lineterminator="\n")
        nav.rename("nav").to_csv(out / "nav.csv", index_label="date", lineterminator="\n")
        orders.to_csv(out / "orders.csv", index=False, lineterminator="\n")
        unfilled.to_csv(out / "unfilled.csv", index=False, lineterminator="\n")
        pending.to_csv(out / "pending_exits.csv", index=False, lineterminator="\n")
        benchmark_returns.rename("benchmark_return").to_csv(out / "benchmark.csv", index_label="date", lineterminator="\n")
        if targets:
            pd.DataFrame(targets.values()).to_csv(out / "signal_targets.csv", index=False, lineterminator="\n")
        _write(out / "roles.json", roles)
        _write(out / "report.json", report)
        _write(out / "records.json", [_record(task, roles)])
        receipt["execution"].update(days=len(trials), signal_days_checked=len(targets),
                                    diagnostic_status=report["status"], F2=report["F2"], statistics_version=version,
                                    benchmark=task["benchmark"], unfilled=len(unfilled), pending_exits=len(pending))
        receipt.update(status="completed", stop_reason="frozen_task_complete",
                       next_decision="请决策者复核成本、成交及诊断，再决定登记、停止或另发任务。")
    except (ValueError, TypeError, KeyError, OSError, OverflowError, AssertionError, ImportError) as exc:
        receipt["failures"].append({"stage": stage, "reason": str(exc)})
    _write(out / "receipt.json", receipt)
    return receipt


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="生成合成行情并离线回放一轮")
    demo.add_argument("--bundle", type=Path, help="仅示范接收 handoff demo 生成的 bundle")
    demo.add_argument("--test-start", help="预留 Test 起始日，开发回放不使用此段")
    demo.add_argument("--test-end", help="预留 Test 结束日")
    run = commands.add_parser("run", help="执行自己的冻结任务单")
    run.add_argument("--task", type=Path, required=True)
    for sub in (demo, run):
        sub.add_argument("--out", type=Path, required=True, help="不存在的新输出目录")
    args = cli.parse_args(argv)
    try:
        if args.command == "run":
            receipt = execute(args.out, task_path=args.task)
        else:
            test = [args.test_start, args.test_end] if args.test_start or args.test_end else None
            receipt = execute(args.out, bundle=args.bundle, test=test)
    except OSError as exc:
        print(f"strategy_replay: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": receipt["status"], "failures": receipt["failures"],
                      "receipt": str(args.out / "receipt.json"), "research_authorization": False}, ensure_ascii=False))
    return 0 if receipt["status"] == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
