"""Repository del database di un singolo mercato.

Il file SQLite contiene solo dati del mercato a cui appartiene. La stessa
struttura può essere riusata da libri e, in futuro, videogiochi; le pipeline non
ricevono mai contemporaneamente due database di mercato.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable

from arbitrage.core.identifiers import normalize_identifier
from arbitrage.core.models import BuybackQuote, Listing, Opportunity, decimal_or_none
from arbitrage.storage.database import Database

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS valuations (
    identifier TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('offer', 'no_offer', 'error')),
    price_cents INTEGER,
    title TEXT,
    item_type TEXT,
    demand_rating INTEGER,
    warehouse_status INTEGER,
    description TEXT,
    currency TEXT NOT NULL DEFAULT 'EUR',
    checked_at TEXT NOT NULL,
    error TEXT
);

CREATE TABLE IF NOT EXISTS valuation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL,
    provider TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('offer', 'no_offer', 'error')),
    price_cents INTEGER,
    title TEXT,
    item_type TEXT,
    demand_rating INTEGER,
    warehouse_status INTEGER,
    description TEXT,
    currency TEXT NOT NULL DEFAULT 'EUR',
    checked_at TEXT NOT NULL,
    error TEXT,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_valuation_history_identifier
    ON valuation_history (identifier, checked_at);

CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL,
    marketplace TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    shipping_cents INTEGER,
    currency TEXT NOT NULL DEFAULT 'EUR',
    query TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    UNIQUE (identifier, url)
);

CREATE INDEX IF NOT EXISTS idx_listings_identifier ON listings (identifier);

CREATE TABLE IF NOT EXISTS opportunities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL,
    title TEXT,
    marketplace TEXT NOT NULL,
    url TEXT NOT NULL,
    buyback_cents INTEGER NOT NULL,
    buy_cents INTEGER NOT NULL,
    inbound_cents INTEGER NOT NULL DEFAULT 0,
    outbound_cents INTEGER NOT NULL DEFAULT 0,
    fee_cents INTEGER NOT NULL DEFAULT 0,
    packaging_cents INTEGER NOT NULL DEFAULT 0,
    gross_margin_cents INTEGER NOT NULL,
    net_margin_cents INTEGER NOT NULL,
    ratio TEXT,
    currency TEXT NOT NULL DEFAULT 'EUR',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (identifier, url)
);

CREATE TABLE IF NOT EXISTS harvest_candidates (
    identifier TEXT PRIMARY KEY,
    title TEXT,
    source TEXT NOT NULL,
    source_url TEXT,
    list_price_cents INTEGER,
    discovered_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    notes TEXT
);

CREATE TABLE IF NOT EXISTS search_state (
    identifier TEXT NOT NULL,
    marketplace TEXT NOT NULL,
    searched_at TEXT NOT NULL,
    PRIMARY KEY (identifier, marketplace)
);
"""

SCHEMA_VERSION = "1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _optional_text(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def _legacy_listing_payloads(record: dict[str, Any]) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    listings = record.get("listings")
    if isinstance(listings, list):
        payloads.extend(item for item in listings if isinstance(item, dict))
    best_listings = record.get("best_listings")
    if isinstance(best_listings, dict):
        payloads.extend(
            item for item in best_listings.values() if isinstance(item, dict)
        )
    if not payloads and isinstance(record.get("best_listing"), dict):
        payloads.append(record["best_listing"])
    return payloads


def legacy_result_summary(path: str | Path) -> dict[str, Any]:
    """Legge il JSON legacy senza scrivere nulla, per la modalità dry-run."""
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Impossibile leggere {source}: {exc}") from exc
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, dict):
        raise ValueError(f"Formato legacy non valido: {source}")
    counts = {
        "records": 0,
        "offers": 0,
        "no_offers": 0,
        "errors": 0,
        "skipped": 0,
        "listings": 0,
        "searched_identifiers": 0,
    }
    for raw_identifier, record in results.items():
        identifier = normalize_identifier(str(raw_identifier))
        if identifier is None or not isinstance(record, dict):
            counts["skipped"] += 1
            continue
        status = str(record.get("status", ""))
        if status not in {"offer", "no_offer", "error"}:
            counts["skipped"] += 1
            continue
        if status == "offer" and decimal_or_none(record.get("price")) is None:
            counts["skipped"] += 1
            continue
        counts["records"] += 1
        counts[
            {"offer": "offers", "no_offer": "no_offers", "error": "errors"}[status]
        ] += 1
        if _string_list(record.get("scrapers_searched")):
            counts["searched_identifiers"] += 1
        counts["listings"] += len(_legacy_listing_payloads(record))
    counts["source"] = str(source)
    return counts


def to_cents(value: Decimal | int | float | str | None) -> int | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return int(amount * 100)


def from_cents(value: int | None) -> Decimal | None:
    return None if value is None else (Decimal(value) / 100).quantize(Decimal("0.01"))


class MarketDatabase:
    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        self.db = Database(path, read_only=read_only)

    @property
    def path(self) -> Path:
        return self.db.path

    def initialize(self) -> "MarketDatabase":
        with self.db.transaction() as connection:
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('version', ?)",
                (SCHEMA_VERSION,),
            )
        return self

    def upsert_valuation(
        self,
        quote: BuybackQuote,
        *,
        fallback_title: str | None = None,
        checked_at: datetime | None = None,
    ) -> None:
        with self.db.transaction() as connection:
            self._write_valuation(
                connection,
                quote,
                fallback_title=fallback_title,
                checked_at=checked_at,
            )

    @staticmethod
    def _write_valuation(
        connection: Any,
        quote: BuybackQuote,
        *,
        fallback_title: str | None = None,
        checked_at: datetime | None = None,
    ) -> None:
        timestamp = (checked_at or quote.checked_at).astimezone(timezone.utc).isoformat()
        values = (
            quote.identifier,
            quote.provider,
            quote.status,
            to_cents(quote.price),
            quote.title or fallback_title,
            quote.item_type,
            quote.demand_rating,
            quote.warehouse_status,
            quote.description,
            quote.currency,
            timestamp,
            quote.error,
        )
        connection.execute(
            """
            INSERT INTO valuations (
                identifier, provider, status, price_cents, title, item_type,
                demand_rating, warehouse_status, description, currency,
                checked_at, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(identifier) DO UPDATE SET
                provider = excluded.provider,
                status = excluded.status,
                price_cents = excluded.price_cents,
                title = excluded.title,
                item_type = excluded.item_type,
                demand_rating = excluded.demand_rating,
                warehouse_status = excluded.warehouse_status,
                description = excluded.description,
                currency = excluded.currency,
                checked_at = excluded.checked_at,
                error = excluded.error
            """,
            values,
        )
        connection.execute(
            """
            INSERT INTO valuation_history (
                identifier, provider, status, price_cents, title, item_type,
                demand_rating, warehouse_status, description, currency,
                checked_at, error, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (*values, _now()),
        )

    def get_valuation(self, identifier: str) -> BuybackQuote | None:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            return None
        row = self.db.query_one("SELECT * FROM valuations WHERE identifier = ?", (normalized,))
        if row is None:
            return None
        return self._quote_from_row(row)

    def get_valuation_record(self, identifier: str) -> dict[str, Any] | None:
        quote = self.get_valuation(identifier)
        if quote is None:
            return None
        return {
            "identifier": quote.identifier,
            "status": quote.status,
            "price": str(quote.price) if quote.price is not None else None,
            "title": quote.title,
            "item_type": quote.item_type,
            "demand_rating": quote.demand_rating,
            "warehouse_status": quote.warehouse_status,
            "description": quote.description,
            "currency": quote.currency,
            "checked_at": quote.checked_at.isoformat(),
            "error": quote.error,
        }

    def valuation_records(self) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM valuations ORDER BY identifier")
        return [self._record_from_row(row) for row in rows]

    def save_listing(self, identifier: str, listing: Listing, *, query: str | None = None) -> int:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            raise ValueError(f"Identificatore non valido: {identifier!r}")
        with self.db.transaction() as connection:
            return self._write_listing(connection, normalized, listing, query=query)

    @staticmethod
    def _write_listing(
        connection: Any,
        normalized: str,
        listing: Listing,
        *,
        query: str | None = None,
    ) -> int:
        now = _now()
        connection.execute(
            """
            INSERT INTO listings (
                identifier, marketplace, title, url, price_cents, shipping_cents,
                currency, query, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(identifier, url) DO UPDATE SET
                marketplace = excluded.marketplace,
                title = excluded.title,
                price_cents = excluded.price_cents,
                shipping_cents = excluded.shipping_cents,
                currency = excluded.currency,
                query = excluded.query,
                last_seen_at = excluded.last_seen_at
            """,
            (
                normalized,
                listing.marketplace,
                listing.title,
                listing.url,
                to_cents(listing.price),
                to_cents(listing.shipping_cost),
                listing.currency,
                query or normalized,
                now,
                now,
            ),
        )
        row = connection.execute(
            "SELECT id FROM listings WHERE identifier = ? AND url = ?",
            (normalized, listing.url),
        ).fetchone()
        return int(row["id"])

    def save_listings(
        self, identifier: str, listings: Iterable[Listing], *, query: str | None = None
    ) -> int:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            raise ValueError(f"Identificatore non valido: {identifier!r}")
        count = 0
        with self.db.transaction() as connection:
            for listing in listings:
                self._write_listing(connection, normalized, listing, query=query)
                count += 1
        return count

    def listings_for(self, identifier: str) -> list[Listing]:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            return []
        rows = self.db.query(
            "SELECT * FROM listings WHERE identifier = ? ORDER BY price_cents, marketplace",
            (normalized,),
        )
        return [self._listing_from_row(row) for row in rows]

    def listing_records(self) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM listings ORDER BY identifier, price_cents")
        return [
            {
                "identifier": row["identifier"],
                "title": row["title"],
                "url": row["url"],
                "price": str(from_cents(row["price_cents"])),
                "currency": row["currency"],
                "shipping_cost": (
                    str(from_cents(row["shipping_cents"]))
                    if row["shipping_cents"] is not None
                    else None
                ),
                "marketplace": row["marketplace"],
                "query": row["query"],
                "first_seen_at": row["first_seen_at"],
                "last_seen_at": row["last_seen_at"],
            }
            for row in rows
        ]

    def add_opportunity(self, opportunity: Opportunity) -> int:
        with self.db.transaction() as connection:
            return self._write_opportunity(connection, opportunity)

    def replace_opportunities(
        self, identifier: str, opportunities: Iterable[Opportunity]
    ) -> int:
        """Sostituisce le occasioni di un identificatore in una sola transazione."""
        normalized = normalize_identifier(identifier)
        if normalized is None:
            raise ValueError(f"Identificatore non valido: {identifier!r}")
        count = 0
        with self.db.transaction() as connection:
            connection.execute(
                "DELETE FROM opportunities WHERE identifier = ?", (normalized,)
            )
            for opportunity in opportunities:
                self._write_opportunity(connection, opportunity)
                count += 1
        return count

    @staticmethod
    def _write_opportunity(connection: Any, opportunity: Opportunity) -> int:
        now = _now()
        connection.execute(
            """
            INSERT INTO opportunities (
                identifier, title, marketplace, url, buyback_cents, buy_cents,
                inbound_cents, outbound_cents, fee_cents, packaging_cents,
                gross_margin_cents, net_margin_cents, ratio, currency,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(identifier, url) DO UPDATE SET
                title = excluded.title,
                marketplace = excluded.marketplace,
                buyback_cents = excluded.buyback_cents,
                buy_cents = excluded.buy_cents,
                inbound_cents = excluded.inbound_cents,
                outbound_cents = excluded.outbound_cents,
                fee_cents = excluded.fee_cents,
                packaging_cents = excluded.packaging_cents,
                gross_margin_cents = excluded.gross_margin_cents,
                net_margin_cents = excluded.net_margin_cents,
                ratio = excluded.ratio,
                currency = excluded.currency,
                updated_at = excluded.updated_at
            """,
            (
                opportunity.identifier,
                opportunity.title,
                opportunity.marketplace,
                opportunity.url,
                to_cents(opportunity.buyback_price),
                to_cents(opportunity.buy_price),
                to_cents(opportunity.inbound_shipping),
                to_cents(opportunity.outbound_shipping),
                to_cents(opportunity.platform_fee),
                to_cents(opportunity.packaging),
                to_cents(opportunity.gross_margin),
                to_cents(opportunity.net_margin),
                str(opportunity.ratio) if opportunity.ratio is not None else None,
                opportunity.currency,
                opportunity.created_at.isoformat(),
                now,
            ),
        )
        row = connection.execute(
            "SELECT id FROM opportunities WHERE identifier = ? AND url = ?",
            (opportunity.identifier, opportunity.url),
        ).fetchone()
        return int(row["id"])

    def mark_searched(self, identifier: str, marketplace: str) -> None:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            raise ValueError(f"Identificatore non valido: {identifier!r}")
        with self.db.transaction() as connection:
            connection.execute(
                """
                INSERT INTO search_state (identifier, marketplace, searched_at)
                VALUES (?, ?, ?)
                ON CONFLICT(identifier, marketplace) DO UPDATE SET
                    searched_at = excluded.searched_at
                """,
                (normalized, marketplace, _now()),
            )

    def searched_marketplaces(self, identifier: str) -> set[str]:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            return set()
        rows = self.db.query(
            "SELECT marketplace FROM search_state WHERE identifier = ?", (normalized,)
        )
        return {str(row["marketplace"]) for row in rows}

    def clear_search_state(self, identifier: str | None = None) -> None:
        with self.db.transaction() as connection:
            if identifier is None:
                connection.execute("DELETE FROM search_state")
            else:
                normalized = normalize_identifier(identifier)
                if normalized is None:
                    raise ValueError(f"Identificatore non valido: {identifier!r}")
                connection.execute(
                    "DELETE FROM search_state WHERE identifier = ?", (normalized,)
                )

    def opportunity_records(self) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM opportunities ORDER BY net_margin_cents DESC, identifier"
        )
        return [self._opportunity_from_row(row) for row in rows]

    @staticmethod
    def _opportunity_from_row(row: Any) -> dict[str, Any]:
        return {
            "identifier": row["identifier"],
            "title": row["title"],
            "marketplace": row["marketplace"],
            "url": row["url"],
            "buyback_price": str(from_cents(row["buyback_cents"])),
            "buy_price": str(from_cents(row["buy_cents"])),
            "inbound_shipping": str(from_cents(row["inbound_cents"])),
            "outbound_shipping": str(from_cents(row["outbound_cents"])),
            "platform_fee": str(from_cents(row["fee_cents"])),
            "packaging": str(from_cents(row["packaging_cents"])),
            "gross_margin": str(from_cents(row["gross_margin_cents"])),
            "net_margin": str(from_cents(row["net_margin_cents"])),
            "ratio": row["ratio"],
            "currency": row["currency"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def activity(self) -> dict[str, Any]:
        """Fotografia per la dashboard: freschezza e distribuzione dei dati."""
        last_valuation = self.db.scalar("SELECT MAX(checked_at) FROM valuations")
        last_listing = self.db.scalar("SELECT MAX(last_seen_at) FROM listings")
        last_opportunity = self.db.scalar("SELECT MAX(updated_at) FROM opportunities")
        listings = {
            str(row["marketplace"]): int(row["count"])
            for row in self.db.query(
                """
                SELECT marketplace, COUNT(*) AS count
                FROM listings GROUP BY marketplace ORDER BY count DESC, marketplace
                """
            )
        }
        opportunities = {
            str(row["marketplace"]): int(row["count"])
            for row in self.db.query(
                """
                SELECT marketplace, COUNT(*) AS count
                FROM opportunities GROUP BY marketplace ORDER BY count DESC, marketplace
                """
            )
        }
        top_row = self.db.query_one(
            "SELECT * FROM opportunities ORDER BY net_margin_cents DESC, identifier LIMIT 1"
        )
        return {
            "last_valuation_at": last_valuation,
            "last_listing_at": last_listing,
            "last_opportunity_at": last_opportunity,
            "listings_by_marketplace": listings,
            "opportunities_by_marketplace": opportunities,
            "top_opportunity": (
                None if top_row is None else self._opportunity_from_row(top_row)
            ),
        }

    def save_harvest_candidate(
        self,
        identifier: str,
        *,
        title: str = "",
        source: str = "manual",
        source_url: str | None = None,
        list_price: Decimal | None = None,
        status: str = "new",
        notes: str = "",
    ) -> None:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            raise ValueError(f"Identificatore non valido: {identifier!r}")
        with self.db.transaction() as connection:
            connection.execute(
                """
                INSERT INTO harvest_candidates (
                    identifier, title, source, source_url, list_price_cents,
                    discovered_at, status, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(identifier) DO UPDATE SET
                    title = CASE WHEN excluded.title <> '' THEN excluded.title ELSE harvest_candidates.title END,
                    source = excluded.source,
                    source_url = COALESCE(excluded.source_url, harvest_candidates.source_url),
                    list_price_cents = COALESCE(excluded.list_price_cents, harvest_candidates.list_price_cents),
                    status = excluded.status,
                    notes = excluded.notes
                """,
                (
                    normalized,
                    title,
                    source,
                    source_url,
                    to_cents(list_price),
                    _now(),
                    status,
                    notes,
                ),
            )

    def harvest_candidates(self) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM harvest_candidates ORDER BY discovered_at DESC")
        return [dict(row) for row in rows]

    def summary(self) -> dict[str, Any]:
        statuses = {
            row["status"]: row["count"]
            for row in self.db.query(
                "SELECT status, COUNT(*) AS count FROM valuations GROUP BY status"
            )
        }
        types = {
            row["item_type"] or "unknown": row["count"]
            for row in self.db.query(
                "SELECT item_type, COUNT(*) AS count FROM valuations GROUP BY item_type"
            )
        }
        total_cents = self.db.scalar(
            "SELECT COALESCE(SUM(price_cents), 0) FROM valuations WHERE status = 'offer'"
        )
        return {
            "valuations": sum(statuses.values()),
            "by_status": statuses,
            "by_type": types,
            "offers_total": str(from_cents(int(total_cents or 0))),
            "listings": int(self.db.scalar("SELECT COUNT(*) FROM listings") or 0),
            "opportunities": int(self.db.scalar("SELECT COUNT(*) FROM opportunities") or 0),
            "harvest_candidates": int(
                self.db.scalar("SELECT COUNT(*) FROM harvest_candidates") or 0
            ),
            "valuation_history": int(
                self.db.scalar("SELECT COUNT(*) FROM valuation_history") or 0
            ),
            "searched_identifiers": int(
                self.db.scalar("SELECT COUNT(DISTINCT identifier) FROM search_state") or 0
            ),
        }

    def import_legacy_results(self, path: str | Path) -> dict[str, int]:
        """Importa il vecchio JSON senza modificare il file originale.

        L'import è una sola transazione: o entra tutto, o non entra nulla. Gli
        errori di formattazione di un singolo record vengono contati e saltati.
        """
        source = Path(path)
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Impossibile leggere {source}: {exc}") from exc
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, dict):
            raise ValueError(f"Formato legacy non valido: {source}")
        checked_at = datetime.fromtimestamp(source.stat().st_mtime, timezone.utc)
        counts = {
            "records": 0,
            "offers": 0,
            "no_offers": 0,
            "errors": 0,
            "listings": 0,
            "skipped": 0,
        }
        with self.db.transaction() as connection:
            for raw_identifier, record in results.items():
                identifier = normalize_identifier(str(raw_identifier))
                if identifier is None or not isinstance(record, dict):
                    counts["skipped"] += 1
                    continue
                status = str(record.get("status", ""))
                if status not in {"offer", "no_offer", "error"}:
                    counts["skipped"] += 1
                    continue
                price = decimal_or_none(record.get("price"))
                if status == "offer" and price is None:
                    counts["skipped"] += 1
                    continue
                error = record.get("error")
                try:
                    quote = BuybackQuote(
                        provider="Momox",
                        identifier=identifier,
                        price=price if status == "offer" else None,
                        title=_optional_text(record.get("title")),
                        item_type=_optional_text(record.get("item_type")),
                        demand_rating=_optional_int(record.get("demand_rating")),
                        warehouse_status=_optional_int(record.get("warehouse_status")),
                        description=_optional_text(record.get("description")),
                        currency="EUR",
                        checked_at=checked_at,
                        error=str(error) if error else None,
                    )
                except (ValueError, TypeError):
                    counts["skipped"] += 1
                    continue
                self._write_valuation(connection, quote)
                counts["records"] += 1
                counts[
                    {"offer": "offers", "no_offer": "no_offers", "error": "errors"}[status]
                ] += 1

                for marketplace in _string_list(record.get("scrapers_searched")):
                    connection.execute(
                        """
                        INSERT INTO search_state (identifier, marketplace, searched_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(identifier, marketplace) DO UPDATE SET
                            searched_at = excluded.searched_at
                        """,
                        (identifier, marketplace, checked_at.isoformat()),
                    )

                seen_urls: set[str] = set()
                for payload in _legacy_listing_payloads(record):
                    try:
                        listing = self._listing_from_payload(identifier, payload)
                    except (ValueError, TypeError):
                        continue
                    if listing.url in seen_urls:
                        continue
                    seen_urls.add(listing.url)
                    self._write_listing(connection, identifier, listing, query=identifier)
                    counts["listings"] += 1
        return counts

    @staticmethod
    def _listing_from_payload(identifier: str, payload: dict[str, Any]) -> Listing:
        return Listing(
            title=str(payload["title"]),
            url=str(payload["url"]),
            price=Decimal(str(payload["price"])),
            currency=str(payload.get("currency") or "EUR"),
            identifier=normalize_identifier(str(payload.get("isbn") or identifier)) or identifier,
            shipping_cost=decimal_or_none(payload.get("shipping_cost")),
            marketplace=str(payload.get("marketplace") or "unknown"),
        )

    @staticmethod
    def _quote_from_row(row: Any) -> BuybackQuote:
        return BuybackQuote(
            provider=row["provider"],
            identifier=row["identifier"],
            price=from_cents(row["price_cents"]),
            title=row["title"],
            item_type=row["item_type"],
            demand_rating=row["demand_rating"],
            warehouse_status=row["warehouse_status"],
            description=row["description"],
            currency=row["currency"],
            checked_at=datetime.fromisoformat(row["checked_at"]),
            error=row["error"],
        )

    @staticmethod
    def _record_from_row(row: Any) -> dict[str, Any]:
        quote = MarketDatabase._quote_from_row(row)
        return {
            "identifier": quote.identifier,
            "status": quote.status,
            "price": str(quote.price) if quote.price is not None else None,
            "title": quote.title,
            "item_type": quote.item_type,
            "demand_rating": quote.demand_rating,
            "warehouse_status": quote.warehouse_status,
            "description": quote.description,
            "currency": quote.currency,
            "checked_at": quote.checked_at.isoformat(),
            "error": quote.error,
        }

    @staticmethod
    def _listing_from_row(row: Any) -> Listing:
        return Listing(
            title=row["title"],
            url=row["url"],
            price=from_cents(row["price_cents"]) or Decimal("0"),
            currency=row["currency"],
            identifier=row["identifier"],
            shipping_cost=from_cents(row["shipping_cents"]),
            marketplace=row["marketplace"],
        )
