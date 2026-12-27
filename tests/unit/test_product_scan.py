from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from arbitrage.cli.__main__ import build_parser
from arbitrage.cli import books as books_cli
from arbitrage.core.config import load_config
from arbitrage.core.models import BuybackQuote, Listing
from arbitrage.dashboard.service import DashboardService
from arbitrage.markets.product_scan import (
    ProductScanOptions,
    ProductScanResult,
    parse_candidates_text_global,
    route_market_for_item_type,
    run_product_scan,
)
from arbitrage.registry import CodeRegistry
from arbitrage.storage.market import MarketDatabase


BOOKS_ISBN = "9788804668237"
BOOK2_ISBN = "9788821457098"
CD_EAN = "4006381333931"  # ISBN-valid? no: EAN non-978, checksum valido
GAME_EAN = "0045496428068"
DVD_EAN = "5051890309952"


def _eans_ok() -> list[str]:
    # Verifica che i codici del fixture siano GTIN validi.
    from arbitrage.core.identifiers import normalize_identifier

    for c in (BOOKS_ISBN, BOOK2_ISBN, CD_EAN, GAME_EAN, DVD_EAN):
        assert normalize_identifier(c) is not None, c
    return [BOOKS_ISBN, BOOK2_ISBN, CD_EAN, GAME_EAN, DVD_EAN]


def _config(tmp_path: Path):
    def media_block(name: str, item_types: str, min_price: str = "8.00") -> str:
        return f"""
[markets.{name}]
pipeline = "media"
label = "{name}"
database = "{{root}}/data/markets/{name}.db"
business_database = "{{root}}/data/business/{name}.db"
min_buyback_price = {min_price}
min_gross_margin = 4.00

[markets.{name}.estimates]
inbound_shipping = 0.00
outbound_shipping = 2.50
marketplace_fee_percent = 0.00
packaging = 0.20

[markets.{name}.media]
item_types = {item_types}
scrapers = ["ebay", "vinted"]
ebay_category_ids = ""
ebay_condition = "USED"
"""

    toml = f"""
version = 1

[general]
currency = "EUR"
default_market = "books"

[paths]
data_dir = "{{root}}/data"
exports_dir = "{{root}}/data/exports"
legacy_results = "{{root}}/legacy.json"

[markets.books]
pipeline = "books"
label = "Libri"
database = "{{root}}/data/markets/books.db"
business_database = "{{root}}/data/business/books.db"
min_buyback_price = 6.50
min_gross_margin = 4.00

[markets.books.estimates]
inbound_shipping = 0.00
outbound_shipping = 2.50
marketplace_fee_percent = 0.00
packaging = 0.20
"""
    toml += media_block("cd", '["cd"]')
    toml += media_block("dvd", '["dvd"]')
    toml += media_block("games", '["game", "videogame"]')
    toml += media_block("vinyl", '["vinyl"]')

    path = tmp_path / "arbitrage.toml"
    path.write_text(toml.format(root=tmp_path.as_posix()), encoding="utf-8")
    return load_config(path)


class FakeMomox:
    def __init__(self, responses: dict[str, BuybackQuote]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def lookup(self, identifier: str) -> BuybackQuote:
        self.calls.append(identifier)
        quote = self.responses.get(identifier)
        if quote is not None:
            return quote
        return BuybackQuote(
            provider="Momox", identifier=identifier, price=None, item_type="book"
        )


def _quote(identifier: str, price: str | None, item_type: str | None) -> BuybackQuote:
    return BuybackQuote(
        provider="Momox",
        identifier=identifier,
        price=Decimal(price) if price is not None else None,
        title=f"Titolo Momox {identifier}",
        item_type=item_type,
    )


class FakeListingSource:
    marketplace_name = "eBay"

    def __init__(self, buy_price: str = "4.00") -> None:
        self.buy_price = Decimal(buy_price)
        self.searched: list[str] = []

    def find(self, identifier: str, limit: int = 200) -> list[Listing]:
        self.searched.append(identifier)
        return [
            Listing(
                title=f"Annuncio {identifier}",
                url=f"https://example.test/item/{identifier}",
                price=self.buy_price,
                identifier=identifier,
                marketplace="eBay",
            )
        ]


def test_parse_candidates_formats_and_dedup():
    raw = "\n".join(
        [
            "# commento",
            f"{BOOKS_ISBN} | Manuale di fisica",
            "8804668237",  # ISBN-10 convertito a 9788804668237 -> duplicato
            "036000291452 | Prodotto UPC",  # UPC-12 -> 0036000291452
            "codice-non-valido | scarta",
        ]
    )
    cands = parse_candidates_text_global(raw)
    ids = [c.identifier for c in cands]
    assert BOOKS_ISBN in ids and ids.count(BOOKS_ISBN) == 1
    assert "0036000291452" in ids
    assert len(ids) == 2

    csv_raw = "isbn13,titolo\n9788804668237,Libro\n"
    assert parse_candidates_text_global(csv_raw)[0].identifier == BOOKS_ISBN

    json_raw = json.dumps({"results": {BOOKS_ISBN: {"title": "Vecchio legacy"}}})
    assert parse_candidates_text_global(json_raw)[0].title == "Vecchio legacy"


def test_route_market_by_item_type_and_fallback():
    all_m = {"books", "cd", "dvd", "games", "vinyl"}
    assert route_market_for_item_type("book", BOOKS_ISBN, all_m) == "books"
    assert route_market_for_item_type("Game", GAME_EAN, all_m) == "games"
    assert route_market_for_item_type("DVD", DVD_EAN, all_m) == "dvd"
    assert route_market_for_item_type("cd", CD_EAN, all_m) == "cd"
    assert route_market_for_item_type(None, BOOKS_ISBN, all_m) == "books"
    assert route_market_for_item_type(None, CD_EAN, all_m) is None
    assert route_market_for_item_type("console_smartphone", GAME_EAN, all_m) is None
    # Restrizione mercato: tipo CD non va su books.
    assert route_market_for_item_type("cd", CD_EAN, {"books"}) is None


def test_unified_scan_isolates_dbs_routes_types_and_reuses_global_cache(tmp_path):
    _eans_ok()
    config = _config(tmp_path)
    responses = {
        BOOKS_ISBN: _quote(BOOKS_ISBN, "20.00", "book"),
        BOOK2_ISBN: _quote(BOOK2_ISBN, "4.00", "book"),  # sotto soglia books 6.50
        CD_EAN: _quote(CD_EAN, "15.00", "cd"),
        GAME_EAN: _quote(GAME_EAN, "30.00", "book"),  # EAN non-ISBN classificato book da Momox!
        DVD_EAN: _quote(DVD_EAN, None, "game"),  # no_offer game
    }
    # Aggiungi un codice con item_type nuovo sconosciuto a Momox
    new_type_ean = "4006381333931"  # usiamo un EAN valido aggiuntivo
    import arbitrage.core.identifiers as ids

    # Trova un EAN valido diverso per il tipo sconosciuto
    candidate_base = "40063813339"
    unknown_ean = next(
        n for c in (f"{candidate_base}{i}" for i in range(10)) if (n := ids.normalize_identifier(c))
    )
    responses[unknown_ean] = _quote(unknown_ean, "12.00", "console_future")

    input_codes = list(responses.keys())
    fake_momox = FakeMomox(responses)
    sources: dict[str, FakeListingSource] = {}

    def scraper_factory(market: str):
        src = FakeListingSource("4.00")
        sources[market] = src
        return {"ebay": src}

    res = run_product_scan(
        config,
        "\n".join(input_codes),
        ProductScanOptions(limit=20, no_export=False),
        provider=fake_momox,
        scrapers_factory=scraper_factory,
    )

    # Ogni codice chiamato al massimo una volta su Momox in Fase A; Fase B zero chiamate.
    assert len(fake_momox.calls) == len(set(input_codes)) == len(input_codes)
    assert res.counts["momox_calls"] == len(input_codes)
    assert res.counts["below_threshold"] == 1
    assert res.counts["unmapped_item_type"] == 1
    assert res.new_item_types[0]["item_type"] == "console_future"

    # DB books contiene SOLO libri book (incluse sotto soglia in cache, non CD/game).
    books_vals = MarketDatabase(config.market_database("books")).valuation_records()
    assert {r["item_type"] for r in books_vals} == {"book"}
    assert {r["identifier"] for r in books_vals} == {BOOKS_ISBN, BOOK2_ISBN, GAME_EAN}

    # DB games contiene il no_offer game in cache ma NESSUNA ricerca listing per lui.
    games_db = MarketDatabase(config.market_database("games"))
    games_vals = games_db.valuation_records()
    assert all(r["item_type"] == "game" for r in games_vals)
    assert DVD_EAN in {r["identifier"] for r in games_vals}
    assert "games" not in sources  # nessun game sopra soglia da cercare su games!

    # Ricerca avvenuta su books (2 prodotti sopra soglia) e su cd (1 prodotto).
    assert set(sources.keys()) == {"books", "cd"}
    assert len(sources["books"].searched) == 2
    assert len(sources["cd"].searched) == 1
    assert len(res.opportunities) >= 2
    markets_in_opps = {o["market"] for o in res.opportunities}
    assert "books" in markets_in_opps and "cd" in markets_in_opps

    # Export cumulativo contiene tutti i mercati e non solo l'ultimo.
    campione = json.loads(Path(res.exports["annunci_campione_json"]).read_text(encoding="utf-8"))
    assert len(campione) == len(res.opportunities)
    assert len(campione) > 1

    # Secondo run: cache globale cross-DB -> ZERO chiamate Momox.
    fake_momox2 = FakeMomox({})
    res2 = run_product_scan(
        config,
        input_codes,
        ProductScanOptions(limit=20, no_export=True),
        provider=fake_momox2,
        scrapers_factory=scraper_factory,
        write_campione=False,
    )
    assert fake_momox2.calls == []
    assert res2.counts["momox_calls"] == 0


def test_unified_scan_momox_rate_limit_circuit_breaker_and_discarded(tmp_path):
    config = _config(tmp_path)
    # Registra un codice discarded nel codes.db temporaneo
    reg_path = Path(config.paths.data_dir) / "registry" / "codes.db"
    reg = CodeRegistry(reg_path)
    reg.register([(BOOK2_ISBN, "Scartato")], market="books", source="test")
    reg.connection.execute(
        "UPDATE identifiers SET state = 'discarded' WHERE identifier = ?", (BOOK2_ISBN,)
    )
    reg.commit()
    reg.close()

    other1 = "4006381333931"
    other2 = "9788821457098"
    from arbitrage.core.identifiers import normalize_identifier

    assert normalize_identifier(other1) and normalize_identifier(other2)

    responses = {
        other1: _quote(other1, "12.00", "book"),
        BOOKS_ISBN: _quote(BOOKS_ISBN, "0", None),  # errore
        BOOK2_ISBN: _quote(BOOK2_ISBN, "20.00", "book"),
        other2: _quote(other2, "20.00", "book"),
    }

    # Usa un input ordinato: prima discarded (saltato senza chiamata), poi un offer ok, poi un 403/429 -> stop immediato.
    bad_quote = BuybackQuote(
        provider="Momox",
        identifier=BOOKS_ISBN,
        error="HTTP 429 (access denied or rate limited); request stopped",
    )
    responses[BOOKS_ISBN] = bad_quote
    ordered_input = "\n".join([BOOK2_ISBN, other1, BOOKS_ISBN, other2])
    fake = FakeMomox(responses)

    res = run_product_scan(
        config,
        ordered_input,
        ProductScanOptions(limit=5, no_export=True),
        provider=fake,
        scrapers_factory=lambda m: {},
        write_campione=False,
    )

    assert res.counts["discarded_skipped"] == 1
    assert res.counts["aborted_rate_limit"] == 1
    # Ha chiamato other1 e BOOKS_ISBN (fallita con 429), poi si e' fermato: other2 MAI chiamato.
    assert fake.calls == [other1, BOOKS_ISBN]
    # Il 429 persistente non viene salvato nei DB mercato come valuation di errore.
    all_saved = MarketDatabase(config.market_database("books")).valuation_records()
    assert BOOKS_ISBN not in {r["identifier"] for r in all_saved}


def test_cli_scan_and_legacy_scan_share_unified_handler(monkeypatch, tmp_path, capsys):
    parser = build_parser()
    a1 = parser.parse_args(["scan", "input.txt"])
    a2 = parser.parse_args(["legacy", "scan", "input.txt"])
    assert a1.handler is a2.handler is books_cli._scan

    captured: list[tuple[object, ProductScanOptions]] = []

    def fake_run(config, input_data, options, **kwargs):
        captured.append((input_data, options))
        return ProductScanResult(
            market=options.market or "all",
            counts={"candidates": 1},
            opportunities=[],
            exports={},
        )

    monkeypatch.setattr(books_cli, "run_product_scan", fake_run)
    input_file = tmp_path / "in.txt"
    input_file.write_text(f"{BOOKS_ISBN}\n", encoding="utf-8")

    assert parser.parse_args(["scan", str(input_file), "--no-export"]).handler(
        parser.parse_args(["scan", str(input_file), "--no-export"])
    ) == 0
    legacy_args = parser.parse_args(["legacy", "scan", str(input_file), "--no-export"])
    assert legacy_args.handler(legacy_args) == 0

    assert len(captured) == 2
    assert isinstance(captured[0][1], ProductScanOptions)
    assert captured[0][1].market is None  # default globale tutti i mercati


def test_unified_scan_excludes_stale_listings_from_unrequested_scrapers(tmp_path):
    _eans_ok()
    config = _config(tmp_path)
    # Prima run che simula listing Vinted salvato nel passato nel DB libri.
    db = MarketDatabase(config.market_database("books")).initialize()
    db.upsert_valuation(_quote(BOOKS_ISBN, "60.00", "book"))
    stale = Listing(
        title="Libro di matematica sbagliato",
        url="https://www.vinted.it/items/999-stale",
        price=Decimal("2.00"),
        identifier=BOOKS_ISBN,
        marketplace="Vinted",
    )
    db.save_listings(BOOKS_ISBN, [stale], query=BOOKS_ISBN)

    # Run che chiede SOLO eBay: trova 1 annuncio eBay non conveniente, ma se non filtrassimo
    # includeremmo il vecchio Vinted a 2 EUR nel risultato!
    class ExpensiveEbay:
        marketplace_name = "eBay"

        def find(self, identifier: str, limit: int = 200):
            return [
                Listing(
                    title="Libro giusto caro",
                    url="https://www.ebay.it/itm/caro",
                    price=Decimal("58.00"),
                    identifier=identifier,
                    marketplace="eBay",
                )
            ]

    fake = FakeMomox({BOOKS_ISBN: _quote(BOOKS_ISBN, "60.00", "book")})
    res_clean = run_product_scan(
        config,
        BOOKS_ISBN,
        ProductScanOptions(scrapers=["ebay"], limit=10, no_export=True),
        provider=fake,
        scrapers_factory=lambda m: {"ebay": ExpensiveEbay()},
        write_campione=False,
    )
    assert res_clean.opportunities == []  # nessuna opportunita Vinted fantasma!

    res_all = run_product_scan(
        config,
        BOOKS_ISBN,
        ProductScanOptions(
            scrapers=["ebay"], limit=10, no_export=True, include_cached_opportunities=True, force=True
        ),
        provider=FakeMomox({}),
        scrapers_factory=lambda m: {"ebay": ExpensiveEbay()},
        write_campione=False,
    )
    assert any("vinted.it" in o["url"] for o in res_all.opportunities)


def test_dashboard_dispatches_unified_scan(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    # Usa config di test gia' scritta in tmp_path da _config
    _config(tmp_path)
    config = load_config(tmp_path / "arbitrage.toml")
    service = DashboardService(config)

    class ImmediateThread:
        def __init__(self, target=None, args=(), **kwargs):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr("arbitrage.dashboard.service.threading.Thread", ImmediateThread)
    calls = []

    def fake_product_scan(config_arg, input_text, options, **kwargs):
        calls.append((input_text, options))
        r = ProductScanResult(
            market="all",
            counts={"opportunities": 0, "candidates": 1},
            opportunities=[],
            exports={},
        )
        kwargs["progress"]("[*] fake unified run") if kwargs.get("progress") else None
        return r

    monkeypatch.setattr("arbitrage.dashboard.service.run_product_scan", fake_product_scan)

    out = service.start_scan("all", BOOKS_ISBN, {"pipeline": "unified", "limit": 25})
    assert out["pipeline"] == "unified"
    assert out["market"] == "all"
    assert len(calls) == 1
    assert isinstance(calls[0][1], ProductScanOptions)
    status = service.scan_status()
    assert status["status"] == "completed"
    assert status["result"]["pipeline"] == "unified"
