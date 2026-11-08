"""Momox buyback provider adapter.

Momox's offer endpoint is an undocumented internal API, not a supported public
developer API. Use it only when authorized, and stop if Momox denies access.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from curl_cffi.requests import RequestsError, Session

from book_business.buyback.base import BuybackProvider, ProviderConfigurationError
from book_business.identifiers import normalize_identifier
from book_business.models import BuybackResult
from book_business.rate_limit import AdaptiveDelay

logger = logging.getLogger(__name__)

# Stati con cui Momox dichiara che non c'è un'offerta di riacquisto. Non sono
# errori di rete e non vanno ritentati come tali.
NO_OFFER_STATUSES = {"rejected", "no_offer", "product_error", "not_found"}


class MomoxClient(BuybackProvider):
    provider_name = "Momox"
    endpoint = "https://www.momox.it/api/v4/media/offer/"

    def __init__(
        self,
        *,
        api_token: str | None = None,
        client_version: str | None = None,
        session: Any | None = None,
        min_delay: float = 0.2,
        max_delay: float = 10.0,
        retries: int = 3,
        sleep: Any | None = None,
    ) -> None:
        if retries < 0:
            raise ValueError("retries non può essere negativo")
        # Use a persistent session for normal cookies, without impersonation or
        # challenge-page/bootstrap workarounds.
        super().__init__(
            None,
            session=session or Session(impersonate="chrome"),
            attempts=retries + 1,
            delay_range=(min_delay, max_delay),
            **({"sleep": sleep} if sleep is not None else {}),
        )
        token = os.getenv("MOMOX_API_TOKEN", "") if api_token is None else api_token
        self.api_token = token.strip()
        self.client_version = (client_version or os.getenv("MOMOX_CLIENT_VERSION", "")).strip()
        self.retries = retries
        self.throttle = AdaptiveDelay(
            min_delay=min_delay,
            max_delay=max_delay,
            sleep=self._sleep,
            rng=self._rng,
        )

    def lookup(self, identifier: str) -> BuybackResult:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            raise ValueError(f"Invalid ISBN/EAN: {identifier!r}")
        if not self.api_token:
            raise ProviderConfigurationError(
                "Momox API token is not configured. Set MOMOX_API_TOKEN in the project .env file."
            )

        ean = _to_ean13(normalized)
        headers = {
            "Accept": "application/json",
            "X-MARKETPLACE-ID": "momox_it",
            "X-API-TOKEN": self.api_token,
        }
        if self.client_version:
            headers["X-CLIENT-VERSION"] = self.client_version

        response = None
        for attempt in range(self.retries + 1):
            self.throttle.wait()
            try:
                response = self.session.get(
                    self.endpoint,
                    params={"ean": ean},
                    headers=headers,
                    timeout=10,
                )
            except RequestsError as exc:
                if attempt < self.retries:
                    self.throttle.slow_down()
                    logger.warning(
                        "Momox: errore di rete per %s, riprovo tra poco: %s",
                        normalized,
                        exc,
                    )
                    continue
                return self._failure(normalized, f"network error: {exc}")

            if response.status_code in (403, 429) or response.status_code >= 500:
                if attempt < self.retries:
                    self.throttle.slow_down()
                    logger.warning(
                        "Momox: HTTP %s per %s, rallento e riprovo.",
                        response.status_code,
                        normalized,
                    )
                    continue
                return self._failure(
                    normalized,
                    f"HTTP {response.status_code} (access denied or rate limited); request stopped",
                )
            break

        self.throttle.speed_up()
        try:
            response.raise_for_status()
            data = response.json()
        except (RequestsError, ValueError, json.JSONDecodeError) as exc:
            return self._failure(normalized, f"Momox response error: {exc}")

        if not isinstance(data, dict):
            return self._failure(normalized, "Momox returned an unexpected response format")

        product_info = data.get("product")
        product = product_info if isinstance(product_info, dict) else {}
        raw_title = product.get("title")
        title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else None
        item_type = _optional_str(product.get("type"))
        description = _optional_str(product.get("description"))
        demand_rating = _optional_int(data.get("demand_rating"))
        warehouse_status = _optional_int(data.get("warehouse_status"))

        status = str(data.get("status", "")).lower()
        common = {
            "provider": self.provider_name,
            "isbn": normalized,
            "title": title,
            "item_type": item_type,
            "demand_rating": demand_rating,
            "warehouse_status": warehouse_status,
            "description": description,
        }
        if status in NO_OFFER_STATUSES:
            return BuybackResult(**common, price=None)

        raw_price = data.get("price")
        if raw_price is None:
            return self._failure(normalized, "Momox response contains no price")
        try:
            price = Decimal(str(raw_price)).quantize(Decimal("0.01"))
            if not price.is_finite() or price < 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            return self._failure(normalized, "Momox returned an invalid price")

        return BuybackResult(
            **common,
            price=price,
            checked_at=datetime.now(timezone.utc),
        )


def _optional_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _to_ean13(isbn: str) -> str:
    if len(isbn) == 13:
        return isbn
    if len(isbn) == 8:
        # EAN-8: non va convertito in ISBN-13.
        return isbn
    stem = f"978{isbn[:9]}"
    weighted_sum = sum(
        int(digit) * (1 if index % 2 == 0 else 3)
        for index, digit in enumerate(stem)
    )
    checksum = (10 - weighted_sum % 10) % 10
    return f"{stem}{checksum}"
