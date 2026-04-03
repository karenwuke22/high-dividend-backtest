#!/usr/bin/env python3
import argparse
import csv
import importlib.util
import json
import statistics
from pathlib import Path


DEFAULT_STRATEGY_DIR = "results/quality_dividend_optimization_round6/immediate_best"
DEFAULT_PRICE_DB = "market_data/market_data_merged.sqlite3"
TAKE_PROFIT_THRESHOLDS = [0.10, 0.15, 0.20, 0.30, 0.40]


def load_backtest_module():
    spec = importlib.util.spec_from_file_location("quality_dividend_backtest", "scripts/quality_dividend_backtest.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyze max run-up within each holding period.")
    parser.add_argument("--strategy-dir", default=DEFAULT_STRATEGY_DIR)
    parser.add_argument("--price-db", default=DEFAULT_PRICE_DB)
    parser.add_argument("--holdings-file", default="holdings.csv")
    parser.add_argument("--selected-file", default="selected_stocks.csv")
    parser.add_argument("--detail-file", default="rebalance_detail.csv")
    parser.add_argument("--output-file", default="holding_runup_analysis.csv")
    parser.add_argument("--threshold-file", default="take_profit_thresholds.csv")
    parser.add_argument("--report-file", default="holding_runup_report.md")
    return parser.parse_args()


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def format_pct(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value:.2%}"


def format_float(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "N/A"
    return f"{value:.{digits}f}"


def load_adjusted_bar_map(module, price_store, codes: list[str], start_date: str, end_date: str) -> dict[str, dict[str, dict[str, float | None]]]:
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    sql = f"""
        SELECT d.ts_code, d.trade_date,
               d.open * a.adj_factor,
               d.high * a.adj_factor,
               d.low * a.adj_factor,
               d.close * a.adj_factor
        FROM daily d
        JOIN adj_factor a
          ON d.ts_code = a.ts_code
         AND d.trade_date = a.trade_date
        WHERE d.ts_code IN ({placeholders})
          AND d.trade_date >= ?
          AND d.trade_date <= ?
        ORDER BY d.ts_code, d.trade_date
    """
    result: dict[str, dict[str, dict[str, float | None]]] = {}
    for conn in price_store.conns:
        rows = conn.execute(sql, [*codes, start_date, end_date]).fetchall()
        for code, trade_date, adj_open, adj_high, adj_low, adj_close in rows:
            result.setdefault(code, {})[trade_date] = {
                "open": adj_open,
                "high": adj_high,
                "low": adj_low,
                "close": adj_close,
            }
    return result


def first_available_entry_price(bar_map: dict[str, dict], code: str, entry_date: str) -> tuple[str | None, float | None]:
    bar = bar_map.get(code, {}).get(entry_date)
    if bar is None:
        return None, None
    entry_price = bar["open"] if bar["open"] not in (None, 0) else bar["close"]
    return entry_date, entry_price


def analyze_holding(bar_map: dict[str, dict], price_store, code: str, entry_date: str, period_end: str) -> dict:
    actual_entry_date, entry_price = first_available_entry_price(bar_map, code, entry_date)
    if actual_entry_date is None or entry_price in (None, 0):
        return {
            "actual_entry_date": None,
            "entry_price": None,
            "exit_date": None,
            "exit_price": None,
            "trade_days_held": 0,
            "final_return": None,
            "max_gain_high": None,
            "max_gain_close": None,
            "max_drawdown_low": None,
            "peak_high_date": None,
            "peak_close_date": None,
            "trough_low_date": None,
            "giveback_from_high_peak": None,
            "days_to_high_peak": None,
            "first_hit_days": {},
        }

    period_dates = price_store.segment_dates(actual_entry_date, period_end)
    exit_date = None
    exit_price = None
    trade_days_held = 0
    max_high = None
    max_close = None
    min_low = None
    peak_high_date = None
    peak_close_date = None
    trough_low_date = None
    first_hit_days = {threshold: None for threshold in TAKE_PROFIT_THRESHOLDS}

    for idx, trade_date in enumerate(period_dates):
        bar = bar_map.get(code, {}).get(trade_date)
        if bar is None:
            continue
        close_price = bar["close"]
        high_price = bar["high"]
        low_price = bar["low"]
        if close_price not in (None, 0):
            exit_date = trade_date
            exit_price = close_price
            trade_days_held += 1
            if max_close is None or close_price > max_close:
                max_close = close_price
                peak_close_date = trade_date
        if high_price not in (None, 0):
            if max_high is None or high_price > max_high:
                max_high = high_price
                peak_high_date = trade_date
            for threshold in TAKE_PROFIT_THRESHOLDS:
                if first_hit_days[threshold] is None and high_price >= entry_price * (1 + threshold):
                    first_hit_days[threshold] = idx
        if low_price not in (None, 0):
            if min_low is None or low_price < min_low:
                min_low = low_price
                trough_low_date = trade_date

    final_return = None if exit_price in (None, 0) else exit_price / entry_price - 1
    max_gain_high = None if max_high in (None, 0) else max_high / entry_price - 1
    max_gain_close = None if max_close in (None, 0) else max_close / entry_price - 1
    max_drawdown_low = None if min_low in (None, 0) else min_low / entry_price - 1
    giveback = None
    if max_gain_high is not None and final_return is not None:
        giveback = max_gain_high - final_return
    days_to_high_peak = None
    if peak_high_date is not None:
        days_to_high_peak = period_dates.index(peak_high_date)

    return {
        "actual_entry_date": actual_entry_date,
        "entry_price": entry_price,
        "exit_date": exit_date,
        "exit_price": exit_price,
        "trade_days_held": trade_days_held,
        "final_return": final_return,
        "max_gain_high": max_gain_high,
        "max_gain_close": max_gain_close,
        "max_drawdown_low": max_drawdown_low,
        "peak_high_date": peak_high_date,
        "peak_close_date": peak_close_date,
        "trough_low_date": trough_low_date,
        "giveback_from_high_peak": giveback,
        "days_to_high_peak": days_to_high_peak,
        "first_hit_days": first_hit_days,
    }


def summarize_thresholds(rows: list[dict]) -> list[dict]:
    result = []
    usable = [row for row in rows if row["final_return"] is not None]
    total_count = len(usable)
    for threshold in TAKE_PROFIT_THRESHOLDS:
        hit_rows = [row for row in usable if row["first_hit_days"][threshold] is not None]
        approx_take_profit_returns = [
            threshold if row["first_hit_days"][threshold] is not None else row["final_return"]
            for row in usable
        ]
        result.append(
            {
                "threshold": threshold,
                "hit_count": len(hit_rows),
                "hit_rate": len(hit_rows) / total_count if total_count else None,
                "avg_days_to_hit": statistics.fmean(row["first_hit_days"][threshold] for row in hit_rows) if hit_rows else None,
                "avg_final_return_if_hit": statistics.fmean(row["final_return"] for row in hit_rows) if hit_rows else None,
                "avg_max_gain_if_hit": statistics.fmean(row["max_gain_high"] for row in hit_rows) if hit_rows else None,
                "avg_giveback_if_hit": statistics.fmean(row["giveback_from_high_peak"] for row in hit_rows) if hit_rows else None,
                "approx_avg_return_with_take_profit": statistics.fmean(approx_take_profit_returns) if approx_take_profit_returns else None,
            }
        )
    return result


def build_report(strategy_dir: Path, rows: list[dict], threshold_rows: list[dict]) -> str:
    usable = [row for row in rows if row["final_return"] is not None and row["max_gain_high"] is not None]
    biggest_giveback = sorted(
        usable,
        key=lambda row: row["giveback_from_high_peak"] if row["giveback_from_high_peak"] is not None else float("-inf"),
        reverse=True,
    )[:15]
    lines = [
        "# Holding Run-up Report",
        "",
        f"- Strategy dir: `{strategy_dir}`",
        f"- Holding count: {len(rows)}",
        f"- Usable holding count: {len(usable)}",
        "",
        "## Overall",
        "",
        f"- 平均最终收益：{format_pct(statistics.fmean(row['final_return'] for row in usable) if usable else None)}",
        f"- 平均区间最大涨幅(按最高价)：{format_pct(statistics.fmean(row['max_gain_high'] for row in usable) if usable else None)}",
        f"- 平均区间最大涨幅(按收盘价)：{format_pct(statistics.fmean(row['max_gain_close'] for row in usable if row['max_gain_close'] is not None) if usable else None)}",
        f"- 平均从最高点回吐：{format_pct(statistics.fmean(row['giveback_from_high_peak'] for row in usable if row['giveback_from_high_peak'] is not None) if usable else None)}",
        f"- 中位数从最高点回吐：{format_pct(statistics.median(row['giveback_from_high_peak'] for row in usable if row['giveback_from_high_peak'] is not None) if usable else None)}",
        f"- 最大涨幅 > 最终收益 的持仓占比：{format_pct(sum((row['giveback_from_high_peak'] or 0) > 0 for row in usable) / len(usable) if usable else None)}",
        "",
        "## Thresholds",
        "",
        "| Threshold | Hit Rate | Avg Days To Hit | Avg Final Return If Hit | Avg Max Gain If Hit | Avg Giveback If Hit | Approx Avg Return With TP |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in threshold_rows:
        lines.append(
            f"| {format_pct(row['threshold'])} | {format_pct(row['hit_rate'])} | {format_float(row['avg_days_to_hit'])} | "
            f"{format_pct(row['avg_final_return_if_hit'])} | {format_pct(row['avg_max_gain_if_hit'])} | "
            f"{format_pct(row['avg_giveback_if_hit'])} | {format_pct(row['approx_avg_return_with_take_profit'])} |"
        )

    lines.extend(
        [
            "",
            "## Biggest Giveback Holdings",
            "",
            "| Rebalance | Code | Name | Final Return | Max Gain High | Giveback | Days To Peak | Peak Date |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for row in biggest_giveback:
        lines.append(
            f"| {row['rebalance_date']} | {row['code']} | {row['name']} | {format_pct(row['final_return'])} | "
            f"{format_pct(row['max_gain_high'])} | {format_pct(row['giveback_from_high_peak'])} | "
            f"{format_float(row['days_to_high_peak'], 0)} | {row['peak_high_date']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    args = parse_args()
    strategy_dir = Path(args.strategy_dir)
    holdings_rows = read_csv(strategy_dir / args.holdings_file)
    selected_rows = read_csv(strategy_dir / args.selected_file)
    detail_rows = read_csv(strategy_dir / args.detail_file)
    selected_lookup = {(row["rebalance_date"], row["code"]): row for row in selected_rows}
    detail_lookup = {row["rebalance_date"]: row for row in detail_rows}

    module = load_backtest_module()
    price_store = module.build_price_store(args.price_db)

    codes = sorted({row["code"] for row in holdings_rows})
    start_date = min(row["actual_entry_date"] or row["exec_date"] for row in holdings_rows)
    end_date = max(row["period_end"] for row in holdings_rows)
    bar_map = load_adjusted_bar_map(module, price_store, codes, start_date, end_date)

    rows = []
    for holding in holdings_rows:
        rebalance_date = holding["rebalance_date"]
        code = holding["code"]
        selected = selected_lookup.get((rebalance_date, code), {})
        entry_date = holding.get("actual_entry_date") or holding.get("exec_date")
        if not entry_date:
            continue
        analysis = analyze_holding(bar_map, price_store, code, entry_date, holding["period_end"])
        row = {
            "rebalance_date": rebalance_date,
            "exec_date": holding.get("exec_date"),
            "period_end": holding["period_end"],
            "code": code,
            "name": selected.get("name"),
            "weight": parse_float(holding.get("weight")),
            "target_weight": parse_float(selected.get("target_weight")),
            "payout_ratio": parse_float(selected.get("payout_ratio")),
            "roe_latest": parse_float(selected.get("roe_latest")),
            "pe_ttm": parse_float(selected.get("pe_ttm")),
            "portfolio_period_return": parse_float(detail_lookup.get(rebalance_date, {}).get("period_return")),
            **analysis,
        }
        for threshold in TAKE_PROFIT_THRESHOLDS:
            row[f"hit_{int(threshold * 100)}pct"] = analysis["first_hit_days"][threshold] is not None
            row[f"days_to_hit_{int(threshold * 100)}pct"] = analysis["first_hit_days"][threshold]
        rows.append(row)

    rows.sort(
        key=lambda row: (
            row["rebalance_date"],
            -(row["giveback_from_high_peak"] if row["giveback_from_high_peak"] is not None else -999),
            row["code"],
        )
    )

    output_fields = [
        "rebalance_date",
        "exec_date",
        "period_end",
        "code",
        "name",
        "weight",
        "target_weight",
        "actual_entry_date",
        "entry_price",
        "exit_date",
        "exit_price",
        "trade_days_held",
        "final_return",
        "max_gain_high",
        "max_gain_close",
        "max_drawdown_low",
        "peak_high_date",
        "peak_close_date",
        "trough_low_date",
        "days_to_high_peak",
        "giveback_from_high_peak",
        "portfolio_period_return",
        "payout_ratio",
        "roe_latest",
        "pe_ttm",
    ] + [f"hit_{int(threshold * 100)}pct" for threshold in TAKE_PROFIT_THRESHOLDS] + [f"days_to_hit_{int(threshold * 100)}pct" for threshold in TAKE_PROFIT_THRESHOLDS]

    threshold_rows = summarize_thresholds(rows)
    threshold_fields = [
        "threshold",
        "hit_count",
        "hit_rate",
        "avg_days_to_hit",
        "avg_final_return_if_hit",
        "avg_max_gain_if_hit",
        "avg_giveback_if_hit",
        "approx_avg_return_with_take_profit",
    ]

    write_csv(strategy_dir / args.output_file, rows, output_fields)
    write_csv(strategy_dir / args.threshold_file, threshold_rows, threshold_fields)
    (strategy_dir / args.report_file).write_text(build_report(strategy_dir, rows, threshold_rows), encoding="utf-8")
    print(
        json.dumps(
            {
                "strategy_dir": str(strategy_dir),
                "holding_count": len(rows),
                "output_file": str(strategy_dir / args.output_file),
                "threshold_file": str(strategy_dir / args.threshold_file),
                "report_file": str(strategy_dir / args.report_file),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
