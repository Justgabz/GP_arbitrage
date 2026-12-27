from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from arbitrage.cli.__main__ import build_parser, run
from arbitrage.integrations.catalogs.medimops import CatalogItem, CatalogPage

TOML = """
version = 1

[general]
default_market = "books"

[paths]
data_dir = "{root}/data"
exports_dir = "{root}/data/exports"

[markets.books]
pipeline = "books"
database = "{root}/data/markets/books.db"
business_database = "{root}/data/business/books.db"

[markets.cd]
pipeline = "media"
database = "{root}/data/markets/cd.db"
business_database = "{root}/data/business/cd.db"

[markets.cd.media]
item_types = ["cd"]

[markets.dvd]
pipeline = "media"
database = "{root}/data/markets/dvd.db"
business_database = "{root}/data/business/dvd.db"

[markets.dvd.media]
item_types = ["dvd"]

[markets.games]
pipeline = "media"
database = "{root}/data/markets/games.db"
business_database = "{root}/data/business/games.db"

[markets.games.media]
item_types = ["videogame"]

[business]
database = "{root}/data/business.db"
"""

GAME_URL = "https://example.test/gioco-M01ABC.html"


class FakeClient:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs

    def fetch_catalog_page(self, search_url: str, page: int) -> CatalogPage:
        if page > 1:
            return CatalogPage(urls=[], last_page=1)
        return CatalogPage(urls=[GAME_URL], last_page=1, result_count=1)

    def extract_item_from_product_page(
        self, product_url: str, category
    ) -> CatalogItem | None:
        return CatalogItem(
            code="9780306406157",
            asin_or_id="01ABC",
            title="Gioco Switch",
            brand="Nintendo",
            category=category,
            price=Decimal("19.99"),
            product_url=product_url,
        )


def test_parser_registers_medimops_harvest():
    parser = build_parser()

    args = parser.parse_args(
        ["harvest", "medimops", "games", "music", "--limit", "10", "--skip-books"]
    )
    assert args.command == "harvest"
    assert args.harvest_command == "medimops"
    assert args.catalogs == ["games", "music"]
    assert args.limit == 10
    assert args.batch_size == 100
    assert args.skip_books is True
    assert args.no_files is False


def test_medimops_list_catalogs_does_not_need_a_config(capsys):
    assert (
        run(
            [
                "--config",
                "/nonexistent/arbitrage.toml",
                "harvest",
                "medimops",
                "--list-catalogs",
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "games-switch" in output
    assert "books-italian" in output


def test_medimops_cli_saves_only_in_selected_market(tmp_path, monkeypatch, capsys):
    config = tmp_path / "arbitrage.toml"
    config.write_text(TOML.format(root=tmp_path.as_posix()), encoding="utf-8")
    monkeypatch.setattr("arbitrage.cli.harvest.MedimopsCatalogClient", FakeClient)

    assert (
        run(
            [
                "--config",
                str(config),
                "harvest",
                "medimops",
                "games",
                "--limit",
                "1",
                "--json",
            ]
        )
        == 0
    )

    payload = json.loads(capsys.readouterr().out)
    assert payload["catalogs"] == ["games-switch", "games-ps5", "games-xbox"]
    assert payload["stats"]["new_items"] == 1
    assert payload["markets"]["games"]["new_items"] == 1
    assert (tmp_path / "data/markets/games.db").is_file()
    assert not (tmp_path / "data/markets/books.db").exists()
    assert not (tmp_path / "data/markets/cd.db").exists()
    assert (
        tmp_path / "data/candidates/games/medimops.txt"
    ).read_text(encoding="utf-8").strip().endswith("Gioco Switch")
