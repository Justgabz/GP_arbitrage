"""Configurazione applicativa caricata da ``config/settings.toml``.

Il file TOML contiene solo impostazioni non segrete; credenziali e token restano
in ``.env``. Le modifiche vengono lette all'avvio di ogni processo.
"""

from __future__ import annotations

import os
import tomllib
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_DIR / "config" / "settings.toml"


class ConfigError(RuntimeError):
    """Errore di lettura o validazione della configurazione."""


class GeneralSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: str = "EUR"
    timezone: str = "UTC"


class MomoxSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search_min_price: Decimal = Field(default=Decimal("6.50"), ge=0)
    potential_min_price: Decimal = Field(default=Decimal("6.00"), ge=0)
    request_delay: float = Field(default=0.2, ge=0)
    request_max_delay: float = Field(default=10.0, ge=0)
    retries: int = Field(default=3, ge=0)

    @model_validator(mode="after")
    def _validate_delays(self) -> "MomoxSettings":
        if self.request_max_delay < self.request_delay:
            raise ValueError(
                "momox.request_max_delay deve essere maggiore o uguale a "
                "momox.request_delay"
            )
        return self


class OpportunitySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_gross_margin: Decimal = Field(default=Decimal("4.00"), ge=0)


class RevaluationTier(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    min_price: Decimal = Field(ge=0)
    days: int = Field(ge=1)


class RevaluationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    no_offer_days: int = Field(default=180, ge=1)
    error_backoff_days: int = Field(default=7, ge=1)
    tiers: list[RevaluationTier] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_tiers(self) -> "RevaluationSettings":
        names = [tier.name for tier in self.tiers]
        if len(names) != len(set(names)):
            raise ValueError("revaluation.tiers: i nomi delle fasce devono essere unici")
        prices = [tier.min_price for tier in self.tiers]
        if prices != sorted(prices, reverse=True):
            raise ValueError(
                "revaluation.tiers: le fasce devono essere ordinate per "
                "min_price decrescente"
            )
        return self


class VintedCatalogSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    max_pages: int = Field(default=10, ge=1)
    per_page: int | None = Field(default=None, ge=1)
    book_catalog_id: str = "2309"
    request_delay: float = Field(default=1.5, ge=0)
    searches: list[str] = Field(default_factory=list)


class EbayCatalogSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True


class CatalogSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vinted: VintedCatalogSettings = Field(default_factory=VintedCatalogSettings)
    ebay: EbayCatalogSettings = Field(default_factory=EbayCatalogSettings)


class TitleLookupSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[str] = Field(default_factory=lambda: ["auto"])
    delay: float = Field(default=1.0, ge=0)
    min_score: float = Field(default=0.0, ge=0, le=1)
    max_editions: int = Field(default=0, ge=0)


class PathSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: Path = Path("estrazione_libri/isbn_candidates.txt")
    potential_csv: Path = Path("estrazione_libri/isbn_potenziali.csv")
    potentials: Path = Path("estrazione_libri/isbn_potenziali.txt")
    results: Path = Path("momox_connector/momox_results.json")
    item_cache: Path = Path("estrazione_libri/vinted_item_cache.json")
    title_cache: Path = Path("estrazione_libri/title_isbn_cache.json")
    opportunities: Path = Path("occasioni.txt")
    data_dir: Path = Path("data")

    @field_validator(
        "candidates",
        "potential_csv",
        "potentials",
        "results",
        "item_cache",
        "title_cache",
        "opportunities",
        "data_dir",
        mode="after",
    )
    @classmethod
    def _resolve_path(cls, value: Path) -> Path:
        if value.is_absolute():
            return value
        return (PROJECT_DIR / value).resolve()


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    momox: MomoxSettings = Field(default_factory=MomoxSettings)
    opportunities: OpportunitySettings = Field(default_factory=OpportunitySettings)
    revaluation: RevaluationSettings = Field(default_factory=RevaluationSettings)
    catalogs: CatalogSettings = Field(default_factory=CatalogSettings)
    title_lookup: TitleLookupSettings = Field(default_factory=TitleLookupSettings)
    paths: PathSettings = Field(default_factory=PathSettings)


def config_path(path: str | Path | None = None) -> Path:
    """Return the configuration path, honouring ``ARBITRAGE_CONFIG``."""
    if path is not None:
        return Path(path).expanduser().resolve()
    override = os.environ.get("ARBITRAGE_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return DEFAULT_CONFIG_PATH


def load_settings(path: str | Path | None = None) -> Settings:
    """Load and validate the TOML configuration."""
    target = config_path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"File di configurazione non trovato: {target}") from exc
    except OSError as exc:
        raise ConfigError(f"Impossibile leggere la configurazione {target}: {exc}") from exc

    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"TOML non valido in {target}: {exc}") from exc

    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Configurazione non valida in {target}:\n{exc}") from exc


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide configuration (cached)."""
    return load_settings()


def clear_settings_cache() -> None:
    """Clear the cached configuration (useful in tests)."""
    get_settings.cache_clear()
