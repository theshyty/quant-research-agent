"""v9 防过拟合与组合对称交叉验证（PBO / CSCV / DSR / 极值剔除 / 延迟与参数高原）。

理论基础：
- Bailey, Borwein, López de Prado & Zhu (2017), *The Probability of Backtest Overfitting*
  (Journal of Computational Finance, Vol. 20, No. 4)
- Bailey & López de Prado (2014), *The Deflated Sharpe Ratio: Correcting for Selection Bias,
  Backtest Overfitting and Non-Normality*

用法示例：
    python -m engine.overfit.diagnostics --trials trial_returns.parquet --blocks 12 --output pbo_audit.json
"""

from __future__ import annotations

import argparse
from itertools import combinations
import json
from math import comb, e as EULER_E, erf, isfinite, log, sqrt
from pathlib import Path

import numpy as np
import pandas as pd

EULER_MASCHERONI = 0.5772156649015329
PBO_SCHEMA = "v9_pbo_cscv_audit_v1"
PBO_GREEN_MAX = 0.25
PBO_YELLOW_MAX = 0.45
PBO_RED_MIN = 0.50


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + erf(x / sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Acklam 精度 1e-9 标准正态分位数，零 scipy 强依赖。"""
    if not 0.0 < p < 1.0:
        raise ValueError(f"分位数概率须位于 (0, 1)，收到 {p}")
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
         1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
         6.680131188771972e01, -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
         -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00,
         3.754408661907416e00)
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = sqrt(-2.0 * log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q) + 1.0
        )
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
            (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r) + 1.0
        )
    q = sqrt(-2.0 * log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q) + 1.0
    )


def pbo_tier(pbo: float) -> str:
    if pbo < PBO_GREEN_MAX:
        return "🟢 绿灯(PBO<0.25，过拟合风险低)"
    if pbo < PBO_RED_MIN:
        return "🟡 黄灯(0.25≤PBO<0.50，存在一定选择偏差)"
    return "🔴 红灯(PBO≥0.50，高过拟合警戒)"


def _midranks_1d(values: np.ndarray) -> np.ndarray:
    """升序 1-based 平均秩（与 scipy.stats.rankdata(method='average') 等价）。"""
    order = np.argsort(values, kind="mergesort")
    sorted_v = values[order]
    n = len(values)
    ranks = np.empty(n, dtype=float)
    i = 0
    while i < n:
        j = i + 1
        while j < n and sorted_v[j] == sorted_v[i]:
            j += 1
        avg_rank = 0.5 * (i + 1 + j)
        ranks[order[i:j]] = avg_rank
        i = j
    return ranks


def _stochastic_dominance(selected_oos: np.ndarray, unconditional_oos: np.ndarray, grid_size: int = 200) -> dict:
    """评估 IS 选出策略的 OOS 分布是否一阶/二阶随机占优于全体试验无条件 OOS 分布。"""
    sel = np.sort(selected_oos[np.isfinite(selected_oos)])
    unc = np.sort(unconditional_oos[np.isfinite(unconditional_oos)])
    if len(sel) == 0 or len(unc) == 0:
        return {
            "fsd_min_margin": None,
            "ssd_min_margin": None,
            "mean_advantage": None,
            "fsd_holds": False,
            "ssd_holds": False,
        }
    lo = float(min(sel[0], unc[0]))
    hi = float(max(sel[-1], unc[-1]))
    if hi <= lo:
        return {
            "fsd_min_margin": 0.0,
            "ssd_min_margin": 0.0,
            "mean_advantage": 0.0,
            "fsd_holds": False,
            "ssd_holds": False,
        }
    grid = np.linspace(lo, hi, grid_size)
    f_sel = np.searchsorted(sel, grid, side="right") / float(len(sel))
    f_unc = np.searchsorted(unc, grid, side="right") / float(len(unc))
    # 若 selected 占优 unconditional，则对所有 x 有 F_selected(x) <= F_unconditional(x)
    diff = f_unc - f_sel
    dx = (hi - lo) / (grid_size - 1)
    cum_diff = np.cumsum(diff) * dx
    mean_adv = float(np.mean(sel) - np.mean(unc))
    fsd_min = float(np.min(diff))
    ssd_min = float(np.min(cum_diff))
    return {
        "fsd_min_margin": round(fsd_min, 6),
        "ssd_min_margin": round(ssd_min, 6),
        "mean_advantage": round(mean_adv, 6),
        "fsd_holds": bool(fsd_min >= -1e-6 and mean_adv > 0.0),
        "ssd_holds": bool(ssd_min >= -1e-6 and mean_adv > 0.0),
    }


def compute_pbo_cscv(
    trial_returns: pd.DataFrame,
    *,
    n_blocks: int = 12,
    metric: str = "sharpe",
    benchmark_returns: pd.Series | None = None,
    annualization: float = 252.0,
) -> dict:
    """运行 Bailey, Borwein, López de Prado & Zhu (2017) 组合对称交叉验证（CSCV）。

    参数：
        trial_returns: T × N 日收益矩阵 M（行=交易日，列=同批次全部 N 个候选变体，严禁隐藏败者）。
        n_blocks: 偶数连续分块数 S（默认 12 → 924 组；可选 8/10/12/16）。
        metric: 绩效口径，支持 'sharpe'、'excess_sharpe'、'sortino'、'calmar'。
        benchmark_returns: 当 metric='excess_sharpe' 时必传的同频基准日收益。
    """
    if not isinstance(trial_returns, pd.DataFrame) or trial_returns.empty:
        raise ValueError("trial_returns 必须为非空 DataFrame")
    if n_blocks < 4 or n_blocks % 2 != 0:
        raise ValueError(f"分块数 n_blocks 必须为 ≥4 的偶数，收到 {n_blocks}")
    if metric not in ("sharpe", "excess_sharpe", "sortino", "calmar"):
        raise ValueError(f"不支持的 CSCV 绩效口径: {metric}")

    df = trial_returns.astype(float).dropna(how="any")
    if metric == "excess_sharpe":
        if benchmark_returns is None:
            raise ValueError("metric='excess_sharpe' 必须提供 benchmark_returns")
        bm = benchmark_returns.astype(float).reindex(df.index)
        valid = bm.notna()
        df = df.loc[valid].sub(bm.loc[valid], axis=0)

    n_rows, n_trials = df.shape
    if n_trials < 2:
        raise ValueError(f"CSCV 至少需要 2 个试验变体列，收到 {n_trials}")
    if n_rows < n_blocks * 5:
        raise ValueError(f"有效样本行数 {n_rows} 过短，至少需要 {n_blocks * 5} 行以支撑 {n_blocks} 块切分")

    # 截齐为 n_blocks 的整数倍（保留最新完整段，避免尾部截断）
    block_len = n_rows // n_blocks
    trimmed = n_rows - block_len * n_blocks
    mat = df.iloc[trimmed:].to_numpy(dtype=np.float64)
    if not np.isfinite(mat).all():
        raise ValueError("trial_returns 存在 NaN 或 Inf")

    half_blocks = n_blocks // 2
    half_len = half_blocks * block_len
    n_splits = comb(n_blocks, half_blocks)
    ann_sqrt = sqrt(annualization)
    blocks = mat.reshape(n_blocks, block_len, n_trials)

    # 预计算分块充分统计量（sharpe / excess_sharpe / sortino 均可 O(1) 精确合成，极速无损）
    if metric in ("sharpe", "excess_sharpe"):
        blk_sum = blocks.sum(axis=1)               # (S, N)
        blk_sq = np.square(blocks).sum(axis=1)     # (S, N)
        tot_sum = blk_sum.sum(axis=0)
        tot_sq = blk_sq.sum(axis=0)
    elif metric == "sortino":
        blk_sum = blocks.sum(axis=1)
        blk_down_sq = np.square(np.minimum(blocks, 0.0)).sum(axis=1)
        tot_sum = blk_sum.sum(axis=0)
        tot_down_sq = blk_down_sq.sum(axis=0)

    def _sharpe_from_sums(s_vec: np.ndarray, sq_vec: np.ndarray) -> np.ndarray:
        mean = s_vec / half_len
        var = np.maximum(sq_vec - half_len * np.square(mean), 0.0) / max(half_len - 1, 1)
        std = np.sqrt(var)
        out = np.zeros_like(mean)
        nz = std > 1e-12
        out[nz] = ann_sqrt * mean[nz] / std[nz]
        return out

    def _sortino_from_sums(s_vec: np.ndarray, dsq_vec: np.ndarray) -> np.ndarray:
        mean = s_vec / half_len
        down_std = np.sqrt(np.maximum(dsq_vec, 0.0) / half_len)
        out = np.zeros_like(mean)
        nz = down_std > 1e-12
        out[nz] = ann_sqrt * mean[nz] / down_std[nz]
        return out

    def _calmar_from_blocks(indices: tuple[int, ...]) -> np.ndarray:
        sub = blocks[list(indices)].reshape(half_len, n_trials)
        nav = np.cumprod(1.0 + sub, axis=0)
        years = max(half_len / annualization, 1e-6)
        cagr = np.power(np.maximum(nav[-1], 1e-12), 1.0 / years) - 1.0
        peaks = np.maximum.accumulate(nav, axis=0)
        max_dd = np.min(nav / np.maximum(peaks, 1e-12) - 1.0, axis=0)
        denom = np.abs(max_dd)
        out = np.zeros(n_trials, dtype=float)
        nz = denom > 1e-12
        out[nz] = cagr[nz] / denom[nz]
        return out

    is_best_scores = np.empty(n_splits, dtype=float)
    oos_selected_scores = np.empty(n_splits, dtype=float)
    oos_relative_ranks = np.empty(n_splits, dtype=float)
    logits = np.empty(n_splits, dtype=float)
    selected_counts = np.zeros(n_trials, dtype=int)
    oos_all_matrix = np.empty((n_splits, n_trials), dtype=float)

    all_idx = set(range(n_blocks))
    for split_i, is_idx in enumerate(combinations(range(n_blocks), half_blocks)):
        is_list = list(is_idx)
        if metric in ("sharpe", "excess_sharpe"):
            is_s = blk_sum[is_list].sum(axis=0)
            is_sq = blk_sq[is_list].sum(axis=0)
            r_is = _sharpe_from_sums(is_s, is_sq)
            r_oos = _sharpe_from_sums(tot_sum - is_s, tot_sq - is_sq)
        elif metric == "sortino":
            is_s = blk_sum[is_list].sum(axis=0)
            is_dsq = blk_down_sq[is_list].sum(axis=0)
            r_is = _sortino_from_sums(is_s, is_dsq)
            r_oos = _sortino_from_sums(tot_sum - is_s, tot_down_sq - is_dsq)
        else:
            oos_idx = tuple(sorted(all_idx - set(is_idx)))
            r_is = _calmar_from_blocks(is_idx)
            r_oos = _calmar_from_blocks(oos_idx)

        n_star = int(np.argmax(r_is))
        selected_counts[n_star] += 1
        is_best_scores[split_i] = float(r_is[n_star])
        oos_selected_scores[split_i] = float(r_oos[n_star])
        oos_all_matrix[split_i] = r_oos

        ranks = _midranks_1d(r_oos)
        omega = float(ranks[n_star] / (n_trials + 1.0))
        oos_relative_ranks[split_i] = omega
        logits[split_i] = log(omega / (1.0 - omega))

    pbo = float(np.mean(logits <= 0.0))
    prob_oos_loss = float(np.mean(oos_selected_scores <= 0.0))

    # 业绩衰减回归：R_OOS = a + b * R_IS
    x_mean = float(np.mean(is_best_scores))
    y_mean = float(np.mean(oos_selected_scores))
    x_var = float(np.sum(np.square(is_best_scores - x_mean)))
    if x_var > 1e-12:
        slope = float(np.sum((is_best_scores - x_mean) * (oos_selected_scores - y_mean)) / x_var)
        intercept = y_mean - slope * x_mean
        y_hat = intercept + slope * is_best_scores
        ss_res = float(np.sum(np.square(oos_selected_scores - y_hat)))
        ss_tot = float(np.sum(np.square(oos_selected_scores - y_mean)))
        r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
    else:
        slope, intercept, r2 = 0.0, y_mean, 0.0

    pos_is = is_best_scores > 1e-9
    med_retention = float(np.median(oos_selected_scores[pos_is] / is_best_scores[pos_is])) if np.any(pos_is) else None

    dom = _stochastic_dominance(oos_selected_scores, oos_all_matrix.ravel())
    col_names = list(df.columns)
    selection_freq = {
        str(col_names[i]): round(int(selected_counts[i]) / float(n_splits), 4)
        for i in np.argsort(-selected_counts)
        if selected_counts[i] > 0
    }

    return {
        "schema": PBO_SCHEMA,
        "metric": metric,
        "n_blocks": n_blocks,
        "block_len_days": block_len,
        "used_days": int(block_len * n_blocks),
        "trimmed_leading_days": int(trimmed),
        "date_range": [str(df.index[trimmed]), str(df.index[-1])],
        "n_trials": int(n_trials),
        "n_splits": int(n_splits),
        "pbo": round(pbo, 6),
        "pbo_tier": pbo_tier(pbo),
        "prob_oos_loss": round(prob_oos_loss, 6),
        "logit_summary": {
            "mean": round(float(np.mean(logits)), 6),
            "median": round(float(np.median(logits)), 6),
            "p10": round(float(np.quantile(logits, 0.10)), 6),
            "p25": round(float(np.quantile(logits, 0.25)), 6),
            "p75": round(float(np.quantile(logits, 0.75)), 6),
            "p90": round(float(np.quantile(logits, 0.90)), 6),
        },
        "performance_degradation": {
            "mean_is": round(x_mean, 6),
            "mean_oos": round(y_mean, 6),
            "median_oos_to_is_ratio": round(med_retention, 6) if med_retention is not None else None,
            "slope": round(slope, 6),
            "intercept": round(intercept, 6),
            "r_squared": round(r2, 6),
        },
        "stochastic_dominance": dom,
        "is_winner_selection_freq": selection_freq,
    }


def compute_deflated_sharpe_ratio(
    returns: pd.Series | np.ndarray,
    n_trials: int,
    *,
    annualization: float = 252.0,
    sr_trials_std_daily: float | None = None,
) -> dict:
    """计算 Bailey & López de Prado (2014) 折减夏普比率（DSR，多重检验与非正态修正）。"""
    r = np.asarray(returns, dtype=np.float64)
    r = r[np.isfinite(r)]
    t_obs = len(r)
    if t_obs < 10:
        raise ValueError(f"DSR 至少需要 10 个有效收益样本，收到 {t_obs}")
    if n_trials < 1:
        raise ValueError(f"试验数 n_trials 必须 ≥1，收到 {n_trials}")

    mean = float(np.mean(r))
    std = float(np.std(r, ddof=1))
    if std <= 1e-12:
        return {
            "n_obs": t_obs,
            "n_trials": int(n_trials),
            "sharpe_ann": 0.0,
            "expected_max_sr_ann": 0.0,
            "skewness": 0.0,
            "kurtosis": 3.0,
            "dsr": 0.5,
            "passed_95": False,
        }

    sr_daily = mean / std
    sr_ann = sr_daily * sqrt(annualization)
    z = (r - mean) / std
    skew = float(np.mean(np.power(z, 3)))
    kurt = float(np.mean(np.power(z, 4)))  # Pearson kurtosis (正态=3.0)

    if n_trials == 1:
        sr0_daily = 0.0
    else:
        sigma_sr = float(sr_trials_std_daily) if sr_trials_std_daily is not None else (1.0 / sqrt(t_obs - 1.0))
        term1 = (1.0 - EULER_MASCHERONI) * _norm_ppf(1.0 - 1.0 / n_trials)
        term2 = EULER_MASCHERONI * _norm_ppf(1.0 - 1.0 / (n_trials * EULER_E))
        sr0_daily = sigma_sr * (term1 + term2)

    denom_sq = 1.0 - skew * sr_daily + ((kurt - 1.0) / 4.0) * (sr_daily ** 2)
    denom = sqrt(max(denom_sq, 1e-12))
    z_stat = (sr_daily - sr0_daily) * sqrt(t_obs - 1.0) / denom
    dsr = _norm_cdf(z_stat)

    return {
        "n_obs": t_obs,
        "n_trials": int(n_trials),
        "sharpe_ann": round(sr_ann, 6),
        "expected_max_sr_ann": round(sr0_daily * sqrt(annualization), 6),
        "skewness": round(skew, 6),
        "kurtosis": round(kurt, 6),
        "z_stat": round(z_stat, 6),
        "dsr": round(dsr, 6),
        "passed_95": bool(dsr >= 0.95),
    }


def leave_best_months_out(
    nav: pd.Series,
    benchmark: pd.Series | None = None,
    *,
    drop_k: int = 2,
    annualization: float = 252.0,
) -> dict:
    """剔除表现最好的 K 个自然月后重算年化、超额与夏普，排查‘靠一两次暴涨吃四年’的伪稳健。"""
    s = nav.astype(float).dropna()
    if len(s) < 30:
        raise ValueError("净值序列过短，无法执行极值月剔除检验")
    rets = s.pct_change().dropna()
    months = pd.Index([str(d)[:7] for d in rets.index])
    month_comp = (1.0 + rets).groupby(months).prod() - 1.0
    k = min(max(int(drop_k), 1), max(len(month_comp) - 1, 1))
    top_months = month_comp.sort_values(ascending=False).iloc[:k]
    keep_mask = ~months.isin(top_months.index)
    kept = rets.loc[keep_mask]

    def _calc(r_ser: pd.Series) -> tuple[float, float]:
        if len(r_ser) < 2:
            return 0.0, 0.0
        yrs = max(len(r_ser) / annualization, 1e-6)
        cagr = float(np.prod(1.0 + r_ser.to_numpy()) ** (1.0 / yrs) - 1.0)
        sd = float(r_ser.std(ddof=1))
        sr = float(sqrt(annualization) * r_ser.mean() / sd) if sd > 1e-12 else 0.0
        return cagr, sr

    full_cagr, full_sr = _calc(rets)
    kept_cagr, kept_sr = _calc(kept)

    excess_full = None
    excess_kept = None
    if benchmark is not None:
        bm = benchmark.astype(float).reindex(s.index).pct_change().dropna().reindex(rets.index)
        if bm.notna().all():
            bm_full_cagr, _ = _calc(bm)
            bm_kept_cagr, _ = _calc(bm.loc[keep_mask])
            excess_full = round(full_cagr - bm_full_cagr, 6)
            excess_kept = round(kept_cagr - bm_kept_cagr, 6)

    return {
        "dropped_k": k,
        "dropped_months": [{"month": str(m), "return_pct": round(float(v) * 100.0, 4)} for m, v in top_months.items()],
        "full_cagr": round(full_cagr, 6),
        "kept_cagr": round(kept_cagr, 6),
        "full_sharpe": round(full_sr, 6),
        "kept_sharpe": round(kept_sr, 6),
        "full_excess_cagr": excess_full,
        "kept_excess_cagr": excess_kept,
        "remaining_days": int(len(kept)),
        "kept_positive_excess": (excess_kept > 0.0) if excess_kept is not None else (kept_cagr > 0.0),
    }


def execution_lag_sensitivity(
    returns_t1: pd.Series,
    returns_t2: pd.Series,
    *,
    annualization: float = 252.0,
) -> dict:
    """评估信号延迟 1 个交易日执行（T+1 → T+2）时的夏普与年化保留率，筛查短期微结构过拟合。"""
    df = pd.concat({"t1": returns_t1.astype(float), "t2": returns_t2.astype(float)}, axis=1).dropna()
    if len(df) < 10:
        raise ValueError("执行延迟对照有效共同交易日不足 10 天")

    def _stats(r: pd.Series) -> tuple[float, float]:
        yrs = max(len(r) / annualization, 1e-6)
        cagr = float(np.prod(1.0 + r.to_numpy()) ** (1.0 / yrs) - 1.0)
        sd = float(r.std(ddof=1))
        sr = float(sqrt(annualization) * r.mean() / sd) if sd > 1e-12 else 0.0
        return cagr, sr

    c1, s1 = _stats(df["t1"])
    c2, s2 = _stats(df["t2"])
    sr_ret = (s2 / s1) if s1 > 1e-9 else None
    cagr_ret = (c2 / c1) if c1 > 1e-9 else None
    return {
        "common_days": int(len(df)),
        "t1_cagr": round(c1, 6),
        "t2_cagr": round(c2, 6),
        "t1_sharpe": round(s1, 6),
        "t2_sharpe": round(s2, 6),
        "sharpe_retention": round(sr_ret, 6) if sr_ret is not None else None,
        "cagr_retention": round(cagr_ret, 6) if cagr_ret is not None else None,
        "fragile_signal_warning": bool(sr_ret is not None and sr_ret < 0.50),
    }


def parameter_plateau_check(
    variant_sharpes: dict[str, float],
    selected_name: str,
    *,
    min_positive_ratio: float = 0.70,
    min_median_retention: float = 0.75,
) -> dict:
    """检验核心参数 ±20% 邻域是否呈平坦‘高原’而非‘孤峰’。"""
    if selected_name not in variant_sharpes:
        raise KeyError(f"selected_name={selected_name} 不在 variant_sharpes 中")
    clean = {k: float(v) for k, v in variant_sharpes.items() if isfinite(float(v))}
    if len(clean) < 2:
        raise ValueError("参数高原检验至少需要 2 个邻域变体")
    sel = clean[selected_name]
    neighbors = [v for k, v in clean.items() if k != selected_name]
    med_neighbor = float(np.median(neighbors))
    pos_ratio = float(np.mean([v > 0.0 for v in neighbors]))
    retention = (med_neighbor / sel) if sel > 1e-9 else None
    passed = bool(pos_ratio >= min_positive_ratio and (retention is not None and retention >= min_median_retention))
    return {
        "selected_name": selected_name,
        "selected_sharpe": round(sel, 6),
        "neighbor_count": len(neighbors),
        "neighbor_median_sharpe": round(med_neighbor, 6),
        "neighbor_min_sharpe": round(float(np.min(neighbors)), 6),
        "neighbor_positive_ratio": round(pos_ratio, 6),
        "median_to_selected_ratio": round(retention, 6) if retention is not None else None,
        "plateau_passed": passed,
    }


def save_trial_returns(trial_returns: pd.DataFrame, path: Path) -> Path:
    """将本批次全部 N 个候选变体的逐日收益矩阵 M 持久化为 Parquet（强制试验账本）。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = trial_returns.copy()
    df.index = df.index.astype(str)
    df.index.name = "date"
    df.to_parquet(out)
    return out


def load_trial_returns(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    if "date" in df.columns:
        df = df.set_index("date")
    df.index = df.index.astype(str)
    return df


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="v9 PBO / CSCV / DSR 防过拟合体检")
    parser.add_argument("--trials", required=True, type=Path, help="T×N 试验日收益矩阵 Parquet 路径")
    parser.add_argument("--blocks", type=int, default=12, help="CSCV 对称分块数 S（偶数，默认 12）")
    parser.add_argument("--metric", default="sharpe", choices=("sharpe", "excess_sharpe", "sortino", "calmar"))
    parser.add_argument("--selected", default=None, help="选出赢家列名（用于同步计算 DSR）")
    parser.add_argument("--output", type=Path, default=None, help="输出 JSON 路径")
    args = parser.parse_args(argv)

    trials = load_trial_returns(args.trials)
    cscv = compute_pbo_cscv(trials, n_blocks=args.blocks, metric=args.metric)
    selected = args.selected or max(cscv["is_winner_selection_freq"], key=cscv["is_winner_selection_freq"].get)
    daily_srs = trials.mean() / trials.std(ddof=1).replace(0.0, np.nan)
    sr_std = float(daily_srs.dropna().std(ddof=1)) if len(daily_srs.dropna()) >= 2 else None
    dsr = compute_deflated_sharpe_ratio(trials[selected], n_trials=trials.shape[1], sr_trials_std_daily=sr_std)

    payload = {"pbo_cscv": cscv, "selected_trial": selected, "dsr": dsr}
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
