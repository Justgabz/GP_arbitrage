"""Modelli di dominio condivisi da adapter, pipeline e persistenza."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from arbitrage.core.identifiers import normalize_identifier


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class Listing(_FrozenModel):
    title: str = Field(min_length=1)
    url: str
    price: Decimal = Field(ge=0)
    currency: str = "EUR"
    identifier: str
    shipping_cost: Decimal | None = Field(default=None, ge=0)
    marketplace: str

    @field_validator("identifier")
    @classmethod
    def _identifier(cls, value: str) -> str:
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError("Identificatore ISBN/EAN non valido")
        return normalized

    @property
    def isbn(self) -> str:
        """Alias storico usato dagli adapter legacy."""
        return self.identifier

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("L'URL dell'annuncio deve essere assoluto")
        return cleaned

    @field_validator("currency")
    @classmethod
    def _currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) != 3:
            raise ValueError("La valuta deve avere 3 lettere")
        return cleaned


class BuybackQuote(_FrozenModel):
    provider: str
    identifier: str
    price: Decimal | None = Field(default=None, ge=0)
    title: str | None = None
    item_type: str | None = None
    demand_rating: int | None = Field(default=None, ge=0)
    warehouse_status: int | None = Field(default=None, ge=0)
    description: str | None = None
    currency: str = "EUR"
    checked_at: datetime = Field(default_factory=utc_now)
    error: str | None = None

    @field_validator("identifier")
    @classmethod
    def _identifier(cls, value: str) -> str:
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError("Identificatore ISBN/EAN non valido")
        return normalized

    @property
    def isbn(self) -> str:
        return self.identifier

    @property
    def status(self) -> Literal["offer", "no_offer", "error"]:
        if self.error:
            return "error"
        return "offer" if self.price is not None else "no_offer"

    @property
    def available(self) -> bool:
        return self.status == "offer"


class Candidate(_FrozenModel):
    identifier: str
    title: str = ""
    source: str = "manual"

    @field_validator("identifier")
    @classmethod
    def _identifier(cls, value: str) -> str:
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError(f"ISBN/EAN non valido: {value!r}")
        return normalized


class Opportunity(_FrozenModel):
    identifier: str
    title: str = ""
    marketplace: str
    url: str
    buy_price: Decimal = Field(ge=0)
    buyback_price: Decimal = Field(ge=0)
    inbound_shipping: Decimal = Field(default=Decimal("0"), ge=0)
    outbound_shipping: Decimal = Field(default=Decimal("0"), ge=0)
    platform_fee: Decimal = Field(default=Decimal("0"), ge=0)
    packaging: Decimal = Field(default=Decimal("0"), ge=0)
    currency: str = "EUR"
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("identifier")
    @classmethod
    def _identifier(cls, value: str) -> str:
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError("Identificatore ISBN/EAN non valido")
        return normalized

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        if not value.strip().startswith(("http://", "https://")):
            raise ValueError("L'URL dell'occasione deve essere assoluto")
        return value.strip()

    @property
    def total_cost(self) -> Decimal:
        return (
            self.buy_price
            + self.inbound_shipping
            + self.outbound_shipping
            + self.platform_fee
            + self.packaging
        )

    @property
    def gross_margin(self) -> Decimal:
        return self.buyback_price - self.buy_price

    @property
    def net_margin(self) -> Decimal:
        return self.buyback_price - self.total_cost

    @property
    def ratio(self) -> Decimal | None:
        if self.buyback_price <= 0:
            return None
        return (self.buy_price / self.buyback_price).quantize(Decimal("0.01"))


class PropertyBag(BaseModel):
    """Contenitore generico per righe lette dal database nei report."""

    model_config = ConfigDict(extra="allow")


class Purchase(_FrozenModel):
    market: str = "books"
    purchased_on: date
    title: str = ""
    identifier: str | None = None
    marketplace: str = ""
    quantity: int = Field(default=1, ge=1)
    unit_cost: Decimal = Field(ge=0)
    shipping_cost: Decimal = Field(default=Decimal("0"), ge=0)
    other_cost: Decimal = Field(default=Decimal("0"), ge=0)
    condition: str = ""
    notes: str = ""

    @field_validator("identifier")
    @classmethod
    def _optional_identifier(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError("Identificatore ISBN/EAN non valido")
        return normalized

    @property
    def total_cost(self) -> Decimal:
        return (self.unit_cost * self.quantity) + self.shipping_cost + self.other_cost

    @property
    def unit_landed_cost(self) -> Decimal:
        return self.total_cost / self.quantity


class Sale(_FrozenModel):
    market: str = "books"
    sold_on: date
    title: str = ""
    identifier: str | None = None
    channel: str = ""
    quantity: int = Field(default=1, ge=1)
    gross_amount: Decimal = Field(ge=0)
    shipping_charged: Decimal = Field(default=Decimal("0"), ge=0)
    marketplace_fees: Decimal = Field(default=Decimal("0"), ge=0)
    shipping_cost: Decimal = Field(default=Decimal("0"), ge=0)
    other_cost: Decimal = Field(default=Decimal("0"), ge=0)
    cost_basis: Decimal | None = Field(default=None, ge=0)
    purchase_id: int | None = Field(default=None, ge=1)
    status: Literal["pending", "paid", "cancelled"] = "paid"
    notes: str = ""

    @field_validator("identifier")
    @classmethod
    def _optional_identifier(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError("Identificatore ISBN/EAN non valido")
        return normalized

    @model_validator(mode="after")
    def _check_costs(self) -> "Sale":
        if self.cost_basis is not None and self.purchase_id is not None:
            raise ValueError("Indica purchase_id oppure cost_basis, non entrambi")
        return self

    @property
    def gross_receipts(self) -> Decimal:
        return self.gross_amount + self.shipping_charged

    @property
    def sale_costs(self) -> Decimal:
        return self.marketplace_fees + self.shipping_cost + self.other_cost

    @property
    def net_receipts(self) -> Decimal:
        return self.gross_receipts - self.sale_costs


class Expense(_FrozenModel):
    market: str | None = None
    spent_on: date
    category: str = "generale"
    description: str = ""
    amount: Decimal = Field(ge=0)
    notes: str = ""

    @field_validator("market")
    @classmethod
    def _market(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        return value.strip().lower()


def decimal_or_none(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and result >= 0 else None
