"""Comandi ``arbitrage codes``: registro trasversale dei codici."""

from __future__ import annotations

import argparse

from arbitrage.cli.common import print_json, project_config
from arbitrage.registry import CodeRegistry, DEFAULT_PATH, apply_triage, sync_registry


def register(subparsers: argparse._SubParsersAction) -> None:
    codes = subparsers.add_parser(
        "codes", help="Registro trasversale dei codici ISBN/EAN e stato di triage"
    )
    commands = codes.add_subparsers(dest="codes_command", required=True)

    sync = commands.add_parser(
        "sync",
        help="Importa nel registro tutte le fonti note e applica il triage",
    )
    sync.add_argument("--dry-run", action="store_true", help="Calcola senza salvare")
    sync.add_argument("--json", action="store_true", help="Stampa JSON")
    sync.set_defaults(handler=_sync)

    triage = commands.add_parser("triage", help="Ricalcola lo stato di triage dalle valutazioni")
    triage.add_argument("--dry-run", action="store_true", help="Calcola senza salvare")
    triage.add_argument("--json", action="store_true", help="Stampa JSON")
    triage.set_defaults(handler=_triage)

    status = commands.add_parser("status", help="Conteggi del registro per stato e mercato")
    status.add_argument("--json", action="store_true", help="Stampa JSON")
    status.set_defaults(handler=_status)

    export = commands.add_parser(
        "export", help="Esporta i codici del registro in CSV o TXT, con filtri"
    )
    export.add_argument("--output", required=True, help="File di destinazione")
    export.add_argument("--format", choices=["csv", "txt"], default="csv")
    export.add_argument("--state", help="Solo questo stato (new, candidate, watch, dormant, no_offer, error, discarded)")
    export.add_argument("--market", help="Solo questo mercato (books, cd, dvd, games, vinyl, unknown)")
    export.set_defaults(handler=_export)


def _sync(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    registry = CodeRegistry(DEFAULT_PATH)
    try:
        imported = sync_registry(config, registry)
        triage = apply_triage(config, registry)
        payload = {
            "dry_run": args.dry_run,
            "imported": imported,
            "triage": triage,
            "registry": registry.summary(),
        }
        if args.dry_run:
            registry.rollback()
        else:
            registry.commit()
    finally:
        registry.close()
    _print(payload, args.json)
    return 0


def _triage(args: argparse.Namespace) -> int:
    config = project_config(args.config)
    registry = CodeRegistry(DEFAULT_PATH)
    try:
        triage = apply_triage(config, registry)
        payload = {"dry_run": args.dry_run, "triage": triage}
        if args.dry_run:
            registry.rollback()
        else:
            registry.commit()
    finally:
        registry.close()
    _print(payload, args.json)
    return 0


def _status(args: argparse.Namespace) -> int:
    registry = CodeRegistry(DEFAULT_PATH)
    try:
        payload = registry.summary()
    finally:
        registry.close()
    _print(payload, args.json)
    return 0


def _export(args: argparse.Namespace) -> int:
    import csv
    from pathlib import Path

    registry = CodeRegistry(DEFAULT_PATH)
    try:
        rows = registry.export(state=args.state, market=args.market)
    finally:
        registry.close()
    target = Path(args.output).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if args.format == "txt":
        target.write_text("".join(f"{row['identifier']}\n" for row in rows), encoding="utf-8")
    else:
        fields = [
            "identifier", "market", "markets", "state", "next_review_at",
            "title", "sources", "first_seen_at", "last_seen_at", "discarded_reason",
        ]
        with target.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field) or "" for field in fields})
    print(f"Esportati {len(rows)} codici in {target}")
    return 0


def _print(payload: dict, as_json: bool) -> None:
    if as_json:
        print_json(payload)
        return
    if "imported" in payload:
        print("Fonti importate:")
        for item in payload["imported"]:
            print(
                f"  {item['source']}: nuovi {item['new']}, aggiornati {item['updated']}, "
                f"non validi {item['invalid']}"
            )
    triage = payload.get("triage")
    if triage:
        print("Triage:")
        for key in ("evaluated", "unchanged", "changed", "protected", "other_market", "missing"):
            print(f"  {key}: {triage[key]}")
        for transition, total in sorted(triage["transitions"].items()):
            print(f"    {transition}: {total}")
    registry = payload if "identifiers" in payload else payload.get("registry")
    if registry:
        print(f"Registro: {registry['path']}")
        print(f"  codici: {registry['identifiers']}")
        for state, total in sorted(registry["states"].items()):
            print(f"  stato {state}: {total}")
        for market, total in sorted(registry["markets"].items()):
            print(f"  mercato {market}: {total}")
    if payload.get("dry_run"):
        print("(dry-run: nessuna modifica salvata)")
