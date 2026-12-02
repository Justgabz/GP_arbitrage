"""Stato dei codici e prossima revisione, calcolati dall'ultima valutazione.

Una sola funzione decide lo stato: la usano il report di triage e lo scan, così
non esistono due logiche diverse. Le soglie in euro vengono da
``min_buyback_price`` del mercato, quindi cambiano con la configurazione.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from arbitrage.core.config import TriageSettings


@dataclass(frozen=True)
class TriageDecision:
    state: str
    review_after: datetime
    reason: str


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def decide(
    *,
    status: str,
    price_eur: float | None,
    min_buyback_price: float,
    checked_at: datetime,
    settings: TriageSettings,
) -> TriageDecision:
    def after(days: int) -> datetime:
        return checked_at + timedelta(days=days)

    if status == "error":
        return TriageDecision("error", after(settings.review_days_error), "errore Momox")
    if status == "no_offer" or price_eur is None:
        return TriageDecision("no_offer", after(settings.review_days_no_offer), "nessuna offerta")

    threshold = min_buyback_price
    if price_eur >= threshold:
        return TriageDecision(
            "candidate",
            after(settings.review_days_candidate),
            f"offerta {price_eur:.2f} >= soglia {threshold:.2f}",
        )
    if price_eur >= threshold * settings.watch_ratio:
        return TriageDecision(
            "watch",
            after(settings.review_days_watch),
            f"offerta {price_eur:.2f} sopra {threshold * settings.watch_ratio:.2f}",
        )
    if price_eur >= threshold * settings.dormant_ratio:
        return TriageDecision(
            "dormant",
            after(settings.review_days_dormant_mid),
            f"offerta {price_eur:.2f} sopra {threshold * settings.dormant_ratio:.2f}",
        )
    return TriageDecision(
        "dormant",
        after(settings.review_days_dormant_low),
        f"offerta {price_eur:.2f} sotto {threshold * settings.dormant_ratio:.2f}",
    )


def latest_valuations(database: str | Path) -> list[dict]:
    """Ultima valutazione per identificatore, letta senza modificare il DB."""
    path = Path(database)
    if not path.is_file():
        return []
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT identifier, status, price_cents, title, checked_at FROM valuations"
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "identifier": row["identifier"],
            "status": row["status"],
            "price_eur": None if row["price_cents"] is None else row["price_cents"] / 100,
            "title": row["title"] or "",
            "checked_at": _parse(row["checked_at"]),
        }
        for row in rows
    ]


__all__ = ["TriageDecision", "decide", "latest_valuations"]
