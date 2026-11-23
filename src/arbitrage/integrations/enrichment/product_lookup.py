"""Risoluzione titolo prodotto da codice EAN/ISBN/UPC.

Usato quando si conosce il codice ma serve un titolo leggibile per cercare
annunci sui marketplace. Per tutti i mercati prova Momox (se configurato);
per gli ISBN usa anche Google Books e Open Library come fallback senza token.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

import requests

from arbitrage.core.identifiers import normalize_identifier, normalize_isbn

logger = logging.getLogger(__name__)

GOOGLE_BOOKS_URL = "https://www.googleapis.com/books/v1/volumes"
OPEN_LIBRARY_ISBN_URL = "https://openlibrary.org/isbn/{isbn}.json"
OPEN_LIBRARY_SEARCH_URL = "https://openlibrary.org/search.json"
OPEN_LIBRARY_BOOKS_URL = "https://openlibrary.org/api/books"
_USER_AGENT = "GP-Arbitrage/1.0 (personal price research)"


def resolve_title(
    identifier: str,
    *,
    momox_client: Any | None = None,
    session: Any | None = None,
    google_api_key: str | None = None,
    timeout: float = 20.0,
) -> str | None:
    """Restituisce il titolo del prodotto per un EAN/ISBN/UPC, o ``None``.

    Strategia:
    1. Momox, se il client è passato o ``MOMOX_API_TOKEN`` è configurato.
       Funziona per libri, CD, DVD, giochi e altri media supportati da Momox.
    2. Per ISBN: Google Books, poi Open Library. Non richiedono token Momox.
       Prova sia la forma ISBN-10 sia ISBN-13 quando disponibili.
    """
    normalized = normalize_identifier(identifier)
    if normalized is None:
        return None

    title = _title_from_momox(normalized, momox_client=momox_client)
    if title:
        return title

    isbn_candidates = _isbn_candidates(identifier, normalized)
    if isbn_candidates:
        http = session or requests.Session()
        try:
            # Prova prima la forma primaria (comportamento compatibile), poi le alternative.
            primary, alternates = isbn_candidates[0], isbn_candidates[1:]
            title = _title_from_google_books(
                [primary], session=http, api_key=google_api_key, timeout=timeout
            )
            if title:
                return title
            title = _title_from_open_library([primary], session=http, timeout=timeout)
            if title:
                return title
            if alternates:
                title = _title_from_google_books(
                    alternates, session=http, api_key=google_api_key, timeout=timeout
                )
                if title:
                    return title
                return _title_from_open_library(alternates, session=http, timeout=timeout)
        finally:
            if session is None:
                close = getattr(http, "close", None)
                if callable(close):
                    close()
    return None


def _isbn_candidates(raw: str, normalized: str) -> list[str]:
    """Restituisce forme ISBN candidate (deduplicate, ordine stabile)."""
    candidates: list[str] = []
    for value in (raw, normalized):
        isbn = normalize_isbn(value)
        if isbn and isbn not in candidates:
            candidates.append(isbn)
        # Per EAN-13 da ISBN, prova anche la forma ISBN-10 se normalizzabile.
        if len(value) == 13 and value.startswith("978"):
            maybe10 = normalize_isbn(value)
            if maybe10 and maybe10 not in candidates:
                candidates.append(maybe10)
    # Assicura che entrambe le forme siano presenti quando derivabili.
    for value in list(candidates):
        if len(value) == 13 and value.startswith("978"):
            # ISBN-13 978... -> prova a ricavare ISBN-10 tramite normalize_isbn sul raw 10? 
            # normalize_isbn gestisce già 10/13; qui aggiungiamo l'altra forma se nota.
            pass
    # Deriva esplicitamente la controparte 10/13 dall'input originale.
    raw_isbn = normalize_isbn(raw)
    norm_isbn = normalize_isbn(normalized)
    for isbn in (raw_isbn, norm_isbn):
        if isbn and isbn not in candidates:
            candidates.append(isbn)
    # Se abbiamo solo 13 che inizia con 978, aggiungi anche il 10 calcolato.
    expanded: list[str] = []
    for isbn in candidates:
        if isbn not in expanded:
            expanded.append(isbn)
        other = _isbn_counterpart(isbn)
        if other and other not in expanded:
            expanded.append(other)
    return expanded


def _isbn_counterpart(isbn: str) -> str | None:
    """Converte ISBN-10 <-> ISBN-13 (978) quando possibile."""
    digits = "".join(ch for ch in isbn if ch.isdigit() or ch.upper() == "X")
    if len(digits) == 10:
        core = "978" + digits[:9]
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core))
        check = (10 - (total % 10)) % 10
        candidate = core + str(check)
        return normalize_isbn(candidate)
    if len(digits) == 13 and digits.startswith("978"):
        core = digits[3:12]
        total = sum(int(d) * (10 - i) for i, d in enumerate(core))
        check = (11 - (total % 11)) % 11
        check_char = "X" if check == 10 else str(check)
        candidate = core + check_char
        return normalize_isbn(candidate)
    return None


def _title_from_momox(identifier: str, *, momox_client: Any | None = None) -> str | None:
    client = momox_client
    if client is None:
        if not os.getenv("MOMOX_API_TOKEN", "").strip():
            return None
        try:
            from arbitrage.integrations.buyback.momox import MomoxClient
        except Exception:
            return None
        try:
            client = MomoxClient()
        except Exception:
            return None

    try:
        quote = client.lookup(identifier)
    except Exception:
        return None
    title = getattr(quote, "title", None)
    if isinstance(title, str):
        title = " ".join(title.split()).strip()
        if title:
            return title
    return None


def _title_from_google_books(
    isbns: str | list[str],
    *,
    session: Any,
    api_key: str | None = None,
    timeout: float = 20.0,
) -> str | None:
    candidates = [isbns] if isinstance(isbns, str) else list(isbns)
    key = (os.getenv("GOOGLE_BOOKS_API_KEY", "") if api_key is None else api_key).strip()

    for isbn in candidates:
        params: dict[str, Any] = {"q": f"isbn:{isbn}", "maxResults": 5, "country": "IT"}
        if key:
            params["key"] = key
        data = _google_books_get(session, params=params, timeout=timeout)
        if data is None:
            continue
        for item in data.get("items") or []:
            info = item.get("volumeInfo") or {}
            if not isinstance(info, dict):
                continue
            title = _join_title(info.get("title"), info.get("subtitle"))
            if title:
                return title
    return None


def _google_books_get(session: Any, *, params: dict[str, Any], timeout: float) -> dict[str, Any] | None:
    """GET Google Books con piccolo retry su 429/5xx/transient errors."""
    for attempt in range(3):
        try:
            response = session.get(
                GOOGLE_BOOKS_URL,
                params=params,
                timeout=timeout,
                headers={"User-Agent": _USER_AGENT},
            )
        except Exception as exc:
            logger.debug("Google Books request failed: %s", exc)
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))
                continue
            return None

        status = getattr(response, "status_code", 0)
        if status == 200:
            try:
                data = response.json()
            except Exception:
                return None
            return data if isinstance(data, dict) else None

        if status == 429 or status >= 500:
            logger.info("Google Books status %s for %s", status, params.get("q"))
            if attempt < 2:
                retry_after = 0.0
                headers = getattr(response, "headers", {}) or {}
                raw = headers.get("Retry-After") if hasattr(headers, "get") else None
                if raw:
                    try:
                        retry_after = float(raw)
                    except (TypeError, ValueError):
                        retry_after = 0.0
                time.sleep(min(max(retry_after, 0.5 * (attempt + 1)), 3.0))
                continue
        return None
    return None


def _title_from_open_library(isbns: str | list[str], *, session: Any, timeout: float = 20.0) -> str | None:
    candidates = [isbns] if isinstance(isbns, str) else list(isbns)

    # 1) Endpoint diretto /isbn/{isbn}.json per ogni candidato.
    for isbn in candidates:
        data = _ol_get_json(session, OPEN_LIBRARY_ISBN_URL.format(isbn=isbn), timeout=timeout)
        if isinstance(data, dict):
            title = _join_title(data.get("title"), data.get("subtitle"))
            if title:
                return title

    # 2) Search API per ogni candidato.
    for isbn in candidates:
        data = _ol_get_json(
            session,
            OPEN_LIBRARY_SEARCH_URL,
            params={"isbn": isbn, "limit": 5, "fields": "title,subtitle"},
            timeout=timeout,
        )
        if isinstance(data, dict):
            for doc in data.get("docs") or []:
                if not isinstance(doc, dict):
                    continue
                title = _join_title(doc.get("title"), doc.get("subtitle"))
                if title:
                    return title

    # 3) Books API bibkeys (altro fallback).
    for isbn in candidates:
        data = _ol_get_json(
            session,
            OPEN_LIBRARY_BOOKS_URL,
            params={"bibkeys": f"ISBN:{isbn}", "format": "json", "jscmd": "data"},
            timeout=timeout,
        )
        if isinstance(data, dict):
            for value in data.values():
                if not isinstance(value, dict):
                    continue
                title = _join_title(value.get("title"), value.get("subtitle"))
                if title:
                    return title
    return None


def _ol_get_json(session: Any, url: str, *, params: dict[str, Any] | None = None, timeout: float) -> dict[str, Any] | None:
    try:
        response = session.get(
            url,
            params=params,
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
        )
    except Exception as exc:
        logger.debug("Open Library request failed for %s: %s", url, exc)
        return None
    status = getattr(response, "status_code", 0)
    if status != 200:
        return None
    try:
        data = response.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _join_title(title: Any, subtitle: Any) -> str | None:
    parts = []
    for value in (title, subtitle):
        if isinstance(value, str):
            cleaned = " ".join(value.split()).strip()
            if cleaned:
                parts.append(cleaned)
    if not parts:
        return None
    return " - ".join(parts[:2])


__all__ = ["resolve_title"]