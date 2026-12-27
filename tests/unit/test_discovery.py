from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from arbitrage.cli.__main__ import build_parser, run
from arbitrage.core.config import load_config
from arbitrage.core.models import BuybackQuote, Listing
from arbitrage.integrations.buyback.base import BuybackProvider
from arbitrage.markets.discovery import scan_runner as discovery
from arbitrage.markets.discovery.scan_runner import (
    DiscoveryScanOptions,
    DiscoveryScanResult,
    discovery_settings,
    run_discovery_scan,
)

TOML = """
version = 1

[general]
currency = "EUR"
default_market = "books"

[paths]
data_dir = "{root}/data"
exports_dir = "{root}/data/exports"

[markets.books]
enabled = true
pipeline = "books"
label = "Libri"
database = "{root}/data/markets/books.db"
business_database = "{root}/data/business/books.db"

[markets.books.discovery]
source = "medimops"
item_types = ["book"]
allow_unknown_item_type = true

[markets.games]
enabled = true
pipeline = "media"
database = "{root}/data/markets/games.db"
business_database = "{root}/data/business/games.db"

[markets.games.media]
item_types = ["videogame"]

[markets.games.discovery]
item_types = ["videogame"]
allow_unknown_item_type = false

[business]
database = "{root}/data/business.db"
"""

ISBN = "9780306406157"


class FakeProvider(BuybackProvider):
    provider_name = "Fake"

    def __init__(self, quotes: dict[str, BuybackQuote]) -> None:
        self.quotes = quotes

    def lookup(self, identifier: str) -> BuybackQuote:
        return self.quotes[identifier]


class FakeScraper:
    marketplace_name = "FakeMarket"

    def __init__(self, listings: list[Listing]) -> None:
        self.listings = listings
        self.calls: list[tuple[str, int]] = []

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        self.calls.append((identifier, limit))
        return list(self.listings)


def _config_path(tmp_path: Path) -> Path:
    path = tmp_path / "arbitrage.toml"
    path.write_text(TOML.format(root=tmp_path.as_posix()), encoding="utf-8")
    return path


def _config(tmp_path: Path):
    return load_config(_config_path(tmp_path))


def _quote(identifier: str, item_type: str | None) -> BuybackQuote:
    return BuybackQuote(
        provider="Fake",
        identifier=identifier,
        price=Decimal("20.00"),
        title="Titolo",
        item_type=item_type,
    )


def _listing(identifier: str) -> Listing:
    return Listing(
        title="Usato",
        url=f"https://example.test/{identifier}",
        price=Decimal("5.00"),
        identifier=identifier,
        shipping_cost=Decimal("0.00"),
        marketplace="FakeMarket",
    )


def _patch_runners(monkeypatch, *, item_type: str | None) -> FakeScraper:
    scraper = FakeScraper([_listing(ISBN)])
    monkeypatch.setattr(
        discovery,
        "build_provider",
        lambda config, market: FakeProvider({ISBN: _quote(ISBN, item_type)}),
    )
    monkeypatch.setattr(
        discovery,
        "build_scrapers",
        lambda config, market, requested=None: {"fake": scraper},
    )
    return scraper


def test_real_config_keeps_legacy_books_pipeline_untouched():
    config = load_config()
    books = config.market("books")

    assert books.pipeline == "books"
    assert books.media is None
    assert books.discovery is not None
    assert books.discovery.source == "medimops"
    assert books.discovery.allow_unknown_item_type is True
    assert books.database.parts[-2:] == ("markets", "books.db")


def test_discovery_settings_fall_back_to_media_for_other_markets():
    config = load_config()
    assert discovery_settings(config, "books").item_types == ["book"]
    assert discovery_settings(config, "games").source == "medimops"


def test_discovery_books_writes_to_the_shared_books_database(tmp_path, monkeypatch):
    config = _config(tmp_path)
    scraper = _patch_runners(monkeypatch, item_type=None)

    result = run_discovery_scan(
        config,
        DiscoveryScanOptions(market="books", no_export=True, limit=25),
        f"{ISBN} | Libro da Medimops\n",
    )

    assert result.pipeline == "discovery"
    assert result.source == "medimops"
    assert Path(result.database) == config.market_database("books")
    assert result.counts["unknown_item_type"] == 1
    assert result.counts["searched_items"] == 1
    assert len(result.opportunities) == 1
    assert scraper.calls == [(ISBN, 25)]
    assert not (tmp_path / "data/markets/books_discovery.db").exists()


def test_scan2_writes_exports_to_the_main_market_directory(tmp_path, monkeypatch):
    config = _config(tmp_path)
    _patch_runners(monkeypatch, item_type=None)

    result = run_discovery_scan(
        config,
        DiscoveryScanOptions(market="books", limit=25),
        ISBN,
    )

    expected = config.paths.exports_dir / "books" / "momox_results.json"
    assert result.exports["momox_results_json"] == str(expected)
    assert expected.is_file()
    assert not (config.paths.exports_dir / "discovery").exists()


def test_discovery_stays_fail_closed_for_unconfirmed_types(tmp_path, monkeypatch):
    config = _config(tmp_path)
    scraper = _patch_runners(monkeypatch, item_type=None)

    result = run_discovery_scan(
        config,
        DiscoveryScanOptions(market="games", no_export=True, limit=25),
        ISBN,
    )

    assert result.counts["unknown_item_type"] == 1
    assert result.counts["searched_items"] == 0
    assert result.opportunities == []
    assert scraper.calls == []


def test_parser_registers_scan2_and_legacy_alias():
    parser = build_parser()

    scan2 = parser.parse_args(["scan2", "ean.txt", "--market", "books"])
    alias = parser.parse_args(["discovery", "ean.txt", "--market", "games"])
    assert scan2.command == "scan2"
    assert alias.command == "discovery"
    assert scan2.market == "books"
    assert alias.market == "games"

    historical = parser.parse_args(["scan", "ean.txt"])
    legacy = parser.parse_args(["legacy", "scan", "ean.txt"])
    assert legacy.command == "legacy"
    assert legacy.legacy_command == "scan"
    # L'alias non introduce un nuovo handler: richiama esattamente quello vecchio.
    assert legacy.handler is historical.handler
    assert parser.parse_args(["legacy", "value", "ean.txt"]).handler is (
        parser.parse_args(["value", "ean.txt"]).handler
    )


def test_scan2_cli_passes_discovery_pipeline(tmp_path, monkeypatch, capsys):
    config_path = _config_path(tmp_path)
    config = load_config(config_path)
    input_path = tmp_path / "candidates.txt"
    input_path.write_text(f"{ISBN} | Libro\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_run(config_arg, options, text, *, progress=None, is_cancelled=None):
        captured["options"] = options
        captured["text"] = text
        return DiscoveryScanResult(
            market=options.market,
            pipeline="discovery",
            source="medimops",
            database=str(config_arg.market_database(options.market)),
            counts={"candidates": 1},
            opportunities=[],
            exports={},
            log=[],
        )

    monkeypatch.setattr("arbitrage.cli.discovery.run_discovery_scan", fake_run)

    assert (
        run(
            [
                "--config",
                str(config_path),
                "scan2",
                str(input_path),
                "--market",
                "books",
                "--json",
            ]
        )
        == 0
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload["pipeline"] == "discovery"
    assert captured["options"].market == "books"
    assert ISBN in captured["text"]
