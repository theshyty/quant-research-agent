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
    assert len(body["factors"]) == 2 and any(r["cn_name"] == record["name"] for r in body["factors"])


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

@pytest.mark.parametrize("app,kind,template,table", [
    (factor_library, "factor", FACTOR, "因子总表_v9.xlsx"),
    (strategy_library, "strategy", STRATEGY, "策略库汇总总表.csv"),
])
def test_original_reports_are_rebuilt_from_v5_library(call, tmp_path, app, kind, template, table):
    root, path = tmp_path / "library", tmp_path / "in.json"
    call(app, root, "init")
    call(app, root, "add", "--input", write(path, template))
    snapshot = tmp_path / "backup.json"
    call(app, root, "export", "--output", snapshot)
    assert json.loads(snapshot.read_bytes())["schema"] == "personal-library-v1"
    restored = tmp_path / "legacy"
    restored.mkdir()
    # v5 的实际表结构不含 v6 的输出文件指纹表和全库版本表。
    with sqlite3.connect(restored / "personal.sqlite3") as db:
        db.execute("CREATE TABLE library (schema TEXT NOT NULL, kind TEXT NOT NULL)")
        db.execute("INSERT INTO library VALUES ('personal-library-v1', ?)", (kind,))
        db.execute("CREATE TABLE entries (id TEXT,version TEXT,payload TEXT NOT NULL,sha256 TEXT NOT NULL,"
                   "PRIMARY KEY (id,version))")
        with sqlite3.connect(root / "personal.sqlite3") as original:
            db.executemany("INSERT INTO entries VALUES (?,?,?,?)", original.execute("SELECT * FROM entries"))
        original.close()
    db.close()
    old = f"<!-- personal-library-v1 {kind} -->\n<!doctype html><title>v5</title>"
    (restored / "dashboard.html").write_bytes(old.encode())
    assert call(app, restored, "list")["count"] == 1
    call(app, restored, "export-dashboard")
    assert call(app, restored, "validate")["dashboard_current"]
    for filename in ("dashboard.html", table):
        assert (restored / filename).read_bytes() == (root / filename).read_bytes()
    assert b"<title>v5</title>" not in (restored / "dashboard.html").read_bytes()


@pytest.mark.parametrize("app,kind,sample", [
    (factor_library, "factor", FACTOR), (strategy_library, "strategy", STRATEGY),
])
def test_direct_source_versioned_import_and_recovery(call, tmp_path, app, kind, sample):
    library, source, direct = tmp_path / "lib", tmp_path / "样例", tmp_path / "报表"
    assert app.main(["demo-source", "--out", str(source)]) == 0
    manifest = source / "report.json"
    first = json.loads(manifest.read_bytes())
    assert first["schema"] == kind + "-report-v1"
    assert app.main(["render", "--input", str(source), "--out", str(direct)]) == 0
    assert not (direct / "personal.sqlite3").exists()
    assert app.main(["render", "--input", str(manifest), "--out", str(direct)]) == 2
    call(app, library, "init")
    result = call(app, library, "add", "--input", manifest)
    assert result["current_members"] == result["count"] > 0
    assert result["current_version"] == first["version"]
    assert result["added"] == 1
    for filename in result["outputs"]:
        assert (direct / filename).read_bytes() == (library / filename).read_bytes()
    assert call(app, library, "add", "--input", source)["unchanged"] == 1
    row = call(app, library, "list")["records"][0]
    assert call(app, library, "show", "--id", row["id"], "--version", first["version"])["record"]
    call(app, library, "add", "--input", write(tmp_path / "item.json", sample))
    other = "revision-2"
    update = call(app, library, "add", "--input", write(manifest, dict(first, version=other)))
    assert update["count"] == result["count"] + 1
    assert update["report_versions"] == [first["version"], other]
    # 重送第一版不回退到旧版本。
    write(manifest, first)
    assert call(app, library, "add", "--input", manifest)["current_version"] == other
    snap = tmp_path / "export.json"
    call(app, library, "export", "--output", snap)
    assert len(json.loads(snap.read_bytes())["sources"]) == 2
    restored = tmp_path / "restore"
    call(app, restored, "init")
    assert call(app, restored, "add", "--input", snap)["count"] == update["count"]
    assert call(app, restored, "validate")["dashboard_current"]
    for filename in update["outputs"]:
        assert (restored / filename).read_bytes() == (library / filename).read_bytes()
    older = tmp_path / "previous"
    assert app.main(["render", "--input", str(snap), "--version", first["version"], "--out", str(older)]) == 0
    data = json.loads(snap.read_bytes())
    data["sources"][0]["version"] = "unexpected"
    assert "摘要" in call(app, restored, "add", "--input", write(tmp_path / "corrupt.json", data), code=2)
    assert call(app, restored, "validate")["dashboard_current"]


def test_keep_manual_changes_after_registration(call, tmp_path):
    root = tmp_path / "library"
    call(factor_library, root, "init")
    book = root / "因子总表_v9.xlsx"
    book.write_bytes(b"hand-edited")
    failure = call(factor_library, root, "add", "--input", write(tmp_path / "f.json", FACTOR), code=3)
    assert failure["committed"] and book.name in failure["pending"]
    assert book.read_bytes() == b"hand-edited"
    assert call(factor_library, root, "list")["count"] == 1
    assert book.name in call(factor_library, root, "validate", code=2)


def test_busy_html_partial_update_can_be_retried(call, tmp_path, monkeypatch):
    # Excel 写完后 HTML 被占用，重试应识别已生成的表，并能完成同批输出。
    import os
    app = factor_library
    root = tmp_path / "busy"
    call(app, root, "init")
    old_page = (root / "dashboard.html").read_bytes()
    original = os.replace

    def busy(src, dest):
        if dest.name == "dashboard.html":
            raise PermissionError("dashboard is in use")
        return original(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr("engine.personal_library.os.replace", busy)
        failed = call(app, root, "add", "--input", write(tmp_path / "item.json", FACTOR), code=3)
    assert failed["committed"] and failed["added"] == 1
    assert failed["pending"] == ["dashboard.html"]
    assert set(failed["outputs"]) == {"因子总表_v9.xlsx"}
    assert (root / "dashboard.html").read_bytes() == old_page
    call(app, root, "export-dashboard")
    assert (root / "dashboard.html").read_bytes() != old_page
    assert call(app, root, "validate")["dashboard_current"]


@pytest.mark.parametrize("app,other", [(factor_library, strategy_library), (strategy_library, factor_library)])
def test_manifest_kind_and_invalid_source_do_not_modify_library(call, tmp_path, app, other):
    root = tmp_path / "registered"
    call(app, root, "init")
    demo = tmp_path / "other"
    assert other.main(["demo-source", "--out", str(demo)]) == 0
    call(app, root, "add", "--input", demo, code=2)
    before = (root / "dashboard.html").read_bytes()
    src = tmp_path / "source"
    assert app.main(["demo-source", "--out", str(src)]) == 0
    manifest = src / "report.json"
    data = json.loads(manifest.read_bytes())
    if "registry" in data:
        data["registry"] = "../absent.json"
    else:
        data["files"]["catalog"] = "../absent.json"
    call(app, root, "add", "--input", write(manifest, data), code=2)
    assert call(app, root, "validate")["count"] == 0
    assert before == (root / "dashboard.html").read_bytes()
