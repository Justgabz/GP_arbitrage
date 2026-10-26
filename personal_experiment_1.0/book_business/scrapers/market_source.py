"""eBay Browse API listing source."""

from __future__ import annotations

import base64
import logging
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from curl_cffi.requests import RequestsError, Session

from book_business.isbn import find_isbn
from book_business.models import Listing
from book_business.scrapers.base import MarketplaceScraper

logger = logging.getLogger(__name__)


class EbayConfigurationError(RuntimeError):
    """Raised when eBay API credentials are missing."""


class EbayBrowseScraper(MarketplaceScraper):
    api_hosts = {
        "production": "https://api.ebay.com",
        "sandbox": "https://api.sandbox.ebay.com",
    }

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        marketplace_id: str = "EBAY_IT",
        environment: str | None = None,
        session: Session | None = None,
        delay_range: tuple[float, float] = (1.5, 3.5),
        sleep: Any = None,
        rng: Any = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> None:
        options: dict[str, Any] = {"session": session, "delay_range": delay_range}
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
                "EBAY_ENVIRONMENT must be either 'sandbox' or 'production'."
            ) from exc
        self.token_url = f"{api_host}/identity/v1/oauth2/token"
        self.search_url = f"{api_host}/buy/browse/v1/item_summary/search"
        self.item_url = f"{api_host}/buy/browse/v1/item"
        self._access_token: str | None = None
        self.progress_callback = progress_callback

    def _report_progress(self, message: str) -> None:
        if self.progress_callback is not None:
            self.progress_callback(message)

    def search(
        self,
        max_price: float | None,
        limit: int = 50,
        query: str = "libri",
        *,
        min_price: float = 0,
        category_ids: str | None = "171243",
        currency: str | None = "EUR",
        condition: str | None = "USED",
        buying_options: tuple[str, ...] = ("FIXED_PRICE",),
        sort: str | None = "bestMatch",
    ) -> list[Listing]:
        if not self.client_id or not self.client_secret:
            raise EbayConfigurationError("Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET to use eBay Browse API.")
        if not query.strip():
            raise ValueError("query must not be empty")
        if min_price < 0 or (max_price is not None and max_price < min_price):
            raise ValueError("prices must satisfy 0 <= min_price <= max_price when max_price is set")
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

        while len(listings) < target:
            page_number += 1
            self._report_progress(f"eBay: richiesta pagina {page_number} (offset {offset}).")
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
            self._report_progress(
                f"eBay: pagina {page_number} ricevuta, {len(item_summaries)} annunci da controllare."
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

                isbn = _extract_structural_isbn_summary(item)
                if not isbn and item_id_text:
                    self._report_progress(
                        f"eBay: controllo ISBN nei dettagli dell'annuncio {item_id_text}."
                    )
                    isbn = self._fetch_isbn_with_fallback(item_id_text, item)
                if not isbn:
                    continue

                shipping = _shipping_cost(item.get("shippingOptions", []))
                try:
                    listings.append(
                        Listing(
                            title=item["title"],
                            url=item["itemWebUrl"],
                            price=price,
                            currency=item.get("price", {}).get("currency", "EUR"),
                            isbn=isbn,
                            shipping_cost=shipping,
                            marketplace="eBay",
                        )
                    )
                except (KeyError, ValueError):
                    continue

            self._report_progress(
                f"eBay: trovati {len(listings)} annunci con ISBN verificabile su {target} richiesti."
            )
            if data.get("total") is not None:
                total = int(data["total"])
                if offset + len(item_summaries) >= total:
                    break
            elif len(item_summaries) < page_size:
                break
            offset += len(item_summaries)

        return listings[:target]

    def _fetch_isbn_with_fallback(self, item_id: str, summary_item: dict[str, Any]) -> str | None:
        """Search ISBNs in the item detail payload and then in all text extracted from the item."""
        detail: dict[str, Any] | None = None
        try:
            resp = self.request(
                "GET",
                f"{self.item_url}/{item_id}",
                headers={
                    "Authorization": f"Bearer {self._access_token}",
                    "X-EBAY-C-MARKETPLACE-ID": self.marketplace_id,
                },
            )
            resp.raise_for_status()
            if resp.status_code == 200:
                detail = resp.json()
                isbn = _extract_isbn_from_detail(detail)
                if isbn:
                    return isbn
        except (RequestsError, ValueError) as exc:
            logger.warning("Could not fetch eBay item details for %s: %s", item_id, exc)

        return _extract_isbn_from_text(summary_item, detail)

    def _get_access_token(self) -> str:
        if not self.client_id or not self.client_secret:
            raise EbayConfigurationError("Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET to use eBay Browse API.")
        credentials = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        response = self.request(
            "POST",
            self.token_url,
            data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"},
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        response.raise_for_status()
        return str(response.json()["access_token"])


def _extract_structural_isbn_summary(item: dict[str, Any]) -> str | None:
    """Search the summary payload for ISBN-like values and return the first valid one."""
    for value in _iter_string_values(item):
        if (isbn := _extract_isbn_from_text({"text": value}, None)) is not None:
            return isbn
    gtin = item.get("gtin") or item.get("upc") or item.get("isbn")
    if gtin:
        cleaned = _clean_isbn(gtin)
        if _is_valid_isbn_candidate(cleaned):
            return cleaned
    return None


def _extract_isbn_from_detail(detail: dict[str, Any] | None) -> str | None:
    if not isinstance(detail, dict):
        return None

    for key in ("isbn", "isbn13", "ean", "gtin", "upc", "barcode"):
        value = detail.get(key)
        if value is None:
            continue
        cleaned = _clean_isbn(str(value))
        if _is_valid_isbn_candidate(cleaned):
            return cleaned

    for aspect in detail.get("localizedAspects", []) or []:
        if not isinstance(aspect, dict):
            continue
        name = str(aspect.get("name", "")).strip().upper()
        if name in {"ISBN", "EAN", "UPC", "GTIN", "CODICE ISBN"}:
            cleaned = _clean_isbn(str(aspect.get("value", "")))
            if _is_valid_isbn_candidate(cleaned):
                return cleaned

    for key in ("title", "description", "shortDescription", "subtitle", "productDescription"):
        candidate = _extract_isbn_from_text({"text": detail.get(key)}, None)
        if candidate:
            return candidate

    return _extract_isbn_from_text(detail, None)


def _extract_isbn_from_text(item: dict[str, Any] | str, full_description: Any = None) -> str | None:
    """Join all text payloads on the item and try ISBN extraction anywhere inside them."""
    chunks: list[str] = []
    if isinstance(item, str):
        chunks.append(item)
    else:
        chunks.extend(_iter_string_values(item))
    if full_description:
        chunks.extend(_iter_string_values(full_description))
    text = " ".join(filter(None, chunks))
    if not text:
        return None
    return find_isbn(text)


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

def _clean_isbn(raw: str) -> str:
    return re.sub(r"[^0-9Xx]", "", str(raw).upper())


def _is_valid_isbn_candidate(val: str) -> bool:
    cleaned = _clean_isbn(val)
    if len(cleaned) not in (10, 13):
        return False
    if len(cleaned) == 10:
        return cleaned[:-1].isdigit() and cleaned[-1] in "0123456789Xx" and cleaned[:9].isdigit()
    return cleaned.isdigit()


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
