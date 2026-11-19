"""Cataloghi esterni usati per scoprire identificatori candidati.

A differenza di ``integrations/buyback`` questi adapter non quotano un codice:
leggono un catalogo pubblico e restituiscono gli EAN/ISBN che la pipeline
valuterà successivamente con Momox.
"""

from arbitrage.integrations.catalogs.medimops import (
    CATALOGS,
    CatalogItem,
    CatalogPage,
    CatalogTarget,
    MedimopsCatalogClient,
    select_catalogs,
)

__all__ = [
    "CATALOGS",
    "CatalogItem",
    "CatalogPage",
    "CatalogTarget",
    "MedimopsCatalogClient",
    "select_catalogs",
]
