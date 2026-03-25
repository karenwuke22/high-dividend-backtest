#!/usr/bin/env python3
import argparse
import csv
import importlib.util
import itertools
import json
import math
import statistics
from pathlib import Path


DEFAULT_OUTPUT_DIR = "results/strategy_weight_optimization"
DEFAULT_DIVIDEND_NAV = "results/quality_dividend_merged/portfolio_nav.csv"
DEFAULT_STRATEGY_FILES = [
    "高质量股息数据/etf轮动.xlsx",
    "高质量股息数据/中信.xlsx",
    "高质量股息数据/小市值.xlsx",
]
FORCED_COMBO_STARTS = {
    "etf轮动": "2018-01-02",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Search for high-Sharpe long-only strategy weights.")
    parser.add_argument("--dividend-nav", default=DEFAULT_DIVIDEND_NAV)
    parser.add_argument("--strategy-files", nargs="*", default=DEFAULT_STRATEGY_FILES)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--alignment", choices=["intersection", "union_cash"], default="union_cash")
    parser.add_argument("--min-size", type=int, default=2)
    parser.add_argument("--max-size", type=int, default=4)
    parser.add_argument("--coarse-step", type=int, default=5, help="Coarse grid step in percentage points.")
    parser.add_argument("--fine-step", type=int, default=1, help="Fine grid step in percentage points.")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--objective", choices=["sharpe", "min_drawdown"], default="sharpe")
    return parser.parse_args()


def load_module(filename: str, module_name: str):
    module_path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def pct_text(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value * 100:.2f}%"


def num_text(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.3f}"


def apply_forced_start(dates: list[str], selected: tuple[str, ...]) -> list[str]:
    if not dates:
        return dates
    forced_starts = [FORCED_COMBO_STARTS[name] for name in selected if name in FORCED_COMBO_STARTS]
    if not forced_starts:
        return dates
    start_date = max(forced_starts)
    return [trade_date for trade_date in dates if trade_date >= start_date]


def simplex_weights(parts: int, total: int = 100):
    if parts == 1:
        yield (total,)
        return
    for first in range(total + 1):
        for rest in simplex_weights(parts - 1, total - first):
            yield (first, *rest)


def neighbor_range(center: int, step: int, lower: int = 0, upper: int = 100) -> list[int]:
    return [value for value in range(max(lower, center - step), min(upper, center + step) + 1)]


def local_weight_grid(center: tuple[int, ...], fine_step: int):
    parts = len(center)
    if parts == 2:
        for a in neighbor_range(center[0], fine_step * 5):
            b = 100 - a
            if abs(b - center[1]) <= fine_step * 5:
                yield (a, b)
        return
    if parts == 3:
        for a in neighbor_range(center[0], fine_step * 5):
            for b in neighbor_range(center[1], fine_step * 5):
                c = 100 - a - b
                if c < 0 or c > 100:
                    continue
                if abs(c - center[2]) <= fine_step * 5:
                    yield (a, b, c)
        return
    if parts == 4:
        for a in neighbor_range(center[0], fine_step * 5):
            for b in neighbor_range(center[1], fine_step * 5):
                for c in neighbor_range(center[2], fine_step * 5):
                    d = 100 - a - b - c
                    if d < 0 or d > 100:
                        continue
                    if abs(d - center[3]) <= fine_step * 5:
                        yield (a, b, c, d)
        return
    raise ValueError(parts)


def coarse_grid(parts: int, coarse_step: int):
    units = 100 // coarse_step
    for weights in simplex_weights(parts, units):
        yield tuple(weight * coarse_step for weight in weights)


def compute_metrics_from_returns(daily_returns: list[float]) -> dict[str, float | None]:
    if not daily_returns:
        return {
            "annualized_return": None,
            "annualized_volatility": None,
            "sharpe": None,
            "max_drawdown": None,
            "total_return": None,
        }
    nav = 1.0
    navs = []
    for ret in daily_returns:
        nav *= 1 + ret
        navs.append(nav)
    total_return = navs[-1] - 1
    annualized_return = navs[-1] ** (252 / len(navs)) - 1 if navs[-1] > 0 else None
    annualized_volatility = None
    sharpe = None
    if len(daily_returns) >= 2:
        daily_std = statistics.pstdev(daily_returns)
        annualized_volatility = daily_std * math.sqrt(252)
        if daily_std > 0:
            sharpe = statistics.fmean(daily_returns) / daily_std * math.sqrt(252)
    running_max = navs[0]
    max_drawdown = 0.0
    for value in navs:
        running_max = max(running_max, value)
        drawdown = value / running_max - 1
        max_drawdown = min(max_drawdown, drawdown)
    return {
        "annualized_return": annualized_return,
        "annualized_volatility": annualized_volatility,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "total_return": total_return,
    }


def build_returns_matrix(names: tuple[str, ...], returns_map: dict[str, dict[str, float]], dates: list[str], alignment: str) -> list[list[float]]:
    matrix = []
    for name in names:
        series = returns_map[name]
        values = []
        for trade_date in dates:
            value = series.get(trade_date)
            if value is None:
                value = 0.0 if alignment == "union_cash" else None
            values.append(value)
        matrix.append(values)
    return matrix


def evaluate_weight_tuple(weight_tuple: tuple[int, ...], matrix: list[list[float]]) -> dict[str, float | None]:
    weights = [value / 100 for value in weight_tuple]
    daily_returns = []
    for day in range(len(matrix[0])):
        combo_ret = 0.0
        for idx, weight in enumerate(weights):
            combo_ret += weight * matrix[idx][day]
        daily_returns.append(combo_ret)
    return compute_metrics_from_returns(daily_returns)


def metrics_score(metrics: dict[str, float | None], objective: str) -> tuple[float, float, float]:
    sharpe = metrics["sharpe"] if metrics["sharpe"] is not None else float("-inf")
    annualized_return = metrics["annualized_return"] if metrics["annualized_return"] is not None else float("-inf")
    max_drawdown = metrics["max_drawdown"] if metrics["max_drawdown"] is not None else float("-inf")
    if objective == "sharpe":
        return (sharpe, annualized_return, max_drawdown)
    if objective == "min_drawdown":
        return (max_drawdown, sharpe, annualized_return)
    raise ValueError(objective)


def search_best_weights(
    names: tuple[str, ...],
    matrix: list[list[float]],
    coarse_step: int,
    fine_step: int,
    objective: str,
) -> dict:
    candidates = []
    seen = set()
    for weight_tuple in coarse_grid(len(names), coarse_step):
        if all(weight == 0 for weight in weight_tuple):
            continue
        metrics = evaluate_weight_tuple(weight_tuple, matrix)
        candidates.append((metrics_score(metrics, objective), weight_tuple, metrics))
    candidates.sort(reverse=True)
    top_centers = candidates[:5]

    best = None
    for _, center, _ in top_centers:
        for weight_tuple in local_weight_grid(center, fine_step):
            if weight_tuple in seen or sum(weight_tuple) != 100 or all(weight == 0 for weight in weight_tuple):
                continue
            seen.add(weight_tuple)
            metrics = evaluate_weight_tuple(weight_tuple, matrix)
            score = metrics_score(metrics, objective)
            if best is None or score > best["score"]:
                best = {
                    "score": score,
                    "weights": weight_tuple,
                    "metrics": metrics,
                }
    if best is None:
        _, weight_tuple, metrics = candidates[0]
        best = {"score": metrics_score(metrics, objective), "weights": weight_tuple, "metrics": metrics}
    return best


def main() -> int:
    args = parse_args()
    combo = load_module("combine_strategy_portfolios.py", "combo_mod")
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    strategy_sources = [("高股息", Path(args.dividend_nav))]
    strategy_sources.extend((path.stem, path) for path in map(Path, args.strategy_files))
    returns_map = {"高股息": combo.read_dividend_nav(Path(args.dividend_nav))}
    for name, path in strategy_sources[1:]:
        returns_map[name] = combo.read_strategy_curve(path)

    names_all = [name for name, _ in strategy_sources]
    combo_rows = []
    max_size = min(args.max_size, len(names_all))
    for size in range(args.min_size, max_size + 1):
        for selected in itertools.combinations(names_all, size):
            selected_map = {name: returns_map[name] for name in selected}
            dates = combo.align_dates(selected_map, args.alignment)
            dates = apply_forced_start(dates, selected)
            matrix = build_returns_matrix(selected, returns_map, dates, args.alignment)
            best = search_best_weights(selected, matrix, args.coarse_step, args.fine_step, args.objective)
            row = {
                "combo_name": " + ".join(selected),
                "strategy_count": len(selected),
                "start_date": dates[0] if dates else None,
                "end_date": dates[-1] if dates else None,
                "nav_points": len(dates),
                "weights": json.dumps({name: weight / 100 for name, weight in zip(selected, best["weights"])}, ensure_ascii=False),
                **best["metrics"],
            }
            combo_rows.append(row)

    combo_rows.sort(key=lambda row: metrics_score(row, args.objective), reverse=True)

    write_csv(
        output_dir / "optimized_weights_summary.csv",
        combo_rows,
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
            "weights",
        ],
    )

    pretty_rows = []
    for row in combo_rows:
        pretty_rows.append(
            {
                "组合": row["combo_name"],
                "策略数": row["strategy_count"],
                "最优权重": row["weights"],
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
        output_dir / "optimized_weights_pretty.csv",
        pretty_rows,
        ["组合", "策略数", "最优权重", "年化收益", "年化波动", "夏普", "最大回撤", "累计收益", "开始日期", "结束日期"],
    )

    top_rows = pretty_rows[: args.top_k]
    report_title = "夏普最优权重组合" if args.objective == "sharpe" else "最小回撤权重组合"
    lines = [f"# {report_title}", ""]
    lines.append("| 排名 | 组合 | 最优权重 | 年化收益 | 年化波动 | 夏普 | 最大回撤 | 累计收益 | 开始日期 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for idx, row in enumerate(top_rows, start=1):
        lines.append(
            f"| {idx} | {row['组合']} | {row['最优权重']} | {row['年化收益']} | {row['年化波动']} | {row['夏普']} | {row['最大回撤']} | {row['累计收益']} | {row['开始日期']} |"
        )
    (output_dir / "top_sharpe_report.md").write_text("\n".join(lines), encoding="utf-8")

    summary = {
        "alignment": args.alignment,
        "coarse_step": args.coarse_step,
        "fine_step": args.fine_step,
        "top_k": args.top_k,
        "objective": args.objective,
        "combination_count": len(combo_rows),
        "output_dir": str(output_dir),
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
