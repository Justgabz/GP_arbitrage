"""Harvesting unificato di codici (ISBN, EAN, UPC) da piu' fonti per prodotti Momox.

Nuove fonti strutturate con GTIN reali (niente traduzione incerta titolo->ISBN):
- ``googlebooks``   : Google Books API, ISBN_13 di singola edizione e lingua verificata.
- ``musicbrainz``   : MusicBrainz API, barcode EAN/UPC reali separati per formato CD/vinile.
- ``ebay``          : eBay Browse API ufficiale, GTIN estratti dai summary e da ``getItem``
                      con cache persistente e budget giornaliero di chiamate.
- ``medimops_niche``: cataloghi Medimops di nicchia ad alto valore potenziale, con skip
                      degli URL prodotto gia' scaricati in run precedenti.

Persistenza sicura:
- non sovrascrive MAI la colonna ``source`` di righe gia' presenti in
  ``harvest_candidates`` create da altri harvester (insert solo se assente);
- scrive file ``EAN | Titolo`` append-only per fonte e mercato;
- registra i codici in ``data/registry/codes.db`` in batch (una transazione ogni N);
- salva a fine run il file unico ``data/candidates/harvest_latest_new_codes.txt`` con
  tutti i codici nuovi della run, pronto da passare direttamente a ``arbitrage scan``.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Sequence

from arbitrage.core.config import PROJECT_ROOT, Config
from arbitrage.core.identifiers import normalize_identifier
from arbitrage.integrations.catalogs.googlebooks import (
    DEFAULT_GOOGLEBOOKS_QUERIES,
    BookSearchQuery,
    GoogleBooksClient,
    parse_volume,
)
from arbitrage.integrations.catalogs.medimops import (
    MedimopsCatalogClient,
    harvest_catalogs as run_medimops_crawl,
    select_extra_niche_catalogs,
)
from arbitrage.integrations.catalogs.musicbrainz import (
    DEFAULT_BARCODE_PREFIXES,
    MusicBrainzClient,
    parse_release,
)
from arbitrage.integrations.marketplaces.ebay import (
    EbayBrowseScraper,
    extract_gtins_from_summary,
)
from arbitrage.registry import CodeRegistry
from arbitrage.storage.market import MarketDatabase

Progress = Callable[[str], None]


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(PROJECT_ROOT / ".env", override=False)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return value


@dataclass(frozen=True)
class HarvestedCode:
    code: str
    title: str = ""
    market_hint: str | None = None
    source: str = "manual"
    source_url: str | None = None
    list_price: Decimal | float | None = None
    notes: str = ""


@dataclass
class HarvestRunResult:
    source: str
    new_items: int = 0
    duplicates: int = 0
    skipped_invalid: int = 0
    skipped_filter: int = 0
    market_counts: dict[str, int] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    new_codes_file: str | None = None
    details_file: str | None = None
    details: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_payload(self, *, max_details: int = 300) -> dict[str, Any]:
        data = _jsonable(asdict(self))
        if len(data["details"]) > max_details:
            data["details"] = data["details"][:max_details]
            data["details_truncated"] = True
        return data


class SourceCandidateFile:
    """File ``CODICE | Titolo`` append-only con deduplica per codice normalizzato."""

    def __init__(self, path: Path, *, header: str) -> None:
        self.path = path
        self.header = header
        self.codes: set[str] = set()
        self._pending: list[tuple[str, str]] = []
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                norm = normalize_identifier(line.split("|", maxsplit=1)[0].strip())
                if norm:
                    self.codes.add(norm)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{header}\n", encoding="utf-8")

    def add(self, code: str, title: str = "") -> bool:
        if code in self.codes:
            return False
        self.codes.add(code)
        self._pending.append((code, title))
        return True

    def flush(self) -> int:
        if not self._pending:
            return 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            for code, title in self._pending:
                clean = " ".join(title.replace("|", "/").split())
                handle.write(f"{code} | {clean}\n" if clean else f"{code}\n")
        count = len(self._pending)
        self._pending.clear()
        return count


class HarvestSink:
    """Raccoglie candidati da una run e li persiste senza conflitti fra fonti."""

    def __init__(
        self,
        config: Config,
        source: str,
        *,
        write_files: bool = True,
        register_registry: bool = True,
        progress: Progress | None = None,
    ) -> None:
        self.config = config
        self.source = source
        self.write_files = write_files
        self.progress = progress or (lambda _m: None)
        self.new_items = 0
        self.duplicates = 0
        self.skipped_invalid = 0
        self.seen_run: set[str] = set()
        self.new_by_bucket: dict[str, list[str]] = {}
        self.new_details: list[dict[str, Any]] = []
        self.existing_medimops_urls: set[str] = set()

        self._dbs: dict[str, MarketDatabase] = {}
        self._known_ids: dict[str, set[str]] = {}
        self._known_urls: dict[str, set[str]] = {}
        self._files: dict[str, SourceCandidateFile] = {}

        self._registry_path = config.paths.data_dir / "registry" / "codes.db"
        self._register_registry = register_registry
        self._registry: CodeRegistry | None = None
        self._registry_buffer: dict[str, list[tuple[str, str]]] = {}
        self._closed = False
        self._result: HarvestRunResult | None = None

    def __enter__(self) -> "HarvestSink":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _db(self, market: str) -> MarketDatabase:
        if market not in self._dbs:
            db = MarketDatabase(self.config.market_database(market)).initialize()
            self._dbs[market] = db
            rows = db.harvest_candidates()
            self._known_ids[market] = {
                str(r["identifier"]) for r in rows if r.get("identifier")
            }
            urls = {
                str(r["source_url"]).split("?", maxsplit=1)[0].rstrip("/")
                for r in rows
                if r.get("source_url")
            }
            self._known_urls[market] = urls
            self.existing_medimops_urls.update(urls)
        return self._dbs[market]

    def should_skip_url(self, url: str) -> bool:
        clean = (url or "").split("?", maxsplit=1)[0].rstrip("/")
        return clean in self.existing_medimops_urls

    def _bucket_for(self, item: HarvestedCode) -> str:
        hint = item.market_hint or ""
        return hint if hint in self.config.markets else "general"

    def _file_for(self, bucket: str) -> SourceCandidateFile | None:
        if not self.write_files:
            return None
        if bucket not in self._files:
            path = (
                self.config.paths.data_dir / "candidates" / bucket / f"{self.source}.txt"
            )
            f = SourceCandidateFile(path, header=f"# {self.source} - candidati ({bucket})")
            self._files[bucket] = f
            self._known_ids.setdefault(bucket, set()).update(f.codes)
        return self._files[bucket]

    def _existing_file_codes(self, bucket: str) -> set[str]:
        if self.write_files:
            writer = self._file_for(bucket)
            return writer.codes if writer is not None else set()
        # Senza creare file legge eventuali codici gia' scritti su disco.
        path = self.config.paths.data_dir / "candidates" / bucket / f"{self.source}.txt"
        if not path.exists():
            return set()
        codes: set[str] = set()
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            norm = normalize_identifier(line.split("|", maxsplit=1)[0].strip())
            if norm:
                codes.add(norm)
        return codes

    def add(self, item: HarvestedCode) -> bool:
        code = normalize_identifier(item.code)
        digits = "".join(ch for ch in (code or "") if ch.isdigit())
        if not code or (digits and set(digits) == {"0"}):
            self.skipped_invalid += 1
            return False
        if code in self.seen_run:
            self.duplicates += 1
            return False
        self.seen_run.add(code)

        bucket = self._bucket_for(item)
        writer = self._file_for(bucket)
        file_codes = writer.codes if writer is not None else self._existing_file_codes(bucket)
        self._known_ids.setdefault(bucket, set()).update(file_codes)
        if bucket != "general":
            self._db(bucket)
        already_known = code in self._known_ids[bucket]

        if already_known:
            self.duplicates += 1
            return False

        clean_title = " ".join(str(item.title or "").replace("|", "/").split())
        price: Decimal | None = None
        if item.list_price is not None and item.list_price != "":
            try:
                price = Decimal(str(item.list_price)).quantize(Decimal("0.01"))
            except (InvalidOperation, TypeError, ValueError):
                price = None

        if bucket != "general":
            self._db(bucket).save_harvest_candidate(
                code,
                title=clean_title,
                source=self.source,
                source_url=item.source_url,
                list_price=price,
                notes=item.notes,
            )
            self._known_ids[bucket].add(code)
        if writer is not None:
            writer.add(code, clean_title)

        self.new_items += 1
        self.new_by_bucket.setdefault(bucket, []).append(code)
        if self._register_registry:
            self._registry_buffer.setdefault(bucket, []).append((code, clean_title))
        self.new_details.append(
            {
                "code": code,
                "title": clean_title,
                "market_hint": None if bucket == "general" else bucket,
                "list_price": price,
                "source": self.source,
                "source_url": item.source_url,
                "notes": item.notes,
            }
        )
        if self.new_items % 50 == 0:
            self.flush()
            self.progress(f"  [harvest:{self.source}] nuovi codici salvati finora: {self.new_items}")
        return True

    def _flush_registry(self) -> None:
        if not self._register_registry or not any(self._registry_buffer.values()):
            return
        if self._registry is None:
            self._registry_path.parent.mkdir(parents=True, exist_ok=True)
            self._registry = CodeRegistry(self._registry_path)
        for bucket, pairs in list(self._registry_buffer.items()):
            if not pairs:
                continue
            hint_market = bucket if bucket != "general" else "unknown"
            # register accetta lotti: chiamata singola per batch, commit una volta.
            for start in range(0, len(pairs), 200):
                self._registry.register(
                    pairs[start : start + 200],
                    market=hint_market,
                    source=f"harvest:{self.source}",
                )
            self._registry.commit()
            self._registry_buffer[bucket] = []

    def flush(self) -> None:
        for writer in self._files.values():
            writer.flush()
        self._flush_registry()

    def close(self) -> HarvestRunResult:
        if self._closed and self._result is not None:
            return self._result
        self._closed = True
        self.flush()
        if self._registry is not None:
            self._registry.close()
            self._registry = None

        result = HarvestRunResult(
            source=self.source,
            new_items=self.new_items,
            duplicates=self.duplicates,
            skipped_invalid=self.skipped_invalid,
            market_counts={b: len(codes) for b, codes in self.new_by_bucket.items()},
            files=(
                {bucket: str(w.path) for bucket, w in self._files.items()}
                if self.write_files
                else {}
            ),
            details=self.new_details,
        )
        # TXT in data/candidates/ radice: compare subito nel selettore file della dashboard.
        # Il file latest riflette l'ultima run; i file per fonte sono cumulativi.
        candidates_root = self.config.paths.data_dir / "candidates"
        exports_dir = self.config.paths.data_dir / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        latest_json = exports_dir / "harvest_latest_new_codes.json"
        if self.write_files:
            candidates_root.mkdir(parents=True, exist_ok=True)
            latest_txt = candidates_root / "harvest_latest_new_codes.txt"
            lines = [f"# Nuovi codici dall'ultimo harvest ({self.source})"]
            for det in self.new_details:
                title = det["title"]
                lines.append(f"{det['code']} | {title}" if title else det["code"])
            tmp_txt = latest_txt.with_suffix(".txt.tmp")
            tmp_txt.write_text("\n".join(lines) + ("\n" if len(lines) > 1 else ""), encoding="utf-8")
            tmp_txt.replace(latest_txt)
            result.new_codes_file = str(latest_txt)
        tmp_json = latest_json.with_suffix(".json.tmp")
        tmp_json.write_text(
            json.dumps(_jsonable(self.new_details), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_json.replace(latest_json)
        result.details_file = str(latest_json)
        self._result = result
        return result


# ---------------------------------------------------------------------------
# Runner per singola sorgente
# ---------------------------------------------------------------------------

def run_googlebooks_harvest(
    config: Config,
    *,
    limit: int = 300,
    queries: Sequence[BookSearchQuery] | None = None,
    max_pages_per_query: int = 8,
    client: GoogleBooksClient | None = None,
    write_files: bool = True,
    progress: Progress | None = None,
) -> HarvestRunResult:
    """Google Books: nicchie ad alto valore con ISBN reali e lingua verificata."""
    _load_dotenv()
    emit = progress or (lambda _m: None)
    active_queries = list(queries or DEFAULT_GOOGLEBOOKS_QUERIES)
    owns_client = client is None
    client = client or GoogleBooksClient()
    state_pages = {q.key: 0 for q in active_queries}
    exhausted: set[str] = set()

    emit(f"[*] Google Books: {len(active_queries)} nicchie ad alto valore, limite nuovi={limit or 'pagine max'}.")

    with HarvestSink(config, "googlebooks", write_files=write_files, progress=emit) as sink:
        try:
            while True:
                if limit and sink.new_items >= limit:
                    break
                active = [q for q in active_queries if q.key not in exhausted]
                if not active:
                    break
                for q in active:
                    if limit and sink.new_items >= limit:
                        break
                    page_idx = state_pages[q.key]
                    if page_idx >= max_pages_per_query or page_idx * 40 >= 960:
                        exhausted.add(q.key)
                        continue
                    volumes = client.search_page(
                        q.query,
                        language=q.language,
                        start_index=page_idx * 40,
                        max_results=40,
                        order_by="newest",
                    )
                    state_pages[q.key] = page_idx + 1
                    if not volumes:
                        exhausted.add(q.key)
                        continue
                    page_new = 0
                    for raw in volumes:
                        if limit and sink.new_items >= limit:
                            break
                        codes, vol = parse_volume(raw)
                        if not codes or vol is None:
                            sink.skipped_invalid += 1
                            continue
                        # Google Books puo' ignorare langRestrict: controllo severo qui.
                        if vol.language and vol.language != q.language.casefold():
                            continue
                        if q.min_pages and vol.page_count is not None and vol.page_count < q.min_pages:
                            continue
                        if q.min_year is not None:
                            year = int(vol.published_date[:4]) if len(vol.published_date) >= 4 and vol.published_date[:4].isdigit() else None
                            if year is not None and year < q.min_year:
                                continue
                        authors_str = ", ".join(vol.authors[:3])
                        full_title = vol.title + (f" ({authors_str})" if authors_str else "")
                        for code in codes:
                            if limit and sink.new_items >= limit:
                                break
                            added = sink.add(
                                HarvestedCode(
                                    code=code,
                                    title=full_title,
                                    market_hint="books",
                                    source="googlebooks",
                                    source_url=vol.source_url,
                                    list_price=vol.list_price,
                                    notes=(
                                        f"query={q.key}; lingua={vol.language}; "
                                        f"pagine={vol.page_count}; data={vol.published_date}; "
                                        f"editore={vol.publisher}"
                                    ),
                                )
                            )
                            if added:
                                page_new += 1
                    emit(
                        f"  [googlebooks:{q.key}] pagina {page_idx + 1}: {page_new} nuovi "
                        f"(totale nuovi {sink.new_items}{f'/{limit}' if limit else ''})"
                    )
        finally:
            result = sink.close()
            if owns_client:
                client.close()
    emit(f"[v] Google Books completato: {result.new_items} nuovi ISBN, {result.duplicates} duplicati.")
    return result


def run_musicbrainz_harvest(
    config: Config,
    *,
    limit: int = 300,
    prefixes: Sequence[str] | None = None,
    max_pages_per_prefix: int = 8,
    media_filter: str = "all",
    client: MusicBrainzClient | None = None,
    write_files: bool = True,
    progress: Progress | None = None,
) -> HarvestRunResult:
    """MusicBrainz: barcode EAN/UPC reali separati per formato CD/vinile."""
    emit = progress or (lambda _m: None)
    active_prefixes = list(prefixes or DEFAULT_BARCODE_PREFIXES)
    owns_client = client is None
    client = client or MusicBrainzClient()
    state_pages = {p: 0 for p in active_prefixes}
    exhausted: set[str] = set()
    media_filter = media_filter if media_filter in {"all", "cd", "vinyl"} else "all"

    emit(
        f"[*] MusicBrainz: barcode reali (formato filtro: {media_filter}), "
        f"limite nuovi={limit or 'pagine max'} (rate limit >=1 req/s)."
    )
    with HarvestSink(config, "musicbrainz", write_files=write_files, progress=emit) as sink:
        try:
            while True:
                if limit and sink.new_items >= limit:
                    break
                active = [p for p in active_prefixes if p not in exhausted]
                if not active:
                    break
                for prefix in active:
                    if limit and sink.new_items >= limit:
                        break
                    page_idx = state_pages[prefix]
                    if page_idx >= max_pages_per_prefix or page_idx * 100 >= 10000:
                        exhausted.add(prefix)
                        continue
                    releases = client.fetch_barcode_prefix(prefix, limit=100, offset=page_idx * 100)
                    state_pages[prefix] = page_idx + 1
                    if not releases:
                        exhausted.add(prefix)
                        continue
                    page_new = 0
                    for raw in releases:
                        if limit and sink.new_items >= limit:
                            break
                        rel = parse_release(raw)
                        if rel is None:
                            continue
                        if media_filter != "all" and rel.market_hint != media_filter:
                            sink.skipped_filter += 1
                            continue
                        title = f"{rel.artist} - {rel.title}" if rel.artist else rel.title
                        if sink.add(
                            HarvestedCode(
                                code=rel.barcode,
                                title=title,
                                market_hint=rel.market_hint,
                                source="musicbrainz",
                                notes=(
                                    f"formato={','.join(rel.formats)}; "
                                    f"anno={rel.year or ''}; musicbrainz_format_verified"
                                ),
                            )
                        ):
                            page_new += 1
                    emit(
                        f"  [musicbrainz] prefisso {prefix}* pagina {page_idx + 1}: {page_new} nuovi "
                        f"(totale {sink.new_items}{f'/{limit}' if limit else ''})"
                    )
        finally:
            result = sink.close()
            if owns_client:
                client.close()
    emit(f"[v] MusicBrainz completato: {result.new_items} nuovi EAN, {result.duplicates} duplicati.")
    return result


@dataclass(frozen=True)
class EbayHarvestTarget:
    key: str
    market_hint: str
    category_ids: str
    query: str
    min_price: float = 3.0


# Categorie eBay IT verificate live su Browse API (categoria presente in item.categories).
DEFAULT_EBAY_HARVEST_TARGETS: tuple[EbayHarvestTarget, ...] = (
    EbayHarvestTarget("books-textbooks", "books", "184644", "manuale", 3.0),
    EbayHarvestTarget("books-medicine", "books", "171243", "medicina", 3.0),
    EbayHarvestTarget("books-engineering", "books", "184644", "ingegneria", 3.0),
    EbayHarvestTarget("games-switch", "games", "139973", "Nintendo Switch gioco", 5.0),
    EbayHarvestTarget("games-ps4", "games", "139973", "PS4 gioco", 5.0),
    EbayHarvestTarget("games-ps5", "games", "139973", "PS5 gioco", 5.0),
    EbayHarvestTarget("cd-album", "cd", "176984", "CD album music", 2.0),
    EbayHarvestTarget("vinyl-lp", "vinyl", "176985", "LP vinyl record", 5.0),
    EbayHarvestTarget("dvd-blueray", "dvd", "617", "Blu-ray film", 3.0),
)

# Filtri anti-rumore noti dalle sonde su eBay (R4, chiavi digitali, account, box vuoti).
_EBAY_JUNK_RE = None


def _ebay_junk_re():
    global _EBAY_JUNK_RE
    if _EBAY_JUNK_RE is None:
        import re

        _EBAY_JUNK_RE = re.compile(
            r"\b(r4|r4i|flashcart|flash card|account|account digitale|chiave digitale|"
            r"digital key|game key|cd key|activation code|codice di attivazione|download code|"
            r"codice download|dlc\b|v-bucks|vbucks|robux|gift card|giftcard|carte cadeau|"
            r"not for resale promotion only|solo scatola|solo box|empty box|solo custodia|"
            r"custodia vuota|case only|solo cover|solo libretto|missing disc|senza disco|"
            r"airpods|cover per|custodia per|poster|t-shirt|maglietta)\b",
            re.IGNORECASE,
        )
    return _EBAY_JUNK_RE


class _EbayHarvestState:
    """Cache persistente item/epid gia' ispezionati + budget getItem giornaliero."""

    def __init__(self, cache_dir: Path, daily_cap: int) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.seen_path = cache_dir / "ebay_harvest_seen.json"
        self.budget_path = cache_dir / "ebay_harvest_budget.json"
        self.daily_cap = daily_cap
        self.seen_items: list[str] = []
        self.seen_epids: list[str] = []
        self._item_set: set[str] = set()
        self._epid_set: set[str] = set()
        self.today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.daily_calls = 0
        self._load()

    def _load(self) -> None:
        if self.seen_path.exists():
            try:
                data = json.loads(self.seen_path.read_text(encoding="utf-8"))
                self.seen_items = list(data.get("item_ids") or [])[-60000:]
                self.seen_epids = list(data.get("epids") or [])[-50000:]
                self._item_set = set(self.seen_items)
                self._epid_set = set(self.seen_epids)
            except Exception:
                pass
        if self.budget_path.exists():
            try:
                data = json.loads(self.budget_path.read_text(encoding="utf-8"))
                if data.get("date") == self.today:
                    self.daily_calls = int(data.get("calls") or 0)
            except Exception:
                pass

    def mark_seen(self, item_id: str, epid: str | None) -> None:
        if item_id and item_id not in self._item_set:
            self._item_set.add(item_id)
            self.seen_items.append(item_id)
        if epid and epid not in self._epid_set:
            self._epid_set.add(epid)
            self.seen_epids.append(epid)

    def already_seen(self, item_id: str, epid: str | None) -> bool:
        if item_id and item_id in self._item_set:
            return True
        return bool(epid and epid in self._epid_set)

    def can_call_getitem(self, run_budget: int) -> bool:
        if self.daily_calls >= self.daily_cap:
            return False
        return self.daily_calls < run_budget  # budget run applicato dal chiamante

    def record_call(self) -> None:
        self.daily_calls += 1
        self.save()

    def save(self) -> None:
        self.seen_path.write_text(
            json.dumps(
                {
                    "item_ids": self.seen_items[-60000:],
                    "epids": self.seen_epids[-50000:],
                }
            ),
            encoding="utf-8",
        )
        self.budget_path.write_text(
            json.dumps({"date": self.today, "calls": self.daily_calls}),
            encoding="utf-8",
        )


def run_ebay_harvest(
    config: Config,
    *,
    limit: int = 200,
    get_item_budget: int = 400,
    daily_getitem_cap: int = 2000,
    max_pages_per_target: int = 6,
    targets: Sequence[EbayHarvestTarget] | None = None,
    client: Any | None = None,
    write_files: bool = True,
    progress: Progress | None = None,
    sort: str = "newlyListed",
) -> HarvestRunResult:
    """eBay Browse API: GTIN reali con cache item/epid e budget getItem sicuro.

    ``sort``: ``"newlyListed"`` per scoprire codici freschi; ``"price"`` per
    cercare gli annunci piu' economici di query ad alto valore Momox.
    """
    _load_dotenv()
    emit = progress or (lambda _m: None)
    active_targets = list(targets or DEFAULT_EBAY_HARVEST_TARGETS)
    owns_client = client is None
    if client is None:
        settings = config.integrations.ebay
        client = EbayBrowseScraper(
            marketplace_id=settings.marketplace_id,
            environment=settings.environment,
            delay_range=(0.25, 0.45),
            progress_callback=None,
        )
    state = _EbayHarvestState(config.paths.data_dir / "cache", daily_getitem_cap)
    run_detail_calls = 0
    offsets = {t.key: 0 for t in active_targets}
    exhausted: set[str] = set()
    junk_re = _ebay_junk_re()

    emit(
        f"[*] eBay Browse API: {len(active_targets)} target (GTIN esatti), "
        f"limite nuovi={limit}, budget getItem run={get_item_budget} "
        f"(usate oggi {state.daily_calls}/{state.daily_cap})."
    )
    with HarvestSink(config, "ebay", write_files=write_files, progress=emit) as sink:
        stop_reason = ""
        try:
            while True:
                if limit and sink.new_items >= limit:
                    break
                active = [t for t in active_targets if t.key not in exhausted]
                if not active:
                    break
                for target in active:
                    if limit and sink.new_items >= limit:
                        break
                    page_num = offsets[target.key] // 50
                    if page_num >= max_pages_per_target:
                        exhausted.add(target.key)
                        continue
                    try:
                        summaries = client.search_raw_summaries(
                            query=target.query,
                            category_ids=target.category_ids,
                            limit=50,
                            offset=offsets[target.key],
                            min_price=target.min_price,
                            sort=sort,
                            condition="USED",
                        )
                    except Exception as exc:
                        emit(f"  [!] eBay ricerca {target.key} interrotta ({exc}); proseguo con gli altri target.")
                        exhausted.add(target.key)
                        continue
                    offsets[target.key] += 50
                    if not summaries:
                        exhausted.add(target.key)
                        continue

                    cats_ok = {c.strip() for c in target.category_ids.split(",") if c.strip()}
                    filtered_items: list[dict[str, Any]] = []
                    for item in summaries:
                        iid = str(item.get("itemId") or "")
                        epid = str(item.get("epid") or "") or None
                        item_cats = {
                            str(c.get("categoryId"))
                            for c in (item.get("categories") or [])
                            if isinstance(c, dict)
                        }
                        if cats_ok and not (item_cats & cats_ok):
                            continue
                        title = str(item.get("title") or "")
                        if junk_re.search(title):
                            continue
                        if iid and iid in state._item_set and not epid:
                            continue
                        filtered_items.append(item)

                    # Livello 1 gratuito: GTIN gia' presenti nel summary.
                    page_new = 0
                    for item in filtered_items:
                        for gtin in extract_gtins_from_summary(item):
                            if limit and sink.new_items >= limit:
                                break
                            if sink.add(
                                HarvestedCode(
                                    code=gtin,
                                    title=str(item.get("title") or ""),
                                    market_hint=target.market_hint,
                                    source="ebay",
                                    source_url=str(item.get("itemWebUrl") or ""),
                                    list_price=(item.get("price") or {}).get("value"),
                                    notes=f"target={target.key}; livello=summary",
                                )
                            ):
                                page_new += 1

                    # Livello 2: getItem con priorita' a quelli catalogati (epid) e dedup per epid.
                    ordered_items = sorted(
                        filtered_items, key=lambda x: 0 if x.get("epid") else 1
                    )
                    for item in ordered_items:
                        if limit and sink.new_items >= limit:
                            break
                        if run_detail_calls >= get_item_budget or state.daily_calls >= state.daily_cap:
                            break
                        iid = str(item.get("itemId") or "")
                        epid = str(item.get("epid") or "") or None
                        if not iid or state.already_seen(iid, epid):
                            state.mark_seen(iid, epid)
                            continue
                        state.mark_seen(iid, epid)
                        state.record_call()
                        run_detail_calls += 1
                        try:
                            gtins = client.get_item_gtins(iid)
                        except Exception as exc:
                            emit(f"  [!] eBay getItem errore ({exc}); passo al prossimo item.")
                            continue
                        for gtin in gtins:
                            if limit and sink.new_items >= limit:
                                break
                            if sink.add(
                                HarvestedCode(
                                    code=gtin,
                                    title=str(item.get("title") or ""),
                                    market_hint=target.market_hint,
                                    source="ebay",
                                    source_url=str(item.get("itemWebUrl") or ""),
                                    list_price=(item.get("price") or {}).get("value"),
                                    notes=(
                                        f"target={target.key}; epid={epid or ''}; "
                                        f"prezzo_annuncio_ebay={(item.get('price') or {}).get('value')} EUR; "
                                        "livello=getItem_gtin"
                                    ),
                                )
                            ):
                                page_new += 1
                        if run_detail_calls % 25 == 0:
                            emit(
                                f"  [ebay] getItem chiamate {run_detail_calls}/{get_item_budget} "
                                f"| nuovi GTIN nella run: {sink.new_items}"
                            )
                    emit(
                        f"  [ebay:{target.key}] pagina offset {offsets[target.key] - 50}: "
                        f"nuovi cumulati {sink.new_items}{f'/{limit}' if limit else ''} "
                        f"| getItem usati {run_detail_calls}"
                    )
            stop_reason = "limite raggiunto" if (limit and sink.new_items >= limit) else "target esauriti o budget raggiunto"
        finally:
            state.save()
            result = sink.close()
            result.notes.append(
                f"getItem chiamate nella run: {run_detail_calls} (totale giornaliere {state.daily_calls}/{state.daily_cap})"
            )
            if owns_client:
                close = getattr(client, "session", None)
                if close is not None and hasattr(close, "close"):
                    close.close()
    emit(f"[v] eBay harvest completato ({stop_reason}): {result.new_items} nuovi codici, {result.duplicates} duplicati.")
    return result


def run_medimops_niche_harvest(
    config: Config,
    *,
    limit: int = 200,
    tokens: Sequence[str] | None = None,
    max_pages: int = 6,
    batch_size: int = 40,
    client: MedimopsCatalogClient | None = None,
    write_files: bool = True,
    progress: Progress | None = None,
) -> HarvestRunResult:
    """Nicchie Medimops ad alto valore con salto degli URL gia' scaricati in passato."""
    selected = select_extra_niche_catalogs(tokens)
    settings = config.integrations.medimops
    owns_client = client is None
    client = client or MedimopsCatalogClient(
        min_delay=settings.min_delay,
        max_delay=settings.max_delay,
        timeout=settings.timeout,
        retries=settings.retries,
    )

    with HarvestSink(config, "medimops_niche", write_files=write_files, progress=progress) as sink:
        def accept(target: Any, item: Any, code: str) -> bool:
            return sink.add(
                HarvestedCode(
                    code=code,
                    title=item.title,
                    market_hint=target.market,
                    source="medimops_niche",
                    source_url=item.product_url,
                    list_price=item.price,
                    notes=f"catalogo={target.key}; {target.profit_hint}; prezzo_medimops={item.price} EUR",
                )
            )

        try:
            outcome = run_medimops_crawl(
                client,
                selected,
                accept,
                limit=limit,
                batch_size=batch_size,
                max_pages=max_pages,
                progress=progress,
                should_skip_url=sink.should_skip_url,
            )
            result = sink.close()
            result.duplicates = max(result.duplicates, outcome.stats.duplicates)
            result.skipped_filter = outcome.stats.skipped_filter
            result.notes.append(
                f"skip URL prodotto gia' noti prima del download attivo; "
                f"item Medimops analizzati (nuove pagine): {sink.new_items + outcome.stats.duplicates + outcome.stats.skipped_filter + outcome.stats.skipped_no_code}"
            )
        finally:
            if owns_client:
                client.close()
    return result


def run_product_harvest(
    config: Config,
    source: str,
    *,
    limit: int = 200,
    progress: Progress | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Dispatcher unico usato da CLI e dashboard per le nuove fonti.

    ``limit`` e' il numero massimo di codici NUOVI della singola fonte; per non
    rendere un run multi-fonte infinito ogni fonte rispetta inoltre il proprio
    tetto di pagine/pagine-ricerca di sicurezza.
    """
    name = source.strip().lower()
    lim = max(0, int(limit))
    if name == "googlebooks":
        result = run_googlebooks_harvest(config, limit=lim or 200, progress=progress, **kwargs)
    elif name == "musicbrainz":
        result = run_musicbrainz_harvest(config, limit=lim or 200, progress=progress, **kwargs)
    elif name == "ebay":
        result = run_ebay_harvest(config, limit=lim or 150, progress=progress, **kwargs)
    elif name in {"medimops_niche", "medimops-plus"}:
        result = run_medimops_niche_harvest(config, limit=lim or 150, progress=progress, **kwargs)
    else:
        raise ValueError(f"Sorgente harvest sconosciuta: {source}")

    payload = result.as_payload()
    payload["new_items"] = result.new_items  # uniforme con le run storiche
    return payload


_NEW_SOURCE_RUNNERS = {
    "googlebooks": run_googlebooks_harvest,
    "musicbrainz": run_musicbrainz_harvest,
    "ebay": run_ebay_harvest,
    "medimops_niche": run_medimops_niche_harvest,
}


def run_new_sources_harvest(
    config: Config,
    *,
    sources: Sequence[str] = ("googlebooks", "musicbrainz", "ebay"),
    limit_per_source: int = 200,
    progress: Progress | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Esegue piu' nuove fonti in sequenza senza fermarsi se una fallisce.

    Scrive un unico file TXT cumulativo con tutti i nuovi codici raccolti nel batch:
    ``data/candidates/harvest_batch_new_codes.txt`` (pronto per ``arbitrage scan``).
    """
    emit = progress or (lambda _m: None)
    per_source: dict[str, Any] = {}
    combined: dict[str, str] = {}
    order: list[str] = []

    for raw_source in sources:
        key = raw_source.strip().lower()
        if key in {"medimops-plus"}:
            key = "medimops_niche"
        fn = _NEW_SOURCE_RUNNERS.get(key)
        if fn is None:
            raise ValueError(f"Sorgente harvest sconosciuta: {raw_source}")
        emit(f"\n========== Nuova fonte harvest: {key} ==========")
        try:
            result: HarvestRunResult = fn(
                config, limit=limit_per_source, progress=progress, **kwargs
            )
            per_source[key] = result.as_payload()
            per_source[key]["new_items"] = result.new_items
            for det in result.details:
                code = det["code"]
                if code not in combined:
                    combined[code] = det.get("title") or ""
                    order.append(code)
        except Exception as exc:
            msg = str(exc)
            if "annullato" in msg.lower():
                raise
            emit(f"[!] Fonte {key} terminata con errore ({msg}); continuo con le altre fonti.")
            per_source[key] = {"source": key, "error": msg, "new_items": 0}

    candidates_root = config.paths.data_dir / "candidates"
    candidates_root.mkdir(parents=True, exist_ok=True)
    export_dir = config.paths.data_dir / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    batch_txt = candidates_root / "harvest_batch_new_codes.txt"
    batch_json = export_dir / "harvest_batch_new_codes.json"
    lines = ["# Nuovi codici raccolti nel batch di harvesting (pronto per arbitrage scan)"]
    for code in order:
        title = combined[code]
        lines.append(f"{code} | {title}" if title else code)
    tmp_txt = batch_txt.with_suffix(".txt.tmp")
    tmp_txt.write_text("\n".join(lines) + ("\n" if len(lines) > 1 else ""), encoding="utf-8")
    tmp_txt.replace(batch_txt)

    summary_payload = {
        "sources": list(per_source.keys()),
        "per_source": per_source,
        "new_items": sum(int((v or {}).get("new_items") or 0) for v in per_source.values()),
        "unique_new_codes": len(order),
        "batch_codes_file": str(batch_txt),
        "errors": {
            k: v["error"] for k, v in per_source.items() if isinstance(v, dict) and v.get("error")
        },
    }
    tmp_json = batch_json.with_suffix(".json.tmp")
    tmp_json.write_text(
        json.dumps(_jsonable(summary_payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_json.replace(batch_json)
    summary_payload["batch_json_file"] = str(batch_json)
    return _jsonable(summary_payload)
