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
PBO_RED_MIN = 0.50
PBO_YELLOW_MAX = PBO_RED_MIN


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
    if not np.isfinite(unconditional_oos).all() or not np.isfinite(selected_oos).all():
        return {
            "fsd_min_margin": None,
            "ssd_min_margin": None,
            "mean_advantage": None,
            "fsd_holds": None,
            "ssd_holds": None,
        }
    sel = np.sort(selected_oos)
    unc = np.sort(unconditional_oos)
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


def align_trial_returns(
    trial_returns: pd.DataFrame,
    *,
    n_blocks: int = 12,
    metric: str = "sharpe",
    benchmark_returns: pd.Series | None = None,
) -> tuple[pd.DataFrame, int]:
    """返回 CSCV 与 DSR 共用的收益矩阵和头部截去的天数。超额模式先按日扣减基准。"""
    if not isinstance(trial_returns, pd.DataFrame) or trial_returns.empty:
        raise ValueError("trial_returns 必须为非空 DataFrame")
    if not isinstance(n_blocks, (int, np.integer)) or n_blocks < 4 or n_blocks % 2 != 0:
        raise ValueError(f"分块数 n_blocks 必须为 ≥4 的偶数，收到 {n_blocks}")
    if metric not in ("sharpe", "excess_sharpe", "sortino", "calmar"):
        raise ValueError(f"不支持的 CSCV 绩效口径: {metric}")
    if (not trial_returns.index.is_unique or trial_returns.index.hasnans
            or not trial_returns.index.is_monotonic_increasing):
        raise ValueError("候选日期必须非空、唯一且严格升序")
    if not trial_returns.columns.map(str).is_unique:
        raise ValueError("候选名称必须唯一")

    df = trial_returns.astype(float)
    if not np.isfinite(df.to_numpy()).all():
        raise ValueError("候选臂须提交完整同窗日收益，不能含 NaN 或 Inf")
    if metric == "excess_sharpe":
        if not isinstance(benchmark_returns, pd.Series):
            raise ValueError("excess_sharpe 必须提供基准日收益 benchmark_returns 或 --benchmark")
        if not benchmark_returns.index.is_unique or benchmark_returns.index.hasnans:
            raise ValueError("基准日期必须非空且唯一")
        bm = benchmark_returns.astype(float).reindex(df.index)
        valid = bm.notna()
        df = df.loc[valid].sub(bm.loc[valid], axis=0)
        if not np.isfinite(df.to_numpy()).all():
            raise ValueError("基准或超额日收益包含非有限数")
    elif benchmark_returns is not None:
        raise ValueError("仅 excess_sharpe 使用基准日收益")

    n_rows, n_trials = df.shape
    if n_trials < 2:
        raise ValueError(f"CSCV 至少需要 2 个试验变体列，收到 {n_trials}")
    if n_rows < n_blocks * 5:
        raise ValueError(f"有效样本行数 {n_rows} 过短，至少需要 {n_blocks * 5} 行以支撑 {n_blocks} 块切分")

    # 截齐为 n_blocks 的整数倍（保留最新完整段，避免尾部截断）
    trimmed = int(n_rows % n_blocks)
    return df.iloc[trimmed:], trimmed


def compute_pbo_cscv(
    trial_returns: pd.DataFrame,
    *,
    n_blocks: int = 12,
    metric: str = "sharpe",
    benchmark_returns: pd.Series | None = None,
    annualization: float = 252.0,
) -> dict:
    """对完整的候选矩阵执行 CSCV。按连续日期分成偶数块，默认 12 块，共 924 组。

    支持 sharpe、excess_sharpe、sortino 和 calmar。超额夏普要求按日期索引的
    基准日收益。样本外亏损频率按各切分赢家的样本外日收益算术均值 ≤ 0 计算。
    """
    result, _ = _cscv_and_sample(
        trial_returns, n_blocks=n_blocks, metric=metric,
        benchmark_returns=benchmark_returns, annualization=annualization,
    )
    return result


def _cscv_and_sample(trial_returns, *, n_blocks, metric, benchmark_returns, annualization=252.0):
    df, trimmed = align_trial_returns(
        trial_returns, n_blocks=n_blocks, metric=metric, benchmark_returns=benchmark_returns,
    )
    excluded = []
    if benchmark_returns is not None:
        excluded = trial_returns.index.difference(benchmark_returns.dropna().index, sort=False).astype(str).tolist()
    if not isfinite(annualization) or annualization <= 0:
        raise ValueError("annualization 必须为有限正数")
    n_blocks = int(n_blocks)
    n_trials = df.shape[1]
    block_len = len(df) // n_blocks
    mat = df.to_numpy(dtype=np.float64)

    half_blocks = n_blocks // 2
    half_len = half_blocks * block_len
    n_splits = comb(n_blocks, half_blocks)
    ann_sqrt = sqrt(annualization)
    blocks = mat.reshape(n_blocks, block_len, n_trials)

    # 预计算分块统计量，避免在每次切分时重新遍历所有候选的日收益。
    if metric in ("sharpe", "excess_sharpe"):
        blk_sum = blocks.sum(axis=1)               # (S, N)
        blk_sq = np.square(blocks).sum(axis=1)     # (S, N)
        tot_sum = blk_sum.sum(axis=0)
        tot_sq = blk_sq.sum(axis=0)
    elif metric == "sortino":
        blk_sum = blocks.sum(axis=1)
        blk_down_sq = np.square(np.minimum(blocks, 0.0)).sum(axis=1)
        tot_sum = blk_sum.sum(axis=0)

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
        # 正收益且无下行时，仅排序使用正无穷。回归和分布检验报告不可估计。
        out[~nz & (mean > 0)] = np.inf
        return out

    def _calmar_from_blocks(indices: tuple[int, ...]) -> np.ndarray:
        sub = blocks[list(indices)].reshape(half_len, n_trials)
        nav = np.cumprod(1.0 + sub, axis=0)
        years = max(half_len / annualization, 1e-6)
        cagr = np.power(np.maximum(nav[-1], 1e-12), 1.0 / years) - 1.0
        peaks = np.maximum(1.0, np.maximum.accumulate(nav, axis=0))
        max_dd = np.min(nav / np.maximum(peaks, 1e-12) - 1.0, axis=0)
        denom = np.abs(max_dd)
        out = np.zeros(n_trials, dtype=float)
        nz = denom > 1e-12
        out[nz] = cagr[nz] / denom[nz]
        out[~nz & (cagr > 0)] = np.inf
        return out

    is_best_scores = np.empty(n_splits, dtype=float)
    oos_selected_scores = np.empty(n_splits, dtype=float)
    oos_nonpositive = np.empty(n_splits, dtype=bool)
    logits = np.empty(n_splits, dtype=float)
    selected_counts = np.zeros(n_trials, dtype=int)
    oos_all_matrix = np.empty((n_splits, n_trials), dtype=float)

    for split_i, is_idx in enumerate(combinations(range(n_blocks), half_blocks)):
        is_list = list(is_idx)
        oos_list = [i for i in range(n_blocks) if i not in is_idx]
        if metric in ("sharpe", "excess_sharpe"):
            is_s = blk_sum[is_list].sum(axis=0)
            is_sq = blk_sq[is_list].sum(axis=0)
            r_is = _sharpe_from_sums(is_s, is_sq)
            r_oos = _sharpe_from_sums(tot_sum - is_s, tot_sq - is_sq)
        elif metric == "sortino":
            is_s = blk_sum[is_list].sum(axis=0)
            is_dsq = blk_down_sq[is_list].sum(axis=0)
            r_is = _sortino_from_sums(is_s, is_dsq)
            r_oos = _sortino_from_sums(tot_sum - is_s, blk_down_sq[oos_list].sum(axis=0))
        else:
            r_is = _calmar_from_blocks(is_idx)
            r_oos = _calmar_from_blocks(tuple(oos_list))

        n_star = int(np.argmax(r_is))
        selected_counts[n_star] += 1
        is_best_scores[split_i] = float(r_is[n_star])
        oos_selected_scores[split_i] = float(r_oos[n_star])
        oos_all_matrix[split_i] = r_oos
        oos_nonpositive[split_i] = blocks[oos_list, :, n_star].mean() <= 0.0

        ranks = _midranks_1d(r_oos)
        omega = float(ranks[n_star] / (n_trials + 1.0))
        logits[split_i] = log(omega / (1.0 - omega))

    pbo = float(np.mean(logits <= 0.0))
    prob_oos_loss = float(np.mean(oos_nonpositive))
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
        "excluded_benchmark_dates": excluded,
        "date_range": [str(df.index[0]), str(df.index[-1])],
        "n_trials": int(n_trials),
        "n_splits": int(n_splits),
        "pbo": round(pbo, 6),
        "pbo_tier": pbo_tier(pbo),
        "prob_oos_loss": round(prob_oos_loss, 6),
        "n_oos_nonpositive": int(oos_nonpositive.sum()),
        "oos_loss_basis": "mean_daily_excess_return" if metric == "excess_sharpe" else "mean_daily_return",
        "logit_summary": {
            "mean": round(float(np.mean(logits)), 6),
            "median": round(float(np.median(logits)), 6),
            "p10": round(float(np.quantile(logits, 0.10)), 6),
            "p25": round(float(np.quantile(logits, 0.25)), 6),
            "p75": round(float(np.quantile(logits, 0.75)), 6),
            "p90": round(float(np.quantile(logits, 0.90)), 6),
        },
        "performance_degradation": _performance_degradation(is_best_scores, oos_selected_scores),
        "stochastic_dominance": dom,
        "is_winner_selection_freq": selection_freq,
    }, df


def _performance_degradation(is_best_scores, oos_selected_scores):
    """业绩衰减回归 R_OOS = a + b * R_IS。无界的排序分数不能作为回归观测。"""
    if not np.isfinite(is_best_scores).all() or not np.isfinite(oos_selected_scores).all():
        return dict.fromkeys(("mean_is", "mean_oos", "median_oos_to_is_ratio", "slope", "intercept", "r_squared"))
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
    return {
        "mean_is": round(x_mean, 6),
        "mean_oos": round(y_mean, 6),
        "median_oos_to_is_ratio": round(med_retention, 6) if med_retention is not None else None,
        "slope": round(slope, 6),
        "intercept": round(intercept, 6),
        "r_squared": round(r2, 6),
    }


def _dev_cscv(raw: pd.DataFrame, excess: pd.DataFrame, n_blocks: int) -> dict:
    """v9.3 按选段超额 IR 确定一名赢家，在互补的留出段同时核验两种亏损。"""
    if len(raw) < 5 * n_blocks:
        raise ValueError(f"Dev 至少需要 {5 * n_blocks} 行，保证每块不少于 5 日")
    # 余数逐一分给最前面的块，两半可有不同天数，不截掉任何估值日。
    parts = np.array_split(excess.to_numpy(), n_blocks)
    lengths = np.array([len(x) for x in parts])
    sums = np.array([x.sum(axis=0) for x in parts])
    absolute = np.array([x.sum(axis=0) for x in np.array_split(raw.to_numpy(), n_blocks)])
    means = sums / lengths[:, None]
    within = np.array([np.square(x - mu).sum(axis=0) for x, mu in zip(parts, means, strict=True)])

    n_trials = len(raw.columns)
    n_splits = comb(n_blocks, n_blocks // 2)
    scores = np.empty((n_splits, n_trials))
    excess_loss = np.empty_like(scores, dtype=bool)
    absolute_loss = np.empty_like(scores, dtype=bool)
    for i, selected in enumerate(combinations(range(n_blocks), n_blocks // 2)):
        idx = list(selected)
        weights = lengths[idx, None]
        days = int(weights.sum())
        total = sums[idx].sum(axis=0)
        mu = total / days
        # 用块内离差及块均值的偏移合成样本方差，避免平方和相减的精度损失。
        ss = (within[idx] + weights * np.square(means[idx] - mu)).sum(axis=0)
        sd = np.sqrt(ss / (days - 1))
        # 跟踪误差退化时按极限排序，超额恒为零计 0。分数只在内部用于排序。
        scores[i] = np.where(mu == 0, 0., np.copysign(np.inf, mu))
        np.divide(mu, sd, out=scores[i], where=sd > 1e-14)
        excess_loss[i] = total <= 0
        absolute_loss[i] = absolute[idx].sum(axis=0) <= 0

    # 等长半块组合的字典序逆序恰为补集。并列时由冻结账本列序选首名。
    winners = scores.argmax(axis=1)
    held = (np.arange(n_splits - 1, -1, -1), winners)
    loss_count = int(excess_loss[held].sum())
    absolute_count = int(absolute_loss[held].sum())
    pbo = None
    if n_trials > 1:
        # 留出段升序平均秩 / (N+1) <= 1/2，含中位数平局。
        chosen = scores[held][:, None]
        below = (scores[::-1] < chosen).sum(axis=1)
        tied = (scores[::-1] == chosen).sum(axis=1)
        pbo = float(np.mean(2 * below + tied <= n_trials))
    counts = np.bincount(winners, minlength=n_trials)
    return {
        "schema": "v9.3_cscv", "metric": "information_ratio", "n_blocks": int(n_blocks),
        "block_lengths": lengths.tolist(), "used_days": len(raw), "n_trials": n_trials,
        "n_splits": n_splits, "pbo": pbo, "prob_oos_loss": loss_count / n_splits,
        "prob_absolute_loss": absolute_count / n_splits,
        "n_oos_loss": loss_count, "n_absolute_loss": absolute_count,
        "date_range": [str(raw.index[0]), str(raw.index[-1])],
        "trimmed_leading_days": 0, "oos_loss_basis": "mean_daily_excess_return",
        "pbo_unavailable_reason": "single_unique_path" if n_trials == 1 else None,
        "selection_counts": dict(zip(raw.columns, counts.tolist(), strict=True)),
    }


def compute_deflated_sharpe_ratio(
    returns: pd.Series | np.ndarray,
    n_trials: int | float,
    *,
    annualization: float = 252.0,
    sr_trials_std_daily: float | None = None,
    full_precision: bool = False,
) -> dict:
    """计算 Bailey & López de Prado (2014) 折减夏普比率（DSR，多重检验与非正态修正）。"""
    r = np.asarray(returns, dtype=np.float64)
    if r.ndim != 1 or not np.isfinite(r).all():
        raise ValueError("DSR 需要一维且完整的日收益")
    t_obs = len(r)
    if t_obs < 10:
        raise ValueError(f"DSR 至少需要 10 个有效收益样本，收到 {t_obs}")
    if not isfinite(n_trials) or n_trials < 1:
        raise ValueError(f"试验数 n_trials 必须 ≥1，收到 {n_trials}")
    if sr_trials_std_daily is not None and (not isfinite(sr_trials_std_daily) or sr_trials_std_daily < 0):
        raise ValueError("sr_trials_std_daily 必须是非负有限数")
    if not isfinite(annualization) or annualization <= 0:
        raise ValueError("annualization 必须为有限正数")
    n_trials = int(n_trials) if float(n_trials).is_integer() else float(n_trials)

    mean = float(np.mean(r))
    std = float(np.std(r, ddof=1))
    if std <= 1e-12:
        return {
            "n_obs": t_obs,
            "n_trials": n_trials,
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
        sr0_daily = sigma_sr * max(0.0, term1 + term2)

    denom_sq = 1.0 - skew * sr_daily + ((kurt - 1.0) / 4.0) * (sr_daily ** 2)
    denom = sqrt(max(denom_sq, 1e-12))
    z_stat = (sr_daily - sr0_daily) * sqrt(t_obs - 1.0) / denom
    dsr = _norm_cdf(z_stat)

    return {
        "n_obs": t_obs,
        "n_trials": n_trials,
        "sharpe_ann": round(sr_ann, 6),
        "expected_max_sr_ann": round(sr0_daily * sqrt(annualization), 6),
        "skewness": round(skew, 6),
        "kurtosis": round(kurt, 6),
        "z_stat": round(z_stat, 6),
        "dsr": dsr if full_precision else round(dsr, 6),
        "passed_95": bool(dsr >= 0.95),
    }


def compute_trial_dsr(
    aligned: pd.DataFrame,
    selected: str,
    n_trials: int | float,
    *,
    full_precision: bool = False,
) -> dict:
    """用 align_trial_returns 的同窗输出估计候选间夏普离散度，并计算选中臂的 DSR。"""
    if selected not in aligned or not aligned.columns.is_unique:
        raise ValueError("指定的试验须为唯一候选臂")
    if not np.isfinite(aligned.to_numpy(dtype=float)).all():
        raise ValueError("候选臂须提交完整同窗日收益")
    # 与单臂 DSR 使用相同的零波动界限，避免常数列的浮点误差放大夏普离散度。
    volatility = aligned.std(ddof=1)
    daily_srs = (aligned.mean() / volatility.where(volatility > 1e-12)).dropna()
    sr_std = float(daily_srs.std(ddof=1)) if len(daily_srs) >= 2 else None
    result = compute_deflated_sharpe_ratio(
        aligned[selected], n_trials, sr_trials_std_daily=sr_std, full_precision=full_precision,
    )
    result["date_range"] = [str(aligned.index[0]), str(aligned.index[-1])]
    return result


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
    try:
        sel = float(variant_sharpes[selected_name])
    except (TypeError, ValueError) as exc:
        raise ValueError("选中臂的夏普必须是有限数") from exc
    if not isfinite(sel):
        raise ValueError("选中臂的夏普必须是有限数")
    clean = {k: float(v) for k, v in variant_sharpes.items() if isfinite(float(v))}
    if len(clean) < 2:
        raise ValueError("参数高原检验至少需要 2 个邻域变体")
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


def save_trial_returns(trial_returns: pd.DataFrame, path: Path, *, roles: dict[str, str] | None = None) -> Path:
    """将本批次全部 N 个候选变体的逐日收益矩阵 M 持久化为 Parquet（强制试验账本）。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    df = trial_returns.copy()
    if df.index.hasnans:
        raise ValueError("试验日期不能缺失")
    df.index = df.index.astype(str)
    df.index.name = "date"
    if roles is not None:
        df.attrs["roles"] = dict(roles)
    df.to_parquet(out)
    return out


def load_trial_returns(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    if "date" in df.columns:
        df = df.set_index("date")
    if df.index.hasnans:
        raise ValueError("试验日期不能缺失")
    df.index = df.index.astype(str)
    return df


def _load_benchmark(path: Path) -> pd.Series:
    if path.suffix.lower() == ".csv":
        frame = pd.read_csv(path, dtype={"date": str})
    elif path.suffix.lower() == ".parquet":
        frame = pd.read_parquet(path)
    else:
        raise ValueError("--benchmark 只支持 CSV 或 Parquet")
    if not {"date", "benchmark_return"}.issubset(frame.columns):
        raise ValueError("基准日收益需要 date 和 benchmark_return 两列")
    series = frame.set_index("date")["benchmark_return"]
    if series.index.hasnans:
        raise ValueError("基准日期不能缺失")
    series.index = series.index.astype(str)
    return series


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="旧版 PBO / CSCV / DSR 诊断，全部列按候选臂计数。有角色清单请用 python -m engine.strategy_eval run")
    parser.add_argument("--trials", required=True, type=Path, help="T×N 试验日收益矩阵 Parquet 路径")
    parser.add_argument("--roles", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--blocks", type=int, default=12, help="CSCV 对称分块数 S（偶数，默认 12）")
    parser.add_argument("--metric", default="sharpe", choices=("sharpe", "excess_sharpe", "sortino", "calmar"))
    parser.add_argument("--benchmark", type=Path, help="超额夏普所需基准日收益 CSV 或 Parquet，列名 date 和 benchmark_return")
    parser.add_argument("--selected", default=None, help="选出赢家列名（用于同步计算 DSR）")
    parser.add_argument("--output", type=Path, default=None, help="输出 JSON 路径")
    args = parser.parse_args(argv)

    trials = load_trial_returns(args.trials)
    if args.roles is not None or "roles" in trials.attrs:
        raise ValueError("检测到角色清单，请使用 python -m engine.strategy_eval run 审计候选臂")
    if args.output is not None and args.output.exists():
        if any(args.output.samefile(path) for path in (args.trials, args.benchmark) if path is not None):
            raise ValueError("--output 不能覆盖试验或基准输入")
    benchmark = _load_benchmark(args.benchmark) if args.benchmark else None
    cscv, aligned = _cscv_and_sample(trials, n_blocks=args.blocks, metric=args.metric, benchmark_returns=benchmark)
    selected = args.selected or max(cscv["is_winner_selection_freq"], key=cscv["is_winner_selection_freq"].get)
    dsr = compute_trial_dsr(aligned, selected, aligned.shape[1])
    payload = {
        "trial_scope": "legacy_all_columns_as_candidates",
        "pbo_cscv": cscv, "selected_trial": selected, "dsr": dsr,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
