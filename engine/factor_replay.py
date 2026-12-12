"""因子端离线任务重放：读取预设候选、生成成熟标签和执行回执，不自主研究。"""

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from engine.factor_eval import evaluate_factor, write_result
from engine.screen.labels import fixed_h_valuation, one_day_reversal


def _date(value, name):
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise ValueError(f"{name} 须为 YYYY-MM-DD")
    try:
        return pd.Timestamp(value)
    except ValueError as exc:
        raise ValueError(f"{name} 不是有效日期") from exc


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} 须为非空字符串且无首尾空白")


def _integer(value, name, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} 须为不小于 {minimum} 的整数")


def validate_task(task):
    """只接受明确授权的离线重放规格，未知字段或定义不能被静默忽略。"""
    required = {
        "schema_version", "mode", "task_id", "hypothesis", "execution_authorized", "synthetic",
        "market_file", "fields", "window", "groups", "candidates",
    }
    if not isinstance(task, dict) or set(task) != required:
        raise ValueError("task 字段须与示例任务单一致，不能缺项或增加未支持的选项")
    if type(task["schema_version"]) is not int or task["schema_version"] != 1:
        raise ValueError("只支持 schema_version=1")
    if task["mode"] != "offline_replay" or task["execution_authorized"] is not True:
        raise ValueError("须明确 mode=offline_replay 且 execution_authorized=true；不自行生成研究授权")
    if type(task["synthetic"]) is not bool:
        raise ValueError("synthetic 须为布尔值")
    for name in ("task_id", "hypothesis", "market_file"):
        _text(task[name], name)
    fields = task["fields"]
    if not isinstance(fields, dict) or set(fields) != {"date", "sid", "open", "close", "eligible", "action_blocked"}:
        raise ValueError("fields 须映射 date/sid/open/close/eligible/action_blocked 六列")
    for key, value in fields.items():
        _text(value, f"fields.{key}")
    if len(set(fields.values())) != len(fields):
        raise ValueError("fields 的来源列不得重复")
    window = task["window"]
    if not isinstance(window, dict) or set(window) != {"start", "end", "as_of"}:
        raise ValueError("window 须包含 start/end/as_of")
    start, end, as_of = [_date(window[name], f"window.{name}") for name in ("start", "end", "as_of")]
    if not start <= end <= as_of:
        raise ValueError("须满足 window.start <= end <= as_of")
    _integer(task["groups"], "groups", 2)
    candidates = task["candidates"]
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("candidates 须为非空预设候选数组")
    keys = {"id", "version", "name", "kind", "field", "lookback", "direction", "horizon", "tags", "notes"}
    identifiers = set()
    for candidate in candidates:
        if not isinstance(candidate, dict) or set(candidate) != keys:
            raise ValueError("候选字段须与示例一致；不接受任意表达式或可执行代码")
        for name in ("id", "version", "name", "notes"):
            _text(candidate[name], f"candidate.{name}")
        key = (candidate["id"], candidate["version"])
        if key in identifiers:
            raise ValueError("候选 id + version 重复")
        identifiers.add(key)
        if candidate["kind"] not in ("past_return", "one_day_reversal"):
            raise ValueError("kind 只支持 past_return 或 one_day_reversal")
        if candidate["field"] not in ("open", "close"):
            raise ValueError("candidate.field 只支持映射后的 open 或 close")
        _integer(candidate["lookback"], "lookback")
        _integer(candidate["horizon"], "horizon")
        if candidate["kind"] == "one_day_reversal" and candidate["lookback"] != 1:
            raise ValueError("one_day_reversal 的 lookback 必须为 1")
        if type(candidate["direction"]) is not int or candidate["direction"] not in (-1, 1):
            raise ValueError("direction 须为预设的整数 -1 或 1")
        if not isinstance(candidate["tags"], list) or not all(isinstance(tag, str) and tag.strip() for tag in candidate["tags"]):
            raise ValueError("tags 须为字符串数组")
    return task


def _flag(value, name):
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "false", "0", "1"):
        return value.lower() in ("true", "1")
    raise ValueError(f"{name} 须为无缺失的布尔值或整数 0/1")


def _market(content, suffix, fields, window):
    """解析同一份已取指纹的输入；截止日之后的行不进入计算视图。"""
    if suffix == ".csv":
        header = next(csv.reader(io.StringIO(content.decode("utf-8-sig"))), [])
        if len(header) != len(set(header)):
            raise ValueError("行情 CSV 列名重复")
        raw = pd.read_csv(io.BytesIO(content), dtype="string", keep_default_na=False, encoding="utf-8-sig")
    elif suffix in (".parquet", ".pq"):
        raw = pd.read_parquet(io.BytesIO(content))
    else:
        raise ValueError("market_file 只支持 CSV 或 Parquet")
    if not raw.columns.is_unique or not set(fields.values()).issubset(raw.columns):
        raise ValueError("行情列名重复，或缺少 fields 指定的字段")
    table = raw[list(fields.values())].rename(columns={value: key for key, value in fields.items()}).copy()
    if table.empty:
        raise ValueError("行情输入为空")

    dates = table["date"]
    if pd.api.types.is_datetime64_any_dtype(dates.dtype):
        if dates.isna().any() or dates.dt.tz is not None or dates.ne(dates.dt.normalize()).any():
            raise ValueError("date 须为不缺失的无时区午夜日期")
    else:
        dates = dates.map(lambda value: value.isoformat() if isinstance(value, date) else value)
        if not dates.map(lambda value: isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is not None).all():
            raise ValueError("date 须为 YYYY-MM-DD 或无时区日期列")
        try:
            dates = pd.to_datetime(dates, format="%Y-%m-%d", errors="raise")
        except (ValueError, TypeError) as exc:
            raise ValueError("date 含无效日期") from exc
    table["date"] = dates
    if not table["sid"].map(lambda value: isinstance(value, str) and bool(value) and value == value.strip()).all():
        raise ValueError("sid 须为非空字符串，保留前导零且不含首尾空白")
    if table.duplicated(["date", "sid"]).any():
        raise ValueError("行情主键 date + sid 重复")
    calendar = pd.DatetimeIndex(table["date"].unique()).sort_values()
    if not all(pd.Timestamp(window[name]) in calendar for name in ("start", "end", "as_of")):
        raise ValueError("start/end/as_of 须为行情中明确存在的日期")
    ignored_rows = int(table["date"].gt(pd.Timestamp(window["as_of"])).sum())
    table = table.loc[table["date"].le(pd.Timestamp(window["as_of"]))].copy()
    for name in ("open", "close"):
        values = table[name]
        if values.map(lambda value: isinstance(value, (bool, np.bool_, complex, np.complexfloating))).any():
            raise ValueError(f"{name} 须为正价格或缺失，不能是布尔值或复数")
        values = values.map(lambda value: np.nan if isinstance(value, str) and value.strip().lower() in ("", "nan", "na", "null", "none") else value)
        try:
            numbers = pd.to_numeric(values, errors="raise").to_numpy(dtype=float, na_value=np.nan)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"{name} 含无效价格") from exc
        if np.isinf(numbers).any() or (np.isfinite(numbers) & (numbers <= 0)).any():
            raise ValueError(f"{name} 须为有限正价格，缺失价格留空")
        table[name] = numbers
    for name in ("eligible", "action_blocked"):
        table[name] = table[name].map(lambda value: _flag(value, name)).astype(bool)
    return table.sort_values(["date", "sid"]), ignored_rows


def candidate_scores(prices, candidate):
    """仅用 T 及以前价格，不读取标签、不按结果选择方向。"""
    if candidate["kind"] == "one_day_reversal":
        return one_day_reversal(prices)
    if candidate["kind"] != "past_return":
        raise ValueError("未支持的候选定义")
    lookback = candidate["lookback"]
    _integer(lookback, "lookback")
    with np.errstate(over="raise", divide="raise", invalid="raise"):
        return prices / prices.shift(lookback) - 1


def _json(path, value):
    content = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def _execute(task, market_bytes, suffix, out, source_task_sha256):
    validate_task(task)
    market, ignored_rows = _market(market_bytes, suffix, task["fields"], task["window"])
    opening = market.pivot(index="date", columns="sid", values="open")
    closing = market.pivot(index="date", columns="sid", values="close").reindex_like(opening)
    eligible = market.pivot(index="date", columns="sid", values="eligible").reindex_like(opening).eq(True).astype(bool)
    # 缺失证券日期行视作未知公司行动，不用不存在的数据生成成熟标签。
    action_blocked = market.pivot(index="date", columns="sid", values="action_blocked").reindex_like(opening).ne(False).astype(bool)
    window = task["window"]
    signal_dates = opening.loc[window["start"]:window["end"]].index
    out = Path(out)
    try:
        out.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise FileExistsError(f"输出目录已存在，不覆盖：{out}") from exc

    # 冻结输入副本使输出 task.json 可直接再次 run；原始路径不进入登记记录。
    snapshot = dict(task, market_file="market" + suffix)
    with (out / snapshot["market_file"]).open("xb") as stream:
        stream.write(market_bytes)
    _json(out / "task.json", snapshot)
    receipt = {
        "schema_version": 1, "system": "factor", "mode": "offline_replay", "task_id": task["task_id"],
        "synthetic": task["synthetic"], "hypothesis": task["hypothesis"],
        "status": "running", "window": window,
        "inputs": {
            "market_file": snapshot["market_file"], "market_sha256": hashlib.sha256(market_bytes).hexdigest(),
            "source_task_sha256": source_task_sha256,
            "snapshot_task_sha256": hashlib.sha256((out / "task.json").read_bytes()).hexdigest(),
        },
        "rows_after_as_of_excluded_from_view": ignored_rows,
        "label_definition": "open[T+1+H] / open[T+1] - 1；仅截至 as_of 的成熟标签，缺失和公司行动阻断保持空值",
        "candidates": [], "successful": 0, "failed": 0,
        "next_decision": "请决策者核对成功和失败证据，另行决定是否修订任务、继续研究或登记个人库；执行器到此停止。",
        "formal_admission": False, "research_authorization": False,
    }
    label_cache = {}
    records = []
    for position, candidate in enumerate(task["candidates"], 1):
        item = {"id": candidate["id"], "version": candidate["version"], "status": "failed", "reason": None}
        try:
            horizon = candidate["horizon"]
            if horizon not in label_cache:
                label_cache[horizon] = fixed_h_valuation({"adj_open": opening, "action_blocked": action_blocked}, horizon)
            labels = label_cache[horizon]
            prices = {"open": opening, "close": closing}[candidate["field"]].loc[:window["end"]]
            scores = candidate_scores(prices, candidate).loc[signal_dates]
            if not np.isfinite(scores.to_numpy()).any():
                raise ValueError("候选没有可计算分数：回看历史不足或所需价格缺失")
            # 标签和分数分别生成；先冻结候选再评价，不按标签改公式、期限或方向。
            input_frame = pd.DataFrame({
                "signal_date": signal_dates.repeat(len(scores.columns)),
                "sid": np.tile(scores.columns.to_numpy(), len(signal_dates)),
                "score": scores.to_numpy().ravel(),
                "label": labels.returns.loc[signal_dates].to_numpy().ravel(),
                "eligible": eligible.loc[signal_dates].to_numpy().ravel(),
                "label_reason": labels.reasons.loc[signal_dates].to_numpy().ravel(),
                "entry_date": labels.entry_dates.loc[signal_dates].repeat(len(scores.columns)).to_numpy(),
                "exit_date": labels.exit_dates.loc[signal_dates].repeat(len(scores.columns)).to_numpy(),
                "label_mature": labels.mature.loc[signal_dates].repeat(len(scores.columns)).to_numpy(),
            })
            result = evaluate_factor(input_frame, horizon=horizon, direction=candidate["direction"], groups=task["groups"])
            if result.summary["coverage"]["dates_with_ic"] == 0:
                raise ValueError("候选没有可定义的日 IC：共同样本不足或分数/标签没有截面变化")
            result.summary["data_origin"] = "synthetic_replay" if task["synthetic"] else "user_supplied_replay"
            folder = f"candidates/{position:02d}"
            write_result(result, out / folder, input_frame=input_frame)
            summary_file = folder + "/summary.json"
            item.update(status="success", summary_file=summary_file, common_rows=result.summary["coverage"]["common_rows"])
            field = task["fields"][candidate["field"]]
            formula = (f"-({field}[T] / {field}[T-1] - 1)" if candidate["kind"] == "one_day_reversal"
                       else f"{field}[T] / {field}[T-{candidate['lookback']}] - 1")
            records.append({
                "id": candidate["id"], "version": candidate["version"], "name": candidate["name"],
                "formula": formula, "direction": candidate["direction"], "horizon": horizon,
                "start": result.summary["input"]["start"], "end": result.summary["input"]["end"],
                "tags": candidate["tags"], "source": f"factor_replay 任务 {task['task_id']}",
                "notes": candidate["notes"] + "；仅表示预设候选可计算，不是有效性或正式准入结论。",
                "synthetic": task["synthetic"], "summary_file": summary_file,
            })
            receipt["successful"] += 1
        except (ValueError, TypeError, FloatingPointError, OSError) as exc:
            item["reason"] = str(exc)
            receipt["failed"] += 1
        receipt["candidates"].append(item)
    receipt["status"] = "completed_with_failures" if receipt["failed"] else "completed"
    if not records:
        receipt["status"] = "failed"
    _json(out / "records.json", records)
    _json(out / "receipt.json", receipt)
    return receipt


def run_task(task_file, out):
    """读取冻结任务单，复制输入后重放；任务缺失或格式无效时不生成方案。"""
    task_file = Path(task_file)
    task_bytes = task_file.read_bytes()
    # 任务单中的重复键不能由解析顺序替决策者取舍，尤其是授权和方向。
    def unambiguous(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("任务单 JSON 字段重复")
        return data
    task = validate_task(json.loads(task_bytes.decode("utf-8-sig"), object_pairs_hook=unambiguous))
    market_file = Path(task["market_file"])
    if not market_file.is_absolute():
        market_file = task_file.parent / market_file
    market_bytes = market_file.read_bytes()
    return _execute(task, market_bytes, market_file.suffix.lower(), out, hashlib.sha256(task_bytes).hexdigest())


def demo_task_and_market():
    """固定合成行情和预设候选；没有模型调用、实际证券行情或自主选题。"""
    rng = np.random.default_rng(2026)
    dates = pd.bdate_range("2024-01-02", periods=80)
    opening = 20 * np.exp(np.cumsum(rng.normal(0, .015, (len(dates), 12)), axis=0))
    closing = opening * np.exp(rng.normal(0, .002, opening.shape))
    flags = np.ones(opening.shape, dtype=bool)
    flags[30, 5] = False
    actions = np.zeros(opening.shape, dtype=bool)
    actions[20, 3] = True
    market = pd.DataFrame({
        "date": dates.repeat(opening.shape[1]),
        "sid": np.tile([f"{i:06d}" for i in range(1, opening.shape[1] + 1)], len(dates)),
        "adj_open": opening.ravel(), "adj_close": closing.ravel(),
        "eligible": flags.ravel(), "action_blocked": actions.ravel(),
    })
    task = {
        "schema_version": 1, "mode": "offline_replay", "task_id": "synthetic-factor-replay",
        "hypothesis": "演示预设的一日反转能否完成诊断；不以合成行情证明真实市场假设。",
        "execution_authorized": True, "synthetic": True, "market_file": "market.csv",
        "fields": {"date": "date", "sid": "sid", "open": "adj_open", "close": "adj_close", "eligible": "eligible", "action_blocked": "action_blocked"},
        "window": {"start": dates[10].strftime("%Y-%m-%d"), "end": dates[-1].strftime("%Y-%m-%d"), "as_of": dates[-1].strftime("%Y-%m-%d")},
        "groups": 3,
        "candidates": [
            {"id": "demo-reversal-1", "version": "1", "name": "合成行情的一日反转", "kind": "one_day_reversal", "field": "close", "lookback": 1, "direction": 1, "horizon": 5, "tags": ["合成", "离线重放"], "notes": "预设可计算候选，结果无真实研究含义"},
            {"id": "demo-history-short", "version": "1", "name": "历史不足的预设候选", "kind": "past_return", "field": "close", "lookback": 400, "direction": 1, "horizon": 5, "tags": ["合成", "预期失败"], "notes": "回看长度超过合成历史，用于展示失败回执"},
        ],
    }
    return task, market


def demo(out):
    task, market = demo_task_and_market()
    market_bytes = market.to_csv(index=False, date_format="%Y-%m-%d", lineterminator="\n").encode("utf-8")
    task_bytes = (json.dumps(task, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return _execute(task, market_bytes, ".csv", out, hashlib.sha256(task_bytes).hexdigest())


def main(argv=None):
    parser = argparse.ArgumentParser(description="执行因子端预设任务并生成回执，不调用模型或自主扩展研究。")
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("demo", help="合成行情：一个成功候选和一个失败候选")
    sample.add_argument("--out", required=True, help="不存在的新目录")
    run = commands.add_parser("run", help="按已有任务单离线重放")
    run.add_argument("--task", required=True, help="冻结任务单 JSON")
    run.add_argument("--out", required=True, help="不存在的新目录")
    args = parser.parse_args(argv)
    try:
        receipt = demo(args.out) if args.command == "demo" else run_task(args.task, args.out)
    except (OSError, ValueError, TypeError, ImportError) as exc:
        parser.exit(2, f"factor_replay: {exc}\n")
    print(f"预设任务结束：成功 {receipt['successful']}，失败 {receipt['failed']}。成功仅表示工程计算完成。")
    print(f"回执：{Path(args.out) / 'receipt.json'}；等待决策者决定下一步。")
    return 0 if receipt["successful"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
