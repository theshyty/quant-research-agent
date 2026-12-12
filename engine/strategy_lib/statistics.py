"""v9.2 的候选试验、合并样本外证据和同窗对照。输入均为日收益率小数。"""

from __future__ import annotations

from math import ceil, floor, sqrt
from numbers import Integral
from statistics import NormalDist

import numpy as np
import pandas as pd

from ..overfit.diagnostics import compute_deflated_sharpe_ratio, compute_pbo_cscv


def trial_audit(returns: pd.DataFrame, roles: dict[str, str], blocks: int = 12) -> dict:
    """核对整张试验账本，只对候选臂计算 CSCV 和收益相关矩阵的有效秩。"""
    if (not returns.columns.is_unique or set(roles) != set(returns)
            or set(roles.values()) - {"candidate", "baseline", "diagnostic"}):
        raise ValueError("H6 未通过，试验列与登记角色须一一对应")
    if not returns.index.is_unique or not returns.index.is_monotonic_increasing:
        raise ValueError("试验日历须严格升序")
    names = [col for col in returns if roles[col] == "candidate"]
    if len(names) < 2:
        raise ValueError("CSCV 至少需要两个候选臂，不得以基线或诊断臂补足")
    candidates = returns[names].astype(float)
    if not np.isfinite(candidates.to_numpy()).all():
        raise ValueError("候选臂须提交完整同窗日收益，缺失日不得静默丢弃")
    cscv = compute_pbo_cscv(candidates, n_blocks=blocks)

    # 零方差臂（如全程空仓）仍计一次尝试，按与其他臂不相关保守估计。
    flat = candidates.nunique().eq(1)
    corr = candidates.corr().to_numpy(copy=True)
    corr[flat, :] = 0.0
    corr[:, flat] = 0.0
    np.fill_diagonal(corr, 1.0)
    if not np.isfinite(corr).all():
        raise ValueError("候选臂的收益相关系数不可计算")
    # 对称矩阵的特征值平方和等于所有元素的平方和。
    n = len(names)
    n_eff = float(np.clip(n ** 2 / np.sum(corr ** 2), 1, n))
    f2 = cscv["prob_oos_loss"] >= 0.30
    return {
        "pbo_cscv": cscv, "N_eff": n_eff, "n_candidates": n, "roles": dict(roles),
        "constant_candidates": flat[flat].index.tolist(), "F2": f2,
        "plateau": cscv["pbo"] >= 0.50 and not f2,
    }


def _windows(series: dict[str, pd.Series]) -> dict[str, np.ndarray]:
    """分段日期必须唯一且有序，禁止把开发期或独立测试账户混入 U。"""
    if "test" not in series or set(series) - {"history", "test", "forward"}:
        raise ValueError("U 应含连续 test，可追加 history 和 forward")
    result = {}
    previous = None
    for name in ("history", "test", "forward"):
        if name not in series:
            continue
        x = series[name]
        if (not isinstance(x, pd.Series) or x.empty or not x.index.is_unique
                or not x.index.is_monotonic_increasing or x.index.hasnans):
            raise ValueError(f"{name} 须为同一交易日一笔、按日期升序的日收益")
        if previous is not None and x.index[0] <= previous:
            raise ValueError(f"{name} 与此前窗口重叠或顺序错误")
        previous = x.index[-1]
        result[name] = x.to_numpy(dtype=float)
        if not np.isfinite(result[name]).all():
            raise ValueError(f"{name} 有非有限收益")
    return result


def _hac(parts) -> dict:
    """分子为全段实际收益之和，方差按各段中心化，滞后交积不跨窗口。"""
    n = sum(len(x) for x in parts)
    lags = floor(4 * (n / 100) ** (2 / 9))
    total = 0.0
    variance = 0.0
    for x in parts:
        total += float(x.sum())
        u = x - x.mean()
        variance += float(u @ u)
        for j in range(1, min(lags + 1, len(x))):
            variance += 2 * (1 - j / (lags + 1)) * float(u[j:] @ u[:-j])
    se = sqrt(max(0.0, variance)) / n
    return {"n_obs": n, "lags": lags, "mean": total / n, "se": se,
            "t": total / (n * se) if se > 1e-14 else None}


def _grade(t: float, dsr: float, mechanism: bool) -> str:
    if t >= 1.65 and dsr >= .95:
        return "E3"
    if mechanism and t >= 1.28 and dsr >= .90:
        return "E2"
    return "E1" if t > 0 else "E0"


def evidence(excess: dict[str, pd.Series], n_test: int, n_eff: float, mechanism: bool = True) -> dict:
    """§7.2 费后下界日超额。评级仅代表统计证据，仍须另审硬闸、预测和红旗。"""
    if not isinstance(n_test, Integral) or isinstance(n_test, bool) or n_test < 1:
        raise ValueError("N_test 为含当前候选的累计正整数")
    if not np.isfinite(n_eff) or n_eff < 1:
        raise ValueError("N_eff 须为不小于 1 的有限数")
    if not isinstance(mechanism, bool):
        raise ValueError("mechanism 须明确登记为布尔值")
    parts = _windows(excess)
    hac = _hac(parts.values())
    segments = {key: _hac([values]) for key, values in parts.items()}
    # 零方差不构成显著性，尤其不能把无法检验的历史段当成未反转。
    if hac["t"] is None or any(segments[k]["t"] is None for k in parts if k != "forward"):
        raise ValueError("U、连续测试或历史段缺少可估计的 HAC 方差，无法评级")
    dsr = compute_deflated_sharpe_ratio(
        np.concatenate(list(parts.values())), max(n_test, n_eff), full_precision=True)
    t_history = segments["history"]["t"] if "history" in segments else None
    windows = {key: {"start": str(excess[key].index[0])[:10], "end": str(excess[key].index[-1])[:10],
                     "n_obs": len(values)} for key, values in parts.items()}
    return {
        "window_U": windows, "N_test": int(n_test), "N_eff": float(n_eff),
        "t_U": hac["t"], "DSR_U": dsr["dsr"], "dsr": dsr,
        "t_history": t_history, "t_test": segments["test"]["t"], "hac_U": hac,
        "hac_segments": segments, "mechanism": mechanism,
        "grade": _grade(hac["t"], dsr["dsr"], mechanism),
        "F3": t_history is not None and t_history < -1.0,
    }


def _cdar(parts) -> np.ndarray:
    """各独立窗口从单位净值起算，合并回撤后取最深 5% 交易日的均值。"""
    drawdowns = []
    for returns in parts:
        nav = np.cumprod(1 + returns, axis=-1)
        peak = np.maximum(1, np.maximum.accumulate(nav, axis=-1))
        drawdowns.append(1 - nav / peak)
    dd = np.concatenate(drawdowns, axis=-1)
    count = ceil(.05 * dd.shape[-1])
    return np.partition(dd, -count, axis=-1)[..., -count:].mean(axis=-1)


def _cdar_probability(x: dict, b: dict, seed: int) -> float:
    """配对平稳自助。每段独立循环取样，平均块长 20 日，两臂复用完全相同的索引。"""
    rng = np.random.default_rng(seed)
    wins = 0
    for _ in range(20):
        sx, sb = [], []
        for key, returns in x.items():
            size = len(returns)
            # 每次重启抽取新的均匀起点，未重启的日子沿上个块向后推进。
            days = np.arange(size)
            restart = rng.random((100, size)) < .05
            starts = np.maximum.accumulate(np.where(restart, days, 0), axis=1)
            origin = np.take_along_axis(rng.integers(size, size=starts.shape), starts, axis=1)
            idx = (origin + days - starts) % size
            sx.append(returns[idx])
            sb.append(b[key][idx])
        wins += int(np.count_nonzero(_cdar(sx) < _cdar(sb)))
    return wins / 2000


def _paired_metric(x: dict, b: dict, metric: str, annualization: float) -> tuple[float, dict]:
    """夏普先做波动匹配，收益和信息比率对照按日收益差计算年化百分点增量。"""
    scale = 1.0
    if metric == "sharpe":
        sd_x = float(np.concatenate(list(x.values())).std(ddof=1))
        sd_b = float(np.concatenate(list(b.values())).std(ddof=1))
        if min(sd_x, sd_b) <= 1e-14:
            raise ValueError("夏普比较需要两臂均有可测波动")
        scale = sd_b / sd_x
    diff = _hac([x[k] * scale - b[k] for k in x])
    point = diff["mean"] * (sqrt(annualization) / sd_b if metric == "sharpe" else annualization)
    return point, diff


def compare(challenger: dict[str, pd.Series], baseline: dict[str, pd.Series],
            metric: str = "annual_excess", *, seed: int = 20261212, annualization: float = 252) -> dict:
    """§7.3 同窗比较，输入两臂的账户日净收益。多个挑战臂用 compare_many 做 Holm 校正。"""
    if metric not in ("annual_excess", "information_ratio", "sharpe", "cdar"):
        raise ValueError("主判据须为 annual_excess、information_ratio、sharpe 或 cdar")
    x, b = _windows(challenger), _windows(baseline)
    if set(x) != set(b) or any(not challenger[k].index.equals(baseline[k].index) for k in x):
        raise ValueError("挑战臂和基线必须逐日配对，不得截短或补齐窗口")
    if len(x["test"]) < 2 or any(np.any(v <= -1) for v in [*x.values(), *b.values()]):
        raise ValueError("账户收益须大于 -100% 且连续测试期至少有两天")
    cx, cb = float(_cdar(x.values())), float(_cdar(b.values()))
    tx, tb = {"test": x["test"]}, {"test": b["test"]}
    # 方向门针对 Test 的统计量。CDaR 概率换算成相同单侧标准正态刻度。
    if metric == "cdar":
        statistic = _cdar_probability(x, b, seed)
        test_stat = statistic if len(x) == 1 else _cdar_probability(tx, tb, seed)
        p = 1 - statistic
        point = cx - cb
        minimum = -.01
        meets = statistic >= .90 and point <= minimum and test_stat > NormalDist().cdf(-1)
        reject = statistic <= .10
        extra = {"seed": seed, "draws": 2000, "mean_block": 20}
    else:
        point, hac = _paired_metric(x, b, metric, annualization)
        _, test_hac = _paired_metric(tx, tb, metric, annualization)
        statistic, test_stat = hac["t"], test_hac["t"]
        p = NormalDist().cdf(-statistic) if statistic is not None else 1.0
        minimum = .10 if metric == "sharpe" else .005
        meets = (statistic is not None and statistic >= 1.28 and point >= minimum
                 and test_stat is not None and test_stat > -1)
        reject = (statistic is not None and statistic <= -1.28) or cx > cb + .03
        extra = {"hac": hac, "test_hac": test_hac}
    return {
        "metric": metric, "point": point, "minimum": minimum,
        "statistic": statistic, "test_statistic": test_stat, "p_one_sided": p,
        "cdar_challenger": cx, "cdar_baseline": cb,
        "decision": "拒绝" if reject else "采纳" if meets else "不确定", **extra,
    }


def compare_many(challengers: dict[str, dict[str, pd.Series]], baseline: dict[str, pd.Series],
                 metric: str = "annual_excess", *, seed: int = 20261212, annualization: float = 252) -> dict:
    """同一登记卡多个挑战者，单侧 p 值做 Holm 逐步校正，保留原始检验和拒绝依据。"""
    result = {key: compare(arm, baseline, metric, seed=seed, annualization=annualization)
              for key, arm in challengers.items()}
    adjusted = 0.0
    for rank, row in enumerate(sorted(result.values(), key=lambda v: v["p_one_sided"])):
        adjusted = min(1.0, max(adjusted, row["p_one_sided"] * (len(result) - rank)))
        row["p_holm"] = adjusted
        if len(result) > 1 and row["decision"] == "采纳" and adjusted > .10:
            row["decision"] = "不确定"
    return result
