from __future__ import annotations

import argparse
import os

from dotenv import load_dotenv

from book_business.scrapers.market_source import EbayBrowseScraper, EbayConfigurationError


def _show_progress(message: str) -> None:
    print(f"[eBay] {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Cerca libri usati tramite eBay Browse API.")
    parser.add_argument("--query", default="libri", help="Parole chiave eBay.")
    parser.add_argument("--min-price", type=float, default=0.0, help="Prezzo minimo in EUR.")
    parser.add_argument("--max-price", type=float, default=5.0, help="Prezzo massimo in EUR.")
    parser.add_argument("--limit", type=int, default=20, help="Numero massimo di annunci da restituire.")
    parser.add_argument(
        "--category-ids",
        default="",
        help="ID categoria eBay (anche più ID separati da virgola; vuoto per nessun filtro).",
    )
    parser.add_argument("--currency", default="EUR", help="Valuta del prezzo; vuoto per tutte.")
    parser.add_argument("--condition", default="USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE", help="Condizione eBay; vuoto per tutte.")
    parser.add_argument(
        "--buying-option",
        action="append",
        dest="buying_options",
        help="Opzione d'acquisto (ripetibile, ad es. FIXED_PRICE o AUCTION).",
    )
    parser.add_argument("--sort", default="bestMatch", help="Ordinamento eBay; vuoto per quello predefinito.")
    parser.add_argument(
        "--environment",
        choices=("production", "sandbox"),
        help="Ambiente eBay; se omesso legge EBAY_ENVIRONMENT.",
    )
    args = parser.parse_args()
    if args.min_price < 0 or args.max_price < args.min_price or args.limit < 1:
        parser.error("I prezzi devono rispettare 0 <= --min-price <= --max-price e --limit deve essere >= 1.")

    load_dotenv()
    try:
        scraper = EbayBrowseScraper(
            marketplace_id=os.getenv("EBAY_MARKETPLACE_ID", "EBAY_IT"),
            environment=args.environment,
            progress_callback=_show_progress,
        )
        listings = scraper.search(
            args.max_price,
            args.limit,
            args.query,
            min_price=args.min_price,
            category_ids=args.category_ids or None,
            currency=args.currency or None,
            condition=args.condition or None,
            buying_options=tuple(args.buying_options or ["FIXED_PRICE"]),
            sort=args.sort or None,
        )
    except (EbayConfigurationError, ValueError) as exc:
        parser.error(str(exc))

    print(f"Annunci validi trovati: {len(listings)}")
    for listing in listings:
        shipping = (
            f"€{listing.shipping_cost:.2f}"
            if listing.shipping_cost is not None
            else "non indicata"
        )
        print(
            f"{listing.isbn} | €{listing.price:.2f} | spedizione {shipping} "
            f"| {listing.title} | {listing.url}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
