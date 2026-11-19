from types import SimpleNamespace

from arbitrage.diagnostics.fixtures import FixtureStore
from arbitrage.diagnostics.vinted_fixtures import RecordingVintedClient, ReplayVintedClient
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper


class FakeVintedClient:
    def search(self, params):
        return [
            SimpleNamespace(
                id=123,
                title="Netter. Atlante di anatomia umana",
                price="12.50",
                currency="EUR",
                url="/items/123-netter",
            )
        ]


def test_legacy_vinted_scraper_replays_recorded_client(tmp_path):
    store = FixtureStore(tmp_path)
    recorder = VintedBrowseScraper(max_pages=1, request_delay=0)
    recorder.client = RecordingVintedClient(FakeVintedClient(), store)
    assert len(recorder.search("9780306406157")) == 1

    replay = VintedBrowseScraper(max_pages=1, request_delay=0)
    replay.client = ReplayVintedClient(store)
    listings = replay.search("9780306406157", max_price=20)
    assert len(listings) == 1
    assert listings[0].identifier == "9780306406157"
    assert str(listings[0].price) == "12.50"
    assert str(listings[0].url) == "https://www.vinted.it/items/123-netter"
    assert listings[0].marketplace == "Vinted"
