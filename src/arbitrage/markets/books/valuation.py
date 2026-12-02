"""Valutazione libri tramite un provider di riacquisto.

Questo modulo fa una cosa sola: trasforma identificatori in quotazioni e le
salva nel database del mercato libri. Non cerca annunci e non calcola margini.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Callable, Iterable

from arbitrage.core.config import TriageSettings
from arbitrage.core.identifiers import normalize_identifier
from arbitrage.core.models import BuybackQuote, Candidate, utc_now
from arbitrage.integrations.buyback.base import BuybackProvider
from arbitrage.markets.triage import decide
from arbitrage.storage.market import MarketDatabase


@dataclass
class ValuationOutcome:
    quotes: dict[str, BuybackQuote] = field(default_factory=dict)
    valuable: dict[str, BuybackQuote] = field(default_factory=dict)
    counts: dict[str, int] = field(
        default_factory=lambda: {
            "candidates": 0,
            "evaluated": 0,
            "reused": 0,
            "deferred": 0,
            "skipped_errors": 0,
            "offers": 0,
            "no_offers": 0,
            "errors": 0,
            "valuable": 0,
        }
    )


class BookValuationService:
    def __init__(
        self,
        database: MarketDatabase,
        provider: BuybackProvider,
        *,
        min_price: Decimal = Decimal("6.50"),
        progress: Callable[[str], None] | None = None,
        triage: TriageSettings | None = None,
    ) -> None:
        self.database = database
        self.provider = provider
        self.min_price = Decimal(str(min_price)).quantize(Decimal("0.01"))
        self.triage = triage
        self._progress = progress or (lambda _message: None)

    def read_candidates(self, path: str | Path) -> list[Candidate]:
        source = Path(path)
        if not source.is_file():
            raise FileNotFoundError(f"File candidati non trovato: {source}")
        candidates: list[Candidate] = []
        seen: set[str] = set()
        with source.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "|" in line:
                    raw_identifier, title = (
                        part.strip() for part in line.split("|", maxsplit=1)
                    )
                else:
                    raw_identifier, title = line, ""
                identifier = normalize_identifier(raw_identifier)
                if identifier is None:
                    self._progress(
                        f"[!] Riga {line_number}: ISBN/EAN non valido, saltato "
                        f"({raw_identifier})."
                    )
                    continue
                if identifier in seen:
                    continue
                seen.add(identifier)
                candidates.append(Candidate(identifier=identifier, title=title))
        return candidates

    def evaluate(
        self,
        candidate: Candidate | str,
        *,
        reevaluate: bool = False,
        retry_errors: bool = False,
    ) -> tuple[BuybackQuote, str]:
        """Restituisce la quotazione usata e uno stato descrittivo.

        Stati: ``reused``, ``skipped_error``, ``evaluated``.
        """
        if isinstance(candidate, str):
            normalized = normalize_identifier(candidate)
            if normalized is None:
                raise ValueError(f"ISBN/EAN non valido: {candidate!r}")
            candidate = Candidate(identifier=normalized)

        previous = self.database.get_valuation(candidate.identifier)
        if previous is not None and not reevaluate:
            if previous.status in {"offer", "no_offer"}:
                return previous, "reused"
            if previous.status == "error" and not retry_errors:
                return previous, "skipped_error"
        if previous is not None and reevaluate and self._deferred(previous):
            return previous, "triage_deferred"

        quote = self.provider.lookup(candidate.identifier)
        if quote.status == "error" and previous is not None and previous.status != "error":
            # Un errore temporaneo non deve cancellare un'offerta già nota.
            return quote, "evaluated"
        self.database.upsert_valuation(quote, fallback_title=candidate.title or None)
        return quote, "evaluated"

    def evaluate_many(
        self,
        candidates: Iterable[Candidate],
        *,
        reevaluate: bool = False,
        retry_errors: bool = False,
    ) -> ValuationOutcome:
        outcome = ValuationOutcome()
        for candidate in candidates:
            outcome.counts["candidates"] += 1
            quote, state = self.evaluate(
                candidate, reevaluate=reevaluate, retry_errors=retry_errors
            )
            outcome.quotes[candidate.identifier] = quote
            if state == "reused":
                outcome.counts["reused"] += 1
            elif state == "triage_deferred":
                outcome.counts["deferred"] += 1
            elif state == "skipped_error":
                outcome.counts["skipped_errors"] += 1
                outcome.counts["errors"] += 1
                continue
            else:
                outcome.counts["evaluated"] += 1

            if quote.status == "offer":
                outcome.counts["offers"] += 1
                if self.is_valuable(quote):
                    outcome.valuable[candidate.identifier] = quote
                    outcome.counts["valuable"] += 1
            elif quote.status == "no_offer":
                outcome.counts["no_offers"] += 1
            else:
                outcome.counts["errors"] += 1
        return outcome

    def _deferred(self, previous: BuybackQuote) -> bool:
        """True se lo stato del codice dice che la prossima revisione non è ancora dovuta."""
        if self.triage is None or previous.status not in {"offer", "no_offer"}:
            return False
        decision = decide(
            status=previous.status,
            price_eur=float(previous.price) if previous.price is not None else None,
            min_buyback_price=float(self.min_price),
            checked_at=previous.checked_at,
            settings=self.triage,
        )
        return decision.review_after > utc_now()

    def is_valuable(self, quote: BuybackQuote) -> bool:
        return quote.price is not None and quote.price > self.min_price
