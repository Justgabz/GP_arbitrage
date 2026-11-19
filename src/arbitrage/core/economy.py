"""Calcoli economici puri: nessun database e nessuna rete.

Definizioni usate in tutto il progetto:

- incasso lordo: prezzo di vendita + spedizione addebitata all'acquirente;
- incasso netto: incasso lordo - commissioni - spedizione pagata - altre spese;
- costo del venduto (COGS): quota del costo d'acquisto attribuita alla vendita;
- margine commerciale: incasso netto - COGS;
- utile netto: margine commerciale - spese operative;
- ROI: utile netto / (COGS + spese operative).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

from arbitrage.core.models import Expense, Purchase, Sale

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def allocate_cost(purchase: Purchase, sale_quantity: int) -> Decimal:
    """Attribuisce al venduto la quota di costo sbarcato dell'acquisto."""
    if sale_quantity < 1:
        raise ValueError("La quantità venduta deve essere almeno 1")
    if sale_quantity > purchase.quantity:
        raise ValueError("La quantità venduta supera quella acquistata")
    return money(purchase.unit_landed_cost * sale_quantity)


def safe_ratio(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    if denominator == 0:
        return None
    return (numerator / denominator).quantize(Decimal("0.0001"))


@dataclass(frozen=True)
class SaleEconomics:
    sale_id: int | None
    market: str
    gross_receipts: Decimal
    net_receipts: Decimal
    cost_of_goods: Decimal
    profit: Decimal
    cost_known: bool
    status: str

    @property
    def margin_percent(self) -> Decimal | None:
        return safe_ratio(self.profit, self.net_receipts)


@dataclass
class BusinessReport:
    sales_count: int = 0
    cancelled_sales: int = 0
    uncosted_sales: int = 0
    gross_receipts: Decimal = ZERO
    net_receipts: Decimal = ZERO
    pending_receipts: Decimal = ZERO
    cost_of_goods: Decimal = ZERO
    margin: Decimal = ZERO
    operating_expenses: Decimal = ZERO
    net_profit: Decimal = ZERO
    known_profit: Decimal = ZERO
    roi: Decimal | None = None
    by_market: dict[str, dict[str, Decimal | int]] = field(default_factory=dict)
    by_channel: dict[str, dict[str, Decimal | int]] = field(default_factory=dict)

    @property
    def margin_percent(self) -> Decimal | None:
        return safe_ratio(self.margin, self.net_receipts)


def calculate_sale(
    sale: Sale,
    *,
    purchase: Purchase | None = None,
    sale_id: int | None = None,
) -> SaleEconomics:
    if sale.purchase_id is not None and purchase is None:
        raise ValueError(f"Acquisto {sale.purchase_id} non trovato per la vendita")
    if purchase is not None and purchase.market != sale.market:
        raise ValueError("Acquisto e vendita appartengono a mercati diversi")
    cost_known = purchase is not None or sale.cost_basis is not None
    if purchase is not None:
        cost = allocate_cost(purchase, sale.quantity)
    elif sale.cost_basis is not None:
        cost = money(sale.cost_basis)
    else:
        cost = ZERO
    net = money(sale.net_receipts)
    profit = money(net - cost)
    return SaleEconomics(
        sale_id=sale_id,
        market=sale.market,
        gross_receipts=money(sale.gross_receipts),
        net_receipts=net,
        cost_of_goods=cost,
        profit=profit if cost_known else ZERO,
        cost_known=cost_known,
        status=sale.status,
    )


def build_report(
    sales: Iterable[tuple[int | None, Sale, Purchase | None]],
    expenses: Iterable[Expense] = (),
) -> BusinessReport:
    report = BusinessReport()
    for sale_id, sale, purchase in sales:
        if sale.status == "cancelled":
            report.cancelled_sales += 1
            continue
        economics = calculate_sale(sale, purchase=purchase, sale_id=sale_id)
        report.sales_count += 1
        report.gross_receipts += economics.gross_receipts
        report.net_receipts += economics.net_receipts
        report.cost_of_goods += economics.cost_of_goods
        report.margin += economics.net_receipts - economics.cost_of_goods
        if sale.status == "pending":
            report.pending_receipts += economics.net_receipts
        if economics.cost_known:
            report.known_profit += economics.profit
        else:
            report.uncosted_sales += 1

        market = report.by_market.setdefault(
            sale.market,
            {
                "sales": 0,
                "gross_receipts": ZERO,
                "net_receipts": ZERO,
                "cost_of_goods": ZERO,
                "margin": ZERO,
                "profit": ZERO,
            },
        )
        market["sales"] = int(market["sales"]) + 1
        for key, value in (
            ("gross_receipts", economics.gross_receipts),
            ("net_receipts", economics.net_receipts),
            ("cost_of_goods", economics.cost_of_goods),
            ("margin", economics.net_receipts - economics.cost_of_goods),
            ("profit", economics.profit if economics.cost_known else ZERO),
        ):
            market[key] = money(Decimal(market[key]) + value)  # type: ignore[arg-type]

        channel_key = sale.channel or "(non indicato)"
        channel = report.by_channel.setdefault(
            channel_key,
            {"sales": 0, "net_receipts": ZERO, "profit": ZERO},
        )
        channel["sales"] = int(channel["sales"]) + 1
        channel["net_receipts"] = money(
            Decimal(channel["net_receipts"]) + economics.net_receipts
        )
        channel["profit"] = money(
            Decimal(channel["profit"])
            + (economics.profit if economics.cost_known else ZERO)
        )

    for expense in expenses:
        report.operating_expenses += money(expense.amount)
    report.net_profit = money(report.margin - report.operating_expenses)
    invested = report.cost_of_goods + report.operating_expenses
    report.roi = safe_ratio(report.net_profit, invested)
    for values in report.by_market.values():
        for key in ("gross_receipts", "net_receipts", "cost_of_goods", "margin", "profit"):
            values[key] = money(Decimal(values[key]))
    for values in report.by_channel.values():
        for key in ("net_receipts", "profit"):
            values[key] = money(Decimal(values[key]))
    return report


def report_to_dict(report: BusinessReport) -> dict[str, object]:
    def text(value: Decimal | None) -> str | None:
        return None if value is None else f"{money(value):.2f}"

    def rate(value: Decimal | None) -> str | None:
        return None if value is None else f"{value.quantize(Decimal('0.0001'))}"

    return {
        "sales_count": report.sales_count,
        "cancelled_sales": report.cancelled_sales,
        "uncosted_sales": report.uncosted_sales,
        "gross_receipts": text(report.gross_receipts),
        "net_receipts": text(report.net_receipts),
        "pending_receipts": text(report.pending_receipts),
        "cost_of_goods": text(report.cost_of_goods),
        "margin": text(report.margin),
        "operating_expenses": text(report.operating_expenses),
        "net_profit": text(report.net_profit),
        "known_profit": text(report.known_profit),
        "roi": rate(report.roi),
        "margin_percent": rate(report.margin_percent),
        "by_market": {
            market: {
                key: (str(value) if key == "sales" else text(Decimal(value)))  # type: ignore[arg-type]
                for key, value in values.items()
            }
            for market, values in sorted(report.by_market.items())
        },
        "by_channel": {
            channel: {
                key: (str(value) if key == "sales" else text(Decimal(value)))  # type: ignore[arg-type]
                for key, value in values.items()
            }
            for channel, values in sorted(report.by_channel.items())
        },
    }
