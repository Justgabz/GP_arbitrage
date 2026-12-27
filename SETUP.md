# Setup Guide

This guide covers:
1. Installing GP Arbitrage from a fresh GitHub clone on a new machine.
2. Configuring credentials and databases safely.
3. Day-to-day maintenance, backups, and moving local data between machines.

---

## 1. Fresh installation

### Requirements
- **Python 3.11 or newer** (`python --version`)
- **Git**
- On Windows, ensure PowerShell script execution permits activating the venv (if blocked, run commands with `.\.venv\Scripts\python.exe` directly instead of activating).

### Steps

**Windows (PowerShell):**
```powershell
git clone https://github.com/Justgabz/GP_arbitrage.git
cd GP_arbitrage
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -U pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m arbitrage db init --all
.\.venv\Scripts\python.exe -m arbitrage doctor
.\.venv\Scripts\python.exe -m pytest -q
```

**macOS / Linux (bash):**
```bash
git clone https://github.com/Justgabz/GP_arbitrage.git
cd GP_arbitrage
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e ".[dev]"
cp .env.example .env
arbitrage db init --all
arbitrage doctor
pytest -q
```

---

## 2. Credentials (`.env`)

Git only tracks `.env.example`. Your real `.env` file is ignored by `.gitignore` and stays on your computer.

Open `.env` and fill in the services you plan to use:

| Variable | Required for | Notes |
|---|---|---|
| `MOMOX_API_TOKEN` | Momox buyback quotes | Required by almost all scan/value operations |
| `MOMOX_CLIENT_VERSION` | Optional header | Only set if your Momox access requires it |
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | eBay Browse API | Needed for eBay listing search and eBay GTIN harvesting |
| `EBAY_ENVIRONMENT` | Optional | `production` by default (`sandbox` supported) |
| `GOOGLE_BOOKS_API_KEY` | Optional | Higher Google Books daily quota for harvesting |
| `GEMINI_API_KEY` | Only for `filter.py` | Gemini scoring in the listing reliability filter |

The reliability filter also looks for `temp/filtro_annunci/.env` or environment variables; keeping everything in the root `.env` is simplest.

---

## 3. Configuration (`config/arbitrage.toml`)

Non-secret configuration is version-controlled in `config/arbitrage.toml`. You can edit it directly, via the dashboard's Configuration tab, or provide an alternative file:

```bash
arbitrage --config custom.toml scan input.txt
# or
set ARBITRAGE_CONFIG=custom.toml   # PowerShell: $env:ARBITRAGE_CONFIG = "custom.toml"
```

Useful settings to review:
- `markets.<name>.min_buyback_price` — minimum Momox offer required before searching marketplaces.
- `markets.<name>.min_gross_margin` — minimum gross margin required to record an opportunity.
- `integrations.subito.min_delay` / `max_delay` — polite request pacing for Subito Hades searches.
- `integrations.momox.min_delay` / `max_delay` / `retries` — Momox adaptive rate limiter.

---

## 4. Moving between two PCs (Git syncs code, not data)

- **Tracked by Git:** source code, tests, `config/arbitrage.toml`, English documentation.
- **NOT tracked by Git (stays local):** `.env` and every file in `data/` (SQLite market DBs, business DBs, `codes.db`, harvest candidate files, caches, exports and backups).

To migrate your local data to another PC:
1. Commit and push code changes from machine A (optional — only if you want code synced).
2. Stop the dashboard on machine A (or use `arbitrage db backup` so backups are SQLite-consistent).
3. Copy to machine B:
   - `.env`
   - the `data/` directory (or a `data/backups/` bundle created with `arbitrage db backup`)
4. On machine B run `arbitrage db init --all` and `arbitrage doctor`.

To also migrate the reliability filter cache (optional), copy `temp/filtro_annunci/cache_valutazioni.jsonl` alongside your input file.

---

## 5. Backups and safe resets

- `arbitrage db backup` uses SQLite's online backup API (`Connection.backup`), producing consistent snapshots even when the database is in WAL mode.
- The unified harvesters never overwrite other harvesters' `source` values and are append-only on candidate files.
- `filter.py --from-zero` moves (archives) previous cache/report files to `.bak-fromzero-<timestamp>` names instead of deleting them.

---

## 6. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `Momox API token non configurato` | `.env` missing or `MOMOX_API_TOKEN` empty. Copy `.env.example` to `.env` and set it. |
| `HTTP 403` / `HTTP 429` on Momox | Rate limit / temporary block. The unified scanner stops Momox calls immediately to protect the token; wait and resume (cache is reused). |
| Vinted `BLOCKED` (429) during scrape | Vinted rate limits aggressive page scraping. Lower `--limit`, use fewer scrapers, or scrape only `ebay subito` temporarily. |
| Dashboard shows old UI labels | Browser cache. Hard-refresh with `Ctrl+F5`, or restart the dashboard process so backend Python changes load. |
| Starting a scan fails with `413` | Should not happen up to 20 MB; if you pass a custom proxy in front of localhost, check its body size limit. |
