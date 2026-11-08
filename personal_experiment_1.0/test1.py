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
from book_business.config import get_settings
from book_business.isbn import normalize_isbn
from book_business.models import Listing
from book_business.scrapers.market_source import EbayBrowseScraper, EbayConfigurationError
# TODO: Assicurati che l'import del tuo VintedScraper punti al file corretto
from vinted_connector.scraper_working import VintedBrowseScraper
from momox_connector.momox_search import (
    evaluate_candidates,
    load_results,
    reset_all_results,
    reset_scraper_results,
    save_scraper_result,
)

SETTINGS = get_settings()
MINIMUM_MARGIN = SETTINGS.opportunities.min_gross_margin


def merge_candidate_sources(
    input_paths: list[Path], potential_csv: Path | None, output_path: Path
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

        if potential_csv is not None and potential_csv.is_file():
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
        elif potential_csv is not None:
            print(f"[!] CSV dei libri potenziali non trovato, salto: {potential_csv}")

    return count


def find_listings(
    valuable_books: dict[str, list[Decimal | str]],
    scrapers: dict[str, Any],
    limit: int = 200,
    output_path: Path | None = None,
    force_search: bool = False,
) -> dict[str, list[Listing]]:
    """Find or reuse every matching listing for each valued book."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if output_path is None:
        output_path = SETTINGS.paths.results

    listings_by_isbn: dict[str, list[Listing]] = {}
    saved_results = load_results(output_path)

    for isbn, momox_data in valuable_books.items():
        title = str(momox_data[1])
        saved_book = saved_results.get(isbn, {})
        item_type = saved_book.get("item_type") or ("book" if isbn.startswith(("978", "979")) else "unknown")
        if item_type != "book":
            print(f"[=] Salto {isbn}: è un elemento '{item_type}', non un libro.")
            continue
        print(f"\n[*] Ricerca globale per ISBN {isbn} ({title})...")
        searched_scrapers = set(saved_book.get("scrapers_searched", []))
        all_matching_listings: list[Listing] = []
        best_listings: dict[str, dict[str, str | None]] = saved_book.get(
            "best_listings", {}
        )
        cached_listings = saved_book.get("listings")
        if cached_listings:
            all_matching_listings.extend(
                _listing_from_json(listing) for listing in cached_listings
            )
        else:
            all_matching_listings.extend(
                _listing_from_json(listing) for listing in best_listings.values()
            )
            cached_listing = saved_book.get("best_listing")
            if cached_listing is not None and not best_listings:
                all_matching_listings.append(_listing_from_json(cached_listing))
        all_matching_listings = _unique_listings(all_matching_listings)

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

            # DOPO (CORRETTO ED EFFICIENTE):
            if isinstance(scraper, EbayBrowseScraper):
                raw_listings = scraper.search(
                    max_price=None,
                    limit=limit,
                    query=isbn,
                    sort="price",
                    require_isbn=False,  # Nessuna chiamata HTTP extra ai dettagli
                )
                valid_listings = [
                    Listing(
                        title=item.title,
                        url=str(item.url),
                        price=item.price,
                        currency=item.currency,
                        isbn=isbn,
                        shipping_cost=item.shipping_cost,
                        marketplace="eBay",
                    )
                    for item in raw_listings
                ]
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

            all_matching_listings = _unique_listings(
                [*all_matching_listings, *valid_listings]
            )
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
            listings_by_isbn[isbn] = all_matching_listings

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

    return listings_by_isbn


def _unique_listings(listings: list[Listing]) -> list[Listing]:
    unique: dict[str, Listing] = {}
    for listing in listings:
        unique[str(listing.url)] = listing
    return list(unique.values())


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
    has_profit = any(
        listing.currency.upper() == "EUR"
        and momox_price - listing.price > MINIMUM_MARGIN
        for listing in listings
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
        listings=[_listing_to_json(listing) for listing in listings],
    )


def collect_opportunities(
    valuable_books: dict[str, list[Decimal | str]],
    listings_by_isbn: dict[str, list[Listing]],
) -> list[dict[str, Any]]:
    """Raccoglie le occasioni e le ordina per rapporto costo/valutazione Momox."""
    opportunities: list[dict[str, Any]] = []

    for isbn, listings in listings_by_isbn.items():
        momox_price = Decimal(str(valuable_books[isbn][0]))
        title = str(valuable_books[isbn][1])
        if momox_price <= 0:
            continue
        for listing in listings:
            if listing.currency.upper() != "EUR":
                continue
            margin = momox_price - listing.price
            if margin <= MINIMUM_MARGIN:
                continue

            opportunities.append(
                {
                    "isbn": isbn,
                    "title": title,
                    "listing": listing,
                    "momox_price": momox_price,
                    "margin": margin,
                    "ratio": listing.price / momox_price,
                }
            )

    # Rapporto più basso = priorità più alta; a parità, margine assoluto maggiore.
    opportunities.sort(
        key=lambda item: (item["ratio"], -item["margin"], item["isbn"])
    )
    return opportunities


def save_opportunities(
    output_path: Path,
    valuable_books: dict[str, list[Decimal | str]],
    listings_by_isbn: dict[str, list[Listing]],
) -> None:
    lines = [
        (
            f"# Occasioni con margine lordo superiore a €{MINIMUM_MARGIN:.2f} "
            "(spedizione esclusa)."
        ),
        "# Ordinate per rapporto costo/Momox crescente (priorità alta in cima).",
        "",
    ]

    opportunities = collect_opportunities(valuable_books, listings_by_isbn)
    for item in opportunities:
        listing = item["listing"]
        lines.extend(
            [
                f"[{listing.marketplace}] {item['isbn']} ({item['title']})",
                f"Link annuncio: {listing.url}",
                f"Prezzo Momox: €{item['momox_price']:.2f}",
                f"Prezzo acquisto: €{listing.price:.2f}",
                f"Margine lordo: €{item['margin']:.2f}",
                f"Rapporto costo/Momox: {item['ratio']:.2f}",
                "",
            ]
        )

    if not opportunities:
        lines.append("Nessuna occasione trovata.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def test_vinted_pagination(
    isbn: str, max_pages: int = 10, per_page: int | None = None
) -> int:
    """Cerca un singolo ISBN su Vinted e mostra quante pagine vengono lette."""
    normalized = normalize_isbn(isbn)
    if normalized is None:
        print(f"[-] ISBN non valido: {isbn}")
        return 1

    scraper = VintedBrowseScraper(max_pages=max_pages, per_page=per_page)
    pages: list[tuple[int, int]] = []
    listings = scraper.search(
        normalized,
        on_page=lambda page, count: pages.append((page, count)),
    )

    page_size = f", {per_page} annunci per pagina" if per_page else ""
    print(
        f"\n[*] Test paginazione Vinted per ISBN {normalized} "
        f"(max {max_pages} pagine{page_size})"
    )
    for page, count in pages:
        print(f"    pagina {page}: {count} annunci")
    if not pages:
        print("    nessuna pagina letta (errore o blocco)")
    print(f"[v] {len(listings)} annunci unici totali")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Trova l'annuncio meno caro per gli ISBN valutati da Momox aggregando più marketplace."
    )
    default_scrapers = [
        name
        for name in ("vinted", "ebay")
        if getattr(SETTINGS.catalogs, name).enabled
    ] or ["vinted", "ebay"]
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=SETTINGS.paths.candidates,
        help="File con un ISBN per riga (accetta anche il formato legacy 'ISBN | Titolo').",
    )
    parser.add_argument(
        "--no-extra-inputs",
        action="store_true",
        help=(
            "Usa solo il file di input indicato, senza unire automaticamente "
            "isbn_candidates.txt e isbn_potenziali.csv."
        ),
    )
    parser.add_argument(
        "--scrapers",
        nargs="+",
        choices=["vinted", "ebay"],
        default=default_scrapers,
        help="Marketplace da scansionare (es. --scrapers vinted ebay). L'ordine definisce la priorità a parità di prezzo.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=200,
        help="Numero massimo di annunci per piattaforma da esaminare.",
    )
    parser.add_argument(
        "--vinted-max-pages",
        type=int,
        default=SETTINGS.catalogs.vinted.max_pages,
        help=(
            "Numero massimo di pagine Vinted da scorrere per ogni ISBN "
            f"(default: {SETTINGS.catalogs.vinted.max_pages})."
        ),
    )
    parser.add_argument(
        "--vinted-per-page",
        type=int,
        default=SETTINGS.catalogs.vinted.per_page,
        help=(
            "Annunci per pagina richiesti a Vinted (default: "
            + (
                str(SETTINGS.catalogs.vinted.per_page)
                if SETTINGS.catalogs.vinted.per_page is not None
                else "dimensione Vinted, 96"
            )
            + ")."
        ),
    )
    parser.add_argument(
        "--test-vinted-isbn",
        metavar="ISBN",
        help="Esegue solo un test di paginazione Vinted su un ISBN ed esce.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=SETTINGS.paths.results,
        help="File JSON dove salvare e riutilizzare i risultati Momox.",
    )
    parser.add_argument(
        "--opportunities-output",
        type=Path,
        default=SETTINGS.paths.opportunities,
        help=(
            "File dove salvare gli annunci con margine lordo superiore a "
            f"€{MINIMUM_MARGIN:.2f}."
        ),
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
        "--momox-delay",
        type=float,
        default=SETTINGS.momox.request_delay,
        metavar="SEC",
        help=f"Ritardo iniziale tra richieste Momox (default: {SETTINGS.momox.request_delay}).",
    )
    parser.add_argument(
        "--momox-max-delay",
        type=float,
        default=SETTINGS.momox.request_max_delay,
        metavar="SEC",
        help=(
            "Ritardo massimo Momox dopo errori/rate limit "
            f"(default: {SETTINGS.momox.request_max_delay})."
        ),
    )
    parser.add_argument(
        "--momox-retries",
        type=int,
        default=SETTINGS.momox.retries,
        metavar="N",
        help=(
            "Tentativi extra per ISBN su errori Momox "
            f"(default: {SETTINGS.momox.retries})."
        ),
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
    if args.vinted_max_pages < 1:
        parser.error("--vinted-max-pages deve essere almeno 1.")
    if args.vinted_per_page is not None and args.vinted_per_page < 1:
        parser.error("--vinted-per-page deve essere almeno 1.")
    if args.momox_delay < 0:
        parser.error("--momox-delay non può essere negativo.")
    if args.momox_max_delay < args.momox_delay:
        parser.error("--momox-max-delay deve essere >= --momox-delay.")
    if args.momox_retries < 0:
        parser.error("--momox-retries non può essere negativo.")

    if args.test_vinted_isbn:
        load_dotenv()
        return test_vinted_pagination(
            args.test_vinted_isbn,
            args.vinted_max_pages,
            args.vinted_per_page,
        )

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

    default_input = SETTINGS.paths.candidates
    potential_csv = SETTINGS.paths.potential_csv
    if args.no_extra_inputs:
        input_paths = [args.input.resolve()]
        potential_csv = None
    else:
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
            sources = ", ".join(str(path) for path in input_paths)
            if potential_csv is not None:
                sources += f" e {potential_csv}"
            print(f"[*] {isbn_count} ISBN univoci raccolti da {sources}")

            # 1. Valutazione Momox: gli ISBN già valutati vengono riutilizzati
            # dal file dei risultati, salvo richiesta esplicita di rivalutazione.
            valuable_books = evaluate_candidates(
                merged_input,
                MomoxClient(
                    min_delay=args.momox_delay,
                    max_delay=args.momox_max_delay,
                    retries=args.momox_retries,
                ),
                output_path=args.output,
                reevaluate=args.reevaluate or args.reset_all,
                retry_errors=args.retry_errors,
                minimum_price=SETTINGS.momox.search_min_price,
            )

        if not valuable_books:
            save_opportunities(args.opportunities_output, {}, {})
            print(f"\nOccasioni salvate in: {args.opportunities_output}")
            print(
                "\nNessun libro con offerta Momox superiore a "
                f"€{SETTINGS.momox.search_min_price:.2f}."
            )
            return 0

        # 2. Inizializzazione dinamica degli scraper scelti dalla CLI
        active_scrapers: dict[str, Any] = {}
        if "vinted" in args.scrapers:
            active_scrapers["vinted"] = VintedBrowseScraper(
                max_pages=args.vinted_max_pages,
                per_page=args.vinted_per_page,
            )
        if "ebay" in args.scrapers:
            active_scrapers["ebay"] = EbayBrowseScraper()

        if not active_scrapers:
            parser.error("Devi selezionare almeno uno scraper.")

        # 3. Ricerca aggregata
        listings_by_isbn = find_listings(
            valuable_books,
            active_scrapers,
            limit=args.limit,
            output_path=args.output,
            force_search=args.reevaluate or args.reset_all,
        )
        save_opportunities(
            args.opportunities_output,
            valuable_books,
            listings_by_isbn,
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
    print(
        "\n--- OPPORTUNITÀ DI ARBITRAGGIO CON MARGINE SUPERIORE A "
        f"€{MINIMUM_MARGIN:.2f} (ordinate per rapporto costo/Momox) ---"
    )
    for item in collect_opportunities(valuable_books, listings_by_isbn):
        listing = item["listing"]
        print(
            f"[{listing.marketplace}] {item['isbn']} ({item['title']}):\n"
            f"  -> Annuncio:   {listing.title}\n"
            f"  -> Momox paga: €{item['momox_price']:.2f}\n"
            f"  -> Acquisto:   €{listing.price:.2f}\n"
            f"  -> Margine:    €{item['margin']:.2f}\n"
            f"  -> Rapporto:   {item['ratio']:.2f}\n"
            f"  -> URL:        {listing.url}\n"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())