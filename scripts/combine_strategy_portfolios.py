#!/usr/bin/env python3
import argparse
import csv
import json
import math
import statistics
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"a": MAIN_NS, "r": REL_NS, "pr": PKG_REL_NS}

DEFAULT_OUTPUT_DIR = "results/strategy_combo_equal_weight"
DEFAULT_DIVIDEND_NAV = "results/quality_dividend_merged/portfolio_nav.csv"
DEFAULT_STRATEGY_FILES = [
    "高质量股息数据/策略1.xlsx",
    "高质量股息数据/策略2.xlsx",
    "高质量股息数据/策略3.xlsx",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Combine multiple strategy equity curves into one portfolio.")
    parser.add_argument("--dividend-nav", default=DEFAULT_DIVIDEND_NAV)
    parser.add_argument("--strategy-files", nargs="*", default=DEFAULT_STRATEGY_FILES)
    parser.add_argument("--weights", default="1,1,1,1", help="Comma separated weights, one per strategy including dividend.")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--alignment", choices=["intersection", "union_cash"], default="intersection")
    return parser.parse_args()


def read_cell_value(cell: ET.Element, shared: list[str]) -> str:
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


def get_sheet_target(zf: zipfile.ZipFile, sheet_name: str) -> str:
    wb = ET.fromstring(zf.read("xl/workbook.xml"))
    rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    rel_map = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels.findall("pr:Relationship", NS)}
    for sheet in wb.findall(".//a:sheets/a:sheet", NS):
        if sheet.attrib.get("name") != sheet_name:
            continue
        rid = sheet.attrib.get(f"{{{REL_NS}}}id")
        target = rel_map[rid]
        return "xl/" + target.lstrip("/") if not target.startswith("xl/") else target
    raise KeyError(f"Sheet {sheet_name} not found")


def read_xlsx_sheet_rows(path: Path, sheet_name: str) -> list[list[str]]:
    with zipfile.ZipFile(path) as zf:
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared = [
                "".join(t.text or "" for t in si.findall(".//a:t", NS))
                for si in root.findall("a:si", NS)
            ]
        sheet = ET.fromstring(zf.read(get_sheet_target(zf, sheet_name)))
        rows = []
        max_col = 0
        for row in sheet.findall(".//a:sheetData/a:row", NS):
            values: dict[int, str] = {}
            for cell in row.findall("a:c", NS):
                ref = cell.attrib["r"]
                col_ref = "".join(ch for ch in ref if ch.isalpha())
                col_idx = col_ref_to_index(col_ref)
                values[col_idx] = read_cell_value(cell, shared)
                max_col = max(max_col, col_idx)
            dense = ["" for _ in range(max_col + 1)]
            for col_idx, value in values.items():
                dense[col_idx] = value
            rows.append(dense)
        return rows


def col_ref_to_index(col_ref: str) -> int:
    result = 0
    for ch in col_ref:
        result = result * 26 + ord(ch.upper()) - 64
    return result - 1


def parse_float(value: str) -> float | None:
    text = (value or "").strip()
    if not text or text in {"--", "nan", "None", "null"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def normalize_date(value: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def read_dividend_nav(path: Path) -> dict[str, float]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    result = {}
    for row in rows:
        trade_date = normalize_date(row["trade_date"])
        daily_return = parse_float(row["daily_return"])
        if trade_date and daily_return is not None:
            result[trade_date] = daily_return
    return result


def read_strategy_curve(path: Path) -> dict[str, float]:
    rows = read_xlsx_sheet_rows(path, "收益曲线")
    headers = rows[0]
    header_map = {header: idx for idx, header in enumerate(headers)}
    date_idx = header_map["日期"]
    daily_return_idx = header_map["策略每日收益率"]
    result = {}
    for row in rows[1:]:
        trade_date = normalize_date(row[date_idx]) if date_idx < len(row) else None
        daily_return = parse_float(row[daily_return_idx]) if daily_return_idx < len(row) else None
        if trade_date and daily_return is not None:
            result[trade_date] = daily_return
    return result


def normalize_weights(weights_text: str, expected: int) -> list[float]:
    weights = [float(part.strip()) for part in weights_text.split(",") if part.strip()]
    if len(weights) != expected:
        raise ValueError(f"Expected {expected} weights, got {len(weights)}")
    total = sum(weights)
    if total == 0:
        raise ValueError("Weights sum to zero")
    return [weight / total for weight in weights]


def align_dates(returns_map: dict[str, dict[str, float]], mode: str) -> list[str]:
    date_sets = [set(series) for series in returns_map.values()]
    if mode == "intersection":
        dates = sorted(set.intersection(*date_sets))
    else:
        dates = sorted(set.union(*date_sets))
    return dates


def build_combo_nav(
    returns_map: dict[str, dict[str, float]],
    weights: dict[str, float],
    dates: list[str],
    mode: str,
) -> tuple[list[dict], dict[str, list[dict]]]:
    nav = 1.0
    component_navs = {name: 1.0 for name in returns_map}
    combo_rows = []
    component_rows = {name: [] for name in returns_map}
    for trade_date in dates:
        combo_return = 0.0
        for name, series in returns_map.items():
            daily_return = series.get(trade_date)
            if daily_return is None:
                if mode == "union_cash":
                    daily_return = 0.0
                else:
                    raise KeyError(f"Missing {name} on {trade_date} under intersection mode")
            component_navs[name] *= 1 + daily_return
            component_rows[name].append(
                {
                    "trade_date": trade_date,
                    "nav": component_navs[name],
                    "daily_return": daily_return,
                }
            )
            combo_return += weights[name] * daily_return
        nav *= 1 + combo_return
        combo_rows.append({"trade_date": trade_date, "nav": nav, "daily_return": combo_return})
    return combo_rows, component_rows


def compute_metrics(nav_rows: list[dict]) -> dict[str, float | None]:
    if not nav_rows:
        return {
            "annualized_return": None,
            "annualized_volatility": None,
            "sharpe": None,
            "max_drawdown": None,
            "total_return": None,
        }
    navs = [row["nav"] for row in nav_rows]
    daily_returns = [row["daily_return"] for row in nav_rows]
    total_return = navs[-1] - 1
    annualized_return = None
    if len(navs) >= 2 and navs[-1] > 0:
        annualized_return = navs[-1] ** (252 / len(navs)) - 1
    annualized_volatility = None
    sharpe = None
    if len(daily_returns) >= 2:
        daily_std = statistics.pstdev(daily_returns)
        annualized_volatility = daily_std * math.sqrt(252)
        if daily_std > 0:
            sharpe = statistics.fmean(daily_returns) / daily_std * math.sqrt(252)
    running_max = navs[0]
    max_drawdown = 0.0
    for nav in navs:
        running_max = max(running_max, nav)
        drawdown = nav / running_max - 1
        max_drawdown = min(max_drawdown, drawdown)
    return {
        "annualized_return": annualized_return,
        "annualized_volatility": annualized_volatility,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "total_return": total_return,
    }


def correlation_matrix(returns_map: dict[str, dict[str, float]], dates: list[str], mode: str) -> list[dict]:
    names = list(returns_map)
    series = {}
    for name, data in returns_map.items():
        values = []
        for trade_date in dates:
            value = data.get(trade_date)
            if value is None:
                value = 0.0 if mode == "union_cash" else None
            values.append(value)
        series[name] = values
    rows = []
    for left in names:
        row = {"strategy": left}
        for right in names:
            row[right] = corr(series[left], series[right])
        rows.append(row)
    return rows


def corr(xs: list[float | None], ys: list[float | None]) -> float | None:
    clean = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(clean) < 2:
        return None
    x_vals = [x for x, _ in clean]
    y_vals = [y for _, y in clean]
    x_mean = statistics.fmean(x_vals)
    y_mean = statistics.fmean(y_vals)
    x_std = statistics.pstdev(x_vals)
    y_std = statistics.pstdev(y_vals)
    if x_std == 0 or y_std == 0:
        return None
    cov = statistics.fmean((x - x_mean) * (y - y_mean) for x, y in clean)
    return cov / (x_std * y_std)


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def main() -> int:
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    strategy_sources = [("quality_dividend", Path(args.dividend_nav))]
    strategy_sources.extend((path.stem, path) for path in map(Path, args.strategy_files))
    weights = normalize_weights(args.weights, len(strategy_sources))
    weight_map = {name: weight for (name, _), weight in zip(strategy_sources, weights)}

    returns_map = {}
    returns_map["quality_dividend"] = read_dividend_nav(Path(args.dividend_nav))
    for name, path in strategy_sources[1:]:
        returns_map[name] = read_strategy_curve(path)

    dates = align_dates(returns_map, args.alignment)
    combo_rows, component_nav_rows = build_combo_nav(returns_map, weight_map, dates, args.alignment)
    combo_metrics = compute_metrics(combo_rows)

    component_summary_rows = []
    for name in returns_map:
        metrics = compute_metrics(component_nav_rows[name])
        component_summary_rows.append(
            {
                "strategy": name,
                "weight": weight_map[name],
                **metrics,
                "start_date": dates[0] if dates else None,
                "end_date": dates[-1] if dates else None,
                "nav_points": len(component_nav_rows[name]),
            }
        )

    write_csv(output_dir / "combo_nav.csv", combo_rows, ["trade_date", "nav", "daily_return"])
    write_csv(
        output_dir / "component_summary.csv",
        component_summary_rows,
        [
            "strategy",
            "weight",
            "annualized_return",
            "annualized_volatility",
            "sharpe",
            "max_drawdown",
            "total_return",
            "start_date",
            "end_date",
            "nav_points",
        ],
    )
    write_csv(
        output_dir / "correlation_matrix.csv",
        correlation_matrix(returns_map, dates, args.alignment),
        ["strategy", *returns_map.keys()],
    )

    for name, rows in component_nav_rows.items():
        write_csv(output_dir / f"{name}_nav.csv", rows, ["trade_date", "nav", "daily_return"])

    summary = {
        "combo_metrics": combo_metrics,
        "weights": weight_map,
        "alignment": args.alignment,
        "start_date": dates[0] if dates else None,
        "end_date": dates[-1] if dates else None,
        "nav_points": len(dates),
        "components": [name for name, _ in strategy_sources],
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
