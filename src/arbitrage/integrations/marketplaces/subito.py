"""Fonte di annunci Subito.it.

Il client usa l'API interna Hades tramite ``curl_cffi`` e ricerche testuali.
L'adapter :class:`SubitoBrowseScraper` espone il contratto delle pipeline:
``find(identifier, limit)`` risolve il codice in titolo e converte gli annunci
in :class:`arbitrage.core.models.Listing`.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Optional

from curl_cffi import requests as cffi_requests

from arbitrage.core.identifiers import normalize_identifier
from arbitrage.core.models import Listing
from arbitrage.integrations.enrichment.product_lookup import resolve_title

logger = logging.getLogger(__name__)

TitleResolver = Callable[[str], Optional[str]]

# ID categoria Subito verificato via API Hades: Libri e Riviste = "38".
# (Attenzione: "37" NON e' Libri, restituisce ad es. Elettrodomestici.)
BOOKS_CATEGORY_ID = "38"

# Hades restituisce al massimo 100 annunci per pagina anche se si passa lim=200.
MAX_PAGE_SIZE = 100

# Parole vuote che non devono mai chiudere (o costituire) una query di ricerca:
# query come "Fondamenti di" producono su Hades quasi il 100% di risultati casuali.
STOPWORDS_QUERY = frozenset(
    {
        "di", "del", "dello", "della", "dei", "degli", "delle", "da", "dal", "dalla",
        "in", "nel", "nella", "per", "col", "con", "su", "sul", "a", "al", "alla",
        "e", "ed", "il", "lo", "la", "i", "gli", "le", "un", "uno", "una",
    }
)


@dataclass(frozen=True)
class SubitoListing:
    """Rappresentazione normalizzata di un annuncio Subito."""

    id: str
    title: str
    price: Optional[float]
    shippable: bool
    city: str
    date_display: str
    url: str
    matched_query: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SubitoScraperConfig:
    """Configurazione per rate-limiting, retry e pulizia query."""

    impersonate: str = "chrome"
    timeout: float = 15.0
    max_retries: int = 3
    retry_backoff: float = 2.0
    min_delay: float = 0.6
    max_delay: float = 1.4
    max_query_words: int = 5
    min_query_words: int = 3
    default_sort: str = "priceasc"
    proxy: Optional[str] = None


class SubitoScraper:
    """Scraper per Subito.it basato sull'API interna Hades.

    Usare come context manager per riutilizzare la sessione TLS tra più ricerche.
    """

    BASE_URL = "https://hades.subito.it/v1/search/items"
    DEFAULT_HEADERS = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
        "Origin": "https://www.subito.it",
        "Referer": "https://www.subito.it/",
        "X-Subito-Channel": "web",
    }
    BLACKLIST_RE = re.compile(
        r"\b(cerco|scambio|pdf|ebook|e-book|riassunto|custodia\s+vuota|"
        r"solo\s+box|solo\s+custodia|senza\s+disco)\b",
        re.IGNORECASE,
    )

    def __init__(
        self,
        config: Optional[SubitoScraperConfig] = None,
        title_resolver: Optional[TitleResolver] = None,
    ) -> None:
        self.config = config or SubitoScraperConfig()
        self.title_resolver = title_resolver
        self._session: Optional[cffi_requests.Session] = None
        self._last_request_ts: float = 0.0

    def __enter__(self) -> "SubitoScraper":
        self._ensure_session()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _ensure_session(self) -> cffi_requests.Session:
        if self._session is None:
            proxies = (
                {"http": self.config.proxy, "https": self.config.proxy}
                if self.config.proxy
                else None
            )
            self._session = cffi_requests.Session(
                impersonate=self.config.impersonate,
                proxies=proxies,
            )
        return self._session

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None

    def build_candidate_queries(self, title: str) -> list[str]:
        """Genera query dalla più specifica alla più corta."""
        cleaned = re.sub(r"\(.*?\)|\[.*?\]", " ", title)
        main_part = re.split(r"\s*[:|]\s*|\s+[-–—/]\s+|\.", cleaned, maxsplit=1)[0]

        def _tokenize(text: str) -> list[str]:
            no_punct = re.sub(r"[^\w\sàèéìòùÀÈÉÌÒÙ]", " ", text)
            return [word for word in no_punct.split() if len(word) > 1]

        words = _tokenize(main_part) or _tokenize(cleaned)
        if not words:
            return []

        upper = min(len(words), self.config.max_query_words)
        lower = min(self.config.min_query_words, len(words))

        candidates: list[str] = []
        for count in range(upper, lower - 1, -1):
            subset = words[:count]
            # Mai query composte solo da connettivi o che terminano con un connettivo.
            if not subset or subset[-1].lower() in STOPWORDS_QUERY:
                continue
            if sum(1 for w in subset if w.lower() not in STOPWORDS_QUERY) < 2:
                continue
            query = " ".join(subset)
            if query and query not in candidates:
                candidates.append(query)
        return candidates

    def _is_valid_listing(self, title: str) -> bool:
        return not bool(self.BLACKLIST_RE.search(title))

    def _throttle(self) -> None:
        """Applica jitter tra richieste consecutive per evitare rate-limit."""
        elapsed = time.monotonic() - self._last_request_ts
        target_delay = random.uniform(self.config.min_delay, self.config.max_delay)
        if elapsed < target_delay:
            time.sleep(target_delay - elapsed)
        self._last_request_ts = time.monotonic()

    def _fetch_page(
        self,
        query: str,
        limit: int = 30,
        start: int = 0,
        category: Optional[str] = None,
        sort: Optional[str] = None,
    ) -> dict:
        session = self._ensure_session()
        params = {
            "q": query,
            "t": "s",
            # Hades tronca comunque a 100: rendiamolo esplicito.
            "lim": max(1, min(int(limit), MAX_PAGE_SIZE)),
            "start": max(0, int(start)),
            "sort": sort or self.config.default_sort,
        }
        if category:
            params["c"] = category

        for attempt in range(1, self.config.max_retries + 1):
            self._throttle()
            try:
                response = session.get(
                    self.BASE_URL,
                    params=params,
                    headers=self.DEFAULT_HEADERS,
                    timeout=self.config.timeout,
                )
                if response.status_code in (429, 500, 502, 503, 504):
                    wait = self.config.retry_backoff**attempt + random.uniform(0.2, 0.8)
                    logger.warning(
                        "Subito HTTP %s su query %r (tentativo %d/%d). Attesa %.1fs.",
                        response.status_code,
                        query,
                        attempt,
                        self.config.max_retries,
                        wait,
                    )
                    time.sleep(wait)
                    continue

                response.raise_for_status()
                return response.json()
            except cffi_requests.RequestsError as exc:
                if attempt == self.config.max_retries:
                    raise
                wait = self.config.retry_backoff**attempt
                logger.warning(
                    "Errore rete Subito (%s), retry %d/%d tra %.1fs.",
                    exc,
                    attempt,
                    self.config.max_retries,
                    wait,
                )
                time.sleep(wait)

        raise RuntimeError(
            f"Falliti tutti i {self.config.max_retries} tentativi su Subito per query {query!r}."
        )

    def _parse_ads(
        self,
        payload: dict,
        matched_query: str,
        shippable_only: bool = False,
        category: Optional[str] = None,
    ) -> list[SubitoListing]:
        listings: list[SubitoListing] = []

        for ad in payload.get("ads", []):
            if not isinstance(ad, dict):
                continue
            title = ad.get("subject", "").strip()
            if not title or not self._is_valid_listing(title):
                continue

            # Solo annunci in vendita ("s"): difesa se Hades inserisce suggerimenti.
            ad_type = ad.get("type")
            if isinstance(ad_type, dict):
                type_key = str(ad_type.get("key") or "").strip().lower()
                if type_key and type_key != "s":
                    continue

            # Difesa sul filtro categoria: se Hades restituisce suggerimenti fuori
            # categoria (capita quando i risultati filtrati sono pochi), li scartiamo.
            ad_category = ad.get("category")
            if category is not None and isinstance(ad_category, dict):
                cat_key = str(ad_category.get("key") or "").strip()
                if cat_key and cat_key != str(category):
                    continue

            price: Optional[float] = None
            shippable = False

            for feature in ad.get("features", []):
                uri = feature.get("uri")
                values = feature.get("values", [])
                if not values:
                    continue

                if uri == "/price":
                    try:
                        raw_price = values[0].get("key")
                        price = float(str(raw_price).replace(",", "."))
                    except (TypeError, ValueError, IndexError):
                        price = None
                elif uri == "/item_shippable":
                    shippable = values[0].get("key") == "1"

            # Prezzi None (tipico dei Servizi/lezioni) e prezzi 0 (prezzo trattabile /
            # placeholder) non sono libri acquistabili: non devono nemmeno far
            # risultare "non vuota" una ricerca che altrimenti andrebbe in fallback.
            if price is None or price <= 0:
                continue
            if shippable_only and not shippable:
                continue

            listings.append(
                SubitoListing(
                    id=ad.get("urn", ""),
                    title=title,
                    price=price,
                    shippable=shippable,
                    city=ad.get("geo", {}).get("town", {}).get("value", "N/D"),
                    date_display=ad.get("dates", {}).get("display", ""),
                    url=ad.get("urls", {}).get("default", ""),
                    matched_query=matched_query,
                )
            )

        return listings

    def search_by_query(
        self,
        title_or_query: str,
        *,
        limit: int = 30,
        start: int = 0,
        category: Optional[str] = None,
        shippable_only: bool = False,
        use_fallback: bool = True,
    ) -> list[SubitoListing]:
        """Cerca annunci; con fallback accorcia la query finché trova risultati."""
        queries = (
            self.build_candidate_queries(title_or_query)
            if use_fallback
            else [title_or_query.strip()]
        )

        for index, query in enumerate(queries, start=1):
            logger.debug("Subito tentativo %d/%d -> %r", index, len(queries), query)
            payload = self._fetch_page(
                query=query,
                limit=min(max(int(limit), 1), MAX_PAGE_SIZE),
                start=start,
                category=category,
            )
            listings = self._parse_ads(
                payload,
                matched_query=query,
                shippable_only=shippable_only,
                category=category,
            )
            if listings:
                return listings

        return []

    def search_by_code(
        self,
        code: str,
        *,
        limit: int = 30,
        category: Optional[str] = None,
        shippable_only: bool = False,
    ) -> list[SubitoListing]:
        """Risolve EAN/ISBN tramite il title_resolver iniettato e cerca su Subito."""
        if self.title_resolver is None:
            raise RuntimeError("Nessun title_resolver configurato su SubitoScraper.")

        resolved_title = self.title_resolver(code)
        if not resolved_title:
            logger.info("Nessun titolo risolto per il codice %r.", code)
            return []

        logger.info("Codice %r risolto in %r", code, resolved_title)
        return self.search_by_query(
            resolved_title,
            limit=limit,
            category=category,
            shippable_only=shippable_only,
            use_fallback=True,
        )


class SubitoBrowseScraper:
    """Adapter Subito per le pipeline: risolve il titolo e produce ``Listing``."""

    marketplace_name = "Subito"

    def __init__(
        self,
        config: Optional[SubitoScraperConfig] = None,
        *,
        category: Optional[str] = None,
        shippable_only: bool = False,
        title_resolver: Optional[TitleResolver] = None,
        scraper: Optional[SubitoScraper] = None,
        isbn_only: bool = False,
    ) -> None:
        self.config = config or SubitoScraperConfig()
        self.category = category
        self.shippable_only = shippable_only
        self.title_resolver = title_resolver or resolve_title
        self._scraper = scraper
        # Modalita' rigorosa (mercato libri): cerca SOLO il codice, mai il titolo.
        # Hades indicizza anche il corpo annuncio, quindi trova l'ISBN anche quando
        # il venditore non lo mette nel titolo. Default False per non alterare
        # i mercati media/giochi/discovery che usano codici EAN non libri.
        self.isbn_only = isbn_only

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        isbn_only: bool = False,
        default_category: Optional[str] = None,
    ) -> "SubitoBrowseScraper":
        """Costruisce l'adapter da ``integrations.subito`` senza import circolari."""
        return cls(
            config=SubitoScraperConfig(
                impersonate=settings.impersonate,
                timeout=settings.timeout,
                max_retries=settings.max_retries,
                retry_backoff=settings.retry_backoff,
                min_delay=settings.min_delay,
                max_delay=settings.max_delay,
            ),
            category=settings.category or (default_category if isbn_only else None),
            shippable_only=settings.shippable_only,
            isbn_only=isbn_only,
        )

    @property
    def scraper(self) -> SubitoScraper:
        if self._scraper is None:
            self._scraper = SubitoScraper(config=self.config)
        return self._scraper

    def close(self) -> None:
        if self._scraper is not None:
            self._scraper.close()

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        """Interfaccia uniforme usata dalle pipeline books/media/discovery."""
        normalized = normalize_identifier(identifier)
        if normalized is None or limit <= 0:
            return []

        if self.isbn_only:
            # Solo ricerca per ISBN, senza fallback testuale e senza risolvere il titolo.
            # Per gli ISBN l'effettiva query e' proprio l'ISBN (matched_query == identifier).
            results = self.scraper.search_by_query(
                normalized,
                limit=min(limit, MAX_PAGE_SIZE),
                category=self.category,
                shippable_only=self.shippable_only,
                use_fallback=False,
            )
            return self._to_listings(results, normalized, limit)

        title = self.title_resolver(normalized)
        if not title or not title.strip():
            logger.info("Subito: nessun titolo risolto per %s", normalized)
            return []

        results = self.scraper.search_by_query(
            title,
            limit=min(limit, MAX_PAGE_SIZE),
            category=self.category,
            shippable_only=self.shippable_only,
        )
        return self._to_listings(results, normalized, limit)

    def _to_listings(
        self, results: list[SubitoListing], identifier: str, limit: int
    ) -> list[Listing]:
        listings: list[Listing] = []
        for item in results:
            listing = self._to_listing(item, identifier)
            if listing is not None:
                listings.append(listing)
        listings.sort(key=lambda listing: listing.price)
        return listings[:limit]

    def _to_listing(self, item: SubitoListing, identifier: str) -> Listing | None:
        if item.price is None:
            return None
        try:
            price = Decimal(str(item.price))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if price <= 0:
            return None

        try:
            return Listing(
                title=item.title,
                url=item.url,
                price=price,
                currency="EUR",
                identifier=identifier,
                shipping_cost=None,
                marketplace=self.marketplace_name,
            )
        except ValueError as exc:
            logger.debug("Annuncio Subito scartato per %s: %s", identifier, exc)
            return None


__all__ = [
    "BOOKS_CATEGORY_ID",
    "SubitoBrowseScraper",
    "SubitoListing",
    "SubitoScraper",
    "SubitoScraperConfig",
]
