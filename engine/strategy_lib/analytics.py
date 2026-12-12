from __future__ import annotations
from itertools import groupby
from math import isfinite
import numpy as np
import pandas as pd
from engine.account.concentration import CHECK_WINDOWS, MAX_DRAWDOWN_WIDEN, MAX_SHARPE_DROP, MIN_ANNUAL_RETENTION
from engine.strategy_lib.curves import BENCHMARKS, full_windows


ROBUSTNESS_DIMENSIONS = (
    "年度正超额稳定性", "月度超额胜率", "样本外盲测延续性", "大容量5,000万抗压性", "100万小账户稳健性",
)


def verify_s1_nav(daily, archived, reference):
    """逐日对齐六位小数归档，另核双界终值、年化、最大回撤的百分点误差。"""
    dates = archived["daily"]["dates"]
    if not dates or list(daily.index) != dates or len(dates) != reference.get("valuation_days", len(dates)):
        raise ValueError("S1 账本与库内曲线日期不同")
    intervals, capital = reference["annualization_intervals"], reference["initial_cash_cny"]
    if not (isfinite(intervals) and intervals > 0 and isfinite(capital) and capital > 0):
        raise ValueError("S1 年化间隔与初始资金须为正有限数")
    errors, differences = {}, {}
    for bound in ("lower", "upper"):
        field = f"nav_{bound}"
        full = daily[field].to_numpy(dtype=float) / capital
        stored = np.asarray(archived["daily"][field], dtype=float)
        # 先核对形状再相减，避免长度为一的曲线被广播成完整序列。
        if any(x.shape != (len(dates),) or not np.isfinite(x).all() or (x <= 0).any() for x in (full, stored)):
            raise ValueError(f"S1 {field} 需为与估值日等长的一维正有限净值序列")
        differences[field] = float(np.max(np.abs(full - stored)))
        if differences[field] > 0.50001e-6:
            raise ValueError(f"S1 {field} 偏离库内逐日归档：{differences[field]:g}")
        if reference["anchor_date"] < dates[0]:
            full, stored = np.r_[1.0, full], np.r_[1.0, stored]
        exponent = 252 / intervals
        cagr, archive_cagr = ((x[-1] / x[0]) ** exponent - 1 for x in (full, stored))
        dd, archive_dd = ((x / np.maximum.accumulate(x) - 1).min() for x in (full, stored))
        errors.update({
            f"terminal_{bound}": float(100 * (full[-1] - stored[-1])),
            f"cagr_{bound}": float(100 * (cagr - archive_cagr)),
            f"max_drawdown_{bound}": float(100 * (dd - archive_dd)),
            f"registered_cagr_{bound}": float(100 * (cagr - reference[f"cagr_{bound}"])),
        })
        key = f"max_drawdown_{bound}"
        if reference.get(key) is not None:
            errors[f"registered_{key}"] = float(100 * (dd - reference[key]))
    if any(not isfinite(error) or abs(error) >= .01 for error in errors.values()):
        raise ValueError(f"S1 与库内实测偏差达到 0.01 个百分点：{errors}")
    return {
        "valuation_days": len(dates), "terminal_nav_lower_cny": float(daily["nav_lower"].iloc[-1]),
        "terminal_nav_upper_cny": float(daily["nav_upper"].iloc[-1]),
        "max_abs_normalized_daily_difference": differences, "errors_pp": errors,
    }


def _benchmark_returns(benchmarks, start, end):
    values = benchmarks.loc[end, list(BENCHMARKS)] / benchmarks.loc[start, list(BENCHMARKS)] - 1
    return {f"{code}_ret_pct": float(100 * values[code]) for code in BENCHMARKS}


def _winning_streaks(returns):
    runs = [(sign, sum(1 for _ in run)) for sign, run in groupby(np.sign(returns))]
    return {
        "longest_winning_months_streak": max((length for sign, length in runs if sign == 1), default=0),
        "longest_losing_months_streak": max((length for sign, length in runs if sign == -1), default=0),
    }


def interval_analytics(nav, benchmarks, returns, monthly):
    """峰谷与修复以 S1 下界估值日定位，水下日只计低于前高的交易日。"""
    days, path = nav.index, nav.to_numpy()
    drawdowns = path / np.maximum.accumulate(path) - 1
    trough = int(drawdowns.argmin())
    peak = int(np.flatnonzero(path[:trough + 1] == path[:trough + 1].max())[-1])
    hits = np.flatnonzero(path[trough:] >= path[peak])
    recovery = trough + int(hits[0]) if hits.size else None
    end_underwater = recovery if recovery is not None else len(path)
    drawdown = {
        "peak_date": str(days[peak]), "trough_date": str(days[trough]),
        "recovery_date": str(days[recovery]) if recovery is not None else None,
        "drawdown_pct": float(100 * drawdowns[trough]), "decline_trading_days": trough - peak,
        "recovery_trading_days": recovery - trough if recovery is not None else None,
        "total_underwater_days": max(0, end_underwater - peak - 1),
        **_benchmark_returns(benchmarks, days[peak], days[trough]),
    }

    # 对每个候选峰找严格在其之前的最低净值。并列时保留最早出现的最大涨幅。
    valley, start, end = 0, 0, 1
    gain = -np.inf
    for i in range(1, len(path)):
        change = path[i] / path[valley] - 1
        if change > gain:
            start, end, gain = valley, i, change
        if path[i] < path[valley]:
            valley = i
    max_gain = {
        "start_date": str(days[start]), "end_date": str(days[end]),
        "gain_pct": float(100 * gain), "duration_trading_days": end - start,
        **_benchmark_returns(benchmarks, days[start], days[end]),
    }
    result = {"max_drawdown_interval": drawdown, "max_gain_interval": max_gain}
    for tag, choose in (("best", "idxmax"), ("worst", "idxmin")):
        day = getattr(returns["strategy"], choose)()
        month = getattr(monthly["strategy"], choose)()
        result[f"{tag}_day"] = {"date": str(day), "return_pct": float(100 * returns.at[day, "strategy"])}
        result[f"{tag}_month"] = {
            "month": str(month), "return_pct": float(100 * monthly.at[month, "strategy"]),
            "H00852_ret_pct": float(100 * monthly.at[month, "H00852"]),
        }
    return {**result, **_winning_streaks(monthly["strategy"])}


def _nav_panel(nav, benchmarks, reference):
    anchor = reference["anchor_date"]
    if anchor < nav.index[0]:
        nav = pd.concat([pd.Series({anchor: reference["initial_cash_cny"]}), nav])
    return benchmarks.loc[nav.index, list(BENCHMARKS)].assign(strategy=nav)


def _period_stats(levels, start, end):
    sample = levels.loc[start:end]
    before = levels.loc[:sample.index[0]].iloc[-2:-1]
    path = pd.concat([before, sample])
    returns = path.pct_change(fill_method=None).iloc[1:]
    vol = returns["strategy"].std()
    month_returns = (1 + returns["strategy"]).groupby(returns.index.str[:7]).prod() - 1
    total = path.iloc[-1] / path.iloc[0] - 1
    return {
        "start_date": str(sample.index[0]), "end_date": str(sample.index[-1]), "return_days": len(returns),
        "return_pct": float(100 * total["strategy"]), "h00852_pct": float(100 * total["H00852"]),
        "h00300_pct": float(100 * total["H00300"]), "excess_pct": float(100 * (total["strategy"] - total["H00852"])),
        "sharpe": float(returns["strategy"].mean() / vol * np.sqrt(252)) if isfinite(vol) and vol > 0 else None,
        "max_dd_pct": float(100 * (path["strategy"] / path["strategy"].cummax() - 1).min()),
        "win_month_rate": float((month_returns > 0).mean()) if len(month_returns) else None,
    }


def _coupling(returns):
    def beta(sample, code):
        variance = sample[code].var()
        return float(sample["strategy"].cov(sample[code]) / variance) if isfinite(variance) and variance > 0 else None

    up = beta(returns.loc[returns["H00852"] > 0], "H00852")
    down = beta(returns.loc[returns["H00852"] < 0], "H00852")
    result = {"upside_beta_1000": up, "downside_beta_1000": down,
              "convexity_ratio": up / down if up is not None and down is not None and down != 0 else None}
    for code, label in zip(BENCHMARKS, ("1000", "300"), strict=True):
        correlation = returns["strategy"].corr(returns[code])
        result.update({f"r{label}": float(correlation) if isfinite(correlation) else None, f"b{label}": beta(returns, code)})
    return result


def capacity_and_scorecard(spec, years, monthly):
    """复用登记的四档实测，为五项稳健性指标分别给出诊断。"""
    main = spec["metrics"]["full"]
    comparison = spec["small_account_100w"]["robustness"]
    tiers = {}
    for name, row in full_windows(spec).items():
        if not row or row.get("status", "completed") != "completed":
            tiers[name] = None
            continue
        annual = row["cagr_lower"]
        tiers[name] = {
            "annualized_return_pct": annual * 100, "sharpe": row["sharpe_lower"],
            "max_drawdown_pct": row["max_drawdown_lower"] * 100,
            "annual_retention_pct": 100 * annual / main["cagr_lower"] if main["cagr_lower"] > 0 else None,
        }
        if name in ("top10", "top20"):
            tiers[name]["window_verdicts"] = {window: value["verdict"]
                for window, value in comparison[name]["windows"].items() if window in CHECK_WINDOWS}
    stress = spec["metrics"]["stress_50m_2x"]
    stress_result = None
    stress_comment = "五千万元压测尚无实测判定。"
    if tiers["S4"] is not None:
        retention = tiers["S4"]["annual_retention_pct"]
        sharpe_drop = main["sharpe_lower"] - stress["sharpe_lower"]
        dd_widen = main["max_drawdown_lower"] - stress["max_drawdown_lower"]
        peak = stress.get("unquoted_peak_ratio")
        limits = {
            "年化保留率低于 70%": None if retention is None else retention < 100 * MIN_ANNUAL_RETENTION,
            "夏普降幅超过 0.25": sharpe_drop > MAX_SHARPE_DROP + 1e-12,
            "回撤加深超过 5pp": dd_widen > MAX_DRAWDOWN_WIDEN + 1e-12,
            "未报价峰值超过 5%": None if peak is None else peak > .05,
            "主动买入 ST": stress["st_buys"] != 0,
        }
        failed = [reason for reason, value in limits.items() if value is True]
        stress_result = False if failed else None if None in limits.values() else True
        stress_comment = ("五千万元压测通过。" if stress_result else
                          f"五千万元压测未达标项为{'、'.join(failed)}。" if failed else "五千万元压测缺少门槛所需证据。")
        tiers["S4"].update(sharpe_drop=sharpe_drop, drawdown_widen_pp=100 * dd_widen,
                           unquoted_peak_pct=100 * peak if peak is not None else None, st_buys=stress["st_buys"],
                           passed=stress_result, failed_conditions=failed)

    excess_years = sum(y["excess_pct"] > 0 for y in years.values())
    monthly_rate = monthly["excess_win_rate_h00852"]
    tests = {k: {"annualized_return_pct": spec["metrics"][k]["cagr_lower"] * 100,
                 "annualized_excess_pp": spec["metrics"][k]["excess_h00852_lower"] * 100,
                 "start_date": spec["metrics"][k]["window_start"], "end_date": spec["metrics"][k]["window_end"]}
             for k in ("test_cont", "test_standalone") if spec["metrics"].get(k)}
    blind_pass = bool(tests) and all(min(test["annualized_return_pct"], test["annualized_excess_pp"]) > 0
                                     for test in tests.values())
    small_pass = comparison["verdict"] == "both_robust"
    checks = [
        (f"{excess_years}/{len(years)}", "过半年份跑赢中证1000", excess_years > len(years) / 2),
        (monthly_rate, "跑赢中证1000的月份占比 > 50%", monthly_rate > .5),
        (tests, "策略各登记 Test 窗下界年化及中证1000年化超额均 > 0", blind_pass),
        (tiers["S4"], "年化保留率 ≥ 70%，夏普降幅 ≤ 0.25，回撤扩大 ≤ 5pp，未报价峰值 ≤ 5%，ST 买入为 0", stress_result),
        (comparison["verdict"], "Top10 与 Top20 在各登记窗口均通过 §4.4", small_pass),
    ]
    items = [{"dimension": label, "observed": value, "criterion": criterion, "passed": passed}
             for label, (value, criterion, passed) in zip(ROBUSTNESS_DIMENSIONS, checks, strict=True)]
    items[-1]["account_evidence"] = {tier: comparison[tier] for tier in ("top10", "top20")}
    tiers["assessment"] = {
        "small_account_verdict": comparison["verdict"], "stress_passed": stress_result,
        "comment": ("两档百万元均通过各登记窗口门槛。" if small_pass else "两档百万元未同时通过各登记窗口门槛。")
                   + stress_comment,
    }
    return tiers, {"passed_count": sum(item["passed"] is True for item in items), "total": len(items), "items": items}


def bank_correlations(navs, benchmark):
    """对共同有效收益日做 Pearson 相关。纯 Alpha 是含截距单因子 OLS 残差。"""
    ids = list(navs)
    if not ids:
        return {"strategy_ids": [], "common_days": 0, "start_date": None, "end_date": None, "benchmark": "H00852",
                "raw": [], "alpha": []}
    simple_returns = {sid: nav.reindex(benchmark.index).pct_change(fill_method=None) for sid, nav in navs.items()}
    aligned = pd.concat([*simple_returns.values(), benchmark.pct_change(fill_method=None)], axis=1).dropna()
    aligned.columns = [*ids, "benchmark"]
    common = {"strategy_ids": ids, "common_days": len(aligned),
              "start_date": str(aligned.index[0]) if len(aligned) else None,
              "end_date": str(aligned.index[-1]) if len(aligned) else None, "benchmark": "H00852"}
    if len(aligned) < 3:
        return {**common, "raw": [[None for _ in ids] for _ in ids], "alpha": [[None for _ in ids] for _ in ids]}
    r = aligned[ids]
    market = aligned["benchmark"] - aligned["benchmark"].mean()
    denominator = market.dot(market)
    centered = r - r.mean()
    alpha = centered - np.outer(market, market.dot(centered) / denominator) if denominator > 0 else centered * np.nan
    alpha.loc[:, alpha.std() <= 1e-14] = np.nan

    def matrix(frame):
        return [[float(value) if isfinite(value) else None for value in row] for row in frame.corr().to_numpy()]

    return {**common, "raw": matrix(r), "alpha": matrix(alpha)}


def max_bank_correlations(matrix, strategy_id):
    ids = matrix["strategy_ids"]
    result = {}
    for name in ("raw", "alpha"):
        row = matrix[name][ids.index(strategy_id)] if strategy_id in ids else []
        peers = [(value, sid) for sid, value in zip(ids, row) if sid != strategy_id and value is not None]
        value, peer = max(peers, key=lambda entry: entry[0], default=(None, None))
        result[f"max_{name}_corr_in_bank"] = {"value": value, "strategy_id": peer}
    return result
