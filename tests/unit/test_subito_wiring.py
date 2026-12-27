from __future__ import annotations

from pathlib import Path

from arbitrage.cli.__main__ import build_parser
from arbitrage.cli import books as books_cli
from arbitrage.core.config import load_config
from arbitrage.integrations.marketplaces.subito import SubitoBrowseScraper
from arbitrage.markets.books import scan_runner as books_runner
from arbitrage.markets.discovery import scan_runner as discovery_runner
from arbitrage.markets.media import scan_runner as media_runner

TOML = """
version = 1

[general]
default_market = "books"

[markets.books]
database = "{root}/data/books.db"
business_database = "{root}/data/business_books.db"

[markets.books.discovery]
item_types = ["book"]
scrapers = ["subito"]

[markets.games]
pipeline = "media"
database = "{root}/data/games.db"
business_database = "{root}/data/business_games.db"

[markets.games.media]
item_types = ["videogame"]
scrapers = ["subito"]

[markets.games.discovery]
item_types = ["videogame"]
scrapers = ["subito"]

[integrations.subito]
enabled = true
impersonate = "firefox"
timeout = 25.0
max_retries = 5
retry_backoff = 1.5
min_delay = 1.0
max_delay = 2.0
category = "37"
shippable_only = true
"""


def _config(tmp_path: Path):
    path = tmp_path / "arbitrage.toml"
    path.write_text(TOML.format(root=tmp_path.as_posix()), encoding="utf-8")
    return load_config(path)


def _assert_subito_adapter(adapter):
    assert isinstance(adapter, SubitoBrowseScraper)
    assert adapter.marketplace_name == "Subito"
    assert adapter.config.impersonate == "firefox"
    assert adapter.config.timeout == 25.0
    assert adapter.config.max_retries == 5
    assert adapter.config.retry_backoff == 1.5
    assert adapter.config.min_delay == 1.0
    assert adapter.config.max_delay == 2.0
    assert adapter.category == "37"
    assert adapter.shippable_only is True


def test_books_cli_and_runner_build_subito_when_explicitly_requested(tmp_path):
    config = _config(tmp_path)

    cli_scrapers = books_cli._scrapers(config, ["subito"])
    runner_scrapers = books_runner._scrapers(config, ["subito"])

    _assert_subito_adapter(cli_scrapers["subito"])
    _assert_subito_adapter(runner_scrapers["subito"])


def test_books_defaults_include_subito_when_enabled(tmp_path):
    config = _config(tmp_path)
    config.integrations.ebay.enabled = False
    config.integrations.vinted.enabled = False

    cli_scrapers = books_cli._scrapers(config, None)
    runner_scrapers = books_runner._scrapers(config, None)

    assert set(cli_scrapers) == {"subito"}
    assert set(runner_scrapers) == {"subito"}
    _assert_subito_adapter(cli_scrapers["subito"])
    _assert_subito_adapter(runner_scrapers["subito"])


def test_media_and_discovery_build_subito_from_market_scrapers(tmp_path):
    config = _config(tmp_path)
    config.integrations.subito.enabled = True

    media = media_runner.build_scrapers(config, "games")
    discovery_games = discovery_runner.build_scrapers(config, "games")
    discovery_books = discovery_runner.build_scrapers(config, "books", ["subito"])

    _assert_subito_adapter(media["subito"])
    _assert_subito_adapter(discovery_games["subito"])
    _assert_subito_adapter(discovery_books["subito"])


def test_cli_parsers_accept_subito_scraper():
    parser = build_parser()

    books = parser.parse_args(["scan", "ean.txt", "--scrapers", "subito"])
    media = parser.parse_args(
        ["media", "scan", "ean.txt", "--market", "games", "--scrapers", "subito"]
    )
    discovery = parser.parse_args(
        ["scan2", "ean.txt", "--market", "books", "--scrapers", "subito"]
    )

    assert books.scrapers == ["subito"]
    assert media.scrapers == ["subito"]
    assert discovery.scrapers == ["subito"]


def test_books_subito_is_isbn_only_38_while_games_media_discovery_unchanged(tmp_path):
    # Config senza category globale impostata: solo il mercato libri deve usare
    # isbn_only + categoria libri "38", mentre giochi/media/discovery restano larghi.
    clean_toml = TOML.replace('category = "37"\n', "")
    path = tmp_path / "arbitrage-clean.toml"
    path.write_text(clean_toml.format(root=tmp_path.as_posix()), encoding="utf-8")
    config = load_config(path)

    books_cli_scraper = books_cli._scrapers(config, ["subito"])["subito"]
    books_runner_scraper = books_runner._scrapers(config, ["subito"])["subito"]
    games_media_scraper = media_runner.build_scrapers(config, "games")["subito"]
    games_discovery_scraper = discovery_runner.build_scrapers(
        config, "games"
    )["subito"]

    for adapter in (books_cli_scraper, books_runner_scraper):
        assert adapter.isbn_only is True
        assert adapter.category == "38"

    for adapter in (games_media_scraper, games_discovery_scraper):
        assert adapter.isbn_only is False
        assert adapter.category is None
