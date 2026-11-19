"""Regole commerciali della pipeline libri.

Le regole sono pure: ricevono una quotazione, un annuncio e le stime di costo e
restituiscono un'``Opportunity`` oppure ``None``. La soglia che seleziona
l'occasione resta il margine lordo, come nella pipeline legacy; le stime servono
solo a mostrare il margine netto previsto.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from arbitrage.core.models import BuybackQuote, Listing, Opportunity


def as_money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


@dataclass(frozen=True)
class CostEstimates:
    inbound_shipping: Decimal = Decimal("0.00")
    outbound_shipping: Decimal = Decimal("2.50")
    marketplace_fee_percent: Decimal = Decimal("0.00")
    packaging: Decimal = Decimal("0.20")

    @classmethod
    def from_values(
        cls,
        *,
        inbound_shipping: Decimal | int | float | str = 0,
        outbound_shipping: Decimal | int | float | str = "2.50",
        marketplace_fee_percent: Decimal | int | float | str = 0,
        packaging: Decimal | int | float | str = "0.20",
    ) -> "CostEstimates":
        return cls(
            inbound_shipping=as_money(inbound_shipping),
            outbound_shipping=as_money(outbound_shipping),
            marketplace_fee_percent=Decimal(str(marketplace_fee_percent)),
            packaging=as_money(packaging),
        )


@dataclass(frozen=True)
class BookRules:
    min_gross_margin: Decimal
    estimates: CostEstimates
    currency: str = "EUR"

    def evaluate(
        self, quote: BuybackQuote, listing: Listing
    ) -> Opportunity | None:
        if quote.price is None or quote.price <= 0:
            return None
        if listing.currency.upper() != self.currency.upper():
            return None

        buyback_price = as_money(quote.price)
        buy_price = as_money(listing.price)
        gross_margin = buyback_price - buy_price
        if gross_margin <= self.min_gross_margin:
            return None

        inbound = (
            as_money(listing.shipping_cost)
            if listing.shipping_cost is not None
            else self.estimates.inbound_shipping
        )
        fee = as_money(
            buyback_price * self.estimates.marketplace_fee_percent / Decimal("100")
        )
        return Opportunity(
            identifier=listing.identifier,
            title=quote.title or listing.title,
            marketplace=listing.marketplace,
            url=listing.url,
            buy_price=buy_price,
            buyback_price=buyback_price,
            inbound_shipping=inbound,
            outbound_shipping=self.estimates.outbound_shipping,
            platform_fee=fee,
            packaging=self.estimates.packaging,
            currency=self.currency,
        )
