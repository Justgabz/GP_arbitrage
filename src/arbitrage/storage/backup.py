"""Backup coerenti dei database SQLite tramite l'API di SQLite.

Il backup usa ``Connection.backup`` invece di copiare i file: SQLite produce una
copia consistente anche in presenza di ``-wal`` e ``-shm``. Il file di
destinazione viene scritto in una posizione temporanea e poi spostato, così un
backup interrotto non lascia un database a metà.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from arbitrage.core.config import Config


class BackupError(RuntimeError):
    """Backup non eseguibile."""


def default_backup_dir(config: Config) -> Path:
    return config.paths.data_dir / "backups"


def backup_database(source: str | Path, destination: str | Path) -> Path:
    """Copia ``source`` in ``destination`` leggendo uno snapshot consistente."""
    source_path = Path(source)
    destination_path = Path(destination)
    if not source_path.is_file():
        raise BackupError(f"Database non trovato: {source_path}")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    if source_path.resolve() == destination_path.resolve():
        raise BackupError("Origine e destinazione del backup coincidono")

    fd, temporary = tempfile.mkstemp(
        dir=destination_path.parent,
        prefix=f".{destination_path.name}.",
        suffix=".tmp",
    )
    os.close(fd)
    try:
        with closing(sqlite3.connect(source_path, timeout=30)) as source_connection:
            with closing(sqlite3.connect(temporary)) as target_connection:
                source_connection.backup(target_connection)
        os.replace(temporary, destination_path)
    except sqlite3.Error as exc:
        raise BackupError(f"Backup di {source_path} non riuscito: {exc}") from exc
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return destination_path


def backup_paths(config: Config) -> list[Path]:
    """Percorsi dei database configurati, senza duplicati e in ordine stabile."""
    paths: list[Path] = []
    seen: set[Path] = set()
    business_paths = (
        tuple(config.business_database(name) for name in config.markets)
        if config.uses_isolated_business
        else (config.business.database,)
    )
    candidates: Iterable[Path] = [
        *(settings.database for settings in config.markets.values()),
        *business_paths,
    ]
    for candidate in candidates:
        resolved = Path(candidate).resolve()
        if resolved not in seen:
            seen.add(resolved)
            paths.append(resolved)
    return paths


def backup_databases(
    paths: Iterable[str | Path],
    destination_dir: str | Path,
    *,
    timestamp: datetime | None = None,
    names: dict[Path, str] | None = None,
) -> dict[str, Any]:
    """Backup di più database in una directory, con un unico timestamp."""
    moment = (timestamp or datetime.now(timezone.utc)).astimezone(timezone.utc)
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    target = Path(destination_dir)
    target.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for raw_path in paths:
        source = Path(raw_path).resolve()
        if source in seen:
            continue
        seen.add(source)
        if not source.is_file():
            items.append(
                {
                    "source": str(source),
                    "status": "missing",
                    "reason": "il file non esiste",
                }
            )
            continue
        backup_name = (names or {}).get(source, source.stem)
        destination = target / f"{backup_name}-{stamp}.db"
        backup_database(source, destination)
        items.append(
            {
                "source": str(source),
                "destination": str(destination),
                "status": "created",
                "size_bytes": destination.stat().st_size,
            }
        )
    return {
        "timestamp": moment.isoformat(),
        "directory": str(target),
        "items": items,
        "created": sum(1 for item in items if item["status"] == "created"),
        "missing": sum(1 for item in items if item["status"] == "missing"),
    }


def backup_config(
    config: Config,
    destination_dir: str | Path | None = None,
    *,
    timestamp: datetime | None = None,
) -> dict[str, Any]:
    names: dict[Path, str] | None = None
    if config.uses_isolated_business:
        names = {}
        for name, settings in config.markets.items():
            names[settings.database.resolve()] = f"{name}-market"
            names[config.business_database(name).resolve()] = f"{name}-business"
    return backup_databases(
        backup_paths(config),
        destination_dir or default_backup_dir(config),
        timestamp=timestamp,
        names=names,
    )


def backup_overview(config: Config, destination_dir: str | Path | None = None) -> dict[str, Any]:
    """Elenca i backup presenti senza crearne di nuovi."""
    directory = Path(destination_dir or default_backup_dir(config))
    items: list[dict[str, Any]] = []
    if directory.is_dir():
        for path in directory.glob("*.db"):
            if not path.is_file():
                continue
            stat = path.stat()
            items.append(
                {
                    "name": path.name,
                    "path": str(path),
                    "size_bytes": stat.st_size,
                    "modified_at": datetime.fromtimestamp(
                        stat.st_mtime, timezone.utc
                    ).isoformat(),
                }
            )
    items.sort(key=lambda item: item["modified_at"], reverse=True)
    return {
        "directory": str(directory),
        "exists": directory.is_dir(),
        "count": len(items),
        "items": items,
        "latest": items[0] if items else None,
    }


__all__ = [
    "BackupError",
    "backup_config",
    "backup_database",
    "backup_databases",
    "backup_overview",
    "backup_paths",
    "default_backup_dir",
]
