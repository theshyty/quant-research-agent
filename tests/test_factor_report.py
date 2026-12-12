"""原版页面的自备源、个人记录和五表口径验收，只使用合成数据。"""

from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

from engine.report.factor_report import demo_source, load_source, members, render, source_from_tables
from engine.report.factor_usage import USAGES, select_pool


def bank(html):
    return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S).group(1))


def personal(*, ident="P-01", version="v1", summary=False):
    row = {"id": ident, "version": version, "name": "个人定义", "formula": "score(close)",
           "direction": 1, "horizon": 7, "source": "合成验证", "notes": "无正式准入", "tags": ["合成"],
           "start": "2023-01-01", "end": "2024-12-31", "synthetic": True}
    if summary:
        row["summary"] = {"kind": "factor_diagnostics", "horizon": 7, "direction": 1, "groups": 3,
                          "ic": {"mean": .04, "n_obs": 20, "hac_t": 2., "maxlags": 7},
                          "group_returns": {f"group_{i}": {"mean": i * .01} for i in range(1, 4)},
                          "coverage": {"common_rows": 120, "scored_eligible_rows": 126}}
    return row


@pytest.fixture
def complete(tmp_path):
    directory = tmp_path / "source"
    directory.mkdir()
    manifest = demo_source(directory)
    return directory, manifest, load_source(directory, manifest)


def test_complete_source_preserves_original_ids_and_six_usage_pools(complete):
    _, _, source = complete
    html, payload = render([], source)
    data = bank(html)
    assert list(members(source)) == ["SYN-01", "SYN-02", "SYN-03"]
    assert [row["factor_id"] for row in data["factors"]] == list(members(source))
    assert data["pool_counts"] == {"linear": 1, "tree": 1, "risk_filter": 1,
                                   "crowding_filter": 1, "regime": 0, "conditional": 0}
    assert len(payload["sheets"]) == 5
    assert payload["sheets"][4]["rows"][0][0] == {"formula": "='Sheet1_因子综合体检'!B7"}
    assert payload["sheets"][4]["rows"][0][1] == "SYN-01"
    assert "2023 RankIC" in payload["sheets"][0]["headers"]
    assert "2021 RankIC" not in payload["sheets"][0]["headers"]
    assert "2024-12" in payload["sheets"][1]["headers"]
    assert "纯合成" in data["meta"]["scope_note"]


def test_snapshot_restores_after_original_files_changed(complete):
    directory, manifest, source = complete
    restored = json.loads(json.dumps(source, sort_keys=True, ensure_ascii=False))
    expected_html, expected_excel = render([], source)
    for ref in manifest["files"].values():
        (directory / ref).write_bytes(b"changed after snapshot")
    actual_html, actual_excel = render([], restored)
    assert bank(actual_html) == bank(expected_html)
    assert actual_excel == expected_excel


def test_table_api_aligns_matrix_by_identifiers(complete):
    import pandas as pd
    _, _, source = complete
    ids = source["matrix"]["ids"]
    frame = pd.DataFrame(source["matrix"]["values"], index=ids, columns=ids)
    frame = frame.loc[ids[::-1], ids[1:] + ids[:1]]
    rebuilt = source_from_tables(source["catalog"], source["monthly"][::-1], source["horizons"][::-1],
                                 frame, {"clusters": source["clusters"]}, version="own-reader")
    assert rebuilt["matrix"] == source["matrix"]
    assert bank(render([], rebuilt)[0])["factors"] == bank(render([], source)[0])["factors"]


def test_window_and_three_groups_come_from_input(complete):
    _, _, source = complete
    source = deepcopy(source)
    source["catalog"]["meta"].update(start="2017-01-01", end="2018-12-31", main_horizon=3,
                                      benchmark="另一合成基准", group_count=3)
    for row in source["catalog"]["factors"]:
        row["group_mean_returns"] = row["group_mean_returns"][:3]
    for row in source["monthly"]:
        row["month"] = str(int(row["month"][:4]) - 6) + row["month"][4:]
    for row in source["catalog"]["yearly_metrics"]:
        row["year"] = str(int(row["year"]) - 6)
    html, payload = render([], source)
    data = bank(html)
    assert data["factors"][0]["evaluation_horizon"] == 3
    assert data["factors"][0]["evaluation_groups"] == 3
    assert "另一合成基准" in data["factors"][0]["report_basis"]
    headers = payload["sheets"][0]["headers"]
    assert "2017 RankIC" in headers and "2023 RankIC" not in headers
    assert "G3平均标签收益" in headers and "G4平均标签收益" not in headers
    assert "统一 H5" not in html and "2026-11月底" not in html
    assert "for(let year=2021" not in html


def test_empty_and_personal_diagnostics_need_only_standard_library(tmp_path):
    script = """import json,sys
from engine.report.factor_report import render
rows=json.loads(sys.argv[1])
html,excel=render(rows)
assert len(excel['sheets'])==5
assert not set(sys.modules)&{'numpy','pandas','pyarrow','torch'}
print(len(html))
"""
    for rows in ([], [personal()], [personal(summary=True)]):
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", "-S", "-c", script,
                                 json.dumps(rows, ensure_ascii=False)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 0, result.stderr


def test_personal_diagnostics_keep_own_horizon_groups_and_missing_evidence():
    html, payload = render([personal(summary=True)])
    data = bank(html)
    row = data["factors"][0]
    assert row["factor_id"] == "P-01@v1"
    assert row["rank_ic_mean"] == .04 and row["diagnostic_hac_t"] == 2.
    assert row["evaluation_horizon"] == 7 and row["evaluation_groups"] == 3
    assert row["primary_horizon"] == 7
    assert row["rank_ic_ir"] is None and row["rank_ic_tstat"] is None
    assert row["g10_ann_excess_h00852"] is None and row["avg_coverage"] is None
    assert row["group_mean_returns"] == [.01, .02, .03]
    assert row["usage_review"] and not row["allowed_uses"] and not row["selected_uses"]
    assert row["lifecycle_status"] == "⚪ 证据待补"
    assert data["details"][row["factor_id"]] == {"monthly": [], "horizons": []}
    assert not payload["sheets"][4]["rows"]
    assert "G4平均标签收益" not in payload["sheets"][0]["headers"]


def test_missing_approval_does_not_enter_pool(complete):
    _, _, source = complete
    source["catalog"]["factors"][0].pop("admission_tier")
    row = bank(render([], source)[0])["factors"][0]
    assert row["lifecycle_status"] == "⚪ 证据待补"
    assert not row["selected_uses"]


def test_sparse_months_stay_blank(complete):
    _, _, source = complete
    source["monthly"] = [row for row in source["monthly"] if not (row["factor_id"] == "SYN-01" and row["month"] == "2023-02")]
    _, payload = render([], source)
    sheet = payload["sheets"][1]
    month_col = sheet["headers"].index("2023-02")
    assert sheet["rows"][0][month_col] is None


def test_personal_ids_disambiguate_collisions_without_changing_original(complete):
    _, _, source = complete
    original = "SYN-01"
    replacement = "P-01@v1"
    source["catalog"]["factors"][0]["factor_id"] = replacement
    for table in (source["monthly"], source["horizons"], source["catalog"]["yearly_metrics"]):
        for row in table:
            if row["factor_id"] == original:
                row["factor_id"] = replacement
    source["matrix"]["ids"][0] = replacement
    source["clusters"][0]["members"] = [replacement]
    source["clusters"][0]["representatives"] = [replacement]
    rows = bank(render([personal(), personal(version="v2")], source)[0])["factors"]
    assert rows[0]["factor_id"] == replacement
    assert rows[-2]["factor_id"] == replacement + " [个人1]"
    assert rows[-1]["factor_id"] == "P-01@v2"
    with pytest.raises(ValueError, match="重复"):
        render([personal(), personal()], source)


@pytest.mark.parametrize("reference", ["../outside.json", "C:/outside.json", "/outside.json"])
def test_manifest_rejects_escape_before_reading(complete, reference):
    directory, manifest, _ = complete
    manifest["files"]["catalog"] = reference
    with pytest.raises(ValueError, match="相对路径|超出"):
        load_source(directory, manifest)


@pytest.mark.parametrize("problem", ["duplicate_id", "duplicate_month", "duplicate_horizon", "wrong_date",
                                      "wrong_year", "wrong_axis", "asymmetry", "range", "diagonal", "infinity", "cluster"])
def test_invalid_snapshot_rejected(complete, problem):
    _, _, source = complete
    if problem == "duplicate_id":
        source["catalog"]["factors"].append(deepcopy(source["catalog"]["factors"][0]))
    elif problem == "duplicate_month":
        source["monthly"].append(deepcopy(source["monthly"][0]))
    elif problem == "duplicate_horizon":
        source["horizons"].append(deepcopy(source["horizons"][0]))
    elif problem == "wrong_date":
        source["monthly"][0]["month"] = "2023-13"
    elif problem == "wrong_year":
        source["catalog"]["yearly_metrics"][0]["year"] = "2018"
    elif problem == "wrong_axis":
        source["matrix"]["ids"][0] = "UNKNOWN"
    elif problem == "asymmetry":
        source["matrix"]["values"][0][1] = .3
    elif problem == "range":
        source["matrix"]["values"][0][1] = 1.1
    elif problem == "diagonal":
        source["matrix"]["values"][0][0] = None
    elif problem == "infinity":
        source["catalog"]["factors"][0]["rank_ic_ir"] = float("inf")
    else:
        source["clusters"][0]["members"] = ["UNKNOWN"]
    with pytest.raises(ValueError):
        render([], source)


def test_embedded_json_does_not_break_out_of_script():
    row = personal(summary=True)
    row["name"] = row["formula"] = '</script><img src=x onerror="alert(1)">'
    html, payload = render([row])
    assert row["formula"] not in html
    assert bank(html)["factors"][0]["formula"] == row["formula"]
    assert payload["sheets"][0]["rows"][0][0] == row["name"]
    assert "${esc(row.formula)}" in html


def test_conditional_off_and_unknown_have_no_linear_weights(complete):
    _, _, source = complete
    row = source["catalog"]["factors"][0]
    row.update(admission_tier="alpha_track_b_conditional_regime", allowed_uses=["conditional"],
               applicable_regime="synthetic-regime", off_behavior="zero_weight")
    factors = source["catalog"]["factors"]
    matrix = source["matrix"]["values"]
    unknown = select_pool(factors, matrix, usage="conditional")
    off = select_pool(factors, matrix, usage="conditional", regime_states={"synthetic-regime": False})
    on = select_pool(factors, matrix, usage="conditional", regime_states={"synthetic-regime": True})
    assert unknown[0]["gate_state"] == "UNKNOWN" and unknown[0]["suggested_weight"] == 0
    assert off[0]["gate_state"] == "OFF" and off[0]["suggested_weight"] == 0
    assert on[0]["suggested_weight"] == 1
    assert not select_pool(factors, matrix, usage="linear")


def test_demo_refuses_existing_content(tmp_path):
    (tmp_path / "keep.txt").write_text("original", encoding="utf-8")
    with pytest.raises(ValueError, match="空目录"):
        demo_source(tmp_path)
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("note", ["仅用于树模型", "只作为GBDT特征", "仅限于浅树"])
def test_tree_only_declaration_prohibits_linear(complete, note):
    _, _, source = complete
    source["catalog"]["factors"][0].update(usage_note=note, allowed_uses=["tree"])
    data = bank(render([], source)[0])
    row = data["factors"][0]
    assert row["allowed_uses"] == ["tree"]
    assert "linear" in row["forbidden_uses"]
    assert data["pool_counts"]["linear"] == 0
    assert data["pool_counts"]["tree"] == 1


def test_tree_only_note_conflicts_with_explicit_linear_permission(complete):
    _, _, source = complete
    source["catalog"]["factors"][0]["usage_note"] = "仅用于树模型"
    row = bank(render([], source)[0])["factors"][0]
    assert row["usage_review"] and not row["allowed_uses"]
    assert "许可与禁用冲突" in row["usage_reason"]
