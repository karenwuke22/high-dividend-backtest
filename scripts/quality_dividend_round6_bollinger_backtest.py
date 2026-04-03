#!/usr/bin/env python3
import argparse
import bisect
import importlib.util
import json
import math
import sqlite3
import sys
from collections import deque
from pathlib import Path


DEFAULT_OUTPUT_DIR = "results/quality_dividend_optimization_round6/immediate_best"


def load_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ROUND4 = load_module(Path(__file__).with_name("quality_dividend_round4_backtest.py"), "quality_dividend_round6_round4")
BASE = ROUND4.BASE


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Round-6 high-dividend backtest with Bollinger-band delayed entry.")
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
        default="low_10y_75",
    )
    parser.add_argument("--april-event-tilt-multiplier", type=float, default=12.0)
    parser.add_argument("--april-event-window-days", type=int, default=20)
    parser.add_argument(
        "--entry-policy",
        choices=["immediate", "wait_boll_lower"],
        default="wait_boll_lower",
    )
    parser.add_argument("--bb-window", type=int, default=20)
    parser.add_argument("--bb-std-multiplier", type=float, default=2.0)
    parser.add_argument("--bb-trigger-field", choices=["low", "close"], default="low")
    return parser.parse_args()


def history_start_date(price_store: BASE.PriceStore, start_trade_date: str, lookback_days: int) -> str:
    idx = bisect.bisect_left(price_store.trade_dates, start_trade_date)
    return price_store.trade_dates[max(0, idx - lookback_days)]


def load_adjusted_bar_map(
    price_store: BASE.PriceStore,
    codes: list[str],
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, dict[str, float | None]]]:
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


def stddev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean_value = sum(values) / len(values)
    variance = sum((value - mean_value) ** 2 for value in values) / len(values)
    return math.sqrt(variance)


def simulate_bollinger_period(
    price_store: BASE.PriceStore,
    code_weights: dict[str, float],
    start_trade_date: str,
    end_trade_date: str,
    capital: float,
    exposure: float,
    entry_policy: str,
    bb_window: int,
    bb_std_multiplier: float,
    bb_trigger_field: str,
    buy_cost_bps: float = 0.0,
    sell_cost_bps: float = 0.0,
    entry_slippage_bps: float = 0.0,
    exit_slippage_bps: float = 0.0,
) -> tuple[list[dict], float, list[str], dict[str, float], dict[str, dict[str, str | float | int | bool | None]]]:
    dates = price_store.segment_dates(start_trade_date, end_trade_date)
    if not dates:
        return [], capital, [], {}, {}

    codes = list(code_weights)
    hist_start = history_start_date(price_store, start_trade_date, bb_window + 10)
    bar_map = load_adjusted_bar_map(price_store, codes, hist_start, dates[-1])

    tradable_codes = [code for code in codes if any(date in bar_map.get(code, {}) for date in dates)]
    if not tradable_codes:
        return [{"trade_date": trade_date, "nav": capital, "daily_return": 0.0} for trade_date in dates], capital, [], {}, {}

    tradable_total = sum(code_weights[code] for code in tradable_codes)
    normalized_weights = {code: code_weights[code] / tradable_total for code in tradable_codes}

    cash_reserve = capital * (1 - exposure)
    allocated_cash = {code: capital * exposure * normalized_weights[code] for code in tradable_codes}
    state = {
        code: {
            "pending": False,
            "bought": False,
            "trigger_date": None,
            "entry_date": None,
            "entry_price": None,
            "shares": 0.0,
            "last_close": None,
            "wait_trade_days": 0,
        }
        for code in tradable_codes
    }
    rolling = {code: deque(maxlen=bb_window) for code in tradable_codes}

    for code in tradable_codes:
        history_dates = sorted(date for date in bar_map.get(code, {}) if date < start_trade_date)
        for trade_date in history_dates[-bb_window:]:
            close_price = bar_map[code][trade_date]["close"]
            if close_price not in (None, 0):
                rolling[code].append(close_price)

    nav_rows = []
    prev_nav = capital
    held_codes = []
    trigger_trade_days = {code: 0 for code in tradable_codes}

    for trade_idx, trade_date in enumerate(dates):
        is_exit_date = trade_date == dates[-1]
        position_value = 0.0
        idle_cash = cash_reserve

        for code in tradable_codes:
            bar = bar_map.get(code, {}).get(trade_date)
            info = state[code]

            if entry_policy == "wait_boll_lower" and info["pending"] and not info["bought"] and bar is not None:
                open_price = bar["open"] if bar["open"] not in (None, 0) else bar["close"]
                if open_price not in (None, 0):
                    effective_entry = open_price * (1 + entry_slippage_bps / 10000)
                    net_cash = allocated_cash[code] * (1 - buy_cost_bps / 10000)
                    info["shares"] = net_cash / effective_entry if effective_entry else 0.0
                    info["entry_price"] = effective_entry
                    info["entry_date"] = trade_date
                    info["bought"] = True
                    held_codes.append(code)

            if entry_policy == "immediate" and not info["bought"] and bar is not None:
                open_price = bar["open"] if bar["open"] not in (None, 0) else bar["close"]
                if open_price not in (None, 0):
                    effective_entry = open_price * (1 + entry_slippage_bps / 10000)
                    net_cash = allocated_cash[code] * (1 - buy_cost_bps / 10000)
                    info["shares"] = net_cash / effective_entry if effective_entry else 0.0
                    info["entry_price"] = effective_entry
                    info["entry_date"] = trade_date
                    info["bought"] = True
                    held_codes.append(code)

            if bar is not None:
                close_price = bar["close"]
                if close_price not in (None, 0):
                    info["last_close"] = close_price

            if entry_policy == "wait_boll_lower" and not info["bought"] and not info["pending"] and bar is not None and len(rolling[code]) >= bb_window:
                mean_value = sum(rolling[code]) / len(rolling[code])
                lower_band = mean_value - bb_std_multiplier * stddev(list(rolling[code]))
                trigger_value = bar[bb_trigger_field]
                if trigger_value is not None and trigger_value <= lower_band and trade_idx + 1 < len(dates):
                    info["pending"] = True
                    info["trigger_date"] = trade_date
                    trigger_trade_days[code] = trade_idx

            if bar is not None and bar["close"] not in (None, 0):
                rolling[code].append(bar["close"])

            if info["bought"] and info["last_close"] is not None:
                mark_price = info["last_close"]
                if is_exit_date:
                    mark_price = mark_price * (1 - exit_slippage_bps / 10000) * (1 - sell_cost_bps / 10000)
                position_value += info["shares"] * mark_price
            else:
                idle_cash += allocated_cash[code]

        value = idle_cash + position_value
        if value == 0:
            value = prev_nav
        daily_return = 0.0 if not nav_rows else value / prev_nav - 1
        nav_rows.append({"trade_date": trade_date, "nav": value, "daily_return": daily_return})
        prev_nav = value

    timing_info = {}
    for code in tradable_codes:
        info = state[code]
        entry_date = info["entry_date"]
        trigger_date = info["trigger_date"]
        wait_days = None
        signal_wait_days = None
        if trigger_date is not None and entry_date is not None:
            wait_days = bisect.bisect_left(dates, entry_date) - bisect.bisect_left(dates, start_trade_date)
            signal_wait_days = bisect.bisect_left(dates, entry_date) - bisect.bisect_left(dates, trigger_date)
        elif start_trade_date is not None and entry_date is not None:
            wait_days = bisect.bisect_left(dates, entry_date) - bisect.bisect_left(dates, start_trade_date)
        timing_info[code] = {
            "trigger_date": trigger_date,
            "entry_date": entry_date,
            "entry_price": info["entry_price"],
            "bought": info["bought"],
            "wait_trade_days": wait_days,
            "signal_wait_trade_days": signal_wait_days,
        }

    held_codes = sorted(code for code in tradable_codes if state[code]["bought"])
    return nav_rows, nav_rows[-1]["nav"], held_codes, normalized_weights, timing_info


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
        yield_map = ROUND4.load_yield_map(round4_conn)
        overlay_inputs, medians = ROUND4.build_overlay_inputs(yield_map, rebalance_dates)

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
            exposure = ROUND4.compute_exposure(args.overlay_mode, overlay_row, medians)
            code_weights, event_extras, tilted_count = ROUND4.compute_period_weights(
                conn=round4_conn,
                selection_rows=selection["selected"],
                rebalance_date=stem,
                exec_date=exec_date,
                period_end=period_end,
                tilt_multiplier=args.april_event_tilt_multiplier,
                window_days=args.april_event_window_days,
            )

            executed_rebalance_dates.append(stem)
            nav_rows, current_capital, held_codes, applied_weights, timing_info = simulate_bollinger_period(
                price_store=price_store,
                code_weights=code_weights,
                start_trade_date=exec_date,
                end_trade_date=period_end,
                capital=current_capital,
                exposure=exposure,
                entry_policy=args.entry_policy,
                bb_window=args.bb_window,
                bb_std_multiplier=args.bb_std_multiplier,
                bb_trigger_field=args.bb_trigger_field,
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

            bought_count = 0
            wait_days = []
            for row in selection["selected"]:
                extra = event_extras.get(row["code"], {})
                info = timing_info.get(row["code"], {})
                if info.get("bought"):
                    bought_count += 1
                if info.get("wait_trade_days") is not None:
                    wait_days.append(info["wait_trade_days"])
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
                        "entry_trigger_date": info.get("trigger_date"),
                        "actual_entry_date": info.get("entry_date"),
                        "actual_entry_price": info.get("entry_price"),
                        "wait_trade_days": info.get("wait_trade_days"),
                        "signal_wait_trade_days": info.get("signal_wait_trade_days"),
                        "bought_in_period": info.get("bought"),
                    }
                )

            rebalance_rows.append(
                {
                    "rebalance_date": stem,
                    "exec_date": exec_date,
                    "period_end": period_end,
                    "selected_count": len(selected_codes),
                    "tradable_count": len(held_codes),
                    "bought_count": bought_count,
                    "period_return": period_return,
                    "overlay_mode": args.overlay_mode,
                    "exposure": exposure,
                    "yield_trade_date": overlay_row.get("yield_trade_date"),
                    "cgb_2y": overlay_row.get("cgb_2y"),
                    "cgb_10y": overlay_row.get("cgb_10y"),
                    "cgb_spread_10y_2y": overlay_row.get("cgb_spread_10y_2y"),
                    "april_tilt_multiplier": args.april_event_tilt_multiplier,
                    "april_tilted_count": tilted_count,
                    "entry_policy": args.entry_policy,
                    "bb_window": args.bb_window,
                    "bb_std_multiplier": args.bb_std_multiplier,
                    "bb_trigger_field": args.bb_trigger_field,
                    "avg_wait_trade_days": BASE.mean_ignore_none(wait_days),
                    "source_file": selection["source_file"],
                }
            )

            if portfolio_rows and nav_rows:
                nav_rows = nav_rows[1:]
            portfolio_rows.extend(nav_rows)

            for code in held_codes:
                extra = event_extras.get(code, {})
                info = timing_info.get(code, {})
                holdings_rows.append(
                    {
                        "rebalance_date": stem,
                        "exec_date": exec_date,
                        "period_end": period_end,
                        "code": code,
                        "weight": applied_weights.get(code),
                        "has_april_tilt_event": extra.get("has_tilt_event"),
                        "first_ex_date": extra.get("first_ex_date"),
                        "entry_trigger_date": info.get("trigger_date"),
                        "actual_entry_date": info.get("entry_date"),
                        "wait_trade_days": info.get("wait_trade_days"),
                        "signal_wait_trade_days": info.get("signal_wait_trade_days"),
                    }
                )

        metrics = BASE.compute_metrics(portfolio_rows)
        yearly_returns = BASE.compute_yearly_returns(portfolio_rows)
        avg_exposure = BASE.mean_ignore_none([row["exposure"] for row in rebalance_rows])
        avg_tilted_count = BASE.mean_ignore_none([row["april_tilted_count"] for row in rebalance_rows])
        avg_bought_count = BASE.mean_ignore_none([row["bought_count"] for row in rebalance_rows])
        avg_wait_trade_days = BASE.mean_ignore_none([row["avg_wait_trade_days"] for row in rebalance_rows])

        BASE.write_csv(output_dir / "portfolio_nav.csv", portfolio_rows, ["trade_date", "nav", "daily_return"])
        BASE.write_csv(
            output_dir / "holdings.csv",
            holdings_rows,
            [
                "rebalance_date",
                "exec_date",
                "period_end",
                "code",
                "weight",
                "has_april_tilt_event",
                "first_ex_date",
                "entry_trigger_date",
                "actual_entry_date",
                "wait_trade_days",
                "signal_wait_trade_days",
            ],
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
                "bought_count",
                "period_return",
                "overlay_mode",
                "exposure",
                "yield_trade_date",
                "cgb_2y",
                "cgb_10y",
                "cgb_spread_10y_2y",
                "april_tilt_multiplier",
                "april_tilted_count",
                "entry_policy",
                "bb_window",
                "bb_std_multiplier",
                "bb_trigger_field",
                "avg_wait_trade_days",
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
                "entry_trigger_date",
                "actual_entry_date",
                "actual_entry_price",
                "wait_trade_days",
                "signal_wait_trade_days",
                "bought_in_period",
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
            "avg_bought_count": avg_bought_count,
            "avg_wait_trade_days": avg_wait_trade_days,
            "settings": {
                "selection_mode": "hard_filter",
                "overlay_mode": args.overlay_mode,
                "april_event_tilt_multiplier": args.april_event_tilt_multiplier,
                "april_event_window_days": args.april_event_window_days,
                "entry_policy": args.entry_policy,
                "bb_window": args.bb_window,
                "bb_std_multiplier": args.bb_std_multiplier,
                "bb_trigger_field": args.bb_trigger_field,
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
