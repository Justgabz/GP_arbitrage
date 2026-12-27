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
    export_candidate_files,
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

[markets.vinyl]
enabled = true
pipeline = "media"
database = "{root}/data/markets/vinyl.db"
business_database = "{root}/data/business/vinyl.db"

[markets.vinyl.media]
item_types = ["vinyl"]

[business]
database = "{root}/data/business.db"
"""

CODES = {
    "books": "9788800000000",
    "cd": "4006381333931",
    "dvd": "5901234123457",
    "games": "9780306406157",
    "vinyl": "4006381333948",
}
CATEGORIES: dict[str, MediaCategory] = {
    "books": "books",
    "cd": "music",
    "dvd": "movies",
    "games": "games",
    "vinyl": "music",
}
# Un catalogo per mercato: mantiene i test stabili quando vengono aggiunti
# cataloghi alto-valore per gli stessi mercati.
CATALOG_KEYS = {
    "books": "books-italian",
    "cd": "music-iron-maiden",
    "dvd": "movies-dvd",
    "games": "games-switch",
    "vinyl": "vinyl-schallplatte",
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
            price=Decimal("99.99"),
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
    path.write_text(TOML.format(root=tmp_path.as_posix()), encoding="utf-8")
    return load_config(path)


def _targets():
    return [select_catalogs([key])[0] for key in CATALOG_KEYS.values()]


def _client(targets) -> FakeClient:
    client = FakeClient()
    for target in targets:
        client.add(target)
    return client


def test_medimops_routes_each_category_to_its_own_database(tmp_path):
    config = _config(tmp_path)
    targets = _targets()
    result = run_medimops_harvest(
        config,
        targets,
        client=_client(targets),
        options=MedimopsHarvestOptions(limit=10),
    )

    assert result.stats.new_items == 5
    for market, code in CODES.items():
        database = MarketDatabase(tmp_path / "data" / "markets" / f"{market}.db")
        rows = database.harvest_candidates()
        assert [row["identifier"] for row in rows] == [code]
        row = rows[0]
        assert row["source"] == "medimops"
        assert row["list_price_cents"] == 9999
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
    targets = _targets()
    client = _client(targets)
    first = run_medimops_harvest(
        config, targets, client=client, options=MedimopsHarvestOptions(limit=10)
    )
    assert first.stats.new_items == 5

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
    assert second.stats.duplicates == 5
    for market in CODES:
        path = tmp_path / "data" / "candidates" / market / "medimops.txt"
        assert path.read_text(encoding="utf-8") == before[market]


def test_medimops_can_skip_candidate_files(tmp_path):
    config = _config(tmp_path)
    targets = select_catalogs(["games"])
    result = run_medimops_harvest(
        config,
        targets,
        client=_client(targets),
        options=MedimopsHarvestOptions(limit=10, write_files=False),
    )

    assert result.stats.new_items == 1
    assert result.markets["games"].candidate_file is None
    assert not (tmp_path / "data" / "candidates" / "games").exists()


def test_export_candidate_files_recreates_all_markets_from_database(tmp_path):
    config = _config(tmp_path)
    targets = _targets()
    run_medimops_harvest(
        config,
        targets,
        client=_client(targets),
        options=MedimopsHarvestOptions(limit=10, write_files=False),
    )
    assert not (tmp_path / "data" / "candidates").exists()

    paths = export_candidate_files(config)

    assert set(paths) == set(config.markets)
    for market, code in CODES.items():
        path = Path(paths[market])
        assert path.is_file()
        assert code in path.read_text(encoding="utf-8")
