import asyncio
import json
from datetime import datetime

from aeso_mcp import server, store
from tests.conftest import _hours

EXPECTED_TOOLS = {"data_status", "price_summary", "period_summary", "top_hours", "price_spikes",
                  "compare_periods", "hourly_profile", "price_vs_load"}


def test_all_tools_registered_and_read_only():
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS
    assert all(t.annotations.read_only_hint for t in tools)
    assert all(t.description for t in tools)


def _make_db(tmp_path, monkeypatch):
    path = tmp_path / "srv.duckdb"
    con = store.connect(path)
    store.upsert(con, _hours(datetime(2026, 1, 1), [50.0] * 24, [9500.0] * 24))
    con.close()
    monkeypatch.setenv("AESO_DB_PATH", str(path))
    return path


def _payload(result):
    """Each tool returns one JSON object, sent as the first text block of the result."""
    return json.loads(result.content[0].text)


def test_tool_call_end_to_end(tmp_path, monkeypatch):
    _make_db(tmp_path, monkeypatch)
    out = _payload(asyncio.run(server.mcp.call_tool("price_summary", {"start": "2026-01-01", "end": "2026-01-01"})))
    assert out["avg_price"] == 50.0 and out["settled_hours"] == 24


def test_list_results_are_wrapped(tmp_path, monkeypatch):
    _make_db(tmp_path, monkeypatch)
    out = _payload(asyncio.run(server.mcp.call_tool("hourly_profile", {"start": "2026-01-01", "end": "2026-01-01"})))
    assert out["row_count"] == 24 and len(out["rows"]) == 24


def test_bad_input_returns_error_not_crash(tmp_path, monkeypatch):
    _make_db(tmp_path, monkeypatch)
    out = _payload(asyncio.run(server.mcp.call_tool("price_summary", {"start": "2026-02-01", "end": "2026-01-01"})))
    assert "error" in out


def test_ensure_database_keeps_local_copy_when_download_fails(tmp_path, monkeypatch):
    path = _make_db(tmp_path, monkeypatch)
    monkeypatch.setenv("AESO_DB_MAX_AGE_HOURS", "0")
    assert server.ensure_database(path, "https://invalid.example.invalid/aeso.duckdb") == path
