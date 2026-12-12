"""仅用内存合成记录核查纸面分层和同配置配对。"""

import json

import pytest

from engine.strategies.development import screening


POLICY = {"seed": 37, "pass_min": .3, "near_min": .1, "near_budget": 1, "far_budget": 2}


def _paper():
    scores = [.3, .6, .1, .15, .2, -.1, -.2, .09, .09]
    return [{"id": str(i), "paper_ir": score} for i, score in enumerate(scores)]


def test_plan_boundaries_and_independent_draws():
    out = screening.screen_candidates(_paper(), POLICY)
    review = out["review_ids"]
    assert [r["group"] for r in out["rows"]] == ["pass"] * 2 + ["near"] * 3 + ["far"] * 4
    assert out["aliases"] == {} and review[:2] == ["1", "0"]
    assert review[2] in "234" and len(set(review[3:]) & set("5678")) == 2
    full = screening.screen_candidates(_paper(), dict(POLICY, near_budget=99))["review_ids"]
    assert set(full[2:5]) == set("234") and full[-2:] == review[-2:]


def test_structure_only_and_trial_roles():
    paper = [{"id": k, "paper_ir": .2, "structure_sha256": "a" * 64} for k in ("a", "alias")]
    paper += [{"id": "same_return", "paper_ir": .2}, {"id": "reference", "role": "baseline"},
              {"id": "stress", "role": "diagnostic", "paper_ir": 8}]
    out = screening.screen_candidates(paper, POLICY)
    assert out["aliases"] == {"alias": "a"}
    assert out["groups"]["near"]["population"] == 2 and out["groups"]["pass"]["population"] == 0


def _sim(key, net=.01, mechanism=True, increment=True):
    return {"id": key, "net_excess": net, "mechanism_pass": mechanism, "increment_pass": increment}


def test_dev_account_replaces_paper_and_keeps_sampling_denominators():
    paper = _paper()
    scheduled = screening.screen_candidates(paper, POLICY)
    assert scheduled["counts"]["not_simulated"] == 9
    _, _, near, far, pending = scheduled["review_ids"]
    extra = next(k for k in ("5", "6", "7", "8") if k not in (far, pending))
    accounts = [_sim("1", net=0.), _sim("0", increment=False), _sim(near),
                _sim(far, mechanism=False), _sim(pending, increment=None), _sim(extra)]
    out = screening.screen_candidates(paper, POLICY, accounts)
    assert scheduled["review_ids"] == out["review_ids"]
    assert set(out["passed_ids"]) == {near, extra}
    assert out["groups"]["near"]["sampled_missed"] == 1
    assert out["groups"]["far"] == {
        "population": 4, "selected": 2, "not_selected": 2, "sampled": 2, "sampled_paired": 1,
        "sampled_missed": 0, "paired": 2, "missed": 1, "passed": 1, "unverified": 1, "not_simulated": 1,
    }
    assert out["counts"]["paired"] == 5 and out["counts"]["not_simulated"] == 3
    assert out["counts"]["unverified"] == 1
    assert json.loads(json.dumps(out, allow_nan=False)) == out


def test_pair_alias_once_and_never_promote_reference():
    rows = [{"id": k, "paper_ir": .2, "structure_sha256": "b" * 64} for k in ("a", "b")]
    rows += [{"id": "base", "role": "baseline"}, {"id": "diag", "role": "diagnostic"}]
    out = screening.screen_candidates(rows, POLICY, [_sim("base"), _sim("b"), _sim("diag")])
    assert out["counts"]["unique_candidates"] == 1 and out["counts"]["candidates"] == 2
    assert out["counts"]["trials"] == 4 and out["passed_ids"] == ["b"]
    assert out["rows"][0]["status"] == "not_simulated"
    with pytest.raises(ValueError, match="账户结果不一致"):
        screening.screen_candidates(rows, POLICY, [_sim("a"), _sim("b", net=-.1)])
    with pytest.raises(ValueError, match="指纹不符"):
        screening.screen_candidates(rows, POLICY, [dict(_sim("a"), structure_sha256="c" * 64)])


def test_zero_budget_additional_simulations_and_incomplete_checks():
    out = screening.screen_candidates(_paper(), dict(POLICY, near_budget=0, far_budget=0),
                                      [_sim("3"), _sim("4", net=None), {"id": "7", "net_excess": .2}])
    assert out["review_ids"] == ["1", "0"] and out["passed_ids"] == ["3"]
    counts = out["counts"]
    assert counts["sampled"] == counts["sampled_missed"] == 0
    assert counts["paired"] == counts["missed"] == 1
    assert counts["unverified"] == 2 and counts["not_simulated"] == 6


def test_invalid_policy_and_unpaired_records():
    for change in ({"seed": -1}, {"near_budget": True}, {"far_budget": 2.5},
                   {"pass_min": .1}, {"near_min": float("nan")}):
        with pytest.raises(ValueError):
            screening.screen_candidates(_paper(), {**POLICY, **change})
    for trial in ({"id": "x", "paper_ir": float("inf")}, {"id": "x", "role": "bad"},
                  {"id": "x", "paper_ir": .5, "structure_sha256": "bad"}, _paper()[0]):
        with pytest.raises(ValueError):
            screening.screen_candidates([*_paper(), trial], POLICY)
    for actual in ([_sim("other")], [_sim("1"), _sim("1")], [_sim("0", mechanism=1)],
                   [_sim("0", net=True)], [_sim("0", net=float("nan"))]):
        with pytest.raises(ValueError):
            screening.screen_candidates(_paper(), POLICY, actual)
