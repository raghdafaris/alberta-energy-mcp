"""Refresh the local DuckDB file from the AESO API.

    aeso-refresh                      # last 3 days through today (pool prices settle late)
    aeso-refresh --start 2024-01-01   # backfill from a date through today

Needs AESO_API_KEY. Overlapping windows are safe: each hour keeps its latest values.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import store
from .aeso_api import AesoClient
from .config import db_path

MARKET_TZ = ZoneInfo("America/Edmonton")


def market_today() -> date:
    return datetime.now(MARKET_TZ).date()


def run(start: date, end: date, path: str, client: AesoClient) -> tuple[int, int, int]:
    prices = client.pool_price(start, end)
    loads = client.internal_load(start, end)
    rows = store.merge_records(prices, loads)
    con = store.connect(path)
    try:
        written = store.upsert(con, rows)
        store.log_refresh(con, start, end, len(prices), len(loads))
        con.execute("CHECKPOINT")
    finally:
        con.close()
    return len(prices), len(loads), written


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(description="Refresh the AESO DuckDB file.")
    p.add_argument("--start", type=date.fromisoformat, help="first market day (default: 3 days ago)")
    p.add_argument("--end", type=date.fromisoformat, help="last market day (default: today)")
    p.add_argument("--db", default=None, help="DuckDB file (default: AESO_DB_PATH or ~/.aeso-mcp/aeso.duckdb)")
    args = p.parse_args(argv)

    end = args.end or market_today()
    start = args.start or end - timedelta(days=3)
    path = args.db or str(db_path())
    key = os.environ.get("AESO_API_KEY", "").strip()  # pasted keys often carry a trailing newline
    if not key:
        print("Set AESO_API_KEY first.", file=sys.stderr)
        return 2

    n_price, n_load, written = run(start, end, path, AesoClient(key))
    print(f"{start}..{end}: {n_price} price records, {n_load} load records -> {written} hours written to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
