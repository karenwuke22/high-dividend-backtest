#!/usr/bin/env python3
import argparse
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"a": MAIN_NS}
ET.register_namespace("", MAIN_NS)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Replace one workbook column by security code using another workbook.")
    parser.add_argument("--target", required=True, help="Workbook to update.")
    parser.add_argument("--source", required=True, help="Workbook providing replacement values.")
    parser.add_argument("--code-col", default="A", help="Code column, default A.")
    parser.add_argument("--source-value-col", default="C", help="Value column in source workbook, default C.")
    parser.add_argument("--target-value-col", default="C", help="Value column in target workbook, default C.")
    parser.add_argument("--backup", action="store_true", help="Create .bak backup before writing.")
    return parser.parse_args()


def col_ref_to_index(col_ref: str) -> int:
    result = 0
    for ch in col_ref:
        result = result * 26 + ord(ch.upper()) - 64
    return result - 1


def index_to_col_ref(index: int) -> str:
    index += 1
    chars = []
    while index > 0:
        index, rem = divmod(index - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    return [
        "".join(t.text or "" for t in si.findall(".//a:t", NS))
        for si in root.findall("a:si", NS)
    ]


def read_cell_text(cell: ET.Element, shared: list[str]) -> str:
    cell_type = cell.attrib.get("t")
    if cell_type == "s":
        value = cell.find("a:v", NS)
        if value is None or value.text is None:
            return ""
        return shared[int(value.text)]
    if cell_type == "inlineStr":
        return "".join(t.text or "" for t in cell.findall(".//a:t", NS))
    value = cell.find("a:v", NS)
    return "" if value is None or value.text is None else value.text


def read_code_value_map(path: Path, code_col: str, value_col: str) -> dict[str, str]:
    code_idx = col_ref_to_index(code_col)
    value_idx = col_ref_to_index(value_col)
    with zipfile.ZipFile(path) as zf:
        shared = read_shared_strings(zf)
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        result: dict[str, str] = {}
        for row in sheet.findall(".//a:sheetData/a:row", NS)[1:]:
            cells = {
                col_ref_to_index("".join(ch for ch in cell.attrib["r"] if ch.isalpha())): cell
                for cell in row.findall("a:c", NS)
            }
            code_cell = cells.get(code_idx)
            value_cell = cells.get(value_idx)
            if code_cell is None:
                continue
            code = read_cell_text(code_cell, shared).strip()
            if not code:
                continue
            value = read_cell_text(value_cell, shared).strip() if value_cell is not None else ""
            result[code] = value
        return result


def find_cell(row: ET.Element, col_idx: int) -> ET.Element | None:
    for cell in row.findall("a:c", NS):
        cell_col = col_ref_to_index("".join(ch for ch in cell.attrib["r"] if ch.isalpha()))
        if cell_col == col_idx:
            return cell
    return None


def insert_cell(row: ET.Element, col_idx: int, row_num: str) -> ET.Element:
    new_cell = ET.Element(f"{{{MAIN_NS}}}c", {"r": f"{index_to_col_ref(col_idx)}{row_num}"})
    inserted = False
    for idx, cell in enumerate(row.findall("a:c", NS)):
        cell_col = col_ref_to_index("".join(ch for ch in cell.attrib["r"] if ch.isalpha()))
        if cell_col > col_idx:
            row.insert(idx, new_cell)
            inserted = True
            break
    if not inserted:
        row.append(new_cell)
    return new_cell


def set_numeric_cell(cell: ET.Element, value: str) -> None:
    cell.attrib.pop("t", None)
    for child in list(cell):
        cell.remove(child)
    value_el = ET.SubElement(cell, f"{{{MAIN_NS}}}v")
    value_el.text = value


def apply_replacement(target: Path, source_map: dict[str, str], code_col: str, value_col: str) -> tuple[int, int]:
    code_idx = col_ref_to_index(code_col)
    value_idx = col_ref_to_index(value_col)
    with zipfile.ZipFile(target, "r") as zf:
        files = {name: zf.read(name) for name in zf.namelist()}

    sheet = ET.fromstring(files["xl/worksheets/sheet1.xml"])
    shared_root = ET.fromstring(files["xl/sharedStrings.xml"]) if "xl/sharedStrings.xml" in files else None
    shared = read_shared_strings(zipfile.ZipFile(target))
    updated = 0
    touched_rows = 0

    for row in sheet.findall(".//a:sheetData/a:row", NS)[1:]:
        row_num = row.attrib["r"]
        code_cell = find_cell(row, code_idx)
        if code_cell is None:
            continue
        code = read_cell_text(code_cell, shared).strip()
        if not code or code not in source_map:
            continue
        new_value = source_map[code].strip()
        if not new_value:
            continue
        value_cell = find_cell(row, value_idx)
        if value_cell is None:
            value_cell = insert_cell(row, value_idx, row_num)
        old_value = read_cell_text(value_cell, shared).strip()
        if old_value == new_value:
            continue
        set_numeric_cell(value_cell, new_value)
        updated += 1
        touched_rows += 1

    files["xl/worksheets/sheet1.xml"] = ET.tostring(sheet, encoding="utf-8", xml_declaration=True)
    if shared_root is not None:
        files["xl/sharedStrings.xml"] = ET.tostring(shared_root, encoding="utf-8", xml_declaration=True)

    tmp_path = target.with_suffix(target.suffix + ".tmp")
    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    tmp_path.replace(target)
    return updated, touched_rows


def main() -> int:
    args = parse_args()
    target = Path(args.target)
    source = Path(args.source)
    if args.backup:
        backup_path = target.with_suffix(target.suffix + ".bak")
        shutil.copy2(target, backup_path)
    source_map = read_code_value_map(source, args.code_col, args.source_value_col)
    updated, touched_rows = apply_replacement(target, source_map, args.code_col, args.target_value_col)
    print(
        {
            "updated_cells": updated,
            "touched_rows": touched_rows,
            "target": str(target),
            "source": str(source),
            "source_value_col": args.source_value_col,
            "target_value_col": args.target_value_col,
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
