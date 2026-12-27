"""Servizio locale della dashboard.

La dashboard è un livello di sola lettura sopra i repository: apre i database
esistenti in modalità ``read_only`` e non crea file guardando una schermata.
Le uniche azioni che scrivono sono esplicite: export, backup, scan, harvester,
rigenerazione dei file candidati e registrazione di entrate/uscite nel registro
economico.
"""

from __future__ import annotations

import contextlib
import os
import threading
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError

from arbitrage.core.config import (
    Config,
    ConfigError,
    PROJECT_ROOT,
    config_path as resolve_config_path,
    save_config,
)
from arbitrage.core.economy import build_report, calculate_sale, report_to_dict
from arbitrage.core.models import Expense, Purchase, Sale
from arbitrage.integrations.catalogs.medimops import (
    CATALOGS,
    MedimopsCatalogClient,
    select_catalogs,
)
from arbitrage.markets.books.export import export_market, write_annunci_campione
from arbitrage.markets.books.scan_runner import ScanOptions, run_scan
from arbitrage.markets.catalog_harvest import (
    MedimopsHarvestOptions,
    export_candidate_files,
    run_medimops_harvest,
)
from arbitrage.markets.discovery.scan_runner import (
    DiscoveryScanOptions,
    run_discovery_scan,
)
from arbitrage.markets.media.scan_runner import MediaScanOptions, run_media_scan
from arbitrage.markets.product_harvest import (
    run_new_sources_harvest,
    run_product_harvest,
)
from arbitrage.markets.product_scan import ProductScanOptions, run_product_scan
from arbitrage.storage.backup import (
    BackupError,
    backup_config,
    backup_overview,
    default_backup_dir,
)
from arbitrage.storage.business import BusinessDatabase
from arbitrage.storage.business_registry import BusinessRegistry
from arbitrage.storage.market import MarketDatabase

CREDENTIALS = (
    "MOMOX_API_TOKEN",
    "EBAY_CLIENT_ID",
    "EBAY_CLIENT_SECRET",
    "GOOGLE_BOOKS_API_KEY",
)
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000


class DashboardError(RuntimeError):
    """Richiesta non valida o dato non disponibile per la dashboard."""

    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


HARVESTER_ORDER = ("medimops", "vinted", "catalogs")
NEW_HARVEST_TARGETS = {
    "googlebooks",
    "musicbrainz",
    "ebay",
    "medimops_niche",
    "nuove_fonti",
}
HARVESTER_ALIASES = {
    "new_sources": "nuove_fonti",
    "new-sources": "nuove_fonti",
    "medimops-plus": "medimops_niche",
    "medimops-niche": "medimops_niche",
}
HARVESTER_LABELS = {
    "medimops": "Medimops",
    "vinted": "Vinted (libri)",
    "catalogs": "Cataloghi Simone / Open Library (libri)",
    "googlebooks": "Google Books (ISBN nicchie alto valore)",
    "musicbrainz": "MusicBrainz (barcode CD / vinili)",
    "ebay": "eBay Browse API (GTIN reali)",
    "medimops_niche": "Medimops nicchie extra",
    "nuove_fonti": "Nuove fonti (Google Books → MusicBrainz → eBay)",
}


class _HarvestProgressStream:
    """Porta su stdout della dashboard le righe stampate dagli harvester storici."""

    def __init__(
        self, emit: Callable[[str], None], is_cancelled: Callable[[], bool]
    ) -> None:
        self._emit = emit
        self._is_cancelled = is_cancelled
        self._buffer = ""

    def write(self, text: str) -> int:
        if self._is_cancelled():
            raise RuntimeError("Harvest annullato dall'utente.")
        self._buffer += str(text)
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self._emit(line.rstrip())
        return len(text)

    def flush(self) -> None:
        if self._buffer.strip():
            self._emit(self._buffer.rstrip())
            self._buffer = ""

    def isatty(self) -> bool:
        return False


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "model_dump") and not isinstance(value, type):
        return _jsonable(value.model_dump())
    import dataclasses

    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _jsonable(dataclasses.asdict(value))
    return value


def _file_info(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {
            "path": str(path),
            "exists": False,
            "size_bytes": None,
            "modified_at": None,
        }
    stat = path.stat()
    return {
        "path": str(path),
        "exists": True,
        "size_bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
    }


def _as_money_text(value: float | Decimal | str) -> str:
    return f"{Decimal(str(value)).quantize(Decimal('0.01')):.2f}"


def _form_text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _form_date(value: object) -> date:
    text = _form_text(value)
    if not text:
        return date.today()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise DashboardError(f"Data non valida (formato AAAA-MM-GG): {text}") from exc


def _form_money(
    value: object, name: str, *, default: Decimal | None = None
) -> Decimal:
    text = _form_text(value).replace(",", ".")
    if not text:
        if default is None:
            raise DashboardError(f"{name} obbligatorio")
        return default
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise DashboardError(f"{name} non valido: {text}") from exc
    if not amount.is_finite() or amount < 0:
        raise DashboardError(f"{name} deve essere un numero non negativo")
    return amount.quantize(Decimal("0.01"))


def _form_int(value: object, name: str, *, default: int = 1) -> int:
    text = _form_text(value)
    if not text:
        return default
    try:
        result = int(text)
    except ValueError as exc:
        raise DashboardError(f"{name} non valido: {text}") from exc
    if result < 1:
        raise DashboardError(f"{name} deve essere almeno 1")
    return result


def _form_optional_int(value: object, name: str) -> int | None:
    text = _form_text(value)
    return None if not text else _form_int(text, name)


def _model_error(exc: ValidationError) -> DashboardError:
    details = exc.errors()
    message = details[0].get("msg", "valore non valido") if details else "valore non valido"
    if message.startswith("Value error, "):
        message = message[len("Value error, ") :]
    return DashboardError(f"Dati non validi: {message}")


class DashboardService:
    def __init__(self, config: Config, *, config_source: str | Path | None = None) -> None:
        self.config = config
        self.config_source = (
            Path(config_source).expanduser().resolve() if config_source else None
        )
        self._scan_lock = threading.Lock()
        self._scan_cancel = False
        self._scan_state: dict[str, Any] = {
            "status": "idle",
            "started_at": None,
            "finished_at": None,
            "market": None,
            "pipeline": None,
            "options": None,
            "progress": [],
            "result": None,
            "error": None,
        }
        self._harvest_lock = threading.Lock()
        self._harvest_cancel = False
        self._harvest_state: dict[str, Any] = {
            "status": "idle",
            "started_at": None,
            "finished_at": None,
            "catalogs": [],
            "options": None,
            "progress": [],
            "result": None,
            "error": None,
        }

    def _market_name(self, market: str | None) -> str:
        return (market or self.config.general.default_market).strip().lower()

    def _market_settings(self, market: str | None):
        return self.config.market(self._market_name(market))

    def _market_database(
        self, market: str | None, *, required: bool
    ) -> MarketDatabase | None:
        path = self._market_settings(market).database
        if not path.is_file():
            if required:
                raise DashboardError(
                    f"Il database del mercato non esiste ancora: {path}", status=404
                )
            return None
        return MarketDatabase(path, read_only=True)

    def _business_database(
        self, market: str | None = None, *, required: bool
    ) -> BusinessDatabase | None:
        path = (
            self.config.business_database(market)
            if self.config.uses_isolated_business
            else self.config.business.database
        )
        if not path.is_file():
            if required:
                raise DashboardError(
                    f"Il database economico non esiste ancora: {path}", status=404
                )
            return None
        return BusinessDatabase(path, read_only=True)

    def summary(self) -> dict[str, Any]:
        warnings: list[str] = []
        markets: list[dict[str, Any]] = []
        for name, settings in sorted(self.config.markets.items()):
            database = self._market_database(name, required=False)
            entry: dict[str, Any] = {
                "name": name,
                "label": settings.label or name,
                "enabled": settings.enabled,
                "pipeline": settings.pipeline,
                "currency": settings.currency,
                "thresholds": {
                    "min_buyback_price": _as_money_text(settings.min_buyback_price),
                    "min_gross_margin": _as_money_text(settings.min_gross_margin),
                },
                "estimates": _jsonable(settings.estimates.model_dump()),
                "database": _file_info(settings.database),
                "summary": None,
                "activity": None,
            }
            if database is None:
                warnings.append(
                    f"Il database del mercato «{settings.label or name}» non esiste: "
                    f"{settings.database}"
                )
            else:
                entry["summary"] = _jsonable(database.summary())
                entry["activity"] = _jsonable(database.activity())
            if self.config.uses_isolated_business:
                business_path = self.config.business_database(name)
                entry["business"] = {"database": _file_info(business_path)}
                paired_business = self._business_database(name, required=False)
                if paired_business is None:
                    warnings.append(
                        f"Il database economico del mercato «{settings.label or name}» "
                        f"non esiste: {business_path}"
                    )
                else:
                    entry["business"]["summary"] = _jsonable(paired_business.summary())
                    entry["business"]["activity"] = _jsonable(paired_business.activity())
            markets.append(entry)

        if self.config.uses_isolated_business:
            registry = BusinessRegistry(self.config, read_only=True)
            existing = list(registry.entries())
            business = {
                "database": {
                    "path": "database economici separati per mercato",
                    "exists": bool(existing),
                    "size_bytes": None,
                    "modified_at": None,
                },
                "databases": _jsonable(registry.database_files()),
                "summary": _jsonable(registry.summary()) if existing else None,
                "activity": _jsonable(registry.activity()) if existing else None,
            }
        else:
            business_database = self._business_database(required=False)
            business = {
                "database": _file_info(self.config.business.database),
                "summary": None,
                "activity": None,
            }
            if business_database is None:
                warnings.append(
                    f"Il database economico non esiste: {self.config.business.database}"
                )
            else:
                business["summary"] = _jsonable(business_database.summary())
                business["activity"] = _jsonable(business_database.activity())

        exports = self.exports()
        backups = self.backups()
        if not exports["exists"]:
            warnings.append("Non è ancora stata creata una directory di export.")
        if not backups["exists"] or backups["count"] == 0:
            warnings.append("Non esiste ancora alcun backup dei database.")

        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "config_path": str(self.config_source) if self.config_source else None,
            "default_market": self.config.general.default_market,
            "currency": self.config.general.currency,
            "markets": markets,
            "business": business,
            "exports": exports,
            "backups": backups,
            "warnings": warnings,
        }

    def opportunities(
        self,
        market: str | None = None,
        *,
        marketplace: str | None = None,
        min_margin: str | None = None,
        limit: str | int | None = None,
        offset: str | int | None = None,
    ) -> dict[str, Any]:
        name = self._market_name(market)
        database = self._market_database(name, required=False)
        result: dict[str, Any] = {
            "market": name,
            "exists": database is not None,
            "records": [],
            "total": 0,
            "marketplaces": [],
            "limit": DEFAULT_LIMIT,
            "offset": 0,
            "warning": None,
        }
        if database is None:
            result["warning"] = (
                f"Il database del mercato «{name}» non esiste ancora: "
                f"{self._market_settings(name).database}"
            )
            return result

        records = database.opportunity_records()
        marketplaces = sorted({record["marketplace"] for record in records}, key=str.casefold)
        if marketplace:
            records = [
                record
                for record in records
                if record["marketplace"].lower() == marketplace.strip().lower()
            ]
        if min_margin not in (None, ""):
            try:
                threshold = Decimal(str(min_margin))
            except (InvalidOperation, ValueError) as exc:
                raise DashboardError("Soglia di margine non valida") from exc
            if not threshold.is_finite() or threshold < 0:
                raise DashboardError("La soglia di margine deve essere non negativa")
            records = [
                record
                for record in records
                if Decimal(record["net_margin"]) >= threshold
            ]

        parsed_limit = DEFAULT_LIMIT
        if limit not in (None, ""):
            try:
                parsed_limit = int(limit)
            except (TypeError, ValueError) as exc:
                raise DashboardError("Limite non valido") from exc
        if parsed_limit < 1:
            raise DashboardError("Il limite deve essere almeno 1")
        parsed_limit = min(parsed_limit, MAX_LIMIT)
        parsed_offset = 0
        if offset not in (None, ""):
            try:
                parsed_offset = int(offset)
            except (TypeError, ValueError) as exc:
                raise DashboardError("Offset non valido") from exc
        if parsed_offset < 0:
            raise DashboardError("L'offset non può essere negativo")

        result.update(
            {
                "records": records[parsed_offset : parsed_offset + parsed_limit],
                "total": len(records),
                "marketplaces": marketplaces,
                "limit": parsed_limit,
                "offset": parsed_offset,
            }
        )
        return result

    def valuations(
        self,
        market: str | None = None,
        *,
        status: str | None = None,
        limit: str | int | None = None,
        offset: str | int | None = None,
    ) -> dict[str, Any]:
        name = self._market_name(market)
        database = self._market_database(name, required=False)
        result: dict[str, Any] = {
            "market": name,
            "exists": database is not None,
            "records": [],
            "total": 0,
            "statuses": {},
            "limit": DEFAULT_LIMIT,
            "offset": 0,
            "warning": None,
        }
        if database is None:
            result["warning"] = (
                f"Il database del mercato «{name}» non esiste ancora: "
                f"{self._market_settings(name).database}"
            )
            return result

        records = database.valuation_records()
        statuses: dict[str, int] = {}
        for record in records:
            key = record["status"]
            statuses[key] = statuses.get(key, 0) + 1

        if status not in (None, ""):
            normalized = status.strip().lower()
            if normalized not in {"offer", "no_offer", "error"}:
                raise DashboardError("Stato della valutazione non valido")
            records = [record for record in records if record["status"] == normalized]

        parsed_limit = DEFAULT_LIMIT
        if limit not in (None, ""):
            try:
                parsed_limit = int(limit)
            except (TypeError, ValueError) as exc:
                raise DashboardError("Limite non valido") from exc
        if parsed_limit < 1:
            raise DashboardError("Il limite deve essere almeno 1")
        parsed_limit = min(parsed_limit, MAX_LIMIT)

        def sort_key(record: dict[str, Any]) -> tuple[Decimal, str]:
            price = Decimal(record["price"]) if record["price"] is not None else Decimal("-1")
            return price, record["identifier"]

        parsed_offset = 0
        if offset not in (None, ""):
            try:
                parsed_offset = int(offset)
            except (TypeError, ValueError) as exc:
                raise DashboardError("Offset non valido") from exc
        if parsed_offset < 0:
            raise DashboardError("L'offset non può essere negativo")

        records = sorted(records, key=sort_key, reverse=True)
        result.update(
            {
                "records": records[parsed_offset : parsed_offset + parsed_limit],
                "total": len(records),
                "statuses": statuses,
                "limit": parsed_limit,
                "offset": parsed_offset,
            }
        )
        return result

    def business(
        self, market: str | None = None, *, channel: str | None = None
    ) -> dict[str, Any]:
        if self.config.uses_isolated_business and market in (None, "", "all", "globale"):
            return self._isolated_business_overview(channel)
        name = None if market in (None, "", "all", "globale") else self._market_name(market)
        if name is not None:
            self.config.market(name)
        database = self._business_database(name, required=False)
        result: dict[str, Any] = {
            "filter": {"market": name or "globale", "channel": channel or None},
            "exists": database is not None,
            "report": None,
            "activity": None,
            "series": [],
            "purchases": [],
            "sales": [],
            "expenses": [],
            "channels": [],
            "markets": [],
            "warning": None,
        }
        if database is None:
            result["warning"] = (
                "Il database economico non esiste ancora: "
                f"{self.config.business_database(name)}"
            )
            return result

        report = database.report(name, channel=channel or None)
        result["report"] = report_to_dict(report)
        result["activity"] = _jsonable(database.activity())
        result["series"] = _jsonable(database.monthly_series(name))
        purchases_by_id = {
            purchase_id: purchase for purchase_id, purchase in database.purchases()
        }
        sold_quantities: dict[int, int] = {}
        for _, sale in database.sales(name):
            if sale.purchase_id is not None and sale.status != "cancelled":
                sold_quantities[sale.purchase_id] = (
                    sold_quantities.get(sale.purchase_id, 0) + sale.quantity
                )
        result["purchases"] = [
            {
                "id": purchase_id,
                "sold_quantity": sold_quantities.get(purchase_id, 0),
                **_jsonable(purchase),
            }
            for purchase_id, purchase in database.purchases(name)
        ]
        sale_rows: list[dict[str, Any]] = []
        for sale_id, sale in database.sales(name):
            if channel and sale.channel != channel:
                continue
            purchase = purchases_by_id.get(sale.purchase_id)
            economics = calculate_sale(sale, purchase=purchase, sale_id=sale_id)
            sale_rows.append(
                {
                    "id": sale_id,
                    "economics": _jsonable(economics),
                    **_jsonable(sale),
                }
            )
        result["sales"] = sale_rows
        result["expenses"] = [
            {"id": expense_id, **_jsonable(expense)}
            for expense_id, expense in database.expenses(name)
        ]
        result["channels"] = result["activity"]["channels"]
        result["markets"] = result["activity"]["markets"]
        return result

    def _isolated_business_overview(self, channel: str | None = None) -> dict[str, Any]:
        """Vista globale in sola lettura: somma i registri, senza fonderli su disco."""
        registry = BusinessRegistry(self.config, read_only=True)
        entries = list(registry.entries())
        result: dict[str, Any] = {
            "filter": {"market": "globale", "channel": channel or None},
            "exists": bool(entries),
            "report": None,
            "summary": None,
            "activity": None,
            "series": [],
            "purchases": [],
            "sales": [],
            "expenses": [],
            "channels": [],
            "markets": [],
            "by_market": [],
            "warning": None,
        }
        if not entries:
            paths = ", ".join(
                str(self.config.business_database(name)) for name in sorted(self.config.markets)
            )
            result["warning"] = (
                "Nessun database economico di mercato esiste ancora: " + paths
            )
            return result

        sale_items: list[tuple[int | None, Any, Any]] = []
        expenses: list[Any] = []
        purchases: list[dict[str, Any]] = []
        sales: list[dict[str, Any]] = []
        expense_rows: list[dict[str, Any]] = []
        by_market: list[dict[str, Any]] = []
        for name, database in entries:
            settings = self.config.markets.get(name)
            label = (settings.label or name) if settings else name
            sold_quantities: dict[int, int] = {}
            for _, sale in database.sales(name):
                if sale.purchase_id is not None and sale.status != "cancelled":
                    sold_quantities[sale.purchase_id] = (
                        sold_quantities.get(sale.purchase_id, 0) + sale.quantity
                    )
            purchases.extend(
                {
                    "id": purchase_id,
                    "market": name,
                    "sold_quantity": sold_quantities.get(purchase_id, 0),
                    **_jsonable(purchase),
                }
                for purchase_id, purchase in database.purchases(name)
            )
            market_expenses = [
                {"id": expense_id, "market": name, **_jsonable(expense)}
                for expense_id, expense in database.expenses(name)
            ]
            expense_rows.extend(market_expenses)
            market_sale_items = registry.sale_items(database, name)
            for sale_id, sale, purchase in market_sale_items:
                if channel and sale.channel != channel:
                    continue
                sale_items.append((sale_id, sale, purchase))
                sales.append(
                    {
                        "id": sale_id,
                        "market": name,
                        "economics": _jsonable(
                            calculate_sale(sale, purchase=purchase, sale_id=sale_id)
                        ),
                        **_jsonable(sale),
                    }
                )
            expenses.extend(
                expense for _, expense in database.expenses(name)
            )
            by_market.append(
                {
                    "name": name,
                    "label": label,
                    "pipeline": settings.pipeline if settings else "books",
                    "database": _file_info(database.path),
                    "report": report_to_dict(
                        database.report(name, channel=channel or None)
                    ),
                    "activity": _jsonable(database.activity()),
                    "series": _jsonable(database.monthly_series(name)),
                }
            )

        report = build_report(sale_items, expenses)
        result["report"] = report_to_dict(report)
        result["summary"] = {
            "purchases": len(purchases),
            "sales": len(sales),
            "expenses": len(expense_rows),
            "gross_receipts": f"{report.gross_receipts:.2f}",
            "net_receipts": f"{report.net_receipts:.2f}",
            "cost_of_goods": f"{report.cost_of_goods:.2f}",
            "margin": f"{report.margin:.2f}",
            "operating_expenses": f"{report.operating_expenses:.2f}",
            "net_profit": f"{report.net_profit:.2f}",
            "roi": None if report.roi is None else f"{report.roi:.4f}",
            "uncosted_sales": report.uncosted_sales,
        }
        activity = registry.activity()
        result["activity"] = _jsonable(activity)
        result["series"] = _jsonable(registry.monthly_series())
        result["purchases"] = purchases
        result["sales"] = sales
        result["expenses"] = expense_rows
        result["channels"] = activity["channels"]
        result["markets"] = activity["markets"]
        result["by_market"] = by_market
        return result

    # ------------------------------------------------------ registro economico
    def _writable_business_database(
        self, market: str | None = None
    ) -> tuple[BusinessDatabase, str | None]:
        """Apre il registro di mercato in scrittura, inizializzandolo se manca."""
        name = (
            None
            if market in (None, "", "all", "globale")
            else self._market_name(market)
        )
        if name is not None:
            self.config.market(name)
        elif self.config.uses_isolated_business:
            # In modalità isolata ogni movimento deve avere un mercato.
            name = self.config.general.default_market
            self.config.market(name)
        path = self.config.business_database(name)
        return BusinessDatabase(path).initialize(), name

    def record_purchase(self, data: dict[str, Any]) -> dict[str, Any]:
        database, market = self._writable_business_database(data.get("market"))
        try:
            purchase = Purchase(
                market=market or self.config.general.default_market,
                purchased_on=_form_date(data.get("date")),
                title=_form_text(data.get("title")),
                identifier=_form_text(data.get("identifier")) or None,
                marketplace=_form_text(data.get("marketplace")),
                quantity=_form_int(data.get("quantity"), "Quantità"),
                unit_cost=_form_money(data.get("unit_cost"), "Costo unitario"),
                shipping_cost=_form_money(
                    data.get("shipping"), "Spedizione", default=Decimal("0")
                ),
                other_cost=_form_money(
                    data.get("other"), "Altre spese", default=Decimal("0")
                ),
                condition=_form_text(data.get("condition")),
                notes=_form_text(data.get("notes")),
            )
        except ValidationError as exc:
            raise _model_error(exc) from exc
        record_id = database.add_purchase(purchase)
        return {
            "id": record_id,
            "purchase_id": record_id,
            "market": purchase.market,
            "type": "purchase",
            "total_cost": _as_money_text(purchase.total_cost),
            "unit_landed_cost": _as_money_text(purchase.unit_landed_cost),
        }

    def record_sale(self, data: dict[str, Any]) -> dict[str, Any]:
        database, market = self._writable_business_database(data.get("market"))
        try:
            sale = Sale(
                market=market or self.config.general.default_market,
                sold_on=_form_date(data.get("date")),
                title=_form_text(data.get("title")),
                identifier=_form_text(data.get("identifier")) or None,
                channel=_form_text(data.get("channel")),
                quantity=_form_int(data.get("quantity"), "Quantità"),
                gross_amount=_form_money(data.get("gross"), "Prezzo di vendita"),
                shipping_charged=_form_money(
                    data.get("shipping_charged"), "Spedizione addebitata",
                    default=Decimal("0"),
                ),
                marketplace_fees=_form_money(
                    data.get("fees"), "Commissioni", default=Decimal("0")
                ),
                shipping_cost=_form_money(
                    data.get("shipping"), "Spedizione pagata", default=Decimal("0")
                ),
                other_cost=_form_money(
                    data.get("other"), "Altre spese", default=Decimal("0")
                ),
                cost_basis=(
                    _form_money(data.get("cost_basis"), "Costo del venduto")
                    if _form_text(data.get("cost_basis"))
                    else None
                ),
                purchase_id=_form_optional_int(data.get("purchase_id"), "ID acquisto"),
                status=_form_text(data.get("status")) or "paid",
                notes=_form_text(data.get("notes")),
            )
        except ValidationError as exc:
            raise _model_error(exc) from exc
        record_id = database.add_sale(sale)
        return {
            "id": record_id,
            "sale_id": record_id,
            "market": sale.market,
            "type": "sale",
            "gross_receipts": _as_money_text(sale.gross_receipts),
            "sale_costs": _as_money_text(sale.sale_costs),
            "net_receipts": _as_money_text(sale.net_receipts),
        }

    def record_expense(self, data: dict[str, Any]) -> dict[str, Any]:
        database, market = self._writable_business_database(data.get("market"))
        try:
            expense = Expense(
                market=market,
                spent_on=_form_date(data.get("date")),
                category=_form_text(data.get("category")) or "generale",
                description=_form_text(data.get("description")),
                amount=_form_money(data.get("amount"), "Importo"),
                notes=_form_text(data.get("notes")),
            )
        except ValidationError as exc:
            raise _model_error(exc) from exc
        record_id = database.add_expense(expense)
        return {
            "id": record_id,
            "expense_id": record_id,
            "market": expense.market or "globale",
            "type": "expense",
            "amount": _as_money_text(expense.amount),
        }

    def configuration(self) -> dict[str, Any]:
        return {
            "config_path": str(self.config_source) if self.config_source else None,
            "general": _jsonable(self.config.general.model_dump()),
            "markets": {
                name: _jsonable(settings.model_dump())
                for name, settings in sorted(self.config.markets.items())
            },
            "integrations": _jsonable(self.config.integrations.model_dump()),
            "paths": {
                key: str(value) for key, value in self.config.paths.model_dump().items()
            },
            "business": _jsonable(self.config.business.model_dump()),
            "credentials": {
                name: bool(os.getenv(name, "").strip()) for name in CREDENTIALS
            },
        }

    def save_configuration(self, data: dict[str, Any]) -> dict[str, Any]:
        """Valida e salva la configurazione, poi ricarica lo stato della dashboard."""
        if not isinstance(data, dict):
            raise DashboardError("Il corpo della configurazione deve essere un oggetto")
        target = self.config_source or resolve_config_path()
        payload = dict(data)
        payload.pop("config_path", None)
        payload.pop("credentials", None)
        try:
            config = Config.model_validate(payload)
        except ValidationError as exc:
            raise DashboardError(f"Configurazione non valida:\n{exc}") from exc
        try:
            saved_path = save_config(config, target)
        except ConfigError as exc:
            raise DashboardError(str(exc)) from exc
        except OSError as exc:
            raise DashboardError(f"Impossibile salvare la configurazione: {exc}") from exc
        self.config = config
        self.config_source = saved_path
        return {
            "saved": True,
            "config_path": str(saved_path),
            "configuration": self.configuration(),
        }

    def exports(self) -> dict[str, Any]:
        root = Path(self.config.paths.exports_dir)
        markets: list[dict[str, Any]] = []
        if root.is_dir():
            for market_dir in sorted(path for path in root.iterdir() if path.is_dir()):
                files: list[dict[str, Any]] = []
                for path in sorted(market_dir.iterdir()):
                    if not path.is_file():
                        continue
                    stat = path.stat()
                    files.append(
                        {
                            "name": path.name,
                            "path": str(path),
                            "size_bytes": stat.st_size,
                            "modified_at": datetime.fromtimestamp(
                                stat.st_mtime, timezone.utc
                            ).isoformat(),
                        }
                    )
                if not files:
                    continue
                files.sort(key=lambda item: item["modified_at"], reverse=True)
                markets.append(
                    {
                        "market": market_dir.name,
                        "directory": str(market_dir),
                        "files": files,
                        "file_count": len(files),
                        "latest": files[0]["modified_at"] if files else None,
                    }
                )
        return {
            "directory": str(root),
            "exists": root.is_dir(),
            "markets": markets,
        }

    def backups(self) -> dict[str, Any]:
        return backup_overview(self.config)

    def create_export(self, market: str | None = None) -> dict[str, Any]:
        name = self._market_name(market)
        path = self._market_settings(name).database
        if not path.is_file():
            raise DashboardError(
                f"Il database del mercato non esiste ancora: {path}", status=404
            )
        directory = Path(self.config.paths.exports_dir) / name
        paths = export_market(MarketDatabase(path, read_only=True), directory)
        return {
            "market": name,
            "directory": str(directory),
            "files": {key: str(value) for key, value in paths.items()},
            "count": len(paths),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def create_backup(self) -> dict[str, Any]:
        try:
            return backup_config(self.config)
        except BackupError as exc:
            raise DashboardError(str(exc), status=500) from exc

    def export_campione(self, market: str | None = None) -> dict[str, Any]:
        """Esporta le opportunità correnti in ``annunci_campione.json``.

        Il file vive nella radice del progetto e raccoglie per ogni annuncio
        URL, identificatore e titolo del target e la valutazione Momox.
        """
        name = self._market_name(market)
        database = self._market_database(name, required=False)
        if database is None:
            raise DashboardError(
                "Il database del mercato non esiste ancora: "
                f"{self._market_settings(name).database}",
                status=404,
            )
        target = PROJECT_ROOT / "annunci_campione.json"
        count = write_annunci_campione(database.opportunity_records(), target)
        return {
            "market": name,
            "path": str(target),
            "count": count,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    # -------------------------------------------------------------------- scan
    def scan_status(self) -> dict[str, Any]:
        with self._scan_lock:
            state = dict(self._scan_state)
            state["progress"] = list(self._scan_state["progress"])
            if state["result"] is not None:
                state["result"] = _jsonable(state["result"])
        return state

    def start_scan(self, market: str | None, input_text: str, options: dict[str, Any]) -> dict[str, Any]:
        text = (input_text or "").strip()
        if not text:
            raise DashboardError("Inserisci almeno un ISBN o EAN.")
        requested = str(options.get("pipeline") or "").strip().lower()
        unified_tokens = {"unified", "products", "product", "global", "globale"}
        if requested in unified_tokens:
            name = str(market or "all").strip()
            if name.lower() in {"", "all", "global", "globale", "momox"}:
                name = "all"
                opts_market: str | None = None
            else:
                name = self._market_name(name)
                opts_market = name
            text_for_state_market = name
        else:
            if requested not in {"", "legacy", "media", "discovery"}:
                raise DashboardError(
                    "Pipeline non valida: scegli legacy, media, discovery o unified.", status=400
                )
            name = self._market_name(market)
            opts_market = name
            text_for_state_market = name

        settings = self.config.market("books") if opts_market is None and "books" in self.config.markets else (
            self.config.market(opts_market) if opts_market else self.config.market(name)
        )
        # Senza scelta esplicita la dashboard mantiene il comportamento storico.
        pipeline = "unified" if requested in unified_tokens else (requested or settings.pipeline)
        if pipeline == "discovery" and not (
            settings.discovery is not None or settings.media is not None
        ):
            raise DashboardError(
                f"Il mercato '{name}' non supporta lo scan discovery "
                f"(configura [markets.{name}.discovery]).",
                status=400,
            )
        with self._scan_lock:
            if self._scan_state["status"] == "running":
                raise DashboardError("Uno scan è già in corso.", status=409)
            self._scan_cancel = False
            values = {
                "market": opts_market if pipeline == "unified" else name,
                "reevaluate": bool(options.get("reevaluate")),
                "retry_errors": bool(options.get("retry_errors")),
                "ignore_triage": bool(options.get("ignore_triage")),
                "force": bool(options.get("force")),
                "limit": int(options.get("limit") or 200),
                "scrapers": options.get("scrapers") or None,
                "min_price": options.get("min_price") or None,
                "no_export": bool(options.get("no_export")),
                "export_dir": options.get("export_dir") or None,
            }
            if pipeline == "unified":
                opts: Any = ProductScanOptions(**values)
            elif pipeline == "discovery":
                opts = DiscoveryScanOptions(**values)
            elif pipeline == "media":
                opts = MediaScanOptions(**values)
            else:
                opts = ScanOptions(**values)
            self._scan_state = {
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "market": text_for_state_market if pipeline == "unified" else name,
                "pipeline": pipeline,
                "options": {
                    "pipeline": pipeline,
                    "reevaluate": opts.reevaluate,
                    "retry_errors": opts.retry_errors,
                    "force": opts.force,
                    "limit": opts.limit,
                    "scrapers": opts.scrapers,
                    "min_price": opts.min_price,
                    "no_export": opts.no_export,
                },
                "progress": [],
                "result": None,
                "error": None,
            }
        thread = threading.Thread(
            target=self._run_scan_job,
            args=(opts, text),
            daemon=True,
        )
        thread.start()
        return {
            "started": True,
            "market": text_for_state_market if pipeline == "unified" else name,
            "pipeline": pipeline,
        }

    def _run_scan_job(
        self,
        options: ScanOptions | MediaScanOptions | DiscoveryScanOptions,
        input_text: str,
    ) -> None:
        progress_lines: list[str] = []

        def progress(message: str) -> None:
            if self._scan_cancel:
                raise RuntimeError("Scan annullato dall'utente.")
            progress_lines.append(str(message))
            with self._scan_lock:
                self._scan_state["progress"] = list(progress_lines)

        try:
            if isinstance(options, ProductScanOptions):
                result = run_product_scan(
                    self.config,
                    input_text,
                    options,
                    progress=progress,
                    is_cancelled=lambda: self._scan_cancel,
                )
            else:
                if isinstance(options, DiscoveryScanOptions):
                    runner = run_discovery_scan
                elif isinstance(options, MediaScanOptions):
                    runner = run_media_scan
                else:
                    runner = run_scan
                result = runner(
                    self.config,
                    options,
                    input_text,
                    progress=progress,
                    is_cancelled=lambda: self._scan_cancel,
                )
            result.log = progress_lines
            with self._scan_lock:
                self._scan_state["status"] = "completed"
                self._scan_state["finished_at"] = datetime.now(timezone.utc).isoformat()
                self._scan_state["result"] = result
                self._scan_state["progress"] = list(progress_lines)
            if not isinstance(options, ProductScanOptions):
                try:
                    self.export_campione(options.market)
                except Exception:  # l'export non deve far fallire lo scan
                    pass
        except Exception as exc:
            cancelled = "annullato" in str(exc).lower()
            with self._scan_lock:
                self._scan_state["status"] = "cancelled" if cancelled else "failed"
                self._scan_state["finished_at"] = datetime.now(timezone.utc).isoformat()
                self._scan_state["error"] = None if cancelled else str(exc)
                self._scan_state["progress"] = list(progress_lines)

    def cancel_scan(self) -> dict[str, Any]:
        with self._scan_lock:
            if self._scan_state["status"] != "running":
                return {"cancelled": False, "status": self._scan_state["status"]}
            self._scan_cancel = True
            return {"cancelled": True, "status": "cancelling"}

    # ------------------------------------------------------------- harvester
    def harvest_status(self) -> dict[str, Any]:
        with self._harvest_lock:
            state = dict(self._harvest_state)
            state["progress"] = list(self._harvest_state["progress"])
            if state["result"] is not None:
                state["result"] = _jsonable(state["result"])
        return state

    def harvesters(self) -> dict[str, Any]:
        """Cataloghi Medimops disponibili e candidati già scoperti per mercato."""
        catalogs = [
            {
                "key": target.key,
                "name": target.name,
                "category": target.category,
                "market": target.market,
                "min_list_price": (
                    f"{target.min_list_price:.2f}"
                    if target.min_list_price is not None
                    else None
                ),
                "profit_hint": target.profit_hint,
                "search_url": target.search_url,
            }
            for target in CATALOGS
        ]
        markets = []
        for name, settings in sorted(self.config.markets.items()):
            count = 0
            if settings.database.is_file():
                database = MarketDatabase(settings.database, read_only=True)
                count = len(database.harvest_candidates())
            path = self.config.paths.data_dir / "candidates" / name / "medimops.txt"
            markets.append(
                {
                    "market": name,
                    "label": settings.label or name,
                    "harvest_candidates": count,
                    "candidate_file": _file_info(path),
                }
            )
        return {
            "source": "medimops",
            "harvesters": [
                {"key": key, "label": HARVESTER_LABELS[key]}
                for key in HARVESTER_ORDER
            ],
            "catalogs": catalogs,
            "markets": markets,
            "status": self.harvest_status(),
        }

    def sync_candidate_files(self, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """Rigenera i file candidati di tutti i mercati dai rispettivi DB."""
        options = options or {}
        tokens = options.get("catalogs") or None
        if isinstance(tokens, str):
            tokens = [tokens]
        targets = select_catalogs(tokens, include_books=not options.get("skip_books", False))
        markets: list[str] = []
        for target in targets:
            if target.market in self.config.markets and target.market not in markets:
                markets.append(target.market)
        paths = export_candidate_files(self.config, markets or None)
        return {
            "markets": paths,
            "count": len(paths),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def start_harvest(self, options: dict[str, Any]) -> dict[str, Any]:
        target = str(options.get("target") or "medimops").strip().lower()
        target = HARVESTER_ALIASES.get(target, target)
        if target not in HARVESTER_ORDER and target != "all" and target not in NEW_HARVEST_TARGETS:
            raise DashboardError(f"Harvester sconosciuto: {target}.")
        jobs = list(HARVESTER_ORDER) if target == "all" else [target]

        tokens = options.get("catalogs") or None
        if isinstance(tokens, str):
            tokens = [tokens]
        skip_books = bool(options.get("skip_books"))
        targets = (
            select_catalogs(tokens, include_books=not skip_books)
            if "medimops" in jobs
            else []
        )

        limit = int(options.get("limit") or 0)
        batch_size = int(options.get("batch_size") or 100)
        max_pages = int(options.get("max_pages") or 0)
        if limit < 0:
            raise DashboardError("Il limite non può essere negativo.")
        if batch_size < 1 or max_pages < 0:
            raise DashboardError("batch_size e max_pages non sono validi.")
        settings = self.config.integrations.medimops
        if "medimops" in jobs and not settings.enabled:
            raise DashboardError(
                "Integrazione Medimops disabilitata nella configurazione.", status=400
            )

        selected: dict[str, Any] = {
            "target": target,
            "harvesters": jobs,
            "catalogs": [item.key for item in targets],
            "limit": limit,
            "batch_size": batch_size,
            "max_pages": max_pages,
            "skip_books": skip_books,
            "write_files": bool(options.get("write_files", True)),
        }
        with self._harvest_lock:
            if self._harvest_state["status"] == "running":
                raise DashboardError("Un harvester è già in corso.", status=409)
            self._harvest_cancel = False
            self._harvest_state = {
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "catalogs": selected["catalogs"],
                "harvesters": jobs,
                "current": None,
                "options": selected,
                "progress": [],
                "runs": [],
                "result": None,
                "error": None,
            }

        def progress(message: str) -> None:
            if self._harvest_cancel:
                raise RuntimeError("Harvest annullato dall'utente.")
            with self._harvest_lock:
                self._harvest_state["progress"].append(str(message))

        client = None
        harvest_options = None
        if "medimops" in jobs:
            min_delay = options.get("min_delay")
            max_delay = options.get("max_delay")
            client = MedimopsCatalogClient(
                min_delay=settings.min_delay if min_delay is None else float(min_delay),
                max_delay=settings.max_delay if max_delay is None else float(max_delay),
                timeout=settings.timeout,
                retries=settings.retries,
                progress=progress,
            )
            harvest_options = MedimopsHarvestOptions(
                limit=limit,
                batch_size=batch_size,
                max_pages=max_pages,
                write_files=selected["write_files"],
            )
        thread = threading.Thread(
            target=self._run_harvest_jobs,
            args=(jobs, client, targets, harvest_options, progress, selected),
            daemon=True,
        )
        thread.start()
        return {"started": True, **selected}

    @contextlib.contextmanager
    def _harvest_output(self, progress: Callable[[str], None]):
        stream = _HarvestProgressStream(progress, lambda: self._harvest_cancel)
        try:
            with contextlib.redirect_stdout(stream):
                yield
        finally:
            try:
                stream.flush()
            except RuntimeError:
                pass

    def _run_harvest_jobs(
        self,
        jobs: list[str],
        client: MedimopsCatalogClient | None,
        targets: list[Any],
        harvest_options: MedimopsHarvestOptions | None,
        progress: Callable[[str], None],
        options: dict[str, Any],
    ) -> None:
        runs: list[dict[str, Any]] = []
        medimops_result: Any = None
        try:
            for name in jobs:
                if self._harvest_cancel:
                    raise RuntimeError("Harvest annullato dall'utente.")
                label = HARVESTER_LABELS[name]
                with self._harvest_lock:
                    self._harvest_state["current"] = name
                progress(f"[*] Avvio harvester: {label}")
                run: dict[str, Any] = {
                    "harvester": name,
                    "label": label,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "status": "running",
                    "new_items": 0,
                }
                runs.append(run)
                try:
                    if name == "medimops":
                        medimops_result = self._run_medimops_job(
                            client, targets, harvest_options, progress
                        )
                        run["new_items"] = medimops_result.stats.new_items
                        if getattr(medimops_result.stats, "interrupted", False):
                            raise RuntimeError("Harvest annullato dall'utente.")
                    elif name == "vinted":
                        run["new_items"] = self._run_vinted_job(options, progress)
                    elif name in NEW_HARVEST_TARGETS:
                        new_res = self._run_new_harvest_job(name, options, progress)
                        run["new_items"] = int(new_res.get("new_items") or 0)
                        run["files"] = self._new_harvest_files(new_res)
                    else:
                        run["new_items"] = self._run_catalogs_job(options, progress)
                    run["status"] = "completed"
                    progress(f"[v] {label} completato: {run['new_items']} nuovi codici.")
                except Exception as exc:
                    cancelled = self._harvest_cancel or "annullato" in str(exc).lower()
                    run["status"] = "cancelled" if cancelled else "failed"
                    run["error"] = None if cancelled else str(exc)
                    raise
                finally:
                    run["finished_at"] = datetime.now(timezone.utc).isoformat()
                    with self._harvest_lock:
                        self._harvest_state["runs"] = list(runs)
            with self._harvest_lock:
                self._harvest_state["status"] = "completed"
                self._harvest_state["finished_at"] = datetime.now(timezone.utc).isoformat()
                self._harvest_state["current"] = None
                self._harvest_state["result"] = self._harvest_result(
                    options, runs, medimops_result
                )
        except Exception as exc:
            cancelled = self._harvest_cancel or "annullato" in str(exc).lower()
            with self._harvest_lock:
                self._harvest_state["status"] = "cancelled" if cancelled else "failed"
                self._harvest_state["finished_at"] = datetime.now(timezone.utc).isoformat()
                self._harvest_state["current"] = None
                self._harvest_state["runs"] = list(runs)
                self._harvest_state["error"] = None if cancelled else str(exc)

    @staticmethod
    def _harvest_result(
        options: dict[str, Any], runs: list[dict[str, Any]], medimops_result: Any
    ) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "new_items": sum(int(run.get("new_items") or 0) for run in runs),
        }
        markets: Any = {}
        if medimops_result is not None:
            medimops_stats = medimops_result.stats
            for field in (
                "duplicates",
                "skipped_no_code",
                "skipped_filter",
                "skipped_invalid",
                "interrupted",
                "elapsed",
            ):
                stats[field] = getattr(medimops_stats, field, 0)
            markets = medimops_result.markets
        new_files = sorted(
            {
                str(f)
                for r in runs
                for f in (r.get("files") or [])
                if f
            }
        )
        return {
            "target": options["target"],
            "harvesters": runs,
            "stats": stats,
            "markets": markets,
            "new_codes_files": new_files,
        }

    @staticmethod
    def _new_harvest_files(res: dict[str, Any]) -> list[str]:
        paths: list[str] = []
        for key in ("new_codes_file", "batch_codes_file"):
            if res.get(key):
                paths.append(str(res[key]))
        return paths

    def _run_new_harvest_job(
        self,
        name: str,
        options: dict[str, Any],
        progress: Callable[[str], None],
    ) -> dict[str, Any]:
        limit = max(0, int(options.get("limit") or 0))
        max_pages = max(0, int(options.get("max_pages") or 0))
        write_files = bool(options.get("write_files", True))
        if name == "nuove_fonti":
            return run_new_sources_harvest(
                self.config,
                limit_per_source=limit or 200,
                progress=progress,
            )
        kwargs: dict[str, Any] = {"write_files": write_files}
        if max_pages:
            if name == "googlebooks":
                kwargs["max_pages_per_query"] = max_pages
            elif name == "musicbrainz":
                kwargs["max_pages_per_prefix"] = max_pages
            elif name == "ebay":
                kwargs["max_pages_per_target"] = max_pages
            elif name == "medimops_niche":
                kwargs["max_pages"] = max_pages
        # Per eBay consenti override budget getItem dai parametri opzionali UI/API.
        if name == "ebay" and options.get("get_item_budget") is not None:
            kwargs["get_item_budget"] = int(options.get("get_item_budget") or 0)
        return run_product_harvest(
            self.config, name, limit=limit or 150, progress=progress, **kwargs
        )

    def _run_medimops_job(
        self,
        client: MedimopsCatalogClient | None,
        targets: list[Any],
        options: MedimopsHarvestOptions | None,
        progress: Callable[[str], None],
    ) -> Any:
        return run_medimops_harvest(
            self.config, targets, client=client, options=options, progress=progress
        )

    def _run_vinted_job(
        self, options: dict[str, Any], progress: Callable[[str], None]
    ) -> int:
        from dotenv import load_dotenv

        from arbitrage.core.config import PROJECT_ROOT
        from arbitrage.markets.books import harvest_vinted as vinted

        load_dotenv(PROJECT_ROOT / ".env")
        max_pages = int(options.get("max_pages") or vinted.MAX_PAGES_PER_SEARCH)
        progress(
            f"[*] Vinted: modalità ISBN, {max_pages} pagine per ricerca, senza dettagli."
        )
        resolver = None
        try:
            resolver = vinted.TitleIsbnResolver(
                vinted.DEFAULT_TITLE_CACHE, source="auto", delay=1.0, min_score=0.0
            )
            from vinted_scraper import VintedScraper

            with self._harvest_output(progress):
                return vinted.scan_vinted(
                    VintedScraper("https://www.vinted.it"),
                    None,
                    mode="isbn",
                    potentials_path=vinted.DEFAULT_POTENTIALS,
                    item_cache_path=vinted.DEFAULT_ITEM_CACHE,
                    fetch_details=False,
                    title_resolver=resolver,
                    max_pages=max_pages,
                    all_editions=True,
                )
        except KeyboardInterrupt as exc:
            if resolver is not None:
                resolver.save()
            raise RuntimeError("Harvest annullato dall'utente.") from exc
        finally:
            if resolver is not None:
                resolver.close()

    def _run_catalogs_job(
        self, options: dict[str, Any], progress: Callable[[str], None]
    ) -> int:
        from arbitrage.markets.books import harvest_catalogs as catalogs

        limit = int(options.get("limit") or 0) or None
        catalogs.CATALOGS = tuple(catalogs._catalogs_from("tutti"))
        progress(
            f"[*] Cataloghi: {len(catalogs.CATALOGS)} fonti, "
            f"limite {limit if limit is not None else 'nessuno'}."
        )
        for path in (catalogs.CSV_OUTPUT, catalogs.TXT_OUTPUT):
            path.parent.mkdir(parents=True, exist_ok=True)
        before = len(catalogs._read_existing_books())
        with self._harvest_output(progress):
            books = catalogs.build_candidates(limit, resume=True)
            catalogs.export(books)
        # Solo i codici realmente nuovi rispetto a quelli gia' su disco, non tutti.
        return max(0, len(books) - before)

    def cancel_harvest(self) -> dict[str, Any]:
        with self._harvest_lock:
            if self._harvest_state["status"] != "running":
                return {"cancelled": False, "status": self._harvest_state["status"]}
            self._harvest_cancel = True
            return {"cancelled": True, "status": "cancelling"}

    def candidate_directories(self, market: str | None = None) -> list[Path]:
        root = self.config.paths.data_dir
        directories = [root / "candidates"]
        if market in (None, "", "all", "globale"):
            directories.append(root / "estrazione_libri")
            directories.append(root / "legacy" / "estrazione_libri")
            directories.extend(
                root / "candidates" / name
                for name in sorted(set(self.config.markets) | {"general"})
            )
            # Includi anche eventuali sottocartelle reali non mappate nei mercati TOML.
            cand_root = root / "candidates"
            if cand_root.is_dir():
                directories.extend(
                    sorted(p for p in cand_root.iterdir() if p.is_dir())
                )
        else:
            name = self._market_name(market)
            directories.append(root / "candidates" / name)
            if name == "books":
                directories.append(root / "estrazione_libri")
                directories.append(root / "legacy" / "estrazione_libri")
        unique: list[Path] = []
        for path in directories:
            if path.is_dir() and path not in unique:
                unique.append(path)
        return unique

    def candidate_files(self, market: str | None = None) -> dict[str, Any]:
        directories = self.candidate_directories(market)
        items: list[dict[str, Any]] = []
        for directory in directories:
            for path in sorted(directory.iterdir()):
                if not path.is_file():
                    continue
                if path.suffix.lower() not in {".txt", ".csv"}:
                    continue
                if path.name.startswith(".") or path.name.lower().startswith("checkpoint") or path.name.endswith(".tmp"):
                    continue
                rel_key = path.resolve().relative_to(
                    self.config.paths.data_dir.resolve()
                ).as_posix()
                items.append(
                    {
                        "name": path.name,
                        "key": rel_key,
                        "directory": str(directory),
                        "path": str(path),
                        "size_bytes": path.stat().st_size,
                    }
                )
        return {"directories": [str(p) for p in directories], "files": items}

    def read_candidate_file(self, name: str, market: str | None = None) -> str:
        name = (name or "").strip()
        if not name or ".." in name.split("/") or name.startswith("/") or "\\" in name or ":" in name:
            raise DashboardError("Nome file non valido")

        # Risolve SOLO file effettivamente elencati nelle cartelle consentite per
        # quel mercato: nessuna traversal possibile, e gestisce omonimi in cartelle
        # diverse (es. estrazione_libri/isbn_potenziali.txt vs legacy/...).
        candidates = self.candidate_files(market)["files"]
        chosen: dict[str, Any] | None = None
        for item in candidates:
            if item.get("key") == name:
                chosen = item
                break
        if chosen is None and "/" not in name:
            for item in candidates:
                if item["name"] == name:
                    chosen = item
                    break
        if chosen is None:
            raise DashboardError("File candidati non trovato", status=404)

        path = Path(chosen["path"])
        if path.suffix.lower() == ".csv":
            lines: list[str] = []
            with path.open(encoding="utf-8", errors="replace") as handle:
                header = handle.readline().strip().split(",")
                index = 0
                for i, column in enumerate(header):
                    if column.strip().lower() in {"isbn", "isbn13", "isbn10", "ean", "ean13"}:
                        index = i
                        break
                for line in handle:
                    parts = line.strip().split(",")
                    if len(parts) <= index:
                        continue
                    value = parts[index].strip().strip('"')
                    if value:
                        lines.append(value)
            return "\n".join(lines)
        return path.read_text(encoding="utf-8", errors="replace")

    def read_all_candidate_codes(self, market: str | None = None) -> dict[str, Any]:
        """Legge TUTTI i file candidati e restituisce i codici validi deduplicati.

        Usa il pool globale di cartelle candidate (root, sotto-cartelle per mercato,
        ``general``, ``estrazione_libri`` e storico legacy), cosi' "tutti i file"
        significa davvero tutti i file indipendentemente dal mercato selezionato
        nel selettore (che puo' comunque filtrare se passato esplicitamente).
        """
        from arbitrage.core.identifiers import normalize_identifier

        market_key = (market or "all").strip().lower()
        directories = self.candidate_directories(
            "all" if market_key in {"", "all", "global", "globale", "tutti"} else market
        )
        paths: list[Path] = []
        seen_paths: set[str] = set()
        for directory in directories:
            if not directory.is_dir():
                continue
            for path in sorted(directory.iterdir()):
                if not path.is_file() or path.suffix.lower() not in {".txt", ".csv"}:
                    continue
                low = path.name.lower()
                if low.startswith(".") or low.startswith("checkpoint") or path.name.endswith(".tmp"):
                    continue
                resolved = str(path.resolve())
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                paths.append(path)

        codes: list[str] = []
        seen_codes: set[str] = set()
        raw_tokens = 0
        invalid_skipped = 0
        files_read = 0

        def add_raw(raw: object) -> None:
            nonlocal raw_tokens, invalid_skipped
            text = str(raw or "").strip()
            if not text or text.startswith("#") or text.startswith("{"):
                return
            token = text.split("|", maxsplit=1)[0].split(",", maxsplit=1)[0].strip()
            if not token:
                return
            raw_tokens += 1
            norm = normalize_identifier(token)
            if norm is None or norm in seen_codes:
                if norm is None:
                    invalid_skipped += 1
                return
            seen_codes.add(norm)
            codes.append(norm)

        import csv

        for path in paths:
            try:
                if path.suffix.lower() == ".csv":
                    with path.open(encoding="utf-8", errors="replace", newline="") as handle:
                        reader = csv.reader(handle)
                        header = next(reader, None)
                        if header is None:
                            continue
                        files_read += 1
                        header_low = [h.strip().lower().lstrip("\ufeff") for h in header]
                        col = next(
                            (
                                i for i, h in enumerate(header_low)
                                if h in {"isbn13", "isbn", "isbn10", "ean", "ean13", "identifier", "code", "barcode", "gtin"}
                            ),
                            0,
                        )
                        for row in reader:
                            if col < len(row):
                                add_raw(row[col])
                else:
                    files_read += 1
                    with path.open(encoding="utf-8", errors="replace") as handle:
                        for line in handle:
                            add_raw(line)
            except OSError:
                continue

        content = "\n".join(codes) + ("\n" if codes else "")
        return {
            "content": content,
            "count": len(codes),
            "unique_codes": len(codes),
            "files_read": files_read,
            "raw_tokens": raw_tokens,
            "invalid_skipped": invalid_skipped,
        }


__all__ = ["CREDENTIALS", "DashboardError", "DashboardService"]
