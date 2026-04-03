#!/usr/bin/env python3
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKTEST = ROOT / "scripts" / "quality_dividend_round8_scaleout_backtest.py"
DEFAULT_OUTPUT_DIR = ROOT / "results" / "quality_dividend_optimization_round8"


EXPERIMENTS = [
    {"name": "baseline_no_tp", "take_profit_mode": "none", "tp_activate_return": 0.15, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 0.5},
    {"name": "full_15_14", "take_profit_mode": "trailing_full", "tp_activate_return": 0.15, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 0.5},
    {"name": "partial_hold_15_14_f50", "take_profit_mode": "trailing_partial_hold", "tp_activate_return": 0.15, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 0.5},
    {"name": "partial_hold_12_14_f50", "take_profit_mode": "trailing_partial_hold", "tp_activate_return": 0.12, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 0.5},
    {"name": "partial_hold_18_14_f50", "take_profit_mode": "trailing_partial_hold", "tp_activate_return": 0.18, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 0.5},
    {"name": "partial_hold_15_14_f33", "take_profit_mode": "trailing_partial_hold", "tp_activate_return": 0.15, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 1 / 3},
    {"name": "partial_hold_15_14_f67", "take_profit_mode": "trailing_partial_hold", "tp_activate_return": 0.15, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 2 / 3},
    {"name": "partial_retrail_15_14_f50", "take_profit_mode": "trailing_partial_retrail", "tp_activate_return": 0.15, "tp_trailing_drawdown": 0.14, "partial_sell_fraction": 0.5},
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run round8 scale-out take-profit experiments.")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--price-db", default="market_data/market_data_merged.sqlite3")
    parser.add_argument("--round4-db", default="market_data/tushare_round4.sqlite3")
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument("--execution-lag-days", type=int, default=1)
    parser.add_argument("--overlay-mode", default="low_10y_75")
    parser.add_argument("--april-event-tilt-multiplier", type=float, default=12.0)
    parser.add_argument("--april-event-window-days", type=int, default=20)
    return parser.parse_args()


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def build_markdown(rows: list[dict]) -> str:
    ordered = sorted(rows, key=lambda item: (item["sharpe"] if item["sharpe"] is not None else float("-inf")), reverse=True)
    lines = ["# Round8 分批止盈实验", ""]
    for row in ordered:
        lines.append(
            f"- `{row['variant']}`: ann_return=`{row['annualized_return']}`, ann_vol=`{row['annualized_volatility']}`, "
            f"sharpe=`{row['sharpe']}`, max_dd=`{row['max_drawdown']}`, avg_partial_exit_count=`{row['avg_partial_exit_count']}`, "
            f"avg_full_early_exit_count=`{row['avg_full_early_exit_count']}`, output=`{row['output_dir']}`"
        )
    lines.append("")
    return "\n".join(lines)


def run_variant(args: argparse.Namespace, config: dict) -> dict:
    output_dir = Path(args.output_dir) / config["name"]
    cmd = [
        sys.executable,
        str(BACKTEST),
        "--output-dir",
        str(output_dir),
        "--price-db",
        args.price_db,
        "--round4-db",
        args.round4_db,
        "--start-date",
        args.start_date,
        "--end-date",
        args.end_date,
        "--execution-lag-days",
        str(args.execution_lag_days),
        "--overlay-mode",
        args.overlay_mode,
        "--april-event-tilt-multiplier",
        str(args.april_event_tilt_multiplier),
        "--april-event-window-days",
        str(args.april_event_window_days),
        "--take-profit-mode",
        config["take_profit_mode"],
        "--tp-activate-return",
        str(config["tp_activate_return"]),
        "--tp-trailing-drawdown",
        str(config["tp_trailing_drawdown"]),
        "--partial-sell-fraction",
        str(config["partial_sell_fraction"]),
    ]
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    summary = json.loads((output_dir / "summary.json").read_text(encoding="utf-8"))
    metrics = summary["metrics"]
    return {
        "variant": config["name"],
        "take_profit_mode": config["take_profit_mode"],
        "tp_activate_return": config["tp_activate_return"],
        "tp_trailing_drawdown": config["tp_trailing_drawdown"],
        "partial_sell_fraction": config["partial_sell_fraction"],
        "annualized_return": metrics["annualized_return"],
        "annualized_volatility": metrics["annualized_volatility"],
        "sharpe": metrics["sharpe"],
        "max_drawdown": metrics["max_drawdown"],
        "total_return": metrics["total_return"],
        "avg_exposure": summary.get("avg_exposure"),
        "avg_armed_count": summary.get("avg_armed_count"),
        "avg_partial_exit_count": summary.get("avg_partial_exit_count"),
        "avg_full_early_exit_count": summary.get("avg_full_early_exit_count"),
        "avg_tp_action_count": summary.get("avg_tp_action_count"),
        "output_dir": str(output_dir),
    }


def main() -> int:
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = [run_variant(args, config) for config in EXPERIMENTS]
    rows.sort(key=lambda item: (item["sharpe"] is not None, item["sharpe"]), reverse=True)
    fields = [
        "variant",
        "take_profit_mode",
        "tp_activate_return",
        "tp_trailing_drawdown",
        "partial_sell_fraction",
        "annualized_return",
        "annualized_volatility",
        "sharpe",
        "max_drawdown",
        "total_return",
        "avg_exposure",
        "avg_armed_count",
        "avg_partial_exit_count",
        "avg_full_early_exit_count",
        "avg_tp_action_count",
        "output_dir",
    ]
    write_csv(output_dir / "experiment_comparison.csv", rows, fields)
    (output_dir / "experiment_comparison.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "experiment_comparison.md").write_text(build_markdown(rows), encoding="utf-8")
    print(json.dumps({"output_dir": str(output_dir), "experiment_count": len(rows)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
