from __future__ import annotations
from itertools import combinations
import json
from math import isclose, sqrt
import numpy as np
import pandas as pd
from engine.account import simulator as account_sim
from engine.overfit import diagnostics as pbo_cscv


def test_cscv_matches_bruteforce_sharpe_exactly():
    rng = np.random.default_rng(123)
    dates = pd.bdate_range("2022-01-04", periods=160).strftime("%Y-%m-%d")
    mat = rng.normal(0.0005, 0.012, size=(160, 6))
    mat[:, 0] += 0.0025  # 1 个真强信号列
    df = pd.DataFrame(mat, index=dates, columns=[f"T{i}" for i in range(6)])

    res = pbo_cscv.compute_pbo_cscv(df, n_blocks=8, metric="sharpe")

    # 独立暴力逐组合复算，验证分块充分统计量零误差
    blocks = np.split(mat, 8, axis=0)
    brute_is, brute_oos, brute_pbo = [], [], []
    for is_idx in combinations(range(8), 4):
        oos_idx = tuple(i for i in range(8) if i not in is_idx)
        is_arr = np.concatenate([blocks[i] for i in is_idx], axis=0)
        oos_arr = np.concatenate([blocks[i] for i in oos_idx], axis=0)
        sr_is = sqrt(252.0) * is_arr.mean(axis=0) / is_arr.std(axis=0, ddof=1)
        sr_oos = sqrt(252.0) * oos_arr.mean(axis=0) / oos_arr.std(axis=0, ddof=1)
        n_star = int(np.argmax(sr_is))
        brute_is.append(float(sr_is[n_star]))
        brute_oos.append(float(sr_oos[n_star]))
        ranks = pbo_cscv._midranks_1d(sr_oos)
        omega = ranks[n_star] / 7.0
        brute_pbo.append(omega <= 0.5)

    assert isclose(res["pbo"], float(np.mean(brute_pbo)), abs_tol=1e-6)
    assert isclose(res["performance_degradation"]["mean_is"], float(np.mean(brute_is)), abs_tol=1e-5)
    assert isclose(res["performance_degradation"]["mean_oos"], float(np.mean(brute_oos)), abs_tol=1e-5)
    assert res["n_splits"] == 70


def test_cscv_distinguishes_true_alpha_from_pure_noise():
    rng = np.random.default_rng(2026)
    dates = pd.bdate_range("2021-01-04", periods=480).strftime("%Y-%m-%d")

    # 1) 纯噪声：20 个零漂移独立噪声试验 → PBO 应较高（接近 0.5 附近）
    noise = pd.DataFrame(rng.normal(0.0, 0.015, size=(480, 20)), index=dates, columns=[f"N{i}" for i in range(20)])
    noise_res = pbo_cscv.compute_pbo_cscv(noise, n_blocks=12, metric="sharpe")
    assert noise_res["pbo"] >= 0.35

    # 2) 真 Alpha：1 个明显正夏普真实策略 + 19 个噪声变体 → PBO 接近 0，且满足 FSD/SSD 随机占优
    alpha = noise.copy()
    alpha["N0"] = rng.normal(0.0022, 0.010, size=480)
    alpha_res = pbo_cscv.compute_pbo_cscv(alpha, n_blocks=12, metric="sharpe")
    assert alpha_res["pbo"] < 0.05
    assert alpha_res["prob_oos_loss"] < 0.05
    assert alpha_res["stochastic_dominance"]["fsd_holds"] is True
    assert alpha_res["stochastic_dominance"]["ssd_holds"] is True
    assert "绿灯" in alpha_res["pbo_tier"]


def test_cscv_all_metrics_and_cli_roundtrip(tmp_path):
    rng = np.random.default_rng(99)
    dates = pd.bdate_range("2022-01-04", periods=240).strftime("%Y-%m-%d")
    bm = pd.Series(rng.normal(0.0002, 0.01, size=240), index=dates)
    trials = pd.DataFrame({
        "A": bm.to_numpy() + rng.normal(0.0018, 0.006, size=240),
        "B": bm.to_numpy() + rng.normal(0.0001, 0.008, size=240),
        "C": bm.to_numpy() + rng.normal(-0.0004, 0.008, size=240),
    }, index=dates)

    for m in ("sharpe", "sortino", "calmar"):
        out = pbo_cscv.compute_pbo_cscv(trials, n_blocks=8, metric=m)
        assert 0.0 <= out["pbo"] <= 1.0
    ex = pbo_cscv.compute_pbo_cscv(trials, n_blocks=8, metric="excess_sharpe", benchmark_returns=bm)
    assert ex["pbo"] < 0.10

    p_trials = pbo_cscv.save_trial_returns(trials, tmp_path / "trial_returns.parquet")
    p_out = tmp_path / "pbo_audit.json"
    assert pbo_cscv.main(["--trials", str(p_trials), "--blocks", "8", "--output", str(p_out)]) == 0
    saved = json.loads(p_out.read_text(encoding="utf-8"))
    assert saved["selected_trial"] == "A"
    assert saved["pbo_cscv"]["n_trials"] == 3
    assert 0.0 <= saved["dsr"]["dsr"] <= 1.0


def test_dsr_leave_months_lag_and_plateau():
    rng = np.random.default_rng(7)
    r = pd.Series(rng.normal(0.001, 0.01, size=500), index=pd.bdate_range("2022-01-04", periods=500).strftime("%Y-%m-%d"))
    dsr_1 = pbo_cscv.compute_deflated_sharpe_ratio(r, n_trials=1)
    dsr_50 = pbo_cscv.compute_deflated_sharpe_ratio(r, n_trials=50)
    assert dsr_50["dsr"] < dsr_1["dsr"]
    assert dsr_50["expected_max_sr_ann"] > dsr_1["expected_max_sr_ann"]

    # 极值月剔除：若 2022-05 单月暴涨，剔除后收益显著回落
    r_spike = pd.Series(0.0002, index=r.index)
    r_spike.loc[[d for d in r.index if d.startswith("2022-05")]] = 0.02
    nav = (1.0 + r_spike).cumprod()
    bm = pd.Series(1.0, index=r.index)
    lmo = pbo_cscv.leave_best_months_out(nav, bm, drop_k=2)
    assert lmo["dropped_months"][0]["month"] == "2022-05"
    assert lmo["kept_cagr"] < lmo["full_cagr"]

    # 执行延迟与参数高原（固定正均值再扣减 80% 均值，确保夏普保留率=0.20 < 0.50）
    r_pos = r - float(r.mean()) + 0.0015
    lag = pbo_cscv.execution_lag_sensitivity(r_pos, r_pos - 0.0012)
    assert lag["fragile_signal_warning"] is True
    assert isclose(lag["sharpe_retention"], 0.20, abs_tol=1e-6)
    plateau_ok = pbo_cscv.parameter_plateau_check({"base": 1.2, "p_lo": 1.05, "p_hi": 1.12, "w_lo": 1.0}, "base")
    plateau_spike = pbo_cscv.parameter_plateau_check({"base": 1.5, "p_lo": -0.2, "p_hi": 0.1, "w_lo": -0.1}, "base")
    assert plateau_ok["plateau_passed"] is True
    assert plateau_spike["plateau_passed"] is False


def test_pure_alpha_preset_relaxes_soft_caps_but_keeps_st_and_vwap_clock():
    dates = pd.bdate_range("2023-01-03", periods=25).strftime("%Y-%m-%d")
    sids = ["000001", "000002", "000003"]
    # 000001: 低价 1.5 元、低成交额 500 万（旧默认会拦截，pure_alpha 放行！）
    # 000002: ST 股（永远硬拦截！）
    close = pd.DataFrame({"000001": 1.5, "000002": 10.0, "000003": 10.0}, index=dates)
    panel = {
        "open": close.copy(),
        "high": close * 1.02,
        "low": close * 0.98,
        "close": close,
        "avg_price": close * 1.005,
        "total_turnover": pd.DataFrame({"000001": 5_000_000.0, "000002": 50_000_000.0, "000003": 50_000_000.0}, index=dates),
        "eligible": pd.DataFrame(True, index=dates, columns=sids),
        "traded": pd.DataFrame(True, index=dates, columns=sids),
        "is_st": pd.DataFrame({"000001": False, "000002": True, "000003": False}, index=dates),
        "limit_up": close * 1.10,   # 数值型涨停价矩阵（检验自动识别！）
        "limit_down": close * 0.90,
    }
    bm = pd.Series(100.0, index=dates)

    # 故意请求重仓 000001 (0.40) + 试图买 ST 000002 (0.30) + 000003 (0.20)
    def decide(_ctx):
        return {"000001": 0.40, "000002": 0.30, "000003": 0.20}

    cfg = account_sim.AccountConfig.pure_alpha(initial_cash=1_000_000.0, min_order_notional=1_000.0)
    out = account_sim.run_daily_backtest(panel, bm, decide, cfg)
    orders = out["orders_df"]
    assert out["st_buy_check"]["passed"] is True
    assert "000002" not in set(orders["sid"])  # A 级物理铁律：ST 永远 0 买单
    assert "000001" in set(orders["sid"])      # B 级软约束松绑：低价低成交额可买，且不受 5% 单票上限截断
    first_buy_001 = orders[orders["sid"] == "000001"].iloc[0]
    assert isclose(first_buy_001["price"], 1.5 * 1.005, rel_tol=1e-6)  # Clock B VWAP 撮合
