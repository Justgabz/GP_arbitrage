"""Compatibility wrapper for the renamed :mod:`momox_connector.momox_search`."""

from momox_connector.momox_search import (
    DEFAULT_INPUT,
    DEFAULT_OUTPUT,
    MINIMUM_PRICE,
    evaluate_candidates,
    evaluate_isbn,
    load_results,
    main,
    reset_all_results,
    reset_scraper_results,
    save_results,
    save_scraper_result,
)

CONNECTOR_DIR = DEFAULT_OUTPUT.parent

if __name__ == "__main__":
    raise SystemExit(main())
