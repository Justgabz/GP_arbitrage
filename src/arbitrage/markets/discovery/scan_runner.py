"""Costruzione ed esecuzione del secondo scan, generico e multi-mercato.

La pipeline libri storica resta in ``markets/books`` e non viene toccata.
Qui si riutilizza il motore media con parametri dedicati: questo permette di
valutare libri provenienti da Medimops scrivendo però nello stesso DB books,
evidentando eventuali duplicati rispetto ai 10.000 ISBN dello scan legacy.

Il nome CLI del comando è ``scan2``; l'alias ``discovery`` è disponibile per
chi preferisce il termine architetturale.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from arbitrage.core.config import Config, MediaSettings, PROJECT_ROOT
from arbitrage.markets.books.rules import BookRules, CostEstimates
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.markets.media.pipeline import MediaPipeline, MediaScanReport
from arbitrage.markets.media.scan_runner import parse_candidates_text
from arbitrage.markets.media.sources import EbayMediaSource
from arbitrage.storage.market import MarketDatabase


@dataclass
class DiscoveryScanOptions:
    """Opzioni del secondo scan. La forma è allineata a MediaScanOptions."""

    market: str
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
class DiscoveryScanResult:
    market: str
    pipeline: str
    source: str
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


def discovery_settings(config: Config, market_name: str) -> MediaSettings:
    """Restituisce i parametri del secondo scan per il mercato richiesto.

    I mercati libri hanno una sezione ``discovery`` dedicata, così la pipeline
    books esistente resta invariata. I mercati media riutilizzano ``media``,
    eventualmente sovrascritta da una sezione ``discovery``.
    """
    market = config.market(market_name)
    settings = market.discovery or market.media
    if settings is None:
        raise ValueError(
            f"Il mercato '{market_name}' non ha parametri per lo scan discovery: "
            f"configura [markets.{market_name}.discovery]"
        )
    return settings


def build_provider(config: Config, market_name: str):
    """Costruisce il provider di valutazione configurato (oggi Momox)."""
    settings = discovery_settings(config, market_name)
    name = settings.valuation_provider
    if name == "momox":
        from arbitrage.integrations.buyback.momox import MomoxClient

        momox = config.integrations.momox
        return MomoxClient(
            endpoint=momox.endpoint,
            marketplace_id=momox.marketplace_id,
            min_delay=momox.min_delay,
            max_delay=momox.max_delay,
            retries=momox.retries,
        )
    raise ValueError(
        f"Provider di valutazione '{name}' non implementato per lo scan discovery "
        f"del mercato '{market_name}'. Valori supportati: momox."
    )


def build_valuation_service(
    config: Config,
    database: MarketDatabase,
    market_name: str,
    *,
    min_price: str | Decimal | None = None,
    progress: Callable[[str], None] | None = None,
    ignore_triage: bool = False,
) -> BookValuationService:
    market = config.market(market_name)
    discovery_settings(config, market_name)
    minimum = Decimal(str(min_price if min_price is not None else market.min_buyback_price))
    return BookValuationService(
        database,
        build_provider(config, market_name),
        min_price=minimum.quantize(Decimal("0.01")),
        progress=progress,
        triage=None if ignore_triage else config.triage,
    )


def build_scrapers(
    config: Config, market_name: str, requested: list[str] | None = None
) -> dict[str, Any]:
    settings = discovery_settings(config, market_name)
    integrations = config.integrations
    names = requested or settings.scrapers
    scrapers: dict[str, Any] = {}
    for name in names:
        if name == "ebay" and (requested is not None or integrations.ebay.enabled):
            from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper

            scraper = EbayBrowseScraper(
                marketplace_id=integrations.ebay.marketplace_id,
                environment=integrations.ebay.environment,
                delay_range=(integrations.ebay.delay_min, integrations.ebay.delay_max),
            )
            scrapers["ebay"] = EbayMediaSource(
                scraper,
                category_ids=settings.ebay_category_ids,
                condition=settings.ebay_condition,
            )
        elif name == "vinted" and (requested is not None or integrations.vinted.enabled):
            from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper

            scrapers["vinted"] = VintedBrowseScraper(
                domain=integrations.vinted.domain,
                max_pages=integrations.vinted.max_pages,
                per_page=integrations.vinted.per_page,
                request_delay=integrations.vinted.request_delay,
            )
        elif name == "subito" and (requested is not None or integrations.subito.enabled):
            from arbitrage.integrations.marketplaces.subito import SubitoBrowseScraper

            scrapers["subito"] = SubitoBrowseScraper.from_settings(integrations.subito)
    return scrapers


def build_rules(config: Config, market_name: str) -> BookRules:
    discovery_settings(config, market_name)
    market = config.market(market_name)
    estimates = market.estimates
    return BookRules(
        min_gross_margin=Decimal(str(market.min_gross_margin)).quantize(Decimal("0.01")),
        estimates=CostEstimates.from_values(
            inbound_shipping=estimates.inbound_shipping,
            outbound_shipping=estimates.outbound_shipping,
            marketplace_fee_percent=estimates.marketplace_fee_percent,
            packaging=estimates.packaging,
        ),
        currency=market.currency,
    )


def run_discovery_scan(
    config: Config,
    options: DiscoveryScanOptions,
    input_text: str,
    *,
    progress: Callable[[str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> DiscoveryScanResult:
    """Esegue il secondo scan su un mercato configurato.

    Per ``books`` il database è ``config.market_database('books')``: nessun
    database parallelo, quindi nessuna duplicazione dei libri già valutati.
    """
    _load_environment()
    if options.limit < 1:
        raise ValueError("limit deve essere almeno 1")
    settings = discovery_settings(config, options.market)
    database = MarketDatabase(config.market_database(options.market)).initialize()
    emit = progress or (lambda _message: None)
    valuation = build_valuation_service(
        config,
        database,
        options.market,
        min_price=options.min_price,
        progress=emit,
        ignore_triage=options.ignore_triage,
    )
    scrapers = build_scrapers(config, options.market, options.scrapers)
    if not scrapers:
        raise ValueError("Nessuno scraper abilitato: seleziona ebay o vinted")

    if options.no_export:
        export_dir = None
    elif options.export_dir:
        export_dir = Path(options.export_dir).expanduser().resolve()
    else:
        export_dir = config.paths.exports_dir / options.market

    pipeline = MediaPipeline(
        database,
        valuation,
        scrapers,
        build_rules(config, options.market),
        allowed_item_types=settings.item_types,
        allow_unknown_item_type=settings.allow_unknown_item_type,
        export_dir=export_dir,
        progress=emit,
    )
    candidates = parse_candidates_text(input_text)
    total = len(candidates)

    def tracked(items):
        for index, candidate in enumerate(items, start=1):
            if is_cancelled is not None and is_cancelled():
                raise RuntimeError("Scan annullato dall'utente.")
            emit(f"[{index}/{total}] Discovery {candidate.identifier}...")
            yield candidate

    report: MediaScanReport = pipeline.run(
        tracked(candidates),
        reevaluate=options.reevaluate,
        retry_errors=options.retry_errors,
        force=options.force,
        limit=options.limit,
        export=not options.no_export,
    )
    return DiscoveryScanResult(
        market=options.market,
        pipeline="discovery",
        source=settings.source,
        database=str(database.path),
        counts=dict(report.counts),
        opportunities=list(report.opportunities),
        exports=dict(report.exports),
        log=[],
    )


__all__ = [
    "DiscoveryScanOptions",
    "DiscoveryScanResult",
    "build_provider",
    "build_rules",
    "build_scrapers",
    "build_valuation_service",
    "discovery_settings",
    "run_discovery_scan",
]
