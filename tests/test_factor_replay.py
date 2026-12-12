"""因子离线重放的合成测试；不连接真实行情、模型或资产库。"""

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.factor_replay import candidate_scores, demo, demo_task_and_market, run_task, validate_task


def _write_task(folder, task, market, parquet=False):
    folder.mkdir()
    market_path = folder / ("market.parquet" if parquet else "market.csv")
    if parquet:
        market.to_parquet(market_path, index=False)
    else:
        market.to_csv(market_path, index=False, date_format="%Y-%m-%d")
    task = dict(task, market_file=market_path.name)
    path = folder / "task.json"
    path.write_text(json.dumps(task, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _cli(*args):
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-m", "engine.factor_replay", *map(str, args)],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=False,
    )


def test_demo_reports_success_failure_and_only_registers_real_summary(tmp_path):
    out = tmp_path / "demo"
    receipt = demo(out)
    assert receipt["successful"] == receipt["failed"] == 1
    assert receipt["status"] == "completed_with_failures"
    assert receipt["research_authorization"] is False
    assert "回看历史不足" in receipt["candidates"][1]["reason"]
    assert receipt["formal_admission"] is False
    assert "决策者" in receipt["next_decision"]
    records = json.loads((out / "records.json").read_text(encoding="utf-8"))
    assert len(records) == 1
    record = records[0]
    assert set(record) == {
        "id", "version", "name", "formula", "direction", "horizon", "start", "end",
        "tags", "source", "notes", "synthetic", "summary_file",
    }
    assert record["synthetic"] is True
    assert "adj_close" in record["formula"]
    summary = json.loads((out / record["summary_file"]).read_text(encoding="utf-8"))
    assert record["start"] == summary["input"]["start"]
    assert record["end"] == summary["input"]["end"]
    assert summary["coverage"]["dates_with_ic"] == 64
    assert receipt["inputs"]["market_sha256"] == hashlib.sha256((out / "market.csv").read_bytes()).hexdigest()
    assert receipt["inputs"]["snapshot_task_sha256"] == hashlib.sha256((out / "task.json").read_bytes()).hexdigest()


def test_generated_task_replays_same_artifacts(tmp_path):
    first, replay = tmp_path / "demo", tmp_path / "replay"
    demo(first)
    run_task(first / "task.json", replay)
    paths = [path.relative_to(first) for path in first.rglob("*") if path.is_file()]
    assert paths
    for relative in paths:
        assert (first / relative).read_bytes() == (replay / relative).read_bytes(), relative


def test_fixed_labels_mature_at_as_of_and_do_not_fill_tail(tmp_path):
    task, market = demo_task_and_market()
    task["candidates"] = [task["candidates"][0]]
    task["candidates"][0]["horizon"] = 2
    task_path = _write_task(tmp_path / "inputs", task, market)
    out = tmp_path / "run"
    run_task(task_path, out)
    inputs = pd.read_csv(out / "candidates/01/input.csv", dtype={"sid": str})
    dates = pd.DatetimeIndex(market["date"].unique()).sort_values()
    sid = "000001"
    opens = market.loc[market["sid"].eq(sid)].set_index("date")["adj_open"]
    first = inputs.loc[inputs["sid"].eq(sid) & inputs["signal_date"].eq(dates[10].strftime("%Y-%m-%d"))].iloc[0]
    assert first["label"] == pytest.approx(opens.loc[dates[13]] / opens.loc[dates[11]] - 1)
    assert first["entry_date"] == dates[11].strftime("%Y-%m-%d")
    assert first["exit_date"] == dates[13].strftime("%Y-%m-%d")
    tail = inputs.loc[inputs["signal_date"].isin(dates[-3:].strftime("%Y-%m-%d"))]
    assert len(tail) == 36
    assert tail["label"].isna().all()
    assert tail["label_reason"].eq(1).all()
    assert tail["label_mature"].eq(False).all()
    blocked = inputs.loc[inputs["label_reason"].eq(4)]
    assert len(blocked) > 0
    assert blocked["label"].isna().all()


@pytest.mark.parametrize("kind,lookback", [("past_return", 3), ("one_day_reversal", 1)])
def test_scores_are_prefix_causal(kind, lookback):
    _, market = demo_task_and_market()
    prices = market.pivot(index="date", columns="sid", values="adj_close")
    candidate = {"kind": kind, "lookback": lookback}
    full = candidate_scores(prices, candidate)
    prefix = candidate_scores(prices.iloc[:40], candidate)
    pd.testing.assert_frame_equal(full.iloc[:40], prefix)
    changed = prices.copy()
    changed.iloc[40:] *= 7
    pd.testing.assert_frame_equal(candidate_scores(changed, candidate).iloc[:40], prefix)


def test_rows_after_as_of_cannot_change_scores_or_labels(tmp_path):
    task, market = demo_task_and_market()
    dates = pd.DatetimeIndex(market["date"].unique()).sort_values()
    task["window"] = {"start": dates[10].strftime("%Y-%m-%d"), "end": dates[49].strftime("%Y-%m-%d"), "as_of": dates[59].strftime("%Y-%m-%d")}
    changed = market.copy()
    changed.loc[changed["date"].gt(dates[59]), ["adj_open", "adj_close"]] *= 10
    left_task = _write_task(tmp_path / "left_input", task, market)
    right_task = _write_task(tmp_path / "right_input", task, changed)
    left, right = tmp_path / "left", tmp_path / "right"
    a, b = run_task(left_task, left), run_task(right_task, right)
    assert a["rows_after_as_of_excluded_from_view"] == b["rows_after_as_of_excluded_from_view"] == 240
    assert a["inputs"]["market_sha256"] != b["inputs"]["market_sha256"]
    for name in ("input.csv", "daily_ic.csv", "group_returns.csv", "group_counts.csv", "summary.json"):
        assert (left / "candidates/01" / name).read_bytes() == (right / "candidates/01" / name).read_bytes()


def test_replacement_hypothesis_fields_and_parquet(tmp_path):
    task, market = demo_task_and_market()
    rename = {"date": "trade_day", "sid": "security", "adj_open": "opening", "adj_close": "closing", "eligible": "allowed", "action_blocked": "blocked"}
    market = market.rename(columns=rename)
    task["fields"] = {key: rename[value] for key, value in task["fields"].items()}
    task["hypothesis"] = "使用者提供的替代假设，仅重放指定候选。"
    task["candidates"] = [task["candidates"][0]]
    task["candidates"][0].update(kind="past_return", lookback=3, field="open", direction=-1, horizon=3)
    path = _write_task(tmp_path / "inputs", task, market, parquet=True)
    out = tmp_path / "run"
    receipt = run_task(path, out)
    assert receipt["hypothesis"] == task["hypothesis"]
    assert receipt["successful"] == 1
    records = json.loads((out / "records.json").read_text(encoding="utf-8"))
    assert records[0]["formula"] == "opening[T] / opening[T-3] - 1"
    assert records[0]["direction"] == -1
    assert records[0]["horizon"] == 3
    replay = tmp_path / "again"
    run_task(out / "task.json", replay)
    assert (out / "records.json").read_bytes() == (replay / "records.json").read_bytes()


@pytest.mark.parametrize("change,message", [
    (lambda t: t.update(execution_authorized=False), "授权"),
    (lambda t: t.update(mode="autonomous"), "offline_replay"),
    (lambda t: t.update(hypothesis=""), "hypothesis"),
    (lambda t: t.update(candidates=[]), "candidates"),
    (lambda t: t["candidates"][0].update(kind="eval(code)"), "kind"),
    (lambda t: t["candidates"][0].update(lookback=-1), "lookback"),
    (lambda t: t["candidates"][0].update(direction=0), "direction"),
    (lambda t: t["candidates"][0].update(horizon=True), "horizon"),
    (lambda t: t["window"].update(start="not-a-date"), "window.start"),
    (lambda t: t.update(extra_option=True), "task 字段"),
])
def test_invalid_task_is_rejected_without_output(tmp_path, change, message):
    task, market = demo_task_and_market()
    change(task)
    path = _write_task(tmp_path / "inputs", task, market)
    out = tmp_path / "result"
    with pytest.raises(ValueError, match=message):
        run_task(path, out)
    assert not out.exists()


def test_duplicate_candidate_and_future_window_are_rejected():
    task, _ = demo_task_and_market()
    task["candidates"].append(copy.deepcopy(task["candidates"][0]))
    with pytest.raises(ValueError, match="重复"):
        validate_task(task)
    task, _ = demo_task_and_market()
    task["window"]["as_of"] = task["window"]["start"]
    with pytest.raises(ValueError, match="start <= end <= as_of"):
        validate_task(task)


@pytest.mark.parametrize("problem,message", [("duplicate", "主键"), ("zero_price", "正价格"), ("unknown_flag", "eligible"), ("missing_column", "字段")])
def test_invalid_market_is_rejected_without_output(tmp_path, problem, message):
    task, market = demo_task_and_market()
    if problem == "duplicate":
        market = pd.concat([market, market.iloc[:1]])
    elif problem == "zero_price":
        market.loc[0, "adj_open"] = 0.0
    elif problem == "unknown_flag":
        market["eligible"] = market["eligible"].astype(object)
        market.at[0, "eligible"] = "unknown"
    else:
        market = market.drop(columns="adj_close")
    path = _write_task(tmp_path / "inputs", task, market)
    out = tmp_path / "result"
    with pytest.raises(ValueError, match=message):
        run_task(path, out)
    assert not out.exists()


def test_all_failed_candidates_have_receipt_but_no_registration(tmp_path):
    task, market = demo_task_and_market()
    task["candidates"] = [task["candidates"][1]]
    path = _write_task(tmp_path / "inputs", task, market)
    out = tmp_path / "result"
    completed = _cli("run", "--task", path, "--out", out)
    assert completed.returncode == 1, completed.stderr
    assert json.loads((out / "records.json").read_text(encoding="utf-8")) == []
    receipt = json.loads((out / "receipt.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "failed"
    assert receipt["candidates"][0]["reason"]
    assert not (out / "candidates").exists()


def test_missing_task_and_existing_output_do_not_create_or_overwrite(tmp_path):
    out = tmp_path / "missing_task_output"
    completed = _cli("run", "--task", tmp_path / "missing.json", "--out", out)
    assert completed.returncode == 2
    assert not out.exists()
    existing = tmp_path / "existing"
    demo(existing)
    before = {path.relative_to(existing): path.read_bytes() for path in existing.rglob("*") if path.is_file()}
    with pytest.raises(FileExistsError, match="不覆盖"):
        run_task(existing / "task.json", existing)
    assert before == {path.relative_to(existing): path.read_bytes() for path in existing.rglob("*") if path.is_file()}


def test_cli_demo_and_import_without_torch(tmp_path):
    completed = _cli("demo", "--out", tmp_path / "demo")
    assert completed.returncode == 0, completed.stderr
    assert "成功 1，失败 1" in completed.stdout
    check = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-c", "import sys; import engine.factor_replay; assert 'torch' not in sys.modules"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert check.returncode == 0, check.stderr


def test_replay_rejects_ambiguous_authorization_and_unregistrable_keys(tmp_path):
    task = tmp_path / "task.json"
    task.write_text('{"execution_authorized": false, "execution_authorized": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        run_task(task, tmp_path / "bad")
    demo(tmp_path / "ok")
    path = tmp_path / "ok" / "task.json"
    item = json.loads(path.read_bytes())
    item["candidates"][0]["id"] += " "
    path.write_text(json.dumps(item), encoding="utf-8")
    with pytest.raises(ValueError, match="首尾空白"):
        run_task(path, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()
