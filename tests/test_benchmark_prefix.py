"""基准表只能消费获准前缀，使用与行情无关的合成交易日历。"""
from io import BytesIO
from unittest.mock import Mock

import pandas as pd
import pytest

from engine.data.adapters import local_example as adapter


DAYS = ["2030-02-05", "2030-02-06", "2030-02-08"]


def test_development_stops_before_first_unseen_byte(monkeypatch):
    allowed = b"date,H00852\r\n2030-02-05,111\r\n2030-02-06,123\r\n"

    class Guard(BytesIO):
        def readline(self, *args):
            assert self.tell() < len(allowed)
            return super().readline(*args)

    target = Mock()
    target.open.return_value = Guard(allowed + b"2030-02-08,\xff\n")
    monkeypatch.setattr(adapter, "BENCHMARK_CSV", target)
    monkeypatch.setattr(adapter, "read_manifest", lambda: {"dates": DAYS})
    actual = adapter.load_benchmark(dates=pd.Index(DAYS[1:2]))
    target.open.assert_called_once_with("rb", buffering=0)
    assert actual.to_dict() == {"2030-02-06": 123}


def test_explicit_calendar_and_full_file_compatibility(tmp_path, monkeypatch):
    path = tmp_path / "benchmark.csv"
    path.write_text("date,Own\n2030-02-05,10\n2030-02-06,12\n2030-02-08,9\n", encoding="utf-8-sig")
    monkeypatch.setattr(adapter, "BENCHMARK_CSV", path)
    assert adapter.load_benchmark("Own", DAYS[::2], calendar=DAYS).tolist() == [10, 9]
    assert adapter.load_benchmark("Own").tolist() == [10, 12, 9]
    for requested in (None, [], DAYS[::-1], DAYS * 2, ["2030-02-07"]):
        with pytest.raises(ValueError):
            adapter.load_benchmark("Own", requested, calendar=DAYS)


@pytest.mark.parametrize("row", ["2030-02-05,9", "2030-02-08,2", "2030-02-06,inf", "2030-02-06,0", ""])
def test_calendar_gap_duplicate_or_invalid_level(tmp_path, monkeypatch, row):
    path = tmp_path / "benchmark.csv"
    path.write_text(f"date,H00852\n2030-02-05,1\n{row}\n", encoding="utf-8")
    monkeypatch.setattr(adapter, "BENCHMARK_CSV", path)
    with pytest.raises(ValueError):
        adapter.load_benchmark(dates=DAYS[:2], calendar=DAYS)
