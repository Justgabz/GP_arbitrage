"""Scan globale e unificato dei prodotti che Momox compra.

Unisce il vecchio ``scan`` (libri / legacy) e il ``scan`` multi-mercato in un unico
flusso a due fasi che non inquina i database dei mercati:

Fase A — Quotazione Momox globale e instradamento:
- normalizza e deduplica codici misti (ISBN-10, ISBN-13, EAN-13, UPC-12, EAN-8);
- riusa le valutazioni gia' presenti in QUALUNQUE DB di mercato (cross-DB cache),
  rispetta ``triage`` e salta i codici ``discarded`` del registro ``codes.db``;
- usa un unico ``MomoxClient`` condiviso con circuit breaker su HTTP 403/429
  persistente (ferma le chiamate Momox invece di riempire il DB di errori);
- instrada ogni offerta al mercato corrispondente al ``item_type`` reale di Momox
  (``book``->books, ``game``->games, ``dvd``->dvd, ``cd``->cd, ...). I vinili che
  Momox classifica come ``cd`` vengono quindi cercati correttamente su ``cd``
  invece di morire ``wrong_item_type`` su ``vinyl``.

Fase B — Ricerca annunci per mercato, isolata e pulita:
- salva ogni quotazione SOLO nel DB del mercato di destinazione coerente;
- applica soglia ``min_buyback_price`` e ``BookRules`` del mercato di destinazione;
- gli scraper cercano per codice esatto (Subito ``isbn_only`` senza risolvere di
  nuovo il titolo su Momox, eBay ``gtin=`` server-side, Vinted limitato a ``limit``);
- esporta per mercato nelle proprie cartelle e scrive un
  ``annunci_campione.json`` cumulativo multi-mercato per ``filter.py``.

Nuovi ``item_type`` non mappati restituiti da Momox vengono segnalati nel report
``new_item_types`` e in ``data/exports/unified_scan_last.json``: cosi' lo scan fa
anche da rivelatore di nuove categorie di prodotti che Momox acquista.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable

from arbitrage.core.config import PROJECT_ROOT, Config
from arbitrage.core.identifiers import identifier_kind, normalize_identifier
from arbitrage.core.models import BuybackQuote, Candidate
from arbitrage.integrations.buyback.momox import MomoxClient
from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper
from arbitrage.integrations.marketplaces.subito import (
    BOOKS_CATEGORY_ID,
    SubitoBrowseScraper,
)
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper
from arbitrage.markets.books.export import write_annunci_campione
from arbitrage.markets.books.pipeline import BooksPipeline
from arbitrage.markets.books.rules import BookRules, CostEstimates
from arbitrage.markets.books.valuation import BookValuationService
from arbitrage.markets.media.pipeline import MediaPipeline
from arbitrage.markets.triage import decide as triage_decide
from arbitrage.storage.market import MarketDatabase

Progress = Callable[[str], None]

# item_type Momox (casefold) -> mercato interno di destinazione
MOMOX_ITEM_TYPE_MARKET: dict[str, str] = {
    "book": "books",
    "books": "books",
    "game": "games",
    "games": "games",
    "videogame": "games",
    "video_game": "games",
    "dvd": "dvd",
    "blu-ray": "dvd",
    "bluray": "dvd",
    "blu_ray": "dvd",
    "cd": "cd",
    "audio_cd": "cd",
    "vinyl": "vinyl",
    "vinylrecord": "vinyl",
    "record": "vinyl",
    "lp": "vinyl",
}


@dataclass
class ProductScanOptions:
    market: str | None = None  # None / "all" = tutti i mercati prodotti Momox
    reevaluate: bool = False
    retry_errors: bool = False
    ignore_triage: bool = False
    force: bool = False
    limit: int = 200
    scrapers: list[str] | None = None
    min_price: str | None = None
    no_export: bool = False
    export_dir: str | None = None
    include_cached_opportunities: bool = False  # se True include anche listing vecchi da DB


@dataclass
class ProductScanResult:
    market: str
    pipeline: str = "unified"
    database: str = "multi"
    counts: dict[str, int] = field(default_factory=dict)
    by_market: dict[str, dict[str, Any]] = field(default_factory=dict)
    opportunities: list[dict[str, Any]] = field(default_factory=list)
    exports: dict[str, Any] = field(default_factory=dict)
    new_item_types: list[dict[str, Any]] = field(default_factory=list)
    databases: dict[str, str] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return value


def parse_candidates_text_global(text: str) -> list[Candidate]:
    """Legge codici da testo riga ``CODICE`` / ``CODICE | titolo``, CSV o JSON."""
    raw = text.strip()
    if not raw:
        return []

    items: list[tuple[str, str]] = []
    if raw[0] in "[{":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            for entry in data:
                if isinstance(entry, str):
                    items.append((entry, ""))
                elif isinstance(entry, dict):
                    code = entry.get("identifier") or entry.get("isbn_target") or entry.get("isbn") or entry.get("code") or entry.get("ean")
                    title = str(entry.get("title") or entry.get("titolo_target") or entry.get("titolo") or "")
                    if code:
                        items.append((str(code), title))
            return _dedup_candidates(items)
        if isinstance(data, dict):
            results = data.get("results")
            if isinstance(results, dict):
                for key, entry in results.items():
                    title = str((entry or {}).get("title") or "") if isinstance(entry, dict) else ""
                    items.append((str(key), title))
            else:
                for key, entry in data.items():
                    if str(key) != "results":
                        items.append((str(key), str(entry) if isinstance(entry, str) else ""))
            return _dedup_candidates(items)

    lines = raw.splitlines()
    header_cols: list[str] | None = None
    for idx, line in enumerate(lines):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if header_cols is None and ("," in line) and ("|" not in line):
            first_fields = [c.strip().lower() for c in line.split(",")[:3]]
            if any(h in first_fields for h in ("isbn13", "isbn", "ean", "identifier", "code")):
                header_cols = first_fields
                continue
        if header_cols is not None:
            parts = [p.strip().strip('"') for p in line.split(",")]
            try:
                col_idx = next(i for i, h in enumerate(header_cols) if h in {"isbn13", "isbn", "ean", "identifier", "code"})
                code = parts[col_idx] if col_idx < len(parts) else ""
            except StopIteration:
                code = parts[0]
            items.append((code, parts[1] if len(parts) > 1 and not code.isdigit() else ""))
            continue
        if "|" in line:
            code, title = line.split("|", maxsplit=1)
            items.append((code.strip(), title.strip()))
        else:
            items.append((line, ""))
    return _dedup_candidates(items)


def parse_candidates_input(data: Any) -> list[Candidate]:
    if isinstance(data, (str, Path)):
        raw_str = str(data)
        p = Path(raw_str)
        looks_like_text = "\n" in raw_str or "|" in raw_str or len(raw_str) > 260
        if not looks_like_text and p.is_file():
            return parse_candidates_text_global(p.read_text(encoding="utf-8", errors="ignore"))
        return parse_candidates_text_global(raw_str)
    if isinstance(data, Iterable):
        out: list[tuple[str, str]] = []
        for entry in data:
            if isinstance(entry, Candidate):
                out.append((entry.identifier, entry.title or ""))
            elif isinstance(entry, dict):
                code = entry.get("identifier") or entry.get("isbn_target") or entry.get("isbn") or entry.get("code")
                title = str(entry.get("title") or entry.get("titolo_target") or "")
                if code:
                    out.append((str(code), title))
            elif isinstance(entry, str):
                out.append((entry, ""))
        return _dedup_candidates(out)
    raise ValueError("Input candidati non supportato")


def _dedup_candidates(items: list[tuple[str, str]]) -> list[Candidate]:
    seen: set[str] = set()
    out: list[Candidate] = []
    for raw_code, title in items:
        norm = normalize_identifier(raw_code)
        if norm is None or norm in seen:
            continue
        seen.add(norm)
        clean_title = " ".join(str(title or "").replace("|", "/").split())
        out.append(Candidate(identifier=norm, title=clean_title))
    return out


def route_market_for_item_type(item_type: str | None, identifier: str, allowed: set[str]) -> str | None:
    t = (item_type or "").strip().casefold()
    if t in MOMOX_ITEM_TYPE_MARKET:
        m = MOMOX_ITEM_TYPE_MARKET[t]
        return m if m in allowed else None
    if not t:
        # Tipo assente: solo ISBN verso libri (non mandiamo EAN non-libri a caso).
        if identifier_kind(identifier) == "isbn" and "books" in allowed:
            return "books"
        return None
    return None


class _NeverCallProvider:
    """Barriera di sicurezza: nella Fase B non deve mai partire una lookup Momox."""

    def lookup(self, identifier: str) -> BuybackQuote:
        raise AssertionError(f"Chiamata Momox inattesa in Fase B per {identifier}")


class _TrackingScraper:
    """Registra gli URL degli annunci effettivamente trovati in questa run."""

    def __init__(self, inner: Any, bucket: set[str]) -> None:
        self.inner = inner
        self.bucket = bucket
        self.marketplace_name = getattr(inner, "marketplace_name", "marketplace")

    def find(self, identifier: str, limit: int = 200) -> list[Any]:
        rows = self.inner.find(identifier, limit) or []
        for r in rows:
            url = getattr(r, "url", None) if not isinstance(r, dict) else r.get("url")
            if url:
                self.bucket.add(str(url))
        return list(rows)


class _LimitScraper:
    """Limita i risultati degli scraper che ignorano ``limit`` (es. Vinted)."""

    def __init__(self, inner: Any, limit: int) -> None:
        self.inner = inner
        self.limit = max(1, int(limit))
        self.marketplace_name = getattr(inner, "marketplace_name", "marketplace")

    def find(self, identifier: str, limit: int = 200) -> list[Any]:
        rows = self.inner.find(identifier, limit)
        return list(rows or [])[: min(max(1, int(limit)), self.limit)]


class _EbayGtinSource:
    """Ricerca eBay esatta per GTIN (parametro ``gtin`` di Browse API).

    Evita il rumore di ``q=<EAN>`` che etichettava annunci qualsiasi con l'ISBN
    cercato; non ripiega su ricerche testuali casuali se il GTIN non trova nulla.
    """

    marketplace_name = "eBay"

    def __init__(self, client: Any) -> None:
        self.client = client

    def find(self, identifier: str, limit: int = 200) -> list[Any]:
        return self.client.search_by_gtin(identifier, limit=min(max(1, int(limit)), 100), condition="USED")


def _build_rules(config: Config, market: str) -> BookRules:
    m = config.market(market)
    return BookRules(
        min_gross_margin=Decimal(str(m.min_gross_margin)).quantize(Decimal("0.01")),
        estimates=CostEstimates.from_values(
            inbound_shipping=m.estimates.inbound_shipping,
            outbound_shipping=m.estimates.outbound_shipping,
            marketplace_fee_percent=m.estimates.marketplace_fee_percent,
            packaging=m.estimates.packaging,
        ),
        currency=m.currency,
    )


def _build_scrapers(
    config: Config,
    market: str,
    requested: list[str] | None,
    limit: int,
) -> dict[str, Any]:
    names = requested if requested is not None else [
        n for n in ("ebay", "vinted", "subito") if getattr(config.integrations, n).enabled
    ]
    names_set = {str(n).strip().lower() for n in names}
    out: dict[str, Any] = {}

    if "ebay" in names_set and config.integrations.ebay.enabled:
        s = config.integrations.ebay
        ebay_client = EbayBrowseScraper(
            marketplace_id=s.marketplace_id,
            environment=s.environment,
            delay_range=(s.delay_min, s.delay_max),
        )
        out["ebay"] = _EbayGtinSource(ebay_client)

    if "vinted" in names_set and config.integrations.vinted.enabled:
        vs = config.integrations.vinted
        vinted_client = VintedBrowseScraper(
            domain=vs.domain,
            max_pages=vs.max_pages,
            per_page=vs.per_page,
            request_delay=vs.request_delay,
        )
        out["vinted"] = _LimitScraper(vinted_client, limit)

    if "subito" in names_set and config.integrations.subito.enabled:
        if market == "books":
            out["subito"] = SubitoBrowseScraper.from_settings(
                config.integrations.subito,
                isbn_only=True,
                default_category=BOOKS_CATEGORY_ID,
            )
        else:
            # Per CD/DVD/giochi/vinili su Subito: ricerca per EAN esatto su tutte
            # le categorie (niente risoluzione titolo che richiama Momox due volte).
            out["subito"] = SubitoBrowseScraper.from_settings(
                config.integrations.subito,
                isbn_only=True,
                default_category=None,
            )
    return out


def _quote_from_record(rec: dict[str, Any]) -> BuybackQuote:
    raw_price = rec.get("price")
    checked_at = rec.get("checked_at")
    parsed_date = None
    if checked_at:
        try:
            parsed_date = datetime.fromisoformat(str(checked_at))
            if parsed_date.tzinfo is None:
                parsed_date = parsed_date.replace(tzinfo=timezone.utc)
        except ValueError:
            parsed_date = None
    kwargs: dict[str, Any] = {
        "provider": str(rec.get("provider") or "Momox"),
        "identifier": str(rec.get("identifier") or ""),
        "title": rec.get("title"),
        "item_type": rec.get("item_type"),
        "demand_rating": rec.get("demand_rating"),
        "warehouse_status": rec.get("warehouse_status"),
        "description": rec.get("description"),
        "currency": str(rec.get("currency") or "EUR"),
        "error": rec.get("error"),
    }
    if parsed_date is not None:
        kwargs["checked_at"] = parsed_date
    if raw_price not in (None, "") and not rec.get("error"):
        kwargs["price"] = Decimal(str(raw_price))
    return BuybackQuote(**kwargs)


def _load_global_cached_quotes(config: Config) -> dict[str, BuybackQuote]:
    """Legge le valutazioni da tutti i DB mercato senza aprire trascrizioni di scrittura."""
    cached: dict[str, BuybackQuote] = {}
    # Prima libri (molte offerte), poi gli altri mercati senza sovrascrivere.
    names = sorted(
        config.markets.keys(),
        key=lambda n: 0 if n == "books" else 1,
    )
    for name in names:
        path = Path(config.market_database(name))
        if not path.is_file():
            continue
        try:
            db = MarketDatabase(path, read_only=True)
            records = db.valuation_records()
        except Exception:
            continue
        for rec in records:
            code = rec.get("identifier")
            if not code or code in cached:
                continue
            try:
                q = _quote_from_record(rec)
                if q.identifier:
                    cached[code] = q
            except Exception:
                continue
    return cached


def _load_discarded_codes(config: Config) -> set[str]:
    db_path = Path(config.paths.data_dir) / "registry" / "codes.db"
    if not db_path.is_file():
        return set()
    try:
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT identifier FROM identifiers WHERE state = 'discarded'"
            ).fetchall()
            return {str(r[0]) for r in rows if r and r[0]}
        finally:
            con.close()
    except sqlite3.Error:
        return set()


def _triage_defer(config: Config, quote: BuybackQuote, ref_price: Decimal) -> bool:
    if config.triage is None:
        return False
    try:
        checked = quote.checked_at
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        decision = triage_decide(
            status=quote.status,
            price_eur=float(quote.price) if quote.price is not None else None,
            min_buyback_price=float(ref_price),
            checked_at=checked,
            settings=config.triage,
        )
        return decision.review_after > _now()
    except Exception:
        return False


def run_product_scan(
    config: Config,
    input_data: Any,
    options: ProductScanOptions | None = None,
    *,
    progress: Progress | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    provider: Any | None = None,
    scrapers_factory: Callable[[str], dict[str, Any]] | None = None,
    write_campione: bool = True,
) -> ProductScanResult:
    """Esegue lo scan globale Momox in due fasi isolate."""
    options = options or ProductScanOptions()
    try:
        from dotenv import load_dotenv

        load_dotenv(PROJECT_ROOT / ".env", override=False)
    except ImportError:
        pass
    emit = progress or (lambda _m: None)

    def check_cancel() -> None:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Scan annullato dall'utente.")

    if options.limit < 1:
        raise ValueError("limit deve essere almeno 1")

    candidates = parse_candidates_input(input_data)
    market_filter_raw = str(options.market or "").strip().lower()
    is_global = market_filter_raw in {"", "all", "globale", "global", "momox"}
    if is_global:
        allowed_markets = {
            name for name, m in config.markets.items() if m.enabled
        }
        market_label = "all"
    else:
        config.market(market_filter_raw)  # valida esistenza mercato
        allowed_markets = {market_filter_raw}
        market_label = market_filter_raw

    emit(
        f"[*] Scan globale prodotti Momox: {len(candidates)} codici unici in input | "
        f"mercati consentiti: {', '.join(sorted(allowed_markets))}"
    )

    result = ProductScanResult(
        market=market_label,
        counts={
            "candidates": len(candidates),
            "unique_codes": len(candidates),
            "momox_calls": 0,
            "reused": 0,
            "momox_deferred": 0,
            "offers": 0,
            "no_offers": 0,
            "errors": 0,
            "skipped_errors": 0,
            "discarded_skipped": 0,
            "below_threshold": 0,
            "not_target_market": 0,
            "unmapped_item_type": 0,
            "aborted_rate_limit": 0,
            "searched_items": 0,
            "searched_books": 0,
            "listings": 0,
            "opportunities": 0,
        },
        databases={},
    )

    counts = result.counts
    discarded = _load_discarded_codes(config)
    global_cached = _load_global_cached_quotes(config)
    unmapped_cache_file = Path(config.paths.data_dir) / "cache" / "momox_unmapped_quotes.json"
    unmapped_stored: dict[str, dict[str, Any]] = {}
    if unmapped_cache_file.is_file():
        try:
            raw_cache = json.loads(unmapped_cache_file.read_text(encoding="utf-8"))
            for code, rec in (raw_cache.get("quotes") or {}).items():
                if code in global_cached or not isinstance(rec, dict):
                    continue
                try:
                    q = _quote_from_record({**rec, "identifier": code})
                    if q.status in {"offer", "no_offer"}:
                        global_cached[code] = q
                        unmapped_stored[code] = {
                            "provider": q.provider,
                            "title": q.title,
                            "item_type": q.item_type,
                            "price": str(q.price) if q.price is not None else None,
                            "currency": q.currency,
                            "status": q.status,
                            "checked_at": q.checked_at.isoformat(),
                            "demand_rating": q.demand_rating,
                            "warehouse_status": q.warehouse_status,
                            "description": q.description,
                        }
                except Exception:
                    continue
        except Exception:
            pass

    # Client Momox unico condiviso per tutta la Fase A.
    momox_client = provider
    owns_momox = False
    if momox_client is None:
        mset = config.integrations.momox
        momox_client = MomoxClient(
            endpoint=mset.endpoint,
            marketplace_id=mset.marketplace_id,
            min_delay=mset.min_delay,
            max_delay=mset.max_delay,
            retries=mset.retries,
        )
        owns_momox = True

    ref_threshold = Decimal(str(config.market("books").min_buyback_price)) if "books" in config.markets else Decimal("6.50")
    titles_by_code: dict[str, str] = {c.identifier: c.title or "" for c in candidates}
    offers_by_market: dict[str, list[tuple[Candidate, BuybackQuote]]] = {}
    quotes_to_save: dict[str, tuple[str, BuybackQuote]] = {}  # code -> (mercato item_type, quote)
    unknown_types: dict[str, dict[str, Any]] = {}

    try:
        for idx, cand in enumerate(candidates, start=1):
            check_cancel()
            code = cand.identifier
            emit_progress_step = idx % 25 == 0 or idx == len(candidates)

            if code in discarded:
                counts["discarded_skipped"] += 1
                continue

            quote: BuybackQuote | None = None
            prev = global_cached.get(code)
            if prev is not None:
                if options.reevaluate:
                    if not options.ignore_triage and _triage_defer(config, prev, ref_threshold):
                        quote = prev
                        counts["momox_deferred"] += 1
                        counts["reused"] += 1
                else:
                    if prev.status in {"offer", "no_offer"}:
                        quote = prev
                        counts["reused"] += 1
                    elif prev.status == "error" and not options.retry_errors:
                        counts["skipped_errors"] += 1
                        quote = prev  # non richiamare Momox, non cercare annunci

            if quote is None:
                check_cancel()
                quote = momox_client.lookup(code)
                counts["momox_calls"] += 1
                if quote.title:
                    titles_by_code[code] = quote.title

            if quote.title and not titles_by_code.get(code):
                titles_by_code[code] = quote.title

            # Circuit breaker Momox su blocco persistente (come harvest Vinted).
            if quote.status == "error":
                err_txt = quote.error or ""
                if ("HTTP 403" in err_txt or "HTTP 429" in err_txt) and "no price" not in err_txt:
                    # Errori 403/429 persistenti non salvati nei DB mercato.
                    counts["errors"] += 1
                    counts["aborted_rate_limit"] = 1
                    emit(f"[!] Momox ha risposto {err_txt} su {code}: interrompo le chiamate Momox per non rischiare ban.")
                    emit_progress_step = False
                    break

            # Conteggi globali una sola volta per codice.
            if quote.status == "offer":
                counts["offers"] += 1
            elif quote.status == "no_offer":
                counts["no_offers"] += 1
            elif quote.status == "error":
                counts["errors"] += 1

            target_m = route_market_for_item_type(quote.item_type, code, allowed_markets)
            if target_m is None:
                if quote.status == "offer":
                    t = (quote.item_type or "unknown").strip()
                    if t and t != "unknown":
                        info = unknown_types.setdefault(
                            t,
                            {"item_type": t, "count": 0, "examples": []},
                        )
                        info["count"] += 1
                        if len(info["examples"]) < 10:
                            info["examples"].append(
                                {
                                    "identifier": code,
                                    "title": quote.title or titles_by_code.get(code) or "",
                                    "price": float(quote.price) if quote.price is not None else None,
                                }
                            )
                    counts["unmapped_item_type"] += 1
                # Memorizza la quota anche per item_type non mappati (no_offer o nuovi
                # tipi che Momox vende) cosi' non vengono ri-quotati ad ogni run.
                if quote.status in {"offer", "no_offer"}:
                    unmapped_stored[code] = {
                        "provider": quote.provider,
                        "title": quote.title,
                        "item_type": quote.item_type,
                        "price": str(quote.price) if quote.price is not None else None,
                        "currency": quote.currency,
                        "status": quote.status,
                        "checked_at": quote.checked_at.isoformat(),
                        "demand_rating": quote.demand_rating,
                        "warehouse_status": quote.warehouse_status,
                        "description": quote.description,
                    }
                continue

            # Salva ogni quota non-errore nel DB del mercato coerente col tipo Momox
            # (anche no_offer o sotto soglia, per riusarla in futuro senza ri-chiamare Momox).
            if quote.status in {"offer", "no_offer"} and target_m in config.markets:
                quotes_to_save[code] = (target_m, quote)

            if quote.status != "offer":
                continue

            threshold_m = (
                Decimal(str(options.min_price))
                if options.min_price is not None
                else Decimal(str(config.market(target_m).min_buyback_price))
            )
            if quote.price is None or quote.price <= threshold_m:
                counts["below_threshold"] += 1
                continue

            if not is_global and target_m != market_filter_raw:
                counts["not_target_market"] += 1
                continue

            offers_by_market.setdefault(target_m, []).append((cand, quote))

            if emit_progress_step:
                emit(
                    f"  [Fase A {idx}/{len(candidates)}] offerte Momox selezionate: "
                    f"{sum(len(v) for v in offers_by_market.values())} "
                    f"(chiamate Momox: {counts['momox_calls']}, riusate: {counts['reused']})"
                )
    finally:
        if owns_momox:
            close = getattr(momox_client, "session", None)
            if close is not None and hasattr(close, "close"):
                close.close()

    if unmapped_stored:
        unmapped_cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_uc = unmapped_cache_file.with_suffix(".json.tmp")
        tmp_uc.write_text(
            json.dumps({"quotes": unmapped_stored}, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp_uc.replace(unmapped_cache_file)

    result.new_item_types = sorted(
        unknown_types.values(), key=lambda d: -int(d["count"])
    )
    selected_total = sum(len(v) for v in offers_by_market.values())
    emit(
        f"[*] Fase A completata: {selected_total} prodotti Momox sopra soglia da cercare "
        f"-> {', '.join(f'{m}:{len(v)}' for m, v in sorted(offers_by_market.items())) or 'nessuno'} "
        f"| nuovi item_type rilevati: {[x['item_type'] for x in result.new_item_types]}"
    )

    combined_opportunities: list[dict[str, Any]] = []
    per_market_exports: dict[str, Any] = {}
    fresh_urls: set[str] = set()

    # Prima persisti le quote (offer e no_offer) solo nei rispettivi DB mercato.
    markets_to_touch = set(offers_by_market.keys()) | {
        m for (m, _q) in quotes_to_save.values()
    }
    for m in sorted(markets_to_touch):
        db_m = MarketDatabase(config.market_database(m)).initialize()
        result.databases[m] = str(config.market_database(m))
        for code, (target_m, quote) in quotes_to_save.items():
            if target_m != m:
                continue
            existing = db_m.get_valuation(code)
            if existing is None or str(existing.price) != str(quote.price) or existing.status != quote.status:
                db_m.upsert_valuation(quote, fallback_title=quote.title or titles_by_code.get(code) or None)

    # Fase B — un mercato alla volta, DB isolati e quote gia' in cache locale.
    for m in sorted(offers_by_market.keys()):
        check_cancel()
        entries = offers_by_market[m]
        threshold_m = (
            Decimal(str(options.min_price))
            if options.min_price is not None
            else Decimal(str(config.market(m).min_buyback_price))
        )
        db_m = MarketDatabase(config.market_database(m)).initialize()
        result.databases[m] = str(config.market_database(m))

        valuation_service = BookValuationService(
            db_m,
            _NeverCallProvider(),
            min_price=threshold_m,
            triage=None,
        )
        raw_scrapers = (
            scrapers_factory(m)
            if scrapers_factory is not None
            else _build_scrapers(config, m, options.scrapers, options.limit)
        )
        scrapers = {k: _TrackingScraper(v, fresh_urls) for k, v in raw_scrapers.items()}
        rules = _build_rules(config, m)
        export_dir = (
            str(Path(options.export_dir) / m)
            if options.export_dir
            else str(Path(config.paths.exports_dir) / m)
        )
        cands = [cand for cand, _ in entries]

        emit(f"[*] Fase B mercato '{m}': ricerca annunci per {len(cands)} prodotti...")
        if m == "books":
            pipeline = BooksPipeline(
                db_m, valuation_service, scrapers, rules,
                export_dir=export_dir, progress=emit,
            )
            mreport = pipeline.run(
                cands,
                reevaluate=False,
                retry_errors=False,
                force=options.force,
                limit=options.limit,
                export=not options.no_export,
            )
        else:
            media_cfg = config.market(m).media
            base_types = list(media_cfg.item_types) if media_cfg is not None else ["cd"]
            routed_types = {
                (q.item_type or "").strip().casefold()
                for _, q in entries
                if q.item_type
            }
            allowed_types = list(dict.fromkeys([*base_types, *routed_types]))
            pipeline = MediaPipeline(
                db_m, valuation_service, scrapers, rules,
                allowed_item_types=allowed_types,
                export_dir=export_dir, progress=emit,
                allow_unknown_item_type=True,
            )
            mreport = pipeline.run(
                cands,
                reevaluate=False,
                retry_errors=False,
                force=options.force,
                limit=options.limit,
                export=not options.no_export,
            )

        counts["searched_items"] += int(mreport.counts.get("searched_items", mreport.counts.get("searched_books", 0)))
        counts["searched_books"] += int(mreport.counts.get("searched_books", 0))
        counts["listings"] += int(mreport.counts.get("listings", 0))
        counts["opportunities"] += len(mreport.opportunities)
        per_market_exports[m] = mreport.exports
        result.by_market[m] = {
            "database": str(config.market_database(m)),
            "counts": dict(mreport.counts),
            "exports": mreport.exports,
            "candidates_searched": len(cands),
        }
        for opp in mreport.opportunities:
            if not options.include_cached_opportunities and str(opp.get("url")) not in fresh_urls:
                continue
            op = dict(opp)
            op["market"] = m
            if "item_type" not in op:
                code = str(op.get("identifier") or "")
                matching_q = next((q for c, q in entries if c.identifier == code), None)
                op["item_type"] = matching_q.item_type if matching_q else None
            combined_opportunities.append(op)

    combined_opportunities.sort(
        key=lambda o: Decimal(str(o.get("net_margin") or "0")), reverse=True
    )
    result.opportunities = combined_opportunities
    result.exports = {
        "markets": per_market_exports,
        "report_json": str(Path(config.paths.data_dir) / "exports" / "unified_scan_last.json"),
    }

    if write_campione:
        records_for_campione = [
            {
                "url": op.get("url"),
                "identifier": op.get("identifier"),
                "buyback_price": op.get("buyback_price"),
                "title": op.get("title") or "",
            }
            for op in combined_opportunities
        ]
        # In produzione data_dir = PROJECT_ROOT / "data" -> file alla root; nei test -> tmp_path.
        campione_path = Path(config.paths.data_dir).resolve().parent / "annunci_campione.json"
        write_annunci_campione(records_for_campione, campione_path)
        result.exports["annunci_campione_json"] = str(campione_path)

    report_file = Path(result.exports["report_json"])
    report_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_report = report_file.with_suffix(".json.tmp")
    tmp_report.write_text(
        json.dumps(_jsonable(asdict(result)), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_report.replace(report_file)

    emit(
        f"[v] Scan globale Momox completato: {counts['opportunities']} opportunità "
        f"(ricercati {counts['searched_items']} prodotti sui mercati)."
    )
    return result
