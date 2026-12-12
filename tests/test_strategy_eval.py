"""从试验表到可选的证据核对。只使用合成输入。"""
import json

import numpy as np
import pandas as pd
import pytest

from engine import strategy_eval as app
from engine.strategy_lib.statistics import compare_many, evidence


def test_all_arms_logged_but_only_candidates_affect_inference():
    x, roles, _, _ = app._example()
    x = x.iloc[1:]
    result = app.diagnose(x, roles, "A")
    assert result["roles"] == roles
    assert result["selected_trial"] == "A"
    assert result["status"] == "diagnostics_only" and result["admission"] is None
    assert result["n_candidates"] == result["pbo_cscv"]["n_trials"] == 2
    assert result["pbo_cscv"]["used_days"] == result["dsr"]["n_obs"] == 108
    assert result["pbo_cscv"]["date_range"] == result["dsr"]["date_range"]
    assert result["pbo_cscv"]["trimmed_leading_days"] == 11
    assert 1 < result["N_eff"] < 2 and result["N_eff"] == result["dsr"]["n_trials"]
    x["Cost"], x["Base"] = .7, -.5
    assert app.diagnose(x, roles, "A") == result
    x["B"] = x["A"]
    assert app.diagnose(x, roles, "A")["N_eff"] == pytest.approx(1)


@pytest.mark.parametrize("error", ["role", "selected", "duplicate", "nan", "dates", "attrs", "bool"])
def test_bad_ledger_is_not_silently_trimmed(error):
    x, roles, _, _ = app._example()
    if error == "role":
        roles.pop("Base")
    elif error == "duplicate":
        x = pd.concat([x, x.iloc[-1:]])
    elif error == "nan":
        x.iloc[0, 1] = np.nan
    elif error == "dates":
        x = x.iloc[::-1]
    elif error == "attrs":
        x.attrs["roles"] = dict(roles, Cost="baseline")
    elif error == "bool":
        x["B"] = True
    with pytest.raises(ValueError):
        app.diagnose(x, roles, "Base" if error == "selected" else "A")


def test_flat_positive_out_of_sample_is_not_a_loss():
    x, roles, _, _ = app._example()
    x["A"] = x["B"] = .001
    result = app.diagnose(x, roles, "A")
    assert result["pbo_cscv"]["prob_oos_loss"] == 0
    assert result["F2"] is False
    assert result["pbo_cscv"]["n_oos_nonpositive"] == 0


@pytest.fixture(scope="module")
def material():
    x, roles, oos, checks = app._example()
    return app.diagnose(x, roles, "A"), oos, checks


@pytest.mark.parametrize("key,value,gate", [
    ("st_buys", 1, "H1"), ("unverified_buys", 1, "H1"),
    ("delisted_at_buy_count", 1, "H2"), ("s4_unquoted_peak", .05001, "H3"),
    ("ledger_reconciled", False, "H4"), ("test_rows", 1, "H5"),
    ("point_in_time_checked", False, "H5"), ("arms", {}, "H6"),
    ("research_card_sha256", "invalid", "H6"), ("model_bundle", "failed", "H7"),
])
def test_gate_precedes_grade(material, key, value, gate):
    r, oos, checks = material
    status = app.assess(r, oos, {**checks, key: value})
    assert status["status"] == "blocked" and status["failed_gates"] == [gate]
    assert status["grade"] is None and "evidence" not in status


def test_reject_malformed_or_unverified_fields(material):
    r, oos, checks = material
    for key, value in (("st_buys", False), ("s1_unquoted_peak", np.nan), ("N_test", 0),
                       ("history_unavailable_reason", ""), ("windows", {}), ("selected", "B"),
                       ("mechanism", None), ("f1_mode", "off"), ("top10_robust", "false")):
        with pytest.raises(ValueError):
            app.assess(r, oos, {**checks, key: value})
    with pytest.raises(ValueError, match="unverified_buys"):
        app.assess(r, oos, {k: v for k, v in checks.items() if k != "unverified_buys"})


def test_no_dev_in_grade_or_silent_loss_of_dates(material):
    r, oos, checks = material
    with pytest.raises(ValueError, match="窗口"):
        app.assess(r, oos.iloc[1:], checks)
    with pytest.raises(ValueError, match="test"):
        app.assess(r, oos.assign(window="dev"), checks)
    early = oos.copy()
    early.index = pd.bdate_range("2023-02-02", periods=len(early)).strftime("%Y-%m-%d")
    bounds = {"test": [early.index[0], early.index[-1], len(early)]}
    with pytest.raises(ValueError, match="Dev"):
        app.assess(r, early, dict(checks, windows=bounds))


def test_shadow_f1_labels_and_caps_are_separate(material):
    report, oos, c = material
    # 固定上游 F2 状态，只考察 F1、E 和部署标签的分流。
    r = dict(report, F2=False)
    c = dict(c, predictions_checked=True, s1_unquoted_peak=.05, N_test=7)
    high = oos.assign(excess=oos.excess + .01, A=oos.A + .01)
    result = app.assess(r, high, c)
    assert result["grade"] == "E3"
    assert result["evidence"]["dsr"]["n_trials"] == 7
    assert result["status"] == "eligible_for_review" and not result["research_authorization"]
    assert not result["deploy_labels"]["capacity_50m"] and result["deploy_labels"]["era_untested"]
    assert result["f1_report"]["red"] and not result["red_flags"]["F1"]
    assert result["red_flags"]["F3"] is None
    assert app.assess(r, high, dict(c, f1_mode="enforced"))["status"] == "watch"
    assert app.assess(r, high, dict(c, primary_metric_changed_after_dev=True))["status"] == "watch"
    assert app.assess(dict(r, F2=True), high, c)["status"] == "watch"
    low = oos.assign(excess=oos.excess - .01, A=oos.A - .01)
    assert app.assess(r, low, c)["status"] == "closed"


def test_evidence_uses_real_mean_and_separate_centers():
    idx = pd.bdate_range("2021-03-01", periods=40)
    u = {"history": pd.Series(np.tile([-.004, -.002], 10), index=idx[:20]),
         "test": pd.Series(np.tile([.004, .010], 10), index=idx[20:])}
    ev = evidence(u, 1, 1.4, False)
    assert ev["hac_U"]["mean"] == pytest.approx(.002)
    assert ev["F3"] and ev["dsr"]["n_trials"] == 1.4
    assert ev["grade"] == "E3"
    moderate = pd.Series(np.tile([-.009, .011, -.01, .01], 60))
    assert evidence({"test":moderate}, 2, 1.5, False)["grade"] in {"E1","E3"}


def test_pairing_and_holm_control():
    base = pd.Series(np.random.default_rng(7).normal(.001, .01, 120))
    gain = pd.Series(np.random.default_rng(2).normal(.002, .002, 120))
    b = {"test":base}
    result = compare_many({"x":{"test":base + gain}, "y":b}, b)
    assert result["x"]["decision"] == "采纳" and result["y"]["decision"] == "不确定"
    assert result["x"]["p_holm"] >= result["x"]["p_one_sided"]
    with pytest.raises(ValueError, match="配对"):
        compare_many({"x":{"test":base.iloc[1:]}}, b)


def test_cli_roundtrip_parquet_and_protect_inputs(tmp_path):
    demo, output = tmp_path / "demo", tmp_path / "out"
    assert app.main(["demo", "--out", str(demo)]) == 0
    trials = pd.read_csv(demo / "trials.csv", index_col="date")
    trials.attrs["roles"] = json.loads((demo / "roles.json").read_text(encoding="utf-8"))
    ledger = tmp_path / "ledger.parquet"
    trials.to_parquet(ledger)
    args = ["run", "--trials", str(ledger), "--selected", "A", "--out", str(output),
            "--oos", str(demo / "oos.csv"), "--checks", str(demo / "checks.json")]
    assert app.main(args) == 0
    saved = (output / "report.json").read_bytes()
    result = json.loads(saved)
    assert result["synthetic_only"] and result["admission"]["evidence"]["window_U"]["test"]["n_obs"] == 80
    assert app.main(args) == 2 and (output / "report.json").read_bytes() == saved
    assert app.main(args[:-2]) == 2
    duplicate = tmp_path / "bad.csv"
    duplicate.write_text("date,A,A\n2023-04-03,0,1", encoding="utf-8")
    assert app.main(["run", "--trials", str(duplicate), "--selected", "A", "--out", str(tmp_path / "bad")]) == 2
    assert not (tmp_path / "bad").exists()


@pytest.mark.parametrize("column", ["excess", "A", "Base"])
def test_oos_direction_flags_are_not_returns(material, column):
    r, oos, checks = material
    direction = oos[column] > 0
    with pytest.raises(ValueError, match="布尔"):
        app.assess(r, oos.assign(**{column: direction}), checks)
