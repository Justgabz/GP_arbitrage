from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

FILTER_PATH = (
    Path(__file__).resolve().parents[2] / "temp" / "filtro_annunci" / "filter.py"
)


def _load_filter():
    spec = importlib.util.spec_from_file_location("gp_filtro_annunci_filter", FILTER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


filt = _load_filter()


@pytest.fixture(autouse=True)
def _reset_metrics():
    filt.reset_fetch_metrics()
    yield
    filt.reset_fetch_metrics()


def _controller(marketplace="Subito", *, threshold=10, cooldown=60.0):
    return filt.HostController(
        marketplace,
        min_delay=0.0,
        max_delay=0.0,
        threshold=threshold,
        cooldown=cooldown,
        sleep=lambda _: None,
    )


class FakeResponse:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(url)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeHades:
    def __init__(self, results_by_query=None):
        self.results_by_query = results_by_query or {}
        self.calls = []

    def search_by_query(self, query, limit=50, use_fallback=True):
        self.calls.append((query, limit, use_fallback))
        return list(self.results_by_query.get(query, []))


VINTED_HTML = """
<html><head>
<meta property="og:title" content="Libro Vinted">
<meta property="og:description" content="Descrizione vinted">
<meta property="product:price:amount" content="9.50">
</head></html>
"""

SUBITO_URL = "https://www.subito.it/libri/libro-target-1234567.htm"
VINTED_URL = "https://www.vinted.it/items/123-libro-vinted"


def _no_sleep(monkeypatch):
    monkeypatch.setattr(filt, "_retry_sleep", lambda _tentativo: None)


def test_fetch_listing_ok_vinted(monkeypatch):
    _no_sleep(monkeypatch)
    session = FakeSession([FakeResponse(200, VINTED_HTML)])

    result = filt.fetch_listing(
        VINTED_URL, session=session, controller=_controller("Vinted")
    )

    assert result["fetch_status"] == filt.FETCH_OK
    assert result["titolo_annuncio"] == "Libro Vinted"
    assert result["prezzo"] == 9.5
    assert result["errore_scraping"] is False
    assert len(session.calls) == 1
    assert filt.fetch_metrics_snapshot()["fetch.Vinted.OK"] == 1


def test_fetch_listing_404_is_definitive_and_skips_hades(monkeypatch):
    _no_sleep(monkeypatch)
    session = FakeSession([FakeResponse(404)])
    hades = FakeHades()

    result = filt.fetch_listing(
        SUBITO_URL,
        titoli_target=["Libro target"],
        session=session,
        controller=_controller("Subito"),
        hades_scraper=hades,
    )
    record = filt.costruisci_record_standard(
        "ck-404",
        {"url": SUBITO_URL},
        result,
        {},
        filt._eval_scraping_fallito(result),
    )

    assert result["fetch_status"] == filt.FETCH_NOT_FOUND
    assert result["errore_scraping"] is False
    assert len(session.calls) == 1
    assert hades.calls == []
    assert record["evaluation"]["confidence_level"] == "ANNUNCIO_NON_DISPONIBILE"
    assert filt.record_cacheable(record) is True


def test_fetch_listing_retries_403_then_succeeds(monkeypatch):
    _no_sleep(monkeypatch)
    session = FakeSession(
        [FakeResponse(403), FakeResponse(403), FakeResponse(200, VINTED_HTML)]
    )

    result = filt.fetch_listing(
        VINTED_URL, session=session, controller=_controller("Vinted", threshold=10)
    )

    assert result["fetch_status"] == filt.FETCH_OK
    assert len(session.calls) == 3
    metrics = filt.fetch_metrics_snapshot()
    assert metrics["http.Vinted.403"] == 2
    assert metrics["http.Vinted.200"] == 1


def test_circuit_breaker_opens_and_skips_next_request(monkeypatch):
    _no_sleep(monkeypatch)
    monkeypatch.setattr(filt, "SCRAPE_MAX_RETRIES", 2)
    controller = _controller("Vinted", threshold=2, cooldown=60.0)
    session = FakeSession(
        [FakeResponse(403), FakeResponse(403), FakeResponse(200, VINTED_HTML)]
    )

    first = filt.fetch_listing(VINTED_URL, session=session, controller=controller)
    second = filt.fetch_listing(VINTED_URL, session=session, controller=controller)

    assert first["fetch_status"] == filt.FETCH_BLOCKED
    assert second["fetch_status"] == filt.FETCH_BLOCKED
    assert len(session.calls) == 2  # la terza richiesta non parte: breaker aperto
    metrics = filt.fetch_metrics_snapshot()
    assert metrics["circuit.Vinted.opened"] == 1
    assert metrics["circuit.Vinted.skipped"] == 1


def test_subito_fallback_accepts_only_exact_hades_match(monkeypatch):
    _no_sleep(monkeypatch)
    monkeypatch.setattr(filt, "SCRAPE_MAX_RETRIES", 1)
    session = FakeSession([FakeResponse(403)])
    exact = SimpleNamespace(
        id="urn:1234567",
        title="Libro esatto",
        price=7.25,
        url="https://www.subito.it/libri/libro-target-1234567.htm?ref=search",
    )
    similar = SimpleNamespace(
        id="urn:9999999",
        title="Libro simile",
        price=1.0,
        url="https://www.subito.it/libri/libro-target-9999999.htm",
    )
    hades = FakeHades({"Libro target": [similar, exact]})

    result = filt.fetch_listing(
        SUBITO_URL,
        titoli_target=["Libro target"],
        session=session,
        controller=_controller("Subito", threshold=10),
        hades_scraper=hades,
    )

    assert result["fetch_status"] == filt.FETCH_PARTIAL
    assert result["fonte_scraping"] == "hades"
    assert result["titolo_annuncio"] == "Libro esatto"
    assert result["prezzo"] == 7.25
    assert hades.calls == [("Libro target", 50, False)]


def test_subito_fallback_rejects_similar_only(monkeypatch):
    _no_sleep(monkeypatch)
    monkeypatch.setattr(filt, "SCRAPE_MAX_RETRIES", 1)
    session = FakeSession([FakeResponse(500)])
    similar = SimpleNamespace(
        id="urn:9999999",
        title="Libro simile",
        price=1.0,
        url="https://www.subito.it/libri/libro-target-9999999.htm",
    )
    hades = FakeHades({"Libro target": [similar]})

    result = filt.fetch_listing(
        SUBITO_URL,
        titoli_target=["Libro target"],
        session=session,
        controller=_controller("Subito", threshold=10),
        hades_scraper=hades,
    )

    assert result["fetch_status"] == filt.FETCH_TRANSIENT
    assert result["titolo_annuncio"] == "ERRORE SCRAPING"
    metrics = filt.fetch_metrics_snapshot()
    assert metrics["hades.no_exact_match"] >= 1  # conteggiata per query provata
    assert "hades.exact_match" not in metrics


def test_scarica_annunci_deduplicates_same_url(monkeypatch):
    calls = []

    def fake_fetch(url, titoli_target=None):
        calls.append((url, tuple(titoli_target or [])))
        return filt._risultato_scraping(
            filt._marketplace_from_url(url) or "Sconosciuto",
            filt.FETCH_OK,
            titolo="Libro",
            descrizione="Descrizione",
            prezzo=5.0,
        )

    monkeypatch.setattr(filt, "fetch_listing", fake_fetch)
    standard = [
        ("ck1", {"url": SUBITO_URL, "titolo_target": "Target A"}),
        ("ck2", {"url": SUBITO_URL, "titolo_target": "Target B"}),
        ("ck3", {"url": VINTED_URL, "titolo_target": "Target C"}),
    ]

    results = filt.scarica_annunci(standard, max_workers=2)

    assert len(results) == 3
    assert sorted(url for url, _ in calls) == sorted([SUBITO_URL, VINTED_URL])
    subito_call = next(titoli for url, titoli in calls if url == SUBITO_URL)
    assert subito_call == ("Target A", "Target B")
    assert filt.fetch_metrics_snapshot()["dedup.url_riusato"] == 1


def _listing(fetch_status=filt.FETCH_OK, *, errore=False, titolo="Libro"):
    return filt._risultato_scraping(
        "Subito",
        fetch_status,
        titolo=titolo,
        descrizione="Descrizione",
        prezzo=5.0,
        messaggio="nota",
    ) | {"errore_scraping": errore}


def test_record_cacheable_rules():
    target = {"url": SUBITO_URL}
    transient = filt.costruisci_record_standard(
        "ck-t",
        target,
        _listing(filt.FETCH_TRANSIENT, errore=True),
        {},
        filt._eval_scraping_fallito(_listing(filt.FETCH_TRANSIENT, errore=True)),
    )
    not_found = filt.costruisci_record_standard(
        "ck-nf",
        target,
        _listing(filt.FETCH_NOT_FOUND),
        {},
        filt._eval_scraping_fallito(_listing(filt.FETCH_NOT_FOUND)),
    )
    gemini_error = filt.costruisci_record_standard(
        "ck-g",
        target,
        _listing(),
        {},
        filt._eval_errore_llm("HTTP 500"),
    )
    valid = filt.costruisci_record_standard(
        "ck-v",
        target,
        _listing(),
        {},
        {
            "confidence_score": 90,
            "confidence_level": "VERIFIED",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["ok"],
        },
    )

    assert filt.record_cacheable(transient) is False
    assert filt.record_cacheable(gemini_error) is False
    assert filt.record_cacheable(not_found) is True
    assert filt.record_cacheable(valid) is True


def test_carica_cache_skips_transient_and_gemini_error_records(tmp_path):
    target = {"url": SUBITO_URL}
    valid = filt.costruisci_record_standard(
        "ck-valid",
        target,
        _listing(),
        {},
        {
            "confidence_score": 90,
            "confidence_level": "VERIFIED",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["ok"],
        },
    )
    gemini_error = filt.costruisci_record_standard(
        "ck-gemini",
        target,
        _listing(),
        {},
        filt._eval_errore_llm("HTTP 500"),
    )
    transient = filt.costruisci_record_standard(
        "ck-transient",
        target,
        _listing(filt.FETCH_BLOCKED, errore=True),
        {},
        filt._eval_scraping_fallito(_listing(filt.FETCH_BLOCKED, errore=True)),
    )

    cache_path = tmp_path / "cache.jsonl"
    cache_path.write_text(
        "\n".join(
            json.dumps(rec, ensure_ascii=False)
            for rec in (valid, gemini_error, transient)
        )
        + "\n",
        encoding="utf-8",
    )

    loaded = filt.carica_cache(cache_path)

    assert set(loaded) == {"ck-valid"}


def _batch_item():
    target = {
        "isbn_target": "9788804668237",
        "titolo_target": "Libro target",
        "url": SUBITO_URL,
    }
    listing = {
        "titolo_annuncio": "Libro annunciato",
        "descrizione_annuncio": "Descrizione",
        "prezzo": 5.0,
        "dettagli_extra": "Nessun dettaglio extra nel JSON",
    }
    analisi = {
        "isbn_match": None,
        "anni_trovati": [],
        "edizioni_trovate": [],
        "volumi_trovati": [],
        "riassunto_indizi": "Nessun segnale",
    }
    return target, listing, analisi


def test_gemini_primary_404_falls_back_and_missing_item_is_error(monkeypatch):
    calls = []

    def fake_api(api_key, prompt, modello=None):
        calls.append(modello)
        if modello == "primary-model":
            raise RuntimeError("HTTP 404 modello non trovato SECRETKEY")
        return {
            "evaluations": [
                {
                    "item_id": 0,
                    "confidence_score": 90,
                    "confidence_level": "VERIFIED",
                    "is_original": True,
                    "is_exact_match": True,
                    "reasons": ["ok"],
                }
            ]
        }

    monkeypatch.setattr(filt, "GEMINI_MODEL", "primary-model")
    monkeypatch.setattr(filt, "GEMINI_FALLBACK_MODEL", "fallback-model")
    monkeypatch.setattr(filt, "chiama_gemini_api", fake_api)

    out = filt.valuta_batch_con_llm("SECRETKEY", [_batch_item(), _batch_item()])

    assert calls == ["primary-model", "fallback-model"]
    assert out[0]["confidence_level"] == "VERIFIED"
    assert out[0]["modello_llm"] == "fallback-model"
    assert out[1]["confidence_level"] == "ERRORE_VALUTAZIONE"
    assert out[1]["errore_valutazione"] is True
    assert out[1]["is_original"] is None


def test_gemini_all_models_fail_returns_non_cacheable_errors(monkeypatch):
    def fake_api(api_key, prompt, modello=None):
        raise RuntimeError(f"HTTP 400 bad request per {api_key}")

    monkeypatch.setattr(filt, "GEMINI_MODEL", "primary-model")
    monkeypatch.setattr(filt, "GEMINI_FALLBACK_MODEL", "fallback-model")
    monkeypatch.setattr(filt, "chiama_gemini_api", fake_api)

    out = filt.valuta_batch_con_llm("SECRETKEY", [_batch_item()])

    assert len(out) == 1
    assert out[0]["confidence_level"] == "ERRORE_VALUTAZIONE"
    assert out[0]["errore_valutazione"] is True
    assert "SECRETKEY" not in out[0]["reasons"][0]
    assert "***" in out[0]["reasons"][0]


def test_economia_states():
    target = {
        "isbn_target": "9788804668237",
        "titolo_target": "Libro",
        "valutazione_momox": "20",
        "url": SUBITO_URL,
    }

    convenient = filt.calcola_economia(
        target, {"titolo_annuncio": "Libro", "prezzo": 10.0, "marketplace": "Subito"}
    )
    not_convenient = filt.calcola_economia(
        target, {"titolo_annuncio": "Libro", "prezzo": 17.0, "marketplace": "Subito"}
    )
    missing = filt.calcola_economia(
        {**target, "valutazione_momox": 0},
        {"titolo_annuncio": "Libro", "prezzo": 10.0, "marketplace": "Subito"},
    )
    invalid_isbn = filt.calcola_economia(
        {**target, "isbn_target": "123"},
        {"titolo_annuncio": "Libro", "prezzo": 10.0, "marketplace": "Subito"},
    )

    assert convenient["stato"] == "CONVENIENTE"
    assert convenient["margine_lordo"] == 10.0
    assert not_convenient["stato"] == "NON_CONVENIENTE"
    assert not_convenient["opportunita"] is False
    assert missing["stato"] == "NON_DETERMINABILE"
    assert invalid_isbn["stato"] == "NON_DETERMINABILE"


def test_genera_report_includes_statuses_and_economics(tmp_path):
    filt._metric("fetch.Subito.OK")
    filt._metric("dedup.url_riusato", 2)

    target = {
        "isbn_target": "9788804668237",
        "titolo_target": "Libro",
        "valutazione_momox": "20",
        "url": SUBITO_URL,
    }
    valid_listing = _listing(filt.FETCH_OK, titolo="Libro valido")
    valid = filt.costruisci_record_standard(
        "ck-valid",
        target,
        valid_listing,
        {"riassunto_indizi": "nessun segnale"},
        {
            "confidence_score": 90,
            "confidence_level": "VERIFIED",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["ok"],
        },
    )
    filt.arricchisci_economia(
        valid, target, {"titolo_annuncio": "Libro", "prezzo": 10.0, "marketplace": "Subito"}
    )

    not_found_listing = _listing(filt.FETCH_NOT_FOUND, titolo="ANNUNCIO NON DISPONIBILE")
    not_found = filt.costruisci_record_standard(
        "ck-nf",
        target,
        not_found_listing,
        {},
        filt._eval_scraping_fallito(not_found_listing),
    )
    blocked_listing = _listing(filt.FETCH_BLOCKED, errore=True, titolo="ERRORE SCRAPING")
    blocked = filt.costruisci_record_standard(
        "ck-blocked",
        target,
        blocked_listing,
        {},
        filt._eval_scraping_fallito(blocked_listing),
    )

    report_path = tmp_path / "report.md"
    concorso_path = tmp_path / "concorsi.json"
    filt.genera_report([valid, not_found, blocked], output_md=report_path, concorso_json=concorso_path)
    text = report_path.read_text(encoding="utf-8")

    assert "Stati fetch:" in text
    assert "OK=1" in text
    assert "NOT_FOUND=1" in text
    assert "BLOCKED=1" in text
    assert "CONVENIENTE=1" in text
    assert "dedup.url_riusato=2" in text
    assert "NON DISPONIBILE" in text
    assert "ERRORE SCRAPING BLOCKED" in text
    assert "**Momox:** 20.00 EUR" in text
    assert filt._momox_label({"target": {"valutazione_momox": 7.3}}) == "7.30 EUR"
    assert (
        filt._momox_label(
            {"economia": {"momox": 12.5}, "target": {"valutazione_momox": 7.3}}
        )
        == "12.50 EUR"
    )
    assert filt._momox_label({"target": {}}) == "N/D"
    assert "**ISBN target:** `9788804668237`" in text
    assert "**ISBN nell'annuncio:** nessuno nel testo" in text
    assert (
        filt._isbn_label(
            {
                "target": {"isbn_target": "9788821457098"},
                "analisi_testuale": {
                    "isbn_trovati": ["9788821457098"],
                    "isbn_match": True,
                },
            }
        )
        == "- **ISBN target:** `9788821457098` | **ISBN nell'annuncio:** `9788821457098` | **ISBN match:** `True`"
    )
    concorso_md_default = tmp_path / "libri_concorso.md"
    assert concorso_md_default.exists()


def test_report_unificato_ordine_affidabilita_con_concorsi_e_file_solo_concorsi(tmp_path):
    base_target = {
        "isbn_target": "9788804668237",
        "titolo_target": "Libro target",
        "url": SUBITO_URL,
    }

    def std(ck, titolo, score, level, affidabile):
        return filt.costruisci_record_standard(
            ck,
            {**base_target, "titolo_target": titolo},
            _listing(filt.FETCH_OK, titolo=titolo),
            {},
            {
                "confidence_score": score,
                "confidence_level": level,
                "is_original": True,
                "is_exact_match": affidabile,
                "reasons": ["ok"],
            },
        )

    verified = std("ck-v", "TitoloUnicoVerified", 92, "VERIFIED", True)
    acceptable = std("ck-a", "TitoloUnicoAcceptable", 72, "ACCEPTABLE", True)
    rejected = std("ck-r", "TitoloUnicoRejected", 10, "REJECTED", False)
    conc = filt.costruisci_record_concorso(
        "ck-c",
        {**base_target, "titolo_target": "Concorsi infermieri TitoloUnicoConc"},
        _listing(filt.FETCH_OK, titolo="Manuale concorsi TitoloUnicoConc"),
        {},
        {
            "confidence_score": 78,
            "confidence_level": "ACCEPTABLE",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["originale e corrispondente"],
        },
    )
    conc_basso = filt.costruisci_record_concorso(
        "ck-c2",
        {**base_target, "titolo_target": "Concorsi TitoloUnicoConcScartato"},
        _listing(filt.FETCH_OK, titolo="Fotocopie concorsi TitoloUnicoConcScartato"),
        {},
        {
            "confidence_score": 5,
            "confidence_level": "REJECTED",
            "is_original": False,
            "is_exact_match": False,
            "reasons": ["fotocopie"],
        },
    )

    report_path = tmp_path / "report.md"
    conc_json_path = tmp_path / "concorsi.json"
    conc_md_path = tmp_path / "concorsi_solo.md"
    filt.genera_report(
        [conc_basso, rejected, conc, acceptable, verified],
        output_md=report_path,
        concorso_json=conc_json_path,
        concorso_md=conc_md_path,
    )

    text = report_path.read_text(encoding="utf-8")
    pos_v = text.index("TitoloUnicoVerified")
    pos_c = text.index("Manuale concorsi TitoloUnicoConc")
    pos_a = text.index("TitoloUnicoAcceptable")
    pos_r = text.index("TitoloUnicoRejected")
    pos_cb = text.index("Fotocopie concorsi TitoloUnicoConcScartato")
    # Mescolati per score reale: 92 (V) < 78 (concorso) < 72 (A) < 10 (R) < 5 (concorso scartato)
    assert pos_v < pos_c < pos_a < pos_r < pos_cb
    assert "AFFIDABILE (CONCORSO)" in text
    assert "SCARTATO (CONCORSO)" in text

    only_json = json.loads(conc_json_path.read_text(encoding="utf-8"))
    assert len(only_json) == 2
    assert all(r["categoria"] == "CONCORSO" for r in only_json)
    # Nel file solo concorsi i concorsi sono ordinati per score decrescente
    assert only_json[0]["evaluation"]["confidence_score"] == 78
    assert only_json[1]["evaluation"]["confidence_score"] == 5

    md_conc = conc_md_path.read_text(encoding="utf-8")
    assert "TitoloUnicoConc" in md_conc
    assert "TitoloUnicoVerified" not in md_conc
    assert "TitoloUnicoRejected" not in md_conc


def test_vecchi_concorsi_cache_v2_vengono_rivalutati_e_scored_concorsi_hanno_convenienza():
    target = {
        "url": SUBITO_URL,
        "isbn_target": "9788804668237",
        "titolo_target": "Kit concorso infermieri manuale",
    }
    listing_reale = _listing(filt.FETCH_OK, titolo="Kit concorso infermieri manuale")
    vecchio_v2 = filt.costruisci_record_concorso("ck", target, listing_reale, {})
    vecchio_v2["filter_version"] = 2
    # Ha testo reale in cache ma non ha score: rivalutazione su testo senza re-scraping.
    assert filt._cached_da_rivalutare(vecchio_v2, target) == "testo"

    # Un concorso valutato affidabile con margine positivo puo' essere conveniente=True.
    scored = filt.costruisci_record_concorso(
        "ck2",
        {**target, "valutazione_momox": 30.0},
        {**listing_reale, "prezzo": 10.0},
        {"isbn_match": True},
        {
            "confidence_score": 90,
            "confidence_level": "VERIFIED",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["ok"],
        },
    )
    assert scored["categoria"] == "CONCORSO"
    assert scored["affidabile"] is True
    filt.arricchisci_economia(scored, {**target, "valutazione_momox": 30.0}, {**listing_reale, "prezzo": 10.0})
    assert scored["conveniente"] is True
    assert scored["economia"]["stato"] == "CONVENIENTE"


def test_archivia_per_restart_sposta_file_e_ordina_output(tmp_path):
    cache_path = tmp_path / "cache_valutazioni.jsonl"
    cache_path.write_text("{}\n", encoding="utf-8")

    backup = filt._archivia_per_restart(cache_path)

    assert backup is not None
    assert backup.exists()
    assert backup.name.startswith("cache_valutazioni.bak-fromzero-")
    assert not cache_path.exists()
    assert filt._archivia_per_restart(cache_path) is None

    records = [
        {"categoria": "STANDARD", "affidabile": False, "evaluation": {"confidence_score": 10}},
        {"categoria": "STANDARD", "affidabile": True, "evaluation": {"confidence_score": 90}},
        {"categoria": "CONCORSO", "affidabile": None, "evaluation": {"confidence_score": None}},
    ]
    ordered = filt._ordina_risultati(records)
    assert [r["categoria"] for r in ordered] == ["CONCORSO", "STANDARD", "STANDARD"]
    assert ordered[1]["affidabile"] is True


def test_pre_filtra_testo_non_scarta_stampato_normale_e_controlla_negazioni():
    analisi = {"isbn_match": None}
    ok = filt.pre_filtra_testo(
        {
            "titolo_annuncio": "Fondamenti di fisica",
            "descrizione_annuncio": "Libro originale rilegato in brossura, stampato in Italia nel 2020. No fotocopie.",
        },
        analisi,
    )
    assert ok is None

    negato_e_poi_reale = filt.pre_filtra_testo(
        {
            "titolo_annuncio": "Manuale",
            "descrizione_annuncio": "Non e' pdf, non e' un ebook. Vendo fotocopie rilegate a spirale.",
        },
        analisi,
    )
    assert negato_e_poi_reale is not None
    assert negato_e_poi_reale["confidence_level"] == "REJECTED"

    non_in_pdf = filt.pre_filtra_testo(
        {
            "titolo_annuncio": "Manuale",
            "descrizione_annuncio": "Libro originale non in pdf, spedizione tracciata.",
        },
        analisi,
    )
    assert non_in_pdf is None

    job_ad = filt.pre_filtra_testo(
        {"titolo_annuncio": "Autista CQC", "descrizione_annuncio": "Offerta di lavoro"},
        analisi,
        url="https://www.subito.it/offerte-lavoro/autisti-patente-cqc-123456789.htm",
    )
    assert job_ad is not None and job_ad["is_exact_match"] is False


def test_concorso_non_scatta_per_trama_romanzo_ne_su_target_non_concorso():
    # Caso reale C5: Ruth Ware classificata CONCORSO solo perche' la trama cita "polizia".
    target = {
        "url": "https://www.subito.it/libri-riviste/l-inganno-perfetto-zero-days-ruth-ware--bari-633191562.htm",
        "isbn_target": "9788808182296",
        "titolo_target": "Fondamenti di fisica. Con Contenuto digitale (fornito elettronicamente)",
    }
    listing = {
        "titolo_annuncio": "L'inganno perfetto, Zero Days - Ruth Ware",
        "descrizione_annuncio": (
            "Jack Cross e suo marito Gabe violano sistemi di sicurezza. Nel mirino della polizia, "
            "dovra' darsi alla clandestinita'."
        ),
        "dettagli_extra": "valutazione_momox=28.65",
        "prezzo": 4.0,
        "fetch_status": filt.FETCH_OK,
        "errore_scraping": False,
    }
    analisi = filt.analizza_parametri_testuali(target, listing)

    assert filt.classifica_concorso_preliminare(target) is False
    assert filt.is_libro_concorso(target, listing, analisi) is False
    assert filt._cached_da_rivalutare(
        {"categoria": "CONCORSO", "listing": listing}, target
    ) == "testo"

    # Anche uno slug con "concorsi" non deve far saltare lo scraping di un libro non concorso.
    harrison = {
        "url": "https://www.subito.it/libri-riviste/lotto-2-libri-concorsi-padova-658879491.htm",
        "isbn_target": "9781260455342",
        "titolo_target": "Harrison's Manual of Medicine",
    }
    assert filt.classifica_concorso_preliminare(harrison) is False


def test_concorso_vero_resta_concorso_e_vecchio_skip_non_concorso_va_scrapato():
    target = {
        "url": "https://www.subito.it/libri-riviste/kit-concorso-infermieri-123456789.htm",
        "isbn_target": "9788800000000",
        "titolo_target": "Concorsi infermiere. Kit di preparazione. Manuale completo + Quiz",
    }
    assert filt.classifica_concorso_preliminare(target) is True
    listing = {
        "titolo_annuncio": "Kit concorsi infermieri manuale + quiz",
        "descrizione_annuncio": "Manuale completo per concorsi infermieri, condizioni ottime",
        "prezzo": 20.0,
        "fetch_status": filt.FETCH_OK,
        "errore_scraping": False,
    }
    assert filt.is_libro_concorso(target, listing) is True

    # Vecchio record SKIPPED_CONCORSO il cui target non e' concorso deve essere riscaricato.
    target_skip = {
        "url": "https://www.subito.it/libri-riviste/lotto-concorsi-123456789.htm",
        "isbn_target": "9788800000001",
        "titolo_target": "Manuale di diritto amministrativo",
    }
    vecchio = filt.listing_da_target(target_skip)
    rec = filt.costruisci_record_concorso("ck", target_skip, vecchio, {})
    rec["filter_version"] = 1
    assert filt._cached_da_rivalutare(rec, target_skip) == "scarica"


def test_economia_non_conferma_mai_un_prodotto_scartato_o_non_concorso_verificato():
    target = {
        "isbn_target": "9788808182296",
        "titolo_target": "Fondamenti di fisica",
        "valutazione_momox": 28.65,
        "url": "https://www.subito.it/libri-riviste/libro-123456789.htm",
    }
    listing = {
        "titolo_annuncio": "Altro libro",
        "prezzo": 4.0,
        "marketplace": "Subito",
        "fetch_status": filt.FETCH_OK,
    }

    rejected = filt.costruisci_record_standard(
        "ck-r",
        target,
        listing,
        {"isbn_match": None},
        {
            "confidence_score": 20,
            "confidence_level": "REJECTED",
            "is_original": True,
            "is_exact_match": False,
            "reasons": ["romanzo diverso"],
        },
    )
    filt.arricchisci_economia(rejected, target, listing)
    assert rejected["economia"]["stato_prezzo"] == "CONVENIENTE"
    assert rejected["economia"]["stato"] == "NON_IDONEO_PRODOTTO"
    assert rejected["conveniente"] is False

    isbn_diverso = filt.costruisci_record_standard(
        "ck-i",
        target,
        listing,
        {"isbn_match": False},
        {
            "confidence_score": 90,
            "confidence_level": "VERIFIED",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["ok"],
        },
    )
    filt.arricchisci_economia(isbn_diverso, target, listing)
    assert isbn_diverso["conveniente"] is False
    assert isbn_diverso["economia"]["stato"] == "NON_IDONEO_PRODOTTO"

    concorso = filt.costruisci_record_concorso("ck-c", target, listing, {"isbn_match": None})
    filt.arricchisci_economia(concorso, target, listing)
    assert concorso["conveniente"] is None
    assert concorso["economia"]["stato"] == "DA_VERIFICARE_MATCH"
    assert concorso["economia"]["stato_prezzo"] == "CONVENIENTE"

    valido = filt.costruisci_record_standard(
        "ck-v",
        target,
        listing,
        {"isbn_match": None},
        {
            "confidence_score": 90,
            "confidence_level": "VERIFIED",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["ok"],
        },
    )
    filt.arricchisci_economia(valido, {**target, "valutazione_momox": 30.0}, listing)
    assert valido["conveniente"] is True
    assert valido["economia"]["momox"] == 30.0


def test_cache_con_filter_version_aggiornata_non_viene_rivalutata():
    target = {
        "url": "https://www.subito.it/libri/libro-1234567.htm",
        "isbn_target": "9788808182296",
        "titolo_target": "ECG",
    }
    listing = _listing(filt.FETCH_OK, titolo="Halliday Fondamenti di Fisica")
    rec = filt.costruisci_record_standard(
        "ck",
        target,
        listing,
        {"isbn_match": None},
        {
            "confidence_score": 90,
            "confidence_level": "VERIFIED",
            "is_original": True,
            "is_exact_match": True,
            "reasons": ["ok"],
        },
    )
    # Nonostante titoli diversi, con filter_version corrente non si rivaluta all'infinito.
    assert filt._cached_da_rivalutare(rec, target) is None


def test_scrivi_json_atomico_riprova_su_permission_error(monkeypatch, tmp_path):
    dst = tmp_path / "out.json"
    dst.write_text("vecchio", encoding="utf-8")
    real_replace = filt.os.replace
    tentativi = {"n": 0}

    def flaky_replace(src, target):
        tentativi["n"] += 1
        if tentativi["n"] <= 3:
            raise PermissionError(13, "Accesso negato")
        return real_replace(src, target)

    monkeypatch.setattr(filt.os, "replace", flaky_replace)
    monkeypatch.setattr(filt.time, "sleep", lambda _s: None)

    filt.scrivi_json_atomico(dst, [{"ok": True}])

    assert json.loads(dst.read_text(encoding="utf-8")) == [{"ok": True}]
    assert tentativi["n"] == 4
    # Nessun file .tmp residuo lasciato nella cartella.
    assert list(tmp_path.glob("*.tmp")) == []
