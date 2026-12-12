"""原版策略看板的离线数据入口。只读取使用者在清单中列出的表。"""

from __future__ import annotations

from copy import deepcopy
import csv
from datetime import date, timedelta
from hashlib import sha256
from itertools import groupby
import json
from math import isclose, isfinite, prod, sqrt
from pathlib import Path, PureWindowsPath

from .strategy_tables import _csv_bytes, _md_bytes, model_archive_label, TRADING_KEYS

SCHEMA = "strategy-report-v1"
AMOUNTS = {
    "top10": dict(label="100万 Top10", short="100万 Top10", initial_cash_cny=1_000_000, slippage_mult=1),
    "top20": dict(label="100万 Top20", short="100万 Top20", initial_cash_cny=1_000_000, slippage_mult=1),
    "S1": dict(label="1,000万 / 1× 主测", short="1,000万 / 1×", initial_cash_cny=10_000_000, slippage_mult=1),
    "S2": dict(label="1,000万 / 2×", short="1,000万 / 2×", initial_cash_cny=10_000_000, slippage_mult=2),
    "S3": dict(label="5,000万 / 1×", short="5,000万 / 1×", initial_cash_cny=50_000_000, slippage_mult=1),
    "S4": dict(label="5,000万 / 2× 压测", short="5,000万 / 2×", initial_cash_cny=50_000_000, slippage_mult=2),
    "S5": dict(label="1亿 / 1×", short="1亿 / 1×", initial_cash_cny=100_000_000, slippage_mult=1),
}
WINDOWS = ("full", "dev", "test_cont", "test_standalone")
FEE_COLUMNS = ("commission", "stamp_duty", "transfer_fee", "slippage", "impact", "p3_penalty")
NUMBER_COLUMNS = {
    "cagr_lower": ("net_cagr_lower",), "cagr_upper": ("net_cagr_upper",),
    "max_drawdown_lower": ("net_max_drawdown_lower", "max_dd_lower"),
    "max_drawdown_upper": ("net_max_drawdown_upper", "max_dd_upper"),
    "sharpe_lower": ("sharpe_zero_rf_lower", "net_sharpe_lower"),
    "sharpe_upper": ("sharpe_zero_rf_upper", "net_sharpe_upper"),
    "calmar_lower": ("net_calmar_lower",), "calmar_upper": ("net_calmar_upper",),
    "turnover_ann": ("turnover_one_way_annualized", "one_way_turnover_ann", "one_side_turnover_ann",
                     "annual_one_way_turnover", "turnover_annual_one_side"),
    "cost_cny": ("total_cost_cny", "cost_total_cny"),
    "initial_cash_cny": ("initial_capital_cny", "cash_cny", "initial_cash"),
    "slippage_mult": ("slippage_multiplier",), "target_count": (),
    "st_buys": ("st_buy_count", "active_st_buys"),
    "avg_holdings": ("holding_count_mean", "hold_count_mean"),
    "avg_holdings_median": ("holding_count_median", "hold_count_median", "holding_median"),
    "actual_holdings_max": ("holding_count_maximum", "holding_count_max", "hold_count_max", "holding_max"),
    "trade_count": ("trade_fills", "filled_orders"),
    "unquoted_peak_ratio": ("unquoted_peak",),
    "days_over_5pct": (), "days_over_10pct": (),
    "min_commission_increment_cny": ("min_commission_extra_cny",),
    "min_commission_increment_share_of_fees": (),
    "valuation_days": ("sessions", "trading_days"),
    "annualization_intervals": ("return_intervals",),
    **{f"{fee}_cny": (f"cost_{fee}_cny", f"fee_{fee}_cny") for fee in FEE_COLUMNS},
    **{f"excess_{code.lower()}_lower": (f"excess_cagr_{code}_lower", f"{code}_excess_cagr_lower",
                                        f"{code}_lower_excess_cagr", f"{code}_excess_lower",
                                        f"excess_cagr_vs_{code}_lower") for code in ("H00852", "H00300")},
}


def _value(row, *keys):
    return next((row[key] for key in keys if row.get(key) not in (None, "")), None)


def _number(row, *keys):
    """CSV 空单元格保留为空，数值 0 作为有效观测。"""
    for key in keys:
        value = row.get(key)
        if value is not None and value != "":
            number = float(value)
            if isfinite(number):
                return number
    return None


def _complete(row):
    return (row.get("coverage", "").lower() in ("", "complete")
            and all(row.get(key, "").lower() in ("", "true") for key in ("complete", "gate_passed")))


def _csv_window(row, source, window):
    """标准化历史批字段，保留截至日、原始场景筛选和单独核算的费用。"""
    if row is None or not _complete(row):
        return None
    values = {key: _number(row, key, *aliases) for key, aliases in NUMBER_COLUMNS.items()}
    values.update({
        "window_start": _value(row, "window_start", "first_date", "start"),
        "window_end": _value(row, "window_end", "last_date", "end"),
        "anchor_date": _value(row, "anchor_date", "valuation_anchor_date", "benchmark_anchor_date"),
        "execution_clock_id": row.get("execution_clock_id"),
        "valuation_tier": _value(row, "valuation_tier", "residue_valuation_tier"),
        "unquoted_peak_date": row.get("unquoted_peak_date"),
        "status": "completed", "account_mode": "standalone" if window == "test_standalone" else "continuous",
        "source": source,
    })
    if values["cagr_lower"] is None or not values["window_start"] or not values["window_end"]:
        return None
    for code in ("H00852", "H00300"):
        key = f"excess_{code.lower()}_lower"
        benchmark = _number(row, f"{code}_cagr", f"benchmark_cagr_{code}")
        if values[key] is None and benchmark is not None:
            values[key] = values["cagr_lower"] - benchmark
    return {key: value for key, value in values.items() if value not in (None, "")}


def _coverage_counts(window):
    """已知全窗峰值不超过阈值时，严格超阈天数可直接确定。"""
    if window is not None and window.get("unquoted_peak_ratio") is not None:
        for threshold in (5, 10):
            key = f"days_over_{threshold}pct"
            if window.get(key) is None and window["unquoted_peak_ratio"] <= threshold / 100:
                window[key] = 0


def _max_drawdown(values):
    peak, worst = 0.0, 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1)
    return worst


def _yearly(monthly, daily=()):
    """年收益用连续净值端点，基准复利使用归档月收益。年内回撤优先使用日账本。"""
    years = []
    prior_end = 1.0
    daily_years = {year: [point[1] for point in points]
                   for year, points in groupby(daily, key=lambda point: point[0][:4])}
    for year, observations in groupby(monthly, key=lambda point: point[0][:4]):
        points = list(observations)
        monthly_nav = [point[1] for point in points]
        annual_return = monthly_nav[-1] / prior_end - 1 if prior_end > 0 else None
        benchmarks = [prod(1 + point[index] for point in points) - 1
                      if all(point[index] is not None for point in points) else None for index in (3, 4)]
        daily_nav = daily_years.get(year)
        record = {
            "year": year, "return_lower": annual_return, "through": points[-1][0],
            "max_drawdown_lower": _max_drawdown([prior_end, *(daily_nav or monthly_nav)]),
            "frequency": "daily" if daily_nav else "monthly",
        }
        for code, value in zip(("h00852", "h00300"), benchmarks):
            record[f"benchmark_{code}"] = value
            record[f"excess_{code}"] = annual_return - value if annual_return is not None and value is not None else None
        years.append(record)
        prior_end = monthly_nav[-1]
    return years


def _archived_curve(tier, ref, source):
    """将紧凑列数组接入原看板的逐点序列，保留净值双界与实际仓位。"""
    daily = tier["daily"]
    if daily is None:
        daily_points = []
        ends = {row["month"]: row["end_date"] for row in tier["monthly"]}
        nav_method = "历史全段月表逐月复利"
    else:
        daily_points = [[day, lower, h1000, h300, exposure, None, upper]
                        for day, lower, upper, h1000, h300, exposure in zip(*(daily[key] for key in (
                            "dates", "nav_lower", "nav_upper", "H00852_nav", "H00300_nav", "equity_exposure",
                        )), strict=True)]
        ends = {day[:7]: day for day in daily["dates"]}
        nav_method = "连续全段逐日账本汇总"
    monthly_points = [[ends[row["month"]], *(row.get(key) for key in (
        "nav_lower", "return_lower", "H00852_return", "H00300_return", "excess_h00852_lower",
        "excess_h00300_lower", "H00852_nav", "H00300_nav", "nav_upper", "return_upper",
        "intra_month_dd_lower", "mean_exposure",
    ))] for row in tier["monthly"]]
    anchor = ref.get("anchor_date")
    return {"daily": {"source": source, "anchor_date": anchor, "points": daily_points} if daily_points else None,
            "monthly": {"source": {**source, "nav_method": nav_method}, "anchor_date": anchor,
                        "points": monthly_points, "years": _yearly(monthly_points, daily_points)} if monthly_points else None}


def _text(value, field):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{field} 需要无首尾空白的非空字符串")
    return value


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期须为 YYYY-MM-DD")
    return value


def _numeric(value, label):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f"{label} 须为有限数值")
    return value


def _range(first, last):
    if _day(first) > _day(last):
        raise ValueError("起始日期不能晚于结束日期")


def _spec(row):
    """缺项保留为空。没有资金档或账户口径的个人记录不借用 S1。"""
    if not isinstance(row, dict):
        raise ValueError("每条策略登记须为对象")
    spec = deepcopy(row)
    for key in ("strategy_id", "strategy_name"):
        _text(spec.get(key), key)
    for key in ("strategy_type", "tier_badge", "model_family", "factor_count", "factor_summary",
                "factor_source", "internal_code", "notes"):
        spec.setdefault(key, None)
    spec.setdefault("status", "personal")
    spec.setdefault("factor_list", [])
    if not isinstance(spec["factor_list"], list) or any(not isinstance(f, str) for f in spec["factor_list"]):
        raise ValueError("factor_list 须为字符串数组")
    for key in ("strategy_type", "model_family", "status"):
        if spec[key] is not None:
            _text(spec[key], key)
    for key in ("metrics", "small_account_100w", "split", "trading_setup", "analytics",
                "amount_windows", "model_artifacts"):
        if spec.get(key) is None:
            spec.pop(key, None)
        elif not isinstance(spec[key], dict):
            raise ValueError(f"{key} 须为对象")
    if set(spec.get("amount_windows", {})) - {"S2", "S3", "S4", "S5"}:
        raise ValueError("amount_windows 资金档错误")
    split = spec.setdefault("split", {})
    for label in ("train", "dev", "embargo", "test"):
        first, last = (split.get(f"{label}_{suffix}") for suffix in ("start", "end"))
        if first is not None or last is not None:
            _range(first, last)
    trading = spec.setdefault("trading_setup", {})
    for field in (*TRADING_KEYS, "target_holdings_rule"):
        trading.setdefault(field, None)
    small = spec.setdefault("small_account_100w", {})
    small.setdefault("status", "未提供")
    for field in ("top10", "top20", "diagnostic_only", "robustness"):
        small.setdefault(field, None)
    metrics = spec.setdefault("metrics", {})
    for window in (*WINDOWS, "stress_50m_2x"):
        metrics.setdefault(window, None)
    return spec


def _windows(spec, tier):
    if tier == "S1":
        return {key: spec["metrics"][key] for key in WINDOWS}
    if tier in ("top10", "top20"):
        return dict.fromkeys(WINDOWS) | (spec["small_account_100w"][tier] or {})
    result = dict.fromkeys(WINDOWS) | spec.get("amount_windows", {}).get(tier, {})
    if tier == "S4":
        result["full"] = spec["metrics"]["stress_50m_2x"]
    return result


def members(source):
    return {row["strategy_id"]: {**row, "name": row["strategy_name"]} for row in source["records"]}


def _personal(row, taken):
    sid = f"{row['id']}@{row['version']}"
    while sid in taken:
        sid += " · 个人"
    taken.add(sid)
    keys = ("id", "version", "rules", "cost", "source", "tags", "selected", "roles", "start", "end",
            "benchmark", "synthetic")
    report = row.get("report") or {}
    personal = {key: row.get(key) for key in keys}
    if report:
        cscv = report["pbo_cscv"]
        personal.update(n_candidates=report.get("n_candidates"), N_eff=report.get("N_eff"),
                        statistics_version=report.get("statistics_version", "v9.2"),
                        legacy_unversioned="statistics_version" not in report,
                        diagnostic_benchmark=report.get("benchmark"), path_map=report.get("path_map"),
                        pbo=cscv.get("pbo"), pbo_unavailable_reason=cscv.get("pbo_unavailable_reason"),
                        n_unique_paths=cscv.get("n_trials") if report.get("statistics_version") == "v9.3" else None,
                        n_rank_candidates=cscv.get("n_trials"), prob_oos_loss=cscv.get("prob_oos_loss"),
                        prob_absolute_loss=cscv.get("prob_absolute_loss"), dsr=report["dsr"].get("dsr"),
                        F2=report.get("F2"), status=report.get("status"), admission=report.get("admission"))
    spec = _spec({"strategy_id": sid, "strategy_name": row["name"], "status": "personal",
                  "notes": row.get("notes"), "personal": personal, "strategy_type": "个人登记",
                  "split": {"dev_start": row.get("start"), "dev_end": row.get("end")} if report else {},
                  "source_files": {"rules_source": row["source"]} if row.get("source") else {}})
    return spec


def build_dashboard_data(records, source, personal_nav):
    """原看板的七档四窗及逐点曲线。来源路径只显示，不打开登记中描述的批次文件。"""
    strategies = []
    amounts_meta = dict(AMOUNTS)
    for spec in records:
        sid = spec["strategy_id"]
        evidence = spec["small_account_100w"]
        archived = source.get("curves", {}).get(sid, {})
        amounts = {}
        for key in AMOUNTS:
            windows = _windows(spec, key)
            for reading in windows.values():
                _coverage_counts(reading)
            if key not in {"top10", "top20", "S1", "S4"} and not any(windows.values()) and key not in archived:
                continue
            amounts[key] = {"windows": windows, "daily": None, "monthly": None}
            if key in archived:
                label = {"file": source["inputs"]["curves"][sid]["path"],
                         "selector": {"tier": key, "window": "Full_Continuous"}}
                amounts[key].update(_archived_curve(archived[key], windows["full"], label))
        if sid in personal_nav:
            series = personal_nav[sid]
            base = series[0]["nav"]
            points = [[p["date"], p["nav"] / base, None, None, None, None, None] for p in series]
            amounts_meta["personal"] = {"label": "自备净值", "short": "自备净值"}
            amounts["personal"] = {"windows": dict.fromkeys(WINDOWS), "monthly": None,
                                   "daily": {"source": {"file": "个人记录附带净值，按首点归一"},
                                             "anchor_date": points[0][0], "points": points}}
        missing = []
        if not any((reading or {}).get("window_start") for a in amounts.values() for reading in a["windows"].values()):
            missing.append("资金档分窗结果")
        if not any(amount["daily"] for amount in amounts.values()):
            missing.append("日净值")
        if not any(amount["monthly"] for amount in amounts.values()):
            missing.append("月度曲线")
        if not any(
            any(p[i] is not None for p in (a.get(frequency) or {}).get("points", []) for i in cols)
            for a in amounts.values() for frequency, cols in (("daily", (2, 3)), ("monthly", (3, 4, 7, 8)))
        ):
            missing.append("同窗指数序列")
        if not spec.get("analytics"):
            missing.append("主账户审计")
        if not any((w or {}).get("cost_cny") is not None for a in amounts.values() for w in a["windows"].values()):
            missing.append("实测费用")
        if not source.get("correlation_matrix") or sid not in source["correlation_matrix"]["strategy_ids"]:
            missing.append("相关矩阵")
        strategies.append({
            **{k: value for k, value in spec.items() if k not in {"metrics", "small_account_100w", "amount_windows"}},
            "model_archive_label": model_archive_label(spec), "missing": missing,
            "small_account_100w": {k: evidence.get(k) for k in ("status", "diagnostic_only", "robustness")},
            "amounts": amounts,
        })
    return {"schema": "v9_strategy_dashboard_v1", "amounts": amounts_meta, "strategies": strategies,
            "correlation_matrix": source.get("correlation_matrix"), "pruned_count": source.get("pruned_count", 0),
            "version": source.get("version"), "synthetic": source.get("synthetic")}


def render(rows: list, source: dict | None) -> tuple[str, bytes, bytes]:
    """只使用内存快照与随包模板。SQLite 恢复后的 JSON 键顺序不影响报表。"""
    source = source or {}
    records = [_spec(row) for row in source.get("records", [])]
    taken = {row["strategy_id"] for row in records}
    personal_nav = {}
    for row in rows:
        spec = _personal(row, taken)
        records.append(spec)
        if row.get("nav"):
            personal_nav[spec["strategy_id"]] = row["nav"]
    records = json.loads(json.dumps(records, ensure_ascii=False, allow_nan=False, sort_keys=True))
    data = build_dashboard_data(records, source, personal_nav)
    template = Path(__file__).with_name("strategy_dashboard.html").read_text(encoding="utf-8")
    embedded = json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).replace("<", r"\u003c")
    html = template.replace("__STRATEGY_DATA__", embedded, 1)
    return html, _csv_bytes(records), _md_bytes(records, data["correlation_matrix"], data["pruned_count"])


def _unique(items):
    data = {}
    for key, value in items:
        if key in data:
            raise ValueError(f"JSON 字段重复 {key}")
        data[key] = value
    return data


def _attachment(root, name, metadata, key, tables):
    name = _text(name, key)
    path = (root / name).resolve()
    if (PureWindowsPath(name).anchor or not path.is_relative_to(root) or ".." in PureWindowsPath(name).parts
            or (tables is None and not path.is_file())):
        raise ValueError(f"{key} 须为清单目录内的相对文件路径")
    if tables is not None:
        if name not in tables:
            raise ValueError(f"内存表缺失 {name}")
        value = deepcopy(tables[name])
        content = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
        metadata[key] = {"path": name, "sha256": sha256(content).hexdigest(), "encoding": "canonical-json"}
        return value
    content = path.read_bytes()
    metadata[key] = {"path": name, "sha256": sha256(content).hexdigest()}
    if path.suffix.lower() == ".json":
        return json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique)
    if path.suffix.lower() == ".csv":
        import io
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
        fields = reader.fieldnames
        if not fields or len(set(fields)) != len(fields) or any(not f.strip() for f in fields):
            raise ValueError(f"{key} 列名为空或重复")
        rows = list(reader)
        if any(None in r or None in r.values() for r in rows):
            raise ValueError(f"{key} 表头与数据列数不符")
        return rows
    raise ValueError("策略报表输入需要 JSON 或 CSV")


def _validate_window(row, tier, window):
    if not isinstance(row, dict):
        raise ValueError("窗口结果必须是对象")
    if not row.get("window_start") and not row.get("window_end") and row.get("status") not in ("completed", None):
        if any(row.get(k) is not None for k in ("cagr_lower", "sharpe_lower", "max_drawdown_lower")):
            raise ValueError("无实测窗口不能填入绩效")
        return
    _range(row.get("window_start"), row.get("window_end"))
    if row.get("anchor_date") and _day(row["anchor_date"]) > row["window_start"]:
        raise ValueError("估值锚点不得晚于起始日期")
    for field in NUMBER_COLUMNS:
        if row.get(field) is not None:
            _numeric(row[field], field)
    for field in ("initial_cash_cny", "slippage_mult"):
        if row.get(field) is not None and row[field] != AMOUNTS[tier][field]:
            raise ValueError(f"{tier} 与 {field} 不匹配")
    mode = "standalone" if window == "test_standalone" else "continuous"
    if row.get("account_mode") and row["account_mode"] != mode:
        raise ValueError(f"账户口径与 {window} 不匹配")
    for key in ("source", "fee_source", "min_commission_source"):
        item = row.get(key)
        if item is not None and (not isinstance(item, dict) or
                                 (item.get("file") is not None and not isinstance(item["file"], str))):
            raise ValueError(f"{key} 需要来源对象")


def _add_windows(records, rows, source):
    seen = set()
    for row in rows:
        sid, tier, window = (row.get(k) for k in ("strategy_id", "scenario", "window"))
        key = sid, tier, window
        if sid not in records or tier not in AMOUNTS or window not in WINDOWS or key in seen:
            raise ValueError(f"分窗结果错键或重复 {key}")
        seen.add(key)
        selector = dict(strategy_id=sid, scenario=tier, window=window)
        if row.get("status") not in (None, "", "completed"):
            continue
        if row.get("account_mode") and row["account_mode"] != ("standalone" if window == "test_standalone" else "continuous"):
            raise ValueError("分窗结果的账户模式与窗口不符")
        value = _csv_window(row, {"file": source, "selector": selector}, window)
        if value is None:
            raise ValueError(f"已提供的窗口结果缺起止日或年化下界 {key}")
        _validate_window(value, tier, window)
        spec = records[sid]
        if tier in ("top10", "top20"):
            evidence = spec["small_account_100w"]
            if not evidence[tier]:
                evidence[tier] = {}
            target = evidence[tier]
        elif tier == "S1" or (tier == "S4" and window == "full"):
            target = spec["metrics"]
            if tier == "S4":
                window = "stress_50m_2x"
        else:
            target = spec.setdefault("amount_windows", {}).setdefault(tier, {})
        existing = target.get(window) or {}
        for k, v in value.items():
            if existing.get(k) is None or k in ("source", "status"):
                continue
            if existing[k] != v and not (isinstance(v, float) and isclose(existing[k], v, abs_tol=1e-9)):
                raise ValueError(f"登记结果与分窗表的 {k} 不匹配 {key}")
        target[window] = value | {k: v for k, v in existing.items() if v is not None}


def _benchmark_rows(rows):
    levels = {}
    for row in rows:
        day = _day(row.get("date"))
        if day in levels:
            raise ValueError("基准日期重复")
        values = {}
        for code in ("H00852", "H00300"):
            if row.get(code) in (None, ""):
                continue
            level = float(row[code])
            if not isfinite(level) or level <= 0:
                raise ValueError("基准点位必须是正有限数")
            values[code] = level
        if not values:
            raise ValueError("基准没有 H00852 或 H00300 点位")
        levels[day] = values
    return levels


def _prepare_curve(tier, ref, benchmarks):
    """以登记 Full 的锚点核对曲线。只用同一指数、同一锚点和同日的点位补齐基准。"""
    if not ref or ref.get("status", "completed") != "completed":
        raise ValueError("曲线缺少对应的实测 Full 窗口")
    start, end, anchor = ref["window_start"], ref["window_end"], ref.get("anchor_date")
    check = tier.get("check") or {}
    for key in ("cagr_lower", "max_drawdown_lower", "st_buys"):
        if check.get(key) is not None and ref.get(key) is not None and not isclose(
                _numeric(check[key], key), ref[key], abs_tol=.00005):
            raise ValueError(f"曲线检查值 {key} 与登记不符")
    daily, monthly = tier.get("daily"), tier.get("monthly") or []
    if not daily and not monthly:
        raise ValueError("曲线至少需要日表或月表")
    previous = {"nav_lower": 1.0, "nav_upper": 1.0, "H00852_nav": 1.0, "H00300_nav": 1.0}
    ends = {}

    def benchmark(day, code, value):
        base, current = benchmarks.get(anchor, {}).get(code), benchmarks.get(day, {}).get(code)
        if base and current:
            if value is not None and not isclose(value, current / base, abs_tol=2e-6):
                raise ValueError(f"{day} 的 {code} 与锚点归一结果不符")
            if value is None:
                value = current / base
        if value is not None and _numeric(value, code) <= 0:
            raise ValueError(f"{code} 净值无效")
        return value

    if daily is not None:
        dates = daily.get("dates") or []
        if (not dates or len(dates) != len(set(dates)) or not isinstance(daily.get("nav_lower"), list)
                or (ref.get("valuation_days") is not None and len(dates) != ref["valuation_days"])):
            raise ValueError("日曲线日期重复、缺少净值或日期数与登记不符")
        order = sorted(range(len(dates)), key=lambda i: _day(dates[i]))
        for key in ("dates", "nav_lower", "nav_upper", "H00852_nav", "H00300_nav", "equity_exposure"):
            values = daily.get(key, [None] * len(dates))
            if not isinstance(values, list) or len(values) != len(dates):
                raise ValueError(f"曲线长度不符 {key}")
            daily[key] = [values[i] for i in order]
        dates = daily["dates"]
        if (dates[0], dates[-1]) != (start, end):
            raise ValueError("日曲线日期与登记 Full 窗口不符")
        for i, day in enumerate(dates):
            lower, upper, weight = (daily[k][i] for k in ("nav_lower", "nav_upper", "equity_exposure"))
            if _numeric(lower, "nav_lower") <= 0 or (upper is not None and _numeric(upper, "nav_upper") < lower):
                raise ValueError("日净值必须为正且上界不低于下界")
            if weight is not None and not 0 <= _numeric(weight, "equity_exposure") <= 1 + 1e-9:
                raise ValueError("日仓位越界")
            for code in ("H00852", "H00300"):
                column = daily[code + "_nav"]
                column[i] = benchmark(day, code, column[i])
            ends[day[:7]] = i
    monthly.sort(key=lambda item: item["month"])
    months = [row["month"] for row in monthly]
    if monthly and (len(set(months)) != len(months) or (daily and months != list(ends))):
        raise ValueError("月曲线月份重复或与日曲线错位")
    if monthly and not daily:
        month_ids = [date.fromisoformat(m + "-01").year * 12 + int(m[-2:]) for m in months]
        if any(y != x + 1 for x, y in zip(month_ids, month_ids[1:])):
            raise ValueError("月表存在月份缺口，不能连乘为年度收益")
    for row in monthly:
        month = row["month"]
        day = daily["dates"][ends[month]] if daily else _day(row["end_date"])
        if day[:7] != month or row.get("end_date", day) != day or not start <= day <= end:
            raise ValueError("月末日期与窗口不符")
        for key in ("nav_lower", "nav_upper", "return_lower", "return_upper", "intra_month_dd_lower",
                    "mean_exposure", "H00852_return", "H00300_return", "excess_h00852_lower", "excess_h00300_lower"):
            if row.get(key) is not None:
                _numeric(row[key], key)
        if _numeric(row.get("nav_lower"), "nav_lower") <= 0 or (row.get("nav_upper") is not None and row["nav_upper"] < row["nav_lower"]):
            raise ValueError("月净值必须为正且上界不低于下界")
        for code in ("H00852", "H00300"):
            field = code + "_nav"
            row[field] = benchmark(day, code, row.get(field))
        for field in previous:
            value = row.get(field)
            if daily and value is not None and daily[field][ends[month]] is not None:
                if not isclose(value, daily[field][ends[month]], abs_tol=2e-6):
                    raise ValueError(f"月末 {field} 与日曲线不符")
            ret = row.get(field.replace("nav", "return"))
            if ret is not None and value is not None and previous[field] is not None:
                expected = value / previous[field] - 1
                if not isclose(ret, expected, abs_tol=2e-6 * (1 + abs(expected)) / min(1, previous[field])):
                    raise ValueError(f"{field} 月收益与净值不符")
            previous[field] = value
    if monthly and not daily and (months[0] != start[:7] or monthly[-1]["end_date"] != end):
        raise ValueError("月表与登记的起止月份不符")
    return {"daily": daily, "monthly": monthly}


def _check_matrix(matrix, ids):
    labels = matrix["strategy_ids"]
    if not labels or len(set(labels)) != len(labels) or set(labels) - ids:
        raise ValueError("相关矩阵策略标识重复或未登记")
    _range(matrix["start_date"], matrix["end_date"])
    if type(matrix["common_days"]) is not int or matrix["common_days"] < 1:
        raise ValueError("相关矩阵共同样本日数须为正整数")
    for key in ("raw", "alpha"):
        grid = matrix[key]
        if len(grid) != len(labels) or any(len(row) != len(labels) for row in grid):
            raise ValueError(f"相关矩阵 {key} 尺寸不匹配")
        for i, row in enumerate(grid):
            for j, value in enumerate(row):
                if value is not None and not -1 <= _numeric(value, key) <= 1:
                    raise ValueError("相关系数越界")
                if value != grid[j][i]:
                    raise ValueError("相关矩阵不对称")


def load_source(directory: Path, manifest: dict, *, tables: dict | None = None) -> dict:
    """将使用者指定的登记和附件读成可独立恢复的快照。tables 可按清单文件名提供等价内存表。"""
    root = Path(directory).resolve()
    def read(name, metadata, key):
        return _attachment(root, name, metadata, key, tables)

    if manifest.get("schema") != SCHEMA:
        raise ValueError(f"需要 {SCHEMA}")
    version = _text(manifest.get("version"), "version")
    inputs = {"curves": {}, "analytics": {}}
    registry = read(manifest.get("registry"), inputs, "registry")
    if isinstance(registry, list):
        registry = {"strategies": registry}
    if registry.get("schema", "v9_strategy_registry_v1") != "v9_strategy_registry_v1":
        raise ValueError("登记表版本不符")
    records = {}
    for row in registry["strategies"]:
        spec = _spec(row)
        sid = spec["strategy_id"]
        if sid in records:
            raise ValueError(f"登记表重复 strategy_id {sid}")
        records[sid] = spec
    if manifest.get("windows"):
        windows = read(manifest["windows"], inputs, "windows")
        _add_windows(records, windows, manifest["windows"])
    for spec in records.values():
        for tier in AMOUNTS:
            for window, reading in _windows(spec, tier).items():
                if window not in WINDOWS:
                    raise ValueError("未知窗口")
                if reading is not None:
                    _validate_window(reading, tier, window)
    benchmarks = {}
    if manifest.get("benchmarks"):
        benchmarks = _benchmark_rows(read(manifest["benchmarks"], inputs, "benchmarks"))
    curves = {}
    for key in ("analytics", "curves"):
        mapping = manifest.get(key) or {}
        if not isinstance(mapping, dict) or set(mapping) - records.keys():
            raise ValueError(f"{key} 映射必须按已登记的 strategy_id 填写")
        for sid, filename in mapping.items():
            item = read(filename, inputs[key], sid)
            if item.get("strategy_id") != sid:
                raise ValueError(f"{key} 附件 strategy_id 与清单不符")
            if key == "analytics":
                analytics = item["analytics"]
                if not isinstance(analytics, dict) or (records[sid].get("analytics") not in (None, analytics)):
                    raise ValueError("审计附件与已登记数据冲突")
                records[sid]["analytics"] = analytics
            else:
                if item.get("schema") != "v9_strategy_curves_v1" or not item.get("tiers") or set(item["tiers"]) - AMOUNTS.keys():
                    raise ValueError("曲线 schema 或资金档错误")
                curves[sid] = {k: _prepare_curve(tier, _windows(records[sid], k)["full"], benchmarks)
                               for k, tier in item["tiers"].items()}
    matrix = registry.get("correlation_matrix")
    if manifest.get("correlation"):
        attachment = read(manifest["correlation"], inputs, "correlation")
        if matrix is not None and matrix != attachment:
            raise ValueError("登记表与相关矩阵附件冲突")
        matrix = attachment
    if matrix is not None:
        _check_matrix(matrix, records.keys())
    pruned = manifest.get("pruned_count", 0)
    if type(pruned) is not int or pruned < 0:
        raise ValueError("pruned_count 应为非负整数")
    if manifest.get("synthetic") is not None and type(manifest["synthetic"]) is not bool:
        raise ValueError("synthetic 应为布尔值")
    source = {"schema": SCHEMA, "version": version, "records": list(records.values()), "curves": curves,
              "correlation_matrix": matrix, "pruned_count": pruned, "inputs": inputs, "benchmarks": benchmarks,
              "synthetic": manifest.get("synthetic"), "source": manifest.get("source")}
    json.dumps(source, allow_nan=False)
    return source


def _example_tier(days, index_nav, phase):
    """仅用于填充模板的确定性曲线。工作日不是交易所日历。"""
    from math import sin
    daily = {
        "dates": days,
        "nav_lower": [round(1 + .0004 * i + .02 * sin((i + phase) / 5), 6) for i in range(len(days))],
        "equity_exposure": [.75] * len(days), **index_nav,
    }
    daily["nav_upper"] = [round(v + .0001, 6) for v in daily["nav_lower"]]
    monthly = []
    previous = dict.fromkeys(("nav_lower", "nav_upper", *index_nav), 1.0)
    for month, indices in groupby(range(len(days)), key=lambda i: days[i][:7]):
        ids = list(indices)
        point = {key: daily[key][ids[-1]] for key in previous}
        row = {"month": month, **point, "mean_exposure": .75,
               "intra_month_dd_lower": _max_drawdown([previous["nav_lower"], *(daily["nav_lower"][i] for i in ids)])}
        for field, value in point.items():
            row[field.replace("nav", "return")] = value / previous[field] - 1
        for code in ("H00852", "H00300"):
            row[f"excess_{code.lower()}_lower"] = row["return_lower"] - row[code + "_return"]
        monthly.append(row)
        previous = point
    return {"daily": daily, "monthly": monthly}


def _example_metrics(days, anchor, tier, tier_id, begin, stop, cost):
    def series(key):
        values = tier["daily"][key]
        base = values[begin - 1] if begin else 1.0
        return [1.0, *(v / base for v in values[begin:stop])]
    def rate(key):
        return series(key)[-1] ** (252 / (stop - begin)) - 1
    lower = series("nav_lower")
    daily = [b / a - 1 for a, b in zip(lower, lower[1:])]
    avg = sum(daily) / len(daily)
    volatility = sqrt(sum((v - avg) ** 2 for v in daily) / (len(daily) - 1))
    dd = _max_drawdown(lower)
    return {
        "window_start": days[begin], "window_end": days[stop - 1],
        "anchor_date": days[begin - 1] if begin else anchor,
        "valuation_days": stop - begin, "annualization_intervals": stop - begin,
        "initial_cash_cny": AMOUNTS[tier_id]["initial_cash_cny"], "slippage_mult": AMOUNTS[tier_id]["slippage_mult"],
        "cagr_lower": rate("nav_lower"), "cagr_upper": rate("nav_upper"),
        "max_drawdown_lower": dd, "max_drawdown_upper": _max_drawdown(series("nav_upper")),
        "sharpe_lower": avg / volatility * sqrt(252), "calmar_lower": rate("nav_lower") / abs(dd) if dd else None,
        "excess_h00852_lower": rate("nav_lower") - rate("H00852_nav"),
        "excess_h00300_lower": rate("nav_lower") - rate("H00300_nav"),
        "cost_cny": cost, "commission_cny": .35 * cost, "slippage_cny": .2 * cost,
        "stamp_duty_cny": .25 * cost, "transfer_fee_cny": .04 * cost, "impact_cny": .16 * cost, "p3_penalty_cny": 0,
        "min_commission_increment_cny": cost * .02, "min_commission_increment_share_of_fees": .02,
        "turnover_ann": 3, "avg_holdings": 10, "avg_holdings_median": 10, "st_buys": 0,
        "unquoted_peak_ratio": .0001, "days_over_5pct": 0, "days_over_10pct": 0, "valuation_tier": "合成示意",
    }


def demo_source(directory: Path, *, year=2031, prefix="SIM"):
    """生成两条可独立替换的纯合成登记、七档四窗和四档连续曲线。"""
    directory = Path(directory)
    if not _text(prefix, "prefix").isalnum():
        raise ValueError("示例前缀仅接受字母或数字")
    def write(name, data):
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="") as stream:
            if name.endswith(".csv"):
                writer = csv.DictWriter(stream, fieldnames=list(data[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(data)
            else:
                json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")

    start = date(year, 1, 1)
    calendar = [start + timedelta(days=i) for i in range(138)]
    days = [d.isoformat() for d in calendar if d.weekday() < 5][:91]
    anchor, days = days[0], days[1:]
    levels = [{"date": day, "H00852": round(1000 + i * .3 + (i % 7), 4),
               "H00300": round(2000 + i * .5 + i % 4, 4)} for i, day in enumerate([anchor, *days])]
    write("benchmarks.csv", levels)
    index_nav = {code + "_nav": [round(row[code] / levels[0][code], 6) for row in levels[1:]]
                 for code in ("H00852", "H00300")}
    rows, records, curves, audits = [], [], {}, {}
    ids = [f"{prefix}-A", f"{prefix}-B"]
    ranges = {"full": (0, len(days)), "dev": (0, 45), "test_cont": (50, len(days)),
              "test_standalone": (50, len(days))}
    for idx, sid in enumerate(ids):
        archive = {"strategy_id": sid, "schema": "v9_strategy_curves_v1", "tiers": {}}
        windows = {}
        for j, tier_id in enumerate(AMOUNTS):
            tier = _example_tier(days, index_nav, j + idx * 12)
            windows[tier_id] = {}
            for window, (a, b) in ranges.items():
                metrics = _example_metrics(days, anchor, tier, tier_id, a, b, 100 + j * 10 + b - a)
                selector = {"strategy_id": sid, "scenario": tier_id, "window": window}
                rows.append({**selector, **metrics})
                windows[tier_id][window] = {**metrics, "status": "completed",
                    "account_mode": "standalone" if window == "test_standalone" else "continuous",
                    "source": {"file": "windows.csv", "selector": selector}}
            if tier_id in ("S1", "S4", "top10", "top20"):
                check = {key: windows[tier_id]["full"][key] for key in ("cagr_lower", "max_drawdown_lower", "st_buys")}
                tier["check"] = {**check, "matches_registry_zero_diff": True}
                archive["tiers"][tier_id] = tier
        curves[sid] = f"curves/{sid}.json"
        write(curves[sid], archive)
        small = {"status": "completed", "diagnostic_only": True, "robustness": {
            "verdict": "diagnostic_only", "diagnostic_only": True}}
        for arm in ("top10", "top20"):
            small[arm] = windows[arm]
            small["robustness"][arm] = {"windows": {w: {
                "verdict": "diagnostic_only", "sharpe_change": v["sharpe_lower"] - windows["S1"][w]["sharpe_lower"],
                "drawdown_deepening": windows["S1"][w]["max_drawdown_lower"] - v["max_drawdown_lower"],
                "turnover_increase": 0, "min_commission_increment_share_of_fees": .02, "unquoted_peak_ratio": .0001,
            } for w, v in small[arm].items()}}
        records.append({
            "strategy_id": sid, "strategy_name": f"合成配置 {idx + 1}", "internal_code": f"EXAMPLE-{idx + 1}",
            "strategy_type": "离线示范", "status": "watch", "tier_badge": "合成样例",
            "factor_source": "合成定义", "factor_list": ["Example-One", "Example-Two"],
            "factor_summary": "两列演示分数", "factor_count": 2, "model_family": "预设规则",
            "model_detail": {"architecture": "模板演示", "target_label": "合成输入"},
            "model_artifacts": {"status": "waived"}, "notes": "纯合成图表示例，未作准入判断。",
            "source_files": {"results_csv": "windows.csv", "batch_dir": ".", "benchmark_csv": "benchmarks.csv"},
            "split": {"train_start": f"{year-1}-01-01", "train_end": f"{year-1}-12-01",
                      "dev_start": days[0], "dev_end": days[44], "embargo_start": days[45],
                      "embargo_end": days[49], "test_start": days[50], "test_end": days[-1]},
            "metrics": {**windows["S1"], "stress_50m_2x": windows["S4"]["full"]},
            "small_account_100w": small,
            "trading_setup": {"universe": "虚构证券", "target_holdings": 10, "avg_holdings_median": 10,
                "weighting": "等权", "rebalance_rule": "预设", "caps": {}, "exit_rule": "按输入",
                "regime_rule": "无", "execution_clock": "open", "initial_cash_cny": 10_000_000,
                "st_buys": 0, "unquoted_peak_ratio": .0001, "valuation_tier": "合成示意",
                "fee_model": {"commission_rate": .00025, "min_commission_cny": 5}},
        })
        nav = [1.0, *archive["tiers"]["S1"]["daily"]["nav_lower"]]
        dates = [anchor, *days]
        trough = min(range(len(nav)), key=lambda k: nav[k] / max(nav[:k+1]))
        peak = nav.index(max(nav[:trough+1]))
        high = max(range(len(nav)), key=lambda k: nav[k] / min(nav[:k+1]))
        low = nav.index(min(nav[:high+1]))
        loss, gain = ({"sid": key, "pnl_cny": v, "industry": "虚构行业", "trade_count": 2}
                      for key, v in (("SIM-L", -800), ("SIM-G", 1200)))
        full = windows["S1"]["full"]
        monthly = archive["tiers"]["S1"]["monthly"]
        wins = sum(r["excess_h00852_lower"] > 0 for r in monthly)
        analytics = {
            "delisted_audit": {"st_buys": 0, "delisted_at_buy_count": 0, "eventually_delisted_ever_bought_count": 0},
            "interval_analytics": {
                "max_drawdown_interval": {"peak_date": dates[peak], "trough_date": dates[trough],
                                          "drawdown_pct": 100 * full["max_drawdown_lower"]},
                "max_gain_interval": {"start_date": dates[low], "end_date": dates[high],
                                      "gain_pct": (nav[high] / nav[low] - 1) * 100}},
            "stock_pnl_extremes": {"worst_loss_stock": loss, "best_gain_stock": gain,
                                   "top5_loss_stocks": [loss], "top5_gain_stocks": [gain]},
            "robustness_diagnostics": {
                "positive_excess_years": int(full["excess_h00852_lower"] > 0),
                "monthly_stability": {"excess_win_rate_h00852": wins / len(monthly)},
                "yearly_breakdown": {str(year): {"start_date": days[0], "end_date": days[-1],
                    "return_pct": (nav[-1]-1)*100, "sharpe": full["sharpe_lower"], "max_dd_pct": full["max_drawdown_lower"]*100}},
                "capital_tier_robustness": {k: {"annualized_return_pct": v["full"]["cagr_lower"]*100,
                    "sharpe": v["full"]["sharpe_lower"], "max_drawdown_pct": v["full"]["max_drawdown_lower"]*100}
                    for k, v in windows.items()},
                "robustness_scorecard": {"items": [{"dimension": "合成示意", "criterion": "未作准入判断", "passed": None}]}},
            "correlation_audit": {"max_alpha_corr_in_bank": {"strategy_id": ids[1-idx], "value": .12}},
        }
        audits[sid] = f"audits/{sid}.json"
        write(audits[sid], {"strategy_id": sid, "analytics": analytics})
    write("windows.csv", rows)
    write("registry.json", {"schema": "v9_strategy_registry_v1", "strategies": records})
    write("correlation.json", {"strategy_ids": ids, "common_days": len(days),
          "start_date": days[0], "end_date": days[-1], "raw": [[1, .15], [.15, 1]], "alpha": [[1, .12], [.12, 1]]})
    manifest = {"schema": SCHEMA, "version": f"demo-{year}", "source": "合成报表演示", "synthetic": True,
                "registry": "registry.json", "windows": "windows.csv", "benchmarks": "benchmarks.csv",
                "curves": curves, "analytics": audits, "correlation": "correlation.json"}
    write("report.json", manifest)
    return manifest


