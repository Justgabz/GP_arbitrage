"""Pipeline media: valutazione, ricerca annunci, regole ed export.

La valutazione e le regole economiche sono quelle condivise con i libri. Questa
pipeline aggiunge soltanto il filtro sui tipi di articolo consentiti e mantiene
separata la propria configurazione di mercato.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from arbitrage.core.models import Candidate, Listing
from arbitrage.markets.books.rules import BookRules
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.storage.market import MarketDatabase


class MarketplaceSource(Protocol):
    marketplace_name: str

    def find(self, identifier: str, limit: int = 200) -> list[Listing]: ...


@dataclass
class MediaScanReport:
    counts: dict[str, int] = field(
        default_factory=lambda: {
            "candidates": 0,
            "offers": 0,
            "no_offers": 0,
            "errors": 0,
            "reused": 0,
            "skipped_errors": 0,
            "below_threshold": 0,
            "wrong_item_type": 0,
            "unknown_item_type": 0,
            "searched_items": 0,
            "skipped_searches": 0,
            "listings": 0,
            "opportunities": 0,
        }
    )
    opportunities: list[dict[str, Any]] = field(default_factory=list)
    exports: dict[str, str] = field(default_factory=dict)


class MediaPipeline:
    def __init__(
        self,
        database: MarketDatabase,
        valuation: BookValuationService,
        scrapers: dict[str, MarketplaceSource],
        rules: BookRules,
        *,
        allowed_item_types: Iterable[str],
        export_dir: str | Path | None = None,
        progress: Callable[[str], None] | None = None,
        allow_unknown_item_type: bool = False,
    ) -> None:
        normalized_types = set()
        for item_type in allowed_item_types:
            normalized = item_type.strip().casefold()
            if normalized:
                normalized_types.add(normalized)
        if not normalized_types:
            raise ValueError("allowed_item_types deve contenere almeno un tipo")

        self.database = database
        self.valuation = valuation
        self.scrapers = scrapers
        self.rules = rules
        self.allowed_item_types = frozenset(normalized_types)
        self.allow_unknown_item_type = allow_unknown_item_type
        self.export_dir = Path(export_dir) if export_dir is not None else None
        self._progress = progress or (lambda _message: None)

    def run(
        self,
        candidates: Iterable[Candidate] | str | Path,
        *,
        reevaluate: bool = False,
        retry_errors: bool = False,
        force: bool = False,
        limit: int = 200,
        export: bool = True,
    ) -> MediaScanReport:
        if limit < 1:
            raise ValueError("limit deve essere almeno 1")
        if isinstance(candidates, (str, Path)):
            candidates = self.valuation.read_candidates(candidates)

        outcome = self.valuation.evaluate_many(
            candidates, reevaluate=reevaluate, retry_errors=retry_errors
        )
        report = MediaScanReport()
        for key in (
            "candidates",
            "offers",
            "no_offers",
            "errors",
            "reused",
            "skipped_errors",
        ):
            report.counts[key] = outcome.counts.get(key, 0)

        for identifier, quote in outcome.quotes.items():
            if quote.status != "offer":
                continue
            if not self.valuation.is_valuable(quote):
                report.counts["below_threshold"] += 1
                continue

            item_type = (quote.item_type or "").strip().casefold()
            if not item_type:
                report.counts["unknown_item_type"] += 1
                if not self.allow_unknown_item_type:
                    self._progress(
                        f"[=] Salto {identifier}: tipo di articolo non disponibile."
                    )
                    continue
                self._progress(
                    f"[*] {identifier}: tipo assente, ammesso dalla configurazione discovery."
                )
            elif item_type not in self.allowed_item_types:
                report.counts["wrong_item_type"] += 1
                self._progress(
                    f"[=] Salto {identifier}: tipo '{quote.item_type}' non consentito."
                )
                continue

            searched = self.database.searched_marketplaces(identifier)
            pending = {
                name: scraper
                for name, scraper in self.scrapers.items()
                if force or name not in searched
            }
            if not pending:
                report.counts["skipped_searches"] += 1
                self._progress(
                    f"[=] Ricerca già completata per {identifier}; uso gli annunci salvati."
                )
            else:
                report.counts["searched_items"] += 1
                for name, scraper in pending.items():
                    self._progress(
                        f"[*] {identifier}: interrogazione {scraper.marketplace_name}..."
                    )
                    try:
                        listings = scraper.find(identifier, limit)
                    except Exception as exc:
                        self._progress(
                            f"[!] Ricerca {name} fallita per {identifier}: {exc}"
                        )
                        continue
                    self.database.save_listings(identifier, listings, query=identifier)
                    self.database.mark_searched(identifier, name)
                    report.counts["listings"] += len(listings)

            listings = self.database.listings_for(identifier)
            opportunities = [
                opportunity
                for listing in listings
                if (opportunity := self.rules.evaluate(quote, listing)) is not None
            ]
            self.database.replace_opportunities(identifier, opportunities)
            for opportunity in opportunities:
                report.opportunities.append(
                    {
                        "identifier": opportunity.identifier,
                        "title": opportunity.title,
                        "item_type": quote.item_type,
                        "marketplace": opportunity.marketplace,
                        "url": opportunity.url,
                        "buyback_price": f"{opportunity.buyback_price:.2f}",
                        "buy_price": f"{opportunity.buy_price:.2f}",
                        "gross_margin": f"{opportunity.gross_margin:.2f}",
                        "net_margin": f"{opportunity.net_margin:.2f}",
                        "ratio": (
                            f"{opportunity.ratio:.2f}"
                            if opportunity.ratio is not None
                            else None
                        ),
                        "currency": opportunity.currency,
                    }
                )
            report.counts["opportunities"] += len(opportunities)

        report.opportunities.sort(
            key=lambda item: (
                float(item["ratio"]) if item["ratio"] is not None else float("inf"),
                -float(item["gross_margin"]),
                item["identifier"],
            )
        )
        if export and self.export_dir is not None:
            from arbitrage.markets.books.export import export_market

            paths = export_market(self.database, self.export_dir)
            report.exports = {name: str(path) for name, path in paths.items()}
        return report
