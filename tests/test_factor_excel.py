"""原五页因子 Excel 的可携带输出；全部使用合成记录。"""
from copy import deepcopy
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from engine.report.factor_excel import finish_excel, workbook_bytes


NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def payload(months=3):
    labels = [f"{2037 + month // 12}-{month % 12 + 1:02d}" for month in range(months)]
    first = {"name": "Sheet1_因子综合体检", "title": "合成因子综合体检", "note": "仅合成示例",
             "headers": ["中文名", "因子ID", "状态灯", "2037 RankIC", "2042 G10超额"],
             "formats": ["text", "text", "text", "0.0000", "0.0%"], "widths": [34, 34, 20, 18, 25],
             "rows": [["合成甲", "000123", "在役", .02, -.03], ["合成乙", "000124", "观察", 0., None], ["合成丙", "000125", "休眠", None, .01]]}
    sheets = [first]
    for number, title, code in [(2, "逐月RankIC矩阵", "0.000"), (3, "逐月G10超额矩阵", "0.0%")]:
        sheets.append({"name": f"Sheet{number}_{title}", "title": title, "note": "缺失留空",
                       "headers": ["中文名", "因子ID", *labels], "formats": ["text", "text"] + [code] * months,
                       "widths": [34, 34] + [12] * months, "heatmap": True,
                       "rows": [[row[0], row[1], *[None if i == 1 else .01 * (i + 1) for i in range(months)]] for row in first["rows"]]})
    sheets.append({"name": "Sheet4_动态相关性簇", "title": "合成簇", "note": "仅合成关联",
                   "headers": ["簇号", "成员数", "最强代表", "平均绝对相关", "最低绝对相关", "成员ID"],
                   "formats": ["text", "0", "text", "0.00", "0.00", "text"], "widths": [14, 12, 60, 24, 24, 95],
                   "rows": [["SYN-C1", 3, "合成甲", .75, .71, "000123、000124、000125"]]})
    sheets.append({"name": "Sheet5_策略分桶推荐池", "title": "合成推荐池", "note": "示例不是推荐",
                   "headers": ["中文名", "因子ID", "建议权重", "RankIC"], "formats": ["text", "text", "0.00%", "0.0000"],
                   "widths": [34, 34, 14, 19], "rows": [[{"formula": "='Sheet1_因子综合体检'!B7"}, "000123", 1., {"formula": "='Sheet1_因子综合体检'!E7"}]]})
    return {"sheets": sheets, "meta": {"source": "synthetic"}}


def parts(content):
    with ZipFile(BytesIO(content)) as archive:
        return {name: ET.fromstring(archive.read(name)) for name in archive.namelist() if name.endswith(".xml")}


def cell(sheet, address):
    return sheet.find(f"s:sheetData/s:row/s:c[@r='{address}']", NS)


def test_five_sheets_preserve_values_formulas_cached_results_and_style():
    data = payload()
    content = workbook_bytes(data)
    roots = parts(content)
    assert [sheet.get("name") for sheet in roots["xl/workbook.xml"].find("s:sheets", NS)] == [sheet["name"] for sheet in data["sheets"]]
    first, pool = roots["xl/worksheets/sheet1.xml"], roots["xl/worksheets/sheet5.xml"]
    assert cell(first, "C7").findtext("s:is/s:t", namespaces=NS) == "000123"
    assert cell(first, "E8").findtext("s:v", namespaces=NS) == "0.0"
    assert cell(first, "F8").find("s:v", NS) is None
    assert cell(pool, "B7").findtext("s:f", namespaces=NS) == "'Sheet1_因子综合体检'!B7"
    assert cell(pool, "B7").findtext("s:v", namespaces=NS) == "合成甲"
    assert float(cell(pool, "E7").findtext("s:v", namespaces=NS)) == .02
    styles = roots["xl/styles.xml"]
    assert {font.find("s:name", NS).get("val") for font in styles.find("s:fonts", NS)} == {"Microsoft YaHei"}
    codes = {item.get("formatCode") for item in styles.find("s:numFmts", NS)}
    assert {"0.00%", "0.0000", "0.0%"} <= codes
    assert len(styles.find("s:dxfs", NS)) == 3
    for number in range(1, 6):
        sheet = roots[f"xl/worksheets/sheet{number}.xml"]
        assert sheet.find("s:sheetViews/s:sheetView/s:pane", NS).attrib == {"xSplit": "3", "ySplit": "6", "topLeftCell": "D7", "activePane": "bottomRight", "state": "frozen"}
        assert sheet.find("s:pageSetup", NS).get("orientation") == "landscape"
        assert sheet.find("s:pageSetup", NS).get("fitToWidth") == "1"
        assert sheet.find("s:pageMargins", NS).get("left") == "0.25"
        table = roots[f"xl/tables/table{number}.xml"]
        assert table.find("s:autoFilter", NS).get("ref") == table.get("ref")
        assert table.find("s:tableStyleInfo", NS).get("name") == "TableStyleLight1"
    rules = first.findall("s:conditionalFormatting/s:cfRule", NS)
    assert [rule.get("text") for rule in rules] == ["在役", "观察", "休眠"]
    assert all(rule.findtext("s:formula", namespaces=NS).startswith("NOT(ISERROR(SEARCH(") for rule in rules)


@pytest.mark.parametrize("months", [0, 1, 3, 18, 30])
def test_month_count_and_year_headers_are_taken_from_input(months):
    data = payload(months)
    roots = parts(workbook_bytes(data))
    first = roots["xl/worksheets/sheet1.xml"]
    assert cell(first, "E6").findtext("s:is/s:t", namespaces=NS) == "2037 RankIC"
    for number in [2, 3]:
        sheet = roots[f"xl/worksheets/sheet{number}.xml"]
        header = sheet.find("s:sheetData/s:row[@r='6']", NS)
        assert len(header) == months + 2
        conditional = sheet.find("s:conditionalFormatting", NS)
        if months:
            assert conditional.get("sqref").startswith("D7:")
            assert [item.get("rgb") for item in conditional.findall("s:cfRule/s:colorScale/s:color", NS)] == ["FFD88078", "FFFFFFFF", "FF70B99A"]
            assert cell(sheet, "D7").findtext("s:v", namespaces=NS) == "0.01"
        else:
            assert conditional is None


def test_empty_sheets_remain_readable_without_invalid_tables_or_heatmaps():
    data = payload(0)
    for sheet in data["sheets"]:
        sheet["rows"] = []
    roots = parts(workbook_bytes(data))
    assert not any(name.startswith("xl/tables/") for name in roots)
    for number in range(1, 6):
        sheet = roots[f"xl/worksheets/sheet{number}.xml"]
        assert sheet.find("s:autoFilter", NS).get("ref").startswith("B6:")
        assert sheet.find("s:conditionalFormatting", NS) is None
        assert sheet.find("s:sheetViews/s:sheetView/s:pane", NS).get("topLeftCell") == "D7"


def test_deterministic_bytes_and_memory_finish():
    data = payload()
    original = deepcopy(data)
    first = workbook_bytes(data)
    assert workbook_bytes(data) == first
    assert finish_excel(first, data["sheets"]) == first
    assert data == original
    with ZipFile(BytesIO(first)) as archive:
        assert all(item.date_time == (1980, 1, 1, 0, 0, 0) for item in archive.infolist())
        assert not any("externalLink" in name or "vbaProject" in name for name in archive.namelist())
        assert b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"' in archive.read("[Content_Types].xml")
        assert b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"' in archive.read("_rels/.rels")


@pytest.mark.parametrize("text", ['=HYPERLINK("https://invalid.example","x")', "+cmd|' /C calc'!A0", "@SUM(A1:A2)", "-2+3"])
def test_user_formula_like_text_is_inert(text):
    data = payload()
    data["sheets"][0]["rows"][0][0] = text
    roots = parts(workbook_bytes(data))
    item = cell(roots["xl/worksheets/sheet1.xml"], "B7")
    assert item.get("t") == "inlineStr"
    assert item.findtext("s:is/s:t", namespaces=NS) == text
    assert item.find("s:f", NS) is None
    # 推荐池只保留直接引用；缓存中的公式样文字同样不是另一个公式。
    cached = cell(roots["xl/worksheets/sheet5.xml"], "B7")
    assert cached.findtext("s:v", namespaces=NS) == text


@pytest.mark.parametrize("formula", ["=SUM(A1:A2)", '=WEBSERVICE("https://invalid.example")', "='[external.xlsx]Sheet1'!B7", "='Sheet1_因子综合体检'!A7", "='Sheet1_因子综合体检'!B100", "='Sheet1_因子综合体检'!B7+1"])
def test_reject_arbitrary_or_out_of_range_formulas(formula):
    data = payload()
    data["sheets"][4]["rows"][0][0] = {"formula": formula}
    with pytest.raises(ValueError, match="公式"):
        workbook_bytes(data)


def test_missing_reference_cached_as_excel_zero_without_filling_source():
    data = payload()
    data["sheets"][4]["rows"][0][3] = {"formula": "='Sheet1_因子综合体检'!F8"}
    roots = parts(workbook_bytes(data))
    assert cell(roots["xl/worksheets/sheet1.xml"], "F8").find("s:v", NS) is None
    assert cell(roots["xl/worksheets/sheet5.xml"], "E7").findtext("s:v", namespaces=NS) == "0"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), "bad\x01text"])
def test_invalid_values_fail_clearly(value):
    data = payload()
    data["sheets"][0]["rows"][0][3] = value
    with pytest.raises(ValueError):
        workbook_bytes(data)


def test_structural_mismatch_and_duplicate_headers_fail():
    data = payload()
    data["sheets"][0]["rows"][0].pop()
    with pytest.raises(ValueError, match="等宽"):
        workbook_bytes(data)
    data = payload()
    data["sheets"][0]["headers"][1] = "中文名"
    with pytest.raises(ValueError, match="表头"):
        workbook_bytes(data)


def test_cluster_long_members_wrap_and_expand_height():
    data = payload()
    data["sheets"][3]["rows"][0][5] = "、".join(f"SYN-{index:04d}" for index in range(150))
    roots = parts(workbook_bytes(data))
    sheet = roots["xl/worksheets/sheet4.xml"]
    assert float(sheet.find("s:sheetData/s:row[@r='7']", NS).get("ht")) > 15
    style_id = int(cell(sheet, "G7").get("s"))
    assert roots["xl/styles.xml"].find("s:cellXfs", NS)[style_id].find("s:alignment", NS).get("wrapText") == "1"
