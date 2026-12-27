from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.core.config import ConfigError, load_config
from arbitrage.core.models import Expense, Purchase, Sale
from arbitrage.integrations.buyback.momox import MomoxClient
from arbitrage.markets.media.scan_runner import build_provider
from arbitrage.storage.backup import backup_config, backup_paths
from arbitrage.storage.business import BusinessDatabase
from arbitrage.storage.business_registry import BusinessRegistry
from arbitrage.storage.market import MarketDatabase

ISOLATED = """
version = 1

[general]
currency = "EUR"
default_market = "books"

[paths]
data_dir = "{root}/data"
exports_dir = "{root}/data/exports"
legacy_results = "{root}/legacy.json"

[markets.books]
pipeline = "books"
label = "Libri"
database = "{root}/data/markets/books.db"
business_database = "{root}/data/business/books.db"
min_buyback_price = 6.50
min_gross_margin = 4.00

[markets.cd]
pipeline = "media"
label = "CD"
database = "{root}/data/markets/cd.db"
business_database = "{root}/data/business/cd.db"
min_buyback_price = 8.00
min_gross_margin = 4.00

[markets.cd.estimates]
inbound_shipping = 0.00
outbound_shipping = 2.50
marketplace_fee_percent = 0.00
packaging = 0.20

[markets.cd.media]
item_types = ["cd"]
scrapers = ["ebay", "vinted"]
ebay_category_ids = ""

[business]
database = "{root}/data/business/legacy.db"
"""


def _config(tmp_path: Path):
    path = tmp_path / "arbitrage.toml"
    path.write_text(ISOLATED.format(root=tmp_path.as_posix()), encoding="utf-8")
    return load_config(path)


def _seed_business(path: Path, market: str, title: str) -> None:
    database = BusinessDatabase(path).initialize()
    purchase_id = database.add_purchase(
        Purchase(
            market=market,
            purchased_on=date(2026, 4, 1),
            title=title,
            quantity=2,
            unit_cost=Decimal("5.00"),
            shipping_cost=Decimal("1.00"),
        )
    )
    database.add_sale(
        Sale(
            market=market,
            sold_on=date(2026, 4, 10),
            title=title,
            quantity=1,
            gross_amount=Decimal("20.00"),
            shipping_charged=Decimal("2.00"),
            marketplace_fees=Decimal("1.00"),
            shipping_cost=Decimal("2.00"),
            purchase_id=purchase_id,
            channel="eBay",
        )
    )
    database.add_expense(
        Expense(
            spent_on=date(2026, 4, 5),
            category="packaging",
            description=f"Imballo {market}",
            amount=Decimal("1.00"),
            market=market,
        )
    )


def test_isolated_config_resolves_business_database_per_market(tmp_path):
    config = _config(tmp_path)

    assert config.uses_isolated_business is True
    assert config.business_database("books") == (tmp_path / "data/business/books.db")
    assert config.business_database("cd") == (tmp_path / "data/business/cd.db")
    assert config.business.database == (tmp_path / "data/business/legacy.db")
    assert config.market("cd").media.item_types == ["cd"]


def test_isolated_config_requires_every_business_database(tmp_path):
    root = tmp_path.as_posix()
    body = ISOLATED.format(root=root)
    body = body.replace(
        f'business_database = "{root}/data/business/cd.db"\n', ""
    )
    path = tmp_path / "incomplete.toml"
    path.write_text(body, encoding="utf-8")

    with pytest.raises(ConfigError, match="Isolamento economico incompleto"):
        load_config(path)


def test_media_market_cannot_share_the_global_business_database(tmp_path):
    root = tmp_path.as_posix()
    body = ISOLATED.format(root=root)
    body = body.replace(
        f'business_database = "{root}/data/business/books.db"',
        f'business_database = "{root}/data/business/legacy.db"',
    )
    body = body.replace(
        f'business_database = "{root}/data/business/cd.db"',
        f'business_database = "{root}/data/business/legacy.db"',
    )
    path = tmp_path / "shared.toml"
    path.write_text(body, encoding="utf-8")

    with pytest.raises(ConfigError, match="condivisi"):
        load_config(path)


def test_media_market_requires_media_settings(tmp_path):
    body = ISOLATED.format(root=tmp_path.as_posix())
    body = body.replace('[markets.cd.media]\nitem_types = ["cd"]', "# media assente\n#")
    path = tmp_path / "no-media.toml"
    path.write_text(body, encoding="utf-8")

    with pytest.raises(ConfigError, match="media"):
        load_config(path)


def test_ensure_directories_creates_every_market_and_business_parent(tmp_path):
    config = _config(tmp_path)

    config.ensure_directories()

    for name in ("books", "cd"):
        assert config.market_database(name).parent.is_dir()
        assert config.business_database(name).parent.is_dir()


def test_registry_aggregates_isolated_databases_without_cross_market_ids(tmp_path):
    config = _config(tmp_path)
    _seed_business(config.business_database("books"), "books", "Libro")
    _seed_business(config.business_database("cd"), "cd", "CD")

    registry = BusinessRegistry(config, read_only=True)

    # Entrambi i file usano l'ID acquisto 1: non devono mai essere confusi.
    assert registry.report("books").sales_count == 1
    assert registry.report("cd").sales_count == 1
    assert registry.report("books").by_market.keys() == {"books"}
    assert registry.report("cd").by_market.keys() == {"cd"}
    assert registry.report("books").net_profit == Decimal("12.50")

    overall = registry.report()
    assert overall.sales_count == 2
    assert overall.cost_of_goods == Decimal("11.00")
    assert set(overall.by_market) == {"books", "cd"}
    assert registry.summary()["sales"] == 2
    assert registry.summary()["purchases"] == 2
    assert registry.summary()["expenses"] == 2

    series = registry.monthly_series()
    assert [item["month"] for item in series] == ["2026-04"]
    assert series[0]["sales_count"] == 2
    assert series[0]["net_profit"] == Decimal("25.00")


def test_registry_read_only_ignores_missing_files(tmp_path):
    config = _config(tmp_path)
    _seed_business(config.business_database("cd"), "cd", "CD")

    registry = BusinessRegistry(config, read_only=True)

    assert [name for name, _ in registry.entries()] == ["cd"]
    assert registry.database("books", required=False) is None
    with pytest.raises(FileNotFoundError):
        registry.database("books")
    assert not config.business_database("books").exists()


def test_media_provider_factory_rejects_unknown_provider(tmp_path):
    config = _config(tmp_path)
    assert isinstance(build_provider(config, "cd"), MomoxClient)

    assert config.markets["cd"].media is not None
    config.markets["cd"].media.valuation_provider = "medimops"
    with pytest.raises(ValueError, match="non implementato"):
        build_provider(config, "cd")


def test_backup_uses_unique_names_for_market_and_business_files(tmp_path):
    config = _config(tmp_path)
    for name in ("books", "cd"):
        MarketDatabase(config.market_database(name)).initialize()
        _seed_business(config.business_database(name), name, name)
    moment = datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc)

    result = backup_config(config, tmp_path / "backups", timestamp=moment)

    created = {
        Path(item["destination"]).name
        for item in result["items"]
        if item["status"] == "created"
    }
    assert created == {
        "books-market-20260401T090000Z.db",
        "books-business-20260401T090000Z.db",
        "cd-market-20260401T090000Z.db",
        "cd-business-20260401T090000Z.db",
    }
    assert result["created"] == 4
    assert len(backup_paths(config)) == 4
