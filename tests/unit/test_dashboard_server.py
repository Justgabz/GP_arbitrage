from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from arbitrage.core.config import load_config
from arbitrage.dashboard.server import create_server
from arbitrage.dashboard.service import DashboardService
from arbitrage.storage.business import BusinessDatabase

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
    return path, load_config(path)


@pytest.fixture()
def server(tmp_path):
    config_path, config = _config(tmp_path)
    service = DashboardService(config, config_source=config_path)
    instance = create_server(config, "127.0.0.1", 0, service=service)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance, config
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)


def _request(server, path, *, method="GET", body=None):
    base = f"http://127.0.0.1:{server.server_address[1]}"
    data = None
    headers = {}
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8")


def test_server_serves_index_static_and_health(server):
    instance, _ = server

    status, headers, body = _request(instance, "/")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    assert "GP Arbitrage" in body

    status, headers, body = _request(instance, "/static/app.js")
    assert status == 200
    assert "javascript" in headers["Content-Type"]
    assert "loadSummary" in body

    status, _, body = _request(instance, "/api/health")
    assert status == 200
    assert json.loads(body) == {"ok": True}


def test_api_summary_does_not_create_databases(server):
    instance, config = server

    status, _, body = _request(instance, "/api/summary")
    payload = json.loads(body)

    assert status == 200
    assert payload["markets"][0]["database"]["exists"] is False
    assert payload["business"]["database"]["exists"] is False
    assert not config.markets["books"].database.exists()
    assert not config.business.database.exists()


def test_api_business_and_unknown_endpoint(server):
    instance, _ = server

    status, _, body = _request(instance, "/api/business?market=books")
    payload = json.loads(body)
    assert status == 200
    assert payload["exists"] is False

    status, _, body = _request(instance, "/api/does-not-exist")
    assert status == 404
    assert "non trovato" in json.loads(body)["error"]


def test_post_backup_creates_files_and_invalid_json_is_rejected(server):
    instance, config = server
    BusinessDatabase(config.business.database).initialize()

    status, _, body = _request(instance, "/api/backup", method="POST", body={})
    payload = json.loads(body)

    assert status == 200
    assert payload["created"] == 1
    assert payload["missing"] == 2
    assert (config.paths.data_dir / "backups").is_dir()

    status, _, body = _request(instance, "/api/backup", method="POST", body=b"{non-json")
    assert status == 400
    assert "JSON" in json.loads(body)["error"]


def test_api_harvesters_and_harvest_status(server):
    instance, _ = server

    status, _, body = _request(instance, "/api/harvesters")
    payload = json.loads(body)

    assert status == 200
    assert payload["source"] == "medimops"
    keys = {item["key"] for item in payload["catalogs"]}
    assert {"games-ps5", "vinyl-schallplatte", "books-bestseller"} <= keys
    assert payload["status"]["status"] == "idle"

    status, _, body = _request(instance, "/api/harvest/status")
    assert status == 200
    assert json.loads(body)["status"] == "idle"

    status, _, body = _request(instance, "/api/harvest/sync-files", method="POST", body={})
    payload = json.loads(body)
    assert status == 200
    assert payload["count"] == 2
    assert set(payload["markets"]) == {"books", "games"}


def test_api_business_write_endpoints(server):
    instance, config = server

    status, _, body = _request(
        instance,
        "/api/business/purchase",
        method="POST",
        body={"market": "books", "unit_cost": "5.00", "quantity": 2},
    )
    purchase = json.loads(body)
    assert status == 200
    assert purchase["purchase_id"] == 1

    status, _, body = _request(
        instance,
        "/api/business/sale",
        method="POST",
        body={
            "market": "books",
            "gross": "20.00",
            "quantity": 1,
            "purchase_id": purchase["purchase_id"],
        },
    )
    sale = json.loads(body)
    assert status == 200
    assert sale["sale_id"] == 1

    status, _, body = _request(
        instance,
        "/api/business/expense",
        method="POST",
        body={"market": "books", "amount": "9.99", "category": "imballaggi"},
    )
    expense = json.loads(body)
    assert status == 200
    assert expense["expense_id"] == 1

    status, _, body = _request(instance, "/api/business?market=books")
    payload = json.loads(body)
    assert status == 200
    assert payload["report"]["sales_count"] == 1
    assert [row["amount"] for row in payload["expenses"]] == ["9.99"]

    status, _, body = _request(
        instance, "/api/business/purchase", method="POST", body={"market": "books"}
    )
    assert status == 400
    assert "obbligatorio" in json.loads(body)["error"]


def test_post_config_saves_configuration(server):
    instance, config = server

    status, _, body = _request(instance, "/api/config")
    payload = json.loads(body)
    assert status == 200
    payload["markets"]["books"]["min_buyback_price"] = 7.25
    payload["markets"]["books"]["min_gross_margin"] = 5.5
    payload.pop("config_path", None)
    payload.pop("credentials", None)

    status, _, body = _request(instance, "/api/config", method="POST", body=payload)
    result = json.loads(body)

    assert status == 200
    assert result["saved"] is True
    assert result["configuration"]["markets"]["books"]["min_buyback_price"] == 7.25

    status, _, body = _request(instance, "/api/config")
    reloaded = json.loads(body)
    assert status == 200
    assert reloaded["markets"]["books"]["min_gross_margin"] == 5.5
