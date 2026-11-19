"""Configurazione centrale del progetto.

Il file TOML è la sola fonte delle impostazioni non segrete. Le credenziali
restano in variabili d'ambiente e non vengono mai salvate nella configurazione
né negli export.
"""

from __future__ import annotations

import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "arbitrage.toml"


class ConfigError(RuntimeError):
    """Configurazione mancante o non valida."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GeneralSettings(_Model):
    currency: str = "EUR"
    timezone: str = "Europe/Rome"
    default_market: str = "books"

    @field_validator("currency")
    @classmethod
    def _currency(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if len(cleaned) != 3:
            raise ValueError("general.currency deve essere un codice di 3 lettere")
        return cleaned


class PathSettings(_Model):
    data_dir: Path = Path("data")
    books_db: Path = Path("data/markets/books.db")
    games_db: Path = Path("data/markets/games.db")
    business_db: Path = Path("data/business.db")
    exports_dir: Path = Path("data/exports")
    legacy_results: Path = Path("data/legacy/momox_results.json")

    @field_validator("*", mode="after")
    @classmethod
    def _resolve(cls, value: Path) -> Path:
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()


class EstimateSettings(_Model):
    inbound_shipping: float = Field(default=0.0, ge=0)
    outbound_shipping: float = Field(default=2.50, ge=0)
    marketplace_fee_percent: float = Field(default=0.0, ge=0, le=100)
    packaging: float = Field(default=0.20, ge=0)


class MediaSettings(_Model):
    """Parametri della pipeline media, separati da quelli dei libri."""

    valuation_provider: str = "momox"
    item_types: list[str] = Field(default_factory=list)
    scrapers: list[Literal["ebay", "vinted"]] = Field(
        default_factory=lambda: ["ebay", "vinted"]
    )
    ebay_category_ids: str | None = None
    ebay_condition: str | None = (
        "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE"
    )

    @field_validator("valuation_provider", mode="after")
    @classmethod
    def _valuation_provider(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("markets.<nome>.media.valuation_provider non può essere vuoto")
        return cleaned

    @field_validator("item_types", mode="after")
    @classmethod
    def _item_types(cls, values: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(value.strip().lower() for value in values if value.strip()))
        if not normalized:
            raise ValueError("markets.<nome>.media.item_types deve contenere almeno un tipo")
        return normalized


class MarketSettings(_Model):
    enabled: bool = True
    label: str = ""
    pipeline: Literal["books", "media"] = "books"
    database: Path = Path("data/markets/books.db")
    business_database: Path | None = None
    min_buyback_price: float = Field(default=0.0, ge=0)
    min_gross_margin: float = Field(default=0.0, ge=0)
    currency: str = "EUR"
    estimates: EstimateSettings = Field(default_factory=EstimateSettings)
    media: MediaSettings | None = None

    @field_validator("database", "business_database", mode="after")
    @classmethod
    def _resolve_database(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()


class MomoxSettings(_Model):
    enabled: bool = True
    endpoint: str = "https://www.momox.it/api/v4/media/offer/"
    marketplace_id: str = "momox_it"
    min_delay: float = Field(default=0.2, ge=0)
    max_delay: float = Field(default=10.0, ge=0)
    retries: int = Field(default=3, ge=0)

    @field_validator("endpoint")
    @classmethod
    def _endpoint(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("integrations.momox.endpoint deve essere un URL HTTP(S)")
        return cleaned


class EbaySettings(_Model):
    enabled: bool = True
    marketplace_id: str = "EBAY_IT"
    environment: str = "production"
    category_ids: str | None = "171243"
    condition: str | None = "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE"
    delay_min: float = Field(default=0.1, ge=0)
    delay_max: float = Field(default=0.1, ge=0)


class VintedSettings(_Model):
    enabled: bool = True
    domain: str = "https://www.vinted.it"
    max_pages: int = Field(default=10, ge=1)
    per_page: int | None = Field(default=96, ge=1)
    request_delay: float = Field(default=0.1, ge=0)


class MedimopsSettings(_Model):
    """Sorgente di identificatori, non provider di valutazione."""

    enabled: bool = True
    min_delay: float = Field(default=0.2, ge=0)
    max_delay: float = Field(default=1.5, ge=0)
    timeout: float = Field(default=20.0, gt=0)
    retries: int = Field(default=3, ge=1)

    @model_validator(mode="after")
    def _delay_order(self) -> "MedimopsSettings":
        if self.max_delay < self.min_delay:
            raise ValueError(
                "integrations.medimops: max_delay deve essere >= min_delay"
            )
        return self


class IntegrationSettings(_Model):
    momox: MomoxSettings = Field(default_factory=MomoxSettings)
    medimops: MedimopsSettings = Field(default_factory=MedimopsSettings)
    ebay: EbaySettings = Field(default_factory=EbaySettings)
    vinted: VintedSettings = Field(default_factory=VintedSettings)


class BusinessSettings(_Model):
    database: Path = Path("data/business.db")
    currency: str = "EUR"
    default_market: str = "books"

    @field_validator("database", mode="after")
    @classmethod
    def _resolve_database(cls, value: Path) -> Path:
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()


class Config(_Model):
    version: int = 1
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    paths: PathSettings = Field(default_factory=PathSettings)
    markets: dict[str, MarketSettings] = Field(default_factory=dict)
    integrations: IntegrationSettings = Field(default_factory=IntegrationSettings)
    business: BusinessSettings = Field(default_factory=BusinessSettings)

    def market(self, name: str | None = None) -> MarketSettings:
        key = (name or self.general.default_market).strip().lower()
        try:
            return self.markets[key]
        except KeyError as exc:
            available = ", ".join(sorted(self.markets)) or "nessuno"
            raise ConfigError(f"Mercato sconosciuto: {key}. Disponibili: {available}") from exc

    @property
    def uses_isolated_business(self) -> bool:
        return any(settings.business_database is not None for settings in self.markets.values())

    def market_database(self, name: str | None = None) -> Path:
        return self.market(name).database

    def business_database(self, name: str | None = None) -> Path:
        market = self.market(name)
        return market.business_database or self.business.database

    def ensure_directories(self) -> None:
        paths = [self.paths.data_dir, self.paths.exports_dir]
        paths.extend(settings.database.parent for settings in self.markets.values())
        if self.uses_isolated_business:
            paths.extend(self.business_database(name).parent for name in self.markets)
        else:
            paths.append(self.business.database.parent)
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)


def config_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path).expanduser().resolve()
    override = os.environ.get("ARBITRAGE_CONFIG", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return DEFAULT_CONFIG_PATH


def load_config(path: str | Path | None = None) -> Config:
    target = config_path(path)
    try:
        data: dict[str, Any] = tomllib.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"File di configurazione non trovato: {target}") from exc
    except (OSError, UnicodeError) as exc:
        raise ConfigError(f"Impossibile leggere la configurazione {target}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"TOML non valido in {target}: {exc}") from exc

    try:
        config = Config.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Configurazione non valida in {target}:\n{exc}") from exc

    if not config.markets:
        raise ConfigError("La configurazione non contiene alcun mercato")
    if config.general.default_market not in config.markets:
        raise ConfigError(
            "general.default_market deve essere uno dei mercati configurati: "
            + ", ".join(sorted(config.markets))
        )

    isolated_flags = {
        name: settings.business_database is not None
        for name, settings in config.markets.items()
    }
    if any(isolated_flags.values()) and not all(isolated_flags.values()):
        missing = ", ".join(sorted(name for name, present in isolated_flags.items() if not present))
        raise ConfigError(
            "Isolamento economico incompleto: business_database mancante per " + missing
        )

    for name, settings in config.markets.items():
        if settings.pipeline == "media":
            if not config.uses_isolated_business:
                raise ConfigError(
                    f"Il mercato media '{name}' richiede business_database dedicato per ogni mercato"
                )
            if settings.media is None:
                raise ConfigError(f"Configurazione [markets.{name}.media] mancante")
        elif settings.media is not None:
            raise ConfigError(
                f"Il mercato '{name}' ha parametri media ma pipeline = '{settings.pipeline}'"
            )

    if config.uses_isolated_business:
        for label, paths in (
            ("database di mercato", [settings.database for settings in config.markets.values()]),
            (
                "database economici",
                [config.business_database(name) for name in config.markets],
            ),
        ):
            duplicates = sorted(
                str(path) for path in paths if sum(item == path for item in paths) > 1
            )
            if duplicates:
                raise ConfigError(
                    f"Percorsi {label} condivisi tra mercati: " + ", ".join(dict.fromkeys(duplicates))
                )
    return config


@lru_cache(maxsize=1)
def get_config() -> Config:
    return load_config()


def clear_config_cache() -> None:
    get_config.cache_clear()
