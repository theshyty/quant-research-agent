"""The replay uses only generated prices, explicit decisions and fresh output directories."""

from hashlib import sha256
import json

import numpy as np
import pandas as pd
import pytest

from engine import handoff, strategy_replay


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _sha(path):
    return sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def standalone(tmp_path_factory):
    root = tmp_path_factory.mktemp("synthetic_market") / "standalone"
    assert strategy_replay.main(["demo", "--out", str(root)]) == 0
    return root


def _custom(root):
    task = _load(root / "task.json")
    task["market"] = str(root / task["market"])
    return task


def test_standalone_reconciles_orders_returns_nav_and_record(standalone):
    task = _load(standalone / "task.json")
    receipt = _load(standalone / "receipt.json")
    assert task["signal"] is None and "handoff" not in receipt["inputs"]
    assert receipt["status"] == "completed" and receipt["research_authorization"] is False
    assert receipt["inputs"]["market_sha256"] == _sha(standalone / "market.csv")
    assert receipt["inputs"]["task_sha256"] == _sha(standalone / "task.json")
    assert receipt["execution"]["signal_days_checked"] == 0
    assert receipt["stop_reason"] and receipt["next_decision"] and receipt["failures"] == []
    record, = _load(standalone / "records.json")
    assert set(record) == set(("id version name rules benchmark cost roles selected start end tags "
                               "source notes synthetic report_file nav_file statistics_version").split())
    assert record["synthetic"] is True and record["cost"]
    report = _load(standalone / record["report_file"])
    nav = pd.read_csv(standalone / record["nav_file"])
    trials = pd.read_csv(standalone / "trials.csv", index_col="date")
    assert list(nav) == ["date", "nav"] and nav["nav"].iat[0] == 1.0
    assert nav["date"].tolist()[1:] == list(trials.index)
    assert report["dev_range"] == [record["start"], record["end"]] == [trials.index[0], trials.index[-1]]
    assert report["roles"] == record["roles"] == _load(standalone / "roles.json")
    assert list(trials) == ["A", "B", "Base"] and report["n_candidates"] == 2
    assert report["input_days"] == report["dsr"]["n_obs"] == len(trials) == 120
    assert report["selected_trial"] == record["selected"] == task["selected"] == "A"
    assert report["admission"] is None and report["synthetic_only"] is True
    assert report["statistics_version"] == record["statistics_version"] == "v9.3"
    assert report["benchmark"] == task["benchmark"]
    assert (standalone / "unfilled.csv").is_file() and (standalone / "pending_exits.csv").is_file()
    assert pd.read_csv(standalone / "benchmark.csv").date.tolist() == list(trials.index)
    np.testing.assert_allclose(nav["nav"].pct_change().iloc[1:], trials.A, atol=1e-14)

    # Independently reconstruct first-day P&L, including every fee and the cash anchor.
    quotes = pd.read_csv(standalone / "market.csv", dtype={"sid": str})
    close = quotes[quotes.date == record["start"]].set_index("sid").close
    fills = pd.read_csv(standalone / "orders.csv", dtype={"sid": str})
    assert (fills.signal_date < fills.trade_date).all()
    for arm in trials:
        first = fills[(fills.trade_date == record["start"]) & (fills.arm == arm)]
        assert len(first) and first.side.eq("BUY").all() and first.fee.gt(0).all()
        pnl = (first.qty * (first.sid.map(close) - first.price) - first.fee).sum()
        assert trials[arm].iat[0] == pytest.approx(pnl / task["account"]["initial_cash"], abs=1e-14)
        audit = receipt["execution"]["arms"][arm]
        assert audit["st_check"]["passed"]
        assert audit["total_fees_cny"] == round(fills.loc[fills.arm == arm, "fee"].sum(), 2)


def test_replaying_task_is_deterministic_and_cannot_overwrite(standalone, tmp_path):
    out = tmp_path / "run"
    args = ["run", "--task", str(standalone / "task.json"), "--out", str(out)]
    assert strategy_replay.main(args) == 0
    for name in ["orders.csv", "unfilled.csv", "pending_exits.csv", "benchmark.csv", "nav.csv", "trials.csv", "report.json", "roles.json", "records.json"]:
        assert _sha(standalone / name) == _sha(out / name)
    assert not (out / "market.csv").exists()
    rerun_task = _load(out / "task.json")
    assert (out / rerun_task["market"]).resolve() == standalone / "market.csv"
    before = _sha(out / "receipt.json")
    assert strategy_replay.main(args) == 2
    assert _sha(out / "receipt.json") == before


@pytest.mark.parametrize("duplicate", [False, True])
def test_single_or_duplicate_candidate_paths_keep_holdout_checks(standalone, tmp_path, duplicate):
    task = _custom(standalone)
    task["arms"] = {"A": task["arms"]["A"]}
    if duplicate:
        task["arms"]["same"] = task["arms"]["A"]
    out = tmp_path / "single"
    result = strategy_replay.execute(out, task_path=_write(tmp_path / "task.json", task))
    assert result["status"] == "completed", result
    report = _load(out / "report.json")
    assert report["n_candidates"] == (2 if duplicate else 1)
    assert report["N_eff"] == report["pbo_cscv"]["n_trials"] == 1
    assert report["pbo_cscv"]["pbo"] is None
    assert report["pbo_cscv"]["pbo_unavailable_reason"] == "single_unique_path"
    assert report["pbo_cscv"]["n_splits"] > 0 and isinstance(report["F2"], bool)


def test_unversioned_task_keeps_v92_statistics(standalone, tmp_path):
    task = _custom(standalone)
    task.pop("statistics_version")
    out = tmp_path / "legacy"
    result = strategy_replay.execute(out, task_path=_write(tmp_path / "task.json", task))
    assert result["status"] == "completed"
    report = _load(out / "report.json")
    assert report["statistics_version"] == "v9.2"
    assert "path_map" not in report and report["pbo_cscv"]["pbo"] is not None
    assert "statistics_version" not in _load(out / "records.json")[0]


def test_replay_exports_unfilled_orders_and_pending_forced_exit(standalone, tmp_path):
    task = _custom(standalone)
    quotes = pd.read_csv(task["market"], dtype={"sid": str})
    first = (quotes.sid == "000001") & (quotes.date == task["first_trade_date"])
    quotes.loc[first, "open"] = np.nan
    last = (quotes.sid == "000001") & (quotes.date == task["last_trade_date"])
    quotes.loc[last, "is_st"] = 1
    quotes.loc[last, "open"] = quotes.loc[last, "limit_down"]
    source = tmp_path / "missing.csv"
    quotes.to_csv(source, index=False)
    task.update(market=source.name, market_sha256=_sha(source))
    out = tmp_path / "blocked_orders"
    result = strategy_replay.execute(out, task_path=_write(tmp_path / "task.json", task))
    assert result["status"] == "completed", result
    blocked = pd.read_csv(out / "unfilled.csv", dtype={"sid": str})
    assert {"missing_open_price", "limit_down"} <= set(blocked.reason)
    forced = blocked[(blocked.trade_date == task["last_trade_date"]) & (blocked.sid == "000001")]
    assert forced.forced_exit.all()
    pending = pd.read_csv(out / "pending_exits.csv", dtype={"sid": str})
    assert "000001" in set(pending.sid) and pending.shares.gt(0).all()


def test_replace_market_and_frozen_weights_without_editing_code(standalone, tmp_path):
    task = _custom(standalone)
    task["selected"] = "B"
    task["arms"]["B"]["weights"] = {"000003": .27}
    market = pd.read_csv(task["market"], dtype={"sid": str})
    market.to_parquet(tmp_path / "prices.parquet", index=False)
    task["market"] = "prices.parquet"
    task["market_sha256"] = _sha(tmp_path / task["market"])
    out = tmp_path / "custom"
    result = strategy_replay.execute(out, task_path=_write(tmp_path / "task.json", task))
    assert result["status"] == "completed"
    assert _load(out / "records.json")[0]["selected"] == "B"
    old, new = [pd.read_csv(folder / "trials.csv") for folder in (standalone, out)]
    pd.testing.assert_frame_equal(old[["date", "A", "Base"]], new[["date", "A", "Base"]])
    assert not old.B.equals(new.B)
    np.testing.assert_allclose(pd.read_csv(out / "nav.csv").nav.pct_change().iloc[1:], new.B, atol=1e-14)


@pytest.mark.parametrize("change", [
    {"decision": "continue"}, {"selected": "Base"}, {"market_sha256": "0" * 64},
    {"test": ["2024-01-03", "2024-02-29"]}, {"synthetic": "false"}, {"id": " padded "},
])
def test_invalid_decision_or_fingerprint_stops_without_registration(standalone, tmp_path, change):
    task = _custom(standalone)
    task.update(change)
    path = _write(tmp_path / "new.json", task)
    out = tmp_path / "invalid"
    assert strategy_replay.main(["run", "--task", str(path), "--out", str(out)]) == 2
    receipt = _load(out / "receipt.json")
    assert receipt["status"] == "stopped" and receipt["failures"] and receipt["next_decision"]
    assert receipt["research_authorization"] is False and not receipt["execution"]["arms"]
    assert not (out / "records.json").exists()


@pytest.mark.parametrize("issue", ["duplicate", "missing_quote", "unknown_st", "wrong_benchmark"])
def test_no_silent_market_repair(standalone, tmp_path, issue):
    task = _custom(standalone)
    quotes = pd.read_csv(task["market"], dtype={"sid": str})
    if issue == "duplicate":
        quotes = pd.concat([quotes, quotes.head(1)])
    elif issue == "missing_quote":
        quotes = quotes.iloc[1:]
    elif issue == "unknown_st":
        quotes.loc[0, "is_st"] = np.nan
    else:
        quotes.loc[0, "benchmark"] += 1
    source = tmp_path / "invalid.csv"
    quotes.to_csv(source, index=False)
    task.update(market=source.name, market_sha256=_sha(source))
    receipt = strategy_replay.execute(tmp_path / "invalid", task_path=_write(tmp_path / "task.json", task))
    assert receipt["status"] == "stopped" and receipt["failures"][0]["stage"] == "market"
    assert receipt["execution"]["arms"] == {}


def test_opt_in_handoff_only_changes_the_specified_arm(standalone, tmp_path):
    bundle = handoff.demo(tmp_path / "fixture")["bundle"]
    out = tmp_path / "linked"
    assert strategy_replay.main(["demo", "--bundle", bundle, "--out", str(out)]) == 0
    targets = pd.read_csv(out / "signal_targets.csv", dtype={"sid": str})
    assert list(targets.trade_date) == ["2024-01-09", "2024-01-10"]
    assert list(targets.sid) == ["000001", "000001"] and targets.weight.eq(.8).all()
    assert targets.order_at.eq(targets.earliest_use_at).all()
    old, new = [pd.read_csv(folder / "trials.csv") for folder in (standalone, out)]
    pd.testing.assert_frame_equal(old[["B", "Base"]], new[["B", "Base"]])
    assert new.A[new.date < "2024-01-09"].equals(old.A[old.date < "2024-01-09"])
    assert not old.A.equals(new.A)
    replay = tmp_path / "linked_copy"
    assert strategy_replay.execute(replay, task_path=out / "task.json")["status"] == "completed"
    assert _sha(replay / "signal_targets.csv") == _sha(out / "signal_targets.csv")


@pytest.mark.parametrize("issue", ["late", "seen", "scope"])
def test_handoff_refuses_pre_use_seen_test_or_unknown_sid(tmp_path, issue):
    demo = tmp_path / "fixture"
    handoff.demo(demo)
    predictions = pd.read_csv(demo / "predictions.csv", dtype={"sid": str})
    manifest = _load(demo / "input_manifest.json")
    if issue == "late":
        # Even the losing row may be used for ranking. Validate every row, not only the winner.
        predictions.loc[1, "earliest_use_at"] = "2024-01-09T01:30:01+00:00"
    elif issue == "seen":
        manifest["seen_range"] = ["2024-01-02", "2024-07-01"]
    else:
        predictions.loc[0, "sid"] = "699999"
    predictions.to_csv(tmp_path / "predictions.csv", index=False)
    bundle = tmp_path / "bundle"
    handoff.pack(tmp_path / "predictions.csv", _write(tmp_path / "manifest.json", manifest), bundle)
    out = tmp_path / "rejected"
    assert strategy_replay.main(["demo", "--bundle", str(bundle), "--out", str(out),
                                 "--test-start", "2024-07-01", "--test-end", "2024-08-30"]) == 2
    receipt = _load(out / "receipt.json")
    assert receipt["status"] == "stopped" and receipt["failures"][0]["stage"] == "handoff"
    expected = {"late": "earliest_use_at", "seen": "seen_range", "scope": "证券级"}
    assert expected[issue] in receipt["failures"][0]["reason"]
    assert not (out / "orders.csv").exists() and not (out / "records.json").exists()
