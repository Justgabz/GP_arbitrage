"""Scrive lo stato di triage nel registry dei codici (data/registry/codes.db).

Uso:
    .venv/bin/python scripts/triage_apply.py --dry-run
    .venv/bin/python scripts/triage_apply.py --apply

Equivalente a ``arbitrage codes triage``. Vedi docs/GESTIONE_CODICI.md.
"""

from __future__ import annotations

import argparse
import json

from arbitrage.core.config import load_config
from arbitrage.registry import CodeRegistry, DEFAULT_PATH, apply_triage


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    config = load_config()
    registry = CodeRegistry(DEFAULT_PATH)
    try:
        summary = apply_triage(config, registry)
        if args.apply:
            registry.commit()
        else:
            registry.rollback()
    finally:
        registry.close()
    print(json.dumps({"dry_run": not args.apply, **summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
