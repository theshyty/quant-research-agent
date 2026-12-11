"""将连续全段账户账本压缩为已与注册表对平的逐日、逐月曲线。"""

from __future__ import annotations

import json
from itertools import groupby
from math import isfinite

import numpy as np
import pandas as pd


CURVE_SCHEMA = "v9_strategy_curves_v1"
CURVE_TIERS = ("top10", "top20", "S1", "S4")
BENCHMARKS = ("H00852", "H00300")
NAV_FIELDS = ("nav_lower", "nav_upper", "H00852_nav", "H00300_nav")
DAILY_FIELDS = (*NAV_FIELDS, "equity_exposure")
MONTHLY_FIELDS = (*NAV_FIELDS, "return_lower", "return_upper", "H00852_return", "H00300_return",
                  "excess_h00852_lower", "excess_h00300_lower", "intra_month_dd_lower", "mean_exposure")


def full_windows(spec):
    """曲线只使用相同资金、配置与起点的连续 Full 登记窗。"""
    small = spec["small_account_100w"]
    return {
        **{tier: (small.get(tier) or {}).get("full") for tier in CURVE_TIERS[:2]},
        "S1": spec["metrics"]["full"],
        "S4": spec["metrics"]["stress_50m_2x"],
    }


def _check_metrics(check, reference, label):
    if not reference or reference.get("status", "completed") != "completed":
        raise ValueError(f"{label} 缺少已实测登记的连续 Full 窗口")
    for field in ("cagr_lower", "max_drawdown_lower"):
        delta = check[field] - reference[field]
        if not isfinite(delta) or abs(delta) > .0001 or round(delta * 100, 2) != 0:
            raise ValueError(f"{label} {field} 与登记差 {delta * 100:+.8f}pp")
    if check["st_buys"] != 0 or reference["st_buys"] != 0:
        raise ValueError(f"{label} 主动买 ST 必须为 0")


def build_curve_tier(ledger, benchmarks, reference, *, st_buys, label):
    """账本权益以初始资金归一，基准以登记锚日归一，先验算再压缩。"""
    start, end = (reference[key] for key in ("window_start", "window_end"))
    anchor = reference["anchor_date"]
    daily = ledger.loc[:, ["nav_lower", "nav_upper", "invested_value"]].copy()
    daily.index = daily.index.astype(str)
    if (daily.empty or not daily.index.equals(benchmarks.loc[start:end].index)
            or (daily.index[0], daily.index[-1]) != (start, end)
            or len(daily) != reference.get("valuation_days", len(daily))):
        raise ValueError(f"{label} 逐日账本与登记窗估值日不一致")
    intervals = len(daily) - int(anchor == start)
    if (anchor > start or intervals <= 0 or intervals != reference["annualization_intervals"]
            or (anchor < start and benchmarks.index.get_loc(start) - benchmarks.index.get_loc(anchor) != 1)):
        raise ValueError(f"{label} 登记锚日或年化间隔与逐日账本不一致")

    exposure = daily.pop("invested_value") / daily["nav_upper"]
    daily /= reference["initial_cash_cny"]
    index_nav = benchmarks.loc[daily.index, list(BENCHMARKS)] / benchmarks.loc[anchor, list(BENCHMARKS)]
    daily[["H00852_nav", "H00300_nav"]] = index_nav
    daily["equity_exposure"] = exposure
    if (not np.isfinite(daily.to_numpy()).all() or (daily[list(NAV_FIELDS)] <= 0).any().any()
            or (daily["nav_lower"] > daily["nav_upper"]).any() or not exposure.between(0, 1 + 1e-9).all()):
        raise ValueError(f"{label} 存在无效净值或股票仓位")

    lower = daily["nav_lower"].to_numpy()
    path = lower if anchor == start else np.r_[1.0, lower]
    check = {"cagr_lower": float((path[-1] / path[0]) ** (252 / intervals) - 1),
             "max_drawdown_lower": float((path / np.maximum.accumulate(path) - 1).min()),
             "st_buys": st_buys}
    _check_metrics(check, reference, label)
    check["matches_registry_zero_diff"] = True

    # 月初基数取前一估值日，首期取初始资金和基准锚日。
    monthly = []
    previous = pd.Series(1.0, index=list(NAV_FIELDS))
    for month, sample in daily.groupby(daily.index.str[:7], sort=False):
        closing = sample.iloc[-1][list(NAV_FIELDS)]
        ret = closing / previous - 1
        lower = np.r_[previous["nav_lower"], sample["nav_lower"].to_numpy()]
        row = {**closing.to_dict(), "return_lower": ret["nav_lower"], "return_upper": ret["nav_upper"],
               "H00852_return": ret["H00852_nav"], "H00300_return": ret["H00300_nav"],
               "excess_h00852_lower": ret["nav_lower"] - ret["H00852_nav"],
               "excess_h00300_lower": ret["nav_lower"] - ret["H00300_nav"],
               "intra_month_dd_lower": (lower / np.maximum.accumulate(lower) - 1).min(),
               "mean_exposure": sample["equity_exposure"].mean()}
        monthly.append({"month": month, **{key: round(float(value), 6) for key, value in row.items()}})
        previous = closing
    return {"daily": {"dates": daily.index.tolist(), **daily.round(6).to_dict(orient="list")},
            "monthly": monthly, "check": check}


def load_curve_archive(path, spec):
    """新归档必须与当前的登记窗及校验值一致。历史策略允许沿用月表。"""
    if not path.is_file():
        return {}
    archive = json.loads(path.read_bytes())
    if archive["schema"] != CURVE_SCHEMA or archive["strategy_id"] != spec["strategy_id"] or not archive["tiers"]:
        raise ValueError(f"曲线归档标识无效 {path}")
    references = full_windows(spec)
    for key, tier in archive["tiers"].items():
        label = f"{spec['strategy_id']} {key}"
        check = tier["check"]
        reference = references[key]
        _check_metrics(check, reference, label)
        if check["matches_registry_zero_diff"] is not True:
            raise ValueError(f"{label} 曲线未通过登记数值校验")
        daily = tier["daily"]
        if daily is None:
            # 部分历史实测留有完整月表，子字段保留真实月末日期及月频来源。
            dates = [row["end_date"] for row in tier["monthly"]]
            months = list(pd.period_range(reference["window_start"], reference["window_end"], freq="M").astype(str))
            if ([day[:7] for day in dates] != months or not dates
                    or dates[0] < reference["window_start"] or dates[-1] != reference["window_end"]):
                raise ValueError(f"{label} 历史月末日期与登记窗不一致")
        else:
            dates = daily["dates"]
            if (not dates or dates != sorted(set(dates)) or any(len(daily[field]) != len(dates) for field in DAILY_FIELDS)
                    or (dates[0], dates[-1]) != (reference["window_start"], reference["window_end"])
                    or len(dates) != reference.get("valuation_days", len(dates))):
                raise ValueError(f"{label} 曲线日期或字段长度与登记窗不一致")
            months = [month for month, _ in groupby(day[:7] for day in dates)]
        if (months != [row["month"] for row in tier["monthly"]]
                or any(not set(MONTHLY_FIELDS).issubset(row) for row in tier["monthly"])):
            raise ValueError(f"{label} 曲线归档月份或字段不完整")
    return archive["tiers"]
