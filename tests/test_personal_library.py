"""个人库只使用新目录与合成档案。"""
import json
import sqlite3

import pytest

from engine import factor_eval, factor_library, strategy_eval, strategy_library

FACTOR = {"id": "F01", "version": "1", "name": "示例", "formula": "rank(close)",
          "direction": 1, "horizon": 5, "synthetic": True}
STRATEGY = {"id": "S01", "version": "1", "name": "独立规则", "rules": "等权示例", "synthetic": True}


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def call(capsys):
    def api(module, folder, op, *args, code=0):
        capsys.readouterr()
        rc = module.main([op, "--library", str(folder), *map(str, args)])
        stdout, stderr = capsys.readouterr()
        assert rc == code, (stdout, stderr)
        if code == 2:
            assert stderr
            return stderr
        data = json.loads(stdout)
        assert data["research_authorization"] is False
        return data
    return api


@pytest.mark.parametrize("app,item", [(factor_library, FACTOR), (strategy_library, STRATEGY)])
def test_independent_library_versions_and_recovery(app, item, call, tmp_path):
    root = tmp_path / "带空格 library"
    html = root / "dashboard.html"
    assert call(app, root, "init")["count"] == 0
    assert html.exists() and "__LIBRARY_DATA__" not in html.read_text(encoding="utf-8")
    call(app, root, "init", code=2)
    src = write(tmp_path / "in.json", item)
    assert call(app, root, "add", "--input", src)["added"] == 1
    page = html.read_bytes()
    assert call(app, root, "add", "--input", src)["unchanged"] == 1
    assert html.read_bytes() == page
    # 第二条冲突时，第一条也不能提交。
    write(src, [dict(item, version="2"), dict(item, name="同版改名")])
    call(app, root, "add", "--input", src, code=2)
    assert call(app, root, "list")["count"] == 1
    assert html.read_bytes() == page
    write(src, [dict(item, version="2"), item])
    assert call(app, root, "add", "--input", src)["count"] == 2
    assert call(app, root, "show", "--id", item["id"], "--version", "2")["record"]["name"] == item["name"]
    call(app, root, "show", "--id", "missing", "--version", "1", code=2)
    assert call(app, root, "validate")["dashboard_current"]
    snapshot = tmp_path / "backup.json"
    old = call(app, root, "export", "--output", snapshot)
    call(app, root, "export", "--output", snapshot, code=2)
    copy = tmp_path / "copy"
    call(app, copy, "init")
    assert call(app, copy, "add", "--input", snapshot)["count"] == 2
    assert (copy / "dashboard.html").read_bytes() == html.read_bytes()
    assert call(app, copy, "export", "--output", tmp_path / "again.json")["sha256"] == old["sha256"]
    damaged = json.loads(snapshot.read_bytes())
    damaged["records"][0]["version"] = "different"
    assert "摘要" in call(app, copy, "add", "--input", write(tmp_path / "bad.json", damaged), code=2)


def test_empty_snapshot_and_cross_kind_rejection(call, tmp_path):
    f, s = tmp_path / "f", tmp_path / "s"
    call(factor_library, f, "init")
    call(strategy_library, s, "init")
    path = tmp_path / "snapshot.json"
    call(factor_library, f, "export", "--output", path)
    assert call(factor_library, f, "add", "--input", path)["count"] == 0
    call(strategy_library, s, "add", "--input", path, code=2)
    call(strategy_library, f, "list", code=2)
    call(factor_library, f, "add", "--input", write(tmp_path / "x.json", STRATEGY), code=2)
    assert call(strategy_library, s, "validate")["count"] == 0


def test_csv_batch_and_html_text_escaping(call, tmp_path):
    dest = tmp_path / "f"
    call(factor_library, dest, "init")
    src = tmp_path / "records.csv"
    src.write_text("id,version,name,formula,direction,horizon,tags,synthetic\n"
                   "00001,01,</script><script>alert(2)</script>,ret,+1,5,foo|bar,true\n"
                   "00002,v1,低值,test,-1,3,,false\n", encoding="utf-8-sig")
    assert call(factor_library, dest, "add", "--input", src)["count"] == 2
    record = call(factor_library, dest, "show", "--id", "00001", "--version", "01")["record"]
    assert record["tags"] == ["foo", "bar"] and record["synthetic"] is True
    text = (dest / "dashboard.html").read_text(encoding="utf-8")
    assert "<script>alert(2)" not in text and r"\u003c/script>" in text
    body = json.loads(text.split('<script id="data" type="application/json">')[1].split("</script>")[0])
    assert body["kind"] == "factor" and body["records"][0]["name"] == record["name"]


@pytest.mark.parametrize("content", [
    "id,id,name,formula,direction,horizon\nA,B,C,D,1,3\n",
    "id,version,name,formula,direction,horizon\nA,B,C,D,1\n",
    "id,version,name,formula,direction,horizon,synthetic\nA,B,C,D,1,3,maybe\n",
])
def test_invalid_csv(call, tmp_path, content):
    call(factor_library, tmp_path / "lib", "init")
    src = tmp_path / "bad.csv"
    src.write_text(content, encoding="utf-8")
    call(factor_library, tmp_path / "lib", "add", "--input", src, code=2)


@pytest.mark.parametrize("changes", [
    {"direction": True}, {"direction": 0}, {"horizon": False}, {"horizon": 0}, {"formula": ""},
    {"start": "2024-02-30", "end": "2024-05-01"}, {"start": "2024-01-01"},
    {"version": 1}, {"status": "active"}, {"synthetic": "no"}, {"summary_file": "../private.json"},
])
def test_bad_factor_never_registered(changes, call, tmp_path):
    root = tmp_path / "new"
    call(factor_library, root, "init")
    path = write(tmp_path / "factor.json", {**FACTOR, **changes})
    call(factor_library, root, "add", "--input", path, code=2)
    assert call(factor_library, root, "list")["count"] == 0


def test_factor_summary_is_bound_and_portable(call, tmp_path):
    app, root = factor_library, tmp_path / "lib"
    sample = tmp_path / "sample"
    assert factor_eval.main(["demo", "--out", str(sample)]) == 0
    call(app, root, "init")
    spec = dict(FACTOR, summary_file="sample/summary.json")
    path = tmp_path / "f.json"
    call(app, root, "add", "--input", write(path, dict(spec, horizon=3)), code=2)
    call(app, root, "add", "--input", write(path, spec))
    dest = tmp_path / "other"
    snap = tmp_path / "elsewhere" / "snapshot.json"
    call(app, root, "export", "--output", snap)
    call(app, dest, "init")
    call(app, dest, "add", "--input", snap)
    row = call(app, dest, "show", "--id", "F01", "--version", "1")["record"]
    assert row["summary"]["coverage"]["dates_with_ic"] == 22
    assert len(row["hashes"]["summary"]) == 64 and "summary_file" not in row


def test_report_and_nav_round_trip(call, tmp_path):
    app, root = strategy_library, tmp_path / "lib"
    demo = tmp_path / "demo"
    assert strategy_eval.main(["demo", "--out", str(demo)]) == 0
    call(app, root, "init")
    spec = dict(STRATEGY, report_file="demo/report.json", nav_file="nav.csv")
    (tmp_path / "nav.csv").write_text("date,nav\n2023-01-02,1\n2023-01-03,1.1\n", encoding="utf-8")
    src = tmp_path / "in.json"
    call(app, root, "add", "--input", write(src, dict(spec, synthetic=False)), code=2)
    call(app, root, "add", "--input", write(src, dict(spec, selected="X", roles={"X":"candidate"})), code=2)
    call(app, root, "add", "--input", write(src, spec))
    r = call(app, root, "show", "--id", "S01", "--version", "1")["record"]
    assert r["report"]["status"] == "watch" and r["nav"][1]["nav"] == 1.1
    assert r["selected"] == "A" and set(r["hashes"]) == {"report", "nav"}
    assert "nav" not in call(app, root, "list")["records"][0]
    bundle = tmp_path / "bundle.json"
    dest = tmp_path / "restored"
    call(app, root, "export", "--output", bundle)
    call(app, dest, "init")
    call(app, dest, "add", "--input", bundle)
    assert r == call(app, dest, "show", "--id", "S01", "--version", "1")["record"]


@pytest.mark.parametrize("rows", ["", "2024-01-01,0", "2024-01-01,inf", "2024-01-01,1\n2024-01-01,1.1"])
def test_bad_nav(call, tmp_path, rows):
    (tmp_path / "nav.csv").write_text("date,nav\n" + rows, encoding="utf-8")
    root = tmp_path / "lib"
    call(strategy_library, root, "init")
    p = write(tmp_path / "s.json", dict(STRATEGY, nav_file="nav.csv"))
    call(strategy_library, root, "add", "--input", p, code=2)


def test_saved_before_dashboard_failure_then_rebuild(call, tmp_path, monkeypatch):
    app, root = strategy_library, tmp_path / "user"
    call(app, root, "init")
    with monkeypatch.context() as m:
        def fail(*args):
            raise OSError("HTML in use")
        m.setattr("engine.personal_library._dashboard", fail)
        failed = call(app, root, "add", "--input", write(tmp_path / "s.json", STRATEGY), code=3)
    assert failed["committed"] is True and failed["status"] == "dashboard_failed"
    assert call(app, root, "list")["count"] == 1
    call(app, root, "validate", code=2)
    call(app, root, "export-dashboard")
    assert call(app, root, "validate")["dashboard_current"]


def test_foreign_files_untouched_and_integrity_error(call, tmp_path):
    app, root = factor_library, tmp_path / "user"
    call(app, root, "init")
    call(app, root, "add", "--input", write(tmp_path / "a.json", FACTOR))
    page = root / "dashboard.html"
    page.write_bytes(b"personal note")
    call(app, root, "export-dashboard", code=3)
    assert page.read_bytes() == b"personal note"
    with sqlite3.connect(root / "personal.sqlite3") as db:
        db.execute("UPDATE entries SET sha256='invalid'")
    db.close()
    assert "指纹" in call(app, root, "validate", code=2)


def test_factor_synthetic_evidence_and_bad_counts(call, tmp_path):
    app, root, sample = factor_library, tmp_path / "f", tmp_path / "sample"
    assert factor_eval.main(["demo", "--out", str(sample)]) == 0
    call(app, root, "init")
    item = dict(FACTOR, summary_file="sample/summary.json")
    path = tmp_path / "f.json"
    call(app, root, "add", "--input", write(path, dict(item, synthetic=False)), code=2)
    summary = json.loads((sample / "summary.json").read_bytes())
    summary["coverage"]["common_rows"] = summary["input"]["rows"] + 1
    write(sample / "bad.json", summary)
    call(app, root, "add", "--input", write(path, dict(item, summary_file="sample/bad.json")), code=2)
    assert call(app, root, "list")["count"] == 0
    summary = json.loads((sample / "summary.json").read_bytes())
    assert "high_minus_low" in summary["group_returns"]
    del summary["group_returns"]["group_1"]
    write(sample / "bad.json", summary)
    call(app, root, "add", "--input", write(path, dict(item, summary_file="sample/bad.json")), code=2)
    del item["synthetic"]
    call(app, root, "add", "--input", write(path, item))
    assert call(app, root, "list")["records"][0]["synthetic"] is True


def test_strategy_report_ranges_and_probability(call, tmp_path):
    app, root, sample = strategy_library, tmp_path / "s", tmp_path / "sample"
    assert strategy_eval.main(["demo", "--out", str(sample)]) == 0
    call(app, root, "init")
    path = write(tmp_path / "s.json", dict(STRATEGY, report_file="bad.json"))
    for wrong in ({"pbo": 1.5}, {"used_days": 0}, {"date_range": ["2024-02-01", "2024-01-01"]}):
        data = json.loads((sample / "report.json").read_bytes())
        data["pbo_cscv"].update(wrong)
        if "date_range" in wrong:
            data["dsr"].update(wrong)
        write(tmp_path / "bad.json", data)
        call(app, root, "add", "--input", path, code=2)
    assert call(app, root, "list")["count"] == 0


def test_library_engine_cannot_import_sibling_reference(call, tmp_path):
    app, root = strategy_library, tmp_path / "s"
    call(app, root, "init")
    (tmp_path / "other.csv").write_text("date,nav\n2024-01-01,1\n", encoding="utf-8")
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    src = write(inputs / "s.json", dict(STRATEGY, nav_file="../other.csv"))
    assert "超出" in call(app, root, "add", "--input", src, code=2)
    assert call(app, root, "list")["count"] == 0
