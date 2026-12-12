"""账户时钟、可卖数量和归档核对的合成反例。"""
import numpy as np
import pandas as pd
import pytest

from engine.account.concentration import build_small_account_config
from engine.account.guards import assert_no_st_buys
from engine.account.ledger import COST_FIELDS, reconstruct_positions
from engine.account.simulator import AccountConfig, run_daily_backtest
from engine.strategy_lib.analytics import verify_s1_nav


def _market(n):
    days = pd.bdate_range("2025-01-02", periods=n).strftime("%Y-%m-%d")
    panel = {key: pd.DataFrame(value, index=days, columns=["AAA"]) for key, value in {
        "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.0, "total_turnover": 20_000_000.0,
        "is_st": False, "eligible": True, "traded": True, "limit_up": 11.0, "limit_down": 9.0,
    }.items()}
    return panel, pd.Series(100.0, index=days)


def _one_trade(panel, benchmark, first=1, config=None):
    start = panel["open"].index[first]
    config = config or AccountConfig.pure_alpha(initial_cash=1_000_000, execution_clock="open")
    return run_daily_backtest(
        panel, benchmark, lambda ctx: {"AAA": .05} if ctx["trade_date"] == start else {},
        config, first_trade_date=start,
    )


@pytest.mark.parametrize("field,new_value", [("close", 1.99), ("total_turnover", 1_000_000.0)])
def test_open_orders_ignore_later_close_and_daily_turnover(field, new_value):
    panel, benchmark = _market(11)
    for key, value in {"open": 2.0, "high": 2.1, "low": 1.9, "close": 2.01,
                       "limit_up": 2.2, "limit_down": 1.8}.items():
        panel[key].iloc[:, 0] = value
    config, _ = build_small_account_config("Small100W_Top10")
    original = _one_trade(panel, benchmark, 10, config)["orders_df"]
    panel[field].iat[-1, 0] = new_value
    assert original["side"].tolist() == ["BUY"]
    pd.testing.assert_frame_equal(original, _one_trade(panel, benchmark, 10, config)["orders_df"])


@pytest.mark.parametrize("field,day", [("is_st", 0), ("is_st", 1), ("eligible", 1)])
def test_hard_buy_status_on_both_dates(field, day):
    panel, benchmark = _market(2)
    panel[field].iat[day, 0] = field == "is_st"
    assert _one_trade(panel, benchmark)["orders_df"].empty


@pytest.mark.parametrize("side,day,limit", [("BUY", 1, 11.0), ("SELL", 2, 9.0)])
def test_intraday_reopening_cannot_prove_an_opening_fill(side, day, limit):
    panel, benchmark = _market(3)
    panel["open"].iat[day, 0] = limit
    panel["high" if side == "BUY" else "low"].iat[day, 0] = limit
    orders = _one_trade(panel, benchmark)["orders_df"]
    if side == "BUY":
        assert orders.empty
    else:
        assert orders["side"].tolist() == ["BUY"]


def test_missing_open_does_not_invent_sale_or_fund_earlier_orders():
    panel, benchmark = _market(3)
    for frame in panel.values():
        frame["BBB"] = frame["AAA"]
    panel["total_turnover"].iloc[:, :] = 200_000_000.0
    panel["open"].iat[2, 0] = np.nan
    config = AccountConfig.pure_alpha(initial_cash=300_000, execution_clock="open")
    result = run_daily_backtest(
        panel, benchmark, lambda ctx: {"AAA" if ctx["signal_date"] == benchmark.index[0] else "BBB": .98},
        config,
    )
    fills = result["orders_df"]
    assert list(zip(fills["sid"], fills["side"])) == [("AAA", "BUY")]
    assert fills["execution_clock"].tolist() == ["open"]
    assert result["nav_df"]["n_positions"].iloc[-1] == 1
    assert result["unfilled_df"]["reason"].tolist() == ["missing_open_price"]


def test_forced_sale_stays_pending_after_opening_limit_even_if_close_recovers():
    panel, benchmark = _market(3)
    panel["is_st"].iat[2, 0] = True
    panel["open"].iat[2, 0] = panel["low"].iat[2, 0] = 9.0
    result = _one_trade(panel, benchmark)
    assert result["orders_df"]["reason"].tolist() == ["SIGNAL_BUY"]
    assert result["unfilled_df"]["reason"].tolist() == ["limit_down"]
    assert result["unfilled_df"]["forced_exit"].all()
    assert result["pending_st_exits"] == ["AAA"]


def test_forced_sale_stays_pending_until_first_tradable_session():
    panel, benchmark = _market(5)
    # 戴帽后连续两天不能卖，恢复交易前标志已解除，仍须执行此前未完成的强平。
    panel["is_st"].iat[2, 0] = True
    panel["traded"].iloc[2:4, 0] = False
    config = AccountConfig.pure_alpha(initial_cash=1_000_000, execution_clock="open")
    result = run_daily_backtest(panel, benchmark, lambda _: {"AAA": .05}, config)
    fills = result["orders_df"]
    assert fills["reason"].tolist() == ["SIGNAL_BUY", "ST_FORCE_EXIT"]
    assert fills["trade_date"].iloc[-1] == benchmark.index[4]


def test_missing_vwap_is_an_unfilled_order_without_open_proxy():
    panel, benchmark = _market(2)
    config = AccountConfig.pure_alpha(initial_cash=1_000_000)
    result = _one_trade(panel, benchmark, config=config)
    assert result["orders_df"].empty
    assert result["unfilled_df"]["reason"].tolist() == ["missing_vwap_price"]


@pytest.mark.parametrize("missing", ["numeric", "mask", "absent"])
def test_unknown_limit_is_preserved_as_unfilled(missing):
    panel, benchmark = _market(2)
    if missing == "numeric":
        panel["limit_up"].iat[1, 0] = np.nan
    elif missing == "mask":
        panel.pop("limit_up")
        panel["limit_up_hit"] = pd.DataFrame([False, None], index=benchmark.index, columns=["AAA"])
    else:
        panel.pop("limit_up")
    result = _one_trade(panel, benchmark)
    assert result["orders_df"].empty
    assert result["unfilled_df"]["reason"].tolist() == ["missing_limit_up"]


def test_no_history_means_no_proxy_capacity_and_current_day_cannot_supply_it():
    panel, benchmark = _market(2)
    panel["total_turnover"].iat[0, 0] = np.nan
    panel["total_turnover"].iat[1, 0] = 9_000_000_000.0
    result = _one_trade(panel, benchmark)
    assert result["orders_df"].empty
    assert result["unfilled_df"]["reason"].tolist() == ["no_capacity"]
    assert result["capacity_basis"] == "signal_turnover_mean_20d_min1_x0.10"


def test_st_rejection_does_not_renormalize_the_other_target_using_future_state():
    panel, benchmark = _market(2)
    for frame in panel.values():
        frame["BBB"] = frame["AAA"]
    panel["total_turnover"].iloc[:, :] = 1_000_000_000.0
    config = AccountConfig.pure_alpha(initial_cash=1_000_000, execution_clock="open")
    decide = lambda _: {"AAA": .9, "BBB": .9}
    reference = run_daily_backtest(panel, benchmark, decide, config)["orders_df"]
    panel["is_st"].at[benchmark.index[1], "AAA"] = True
    result = run_daily_backtest(panel, benchmark, decide, config)
    assert result["orders_df"].sid.tolist() == ["BBB"]
    assert result["orders_df"].qty.iloc[0] == reference.loc[reference.sid == "BBB", "qty"].iloc[0]
    assert result["unfilled_df"].reason.tolist() == ["st"]


@pytest.mark.parametrize("change", [{"qty": -1}, {"signal_date": "2025-01-03"}, {"symbol": "OTHER"}])
def test_contradictory_buy_evidence_cannot_pass_st_audit(change):
    panel, benchmark = _market(2)
    order = {"side": "BUY", "qty": 100, "sid": "AAA", "signal_date": benchmark.index[0], "trade_date": benchmark.index[1]}
    result = assert_no_st_buys(pd.DataFrame([{**order, **change}]), panel["is_st"])
    assert not result["passed"] and result["unverified_buy_count"] == 1


def test_first_execution_counts_for_return_drawdown_benchmark_and_turnover():
    panel, benchmark = _market(2)
    panel["close"].iat[1, 0] = panel["low"].iat[1, 0] = 9.5
    benchmark.iloc[1] = 99.0
    account = _one_trade(panel, benchmark)
    assert list(account["nav_df"].index) == [benchmark.index[1]]
    fill = account["orders_df"].iloc[0]
    terminal = 1_000_000.0 - fill["fee"] - .5 * fill["qty"]
    expected_cagr = (terminal / 1_000_000.0) ** 252 - 1.0
    for key in ("lower_bound_zero_writeoff", "upper_bound_last_price"):
        metrics = account["valuation"][key]
        assert metrics["cagr"] == pytest.approx(expected_cagr, abs=1e-6)
        assert metrics["max_dd"] == pytest.approx(terminal / 1_000_000.0 - 1, abs=1e-6)
        assert metrics["excess_cagr"] == pytest.approx(expected_cagr - (.99 ** 252 - 1), abs=1e-6)
    assert account["ann_one_way_turnover"] == pytest.approx(252 * fill["notional"] / (2 * terminal), abs=.005)


@pytest.mark.parametrize("force_exit", [False, True])
def test_zero_share_capacity_blocks_both_normal_and_forced_sales(force_exit):
    panel, benchmark = _market(22)
    # 第一天的大成交额滚出 20 日窗口，普通卖单的可成交上限不足一股。
    panel["total_turnover"].iloc[:, 0] = 100.0
    panel["total_turnover"].iat[0, 0] = 1_000_000_000.0
    panel["is_st"].iat[-1, 0] = force_exit
    result = _one_trade(panel, benchmark, first=20)
    assert list(result["orders_df"]["reason"]) == ["SIGNAL_BUY"]
    assert result["unfilled_df"]["reason"].tolist() == ["no_capacity"]
    assert result["pending_st_exits"] == (["AAA"] if force_exit else [])


@pytest.mark.parametrize("gap", ["sid", "signal_date", "trade_date", "missing_signal", "unknown", "nan"])
def test_st_audit_fails_closed_for_unverifiable_buys(gap):
    panel, benchmark = _market(2)
    status = panel["is_st"].astype(float)
    order = {"side": "BUY", "sid": "AAA", "signal_date": benchmark.index[0], "trade_date": benchmark.index[1]}
    if gap == "missing_signal":
        order.pop("signal_date")
    elif gap in ("unknown", "nan"):
        status.iat[1, 0] = -1 if gap == "unknown" else np.nan
    else:
        order[gap] = "absent"
    result = assert_no_st_buys(pd.DataFrame([order]), status)
    assert not result["passed"] and result["unverified_buy_count"] == 1
    assert result["st_buy_count"] == 0
    assert assert_no_st_buys(pd.DataFrame([{**order, "side": "SELL"}]), status)["passed"]


def test_ledger_cannot_sell_today_s_purchase_but_can_sell_yesterday_s():
    panel, benchmark = _market(3)
    dates = benchmark.index
    for key, value in {"listed": True, "delisted": False, "quote_present": True, "suspended": False,
                       "action_blocked": False, "adjustment": 1.0, "industry": "synthetic"}.items():
        panel[key] = pd.DataFrame(value, index=dates, columns=["AAA"])
    daily = pd.DataFrame({"nav_lower": 1000.0, "nav_upper": 1000.0}, index=dates)

    def fill(day, side, qty=10):
        return {"signal_date": dates[day - 1], "trade_date": dates[day], "sid": "AAA", "side": side,
                "qty": qty, "price": 10.0, "notional": 10.0 * qty, "priority": "P2", **dict.fromkeys(COST_FIELDS, 0.0)}

    with pytest.raises(ValueError, match=r"T\+1"):
        reconstruct_positions(daily, pd.DataFrame([fill(1, "BUY"), fill(1, "SELL")]), panel, 1000)
    with pytest.raises(ValueError, match=r"T\+1"):
        reconstruct_positions(daily, pd.DataFrame([fill(1, "BUY"), fill(2, "BUY"), fill(2, "SELL", 6),
                                                    fill(2, "SELL", 5)]), panel, 1000)
    cycles, _ = reconstruct_positions(daily, pd.DataFrame([fill(1, "BUY"), fill(2, "SELL"), fill(2, "BUY")]),
                                      panel, 1000)
    assert [cycle["status"] for cycle in cycles] == ["sold", "open"]


@pytest.mark.parametrize("bad_curve", [[1.0], [1.0, np.nan, 1.0], [[1.0], [1.0], [1.0]], None])
def test_nonfinite_misaligned_or_broadcasted_nav_cannot_pass(bad_curve):
    days = ["2025-01-02", "2025-01-03", "2025-01-06"]
    daily = pd.DataFrame({"nav_lower": 1000.0, "nav_upper": 1000.0}, index=days)
    archive = {"daily": {"dates": days, "nav_lower": [1.0] * 3, "nav_upper": [1.0] * 3}}
    reference = {"initial_cash_cny": 1000, "anchor_date": days[0], "annualization_intervals": 2,
                 "cagr_lower": 0.0, "cagr_upper": 0.0, "max_drawdown_lower": 0.0}
    assert verify_s1_nav(daily, archive, reference)["valuation_days"] == 3
    if bad_curve is None:
        reference["cagr_lower"] = np.nan
    else:
        archive["daily"]["nav_upper"] = bad_curve
    with pytest.raises(ValueError):
        verify_s1_nav(daily, archive, reference)
