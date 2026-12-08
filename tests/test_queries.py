import pytest

from aeso_mcp import queries


def test_price_summary_day1(db):
    r = queries.price_summary(db, "2026-01-01", "2026-01-01")
    assert r["hours_in_range"] == 24
    assert r["settled_hours"] == 24
    assert r["avg_price"] == 11.5
    assert r["min_price"] == 0 and r["max_price"] == 23
    assert r["zero_price_hours"] == 1
    assert r["spike_hours"] == 0
    assert r["peak_load_mw"] == 9230


def test_price_summary_excludes_unsettled_hour(db):
    r = queries.price_summary(db, "2026-01-02", "2026-01-02")
    assert r["hours_in_range"] == 24
    assert r["settled_hours"] == 23
    assert r["spike_hours"] == 1
    assert r["avg_price"] == round((22 * 100 + 900) / 23, 2)


def test_load_weighted_price(db):
    # Day 2 has flat load, so the load-weighted price equals the plain average of settled hours.
    r = queries.price_summary(db, "2026-01-02", "2026-01-02")
    assert r["load_weighted_avg_price"] == r["avg_price"]


def test_period_summary_by_day(db):
    rows = queries.period_summary(db, "2026-01-01", "2026-01-02", "day")
    assert [r["period_start"] for r in rows] == ["2026-01-01", "2026-01-02"]
    assert rows[1]["max_price"] == 900


def test_top_hours(db):
    rows = queries.top_hours(db, "2026-01-01", "2026-01-02", "price", 2)
    assert rows[0]["pool_price"] == 900
    assert rows[0]["hour_start_market_time"].startswith("2026-01-02 18:00")
    lowest = queries.top_hours(db, "2026-01-01", "2026-01-02", "price", 1, "lowest")
    assert lowest[0]["pool_price"] == 0


def test_price_spikes(db):
    r = queries.price_spikes(db, "2026-01-01", "2026-01-02", threshold=500)
    assert r["spike_hours"] == 1
    assert r["top_days"][0]["day"] == "2026-01-02"


def test_compare_periods(db):
    r = queries.compare_periods(db, "2026-01-01", "2026-01-01", "2026-01-02", "2026-01-02")
    assert r["change_b_vs_a"]["avg_price"]["difference"] == round(r["period_b"]["avg_price"] - 11.5, 2)


def test_hourly_profile(db):
    rows = queries.hourly_profile(db, "2026-01-01", "2026-01-02")
    assert len(rows) == 24
    assert rows[18]["avg_price"] == (18 + 900) / 2


def test_price_vs_load(db):
    r = queries.price_vs_load(db, "2026-01-01", "2026-01-01", bands=4)
    assert r["correlation_price_load"] == 1.0   # day 1: price and load both rise with the hour
    assert len(r["load_bands"]) == 4


def test_data_status(db):
    s = queries.data_status(db)
    assert s["hours"] == 48
    assert s["first_hour"].startswith("2026-01-01 00:00")
    assert s["last_settled_price_hour"].startswith("2026-01-02 22:00")


@pytest.mark.parametrize("start,end", [("2026-01-05", "2026-01-01"), ("01/01/2026", "2026-01-02"),
                                       ("2020-01-01", "2026-01-01")])
def test_bad_ranges_raise(db, start, end):
    with pytest.raises(queries.QueryError):
        queries.price_summary(db, start, end)


def test_bad_options_raise(db):
    with pytest.raises(queries.QueryError):
        queries.top_hours(db, "2026-01-01", "2026-01-02", metric="volume")
    with pytest.raises(queries.QueryError):
        queries.period_summary(db, "2026-01-01", "2026-01-02", grain="hour")
