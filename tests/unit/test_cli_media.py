from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbitrage.cli.__main__ import build_parser, run

TOML = """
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

[markets.cd]
pipeline = "media"
label = "CD"
database = "{root}/data/markets/cd.db"
business_database = "{root}/data/business/cd.db"

[markets.cd.media]
item_types = ["cd"]

[business]
database = "{root}/data/business/legacy.db"
"""


def _config(tmp_path: Path) -> Path:
    path = tmp_path / "arbitrage.toml"
    path.write_text(TOML.format(root=tmp_path.as_posix()), encoding="utf-8")
    return path


def test_parser_registers_media_commands():
    parser = build_parser()

    value = parser.parse_args(["media", "value", "ean.txt", "--market", "cd"])
    assert value.command == "media"
    assert value.media_command == "value"
    assert value.market == "cd"

    scan = parser.parse_args(["media", "scan", "ean.txt", "--market", "dvd"])
    assert scan.limit == 200
    assert scan.no_export is False

    init = parser.parse_args(["db", "init", "--all"])
    assert init.all is True


def test_db_init_all_creates_market_and_business_databases(tmp_path, capsys):
    config = _config(tmp_path)

    assert run(["--config", str(config), "db", "init", "--all"]) == 0

    assert (tmp_path / "data/markets/books.db").is_file()
    assert (tmp_path / "data/markets/cd.db").is_file()
    assert (tmp_path / "data/business/books.db").is_file()
    assert (tmp_path / "data/business/cd.db").is_file()
    assert not (tmp_path / "data/business/legacy.db").exists()
    output = capsys.readouterr().out
    payload = json.loads(output[output.index("{") :])
    assert {item["market"] for item in payload["databases"]} == {"books", "cd"}


def test_business_commands_write_only_to_the_selected_market(tmp_path, capsys):
    config = _config(tmp_path)
    assert run(["--config", str(config), "db", "init", "--all"]) == 0
    capsys.readouterr()

    for market, cost, gross in (("books", "6.00", "10.00"), ("cd", "5.00", "20.00")):
        assert (
            run(
                [
                    "--config",
                    str(config),
                    "business",
                    "purchase",
                    "--market",
                    market,
                    "--unit-cost",
                    cost,
                ]
            )
            == 0
        )
        capsys.readouterr()
        assert (
            run(
                [
                    "--config",
                    str(config),
                    "business",
                    "sale",
                    "--market",
                    market,
                    "--gross",
                    gross,
                    "--purchase-id",
                    "1",
                ]
            )
            == 0
        )
        capsys.readouterr()

    # Entrambi i registri usano l'ID acquisto 1: i report restano isolati.
    assert run(["--config", str(config), "business", "report", "--market", "cd", "--json"]) == 0
    cd = json.loads(capsys.readouterr().out)
    assert cd["sales_count"] == 1
    assert cd["net_profit"] == "15.00"

    assert run(["--config", str(config), "business", "report", "--market", "books", "--json"]) == 0
    books = json.loads(capsys.readouterr().out)
    assert books["net_profit"] == "4.00"

    assert run(["--config", str(config), "business", "report", "--json"]) == 0
    overall = json.loads(capsys.readouterr().out)
    assert overall["filter_market"] == "globale"
    assert overall["sales_count"] == 2
    assert overall["net_profit"] == "19.00"


def test_books_commands_refuse_media_markets(tmp_path, capsys):
    config = _config(tmp_path)

    with pytest.raises(SystemExit) as exc:
        run(
            [
                "--config",
                str(config),
                "value",
                str(tmp_path / "ean.txt"),
                "--market",
                "cd",
            ]
        )
    assert exc.value.code == 2
    assert "pipeline libri" in capsys.readouterr().err


def test_media_commands_refuse_books_market(tmp_path, capsys):
    config = _config(tmp_path)

    with pytest.raises(SystemExit) as exc:
        run(
            [
                "--config",
                str(config),
                "media",
                "value",
                str(tmp_path / "ean.txt"),
                "--market",
                "books",
            ]
        )
    assert exc.value.code == 2
    assert "pipeline media" in capsys.readouterr().err


def test_legacy_import_is_reserved_to_books(tmp_path):
    config = _config(tmp_path)
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"results": {}}), encoding="utf-8")

    with pytest.raises(SystemExit) as exc:
        run(
            [
                "--config",
                str(config),
                "db",
                "import-legacy",
                "--market",
                "cd",
                "--source",
                str(legacy),
                "--dry-run",
            ]
        )
    assert exc.value.code == 2
