#!/usr/bin/env python3
import argparse
import bisect
import importlib.util
import json
import statistics
import sys
from pathlib import Path


DEFAULT_OUTPUT_DIR = "results/quality_dividend_optimization_round3/soft_buffer_base"


def load_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BASE = load_module(Path(__file__).with_name("quality_dividend_backtest.py"), "quality_dividend_backtest_round3_base")
ROUND2 = load_module(Path(__file__).with_name("quality_dividend_round2_backtest.py"), "quality_dividend_round2_round3_base")
ROUND2P = load_module(Path(__file__).with_name("quality_dividend_round2_plus_backtest.py"), "quality_dividend_round2_plus_round3_base")


STEP_NAMES = [
    "step1_payout_ratio_gt_30",
    "step2_dividend_yield_top_30pct_for_3_periods",
    "step3_revenue_growth_between_0_and_cap",
    "step4_eps_growth_proxy_between_0_and_cap",
    "step5_roe_change_between_bounds",
    "step6_roe_between_bounds",
    "step7_price_volatility_not_top_bucket",
    "step8_scorable_pool",
    "step9_buffer_selected",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Round-3 soft-constraint dividend strategy with buffer rebalancing.")
    parser.add_argument("--primary-data-dir", default="高质量股息数据_补列修复")
    parser.add_argument("--fallback-data-dir", default="高质量股息数据")
    parser.add_argument("--supplement-workbook", default="高质量股息数据/优化补充数据.xlsx")
    parser.add_argument("--price-db", default="market_data/market_data_merged.sqlite3")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument("--top-n", type=int, default=25)
    parser.add_argument("--keep-rank", type=int, default=40)
    parser.add_argument("--aug-keep-rank", type=int, default=0)
    parser.add_argument("--payout-min", type=float, default=30.0)
    parser.add_argument("--revenue-growth-min", type=float, default=0.0)
    parser.add_argument("--revenue-growth-cap", type=float, default=30.0)
    parser.add_argument("--eps-growth-min", type=float, default=0.0)
    parser.add_argument("--eps-growth-cap", type=float, default=100.0)
    parser.add_argument("--aug-revenue-growth-cap", type=float, default=18.0)
    parser.add_argument("--aug-eps-growth-cap", type=float, default=50.0)
    parser.add_argument("--roe-min", type=float, default=8.0)
    parser.add_argument("--roe-max", type=float, default=20.0)
    parser.add_argument("--roe-change-min", type=float, default=-0.05)
    parser.add_argument("--roe-change-max", type=float, default=0.12)
    parser.add_argument("--price-vol-exclude-quantile", type=float, default=0.8)
    parser.add_argument("--vol-score-target-quantile", type=float, default=0.35)
    parser.add_argument("--vol-score-half-width", type=float, default=0.35)
    parser.add_argument("--coverage-cap", type=float, default=5.0)
    parser.add_argument("--regime-lookback-days", type=int, default=0)
    parser.add_argument("--regime-threshold", type=float, default=0.0)
    parser.add_argument("--execution-lag-days", type=int, default=1)
    parser.add_argument("--buy-cost-bps", type=float, default=0.0)
    parser.add_argument("--sell-cost-bps", type=float, default=0.0)
    parser.add_argument("--entry-slippage-bps", type=float, default=0.0)
    parser.add_argument("--exit-slippage-bps", type=float, default=0.0)
    return parser.parse_args()


def month_caps(rebalance_date: str, args: argparse.Namespace) -> tuple[float, float]:
    month = rebalance_date[4:6]
    if month == "08":
        return args.aug_revenue_growth_cap, args.aug_eps_growth_cap
    return args.revenue_growth_cap, args.eps_growth_cap


def month_keep_rank(rebalance_date: str, args: argparse.Namespace) -> int:
    if rebalance_date[4:6] == "08" and args.aug_keep_rank > 0:
        return args.aug_keep_rank
    return args.keep_rank


def coverage_for_score(value: float | None, cap: float) -> float | None:
    if value is None:
        return None
    if cap <= 0:
        return value
    return min(value, cap)


def dividend_stability_score(row: dict) -> float | None:
    if row["dividend_stability_non_decreasing"]:
        return 1.0
    drawdown = row["dividend_stability_drawdown"]
    if drawdown is None:
        return None
    if drawdown <= 0.05:
        return 0.9
    if drawdown >= 0.30:
        return 0.0
    return 1.0 - (drawdown - 0.05) / 0.25


def score_row(row: dict, universes: dict[str, list[float | None]], rebalance_date: str, args: argparse.Namespace) -> tuple[float | None, dict[str, float | None]]:
    month = rebalance_date[4:6]
    coverage_value = coverage_for_score(row["dividend_coverage"], args.coverage_cap)
    stability_value = dividend_stability_score(row)
    components = {
        "dividend_yield_avg3": BASE.percentile_score(row["dividend_yield_avg3"], universes["dividend_yield_avg3"], higher_is_better=True),
        "payout_ratio": BASE.percentile_score(row["payout_ratio"], universes["payout_ratio"], higher_is_better=True),
        "dividend_coverage": BASE.percentile_score(coverage_value, universes["dividend_coverage"], higher_is_better=True),
        "dividend_stability": stability_value,
        "price_volatility_band": ROUND2.band_percentile_score(
            row["price_volatility"], universes["price_volatility"], args.vol_score_target_quantile, args.vol_score_half_width
        ),
        "roe_volatility_band": ROUND2.band_percentile_score(
            row["roe_volatility"], universes["roe_volatility"], args.vol_score_target_quantile, args.vol_score_half_width
        ),
        "pe_ttm": BASE.percentile_score(row["pe_ttm"], universes["pe_ttm"], higher_is_better=False),
    }
    if month == "08":
        weights = {
            "dividend_yield_avg3": 0.28,
            "payout_ratio": 0.24,
            "dividend_coverage": 0.18,
            "dividend_stability": 0.16,
            "price_volatility_band": 0.08,
            "roe_volatility_band": 0.03,
            "pe_ttm": 0.03,
        }
    else:
        weights = {
            "dividend_yield_avg3": 0.30,
            "payout_ratio": 0.25,
            "dividend_coverage": 0.15,
            "dividend_stability": 0.10,
            "price_volatility_band": 0.10,
            "roe_volatility_band": 0.05,
            "pe_ttm": 0.05,
        }
    total = 0.0
    weight_sum = 0.0
    for key, weight in weights.items():
        score = components.get(key)
        if score is None:
            continue
        total += score * weight
        weight_sum += weight
    if weight_sum == 0:
        return None, components
    return total / weight_sum, components


def select_with_buffer(scored: list[dict], previous_codes: set[str], top_n: int, keep_rank: int) -> list[dict]:
    ranked = sorted(
        scored,
        key=lambda item: (
            item["selection_score"],
            item["dividend_coverage"] if item["dividend_coverage"] is not None else float("-inf"),
            item["dividend_yield_avg3"] if item["dividend_yield_avg3"] is not None else float("-inf"),
            item["payout_ratio"] if item["payout_ratio"] is not None else float("-inf"),
        ),
        reverse=True,
    )
    if not previous_codes:
        return ranked[:top_n]

    keep_slice = ranked[:keep_rank]
    retained = [row for row in keep_slice if row["code"] in previous_codes]
    if len(retained) > top_n:
        retained = retained[:top_n]
    selected_codes = {row["code"] for row in retained}
    selected = retained[:]
    for row in ranked:
        if len(selected) >= top_n:
            break
        if row["code"] in selected_codes:
            continue
        selected.append(row)
        selected_codes.add(row["code"])
    return selected


def apply_selection(records: list[dict], rebalance_date: str, previous_codes: set[str], args: argparse.Namespace) -> tuple[list[dict], list[dict], dict]:
    revenue_cap, eps_cap = month_caps(rebalance_date, args)
    keep_rank = month_keep_rank(rebalance_date, args)
    step1 = [row for row in records if row["payout_ratio"] is not None and row["payout_ratio"] > args.payout_min]
    dividend_thresholds = [
        BASE.quantile([row["dividend_yields"][idx] for row in step1 if len(row["dividend_yields"]) > idx], 0.7)
        for idx in range(3)
    ]
    price_vol_threshold = BASE.quantile([row["price_volatility"] for row in step1], args.price_vol_exclude_quantile)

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
        and row["revenue_growth"] <= revenue_cap
    ]
    steps.append({"step": STEP_NAMES[2], "count": len(current)})

    current = [
        row for row in current
        if row["eps_growth_latest"] is not None
        and row["eps_growth_latest"] >= args.eps_growth_min
        and row["eps_growth_latest"] <= eps_cap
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
        if row["price_volatility"] is not None
        and price_vol_threshold is not None
        and row["price_volatility"] <= price_vol_threshold
    ]
    steps.append({"step": STEP_NAMES[6], "count": len(current)})

    scorable = [
        row for row in current
        if row["dividend_coverage"] is not None
        and row["cash_dividend_total"] is not None
        and row["cash_dividend_total"] > 0
        and row["operating_cashflow"] is not None
        and row["roe_volatility"] is not None
        and row["pe_ttm"] is not None
    ]
    steps.append({"step": STEP_NAMES[7], "count": len(scorable)})

    universes = {
        "dividend_yield_avg3": [row["dividend_yield_avg3"] for row in step1],
        "payout_ratio": [row["payout_ratio"] for row in step1],
        "dividend_coverage": [coverage_for_score(row["dividend_coverage"], args.coverage_cap) for row in step1],
        "price_volatility": [row["price_volatility"] for row in step1],
        "roe_volatility": [row["roe_volatility"] for row in step1],
        "pe_ttm": [row["pe_ttm"] for row in step1],
    }
    scored = []
    for row in scorable:
        selection_score, components = score_row(row, universes, rebalance_date, args)
        if selection_score is None:
            continue
        scored.append({**row, "selection_score": selection_score, "score_components": components})

    selected = select_with_buffer(scored, previous_codes, args.top_n, keep_rank)
    steps.append({"step": STEP_NAMES[8], "count": len(selected)})
    thresholds = {
        "revenue_cap": revenue_cap,
        "eps_cap": eps_cap,
        "price_vol_exclude_threshold": price_vol_threshold,
        "dividend_yield_q70": dividend_thresholds,
        "keep_rank": keep_rank,
        "supplement_workbook": args.supplement_workbook,
    }
    return selected, steps, thresholds


def select_stocks_for_period(
    stem: str,
    primary_dir: Path,
    fallback_dir: Path | None,
    supplement,
    previous_codes: set[str],
    args: argparse.Namespace,
) -> dict:
    choice = BASE.choose_workbook(stem, primary_dir, fallback_dir)
    rows = BASE.dense_rows_from_xlsx(choice.path)
    metas = BASE.build_column_meta(rows[0], stem)
    records, diagnostics = BASE.make_records(rows, metas, stem)
    records = ROUND2P.enrich_records(records, stem, supplement)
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

    selected, steps, thresholds = apply_selection(records, stem, previous_codes, args)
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
        "selection_mode": "round3_soft_buffer",
    }


def compute_regime_signal(price_store, codes: list[str], exec_date: str, lookback_days: int) -> float | None:
    if lookback_days <= 0 or not codes:
        return None
    idx = bisect.bisect_left(price_store.trade_dates, exec_date) - lookback_days
    if idx < 0:
        return None
    start_date = price_store.trade_dates[idx]
    price_map = price_store.load_price_map(codes, start_date, exec_date)
    returns = []
    for code in codes:
        series = price_map.get(code, {})
        if not series:
            continue
        start_close = None
        end_close = None
        for trade_date in sorted(series):
            _, adj_close = series[trade_date]
            if adj_close is None:
                continue
            if start_close is None:
                start_close = adj_close
            if trade_date <= exec_date:
                end_close = adj_close
        if start_close and end_close:
            returns.append(end_close / start_close - 1)
    if not returns:
        return None
    return statistics.median(returns)


def run_backtest(args: argparse.Namespace) -> dict:
    primary_dir = Path(args.primary_data_dir)
    fallback_dir = Path(args.fallback_data_dir) if args.fallback_data_dir else None
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    supplement = ROUND2P.load_supplement_store(Path(args.supplement_workbook))
    rebalance_dates = BASE.build_rebalance_dates(primary_dir, fallback_dir, args.start_date, args.end_date)
    price_store = BASE.build_price_store(args.price_db)

    selections = []
    portfolio_rows = []
    holdings_rows = []
    selected_rows = []
    rebalance_rows = []
    current_capital = 1.0
    previous_codes: set[str] = set()

    for idx, stem in enumerate(rebalance_dates):
        selection = select_stocks_for_period(stem, primary_dir, fallback_dir, supplement, previous_codes, args)
        selections.append(selection)
        if not selection["is_valid"]:
            continue
        selected_codes = [row["code"] for row in selection["selected"]]
        exec_date = price_store.trade_date_with_lag(stem, args.execution_lag_days)
        if exec_date is None:
            continue
        if idx + 1 < len(rebalance_dates):
            next_exec = price_store.trade_date_with_lag(rebalance_dates[idx + 1], args.execution_lag_days)
            period_end = price_store.prev_trade_date(next_exec) if next_exec else price_store.trade_dates[-1]
        else:
            period_end = price_store.trade_dates[-1]
        if period_end is None or exec_date > period_end:
            continue

        for row in selection["selected"]:
            selected_rows.append(
                {
                    "rebalance_date": stem,
                    "code": row["code"],
                    "name": row["name"],
                    "selection_score": row["selection_score"],
                    "payout_ratio": row["payout_ratio"],
                    "dividend_yield_avg3": row["dividend_yield_avg3"],
                    "dividend_coverage": row["dividend_coverage"],
                    "dividend_stability_drawdown": row["dividend_stability_drawdown"],
                    "roe_latest": row["roe_latest"],
                    "roe_change": row["roe_change"],
                    "roe_volatility": row["roe_volatility"],
                    "price_volatility": row["price_volatility"],
                    "revenue_growth": row["revenue_growth"],
                    "eps_growth_latest": row["eps_growth_latest"],
                    "pe_ttm": row["pe_ttm"],
                    "score_dividend_yield_avg3": row["score_components"].get("dividend_yield_avg3"),
                    "score_payout_ratio": row["score_components"].get("payout_ratio"),
                    "score_dividend_coverage": row["score_components"].get("dividend_coverage"),
                    "score_dividend_stability": row["score_components"].get("dividend_stability"),
                    "score_price_volatility_band": row["score_components"].get("price_volatility_band"),
                    "score_roe_volatility_band": row["score_components"].get("roe_volatility_band"),
                    "score_pe_ttm": row["score_components"].get("pe_ttm"),
                }
            )

        regime_signal = compute_regime_signal(price_store, selected_codes, exec_date, args.regime_lookback_days)
        trade_codes = selected_codes
        if regime_signal is not None and regime_signal <= args.regime_threshold:
            trade_codes = []

        nav_rows, current_capital, held_codes = BASE.simulate_period(
            price_store=price_store,
            codes=trade_codes,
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
                "rebalance_date": stem,
                "exec_date": exec_date,
                "period_end": period_end,
                "selected_count": len(selected_codes),
                "tradable_count": len(held_codes),
                "period_return": period_return,
                "regime_signal": regime_signal,
                "regime_blocked": bool(selected_codes) and not trade_codes,
                "selection_mode": selection["selection_mode"],
                "avg_selection_score": BASE.mean_ignore_none([row["selection_score"] for row in selection["selected"]]),
                "source_file": selection["source_file"],
            }
        )
        if portfolio_rows and nav_rows:
            nav_rows = nav_rows[1:]
        portfolio_rows.extend(nav_rows)
        for code in held_codes:
            holdings_rows.append({"rebalance_date": stem, "exec_date": exec_date, "period_end": period_end, "code": code})
        previous_codes = set(held_codes)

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
            "regime_signal",
            "regime_blocked",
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
            "selection_score",
            "payout_ratio",
            "dividend_yield_avg3",
            "dividend_coverage",
            "dividend_stability_drawdown",
            "roe_latest",
            "roe_change",
            "roe_volatility",
            "price_volatility",
            "revenue_growth",
            "eps_growth_latest",
            "pe_ttm",
            "score_dividend_yield_avg3",
            "score_payout_ratio",
            "score_dividend_coverage",
            "score_dividend_stability",
            "score_price_volatility_band",
            "score_roe_volatility_band",
            "score_pe_ttm",
        ],
    )
    selection_summary_rows, selection_fields = BASE.flatten_selection_summaries(selections)
    BASE.write_csv(output_dir / "selection_summary.csv", selection_summary_rows, selection_fields)
    BASE.write_csv(output_dir / "yearly_breakdown.csv", yearly_returns, ["year", "return"])
    BASE.write_diagnostic_files(output_dir, selections, rebalance_rows, holdings_rows, metrics)
    (output_dir / "summary.json").write_text(
        json.dumps(
            {
                "metrics": metrics,
                "yearly_returns": yearly_returns,
                "settings": {
                    "top_n": args.top_n,
                    "keep_rank": args.keep_rank,
                    "aug_keep_rank": args.aug_keep_rank,
                    "regime_lookback_days": args.regime_lookback_days,
                    "regime_threshold": args.regime_threshold,
                    "revenue_growth_cap": args.revenue_growth_cap,
                    "eps_growth_cap": args.eps_growth_cap,
                    "aug_revenue_growth_cap": args.aug_revenue_growth_cap,
                    "aug_eps_growth_cap": args.aug_eps_growth_cap,
                    "roe_change_max": args.roe_change_max,
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "metrics": metrics,
        "yearly_returns": yearly_returns,
        "selections": selections,
        "portfolio_rows": portfolio_rows,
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
