"""Configurazione centrale del progetto.

Il file TOML è la sola fonte delle impostazioni non segrete. Le credenziali
restano in variabili d'ambiente e non vengono mai salvate nella configurazione
né negli export.
"""

from __future__ import annotations

import os
import tempfile
import tomllib
from contextlib import suppress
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
    """Parametri condivisi dalle pipeline media e discovery."""

    valuation_provider: str = "momox"
    source: str = "medimops"
    item_types: list[str] = Field(default_factory=list)
    scrapers: list[Literal["ebay", "vinted", "subito"]] = Field(
        default_factory=lambda: ["ebay", "vinted", "subito"]
    )
    ebay_category_ids: str | None = None
    ebay_condition: str | None = (
        "USED_EXCELLENT|USED_VERY_GOOD|USED_GOOD|USED_ACCEPTABLE"
    )
    allow_unknown_item_type: bool = False

    @field_validator("valuation_provider", mode="after")
    @classmethod
    def _valuation_provider(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("markets.<nome>.media.valuation_provider non può essere vuoto")
        return cleaned

    @field_validator("source", mode="after")
    @classmethod
    def _source(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("markets.<nome>.<media|discovery>.source non può essere vuoto")
        return cleaned

    @field_validator("item_types", mode="after")
    @classmethod
    def _item_types(cls, values: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(value.strip().lower() for value in values if value.strip()))
        if not normalized:
            raise ValueError("markets.<nome>.media.item_types deve contenere almeno un tipo")
        return normalized


class DiscoverySettings(MediaSettings):
    """Parametri del secondo scan, generico e basato sui cataloghi.

    La struttura è identica a quella media: cambia il ruolo, non la forma.
    ``source`` indica da dove arrivano gli identificatori (oggi Medimops).
    """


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
    discovery: DiscoverySettings | None = None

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


class SubitoSettings(_Model):
    enabled: bool = True
    impersonate: str = "chrome"
    timeout: float = Field(default=15.0, gt=0)
    max_retries: int = Field(default=3, ge=1)
    retry_backoff: float = Field(default=2.0, ge=0)
    min_delay: float = Field(default=0.6, ge=0)
    max_delay: float = Field(default=1.4, ge=0)
    category: str | None = None
    shippable_only: bool = False

    @model_validator(mode="after")
    def _delay_order(self) -> "SubitoSettings":
        if self.max_delay < self.min_delay:
            raise ValueError("integrations.subito: max_delay deve essere >= min_delay")
        return self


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
    subito: SubitoSettings = Field(default_factory=SubitoSettings)


class BusinessSettings(_Model):
    database: Path = Path("data/business.db")
    currency: str = "EUR"
    default_market: str = "books"

    @field_validator("database", mode="after")
    @classmethod
    def _resolve_database(cls, value: Path) -> Path:
        return value if value.is_absolute() else (PROJECT_ROOT / value).resolve()


class TriageSettings(_Model):
    """Fasce di stato dei codici. Le soglie in euro derivano da min_buyback_price."""

    watch_ratio: float = Field(default=0.375, gt=0, le=1)
    dormant_ratio: float = Field(default=0.0625, ge=0, le=1)
    review_days_candidate: int = Field(default=14, ge=1)
    review_days_watch: int = Field(default=30, ge=1)
    review_days_dormant_mid: int = Field(default=90, ge=1)
    review_days_dormant_low: int = Field(default=180, ge=1)
    review_days_no_offer: int = Field(default=120, ge=1)
    review_days_error: int = Field(default=1, ge=1)


class Config(_Model):
    version: int = 1
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    paths: PathSettings = Field(default_factory=PathSettings)
    triage: TriageSettings = Field(default_factory=TriageSettings)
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
        # La sezione [markets.<nome>.discovery] è ammessa anche per i libri:
        # serve al secondo scan senza modificare la pipeline books esistente.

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


# ---------------------------------------------------------------------------
# Serializzazione TOML (scrittura)
# ---------------------------------------------------------------------------


def _toml_relpath(path: Path) -> str:
    """Rende un percorso leggibile nel TOML, relativo alla radice se possibile."""
    resolved = path.expanduser().resolve()
    try:
        return resolved.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def _toml_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\b", "\\b")
        .replace("\f", "\\f")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _toml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = f"{value:.10g}"
        if "." not in text and "e" not in text and "E" not in text:
            text += ".0"
        return text
    if isinstance(value, Path):
        return f'"{_toml_escape(_toml_relpath(value))}"'
    if isinstance(value, str):
        return f'"{_toml_escape(value)}"'
    if isinstance(value, list):
        return "[" + ", ".join(_toml_scalar(item) for item in value) + "]"
    raise TypeError(f"Tipo TOML non supportato: {type(value)!r}")


def _toml_lines_table(name: str, values: dict[str, Any], comments: dict[str, str] | None = None) -> list[str]:
    comments = comments or {}
    lines = [f"[{name}]"]
    for key, value in values.items():
        comment = comments.get(key)
        if comment:
            lines.append(f"# {comment}")
        lines.append(f"{key} = {_toml_scalar(value)}")
    lines.append("")
    return lines


def dump_config_toml(config: Config) -> str:
    """Serializza la configurazione in TOML leggibile.

    Il formato è deterministico e include commenti guida sui campi principali.
    I percorsi dentro la radice del progetto vengono scritti in forma relativa.
    """
    lines: list[str] = [
        "# Configurazione centrale di GP Arbitrage.",
        "#",
        "# Questo file contiene solo impostazioni non segrete. Token e credenziali",
        "# restano nel file .env e non vengono mai salvati qui.",
        "# I percorsi relativi sono risolti dalla radice del repository.",
        "",
        f"version = {_toml_scalar(config.version)}",
        "",
    ]

    lines.extend(
        _toml_lines_table(
            "general",
            {
                "currency": config.general.currency,
                "timezone": config.general.timezone,
                "default_market": config.general.default_market,
            },
        )
    )

    lines.extend(
        _toml_lines_table(
            "paths",
            {
                "data_dir": config.paths.data_dir,
                "books_db": config.paths.books_db,
                "games_db": config.paths.games_db,
                "business_db": config.paths.business_db,
                "exports_dir": config.paths.exports_dir,
                "legacy_results": config.paths.legacy_results,
            },
        )
    )

    for name, market in config.markets.items():
        lines.extend(
            _toml_lines_table(
                f"markets.{name}",
                {
                    "enabled": market.enabled,
                    "label": market.label,
                    "pipeline": market.pipeline,
                    "database": market.database,
                    "business_database": market.business_database
                    if market.business_database is not None
                    else "",
                    "min_buyback_price": market.min_buyback_price,
                    "min_gross_margin": market.min_gross_margin,
                    "currency": market.currency,
                },
                comments={
                    "min_buyback_price": "Soglia minima dell'offerta di riacquisto (EUR).",
                    "min_gross_margin": "Margine lordo minimo per considerare un'occasione (EUR).",
                },
            )
        )
        # Normalizza business_database vuoto: lo omettiamo se assente.
        # Il blocco sopra lo ha scritto come stringa vuota; lo correggiamo.
        if market.business_database is None:
            # Rimuovi la riga business_database = "" appena aggiunta.
            for idx in range(len(lines) - 2, -1, -1):
                if lines[idx].startswith("business_database = "):
                    lines.pop(idx)
                    break

        lines.extend(
            _toml_lines_table(
                f"markets.{name}.estimates",
                {
                    "inbound_shipping": market.estimates.inbound_shipping,
                    "outbound_shipping": market.estimates.outbound_shipping,
                    "marketplace_fee_percent": market.estimates.marketplace_fee_percent,
                    "packaging": market.estimates.packaging,
                },
                comments={
                    "inbound_shipping": "Stime usate solo per il margine netto previsto.",
                },
            )
        )

        if market.media is not None:
            media = market.media
            lines.extend(
                _toml_lines_table(
                    f"markets.{name}.media",
                    {
                        "valuation_provider": media.valuation_provider,
                        "item_types": media.item_types,
                        "scrapers": list(media.scrapers),
                        "ebay_category_ids": media.ebay_category_ids or "",
                        "ebay_condition": media.ebay_condition or "",
                        "allow_unknown_item_type": media.allow_unknown_item_type,
                    },
                )
            )
        if market.discovery is not None:
            discovery = market.discovery
            lines.extend(
                _toml_lines_table(
                    f"markets.{name}.discovery",
                    {
                        "source": discovery.source,
                        "item_types": discovery.item_types,
                        "scrapers": list(discovery.scrapers),
                        "ebay_category_ids": discovery.ebay_category_ids or "",
                        "ebay_condition": discovery.ebay_condition or "",
                        "allow_unknown_item_type": discovery.allow_unknown_item_type,
                    },
                )
            )

    integrations = config.integrations
    lines.extend(
        _toml_lines_table(
            "integrations.momox",
            {
                "enabled": integrations.momox.enabled,
                "endpoint": integrations.momox.endpoint,
                "marketplace_id": integrations.momox.marketplace_id,
                "min_delay": integrations.momox.min_delay,
                "max_delay": integrations.momox.max_delay,
                "retries": integrations.momox.retries,
            },
        )
    )
    lines.extend(
        _toml_lines_table(
            "integrations.medimops",
            {
                "enabled": integrations.medimops.enabled,
                "min_delay": integrations.medimops.min_delay,
                "max_delay": integrations.medimops.max_delay,
                "timeout": integrations.medimops.timeout,
                "retries": integrations.medimops.retries,
            },
        )
    )
    lines.extend(
        _toml_lines_table(
            "integrations.ebay",
            {
                "enabled": integrations.ebay.enabled,
                "marketplace_id": integrations.ebay.marketplace_id,
                "environment": integrations.ebay.environment,
                "category_ids": integrations.ebay.category_ids or "",
                "condition": integrations.ebay.condition or "",
                "delay_min": integrations.ebay.delay_min,
                "delay_max": integrations.ebay.delay_max,
            },
        )
    )
    lines.extend(
        _toml_lines_table(
            "integrations.vinted",
            {
                "enabled": integrations.vinted.enabled,
                "domain": integrations.vinted.domain,
                "max_pages": integrations.vinted.max_pages,
                "per_page": integrations.vinted.per_page if integrations.vinted.per_page is not None else 0,
                "request_delay": integrations.vinted.request_delay,
            },
        )
    )
    # vinted.per_page può essere null nel modello; in TOML usiamo 0 come "non impostato".
    if integrations.vinted.per_page is None:
        for idx in range(len(lines) - 2, -1, -1):
            if lines[idx].startswith("per_page = 0"):
                lines[idx] = "# per_page = 96  # omesso: usa il default del client"
                break

    lines.extend(
        _toml_lines_table(
            "integrations.subito",
            {
                "enabled": integrations.subito.enabled,
                "impersonate": integrations.subito.impersonate,
                "timeout": integrations.subito.timeout,
                "max_retries": integrations.subito.max_retries,
                "retry_backoff": integrations.subito.retry_backoff,
                "min_delay": integrations.subito.min_delay,
                "max_delay": integrations.subito.max_delay,
                "category": integrations.subito.category or "",
                "shippable_only": integrations.subito.shippable_only,
            },
        )
    )

    lines.extend(
        _toml_lines_table(
            "business",
            {
                "database": config.business.database,
                "currency": config.business.currency,
                "default_market": config.business.default_market,
            },
        )
    )

    return "\n".join(lines).rstrip() + "\n"


def save_config(config: Config, path: str | Path | None = None) -> Path:
    """Valida e scrive la configurazione su disco in modo atomico."""
    target = config_path(path)
    # Validazione completa tramite round-trip del modello.
    validated = Config.model_validate(config.model_dump())
    # Riapplica i controlli incrociati di load_config su un oggetto Config.
    # Usiamo load_config-like checks estraendoli: più semplice, serializziamo e ricarichiamo.
    payload = dump_config_toml(validated)
    # Verifica che il TOML prodotto sia ricaricabile e valido.
    try:
        parsed = tomllib.loads(payload)
        reloaded = Config.model_validate(parsed)
    except Exception as exc:  # pragma: no cover - difesa
        raise ConfigError(f"Configurazione generata non valida: {exc}") from exc
    # Re-run cross checks by loading through the same path logic? We replicate key checks.
    _validate_cross_config(reloaded, target)

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise
    clear_config_cache()
    return target


def _validate_cross_config(config: Config, target: Path) -> None:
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
