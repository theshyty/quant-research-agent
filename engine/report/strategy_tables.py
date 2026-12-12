"""策略总表。保留 v9 原登记器的 CSV 展开与分节 Markdown 输出。"""

from __future__ import annotations

from collections import Counter
import csv
from html import escape
import io
import json

CHECK_WINDOWS = ("full", "test_cont", "test_standalone")
STATUS = ("active", "watch", "pending_small_check", "archived_ref")
MAIN_WINDOWS = ("full", "dev", "test_cont", "test_standalone", "stress_50m_2x")
WINDOW_LABELS = dict(zip(MAIN_WINDOWS, ("Full", "Dev", "连续 Test", "独立 Test", "S4 Full")))
TRADING_KEYS = (
    "universe", "target_holdings", "avg_holdings_median", "weighting", "rebalance_rule", "caps", "exit_rule",
    "regime_rule", "execution_clock", "initial_cash_cny", "fee_model", "st_buys", "unquoted_peak_ratio", "valuation_tier",
)


def model_archive_label(spec):
    artifact = spec.get("model_artifacts") or {}
    status = artifact.get("status")
    if not status:
        return "未提供"
    if status == "archived":
        if artifact.get("fold_count") is None or artifact.get("total_size_mb") is None:
            return "标记已归档，未提供明细"
        return f"已归档（{artifact['fold_count']}折 / {artifact['total_size_mb']:.2f} MB）"
    if status == "waived":
        return "未归档（显式豁免）"
    if status == "legacy_not_archived" or spec["status"] == "active":
        return "历史未归档"
    return "待归档"


def analytics_summary(spec):
    """CSV 和 Markdown 共用策略主账户的分析摘要。"""
    analytics = spec.get("analytics")
    if not analytics:
        return {}
    audit, intervals, stocks, robust = (analytics.get(key) or {} for key in (
        "delisted_audit", "interval_analytics", "stock_pnl_extremes", "robustness_diagnostics"))
    dd = intervals.get("max_drawdown_interval") or {}
    gain = intervals.get("max_gain_interval") or {}
    nearest = (analytics.get("correlation_audit") or {}).get("max_alpha_corr_in_bank") or {}
    win = (robust.get("monthly_stability") or {}).get("excess_win_rate_h00852")

    def stock_label(row):
        return f"{row['sid']} / {row['pnl_cny']:+,.2f} 元" if row and row.get("sid") and row.get("pnl_cny") is not None else None

    def interval(row, first, last, value):
        if all(row.get(k) is not None for k in (first, last, value)):
            return f"{row[first]} ~ {row[last]} ({row[value]:+.2f}%)"

    return {
        "退市股买入": audit.get("delisted_at_buy_count"),
        "事后退市曾买股数": audit.get("eventually_delisted_ever_bought_count"),
        "最大回撤区间": interval(dd, "peak_date", "trough_date", "drawdown_pct"),
        "最大盈利区间": interval(gain, "start_date", "end_date", "gain_pct"),
        "最大亏损个股": stock_label(stocks.get("worst_loss_stock")),
        "最大盈利个股": stock_label(stocks.get("best_gain_stock")),
        "正超额年份": robust.get("positive_excess_years"),
        "中证1000超额月胜率": f"{win:.2%}" if win is not None else None,
        "库内最大纯 Alpha 相关": (f"{nearest['value']:.6f} / {nearest['strategy_id']}"
                          if nearest.get("value") is not None and nearest.get("strategy_id") else None),
    }


def _summary(records):
    counts = Counter(record["status"] for record in records)
    missing = [r["strategy_id"] for r in records if (r["metrics"].get("stress_50m_2x") or {}).get("status") != "completed"]
    return {
        "strategy_count": len(records), "status_counts": {status: counts[status] for status in STATUS},
        "small_account_completed": sum(record["small_account_100w"]["status"] == "completed" for record in records),
        "stress_completed": len(records) - len(missing), "stress_not_measured": missing,
        "analytics_completed": sum(record.get("analytics") is not None for record in records),
    }


def _flatten(record, prefix=""):
    for key, value in record.items():
        heading = f"{prefix}{key}"
        if isinstance(value, dict):
            yield from _flatten(value, f"{heading}.")
        elif isinstance(value, (list, bool)):
            yield heading, json.dumps(value, ensure_ascii=False)
        else:
            yield heading, value


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def _csv_bytes(records):
    summaries = [analytics_summary(record) for record in records]
    rows = [dict(_flatten(record)) | {"模型参数存档": model_archive_label(record)} | summary
            for record, summary in zip(records, summaries, strict=True)]
    keys = list(dict.fromkeys(key for row in rows for key in row))
    headings = ["strategy_id", "strategy_name", "status", "模型参数存档", *next((summary for summary in summaries if summary), {})]
    keys = headings + [key for key in keys if key not in headings]
    with io.StringIO(newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(map(_csv_cell, keys))
        for row in rows:
            writer.writerow(_csv_cell(row.get(key)) for key in keys)
        return output.getvalue().encode("utf-8-sig")


def _table(columns, rows):
    def cell(value):
        if value is None:
            return "—"
        if isinstance(value, dict):
            value = "；".join(f"{key}={detail if detail is not None else '未披露'}" for key, detail in value.items())
        text = escape(str(value), quote=False).replace("&gt;", ">").replace("\\", "\\\\").replace("[", r"\[")
        return text.replace("|", r"\|").replace("\r", " ").replace("\n", " ")

    def line(items):
        return "| " + " | ".join(cell(item) for item in items) + " |"

    return "\n".join([line(columns), line(["---"] * len(columns)), *(line(row) for row in rows)])


def _percentage(value):
    return "—" if value is None else f"{value:.4%}"


def _performance_row(record):
    record = record or {}
    return [*(_percentage(record.get(k)) for k in ("cagr_lower", "cagr_upper", "excess_h00852_lower",
                                                     "excess_h00300_lower", "max_drawdown_lower")),
            *(record.get(k) for k in ("sharpe_lower", "calmar_lower", "turnover_ann", "cost_cny"))]


def _md_bytes(records, correlation_matrix=None, pruned_count=0):
    perf_columns = ("年化下界", "年化上界", "1000全收益超额", "300全收益超额", "最大回撤下界", "夏普下界", "Calmar下界", "年单边换手", "总费用（元）")
    main_rows, window_rows, trading_rows, stress_rows, factor_rows = [], [], [], [], []
    for spec in records:
        sid, metrics = spec["strategy_id"], spec["metrics"]
        split, trading, evidence = spec["split"], spec["trading_setup"], spec["small_account_100w"]
        main_rows.append([sid, spec["strategy_name"], spec["strategy_type"], spec["status"], spec["tier_badge"],
                          spec["model_family"], model_archive_label(spec), spec["factor_count"], spec["factor_summary"],
                          *_performance_row(metrics["full"])])
        train = f"{split['train_start']} ~ {split['train_end']}" if split.get("train_start") else None
        window_rows.append([sid, "Train（无账户绩效）", train, None, *[None] * len(perf_columns)])
        bridge = f"{split['embargo_start']} ~ {split['embargo_end']}" if split.get("embargo_start") else "无独立承接隔离窗"
        window_rows.append([sid, "承接隔离（无单列绩效）", bridge, None, *[None] * len(perf_columns)])
        for window in MAIN_WINDOWS[:-1]:
            record = metrics[window]
            if record is not None:
                window_rows.append([sid, WINDOW_LABELS[window], f"{record['window_start']} ~ {record['window_end']}",
                                    record.get("account_mode"), *_performance_row(record)])
        trading_rows.append([sid, *(trading[key] if key != "target_holdings" or trading[key] is not None
                                    else trading["target_holdings_rule"] for key in TRADING_KEYS[:-2]),
                             _percentage(trading["unquoted_peak_ratio"]), trading["valuation_tier"]])
        stress = metrics.get("stress_50m_2x") or {}
        stress_rows.append([sid, "5,000万 / 2×", "Full", stress.get("status"),
                            f"{stress['window_start']} ~ {stress['window_end']}" if stress.get("window_start") else None,
                            _percentage(stress.get("cagr_lower")), _percentage(stress.get("cagr_upper")),
                            _percentage(stress.get("excess_h00852_lower")), _percentage(stress.get("max_drawdown_lower")),
                            stress.get("sharpe_lower"), stress.get("avg_holdings_median"), stress.get("turnover_ann"), stress.get("cost_cny"),
                            _percentage(stress.get("unquoted_peak_ratio")), None, None, None, stress.get("st_buys"), (stress.get("source") or {}).get("reason")])
        for arm in ("top10", "top20"):
            for window in CHECK_WINDOWS:
                record = (evidence[arm] or {}).get(window)
                reference = record or metrics[window]
                if not reference:
                    continue
                row = [sid, f"100万 / {arm.title()}", WINDOW_LABELS[window], evidence["status"],
                       f"{reference['window_start']} ~ {reference['window_end']}"]
                if record is None:
                    row.extend([None] * 13)
                    row.append("仅作头部 Alpha 浓度诊断，待实测" if evidence["diagnostic_only"] else "待实测")
                else:
                    robustness = evidence.get("robustness") or {}
                    assessment = robustness.get(arm, {}).get("windows", {}).get(window, {}).get("verdict", "未提供")
                    row.extend([_percentage(record.get(key)) for key in ("cagr_lower", "cagr_upper", "excess_h00852_lower", "max_drawdown_lower")])
                    row.extend([record.get(key) for key in ("sharpe_lower", "avg_holdings", "turnover_ann", "cost_cny")])
                    row.extend([_percentage(record.get("unquoted_peak_ratio")), record.get("days_over_5pct"), record.get("days_over_10pct"),
                                _percentage(record.get("min_commission_increment_share_of_fees")), record.get("st_buys"),
                                f"{record.get('valuation_tier') or '—'}；{assessment}" + ("（仅供诊断）" if evidence["diagnostic_only"] else "")])
                stress_rows.append(row)
        factor_rows.append([sid, spec["factor_source"], spec["factor_count"], "、".join(spec["factor_list"])])

    counts = _summary(records)
    sections = [
        "# v9 策略库汇总总表",
        f"共 {len(records)} 条；小账户完成 {counts['small_account_completed']} 条；同配置 S4 实测 {counts['stress_completed']} 条。"
        " — 表示未实测或不适用，不代表 0。超额为同窗年化百分点差。",
        "## 表 1｜核心业绩与模型因子（主账户 Full）",
        _table(("策略 ID", "策略", "类型", "状态", "历史定位", "模型", "模型参数存档", "因子数", "因子摘要", *perf_columns), main_rows),
        "## 表 2｜训练切分与主账户分窗",
        _table(("策略 ID", "窗口", "日期", "账户", *perf_columns), window_rows),
        "## 表 3｜持仓、交易、风控与费用",
        _table(("策略 ID", "股票池", "目标持股", "Full 实际持股中位", "配权", "换仓", "集中度限制", "退出", "体制", "撮合时钟",
                "主测资金（元）", "费用模型", "ST 买单", "未报价峰值", "估值分级"), trading_rows),
        "## 表 4｜同配置容量压测与小账户集中持仓对照",
        _table(("策略 ID", "情景", "窗口", "实测状态", "日期", "年化下界", "年化上界", "1000全收益超额", "最大回撤下界", "夏普下界",
                "持股（S4中位／小账户平均）", "年单边换手", "总费用（元）", "未报价峰值", ">5%天数", ">10%天数", "最低佣金增量/总费用",
                "ST 买单", "备注"), stress_rows),
        "## 表 5｜完整因子清单",
        _table(("策略 ID", "因子来源", "因子数", "因子 ID（建模顺序）"), factor_rows),
    ]
    analytics = [(row["strategy_id"], analytics_summary(row)) for row in records if row.get("analytics")]
    if analytics:
        columns = tuple(analytics[0][1])
        sections.extend(("## 表 6｜区间、个股与稳健性摘要（主账户 Full）",
                         _table(("策略 ID", *columns), ([sid, *(summary[col] for col in columns)] for sid, summary in analytics))))
    if correlation_matrix and correlation_matrix["common_days"] > 0:
        ids = correlation_matrix["strategy_ids"]
        sections.extend((
            "## 现役策略日收益相关性",
            f"共同收益日 {correlation_matrix['common_days']} 日（{correlation_matrix['start_date']} 至 "
            f"{correlation_matrix['end_date']}）。历史移除 {pruned_count} 项。纯 Alpha 为相对于中证1000全收益日收益的 OLS 残差。",
        ))
        for key, title in (("raw", "原始日收益"), ("alpha", "纯 Alpha 日收益")):
            sections.extend((f"### {title}", _table(("策略 ID", *ids), (
                [sid, *(f"{value:.6f}" if value is not None else None for value in row)]
                for sid, row in zip(ids, correlation_matrix[key], strict=True)))))
    personal = [(s["strategy_id"], s["personal"]) for s in records if "personal" in s]
    if personal:
        sections.extend(("## 个人登记与候选诊断",
                         "保留用户给出的成本与基准口径。自备净值不归入任何实测资金档。",
                         _table(("策略 ID", "规则", "基准", "成本口径", "所选候选", "候选数", "有效试验数",
                                 "PBO", "DSR", "F2", "报告状态"),
                                ([sid, *(row.get(k) for k in ("rules", "benchmark", "cost", "selected",
                                  "n_candidates", "N_eff", "pbo", "dsr", "F2", "status"))] for sid, row in personal))))
    return ("\n\n".join(sections) + "\n").encode("utf-8")

