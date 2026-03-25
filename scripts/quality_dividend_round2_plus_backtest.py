#!/usr/bin/env python3
import argparse
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path


DEFAULT_OUTPUT_DIR = "results/quality_dividend_optimization_round2_plus/cov100_top25"
DEFAULT_SUPPLEMENT_WORKBOOK = "高质量股息数据/优化补充数据.xlsx"

STEP_NAMES = [
    "step1_payout_ratio_gt_30",
    "step2_dividend_yield_top_30pct_for_3_periods",
    "step3_revenue_growth_between_0_and_cap",
    "step4_eps_growth_proxy_between_0_and_cap",
    "step5_roe_change_between_bounds",
    "step6_roe_between_bounds",
    "step7_dividend_stability_pass",
    "step8_dividend_coverage_gt_min",
    "step9_price_volatility_not_top_bucket",
    "step10_roe_volatility_not_top_bucket",
    "step11_scored_pool",
    "step12_top_n_selected",
]

SCORE_WEIGHTS = {
    "dividend_yield_avg3": 0.35,
    "payout_ratio": 0.30,
    "dividend_coverage": 0.15,
    "price_volatility_band": 0.10,
    "roe_volatility_band": 0.05,
    "pe_ttm": 0.05,
}


def load_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BASE = load_module(Path(__file__).with_name("quality_dividend_backtest.py"), "quality_dividend_backtest_base")
ROUND2 = load_module(Path(__file__).with_name("quality_dividend_round2_backtest.py"), "quality_dividend_round2_backtest_base")


@dataclass
class SupplementStore:
    records: dict[str, dict[str, dict[int, float | None]]]
    available_years: list[int]

    def get(self, code: str, group: str, year: int) -> float | None:
        return self.records.get(code, {}).get(group, {}).get(year)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run round-2-plus optimization with supplementary dividend sustainability data.")
    parser.add_argument("--primary-data-dir", default="高质量股息数据_补列修复")
    parser.add_argument("--fallback-data-dir", default="高质量股息数据")
    parser.add_argument("--supplement-workbook", default=DEFAULT_SUPPLEMENT_WORKBOOK)
    parser.add_argument("--price-db", default="market_data/market_data_merged.sqlite3")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument("--top-n", type=int, default=25)
    parser.add_argument("--payout-min", type=float, default=30.0)
    parser.add_argument("--revenue-growth-min", type=float, default=0.0)
    parser.add_argument("--revenue-growth-cap", type=float, default=25.0)
    parser.add_argument("--eps-growth-min", type=float, default=0.0)
    parser.add_argument("--eps-growth-cap", type=float, default=80.0)
    parser.add_argument("--roe-min", type=float, default=8.0)
    parser.add_argument("--roe-max", type=float, default=20.0)
    parser.add_argument("--roe-change-min", type=float, default=-0.05)
    parser.add_argument("--roe-change-max", type=float, default=0.15)
    parser.add_argument("--coverage-min", type=float, default=1.0)
    parser.add_argument("--dividend-drawdown-max", type=float, default=0.05)
    parser.add_argument("--price-vol-exclude-quantile", type=float, default=0.8)
    parser.add_argument("--roe-vol-exclude-quantile", type=float, default=0.8)
    parser.add_argument("--vol-score-target-quantile", type=float, default=0.35)
    parser.add_argument("--vol-score-half-width", type=float, default=0.35)
    parser.add_argument("--execution-lag-days", type=int, default=1)
    parser.add_argument("--buy-cost-bps", type=float, default=0.0)
    parser.add_argument("--sell-cost-bps", type=float, default=0.0)
    parser.add_argument("--entry-slippage-bps", type=float, default=0.0)
    parser.add_argument("--exit-slippage-bps", type=float, default=0.0)
    return parser.parse_args()


def parse_year(header: str) -> int | None:
    match = re.search(r"\[报告期\]\s*(20\d{2})年报", header)
    if not match:
        return None
    return int(match.group(1))


def load_supplement_store(path: Path) -> SupplementStore:
    rows = BASE.dense_rows_from_xlsx(path)
    headers = rows[0]
    groups: dict[int, tuple[str, int]] = {}
    for idx, header in enumerate(headers):
        year = parse_year(header)
        if year is None:
            continue
        if "每股股利" in header:
            groups[idx] = ("dividend_per_share", year)
        elif "经营活动产生的现金流量净额" in header:
            groups[idx] = ("operating_cashflow", year)
        elif "现金分红总额" in header:
            groups[idx] = ("cash_dividend_total", year)
        elif "扣除非经常性损益后的基本每股收益" in header and "同比增长率" in header:
            groups[idx] = ("eps_growth_annual", year)

    records: dict[str, dict[str, dict[int, float | None]]] = {}
    years = set()
    for row in rows[1:]:
        code = row[0].strip() if len(row) > 0 else ""
        if not code:
            continue
        item = records.setdefault(code, {})
        for idx, (group, year) in groups.items():
            if idx >= len(row):
                continue
            item.setdefault(group, {})[year] = BASE.parse_float(row[idx])
            years.add(year)
    return SupplementStore(records=records, available_years=sorted(years))


def compute_dividend_drawdown(values: list[float]) -> float | None:
    if not values:
        return None
    running_max = values[0]
    max_drawdown = 0.0
    for value in values:
        running_max = max(running_max, value)
        max_drawdown = min(max_drawdown, value / running_max - 1)
    return abs(max_drawdown)


def enrich_records(records: list[dict], rebalance_date: str, supplement: SupplementStore) -> list[dict]:
    annual_year = int(rebalance_date[:4]) - 1
    dividend_years = [annual_year - 2, annual_year - 1, annual_year]
    enriched = []
    for row in records:
        code = row["code"]
        dividend_series = [supplement.get(code, "dividend_per_share", year) for year in dividend_years]
        operating_cashflow = supplement.get(code, "operating_cashflow", annual_year)
        cash_dividend_total = supplement.get(code, "cash_dividend_total", annual_year)
        dividend_coverage = None
        if operating_cashflow is not None and cash_dividend_total is not None and cash_dividend_total > 0:
            dividend_coverage = operating_cashflow / cash_dividend_total

        non_decreasing = (
            len(dividend_series) == 3
            and all(value is not None for value in dividend_series)
            and dividend_series[1] >= dividend_series[0]
            and dividend_series[2] >= dividend_series[1]
        )
        drawdown = None
        if all(value is not None for value in dividend_series):
            drawdown = compute_dividend_drawdown([value for value in dividend_series if value is not None])

        enriched.append(
            {
                **row,
                "supplement_annual_year": annual_year,
                "dividend_per_share_y1": dividend_series[0],
                "dividend_per_share_y2": dividend_series[1],
                "dividend_per_share_y3": dividend_series[2],
                "dividend_stability_non_decreasing": non_decreasing,
                "dividend_stability_drawdown": drawdown,
                "operating_cashflow": operating_cashflow,
                "cash_dividend_total": cash_dividend_total,
                "dividend_coverage": dividend_coverage,
            }
        )
    return enriched


def score_row(row: dict, universes: dict[str, list[float | None]], args: argparse.Namespace) -> tuple[float | None, dict[str, float | None]]:
    components = {
        "dividend_yield_avg3": BASE.percentile_score(row["dividend_yield_avg3"], universes["dividend_yield_avg3"], higher_is_better=True),
        "payout_ratio": BASE.percentile_score(row["payout_ratio"], universes["payout_ratio"], higher_is_better=True),
        "dividend_coverage": BASE.percentile_score(row["dividend_coverage"], universes["dividend_coverage"], higher_is_better=True),
        "price_volatility_band": ROUND2.band_percentile_score(
            row["price_volatility"],
            universes["price_volatility"],
            args.vol_score_target_quantile,
            args.vol_score_half_width,
        ),
        "roe_volatility_band": ROUND2.band_percentile_score(
            row["roe_volatility"],
            universes["roe_volatility"],
            args.vol_score_target_quantile,
            args.vol_score_half_width,
        ),
        "pe_ttm": BASE.percentile_score(row["pe_ttm"], universes["pe_ttm"], higher_is_better=False),
    }
    total = 0.0
    weight_sum = 0.0
    for key, weight in SCORE_WEIGHTS.items():
        score = components.get(key)
        if score is None:
            continue
        total += score * weight
        weight_sum += weight
    if weight_sum == 0:
        return None, components
    return total / weight_sum, components


def apply_selection(records: list[dict], args: argparse.Namespace) -> tuple[list[dict], list[dict], dict]:
    step1 = [row for row in records if row["payout_ratio"] is not None and row["payout_ratio"] > args.payout_min]
    dividend_thresholds = [
        BASE.quantile([row["dividend_yields"][idx] for row in step1 if len(row["dividend_yields"]) > idx], 0.7)
        for idx in range(3)
    ]
    price_vol_threshold = BASE.quantile([row["price_volatility"] for row in step1], args.price_vol_exclude_quantile)
    roe_vol_threshold = BASE.quantile([row["roe_volatility"] for row in step1], args.roe_vol_exclude_quantile)
    steps = []

    current = step1
    steps.append({"step": STEP_NAMES[0], "count": len(current)})
    current = [
        row for row in current
        if len(row["dividend_yields"]) >= 3
        and all(
            row["dividend_yields"][idx] is not None
            and dividend_thresholds[idx] is not None
            and row["dividend_yields"][idx] >= dividend_thresholds[idx]
            for idx in range(3)
        )
    ]
    steps.append({"step": STEP_NAMES[1], "count": len(current)})

    current = [
        row for row in current
        if row["revenue_growth"] is not None
        and row["revenue_growth"] > args.revenue_growth_min
        and row["revenue_growth"] <= args.revenue_growth_cap
    ]
    steps.append({"step": STEP_NAMES[2], "count": len(current)})

    current = [
        row for row in current
        if row["eps_growth_latest"] is not None
        and row["eps_growth_latest"] >= args.eps_growth_min
        and row["eps_growth_latest"] <= args.eps_growth_cap
    ]
    steps.append({"step": STEP_NAMES[3], "count": len(current)})

    current = [
        row for row in current
        if row["roe_change"] is not None
        and args.roe_change_min <= row["roe_change"] <= args.roe_change_max
    ]
    steps.append({"step": STEP_NAMES[4], "count": len(current)})

    current = [
        row for row in current
        if row["roe_latest"] is not None
        and args.roe_min <= row["roe_latest"] <= args.roe_max
    ]
    steps.append({"step": STEP_NAMES[5], "count": len(current)})

    current = [
        row for row in current
        if row["dividend_stability_non_decreasing"]
        or (
            row["dividend_stability_drawdown"] is not None
            and row["dividend_stability_drawdown"] <= args.dividend_drawdown_max
        )
    ]
    steps.append({"step": STEP_NAMES[6], "count": len(current)})

    current = [
        row for row in current
        if row["dividend_coverage"] is not None and row["dividend_coverage"] > args.coverage_min
    ]
    steps.append({"step": STEP_NAMES[7], "count": len(current)})

    current = [
        row for row in current
        if row["price_volatility"] is not None
        and price_vol_threshold is not None
        and row["price_volatility"] <= price_vol_threshold
    ]
    steps.append({"step": STEP_NAMES[8], "count": len(current)})

    current = [
        row for row in current
        if row["roe_volatility"] is not None
        and roe_vol_threshold is not None
        and row["roe_volatility"] <= roe_vol_threshold
    ]
    steps.append({"step": STEP_NAMES[9], "count": len(current)})

    universes = {
        "dividend_yield_avg3": [row["dividend_yield_avg3"] for row in step1],
        "payout_ratio": [row["payout_ratio"] for row in step1],
        "dividend_coverage": [row["dividend_coverage"] for row in step1],
        "price_volatility": [row["price_volatility"] for row in step1],
        "roe_volatility": [row["roe_volatility"] for row in step1],
        "pe_ttm": [row["pe_ttm"] for row in step1],
    }
    scored = []
    for row in current:
        selection_score, components = score_row(row, universes, args)
        if selection_score is None:
            continue
        scored.append({**row, "selection_score": selection_score, "score_components": components})
    steps.append({"step": STEP_NAMES[10], "count": len(scored)})

    selected = sorted(
        scored,
        key=lambda item: (
            item["selection_score"],
            item["dividend_coverage"] if item["dividend_coverage"] is not None else float("-inf"),
            item["dividend_yield_avg3"] if item["dividend_yield_avg3"] is not None else float("-inf"),
            item["payout_ratio"] if item["payout_ratio"] is not None else float("-inf"),
        ),
        reverse=True,
    )[: args.top_n]
    steps.append({"step": STEP_NAMES[11], "count": len(selected)})

    thresholds = {
        "dividend_yield_q70": dividend_thresholds,
        "coverage_min": args.coverage_min,
        "dividend_drawdown_max": args.dividend_drawdown_max,
        "price_vol_exclude_threshold": price_vol_threshold,
        "roe_vol_exclude_threshold": roe_vol_threshold,
        "score_weights": SCORE_WEIGHTS,
        "implemented_profit_growth_proxy": "eps_growth_latest is still used as the available proxy for 扣非净利润增速",
        "supplement_workbook": args.supplement_workbook,
    }
    return selected, steps, thresholds


def select_stocks_for_period(
    stem: str,
    primary_dir: Path,
    fallback_dir: Path | None,
    supplement: SupplementStore,
    args: argparse.Namespace,
) -> dict:
    choice = BASE.choose_workbook(stem, primary_dir, fallback_dir)
    rows = BASE.dense_rows_from_xlsx(choice.path)
    metas = BASE.build_column_meta(rows[0], stem)
    records, diagnostics = BASE.make_records(rows, metas, stem)
    records = enrich_records(records, stem, supplement)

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
    if diagnostics["revenue_match"] < 1:
        invalid_reasons.append("missing_revenue_growth_for_latest_eps_period")
    if args.top_n <= 0:
        invalid_reasons.append("invalid_top_n")

    selected, steps, thresholds = apply_selection(records, args)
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
        "selection_mode": "round2_plus_score_top_n",
    }


def write_data_note(path: Path, args: argparse.Namespace) -> None:
    lines = [
        "# Round 2 Plus Data Note",
        "",
        "## Supplement Fields In Use",
        "- `每股股利（税前）`: 用于 3 年股利稳定性",
        "- `经营活动产生的现金流量净额`: 用于红利覆盖率分子",
        "- `现金分红总额`: 用于红利覆盖率分母",
        "",
        "## Still Using Proxy",
        "- `扣非净利润增速`: 当前仍用 `扣非 EPS 同比增速` 代理，因为补充表里没有真实的扣非净利润同比字段",
        "",
        "## Settings",
        f"- Coverage min: {args.coverage_min}",
        f"- Dividend drawdown max: {args.dividend_drawdown_max:.2%}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_backtest(args: argparse.Namespace) -> dict:
    primary_dir = Path(args.primary_data_dir)
    fallback_dir = Path(args.fallback_data_dir) if args.fallback_data_dir else None
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    supplement = load_supplement_store(Path(args.supplement_workbook))

    rebalance_dates = BASE.build_rebalance_dates(primary_dir, fallback_dir, args.start_date, args.end_date)
    selections = [select_stocks_for_period(stem, primary_dir, fallback_dir, supplement, args) for stem in rebalance_dates]

    price_store = BASE.build_price_store(args.price_db)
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
                    "dividend_yield_avg3": row["dividend_yield_avg3"],
                    "roe_latest": row["roe_latest"],
                    "roe_change": row["roe_change"],
                    "roe_volatility": row["roe_volatility"],
                    "price_volatility": row["price_volatility"],
                    "revenue_growth": row["revenue_growth"],
                    "eps_growth_latest": row["eps_growth_latest"],
                    "pe_ttm": row["pe_ttm"],
                    "dividend_per_share_y1": row["dividend_per_share_y1"],
                    "dividend_per_share_y2": row["dividend_per_share_y2"],
                    "dividend_per_share_y3": row["dividend_per_share_y3"],
                    "dividend_stability_drawdown": row["dividend_stability_drawdown"],
                    "operating_cashflow": row["operating_cashflow"],
                    "cash_dividend_total": row["cash_dividend_total"],
                    "dividend_coverage": row["dividend_coverage"],
                    "selection_score": row["selection_score"],
                    "score_dividend_yield_avg3": row["score_components"].get("dividend_yield_avg3"),
                    "score_payout_ratio": row["score_components"].get("payout_ratio"),
                    "score_dividend_coverage": row["score_components"].get("dividend_coverage"),
                    "score_price_volatility_band": row["score_components"].get("price_volatility_band"),
                    "score_roe_volatility_band": row["score_components"].get("roe_volatility_band"),
                    "score_pe_ttm": row["score_components"].get("pe_ttm"),
                }
            )

        nav_rows, current_capital, held_codes = BASE.simulate_period(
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
                "avg_selection_score": BASE.mean_ignore_none([row["selection_score"] for row in selection["selected"]]),
                "source_file": selection["source_file"],
            }
        )
        if portfolio_rows and nav_rows:
            nav_rows = nav_rows[1:]
        portfolio_rows.extend(nav_rows)
        for code in held_codes:
            holdings_rows.append({"rebalance_date": selection["rebalance_date"], "exec_date": exec_date, "period_end": period_end, "code": code})

    metrics = BASE.compute_metrics(portfolio_rows)
    yearly_returns = BASE.compute_yearly_returns(portfolio_rows)
    BASE.write_csv(output_dir / "portfolio_nav.csv", portfolio_rows, ["trade_date", "nav", "daily_return"])
    BASE.write_csv(output_dir / "holdings.csv", holdings_rows, ["rebalance_date", "exec_date", "period_end", "code"])
    BASE.write_csv(
        output_dir / "rebalance_detail.csv",
        rebalance_rows,
        ["rebalance_date", "exec_date", "period_end", "selected_count", "tradable_count", "period_return", "selection_mode", "avg_selection_score", "source_file"],
    )
    BASE.write_csv(
        output_dir / "selected_stocks.csv",
        selected_rows,
        [
            "rebalance_date",
            "code",
            "name",
            "payout_ratio",
            "dividend_yield_avg3",
            "roe_latest",
            "roe_change",
            "roe_volatility",
            "price_volatility",
            "revenue_growth",
            "eps_growth_latest",
            "pe_ttm",
            "dividend_per_share_y1",
            "dividend_per_share_y2",
            "dividend_per_share_y3",
            "dividend_stability_drawdown",
            "operating_cashflow",
            "cash_dividend_total",
            "dividend_coverage",
            "selection_score",
            "score_dividend_yield_avg3",
            "score_payout_ratio",
            "score_dividend_coverage",
            "score_price_volatility_band",
            "score_roe_volatility_band",
            "score_pe_ttm",
        ],
    )
    selection_summary_rows, selection_fields = BASE.flatten_selection_summaries(selections)
    BASE.write_csv(output_dir / "selection_summary.csv", selection_summary_rows, selection_fields)
    BASE.write_csv(output_dir / "yearly_breakdown.csv", yearly_returns, ["year", "return"])
    BASE.write_diagnostic_files(output_dir, selections, rebalance_rows, holdings_rows, metrics)
    write_data_note(output_dir / "data_note.md", args)

    summary = {
        "metrics": metrics,
        "yearly_returns": yearly_returns,
        "rebalance_count": len(selections),
        "executed_rebalance_count": len(executed_rebalance_dates),
        "settings": {
            "top_n": args.top_n,
            "coverage_min": args.coverage_min,
            "dividend_drawdown_max": args.dividend_drawdown_max,
            "supplement_workbook": args.supplement_workbook,
            "revenue_growth_cap": args.revenue_growth_cap,
            "eps_growth_cap": args.eps_growth_cap,
            "roe_min": args.roe_min,
            "roe_max": args.roe_max,
            "roe_change_min": args.roe_change_min,
            "roe_change_max": args.roe_change_max,
        },
        "profit_growth_note": "eps_growth_latest is still used as the available proxy for 扣非净利润增速",
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "metrics": metrics,
        "yearly_returns": yearly_returns,
        "selections": selections,
        "portfolio_rows": portfolio_rows,
        "selected_rows": selected_rows,
        "rebalance_rows": rebalance_rows,
    }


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
