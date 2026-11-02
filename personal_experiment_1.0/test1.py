from __future__ import annotations

import argparse
import csv
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

from dotenv import load_dotenv

from book_business.buyback.base import ProviderConfigurationError
from book_business.buyback.momox import MomoxClient
from book_business.isbn import normalize_isbn
from book_business.models import Listing
from book_business.scrapers.market_source import EbayBrowseScraper, EbayConfigurationError
# TODO: Assicurati che l'import del tuo VintedScraper punti al file corretto
from vinted_connector.scraper_working import VintedBrowseScraper
from momox_connector.reverse_search import (
    evaluate_candidates,
    load_results,
    reset_all_results,
    reset_scraper_results,
    save_scraper_result,
)

MINIMUM_MARGIN = Decimal("4.00")


def merge_candidate_sources(
    input_paths: list[Path], potential_csv: Path, output_path: Path
) -> int:
    """Write unique ISBNs from text inputs and the extraction CSV."""
    seen_isbns: set[str] = set()
    seen_invalid_lines: set[str] = set()
    count = 0

    def write_candidate(
        destination: TextIO, raw_isbn: str, title: str = ""
    ) -> None:
        nonlocal count
        isbn = normalize_isbn(raw_isbn)
        if isbn is None:
            invalid_line = f"{raw_isbn} | {title}" if title else raw_isbn
            if invalid_line and invalid_line not in seen_invalid_lines:
                destination.write(f"{invalid_line}\n")
                seen_invalid_lines.add(invalid_line)
            return
        if isbn in seen_isbns:
            return
        destination.write(f"{isbn} | {title}\n" if title else f"{isbn}\n")
        seen_isbns.add(isbn)
        count += 1

    with output_path.open("w", encoding="utf-8") as destination:
        for input_path in input_paths:
            if not input_path.is_file():
                raise FileNotFoundError(f"File titoli e ISBN non trovato: {input_path}")
            with input_path.open(encoding="utf-8") as source:
                for line in source:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "|" in line:
                        raw_isbn, title = (
                            part.strip() for part in line.split("|", maxsplit=1)
                        )
                    else:
                        raw_isbn, title = line, ""
                    write_candidate(destination, raw_isbn, title)

        if potential_csv.is_file():
            with potential_csv.open(encoding="utf-8", newline="") as source:
                reader = csv.DictReader(source)
                if not reader.fieldnames or "isbn13" not in reader.fieldnames:
                    raise ValueError(
                        f"Il CSV dei libri potenziali non contiene la colonna 'isbn13': "
                        f"{potential_csv}"
                    )
                for row in reader:
                    raw_isbn = (row.get("isbn13") or "").strip()
                    if not raw_isbn:
                        continue
                    title = (row.get("titolo") or "").strip()
                    write_candidate(destination, raw_isbn, title)
        else:
            print(f"[!] CSV dei libri potenziali non trovato, salto: {potential_csv}")

    return count


def find_cheapest_listings(
    valuable_books: dict[str, list[Decimal | str]],
    scrapers: dict[str, Any],
    limit: int = 200,
    output_path: Path | None = None,
    force_search: bool = False,
) -> dict[str, Listing]:
    """Find or reuse the lowest-priced listing for each valued book."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if output_path is None:
        output_path = Path(__file__).with_name("momox_connector") / "momox_results.json"

    cheapest_listings: dict[str, Listing] = {}
    saved_results = load_results(output_path)

    for isbn, momox_data in valuable_books.items():
        title = str(momox_data[1])
        print(f"\n[*] Ricerca globale per ISBN {isbn} ({title})...")
        saved_book = saved_results.get(isbn, {})
        searched_scrapers = set(saved_book.get("scrapers_searched", []))
        all_matching_listings: list[Listing] = []
        best_listings: dict[str, dict[str, str | None]] = saved_book.get(
            "best_listings", {}
        )
        all_matching_listings.extend(
            _listing_from_json(listing) for listing in best_listings.values()
        )
        cached_listing = saved_book.get("best_listing")
        if cached_listing is not None and not best_listings:
            all_matching_listings.append(_listing_from_json(cached_listing))

        pending_scrapers = {
            name: scraper
            for name, scraper in scrapers.items()
            if force_search or name not in searched_scrapers
        }
        if not pending_scrapers:
            print(f"[=] Ricerca scraper già completata per {isbn}; uso il risultato salvato.")

        _save_scraper_state(
            output_path,
            isbn,
            valuable_books,
            scrapers,
            searched_scrapers,
            all_matching_listings,
            best_listings,
        )

        for scraper_name, scraper in pending_scrapers.items():
            print(f"    -> Interrogazione {scraper.__class__.__name__}...")

            if isinstance(scraper, EbayBrowseScraper):
                listings = scraper.search(
                    max_price=None,
                    limit=limit,
                    query=isbn,
                    sort="price",
                )
                valid_listings = [listing for listing in listings if listing.isbn == isbn]
            else:
                listings = scraper.search(query=isbn, max_price=None)
                valid_listings = [
                    Listing(
                        title=listing.title,
                        url=listing.url,
                        price=listing.price,
                        currency=listing.currency,
                        isbn=isbn,
                        shipping_cost=listing.shipping_cost,
                        marketplace=listing.marketplace,
                    )
                    for listing in listings
                ]

            all_matching_listings.extend(valid_listings)
            if valid_listings:
                previous_best = best_listings.get(scraper_name)
                scraper_listings = list(valid_listings)
                if previous_best is not None:
                    scraper_listings.append(_listing_from_json(previous_best))
                best_listings[scraper_name] = _listing_to_json(
                    min(scraper_listings, key=lambda listing: listing.price)
                )
            searched_scrapers.add(scraper_name)
            _save_scraper_state(
                output_path,
                isbn,
                valuable_books,
                scrapers,
                searched_scrapers,
                all_matching_listings,
                best_listings,
            )

        if not all_matching_listings:
            print(f"[-] Nessun annuncio trovato per {isbn} su nessuna piattaforma.")
        else:
            cheapest = min(all_matching_listings, key=lambda listing: listing.price)
            cheapest_listings[isbn] = cheapest

        if not all_matching_listings:
            continue

        shipping = (
            f"€{cheapest.shipping_cost:.2f}"
            if cheapest.shipping_cost is not None
            else "non indicata"
        )
        print(
            f"[v] {cheapest.marketplace} | {cheapest.title} | €{cheapest.price:.2f} "
            f"| spedizione {shipping} | {cheapest.url}"
        )

    return cheapest_listings


def _listing_to_json(listing: Listing) -> dict[str, str | None]:
    return {
        "title": listing.title,
        "url": str(listing.url),
        "price": str(listing.price),
        "currency": listing.currency,
        "isbn": listing.isbn,
        "shipping_cost": (
            str(listing.shipping_cost) if listing.shipping_cost is not None else None
        ),
        "marketplace": listing.marketplace,
    }


def _listing_from_json(data: dict[str, Any]) -> Listing:
    return Listing(
        title=data["title"],
        url=data["url"],
        price=Decimal(data["price"]),
        currency=data["currency"],
        isbn=data["isbn"],
        shipping_cost=(
            Decimal(data["shipping_cost"])
            if data["shipping_cost"] is not None
            else None
        ),
        marketplace=data["marketplace"],
    )


def _save_scraper_state(
    output_path: Path,
    isbn: str,
    valuable_books: dict[str, list[Decimal | str]],
    scrapers: dict[str, Any],
    searched_scrapers: set[str],
    listings: list[Listing],
    best_listings: dict[str, dict[str, str | None]],
) -> None:
    complete = set(scrapers).issubset(searched_scrapers)
    best_listing = (
        min(listings, key=lambda listing: listing.price) if listings else None
    )
    momox_price = Decimal(str(valuable_books[isbn][0]))
    has_profit = (
        best_listing is not None
        and best_listing.currency.upper() == "EUR"
        and momox_price - best_listing.price > MINIMUM_MARGIN
    )
    save_scraper_result(
        output_path,
        isbn,
        valutato=complete,
        esito=(
            "In Attesa"
            if not complete
            else "Profitto"
            if has_profit
            else "Nessun Profitto"
        ),
        scrapers_searched=sorted(searched_scrapers),
        best_listing=_listing_to_json(best_listing) if best_listing else None,
        best_listings=best_listings,
    )


def save_opportunities(
    output_path: Path,
    valuable_books: dict[str, list[Decimal | str]],
    cheapest_listings: dict[str, Listing],
) -> None:
    lines = [
        f"# Occasioni con margine lordo superiore a €{MINIMUM_MARGIN:.2f} (spedizione esclusa).",
        "",
    ]
    opportunity_count = 0

    for isbn, listing in cheapest_listings.items():
        momox_price = Decimal(str(valuable_books[isbn][0]))
        margin = momox_price - listing.price
        if listing.currency.upper() != "EUR" or margin <= MINIMUM_MARGIN:
            continue

        opportunity_count += 1
        lines.extend(
            [
                f"[{listing.marketplace}] {isbn} ({listing.title})",
                f"Link annuncio: {listing.url}",
                f"Prezzo Momox: €{momox_price:.2f}",
                f"Prezzo acquisto: €{listing.price:.2f}",
                f"Margine lordo: €{margin:.2f}",
                "",
            ]
        )

    if opportunity_count == 0:
        lines.append("Nessuna occasione trovata.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Trova l'annuncio meno caro per gli ISBN valutati da Momox aggregando più marketplace."
    )
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=Path(__file__).with_name("estrazione_libri") / "isbn_candidates.txt",
        help="File con un ISBN per riga (accetta anche il formato legacy 'ISBN | Titolo').",
    )
    parser.add_argument(
        "--scrapers",
        nargs="+",
        choices=["vinted", "ebay"],
        default=["vinted", "ebay"],
        help="Marketplace da scansionare (es. --scrapers vinted ebay). L'ordine definisce la priorità a parità di prezzo.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=200,
        help="Numero massimo di annunci per piattaforma da esaminare.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).with_name("momox_connector") / "momox_results.json",
        help="File JSON dove salvare e riutilizzare i risultati Momox.",
    )
    parser.add_argument(
        "--opportunities-output",
        type=Path,
        default=Path(__file__).with_name("occasioni.txt"),
        help="File dove salvare gli annunci con margine lordo superiore a €4.00.",
    )
    parser.add_argument(
        "--reevaluate",
        action="store_true",
        help="Rivaluta Momox e ripete le ricerche marketplace anche per gli ISBN già cercati.",
    )
    parser.add_argument(
        "--retry-errors",
        action="store_true",
        help="Riprova solo gli ISBN con un errore Momox salvato; --reevaluate rivaluta tutti.",
    )
    parser.add_argument(
        "--reset-status",
        action="store_true",
        help="Azzera solo i risultati degli scraper, mantenendo le valutazioni Momox.",
    )
    parser.add_argument(
        "--reset-all",
        action="store_true",
        help="Azzera l'intero archivio Momox e scraper prima di eseguire le ricerche.",
    )
    args = parser.parse_args()
    
    if args.limit < 1:
        parser.error("--limit deve essere almeno 1.")

    if args.reset_status or args.reset_all:
        if not args.input.is_file():
            parser.error(f"File titoli e ISBN non trovato: {args.input}")
        if args.input.resolve() == args.output.resolve():
            parser.error("Il file di output deve essere diverso dal file di input.")
        try:
            if args.reset_all:
                reset_all_results(args.output)
                print(f"[!] Archivio Momox e scraper azzerato: {args.output}")
            else:
                reset_scraper_results(args.output)
                print(f"[!] Risultati degli scraper azzerati: {args.output}")
        except (OSError, ValueError) as exc:
            parser.error(str(exc))

    load_dotenv()

    default_input = Path(__file__).with_name("estrazione_libri") / "isbn_candidates.txt"
    potential_csv = (
        Path(__file__).with_name("estrazione_libri") / "isbn_potenziali.csv"
    )
    input_paths = list(
        dict.fromkeys(
            path.resolve()
            for path in (args.input, default_input)
        )
    )

    try:
        with tempfile.TemporaryDirectory(prefix="gp-arbitrage-isbns-") as temp_dir:
            merged_input = Path(temp_dir) / "isbn_candidates_merged.txt"
            isbn_count = merge_candidate_sources(
                input_paths, potential_csv, merged_input
            )
            print(
                f"[*] {isbn_count} ISBN univoci raccolti da "
                f"{', '.join(str(path) for path in input_paths)}"
                f" e {potential_csv}"
            )

            # 1. Valutazione Momox: gli ISBN già valutati vengono riutilizzati
            # dal file dei risultati, salvo richiesta esplicita di rivalutazione.
            valuable_books = evaluate_candidates(
                merged_input,
                MomoxClient(),
                output_path=args.output,
                reevaluate=args.reevaluate or args.reset_all,
                retry_errors=args.retry_errors,
            )
        
        if not valuable_books:
            save_opportunities(args.opportunities_output, {}, {})
            print(f"\nOccasioni salvate in: {args.opportunities_output}")
            print("\nNessun libro con offerta Momox superiore a €8.00.")
            return 0

        # 2. Inizializzazione dinamica degli scraper scelti dalla CLI
        active_scrapers: dict[str, Any] = {}
        if "vinted" in args.scrapers:
            active_scrapers["vinted"] = VintedBrowseScraper()
        if "ebay" in args.scrapers:
            active_scrapers["ebay"] = EbayBrowseScraper()

        if not active_scrapers:
            parser.error("Devi selezionare almeno uno scraper.")

        # 3. Ricerca aggregata
        cheapest_listings = find_cheapest_listings(
            valuable_books,
            active_scrapers,
            limit=args.limit,
            output_path=args.output,
            force_search=args.reevaluate or args.reset_all,
        )
        save_opportunities(
            args.opportunities_output,
            valuable_books,
            cheapest_listings,
        )
        
    except (
        EbayConfigurationError,
        FileNotFoundError,
        OSError,
        ProviderConfigurationError,
        ValueError,
    ) as exc:
        parser.error(str(exc))

    print(f"\nOccasioni salvate in: {args.opportunities_output}")
    print("\n--- OPPORTUNITÀ DI ARBITRAGGIO CON MARGINE SUPERIORE A €4.00 ---")
    for isbn, listing in cheapest_listings.items():
        momox_price = Decimal(str(valuable_books[isbn][0]))
        title = str(valuable_books[isbn][1])
        
        # Calcolo base del margine lordo (escluse spedizioni)
        margine_lordo = momox_price - listing.price
        if listing.currency.upper() != "EUR" or margine_lordo <= MINIMUM_MARGIN:
            continue
        
        print(
            f"[{listing.marketplace}] {isbn} ({title}):\n"
            f"  -> Momox paga: €{momox_price:.2f}\n"
            f"  -> Acquisto:   €{listing.price:.2f}\n"
            f"  -> Margine:    €{margine_lordo:.2f}\n"
            f"  -> URL:        {listing.url}\n"
        )
        
    return 0


if __name__ == "__main__":
    raise SystemExit(main())