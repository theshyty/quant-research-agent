import numpy as np


def validated_score_inputs(panel):
    inputs = dict(panel)
    for name in ("open", "close", "prev_close", "adj_open", "adj_close", "volume", "turnover_rate", "total_turnover"):
        if name in panel:
            values = panel[name]
            inputs[name] = values.where(np.isfinite(values) & values.gt(0))
    if all(name in panel for name in ("high", "low", "close")):
        high, low, close = (panel[name] for name in ("high", "low", "close"))
        valid = (np.isfinite(high) & np.isfinite(low) & np.isfinite(close)
                 & low.gt(0) & high.ge(close) & close.ge(low))
        if "open" in panel:
            valid &= np.isfinite(panel["open"]) & high.ge(panel["open"]) & panel["open"].ge(low)
        for name in ("high", "low", "close", "open", "adj_open", "adj_close"):
            if name not in panel:
                continue
            inputs[name] = inputs.get(name, panel[name]).where(valid)
    if "circulation_a" in panel and "total_shares" in panel:
        circulating, total = panel["circulation_a"], panel["total_shares"]
        valid = (np.isfinite(circulating) & np.isfinite(total) & total.gt(0)
                 & circulating.ge(0) & circulating.le(total))
        inputs["circulation_a"], inputs["total_shares"] = circulating.where(valid), total.where(valid)
    return inputs
