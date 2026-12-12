"""v9.3 开发期统计与同窗比较，只用内存合成账本。"""

import json
from itertools import combinations
from math import sqrt
from statistics import NormalDist, correlation

import numpy as np
import pandas as pd
import pytest

from engine import strategy_eval
from engine.strategy_lib import statistics as stats


def example():
    days = pd.bdate_range("2000-01-03", periods=60).strftime("%Y-%m-%d")
    b = pd.Series(np.tile([.002, .003], 30), index=days)
    raw = pd.DataFrame({"a": b - .001, "b": b - .001, "control": b + .1, "diag": np.nan})
    roles = dict(a="candidate", b="candidate", control="baseline", diag="diagnostic")
    return raw, roles, b


def test_exact_paths_no_fabricated_candidate():
    raw, roles, b = example()
    raw.loc[b.index[1], "b"] = np.nextafter(raw.loc[b.index[1], "a"], .0)
    unique, excess, mapping = stats._dev_paths(raw, roles, b)
    assert mapping == {"a": "a", "b": "b"}
    assert list(unique) == ["a", "b"]
    assert excess["a"].eq(-.001).all()
    with pytest.raises(ValueError, match="真实候选"):
        stats._dev_paths(raw, dict(roles, a="diagnostic", b="baseline"), b)


def test_invalid_dev_fields_and_dates():
    raw, roles, b = example()
    for bad in (b.iloc[:-1], b.iloc[::-1], b.set_axis([b.index[0]] * len(b)), b * np.inf, b.astype(bool)):
        with pytest.raises(ValueError, match="H00852"):
            stats._dev_paths(raw, roles, bad)
    for bad in (raw.iloc[::-1], raw.assign(a=np.nan), raw.assign(a=True), raw.assign(a="bad"),
                raw.drop(columns=["diag"]), pd.concat([raw, raw[["a"]]], axis=1)):
        with pytest.raises(ValueError):
            stats._dev_paths(bad, roles, b)
    raw.attrs["roles"] = dict(roles, a="baseline")
    with pytest.raises(ValueError, match="H6"):
        stats._dev_paths(raw, roles, b)


def test_one_path_abs_win_excess_loss_and_legacy_counts():
    raw, roles, b = example()
    old = stats.trial_audit(raw, roles)
    assert old["pbo_cscv"]["n_trials"] == 2
    for names in (["a"], ["a", "b", "control", "diag"]):
        out = stats.trial_audit_v93(raw[names], {k: roles[k] for k in names}, b)
        c = out["pbo_cscv"]
        assert out["n_candidates"] == min(2, len(names))
        assert out["path_map"] == {k: "a" for k in names if k in ("a", "b")}
        assert c["n_trials"] == out["N_eff"] == 1
        assert c["pbo"] is None and not out["plateau"]
        assert c["selection_counts"] == {"a": 924}
        assert c["prob_oos_loss"] == 1 and c["prob_absolute_loss"] == 0 and out["F2"]
        assert json.loads(json.dumps(out, allow_nan=False)) == out


def test_relative_winner_is_kept_for_absolute_loss():
    b = pd.Series(np.tile([-.015, -.016, -.014, -.015, -.015], 12))
    # 甲跟踪误差为零，始终跑赢基准但绝对亏损。乙绝对收益更高，超额波动较大。
    raw = pd.DataFrame({"A": b + .005, "B": np.tile([.05, -.04, .03, -.04, .05], 12)})
    out = stats.trial_audit_v93(raw, {"A": "candidate", "B": "candidate"}, b)
    c = out["pbo_cscv"]
    assert c["selection_counts"] == {"A": 924, "B": 0}
    assert c["prob_oos_loss"] == 0 and c["prob_absolute_loss"] == 1
    assert c["pbo"] == 0 and not out["F2"]


def test_frozen_column_order_midranks_and_all_zero():
    # 同倍缩放保持 IR 相等，路径仍各自独立保留。账本首列先于角色字典顺序。
    s = pd.Series(np.tile([1., -1., 1., 2., 1.], 12) / 1024)
    b = s * 0.
    raw = pd.DataFrame({"z": s, "a": 2 * s})
    out = stats.trial_audit_v93(raw, dict(a="candidate", z="candidate"), b)
    assert out["N_eff"] == pytest.approx(1.)
    assert out["pbo_cscv"]["selection_counts"] == {"z": 924, "a": 0}
    assert out["pbo_cscv"]["pbo"] == 1 and out["plateau"]
    zeros = stats.trial_audit_v93(pd.DataFrame({"cash": b}), {"cash": "candidate"}, b)
    assert zeros["pbo_cscv"]["prob_oos_loss"] == zeros["pbo_cscv"]["prob_absolute_loss"] == 1
    assert zeros["F2"] and not zeros["plateau"]


def test_all_days_vs_direct_replay_and_excess_effective_rank():
    rng = np.random.default_rng(29)
    b = pd.Series(rng.normal(.0015, .01, 65))
    raw = pd.DataFrame(rng.normal(.0005, .006, (65, 3)), columns=list("ABC")).add(b, axis=0)
    out = stats.trial_audit_v93(raw.assign(alias=raw["C"]), dict.fromkeys("ABC", "candidate") |
                               {"alias": "candidate"}, b)
    stats_block = out["pbo_cscv"]
    assert stats_block["block_lengths"] == [6] * 5 + [5] * 7 and stats_block["used_days"] == 65
    excess = raw.sub(b, axis=0).to_numpy()
    corr = np.array([[correlation(x, y) for x in excess.T] for y in excess.T])
    assert out["N_eff"] == pytest.approx(9 / np.square(corr).sum())
    assert out["path_map"]["alias"] == "C" and out["n_candidates"] == 4
    # 直接枚举全部留出组合，逐日重算，独立核对选优、排序和双重亏损率。
    parts = np.array_split(np.arange(len(b)), 12)
    losses, absolute, overfit = 0, 0, 0
    counts = np.zeros(3, dtype=int)
    for pick in combinations(range(12), 6):
        source = excess[np.concatenate([parts[j] for j in pick])]
        remain = np.concatenate([parts[j] for j in range(12) if j not in pick])
        hold = excess[remain]
        best = np.argmax(source.mean(axis=0) / source.std(axis=0, ddof=1))
        counts[best] += 1
        ranks = (hold.mean(axis=0) / hold.std(axis=0, ddof=1)).argsort().argsort() + 1
        overfit += int(ranks[best] <= 2)
        losses += int(hold[:, best].mean() <= 0)
        absolute += int(raw.to_numpy()[remain, best].mean() <= 0)
    assert stats_block["pbo"] == overfit / 924
    assert stats_block["prob_oos_loss"] == losses / 924
    assert stats_block["prob_absolute_loss"] == absolute / 924
    assert stats_block["selection_counts"] == dict(zip("ABC", counts, strict=True))


def test_exact_f2_boundary_16_blocks():
    # 二进制位权使 12,870 个留出半段的和唯一。第 3861 个恰好均值为零。
    weights = 2 ** np.arange(16)
    ordered = sorted(sum(subset) for subset in combinations(weights, 8))
    for count in (3860, 3861):
        s = np.repeat((weights - ordered[count - 1] / 8) / 2**24, 5)
        out = stats.trial_audit_v93(pd.DataFrame({"x": s}), {"x": "candidate"}, pd.Series(s * 0), 16)
        assert out["pbo_cscv"]["prob_oos_loss"] == count / 12870
        assert out["F2"] is (count == 3861)


def test_plateau_and_invalid_blocks():
    s = np.repeat([.001, .004] * 6, 5)
    raw = pd.DataFrame({"a": s, "b": .005 - s})
    roles = {"a": "candidate", "b": "candidate"}
    b = raw.a * 0
    out = stats.trial_audit_v93(raw, roles, b)
    assert out["plateau"] and not out["F2"] and out["pbo_cscv"]["pbo"] >= .5
    for blocks in (12., 8, 16):
        with pytest.raises(ValueError):
            stats.trial_audit_v93(raw, roles, b, blocks)


def test_true_information_ratio_diagnostic_and_explicit_legacy():
    b = {"test": pd.Series([.001, -.009, .010, -.002])}
    delta = pd.Series([.001, -.002, .003, .005])
    x = {"test": b["test"] + delta}
    with pytest.raises(ValueError, match="仅作诊断"):
        stats.compare(x, b, "information_ratio")
    with pytest.raises(ValueError, match="仅作诊断"):
        stats.compare_many({"x": x}, b, "information_ratio")
    legacy = stats.compare_v92(x, b, "information_ratio")
    assert legacy["point"] == pytest.approx(252 * delta.mean())
    assert stats.compare_many_v92({"x": x}, b, "information_ratio")["x"]["point"] == legacy["point"]
    diagnostic = stats.information_ratio_diagnostic(x, b)
    assert diagnostic["information_ratio"] == pytest.approx(sqrt(252) * delta.mean() / delta.std())
    assert diagnostic["tracking_error"] == pytest.approx(sqrt(252) * delta.std())
    assert "decision" not in diagnostic
    assert stats.information_ratio_diagnostic(b, b)["information_ratio"] is None
    with pytest.raises(ValueError, match="逐日配对"):
        stats.information_ratio_diagnostic({"test": delta[1:]}, b)


def test_cdar_tie_and_legacy_behavior():
    b = {"test": pd.Series([-.005, .02, -.06, .004])}
    eq = stats.compare(b, b, "cdar")
    assert eq["statistic"] == eq["test_statistic"] == .5 and eq["decision"] == "不确定"
    assert eq["exact_tie"] and eq["draws"] == 0
    legacy = stats.compare_v92(b, b, "cdar")
    assert legacy["decision"] == "拒绝" and legacy["statistic"] == 0
    assert legacy["draws"] == 2000 and "exact_tie" not in legacy
    history = pd.Series([-.01, .02, -.03], index=[-3, -2, -1])
    split = stats.compare({**b, "history": history + .01}, {**b, "history": history}, "cdar")
    assert not split["exact_tie"] and split["test_exact_tie"] and split["test_statistic"] == .5


def test_cdar_direction_strict_limit_probability_and_minimum():
    limit = NormalDist().cdf(-1)
    assert stats._cdar_decision(.90, limit, -.01, -.01) == "不确定"
    assert stats._cdar_decision(.90, np.nextafter(limit, 1.), -.01, -.01) == "采纳"
    assert stats._cdar_decision(.8995, 1., -.012, -.01) == "不确定"
    assert stats._cdar_decision(1., 1., -.009, -.01) == "不确定"
    assert stats._cdar_decision(.10, 1., -.01, -.01) == "拒绝"
    assert stats._cdar_decision(.1005, 1., -.01, -.01) == "不确定"


@pytest.mark.parametrize("extension", ["csv", "parquet"])
def test_v93_input_roundtrip_and_exact_distinct_path(tmp_path, extension):
    raw, roles, market = example()
    raw = raw.assign(diag=0.)
    raw.loc[market.index[0], "b"] = np.nextafter(raw.loc[market.index[0], "a"], .0)
    trials, benchmark = tmp_path / f"trials.{extension}", tmp_path / f"ref.{extension}"
    for path, data in [(trials, raw), (benchmark, market.to_frame("benchmark_return"))]:
        data.index.name = "date"
        if extension == "csv":
            data.to_csv(path)
        else:
            data.to_parquet(path)
    mapping = tmp_path / "roles.json"
    mapping.write_text(json.dumps(roles), encoding="utf-8")
    out = tmp_path / "result"
    cli = ["run", "--selected", "b", "--trials", str(trials), "--roles", str(mapping),
           "--version", "v9.3", "--out", str(out)]
    assert strategy_eval.main(cli) == 2 and not out.exists()
    assert strategy_eval.main(cli + ["--benchmark", str(benchmark), "--benchmark-name", "Example"]) == 0
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["path_map"] == {"a": "a", "b": "b"}
    assert report["statistics_version"] == "v9.3" and report["benchmark"] == "Example"
    assert report["pbo_cscv"]["pbo_unavailable_reason"] is None
    assert report["F2"] and report["pbo_cscv"]["prob_absolute_loss"] == 0.
    assert report["status"] == "diagnostics_only" and report["admission"] is None
    with pytest.raises(ValueError, match="engine.strategies review"):
        strategy_eval.assess(report, None, {})


def test_v93_uses_all_days_and_maps_selected_alias():
    raw, roles, _, _ = strategy_eval._example()
    raw = raw.iloc[:67].copy()
    raw["B"] = raw["A"]
    market = raw["Base"]
    report = strategy_eval.diagnose(raw, roles, "B", benchmark=market)
    audit, dsr = report["pbo_cscv"], report["dsr"]
    assert report["selected_trial"] == "B" and report["path_map"]["B"] == "A"
    assert dsr["n_trials"] == audit["n_trials"] == report["N_eff"] == 1
    assert dsr["date_range"] == audit["date_range"] == report["dev_range"]
    assert dsr["n_obs"] == audit["used_days"] == len(raw)
    assert audit["pbo"] is None and audit["pbo_unavailable_reason"] == "single_unique_path"
    active = raw["A"] - market
    expected = sqrt(252) * active.mean() / active.std()
    assert report["information_ratio_diagnostic"]["information_ratio"] == pytest.approx(expected)
    assert dsr["sharpe_ann"] == pytest.approx(expected, abs=1e-6)
    with pytest.raises(ValueError, match="日历"):
        strategy_eval.diagnose(raw, roles, "B", benchmark=market.iloc[:-1])
    with pytest.raises(ValueError, match="v9.2"):
        strategy_eval.diagnose(raw, roles, "B", version="v9.2", benchmark=market)
    old = strategy_eval.diagnose(raw, roles, "B")
    assert old == strategy_eval.diagnose(raw, roles, "B", version="v9.2")
    assert old["statistics_version"] == "v9.2"
    assert old["pbo_cscv"]["n_trials"] == 2 and old["dsr"]["n_obs"] == 60
