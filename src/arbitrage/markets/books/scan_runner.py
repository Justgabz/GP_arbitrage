"""Esecuzione di uno scan libri riusabile da CLI e dashboard.

Centralizza la costruzione della pipeline (valutazione, scraper, regole ed
export) così l'interfaccia web e la riga di comando non duplicano logica.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from arbitrage.core.config import Config, PROJECT_ROOT
from arbitrage.core.identifiers import normalize_identifier
from arbitrage.core.models import Candidate
from arbitrage.markets.books.pipeline import BooksPipeline, ScanReport
from arbitrage.markets.books.rules import BookRules, CostEstimates
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.storage.market import MarketDatabase


@dataclass
class ScanOptions:
    market: str = "books"
    reevaluate: bool = False
    ignore_triage: bool = False
    retry_errors: bool = False
    force: bool = False
    limit: int = 200
    scrapers: list[str] | None = None
    min_price: str | None = None
    no_export: bool = False
    export_dir: str | None = None


@dataclass
class ScanResult:
    market: str
    database: str
    counts: dict[str, int] = field(default_factory=dict)
    opportunities: list[dict[str, Any]] = field(default_factory=list)
    exports: dict[str, str] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)


def _load_environment() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    env_path = PROJECT_ROOT / ".env"
    if env_path.is_file():
        load_dotenv(env_path, override=False)


def parse_candidates_text(text: str) -> list[Candidate]:
    candidates: list[Candidate] = []
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" in line:
            raw_identifier, title = (part.strip() for part in line.split("|", maxsplit=1))
        else:
            raw_identifier, title = line, ""
        identifier = normalize_identifier(raw_identifier)
        if identifier is None:
            continue
        if identifier in seen:
            continue
        seen.add(identifier)
        candidates.append(Candidate(identifier=identifier, title=title))
    return candidates


def _valuation_service(config: Config, database: MarketDatabase, options: ScanOptions):
    market = config.market(options.market)
    if options.min_price not in (None, ""):
        minimum = Decimal(str(options.min_price)).quantize(Decimal("0.01"))
    else:
        minimum = Decimal(str(market.min_buyback_price)).quantize(Decimal("0.01"))
    from arbitrage.integrations.buyback.momox import MomoxClient

    settings = config.integrations.momox
    provider = MomoxClient(
        endpoint=settings.endpoint,
        marketplace_id=settings.marketplace_id,
        min_delay=settings.min_delay,
        max_delay=settings.max_delay,
        retries=settings.retries,
    )
    service = BookValuationService(
        database,
        provider,
        min_price=minimum,
        progress=lambda _: None,
        triage=None if options.ignore_triage else config.triage,
    )
    return service


def _scrapers(config: Config, requested: list[str] | None) -> dict[str, Any]:
    settings = config.integrations
    scrapers: dict[str, Any] = {}
    names = requested
    if names is None:
        names = [
            name
            for name in ("ebay", "vinted", "subito")
            if getattr(settings, name).enabled
        ]
    for name in (names or []):
        if name == "ebay" and (requested is not None or settings.ebay.enabled):
            from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper

            scrapers["ebay"] = EbayBrowseScraper(
                marketplace_id=settings.ebay.marketplace_id,
                environment=settings.ebay.environment,
                delay_range=(settings.ebay.delay_min, settings.ebay.delay_max),
            )
        elif name == "vinted" and (requested is not None or settings.vinted.enabled):
            from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper

            scrapers["vinted"] = VintedBrowseScraper(
                domain=settings.vinted.domain,
                max_pages=settings.vinted.max_pages,
                per_page=settings.vinted.per_page,
                request_delay=settings.vinted.request_delay,
            )
        elif name == "subito" and (requested is not None or settings.subito.enabled):
            from arbitrage.integrations.marketplaces.subito import (
                BOOKS_CATEGORY_ID,
                SubitoBrowseScraper,
            )

            # Mercato libri: ricerca rigorosa solo per ISBN e categoria libri (38),
            # senza imporre la categoria globalmente agli altri mercati (giochi/media).
            scrapers["subito"] = SubitoBrowseScraper.from_settings(
                settings.subito,
                isbn_only=True,
                default_category=BOOKS_CATEGORY_ID,
            )
    return scrapers


def run_scan(
    config: Config,
    options: ScanOptions,
    input_text: str,
    *,
    progress: Callable[[str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> ScanResult:
    _load_environment()
    if options.limit < 1:
        raise ValueError("limit deve essere almeno 1")

    database = MarketDatabase(config.market_database(options.market)).initialize()
    service = _valuation_service(config, database, options)
    emit = progress or (lambda _message: None)
    service._progress = emit
    scrapers = _scrapers(config, options.scrapers)
    if not scrapers:
        raise ValueError("Nessuno scraper abilitato: seleziona ebay, vinted o subito")

    market = config.market(options.market)
    estimates = market.estimates
    rules = BookRules(
        min_gross_margin=Decimal(str(market.min_gross_margin)).quantize(Decimal("0.01")),
        estimates=CostEstimates.from_values(
            inbound_shipping=estimates.inbound_shipping,
            outbound_shipping=estimates.outbound_shipping,
            marketplace_fee_percent=estimates.marketplace_fee_percent,
            packaging=estimates.packaging,
        ),
        currency=market.currency,
    )

    if options.no_export:
        export_dir = None
    elif options.export_dir:
        export_dir = Path(options.export_dir).expanduser().resolve()
    else:
        export_dir = config.paths.exports_dir / options.market

    pipeline = BooksPipeline(
        database,
        service,
        scrapers,
        rules,
        export_dir=export_dir,
        progress=emit,
    )
    candidates = parse_candidates_text(input_text)
    total = len(candidates)

    def tracked(items):
        for index, candidate in enumerate(items, start=1):
            if is_cancelled is not None and is_cancelled():
                raise RuntimeError("Scan annullato dall'utente.")
            emit(f"[{index}/{total}] Valutazione {candidate.identifier}...")
            yield candidate

    report: ScanReport = pipeline.run(
        tracked(candidates),
        reevaluate=options.reevaluate,
        retry_errors=options.retry_errors,
        force=options.force,
        limit=options.limit,
        export=not options.no_export,
    )

    result = ScanResult(
        market=options.market,
        database=str(database.path),
        counts=dict(report.counts),
        opportunities=list(report.opportunities),
        exports=dict(report.exports),
        log=[],
    )
    return result
