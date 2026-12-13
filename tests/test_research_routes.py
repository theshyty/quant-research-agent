"""End-to-end synthetic checks for data clocks, information windows and review routes."""

import json

import numpy as np
import pandas as pd
import pytest

from engine.data.fundamentals import CLOSE, REPORT, align_fundamentals
from engine.factors.evaluation.admission import review_eligibility
from engine.factors.screening.scores import screen_candidate
from engine.factors.signals.periods import classify, period
from engine.factors.validation.registry import expand_folds
from engine.factors.workflow import demo


def test_financial_clock_revision_and_market_gap():
    dates = ["2001-01-05", "2001-01-08", "2001-01-09", "2001-01-10"]
    reports = pd.DataFrame({"sid": ["A", "A"], "effective_date": [dates[0], dates[2]], "roe_ttm": [3., np.nan]})
    values = pd.DataFrame({"sid": ["A", "A"], "date": [dates[0], dates[2]], "pe_ttm": [9., 8.]})
    args = dict(reports=reports, valuations=values)
    pre = align_fundamentals(dates, ["A", "B"], clock="preopen", **args)
    post = align_fundamentals(dates, ["A", "B"], clock="after_close", **args)
    assert (len(REPORT), len(CLOSE)) == (13, 7)
    np.testing.assert_allclose(pre["pe_ttm"]["A"], [np.nan, 9, np.nan, 8])
    np.testing.assert_allclose(post["pe_ttm"]["A"], [9, np.nan, 8, np.nan])
    np.testing.assert_allclose(pre["roe_ttm"]["A"], [3, 3, np.nan, np.nan])
    assert pre["roe_ttm"]["B"].isna().all()
    with pytest.raises(ValueError):
        align_fundamentals(dates[:2], ["A"], clock="preopen", **args)


def test_periods_follow_parents_and_do_not_invent_horizon():
    assert [period(i) for i in (5, 6, 10, 11, 60, 61)] == ["短线", "偏短线", "偏短线", "中线", "中线", "长线"]
    rows = [dict(factor_id="child", parents=["parent"], formula="ts_mean(parent,3)"),
            dict(factor_id="parent", formula="ts_mean(close,20)")]
    classify(rows)
    assert rows[0]["information_window_days"] == 20
    assert rows[0]["forecast_horizon"] is None
    rows[1]["parents"] = ["child"]
    with pytest.raises(ValueError, match="循环"):
        classify(rows)


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("data") / "synthetic"
    demo(root)
    def read(name):
        return json.loads((root / name).read_bytes())
    return read("candidate.json"), read("split.json"), read("view.json"), root / "scores-positive.csv"


def test_long_horizon_embargo(inputs):
    _, plan, _, _ = inputs
    days = pd.bdate_range("2001-01-01", periods=650).strftime("%Y-%m-%d").tolist()
    fold = dict(Train=[days[0], days[125]], Dev=[days[246], days[381]], Test=[days[502], days[-1]])
    split = dict(plan, horizons=[40, 60, 120], folds=[fold])
    assert expand_folds(split, days)[0]["horizons"][-1] == 120
    fold["Test"][0] = days[501]
    with pytest.raises(ValueError, match="隔离"):
        expand_folds(split, days)


@pytest.mark.parametrize("route", ["recent", "event", "stable"])
def test_cpu_routes_and_prefix(inputs, tmp_path, route):
    spec, plan, view, source = inputs
    frame = pd.read_csv(source, dtype={"sid": str})
    frame["benchmark_return"] = 0.
    dates = sorted(frame.signal_date.unique())
    order = frame.groupby("signal_date").cumcount()
    frame["score"] = order
    frame["label"] = order * .001
    policy = dict(route=route, recent_days=30, min_days=10, fraction=.20)
    if route == "recent":
        frame.loc[frame.signal_date < dates[-36], "label"] *= -1
    if route == "event":
        policy["event_threshold"] = 100.
        frame.loc[(order == 1) & frame.signal_date.isin(dates[-46:-31]), "score"] = 200.
    frame.to_csv(tmp_path / "scores.csv", index=False)
    result = screen_candidate(spec, dict(plan, screen_policy=policy), view, tmp_path / "scores.csv",
                              tmp_path / "ledger.sqlite", tmp_path / "result")
    metrics = result["route_metrics"]
    assert metrics["mature_days"] == 94 and result["evidence"] == "development_only"
    if route == "event":
        assert metrics["event_sessions"] == 15 and metrics["independent_events"] == 3
        assert result["passed"] is None
    else:
        assert result["passed"] is True


def test_review_never_overrides_hard_checks():
    checks = [dict(segment="Test", metric=str(i), actual=i, passed=i > 0) for i in range(10)]
    gates = {"quality": {"checks": checks}}
    assert review_eligibility(gates)["eligible"]
    checks[1]["passed"] = False
    assert not review_eligibility(gates)["eligible"]
    checks[1]["passed"] = True
    gates["direction"] = {"checks": [checks[0]]}
    assert not review_eligibility(gates)["eligible"]


def test_peers_use_the_frozen_membership_only():
    from engine.factors.signals.structure import research_peers
    from engine.report.factor_usage import ACTIVE, WATCH, DORMANT
    member = dict(lifecycle_status=ACTIVE, factor_category="alpha_rank", value_scope="stock")
    peers = [member, dict(member, lifecycle_status=WATCH), dict(member, lifecycle_status=DORMANT),
             dict(member, value_scope="market"), dict(member, factor_category="risk_control")]
    assert research_peers(peers, "alpha_rank", "stock") == [member]


def test_incomplete_parent_is_not_a_short_signal():
    rows = [dict(factor_id="C", parents=["B"], formula="ts_mean(B,5)")]
    classify(rows)
    assert rows[0]["information_period"] == "待核"
