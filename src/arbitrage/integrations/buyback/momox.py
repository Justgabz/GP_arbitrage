"""Adapter Momox.

L'endpoint delle offerte è un'API interna non documentata, non un'API pubblica
supportata. Usalo solo se autorizzato e interrompi le richieste se Momox nega
l'accesso. Il token resta in ``MOMOX_API_TOKEN`` e non viene mai salvato.
"""

from __future__ import annotations

import json
import logging
import os
from decimal import Decimal, InvalidOperation
from typing import Any

from curl_cffi.requests import RequestsError, Session

from arbitrage.core.identifiers import normalize_identifier
from arbitrage.core.models import BuybackQuote, utc_now
from arbitrage.integrations.buyback.base import BuybackProvider, ProviderConfigurationError
from arbitrage.integrations.net.rate_limit import AdaptiveDelay

logger = logging.getLogger(__name__)

# Stati con cui Momox dichiara che non c'è un'offerta di riacquisto. Non sono
# errori di rete e non vanno ritentati come tali.
NO_OFFER_STATUSES = {"rejected", "no_offer", "product_error", "not_found"}

DEFAULT_ENDPOINT = "https://www.momox.it/api/v4/media/offer/"
DEFAULT_MARKETPLACE_ID = "momox_it"


class MomoxClient(BuybackProvider):
    provider_name = "Momox"

    def __init__(
        self,
        *,
        endpoint: str = DEFAULT_ENDPOINT,
        api_token: str | None = None,
        marketplace_id: str = DEFAULT_MARKETPLACE_ID,
        client_version: str | None = None,
        session: Any | None = None,
        min_delay: float = 0.2,
        max_delay: float = 10.0,
        retries: int = 3,
        sleep: Any | None = None,
        rng: Any | None = None,
    ) -> None:
        if retries < 0:
            raise ValueError("retries non può essere negativo")
        if not endpoint:
            raise ProviderConfigurationError("L'endpoint Momox non è configurato")
        self.endpoint = endpoint
        self.marketplace_id = marketplace_id
        self.retries = retries
        self.session = session or Session(impersonate="chrome")
        self.api_token = (
            os.getenv("MOMOX_API_TOKEN", "") if api_token is None else api_token
        ).strip()
        self.client_version = (
            client_version or os.getenv("MOMOX_CLIENT_VERSION", "")
        ).strip()
        self._sleep = sleep
        self._rng = rng
        self.throttle = AdaptiveDelay(
            min_delay=min_delay,
            max_delay=max_delay,
            **({"sleep": sleep} if sleep is not None else {}),
            **({"rng": rng} if rng is not None else {}),
        )

    def lookup(self, identifier: str) -> BuybackQuote:
        normalized = normalize_identifier(identifier)
        if normalized is None:
            raise ValueError(f"ISBN/EAN non valido: {identifier!r}")
        if not self.api_token:
            raise ProviderConfigurationError(
                "Momox API token non configurato. Imposta MOMOX_API_TOKEN nel file .env."
            )

        headers = {
            "Accept": "application/json",
            "X-MARKETPLACE-ID": self.marketplace_id,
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
                    params={"ean": normalized},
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
            return self._failure(
                normalized, "Momox returned an unexpected response format"
            )

        product_info = data.get("product")
        product = product_info if isinstance(product_info, dict) else {}
        title = self._optional_str(product.get("title"))
        common = {
            "provider": self.provider_name,
            "identifier": normalized,
            "title": title,
            "item_type": self._optional_str(product.get("type")),
            "demand_rating": self._optional_int(data.get("demand_rating")),
            "warehouse_status": self._optional_int(data.get("warehouse_status")),
            "description": self._optional_str(product.get("description")),
        }

        status = str(data.get("status", "")).lower()
        if status in NO_OFFER_STATUSES:
            return BuybackQuote(**common, price=None)

        raw_price = data.get("price")
        if raw_price is None:
            return self._failure(normalized, "Momox response contains no price")
        try:
            price = Decimal(str(raw_price)).quantize(Decimal("0.01"))
            if not price.is_finite() or price < 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            return self._failure(normalized, "Momox returned an invalid price")

        return BuybackQuote(**common, price=price)

    def _failure(self, identifier: str, message: str) -> BuybackQuote:
        return BuybackQuote(
            provider=self.provider_name,
            identifier=identifier,
            price=None,
            checked_at=utc_now(),
            error=message,
        )
