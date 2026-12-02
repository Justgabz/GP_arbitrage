"""Find potentially valuable ISBNs in Vinted search results."""

from __future__ import annotations

import argparse
import html as html_module
import json
import os
import random
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from arbitrage.integrations.buyback.base import ProviderConfigurationError
from arbitrage.integrations.buyback.momox import MomoxClient

from arbitrage.core.identifiers import find_isbns, normalize_isbn
from arbitrage.integrations.enrichment.title_lookup import (
    DEFAULT_CACHE_PATH as DEFAULT_TITLE_CACHE,
    DEFAULT_MIN_SCORE as DEFAULT_TITLE_MIN_SCORE,
    TITLE_SOURCES,
    TitleIsbnResolver,
)
from arbitrage.registry import register_codes
from arbitrage.storage.market import MarketDatabase

PROJECT_DIR = Path(__file__).resolve().parents[4]
DEFAULT_POTENTIALS = PROJECT_DIR / "data" / "estrazione_libri" / "isbn_potenziali.txt"
DEFAULT_OUTPUT = PROJECT_DIR / "data" / "legacy" / "momox_results.json"
DEFAULT_ITEM_CACHE = PROJECT_DIR / "data" / "estrazione_libri" / "vinted_item_cache.json"
DEFAULT_TITLE_CACHE = PROJECT_DIR / "data" / "estrazione_libri" / "title_isbn_cache.json"
MINIMUM_MOMOX_PRICE = Decimal("6.00")
DEFAULT_MAX_VINTED_PRICE: Decimal | None = None
REQUEST_DELAY_SECONDS = 1.5
MAX_PAGES_PER_SEARCH = 10
BOOK_CATALOG_ID = "2309"
DEFAULT_DETAIL_DELAY_SECONDS = 3.0
DEFAULT_DETAIL_WORKERS = 1

PRIORITY_SEARCHES = ("concorso", "universita", "medicina")
ADDITIONAL_SEARCHES = (
    "concorsi pubblici",
    "manuale concorso",
    "test ammissione",
    "medicina interna",
    "anatomia",
    "atlante anatomia",
    "chirurgia",
    "farmacologia",
    "pediatria",
    "infermieristica",
    "farmacia",
    "fisioterapia",
    "odontoiatria",
    "codice civile",
    "codice penale",
    "diritto amministrativo",
    "ingegneria",
    "economia",
    "manuale universitario",
)
DEFAULT_SEARCHES = PRIORITY_SEARCHES + ADDITIONAL_SEARCHES
SEARCHES = DEFAULT_SEARCHES

_BROWSER_SESSION: Any = None
_SESSION_LOCK = threading.Lock()


class VintedRateLimitError(RuntimeError):
    """Raised when Vinted blocks or rate-limits detail page requests."""


def _item_value(item: Any, name: str) -> Any:
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def _item_text(item: Any) -> str:
    values = (_item_value(item, "title"), _item_value(item, "description"))
    return " ".join(value for value in values if isinstance(value, str))


def _item_identity(item: Any) -> str:
    identifier = _item_value(item, "id")
    url = _item_value(item, "url")
    if identifier is not None:
        return f"id:{identifier}"
    if url:
        return f"url:{url}"
    price = _item_value(item, "price")
    return f"{_item_value(item, 'title')}|{price}"


def _parse_item_price(item: Any) -> Decimal | None:
    raw_price = _item_value(item, "price")
    if raw_price is None:
        return None
    if isinstance(raw_price, dict):
        raw_price = raw_price.get("amount") or raw_price.get("value")
    if raw_price is None:
        return None
    cleaned = str(raw_price).replace("€", "").replace(",", ".").strip()
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def _load_saved_potential_isbns(path: Path) -> set[str]:
    if not path.exists():
        return set()
    saved: set[str] = set()
    with path.open(encoding="utf-8") as source:
        for line in source:
            isbn = normalize_isbn(line.split("|", maxsplit=1)[0].strip())
            if isbn:
                saved.add(isbn)
    return saved


def _append_potential_isbn(
    isbn: str, path: Path, saved: set[str], title: str | None = None
) -> bool:
    if isbn in saved:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    clean_title = " ".join(title.split()) if title else ""
    with path.open("a", encoding="utf-8") as destination:
        if clean_title:
            destination.write(f"{isbn} | {clean_title}\n")
        else:
            destination.write(f"{isbn}\n")
    saved.add(isbn)
    register_codes([(isbn, clean_title)], market="books", source="harvest:vinted")
    return True


_ITEM_ISBN_PATTERN = re.compile(
    r'\\?"code\\?"\s*:\s*\\?"isbn(?:_nav)?\\?"'
    r".{0,1200}?"
    r'\\?"value\\?"\s*:\s*\\?"([0-9Xx][0-9Xx\-\s]{8,20})',
    re.DOTALL,
)
_META_TAG_PATTERN = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_META_ATTRIBUTE_PATTERN = re.compile(r'([\w:-]+)\s*=\s*"([^"]*)"', re.IGNORECASE)


def _meta_descriptions(page: str) -> list[str]:
    descriptions: list[str] = []
    for tag in _META_TAG_PATTERN.finditer(page):
        attributes = {
            key.lower(): value
            for key, value in _META_ATTRIBUTE_PATTERN.findall(tag.group(0))
        }
        name = attributes.get("name", "").lower()
        prop = attributes.get("property", "").lower()
        if name == "description" or prop == "og:description":
            content = attributes.get("content")
            if content:
                descriptions.append(html_module.unescape(content))
    return descriptions


def _extract_isbns_from_item_html(page: str) -> list[str]:
    """Extract ISBNs from a Vinted item page.

    The structured book attributes (including ``isbn_nav``) are embedded in the
    Next.js payload of the page, not in the OpenGraph tags. The description is
    used as a fallback because some sellers write the ISBN there.
    """
    isbns: list[str] = []
    match = _ITEM_ISBN_PATTERN.search(page)
    if match:
        isbn = normalize_isbn(match.group(1))
        if isbn:
            isbns.append(isbn)
    for description in _meta_descriptions(page):
        for isbn in find_isbns(description):
            if isbn not in isbns:
                isbns.append(isbn)
    return isbns


def _get_browser_session(base_url: str = "https://www.vinted.it", reset: bool = False) -> Any:
    """Create or return a persistent HTTP session with browser TLS impersonation."""
    global _BROWSER_SESSION
    with _SESSION_LOCK:
        if reset and _BROWSER_SESSION is not None:
            try:
                _BROWSER_SESSION.close()
            except Exception:
                pass
            _BROWSER_SESSION = None

        if _BROWSER_SESSION is None:
            headers = {
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,"
                    "image/avif,image/webp,*/*;q=0.8"
                ),
                "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
                "Referer": f"{base_url}/",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "same-origin",
            }
            try:
                from curl_cffi import requests as curl_requests

                session = curl_requests.Session(impersonate="chrome")
                session.headers.update(headers)
                session.get(base_url, timeout=15)
                _BROWSER_SESSION = session
            except ImportError:
                import httpx

                headers["User-Agent"] = (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )
                client = httpx.Client(
                    base_url=base_url,
                    headers=headers,
                    follow_redirects=True,
                    timeout=30,
                )
                client.get("/")
                _BROWSER_SESSION = client
        return _BROWSER_SESSION


def _fetch_item_html(scraper: Any, item_id: str) -> str:
    base_url = getattr(scraper, "baseurl", "https://www.vinted.it").rstrip("/")
    url = f"{base_url}/items/{item_id}"

    for attempt in range(2):
        session = _get_browser_session(base_url, reset=(attempt > 0))
        response = session.get(url, timeout=30)
        if response.status_code == 200:
            return response.text
        if response.status_code == 403:
            # DataDome ha identificato la richiesta: insistere peggiora solo
            # la situazione. Interrompiamo subito e lasciamo la cache parziale.
            raise RuntimeError(
                f"HTTP 403 su {item_id}: Vinted ha bloccato le pagine dettaglio"
            )
        if response.status_code == 429:
            if attempt == 0:
                retry_after = response.headers.get("Retry-After")
                try:
                    wait_time = max(float(retry_after), 1.0) if retry_after else 30.0
                except (TypeError, ValueError):
                    wait_time = 30.0
                wait_time = min(wait_time, 60.0)
                print(
                    f"[!] Rate limit Vinted (429) su {item_id}; "
                    f"attendo {wait_time:.0f}s prima dell'ultimo tentativo...",
                    flush=True,
                )
                time.sleep(wait_time)
                continue
            raise RuntimeError(f"HTTP 429 persistente per l'annuncio {item_id}")
        raise RuntimeError(f"HTTP {response.status_code} per l'annuncio {item_id}")

    raise RuntimeError(f"HTTP 429/403 persistente per l'annuncio {item_id}")


class _Throttle:
    """Enforce a minimum global interval with random jitter between detail requests."""

    def __init__(self, interval: float) -> None:
        self._interval = max(interval, 0.0)
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> None:
        if self._interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            jitter = random.uniform(0.0, self._interval * 0.35)
            wait_for = max(0.0, self._next_allowed - now)
            self._next_allowed = max(now, self._next_allowed) + self._interval + jitter
        if wait_for > 0:
            time.sleep(wait_for)


def _fetch_item_detail_isbns(
    scraper: Any,
    item_ids: list[str],
    *,
    delay: float,
    workers: int,
) -> tuple[dict[str, str | None], str | None]:
    """Fetch item detail pages, stopping early if rate-limited while preserving partial results."""
    results: dict[str, str | None] = {}
    throttle = _Throttle(delay)
    stop_event = threading.Event()
    abort_error: str | None = None
    abort_lock = threading.Lock()

    def fetch(item_id: str) -> tuple[str, str | None, str | None]:
        nonlocal abort_error
        if stop_event.is_set():
            return item_id, None, "SKIPPED"
        throttle.wait()
        if stop_event.is_set():
            return item_id, None, "SKIPPED"
        try:
            page = _fetch_item_html(scraper, item_id)
            isbns = _extract_isbns_from_item_html(page)
        except Exception as exc:  # noqa: BLE001 - reported and handled
            err_str = str(exc)
            if "HTTP 403" in err_str or "HTTP 429" in err_str:
                with abort_lock:
                    if abort_error is None:
                        abort_error = err_str
                    stop_event.set()
            return item_id, None, err_str
        return item_id, (isbns[0] if isbns else None), None

    if workers <= 1:
        outcomes = [fetch(item_id) for item_id in item_ids]
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(fetch, item_id) for item_id in item_ids]
            outcomes = [future.result() for future in as_completed(futures)]

    for item_id, isbn, error in outcomes:
        if error == "SKIPPED":
            continue
        if error:
            print(f"[-] Dettaglio annuncio {item_id}: {error}")
            continue
        results[item_id] = isbn

    return results, abort_error


def _load_item_cache(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Impossibile leggere la cache annunci {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Formato non valido nella cache annunci: {path}")
    cache: dict[str, dict[str, Any]] = {}
    for item_id, entry in data.items():
        if not isinstance(item_id, str) or not isinstance(entry, dict):
            raise ValueError(f"Formato non valido nella cache annunci: {path}")
        isbn = entry.get("isbn")
        if isbn is not None and not isinstance(isbn, str):
            raise ValueError(f"Formato non valido nella cache annunci: {path}")
        cache[item_id] = {"isbn": isbn}
    return cache


def _save_item_cache(path: Path, cache: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(cache, temporary_file, ensure_ascii=False, indent=2, sort_keys=True)
            temporary_file.write("\n")
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _collect_item_isbns(
    scraper: Any,
    items: list[Any],
    item_cache: dict[str, dict[str, Any]],
    *,
    fetch_details: bool,
    detail_delay: float,
    detail_workers: int,
    max_vinted_price: Decimal | None = DEFAULT_MAX_VINTED_PRICE,
    title_resolver: TitleIsbnResolver | None = None,
    all_editions: bool = True,
    max_editions: int = 0,
) -> tuple[dict[str, list[str]], str | None]:
    """Return the ISBNs found for each listing, plus any rate-limit error.

    The ISBN is searched in the title first. When it is not there, the title is
    resolved through the configured book catalogue (Google Books/Open Library).
    With ``all_editions`` every candidate above the similarity threshold is
    kept, not just the best one.
    """
    isbns_by_item: dict[str, list[str]] = {}
    pending: dict[str, Any] = {}
    skipped_expensive = 0

    for item in items:
        key = _item_identity(item)
        isbns = find_isbns(_item_text(item))
        isbns_by_item[key] = isbns
        item_id = _item_value(item, "id")
        if item_id is None:
            continue
        cache_key = str(item_id)
        cached = item_cache.get(cache_key)
        if cached and cached.get("isbn") and cached["isbn"] not in isbns:
            isbns.append(cached["isbn"])

        # Prima di scaricare una pagina dettaglio, prova a ricavare l'ISBN dal
        # titolo tramite i cataloghi librari: è la richiesta che evita il 429.
        if not isbns and title_resolver is not None:
            title = _item_value(item, "title")
            if isinstance(title, str) and title.strip():
                if all_editions:
                    matches = title_resolver.resolve_all(
                        title, limit=max_editions
                    )
                else:
                    match = title_resolver.resolve(title)
                    matches = [match] if match is not None else []
                for match in matches:
                    if match.isbn in isbns:
                        continue
                    isbns.append(match.isbn)
                    print(
                        f"[i] Titolo → ISBN {match.isbn} "
                        f"({match.source}, {match.score:.0%}): {title[:80]}"
                    )

        # Non scaricare la pagina dettaglio se abbiamo già un ISBN dal titolo
        # o se il prezzo è troppo alto.
        if fetch_details and cached is None and not isbns:
            if max_vinted_price is not None:
                item_price = _parse_item_price(item)
                if item_price is not None and item_price > max_vinted_price:
                    skipped_expensive += 1
                    continue
            pending[cache_key] = item

    abort_error: str | None = None
    if skipped_expensive > 0:
        print(
            f"[i] Saltati {skipped_expensive} annunci con prezzo > €{max_vinted_price:.2f}."
        )

    if pending:
        print(f"[i] Lettura dettaglio di {len(pending)} annunci...")
        fetched, abort_error = _fetch_item_detail_isbns(
            scraper,
            list(pending),
            delay=detail_delay,
            workers=detail_workers,
        )
        for item_id, isbn in fetched.items():
            item_cache[item_id] = {"isbn": isbn}
        for item in items:
            item_id = _item_value(item, "id")
            if item_id is None:
                continue
            cache_key = str(item_id)
            isbn = fetched.get(cache_key)
            if isbn is None:
                cached = item_cache.get(cache_key)
                isbn = cached.get("isbn") if cached else None
            if isbn:
                key = _item_identity(item)
                if isbn not in isbns_by_item[key]:
                    isbns_by_item[key].append(isbn)

    return isbns_by_item, abort_error




def evaluate_isbn(isbn, momox_client, database=None, *, cached_results=None):
    """Valuta un ISBN con Momox e, se possibile, lo salva nel database di mercato."""
    normalized = normalize_isbn(isbn)
    if normalized is None:
        raise ValueError(f"ISBN non valido: {isbn!r}")
    if database is not None:
        previous = database.get_valuation(normalized)
        if previous is not None and previous.status in {"offer", "no_offer"}:
            return previous
    result = momox_client.lookup(normalized)
    if database is not None:
        database.upsert_valuation(result, fallback_title=None)
    return result


def scan_vinted(
    scraper: Any,
    momox_client: MomoxClient | None,
    *,
    mode: str = "evaluate",
    database: Any = None,
    potentials_path: Path = DEFAULT_POTENTIALS,
    item_cache_path: Path = DEFAULT_ITEM_CACHE,
    fetch_details: bool = False,
    detail_delay: float = DEFAULT_DETAIL_DELAY_SECONDS,
    detail_workers: int = DEFAULT_DETAIL_WORKERS,
    max_vinted_price: Decimal | None = DEFAULT_MAX_VINTED_PRICE,
    title_resolver: TitleIsbnResolver | None = None,
    max_pages: int = MAX_PAGES_PER_SEARCH,
    all_editions: bool = True,
    max_editions: int = 0,
) -> int:
    """Scan Vinted searches and either save ISBNs or evaluate them with Momox.

    ``mode="isbn"`` only extracts ISBNs and appends them to the TXT file;
    ``mode="evaluate"`` additionally queries Momox and stores the valuations in
    the results JSON.
    """
    if mode not in {"isbn", "evaluate"}:
        raise ValueError("Modalità non valida: scegli 'isbn' oppure 'evaluate'.")
    if mode == "evaluate" and momox_client is None:
        raise ValueError("La modalità 'evaluate' richiede un client Momox.")
    if max_pages < 1:
        raise ValueError("Il numero massimo di pagine deve essere almeno 1.")
    evaluate = mode == "evaluate"
    saved_potentials = _load_saved_potential_isbns(potentials_path)
    cached_results = {}
    item_cache = _load_item_cache(item_cache_path)
    seen_isbns: set[str] = set()
    processed_count = 0
    skipped_saved = 0
    requested_page = False

    if title_resolver is not None:
        detail = (
            f", tutte le edizioni (max {max_editions or 'illimitate'})"
            if all_editions
            else ", solo il miglior ISBN per titolo"
        )
        print(
            f"[i] Ricerca ISBN dai titoli attiva "
            f"(fonti: {', '.join(title_resolver.providers) or 'nessuna'}, "
            f"cache: {title_resolver.cache_path}{detail})."
        )
        if all_editions and title_resolver.min_score > 0:
            print(
                "[i] Vengono salvati tutti i candidati con score >= "
                f"{title_resolver.min_score:.2f}; usa --title-min-score 0 per "
                "includere anche le corrispondenze più deboli."
            )
    elif not fetch_details:
        print(
            "[!] Nessuna fonte per gli ISBN: verranno salvati solo quelli "
            "scritti direttamente nei titoli degli annunci."
        )

    if fetch_details:
        price_info = (
            f"prezzo max Vinted €{max_vinted_price:.2f}"
            if max_vinted_price is not None
            else "nessun filtro prezzo"
        )
        print(
            f"[i] Lettura pagine dettaglio attiva: {detail_workers} worker, "
            f"{detail_delay:.2f}s (+jitter) tra richieste, {price_info}."
        )

    for query in SEARCHES:
        print(f"\n[*] Catalogo Vinted: {query}")
        page = 1
        previous_page_fingerprints: set[tuple[str, ...]] = set()

        while True:
            if requested_page:
                time.sleep(REQUEST_DELAY_SECONDS)
            requested_page = True
            try:
                items = (
                    scraper.search(
                        {
                            "search_text": query,
                            "page": page,
                            "attribute_ids[catalog]": BOOK_CATALOG_ID,
                        }
                    )
                    or []
                )
            except RuntimeError as exc:
                error_msg = str(exc)
                if "error code: 400" in error_msg or "HTTP 400" in error_msg:
                    print(
                        f"[=] Limite pagine raggiunto per '{query}' alla pagina {page} (HTTP 400)."
                    )
                    break
                raise

            if not items:
                print(f"[=] Fine risultati per '{query}' alla pagina {page}.")
                break

            fingerprint = tuple(_item_identity(item) for item in items)
            if fingerprint in previous_page_fingerprints:
                print(f"[=] Pagina ripetuta per '{query}'; termino la paginazione.")
                break
            previous_page_fingerprints.add(fingerprint)

            print(f"[*] Pagina {page}: {len(items)} annunci.")
            isbns_by_item, abort_error = _collect_item_isbns(
                scraper,
                items,
                item_cache,
                fetch_details=fetch_details,
                detail_delay=detail_delay,
                detail_workers=detail_workers,
                max_vinted_price=max_vinted_price,
                title_resolver=title_resolver,
                all_editions=all_editions,
                max_editions=max_editions,
            )
            # Salva subito le cache anche se si è verificato un rate limit a metà pagina.
            if fetch_details:
                _save_item_cache(item_cache_path, item_cache)
            if title_resolver is not None:
                title_resolver.save()

            for item in items:
                listing_title = _item_value(item, "title")
                if not isinstance(listing_title, str):
                    listing_title = None
                for isbn in isbns_by_item.get(_item_identity(item), []):
                    if isbn in seen_isbns:
                        continue
                    seen_isbns.add(isbn)
                    # Gli ISBN già nel TXT non vanno rivalutati né riscritti.
                    if isbn in saved_potentials:
                        skipped_saved += 1
                        continue
                    processed_count += 1

                    if not evaluate:
                        if _append_potential_isbn(
                            isbn,
                            potentials_path,
                            saved_potentials,
                            title=listing_title,
                        ):
                            print(f"[+] ISBN aggiunto ai potenziali: {isbn}")
                        continue

                    result = evaluate_isbn(
                        isbn,
                        momox_client,
                        database,
                    )
                    if result.error:
                        print(f"[-] Errore Momox per {isbn}: {result.error}")
                        if "HTTP 403" in result.error or "HTTP 429" in result.error:
                            raise RuntimeError(
                                "Momox ha negato l'accesso o applicato un rate limit; "
                                "scansione interrotta."
                            )
                        continue
                    if result.price is None:
                        print(f"[-] Nessuna offerta Momox per {isbn}.")
                        continue
                    print(f"[v] ISBN {isbn}: Momox €{result.price:.2f}")
                    if result.price > MINIMUM_MOMOX_PRICE and _append_potential_isbn(
                        isbn,
                        potentials_path,
                        saved_potentials,
                        title=listing_title,
                    ):
                        print(f"[+] ISBN aggiunto ai potenziali: {isbn}")

            if abort_error:
                raise VintedRateLimitError(
                    f"Vinted ha negato l'accesso alle pagine dettaglio o applicato "
                    f"un rate limit ({abort_error}); cache parziale salvata e scansione interrotta."
                )

            if page >= max_pages:
                print(
                    f"[=] Raggiunto il limite di "
                    f"{max_pages} pagine per '{query}' (fallback)."
                )
                break
            page += 1

    if title_resolver is not None:
        title_resolver.save()
    if skipped_saved:
        print(
            f"[i] ISBN già presenti nel TXT, saltati senza rivalutarli: "
            f"{skipped_saved}."
        )
    return processed_count


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Scansiona i cataloghi Vinted, ricava gli ISBN dai titoli con Google "
            "Books/Open Library e li salva oppure li valuta subito con Momox."
        )
    )
    parser.add_argument(
        "--mode",
        choices=("isbn", "evaluate"),
        default="isbn",
        help=(
            "isbn: estrae e salva solo gli ISBN nel TXT (default), senza chiamare "
            "Momox; evaluate: valuta subito gli ISBN con Momox e aggiorna il JSON."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Archivio JSON delle valutazioni Momox (usato solo con --mode evaluate).",
    )
    parser.add_argument(
        "--potentials-output",
        type=Path,
        default=DEFAULT_POTENTIALS,
        help="File TXT dove aggiungere gli ISBN trovati.",
    )
    parser.add_argument(
        "--item-cache",
        type=Path,
        default=DEFAULT_ITEM_CACHE,
        help="Cache JSON degli ISBN letti dalle pagine dettaglio (solo con --details).",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help=(
            "Scarica anche le pagine dettaglio per cercare l'ISBN strutturato. "
            "Sconsigliato: è la causa principale dei blocchi 429 di Vinted."
        ),
    )
    parser.add_argument(
        "--no-details",
        action="store_true",
        help="Compatibilità: le pagine dettaglio sono già disattivate per default.",
    )
    parser.add_argument(
        "--detail-delay",
        type=float,
        default=DEFAULT_DETAIL_DELAY_SECONDS,
        help="Intervallo minimo globale tra richieste alle pagine dettaglio (secondi).",
    )
    parser.add_argument(
        "--detail-workers",
        type=int,
        default=DEFAULT_DETAIL_WORKERS,
        help="Numero di richieste dettaglio eseguite in parallelo.",
    )
    parser.add_argument(
        "--max-vinted-price",
        type=Decimal,
        default=DEFAULT_MAX_VINTED_PRICE,
        help="Prezzo massimo su Vinted oltre il quale ignorare il dettaglio (0 per disabilitare).",
    )
    parser.add_argument(
        "--title-source",
        choices=TITLE_SOURCES,
        default="auto",
        help=(
            "Fonte per ricavare l'ISBN dal titolo: auto (Google Books se c'è "
            "GOOGLE_BOOKS_API_KEY, poi Open Library), google, openlibrary o none."
        ),
    )
    parser.add_argument(
        "--title-cache",
        type=Path,
        default=DEFAULT_TITLE_CACHE,
        help="Cache JSON dei titoli già risolti in ISBN.",
    )
    parser.add_argument(
        "--title-delay",
        type=float,
        default=1.0,
        help=(
            "Attesa minima tra due richieste ai cataloghi librari "
            f"(default: {1.0})."
        ),
    )
    parser.add_argument(
        "--title-min-score",
        type=float,
        default=None,
        help=(
            "Filtro di somiglianza (0-1) tra titolo Vinted e risultato del "
            "catalogo per accettare un ISBN. Default: 0 (nessun filtro) con la "
            f"modalità multi-edizione, {DEFAULT_TITLE_MIN_SCORE:.2f} con "
            "--best-only."
        ),
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=MAX_PAGES_PER_SEARCH,
        help=f"Numero massimo di pagine Vinted per ricerca (default: {MAX_PAGES_PER_SEARCH}).",
    )
    parser.add_argument(
        "--best-only",
        action="store_true",
        help=(
            "Salva solo il miglior ISBN per ogni titolo (comportamento vecchio). "
            "Di default vengono invece salvate tutte le edizioni trovate."
        ),
    )
    parser.add_argument(
        "--all-editions",
        action="store_true",
        help=(
            "Compatibilità: tutte le edizioni sono già il comportamento "
            "predefinito; questa opzione non serve più."
        ),
    )
    parser.add_argument(
        "--max-editions",
        type=int,
        default=0,
        metavar="N",
        help=(
            "Numero massimo di ISBN salvati per singolo titolo "
            f"(default: {0} = nessun limite)."
        ),
    )
    parser.add_argument(
        "--momox-delay",
        type=float,
        default=0.2,
        metavar="SEC",
        help=(
            "Attesa iniziale tra richieste Momox "
            f"(default: {0.2})."
        ),
    )
    parser.add_argument(
        "--momox-max-delay",
        type=float,
        default=10.0,
        metavar="SEC",
        help=(
            "Attesa massima Momox dopo blocchi/errori "
            f"(default: {10.0})."
        ),
    )
    parser.add_argument(
        "--momox-retries",
        type=int,
        default=3,
        metavar="N",
        help=(
            "Tentativi extra per ISBN su errori Momox "
            f"(default: {3})."
        ),
    )
    args = parser.parse_args()
    if args.detail_delay < 0:
        parser.error("--detail-delay non può essere negativo.")
    if args.detail_workers < 1:
        parser.error("--detail-workers deve essere almeno 1.")
    if args.details and args.no_details:
        parser.error("--details e --no-details non possono essere usati insieme.")
    if args.best_only and args.all_editions:
        parser.error("--best-only e --all-editions non possono essere usati insieme.")
    all_editions = not args.best_only
    if args.title_delay < 0:
        parser.error("--title-delay non può essere negativo.")
    title_min_score = args.title_min_score
    if title_min_score is None:
        title_min_score = DEFAULT_TITLE_MIN_SCORE if args.best_only else 0.0
    if not 0 <= title_min_score <= 1:
        parser.error("--title-min-score deve essere tra 0 e 1.")
    if args.max_pages < 1:
        parser.error("--max-pages deve essere almeno 1.")
    if args.max_editions < 0:
        parser.error("--max-editions non può essere negativo.")
    if args.momox_delay < 0:
        parser.error("--momox-delay non può essere negativo.")
    if args.momox_max_delay < args.momox_delay:
        parser.error("--momox-max-delay deve essere >= --momox-delay.")
    if args.momox_retries < 0:
        parser.error("--momox-retries non può essere negativo.")

    max_price: Decimal | None = args.max_vinted_price
    if max_price is not None and max_price <= 0:
        max_price = None

    load_dotenv(PROJECT_DIR / ".env")
    try:
        from vinted_scraper import VintedScraper
    except ImportError:
        parser.error(
            "Dipendenza mancante: installa vinted-scraper nell'ambiente del progetto."
        )

    title_resolver: TitleIsbnResolver | None = None
    if args.title_source != "none":
        try:
            title_resolver = TitleIsbnResolver(
                args.title_cache,
                source=args.title_source,
                delay=args.title_delay,
                min_score=title_min_score,
            )
        except (OSError, ValueError) as exc:
            parser.error(str(exc))

    database = None
    if args.mode == "evaluate":
        from arbitrage.storage.market import MarketDatabase

        database = MarketDatabase(
            PROJECT_DIR / "data" / "markets" / "books.db"
        ).initialize()

    try:
        count = scan_vinted(
            VintedScraper("https://www.vinted.it"),
            (
                MomoxClient(
                    min_delay=args.momox_delay,
                    max_delay=args.momox_max_delay,
                    retries=args.momox_retries,
                )
                if args.mode == "evaluate"
                else None
            ),
            mode=args.mode,
            database=database,
            potentials_path=args.potentials_output,
            item_cache_path=args.item_cache,
            fetch_details=args.details,
            detail_delay=args.detail_delay,
            detail_workers=args.detail_workers,
            max_vinted_price=max_price,
            title_resolver=title_resolver,
            max_pages=args.max_pages,
            all_editions=all_editions,
            max_editions=args.max_editions,
        )
    except KeyboardInterrupt:
        if title_resolver is not None:
            title_resolver.save()
        print("\n[!] Scansione interrotta dall'utente; i risultati raccolti sono salvati.")
        return 130
    except (OSError, ProviderConfigurationError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    finally:
        if title_resolver is not None:
            title_resolver.close()

    if args.mode == "evaluate":
        print(f"\nScansione completata. ISBN nuovi valutati: {count}.")
        print(f"Valutazioni Momox: {args.output}")
        print(f"ISBN sopra €{MINIMUM_MOMOX_PRICE:.2f}: {args.potentials_output}")
    else:
        print(f"\nScansione completata. ISBN nuovi trovati: {count}.")
        print(f"ISBN potenziali: {args.potentials_output}")
        print(
            "Per valutarli con Momox e cercare gli annunci: "
            f"python test1.py {args.potentials_output} --no-extra-inputs"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())