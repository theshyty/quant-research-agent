"""v9 自包含冻结行情视图加载器（只读 Parquet + Manifest 校验，零旧版本依赖）。"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import date
from functools import lru_cache
from io import BytesIO
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from engine.data.paths import active_view_dir, BENCHMARK_CSV

DATA_FILE = "stock_day.parquet"
MANIFEST_FILE = "manifest.json"
DICTIONARY_FILE = "field_dictionary.json"


def file_sha256(path: Path) -> str:
    h = sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@lru_cache(maxsize=16)
def _cached_file_hash(path: Path, size: int, mtime_ns: int) -> str:
    return file_sha256(path)


def read_manifest(view_dir: Path | None = None) -> dict:
    directory = Path(view_dir or active_view_dir()).resolve()
    manifest_path = directory / MANIFEST_FILE
    if not manifest_path.exists():
        raise FileNotFoundError(f"冻结视图缺少 manifest.json: {manifest_path}")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def load_view(view_dir: Path | None = None, fields=None, *, start: str | None = None, end: str | None = None):
    """只载入指定列和交易日期，返回 (manifest, dict[field -> DataFrame(date x asset)])。"""
    directory = Path(view_dir or active_view_dir()).resolve()
    manifest = read_manifest(directory)
    dates, assets = manifest["dates"], pd.Index(manifest["assets"])
    start = dates[0] if start is None else start
    end = dates[-1] if end is None else end
    if any(date.fromisoformat(d).isoformat() != d for d in (start, end)) or not (dates[0] <= start <= end <= dates[-1]):
        raise ValueError(f"读取日期 [{start}, {end}] 超出冻结区间 [{dates[0]}, {dates[-1]}]")

    left, right = bisect_left(dates, start), bisect_right(dates, end)
    if left == right:
        raise ValueError("指定区间没有交易日")

    requested = (
        manifest["fields"]
        if fields is None
        else ([fields] if isinstance(fields, str) else list(dict.fromkeys(fields)))
    )
    missing = set(requested) - set(manifest["fields"])
    if missing:
        raise KeyError(f"研究视图未登记字段 {sorted(missing)}")

    path = directory / DATA_FILE
    stat = path.stat()
    if stat.st_size != manifest["bytes"] or _cached_file_hash(path, stat.st_size, stat.st_mtime_ns) != manifest["sha256"]:
        raise ValueError("研究视图 Parquet 与冻结指纹不符")

    parquet = pq.ParquetFile(path)
    offset, groups = 0, []
    for rg in range(parquet.num_row_groups):
        count = parquet.metadata.row_group(rg).num_rows
        if offset < right and offset + count > left:
            groups.append((rg, offset))
        offset += count
        if offset >= right:
            break

    # 末行组可能跨过授权上界。仅取该行组需要的前缀批次。
    columns = ["date", *requested]
    last, last_offset = groups[-1]
    last_count = parquet.metadata.row_group(last).num_rows
    if last_offset + last_count > right:
        prefix = next(parquet.iter_batches(batch_size=right - last_offset, row_groups=[last], columns=columns))
        assert prefix.num_rows == right - last_offset
        tables = [parquet.read_row_groups([g for g, _ in groups[:-1]], columns=columns)] if len(groups) > 1 else []
        tables.append(pa.Table.from_batches([prefix]))
        table = pa.concat_tables(tables)
    else:
        table = parquet.read_row_groups([g for g, _ in groups], columns=columns)
    table = table.slice(left - groups[0][1], right - left)
    selected_dates = dates[left:right]
    if table["date"].to_pylist() != selected_dates:
        raise ValueError("实际读取日期与冻结视图清单不同")

    dictionary_fields = set(requested).intersection(manifest.get("categorical_fields", []))
    dictionaries = {}
    if dictionary_fields:
        dict_path = directory / DICTIONARY_FILE
        info = manifest["artifacts"][DICTIONARY_FILE]
        dstat = dict_path.stat()
        if dstat.st_size != info["bytes"] or _cached_file_hash(dict_path, dstat.st_size, dstat.st_mtime_ns) != info["sha256"]:
            raise ValueError("研究视图字段字典与冻结指纹不符")
        dictionaries = json.loads(dict_path.read_bytes())["dictionaries"]

    panel = {}
    for name in requested:
        items = table[name].combine_chunks()
        cells = items.values.slice(items.offset * len(assets), len(selected_dates) * len(assets))
        values = cells.to_numpy(zero_copy_only=False).reshape(len(selected_dates), len(assets))
        if name in dictionary_fields:
            labels = dictionaries[name]
            dictionary = np.empty(len(labels), dtype=object)
            for i, label in enumerate(labels):
                dictionary[i] = tuple(label) if name == "concepts" and label is not None else label
            if values.min() < 0 or values.max() >= len(dictionary):
                raise ValueError(f"研究视图分类码越界 {name}")
            values = dictionary[values]
        panel[name] = pd.DataFrame(values, index=selected_dates, columns=assets, copy=False)

    return manifest, panel


def load_benchmark(code: str = "H00852", dates: list[str] | pd.Index | None = None,
                   *, calendar: list[str] | pd.Index | None = None) -> pd.Series:
    """按已知交易日历读取基准点位。dates=None 仅供明确需要整表的旧版离线调用。"""
    if dates is None:
        if calendar is not None:
            raise ValueError("指定开发日历时还要提供明确的请求日期")
        table = pd.read_csv(BENCHMARK_CSV, index_col="date")
    else:
        requested = list(dates)
        if not requested or requested != sorted(set(requested)):
            raise ValueError("请求日期必须非空、唯一且递增")
        days = list(read_manifest()["dates"] if calendar is None else calendar)
        if (days != sorted(set(days)) or not set(requested).issubset(days)
                or any(date.fromisoformat(d).isoformat() != d for d in days)):
            raise ValueError("请求日期与冻结交易日历不一致")
        # 与本地引擎一样在字节流层面止于最后获准的交易日。每个交易日只占一行。
        stop = bisect_right(days, requested[-1])
        with BENCHMARK_CSV.open("rb", buffering=0) as source:
            prefix = source.readline() + b"".join(source.readline() for _ in range(stop))
        table = pd.read_csv(BytesIO(prefix), index_col="date")
        if table.index.tolist() != days[:stop]:
            raise ValueError("基准日期与冻结视图前缀不一致")
    if code not in table:
        raise KeyError(f"基准文件缺少列 {code}，可用 {list(table.columns)}")
    levels = table[code] if dates is None else table[code].reindex(requested)
    levels = pd.to_numeric(levels, errors="raise")
    if not levels.index.is_unique or not np.isfinite(levels).all() or not levels.gt(0).all():
        raise ValueError(f"基准 {code} 存在重复日期、缺失、非有限或非正点位")
    return levels
