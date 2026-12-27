"""Comandi ``arbitrage harvest`` per scoprire nuovi identificatori candidati.

Gli harvester storici dei libri restano disponibili con le stesse opzioni della
versione legacy. ``harvest medimops`` aggiunge la sorgente Medimops e instrada
ogni categoria nel database del proprio mercato.
"""

from __future__ import annotations

import argparse
import runpy
import sys
from pathlib import Path
from typing import Any

from arbitrage.cli.common import print_json, project_config
from arbitrage.core.config import PROJECT_ROOT
from arbitrage.integrations.catalogs.medimops import (
    MedimopsCatalogClient,
    catalogs_overview,
    format_duration,
    select_catalogs,
)
from arbitrage.markets.books import harvest_catalogs, harvest_vinted
from arbitrage.markets.catalog_harvest import (
    MedimopsHarvestOptions,
    export_candidate_files,
    run_medimops_harvest,
)

_MODULES = {
    "harvest_vinted": "arbitrage.markets.books.harvest_vinted",
    "harvest_catalogs": "arbitrage.markets.books.harvest_catalogs",
}


def _run(module: Any, extra: list[str]) -> int:
    previous = sys.argv
    module_name = _MODULES.get(getattr(module, "__name__", "").split(".")[-1], "")
    if not module_name:
        module_name = module.__name__
    extra = list(extra)
    if extra and extra[0] == "--":
        extra = extra[1:]
    sys.argv = [module.__file__] + extra
    try:
        runpy.run_module(module_name, run_name="__main__", alter_sys=True)
    except SystemExit as exc:
        code = exc.code
        return 0 if code is None else int(code)
    finally:
        sys.argv = previous
    return 0


def _display(path: str | None) -> str:
    if not path:
        return "-"
    try:
        return str(Path(path).relative_to(PROJECT_ROOT))
    except ValueError:
        return path


def _medimops(args: argparse.Namespace) -> int:
    if args.list_catalogs:
        print(catalogs_overview())
        return 0

    if args.sync_files:
        config = project_config(args.config)
        targets = select_catalogs(args.catalogs, include_books=not args.skip_books)
        markets: list[str] = []
        for target in targets:
            if target.market in config.markets and target.market not in markets:
                markets.append(target.market)
        paths = export_candidate_files(config, markets or None)
        payload = {"markets": {name: path for name, path in paths.items()}}
        if args.json:
            print_json(payload)
            return 0
        print("FILE CANDIDATI RIGENERATI")
        for name, path in sorted(paths.items()):
            print(f"  [{name}] {_display(path)}")
        return 0

    config = project_config(args.config)
    settings = config.integrations.medimops
    if not settings.enabled:
        raise ValueError(
            "integrazione Medimops disabilitata: imposta "
            "integrations.medimops.enabled = true"
        )

    targets = select_catalogs(args.catalogs, include_books=not args.skip_books)
    min_delay = settings.min_delay if args.min_delay is None else args.min_delay
    max_delay = settings.max_delay if args.max_delay is None else args.max_delay
    progress = None if args.json else print
    client = MedimopsCatalogClient(
        min_delay=min_delay,
        max_delay=max_delay,
        timeout=settings.timeout,
        retries=settings.retries,
        progress=progress,
    )
    result = run_medimops_harvest(
        config,
        targets,
        options=MedimopsHarvestOptions(
            limit=args.limit,
            batch_size=args.batch_size,
            max_pages=args.max_pages,
            write_files=not args.no_files,
        ),
        client=client,
        progress=progress,
    )

    payload = {
        "catalogs": [target.key for target in targets],
        "stats": {
            "new_items": result.stats.new_items,
            "duplicates": result.stats.duplicates,
            "skipped_no_code": result.stats.skipped_no_code,
            "skipped_filter": result.stats.skipped_filter,
            "skipped_invalid": result.stats.skipped_invalid,
            "interrupted": result.stats.interrupted,
            "elapsed_seconds": round(result.stats.elapsed, 2),
        },
        "markets": {
            name: {
                "database": info.database,
                "candidate_file": info.candidate_file,
                "catalogs": info.catalogs,
                "new_items": info.new_items,
            }
            for name, info in result.markets.items()
        },
        "catalog_runs": [
            {
                "key": run.target.key,
                "pages_fetched": run.pages_fetched,
                "accepted": run.accepted,
                "exhausted": run.exhausted,
            }
            for run in result.catalogs
        ],
    }

    if args.json:
        print_json(payload)
        return 0

    print("\n" + "=" * 78)
    print("HARVEST MEDIMOPS")
    print("=" * 78)
    print(
        "Cataloghi: "
        + ", ".join(f"{target.key} ({target.category}->{target.market})" for target in targets)
    )
    print(f"Nuovi codici      : {result.stats.new_items}")
    print(f"Duplicati saltati : {result.stats.duplicates}")
    print(f"Senza EAN/ISBN    : {result.stats.skipped_no_code}")
    print(f"Codici non validi : {result.stats.skipped_invalid}")
    print(f"Filtro catalogo   : {result.stats.skipped_filter}")
    print(f"Tempo             : {format_duration(result.stats.elapsed)}")
    if result.stats.interrupted:
        print("Stato             : interrotto con Ctrl+C, risultati salvati")

    print("\nCataloghi:")
    for run in result.catalogs:
        status = "esaurito" if run.exhausted else "parziale"
        print(
            f"  {run.target.key:<20} pagine {run.pages_fetched:>3} | "
            f"nuovi {run.accepted:>4} | {status}"
        )

    print("\nDestinazioni:")
    for market, info in result.markets.items():
        print(
            f"  [{market}] +{info.new_items} codici -> {_display(info.database)}"
        )
        if info.candidate_file:
            print(f"      file: {_display(info.candidate_file)}")

    if result.stats.new_items:
        print("\nValutazione successiva:")
        for market, info in result.markets.items():
            if info.new_items == 0 or not info.candidate_file:
                continue
            path = _display(info.candidate_file)
            print(f"  scan2:            arbitrage scan2 {path} --market {market}")
            if market == "books":
                print(f"  scan legacy:      arbitrage legacy scan {path}")
            else:
                print(f"  media storico:    arbitrage media scan {path} --market {market}")
    else:
        print("\nNessun nuovo codice da valutare.")
    print("=" * 78)
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    harvest = subparsers.add_parser(
        "harvest", help="Scopre nuovi identificatori candidati da cataloghi esterni"
    )
    commands = harvest.add_subparsers(dest="harvest_command", required=True)

    vinted = commands.add_parser(
        "vinted", help="Reverse search su Vinted (aggiunge ISBN ai potenziali)"
    )
    vinted.add_argument(
        "args", nargs=argparse.REMAINDER, help="Opzioni passate al harvester Vinted"
    )
    vinted.set_defaults(handler=lambda args: _run(harvest_vinted, args.args))

    catalogs = commands.add_parser(
        "catalogs", help="Estrae ISBN dai cataloghi Simone e Open Library"
    )
    catalogs.add_argument(
        "args", nargs=argparse.REMAINDER, help="Opzioni passate al harvester cataloghi"
    )
    catalogs.set_defaults(handler=lambda args: _run(harvest_catalogs, args.args))

    medimops = commands.add_parser(
        "medimops",
        help="Estrae EAN/ISBN dai cataloghi Medimops e li salva per mercato",
    )
    medimops.add_argument(
        "catalogs",
        nargs="*",
        metavar="CATALOGO",
        help=(
            "Indici 1-based, chiavi (games-switch), categorie (games, music, "
            "movies, books) o mercati (cd, dvd, games, books). "
            "Default: tutti i cataloghi, alternati."
        ),
    )
    medimops.add_argument(
        "-l",
        "--limit",
        type=int,
        default=0,
        help="Numero massimo di NUOVI codici unici (0 = illimitato).",
    )
    medimops.add_argument(
        "-b",
        "--batch-size",
        type=int,
        default=100,
        help="Prodotti per catalogo a ogni giro (default: 100).",
    )
    medimops.add_argument(
        "--max-pages",
        type=int,
        default=0,
        help="Limite di sicurezza di pagine per catalogo (0 = nessun limite).",
    )
    medimops.add_argument(
        "--skip-books",
        action="store_true",
        help="Esclude il catalogo libri da questa esecuzione.",
    )
    medimops.add_argument(
        "--no-files",
        action="store_true",
        help="Salva solo nei database, senza aggiornare i file candidates.",
    )
    medimops.add_argument(
        "--sync-files",
        action="store_true",
        help="Rigenera i file candidate dai DB senza crawlare ed esce.",
    )
    medimops.add_argument(
        "--list-catalogs",
        "--list",
        dest="list_catalogs",
        action="store_true",
        help="Elenca i cataloghi disponibili ed esce.",
    )
    medimops.add_argument(
        "--min-delay",
        type=float,
        default=None,
        help="Ritardo minimo tra richieste in secondi (default: config).",
    )
    medimops.add_argument(
        "--max-delay",
        type=float,
        default=None,
        help="Ritardo massimo tra richieste in secondi (default: config).",
    )
    medimops.add_argument(
        "--json", action="store_true", help="Stampa un riepilogo JSON"
    )
    medimops.set_defaults(handler=_medimops)

    # Nuove sorgenti strutturate (parser nativo: niente REMAINDER).
    gb = commands.add_parser(
        "googlebooks",
        help="Harvest ISBN per singola edizione da Google Books (nicchie alto valore, lingua verificata)",
    )
    gb.add_argument("-l", "--limit", type=int, default=300, help="Massimo nuovi ISBN")
    gb.add_argument("--max-pages", type=int, default=8, help="Pagine max per nicchia")
    gb.add_argument("--json", action="store_true")
    gb.set_defaults(handler=_new_harvest_cli)

    mb = commands.add_parser(
        "musicbrainz",
        help="Harvest barcode EAN/UPC reali da MusicBrainz separati per CD e vinili",
    )
    mb.add_argument("-l", "--limit", type=int, default=300, help="Massimo nuovi codici")
    mb.add_argument("--media", choices=["all", "cd", "vinyl"], default="all")
    mb.add_argument("--max-pages", type=int, default=8, help="Pagine max per prefisso barcode")
    mb.add_argument("--json", action="store_true")
    mb.set_defaults(handler=_new_harvest_cli)

    eb = commands.add_parser(
        "ebay",
        help="Harvest GTIN reali da eBay Browse API (con cache item/epid e budget getItem)",
    )
    eb.add_argument("-l", "--limit", type=int, default=200, help="Massimo nuovi codici")
    eb.add_argument("--get-item-budget", type=int, default=400, help="Budget getItem per questa run")
    eb.add_argument("--daily-cap", type=int, default=2000, help="Tetto getItem giornaliero")
    eb.add_argument("--max-pages", type=int, default=6, help="Pagine search max per target")
    eb.add_argument("--sort", choices=["newlyListed", "price"], default="newlyListed", help="Ordinamento annunci eBay (price = piu' economici prima)")
    eb.add_argument("--json", action="store_true")
    eb.set_defaults(handler=_new_harvest_cli)

    mn = commands.add_parser(
        "medimops-niche",
        aliases=["medimops-niche-extra"],
        help="Nicchie Medimops ad alto valore con skip degli URL gia' scaricati",
    )
    mn.add_argument("niches", nargs="*", help="Chiavi nicchia o mercato (default: tutte)")
    mn.add_argument("-l", "--limit", type=int, default=200, help="Massimo nuovi codici")
    mn.add_argument("--max-pages", type=int, default=6, help="Pagine max per nicchia")
    mn.add_argument("--json", action="store_true")
    mn.set_defaults(handler=_new_harvest_cli)

    ns = commands.add_parser(
        "nuove-fonti",
        aliases=["new-sources"],
        help="Esegue in sequenza Google Books -> MusicBrainz -> eBay e salva un file unico di nuovi codici",
    )
    ns.add_argument(
        "-l", "--limit-per-source", type=int, default=200,
        help="Massimo nuovi codici per ciascuna sorgente",
    )
    ns.add_argument("--json", action="store_true")
    ns.set_defaults(handler=_new_harvest_cli)


def _new_harvest_cli(args: argparse.Namespace) -> int:
    from arbitrage.markets.product_harvest import (
        run_new_sources_harvest,
        run_product_harvest,
    )

    config = project_config(args.config)
    cmd = str(args.harvest_command)
    progress = lambda msg: print(msg, flush=True)  # noqa: E731

    if cmd == "nuove-fonti" or cmd == "new-sources":
        payload = run_new_sources_harvest(
            config,
            limit_per_source=max(0, int(args.limit_per_source)),
            progress=progress,
        )
    elif cmd == "googlebooks":
        payload = run_product_harvest(
            config, "googlebooks", limit=max(0, int(args.limit)),
            max_pages_per_query=max(1, int(args.max_pages)), progress=progress,
        )
    elif cmd == "musicbrainz":
        payload = run_product_harvest(
            config, "musicbrainz", limit=max(0, int(args.limit)),
            media_filter=args.media, max_pages_per_prefix=max(1, int(args.max_pages)),
            progress=progress,
        )
    elif cmd == "ebay":
        payload = run_product_harvest(
            config, "ebay", limit=max(0, int(args.limit)),
            get_item_budget=max(0, int(args.get_item_budget)),
            daily_getitem_cap=max(1, int(args.daily_cap)),
            max_pages_per_target=max(1, int(args.max_pages)),
            sort=args.sort, progress=progress,
        )
    elif cmd in {"medimops-niche", "medimops-niche-extra"}:
        payload = run_product_harvest(
            config, "medimops_niche", limit=max(0, int(args.limit)),
            tokens=args.niches or None, max_pages=max(1, int(args.max_pages)),
            progress=progress,
        )
    else:
        raise ValueError(f"Harvest command non riconosciuto: {cmd}")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        print("\n=== Riepilogo Harvesting ===")
        if "per_source" in payload:
            for src, data in payload["per_source"].items():
                print(f"  {src}: nuovi={data.get('new_items', 0)}" + (f" (errore: {data['error']})" if data.get("error") else ""))
            print(f"Totale codici nuovi unici: {payload.get('unique_new_codes')}")
            print(f"File unico per lo scan globale: {payload.get('batch_codes_file')}")
        else:
            print(f"Fonte: {payload.get('source')} | nuovi: {payload.get('new_items', 0)} | duplicati: {payload.get('duplicates', 0)}")
            if payload.get("market_counts"):
                print(f"Distribuzione mercati: {payload['market_counts']}")
            if payload.get("new_codes_file"):
                print(f"File nuovi codici: {payload['new_codes_file']}")
        print("Per cercare occasioni su tutti i prodotti Momox:")
        target_file = payload.get("batch_codes_file") or payload.get("new_codes_file")
        if target_file:
            print(f"  arbitrage scan \"{target_file}\"")
    return 0
