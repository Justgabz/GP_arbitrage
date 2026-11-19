"""Fonti marketplace configurate per il mercato media."""

from __future__ import annotations

from typing import Protocol

from arbitrage.core.models import Listing


DEFAULT_MEDIA_CONDITION = "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE"


class EbaySearchScraper(Protocol):
    marketplace_name: str

    def search(
        self,
        max_price: float | None,
        limit: int = 50,
        query: str = "libri",
        *,
        category_ids: str | None = "171243",
        condition: str | None = DEFAULT_MEDIA_CONDITION,
        sort: str | None = "bestMatch",
        require_isbn: bool = True,
    ) -> list[Listing]: ...


class EbayMediaSource:
    """Adatta eBay al mercato media senza ereditare dall'adapter dei libri."""

    def __init__(
        self,
        scraper: EbaySearchScraper,
        *,
        category_ids: str | None = None,
        condition: str | None = DEFAULT_MEDIA_CONDITION,
    ) -> None:
        self.scraper = scraper
        self.category_ids = category_ids
        self.condition = condition

    @property
    def marketplace_name(self) -> str:
        return self.scraper.marketplace_name

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        return self.scraper.search(
            None,
            limit,
            identifier,
            sort="price",
            require_isbn=False,
            category_ids=self.category_ids,
            condition=self.condition,
        )
