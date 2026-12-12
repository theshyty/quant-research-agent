"""D3 / I 纯内存合成数据。"""

import json
from statistics import correlation, linear_regression

import numpy as np
import pandas as pd
import pytest

from engine.strategies.selection import independence as ind


def _labels(name):
    return dict(universe_domain=name, signal_paradigm=name, holding_horizon="H5", position_regime="等权")


def test_ols_measurements_match_direct_regression():
    rng = np.random.default_rng(34)
    b = rng.normal(0., .005, 31)
    frame = pd.DataFrame({"a": b + rng.normal(.001, .01, len(b)), "b": b * .3 + rng.normal(0., .02, len(b))})
    tax = {k: _labels(k) for k in frame}
    result = ind.select_independent(frame, pd.Series(b), priority=["a"], active=["b"], taxonomy=tax,
                                    budget=1, min_days=31)
    pair = result["pairs"][0]
    fits = [linear_regression(b, frame[name]) for name in frame]
    residuals = [frame[name] - (fit.intercept + b * fit.slope) for name, fit in zip(frame, fits, strict=True)]
    assert pair["beta"] == pytest.approx(fits[0].slope)
    assert pair["beta_diff"] == pytest.approx(fits[0].slope - fits[1].slope)
    assert pair["alpha_corr"] == pytest.approx(correlation(*residuals))
    assert pair["raw_corr"] == pytest.approx(frame.corr().iloc[0, 1])
    assert pair["excess_corr"] == pytest.approx(frame.sub(b, axis=0).corr().iloc[0, 1])
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def _case():
    # 正交向量用整数构造，缩放为精确二进制小数。3、4、5 三角形给出 0.60 边界。
    dates = pd.bdate_range("2000-01-03", periods=4).strftime("%Y-%m-%d")
    a, b = np.array([[1., -1., 1., -1.], [1., 1., -1., -1.]]) / 1024
    raw = pd.DataFrame({"old": a, "new": 3*a + 4*b, "copy": 3*a + 4*b,
                        "opposite": -a, "high": 4*a + 3*b}, index=dates)
    args = dict(priority=["new", "copy", "opposite", "high"], active=["old"],
                taxonomy={k: _labels(k) for k in raw}, budget=2, min_days=4)
    return raw, pd.Series(0., index=dates), args


def test_boundary_priority_and_signed_corr():
    raw, b, args = _case()
    result = ind.select_independent(raw, b, **args)
    assert result["selected_ids"] == ["new", "opposite"]
    assert [row["status"] for row in result["rows"]] == ["selected", "conflict", "selected", "conflict"]
    pairs = {(p["id"], p["peer"]): p for p in result["pairs"]}
    assert pairs["new", "old"]["excess_corr"] == .6
    assert pairs["copy", "new"]["excess_corr"] == 1.
    assert pairs["opposite", "old"]["excess_corr"] == -1.
    assert pairs["high", "old"]["excess_corr"] > .6
    assert pairs["new", "old"]["beta"] is None and pairs["new", "old"]["alpha_corr"] is None
    assert result["window"] == {"start": b.index[0], "end": b.index[-1], "days": 4}
    reordered = dict(args, priority=["copy", "new", "opposite"], budget=1)
    result = ind.select_independent(raw, b, **reordered)
    assert result["selected_ids"] == ["copy"] and result["rows"][-1]["status"] == "budget_exhausted"


def test_same_family_and_other_one_dimension_change():
    raw, b, args = _case()
    args["taxonomy"]["new"] = dict(_labels("old"), position_regime="减仓")
    args["taxonomy"]["opposite"] = dict(_labels("old"), holding_horizon="H10")
    result = ind.select_independent(raw, b, **args)
    assert result["rows"][0]["reasons"] == ["same_family"]
    assert result["rows"][2]["reasons"] == ["insufficient_dimensions"]
    assert result["selected_ids"] == ["copy"]


def test_missing_data_pending_does_not_shorten_window():
    raw, b, args = _case()
    broken = raw.copy()
    broken.loc[b.index[1], "new"] = np.nan
    result = ind.select_independent(broken, b, **args)
    assert result["rows"][0]["status"] == "pending" and result["pairs"][0]["excess_corr"] is None
    assert result["selected_ids"] == ["copy", "opposite"]
    for r, bm, opt in (
        (raw.iloc[1:], b, args), (raw.iloc[::-1], b, args), (raw, b + np.nan, args),
        (raw, b, dict(args, min_days=5)), (raw.drop(columns="old"), b, args),
        (raw.assign(old=0.), b, args), (raw, b, dict(args, active=["missing"])),
        (raw, b, dict(args, taxonomy={k: _labels(k) for k in args["priority"]})),
    ):
        result = ind.select_independent(r, bm, **opt)
        assert not result["selected_ids"] and all(row["status"] == "pending" for row in result["rows"])


def test_empty_active_and_invalid_options():
    raw, b, args = _case()
    cold = dict(args, active=[], priority=["new", "copy"])
    assert ind.select_independent(raw, b, **cold)["selected_ids"] == ["new"]
    assert not ind.select_independent(raw, b, **dict(cold, budget=0))["selected_ids"]
    for change in (dict(priority=["new", "new"]), dict(active=["new"]), dict(budget=-1),
                   dict(budget=True), dict(min_days=1), dict(min_days=2.5)):
        with pytest.raises(ValueError):
            ind.select_independent(raw, b, **{**args, **change})
