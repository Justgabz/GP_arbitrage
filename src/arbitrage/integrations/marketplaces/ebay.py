"""Fonte di annunci eBay tramite Browse API.

Il client è deterministico se riceve una sessione di replay: la pipeline non
conosce curl_cffi e può essere testata senza rete.
"""

from __future__ import annotations

import base64
import logging
import os
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from curl_cffi.requests import RequestsError, Session

from arbitrage.core.identifiers import (
    find_isbns,
    isbn13_for_comparison,
    normalize_identifier,
)
from arbitrage.core.models import Listing
from arbitrage.integrations.net.http import MarketplaceError, MarketplaceScraper

logger = logging.getLogger(__name__)


class EbayConfigurationError(MarketplaceError):
    """Credenziali o ambiente eBay non configurati."""


class EbayBrowseScraper(MarketplaceScraper):
    api_hosts = {
        "production": "https://api.ebay.com",
        "sandbox": "https://api.sandbox.ebay.com",
    }
    marketplace_name = "eBay"

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        marketplace_id: str = "EBAY_IT",
        environment: str | None = None,
        session: Session | None = None,
        delay_range: tuple[float, float] = (0.1, 0.1),
        sleep: Any = None,
        rng: Any = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> None:
        options: dict[str, Any] = {
            "session": session,
            "delay_range": delay_range,
            "progress_callback": progress_callback,
        }
        if sleep is not None:
            options["sleep"] = sleep
        if rng is not None:
            options["rng"] = rng
        super().__init__(**options)
        self.client_id = client_id or os.getenv("EBAY_CLIENT_ID")
        self.client_secret = client_secret or os.getenv("EBAY_CLIENT_SECRET")
        self.marketplace_id = marketplace_id
        self.environment = (environment or os.getenv("EBAY_ENVIRONMENT", "production")).lower()
        try:
            api_host = self.api_hosts[self.environment]
        except KeyError as exc:
            raise EbayConfigurationError(
                "EBAY_ENVIRONMENT deve essere 'sandbox' oppure 'production'."
            ) from exc
        self.token_url = f"{api_host}/identity/v1/oauth2/token"
        self.search_url = f"{api_host}/buy/browse/v1/item_summary/search"
        self.item_url = f"{api_host}/buy/browse/v1/item"
        self._access_token: str | None = None

    def search(
        self,
        max_price: float | None,
        limit: int = 50,
        query: str = "libri",
        *,
        min_price: float = 0,
        category_ids: str | None = "171243",
        currency: str | None = "EUR",
        condition: str | None = (
            "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE"
        ),
        buying_options: tuple[str, ...] = ("FIXED_PRICE",),
        sort: str | None = "bestMatch",
        require_isbn: bool = True,
    ) -> list[Listing]:
        if not self.client_id or not self.client_secret:
            raise EbayConfigurationError(
                "Imposta EBAY_CLIENT_ID e EBAY_CLIENT_SECRET per usare eBay Browse API."
            )
        if not query.strip():
            raise ValueError("query non può essere vuota")
        if min_price < 0 or (max_price is not None and max_price < min_price):
            raise ValueError("I prezzi devono rispettare 0 <= min_price <= max_price")
        if self._access_token is None:
            self._access_token = self._get_access_token()

        filters = []
        if max_price is not None or min_price > 0:
            filters.append(f"price:[{min_price}..{max_price if max_price is not None else ''}]")
        if buying_options:
            filters.append(f"buyingOptions:{{{'|'.join(buying_options)}}}")
        if currency:
            filters.append(f"priceCurrency:{currency}")
        if condition:
            filters.append(f"conditions:{{{condition}}}")

        target = max(limit, 1)
        page_size = min(target, 200)
        offset = 0
        page_number = 0
        seen_item_ids: set[str] = set()
        listings: list[Listing] = []
        requested_identifier = normalize_identifier(query)

        while len(listings) < target:
            page_number += 1
            self.report(f"eBay: richiesta pagina {page_number} (offset {offset}).")
            response = self.request(
                "GET",
                self.search_url,
                params={
                    **({"category_ids": category_ids} if category_ids else {}),
                    "limit": page_size,
                    "offset": offset,
                    "fieldgroups": "EXTENDED",
                    "filter": ",".join(filters),
                    "q": query,
                    **({"sort": sort} if sort else {}),
                },
                headers={
                    "Authorization": f"Bearer {self._access_token}",
                    "X-EBAY-C-MARKETPLACE-ID": self.marketplace_id,
                },
            )
            response.raise_for_status()
            data = response.json()
            item_summaries = data.get("itemSummaries", [])
            self.report(
                f"eBay: pagina {page_number} ricevuta, "
                f"{len(item_summaries)} annunci da controllare."
            )
            if not item_summaries:
                break

            for item in item_summaries:
                if len(listings) >= target:
                    break

                item_id = item.get("itemId")
                item_id_text = str(item_id) if item_id is not None else None
                if item_id_text is not None and item_id_text in seen_item_ids:
                    continue
                if item_id_text is not None:
                    seen_item_ids.add(item_id_text)

                price = _decimal_at(item.get("price", {}).get("value"))
                if price is None:
                    continue

                identifier = _extract_isbn_from_text(item, requested_identifier)
                if require_isbn:
                    if not identifier and item_id_text:
                        self.report(
                            "eBay: controllo ISBN nei dettagli "
                            f"dell'annuncio {item_id_text}."
                        )
                        identifier = self._fetch_isbn_with_fallback(
                            item_id_text, item, requested_identifier
                        )
                    if not identifier:
                        continue
                elif not identifier:
                    identifier = requested_identifier
                    if not identifier:
                        continue
                if requested_identifier:
                    identifier = requested_identifier

                try:
                    listings.append(
                        Listing(
                            title=item["title"],
                            url=item["itemWebUrl"],
                            price=price,
                            currency=item.get("price", {}).get("currency", "EUR"),
                            identifier=identifier,
                            shipping_cost=_shipping_cost(item.get("shippingOptions", [])),
                            marketplace=self.marketplace_name,
                        )
                    )
                except (KeyError, ValueError):
                    continue

            self.report(
                f"eBay: trovati {len(listings)} annunci con ISBN corrispondente "
                f"su {target} richiesti."
            )
            if data.get("total") is not None:
                total = int(data["total"])
                if offset + len(item_summaries) >= total:
                    break
            elif len(item_summaries) < page_size:
                break
            offset += len(item_summaries)

        return listings[:target]

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        """Interfaccia uniforme usata dalla pipeline libri."""
        return self.search(
            None,
            limit,
            identifier,
            sort="price",
            require_isbn=False,
        )

    def _fetch_isbn_with_fallback(
        self,
        item_id: str,
        summary_item: dict[str, Any],
        requested_identifier: str | None = None,
    ) -> str | None:
        """Cerca l'ISBN richiesto nei dettagli o nel riepilogo dell'annuncio."""
        detail: dict[str, Any] | None = None
        try:
            response = self.request(
                "GET",
                f"{self.item_url}/{item_id}",
                headers={
                    "Authorization": f"Bearer {self._access_token}",
                    "X-EBAY-C-MARKETPLACE-ID": self.marketplace_id,
                },
            )
            response.raise_for_status()
            if response.status_code == 200:
                detail = response.json()
                identifier = _extract_isbn_from_detail(detail, requested_identifier)
                if identifier:
                    return identifier
        except (RequestsError, ValueError) as exc:
            logger.warning("Dettagli eBay non disponibili per %s: %s", item_id, exc)

        return _extract_isbn_from_text(summary_item, requested_identifier)

    def _get_access_token(self) -> str:
        if not self.client_id or not self.client_secret:
            raise EbayConfigurationError(
                "Imposta EBAY_CLIENT_ID e EBAY_CLIENT_SECRET per usare eBay Browse API."
            )
        credentials = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode()
        ).decode()
        response = self.request(
            "POST",
            self.token_url,
            data={
                "grant_type": "client_credentials",
                "scope": "https://api.ebay.com/oauth/api_scope",
            },
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        response.raise_for_status()
        return str(response.json()["access_token"])


def _extract_isbn_from_detail(
    detail: dict[str, Any] | None, requested_identifier: str | None = None
) -> str | None:
    if not isinstance(detail, dict):
        return None
    return _select_isbn(_extract_isbns_from_text(detail), requested_identifier)


def _extract_isbn_from_text(
    item: dict[str, Any] | str,
    requested_identifier: str | None = None,
    full_description: Any = None,
) -> str | None:
    return _select_isbn(
        _extract_isbns_from_text(item, full_description), requested_identifier
    )


def _extract_isbns_from_text(
    item: dict[str, Any] | str, full_description: Any = None
) -> list[str]:
    chunks: list[str] = []
    if isinstance(item, str):
        chunks.append(item)
    else:
        chunks.extend(_iter_string_values(item))
    if full_description:
        chunks.extend(_iter_string_values(full_description))
    return find_isbns(" ".join(filter(None, chunks)))


def _select_isbn(isbns: list[str], requested_identifier: str | None) -> str | None:
    if requested_identifier:
        return next(
            (isbn for isbn in isbns if _same_isbn(isbn, requested_identifier)),
            None,
        )
    return isbns[0] if isbns else None


def _same_isbn(first: str, second: str) -> bool:
    return isbn13_for_comparison(first) == isbn13_for_comparison(second)


def _iter_string_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        values: list[str] = []
        for child in value.values():
            values.extend(_iter_string_values(child))
        return values
    if isinstance(value, (list, tuple, set)):
        values = []
        for child in value:
            values.extend(_iter_string_values(child))
        return values
    return []


def _decimal_at(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _shipping_cost(options: list[dict[str, Any]]) -> Decimal | None:
    costs = [
        price
        for option in options
        if (price := _decimal_at(option.get("shippingCost", {}).get("value"))) is not None
    ]
    return min(costs) if costs else None
