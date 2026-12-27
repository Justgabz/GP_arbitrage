# Web Dashboard

A local single-page dashboard served by Python's standard library (`ThreadingHTTPServer`). No Node.js or external frontend build step is required.

## Starting the dashboard

```bash
arbitrage dashboard --host 127.0.0.1 --port 8765
```

Open <http://127.0.0.1:8765> (it can also be opened automatically). After changing Python backend files, **restart** the dashboard process so the new code is loaded; after changing static files (`app.js`, `index.html`), a hard browser refresh (`Ctrl+F5`) is sufficient.

## Tabs

### Overview / Opportunities / Valuations
- Market cards with DB status, valuation counts, listing/opportunity counts and top opportunities per market.
- Filterable tables for opportunities (by market, marketplace, minimum net margin, pagination) and valuations (by status, sorted by price).

### Scan products Momox (main scan tab)
Unifies legacy books scanning with global multi-product scanning:
- **Mode selector:**
  - `Globale prodotti Momox` (default in UI): sends `pipeline: "unified"` → `run_product_scan` (two-phase global Momox routing across product types).
  - `Classica / legacy`: sends `pipeline: "legacy"` → legacy single-market pipeline (`run_scan` or `run_media_scan` depending on selected market; requires a specific market, not `all`).
  - `Discovery`: sends `pipeline: "discovery"` → `run_discovery_scan`.
- **Market selector:** includes `Tutti i prodotti Momox (auto)` (`market = "all"`) plus each configured market.
- **Candidate file selector:**
  - Lists `.txt` and `.csv` files from allowed candidate directories (`data/candidates` root and per-market/general subfolders, `data/estrazione_libri`, legacy folders for books), excluding `.tmp` and checkpoint files.
  - Each option uses a **unique relative `key`** (e.g. `estrazione_libri/isbn_potenziali.txt` vs `legacy/estrazione_libri/isbn_potenziali.txt`) so files with the same filename never collide. Labels distinguish `ATTIVO` and `STORICO legacy/`.
  - **Load selected file ("Carica nel campo"):** replaces the textarea with that file's content.
  - **Add all files ("Aggiungi tutti i file"):** loads from the global pool of all candidate files via `POST /api/candidates/load` with `{ "all": true, "market": "all" }`. The backend reads `.txt` and `.csv` (proper CSV parsing for quoted commas), validates and normalizes codes with `normalize_identifier`, deduplicates globally, and returns a compact bare-code list. The frontend then **merges and deduplicates** into the textarea without deleting lines already present.
- **Concurrency & limits:** one scan runs at a time (`409` if busy); cancellation is cooperative via `Cancel`. HTTP request body limit is **20 MB** to support large candidate lists.

### Scan discovery
Dedicated form for the legacy discovery pipeline (`pipeline: "discovery"`), with the same single-file and "Add all files" candidate loaders.

### Harvester
- **Source selector:**
  - New sources: `Nuove fonti Momox` (Google Books → MusicBrainz → eBay batch, default in UI), `Google Books`, `MusicBrainz`, `eBay Browse API`, `Medimops nicchie extra`.
  - Legacy sources (unchanged order and behavior): `all`, `medimops`, `vinted`, `catalogs`.
- Progress polling every 2s while running, cooperative `Cancel`, per-source run table and `new_codes_files` paths in results.
- New-source runs isolate non-cancellation failures per source in batch mode so remaining sources still execute.

### Business
Record purchases, sales, and expenses per market/business register and compute realized revenue, margin and ROI.

### Configuration / Data & backups
- View and edit non-secret TOML configuration (validated via Pydantic before saving; credentials only reported as boolean presence flags).
- Trigger exports, create consistent SQLite backups (via the SQLite online backup API) and download/list backups.

## HTTP API summary

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness probe (`{"ok": true}`) |
| GET | `/api/summary` | Market summaries, business aggregates, exports and backups overview |
| GET | `/api/opportunities`, `/api/valuations` | Filtered/paginated records |
| GET | `/api/business` | Business report |
| GET / POST | `/api/config` | Read or save validated configuration |
| GET | `/api/exports` | Existing export files |
| POST | `/api/export`, `/api/backup` | Generate market export files or database backups |
| GET | `/api/scan/status` | Current/last scan state, progress, options and result |
| POST | `/api/scan` | Start scan (`options.pipeline` supports `"unified"`, `"legacy"`, `"discovery"`, omitted) |
| POST | `/api/scan/cancel` | Request cooperative cancellation |
| GET | `/api/candidates?market=...` | List candidate files with unique `key` and `name` |
| POST | `/api/candidates/load` | Load single file (`{name, market}`) or all files (`{all: true, market}`) |
| GET | `/api/harvesters`, `/api/harvest/status` | Harvester metadata and current/last run state |
| POST | `/api/harvest`, `/api/harvest/cancel`, `/api/harvest/sync-files` | Control harvesters |

All backend compatibility behaviors (omitted `pipeline` dispatching, legacy `HARVESTER_ORDER`) are preserved and covered by unit tests.
