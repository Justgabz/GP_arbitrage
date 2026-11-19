from __future__ import annotations

import json

import pytest

from arbitrage.diagnostics.fixtures import (
    FixtureStore,
    RecordingSession,
    ReplaySession,
    request_key,
)


class FakeResponse:
    status_code = 200
    headers = {"Content-Type": "application/json", "Set-Cookie": "secret-cookie"}
    text = '{"access_token": "private", "price": "12.50"}'
    encoding = "utf-8"
    url = "https://example.test/api"

    def json(self):
        return json.loads(self.text)


class FakeSession:
    def __init__(self):
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return FakeResponse()


def test_record_redacts_secrets_and_replays(tmp_path):
    store = FixtureStore(tmp_path)
    session = FakeSession()
    recorder = RecordingSession(session, store)
    response = recorder.get(
        "https://example.test/api",
        params={"ean": "9780306406157"},
        headers={"Authorization": "Bearer private", "X-API-TOKEN": "private"},
    )
    assert response.status_code == 200

    fixture_path = next(tmp_path.glob("*.json"))
    raw = fixture_path.read_text(encoding="utf-8")
    assert "private" not in raw
    assert "secret-cookie" not in raw

    replay = ReplaySession(store)
    restored = replay.get("https://example.test/api", params={"ean": "9780306406157"})
    assert restored.status_code == 200
    assert restored.json() == {"access_token": "<redacted>", "price": "12.50"}
    assert len(replay.calls) == 1


def test_replay_fails_clearly_for_unrecorded_request(tmp_path):
    replay = ReplaySession(FixtureStore(tmp_path))
    with pytest.raises(FileNotFoundError, match="Fixture mancante"):
        replay.get("https://example.test/missing")


def test_request_key_ignores_headers_but_not_params():
    first = request_key("GET", "https://example.test", {"a": 1})
    assert first == request_key("get", "https://example.test", {"a": 1})
    assert first != request_key("GET", "https://example.test", {"a": 2})
