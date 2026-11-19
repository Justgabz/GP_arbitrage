"""Contratto comune dei servizi di riacquisto.

Un provider risponde a una sola domanda: quanto paga oggi per un determinato
ISBN/EAN. Non conosce database, annunci o margini.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from arbitrage.core.models import BuybackQuote


class ProviderError(RuntimeError):
    """Errore generico di un provider di riacquisto."""


class ProviderConfigurationError(ProviderError):
    """Il provider è configurato in modo incompleto (endpoint o credenziali)."""


class BuybackProvider(ABC):
    provider_name = "unknown"

    @abstractmethod
    def lookup(self, identifier: str) -> BuybackQuote:
        """Restituisce la quotazione corrente per un ISBN/EAN canonico."""

    @staticmethod
    def _optional_str(value: Any) -> str | None:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return None

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        return None
