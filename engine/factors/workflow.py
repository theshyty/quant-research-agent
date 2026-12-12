"""Independent factor workflow examples; hypotheses and approvals remain caller inputs."""

from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path

from .validation import registry


def write_json(path, data):
    with Path(path).open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def initialize(out):
    """Copy blank user-owned templates into a new folder; never imply an approval."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    templates = Path(__file__).resolve().parents[2] / "examples/factor_research/templates"
    for path in sorted(templates.iterdir()):
        if path.is_file():
            with (out / path.name).open("xb") as target:
                target.write(path.read_bytes())
    return {"directory": str(out), "status": "fill_your_roles_dates_inputs_and_decisions"}


def demo(out, *, start="2001-01-01", prefix="SYN", seed=17):
    """Synthetic prices, predeclared scores, split diagnostics, audit and pending forward window."""
    import numpy as np
    import pandas as pd
    from .signals.structure import inspect_formula
    from .screening.scores import screen_candidate
    from .screening.audit import draw, estimate
    from .evaluation.admission import admission_plan, evaluate_admission
    from .evaluation.diagnostics import evaluate
    from .validation.prepare import prepare_request

    out = Path(out)
    if out.exists():
        raise FileExistsError("演练输出已存在，请使用新目录")
    out.mkdir(parents=True)
    days = pd.bdate_range(start, periods=400).strftime("%Y-%m-%d").tolist()
    if days[-1] > registry._today():
        raise ValueError("合成开发样例请使用过去日期；前向窗口由演练另行冻结")
    roles = {"decision_maker": "synthetic-decision-owner", "executor": "synthetic-executor", "reviewer": "synthetic-reviewer"}
    split = {"Train": [days[0], days[119]], "Dev": [days[125], days[274]], "Test": [days[280], days[-1]]}
    view = {"version": prefix + "-synthetic-view", "sha256": registry.digest([seed, days, "synthetic-price-v1"]),
            "dates": days, "start": days[0], "end": days[-1], "synthetic": True}
    plan = {"batch_id": prefix + "-study", "roles": roles, "owner": roles["decision_maker"],
            "decision_id": "SYNTHETIC-DECLARED-DIRECTION", "view_version": view["version"], "view_sha256": view["sha256"],
            "horizons": [5], "folds": [split], "screen_date": days[224], "groups": 3,
            "input_scope": "precut_development", "screen_policy": {"metric": "rank_ic", "minimum": 0.0}, "synthetic": True}
    spec = {"factor_id": prefix + "-positive", "family_id": "synthetic-price-order", "cn_name": "合成价格序列",
            "logic_1line": "预先定义的合成价格均值，仅验证接口", "batch_id": plan["batch_id"], "backend": "classic",
            "formula": "ts_mean(close, 3)", "windows": [3], "value_scope": "stock", "direction": 1,
            "primary_horizon": 5, "factor_category": "alpha_rank", "admission_tier": "alpha_track_a_all_weather",
            "tags": ["合成演示"], "parents": [], "transform_type": "raw", "train_dev_test_split": split,
            "roles": roles, "benchmark": "H00852", "benchmark_verified": False, "synthetic": True}
    rejected = dict(spec, factor_id=prefix + "-negative", formula="-ts_mean(close, 3)")
    baseline = [prefix + "-base-a", prefix + "-base-b"]
    peer = dict(spec, factor_id=prefix + "-reference", formula="ts_std(close, 20)", windows=[20])
    for filename, data in (("view.json", view), ("split.json", plan), ("candidate.json", spec),
                           ("negative-candidate.json", rejected), ("baseline.json", baseline),
                           ("reference.json", {"factors": [peer]})):
        write_json(out / filename, data)
    write_json(out / "folds.json", registry.expand_folds(plan, days))
    write_json(out / "structure.json", inspect_formula(spec, [peer]))

    # The score uses only current/past closes. Labels enter at T+1 and exit T+1+H.
    # Only the predeclared development prefix is written to score inputs.
    sid = [f"{n:06d}" for n in range(1, 13)]
    time = np.arange(225)[:, None]
    rates = np.linspace(.0001, .0012, len(sid))[None, :]
    close = pd.DataFrame(10 * np.exp(time * rates), index=days[:225], columns=sid)
    scores = close.rolling(3, min_periods=3).mean()
    labels = close.shift(-6) / close.shift(-1) - 1
    positive = pd.DataFrame({"signal_date": np.repeat(close.index, len(sid)), "sid": np.tile(sid, len(close)),
                             "score": scores.to_numpy().ravel(), "label": labels.to_numpy().ravel(), "eligible": True})
    negative = positive.copy()
    negative["score"] *= -1
    positive.to_csv(out / "scores-positive.csv", index=False, lineterminator="\n")
    negative.to_csv(out / "scores-negative.csv", index=False, lineterminator="\n")
    close.rename_axis("signal_date").to_csv(out / "synthetic-close.csv", lineterminator="\n")
    ledger = out / "validation.sqlite"
    screens = []
    for candidate, sign in ((spec, "positive"), (rejected, "negative")):
        screens.append(screen_candidate(candidate, plan, view, out / f"scores-{sign}.csv", ledger,
                                         out / f"screen-{sign}", fold=1))
    rules = admission_plan(spec)
    write_json(out / "admission-plan.json", rules)
    draft = prepare_request(plan, 1, baseline, [(spec, screens[0], rules)])
    write_json(out / "test-request.json", draft)
    stops = []
    with closing(registry.connect_registry(ledger)) as db:
        try:
            registry.register_rolling_test(db, draft, view)
        except ValueError as exc:
            stops.append({"stage": "unapproved_test_request", "reason": str(exc)})
        # This decision exists only in the synthetic training ledger, not in the blank template.
        approved = dict(draft, decision_id="SYNTHETIC-ONLY-APPROVAL", synthetic=True)
        write_json(out / "synthetic-approved-request.json", approved)
        write_json(out / "registration.json", registry.register_rolling_test(db, approved, view))
    try:
        evaluate_admission(spec)
    except ValueError as exc:
        stops.append({"stage": "admission_missing_evidence", "reason": str(exc)})

    audit = {"calendar": days, "dev_period": split["Dev"], "review_period": [days[230], days[274]],
             "screen_date": plan["screen_date"], "test_start": split["Test"][0], "review_rule": "synthetic-review-v1",
             "quota_per_stratum": {"pass": 1, "reject": 1}, "near_cutoff": .05, "seed": seed, "candidates": screens}
    frozen = draw(audit)
    pending_reviews = {"freeze_sha256": frozen["freeze_sha256"], "review_rule": audit["review_rule"],
                       "review_period": audit["review_period"], "results": []}
    write_json(out / "audit-input.json", audit)
    write_json(out / "audit-frozen.json", frozen)
    write_json(out / "audit-queue.json", frozen["review_queue"])
    write_json(out / "audit-reviews.json", pending_reviews)
    write_json(out / "audit-estimate.json", estimate(frozen, pending_reviews))

    # Separately supplied synthetic daily account arms; never relabel H-day labels as daily P&L.
    n = 60
    base = [.0004 + .001 * np.sin(i / 7) for i in range(n)]
    def arm(delta, weights):
        return {"gross": [float(x + delta) for x in base], "buy_cost": [.00002] * n, "sell_cost": [.00002] * n,
                "slippage": [.00001] * n, "one_way_turnover": [.02] * n, "actual_holding_days": 5,
                "factor_weights": weights}
    group = {"horizon": 5, "pool": "matched", "baseline_id": "synthetic-budget", "rebalance_every": 5, "phase": 0,
             "common_count": [12] * n, "full_count": [12] * n, "member_horizons": {fid: 5 for fid in baseline},
             "replaced_id": baseline[1], "arms": {
                 "base": arm(0, {baseline[0]: .8, baseline[1]: .2}),
                 "added": arm(.00005, {baseline[0]: .64, baseline[1]: .16, spec["factor_id"]: .2}),
                 "replaced": arm(.00003, {baseline[0]: .8, spec["factor_id"]: .2})}}
    comparison = {"factor_id": spec["factor_id"], "factor_category": "alpha_rank", "dates": days[125:125+n],
                  "plan_id": "synthetic-paired-plan", "execution_rule": "synthetic daily closes", "cost_rule": "synthetic daily equity fractions",
                  "evidence": "simulation", "primary_horizon": 5, "lookback_days": 3, "candidate_weight": .2,
                  "bootstrap": {"block_days": 5, "resamples": 100, "seed": seed}, "groups": [group], "synthetic": True}
    write_json(out / "paired-input.json", comparison)
    write_json(out / "paired-diagnostics.json", evaluate(comparison))

    future = pd.bdate_range(date.fromisoformat(registry._today()) + timedelta(days=1), periods=40).strftime("%Y-%m-%d").tolist()
    forward = {"batch_id": prefix + "-forward", "roles": roles, "owner": roles["decision_maker"],
               "decision_id": "SYNTHETIC-FORWARD-ONLY", "start": future[0], "end": future[-1],
               "arms": [{"id": fid, "family": "synthetic-forward", "formula_sha256": registry.digest(fid),
                         "plan_sha256": rules["plan_sha256"]} for fid in ("base", "plus")],
               "baseline": "base", "baseline_members": baseline, "cost_rule": "synthetic declared fees",
               "trade_rule": "synthetic T+1 to T+1+H", "metric": "paired_net_delta", "criterion": ">0",
               "multiplicity": "all declared arms", "minimum_signals": 10, "horizon": 5, "trial_count": 2, "synthetic": True}
    write_json(out / "forward-plan.json", forward)
    with closing(registry.connect_registry(ledger)) as db:
        write_json(out / "forward-freeze.json", registry.freeze(db, forward, view))
        forward_status = registry.open_final(db, forward["batch_id"], view)
        write_json(out / "forward-status.json", forward_status)
    summary = screens[0]["Dev"]["summary"]
    record = {"id": spec["factor_id"], "version": "synthetic-v1", "name": spec["cn_name"], "formula": spec["formula"],
              "direction": 1, "horizon": 5, "start": summary["input"]["start"], "end": summary["input"]["end"],
              "tags": ["synthetic", "development-diagnostic"], "source": "independent factor workflow demo",
              "notes": "合成开发评分，正式精验缺证，前向窗口尚未揭晓", "synthetic": True,
              "summary_file": "screen-positive/dev/summary.json"}
    write_json(out / "records.json", [record])
    receipt = {"schema": "factor-workflow-demo-v1", "synthetic": True,
               "candidates_completed": 2, "diagnostic_passed": [item["passed"] for item in screens],
               "expected_stops": stops, "audit_review_pending": len(frozen["review_queue"]["candidates"]),
               "formal_admission": False, "forward": forward_status, "personal_records": "records.json",
               "limits": "合成演练不提出真实研究方向、不自动审批、不执行完整 GPU 市场快筛。"}
    write_json(out / "receipt.json", receipt)
    return receipt
