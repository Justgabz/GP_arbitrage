import json

from arbitrage.diagnostics.fixtures import FixtureStore, ReplaySession
from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper


def test_legacy_ebay_search_runs_offline_against_fixtures(tmp_path, monkeypatch):
    monkeypatch.setenv("EBAY_CLIENT_ID", "test-id")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "test-secret")
    store = FixtureStore(tmp_path)
    token_url = "https://api.ebay.com/identity/v1/oauth2/token"
    token_data = {
        "grant_type": "client_credentials",
        "scope": "https://api.ebay.com/oauth/api_scope",
    }
    store.save(
        {"method": "POST", "url": token_url, "data": token_data},
        {"status_code": 200, "text": json.dumps({"access_token": "fixture-token"})},
    )

    isbn = "9780306406157"
    search_params = {
        "category_ids": "171243",
        "limit": 5,
        "offset": 0,
        "fieldgroups": "EXTENDED",
        "filter": "buyingOptions:{FIXED_PRICE},priceCurrency:EUR,conditions:{USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE}",
        "q": isbn,
        "sort": "price",
    }
    store.save(
        {"method": "GET", "url": "https://api.ebay.com/buy/browse/v1/item_summary/search", "params": search_params},
        {
            "status_code": 200,
            "text": json.dumps(
                {
                    "total": 1,
                    "itemSummaries": [
                        {
                            "itemId": "v1|123|0",
                            "title": "Test book",
                            "itemWebUrl": "https://www.ebay.it/itm/123",
                            "price": {"value": "5.00", "currency": "EUR"},
                            "shippingOptions": [{"shippingCost": {"value": "2.00"}}],
                        }
                    ],
                }
            ),
        },
    )
    scraper = EbayBrowseScraper(
        session=ReplaySession(store), delay_range=(0, 0), sleep=lambda _: None
    )
    listings = scraper.search(None, 5, isbn, sort="price", require_isbn=False)
    assert len(listings) == 1
    assert listings[0].identifier == isbn
    assert str(listings[0].price) == "5.00"
    assert str(listings[0].shipping_cost) == "2.00"
