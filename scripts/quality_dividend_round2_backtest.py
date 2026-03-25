#!/usr/bin/env python3
import argparse
import importlib.util
import json
import sys
from pathlib import Path


DEFAULT_PRIMARY_DATA_DIR = "高质量股息数据_补列修复"
DEFAULT_FALLBACK_DATA_DIR = "高质量股息数据"
DEFAULT_PRICE_DB = "market_data/market_data_merged.sqlite3"
DEFAULT_OUTPUT_DIR = "results/quality_dividend_optimization_round2/core_top20"

ROUND2_STEP_NAMES = [
    "step1_payout_ratio_gt_30",
    "step2_dividend_yield_top_30pct_for_3_periods",
    "step3_revenue_growth_between_0_and_cap",
    "step4_eps_growth_proxy_between_0_and_cap",
    "step5_roe_change_between_bounds",
    "step6_roe_between_bounds",
    "step7_price_volatility_not_top_bucket",
    "step8_roe_volatility_not_top_bucket",
    "step9_scored_pool",
    "step10_top_n_selected",
]

ROUND2_SCORE_WEIGHTS = {
    "dividend_yield_avg3": 0.35,
    "payout_ratio": 0.30,
    "dividend_coverage": 0.15,
    "price_volatility_band": 0.10,
    "roe_volatility_band": 0.05,
    "pe_ttm": 0.05,
}

UNAVAILABLE_REQUESTED_FACTORS = [
    {
        "factor": "dividend_stability_3y",
        "reason": "current workbooks do not include 3-year per-share dividend history",
    },
    {
        "factor": "dividend_coverage_cashflow",
        "reason": "current workbooks and sqlite price databases do not include operating cash flow, cash dividend, or FCF fields",
    },
]


def load_base_module():
    script_path = Path(__file__).with_name("quality_dividend_backtest.py")
    spec = importlib.util.spec_from_file_location("quality_dividend_backtest_base", script_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BASE = load_base_module()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run round-2 optimization logic for the quality dividend strategy.")
    parser.add_argument("--primary-data-dir", default=DEFAULT_PRIMARY_DATA_DIR)
    parser.add_argument("--fallback-data-dir", default=DEFAULT_FALLBACK_DATA_DIR)
    parser.add_argument("--price-db", default=DEFAULT_PRICE_DB)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument("--top-n", type=int, default=20)
    parser.add_argument("--payout-min", type=float, default=30.0)
    parser.add_argument("--revenue-growth-min", type=float, default=0.0)
    parser.add_argument("--revenue-growth-cap", type=float, default=25.0)
    parser.add_argument("--eps-growth-min", type=float, default=0.0)
    parser.add_argument("--eps-growth-cap", type=float, default=80.0)
    parser.add_argument("--roe-min", type=float, default=8.0)
    parser.add_argument("--roe-max", type=float, default=20.0)
    parser.add_argument("--roe-change-min", type=float, default=-0.05)
    parser.add_argument("--roe-change-max", type=float, default=0.15)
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


def percentile_rank(value: float | None, universe: list[float | None]) -> float | None:
    if value is None:
        return None
    clean = sorted(item for item in universe if item is not None)
    if not clean:
        return None
    if len(clean) == 1:
        return 0.5
    return 1.0 - BASE.percentile_score(value, clean, higher_is_better=False)


def band_percentile_score(
    value: float | None,
    universe: list[float | None],
    target_quantile: float,
    half_width: float,
) -> float | None:
    rank = percentile_rank(value, universe)
    if rank is None:
        return None
    if half_width <= 0:
        return None
    distance = abs(rank - target_quantile)
    if distance >= half_width:
        return 0.0
    return 1.0 - distance / half_width


def score_round2_row(row: dict, universes: dict[str, list[float | None]], args: argparse.Namespace) -> tuple[float | None, dict[str, float | None]]:
    components = {
        "dividend_yield_avg3": BASE.percentile_score(
            row["dividend_yield_avg3"],
            universes["dividend_yield_avg3"],
            higher_is_better=True,
        ),
        "payout_ratio": BASE.percentile_score(
            row["payout_ratio"],
            universes["payout_ratio"],
            higher_is_better=True,
        ),
        "dividend_coverage": None,
        "price_volatility_band": band_percentile_score(
            row["price_volatility"],
            universes["price_volatility"],
            args.vol_score_target_quantile,
            args.vol_score_half_width,
        ),
        "roe_volatility_band": band_percentile_score(
            row["roe_volatility"],
            universes["roe_volatility"],
            args.vol_score_target_quantile,
            args.vol_score_half_width,
        ),
        "pe_ttm": BASE.percentile_score(
            row["pe_ttm"],
            universes["pe_ttm"],
            higher_is_better=False,
        ),
    }
    total = 0.0
    weight_sum = 0.0
    for key, weight in ROUND2_SCORE_WEIGHTS.items():
        score = components.get(key)
        if score is None:
            continue
        total += score * weight
        weight_sum += weight
    if weight_sum == 0:
        return None, components
    return total / weight_sum, components


def apply_round2_selection(records: list[dict], args: argparse.Namespace) -> tuple[list[dict], list[dict], dict]:
    step1 = [row for row in records if row["payout_ratio"] is not None and row["payout_ratio"] > args.payout_min]

    dividend_thresholds = []
    for idx in range(3):
        dividend_thresholds.append(
            BASE.quantile([row["dividend_yields"][idx] for row in step1 if len(row["dividend_yields"]) > idx], 0.7)
        )
    price_vol_threshold = BASE.quantile([row["price_volatility"] for row in step1], args.price_vol_exclude_quantile)
    roe_vol_threshold = BASE.quantile([row["roe_volatility"] for row in step1], args.roe_vol_exclude_quantile)

    steps = []
    current = step1
    steps.append({"step": ROUND2_STEP_NAMES[0], "count": len(current)})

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
    steps.append({"step": ROUND2_STEP_NAMES[1], "count": len(current)})

    current = [
        row for row in current
        if row["revenue_growth"] is not None
        and row["revenue_growth"] > args.revenue_growth_min
        and row["revenue_growth"] <= args.revenue_growth_cap
    ]
    steps.append({"step": ROUND2_STEP_NAMES[2], "count": len(current)})

    current = [
        row for row in current
        if row["eps_growth_latest"] is not None
        and row["eps_growth_latest"] >= args.eps_growth_min
        and row["eps_growth_latest"] <= args.eps_growth_cap
    ]
    steps.append({"step": ROUND2_STEP_NAMES[3], "count": len(current)})

    current = [
        row for row in current
        if row["roe_change"] is not None
        and row["roe_change"] >= args.roe_change_min
        and row["roe_change"] <= args.roe_change_max
    ]
    steps.append({"step": ROUND2_STEP_NAMES[4], "count": len(current)})

    current = [
        row for row in current
        if row["roe_latest"] is not None
        and row["roe_latest"] >= args.roe_min
        and row["roe_latest"] <= args.roe_max
    ]
    steps.append({"step": ROUND2_STEP_NAMES[5], "count": len(current)})

    current = [
        row for row in current
        if row["price_volatility"] is not None
        and price_vol_threshold is not None
        and row["price_volatility"] <= price_vol_threshold
    ]
    steps.append({"step": ROUND2_STEP_NAMES[6], "count": len(current)})

    current = [
        row for row in current
        if row["roe_volatility"] is not None
        and roe_vol_threshold is not None
        and row["roe_volatility"] <= roe_vol_threshold
    ]
    steps.append({"step": ROUND2_STEP_NAMES[7], "count": len(current)})

    universes = {
        "dividend_yield_avg3": [row["dividend_yield_avg3"] for row in step1],
        "payout_ratio": [row["payout_ratio"] for row in step1],
        "price_volatility": [row["price_volatility"] for row in step1],
        "roe_volatility": [row["roe_volatility"] for row in step1],
        "pe_ttm": [row["pe_ttm"] for row in step1],
    }

    scored = []
    for row in current:
        selection_score, components = score_round2_row(row, universes, args)
        if selection_score is None:
            continue
        scored.append({**row, "selection_score": selection_score, "score_components": components})
    steps.append({"step": ROUND2_STEP_NAMES[8], "count": len(scored)})

    selected = sorted(
        scored,
        key=lambda item: (
            item["selection_score"],
            item["dividend_yield_avg3"] if item["dividend_yield_avg3"] is not None else float("-inf"),
            item["payout_ratio"] if item["payout_ratio"] is not None else float("-inf"),
            -(item["pe_ttm"] if item["pe_ttm"] is not None else float("inf")),
        ),
        reverse=True,
    )[: args.top_n]
    steps.append({"step": ROUND2_STEP_NAMES[9], "count": len(selected)})

    thresholds = {
        "dividend_yield_q70": dividend_thresholds,
        "price_vol_exclude_threshold": price_vol_threshold,
        "roe_vol_exclude_threshold": roe_vol_threshold,
        "score_weights_requested": ROUND2_SCORE_WEIGHTS,
        "score_weights_available": {
            key: value
            for key, value in ROUND2_SCORE_WEIGHTS.items()
            if key != "dividend_coverage"
        },
        "unavailable_requested_factors": UNAVAILABLE_REQUESTED_FACTORS,
        "implemented_profit_growth_proxy": "eps_growth_latest is used as the available proxy for 扣非净利润增速",
    }
    return selected, steps, thresholds


def select_stocks_for_period(stem: str, primary_dir: Path, fallback_dir: Path | None, args: argparse.Namespace) -> dict:
    choice = BASE.choose_workbook(stem, primary_dir, fallback_dir)
    rows = BASE.dense_rows_from_xlsx(choice.path)
    metas = BASE.build_column_meta(rows[0], stem)
    records, diagnostics = BASE.make_records(rows, metas, stem)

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

    selected, steps, thresholds = apply_round2_selection(records, args)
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
        "selection_mode": "round2_score_top_n",
    }


def write_data_gap_report(path: Path) -> None:
    lines = [
        "# Round 2 Data Gap Report",
        "",
        "## Implemented With Current Data",
        "- `去年分红比例 > 30%`",
        "- `三期股息率都在前 30%`",
        "- `营收增速 > 0` 且上限截尾",
        "- `扣非 EPS 同比增速` 作为当前可用的 `扣非净利润增速` 代理",
        "- `ROE(TTM)` 区间约束",
        "- `ROE 环比变化率` 区间约束",
        "- `price_volatility` / `roe_volatility` 只剔除最高波动一档",
        "- 分红、波动率、估值排序打分",
        "",
        "## Missing From Current Data",
    ]
    for item in UNAVAILABLE_REQUESTED_FACTORS:
        lines.append(f"- `{item['factor']}`: {item['reason']}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_backtest(args: argparse.Namespace) -> dict:
    primary_dir = Path(args.primary_data_dir)
    fallback_dir = Path(args.fallback_data_dir) if args.fallback_data_dir else None
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    rebalance_dates = BASE.build_rebalance_dates(primary_dir, fallback_dir, args.start_date, args.end_date)
    selections = [select_stocks_for_period(stem, primary_dir, fallback_dir, args) for stem in rebalance_dates]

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
                    "dividend_yield_latest": row["dividend_yields"][0] if row["dividend_yields"] else None,
                    "dividend_yield_avg3": row["dividend_yield_avg3"],
                    "roe_latest": row["roe_latest"],
                    "roe_change": row["roe_change"],
                    "roe_volatility": row["roe_volatility"],
                    "price_volatility": row["price_volatility"],
                    "revenue_growth": row["revenue_growth"],
                    "eps_growth_latest": row["eps_growth_latest"],
                    "pe_ttm": row["pe_ttm"],
                    "selection_score": row.get("selection_score"),
                    "score_dividend_yield_avg3": row.get("score_components", {}).get("dividend_yield_avg3"),
                    "score_payout_ratio": row.get("score_components", {}).get("payout_ratio"),
                    "score_dividend_coverage": row.get("score_components", {}).get("dividend_coverage"),
                    "score_price_volatility_band": row.get("score_components", {}).get("price_volatility_band"),
                    "score_roe_volatility_band": row.get("score_components", {}).get("roe_volatility_band"),
                    "score_pe_ttm": row.get("score_components", {}).get("pe_ttm"),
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
                "avg_selection_score": BASE.mean_ignore_none([row.get("selection_score") for row in selection["selected"]]),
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

    metrics = BASE.compute_metrics(portfolio_rows)
    yearly_returns = BASE.compute_yearly_returns(portfolio_rows)

    BASE.write_csv(output_dir / "portfolio_nav.csv", portfolio_rows, ["trade_date", "nav", "daily_return"])
    BASE.write_csv(output_dir / "holdings.csv", holdings_rows, ["rebalance_date", "exec_date", "period_end", "code"])
    BASE.write_csv(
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
    BASE.write_csv(
        output_dir / "selected_stocks.csv",
        selected_rows,
        [
            "rebalance_date",
            "code",
            "name",
            "payout_ratio",
            "dividend_yield_latest",
            "dividend_yield_avg3",
            "roe_latest",
            "roe_change",
            "roe_volatility",
            "price_volatility",
            "revenue_growth",
            "eps_growth_latest",
            "pe_ttm",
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
    write_data_gap_report(output_dir / "data_gap_report.md")

    summary = {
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
            "top_n": args.top_n,
            "payout_min": args.payout_min,
            "revenue_growth_min": args.revenue_growth_min,
            "revenue_growth_cap": args.revenue_growth_cap,
            "eps_growth_min": args.eps_growth_min,
            "eps_growth_cap": args.eps_growth_cap,
            "roe_min": args.roe_min,
            "roe_max": args.roe_max,
            "roe_change_min": args.roe_change_min,
            "roe_change_max": args.roe_change_max,
            "price_vol_exclude_quantile": args.price_vol_exclude_quantile,
            "roe_vol_exclude_quantile": args.roe_vol_exclude_quantile,
            "vol_score_target_quantile": args.vol_score_target_quantile,
            "vol_score_half_width": args.vol_score_half_width,
            "execution_lag_days": args.execution_lag_days,
            "buy_cost_bps": args.buy_cost_bps,
            "sell_cost_bps": args.sell_cost_bps,
            "entry_slippage_bps": args.entry_slippage_bps,
            "exit_slippage_bps": args.exit_slippage_bps,
            "primary_data_dir": args.primary_data_dir,
            "fallback_data_dir": args.fallback_data_dir,
        },
        "unavailable_requested_factors": UNAVAILABLE_REQUESTED_FACTORS,
        "implemented_profit_growth_proxy": "eps_growth_latest is used as the available proxy for 扣非净利润增速",
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "metrics": metrics,
        "yearly_returns": yearly_returns,
        "selections": selections,
        "portfolio_rows": portfolio_rows,
        "selected_rows": selected_rows,
        "rebalance_rows": rebalance_rows,
        "summary": summary,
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
