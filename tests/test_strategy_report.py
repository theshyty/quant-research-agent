"""Synthetic coverage of the original strategy dashboard, total tables and input boundary."""

import csv
import io
import json
import re

import pytest

from engine.report import strategy_report as report


def _dashboard(text):
    raw = re.search(r'<script id="data" type="application/json">(.*?)</script>', text, re.S)[1]
    return json.loads(raw)


def _csv(content):
    return list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))


def _save(root, name, value):
    (root / name).write_text(json.dumps(value), encoding="utf-8")
    return name


def _read(path):
    return json.loads(path.read_bytes())


def test_full_report_and_in_memory_restore(tmp_path):
    manifest = report.demo_source(tmp_path)
    source = report.load_source(tmp_path, manifest)
    assert list(report.members(source)) == ["SIM-A", "SIM-B"]
    rendered = report.render([], source)
    assert rendered == report.render([], json.loads(json.dumps(source, sort_keys=True)))
    html, table, markdown = rendered
    data = _dashboard(html)
    row, other = data["strategies"]
    assert row["amounts"].keys() == report.AMOUNTS.keys()
    assert data["correlation_matrix"]["strategy_ids"] == [row["strategy_id"], other["strategy_id"]]
    for entry in data["strategies"]:
        sid = entry["strategy_id"]
        assert not entry["missing"]
        assert entry["analytics"] == _read(tmp_path / manifest["analytics"][sid])["analytics"]
        for section in entry["amounts"].values():
            assert set(section["windows"]) == set(report.WINDOWS)
            assert all(section["windows"].values())
        for key in ("S1", "S4", "top10", "top20"):
            amount = entry["amounts"][key]
            assert len(amount["daily"]["points"]) == 90
            assert amount["monthly"]["years"][0]["frequency"] == "daily"
            assert amount["monthly"]["points"][-1][1] == amount["daily"]["points"][-1][1]
            assert amount["monthly"]["years"][0]["max_drawdown_lower"] == pytest.approx(
                amount["windows"]["full"]["max_drawdown_lower"])
    assert _csv(table)[0]["strategy_id"] == row["strategy_id"]
    assert float(_csv(table)[0]["metrics.full.cagr_lower"]) == row["amounts"]["S1"]["windows"]["full"]["cagr_lower"]
    assert all(f"表 {i}｜" in markdown.decode() for i in range(1, 7))
    assert "纯 Alpha 日收益" in markdown.decode()
    assert all(f"function {name}(" in html for name in (
        "renderNav", "renderHeat", "renderWindows", "renderFees", "renderCorrelation", "renderDeepAudit"))


def test_reordered_keys_and_replacement_year(tmp_path):
    manifest = report.demo_source(tmp_path, year=2040, prefix="Other")
    sid = "Other-B"
    rows = _read(tmp_path / manifest["registry"])
    rows["strategies"].reverse()
    manifest["registry"] = _save(tmp_path, "reordered.json", rows)
    archive = _read(tmp_path / manifest["curves"][sid])
    s1 = archive["tiers"]["S1"]
    for values in s1["daily"].values():
        values.reverse()
    s1["monthly"].reverse()
    s1["daily"].pop("H00852_nav")
    manifest["curves"][sid] = _save(tmp_path, "new.json", archive)
    src = report.load_source(tmp_path, manifest)
    html, _, md = report.render([], src)
    row = _dashboard(html)["strategies"][0]
    points = row["amounts"]["S1"]["daily"]["points"]
    assert row["strategy_id"] == sid and points[0][0].startswith("2040")
    assert points[0][2] == pytest.approx(1.0013)
    assert "2031" not in md.decode() and "SIM-A" not in html


def test_custom_reader_needs_no_input_files_at_render_time(tmp_path):
    manifest = report.demo_source(tmp_path)
    named_tables = {}
    for file in tmp_path.rglob("*"):
        if file.is_file() and file.name != "report.json":
            named_tables[file.relative_to(tmp_path).as_posix()] = (
                _csv(file.read_bytes()) if file.suffix == ".csv" else _read(file))
    source = report.load_source(tmp_path / "never_created", manifest, tables=named_tables)
    assert source["inputs"]["registry"]["encoding"] == "canonical-json"
    assert report.render([], source) == report.render([], report.load_source(tmp_path, manifest))


def test_monthly_only_preserves_observation_frequency(tmp_path):
    manifest = report.demo_source(tmp_path)
    filename = manifest["curves"]["SIM-A"]
    curve = _read(tmp_path / filename)
    tier = curve["tiers"]["S1"]
    last = {d[:7]: d for d in tier.pop("daily")["dates"]}
    for point in tier["monthly"]:
        point["end_date"] = last[point["month"]]
    manifest["curves"]["SIM-A"] = _save(tmp_path, "monthly.json", curve)
    html, _, _ = report.render([], report.load_source(tmp_path, manifest))
    amount = _dashboard(html)["strategies"][0]["amounts"]["S1"]
    assert amount["daily"] is None
    assert amount["monthly"]["years"][0]["frequency"] == "monthly"


def test_personal_diagnostics_do_not_invent_capital_tier_or_admission():
    record = {"id": "Sample", "version": "one", "name": "Example", "rules": "Frozen rule",
              "synthetic": True, "selected": "A", "roles": {"A": "candidate", "B": "candidate"},
              "report": {"status": "diagnostics_only", "F2": False, "n_candidates": 2,
                         "N_eff": 1.4, "dsr": {"dsr": .82}, "pbo_cscv": {"pbo": .3}, "admission": None}}
    html, _, markdown = report.render([record], None)
    strategy = _dashboard(html)["strategies"][0]
    assert strategy["personal"]["pbo"] == .3 and strategy["personal"]["dsr"] == .82
    assert strategy["personal"]["admission"] is None and strategy["status"] == "personal"
    assert strategy["amounts"]["S1"]["windows"]["dev"] is None
    assert "diagnostics_only" in markdown.decode()


def test_partial_registry_and_personal_records_remain_unmeasured(tmp_path):
    manifest = {"schema": report.SCHEMA, "version": "1",
                "registry": _save(tmp_path, "s.json", [{"strategy_id": "a@1", "strategy_name": "Name"}])}
    source = report.load_source(tmp_path, manifest)
    rows = [{"id": "a", "version": v, "name": "Name", "rules": "rule",
             "nav": [{"date": "2024-01-02", "nav": 100}, {"date": "2024-01-03", "nav": 97}]}
            for v in ["1", "2"]]
    html, table, markdown = report.render(rows, source)
    strategies = _dashboard(html)["strategies"]
    assert len({r["strategy_id"] for r in strategies}) == len(_csv(table)) == 3
    assert all(r["status"] == "personal" for r in strategies)
    assert all(r["amounts"]["S1"]["windows"]["full"] is None for r in strategies)
    assert all("实测费用" in r["missing"] for r in strategies)
    assert strategies[1]["amounts"]["personal"]["daily"]["points"][-1][1] == .97
    assert "个人登记与候选诊断" in markdown.decode()
    assert _dashboard(report.render([], None)[0])["strategies"] == []


def test_no_invented_monthly_returns_or_benchmarks(tmp_path):
    manifest = report.demo_source(tmp_path)
    sid = "SIM-A"
    archive = _read(tmp_path / manifest["curves"][sid])
    tier = archive["tiers"]["S1"]
    tier.pop("monthly")
    for field in ("H00852_nav", "H00300_nav", "nav_upper", "equity_exposure"):
        tier["daily"].pop(field)
    manifest["curves"] = {sid: _save(tmp_path, "daily-only.json", archive)}
    for key in ("benchmarks", "analytics", "correlation"):
        manifest.pop(key)
    html, _, _ = report.render([], report.load_source(tmp_path, manifest))
    row = _dashboard(html)["strategies"][0]
    assert row["amounts"]["S1"]["monthly"] is None
    assert row["amounts"]["S1"]["daily"]["points"][0][2:] == [None] * 5
    assert "主账户审计" in row["missing"] and "相关矩阵" in row["missing"]


def test_untrusted_text_is_data_in_html_csv_and_markdown():
    payload = '</script><img src=x onerror="x()">'
    row = {"id": "test", "version": "1", "name": "=1+2", "rules": payload, "cost": "\t+3"}
    html, table, markdown = report.render([row], None)
    assert payload not in html and payload not in markdown.decode()
    assert _dashboard(html)["strategies"][0]["personal"]["rules"] == payload
    assert _csv(table)[0]["strategy_name"] == "'=1+2"
    assert _csv(table)[0]["personal.cost"] == "'\t+3"


@pytest.mark.parametrize("issue", ["escape", "absolute", "duplicate", "curve_key", "daily_key",
                                   "bad_month", "bad_date", "correlation", "capital"])
def test_invalid_attachments_are_not_silently_merged(tmp_path, issue):
    root = tmp_path / "input"
    root.mkdir()
    manifest = report.demo_source(root)
    sid = "SIM-A"
    if issue in {"escape", "absolute"}:
        _save(tmp_path, "other.json", [])
        manifest["registry"] = "../other.json" if issue == "escape" else str(tmp_path / "other.json")
    elif issue == "correlation":
        matrix = _read(root / manifest["correlation"])
        matrix["strategy_ids"][1] = "elsewhere"
        manifest["correlation"] = _save(root, "bad.json", matrix)
    elif issue in {"duplicate", "bad_date", "capital"}:
        rows = _read(root / manifest["registry"])["strategies"]
        if issue == "duplicate":
            rows.append(rows[0])
        elif issue == "bad_date":
            rows[0]["split"]["train_start"] = "2024-02-31"
        else:
            rows[0]["metrics"]["full"]["initial_cash_cny"] = 100
        manifest["registry"] = _save(root, "bad.json", rows)
    else:
        curve = _read(root / manifest["curves"][sid])
        tier = curve["tiers"]["S1"]
        if issue == "curve_key":
            curve["strategy_id"] = "bad"
        elif issue == "bad_month":
            tier["monthly"][1]["nav_lower"] *= .8
        else:
            tier["daily"]["dates"][1] = tier["daily"]["dates"][0]
        manifest["curves"][sid] = _save(root, "bad.json", curve)
    with pytest.raises(ValueError):
        report.load_source(root, manifest)
