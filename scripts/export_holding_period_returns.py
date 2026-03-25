#!/usr/bin/env python3
import argparse
import csv
import importlib.util
import json
import statistics
from pathlib import Path


DEFAULT_STRATEGY_DIR = "results/quality_dividend_optimization_round1/hard_filter_t1"
DEFAULT_PRICE_DB = "market_data/market_data_merged.sqlite3"


def load_backtest_module():
    spec = importlib.util.spec_from_file_location("quality_dividend_backtest", "scripts/quality_dividend_backtest.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export holding-level returns for each rebalance period.")
    parser.add_argument("--strategy-dir", default=DEFAULT_STRATEGY_DIR)
    parser.add_argument("--price-db", default=DEFAULT_PRICE_DB)
    parser.add_argument("--detail-file", default="rebalance_detail.csv")
    parser.add_argument("--selected-file", default="selected_stocks.csv")
    parser.add_argument("--output-file", default="holding_period_returns.csv")
    parser.add_argument("--summary-file", default="holding_period_summary.csv")
    parser.add_argument("--review-file", default="holding_period_review.md")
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


def holding_return_for_period(module, price_store, code: str, exec_date: str, period_end: str) -> dict:
    dates = price_store.segment_dates(exec_date, period_end)
    series = price_store.load_price_map([code], exec_date, period_end).get(code, {})
    entry_date = None
    entry_price = None
    for trade_date in dates:
        if trade_date not in series:
            continue
        adj_open, adj_close = series[trade_date]
        candidate = adj_open if adj_open not in (None, 0) else adj_close
        if candidate in (None, 0):
            continue
        entry_date = trade_date
        entry_price = candidate
        break

    if entry_date is None or entry_price is None:
        return {
            "actual_entry_date": None,
            "entry_price": None,
            "exit_date": None,
            "exit_price": None,
            "holding_return": None,
            "trade_days_held": 0,
        }

    exit_date = None
    exit_price = None
    trade_days_held = 0
    for trade_date in dates:
        if trade_date < entry_date:
            continue
        if trade_date not in series:
            continue
        _, adj_close = series[trade_date]
        if adj_close is None:
            continue
        exit_date = trade_date
        exit_price = adj_close
        trade_days_held += 1

    holding_return = None if exit_price in (None, 0) else exit_price / entry_price - 1
    return {
        "actual_entry_date": entry_date,
        "entry_price": entry_price,
        "exit_date": exit_date,
        "exit_price": exit_price,
        "holding_return": holding_return,
        "trade_days_held": trade_days_held,
    }


def build_summary_rows(detail_rows: list[dict], holding_rows: list[dict]) -> list[dict]:
    by_period: dict[str, list[dict]] = {}
    for row in holding_rows:
        by_period.setdefault(row["rebalance_date"], []).append(row)

    summary_rows = []
    for detail in detail_rows:
        period_rows = by_period.get(detail["rebalance_date"], [])
        returns = [row["holding_return"] for row in period_rows if row["holding_return"] is not None]
        best_row = max(period_rows, key=lambda row: row["holding_return"] if row["holding_return"] is not None else float("-inf")) if period_rows else None
        worst_row = min(period_rows, key=lambda row: row["holding_return"] if row["holding_return"] is not None else float("inf")) if period_rows else None
        summary_rows.append(
            {
                "rebalance_date": detail["rebalance_date"],
                "exec_date": detail["exec_date"],
                "period_end": detail["period_end"],
                "selected_count": detail["selected_count"],
                "tradable_count": detail["tradable_count"],
                "portfolio_period_return": parse_float(detail["period_return"]),
                "avg_holding_return": statistics.fmean(returns) if returns else None,
                "median_holding_return": statistics.median(returns) if returns else None,
                "holding_win_rate": sum(value > 0 for value in returns) / len(returns) if returns else None,
                "best_code": None if best_row is None else best_row["code"],
                "best_name": None if best_row is None else best_row["name"],
                "best_return": None if best_row is None else best_row["holding_return"],
                "worst_code": None if worst_row is None else worst_row["code"],
                "worst_name": None if worst_row is None else worst_row["name"],
                "worst_return": None if worst_row is None else worst_row["holding_return"],
            }
        )
    return summary_rows


def build_review_markdown(strategy_dir: Path, summary_rows: list[dict], holding_rows: list[dict]) -> str:
    by_period: dict[str, list[dict]] = {}
    for row in holding_rows:
        by_period.setdefault(row["rebalance_date"], []).append(row)

    lines = [
        "# Holding Period Review",
        "",
        f"- Strategy dir: `{strategy_dir}`",
        f"- Period count: {len(summary_rows)}",
        "",
    ]
    for summary in summary_rows:
        rebalance_date = summary["rebalance_date"]
        rows = sorted(
            by_period.get(rebalance_date, []),
            key=lambda item: item["return_rank"] if item["return_rank"] is not None else 10**9,
        )
        lines.extend(
            [
                f"## {rebalance_date}",
                f"- Exec date: {summary['exec_date']}",
                f"- Period end: {summary['period_end']}",
                f"- Portfolio period return: {format_pct(summary['portfolio_period_return'])}",
                f"- Holdings win rate: {format_pct(summary['holding_win_rate'])}",
                f"- Best holding: {summary['best_code']} {summary['best_name']} {format_pct(summary['best_return'])}",
                f"- Worst holding: {summary['worst_code']} {summary['worst_name']} {format_pct(summary['worst_return'])}",
                "",
                "| Rank | Code | Name | Holding Return | Excess vs Portfolio | Payout | ROE | PE |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for row in rows:
            lines.append(
                f"| {row['return_rank']} | {row['code']} | {row['name']} | {format_pct(row['holding_return'])} | "
                f"{format_pct(row['excess_vs_portfolio'])} | {row['payout_ratio']} | {row['roe_latest']} | {row['pe_ttm']} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    args = parse_args()
    strategy_dir = Path(args.strategy_dir)
    output_file = strategy_dir / args.output_file
    summary_file = strategy_dir / args.summary_file
    review_file = strategy_dir / args.review_file

    detail_rows = read_csv(strategy_dir / args.detail_file)
    selected_rows = read_csv(strategy_dir / args.selected_file)
    selected_lookup = {(row["rebalance_date"], row["code"]): row for row in selected_rows}

    module = load_backtest_module()
    price_store = module.build_price_store(args.price_db)

    holding_rows = []
    for detail in detail_rows:
        rebalance_date = detail["rebalance_date"]
        exec_date = detail["exec_date"]
        period_end = detail["period_end"]
        tradable_count = int(detail["tradable_count"])
        portfolio_period_return = parse_float(detail["period_return"])

        period_codes = sorted(row["code"] for row in selected_rows if row["rebalance_date"] == rebalance_date)
        for code in period_codes:
            selected = selected_lookup[(rebalance_date, code)]
            price_info = holding_return_for_period(module, price_store, code, exec_date, period_end)
            holding_return = price_info["holding_return"]
            holding_rows.append(
                {
                    "rebalance_date": rebalance_date,
                    "exec_date": exec_date,
                    "period_end": period_end,
                    "code": code,
                    "name": selected["name"],
                    "actual_entry_date": price_info["actual_entry_date"],
                    "entry_price": price_info["entry_price"],
                    "exit_date": price_info["exit_date"],
                    "exit_price": price_info["exit_price"],
                    "trade_days_held": price_info["trade_days_held"],
                    "holding_return": holding_return,
                    "portfolio_period_return": portfolio_period_return,
                    "excess_vs_portfolio": None if holding_return is None or portfolio_period_return is None else holding_return - portfolio_period_return,
                    "equal_weight_contribution": None if holding_return is None or tradable_count <= 0 else holding_return / tradable_count,
                    "selected_count": int(detail["selected_count"]),
                    "tradable_count": tradable_count,
                    "selection_mode": detail.get("selection_mode"),
                    "payout_ratio": parse_float(selected["payout_ratio"]),
                    "roe_latest": parse_float(selected["roe_latest"]),
                    "roe_change": parse_float(selected["roe_change"]),
                    "roe_volatility": parse_float(selected["roe_volatility"]),
                    "price_volatility": parse_float(selected["price_volatility"]),
                    "revenue_growth": parse_float(selected["revenue_growth"]),
                    "eps_growth_latest": parse_float(selected["eps_growth_latest"]),
                    "eps_growth_change": parse_float(selected["eps_growth_change"]),
                    "np_growth_latest": parse_float(selected["np_growth_latest"]),
                    "np_growth_change": parse_float(selected["np_growth_change"]),
                    "pe_ttm": parse_float(selected["pe_ttm"]),
                    "selection_score": parse_float(selected.get("selection_score")),
                }
            )

    by_period: dict[str, list[dict]] = {}
    for row in holding_rows:
        by_period.setdefault(row["rebalance_date"], []).append(row)
    for rows in by_period.values():
        ranked = sorted(rows, key=lambda item: item["holding_return"] if item["holding_return"] is not None else float("-inf"), reverse=True)
        for idx, row in enumerate(ranked, start=1):
            row["return_rank"] = idx

    holding_rows.sort(key=lambda row: (row["rebalance_date"], row["return_rank"], row["code"]))
    summary_rows = build_summary_rows(detail_rows, holding_rows)

    holding_fields = [
        "rebalance_date",
        "exec_date",
        "period_end",
        "return_rank",
        "code",
        "name",
        "actual_entry_date",
        "entry_price",
        "exit_date",
        "exit_price",
        "trade_days_held",
        "holding_return",
        "portfolio_period_return",
        "excess_vs_portfolio",
        "equal_weight_contribution",
        "selected_count",
        "tradable_count",
        "selection_mode",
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
    ]
    summary_fields = [
        "rebalance_date",
        "exec_date",
        "period_end",
        "selected_count",
        "tradable_count",
        "portfolio_period_return",
        "avg_holding_return",
        "median_holding_return",
        "holding_win_rate",
        "best_code",
        "best_name",
        "best_return",
        "worst_code",
        "worst_name",
        "worst_return",
    ]

    write_csv(output_file, holding_rows, holding_fields)
    write_csv(summary_file, summary_rows, summary_fields)
    review_file.write_text(build_review_markdown(strategy_dir, summary_rows, holding_rows), encoding="utf-8")
    print(
        json.dumps(
            {
                "strategy_dir": str(strategy_dir),
                "holding_row_count": len(holding_rows),
                "summary_row_count": len(summary_rows),
                "output_file": str(output_file),
                "summary_file": str(summary_file),
                "review_file": str(review_file),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
