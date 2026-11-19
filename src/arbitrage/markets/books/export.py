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
from pathlib import Path
from typing import Any, Iterable

from arbitrage.storage.market import MarketDatabase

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
    return paths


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
