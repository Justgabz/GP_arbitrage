"""Orchestrazione dei cataloghi esterni verso i database di mercato.

Il client Medimops produce identificatori; questo modulo decide dove salvarli.
La regola è rigida e non dipende dal nome del file di output:

- libri  -> ``data/markets/books.db`` e ``data/candidates/books/medimops.txt``
- CD     -> ``data/markets/cd.db``    e ``data/candidates/cd/medimops.txt``
- DVD    -> ``data/markets/dvd.db``   e ``data/candidates/dvd/medimops.txt``
- giochi -> ``data/markets/games.db`` e ``data/candidates/games/medimops.txt``

Ogni database è aperto singolarmente: nessuna pipeline riceve due mercati
contemporaneamente. I file ``medimops.txt`` sono un export derivato, nel formato
``EAN | Titolo`` accettato dai comandi ``value`` e ``media value``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from arbitrage.core.config import Config
from arbitrage.core.identifiers import normalize_identifier
from arbitrage.integrations.catalogs.medimops import (
    CatalogItem,
    CatalogRun,
    CatalogTarget,
    HarvestStats,
    MedimopsCatalogClient,
    harvest_catalogs,
)
from arbitrage.registry import register_codes
from arbitrage.storage.market import MarketDatabase

SOURCE = "medimops"


@dataclass
class MedimopsHarvestOptions:
    limit: int = 0
    batch_size: int = 100
    max_pages: int = 0
    write_files: bool = True


@dataclass
class MarketHarvestStats:
    market: str
    database: str
    candidate_file: str | None
    catalogs: list[str] = field(default_factory=list)
    new_items: int = 0


@dataclass
class MedimopsHarvestResult:
    stats: HarvestStats
    catalogs: list[CatalogRun]
    markets: dict[str, MarketHarvestStats]


class CandidateFile:
    """File ``EAN | Titolo`` append-only, con deduplica per identificatore."""

    def __init__(self, path: Path, *, market: str) -> None:
        self.path = path
        self.market = market
        self.codes: set[str] = set()
        self._pending: list[tuple[str, str]] = []
        self._load_existing()
        self._ensure_file()

    def _ensure_file(self) -> None:
        if self.path.exists():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            f"# Medimops - candidati per il mercato {self.market}\n",
            encoding="utf-8",
        )

    def _load_existing(self) -> None:
        if not self.path.exists():
            return
        try:
            content = self.path.read_text(encoding="utf-8")
        except OSError:
            return
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            raw_identifier = line.split("|", maxsplit=1)[0].strip()
            identifier = normalize_identifier(raw_identifier)
            if identifier is not None:
                self.codes.add(identifier)

    def seed(self, rows: Sequence[dict[str, object]]) -> None:
        """Aggiunge i candidati già salvati nel database ma assenti dal file."""
        for row in rows:
            identifier = normalize_identifier(str(row.get("identifier", "")))
            if identifier is None or identifier in self.codes:
                continue
            title = str(row.get("title") or "")
            self.add(identifier, title)

    def add(self, identifier: str, title: str = "") -> bool:
        if identifier in self.codes:
            return False
        self.codes.add(identifier)
        self._pending.append((identifier, title))
        return True

    def flush(self) -> int:
        if not self._pending:
            return 0

        self.path.parent.mkdir(parents=True, exist_ok=True)
        has_content = self.path.exists() and self.path.stat().st_size > 0

        with self.path.open("a", encoding="utf-8") as handle:
            if not has_content:
                handle.write(
                    f"# Medimops - candidati per il mercato {self.market}\n"
                )
            for identifier, title in self._pending:
                clean_title = " ".join(title.replace("|", "/").split())
                line = (
                    f"{identifier} | {clean_title}"
                    if clean_title
                    else identifier
                )
                handle.write(line + "\n")

        written = len(self._pending)
        self._pending.clear()
        return written


def _validate_targets(config: Config, targets: Sequence[CatalogTarget]) -> None:
    if not targets:
        raise ValueError("nessun catalogo Medimops selezionato")
    for target in targets:
        market = config.market(target.market)
        if not market.enabled:
            raise ValueError(
                f"Il mercato '{target.market}' richiesto dal catalogo "
                f"'{target.key}' è disabilitato nella configurazione"
            )
        expected_pipeline = "books" if target.category == "books" else "media"
        if market.pipeline != expected_pipeline:
            raise ValueError(
                f"Il catalogo '{target.key}' ({target.category}) richiede il "
                f"mercato '{target.market}' con pipeline {expected_pipeline}, "
                f"ma è configurata '{market.pipeline}'"
            )


def _candidate_path(config: Config, market: str) -> Path:
    return config.paths.data_dir / "candidates" / market / f"{SOURCE}.txt"


def export_candidate_files(
    config: Config, markets: Sequence[str] | None = None
) -> dict[str, str]:
    """Ricrea i file ``medimops.txt`` dai candidati già presenti nei DB.

    È un'operazione derivata e sicura: legge i database in sola lettura e
    riscrive solo i file ``EAN | Titolo``. I codici restano nei database, quindi
    questa funzione può essere ripetuta quando serve senza perdere dati.
    """
    names = list(markets) if markets is not None else list(config.markets)
    paths: dict[str, str] = {}
    for name in names:
        settings = config.market(name)
        path = _candidate_path(config, name)
        writer = CandidateFile(path, market=name)
        rows: list[dict[str, object]] = []
        if settings.database.is_file():
            database = MarketDatabase(settings.database, read_only=True)
            rows = [
                row
                for row in database.harvest_candidates()
                if str(row.get("source", "")) == SOURCE
            ]
        writer.seed(rows)
        writer.flush()
        paths[name] = str(path)
    return paths


def run_medimops_harvest(
    config: Config,
    targets: Sequence[CatalogTarget],
    *,
    options: MedimopsHarvestOptions | None = None,
    client: MedimopsCatalogClient | None = None,
    progress: Callable[[str], None] | None = None,
) -> MedimopsHarvestResult:
    """Esegue il crawl e salva ogni codice esclusivamente nel suo mercato."""
    options = options or MedimopsHarvestOptions()
    if options.limit < 0:
        raise ValueError("limit non può essere negativo")
    if options.batch_size <= 0:
        raise ValueError("batch_size deve essere maggiore di zero")
    if options.max_pages < 0:
        raise ValueError("max_pages non può essere negativo")

    _validate_targets(config, targets)
    emit = progress or (lambda _message: None)

    if client is None:
        settings = config.integrations.medimops
        client = MedimopsCatalogClient(
            min_delay=settings.min_delay,
            max_delay=settings.max_delay,
            timeout=settings.timeout,
            retries=settings.retries,
            progress=emit,
        )

    markets: list[str] = []
    for target in targets:
        if target.market not in markets:
            markets.append(target.market)

    databases: dict[str, MarketDatabase] = {}
    writers: dict[str, CandidateFile] = {}
    known: dict[str, set[str]] = {}
    market_stats: dict[str, MarketHarvestStats] = {}

    for market in markets:
        database = MarketDatabase(config.market_database(market)).initialize()
        rows = database.harvest_candidates()
        databases[market] = database
        known[market] = {
            str(row["identifier"])
            for row in rows
            if row.get("identifier") is not None
        }

        path = _candidate_path(config, market) if options.write_files else None
        writer = CandidateFile(path, market=market) if path is not None else None
        if writer is not None:
            writer.seed(
                [row for row in rows if str(row.get("source", "")) == SOURCE]
            )
            writer.flush()
            writers[market] = writer

        market_stats[market] = MarketHarvestStats(
            market=market,
            database=str(database.path),
            candidate_file=str(path) if path is not None else None,
            catalogs=[target.key for target in targets if target.market == market],
        )

    def accept(
        target: CatalogTarget, item: CatalogItem, identifier: str
    ) -> bool:
        market = target.market
        if identifier in known[market]:
            return False

        notes_parts = [f"categoria={item.category}", f"catalogo={target.key}"]
        if item.brand:
            notes_parts.append(f"marca={item.brand}")
        if item.asin_or_id:
            notes_parts.append(f"medimops_id={item.asin_or_id}")
        if target.profit_hint:
            notes_parts.append(f"profit_hint={target.profit_hint}")
        if target.min_list_price is not None:
            notes_parts.append(f"min_list_price={target.min_list_price:.2f}")

        databases[market].save_harvest_candidate(
            identifier,
            title=item.title,
            source=SOURCE,
            source_url=item.product_url,
            list_price=item.price,
            notes="; ".join(notes_parts),
        )
        known[market].add(identifier)
        register_codes(
            [(identifier, item.title)],
            market=market,
            source=f"harvest:{SOURCE}",
            path=config.paths.data_dir / "registry" / "codes.db",
        )
        writer = writers.get(market)
        if writer is not None:
            writer.add(identifier, item.title)
        market_stats[market].new_items += 1
        return True

    outcome = None
    try:
        outcome = harvest_catalogs(
            client,
            targets,
            accept,
            limit=options.limit,
            batch_size=options.batch_size,
            max_pages=options.max_pages,
            progress=emit,
        )
    finally:
        for writer in writers.values():
            writer.flush()

    if outcome is None:
        raise RuntimeError("harvest Medimops interrotto prima del risultato")
    return MedimopsHarvestResult(
        stats=outcome.stats,
        catalogs=outcome.catalogs,
        markets=market_stats,
    )


__all__ = [
    "CandidateFile",
    "MarketHarvestStats",
    "MedimopsHarvestOptions",
    "MedimopsHarvestResult",
    "export_candidate_files",
    "run_medimops_harvest",
]
