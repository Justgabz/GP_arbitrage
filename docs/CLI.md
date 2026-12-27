# CLI Reference

Entry point: `arbitrage` (installed via `pip install -e .`), or `python -m arbitrage`.

Global option (must appear **before** the subcommand):
- `--config PATH` — alternative TOML configuration (also env `ARBITRAGE_CONFIG`).

Error handling: configuration, marketplace, provider, I/O and value errors exit cleanly via `argparse` (`exit code 2`) with a readable message.

---

## `doctor`
Check local module imports and whether credential variables are present (values are never printed).
```bash
arbitrage doctor
```

## `db`
Manage SQLite databases.
```bash
arbitrage db init --all                       # initialize all market DBs and business ledgers
arbitrage db status [--market books] [--json]  # show table counts and state
arbitrage db backup [--json]                  # create consistent SQLite backups
arbitrage db import-legacy [--dry-run]         # import legacy momox_results.json into books DB
```

## `codes`
Manage the cross-market code registry (`data/registry/codes.db`).
```bash
arbitrage codes sync [--dry-run] [--json]      # import known sources & DBs, then apply triage
arbitrage codes triage [--dry-run] [--json]    # recompute triage states from valuations
arbitrage codes status [--json]                # counts per state and market
arbitrage codes export --output list.txt --format txt \
    [--state candidate] [--market books]       # export codes filtered by state and/or market
```

## `scan` and `legacy scan` (unified global product scan)
`scan` and `legacy scan` share the exact same handler and run `run_product_scan`.

```bash
arbitrage scan INPUT [--market MARKET] [--scrapers ebay vinted subito] [--limit N]
              [--min-price EUR] [--reevaluate] [--retry-errors] [--ignore-triage]
              [--force] [--export-dir DIR] [--no-export] [--json]
```
- `INPUT`: path to a text/CSV/JSON file, or directly code text (lines `CODE` or `CODE | Title`, `#` comments).
- `--market`: optional destination market restriction (`books`, `cd`, `dvd`, `games`, `vinyl`). Default: all enabled Momox product markets, routed by Momox `item_type`.
- `--scrapers`: marketplaces to query (default: enabled integrations). Omit `vinted` if Vinted is rate-limiting.
- `--min-price`: optional global Momox threshold override (default: each destination market's `min_buyback_price`).
- Outputs: per-market exports and combined `annunci_campione.json` in the repository root.

Example:
```bash
arbitrage scan data/candidates/harvest_batch_new_codes.txt --scrapers ebay subito --limit 30
```

## `value` and `legacy value`
Momox valuation only for book codes (saves in `books.db`; refuses media markets).
```bash
arbitrage value input.txt [--market books] [--min-price 6.50] [--export-dir DIR] [--json]
```

## `media value` and `media scan`
Legacy media-specific pipeline (`pipeline == "media"` required).
```bash
arbitrage media value INPUT --market cd [--min-price X] [--json]
arbitrage media scan INPUT --market games [--scrapers ebay vinted] [--limit 100] [--min-price 8]
```

## `scan2` (alias `discovery`)
Legacy discovery scan using `market.discovery` (or `market.media` fallback).
```bash
arbitrage scan2 INPUT --market books [--min-price 6.5] [--force] [--json]
```

## `harvest`
### New structured sources (native options)
```bash
# Google Books (per-edition ISBNs, strict language check, 26 high-value niches)
arbitrage harvest googlebooks [-l LIMIT] [--max-pages N] [--json]

# MusicBrainz (real barcodes, separated CD vs vinyl by media format)
arbitrage harvest musicbrainz [-l LIMIT] [--media all|cd|vinyl] [--max-pages N] [--json]

# eBay Browse API (real GTINs from getItem, epid dedup, daily budget cap)
arbitrage harvest ebay [-l LIMIT] [--get-item-budget N] [--daily-cap N]
                       [--max-pages N] [--sort newlyListed|price] [--json]

# Medimops extra niche catalogs (skips already-known product URLs before downloading)
arbitrage harvest medimops-niche [NICHE_KEY_OR_MARKET ...] [-l LIMIT] [--max-pages N] [--json]

# Multi-source batch: Google Books -> MusicBrainz -> eBay (resilient to per-source failures)
# Writes data/candidates/harvest_batch_new_codes.txt with all unique new codes.
arbitrage harvest nuove-fonti [--limit-per-source N] [--json]
# alias: arbitrage harvest new-sources ...
```

### Existing sources
```bash
arbitrage harvest medimops [CATALOGS...] [-l LIMIT] [-b BATCH] [--max-pages N]
                         [--skip-books] [--no-files] [--sync-files] [--list-catalogs]
                         [--min-delay S] [--max-delay S] [--json]

# Pass-through wrappers require `--` before inner flags:
arbitrage harvest vinted -- --mode isbn --max-pages 5
arbitrage harvest catalogs -- --limit 100 --catalog openlibrary
```
Note for `vinted` and `catalogs`: they write to the legacy shared `data/estrazione_libri/isbn_potenziali.txt`. The `catalogs` exporter merges existing `ISBN | Title` lines non-destructively so Vinted lines are never wiped.

## `business`
Record real transactions and view profitability per market.
```bash
arbitrage business purchase --unit-cost 12.50 --title "Book" --quantity 2 [--shipping 5] [--market books]
arbitrage business sale --gross 45 --quantity 1 [--purchase-id 1] [--fees 2] [--channel momox] [--market books]
arbitrage business expense --amount 15 --category spedizioni [--description "..."] [--market books]
arbitrage business report [--market books] [--json]
```

## `dashboard`
```bash
arbitrage dashboard [--host 127.0.0.1] [--port 8765]
```

## `bench`
Compare Momox valuation snapshots offline.
```bash
arbitrage bench summarize SNAPSHOT.json
arbitrage bench compare BEFORE.json AFTER.json [--output diff.json] [--tolerance 0.05] [--fail-on-regression]
arbitrage bench compare-listings BEFORE.json AFTER.json [--output diff.json] [--fail-on-regression]
```
