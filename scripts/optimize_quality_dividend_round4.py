#!/usr/bin/env python3
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKTEST = ROOT / "scripts" / "quality_dividend_round4_backtest.py"
DEFAULT_OUTPUT_DIR = ROOT / "results" / "quality_dividend_optimization_round4"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run round4 experiments for hard-filter baseline enhancements.")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--price-db", default="market_data/market_data_merged.sqlite3")
    parser.add_argument("--round4-db", default="market_data/tushare_round4.sqlite3")
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument("--execution-lag-days", type=int, default=1)
    return parser.parse_args()


def run_variant(args: argparse.Namespace, name: str, overlay_mode: str, tilt_multiplier: float) -> dict:
    output_dir = Path(args.output_dir) / name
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
        overlay_mode,
        "--april-event-tilt-multiplier",
        str(tilt_multiplier),
    ]
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    summary = json.loads((output_dir / "summary.json").read_text(encoding="utf-8"))
    metrics = summary["metrics"]
    return {
        "variant": name,
        "overlay_mode": overlay_mode,
        "april_event_tilt_multiplier": tilt_multiplier,
        "annualized_return": metrics["annualized_return"],
        "annualized_volatility": metrics["annualized_volatility"],
        "sharpe": metrics["sharpe"],
        "max_drawdown": metrics["max_drawdown"],
        "total_return": metrics["total_return"],
        "avg_exposure": summary.get("avg_exposure"),
        "avg_april_tilted_count": summary.get("avg_april_tilted_count"),
    }


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def build_markdown(rows: list[dict]) -> str:
    ordered = sorted(rows, key=lambda item: (item["sharpe"] if item["sharpe"] is not None else float("-inf")), reverse=True)
    lines = ["# Round4 实验结果", ""]
    for row in ordered:
        lines.append(
            f"- `{row['variant']}`: ann_return=`{row['annualized_return']}`, ann_vol=`{row['annualized_volatility']}`, "
            f"sharpe=`{row['sharpe']}`, max_dd=`{row['max_drawdown']}`, avg_exposure=`{row['avg_exposure']}`, "
            f"avg_april_tilted_count=`{row['avg_april_tilted_count']}`"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    variants = [
        ("baseline_hard_filter", "baseline_full", 1.0),
        ("overlay_cgb_75", "low_10y_and_steep_75", 1.0),
        ("april_event_tilt_150", "baseline_full", 1.5),
        ("april_event_tilt_200", "baseline_full", 2.0),
        ("overlay_cgb_75_april_tilt_150", "low_10y_and_steep_75", 1.5),
        ("overlay_cgb_75_april_tilt_200", "low_10y_and_steep_75", 2.0),
    ]

    rows = [run_variant(args, name, overlay_mode, tilt_multiplier) for name, overlay_mode, tilt_multiplier in variants]
    fields = [
        "variant",
        "overlay_mode",
        "april_event_tilt_multiplier",
        "annualized_return",
        "annualized_volatility",
        "sharpe",
        "max_drawdown",
        "total_return",
        "avg_exposure",
        "avg_april_tilted_count",
    ]
    write_csv(output_dir / "experiment_comparison.csv", rows, fields)
    (output_dir / "experiment_comparison.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "experiment_comparison.md").write_text(build_markdown(rows), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
