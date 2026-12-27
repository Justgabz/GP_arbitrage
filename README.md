# GP Arbitrage

**Local Momox buyback arbitrage research platform** for books, CDs, DVDs/Blu-rays, vinyl records, and video games.

GP Arbitrage discovers product identifiers (ISBN / EAN / UPC / GTIN) from structured catalog APIs and niche catalogs, quotes real buyback prices from Momox, searches marketplace listings on **eBay**, **Vinted**, and **Subito.it**, filters listing reliability with an optional LLM-assisted filter, and keeps a per-market business ledger — all driven from either a unified CLI or a local web dashboard.

> **Disclaimer:** This is a personal research tool. It is not affiliated with, endorsed by, or supported by Momox, eBay, Vinted, Subito.it, Medimops, Google, or MusicBrainz. Use it responsibly, respect each service's terms of service and rate limits, and verify listing condition and product match manually before purchasing.

---

## Key features

| Area | What it does |
|---|---|
| **Unified global scan (`scan`)** | `arbitrage scan` and `arbitrage legacy scan` share one two-phase engine: quote each code on Momox **at most once**, route it to the right market by Momox's real `item_type`, then search listings and evaluate margins using that market's rules. |
| **Cross-DB quote reuse & safety** | Reuses Momox valuations already cached in *any* market database, skips `discarded` codes from the code registry, and stops Momox calls immediately on persistent `HTTP 403/429` responses. |
| **Database & business isolation** | Each product family (`books`, `cd`, `dvd`, `games`, `vinyl`) has its own market SQLite database and isolated business ledger. Valuations are only written to the DB matching their Momox product type. |
| **GTIN-first harvesting** | New structured sources produce **real GTIN/ISBN/barcodes** instead of guessing ISBNs from free-text titles: Google Books (per-edition ISBN with strict language check), MusicBrainz (real barcodes with CD vs vinyl format), eBay Browse API (`getItem` GTIN with `epid` dedup and daily call budgets). |
| **Niche & legacy harvesters** | Medimops base catalogs plus high-value niche catalogs with pre-download URL skipping, Vinted book ISBN search, Edizioni Simone / Open Library catalogs, and multi-source batch runs. |
| **Clean listing searches** | Subito searches by exact ISBN/code (`isbn_only`, book category `38` for books), eBay searches via exact `gtin=` parameter, and Vinted results are capped to `--limit`. |
| **Reliability filter (`filter.py`)** | Optional standalone filter (`temp/filtro_annunci/filter.py`) scrapes candidate listings, applies deterministic copy/PDF/spiral pre-filters, scores `is_original` and `is_exact_match` via Gemini in batches, orders all items (competitions included) by reliability score, and computes price margins gated by reliability. |
| **Business ledger & registry** | Track purchases, sales, expenses, margins, and ROI per market; maintain a cross-market code registry (`codes.db`) with state triage (`new`, `candidate`, `watch`, `dormant`, `no_offer`, `error`, `discarded`) and SQLite-consistent backups. |
| **Local web dashboard** | Zero-dependency HTTP dashboard (`ThreadingHTTPServer`) with scan/harvest launch & live progress, candidate file loading (including a deduplicated "Add all files" action), business ledger forms, configuration editor, and backups. |

---

## Architecture at a glance

The unified scan runs in **two isolated phases** (`src/arbitrage/markets/product_scan.py`):

1. **Phase A — Global Momox quotation & routing**
   - Normalize and deduplicate all input identifiers (ISBN-10 → ISBN-13, UPC-12 → EAN-13, EAN-8 validated).
   - Load cached quotes across all market databases; call a single shared `MomoxClient` only for unknown/expired codes.
   - Route each non-error quote by Momox `product.type`:
     - `book` → `books`, `game` → `games`, `dvd` → `dvd`, `cd` → `cd`, vinyl types → `vinyl`.
   - Unmapped/new `item_type` values returned by Momox are reported in `new_item_types` (and cached so they are not re-queried on every run), helping discover new categories Momox buys.

2. **Phase B — Market listing search & economics**
   - Persist each valuation **only** in its matching market database (even `no_offer` or below-threshold offers are cached for reuse).
   - Apply the destination market's `min_buyback_price` and `BookRules` (`min_gross_margin` strict `>` plus cost estimates).
   - Search only selected marketplaces using exact code/GTIN queries and keep in the run output only listings actually returned during that run (`include_cached_opportunities=False` by default).
   - Export per-market reports and write a **cumulative, multi-market `annunci_campione.json`** ready for the reliability filter.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for details.

---

## Requirements

- Python **3.11+** (tested on 3.13)
- SQLite (bundled with standard Python)
- Optional API credentials depending on which features you use:
  - **Momox**: `MOMOX_API_TOKEN` (required for buyback valuations)
  - **eBay**: `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET` (for eBay search and eBay GTIN harvesting)
  - **Google Books**: `GOOGLE_BOOKS_API_KEY` (optional, recommended for higher daily quota)
  - **Gemini**: `GEMINI_API_KEY` (only for the optional `filter.py` LLM scoring step)

---

## Installation

```bash
# 1. Clone and enter the repository
git clone https://github.com/Justgabz/GP_arbitrage.git
cd GP_arbitrage

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 3. Install the package with development dependencies
python -m pip install -U pip
python -m pip install -e ".[dev]"

# 4. Configure credentials (never committed)
cp .env.example .env       # Windows PowerShell: Copy-Item .env.example .env
# Edit .env and fill in your own API tokens/keys.

# 5. Initialize local databases
arbitrage db init --all

# 6. Verify installation and run the offline test suite
arbitrage doctor
pytest -q
```

For full cross-platform setup and PC-to-PC migration instructions, see [`SETUP.md`](SETUP.md).

---

## Quick start

### 1. Harvest new product codes

New structured sources (recommended):

```bash
# Run Google Books -> MusicBrainz -> eBay sequentially into one unified code file
arbitrage harvest nuove-fonti --limit-per-source 200

# Or run individual sources:
arbitrage harvest googlebooks --limit 300
arbitrage harvest musicbrainz --limit 200 --media all   # all | cd | vinyl
arbitrage harvest ebay --limit 200 --get-item-budget 400 --sort newlyListed
arbitrage harvest medimops-niche --limit 150
```

Legacy sources remain available (`arbitrage harvest medimops`, `arbitrage harvest vinted -- --mode isbn`, `arbitrage harvest catalogs -- --limit 100`). Note the `--` separator for the legacy pass-through wrappers.

Harvester output files (in `CODICE | Title` format) are written under `data/candidates/<market>/<source>.txt`, and each run also updates `data/candidates/harvest_latest_new_codes.txt` with the new codes from that run.

### 2. Run the unified global Momox scan

`scan` and `legacy scan` are the same unified scanner and accept mixed ISBN/EAN files:

```bash
# Scan codes harvested in the multi-source batch across all Momox markets
arbitrage scan data/candidates/harvest_batch_new_codes.txt

# Restrict to specific marketplaces or limit listings per marketplace
arbitrage scan input_codes.txt --scrapers ebay subito --limit 30

# Restrict destination to a single market (optional; default is all Momox markets)
arbitrage scan input_codes.txt --market books

# Book-only Momox valuation without marketplace search
arbitrage value input_codes.txt
```

The unified scanner writes per-market exports under `data/exports/<market>/` and a combined `annunci_campione.json` in the repository root (suitable as input to `filter.py`).

### 3. (Optional) Reliability filtering with `filter.py`

The listing reliability filter lives in `temp/filtro_annunci/filter.py` (only source code is tracked; caches, `.env` and outputs in that folder are gitignored):

1. Copy `annunci_campione.json` to `temp/filtro_annunci/annunci.json`.
2. Ensure `GEMINI_API_KEY` is in `.env` (or `temp/filtro_annunci/.env`) or environment variables. Install `google-genai` optionally (`pip install -e ".[llm]"`) or let the built-in `requests` REST fallback handle calls.
3. Run from `temp/filtro_annunci/`:

```bash
python filter.py            # resume from cache (default)
python filter.py --no-llm   # scraping + deterministic pre-filter only (no LLM calls)
python filter.py --from-zero # archive previous cache/outputs and re-evaluate from scratch
```

Outputs (all local, gitignored):
- `report_affidabilita.md` — one unified list ordered by score (competitions evaluated and interleaved, tagged `(CONCORSO)`).
- `libri_concorso.md` / `libri_concorso.json` — only competition books, sorted by score.
- `annunci_valutati.json` — complete structured results, with `affidabile` and `conveniente` gated by reliability, product match and original-copy checks.

### 4. Launch the local dashboard

```bash
arbitrage dashboard --host 127.0.0.1 --port 8765
```

Then open <http://127.0.0.1:8765>. The dashboard provides:
- **Scan products Momox**: unified multi-product scan (default), classic single-market, or discovery mode; load a single candidate file or **Add all files** (deduplicated merge across all candidate files).
- **Scan discovery**: legacy discovery pipeline for Medimops-derived candidates.
- **Harvester**: launch new structured sources (`Google Books`, `MusicBrainz`, `eBay`, `Medimops niches`, or the combined `New sources` batch) or legacy sources, with live progress and cancellation.
- **Business**: record purchases, sales and expenses per market and view profitability.
- **Configuration / Data & backups**: edit non-secret TOML settings and create SQLite-consistent backups.

---

## Main CLI reference

| Command | Purpose |
|---|---|
| `arbitrage doctor` | Check imports, configuration, and presence of environment credentials |
| `arbitrage db init --all` | Initialize market databases and business ledgers |
| `arbitrage db status` | Show database record counts and status |
| `arbitrage db backup` | Create consistent SQLite backups via the SQLite backup API |
| `arbitrage codes sync\|triage\|status\|export` | Maintain and export the cross-market code registry and triage state |
| `arbitrage scan <input>` | **Unified global scan**: Momox valuation once + routing + marketplace search |
| `arbitrage legacy scan <input>` | Identical alias of `arbitrage scan` |
| `arbitrage value <input>` | Momox valuation only for books |
| `arbitrage media value\|scan` | Legacy media-specific pipeline (`--market cd\|dvd\|games\|vinyl`) |
| `arbitrage scan2` (`discovery`) | Legacy discovery pipeline using `discovery_settings` |
| `arbitrage harvest ...` | Harvest from `googlebooks`, `musicbrainz`, `ebay`, `medimops-niche`, `nuove-fonti`, `medimops`, `vinted`, `catalogs` |
| `arbitrage business purchase\|sale\|expense\|report` | Track real transactions and compute ROI per market |
| `arbitrage dashboard` | Start the local web dashboard |
| `arbitrage bench ...` | Summarize and diff Momox valuation snapshots |

Full options and examples are in [`docs/CLI.md`](docs/CLI.md).

---

## Configuration

Non-secret settings live in [`config/arbitrage.toml`](config/arbitrage.toml):
- Market definitions, `min_buyback_price`, `min_gross_margin`, cost `estimates`.
- Triage schedule (`[triage]`), integration rate limits, and marketplace settings.

Secrets are read **only** from environment variables (`.env` or process environment). Use `--config path/to/file.toml` before the subcommand or set `ARBITRAGE_CONFIG` to load an alternative TOML file.

Details: [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

---

## Privacy & repository hygiene

The repository is configured to keep all private or bulky runtime state local:
- `.env` and `.env.*` (except `.env.example`) are ignored and never committed.
- `data/` (all SQLite databases, backups, harvest candidates, caches and exports) is ignored.
- `annunci_campione.json` and log files are ignored.
- `temp/` tracks **only** `filter.py` and `regen_report_momox.py`; scraped listings, caches and outputs stay local.

---

## Testing

All tests run **offline** without API credentials or network access (HTTP calls are replayed or faked in temporary directories):

```bash
pytest -q
```

Current suite: **266 tests** across `tests/unit` and `tests/integration`. See [`docs/TESTING.md`](docs/TESTING.md).

---

## Project layout

```text
GP_arbitrage/
├── config/arbitrage.toml          # Non-secret configuration
├── pyproject.toml                 # Packaging and CLI entry point (arbitrage)
├── .env.example                   # Environment variables template
├── README.md, SETUP.md            # English documentation
├── docs/                          # English reference docs (+ legacy-it/ archived Italian docs)
├── scripts/                       # Maintenance / baseline comparison scripts
├── src/arbitrage/
│   ├── cli/                       # CLI commands (scan, harvest, codes, business, db, dashboard)
│   ├── core/                      # Identifiers, models, configuration, cost rules helpers
│   ├── integrations/              # Momox, eBay, Subito, Vinted, Medimops, Google Books, MusicBrainz
│   ├── markets/                   # product_scan, product_harvest, books, media, discovery, triage
│   ├── registry/                  # Cross-market code registry (codes.db) and triage sync
│   ├── storage/                   # SQLite market DBs, business DBs, atomic backups
│   └── dashboard/                 # Local HTTP server, service layer and static frontend
├── temp/filtro_annunci/filter.py  # Optional LLM reliability filter (source only is tracked)
└── tests/                         # Offline unit and integration tests
```

---

## Documentation index

- [`SETUP.md`](SETUP.md) — installation and multi-PC data handling
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — architecture, data model and invariants
- [`docs/CLI.md`](docs/CLI.md) — complete CLI reference
- [`docs/HARVESTING.md`](docs/HARVESTING.md) — harvesting sources, budgets and outputs
- [`docs/DASHBOARD.md`](docs/DASHBOARD.md) — local dashboard guide and HTTP API
- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) — configuration and environment variables
- [`docs/TESTING.md`](docs/TESTING.md) — testing guide

Archived Italian design documents are preserved under [`docs/legacy-it/`](docs/legacy-it/) for historical reference.
