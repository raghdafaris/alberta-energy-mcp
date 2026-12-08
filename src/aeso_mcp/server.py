"""MCP server: lets an AI assistant (e.g. Claude Desktop) answer questions about the
Alberta electricity market from a local DuckDB file of hourly AESO data.

All tools are read-only. The database is opened read-only; inputs are validated and
result sizes are capped. On start-up the server downloads the latest published data
file if there is no local copy or it is older than AESO_DB_MAX_AGE_HOURS.
"""

from __future__ import annotations

import logging
import os
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import queries, store
from .config import db_path, db_url, max_age_hours

log = logging.getLogger("aeso_mcp")
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

mcp = MCPServer(
    name="alberta-energy",
    instructions=(
        "Hourly Alberta electricity market data from AESO: settled pool price (CAD/MWh) and "
        "Alberta Internal Load (MW). Dates are Alberta market-time days (YYYY-MM-DD), inclusive. "
        "Call data_status first to see the available date range. Prefer the specific tools; "
        "quote numbers with units and the date range they cover."
    ),
)


def ensure_database(path: Path | None = None, url: str | None = None) -> Path:
    """Download the published DuckDB file if missing or stale. Keeps the old copy on failure."""
    path = path or db_path()
    url = url or db_url()
    stale = not path.exists() or (time.time() - path.stat().st_mtime) / 3600 > max_age_hours()
    if stale and url:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                part.write_bytes(resp.read())
            os.replace(part, path)   # atomic swap: a failed download never leaves a broken file
            log.info("Downloaded latest data to %s", path)
        except Exception as exc:  # network down, release missing: fall back to what we have
            log.warning("Could not download %s (%s)", url, exc)
            part.unlink(missing_ok=True)
    if not path.exists():
        raise FileNotFoundError(f"No data file at {path}. Run aeso-refresh or set AESO_DB_URL.")
    return path


@contextmanager
def _db():
    con = store.connect(db_path(), read_only=True)
    try:
        yield con
    finally:
        con.close()


def _call(fn, *args, **kwargs) -> dict:
    """Run a query and always return one JSON object (lists are wrapped as {"rows": [...]})."""
    try:
        with _db() as con:
            result = fn(con, *args, **kwargs)
    except queries.QueryError as exc:
        return {"error": str(exc)}
    return result if isinstance(result, dict) else {"rows": result, "row_count": len(result)}


@mcp.tool(annotations=READ_ONLY)
def data_status() -> dict:
    """Available date range, number of hours, latest settled price hour and last refresh time."""
    return _call(queries.data_status)


@mcp.tool(annotations=READ_ONLY)
def price_summary(start: str, end: str, spike_threshold: float = 500.0) -> dict:
    """Price and load statistics for a date range (YYYY-MM-DD, inclusive, market time):
    average, median, min, max and load-weighted price, spike hours (price >= spike_threshold),
    $0 hours, and average/peak/minimum load."""
    return _call(queries.price_summary, start, end, spike_threshold)


@mcp.tool(annotations=READ_ONLY)
def period_summary(start: str, end: str, grain: str = "day") -> dict:
    """Average/min/max price and average/peak load per day, week or month (grain) in a date range."""
    return _call(queries.period_summary, start, end, grain)


@mcp.tool(annotations=READ_ONLY)
def top_hours(start: str, end: str, metric: str = "price", n: int = 10, order: str = "highest") -> dict:
    """The n highest or lowest hours by price or load (metric) in a date range, with price and load for each."""
    return _call(queries.top_hours, start, end, metric, n, order)


@mcp.tool(annotations=READ_ONLY)
def price_spikes(start: str, end: str, threshold: float = 500.0, limit: int = 25) -> dict:
    """How many hours priced at or above threshold, and the days with the most spike hours."""
    return _call(queries.price_spikes, start, end, threshold, limit)


@mcp.tool(annotations=READ_ONLY)
def compare_periods(a_start: str, a_end: str, b_start: str, b_end: str, spike_threshold: float = 500.0) -> dict:
    """Compare two date ranges (A and B): full summaries for each plus the change from A to B."""
    return _call(queries.compare_periods, a_start, a_end, b_start, b_end, spike_threshold)


@mcp.tool(annotations=READ_ONLY)
def hourly_profile(start: str, end: str) -> dict:
    """Average price and load for each hour of the day (0-23, market time) across a date range."""
    return _call(queries.hourly_profile, start, end)


@mcp.tool(annotations=READ_ONLY)
def price_vs_load(start: str, end: str, bands: int = 5) -> dict:
    """How price relates to demand: correlation, and average/median price per load band (quantiles)."""
    return _call(queries.price_vs_load, start, end, bands)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ensure_database()
    mcp.run("stdio")


if __name__ == "__main__":
    main()
