"""Fixture al confine del client Vinted, che nasconde la propria sessione HTTP."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from arbitrage.diagnostics.fixtures import FixtureStore

_ENDPOINT = "https://www.vinted.it/api/v2/catalog/items"
_FIELDS = ("id", "title", "price", "currency", "url")


def _item_snapshot(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return {field: item.get(field) for field in _FIELDS}
    return {field: getattr(item, field, None) for field in _FIELDS}


class RecordingVintedClient:
    def __init__(self, client: Any, store: FixtureStore) -> None:
        self.client = client
        self.store = store

    def search(self, params: dict[str, Any]) -> list[Any]:
        items = self.client.search(params) or []
        self.store.save(
            {"method": "VINTED", "url": _ENDPOINT, "params": params},
            {
                "status_code": 200,
                "headers": {"content-type": "application/json"},
                "text": json.dumps([_item_snapshot(item) for item in items], ensure_ascii=False),
            },
        )
        return items

    def __getattr__(self, name: str) -> Any:
        return getattr(self.client, name)


class ReplayVintedClient:
    def __init__(self, store: FixtureStore) -> None:
        self.store = store

    def search(self, params: dict[str, Any]) -> list[SimpleNamespace]:
        fixture = self.store.load("VINTED", _ENDPOINT, params=params)
        return [SimpleNamespace(**item) for item in json.loads(fixture["response"]["text"])]
