from __future__ import annotations

import json

from arbitrage.diagnostics.fixtures import FixtureStore, ReplaySession
from arbitrage.integrations.buyback.momox import MomoxClient


def test_legacy_momox_runs_offline_against_fixture(tmp_path):
    store = FixtureStore(tmp_path)
    url = "https://www.momox.it/api/v4/media/offer/"
    params = {"ean": "9780306406157"}
    store.save(
        {"method": "GET", "url": url, "params": params, "headers": {"X-API-TOKEN": "secret"}},
        {
            "status_code": 200,
            "headers": {"content-type": "application/json"},
            "text": json.dumps(
                {
                    "status": "offer",
                    "price": "20.00",
                    "demand_rating": 4,
                    "warehouse_status": 1,
                    "product": {"type": "book", "title": "Test book"},
                }
            ),
        },
    )
    client = MomoxClient(
        api_token="not-written-to-fixture",
        session=ReplaySession(store),
        min_delay=0,
        max_delay=0,
        retries=0,
        sleep=lambda _: None,
    )
    result = client.lookup("0306406152")
    assert result.identifier == "9780306406157"
    assert str(result.price) == "20.00"
    assert result.title == "Test book"
    assert result.item_type == "book"


def test_legacy_momox_no_offer_is_not_an_error(tmp_path):
    store = FixtureStore(tmp_path)
    url = "https://www.momox.it/api/v4/media/offer/"
    store.save(
        {"method": "GET", "url": url, "params": {"ean": "9780306406157"}},
        {
            "status_code": 200,
            "text": json.dumps({"status": "no_offer", "price": None, "product": {"type": "book"}}),
        },
    )
    client = MomoxClient(
        api_token="test",
        session=ReplaySession(store),
        min_delay=0,
        max_delay=0,
        retries=0,
        sleep=lambda _: None,
    )
    result = client.lookup("9780306406157")
    assert result.price is None
    assert result.error is None
