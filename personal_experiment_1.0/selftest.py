"""Smoke test veloce per moduli e scraper della codebase.

Uso:
    python selftest.py                 # controlli offline, nessuna rete
    python selftest.py --live          # aggiunge i test live (rete + credenziali)
    python selftest.py --live --isbn 9788821455414
    python selftest.py --only vinted ebay
"""

from __future__ import annotations

import argparse
import inspect
import sys
import traceback
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_ISBN = "9788821455414"

CHECKS: list[tuple[str, bool, object]] = []


class SkipCheck(Exception):
    pass


def check(name: str, live: bool = False):
    def register(function):
        CHECKS.append((name, live, function))
        return function

    return register


@check("syntax")
def check_syntax() -> str:
    files = [
        path
        for path in PROJECT_DIR.rglob("*.py")
        if ".venv" not in path.parts and "__pycache__" not in path.parts
    ]
    for path in files:
        source = path.read_text(encoding="utf-8")
        compile(source, str(path), "exec")
    return f"{len(files)} file compilati"


@check("imports")
def check_imports() -> str:
    modules = (
        "book_business.isbn",
        "book_business.identifiers",
        "book_business.title_lookup",
        "book_business.models",
        "book_business.buyback.momox",
        "book_business.rate_limit",
        "book_business.scrapers.market_source",
        "vinted_connector.scraper_working",
        "momox_connector.momox_search",
        "global_arbitrage",
        "vinted_reverse_search",
        "comprovendolibri_connector.cvlibri_scraper",
        "ebay_connector.ebay_search",
    )
    for module in modules:
        __import__(module)
    return f"{len(modules)} moduli importati"


@check("isbn")
def check_isbn() -> str:
    from book_business.isbn import find_isbns, normalize_isbn

    assert normalize_isbn("978-88-214-5541-4") == "9788821455414"
    assert normalize_isbn("0306406152") == "0306406152"
    assert normalize_isbn("9788821455413") is None
    assert "9788821455414" in find_isbns("vendesi libro ISBN 978-88-214-5541-4")
    return "normalizzazione e checksum OK"


@check("identifiers")
def check_identifiers() -> str:
    from book_business.identifiers import identifier_kind, normalize_identifier

    assert normalize_identifier("978-88-214-5541-4") == "9788821455414"
    assert normalize_identifier("0306406152") == "9780306406157"
    assert normalize_identifier("0014633744507") == "0014633744507"
    assert normalize_identifier("014633744507") == "0014633744507"
    assert normalize_identifier("9788821455413") is None
    assert normalize_identifier("non-un-codice") is None
    assert identifier_kind("9788821455414") == "isbn"
    assert identifier_kind("0014633744507") == "ean"
    return "ISBN/EAN/UPC normalizzati e checksum OK"


@check("title-lookup")
def check_title_lookup() -> str:
    from book_business.title_lookup import (
        _Candidate,
        _best_candidate,
        _query_variants,
        _rank_candidates,
        _similarity,
    )

    assert _query_variants("Libro [NUOVO] Atlante di anatomia - Autore (Editore)")[0] == (
        "Libro Atlante di anatomia - Autore"
    )
    assert _similarity("Atlante anatomia umana", "Atlante di anatomia umana") > 0.8
    candidates = [
        _Candidate("9788821457128", "Netter. Atlante di anatomia umana", 2022),
        _Candidate("9788895197869", "Anatomia del ciclismo", 2020),
    ]
    match = _best_candidate("Atlante anatomia umana tascabile", candidates, 0.65)
    assert match is not None and match[0].isbn == "9788821457128", match
    assert _best_candidate("Concorsi teoria e quiz", candidates, 0.65) is None

    editions = [
        _Candidate("9788821439124", "Netter. Atlante di anatomia umana", 2014),
        _Candidate("9788821457128", "Netter. Atlante di anatomia umana", 2022),
        _Candidate("9788821457098", "Netter. Atlante di anatomia umana sistematica", 2022),
    ]
    ranked = _rank_candidates("Atlante di anatomia umana", editions, 0.0)
    assert len(ranked) == 3, ranked
    assert ranked[0][0].isbn == "9788821457128", ranked
    return "normalizzazione titoli, soglia e selezione multi-edizione OK"



@check("potentials-dedupe")
def check_potentials_dedupe() -> str:
    import contextlib
    import io
    import tempfile
    from decimal import Decimal

    import vinted_reverse_search as scanner
    from book_business.models import BuybackResult
    from book_business.title_lookup import TitleMatch

    class FakeScraper:
        def search(self, params):
            if params.get("page") != 1:
                return []
            return [
                SimpleNamespace(
                    id=1,
                    url="/items/1",
                    price=5.0,
                    title="Atlante di anatomia",
                    currency="EUR",
                )
            ]

    class FakeResolver:
        providers = ("fake",)
        cache_path = Path("/tmp/fake-title-cache.json")
        min_score = 0.0

        def resolve(self, title):
            return TitleMatch("9788821457128", "edizione 2022", "fake", 0.92)

        def resolve_all(self, title, limit=0):
            return [
                TitleMatch("9788821457128", "edizione 2022", "fake", 0.92),
                TitleMatch("9788821439124", "edizione 2014", "fake", 0.90),
                TitleMatch("9788821457098", "edizione sistematica", "fake", 0.88),
            ]

        def save(self):
            pass

        def close(self):
            pass

    class FakeMomox:
        def __init__(self):
            self.lookups = []

        def lookup(self, isbn):
            self.lookups.append(isbn)
            return BuybackResult(provider="Momox", isbn=isbn, price=Decimal("12.00"))

    old_searches = scanner.SEARCHES
    scanner.SEARCHES = ("test",)
    try:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            potentials = directory / "isbn_potenziali.txt"
            potentials.write_text("9788821439124 | già presente\n", encoding="utf-8")
            common = {
                "results_path": directory / "results.json",
                "potentials_path": potentials,
                "item_cache_path": directory / "items.json",
                "fetch_details": False,
                "title_resolver": FakeResolver(),
                "max_pages": 1,
            }
            with contextlib.redirect_stdout(io.StringIO()):
                added = scanner.scan_vinted(
                    FakeScraper(), None, mode="isbn", **common
                )
            lines = potentials.read_text(encoding="utf-8").splitlines()
            assert added == 2 and len(lines) == 3, lines
            assert sum(1 for line in lines if "9788821439124" in line) == 1

            momox = FakeMomox()
            with contextlib.redirect_stdout(io.StringIO()):
                added = scanner.scan_vinted(
                    FakeScraper(), momox, mode="evaluate", **common
                )
            assert added == 0, added
            assert momox.lookups == [], momox.lookups
            assert len(potentials.read_text(encoding="utf-8").splitlines()) == 3
    finally:
        scanner.SEARCHES = old_searches
    return "ISBN già nel TXT saltati, nessun duplicato e nessuna chiamata Momox"


@check("models")
def check_models() -> str:
    from book_business.models import Listing

    listing = Listing(
        title="Libro",
        url="https://www.vinted.it/items/1",
        price=Decimal("5.00"),
        currency="eur",
        isbn="978-88-214-5541-4",
        marketplace="Vinted",
    )
    assert listing.isbn == "9788821455414"
    assert listing.currency == "EUR"
    try:
        Listing(
            title="Rotto",
            url="https://example.com/1",
            price=Decimal("1"),
            currency="EUR",
            isbn="9788821455413",
            marketplace="Test",
        )
    except ValueError:
        return "Listing validato, ISBN errato rifiutato"
    raise AssertionError("un ISBN invalido è stato accettato")


@check("vinted")
def check_vinted() -> str:
    from vinted_connector.scraper_working import VintedBrowseScraper

    def item(identifier: int):
        return SimpleNamespace(
            id=identifier,
            url=f"/items/{identifier}",
            price=5.0,
            title=f"Libro {identifier}",
            currency="EUR",
        )

    class FakeClient:
        def __init__(self):
            self.pages = {page: [item(page)] for page in range(1, 11)}

        def search(self, params):
            return self.pages.get(params["page"], [])

    scraper = VintedBrowseScraper(request_delay=0, max_pages=10)
    scraper.client = FakeClient()
    events = []
    listings = scraper.search(
        "9788821455414", on_page=lambda page, count: events.append((page, count))
    )
    assert len(listings) == 10, len(listings)
    assert events == [(page, 1) for page in range(1, 11)], events
    return "10 pagine lette e annunci deduplicati"


@check("ebay")
def check_ebay() -> str:
    from book_business.scrapers.market_source import (
        EbayBrowseScraper,
        EbayConfigurationError,
        _extract_structural_isbn_summary,
        _shipping_cost,
    )

    assert "require_isbn" in inspect.signature(EbayBrowseScraper.search).parameters
    assert (
        _extract_structural_isbn_summary(
            {"title": "Libro ISBN 978-88-214-5541-4"}, "9788821455414"
        )
        == "9788821455414"
    )
    assert _shipping_cost([{"shippingCost": {"value": "4.50"}}]) == Decimal("4.50")
    try:
        EbayBrowseScraper(
            client_id="x", client_secret="y", environment="inesistente"
        )
    except EbayConfigurationError:
        return "estrazione ISBN, spedizione e configurazione OK"
    raise AssertionError("ambiente eBay non valido accettato")


@check("momox")
def check_momox() -> str:
    from book_business.buyback.base import parse_buyback_price
    from book_business.buyback.momox import _to_ean13

    assert _to_ean13("0306406152") == "9780306406157"

    class FakeResponse:
        headers = {"content-type": "application/json"}
        text = '{"price": 12.5, "product": {"title": "Libro"}}'

        def json(self):
            return {"price": 12.5, "product": {"title": "Libro"}}

    assert parse_buyback_price(FakeResponse()) == Decimal("12.50")
    return "EAN13 e parsing prezzo OK"


@check("rate-limit")
def check_rate_limit() -> str:
    from book_business.rate_limit import AdaptiveDelay

    slept: list[float] = []
    rng = SimpleNamespace(uniform=lambda low, high: 0.0)
    throttle = AdaptiveDelay(
        min_delay=0.2, max_delay=10.0, sleep=slept.append, rng=rng
    )

    assert throttle.wait() == 0.0  # prima richiesta immediata
    assert abs(throttle.wait() - 0.2) < 1e-9
    assert abs(throttle.slow_down() - 0.4) < 1e-9
    assert abs(throttle.wait() - 0.4) < 1e-9
    assert abs(throttle.speed_up() - 0.36) < 1e-9
    for _ in range(20):
        throttle.slow_down()
    assert throttle.current == 10.0
    return "partenza veloce, backoff e recupero OK"


@check("sorting")
def check_sorting() -> str:
    from book_business.models import Listing
    from test1 import collect_opportunities

    def listing(price: str, isbn: str, currency: str = "EUR") -> Listing:
        return Listing(
            title=f"Libro {isbn}",
            url=f"https://example.com/{isbn}-{price}",
            price=Decimal(price),
            currency=currency,
            isbn=isbn,
            marketplace="Test",
        )

    books = {
        "9788821455414": [Decimal("15.00"), "Alta priorità"],
        "9780306406157": [Decimal("80.00"), "Bassa priorità"],
        "9783161484100": [Decimal("10.00"), "Margine troppo basso"],
        "9780131103627": [Decimal("10.00"), "Valuta estera"],
    }
    listings = {
        "9788821455414": [listing("3.00", "9788821455414")],
        "9780306406157": [listing("50.00", "9780306406157")],
        "9783161484100": [listing("9.00", "9783161484100")],
        "9780131103627": [listing("2.00", "9780131103627", "USD")],
    }

    opportunities = collect_opportunities(books, listings)
    assert [item["isbn"] for item in opportunities] == [
        "9788821455414",
        "9780306406157",
    ], opportunities
    assert opportunities[0]["ratio"] < opportunities[1]["ratio"]
    return "rapporto costo/Momox crescente, margini bassi e valute escluse"


@check("comprovendolibri")
def check_comprovendolibri() -> str:
    from comprovendolibri_connector.cvlibri_scraper import parse_comprovendolibri

    html = """
    <div style="border-bottom: 1px solid #ccc">
      <a href="/ordina.asp?id=1">Libro di Test</a>
      <span>€ 12,50</span>
      <span>Condizioni: Buone</span>
    </div>
    """
    results = parse_comprovendolibri(html, "9788821455414")
    assert len(results) == 1, results
    assert results[0]["prezzo"] == 12.5
    assert results[0]["condizioni"] == "Buone"
    assert results[0]["url"].startswith("https://www.comprovendolibri.it/")
    return "parsing HTML OK"


@check("subito")
def check_subito() -> str:
    raise SkipCheck("connettore non ancora implementato (cartella vuota)")


@check("vinted-live", live=True)
def check_vinted_live(isbn: str) -> str:
    from vinted_connector.scraper_working import VintedBrowseScraper

    scraper = VintedBrowseScraper(max_pages=1)
    pages = []
    listings = scraper.search(
        isbn, on_page=lambda page, count: pages.append((page, count))
    )
    if not pages:
        raise AssertionError("nessuna pagina letta: Vinted ha bloccato la richiesta?")
    return f"pagina {pages[0][0]}: {pages[0][1]} annunci, {len(listings)} validi"


@check("ebay-live", live=True)
def check_ebay_live(isbn: str) -> str:
    from book_business.scrapers.market_source import (
        EbayBrowseScraper,
        EbayConfigurationError,
    )

    try:
        scraper = EbayBrowseScraper()
        listings = scraper.search(
            max_price=None,
            limit=3,
            query=isbn,
            sort="price",
            require_isbn=False,
        )
    except EbayConfigurationError as exc:
        raise SkipCheck(str(exc)) from exc
    return f"{len(listings)} annunci eBay trovati"


@check("momox-live", live=True)
def check_momox_live(isbn: str) -> str:
    from book_business.buyback.base import ProviderConfigurationError
    from book_business.buyback.momox import MomoxClient

    try:
        result = MomoxClient().lookup(isbn)
    except ProviderConfigurationError as exc:
        raise SkipCheck(str(exc)) from exc
    if result.error:
        raise AssertionError(result.error)
    if result.price is None:
        return "nessuna offerta Momox per questo ISBN"
    return f"offerta Momox €{result.price:.2f}"


@check("comprovendolibri-live", live=True)
def check_comprovendolibri_live(isbn: str) -> str:
    from comprovendolibri_connector.cvlibri_scraper import (
        fetch_comprovendolibri_html,
        parse_comprovendolibri,
    )

    html = fetch_comprovendolibri_html(isbn)
    results = parse_comprovendolibri(html, isbn)
    return f"{len(results)} annunci parsati"


def run(only: set[str], live: bool, isbn: str, verbose: bool) -> int:
    selected = [
        (name, is_live, function)
        for name, is_live, function in CHECKS
        if (not only or name in only) and (live or not is_live)
    ]
    if not selected:
        print("Nessun controllo selezionato.")
        return 1

    failures = 0
    skipped = 0
    passed = 0
    print(f"Controlli: {len(selected)} (live: {'sì' if live else 'no'})")
    for name, is_live, function in selected:
        label = "LIVE" if is_live else "OFFLINE"
        try:
            detail = (
                function(isbn)  # type: ignore[call-arg]
                if is_live
                else function()
            )
        except SkipCheck as exc:
            skipped += 1
            print(f"[SKIP] {name:<22} {label:<7} {exc}")
        except Exception as exc:
            failures += 1
            print(f"[FAIL] {name:<22} {label:<7} {type(exc).__name__}: {exc}")
            if verbose:
                traceback.print_exc()
        else:
            passed += 1
            print(f"[ OK ] {name:<22} {label:<7} {detail}")

    print(
        f"\nRisultato: {passed} OK, {skipped} SKIP, {failures} FAIL "
        f"(totale {len(selected)})."
    )
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test di moduli e scraper.")
    parser.add_argument(
        "--live", action="store_true", help="Esegue anche i test con rete e credenziali."
    )
    parser.add_argument(
        "--isbn", default=DEFAULT_ISBN, help=f"ISBN per i test live (default: {DEFAULT_ISBN})."
    )
    parser.add_argument(
        "--only",
        nargs="+",
        metavar="NOME",
        help="Esegue solo i controlli indicati (es. --only vinted ebay).",
    )
    parser.add_argument(
        "--list", action="store_true", help="Elenca i controlli disponibili."
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Mostra il traceback degli errori."
    )
    args = parser.parse_args()

    if args.list:
        for name, is_live, _ in CHECKS:
            print(f"{name:<22} {'live' if is_live else 'offline'}")
        return 0

    from dotenv import load_dotenv

    load_dotenv(PROJECT_DIR / ".env")
    return run(set(args.only or []), args.live, args.isbn, args.verbose)


if __name__ == "__main__":
    sys.exit(main())
