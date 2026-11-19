"""Selezione dei registri economici e aggregazioni globali in sola lettura.

In modalità isolata ogni mercato ha un proprio ``BusinessDatabase``. Le vendite
sono riconciliate soltanto con acquisti dello stesso file: gli ID numerici non
sono globali e non devono mai essere risolti in un altro mercato.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

from arbitrage.core.config import Config
from arbitrage.core.economy import BusinessReport, build_report, safe_ratio
from arbitrage.core.models import Expense, Purchase, Sale
from arbitrage.storage.business import BusinessDatabase


class BusinessRegistry:
    """Catalogo dei registri economici configurati, compatibile col vecchio globale."""

    def __init__(self, config: Config, *, read_only: bool = False) -> None:
        self.config = config
        self.read_only = read_only

    def path(self, market: str | None = None) -> Path:
        return self.config.business_database(market)

    def database(
        self, market: str | None = None, *, required: bool = True
    ) -> BusinessDatabase | None:
        path = self.path(market)
        if self.read_only and not path.is_file():
            if required:
                raise FileNotFoundError(f"Il database economico non esiste: {path}")
            return None
        database = BusinessDatabase(path, read_only=self.read_only)
        return database if self.read_only else database.initialize()

    def entries(self) -> Iterator[tuple[str | None, BusinessDatabase]]:
        """Restituisce soltanto i database esistenti in modalità read-only."""
        if self.config.uses_isolated_business:
            for name in sorted(self.config.markets):
                database = self.database(name, required=False)
                if database is not None:
                    yield name, database
            return
        database = self.database(required=False)
        if database is not None:
            yield None, database

    @staticmethod
    def sale_items(
        database: BusinessDatabase, market: str | None
    ) -> list[tuple[int | None, Sale, Purchase | None]]:
        purchases = {purchase_id: purchase for purchase_id, purchase in database.purchases(market)}
        items: list[tuple[int | None, Sale, Purchase | None]] = []
        for sale_id, sale in database.sales(market):
            purchase = purchases.get(sale.purchase_id) if sale.purchase_id is not None else None
            if sale.purchase_id is not None and purchase is None:
                raise ValueError(
                    f"Vendita {sale_id}: acquisto {sale.purchase_id} non trovato nello stesso registro"
                )
            items.append((sale_id, sale, purchase))
        return items

    def report(self, market: str | None = None) -> BusinessReport:
        if not self.config.uses_isolated_business or market is not None:
            database = self.database(market)
            assert database is not None
            return database.report(market)

        sale_items: list[tuple[int | None, Sale, Purchase | None]] = []
        expenses: list[Expense] = []
        for name, database in self.entries():
            sale_items.extend(self.sale_items(database, name))
            expenses.extend(expense for _, expense in database.expenses(name))
        return build_report(sale_items, expenses)

    def monthly_series(self, market: str | None = None) -> list[dict[str, Any]]:
        if not self.config.uses_isolated_business or market is not None:
            database = self.database(market)
            assert database is not None
            return database.monthly_series(market)

        buckets: dict[str, dict[str, Any]] = {}
        count_keys = {"sales_count", "units_sold", "purchases_count", "units_purchased"}
        for _, database in self.entries():
            for values in database.monthly_series():
                month = values["month"]
                if month not in buckets:
                    buckets[month] = dict(values)
                    continue
                target = buckets[month]
                for key, value in values.items():
                    if key in {"month", "roi"}:
                        continue
                    if key in count_keys:
                        target[key] = int(target[key]) + int(value)
                    else:
                        target[key] = Decimal(str(target[key])) + Decimal(str(value))
        for values in buckets.values():
            values["net_profit"] = Decimal(values["margin"]) - Decimal(values["operating_expenses"])
            values["roi"] = safe_ratio(
                Decimal(values["net_profit"]),
                Decimal(values["cost_of_goods"]) + Decimal(values["operating_expenses"]),
            )
        return [buckets[key] for key in sorted(buckets)]

    def summary(self, market: str | None = None) -> dict[str, Any]:
        counts = {"purchases": 0, "sales": 0, "expenses": 0}
        if not self.config.uses_isolated_business or market is not None:
            database = self.database(market)
            assert database is not None
            return database.summary()
        for name, database in self.entries():
            for table in counts:
                counts[table] += len(getattr(database, table)(name))
        report = self.report()
        return {
            **counts,
            "gross_receipts": f"{report.gross_receipts:.2f}",
            "net_receipts": f"{report.net_receipts:.2f}",
            "cost_of_goods": f"{report.cost_of_goods:.2f}",
            "margin": f"{report.margin:.2f}",
            "operating_expenses": f"{report.operating_expenses:.2f}",
            "net_profit": f"{report.net_profit:.2f}",
            "roi": None if report.roi is None else f"{report.roi:.4f}",
            "uncosted_sales": report.uncosted_sales,
        }

    def activity(self) -> dict[str, Any]:
        combined: dict[str, Any] = {
            "last_purchase_on": None,
            "last_sale_on": None,
            "last_expense_on": None,
            "channels": set(),
            "markets": set(),
        }
        for _, database in self.entries():
            activity = database.activity()
            for key in ("last_purchase_on", "last_sale_on", "last_expense_on"):
                value = activity[key]
                if value and (combined[key] is None or value > combined[key]):
                    combined[key] = value
            combined["channels"].update(activity["channels"])
            combined["markets"].update(activity["markets"])
        combined["channels"] = sorted(combined["channels"])
        combined["markets"] = sorted(combined["markets"])
        return combined

    def database_files(self) -> list[dict[str, Any]]:
        if self.config.uses_isolated_business:
            return [
                {"market": name, "path": self.config.business_database(name)}
                for name in sorted(self.config.markets)
            ]
        return [{"market": None, "path": self.config.business.database}]


__all__ = ["BusinessRegistry"]
