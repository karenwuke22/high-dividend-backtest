#!/usr/bin/env python3
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FETCH_SCRIPT = ROOT / "scripts" / "fetch_tushare_market_data.py"
DB_PATH = ROOT / "market_data" / "shards" / "p3.sqlite3"
LOG_PATH = ROOT / "market_data" / "logs" / "p3_resume.log"


def run_step(args: list[str], log_file) -> None:
    cmd = [sys.executable, str(FETCH_SCRIPT), "--db", str(DB_PATH), *args]
    subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=os.environ.copy(),
        stdout=log_file,
        stderr=subprocess.STDOUT,
        check=True,
    )


def main() -> int:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("ab", buffering=0) as log_file:
        run_step(
            [
                "--start-date",
                "20230224",
                "--end-date",
                "20231231",
                "--sleep",
                "0.02",
                "--chunk-size",
                "10",
                "--skip-stock-basic",
                "--skip-adj-factor",
            ],
            log_file,
        )
        run_step(
            [
                "--start-date",
                "20210701",
                "--end-date",
                "20231231",
                "--sleep",
                "0.02",
                "--chunk-size",
                "10",
                "--skip-stock-basic",
                "--skip-daily",
            ],
            log_file,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
