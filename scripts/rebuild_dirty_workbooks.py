#!/usr/bin/env python3
import copy
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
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


KEEP_COLUMNS = {
    "20170430.xlsx": [
        "A", "B", "W", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O",
        "P", "Q", "V", "R", "T", "X", "S",
    ],
    "20170831.xlsx": [
        "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O",
        "V", "Q", "W", "R", "S", "T", "U",
    ],
    "20200831.xlsx": [
        "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O",
        "P", "Q", "V", "W", "S", "T", "U",
    ],
    "20210831.xlsx": [
        "A", "B", "C", "D", "E", "F", "G", "H", "W", "J", "K", "L", "M", "N", "O",
        "P", "Q", "R", "S", "T", "U", "V",
    ],
    "20230430.xlsx": [
        "A", "B", "C", "D", "F", "G", "H", "I", "J", "V", "K", "L", "M", "N", "O",
        "P", "W", "Q", "R", "S", "T", "U",
    ],
    "20250430.xlsx": [
        "A", "B", "C", "D", "F", "G", "H", "I", "W", "K", "L", "M", "X", "O", "P",
        "Q", "Y", "R", "S", "T", "U", "V",
    ],
}


def rebuild_sheet(path: Path, keep_cols: list[str]) -> dict:
    with zipfile.ZipFile(path, "r") as zf:
        files = {name: zf.read(name) for name in zf.namelist()}

    root = ET.fromstring(files["xl/worksheets/sheet1.xml"])
    sheet_data = root.find("a:sheetData", NS)
    rows = sheet_data.findall("a:row", NS)

    old_to_new = {old: index_to_col(i + 1) for i, old in enumerate(keep_cols)}
    max_col = index_to_col(len(keep_cols))
    max_row = max(int(row.attrib["r"]) for row in rows)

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
                new_cell = ET.Element(qn("c"), {"r": f"{old_to_new[old_col]}{row_idx}"})
            else:
                new_cell = copy.deepcopy(source)
                new_cell.attrib["r"] = f"{old_to_new[old_col]}{row_idx}"
            row.append(new_cell)

        row.attrib["spans"] = f"1:{len(keep_cols)}"

    dimension = root.find("a:dimension", NS)
    if dimension is not None:
        dimension.attrib["ref"] = f"A1:{max_col}{max_row}"

    files["xl/worksheets/sheet1.xml"] = ET.tostring(root, encoding="utf-8", xml_declaration=True)

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)

    return {"file": path.name, "columns": len(keep_cols), "rows": max_row}


def main() -> None:
    base = Path("/mnt/c/Users/wuke/高股息回测/高质量股息数据")
    results = []
    for filename, keep_cols in KEEP_COLUMNS.items():
        results.append(rebuild_sheet(base / filename, keep_cols))
    for item in results:
        print(item)


if __name__ == "__main__":
    main()
