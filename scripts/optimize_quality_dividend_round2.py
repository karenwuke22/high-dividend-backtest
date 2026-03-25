#!/usr/bin/env python3
import argparse
import csv
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace


DEFAULT_OUTPUT_ROOT = "results/quality_dividend_optimization_round2"

EXPERIMENTS = [
    {
        "name": "r2_core_top20",
        "top_n": 20,
        "revenue_growth_cap": 25.0,
        "eps_growth_cap": 80.0,
        "roe_min": 8.0,
        "roe_max": 20.0,
        "roe_change_min": -0.05,
        "roe_change_max": 0.15,
        "price_vol_exclude_quantile": 0.8,
        "roe_vol_exclude_quantile": 0.8,
    },
    {
        "name": "r2_core_top25",
        "top_n": 25,
        "revenue_growth_cap": 25.0,
        "eps_growth_cap": 80.0,
        "roe_min": 8.0,
        "roe_max": 20.0,
        "roe_change_min": -0.05,
        "roe_change_max": 0.15,
        "price_vol_exclude_quantile": 0.8,
        "roe_vol_exclude_quantile": 0.8,
    },
    {
        "name": "r2_relaxed_growth_top20",
        "top_n": 20,
        "revenue_growth_cap": 30.0,
        "eps_growth_cap": 100.0,
        "roe_min": 8.0,
        "roe_max": 20.0,
        "roe_change_min": -0.05,
        "roe_change_max": 0.15,
        "price_vol_exclude_quantile": 0.8,
        "roe_vol_exclude_quantile": 0.8,
    },
    {
        "name": "r2_relaxed_growth_top25",
        "top_n": 25,
        "revenue_growth_cap": 30.0,
        "eps_growth_cap": 100.0,
        "roe_min": 8.0,
        "roe_max": 20.0,
        "roe_change_min": -0.05,
        "roe_change_max": 0.15,
        "price_vol_exclude_quantile": 0.8,
        "roe_vol_exclude_quantile": 0.8,
    },
]


def load_backtest_module():
    script_path = Path(__file__).with_name("quality_dividend_round2_backtest.py")
    spec = importlib.util.spec_from_file_location("quality_dividend_round2_backtest", script_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run round-2 optimization experiments for the quality dividend strategy.")
    parser.add_argument("--primary-data-dir", default="高质量股息数据_补列修复")
    parser.add_argument("--fallback-data-dir", default="高质量股息数据")
    parser.add_argument("--price-db", default="market_data/market_data_merged.sqlite3")
    parser.add_argument("--output-root", default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--start-date", default="20170430")
    parser.add_argument("--end-date", default="20251031")
    parser.add_argument("--payout-min", type=float, default=30.0)
    parser.add_argument("--revenue-growth-min", type=float, default=0.0)
    parser.add_argument("--eps-growth-min", type=float, default=0.0)
    parser.add_argument("--vol-score-target-quantile", type=float, default=0.35)
    parser.add_argument("--vol-score-half-width", type=float, default=0.35)
    parser.add_argument("--execution-lag-days", type=int, default=1)
    parser.add_argument("--buy-cost-bps", type=float, default=0.0)
    parser.add_argument("--sell-cost-bps", type=float, default=0.0)
    parser.add_argument("--entry-slippage-bps", type=float, default=0.0)
    parser.add_argument("--exit-slippage-bps", type=float, default=0.0)
    return parser.parse_args()


def format_pct(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value:.2%}"


def format_float(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "N/A"
    return f"{value:.{digits}f}"


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def load_round1_baseline() -> dict | None:
    baseline_path = Path("results/quality_dividend_optimization_round1/experiment_comparison.csv")
    if not baseline_path.exists():
        return None
    with baseline_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if row["name"] == "hard_filter_t1":
                return row
    return None


def run_experiment(module, base_args: argparse.Namespace, config: dict, output_root: Path) -> dict:
    output_dir = output_root / config["name"]
    args = SimpleNamespace(
        primary_data_dir=base_args.primary_data_dir,
        fallback_data_dir=base_args.fallback_data_dir,
        price_db=base_args.price_db,
        output_dir=str(output_dir),
        start_date=base_args.start_date,
        end_date=base_args.end_date,
        top_n=config["top_n"],
        payout_min=base_args.payout_min,
        revenue_growth_min=base_args.revenue_growth_min,
        revenue_growth_cap=config["revenue_growth_cap"],
        eps_growth_min=base_args.eps_growth_min,
        eps_growth_cap=config["eps_growth_cap"],
        roe_min=config["roe_min"],
        roe_max=config["roe_max"],
        roe_change_min=config["roe_change_min"],
        roe_change_max=config["roe_change_max"],
        price_vol_exclude_quantile=config["price_vol_exclude_quantile"],
        roe_vol_exclude_quantile=config["roe_vol_exclude_quantile"],
        vol_score_target_quantile=base_args.vol_score_target_quantile,
        vol_score_half_width=base_args.vol_score_half_width,
        execution_lag_days=base_args.execution_lag_days,
        buy_cost_bps=base_args.buy_cost_bps,
        sell_cost_bps=base_args.sell_cost_bps,
        entry_slippage_bps=base_args.entry_slippage_bps,
        exit_slippage_bps=base_args.exit_slippage_bps,
    )
    result = module.run_backtest(args)
    diagnostic = json.loads((output_dir / "diagnostic_summary.json").read_text(encoding="utf-8"))
    return {
        "name": config["name"],
        "annualized_return": result["metrics"]["annualized_return"],
        "annualized_volatility": result["metrics"]["annualized_volatility"],
        "sharpe": result["metrics"]["sharpe"],
        "max_drawdown": result["metrics"]["max_drawdown"],
        "total_return": result["metrics"]["total_return"],
        "avg_selected_count": diagnostic["selection_count_stats"]["mean"],
        "avg_turnover_prev_base": diagnostic["turnover_stats"]["mean_prev_base"],
        "period_win_rate": diagnostic["period_return_stats"]["win_rate"],
        "top_n": config["top_n"],
        "revenue_growth_cap": config["revenue_growth_cap"],
        "eps_growth_cap": config["eps_growth_cap"],
        "roe_min": config["roe_min"],
        "roe_max": config["roe_max"],
        "roe_change_min": config["roe_change_min"],
        "roe_change_max": config["roe_change_max"],
        "price_vol_exclude_quantile": config["price_vol_exclude_quantile"],
        "roe_vol_exclude_quantile": config["roe_vol_exclude_quantile"],
        "output_dir": str(output_dir),
    }


def build_markdown(rows: list[dict], args: argparse.Namespace, baseline: dict | None) -> str:
    best_sharpe = max(rows, key=lambda row: row["sharpe"] if row["sharpe"] is not None else float("-inf"))
    best_drawdown = max(rows, key=lambda row: row["max_drawdown"] if row["max_drawdown"] is not None else float("-inf"))
    best_return = max(rows, key=lambda row: row["annualized_return"] if row["annualized_return"] is not None else float("-inf"))

    lines = [
        "# Round 2 Quality Dividend Optimization",
        "",
        "## Settings",
        f"- Start date: {args.start_date}",
        f"- End date: {args.end_date}",
        f"- Execution lag days: {args.execution_lag_days}",
        f"- Buy cost / sell cost (bps): {args.buy_cost_bps} / {args.sell_cost_bps}",
        f"- Entry slippage / exit slippage (bps): {args.entry_slippage_bps} / {args.exit_slippage_bps}",
        "",
        "## Data Availability",
        "- Missing in current data: `dividend_stability_3y`, `dividend_coverage_cashflow`",
        "- Current profit-growth proxy: `eps_growth_latest` is used as the available proxy for `扣非净利润增速`",
        "",
        "## Best Variants",
        f"- Highest annualized return: `{best_return['name']}` -> {format_pct(best_return['annualized_return'])}",
        f"- Highest Sharpe: `{best_sharpe['name']}` -> {format_float(best_sharpe['sharpe'])}",
        f"- Smallest drawdown: `{best_drawdown['name']}` -> {format_pct(best_drawdown['max_drawdown'])}",
    ]
    if baseline is not None:
        lines.extend(
            [
                "",
                "## Round 1 Baseline Reference",
                f"- `hard_filter_t1`: ann_return={format_pct(float(baseline['annualized_return']))}, "
                f"vol={format_pct(float(baseline['annualized_volatility']))}, "
                f"sharpe={format_float(float(baseline['sharpe']))}, "
                f"max_dd={format_pct(float(baseline['max_drawdown']))}",
            ]
        )

    lines.extend(["", "## Experiments"])
    for row in rows:
        lines.append(
            f"- `{row['name']}`: ann_return={format_pct(row['annualized_return'])}, "
            f"vol={format_pct(row['annualized_volatility'])}, sharpe={format_float(row['sharpe'])}, "
            f"max_dd={format_pct(row['max_drawdown'])}, avg_selected={format_float(row['avg_selected_count'], 2)}, "
            f"turnover={format_pct(row['avg_turnover_prev_base'])}, output=`{row['output_dir']}`"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    args = parse_args()
    output_root = Path(args.output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    module = load_backtest_module()
    baseline = load_round1_baseline()

    rows = [run_experiment(module, args, config, output_root) for config in EXPERIMENTS]
    rows.sort(key=lambda item: (item["sharpe"] is not None, item["sharpe"]), reverse=True)

    fields = [
        "name",
        "annualized_return",
        "annualized_volatility",
        "sharpe",
        "max_drawdown",
        "total_return",
        "avg_selected_count",
        "avg_turnover_prev_base",
        "period_win_rate",
        "top_n",
        "revenue_growth_cap",
        "eps_growth_cap",
        "roe_min",
        "roe_max",
        "roe_change_min",
        "roe_change_max",
        "price_vol_exclude_quantile",
        "roe_vol_exclude_quantile",
        "output_dir",
    ]
    write_csv(output_root / "experiment_comparison.csv", rows, fields)
    (output_root / "experiment_comparison.json").write_text(
        json.dumps({"settings": vars(args), "experiments": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output_root / "experiment_comparison.md").write_text(build_markdown(rows, args, baseline), encoding="utf-8")
    print(json.dumps({"output_root": str(output_root), "experiment_count": len(rows)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
