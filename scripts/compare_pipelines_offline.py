#!/usr/bin/env python3
"""Confronto end-to-end offline: pipeline legacy vs pipeline nuova.

Esegue ``data/legacy/app/test1.py`` (archiviato) e ``arbitrage`` sulle stesse
fixture registrate, poi confronta:

- valutazioni Momox (ISBN, stato, prezzo, titolo, tipo);
- annunci eBay/Vinted (query, URL, prezzo, spedizione, ISBN);
- occasioni (ISBN, URL, margine lordo, rapporto).

Non usa la rete e non tocca i database reali. Il confronto completo richiede
che le fixture coprano gli ISBN scelti: oggi eBay/Vinted sono registrati solo
per i due ISBN presenti nei rispettivi snapshot della baseline.

Uso:
    .venv/bin/python scripts/compare_pipelines_offline.py
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LEGACY_DIR = ROOT / "data" / "legacy" / "app"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(LEGACY_DIR))

os.environ.setdefault("MOMOX_API_TOKEN", "fixture-only")
os.environ.setdefault("EBAY_CLIENT_ID", "fixture-only")
os.environ.setdefault("EBAY_CLIENT_SECRET", "fixture-only")

from arbitrage.diagnostics.fixtures import FixtureStore, ReplaySession  # noqa: E402
from arbitrage.diagnostics.metrics import compare_listings, compare_valuations  # noqa: E402
from arbitrage.diagnostics.vinted_fixtures import ReplayVintedClient  # noqa: E402
from arbitrage.integrations.buyback.momox import MomoxClient as NewMomox  # noqa: E402
from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper as NewEbay  # noqa: E402
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper as NewVinted  # noqa: E402
from arbitrage.markets.books.pipeline import BooksPipeline  # noqa: E402
from arbitrage.markets.books.rules import BookRules, CostEstimates  # noqa: E402
from arbitrage.markets.books.valuation import BookValuationService  # noqa: E402
from arbitrage.storage.market import MarketDatabase  # noqa: E402

import test1 as legacy_pipeline  # noqa: E402
from book_business.buyback.momox import MomoxClient as LegacyMomox  # noqa: E402
from book_business.scrapers.market_source import EbayBrowseScraper as LegacyEbay  # noqa: E402
from vinted_connector.scraper_working import VintedBrowseScraper as LegacyVinted  # noqa: E402

MIN_PRICE = Decimal("6.50")
MIN_MARGIN = Decimal("4.00")
EBAY_LIMIT = 5
VINTED_PAGES = 1
VINTED_PER_PAGE = 96


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _queries(baseline: Path) -> list[str]:
    queries: set[str] = set()
    for name in ("ebay", "vinted"):
        snapshot = baseline / f"{name}_snapshot.json"
        if snapshot.is_file():
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            queries.update(str(row["query"]) for row in payload["records"])
    return sorted(queries)


class ReplayLegacyEbay(LegacyEbay):
    def __init__(self) -> None:
        super().__init__(
            session=ReplaySession(FixtureStore(BASELINE / "fixtures/ebay")),
            delay_range=(0.0, 0.0),
        )


def _legacy_vinted(**_kwargs: Any) -> Any:
    scraper = object.__new__(LegacyVinted)
    scraper.domain = "https://www.vinted.it"
    scraper.max_pages = VINTED_PAGES
    scraper.request_delay = 0
    scraper.per_page = VINTED_PER_PAGE
    scraper.client = ReplayVintedClient(FixtureStore(BASELINE / "fixtures/vinted"))
    return scraper


def _legacy_momox(**kwargs: Any) -> LegacyMomox:
    return LegacyMomox(
        session=ReplaySession(FixtureStore(BASELINE / "fixtures/momox")),
        min_delay=0.0,
        max_delay=0.0,
        retries=0,
    )


def _evaluate_legacy(dataset: Path, workdir: Path) -> dict[str, Any]:
    captured: dict[str, Any] = {}
    original_save = legacy_pipeline.save_opportunities

    def recording_save(path: Path, valuable_books: Any, listings_by_isbn: Any) -> None:
        captured["valuable_books"] = valuable_books
        captured["listings_by_isbn"] = listings_by_isbn
        original_save(path, valuable_books, listings_by_isbn)

    previous = (
        legacy_pipeline.MomoxClient,
        legacy_pipeline.EbayBrowseScraper,
        legacy_pipeline.VintedBrowseScraper,
        legacy_pipeline.save_opportunities,
    )
    legacy_pipeline.MomoxClient = _legacy_momox
    legacy_pipeline.EbayBrowseScraper = ReplayLegacyEbay
    legacy_pipeline.VintedBrowseScraper = _legacy_vinted
    legacy_pipeline.save_opportunities = recording_save

    argv = [
        "test1.py",
        str(dataset),
        "--no-extra-inputs",
        "--scrapers",
        "ebay",
        "vinted",
        "--limit",
        str(EBAY_LIMIT),
        "--vinted-max-pages",
        str(VINTED_PAGES),
        "--vinted-per-page",
        str(VINTED_PER_PAGE),
        "--momox-delay",
        "0",
        "--momox-max-delay",
        "0",
        "--momox-retries",
        "0",
        "--output",
        str(workdir / "legacy_results.json"),
        "--opportunities-output",
        str(workdir / "legacy_opportunities.txt"),
    ]
    previous_argv = sys.argv
    sys.argv = argv
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            legacy_pipeline.main()
    finally:
        sys.argv = previous_argv
        (
            legacy_pipeline.MomoxClient,
            legacy_pipeline.EbayBrowseScraper,
            legacy_pipeline.VintedBrowseScraper,
            legacy_pipeline.save_opportunities,
        ) = previous

    results = json.loads(
        (workdir / "legacy_results.json").read_text(encoding="utf-8")
    )["results"]
    opportunities = legacy_pipeline.collect_opportunities(
        captured["valuable_books"], captured["listings_by_isbn"]
    )
    return {
        "results": results,
        "valuable": sorted(captured["valuable_books"]),
        "opportunities": opportunities,
        "opportunities_text": (workdir / "legacy_opportunities.txt").read_text(
            encoding="utf-8"
        ),
    }


def _evaluate_new(dataset: Path, workdir: Path) -> tuple[Any, Any]:
    database = MarketDatabase(workdir / "books.db").initialize()
    momox = NewMomox(
        api_token="fixture-only",
        session=ReplaySession(FixtureStore(BASELINE / "fixtures/momox")),
        min_delay=0.0,
        max_delay=0.0,
        retries=0,
    )
    valuation = BookValuationService(database, momox, min_price=MIN_PRICE)
    scrapers = {
        "ebay": NewEbay(
            client_id="fixture-only",
            client_secret="fixture-only",
            session=ReplaySession(FixtureStore(BASELINE / "fixtures/ebay")),
            delay_range=(0.0, 0.0),
        ),
        "vinted": NewVinted(
            max_pages=VINTED_PAGES,
            request_delay=0.0,
            per_page=VINTED_PER_PAGE,
            client=ReplayVintedClient(FixtureStore(BASELINE / "fixtures/vinted")),
        ),
    }
    rules = BookRules(
        min_gross_margin=MIN_MARGIN,
        estimates=CostEstimates.from_values(
            inbound_shipping="0.00",
            outbound_shipping="2.50",
            marketplace_fee_percent="0.00",
            packaging="0.20",
        ),
    )
    pipeline = BooksPipeline(database, valuation, scrapers, rules)
    with contextlib.redirect_stdout(io.StringIO()):
        report = pipeline.run(dataset, limit=EBAY_LIMIT, export=False)
    return database, report


def _legacy_valuations(results: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "identifier": isbn,
            "status": record.get("status"),
            "price": None if record.get("price") is None else str(record["price"]),
            "title": record.get("title"),
            "item_type": record.get("item_type"),
            "error": record.get("error"),
        }
        for isbn, record in sorted(results.items())
    ]


def _cents(value: Any) -> str | None:
    if value is None:
        return None
    return f"{Decimal(str(value)).quantize(Decimal('0.01'))}"


def _legacy_listings(results: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for isbn, record in results.items():
        for item in record.get("listings", []) or []:
            rows.append(
                {
                    "query": isbn,
                    "identifier": item.get("isbn") or isbn,
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "price": _cents(item.get("price")),
                    "currency": item.get("currency"),
                    "shipping_cost": _cents(item.get("shipping_cost")),
                    "marketplace": item.get("marketplace"),
                }
            )
    return rows


def _legacy_opportunities(opportunities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "identifier": item["isbn"],
            "url": str(item["listing"].url),
            "buy_price": f"{item['listing'].price:.2f}",
            "buyback_price": f"{item['momox_price']:.2f}",
            "gross_margin": f"{item['margin']:.2f}",
            "ratio": f"{item['ratio']:.2f}",
        }
        for item in opportunities
    ]


def _compare_opportunities(
    before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> dict[str, Any]:
    old = {f"{row['identifier']}|{row['url']}": row for row in before}
    new = {f"{row['identifier']}|{row['url']}": row for row in after}
    field_changes = []
    for key in sorted(old.keys() & new.keys()):
        for field in ("buy_price", "buyback_price", "gross_margin", "ratio"):
            if old[key].get(field) != new[key].get(field):
                field_changes.append(
                    {
                        "key": key,
                        "field": field,
                        "before": old[key].get(field),
                        "after": new[key].get(field),
                    }
                )
    return {
        "summary": {
            "before": len(old),
            "after": len(new),
            "missing": len(old.keys() - new.keys()),
            "extra": len(new.keys() - old.keys()),
            "field_changes": len(field_changes),
        },
        "missing": sorted(old.keys() - new.keys()),
        "extra": sorted(new.keys() - old.keys()),
        "field_changes": field_changes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline-dir", type=Path, default=ROOT / "data/baseline/books"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "data/replay/books/pipelines_offline",
    )
    args = parser.parse_args()

    global BASELINE
    BASELINE = args.baseline_dir
    identifiers = _queries(BASELINE)
    if not identifiers:
        parser.error(f"Nessuno snapshot eBay/Vinted in {BASELINE}")

    output_dir: Path = args.output_dir
    with tempfile.TemporaryDirectory(prefix="gp-offline-compare-") as temporary:
        workdir = Path(temporary)
        dataset = workdir / "identifiers.txt"
        dataset.write_text("\n".join(identifiers) + "\n", encoding="utf-8")

        legacy = _evaluate_legacy(dataset, workdir)
        database, report = _evaluate_new(dataset, workdir)

        values = compare_valuations(
            _legacy_valuations(legacy["results"]), database.valuation_records()
        )
        listings = compare_listings(
            _legacy_listings(legacy["results"]), database.listing_records()
        )
        opportunities = _compare_opportunities(
            _legacy_opportunities(legacy["opportunities"]),
            database.opportunity_records(),
        )

        summary = {
            "dataset": identifiers,
            "legacy": {
                "valuable": legacy["valuable"],
                "valuations": len(legacy["results"]),
                "listings": len(_legacy_listings(legacy["results"])),
                "opportunities": len(legacy["opportunities"]),
            },
            "new": {
                "valuations": len(database.valuation_records()),
                "listings": len(database.listing_records()),
                "opportunities": len(database.opportunity_records()),
                "counts": report.counts,
            },
            "valuations": values,
            "listings": listings,
            "opportunities": opportunities,
        }
        _write_json(output_dir / "comparison.json", summary)
        (output_dir / "legacy_opportunities.txt").parent.mkdir(
            parents=True, exist_ok=True
        )
        (output_dir / "legacy_opportunities.txt").write_text(
            legacy["opportunities_text"], encoding="utf-8"
        )
        (output_dir / "new_opportunities.txt").write_text(
            "\n".join(
                f"[{row['marketplace']}] {row['identifier']} ({row['title']})\n"
                f"Link annuncio: {row['url']}\n"
                f"Prezzo Momox: €{row['buyback_price']}\n"
                f"Prezzo acquisto: €{row['buy_price']}\n"
                f"Margine lordo: €{row['gross_margin']}\n"
                f"Rapporto costo/Momox: {row['ratio']}\n"
                for row in database.opportunity_records()
            ).rstrip()
            + "\n",
            encoding="utf-8",
        )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


BASELINE = ROOT / "data/baseline/books"

if __name__ == "__main__":
    raise SystemExit(main())
