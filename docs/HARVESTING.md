# Harvesting Guide

Harvesting is separated from valuation: harvesters produce **candidate product identifiers**, while Momox decides whether it actually buys a product and at what price.

## 1. Available sources

### New structured sources (GTIN/barcodes, recommended)

| Source | Command | Identifier origin | Market hint / routing |
|---|---|---|---|
| **Google Books** | `arbitrage harvest googlebooks` | `volumeInfo.industryIdentifiers` `ISBN_13` (or `ISBN_10` converted) of a **single edition** | `books` |
| **MusicBrainz** | `arbitrage harvest musicbrainz` | Release `barcode` (EAN-13 or UPC-12 → EAN-13) validated by checksum | `cd` or `vinyl` from `media[].format` |
| **eBay Browse API** | `arbitrage harvest ebay` | Top-level `gtin`, `product.gtins`, `additionalProductIdentities`, `localizedAspects`, title/shortDescription fallback | Target category hint (`books`, `cd`, `dvd`, `games`, `vinyl`) |
| **Medimops niches** | `arbitrage harvest medimops-niche` | JSON-LD `productID` / `gtin13` / EAN table on Medimops product pages | Target niche market hint |

All hints are only initial placement suggestions: when the codes are later passed to `arbitrage scan`, final routing is always by the **real `item_type` returned by Momox**.

### Existing sources (kept for compatibility)
- `arbitrage harvest medimops` — 10 base catalog targets across games, music, movies and books. Note that `min_list_price` filters the **Medimops selling price**, not a Momox valuation.
- `arbitrage harvest vinted -- --mode isbn` — searches Vinted book keywords and resolves ISBNs from titles. Writes `ISBN | Title` lines to `data/estrazione_libri/isbn_potenziali.txt` and registers them in `codes.db`.
- `arbitrage harvest catalogs -- --limit 100` — Edizioni Simone cards (price ≥ €30) and Open Library queries. Writes/merges `isbn_potenziali.{txt,csv}` non-destructively.

---

## 2. Source-specific details and rate limits

### Google Books
- 26 curated high-value niches: Italian medical (internal medicine, anatomy, pharmacology, surgery, nursing, dentistry, pediatrics, physiotherapy), law/codes/public competitions, economics/accounting, engineering, math/physics, CS/programming, psychology, plus English technical/medical textbook niches.
- **Strict language enforcement:** Google Books' `langRestrict` is only a hint (it can return e.g. Spanish volumes for `langRestrict=it`), so the runner also checks `volumeInfo.language` explicitly.
- Filters `pageCount >= min_pages` and `publishedDate` year ≥ `min_year` when present to reduce old editions Momox rejects.
- Requests use `orderBy=newest` with automatic fallback to `relevance` on HTTP 400, `delay` default 0.35s, retries with backoff on `429/5xx`.
- Pagination is bounded by `max_pages_per_query` (default 8, max 960 `startIndex` window).

### MusicBrainz
- Uses single-term prefix queries `barcode:<digit>*` (`4, 5, 8, 0, 2, 9, 6, 3, 1, 7`) rather than `barcode:*` or boolean combinations — verified against public MusicBrainz `503` timeouts on heavy boolean wildcard queries.
- Respects **≥ 1.05s** between requests (official MusicBrainz rate limit is 1 req/s), sends an identifying `User-Agent`, and retries `429`/`503` honoring `Retry-After`.
- Fetches up to 100 releases per call (`inc=media`) and classifies format client-side:
  - vinyl formats (`vinyl`, `LP`, `12"`, etc.) → `market_hint = "vinyl"`
  - CD formats → `market_hint = "cd"`
  - cassette-only or digital-only releases → skipped.
- `--media all|cd|vinyl` lets you restrict output to one format.

### eBay Browse API GTIN harvesting
- Targets verified eBay IT categories with `query` keywords (`newlyListed` by default, or `price` for lowest prices first).
- Skips junk titles via a blocklist regex (`r4/flashcart`, `account`, `digital key`, `dlc`, `gift card`, `empty box`, `case only`, `missing disc`, etc.) and checks returned `categories` against the target category ID.
- Two extraction levels:
  - **Level 1 (free):** `title`, `shortDescription` and `itemSpecifics` GTINs in summaries (0 extra calls).
  - **Level 2 (budgeted):** `getItem` with `fieldgroups=PRODUCT`, prioritized for items with an `epid` and deduplicated by both `itemId` and `epid` so two listings of the same product cost one `getItem` call.
- **Budgets & persistence** (under `data/cache/`, gitignored):
  - `ebay_harvest_seen.json` — persistent seen `item_ids` and `epids` (ring-buffer capped) across runs.
  - `ebay_harvest_budget.json` — UTC daily `getItem` counter with configurable daily cap (`--daily-cap`, default 2,000) and per-run cap (`--get-item-budget`, default 400). Respects eBay's shared ~5,000 calls/day Browse quota.
- OAuth token refresh on `401` and retry/backoff on `429`/`5xx` are built in.

### Medimops niches and pre-download URL skipping
- Uses the low-level Medimops crawl engine with `should_skip_url` populated from `harvest_candidates.source_url` already stored in market DBs. Known product page URLs are skipped **before** any HTTP request for that product page.

---

## 3. Persistence rules and guarantees

`HarvestSink` (`src/arbitrage/markets/product_harvest.py`) guarantees:
1. **Non-destructive source attribution:** a row in `harvest_candidates` is inserted only when its `identifier` is not already present. It never overwrites `source = 'medimops'` rows or resets their fields.
2. **Append-only candidate files:** `data/candidates/<bucket>/<source>.txt` (or `general` when hint market is not configured). Written incrementally (flushed every 50 new codes and at close), deduplicated by normalized identifier.
3. **Batch registry commits:** all new codes are registered into `data/registry/codes.db` in batches (commit every 200 codes) with source `harvest:<source>`.
4. **Ready-to-scan files:**
   - `data/candidates/harvest_latest_new_codes.txt` — new codes of the last source run (shown directly in the dashboard candidate dropdown).
   - `data/candidates/harvest_batch_new_codes.txt` — union of unique new codes across a `nuove-fonti` multi-source batch.

`write_files=False` (`--no-files` equivalent option) writes only to databases/registry and never creates files in `data/candidates/`.

---

## 4. Recommended end-to-end workflow

```bash
# 1. Collect fresh candidate codes across niches
arbitrage harvest nuove-fonti --limit-per-source 200

# 2. Globally quote Momox (once per code) and search marketplaces for valuable offers
arbitrage scan data/candidates/harvest_batch_new_codes.txt --scrapers ebay subito --limit 30

# 3. Optional: deep reliability filtering on the combined opportunities
cp annunci_campione.json temp/filtro_annunci/annunci.json
cd temp/filtro_annunci
python filter.py
```

### Practical lessons from live runs
- **Medimops selling price ≠ Momox buyback.** Retail/used-reseller prices on Medimops (e.g. €15–20 for PS4 games) are often well above Momox offers (€2–7). Use catalog prices only as loose filters and let Momox's actual quote decide what is worth hunting.
- **Exact code/GTIN matching eliminates fake bargains** (wrong books priced at €1), at the cost of finding fewer pricing anomalies. Mispriced listings happen most on Vinted (where sellers often omit ISBNs), which is why the `filter.py` reliability layer exists.
