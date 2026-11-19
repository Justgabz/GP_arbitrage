#!/usr/bin/env python3
"""Migra ``momox_results.json`` nel database SQLite del mercato.

Il file legacy non viene modificato. Usa ``--dry-run`` per vedere i conteggi
senza scrivere nulla.

Esempio:
    .venv/bin/python scripts/migrate_legacy.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arbitrage.core.config import ConfigError, load_config  # noqa: E402
from arbitrage.storage.market import (  # noqa: E402
    MarketDatabase,
    legacy_result_summary,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="File TOML alternativo")
    parser.add_argument("--source", help="File legacy (default: configurazione)")
    parser.add_argument("--database", help="Database di destinazione (default: configurazione)")
    parser.add_argument("--market", default="books")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
        source = Path(args.source) if args.source else config.paths.legacy_results
        preview = legacy_result_summary(source)
        if args.dry_run:
            payload = {"dry_run": True, "source": str(source), "detected": preview}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        config.ensure_directories()
        database = MarketDatabase(args.database or config.market_database(args.market))
        database.initialize()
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
        payload = {
            "dry_run": False,
            "source": str(source),
            "database": str(database.path),
            "detected": preview,
            "imported": imported,
            "consistency": {
                "expected": expected,
                "actual": actual,
                "status_matches": expected == actual,
            },
            "before": before,
            "after": after,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if expected == actual else 1
    except (ConfigError, OSError, ValueError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
