from __future__ import annotations

from arbitrage.registry import CodeRegistry, register_codes

ISBN = "9788821457142"
EAN = "5053083264925"


def _registry(tmp_path) -> CodeRegistry:
    return CodeRegistry(tmp_path / "codes.db")


def test_nuovo_codice_entra_con_stato_new_ed_evento(tmp_path) -> None:
    registry = _registry(tmp_path)
    result = registry.register([(ISBN, "Libro  di   prova")], market="books", source="test")
    registry.commit()

    assert (result.new, result.updated, result.invalid) == (1, 0, 0)
    row = registry.connection.execute("SELECT * FROM identifiers").fetchone()
    assert row["state"] == "new"
    assert row["market"] == "books"
    assert row["title"] == "Libro di prova"
    events = registry.connection.execute("SELECT event FROM code_events").fetchall()
    assert [event["event"] for event in events] == ["discovered"]
    registry.close()


def test_codice_noto_si_aggiorna_senza_toccare_lo_stato(tmp_path) -> None:
    registry = _registry(tmp_path)
    registry.register([(ISBN, "")], market="books", source="file:a")
    registry.connection.execute("UPDATE identifiers SET state = 'dormant'")
    registry.commit()

    result = registry.register([(ISBN, "Titolo nuovo")], market="books", source="harvest:vinted")
    registry.commit()

    assert (result.new, result.updated) == (0, 1)
    row = registry.connection.execute("SELECT * FROM identifiers").fetchone()
    assert row["state"] == "dormant"
    assert row["title"] == "Titolo nuovo"
    assert set(row["sources"].split(",")) == {"file:a", "harvest:vinted"}
    assert registry.connection.execute("SELECT COUNT(*) FROM code_events").fetchone()[0] == 1
    registry.close()


def test_codici_non_validi_sono_contati_e_scartati(tmp_path) -> None:
    registry = _registry(tmp_path)
    result = registry.register([("123", ""), ("abc", ""), (EAN, "")], market="games", source="t")
    registry.commit()

    assert (result.new, result.invalid) == (1, 2)
    registry.close()


def test_isbn_va_in_books_e_media_nel_proprio_mercato(tmp_path) -> None:
    registry = _registry(tmp_path)
    registry.register([(EAN, "")], market="dvd", source="t")
    registry.commit()
    market = registry.connection.execute("SELECT market FROM identifiers").fetchone()[0]
    assert market == "dvd"
    registry.close()


def test_register_codes_salva_subito(tmp_path) -> None:
    path = tmp_path / "codes.db"
    result = register_codes([(ISBN, "x")], market="books", source="test", path=path)
    assert result.new == 1
    registry = CodeRegistry(path)
    assert registry.summary()["identifiers"] == 1
    registry.close()
