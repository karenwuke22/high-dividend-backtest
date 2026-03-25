#!/usr/bin/env python3
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FETCH_SCRIPT = ROOT / "scripts" / "fetch_tushare_market_data.py"

SHARDS = [
    ("p1", "20170401", "20190331"),
    ("p2", "20190401", "20210630"),
    ("p3", "20210701", "20231231"),
    ("p4", "20240101", "20260320"),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Tushare shard fetches in batches.")
    parser.add_argument("--token", default=os.environ.get("TUSHARE_TOKEN", ""), help="Tushare token")
    parser.add_argument("--sleep", type=float, default=0.01, help="Sleep seconds between API calls")
    parser.add_argument("--chunk-size", type=int, default=20, help="Trade dates per range chunk")
    parser.add_argument("--batch-size", type=int, default=2, help="Concurrent shard count")
    parser.add_argument("--shard-dir", default="market_data/shards", help="Shard DB directory")
    parser.add_argument("--log-dir", default="market_data/logs", help="Log directory")
    parser.add_argument("--skip-stock-basic", action="store_true", help="Skip stock_basic follow-up fetch")
    parser.add_argument("--reference-db", default="market_data/reference.sqlite3", help="Stock basic DB")
    return parser.parse_args()


def chunked(items: list[tuple[str, str, str]], size: int) -> list[list[tuple[str, str, str]]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def run_batch(batch: list[tuple[str, str, str]], args: argparse.Namespace, log_dir: Path, shard_dir: Path) -> None:
    processes = []
    env = os.environ.copy()
    env["TUSHARE_TOKEN"] = args.token
    for name, start_date, end_date in batch:
        db_path = shard_dir / f"{name}.sqlite3"
        log_path = log_dir / f"{name}.log"
        cmd = [
            sys.executable,
            str(FETCH_SCRIPT),
            "--db",
            str(db_path),
            "--start-date",
            start_date,
            "--end-date",
            end_date,
            "--sleep",
            str(args.sleep),
            "--chunk-size",
            str(args.chunk_size),
            "--skip-stock-basic",
        ]
        log_file = log_path.open("a", encoding="utf-8")
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        processes.append((name, proc, log_file))
        print(f"[batch] started {name} pid={proc.pid} log={log_path}")

    failed = []
    for name, proc, log_file in processes:
        code = proc.wait()
        log_file.close()
        print(f"[batch] finished {name} code={code}")
        if code != 0:
            failed.append(name)

    if failed:
        raise RuntimeError(f"shards failed: {', '.join(failed)}")


def fetch_stock_basic(args: argparse.Namespace) -> None:
    env = os.environ.copy()
    env["TUSHARE_TOKEN"] = args.token
    cmd = [
        sys.executable,
        str(FETCH_SCRIPT),
        "--db",
        args.reference_db,
        "--skip-daily",
        "--skip-adj-factor",
    ]
    print("[stock_basic] starting")
    subprocess.run(cmd, cwd=str(ROOT), env=env, check=True)
    print("[stock_basic] finished")


def main() -> int:
    args = parse_args()
    if not args.token:
        print("Missing TUSHARE_TOKEN or --token", file=sys.stderr)
        return 1

    shard_dir = ROOT / args.shard_dir
    log_dir = ROOT / args.log_dir
    shard_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    batches = chunked(SHARDS, args.batch_size)
    for idx, batch in enumerate(batches, start=1):
        print(f"[batch] starting group {idx}/{len(batches)}")
        run_batch(batch, args, log_dir, shard_dir)

    if not args.skip_stock_basic:
        fetch_stock_basic(args)

    print("[done] all shard batches completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
