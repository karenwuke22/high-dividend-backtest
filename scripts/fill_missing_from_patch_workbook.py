#!/usr/bin/env python3
import argparse
import copy
import json
import re
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
NS = {"a": MAIN_NS}
ET.register_namespace("", MAIN_NS)


def qn(tag: str) -> str:
    return f"{{{MAIN_NS}}}{tag}"


def col_to_index(ref: str) -> int:
    idx = 0
    for ch in ref:
        if not ch.isalpha():
            break
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx


def index_to_col(idx: int) -> str:
    parts = []
    while idx:
        idx, rem = divmod(idx - 1, 26)
        parts.append(chr(ord("A") + rem))
    return "".join(reversed(parts))


def cell_ref(col_idx: int, row_idx: int) -> str:
    return f"{index_to_col(col_idx)}{row_idx}"


def normalize_header(text: str) -> str:
    if text is None:
        return ""
    s = unicodedata.normalize("NFKC", text)
    s = s.replace("\r", "").replace("\n", "")
    s = s.replace("－", "-").replace("—", "-").replace("–", "-")
    s = s.replace("年年报", "年报").replace("年中报", "中报")
    s = s.replace("年一季", "一季").replace("年三季", "三季")
    s = re.sub(r"\[单位\]\s*%?", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", "", s)
    s = s.lower()
    s = re.sub(r"[\(\)\[\]\{\},，:：%\-]", "", s)
    return s


def read_shared_strings(root: ET.Element) -> list[str]:
    values = []
    for si in root.findall("a:si", NS):
        texts = [t.text or "" for t in si.findall(".//a:t", NS)]
        values.append("".join(texts))
    return values


def get_cell_text(cell: ET.Element, shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get("t")
    if cell_type == "s":
        value = cell.find("a:v", NS)
        if value is None or value.text is None:
            return ""
        return shared_strings[int(value.text)]
    if cell_type == "inlineStr":
        return "".join(t.text or "" for t in cell.findall(".//a:t", NS))
    value = cell.find("a:v", NS)
    return "" if value is None or value.text is None else value.text


def make_shared_string(text: str) -> ET.Element:
    si = ET.Element(qn("si"))
    t = ET.SubElement(si, qn("t"))
    if text != text.strip() or "  " in text or "\n" in text:
        t.attrib[f"{{{XML_NS}}}space"] = "preserve"
    t.text = text
    return si


class Workbook:
    def __init__(self, path: Path):
        self.path = path
        self.files: dict[str, bytes] = {}
        with zipfile.ZipFile(path, "r") as zf:
            for name in zf.namelist():
                self.files[name] = zf.read(name)
        self.shared_root = ET.fromstring(self.files["xl/sharedStrings.xml"])
        self.shared_strings = read_shared_strings(self.shared_root)
        self.shared_index = {}
        for idx, text in enumerate(self.shared_strings):
            self.shared_index.setdefault(text, idx)
        self.sheet_root = ET.fromstring(self.files["xl/worksheets/sheet1.xml"])
        self.sheet_data = self.sheet_root.find("a:sheetData", NS)
        self.dimension = self.sheet_root.find("a:dimension", NS)
        self.rows = self.sheet_data.findall("a:row", NS)
        self.row_map = {int(row.attrib["r"]): row for row in self.rows}

    def max_col(self) -> int:
        row1 = self.row_map[1]
        cells = row1.findall("a:c", NS)
        return col_to_index(cells[-1].attrib["r"])

    def max_row(self) -> int:
        return max(self.row_map)

    def header_map(self) -> dict[str, str]:
        result = {}
        for cell in self.row_map[1].findall("a:c", NS):
            result[cell.attrib["r"]] = get_cell_text(cell, self.shared_strings)
        return result

    def code_rows(self) -> dict[str, int]:
        result = {}
        for row_idx, row in self.row_map.items():
            if row_idx == 1:
                continue
            first = row.find("a:c", NS)
            if first is None:
                continue
            code = get_cell_text(first, self.shared_strings).strip()
            if code:
                result[code] = row_idx
        return result

    def ensure_shared_string(self, text: str) -> int:
        if text in self.shared_index:
            return self.shared_index[text]
        idx = len(self.shared_strings)
        self.shared_strings.append(text)
        self.shared_index[text] = idx
        self.shared_root.append(make_shared_string(text))
        return idx

    def update_shared_counts(self, added_string_cells: int) -> None:
        old_count = int(self.shared_root.attrib.get("count", str(len(self.shared_strings))))
        self.shared_root.attrib["count"] = str(old_count + added_string_cells)
        self.shared_root.attrib["uniqueCount"] = str(len(self.shared_strings))

    def update_sheet_bounds(self, new_max_col: int) -> None:
        max_row = self.max_row()
        self.dimension.attrib["ref"] = f"A1:{index_to_col(new_max_col)}{max_row}"
        for row in self.rows:
            row.attrib["spans"] = f"1:{new_max_col}"

    def save(self) -> None:
        self.files["xl/sharedStrings.xml"] = ET.tostring(
            self.shared_root, encoding="utf-8", xml_declaration=True
        )
        self.files["xl/worksheets/sheet1.xml"] = ET.tostring(
            self.sheet_root, encoding="utf-8", xml_declaration=True
        )
        with zipfile.ZipFile(self.path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in self.files.items():
                zf.writestr(name, data)


def extract_source_columns(source_wb: Workbook) -> tuple[dict[str, str], dict[str, dict[str, ET.Element]]]:
    header_by_norm: dict[str, str] = {}
    col_by_norm: dict[str, str] = {}
    for ref, text in source_wb.header_map().items():
        col = re.sub(r"\d+", "", ref)
        norm = normalize_header(text)
        header_by_norm[norm] = text
        col_by_norm[norm] = col

    code_to_row = source_wb.code_rows()
    columns: dict[str, dict[str, ET.Element]] = {}
    for norm, col in col_by_norm.items():
        data = {}
        for code, row_idx in code_to_row.items():
            row = source_wb.row_map[row_idx]
            cell = row.find(f"a:c[@r='{col}{row_idx}']", NS)
            if cell is not None:
                data[code] = copy.deepcopy(cell)
        columns[norm] = data
    return header_by_norm, columns


def build_cell_from_source(
    template: ET.Element | None,
    ref: str,
    target_wb: Workbook,
    target_style: str | None,
) -> tuple[ET.Element, int]:
    cell = ET.Element(qn("c"))
    cell.attrib["r"] = ref
    added_string_cells = 0

    if template is None:
        if target_style is not None:
            cell.attrib["s"] = target_style
        return cell, added_string_cells

    if "s" in template.attrib:
        cell.attrib["s"] = template.attrib["s"]
    elif target_style is not None:
        cell.attrib["s"] = target_style

    cell_type = template.attrib.get("t")
    formula = template.find("a:f", NS)
    value = template.find("a:v", NS)

    if cell_type == "s":
        text = get_cell_text(template, source_shared_strings)
        cell.attrib["t"] = "s"
        idx = target_wb.ensure_shared_string(text)
        ET.SubElement(cell, qn("v")).text = str(idx)
        added_string_cells += 1
        return cell, added_string_cells

    if cell_type == "inlineStr":
        text = get_cell_text(template, source_shared_strings)
        cell.attrib["t"] = "s"
        idx = target_wb.ensure_shared_string(text)
        ET.SubElement(cell, qn("v")).text = str(idx)
        added_string_cells += 1
        return cell, added_string_cells

    if formula is not None:
        if cell_type and cell_type != "s":
            cell.attrib["t"] = cell_type
        new_formula = ET.SubElement(cell, qn("f"))
        new_formula.text = formula.text
        if value is not None and value.text is not None:
            ET.SubElement(cell, qn("v")).text = value.text
        return cell, added_string_cells

    if value is not None and value.text is not None:
        if cell_type and cell_type != "s":
            cell.attrib["t"] = cell_type
        ET.SubElement(cell, qn("v")).text = value.text
    return cell, added_string_cells


def append_missing_columns(
    target_path: Path,
    missing_headers: list[str],
    source_columns: dict[str, dict[str, ET.Element]],
) -> dict:
    wb = Workbook(target_path)
    existing_norms = {normalize_header(text) for text in wb.header_map().values()}
    codes = wb.code_rows()
    next_col = wb.max_col() + 1
    header_style = wb.row_map[1].findall("a:c", NS)[-1].attrib.get("s")
    data_style = None
    sample_row = wb.row_map.get(2)
    if sample_row is not None:
        last_cell = sample_row.findall("a:c", NS)[-1]
        data_style = last_cell.attrib.get("s")

    results = []
    added_string_cells = 0

    for header in missing_headers:
        norm = normalize_header(header)
        if norm in existing_norms:
            results.append(
                {"header": header, "status": "already_present", "reason": "target already has column"}
            )
            continue
        source_by_code = source_columns.get(norm)
        if not source_by_code:
            results.append(
                {"header": header, "status": "unresolved", "reason": "source column not found"}
            )
            continue

        col_idx = next_col
        next_col += 1

        header_cell = ET.Element(qn("c"), {"r": cell_ref(col_idx, 1), "t": "s"})
        if header_style is not None:
            header_cell.attrib["s"] = header_style
        header_idx = wb.ensure_shared_string(header)
        ET.SubElement(header_cell, qn("v")).text = str(header_idx)
        wb.row_map[1].append(header_cell)
        added_string_cells += 1

        missing_codes = 0
        populated_codes = 0
        string_cells_added_for_column = 0

        for code, row_idx in codes.items():
            template = source_by_code.get(code)
            if template is None:
                missing_codes += 1
            else:
                populated_codes += 1
            new_cell, added = build_cell_from_source(
                template, cell_ref(col_idx, row_idx), wb, data_style
            )
            string_cells_added_for_column += added
            wb.row_map[row_idx].append(new_cell)

        added_string_cells += string_cells_added_for_column
        existing_norms.add(norm)
        results.append(
            {
                "header": header,
                "status": "filled",
                "target_column": index_to_col(col_idx),
                "populated_codes": populated_codes,
                "missing_codes": missing_codes,
            }
        )

    wb.update_shared_counts(added_string_cells)
    wb.update_sheet_bounds(next_col - 1)
    wb.save()
    return {"file": target_path.name, "results": results}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mapping", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--target-dir", required=True)
    args = parser.parse_args()

    mapping = json.loads(Path(args.mapping).read_text(encoding="utf-8"))
    source_path = Path(args.source)
    target_dir = Path(args.target_dir)

    global source_shared_strings
    source_wb = Workbook(source_path)
    source_shared_strings = source_wb.shared_strings
    _, source_columns = extract_source_columns(source_wb)

    report = []
    for filename, headers in mapping.items():
        target_path = target_dir / filename
        report.append(append_missing_columns(target_path, headers, source_columns))

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
