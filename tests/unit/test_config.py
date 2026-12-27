from __future__ import annotations

from pathlib import Path

import pytest

from arbitrage.core.config import (
    PROJECT_ROOT,
    ConfigError,
    MediaSettings,
    dump_config_toml,
    load_config,
    save_config,
)


def _write_config(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "arbitrage.toml"
    path.write_text(body, encoding="utf-8")
    return path


BASE = """
version = 1

[general]
currency = "EUR"
default_market = "books"

[markets.books]
database = "{books}"

[markets.games]
database = "{games}"

[business]
database = "{business}"
"""


def _config(tmp_path: Path) -> Path:
    return _write_config(
        tmp_path,
        BASE.format(
            books="data/books.db",
            games="data/games.db",
            business="data/business.db",
        ),
    )


def test_load_config_reads_markets_and_resolves_relative_paths(tmp_path):
    config = load_config(_config(tmp_path))
    assert config.general.default_market == "books"
    assert set(config.markets) == {"books", "games"}
    assert config.market_database() == (PROJECT_ROOT / "data/books.db").resolve()
    assert config.market_database("games") == (PROJECT_ROOT / "data/games.db").resolve()
    assert config.business.database == (PROJECT_ROOT / "data/business.db").resolve()


def test_load_config_keeps_absolute_paths(tmp_path):
    books = tmp_path / "custom" / "books.db"
    games = tmp_path / "custom" / "games.db"
    business = tmp_path / "custom" / "business.db"
    path = _write_config(
        tmp_path,
        BASE.format(
            books=books.as_posix(),
            games=games.as_posix(),
            business=business.as_posix(),
        ),
    )
    config = load_config(path)
    assert config.market_database("books") == books
    assert config.market_database("games") == games
    assert config.business.database == business


def test_load_config_rejects_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="non trovato"):
        load_config(tmp_path / "missing.toml")


def test_load_config_rejects_invalid_toml(tmp_path):
    path = _write_config(tmp_path, "[general\ndefault_market = 'books'")
    with pytest.raises(ConfigError, match="TOML non valido"):
        load_config(path)


def test_load_config_rejects_unknown_default_market(tmp_path):
    path = _write_config(
        tmp_path,
        """
[general]
default_market = "music"

[markets.books]
database = "data/books.db"
""",
    )
    with pytest.raises(ConfigError, match="default_market"):
        load_config(path)


def test_load_config_rejects_empty_markets(tmp_path):
    path = _write_config(
        tmp_path,
        """
[general]
default_market = "books"
""",
    )
    with pytest.raises(ConfigError, match="alcun mercato"):
        load_config(path)


def test_load_config_rejects_unknown_keys(tmp_path):
    path = _write_config(
        tmp_path,
        """
[general]
default_market = "books"
unknown = true

[markets.books]
database = "data/books.db"
""",
    )
    with pytest.raises(ConfigError, match="non valida"):
        load_config(path)


def test_market_lookup_is_case_insensitive_and_reports_available(tmp_path):
    config = load_config(_config(tmp_path))
    assert config.market("BOOKS").database == config.market("books").database
    with pytest.raises(ConfigError, match="Disponibili: books, games"):
        config.market("music")


def test_currency_is_normalized_to_upper_case(tmp_path):
    path = _write_config(
        tmp_path,
        """
[general]
currency = "eur"
default_market = "books"

[markets.books]
database = "data/books.db"
""",
    )
    config = load_config(path)
    assert config.general.currency == "EUR"


def test_load_config_reads_subito_settings(tmp_path):
    path = _write_config(
        tmp_path,
        BASE.format(
            books="data/books.db",
            games="data/games.db",
            business="data/business.db",
        )
        + """
[integrations.subito]
enabled = false
impersonate = "firefox"
timeout = 25.0
max_retries = 5
retry_backoff = 1.5
min_delay = 1.0
max_delay = 2.0
category = "37"
shippable_only = true
""",
    )

    config = load_config(path)

    assert config.integrations.subito.enabled is False
    assert config.integrations.subito.impersonate == "firefox"
    assert config.integrations.subito.timeout == 25.0
    assert config.integrations.subito.max_retries == 5
    assert config.integrations.subito.retry_backoff == 1.5
    assert config.integrations.subito.min_delay == 1.0
    assert config.integrations.subito.max_delay == 2.0
    assert config.integrations.subito.category == "37"
    assert config.integrations.subito.shippable_only is True
    assert MediaSettings(item_types=["book"], scrapers=["subito"]).scrapers == ["subito"]
    assert MediaSettings(item_types=["book"]).scrapers == ["ebay", "vinted", "subito"]


def test_dump_and_save_config_round_trip(tmp_path):
    path = _config(tmp_path)
    config = load_config(path)

    config.markets["books"].min_buyback_price = 7.25
    config.markets["books"].min_gross_margin = 5.0
    config.markets["books"].estimates.outbound_shipping = 3.1
    config.integrations.momox.retries = 5
    config.integrations.subito.max_retries = 6
    config.integrations.subito.category = "37"
    config.integrations.subito.shippable_only = True

    target = tmp_path / "saved.toml"
    saved = save_config(config, target)
    assert saved == target

    reloaded = load_config(target)
    assert reloaded.markets["books"].min_buyback_price == 7.25
    assert reloaded.markets["books"].min_gross_margin == 5.0
    assert reloaded.markets["books"].estimates.outbound_shipping == 3.1
    assert reloaded.integrations.momox.retries == 5
    assert reloaded.integrations.subito.max_retries == 6
    assert reloaded.integrations.subito.category == "37"
    assert reloaded.integrations.subito.shippable_only is True
    assert "min_buyback_price" in dump_config_toml(reloaded)
    assert "[integrations.subito]" in dump_config_toml(reloaded)


def test_save_config_rejects_invalid_cross_config(tmp_path):
    path = _config(tmp_path)
    config = load_config(path)
    config.general.default_market = "missing"
    with pytest.raises(ConfigError, match="default_market"):
        save_config(config, tmp_path / "bad.toml")
