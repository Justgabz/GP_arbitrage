"""Comandi ``arbitrage db``: inizializzazione, stato e import legacy."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from arbitrage.cli.common import (
    business_database,
    market_database,
    print_json,
    project_config,
)
from arbitrage.storage.backup import backup_config, default_backup_dir
from arbitrage.storage.market import legacy_result_summary


def register(subparsers: argparse._SubParsersAction) -> None:
    db = subparsers.add_parser("db", help="Gestione dei database SQLite")
    db_subparsers = db.add_subparsers(dest="db_command", required=True)

    init = db_subparsers.add_parser("init", help="Crea o aggiorna i database")
    init.add_argument("--market", help="Mercato da inizializzare (default: config)")
    init.add_argument(
        "--all", action="store_true", help="Inizializza tutti i mercati configurati"
    )
    init.set_defaults(handler=_init)

    status = db_subparsers.add_parser("status", help="Mostra conteggi e stato dei database")
    status.add_argument("--market", help="Mercato da riepilogare (default: config)")
    status.add_argument("--json", action="store_true", help="Stampa JSON")
    status.set_defaults(handler=_status)

    backup = db_subparsers.add_parser(
        "backup", help="Crea una copia consistente dei database"
    )
    backup.add_argument(
        "--output",
        help="Directory di destinazione (default: data/backups)",
    )
    backup.add_argument("--json", action="store_true", help="Stampa JSON")
    backup.set_defaults(handler=_backup)

    import_legacy = db_subparsers.add_parser(
        "import-legacy", help="Importa momox_results.json nel database libri"
    )
    import_legacy.add_argument(
        "--source", help="File JSON legacy (default: percorso in configurazione)"
    )
    import_legacy.add_argument(
        "--market", default="books", help="Mercato di destinazione (default: books)"
    )
    import_legacy.add_argument(
        "--dry-run",
        action="store_true",
        help="Legge e valida il file senza scrivere nel database",
    )
    import_legacy.set_defaults(handler=_import_legacy)


def _init(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    if args.all and args.market:
        raise ValueError("Usa --all oppure --market, non entrambi")
    config.ensure_directories()
    names = list(config.markets) if args.all else [args.market or config.general.default_market]
    summaries = []
    for name in names:
        market = market_database(config, name)
        business = business_database(config, name)
        print(f"Mercato:   {market.path}")
        print(f"Economia:  {business.path}")
        summary = market.summary()
        summaries.append({"market": name, "summary": summary})
        if not args.all:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.all:
        print(json.dumps({"databases": summaries}, ensure_ascii=False, indent=2))
    return 0


def _status(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    market = market_database(config, args.market)
    business = business_database(config, args.market)
    payload = {
        "config": str(config.general.default_market),
        "market": {"path": str(market.path), **market.summary()},
        "business": {"path": str(business.path), **business.summary()},
    }
    if args.json:
        print_json(payload)
    else:
        print(f"Configurazione: {config.general.default_market}")
        print(f"Mercato:        {market.path}")
        print(f"  valutazioni:  {payload['market']['valuations']}")
        print(f"  annunci:      {payload['market']['listings']}")
        print(f"  occasioni:    {payload['market']['opportunities']}")
        print(f"  candidati:    {payload['market']['harvest_candidates']}")
        print(f"Economia:       {business.path}")
        print(f"  acquisti:     {payload['business']['purchases']}")
        print(f"  vendite:      {payload['business']['sales']}")
        print(f"  spese:        {payload['business']['expenses']}")
        print(f"  utile netto:  €{payload['business']['net_profit']}")
    return 0


def _backup(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    target = (
        Path(args.output).expanduser().resolve()
        if args.output
        else default_backup_dir(config)
    )
    result = backup_config(config, target)
    if args.json:
        print_json(result)
    else:
        print(f"Destinazione: {result['directory']}")
        for item in result["items"]:
            if item["status"] == "created":
                print(f"  creato: {item['destination']}")
            else:
                print(f"  assente: {item['source']}")
        print(f"Backup creati: {result['created']}")
    return 0 if result["created"] else 1


def _import_legacy(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    if config.market(args.market).pipeline != "books":
        raise ValueError("L'import legacy dei libri è consentito solo per un mercato books")
    source = args.source or config.paths.legacy_results
    preview = legacy_result_summary(source)
    if args.dry_run:
        print_json({"dry_run": True, "source": str(source), "detected": preview})
        return 0

    config.ensure_directories()
    database = market_database(config, args.market)
    before = database.summary()
    imported = database.import_legacy_results(source)
    after = database.summary()
    expected = {
        key: preview[key]
        for key in ("records", "offers", "no_offers", "errors", "skipped")
    }
    actual = {
        key: imported[key]
        for key in ("records", "offers", "no_offers", "errors", "skipped")
    }
    print_json(
        {
            "source": str(source),
            "database": str(database.path),
            "imported": imported,
            "consistency": {
                "expected": expected,
                "actual": actual,
                "status_matches": expected == actual,
                "listings_detected": preview["listings"],
                "listings_stored": imported["listings"],
            },
            "before": before,
            "after": after,
        }
    )
    return 0 if expected == actual else 1
