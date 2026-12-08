"""Paths and the published data location."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_DB_URL = (
    "https://github.com/raghdafaris/alberta-energy-mcp/releases/download/data-latest/aeso.duckdb"
)


def db_path() -> Path:
    return Path(os.environ.get("AESO_DB_PATH", Path.home() / ".aeso-mcp" / "aeso.duckdb")).expanduser()


def db_url() -> str:
    return os.environ.get("AESO_DB_URL", DEFAULT_DB_URL)


def max_age_hours() -> float:
    """Re-download the published file when the local copy is older than this."""
    return float(os.environ.get("AESO_DB_MAX_AGE_HOURS", "24"))
