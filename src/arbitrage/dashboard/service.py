"""Servizio locale della dashboard.

La dashboard è un livello di sola lettura sopra i repository: apre i database
esistenti in modalità ``read_only`` e non crea file guardando una schermata.
Le uniche azioni che scrivono sono esplicite: export, backup e scan.
"""

from __future__ import annotations

import os
import threading
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from arbitrage.core.config import Config
from arbitrage.core.economy import build_report, calculate_sale, report_to_dict
from arbitrage.markets.books.export import export_market
from arbitrage.markets.books.scan_runner import ScanOptions, run_scan
from arbitrage.markets.media.scan_runner import MediaScanOptions, run_media_scan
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

        result.update(
            {
                "records": records[:parsed_limit],
                "total": len(records),
                "marketplaces": marketplaces,
                "limit": parsed_limit,
            }
        )
        return result

    def valuations(
        self,
        market: str | None = None,
        *,
        status: str | None = None,
        limit: str | int | None = None,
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

        records = sorted(records, key=sort_key, reverse=True)
        result.update(
            {
                "records": records[:parsed_limit],
                "total": len(records),
                "statuses": statuses,
                "limit": parsed_limit,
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

    # -------------------------------------------------------------------- scan
    def scan_status(self) -> dict[str, Any]:
        with self._scan_lock:
            state = dict(self._scan_state)
            state["progress"] = list(self._scan_state["progress"])
            if state["result"] is not None:
                state["result"] = _jsonable(state["result"])
        return state

    def start_scan(self, market: str | None, input_text: str, options: dict[str, Any]) -> dict[str, Any]:
        name = self._market_name(market)
        settings = self.config.market(name)
        text = (input_text or "").strip()
        if not text:
            raise DashboardError("Inserisci almeno un ISBN o EAN.")
        with self._scan_lock:
            if self._scan_state["status"] == "running":
                raise DashboardError("Uno scan è già in corso.", status=409)
            self._scan_cancel = False
            values = {
                "market": name,
                "reevaluate": bool(options.get("reevaluate")),
                "retry_errors": bool(options.get("retry_errors")),
                "force": bool(options.get("force")),
                "limit": int(options.get("limit") or 200),
                "scrapers": options.get("scrapers") or None,
                "min_price": options.get("min_price") or None,
                "no_export": bool(options.get("no_export")),
                "export_dir": options.get("export_dir") or None,
            }
            if settings.pipeline == "media":
                opts: ScanOptions | MediaScanOptions = MediaScanOptions(**values)
            else:
                opts = ScanOptions(**values)
            self._scan_state = {
                "status": "running",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "market": name,
                "pipeline": settings.pipeline,
                "options": {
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
        return {"started": True, "market": name, "pipeline": settings.pipeline}

    def _run_scan_job(
        self, options: ScanOptions | MediaScanOptions, input_text: str
    ) -> None:
        progress_lines: list[str] = []

        def progress(message: str) -> None:
            if self._scan_cancel:
                raise RuntimeError("Scan annullato dall'utente.")
            progress_lines.append(str(message))
            with self._scan_lock:
                self._scan_state["progress"] = list(progress_lines)

        try:
            runner = run_media_scan if isinstance(options, MediaScanOptions) else run_scan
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

    def candidate_directories(self, market: str | None = None) -> list[Path]:
        root = self.config.paths.data_dir
        directories = [root / "candidates"]
        if market in (None, "", "all", "globale"):
            directories.append(root / "legacy" / "estrazione_libri")
            directories.extend(
                root / "candidates" / name
                for name, settings in sorted(self.config.markets.items())
                if settings.pipeline == "media"
            )
        else:
            name = self._market_name(market)
            settings = self._market_settings(name)
            if settings.pipeline == "books":
                directories.append(root / "legacy" / "estrazione_libri")
            else:
                directories.append(root / "candidates" / name)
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
                if path.name.startswith("."):
                    continue
                items.append(
                    {
                        "name": path.name,
                        "directory": str(directory),
                        "path": str(path),
                        "size_bytes": path.stat().st_size,
                    }
                )
        return {"directories": [str(p) for p in directories], "files": items}

    def read_candidate_file(self, name: str, market: str | None = None) -> str:
        name = (name or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name:
            raise DashboardError("Nome file non valido")
        for directory in self.candidate_directories(market):
            path = directory / name
            if path.is_file():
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
        raise DashboardError("File candidati non trovato", status=404)


__all__ = ["CREDENTIALS", "DashboardError", "DashboardService"]
