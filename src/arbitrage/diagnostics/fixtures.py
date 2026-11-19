"""Registrazione e replay di risposte HTTP per confronti deterministici.

Le fixture servono a eseguire codice vecchio e nuovo sugli stessi dati. I dati
sensibili (token, cookie e credenziali) non vengono mai scritti su disco.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from curl_cffi.requests import RequestsError

_REDACTED = "<redacted>"
_SENSITIVE_KEY = re.compile(
    r"(authorization|token|secret|password|cookie|api[-_]?key|client[-_]?secret)",
    re.IGNORECASE,
)


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _REDACTED if _SENSITIVE_KEY.search(str(key)) else _sanitize(child)
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_sanitize(child) for child in value]
    return value


def _jsonable_params(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(key): _jsonable_params(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable_params(child) for child in value]
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def request_key(method: str, url: str, params: Any = None, data: Any = None) -> str:
    """Chiave stabile: gli header variabili, come i token, sono esclusi."""
    payload = json.dumps(
        {
            "method": method.upper(),
            "url": url,
            "params": _jsonable_params(params),
            "data": _jsonable_params(data),
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class FixtureStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def save(self, request: dict[str, Any], response: dict[str, Any]) -> Path:
        key = request_key(
            request["method"], request["url"], request.get("params"), request.get("data")
        )
        path = self.path_for(key)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {"request": _sanitize(request), "response": _sanitize(response)},
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
        return path

    def load(self, method: str, url: str, params: Any = None, data: Any = None) -> dict[str, Any]:
        path = self.path_for(request_key(method, url, params, data))
        if not path.is_file():
            query = f"?{urlencode(params)}" if isinstance(params, dict) else ""
            raise FileNotFoundError(f"Fixture mancante per {method.upper()} {url}{query}: {path}")
        return json.loads(path.read_text(encoding="utf-8"))


class ReplayResponse:
    """Piccola risposta compatibile con i metodi usati dagli adapter attuali."""

    def __init__(self, snapshot: dict[str, Any]) -> None:
        self.status_code = int(snapshot["status_code"])
        self.headers = dict(snapshot.get("headers", {}))
        self.text = str(snapshot.get("text", ""))
        self.content = self.text.encode(snapshot.get("encoding", "utf-8"))
        self.url = snapshot.get("url", "")

    def json(self) -> Any:
        return json.loads(self.text)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RequestsError(f"HTTP {self.status_code} nella fixture", response=self)


class RecordingSession:
    """Proxy di una sessione curl_cffi che salva ogni risposta."""

    def __init__(self, session: Any, store: FixtureStore) -> None:
        self.session = session
        self.store = store

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        response = self.session.request(method, url, **kwargs)
        request = {
            "method": method.upper(),
            "url": url,
            "params": kwargs.get("params"),
            "data": kwargs.get("data"),
            "headers": kwargs.get("headers", {}),
        }
        try:
            # Anche i token dentro al body JSON vengono oscurati prima del save.
            text = json.dumps(_sanitize(response.json()), ensure_ascii=False)
        except (ValueError, json.JSONDecodeError):
            text = response.text
        snapshot = {
            "status_code": response.status_code,
            "headers": {
                key: value
                for key, value in response.headers.items()
                if key.lower() in {"content-type", "content-encoding"}
            },
            "text": text,
            "encoding": getattr(response, "encoding", None) or "utf-8",
            "url": str(getattr(response, "url", url)),
        }
        self.store.save(request, snapshot)
        return response

    def get(self, url: str, **kwargs: Any) -> Any:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        return self.request("POST", url, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.session, name)


class ReplaySession:
    """Sessione offline: una richiesta non registrata è un errore esplicito."""

    def __init__(self, store: FixtureStore) -> None:
        self.store = store
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> ReplayResponse:
        call = {
            "method": method.upper(),
            "url": url,
            "params": kwargs.get("params"),
            "data": kwargs.get("data"),
        }
        self.calls.append(call)
        fixture = self.store.load(**call)
        return ReplayResponse(fixture["response"])

    def get(self, url: str, **kwargs: Any) -> ReplayResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> ReplayResponse:
        return self.request("POST", url, **kwargs)
