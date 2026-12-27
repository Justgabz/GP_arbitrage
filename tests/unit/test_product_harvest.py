from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.core.config import load_config
from arbitrage.integrations.catalogs.googlebooks import (
    BookSearchQuery,
    parse_volume as parse_gb_volume,
)
from arbitrage.integrations.catalogs.musicbrainz import parse_release
from arbitrage.dashboard.service import DashboardError, DashboardService
from arbitrage.markets.product_harvest import (
    HarvestedCode,
    HarvestRunResult,
    HarvestSink,
    _NEW_SOURCE_RUNNERS,
    run_ebay_harvest,
    run_googlebooks_harvest,
    run_musicbrainz_harvest,
    run_new_sources_harvest,
)
from arbitrage.storage.market import MarketDatabase


ISBN_A = "9788804668237"
ISBN_B = "9788821457098"
ISBN_C = "9788808182296"


def _config(tmp_path: Path):
    toml = f"""
version = 1

[general]
currency = "EUR"
default_market = "books"

[paths]
data_dir = "{tmp_path.as_posix()}/data"
exports_dir = "{tmp_path.as_posix()}/data/exports"
legacy_results = "{tmp_path.as_posix()}/legacy.json"

[markets.books]
pipeline = "books"
label = "Libri"
database = "{tmp_path.as_posix()}/data/markets/books.db"
business_database = "{tmp_path.as_posix()}/data/business/books.db"
min_buyback_price = 6.50
min_gross_margin = 4.00

[markets.cd]
pipeline = "media"
label = "CD"
database = "{tmp_path.as_posix()}/data/markets/cd.db"
business_database = "{tmp_path.as_posix()}/data/business/cd.db"
min_buyback_price = 8.00
min_gross_margin = 4.00

[markets.cd.estimates]
inbound_shipping = 0.00
outbound_shipping = 2.50
marketplace_fee_percent = 0.00
packaging = 0.20

[markets.cd.media]
item_types = ["cd"]
scrapers = ["ebay"]
ebay_category_ids = ""

[markets.vinyl]
pipeline = "media"
label = "Vinili"
database = "{tmp_path.as_posix()}/data/markets/vinyl.db"
business_database = "{tmp_path.as_posix()}/data/business/vinyl.db"
min_buyback_price = 8.00
min_gross_margin = 4.00

[markets.vinyl.estimates]
inbound_shipping = 0.00
outbound_shipping = 2.50
marketplace_fee_percent = 0.00
packaging = 0.20

[markets.vinyl.media]
item_types = ["vinyl"]
scrapers = ["ebay"]
ebay_category_ids = ""
"""
    path = tmp_path / "arbitrage.toml"
    path.write_text(toml, encoding="utf-8")
    return load_config(path)


def _gb_volume(isbn13: str, *, lang: str = "it", pages: int = 300, year: str = "2022") -> dict:
    return {
        "volumeInfo": {
            "title": f"Manuale {isbn13}",
            "authors": ["Autore X"],
            "language": lang,
            "pageCount": pages,
            "publishedDate": year,
            "industryIdentifiers": [{"type": "ISBN_13", "identifier": isbn13}],
            "infoLink": f"https://books.google.com/{isbn13}",
        }
    }


def test_googlebooks_parse_and_strict_language_filtering(tmp_path):
    config = _config(tmp_path)
    codes, vol = parse_gb_volume(_gb_volume(ISBN_A))
    assert codes == [ISBN_A] and vol is not None and vol.language == "it"

    class FakeGB:
        def search_page(self, query, *, language="it", start_index=0, max_results=40, order_by="newest"):
            if start_index > 0:
                return []
            return [
                _gb_volume(ISBN_A, lang="it", pages=300, year="2022"),
                _gb_volume(ISBN_B, lang="es", pages=300, year="2022"),  # lingua sbagliata!
                _gb_volume(ISBN_C, lang="it", pages=30, year="2022"),  # pagine troppo poche
            ]

        def close(self):
            pass

    queries = [BookSearchQuery("q1", "medicina", "it", 120, 2020)]
    res = run_googlebooks_harvest(
        config, limit=50, queries=queries, max_pages_per_query=2, client=FakeGB()
    )
    assert res.new_items == 1
    assert [d["code"] for d in res.details] == [ISBN_A]

    # Rerun: stesso codice non duplicato nei file/DB.
    res2 = run_googlebooks_harvest(
        config, limit=50, queries=queries, max_pages_per_query=2, client=FakeGB()
    )
    assert res2.new_items == 0
    assert res2.duplicates >= 1
    text = (tmp_path / "data/candidates/books/googlebooks.txt").read_text(encoding="utf-8")
    lines_with_code = [ln for ln in text.splitlines() if ln.split("|")[0].strip() == ISBN_A]
    assert len(lines_with_code) == 1


def test_musicbrainz_upc_conversion_and_vinyl_cd_split(tmp_path):
    config = _config(tmp_path)
    # UPC-12 con prefisso 0 diventa EAN-13 a 13 cifre.
    rel_cd = parse_release(
        {
            "barcode": "036000291452",
            "title": "Album CD",
            "artist-credit": [{"artist": {"name": "Band"}}],
            "date": "2021-05-01",
            "media": [{"format": "CD"}],
        }
    )
    assert rel_cd is not None and rel_cd.barcode == "0036000291452" and rel_cd.market_hint == "cd"

    rel_lp = parse_release(
        {
            "barcode": "4988002437702",
            "title": "Album Vinile",
            "media": [{"format": '12" Vinyl'}],
        }
    )
    assert rel_lp is not None and rel_lp.market_hint == "vinyl"
    assert parse_release({"barcode": "0000000000000", "media": [{"format": "CD"}]}) is None
    assert parse_release({"barcode": "4988002437702", "media": [{"format": "Cassette"}]}) is None

    class FakeMB:
        def fetch_barcode_prefix(self, prefix, *, limit=100, offset=0):
            if offset > 0:
                return []
            return [
                {"barcode": "036000291452", "title": "CD One", "media": [{"format": "CD"}]},
                {"barcode": "4988002437702", "title": "LP One", "media": [{"format": '12" Vinyl'}]},
            ]

        def close(self):
            pass

    res = run_musicbrainz_harvest(
        config, limit=20, prefixes=["0", "4"], max_pages_per_prefix=2, client=FakeMB()
    )
    assert res.new_items == 2
    assert res.market_counts == {"cd": 1, "vinyl": 1}
    assert (tmp_path / "data/candidates/cd/musicbrainz.txt").is_file()
    assert (tmp_path / "data/candidates/vinyl/musicbrainz.txt").is_file()


def test_sink_never_overwrites_other_source_and_write_files_false(tmp_path):
    config = _config(tmp_path)
    db = MarketDatabase(config.market_database("books")).initialize()
    db.save_harvest_candidate(ISBN_A, title="Da Medimops", source="medimops", source_url="https://m/M01.html")

    sink = HarvestSink(config, "googlebooks", write_files=False)
    added = sink.add(HarvestedCode(code=ISBN_A, title="Da GB", market_hint="books", source="googlebooks"))
    assert added is False  # gia' presente -> duplicato, source originale intatta
    assert not (tmp_path / "data/candidates").exists()

    res = sink.close()
    assert res.new_items == 0
    rows = db.harvest_candidates()
    assert len(rows) == 1 and rows[0]["source"] == "medimops"


def test_ebay_harvest_epid_dedup_budget_and_persistent_cache(tmp_path):
    config = _config(tmp_path)

    class FakeEbay:
        def __init__(self):
            self.get_calls: list[str] = []
            self.search_calls = 0

        def search_raw_summaries(self, **kwargs):
            self.search_calls += 1
            if kwargs.get("offset", 0) >= 50:
                return []
            return [
                # Due annunci diversi dello stesso prodotto ePID -> 1 sola getItem!
                {"itemId": "v1|1|0", "epid": "EPID1", "title": "Manuale Economia Aziendale", "price": {"value": "8.00"}, "categories": [{"categoryId": "184644"}], "itemWebUrl": "https://ebay/1"},
                {"itemId": "v1|2|0", "epid": "EPID1", "title": "Manuale Economia Aziendale offerto", "price": {"value": "9.00"}, "categories": [{"categoryId": "184644"}], "itemWebUrl": "https://ebay/2"},
                # R4 flashcart deve essere filtrato via titolo.
                {"itemId": "v1|3|0", "epid": "EPID_R4", "title": "R4 flashcart 10000 giochi", "price": {"value": "6.00"}, "categories": [{"categoryId": "184644"}], "itemWebUrl": "https://ebay/3"},
            ]

        def get_item_gtins(self, item_id: str) -> list[str]:
            self.get_calls.append(item_id)
            return [ISBN_A] if item_id == "v1|1|0" else [ISBN_B]

    # Usa 2 target con lo stesso prodotto: dedup per epid deve valere tra i target della run.
    from arbitrage.markets.product_harvest import EbayHarvestTarget

    fake2 = FakeEbay()
    t = EbayHarvestTarget("t1", "books", "184644", "manuale", 3.0)
    res = run_ebay_harvest(
        config,
        limit=10,
        get_item_budget=10,
        max_pages_per_target=1,
        targets=[t, t],
        client=fake2,
    )
    assert fake2.get_calls.count("v1|1|0") == 1
    assert ISBN_A in [d["code"] for d in res.details]
    assert (tmp_path / "data/cache/ebay_harvest_seen.json").is_file()
    assert (tmp_path / "data/cache/ebay_harvest_budget.json").is_file()


def test_run_new_sources_harvest_continues_on_error_and_combines_file(tmp_path, monkeypatch):
    config = _config(tmp_path)
    calls = []

    def fake_ok(code: str, market: str):
        def _fn(config_arg, *, limit=200, progress=None, **kwargs):
            return HarvestRunResult(
                source="fake",
                new_items=1,
                details=[{"code": code, "title": f"T {code}", "market_hint": market}],
            )
        return _fn

    def fake_fail(config_arg, *, limit=200, progress=None, **kwargs):
        calls.append("fail")
        raise RuntimeError("quota esaurita")

    monkeypatch.setitem(_NEW_SOURCE_RUNNERS, "src_a", fake_ok(ISBN_A, "books"))
    monkeypatch.setitem(_NEW_SOURCE_RUNNERS, "src_fail", fake_fail)
    monkeypatch.setitem(_NEW_SOURCE_RUNNERS, "src_b", fake_ok("4006381333931", "cd"))

    out = run_new_sources_harvest(
        config, sources=["src_a", "src_fail", "src_b"], limit_per_source=5
    )

    assert out["new_items"] == 2
    assert out["unique_new_codes"] == 2
    assert "src_fail" in out["errors"]
    combined = Path(out["batch_codes_file"]).read_text(encoding="utf-8")
    assert ISBN_A in combined and "4006381333931" in combined


def test_dashboard_new_harvest_targets_dispatch_and_unknown_still_rejected(tmp_path, monkeypatch):
    _config(tmp_path)
    config = load_config(tmp_path / "arbitrage.toml")
    service = DashboardService(config)

    class ImmediateThread:
        def __init__(self, target=None, args=(), **kwargs):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr("arbitrage.dashboard.service.threading.Thread", ImmediateThread)
    called: list[tuple] = []

    def fake_new_sources(config_arg, *, limit_per_source=200, progress=None, **kwargs):
        called.append(("nuove_fonti", limit_per_source))
        return {"new_items": 7, "batch_codes_file": "/tmp/batch.txt", "per_source": {}}

    monkeypatch.setattr("arbitrage.dashboard.service.run_new_sources_harvest", fake_new_sources)

    out = service.start_harvest({"target": "nuove_fonti", "limit": 50})
    assert out["harvesters"] == ["nuove_fonti"]
    assert called == [("nuove_fonti", 50)]
    status = service.harvest_status()
    assert status["status"] == "completed"
    assert status["result"]["stats"]["new_items"] == 7
    assert status["result"]["new_codes_files"] == ["/tmp/batch.txt"]

    # Gli harvester storici mostrati dalla lista principale restano i 3 originali.
    assert [h["key"] for h in service.harvesters()["harvesters"]] == ["medimops", "vinted", "catalogs"]

    with pytest.raises(DashboardError, match="Harvester sconosciuto"):
        service.start_harvest({"target": "does-not-exist"})
