from __future__ import annotations

import json
from pathlib import Path

from arbitrage.cli.__main__ import build_parser, run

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
database = "{root}/data/markets/books.db"
min_buyback_price = 6.50
min_gross_margin = 4.00

[markets.games]
database = "{root}/data/markets/games.db"

[business]
database = "{root}/data/business.db"
"""


def _config(tmp_path: Path) -> Path:
    path = tmp_path / "arbitrage.toml"
    path.write_text(BASE.format(root=tmp_path.as_posix()), encoding="utf-8")
    return path


def test_parser_registers_new_commands():
    parser = build_parser()

    scan = parser.parse_args(["scan", "candidates.txt"])
    assert scan.command == "scan"
    assert scan.limit == 200
    assert scan.no_export is False

    value = parser.parse_args(["value", "candidates.txt", "--min-price", "7.50"])
    assert value.command == "value"

    business = parser.parse_args(["--config", "custom.toml", "business", "report"])
    assert business.config == "custom.toml"
    assert business.market is None

    status = parser.parse_args(["db", "status", "--json"])
    assert status.db_command == "status"
    assert status.json is True


def test_db_init_creates_both_databases(tmp_path, capsys):
    config = _config(tmp_path)

    assert run(["--config", str(config), "db", "init"]) == 0
    output = capsys.readouterr().out
    assert "Mercato:" in output
    assert (tmp_path / "data" / "markets" / "books.db").is_file()
    assert (tmp_path / "data" / "business.db").is_file()


def test_business_purchase_sale_and_report(tmp_path, capsys):
    config = _config(tmp_path)
    assert run(["--config", str(config), "db", "init"]) == 0
    capsys.readouterr()

    assert (
        run(
            [
                "--config",
                str(config),
                "business",
                "purchase",
                "--unit-cost",
                "5.00",
                "--quantity",
                "2",
                "--shipping",
                "2.00",
            ]
        )
        == 0
    )
    purchase = json.loads(capsys.readouterr().out)
    assert purchase["total_cost"] == "12.00"
    assert purchase["unit_landed_cost"] == "6.00"
    purchase_id = purchase["purchase_id"]

    assert (
        run(
            [
                "--config",
                str(config),
                "business",
                "sale",
                "--gross",
                "20.00",
                "--shipping-charged",
                "3.00",
                "--fees",
                "2.00",
                "--shipping",
                "2.00",
                "--purchase-id",
                str(purchase_id),
            ]
        )
        == 0
    )
    sale = json.loads(capsys.readouterr().out)
    assert sale["gross_receipts"] == "23.00"
    assert sale["net_receipts"] == "19.00"

    assert run(["--config", str(config), "business", "report", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["sales_count"] == 1
    assert report["net_profit"] == "13.00"
    assert report["roi"] == "2.1667"
    assert report["filter_market"] == "globale"


def test_db_import_legacy_dry_run_does_not_require_database(tmp_path, capsys):
    config = _config(tmp_path)
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"results": {}}), encoding="utf-8")

    assert (
        run(
            [
                "--config",
                str(config),
                "db",
                "import-legacy",
                "--source",
                str(legacy),
                "--dry-run",
            ]
        )
        == 0
    )
    output = json.loads(capsys.readouterr().out)
    assert output["dry_run"] is True
    assert output["detected"]["records"] == 0
    assert not (tmp_path / "data").exists()
