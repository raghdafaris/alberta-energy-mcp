from datetime import datetime

from aeso_mcp import store

PRICE = [
    {"begin_datetime_utc": "2026-01-01 07:00", "begin_datetime_mpt": "2026-01-01 00:00",
     "pool_price": "45.10", "forecast_pool_price": "50.00", "rolling_30day_avg": "60.25"},
    {"begin_datetime_utc": "2026-01-01 08:00", "begin_datetime_mpt": "2026-01-01 01:00",
     "pool_price": "", "forecast_pool_price": "48.00", "rolling_30day_avg": ""},
]
LOAD = [
    {"begin_datetime_utc": "2026-01-01 07:00", "begin_datetime_mpt": "2026-01-01 00:00",
     "alberta_internal_load": "9,850", "forecast_alberta_internal_load": "9900"},
]


def test_parsers():
    assert store.parse_ts("2026-01-01 07:00") == datetime(2026, 1, 1, 7)
    assert store.parse_num("9,850") == 9850.0
    assert store.parse_num("") is None


def test_merge_joins_price_and_load():
    rows = store.merge_records(PRICE, LOAD)
    assert len(rows) == 2
    first = rows[0]
    assert first[0] == datetime(2026, 1, 1, 7) and first[1] == datetime(2026, 1, 1, 0)
    assert first[2] == 45.10 and first[5] == 9850.0
    assert rows[1][2] is None          # unsettled price stays NULL


def test_upsert_latest_wins_and_null_never_erases(tmp_path):
    con = store.connect(tmp_path / "s.duckdb")
    store.upsert(con, store.merge_records(PRICE, LOAD))
    # Second refresh: hour 08:00 has now settled; hour 07:00 arrives without load.
    later = [dict(PRICE[1], pool_price="52.00"),
             dict(PRICE[0], pool_price="46.00")]
    store.upsert(con, store.merge_records(later, []))
    got = dict(con.execute("SELECT hour_utc, pool_price FROM hourly_market").fetchall())
    assert got[datetime(2026, 1, 1, 7)] == 46.0
    assert got[datetime(2026, 1, 1, 8)] == 52.0
    load = con.execute("SELECT internal_load FROM hourly_market WHERE hour_utc = '2026-01-01 07:00'").fetchone()[0]
    assert load == 9850.0               # not erased by the price-only refresh
    assert con.execute("SELECT count(*) FROM hourly_market").fetchone()[0] == 2
