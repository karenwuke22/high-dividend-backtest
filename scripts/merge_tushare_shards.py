#!/usr/bin/env python3
import argparse
import json
import sqlite3
from pathlib import Path

from fetch_tushare_market_data import get_conn, utc_now, write_metadata


DEFAULT_OUTPUT = "market_data/market_data_merged.sqlite3"
DEFAULT_REFERENCE = "market_data/reference.sqlite3"
DEFAULT_SHARDS = [
    "market_data/shards/p1.sqlite3",
    "market_data/shards/p2.sqlite3",
    "market_data/shards/p3.sqlite3",
    "market_data/shards/p4.sqlite3",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Merge shard SQLite databases into one market data DB.")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Merged SQLite output path")
    parser.add_argument("--reference-db", default=DEFAULT_REFERENCE, help="Optional stock_basic source db")
    parser.add_argument("--shards", nargs="+", default=DEFAULT_SHARDS, help="Shard db paths")
    return parser.parse_args()


def table_count(conn: sqlite3.Connection, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def merge_table(conn: sqlite3.Connection, alias: str, table: str, columns: str) -> None:
    conn.execute(f"INSERT OR IGNORE INTO {table} ({columns}) SELECT {columns} FROM {alias}.{table}")


def merge_stock_basic(conn: sqlite3.Connection, alias: str) -> None:
    conn.execute(
        """
        INSERT INTO stock_basic(
            ts_code, symbol, name, area, industry, cnspell, market, list_status, list_date, delist_date, is_hs, updated_at
        )
        SELECT
            ts_code, symbol, name, area, industry, cnspell, market, list_status, list_date, delist_date, is_hs, updated_at
        FROM ref.stock_basic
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
        """
    )


def main() -> int:
    args = parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(output) + suffix)
        if sidecar.exists():
            sidecar.unlink()

    conn = get_conn(output)
    summary: dict[str, dict[str, int]] = {}

    shard_columns = {
        "trade_dates": "trade_date",
        "daily": "ts_code, trade_date, open, high, low, close, pre_close, vol, amount",
        "adj_factor": "ts_code, trade_date, adj_factor",
    }

    with conn:
        write_metadata(conn, "merged_at", utc_now())
        write_metadata(conn, "merged_shards", json.dumps(args.shards, ensure_ascii=True))

    for idx, shard_path_str in enumerate(args.shards):
        shard_path = Path(shard_path_str)
        alias = f"s{idx}"
        print(f"[merge] shard {shard_path}")
        conn.execute(f"ATTACH DATABASE ? AS {alias}", (str(shard_path),))
        before = {table: table_count(conn, table) for table in shard_columns}
        with conn:
            for table, columns in shard_columns.items():
                merge_table(conn, alias, table, columns)
        after = {table: table_count(conn, table) for table in shard_columns}
        summary[shard_path.name] = {table: after[table] - before[table] for table in shard_columns}
        conn.execute(f"DETACH DATABASE {alias}")

    reference_db = Path(args.reference_db)
    if reference_db.exists():
        print(f"[merge] stock_basic from {reference_db}")
        conn.execute("ATTACH DATABASE ? AS ref", (str(reference_db),))
        with conn:
            merge_stock_basic(conn, "ref")
        conn.execute("DETACH DATABASE ref")

    with conn:
        write_metadata(conn, "merge_summary", json.dumps(summary, ensure_ascii=True))

    counts = {
        "trade_dates": table_count(conn, "trade_dates"),
        "daily": table_count(conn, "daily"),
        "adj_factor": table_count(conn, "adj_factor"),
        "stock_basic": table_count(conn, "stock_basic"),
    }
    print(json.dumps({"output": str(output), "counts": counts, "summary": summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
