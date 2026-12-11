from __future__ import annotations
from math import ceil
import numpy as np
import pandas as pd
from scipy.special import ndtri
from scipy.stats import rankdata
from examples.strategy_batch.settings import DEV_START, HORIZON, TRAIN_SIGNAL_START


LAMBDAS = (0.1, 1.0, 10.0, 100.0)


EMBARGO = 12


def rank_normal(values):
    """当日截面并列取平均秩，正态分位点使用 (秩−0.5)/有效数。"""
    ranks = rankdata(values, axis=0, nan_policy="omit")
    counts = np.maximum(1, np.isfinite(values).sum(axis=0))
    return ndtri((ranks - 0.5) / counts)


def prepare_model_inputs(factors, buy_mask, neutral_returns):
    """逐日按信号池处理，不跨日期拟合。原缓存方向已在 Train_init 固定。"""
    target = np.full(buy_mask.shape, np.nan, dtype=np.float64)
    mad_zero = 0
    stockdays_missing = 0
    for day, eligible in enumerate(buy_mask):
        block = factors[day, eligible].astype(np.float64)
        block[~np.isfinite(block)] = np.nan
        valid_columns = np.isfinite(block).any(axis=0)
        valid_block = block[:, valid_columns]
        if valid_block.size:
            center = np.nanmedian(valid_block, axis=0)
            mad = np.nanmedian(np.abs(valid_block - center), axis=0)
            mad_zero += int((mad == 0.0).sum())
            block[:, valid_columns] = np.clip(valid_block, center - 5.0 * mad, center + 5.0 * mad)
        ranks = rank_normal(block) if block.size else block
        stockdays_missing += int(np.isnan(ranks).sum())
        factors[day, eligible] = np.nan_to_num(ranks, nan=0.0)

        valid_target = eligible & np.isfinite(neutral_returns[day])
        if valid_target.any():
            target[day, valid_target] = rank_normal(neutral_returns[day, valid_target])
    return target, {"zero_mad_factor_days": mad_zero, "missing_feature_cells_filled_zero": stockdays_missing}


def fit_and_predict(dates, factors, buy_mask, target):
    """用逐日二阶矩精确求解含无惩罚截距的 Ridge，保留每季内验边界和损失。"""
    first_signal = dates.get_loc(TRAIN_SIGNAL_START)
    first_dev = dates.get_loc(DEV_START)
    n_features = factors.shape[-1]
    quarters = pd.DatetimeIndex(dates).to_period("Q")
    refit_days = [first_dev] + [i for i in range(first_dev + 1, len(dates)) if quarters[i] != quarters[i - 1]]

    # 增广矩阵为 [特征，常数列，目标列]，截距列平方和就是训练样本数。
    gram = np.zeros((len(dates) + 1, n_features + 2, n_features + 2), dtype=np.float64)
    for day in range(first_signal, refit_days[-1] - EMBARGO + 1):
        valid = np.isfinite(target[day])
        x = np.empty((int(valid.sum()), n_features + 2), dtype=np.float64)
        x[:, :n_features] = factors[day, valid]
        x[:, -2] = 1.0
        x[:, -1] = target[day, valid]
        gram[day + 1] = x.T @ x
    np.cumsum(gram, axis=0, out=gram)

    penalty = np.diag(np.r_[np.ones(n_features), 0.0])

    def fit(matrix, strength):
        sample_count = int(round(matrix[-2, -2]))
        if sample_count == 0:
            raise ValueError("季度 Ridge 拟合窗口无成熟样本")
        alpha = strength * sample_count / 1000.0
        weight = np.linalg.solve(matrix[:-1, :-1] + alpha * penalty, matrix[:-1, -1])
        return weight, sample_count, alpha

    predictions = np.full(buy_mask.shape, np.nan, dtype=np.float64)
    smoothed = np.full_like(predictions, np.nan)
    state = np.full(buy_mask.shape[1], np.nan, dtype=np.float64)
    audit = []
    for block, refit in enumerate(refit_days):
        last_fit = refit - EMBARGO
        validation_start = last_fit + 1 - ceil(0.20 * (last_fit - first_signal + 1))
        inner_last = validation_start - EMBARGO
        if not first_signal <= inner_last < validation_start <= last_fit < refit:
            raise ValueError("季度训练或内验隔离窗口无效")
        if last_fit + HORIZON + 1 >= refit or inner_last + HORIZON + 1 >= validation_start:
            raise ValueError("训练标签跨重训日或内验首日")
        inner = gram[inner_last + 1] - gram[first_signal]
        validation = gram[last_fit + 1] - gram[validation_start]
        final_fit = gram[last_fit + 1] - gram[first_signal]
        validation_samples = int(round(validation[-2, -2]))
        if validation_samples == 0:
            raise ValueError("季度内验窗口无成熟样本")

        trials = []
        for strength in LAMBDAS:
            candidate, inner_samples, inner_alpha = fit(inner, strength)
            residual_weights = np.r_[candidate, -1.0]
            mse = float(residual_weights @ validation @ residual_weights / validation_samples)
            trials.append({"lambda": strength, "inner_alpha": inner_alpha, "validation_mse": mse})
        winner = min(trials, key=lambda trial: (trial["validation_mse"], trial["lambda"]))
        beta, samples, alpha = fit(final_fit, winner["lambda"])
        signal_end = refit_days[block + 1] if block + 1 < len(refit_days) else len(dates)
        audit.append({
            "refit_date": dates[refit], "train_signal_start": dates[first_signal],
            "train_signal_end": dates[last_fit], "last_label_exit": dates[last_fit + HORIZON + 1],
            "fit_gap_sessions": refit - last_fit, "inner_train_signal_end": dates[inner_last],
            "inner_last_label_exit": dates[inner_last + HORIZON + 1],
            "validation_start": dates[validation_start], "validation_end": dates[last_fit],
            "inner_gap_sessions": validation_start - inner_last,
            "n_train": samples, "n_inner_train": inner_samples, "n_validation": validation_samples,
            "lambda": winner["lambda"], "alpha": alpha, "validation_mse": winner["validation_mse"],
            "all_trials": trials, "intercept": float(beta[-1]), "coefficients": beta[:-1].tolist(),
        })
        print(f"Ridge {dates[refit]}，训练 {samples:,} 样本，λ={winner['lambda']:g}", flush=True)
        for day in range(refit, signal_end):
            eligible = buy_mask[day]
            if not eligible.any():
                state.fill(np.nan)
                continue
            values = factors[day, eligible].astype(np.float64) @ beta[:-1] + beta[-1]
            predictions[day, eligible] = values
            center, sd = values.mean(), values.std()
            z = (values - center) / sd if sd > 0 else np.zeros_like(values)
            yesterday = state[eligible]
            state[eligible] = np.where(np.isfinite(yesterday), (2.0 * yesterday + z) / 3.0, z)
            state[~eligible] = np.nan
            smoothed[day] = state
    return predictions, smoothed, audit
