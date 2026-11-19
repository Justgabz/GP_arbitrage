"""Metriche e diff degli snapshot di valutazione, senza dipendenze esterne."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any, Iterable


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def summarize_valuations(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(records)
    prices = [
        price
        for row in rows
        if row.get("status") == "offer" and (price := _decimal(row.get("price"))) is not None
    ]
    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status", "unknown"))
        by_status[status] = by_status.get(status, 0) + 1
        item_type = str(row.get("item_type") or "unknown")
        by_type[item_type] = by_type.get(item_type, 0) + 1
    return {
        "total": len(rows),
        "by_status": dict(sorted(by_status.items())),
        "by_type": dict(sorted(by_type.items())),
        "offers_with_price": len(prices),
        "buyback_total": str(sum(prices, Decimal("0")).quantize(Decimal("0.01"))),
        "offer_average": str(
            (sum(prices, Decimal("0")) / len(prices)).quantize(Decimal("0.01"))
        )
        if prices
        else None,
        "offer_median": str(median(prices).quantize(Decimal("0.01"))) if prices else None,
    }


def summarize_listings(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(records)
    prices = [price for row in rows if (price := _decimal(row.get("price"))) is not None]
    by_marketplace: dict[str, int] = {}
    by_query: dict[str, int] = {}
    for row in rows:
        marketplace = str(row.get("marketplace") or "unknown")
        by_marketplace[marketplace] = by_marketplace.get(marketplace, 0) + 1
        query = str(row.get("query") or "unknown")
        by_query[query] = by_query.get(query, 0) + 1
    return {
        "total": len(rows),
        "by_marketplace": dict(sorted(by_marketplace.items())),
        "by_query": dict(sorted(by_query.items())),
        "with_shipping": sum(row.get("shipping_cost") is not None for row in rows),
        "price_min": str(min(prices)) if prices else None,
        "price_median": str(median(prices)) if prices else None,
        "price_max": str(max(prices)) if prices else None,
    }


def compare_listings(
    before: Iterable[dict[str, Any]], after: Iterable[dict[str, Any]]
) -> dict[str, Any]:
    """Confronta annunci per coppia query+URL, ignorando l'ordine di arrivo."""
    def indexed(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {f"{row.get('query', '')}|{row['url']}": row for row in rows}

    old, new = indexed(before), indexed(after)
    added = sorted(new.keys() - old.keys())
    removed = sorted(old.keys() - new.keys())
    price_changes: list[dict[str, Any]] = []
    shipping_changes: list[dict[str, Any]] = []
    for key in sorted(old.keys() & new.keys()):
        if old[key].get("price") != new[key].get("price"):
            price_changes.append(
                {"key": key, "before": old[key].get("price"), "after": new[key].get("price")}
            )
        if old[key].get("shipping_cost") != new[key].get("shipping_cost"):
            shipping_changes.append(
                {
                    "key": key,
                    "before": old[key].get("shipping_cost"),
                    "after": new[key].get("shipping_cost"),
                }
            )
    return {
        "summary": {
            "before": len(old),
            "after": len(new),
            "added": len(added),
            "removed": len(removed),
            "price_changes": len(price_changes),
            "shipping_changes": len(shipping_changes),
            "regressions": len(removed),
        },
        "added": added,
        "removed": removed,
        "price_changes": price_changes,
        "shipping_changes": shipping_changes,
    }


def compare_valuations(
    before: Iterable[dict[str, Any]],
    after: Iterable[dict[str, Any]],
    *,
    price_tolerance: Decimal = Decimal("0"),
) -> dict[str, Any]:
    """Confronta risultati per identificatore, non per ordine o timestamp."""
    old = {str(row["identifier"]): row for row in before}
    new = {str(row["identifier"]): row for row in after}
    added = sorted(new.keys() - old.keys())
    removed = sorted(old.keys() - new.keys())
    status_changes: list[dict[str, Any]] = []
    price_changes: list[dict[str, Any]] = []
    metadata_changes: list[dict[str, Any]] = []

    for identifier in sorted(old.keys() & new.keys()):
        previous, current = old[identifier], new[identifier]
        if previous.get("status") != current.get("status"):
            status_changes.append(
                {
                    "identifier": identifier,
                    "before": previous.get("status"),
                    "after": current.get("status"),
                }
            )
        old_price, new_price = _decimal(previous.get("price")), _decimal(current.get("price"))
        if old_price != new_price:
            delta = None if old_price is None or new_price is None else new_price - old_price
            if delta is None or abs(delta) > price_tolerance:
                price_changes.append(
                    {
                        "identifier": identifier,
                        "before": str(old_price) if old_price is not None else None,
                        "after": str(new_price) if new_price is not None else None,
                        "delta": str(delta) if delta is not None else None,
                    }
                )
        changed_fields = [
            field
            for field in ("title", "item_type", "error")
            if previous.get(field) != current.get(field)
        ]
        if changed_fields:
            metadata_changes.append({"identifier": identifier, "fields": changed_fields})

    regressions = [
        change
        for change in status_changes
        if change["before"] == "offer" and change["after"] != "offer"
    ]
    return {
        "summary": {
            "before": len(old),
            "after": len(new),
            "added": len(added),
            "removed": len(removed),
            "status_changes": len(status_changes),
            "price_changes": len(price_changes),
            "metadata_changes": len(metadata_changes),
            "regressions": len(regressions),
        },
        "added": added,
        "removed": removed,
        "status_changes": status_changes,
        "price_changes": price_changes,
        "metadata_changes": metadata_changes,
        "regressions": regressions,
    }
