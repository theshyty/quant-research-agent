"""D3 / I 同窗独立性预检。只比较新增代表，不改变单条策略的审批状态。"""

import numpy as np
import pandas as pd


DIMENSIONS = ("universe_domain", "signal_paradigm", "holding_horizon", "position_regime")


EXTRA_DIMENSIONS = ("objective", "entry_clock", "exit_rule", "risk_overlay", "allocation", "model_family")


def _daily(series):
    if series.dtype.kind not in "iuf":
        return None
    values = series.to_numpy(dtype=float, na_value=np.nan)
    return values if np.isfinite(values).all() and (values > -1).all() else None


def _profile(key, returns, market, taxonomy, window_errors):
    """按完整登记窗计算。仅超额方差退化阻断计数，其他不可计算项单独留空。"""
    reasons = list(window_errors)
    labels = taxonomy.get(key)
    if not isinstance(labels, dict) or any(not isinstance(labels.get(k), str) or not labels[k].strip()
                                           for k in DIMENSIONS):
        reasons.append("missing_taxonomy")
        labels = None
    else:
        labels = {k: labels[k].strip().casefold() for k in (*DIMENSIONS, *EXTRA_DIMENSIONS)
                  if isinstance(labels.get(k), str) and labels[k].strip()}
    profile = {"taxonomy": labels, "reasons": reasons, "raw": None, "excess": None, "alpha": None, "beta": None}
    if key not in returns:
        reasons.append("missing_returns")
        return profile
    values = _daily(returns[key])
    if values is None:
        reasons.append("incomplete_returns")
    if window_errors or values is None:
        return profile

    excess = values - market
    if excess.std(ddof=1) <= 1e-14:
        reasons.append("degenerate_excess")
    else:
        profile["excess"] = excess - excess.mean()
    raw = values - values.mean()
    if raw.std(ddof=1) > 1e-14:
        profile["raw"] = raw
    # 含截距的单因子 OLS。两点可比较超额，但回归无剩余自由度。
    if market.std(ddof=1) > 1e-14:
        m = market - market.mean()
        profile["beta"] = float((m @ raw) / (m @ m))
        alpha = raw - profile["beta"] * m
        if len(alpha) > 2 and alpha.std(ddof=1) > 1e-14:
            profile["alpha"] = alpha
    return profile


def _correlation(x, y):
    if x is None or y is None:
        return None
    return float(np.clip((x @ y) / np.sqrt((x @ x) * (y @ y)), -1., 1.))


def _pair(left, right):
    reasons = list(dict.fromkeys(left["reasons"] + right["reasons"]))
    pending = bool(reasons)
    x, y = left["taxonomy"], right["taxonomy"]
    different = None
    if x and y:
        different = [k for k in (*DIMENSIONS, *EXTRA_DIMENSIONS) if k in x and k in y and x[k] != y[k]]
        if not any(k in different for k in DIMENSIONS[:3]):
            reasons.append("same_family")
        elif len(set(different) - {"model_family", "objective"}) < 2:
            reasons.append("insufficient_dimensions")
    corr = {f"{k}_corr": _correlation(left[k], right[k]) for k in ("raw", "excess", "alpha")}
    # 使用有符号且未舍入的超额相关，原始和残差相关只披露。
    if corr["excess_corr"] is not None and corr["excess_corr"] > .60:
        reasons.append("excess_corr_above_limit")
    beta, peer_beta = left["beta"], right["beta"]
    return {
        "status": "pending" if pending else "conflict" if reasons else "independent",
        "reasons": reasons, "different_dimensions": different, **corr,
        "beta": beta, "peer_beta": peer_beta,
        "beta_diff": None if beta is None or peer_beta is None else beta - peer_beta,
    }


def select_independent(returns: pd.DataFrame, benchmark: pd.Series, *, priority: list[str],
                       active: list[str], taxonomy: dict, budget: int, min_days: int) -> dict:
    """按事前顺序与现役、同批已选代表逐一比较。传入同窗账户费后日收益和 H00852 日收益。

    benchmark 的索引须为登记的完整日历。四维标签由研究者先核定实质含义，程序只比较规范值。
    不重排、不截窗、不补零。预算只约束新增者，超出预算者仍保留配对记录。
    """
    if type(budget) is not int or budget < 0 or type(min_days) is not int or min_days < 2:
        raise ValueError("budget 须为非负整数，min_days 须为至少 2 的整数")
    if (not isinstance(priority, list) or not isinstance(active, list) or not isinstance(taxonomy, dict)
            or any(not isinstance(k, str) or not k.strip() for k in active + priority)
            or len(set(active + priority)) != len(active + priority)):
        raise ValueError("请提供分类映射，priority 和 active 须为无重复、无交集的 id 列表")
    if (not isinstance(returns, pd.DataFrame) or not returns.columns.is_unique
            or not isinstance(benchmark, pd.Series)):
        raise ValueError("账户日收益须为列名唯一的 DataFrame，H00852 日收益须为 Series")

    dates = benchmark.index
    errors = []
    if (isinstance(dates, pd.MultiIndex) or dates.hasnans or not dates.is_unique
            or not dates.is_monotonic_increasing or not returns.index.equals(dates)):
        errors.append("calendar_mismatch")
    if len(dates) < min_days:
        errors.append("insufficient_days")
    market = _daily(benchmark)
    if market is None:
        errors.append("incomplete_benchmark")
    window = {"start": str(dates[0]) if len(dates) else None, "end": str(dates[-1]) if len(dates) else None,
              "days": len(dates)}
    profiles = {k: _profile(k, returns, market, taxonomy, errors) for k in active + priority}
    selected, rows, pairs = [], [], []
    for key in priority:
        reasons = profiles[key]["reasons"].copy()
        pending = bool(reasons)
        for peer in active + selected:
            pair = _pair(profiles[key], profiles[peer])
            pairs.append({"id": key, "peer": peer, **window, **pair})
            pending |= pair["status"] == "pending"
            reasons.extend(pair["reasons"])
        if pending:
            status = "pending"
        elif reasons:
            status = "conflict"
        elif len(selected) >= budget:
            status = "budget_exhausted"
            reasons.append(status)
        else:
            status = "selected"
            selected.append(key)
        rows.append({"id": key, "status": status, "reasons": list(dict.fromkeys(reasons))})
    return {"selected_ids": selected, "rows": rows, "pairs": pairs, "window": window,
            "min_days": min_days, "budget": budget}
