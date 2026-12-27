from __future__ import annotations

import csv
from pathlib import Path

import pytest

from arbitrage.core.config import load_config
from arbitrage.dashboard.service import DashboardError, DashboardService
from arbitrage.markets.books import harvest_catalogs as catalogs


def test_export_non_destructive_e_legge_righe_isbn_pipe_titolo(monkeypatch, tmp_path):
    txt = tmp_path / "isbn_potenziali.txt"
    csv_path = tmp_path / "isbn_potenziali.csv"
    monkeypatch.setattr(catalogs, "TXT_OUTPUT", txt)
    monkeypatch.setattr(catalogs, "CSV_OUTPUT", csv_path)
    monkeypatch.setattr(catalogs, "register_codes", lambda *a, **k: None)

    # Righe come quelle di harvest vinted: anno 2026 nel titolo che prima corrompeva l'ISBN.
    txt.write_text(
        "9788833583280 | Libro Concorsi Istruttore 2026\n"
        "9788804668237\n",
        encoding="utf-8",
    )

    existing = catalogs._read_existing_books()
    assert set(existing.keys()) == {"9788833583280", "9788804668237"}
    assert existing["9788833583280"].title == "Libro Concorsi Istruttore 2026"

    # Export con UN SOLO libro nuovo non deve cancellare i due preesistenti!
    nuovo = catalogs.Book(
        isbn13="9788821457098",
        title="Nuovo libro",
        publisher="Ed",
        list_price=30.0,
        source_url="https://example.test/nuovo",
        page_count=250,
    )
    catalogs.export([nuovo], announce=False)

    text = txt.read_text(encoding="utf-8")
    codes = {
        line.split("|")[0].strip()
        for line in text.splitlines()
        if line.strip() and not line.startswith("#")
    }
    assert codes == {"9788833583280", "9788804668237", "9788821457098"}
    assert "Libro Concorsi Istruttore 2026" in text

    # CSV con campi non numerici non deve far crashare la lettura.
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert len(rows) == 3
    raw_csv = csv_path.read_text(encoding="utf-8").replace("250", "non_numerico", 1)
    csv_path.write_text(raw_csv, encoding="utf-8")
    assert len(catalogs._read_existing_books()) == 3


def test_dashboard_distingue_file_omonimi_e_blocca_traversal(tmp_path):
    toml = f"""
version = 1
[general]
currency = "EUR"
default_market = "books"
[paths]
data_dir = "{tmp_path.as_posix()}/data"
exports_dir = "{tmp_path.as_posix()}/data/exports"
[markets.books]
pipeline = "books"
database = "{tmp_path.as_posix()}/data/markets/books.db"
business_database = "{tmp_path.as_posix()}/data/business/books.db"
"""
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(toml, encoding="utf-8")
    service = DashboardService(load_config(cfg_file))

    active_dir = tmp_path / "data/estrazione_libri"
    legacy_dir = tmp_path / "data/legacy/estrazione_libri"
    active_dir.mkdir(parents=True)
    legacy_dir.mkdir(parents=True)
    (active_dir / "isbn_potenziali.txt").write_text("9780000000019\n9780000000026\n", encoding="utf-8")
    (legacy_dir / "isbn_potenziali.txt").write_text("9780000000033\n", encoding="utf-8")

    items = service.candidate_files("books")["files"]
    keys = {i["key"] for i in items}
    assert "estrazione_libri/isbn_potenziali.txt" in keys
    assert "legacy/estrazione_libri/isbn_potenziali.txt" in keys

    # Chiavi con percorso relativo leggono il file esatto senza confusione.
    content_active = service.read_candidate_file("estrazione_libri/isbn_potenziali.txt", "books")
    content_legacy = service.read_candidate_file("legacy/estrazione_libri/isbn_potenziali.txt", "books")
    assert content_active != content_legacy
    assert len([l for l in content_active.splitlines() if l.strip()]) == 2
    assert len([l for l in content_legacy.splitlines() if l.strip()]) == 1

    # Path traversal bloccato anche se passato nella forma key.
    with pytest.raises(DashboardError):
        service.read_candidate_file("../config.toml", "books")
    with pytest.raises(DashboardError):
        service.read_candidate_file("legacy/../../config.toml", "books")


def test_read_all_candidate_codes_e_endpoint_http_all(tmp_path):
    import json
    import threading
    import urllib.error
    import urllib.request

    from arbitrage.dashboard.server import create_server

    toml = f"""
version = 1
[general]
currency = "EUR"
default_market = "books"
[paths]
data_dir = "{tmp_path.as_posix()}/data"
exports_dir = "{tmp_path.as_posix()}/data/exports"
[markets.books]
pipeline = "books"
database = "{tmp_path.as_posix()}/data/markets/books.db"
business_database = "{tmp_path.as_posix()}/data/business/books.db"
"""
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(toml, encoding="utf-8")
    config = load_config(cfg_file)
    service = DashboardService(config)

    for sub in ("estrazione_libri", "candidates/books", "candidates/cd"):
        (tmp_path / "data" / sub).mkdir(parents=True)

    # ISBN validi reali
    c1 = "9788804668237"
    c2 = "9788821457098"
    c3 = "9788808182296"
    ean_cd = "4006381333931"

    (tmp_path / "data/estrazione_libri/isbn_potenziali.txt").write_text(
        f"{c1} | Manuale 2026\n{c2}\nriga-spazzatura-senza-codice\n", encoding="utf-8"
    )
    # CSV con virgola DENTRO il titolo fra virgolette: deve essere parsato come CSV vero.
    (tmp_path / "data/candidates/books/googlebooks.csv").write_text(
        f'isbn13,titolo\n{c2},"Titolo con, virgola"\n{c3},Altro\n', encoding="utf-8"
    )
    (tmp_path / "data/candidates/cd/musicbrainz.txt").write_text(
        f"{ean_cd} | Album CD\n", encoding="utf-8"
    )

    out = service.read_all_candidate_codes()
    lines = [l for l in out["content"].splitlines() if l.strip()]
    assert set(lines) == {c1, c2, c3, ean_cd}
    assert len(lines) == 4  # nessun duplicato nonostante c2 sia in due file
    assert out["files_read"] == 3
    assert out["invalid_skipped"] == 1

    instance = create_server(config, "127.0.0.1", 0, service=service)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()

    def call(path: str, payload: dict):
        req = urllib.request.Request(
            f"http://127.0.0.1:{instance.server_address[1]}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    try:
        status, body = call("/api/candidates/load", {"all": True})
        assert status == 200
        assert len([l for l in body["content"].splitlines() if l.strip()]) == 4

        # Singolo file con chiave percorso continua a funzionare.
        status2, body2 = call(
            "/api/candidates/load",
            {"name": "candidates/books/googlebooks.csv", "market": "books"},
        )
        assert status2 == 200
        assert c3 in body2["content"]

        # Body > 1 MB non deve piu' dare 413 (ora limite 20 MB).
        big_input = (c1 + "\n") * 100_000
        assert len(big_input) > 1_000_000
        status3, body3 = call(
            "/api/scan",
            {"market": "books", "input": big_input, "options": {"pipeline": "sconosciuta_xyz"}},
        )
        assert status3 == 400  # validazione pipeline, NON 413 corpo troppo grande
        assert "413" not in str(body3.get("error", ""))
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join(timeout=5)
