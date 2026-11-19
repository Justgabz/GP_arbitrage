#!/usr/bin/env python3
"""Riesegue il codice attuale sulle fixture, senza rete, e calcola i diff.

Uso:
    .venv/bin/python scripts/replay_baseline.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LEGACY_DIR = ROOT / "data" / "legacy" / "app"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(LEGACY_DIR))
sys.path.insert(0, str(ROOT / "scripts"))

from capture_baseline import _read_dataset, _write_json, capture_ebay, capture_momox, capture_vinted  # noqa: E402
from arbitrage.diagnostics.fixtures import FixtureStore, ReplaySession  # noqa: E402
from arbitrage.diagnostics.metrics import compare_listings, compare_valuations  # noqa: E402
from arbitrage.diagnostics.vinted_fixtures import ReplayVintedClient  # noqa: E402
from vinted_connector.scraper_working import VintedBrowseScraper  # noqa: E402

# Il replay non chiama la rete: queste credenziali fittizie servono solo a
# superare i controlli di configurazione degli adapter legacy.
os.environ.setdefault("MOMOX_API_TOKEN", "fixture-only")
os.environ.setdefault("EBAY_CLIENT_ID", "fixture-only")
os.environ.setdefault("EBAY_CLIENT_SECRET", "fixture-only")


def _records(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["records"]


def _vinted_replay_scraper(store: FixtureStore) -> VintedBrowseScraper:
    # Evita il costruttore del client esterno, che aprirebbe una sessione reale.
    scraper = object.__new__(VintedBrowseScraper)
    scraper.domain = "https://www.vinted.it"
    scraper.max_pages = 1
    scraper.request_delay = 0
    scraper.per_page = 96
    scraper.client = ReplayVintedClient(store)
    return scraper


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=ROOT / "data/baseline/books")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/replay/books")
    parser.add_argument(
        "--dataset", type=Path, default=ROOT / "tests/datasets/books_baseline.txt"
    )
    parser.add_argument("--fail-on-regression", action="store_true")
    args = parser.parse_args()
    baseline: Path = args.baseline_dir
    output: Path = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    regressions = 0
    summary: dict[str, Any] = {}

    momox_baseline = baseline / "momox_snapshot.json"
    if momox_baseline.is_file():
        result = capture_momox(
            _read_dataset(args.dataset),
            output / "momox_snapshot.json",
            FixtureStore(baseline / "fixtures/momox"),
            session=ReplaySession(FixtureStore(baseline / "fixtures/momox")),
        )
        diff = compare_valuations(_records(momox_baseline), result["records"])
        _write_json(output / "momox_diff.json", diff)
        summary["momox"] = diff["summary"]
        regressions += diff["summary"]["regressions"]

    for component in ("ebay", "vinted"):
        snapshot = baseline / f"{component}_snapshot.json"
        if not snapshot.is_file():
            continue
        identifiers = sorted({row["query"] for row in _records(snapshot)})
        if component == "ebay":
            result = capture_ebay(
                identifiers,
                output / "ebay_snapshot.json",
                FixtureStore(baseline / "fixtures/ebay"),
                5,
                session=ReplaySession(FixtureStore(baseline / "fixtures/ebay")),
            )
        else:
            result = capture_vinted(
                identifiers,
                output / "vinted_snapshot.json",
                FixtureStore(baseline / "fixtures/vinted"),
                1,
                scraper=_vinted_replay_scraper(FixtureStore(baseline / "fixtures/vinted")),
            )
        diff = compare_listings(_records(snapshot), result["records"])
        _write_json(output / f"{component}_diff.json", diff)
        summary[component] = diff["summary"]
        regressions += diff["summary"]["regressions"]

    _write_json(output / "replay_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not summary:
        parser.error(f"Nessuno snapshot trovato in {baseline}")
    return 1 if regressions and args.fail_on_regression else 0


if __name__ == "__main__":
    raise SystemExit(main())
