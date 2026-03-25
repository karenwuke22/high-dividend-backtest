#!/usr/bin/env python3
import argparse
import csv
import importlib.util
import itertools
import json
from pathlib import Path


DEFAULT_OUTPUT_DIR = "results/strategy_combinations_equal_weight"
DEFAULT_DIVIDEND_NAV = "results/quality_dividend_merged/portfolio_nav.csv"
DEFAULT_STRATEGY_FILES = [
    "高质量股息数据/etf轮动.xlsx",
    "高质量股息数据/中信.xlsx",
    "高质量股息数据/小市值.xlsx",
]
FORCED_COMBO_STARTS = {
    "高股息": "2017-05-02",
    "etf轮动": "2018-01-02",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Enumerate equal-weight strategy combinations.")
    parser.add_argument("--dividend-nav", default=DEFAULT_DIVIDEND_NAV)
    parser.add_argument("--strategy-files", nargs="*", default=DEFAULT_STRATEGY_FILES)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--alignment", choices=["intersection", "union_cash"], default="union_cash")
    parser.add_argument("--min-size", type=int, default=1)
    parser.add_argument("--max-size", type=int, default=4)
    parser.add_argument("--global-start-date", default=None, help="Clip every combination to this YYYY-MM-DD date.")
    parser.add_argument("--disable-forced-starts", action="store_true", help="Disable per-strategy forced start rules.")
    return parser.parse_args()


def load_combo_module():
    module_path = Path(__file__).with_name("combine_strategy_portfolios.py")
    spec = importlib.util.spec_from_file_location("combo_mod", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pct_text(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value * 100:.2f}%"


def num_text(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.3f}"


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def apply_forced_start(dates: list[str], selected: tuple[str, ...]) -> list[str]:
    if not dates:
        return dates
    forced_starts = [FORCED_COMBO_STARTS[name] for name in selected if name in FORCED_COMBO_STARTS]
    if not forced_starts:
        return dates
    start_date = max(forced_starts)
    return [trade_date for trade_date in dates if trade_date >= start_date]


def apply_global_start(dates: list[str], start_date: str | None) -> list[str]:
    if not dates or not start_date:
        return dates
    return [trade_date for trade_date in dates if trade_date >= start_date]


def main() -> int:
    args = parse_args()
    combo = load_combo_module()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    strategy_sources = [("高股息", Path(args.dividend_nav))]
    strategy_sources.extend((path.stem, path) for path in map(Path, args.strategy_files))

    returns_map = {"高股息": combo.read_dividend_nav(Path(args.dividend_nav))}
    for name, path in strategy_sources[1:]:
        returns_map[name] = combo.read_strategy_curve(path)

    summary_rows = []
    combo_nav_dir = output_dir / "combo_navs"
    combo_nav_dir.mkdir(parents=True, exist_ok=True)

    names = [name for name, _ in strategy_sources]
    max_size = min(args.max_size, len(names))
    for size in range(args.min_size, max_size + 1):
        for selected in itertools.combinations(names, size):
            selected_map = {name: returns_map[name] for name in selected}
            dates = combo.align_dates(selected_map, args.alignment)
            if not args.disable_forced_starts:
                dates = apply_forced_start(dates, selected)
            dates = apply_global_start(dates, args.global_start_date)
            weights = {name: 1 / len(selected) for name in selected}
            nav_rows, _ = combo.build_combo_nav(selected_map, weights, dates, args.alignment)
            metrics = combo.compute_metrics(nav_rows)
            combo_name = " + ".join(selected)
            summary_rows.append(
                {
                    "combo_name": combo_name,
                    "strategy_count": len(selected),
                    "annualized_return": metrics["annualized_return"],
                    "annualized_volatility": metrics["annualized_volatility"],
                    "sharpe": metrics["sharpe"],
                    "max_drawdown": metrics["max_drawdown"],
                    "total_return": metrics["total_return"],
                    "start_date": dates[0] if dates else None,
                    "end_date": dates[-1] if dates else None,
                    "nav_points": len(dates),
                }
            )
            combo.write_csv(combo_nav_dir / f"{'_'.join(selected)}.csv", nav_rows, ["trade_date", "nav", "daily_return"])

    summary_rows.sort(
        key=lambda row: (
            row["strategy_count"],
            row["sharpe"] if row["sharpe"] is not None else float("-inf"),
            row["annualized_return"] if row["annualized_return"] is not None else float("-inf"),
        ),
        reverse=True,
    )

    write_csv(
        output_dir / "combination_summary.csv",
        summary_rows,
        [
            "combo_name",
            "strategy_count",
            "annualized_return",
            "annualized_volatility",
            "sharpe",
            "max_drawdown",
            "total_return",
            "start_date",
            "end_date",
            "nav_points",
        ],
    )

    pretty_rows = []
    for row in summary_rows:
        pretty_rows.append(
            {
                "组合": row["combo_name"],
                "策略数": row["strategy_count"],
                "年化收益": pct_text(row["annualized_return"]),
                "年化波动": pct_text(row["annualized_volatility"]),
                "夏普": num_text(row["sharpe"]),
                "最大回撤": pct_text(row["max_drawdown"]),
                "累计收益": pct_text(row["total_return"]),
                "开始日期": row["start_date"],
                "结束日期": row["end_date"],
            }
        )
    write_csv(
        output_dir / "combination_summary_pretty.csv",
        pretty_rows,
        ["组合", "策略数", "年化收益", "年化波动", "夏普", "最大回撤", "累计收益", "开始日期", "结束日期"],
    )

    lines = ["# 组合回测汇总", ""]
    for size in range(max_size, args.min_size - 1, -1):
        rows = [row for row in pretty_rows if row["策略数"] == size]
        if not rows:
            continue
        lines.append(f"## {size}策略组合")
        lines.append("")
        lines.append("| 组合 | 年化收益 | 年化波动 | 夏普 | 最大回撤 | 累计收益 | 开始日期 | 结束日期 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for row in rows:
            lines.append(
                f"| {row['组合']} | {row['年化收益']} | {row['年化波动']} | {row['夏普']} | {row['最大回撤']} | {row['累计收益']} | {row['开始日期']} | {row['结束日期']} |"
            )
        lines.append("")
    (output_dir / "combination_summary.md").write_text("\n".join(lines), encoding="utf-8")

    summary = {
        "strategy_names": names,
        "alignment": args.alignment,
        "global_start_date": args.global_start_date,
        "forced_starts_enabled": not args.disable_forced_starts,
        "combination_count": len(summary_rows),
        "output_dir": str(output_dir),
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
