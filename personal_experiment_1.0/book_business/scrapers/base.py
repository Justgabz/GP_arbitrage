"""Shared marketplace scraper behavior."""

from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from typing import Any

from curl_cffi.requests import Session


class MarketplaceScraper(ABC):
    user_agents = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    )

    def __init__(
        self,
        *,
        session: Session | None = None,
        delay_range: tuple[float, float] = (0.5, 1.0),
        sleep: Any = time.sleep,
        rng: Any = random,
    ) -> None:
        self.session = session or Session(impersonate="chrome")
        self.delay_range = delay_range
        self._sleep = sleep
        self._rng = rng
        self._has_requested = False

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        if self._has_requested:
            self._sleep(self._rng.uniform(*self.delay_range))
        self._has_requested = True
        headers = dict(kwargs.pop("headers", {}))
        headers["User-Agent"] = self._rng.choice(self.user_agents)
        return self.session.request(method, url, headers=headers, timeout=20, **kwargs)

    @abstractmethod
    def search(self, max_price: float, limit: int, query: str = "libri") -> list[Any]:
        """Return marketplace listings within the supplied price bound."""
