from __future__ import annotations
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


CONFIG_DIR = PROJECT_ROOT / "configs"


ACTIVE_VIEW_JSON = CONFIG_DIR / "active_view.json"


BENCHMARK_CSV = PROJECT_ROOT / "data" / "benchmark.csv"


DEFAULT_VIEW_DIR = PROJECT_ROOT / "data" / "view"


def active_view_info() -> dict:
    """读取 v9 当前冻结行情视图指针。"""
    if ACTIVE_VIEW_JSON.exists():
        return json.loads(ACTIVE_VIEW_JSON.read_text(encoding="utf-8"))
    return {"view_dir": str(DEFAULT_VIEW_DIR)}


def active_view_dir() -> Path:
    return Path(active_view_info()["view_dir"])
