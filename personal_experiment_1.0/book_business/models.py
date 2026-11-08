"""Validated domain models used by scrapers, providers, and persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from book_business.identifiers import normalize_identifier
from book_business.isbn import normalize_isbn


class Listing(BaseModel):
    model_config = ConfigDict(frozen=True)

    title: str = Field(min_length=1)
    url: HttpUrl
    price: Decimal = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)
    # Nome storico mantenuto per compatibilità: contiene un ISBN o un EAN.
    isbn: str
    shipping_cost: Decimal | None = Field(default=None, ge=0)
    marketplace: str

    @property
    def identifier(self) -> str:
        return self.isbn

    @field_validator("isbn")
    @classmethod
    def validate_isbn(cls, value: str) -> str:
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError("ISBN/EAN checksum is invalid")
        return normalized

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.upper()


class BuybackResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str
    # Nome storico mantenuto per compatibilità: ISBN per i libri, EAN per i media.
    isbn: str
    price: Decimal | None = Field(default=None, ge=0)
    title: str | None = None
    item_type: str | None = None
    demand_rating: int | None = Field(default=None, ge=0)
    warehouse_status: int | None = Field(default=None, ge=0)
    description: str | None = None
    currency: str = "EUR"
    checked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    error: str | None = None

    @property
    def identifier(self) -> str:
        return self.isbn

    @field_validator("isbn")
    @classmethod
    def validate_isbn(cls, value: str) -> str:
        normalized = normalize_identifier(value)
        if normalized is None:
            raise ValueError("ISBN/EAN checksum is invalid")
        return normalized

    @property
    def available(self) -> bool:
        return self.price is not None


class BookOpportunity(BaseModel):
    model_config = ConfigDict(frozen=True)

    isbn: str
    title: str
    listing_url: HttpUrl
    marketplace: str
    buy_price: Decimal = Field(ge=0)
    shipping_cost: Decimal = Field(ge=0)
    platform_fee: Decimal = Field(ge=0)
    buyback_provider: str
    buyback_price: Decimal = Field(ge=0)
    currency: str = "EUR"
    calculated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("isbn")
    @classmethod
    def validate_isbn(cls, value: str) -> str:
        normalized = normalize_isbn(value)
        if normalized is None:
            raise ValueError("ISBN checksum is invalid")
        return normalized

    @property
    def margin(self) -> Decimal:
        return self.buyback_price - self.buy_price - self.shipping_cost - self.platform_fee
