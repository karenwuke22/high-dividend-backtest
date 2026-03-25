#!/usr/bin/env python3
import argparse
import importlib.util
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path


DEFAULT_OUTPUT_DIR = "results/quality_dividend_optimization_round4/baseline_hard_filter"


def load_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BASE = load_module(Path(__file__).with_name("quality_dividend_backtest.py"), "quality_dividend_round4_base")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Round-4 hard-filter backtest with CGB overlay and April ex-dividend tilt.")
    parser.add_argument("--primary-data-dir", default="高质量股息数据_补列修复")
    parser.add_argument("--fallback-data-dir", default="高质量股息数据")
    parser.add_argument("--price-db", default="market_data/market_data_merged.sqlite3")
    parser.add_argument("--round4-db", default="market_data/tushare_round4.sqlite3")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument("--execution-lag-days", type=int, default=1)
    parser.add_argument("--buy-cost-bps", type=float, default=0.0)
    parser.add_argument("--sell-cost-bps", type=float, default=0.0)
    parser.add_argument("--entry-slippage-bps", type=float, default=0.0)
    parser.add_argument("--exit-slippage-bps", type=float, default=0.0)
    parser.add_argument(
        "--overlay-mode",
        choices=["baseline_full", "low_10y_75", "low_10y_and_steep_75"],
        default="baseline_full",
    )
    parser.add_argument("--april-event-tilt-multiplier", type=float, default=1.0)
    parser.add_argument("--april-event-window-days", type=int, default=30)
    return parser.parse_args()


def parse_date(text: str) -> datetime:
    return datetime.strptime(text, "%Y%m%d")


def load_yield_map(conn: sqlite3.Connection) -> dict[str, dict[str, float]]:
    rows = conn.execute(
        """
        SELECT trade_date, curve_term, yield
        FROM china_yield_curve
        ORDER BY trade_date, curve_term
        """
    ).fetchall()
    result: dict[str, dict[str, float]] = {}
    for trade_date, curve_term, value in rows:
        bucket = result.setdefault(trade_date, {})
        if abs(curve_term - 2.0) < 1e-9:
            bucket["cgb_2y"] = value
        elif abs(curve_term - 10.0) < 1e-9:
            bucket["cgb_10y"] = value
    return result


def resolve_yield_date(rebalance_date: str, yield_dates: list[str]) -> str | None:
    eligible = [trade_date for trade_date in yield_dates if trade_date <= rebalance_date]
    return eligible[-1] if eligible else None


def build_overlay_inputs(yield_map: dict[str, dict[str, float]], rebalance_dates: list[str]) -> tuple[dict[str, dict[str, float | str | None]], dict[str, float | None]]:
    yield_dates = sorted(yield_map)
    items = {}
    for rebalance_date in rebalance_dates:
        yield_date = resolve_yield_date(rebalance_date, yield_dates)
        row = yield_map.get(yield_date or "", {})
        cgb_2y = row.get("cgb_2y")
        cgb_10y = row.get("cgb_10y")
        items[rebalance_date] = {
            "yield_trade_date": yield_date,
            "cgb_2y": cgb_2y,
            "cgb_10y": cgb_10y,
            "cgb_spread_10y_2y": None if cgb_2y is None or cgb_10y is None else cgb_10y - cgb_2y,
        }
    medians = {
        "cgb_10y": BASE.quantile([item["cgb_10y"] for item in items.values() if item["cgb_10y"] is not None], 0.5),
        "cgb_spread_10y_2y": BASE.quantile(
            [item["cgb_spread_10y_2y"] for item in items.values() if item["cgb_spread_10y_2y"] is not None],
            0.5,
        ),
    }
    return items, medians


def compute_exposure(overlay_mode: str, overlay_row: dict[str, float | str | None], medians: dict[str, float | None]) -> float:
    if overlay_mode == "baseline_full":
        return 1.0
    cgb_10y = overlay_row.get("cgb_10y")
    spread = overlay_row.get("cgb_spread_10y_2y")
    if overlay_mode == "low_10y_75":
        if cgb_10y is None or medians["cgb_10y"] is None:
            return 1.0
        return 1.0 if cgb_10y <= medians["cgb_10y"] else 0.75
    if overlay_mode == "low_10y_and_steep_75":
        if cgb_10y is None or spread is None or medians["cgb_10y"] is None or medians["cgb_spread_10y_2y"] is None:
            return 1.0
        return 1.0 if cgb_10y <= medians["cgb_10y"] and spread >= medians["cgb_spread_10y_2y"] else 0.75
    raise ValueError(f"Unsupported overlay_mode: {overlay_mode}")


def fetch_ex_dividend_events(
    conn: sqlite3.Connection,
    codes: list[str],
    exec_date: str,
    period_end: str,
    max_days: int,
) -> dict[str, dict[str, str | float | None]]:
    if not codes:
        return {}
    cutoff = min(parse_date(exec_date) + timedelta(days=max_days), parse_date(period_end)).strftime("%Y%m%d")
    placeholders = ",".join("?" for _ in codes)
    rows = conn.execute(
        f"""
        SELECT ts_code, ex_date, cash_div_tax
        FROM dividend
        WHERE ts_code IN ({placeholders})
          AND cash_div_tax > 0
          AND ex_date >= ?
          AND ex_date <= ?
        ORDER BY ts_code, ex_date
        """,
        [*codes, exec_date, cutoff],
    ).fetchall()
    result: dict[str, dict[str, str | float | None]] = {}
    for ts_code, ex_date, cash_div_tax in rows:
        if ts_code in result:
            continue
        result[ts_code] = {"first_ex_date": ex_date, "cash_div_tax": cash_div_tax}
    return result


def compute_period_weights(
    conn: sqlite3.Connection,
    selection_rows: list[dict],
    rebalance_date: str,
    exec_date: str,
    period_end: str,
    tilt_multiplier: float,
    window_days: int,
) -> tuple[dict[str, float], dict[str, dict[str, str | float | bool | None]], int]:
    codes = [row["code"] for row in selection_rows]
    base_weight = 1.0 / len(codes) if codes else 0.0
    if not codes:
        return {}, {}, 0
    month = rebalance_date[4:6]
    if month != "04" or tilt_multiplier <= 1.0:
        return {code: base_weight for code in codes}, {code: {"has_tilt_event": False, "first_ex_date": None} for code in codes}, 0

    events = fetch_ex_dividend_events(conn, codes, exec_date, period_end, window_days)
    raw_weights = {}
    extras = {}
    tilted_count = 0
    for code in codes:
        event = events.get(code)
        has_event = event is not None
        raw_weights[code] = tilt_multiplier if has_event else 1.0
        extras[code] = {
            "has_tilt_event": has_event,
            "first_ex_date": event["first_ex_date"] if event else None,
            "cash_div_tax": event["cash_div_tax"] if event else None,
        }
        tilted_count += 1 if has_event else 0
    total = sum(raw_weights.values())
    weights = {code: raw_weights[code] / total for code in codes}
    return weights, extras, tilted_count


def simulate_weighted_period(
    price_store: BASE.PriceStore,
    code_weights: dict[str, float],
    start_trade_date: str,
    end_trade_date: str,
    capital: float,
    exposure: float,
    buy_cost_bps: float = 0.0,
    sell_cost_bps: float = 0.0,
    entry_slippage_bps: float = 0.0,
    exit_slippage_bps: float = 0.0,
) -> tuple[list[dict], float, list[str], dict[str, float]]:
    dates = price_store.segment_dates(start_trade_date, end_trade_date)
    if not dates:
        return [], capital, [], {}

    codes = list(code_weights)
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
        effective_entry = entry_price * (1 + entry_slippage_bps / 10000)
        tradable.append((code, entry_date, effective_entry))

    if not tradable:
        return [{"trade_date": trade_date, "nav": capital, "daily_return": 0.0} for trade_date in dates], capital, [], {}

    tradable_codes = [item[0] for item in tradable]
    tradable_total = sum(code_weights[code] for code in tradable_codes)
    normalized_weights = {code: code_weights[code] / tradable_total for code in tradable_codes}

    cash_reserve = capital * (1 - exposure)
    invested_capital = capital * exposure * (1 - buy_cost_bps / 10000)
    shares = {}
    entry_map = {}
    for code, entry_date, entry_price in tradable:
        allocation = invested_capital * normalized_weights[code]
        shares[code] = allocation / entry_price
        entry_map[code] = entry_date

    held_codes = sorted(tradable_codes)
    series_dates = {code: price_map.get(code, {}) for code in held_codes}
    last_close = {code: None for code in held_codes}
    nav_rows = []
    prev_nav = capital
    for trade_date in dates:
        position_value = 0.0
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
                position_value += shares[code] * close_price
        value = cash_reserve + position_value
        if value == 0:
            value = prev_nav
        daily_return = 0.0 if not nav_rows else value / prev_nav - 1
        nav_rows.append({"trade_date": trade_date, "nav": value, "daily_return": daily_return})
        prev_nav = value
    return nav_rows, nav_rows[-1]["nav"], held_codes, normalized_weights


def run_backtest(args: argparse.Namespace) -> dict:
    primary_dir = Path(args.primary_data_dir)
    fallback_dir = Path(args.fallback_data_dir) if args.fallback_data_dir else None
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    rebalance_dates = BASE.build_rebalance_dates(primary_dir, fallback_dir, args.start_date, args.end_date)
    selections = [
        BASE.select_stocks_for_period(stem, primary_dir, fallback_dir, "hard_filter", top_n=0)
        for stem in rebalance_dates
    ]
    price_store = BASE.build_price_store(args.price_db)
    round4_conn = sqlite3.connect(args.round4_db)
    try:
        yield_map = load_yield_map(round4_conn)
        overlay_inputs, medians = build_overlay_inputs(yield_map, rebalance_dates)

        portfolio_rows = []
        holdings_rows = []
        selected_rows = []
        rebalance_rows = []
        current_capital = 1.0
        executed_rebalance_dates = []

        for idx, selection in enumerate(selections):
            if not selection["is_valid"]:
                continue
            stem = selection["rebalance_date"]
            selected_codes = [row["code"] for row in selection["selected"]]
            exec_date = price_store.trade_date_with_lag(stem, args.execution_lag_days)
            if exec_date is None:
                continue
            if idx + 1 < len(selections):
                next_exec = price_store.trade_date_with_lag(selections[idx + 1]["rebalance_date"], args.execution_lag_days)
                period_end = price_store.prev_trade_date(next_exec) if next_exec else price_store.trade_dates[-1]
            else:
                period_end = price_store.trade_dates[-1]
            if period_end is None or exec_date > period_end:
                continue

            overlay_row = overlay_inputs.get(stem, {})
            exposure = compute_exposure(args.overlay_mode, overlay_row, medians)
            code_weights, event_extras, tilted_count = compute_period_weights(
                conn=round4_conn,
                selection_rows=selection["selected"],
                rebalance_date=stem,
                exec_date=exec_date,
                period_end=period_end,
                tilt_multiplier=args.april_event_tilt_multiplier,
                window_days=args.april_event_window_days,
            )

            executed_rebalance_dates.append(stem)
            for row in selection["selected"]:
                extra = event_extras.get(row["code"], {})
                selected_rows.append(
                    {
                        "rebalance_date": stem,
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
                        "has_april_tilt_event": extra.get("has_tilt_event"),
                        "first_ex_date": extra.get("first_ex_date"),
                        "cash_div_tax": extra.get("cash_div_tax"),
                        "target_weight": code_weights.get(row["code"]),
                    }
                )

            nav_rows, current_capital, held_codes, applied_weights = simulate_weighted_period(
                price_store=price_store,
                code_weights=code_weights,
                start_trade_date=exec_date,
                end_trade_date=period_end,
                capital=current_capital,
                exposure=exposure,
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
                    "overlay_mode": args.overlay_mode,
                    "exposure": exposure,
                    "yield_trade_date": overlay_row.get("yield_trade_date"),
                    "cgb_2y": overlay_row.get("cgb_2y"),
                    "cgb_10y": overlay_row.get("cgb_10y"),
                    "cgb_spread_10y_2y": overlay_row.get("cgb_spread_10y_2y"),
                    "april_tilt_multiplier": args.april_event_tilt_multiplier,
                    "april_tilted_count": tilted_count,
                    "source_file": selection["source_file"],
                }
            )
            if portfolio_rows and nav_rows:
                nav_rows = nav_rows[1:]
            portfolio_rows.extend(nav_rows)
            for code in held_codes:
                extra = event_extras.get(code, {})
                holdings_rows.append(
                    {
                        "rebalance_date": stem,
                        "exec_date": exec_date,
                        "period_end": period_end,
                        "code": code,
                        "weight": applied_weights.get(code),
                        "has_april_tilt_event": extra.get("has_tilt_event"),
                        "first_ex_date": extra.get("first_ex_date"),
                    }
                )

        metrics = BASE.compute_metrics(portfolio_rows)
        yearly_returns = BASE.compute_yearly_returns(portfolio_rows)
        avg_exposure = BASE.mean_ignore_none([row["exposure"] for row in rebalance_rows])
        avg_tilted_count = BASE.mean_ignore_none([row["april_tilted_count"] for row in rebalance_rows])

        BASE.write_csv(output_dir / "portfolio_nav.csv", portfolio_rows, ["trade_date", "nav", "daily_return"])
        BASE.write_csv(
            output_dir / "holdings.csv",
            holdings_rows,
            ["rebalance_date", "exec_date", "period_end", "code", "weight", "has_april_tilt_event", "first_ex_date"],
        )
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
                "overlay_mode",
                "exposure",
                "yield_trade_date",
                "cgb_2y",
                "cgb_10y",
                "cgb_spread_10y_2y",
                "april_tilt_multiplier",
                "april_tilted_count",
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
                "has_april_tilt_event",
                "first_ex_date",
                "cash_div_tax",
                "target_weight",
            ],
        )
        selection_summary_rows, selection_fields = BASE.flatten_selection_summaries(selections)
        BASE.write_csv(output_dir / "selection_summary.csv", selection_summary_rows, selection_fields)
        BASE.write_csv(output_dir / "yearly_breakdown.csv", yearly_returns, ["year", "return"])
        summary_payload = {
            "metrics": metrics,
            "yearly_returns": yearly_returns,
            "rebalance_count": len(selections),
            "executed_rebalance_count": len(executed_rebalance_dates),
            "avg_exposure": avg_exposure,
            "avg_april_tilted_count": avg_tilted_count,
            "settings": {
                "selection_mode": "hard_filter",
                "overlay_mode": args.overlay_mode,
                "april_event_tilt_multiplier": args.april_event_tilt_multiplier,
                "april_event_window_days": args.april_event_window_days,
                "execution_lag_days": args.execution_lag_days,
                "buy_cost_bps": args.buy_cost_bps,
                "sell_cost_bps": args.sell_cost_bps,
                "entry_slippage_bps": args.entry_slippage_bps,
                "exit_slippage_bps": args.exit_slippage_bps,
                "primary_data_dir": args.primary_data_dir,
                "fallback_data_dir": args.fallback_data_dir,
                "price_db": args.price_db,
                "round4_db": args.round4_db,
            },
        }
        (output_dir / "summary.json").write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        BASE.write_diagnostic_files(output_dir, selections, rebalance_rows, holdings_rows, metrics)
        return {
            "metrics": metrics,
            "yearly_returns": yearly_returns,
            "rebalance_rows": rebalance_rows,
            "portfolio_rows": portfolio_rows,
            "summary": summary_payload,
        }
    finally:
        round4_conn.close()


def main() -> int:
    args = parse_args()
    run_backtest(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
