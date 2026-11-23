from __future__ import annotations

from decimal import Decimal

from arbitrage.core.models import BuybackQuote, Listing, Opportunity
from arbitrage.markets.books.export import build_product_results, export_market
from arbitrage.storage.market import MarketDatabase

EAN = "4006381333931"
OTHER_EAN = "4006381333948"


def _database(tmp_path) -> MarketDatabase:
    database = MarketDatabase(tmp_path / "market.db").initialize()
    database.upsert_valuation(
        BuybackQuote(
            provider="Momox",
            identifier=EAN,
            price=Decimal("12.50"),
            title="Disco",
            item_type="CD",
        )
    )
    database.save_harvest_candidate(
        EAN,
        title="Disco Medimops",
        source="medimops",
        source_url="https://www.medimops.de/prodotto",
        list_price=Decimal("19.99"),
        notes="catalogo=music-cd-boxset",
    )
    database.save_harvest_candidate(
        OTHER_EAN,
        title="Altro disco",
        source="medimops",
        list_price=Decimal("15.00"),
    )
    database.save_listing(
        EAN,
        Listing(
            title="Disco usato",
            url="https://example.test/disco",
            price=Decimal("5.00"),
            identifier=EAN,
            marketplace="eBay",
        ),
    )
    database.add_opportunity(
        Opportunity(
            identifier=EAN,
            marketplace="eBay",
            url="https://example.test/disco",
            buy_price=Decimal("5.00"),
            buyback_price=Decimal("12.50"),
        )
    )
    return database


def test_build_product_results_unites_valuation_scraper_and_candidate(tmp_path):
    payload = build_product_results(_database(tmp_path))

    assert payload["count"] == 2
    row = payload["results"][EAN]
    assert row["status"] == "offer"
    assert row["price"] == "12.50"
    assert row["item_type"] == "CD"
    assert row["valutato"] is True
    assert row["esito"] == "Profitto"
    assert row["scrapers_searched"] == ["ebay"]
    assert row["best_listing"]["price"] == "5.00"
    assert len(row["listings"]) == 1
    assert row["candidato"]["source"] == "medimops"
    assert row["candidato"]["list_price"] == "19.99"
    assert row["opportunita"]["net_margin"] == "7.50"

    unvalued = payload["results"][OTHER_EAN]
    assert unvalued["valutato"] is False
    assert unvalued["status"] is None
    assert unvalued["candidato"]["title"] == "Altro disco"


def test_export_market_writes_momox_style_results(tmp_path):
    paths = export_market(_database(tmp_path), tmp_path / "exports")

    assert paths["momox_results_json"].name == "momox_results.json"
    assert paths["momox_results_json"].is_file()
    assert "EAN" not in paths["momox_results_json"].read_text(encoding="utf-8")
    assert EAN in paths["momox_results_json"].read_text(encoding="utf-8")
