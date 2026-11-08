"""Normalizzazione di identificatori generici (ISBN, EAN, UPC).

I libri usano ISBN-10/ISBN-13, mentre videogiochi, CD, DVD e vinili usano
codici EAN/UPC. Momox accetta tutti questi codici nello stesso endpoint, quindi
serve un normalizzatore unico che produca una forma canonica a 13 cifre.
"""

from __future__ import annotations

import re


def normalize_identifier(value: str) -> str | None:
    """Restituisce un identificatore canonico (di norma EAN-13) o ``None``.

    - ISBN-10 -> ISBN-13
    - UPC-12 -> EAN-13 (prefisso 0)
    - EAN-8 ed EAN-13 validi restano invariati
    """
    candidate = re.sub(r"[\s-]", "", value or "").upper()
    if not candidate:
        return None

    if len(candidate) == 10 and candidate.isalnum():
        isbn13 = _isbn10_to_13(candidate)
        return isbn13 if isbn13 and _is_valid_gtin(isbn13) else None

    if len(candidate) == 12 and candidate.isdigit():
        ean13 = f"0{candidate}"
        return ean13 if _is_valid_gtin(ean13) else None

    if len(candidate) in (8, 13) and candidate.isdigit():
        return candidate if _is_valid_gtin(candidate) else None

    return None


def identifier_kind(value: str) -> str | None:
    """Restituisce ``isbn``, ``ean`` oppure ``None`` per un identificatore valido."""
    normalized = normalize_identifier(value)
    if normalized is None:
        return None
    if normalized.startswith(("978", "979")):
        return "isbn"
    return "ean"


def is_identifier(value: str) -> bool:
    """True se ``value`` è un ISBN/EAN/UPC con checksum valido."""
    return normalize_identifier(value) is not None


def _isbn10_to_13(value: str) -> str | None:
    if not re.fullmatch(r"\d{9}[\dX]", value):
        return None
    if not _is_valid_isbn10(value):
        return None
    stem = f"978{value[:9]}"
    return f"{stem}{_gtin_check_digit(stem)}"


def _is_valid_isbn10(value: str) -> bool:
    return (
        sum(
            (10 - index) * (10 if char == "X" else int(char))
            for index, char in enumerate(value)
        )
        % 11
        == 0
    )


def _is_valid_gtin(value: str) -> bool:
    if not value.isdigit() or len(value) not in (8, 12, 13, 14):
        return False
    return _gtin_check_digit(value[:-1]) == int(value[-1])


def _gtin_check_digit(stem: str) -> int:
    """Calcola la cifra di controllo per un GTIN di qualunque lunghezza."""
    weighted_sum = sum(
        int(digit) * (3 if (len(stem) - index) % 2 == 1 else 1)
        for index, digit in enumerate(stem)
    )
    return (10 - weighted_sum % 10) % 10
