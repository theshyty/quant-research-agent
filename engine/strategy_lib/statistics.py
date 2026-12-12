"""日线候选试验、合并样本外证据和同窗对照。输入均为日收益率小数。"""

from __future__ import annotations

from math import ceil, floor, sqrt
from numbers import Integral
from statistics import NormalDist

import numpy as np
import pandas as pd

from ..overfit.diagnostics import _dev_cscv, compute_deflated_sharpe_ratio, compute_pbo_cscv


def trial_audit(returns: pd.DataFrame, roles: dict[str, str], blocks: int = 12) -> dict:
    """v9.2 复算。只对候选臂计算原始收益 CSCV 和收益相关矩阵的有效秩。"""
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

    n_eff, constants = _effective_trials(candidates)
    f2 = cscv["prob_oos_loss"] >= 0.30
    return {
        "pbo_cscv": cscv, "N_eff": n_eff, "n_candidates": len(names), "roles": dict(roles),
        "constant_candidates": constants, "F2": f2,
        "plateau": cscv["pbo"] >= 0.50 and not f2,
    }


def _effective_trials(candidates: pd.DataFrame) -> tuple[float, list]:
    """按收益相关矩阵的有效秩计数，常数列与其余路径视作不相关。"""
    flat = candidates.nunique().eq(1)
    corr = candidates.corr().to_numpy(copy=True)
    corr[flat, :] = 0.0
    corr[:, flat] = 0.0
    np.fill_diagonal(corr, 1.0)
    if not np.isfinite(corr).all():
        raise ValueError("候选臂的收益相关系数不可计算")
    # 对称矩阵的特征值平方和等于所有元素的平方和。
    n = len(candidates.columns)
    n_eff = float(np.clip(n ** 2 / np.sum(corr ** 2), 1, n))
    return n_eff, flat[flat].index.tolist()


def _dev_paths(returns: pd.DataFrame, roles: dict[str, str], benchmark: pd.Series):
    """核对完整的试验列，按账本顺序保留每条完全相同的候选账户路径的首列。"""
    if (not isinstance(returns, pd.DataFrame) or returns.empty or not returns.columns.is_unique
            or not isinstance(roles, dict) or set(roles) != set(returns)
            or any(not isinstance(k, str) or not k.strip() or v not in ("candidate", "baseline", "diagnostic")
                   for k, v in roles.items())
            or ("roles" in returns.attrs and returns.attrs["roles"] != roles)):
        raise ValueError("H6 未通过，试验列与登记角色须一一对应")
    names = [col for col in returns if roles[col] == "candidate"]
    if not names:
        raise ValueError("至少需要一条真实候选，基线与诊断臂不参与选优")
    dates = returns.index
    if (not isinstance(benchmark, pd.Series) or isinstance(dates, pd.MultiIndex) or dates.hasnans
            or not dates.is_unique or not dates.is_monotonic_increasing or not dates.equals(benchmark.index)):
        raise ValueError("Dev 账本与 H00852 必须是完全相同的逐日升序日历")
    candidates = returns[names]
    if any(t.kind not in "iuf" for t in [*candidates.dtypes, benchmark.dtype]):
        raise ValueError("候选与 H00852 必须提供数值日收益")
    raw = candidates.astype(float)
    bench = benchmark.astype(float)
    if (not np.isfinite(raw.to_numpy()).all() or not np.isfinite(bench.to_numpy()).all()
            or (raw <= -1).any().any() or (bench <= -1).any()):
        raise ValueError("候选与 H00852 的每日收益必须完整且有限，并大于 -100%")
    paths, mapping = {}, {}
    for name in names:
        mapping[name] = paths.setdefault(tuple(raw[name]), name)
    unique = raw[list(paths.values())]
    excess = unique.sub(bench, axis=0)
    return unique, excess, mapping


def trial_audit_v93(returns: pd.DataFrame, roles: dict[str, str], benchmark: pd.Series,
                    blocks: int = 12) -> dict:
    """v9.3 正式开发审计。传入费后日收益和同一开发窗的 H00852 日收益。"""
    if not isinstance(blocks, Integral) or blocks not in (12, 16):
        raise ValueError("v9.3 正式 CSCV 仅允许 12 或 16 块")
    raw, excess, mapping = _dev_paths(returns, roles, benchmark)
    cscv = _dev_cscv(raw, excess, int(blocks))
    n_eff, constants = _effective_trials(excess)
    # 以原始次数作精确整数比较，30% 本身触发 F2。
    f2 = 10 * cscv["n_oos_loss"] >= 3 * cscv["n_splits"]
    return {
        "pbo_cscv": cscv, "N_eff": n_eff, "n_candidates": len(mapping), "roles": dict(roles),
        "path_map": mapping, "constant_candidates": constants, "F2": f2,
        "plateau": cscv["pbo"] is not None and cscv["pbo"] >= .50 and not f2,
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
    """夏普先做波动匹配，其余计算年化收益差。旧版信息比率字段也按收益差复现。"""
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


def _paired_windows(challenger, baseline):
    x, b = _windows(challenger), _windows(baseline)
    if set(x) != set(b) or any(not challenger[k].index.equals(baseline[k].index) for k in x):
        raise ValueError("挑战臂和基线必须逐日配对，不得截短或补齐窗口")
    if len(x["test"]) < 2 or any(np.any(v <= -1) for v in [*x.values(), *b.values()]):
        raise ValueError("账户收益须大于 -100% 且连续测试期至少有两天")
    return x, b


def information_ratio_diagnostic(challenger: dict[str, pd.Series], baseline: dict[str, pd.Series],
                                 *, annualization: float = 252) -> dict:
    """同窗日收益差的年化 IR。跟踪误差为零时不报比率，诊断不产生采纳结论。"""
    if not np.isfinite(annualization) or annualization <= 0:
        raise ValueError("年化天数应为正的有限值")
    x, b = _paired_windows(challenger, baseline)
    active = np.concatenate([x[k] - b[k] for k in x])
    mean, sd = float(active.mean()), float(active.std(ddof=1))
    return {
        "n_obs": len(active), "annual_excess": mean * annualization,
        "tracking_error": sd * sqrt(annualization),
        "information_ratio": mean / sd * sqrt(annualization) if sd > 1e-14 else None,
    }


def _check_primary_metric(metric):
    if metric not in ("annual_excess", "sharpe", "cdar"):
        raise ValueError("主判据须为 annual_excess、sharpe 或 cdar，信息比率仅作诊断")


def compare(challenger: dict[str, pd.Series], baseline: dict[str, pd.Series],
            metric: str = "annual_excess", *, seed: int = 20261212, annualization: float = 252) -> dict:
    """v9.3 同窗账户比较。多个挑战臂用 compare_many 做 Holm 校正。"""
    _check_primary_metric(metric)
    return _compare(challenger, baseline, metric, seed, annualization, legacy=False)


def compare_v92(challenger: dict[str, pd.Series], baseline: dict[str, pd.Series],
                metric: str = "annual_excess", *, seed: int = 20261212, annualization: float = 252) -> dict:
    """仅供 v9.2 复现，其 information_ratio 旧字段实为年化收益差。"""
    if metric not in ("annual_excess", "information_ratio", "sharpe", "cdar"):
        raise ValueError("主判据须为 annual_excess、information_ratio、sharpe 或 cdar")
    return _compare(challenger, baseline, metric, seed, annualization, legacy=True)


def _cdar_decision(probability, test_probability, point, minimum):
    """CDaR 越小越好，Test 的方向门使用单侧正态分位对应的严格下限。"""
    if probability <= .10:
        return "拒绝"
    if probability >= .90 and point <= minimum and test_probability > NormalDist().cdf(-1):
        return "采纳"
    return "不确定"


def _compare(challenger, baseline, metric, seed, annualization, *, legacy):
    x, b = _paired_windows(challenger, baseline)
    cx, cb = float(_cdar(x.values())), float(_cdar(b.values()))
    tx, tb = {"test": x["test"]}, {"test": b["test"]}
    # 方向门针对 Test 的统计量。CDaR 概率换算成相同单侧标准正态刻度。
    if metric == "cdar":
        # v9.3 完全相同的两条路径直接作平局，避免严格小于的零次数被当成显著更差。
        test_tie = not legacy and np.array_equal(tx["test"], tb["test"])
        tie = test_tie and all(np.array_equal(x[k], b[k]) for k in x)
        statistic = .5 if tie else _cdar_probability(x, b, seed)
        test_stat = statistic if len(x) == 1 else (.5 if test_tie else _cdar_probability(tx, tb, seed))
        p = 1 - statistic
        point = cx - cb
        minimum = -.01
        decision = _cdar_decision(statistic, test_stat, point, minimum)
        extra = {"seed": seed, "draws": 0 if tie else 2000, "mean_block": 20}
        if not legacy:
            extra.update(exact_tie=tie, test_exact_tie=test_tie)
    else:
        point, hac = _paired_metric(x, b, metric, annualization)
        _, test_hac = _paired_metric(tx, tb, metric, annualization)
        statistic, test_stat = hac["t"], test_hac["t"]
        p = NormalDist().cdf(-statistic) if statistic is not None else 1.0
        minimum = .10 if metric == "sharpe" else .005
        meets = (statistic is not None and statistic >= 1.28 and point >= minimum
                 and test_stat is not None and test_stat > -1)
        reject = (statistic is not None and statistic <= -1.28) or cx > cb + .03
        decision = "拒绝" if reject else "采纳" if meets else "不确定"
        extra = {"hac": hac, "test_hac": test_hac}
    return {
        "metric": metric, "point": point, "minimum": minimum,
        "statistic": statistic, "test_statistic": test_stat, "p_one_sided": p,
        "cdar_challenger": cx, "cdar_baseline": cb,
        "decision": decision, **extra,
    }


def compare_many(challengers: dict[str, dict[str, pd.Series]], baseline: dict[str, pd.Series],
                 metric: str = "annual_excess", *, seed: int = 20261212, annualization: float = 252) -> dict:
    """同一登记卡多个挑战者，单侧 p 值做 Holm 逐步校正，保留原始检验和拒绝依据。"""
    _check_primary_metric(metric)
    return _holm({key: _compare(arm, baseline, metric, seed, annualization, legacy=False)
                  for key, arm in challengers.items()})


def compare_many_v92(challengers: dict[str, dict[str, pd.Series]], baseline: dict[str, pd.Series],
                     metric: str = "annual_excess", *, seed: int = 20261212, annualization: float = 252) -> dict:
    """仅供 v9.2 多挑战臂结果复现。"""
    return _holm({key: compare_v92(arm, baseline, metric, seed=seed, annualization=annualization)
                  for key, arm in challengers.items()})


def _holm(result):
    adjusted = 0.0
    for rank, row in enumerate(sorted(result.values(), key=lambda v: v["p_one_sided"])):
        adjusted = min(1.0, max(adjusted, row["p_one_sided"] * (len(result) - rank)))
        row["p_holm"] = adjusted
        if len(result) > 1 and row["decision"] == "采纳" and adjusted > .10:
            row["decision"] = "不确定"
    return result
