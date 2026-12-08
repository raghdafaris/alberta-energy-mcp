"""DuckDB storage: one row per market hour, latest value wins.

Table ``hourly_market``
    hour_utc            TIMESTAMP  primary key (start of the hour, UTC)
    hour_mpt            TIMESTAMP  same hour in Alberta market time, as AESO publishes it
    pool_price          DOUBLE     settled pool price, CAD/MWh (NULL until the hour settles)
    forecast_pool_price DOUBLE
    rolling_30day_avg   DOUBLE
    internal_load       DOUBLE     actual Alberta Internal Load, MW (NULL until published)
    forecast_load       DOUBLE
    updated_at          TIMESTAMP  when this row was last written

Table ``refresh_log`` records every refresh (window, rows, time) so the server can report freshness.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

SCHEMA = """
CREATE TABLE IF NOT EXISTS hourly_market (
    hour_utc            TIMESTAMP PRIMARY KEY,
    hour_mpt            TIMESTAMP NOT NULL,
    pool_price          DOUBLE,
    forecast_pool_price DOUBLE,
    rolling_30day_avg   DOUBLE,
    internal_load       DOUBLE,
    forecast_load       DOUBLE,
    updated_at          TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS refresh_log (
    refreshed_at  TIMESTAMP NOT NULL,
    window_start  DATE NOT NULL,
    window_end    DATE NOT NULL,
    price_rows    INTEGER NOT NULL,
    load_rows     INTEGER NOT NULL
);
"""

AESO_TS_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")


def connect(path: str | Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    path = Path(path)
    if not read_only:
        path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path), read_only=read_only)
    if not read_only:
        con.execute(SCHEMA)
    return con


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in AESO_TS_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    raise ValueError(f"Unrecognised AESO timestamp: {value!r}")


def parse_num(value: Any) -> float | None:
    """AESO sends numbers as strings; empty string means 'not available yet'."""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    return float(text) if text else None


def merge_records(price_records: list[dict], load_records: list[dict]) -> list[tuple]:
    """Join price and load records on the UTC hour into rows for ``hourly_market``."""
    rows: dict[datetime, dict[str, Any]] = {}
    for r in price_records:
        utc = parse_ts(r.get("begin_datetime_utc"))
        if utc is None:
            continue
        row = rows.setdefault(utc, {"hour_mpt": parse_ts(r.get("begin_datetime_mpt"))})
        row["pool_price"] = parse_num(r.get("pool_price"))
        row["forecast_pool_price"] = parse_num(r.get("forecast_pool_price"))
        row["rolling_30day_avg"] = parse_num(r.get("rolling_30day_avg"))
    for r in load_records:
        utc = parse_ts(r.get("begin_datetime_utc"))
        if utc is None:
            continue
        row = rows.setdefault(utc, {"hour_mpt": parse_ts(r.get("begin_datetime_mpt"))})
        row["internal_load"] = parse_num(r.get("alberta_internal_load"))
        row["forecast_load"] = parse_num(r.get("forecast_alberta_internal_load"))

    now = datetime.now(UTC).replace(tzinfo=None)
    out = []
    for utc, row in sorted(rows.items()):
        if row.get("hour_mpt") is None:
            continue
        out.append((utc, row["hour_mpt"], row.get("pool_price"), row.get("forecast_pool_price"),
                    row.get("rolling_30day_avg"), row.get("internal_load"), row.get("forecast_load"),
                    now))
    return out


def upsert(con: duckdb.DuckDBPyConnection, rows: list[tuple]) -> int:
    """Insert or update hours. A NULL from a partial record never erases a value already stored."""
    if not rows:
        return 0
    con.execute("CREATE TEMP TABLE IF NOT EXISTS staging AS SELECT * FROM hourly_market LIMIT 0")
    con.execute("DELETE FROM staging")
    con.executemany("INSERT INTO staging VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    # Update existing hours (keeping stored values where the new record is NULL), then add new hours.
    con.execute("""
        UPDATE hourly_market AS t SET
            hour_mpt            = s.hour_mpt,
            pool_price          = coalesce(s.pool_price, t.pool_price),
            forecast_pool_price = coalesce(s.forecast_pool_price, t.forecast_pool_price),
            rolling_30day_avg   = coalesce(s.rolling_30day_avg, t.rolling_30day_avg),
            internal_load       = coalesce(s.internal_load, t.internal_load),
            forecast_load       = coalesce(s.forecast_load, t.forecast_load),
            updated_at          = s.updated_at
        FROM staging AS s
        WHERE t.hour_utc = s.hour_utc
    """)
    con.execute("""
        INSERT INTO hourly_market
        SELECT s.* FROM staging AS s
        WHERE NOT EXISTS (SELECT 1 FROM hourly_market AS t WHERE t.hour_utc = s.hour_utc)
    """)
    return len(rows)


def log_refresh(con, window_start, window_end, price_rows: int, load_rows: int) -> None:
    con.execute("INSERT INTO refresh_log VALUES (?, ?, ?, ?, ?)",
                [datetime.now(UTC).replace(tzinfo=None), window_start, window_end, price_rows, load_rows])
