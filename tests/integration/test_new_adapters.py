from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from curl_cffi.requests import RequestsError

from arbitrage.diagnostics.fixtures import FixtureStore, ReplaySession
from arbitrage.integrations.buyback.base import ProviderConfigurationError
from arbitrage.integrations.buyback.momox import MomoxClient
from arbitrage.integrations.marketplaces.ebay import (
    EbayBrowseScraper,
    EbayConfigurationError,
    _extract_isbn_from_text,
    _same_isbn,
)
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper

ISBN = "9780306406157"
MOMOX_URL = "https://www.momox.it/api/v4/media/offer/"


class FakeResponse:
    def __init__(self, payload, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers: dict[str, str] = {}
        self.text = json.dumps(payload)
        self.url = ""

    def json(self):
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RequestsError(f"HTTP {self.status_code}", response=self)


class FakeEbaySession:
    def __init__(self, *, total: int = 1, items=None) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.total = total
        self.items = items if items is not None else [_ebay_item()]

    def request(self, method: str, url: str, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/identity/v1/oauth2/token"):
            return FakeResponse({"access_token": "fixture-token"})
        return FakeResponse({"total": self.total, "itemSummaries": self.items})


def _ebay_item() -> dict:
    return {
        "itemId": "123",
        "title": "Libro usato",
        "itemWebUrl": "https://www.ebay.it/itm/123",
        "price": {"value": "5.00", "currency": "EUR"},
        "shippingOptions": [{"shippingCost": {"value": "2.00"}}],
    }


def test_new_momox_adapter_reads_offer_fixture(tmp_path):
    store = FixtureStore(tmp_path)
    store.save(
        {
            "method": "GET",
            "url": MOMOX_URL,
            "params": {"ean": ISBN},
            "headers": {"X-API-TOKEN": "secret"},
        },
        {
            "status_code": 200,
            "headers": {"content-type": "application/json"},
            "text": json.dumps(
                {"status": "offer", "price": "20.00", "product": {"type": "book"}}
            ),
        },
    )
    client = MomoxClient(
        api_token="not-written-to-fixture",
        session=ReplaySession(store),
        min_delay=0.0,
        max_delay=1.0,
        retries=0,
    )

    quote = client.lookup(ISBN)

    assert quote.status == "offer"
    assert quote.price == Decimal("20.00")
    assert quote.item_type == "book"
    assert "secret" not in json.dumps(store.load("GET", MOMOX_URL, {"ean": ISBN}))


def test_new_momox_adapter_maps_no_offer_statuses(tmp_path):
    store = FixtureStore(tmp_path)
    store.save(
        {"method": "GET", "url": MOMOX_URL, "params": {"ean": ISBN}},
        {
            "status_code": 200,
            "text": json.dumps({"status": "no_offer", "product": {"type": "book"}}),
        },
    )
    client = MomoxClient(
        api_token="token",
        session=ReplaySession(store),
        min_delay=0.0,
        max_delay=1.0,
        retries=0,
    )

    quote = client.lookup(ISBN)

    assert quote.status == "no_offer"
    assert quote.price is None


def test_new_momox_adapter_requires_token():
    client = MomoxClient(api_token="", session=object(), min_delay=0.0)
    with pytest.raises(ProviderConfigurationError, match="token non configurato"):
        client.lookup(ISBN)


def test_new_momox_adapter_rejects_invalid_identifier():
    client = MomoxClient(api_token="token", session=object())
    with pytest.raises(ValueError, match="non valido"):
        client.lookup("invalid")


def test_ebay_adapter_finds_listing_from_search_response():
    session = FakeEbaySession()
    scraper = EbayBrowseScraper(
        client_id="id",
        client_secret="secret",
        session=session,
        delay_range=(0, 0),
    )

    listings = scraper.find(ISBN, limit=10)

    assert len(listings) == 1
    listing = listings[0]
    assert listing.identifier == ISBN
    assert listing.price == Decimal("5.00")
    assert listing.shipping_cost == Decimal("2.00")
    assert listing.marketplace == "eBay"
    assert listing.url == "https://www.ebay.it/itm/123"
    assert any(call[1].endswith("/oauth2/token") for call in session.calls)


def test_ebay_adapter_requires_credentials(monkeypatch):
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)
    scraper = EbayBrowseScraper(session=FakeEbaySession(), delay_range=(0, 0))

    with pytest.raises(EbayConfigurationError):
        scraper.search(None, 5, ISBN)


def test_ebay_isbn_helpers_select_requested_isbn():
    payload = {"title": f"Libro {ISBN}"}
    assert _extract_isbn_from_text(payload, ISBN) == ISBN
    assert _extract_isbn_from_text(payload, "9780131103627") is None
    assert _same_isbn("0306406152", ISBN)


class FakeVintedClient:
    def __init__(self, pages: dict[int, list]) -> None:
        self.pages = pages
        self.calls: list[dict] = []

    def search(self, params):
        self.calls.append(dict(params))
        if self.pages == "repeat":
            return [_vinted_item(1, "Libro", "10.00")]
        return list(self.pages.get(int(params["page"]), []))


def _vinted_item(item_id: int, title: str, price: str):
    return SimpleNamespace(
        id=item_id,
        title=title,
        price=price,
        currency="EUR",
        url=f"/items/{item_id}-libro",
    )


def test_vinted_adapter_builds_absolute_urls_and_filters_price():
    client = FakeVintedClient(
        {1: [_vinted_item(1, "Libro valido", "10.00"), _vinted_item(2, "Troppo caro", "99.00")], 2: []}
    )
    scraper = VintedBrowseScraper(max_pages=3, request_delay=0, client=client)

    listings = scraper.search(ISBN, max_price=50)

    assert len(listings) == 1
    assert listings[0].url == "https://www.vinted.it/items/1-libro"
    assert listings[0].identifier == ISBN
    assert listings[0].marketplace == "Vinted"


def test_vinted_adapter_stops_on_repeated_page():
    client = FakeVintedClient("repeat")
    scraper = VintedBrowseScraper(max_pages=5, request_delay=0, client=client)

    listings = scraper.search(ISBN)

    assert len(listings) == 1
    assert len(client.calls) == 2


def test_vinted_find_uses_default_search():
    client = FakeVintedClient({1: [_vinted_item(1, "Libro", "10.00")], 2: []})
    scraper = VintedBrowseScraper(max_pages=2, request_delay=0, client=client)

    assert len(scraper.find(ISBN)) == 1
