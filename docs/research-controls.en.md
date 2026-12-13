# Reproduce the checks with synthetic inputs

[Home](../README.en.md) · [Chinese reference](research-controls.md) · [Examples](../examples/research_extensions.py)

Use the repository root and a new output folder. Both core demonstrations run without model credentials or a private database.

```sh
python -m pip install -r requirements.txt
python -m engine.factors demo --out runs/factor-study
python -m engine.strategies demo --out runs/strategy-study
python -m examples.research_extensions clocks
python -m examples.research_extensions variants
```

## Know what was observable

The [alignment helper](../engine/data/fundamentals.py) takes a pre-cut market calendar, security identifiers and one or both input tables. Keep filing dates, publication timestamps and revisions in your own audit records. The effective date must be the first trading session when that version was available before the open. Supply a full row at each revision, including missing values.

| Input | Keys | Timing |
| --- | --- | --- |
| reports | effective_date, sid | 13 possible report fields. Replace the previous version on its effective date |
| valuations | date, sid | 7 possible close fields. Use the current row after close or the previous market session before open |

In the clocks example, Monday has the new ROE and Friday's valuation. Tuesday has no pre-open valuation because Monday had no closing value. The helper relies on the complete calendar and availability information you supply.

## Screen a declared hypothesis

In [structure](../engine/factors/signals/structure.py), a 20-session input remains medium term even if you forecast three days ahead. Longest lookbacks of 1–5, 6–10, 11–60 and over 60 sessions have separate labels. Keep warm-up, forecast, rebalance and realized holding times separate. Compare active peers from the relevant historical snapshot with --reference and --active-only. Exact syntax trees stop. A similarity of 0.80 or greater requests an incremental comparison. Compare the original portfolio with an addition and an actual replacement at the same cost and exposure budget.

Select a subset of H1, H3, H5, H10, H20, H40, H60 and H120. The longest declared horizon determines the minimum gap. Use one horizon per supplied score table. Before running screen, freeze a screen_policy in split.json. In addition to the original simple rank correlation example, [three routes](../engine/factors/screening/routes.py) accept a benchmark_return column in the same decimal units and holding window as each label.

| Route | Example | Evidence |
| --- | --- | --- |
| stable | `{"route":"stable","fraction":0.1,"min_days":40}` | Positive average rank correlation and selected excess over enough days |
| recent | `{"route":"recent","recent_days":60,"min_days":20}` | Positive recent correlation above the prior period, positive recent excess and sufficient days in both |
| event | `{"route":"event","event_threshold":2.0,"min_events":6}` | Positive mean excess and at least 60% wins by default, with triggers spaced by H sessions |

Sparse or incomplete event evidence stays under observation. Inspect selected and labeled counts. Other signal categories need their own evidence. With complete hard checks, at least 90% of individual soft checks may qualify for human review. Standard admission still needs every applicable check and verification. The screen itself cannot grant admission.

## Compare protection with an unchanged baseline

The [variant example](../engine/strategies/execution/variants.py) runs a baseline, a stop, a drawdown rule and a fixed allocation through the same daily account. Inspect attempted exits separately from fills and returns ten sessions after full liquidation. The fixed allocation is illustrative. Match exposure for an actual timing comparison and flag any retrospective match.

For defense or portfolio studies set primary_metric to cdar, name a baseline as reference, and freeze the following objective in the initial and final cards. Replace defense with portfolio to compare a portfolio before and after a component change.

```json
{"kind":"defense","min_drawdown_gain":0.015,"max_annual_cost":0.01,"min_down_days":20}
```

Supply matched net daily returns in the development table and arm__Ref in each validation window if the baseline is named Ref. [Protection](../engine/strategies/admission/objectives.py) requires an improved mean of the deepest 5% of daily drawdowns, a sufficient reduction in maximum drawdown, enough baseline down days, downside capture below one and an annualized arithmetic cost within budget. Preserve all return flags.

## Compare optional models

With a compatible PyTorch installation run the following in a new child directory. The archive checks reject parent traversal, symbolic links and junctions.

```sh
python -m examples.research_extensions models --out runs/fold-example
```

The [model helper](../engine/strategies/development/sequence_models.py) returns individual predictions and a preweighted blend. Choose a subset of linear, dlinear, transformer, patchtst and pathformer_lite. These are compact scalar regressors inspired by the architectures. The example checks checkpoint restoration. It makes no paper replication or performance claim. Supply samples × lookback × features, with the final training label known before the first development signal. Verify every individual row separately.

## Preserve objections

Use --queue followed by your local review directory on factors admission or strategies review. The strategy demo keeps watch and F1 in admission_review. Its user_review entry allows a human to consider the issue. A return candidate can have at most one issue, excluding E0 and a plateau fallback violation. Protection objectives must pass every applicable window. Each queued record retains the evidence. No record authorizes capital allocation, changes a production registry or submits orders.
