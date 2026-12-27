from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.core.config import load_config
from arbitrage.core.models import Purchase, Sale
from arbitrage.dashboard.service import DashboardError, DashboardService
from arbitrage.integrations.catalogs.medimops import HarvestStats
from arbitrage.markets.catalog_harvest import MedimopsHarvestResult
from arbitrage.markets.discovery.scan_runner import (
    DiscoveryScanOptions,
    DiscoveryScanResult,
)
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

[markets.books.discovery]
source = "medimops"
item_types = ["book"]
allow_unknown_item_type = true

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
    path.write_text(TOML.format(root=tmp_path.as_posix()), encoding="utf-8")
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


def _immediate_thread(monkeypatch) -> None:
    class ImmediateThread:
        def __init__(self, target=None, args=(), **kwargs):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr("arbitrage.dashboard.service.threading.Thread", ImmediateThread)


def test_start_scan_dispatches_discovery_pipeline(tmp_path, monkeypatch):
    service = _service(tmp_path)
    calls: list[object] = []
    monkeypatch.setattr(service, "_run_scan_job", lambda options, text: calls.append(options))
    _immediate_thread(monkeypatch)

    payload = service.start_scan(
        "books", "9780306406157", {"pipeline": "discovery", "limit": 10}
    )

    assert payload == {"started": True, "market": "books", "pipeline": "discovery"}
    assert service.scan_status()["pipeline"] == "discovery"
    assert isinstance(calls[0], DiscoveryScanOptions)
    assert calls[0].market == "books"


def test_default_scan_pipeline_remains_the_historical_one(tmp_path, monkeypatch):
    service = _service(tmp_path)
    calls: list[object] = []
    monkeypatch.setattr(service, "_run_scan_job", lambda options, text: calls.append(options))
    _immediate_thread(monkeypatch)

    payload = service.start_scan("books", "9780306406157", {})

    assert payload["pipeline"] == "books"
    assert not isinstance(calls[0], DiscoveryScanOptions)


def test_start_scan_rejects_unknown_pipeline(tmp_path):
    service = _service(tmp_path)
    with pytest.raises(DashboardError, match="Pipeline non valida"):
        service.start_scan("books", "9780306406157", {"pipeline": "sconosciuta"})


def test_run_scan_job_uses_the_discovery_runner(tmp_path, monkeypatch):
    service = _service(tmp_path)
    captured: list[DiscoveryScanOptions] = []

    def fake_runner(config, options, text, *, progress, is_cancelled):
        captured.append(options)
        progress("[1/1] discovery")
        return DiscoveryScanResult(
            market=options.market,
            pipeline="discovery",
            source="medimops",
            database=str(config.market_database(options.market)),
            counts={"candidates": 1},
            opportunities=[],
            exports={},
            log=[],
        )

    monkeypatch.setattr("arbitrage.dashboard.service.run_discovery_scan", fake_runner)

    service._run_scan_job(DiscoveryScanOptions(market="books"), "9780306406157")

    status = service.scan_status()
    assert captured[0].market == "books"
    assert status["status"] == "completed"
    assert status["result"]["pipeline"] == "discovery"
    assert status["result"]["source"] == "medimops"


def test_harvesters_lists_catalogs_and_candidate_counts(tmp_path):
    service = _service(tmp_path)
    database = MarketDatabase(service.config.market_database("cd")).initialize()
    database.save_harvest_candidate(
        "4006381333931",
        title="Album",
        source="medimops",
        source_url="https://example.test/M01.html",
    )

    data = service.harvesters()

    assert data["source"] == "medimops"
    keys = {item["key"] for item in data["catalogs"]}
    assert {"games-ps5", "vinyl-schallplatte", "books-bestseller"} <= keys
    assert {item["market"] for item in data["markets"]} == {"books", "cd"}
    cd = next(item for item in data["markets"] if item["market"] == "cd")
    assert cd["harvest_candidates"] == 1


def test_start_harvest_dispatches_selected_catalogs(tmp_path, monkeypatch):
    service = _service(tmp_path)
    captured: dict[str, object] = {}

    def fake_run(config, targets, *, client=None, options=None, progress=None):
        captured["targets"] = targets
        captured["options"] = options
        return MedimopsHarvestResult(
            stats=HarvestStats(new_items=3),
            catalogs=[],
            markets={},
        )

    monkeypatch.setattr("arbitrage.dashboard.service.run_medimops_harvest", fake_run)
    _immediate_thread(monkeypatch)

    payload = service.start_harvest(
        {"catalogs": ["games"], "limit": 5, "write_files": False}
    )

    assert payload["catalogs"] == ["games-switch", "games-ps5", "games-xbox"]
    assert payload["limit"] == 5
    assert captured["options"].limit == 5
    assert captured["options"].write_files is False
    status = service.harvest_status()
    assert status["status"] == "completed"
    assert status["result"]["stats"]["new_items"] == 3


def test_start_harvest_rejects_unknown_catalog(tmp_path):
    service = _service(tmp_path)
    with pytest.raises(ValueError, match="catalogo sconosciuto"):
        service.start_harvest({"catalogs": ["does-not-exist"]})


def test_harvesters_lists_the_three_sources(tmp_path):
    service = _service(tmp_path)
    data = service.harvesters()
    assert [item["key"] for item in data["harvesters"]] == [
        "medimops",
        "vinted",
        "catalogs",
    ]


def test_start_harvest_all_runs_three_harvesters_in_order(tmp_path, monkeypatch):
    service = _service(tmp_path)
    calls: list[str] = []

    def fake_run(config, targets, *, client=None, options=None, progress=None):
        calls.append("medimops")
        return MedimopsHarvestResult(
            stats=HarvestStats(new_items=2),
            catalogs=[],
            markets={},
        )

    def fake_vinted(self, options, progress):
        calls.append("vinted")
        return 4

    def fake_catalogs(self, options, progress):
        calls.append("catalogs")
        return 6

    monkeypatch.setattr("arbitrage.dashboard.service.run_medimops_harvest", fake_run)
    monkeypatch.setattr(DashboardService, "_run_vinted_job", fake_vinted)
    monkeypatch.setattr(DashboardService, "_run_catalogs_job", fake_catalogs)
    _immediate_thread(monkeypatch)

    payload = service.start_harvest(
        {"target": "all", "catalogs": ["games"], "limit": 10}
    )

    assert payload["harvesters"] == ["medimops", "vinted", "catalogs"]
    assert calls == ["medimops", "vinted", "catalogs"]
    status = service.harvest_status()
    assert status["status"] == "completed"
    assert [run["harvester"] for run in status["runs"]] == calls
    assert status["result"]["stats"]["new_items"] == 12


def test_start_harvest_single_harvester_skips_the_others(tmp_path, monkeypatch):
    service = _service(tmp_path)
    calls: list[str] = []

    def fake_vinted(self, options, progress):
        calls.append("vinted")
        return 3

    def unexpected(*args, **kwargs):
        pytest.fail("Harvester non richiesto")

    monkeypatch.setattr(DashboardService, "_run_vinted_job", fake_vinted)
    monkeypatch.setattr(DashboardService, "_run_medimops_job", unexpected)
    monkeypatch.setattr(DashboardService, "_run_catalogs_job", unexpected)
    _immediate_thread(monkeypatch)

    payload = service.start_harvest({"target": "vinted"})

    assert payload["harvesters"] == ["vinted"]
    assert calls == ["vinted"]
    status = service.harvest_status()
    assert status["status"] == "completed"
    assert status["result"]["stats"]["new_items"] == 3


def test_start_harvest_rejects_unknown_target(tmp_path):
    service = _service(tmp_path)
    with pytest.raises(DashboardError, match="Harvester sconosciuto"):
        service.start_harvest({"target": "does-not-exist"})


def test_medimops_interrupt_marks_harvest_as_cancelled(tmp_path, monkeypatch):
    service = _service(tmp_path)

    def fake_run(config, targets, *, client=None, options=None, progress=None):
        return MedimopsHarvestResult(
            stats=HarvestStats(new_items=1, interrupted=True),
            catalogs=[],
            markets={},
        )

    monkeypatch.setattr("arbitrage.dashboard.service.run_medimops_harvest", fake_run)
    _immediate_thread(monkeypatch)

    service.start_harvest({"catalogs": ["games"]})

    status = service.harvest_status()
    assert status["status"] == "cancelled"
    assert status["runs"][0]["status"] == "cancelled"


def test_sync_candidate_files_regenerates_files_from_market_databases(tmp_path):
    service = _service(tmp_path)
    codes = {"books": "9780306406157", "cd": "4006381333931"}
    for market, code in codes.items():
        database = MarketDatabase(service.config.market_database(market)).initialize()
        database.save_harvest_candidate(code, title=market, source="medimops")

    result = service.sync_candidate_files({})

    assert result["count"] == 2
    for market, code in codes.items():
        path = Path(result["markets"][market])
        assert path.is_file()
        assert code in path.read_text(encoding="utf-8")


def test_dashboard_records_purchase_sale_and_expense_in_their_registers(tmp_path):
    service = _service(tmp_path)

    purchase = service.record_purchase(
        {
            "market": "books",
            "date": "2026-11-19",
            "title": "Libro",
            "identifier": "9780306406157",
            "marketplace": "Vinted",
            "quantity": "2",
            "unit_cost": "5,00",
            "shipping": "2.00",
        }
    )
    sale = service.record_sale(
        {
            "market": "books",
            "date": "2026-11-20",
            "title": "Libro",
            "channel": "Momox",
            "quantity": "1",
            "gross": "20.00",
            "fees": "2.00",
            "purchase_id": str(purchase["purchase_id"]),
            "status": "paid",
        }
    )
    expense = service.record_expense(
        {
            "market": "cd",
            "date": "2026-11-19",
            "category": "imballaggi",
            "description": "Buste",
            "amount": "9,99",
        }
    )

    assert purchase["total_cost"] == "12.00"
    assert purchase["unit_landed_cost"] == "6.00"
    assert sale["net_receipts"] == "18.00"
    assert expense["market"] == "cd"
    assert expense["amount"] == "9.99"

    books = BusinessDatabase(service.config.business_database("books"), read_only=True)
    cd = BusinessDatabase(service.config.business_database("cd"), read_only=True)
    assert [row[1].identifier for row in books.purchases()] == ["9780306406157"]
    assert [row[1].purchase_id for row in books.sales()] == [purchase["purchase_id"]]
    assert books.expenses() == []
    assert [row[1].amount for row in cd.expenses()] == [Decimal("9.99")]
    assert service.business("books")["report"]["sales_count"] == 1


def test_dashboard_sale_cannot_link_a_purchase_from_another_market(tmp_path):
    service = _service(tmp_path)
    purchase = service.record_purchase({"market": "books", "unit_cost": "5.00"})

    with pytest.raises(ValueError, match="non trovato"):
        service.record_sale(
            {
                "market": "cd",
                "gross": "20.00",
                "purchase_id": purchase["purchase_id"],
            }
        )


def test_dashboard_rejects_conflicting_sale_costs_and_invalid_fields(tmp_path):
    service = _service(tmp_path)
    purchase = service.record_purchase({"market": "books", "unit_cost": "5.00"})

    with pytest.raises(DashboardError, match="non entrambi"):
        service.record_sale(
            {
                "market": "books",
                "gross": "20.00",
                "purchase_id": purchase["purchase_id"],
                "cost_basis": "4.00",
            }
        )
    with pytest.raises(DashboardError, match="obbligatorio"):
        service.record_purchase({"market": "books"})
    with pytest.raises(DashboardError, match="Data non valida"):
        service.record_expense({"market": "books", "date": "19-11-2026", "amount": "1"})
    with pytest.raises(DashboardError, match="non negativo"):
        service.record_expense({"market": "books", "amount": "-1"})
    with pytest.raises(DashboardError, match="Identificatore"):
        service.record_purchase({"market": "books", "unit_cost": "5", "identifier": "abc"})


def test_dashboard_expense_defaults_to_default_market_when_isolated(tmp_path):
    service = _service(tmp_path)

    expense = service.record_expense({"amount": "3.50"})

    assert expense["market"] == "books"
