# Archived Italian Documentation

This folder preserves the older Italian design documents, ADRs and market analysis plans for historical reference.

**Note:** Active project documentation is written in English one level up in `docs/` (and in the root `README.md`). In particular, since the unified-product reform:

- `arbitrage scan` and `arbitrage legacy scan` now run the same unified Momox product scanner (`src/arbitrage/markets/product_scan.py`), not the old separate legacy book pipeline.
- New structured harvesters exist (`googlebooks`, `musicbrainz`, `ebay` GTIN, `medimops-niche` and the combined `nuove-fonti` batch), described in English in [`../HARVESTING.md`](../HARVESTING.md).
- Some internal relative links inside these archived Italian files pointed to root files that have since moved into this archive folder.
