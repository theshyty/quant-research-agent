"""Synthetic-only checks of independent factor stages and evidence boundaries."""

from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys

import pytest

from engine.factors.evaluation.admission import admission_plan, evaluate_admission, validate_admission
from engine.factors.evaluation.diagnostics import evaluate
from engine.factors.screening.audit import draw, estimate
from engine.factors.screening.scores import screen_candidate
from engine.factors.signals.structure import inspect_formula
from engine.factors.validation import registry as reg
from engine.factors.validation.prepare import prepare_request
from engine.factors.workflow import demo, initialize
from engine.report.factor_usage import ACTIVE, select_pool


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def study(tmp_path_factory):
    path = tmp_path_factory.mktemp("factor-workflow") / "study"
    receipt = demo(path)
    return path, receipt


def test_demo_computes_and_preserves_expected_stops(study):
    path, receipt = study
    assert receipt["diagnostic_passed"] == [True, False]
    assert len(receipt["expected_stops"]) == 2
    assert receipt["audit_review_pending"] == 2 and not receipt["formal_admission"]
    assert receipt["forward"]["status"] == "待新增未见样本"
    summary = read(path / "screen-positive/dev/summary.json")
    record = read(path / "records.json")[0]
    assert record["start"] == summary["input"]["start"]
    assert record["end"] == summary["input"]["end"]
    assert (path / record["summary_file"]).is_file()
    screen = read(path / "screen-positive/screen.json")
    assert len(screen["input_sha256"]) == 64
    assert "Test" not in screen
    days = read(path / "view.json")["dates"]
    assert days.index(screen["Dev"]["end"]) - days.index(screen["Dev"]["mature_signal_end"]) == 6
    with pytest.raises(FileExistsError):
        demo(path)


def test_second_window_and_identifiers(tmp_path):
    path = tmp_path / "other"
    receipt = demo(path, start="2011-01-03", prefix="OTHER", seed=29)
    assert receipt["diagnostic_passed"] == [True, False]
    assert read(path / "records.json")[0]["id"] == "OTHER-positive"
    assert read(path / "view.json")["start"] == "2011-01-03"


def test_init_and_structure_without_torch_or_site_packages(tmp_path, study):
    path = tmp_path / "blank"
    initialize(path)
    assert read(path / "split.json")["decision_id"] is None
    assert read(path / "view.json")["dates"] == []
    assert read(path / "baseline.json") == []
    script = """import json,sys
from engine.factors.signals.structure import inspect_formula
from engine.formula.ast_structure import formula_tree
spec=json.loads(open(sys.argv[1],encoding='utf-8').read())
assert inspect_formula(spec)['nodes']==1
assert 'torch' not in sys.modules and 'numpy' not in sys.modules
"""
    result = subprocess.run([sys.executable, "-X", "utf8", "-B", "-S", "-c", script,
                             str(study[0] / "candidate.json")], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr


def test_formula_budget_reference_and_safe_dsl(study):
    spec = read(study[0] / "candidate.json")
    assert inspect_formula(spec)["max_similarity"] is None
    near = inspect_formula(spec, [dict(spec, factor_id="other", formula="ts_mean(close, 5)")])
    assert near["requires_incremental_comparison"] and near["closest"] == "other"
    with pytest.raises(ValueError, match="完全重复"):
        inspect_formula(spec, [dict(spec, factor_id="other")])
    for formula in ("ts_mean(close, 7)", "abs(abs(abs(abs(abs(abs(close))))))",
                    "ts_mean(close,3)+ts_mean(close,5)+ts_mean(close,10)"):
        with pytest.raises(ValueError):
            inspect_formula(dict(spec, formula=formula, windows=[]))
    assert inspect_formula(dict(spec, backend="dsl"))["nodes"] == 1
    with pytest.raises(ValueError):
        inspect_formula(dict(spec, backend="dsl", formula="__import__('os').system('x')"))


def pool_rows(n=31):
    return [dict(factor_id=f"F{i:02}", cn_name=f"Synthetic {i}", direction=1, formula="close", tags=[],
                 lifecycle_status=ACTIVE, is_cluster_rep=True, cluster_id=f"C{i}", composite_score=1 / (i + 1),
                 factor_category="alpha_rank", admission_tier="alpha_track_a_all_weather", primary_horizon=5,
                 allowed_uses=["linear", "tree"], strategy_bucket="declared", rank_ic_ir=2.,
                 g10_ann_excess_h00852=.04, recent_12m_rank_ic=.02) for i in range(n)]


def test_one_selector_no_implicit_cap_and_explicit_cap():
    import numpy as np
    from engine.factor_lib.metrics import select_pool as legacy
    rows = pool_rows()
    matrix = np.eye(len(rows))
    assert len(legacy(rows, matrix)) == 31
    assert legacy(rows, matrix) == select_pool(rows, matrix)
    assert len(legacy(rows, matrix, top_k=4)) == 4
    assert legacy([], np.empty((0, 0))) == []
    rows[0].update(allowed_uses=["tree"], usage_note="仅用于树模型")
    assert len(legacy(rows, matrix)) == 30
    assert len(legacy(rows, matrix, usage="tree")) == 31
    for row in rows:
        row["allowed_uses"] = []
    assert legacy(rows, matrix) == []
    with pytest.raises(ValueError):
        legacy(rows, np.eye(2))


def test_conditional_unknown_has_zero_weight():
    row = pool_rows(1)[0]
    row.update(admission_tier="alpha_track_b_conditional_regime", applicable_regime="R", off_behavior="zero_weight",
               allowed_uses=["conditional"])
    assert not select_pool([row], [[1.]])
    unknown = select_pool([row], [[1.]], usage="conditional")
    assert unknown[0]["gate_state"] == "UNKNOWN" and unknown[0]["suggested_weight"] == 0


def register_completion(db, plan, screen):
    reg.record_uses(db, [dict(batch=plan["batch_id"], role=f"screen_{screen['fold']}",
                             start=plan["folds"][0]["Train"][0], end=screen["screen_date"],
                             source=plan["view_version"], factor=screen["factor_id"], family=screen["family"],
                             formula=screen["formula_sha256"], evidence=reg.digest(plan))])
    reg.record_screen_completed(db, screen)


def test_approval_folds_baseline_and_identity_are_bound(study):
    path, _ = study
    plan, view, spec = (read(path / name) for name in ("split.json", "view.json", "candidate.json"))
    screen, rules = read(path / "screen-positive/screen.json"), read(path / "admission-plan.json")
    draft = prepare_request(plan, 1, read(path / "baseline.json"), [(spec, screen, rules)])
    approved = dict(draft, decision_id="synthetic-test-approval")
    with closing(reg.connect_registry(":memory:")) as db:
        with pytest.raises(ValueError):
            reg.register_rolling_test(db, draft, view)
        with pytest.raises(ValueError, match="快筛完成"):
            reg.register_rolling_test(db, approved, view)
        register_completion(db, plan, screen)
        assert reg.register_rolling_test(db, approved, view)["candidates"] == 1
        reg.register_rolling_test(db, approved, view)
        assert db.execute("select count(*) from events where action='rolling_test'").fetchone()[0] == 1
        with pytest.raises(ValueError, match="已经登记"):
            reg.register_rolling_test(db, dict(approved, baseline_members=["different"]), view)
        with pytest.raises(ValueError):
            reg.register_rolling_test(db, dict(approved, owner="another-owner"), view)
        changed_roles = dict(approved, roles=dict(plan["roles"], reviewer="changed"))
        with pytest.raises(ValueError):
            reg.register_rolling_test(db, changed_roles, view)
        checked = dict(spec, admission_result={"plan_sha256": rules["plan_sha256"]})
        reg.check_registered_test(db, checked, view, plan["folds"][0])
        with pytest.raises(ValueError):
            reg.check_registered_test(db, dict(checked, direction=-1), view, plan["folds"][0])
    with pytest.raises(ValueError):
        prepare_request(plan, 1, read(path / "baseline.json"), [(spec, dict(screen, fold=2), rules)])


def test_interrupted_calculation_keeps_contact_without_completion(study, tmp_path, monkeypatch):
    import engine.factor_eval as evaluator
    path, _ = study
    plan, view, spec = (read(path / name) for name in ("split.json", "view.json", "candidate.json"))
    original = evaluator.evaluate_factor
    calls = 0
    def fail_second(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("synthetic interruption")
        return original(*args, **kwargs)
    monkeypatch.setattr(evaluator, "evaluate_factor", fail_second)
    db_path = tmp_path / "registry.sqlite"
    with pytest.raises(RuntimeError, match="interruption"):
        screen_candidate(spec, plan, view, path / "scores-positive.csv", db_path, tmp_path / "partial")
    with closing(reg.connect_registry(db_path)) as db:
        assert db.execute("select count(*) from exposure").fetchone()[0] == 1
        assert db.execute("select count(*) from events where action='screen_complete'").fetchone()[0] == 0


def test_audit_keeps_denominator_and_rejects_cross_fold(study):
    path, _ = study
    frozen, reviews = read(path / "audit-frozen.json"), read(path / "audit-reviews.json")
    result = estimate(frozen, reviews)
    assert result["population"] == 2 and result["sampled_pending"] == 2
    assert result["miss_rate"] is None and result["unreviewed"] == 2
    task = read(path / "audit-input.json")
    task["candidates"][1]["fold"] = 2
    with pytest.raises(ValueError, match="混入"):
        draw(task)


def test_paired_diagnostics_missing_styles_and_no_common_dates(study):
    task = read(study[0] / "paired-input.json")
    output = evaluate(task)["horizons"]["H5"]["pools"]["matched"]
    assert output["comparisons"]["added"]["net_delta_pp"] > 0
    assert output["replacement_status"] == "已配对"
    assert "缺逐股截面" in output["style"]["status"]
    task["groups"][0]["common_count"] = [0] * len(task["dates"])
    with pytest.raises(ValueError, match="共同股票日"):
        evaluate(task)


def alpha_evidence():
    roles = {"decision_maker": "owner", "executor": "executor", "reviewer": "reviewer"}
    spec = {"factor_id": "synthetic-alpha", "batch_id": "synthetic", "formula": "close", "value_scope": "stock",
            "direction": 1, "primary_horizon": 5, "factor_category": "alpha_rank", "admission_tier": "alpha_track_a_all_weather",
            "roles": roles, "benchmark_verified": True, "train_dev_test_split": {
                "Train": ["2001-01-02", "2002-12-30"], "Dev": ["2003-02-03", "2003-12-30"],
                "Test": ["2004-02-02", "2004-12-30"]}}
    paired = dict(paired_days=150, mean_g10_minus_covered=.004, mean_g10_minus_g1=.01,
                  mean_g10_minus_h00852=.008, g10_ann_excess_h00852=.04,
                  max_abs_corr=.69, month_win_rate=.6, monotonicity=.7)
    values = {"Train": {"rank_ic": .01}, "Dev": {"rank_ic": .04}, "Test": dict(paired, rank_ic=.02),
              "Full": dict(paired, rank_ic=.02, rank_ic_ir=1.5, nw_t=2.5, orth_resid_rank_ic_ir=.6,
                           complete_years=3, positive_complete_years=3, drop_top_quarter_ic=.01,
                           drop_top_quarter_nw_t=2.5, complete_recent_months=12, recent_12m_rank_ic=.01,
                           recent_12m_g10_excess_h00852=0.)}
    frozen = admission_plan(spec)
    segments = {name: dict(dates=frozen["plan"]["periods"][name], horizon=5, nw_lag=4,
                           n_days=800 if name == "Full" else 200, **value) for name, value in values.items()}
    spec["admission_evidence"] = {**frozen, "segments": segments}
    return spec


def test_mechanical_result_approval_and_benchmark_stay_separate():
    spec = alpha_evidence()
    initial = evaluate_admission(spec)
    assert initial["passed"] and not initial["standard_admission"]
    spec["admission_decision"] = {"decision": "admit", "decision_id": "synthetic-review", "reviewer": "reviewer",
                                  "reason": "synthetic fixture", "scope": "test only", "evidence_sha256": initial["evidence_sha256"]}
    assert validate_admission(spec)["standard_admission"]
    for edit in ({"benchmark_verified": False}, {"synthetic": True}):
        with pytest.raises(ValueError):
            validate_admission(dict(spec, **edit))
    changed = deepcopy(spec)
    changed["roles"]["reviewer"] = "another-person"
    with pytest.raises(ValueError, match="冻结计划"):
        evaluate_admission(changed)
    with pytest.raises(ValueError, match="自定义基准"):
        admission_plan(dict(spec, benchmark="MY-BENCHMARK"))
    with pytest.raises(ValueError, match="指纹"):
        evaluate_admission(dict(spec, admission_decision=dict(spec["admission_decision"], evidence_sha256="0" * 64)))


def test_forward_daily_signals_and_single_reveal(monkeypatch):
    days = [(date(2001, 1, 1) + timedelta(days=i)).isoformat() for i in range(40)]
    clock = [days[6]]
    monkeypatch.setattr(reg, "_today", lambda: clock[0])
    def view(end):
        return dict(version="synthetic", sha256=reg.digest(end), dates=days[:end + 1], start=days[0], end=days[end])
    early, latest = view(6), view(20)
    latest["verified_prefix_sha256"] = early["sha256"]
    roles = {"decision_maker": "owner", "executor": "executor", "reviewer": "reviewer"}
    plan = dict(batch_id="synthetic-forward", owner="owner", decision_id="synthetic", roles=roles,
                start=days[8], end=days[20], minimum_signals=5, horizon=3, trial_count=2,
                arms=[dict(id=k, family=k, plan_sha256=reg.digest(k), formula_sha256=reg.digest([k])) for k in ("A", "B")],
                baseline="A", baseline_members=["seed"], trade_rule="synthetic", cost_rule="synthetic",
                metric="synthetic", criterion="synthetic", multiplicity="synthetic")
    with closing(reg.connect_registry(":memory:")) as db:
        frozen = reg.freeze(db, plan, early)
        assert reg.open_final(db, plan["batch_id"], early)["status"] == "待新增未见样本"
        with pytest.raises(ValueError, match="锁给"):
            reg.freeze(db, dict(plan, batch_id="renamed"), early)
        for day in days[8:17]:
            clock[0] = day
            packet = dict(day=day, freeze_sha256=frozen["freeze_sha256"], signals={k: reg.digest([k, day]) for k in ("A", "B")})
            reg.commit_signals(db, plan["batch_id"], packet)
        with pytest.raises(ValueError, match="当天"):
            reg.commit_signals(db, plan["batch_id"], dict(packet, day=days[8]))
        clock[0] = days[20]
        bad_prefix = dict(latest, verified_prefix_sha256="0" * 64)
        with pytest.raises(ValueError, match="前缀"):
            reg.open_final(db, plan["batch_id"], bad_prefix)
        assert len(reg.open_final(db, plan["batch_id"], latest)["mature_days"]) == 9
        with pytest.raises(ValueError):
            reg.open_final(db, plan["batch_id"], latest)
        result = dict(freeze_sha256=frozen["freeze_sha256"], results={k: reg.digest(k) for k in ("A", "B")})
        assert reg.close_final(db, plan["batch_id"], result) == "revealed"
        with pytest.raises(ValueError):
            reg.close_final(db, plan["batch_id"], result)


def test_review_cli_preserves_failed_soft_item_and_never_admits(tmp_path):
    from engine.factors.evaluation.admission import main

    spec = alpha_evidence()
    spec["admission_evidence"]["segments"]["Full"]["rank_ic_ir"] = 1.4
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(spec), encoding="utf8")
    assert main(["--spec", str(path), "--queue", str(tmp_path / "queue")]) == 0
    (record,) = (tmp_path / "queue").glob("*.json")
    result = read(record)
    assert not result["can_deploy"]
    assert not result["evidence"]["passed"] and not result["evidence"]["standard_admission"]
    assert result["evidence"]["review"]["status"] == "pending_user_review"
    assert len(result["evidence"]["review"]["soft_failures"]) == 1
