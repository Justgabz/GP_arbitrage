from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from arbitrage.integrations.marketplaces.subito import (
    BOOKS_CATEGORY_ID,
    MAX_PAGE_SIZE,
    SubitoBrowseScraper,
    SubitoListing,
    SubitoScraper,
)


class FakeScraper:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.calls = []

    def search_by_query(self, query, **kwargs):
        self.calls.append((query, kwargs))
        return self.results


def _listing(identifier="urn:1", title="Libro", price=10.0, url="https://www.subito.it/a"):
    return SubitoListing(
        id=identifier,
        title=title,
        price=price,
        shippable=True,
        city="Roma",
        date_display="oggi",
        url=url,
        matched_query="Libro",
    )


def test_find_resolves_title_maps_and_sorts_listings():
    scraper = FakeScraper(
        [
            _listing(identifier="urn:expensive", price=12.5),
            _listing(identifier="urn:no-price", price=None),
            _listing(identifier="urn:cheap", price=4.25),
        ]
    )
    resolver_calls = []

    def resolver(identifier):
        resolver_calls.append(identifier)
        return "Il nome della rosa"

    adapter = SubitoBrowseScraper(
        title_resolver=resolver,
        scraper=scraper,
        category="37",
        shippable_only=True,
    )

    listings = adapter.find("8804668237", limit=10)

    assert resolver_calls == ["9788804668237"]
    assert scraper.calls == [
        (
            "Il nome della rosa",
            {"limit": 10, "category": "37", "shippable_only": True},
        )
    ]
    assert [listing.price for listing in listings] == [Decimal("4.25"), Decimal("12.5")]
    assert all(listing.identifier == "9788804668237" for listing in listings)
    assert all(listing.marketplace == "Subito" for listing in listings)
    assert all(listing.currency == "EUR" for listing in listings)
    assert all(listing.shipping_cost is None for listing in listings)


def test_find_skips_invalid_urls_and_respects_limit():
    scraper = FakeScraper(
        [
            _listing(identifier="urn:bad", price=1.0, url="/relative"),
            _listing(identifier="urn:2", price=3.0),
            _listing(identifier="urn:3", price=2.0),
        ]
    )
    adapter = SubitoBrowseScraper(
        title_resolver=lambda identifier: "Libro",
        scraper=scraper,
    )

    listings = adapter.find("9788804668237", limit=1)

    assert len(listings) == 1
    assert listings[0].price == Decimal("2.0")


def test_find_returns_empty_for_invalid_identifier_without_resolving():
    scraper = FakeScraper()
    called = False

    def resolver(identifier):
        nonlocal called
        called = True
        return "Libro"

    adapter = SubitoBrowseScraper(title_resolver=resolver, scraper=scraper)

    assert adapter.find("not-an-isbn") == []
    assert called is False
    assert scraper.calls == []


def test_find_returns_empty_when_title_is_not_resolved():
    scraper = FakeScraper([_listing()])
    adapter = SubitoBrowseScraper(title_resolver=lambda identifier: None, scraper=scraper)

    assert adapter.find("9788804668237") == []
    assert scraper.calls == []


def test_parse_ads_filters_blacklist_and_shippable_only():
    scraper = SubitoScraper()
    payload = {
        "ads": [
            {
                "urn": "ok",
                "subject": "1984 George Orwell",
                "features": [
                    {"uri": "/price", "values": [{"key": "8.50"}]},
                    {"uri": "/item_shippable", "values": [{"key": "1"}]},
                ],
                "geo": {"town": {"value": "Milano"}},
                "dates": {"display": "oggi"},
                "urls": {"default": "https://www.subito.it/ok"},
            },
            {
                "urn": "blacklisted",
                "subject": "Cerco 1984 George Orwell",
                "features": [{"uri": "/price", "values": [{"key": "1"}]}],
                "urls": {"default": "https://www.subito.it/blacklisted"},
            },
            {
                "urn": "not-shippable",
                "subject": "1984 edizione economica",
                "features": [
                    {"uri": "/price", "values": [{"key": "3"}]},
                    {"uri": "/item_shippable", "values": [{"key": "0"}]},
                ],
                "urls": {"default": "https://www.subito.it/not-shippable"},
            },
        ]
    }

    parsed = scraper._parse_ads(payload, matched_query="1984", shippable_only=True)

    assert len(parsed) == 1
    assert parsed[0].id == "ok"
    assert parsed[0].price == 8.5
    assert parsed[0].shippable is True


def test_build_candidate_queries_shortens_title():
    scraper = SubitoScraper()

    queries = scraper.build_candidate_queries(
        "L'arte della vittoria. Autobiografia del fondatore della Nike (Oscar bestsellers)"
    )

    # La coda "arte della" termina con uno stopword: non deve diventare query di ricerca.
    assert queries == ["arte della vittoria"]


def test_build_candidate_queries_never_produces_stopword_tail():
    scraper = SubitoScraper()

    queries = scraper.build_candidate_queries(
        "Fondamenti di fisica. Con Contenuto digitale (fornito elettronicamente)"
    )

    assert queries == ["Fondamenti di fisica"]
    assert "Fondamenti di" not in queries


def test_parse_ads_drops_zero_none_price_and_mismatched_category_or_type():
    scraper = SubitoScraper()
    payload = {
        "ads": [
            {
                "urn": "ok",
                "subject": "Halliday Fondamenti di fisica",
                "category": {"key": "38", "value": "Libri e Riviste"},
                "type": {"key": "s", "value": "In vendita"},
                "features": [{"uri": "/price", "values": [{"key": "15,50"}]}],
            },
            {
                "urn": "zero",
                "subject": "Libro a prezzo trattabile",
                "category": {"key": "38"},
                "features": [{"uri": "/price", "values": [{"key": "0"}]}],
            },
            {
                "urn": "no-price-service",
                "subject": "Ripetizioni di fisica",
                "category": {"key": "50"},
                "features": [{"uri": "/service", "values": [{"key": "7"}]}],
            },
            {
                "urn": "buy-ad",
                "subject": "Compro libri universitari",
                "category": {"key": "38"},
                "type": {"key": "b", "value": "In cerca di"},
                "features": [{"uri": "/price", "values": [{"key": "20"}]}],
            },
            {
                "urn": "wrong-cat-suggestion",
                "subject": "Bilancia elettronica",
                "category": {"key": "37"},
                "type": {"key": "s"},
                "features": [{"uri": "/price", "values": [{"key": "25"}]}],
            },
        ]
    }

    parsed = scraper._parse_ads(
        payload, matched_query="9788808182296", category=BOOKS_CATEGORY_ID
    )

    assert [item.id for item in parsed] == ["ok"]
    assert parsed[0].price == 15.5


def test_search_by_query_clamps_limit_to_hades_page_size(monkeypatch):
    scraper = SubitoScraper()
    captured = {}

    def fake_fetch(**kwargs):
        captured.update(kwargs)
        return {"ads": []}

    monkeypatch.setattr(scraper, "_fetch_page", fake_fetch)
    scraper.search_by_query("9788808182296", limit=200, use_fallback=False)

    assert captured["limit"] == MAX_PAGE_SIZE == 100


def test_find_isbn_only_searches_code_only_and_never_falls_back_to_title():
    scraper = FakeScraper(
        [
            _listing(identifier="urn:ok", title="Halliday Fondamenti", price=15.0),
            _listing(identifier="urn:zero", title="Trattabile", price=0.0),
            _listing(identifier="urn:none", title="Senza prezzo", price=None),
        ]
    )
    resolver_calls = []

    adapter = SubitoBrowseScraper(
        title_resolver=lambda code: resolver_calls.append(code) or "Fondamenti di fisica",
        scraper=scraper,
        category=BOOKS_CATEGORY_ID,
        isbn_only=True,
    )

    listings = adapter.find("8808182290", limit=200)

    assert resolver_calls == []
    assert scraper.calls == [
        (
            "9788808182296",
            {
                "limit": 100,
                "category": "38",
                "shippable_only": False,
                "use_fallback": False,
            },
        )
    ]
    assert [l.price for l in listings] == [Decimal("15.0")]
    assert all(l.identifier == "9788808182296" for l in listings)

    # Se l'ISBN non da' risultati NON si deve fare ricerca per titolo.
    empty_scraper = FakeScraper([])
    adapter_empty = SubitoBrowseScraper(
        title_resolver=lambda code: "Titolo qualsiasi",
        scraper=empty_scraper,
        category=BOOKS_CATEGORY_ID,
        isbn_only=True,
    )
    assert adapter_empty.find("9788808182296") == []
    assert len(empty_scraper.calls) == 1
    assert empty_scraper.calls[0][0] == "9788808182296"


def test_from_settings_isbn_only_default_category_applies_only_in_isbn_mode():
    base = dict(
        impersonate="chrome",
        timeout=15.0,
        max_retries=3,
        retry_backoff=2.0,
        min_delay=0.6,
        max_delay=1.4,
        category=None,
        shippable_only=False,
    )
    books_adapter = SubitoBrowseScraper.from_settings(
        SimpleNamespace(**base),
        isbn_only=True,
        default_category=BOOKS_CATEGORY_ID,
    )
    media_adapter = SubitoBrowseScraper.from_settings(SimpleNamespace(**base))

    assert books_adapter.isbn_only is True
    assert books_adapter.category == BOOKS_CATEGORY_ID
    assert media_adapter.isbn_only is False
    assert media_adapter.category is None

    explicit = SubitoBrowseScraper.from_settings(
        SimpleNamespace(**{**base, "category": "99"}),
        isbn_only=True,
        default_category=BOOKS_CATEGORY_ID,
    )
    assert explicit.category == "99"
