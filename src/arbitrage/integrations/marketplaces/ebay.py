"""Fonte di annunci eBay tramite Browse API.

Il client è deterministico se riceve una sessione di replay: la pipeline non
conosce curl_cffi e può essere testata senza rete.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import urllib.parse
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

    def _api_get_json(self, url: str, *, params: dict[str, Any]) -> dict[str, Any] | None:
        """GET autenticato con refresh token su 401 e retry/backoff su 429/5xx."""
        if not self.client_id or not self.client_secret:
            raise EbayConfigurationError(
                "Imposta EBAY_CLIENT_ID e EBAY_CLIENT_SECRET per usare eBay Browse API."
            )
        if self._access_token is None:
            self._access_token = self._get_access_token()

        retriable = {429, 500, 502, 503, 504}
        last_error = "errore sconosciuto"
        for attempt in range(1, 4):
            response = self.request(
                "GET",
                url,
                params=params,
                headers={
                    "Authorization": f"Bearer {self._access_token}",
                    "X-EBAY-C-MARKETPLACE-ID": self.marketplace_id,
                },
            )
            status = response.status_code
            if status == 401 and attempt == 1:
                self._access_token = self._get_access_token()
                continue
            if status == 404:
                return None
            if status in retriable:
                last_error = f"HTTP {status}"
                if attempt < 3:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        wait = float(retry_after) if retry_after else 0.0
                    except (TypeError, ValueError):
                        wait = 0.0
                    self._sleep(max(min(30.0, 2.0**attempt), min(30.0, wait)) + 0.2)
                    continue
            response.raise_for_status()
            return response.json()
        raise MarketplaceError(f"eBay API non disponibile dopo 3 tentativi ({last_error})")

    def search_raw_summaries(
        self,
        *,
        query: str | None = None,
        gtin: str | None = None,
        category_ids: str | None = None,
        limit: int = 50,
        offset: int = 0,
        min_price: float | None = None,
        max_price: float | None = None,
        sort: str | None = "newlyListed",
        condition: str | None = "USED",
        buying_options: tuple[str, ...] = ("FIXED_PRICE",),
    ) -> list[dict[str, Any]]:
        """Ritorna gli ``itemSummaries`` grezzi con filtri eBay validi.

        Corregge tre bug storici di ``search``: nessun ``sort=bestMatch`` invalido
        (bestMatch = ``sort=None``), ``priceCurrency`` solo insieme a un filtro
        ``price`` e condizioni valide (``USED``/``NEW``/``UNSPECIFIED`` oppure
        ``conditionIds`` se passata stringa numerica con pipe).
        Per ``gtin`` non viene inviato ``q`` (incompatibili in Browse API).
        """
        normalized_gtin = normalize_identifier(gtin) if gtin else None
        clean_query = (query or "").strip() or None
        if normalized_gtin:
            clean_query = None  # gtin e q non si combinano

        filters: list[str] = []
        if min_price is not None or max_price is not None:
            low = "0" if min_price is None else f"{min_price:g}"
            high = "" if max_price is None else f"{max_price:g}"
            filters.append(f"price:[{low}..{high}]")
            filters.append("priceCurrency:EUR")
        if buying_options:
            filters.append(f"buyingOptions:{{{'|'.join(buying_options)}}}")
        if condition:
            cond = condition.strip()
            if cond.upper() in {"USED", "NEW", "UNSPECIFIED"}:
                filters.append(f"conditions:{{{cond.upper()}}}")
            elif re.fullmatch(r"\d+(\|\d+)*", cond):
                filters.append(f"conditionIds:{{{cond}}}")

        valid_sort = {None, "price", "-price", "newlyListed", "endingSoonest"}
        use_sort = sort if sort in valid_sort else None
        params: dict[str, Any] = {
            "limit": max(1, min(int(limit), 200)),
            "offset": max(0, int(offset)),
            "fieldgroups": "EXTENDED",
        }
        if filters:
            params["filter"] = ",".join(filters)
        if clean_query:
            params["q"] = clean_query
        elif normalized_gtin:
            params["gtin"] = normalized_gtin
        if category_ids and not normalized_gtin:
            params["category_ids"] = category_ids
        elif category_ids and normalized_gtin:
            # Con gtin le categorie L1 sono vietate; il chiamante puo' comunque passare leaf.
            params["category_ids"] = category_ids
        if use_sort:
            params["sort"] = use_sort

        data = self._api_get_json(self.search_url, params=params)
        return list((data or {}).get("itemSummaries") or [])

    def search_by_gtin(
        self,
        identifier: str,
        limit: int = 50,
        *,
        min_price: float | None = None,
        condition: str | None = "USED",
    ) -> list[Listing]:
        """Cerca su eBay per GTIN esatto (matching server-side eBay sul prodotto)."""
        normalized = normalize_identifier(identifier)
        if normalized is None or limit <= 0:
            return []
        target = max(1, int(limit))
        listings: list[Listing] = []
        seen: set[str] = set()
        page_size = min(target, 100)
        offset = 0
        while len(listings) < target:
            batch = self.search_raw_summaries(
                gtin=normalized,
                limit=min(page_size, target - len(listings)) if offset == 0 else page_size,
                offset=offset,
                min_price=min_price,
                sort="price",
                condition=condition,
            )
            if not batch:
                break
            for item in batch:
                item_id = str(item.get("itemId") or "")
                if item_id and item_id in seen:
                    continue
                if item_id:
                    seen.add(item_id)
                price = _decimal_at((item.get("price") or {}).get("value"))
                if price is None or price <= 0:
                    continue
                try:
                    listings.append(
                        Listing(
                            title=str(item.get("title") or "Annuncio eBay"),
                            url=str(item.get("itemWebUrl") or ""),
                            price=price,
                            currency=str((item.get("price") or {}).get("currency") or "EUR"),
                            identifier=normalized,
                            shipping_cost=_shipping_cost(item.get("shippingOptions") or []),
                            marketplace=self.marketplace_name,
                        )
                    )
                except (KeyError, ValueError):
                    continue
            offset += len(batch)
            if len(batch) < page_size or len(listings) >= target:
                break
        return listings[:target]

    def get_item_gtins(self, item_id: str) -> list[str]:
        """Legge i GTIN reali di un annuncio con ``getItem`` (fieldgroups=PRODUCT)."""
        if not item_id:
            return []
        quoted = urllib.parse.quote(str(item_id), safe="")
        data = self._api_get_json(
            f"{self.item_url}/{quoted}", params={"fieldgroups": "PRODUCT"}
        )
        return extract_gtins_from_detail(data or {})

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


# ---------------------------------------------------------------------------
# Estrazione GTIN reali (EAN/UPC/ISBN) per harvesting e ricerca esatta per GTIN.
# Aggiunti senza modificare i metodi storici ``search`` e ``find``.
# ---------------------------------------------------------------------------

_GTIN_ASPECT_NAMES = frozenset(
    {
        "ean",
        "ean / upc",
        "ean/upc",
        "ean upc",
        "upc",
        "gtin",
        "isbn",
        "isbn-10",
        "isbn-13",
        "isbn 10",
        "isbn 13",
        "isbn10",
        "isbn13",
        "codice a barre",
        "codice ean",
        "barcode",
        "bar code",
    }
)
_KEYWORD_GTIN_RE = re.compile(
    r"(?:\b(?:ean|upc|gtin|isbn(?:[-\s]?(?:10|13))?|barcode)\b)\D{0,12}"
    r"(\d[\d\s-]{6,20}[\dXx])(?!\d)",
    re.IGNORECASE,
)
_BARE_DIGITS_RE = re.compile(r"(?<![\d\w])(?:\d[\s-]?){7,12}[\dXx]?(?![\d\w])")


def normalize_gtin_candidate(value: Any) -> str | None:
    """Normalizza un GTIN/EAN/UPC/ISBN scartando placeholder e zeri fittizi."""
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text or text in {"N/A", "NA", "NONE", "NULL", "-", "DOES NOT APPLY"}:
        return None
    normalized = normalize_identifier(text)
    if normalized is None:
        return None
    digits = re.sub(r"\D", "", normalized)
    if digits and set(digits) == {"0"}:
        return None
    return normalized


def _gtins_from_text(text: str) -> list[str]:
    found: list[str] = []
    for isbn in find_isbns(text):
        norm = normalize_gtin_candidate(isbn)
        if norm and norm not in found:
            found.append(norm)
    for match in _KEYWORD_GTIN_RE.finditer(text):
        norm = normalize_gtin_candidate(match.group(1))
        if norm and norm not in found:
            found.append(norm)
    for raw in _BARE_DIGITS_RE.findall(text):
        digits = re.sub(r"\D", "", raw)
        if len(digits) in (12, 13):
            norm = normalize_gtin_candidate(digits)
            if norm and norm not in found:
                found.append(norm)
    return found


def _aspect_pairs(raw: Any) -> list[tuple[str, list[str]]]:
    """Supporta sia ``name``/``value`` sia ``localizedName``/``localizedValues``."""
    pairs: list[tuple[str, list[str]]] = []
    if isinstance(raw, dict):
        name = raw.get("name") or raw.get("localizedName") or ""
        values = raw.get("value") if "value" in raw else raw.get("localizedValues")
        if isinstance(values, str):
            values = [values]
        elif not isinstance(values, list):
            values = []
        pairs.append((str(name).strip().casefold(), [str(v) for v in values if v is not None]))
    return pairs


def extract_gtins_from_summary(summary: dict[str, Any]) -> list[str]:
    """Livello 1 (nessuna chiamata extra): solo titolo, shortDescription e aspect."""
    if not isinstance(summary, dict):
        return []
    found: list[str] = []
    for gtin in summary.get("gtins") or []:
        norm = normalize_gtin_candidate(gtin)
        if norm and norm not in found:
            found.append(norm)
    chunks = [str(summary.get("title") or ""), str(summary.get("shortDescription") or "")]
    for pair in summary.get("itemSpecifics") or []:
        for name, values in _aspect_pairs(pair):
            if name in _GTIN_ASPECT_NAMES:
                chunks.extend(values)
    for text in chunks:
        for norm in _gtins_from_text(text):
            if norm not in found:
                found.append(norm)
    return found


def extract_gtins_from_detail(detail: dict[str, Any]) -> list[str]:
    """Livello 2: estrae i GTIN dal JSON ``getItem`` (campo gtin, product, aspect)."""
    if not isinstance(detail, dict):
        return []
    found: list[str] = []

    def _push(raw: Any) -> None:
        norm = normalize_gtin_candidate(raw)
        if norm and norm not in found:
            found.append(norm)

    _push(detail.get("gtin"))
    product = detail.get("product") if isinstance(detail.get("product"), dict) else {}
    for gtin in product.get("gtins") or []:
        _push(gtin)

    for container in product.get("additionalProductIdentities") or []:
        if not isinstance(container, dict):
            continue
        entries = container.get("productIdentity") or []
        if isinstance(entries, dict):
            entries = [entries]
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            id_type = str(entry.get("identifierType") or "").strip().upper()
            if id_type in {"GTIN", "EAN", "UPC", "ISBN"} or not id_type:
                _push(entry.get("identifierValue"))

    aspect_chunks: list[str] = []
    for raw in detail.get("localizedAspects") or []:
        for name, values in _aspect_pairs(raw):
            if name in _GTIN_ASPECT_NAMES:
                aspect_chunks.extend(values)
    aspect_groups = product.get("aspectGroups") or []
    for group in aspect_groups:
        if not isinstance(group, dict):
            continue
        for raw in group.get("aspect") or group.get("aspects") or []:
            for name, values in _aspect_pairs(raw):
                if name in _GTIN_ASPECT_NAMES:
                    aspect_chunks.extend(values)

    for value in aspect_chunks:
        for norm in _gtins_from_text(str(value)):
            if norm not in found:
                found.append(norm)
    # Se trovato nei campi strutturati non serve il testo libero.
    if found:
        return found

    text = " ".join(
        str(detail.get(k) or "") for k in ("title", "shortDescription")
    )
    for norm in _gtins_from_text(text):
        if norm not in found:
            found.append(norm)
    return found
