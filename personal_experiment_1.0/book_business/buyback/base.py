"""Shared buyback-provider HTTP and response parsing."""

from __future__ import annotations

import json
import logging
import random
import re
import time
from abc import ABC
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

from curl_cffi.requests import RequestsError, Session

from book_business.identifiers import normalize_identifier
from book_business.models import BuybackResult

logger = logging.getLogger(__name__)


class ProviderConfigurationError(RuntimeError):
    """Raised when the provider endpoint is not configured."""


class BuybackProvider(ABC):
    provider_name = "unknown"

    def __init__(
        self,
        endpoint_template: str | None,
        *,
        session: Session | None = None,
        attempts: int = 3,
        backoff_base: float = 1.0,
        delay_range: tuple[float, float] = (1.5, 3.5),
        sleep: Any = time.sleep,
        rng: Any = random,
    ) -> None:
        self.endpoint_template = endpoint_template
        self.session = session or Session(impersonate="chrome")
        self.attempts = attempts
        self.backoff_base = backoff_base
        self.delay_range = delay_range
        self._sleep = sleep
        self._rng = rng
        self._has_requested = False

    def lookup(self, isbn: str) -> BuybackResult:
        normalized = normalize_identifier(isbn)
        if normalized is None:
            raise ValueError(f"Invalid ISBN/EAN: {isbn!r}")
        if not self.endpoint_template or "{isbn}" not in self.endpoint_template:
            raise ProviderConfigurationError(
                f"{self.provider_name} endpoint is not configured. Set its endpoint-template environment variable."
            )

        url = self.endpoint_template.format(isbn=quote(normalized))
        last_error = "request failed"
        for attempt in range(self.attempts):
            self._sleep(self._rng.uniform(*self.delay_range))
            self._has_requested = True
            try:
                response = self.session.get(
                    url,
                    headers={"User-Agent": self._rng.choice(_USER_AGENTS), "Accept": "application/json, text/html"},
                    timeout=20,
                )
            except RequestsError as exc:
                last_error = f"network error: {exc}"
                if attempt + 1 < self.attempts:
                    self._backoff(attempt)
                    continue
                logger.warning("%s lookup failed for ISBN %s: %s", self.provider_name, normalized, last_error)
                return self._failure(normalized, last_error)

            if response.status_code in (403, 429):
                last_error = f"HTTP {response.status_code} (access denied or rate limited)"
                logger.warning("%s returned %s for ISBN %s", self.provider_name, response.status_code, normalized)
                if attempt + 1 < self.attempts:
                    self._backoff(attempt)
                    continue
                return self._failure(normalized, last_error)

            if _is_challenge_page(response.text):
                last_error = "provider returned a CAPTCHA or access challenge"
                logger.warning("%s returned a challenge for ISBN %s", self.provider_name, normalized)
                return self._failure(normalized, last_error)
            try:
                response.raise_for_status()
            except RequestsError as exc:
                last_error = f"HTTP request failed: {exc}"
                logger.warning("%s lookup failed for ISBN %s: %s", self.provider_name, normalized, last_error)
                return self._failure(normalized, last_error)

            try:
                price = parse_buyback_price(response)
            except (ValueError, InvalidOperation, json.JSONDecodeError) as exc:
                last_error = f"unrecognized provider response: {exc}"
                logger.warning("%s lookup failed for ISBN %s: %s", self.provider_name, normalized, last_error)
                return self._failure(normalized, last_error)
            return BuybackResult(provider=self.provider_name, isbn=normalized, price=price)
        return self._failure(normalized, last_error)

    def _backoff(self, attempt: int) -> None:
        delay = self.backoff_base * (2**attempt) + self._rng.uniform(0, self.backoff_base)
        logger.info("%s retrying after %.2f seconds", self.provider_name, delay)
        self._sleep(delay)

    def _failure(self, isbn: str, message: str) -> BuybackResult:
        return BuybackResult(
            provider=self.provider_name,
            isbn=isbn,
            price=None,
            checked_at=datetime.now(timezone.utc),
            error=message,
        )


def parse_buyback_price(response: Any) -> Decimal | None:
    """Extract a quote from JSON responses or common price markup."""
    content_type = response.headers.get("content-type", "").lower()
    if "json" in content_type:
        found, price = _price_from_json(response.json())
        if not found:
            raise ValueError("JSON contains no recognized buyback price field")
        return price

    text = response.text
    for pattern in (
        r'"(?:buybackPrice|buyback_price|offer|price|amount)"\s*:\s*"?([0-9]+(?:[.,][0-9]{1,2})?)',
        r'data-(?:buyback-)?price=["\']([0-9]+(?:[.,][0-9]{1,2})?)["\']',
        r'class=["\'][^"\']*(?:price|offer)[^"\']*["\'][^>]*>\s*€?\s*([0-9]+(?:[.,][0-9]{1,2})?)',
    ):
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _decimal(match.group(1))
    raise ValueError("response contains no recognized buyback price")


def _price_from_json(value: Any) -> tuple[bool, Decimal | None]:
    if isinstance(value, dict):
        for key in ("buybackPrice", "buyback_price", "offer", "price", "amount"):
            if key in value:
                raw_price = value[key]
                if raw_price is None:
                    return True, None
                if isinstance(raw_price, dict):
                    raw_price = raw_price.get("value", raw_price.get("amount"))
                if raw_price is None:
                    return True, None
                if isinstance(raw_price, (int, float, str)):
                    return True, _decimal(str(raw_price))
                return False, None
        for nested in value.values():
            found, price = _price_from_json(nested)
            if found:
                return True, price
    elif isinstance(value, list):
        for nested in value:
            found, price = _price_from_json(nested)
            if found:
                return True, price
    return False, None


def _is_challenge_page(text: str) -> bool:
    lowered = text.lower()
    return any(
        indicator in lowered
        for indicator in ("captcha", "verify you are human", "robot check", "access denied", "are you a robot")
    )


def _decimal(value: str) -> Decimal:
    return Decimal(value.replace(",", ".")).quantize(Decimal("0.01"))


_USER_AGENTS = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
)
