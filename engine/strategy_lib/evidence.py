from __future__ import annotations
import re
from datetime import date
from math import isclose, isfinite
from engine.account.concentration import CHECK_WINDOWS, COMPARISON_CONTEXT, concentration_valuation_tier, evaluate_small_account_robustness
from engine.strategy_lib.analytics import ROBUSTNESS_DIMENSIONS


STRATEGY_ID_PATTERN = r"STRAT-[A-Z0-9]+(?:-[A-Z0-9]+)+"


WINDOW_KEYS = ("window_start", "window_end", "account_mode", "initial_cash_cny", "slippage_mult", "st_buys")


def _object(value, required, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name} 必须为对象")
    missing = set(required) - value.keys()
    if missing:
        raise ValueError(f"{name} 缺少字段: {', '.join(sorted(missing))}")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 必须为非空文本")
    return value


def _number(value, name, minimum=None, maximum=None):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"{name} 必须为有限数值")
    if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
        raise ValueError(f"{name} 超出范围: {value}")
    return value


def _count(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} 必须为 ≥{minimum} 的整数")
    return value


def _st_zero(value, name):
    if _count(value, name) != 0:
        raise ValueError(f"{name} 必须为整数 0")


def _day(value, name):
    value = _text(value, name)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"{name} 必须为 ISO 日期 YYYY-MM-DD")
    return value


def _validate_window(record, name, capital, slippage, mode):
    _st_zero(record["st_buys"], f"{name}.st_buys")
    start, end = (_day(record[key], f"{name}.{key}") for key in ("window_start", "window_end"))
    if start > end or record["account_mode"] != mode:
        raise ValueError(f"{name} 日期顺序或账户类型不正确")
    if (_number(record["initial_cash_cny"], f"{name}.initial_cash_cny") != capital or
            _number(record["slippage_mult"], f"{name}.slippage_mult") != slippage):
        raise ValueError(f"{name} 资金或滑点情景不正确")
    if "anchor_date" in record and _day(record["anchor_date"], f"{name}.anchor_date") > start:
        raise ValueError(f"{name} 计息锚不得晚于估值首日")
    if "annualization_intervals" in record:
        _count(record["annualization_intervals"], f"{name}.annualization_intervals", 1)
    if "execution_clock_id" in record:
        _text(record["execution_clock_id"], f"{name}.execution_clock_id")


def _perf_bounds(record, name):
    lower = _number(record["cagr_lower"], f"{name}.cagr_lower", -1.0)
    upper = _number(record["cagr_upper"], f"{name}.cagr_upper", -1.0)
    if lower > upper + 1e-10:
        raise ValueError(f"{name} 年化下界不能高于上界")
    _number(record["max_drawdown_lower"], f"{name}.max_drawdown_lower", -1.0, 0.0)
    _number(record["turnover_ann"], f"{name}.turnover_ann", 0.0)
    _number(record["cost_cny"], f"{name}.cost_cny", 0.0)


def _validate_small(spec):
    evidence = _object(spec["small_account_100w"], ("status", "top10", "top20", "diagnostic_only"), "small_account_100w")
    status = evidence["status"]
    diagnostic = evidence["diagnostic_only"]
    if type(diagnostic) is not bool:
        raise ValueError("small_account_100w.diagnostic_only 必须为布尔值")
    if status == "pending":
        if spec["status"] == "active":
            raise ValueError("active 必须有已完成的 100 万 Top10 / Top20；暂存需显式 --allow-pending")
        if any(evidence.get(key) is not None for key in ("top10", "top20", "robustness")):
            raise ValueError("pending 不得携带未校验的小账户成绩")
        return
    if status != "completed":
        raise ValueError("small_account_100w.status 必须为 pending 或 completed")
    if spec["status"] == "active" and diagnostic:
        raise ValueError("仅供诊断的小账户证据不能晋升 active")
    required = tuple(window for window in CHECK_WINDOWS if spec["metrics"][window] is not None)
    for arm, target in (("top10", 10), ("top20", 20)):
        readings = _object(evidence[arm], required, f"small_account_100w.{arm}")
        if readings.keys() != set(required):
            raise ValueError(f"small_account_100w.{arm} 仅能使用主账户对应的比较窗")
        for window, record in readings.items():
            name = f"small_account_100w.{arm}.{window}"
            _object(record, (*WINDOW_KEYS, "target_count", "valuation_days", "trade_count", "cagr_lower", "cagr_upper",
                             "excess_h00852_lower", "max_drawdown_lower", "sharpe_lower", "turnover_ann", "cost_cny",
                             "avg_holdings", "unquoted_peak_ratio", "days_over_5pct", "days_over_10pct", "valuation_tier",
                             "min_commission_increment_cny", "min_commission_increment_share_of_fees"), name)
            _validate_window(record, name, 1_000_000, 1, spec["metrics"][window]["account_mode"])
            base = spec["metrics"][window]
            if any(key in base and record.get(key) != base[key] for key in COMPARISON_CONTEXT):
                raise ValueError(f"{name} 与主账户日期、年化锚或撮合时钟不一致")
            if _count(record["target_count"], f"{name}.target_count") != target:
                raise ValueError(f"{name} 持股预设不匹配")
            _perf_bounds(record, name)
            _number(record["excess_h00852_lower"], f"{name}.excess_h00852_lower")
            _number(record["avg_holdings"], f"{name}.avg_holdings", 0, target)
            sharpe = record["sharpe_lower"]
            if sharpe is not None or spec["status"] == "active":
                _number(sharpe, f"{name}.sharpe_lower")
            peak = _number(record["unquoted_peak_ratio"], f"{name}.unquoted_peak_ratio", 0, 1)
            days = _count(record["valuation_days"], f"{name}.valuation_days", 1)
            over_5, over_10 = (_count(record[key], f"{name}.{key}") for key in ("days_over_5pct", "days_over_10pct"))
            if (not over_10 <= over_5 <= days or bool(over_10) != (peak > 0.10) or bool(over_5) != (peak > 0.05) or
                    record["valuation_tier"] != concentration_valuation_tier(peak)):
                raise ValueError(f"{name} 未报价峰值、天数或等级不一致")
            count = _count(record["trade_count"], f"{name}.trade_count")
            fee = record["cost_cny"]
            inc, share = (record[key] for key in ("min_commission_increment_cny", "min_commission_increment_share_of_fees"))
            if count == 0:
                if any((fee, record["turnover_ann"])) or inc is not None or share is not None or spec["status"] == "active":
                    raise ValueError(f"{name} 零成交不能声称费用增量、费比或 active 实测可比性")
            elif (fee <= 0 or record["turnover_ann"] <= 0 or
                  not isclose(_number(inc, f"{name}.min_commission_increment_cny", 0, min(fee, count * 5)) / fee,
                              _number(share, f"{name}.min_commission_increment_share_of_fees", 0, 1), abs_tol=1e-9)):
                raise ValueError(f"{name} 最低佣金增量或总费用分母不一致")
    expected = evaluate_small_account_robustness(spec["metrics"], evidence["top10"], evidence["top20"], diagnostic_only=diagnostic)
    if evidence.get("robustness") != expected:
        raise ValueError("小账户稳健性结论与登记的同窗指标不一致")


def _validate_analytics(analytics, spec):
    sections = ("delisted_audit", "interval_analytics", "stock_pnl_extremes", "robustness_diagnostics")
    _object(analytics, sections, "analytics")
    if analytics.get("strategy_id", spec["strategy_id"]) != spec["strategy_id"]:
        raise ValueError("策略 ID 与分析 JSON 不一致")
    start, end = (spec["metrics"]["full"][key] for key in ("window_start", "window_end"))

    def in_window(value, name):
        day = _day(value, name)
        if not start <= day <= end:
            raise ValueError(f"{name} 超出 S1 Full 估值区间")
        return day

    audit = _object(analytics["delisted_audit"], ("st_buys", "delisted_at_buy_count"), "delisted_audit")
    for field in ("st_buys", "delisted_at_buy_count"):
        _st_zero(audit[field], f"delisted_audit.{field}")
    for stem in ("delisted_during_hold", "eventually_delisted_ever_bought", "sudden_st_held"):
        rows = audit.get(f"{stem}_list")
        if not isinstance(rows, list):
            raise ValueError(f"delisted_audit.{stem}_list 必须为列表")
        for row in rows:
            _object(row, ("sid", "buy_date", "pnl_cny"), stem)
            in_window(row["buy_date"], f"{stem}.buy_date")
            _number(row["pnl_cny"], f"{stem}.pnl_cny")
        if _count(audit.get(f"{stem}_count"), f"{stem}_count") != len({row["sid"] for row in rows}):
            raise ValueError(f"{stem} 去重计数与明细不一致")

    intervals = _object(analytics["interval_analytics"], ("max_drawdown_interval", "max_gain_interval",
                        "best_day", "worst_day", "best_month", "worst_month",
                        "longest_winning_months_streak", "longest_losing_months_streak"), "interval_analytics")
    drawdown = _object(intervals["max_drawdown_interval"], (
        "peak_date", "trough_date", "recovery_date", "drawdown_pct", "decline_trading_days",
        "recovery_trading_days", "total_underwater_days", "H00852_ret_pct", "H00300_ret_pct"), "max_drawdown_interval")
    peak = in_window(drawdown["peak_date"], "drawdown.peak_date")
    trough = in_window(drawdown["trough_date"], "drawdown.trough_date")
    recovery = drawdown["recovery_date"]
    if peak > trough or (recovery is not None and in_window(recovery, "drawdown.recovery_date") < trough):
        raise ValueError("最大回撤区间的峰、谷、修复日次序不合法")
    if (recovery is None) != (drawdown["recovery_trading_days"] is None):
        raise ValueError("回撤修复日期与修复交易日数须同时有值或同时为 null")
    _number(drawdown["drawdown_pct"], "drawdown_pct", -100, 0)
    for key in ("decline_trading_days", "total_underwater_days", "recovery_trading_days"):
        if key != "recovery_trading_days" or recovery is not None:
            _count(drawdown[key], key)
    gain = _object(intervals["max_gain_interval"], (
        "start_date", "end_date", "gain_pct", "duration_trading_days", "H00852_ret_pct", "H00300_ret_pct"), "max_gain_interval")
    if in_window(gain["start_date"], "gain.start_date") >= in_window(gain["end_date"], "gain.end_date"):
        raise ValueError("最大盈利区间的结束日期须晚于起始日期")
    _count(gain["duration_trading_days"], "duration_trading_days", 1)
    _number(gain["gain_pct"], "gain_pct", -100)
    for row in (drawdown, gain):
        for key in ("H00852_ret_pct", "H00300_ret_pct"):
            _number(row[key], key, -100)
    for key in ("best", "worst"):
        day = _object(intervals[f"{key}_day"], ("date", "return_pct"), f"{key}_day")
        in_window(day["date"], f"{key}_day.date")
        _number(day["return_pct"], f"{key}_day.return_pct", -100)
        month = _object(intervals[f"{key}_month"], ("month", "return_pct", "H00852_ret_pct"), f"{key}_month")
        if (not isinstance(month["month"], str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month["month"])
                or not start[:7] <= month["month"] <= end[:7]):
            raise ValueError(f"{key}_month.month 超出 S1 Full 或月份无效")
        for field in ("return_pct", "H00852_ret_pct"):
            _number(month[field], f"{key}_month.{field}", -100)
    for key in ("longest_winning_months_streak", "longest_losing_months_streak"):
        _count(intervals[key], key)

    stocks = _object(analytics["stock_pnl_extremes"], ("unique_stocks_traded", "closed_round_trips", "stock_win_rate",
                     "profit_loss_ratio", "top5_loss_stocks", "top5_gain_stocks", "worst_loss_stock",
                     "best_gain_stock", "worst_single_trade_cycle"), "stock_pnl_extremes")
    _count(stocks["unique_stocks_traded"], "unique_stocks_traded", 1)
    _count(stocks["closed_round_trips"], "closed_round_trips")
    _number(stocks["stock_win_rate"], "stock_win_rate", 0, 1)
    if stocks["profit_loss_ratio"] is not None:
        _number(stocks["profit_loss_ratio"], "profit_loss_ratio", 0)
    for key, first, direction in (("top5_loss_stocks", "worst_loss_stock", 1), ("top5_gain_stocks", "best_gain_stock", -1)):
        entries = stocks[key]
        if not isinstance(entries, list) or len(entries) > 5 or stocks[first] != (entries[0] if entries else None):
            raise ValueError(f"{key} 最多 5 项，榜首须与极值一致，无同方向盈亏时极值须为 null")
        points = []
        for row in entries:
            _object(row, ("sid", "industry", "pnl_cny", "first_buy_date", "last_sale_or_end_date"), key)
            _text(row["sid"], f"{key}.sid")
            points.append(_number(row["pnl_cny"], f"{key}.pnl_cny") * direction)
            if in_window(row["first_buy_date"], "first_buy_date") > in_window(row["last_sale_or_end_date"], "last_sale_or_end_date"):
                raise ValueError(f"{key} 首买日晚于末卖或期末日")
        if points != sorted(points) or any(point >= 0 for point in points) or len({row["sid"] for row in entries}) != len(entries):
            raise ValueError(f"{key} 代码、正负或盈亏排序不合法")
    worst = stocks["worst_single_trade_cycle"]
    if worst is not None:
        _object(worst, ("sid", "buy_date", "exit_date", "pnl_cny"), "worst_single_trade_cycle")
        _text(worst["sid"], "worst_single_trade_cycle.sid")
        _number(worst["pnl_cny"], "worst_single_trade_cycle.pnl_cny")
        if in_window(worst["buy_date"], "buy_date") > in_window(worst["exit_date"], "exit_date"):
            raise ValueError("最差波段的买卖日期顺序无效")

    robust = _object(analytics["robustness_diagnostics"], ("yearly_breakdown", "regime_stress_breakdown",
                     "positive_return_years", "positive_excess_years", "monthly_stability",
                     "market_coupling_and_convexity", "capital_tier_robustness", "robustness_scorecard"), "robustness")
    monthly = _object(robust["monthly_stability"], ("absolute_win_rate", "excess_win_rate_h00852",
                      "excess_win_rate_h00300"), "monthly_stability")
    for field in ("absolute_win_rate", "excess_win_rate_h00852", "excess_win_rate_h00300"):
        _number(monthly[field], f"monthly_stability.{field}", 0, 1)
    years = _object(robust["yearly_breakdown"], (), "yearly_breakdown")
    window_years = {str(year) for year in range(int(start[:4]), int(end[:4]) + 1)}
    if not years or years.keys() - window_years or (spec["status"] == "active" and years.keys() != window_years):
        raise ValueError("yearly_breakdown 必须覆盖 S1 Full 各估值年份")
    regimes = _object(robust["regime_stress_breakdown"], (), "regime_stress_breakdown")
    for is_yearly, periods in ((True, years), (False, regimes)):
        for label, row in periods.items():
            _object(row, ("start_date", "end_date", "return_pct", "h00852_pct", "excess_pct",
                          "sharpe", "max_dd_pct", "win_month_rate"), label)
            first, last = (in_window(row[key], label) for key in ("start_date", "end_date"))
            if first > last or (is_yearly and (first[:4], last[:4]) != (label, label)):
                raise ValueError(f"{label} 分窗日期顺序无效")
            for key in ("return_pct", "h00852_pct", "excess_pct"):
                _number(row[key], f"{label}.{key}")
            _number(row["max_dd_pct"], f"{label}.max_dd_pct", -100, 0)
            if row["sharpe"] is not None:
                _number(row["sharpe"], f"{label}.sharpe")
            if row["win_month_rate"] is not None:
                _number(row["win_month_rate"], f"{label}.win_month_rate", 0, 1)
    card = _object(robust["robustness_scorecard"], ("total", "passed_count", "items"), "robustness_scorecard")
    if not isinstance(card["items"], list) or len(card["items"]) != len(ROBUSTNESS_DIMENSIONS):
        raise ValueError("稳健性体检须有 5 个维度")
    dimensions = set()
    for item in card["items"]:
        _object(item, ("dimension", "criterion", "observed", "passed"), "robustness_scorecard.items")
        dimensions.add(_text(item["dimension"], "robustness_scorecard.dimension"))
        _text(item["criterion"], "robustness_scorecard.criterion")
        if item["passed"] is not None and type(item["passed"]) is not bool:
            raise ValueError("robustness_scorecard.passed 必须为布尔值或 null")
    if (dimensions != set(ROBUSTNESS_DIMENSIONS) or _count(card["total"], "robustness_scorecard.total") != len(dimensions)
            or _count(card["passed_count"], "robustness_scorecard.passed_count") != sum(item["passed"] is True for item in card["items"])):
        raise ValueError("稳健性体检通过计数或维度数量无效")
    if "correlation_audit" in analytics:
        peer_keys = ("max_raw_corr_in_bank", "max_alpha_corr_in_bank")
        correlation = _object(analytics["correlation_audit"], peer_keys, "correlation_audit")
        for key in peer_keys:
            item = _object(correlation[key], ("value", "strategy_id"), key)
            if item["value"] is not None:
                _number(item["value"], f"{key}.value", -1, 1)
                peer = _text(item["strategy_id"], f"{key}.strategy_id")
                if peer == spec["strategy_id"] or not re.fullmatch(STRATEGY_ID_PATTERN, peer):
                    raise ValueError(f"{key} 的同库策略 ID 无效")
            elif item["strategy_id"] is not None:
                raise ValueError(f"{key} 相关性缺失时同库策略 ID 须为 null")
    if "overfitting_audit" in analytics and analytics["overfitting_audit"] is not None:
        ov = _object(analytics["overfitting_audit"], (), "overfitting_audit")
        if ov.get("pbo_cscv") is not None:
            pbo_obj = _object(ov["pbo_cscv"], ("pbo", "n_blocks", "n_trials", "prob_oos_loss"), "overfitting_audit.pbo_cscv")
            _number(pbo_obj["pbo"], "pbo_cscv.pbo", 0, 1)
            _number(pbo_obj["prob_oos_loss"], "pbo_cscv.prob_oos_loss", 0, 1)
            _count(pbo_obj["n_blocks"], "pbo_cscv.n_blocks", 4)
            _count(pbo_obj["n_trials"], "pbo_cscv.n_trials", 2)
        if ov.get("dsr") is not None:
            dsr_obj = _object(ov["dsr"], ("dsr", "n_trials"), "overfitting_audit.dsr")
            _number(dsr_obj["dsr"], "dsr.dsr", 0, 1)
            _count(dsr_obj["n_trials"], "dsr.n_trials", 1)
        if ov.get("historical_oos_2016_2020") is not None:
            hist = _object(ov["historical_oos_2016_2020"], ("window_start", "window_end", "cagr_lower", "max_drawdown_lower"), "overfitting_audit.historical_oos_2016_2020")
            if _day(hist["window_start"], "hist.window_start") > _day(hist["window_end"], "hist.window_end"):
                raise ValueError("historical_oos_2016_2020 日期顺序无效")
            _number(hist["cagr_lower"], "hist.cagr_lower", -1.0)
            _number(hist["max_drawdown_lower"], "hist.max_drawdown_lower", -1.0, 0.0)
