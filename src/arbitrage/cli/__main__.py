"""Entry point ``arbitrage``: diagnostica e confronto degli snapshot."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sqlite3
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from arbitrage.cli import books as books_cli
from arbitrage.cli import business as business_cli
from arbitrage.cli import codes as codes_cli
from arbitrage.cli import dashboard as dashboard_cli
from arbitrage.cli import db as db_cli
from arbitrage.cli import discovery as discovery_cli
from arbitrage.cli import harvest as harvest_cli
from arbitrage.cli import media as media_cli
from arbitrage.core.config import ConfigError
from arbitrage.diagnostics.metrics import (
    compare_listings,
    compare_valuations,
    summarize_valuations,
)
from arbitrage.integrations.buyback.base import ProviderError
from arbitrage.integrations.net.http import MarketplaceError

ROOT = Path(__file__).resolve().parents[3]
LEGACY_DIR = ROOT


def _read_records(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    records = data.get("records") if isinstance(data, dict) else data
    if not isinstance(records, list):
        raise ValueError(f"{path}: atteso un array o un oggetto con chiave 'records'")
    return records


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _doctor(_: argparse.Namespace) -> int:
    print(f"Radice progetto: {ROOT}")
    print(f"Python: {sys.version.split()[0]}")
    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        load_dotenv(LEGACY_DIR / ".env")
    modules = (
        "arbitrage.core.config",
        "arbitrage.core.models",
        "arbitrage.storage.market",
        "arbitrage.storage.business",
        "arbitrage.storage.business_registry",
        "arbitrage.markets.media.pipeline",
        "arbitrage.markets.discovery.scan_runner",
        "arbitrage.markets.catalog_harvest",
        "arbitrage.integrations.catalogs.medimops",
        "arbitrage.dashboard.service",
    )
    failures = 0
    for module in modules:
        try:
            importlib.import_module(module)
        except Exception as exc:  # diagnostica: deve mostrare ogni modulo rotto
            failures += 1
            print(f"[FAIL] import {module}: {type(exc).__name__}: {exc}")
        else:
            print(f"[ OK ] import {module}")
    for variable in ("MOMOX_API_TOKEN", "EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET"):
        configured = bool(os.getenv(variable, "").strip())
        print(f"[{' OK ' if configured else 'INFO'}] {variable}: {'presente' if configured else 'non caricata'}")
    print("Le credenziali non vengono stampate né copiate negli snapshot.")
    return 1 if failures else 0


def _summarize(args: argparse.Namespace) -> int:
    records = _read_records(args.snapshot)
    print(json.dumps(summarize_valuations(records), ensure_ascii=False, indent=2))
    return 0


def _compare(args: argparse.Namespace) -> int:
    result = compare_valuations(
        _read_records(args.before),
        _read_records(args.after),
        price_tolerance=args.tolerance,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.output:
        _write_json(args.output, result)
    return 1 if result["summary"]["regressions"] and args.fail_on_regression else 0


def _compare_listings(args: argparse.Namespace) -> int:
    result = compare_listings(_read_records(args.before), _read_records(args.after))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.output:
        _write_json(args.output, result)
    return 1 if result["summary"]["regressions"] and args.fail_on_regression else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arbitrage", description=__doc__)
    parser.add_argument(
        "--config",
        help="File TOML alternativo (default: config/arbitrage.toml o ARBITRAGE_CONFIG)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="Controlla import e configurazione locale")
    doctor.set_defaults(handler=_doctor)

    db_cli.register(subparsers)
    codes_cli.register(subparsers)
    books_cli.register(subparsers)
    media_cli.register(subparsers)
    discovery_cli.register(subparsers)
    business_cli.register(subparsers)
    dashboard_cli.register(subparsers)
    harvest_cli.register(subparsers)

    bench = subparsers.add_parser("bench", help="Metriche e confronti tra snapshot")
    bench_subparsers = bench.add_subparsers(dest="bench_command", required=True)

    summarize = bench_subparsers.add_parser("summarize", help="Riepiloga uno snapshot Momox")
    summarize.add_argument("snapshot", type=Path)
    summarize.set_defaults(handler=_summarize)

    compare = bench_subparsers.add_parser("compare", help="Confronta due snapshot Momox")
    compare.add_argument("before", type=Path, help="Snapshot di riferimento")
    compare.add_argument("after", type=Path, help="Snapshot della versione da verificare")
    compare.add_argument("--output", type=Path, help="Salva il diff in JSON")
    compare.add_argument(
        "--tolerance",
        type=Decimal,
        default=Decimal("0"),
        help="Differenza di prezzo ignorata, in EUR (default: 0)",
    )
    compare.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="Esce con codice 1 se un'offerta diventa no_offer/error",
    )
    compare.set_defaults(handler=_compare)

    compare_items = bench_subparsers.add_parser(
        "compare-listings", help="Confronta due snapshot di annunci marketplace"
    )
    compare_items.add_argument("before", type=Path)
    compare_items.add_argument("after", type=Path)
    compare_items.add_argument("--output", type=Path)
    compare_items.add_argument("--fail-on-regression", action="store_true")
    compare_items.set_defaults(handler=_compare_listings)
    return parser


def run(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "config"):
        args.config = None
    if hasattr(args, "tolerance") and args.tolerance < 0:
        parser.error("--tolerance non può essere negativa")
    try:
        return int(args.handler(args))
    except (
        ConfigError,
        MarketplaceError,
        ProviderError,
        OSError,
        ValueError,
        InvalidOperation,
        json.JSONDecodeError,
        sqlite3.Error,
    ) as exc:
        parser.error(str(exc))
    return 2


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
