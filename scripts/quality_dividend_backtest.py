#!/usr/bin/env python3
import argparse
import bisect
import csv
import json
import math
import re
import sqlite3
import statistics
import unicodedata
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"a": MAIN_NS}

PRIMARY_DATA_DIR = "高质量股息数据_补列修复"
FALLBACK_DATA_DIR = "高质量股息数据"
PRICE_DB = "market_data/market_data_merged.sqlite3"
OUTPUT_DIR = "results/quality_dividend"

HARD_FILTER_STEP_NAMES = [
    "step1_payout_ratio_gt_30",
    "step2_dividend_yield_top_30pct_for_3_periods",
    "step3_roe_top_40pct_and_change_gt_neg_5pct",
    "step4_roe_volatility_bottom_50pct",
    "step5_price_volatility_bottom_30pct",
    "step6_revenue_growth_gt_0",
    "step7_eps_growth_between_0_and_400",
    "step8_np2y_growth_change_gt_neg_10pct",
    "step9_eps_growth_change_gt_neg_10pct",
    "step10_pe_between_0_and_50_if_present",
]

SCORE_COMPONENT_WEIGHTS = {
    "dividend_yield_latest": 0.15,
    "dividend_yield_avg3": 0.20,
    "roe_latest": 0.20,
    "roe_volatility": 0.10,
    "price_volatility": 0.10,
    "revenue_growth": 0.05,
    "eps_growth_latest": 0.05,
    "np_growth_change": 0.05,
    "eps_growth_change": 0.05,
    "pe_ttm": 0.05,
}

PERIOD_ORDER = {
    "一季": 1,
    "中报": 2,
    "三季": 3,
    "年报": 4,
}


@dataclass
class ColumnMeta:
    index: int
    header: str
    norm: str
    kind: str
    date_key: int | None = None
    period_label: str | None = None
    period_key: tuple[int, int] | None = None
    years: int | None = None


@dataclass
class WorkbookChoice:
    path: Path
    score: int
    details: dict[str, int]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run quality dividend stock selection and backtest.")
    parser.add_argument("--primary-data-dir", default=PRIMARY_DATA_DIR)
    parser.add_argument("--fallback-data-dir", default=FALLBACK_DATA_DIR)
    parser.add_argument("--price-db", default=PRICE_DB)
    parser.add_argument("--output-dir", default=OUTPUT_DIR)
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument(
        "--selection-mode",
        choices=["hard_filter", "score_top_n"],
        default="hard_filter",
        help="Stock selection method after payout-ratio gating",
    )
    parser.add_argument("--top-n", type=int, default=20, help="Portfolio size for score_top_n mode")
    parser.add_argument(
        "--execution-lag-days",
        type=int,
        default=1,
        help="Trading-day lag after signal date; 0 means same/next available trade date, 1 means next trade date",
    )
    parser.add_argument("--buy-cost-bps", type=float, default=0.0, help="Entry trading cost in basis points")
    parser.add_argument("--sell-cost-bps", type=float, default=0.0, help="Exit trading cost in basis points")
    parser.add_argument("--entry-slippage-bps", type=float, default=0.0, help="Entry slippage in basis points")
    parser.add_argument("--exit-slippage-bps", type=float, default=0.0, help="Exit slippage in basis points")
    return parser.parse_args()


def dense_rows_from_xlsx(path: Path) -> list[list[str]]:
    with zipfile.ZipFile(path) as zf:
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared = [
                "".join(t.text or "" for t in si.findall(".//a:t", NS))
                for si in root.findall("a:si", NS)
            ]
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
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


def normalize_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", text or "")
    value = value.replace("\r", "").replace("\n", " ")
    value = value.replace("（", "(").replace("）", ")")
    value = value.replace("－", "-").replace("—", "-").replace("–", "-")
    value = re.sub(r"\s+", "", value).lower()
    return value


def parse_float(value: str) -> float | None:
    text = (value or "").strip()
    if not text or text in {"--", "nan", "None", "null"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def extract_report_period(header: str, rebalance_date: str) -> str | None:
    match = re.search(r"\[报告期\]\s*([^\[\n]+)", header)
    if not match:
        return None
    period = match.group(1).strip()
    return resolve_relative_period(period, rebalance_date)


def resolve_relative_period(period: str, rebalance_date: str) -> str:
    period = unicodedata.normalize("NFKC", period or "").replace(" ", "")
    period = period.replace("年年报", "年报")
    period = re.sub(r"(\d{4})年(三季|中报|一季)", r"\1\2", period)
    year = int(rebalance_date[:4])
    replacements = {
        "今年年报": f"{year}年报",
        "今年三季": f"{year}三季",
        "今年中报": f"{year}中报",
        "今年一季": f"{year}一季",
        "去年年报": f"{year - 1}年报",
        "去年三季": f"{year - 1}三季",
        "去年中报": f"{year - 1}中报",
        "去年一季": f"{year - 1}一季",
    }
    return replacements.get(period, period)


def parse_period_key(period: str | None) -> tuple[int, int] | None:
    if not period:
        return None
    match = re.match(r"(\d{4})(年报|三季|中报|一季)", period)
    if not match:
        return None
    return int(match.group(1)), PERIOD_ORDER[match.group(2)]


def extract_header_date(header: str) -> int | None:
    match = re.search(r"(20\d{6})", header)
    if not match:
        return None
    return int(match.group(1))


def extract_years(header: str) -> int | None:
    match = re.search(r"\[年数\]\s*(\d+)", header)
    if not match:
        return None
    return int(match.group(1))


def build_column_meta(headers: list[str], rebalance_date: str) -> list[ColumnMeta]:
    metas = []
    seen_headers = set()
    for index, header in enumerate(headers):
        if header in seen_headers:
            continue
        seen_headers.add(header)
        norm = normalize_text(header)
        kind = detect_kind(header, norm)
        metas.append(
            ColumnMeta(
                index=index,
                header=header,
                norm=norm,
                kind=kind,
                date_key=extract_header_date(header),
                period_label=extract_report_period(header, rebalance_date),
                period_key=parse_period_key(extract_report_period(header, rebalance_date)),
                years=extract_years(header),
            )
        )
    return metas


def detect_kind(header: str, norm: str) -> str:
    if "证券代码" in header:
        return "code"
    if "证券名称" in header:
        return "name"
    if "分红比例" in header or "现金分红比例" in header:
        return "payout"
    if "股息率" in header:
        return "dividend_yield"
    if "净资产收益率" in header and "ttm" in norm:
        return "roe"
    if "年化波动率" in header:
        return "price_volatility"
    if "营业收入" in header and "同比增长率" in header:
        return "revenue_growth"
    if "扣除非经常性损益后的基本每股收益" in header and "同比增长率" in header:
        return "eps_growth"
    if "归属母公司股东的净利润" in header and "扣除非经常" in header:
        return "np_growth"
    if "市盈率" in header and "TTM" in header:
        return "pe"
    return "other"


def column_summary(metas: list[ColumnMeta]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for meta in metas:
        summary[meta.kind] = summary.get(meta.kind, 0) + 1
    return summary


def score_workbook_choice(path: Path) -> WorkbookChoice:
    rows = dense_rows_from_xlsx(path)
    headers = rows[0]
    metas = build_column_meta(headers, path.stem)
    summary = column_summary(metas)
    score = 0
    score += 5 if summary.get("payout", 0) >= 1 else 0
    score += 5 if summary.get("dividend_yield", 0) >= 3 else 0
    score += 5 if summary.get("roe", 0) >= 2 else 0
    score += 3 if summary.get("price_volatility", 0) >= 1 else 0
    score += 4 if summary.get("eps_growth", 0) >= 2 else 0
    score += 4 if summary.get("revenue_growth", 0) >= 1 else 0
    score += 4 if summary.get("np_growth", 0) >= 2 else 0
    score += 1 if summary.get("pe", 0) >= 1 else 0
    return WorkbookChoice(path=path, score=score, details=summary)


def choose_workbook(stem: str, primary_dir: Path, fallback_dir: Path | None) -> WorkbookChoice:
    choices = []
    pattern = f"{stem}*.xlsx"
    for directory in [primary_dir, fallback_dir]:
        if directory is None or not directory.exists():
            continue
        for path in sorted(directory.glob(pattern)):
            if re.match(rf"^{stem}(_补)?\.xlsx$", path.name) or path.stem == stem:
                choices.append(score_workbook_choice(path))
    if not choices:
        raise FileNotFoundError(f"No workbook found for {stem}")
    choices.sort(
        key=lambda item: (
            item.score,
            item.path.stem == stem,
            str(item.path.parent).endswith(primary_dir.name),
        ),
        reverse=True,
    )
    return choices[0]


def quantile(values: list[float], q: float) -> float | None:
    clean = sorted(value for value in values if value is not None)
    if not clean:
        return None
    if len(clean) == 1:
        return clean[0]
    pos = (len(clean) - 1) * q
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return clean[lower]
    weight = pos - lower
    return clean[lower] * (1 - weight) + clean[upper] * weight


def stddev(values: list[float]) -> float | None:
    clean = [value for value in values if value is not None]
    if len(clean) < 2:
        return None
    return statistics.pstdev(clean)


def ratio_change_abs(latest: float | None, previous: float | None) -> float | None:
    if latest is None or previous is None or previous == 0:
        return None
    return (latest - previous) / abs(previous)


def ratio_change_signed(latest: float | None, previous: float | None) -> float | None:
    if latest is None or previous is None or previous == 0:
        return None
    return latest / previous - 1


def ratio_change(latest: float | None, previous: float | None) -> float | None:
    return ratio_change_signed(latest, previous)


def percentile_score(value: float | None, universe: list[float | None], *, higher_is_better: bool) -> float | None:
    if value is None:
        return None
    clean = sorted(item for item in universe if item is not None)
    if not clean:
        return None
    if len(clean) == 1:
        return 1.0
    left = bisect.bisect_left(clean, value)
    right = bisect.bisect_right(clean, value)
    mid = (left + right - 1) / 2
    score = mid / (len(clean) - 1)
    return score if higher_is_better else 1.0 - score


def mean_ignore_none(values: list[float | None]) -> float | None:
    clean = [value for value in values if value is not None]
    if not clean:
        return None
    return statistics.fmean(clean)


def parse_yyyymmdd(value: str | int | None) -> date | None:
    if value is None:
        return None
    text = str(value)
    if len(text) != 8 or not text.isdigit():
        return None
    return datetime.strptime(text, "%Y%m%d").date()


def subtract_years(value: date, years: int) -> date:
    try:
        return value.replace(year=value.year - years)
    except ValueError:
        return value.replace(month=2, day=28, year=value.year - years)


def filter_metas_in_lookback(metas: list[ColumnMeta], end_date: str, years: int) -> list[ColumnMeta]:
    end = parse_yyyymmdd(end_date)
    if end is None:
        return metas
    start = subtract_years(end, years)
    filtered = []
    for meta in metas:
        meta_date = parse_yyyymmdd(meta.date_key)
        if meta_date is None:
            continue
        if start <= meta_date <= end:
            filtered.append(meta)
    return filtered


def sort_by_date_desc(metas: list[ColumnMeta]) -> list[ColumnMeta]:
    return sorted((meta for meta in metas if meta.date_key is not None), key=lambda item: item.date_key, reverse=True)


def sort_by_period_desc(metas: list[ColumnMeta]) -> list[ColumnMeta]:
    return sorted((meta for meta in metas if meta.period_key is not None), key=lambda item: item.period_key, reverse=True)


def make_records(rows: list[list[str]], metas: list[ColumnMeta], rebalance_date: str) -> tuple[list[dict], dict]:
    by_kind: dict[str, list[ColumnMeta]] = {}
    for meta in metas:
        by_kind.setdefault(meta.kind, []).append(meta)

    payout_col = by_kind.get("payout", [None])[0]
    dividend_cols = sort_by_date_desc(by_kind.get("dividend_yield", []))[:3]
    roe_cols_all = sort_by_date_desc(by_kind.get("roe", []))
    roe_cols = filter_metas_in_lookback(roe_cols_all, rebalance_date, years=2)
    if len(roe_cols) < 2:
        roe_cols = roe_cols_all[:2]
    price_vol_col = sort_by_date_desc(by_kind.get("price_volatility", []))[:1]
    pe_cols = sort_by_date_desc(by_kind.get("pe", []))

    eps_cols = sort_by_period_desc(by_kind.get("eps_growth", []))[:2]
    revenue_cols = by_kind.get("revenue_growth", [])
    revenue_map = {meta.period_label: meta for meta in revenue_cols if meta.period_label}
    revenue_latest_col = revenue_map.get(eps_cols[0].period_label) if eps_cols else None

    np_candidates = [meta for meta in by_kind.get("np_growth", []) if meta.years == 2]
    np_cols = sort_by_period_desc(np_candidates)[:2]
    if len(np_cols) < 2:
        np_cols = sort_by_period_desc(by_kind.get("np_growth", []))[:2]

    diagnostics = {
        "payout_cols": 1 if payout_col else 0,
        "dividend_cols": len(dividend_cols),
        "roe_cols": len(roe_cols),
        "eps_cols": len(eps_cols),
        "np_cols": len(np_cols),
        "revenue_match": 1 if revenue_latest_col else 0,
        "price_vol_cols": len(price_vol_col),
        "pe_cols": len(pe_cols),
        "source_rebalance_date": rebalance_date,
    }

    records = []
    for row in rows[1:]:
        code = row[0].strip() if len(row) > 0 else ""
        name = row[1].strip() if len(row) > 1 else ""
        record = {
            "code": code,
            "name": name,
            "payout_ratio": parse_float(row[payout_col.index]) if payout_col and payout_col.index < len(row) else None,
            "dividend_yields": [parse_float(row[col.index]) if col.index < len(row) else None for col in dividend_cols],
            "roe_series": [parse_float(row[col.index]) if col.index < len(row) else None for col in roe_cols],
            "price_volatility": parse_float(row[price_vol_col[0].index]) if price_vol_col and price_vol_col[0].index < len(row) else None,
            "revenue_growth": parse_float(row[revenue_latest_col.index]) if revenue_latest_col and revenue_latest_col.index < len(row) else None,
            "eps_growth_latest": parse_float(row[eps_cols[0].index]) if len(eps_cols) >= 1 and eps_cols[0].index < len(row) else None,
            "eps_growth_prev": parse_float(row[eps_cols[1].index]) if len(eps_cols) >= 2 and eps_cols[1].index < len(row) else None,
            "np_growth_latest": parse_float(row[np_cols[0].index]) if len(np_cols) >= 1 and np_cols[0].index < len(row) else None,
            "np_growth_prev": parse_float(row[np_cols[1].index]) if len(np_cols) >= 2 and np_cols[1].index < len(row) else None,
            "pe_ttm": parse_float(row[pe_cols[0].index]) if pe_cols and pe_cols[0].index < len(row) else None,
        }
        record["roe_latest"] = record["roe_series"][0] if record["roe_series"] else None
        record["roe_prev"] = record["roe_series"][1] if len(record["roe_series"]) >= 2 else None
        record["roe_change"] = ratio_change_signed(record["roe_latest"], record["roe_prev"])
        record["roe_volatility"] = stddev(record["roe_series"])
        record["dividend_yield_avg3"] = mean_ignore_none(record["dividend_yields"])
        record["eps_growth_change"] = ratio_change(record["eps_growth_latest"], record["eps_growth_prev"])
        record["np_growth_change"] = ratio_change(record["np_growth_latest"], record["np_growth_prev"])
        records.append(record)
    return records, diagnostics


def apply_hard_filter_selection(records: list[dict]) -> tuple[list[dict], list[dict], dict]:
    step1 = [row for row in records if row["payout_ratio"] is not None and row["payout_ratio"] > 30]

    thresholds = {}
    dividend_thresholds = []
    for idx in range(3):
        dividend_thresholds.append(
            quantile([row["dividend_yields"][idx] for row in step1 if len(row["dividend_yields"]) > idx], 0.7)
        )
    thresholds["dividend_yield_q70"] = dividend_thresholds
    thresholds["roe_q60"] = quantile([row["roe_latest"] for row in step1], 0.6)
    thresholds["roe_vol_median"] = quantile([row["roe_volatility"] for row in step1], 0.5)
    thresholds["price_vol_q30"] = quantile([row["price_volatility"] for row in step1], 0.3)

    steps = []
    current = step1
    steps.append({"step": HARD_FILTER_STEP_NAMES[0], "count": len(current)})

    current = [
        row for row in current
        if len(row["dividend_yields"]) >= 3
        and all(
            row["dividend_yields"][i] is not None
            and dividend_thresholds[i] is not None
            and row["dividend_yields"][i] >= dividend_thresholds[i]
            for i in range(3)
        )
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[1], "count": len(current)})

    current = [
        row for row in current
        if row["roe_latest"] is not None
        and thresholds["roe_q60"] is not None
        and row["roe_latest"] >= thresholds["roe_q60"]
        and row["roe_change"] is not None
        and row["roe_change"] > -0.05
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[2], "count": len(current)})

    current = [
        row for row in current
        if row["roe_volatility"] is not None
        and thresholds["roe_vol_median"] is not None
        and row["roe_volatility"] <= thresholds["roe_vol_median"]
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[3], "count": len(current)})

    current = [
        row for row in current
        if row["price_volatility"] is not None
        and thresholds["price_vol_q30"] is not None
        and row["price_volatility"] <= thresholds["price_vol_q30"]
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[4], "count": len(current)})

    current = [row for row in current if row["revenue_growth"] is not None and row["revenue_growth"] > 0]
    steps.append({"step": HARD_FILTER_STEP_NAMES[5], "count": len(current)})

    current = [
        row for row in current
        if row["eps_growth_latest"] is not None and 0 <= row["eps_growth_latest"] <= 400
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[6], "count": len(current)})

    current = [
        row for row in current
        if row["np_growth_change"] is not None and row["np_growth_change"] > -0.10
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[7], "count": len(current)})

    current = [
        row for row in current
        if row["eps_growth_change"] is not None and row["eps_growth_change"] > -0.10
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[8], "count": len(current)})

    current = [
        {**row, "selection_score": None, "score_components": {}}
        for row in current
        if row["pe_ttm"] is not None and 0 < row["pe_ttm"] < 50
    ]
    steps.append({"step": HARD_FILTER_STEP_NAMES[9], "count": len(current), "skipped": False})
    return current, steps, thresholds


def score_row(row: dict, universes: dict[str, list[float | None]]) -> tuple[float | None, dict[str, float | None]]:
    components = {
        "dividend_yield_latest": percentile_score(row["dividend_yields"][0], universes["dividend_yield_latest"], higher_is_better=True),
        "dividend_yield_avg3": percentile_score(row["dividend_yield_avg3"], universes["dividend_yield_avg3"], higher_is_better=True),
        "roe_latest": percentile_score(row["roe_latest"], universes["roe_latest"], higher_is_better=True),
        "roe_volatility": percentile_score(row["roe_volatility"], universes["roe_volatility"], higher_is_better=False),
        "price_volatility": percentile_score(row["price_volatility"], universes["price_volatility"], higher_is_better=False),
        "revenue_growth": percentile_score(row["revenue_growth"], universes["revenue_growth"], higher_is_better=True),
        "eps_growth_latest": percentile_score(row["eps_growth_latest"], universes["eps_growth_latest"], higher_is_better=True),
        "np_growth_change": percentile_score(row["np_growth_change"], universes["np_growth_change"], higher_is_better=True),
        "eps_growth_change": percentile_score(row["eps_growth_change"], universes["eps_growth_change"], higher_is_better=True),
        "pe_ttm": percentile_score(row["pe_ttm"], universes["pe_ttm"], higher_is_better=False),
    }
    total = 0.0
    weight_sum = 0.0
    for key, weight in SCORE_COMPONENT_WEIGHTS.items():
        score = components.get(key)
        if score is None:
            continue
        total += score * weight
        weight_sum += weight
    if weight_sum == 0:
        return None, components
    return total / weight_sum, components


def apply_score_top_n_selection(records: list[dict], top_n: int) -> tuple[list[dict], list[dict], dict]:
    step1 = [row for row in records if row["payout_ratio"] is not None and row["payout_ratio"] > 30]
    steps = [{"step": "step1_payout_ratio_gt_30", "count": len(step1)}]

    candidates = [
        row for row in step1
        if len(row["dividend_yields"]) >= 3
        and all(value is not None for value in row["dividend_yields"][:3])
        and row["roe_latest"] is not None
        and row["roe_change"] is not None
        and row["roe_change"] > -0.05
        and row["roe_volatility"] is not None
        and row["price_volatility"] is not None
        and row["revenue_growth"] is not None
        and row["revenue_growth"] > 0
        and row["eps_growth_latest"] is not None
        and 0 <= row["eps_growth_latest"] <= 400
        and row["np_growth_change"] is not None
        and row["np_growth_change"] > -0.10
        and row["eps_growth_change"] is not None
        and row["eps_growth_change"] > -0.10
        and row["pe_ttm"] is not None
        and 0 < row["pe_ttm"] < 50
    ]
    steps.append({"step": "step2_score_candidate_pool", "count": len(candidates)})

    universes = {
        "dividend_yield_latest": [row["dividend_yields"][0] if len(row["dividend_yields"]) >= 1 else None for row in step1],
        "dividend_yield_avg3": [row["dividend_yield_avg3"] for row in step1],
        "roe_latest": [row["roe_latest"] for row in step1],
        "roe_volatility": [row["roe_volatility"] for row in step1],
        "price_volatility": [row["price_volatility"] for row in step1],
        "revenue_growth": [row["revenue_growth"] for row in step1],
        "eps_growth_latest": [row["eps_growth_latest"] for row in step1],
        "np_growth_change": [row["np_growth_change"] for row in step1],
        "eps_growth_change": [row["eps_growth_change"] for row in step1],
        "pe_ttm": [row["pe_ttm"] for row in step1],
    }

    scored = []
    for row in candidates:
        selection_score, components = score_row(row, universes)
        if selection_score is None:
            continue
        scored.append({**row, "selection_score": selection_score, "score_components": components})
    steps.append({"step": "step3_scored_pool", "count": len(scored)})

    selected = sorted(
        scored,
        key=lambda item: (
            item["selection_score"],
            item["dividend_yields"][0],
            item["roe_latest"],
            -item["pe_ttm"],
        ),
        reverse=True,
    )[:top_n]
    steps.append({"step": "step4_top_n_selected", "count": len(selected)})

    thresholds = {
        "top_n": top_n,
        "score_weights": SCORE_COMPONENT_WEIGHTS,
    }
    return selected, steps, thresholds


def select_stocks_for_period(stem: str, primary_dir: Path, fallback_dir: Path | None, selection_mode: str, top_n: int) -> dict:
    choice = choose_workbook(stem, primary_dir, fallback_dir)
    rows = dense_rows_from_xlsx(choice.path)
    metas = build_column_meta(rows[0], stem)
    records, diagnostics = make_records(rows, metas, stem)

    invalid_reasons = []
    if diagnostics["payout_cols"] < 1:
        invalid_reasons.append("missing_payout_ratio")
    if diagnostics["dividend_cols"] < 3:
        invalid_reasons.append("missing_dividend_yield_columns")
    if diagnostics["roe_cols"] < 2:
        invalid_reasons.append("missing_roe_columns")
    if diagnostics["price_vol_cols"] < 1:
        invalid_reasons.append("missing_price_volatility")
    if diagnostics["pe_cols"] < 1:
        invalid_reasons.append("missing_pe_columns")
    if diagnostics["eps_cols"] < 2:
        invalid_reasons.append("missing_eps_growth_columns")
    if diagnostics["np_cols"] < 2:
        invalid_reasons.append("missing_np_growth_columns")
    if diagnostics["revenue_match"] < 1:
        invalid_reasons.append("missing_revenue_growth_for_latest_eps_period")

    if selection_mode == "score_top_n" and top_n <= 0:
        invalid_reasons.append("invalid_top_n")

    selected: list[dict]
    steps: list[dict]
    thresholds: dict
    if selection_mode == "hard_filter":
        selected, steps, thresholds = apply_hard_filter_selection(records)
    elif selection_mode == "score_top_n":
        selected, steps, thresholds = apply_score_top_n_selection(records, top_n)
    else:
        raise ValueError(f"Unsupported selection_mode: {selection_mode}")

    return {
        "rebalance_date": stem,
        "source_file": str(choice.path),
        "source_score": choice.score,
        "source_details": choice.details,
        "diagnostics": diagnostics,
        "thresholds": thresholds,
        "steps": steps,
        "selected": selected,
        "is_valid": not invalid_reasons,
        "invalid_reasons": invalid_reasons,
        "selection_mode": selection_mode,
    }


class PriceStore:
    def __init__(self, db_paths: list[Path]) -> None:
        self.conns = [sqlite3.connect(path) for path in db_paths]
        trade_dates = set()
        for conn in self.conns:
            trade_dates.update(row[0] for row in conn.execute("SELECT trade_date FROM trade_dates"))
        self.trade_dates = sorted(trade_dates)

    def next_trade_date(self, date_value: str) -> str | None:
        return self.trade_date_with_lag(date_value, 0)

    def trade_date_with_lag(self, date_value: str, lag_days: int) -> str | None:
        if lag_days < 0:
            raise ValueError("lag_days must be >= 0")
        if lag_days == 0:
            idx = bisect.bisect_left(self.trade_dates, date_value)
        else:
            idx = bisect.bisect_right(self.trade_dates, date_value) + lag_days - 1
        if idx >= len(self.trade_dates):
            return None
        return self.trade_dates[idx]

    def prev_trade_date(self, date_value: str) -> str | None:
        idx = bisect.bisect_left(self.trade_dates, date_value) - 1
        if idx < 0:
            return None
        return self.trade_dates[idx]

    def segment_dates(self, start_date: str, end_date: str) -> list[str]:
        return [trade_date for trade_date in self.trade_dates if start_date <= trade_date <= end_date]

    def load_price_map(self, codes: list[str], start_date: str, end_date: str) -> dict[str, dict[str, tuple[float | None, float | None]]]:
        if not codes:
            return {}
        placeholders = ",".join("?" for _ in codes)
        sql = f"""
            SELECT d.ts_code, d.trade_date, d.open * a.adj_factor, d.close * a.adj_factor
            FROM daily d
            JOIN adj_factor a
              ON d.ts_code = a.ts_code
             AND d.trade_date = a.trade_date
            WHERE d.ts_code IN ({placeholders})
              AND d.trade_date >= ?
              AND d.trade_date <= ?
            ORDER BY d.ts_code, d.trade_date
        """
        result: dict[str, dict[str, tuple[float | None, float | None]]] = {}
        for conn in self.conns:
            rows = conn.execute(sql, [*codes, start_date, end_date]).fetchall()
            for code, trade_date, adj_open, adj_close in rows:
                result.setdefault(code, {})[trade_date] = (adj_open, adj_close)
        return result


def build_price_store(price_db_arg: str) -> PriceStore:
    path = Path(price_db_arg)
    if path.is_dir():
        shard_paths = sorted(path.glob("p*.sqlite3"))
        if not shard_paths:
            raise FileNotFoundError(f"No shard db found in {path}")
        return PriceStore(shard_paths)

    if path.exists():
        conn = sqlite3.connect(path)
        try:
            daily_count = conn.execute("SELECT COUNT(*) FROM daily").fetchone()[0]
        except sqlite3.Error:
            daily_count = 0
        finally:
            conn.close()
        if daily_count > 0:
            return PriceStore([path])

    shard_dir = path.parent / "shards"
    if shard_dir.exists():
        shard_paths = sorted(shard_dir.glob("p*.sqlite3"))
        if shard_paths:
            return PriceStore(shard_paths)
    raise FileNotFoundError(f"No usable price db found for {price_db_arg}")


def build_rebalance_dates(primary_dir: Path, fallback_dir: Path | None, start_date: str, end_date: str) -> list[str]:
    stems = set()
    for directory in [primary_dir, fallback_dir]:
        if directory is None or not directory.exists():
            continue
        for path in directory.glob("*.xlsx"):
            match = re.match(r"^(20\d{6})", path.stem)
            if match:
                stems.add(match.group(1))
    dates = sorted(stem for stem in stems if start_date <= stem <= end_date)
    return dates


def simulate_period(
    price_store: PriceStore,
    codes: list[str],
    start_trade_date: str,
    end_trade_date: str,
    capital: float,
    buy_cost_bps: float = 0.0,
    sell_cost_bps: float = 0.0,
    entry_slippage_bps: float = 0.0,
    exit_slippage_bps: float = 0.0,
) -> tuple[list[dict], float, list[str]]:
    dates = price_store.segment_dates(start_trade_date, end_trade_date)
    if not dates:
        return [], capital, []

    price_map = price_store.load_price_map(codes, dates[0], dates[-1])
    tradable = []
    for code in codes:
        series = price_map.get(code, {})
        entry_date = None
        for trade_date in dates:
            if trade_date in series:
                entry_date = trade_date
                break
        if entry_date is None:
            continue
        adj_open, adj_close = series[entry_date]
        entry_price = adj_open if adj_open not in (None, 0) else adj_close
        if entry_price in (None, 0):
            continue
        effective_entry_price = entry_price * (1 + entry_slippage_bps / 10000)
        tradable.append((code, entry_date, effective_entry_price))

    if not tradable:
        return [{"trade_date": trade_date, "nav": capital, "daily_return": 0.0} for trade_date in dates], capital, []

    net_capital = capital * (1 - buy_cost_bps / 10000)
    allocation = net_capital / len(tradable)
    shares = {code: allocation / entry_price for code, _, entry_price in tradable}
    entry_map = {code: entry_date for code, entry_date, _ in tradable}
    held_codes = sorted(entry_map)
    last_close = {code: None for code in held_codes}
    series_dates = {code: price_map.get(code, {}) for code in held_codes}

    nav_rows = []
    prev_nav = capital
    for trade_date in dates:
        value = 0.0
        is_exit_date = trade_date == dates[-1]
        for code in held_codes:
            if trade_date < entry_map[code]:
                continue
            series = series_dates[code]
            if trade_date in series:
                _, adj_close = series[trade_date]
                if adj_close is not None:
                    last_close[code] = adj_close
            if last_close[code] is not None:
                close_price = last_close[code]
                if is_exit_date:
                    close_price = close_price * (1 - exit_slippage_bps / 10000) * (1 - sell_cost_bps / 10000)
                value += shares[code] * close_price
        if value == 0:
            value = prev_nav
        daily_return = 0.0 if not nav_rows else value / prev_nav - 1
        nav_rows.append({"trade_date": trade_date, "nav": value, "daily_return": daily_return})
        prev_nav = value
    return nav_rows, nav_rows[-1]["nav"], held_codes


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
    daily_returns = [row["daily_return"] for row in nav_rows[1:]]
    total_return = navs[-1] / navs[0] - 1 if navs[0] else None
    annualized_return = None
    if len(navs) > 1 and navs[0] > 0 and navs[-1] > 0:
        annualized_return = (navs[-1] / navs[0]) ** (252 / (len(navs) - 1)) - 1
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


def compute_yearly_returns(nav_rows: list[dict]) -> list[dict]:
    if not nav_rows:
        return []
    year_end = {}
    for row in nav_rows:
        year_end[row["trade_date"][:4]] = row["nav"]
    results = []
    prev_nav = nav_rows[0]["nav"]
    for year in sorted(year_end):
        nav = year_end[year]
        results.append({"year": year, "return": nav / prev_nav - 1 if prev_nav else None})
        prev_nav = nav
    return results


def run_backtest(args: argparse.Namespace) -> dict:
    primary_dir = Path(args.primary_data_dir)
    fallback_dir = Path(args.fallback_data_dir) if args.fallback_data_dir else None
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    rebalance_dates = build_rebalance_dates(primary_dir, fallback_dir, args.start_date, args.end_date)
    selections = [
        select_stocks_for_period(stem, primary_dir, fallback_dir, args.selection_mode, args.top_n)
        for stem in rebalance_dates
    ]

    price_store = build_price_store(args.price_db)
    portfolio_rows = []
    holdings_rows = []
    selected_rows = []
    rebalance_rows = []
    current_capital = 1.0
    executed_rebalance_dates = []

    for idx, selection in enumerate(selections):
        if not selection["is_valid"]:
            continue
        selected_codes = [row["code"] for row in selection["selected"]]
        exec_date = price_store.trade_date_with_lag(selection["rebalance_date"], args.execution_lag_days)
        if exec_date is None:
            continue
        if idx + 1 < len(selections):
            next_exec = price_store.trade_date_with_lag(selections[idx + 1]["rebalance_date"], args.execution_lag_days)
            period_end = price_store.prev_trade_date(next_exec) if next_exec else price_store.trade_dates[-1]
        else:
            period_end = price_store.trade_dates[-1]
        if period_end is None or exec_date > period_end:
            continue
        executed_rebalance_dates.append(selection["rebalance_date"])
        for row in selection["selected"]:
            selected_rows.append(
                {
                    "rebalance_date": selection["rebalance_date"],
                    "code": row["code"],
                    "name": row["name"],
                    "payout_ratio": row["payout_ratio"],
                    "roe_latest": row["roe_latest"],
                    "roe_change": row["roe_change"],
                    "roe_volatility": row["roe_volatility"],
                    "price_volatility": row["price_volatility"],
                    "revenue_growth": row["revenue_growth"],
                    "eps_growth_latest": row["eps_growth_latest"],
                    "eps_growth_change": row["eps_growth_change"],
                    "np_growth_latest": row["np_growth_latest"],
                    "np_growth_change": row["np_growth_change"],
                    "pe_ttm": row["pe_ttm"],
                    "selection_score": row.get("selection_score"),
                    "score_dividend_yield_latest": row.get("score_components", {}).get("dividend_yield_latest"),
                    "score_dividend_yield_avg3": row.get("score_components", {}).get("dividend_yield_avg3"),
                    "score_roe_latest": row.get("score_components", {}).get("roe_latest"),
                    "score_roe_volatility": row.get("score_components", {}).get("roe_volatility"),
                    "score_price_volatility": row.get("score_components", {}).get("price_volatility"),
                    "score_revenue_growth": row.get("score_components", {}).get("revenue_growth"),
                    "score_eps_growth_latest": row.get("score_components", {}).get("eps_growth_latest"),
                    "score_np_growth_change": row.get("score_components", {}).get("np_growth_change"),
                    "score_eps_growth_change": row.get("score_components", {}).get("eps_growth_change"),
                    "score_pe_ttm": row.get("score_components", {}).get("pe_ttm"),
                }
            )
        nav_rows, current_capital, held_codes = simulate_period(
            price_store=price_store,
            codes=selected_codes,
            start_trade_date=exec_date,
            end_trade_date=period_end,
            capital=current_capital,
            buy_cost_bps=args.buy_cost_bps,
            sell_cost_bps=args.sell_cost_bps,
            entry_slippage_bps=args.entry_slippage_bps,
            exit_slippage_bps=args.exit_slippage_bps,
        )
        period_return = None
        if nav_rows:
            start_nav = nav_rows[0]["nav"]
            end_nav = nav_rows[-1]["nav"]
            if start_nav:
                period_return = end_nav / start_nav - 1
        rebalance_rows.append(
            {
                "rebalance_date": selection["rebalance_date"],
                "exec_date": exec_date,
                "period_end": period_end,
                "selected_count": len(selected_codes),
                "tradable_count": len(held_codes),
                "period_return": period_return,
                "selection_mode": selection["selection_mode"],
                "avg_selection_score": mean_ignore_none([row.get("selection_score") for row in selection["selected"]]),
                "source_file": selection["source_file"],
            }
        )
        if portfolio_rows and nav_rows:
            nav_rows = nav_rows[1:]
        portfolio_rows.extend(nav_rows)
        for code in held_codes:
            holdings_rows.append(
                {
                    "rebalance_date": selection["rebalance_date"],
                    "exec_date": exec_date,
                    "period_end": period_end,
                    "code": code,
                }
            )

    metrics = compute_metrics(portfolio_rows)
    yearly_returns = compute_yearly_returns(portfolio_rows)

    write_csv(output_dir / "portfolio_nav.csv", portfolio_rows, ["trade_date", "nav", "daily_return"])
    write_csv(output_dir / "holdings.csv", holdings_rows, ["rebalance_date", "exec_date", "period_end", "code"])
    write_csv(
        output_dir / "rebalance_detail.csv",
        rebalance_rows,
        [
            "rebalance_date",
            "exec_date",
            "period_end",
            "selected_count",
            "tradable_count",
            "period_return",
            "selection_mode",
            "avg_selection_score",
            "source_file",
        ],
    )
    write_csv(
        output_dir / "selected_stocks.csv",
        selected_rows,
        [
            "rebalance_date",
            "code",
            "name",
            "payout_ratio",
            "roe_latest",
            "roe_change",
            "roe_volatility",
            "price_volatility",
            "revenue_growth",
            "eps_growth_latest",
            "eps_growth_change",
            "np_growth_latest",
            "np_growth_change",
            "pe_ttm",
            "selection_score",
            "score_dividend_yield_latest",
            "score_dividend_yield_avg3",
            "score_roe_latest",
            "score_roe_volatility",
            "score_price_volatility",
            "score_revenue_growth",
            "score_eps_growth_latest",
            "score_np_growth_change",
            "score_eps_growth_change",
            "score_pe_ttm",
        ],
    )
    selection_summary_rows, selection_fields = flatten_selection_summaries(selections)
    write_csv(output_dir / "selection_summary.csv", selection_summary_rows, selection_fields)
    write_csv(output_dir / "yearly_breakdown.csv", yearly_returns, ["year", "return"])
    (output_dir / "summary.json").write_text(
        json.dumps(
            {
                "metrics": metrics,
                "yearly_returns": yearly_returns,
                "rebalance_count": len(selections),
                "executed_rebalance_count": len(executed_rebalance_dates),
                "skipped_rebalance_dates": [
                    {
                        "rebalance_date": item["rebalance_date"],
                        "invalid_reasons": item["invalid_reasons"],
                    }
                    for item in selections
                    if not item["is_valid"]
                ],
                "price_db": args.price_db,
                "settings": {
                    "selection_mode": args.selection_mode,
                    "top_n": args.top_n,
                    "execution_lag_days": args.execution_lag_days,
                    "buy_cost_bps": args.buy_cost_bps,
                    "sell_cost_bps": args.sell_cost_bps,
                    "entry_slippage_bps": args.entry_slippage_bps,
                    "exit_slippage_bps": args.exit_slippage_bps,
                    "primary_data_dir": args.primary_data_dir,
                    "fallback_data_dir": args.fallback_data_dir,
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    write_diagnostic_files(output_dir, selections, rebalance_rows, holdings_rows, metrics)
    return {
        "metrics": metrics,
        "yearly_returns": yearly_returns,
        "selections": selections,
        "portfolio_rows": portfolio_rows,
        "selected_rows": selected_rows,
        "rebalance_rows": rebalance_rows,
        "settings": {
            "selection_mode": args.selection_mode,
            "top_n": args.top_n,
            "execution_lag_days": args.execution_lag_days,
            "buy_cost_bps": args.buy_cost_bps,
            "sell_cost_bps": args.sell_cost_bps,
            "entry_slippage_bps": args.entry_slippage_bps,
            "exit_slippage_bps": args.exit_slippage_bps,
        },
    }


def flatten_selection_summaries(selections: list[dict]) -> tuple[list[dict], list[str]]:
    base_fields = [
        "rebalance_date",
        "source_file",
        "selection_mode",
        "is_valid",
        "invalid_reasons",
        "selected_count",
    ]
    step_fields = []
    seen = set()
    for item in selections:
        for step in item["steps"]:
            field = f"{step['step']}_count"
            if field not in seen:
                seen.add(field)
                step_fields.append(field)

    rows = []
    for item in selections:
        row = {
            "rebalance_date": item["rebalance_date"],
            "source_file": item["source_file"],
            "selection_mode": item.get("selection_mode"),
            "is_valid": item["is_valid"],
            "invalid_reasons": ",".join(item["invalid_reasons"]),
            "selected_count": len(item["selected"]),
        }
        for step in item["steps"]:
            row[f"{step['step']}_count"] = step["count"]
        rows.append(row)
    return rows, base_fields + step_fields


def compute_turnover_rows(holdings_rows: list[dict]) -> list[dict]:
    by_date: dict[str, set[str]] = {}
    for row in holdings_rows:
        by_date.setdefault(row["rebalance_date"], set()).add(row["code"])
    dates = sorted(by_date)
    turnover_rows = []
    for idx in range(1, len(dates)):
        prev_codes = by_date[dates[idx - 1]]
        curr_codes = by_date[dates[idx]]
        overlap = len(prev_codes & curr_codes)
        union = len(prev_codes | curr_codes)
        turnover_rows.append(
            {
                "rebalance_date": dates[idx],
                "previous_count": len(prev_codes),
                "current_count": len(curr_codes),
                "overlap_count": overlap,
                "buy_count": len(curr_codes - prev_codes),
                "sell_count": len(prev_codes - curr_codes),
                "turnover_prev_base": None if not prev_codes else 1 - overlap / len(prev_codes),
                "turnover_union_base": None if not union else 1 - overlap / union,
            }
        )
    return turnover_rows


def summarize_diagnostics(selections: list[dict], rebalance_rows: list[dict], holdings_rows: list[dict], metrics: dict) -> dict:
    selected_counts = [len(item["selected"]) for item in selections if item["is_valid"]]
    turnover_rows = compute_turnover_rows(holdings_rows)
    turnover_prev = [row["turnover_prev_base"] for row in turnover_rows if row["turnover_prev_base"] is not None]
    turnover_union = [row["turnover_union_base"] for row in turnover_rows if row["turnover_union_base"] is not None]
    period_returns = [row["period_return"] for row in rebalance_rows if row["period_return"] is not None]

    monthly: dict[str, list[float]] = {}
    for row in rebalance_rows:
        if row["period_return"] is None:
            continue
        monthly.setdefault(row["rebalance_date"][4:6], []).append(row["period_return"])

    step_stats = []
    rows, fields = flatten_selection_summaries(selections)
    for field in fields:
        if not field.endswith("_count"):
            continue
        values = [row.get(field) for row in rows if row.get(field) is not None]
        if not values:
            continue
        step_stats.append(
            {
                "step": field.removesuffix("_count"),
                "mean": statistics.fmean(values),
                "median": statistics.median(values),
                "min": min(values),
                "max": max(values),
            }
        )

    return {
        "metrics": metrics,
        "selection_count_stats": {
            "mean": statistics.fmean(selected_counts) if selected_counts else None,
            "median": statistics.median(selected_counts) if selected_counts else None,
            "min": min(selected_counts) if selected_counts else None,
            "max": max(selected_counts) if selected_counts else None,
        },
        "period_return_stats": {
            "mean": statistics.fmean(period_returns) if period_returns else None,
            "win_rate": sum(value > 0 for value in period_returns) / len(period_returns) if period_returns else None,
        },
        "turnover_stats": {
            "mean_prev_base": statistics.fmean(turnover_prev) if turnover_prev else None,
            "mean_union_base": statistics.fmean(turnover_union) if turnover_union else None,
            "observations": len(turnover_rows),
        },
        "monthly_period_return_stats": {
            month: {
                "count": len(values),
                "mean": statistics.fmean(values),
                "win_rate": sum(value > 0 for value in values) / len(values),
            }
            for month, values in sorted(monthly.items())
        },
        "step_stats": step_stats,
        "turnover_rows": turnover_rows,
    }


def format_pct(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value:.2%}"


def format_float(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "N/A"
    return f"{value:.{digits}f}"


def write_diagnostic_files(
    output_dir: Path,
    selections: list[dict],
    rebalance_rows: list[dict],
    holdings_rows: list[dict],
    metrics: dict,
) -> None:
    diagnostic_summary = summarize_diagnostics(selections, rebalance_rows, holdings_rows, metrics)
    (output_dir / "diagnostic_summary.json").write_text(
        json.dumps(diagnostic_summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        "# Diagnostic Report",
        "",
        "## Metrics",
        f"- Annualized return: {format_pct(metrics.get('annualized_return'))}",
        f"- Annualized volatility: {format_pct(metrics.get('annualized_volatility'))}",
        f"- Sharpe: {format_float(metrics.get('sharpe'))}",
        f"- Max drawdown: {format_pct(metrics.get('max_drawdown'))}",
        f"- Total return: {format_pct(metrics.get('total_return'))}",
        "",
        "## Breadth",
        f"- Average selected count: {format_float(diagnostic_summary['selection_count_stats']['mean'], 2)}",
        f"- Median selected count: {format_float(diagnostic_summary['selection_count_stats']['median'], 2)}",
        f"- Min / max selected count: {diagnostic_summary['selection_count_stats']['min']} / {diagnostic_summary['selection_count_stats']['max']}",
        "",
        "## Turnover",
        f"- Average turnover on previous holdings base: {format_pct(diagnostic_summary['turnover_stats']['mean_prev_base'])}",
        f"- Average turnover on union base: {format_pct(diagnostic_summary['turnover_stats']['mean_union_base'])}",
        f"- Turnover observations: {diagnostic_summary['turnover_stats']['observations']}",
        "",
        "## Period Stats",
        f"- Average period return: {format_pct(diagnostic_summary['period_return_stats']['mean'])}",
        f"- Period win rate: {format_pct(diagnostic_summary['period_return_stats']['win_rate'])}",
        "",
        "## Monthly Period Returns",
    ]
    for month, stats in diagnostic_summary["monthly_period_return_stats"].items():
        lines.append(
            f"- {month}: count={stats['count']}, mean={format_pct(stats['mean'])}, win_rate={format_pct(stats['win_rate'])}"
        )

    lines.extend(["", "## Step Stats"])
    for item in diagnostic_summary["step_stats"]:
        lines.append(
            f"- {item['step']}: mean={format_float(item['mean'], 2)}, median={format_float(item['median'], 2)}, min={item['min']}, max={item['max']}"
        )

    (output_dir / "diagnostic_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def main() -> int:
    args = parse_args()
    result = run_backtest(args)
    print(
        json.dumps(
            {
                "metrics": result["metrics"],
                "yearly_return_count": len(result["yearly_returns"]),
                "selection_periods": len(result["selections"]),
                "nav_points": len(result["portfolio_rows"]),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
