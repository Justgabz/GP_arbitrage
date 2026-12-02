from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from arbitrage.core.config import TriageSettings
from arbitrage.core.models import BuybackQuote, Candidate
from arbitrage.integrations.buyback.base import BuybackProvider
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.markets.triage import decide
from arbitrage.storage.market import MarketDatabase

ISBN = "9780306406157"
SETTINGS = TriageSettings()


def _decide(price: float | None, status: str = "offer", minimum: float = 8.0):
    return decide(
        status=status,
        price_eur=price,
        min_buyback_price=minimum,
        checked_at=datetime.now(timezone.utc),
        settings=SETTINGS,
    )


def test_soglia_candidate_segue_min_buyback_price() -> None:
    assert _decide(7.0, minimum=6.5).state == "candidate"
    assert _decide(7.0, minimum=8.0).state == "watch"


def test_fasce_dormant_con_soglia_otto() -> None:
    assert _decide(3.0).state == "watch"
    assert _decide(2.99).state == "dormant"
    assert _decide(0.50).state == "dormant"
    assert _decide(0.49).state == "dormant"
    assert _decide(0.49).review_after - datetime.now(timezone.utc) > timedelta(days=170)


def test_no_offer_ed_errore() -> None:
    assert _decide(None, status="no_offer").state == "no_offer"
    assert _decide(None, status="error").state == "error"


class CountingProvider(BuybackProvider):
    provider_name = "Fake"

    def __init__(self, quote: BuybackQuote) -> None:
        self.quote = quote
        self.calls = 0

    def lookup(self, identifier: str) -> BuybackQuote:
        self.calls += 1
        return self.quote


def _stored(tmp_path, price: str, days_ago: int) -> MarketDatabase:
    database = MarketDatabase(tmp_path / "books.db").initialize()
    database.upsert_valuation(
        BuybackQuote(
            provider="Fake",
            identifier=ISBN,
            price=Decimal(price),
            title="Libro",
            checked_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
        )
    )
    return database


def test_reevaluate_salta_dormant_non_ancora_dovuto(tmp_path) -> None:
    database = _stored(tmp_path, "1.00", days_ago=2)
    provider = CountingProvider(BuybackQuote(provider="Fake", identifier=ISBN, price=Decimal("9.00")))
    service = BookValuationService(database, provider, min_price=Decimal("8.00"), triage=SETTINGS)

    quote, state = service.evaluate(Candidate(identifier=ISBN), reevaluate=True)

    assert state == "triage_deferred"
    assert provider.calls == 0
    assert quote.price == Decimal("1.00")


def test_reevaluate_rivaluta_quando_la_revisione_e_dovuta(tmp_path) -> None:
    database = _stored(tmp_path, "1.00", days_ago=200)
    provider = CountingProvider(BuybackQuote(provider="Fake", identifier=ISBN, price=Decimal("1.20")))
    service = BookValuationService(database, provider, min_price=Decimal("8.00"), triage=SETTINGS)

    _, state = service.evaluate(Candidate(identifier=ISBN), reevaluate=True)

    assert state == "evaluated"
    assert provider.calls == 1


def test_senza_triage_il_comportamento_resta_quello_di_prima(tmp_path) -> None:
    database = _stored(tmp_path, "1.00", days_ago=2)
    provider = CountingProvider(BuybackQuote(provider="Fake", identifier=ISBN, price=Decimal("1.20")))
    service = BookValuationService(database, provider, min_price=Decimal("8.00"))

    _, state = service.evaluate(Candidate(identifier=ISBN), reevaluate=True)

    assert state == "evaluated"
    assert provider.calls == 1
