#!/usr/bin/env python3
import argparse
import csv
from datetime import datetime
from pathlib import Path


COLORS = [
    "#0b4f6c",
    "#ff6b35",
    "#2e8b57",
    "#8a2be2",
    "#c0392b",
    "#1f78b4",
    "#b8860b",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Plot NAV comparison to SVG.")
    parser.add_argument("--series", action="append", required=True, help="Label=path/to/nav.csv")
    parser.add_argument("--output", required=True)
    parser.add_argument("--title", default="NAV Comparison")
    parser.add_argument("--start-date", default=None, help="Clip to YYYY-MM-DD")
    parser.add_argument("--width", type=int, default=1400)
    parser.add_argument("--height", type=int, default=840)
    return parser.parse_args()


def parse_date(text: str) -> datetime:
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(text)


def read_nav_series(path: Path, start_date: str | None) -> list[tuple[datetime, float]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    items = []
    for row in rows:
        date_text = row.get("trade_date", "").strip()
        nav_text = row.get("nav", "").strip()
        if not date_text or not nav_text:
            continue
        date_value = parse_date(date_text)
        if start_date and date_value < parse_date(start_date):
            continue
        items.append((date_value, float(nav_text)))
    if not items:
        return items
    base = items[0][1]
    return [(date_value, nav / base) for date_value, nav in items]


def svg_line_path(points: list[tuple[float, float]]) -> str:
    if not points:
        return ""
    parts = [f"M {points[0][0]:.2f} {points[0][1]:.2f}"]
    for x, y in points[1:]:
        parts.append(f"L {x:.2f} {y:.2f}")
    return " ".join(parts)


def main() -> int:
    args = parse_args()
    series_specs = []
    for item in args.series:
        if "=" not in item:
            raise ValueError(f"Invalid series: {item}")
        label, path = item.split("=", 1)
        series_specs.append((label, Path(path)))

    series_data = []
    for label, path in series_specs:
        data = read_nav_series(path, args.start_date)
        if not data:
            continue
        series_data.append((label, data))
    if not series_data:
        raise SystemExit("No data to plot")

    width = args.width
    height = args.height
    margin_left = 90
    margin_right = 260
    margin_top = 80
    margin_bottom = 70
    plot_w = width - margin_left - margin_right
    plot_h = height - margin_top - margin_bottom

    all_dates = [date for _, data in series_data for date, _ in data]
    all_navs = [nav for _, data in series_data for _, nav in data]
    min_date = min(all_dates)
    max_date = max(all_dates)
    min_nav = min(all_navs)
    max_nav = max(all_navs)
    min_nav = min(min_nav, 1.0)
    max_nav *= 1.05
    if max_nav <= min_nav:
        max_nav = min_nav + 1

    def x_scale(date_value: datetime) -> float:
        total = (max_date - min_date).days or 1
        return margin_left + ((date_value - min_date).days / total) * plot_w

    def y_scale(nav: float) -> float:
        return margin_top + (max_nav - nav) / (max_nav - min_nav) * plot_h

    y_ticks = 6
    x_years = sorted({date.year for date in all_dates})

    svg = []
    svg.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">')
    svg.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fffdf8"/>')
    svg.append(f'<text x="{margin_left}" y="38" font-size="28" font-family="Arial" fill="#111">{args.title}</text>')
    subtitle = f"Start: {(args.start_date or min_date.strftime('%Y-%m-%d'))} | Normalized to 1.0 at visible start"
    svg.append(f'<text x="{margin_left}" y="62" font-size="14" font-family="Arial" fill="#555">{subtitle}</text>')

    for i in range(y_ticks + 1):
        frac = i / y_ticks
        value = min_nav + (max_nav - min_nav) * frac
        y = y_scale(value)
        svg.append(f'<line x1="{margin_left}" y1="{y:.2f}" x2="{margin_left + plot_w}" y2="{y:.2f}" stroke="#e6e0d6" stroke-width="1"/>')
        svg.append(f'<text x="{margin_left - 12}" y="{y + 5:.2f}" text-anchor="end" font-size="12" font-family="Arial" fill="#666">{value:.2f}</text>')

    for year in x_years:
        year_date = datetime(year, 1, 1)
        if year_date < min_date:
            year_date = min_date
        if year_date > max_date:
            continue
        x = x_scale(year_date)
        svg.append(f'<line x1="{x:.2f}" y1="{margin_top}" x2="{x:.2f}" y2="{margin_top + plot_h}" stroke="#efe8dc" stroke-width="1"/>')
        svg.append(f'<text x="{x:.2f}" y="{margin_top + plot_h + 28}" text-anchor="middle" font-size="12" font-family="Arial" fill="#666">{year}</text>')

    svg.append(f'<rect x="{margin_left}" y="{margin_top}" width="{plot_w}" height="{plot_h}" fill="none" stroke="#bbb3a7" stroke-width="1.2"/>')

    for idx, (label, data) in enumerate(series_data):
        color = COLORS[idx % len(COLORS)]
        points = [(x_scale(date_value), y_scale(nav)) for date_value, nav in data]
        path_d = svg_line_path(points)
        svg.append(f'<path d="{path_d}" fill="none" stroke="{color}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>')

    legend_x = margin_left + plot_w + 24
    legend_y = margin_top + 10
    for idx, (label, _) in enumerate(series_data):
        color = COLORS[idx % len(COLORS)]
        y = legend_y + idx * 28
        svg.append(f'<line x1="{legend_x}" y1="{y}" x2="{legend_x + 22}" y2="{y}" stroke="{color}" stroke-width="3"/>')
        svg.append(f'<text x="{legend_x + 30}" y="{y + 5}" font-size="13" font-family="Arial" fill="#222">{label}</text>')

    svg.append('</svg>')
    Path(args.output).write_text("\n".join(svg), encoding="utf-8")
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
