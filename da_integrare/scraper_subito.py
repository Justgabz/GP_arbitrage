"""CLI standalone per testare lo scraper Subito integrato nel package."""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

# Risale fino alla root del progetto (cerca la cartella 'src')
current = Path(__file__).resolve()
project_root = next((p for p in current.parents if (p / "src").is_dir()), current.parent)
src_dir = project_root / "src"
if src_dir.is_dir() and str(src_dir) not in sys.path:
    sys.path.insert(0, str(src_dir))

from arbitrage.integrations.marketplaces.subito import SubitoScraper  # noqa: E402


if __name__ == "__main__":
    import argparse
    from dotenv import load_dotenv

    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s | %(message)s",
    )
    load_dotenv(project_root / ".env")

    from arbitrage.integrations.enrichment.product_lookup import resolve_title

    parser = argparse.ArgumentParser(description="Test standalone SubitoScraper")
    parser.add_argument(
        "target", nargs="?", default="elden ring ps5", help="EAN/ISBN oppure query testuale"
    )
    parser.add_argument("-l", "--limit", type=int, default=10, help="Numero massimo risultati")
    parser.add_argument(
        "-s", "--shippable", action="store_true", help="Solo annunci con spedizione"
    )
    parser.add_argument(
        "-c", "--category", type=str, default=None, help="ID categoria Subito (es. 37 per Libri)"
    )
    args = parser.parse_args()

    is_code = bool(re.fullmatch(r"\d[\dXx-]{7,}", args.target.strip()))

    with SubitoScraper(title_resolver=resolve_title) as scraper:
        if is_code:
            risultati = scraper.search_by_code(
                args.target.strip(),
                limit=args.limit,
                category=args.category,
                shippable_only=args.shippable,
            )
        else:
            risultati = scraper.search_by_query(
                args.target.strip(),
                limit=args.limit,
                category=args.category,
                shippable_only=args.shippable,
            )

    print(f"\n[*] Trovati {len(risultati)} annunci validi:")
    for ad in risultati:
        prezzo = f"{ad.price:.2f} €" if ad.price is not None else "N/D"
        print(
            f"[{prezzo}] {ad.title} | Sped: {ad.shippable} | "
            f"Query: {ad.matched_query!r} | {ad.url}"
        )
