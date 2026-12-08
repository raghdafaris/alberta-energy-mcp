from datetime import datetime, timedelta

import pytest

from aeso_mcp import store


def _hours(day: datetime, prices, loads):
    """24 rows for one market day. UTC is market time + 7 h (MST)."""
    rows = []
    for h in range(24):
        mpt = day + timedelta(hours=h)
        rows.append((mpt + timedelta(hours=7), mpt, prices[h], None, None, loads[h], None, datetime(2026, 1, 1)))
    return rows


@pytest.fixture
def db(tmp_path):
    """Two known days:
    2026-01-01: price = hour (0..23), load = 9000 + 10*hour
    2026-01-02: price = 100 except hour 18 = 900 (a spike) and hour 23 not settled; load = 10000 flat
    """
    path = tmp_path / "test.duckdb"
    con = store.connect(path)
    day1 = _hours(datetime(2026, 1, 1), [float(h) for h in range(24)], [9000.0 + 10 * h for h in range(24)])
    p2 = [100.0] * 24
    p2[18] = 900.0
    p2[23] = None
    day2 = _hours(datetime(2026, 1, 2), p2, [10000.0] * 24)
    store.upsert(con, day1 + day2)
    con.close()
    con = store.connect(path, read_only=True)
    yield con
    con.close()
