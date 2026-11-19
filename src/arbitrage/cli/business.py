"""Comandi ``arbitrage business``: acquisti, vendite, spese e report."""

from __future__ import annotations

import argparse
from decimal import Decimal

from arbitrage.cli.common import (
    business_database,
    parse_date,
    parse_money,
    print_json,
    project_config,
)
from arbitrage.core.economy import report_to_dict
from arbitrage.core.models import Expense, Purchase, Sale
from arbitrage.storage.business_registry import BusinessRegistry


def register(subparsers: argparse._SubParsersAction) -> None:
    business = subparsers.add_parser(
        "business", help="Registro economico: acquisti, vendite, spese e report"
    )
    business_subparsers = business.add_subparsers(dest="business_command", required=True)

    purchase = business_subparsers.add_parser("purchase", help="Registra un acquisto")
    purchase.add_argument("--date", help="Data acquisto AAAA-MM-GG (default: oggi)")
    purchase.add_argument("--title", default="")
    purchase.add_argument("--identifier", help="ISBN/EAN")
    purchase.add_argument("--marketplace", default="")
    purchase.add_argument("--market", default="books")
    purchase.add_argument("--quantity", type=int, default=1)
    purchase.add_argument("--unit-cost", required=True, help="Costo unitario in EUR")
    purchase.add_argument("--shipping", default="0", help="Spedizione pagata in EUR")
    purchase.add_argument("--other", default="0", help="Altre spese in EUR")
    purchase.add_argument("--condition", default="")
    purchase.add_argument("--notes", default="")
    purchase.set_defaults(handler=_purchase)

    sale = business_subparsers.add_parser("sale", help="Registra una vendita")
    sale.add_argument("--date", help="Data vendita AAAA-MM-GG (default: oggi)")
    sale.add_argument("--title", default="")
    sale.add_argument("--identifier", help="ISBN/EAN")
    sale.add_argument("--channel", default="")
    sale.add_argument("--market", default="books")
    sale.add_argument("--quantity", type=int, default=1)
    sale.add_argument("--gross", required=True, help="Prezzo di vendita in EUR")
    sale.add_argument("--shipping-charged", default="0", help="Spedizione addebitata")
    sale.add_argument("--fees", default="0", help="Commissioni marketplace")
    sale.add_argument("--shipping", default="0", help="Spedizione pagata")
    sale.add_argument("--other", default="0", help="Altre spese")
    sale.add_argument("--cost-basis", help="Costo del venduto, se non collegato a un acquisto")
    sale.add_argument("--purchase-id", type=int, help="ID acquisto collegato")
    sale.add_argument(
        "--status", choices=["pending", "paid", "cancelled"], default="paid"
    )
    sale.add_argument("--notes", default="")
    sale.set_defaults(handler=_sale)

    expense = business_subparsers.add_parser("expense", help="Registra una spesa")
    expense.add_argument("--date", help="Data spesa AAAA-MM-GG (default: oggi)")
    expense.add_argument("--category", default="generale")
    expense.add_argument("--description", default="")
    expense.add_argument("--amount", required=True, help="Importo in EUR")
    expense.add_argument(
        "--market", help="Mercato della spesa; se omesso è una spesa globale"
    )
    expense.add_argument("--notes", default="")
    expense.set_defaults(handler=_expense)

    report = business_subparsers.add_parser("report", help="Calcola incassi, margini e ROI")
    report.add_argument("--market", help="Filtra per mercato; se omesso è globale")
    report.add_argument("--json", action="store_true", help="Stampa JSON")
    report.set_defaults(handler=_report)


def _purchase(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    config.market(args.market)
    database = business_database(config, args.market)
    purchase = Purchase(
        market=args.market,
        purchased_on=parse_date(args.date),
        title=args.title,
        identifier=args.identifier,
        marketplace=args.marketplace,
        quantity=args.quantity,
        unit_cost=parse_money(args.unit_cost, name="--unit-cost"),
        shipping_cost=parse_money(args.shipping, name="--shipping"),
        other_cost=parse_money(args.other, name="--other"),
        condition=args.condition,
        notes=args.notes,
    )
    purchase_id = database.add_purchase(purchase)
    print_json(
        {
            "purchase_id": purchase_id,
            "market": purchase.market,
            "total_cost": f"{purchase.total_cost:.2f}",
            "unit_landed_cost": f"{purchase.unit_landed_cost:.2f}",
        }
    )
    return 0


def _sale(args: argparse.Namespace) -> int:
    if args.quantity < 1:
        raise ValueError("--quantity deve essere almeno 1")
    config = project_config(args.config)
    config.market(args.market)
    database = business_database(config, args.market)
    sale = Sale(
        market=args.market,
        sold_on=parse_date(args.date),
        title=args.title,
        identifier=args.identifier,
        channel=args.channel,
        quantity=args.quantity,
        gross_amount=parse_money(args.gross, name="--gross"),
        shipping_charged=parse_money(args.shipping_charged, name="--shipping-charged"),
        marketplace_fees=parse_money(args.fees, name="--fees"),
        shipping_cost=parse_money(args.shipping, name="--shipping"),
        other_cost=parse_money(args.other, name="--other"),
        cost_basis=(
            parse_money(args.cost_basis, name="--cost-basis")
            if args.cost_basis is not None
            else None
        ),
        purchase_id=args.purchase_id,
        status=args.status,
        notes=args.notes,
    )
    sale_id = database.add_sale(sale)
    print_json(
        {
            "sale_id": sale_id,
            "market": sale.market,
            "gross_receipts": f"{sale.gross_receipts:.2f}",
            "sale_costs": f"{sale.sale_costs:.2f}",
            "net_receipts": f"{sale.net_receipts:.2f}",
        }
    )
    return 0


def _expense(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    if args.market:
        config.market(args.market)
    market = args.market
    if config.uses_isolated_business:
        # Non esistono più spese distribuite implicitamente su tutti i mercati.
        market = market or config.general.default_market
    database = business_database(config, market)
    expense = Expense(
        market=market,
        spent_on=parse_date(args.date),
        category=args.category,
        description=args.description,
        amount=parse_money(args.amount, name="--amount"),
        notes=args.notes,
    )
    expense_id = database.add_expense(expense)
    print_json(
        {
            "expense_id": expense_id,
            "market": expense.market or "globale",
            "amount": f"{expense.amount:.2f}",
        }
    )
    return 0


def _report(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    if args.market:
        config.market(args.market)
    database = BusinessRegistry(config, read_only=True)
    report = database.report(args.market)
    payload = report_to_dict(report)
    payload["filter_market"] = args.market or "globale"
    if args.json:
        print_json(payload)
    else:
        print(f"Filtro:              {payload['filter_market']}")
        print(f"Vendite:             {report.sales_count}")
        print(f"Vendite annullate:   {report.cancelled_sales}")
        print(f"Vendite senza costo: {report.uncosted_sales}")
        print(f"Incasso lordo:       €{report.gross_receipts:.2f}")
        print(f"Incasso netto:       €{report.net_receipts:.2f}")
        print(f"COGS:                €{report.cost_of_goods:.2f}")
        print(f"Margine commerciale: €{report.margin:.2f}")
        print(f"Spese operative:     €{report.operating_expenses:.2f}")
        print(f"Utile netto:         €{report.net_profit:.2f}")
        if report.roi is not None:
            print(f"ROI:                 {report.roi * 100:.2f}%")
        if report.uncosted_sales:
            print(
                "\nAttenzione: le vendite senza costo non contribuiscono "
                "all'utile noto."
            )
    return 0
