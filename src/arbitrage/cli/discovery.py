"""Comando ``arbitrage scan2`` per il secondo scan generico.

Accetta gli stessi input di ``media scan`` ma può essere usato anche per
``books``: in quel caso scrive nel database books esistente, non in un nuovo
file. La pipeline libri storica resta disponibile come ``arbitrage legacy scan``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from arbitrage.cli.common import (
    load_environment,
    parse_money,
    print_json,
    project_config,
)
from arbitrage.markets.discovery.scan_runner import (
    DiscoveryScanOptions,
    run_discovery_scan,
)


def register(subparsers: argparse._SubParsersAction) -> None:
    scan = subparsers.add_parser(
        "scan2",
        aliases=["discovery"],
        help="Secondo scan: libri da Medimops, CD, DVD, vinili e videogiochi",
    )
    scan.add_argument(
        "input", help="File con un EAN/UPC per riga, anche 'EAN | Titolo'"
    )
    scan.add_argument(
        "--market",
        required=True,
        help="Mercato configurato (books, cd, dvd, games, vinyl, ...)",
    )
    scan.add_argument("--reevaluate", action="store_true", help="Rivaluta dati già presenti")
    scan.add_argument("--retry-errors", action="store_true", help="Riprova gli errori salvati")
    scan.add_argument(
        "--ignore-triage",
        action="store_true",
        help="Con --reevaluate ignora lo stato di triage e rivaluta comunque",
    )
    scan.add_argument("--force", action="store_true", help="Ripete ricerche già registrate")
    scan.add_argument("--scrapers", nargs="+", choices=["ebay", "vinted", "subito"], default=None)
    scan.add_argument("--limit", type=int, default=200, help="Annunci massimi per marketplace")
    scan.add_argument("--min-price", help="Soglia minima di offerta Momox")
    scan.add_argument("--export-dir", help="Directory export (default: data/exports/<mercato>)")
    scan.add_argument("--no-export", action="store_true", help="Non scrive export JSON/CSV")
    scan.add_argument("--json", action="store_true", help="Stampa un riepilogo JSON")
    scan.set_defaults(handler=_scan)


def _scan(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    if args.limit < 1:
        raise ValueError("--limit deve essere almeno 1")
    load_environment()
    input_path = Path(args.input).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"File candidati non trovato: {input_path}")
    minimum = parse_money(args.min_price, name="--min-price") if args.min_price else None
    result = run_discovery_scan(
        config,
        DiscoveryScanOptions(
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
        "source": result.source,
        "database": result.database,
        "counts": result.counts,
        "opportunities": result.opportunities,
        "exports": result.exports,
    }
    if args.json:
        print_json(payload)
    else:
        print("\n--- Riepilogo discovery ---")
        for key, value in result.counts.items():
            print(f"{key:>18}: {value}")
        for item in result.opportunities:
            print(
                f"[{item['marketplace']}] {item['identifier']} "
                f"€{item['buy_price']} -> €{item['buyback_price']} "
                f"(lordo €{item['gross_margin']}, netto €{item['net_margin']})"
            )
            print(f"  {item['url']}")
        if not result.opportunities:
            print("\nNessuna occasione sopra la soglia e con tipo compatibile.")
    return 0


__all__ = ["register"]
