"""Helper condivisi dai comandi CLI."""

from __future__ import annotations

import json
import os
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from arbitrage.core.config import PROJECT_ROOT, Config, ConfigError, load_config
from arbitrage.storage.business import BusinessDatabase
from arbitrage.storage.market import MarketDatabase

LEGACY_ENV = PROJECT_ROOT / ".env"


def load_environment() -> None:
    """Carica le credenziali legacy senza stamparle né copiarle."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    if LEGACY_ENV.is_file():
        load_dotenv(LEGACY_ENV, override=False)


def project_config(path: str | Path | None = None) -> Config:
    return load_config(path)


def market_database(config: Config, market: str | None = None) -> MarketDatabase:
    return MarketDatabase(config.market_database(market)).initialize()


def business_database(config: Config, market: str | None = None) -> BusinessDatabase:
    return BusinessDatabase(config.business_database(market)).initialize()


def parse_date(value: str | None) -> date:
    if not value:
        return date.today()
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Data non valida (formato AAAA-MM-GG): {value}") from exc


def parse_money(value: str, *, name: str = "importo") -> Decimal:
    try:
        amount = Decimal(value.replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{name} non valido: {value}") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{name} deve essere un numero non negativo")
    return amount.quantize(Decimal("0.01"))


def print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def resolve_export_dir(
    config: Config, market: str, override: str | Path | None
) -> Path:
    if override is not None:
        return Path(override).expanduser().resolve()
    return (config.paths.exports_dir / market).resolve()


def env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


__all__ = [
    "ConfigError",
    "business_database",
    "env_flag",
    "load_environment",
    "market_database",
    "parse_date",
    "parse_money",
    "print_json",
    "project_config",
    "resolve_export_dir",
]
