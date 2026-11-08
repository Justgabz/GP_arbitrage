#!/usr/bin/env python3
"""Valutazione Momox multi-categoria (libri, videogiochi, CD, DVD, vinili).

Il flusso libri resta in ``test1.py``. Questo script serve per gli altri media:
prende un elenco di ISBN/EAN/UPC, chiede a Momox quanto paga e filtra per tipo e
soglia. Con ``--scan`` si può usare un lettore di codici a barre: ogni codice
inviato con Invio viene valutato al volo.

Esempi:
    python global_arbitrage.py estrazione_libri/ean_candidates.txt --types game
    python global_arbitrage.py --scan
    python global_arbitrage.py --scan --types game,cd,dvd --csv data/scan.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from dotenv import load_dotenv

from book_business.buyback.base import ProviderConfigurationError
from book_business.buyback.momox import MomoxClient
from book_business.config import ConfigError, get_settings
from book_business.identifiers import identifier_kind, normalize_identifier
from book_business.models import BuybackResult
from momox_connector.momox_search import (
    load_results,
    reclassify_no_price_errors,
    save_results,
)

SETTINGS = get_settings()
DEFAULT_INPUT = SETTINGS.paths.ean_candidates
DEFAULT_OUTPUT = SETTINGS.paths.results
DEFAULT_TYPES = tuple(SETTINGS.items.enabled_types)


class MediaItem:
    """Risultato normalizzato per la stampa e l'esportazione CSV."""

    def __init__(
        self,
        identifier: str,
        *,
        title: str | None,
        item_type: str | None,
        price: Decimal | None,
        status: str,
        demand_rating: int | None = None,
        warehouse_status: int | None = None,
        error: str | None = None,
        cached: bool = False,
    ) -> None:
        self.identifier = identifier
        self.title = title or "TITOLO_NON_TROVATO"
        self.item_type = item_type or "unknown"
        self.price = price
        self.status = status
        self.demand_rating = demand_rating
        self.warehouse_status = warehouse_status
        self.error = error
        self.cached = cached

    @property
    def available(self) -> bool:
        return self.status == "offer" and self.price is not None

    def to_row(self) -> dict[str, str]:
        return {
            "identifier": self.identifier,
            "item_type": self.item_type,
            "price": "" if self.price is None else f"{self.price:.2f}",
            "title": self.title,
            "demand_rating": "" if self.demand_rating is None else str(self.demand_rating),
            "warehouse_status": "" if self.warehouse_status is None else str(self.warehouse_status),
            "status": self.status,
            "error": self.error or "",
        }


def parse_candidates(path: Path) -> list[tuple[str, str]]:
    """Legge righe ``identificatore`` oppure ``identificatore | titolo``."""
    if not path.is_file():
        raise FileNotFoundError(f"File identificatori non trovato: {path}")
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()
    with path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "|" in line:
                raw_identifier, title = (part.strip() for part in line.split("|", maxsplit=1))
            else:
                raw_identifier, title = line, ""
            normalized = normalize_identifier(raw_identifier)
            if normalized is None:
                print(f"[!] Riga {line_number}: ISBN/EAN non valido, saltato ({raw_identifier}).")
                continue
            if normalized in seen:
                continue
            seen.add(normalized)
            candidates.append((normalized, title))
    return candidates


def evaluate_identifier(
    identifier: str,
    title: str,
    client: MomoxClient,
    results: dict[str, dict[str, Any]],
    *,
    reevaluate: bool,
    retry_errors: bool,
) -> MediaItem:
    normalized = normalize_identifier(identifier)
    if normalized is None:
        raise ValueError(f"ISBN/EAN non valido: {identifier!r}")

    previous = results.get(normalized)
    if previous and not reevaluate and previous.get("status") in {"offer", "no_offer"}:
        return _item_from_record(normalized, previous, cached=True)

    if previous and not reevaluate and not retry_errors and previous.get("status") == "error":
        return _item_from_record(normalized, previous, cached=True)

    result = client.lookup(normalized)
    saved = _record_from_result(result, title)
    results[normalized] = {**previous, **saved} if previous else saved
    return _item_from_result(result, cached=False)


def evaluate_many(
    candidates: Iterable[tuple[str, str]],
    client: MomoxClient,
    results: dict[str, dict[str, Any]],
    output_path: Path,
    *,
    reevaluate: bool = False,
    retry_errors: bool = False,
) -> list[MediaItem]:
    evaluated: list[MediaItem] = []
    for identifier, title in candidates:
        print(f"[*] Valutazione {identifier}...")
        try:
            item = evaluate_identifier(
                identifier,
                title,
                client,
                results,
                reevaluate=reevaluate,
                retry_errors=retry_errors,
            )
        except ValueError as exc:
            print(f"[-] {exc}")
            continue
        evaluated.append(item)
        if item.cached:
            print(f"[=] {identifier}: risultato salvato ({item.status}).")
        elif item.available:
            print(
                f"[v] {identifier}: {item.item_type} €{item.price:.2f} — {item.title}"
            )
        elif item.status == "no_offer":
            print(f"[-] {identifier}: nessuna offerta — {item.title}")
        else:
            print(f"[!] {identifier}: errore — {item.error}")
        if not item.cached:
            save_results(results, output_path)
    return evaluated


def print_report(
    items: list[MediaItem],
    allowed_types: set[str],
    *,
    min_price: Decimal | None,
    min_price_by_type: dict[str, Decimal],
    default_min_price: Decimal,
) -> list[MediaItem]:
    selected: list[MediaItem] = []
    for item in items:
        if item.item_type not in allowed_types and item.item_type != "unknown":
            continue
        threshold = (
            min_price
            if min_price is not None
            else min_price_by_type.get(item.item_type, default_min_price)
        )
        if item.available and item.price is not None and item.price > threshold:
            selected.append(item)

    print()
    print(f"{'TIPO':<10} {'PREZZO':>8} {'DEMAND':>6}  IDENTIFICATORE  TITOLO")
    print("-" * 100)
    for item in sorted(
        selected,
        key=lambda value: (value.item_type, -(value.price or Decimal("0"))),
    ):
        demand = "" if item.demand_rating is None else str(item.demand_rating)
        price = f"€{item.price:.2f}" if item.price is not None else "-"
        print(
            f"{item.item_type:<10} {price:>8} {demand:>6}  "
            f"{item.identifier:<14}  {item.title[:55]}"
        )

    by_type: dict[str, int] = {}
    for item in selected:
        by_type[item.item_type] = by_type.get(item.item_type, 0) + 1
    print()
    print(
        f"Selezionati {len(selected)} su {len(items)} valutati"
        + (f" ({', '.join(f'{key}: {value}' for key, value in sorted(by_type.items()))})" if by_type else "")
        + "."
    )
    return selected


def export_csv(items: list[MediaItem], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(
            destination,
            fieldnames=[
                "identifier",
                "item_type",
                "price",
                "title",
                "demand_rating",
                "warehouse_status",
                "status",
                "error",
            ],
        )
        writer.writeheader()
        for item in items:
            writer.writerow(item.to_row())
    print(f"CSV salvato in: {path}")


def _item_from_record(
    identifier: str,
    record: dict[str, Any],
    *,
    cached: bool,
) -> MediaItem:
    item_type = record.get("item_type") or _infer_type(identifier)
    price = (
        Decimal(record["price"])
        if record.get("status") == "offer" and record.get("price") is not None
        else None
    )
    return MediaItem(
        identifier,
        title=record.get("title"),
        item_type=item_type,
        price=price,
        status=record.get("status", "error"),
        demand_rating=record.get("demand_rating"),
        warehouse_status=record.get("warehouse_status"),
        error=record.get("error"),
        cached=cached,
    )


def _item_from_result(result: BuybackResult, *, cached: bool) -> MediaItem:
    return MediaItem(
        result.isbn,
        title=result.title,
        item_type=result.item_type or _infer_type(result.isbn),
        price=result.price,
        status="error" if result.error else ("offer" if result.price is not None else "no_offer"),
        demand_rating=result.demand_rating,
        warehouse_status=result.warehouse_status,
        error=result.error,
        cached=cached,
    )


def _record_from_result(result: BuybackResult, fallback_title: str) -> dict[str, Any]:
    record: dict[str, Any] = {
        "status": "error" if result.error else ("offer" if result.price is not None else "no_offer"),
        "price": str(result.price) if result.price is not None else None,
        "title": result.title or fallback_title or None,
        "error": result.error,
        "item_type": result.item_type or _infer_type(result.isbn),
        "demand_rating": result.demand_rating,
        "warehouse_status": result.warehouse_status,
        "description": result.description,
    }
    return record


def _infer_type(identifier: str) -> str:
    return "book" if identifier_kind(identifier) == "isbn" else "unknown"


def _parse_types(value: str | None) -> set[str]:
    if not value:
        return set(DEFAULT_TYPES)
    return {part.strip().lower() for part in value.split(",") if part.strip()}


def _scan_loop(
    client: MomoxClient,
    results: dict[str, dict[str, Any]],
    output_path: Path,
    allowed_types: set[str],
    min_price: Decimal | None,
    min_price_by_type: dict[str, Decimal],
    default_min_price: Decimal,
    csv_path: Path | None = None,
) -> int:
    print("Modalità scanner: invia un ISBN/EAN e premi Invio. Ctrl+D per uscire.")
    selected: list[MediaItem] = []
    total = Decimal("0")
    while True:
        try:
            raw = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not raw:
            continue
        normalized = normalize_identifier(raw)
        if normalized is None:
            print("[!] Codice non valido.")
            continue
        item = evaluate_identifier(
            normalized,
            "",
            client,
            results,
            reevaluate=False,
            retry_errors=True,
        )
        if not item.cached:
            save_results(results, output_path)
        if item.available:
            threshold = (
                min_price
                if min_price is not None
                else min_price_by_type.get(item.item_type, default_min_price)
            )
            marker = "OK" if item.item_type in allowed_types and item.price > threshold else "basso"
            demand = "" if item.demand_rating is None else f" demand={item.demand_rating}"
            print(
                f"[{marker}] {item.item_type}: €{item.price:.2f}{demand} — {item.title}"
            )
            if marker == "OK":
                selected.append(item)
                total += item.price
        elif item.status == "no_offer":
            print(f"[no offerta] {item.item_type}: {item.title}")
        else:
            print(f"[errore] {item.error}")
    if selected:
        print(f"\nCandidati sopra soglia in questa sessione: {len(selected)}")
        for item in selected:
            print(f"  €{item.price:.2f}  {item.item_type:<8} {item.identifier}  {item.title}")
        print(f"Totale Momox stimato: €{total:.2f}")
        if csv_path:
            export_csv(selected, csv_path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Valuta ISBN/EAN con Momox per libri, videogiochi, CD, DVD e vinili."
        )
    )
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=DEFAULT_INPUT,
        help=f"File con un identificatore per riga (predefinito: {DEFAULT_INPUT}).",
    )
    parser.add_argument(
        "--scan",
        action="store_true",
        help="Modalità interattiva per lettore di codici a barre (ignora il file).",
    )
    parser.add_argument(
        "--types",
        default=",".join(DEFAULT_TYPES),
        help=f"Tipi da tenere, separati da virgola (predefinito: {','.join(DEFAULT_TYPES)}).",
    )
    parser.add_argument(
        "--min-price",
        type=Decimal,
        default=None,
        help="Soglia unica per tutti i tipi; se assente usa items.min_price_by_type.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"File JSON condiviso con test1.py (predefinito: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=None,
        help="Esporta i risultati selezionati in CSV.",
    )
    parser.add_argument(
        "--reevaluate",
        action="store_true",
        help="Rivaluta anche gli identificatori già presenti nel JSON.",
    )
    parser.add_argument(
        "--retry-errors",
        action="store_true",
        help="Riprova gli identificatori con un errore salvato.",
    )
    parser.add_argument(
        "--reclassify-errors",
        action="store_true",
        help="Corregge i vecchi falsi errori 'contains no price' e termina.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.reclassify_errors:
        converted = reclassify_no_price_errors(args.output)
        print(f"Riclassificati {converted} record da error a no_offer.")
        return 0

    allowed_types = _parse_types(args.types)
    unknown_types = allowed_types - set(DEFAULT_TYPES)
    if unknown_types:
        parser.error(
            f"Tipi non riconosciuti: {', '.join(sorted(unknown_types))}. "
            f"Ammessi: {', '.join(DEFAULT_TYPES)}."
        )
    if args.min_price is not None and args.min_price < 0:
        parser.error("--min-price non può essere negativo.")

    load_dotenv()
    try:
        client = MomoxClient(
            min_delay=SETTINGS.momox.request_delay,
            max_delay=SETTINGS.momox.request_max_delay,
            retries=SETTINGS.momox.retries,
        )
    except (ProviderConfigurationError, ConfigError) as exc:
        parser.error(str(exc))

    results = load_results(args.output)
    min_price_by_type = SETTINGS.items.min_price_by_type
    default_min_price = SETTINGS.momox.search_min_price

    try:
        if args.scan:
            return _scan_loop(
                client,
                results,
                args.output,
                allowed_types,
                args.min_price,
                min_price_by_type,
                default_min_price,
                csv_path=args.csv,
            )

        candidates = parse_candidates(args.input)
        if not candidates:
            print(f"[!] Nessun identificatore valido in {args.input}.")
            return 1
        items = evaluate_many(
            candidates,
            client,
            results,
            args.output,
            reevaluate=args.reevaluate,
            retry_errors=args.retry_errors,
        )
    except (FileNotFoundError, OSError, ProviderConfigurationError, ValueError) as exc:
        parser.error(str(exc))

    selected = print_report(
        items,
        allowed_types,
        min_price=args.min_price,
        min_price_by_type=min_price_by_type,
        default_min_price=default_min_price,
    )
    if args.csv:
        export_csv(selected if selected else items, args.csv)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ConfigError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        raise SystemExit(1)
