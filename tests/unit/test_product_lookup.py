from __future__ import annotations

from types import SimpleNamespace

from arbitrage.integrations.enrichment.product_lookup import resolve_title


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.responses:
            return self.responses.pop(0)
        return FakeResponse(404, {})

    def close(self):
        pass


class FakeMomox:
    def __init__(self, title=None):
        self.title = title
        self.calls = []

    def lookup(self, identifier):
        self.calls.append(identifier)
        return SimpleNamespace(title=self.title)


def test_resolve_title_uses_momox_when_available():
    momox = FakeMomox(title="Elden Ring PS5")
    title = resolve_title("9788804668237", momox_client=momox)
    assert title == "Elden Ring PS5"
    assert momox.calls == ["9788804668237"]


def test_resolve_title_falls_back_to_google_books_for_isbn(monkeypatch):
    monkeypatch.delenv("MOMOX_API_TOKEN", raising=False)
    session = FakeSession(
        [
            FakeResponse(
                200,
                {
                    "items": [
                        {
                            "volumeInfo": {
                                "title": "Il nome della rosa",
                                "subtitle": "Edizione speciale",
                            }
                        }
                    ]
                },
            )
        ]
    )
    title = resolve_title("9788804668237", session=session)
    assert title == "Il nome della rosa - Edizione speciale"
    assert "googleapis.com/books/v1/volumes" in session.calls[0][0]


def test_resolve_title_falls_back_to_open_library(monkeypatch):
    monkeypatch.delenv("MOMOX_API_TOKEN", raising=False)
    session = FakeSession(
        [
            FakeResponse(200, {"items": []}),
            FakeResponse(404, {}),
            FakeResponse(200, {"docs": [{"title": "Clean Code"}]}),
        ]
    )
    title = resolve_title("9780132350884", session=session)
    assert title == "Clean Code"