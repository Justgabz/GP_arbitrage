"""Adapter verso servizi esterni (marketplace, buyback, rete)."""

from arbitrage.integrations.buyback.momox import MomoxClient
from arbitrage.integrations.marketplaces.ebay import EbayBrowseScraper
from arbitrage.integrations.marketplaces.vinted import VintedBrowseScraper

__all__ = ["EbayBrowseScraper", "MomoxClient", "VintedBrowseScraper"]
