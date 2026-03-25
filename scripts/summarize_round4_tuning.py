#!/usr/bin/env python3
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TUNE_DIR = ROOT / "results" / "_round4_tune_manual"
OUTPUT_MD = TUNE_DIR / "tuning_summary.md"
OUTPUT_CSV = TUNE_DIR / "tuning_summary.csv"


def parse_variant_name(name: str) -> tuple[float | None, int | None]:
    match = re.match(r"steep75_m(\d+)_w(\d+)$", name)
    if not match:
        return None, None
    multiplier = int(match.group(1)) / 10.0
    window = int(match.group(2))
    return multiplier, window


def load_rows() -> list[dict]:
    rows = []
    for path in sorted(TUNE_DIR.iterdir()):
        if not path.is_dir():
            continue
        summary_path = path / "summary.json"
        if not summary_path.exists():
            continue
        try:
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        metrics = payload.get("metrics", {})
        multiplier = payload.get("settings", {}).get("april_event_tilt_multiplier")
        window = payload.get("settings", {}).get("april_event_window_days")
        if multiplier is None or window is None:
            parsed_multiplier, parsed_window = parse_variant_name(path.name)
            multiplier = multiplier if multiplier is not None else parsed_multiplier
            window = window if window is not None else parsed_window
        rows.append(
            {
                "variant": path.name,
                "multiplier": multiplier,
                "window_days": window,
                "annualized_return": metrics.get("annualized_return"),
                "annualized_volatility": metrics.get("annualized_volatility"),
                "sharpe": metrics.get("sharpe"),
                "max_drawdown": metrics.get("max_drawdown"),
                "total_return": metrics.get("total_return"),
                "avg_exposure": payload.get("avg_exposure"),
                "avg_april_tilted_count": payload.get("avg_april_tilted_count"),
            }
        )
    rows.sort(key=lambda row: ((row["sharpe"] or -999), (row["annualized_return"] or -999)), reverse=True)
    return rows


def format_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.12f}".rstrip("0").rstrip(".")
    return str(value)


def write_csv(rows: list[dict]) -> None:
    headers = [
        "variant",
        "multiplier",
        "window_days",
        "annualized_return",
        "annualized_volatility",
        "sharpe",
        "max_drawdown",
        "total_return",
        "avg_exposure",
        "avg_april_tilted_count",
    ]
    lines = [",".join(headers)]
    for row in rows:
        lines.append(",".join(format_value(row[key]) for key in headers))
    OUTPUT_CSV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_md(rows: list[dict]) -> None:
    lines = ["# Round4 Tuning Summary", ""]
    if rows:
        best = rows[0]
        lines.append(
            f"当前最优：`{best['variant']}`，Sharpe=`{best['sharpe']}`，年化=`{best['annualized_return']}`，"
            f"波动=`{best['annualized_volatility']}`，回撤=`{best['max_drawdown']}`。"
        )
        lines.append("")
    lines.append("| variant | multiplier | window_days | annualized_return | annualized_volatility | sharpe | max_drawdown | avg_exposure | avg_april_tilted_count |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in rows:
        lines.append(
            f"| {row['variant']} | {format_value(row['multiplier'])} | {format_value(row['window_days'])} | "
            f"{format_value(row['annualized_return'])} | {format_value(row['annualized_volatility'])} | "
            f"{format_value(row['sharpe'])} | {format_value(row['max_drawdown'])} | "
            f"{format_value(row['avg_exposure'])} | {format_value(row['avg_april_tilted_count'])} |"
        )
    OUTPUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    rows = load_rows()
    write_csv(rows)
    write_md(rows)
    print(json.dumps({"count": len(rows), "csv": str(OUTPUT_CSV), "md": str(OUTPUT_MD)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
