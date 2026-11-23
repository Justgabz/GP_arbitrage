from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from arbitrage.core.models import BuybackQuote, Candidate, Listing
from arbitrage.integrations.buyback.base import BuybackProvider
from arbitrage.markets.books.pipeline import BooksPipeline
from arbitrage.markets.books.rules import BookRules, CostEstimates
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.storage.market import MarketDatabase

VALUABLE = "9780306406157"
CHEAP = "9780131103627"


class FakeProvider(BuybackProvider):
    provider_name = "Fake"

    def __init__(self, quotes: dict[str, BuybackQuote]) -> None:
        self.quotes = quotes
        self.calls: list[str] = []

    def lookup(self, identifier: str) -> BuybackQuote:
        self.calls.append(identifier)
        return self.quotes[identifier]


class FakeScraper:
    marketplace_name = "FakeMarket"

    def __init__(self, listings: list[Listing]) -> None:
        self._listings = listings
        self.calls: list[str] = []
        self.name = "fake"

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        self.calls.append(identifier)
        return list(self._listings)


def _quote(identifier: str, price: str, *, item_type: str = "book") -> BuybackQuote:
    return BuybackQuote(
        provider="Fake",
        identifier=identifier,
        price=Decimal(price),
        title="Libro",
        item_type=item_type,
    )


def _listing(identifier: str) -> Listing:
    return Listing(
        title="Libro",
        url=f"https://example.test/{identifier}",
        price=Decimal("5.00"),
        identifier=identifier,
        shipping_cost=Decimal("0.00"),
        marketplace="FakeMarket",
    )


def _candidates_file(tmp_path: Path) -> Path:
    path = tmp_path / "candidates.txt"
    path.write_text(
        "\n".join(
            [
                "# commento",
                f"{VALUABLE} | Libro caro",
                VALUABLE,
                "non-un-isbn",
                f"{CHEAP} | Libro economico",
            ]
        ),
        encoding="utf-8",
    )
    return path


def _pipeline(
    tmp_path: Path,
    provider: FakeProvider,
    scraper: FakeScraper,
    *,
    export_dir: Path | None = None,
    min_price: str = "6.50",
) -> BooksPipeline:
    database = MarketDatabase(tmp_path / "books.db").initialize()
    service = BookValuationService(database, provider, min_price=Decimal(min_price))
    rules = BookRules(
        min_gross_margin=Decimal("4.00"),
        estimates=CostEstimates.from_values(
            inbound_shipping="0.00",
            outbound_shipping="2.50",
            packaging="0.20",
        ),
    )
    return BooksPipeline(
        database,
        service,
        {"fake": scraper},
        rules,
        export_dir=export_dir,
    )


def test_read_candidates_skips_comments_duplicates_and_invalid(tmp_path):
    database = MarketDatabase(tmp_path / "books.db").initialize()
    service = BookValuationService(database, FakeProvider({}))
    candidates = service.read_candidates(_candidates_file(tmp_path))
    assert [item.identifier for item in candidates] == [VALUABLE, CHEAP]
    assert candidates[0].title == "Libro caro"


def test_pipeline_creates_opportunity_and_exports(tmp_path):
    provider = FakeProvider(
        {VALUABLE: _quote(VALUABLE, "20.00"), CHEAP: _quote(CHEAP, "5.00")}
    )
    scraper = FakeScraper([_listing(VALUABLE)])
    export_dir = tmp_path / "exports"
    pipeline = _pipeline(tmp_path, provider, scraper, export_dir=export_dir)

    report = pipeline.run(_candidates_file(tmp_path))

    assert report.counts["candidates"] == 2
    assert report.counts["offers"] == 2
    assert report.counts["below_threshold"] == 1
    assert report.counts["searched_books"] == 1
    assert report.counts["listings"] == 1
    assert report.counts["opportunities"] == 1
    assert scraper.calls == [VALUABLE]
    assert report.opportunities[0]["identifier"] == VALUABLE
    assert report.opportunities[0]["gross_margin"] == "15.00"

    for name in (
        "valuations.json",
        "valuations.csv",
        "listings.csv",
        "opportunities.json",
        "opportunities.csv",
        "summary.json",
        "momox_results.json",
    ):
        assert (export_dir / name).is_file()


def test_pipeline_reuses_valuations_and_completed_searches(tmp_path):
    provider = FakeProvider({VALUABLE: _quote(VALUABLE, "20.00")})
    scraper = FakeScraper([_listing(VALUABLE)])
    pipeline = _pipeline(tmp_path, provider, scraper)
    candidates = [Candidate(identifier=VALUABLE, title="Libro")]

    first = pipeline.run(candidates, export=False)
    assert first.counts["searched_books"] == 1
    assert scraper.calls == [VALUABLE]
    assert provider.calls == [VALUABLE]

    second = pipeline.run(candidates, export=False)
    assert second.counts["reused"] == 1
    assert second.counts["skipped_searches"] == 1
    assert second.counts["searched_books"] == 0
    assert second.counts["opportunities"] == 1
    assert scraper.calls == [VALUABLE]
    assert provider.calls == [VALUABLE]


def test_pipeline_force_repeats_search(tmp_path):
    provider = FakeProvider({VALUABLE: _quote(VALUABLE, "20.00")})
    scraper = FakeScraper([_listing(VALUABLE)])
    pipeline = _pipeline(tmp_path, provider, scraper)
    candidates = [Candidate(identifier=VALUABLE)]

    pipeline.run(candidates, export=False)
    pipeline.run(candidates, force=True, export=False)

    assert scraper.calls == [VALUABLE, VALUABLE]


def test_pipeline_skips_non_book_items(tmp_path):
    provider = FakeProvider(
        {VALUABLE: _quote(VALUABLE, "20.00", item_type="videogame")}
    )
    scraper = FakeScraper([_listing(VALUABLE)])
    pipeline = _pipeline(tmp_path, provider, scraper)

    report = pipeline.run([Candidate(identifier=VALUABLE)], export=False)

    assert report.counts["not_book"] == 1
    assert report.counts["searched_books"] == 0
    assert scraper.calls == []


def test_pipeline_skips_saved_errors_unless_retry_requested(tmp_path):
    error = BuybackQuote(
        provider="Fake",
        identifier=VALUABLE,
        price=None,
        error="network error",
    )
    provider = FakeProvider({VALUABLE: _quote(VALUABLE, "20.00")})
    database = MarketDatabase(tmp_path / "books.db").initialize()
    database.upsert_valuation(error)
    service = BookValuationService(database, provider)
    rules = BookRules(
        min_gross_margin=Decimal("4.00"),
        estimates=CostEstimates.from_values(),
    )
    pipeline = BooksPipeline(database, service, {"fake": FakeScraper([])}, rules)

    skipped = pipeline.run([Candidate(identifier=VALUABLE)], export=False)
    assert skipped.counts["skipped_errors"] == 1
    assert provider.calls == []

    retried = pipeline.run(
        [Candidate(identifier=VALUABLE)], retry_errors=True, export=False
    )
    assert retried.counts["errors"] == 0
    assert provider.calls == [VALUABLE]
