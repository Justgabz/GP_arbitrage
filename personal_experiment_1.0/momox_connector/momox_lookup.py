from __future__ import annotations

import argparse

from dotenv import load_dotenv

from book_business.buyback.momox import MomoxClient
from book_business.buyback.base import ProviderConfigurationError


def main() -> int:
    parser = argparse.ArgumentParser(description="Controlla l'offerta Momox per un ISBN.")
    parser.add_argument("isbn", help="ISBN-10 o ISBN-13")
    args = parser.parse_args()

    load_dotenv()
    try:
        result = MomoxClient().lookup(args.isbn)
    except (ProviderConfigurationError, ValueError) as exc:
        parser.error(str(exc))

    print(f"ISBN: {result.isbn}")
    if result.error:
        print(f"Errore Momox: {result.error}")
        return 1
    if result.price is None:
        print("Nessuna offerta Momox per questo ISBN.")
        return 0
    print(f"Offerta Momox: €{result.price:.2f}")
    if result.title:
        print(f"Titolo: {result.title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
