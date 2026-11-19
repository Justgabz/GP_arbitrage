from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from arbitrage.core.config import load_config
from arbitrage.integrations.catalogs.medimops import (
    CatalogItem,
    CatalogPage,
    MediaCategory,
    select_catalogs,
)
from arbitrage.markets.catalog_harvest import (
    MedimopsHarvestOptions,
    run_medimops_harvest,
)
from arbitrage.storage.market import MarketDatabase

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
database = "{root}/data/markets/books.db"
business_database = "{root}/data/business/books.db"

[markets.cd]
enabled = true
pipeline = "media"
database = "{root}/data/markets/cd.db"
business_database = "{root}/data/business/cd.db"

[markets.cd.media]
item_types = ["cd"]

[markets.dvd]
enabled = true
pipeline = "media"
database = "{root}/data/markets/dvd.db"
business_database = "{root}/data/business/dvd.db"

[markets.dvd.media]
item_types = ["dvd"]

[markets.games]
enabled = true
pipeline = "media"
database = "{root}/data/markets/games.db"
business_database = "{root}/data/business/games.db"

[markets.games.media]
item_types = ["videogame"]

[business]
database = "{root}/data/business.db"
"""

CODES = {
    "books": "9788800000000",
    "cd": "4006381333931",
    "dvd": "5901234123457",
    "games": "9780306406157",
}
CATEGORIES: dict[str, MediaCategory] = {
    "books": "books",
    "cd": "music",
    "dvd": "movies",
    "games": "games",
}
CATALOG_KEYS = {
    "books": "books-italian",
    "cd": "music-iron-maiden",
    "dvd": "movies-dvd",
    "games": "games-switch",
}


class FakeClient:
    def __init__(self) -> None:
        self.urls: dict[str, list[str]] = {}
        self.items: dict[str, CatalogItem] = {}

    def add(self, target) -> None:
        url = f"https://example.test/{target.key}-M01.html"
        self.urls[target.search_url] = [url]
        self.items[url] = CatalogItem(
            code=CODES[target.market],
            asin_or_id="0123ABC",
            title=f"Titolo {target.key}",
            brand="Marca",
            category=target.category,
            price=Decimal("9.99"),
            product_url=url,
        )

    def fetch_catalog_page(self, search_url: str, page: int) -> CatalogPage:
        urls = self.urls.get(search_url, [])
        if page > 1:
            return CatalogPage(urls=[], last_page=1)
        return CatalogPage(urls=urls, last_page=1, result_count=len(urls))

    def extract_item_from_product_page(
        self, product_url: str, category: MediaCategory
    ) -> CatalogItem | None:
        return self.items.get(product_url)


def _config(tmp_path: Path):
    path = tmp_path / "arbitrage.toml"
    path.write_text(TOML.format(root=tmp_path), encoding="utf-8")
    return load_config(path)


def _client() -> FakeClient:
    client = FakeClient()
    for target in select_catalogs(None):
        client.add(target)
    return client


def test_medimops_routes_each_category_to_its_own_database(tmp_path):
    config = _config(tmp_path)
    result = run_medimops_harvest(
        config,
        select_catalogs(None),
        client=_client(),
        options=MedimopsHarvestOptions(limit=10),
    )

    assert result.stats.new_items == 4
    for market, code in CODES.items():
        database = MarketDatabase(tmp_path / "data" / "markets" / f"{market}.db")
        rows = database.harvest_candidates()
        assert [row["identifier"] for row in rows] == [code]
        row = rows[0]
        assert row["source"] == "medimops"
        assert row["list_price_cents"] == 999
        assert row["source_url"].startswith("https://example.test/")
        assert f"categoria={CATEGORIES[market]}" in row["notes"]

        candidate_file = (
            tmp_path / "data" / "candidates" / market / "medimops.txt"
        )
        lines = [
            line
            for line in candidate_file.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")
        ]
        assert lines == [f"{code} | Titolo {CATALOG_KEYS[market]}"]


def test_medimops_rerun_skips_duplicates_and_keeps_files_stable(tmp_path):
    config = _config(tmp_path)
    targets = select_catalogs(None)
    client = _client()
    first = run_medimops_harvest(
        config, targets, client=client, options=MedimopsHarvestOptions(limit=10)
    )
    assert first.stats.new_items == 4

    before = {
        market: (
            tmp_path / "data" / "candidates" / market / "medimops.txt"
        ).read_text(encoding="utf-8")
        for market in CODES
    }
    second = run_medimops_harvest(
        config, targets, client=client, options=MedimopsHarvestOptions(limit=10)
    )

    assert second.stats.new_items == 0
    assert second.stats.duplicates == 4
    for market in CODES:
        path = tmp_path / "data" / "candidates" / market / "medimops.txt"
        assert path.read_text(encoding="utf-8") == before[market]


def test_medimops_can_skip_candidate_files(tmp_path):
    config = _config(tmp_path)
    result = run_medimops_harvest(
        config,
        select_catalogs(["games"]),
        client=_client(),
        options=MedimopsHarvestOptions(limit=10, write_files=False),
    )

    assert result.stats.new_items == 1
    assert result.markets["games"].candidate_file is None
    assert not (tmp_path / "data" / "candidates" / "games").exists()
