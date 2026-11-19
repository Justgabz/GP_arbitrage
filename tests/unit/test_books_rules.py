from __future__ import annotations

from decimal import Decimal

from arbitrage.core.models import BuybackQuote, Listing
from arbitrage.markets.books.rules import BookRules, CostEstimates

ISBN = "9780306406157"


def _quote(price: str | None) -> BuybackQuote:
    return BuybackQuote(
        provider="Momox",
        identifier=ISBN,
        price=None if price is None else Decimal(price),
        title="Libro",
        item_type="book",
    )


def _listing(
    price: str = "5.00",
    *,
    shipping: str | None = None,
    currency: str = "EUR",
    marketplace: str = "eBay",
) -> Listing:
    return Listing(
        title="Libro",
        url="https://example.test/item/1",
        price=Decimal(price),
        currency=currency,
        identifier=ISBN,
        shipping_cost=None if shipping is None else Decimal(shipping),
        marketplace=marketplace,
    )


def _rules(*, margin: str = "4.00", fee: str = "0.00") -> BookRules:
    return BookRules(
        min_gross_margin=Decimal(margin),
        estimates=CostEstimates.from_values(
            inbound_shipping="0.00",
            outbound_shipping="2.50",
            marketplace_fee_percent=fee,
            packaging="0.20",
        ),
    )


def test_rule_returns_opportunity_above_gross_threshold():
    opportunity = _rules().evaluate(_quote("20.00"), _listing("5.00"))
    assert opportunity is not None
    assert opportunity.gross_margin == Decimal("15.00")
    # netto = 20 - (5 + 0 + 2.50 + 0 + 0.20)
    assert opportunity.net_margin == Decimal("12.30")
    assert opportunity.ratio == Decimal("0.25")


def test_rule_uses_listing_shipping_when_present():
    opportunity = _rules().evaluate(_quote("20.00"), _listing("5.00", shipping="1.50"))
    assert opportunity is not None
    assert opportunity.inbound_shipping == Decimal("1.50")
    assert opportunity.net_margin == Decimal("10.80")


def test_rule_applies_marketplace_fee_to_buyback_price():
    opportunity = _rules(fee="10").evaluate(_quote("20.00"), _listing("5.00"))
    assert opportunity is not None
    assert opportunity.platform_fee == Decimal("2.00")
    assert opportunity.net_margin == Decimal("10.30")


def test_rule_rejects_margin_at_or_below_threshold():
    rules = _rules(margin="15.00")
    assert rules.evaluate(_quote("20.00"), _listing("5.00")) is None
    assert rules.evaluate(_quote("20.00"), _listing("5.01")) is None


def test_rule_rejects_missing_or_zero_quote():
    assert _rules().evaluate(_quote(None), _listing("5.00")) is None
    assert _rules().evaluate(_quote("0.00"), _listing("0.00")) is None


def test_rule_rejects_different_currency():
    assert _rules().evaluate(_quote("20.00"), _listing("5.00", currency="USD")) is None
