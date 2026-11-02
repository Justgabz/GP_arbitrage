"""ISBN normalization and checksum validation."""

from __future__ import annotations

import re


def normalize_isbn(value: str) -> str | None:
    """Return a checksum-valid ISBN-10 or ISBN-13, or ``None``."""
    candidate = re.sub(r"[\s-]", "", value).upper()

    if len(candidate) == 10 and _is_valid_isbn10(candidate):
        return candidate
    if len(candidate) == 13 and candidate.isdigit() and _is_valid_isbn13(candidate):
        return candidate
    return None


def find_isbn(value: str) -> str | None:
    """Find the first checksum-valid ISBN in arbitrary listing text."""
    isbns = find_isbns(value)
    return isbns[0] if isbns else None


def find_isbns(value: str) -> list[str]:
    """Find all unique checksum-valid ISBNs in arbitrary listing text."""
    candidates = re.findall(r"(?<!\d)(?:97[89][-\s]?)?(?:\d[-\s]?){9}[\dXx](?!\d)", value)
    candidates.extend(re.findall(r"(?<!\d)97[89](?:[-\s]?\d){10}(?!\d)", value))
    isbns: list[str] = []
    for candidate in candidates:
        normalized = normalize_isbn(candidate)
        if normalized and normalized not in isbns:
            isbns.append(normalized)
    return isbns


def _is_valid_isbn10(value: str) -> bool:
    if not re.fullmatch(r"\d{9}[\dX]", value):
        return False
    return sum((10 - index) * (10 if char == "X" else int(char)) for index, char in enumerate(value)) % 11 == 0


def _is_valid_isbn13(value: str) -> bool:
    checksum = sum(int(char) * (1 if index % 2 == 0 else 3) for index, char in enumerate(value[:12]))
    return (10 - checksum % 10) % 10 == int(value[12])
