"""Comandi separati ``arbitrage media value`` e ``arbitrage media scan``."""

from __future__ import annotations

import argparse
from pathlib import Path

from arbitrage.markets.books.export import export_market
from arbitrage.cli.common import (
    load_environment,
    market_database,
    parse_money,
    print_json,
    project_config,
    resolve_export_dir,
)
from arbitrage.markets.media.scan_runner import (
    MediaScanOptions,
    build_valuation_service,
    media_settings,
    run_media_scan,
)


def register(subparsers: argparse._SubParsersAction) -> None:
    media = subparsers.add_parser(
        "media", help="Pipeline separata per CD, DVD, videogiochi e mercati compatibili"
    )
    commands = media.add_subparsers(dest="media_command", required=True)

    value = commands.add_parser("value", help="Valuta EAN/UPC con Momox e salva i risultati")
    _add_common_arguments(value)
    value.add_argument("--min-price", help="Soglia minima di offerta Momox")
    value.add_argument("--export-dir", help="Scrive anche gli export JSON/CSV")
    value.add_argument("--json", action="store_true", help="Stampa un riepilogo JSON")
    value.set_defaults(handler=_value)

    scan = commands.add_parser(
        "scan", help="Valutazione, ricerca annunci, occasioni ed export media"
    )
    _add_common_arguments(scan)
    scan.add_argument("--scrapers", nargs="+", choices=["ebay", "vinted", "subito"], default=None)
    scan.add_argument("--limit", type=int, default=200, help="Annunci massimi per marketplace")
    scan.add_argument("--force", action="store_true", help="Ripete ricerche già registrate")
    scan.add_argument("--min-price", help="Soglia minima di offerta Momox")
    scan.add_argument("--export-dir", help="Directory export (default: data/exports/<mercato>)")
    scan.add_argument("--no-export", action="store_true", help="Non scrive export JSON/CSV")
    scan.add_argument("--json", action="store_true", help="Stampa un riepilogo JSON")
    scan.set_defaults(handler=_scan)


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("input", help="File con un EAN/UPC per riga, anche 'EAN | Titolo'")
    parser.add_argument(
        "--market", required=True, help="Mercato configurato con pipeline media, es. cd/dvd/games"
    )
    parser.add_argument("--reevaluate", action="store_true", help="Rivaluta anche dati già presenti")
    parser.add_argument("--retry-errors", action="store_true", help="Riprova gli errori salvati")
    parser.add_argument(
        "--ignore-triage",
        action="store_true",
        help="Con --reevaluate ignora lo stato di triage e rivaluta comunque",
    )


def _value(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    media_settings(config, args.market)
    load_environment()
    database = market_database(config, args.market)
    minimum = parse_money(args.min_price, name="--min-price") if args.min_price else None
    service = build_valuation_service(
        config,
        database,
        args.market,
        min_price=minimum,
        progress=print,
        ignore_triage=args.ignore_triage,
    )
    candidates = service.read_candidates(args.input)
    outcome = service.evaluate_many(
        candidates, reevaluate=args.reevaluate, retry_errors=args.retry_errors
    )
    exports = {}
    if args.export_dir:
        paths = export_market(
            database, resolve_export_dir(config, args.market, args.export_dir)
        )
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
        "pipeline": "media",
        "database": str(database.path),
        "counts": outcome.counts,
        "valuable": valuable,
        "exports": exports,
    }
    if args.json:
        print_json(payload)
    else:
        for key in (
            "candidates",
            "evaluated",
            "reused",
            "skipped_errors",
            "offers",
            "no_offers",
            "errors",
            "valuable",
        ):
            print(f"{key:>16}: {outcome.counts.get(key, 0)}")
        print("\nValutazioni salvate esclusivamente nel database del mercato selezionato.")
    return 0


def _scan(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    media_settings(config, args.market)
    minimum = parse_money(args.min_price, name="--min-price") if args.min_price else None
    input_path = Path(args.input).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"File candidati non trovato: {input_path}")
    result = run_media_scan(
        config,
        MediaScanOptions(
            market=args.market,
            reevaluate=args.reevaluate,
            ignore_triage=args.ignore_triage,
            retry_errors=args.retry_errors,
            force=args.force,
            limit=args.limit,
            scrapers=args.scrapers,
            min_price=(f"{minimum:.2f}" if minimum is not None else None),
            no_export=args.no_export,
            export_dir=args.export_dir,
        ),
        input_path.read_text(encoding="utf-8"),
        progress=print,
    )
    payload = {
        "market": result.market,
        "pipeline": result.pipeline,
        "database": result.database,
        "counts": result.counts,
        "opportunities": result.opportunities,
        "exports": result.exports,
    }
    if args.json:
        print_json(payload)
    else:
        print("\n--- Riepilogo media ---")
        for key, value in result.counts.items():
            print(f"{key:>18}: {value}")
        for item in result.opportunities:
            print(
                f"[{item['marketplace']}] {item['identifier']} ({item.get('item_type')}) "
                f"€{item['buy_price']} -> €{item['buyback_price']} "
                f"(lordo €{item['gross_margin']}, netto €{item['net_margin']})"
            )
            print(f"  {item['url']}")
        if not result.opportunities:
            print("\nNessuna occasione sopra la soglia e con tipo compatibile.")
    return 0


__all__ = ["register"]
