#!/usr/bin/env python3
import argparse
import json
import os
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import requests


API_URL = "http://api.waditu.com"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "market_data" / "tushare_round4.sqlite3"
DEFAULT_PRICE_DB = ROOT / "market_data" / "tushare_market_data.sqlite3"
DEFAULT_WORKBOOK_DIR = ROOT / "高质量股息数据_补列修复"
DEFAULT_FALLBACK_WORKBOOK_DIR = ROOT / "高质量股息数据"
DEFAULT_TOKEN_HINTS = [
    ROOT / "config.toml",
    Path("/mnt/c/Users/wuke/tushare_run/config/config.toml"),
]
DEFAULT_START = "20170401"
DEFAULT_END = "20260320"
DIVIDEND_FIELDS = ",".join(
    [
        "ts_code",
        "end_date",
        "ann_date",
        "div_proc",
        "stk_div",
        "stk_bo_rate",
        "stk_co_rate",
        "cash_div",
        "cash_div_tax",
        "record_date",
        "ex_date",
        "pay_date",
        "div_listdate",
        "imp_ann_date",
        "base_date",
        "base_share",
    ]
)
YIELD_FIELDS = "ts_code,trade_date,curve_term,yield"
YIELD_TARGET_TERMS = {2.0, 10.0}
CHECK_ENDPOINTS = [
    ("cn_m", {"start_m": "202401", "end_m": "202402"}, "month,m1,m2,m1_yoy,m2_yoy"),
    ("us_tycr", {"start_date": "20240102", "end_date": "20240105"}, "date,y2,y10"),
    ("index_classify", {"level": "L1", "src": "SW2021"}, "index_code,industry_name,level,industry_code"),
    ("index_member_all", {"ts_code": "801120.SI", "is_new": "Y"}, "index_code,index_name,con_code,con_name"),
    (
        "cashflow",
        {"ts_code": "600000.SH", "period": "20241231"},
        "ts_code,end_date,n_cashflow_act,free_cashflow,c_pay_dist_dpcp_int_exp",
    ),
    (
        "fina_indicator",
        {"ts_code": "600000.SH", "period": "20241231"},
        "ts_code,end_date,fcff,fcfe,roe,netprofit_margin,debt_to_assets,netprofit_yoy,dt_netprofit_yoy,ocf_to_or",
    ),
    ("balancesheet", {"ts_code": "600000.SH", "period": "20241231"}, "ts_code,end_date,money_cap,total_assets,total_liab"),
    ("dividend", {"ts_code": "600000.SH"}, "ts_code,end_date,ann_date,cash_div_tax"),
    ("yc_cb", {"ts_code": "1001.CB", "curve_type": "0", "trade_date": "20240102"}, YIELD_FIELDS),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch Round4 Tushare datasets into a standalone SQLite DB.")
    parser.add_argument("--token", default=os.environ.get("TUSHARE_TOKEN", ""), help="Tushare token")
    parser.add_argument("--token-config", default="", help="Optional config.toml path that contains token = '...'")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite output path")
    parser.add_argument("--price-db", default=str(DEFAULT_PRICE_DB), help="SQLite DB that already contains trade_dates")
    parser.add_argument("--start-date", default=DEFAULT_START, help="YYYYMMDD")
    parser.add_argument("--end-date", default=DEFAULT_END, help="YYYYMMDD")
    parser.add_argument("--sleep", type=float, default=0.03, help="Sleep seconds between API calls")
    parser.add_argument("--timeout", type=int, default=60, help="HTTP timeout seconds")
    parser.add_argument("--retries", type=int, default=5, help="Retry attempts per API call")
    parser.add_argument("--yield-curve-code", default="1001.CB", help="Tushare yield curve ts_code for China gov bonds")
    parser.add_argument("--yield-scope", choices=["rebalance", "all"], default="rebalance", help="Fetch yc_cb on rebalance dates or all trade dates")
    parser.add_argument("--workbook-dir", default=str(DEFAULT_WORKBOOK_DIR), help="Primary workbook directory for rebalance dates")
    parser.add_argument("--fallback-workbook-dir", default=str(DEFAULT_FALLBACK_WORKBOOK_DIR), help="Fallback workbook directory for rebalance dates")
    parser.add_argument("--skip-checks", action="store_true", help="Skip endpoint permission probes and fetch only requested datasets")
    parser.add_argument("--smoke", action="store_true", help="Fetch a very small sample only")
    parser.add_argument("--skip-stock-basic", action="store_true", help="Skip stock_basic")
    parser.add_argument("--skip-dividend", action="store_true", help="Skip dividend")
    parser.add_argument("--skip-yield", action="store_true", help="Skip yc_cb")
    return parser.parse_args()


def utc_now() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def load_token(args: argparse.Namespace) -> tuple[str, str]:
    if args.token:
        return args.token, "arg_or_env"

    hints = []
    if args.token_config:
        hints.append(Path(args.token_config))
    hints.extend(DEFAULT_TOKEN_HINTS)

    pattern = re.compile(r'token\s*=\s*"([^"]+)"')
    for path in hints:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        match = pattern.search(text)
        if match:
            return match.group(1), str(path)

    raise RuntimeError("Missing Tushare token. Provide --token, TUSHARE_TOKEN, or a readable config.toml.")


class TushareClient:
    def __init__(self, token: str, timeout: int, retries: int, sleep_s: float) -> None:
        self.token = token
        self.timeout = timeout
        self.retries = retries
        self.sleep_s = sleep_s
        self.session = requests.Session()

    def call(self, api_name: str, params: dict | None = None, fields: str = "") -> dict:
        payload = {"api_name": api_name, "token": self.token, "params": params or {}, "fields": fields}
        last_error = None
        for attempt in range(1, self.retries + 1):
            try:
                response = self.session.post(API_URL, json=payload, timeout=self.timeout)
                response.raise_for_status()
                obj = response.json()
                code = obj.get("code", -1)
                msg = obj.get("msg", "") or ""
                if code == 0:
                    if self.sleep_s:
                        time.sleep(self.sleep_s)
                    return obj
                if code == 40203 and "每分钟最多访问" in msg:
                    time.sleep(65)
                    continue
                if code == 40203:
                    raise PermissionError(f"{api_name} failed with code {code}: {msg}")
                raise RuntimeError(f"{api_name} failed with code {code}: {msg}")
            except PermissionError:
                raise
            except Exception as exc:
                last_error = exc
                if attempt == self.retries:
                    raise
                time.sleep(min(2**attempt, 10))
        raise RuntimeError(f"{api_name} failed: {last_error}")


def items_to_dicts(obj: dict) -> list[dict]:
    data = obj.get("data") or {}
    fields = data.get("fields") or []
    rows = data.get("items") or []
    return [dict(zip(fields, row)) for row in rows]


def get_conn(db_path: Path) -> sqlite3.Connection:
    ensure_parent(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS api_check (
            api_name TEXT PRIMARY KEY,
            accessible INTEGER NOT NULL,
            code INTEGER,
            message TEXT,
            rows_returned INTEGER,
            checked_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fetch_log (
            dataset TEXT NOT NULL,
            item_key TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            PRIMARY KEY (dataset, item_key)
        );

        CREATE TABLE IF NOT EXISTS stock_basic (
            ts_code TEXT PRIMARY KEY,
            symbol TEXT,
            name TEXT,
            area TEXT,
            industry TEXT,
            cnspell TEXT,
            market TEXT,
            list_status TEXT,
            list_date TEXT,
            delist_date TEXT,
            is_hs TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dividend (
            ts_code TEXT NOT NULL,
            end_date TEXT NOT NULL,
            ann_date TEXT NOT NULL,
            div_proc TEXT,
            stk_div REAL,
            stk_bo_rate REAL,
            stk_co_rate REAL,
            cash_div REAL,
            cash_div_tax REAL,
            record_date TEXT NOT NULL,
            ex_date TEXT NOT NULL,
            pay_date TEXT,
            div_listdate TEXT,
            imp_ann_date TEXT,
            base_date TEXT,
            base_share REAL,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (ts_code, end_date, ann_date, record_date, ex_date)
        );

        CREATE TABLE IF NOT EXISTS china_yield_curve (
            ts_code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            curve_term REAL NOT NULL,
            yield REAL,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (ts_code, trade_date, curve_term)
        );

        CREATE INDEX IF NOT EXISTS idx_dividend_end_date ON dividend (end_date);
        CREATE INDEX IF NOT EXISTS idx_dividend_ts_code ON dividend (ts_code);
        CREATE INDEX IF NOT EXISTS idx_yield_trade_date ON china_yield_curve (trade_date);
        """
    )
    return conn


def write_metadata(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO metadata(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def write_api_check(conn: sqlite3.Connection, api_name: str, accessible: bool, code: int | None, message: str, rows: int) -> None:
    conn.execute(
        """
        INSERT INTO api_check(api_name, accessible, code, message, rows_returned, checked_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(api_name) DO UPDATE SET
            accessible=excluded.accessible,
            code=excluded.code,
            message=excluded.message,
            rows_returned=excluded.rows_returned,
            checked_at=excluded.checked_at
        """,
        (api_name, 1 if accessible else 0, code, message, rows, utc_now()),
    )


def check_endpoints(conn: sqlite3.Connection, client: TushareClient) -> list[dict]:
    results = []
    for api_name, params, fields in CHECK_ENDPOINTS:
        try:
            obj = client.call(api_name, params=params, fields=fields)
            rows = items_to_dicts(obj)
            result = {"api_name": api_name, "accessible": True, "code": 0, "message": "", "rows_returned": len(rows)}
        except Exception as exc:
            match = re.search(r"code\s+(\d+):\s*(.*)$", str(exc))
            code = int(match.group(1)) if match else None
            message = match.group(2) if match else str(exc)
            result = {"api_name": api_name, "accessible": False, "code": code, "message": message, "rows_returned": 0}
        with conn:
            write_api_check(
                conn,
                api_name=result["api_name"],
                accessible=result["accessible"],
                code=result["code"],
                message=result["message"],
                rows=result["rows_returned"],
            )
        results.append(result)
    return results


def copy_stock_basic_from_db(conn: sqlite3.Connection, source_db: Path) -> int:
    source = sqlite3.connect(source_db)
    try:
        rows = source.execute(
            """
            SELECT ts_code, symbol, name, area, industry, cnspell, market, list_status, list_date, delist_date, is_hs, updated_at
            FROM stock_basic
            """
        ).fetchall()
    finally:
        source.close()
    with conn:
        conn.executemany(
            """
            INSERT INTO stock_basic(
                ts_code, symbol, name, area, industry, cnspell, market, list_status, list_date, delist_date, is_hs, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ts_code) DO UPDATE SET
                symbol=excluded.symbol,
                name=excluded.name,
                area=excluded.area,
                industry=excluded.industry,
                cnspell=excluded.cnspell,
                market=excluded.market,
                list_status=excluded.list_status,
                list_date=excluded.list_date,
                delist_date=excluded.delist_date,
                is_hs=excluded.is_hs,
                updated_at=excluded.updated_at
            """,
            rows,
        )
        conn.execute(
            """
            INSERT INTO fetch_log(dataset, item_key, fetched_at, row_count)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(dataset, item_key) DO UPDATE SET
                fetched_at=excluded.fetched_at,
                row_count=excluded.row_count
            """,
            ("stock_basic_copy", str(source_db), utc_now(), len(rows)),
        )
    return len(rows)


def fetch_stock_basic(conn: sqlite3.Connection, client: TushareClient) -> dict[str, int]:
    counts = {}
    fields = "ts_code,symbol,name,area,industry,cnspell,market,list_status,list_date,delist_date,is_hs"
    for list_status in ["L", "D", "P"]:
        obj = client.call("stock_basic", params={"exchange": "", "list_status": list_status}, fields=fields)
        rows = items_to_dicts(obj)
        now = utc_now()
        with conn:
            conn.executemany(
                """
                INSERT INTO stock_basic(
                    ts_code, symbol, name, area, industry, cnspell, market, list_status, list_date, delist_date, is_hs, updated_at
                ) VALUES (
                    :ts_code, :symbol, :name, :area, :industry, :cnspell, :market, :list_status, :list_date, :delist_date, :is_hs, :updated_at
                )
                ON CONFLICT(ts_code) DO UPDATE SET
                    symbol=excluded.symbol,
                    name=excluded.name,
                    area=excluded.area,
                    industry=excluded.industry,
                    cnspell=excluded.cnspell,
                    market=excluded.market,
                    list_status=excluded.list_status,
                    list_date=excluded.list_date,
                    delist_date=excluded.delist_date,
                    is_hs=excluded.is_hs,
                    updated_at=excluded.updated_at
                """,
                [{**row, "updated_at": now} for row in rows],
            )
            conn.execute(
                """
                INSERT INTO fetch_log(dataset, item_key, fetched_at, row_count)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(dataset, item_key) DO UPDATE SET
                    fetched_at=excluded.fetched_at,
                    row_count=excluded.row_count
                """,
                ("stock_basic", list_status, now, len(rows)),
            )
        counts[list_status] = len(rows)
    return counts


def quarter_periods(start_date: str, end_date: str) -> list[str]:
    start_year = int(start_date[:4])
    end_year = int(end_date[:4])
    suffixes = ["0331", "0630", "0930", "1231"]
    periods = []
    for year in range(start_year - 3, end_year + 1):
        for suffix in suffixes:
            period = f"{year}{suffix}"
            if period <= end_date:
                periods.append(period)
    return sorted(set(periods))


def fetch_dividend_period(conn: sqlite3.Connection, client: TushareClient, end_date: str) -> int:
    fetched_at = utc_now()
    total_rows = 0
    offset = 0
    page_size = 2000
    while True:
        params = {"end_date": end_date, "limit": page_size, "offset": offset}
        obj = client.call("dividend", params=params, fields=DIVIDEND_FIELDS)
        rows = items_to_dicts(obj)
        if not rows:
            break
        prepared_rows = []
        for row in rows:
            prepared_rows.append(
                {
                    **row,
                    "ann_date": row.get("ann_date") or "",
                    "record_date": row.get("record_date") or "",
                    "ex_date": row.get("ex_date") or "",
                    "fetched_at": fetched_at,
                }
            )
        with conn:
            conn.executemany(
                """
                INSERT INTO dividend(
                    ts_code, end_date, ann_date, div_proc, stk_div, stk_bo_rate, stk_co_rate, cash_div, cash_div_tax,
                    record_date, ex_date, pay_date, div_listdate, imp_ann_date, base_date, base_share, fetched_at
                ) VALUES (
                    :ts_code, :end_date, :ann_date, :div_proc, :stk_div, :stk_bo_rate, :stk_co_rate, :cash_div, :cash_div_tax,
                    :record_date, :ex_date, :pay_date, :div_listdate, :imp_ann_date, :base_date, :base_share, :fetched_at
                )
                ON CONFLICT(ts_code, end_date, ann_date, record_date, ex_date) DO UPDATE SET
                    div_proc=excluded.div_proc,
                    stk_div=excluded.stk_div,
                    stk_bo_rate=excluded.stk_bo_rate,
                    stk_co_rate=excluded.stk_co_rate,
                    cash_div=excluded.cash_div,
                    cash_div_tax=excluded.cash_div_tax,
                    pay_date=excluded.pay_date,
                    div_listdate=excluded.div_listdate,
                    imp_ann_date=excluded.imp_ann_date,
                    base_date=excluded.base_date,
                    base_share=excluded.base_share,
                    fetched_at=excluded.fetched_at
                """,
                prepared_rows,
            )
        total_rows += len(rows)
        if len(rows) < page_size:
            break
        offset += page_size
    with conn:
        conn.execute(
            """
            INSERT INTO fetch_log(dataset, item_key, fetched_at, row_count)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(dataset, item_key) DO UPDATE SET
                fetched_at=excluded.fetched_at,
                row_count=excluded.row_count
            """,
            ("dividend", end_date, fetched_at, total_rows),
        )
    return total_rows


def get_trade_dates(price_db: Path, start_date: str, end_date: str) -> list[str]:
    conn = sqlite3.connect(price_db)
    try:
        rows = conn.execute(
            "SELECT trade_date FROM trade_dates WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
            (start_date, end_date),
        ).fetchall()
        return [row[0] for row in rows]
    finally:
        conn.close()


def get_rebalance_stems(workbook_dir: Path, fallback_dir: Path, start_date: str, end_date: str) -> list[str]:
    stems = set()
    for directory in [workbook_dir, fallback_dir]:
        if not directory.exists():
            continue
        for path in directory.glob("*.xlsx"):
            match = re.match(r"^(\d{8})", path.stem)
            if not match:
                continue
            stem = match.group(1)
            if start_date <= stem <= end_date:
                stems.add(stem)
    return sorted(stems)


def resolve_rebalance_trade_dates(price_db: Path, workbook_dir: Path, fallback_dir: Path, start_date: str, end_date: str) -> list[str]:
    trade_dates = get_trade_dates(price_db, start_date, end_date)
    if not trade_dates:
        return []
    rebalance_stems = get_rebalance_stems(workbook_dir, fallback_dir, start_date, end_date)
    resolved = []
    for stem in rebalance_stems:
        prior_dates = [trade_date for trade_date in trade_dates if trade_date <= stem]
        if prior_dates:
            resolved.append(prior_dates[-1])
    return sorted(set(resolved))


def fetch_yield_curve(conn: sqlite3.Connection, client: TushareClient, ts_code: str, trade_dates: list[str]) -> int:
    total_rows = 0
    for trade_date in trade_dates:
        obj = client.call("yc_cb", params={"ts_code": ts_code, "curve_type": "0", "trade_date": trade_date}, fields=YIELD_FIELDS)
        rows = [row for row in items_to_dicts(obj) if float(row["curve_term"]) in YIELD_TARGET_TERMS]
        if not rows:
            continue
        fetched_at = utc_now()
        with conn:
            conn.executemany(
                """
                INSERT INTO china_yield_curve(ts_code, trade_date, curve_term, yield, fetched_at)
                VALUES (:ts_code, :trade_date, :curve_term, :yield, :fetched_at)
                ON CONFLICT(ts_code, trade_date, curve_term) DO UPDATE SET
                    yield=excluded.yield,
                    fetched_at=excluded.fetched_at
                """,
                [{**row, "fetched_at": fetched_at} for row in rows],
            )
            conn.execute(
                """
                INSERT INTO fetch_log(dataset, item_key, fetched_at, row_count)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(dataset, item_key) DO UPDATE SET
                    fetched_at=excluded.fetched_at,
                    row_count=excluded.row_count
                """,
                ("yc_cb", trade_date, fetched_at, len(rows)),
            )
        total_rows += len(rows)
    return total_rows


def summarize(conn: sqlite3.Connection) -> dict:
    counts = {}
    for table in ["stock_basic", "dividend", "china_yield_curve", "api_check", "fetch_log"]:
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    access = conn.execute(
        "SELECT api_name, accessible, code, message FROM api_check ORDER BY api_name"
    ).fetchall()
    accessible = [row[0] for row in access if row[1]]
    blocked = [{"api_name": row[0], "code": row[2], "message": row[3]} for row in access if not row[1]]
    return {"counts": counts, "accessible_apis": accessible, "blocked_apis": blocked}


def main() -> int:
    args = parse_args()
    token, token_source = load_token(args)
    db_path = Path(args.db)
    price_db = Path(args.price_db)
    if not price_db.exists():
        raise FileNotFoundError(f"Price DB not found: {price_db}")

    conn = get_conn(db_path)
    client = TushareClient(token=token, timeout=args.timeout, retries=args.retries, sleep_s=args.sleep)
    with conn:
        write_metadata(conn, "created_at", utc_now())
        write_metadata(conn, "token_source", token_source)
        write_metadata(conn, "start_date", args.start_date)
        write_metadata(conn, "end_date", args.end_date)
        write_metadata(conn, "yield_curve_code", args.yield_curve_code)
        write_metadata(conn, "yield_scope", args.yield_scope)

    if not args.skip_checks:
        checks = check_endpoints(conn, client)
        print(json.dumps({"endpoint_checks": checks}, ensure_ascii=False))

    if not args.skip_stock_basic:
        copied = copy_stock_basic_from_db(conn, price_db)
        print(json.dumps({"stock_basic_copy_rows": copied}, ensure_ascii=False))

    if not args.skip_dividend:
        periods = ["20241231", "20250630"] if args.smoke else quarter_periods(args.start_date, args.end_date)
        period_counts = {}
        for end_date in periods:
            rows = fetch_dividend_period(conn, client, end_date)
            period_counts[end_date] = rows
            print(json.dumps({"dividend_end_date": end_date, "rows": rows}, ensure_ascii=False))
        print(json.dumps({"dividend_summary": period_counts}, ensure_ascii=False))

    if not args.skip_yield:
        if args.yield_scope == "all":
            trade_dates = get_trade_dates(price_db, args.start_date, args.end_date)
        else:
            trade_dates = resolve_rebalance_trade_dates(
                price_db=price_db,
                workbook_dir=Path(args.workbook_dir),
                fallback_dir=Path(args.fallback_workbook_dir),
                start_date=args.start_date,
                end_date=args.end_date,
            )
        if args.smoke:
            trade_dates = trade_dates[:5]
        rows = fetch_yield_curve(conn, client, args.yield_curve_code, trade_dates)
        print(json.dumps({"yield_curve_rows": rows, "trade_dates": len(trade_dates)}, ensure_ascii=False))

    summary = summarize(conn)
    with conn:
        write_metadata(conn, "summary", json.dumps(summary, ensure_ascii=False))
    print(json.dumps(summary, ensure_ascii=False))
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
