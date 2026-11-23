from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.core.models import BuybackQuote, Candidate, Listing
from arbitrage.integrations.buyback.base import BuybackProvider
from arbitrage.markets.books.rules import BookRules, CostEstimates
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.markets.media.pipeline import MediaPipeline
from arbitrage.markets.media.sources import DEFAULT_MEDIA_CONDITION, EbayMediaSource
from arbitrage.storage.market import MarketDatabase

CD = "4006381333931"
OTHER_MEDIA = "5901234123457"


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
        self.calls: list[tuple[str, int]] = []

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        self.calls.append((identifier, limit))
        return list(self._listings)


class FakeEbayScraper:
    marketplace_name = "eBay Test"

    def __init__(self) -> None:
        self.calls: list[tuple[tuple, dict]] = []

    def search(self, *args, **kwargs) -> list[Listing]:
        self.calls.append((args, kwargs))
        return []


def _quote(
    identifier: str, price: str = "20.00", *, item_type: str | None = "CD"
) -> BuybackQuote:
    return BuybackQuote(
        provider="Fake",
        identifier=identifier,
        price=Decimal(price),
        title="Album",
        item_type=item_type,
    )


def _listing(identifier: str) -> Listing:
    return Listing(
        title="Album usato",
        url=f"https://example.test/{identifier}",
        price=Decimal("5.00"),
        identifier=identifier,
        shipping_cost=Decimal("0.00"),
        marketplace="FakeMarket",
    )


def _rules() -> BookRules:
    return BookRules(
        min_gross_margin=Decimal("4.00"),
        estimates=CostEstimates.from_values(
            inbound_shipping="0.00",
            outbound_shipping="2.50",
            packaging="0.20",
        ),
    )


def _pipeline(
    tmp_path: Path,
    provider: FakeProvider,
    scraper: FakeScraper,
    *,
    allowed_item_types=("cd",),
    export_dir: Path | None = None,
) -> tuple[MediaPipeline, MarketDatabase]:
    database = MarketDatabase(tmp_path / "media.db").initialize()
    service = BookValuationService(database, provider, min_price=Decimal("6.50"))
    pipeline = MediaPipeline(
        database,
        service,
        {"fake": scraper},
        _rules(),
        allowed_item_types=allowed_item_types,
        export_dir=export_dir,
    )
    return pipeline, database


def test_media_pipeline_creates_cd_opportunity_and_seven_exports(tmp_path):
    provider = FakeProvider({CD: _quote(CD)})
    scraper = FakeScraper([_listing(CD)])
    export_dir = tmp_path / "exports"
    pipeline, database = _pipeline(
        tmp_path, provider, scraper, export_dir=export_dir
    )
    candidates = tmp_path / "candidates.txt"
    candidates.write_text(f"{CD} | Album\n", encoding="utf-8")

    report = pipeline.run(candidates, limit=25)

    assert report.counts["candidates"] == 1
    assert report.counts["offers"] == 1
    assert report.counts["searched_items"] == 1
    assert report.counts["listings"] == 1
    assert report.counts["opportunities"] == 1
    assert scraper.calls == [(CD, 25)]
    assert report.opportunities[0]["identifier"] == CD
    assert report.opportunities[0]["item_type"] == "CD"
    assert report.opportunities[0]["gross_margin"] == "15.00"
    assert len(database.opportunity_records()) == 1

    expected_files = {
        "valuations.json",
        "valuations.csv",
        "listings.csv",
        "opportunities.json",
        "opportunities.csv",
        "summary.json",
        "momox_results.json",
    }
    assert len(report.exports) == 7
    assert {Path(path).name for path in report.exports.values()} == expected_files
    assert all((export_dir / name).is_file() for name in expected_files)


@pytest.mark.parametrize(
    ("item_type", "counter"),
    [
        ("dvd", "wrong_item_type"),
        (None, "unknown_item_type"),
        ("   ", "unknown_item_type"),
    ],
)
def test_disallowed_or_missing_type_keeps_valuation_without_search(
    tmp_path, item_type, counter
):
    provider = FakeProvider({CD: _quote(CD, item_type=item_type)})
    scraper = FakeScraper([_listing(CD)])
    pipeline, database = _pipeline(tmp_path, provider, scraper)

    report = pipeline.run([Candidate(identifier=CD)], export=False)

    assert report.counts[counter] == 1
    assert report.counts["searched_items"] == 0
    assert report.counts["listings"] == 0
    assert scraper.calls == []
    saved = database.get_valuation(CD)
    assert saved is not None
    assert saved.price == Decimal("20.00")
    assert saved.item_type == item_type


def test_media_pipeline_reuses_cache_and_force_repeats_only_search(tmp_path):
    provider = FakeProvider({CD: _quote(CD)})
    scraper = FakeScraper([_listing(CD)])
    pipeline, _ = _pipeline(tmp_path, provider, scraper)
    candidates = [Candidate(identifier=CD)]

    first = pipeline.run(candidates, export=False)
    assert first.counts["searched_items"] == 1
    assert first.counts["listings"] == 1
    assert provider.calls == [CD]
    assert scraper.calls == [(CD, 200)]

    second = pipeline.run(candidates, export=False)
    assert second.counts["reused"] == 1
    assert second.counts["skipped_searches"] == 1
    assert second.counts["searched_items"] == 0
    assert second.counts["listings"] == 0
    assert second.counts["opportunities"] == 1
    assert provider.calls == [CD]
    assert scraper.calls == [(CD, 200)]

    forced = pipeline.run(candidates, force=True, export=False)
    assert forced.counts["reused"] == 1
    assert forced.counts["searched_items"] == 1
    assert forced.counts["skipped_searches"] == 0
    assert forced.counts["listings"] == 1
    assert provider.calls == [CD]
    assert scraper.calls == [(CD, 200), (CD, 200)]


def test_item_type_matching_is_case_insensitive_and_stripped(tmp_path):
    provider = FakeProvider({CD: _quote(CD, item_type="cD")})
    scraper = FakeScraper([])
    pipeline, _ = _pipeline(
        tmp_path, provider, scraper, allowed_item_types=("", "  Cd  ")
    )

    report = pipeline.run([Candidate(identifier=CD)], export=False)

    assert report.counts["wrong_item_type"] == 0
    assert report.counts["unknown_item_type"] == 0
    assert report.counts["searched_items"] == 1
    assert scraper.calls == [(CD, 200)]


def test_pipeline_validates_allowed_types_and_limit(tmp_path):
    provider = FakeProvider({CD: _quote(CD)})
    scraper = FakeScraper([])
    pipeline, database = _pipeline(tmp_path, provider, scraper)

    with pytest.raises(ValueError, match="limit"):
        pipeline.run([Candidate(identifier=CD)], limit=0, export=False)
    assert provider.calls == []

    service = BookValuationService(database, provider)
    with pytest.raises(ValueError, match="almeno un tipo"):
        MediaPipeline(
            database,
            service,
            {"fake": scraper},
            _rules(),
            allowed_item_types=["", "   "],
        )


def test_ebay_media_source_forwards_no_category_and_condition_override():
    scraper = FakeEbayScraper()
    source = EbayMediaSource(scraper, condition="USED_GOOD")

    assert source.marketplace_name == scraper.marketplace_name
    assert source.find(CD, limit=7) == []

    args, kwargs = scraper.calls[0]
    assert args == (None, 7, CD)
    assert kwargs["category_ids"] is None
    assert kwargs["condition"] == "USED_GOOD"
    assert kwargs["sort"] == "price"
    assert kwargs["require_isbn"] is False


def test_ebay_media_source_uses_media_condition_by_default():
    scraper = FakeEbayScraper()
    source = EbayMediaSource(scraper, category_ids="12345")

    source.find(OTHER_MEDIA)

    _, kwargs = scraper.calls[0]
    assert kwargs["category_ids"] == "12345"
    assert kwargs["condition"] == DEFAULT_MEDIA_CONDITION
