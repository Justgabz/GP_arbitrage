"""Repository del registro economico globale.

Le righe sono taggate per mercato, ma il denaro è gestito in un unico database
per poter produrre un conto complessivo senza unire database diversi.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from arbitrage.core.economy import (
    BusinessReport,
    ZERO,
    build_report,
    calculate_sale,
    money,
    safe_ratio,
)
from arbitrage.core.models import Expense, Purchase, Sale
from arbitrage.storage.database import Database
from arbitrage.storage.market import from_cents, to_cents

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS purchases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT NOT NULL,
    purchased_on TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    identifier TEXT,
    marketplace TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
    shipping_cents INTEGER NOT NULL DEFAULT 0 CHECK (shipping_cents >= 0),
    other_cents INTEGER NOT NULL DEFAULT 0 CHECK (other_cents >= 0),
    condition TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_purchases_market ON purchases (market, purchased_on);

CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT NOT NULL,
    sold_on TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    identifier TEXT,
    channel TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
    shipping_charged_cents INTEGER NOT NULL DEFAULT 0 CHECK (shipping_charged_cents >= 0),
    marketplace_fees_cents INTEGER NOT NULL DEFAULT 0 CHECK (marketplace_fees_cents >= 0),
    shipping_cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (shipping_cost_cents >= 0),
    other_cents INTEGER NOT NULL DEFAULT 0 CHECK (other_cents >= 0),
    cost_basis_cents INTEGER CHECK (cost_basis_cents IS NULL OR cost_basis_cents >= 0),
    purchase_id INTEGER REFERENCES purchases(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'paid' CHECK (status IN ('pending', 'paid', 'cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (cost_basis_cents IS NULL OR purchase_id IS NULL)
);

CREATE INDEX IF NOT EXISTS idx_sales_market ON sales (market, sold_on);
CREATE INDEX IF NOT EXISTS idx_sales_purchase ON sales (purchase_id);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT,
    spent_on TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'generale',
    description TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_expenses_market ON expenses (market, spent_on);
"""

SCHEMA_VERSION = "1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _date(value: date) -> str:
    return value.isoformat()


def _optional_date(value: str) -> date:
    return date.fromisoformat(value)


class BusinessDatabase:
    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        self.db = Database(path, read_only=read_only)

    @property
    def path(self) -> Path:
        return self.db.path

    def initialize(self) -> "BusinessDatabase":
        with self.db.transaction() as connection:
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('version', ?)",
                (SCHEMA_VERSION,),
            )
        return self

    def add_purchase(self, purchase: Purchase) -> int:
        return self.db.execute(
            """
            INSERT INTO purchases (
                market, purchased_on, title, identifier, marketplace, quantity,
                unit_cost_cents, shipping_cents, other_cents, condition, notes,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                purchase.market,
                _date(purchase.purchased_on),
                purchase.title,
                purchase.identifier,
                purchase.marketplace,
                purchase.quantity,
                to_cents(purchase.unit_cost),
                to_cents(purchase.shipping_cost),
                to_cents(purchase.other_cost),
                purchase.condition,
                purchase.notes,
                _now(),
            ),
        )

    def add_sale(self, sale: Sale) -> int:
        if sale.purchase_id is not None:
            purchase = self.get_purchase(sale.purchase_id)
            if purchase is None:
                raise ValueError(f"Acquisto {sale.purchase_id} non trovato")
            if purchase.market != sale.market:
                raise ValueError("Acquisto e vendita appartengono a mercati diversi")
            already_sold = self.sold_quantity(sale.purchase_id)
            if sale.status != "cancelled" and already_sold + sale.quantity > purchase.quantity:
                raise ValueError(
                    f"La quantità venduta complessiva ({already_sold + sale.quantity}) "
                    f"supera quella acquistata ({purchase.quantity})"
                )
            if sale.status == "cancelled" and sale.quantity > purchase.quantity:
                raise ValueError(
                    f"La quantità della singola vendita ({sale.quantity}) "
                    f"supera quella acquistata ({purchase.quantity})"
                )
        return self.db.execute(
            """
            INSERT INTO sales (
                market, sold_on, title, identifier, channel, quantity,
                gross_cents, shipping_charged_cents, marketplace_fees_cents,
                shipping_cost_cents, other_cents, cost_basis_cents,
                purchase_id, status, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sale.market,
                _date(sale.sold_on),
                sale.title,
                sale.identifier,
                sale.channel,
                sale.quantity,
                to_cents(sale.gross_amount),
                to_cents(sale.shipping_charged),
                to_cents(sale.marketplace_fees),
                to_cents(sale.shipping_cost),
                to_cents(sale.other_cost),
                to_cents(sale.cost_basis),
                sale.purchase_id,
                sale.status,
                sale.notes,
                _now(),
            ),
        )

    def add_expense(self, expense: Expense) -> int:
        return self.db.execute(
            """
            INSERT INTO expenses (
                market, spent_on, category, description, amount_cents, notes,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                expense.market,
                _date(expense.spent_on),
                expense.category,
                expense.description,
                to_cents(expense.amount),
                expense.notes,
                _now(),
            ),
        )

    def get_purchase(self, purchase_id: int) -> Purchase | None:
        row = self.db.query_one("SELECT * FROM purchases WHERE id = ?", (purchase_id,))
        return None if row is None else self._purchase_from_row(row)

    def get_sale(self, sale_id: int) -> Sale | None:
        row = self.db.query_one("SELECT * FROM sales WHERE id = ?", (sale_id,))
        return None if row is None else self._sale_from_row(row)

    def purchases(self, market: str | None = None) -> list[tuple[int, Purchase]]:
        if market:
            rows = self.db.query(
                "SELECT * FROM purchases WHERE market = ? ORDER BY purchased_on DESC, id DESC",
                (market,),
            )
        else:
            rows = self.db.query(
                "SELECT * FROM purchases ORDER BY purchased_on DESC, id DESC"
            )
        return [(int(row["id"]), self._purchase_from_row(row)) for row in rows]

    def sales(self, market: str | None = None) -> list[tuple[int, Sale]]:
        if market:
            rows = self.db.query(
                "SELECT * FROM sales WHERE market = ? ORDER BY sold_on DESC, id DESC",
                (market,),
            )
        else:
            rows = self.db.query("SELECT * FROM sales ORDER BY sold_on DESC, id DESC")
        return [(int(row["id"]), self._sale_from_row(row)) for row in rows]

    def expenses(self, market: str | None = None) -> list[tuple[int, Expense]]:
        if market:
            rows = self.db.query(
                """
                SELECT * FROM expenses
                WHERE market = ? OR market IS NULL
                ORDER BY spent_on DESC, id DESC
                """,
                (market,),
            )
        else:
            rows = self.db.query("SELECT * FROM expenses ORDER BY spent_on DESC, id DESC")
        return [(int(row["id"]), self._expense_from_row(row)) for row in rows]

    def report(self, market: str | None = None, channel: str | None = None) -> BusinessReport:
        sales_rows = self.sales(market)
        purchases_by_id = {
            int(row["id"]): self._purchase_from_row(row)
            for row in (
                self.db.query("SELECT * FROM purchases")
                if not market
                else self.db.query("SELECT * FROM purchases WHERE market = ?", (market,))
            )
        }
        sale_items: list[tuple[int | None, Sale, Purchase | None]] = []
        for sale_id, sale in sales_rows:
            if channel is not None and sale.channel != channel:
                continue
            purchase = (
                purchases_by_id.get(sale.purchase_id)
                if sale.purchase_id is not None
                else None
            )
            if sale.purchase_id is not None and purchase is None:
                raise ValueError(
                    f"Vendita {sale_id}: acquisto {sale.purchase_id} non trovato"
                )
            sale_items.append((sale_id, sale, purchase))
        expense_items = [expense for _, expense in self.expenses(market)]
        return build_report(sale_items, expense_items)

    def sold_quantity(self, purchase_id: int) -> int:
        """Quantità già venduta, escludendo le vendite annullate."""
        value = self.db.scalar(
            """
            SELECT COALESCE(SUM(quantity), 0)
            FROM sales
            WHERE purchase_id = ? AND status <> 'cancelled'
            """,
            (purchase_id,),
        )
        return int(value or 0)

    def monthly_series(self, market: str | None = None) -> list[dict[str, Any]]:
        """Serie mensile per la dashboard, con le stesse formule del report."""
        purchases_by_id = {purchase_id: purchase for purchase_id, purchase in self.purchases()}
        buckets: dict[str, dict[str, Any]] = {}

        def bucket(month: str) -> dict[str, Any]:
            return buckets.setdefault(
                month,
                {
                    "month": month,
                    "sales_count": 0,
                    "units_sold": 0,
                    "gross_receipts": ZERO,
                    "net_receipts": ZERO,
                    "cost_of_goods": ZERO,
                    "margin": ZERO,
                    "operating_expenses": ZERO,
                    "net_profit": ZERO,
                    "roi": None,
                    "purchases_count": 0,
                    "units_purchased": 0,
                    "purchase_cost": ZERO,
                },
            )

        for _, purchase in self.purchases(market):
            month = bucket(purchase.purchased_on.strftime("%Y-%m"))
            month["purchases_count"] += 1
            month["units_purchased"] += purchase.quantity
            month["purchase_cost"] = money(
                Decimal(month["purchase_cost"]) + purchase.total_cost
            )

        for sale_id, sale in self.sales(market):
            if sale.status == "cancelled":
                continue
            purchase = (
                purchases_by_id.get(sale.purchase_id)
                if sale.purchase_id is not None
                else None
            )
            if sale.purchase_id is not None and purchase is None:
                raise ValueError(
                    f"Vendita {sale_id}: acquisto {sale.purchase_id} non trovato"
                )
            economics = calculate_sale(sale, purchase=purchase, sale_id=sale_id)
            month = bucket(sale.sold_on.strftime("%Y-%m"))
            month["sales_count"] += 1
            month["units_sold"] += sale.quantity
            month["gross_receipts"] = money(
                Decimal(month["gross_receipts"]) + economics.gross_receipts
            )
            month["net_receipts"] = money(
                Decimal(month["net_receipts"]) + economics.net_receipts
            )
            month["cost_of_goods"] = money(
                Decimal(month["cost_of_goods"]) + economics.cost_of_goods
            )
            month["margin"] = money(
                Decimal(month["margin"])
                + economics.net_receipts
                - economics.cost_of_goods
            )

        for _, expense in self.expenses(market):
            month = bucket(expense.spent_on.strftime("%Y-%m"))
            month["operating_expenses"] = money(
                Decimal(month["operating_expenses"]) + expense.amount
            )

        for values in buckets.values():
            values["net_profit"] = money(
                Decimal(values["margin"]) - Decimal(values["operating_expenses"])
            )
            values["roi"] = safe_ratio(
                Decimal(values["net_profit"]),
                Decimal(values["cost_of_goods"]) + Decimal(values["operating_expenses"]),
            )
        return [buckets[key] for key in sorted(buckets)]

    def activity(self) -> dict[str, Any]:
        channels = [
            str(row["channel"])
            for row in self.db.query(
                "SELECT DISTINCT channel FROM sales ORDER BY channel COLLATE NOCASE"
            )
        ]
        markets: set[str] = set()
        for table in ("purchases", "sales"):
            markets.update(
                str(row["market"])
                for row in self.db.query(f"SELECT DISTINCT market FROM {table} WHERE market <> ''")
            )
        markets.update(
            str(row["market"])
            for row in self.db.query(
                "SELECT DISTINCT market FROM expenses WHERE market IS NOT NULL AND market <> ''"
            )
        )
        return {
            "last_purchase_on": self.db.scalar("SELECT MAX(purchased_on) FROM purchases"),
            "last_sale_on": self.db.scalar("SELECT MAX(sold_on) FROM sales"),
            "last_expense_on": self.db.scalar("SELECT MAX(spent_on) FROM expenses"),
            "channels": channels,
            "markets": sorted(markets),
        }

    def summary(self) -> dict[str, Any]:
        def count(table: str) -> int:
            return int(self.db.scalar(f"SELECT COUNT(*) FROM {table}") or 0)

        report = self.report()
        return {
            "purchases": count("purchases"),
            "sales": count("sales"),
            "expenses": count("expenses"),
            "gross_receipts": f"{report.gross_receipts:.2f}",
            "net_receipts": f"{report.net_receipts:.2f}",
            "cost_of_goods": f"{report.cost_of_goods:.2f}",
            "margin": f"{report.margin:.2f}",
            "operating_expenses": f"{report.operating_expenses:.2f}",
            "net_profit": f"{report.net_profit:.2f}",
            "roi": None if report.roi is None else f"{report.roi:.4f}",
            "uncosted_sales": report.uncosted_sales,
        }

    @staticmethod
    def _purchase_from_row(row: Any) -> Purchase:
        return Purchase(
            market=row["market"],
            purchased_on=_optional_date(row["purchased_on"]),
            title=row["title"],
            identifier=row["identifier"],
            marketplace=row["marketplace"],
            quantity=row["quantity"],
            unit_cost=from_cents(row["unit_cost_cents"]) or Decimal("0"),
            shipping_cost=from_cents(row["shipping_cents"]) or Decimal("0"),
            other_cost=from_cents(row["other_cents"]) or Decimal("0"),
            condition=row["condition"],
            notes=row["notes"],
        )

    @staticmethod
    def _sale_from_row(row: Any) -> Sale:
        return Sale(
            market=row["market"],
            sold_on=_optional_date(row["sold_on"]),
            title=row["title"],
            identifier=row["identifier"],
            channel=row["channel"],
            quantity=row["quantity"],
            gross_amount=from_cents(row["gross_cents"]) or Decimal("0"),
            shipping_charged=from_cents(row["shipping_charged_cents"]) or Decimal("0"),
            marketplace_fees=from_cents(row["marketplace_fees_cents"]) or Decimal("0"),
            shipping_cost=from_cents(row["shipping_cost_cents"]) or Decimal("0"),
            other_cost=from_cents(row["other_cents"]) or Decimal("0"),
            cost_basis=from_cents(row["cost_basis_cents"]),
            purchase_id=row["purchase_id"],
            status=row["status"],
            notes=row["notes"],
        )

    @staticmethod
    def _expense_from_row(row: Any) -> Expense:
        return Expense(
            market=row["market"],
            spent_on=_optional_date(row["spent_on"]),
            category=row["category"],
            description=row["description"],
            amount=from_cents(row["amount_cents"]) or Decimal("0"),
            notes=row["notes"],
        )
