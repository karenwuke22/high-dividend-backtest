#!/usr/bin/env python3
import copy
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
NS = {"a": MAIN_NS}
ET.register_namespace("", MAIN_NS)


def qn(tag: str) -> str:
    return f"{{{MAIN_NS}}}{tag}"


def index_to_col(idx: int) -> str:
    chars = []
    while idx:
        idx, rem = divmod(idx - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def split_ref(ref: str) -> tuple[str, int]:
    i = 0
    while i < len(ref) and ref[i].isalpha():
        i += 1
    return ref[:i], int(ref[i:])


def make_shared_string(text: str) -> ET.Element:
    si = ET.Element(qn("si"))
    t = ET.SubElement(si, qn("t"))
    if text != text.strip() or "  " in text or "\n" in text:
        t.attrib[f"{{{XML_NS}}}space"] = "preserve"
    t.text = text
    return si


def read_sheet_rows(path: Path, sheet_name: str) -> list[list[str]]:
    with zipfile.ZipFile(path) as zf:
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}
        target = None
        for sheet in workbook.findall("a:sheets/a:sheet", NS):
            if sheet.attrib["name"] == sheet_name:
                rel_id = sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
                target = rel_map[rel_id].lstrip("/")
                break
        if target is None:
            raise ValueError(sheet_name)
        if not target.startswith("xl/"):
            target = f"xl/{target}"
        sheet = ET.fromstring(zf.read(target))
        rows = []
        for row in sheet.findall(".//a:sheetData/a:row", NS):
            values = []
            for cell in row.findall("a:c", NS):
                cell_type = cell.attrib.get("t")
                if cell_type == "inlineStr":
                    values.append("".join(t.text or "" for t in cell.findall(".//a:t", NS)))
                else:
                    v = cell.find("a:v", NS)
                    values.append("" if v is None or v.text is None else v.text)
            rows.append(values)
        return rows


def replace_period(template: str, concrete: str) -> str:
    pairs = [
        ("去年年报", concrete),
        ("今年年报", concrete),
        ("去年中报", concrete),
        ("今年中报", concrete),
        ("去年三季", concrete),
        ("今年三季", concrete),
        ("去年一季", concrete),
        ("今年一季", concrete),
    ]
    result = template
    for old, new in pairs:
        result = result.replace(old, new)
    return result


def build_expected_map(spec_path: Path) -> dict[str, list[str]]:
    rows = read_sheet_rows(spec_path, "换仓节点字段清单")
    expected = {}
    for row in rows[1:]:
        if not row or not row[0].isdigit():
            continue
        date = row[0]
        expected[date] = [
            "证券代码",
            "证券名称",
            replace_period(row[2], row[3]),
            row[5],
            row[6],
            row[7],
            row[11],
            row[12],
            row[13],
            row[14],
            row[15],
            row[16],
            row[17],
            row[18],
            row[19],
            row[20],
            replace_period(row[21], row[22]),
            replace_period(row[24], row[25]),
            replace_period(row[27], row[28]),
            replace_period(row[30], row[31]),
            replace_period(row[33], row[34]),
            f"市盈率（PE，TTM）\n[交易日期] {date}\n[TTM基准日] 报表截止日期",
        ]
    return expected


REORDER_COLUMNS = {
    "20181031.xlsx": ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "V", "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U"],
    "20190430.xlsx": ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "V", "M", "N", "O", "P", "Q", "R", "S", "T", "U"],
    "20190831.xlsx": ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "V", "N", "O", "P", "Q", "R", "S", "T", "U"],
    "20191031.xlsx": ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "V", "O", "P", "Q", "R", "S", "T", "U"],
    "20200430.xlsx": ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "V", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U"],
    "20240831.xlsx": ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "V", "N", "O", "P", "Q", "R", "S", "T", "U"],
    "20250831.xlsx": ["A", "B", "C", "D", "E", "F", "G", "H", "I", "V", "J", "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U"],
    "20251031.xlsx": ["A", "B", "F", "C", "D", "E", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "S", "Q", "R", "T", "U", "V"],
}


def rebuild_one(path: Path, keep_cols: list[str], expected_headers: list[str]) -> dict:
    with zipfile.ZipFile(path, "r") as zf:
        files = {name: zf.read(name) for name in zf.namelist()}

    shared_root = ET.fromstring(files["xl/sharedStrings.xml"])
    shared_strings = []
    shared_index = {}
    for idx, si in enumerate(shared_root.findall("a:si", NS)):
        text = "".join(t.text or "" for t in si.findall(".//a:t", NS))
        shared_strings.append(text)
        shared_index.setdefault(text, idx)

    def ensure_shared(text: str) -> int:
        if text in shared_index:
            return shared_index[text]
        idx = len(shared_strings)
        shared_strings.append(text)
        shared_index[text] = idx
        shared_root.append(make_shared_string(text))
        return idx

    sheet_root = ET.fromstring(files["xl/worksheets/sheet1.xml"])
    sheet_data = sheet_root.find("a:sheetData", NS)
    rows = sheet_data.findall("a:row", NS)
    max_row = max(int(row.attrib["r"]) for row in rows)

    col_map = {old: index_to_col(i + 1) for i, old in enumerate(keep_cols)}

    for row in rows:
        row_idx = int(row.attrib["r"])
        cell_map = {}
        for cell in row.findall("a:c", NS):
            old_col, _ = split_ref(cell.attrib["r"])
            cell_map[old_col] = cell

        for cell in list(row):
            row.remove(cell)

        for old_col in keep_cols:
            source = cell_map.get(old_col)
            if source is None:
                new_cell = ET.Element(qn("c"), {"r": f"{col_map[old_col]}{row_idx}"})
            else:
                new_cell = copy.deepcopy(source)
                new_cell.attrib["r"] = f"{col_map[old_col]}{row_idx}"

            if row_idx == 1:
                style = new_cell.attrib.get("s")
                new_cell.clear()
                new_cell.tag = qn("c")
                new_cell.attrib["r"] = f"{col_map[old_col]}1"
                if style is not None:
                    new_cell.attrib["s"] = style
                new_cell.attrib["t"] = "s"
                idx = ensure_shared(expected_headers[len(row)])
                ET.SubElement(new_cell, qn("v")).text = str(idx)

            row.append(new_cell)

        row.attrib["spans"] = f"1:{len(keep_cols)}"

    dimension = sheet_root.find("a:dimension", NS)
    if dimension is not None:
        dimension.attrib["ref"] = f"A1:{index_to_col(len(keep_cols))}{max_row}"

    shared_root.attrib["uniqueCount"] = str(len(shared_strings))
    files["xl/sharedStrings.xml"] = ET.tostring(shared_root, encoding="utf-8", xml_declaration=True)
    files["xl/worksheets/sheet1.xml"] = ET.tostring(sheet_root, encoding="utf-8", xml_declaration=True)

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)

    return {"file": path.name, "columns": len(keep_cols), "rows": max_row}


def main() -> None:
    base = Path("/mnt/c/Users/wuke/高股息回测/高质量股息数据")
    spec = Path("/mnt/c/Users/wuke/Downloads/回测换仓节点字段清单_2017-2025_v2_含具体年份 (1).xlsx")
    expected_map = build_expected_map(spec)
    for filename, keep_cols in REORDER_COLUMNS.items():
        result = rebuild_one(base / filename, keep_cols, expected_map[Path(filename).stem])
        print(result)


if __name__ == "__main__":
    main()
