"""独立评估信号长表；只计算输入标签的诊断，不判定因子准入。"""

import argparse
import csv
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from engine.screen.labels import group_returns, hac, rank_ic


@dataclass(frozen=True)
class FactorEvaluation:
    """每日 IC、分组观测均值、应有/实评数量及可序列化汇总。"""

    daily_ic: pd.DataFrame
    group_returns: pd.DataFrame
    group_counts: pd.DataFrame
    summary: dict


def _eligible(value):
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "false", "0", "1"):
        return value.lower() in ("true", "1")
    raise ValueError("eligible 须为无缺失的布尔值或整数 0/1")


def _input_table(frame):
    """在长表边界核对日期、证券主键、数值及资格，不推断标签成熟日。"""
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("输入须为 pandas DataFrame")
    required = ["signal_date", "sid", "score", "label"]
    if not frame.columns.is_unique:
        raise ValueError("输入列名不得重复")
    missing = [name for name in required if name not in frame]
    if missing:
        raise ValueError(f"输入缺少字段：{', '.join(missing)}")
    if frame.empty:
        raise ValueError("输入没有记录")
    table = frame[required + (["eligible"] if "eligible" in frame else [])].copy()

    # 日期不接受整数或带时区/日内时钟，避免把编码误读为纳秒时间戳。
    values = table["signal_date"]
    if values.isna().any() or not values.map(lambda v: isinstance(v, (str, date, pd.Timestamp))).all():
        raise ValueError("signal_date 须为 YYYY-MM-DD 字符串或无时区日期列，不得缺失")
    string_dates = values[values.map(lambda v: isinstance(v, str))]
    if len(string_dates) and not string_dates.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all():
        raise ValueError("signal_date 字符串须严格使用 YYYY-MM-DD，不含时钟或时区")
    try:
        dates = pd.to_datetime(values, errors="raise", format="%Y-%m-%d" if len(string_dates) == len(values) else None)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("signal_date 含无效日期或混合时区") from exc
    if not pd.api.types.is_datetime64_any_dtype(dates.dtype) or dates.dt.tz is not None:
        raise ValueError("signal_date 须为无时区日期")
    if dates.ne(dates.dt.normalize()).any():
        raise ValueError("signal_date 不得包含日内时钟")
    table["signal_date"] = dates

    # 数字型证券代码已无法证明保留过前导零，要求提供方按字符串交付。
    securities = table["sid"]
    if not securities.map(lambda v: isinstance(v, str) and bool(v) and v == v.strip()).all():
        raise ValueError("sid 须为无首尾空白的非空字符串；请保留前导零")
    if table.duplicated(["signal_date", "sid"]).any():
        raise ValueError("主键 signal_date + sid 重复")

    for name in ("score", "label"):
        values = table[name]
        if values.map(lambda v: isinstance(v, (bool, np.bool_, complex, np.complexfloating))).any():
            raise ValueError(f"{name} 须为实数或缺失值，不接受布尔值或复数")
        values = values.map(
            lambda v: np.nan if isinstance(v, str) and v.strip().lower() in ("", "nan", "na", "null", "none") else v
        )
        try:
            numeric = pd.to_numeric(values, errors="raise").to_numpy(dtype=float, na_value=np.nan)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"{name} 含无法解析的实数") from exc
        if np.isinf(numeric).any():
            raise ValueError(f"{name} 不允许正负无穷；缺失标签须留空，不能填 0")
        table[name] = numeric

    table["eligible"] = table["eligible"].map(_eligible) if "eligible" in table else True
    return table.sort_values(["signal_date", "sid"]).reset_index(drop=True)


def evaluate_factor(frame, *, horizon, direction, groups=3):
    """评估已按信号日对齐的成熟 H 日收益小数，方向只作用于 score。

    未成熟或不可评价的 label 必须缺失。输入须保留每个信号交易日，
    包括整日缺失标签的记录；本入口不能证明标签时点、PIT 或样本切分。
    group_returns 是组内已观测标签的均值，结合 group_counts 阅读，
    不能当作缺失资产已成交的组合收益。H 不用于重算或移动标签。
    """
    if isinstance(horizon, (bool, np.bool_)) or not isinstance(horizon, (int, np.integer)) or horizon < 1:
        raise ValueError("horizon 须为正整数交易日")
    if isinstance(direction, (bool, np.bool_)) or not isinstance(direction, (int, np.integer)) or direction not in (-1, 1):
        raise ValueError("direction 须为事前确定的整数 -1 或 1")
    if isinstance(groups, (bool, np.bool_)) or not isinstance(groups, (int, np.integer)) or groups < 2:
        raise ValueError("groups 须为至少 2 的整数")
    horizon, direction, groups = int(horizon), int(direction), int(groups)
    table = _input_table(frame)

    # 不因未来标签缺失改变分组；不存在的证券日期组合没有资格。
    score = table.pivot(index="signal_date", columns="sid", values="score") * direction
    labels = table.pivot(index="signal_date", columns="sid", values="label").reindex_like(score)
    eligible = table.pivot(index="signal_date", columns="sid", values="eligible").reindex_like(score).eq(True)
    daily_ic = rank_ic(score, labels, eligible, return_diagnostics=True)
    if int(daily_ic["common"].sum()) == 0:
        raise ValueError("没有同时具备资格、分数和成熟标签的样本；不会生成绩效结果")

    # 复用原统计定义；空组、缺标签日及不可定义的 IC 保留 NaN。
    try:
        with np.errstate(over="raise", invalid="raise"):
            returns, expected, observed = group_returns(score, labels, eligible, groups, return_counts=True)
            if np.isinf(returns.to_numpy()).any():
                raise ValueError("分组均值溢出；label 须使用有限的收益小数单位")
            returns["high_minus_low"] = returns.iloc[:, -1] - returns.iloc[:, 0]
            ic_summary = hac(daily_ic["ic"], horizon)
            return_summary = {name: hac(returns[name], horizon) for name in returns}
    except FloatingPointError as exc:
        raise ValueError("score 或 label 的量级导致统计溢出；收益须使用有限的小数单位") from exc

    # 把应有数量与实际观察数量并列，避免遗漏标签被解释为零收益。
    counts = expected.rename_axis(columns="group").stack().rename("expected").to_frame()
    counts["observed"] = observed.rename_axis(columns="group").stack()
    counts = counts.reset_index()
    summary = {
        "schema_version": 1,
        "kind": "factor_diagnostics",
        "horizon": horizon,
        "direction": direction,
        "groups": groups,
        "label_unit": "decimal_return",
        "input": {
            "rows": len(table),
            "dates": len(score),
            "securities": len(score.columns),
            "start": score.index[0].strftime("%Y-%m-%d"),
            "end": score.index[-1].strftime("%Y-%m-%d"),
        },
        "coverage": {
            "eligible_rows": int(daily_ic["eligible"].sum()),
            "scored_eligible_rows": int(daily_ic["natural_scores"].sum()),
            "common_rows": int(daily_ic["common"].sum()),
            "missing_labels_on_scored_eligible": int((daily_ic["natural_scores"] - daily_ic["common"]).sum()),
            "dates_without_common": int(daily_ic["common"].eq(0).sum()),
            "dates_with_ic": int(daily_ic["ic"].notna().sum()),
            "incomplete_group_days": int(counts["observed"].lt(counts["expected"]).sum()),
        },
        "ic": ic_summary,
        "group_returns": return_summary,
        "limitations": [
            "label 是提供方声明已成熟的未来收益小数；本入口不认证标签时点、PIT 或样本切分。",
            "输入须保留完整信号交易日轴；缺标签日期不删除，缺失值不填零。",
            "分组依据有资格的定向分数；收益仅平均组内已观察标签，缺失和空组数量见 group_counts.csv。",
            "方向由调用者事前指定，不按结果翻转；分组收益不是扣费可交易回测，也不是准入结论。",
            "HAC 复用现有函数，maxlags=max(5,horizon)，不是规范中所有检验的通用替代。",
        ],
    }
    return FactorEvaluation(daily_ic, returns, counts, summary)


def read_input(path):
    """读取 CSV/Parquet；CSV 的日期和证券不作数值推断，数值缺失交给统一校验。"""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            header = next(csv.reader(stream), [])
        if len(header) != len(set(header)):
            raise ValueError("CSV 列名不得重复")
        return pd.read_csv(
            path, encoding="utf-8-sig", dtype={"signal_date": "string", "sid": "string"},
            keep_default_na=False,
        )
    if path.suffix.lower() in (".parquet", ".pq"):
        return pd.read_parquet(path)
    raise ValueError("input 只支持 .csv、.parquet 或 .pq 文件")


def write_result(result, out, *, input_frame=None):
    """写入一个新目录，不覆盖已有目录；可将合成演示输入同时交付。"""
    # 先完成序列化；无有效样本或非法 JSON 不留下看似成功的结果目录。
    files = {
        "daily_ic.csv": result.daily_ic.to_csv(index_label="signal_date", date_format="%Y-%m-%d", lineterminator="\n"),
        "group_returns.csv": result.group_returns.to_csv(index_label="signal_date", date_format="%Y-%m-%d", lineterminator="\n"),
        "group_counts.csv": result.group_counts.to_csv(index=False, date_format="%Y-%m-%d", lineterminator="\n"),
        "summary.json": json.dumps(result.summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    }
    if input_frame is not None:
        files["input.csv"] = input_frame.to_csv(index=False, date_format="%Y-%m-%d", lineterminator="\n")
    out = Path(out)
    try:
        out.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise FileExistsError(f"输出目录已存在，不覆盖：{out}；请指定新目录") from exc
    for name, content in files.items():
        with (out / name).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
    return {name: out / name for name in files}


def demo_input():
    """固定种子的纯合成样例；展示缺失标签和资格，不能用于评价市场收益。"""
    rng = np.random.default_rng(2026)
    dates = pd.bdate_range("2024-01-02", periods=24)
    score = rng.normal(size=(len(dates), 12))
    labels = 0.01 * score + rng.normal(0, 0.02, size=score.shape)
    labels[3, 2] = np.nan
    labels[9, 8] = np.nan
    labels[-2:] = np.nan
    eligible = np.ones(score.shape, dtype=bool)
    eligible[::4, -1] = False
    return pd.DataFrame({
        "signal_date": dates.repeat(score.shape[1]),
        "sid": np.tile([f"{i:06d}" for i in range(1, score.shape[1] + 1)], len(dates)),
        "score": score.ravel(),
        "label": labels.ravel(),
        "eligible": eligible.ravel(),
    })


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="评估信号日长表的 IC、分组观测收益与覆盖数，不连接数据库或判定准入。",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="用纯合成数据生成可替换 input.csv 和结果")
    demo.add_argument("--out", required=True, help="不存在的新输出目录")
    run = commands.add_parser("run", help="评估使用者自备的 CSV 或 Parquet")
    run.add_argument("--input", required=True, help="signal_date,sid,score,label，可选 eligible")
    run.add_argument("--horizon", required=True, type=int, help="已提供标签的正整数交易日期限；不移动标签")
    run.add_argument("--direction", required=True, type=int, choices=(-1, 1), help="事前确定的分数方向")
    run.add_argument("--groups", type=int, default=3, help="分组数，至少 2，默认 3")
    run.add_argument("--out", required=True, help="不存在的新输出目录")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            frame = demo_input()
            result = evaluate_factor(frame, horizon=5, direction=1, groups=3)
            result.summary["data_origin"] = "synthetic_demo"
            result.summary["demo_seed"] = 2026
            files = write_result(result, args.out, input_frame=frame)
        else:
            frame = read_input(args.input)
            result = evaluate_factor(frame, horizon=args.horizon, direction=args.direction, groups=args.groups)
            files = write_result(result, args.out)
    except (OSError, ValueError, TypeError, ImportError) as exc:
        parser.exit(2, f"factor_eval: {exc}\n")
    print(f"已写入 {len(files)} 个文件；{result.summary['coverage']['dates_with_ic']} 个日期可计算 IC。")
    print(f"汇总：{files['summary.json']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
