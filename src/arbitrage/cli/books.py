"""Comandi ``arbitrage value`` e ``arbitrage scan`` per il mercato libri."""

from __future__ import annotations

import argparse
from decimal import Decimal

from arbitrage.cli.common import (
    load_environment,
    market_database,
    parse_money,
    print_json,
    project_config,
    resolve_export_dir,
)
from arbitrage.core.config import Config
from arbitrage.integrations.buyback.momox import MomoxClient
from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper
from arbitrage.integrations.marketplaces.subito import SubitoBrowseScraper
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper
from arbitrage.markets.books.export import export_market
from arbitrage.markets.books.pipeline import BooksPipeline
from arbitrage.markets.books.rules import BookRules, CostEstimates
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.storage.market import MarketDatabase


def register(subparsers: argparse._SubParsersAction) -> None:
    """Registra i comandi storici e l'alias ``legacy``.

    I nomi ``value`` e ``scan`` restano identici al passato: ``legacy`` è solo
    un gruppo che richiama gli stessi handler, senza alterare la pipeline.
    """
    _register_commands(subparsers, legacy=False)

    legacy = subparsers.add_parser(
        "legacy", help="Scan libri storico (10.000 ISBN dagli harvester), invariato"
    )
    commands = legacy.add_subparsers(dest="legacy_command", required=True)
    _register_commands(commands, legacy=True)


def _register_commands(subparsers: argparse._SubParsersAction, *, legacy: bool) -> None:
    prefix = "scan legacy: " if legacy else ""
    value = subparsers.add_parser(
        "value", help=prefix + "Valuta ISBN/EAN con Momox e salva nel database"
    )
    _add_common_arguments(value)
    value.add_argument(
        "--min-price",
        help="Soglia minima di offerta Momox (default: configurazione mercato)",
    )
    value.add_argument(
        "--export-dir",
        help="Scrive anche gli export JSON/CSV nella directory indicata",
    )
    value.add_argument("--json", action="store_true", help="Stampa un riepilogo JSON")
    value.set_defaults(handler=_value)

    scan = subparsers.add_parser(
        "scan", help=prefix + "Valuta i libri e cerca annunci su eBay/Vinted/Subito"
    )
    _add_common_arguments(scan)
    scan.add_argument(
        "--scrapers",
        nargs="+",
        choices=["ebay", "vinted", "subito"],
        default=None,
        help="Marketplace da interrogare (default: quelli abilitati in configurazione)",
    )
    scan.add_argument(
        "--limit", type=int, default=200, help="Annunci massimi per marketplace"
    )
    scan.add_argument(
        "--force",
        action="store_true",
        help="Ripete le ricerche anche se già registrate nel database",
    )
    scan.add_argument(
        "--export-dir",
        help="Directory export (default: data/exports/<mercato>)",
    )
    scan.add_argument(
        "--no-export", action="store_true", help="Non scrive gli export JSON/CSV"
    )
    scan.add_argument("--json", action="store_true", help="Stampa un riepilogo JSON")
    scan.set_defaults(handler=_scan)


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "input",
        help="File con un ISBN/EAN per riga, anche nel formato 'ISBN | Titolo'",
    )
    parser.add_argument("--market", default="books", help="Mercato (default: books)")
    parser.add_argument(
        "--reevaluate",
        action="store_true",
        help="Rivaluta anche gli identificatori già presenti",
    )
    parser.add_argument(
        "--retry-errors",
        action="store_true",
        help="Riprova solo gli identificatori con errore salvato",
    )
    parser.add_argument(
        "--ignore-triage",
        action="store_true",
        help="Con --reevaluate ignora lo stato di triage e rivaluta comunque",
    )


def _ensure_books_market(config: Config, market_name: str) -> None:
    if config.market(market_name).pipeline != "books":
        raise ValueError(
            f"Il mercato '{market_name}' non usa la pipeline libri: usa 'arbitrage media'"
        )


def _value(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    _ensure_books_market(config, args.market)
    load_environment()
    database = market_database(config, args.market)
    service = _valuation_service(config, database, args)
    candidates = service.read_candidates(args.input)
    outcome = service.evaluate_many(
        candidates, reevaluate=args.reevaluate, retry_errors=args.retry_errors
    )
    exports: dict[str, str] = {}
    if args.export_dir:
        paths = export_market(database, resolve_export_dir(config, args.market, args.export_dir))
        exports = {name: str(path) for name, path in paths.items()}

    valuable = [
        {
            "identifier": identifier,
            "title": quote.title,
            "price": f"{quote.price:.2f}",
            "item_type": quote.item_type,
        }
        for identifier, quote in sorted(outcome.valuable.items())
    ]
    payload = {
        "market": args.market,
        "database": str(database.path),
        "counts": outcome.counts,
        "valuable": valuable,
        "exports": exports,
    }
    if args.json:
        print_json(payload)
    else:
        for key in ("candidates", "evaluated", "reused", "skipped_errors", "offers", "no_offers", "errors", "valuable"):
            print(f"{key:>16}: {outcome.counts.get(key, 0)}")
        if valuable:
            print("\nLibri con offerta sopra soglia:")
            for item in valuable:
                print(
                    f"  {item['identifier']}  €{item['price']:>7}  "
                    f"{item['title'] or '(titolo assente)'}"
                )
        else:
            print("\nNessun libro sopra la soglia configurata.")
        if exports:
            print("\nExport:")
            for name, path in sorted(exports.items()):
                print(f"  {name}: {path}")
    return 0


def _scan(args: argparse.Namespace) -> int:
    if args.limit < 1:
        raise ValueError("--limit deve essere almeno 1")
    config = project_config(args.config)
    _ensure_books_market(config, args.market)
    load_environment()
    database = market_database(config, args.market)
    service = _valuation_service(config, database, args)
    scrapers = _scrapers(config, args.scrapers)
    if not scrapers:
        raise ValueError("Nessuno scraper abilitato: usa --scrapers ebay vinted")
    market = config.market(args.market)
    estimates = market.estimates
    rules = BookRules(
        min_gross_margin=Decimal(str(market.min_gross_margin)).quantize(Decimal("0.01")),
        estimates=CostEstimates.from_values(
            inbound_shipping=estimates.inbound_shipping,
            outbound_shipping=estimates.outbound_shipping,
            marketplace_fee_percent=estimates.marketplace_fee_percent,
            packaging=estimates.packaging,
        ),
        currency=market.currency,
    )
    export_dir = None if args.no_export else resolve_export_dir(
        config, args.market, args.export_dir
    )
    pipeline = BooksPipeline(
        database,
        service,
        scrapers,
        rules,
        export_dir=export_dir,
        progress=print,
    )
    report = pipeline.run(
        args.input,
        reevaluate=args.reevaluate,
        retry_errors=args.retry_errors,
        force=args.force,
        limit=args.limit,
        export=export_dir is not None,
    )
    payload = {
        "market": args.market,
        "database": str(database.path),
        "counts": report.counts,
        "opportunities": report.opportunities,
        "exports": report.exports,
    }
    if args.json:
        print_json(payload)
    else:
        print("\n--- Riepilogo ---")
        for key, value in report.counts.items():
            print(f"{key:>18}: {value}")
        if report.opportunities:
            print("\n--- Occasioni (margine lordo) ---")
            for item in report.opportunities:
                print(
                    f"[{item['marketplace']}] {item['identifier']} "
                    f"€{item['buy_price']} -> €{item['buyback_price']} "
                    f"(lordo €{item['gross_margin']}, netto €{item['net_margin']})"
                )
                print(f"  {item['url']}")
        else:
            print("\nNessuna occasione sopra la soglia.")
        if report.exports:
            print("\nExport:")
            for name, path in sorted(report.exports.items()):
                print(f"  {name}: {path}")
    return 0


def _valuation_service(
    config: Config, database: MarketDatabase, args: argparse.Namespace
) -> BookValuationService:
    market = config.market(args.market)
    minimum = (
        parse_money(args.min_price, name="--min-price")
        if getattr(args, "min_price", None)
        else Decimal(str(market.min_buyback_price)).quantize(Decimal("0.01"))
    )
    settings = config.integrations.momox
    provider = MomoxClient(
        endpoint=settings.endpoint,
        marketplace_id=settings.marketplace_id,
        min_delay=settings.min_delay,
        max_delay=settings.max_delay,
        retries=settings.retries,
    )
    return BookValuationService(
        database,
        provider,
        min_price=minimum,
        progress=print,
        triage=None if getattr(args, "ignore_triage", False) else config.triage,
    )


def _scrapers(config: Config, requested: list[str] | None) -> dict[str, object]:
    settings = config.integrations
    scrapers: dict[str, object] = {}
    names = requested
    if names is None:
        names = [
            name
            for name in ("ebay", "vinted", "subito")
            if getattr(settings, name).enabled
        ]
    for name in names:
        if name == "ebay" and (requested is not None or settings.ebay.enabled):
            scrapers["ebay"] = EbayBrowseScraper(
                marketplace_id=settings.ebay.marketplace_id,
                environment=settings.ebay.environment,
                delay_range=(settings.ebay.delay_min, settings.ebay.delay_max),
            )
        elif name == "vinted" and (requested is not None or settings.vinted.enabled):
            scrapers["vinted"] = VintedBrowseScraper(
                domain=settings.vinted.domain,
                max_pages=settings.vinted.max_pages,
                per_page=settings.vinted.per_page,
                request_delay=settings.vinted.request_delay,
            )
        elif name == "subito" and (requested is not None or settings.subito.enabled):
            scrapers["subito"] = SubitoBrowseScraper.from_settings(settings.subito)
    return scrapers
