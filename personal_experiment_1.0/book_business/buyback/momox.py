"""Momox buyback provider adapter.

Momox's offer endpoint is an undocumented internal API, not a supported public
developer API. Use it only when authorized, and stop if Momox denies access.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from curl_cffi.requests import RequestsError, Session

from book_business.buyback.base import BuybackProvider, ProviderConfigurationError
from book_business.isbn import normalize_isbn
from book_business.models import BuybackResult


class MomoxClient(BuybackProvider):
    provider_name = "Momox"
    endpoint = "https://www.momox.it/api/v4/media/offer/"

    def __init__(
        self,
        *,
        api_token: str | None = None,
        client_version: str | None = None,
        session: Any | None = None,
        delay_range: tuple[float, float] = (0.5, 1.0),
        sleep: Any | None = None,
    ) -> None:
        # Use a persistent session for normal cookies, without impersonation or
        # challenge-page/bootstrap workarounds.
        super().__init__(
            None,
            session=session or Session(impersonate="chrome"),
            attempts=1,
            delay_range=delay_range,
            **({"sleep": sleep} if sleep is not None else {}),
        )
        token = os.getenv("MOMOX_API_TOKEN", "") if api_token is None else api_token
        self.api_token = token.strip()
        self.client_version = (client_version or os.getenv("MOMOX_CLIENT_VERSION", "")).strip()

    def lookup(self, isbn: str ) -> BuybackResult:
        normalized = normalize_isbn(isbn)
        if normalized is None:
            raise ValueError(f"Invalid ISBN: {isbn!r}")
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

        if self._has_requested:
            self._sleep(self._rng.uniform(*self.delay_range))
        self._has_requested = True
        try:
            response = self.session.get(
                self.endpoint,
                params={"ean": ean},
                headers=headers,
                timeout=10,
            )
        except RequestsError as exc:
            return self._failure(normalized, f"network error: {exc}")

        if response.status_code in (403, 429):
            return self._failure(
                normalized,
                f"HTTP {response.status_code} (access denied or rate limited); request stopped",
            )
        try:
            response.raise_for_status()
            data = response.json()
        except (RequestsError, ValueError, json.JSONDecodeError) as exc:
            return self._failure(normalized, f"Momox response error: {exc}")

        if not isinstance(data, dict):
            return self._failure(normalized, "Momox returned an unexpected response format")
        if str(data.get("status", "")).lower() == "rejected":
            return BuybackResult(provider=self.provider_name, isbn=normalized, price=None)

        raw_price = data.get("price")
        if raw_price is None:
            return self._failure(normalized, "Momox response contains no price")
        try:
            price = Decimal(str(raw_price)).quantize(Decimal("0.01"))
            if not price.is_finite() or price < 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            return self._failure(normalized, "Momox returned an invalid price")

        product_info = data.get("product")
        raw_title = product_info.get("title") if isinstance(product_info, dict) else None
        title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else None

        return BuybackResult(
            provider=self.provider_name,
            isbn=normalized,
            price=price,
            title=title,
            checked_at=datetime.now(timezone.utc),
        )


def _to_ean13(isbn: str) -> str:
    if len(isbn) == 13:
        return isbn
    stem = f"978{isbn[:9]}"
    weighted_sum = sum(
        int(digit) * (1 if index % 2 == 0 else 3)
        for index, digit in enumerate(stem)
    )
    checksum = (10 - weighted_sum % 10) % 10
    return f"{stem}{checksum}"
