from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.core.config import load_config
from arbitrage.core.models import Purchase, Sale
from arbitrage.dashboard.service import DashboardError, DashboardService
from arbitrage.markets.media.scan_runner import MediaScanOptions, MediaScanResult
from arbitrage.storage.business import BusinessDatabase
from arbitrage.storage.market import MarketDatabase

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


def _service(tmp_path: Path) -> DashboardService:
    path = tmp_path / "arbitrage.toml"
    path.write_text(TOML.format(root=tmp_path), encoding="utf-8")
    return DashboardService(load_config(path), config_source=path)


def _seed(path: Path, market: str, gross: str, channel: str) -> None:
    database = BusinessDatabase(path).initialize()
    purchase_id = database.add_purchase(
        Purchase(
            market=market,
            purchased_on=date(2026, 5, 1),
            title=market,
            quantity=1,
            unit_cost=Decimal("5.00"),
        )
    )
    database.add_sale(
        Sale(
            market=market,
            sold_on=date(2026, 5, 10),
            title=market,
            quantity=1,
            gross_amount=Decimal(gross),
            purchase_id=purchase_id,
            channel=channel,
        )
    )


def test_summary_reports_isolated_business_databases_per_market(tmp_path):
    service = _service(tmp_path)
    config = service.config
    for name, gross, channel in (("books", "10.00", "Vinted"), ("cd", "20.00", "eBay")):
        MarketDatabase(config.market_database(name)).initialize()
        _seed(config.business_database(name), name, gross, channel)

    summary = service.summary()

    assert summary["business"]["databases"]
    assert len(summary["business"]["databases"]) == 2
    assert summary["business"]["summary"]["sales"] == 2
    assert summary["business"]["activity"]["channels"] == ["Vinted", "eBay"]
    by_name = {entry["name"]: entry for entry in summary["markets"]}
    assert by_name["books"]["business"]["summary"]["sales"] == 1
    assert by_name["cd"]["business"]["summary"]["sales"] == 1
    assert by_name["cd"]["pipeline"] == "media"
    assert not [w for w in summary["warnings"] if "economico" in w]


def test_global_business_view_aggregates_without_shared_purchase_ids(tmp_path):
    service = _service(tmp_path)
    config = service.config
    for name, gross, channel in (("books", "10.00", "Vinted"), ("cd", "20.00", "eBay")):
        _seed(config.business_database(name), name, gross, channel)

    global_view = service.business()
    assert global_view["filter"] == {"market": "globale", "channel": None}
    assert global_view["report"]["sales_count"] == 2
    assert global_view["report"]["net_profit"] == "20.00"
    assert set(global_view["report"]["by_market"]) == {"books", "cd"}
    assert {item["name"] for item in global_view["by_market"]} == {"books", "cd"}
    assert len(global_view["sales"]) == 2
    assert len(global_view["purchases"]) == 2

    channel_view = service.business(channel="eBay")
    assert channel_view["report"]["sales_count"] == 1
    assert channel_view["sales"][0]["market"] == "cd"

    single = service.business("books")
    assert single["report"]["sales_count"] == 1
    assert single["report"]["by_market"].keys() == {"books"}
    assert single["report"]["net_profit"] == "5.00"


def test_start_scan_dispatches_media_options(tmp_path, monkeypatch):
    service = _service(tmp_path)
    calls: list[object] = []
    monkeypatch.setattr(service, "_run_scan_job", lambda options, text: calls.append(options))

    class ImmediateThread:
        def __init__(self, target=None, args=(), **kwargs):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr("arbitrage.dashboard.service.threading.Thread", ImmediateThread)

    payload = service.start_scan("cd", "4006381333931", {"limit": 10, "force": True})

    assert payload == {"started": True, "market": "cd", "pipeline": "media"}
    status = service.scan_status()
    assert status["pipeline"] == "media"
    assert status["options"]["limit"] == 10
    assert status["options"]["force"] is True
    assert isinstance(calls[0], MediaScanOptions)
    assert calls[0].market == "cd"


def test_run_scan_job_uses_the_media_runner(tmp_path, monkeypatch):
    service = _service(tmp_path)
    captured: list[MediaScanOptions] = []

    def fake_runner(config, options, text, *, progress, is_cancelled):
        captured.append(options)
        progress("[1/1] valutazione")
        return MediaScanResult(
            market=options.market,
            pipeline="media",
            database=str(config.market_database(options.market)),
            counts={"candidates": 1, "opportunities": 0},
            opportunities=[],
            exports={},
            log=[],
        )

    monkeypatch.setattr("arbitrage.dashboard.service.run_media_scan", fake_runner)

    service._run_scan_job(MediaScanOptions(market="cd"), "4006381333931")

    status = service.scan_status()
    assert captured[0].market == "cd"
    assert status["status"] == "completed"
    assert status["result"]["pipeline"] == "media"
    assert status["result"]["counts"]["candidates"] == 1
    assert status["progress"] == ["[1/1] valutazione"]


def test_candidate_files_are_scoped_by_market(tmp_path):
    service = _service(tmp_path)
    root = service.config.paths.data_dir
    (root / "candidates" / "cd").mkdir(parents=True)
    (root / "legacy" / "estrazione_libri").mkdir(parents=True)
    (root / "candidates" / "condivisi.txt").write_text("4006381333931\n", encoding="utf-8")
    (root / "candidates" / "cd" / "cd.txt").write_text("4006381333931\n", encoding="utf-8")
    (root / "legacy" / "estrazione_libri" / "libri.txt").write_text(
        "9788821457111\n", encoding="utf-8"
    )

    cd_files = {item["name"] for item in service.candidate_files("cd")["files"]}
    book_files = {item["name"] for item in service.candidate_files("books")["files"]}

    assert cd_files == {"condivisi.txt", "cd.txt"}
    assert book_files == {"condivisi.txt", "libri.txt"}
    assert service.read_candidate_file("cd.txt", "cd").strip() == "4006381333931"
    with pytest.raises(DashboardError, match="non trovato"):
        service.read_candidate_file("cd.txt", "books")
