"""v8 日线预测标签、截面秩相关、分组和时间序列汇总。"""

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import rankdata


FIXED_REASONS = {
    0: "available",
    1: "not_mature",
    2: "entry_price_missing",
    3: "exit_price_missing",
    4: "unresolved_corporate_action",
    5: "invalid_return",
}
EXECUTION_REASONS = {
    0: "available",
    1: "not_mature",
    2: "ineligible_signal",
    3: "entry_blocked",
    4: "entry_status_unknown",
    5: "entry_price_missing",
    6: "delisted",
    7: "unresolved_corporate_action",
    8: "exit_status_unknown",
    9: "exit_price_missing",
    10: "locked_tail",
    11: "exit_window_open",
    12: "invalid_return",
}


@dataclass(frozen=True)
class FixedHLabels:
    """按信号日期对齐的估值收益、缺失原因和计划端点。"""

    returns: pd.DataFrame
    reasons: pd.DataFrame
    entry_dates: pd.Series
    exit_dates: pd.Series
    mature: pd.Series


@dataclass(frozen=True)
class ExecutionExitLabels:
    """实际退出日期保存为市场日零基索引，-1 表示无退出。"""

    returns: pd.DataFrame
    reasons: pd.DataFrame
    exit_idx: pd.DataFrame
    delay: pd.DataFrame
    last_valuation: pd.DataFrame


def _positive_horizon(horizon):
    if isinstance(horizon, (bool, np.bool_)) or not isinstance(horizon, (int, np.integer)) or horizon < 1:
        raise ValueError("持有期须为正整数交易日")


def _axes(frame):
    if len(frame.index) == 0 or len(frame.columns) == 0:
        raise ValueError("面板须有交易日期和证券")
    if (
        not frame.index.is_unique or not frame.index.is_monotonic_increasing
        or frame.index.hasnans or not frame.columns.is_unique or frame.columns.hasnans
    ):
        raise ValueError("面板须按唯一交易日期递增，证券标识须唯一")


def _array(frame, other, name, *, dtype=None):
    if not isinstance(other, pd.DataFrame):
        raise TypeError(f"{name} 须提供带日期和证券轴的 DataFrame")
    if not frame.index.equals(other.index) or not frame.columns.equals(other.columns):
        raise ValueError(f"{name} 的日期或证券轴与面板不同")
    if dtype is float:
        return other.to_numpy(dtype=float, na_value=np.nan, copy=False)
    return other.to_numpy(copy=False)


def _flags(frame, other, name):
    values = _array(frame, other, name)
    if values.dtype.kind == "b":
        return values
    if values.dtype.kind not in "iu" or not np.isin(values, [0, 1]).all():
        raise ValueError(f"{name} 须为无未知值的布尔掩码")
    return values.astype(bool, copy=False)


def fixed_h_valuation(panel, horizon):
    """用固定 T+1 和 T+1+H 复权开盘。端点缺价时留空，保留到期资格和原因。"""
    _positive_horizon(horizon)
    opening = panel["adj_open"]
    _axes(opening)
    values = opening.to_numpy(dtype=float, na_value=np.nan, copy=False)
    blocked = _flags(opening, panel["action_blocked"], "action_blocked")
    size = len(opening)
    completed = max(0, size - horizon - 1)
    returns = np.full(opening.shape, np.nan)
    reasons = np.full(opening.shape, 1, dtype=np.uint8)
    if completed:
        completed_returns = returns[:completed]
        start = values[1:completed + 1]
        end = values[horizon + 1:]
        valid_start = np.isfinite(start) & (start > 0)
        valid_end = np.isfinite(end) & (end > 0)
        had_gap = np.cumsum(blocked, axis=0, dtype=np.int32)
        inside = had_gap[horizon + 1:] != had_gap[:completed]
        ready = valid_start & valid_end & ~inside
        with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
            np.divide(end, start, out=completed_returns, where=ready)
        completed_returns -= 1
        invalid = ready & ~np.isfinite(completed_returns)
        completed_returns[invalid] = np.nan
        current = reasons[:completed]
        current[:] = 0
        current[~valid_end] = 3
        current[~valid_start] = 2
        current[inside] = 4
        current[invalid] = 5
    dates = pd.Series(opening.index, index=opening.index)
    return FixedHLabels(
        pd.DataFrame(returns, index=opening.index, columns=opening.columns),
        pd.DataFrame(reasons, index=opening.index, columns=opening.columns),
        dates.shift(-1).rename("entry_date"),
        dates.shift(-horizon - 1).rename("exit_date"),
        pd.Series(np.arange(size) < completed, index=opening.index, name="mature"),
    )


def execution_exit(panel, horizon, max_delay=10):
    """诊断阻买、退出顺延、超窗和未走完整观察窗的持仓。"""
    _positive_horizon(horizon)
    if (
        isinstance(max_delay, (bool, np.bool_)) or not isinstance(max_delay, (int, np.integer))
        or not 0 <= max_delay <= 10
    ):
        raise ValueError("执行退出观察窗为零至十个交易日")
    opening = panel["adj_open"]
    _axes(opening)
    price = opening.to_numpy(dtype=float, na_value=np.nan, copy=False)
    eligible, buy, sell, sell_unknown, delisted, actions = [
        _flags(opening, panel[name], name)
        for name in ("eligible", "buy", "sell", "sell_unknown", "delisted", "action_blocked")
    ]
    buy_unknown = (_flags(opening, panel["buy_unknown"], "buy_unknown")
                   if "buy_unknown" in panel else np.zeros(opening.shape, dtype=bool))
    valid = np.isfinite(price) & (price > 0)
    returns = np.full(opening.shape, np.nan)
    reasons = np.full(opening.shape, 1, dtype=np.uint8)
    exits = np.full(opening.shape, -1, dtype=np.int32)
    delays = np.full(opening.shape, -1, dtype=np.int16)
    valuation = np.full(opening.shape, np.nan)
    action_count = np.cumsum(actions, axis=0, dtype=np.int32)
    delist_count = np.cumsum(delisted, axis=0, dtype=np.int32)
    last_valid_idx = np.maximum.accumulate(np.where(valid, np.arange(len(price))[:, None], -1), axis=0)
    for planned_exit in range(horizon + 1, len(opening)):
        entry = planned_exit - horizon
        signal = entry - 1
        horizon_end = min(len(opening) - 1, planned_exit + max_delay)
        current = reasons[signal]
        current[:] = 0
        current[~buy[entry]] = 3
        current[~valid[entry] & buy[entry]] = 5
        current[buy_unknown[entry]] = 4
        current[delisted[entry]] = 6
        current[actions[entry]] = 7
        current[~eligible[signal]] = 2
        open_positions = current == 0
        for day in range(planned_exit, horizon_end + 1):
            crossed_delist = delist_count[day] != delist_count[entry - 1]
            crossed_action = action_count[day] != action_count[entry - 1]
            current[open_positions & sell_unknown[day]] = 8
            current[open_positions & sell[day] & ~valid[day]] = 9
            current[open_positions & crossed_delist] = 6
            current[open_positions & crossed_action] = 7
            open_positions &= current == 0
            close_positions = open_positions & sell[day] & valid[day]
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                realized = price[day, close_positions] / price[entry, close_positions] - 1
            ids = np.flatnonzero(close_positions)
            finite = np.isfinite(realized)
            returns[signal, ids[finite]] = realized[finite]
            exits[signal, ids[finite]] = day
            delays[signal, ids[finite]] = day - planned_exit
            current[ids[~finite]] = 12
            open_positions &= ~close_positions
            if not open_positions.any():
                break
        current[open_positions] = 10 if horizon_end == planned_exit + max_delay else 11
        ids = np.flatnonzero(open_positions)
        valuation[signal, ids] = price[last_valid_idx[horizon_end, ids], ids]
    return ExecutionExitLabels(*(pd.DataFrame(item, index=opening.index, columns=opening.columns)
                                for item in (returns, reasons, exits, delays, valuation)))


def one_day_reversal(close):
    """以过去一日复权价格收益作反向诊断，缺价保持缺失。"""
    clean = close.where(np.isfinite(close) & close.gt(0))
    return -clean.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan)


def rank_ic(score, labels, eligible=None, industry=None, cap=None, references=(), *, return_diagnostics=False):
    """在逐日共同样本上做秩相关，返回 IC 或附有效秩、分母与残差方差的日报。"""
    _axes(score)
    x = score.to_numpy(dtype=float, na_value=np.nan, copy=False)
    y = _array(score, labels, "labels", dtype=float)
    sample = np.ones(score.shape, dtype=bool) if eligible is None else _flags(score, eligible, "eligible")
    if (industry is None) != (cap is None) or (len(references) and industry is None):
        raise ValueError("控制 IC 须同时提供行业和流通市值，可另加冻结参考因子")
    if industry is not None:
        sectors = _array(score, industry, "industry")
        market_cap = _array(score, cap, "circulation_market_cap", dtype=float)
        reference_values = references.values() if isinstance(references, Mapping) else references
        controls = [_array(score, field, "reference", dtype=float) for field in reference_values]
    result = np.full(len(score), np.nan)
    counts = np.zeros(len(score), dtype=np.int32)
    natural_counts = (sample & np.isfinite(x)).sum(axis=1)
    label_counts = (sample & np.isfinite(y)).sum(axis=1)
    effective_rank = np.zeros(len(score), dtype=np.int32)
    variance = np.full((len(score), 2), np.nan)
    for day in range(len(score)):
        mask = sample[day] & np.isfinite(x[day]) & np.isfinite(y[day])
        if industry is not None:
            mask &= pd.notna(sectors[day]) & np.isfinite(market_cap[day]) & (market_cap[day] > 0)
            for value in controls:
                mask &= np.isfinite(value[day])
        count = int(mask.sum())
        counts[day] = count
        if count < 2:
            continue
        columns = [x[day, mask], y[day, mask]]
        ranks = rankdata(np.column_stack(columns), axis=0) / count
        if industry is None:
            errors = ranks - ranks.mean(axis=0)
            effective_rank[day] = 1
        else:
            # 组内去均值等价于用截距和行业哑变量投影。将连续控制项一并去均值后求残差。
            industry_codes, groups = pd.factorize(sectors[day, mask], sort=False)
            group_sizes = np.bincount(industry_codes)
            continuous = [np.log(market_cap[day, mask])]
            continuous.extend(rankdata(value[day, mask]) / count for value in controls)
            matrix = np.column_stack((ranks, *continuous))
            first = np.full(len(groups), count, dtype=int)
            np.minimum.at(first, industry_codes, np.arange(count))
            matrix -= matrix[first][industry_codes]
            group_sums = np.zeros((len(groups), matrix.shape[1]))
            np.add.at(group_sums, industry_codes, matrix)
            centered = matrix - (group_sums / group_sizes[:, None])[industry_codes]
            target = centered[:, :2]
            design = centered[:, 2:]
            if design.shape[1] == 1:
                column = design[:, 0]
                energy = float(column @ column)
                matrix_rank = int(energy > count * 1e-24)
                errors = target - column[:, None] * (column @ target / energy) if matrix_rank else target
            else:
                coefficient, _, matrix_rank, _ = np.linalg.lstsq(design, target, rcond=None)
                errors = target - design @ coefficient
            effective_rank[day] = len(groups) + matrix_rank
        variance[day] = np.mean(errors ** 2, axis=0)
        required_residual_dimensions = 2 if industry is not None else 1
        if count - effective_rank[day] < required_residual_dimensions or np.any(variance[day] <= 1e-24):
            continue
        result[day] = np.clip(np.mean(errors[:, 0] * errors[:, 1]) / np.sqrt(np.prod(variance[day])), -1, 1)
    if return_diagnostics:
        return pd.DataFrame({
            "ic": result, "eligible": sample.sum(axis=1), "natural_scores": natural_counts,
            "natural_labels": label_counts, "common": counts, "design_rank": effective_rank,
            "score_variance": variance[:, 0], "label_variance": variance[:, 1],
        }, index=score.index)
    return pd.Series(result, index=score.index, name="ic")


def paired_rank_ic(candidate, benchmark, labels, eligible=None, industry=None, cap=None, references=()):
    """让候选和基准在同日期、同证券、同标签和同控制项上计算日度配对增量。"""
    _axes(candidate)
    reference_scores = _array(candidate, benchmark, "benchmark", dtype=float)
    mask = np.isfinite(candidate.to_numpy(dtype=float, na_value=np.nan, copy=False)) & np.isfinite(reference_scores)
    if eligible is not None:
        mask &= _flags(candidate, eligible, "eligible")
    common = pd.DataFrame(mask, index=candidate.index, columns=candidate.columns)
    left = rank_ic(candidate, labels, common, industry, cap, references, return_diagnostics=True)
    right = rank_ic(benchmark, labels, common, industry, cap, references)
    return pd.DataFrame({"candidate": left["ic"], "benchmark": right,
                         "difference": left["ic"] - right, "common": left["common"]})


def hac(values, horizon):
    """样本均值的 Bartlett Newey–West；缺失日保留日历距离，无小样本乘数。"""
    _positive_horizon(horizon)
    series = np.asarray(values, dtype=float)
    if series.ndim != 1:
        raise ValueError("HAC 输入须为按真实交易日期排列的一维序列")
    observed = np.isfinite(series)
    count = int(observed.sum())
    lag = max(5, int(horizon))
    result = {"n_obs": count, "n_calendar": int(series.size), "maxlags": lag,
              "mean": None, "standard_error": None, "hac_t": None, "ci95": [None, None]}
    if not count:
        return result
    center = float(series[observed].mean())
    result["mean"] = center
    if count < 2:
        return result
    scores = np.where(observed, series - center, 0)
    numerator = float(scores @ scores)
    for step in range(1, min(lag, series.size - 1) + 1):
        numerator += 2 * (1 - step / (lag + 1)) * float(scores[:-step] @ scores[step:])
    if numerator > 0:
        se = np.sqrt(numerator) / count
        result.update(standard_error=float(se), hac_t=float(center / se),
                      ci95=[float(center - 1.959963984540054 * se), float(center + 1.959963984540054 * se)])
    return result


def group_returns(score, labels, eligible=None, groups=10, *, return_counts=False):
    """用当日可见信息分组，保留各组标签应有和实际可评数量。"""
    if isinstance(groups, (bool, np.bool_)) or not isinstance(groups, (int, np.integer)) or groups < 2:
        raise ValueError("固定分组至少两组")
    _axes(score)
    x = score.to_numpy(dtype=float, na_value=np.nan, copy=False)
    y = _array(score, labels, "labels", dtype=float)
    sample = np.ones(score.shape, dtype=bool) if eligible is None else _flags(score, eligible, "eligible")
    output = np.full((len(score), groups), np.nan)
    expected_counts = np.zeros((len(score), groups), dtype=np.int32)
    actual_counts = np.zeros((len(score), groups), dtype=np.int32)
    for day in range(len(score)):
        scored = sample[day] & np.isfinite(x[day])
        if not scored.any():
            continue
        ranks = rankdata(x[day, scored])
        group = np.floor((ranks - 0.5) / len(ranks) * groups).astype(int)
        observed = y[day, scored]
        mature = np.isfinite(observed)
        counts = np.bincount(group[mature], minlength=groups)
        sums = np.bincount(group[mature], weights=observed[mature], minlength=groups)
        expected_counts[day] = np.bincount(group, minlength=groups)
        actual_counts[day] = counts
        np.divide(sums, counts, out=output[day], where=counts > 0)
    names = [f"group_{i}" for i in range(1, groups + 1)]
    returns = pd.DataFrame(output, index=score.index, columns=names)
    if return_counts:
        return (returns, pd.DataFrame(expected_counts, index=score.index, columns=names),
                pd.DataFrame(actual_counts, index=score.index, columns=names))
    return returns
