"""以原五页版式写出因子 Excel；运行时只使用 Python 标准库。

输入保持 excel_payload 的 sheets/meta 结构。样式来自纯合成工作簿，
不包含私有生成依赖。文本始终作为文本写入，只允许推荐池引用首表单格。
"""

from copy import deepcopy
from io import BytesIO
import json
import math
from numbers import Integral, Real
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
ET.register_namespace("", NS)
ET.register_namespace("r", REL)
ET.register_namespace("a", "http://schemas.openxmlformats.org/drawingml/2006/main")


def _q(name):
    return f"{{{NS}}}{name}"


def _xml(root):
    # OPC 清单与关系使用默认命名空间，兼容严格的包读取器。
    namespace = root.tag.partition("}")[0][1:] if root.tag.startswith("{") else ""
    if namespace in (CONTENT, PACKAGE_REL):
        root = deepcopy(root)
        for element in root.iter():
            element.tag = element.tag.split("}", 1)[-1]
        root.set("xmlns", namespace)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _package(parts):
    """固定 ZIP 条目顺序、时间和权限，使同一输入可按字节核验。"""
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(parts):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            archive.writestr(info, parts[name], compresslevel=9)
    return output.getvalue()


def _column(number):
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _text(value):
    if not isinstance(value, str):
        raise ValueError("表名、标题、说明和表头必须是字符串")
    if len(value) > 32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value):
        raise ValueError("Excel 文本超长或包含非法 XML 字符")
    return value


def _cell(row, address, value, style, formula=None):
    cell = ET.SubElement(row, _q("c"), {"r": address, "s": str(style)})
    if formula is not None:
        ET.SubElement(cell, _q("f")).text = formula[1:]
    if value is None or value == "":
        return
    if isinstance(value, str):
        _text(value)
        # 不把 =、+、-、@ 开头的用户文本转换为公式。
        cell.set("t", "str" if formula else "inlineStr")
        if formula:
            ET.SubElement(cell, _q("v")).text = value
        else:
            inline = ET.SubElement(cell, _q("is"))
            ET.SubElement(inline, _q("t"), {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = value
    elif isinstance(value, bool):
        cell.set("t", "b")
        ET.SubElement(cell, _q("v")).text = "1" if value else "0"
    elif isinstance(value, Real) and math.isfinite(value):
        cell.set("t", "n")
        ET.SubElement(cell, _q("v")).text = str(int(value)) if isinstance(value, Integral) else repr(float(value))
    else:
        raise ValueError(f"{address} 必须是文本、有限数值、布尔值或空值")


def _reference(value, sheet_number, sheets):
    """只接受原推荐池的内部单格引用，不接受函数、外链或任意表达式。"""
    formula = value.get("formula")
    matched = re.fullmatch(r"='((?:[^']|'')+)'!([A-Z]{1,3})([1-9][0-9]*)", formula) if isinstance(formula, str) else None
    if sheet_number != 5 or set(value) != {"formula"} or not matched:
        raise ValueError("只允许第五页引用第一页面内数据的跨表单格公式")
    name, letters, line = matched.groups()
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - 64
    row_index, column_index = int(line) - 7, column - 2
    first = sheets[0]
    if name.replace("''", "'") != first["name"] or not (0 <= row_index < len(first["rows"]) and 0 <= column_index < len(first["headers"])):
        raise ValueError("推荐池公式引用了不存在的首表数据单元格")
    cached = first["rows"][row_index][column_index]
    if isinstance(cached, dict):
        raise ValueError("首表数据不能包含嵌套公式")
    # Excel 的直接单格引用对空单元格返回 0；实际源单元格仍保持空白。
    return formula, 0 if cached is None or cached == "" else cached


def _cluster_height(values, widths):
    """保留原簇页换行；无字体引擎时按字符宽度估算长文本行高。"""
    lines = 1
    for value, width in zip(values[2:], widths[2:]):
        if not isinstance(value, str):
            continue
        cell_lines = 0
        for paragraph in value.split("\n"):
            pixels = sum(13.33 if unicodedata.east_asian_width(char) in "WF" else 7.0 for char in paragraph)
            cell_lines += max(1, math.ceil(pixels / max(1, width * 9 - 6)))
        lines = max(lines, cell_lines)
    return min(409.5, 15 * lines)


def finish_excel(content, sheets):
    """从原 finish_excel 抽取的内存收尾：冻结、字体、打印和重算设置。"""
    if not isinstance(content, bytes):
        raise TypeError("finish_excel 接收工作簿 bytes")
    parts = {}
    with ZipFile(BytesIO(content)) as source:
        for name in source.namelist():
            data = source.read(name)
            if name == "xl/workbook.xml":
                root = ET.fromstring(data)
                calc = root.find(_q("calcPr"))
                if calc is None:
                    calc = ET.SubElement(root, _q("calcPr"))
                calc.attrib.update(calcMode="autoNoTable", iterate="1", iterateCount="100", iterateDelta="0.001", fullCalcOnLoad="1")
                data = _xml(root)
            elif name == "xl/styles.xml":
                root = ET.fromstring(data)
                for font in root.findall(f"{_q('fonts')}/{_q('font')}"):
                    font_name = font.find(_q("name"))
                    if font_name is not None:
                        font_name.set("val", "Microsoft YaHei")
                for style in root.findall(f"{_q('cellXfs')}/{_q('xf')}") + root.findall(f"{_q('cellStyleXfs')}/{_q('xf')}"):
                    alignment = style.find(_q("alignment"))
                    if alignment is None:
                        alignment = ET.SubElement(style, _q("alignment"))
                    alignment.set("vertical", "center")
                    style.set("applyAlignment", "1")
                data = _xml(root)
            elif name.startswith("xl/theme/") and name.endswith(".xml"):
                root = ET.fromstring(data)
                drawing = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
                for font in root.findall(".//a:majorFont/a:latin", drawing) + root.findall(".//a:minorFont/a:latin", drawing):
                    font.set("typeface", "Microsoft YaHei")
                data = _xml(root)
            elif re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name):
                root = ET.fromstring(data)
                view = root.find(f"{_q('sheetViews')}/{_q('sheetView')}")
                if view is not None:
                    view.set("showGridLines", "0")
                    for child in list(view):
                        if child.tag in (_q("pane"), _q("selection")):
                            view.remove(child)
                    view.insert(0, ET.Element(_q("pane"), {"xSplit": "3", "ySplit": "6", "topLeftCell": "D7", "activePane": "bottomRight", "state": "frozen"}))
                    ET.SubElement(view, _q("selection"), {"pane": "bottomRight", "activeCell": "D7", "sqref": "D7"})
                margins = root.find(_q("pageMargins"))
                if margins is not None:
                    margins.attrib.update(left="0.25", right="0.25", top="0.25", bottom="0.25")
                setup = root.find(_q("pageSetup"))
                if setup is None:
                    setup = ET.Element(_q("pageSetup"))
                    index = list(root).index(margins) + 1 if margins is not None else len(root)
                    root.insert(index, setup)
                setup.attrib.update(orientation="landscape", fitToWidth="1", fitToHeight="0")
                data = _xml(root)
            parts[name] = data
    return _package(parts)


def workbook_bytes(data):
    """把 excel_payload 的五页 dict 写为确定性 XLSX 字节，不读取任何库。"""
    if not isinstance(data, dict) or not isinstance(data.get("sheets"), list) or len(data["sheets"]) != 5:
        raise ValueError("因子 Excel 输入必须包含五页 sheets")
    sheets = data["sheets"]
    bundle = json.loads(Path(__file__).with_name("factor_excel_style.json").read_text(encoding="utf-8"))
    names = set()
    for spec in sheets:
        if not isinstance(spec, dict) or any(key not in spec for key in ("name", "title", "note", "headers", "formats", "widths", "rows")):
            raise ValueError("每页需要 name/title/note/headers/formats/widths/rows")
        name = _text(spec["name"])
        if not name or len(name) > 31 or re.search(r"[\[\]:*?/\\]", name) or name.startswith("'") or name.endswith("'") or name.casefold() in names:
            raise ValueError("工作表名称为空、重复或不符合 Excel 规则")
        names.add(name.casefold())
        _text(spec["title"])
        _text(spec["note"])
        headers = spec["headers"]
        if not isinstance(headers, list) or not 2 <= len(headers) <= 16383 or any(not _text(header) or len(header) > 255 for header in headers) or len({header.casefold() for header in headers}) != len(headers):
            raise ValueError("表头需要至少两列、不重复的非空文本")
        if not isinstance(spec["rows"], list) or len(spec["rows"]) > 1048570 or any(not isinstance(row, (list, tuple)) or len(row) != len(headers) for row in spec["rows"]):
            raise ValueError("数据行必须与表头等宽且不超过 Excel 行数限制")
        if not isinstance(spec["formats"], list) or len(spec["formats"]) != len(headers) or any(code not in bundle["body_styles"] for code in spec["formats"]):
            raise ValueError("数字格式需与表头等宽，且使用原五页格式")
        if not isinstance(spec["widths"], list) or len(spec["widths"]) != len(headers) or any(isinstance(width, bool) or not isinstance(width, Real) or not math.isfinite(width) or not 0 < width <= 255 for width in spec["widths"]):
            raise ValueError("列宽需与表头等宽，且为 (0, 255] 的有限数值")

    # 样式文件只含合成版式；数据、表格范围和引用都在本次输入上构造。
    styles = ET.fromstring(bundle["styles_xml"])
    style_ids = bundle["styles"]
    wrapped = dict(bundle["wrapped_styles"])
    cell_styles = styles.find(_q("cellXfs"))
    for code in sheets[3]["formats"][2:]:
        if code not in wrapped:
            style = deepcopy(cell_styles[bundle["body_styles"][code]])
            style.find(_q("alignment")).set("wrapText", "1")
            wrapped[code] = len(cell_styles)
            cell_styles.append(style)
    cell_styles.set("count", str(len(cell_styles)))
    parts = {"xl/styles.xml": _xml(styles), "xl/theme/theme1.xml": bundle["theme_xml"].encode("utf-8")}
    workbook = ET.Element(_q("workbook"))
    book_sheets = ET.SubElement(workbook, _q("sheets"))
    relations = ET.Element(f"{{{PACKAGE_REL}}}Relationships")
    content_types = ET.Element(f"{{{CONTENT}}}Types")
    for extension, kind in [("rels", "application/vnd.openxmlformats-package.relationships+xml"), ("xml", "application/xml")]:
        ET.SubElement(content_types, f"{{{CONTENT}}}Default", {"Extension": extension, "ContentType": kind})
    overrides = {"/xl/workbook.xml": "sheet.main", "/xl/styles.xml": "styles", "/xl/theme/theme1.xml": "theme"}

    for number, spec in enumerate(sheets, 1):
        end = _column(len(spec["headers"]) + 1)
        last = len(spec["rows"]) + 6
        ET.SubElement(book_sheets, _q("sheet"), {"name": spec["name"], "sheetId": str(number), f"{{{REL}}}id": f"rId{number}"})
        ET.SubElement(relations, f"{{{PACKAGE_REL}}}Relationship", {"Id": f"rId{number}", "Type": REL + "/worksheet", "Target": f"worksheets/sheet{number}.xml"})
        overrides[f"/xl/worksheets/sheet{number}.xml"] = "worksheet"
        sheet = ET.Element(_q("worksheet"))
        properties = ET.SubElement(sheet, _q("sheetPr"))
        ET.SubElement(properties, _q("pageSetUpPr"), {"fitToPage": "1"})
        views = ET.SubElement(sheet, _q("sheetViews"))
        ET.SubElement(views, _q("sheetView"), {"showGridLines": "0", "workbookViewId": "0"})
        ET.SubElement(sheet, _q("sheetFormatPr"), {"defaultRowHeight": "15"})
        columns = ET.SubElement(sheet, _q("cols"))
        for index, width in enumerate(spec["widths"], 2):
            ET.SubElement(columns, _q("col"), {"min": str(index), "max": str(index), "width": str(width), "hidden": "0", "customWidth": "1"})
        ET.SubElement(columns, _q("col"), {"min": "1", "max": "1", "width": bundle["marker_width"], "hidden": "0", "customWidth": "1"})
        grid = ET.SubElement(sheet, _q("sheetData"))
        for line in range(2, 7):
            height = 23 if line == 2 else 32 if line == 6 else 14
            row = ET.SubElement(grid, _q("row"), {"r": str(line), "ht": str(height), "customHeight": "1"})
            if line == 2:
                _cell(row, "A2", "x", style_ids["marker"])
            for index in range(len(spec["headers"])):
                address = _column(index + 2) + str(line)
                value, style = None, style_ids["base"]
                if line == 2:
                    value, style = (spec["title"] if index == 0 else None), style_ids["title"] if index == 0 else style_ids["title_border"]
                elif line == 3 and index == 0:
                    value = spec["name"]
                elif line == 5 and index == 0:
                    value, style = spec["note"], style_ids["note"]
                elif line == 6:
                    value, style = spec["headers"][index], style_ids["header"]
                _cell(row, address, value, style)
        for line, values in enumerate(spec["rows"] or [[None] * len(spec["headers"])], 7):
            height = _cluster_height(values, spec["widths"]) if number == 4 and spec["rows"] else 14
            row = ET.SubElement(grid, _q("row"), {"r": str(line), "ht": str(height), "customHeight": "1"})
            if number == 4 and spec["rows"]:
                row.set("hidden", "0")
            for index, (value, code) in enumerate(zip(values, spec["formats"])):
                style = wrapped[code] if number == 4 and spec["rows"] and index >= 2 else bundle["body_styles"][code]
                formula = None
                if isinstance(value, dict):
                    formula, value = _reference(value, number, sheets)
                _cell(row, _column(index + 2) + str(line), value, style, formula)
        if not spec["rows"]:
            ET.SubElement(sheet, _q("autoFilter"), {"ref": f"B6:{end}6"})
        if spec.get("heatmap") and spec["rows"] and len(spec["headers"]) > 2:
            conditional = ET.SubElement(sheet, _q("conditionalFormatting"), {"sqref": f"D7:{end}{last}"})
            rule = ET.SubElement(conditional, _q("cfRule"), {"type": "colorScale", "priority": "1"})
            scale = ET.SubElement(rule, _q("colorScale"))
            for kind in ["min", "num", "max"]:
                ET.SubElement(scale, _q("cfvo"), {"type": kind, **({"val": "0"} if kind == "num" else {})})
            for color in ["FFD88078", "FFFFFFFF", "FF70B99A"]:
                ET.SubElement(scale, _q("color"), {"rgb": color})
        if number == 1 and spec["rows"]:
            conditional = ET.SubElement(sheet, _q("conditionalFormatting"), {"sqref": f"D7:D{last}"})
            for index, label in enumerate(["在役", "观察", "休眠"]):
                rule = ET.SubElement(conditional, _q("cfRule"), {"type": "containsText", "dxfId": str(index), "priority": str(index + 1), "operator": "containsText", "text": label})
                ET.SubElement(rule, _q("formula")).text = f'NOT(ISERROR(SEARCH("{label}",D7)))'
        ET.SubElement(sheet, _q("pageMargins"), bundle["page_margins"])
        if spec["rows"]:
            table_parts = ET.SubElement(sheet, _q("tableParts"), {"count": "1"})
            ET.SubElement(table_parts, _q("tablePart"), {f"{{{REL}}}id": "rId1"})
            table = ET.Element(_q("table"), {"id": str(number), "name": f"FactorBankTable{number}", "displayName": f"FactorBankTable{number}", "ref": f"B6:{end}{last}", "headerRowCount": "1", "totalsRowCount": "0", "totalsRowShown": "0"})
            ET.SubElement(table, _q("autoFilter"), {"ref": f"B6:{end}{last}"})
            table_columns = ET.SubElement(table, _q("tableColumns"), {"count": str(len(spec["headers"]))})
            for index, header in enumerate(spec["headers"], 1):
                ET.SubElement(table_columns, _q("tableColumn"), {"id": str(index), "name": header})
            ET.SubElement(table, _q("tableStyleInfo"), bundle["table_style"])
            parts[f"xl/tables/table{number}.xml"] = _xml(table)
            overrides[f"/xl/tables/table{number}.xml"] = "table"
            table_relationships = ET.Element(f"{{{PACKAGE_REL}}}Relationships")
            ET.SubElement(table_relationships, f"{{{PACKAGE_REL}}}Relationship", {"Id": "rId1", "Type": REL + "/table", "Target": f"../tables/table{number}.xml"})
            parts[f"xl/worksheets/_rels/sheet{number}.xml.rels"] = _xml(table_relationships)
        parts[f"xl/worksheets/sheet{number}.xml"] = _xml(sheet)

    for identifier, kind, target in [("rStyles", "styles", "styles.xml"), ("rTheme", "theme", "theme/theme1.xml")]:
        ET.SubElement(relations, f"{{{PACKAGE_REL}}}Relationship", {"Id": identifier, "Type": REL + "/" + kind, "Target": target})
    parts["xl/workbook.xml"] = _xml(workbook)
    parts["xl/_rels/workbook.xml.rels"] = _xml(relations)
    root_relationships = ET.Element(f"{{{PACKAGE_REL}}}Relationships")
    ET.SubElement(root_relationships, f"{{{PACKAGE_REL}}}Relationship", {"Id": "rWorkbook", "Type": REL + "/officeDocument", "Target": "xl/workbook.xml"})
    parts["_rels/.rels"] = _xml(root_relationships)
    for name, kind in overrides.items():
        media = "application/vnd.openxmlformats-officedocument." + ("theme+xml" if kind == "theme" else "spreadsheetml." + kind + "+xml")
        ET.SubElement(content_types, f"{{{CONTENT}}}Override", {"PartName": name, "ContentType": media})
    parts["[Content_Types].xml"] = _xml(content_types)
    return finish_excel(_package(parts), sheets)
