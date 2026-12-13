"""Run individual synthetic examples with python -m examples.research_extensions MODE."""

import argparse
import json
from pathlib import Path


def clocks():
    import pandas as pd
    from engine.data.fundamentals import align_fundamentals
    from engine.factors.signals.structure import inspect_formula

    days = ["2001-01-05", "2001-01-08", "2001-01-09"]
    reports = pd.DataFrame({"effective_date": [days[1]], "sid": ["A"], "roe_ttm": [.12]})
    prices = pd.DataFrame({"date": [days[0], days[2]], "sid": ["A", "A"], "pe_ttm": [12., 15.]})
    panels = align_fundamentals(days, ["A"], reports=reports, valuations=prices, clock="preopen")
    print(pd.DataFrame({field: panel["A"] for field, panel in panels.items()}))
    spec = dict(factor_id="candidate", formula="ts_mean(close, 20)", primary_horizon=3)
    near = dict(factor_id="reference", formula="ts_mean(close, 5)")
    print(json.dumps(inspect_formula(spec, [near]), ensure_ascii=False, indent=2))


def models(out):
    import torch
    from engine.strategies.development.sequence_models import compare, restore, MODELS

    rng = torch.Generator().manual_seed(31)
    x = torch.randn(24, 12, 3, generator=rng)
    y = torch.randn(16, generator=rng)
    scores = compare(x[:16], y, x[16:], names=list(MODELS), train_label_end="2001-02-01",
                     dev_start="2001-03-01", seed=17, epochs=1, out=out)
    with torch.inference_mode():
        for name in MODELS:
            torch.testing.assert_close(scores[name], restore(out / (name + ".pt"))(x[16:]))
    print(json.dumps({k: v.tolist() for k, v in scores.items()}, allow_nan=False))


def variants():
    import numpy as np
    import pandas as pd
    from engine.strategies.admission.objectives import protection
    from engine.strategies.execution.variants import AccountConfig, Variant, run_variants

    dates = pd.bdate_range("2001-01-02", periods=60).strftime("%Y-%m-%d")
    close = pd.DataFrame({"000001": np.r_[10., 10., 9.3, np.linspace(9.2, 10, 57)]}, index=dates)
    panel = dict(open=close, close=close, adj_close=close, eligible=close > 0, traded=close > 0,
                 is_st=close < 0, total_turnover=close * 1e9, limit_up=close * 1.1, limit_down=close * .9)
    benchmark = pd.Series(np.linspace(100., 95., len(dates)), index=dates)
    rules = [Variant("base", 1, rebalance=10), Variant("stop", 1, rebalance=10, stop_loss=.05),
             Variant("dynamic", 1, rebalance=10, market_drawdown=.02, reduced_weight=.5),
             Variant("static", 1, rebalance=10, gross=.7)]
    results = run_variants(panel, benchmark, close, rules, config=AccountConfig.pure_alpha(execution_clock="open"),
                           first_trade_date=dates[1])
    for name, arm in results.items():
        print(name, len(arm["orders_df"]), arm["post_exit_10d"])
    # Include the opening asset value when converting daily NAV into returns.
    def net(name):
        nav = results[name]["nav_df"]["nav"]
        return nav / nav.shift(1, fill_value=AccountConfig.pure_alpha(execution_clock="open").initial_cash) - 1
    policy = dict(min_drawdown_gain=.01, max_annual_cost=.02, min_down_days=2)
    print(json.dumps(protection(net("dynamic"), net("base"), policy), allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["clocks", "variants", "models"])
    parser.add_argument("--out", type=Path, help="New directory for model checkpoints")
    args = parser.parse_args()
    if args.mode == "models":
        if not args.out:
            parser.error("models requires --out")
        models(args.out)
    elif args.mode == "variants":
        variants()
    else:
        clocks()
