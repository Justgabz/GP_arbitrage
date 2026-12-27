"""Export leggibili del mercato libri.

Gli export non sostituiscono il database: sono una fotografia JSON/CSV pensata
per essere aperta con un editor o un foglio di calcolo, senza SQLite.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from arbitrage.storage.market import MarketDatabase, from_cents

VALUATION_FIELDS = (
    "identifier",
    "status",
    "price",
    "title",
    "item_type",
    "demand_rating",
    "warehouse_status",
    "description",
    "currency",
    "checked_at",
    "error",
)
LISTING_FIELDS = (
    "identifier",
    "marketplace",
    "title",
    "url",
    "price",
    "shipping_cost",
    "currency",
    "query",
    "first_seen_at",
    "last_seen_at",
)
OPPORTUNITY_FIELDS = (
    "identifier",
    "title",
    "marketplace",
    "url",
    "buyback_price",
    "buy_price",
    "inbound_shipping",
    "outbound_shipping",
    "platform_fee",
    "packaging",
    "gross_margin",
    "net_margin",
    "ratio",
    "currency",
    "created_at",
    "updated_at",
)


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _outcome(opportunity: dict[str, Any] | None) -> str | None:
    if not opportunity:
        return None
    margin = _decimal_or_none(opportunity.get("net_margin"))
    if margin is None:
        return None
    if margin > 0:
        return "Profitto"
    if margin < 0:
        return "Perdita"
    return "Pareggio"


def build_product_results(database: MarketDatabase) -> dict[str, Any]:
    """Unisce valutazione, scraper e candidato in un unico indice per EAN.

    La forma è volutamente simile al ``momox_results.json`` storico: chiave
    ``results`` indicizzata per identificatore. Rispetto al file legacy ogni
    prodotto include anche i dati grezzi di valutazione, tutte le occorrenze
    degli scraper e l'eventuale candidato Medimops di origine.
    """
    valuations = {row["identifier"]: row for row in database.valuation_records()}

    listings: dict[str, list[dict[str, Any]]] = {}
    for row in database.listing_records():
        listings.setdefault(row["identifier"], []).append(row)

    opportunities: dict[str, list[dict[str, Any]]] = {}
    for row in database.opportunity_records():
        opportunities.setdefault(row["identifier"], []).append(row)

    candidates: dict[str, dict[str, Any]] = {}
    for row in database.harvest_candidates():
        list_price = from_cents(row.get("list_price_cents"))
        candidates[row["identifier"]] = {
            "title": row.get("title"),
            "source": row.get("source"),
            "source_url": row.get("source_url"),
            "list_price": None if list_price is None else str(list_price),
            "discovered_at": row.get("discovered_at"),
            "status": row.get("status"),
            "notes": row.get("notes"),
        }

    results: dict[str, Any] = {}
    identifiers = sorted(
        set(valuations) | set(listings) | set(opportunities) | set(candidates)
    )
    for identifier in identifiers:
        valuation = valuations.get(identifier)
        item_listings = listings.get(identifier, [])
        best_listings: dict[str, dict[str, Any]] = {}
        for listing in item_listings:
            marketplace = str(listing.get("marketplace") or "sconosciuto").strip().lower()
            best_listings.setdefault(marketplace, listing)
        candidate = candidates.get(identifier)
        title = (
            (valuation or {}).get("title")
            or (candidate or {}).get("title")
            or (item_listings[0].get("title") if item_listings else None)
            or ""
        )
        best_opportunity = opportunities.get(identifier, [None])[0]

        results[identifier] = {
            "identifier": identifier,
            "title": title,
            "status": (valuation or {}).get("status"),
            "price": (valuation or {}).get("price"),
            "item_type": (valuation or {}).get("item_type"),
            "error": (valuation or {}).get("error"),
            "checked_at": (valuation or {}).get("checked_at"),
            "valutato": valuation is not None,
            "esito": _outcome(best_opportunity),
            "scrapers_searched": sorted(best_listings),
            "best_listing": item_listings[0] if item_listings else None,
            "best_listings": best_listings,
            "listings": item_listings,
            "candidato": candidate,
            "opportunita": best_opportunity,
            "valutazione": valuation,
        }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(results),
        "results": results,
    }


def export_market(database: MarketDatabase, output_dir: str | Path) -> dict[str, Path]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    valuations = database.valuation_records()
    listings = database.listing_records()
    opportunities = database.opportunity_records()
    summary = database.summary()

    paths = {
        "valuations_json": target / "valuations.json",
        "valuations_csv": target / "valuations.csv",
        "listings_csv": target / "listings.csv",
        "opportunities_json": target / "opportunities.json",
        "opportunities_csv": target / "opportunities.csv",
        "summary_json": target / "summary.json",
        "momox_results_json": target / "momox_results.json",
    }
    _write_json(
        paths["valuations_json"],
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "summary": summary,
            "records": valuations,
        },
    )
    _write_csv(paths["valuations_csv"], VALUATION_FIELDS, valuations)
    _write_csv(paths["listings_csv"], LISTING_FIELDS, listings)
    _write_json(
        paths["opportunities_json"],
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "count": len(opportunities),
            "records": opportunities,
        },
    )
    _write_csv(paths["opportunities_csv"], OPPORTUNITY_FIELDS, opportunities)
    _write_json(
        paths["summary_json"],
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "summary": summary,
        },
    )
    _write_json(paths["momox_results_json"], build_product_results(database))
    return paths


def write_annunci_campione(
    records: Iterable[dict[str, Any]], output_path: str | Path
) -> int:
    """Scrive ``annunci_campione.json`` a partire dalle opportunità.

    Ogni riga riassume un annuncio: URL, identificatore del target, titolo del
    target e valutazione Momox come numero. Il file è un elenco piatto ordinato
    per identificatore e URL, pensato per l'analisi degli annunci raccolti.
    Restituisce il numero di righe scritte.
    """
    rows: list[dict[str, Any]] = []
    for record in records:
        url = record.get("url")
        identifier = record.get("identifier")
        price = _decimal_or_none(record.get("buyback_price"))
        if not url or not identifier or price is None:
            continue
        rows.append(
            {
                "url": url,
                "isbn_target": identifier,
                "titolo_target": str(record.get("title") or "").strip(),
                "valutazione_momox": float(price),
            }
        )
    rows.sort(key=lambda row: (str(row["isbn_target"]), str(row["url"])))
    _write_json(Path(output_path), rows)
    return len(rows)


def _write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _atomic_write(path, text)


def _write_csv(path: Path, fields: Iterable[str], rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(fields), extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({field: _csv_value(row.get(field)) for field in fields})
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value
