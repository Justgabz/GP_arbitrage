"""Estrae ISBN promettenti dai cataloghi e li salva in CSV e TXT.

Requisiti:
    pip install requests beautifulsoup4
"""

import argparse
import csv
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse

import requests

from arbitrage.registry import register_codes


# ------------------------------------------------------------
# CONFIGURAZIONE
# ------------------------------------------------------------

MIN_LIST_PRICE = 30.0     # scarta libri economici
DELAY = 1.5               # pausa fra pagine del catalogo
REQUEST_ATTEMPTS = 3
RETRY_BACKOFF = 2.0

HEADERS = {
    "User-Agent": "ISBN-Scout/2.0 (personal book catalog research)"
}

SIMONE_CATALOGS = [
    "https://edizioni.simone.it/libri-catalogo/concorsi/",
    "https://edizioni.simone.it/libri-catalogo/universitaria/",
    "https://edizioni.simone.it/libri-catalogo/novita-e-nuove-edizioni-catalogo/",
]
SIMONE_CATALOG_NAMES = ("concorsi", "universitaria", "novita")

OPENLIBRARY_SEARCHES = (
    ("medicina-interna", 'title:"medicina interna"', "ita"),
    (
        "harrison-medicina-interna",
        'title:"Harrison\'s Principles of Internal Medicine"',
        "eng",
    ),
    ("harrison-manual-medicina", 'title:"Harrison manual of medicine"', "eng"),
    ("rugarli-medicina-interna", 'title:"Rugarli medicina interna"', "ita"),
    ("netter-anatomia", 'title:"Netter Atlas of Human Anatomy"', "eng"),
    ("gray-anatomia", 'title:"Gray\'s Anatomy"', "eng"),
    ("atlante-anatomia", 'title:"atlante di anatomia"', "ita"),
    (
        "robbins-cotran",
        'title:"Robbins and Cotran Pathologic Basis of Disease"',
        "eng",
    ),
    ("robbins-cotran-italiano", 'title:"Robbins e Cotran"', "ita"),
    ("anatomia-patologica", 'title:"anatomia patologica"', "ita"),
    ("chirurgia-generale", 'title:"general surgery textbook"', "eng"),
    ("chirurgia-generale-italiana", 'title:"chirurgia generale"', "ita"),
    ("chirurgia-specialistica", 'title:"chirurgia specialistica"', "ita"),
    ("risonanza-magnetica", 'title:"Risonanza magnetica"', "ita"),
    ("farmacologia-clinica", 'title:"farmacologia generale e clinica"', "ita"),
    ("tecnologia-farmaceutica", 'title:"tecnologia farmaceutica"', "ita"),
    ("pediatria-nelson", 'title:"Nelson Textbook of Pediatrics"', "eng"),
    ("fisiologia-medica", 'title:"medical physiology textbook"', "eng"),
    ("neuroscienze", 'title:"neuroscience textbook"', "eng"),
    ("terapia-implantare", 'title:"terapia implantare"', "ita"),
    ("ecg", 'title:"ECG"', "ita"),
    ("microbiologia-medica", 'title:"microbiologia medica"', "ita"),
    ("manuale-pediatria", 'title:"manuale di pediatria"', "ita"),
    ("fisiologia-italiana", 'title:"fisiologia medica"', "ita"),
    ("neuroscienze-italiane", 'title:"neuroscienze"', "ita"),
    (
        "atlante-risonanza-magnetica",
        'title:"magnetic resonance imaging atlas"',
        "eng",
    ),
    ("codice-civile", 'title:"codice civile"', "ita"),
    ("codice-penale", 'title:"codice penale"', "ita"),
    ("diritto-amministrativo", 'title:"diritto amministrativo"', "ita"),
    ("professioni-sanitarie", 'title:"professioni sanitarie"', "ita"),
)
OPENLIBRARY_URL = "https://openlibrary.org/search.json"
OPENLIBRARY_RESULTS_PER_QUERY = 30
OPENLIBRARY_FIELDS = "title,isbn,publisher,number_of_pages_median"


def _openlibrary_search_url(query: str, language: str) -> str:
    return (
        f"{OPENLIBRARY_URL}?"
        + urlencode(
            {
                "q": f"{query} AND language:{language}",
                "limit": OPENLIBRARY_RESULTS_PER_QUERY,
                "fields": OPENLIBRARY_FIELDS,
            }
        )
    )


OPENLIBRARY_CATALOGS = [
    _openlibrary_search_url(query, language)
    for _, query, language in OPENLIBRARY_SEARCHES
]
CATALOGS = SIMONE_CATALOGS + OPENLIBRARY_CATALOGS

# Parole che aumentano la probabilità di buona valutazione momox
HIGH_VALUE_KEYWORDS = [
    "codice", "manuale", "compendio", "giuridico", "tributario",
    "amministrativo", "civile", "penale", "concorsi", "quiz",
    "medicina", "infermieristica", "economia", "ingegneria",
    "diritto", "fisioterapia", "farmacia", "test", "ammissione",
    "anatomia", "atlante", "patologica", "chirurgia", "farmacologia",
    "pediatria", "fisiologia", "neuroscienze", "implantare", "risonanza",
    "radiologia", "microbiologia", "odontoiatria", "trattato", "commentato",
    "operativo", "volume", "volumi", "vol.", "ecg", "tecnologia",
    "harrison", "robbins", "cotran", "netter", "rugarli", "nelson", "gray",
]
OUTPUT_DIR = Path(__file__).resolve().parents[4] / "data" / "estrazione_libri"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
CSV_OUTPUT = OUTPUT_DIR / "isbn_potenziali.csv"
TXT_OUTPUT = OUTPUT_DIR / "isbn_potenziali.txt"
POINTER_FILE = OUTPUT_DIR / "checkpoint_ricerca_isbn.txt"


# ------------------------------------------------------------
# ISBN
# ------------------------------------------------------------

def valid_isbn13(isbn: str) -> bool:
    if not re.fullmatch(r"97[89]\d{10}", isbn):
        return False

    total = sum(
        int(d) * (1 if i % 2 == 0 else 3)
        for i, d in enumerate(isbn[:12])
    )
    return (10 - total % 10) % 10 == int(isbn[-1])


def normalize_isbn(raw: str) -> str | None:
    isbn = re.sub(r"[^0-9Xx]", "", raw or "").upper()

    if len(isbn) == 13:
        return isbn if valid_isbn13(isbn) else None

    if len(isbn) == 10 and re.fullmatch(r"\d{9}[\dX]", isbn):
        checksum = sum(
            (10 - index) * (10 if digit == "X" else int(digit))
            for index, digit in enumerate(isbn)
        )
        if checksum % 11 != 0:
            return None

        core = "978" + isbn[:9]
        total = sum(
            int(d) * (1 if i % 2 == 0 else 3)
            for i, d in enumerate(core)
        )
        candidate = core + str((10 - total % 10) % 10)
        return candidate if valid_isbn13(candidate) else None

    return None


def extract_price(text: str) -> float | None:
    if not text:
        return None

    match = re.search(
        r"(\d{1,3}(?:\.\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*€",
        text,
    )
    if not match:
        return None

    value = match.group(1)

    if "," in value and "." in value:
        value = value.replace(".", "").replace(",", ".")
    elif value.count(".") > 1:
        value = value.replace(".", "")
    else:
        value = value.replace(",", ".")

    try:
        return float(value)
    except ValueError:
        return None


# ------------------------------------------------------------
# MODELLO
# ------------------------------------------------------------

@dataclass
class Book:
    isbn13: str
    title: str
    publisher: str
    list_price: float | None
    source_url: str
    page_count: int | None = None

    @property
    def score(self) -> float:
        score = 0.0

        # Prezzo di listino: il segnale principale
        if self.list_price:
            if self.list_price >= 70:
                score += 60
            elif self.list_price >= 55:
                score += 50
            elif self.list_price >= 45:
                score += 40
            elif self.list_price >= 35:
                score += 30
            elif self.list_price >= 25:
                score += 15

        if self.page_count:
            if self.page_count >= 1000:
                score += 35
            elif self.page_count >= 700:
                score += 30
            elif self.page_count >= 500:
                score += 20
            elif self.page_count >= 300:
                score += 10
            elif self.page_count >= 200:
                score += 5

        title_lower = (self.title or "").lower()

        # Tipologia di libro
        for keyword in HIGH_VALUE_KEYWORDS:
            if keyword in title_lower:
                score += 6

        # I codici legislative sono spesso i più richiesti
        if "codice" in title_lower:
            score += 10

        return score


@dataclass(frozen=True)
class SearchCheckpoint:
    catalogs: tuple[str, ...]
    catalog_index: int
    page_url: str | None
    completed: bool = False


# ------------------------------------------------------------
# CRAWLER
# ------------------------------------------------------------

def _product_url(href: str, page_url: str) -> str | None:
    url = urljoin(page_url, href)
    parsed_url = urlparse(url)
    page_host = urlparse(page_url).hostname
    if parsed_url.hostname != page_host or not parsed_url.path.startswith("/libri/"):
        return None
    return url.split("#", 1)[0]


def _book_from_card(card, page_url: str, publisher: str) -> Book | None:
    title_node = card.select_one(".wd-entities-title a[href], h3 a[href]")
    if not title_node:
        return None

    product_url = _product_url(title_node.get("href") or "", page_url)
    title = title_node.get_text(" ", strip=True)
    if not product_url or not title:
        return None

    isbn13 = None
    sku = card.select_one("[data-product_sku]")
    if sku:
        isbn13 = normalize_isbn(sku.get("data-product_sku", ""))

    if not isbn13:
        details = card.select_one(".extra-field-loop")
        if details:
            match = re.search(
                r"\bISBN\s*[:#]?\s*((?:97[89][-\s]?)?(?:\d[-\s]?){9}[\dxX])\b",
                details.get_text(" ", strip=True),
                re.IGNORECASE,
            )
            if match:
                isbn13 = normalize_isbn(match.group(1))

    if not isbn13:
        return None

    price_node = card.select_one(".price del") or card.select_one(
        ".price .woocommerce-Price-amount"
    )
    price = extract_price(price_node.get_text(" ", strip=True) if price_node else "")
    if price is None or price < MIN_LIST_PRICE:
        return None

    return Book(
        isbn13=isbn13,
        title=title,
        publisher=publisher,
        list_price=price,
        source_url=product_url,
    )


def parse_catalog_page(
    url: str, publisher: str, session: requests.Session
) -> tuple[list[Book], str | None]:
    parsed_url = urlparse(url)
    if parsed_url.hostname in {"openlibrary.org", "www.openlibrary.org"}:
        if parsed_url.path != "/search.json":
            raise ValueError(f"URL Open Library non supportato: {url}")
        return _parse_openlibrary_page(url, session)

    for attempt in range(1, REQUEST_ATTEMPTS + 1):
        try:
            response = session.get(url, headers=HEADERS, timeout=20)
            response.raise_for_status()
            break
        except requests.exceptions.RequestException as exc:
            status_code = (
                exc.response.status_code
                if isinstance(exc, requests.exceptions.HTTPError) and exc.response
                else None
            )
            retryable = isinstance(
                exc,
                (requests.exceptions.ConnectionError, requests.exceptions.Timeout),
            ) or status_code == 408 or (
                status_code is not None and status_code >= 500
            )
            if not retryable or attempt == REQUEST_ATTEMPTS:
                raise

            delay = RETRY_BACKOFF * (2 ** (attempt - 1))
            print(
                f"[!] Errore temporaneo durante il caricamento di {url} "
                f"({type(exc).__name__}: {exc}); nuovo tentativo "
                f"{attempt + 1}/{REQUEST_ATTEMPTS} tra {delay:g}s."
            )
            time.sleep(delay)

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(response.text, "html.parser")

    books = [
        book
        for card in soup.select(".product-grid-item")
        if (book := _book_from_card(card, url, publisher)) is not None
    ]

    next_page = soup.select_one('link[rel="next"][href], a.next.page-numbers[href]')
    next_url = (
        urljoin(url, next_page.get("href"))
        if next_page and next_page.get("href")
        else None
    )
    if next_url and urlparse(next_url).hostname != urlparse(url).hostname:
        next_url = None

    return books, next_url


def _parse_openlibrary_page(
    url: str, session: requests.Session
) -> tuple[list[Book], None]:
    response = session.get(
        url,
        headers={
            "User-Agent": "ISBN-Scout/2.0 (personal book catalog research)",
            "Accept": "application/json",
        },
        timeout=20,
    )
    response.raise_for_status()
    try:
        data = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Risposta JSON Open Library non valida per {url}: {exc}"
        ) from exc

    documents = data.get("docs") if isinstance(data, dict) else None
    if not isinstance(documents, list):
        raise ValueError(f"Risposta Open Library senza elenco 'docs' per {url}")

    books: list[Book] = []
    for document in documents:
        if not isinstance(document, dict):
            continue
        title = document.get("title")
        if not isinstance(title, str) or not title.strip():
            continue

        raw_publishers = document.get("publisher")
        publisher = (
            next(
                (
                    value.strip()
                    for value in raw_publishers
                    if isinstance(value, str) and value.strip()
                ),
                "Open Library",
            )
            if isinstance(raw_publishers, list)
            else "Open Library"
        )
        raw_page_count = document.get("number_of_pages_median")
        page_count = (
            raw_page_count
            if isinstance(raw_page_count, int) and not isinstance(raw_page_count, bool)
            else None
        )

        raw_isbns = document.get("isbn")
        if not isinstance(raw_isbns, list):
            continue
        for raw_isbn in raw_isbns:
            if not isinstance(raw_isbn, str):
                continue
            isbn13 = normalize_isbn(raw_isbn)
            if isbn13:
                books.append(
                    Book(
                        isbn13=isbn13,
                        title=title.strip(),
                        publisher=publisher,
                        list_price=None,
                        source_url=f"https://openlibrary.org/isbn/{isbn13}",
                        page_count=page_count,
                    )
                )

    return books, None


def _read_existing_books() -> dict[str, Book]:
    existing: dict[str, Book] = {}
    if CSV_OUTPUT.is_file():
        with CSV_OUTPUT.open(encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            if not reader.fieldnames or "isbn13" not in reader.fieldnames:
                raise ValueError(f"Colonna 'isbn13' mancante in {CSV_OUTPUT}")
            for row in reader:
                # Usa solo il campo ISBN (tollerante a spazi/hyphen o '| titolo').
                raw_col = str(row.get("isbn13") or "").split("|", maxsplit=1)[0]
                isbn = normalize_isbn(raw_col)
                if not isbn or isbn in existing:
                    continue
                raw_price = (row.get("prezzo_listino") or "").strip()
                try:
                    price = float(raw_price) if raw_price else None
                except ValueError:
                    price = None
                raw_page_count = (row.get("pagine") or "").strip()
                try:
                    page_count = int(raw_page_count) if raw_page_count else None
                except ValueError:
                    page_count = None
                existing[isbn] = Book(
                    isbn13=isbn,
                    title=(row.get("titolo") or "").strip(),
                    publisher=(row.get("editore") or "").strip(),
                    list_price=price,
                    source_url=(row.get("url") or "").strip(),
                    page_count=page_count,
                )

    if TXT_OUTPUT.is_file():
        with TXT_OUTPUT.open(encoding="utf-8", errors="ignore") as source:
            for raw_line in source:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                # Righe nel formato 'ISBN | Titolo' (scritte da harvest vinted):
                # valida SOLO la parte ISBN, altrimenti i numeri del titolo/anno
                # si concatenano all'ISBN e la linea viene persa all'export!
                if "|" in line:
                    raw_code, raw_title = line.split("|", maxsplit=1)
                else:
                    raw_code, raw_title = line, ""
                isbn = normalize_isbn(raw_code)
                if isbn and isbn not in existing:
                    existing[isbn] = Book(
                        isbn13=isbn,
                        title=raw_title.strip(),
                        publisher="",
                        list_price=None,
                        source_url="",
                    )

    return existing


def _read_checkpoint() -> SearchCheckpoint | None:
    if not POINTER_FILE.exists():
        return None

    try:
        contents = POINTER_FILE.read_text(encoding="utf-8").strip()
        data = json.loads(contents)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"Checkpoint non leggibile in {POINTER_FILE}: {exc}"
        ) from exc

    if isinstance(data, int) and data >= 0:
        print(
            f"[!] Il checkpoint numerico precedente ({data}) non identifica una pagina. "
            "Riparto dall'inizio per non saltare libri."
        )
        return None

    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError(
            f"Formato checkpoint non valido in {POINTER_FILE}."
        )

    catalogs = data.get("catalogs")
    catalog_index = data.get("catalog_index")
    page_url = data.get("page_url")
    completed = data.get("completed")
    if (
        not isinstance(catalogs, list)
        or not all(isinstance(url, str) for url in catalogs)
        or not isinstance(catalog_index, int)
        or isinstance(catalog_index, bool)
        or not isinstance(completed, bool)
        or (page_url is not None and not isinstance(page_url, str))
    ):
        raise ValueError(
            f"Formato checkpoint non valido in {POINTER_FILE}: campi mancanti o errati."
        )

    if completed:
        if catalog_index != len(catalogs) or page_url is not None:
            raise ValueError(f"Checkpoint completato non valido in {POINTER_FILE}.")
    elif not 0 <= catalog_index < len(catalogs) or not page_url:
        raise ValueError(f"Posizione checkpoint non valida in {POINTER_FILE}.")

    return SearchCheckpoint(tuple(catalogs), catalog_index, page_url, completed)


def _write_checkpoint(checkpoint: SearchCheckpoint) -> None:
    POINTER_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=POINTER_FILE.parent,
            prefix=f".{POINTER_FILE.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(
                {
                    "version": 1,
                    "catalogs": list(checkpoint.catalogs),
                    "catalog_index": checkpoint.catalog_index,
                    "page_url": checkpoint.page_url,
                    "completed": checkpoint.completed,
                },
                temporary_file,
                ensure_ascii=False,
                indent=2,
            )
            temporary_file.write("\n")
        os.replace(temporary_path, POINTER_FILE)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _rank_books(books: dict[str, Book]) -> list[Book]:
    return sorted(
        books.values(),
        key=lambda book: (
            -book.score,
            -(book.list_price or 0),
            book.title.casefold(),
            book.isbn13,
        ),
    )


def _commit_progress(
    existing: dict[str, Book],
    found: dict[str, Book],
    checkpoint: SearchCheckpoint,
    results_changed: bool,
) -> None:
    if results_changed:
        export(_rank_books(existing | found), announce=False)
    _write_checkpoint(checkpoint)


def _catalogs_from(selector: str | None) -> list[str]:
    if selector is None or selector == "tutti":
        return CATALOGS.copy()

    if selector in SIMONE_CATALOG_NAMES:
        return CATALOGS[SIMONE_CATALOG_NAMES.index(selector):]

    if selector == "openlibrary":
        return OPENLIBRARY_CATALOGS.copy()

    if selector in CATALOGS:
        return CATALOGS[CATALOGS.index(selector):]

    parsed_url = urlparse(selector)
    if parsed_url.scheme in {"http", "https"} and parsed_url.netloc:
        return [selector]

    raise ValueError(
        "Catalogo non riconosciuto. Usa 'tutti', uno tra "
        f"{', '.join((*SIMONE_CATALOG_NAMES, 'openlibrary'))}, "
        "oppure un URL http/https."
    )


def build_candidates(
    limit: int | None = None,
    resume: bool = True,
) -> list[Book]:
    if limit is not None and limit <= 0:
        return []

    existing = _read_existing_books()
    found: dict[str, Book] = {}
    seen_isbns: set[str] = set()
    catalogs = tuple(CATALOGS)
    if not catalogs:
        raise ValueError("Nessun catalogo configurato per la scansione.")

    saved_checkpoint = _read_checkpoint() if resume else None
    if (
        saved_checkpoint
        and not saved_checkpoint.completed
        and saved_checkpoint.catalogs == catalogs
    ):
        catalog_index = saved_checkpoint.catalog_index
        page_url = saved_checkpoint.page_url
        print(f"[*] Ripresa dal checkpoint URL: {page_url}")
    else:
        if saved_checkpoint and saved_checkpoint.catalogs != catalogs:
            print(
                "[!] Il checkpoint appartiene a un'altra selezione di cataloghi; "
                "inizio dal primo catalogo selezionato."
            )
        elif saved_checkpoint and saved_checkpoint.completed:
            print("[*] La scansione precedente era completa; riparto dal primo catalogo.")
        elif not resume:
            print("[*] Ripartenza richiesta: ignoro il checkpoint precedente.")
        catalog_index = 0
        page_url = catalogs[0]

    if limit is None:
        print(
            "[!] Nessun limite impostato. Premi Ctrl+C per fermare la scansione "
            "ed esportare i risultati."
        )
    else:
        print(f"[*] Limite: {limit} nuovi ISBN in questa esecuzione.")
    print(f"[*] Checkpoint URL: {POINTER_FILE.name}")

    active_checkpoint = SearchCheckpoint(catalogs, catalog_index, page_url)
    _write_checkpoint(active_checkpoint)
    visited_pages: set[str] = set()
    active_catalog_index: int | None = None

    try:
        with requests.Session() as session:
            while catalog_index < len(catalogs) and page_url:
                if active_catalog_index != catalog_index:
                    print(f"[*] Catalogo: {catalogs[catalog_index]}")
                    active_catalog_index = catalog_index
                    visited_pages = set()

                if page_url in visited_pages:
                    print(
                        f"[!] Rilevato un ciclo di pagine su {page_url}; "
                        "passo al catalogo successivo."
                    )
                    catalog_index += 1
                    page_url = (
                        catalogs[catalog_index]
                        if catalog_index < len(catalogs)
                        else None
                    )
                    active_checkpoint = SearchCheckpoint(
                        catalogs, catalog_index, page_url, page_url is None
                    )
                    _write_checkpoint(active_checkpoint)
                    continue

                visited_pages.add(page_url)
                active_checkpoint = SearchCheckpoint(
                    catalogs, catalog_index, page_url
                )
                _write_checkpoint(active_checkpoint)
                try:
                    books, next_page = parse_catalog_page(
                        page_url, "Edizioni Simone", session
                    )
                except requests.exceptions.RequestException as exc:
                    print(
                        f"\n[!] Scansione sospesa: errore HTTP/rete su {page_url} "
                        f"({type(exc).__name__}: {exc}). "
                        "I nuovi ISBN trovati sono stati salvati; al prossimo avvio "
                        "verrà riprovato questo URL."
                    )
                    return _rank_books(existing | found)

                added_this_page = 0
                already_saved_this_page = 0
                duplicate_this_page = 0
                for book in books:
                    if book.isbn13 in seen_isbns:
                        duplicate_this_page += 1
                        continue
                    seen_isbns.add(book.isbn13)

                    if book.isbn13 in existing or book.isbn13 in found:
                        already_saved_this_page += 1
                        continue

                    found[book.isbn13] = book
                    added_this_page += 1
                    price = (
                        f"{book.list_price:.2f} €"
                        if book.list_price is not None
                        else "listino n/d"
                    )
                    print(
                        f"    [+] {book.isbn13} | {price} | score {book.score} | "
                        f"{book.title[:60]}"
                    )
                    _commit_progress(existing, found, active_checkpoint, True)

                    if limit is not None and len(found) >= limit:
                        print(f"[*] Limite raggiunto: {limit} nuovi ISBN.")
                        return _rank_books(existing | found)

                print(
                    f"    -> {len(books)} libri validi; "
                    f"{added_this_page} nuovi aggiunti, "
                    f"{already_saved_this_page} già presenti nei file, "
                    f"{duplicate_this_page} duplicati nella scansione."
                )

                if next_page and next_page not in visited_pages:
                    page_url = next_page
                elif next_page:
                    print(
                        f"[!] La pagina successiva {next_page} è già stata visitata; "
                        "passo al catalogo successivo."
                    )
                    catalog_index += 1
                    page_url = (
                        catalogs[catalog_index]
                        if catalog_index < len(catalogs)
                        else None
                    )
                else:
                    catalog_index += 1
                    page_url = (
                        catalogs[catalog_index]
                        if catalog_index < len(catalogs)
                        else None
                    )

                active_checkpoint = SearchCheckpoint(
                    catalogs,
                    catalog_index,
                    page_url,
                    page_url is None,
                )
                _write_checkpoint(active_checkpoint)
                if page_url:
                    time.sleep(DELAY)

            print("[v] Scansione di tutti i cataloghi completata.")

    except KeyboardInterrupt:
        print(
            "\n[!] Interruzione manuale ricevuta. Salvo subito i risultati raccolti "
            "e mantengo nel checkpoint l'URL della pagina corrente."
        )
        _commit_progress(existing, found, active_checkpoint, bool(found))

    return _rank_books(existing | found)

# ------------------------------------------------------------
# EXPORT
# ------------------------------------------------------------

def export(books: list[Book], announce: bool = True) -> None:
    # Non-distruttivo: include sempre i codici gia' presenti su disco (TXT o CSV)
    # cosi' anche una lista parziale non puo' cancellare ISBN raccolti da altre
    # fonti (es. Vinted) o da run precedenti.
    unique_books: dict[str, Book] = dict(_read_existing_books())
    for book in books:
        isbn = normalize_isbn(getattr(book, "isbn13", "") or "")
        if isbn and isbn not in unique_books:
            unique_books[isbn] = book
        elif isbn and (not unique_books[isbn].title and book.title):
            # Arricchisci metadati mancanti senza mai togliere un codice.
            unique_books[isbn] = book
    ranked_books = _rank_books(unique_books)

    temporary_paths: list[tuple[Path, Path]] = []
    try:
        for output_path in (CSV_OUTPUT, TXT_OUTPUT):
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="" if output_path == CSV_OUTPUT else None,
                dir=output_path.parent,
                prefix=f".{output_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_paths.append((temporary_path, output_path))
                if output_path == CSV_OUTPUT:
                    writer = csv.writer(temporary_file)
                    writer.writerow([
                        "isbn13",
                        "prezzo_listino",
                        "score",
                        "titolo",
                        "editore",
                        "url",
                        "pagine",
                    ])
                    for book in ranked_books:
                        writer.writerow([
                            book.isbn13,
                            book.list_price,
                            book.score,
                            book.title,
                            book.publisher,
                            book.source_url,
                            book.page_count,
                        ])
                else:
                    for book in ranked_books:
                        title = " ".join(str(book.title or "").replace("|", "/").split())
                        line = f"{book.isbn13} | {title}\n" if title else f"{book.isbn13}\n"
                        temporary_file.write(line)

        for temporary_path, output_path in temporary_paths:
            os.replace(temporary_path, output_path)
    finally:
        for temporary_path, _ in temporary_paths:
            if temporary_path.exists():
                temporary_path.unlink()

    register_codes(
        ((book.isbn13, book.title) for book in ranked_books),
        market="books",
        source="harvest:catalogs",
    )

    if announce:
        print(
            f"\n[v] Esportati {len(ranked_books)} ISBN univoci "
            f"in {CSV_OUTPUT} e {TXT_OUTPUT}"
        )


# ------------------------------------------------------------
# MAIN
# ------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=(
            "Estrae ISBN dai cataloghi configurati, riprendendo dal checkpoint "
            "e saltando quelli già esportati."
        )
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="X",
        help=(
            "numero massimo di nuovi ISBN per esecuzione; senza opzione continua "
            "fino a Ctrl+C o alla fine dei cataloghi"
        ),
    )
    checkpoint_group = parser.add_mutually_exclusive_group()
    checkpoint_group.add_argument(
        "--resume",
        dest="resume",
        action="store_true",
        help="riprende dall'URL salvato nel checkpoint (comportamento predefinito)",
    )
    checkpoint_group.add_argument(
        "--restart",
        "--reset_pointer",
        "--reset-pointer",
        dest="resume",
        action="store_false",
        help="ignora il checkpoint e riparte dal primo URL selezionato, senza cancellare ISBN",
    )
    parser.set_defaults(resume=True)
    parser.add_argument(
        "--catalog",
        default="tutti",
        metavar="NOME_O_URL",
        help=(
            "catalogo iniziale: tutti (default), concorsi, universitaria, novita, "
            "openlibrary oppure un URL http/https. Da una categoria Simone continua "
            "con quelle successive; Open Library cerca manuali mirati."
        ),
    )
    parser.add_argument(
        "--list-catalogs",
        action="store_true",
        help="mostra i cataloghi Simone configurati e termina",
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit deve essere un intero positivo")

    if args.list_catalogs:
        print("Cataloghi configurati:")
        for name, url in zip(SIMONE_CATALOG_NAMES, SIMONE_CATALOGS):
            print(f"  {name}: {url}")
        print(
            f"  openlibrary: {len(OPENLIBRARY_SEARCHES)} ricerche bibliografiche "
            "mirate (ISBN, editore e numero di pagine)"
        )
        for name, query, language in OPENLIBRARY_SEARCHES:
            print(f"    {name} [{language}]: {query}")
        parser.exit()

    try:
        selected_catalogs = _catalogs_from(args.catalog)
    except ValueError as exc:
        parser.error(str(exc))

    if args.resume:
        print("[*] Ripresa dal checkpoint URL attiva; usa --restart per ignorarlo.")
    else:
        print("[*] Modalità ripartenza: il checkpoint URL verrà ignorato.")

    if args.limit is None:
        print("[*] Nessun limite: scansione completa dei cataloghi")
    else:
        print(f"[*] Obiettivo: {args.limit} ISBN")

    try:
        CATALOGS = selected_catalogs
        books = build_candidates(args.limit, resume=args.resume)
        export(books)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print("\nTop 20 per potenziale:")
    for b in books[:20]:
        price = f"{b.list_price:.2f} €" if b.list_price is not None else "listino n/d"
        pages = f" | {b.page_count} pagine" if b.page_count else ""
        print(
            f"{b.isbn13} | {price}{pages} | score {b.score} | {b.title[:60]}"
        )