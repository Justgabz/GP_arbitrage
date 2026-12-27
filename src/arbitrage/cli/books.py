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
)
from arbitrage.core.config import Config
from arbitrage.integrations.buyback.momox import MomoxClient
from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper
from arbitrage.integrations.marketplaces.subito import SubitoBrowseScraper
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper
from arbitrage.markets.books.export import export_market
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.markets.product_scan import ProductScanOptions, run_product_scan
from arbitrage.storage.market import MarketDatabase


def register(subparsers: argparse._SubParsersAction) -> None:
    """Registra ``value``/``scan`` e l'alias storico ``legacy``.

    ``scan`` e ``legacy scan`` puntano allo stesso handler unificato: ricerca di
    prodotti generali che Momox compra (libri, CD, DVD, vinili, giochi).
    """
    _register_commands(subparsers, legacy=False)

    legacy = subparsers.add_parser(
        "legacy", help="Alias storico unificato a scan/value (ricerca prodotti Momox)"
    )
    commands = legacy.add_subparsers(dest="legacy_command", required=True)
    _register_commands(commands, legacy=True)


def _register_commands(subparsers: argparse._SubParsersAction, *, legacy: bool) -> None:
    prefix = "alias unificato: " if legacy else ""
    value = subparsers.add_parser(
        "value", help=prefix + "Valuta ISBN libri con Momox e salva nel database libri"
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
        "scan",
        help=prefix + "Scan globale prodotti Momox (libri, CD, DVD, vinili, giochi) con instradamento automatico",
    )
    _add_common_arguments(scan)
    scan.set_defaults(market=None)
    # Aggiorna help di --market dopo set_defaults per chiarezza.
    for action in scan._actions:
        if "--market" in action.option_strings:
            action.help = (
                "Limita la destinazione a un mercato specifico (books, cd, dvd, games, vinyl). "
                "Default: tutti (instradamento automatico per tipo prodotto Momox)."
            )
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
        "--min-price",
        default=None,
        help="Soglia Momox opzionale in euro (default: min_buyback_price di ciascun mercato)",
    )
    scan.add_argument(
        "--export-dir",
        help="Directory base export (per ogni mercato crea una sottocartella; default: data/exports/<mercato>)",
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
    """Scan globale unificato (usato sia da ``scan`` sia da ``legacy scan``)."""
    if args.limit < 1:
        raise ValueError("--limit deve essere almeno 1")
    config = project_config(args.config)
    load_environment()
    options = ProductScanOptions(
        market=args.market,
        reevaluate=args.reevaluate,
        retry_errors=args.retry_errors,
        ignore_triage=getattr(args, "ignore_triage", False),
        force=args.force,
        limit=args.limit,
        scrapers=args.scrapers,
        min_price=getattr(args, "min_price", None),
        no_export=args.no_export,
        export_dir=getattr(args, "export_dir", None),
    )
    report = run_product_scan(
        config,
        args.input,
        options,
        progress=print,
    )
    payload = {
        "market": report.market,
        "pipeline": report.pipeline,
        "database": report.database,
        "databases": report.databases,
        "counts": report.counts,
        "by_market": report.by_market,
        "new_item_types": report.new_item_types,
        "opportunities": report.opportunities,
        "exports": report.exports,
    }
    if args.json:
        print_json(payload)
    else:
        print("\n--- Riepilogo Scan Globale Prodotti Momox ---")
        for key, value in report.counts.items():
            print(f"{key:>22}: {value}")
        if report.new_item_types:
            print("\nNuovi tipi Momox rilevati non mappati (da esplorare):")
            for item in report.new_item_types:
                print(f"  - {item['item_type']}: {item['count']} prodotti")
        if report.opportunities:
            print("\n--- Occasioni (tutti i mercati, margine netto decrescente) ---")
            for item in report.opportunities[:200]:
                m_tag = item.get("market", "?")
                print(
                    f"[{m_tag}/{item['marketplace']}] {item['identifier']} "
                    f"€{item['buy_price']} -> €{item['buyback_price']} "
                    f"(lordo €{item['gross_margin']}, netto €{item['net_margin']})"
                )
                print(f"  {item['title']} | {item['url']}")
            if len(report.opportunities) > 200:
                print(f"  ... altre {len(report.opportunities) - 200} nel report JSON/export.")
        else:
            print("\nNessuna occasione sopra la soglia.")
        campione = report.exports.get("annunci_campione_json")
        if campione:
            print(f"\nExport cumulativo per filter.py: {campione}")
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
            from arbitrage.integrations.marketplaces.subito import BOOKS_CATEGORY_ID

            scrapers["subito"] = SubitoBrowseScraper.from_settings(
                settings.subito,
                isbn_only=True,
                default_category=BOOKS_CATEGORY_ID,
            )
    return scrapers
