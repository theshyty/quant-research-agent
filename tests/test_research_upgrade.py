"""仅用合成数据，验证保护目标可独立送审、日线风控与模型复算。"""

import numpy as np
import pandas as pd
import pytest

from engine.strategies.admission.objectives import objective, protection, review_case
from engine.strategies.admission.strategy_admission import assess_v93
from engine.strategies.execution.variants import Variant, run_variants, AccountConfig
from engine.strategies.admission.strategy_admission import VERSION


def _inputs():
    # 训练后有 10 日以上预热，开发后的隔离窗覆盖同一最大期限。
    split = {"train": ["1993-01-04", "1995-12-12"], "dev": ["1996-01-02", "1996-12-31"],
             "embargo": ["1997-01-02", "1997-02-05"], "test": ["1997-02-06", "1998-12-03"]}
    card = {
        "admission_version": VERSION, "hypothesis": "合成示例", "mechanism": "示例机制",
        "primary_metric": "annual_excess", "reference": None,
        "predictions": ["超额正", "成本低", "换手低"], "non_return_prediction": 1,
        "kill_criteria": "预先登记", "premortem": ["甲", "乙", "丙"], "expected_effect": "合成",
        "arms": {"Rank": "candidate", "Ref": "baseline", "Lag": "diagnostic"},
        "fallback_candidate": None, "blocks": 12, "horizon_days": 10, "seed": 123,
        "split": split, "design_cutoff": "1996-12-31",
        "test_candidates": ["Rank"], "nominee": "Rank", "prior_tests": [], "N_test_prior": 0, "test_use": 1,
        "history_policy": "unavailable", "history_reason": "依赖历史库未覆盖的公告版本",
        "forward_checks": ["1999-01-29"], "forward_start": "1998-12-04",
    }
    rng = np.random.default_rng(471)
    dates = pd.bdate_range("1995-12-12", "1999-01-29").strftime("%Y-%m-%d")
    levels = pd.Series(100 * np.cumprod(1 + rng.normal(.0001, .001, len(dates))), index=dates)
    market = levels.pct_change()
    net = market + rng.normal(.001, .002, len(dates))
    dev = net.loc[slice(*split["dev"])]
    trials = pd.DataFrame({"Rank": dev, "Ref": dev * .5, "Lag": dev - .0003})
    oos = pd.DataFrame({"net_return": net, "benchmark_return": market, "excess": net - market,
                        "window": "test", "unquoted_ratio": 0.}).loc[slice(*split["test"])]
    core = {k: {"grade": "yellow", "adjusted_annual_excess": .01}
            for k in ("stock_best_1pct", "day_best_1pct")}
    full = {"start": split["dev"][0], "end": split["test"][1], "F1": False, "core": core,
            "calibration": {"n_random": 200, "n_boot": 2000, "average_block_days": 20, "seed": 123}}
    return dict(card=card, selected="Rank", trials=trials, benchmark_levels=levels, oos=oos,
                prediction_checks=[True, True, None], extreme_full=full)


def test_defense_without_return_lead():
    inputs = _inputs()
    card = inputs["card"]
    card.update(
        primary_metric="cdar",
        reference="Ref",
        objective=dict(kind="defense", min_drawdown_gain=0.005, max_annual_cost=0.10, min_down_days=15),
    )
    trials, oos = inputs["trials"], inputs["oos"]
    for tab, col, ref in [(trials, "Rank", "Ref"), (oos, "net_return", "arm__Ref")]:
        tab[ref] = np.resize([-0.02, 0.0201], len(tab))
        tab[col] = 0.2 * tab[ref] - 0.0001
    oos["excess"] = oos.net_return - oos.benchmark_return
    result = assess_v93(**inputs)["admission_review"]
    assert "dev_nonpositive" in result["blockers"]
    assert result["objective"]["windows"]["test"]["downside_capture"] < 1
    assert review_case(result)["status"] == "pending_user_review"
    assert not review_case(result)["can_deploy"]
    bad = trials.Ref.iloc[1:]
    with pytest.raises(ValueError):
        protection(trials.Rank, bad, objective(card))
    with pytest.raises(ValueError):
        objective(dict(card, reference=None))


def test_daily_variants_postexit_and_prefix():
    days = pd.bdate_range("2003-01-01", periods=50).strftime("%Y-%m-%d")
    px = pd.DataFrame({"000001": np.r_[10.0, 10.0, 9.0, np.linspace(9, 10, 47)]}, index=days)
    panel = dict(
        open=px,
        close=px,
        adj_close=px,
        eligible=px > 0,
        traded=px > 0,
        total_turnover=px * 1e9,
        is_st=px < 0,
        limit_up=px * 1.1,
        limit_down=px * 0.9,
    )
    bm = pd.Series(np.linspace(100, 98, 50), index=days)
    rules = [
        Variant("hold", 1),
        Variant("stop", 1, stop_loss=0.05, rebalance=10),
        Variant(
            "risk", 1, trend_days=3, market_drawdown=0.005, vol_window=5, vol_target=0.1, inverse_vol=True
        ),
    ]
    result = run_variants(
        panel,
        bm,
        px,
        rules,
        config=AccountConfig.pure_alpha(execution_clock="open"),
        first_trade_date=days[1],
    )
    assert result["stop"]["post_exit_10d"][0]["exit_date"] == days[3]
    assert result["stop"]["post_exit_10d"][0]["post_exit_10d"] == pytest.approx(
        px.iloc[13, 0] / px.iloc[3, 0] - 1
    )
    assert result["hold"]["post_exit_10d"] == []
    assert all(arm["st_buy_check"]["passed"] for arm in result.values())
    assert result["risk"]["decision_trace"][-1]["target"] <= 0.5
    with pytest.raises(ValueError):
        Variant("bad", 2, rebalance=0)


def test_model_fold_reload_and_fixed_blend(tmp_path):
    # 与现有 model_store 单测相同，隔离 Windows PyArrow / Torch 动态库。
    import importlib.util
    if importlib.util.find_spec("torch") is None:
        pytest.skip("optional PyTorch")
    import multiprocessing

    worker = multiprocessing.get_context("spawn").Process(target=_roundtrip, args=(tmp_path,))
    worker.start()
    worker.join(120)
    assert worker.exitcode == 0


def _roundtrip(tmp_path):
    import torch
    from engine.strategies.development.sequence_models import compare, restore, MODELS

    generator = torch.Generator().manual_seed(8)
    x, y = torch.randn(18, 11, 3, generator=generator), torch.randn(18, generator=generator)
    options = dict(
        seed=13, epochs=1, names=list(MODELS), train_label_end="2000-01-01", dev_start="2000-02-02"
    )
    scores = compare(x[:12], y[:12], x[12:], out=tmp_path / "fold", **options)
    assert torch.allclose(scores["ensemble"], torch.stack([scores[n] for n in MODELS]).mean(0), atol=1e-6)
    for name in MODELS:
        net = restore(tmp_path / "fold" / (name + ".pt"))
        assert torch.allclose(scores[name], net(x[12:]), atol=1e-6)
        assert torch.allclose(net.center, x[:12].mean((0, 1)))
    with pytest.raises(ValueError):
        compare(x[:12], y[:12], x[12:], **dict(options, dev_start="1999-12-31"))


def test_user_queue_is_separate_and_immutable(tmp_path):
    from engine.strategies.demo import run_demo
    from engine.strategies.__main__ import main
    import json

    dest = tmp_path / "demo"
    demo = run_demo(dest)
    args = ["review", "--batch", str(dest), "--seal-sha256", demo["seal_sha256"], "--queue", str(tmp_path / "候选待审")]
    assert main(args) == 0
    assert main(args) == 0
    (path,) = (tmp_path / "候选待审").glob("*.json")
    queued = json.loads(path.read_bytes())
    assert not queued["can_deploy"]
    assert queued["evidence"]["user_review"]["issues"] == ["F1"]
    assert not (tmp_path / "strategy_registry.json").exists()


def test_protected_development_negative_excess(tmp_path):
    from engine.strategies.workflow import develop
    from engine.strategies.registration.freeze import register, write_new

    data = _inputs()
    card, ledger = data["card"], data["trials"]
    card.update(
        primary_metric="cdar",
        reference="Ref",
        objective=dict(kind="portfolio", min_drawdown_gain=0.005, max_annual_cost=0.10, min_down_days=10),
    )
    ledger["Ref"] = np.resize([-0.02, 0.0201], len(ledger))
    ledger["Rank"] = ledger["Ref"] * 0.2 - 0.0001
    write_new(tmp_path / "initial_card.json", card)
    write_new(
        tmp_path / "plan.json",
        dict(
            participants=dict(decision_maker="owner", reviewer="review", executor="exec", decision_id="demo"),
            queue="portfolio",
            target="base",
            budget=1,
            priority=["Rank"],
            policy=dict(seed=7, pass_min=0.5, near_min=0.1, near_budget=1, far_budget=1),
        ),
    )
    register(tmp_path)
    write_new(
        tmp_path / "paper.json",
        [dict(id="Rank", paper_ir=-0.4), dict(id="Ref", role="baseline"), dict(id="Lag", role="diagnostic")],
    )
    write_new(tmp_path / "accounts.json", [dict(id="Rank", mechanism_pass=True, increment_pass=True)])
    data["benchmark_levels"].loc[: card["split"]["dev"][1]].rename("H00852").to_csv(
        tmp_path / "dev_levels.csv", index_label="date"
    )
    ledger.to_parquet(tmp_path / "trial_returns.parquet")
    dev = develop(tmp_path)
    assert dev["ready_ids"] == ["Rank"]
    assert dev["protection"]["Rank"]["passed"]
    assert dev["pairing"]["rows"][0]["net_excess"] < 0


def test_rank_buffer_survives_rebalance():
    days = pd.bdate_range("2003-01-01", periods=8).strftime("%Y-%m-%d")
    px = pd.DataFrame(10., index=days, columns=["000001", "000002"])
    scores = px.copy()
    scores.iloc[0, 0] = 11
    scores.iloc[1:, 1] = 11
    panel = dict(open=px, close=px, adj_close=px, eligible=px > 0, traded=px > 0, total_turnover=px * 1e9,
                 is_st=px < 0, limit_up=px * 1.1, limit_down=px * .9)
    out = run_variants(panel, pd.Series(100., index=days), scores,
                       [Variant("plain", 1), Variant("buffer", 1, exit_rank=2)],
                       config=AccountConfig.pure_alpha(execution_clock="open"), first_trade_date=days[1])
    assert len(out["plain"]["post_exit_10d"]) == 1
    assert out["plain"]["post_exit_10d"][0]["post_exit_10d"] is None
    assert not out["buffer"]["post_exit_10d"]
