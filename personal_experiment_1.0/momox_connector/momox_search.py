"""Evaluate ISBN candidates against Momox and cache their buyback offers."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from book_business.buyback.base import ProviderConfigurationError
from book_business.buyback.momox import MomoxClient
from book_business.config import get_settings
from book_business.identifiers import normalize_identifier
from book_business.models import BuybackResult

SETTINGS = get_settings()
MINIMUM_PRICE = SETTINGS.momox.search_min_price
DEFAULT_INPUT = SETTINGS.paths.candidates
DEFAULT_OUTPUT = SETTINGS.paths.results
SCRAPER_RESULT_FIELDS = (
    "valutato",
    "esito",
    "scrapers_searched",
    "best_listing",
    "best_listings",
    "listings",
)


def evaluate_candidates(
    input_path: Path,
    client: MomoxClient,
    minimum_price: Decimal = MINIMUM_PRICE,
    output_path: Path = DEFAULT_OUTPUT,
    reevaluate: bool = False,
    retry_errors: bool = False,
) -> dict[str, list[Decimal | str]]:
    """Return valuable ISBNs and persist Momox lookup results for later runs."""
    if not input_path.is_file():
        raise FileNotFoundError(f"File titoli e ISBN non trovato: {input_path}")
    if input_path.resolve() == output_path.resolve():
        raise ValueError("Il file di output deve essere diverso dal file di input.")

    results = _load_results(output_path)
    valuable_books: dict[str, list[Decimal | str]] = {}
    seen_isbns: set[str] = set()
    reused_results = 0
    skipped_errors = 0

    with input_path.open(encoding="utf-8") as candidates:
        for line_number, line in enumerate(candidates, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue

            if "|" in line:
                raw_isbn, title = (part.strip() for part in line.split("|", maxsplit=1))
            else:
                raw_isbn, title = line, ""
            isbn = normalize_identifier(raw_isbn)
            if isbn is None:
                print(f"[!] Riga {line_number}: ISBN/EAN non valido, saltato ({raw_isbn}).")
                continue
            if not title:
                title = "TITOLO_NON_TROVATO"
            if isbn in seen_isbns:
                continue
            seen_isbns.add(isbn)

            previous_result = results.get(isbn)
            if not reevaluate and previous_result and previous_result["status"] in {
                "offer",
                "no_offer",
            }:
                _add_valuable_book(valuable_books, isbn, previous_result, minimum_price)
                reused_results += 1
                continue
            if (
                not reevaluate
                and not retry_errors
                and previous_result
                and previous_result["status"] == "error"
            ):
                skipped_errors += 1
                continue

            print(f"[*] Valutazione ISBN {isbn}...")
            result = client.lookup(isbn)
            if result.error:
                print(f"[-] Errore Momox per {isbn}: {result.error}")
                if not previous_result or previous_result["status"] == "error":
                    results[isbn] = _preserve_scraper_data(
                        {
                            "status": "error",
                            "price": None,
                            "title": None,
                            "error": result.error,
                        },
                        previous_result,
                    )
                    _save_results(output_path, results)
                continue
            if result.price is None:
                print(f"[-] Nessuna offerta per {isbn}.")
                results[isbn] = _preserve_scraper_data(
                    {
                        "status": "no_offer",
                        "price": None,
                        "title": result.title,
                        "error": None,
                        **_item_metadata(result),
                    },
                    previous_result,
                )
                _save_results(output_path, results)
                continue

            print(f"[v] Offerta per {isbn}: €{result.price:.2f}")
            resolved_title = result.title or title
            results[isbn] = _preserve_scraper_data(
                {
                    "status": "offer",
                    "price": str(result.price),
                    "title": resolved_title,
                    "error": None,
                    **_item_metadata(result),
                },
                previous_result,
            )
            _save_results(output_path, results)
            _add_valuable_book(valuable_books, isbn, results[isbn], minimum_price)

    if reused_results or skipped_errors:
        summary = f"[=] Momox: riutilizzate {reused_results} valutazioni salvate"
        if skipped_errors:
            summary += (
                f"; saltati {skipped_errors} ISBN con errori memorizzati "
                "(usa --retry-errors per riprovarli)"
            )
        print(f"{summary}.")

    return valuable_books


def load_results(output_path: Path = DEFAULT_OUTPUT) -> dict[str, dict[str, Any]]:
    """Load and validate Momox and marketplace results from the JSON file."""
    return _load_results(output_path)


def evaluate_isbn(
    isbn: str,
    client: MomoxClient,
    output_path: Path = DEFAULT_OUTPUT,
    *,
    cached_results: dict[str, dict[str, Any]] | None = None,
    persist: bool = True,
) -> BuybackResult:
    """Reuse a saved valuation or evaluate and persist one ISBN/EAN."""
    normalized = normalize_identifier(isbn)
    if normalized is None:
        raise ValueError(f"ISBN/EAN non valido: {isbn!r}")

    results = (
        cached_results
        if cached_results is not None
        else _load_results(output_path)
    )
    previous_result = results.get(normalized)
    if previous_result and previous_result["status"] in {"offer", "no_offer"}:
        cached_price = (
            Decimal(previous_result["price"])
            if previous_result["status"] == "offer"
            else None
        )
        return BuybackResult(
            provider="Momox",
            isbn=normalized,
            price=cached_price,
            title=previous_result.get("title"),
            item_type=previous_result.get("item_type"),
            demand_rating=previous_result.get("demand_rating"),
            warehouse_status=previous_result.get("warehouse_status"),
            description=previous_result.get("description"),
        )

    result = client.lookup(normalized)
    if result.error:
        saved_result = {
            "status": "error",
            "price": None,
            "title": None,
            "error": result.error,
        }
    elif result.price is None:
        saved_result = {
            "status": "no_offer",
            "price": None,
            "title": result.title,
            "error": None,
            **_item_metadata(result),
        }
    else:
        saved_result = {
            "status": "offer",
            "price": str(result.price),
            "title": result.title,
            "error": None,
            **_item_metadata(result),
        }
    results[normalized] = _preserve_scraper_data(saved_result, previous_result)
    if persist:
        _save_results(output_path, results)
    return result


def save_results(
    results: dict[str, dict[str, Any]],
    output_path: Path = DEFAULT_OUTPUT,
) -> None:
    """Persist a result cache previously loaded or updated by this module."""
    _save_results(output_path, results)


def reset_scraper_results(output_path: Path = DEFAULT_OUTPUT) -> None:
    """Clear marketplace-search data while keeping Momox valuations."""
    results = _load_results(output_path)
    for result in results.values():
        result.update(
            {
                "valutato": False,
                "esito": "In Attesa",
                "scrapers_searched": [],
                "best_listing": None,
                "best_listings": {},
                "listings": [],
            }
        )
    _save_results(output_path, results)


def reset_all_results(output_path: Path = DEFAULT_OUTPUT) -> None:
    """Clear Momox valuations and marketplace-search data."""
    _save_results(output_path, {})


def save_scraper_result(
    output_path: Path,
    isbn: str,
    *,
    valutato: bool,
    esito: str,
    scrapers_searched: list[str],
    best_listing: dict[str, str | None] | None,
    best_listings: dict[str, dict[str, str | None]],
    listings: list[dict[str, str | None]] | None = None,
) -> None:
    results = _load_results(output_path)
    if isbn not in results:
        raise ValueError(f"ISBN {isbn} non presente nel file risultati: {output_path}")

    scraper_result: dict[str, Any] = {
        "valutato": valutato,
        "esito": esito,
        "scrapers_searched": list(dict.fromkeys(scrapers_searched)),
        "best_listing": best_listing,
        "best_listings": best_listings,
    }
    if listings is not None:
        scraper_result["listings"] = listings
    results[isbn].update(scraper_result)
    _save_results(output_path, results)


def _load_results(output_path: Path) -> dict[str, dict[str, Any]]:
    if not output_path.exists():
        return {}
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Impossibile leggere il file risultati {output_path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("results"), dict):
        raise ValueError(f"Formato non valido nel file risultati: {output_path}")

    results: dict[str, dict[str, Any]] = {}
    for isbn, result in data["results"].items():
        if (
            not isinstance(isbn, str)
            or not isinstance(result, dict)
            or result.get("status") not in {"offer", "no_offer", "error"}
        ):
            raise ValueError(f"Formato non valido nel file risultati: {output_path}")
        if result["status"] == "offer":
            try:
                price = Decimal(result["price"])
            except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                raise ValueError(
                    f"Prezzo non valido per ISBN {isbn} nel file risultati: {output_path}"
                ) from exc
            if not price.is_finite() or price < 0:
                raise ValueError(
                    f"Prezzo non valido per ISBN {isbn} nel file risultati: {output_path}"
                )
        elif result.get("price") is not None:
            raise ValueError(f"Formato non valido nel file risultati: {output_path}")
        if result.get("title") is not None and not isinstance(result["title"], str):
            raise ValueError(f"Formato non valido nel file risultati: {output_path}")
        if "valutato" in result and not isinstance(result["valutato"], bool):
            raise ValueError(f"Formato non valido nel file risultati: {output_path}")
        if "esito" in result and result["esito"] not in {
            "Profitto",
            "Nessun Profitto",
            "In Attesa",
        }:
            raise ValueError(f"Formato non valido nel file risultati: {output_path}")
        if "scrapers_searched" in result and (
            not isinstance(result["scrapers_searched"], list)
            or any(not isinstance(name, str) for name in result["scrapers_searched"])
        ):
            raise ValueError(f"Formato non valido nel file risultati: {output_path}")
        if "best_listing" in result and result["best_listing"] is not None:
            _validate_listing(result["best_listing"], isbn, output_path)
        if "best_listings" in result:
            best_listings = result["best_listings"]
            if not isinstance(best_listings, dict) or any(
                not isinstance(name, str) for name in best_listings
            ):
                raise ValueError(f"Formato non valido nel file risultati: {output_path}")
            for listing in best_listings.values():
                _validate_listing(listing, isbn, output_path)
        if "listings" in result:
            listings = result["listings"]
            if not isinstance(listings, list):
                raise ValueError(f"Formato non valido nel file risultati: {output_path}")
            for listing in listings:
                _validate_listing(listing, isbn, output_path)
        results[isbn] = result
    return results


def _validate_listing(listing: Any, isbn: str, output_path: Path) -> None:
    if not isinstance(listing, dict) or any(
        not isinstance(listing.get(key), str)
        for key in (
            "title",
            "url",
            "price",
            "currency",
            "isbn",
            "marketplace",
        )
    ) or "shipping_cost" not in listing:
        raise ValueError(f"Formato non valido nel file risultati: {output_path}")
    if listing.get("shipping_cost") is not None and not isinstance(
        listing["shipping_cost"], str
    ):
        raise ValueError(f"Formato non valido nel file risultati: {output_path}")
    try:
        listing_price = Decimal(listing["price"])
        shipping_cost = (
            Decimal(listing["shipping_cost"])
            if listing["shipping_cost"] is not None
            else None
        )
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(
            f"Prezzo scraper non valido per ISBN {isbn} nel file risultati: {output_path}"
        ) from exc
    if (
        not listing_price.is_finite()
        or listing_price < 0
        or (
            shipping_cost is not None
            and (not shipping_cost.is_finite() or shipping_cost < 0)
        )
    ):
        raise ValueError(
            f"Prezzo scraper non valido per ISBN {isbn} nel file risultati: {output_path}"
        )


def _save_results(output_path: Path, results: dict[str, dict[str, Any]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump({"results": results}, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        os.replace(temporary_path, output_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _add_valuable_book(
    valuable_books: dict[str, list[Decimal | str]],
    isbn: str,
    result: dict[str, Any],
    minimum_price: Decimal,
) -> None:
    if result["status"] != "offer" or result.get("price") is None:
        return
    price = Decimal(result["price"])
    if price > minimum_price:
        valuable_books[isbn] = [
            price,
            result.get("title") or "TITOLO_NON_TROVATO",
        ]


def _item_metadata(result: BuybackResult) -> dict[str, Any]:
    """Campi descrittivi restituiti da Momox, utili anche ai media non-libro."""
    return {
        "item_type": result.item_type,
        "demand_rating": result.demand_rating,
        "warehouse_status": result.warehouse_status,
        "description": result.description,
    }


def reclassify_no_price_errors(output_path: Path = DEFAULT_OUTPUT) -> int:
    """Converte i vecchi falsi errori 'contains no price' in ``no_offer``.

    Le versioni precedenti classificavano come errore le risposte Momox valide
    senza prezzo. Questo metodo corregge i record già salvati, senza toccare i
    veri errori di rete o HTTP.
    """
    results = _load_results(output_path)
    converted = 0
    for result in results.values():
        if (
            result.get("status") == "error"
            and result.get("error") == "Momox response contains no price"
        ):
            result["status"] = "no_offer"
            result["price"] = None
            result["error"] = None
            converted += 1
    if converted:
        _save_results(output_path, results)
    return converted


def _preserve_scraper_data(
    result: dict[str, Any],
    previous_result: dict[str, Any] | None,
) -> dict[str, Any]:
    if previous_result is None:
        return result
    result.update(
        {
            field: previous_result[field]
            for field in SCRAPER_RESULT_FIELDS
            if field in previous_result
        }
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=f"Valuta gli ISBN/EAN candidati e mostra le offerte Momox superiori a €{MINIMUM_PRICE:.2f}."
    )
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=DEFAULT_INPUT,
        help="File con un ISBN/EAN per riga (accetta anche 'ISBN/EAN | Titolo').",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"File JSON dove salvare e riutilizzare i risultati (predefinito: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--reevaluate",
        action="store_true",
        help="Rivaluta gli identificatori già presenti nel file dei risultati.",
    )
    parser.add_argument(
        "--retry-errors",
        action="store_true",
        help="Riprova solo gli identificatori con un errore Momox salvato; --reevaluate rivaluta tutti.",
    )
    parser.add_argument(
        "--reclassify-errors",
        action="store_true",
        help="Corregge i vecchi falsi errori 'contains no price' in no_offer e termina.",
    )
    args = parser.parse_args()

    if args.reclassify_errors:
        converted = reclassify_no_price_errors(args.output)
        print(f"Riclassificati {converted} record da error a no_offer.")
        return 0

    load_dotenv()
    try:
        valuable_books = evaluate_candidates(
            args.input,
            MomoxClient(),
            output_path=args.output,
            reevaluate=args.reevaluate,
            retry_errors=args.retry_errors,
        )
    except (FileNotFoundError, OSError, ProviderConfigurationError, ValueError) as exc:
        parser.error(str(exc))

    print(f"\nRisultati salvati in: {args.output}")
    print(f"\nLibri con offerta superiore a €{MINIMUM_PRICE:.2f}:")
    print(valuable_books)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
