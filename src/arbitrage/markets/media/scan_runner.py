"""Costruzione ed esecuzione della pipeline media per CLI e dashboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from arbitrage.core.config import Config, MediaSettings, PROJECT_ROOT
from arbitrage.core.identifiers import normalize_identifier
from arbitrage.core.models import Candidate
from arbitrage.markets.books.rules import BookRules, CostEstimates
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.markets.media.pipeline import MediaPipeline, MediaScanReport
from arbitrage.markets.media.sources import EbayMediaSource
from arbitrage.storage.market import MarketDatabase


@dataclass
class MediaScanOptions:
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
class MediaScanResult:
    market: str
    pipeline: str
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


def media_settings(config: Config, market_name: str) -> MediaSettings:
    market = config.market(market_name)
    if market.pipeline != "media" or market.media is None:
        raise ValueError(f"Il mercato '{market_name}' non usa la pipeline media")
    return market.media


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
        if identifier is None or identifier in seen:
            continue
        seen.add(identifier)
        candidates.append(Candidate(identifier=identifier, title=title))
    return candidates


def build_provider(config: Config, market_name: str):
    """Restituisce il provider di valutazione configurato per il mercato.

    Punto di estensione per un eventuale provider di riacquisto Medimops (la
    sorgente cataloghi è separata, in ``integrations/catalogs/medimops.py``):
    implementare ``integrations/buyback/medimops.py`` come ``BuybackProvider`` e
    aggiungere qui il ramo corrispondente. La pipeline media riceve solo
    ``BuybackQuote`` e non conosce il provider concreto.
    """
    media = media_settings(config, market_name)
    name = media.valuation_provider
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
        f"Provider di valutazione '{name}' non implementato per il mercato "
        f"'{market_name}'. Valori supportati: momox."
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
    settings = config.market(market_name)
    media_settings(config, market_name)
    minimum = Decimal(str(min_price if min_price is not None else settings.min_buyback_price))
    provider = build_provider(config, market_name)
    return BookValuationService(
        database,
        provider,
        min_price=minimum.quantize(Decimal("0.01")),
        progress=progress,
        triage=None if ignore_triage else config.triage,
    )


def build_scrapers(
    config: Config, market_name: str, requested: list[str] | None = None
) -> dict[str, Any]:
    media = media_settings(config, market_name)
    settings = config.integrations
    names = requested or media.scrapers
    scrapers: dict[str, Any] = {}
    for name in names:
        if name == "ebay" and (requested is not None or settings.ebay.enabled):
            from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper

            scraper = EbayBrowseScraper(
                marketplace_id=settings.ebay.marketplace_id,
                environment=settings.ebay.environment,
                delay_range=(settings.ebay.delay_min, settings.ebay.delay_max),
            )
            scrapers["ebay"] = EbayMediaSource(
                scraper,
                category_ids=media.ebay_category_ids,
                condition=media.ebay_condition,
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
            from arbitrage.integrations.marketplaces.subito import SubitoBrowseScraper

            scrapers["subito"] = SubitoBrowseScraper.from_settings(settings.subito)
    return scrapers


def build_rules(config: Config, market_name: str) -> BookRules:
    media_settings(config, market_name)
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


def run_media_scan(
    config: Config,
    options: MediaScanOptions,
    input_text: str,
    *,
    progress: Callable[[str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> MediaScanResult:
    _load_environment()
    if options.limit < 1:
        raise ValueError("limit deve essere almeno 1")
    media = media_settings(config, options.market)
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
        allowed_item_types=media.item_types,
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

    report: MediaScanReport = pipeline.run(
        tracked(candidates),
        reevaluate=options.reevaluate,
        retry_errors=options.retry_errors,
        force=options.force,
        limit=options.limit,
        export=not options.no_export,
    )
    return MediaScanResult(
        market=options.market,
        pipeline="media",
        database=str(database.path),
        counts=dict(report.counts),
        opportunities=list(report.opportunities),
        exports=dict(report.exports),
        log=[],
    )


__all__ = [
    "MediaScanOptions",
    "MediaScanResult",
    "build_rules",
    "build_provider",
    "build_scrapers",
    "build_valuation_service",
    "media_settings",
    "parse_candidates_text",
    "run_media_scan",
]
