#!/usr/bin/env python3
"""Confronta il nuovo codice con la baseline sulle stesse fixture offline.

La baseline e' stata registrata dal codice legacy. Questo script esegue gli
adapter nuovi del package ``arbitrage`` sulle fixture della baseline, senza
rete, e confronta i risultati con gli snapshot registrati.

Non apre database e non modifica ``data/baseline``.

Uso:
    .venv/bin/python scripts/compare_new_vs_baseline.py
    .venv/bin/python scripts/compare_new_vs_baseline.py --fail-on-difference
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arbitrage.diagnostics.fixtures import FixtureStore, ReplaySession  # noqa: E402
from arbitrage.diagnostics.metrics import compare_listings, compare_valuations  # noqa: E402
from arbitrage.diagnostics.vinted_fixtures import ReplayVintedClient  # noqa: E402
from arbitrage.integrations.buyback.momox import MomoxClient  # noqa: E402
from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper  # noqa: E402
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper  # noqa: E402

# Credenziali fittizie: servono solo a superare i controlli locali. Le fixture
# non contengono segreti e il replay non apre connessioni.
os.environ.setdefault("MOMOX_API_TOKEN", "fixture-only")
os.environ.setdefault("EBAY_CLIENT_ID", "fixture-only")
os.environ.setdefault("EBAY_CLIENT_SECRET", "fixture-only")


def _records(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["records"]


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _valuation_record(quote: Any) -> dict[str, Any]:
    return {
        "identifier": quote.identifier,
        "status": "error"
        if quote.error
        else ("offer" if quote.price is not None else "no_offer"),
        "price": str(quote.price) if quote.price is not None else None,
        "title": quote.title,
        "item_type": quote.item_type,
        "demand_rating": quote.demand_rating,
        "warehouse_status": quote.warehouse_status,
        "error": quote.error,
    }


def _listing_record(query: str, listing: Any) -> dict[str, Any]:
    return {
        "query": query,
        "identifier": listing.identifier,
        "title": listing.title,
        "url": str(listing.url),
        "price": str(listing.price),
        "currency": listing.currency,
        "shipping_cost": None
        if listing.shipping_cost is None
        else str(listing.shipping_cost),
        "marketplace": listing.marketplace,
    }


def run_momox(identifiers: list[str], baseline: Path) -> list[dict[str, Any]]:
    client = MomoxClient(
        api_token="fixture-only",
        session=ReplaySession(FixtureStore(baseline / "fixtures/momox")),
        min_delay=0.0,
        max_delay=0.0,
        retries=0,
    )
    return [_valuation_record(client.lookup(identifier)) for identifier in identifiers]


def run_ebay(identifiers: list[str], baseline: Path, limit: int) -> list[dict[str, Any]]:
    scraper = EbayBrowseScraper(
        client_id="fixture-only",
        client_secret="fixture-only",
        session=ReplaySession(FixtureStore(baseline / "fixtures/ebay")),
        delay_range=(0.0, 0.0),
    )
    records: list[dict[str, Any]] = []
    for identifier in identifiers:
        for listing in scraper.find(identifier, limit=limit):
            records.append(_listing_record(identifier, listing))
    return records


def run_vinted(identifiers: list[str], baseline: Path, per_page: int) -> list[dict[str, Any]]:
    scraper = VintedBrowseScraper(
        max_pages=1,
        request_delay=0.0,
        per_page=per_page,
        client=ReplayVintedClient(FixtureStore(baseline / "fixtures/vinted")),
    )
    records: list[dict[str, Any]] = []
    for identifier in identifiers:
        for listing in scraper.find(identifier):
            records.append(_listing_record(identifier, listing))
    return records


def _identifier_sets(records: list[dict[str, Any]], *, listings: bool) -> dict[str, Any]:
    if listings:
        keys = sorted(
            {f"{row.get('query')}|{row.get('identifier')}" for row in records}
        )
    else:
        keys = sorted({str(row.get("identifier")) for row in records})
    return {"count": len(keys), "values": keys}


def _compare_component(
    name: str,
    baseline_records: list[dict[str, Any]],
    new_records: list[dict[str, Any]],
    *,
    listings: bool,
) -> dict[str, Any]:
    diff = (
        compare_listings(baseline_records, new_records)
        if listings
        else compare_valuations(baseline_records, new_records)
    )
    diff["identifiers"] = {
        "before": _identifier_sets(baseline_records, listings=listings),
        "after": _identifier_sets(new_records, listings=listings),
        "same": _identifier_sets(baseline_records, listings=listings)["values"]
        == _identifier_sets(new_records, listings=listings)["values"],
    }
    return {"component": name, **diff}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline-dir", type=Path, default=ROOT / "data/baseline/books"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "data/replay/books/new_vs_baseline",
    )
    parser.add_argument("--ebay-limit", type=int, default=5)
    parser.add_argument("--vinted-per-page", type=int, default=96)
    parser.add_argument(
        "--fail-on-difference",
        action="store_true",
        help="Esce con codice 1 se un identificatore o un annuncio differisce",
    )
    args = parser.parse_args()
    baseline: Path = args.baseline_dir

    momox_snapshot = baseline / "momox_snapshot.json"
    if not momox_snapshot.is_file():
        parser.error(f"Baseline Momox non trovata: {momox_snapshot}")
    before = _records(momox_snapshot)
    identifiers = [str(row["identifier"]) for row in before]
    after = run_momox(identifiers, baseline)

    summary: dict[str, Any] = {
        "momox": _compare_component("momox", before, after, listings=False)
    }
    new_records: dict[str, list[dict[str, Any]]] = {"momox": after}

    for name in ("ebay", "vinted"):
        snapshot = baseline / f"{name}_snapshot.json"
        if not snapshot.is_file():
            continue
        before = _records(snapshot)
        queries = sorted({str(row["query"]) for row in before})
        if name == "ebay":
            after = run_ebay(queries, baseline, args.ebay_limit)
        else:
            after = run_vinted(queries, baseline, args.vinted_per_page)
        new_records[name] = after
        summary[name] = _compare_component(name, before, after, listings=True)

    _write_json(args.output_dir / "comparison.json", summary)
    for name, records in new_records.items():
        _write_json(args.output_dir / f"{name}_new.json", {"records": records})
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    differences = 0
    for component in summary.values():
        for counter in ("added", "removed", "status_changes", "price_changes",
                        "shipping_changes", "metadata_changes"):
            differences += int(component["summary"].get(counter, 0))
        if not component["identifiers"]["same"]:
            differences += 1
    return 1 if differences and args.fail_on_difference else 0


if __name__ == "__main__":
    raise SystemExit(main())
