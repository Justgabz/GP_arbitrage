# Testing Guide

The test suite is designed to run **completely offline** with **no API credentials and no local `data/` directory**.

## Running tests

From the repository root after installing dev dependencies (`pip install -e ".[dev]"`):

```bash
pytest -q
```

Run a subset:
```bash
pytest tests/unit -q
pytest tests/integration -q
pytest tests/unit/test_product_scan.py tests/unit/test_product_harvest.py -q
```

Current suite: **266 tests** (unit + integration), all passing on a clean checkout.

## How offline guarantees work

1. **Temporary directories (`tmp_path`)**
   - Tests that write databases, registry files, candidate files or export JSONs build isolated TOML configurations pointing inside `tmp_path`.
   - Even the unified scanner's cumulative `annunci_campione.json` is derived from `config.paths.data_dir.parent`, so tests write inside their temporary directory and never touch the repository root's real files.

2. **Fake providers, scrapers and HTTP clients**
   - `FakeMomox` / `FakeProvider` instances return deterministic `BuybackQuote` objects and count `lookup` calls (used to verify global cross-DB caching and Phase B zero-Momox-call barriers).
   - Pipeline tests pass `scrapers_factory` returning fake listing sources.
   - Harvester tests inject fake Google Books / MusicBrainz / eBay clients.

3. **HTTP recording and replay (`FixtureStore`)**
   - Integration tests use `arbitrage.diagnostics.fixtures` (`ReplaySession`, `FixtureStore`, `ReplayVintedClient`) which write sanitized HTTP fixtures into `tmp_path` at test time — the sanitizer redacts authorization, token, cookie and secret fields (`<redacted>`).
   - Because fixtures are generated in `tmp_path` during the test run, the tests need **no fixture files from the gitignored `data/` directory**.

4. **Monkeypatching background threads in dashboard tests**
   - Dashboard tests replace `threading.Thread` with an immediate synchronous test double and monkeypatch runner functions, testing `start_scan`/`_run_scan_job` and `start_harvest` dispatch deterministically without real threads or network.

## What key areas are covered

- GTIN/ISBN normalization (ISBN-10 → ISBN-13, UPC-12 → EAN-13, EAN-8, checksum validation).
- `MomoxClient` and marketplace adapters via replay sessions (deterministic offline behavior).
- Unified global scanner:
  - parsing mixed text/CSV/JSON candidate inputs;
  - routing by Momox `item_type` and fallback for unknown/absent types;
  - strict market DB isolation and no Momox calls in Phase B;
  - cross-DB and unmapped-quote caching across runs;
  - Momox `403/429` circuit breaker and `discarded` registry filtering;
  - exclusion of stale listings from unrequested scrapers by default;
  - `scan` and `legacy scan` CLI handler identity and dashboard `unified` dispatch.
- Harvesters:
  - Google Books strict language filtering and per-edition ISBNs;
  - MusicBrainz UPC→EAN conversion and CD/vinyl format separation;
  - `HarvestSink` never overwriting existing `source` values and `write_files=False`;
  - eBay `epid` dedup, junk title filtering and persistent seen/budget caches;
  - multi-source error isolation and combined batch output file;
  - dashboard dispatch for new harvest targets while preserving legacy targets.
- Non-destructive `isbn_potenziali` export, handling of `ISBN | Title 2026` lines, and dashboard duplicate-filename `key` resolution plus path traversal blocking.
- Reliability filter (`filter.py`) — scraping, circuit breaker, Hades exact match, cacheability rules, atomic Windows file writes with `PermissionError` retries, pre-filter edge cases and economics gating.
