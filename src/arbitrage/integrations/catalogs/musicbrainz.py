"""Client MusicBrainz per harvesting di barcode EAN/UPC reali di musica.

MusicBrainz restituisce il ``barcode`` del rilascio e i formati dei supporti
(``media[].format``: CD vs vinile). Usa query a singolo prefisso ``barcode:<cifra>*``
perche' le query booleane pesanti con wildcard iniziale mandano in 503 il cluster
pubblico di ricerca MusicBrainz. Rispetta il rate limit ufficiale (>=1 req/sec).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from curl_cffi import requests as cffi_requests

from arbitrage.core.identifiers import normalize_identifier

API_URL = "https://musicbrainz.org/ws/2/release/"
USER_AGENT = "GPArbitrageMediaHarvest/1.0 (personal music barcode research; local tool)"
MAX_PAGE_SIZE = 100  # limite API MusicBrainz

# Prefissi numerici EAN/UPC che ripartiscono il catalogo in fette veloci.
DEFAULT_BARCODE_PREFIXES: tuple[str, ...] = (
    "4", "5", "8", "0", "2", "9", "6", "3", "1", "7",
)


@dataclass(frozen=True)
class MusicRelease:
    barcode: str
    title: str
    artist: str
    year: int | None
    formats: tuple[str, ...]
    market_hint: str  # "cd" oppure "vinyl"


def is_vinyl_format(fmt: str) -> bool:
    text = (fmt or "").strip().casefold()
    if not text:
        return False
    return "vinyl" in text or text in {"lp", "12", "10", '12"', '10"', '7"', "picture disc"}


def classify_market_from_formats(formats: list[str] | tuple[str, ...]) -> str | None:
    clean = [str(f) for f in formats if f]
    if not clean:
        return None
    if any(is_vinyl_format(f) for f in clean):
        return "vinyl"
    lowered = [f.casefold() for f in clean]
    if any("cd" in f or "sacd" in f for f in lowered):
        return "cd"
    return None


def parse_release(release: dict[str, Any]) -> MusicRelease | None:
    if not isinstance(release, dict):
        return None
    raw_barcode = str(release.get("barcode") or "").strip()
    if not raw_barcode:
        return None
    barcode = normalize_identifier(raw_barcode)
    if barcode is None:
        return None
    digits = "".join(ch for ch in barcode if ch.isdigit())
    if not digits or set(digits) == {"0"}:
        return None

    media = release.get("media") or []
    formats: list[str] = []
    for medium in media:
        if isinstance(medium, dict) and medium.get("format"):
            fmt = str(medium["format"])
            if fmt not in formats:
                formats.append(fmt)
    hint = classify_market_from_formats(formats)
    if hint is None:
        return None  # cassette, solo digitale o formato non riconosciuto

    artist = ""
    credits = release.get("artist-credit") or []
    if credits and isinstance(credits[0], dict):
        artist_obj = credits[0].get("artist")
        if isinstance(artist_obj, dict):
            artist = str(artist_obj.get("name") or "").strip()
        if not artist and credits[0].get("name"):
            artist = str(credits[0].get("name")).strip()

    year: int | None = None
    date_str = str(release.get("date") or "")
    if len(date_str) >= 4 and date_str[:4].isdigit():
        year = int(date_str[:4])

    return MusicRelease(
        barcode=barcode,
        title=" ".join(str(release.get("title") or "Album").split()),
        artist=" ".join(artist.split()),
        year=year,
        formats=tuple(formats),
        market_hint=hint,
    )


class MusicBrainzClient:
    """Client MusicBrainz rispettoso del rate limit pubblico (>=1,05s richiesta)."""

    def __init__(
        self,
        *,
        delay: float = 1.15,
        timeout: float = 25.0,
        retries: int = 4,
        session: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.delay = max(1.05, float(delay))
        self.timeout = timeout
        self.retries = max(1, retries)
        self._session = session or cffi_requests.Session(impersonate="chrome")
        self._sleep = sleep
        self._last_request_ts: float | None = None

    def _throttle(self) -> None:
        if self._last_request_ts is not None:
            elapsed = time.monotonic() - self._last_request_ts
            remaining = self.delay - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_ts = time.monotonic()

    def fetch_barcode_prefix(
        self, prefix: str, *, limit: int = MAX_PAGE_SIZE, offset: int = 0
    ) -> list[dict[str, Any]]:
        size = max(1, min(int(limit), MAX_PAGE_SIZE))
        params = {
            "query": f"barcode:{str(prefix).strip()}*",
            "fmt": "json",
            "limit": size,
            "offset": max(0, int(offset)),
            "inc": "media",
        }
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        for attempt in range(1, self.retries + 1):
            self._throttle()
            try:
                response = self._session.get(API_URL, params=params, headers=headers, timeout=self.timeout)
            except Exception:
                if attempt < self.retries:
                    self._sleep(min(30.0, 2.0**attempt) + 0.5)
                    continue
                return []
            if response.status_code in (429, 503):
                if attempt < self.retries:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        wait = float(retry_after) if retry_after else 0.0
                    except (TypeError, ValueError):
                        wait = 0.0
                    self._sleep(max(min(30.0, 2.0**attempt), wait) + 0.5)
                    continue
                return []
            if response.status_code != 200:
                return []
            data = response.json()
            return list(data.get("releases") or []) if isinstance(data, dict) else []
        return []

    def close(self) -> None:
        close = getattr(self._session, "close", None)
        if callable(close):
            close()
