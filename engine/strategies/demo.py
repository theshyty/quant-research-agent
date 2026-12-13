"""合成批次示例。仅用于核对流程与输入格式，不能作为真实策略证据。"""

import numpy as np
import pandas as pd

from ..account.simulator import AccountConfig, run_daily_backtest
from .registration.records import file_sha256
from .registration.freeze import register, write_new
from .selection.independence import DIMENSIONS
from .workflow import develop, review, screen, seal


def _simulate(dates, dev_start, rule):
    """模拟一只虚构股票。按前缀从相同种子生成，开发阶段不生成后段数据。"""
    market = np.random.default_rng(7).normal(.0001, .001, len(dates))
    symbol = rule["symbol"]
    change = market + np.random.default_rng(8).normal(.0009, .002, len(dates))
    close = pd.DataFrame({symbol: 10 * (1 + change).cumprod()}, index=dates)
    opening = close.shift().fillna(10.)
    panel = dict(open=opening, close=close, avg_price=(opening + close) / 2,
                 high=close * 1.02, low=close * .98, total_turnover=close * 0 + 4e8,
                 eligible=close > 0, traded=close > 0, is_st=close < 0,
                 limit_up=close < 0, limit_down=close < 0)
    levels = pd.Series(100 * (1 + market).cumprod(), name="H00852", index=dates)
    settings = AccountConfig.pure_alpha()
    result = run_daily_backtest(panel, levels, lambda _: {symbol: rule["weight"]}, settings,
                                first_trade_date=dev_start)
    nav = result["nav_df"]
    lower = nav["nav"] - nav["unquoted_value"]
    net = lower / lower.shift(fill_value=settings.initial_cash) - 1
    return levels, net, result


def run_demo(batch):
    batch.mkdir(parents=True, exist_ok=False)
    dates = pd.bdate_range("2024-01-02", periods=210).strftime("%Y-%m-%d")
    split = {k: [dates[a], dates[b]] for k, a, b in (
        ("train", 0, 14), ("dev", 20, 109), ("embargo", 110, 114), ("test", 115, 209))}
    initial = {
        "synthetic_demo": True, "admission_version": "v9.3", "benchmark": "H00852",
        "hypothesis": "检查合成账户的复算链",
        "mechanism": "模拟固定权重", "primary_metric": "annual_excess", "reference": None,
        "predictions": ["开发费后超额为正", "发生有效成交", "持有数量不超过 1 只"],
        "non_return_prediction": 1, "kill_criteria": "证据不完整时停止",
        "premortem": ["日历不齐查首尾", "现金不足查订单", "同源查超额相关"],
        "expected_effect": "仅供演练", "arms": {"Demo": "candidate", "Cash": "baseline"},
        "blocks": 12, "fallback_candidate": None, "horizon_days": 5, "seed": 7, "split": split,
        "history_policy": "unavailable", "history_reason": "虚构证券无历史行情",
        "forward_checks": [], "prior_tests": [], "N_test_prior": 0, "test_use": 1,
    }
    plan = {
        "participants": {"decision_maker": "Demo decision", "executor": "Demo execution",
                         "reviewer": "Demo review", "decision_id": "synthetic-001"},
        "queue": "new", "priority": ["Demo"], "budget": 1, "active": ["Peer"], "min_days": 60,
        "policy": {"seed": 7, "pass_min": 0.5, "near_min": 0.1, "near_budget": 1, "far_budget": 1},
        "taxonomy": {name: dict(zip(DIMENSIONS, labels)) for name, labels in (
            ("Demo", ["虚构池甲", "固定持有", "日调仓", "等权"]),
            ("Peer", ["虚构池乙", "随机对照", "周调仓", "等权"]))},
        "artifacts": {"code": ["implementation.json"], "inputs": ["dev_levels.csv"],
                      "parameters": ["rule.json"], "signals": ["signals.csv"]},
    }
    write_new(batch / "initial_card.json", initial)
    write_new(batch / "plan.json", plan)
    registered = register(batch)
    paper = [{"id": "Demo", "paper_ir": .25}, {"id": "Cash", "role": "baseline"},
             {"id": "Unsimulated", "paper_ir": -.8}]
    write_new(batch / "paper.json", paper)
    write_new(batch / "screen.json", screen(batch))

    rule = {"symbol": "600001", "weight": .8}
    write_new(batch / "rule.json", rule)
    write_new(batch / "implementation.json", {"demo_sha256": file_sha256(__file__),
                                              "account_sha256": file_sha256(run_daily_backtest.__code__.co_filename)})
    dev_start, dev_end = split["dev"]
    prefix, net, result = _simulate(dates[:110], dev_start, rule)
    prefix.to_csv(batch / "dev_levels.csv", index_label="date")
    pd.DataFrame({"weight": rule["weight"]}, index=dates[19:109]).to_csv(batch / "signals.csv", index_label="date")
    trials = pd.DataFrame({"Demo": net, "Cash": 0.})
    trials.attrs.update(synthetic_only=True, roles=initial["arms"])
    trials.to_parquet(batch / "trial_returns.parquet")
    # 这两个文件只供独立的 strategy_eval 命令复核同一段开发统计。
    write_new(batch / "roles.json", initial["arms"])
    daily = prefix.pct_change(fill_method=None).loc[dev_start:dev_end]
    daily.rename("benchmark_return").to_csv(batch / "benchmark.csv", index_label="date")
    peer = daily + np.random.default_rng(9).normal(0, .001, len(net))
    pd.DataFrame({"Peer": peer}).to_parquet(batch / "active_returns.parquet")
    write_new(batch / "accounts.json", [{"id": "Demo", "mechanism_pass": bool(len(result["orders_df"])),
                                         "increment_pass": bool(net.mean() > 0)}])
    dev = develop(batch)
    write_new(batch / "dev.json", dev)
    card = dict(initial, nominee="Demo", test_candidates=["Demo"], design_cutoff=dev_end)
    write_new(batch / "research_card.json", card)
    frozen = seal(batch)

    levels, whole, account = _simulate(dates, dev_start, rule)
    pd.testing.assert_series_equal(whole.loc[:dev_end], net, check_exact=True)
    levels.to_csv(batch / "review_levels.csv", index_label="date")
    account["nav_df"].to_csv(batch / "daily.csv")
    account["orders_df"].to_csv(batch / "orders.csv", index=False)
    account["unfilled_df"].to_csv(batch / "unfilled.csv", index=False)
    market = levels.pct_change()
    oos = pd.DataFrame({"window": "test", "net_return": whole, "benchmark_return": market,
                        "excess": whole - market, "unquoted_ratio": 0.}).loc[split["test"][0]:]
    oos.to_parquet(batch / "oos_excess.parquet")
    # 单只股票剔除后没有组合。这里只给出明确阻断的占位输入，绝不宣称已做正式极值校准。
    extreme = {"synthetic_placeholder": True, "F1": True, "core": {
        k: {"grade": "red", "adjusted_annual_excess": 0.}
        for k in ("stock_best_1pct", "day_best_1pct")}}
    checks = [bool(net.mean() > daily.mean()),
              bool(len(account["orders_df"])), bool(account["max_positions"] <= 1)]
    write_new(batch / "checks.json", {"prediction_checks": checks, "extreme_full": extreme})
    report = review(batch, frozen["seal_sha256"])
    write_new(batch / "review.json", report)
    return {"synthetic_demo": True, "batch": str(batch.resolve()), "ready_ids": dev["ready_ids"],
            "registration_sha256": registered["registration_sha256"], **frozen,
            "admission_review": report["admission_review"], "user_review": report["user_review"],
            "registry_written": False}
