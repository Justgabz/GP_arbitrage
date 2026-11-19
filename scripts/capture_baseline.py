#!/usr/bin/env python3
"""Cattura il comportamento del codice attuale senza modificare i suoi dati.

Esempio dalla radice del repository:
    .venv/bin/python scripts/capture_baseline.py
    .venv/bin/python scripts/capture_baseline.py --include-ebay
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LEGACY_DIR = ROOT / "data" / "legacy" / "app"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(LEGACY_DIR))

from curl_cffi.requests import Session  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from arbitrage.diagnostics.fixtures import FixtureStore, RecordingSession  # noqa: E402
from arbitrage.diagnostics.metrics import summarize_listings, summarize_valuations  # noqa: E402
from arbitrage.diagnostics.vinted_fixtures import RecordingVintedClient, ReplayVintedClient  # noqa: E402
from book_business.buyback.momox import MomoxClient  # noqa: E402
from book_business.scrapers.market_source import EbayBrowseScraper  # noqa: E402
from vinted_connector.scraper_working import VintedBrowseScraper  # noqa: E402


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _read_dataset(path: Path) -> list[str]:
    identifiers = [
        line.split("|", 1)[0].strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not identifiers:
        raise ValueError(f"Dataset vuoto: {path}")
    if len(identifiers) != len(set(identifiers)):
        raise ValueError(f"Il dataset contiene duplicati: {path}")
    return identifiers


def capture_momox(
    identifiers: list[str], output: Path, store: FixtureStore, session: Any | None = None
) -> dict[str, Any]:
    session = session or RecordingSession(Session(impersonate="chrome"), store)
    client = MomoxClient(session=session, min_delay=0.2, max_delay=0.2, retries=1)
    records: list[dict[str, Any]] = []
    for index, identifier in enumerate(identifiers, start=1):
        print(f"[{index}/{len(identifiers)}] Momox {identifier}", flush=True)
        try:
            result = client.lookup(identifier)
        except Exception as exc:
            records.append(
                {
                    "identifier": identifier,
                    "status": "error",
                    "price": None,
                    "title": None,
                    "item_type": None,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        else:
            records.append(
                {
                    "identifier": result.identifier,
                    "status": "error" if result.error else ("offer" if result.price is not None else "no_offer"),
                    "price": str(result.price) if result.price is not None else None,
                    "title": result.title,
                    "item_type": result.item_type,
                    "demand_rating": result.demand_rating,
                    "warehouse_status": result.warehouse_status,
                    "error": result.error,
                }
            )
        _write_json(output, {"schema_version": 1, "component": "momox", "records": records})
    return {"records": records, "metrics": summarize_valuations(records)}


def capture_ebay(
    identifiers: list[str], output: Path, store: FixtureStore, limit: int, session: Any | None = None
) -> dict[str, Any]:
    session = session or RecordingSession(Session(impersonate="chrome"), store)
    scraper = EbayBrowseScraper(session=session, delay_range=(0.1, 0.1))
    records: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for identifier in identifiers:
        print(f"eBay {identifier}", flush=True)
        try:
            # Stesse scelte di test1.py: nessun tetto, prezzo crescente e
            # nessuna chiamata extra ai dettagli per verificare l'ISBN.
            listings = scraper.search(
                None, limit, identifier, sort="price", require_isbn=False
            )
        except Exception as exc:
            errors.append({"identifier": identifier, "error": f"{type(exc).__name__}: {exc}"})
            continue
        for listing in listings:
            records.append(
                {
                    "query": identifier,
                    "identifier": listing.identifier,
                    "title": listing.title,
                    "url": str(listing.url),
                    "price": str(listing.price),
                    "currency": listing.currency,
                    "shipping_cost": str(listing.shipping_cost) if listing.shipping_cost is not None else None,
                    "marketplace": listing.marketplace,
                }
            )
        _write_json(output, {"schema_version": 1, "component": "ebay", "records": records, "errors": errors})
    return {"records": records, "errors": errors, "metrics": summarize_listings(records)}


def capture_vinted(
    identifiers: list[str],
    output: Path,
    store: FixtureStore,
    max_pages: int,
    scraper: Any | None = None,
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    try:
        scraper = scraper or VintedBrowseScraper(max_pages=max_pages, request_delay=0.1, per_page=96)
    except Exception as exc:
        # Il client esterno richiede una sessione già nel costruttore: anche
        # questo esito fa parte del baseline e non deve interrompere gli altri.
        errors = [
            {"identifier": identifier, "error": f"init {type(exc).__name__}: {exc}"}
            for identifier in identifiers
        ]
        _write_json(output, {"schema_version": 1, "component": "vinted", "records": records, "errors": errors})
        return {"records": records, "errors": errors, "metrics": summarize_listings(records)}
    if not isinstance(scraper.client, ReplayVintedClient):
        scraper.client = RecordingVintedClient(scraper.client, store)
    for identifier in identifiers:
        print(f"Vinted {identifier}", flush=True)
        try:
            listings = scraper.search(query=identifier, max_price=None)
        except Exception as exc:
            errors.append({"identifier": identifier, "error": f"{type(exc).__name__}: {exc}"})
            continue
        for listing in listings:
            records.append(
                {
                    "query": identifier,
                    "identifier": listing.identifier,
                    "title": listing.title,
                    "url": str(listing.url),
                    "price": str(listing.price),
                    "currency": listing.currency,
                    "shipping_cost": str(listing.shipping_cost) if listing.shipping_cost is not None else None,
                    "marketplace": listing.marketplace,
                }
            )
        _write_json(output, {"schema_version": 1, "component": "vinted", "records": records, "errors": errors})
    return {"records": records, "errors": errors, "metrics": summarize_listings(records)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=ROOT / "tests/datasets/books_baseline.txt",
        help="File con un identificatore per riga",
    )
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/baseline/books")
    parser.add_argument("--include-ebay", action="store_true", help="Registra anche ricerche eBay")
    parser.add_argument("--ebay-only", action="store_true", help="Aggiorna solo eBay, senza ripetere Momox")
    parser.add_argument("--ebay-isbns", nargs="*", help="ISBN per eBay; default: primi due del dataset")
    parser.add_argument("--ebay-limit", type=int, default=5)
    parser.add_argument("--include-vinted", action="store_true", help="Registra anche ricerche Vinted")
    parser.add_argument("--vinted-only", action="store_true", help="Aggiorna solo Vinted, senza ripetere Momox")
    parser.add_argument("--vinted-isbns", nargs="*", help="ISBN per Vinted; default: primi due del dataset")
    parser.add_argument("--vinted-pages", type=int, default=1)
    args = parser.parse_args()
    if args.ebay_limit < 1 or args.vinted_pages < 1:
        parser.error("--ebay-limit e --vinted-pages devono essere almeno 1")

    load_dotenv(LEGACY_DIR / ".env")
    identifiers = _read_dataset(args.dataset)
    output_dir: Path = args.output_dir
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "source": "data/legacy/app (codice legacy archiviato)",
        "dataset": str(args.dataset),
        "identifier_count": len(identifiers),
        "note": "Gli snapshot live descrivono il momento della cattura; i confronti di regressione usano le fixture.",
    }
    if args.ebay_only or args.vinted_only:
        previous_manifest = output_dir / "manifest.json"
        if previous_manifest.is_file():
            previous = json.loads(previous_manifest.read_text(encoding="utf-8"))
            for key in ("momox", "ebay", "ebay_errors", "vinted", "vinted_errors"):
                if key in previous:
                    manifest[key] = previous[key]
    else:
        momox = capture_momox(identifiers, output_dir / "momox_snapshot.json", FixtureStore(output_dir / "fixtures/momox"))
        manifest["momox"] = momox["metrics"]
    if args.include_ebay or args.ebay_only:
        ebay_identifiers = args.ebay_isbns or identifiers[:2]
        unknown = set(ebay_identifiers) - set(identifiers)
        if unknown:
            parser.error(f"ISBN eBay non presenti nel dataset: {', '.join(sorted(unknown))}")
        ebay = capture_ebay(
            ebay_identifiers,
            output_dir / "ebay_snapshot.json",
            FixtureStore(output_dir / "fixtures/ebay"),
            args.ebay_limit,
        )
        manifest["ebay"] = ebay["metrics"]
        manifest["ebay_errors"] = ebay["errors"]
    if args.include_vinted or args.vinted_only:
        vinted_identifiers = args.vinted_isbns or identifiers[:2]
        unknown = set(vinted_identifiers) - set(identifiers)
        if unknown:
            parser.error(f"ISBN Vinted non presenti nel dataset: {', '.join(sorted(unknown))}")
        vinted = capture_vinted(
            vinted_identifiers,
            output_dir / "vinted_snapshot.json",
            FixtureStore(output_dir / "fixtures/vinted"),
            args.vinted_pages,
        )
        manifest["vinted"] = vinted["metrics"]
        manifest["vinted_errors"] = vinted["errors"]
    _write_json(output_dir / "manifest.json", manifest)
    print(f"Baseline salvato in {output_dir}")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
