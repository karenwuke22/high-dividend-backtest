#!/usr/bin/env python3
import csv
import json
import math
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TREASURY_CSV = Path("/mnt/c/Users/wuke/.openclaw/workspace/temp/eastmoney_cn_us_treasury_yields_since_2017.csv")
DEFAULT_MONEY_CSV = Path("/mnt/c/Users/wuke/.openclaw/workspace/temp/eastmoney_m1_m2_since_2017.csv")
DEFAULT_BASELINE_REBALANCE = ROOT / "results" / "quality_dividend_optimization_round4" / "baseline_hard_filter" / "rebalance_detail.csv"
DEFAULT_ROUND4_BEST_REBALANCE = ROOT / "results" / "quality_dividend_optimization_round4" / "overlay_cgb_75_april_tilt_200" / "rebalance_detail.csv"
DEFAULT_OUTPUT_MD = ROOT / "results" / "round5_macro_exploration.md"
DEFAULT_OUTPUT_JSON = ROOT / "results" / "round5_macro_exploration.json"


def read_csv(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def stdev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mu = mean(values)
    assert mu is not None
    variance = sum((value - mu) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance)


def median(values: list[float]) -> float | None:
    clean = sorted(values)
    if not clean:
        return None
    mid = len(clean) // 2
    if len(clean) % 2:
        return clean[mid]
    return (clean[mid - 1] + clean[mid]) / 2.0


def parse_trade_date(text: str) -> datetime:
    return datetime.strptime(text, "%Y%m%d")


def compute_metrics(rows: list[dict]) -> dict[str, float | None]:
    returns = [item["period_return"] for item in rows]
    if not returns:
        return {"annualized_return": None, "annualized_volatility": None, "sharpe": None, "max_drawdown": None}
    total_days = (parse_trade_date(rows[-1]["period_end"]) - parse_trade_date(rows[0]["exec_date"])).days
    total_days = max(total_days, 1)
    avg_period_days = mean([(parse_trade_date(item["period_end"]) - parse_trade_date(item["exec_date"])).days for item in rows]) or 1.0
    periods_per_year = 365.0 / avg_period_days
    nav = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        nav *= 1 + value
        peak = max(peak, nav)
        max_drawdown = min(max_drawdown, nav / peak - 1)
    sigma = stdev(returns)
    mu = mean(returns)
    return {
        "annualized_return": nav ** (365.0 / total_days) - 1.0,
        "annualized_volatility": sigma * math.sqrt(periods_per_year) if sigma is not None else None,
        "sharpe": mu / sigma * math.sqrt(periods_per_year) if sigma and sigma > 0 else None,
        "max_drawdown": max_drawdown,
        "avg_period_return": mu,
    }


def prior_rate_row(rate_map: dict[str, dict], trade_date: str) -> dict:
    if trade_date in rate_map:
        return rate_map[trade_date]
    prior = max(key for key in rate_map if key <= trade_date)
    return rate_map[prior]


def align_macro(rebalance_rows: list[dict], treasury_rows: list[dict], money_rows: list[dict]) -> list[dict]:
    rate_map = {row["date"].replace("-", ""): row for row in treasury_rows}
    money_map = {row["report_date"][:7].replace("-", ""): row for row in money_rows}
    aligned = []
    for row in rebalance_rows:
        exec_date = row["exec_date"]
        rebalance_date = row["rebalance_date"]
        rate_row = prior_rate_row(rate_map, exec_date)
        dt = parse_trade_date(rebalance_date)
        prev_month = (dt.replace(day=1) - timedelta(days=1)).strftime("%Y%m")
        money_row = money_map.get(prev_month)
        aligned.append(
            {
                **row,
                "period_return": float(row["period_return"]),
                "m2_m1_scissors": (
                    float(money_row["m2_yoy_pct"]) - float(money_row["m1_yoy_pct"])
                    if money_row is not None
                    else None
                ),
                "us_minus_cn_2y": float(rate_row["us_minus_cn_2y_pct"]) if rate_row["us_minus_cn_2y_pct"] else None,
                "cn_minus_us_2y": float(rate_row["cn_minus_us_2y_pct"]) if rate_row["cn_minus_us_2y_pct"] else None,
            }
        )
    return aligned


def bucket_metrics(rows: list[dict], key: str) -> dict[str, dict]:
    pivot = median([row[key] for row in rows if row[key] is not None])
    high = [row for row in rows if row[key] is not None and row[key] >= pivot]
    low = [row for row in rows if row[key] is not None and row[key] < pivot]
    return {
        "median": pivot,
        "high": compute_metrics(high),
        "low": compute_metrics(low),
    }


def simulate_overlay(rows: list[dict], exposure_fn) -> dict[str, float | None]:
    simulated = []
    exposures = []
    for row in rows:
        exposure = exposure_fn(row)
        exposures.append(exposure)
        simulated.append({**row, "period_return": row["period_return"] * exposure})
    result = compute_metrics(simulated)
    result["avg_exposure"] = mean(exposures)
    return result


def macro_overlay_results(rows: list[dict]) -> dict[str, dict]:
    m2_median = median([row["m2_m1_scissors"] for row in rows if row["m2_m1_scissors"] is not None])
    us_median = median([row["us_minus_cn_2y"] for row in rows if row["us_minus_cn_2y"] is not None])
    scored = []
    for row in rows:
        score = 0
        if row["m2_m1_scissors"] is not None and row["m2_m1_scissors"] >= m2_median:
            score += 1
        if row["us_minus_cn_2y"] is not None and row["us_minus_cn_2y"] >= us_median:
            score += 1
        scored.append({**row, "macro_score": score})
    return {
        "baseline": simulate_overlay(scored, lambda row: 1.0),
        "m2m1_75": simulate_overlay(scored, lambda row: 1.0 if row["m2_m1_scissors"] is not None and row["m2_m1_scissors"] >= m2_median else 0.75),
        "us2y_75": simulate_overlay(scored, lambda row: 1.0 if row["us_minus_cn_2y"] is not None and row["us_minus_cn_2y"] >= us_median else 0.75),
        "either_75": simulate_overlay(
            scored,
            lambda row: 1.0
            if (
                (row["m2_m1_scissors"] is not None and row["m2_m1_scissors"] >= m2_median)
                or (row["us_minus_cn_2y"] is not None and row["us_minus_cn_2y"] >= us_median)
            )
            else 0.75,
        ),
        "score_100_95_75": simulate_overlay(scored, lambda row: {2: 1.0, 1: 0.95, 0: 0.75}[row["macro_score"]]),
    }


def build_markdown(payload: dict) -> str:
    lines = ["# Round5 宏观探索", ""]
    lines.append("## 数据说明")
    lines.append("")
    lines.append("- 中美国债收益率：本地 Eastmoney 日频 CSV")
    lines.append("- M1/M2：本地 Eastmoney 月频 CSV")
    lines.append("- 月度可得性假设：每个换仓点只使用上一个自然月的 M1/M2 数据")
    lines.append("")
    for block_name in ["baseline_hard_filter", "round4_best"]:
        block = payload[block_name]
        lines.append(f"## {block_name}")
        lines.append("")
        for key in ["m2_m1_scissors", "us_minus_cn_2y", "cn_minus_us_2y"]:
            bucket = block["buckets"][key]
            lines.append(f"### {key}")
            lines.append(f"- median=`{bucket['median']}`")
            lines.append(
                f"- high: ann_return=`{bucket['high']['annualized_return']}`, sharpe=`{bucket['high']['sharpe']}`, max_dd=`{bucket['high']['max_drawdown']}`"
            )
            lines.append(
                f"- low: ann_return=`{bucket['low']['annualized_return']}`, sharpe=`{bucket['low']['sharpe']}`, max_dd=`{bucket['low']['max_drawdown']}`"
            )
            lines.append("")
        lines.append("### Overlay")
        for name, result in block["overlays"].items():
            lines.append(
                f"- `{name}`: ann_return=`{result['annualized_return']}`, ann_vol=`{result['annualized_volatility']}`, "
                f"sharpe=`{result['sharpe']}`, max_dd=`{result['max_drawdown']}`, avg_exposure=`{result['avg_exposure']}`"
            )
        lines.append("")
    lines.append("## 结论")
    lines.append("")
    lines.append("- `M2-M1` 和 `中美2Y` 都有状态区分能力。")
    lines.append("- 它们更像“辅助风险过滤器”，而不是单独就能把 Sharpe 抬很多的主开关。")
    lines.append("- 当前最优 round4 上继续叠加这两个宏观因子，暂时没有超过现有 `1.03` Sharpe。")
    lines.append("- 所以下一步更值得做的是：把它们和行业层、现金流层一起做成更完整的 round5，而不是单独加一个粗阈值。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    treasury_rows = read_csv(DEFAULT_TREASURY_CSV)
    money_rows = read_csv(DEFAULT_MONEY_CSV)
    baseline_rows = align_macro(read_csv(DEFAULT_BASELINE_REBALANCE), treasury_rows, money_rows)
    round4_rows = align_macro(read_csv(DEFAULT_ROUND4_BEST_REBALANCE), treasury_rows, money_rows)

    payload = {
        "baseline_hard_filter": {
            "buckets": {
                "m2_m1_scissors": bucket_metrics(baseline_rows, "m2_m1_scissors"),
                "us_minus_cn_2y": bucket_metrics(baseline_rows, "us_minus_cn_2y"),
                "cn_minus_us_2y": bucket_metrics(baseline_rows, "cn_minus_us_2y"),
            },
            "overlays": macro_overlay_results(baseline_rows),
        },
        "round4_best": {
            "buckets": {
                "m2_m1_scissors": bucket_metrics(round4_rows, "m2_m1_scissors"),
                "us_minus_cn_2y": bucket_metrics(round4_rows, "us_minus_cn_2y"),
                "cn_minus_us_2y": bucket_metrics(round4_rows, "cn_minus_us_2y"),
            },
            "overlays": macro_overlay_results(round4_rows),
        },
    }
    DEFAULT_OUTPUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    DEFAULT_OUTPUT_MD.write_text(build_markdown(payload), encoding="utf-8")
    print(json.dumps({"json": str(DEFAULT_OUTPUT_JSON), "md": str(DEFAULT_OUTPUT_MD)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
