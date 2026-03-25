#!/usr/bin/env python3
import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import requests


API_URL = "http://api.waditu.com"
DEFAULT_START = "20170401"
DEFAULT_END = "20260320"
DEFAULT_DB = "market_data/tushare_market_data.sqlite3"
CALENDAR_PROXY_CODE = "000001.SZ"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch Tushare market data into SQLite.")
    parser.add_argument("--token", default=os.environ.get("TUSHARE_TOKEN", ""), help="Tushare token")
    parser.add_argument("--start-date", default=DEFAULT_START, help="YYYYMMDD")
    parser.add_argument("--end-date", default=DEFAULT_END, help="YYYYMMDD")
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite output path")
    parser.add_argument("--sleep", type=float, default=0.03, help="Sleep seconds between API calls")
    parser.add_argument("--timeout", type=int, default=60, help="HTTP timeout seconds")
    parser.add_argument("--retries", type=int, default=5, help="Retry attempts per API call")
    parser.add_argument("--chunk-size", type=int, default=20, help="Trade dates per range chunk")
    parser.add_argument("--skip-stock-basic", action="store_true", help="Skip stock_basic")
    parser.add_argument("--skip-daily", action="store_true", help="Skip daily price fetch")
    parser.add_argument("--skip-adj-factor", action="store_true", help="Skip adj_factor fetch")
    return parser.parse_args()


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def get_conn(db_path: Path) -> sqlite3.Connection:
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

        CREATE TABLE IF NOT EXISTS trade_dates (
            trade_date TEXT PRIMARY KEY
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

        CREATE TABLE IF NOT EXISTS daily (
            ts_code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            pre_close REAL,
            vol REAL,
            amount REAL,
            PRIMARY KEY (ts_code, trade_date)
        );

        CREATE TABLE IF NOT EXISTS adj_factor (
            ts_code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            adj_factor REAL,
            PRIMARY KEY (ts_code, trade_date)
        );

        CREATE TABLE IF NOT EXISTS fetch_log (
            dataset TEXT NOT NULL,
            item_key TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            PRIMARY KEY (dataset, item_key)
        );

        CREATE INDEX IF NOT EXISTS idx_daily_trade_date ON daily (trade_date);
        CREATE INDEX IF NOT EXISTS idx_adj_trade_date ON adj_factor (trade_date);

        CREATE VIEW IF NOT EXISTS daily_adjusted AS
        SELECT
            d.ts_code,
            d.trade_date,
            d.open,
            d.high,
            d.low,
            d.close,
            d.pre_close,
            d.vol,
            d.amount,
            a.adj_factor,
            d.open * a.adj_factor AS adj_open,
            d.high * a.adj_factor AS adj_high,
            d.low * a.adj_factor AS adj_low,
            d.close * a.adj_factor AS adj_close,
            d.pre_close * a.adj_factor AS adj_pre_close
        FROM daily d
        LEFT JOIN adj_factor a
          ON d.ts_code = a.ts_code
         AND d.trade_date = a.trade_date;
        """
    )
    return conn


def utc_now() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


class TushareClient:
    def __init__(self, token: str, timeout: int, retries: int, sleep_s: float) -> None:
        self.token = token
        self.timeout = timeout
        self.retries = retries
        self.sleep_s = sleep_s
        self.session = requests.Session()

    def call(self, api_name: str, params: dict | None = None, fields: str = "") -> dict:
        payload = {
            "api_name": api_name,
            "token": self.token,
            "params": params or {},
            "fields": fields,
        }
        delay = max(self.sleep_s, 0.0)
        last_error = None
        attempt = 1
        while attempt <= self.retries:
            try:
                response = self.session.post(API_URL, json=payload, timeout=self.timeout)
                response.raise_for_status()
                obj = response.json()
                code = obj.get("code", -1)
                msg = obj.get("msg", "") or ""
                if code == 0:
                    if delay:
                        time.sleep(delay)
                    return obj
                if code == 40203 and "每分钟最多访问" in msg:
                    last_error = RuntimeError(f"{api_name} rate limited: {msg}")
                    time.sleep(65)
                    continue
                if code in (2002, 2014, 5000, 5001):
                    last_error = RuntimeError(f"{api_name} temporary error {code}: {msg}")
                else:
                    raise RuntimeError(f"{api_name} failed with code {code}: {msg}")
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                last_error = exc
                if attempt == self.retries:
                    raise
                time.sleep(min(2 ** attempt, 10))
                attempt += 1
                continue
            attempt += 1
        raise RuntimeError(f"{api_name} failed: {last_error}")


def items_to_dicts(obj: dict) -> list[dict]:
    data = obj.get("data") or {}
    fields = data.get("fields") or []
    rows = data.get("items") or []
    return [dict(zip(fields, row)) for row in rows]


def write_metadata(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO metadata(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def get_trade_dates(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT trade_date FROM trade_dates ORDER BY trade_date").fetchall()
    return [row[0] for row in rows]


def build_trade_dates(conn: sqlite3.Connection, client: TushareClient, start_date: str, end_date: str) -> list[str]:
    existing = get_trade_dates(conn)
    if existing and existing[0] <= start_date and existing[-1] >= end_date:
        return [d for d in existing if start_date <= d <= end_date]

    obj = client.call(
        "daily",
        params={"ts_code": CALENDAR_PROXY_CODE, "start_date": start_date, "end_date": end_date},
        fields="ts_code,trade_date",
    )
    dates = sorted({row["trade_date"] for row in items_to_dicts(obj)})
    if not dates:
        raise RuntimeError("No trade dates returned from daily calendar proxy")

    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO trade_dates(trade_date) VALUES (?)",
            [(trade_date,) for trade_date in dates],
        )
        write_metadata(conn, "trade_date_source", CALENDAR_PROXY_CODE)
        write_metadata(conn, "trade_date_range", json.dumps({"start": start_date, "end": end_date}, ensure_ascii=True))
    return dates


def fetch_stock_basic(conn: sqlite3.Connection, client: TushareClient) -> None:
    statuses = ["L", "D", "P"]
    fields = "ts_code,symbol,name,area,industry,cnspell,market,list_status,list_date,delist_date,is_hs"
    for idx, list_status in enumerate(statuses, start=1):
        already = conn.execute(
            "SELECT 1 FROM fetch_log WHERE dataset = 'stock_basic' AND item_key = ?",
            (list_status,),
        ).fetchone()
        if already:
            print(f"[stock_basic] skip status={list_status} already fetched")
            continue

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
                "INSERT OR REPLACE INTO fetch_log(dataset, item_key, fetched_at, row_count) VALUES (?, ?, ?, ?)",
                ("stock_basic", list_status, now, len(rows)),
            )
        print(f"[stock_basic] fetched status={list_status} rows={len(rows)} ({idx}/{len(statuses)})")
        if idx != len(statuses):
            time.sleep(65)


def get_missing_dates(conn: sqlite3.Connection, dataset: str, trade_dates: list[str]) -> list[str]:
    done = {
        row[0]
        for row in conn.execute("SELECT item_key FROM fetch_log WHERE dataset = ?", (dataset,)).fetchall()
    }
    return [trade_date for trade_date in trade_dates if trade_date not in done]


def chunk_trade_dates(trade_dates: list[str], chunk_size: int) -> list[tuple[str, str]]:
    chunks = []
    for i in range(0, len(trade_dates), chunk_size):
        chunk = trade_dates[i : i + chunk_size]
        chunks.append((chunk[0], chunk[-1]))
    return chunks


def get_missing_chunks(
    conn: sqlite3.Connection,
    dataset: str,
    chunks: list[tuple[str, str]],
) -> list[tuple[str, str]]:
    done = {
        row[0]
        for row in conn.execute("SELECT item_key FROM fetch_log WHERE dataset = ?", (dataset,)).fetchall()
    }
    result = []
    for start_date, end_date in chunks:
        item_key = f"{start_date}:{end_date}"
        if item_key not in done:
            result.append((start_date, end_date))
    return result


def fetch_dataset_by_range(
    conn: sqlite3.Connection,
    client: TushareClient,
    dataset: str,
    api_name: str,
    fields: str,
    insert_sql: str,
    trade_dates: list[str],
    chunk_size: int,
    progress_every: int = 25,
) -> None:
    chunks = chunk_trade_dates(trade_dates, chunk_size)
    missing_chunks = get_missing_chunks(conn, dataset, chunks)
    total = len(missing_chunks)
    if not total:
        print(f"[{dataset}] already complete")
        return

    print(f"[{dataset}] fetching {total} chunks with chunk_size={chunk_size}")
    for idx, (start_date, end_date) in enumerate(missing_chunks, start=1):
        offset = 0
        total_rows = 0
        while True:
            obj = client.call(
                api_name,
                params={"start_date": start_date, "end_date": end_date, "offset": offset},
                fields=fields,
            )
            rows = items_to_dicts(obj)
            data = obj.get("data") or {}
            has_more = bool(data.get("has_more"))
            if rows:
                with conn:
                    conn.executemany(insert_sql, rows)
            total_rows += len(rows)
            if not has_more or not rows:
                break
            offset += len(rows)

        now = utc_now()
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO fetch_log(dataset, item_key, fetched_at, row_count) VALUES (?, ?, ?, ?)",
                (dataset, f"{start_date}:{end_date}", now, total_rows),
            )

        if idx == 1 or idx % progress_every == 0 or idx == total:
            print(f"[{dataset}] {idx}/{total} chunk={start_date}:{end_date} rows={total_rows}")


def validate_dates(start_date: str, end_date: str) -> None:
    for value in (start_date, end_date):
        datetime.strptime(value, "%Y%m%d")
    if start_date > end_date:
        raise ValueError("start_date must be <= end_date")


def main() -> int:
    args = parse_args()
    if not args.token:
        print("Missing TUSHARE_TOKEN or --token", file=sys.stderr)
        return 1

    validate_dates(args.start_date, args.end_date)
    db_path = Path(args.db)
    ensure_parent(db_path)
    conn = get_conn(db_path)
    client = TushareClient(
        token=args.token,
        timeout=args.timeout,
        retries=args.retries,
        sleep_s=args.sleep,
    )

    with conn:
        write_metadata(conn, "created_at", utc_now())
        write_metadata(conn, "date_range", json.dumps({"start": args.start_date, "end": args.end_date}, ensure_ascii=True))

    trade_dates = build_trade_dates(conn, client, args.start_date, args.end_date)
    print(f"[trade_dates] {len(trade_dates)} dates from {trade_dates[0]} to {trade_dates[-1]}")

    if not args.skip_stock_basic:
        fetch_stock_basic(conn, client)

    if not args.skip_daily:
        fetch_dataset_by_range(
            conn=conn,
            client=client,
            dataset="daily",
            api_name="daily",
            fields="ts_code,trade_date,open,high,low,close,pre_close,vol,amount",
            insert_sql="""
                INSERT INTO daily(ts_code, trade_date, open, high, low, close, pre_close, vol, amount)
                VALUES (:ts_code, :trade_date, :open, :high, :low, :close, :pre_close, :vol, :amount)
                ON CONFLICT(ts_code, trade_date) DO UPDATE SET
                    open=excluded.open,
                    high=excluded.high,
                    low=excluded.low,
                    close=excluded.close,
                    pre_close=excluded.pre_close,
                    vol=excluded.vol,
                    amount=excluded.amount
            """,
            trade_dates=trade_dates,
            chunk_size=args.chunk_size,
        )

    if not args.skip_adj_factor:
        fetch_dataset_by_range(
            conn=conn,
            client=client,
            dataset="adj_factor",
            api_name="adj_factor",
            fields="ts_code,trade_date,adj_factor",
            insert_sql="""
                INSERT INTO adj_factor(ts_code, trade_date, adj_factor)
                VALUES (:ts_code, :trade_date, :adj_factor)
                ON CONFLICT(ts_code, trade_date) DO UPDATE SET
                    adj_factor=excluded.adj_factor
            """,
            trade_dates=trade_dates,
            chunk_size=args.chunk_size,
        )

    counts = {
        "trade_dates": conn.execute("SELECT COUNT(*) FROM trade_dates").fetchone()[0],
        "stock_basic": conn.execute("SELECT COUNT(*) FROM stock_basic").fetchone()[0],
        "daily": conn.execute("SELECT COUNT(*) FROM daily").fetchone()[0],
        "adj_factor": conn.execute("SELECT COUNT(*) FROM adj_factor").fetchone()[0],
    }
    print(json.dumps({"db": str(db_path), "counts": counts}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
