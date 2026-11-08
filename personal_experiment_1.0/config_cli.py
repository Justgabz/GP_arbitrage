"""Piccola CLI per leggere e validare ``config/settings.toml``.

Esempi:
    python config_cli.py validate
    python config_cli.py show
    python config_cli.py path
    python config_cli.py get momox.search_min_price
    python config_cli.py get revaluation.tiers.0.days
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

from book_business.config import ConfigError, config_path, get_settings


def _get_value(settings: BaseModel, dotted_key: str):
    value = settings
    for part in dotted_key.split("."):
        if isinstance(value, BaseModel):
            if not hasattr(value, part):
                raise KeyError(dotted_key)
            value = getattr(value, part)
        elif isinstance(value, dict):
            if part not in value:
                raise KeyError(dotted_key)
            value = value[part]
        elif isinstance(value, list):
            try:
                value = value[int(part)]
            except (ValueError, IndexError) as exc:
                raise KeyError(dotted_key) from exc
        else:
            raise KeyError(dotted_key)
    return value


def _print_value(value) -> None:
    if isinstance(value, BaseModel):
        print(json.dumps(value.model_dump(mode="json"), indent=2, ensure_ascii=False))
    elif isinstance(value, list) and any(isinstance(item, BaseModel) for item in value):
        print(
            json.dumps(
                [
                    item.model_dump(mode="json") if isinstance(item, BaseModel) else item
                    for item in value
                ],
                indent=2,
                ensure_ascii=False,
            )
        )
    elif isinstance(value, Decimal):
        print(f"{value:.2f}")
    elif isinstance(value, (str, int, float, bool, Path)):
        print(value)
    else:
        print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Legge e valida la configurazione di GP Arbitrage."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate", help="Valida il file di configurazione.")
    subparsers.add_parser("show", help="Mostra tutta la configurazione effettiva.")
    subparsers.add_parser("path", help="Mostra il percorso del file usato.")
    get_parser = subparsers.add_parser("get", help="Legge un singolo valore.")
    get_parser.add_argument("key", help="Chiave puntata, es. momox.search_min_price")
    args = parser.parse_args()

    if args.command == "path":
        print(config_path())
        return 0

    try:
        settings = get_settings()
    except ConfigError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 2

    if args.command == "validate":
        print(f"Configurazione valida: {config_path()}")
        return 0

    if args.command == "show":
        print(json.dumps(settings.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return 0

    try:
        value = _get_value(settings, args.key)
    except KeyError:
        print(f"[!] Chiave non trovata: {args.key}", file=sys.stderr)
        return 2
    _print_value(value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
