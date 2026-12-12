"""Synthetic regression cases for the standalone diagnostics and shared computations."""

from itertools import combinations
import json

import numpy as np
import pandas as pd
import pytest

from engine.overfit import diagnostics as diag


def _trials():
    return pd.DataFrame(
        np.random.default_rng(49).normal(0.0006, 0.009, (47, 3)),
        index=pd.bdate_range("2023-01-02", periods=47).strftime("%Y-%m-%d"),
        columns=["A", "B", "C"],
    )


@pytest.mark.parametrize("extension", [None, "csv", "parquet"])
def test_cscv_and_dsr_share_actual_sample_and_basis(tmp_path, extension):
    raw = _trials()
    trials = diag.save_trial_returns(raw, tmp_path / "trials.parquet")
    output = tmp_path / "result.json"
    args = ["--trials", str(trials), "--blocks", "4", "--selected", "A", "--output", str(output)]
    expected = raw
    if extension:
        # Exclude one interior date and the last day. The CSV is in reverse order.
        bm = pd.Series(np.linspace(-0.002, 0.005, len(raw)), index=raw.index, name="benchmark_return")
        frame = bm.drop(raw.index[[11, -1]]).rename_axis("date").reset_index()
        path = tmp_path / f"benchmark.{extension}"
        if extension == "csv":
            frame.iloc[::-1].to_csv(path, index=False)
        else:
            frame["date"] = pd.to_datetime(frame["date"])
            frame.to_parquet(path, index=False)
        args.extend(["--metric", "excess_sharpe", "--benchmark", str(path)])
        expected = raw.drop(raw.index[[11, -1]]).sub(bm, axis=0).dropna()
    trim = len(expected) % 4
    expected = expected.iloc[trim:]

    assert diag.main(args) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    cscv, dsr = report["pbo_cscv"], report["dsr"]
    assert dsr["n_obs"] == cscv["used_days"] == len(expected)
    assert dsr["date_range"] == cscv["date_range"] == [expected.index[0], expected.index[-1]]
    assert cscv["trimmed_leading_days"] == trim
    assert cscv["excluded_benchmark_dates"] == (raw.index[[11, -1]].tolist() if extension else [])
    assert report["trial_scope"] == "legacy_all_columns_as_candidates"
    # Compute both the winner and cross-trial spread on the independently aligned matrix.
    srs = expected.mean() / expected.std(ddof=1)
    assert dsr["sharpe_ann"] == pytest.approx(np.sqrt(252) * srs["A"], abs=1e-6)
    ref = diag.compute_deflated_sharpe_ratio(expected["A"], 3, sr_trials_std_daily=srs.std(ddof=1))
    assert dsr["dsr"] == ref["dsr"]
    assert dsr["expected_max_sr_ann"] == ref["expected_max_sr_ann"]
    assert cscv["pbo"] == diag.compute_pbo_cscv(expected, n_blocks=4)["pbo"]


@pytest.mark.parametrize("invalid", [np.nan, np.inf])
def test_bad_candidate_data_is_rejected_even_in_trimmed_leading_rows(invalid):
    raw = _trials()
    raw.iloc[0, 2] = invalid
    with pytest.raises(ValueError, match="候选"):
        diag.compute_pbo_cscv(raw, n_blocks=4)


def test_repeated_trial_dates_and_benchmark_dates_are_ambiguous():
    raw = _trials()
    duplicate = pd.concat([raw.iloc[:1], raw])
    with pytest.raises(ValueError, match="日期"):
        diag.compute_pbo_cscv(duplicate, n_blocks=4)
    with pytest.raises(ValueError, match="基准"):
        diag.compute_pbo_cscv(raw, n_blocks=4, metric="excess_sharpe", benchmark_returns=duplicate["A"])


def test_legacy_cli_rejects_embedded_roles(tmp_path):
    raw = _trials()
    raw.attrs["roles"] = {"A": "candidate", "B": "candidate", "C": "baseline"}
    path = diag.save_trial_returns(raw, tmp_path / "roles.parquet")
    with pytest.raises(ValueError, match="python -m engine.strategy_eval run"):
        diag.main(["--trials", str(path), "--blocks", "4"])


def test_save_roles_keeps_original_dataframe_unchanged(tmp_path):
    raw = _trials()
    roles = {"A": "candidate", "B": "candidate", "C": "diagnostic"}
    path = diag.save_trial_returns(raw, tmp_path / "roles.parquet", roles=roles)
    assert diag.load_trial_returns(path).attrs["roles"] == roles
    assert "roles" not in raw.attrs


def test_absent_selected_trial_is_an_explicit_error(tmp_path):
    trials = diag.save_trial_returns(_trials(), tmp_path / "trials.parquet")
    with pytest.raises(ValueError, match="候选"):
        diag.main(["--trials", str(trials), "--blocks", "4", "--selected", "absent"])


def test_cli_protects_inputs_and_validates_benchmark(tmp_path):
    trials = diag.save_trial_returns(_trials(), tmp_path / "trials.parquet")
    benchmark = tmp_path / "benchmark.csv"
    benchmark.write_text("date,close\n2023-01-02,100\n", encoding="utf-8")
    args = ["--trials", str(trials), "--blocks", "4", "--metric", "excess_sharpe"]
    with pytest.raises(ValueError, match="--benchmark"):
        diag.main(args)
    args.extend(["--benchmark", str(benchmark)])
    with pytest.raises(ValueError, match="benchmark_return"):
        diag.main(args)
    for source in (trials, benchmark):
        before = source.read_bytes()
        with pytest.raises(ValueError, match="--output"):
            diag.main(args + ["--output", str(source)])
        assert source.read_bytes() == before


def test_constant_column_does_not_create_a_spurious_sharpe_spread():
    aligned = _trials().iloc[3:]
    aligned["constant"] = 0.0002
    observed = diag.compute_trial_dsr(aligned, "A", 4, full_precision=True)
    control = diag.compute_trial_dsr(aligned[["A", "B", "C"]], "A", 4, full_precision=True)
    # The constant arm still counts as a trial but its Sharpe is undefined.
    assert observed["expected_max_sr_ann"] == control["expected_max_sr_ann"]
    assert observed["dsr"] == pytest.approx(control["dsr"], abs=1e-12)


@pytest.mark.parametrize("metric", ["sortino", "calmar"])
def test_positive_without_downside_is_never_reported_as_loss(metric):
    # A positive arm without downside must rank above a finite positive score.
    trials = pd.DataFrame({
        "market": [-0.01, 0.003, 0.004, 0.005, 0.003] * 4,
        "up": [0.002, 0.003, 0.002, 0.003, 0.002] * 4,
    })
    out = diag.compute_pbo_cscv(trials, n_blocks=4, metric=metric)
    assert out["is_winner_selection_freq"] == {"up": 1.0}
    assert out["prob_oos_loss"] == 0.0
    assert out["performance_degradation"]["slope"] is None
    json.dumps(out, allow_nan=False)
    out = diag.compute_pbo_cscv(trials.abs(), n_blocks=4, metric=metric)
    assert out["prob_oos_loss"] == 0.0


@pytest.mark.parametrize("daily,probability", [(0.001, 0.0), (0.0, 1.0), (-0.001, 1.0)])
def test_oos_uses_nonpositive_returns_even_when_score_is_undefined(daily, probability):
    trials = pd.DataFrame({"A": [daily] * 20, "B": [daily] * 20})
    assert diag.compute_pbo_cscv(trials, n_blocks=4)["prob_oos_loss"] == probability


def test_calmar_includes_the_first_loss_of_each_split():
    blocks = np.array([[-d, 0.03, 0.03, 0.03, 0.03] for d in (0.08, 0.06, 0.04, 0.02)])
    raw = pd.DataFrame({"A": blocks.ravel(), "B": [-0.01] * 20})
    out = diag.compute_pbo_cscv(raw, n_blocks=4, metric="calmar", annualization=10)
    scores = []
    for a, b in combinations(range(4), 2):
        nav = np.r_[1.0, np.cumprod(1 + blocks[[a, b]].ravel())]
        max_drawdown = (1 - nav / np.maximum.accumulate(nav)).max()
        scores.append((nav[-1] - 1) / max_drawdown)
    assert out["performance_degradation"]["mean_is"] == pytest.approx(np.mean(scores), abs=1e-6)


@pytest.mark.parametrize("invalid", [np.nan, np.inf, -np.inf, None])
def test_invalid_selected_sharpe_does_not_disappear(invalid):
    with pytest.raises(ValueError, match="选中"):
        diag.parameter_plateau_check({"base": invalid, "left": 1.0, "right": 1.1}, "base")


def test_pbo_cutoff_agrees_with_tier():
    assert diag.PBO_YELLOW_MAX == diag.PBO_RED_MIN == 0.50
    assert "黄灯" in diag.pbo_tier(0.45)
    assert "黄灯" in diag.pbo_tier(np.nextafter(0.50, 0))
    assert "红灯" in diag.pbo_tier(0.50)


def test_fractional_trial_count_and_precision_survive_batch_calculation():
    raw = _trials().iloc[3:]
    direct = diag.compute_deflated_sharpe_ratio(raw["A"], 1.1, full_precision=True)
    assert direct["n_trials"] == 1.1
    assert direct["expected_max_sr_ann"] >= 0
    aligned, trim = diag.align_trial_returns(_trials(), n_blocks=4)
    assert trim == 3
    pd.testing.assert_frame_equal(raw, aligned)
    result = diag.compute_trial_dsr(aligned, "A", 1.1, full_precision=True)
    assert result["dsr"] == direct["dsr"] != round(result["dsr"], 6)
    assert diag.compute_trial_dsr(aligned, "A", 1.1)["dsr"] == round(result["dsr"], 6)
