"""Costruisce il registry dei codici partendo dallo snapshot in ``codes/``.

Uso:
    .venv/bin/python scripts/build_code_registry.py --dry-run
    .venv/bin/python scripts/build_code_registry.py --apply

Il dry-run non scrive nulla: stampa i conteggi e alcuni esempi. Con ``--apply``
viene creato/aggiornato ``data/registry/codes.db`` in una singola transazione.
L'apply è idempotente: aggiorna provenienze e date di ultima vista senza
toccare stato, ``next_review_at`` e motivi di scarto già presenti.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from arbitrage.core.identifiers import normalize_identifier

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "codes"
DATABASE = ROOT / "data" / "registry" / "codes.db"
MARKETS = ("books", "cd", "dvd", "games", "vinyl")
EAN_RE = re.compile(r"(?<!\d)\d{9,17}(?!\d)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS identifiers (
    identifier TEXT PRIMARY KEY,
    market TEXT NOT NULL,
    markets TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    sources TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'new',
    next_review_at TEXT,
    discarded_reason TEXT,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS code_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL REFERENCES identifiers(identifier),
    event TEXT NOT NULL,
    source TEXT NOT NULL,
    detail TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_files (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    lines INTEGER NOT NULL,
    codes INTEGER NOT NULL,
    market TEXT NOT NULL,
    imported_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_identifiers_state ON identifiers(state);
CREATE INDEX IF NOT EXISTS idx_identifiers_market ON identifiers(market);
CREATE INDEX IF NOT EXISTS idx_code_events_identifier ON code_events(identifier);
"""


def normalize(value: str) -> str | None:
    try:
        return normalize_identifier(value)
    except (TypeError, ValueError):
        return None


def load_snapshot() -> tuple[list[str], dict[str, dict], dict]:
    manifest = json.loads((SNAPSHOT / "manifest.json").read_text(encoding="utf-8"))
    info: dict[str, dict] = defaultdict(
        lambda: {"markets": set(), "sources": set(), "titles": set()}
    )

    for entry in manifest["source_files"]:
        copy = SNAPSHOT / entry["copy"]
        text = copy.read_text(encoding="utf-8", errors="replace")
        market = entry["market"]
        source = entry["source"]

        for token in set(EAN_RE.findall(text)):
            code = normalize(token)
            if code:
                info[code]["markets"].add(market)
                info[code]["sources"].add(source)

        if "/candidates/" in source and source.endswith(".txt"):
            for line in text.splitlines():
                if "|" not in line:
                    continue
                raw_code, title = line.split("|", 1)
                code = normalize(raw_code.strip())
                if code and title.strip():
                    info[code]["titles"].add(title.strip())

        if source.endswith(".csv"):
            reader = csv.DictReader(io.StringIO(text))
            if reader.fieldnames and "isbn13" in reader.fieldnames:
                for row in reader:
                    code = normalize(row.get("isbn13") or "")
                    title = (row.get("titolo") or "").strip()
                    if code and title:
                        info[code]["titles"].add(title)

    for path in sorted((SNAPSHOT / "from_db").glob("*.txt")):
        market, table = path.stem.split("__", 1)
        for line in path.read_text(encoding="utf-8").splitlines():
            code = normalize(line.strip())
            if code:
                info[code]["markets"].add(market)
                info[code]["sources"].add(f"data/markets/{market}.db:{table}")

    codes = [
        line.strip()
        for line in (SNAPSHOT / "all_codes.txt").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return codes, dict(info), manifest


def classify_market(code: str, markets: set[str]) -> str:
    if code.startswith(("978", "979")):
        return "books"
    media = [market for market in MARKETS if market in markets and market != "books"]
    if media:
        return media[0]
    return "unknown"


def report(codes: list[str], info: dict, manifest: dict) -> None:
    empty: dict = {"markets": set(), "sources": set(), "titles": set()}
    counts = Counter(
        classify_market(code, info.get(code, empty)["markets"]) for code in codes
    )
    with_titles = sum(1 for code in codes if info.get(code, empty)["titles"])
    source_types = Counter()
    for entry in manifest["source_files"]:
        source_types[Path(entry["source"]).name] += entry["codes"]

    print("=== DRY RUN: nessuna scrittura ===")
    print(f"Codici da importare: {len(codes)}")
    print(f"Voci con provenienza: {len(info)}")
    print(f"Con titolo recuperato: {with_titles}")
    print("Per mercato (ISBN 978/979 = books, altri per fonte, resto = unknown):")
    for market in (*MARKETS, "unknown"):
        print(f"  {market}: {counts[market]}")
    print("Fonti principali (occorrenze per file):")
    for name, total in source_types.most_common(6):
        print(f"  {total:6d}  {name}")
    print("Esempi:")
    for code in codes[:5]:
        data = info.get(code, empty)
        print(
            f"  {code} | {classify_market(code, data['markets'])} | "
            f"{len(data['sources'])} fonti | "
            f"{next(iter(sorted(data['titles'])), '')[:50]}"
        )


def apply(codes: list[str], info: dict, manifest: dict) -> None:
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()
    empty: dict = {"markets": set(), "sources": set(), "titles": set()}
    connection = sqlite3.connect(DATABASE)
    try:
        connection.executescript(SCHEMA)
        known = {row[0] for row in connection.execute("SELECT identifier FROM identifiers")}
        with connection:
            for code in codes:
                data = info.get(code, empty)
                markets = data["markets"]
                sources = data["sources"] or {"snapshot/all_codes.txt"}
                connection.execute(
                    """INSERT INTO identifiers
                       (identifier, market, markets, title, sources,
                        first_seen_at, last_seen_at, state)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'new')
                       ON CONFLICT(identifier) DO UPDATE SET
                         market = excluded.market,
                         markets = excluded.markets,
                         sources = excluded.sources,
                         title = CASE WHEN identifiers.title = ''
                                      THEN excluded.title ELSE identifiers.title END,
                         last_seen_at = excluded.last_seen_at""",
                    (
                        code,
                        classify_market(code, markets),
                        ",".join(sorted(markets)) or "unknown",
                        next(iter(sorted(data["titles"])), ""),
                        ",".join(sorted(sources))[:2000],
                        now,
                        now,
                    ),
                )
                if code not in known:
                    connection.execute(
                        """INSERT INTO code_events
                           (identifier, event, source, detail, recorded_at)
                           VALUES (?, 'imported', 'codes/all_codes.txt', ?, ?)""",
                        (code, ",".join(sorted(sources))[:500], now),
                    )
            for entry in manifest["source_files"]:
                connection.execute(
                    """INSERT INTO source_files
                       (path, sha256, bytes, lines, codes, market, imported_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(path) DO UPDATE SET
                         sha256 = excluded.sha256,
                         bytes = excluded.bytes,
                         lines = excluded.lines,
                         codes = excluded.codes,
                         market = excluded.market,
                         imported_at = excluded.imported_at""",
                    (
                        entry["source"],
                        entry["sha256"],
                        entry["bytes"],
                        entry["lines"],
                        entry["codes"],
                        entry["market"],
                        now,
                    ),
                )
        total = connection.execute("SELECT COUNT(*) FROM identifiers").fetchone()[0]
        events = connection.execute("SELECT COUNT(*) FROM code_events").fetchone()[0]
        files = connection.execute("SELECT COUNT(*) FROM source_files").fetchone()[0]
    finally:
        connection.close()
    print(f"Registry aggiornato: {DATABASE.relative_to(ROOT)}")
    print(f"  identifiers: {total}, code_events: {events}, source_files: {files}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Solo conteggi, nessuna scrittura")
    group.add_argument("--apply", action="store_true", help="Scrive/aggiorna il registry SQLite")
    args = parser.parse_args()

    codes, info, manifest = load_snapshot()
    if args.dry_run:
        report(codes, info, manifest)
    else:
        apply(codes, info, manifest)


if __name__ == "__main__":
    main()
