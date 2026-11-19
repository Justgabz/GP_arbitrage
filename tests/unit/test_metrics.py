from decimal import Decimal

from arbitrage.diagnostics.metrics import (
    compare_listings,
    compare_valuations,
    summarize_listings,
    summarize_valuations,
)


def test_summarize_valuations_counts_statuses_and_prices():
    records = [
        {"identifier": "a", "status": "offer", "price": "10.00", "item_type": "book"},
        {"identifier": "b", "status": "offer", "price": "20.00", "item_type": "book"},
        {"identifier": "c", "status": "no_offer", "price": None, "item_type": "book"},
        {"identifier": "d", "status": "error", "error": "HTTP 429"},
    ]
    summary = summarize_valuations(records)
    assert summary["total"] == 4
    assert summary["by_status"] == {"error": 1, "no_offer": 1, "offer": 2}
    assert summary["buyback_total"] == "30.00"
    assert summary["offer_average"] == "15.00"
    assert summary["offer_median"] == "15.00"


def test_compare_detects_offer_lost_as_regression():
    before = [{"identifier": "a", "status": "offer", "price": "10.00"}]
    after = [{"identifier": "a", "status": "no_offer", "price": None}]
    diff = compare_valuations(before, after)
    assert diff["summary"]["regressions"] == 1
    assert diff["regressions"][0]["identifier"] == "a"


def test_compare_price_tolerance_and_identifier_changes():
    before = [
        {"identifier": "a", "status": "offer", "price": "10.00"},
        {"identifier": "b", "status": "no_offer", "price": None},
    ]
    after = [
        {"identifier": "a", "status": "offer", "price": "10.05"},
        {"identifier": "c", "status": "offer", "price": "3.00"},
    ]
    diff = compare_valuations(before, after, price_tolerance=Decimal("0.10"))
    assert diff["summary"]["price_changes"] == 0
    assert diff["added"] == ["c"]
    assert diff["removed"] == ["b"]


def test_compare_listings_detects_removed_and_changed_shipping():
    before = [
        {"query": "a", "url": "https://x/1", "price": "5", "shipping_cost": "2"},
        {"query": "a", "url": "https://x/2", "price": "8", "shipping_cost": None},
    ]
    after = [{"query": "a", "url": "https://x/1", "price": "5", "shipping_cost": "3"}]
    diff = compare_listings(before, after)
    assert diff["summary"]["removed"] == 1
    assert diff["summary"]["shipping_changes"] == 1
    assert diff["summary"]["price_changes"] == 0


def test_summarize_listings_includes_shipping_and_query():
    rows = [
        {"query": "a", "marketplace": "eBay", "price": "4.00", "shipping_cost": "2.00"},
        {"query": "a", "marketplace": "eBay", "price": "8.00", "shipping_cost": None},
    ]
    summary = summarize_listings(rows)
    assert summary["total"] == 2
    assert summary["by_query"] == {"a": 2}
    assert summary["with_shipping"] == 1
    assert summary["price_median"] == "6.00"
