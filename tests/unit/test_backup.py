from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from arbitrage.core.config import load_config
from arbitrage.core.models import Purchase
from arbitrage.storage.backup import (
    BackupError,
    backup_config,
    backup_database,
    backup_overview,
    backup_paths,
)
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

[markets.games]
enabled = false
database = "{root}/data/markets/games.db"

[business]
database = "{root}/data/business.db"
"""


def _config(tmp_path: Path):
    path = tmp_path / "arbitrage.toml"
    path.write_text(BASE.format(root=tmp_path.as_posix()), encoding="utf-8")
    return load_config(path)


def _seed(config) -> None:
    market = MarketDatabase(config.markets["books"].database).initialize()
    assert market.summary()["valuations"] == 0
    business = BusinessDatabase(config.business.database).initialize()
    business.add_purchase(
        Purchase(
            market="books",
            purchased_on=date(2026, 3, 1),
            title="Libro",
            quantity=1,
            unit_cost=Decimal("5.00"),
        )
    )


def test_backup_database_copies_a_consistent_snapshot(tmp_path):
    config = _config(tmp_path)
    _seed(config)
    source = config.business.database
    destination = tmp_path / "copies" / "business.db"

    result = backup_database(source, destination)

    assert result == destination
    assert destination.is_file()
    with sqlite3.connect(destination) as connection:
        assert connection.execute("SELECT COUNT(*) FROM purchases").fetchone()[0] == 1


def test_backup_database_rejects_missing_source_and_same_path(tmp_path):
    missing = tmp_path / "missing.db"
    try:
        backup_database(missing, tmp_path / "copy.db")
    except BackupError as exc:
        assert "non trovato" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("Atteso BackupError per origine assente")

    existing = tmp_path / "existing.db"
    existing.write_bytes(b"")
    try:
        backup_database(existing, existing)
    except BackupError as exc:
        assert "coincidono" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("Atteso BackupError per percorso coincidente")


def test_backup_config_creates_one_file_per_existing_database(tmp_path):
    config = _config(tmp_path)
    _seed(config)
    target = tmp_path / "backups"
    moment = datetime(2026, 3, 1, 12, 30, tzinfo=timezone.utc)

    result = backup_config(config, target, timestamp=moment)

    assert result["created"] == 2
    assert result["missing"] == 1
    names = {Path(item["destination"]).name for item in result["items"] if item["status"] == "created"}
    assert names == {"books-20260301T123000Z.db", "business-20260301T123000Z.db"}
    assert all(Path(item["destination"]).is_file() for item in result["items"] if item["status"] == "created")

    overview = backup_overview(config, target)
    assert overview["count"] == 2
    assert overview["latest"]["name"].endswith("Z.db")


def test_backup_paths_deduplicates_and_keeps_market_and_business(tmp_path):
    config = _config(tmp_path)
    paths = backup_paths(config)

    assert config.markets["books"].database.resolve() in paths
    assert config.business.database.resolve() in paths
    assert len(paths) == len(set(paths))
