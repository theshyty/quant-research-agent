"""信息窗口按原式中最长的单个窗口标注，不等同于预热长度或预测期限。"""

import re

_EXTRA = {
    "corr",
    "std",
    "decaylinear",
    "tsmin",
    "tsmax",
    "tsrank",
    "idxmax",
    "idxmin",
    "slope",
    "resi",
    "regbeta",
    "sequence",
    "wma",
    "count",
    "op_days_since_event",
}
_EMBEDDED = {"adv20": 20}


def period(days: int) -> str:
    """按最长单窗交易日数返回信息档。"""
    if type(days) is not int or days < 1:
        raise ValueError("窗口须为正整数")
    return "短线" if days <= 5 else "偏短线" if days <= 10 else "中线" if days <= 60 else "长线"


def information_profile(row: dict) -> dict:
    """优先采用原式与登记窗口的并集。自然月另列，无法解析的自定义公式不猜窗口。"""
    from .structure import _tree, walk, _root, WINDOW_OPS

    windows = set(row.get("windows") or ()) | set(row.get("fixed_smoothing") or ())
    months = 0
    formula = row.get("formula", "")
    try:
        nodes = list(walk(_tree(row))) if formula else []
    except (ValueError, SyntaxError, KeyError, IndexError):
        nodes = []
    for node in nodes:
        kind, name = _root(node)
        if kind == "field":
            if name in _EMBEDDED:
                windows.add(_EMBEDDED[name])
            if match := re.search(r"(?:_(\d+)d$)", name):
                windows.add(int(match[1]))
            if match := re.search(r"_monthly_(\d+)_v1$", name):
                months = max(months, int(match[1]))
        if kind == "call" and name in WINDOW_OPS | _EXTRA | {"quantile", "sma"}:
            arg = node[3] if name in {"sma", "quantile"} else node[-1]
            if arg[0] == "value" and float(arg[1]).is_integer() and arg[1] > 0:
                windows.add(int(arg[1]))
    from ...data.fundamentals import FIELDS

    financial = set(re.findall(r"[A-Za-z_]\w*", formula)).intersection(FIELDS)
    if financial:
        if any(x.endswith("_yoy") for x in financial):
            return dict(
                information_period="长线", information_window="跨年同比", information_window_days=None
            )
        if any("_ttm" in x for x in financial):
            return dict(
                information_period="长线", information_window="滚动十二个月", information_window_days=None
            )
        if not windows:
            return dict(
                information_period="待核", information_window="最近已披露报告期", information_window_days=None
            )
    if months:
        return dict(
            information_window_days=None,
            information_period="长线" if months >= 4 else "中线",
            information_window=f"{months} 自然月",
        )
    if not windows and (not nodes or row.get("backend") == "python"):
        return dict(information_window_days=None, information_period="待核", information_window="待核")
    n = max(windows, default=1)
    return dict(information_window_days=n, information_period=period(n), information_window=f"{n} 日")


def classify(rows: list[dict]) -> None:
    """原地刷新研究标签，父因子的更长窗口向下传递，保留原有收益、授权和终审。"""
    from ...report.factor_usage import usage_profile

    index = {row["factor_id"]: row for row in rows}
    if len(index) != len(rows):
        raise ValueError("因子编号重复")
    seen = set()

    def apply(row, stack):
        fid = row["factor_id"]
        if fid in seen:
            return
        if fid in stack:
            raise ValueError(f"循环因子血缘 {fid}")
        info = information_profile(row)
        unknown_parent = False
        for parent in row.get("parents") or []:
            if parent not in index:
                unknown_parent = True
            else:
                base = index[parent]
                apply(base, stack | {fid})
                unknown_parent |= base["information_period"] == "待核"
                if (
                    (base["information_window_days"] or 0) > (info["information_window_days"] or 0)
                    and info["information_window_days"] is not None
                ) or (base["information_period"] == "长线" and info["information_period"] != "长线"):
                    info = {k: base[k] for k in info}
        if unknown_parent and info["information_period"] != "长线":
            info = dict(information_period="待核", information_window="父项信息不全", information_window_days=None)
        row.update(info)
        profile = usage_profile(row)
        row.update(
            strategy_bucket=profile["strategy_bucket"],
            forecast_horizon=profile["primary_horizon"],
            forecast_basis=profile["horizon_evidence"],
        )
        seen.add(fid)

    for row in rows:
        apply(row, set())
