"""同窗费后防守和组合贡献。仅评价已登记的真实策略及对照账户。"""

import numpy as np
import pandas as pd


def objective(card: dict) -> dict:
    """核对研究卡目标。防守、组合须登记对照、回撤改善和允许让渡的收益。"""
    spec = card.get("objective", {"kind": "return"})
    if spec == {"kind": "return"}:
        return spec
    if (
        not isinstance(spec, dict)
        or spec.get("kind") not in {"defense", "portfolio"}
        or set(spec) != {"kind", "min_drawdown_gain", "max_annual_cost", "min_down_days"}
        or card["arms"].get(card["reference"]) != "baseline"
        or card["primary_metric"] != "cdar"
    ):
        raise ValueError("防守/组合须登记 baseline 对照、cdar 主判据和完整目标")
    for key in ("min_drawdown_gain", "max_annual_cost"):
        if type(spec[key]) not in (float, int) or not 0 <= spec[key] < 1:
            raise ValueError(f"{key} 须为非负小数且小于 1")
    if spec["min_drawdown_gain"] <= 0 or type(spec["min_down_days"]) is not int or spec["min_down_days"] < 1:
        raise ValueError("须有正的回撤改善目标和最少下跌日数")
    return spec


def protection(net: pd.Series, reference: pd.Series, policy: dict) -> dict:
    """比较两条完整费后账户。组合使用加入前后真实日账，不对收益做事后拼接。"""
    if (
        not net.index.equals(reference.index)
        or not net.index.is_unique
        or not net.index.is_monotonic_increasing
    ):
        raise ValueError("保护研究账户日期错位")
    a, b = (s.to_numpy(dtype=float) for s in (net, reference))
    if len(a) < 2 or not np.isfinite([a, b]).all() or min(a.min(), b.min()) <= -1:
        raise ValueError("对照日账缺失或收益非法")

    def risk(r):
        nav = np.cumprod(np.r_[1.0, 1 + r])
        dd = 1 - nav / np.maximum.accumulate(nav)
        return float(dd.max()), float(np.sort(dd[1:])[-int(np.ceil(0.05 * len(r))) :].mean())

    m1, c1 = risk(a)
    m0, c0 = risk(b)
    down = b < 0
    capture = float(a[down].sum() / b[down].sum()) if down.any() else None
    cost = float(252 * (b - a).mean())
    stress = b <= np.quantile(b, 0.05)
    return dict(
        candidate_drawdown=m1,
        baseline_drawdown=m0,
        drawdown_gain=m0 - m1,
        cdar95_gain=c0 - c1,
        down_days=int(down.sum()),
        downside_capture=capture,
        worst_5pct_delta=float((a[stress] - b[stress]).mean()),
        annual_cost=cost,
        passed=bool(
            down.sum() >= policy["min_down_days"]
            and capture is not None
            and capture < 1
            and m0 - m1 >= policy["min_drawdown_gain"]
            and c0 > c1
            and cost <= policy["max_annual_cost"]
        ),
    )


def review_case(review: dict) -> dict:
    """生成非在役候选说明。保留全部原始评级与失败原因，不授予交易许可。"""
    flags = review["blockers"]
    if "objective" in review:
        candidate = all(row["passed"] for row in review["objective"]["windows"].values())
        reason = "保护目标通过，收益证据另列" if candidate else "保护目标不足"
    else:
        candidate = len(flags) <= 1 and not set(flags).intersection({"E0", "plateau_fallback"})
        reason = "完整通过" if not flags else "单项瑕疵" if candidate else "证据不足"
    return dict(
        status="pending_user_review" if candidate else "observation",
        reason=reason,
        selected=review["selected"],
        issues=flags,
        can_deploy=False,
    )
