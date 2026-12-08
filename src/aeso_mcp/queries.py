"""Read-only analytics over ``hourly_market``. Every function returns plain JSON-able data.

Dates are Alberta market-time calendar days (``hour_mpt``), inclusive at both ends.
Prices are CAD/MWh; load is MW. Hours whose pool price hasn't settled yet are excluded
from price statistics and counted separately.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

MAX_RANGE_DAYS = 1100   # about three years
MAX_ROWS = 400


class QueryError(ValueError):
    """Bad input from the caller (shown to the model so it can correct itself)."""


def parse_range(start: str, end: str, max_days: int = MAX_RANGE_DAYS) -> tuple[date, date]:
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as exc:
        raise QueryError("Dates must be ISO format YYYY-MM-DD.") from exc
    if e < s:
        raise QueryError(f"end ({e}) is before start ({s}).")
    if (e - s).days + 1 > max_days:
        raise QueryError(f"Range is {(e - s).days + 1} days; the maximum is {max_days}.")
    return s, e


def _bounds(s: date, e: date) -> list:
    """Half-open timestamp bounds on hour_mpt for days s..e inclusive."""
    return [s, e + timedelta(days=1)]


def _rows(cur) -> list[dict[str, Any]]:
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, (_clean(v) for v in row), strict=True)) for row in cur.fetchall()]


def _clean(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 2)
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ") if hasattr(v, "hour") else v.isoformat()
    return v


WHERE = "hour_mpt >= ? AND hour_mpt < ?"

SUMMARY_SQL = f"""
    SELECT
        count(*)                                        AS hours_in_range,
        count(pool_price)                               AS settled_hours,
        avg(pool_price)                                 AS avg_price,
        median(pool_price)                              AS median_price,
        min(pool_price)                                 AS min_price,
        max(pool_price)                                 AS max_price,
        stddev_samp(pool_price)                         AS price_stddev,
        count(*) FILTER (WHERE pool_price >= ?)         AS spike_hours,
        count(*) FILTER (WHERE pool_price = 0)          AS zero_price_hours,
        avg(internal_load)                              AS avg_load_mw,
        max(internal_load)                              AS peak_load_mw,
        min(internal_load)                              AS min_load_mw,
        sum(pool_price * internal_load) / nullif(sum(internal_load) FILTER (WHERE pool_price IS NOT NULL), 0)
                                                        AS load_weighted_avg_price
    FROM hourly_market
    WHERE {WHERE}
"""


def data_status(con) -> dict[str, Any]:
    cur = con.execute("""
        SELECT min(hour_mpt) AS first_hour, max(hour_mpt) AS last_hour, count(*) AS hours,
               max(hour_mpt) FILTER (WHERE pool_price IS NOT NULL) AS last_settled_price_hour,
               max(hour_mpt) FILTER (WHERE internal_load IS NOT NULL) AS last_load_hour
        FROM hourly_market
    """)
    status = _rows(cur)[0]
    try:
        last = _rows(con.execute(
            "SELECT refreshed_at, window_start, window_end FROM refresh_log ORDER BY refreshed_at DESC LIMIT 1"))
        status["last_refresh_utc"] = last[0]["refreshed_at"] if last else None
    except Exception:  # older files without refresh_log
        status["last_refresh_utc"] = None
    status["timezone"] = "America/Edmonton (market time)"
    status["units"] = {"price": "CAD/MWh", "load": "MW"}
    return status


def price_summary(con, start: str, end: str, spike_threshold: float = 500.0) -> dict[str, Any]:
    s, e = parse_range(start, end)
    result = _rows(con.execute(SUMMARY_SQL, [spike_threshold, *_bounds(s, e)]))[0]
    result.update({"start": s.isoformat(), "end": e.isoformat(), "spike_threshold": spike_threshold})
    if not result["hours_in_range"]:
        result["note"] = "No data in this range. Call data_status to see what dates are available."
    return result


def period_summary(con, start: str, end: str, grain: str = "day") -> list[dict[str, Any]]:
    if grain not in ("day", "week", "month"):
        raise QueryError("grain must be 'day', 'week' or 'month'.")
    s, e = parse_range(start, end)
    cur = con.execute(f"""
        SELECT CAST(date_trunc('{grain}', hour_mpt) AS DATE) AS period_start,
               count(pool_price) AS settled_hours,
               avg(pool_price) AS avg_price, min(pool_price) AS min_price, max(pool_price) AS max_price,
               avg(internal_load) AS avg_load_mw, max(internal_load) AS peak_load_mw
        FROM hourly_market WHERE {WHERE}
        GROUP BY 1 ORDER BY 1
        LIMIT {MAX_ROWS}
    """, _bounds(s, e))
    return _rows(cur)


def top_hours(con, start: str, end: str, metric: str = "price", n: int = 10,
              order: str = "highest") -> list[dict[str, Any]]:
    column = {"price": "pool_price", "load": "internal_load"}.get(metric)
    if column is None:
        raise QueryError("metric must be 'price' or 'load'.")
    if order not in ("highest", "lowest"):
        raise QueryError("order must be 'highest' or 'lowest'.")
    n = max(1, min(int(n), 50))
    s, e = parse_range(start, end)
    direction = "DESC" if order == "highest" else "ASC"
    cur = con.execute(f"""
        SELECT hour_mpt AS hour_start_market_time, pool_price, internal_load AS load_mw
        FROM hourly_market
        WHERE {WHERE} AND {column} IS NOT NULL
        ORDER BY {column} {direction}, hour_mpt
        LIMIT {n}
    """, _bounds(s, e))
    return _rows(cur)


def price_spikes(con, start: str, end: str, threshold: float = 500.0, limit: int = 25) -> dict[str, Any]:
    s, e = parse_range(start, end)
    limit = max(1, min(int(limit), 100))
    b = _bounds(s, e)
    count = con.execute(f"SELECT count(*) FROM hourly_market WHERE {WHERE} AND pool_price >= ?",
                        [*b, threshold]).fetchone()[0]
    by_day = _rows(con.execute(f"""
        SELECT CAST(hour_mpt AS DATE) AS day, count(*) AS spike_hours, max(pool_price) AS max_price
        FROM hourly_market WHERE {WHERE} AND pool_price >= ?
        GROUP BY 1 ORDER BY spike_hours DESC, day LIMIT {limit}
    """, [*b, threshold]))
    return {"start": s.isoformat(), "end": e.isoformat(), "threshold": threshold,
            "spike_hours": count, "top_days": by_day}


def compare_periods(con, a_start: str, a_end: str, b_start: str, b_end: str,
                    spike_threshold: float = 500.0) -> dict[str, Any]:
    a = price_summary(con, a_start, a_end, spike_threshold)
    b = price_summary(con, b_start, b_end, spike_threshold)
    change = {}
    for key in ("avg_price", "median_price", "max_price", "avg_load_mw", "peak_load_mw",
                "load_weighted_avg_price"):
        if a.get(key) is not None and b.get(key) is not None:
            diff = b[key] - a[key]
            change[key] = {"difference": round(diff, 2),
                           "percent": round(100 * diff / a[key], 1) if a[key] else None}
    return {"period_a": a, "period_b": b, "change_b_vs_a": change}


def hourly_profile(con, start: str, end: str) -> list[dict[str, Any]]:
    s, e = parse_range(start, end)
    cur = con.execute(f"""
        SELECT hour(hour_mpt) AS hour_of_day, avg(pool_price) AS avg_price, avg(internal_load) AS avg_load_mw,
               count(pool_price) AS settled_hours
        FROM hourly_market WHERE {WHERE}
        GROUP BY 1 ORDER BY 1
    """, _bounds(s, e))
    return _rows(cur)


def price_vs_load(con, start: str, end: str, bands: int = 5) -> dict[str, Any]:
    s, e = parse_range(start, end)
    bands = max(2, min(int(bands), 10))
    b = _bounds(s, e)
    corr = con.execute(f"SELECT corr(pool_price, internal_load) FROM hourly_market WHERE {WHERE}", b).fetchone()[0]
    rows = _rows(con.execute(f"""
        WITH x AS (
            SELECT pool_price, internal_load, ntile({bands}) OVER (ORDER BY internal_load) AS band
            FROM hourly_market
            WHERE {WHERE} AND pool_price IS NOT NULL AND internal_load IS NOT NULL
        )
        SELECT band, min(internal_load) AS load_from_mw, max(internal_load) AS load_to_mw,
               count(*) AS hours, avg(pool_price) AS avg_price, median(pool_price) AS median_price
        FROM x GROUP BY band ORDER BY band
    """, b))
    return {"start": s.isoformat(), "end": e.isoformat(),
            "correlation_price_load": round(corr, 3) if corr is not None else None,
            "load_bands": rows}
