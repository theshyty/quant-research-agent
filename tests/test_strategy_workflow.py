"""只在临时目录、生成的日历与虚构证券上验证跨阶段行为。"""

import json

import numpy as np
import pandas as pd
import pytest

from engine import strategy_eval
from engine.strategies import workflow
from engine.strategies.__main__ import main
from engine.strategies.admission.strategy_admission import VERSION, assess_v93
from engine.strategies.demo import run_demo
from engine.strategies.registration.freeze import final_card, registered, verify_seal, write_new
from engine.strategies.registration.records import read_json


def _inputs():
    # 训练后有 10 日以上预热，开发后的隔离窗覆盖同一最大期限。
    split = {"train": ["2021-01-04", "2023-12-12"], "dev": ["2024-01-02", "2024-12-31"],
             "embargo": ["2025-01-02", "2025-02-05"], "test": ["2025-02-06", "2026-12-03"]}
    card = {
        "admission_version": VERSION, "hypothesis": "合成示例", "mechanism": "示例机制",
        "primary_metric": "annual_excess", "reference": None,
        "predictions": ["超额正", "成本低", "换手低"], "non_return_prediction": 1,
        "kill_criteria": "预先登记", "premortem": ["甲", "乙", "丙"], "expected_effect": "合成",
        "arms": {"Rank": "candidate", "Ref": "baseline", "Lag": "diagnostic"},
        "fallback_candidate": None, "blocks": 12, "horizon_days": 10, "seed": 123,
        "split": split, "design_cutoff": "2024-12-31",
        "test_candidates": ["Rank"], "nominee": "Rank", "prior_tests": [], "N_test_prior": 0, "test_use": 1,
        "history_policy": "unavailable", "history_reason": "依赖历史库未覆盖的公告版本",
        "forward_checks": ["2027-01-29"], "forward_start": "2026-12-04",
    }
    rng = np.random.default_rng(471)
    dates = pd.bdate_range("2023-12-12", "2027-01-29").strftime("%Y-%m-%d")
    levels = pd.Series(100 * np.cumprod(1 + rng.normal(.0001, .001, len(dates))), index=dates)
    market = levels.pct_change()
    net = market + rng.normal(.001, .002, len(dates))
    dev = net.loc[slice(*split["dev"])]
    trials = pd.DataFrame({"Rank": dev, "Ref": dev * .5, "Lag": dev - .0003})
    oos = pd.DataFrame({"net_return": net, "benchmark_return": market, "excess": net - market,
                        "window": "test", "unquoted_ratio": 0.}).loc[slice(*split["test"])]
    core = {k: {"grade": "yellow", "adjusted_annual_excess": .01}
            for k in ("stock_best_1pct", "day_best_1pct")}
    full = {"start": split["dev"][0], "end": split["test"][1], "F1": False, "core": core,
            "calibration": {"n_random": 200, "n_boot": 2000, "average_block_days": 20, "seed": 123}}
    return dict(card=card, selected="Rank", trials=trials, benchmark_levels=levels, oos=oos,
                prediction_checks=[True, True, None], extreme_full=full)


def test_fixed_path_and_multiple_objections():
    data = _inputs()
    report = assess_v93(**data)
    assert report["admission_review"]["status"] == "eligible_for_review"
    assert report["overfitting_audit"]["pbo_cscv"]["pbo"] is None
    assert report["evidence"]["grade"] == "E3"
    assert report["evidence"]["history_state"] == "unavailable"
    json.dumps(report, allow_nan=False)
    data["prediction_checks"] = [True, None, False]
    data["trials"]["Rank"] -= .01
    data["extreme_full"]["core"]["day_best_1pct"].update(grade="red", adjusted_annual_excess=0.)
    data["extreme_full"]["F1"] = True
    result = assess_v93(**data)["admission_review"]
    assert result["first_blocker"] == "dev_nonpositive"
    assert result["blockers"] == ["dev_nonpositive", "prediction_majority", "F1", "F2"]
    assert result["status"] == "watch"


def _with_history(data, peak):
    dates = pd.bdate_range("2016-01-04", "2020-12-31").strftime("%Y-%m-%d")
    negative = np.random.default_rng(43).normal(-.0001, .0005, len(dates))
    history = pd.DataFrame({"net_return": negative, "benchmark_return": 0., "excess": negative,
                            "unquoted_ratio": peak, "window": "history"}, index=dates)
    data["card"].update(history_policy="independent", history_dates=[dates[0], dates[-1]],
                        history_n_returns=len(dates))
    data["history"] = dict(window_start=dates[0], window_end=dates[-1], n_returns=len(dates),
                           unquoted_peak_ratio=peak, cagr_lower=-.03, max_drawdown_lower=-.16)
    data["oos"] = pd.concat([history, data["oos"]])


def test_history_never_cherry_picked():
    data = _inputs()
    _with_history(data, .05)
    result = assess_v93(**data)
    assert result["red_flags"]["F3"] and "history" in result["evidence"]["window_U"]
    data["card"]["history_policy"] = "diagnostic"
    assert assess_v93(**data)["evidence"]["history_state"] == "used_in_research"
    data["card"]["history_policy"] = "independent"
    data["oos"].iloc[3, data["oos"].columns.get_loc("unquoted_ratio")] = .051
    with pytest.raises(ValueError, match="未报价峰值"):
        assess_v93(**data)
    data["history"]["unquoted_peak_ratio"] = .051
    result = assess_v93(**data)
    assert result["evidence"]["history_state"] == "valuation_excluded"
    assert result["evidence"]["t_history"] is None and not result["red_flags"]["F3"]
    data["oos"] = data["oos"].drop(data["oos"].index[5])
    with pytest.raises(ValueError, match="历史收益"):
        assess_v93(**data)


def test_count_reopens_and_forward():
    data = _inputs()
    card = data["card"]
    card.update(test_use=2, N_test_prior=3,
                prior_tests=[dict(id="peer1", start="2025-12-01", end="2026-05-29", count=3)])
    assert assess_v93(**data)["evidence"]["N_test"] == 4
    level = data["benchmark_levels"]
    future = level.pct_change().loc[card["forward_start"]:]
    extra = pd.Series(np.random.default_rng(2).normal(.001, .001, len(future)), index=future.index)
    later = pd.DataFrame({"window": "forward", "benchmark_return": future, "net_return": future + extra,
                          "excess": extra, "unquoted_ratio": 0.})
    data["oos"] = pd.concat([data["oos"], later])
    assert assess_v93(**data)["evidence"]["N_test"] == 5
    data["oos"] = data["oos"].iloc[:-1]
    with pytest.raises(ValueError, match="检查日"):
        assess_v93(**data)
    card["N_test_prior"] = 0
    with pytest.raises(ValueError, match="N_test_prior"):
        assess_v93(**data)


def test_same_date_comparison_and_holm():
    data = _inputs()
    data["card"]["reference"] = "Ref"
    data["oos"]["arm__Ref"] = data["oos"]["net_return"] > 0
    with pytest.raises(ValueError, match="数值日收益"):
        assess_v93(**data)
    data["oos"]["arm__Ref"] = data["oos"]["net_return"]
    assert assess_v93(**data)["admission_review"]["first_blocker"] == "comparison"
    data["oos"]["arm__Ref"] = data["oos"]["benchmark_return"]
    assert assess_v93(**data)["admission_review"]["paired"]["Rank"]["decision"] == "采纳"
    data["card"]["primary_metric"] = "information_ratio"
    with pytest.raises(ValueError, match="IR"):
        assess_v93(**data)


def test_plateau_uses_only_preregistered_measured_fallback():
    data = _inputs()
    trials, card = data["trials"], data["card"]
    trials["B"] = trials["Rank"] + np.random.default_rng(0).normal(0, .0002, len(trials))
    card["arms"]["B"] = "candidate"
    assert assess_v93(**data)["admission_review"]["first_blocker"] == "plateau_fallback"
    card["fallback_candidate"] = "Ref"
    with pytest.raises(ValueError, match="高原回退"):
        assess_v93(**data)
    card["fallback_candidate"] = "Rank"
    assert not assess_v93(**data)["admission_review"]["blockers"]
    card["nominee"] = "B"
    with pytest.raises(ValueError, match="改选"):
        assess_v93(**data)


@pytest.mark.parametrize("field,bad", [
    ("admission_version", "v9.2"), ("design_cutoff", "2025-02-06"), ("benchmark", "custom"),
    ("horizon_days", 22), ("non_return_prediction", -1),
    ("test_candidates", ["Rank", "Lag"]), ("predictions", ["甲", "乙", "乙"]),
    ("history_policy", "independent"), ("seed", True),
])
def test_bad_card(field, bad):
    data = _inputs()
    data["card"][field] = bad
    with pytest.raises(ValueError):
        assess_v93(**data)


@pytest.fixture
def batch(tmp_path):
    path = tmp_path / "batch"
    return path, run_demo(path)


def test_new_batch_has_blank_templates_only(tmp_path):
    directory = tmp_path / "new"
    assert main(["init", "--out", str(directory)]) == 0
    assert (directory / "initial_card.json").exists() and (directory / "final_fields.json").exists()
    assert len(list(directory.iterdir())) == 13
    assert all(f.name.isascii() for f in directory.iterdir())
    assert not (directory / "research_card.json").exists()
    assert main(["register", "--batch", str(directory)]) == 2
    assert main(["init", "--out", str(directory)]) == 2
    assert not (directory / "registration.json").exists()


def test_account_without_mechanism_is_unverified_and_draw_is_fixed(batch):
    directory, _ = batch
    (directory / "accounts.json").write_text("[]", encoding="utf-8")
    dev = workflow.develop(directory)
    assert dev["pairing"]["counts"]["unverified"] == 1 and not dev["ready_ids"]
    paper = read_json(directory / "paper.json")
    paper[0]["paper_ir"] += .2
    (directory / "paper.json").write_text(json.dumps(paper), encoding="utf-8")
    with pytest.raises(ValueError, match="分层"):
        workflow.develop(directory)


def test_entry_points_and_stop_at_watch(tmp_path, capsys):
    p = tmp_path / "sample"
    assert main(["demo", "--out", str(p)]) == 0
    demo = json.loads(capsys.readouterr().out)
    assert demo["registry_written"] is False
    assert demo["ready_ids"] == ["Demo"]
    assert demo["admission_review"]["status"] == "watch"
    assert demo["admission_review"]["blockers"] == ["F1"]
    for step, flags in (("screen", []), ("dev", []), ("review", ["--seal-sha256", demo["seal_sha256"]])):
        assert main([step, "--batch", str(p), *flags]) == 0
        assert json.loads(capsys.readouterr().out) == read_json(p / f"{step}.json")
    # 再跑不覆盖已归档的文件。
    before = {f.name: f.read_bytes() for f in p.iterdir()}
    for args in (["demo", "--out", str(p)], ["register", "--batch", str(p)],
                 ["seal", "--batch", str(p)], ["dev", "--batch", str(p), "--out", str(p / "paper.json")]):
        assert main(args) == 2
    assert {f.name: f.read_bytes() for f in p.iterdir()} == before


def test_dev_does_not_open_sealed_or_later_inputs(batch, monkeypatch):
    directory, _ = batch
    original = type(directory).open

    def guard(path, *args, **kwargs):
        if path.name in {"research_card.json", "review_levels.csv", "checks.json", "oos_excess.parquet"}:
            pytest.fail(f"开发越界 {path}")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(type(directory), "open", guard)
    result = workflow.develop(directory)
    assert result["pairing"]["counts"]["sampled_missed"] == 1
    assert result["pairing"]["counts"]["not_simulated"] == 1
    assert result["selection"]["pairs"][0]["peer"] == "Peer"
    assert result["overfitting_audit"]["n_candidates"] == 1


@pytest.mark.parametrize("missing", ["column", "day", "loss"])
def test_incomplete_active_evidence_stays_pending(batch, missing):
    directory, _ = batch
    path = directory / "active_returns.parquet"
    active = pd.read_parquet(path)
    if missing == "column":
        active = active.drop(columns="Peer")
    elif missing == "day":
        active = active.iloc[:-1]
    else:
        active.iloc[0, 0] = -2.
    active.to_parquet(path)
    dev = workflow.develop(directory)
    assert dev["ready_ids"] == []
    pair, = dev["selection"]["pairs"]
    assert pair["peer"] == "Peer" and pair["status"] == "pending"
    with pytest.raises(ValueError, match="尚未通过"):
        workflow.seal(directory)


def test_bad_calendar_before_decoding_returns(batch, monkeypatch):
    directory, _ = batch
    path = directory / "trial_returns.parquet"
    source = pd.read_parquet(path)
    source.loc["2030-01-01"] = 0.
    source.to_parquet(path)
    monkeypatch.setattr(workflow, "read_daily_ledger", lambda _: pytest.fail("不得解码账户收益列"))
    with pytest.raises(ValueError, match="日期"):
        workflow.develop(directory)


@pytest.mark.parametrize("name", ["signals.csv", "trial_returns.parquet", "research_card.json", "plan.json"])
def test_input_changed_blocks_oos(batch, name, monkeypatch):
    directory, demo = batch
    with (directory / name).open("ab") as f:
        f.write(b" ")
    monkeypatch.setattr(workflow, "read_oos", lambda *args: pytest.fail("不得打开样本外"))
    with pytest.raises(ValueError, match="变更|不一致"):
        workflow.review(directory, demo["seal_sha256"])


def test_no_changing_primary_or_hash(batch):
    directory, _ = batch
    with pytest.raises(ValueError, match="外部"):
        verify_seal(directory, "f" * 64)
    initial, plan = registered(directory)
    card = read_json(directory / "research_card.json")
    card["primary_metric"] = "sharpe"
    (directory / "research_card.json").write_text(json.dumps(card), encoding="utf-8")
    with pytest.raises(ValueError, match="primary_metric"):
        final_card(directory, initial, plan)


def test_no_blind_forward_review_or_benchmark_revision(batch):
    directory, demo = batch
    with pytest.raises(ValueError, match="复核日"):
        workflow.review(directory, demo["seal_sha256"], forward_end="2030-02-04")
    path = directory / "review_levels.csv"
    ref = pd.read_csv(path)
    ref.loc[4, "H00852"] *= .8
    ref.to_csv(path, index=False)
    with pytest.raises(ValueError, match="前缀"):
        workflow.review(directory, demo["seal_sha256"])


def test_duplicate_json_keys_and_hidden_account_result(batch):
    directory, _ = batch
    accounts = directory / "accounts.json"
    accounts.write_text('[{"id":"Demo","net_excess":1.0}]', encoding="utf-8")
    with pytest.raises(ValueError, match="声明超额"):
        workflow.develop(directory)
    accounts.write_text('[{"id":"Demo","id":"other"}]', encoding="utf-8")
    with pytest.raises(ValueError, match="重复字段"):
        workflow.develop(directory)


def test_approval_requires_real_reference_and_nonempty_hypothesis():
    data = _inputs()
    data["card"]["reference"] = "Ref"
    data["trials"]["Ref"] = float("nan")
    with pytest.raises(ValueError, match="同窗对照"):
        assess_v93(**data)
    data["card"]["hypothesis"] = "   "
    with pytest.raises(ValueError, match="hypothesis"):
        assess_v93(**data)


def test_dev_only_decodes_permitted_prefix_but_seal_needs_sliced_file(batch):
    directory, _ = batch
    with (directory / "dev_levels.csv").open("ab") as stream:
        stream.write(b"2024-06-04,\xff\n")
    assert workflow.develop(directory)["ready_ids"] == ["Demo"]
    with pytest.raises(ValueError, match="裁切"):
        workflow.seal(directory)


@pytest.mark.parametrize("queue", ["replacement", "portfolio"])
def test_second_family_register_seal_and_two_forward_checkpoints(tmp_path, capsys, queue):
    data = _inputs()
    card = data["card"]
    card["forward_checks"].insert(0, "2026-12-31")
    b = tmp_path / queue / "alternate_input"
    assert main(["init", "--out", str(b)]) == 0
    capsys.readouterr()

    def fill(name, obj):
        (b / name).write_text(json.dumps(obj), encoding="utf-8")

    initial = {k: v for k, v in card.items() if k not in read_json(b / "final_fields.json")}
    fill("initial_card.json", initial)
    plan = read_json(b / "plan.json")
    plan.update(queue=queue, target="Ref", priority=["Rank"], budget=1,
                policy=dict(seed=5, pass_min=.3, near_min=.1, near_budget=1, far_budget=0),
                artifacts={k: [f"{k}.json"] for k in ("code", "inputs", "parameters", "signals")})
    for kind in plan["artifacts"]:
        write_new(b / f"{kind}.json", {"synthetic": kind})
    fill("plan.json", plan)
    assert main(["register", "--batch", str(b)]) == 2 and not (b / "registration.json").exists()
    plan["participants"] = dict(decision_maker="Synthetic D", executor="Synthetic E",
                                reviewer="Synthetic R", decision_id="Synthetic-2")
    fill("plan.json", plan)
    assert main(["register", "--batch", str(b)]) == 0
    assert read_json(b / "registration.json")["participants"] == plan["participants"]
    fill("paper.json", [dict(id=k, role=r, paper_ir=.4) for k, r in reversed(list(card["arms"].items()))])
    fill("accounts.json", [dict(id="Rank", mechanism_pass=True, increment_pass=True)])
    levels = data["benchmark_levels"].rename("H00852")
    dev = levels.loc[:card["split"]["dev"][1]]
    dev.rename("Custom").to_csv(b / "dev_levels.csv", index_label="date")
    data["trials"].rename_axis("date").reset_index().to_parquet(b / "trial_returns.parquet", index=False)
    with pytest.raises(ValueError, match="H00852"):
        workflow.develop(b)
    dev.to_csv(b / "dev_levels.csv", index_label="date")
    assert main(["screen", "--batch", str(b), "--out", str(b / "screen.json")]) == 0
    result = workflow.develop(b)
    assert result["selection"] is None and result["ready_ids"] == ["Rank"]
    write_new(b / "research_card.json", card)
    capsys.readouterr()
    assert main(["seal", "--batch", str(b)]) == 0
    digest = json.loads(capsys.readouterr().out)["seal_sha256"]
    levels.to_csv(b / "review_levels.csv", index_label="date")
    data["oos"].to_parquet(b / "oos_excess.parquet")
    fill("checks.json", {"prediction_checks": data["prediction_checks"],
                         "extreme_full": dict(data["extreme_full"], synthetic_placeholder=True)})
    with pytest.raises(ValueError, match="演练占位"):
        workflow.review(b, digest)
    fill("checks.json", {k: data[k] for k in ("prediction_checks", "extreme_full")})
    review = workflow.review(b, digest)
    assert review["research_eligibility"] == "eligible_for_review"
    assert not review["registry_written"] and not review["research_authorization"]
    assert review["independent_count"] is None and review["capital_applicability"] is None
    assert review["evidence"]["N_test"] == 1 and review["evidence"]["forward_looks"] == 0

    source = levels.pct_change().loc[card["forward_start"]:]
    extra = np.random.default_rng(42).normal(.0007, .002, len(source))
    forward = pd.DataFrame({"window": "forward", "benchmark_return": source, "net_return": source + extra,
                            "excess": extra, "unquoted_ratio": 0.})
    first, final = card["forward_checks"]
    forward.loc[forward.index > first].to_parquet(b / f"forward_{final}.parquet")
    with pytest.raises(FileNotFoundError):
        workflow.review(b, digest, forward_end=final)
    forward.loc[:first].to_parquet(b / f"forward_{first}.parquet")
    for number, day in enumerate((first, final), start=1):
        output = b / f"review_{day}.json"
        assert main(["review", "--batch", str(b), "--seal-sha256", digest,
                     "--forward-end", day, "--out", str(output)]) == 0
        ev = read_json(output)["evidence"]
        assert ev["forward_looks"] == number and ev["N_test"] == number + 1
        assert ev["window_U"]["forward"]["n_obs"] == len(forward.loc[:day])
    forward.to_parquet(b / f"forward_{final}.parquet")
    with pytest.raises(ValueError, match="不重复"):
        workflow.review(b, digest, forward_end=final)


def test_account_label_input_does_not_grant_admission(batch):
    directory, _ = batch
    report = read_json(directory / "review.json")
    base = {k: {"synthetic": True} for k in (
        "provenance", "leakage_audit", "delisted_audit", "interval_analytics", "stock_pnl_extremes",
        "robustness_diagnostics", "deploy_labels")}
    base["overfitting_audit"] = {"execution_lag_sensitivity": {"excess_retention": .72}}
    merged = workflow.compose_analytics(base, report)
    assert merged["capital_applicability"] == base["deploy_labels"]
    assert merged["research_eligibility"] == "watch" and not merged["research_authorization"]
    with pytest.raises(ValueError, match="旧评级"):
        workflow.compose_analytics(dict(base, admission_review={"status": "active"}), report)


def test_demo_roundtrips_through_standalone_diagnostic(batch, tmp_path):
    directory, _ = batch
    target = tmp_path / "diagnostic"
    assert strategy_eval.main([
        "run", "--version", "v9.3", "--selected", "Demo",
        "--trials", str(directory / "trial_returns.parquet"), "--roles", str(directory / "roles.json"),
        "--benchmark", str(directory / "benchmark.csv"), "--benchmark-name", "Synthetic_H00852",
        "--out", str(target),
    ]) == 0
    report = read_json(target / "report.json")
    assert report["synthetic_only"] is True
    audit = read_json(directory / "dev.json")["overfitting_audit"]
    for key in ("path_map", "N_eff", "F2", "plateau", "pbo_cscv"):
        assert report[key] == audit[key]
