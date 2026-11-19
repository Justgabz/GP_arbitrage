"""Fonti di annunci: eBay e Vinted."""

from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper, EbayConfigurationError
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper

__all__ = ["EbayBrowseScraper", "EbayConfigurationError", "VintedBrowseScraper"]
