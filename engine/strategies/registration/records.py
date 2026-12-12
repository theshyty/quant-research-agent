"""冻结卡与逐日证据共用读法。前向只能按检查日追加。"""

from datetime import date
import hashlib
import json
from pathlib import Path

import pandas as pd


def file_sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unique_fields(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"JSON 包含重复字段：{key}")
        value[key] = item
    return value


def read_json(path):
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique_fields)


def read_daily_ledger(path):
    daily = pd.read_parquet(path)
    if "date" in daily:
        daily = daily.set_index("date")
    daily.index = daily.index.astype(str)
    return daily


def read_oos(batch, card, end=None):
    """已封存的 Test 与历史不改写。仅为本次证据已登记的前向日期拼接新增日表。"""
    base = read_daily_ledger(batch / "oos_excess.parquet")
    if base["window"].eq("forward").any():
        raise ValueError("前向须分期提交，不得覆盖原始样本外底表")
    if end is None:
        return base
    checks = card["forward_checks"]
    if end not in checks:
        raise ValueError("前向复核日不在冻结计划中")
    pieces = [base]
    for checkpoint in checks[:checks.index(end) + 1]:
        stamp = date.fromisoformat(checkpoint).isoformat()
        if stamp != checkpoint:
            raise ValueError("前向复核日须用 YYYY-MM-DD")
        delta = read_daily_ledger(batch / f"forward_{stamp}.parquet")
        if delta.empty or delta.index[-1] != stamp or not delta["window"].eq("forward").all():
            raise ValueError("前向增量表必须仅含该期新增记录且截至复核日")
        pieces.append(delta)
    return pd.concat(pieces)
