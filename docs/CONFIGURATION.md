# Configuration

Configuration is split cleanly into **non-secret TOML settings** (version-controlled) and **secrets via environment variables** (never committed).

## 1. TOML configuration (`config/arbitrage.toml`)

Loaded with `load_config` (Pydantic validation and cross-market isolation checks). Override path with:
- `arbitrage --config path/to/custom.toml ...` (before subcommand), or
- environment variable `ARBITRAGE_CONFIG`.

Relative paths are resolved from the repository root. Two markets cannot share the same market or business database file, and markets with `pipeline = "media"` require a `[markets.<name>.media]` section.

### Top-level sections
| Section | Main keys | Description |
|---|---|---|
| `general` | `currency`, `timezone`, `default_market` | Global defaults (`EUR`, `Europe/Rome`, `books`) |
| `paths` | `data_dir`, `books_db`, `games_db`, `business_db`, `exports_dir`, `legacy_results` | Local paths (all under ignored `data/`) |
| `triage` | `watch_ratio`, `dormant_ratio`, `review_days_*` | Triage review intervals in days per state |
| `business` | `database`, `currency`, `default_market` | Global fallback business DB when isolation not configured |

### Markets (`[markets.<name>]`)
Configured markets: `books` (`pipeline = "books"`), `cd`, `dvd`, `games`, `vinyl` (`pipeline = "media"`).

Per market:
- `enabled`, `label`, `database`, `business_database`, `currency`
- `min_buyback_price` — minimum Momox buyback quote needed to search marketplaces (strictly `>` in `BookValuationService.is_valuable`; `books` default €6.50, media default €8.00).
- `min_gross_margin` — minimum gross margin `buyback_price - listing_price` (strict `>` in `BookRules`, default €4.00).
- `[markets.<name>.estimates]` — `inbound_shipping`, `outbound_shipping`, `marketplace_fee_percent`, `packaging` (used to compute informative `net_margin` and `ratio`; filtering decisions remain gross-margin based).
- `[markets.<name>.media]` (for media markets): `valuation_provider` (`"momox"`), `item_types`, `scrapers`, `ebay_category_ids`, `ebay_condition`.
- `[markets.books.discovery]` — legacy `scan2`/discovery settings (`item_types`, `allow_unknown_item_type`, `scrapers`, `ebay_category_ids`).

### Integrations
| Section | Keys |
|---|---|
| `[integrations.momox]` | `enabled`, `endpoint`, `marketplace_id` (`momox_it`), `min_delay` (0.2s), `max_delay` (10.0s), `retries` |
| `[integrations.medimops]` | `enabled`, `min_delay`, `max_delay`, `timeout`, `retries` |
| `[integrations.ebay]` | `enabled`, `marketplace_id` (`EBAY_IT`), `environment` (`production`), `category_ids`, `condition`, `delay_min`, `delay_max` |
| `[integrations.vinted]` | `enabled`, `domain`, `max_pages` (10), `per_page` (96), `request_delay` |
| `[integrations.subito]` | `enabled`, `impersonate` (`chrome`), `timeout`, `max_retries`, `retry_backoff`, `min_delay` (0.6), `max_delay` (1.4), optional `category`, `shippable_only` |

> **Important on `integrations.subito.category`:** this setting is global (shared by books, media/games and discovery). Keep it commented: the books runners automatically pass `default_category = "38"` (`Libri e Riviste`, verified Hades ID; `37` is not books) when no explicit category is set.

---

## 2. Environment variables (`.env`)

Loaded via `python-dotenv` from `.env` (or process environment). Never printed by `doctor` or exported to files.

| Variable | Used by | Notes |
|---|---|---|
| `MOMOX_API_TOKEN` | `MomoxClient` | Sent as `X-API-TOKEN` header; never written to disk |
| `MOMOX_CLIENT_VERSION` | `MomoxClient` (optional) | Sent as `X-CLIENT-VERSION` only if non-empty |
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | eBay OAuth client credentials | Base64 Basic auth to `/identity/v1/oauth2/token` |
| `EBAY_ENVIRONMENT` | eBay host selection | `production` or `sandbox` |
| `GOOGLE_BOOKS_API_KEY` | Google Books harvest / title lookup | Optional but recommended for daily quota |
| `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | `temp/filtro_annunci/filter.py` | LLM scoring step only |
| `GEMINI_MODEL` / `GEMINI_FALLBACK_MODEL` | `filter.py` model selection | Defaults `gemini-3.5-flash-lite` and `gemini-2.5-flash` |
| `SCRAPING_WORKERS` | `filter.py` scraper concurrency | Default `2`; set `1` for gentle sequential scraping when rate-limited |
| `SNAPSHOT_MIN_INTERVAL` | `filter.py` full JSON snapshot interval | Default `15.0` seconds |

For the reliability filter, `temp/filtro_annunci/.env` can also be used to keep filter-specific overrides separate from the root `.env`.
