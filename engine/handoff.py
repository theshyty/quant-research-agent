"""可选的 v9 预测文件交接；不连接数据库、不调度研究，也不签发研究授权。"""

from __future__ import annotations

import argparse
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq


class HandoffError(ValueError):
    """输入或接收条件不满足交接契约。"""


def _date(value: Any, field: str) -> str:
    if isinstance(value, date) and not isinstance(value, datetime):
        value = value.isoformat()
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise HandoffError(f"{field} 必须为 YYYY-MM-DD 日期")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise HandoffError(f"{field} 不是有效日期: {value}") from exc


def _timestamp(value: Any, field: str) -> datetime:
    pattern = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise HandoffError(f"{field} 必须含时间和 UTC 偏移，例如 2024-01-02T16:00:00+08:00")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HandoffError(f"{field} 不是有效时间: {value}") from exc


def _fingerprint(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _manifest_digest(manifest: dict) -> str:
    unsigned = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    encoded = json.dumps(unsigned, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return sha256(encoded).hexdigest()


def _manifest_fields(pairs: list) -> dict:
    # 禁止让第二个同名字段静默覆盖先前登记的已见区间或用途。
    result = {}
    for name, value in pairs:
        if name in result:
            raise HandoffError(f"清单字段重复: {name}")
        result[name] = value
    return result


def _check_manifest(manifest: Any) -> dict:
    if not isinstance(manifest, dict):
        raise HandoffError("manifest 必须为 JSON 对象")
    required = {"schema_version", "delivery_id", "view_version", "view_sha256", "factor_ids",
                "bucket", "lifecycle_status", "pit_status", "seen_range", "supported_use", "direction"}
    missing = sorted(required - manifest.keys())
    if missing:
        raise HandoffError(f"manifest 缺字段: {', '.join(missing)}")
    if manifest["schema_version"] != "v9":
        raise HandoffError("schema_version 必须为 v9")
    for field in ("delivery_id", "view_version", "bucket", "lifecycle_status", "pit_status"):
        if not isinstance(manifest[field], str) or not manifest[field].strip():
            raise HandoffError(f"{field} 必须为非空字符串；未知状态请明确填写 unknown")
    if not isinstance(manifest["view_sha256"], str) or not re.fullmatch(r"[0-9a-fA-F]{64}", manifest["view_sha256"]):
        raise HandoffError("view_sha256 必须为 64 位十六进制 SHA-256")
    for field in ("factor_ids", "supported_use"):
        values = manifest[field]
        if (not isinstance(values, list) or not values
                or any(not isinstance(item, str) or not item.strip() for item in values)
                or len(values) != len(set(values))):
            raise HandoffError(f"{field} 必须为非空且不重复的字符串数组")
    if type(manifest["direction"]) is not int or manifest["direction"] != 1:
        raise HandoffError("direction 必须为整数 +1；发送前对齐高分看多，工具不会翻转分数")
    seen = manifest["seen_range"]
    if seen is not None:
        if not isinstance(seen, list) or len(seen) != 2:
            raise HandoffError("seen_range 必须为 [起始日, 最后已见日] 闭区间；未知填 null")
        first, last = (_date(seen[0], "seen_range[0]"), _date(seen[1], "seen_range[1]"))
        if first > last:
            raise HandoffError("seen_range 起始日不能晚于结束日")
    return dict(manifest)


def _predictions(frame: pd.DataFrame) -> pd.DataFrame:
    # 交接只带预测；多余标签、订单等列不静默混入工件。
    required = {"signal_date", "sid", "score", "horizon", "available_at", "earliest_use_at"}
    allowed = required | {"scope_id"}
    if required - set(frame.columns):
        raise HandoffError(f"预测表缺字段: {', '.join(sorted(required - set(frame.columns)))}")
    if set(frame.columns) - allowed:
        raise HandoffError(f"预测表含未约定字段: {', '.join(sorted(set(frame.columns) - allowed))}")
    if frame.empty:
        raise HandoffError("预测表不能为空")
    data = frame.copy()
    if "scope_id" not in data:
        data["scope_id"] = None
    for column in ("sid", "scope_id"):
        values = []
        for item in data[column]:
            if pd.isna(item) or item == "":
                values.append(None)
            elif isinstance(item, str) and item.strip() == item:
                values.append(item)
            else:
                raise HandoffError(f"{column} 必须是字符串或空值，证券代码须保留前导零")
        data[column] = values
    market = data["sid"].isna()
    if data.loc[market, "scope_id"].isna().any():
        raise HandoffError("市场级信号 sid 为空时必须填写 scope_id")
    data["signal_date"] = [_date(value, "signal_date") for value in data["signal_date"]]
    for name in ("score", "horizon"):
        if pd.api.types.is_bool_dtype(data[name]) or pd.api.types.is_complex_dtype(data[name]):
            raise HandoffError(f"{name} 须为实数，不接受布尔值或复数")
    try:
        scores = pd.to_numeric(data["score"], errors="raise").to_numpy(dtype=np.float64)
        horizons = pd.to_numeric(data["horizon"], errors="raise").to_numpy(dtype=np.float64)
    except (ValueError, TypeError) as exc:
        raise HandoffError("score 和 horizon 必须为数值") from exc
    if not np.isfinite(scores).all() or np.any(np.abs(scores) > np.finfo(np.float32).max):
        raise HandoffError("score 必须为 float32 可表示的有限数值；不填零替代缺失值")
    if (not np.isfinite(horizons).all() or np.any(horizons <= 0)
            or np.any(horizons != np.floor(horizons)) or np.any(horizons > np.iinfo(np.int32).max)):
        raise HandoffError("horizon 必须为正整数，单位为交易日")
    data["score"] = scores.astype(np.float32)
    data["horizon"] = horizons.astype(np.int32)
    for mask, key in ((~market, "sid"), (market, "scope_id")):
        if data.loc[mask].duplicated(["signal_date", key, "horizon"]).any():
            raise HandoffError(f"重复主键: signal_date + {key} + horizon；独立信号请分包")
    available, earliest = [], []
    for signal, known, usable in zip(data["signal_date"], data["available_at"], data["earliest_use_at"]):
        known_time = _timestamp(known, "available_at")
        use_time = _timestamp(usable, "earliest_use_at")
        if known_time.date().isoformat() < signal:
            raise HandoffError("available_at 的本地日期不能早于 signal_date")
        if use_time < known_time:
            raise HandoffError("earliest_use_at 不能早于 available_at")
        available.append(known_time.isoformat())
        earliest.append(use_time.isoformat())
    data["available_at"], data["earliest_use_at"] = available, earliest
    columns = ["signal_date", "sid", "scope_id", "score", "horizon", "available_at", "earliest_use_at"]
    return data[columns].reset_index(drop=True)


def pack(input_path: str | Path, manifest_path: str | Path, out_dir: str | Path) -> dict:
    """把 CSV/Parquet 预测表与来源清单打包到新目录；原文件只读。"""
    source, destination = Path(input_path), Path(out_dir)
    raw = Path(manifest_path).read_text(encoding="utf-8-sig")
    manifest = _check_manifest(json.loads(raw, object_pairs_hook=_manifest_fields))
    if source.suffix.lower() == ".csv":
        frame = pd.read_csv(source, dtype={"sid": "string", "scope_id": "string",
                                          "signal_date": "string", "available_at": "string",
                                          "earliest_use_at": "string"}, keep_default_na=False)
    elif source.suffix.lower() in {".parquet", ".pq"}:
        frame = pd.read_parquet(source)
    else:
        raise HandoffError("输入只支持 .csv 或 .parquet/.pq")
    data = _predictions(frame)
    # 先验证全部输入，再创建新目录；存在的目录一律保留且拒绝覆盖。
    destination.mkdir(parents=True, exist_ok=False)
    predictions = destination / "predictions.parquet"
    table = pa.Table.from_pandas(data, preserve_index=False)
    pq.write_table(table, predictions, compression="zstd")
    manifest.update({"direction": 1, "predictions_sha256": _fingerprint(predictions),
                     "prediction_range": [data["signal_date"].min(), data["signal_date"].max()],
                     "horizons": sorted(int(value) for value in data["horizon"].unique()),
                     "row_count": len(data), "score_dtype": "float32", "compression": "zstd"})
    manifest["manifest_sha256"] = _manifest_digest(manifest)
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    columns = {
        "signal_date": "YYYY-MM-DD，信号日；不证明该日是实际交易日。",
        "sid": "证券标识字符串，保留前导零；市场级信号为空。",
        "scope_id": "市场级适用范围字符串；证券级可空。",
        "score": "float32，已对齐为高分看多；工具不重新翻转。",
        "horizon": "正整数，标签期限，单位为交易日。",
        "available_at": "含 UTC 偏移的 ISO 时间，发送方声明实际可知时刻。",
        "earliest_use_at": "含 UTC 偏移的 ISO 时间，发送方声明最早允许使用时刻。",
    }
    fields = "\n".join(f"| `{key}` | {value} |" for key, value in columns.items())
    notes = f"""# 预测交付说明

交付标识：`{manifest['delivery_id']}`。这是可选文件交接，不启动任何研究系统。

| 字段 | 含义与单位 |
| --- | --- |
{fields}

证券级主键为 `signal_date + sid + horizon`；市场级为 `signal_date + scope_id + horizon`。
独立信号若共用这些键必须分包。分数如何转为持仓由接收方自行决定。

预测文件 SHA-256：`{manifest['predictions_sha256']}`。
来源视图 SHA-256：`{manifest['view_sha256']}`，与预测文件指纹是不同对象。
清单自身的校验和只能发现内容改变，不能认证发送方；应通过可信渠道保留原清单指纹。

`seen_range` 表示训练、选型和校准等全部已见区间的保守闭区间；null 表示未知，不能用于独立 Test 核验。
`pit_status`、用途和时钟均为发送方声明。工具不查行情、交易日历、证券映射或真实生成记录，不认证 PIT 或研究有效性。
用接收方自己的视图版本/指纹、用途与 Test 起止日运行 verify；重叠必须退回，不能把同窗改名为独立证据。
若只作开发使用，应明确填写开发用途并另行记录接收决定，不提供跳过冲突的开关。

## 反馈模板

交付 ID 与指纹：<分别填写视图、预测、清单指纹>
目标用途与期限：<填写>
信号可知时刻与拟下单时刻：<填写>
已见区间与冻结窗口：<交集及处理>
接收决定：<可接收 / 仅开发使用 / 待补证 / 退回>
待核查现象：<预期、实际、影响范围与样例主键>
发送方回复：<结论与修订交付 ID>

指纹改变、缺字段、重复键或时间冲突时保留原件，向发送方索取修订的新包；不要原地修清单来掩盖问题。
交易费用、权重和换手问题由策略端独立处理。任何反馈都不会自动开启另一系统的任务。
"""
    (destination / "交付说明.md").write_text(notes, encoding="utf-8")
    return {"status": "packed", "bundle": str(destination), "delivery_id": manifest["delivery_id"],
            "rows": len(data), "predictions_sha256": manifest["predictions_sha256"],
            "manifest_sha256": manifest["manifest_sha256"], "research_authorization": False}


def _verify_and_read(
    bundle_dir: str | Path, *, expected_view_version: str | None = None,
    expected_view_sha256: str | None = None, purpose: str | None = None,
    test_start: str | None = None, test_end: str | None = None,
    start: str | None = None, end: str | None = None, horizon: int | None = None,
    sid: str | None = None, scope_id: str | None = None, use_at: str | None = None,
) -> tuple[pd.DataFrame, dict]:
    directory = Path(bundle_dir)
    raw = (directory / "manifest.json").read_text(encoding="utf-8-sig")
    manifest = _check_manifest(json.loads(raw, object_pairs_hook=_manifest_fields))
    if manifest.get("manifest_sha256") != _manifest_digest(manifest):
        raise HandoffError("manifest_sha256 不一致：清单已改变或未由 pack 生成")
    predictions = directory / "predictions.parquet"
    if manifest.get("predictions_sha256") != _fingerprint(predictions):
        raise HandoffError("predictions_sha256 不一致：预测文件已改变，停止使用该副本")
    if expected_view_version is not None and manifest["view_version"] != expected_view_version:
        raise HandoffError("view_version 与接收方指定版本不一致")
    if expected_view_sha256 is not None:
        if not isinstance(expected_view_sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_view_sha256):
            raise HandoffError("接收方 view_sha256 必须为 64 位十六进制 SHA-256")
        if manifest["view_sha256"].lower() != expected_view_sha256.lower():
            raise HandoffError("view_sha256 与接收方指定指纹不一致")
    if purpose is not None and purpose not in manifest["supported_use"]:
        raise HandoffError(f"用途 {purpose!r} 不在 supported_use 中")
    if (test_start is None) != (test_end is None):
        raise HandoffError("test_start 和 test_end 必须同时提供")
    if test_start is not None:
        test_start, test_end = _date(test_start, "test_start"), _date(test_end, "test_end")
        if test_start > test_end:
            raise HandoffError("test_start 不能晚于 test_end")
        seen = manifest["seen_range"]
        if seen is None:
            raise HandoffError("seen_range 未知，不能核验独立 Test；请补证或明确仅作开发使用")
        if max(seen[0], test_start) <= min(seen[1], test_end):
            raise HandoffError("seen_range 与拟用 Test 闭区间重叠，不能作为独立样本外证据")
    # 核对实际 Parquet 编码，不仅相信清单里的 dtype/compression 字符串。
    parquet = pq.ParquetFile(predictions)
    if "score" not in parquet.schema_arrow.names or not pa.types.is_float32(parquet.schema_arrow.field("score").type):
        raise HandoffError("predictions.parquet 的 score 必须实际存为 float32")
    for group_index in range(parquet.metadata.num_row_groups):
        group = parquet.metadata.row_group(group_index)
        if any(group.column(index).compression.upper() != "ZSTD" for index in range(group.num_columns)):
            raise HandoffError("predictions.parquet 各列必须实际使用 zstd 压缩")
    data = _predictions(parquet.read().to_pandas())
    actual_range = [data["signal_date"].min(), data["signal_date"].max()]
    actual_horizons = sorted(int(value) for value in data["horizon"].unique())
    if type(manifest.get("row_count")) is not int or manifest["row_count"] != len(data):
        raise HandoffError("row_count 与预测表实际行数不一致")
    if manifest.get("prediction_range") != actual_range or manifest.get("horizons") != actual_horizons:
        raise HandoffError("prediction_range/horizons 与实际日期范围或期限不一致")
    if manifest.get("score_dtype") != "float32" or manifest.get("compression") != "zstd":
        raise HandoffError("清单 score_dtype/compression 应为 float32/zstd")
    # 只对接收方选择的记录判断具体可用时刻；全文件结构与身份已在上面核对。
    selected = data
    if start is not None:
        start = _date(start, "start")
        if start < actual_range[0] or start > actual_range[1]:
            raise HandoffError("start 超出预测日期范围")
        selected = selected.loc[selected["signal_date"] >= start]
    if end is not None:
        end = _date(end, "end")
        if end < actual_range[0] or end > actual_range[1]:
            raise HandoffError("end 超出预测日期范围")
        selected = selected.loc[selected["signal_date"] <= end]
    if start is not None and end is not None and start > end:
        raise HandoffError("start 不能晚于 end")
    if horizon is not None:
        if type(horizon) is not int or horizon <= 0:
            raise HandoffError("horizon 筛选必须为正整数")
        selected = selected.loc[selected["horizon"] == horizon]
    if sid is not None and scope_id is not None:
        raise HandoffError("sid 与 scope_id 筛选只能选一项")
    if sid is not None:
        if not isinstance(sid, str) or not sid:
            raise HandoffError("sid 筛选须为非空字符串，保留前导零")
        selected = selected.loc[selected["sid"] == sid]
    if scope_id is not None:
        if not isinstance(scope_id, str) or not scope_id:
            raise HandoffError("scope_id 筛选须为非空字符串")
        selected = selected.loc[selected["sid"].isna() & (selected["scope_id"] == scope_id)]
    if selected.empty:
        raise HandoffError("所选日期、期限或标识没有预测记录")
    if use_at is not None:
        requested_time = _timestamp(use_at, "use_at")
        if any(_timestamp(value, "earliest_use_at") > requested_time for value in selected["earliest_use_at"]):
            raise HandoffError("use_at 早于所选预测的 earliest_use_at；不能提前使用信号")
    warnings = ["字段与指纹校验不认证发送方、PIT、实际生成时刻、交易日历或研究有效性。"]
    if expected_view_version is None or expected_view_sha256 is None:
        warnings.append("未同时提供接收方可信视图版本与指纹，来源视图身份仍待独立核对。")
    if purpose is None:
        warnings.append("未指定接收方用途，supported_use 尚未与本次任务比较。")
    if test_start is None:
        warnings.append("未指定冻结 Test 窗口，未判定已见样本重叠；只能报告文件检查结果。")
    elif test_start < actual_range[0] or test_end > actual_range[1]:
        warnings.append("Test 窗口超出预测日期范围，预测不覆盖完整窗口；未校验逐交易日覆盖率。")
    if manifest["seen_range"] is None:
        warnings.append("seen_range 未知，不能作为独立 Test 证据。")
    if use_at is None:
        warnings.append("已检查声明时钟的先后关系，尚未核对接收方具体下单时刻。")
    report = {
        "status": "file_checks_passed", "delivery_id": manifest["delivery_id"],
        "view_version": manifest["view_version"], "view_sha256": manifest["view_sha256"],
        "predictions_sha256": manifest["predictions_sha256"], "manifest_sha256": manifest["manifest_sha256"],
        "rows_total": len(data), "rows_selected": len(selected), "prediction_range": actual_range,
        "selected_range": [selected["signal_date"].min(), selected["signal_date"].max()],
        "horizons": actual_horizons, "security_rows": int(selected["sid"].notna().sum()),
        "market_rows": int(selected["sid"].isna().sum()), "purpose": purpose,
        "seen_range": manifest["seen_range"], "test_range": [test_start, test_end] if test_start else None,
        "seen_overlap": False if test_start else None, "use_at": use_at,
        "pit_status_declared": manifest["pit_status"], "research_authorization": False,
        "warnings": warnings,
    }
    return selected.reset_index(drop=True), report


def verify(bundle_dir: str | Path, **checks: Any) -> dict:
    """只读核对包和接收条件；checks 对应 CLI 的视图、用途、Test、筛选和时钟参数。"""
    _, report = _verify_and_read(bundle_dir, **checks)
    return report


def read(bundle_dir: str | Path, **checks: Any) -> pd.DataFrame:
    """校验通过后返回信号长表；报告放在 frame.attrs['handoff_verification']。"""
    frame, report = _verify_and_read(bundle_dir, **checks)
    frame.attrs["handoff_verification"] = report
    return frame


def demo(out_dir: str | Path) -> dict:
    """生成可替换的清单、CSV 和交接包，全部为合成数据。"""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=False)
    frame = pd.DataFrame({
        "signal_date": ["2024-01-08", "2024-01-08", "2024-01-09", "2024-01-09"],
        "sid": ["000001", "600001", "000001", "600001"], "scope_id": [None] * 4,
        "score": [0.2, -0.1, 0.4, 0.3], "horizon": [5] * 4,
        "available_at": ["2024-01-08T16:00:00+08:00"] * 2 + ["2024-01-09T16:00:00+08:00"] * 2,
        "earliest_use_at": ["2024-01-09T09:30:00+08:00"] * 2 + ["2024-01-10T09:30:00+08:00"] * 2,
    })
    frame.to_csv(directory / "predictions.csv", index=False, lineterminator="\n")
    manifest = {
        "schema_version": "v9", "delivery_id": "synthetic-delivery-demo", "view_version": "synthetic-view-v1",
        "view_sha256": sha256(b"synthetic-view-v1").hexdigest(), "factor_ids": ["synthetic-signal-v1"],
        "bucket": "alpha_rank", "lifecycle_status": "synthetic", "pit_status": "synthetic_not_certified",
        "seen_range": ["2024-01-02", "2024-01-05"],
        "supported_use": ["development", "strategy_research", "independent_validation"], "direction": 1,
    }
    (directory / "input_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = pack(directory / "predictions.csv", directory / "input_manifest.json", directory / "bundle")
    result["synthetic_only"] = True
    result["example_test_range"] = ["2024-01-08", "2024-01-09"]
    result["view_version"], result["view_sha256"] = manifest["view_version"], manifest["view_sha256"]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo_parser = commands.add_parser("demo", help="在新目录生成合成输入与交接包")
    demo_parser.add_argument("--out", required=True)
    pack_parser = commands.add_parser("pack", help="打包自己的 CSV/Parquet 预测")
    pack_parser.add_argument("--input", required=True)
    pack_parser.add_argument("--manifest", required=True)
    pack_parser.add_argument("--out", required=True, help="必须为不存在的新目录")
    for command in ("verify", "read"):
        receiver = commands.add_parser(command, help="只读核验" if command == "verify" else "核验并读取自己的信号")
        receiver.add_argument("--bundle", required=True)
        receiver.add_argument("--view-version", dest="expected_view_version")
        receiver.add_argument("--view-sha256", dest="expected_view_sha256")
        receiver.add_argument("--purpose")
        receiver.add_argument("--test-start")
        receiver.add_argument("--test-end")
        receiver.add_argument("--start", help="选择的信号起始日，包含边界")
        receiver.add_argument("--end", help="选择的信号结束日，包含边界")
        receiver.add_argument("--horizon", type=int)
        receiver.add_argument("--sid", help="证券标识字符串，保留前导零")
        receiver.add_argument("--scope-id", help="只选择对应市场级信号")
        receiver.add_argument("--use-at", help="接收方具体拟用时刻，须含 UTC 偏移")
        if command == "read":
            receiver.add_argument("--output", help="可选新 CSV/Parquet 文件；不覆盖已有文件")
    args = vars(parser.parse_args(argv))
    command = args.pop("command")
    try:
        if command == "demo":
            report = demo(args["out"])
        elif command == "pack":
            report = pack(args["input"], args["manifest"], args["out"])
        else:
            bundle = args.pop("bundle")
            output = args.pop("output", None)
            frame, report = _verify_and_read(bundle, **args)
            if command == "read":
                if output:
                    destination = Path(output)
                    if destination.exists():
                        raise HandoffError("output 已存在；请使用新文件名")
                    if destination.suffix.lower() not in {".csv", ".parquet", ".pq"}:
                        raise HandoffError("output 只支持 .csv 或 .parquet/.pq")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if destination.suffix.lower() == ".csv":
                        frame.to_csv(destination, index=False, lineterminator="\n")
                    else:
                        frame.to_parquet(destination, index=False, compression="zstd")
                    report["output"] = str(destination)
                else:
                    report["preview"] = frame.head(5).to_dict(orient="records")
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, TypeError, OSError, pa.ArrowException) as exc:
        print(json.dumps({"status": "rejected", "error": str(exc), "research_authorization": False}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
