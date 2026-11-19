from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.core.models import BuybackQuote, Listing, Opportunity
from arbitrage.storage.market import MarketDatabase, from_cents, legacy_result_summary, to_cents

ISBN = "9780306406157"
ISBN2 = "9780131103627"


def _database(tmp_path: Path) -> MarketDatabase:
    return MarketDatabase(tmp_path / "books.db").initialize()


def _quote(
    identifier: str = ISBN,
    price: str | None = "12.50",
    *,
    error: str | None = None,
    item_type: str | None = "book",
) -> BuybackQuote:
    return BuybackQuote(
        provider="Momox",
        identifier=identifier,
        price=None if price is None else Decimal(price),
        title="Libro",
        item_type=item_type,
        error=error,
    )


def _listing(
    identifier: str = ISBN,
    *,
    url: str = "https://example.test/1",
    price: str = "5.00",
    marketplace: str = "eBay",
) -> Listing:
    return Listing(
        title="Libro",
        url=url,
        price=Decimal(price),
        currency="EUR",
        identifier=identifier,
        shipping_cost=Decimal("2.00"),
        marketplace=marketplace,
    )


def _opportunity(identifier: str = ISBN, *, url: str = "https://example.test/1") -> Opportunity:
    return Opportunity(
        identifier=identifier,
        title="Libro",
        marketplace="eBay",
        url=url,
        buy_price=Decimal("5.00"),
        buyback_price=Decimal("20.00"),
        inbound_shipping=Decimal("2.00"),
        outbound_shipping=Decimal("2.50"),
        platform_fee=Decimal("0.00"),
        packaging=Decimal("0.20"),
    )


def test_cents_round_trip():
    assert to_cents(Decimal("12.34")) == 1234
    assert to_cents(None) is None
    assert from_cents(1234) == Decimal("12.34")
    assert from_cents(None) is None


def test_initialize_creates_empty_schema(tmp_path):
    database = _database(tmp_path)
    summary = database.summary()
    assert summary["valuations"] == 0
    assert summary["listings"] == 0
    assert summary["opportunities"] == 0
    assert summary["searched_identifiers"] == 0


def test_upsert_valuation_keeps_history_and_current_state(tmp_path):
    database = _database(tmp_path)
    database.upsert_valuation(_quote())
    database.upsert_valuation(_quote(price="15.00"))

    current = database.get_valuation(ISBN)
    assert current is not None
    assert current.status == "offer"
    assert current.price == Decimal("15.00")
    assert database.summary()["valuations"] == 1
    assert database.summary()["valuation_history"] == 2
    assert database.summary()["offers_total"] == "15.00"


def test_upsert_valuation_records_no_offer_and_error(tmp_path):
    database = _database(tmp_path)
    database.upsert_valuation(_quote(ISBN, None))
    database.upsert_valuation(_quote(ISBN2, None, error="network error"))

    no_offer = database.get_valuation(ISBN)
    error = database.get_valuation(ISBN2)
    assert no_offer is not None and no_offer.status == "no_offer"
    assert error is not None and error.status == "error"
    assert error.error == "network error"
    assert database.summary()["by_status"] == {"no_offer": 1, "error": 1}


def test_valuation_records_are_serializable(tmp_path):
    database = _database(tmp_path)
    database.upsert_valuation(_quote())
    records = database.valuation_records()
    assert records[0]["identifier"] == ISBN
    assert records[0]["price"] == "12.50"
    json.dumps(records)


def test_listings_are_upserted_and_sorted_by_price(tmp_path):
    database = _database(tmp_path)
    database.save_listing(ISBN, _listing(url="https://example.test/a", price="9.00"))
    database.save_listing(ISBN, _listing(url="https://example.test/b", price="5.00"))
    database.save_listing(ISBN, _listing(url="https://example.test/a", price="7.50"))

    listings = database.listings_for(ISBN)
    assert [str(item.price) for item in listings] == ["5.00", "7.50"]
    assert len(database.listing_records()) == 2


def test_save_listings_writes_in_one_batch(tmp_path):
    database = _database(tmp_path)
    count = database.save_listings(
        ISBN,
        [
            _listing(url="https://example.test/a"),
            _listing(url="https://example.test/b"),
        ],
    )
    assert count == 2
    assert len(database.listings_for(ISBN)) == 2


def test_replace_opportunities_discards_previous_rows(tmp_path):
    database = _database(tmp_path)
    database.replace_opportunities(
        ISBN,
        [
            _opportunity(url="https://example.test/a"),
            _opportunity(url="https://example.test/b"),
        ],
    )
    assert database.summary()["opportunities"] == 2

    database.replace_opportunities(
        ISBN, [_opportunity(url="https://example.test/c")]
    )
    records = database.opportunity_records()
    assert len(records) == 1
    assert records[0]["url"] == "https://example.test/c"
    assert records[0]["gross_margin"] == "15.00"
    assert records[0]["net_margin"] == "10.30"


def test_search_state_marks_and_clears(tmp_path):
    database = _database(tmp_path)
    assert database.searched_marketplaces(ISBN) == set()

    database.mark_searched(ISBN, "ebay")
    database.mark_searched(ISBN, "vinted")
    assert database.searched_marketplaces(ISBN) == {"ebay", "vinted"}
    assert database.summary()["searched_identifiers"] == 1

    database.clear_search_state(ISBN)
    assert database.searched_marketplaces(ISBN) == set()


def _legacy_payload() -> dict:
    return {
        "results": {
            ISBN: {
                "status": "offer",
                "price": "12.50",
                "title": "Libro A",
                "error": None,
                "scrapers_searched": ["eBay", "Vinted"],
                "listings": [
                    {
                        "title": "A1",
                        "url": "https://example.test/a1",
                        "price": "5.00",
                        "currency": "EUR",
                        "isbn": ISBN,
                        "shipping_cost": "2.00",
                        "marketplace": "eBay",
                    },
                    {
                        "title": "A1 duplicato",
                        "url": "https://example.test/a1",
                        "price": "5.00",
                        "marketplace": "eBay",
                    },
                ],
                "best_listings": {
                    "eBay": {
                        "title": "A2",
                        "url": "https://example.test/a2",
                        "price": "6.00",
                        "marketplace": "eBay",
                    }
                },
            },
            ISBN2: {
                "status": "no_offer",
                "price": None,
                "title": "Libro B",
                "error": None,
            },
            "non-un-isbn": {"status": "offer", "price": "1.00"},
        }
    }


def test_legacy_summary_detects_records_without_writing(tmp_path):
    source = tmp_path / "legacy.json"
    source.write_text(json.dumps(_legacy_payload()), encoding="utf-8")

    summary = legacy_result_summary(source)
    assert summary["records"] == 2
    assert summary["offers"] == 1
    assert summary["no_offers"] == 1
    assert summary["skipped"] == 1
    assert summary["searched_identifiers"] == 1
    assert summary["listings"] == 3


def test_import_legacy_is_atomic_and_deduplicates_listings(tmp_path):
    source = tmp_path / "legacy.json"
    original = json.dumps(_legacy_payload())
    source.write_text(original, encoding="utf-8")

    database = _database(tmp_path)
    counts = database.import_legacy_results(source)

    assert counts == {
        "records": 2,
        "offers": 1,
        "no_offers": 1,
        "errors": 0,
        "listings": 2,
        "skipped": 1,
    }
    assert source.read_text(encoding="utf-8") == original
    assert database.get_valuation(ISBN).price == Decimal("12.50")
    assert database.get_valuation(ISBN2).status == "no_offer"
    assert database.searched_marketplaces(ISBN) == {"eBay", "Vinted"}
    assert len(database.listings_for(ISBN)) == 2


def test_import_legacy_rejects_invalid_json_without_writing(tmp_path):
    source = tmp_path / "legacy.json"
    source.write_text("{not-json", encoding="utf-8")
    database = _database(tmp_path)

    with pytest.raises(ValueError, match="Impossibile leggere"):
        database.import_legacy_results(source)
    assert database.summary()["valuations"] == 0


def test_import_legacy_rejects_wrong_shape(tmp_path):
    source = tmp_path / "legacy.json"
    source.write_text(json.dumps({"records": []}), encoding="utf-8")
    database = _database(tmp_path)

    with pytest.raises(ValueError, match="Formato legacy non valido"):
        database.import_legacy_results(source)


def test_activity_reports_freshness_distribution_and_top_opportunity(tmp_path):
    database = _database(tmp_path)
    database.upsert_valuation(_quote())
    database.save_listing(ISBN, _listing(url="https://example.test/a", marketplace="eBay"))
    database.save_listing(ISBN, _listing(url="https://example.test/b", marketplace="Vinted"))
    database.replace_opportunities(ISBN, [_opportunity()])
    database.replace_opportunities(
        ISBN2,
        [
            Opportunity(
                identifier=ISBN2,
                title="Libro",
                marketplace="Vinted",
                url="https://example.test/v",
                buy_price=Decimal("4.00"),
                buyback_price=Decimal("20.00"),
                inbound_shipping=Decimal("2.00"),
                outbound_shipping=Decimal("2.50"),
                platform_fee=Decimal("0.00"),
                packaging=Decimal("0.20"),
            )
        ],
    )

    activity = database.activity()

    assert activity["last_valuation_at"] is not None
    assert activity["last_listing_at"] is not None
    assert activity["last_opportunity_at"] is not None
    assert activity["listings_by_marketplace"] == {"eBay": 1, "Vinted": 1}
    assert activity["opportunities_by_marketplace"] == {"eBay": 1, "Vinted": 1}
    top = activity["top_opportunity"]
    assert top is not None
    assert top["identifier"] == ISBN2
    assert top["net_margin"] == "11.30"
