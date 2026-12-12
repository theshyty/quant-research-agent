from __future__ import annotations
from dataclasses import dataclass, field
from itertools import groupby
from math import floor, fsum, isfinite
import numpy as np
from engine.account.guards import assert_no_st_buys


COST_FIELDS = ("commission", "stamp_duty", "transfer_fee", "slippage", "impact", "p3_penalty")


AMOUNT_TOL = .005


@dataclass
class _Position:
    sid: str
    industry: str
    buy_date: str
    mark: float
    adjustment: float
    shares: int = 0
    buys: int = 0
    sells: int = 0
    outlay: float = 0.0
    sale_proceeds: float = 0.0
    action_cash: float = 0.0
    st_dates: list[str] = field(default_factory=list)
    last_known_st: int = 0
    delisted: bool = False
    p0_fill_dates: list[str] = field(default_factory=list)
    last_sale_date: str | None = None
    quoted: bool = True


def _cycle(position, end, status, last_sale_priority=None):
    value = position.shares * position.mark
    realized = position.sale_proceeds + position.action_cash - position.outlay
    lower = realized + (value if position.quoted else 0.0)
    upper = realized + value
    return {
        "sid": position.sid, "industry": position.industry, "buy_date": position.buy_date, "end_date": end,
        "exit_date": None if status == "open" else end, "last_sale_date": position.last_sale_date,
        "status": status, "buy_fills": position.buys, "sell_fills": position.sells,
        "invested_cost_cny": position.outlay, "sell_proceeds_cny": position.sale_proceeds,
        "company_action_cash_cny": position.action_cash, "end_shares": position.shares,
        "end_value_lower_cny": value if position.quoted else 0.0, "end_value_upper_cny": value,
        "pnl_cny": lower, "pnl_upper_cny": upper, "return_pct": 100 * lower / position.outlay,
        "return_upper_pct": 100 * upper / position.outlay, "st_transition_dates": list(position.st_dates),
        "delisted_while_held": position.delisted, "p0_fill_dates": list(position.p0_fill_dates),
        "p0_exit_date": end if last_sale_priority == "P0" else None,
    }


def _check_cash(label, date, actual, expected):
    if not isfinite(actual) or not isfinite(expected) or abs(actual - expected) > AMOUNT_TOL:
        raise ValueError(f"{date} {label} 未对平，复核 {actual:.8f}，原账本 {expected:.8f}")


def reconstruct_positions(daily, orders, panel, initial_cash, *, holdings=None):
    """按逐笔费用、优先级和公司行动重放持仓。简化撮合订单不能代替完整账本。"""
    missing = set((*COST_FIELDS, "priority")) - set(orders.columns)
    if missing:
        raise ValueError(f"独立审计需要真实分项费用与优先级，缺少 {sorted(missing)}")
    fills = orders.loc[orders["qty"] > 0].copy()
    if (fills.empty or not fills["side"].isin(["BUY", "SELL"]).all()
            or not fills["trade_date"].isin(daily.index).all()
            or not fills["signal_date"].isin(panel["listed"].index).all()
            or not fills["sid"].isin(panel["listed"].columns).all()):
        raise ValueError("成交账本缺失或存在未对齐行情的成交")
    buy = fills.loc[fills["side"].eq("BUY")]
    if not buy["signal_date"].lt(buy["trade_date"]).all():
        raise ValueError("买入信号与成交顺序不合法")
    numeric = fills[["qty", "price", "notional", *COST_FIELDS]].to_numpy(dtype=float)
    qty, price, notional = numeric[:, :3].T
    if not (np.isfinite(numeric).all() and (numeric[:, 3:] >= 0).all() and (price > 0).all()
            and (qty == qty.astype("int64")).all() and np.allclose(qty * price, notional, atol=1e-7, rtol=1e-12)):
        raise ValueError("成交金额、股数、价格或费用字段无效")
    fills["fee"] = fills[list(COST_FIELDS)].sum(axis=1)
    fills["flow"] = fills["notional"].where(fills["side"].eq("SELL"), -fills["notional"]) - fills["fee"]
    if "net_cash" in fills and not np.allclose(fills["flow"], fills["net_cash"], atol=1e-7, rtol=0):
        raise ValueError("成交净现金流未对平原订单")

    # 先校验 T、T+1 ST 与上市状态，失败时在写入审计结果前停止。
    st = panel["is_st"]
    st_guard = assert_no_st_buys(fills, st)
    if not st_guard["passed"]:
        raise ValueError(f"主动买入触发 ST / 退市整理硬门：{st_guard}")
    bad_listing = {row.sid for row in buy.itertuples(index=False)
                   if any(panel["delisted"].at[d, row.sid] or not panel["listed"].at[d, row.sid]
                          for d in (row.signal_date, row.trade_date))}
    if bad_listing:
        raise ValueError(f"退市或未上市股票出现在买单：{sorted(bad_listing)}")

    # 数组用统一市场日历索引，按原成交顺序处理同日买卖。
    assets = panel["close"].columns
    dates = panel["close"].index
    days = dates.get_indexer(daily.index)
    if (days < 0).any() or (np.diff(days) != 1).any():
        raise ValueError("主账户估值日须与冻结日历连续对齐")
    traded = panel["traded"].to_numpy()
    active = traded & panel["quote_present"].to_numpy() & ~panel["suspended"].to_numpy()
    adjustments = panel["adjustment"].to_numpy()
    prices = panel["close"].to_numpy()
    industries = panel["industry"].to_numpy()
    st_values, delisted = st.to_numpy(), panel["delisted"].to_numpy()
    markable = active & ~panel["action_blocked"].to_numpy() & np.isfinite(adjustments) & (adjustments > 0)
    quoted = markable & np.isfinite(prices) & (prices > 0)
    daily_fills = {day: list(group.itertuples(index=False)) for day, group in fills.groupby("trade_date", sort=False)}
    expected_positions = None if holdings is None else {
        day: {row.sid: row for row in group.itertuples(index=False)} for day, group in holdings.groupby("date")
    }
    if holdings is not None and (holdings.duplicated(["date", "sid"]).any() or not holdings["date"].isin(daily.index).all()):
        raise ValueError("原持仓账本日期或股票键无效")

    positions, cycles = {}, []
    cash, max_equity_diff = initial_cash, 0.0
    for day, (date, valuation) in zip(days, daily.iterrows(), strict=True):
        actions = []
        for asset, position in list(positions.items()):
            if delisted[day, asset]:
                position.delisted = True
            st_state = st_values[day, asset]
            if st_state in (0, 1):
                if st_state == 1 and position.last_known_st == 0:
                    position.st_dates.append(date)
                position.last_known_st = int(st_state)
            if markable[day, asset]:
                adjustment = adjustments[day, asset]
                ratio = adjustment / position.adjustment
                if abs(ratio - 1) > 1e-6:
                    exact = position.shares * ratio
                    position.shares = floor(exact)
                    position.mark /= ratio
                    credit = (exact - position.shares) * position.mark
                    position.action_cash += credit
                    actions.append(credit)
                    if not position.shares:
                        cycles.append(_cycle(positions.pop(asset), date, "company_action"))
                position.adjustment = adjustment

        # T+1 可卖量从公司行动调整后的隔夜持仓取得，当日买入不能增加当日可卖量。
        sellable = {asset: position.shares for asset, position in positions.items()}
        day_orders = daily_fills.get(date, ())
        for order in day_orders:
            asset = assets.get_loc(order.sid)
            position = positions.get(asset)
            if order.side == "BUY":
                if position is None:
                    position = positions[asset] = _Position(
                        order.sid, industries[day, asset] or "未知行业", date, order.price, adjustments[day, asset])
                position.shares += int(order.qty)
                position.outlay -= order.flow
                position.buys += 1
            else:
                if position is None or order.qty > position.shares:
                    raise ValueError(f"{date} {order.sid} 卖出数量超出重建持仓")
                if order.qty > sellable.get(asset, 0):
                    raise ValueError(f"{date} {order.sid} 卖出数量超出 T+1 可卖持仓")
                sellable[asset] -= int(order.qty)
                position.shares -= int(order.qty)
                position.sale_proceeds += order.flow
                position.sells += 1
                position.last_sale_date = date
                if order.priority == "P0":
                    position.p0_fill_dates.append(date)
                if not position.shares:
                    cycles.append(_cycle(positions.pop(asset), date, "sold", order.priority))

        marks, unquoted = [], []
        expected = expected_positions.get(date, {}) if expected_positions is not None else None
        if expected is not None and set(expected) != {position.sid for position in positions.values()}:
            raise ValueError(f"{date} 重建持仓代码集合未对平原账本")
        for asset, position in positions.items():
            position.quoted = bool(quoted[day, asset])
            if position.quoted:
                position.mark = prices[day, asset]
            value = position.shares * position.mark
            marks.append(value)
            if not position.quoted:
                unquoted.append(value)
            if expected is not None:
                row = expected[position.sid]
                if position.shares != row.shares or position.quoted != row.quoted:
                    raise ValueError(f"{date} {position.sid} 股数或可报价状态未对平原账本")
                _check_cash(f"{position.sid} 持仓市值", date, value, row.value)

        action_cash = fsum(actions)
        cash += fsum(order.flow for order in day_orders) + action_cash
        value = fsum(marks)
        account = cash + value
        comparisons = {
            "nav_upper": account, "nav_lower": max(1.0, account - fsum(unquoted)),
            "invested_value": value, "holding_count": len(marks), "company_action_cash": action_cash,
            "total_cost": fsum(order.fee for order in day_orders),
        }
        for key, amount in comparisons.items():
            if key in daily:
                _check_cash(key, date, amount, valuation[key])
        for cost in COST_FIELDS:
            if cost in daily:
                _check_cash(cost, date, fsum(getattr(order, cost) for order in day_orders), valuation[cost])
        if "cash" in daily and "deferred_cash" in daily:
            _check_cash("现金（含递延）", date, cash, valuation["cash"] + valuation["deferred_cash"])
        max_equity_diff = max(max_equity_diff, abs(account - valuation["nav_upper"]))

    end = str(daily.index[-1])
    cycles.extend(_cycle(position, end, "open") for position in positions.values())
    for bound, key in (("lower", "pnl_cny"), ("upper", "pnl_upper_cny")):
        _check_cash(f"{bound} 全期净盈亏", end, fsum(row[key] for row in cycles),
                    daily[f"nav_{bound}"].iloc[-1] - initial_cash)
    return cycles, {
        "fills": len(fills), "buy_fills": len(buy), "max_daily_nav_error_cny": max_equity_diff,
        "fees_cny": {key: float(fills[key].sum()) for key in COST_FIELDS},
        "corporate_action_cash_cny": fsum(cycle["company_action_cash_cny"] for cycle in cycles),
        "st_buys": st_guard["st_buy_count"], "delisted_at_buy_count": len(bad_listing),
    }


def stock_pnl_extremes(cycles, daily, initial_cash):
    """累计排行采用归零下界，同时保存末次可信价估值上界。"""
    by_stock = []
    for sid, rows in groupby(sorted(cycles, key=lambda row: (row["sid"], row["buy_date"])), key=lambda row: row["sid"]):
        sample = list(rows)
        pnl, upper, outlay = (fsum(row[key] for row in sample)
                              for key in ("pnl_cny", "pnl_upper_cny", "invested_cost_cny"))
        by_stock.append({
            "sid": sid, "industry": sample[-1]["industry"],
            "trade_count": sum(row["buy_fills"] + row["sell_fills"] for row in sample),
            "buy_fills": sum(row["buy_fills"] for row in sample),
            "first_buy_date": sample[0]["buy_date"], "last_sale_or_end_date": sample[-1]["end_date"],
            "pnl_cny": pnl, "pnl_upper_cny": upper, "invested_cost_cny": outlay,
            "return_pct": 100 * pnl / outlay, "return_upper_pct": 100 * upper / outlay,
            "initial_nav_impact_pp": 100 * pnl / initial_cash,
            "period_end_nav_impact_pp": 100 * pnl / daily["nav_lower"].iloc[-1],
            "ever_sudden_st": any(row["st_transition_dates"] for row in sample),
            "ever_delisted_while_held": any(row["delisted_while_held"] for row in sample),
        })
    ranked = sorted(by_stock, key=lambda row: (row["pnl_cny"], row["sid"]))
    losses = [row for row in ranked if row["pnl_cny"] < 0]
    gains = [row for row in reversed(ranked) if row["pnl_cny"] > 0]
    closed = [row for row in cycles if row["status"] != "open"]
    worst = min((row for row in closed if row["pnl_cny"] < 0), key=lambda row: row["pnl_cny"], default=None)
    if worst is not None:
        worst = {**worst, "holding_trading_days": int(daily.index.get_loc(worst["exit_date"]) -
                                                     daily.index.get_loc(worst["buy_date"]))}
    ratio = ((fsum(row["pnl_cny"] for row in gains) / len(gains)) /
             (-fsum(row["pnl_cny"] for row in losses) / len(losses))) if gains and losses else None
    return {
        "unique_stocks_traded": len(by_stock), "closed_round_trips": len(closed),
        "stock_win_rate": len(gains) / len(by_stock), "profit_loss_ratio": ratio,
        "worst_loss_stock": losses[0] if losses else None, "top5_loss_stocks": losses[:5],
        "best_gain_stock": gains[0] if gains else None, "top5_gain_stocks": gains[:5], "worst_single_trade_cycle": worst,
    }


def delisted_audit(cycles, panel, checks):
    """退市以冻结市场 delisted 为准，曾买后退市要求当时已全部成交退出。"""
    outcomes, while_held, exited_before, sudden_st = {}, [], [], []
    calendar = panel["delisted"].index
    for row in cycles:
        sid = row["sid"]
        if sid not in outcomes:
            delisted = panel["delisted"][sid]
            hits = delisted.index[delisted]
            if len(hits):
                first = str(hits[0])
                trades = panel["traded"][sid].loc[:first]
                trade_dates = trades.index[trades]
                outcomes[sid] = {"delisted_date": first, "last_trading_date": str(trade_dates[-1]) if len(trade_dates) else None}
            else:
                outcomes[sid] = None
        if row["delisted_while_held"]:
            while_held.append({**row, **outcomes[sid]})
        for start in row["st_transition_dates"]:
            first_fill = next((date for date in row["p0_fill_dates"] if date >= start), None)
            def lag(date):
                return int(calendar.get_loc(date) - calendar.get_loc(start)) if date and date >= start else None
            sudden_st.append({**row, "st_date": start, "first_p0_fill_date": first_fill,
                              "first_p0_fill_trading_days": lag(first_fill),
                              "p0_exit_trading_days": lag(row["p0_exit_date"])})

    for sid, group in groupby(sorted(cycles, key=lambda row: row["sid"]), key=lambda row: row["sid"]):
        outcome = outcomes[sid]
        if outcome is None:
            continue
        rows = sorted(group, key=lambda row: row["buy_date"])
        if all(row["status"] == "sold" and row["exit_date"] < outcome["delisted_date"] for row in rows):
            outlay = fsum(row["invested_cost_cny"] for row in rows)
            pnl = fsum(row["pnl_cny"] for row in rows)
            exited_before.append({
                **outcome, "sid": sid, "industry": rows[-1]["industry"], "buy_date": rows[0]["buy_date"],
                "exit_date": rows[-1]["exit_date"], "buy_fills": sum(row["buy_fills"] for row in rows),
                "pnl_cny": pnl, "return_pct": 100 * pnl / outlay, "ever_sudden_st": any(row["st_transition_dates"] for row in rows),
            })
    st_cycles = [row for row in cycles if row["st_transition_dates"]]
    return {
        "st_buys": checks["st_buys"], "delisted_at_buy_count": checks["delisted_at_buy_count"],
        "delisted_during_hold_count": len({row["sid"] for row in while_held}), "delisted_during_hold_list": while_held,
        "eventually_delisted_ever_bought_count": len(exited_before), "eventually_delisted_ever_bought_list": exited_before,
        "eventually_delisted_ever_bought_buy_fills": sum(row["buy_fills"] for row in exited_before),
        "eventually_delisted_ever_bought_realized_pnl_cny": fsum(row["pnl_cny"] for row in exited_before),
        "sudden_st_held_count": len({row["sid"] for row in sudden_st}), "sudden_st_held_list": sudden_st,
        "sudden_st_held_pnl_cny": fsum(row["pnl_cny"] for row in st_cycles),
        "sudden_st_held_pnl_upper_cny": fsum(row["pnl_upper_cny"] for row in st_cycles),
    }
