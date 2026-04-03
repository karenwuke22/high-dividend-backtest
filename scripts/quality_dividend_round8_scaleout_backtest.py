#!/usr/bin/env python3
import argparse
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path


DEFAULT_OUTPUT_DIR = "results/quality_dividend_optimization_round8/baseline_no_tp"


def load_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ROUND7 = load_module(Path(__file__).with_name("quality_dividend_round7_takeprofit_backtest.py"), "quality_dividend_round8_round7")
ROUND6 = ROUND7.ROUND6
ROUND4 = ROUND7.ROUND4
BASE = ROUND7.BASE


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Round-8 high-dividend backtest with scale-out take-profit exits.")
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
        "--take-profit-mode",
        choices=["none", "trailing_full", "trailing_partial_hold", "trailing_partial_retrail"],
        default="none",
    )
    parser.add_argument("--tp-activate-return", type=float, default=0.15)
    parser.add_argument("--tp-trailing-drawdown", type=float, default=0.14)
    parser.add_argument("--partial-sell-fraction", type=float, default=0.5)
    return parser.parse_args()


def simulate_scaleout_period(
    price_store: BASE.PriceStore,
    code_weights: dict[str, float],
    start_trade_date: str,
    end_trade_date: str,
    capital: float,
    exposure: float,
    take_profit_mode: str,
    tp_activate_return: float,
    tp_trailing_drawdown: float,
    partial_sell_fraction: float,
    buy_cost_bps: float = 0.0,
    sell_cost_bps: float = 0.0,
    entry_slippage_bps: float = 0.0,
    exit_slippage_bps: float = 0.0,
) -> tuple[list[dict], float, list[str], dict[str, float], dict[str, dict[str, str | float | bool | int | None]]]:
    dates = price_store.segment_dates(start_trade_date, end_trade_date)
    if not dates:
        return [], capital, [], {}, {}

    codes = list(code_weights)
    bar_map = ROUND6.load_adjusted_bar_map(price_store, codes, start_trade_date, dates[-1])
    tradable = []
    for code in codes:
        series = bar_map.get(code, {})
        entry_date = None
        for trade_date in dates:
            if trade_date in series:
                entry_date = trade_date
                break
        if entry_date is None:
            continue
        bar = series[entry_date]
        entry_price = bar["open"] if bar["open"] not in (None, 0) else bar["close"]
        if entry_price in (None, 0):
            continue
        effective_entry = entry_price * (1 + entry_slippage_bps / 10000)
        tradable.append((code, entry_date, effective_entry))

    if not tradable:
        return [{"trade_date": trade_date, "nav": capital, "daily_return": 0.0} for trade_date in dates], capital, [], {}, {}

    tradable_codes = [item[0] for item in tradable]
    tradable_total = sum(code_weights[code] for code in tradable_codes)
    normalized_weights = {code: code_weights[code] / tradable_total for code in tradable_codes}

    cash_reserve = capital * (1 - exposure)
    invested_capital = capital * exposure * (1 - buy_cost_bps / 10000)
    state = {}
    for code, entry_date, effective_entry in tradable:
        allocation = invested_capital * normalized_weights[code]
        shares = allocation / effective_entry if effective_entry else 0.0
        state[code] = {
            "entry_date": entry_date,
            "entry_price": effective_entry,
            "shares": shares,
            "initial_shares": shares,
            "last_close": None,
            "peak_high": effective_entry,
            "armed": False,
            "arm_date": None,
            "position_closed": False,
            "exit_date": None,
            "exit_price": None,
            "exit_reason": None,
            "realized_cash": 0.0,
            "days_in_position": 0,
            "partial_exit_done": False,
            "partial_exit_date": None,
            "partial_exit_price": None,
            "partial_exit_reason": None,
            "tp_action_count": 0,
        }

    held_codes = sorted(tradable_codes)
    nav_rows = []
    prev_nav = capital
    timing_info = {}

    for trade_date in dates:
        position_value = 0.0
        is_exit_date = trade_date == dates[-1]
        for code in held_codes:
            info = state[code]
            if trade_date < info["entry_date"]:
                position_value += info["entry_price"] * info["shares"]
                continue

            if info["position_closed"]:
                position_value += info["realized_cash"]
                continue

            bar = bar_map.get(code, {}).get(trade_date)
            if bar is None:
                if info["last_close"] is not None:
                    position_value += info["realized_cash"] + info["shares"] * info["last_close"]
                else:
                    position_value += info["realized_cash"] + info["shares"] * info["entry_price"]
                continue

            if trade_date > info["entry_date"] and take_profit_mode != "none" and info["armed"]:
                stop_price = info["peak_high"] * (1 - tp_trailing_drawdown)
                open_price = bar["open"] if bar["open"] not in (None, 0) else bar["close"]
                low_price = bar["low"] if bar["low"] not in (None, 0) else bar["close"]
                fill_price = None
                if open_price not in (None, 0) and open_price <= stop_price:
                    fill_price = open_price
                elif low_price not in (None, 0) and low_price <= stop_price:
                    fill_price = stop_price
                if fill_price not in (None, 0):
                    effective_exit = fill_price * (1 - exit_slippage_bps / 10000) * (1 - sell_cost_bps / 10000)
                    if take_profit_mode == "trailing_full":
                        sold_shares = info["shares"]
                        info["shares"] = 0.0
                        info["position_closed"] = True
                        info["exit_date"] = trade_date
                        info["exit_price"] = effective_exit
                        info["exit_reason"] = "trailing_take_profit"
                        info["realized_cash"] += sold_shares * effective_exit
                        info["tp_action_count"] += 1
                        position_value += info["realized_cash"]
                        continue

                    if take_profit_mode in {"trailing_partial_hold", "trailing_partial_retrail"}:
                        if not info["partial_exit_done"]:
                            sold_shares = info["shares"] * partial_sell_fraction
                            info["shares"] -= sold_shares
                            info["realized_cash"] += sold_shares * effective_exit
                            info["partial_exit_done"] = True
                            info["partial_exit_date"] = trade_date
                            info["partial_exit_price"] = effective_exit
                            info["partial_exit_reason"] = "trailing_take_profit_partial"
                            info["tp_action_count"] += 1
                            if take_profit_mode == "trailing_partial_hold":
                                info["armed"] = False
                            else:
                                info["peak_high"] = effective_exit
                            position_value += info["realized_cash"] + info["shares"] * effective_exit
                            continue
                        elif take_profit_mode == "trailing_partial_retrail":
                            sold_shares = info["shares"]
                            info["shares"] = 0.0
                            info["position_closed"] = True
                            info["exit_date"] = trade_date
                            info["exit_price"] = effective_exit
                            info["exit_reason"] = "trailing_take_profit_final"
                            info["realized_cash"] += sold_shares * effective_exit
                            info["tp_action_count"] += 1
                            position_value += info["realized_cash"]
                            continue

            close_price = bar["close"]
            high_price = bar["high"]
            if close_price not in (None, 0):
                info["last_close"] = close_price
                info["days_in_position"] += 1
            if high_price not in (None, 0):
                info["peak_high"] = max(info["peak_high"], high_price)
                if take_profit_mode != "none" and not info["armed"] and high_price >= info["entry_price"] * (1 + tp_activate_return):
                    info["armed"] = True
                    info["arm_date"] = trade_date

            if is_exit_date:
                mark_price = (info["last_close"] or info["entry_price"]) * (1 - exit_slippage_bps / 10000) * (1 - sell_cost_bps / 10000)
                info["exit_date"] = trade_date
                info["exit_price"] = mark_price
                info["exit_reason"] = info["exit_reason"] or "scheduled_rebalance"
                info["realized_cash"] += info["shares"] * mark_price
                info["shares"] = 0.0
                info["position_closed"] = True
                position_value += info["realized_cash"]
            else:
                mark_price = info["last_close"] if info["last_close"] is not None else info["entry_price"]
                position_value += info["realized_cash"] + info["shares"] * mark_price

        value = cash_reserve + position_value
        if value == 0:
            value = prev_nav
        daily_return = 0.0 if not nav_rows else value / prev_nav - 1
        nav_rows.append({"trade_date": trade_date, "nav": value, "daily_return": daily_return})
        prev_nav = value

    for code, info in state.items():
        timing_info[code] = {
            "entry_date": info["entry_date"],
            "entry_price": info["entry_price"],
            "peak_high": info["peak_high"],
            "peak_return": None if info["peak_high"] in (None, 0) else info["peak_high"] / info["entry_price"] - 1,
            "tp_armed": info["arm_date"] is not None,
            "tp_arm_date": info["arm_date"],
            "partial_exit_done": info["partial_exit_done"],
            "partial_exit_date": info["partial_exit_date"],
            "partial_exit_price": info["partial_exit_price"],
            "partial_exit_reason": info["partial_exit_reason"],
            "exit_date": info["exit_date"],
            "exit_price": info["exit_price"],
            "exit_reason": info["exit_reason"],
            "days_in_position": info["days_in_position"],
            "tp_action_count": info["tp_action_count"],
        }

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
            nav_rows, current_capital, held_codes, applied_weights, timing_info = simulate_scaleout_period(
                price_store=price_store,
                code_weights=code_weights,
                start_trade_date=exec_date,
                end_trade_date=period_end,
                capital=current_capital,
                exposure=exposure,
                take_profit_mode=args.take_profit_mode,
                tp_activate_return=args.tp_activate_return,
                tp_trailing_drawdown=args.tp_trailing_drawdown,
                partial_sell_fraction=args.partial_sell_fraction,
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

            armed_count = 0
            partial_exit_count = 0
            full_early_exit_count = 0
            avg_tp_actions = []
            for row in selection["selected"]:
                extra = event_extras.get(row["code"], {})
                info = timing_info.get(row["code"], {})
                if info.get("tp_armed"):
                    armed_count += 1
                if info.get("partial_exit_done"):
                    partial_exit_count += 1
                if info.get("exit_reason") in {"trailing_take_profit", "trailing_take_profit_final"}:
                    full_early_exit_count += 1
                if info.get("tp_action_count") is not None:
                    avg_tp_actions.append(info["tp_action_count"])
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
                        "actual_entry_date": info.get("entry_date"),
                        "actual_entry_price": info.get("entry_price"),
                        "peak_return": info.get("peak_return"),
                        "tp_armed": info.get("tp_armed"),
                        "tp_arm_date": info.get("tp_arm_date"),
                        "partial_exit_done": info.get("partial_exit_done"),
                        "partial_exit_date": info.get("partial_exit_date"),
                        "partial_exit_price": info.get("partial_exit_price"),
                        "partial_exit_reason": info.get("partial_exit_reason"),
                        "actual_exit_date": info.get("exit_date"),
                        "actual_exit_price": info.get("exit_price"),
                        "exit_reason": info.get("exit_reason"),
                        "days_in_position": info.get("days_in_position"),
                        "tp_action_count": info.get("tp_action_count"),
                    }
                )

            rebalance_rows.append(
                {
                    "rebalance_date": stem,
                    "exec_date": exec_date,
                    "period_end": period_end,
                    "selected_count": len(selected_codes),
                    "tradable_count": len(held_codes),
                    "armed_count": armed_count,
                    "partial_exit_count": partial_exit_count,
                    "full_early_exit_count": full_early_exit_count,
                    "avg_tp_action_count": BASE.mean_ignore_none(avg_tp_actions),
                    "period_return": period_return,
                    "overlay_mode": args.overlay_mode,
                    "exposure": exposure,
                    "yield_trade_date": overlay_row.get("yield_trade_date"),
                    "cgb_2y": overlay_row.get("cgb_2y"),
                    "cgb_10y": overlay_row.get("cgb_10y"),
                    "cgb_spread_10y_2y": overlay_row.get("cgb_spread_10y_2y"),
                    "april_tilt_multiplier": args.april_event_tilt_multiplier,
                    "april_tilted_count": tilted_count,
                    "take_profit_mode": args.take_profit_mode,
                    "tp_activate_return": args.tp_activate_return,
                    "tp_trailing_drawdown": args.tp_trailing_drawdown,
                    "partial_sell_fraction": args.partial_sell_fraction,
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
                        "actual_entry_date": info.get("entry_date"),
                        "partial_exit_date": info.get("partial_exit_date"),
                        "actual_exit_date": info.get("exit_date"),
                        "peak_return": info.get("peak_return"),
                        "tp_armed": info.get("tp_armed"),
                        "partial_exit_done": info.get("partial_exit_done"),
                        "exit_reason": info.get("exit_reason"),
                        "tp_action_count": info.get("tp_action_count"),
                        "days_in_position": info.get("days_in_position"),
                    }
                )

        metrics = BASE.compute_metrics(portfolio_rows)
        yearly_returns = BASE.compute_yearly_returns(portfolio_rows)
        avg_exposure = BASE.mean_ignore_none([row["exposure"] for row in rebalance_rows])
        avg_armed_count = BASE.mean_ignore_none([row["armed_count"] for row in rebalance_rows])
        avg_partial_exit_count = BASE.mean_ignore_none([row["partial_exit_count"] for row in rebalance_rows])
        avg_full_early_exit_count = BASE.mean_ignore_none([row["full_early_exit_count"] for row in rebalance_rows])
        avg_tp_action_count = BASE.mean_ignore_none([row["avg_tp_action_count"] for row in rebalance_rows])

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
                "actual_entry_date",
                "partial_exit_date",
                "actual_exit_date",
                "peak_return",
                "tp_armed",
                "partial_exit_done",
                "exit_reason",
                "tp_action_count",
                "days_in_position",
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
                "armed_count",
                "partial_exit_count",
                "full_early_exit_count",
                "avg_tp_action_count",
                "period_return",
                "overlay_mode",
                "exposure",
                "yield_trade_date",
                "cgb_2y",
                "cgb_10y",
                "cgb_spread_10y_2y",
                "april_tilt_multiplier",
                "april_tilted_count",
                "take_profit_mode",
                "tp_activate_return",
                "tp_trailing_drawdown",
                "partial_sell_fraction",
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
                "actual_entry_date",
                "actual_entry_price",
                "peak_return",
                "tp_armed",
                "tp_arm_date",
                "partial_exit_done",
                "partial_exit_date",
                "partial_exit_price",
                "partial_exit_reason",
                "actual_exit_date",
                "actual_exit_price",
                "exit_reason",
                "days_in_position",
                "tp_action_count",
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
            "avg_armed_count": avg_armed_count,
            "avg_partial_exit_count": avg_partial_exit_count,
            "avg_full_early_exit_count": avg_full_early_exit_count,
            "avg_tp_action_count": avg_tp_action_count,
            "settings": {
                "selection_mode": "hard_filter",
                "overlay_mode": args.overlay_mode,
                "april_event_tilt_multiplier": args.april_event_tilt_multiplier,
                "april_event_window_days": args.april_event_window_days,
                "take_profit_mode": args.take_profit_mode,
                "tp_activate_return": args.tp_activate_return,
                "tp_trailing_drawdown": args.tp_trailing_drawdown,
                "partial_sell_fraction": args.partial_sell_fraction,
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
