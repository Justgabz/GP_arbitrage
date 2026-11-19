"""Fonte di annunci Vinted.

La libreria esterna possiede la sessione HTTP, quindi la fixture di replay viene
registrata al confine ``client.search(params)``. La classe accetta un client
iniettato per rendere la paginazione e il parsing testabili offline.
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from vinted_scraper import VintedScraper as _VintedClient

from arbitrage.core.models import Listing

logger = logging.getLogger(__name__)

DEFAULT_DOMAIN = "https://www.vinted.it"
DEFAULT_MAX_PAGES = 10
DEFAULT_REQUEST_DELAY_SECONDS = 0.1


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
        self.client = client if client is not None else _VintedClient(domain)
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
                else:
                    logger.warning(
                        "Errore durante l'estrazione da Vinted per %s (pagina %s): %s",
                        query,
                        page,
                        exc,
                    )
                break
            except Exception as exc:  # il client esterno può sollevare errori vari
                logger.warning(
                    "Errore durante l'estrazione da Vinted per %s (pagina %s): %s",
                    query,
                    page,
                    exc,
                )
                break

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
