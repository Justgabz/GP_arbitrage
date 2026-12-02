"""Report di triage in sola lettura: stato proposto per ogni codice valutato.

Uso:
    .venv/bin/python scripts/triage_report.py [--market books] [--top 10]

Non scrive in nessun database. Le soglie vengono da config/arbitrage.toml.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone

from arbitrage.core.config import load_config
from arbitrage.markets.triage import decide, latest_valuations


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", help="Mercato singolo (default: tutti)")
    parser.add_argument("--top", type=int, default=10, help="Esempi per elenco")
    args = parser.parse_args()

    config = load_config()
    now = datetime.now(timezone.utc)
    markets = [args.market] if args.market else list(config.markets)

    for name in markets:
        settings = config.market(name)
        rows = latest_valuations(config.market_database(name))
        print(f"=== {name} (soglia {settings.min_buyback_price:.2f} EUR) ===")
        if not rows:
            print("  nessuna valutazione\n")
            continue

        decisions = []
        for row in rows:
            decision = decide(
                status=row["status"],
                price_eur=row["price_eur"],
                min_buyback_price=settings.min_buyback_price,
                checked_at=row["checked_at"],
                settings=config.triage,
            )
            decisions.append((row, decision))

        counts = Counter(decision.state for _, decision in decisions)
        due = sum(1 for _, d in decisions if d.review_after <= now)
        print(f"  codici valutati: {len(rows)}   da rivalutare ora: {due}")
        for state in ("candidate", "watch", "dormant", "no_offer", "error"):
            print(f"  {state:<10} {counts.get(state, 0)}")

        candidates = sorted(
            (r for r, d in decisions if d.state == "candidate"),
            key=lambda r: r["price_eur"] or 0,
            reverse=True,
        )
        print(f"  primi {args.top} candidate:")
        for row in candidates[: args.top]:
            print(f"    {row['identifier']}  {row['price_eur']:.2f}  {row['title'][:60]}")

        dormant_due_later = [
            (r, d) for r, d in decisions if d.state == "dormant" and d.review_after > now
        ]
        print(f"  dormienti non da rivalutare ancora: {len(dormant_due_later)}")
        print()


if __name__ == "__main__":
    main()
