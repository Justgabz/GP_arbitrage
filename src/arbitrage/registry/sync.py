"""Riallineamento del registro dai file grezzi, dai candidati e dai database di mercato.

Serve come rete di sicurezza: importa nel registro ciò che è stato scritto nei
file prima dell'integrazione diretta degli harvester, e ricostruisce il quadro
completo quando serve. È idempotente: rieseguirlo non duplica nulla.
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from arbitrage.core.config import Config
from arbitrage.markets.triage import decide, latest_valuations
from arbitrage.registry.codes import CodeRegistry, RegisterResult

BOOK_TEXT_FILES = (
    "data/estrazione_libri/isbn_potenziali.txt",
    "data/legacy/estrazione_libri/isbn_potenziali.txt",
    "data/legacy/estrazione_libri/isbn_candidates.txt",
    "data/legacy/estrazione_libri/ean_candidates.txt",
)
BOOK_CSV_FILES = ("data/estrazione_libri/isbn_potenziali.csv",)


def _text_pairs(path: Path) -> Iterator[tuple[str, str]]:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        code, _, title = line.partition("|")
        yield code.strip(), title.strip()


def _csv_pairs(path: Path) -> Iterator[tuple[str, str]]:
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames or "isbn13" not in reader.fieldnames:
            return
        for row in reader:
            yield (row.get("isbn13") or "").strip(), (row.get("titolo") or "").strip()


def sync_registry(config: Config, registry: CodeRegistry) -> list[dict[str, object]]:
    """Importa tutte le fonti note. Non committa: lo decide il chiamante."""
    root = config.paths.data_dir.parent
    results: list[RegisterResult] = []

    for relative in BOOK_TEXT_FILES:
        path = root / relative
        if path.is_file():
            results.append(
                registry.register(_text_pairs(path), market="books", source=f"file:{relative}")
            )
    for relative in BOOK_CSV_FILES:
        path = root / relative
        if path.is_file():
            results.append(
                registry.register(_csv_pairs(path), market="books", source=f"file:{relative}")
            )

    for name in config.markets:
        candidates = config.paths.data_dir / "candidates" / name / "medimops.txt"
        if candidates.is_file():
            results.append(
                registry.register(
                    _text_pairs(candidates),
                    market=name,
                    source=f"file:{candidates.relative_to(root).as_posix()}",
                )
            )
        database = config.market_database(name)
        if database.is_file():
            results.append(
                registry.register(
                    _db_candidates(database),
                    market=name,
                    source=f"db:{name}.harvest_candidates",
                )
            )
            results.append(
                registry.register(
                    ((row["identifier"], row["title"]) for row in latest_valuations(database)),
                    market=name,
                    source=f"db:{name}.valuations",
                )
            )

    return [result.as_dict() for result in results]


def _db_candidates(database: Path) -> Iterator[tuple[str, str]]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        for identifier, title in connection.execute(
            "SELECT identifier, COALESCE(title, '') FROM harvest_candidates"
        ):
            yield identifier, title
    finally:
        connection.close()


def apply_triage(config: Config, registry: CodeRegistry) -> dict[str, object]:
    """Calcola lo stato di triage dalle valutazioni e lo scrive nel registro.

    Scrive solo i cambiamenti, con un evento ``triaged``. Lo stato ``discarded``
    è manuale e non viene mai sovrascritto. Non committa.
    """
    planned: list[tuple[str, str, str, str, str]] = []
    for name in config.markets:
        settings = config.market(name)
        for row in latest_valuations(config.market_database(name)):
            decision = decide(
                status=row["status"],
                price_eur=row["price_eur"],
                min_buyback_price=settings.min_buyback_price,
                checked_at=row["checked_at"],
                settings=config.triage,
            )
            planned.append(
                (
                    row["identifier"],
                    name,
                    decision.state,
                    decision.review_after.isoformat(),
                    decision.reason,
                )
            )

    current = {
        row["identifier"]: (row["state"], row["market"])
        for row in registry.connection.execute("SELECT identifier, state, market FROM identifiers")
    }
    summary = {
        "evaluated": len(planned),
        "unchanged": 0,
        "changed": 0,
        "protected": 0,
        "other_market": 0,
        "missing": 0,
        "transitions": {},
    }
    now = datetime.now(timezone.utc).isoformat()
    transitions: dict[str, int] = {}
    for identifier, market, state, review_after, reason in planned:
        if identifier not in current:
            summary["missing"] += 1
            continue
        old_state, registry_market = current[identifier]
        if registry_market not in (market, "unknown"):
            summary["other_market"] += 1
            continue
        if old_state == "discarded":
            summary["protected"] += 1
            continue
        if old_state == state:
            summary["unchanged"] += 1
            continue
        summary["changed"] += 1
        key = f"{old_state} -> {state}"
        transitions[key] = transitions.get(key, 0) + 1
        registry.connection.execute(
            "UPDATE identifiers SET state = ?, next_review_at = ? WHERE identifier = ?",
            (state, review_after, identifier),
        )
        registry.connection.execute(
            """INSERT INTO code_events (identifier, event, source, detail, recorded_at)
               VALUES (?, 'triaged', 'registry.apply_triage', ?, ?)""",
            (identifier, f"{old_state} -> {state}: {reason}", now),
        )
    summary["transitions"] = transitions
    return summary


__all__ = ["apply_triage", "sync_registry"]
