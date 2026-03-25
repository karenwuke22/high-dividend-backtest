#!/usr/bin/env python3
import csv
import json
import math
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SUMMARY_CSV = ROOT / "results" / "quality_dividend_optimization_round1" / "hard_filter_t1" / "holding_period_summary.csv"
DEFAULT_RETURNS_CSV = ROOT / "results" / "quality_dividend_optimization_round1" / "hard_filter_t1" / "holding_period_returns.csv"
DEFAULT_DB = ROOT / "market_data" / "tushare_round4.sqlite3"
DEFAULT_OUTPUT_MD = ROOT / "results" / "round4_incremental_exploration.md"
DEFAULT_OUTPUT_JSON = ROOT / "results" / "round4_incremental_exploration.json"


def parse_date(text: str) -> datetime:
    return datetime.strptime(text, "%Y%m%d")


def read_csv_rows(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def to_float(value: str) -> float | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    return float(value)


def median(values: list[float]) -> float | None:
    clean = sorted(values)
    if not clean:
        return None
    n = len(clean)
    mid = n // 2
    if n % 2:
        return clean[mid]
    return (clean[mid - 1] + clean[mid]) / 2.0


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def stdev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mu = mean(values)
    assert mu is not None
    variance = sum((value - mu) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance)


def summarize_returns(periods: list[dict]) -> dict[str, float | int | None]:
    if not periods:
        return {
            "count": 0,
            "avg_period_return": None,
            "win_rate": None,
            "annualized_return": None,
            "annualized_volatility": None,
            "sharpe": None,
            "max_drawdown": None,
            "total_return": None,
        }
    returns = [period["portfolio_period_return"] for period in periods]
    total_days = (parse_date(periods[-1]["period_end"]) - parse_date(periods[0]["exec_date"])).days
    total_days = max(total_days, 1)
    avg_period_days = mean([(parse_date(item["period_end"]) - parse_date(item["exec_date"])).days for item in periods]) or 1.0
    periods_per_year = 365.0 / avg_period_days
    nav = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        nav *= 1.0 + value
        peak = max(peak, nav)
        if peak > 0:
            max_drawdown = min(max_drawdown, nav / peak - 1.0)
    total_return = nav - 1.0
    annualized_return = nav ** (365.0 / total_days) - 1.0
    sigma = stdev(returns)
    annualized_volatility = sigma * math.sqrt(periods_per_year) if sigma is not None else None
    sharpe = None
    avg_return = mean(returns)
    if sigma and sigma > 0 and avg_return is not None:
        sharpe = avg_return / sigma * math.sqrt(periods_per_year)
    return {
        "count": len(periods),
        "avg_period_return": avg_return,
        "win_rate": sum(1 for value in returns if value > 0) / len(returns),
        "annualized_return": annualized_return,
        "annualized_volatility": annualized_volatility,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "total_return": total_return,
    }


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


def build_period_records(summary_rows: list[dict], yield_map: dict[str, dict[str, float]]) -> list[dict]:
    yield_dates = sorted(yield_map)
    periods = []
    for row in summary_rows:
        rebalance_date = row["rebalance_date"]
        yield_date = resolve_yield_date(rebalance_date, yield_dates)
        yield_row = yield_map.get(yield_date or "") or {}
        periods.append(
            {
                "rebalance_date": rebalance_date,
                "exec_date": row["exec_date"],
                "period_end": row["period_end"],
                "portfolio_period_return": float(row["portfolio_period_return"]),
                "selected_count": int(row["selected_count"]),
                "yield_trade_date": yield_date,
                "cgb_2y": yield_row.get("cgb_2y"),
                "cgb_10y": yield_row.get("cgb_10y"),
            }
        )
    previous = None
    for record in periods:
        cgb_2y = record["cgb_2y"]
        cgb_10y = record["cgb_10y"]
        record["cgb_spread_10y_2y"] = None if cgb_2y is None or cgb_10y is None else cgb_10y - cgb_2y
        if previous is None or previous["cgb_10y"] is None or cgb_10y is None:
            record["cgb_10y_change"] = None
        else:
            record["cgb_10y_change"] = cgb_10y - previous["cgb_10y"]
        if previous is None or previous["cgb_spread_10y_2y"] is None or record["cgb_spread_10y_2y"] is None:
            record["cgb_spread_change"] = None
        else:
            record["cgb_spread_change"] = record["cgb_spread_10y_2y"] - previous["cgb_spread_10y_2y"]
        previous = record
    return periods


def bucket_by_condition(periods: list[dict], key: str, label_fn) -> dict[str, dict]:
    buckets: dict[str, list[dict]] = defaultdict(list)
    for record in periods:
        value = record.get(key)
        label = label_fn(value)
        buckets[label].append(record)
    return {label: summarize_returns(items) for label, items in buckets.items()}


def choose_exposure(record: dict, mode: str, medians: dict[str, float | None]) -> float:
    cgb_10y = record.get("cgb_10y")
    spread = record.get("cgb_spread_10y_2y")
    cgb_10y_change = record.get("cgb_10y_change")
    if mode == "baseline_full":
        return 1.0
    if mode == "low_10y_75":
        if cgb_10y is None or medians["cgb_10y"] is None:
            return 1.0
        return 1.0 if cgb_10y <= medians["cgb_10y"] else 0.75
    if mode == "low_10y_and_steep_75":
        if cgb_10y is None or spread is None or medians["cgb_10y"] is None or medians["cgb_spread_10y_2y"] is None:
            return 1.0
        return 1.0 if cgb_10y <= medians["cgb_10y"] and spread >= medians["cgb_spread_10y_2y"] else 0.75
    if mode == "low_10y_half":
        if cgb_10y is None or medians["cgb_10y"] is None:
            return 1.0
        return 1.0 if cgb_10y <= medians["cgb_10y"] else 0.5
    if mode == "falling_10y_half":
        if cgb_10y_change is None:
            return 1.0
        return 1.0 if cgb_10y_change <= 0 else 0.5
    if mode == "steep_spread_half":
        if spread is None or medians["cgb_spread_10y_2y"] is None:
            return 1.0
        return 1.0 if spread >= medians["cgb_spread_10y_2y"] else 0.5
    if mode == "low_10y_and_steep_half":
        if cgb_10y is None or spread is None or medians["cgb_10y"] is None or medians["cgb_spread_10y_2y"] is None:
            return 1.0
        return 1.0 if cgb_10y <= medians["cgb_10y"] and spread >= medians["cgb_spread_10y_2y"] else 0.5
    if mode == "low_10y_and_steep_zero":
        if cgb_10y is None or spread is None or medians["cgb_10y"] is None or medians["cgb_spread_10y_2y"] is None:
            return 1.0
        return 1.0 if cgb_10y <= medians["cgb_10y"] and spread >= medians["cgb_spread_10y_2y"] else 0.0
    raise ValueError(f"Unknown mode: {mode}")


def simulate_regime_overlays(periods: list[dict]) -> dict[str, dict]:
    medians = {
        "cgb_10y": median([item["cgb_10y"] for item in periods if item["cgb_10y"] is not None]),
        "cgb_spread_10y_2y": median([item["cgb_spread_10y_2y"] for item in periods if item["cgb_spread_10y_2y"] is not None]),
    }
    modes = [
        "baseline_full",
        "low_10y_75",
        "low_10y_and_steep_75",
        "low_10y_half",
        "falling_10y_half",
        "steep_spread_half",
        "low_10y_and_steep_half",
        "low_10y_and_steep_zero",
    ]
    results = {}
    for mode in modes:
        adjusted = []
        for record in periods:
            exposure = choose_exposure(record, mode, medians)
            adjusted.append(
                {
                    **record,
                    "portfolio_period_return": record["portfolio_period_return"] * exposure,
                    "exposure": exposure,
                }
            )
        metrics = summarize_returns(adjusted)
        metrics["avg_exposure"] = mean([item["exposure"] for item in adjusted])
        results[mode] = metrics
    return results


def query_dividend_events(conn: sqlite3.Connection, ts_code: str, exec_date: str, period_end: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT end_date, ann_date, ex_date, pay_date, cash_div_tax
        FROM dividend
        WHERE ts_code = ?
          AND cash_div_tax > 0
          AND ex_date >= ?
          AND ex_date <= ?
        ORDER BY ex_date
        """,
        (ts_code, exec_date, period_end),
    ).fetchall()
    return [
        {
            "end_date": row[0],
            "ann_date": row[1],
            "ex_date": row[2],
            "pay_date": row[3],
            "cash_div_tax": row[4],
        }
        for row in rows
    ]


def annotate_holding_events(holding_rows: list[dict], conn: sqlite3.Connection) -> list[dict]:
    annotated = []
    for row in holding_rows:
        events = query_dividend_events(conn, row["code"], row["exec_date"], row["period_end"])
        first_ex_date = events[0]["ex_date"] if events else ""
        days_to_first_ex = None
        if first_ex_date:
            days_to_first_ex = (parse_date(first_ex_date) - parse_date(row["exec_date"])).days
        annotated.append(
            {
                **row,
                "holding_return": float(row["holding_return"]),
                "portfolio_period_return": float(row["portfolio_period_return"]),
                "month": row["rebalance_date"][4:6],
                "has_ex_dividend": bool(events),
                "dividend_event_count": len(events),
                "days_to_first_ex": days_to_first_ex,
            }
        )
    return annotated


def summarize_holding_group(items: list[dict]) -> dict[str, float | int | None]:
    returns = [item["holding_return"] for item in items]
    return {
        "count": len(items),
        "avg_holding_return": mean(returns),
        "median_holding_return": median(sorted(returns)),
        "win_rate": sum(1 for value in returns if value > 0) / len(returns) if returns else None,
    }


def group_holding_events(holdings: list[dict]) -> dict[str, dict]:
    event = [item for item in holdings if item["has_ex_dividend"]]
    non_event = [item for item in holdings if not item["has_ex_dividend"]]
    near = [item for item in event if item["days_to_first_ex"] is not None and item["days_to_first_ex"] <= 30]
    medium = [item for item in event if item["days_to_first_ex"] is not None and 30 < item["days_to_first_ex"] <= 90]
    far = [item for item in event if item["days_to_first_ex"] is not None and item["days_to_first_ex"] > 90]
    aug = [item for item in holdings if item["month"] == "08"]
    non_aug = [item for item in holdings if item["month"] != "08"]
    return {
        "event": summarize_holding_group(event),
        "non_event": summarize_holding_group(non_event),
        "event_ex_within_30d": summarize_holding_group(near),
        "event_ex_within_31_90d": summarize_holding_group(medium),
        "event_ex_over_90d": summarize_holding_group(far),
        "august_holdings": summarize_holding_group(aug),
        "non_august_holdings": summarize_holding_group(non_aug),
    }


def build_month_event_groups(holdings: list[dict]) -> dict[str, dict[str, dict]]:
    result = {}
    mapping = {"04": "april", "08": "august", "10": "october"}
    for month, label in mapping.items():
        subset = [item for item in holdings if item["month"] == month]
        result[label] = {
            "all": summarize_holding_group(subset),
            "event": summarize_holding_group([item for item in subset if item["has_ex_dividend"]]),
            "non_event": summarize_holding_group([item for item in subset if not item["has_ex_dividend"]]),
            "event_ex_within_30d": summarize_holding_group(
                [item for item in subset if item["has_ex_dividend"] and item["days_to_first_ex"] is not None and item["days_to_first_ex"] <= 30]
            ),
            "event_ex_within_31_90d": summarize_holding_group(
                [
                    item for item in subset
                    if item["has_ex_dividend"] and item["days_to_first_ex"] is not None and 30 < item["days_to_first_ex"] <= 90
                ]
            ),
        }
    return result


def build_markdown(
    periods: list[dict],
    regime_buckets: dict[str, dict],
    overlays: dict[str, dict],
    holding_groups: dict[str, dict],
    month_event_groups: dict[str, dict[str, dict]],
) -> str:
    lines = []
    lines.append("# Round4 增量数据探索")
    lines.append("")
    lines.append("## 1. 这批新数据现在能做什么")
    lines.append("")
    lines.append("- `china_yield_curve` 可以直接做换仓层的 `CGB 2Y/10Y` regime。")
    lines.append("- `dividend` 可以直接做分红事件增强，而不是只靠静态股息率。")
    lines.append("- 现在还做不了现金流、申万行业和 M1/M2，所以本轮实验只做“仓位层 + 事件层”。")
    lines.append("")
    lines.append("## 2. 利率 Regime 观察")
    lines.append("")
    lines.append(f"- 有效换仓期数：`{len(periods)}`")
    lines.append(f"- `10Y` 中位数：`{median([p['cgb_10y'] for p in periods if p['cgb_10y'] is not None]):.4f}`")
    lines.append(f"- `10Y-2Y` 利差中位数：`{median([p['cgb_spread_10y_2y'] for p in periods if p['cgb_spread_10y_2y'] is not None]):.4f}`")
    lines.append("")
    for key, title in [
        ("cgb_10y", "按 10Y 水平分组"),
        ("cgb_spread_10y_2y", "按 10Y-2Y 利差分组"),
        ("cgb_10y_change", "按 10Y 变化分组"),
    ]:
        lines.append(f"### {title}")
        for label, metrics in regime_buckets[key].items():
            lines.append(
                f"- `{label}`: count=`{metrics['count']}`, avg_period_return=`{metrics['avg_period_return']}`, "
                f"sharpe=`{metrics['sharpe']}`, max_dd=`{metrics['max_drawdown']}`"
            )
        lines.append("")
    lines.append("## 3. 简单仓位 Overlay 试算")
    lines.append("")
    for mode, metrics in overlays.items():
        lines.append(
            f"- `{mode}`: ann_return=`{metrics['annualized_return']}`, ann_vol=`{metrics['annualized_volatility']}`, "
            f"sharpe=`{metrics['sharpe']}`, max_dd=`{metrics['max_drawdown']}`, avg_exposure=`{metrics['avg_exposure']}`"
        )
    lines.append("")
    lines.append("## 4. 分红事件观察")
    lines.append("")
    for label, metrics in holding_groups.items():
        lines.append(
            f"- `{label}`: count=`{metrics['count']}`, avg_holding_return=`{metrics['avg_holding_return']}`, "
            f"median_holding_return=`{metrics['median_holding_return']}`, win_rate=`{metrics['win_rate']}`"
        )
    lines.append("")
    lines.append("### 按换仓月份拆开")
    for month, groups in month_event_groups.items():
        lines.append(f"- `{month}`")
        for label, metrics in groups.items():
            lines.append(
                f"  `{label}`: count=`{metrics['count']}`, avg_holding_return=`{metrics['avg_holding_return']}`, "
                f"win_rate=`{metrics['win_rate']}`"
            )
    lines.append("")
    lines.append("## 5. 当前最值得继续做的实验")
    lines.append("")
    lines.append("- 实验 A：优先正式回测 `CGB 10Y + 10Y-2Y` 的 `100/75` 轻仓 overlay。")
    lines.append("- 实验 B：只在 `4/30` 做“分红事件加分”，而且优先 `ex-date <= 30 天` 的股票。")
    lines.append("- 实验 C：`8/31` 和 `10/31` 不做分红事件增强，避免把弱信号硬塞进模型。")
    lines.append("- 实验 D：如果下轮补到 `M1/M2` 和 `us_tycr`，优先把仓位层升级成双因子 regime。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    summary_rows = read_csv_rows(DEFAULT_SUMMARY_CSV)
    holding_rows = read_csv_rows(DEFAULT_RETURNS_CSV)
    conn = sqlite3.connect(DEFAULT_DB)
    try:
        yield_map = load_yield_map(conn)
        periods = build_period_records(summary_rows, yield_map)

        cgb_10y_median = median([item["cgb_10y"] for item in periods if item["cgb_10y"] is not None])
        spread_median = median([item["cgb_spread_10y_2y"] for item in periods if item["cgb_spread_10y_2y"] is not None])
        regime_buckets = {
            "cgb_10y": bucket_by_condition(
                periods,
                "cgb_10y",
                lambda value: "missing" if value is None else ("low_or_equal_median" if value <= cgb_10y_median else "high"),
            ),
            "cgb_spread_10y_2y": bucket_by_condition(
                periods,
                "cgb_spread_10y_2y",
                lambda value: "missing" if value is None else ("steep_or_equal_median" if value >= spread_median else "flat"),
            ),
            "cgb_10y_change": bucket_by_condition(
                periods,
                "cgb_10y_change",
                lambda value: "missing" if value is None else ("falling_or_flat" if value <= 0 else "rising"),
            ),
        }
        overlays = simulate_regime_overlays(periods)
        holdings = annotate_holding_events(holding_rows, conn)
        holding_groups = group_holding_events(holdings)
        month_event_groups = build_month_event_groups(holdings)
    finally:
        conn.close()

    payload = {
        "periods": periods,
        "regime_buckets": regime_buckets,
        "overlays": overlays,
        "holding_groups": holding_groups,
        "month_event_groups": month_event_groups,
    }
    DEFAULT_OUTPUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    DEFAULT_OUTPUT_MD.write_text(build_markdown(periods, regime_buckets, overlays, holding_groups, month_event_groups), encoding="utf-8")
    print(json.dumps({"json": str(DEFAULT_OUTPUT_JSON), "md": str(DEFAULT_OUTPUT_MD)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
