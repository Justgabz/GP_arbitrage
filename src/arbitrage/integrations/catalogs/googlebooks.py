"""Client Google Books API per harvesting di ISBN reali per singola edizione.

A differenza di Open Library (che restituisce tutti gli ISBN delle edizioni di un
``work``, mescolando lingue e ristampe di 50 anni fa), ogni ``volume`` di Google
Books e' una singola edizione con i suoi ``industryIdentifiers`` ISBN_13/ISBN_10.
``langRestrict`` su Google e' solo un suggerimento: il client filtra anche
``volumeInfo.language`` lato codice.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

from curl_cffi import requests as cffi_requests

from arbitrage.core.identifiers import normalize_identifier

BASE_URL = "https://www.googleapis.com/books/v1/volumes"
MAX_PAGE_SIZE = 40  # limite API Google Books


@dataclass(frozen=True)
class BookSearchQuery:
    key: str
    query: str
    language: str = "it"
    min_pages: int = 120
    min_year: int | None = 2015


@dataclass(frozen=True)
class BookVolume:
    isbn13: str
    title: str
    authors: tuple[str, ...] = ()
    publisher: str = ""
    published_date: str = ""
    page_count: int | None = None
    language: str = ""
    source_url: str = ""
    list_price: Decimal | None = None


# Nicchie ad alta probabilita' di riacquisto Momox: testi universitari, medicina,
# professioni, codici/concorsi, ingegneria, informatica ed economia (italiane ed
# inglesi tecniche dove Momox compra stabilmente edizioni recenti).
DEFAULT_GOOGLEBOOKS_QUERIES: tuple[BookSearchQuery, ...] = (
    BookSearchQuery("medicina-interna-it", "medicina interna manuale", "it", 150, 2016),
    BookSearchQuery("anatomia-fisiologia-it", "anatomia fisiologia umana", "it", 150, 2016),
    BookSearchQuery("farmacologia-it", "farmacologia manuale", "it", 150, 2016),
    BookSearchQuery("chirurgia-it", "chirurgia manuale", "it", 150, 2016),
    BookSearchQuery("infermieristica-it", "infermieristica manuale", "it", 120, 2016),
    BookSearchQuery("odontoiatria-it", "odontoiatria manuale", "it", 120, 2015),
    BookSearchQuery("pediatria-ginecologia-it", "pediatria ginecologia ostetricia", "it", 120, 2016),
    BookSearchQuery("fisioterapia-riabilitazione-it", "fisioterapia riabilitazione", "it", 120, 2015),
    BookSearchQuery("codici-civile-penale-it", "codice civile commentario", "it", 300, 2021),
    BookSearchQuery("diritto-amministrazione-it", "diritto amministrativo manuale", "it", 200, 2020),
    BookSearchQuery("concorsi-pubblici-it", "concorsi pubblici manuale", "it", 200, 2022),
    BookSearchQuery("economia-aziendale-it", "economia aziendale manuale", "it", 180, 2018),
    BookSearchQuery("contabilita-finanziaria-it", "contabilità analisi bilancio", "it", 150, 2018),
    BookSearchQuery("ingegneria-meccanica-it", "ingegneria meccanica manuale", "it", 180, 2015),
    BookSearchQuery("ingegneria-elettronica-it", "elettronica circuiti manuale", "it", 180, 2015),
    BookSearchQuery("matematica-analisi-it", "analisi matematica esercizi", "it", 200, 2015),
    BookSearchQuery("fisica-universitaria-it", "fisica generale università", "it", 200, 2015),
    BookSearchQuery("statistica-econometria-it", "statistica econometria", "it", 180, 2015),
    BookSearchQuery("informatica-programmazione-it", "programmazione python java", "it", 180, 2019),
    BookSearchQuery("psicologia-manuale-it", "psicologia generale manuale", "it", 200, 2016),
    # Nicchie inglesi tecniche (Momox compra anche libri inglesi correnti)
    BookSearchQuery("en-medical-nursing", "medical surgical nursing textbook", "en", 250, 2018),
    BookSearchQuery("en-anatomy-physiology", "anatomy physiology textbook", "en", 250, 2018),
    BookSearchQuery("en-pharmacology", "pharmacology textbook", "en", 250, 2018),
    BookSearchQuery("en-computer-science", "computer science algorithms textbook", "en", 200, 2018),
    BookSearchQuery("en-electrical-engineering", "electrical engineering circuits", "en", 200, 2018),
    BookSearchQuery("en-mechanical-engineering", "mechanical engineering thermodynamics", "en", 200, 2018),
)


def _published_year(raw: object) -> int | None:
    text = str(raw or "")[:4]
    if len(text) == 4 and text.isdigit():
        return int(text)
    return None


def parse_volume(volume: dict[str, Any]) -> tuple[list[str], BookVolume | None]:
    """Estrae gli ISBN normalizzati di UNA singola edizione (non cross-edizione)."""
    info = volume.get("volumeInfo") if isinstance(volume, dict) else None
    if not isinstance(info, dict):
        return [], None

    identifiers = info.get("industryIdentifiers") or []
    raw_codes: list[str] = []
    for preferred in ("ISBN_13", "ISBN_10"):
        for entry in identifiers:
            if not isinstance(entry, dict):
                continue
            if entry.get("type") == preferred and entry.get("identifier"):
                raw_codes.append(str(entry["identifier"]))
    # Solo ISBN-13 (anche convertiti da ISBN-10 validi).
    codes: list[str] = []
    for raw in raw_codes:
        norm = normalize_identifier(raw)
        if norm and norm.startswith(("978", "979")) and norm not in codes:
            codes.append(norm)

    sale_info = volume.get("saleInfo") if isinstance(volume.get("saleInfo"), dict) else {}
    list_price: Decimal | None = None
    amount = (sale_info.get("listPrice") or {}).get("amount")
    if amount is not None:
        try:
            price = Decimal(str(amount)).quantize(Decimal("0.01"))
            if price > 0:
                list_price = price
        except Exception:
            list_price = None

    authors = tuple(str(a).strip() for a in (info.get("authors") or []) if str(a).strip())
    page_count = info.get("pageCount") if isinstance(info.get("pageCount"), int) else None
    parsed = BookVolume(
        isbn13=codes[0] if codes else "",
        title=" ".join(str(info.get("title") or "Senza titolo").split()),
        authors=authors,
        publisher=" ".join(str(info.get("publisher") or "").split()),
        published_date=str(info.get("publishedDate") or ""),
        page_count=page_count,
        language=str(info.get("language") or "").strip().casefold(),
        source_url=str(info.get("infoLink") or volume.get("selfLink") or ""),
        list_price=list_price,
    )
    return codes, parsed


class GoogleBooksClient:
    """Client leggero con rate-limit, retry su 429/5xx e paginazione startIndex."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        delay: float = 0.35,
        timeout: float = 20.0,
        retries: int = 3,
        session: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("GOOGLE_BOOKS_API_KEY")
        self.delay = max(0.0, delay)
        self.timeout = timeout
        self.retries = max(1, retries)
        self._session = session or cffi_requests.Session(impersonate="chrome")
        self._sleep = sleep
        self._last_request_ts: float | None = None

    def _throttle(self) -> None:
        if self._last_request_ts is not None and self.delay > 0:
            elapsed = time.monotonic() - self._last_request_ts
            remaining = self.delay - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_ts = time.monotonic()

    def search_page(
        self,
        query: str,
        *,
        language: str = "it",
        start_index: int = 0,
        max_results: int = MAX_PAGE_SIZE,
        order_by: str = "newest",
    ) -> list[dict[str, Any]]:
        size = max(1, min(int(max_results), MAX_PAGE_SIZE))
        params: dict[str, Any] = {
            "q": query,
            "country": "IT",
            "langRestrict": language,
            "startIndex": max(0, int(start_index)),
            "maxResults": size,
            "printType": "books",
            "orderBy": order_by,
        }
        if self.api_key:
            params["key"] = self.api_key

        last_error = "errore sconosciuto"
        for attempt in range(1, self.retries + 1):
            self._throttle()
            try:
                response = self._session.get(BASE_URL, params=params, timeout=self.timeout)
            except Exception as exc:
                last_error = str(exc)
                if attempt < self.retries:
                    self._sleep(min(20.0, 2.0**attempt))
                    continue
                return []

            if response.status_code == 400 and order_by == "newest":
                # Fallback conservativo se Google non accetta orderBy per la query.
                return self.search_page(
                    query,
                    language=language,
                    start_index=start_index,
                    max_results=max_results,
                    order_by="relevance",
                )
            if response.status_code in (429, 500, 502, 503, 504):
                last_error = f"HTTP {response.status_code}"
                if attempt < self.retries:
                    self._sleep(min(30.0, 2.0**attempt) + 0.5)
                    continue
                return []
            if response.status_code != 200:
                return []
            data = response.json()
            return list(data.get("items") or []) if isinstance(data, dict) else []
        return []

    def close(self) -> None:
        close = getattr(self._session, "close", None)
        if callable(close):
            close()
