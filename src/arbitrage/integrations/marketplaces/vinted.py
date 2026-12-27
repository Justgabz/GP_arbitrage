"""Fonte di annunci Vinted.

Il client HTTP predefinito usa ``curl_cffi`` con impersonificazione Chrome in modo
che fingerprint TLS, HTTP/2 e User-Agent siano coerenti. La fixture di replay viene
registrata al confine ``client.search(params)`` e la classe accetta comunque un
client iniettato per rendere la paginazione e il parsing testabili offline.
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any, Callable

from arbitrage.core.models import Listing

logger = logging.getLogger(__name__)

DEFAULT_DOMAIN = "https://www.vinted.it"
DEFAULT_MAX_PAGES = 10
DEFAULT_REQUEST_DELAY_SECONDS = 0.1


class _CurlVintedClient:
    """Client minimo per l'API di catalogo Vinted basato su ``curl_cffi``.

    La sessione viene aperta pigramente alla prima ``search`` per non effettuare
    richieste di rete durante la costruzione (utile per test offline e per non
    bloccare la creazione degli altri scraper).
    """

    def __init__(self, domain: str = DEFAULT_DOMAIN) -> None:
        try:
            from curl_cffi import requests as curl_requests
        except ImportError as exc:
            raise RuntimeError(
                "Dipendenza mancante: installa curl-cffi nell'ambiente del progetto."
            ) from exc

        self.domain = domain.rstrip("/")
        self.baseurl = self.domain
        self.api_base = self.domain.replace("://www.", "://api.", 1)
        self.session = curl_requests.Session(impersonate="chrome")
        self.anon_id: str | None = None
        self._session_ready = False

    def _refresh_session(self) -> None:
        # Non impostare User-Agent manualmente: deve combaciare con impersonate="chrome".
        response = self.session.get(
            f"{self.domain}/",
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "it-IT,it;q=0.9",
            },
            timeout=20,
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"Cannot fetch session from {self.domain}, because of "
                f"status code: {response.status_code} different from 200."
            )
        self.anon_id = response.headers.get("x-anon-id")
        self._session_ready = True

    def _api_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "it-IT,it;q=0.9",
            "Origin": self.domain,
            "Referer": f"{self.domain}/",
            "Locale": "it-IT",
            "Platform": "web",
            "X-Next-App": "marketplace-web",
        }
        cookie_hdr = "; ".join(
            f"{key}={value}" for key, value in self.session.cookies.items()
        )
        if cookie_hdr:
            headers["Cookie"] = cookie_hdr
        if self.anon_id:
            headers["X-Anon-Id"] = self.anon_id
        return headers

    def _get_items_page(self, params: dict[str, Any]) -> Any:
        return self.session.get(
            f"{self.api_base}/svc-catalogue/items",
            params=params,
            headers=self._api_headers(),
            timeout=20,
        )

    def search(self, params: dict[str, Any]) -> list[Any]:
        if not self._session_ready:
            self._refresh_session()

        response = self._get_items_page(params)
        if response.status_code in (401, 403):
            # Cookie di sessione scaduto o non più valido: una sola riapertura.
            self._refresh_session()
            response = self._get_items_page(params)

        if response.status_code != 200:
            raise RuntimeError(
                "Cannot perform API call to endpoint /svc-catalogue/items, "
                f"error code: {response.status_code}"
            )

        items: list[Any] = []
        for raw in response.json().get("items", []):
            price = raw.get("price")
            currency = raw.get("currency") or "EUR"
            if isinstance(price, dict):
                currency = price.get("currency_code") or currency
                price = price.get("amount")
            item_id = raw.get("id")
            items.append(
                SimpleNamespace(
                    id=item_id,
                    title=raw.get("title"),
                    price=price,
                    currency=currency,
                    url=raw.get("url") or (f"/items/{item_id}" if item_id else None),
                )
            )
        return items


class VintedBrowseScraper:
    marketplace_name = "Vinted"

    def __init__(
        self,
        domain: str = DEFAULT_DOMAIN,
        max_pages: int = DEFAULT_MAX_PAGES,
        request_delay: float = DEFAULT_REQUEST_DELAY_SECONDS,
        per_page: int | None = None,
        *,
        client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_pages < 1:
            raise ValueError("max_pages deve essere almeno 1")
        if request_delay < 0:
            raise ValueError("request_delay non può essere negativo")
        if per_page is not None and per_page < 1:
            raise ValueError("per_page deve essere almeno 1")

        self.domain = domain.rstrip("/")
        self.max_pages = max_pages
        self.request_delay = request_delay
        self.per_page = per_page
        self.client = client if client is not None else _CurlVintedClient(domain)
        self._sleep = sleep

    def search(
        self,
        query: str,
        max_price: Decimal | float | None = None,
        on_page: Callable[[int, int], None] | None = None,
    ) -> list[Listing]:
        """Cerca su tutte le pagine disponibili, senza duplicare gli annunci."""
        listings: list[Listing] = []
        seen_urls: set[str] = set()
        seen_pages: set[tuple[Any, ...]] = set()
        requested_page = False

        for page in range(1, self.max_pages + 1):
            if requested_page and self.request_delay:
                self._sleep(self.request_delay)
            requested_page = True

            try:
                params: dict[str, Any] = {"search_text": query, "page": page}
                if self.per_page is not None:
                    params["per_page"] = self.per_page
                items = self.client.search(params) or []
            except RuntimeError as exc:
                error_message = str(exc)
                if "error code: 400" in error_message or "HTTP 400" in error_message:
                    logger.debug(
                        "Limite pagine Vinted raggiunto per %s alla pagina %s",
                        query,
                        page,
                    )
                    break
                logger.warning(
                    "Errore durante l'estrazione da Vinted per %s (pagina %s): %s",
                    query,
                    page,
                    exc,
                )
                raise
            except Exception as exc:  # il client esterno può sollevare errori vari
                logger.warning(
                    "Errore durante l'estrazione da Vinted per %s (pagina %s): %s",
                    query,
                    page,
                    exc,
                )
                raise

            if on_page is not None:
                on_page(page, len(items))

            if not items:
                break

            fingerprint = tuple(self._item_identity(item) for item in items)
            if fingerprint in seen_pages:
                logger.debug(
                    "Pagina ripetuta per %s alla pagina %s; termino la paginazione",
                    query,
                    page,
                )
                break
            seen_pages.add(fingerprint)

            for item in items:
                listing = self._to_listing(item, query, max_price)
                if listing is None:
                    continue
                if listing.url in seen_urls:
                    continue
                seen_urls.add(listing.url)
                listings.append(listing)

        return listings

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        """Interfaccia uniforme usata dalla pipeline libri."""
        return self.search(identifier, max_price=None)

    @staticmethod
    def _item_identity(item: Any) -> Any:
        identifier = getattr(item, "id", None)
        if identifier is not None:
            return identifier
        url = getattr(item, "url", None)
        if url:
            return url
        return f"{getattr(item, 'title', None)}|{getattr(item, 'price', None)}"

    def _to_listing(
        self, item: Any, query: str, max_price: Decimal | float | None = None
    ) -> Listing | None:
        try:
            price = Decimal(str(item.price))
        except (InvalidOperation, TypeError):
            return None

        if max_price is not None and price > Decimal(str(max_price)):
            return None

        title = str(item.title or "").strip()
        if not title:
            return None

        raw_url = str(item.url) if item.url else ""
        if raw_url.startswith("/"):
            absolute_url = f"{self.domain}{raw_url}"
        elif not raw_url.startswith("http"):
            absolute_url = f"{self.domain}/{raw_url}"
        else:
            absolute_url = raw_url

        try:
            return Listing(
                title=title,
                url=absolute_url,
                price=price,
                currency=item.currency or "EUR",
                identifier=query,
                shipping_cost=None,
                marketplace=self.marketplace_name,
            )
        except ValueError as exc:
            logger.debug("Annuncio Vinted scartato per %s: %s", query, exc)
            return None
