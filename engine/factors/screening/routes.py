"""预登记快筛路线。所有窗口均使用该段内的已成熟标签，禁止自动择优。"""

import math

import numpy as np
import pandas as pd


def screen_policy(raw: dict) -> dict:
    """校验计划的单候选快筛条款，返回可复算的完整参数。"""
    if not isinstance(raw, dict):
        raise ValueError("快筛条款必须是对象")
    defaults = dict(
        route="stable",
        fraction=0.10,
        recent_days=120,
        min_days=40,
        min_events=6,
        event_threshold=None,
        min_win_rate=0.60,
    )
    if set(raw) - set(defaults):
        raise ValueError("快筛条款含未知参数")
    policy = defaults | raw
    route = policy["route"]
    if route not in ("stable", "recent", "event"):
        raise ValueError("须提前指定 stable/recent/event")
    for key in ("fraction", "min_win_rate"):
        if type(policy[key]) not in (int, float) or not 0 < policy[key] <= (
            1 if key == "min_win_rate" else 0.5
        ):
            raise ValueError(f"无效快筛比例 {key}")
    for key, floor in (("min_events", 3), ("recent_days", 10), ("min_days", 10)):
        if type(policy[key]) is not int or policy[key] < floor:
            raise ValueError(f"快筛样本约束无效 {key}")
    if route == "recent" and policy["min_days"] > policy["recent_days"]:
        raise ValueError("最近窗口小于最低样本日数")
    if route == "event" and (
        type(policy["event_threshold"]) not in (float, int) or not math.isfinite(policy["event_threshold"])
    ):
        raise ValueError("事件型须事前指定方向对齐后的触发阈值")
    return policy


def screen_metrics(frame, daily_ic, horizon, direction, policy):
    """预截开发段，含尚未成熟尾部。benchmark_return 为同一标签期的基准收益。"""
    from ...factor_eval import _input_table

    if "benchmark_return" not in frame:
        raise ValueError("分路线诊断须提供同期限 benchmark_return")
    t = _input_table(frame)
    days = pd.DatetimeIndex(t["signal_date"].unique())
    raw = pd.to_numeric(frame["benchmark_return"].replace("", np.nan), errors="raise")
    group = raw.groupby(pd.to_datetime(frame["signal_date"]))
    if group.nunique(dropna=False).gt(1).any():
        raise ValueError("同日 benchmark_return 不一致")
    benchmark = group.first().reindex(days).to_numpy(dtype=float, na_value=np.nan, copy=True)
    benchmark[-(horizon + 1):] = np.nan
    if not np.isfinite(benchmark[:-(horizon + 1)]).all():
        raise ValueError("成熟日基准收益缺失或非法")
    t["score"] = t.score.where(t.eligible) * direction
    if policy["route"] == "event":
        chosen = t.score.ge(policy["event_threshold"])
    else:
        scores = t.groupby("signal_date")["score"]
        chosen = scores.rank(ascending=False, method="first").le(np.ceil(scores.transform("count") * policy["fraction"]))
    grouped = t.loc[chosen].groupby("signal_date")["label"]
    excess = grouped.mean().reindex(days).to_numpy(dtype=float, na_value=np.nan) - benchmark
    counts = grouped.size().reindex(days, fill_value=0).to_numpy()
    observed = grouped.count().reindex(days, fill_value=0).to_numpy()
    ic = daily_ic["ic"].reindex(days).to_numpy(dtype=float, na_value=np.nan)
    mature = np.flatnonzero(np.isfinite(benchmark))
    n = len(mature)
    latest = mature[-policy["recent_days"]:]
    past = mature[:-policy["recent_days"]]

    def mean(x):
        ok = np.isfinite(x)
        return float(x[ok].mean()) if ok.any() else None

    known = np.isfinite(excess) & np.isfinite(ic)
    out = dict(
        selected_mean_excess=mean(excess),
        selected_days=int(np.isfinite(excess).sum()),
        recent_days=int(known[latest].sum()),
        recent_ic=mean(ic[latest][known[latest]]),
        earlier_ic=mean(ic[past][known[past]]),
        earlier_days=int(known[past].sum()),
        recent_excess=mean(excess[latest][known[latest]]),
        mature_days=n,
        selected_count=int(counts[mature].sum()),
        labeled_count=int(observed[mature].sum()),
    )
    if policy["route"] == "event":
        triggers = counts > 0
        independent = []
        for i in mature[triggers[mature]]:
            if not independent or i - independent[-1] >= horizon:
                independent.append(i)
        events = excess[independent]
        values = events[np.isfinite(events)]
        out.update(
            event_sessions=int(triggers[mature].sum()),
            independent_events=len(independent),
            observed_events=len(values),
            event_mean=mean(values),
            event_win_rate=mean((values > 0).astype(float)),
        )
    return out


def route_decision(row: dict, policy: dict) -> tuple:
    """对已登记近期与事件路径给出快筛建议，未达到证据量只列观察。"""
    if policy["route"] == "stable":
        if row["selected_days"] < policy["min_days"] or row["rank_ic"] is None:
            return None, None, "稳定路线成熟样本不足"
        margin = min(row["rank_ic"], row["selected_mean_excess"]) / 0.01
        return bool(margin > 0), abs(float(margin)), "稳定路线排序与费前相对表现诊断"
    if policy["route"] == "event":
        if (
            row["observed_events"] < policy["min_events"]
            or row["observed_events"] != row["independent_events"]
        ):
            return None, None, "极端事件观察，独立次数不足或标签缺失"
        margin = min(row["event_mean"] / 0.01, row["event_win_rate"] - policy["min_win_rate"])
        passed = row["event_mean"] > 0 and row["event_win_rate"] >= policy["min_win_rate"]
    else:
        if min(row["recent_days"], row["earlier_days"]) < policy["min_days"]:
            return None, None, "近期或前期成熟样本不足，保留观察"
        margin = min(row["recent_ic"], row["recent_ic"] - row["earlier_ic"], row["recent_excess"]) / 0.01
        passed = margin > 0
    return bool(passed), abs(float(margin)), "建议专项精验" if passed else "未过专项快筛，保留抽检资格"
