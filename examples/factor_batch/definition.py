"""放量滞涨派发拥挤度。原值越高表示越拥挤。"""

import numpy as np


SPEC = {
    "factor_id": "V9-CROWD-STALL-VOL",
    "cn_name": "放量滞涨派发拥挤度",
    "logic_1line": "近5日换手相对常态的排位乘以近5日收盘承压的排位。",
    "formula": "cs_rank(ts_mean(turnover_rate, 5) / (ts_mean(turnover_rate, 60) + 1e-6)) * cs_rank(ts_mean(close_pressure, 5))",
    "direction": -1,
    "tags": ["交易拥挤度", "放量滞涨", "筹码派发", "踩踏预警"],
    "parents": [],
    "transform_type": "raw",
    "factor_category": "crowding",
    "value_scope": "stock",
    "batch_id": "V9-FM-20261205-R1",
    "admission_tier": "个股高位派发踩踏排雷",
    "train_dev_test_split": {
        "Train": ["2021-01-04", "2023-11-30"],
        "Embargo1": ["2023-12-01", "2023-12-29"],
        "Dev": ["2024-01-02", "2025-05-30"],
        "Embargo2": ["2025-06-03", "2025-06-30"],
        "Test": ["2025-07-01", "2026-12-03"],
    },
    "ast_depth": 5,
    "ast_nodes": 8,
    "windows": [5, 60],
    "tunable_windows": [],
}


def _positive(values):
    return values.astype(np.float64, copy=False).where(np.isfinite(values) & values.gt(0))


def compute(panel):
    valid_trade = panel["traded"].eq(True) & panel["action_blocked"].eq(False)
    close, high, amount, volume = (_positive(panel[name]) for name in ("close", "high", "total_turnover", "volume"))
    vwap = amount / volume
    # 收盘、最高价与成交均价均为同一日未复权价格。
    pressure = ((high - close) + (vwap - close)).div(close + 1e-6).where(valid_trade)
    turnover = _positive(panel["turnover_rate"]).where(valid_trade)
    turnover_ratio = turnover.rolling(5).mean() / (turnover.rolling(60).mean() + 1e-6)
    upper, lower, raw_close = (panel[name] for name in ("limit_up", "limit_down", "close"))
    eligible = (panel["eligible"].eq(True) & np.isfinite(upper) & np.isfinite(lower)
                & raw_close.lt(upper - .005) & raw_close.gt(lower + .005))
    turnover_rank = turnover_ratio.where(eligible).rank(axis=1, method="average", pct=True)
    pressure_rank = pressure.rolling(5).mean().where(eligible).rank(axis=1, method="average", pct=True)
    return turnover_rank * pressure_rank
