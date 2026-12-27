# Architecture

GP Arbitrage is a local-first Python application. It has no external database server and no hosted web backend: everything runs in the local Python process and stores data in local SQLite databases and JSON/CSV/TXT files.

## 1. Module map

| Package | Responsibility |
|---|---|
| `arbitrage.core` | GTIN/ISBN normalization (`identifiers.py`), Pydantic domain models (`BuybackQuote`, `Listing`, `Opportunity`, `Candidate`), Pydantic TOML configuration loader (`config.py`) |
| `arbitrage.integrations.buyback` | `MomoxClient` (`GET /api/v4/media/offer/?ean=...`) with `AdaptiveDelay` and retry logic |
| `arbitrage.integrations.marketplaces` | `EbayBrowseScraper` (OAuth Browse API + exact `gtin` and `getItem` GTIN helpers), `SubitoBrowseScraper` (Hades API, code-only `isbn_only` mode), `VintedBrowseScraper` |
| `arbitrage.integrations.catalogs` | Catalog clients: `MedimopsCatalogClient`, `GoogleBooksClient`, `MusicBrainzClient` |
| `arbitrage.markets.product_scan` | **Unified global Momox product scanner** (two-phase pipeline, shared by `scan` and `legacy scan`) |
| `arbitrage.markets.product_harvest` | **Unified harvester persistence and runners** for the new structured sources and Medimops niches |
| `arbitrage.markets.books` / `media` / `discovery` | Classic market-specific pipelines (`BooksPipeline`, `MediaPipeline`), valuation service (`BookValuationService`), commercial rules (`BookRules`), exports, legacy harvesters |
| `arbitrage.registry` | Cross-market code registry (`data/registry/codes.db`), source provenance, triage states and deduplicated code events |
| `arbitrage.storage` | Per-market SQLite DB access, business ledgers, consistent SQLite backups |
| `arbitrage.dashboard` | Stdlib `ThreadingHTTPServer`, `DashboardService`, vanilla JS single-page dashboard |

## 2. Storage model and invariants

### Per-market SQLite databases
Each product market has its own SQLite file (configured in `config/arbitrage.toml`):
- `data/markets/books.db`
- `data/markets/cd.db`
- `data/markets/dvd.db`
- `data/markets/games.db`
- `data/markets/vinyl.db`

Tables per market DB:
- `valuations` (and append-only `valuation_history`): Momox quotes, status (`offer`, `no_offer`, `error`), `item_type`.
- `listings`: marketplace offers linked by `(identifier, url)`.
- `opportunities`: commercial opportunities linked by `(identifier, url)` with buy price, Momox buyback price and margin estimates.
- `harvest_candidates`: harvested identifiers with single `source` and metadata.
- `search_state`: `(identifier, marketplace)` pairs already searched (skipped on subsequent runs unless `force=True`).

### Cross-market registry
`data/registry/codes.db` (`identifiers` table) tracks code identity, provenance (`sources` accumulates), market hint, triage `state` and `next_review_at`. It **never stores prices**.

### Business ledgers
Real purchases, sales and expenses live in separate business SQLite files (`data/business/<market>.db`), keeping accounting strictly isolated per market.

## 3. Unified global scan (`product_scan.py`)

`arbitrage scan` and `arbitrage legacy scan` call `run_product_scan`.

### Phase A — Quote and route
1. Parse and normalize candidates (`normalize_identifier`).
2. Load cached quotes from all existing market DBs plus a small JSON cache (`data/cache/momox_unmapped_quotes.json`) for unmapped Momox `item_type` quotes.
3. Filter out `discarded` identifiers from `codes.db` and apply triage deferral policy if `reevaluate=True`.
4. Query a single shared `MomoxClient` sequentially for missing quotes.
5. **Circuit breaker:** if a quote error contains `HTTP 403` or `HTTP 429` (persistent access denial/rate limit), stop the Momox loop immediately without saving error quotes to market DBs; continue Phase B for quotes already obtained.
6. Route quotes via `MOMOX_ITEM_TYPE_MARKET`:
   - `book` → `books`
   - `game` / `videogame` → `games`
   - `dvd` / `blu-ray` / `bluray` → `dvd`
   - `cd` → `cd` (this also routes vinyl releases that Momox labels `cd` to `cd`, where they actually get searched instead of failing `wrong_item_type` on `vinyl`)
   - `vinyl` / `record` → `vinyl`
   - Missing `item_type` → `books` only when `identifier_kind == "isbn"` (starts with 978/979)
   - Any other non-empty `item_type` → recorded in `new_item_types` and cached for reuse.

### Phase B — Search marketplaces with clean adapters
- Upsert quotes **only** into the DB of their routed market (`target_m`).
- Search only offers with `price > destination_market.min_buyback_price` (or global `--min-price` override).
- Run `BooksPipeline` for `books` and `MediaPipeline` for media markets, but with Phase B wrapped in `_NeverCallProvider` so a marketplace pass can never trigger a Momox call.
- Scrapers in unified mode:
  - `_EbayGtinSource` calls `EbayBrowseScraper.search_by_gtin` (`gtin=` parameter, server-side product matching).
  - `SubitoBrowseScraper` with `isbn_only=True` (category `38` for books, no category for other media, and no `title_resolver` Momox re-call).
  - `_LimitScraper` caps Vinted results to the configured `limit`.
- `_TrackingScraper` records listing URLs actually returned during the run; unless `include_cached_opportunities=True`, the unified result only includes those fresh listings.

## 4. Harvesting pipeline (`product_harvest.py`)

- `HarvestSink` persists new codes through three channels:
  1. `harvest_candidates` in the hint market's DB (inserted **only if absent**, so existing rows' `source` is never overwritten by another harvester).
  2. Append-only per-source text files `data/candidates/<bucket>/<source>.txt` in `CODE | Title` format (non-book codes without a configured market hint go to `bucket = general`).
  3. Batch registration in `codes.db` via `CodeRegistry` with commits every 200 codes.
- Every run writes `data/candidates/harvest_latest_new_codes.txt` (ready to feed directly to `arbitrage scan`) and full JSON details in `data/exports/harvest_latest_new_codes.json`.
- Multi-source orchestration (`run_new_sources_harvest`) runs sources sequentially, tolerates non-cancellation failures per source, and writes `data/candidates/harvest_batch_new_codes.txt` with all unique new codes from the batch.

## 5. Listing reliability filter (`temp/filtro_annunci/filter.py`)

Standalone post-processor reading `annunci.json` (flat list of `{url, isbn_target, titolo_target, valutazione_momox}`):
1. Loads valid cache entries (`cache_valutazioni.jsonl`) and re-evaluates legacy-format items according to `FILTER_LOGIC_VERSION` (currently `3`), reusing cached listing text when available to avoid unnecessary HTTP requests.
2. Scrapes listings with `curl_cffi` (Chrome TLS impersonation), shared per-host `HostController` rate limiting and circuit breaker, plus a Subito Hades exact-listing fallback.
3. Applies deterministic regex pre-filtering (`pre_filtra_testo`) for explicit PDF/photocopy/spiral/stamp keywords (with explicit negation handling and word-context requirements).
4. Batches remaining listings to Gemini (`response_schema` JSON schema, `item_id` mapping, model fallback and retry/backoff with `RPM_LIMIT`).
5. Normalizes scores and computes `affidabile` (`score >= 65`, `is_original=True`, `is_exact_match=True`) and `conveniente` (true only when price margin is positive **and** the listing is verified reliable/exact match with no ISBN mismatch).
6. Writes atomic JSON/Markdown reports with Windows `os.replace` retry logic on transient file locks (`WinError 5/32/33`) and snapshot failure isolation so an editor or antivirus lock can never kill a run.
