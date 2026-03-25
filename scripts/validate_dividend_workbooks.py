#!/usr/bin/env python3
import json
import re
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"a": MAIN_NS}


def normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "")
    s = s.replace("\r", "").replace("\n", "")
    s = s.replace("－", "-").replace("—", "-").replace("–", "-")
    s = s.replace("年年报", "年报").replace("年中报", "中报")
    s = s.replace("年一季", "一季").replace("年三季", "三季")
    s = re.sub(r"\[单位\]\s*%?", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", "", s).lower()
    s = re.sub(r"[\(\)\[\]\{\},，:：%\-]", "", s)
    return s


def read_sheet_rows(path: Path, sheet_name: str) -> list[list[str]]:
    with zipfile.ZipFile(path) as zf:
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}

        target = None
        for sheet in workbook.findall("a:sheets/a:sheet", NS):
            if sheet.attrib["name"] == sheet_name:
                rel_id = sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
                target = rel_map[rel_id]
                break
        if target is None:
            raise ValueError(f"sheet not found: {sheet_name}")
        target = target.lstrip("/")
        if not target.startswith("xl/"):
            target = f"xl/{target}"

        sheet = ET.fromstring(zf.read(target))
        rows = []
        for row in sheet.findall(".//a:sheetData/a:row", NS):
            values = []
            for cell in row.findall("a:c", NS):
                cell_type = cell.attrib.get("t")
                if cell_type == "inlineStr":
                    value = "".join(t.text or "" for t in cell.findall(".//a:t", NS))
                elif cell_type == "s":
                    raise ValueError("sharedStrings sheet not expected in spec workbook")
                else:
                    v = cell.find("a:v", NS)
                    value = "" if v is None or v.text is None else v.text
                values.append(value)
            rows.append(values)
        return rows


def read_workbook(path: Path) -> tuple[list[str], int, list[str]]:
    with zipfile.ZipFile(path) as zf:
        shared = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        strings = [
            "".join(t.text or "" for t in si.findall(".//a:t", NS))
            for si in shared.findall("a:si", NS)
        ]
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        rows = sheet.findall(".//a:sheetData/a:row", NS)
        max_row = max(int(row.attrib["r"]) for row in rows) if rows else 0
        headers = []
        codes = []
        for idx, row in enumerate(rows, start=1):
            row_values = []
            for cell in row.findall("a:c", NS):
                cell_type = cell.attrib.get("t")
                if cell_type == "s":
                    v = cell.find("a:v", NS)
                    value = "" if v is None or v.text is None else strings[int(v.text)]
                elif cell_type == "inlineStr":
                    value = "".join(t.text or "" for t in cell.findall(".//a:t", NS))
                else:
                    v = cell.find("a:v", NS)
                    value = "" if v is None or v.text is None else v.text
                row_values.append(value)
            if idx == 1:
                headers = row_values
            elif row_values:
                codes.append(row_values[0].strip())
        return headers, max_row, codes


def replace_period(template: str, concrete: str) -> str:
    replacements = [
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
    for old, new in replacements:
        result = result.replace(old, new)
    return result


def build_expected_map(spec_rows: list[list[str]]) -> dict[str, list[str]]:
    expected = {}
    for row in spec_rows[1:]:
        if not row or not row[0].isdigit():
            continue
        date = row[0]
        headers = [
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
        expected[date] = headers
    return expected


def validate_workbook(path: Path, expected_headers: list[str], baseline_codes: list[str] | None) -> dict:
    headers, row_count, codes = read_workbook(path)
    actual_norm = [normalize(h) for h in headers]
    expected_norm = [normalize(h) for h in expected_headers]

    order_mismatches = []
    for idx, (a, e) in enumerate(zip(actual_norm, expected_norm), start=1):
        if a != e:
            order_mismatches.append(
                {
                    "position": idx,
                    "expected": expected_headers[idx - 1],
                    "actual": headers[idx - 1] if idx - 1 < len(headers) else "",
                }
            )

    counts = {}
    duplicate_headers = []
    for header in actual_norm:
        counts[header] = counts.get(header, 0) + 1
    for key, count in counts.items():
        if count > 1:
            duplicate_headers.append({"normalized_header": key, "count": count})

    code_issue = None
    if baseline_codes is not None:
        if codes != baseline_codes:
            code_issue = {
                "baseline_only": [c for c in baseline_codes if c not in codes][:10],
                "current_only": [c for c in codes if c not in baseline_codes][:10],
            }

    return {
        "file": path.name,
        "row_count": row_count,
        "column_count": len(headers),
        "duplicate_headers": duplicate_headers,
        "order_mismatches": order_mismatches,
        "code_issue": code_issue,
        "status": (
            "OK"
            if row_count == 5492
            and len(headers) == 22
            and not duplicate_headers
            and not order_mismatches
            and code_issue is None
            else "RISK"
        ),
    }


def main() -> None:
    base_dir = Path("/mnt/c/Users/wuke/高股息回测/高质量股息数据")
    spec_path = Path("/mnt/c/Users/wuke/Downloads/回测换仓节点字段清单_2017-2025_v2_含具体年份 (1).xlsx")
    spec_rows = read_sheet_rows(spec_path, "换仓节点字段清单")
    expected_map = build_expected_map(spec_rows)

    files = sorted(p for p in base_dir.glob("*.xlsx") if "补" not in p.name)
    baseline_codes = None
    report = []
    for path in files:
        expected_headers = expected_map[path.stem]
        result = validate_workbook(path, expected_headers, baseline_codes)
        if baseline_codes is None:
            _, _, baseline_codes = read_workbook(path)
            result["code_issue"] = None
            result["status"] = (
                "OK"
                if result["row_count"] == 5492
                and result["column_count"] == 22
                and not result["duplicate_headers"]
                and not result["order_mismatches"]
                else "RISK"
            )
        report.append(result)

    summary = {
        "ok_count": sum(1 for item in report if item["status"] == "OK"),
        "risk_count": sum(1 for item in report if item["status"] == "RISK"),
        "files": report,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
