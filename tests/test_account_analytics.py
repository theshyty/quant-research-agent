from statistics import correlation, linear_regression
import numpy as np
import pandas as pd
import pytest
from engine.strategy_lib.analytics import bank_correlations, interval_analytics, max_bank_correlations
from engine.account.ledger import COST_FIELDS, delisted_audit, reconstruct_positions, stock_pnl_extremes


def test_market_residual_correlation_on_common_one_session_returns():
    days = pd.date_range("2025-01-02", periods=8, freq="B").strftime("%Y-%m-%d")
    market = np.array([.01, -.03, .04, -.01, .01, -.04, .02])
    style1 = market * .8 + np.array([.01, -.005, .006, .002, -.012, .02, 0])
    style2 = market * 1.8 + np.array([-.02, -.011, -.01, 0, .012, -.01, .005])

    def nav(returns):
        return pd.Series(np.r_[1, np.cumprod(1 + returns)], index=days)

    matrix = bank_correlations({"A": nav(style1), "B": nav(style2).drop(days[2])}, nav(market))
    sample = [0, 3, 4, 5, 6]  # 缺失估值日及其后一天均不能产生可比单日收益。
    y = np.column_stack([style1[sample], style2[sample]])
    benchmark = market[sample]
    independent = [linear_regression(benchmark, strategy) for strategy in y.T]
    residual = np.column_stack([strategy - (fit.intercept + fit.slope * benchmark)
                                for strategy, fit in zip(y.T, independent, strict=True)])
    assert matrix["raw"][0][1] == pytest.approx(correlation(*y.T))
    assert matrix["alpha"][0][1] == pytest.approx(correlation(*residual.T))
    assert matrix["alpha"][0] == pytest.approx([1, matrix["alpha"][1][0]])
    assert matrix["common_days"] == 5 and matrix["start_date"] == days[1]
    assert max_bank_correlations(matrix, "A")["max_alpha_corr_in_bank"]["strategy_id"] == "B"
    assert bank_correlations({"A": nav(market), "B": nav(style1)}, nav(market))["alpha"][0] == [None, None]


@pytest.mark.parametrize("ending,recovery,underwater", [(13, "2025-04-04", 3), (10, None, 4)])
def test_interval_extremes_keep_preceding_valley_and_count_actual_underwater_days(ending, recovery, underwater):
    days = pd.Index(["2025-01-03", "2025-01-06", "2025-02-04", "2025-03-03", "2025-04-03", "2025-04-04"])
    nav = pd.Series([10, 12, 7, 9, 11, ending], index=days)
    benchmarks = pd.DataFrame({"H00852": [100, 110, 100, 105, 110, 125], "H00300": [90, 102, 100, 101, 105, 120]}, index=days)
    returns = benchmarks.assign(strategy=nav).pct_change().iloc[1:]
    months = (1 + returns).groupby(returns.index.str[:7]).prod() - 1
    observed = interval_analytics(nav, benchmarks, returns, months)
    dd = observed["max_drawdown_interval"]
    assert (dd["peak_date"], dd["trough_date"], dd["recovery_date"]) == (days[1], days[2], recovery)
    assert dd["total_underwater_days"] == underwater
    assert dd["recovery_trading_days"] == (3 if recovery else None)
    assert dd["H00852_ret_pct"] == pytest.approx((100 / 110 - 1) * 100)
    gain = observed["max_gain_interval"]
    assert gain["start_date"] == days[2]
    assert gain["end_date"] == (days[5] if ending == 13 else days[4])
    assert gain["gain_pct"] == pytest.approx((max(ending, 11) / 7 - 1) * 100)
    assert observed["worst_day"]["date"] == days[2]
    assert observed["longest_losing_months_streak"] == 1


def _example_ledger():
    dates = pd.date_range("2025-01-02", periods=6, freq="B").strftime("%Y-%m-%d")
    tickers = ("AAA", "BBB")
    panel = {key: pd.DataFrame(value, index=dates, columns=tickers) for key, value in {
        "close": [[10, 20], [10, 20], [6.5, 19], [6, 19], [6, np.nan], [np.nan, np.nan]],
        "adjustment": [[1, 1], [1, 1], [1.5, 1], [1.5, 1], [1.5, 1], [1.5, 1]],
        "action_blocked": False, "industry": "测试行业",
        "traded": [[True, True]] * 4 + [[True, False], [False, False]],
        "quote_present": [[True, True]] * 4 + [[True, False], [False, False]], "suspended": False,
        "listed": [[True, True]] * 4 + [[True, False], [False, False]],
        "delisted": [[False, False]] * 4 + [[False, True], [True, True]],
        "is_st": [[0, 0]] * 3 + [[1, 0], [1, -1], [-1, -1]],
    }.items()}
    orders = []
    for day, sid, side, qty, price, fee, priority in (
        (1, "AAA", "BUY", 3, 10, 1, "P2"), (1, "BBB", "BUY", 2, 20, 2, "P2"),
        (3, "AAA", "SELL", 1, 6, 1, "P0"), (4, "AAA", "SELL", 3, 6, 1, "P0"),
    ):
        orders.append({"signal_date": dates[day - 1], "trade_date": dates[day], "sid": sid, "side": side,
                       "qty": qty, "price": price, "notional": qty * price, "priority": priority,
                       **dict.fromkeys(COST_FIELDS, fee / len(COST_FIELDS))})
    credit = 10 / 3
    daily = pd.DataFrame({
        "nav_lower": [1000, 997, 991 + credit, 988 + credit, 949 + credit, 949 + credit],
        "nav_upper": [1000, 997, 991 + credit, 988 + credit, 987 + credit, 987 + credit],
        "total_cost": [0, 3, 0, 1, 1, 0],
    }, index=dates)
    return daily, pd.DataFrame(orders), panel


def test_stock_pnl_prices_fees_fractional_actions_and_retirement_timing():
    daily, fills, panel = _example_ledger()
    cycles, checks = reconstruct_positions(daily, fills, panel, 1000)
    stocks = stock_pnl_extremes(cycles, daily, 1000)
    audit = delisted_audit(cycles, panel, checks)
    assert checks["corporate_action_cash_cny"] == pytest.approx(10 / 3)
    assert stocks["closed_round_trips"] == 1
    assert stocks["worst_single_trade_cycle"]["sid"] == "AAA"
    assert stocks["worst_single_trade_cycle"]["pnl_cny"] == pytest.approx(-9 + 10 / 3)
    assert stocks["worst_loss_stock"]["pnl_cny"] == -42
    assert stocks["worst_loss_stock"]["pnl_upper_cny"] == -4
    assert audit["delisted_during_hold_count"] == 1
    assert audit["delisted_during_hold_list"][0]["last_trading_date"] == daily.index[3]
    assert audit["eventually_delisted_ever_bought_count"] == 1
    assert audit["eventually_delisted_ever_bought_list"][0]["sid"] == "AAA"
    st, = audit["sudden_st_held_list"]
    assert (st["first_p0_fill_trading_days"], st["p0_exit_trading_days"]) == (0, 1)


def test_rejects_buy_when_st_on_signal_day_or_when_delisted_on_execution_day():
    daily, fills, panel = _example_ledger()
    sid = "AAA"
    panel["is_st"].at[daily.index[0], sid] = 1
    with pytest.raises(ValueError, match="ST"):
        reconstruct_positions(daily, fills, panel, 1000)
    panel["is_st"].at[daily.index[0], sid] = 0
    panel["delisted"].at[daily.index[1], sid] = True
    with pytest.raises(ValueError, match="退市"):
        reconstruct_positions(daily, fills, panel, 1000)
