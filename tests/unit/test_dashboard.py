from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.core.config import load_config
from arbitrage.core.models import (
    BuybackQuote,
    Expense,
    Listing,
    Opportunity,
    Purchase,
    Sale,
)
from arbitrage.dashboard.service import DashboardError, DashboardService
from arbitrage.storage.business import BusinessDatabase
from arbitrage.storage.market import MarketDatabase

BASE = """
version = 1

[general]
currency = "EUR"
default_market = "books"

[paths]
data_dir = "{root}/data"
books_db = "{root}/data/markets/books.db"
games_db = "{root}/data/markets/games.db"
business_db = "{root}/data/business.db"
exports_dir = "{root}/data/exports"
legacy_results = "{root}/legacy.json"

[markets.books]
enabled = true
label = "Libri"
database = "{root}/data/markets/books.db"
min_buyback_price = 6.50
min_gross_margin = 4.00

[markets.books.estimates]
inbound_shipping = 0.00
outbound_shipping = 2.50
marketplace_fee_percent = 0.00
packaging = 0.20

[markets.games]
enabled = false
label = "Videogiochi"
database = "{root}/data/markets/games.db"

[business]
database = "{root}/data/business.db"
"""


def _config(tmp_path: Path):
    path = tmp_path / "arbitrage.toml"
    path.write_text(BASE.format(root=tmp_path.as_posix()), encoding="utf-8")
    return path, load_config(path)


def _seed(config, config_path: Path) -> DashboardService:
    market = MarketDatabase(config.markets["books"].database).initialize()
    market.upsert_valuation(
        BuybackQuote(
            provider="Momox",
            identifier="9788821457111",
            price=Decimal("20.00"),
            title="Libro A",
        )
    )
    market.upsert_valuation(
        BuybackQuote(
            provider="Momox",
            identifier="9788821457098",
            price=Decimal("15.00"),
            title="Libro B",
        )
    )
    market.save_listings(
        "9788821457111",
        [
            Listing(
                identifier="9788821457111",
                title="Libro A",
                url="https://example.com/a-vinted",
                price=Decimal("8.00"),
                marketplace="Vinted",
            ),
            Listing(
                identifier="9788821457111",
                title="Libro A",
                url="https://example.com/a-ebay",
                price=Decimal("9.00"),
                marketplace="eBay",
            ),
        ],
    )
    market.save_listing(
        "9788821457098",
        Listing(
            identifier="9788821457098",
            title="Libro B",
            url="https://example.com/b-vinted",
            price=Decimal("5.00"),
            marketplace="Vinted",
        ),
    )
    for identifier, marketplace, url, buy, buyback in (
        ("9788821457111", "Vinted", "https://example.com/a-vinted", "8.00", "20.00"),
        ("9788821457111", "eBay", "https://example.com/a-ebay", "9.00", "20.00"),
        ("9788821457098", "Vinted", "https://example.com/b-vinted", "5.00", "15.00"),
    ):
        market.add_opportunity(
            Opportunity(
                identifier=identifier,
                title="Libro",
                marketplace=marketplace,
                url=url,
                buy_price=Decimal(buy),
                buyback_price=Decimal(buyback),
                outbound_shipping=Decimal("2.50"),
                packaging=Decimal("0.20"),
            )
        )

    business = BusinessDatabase(config.business.database).initialize()
    purchase_id = business.add_purchase(
        Purchase(
            market="books",
            purchased_on=date(2026, 3, 1),
            title="Libro A",
            quantity=2,
            unit_cost=Decimal("5.00"),
            shipping_cost=Decimal("2.00"),
            marketplace="Vinted",
        )
    )
    business.add_sale(
        Sale(
            market="books",
            sold_on=date(2026, 3, 10),
            title="Libro A",
            quantity=1,
            gross_amount=Decimal("20.00"),
            shipping_charged=Decimal("3.00"),
            marketplace_fees=Decimal("2.00"),
            shipping_cost=Decimal("2.00"),
            purchase_id=purchase_id,
            channel="Vinted",
        )
    )
    business.add_sale(
        Sale(
            market="books",
            sold_on=date(2026, 3, 20),
            title="Libro A",
            quantity=1,
            gross_amount=Decimal("10.00"),
            marketplace_fees=Decimal("1.00"),
            shipping_cost=Decimal("1.00"),
            purchase_id=purchase_id,
            channel="eBay",
        )
    )
    business.add_expense(
        Expense(
            spent_on=date(2026, 3, 15),
            category="packaging",
            description="Buste",
            amount=Decimal("1.50"),
        )
    )
    return DashboardService(config, config_source=config_path)


def test_summary_does_not_create_missing_databases_or_directories(tmp_path):
    config_path, config = _config(tmp_path)
    service = DashboardService(config, config_source=config_path)

    summary = service.summary()

    assert summary["markets"][0]["database"]["exists"] is False
    assert summary["business"]["database"]["exists"] is False
    assert summary["exports"]["exists"] is False
    assert summary["backups"]["exists"] is False
    assert not config.markets["books"].database.exists()
    assert not config.markets["games"].database.exists()
    assert not config.business.database.exists()
    assert not config.paths.exports_dir.exists()
    assert not (config.paths.data_dir / "backups").exists()
    assert summary["warnings"]


def test_summary_reports_existing_data_and_top_opportunity(tmp_path):
    config_path, config = _config(tmp_path)
    service = _seed(config, config_path)

    summary = service.summary()

    market = summary["markets"][0]
    assert market["database"]["exists"] is True
    assert market["summary"]["valuations"] == 2
    assert market["summary"]["by_status"] == {"offer": 2}
    assert market["summary"]["listings"] == 3
    assert market["summary"]["opportunities"] == 3
    assert market["activity"]["listings_by_marketplace"] == {"Vinted": 2, "eBay": 1}
    assert market["activity"]["top_opportunity"]["net_margin"] == "9.30"

    business = summary["business"]
    assert business["summary"]["sales"] == 2
    assert business["summary"]["net_profit"] == "13.50"
    assert business["activity"]["channels"] == ["eBay", "Vinted"]
    assert summary["exports"]["exists"] is False
    assert any("export" in warning for warning in summary["warnings"])
    assert not config.paths.exports_dir.exists()


def test_opportunities_filter_by_marketplace_margin_and_limit(tmp_path):
    config_path, config = _config(tmp_path)
    service = _seed(config, config_path)

    every = service.opportunities("books")
    assert every["exists"] is True
    assert every["total"] == 3
    assert every["marketplaces"] == ["eBay", "Vinted"]

    vinted = service.opportunities("books", marketplace="vinted", min_margin="8")
    assert vinted["total"] == 1
    assert vinted["records"][0]["net_margin"] == "9.30"
    assert vinted["records"][0]["marketplace"] == "Vinted"

    limited = service.opportunities("books", limit=1)
    assert limited["total"] == 3
    assert limited["offset"] == 0
    assert len(limited["records"]) == 1

    paged = [
        service.opportunities("books", limit=1, offset=start)["records"][0]["url"]
        for start in range(every["total"])
    ]
    assert len(set(paged)) == every["total"]

    with pytest.raises(DashboardError, match="margine"):
        service.opportunities("books", min_margin="non-un-numero")
    with pytest.raises(DashboardError, match="limite"):
        service.opportunities("books", limit="0")
    with pytest.raises(DashboardError, match="offset"):
        service.opportunities("books", offset="-1")


def test_valuations_list_all_statuses_and_filters(tmp_path):
    config_path, config = _config(tmp_path)
    service = _seed(config, config_path)
    market = MarketDatabase(config.markets["books"].database)
    market.upsert_valuation(
        BuybackQuote(provider="Momox", identifier="9788821457081", title="Libro C")
    )
    market.upsert_valuation(
        BuybackQuote(provider="Momox", identifier="9788821457074", error="timeout")
    )

    every = service.valuations("books")
    assert every["exists"] is True
    assert every["total"] == 4
    assert every["statuses"] == {"offer": 2, "no_offer": 1, "error": 1}
    assert every["records"][0]["identifier"] == "9788821457111"
    assert every["records"][0]["price"] == "20.00"
    assert any(record["error"] == "timeout" for record in every["records"])

    offers = service.valuations("books", status="OFFER", limit=1)
    assert offers["total"] == 2
    assert offers["offset"] == 0
    assert len(offers["records"]) == 1
    assert offers["records"][0]["identifier"] == "9788821457111"

    paged = [
        service.valuations("books", limit=1, offset=start)["records"][0]["identifier"]
        for start in range(every["total"])
    ]
    assert len(set(paged)) == every["total"]

    missing = service.valuations("games")
    assert missing["exists"] is False
    assert missing["warning"]

    with pytest.raises(DashboardError, match="Stato"):
        service.valuations("books", status="sconosciuto")
    with pytest.raises(DashboardError, match="limite"):
        service.valuations("books", limit="0")
    with pytest.raises(DashboardError, match="offset"):
        service.valuations("books", offset="-1")


def test_business_register_filters_by_market_and_channel(tmp_path):
    config_path, config = _config(tmp_path)
    service = _seed(config, config_path)

    everything = service.business("books")
    assert everything["exists"] is True
    assert everything["report"]["sales_count"] == 2
    assert everything["report"]["net_profit"] == "13.50"
    assert everything["report"]["roi"] == "1.0000"
    assert everything["channels"] == ["eBay", "Vinted"]
    assert everything["purchases"][0]["sold_quantity"] == 2
    assert everything["series"][0]["month"] == "2026-03"
    assert everything["series"][0]["net_profit"] == "13.50"
    assert everything["series"][0]["purchase_cost"] == "12.00"

    vinted = service.business("books", channel="Vinted")
    assert vinted["report"]["sales_count"] == 1
    assert vinted["report"]["net_receipts"] == "19.00"
    assert vinted["report"]["net_profit"] == "11.50"
    assert len(vinted["sales"]) == 1
    assert vinted["sales"][0]["economics"]["cost_known"] is True
    assert vinted["sales"][0]["economics"]["profit"] == "13.00"

    global_view = service.business()
    assert global_view["filter"] == {"market": "globale", "channel": None}
    assert global_view["report"]["sales_count"] == 2


def test_configuration_is_read_only_and_hides_secret_values(tmp_path, monkeypatch):
    config_path, config = _config(tmp_path)
    service = DashboardService(config, config_source=config_path)
    monkeypatch.setenv("MOMOX_API_TOKEN", "valore-segreto-che-non-deve-comparire")

    payload = service.configuration()
    serialized = json.dumps(payload)

    assert payload["credentials"]["MOMOX_API_TOKEN"] is True
    assert payload["credentials"]["EBAY_CLIENT_ID"] is False
    assert "valore-segreto-che-non-deve-comparire" not in serialized
    assert payload["config_path"] == str(config_path)
    assert payload["paths"]["exports_dir"] == str(config.paths.exports_dir)


def test_export_requires_an_existing_database_and_writes_files(tmp_path):
    config_path, config = _config(tmp_path)
    service = DashboardService(config, config_source=config_path)

    with pytest.raises(DashboardError, match="non esiste"):
        service.create_export("books")

    service = _seed(config, config_path)
    result = service.create_export("books")

    assert result["count"] == 7
    directory = Path(result["directory"])
    assert directory.is_dir()
    assert (directory / "opportunities.json").is_file()
    assert (directory / "valuations.csv").is_file()
    assert (directory / "momox_results.json").is_file()
    assert result["market"] == "books"


def test_exports_ignores_empty_directories(tmp_path):
    config_path, config = _config(tmp_path)
    service = _seed(config, config_path)
    service.create_export("books")
    stale = config.paths.exports_dir / "discovery"
    stale.mkdir(parents=True, exist_ok=True)

    payload = service.exports()

    assert [market["market"] for market in payload["markets"]] == ["books"]


def test_dashboard_backup_lists_created_files(tmp_path):
    config_path, config = _config(tmp_path)
    service = _seed(config, config_path)

    result = service.create_backup()

    assert result["created"] == 2
    assert result["missing"] == 1
    overview = service.backups()
    assert overview["count"] == 2
    assert overview["latest"]["name"].endswith(".db")


def test_save_configuration_updates_file_and_service(tmp_path):
    config_path, config = _config(tmp_path)
    service = DashboardService(config, config_source=config_path)

    payload = service.configuration()
    payload["markets"]["books"]["min_buyback_price"] = 7.25
    payload["markets"]["books"]["min_gross_margin"] = 5.5
    payload["markets"]["books"]["estimates"]["outbound_shipping"] = 3.0
    payload["integrations"]["momox"]["retries"] = 4
    payload["integrations"]["subito"]["timeout"] = 22.5
    payload["integrations"]["subito"]["category"] = "37"
    payload["integrations"]["subito"]["shippable_only"] = True
    payload.pop("config_path", None)
    payload.pop("credentials", None)

    result = service.save_configuration(payload)

    assert result["saved"] is True
    assert service.config.markets["books"].min_buyback_price == 7.25
    assert service.config.markets["books"].min_gross_margin == 5.5
    assert service.config.integrations.momox.retries == 4
    assert service.config.integrations.subito.timeout == 22.5
    assert service.config.integrations.subito.category == "37"
    assert service.config.integrations.subito.shippable_only is True

    reloaded = load_config(config_path)
    assert reloaded.markets["books"].min_buyback_price == 7.25
    assert reloaded.markets["books"].estimates.outbound_shipping == 3.0
    assert reloaded.integrations.subito.timeout == 22.5
    assert reloaded.integrations.subito.category == "37"
    assert reloaded.integrations.subito.shippable_only is True


def test_save_configuration_rejects_invalid_payload(tmp_path):
    config_path, config = _config(tmp_path)
    service = DashboardService(config, config_source=config_path)

    payload = service.configuration()
    payload["general"]["default_market"] = "missing"
    payload.pop("config_path", None)
    payload.pop("credentials", None)

    with pytest.raises(DashboardError, match="Configurazione non valida|default_market"):
        service.save_configuration(payload)
