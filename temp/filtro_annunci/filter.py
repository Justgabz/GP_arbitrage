import argparse
import hashlib
import html as html_lib
import json
import os
import random
import re
import sys
import tempfile
import threading
import time
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import requests

# ==============================================================================
# 1. CONFIGURAZIONE E BOOTSTRAP DEL PROGETTO
# ==============================================================================
BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"

INPUT_JSON = BASE_DIR / "annunci.json"
CACHE_FILE = BASE_DIR / "cache_valutazioni.jsonl"
PROGRESS_JSONL = BASE_DIR / "annunci_valutati.jsonl"
OUTPUT_JSON = BASE_DIR / "annunci_valutati.json"
CONCORSO_JSON = BASE_DIR / "libri_concorso.json"
CONCORSO_MD = BASE_DIR / "libri_concorso.md"
OUTPUT_MD = BASE_DIR / "report_affidabilita.md"

# Rende importabili i moduli del progetto senza modificare sys.path globale altrove.
PROJECT_ROOT = next((p for p in BASE_DIR.parents if (p / "src").is_dir()), None)
if PROJECT_ROOT is not None:
    _src = str(PROJECT_ROOT / "src")
    if _src not in sys.path:
        sys.path.insert(0, _src)

from curl_cffi import requests as cffi_requests  # noqa: E402

from arbitrage.core.identifiers import (  # noqa: E402
    find_isbns,
    normalize_identifier,
    normalize_isbn,
)
from arbitrage.integrations.marketplaces.subito import (  # noqa: E402
    SubitoScraper,
    SubitoScraperConfig,
)
from arbitrage.integrations.net.rate_limit import AdaptiveDelay  # noqa: E402

try:  # moduli opzionali: usati per l'analisi economica quando i dati lo permettono
    from arbitrage.core.models import BuybackQuote, Listing, decimal_or_none
    from arbitrage.markets.books.rules import BookRules, CostEstimates
except Exception:  # pragma: no cover - dipendenze non disponibili
    BuybackQuote = Listing = decimal_or_none = None
    BookRules = CostEstimates = None

try:
    from arbitrage.integrations.enrichment.product_lookup import resolve_title
except Exception:  # pragma: no cover
    resolve_title = None

# Modelli configurabili via ambiente, senza toccare il codice.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-2.5-flash")

# Soglia minima (0-100) per considerare affidabile un annuncio standard
SOGLIA_AFFIDABILITA = 65

# Quanti annunci valutare in una singola chiamata a Gemini (risparmia richieste)
BATCH_SIZE = 10

# Limite RPM verso Gemini
RPM_LIMIT = 12
MAX_RETRIES = 5

# Versione logica filtro: i record di cache con versione precedente vengono
# riclassificati/rivalutati secondo le regole nuove (riusando il testo gia' scaricato).
# v3: anche i CONCORSO vengono valutati per affidabilita' (score/LLM), mai saltati.
FILTER_LOGIC_VERSION = 3

# Intervallo minimo tra due riscritture del JSON completo durante il run (Windows
# lock AV/indicizzatore e file molto grandi richiedono meno riscritture possibili).
SNAPSHOT_MIN_INTERVAL = float(os.getenv("SNAPSHOT_MIN_INTERVAL", "15.0"))

# Scraping diretto delle pagine dettaglio (curl_cffi, TLS impersonato).
SCRAPING_WORKERS = int(os.getenv("SCRAPING_WORKERS", "2"))
SCRAPE_MAX_RETRIES = 3
SCRAPE_MIN_DELAY = 0.8
SCRAPE_MAX_DELAY = 8.0
SCRAPE_RETRY_BACKOFF = 2.0
SCRAPE_RETRY_JITTER = 0.25
CIRCUIT_BREAKER_THRESHOLD = 3
CIRCUIT_BREAKER_COOLDOWN = 60.0
REQUEST_TIMEOUT = 25

FETCH_OK = "OK"
FETCH_PARTIAL = "PARTIAL"
FETCH_NOT_FOUND = "NOT_FOUND"
FETCH_BLOCKED = "BLOCKED"
FETCH_TRANSIENT = "TRANSIENT_ERROR"
FETCH_SUCCESS_STATUSES = {FETCH_OK, FETCH_PARTIAL}
FETCH_RETRYABLE_STATUSES = {FETCH_BLOCKED, FETCH_TRANSIENT}

# Limite caratteri descrizione inviata all'LLM (evita sprechi su descrizioni giganti)
MAX_DESC_CHARS = 1800

# Stime economiche di default (coerenti con config/arbitrage.toml mercato libri).
MIN_GROSS_MARGIN = Decimal("4.00")
OUTBOUND_SHIPPING = Decimal("2.50")
PACKAGING = Decimal("0.20")
MARKETPLACE_FEE_PERCENT = Decimal("0.00")

# ==============================================================================
# 2. REGOLE CONCORSO, PRE-FILTRO TESTUALE E PROMPT AI
# ==============================================================================

# Pattern per isolare i libri concorso (valutazione manuale, no filtro affidabilità).
# Parole forti: specifiche di concorsi o marchi editoriali dedicati ai concorsi.
PATTERNS_CONCORSO_FORTE = [
    r"\bconcors[oi]\b",
    r"\bband[oi]\s+di\s+concorso\b",
    r"\bpreselettiv[aoi]\b",
    r"\bnissolino\b",
    r"\bmaggioli\b",
    r"\bneldiritto\b",
]
# Espressioni da ammettere nei TITOLI di libri, non nella trama/descrizione libera.
PATTERNS_CONCORSO_TITOLO_EXTRA = [
    r"\bprove\s+(scritte|orali|pratiche)\b",
    r"\bprova\s+(scritta|orale)\b",
]
PATTERNS_CONCORSO = PATTERNS_CONCORSO_FORTE + PATTERNS_CONCORSO_TITOLO_EXTRA
REGEX_CONCORSO_FORTE = re.compile("|".join(PATTERNS_CONCORSO_FORTE), re.IGNORECASE)
REGEX_CONCORSO_TITOLO = re.compile(
    "|".join(PATTERNS_CONCORSO), re.IGNORECASE
)
REGEX_CONCORSO = REGEX_CONCORSO_TITOLO

# Enti/forze (polizia, esercito, funzionari...) NON bastano da soli: un romanzo thriller
# cita spesso "polizia" o "esercito" nella trama. Valgono solo con contesto d'esame concorso.
REGEX_ISTITUZIONI_CONCORSO = re.compile(
    r"\b(?:"
    r"polizia(?:\s+di\s+stato|\s+penitenziaria|\s+locale)?"
    r"|carabinieri"
    r"|guardia\s+di\s+finanza"
    r"|esercito"
    r"|marina\s+militare|aeronautica\s+militare"
    r"|forze\s+armate"
    r"|vigili\s+del\s+fuoco"
    r"|funzionari[oi]"
    r"|istruttor[ei]"
    r"|pubblica\s+amministrazione"
    r"|comune\s+e\s+enti\s+locali"
    r")\b",
    re.IGNORECASE,
)
REGEX_CONTESTO_CONCORSO = re.compile(
    r"concors|band[oi]\b|reclutament|preselettiv"
    r"|prove\s+(?:scritte|orali|pratiche|di\s+ammissione|di\s+selezione)"
    r"|esame\s+di\s+(?:stato|ammissione|concorso)|esami\s+di\s+ammissione"
    r"|quiz\s+(?:di\s+preparazione|per\s+concorsi|per\s+l'ammissione)"
    r"|allievi\s+(?:agenti|marescialli|ufficiali|carabinieri)|vfp\s*4"
    r"|accademia\s+militare|scuola\s+allievi|selezione\s+pubblica",
    re.IGNORECASE,
)


def concorso_contestuale(testo: str) -> bool:
    """True solo se enti/forze compaiono vicino a riferimenti di concorso/esame."""
    testo = testo or ""
    for m in REGEX_ISTITUZIONI_CONCORSO.finditer(testo):
        finestra = testo[max(0, m.start() - 90) : min(len(testo), m.end() + 90)]
        if REGEX_CONTESTO_CONCORSO.search(finestra):
            return True
    return False


def concorso_in_titolo(testo: str) -> bool:
    """Segnale concorso valido su un titolo di libro (target o annuncio)."""
    testo = testo or ""
    return bool(REGEX_CONCORSO_TITOLO.search(testo)) or concorso_contestuale(testo)


# Espressioni che indicano quasi certamente fotocopia / PDF / spirale / non originale.
# I gruppi di contesto sono OBBLIGATORI: "stampato" o "anelli" da soli non bastano.
PAROLE_SCARTO_IMMEDIATO = [
    r"\bfotocopi[ae]\b",
    r"\bfotocopia\w*\b",
    r"\bfile\s+pdf\b",
    r"\bformato\s+pdf\b",
    r"\bin\s+pdf\b",
    r"\bsolo\s+pdf\b",
    r"\bversione\s+pdf\b",
    r"\bpdf\b",
    r"\bebook\b",
    r"\be-book\b",
    r"\brilegat\w*\s+(?:ad\s+anelli|a\s+anelli|a\s+spirale|con\s+spirale)\b",
    r"\b(?:a|con)\s+spirale\b",
    r"\bspirale\s+(?:in\s+plastica|plastica|metallica)\b",
    r"\b(?:ad\s+anelli|a\s+anelli|rilegatura\s+ad\s+anelli)\b",
    r"\bstampat[oaie]\s+(?:da\s+pdf|a\s+colori|in\s+bianco\s+e\s+nero|in\s+casa|a\s+casa|con\s+stampante)\b",
    r"\bstampa\s+(?:casalinga|fatta\s+in\s+casa|da\s+pdf)\b",
    r"\bscansion[ei]\b",
    r"\bdispens[ae]\b",
]
REGEX_FOTOCOPIE_PDF = re.compile("|".join(PAROLE_SCARTO_IMMEDIATO), re.IGNORECASE)

# Negazioni esplicite per evitare falsi scarti quando il testo dice "no fotocopie / non è pdf"
REGEX_NEGAZIONE_COPIA = re.compile(
    r"\b(?:no|senza|non\s+(?:è|e|sono|si\s+tratta\s+di|in|come))\s+"
    r"(?:in\s+|formato\s+)?(?:fotocopi\w*|pdf|ebook|e-book|dispensa|dispense|dispenser|spiral\w*|anell\w*|stamp\w*)\b",
    re.IGNORECASE,
)

STOPWORDS_TITOLO = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "di", "del", "dello", "della",
    "dei", "degli", "delle", "da", "dal", "dallo", "dalla", "dai", "dagli", "dalle", "al",
    "allo", "alla", "ai", "agli", "alle", "nel", "nello", "nella", "nei", "negli", "nelle",
    "col", "coi", "con", "per", "sul", "sullo", "sulla", "che", "non", "come", "piu", "più",
    "sono", "sua", "suo", "sue", "suoi", "sia", "anche", "libro", "libri", "testo", "volume",
    "volumi", "vol", "edizione", "ediz", "nuova", "nuovo", "contenuto", "digitale",
    "elettronicamente", "fornito", "fornita", "online", "ebook", "manuale",
}


def _tokens_significativi(titolo: str) -> set[str]:
    parole = re.findall(r"[a-z0-9]{3,}", (titolo or "").lower())
    return {p for p in parole if p not in STOPWORDS_TITOLO and not p.isdigit()}


def _sovrapposizione_titoli(t_target: str, t_ann: str) -> tuple[float, bool]:
    """Frazione di token significativi del target presenti nel titolo annuncio.

    Restituisce ``(ratio, determinabile)``: non penalizza se uno dei due titoli
    non ha abbastanza parole significative.
    """
    a = _tokens_significativi(t_target)
    b = _tokens_significativi(t_ann)
    if not a or not b:
        return 1.0, False
    return len(a & b) / len(a), True

# Indizi sospetti da segnalare all'LLM (non scartano da soli, ma abbassano l'affidabilità)
PATTERNS_SOSPETTI = [
    (r"\b(copia|riproduzione|replica)\b", "Menziona 'copia/riproduzione/replica'"),
    (r"\b(solo\s+copertina|copertina\s+rigida\s+vuota|lotto\s+misto|lotto\s+di)\b", "Possibile lotto o solo copertina"),
    (r"\b(codice\s+(già\s+)?(usato|riscattato|grattato)|senza\s+codice|piattaforma\s+non\s+inclusa)\b", "Possibile codice/accesso online non disponibile"),
    (r"\b(vecchia\s+edizione|edizione\s+precedente|anno\s+201\d|anno\s+202[0-2])\b", "Possibile edizione datata"),
    (r"\b(sottolineat\w*|evidenziat\w*|appunti|scritte\w*|pagine\s+(staccate|mancanti|rovinate|strappate))\b", "Segnali di usura/segni interni o pagine difettose"),
]

SYSTEM_PROMPT = """
Sei un analista rigoroso di affidabilità per annunci di LIBRI usati acquistati per rivenderli
a un comparatore di libri (Momox). Il TARGET è SEMPRE un libro fisico identificato da un ISBN
con il suo titolo bibliografico (che può essere breve o ambiguo, es. "ECG" è un libro di
elettrocardiografia, NON un orologio o uno smartwatch con funzione ECG).
Non hai accesso alle immagini: devi valutare l'affidabilità dell'annuncio incrociando
TUTTI i dati testuali e i metadati forniti (titolo annuncio, descrizione completa, prezzo,
campi extra, ISBN/EAN e segnali estratti dal codice).

Regole di valutazione (0-100):
1. FOTOCOPIE / PDF / SPIRALE / ANELLI / STAMPE NON ORIGINALI:
   - Solo indizi concreti di fotocopia, PDF digitale come prodotto principale, rilegatura a spirale
     o ad anelli fatta in casa, stampa casalinga o scansione -> is_original=false,
     confidence_level="REJECTED", confidence_score <= 15.
   - ATTENZIONE: "rilegato", "brossura", "cartonato", "copertina rigida/flessibile", "stampato in Italia"
     sono NORMALI caratteristiche di un libro editoriale: NON sono prova di fotocopia né motivo
     di scarto! Non trattare la parola "rilegato" come sinonimo di fotocopia.
2. MISMATCH PRODOTTO / TIPOLOGIA / VOLUME / EDIZIONE / LOTTO (fondamentale):
   - Se l'annuncio NON riguarda un libro fisico (smartwatch, orologio, bracciale fitness, dispositivo
     elettronico, microfono, videogioco, corso/lezioni, offerta di lavoro, servizio, ecc.) anche se
     contiene parole simili al target (es. "ECG") -> is_exact_match=false, confidence_score <= 15.
   - Se il titolo/descrizione indica un'opera diversa, un romanzo/libro diverso dal titolo target,
     volume diverso, ISBN/EAN diverso o lotto misto/generico non allineato al target ->
     is_exact_match=false, confidence_score <= 35 (REJECTED o SUSPICIOUS).
   - Se il titolo target è corto/ambiguo (es. "ECG", "Fisica") verifica che nel testo dell'annuncio
     ci sia un riscontro reale che si tratta di un LIBRO su quell'argomento: non inventare match.
   - Se non c'è prova testuale sufficiente che l'annuncio sia proprio il libro del target (titolo
     generico tipo "libro universitario" senza titolo/autore coerente nel testo) -> is_exact_match=false,
     confidence_score <= 40.
3. CONDIZIONI / USURA / ALLEGATI / TRATTAMENTO:
   - Testi vaghi, promozionali o con dettagli mancanti/contraddittori vanno penalizzati (non dare
     mai 90+ su annunci brevi o generici senza riscontri, e non dare 85+ a un libro non confermato).
   - Oggetti guasti, non funzionanti, venduti per ricambi, o libri con pagine mancanti/staccate
     non sono acquistabili da Momox -> confidence_score <= 45 (anche se il titolo corrisponde).
   - Se il libro è originale e corrisponde al target ma ha sottolineature, evidenziazioni,
     piccola usura o mancanza di codici/allegati -> confidence_score tra 65 e 80 (ACCEPTABLE).
   - Solo se originale, match coerente e dimostrato col target libro, descrizione chiara e priva
     di red flag -> confidence_score tra 82 e 98 (VERIFIED).

Rispondi ESCLUSIVAMENTE in JSON valido conforme allo schema.
"""

BATCH_JSON_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "evaluations": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "item_id": {"type": "INTEGER"},
                    "confidence_score": {"type": "INTEGER"},
                    "confidence_level": {
                        "type": "STRING",
                        "enum": ["VERIFIED", "ACCEPTABLE", "SUSPICIOUS", "REJECTED"],
                    },
                    "is_original": {"type": "BOOLEAN"},
                    "is_exact_match": {"type": "BOOLEAN"},
                    "reasons": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                    },
                },
                "required": [
                    "item_id",
                    "confidence_score",
                    "confidence_level",
                    "is_original",
                    "is_exact_match",
                    "reasons",
                ],
            },
        }
    },
    "required": ["evaluations"],
}


# ==============================================================================
# 3. CARICAMENTO .ENV E CHIAMATA GEMINI
# ==============================================================================
def carica_api_key() -> str:
    if ENV_FILE.exists():
        with open(ENV_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and val and key not in os.environ:
                    os.environ[key] = val

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError(
            f"Chiave GEMINI_API_KEY non trovata in '{ENV_FILE}'.\n"
            "Aggiungi: GEMINI_API_KEY=la_tua_chiave"
        )
    return api_key


def chiama_gemini_api(
    api_key: str, prompt_utente: str, modello: str | None = None
) -> dict:
    nome_modello = modello or GEMINI_MODEL
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=nome_modello,
            contents=prompt_utente,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=BATCH_JSON_SCHEMA,
                temperature=0.1,
            ),
        )
        return json.loads(response.text)
    except ImportError:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{nome_modello}:generateContent?key={api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": prompt_utente}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": BATCH_JSON_SCHEMA,
            },
        }
        resp = requests.post(url, json=payload, timeout=60)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)


# ==============================================================================
# 4. SCRAPING DIRETTO CON curl_cffi E PARSING ROBUSTO
# ==============================================================================
_tls = threading.local()
_METRICS_LOCK = threading.Lock()
FETCH_METRICS: Counter[str] = Counter()
_CONTROLLERS: dict[str, "HostController"] = {}
_CONTROLLERS_LOCK = threading.Lock()


def _metric(nome: str, valore: int = 1) -> None:
    with _METRICS_LOCK:
        FETCH_METRICS[nome] += valore


def reset_fetch_metrics() -> None:
    with _METRICS_LOCK:
        FETCH_METRICS.clear()


def fetch_metrics_snapshot() -> dict[str, int]:
    with _METRICS_LOCK:
        return dict(FETCH_METRICS)


class CircuitOpenError(RuntimeError):
    """Il marketplace è in cooldown: nessuna nuova richiesta deve partire."""

    def __init__(self, marketplace: str, remaining: float) -> None:
        super().__init__(
            f"Circuit breaker {marketplace} aperto per altri {remaining:.1f}s"
        )
        self.marketplace = marketplace
        self.remaining = remaining


class HostController:
    """Rate limiter e circuit breaker condivisi da tutti i worker di un host."""

    def __init__(
        self,
        marketplace: str,
        *,
        min_delay: float | None = None,
        max_delay: float | None = None,
        threshold: int | None = None,
        cooldown: float | None = None,
        sleep=time.sleep,
    ) -> None:
        self.marketplace = marketplace
        self.threshold = threshold or CIRCUIT_BREAKER_THRESHOLD
        self.cooldown = CIRCUIT_BREAKER_COOLDOWN if cooldown is None else cooldown
        self.delay = AdaptiveDelay(
            min_delay=SCRAPE_MIN_DELAY if min_delay is None else min_delay,
            max_delay=SCRAPE_MAX_DELAY if max_delay is None else max_delay,
            sleep=sleep,
        )
        self._lock = threading.Lock()
        self._consecutive_blocks = 0
        self._circuit_open_until = 0.0

    def before_request(self) -> None:
        # Il lock resta acquisito durante il delay: le partenze dei worker sono
        # quindi distanziate globalmente, pur lasciando le risposte in parallelo.
        with self._lock:
            remaining = self._circuit_open_until - time.monotonic()
            if remaining > 0:
                _metric(f"circuit.{self.marketplace}.skipped")
                raise CircuitOpenError(self.marketplace, remaining)
            self.delay.wait()

    def on_success(self) -> None:
        with self._lock:
            self._consecutive_blocks = 0
            self.delay.speed_up()

    def on_transient(self) -> None:
        with self._lock:
            self.delay.slow_down()

    def on_block(self) -> int:
        with self._lock:
            self._consecutive_blocks += 1
            self.delay.slow_down()
            if self._consecutive_blocks >= self.threshold:
                self._circuit_open_until = time.monotonic() + self.cooldown
                _metric(f"circuit.{self.marketplace}.opened")
            return self._consecutive_blocks


def _controller_for(marketplace: str) -> HostController:
    with _CONTROLLERS_LOCK:
        controller = _CONTROLLERS.get(marketplace)
        if controller is None:
            controller = HostController(marketplace)
            _CONTROLLERS[marketplace] = controller
        return controller


def reset_scraping_state() -> None:
    """Pulisce stato condiviso e thread-local: utile per test e nuove esecuzioni."""
    with _CONTROLLERS_LOCK:
        _CONTROLLERS.clear()
    session = getattr(_tls, "session", None)
    if session is not None:
        session.close()
        del _tls.session
    scraper = getattr(_tls, "subito_scraper", None)
    if scraper is not None:
        scraper.close()
        del _tls.subito_scraper
    reset_fetch_metrics()


def _sessione_thread() -> cffi_requests.Session:
    if not hasattr(_tls, "session"):
        _tls.session = cffi_requests.Session(impersonate="chrome")
    return _tls.session


def _ricrea_sessione_thread() -> cffi_requests.Session:
    session = getattr(_tls, "session", None)
    if session is not None:
        session.close()
    _tls.session = cffi_requests.Session(impersonate="chrome")
    _metric("session.recreated")
    return _tls.session


def _subito_scraper_thread() -> SubitoScraper:
    if not hasattr(_tls, "subito_scraper"):
        _tls.subito_scraper = SubitoScraper(
            SubitoScraperConfig(
                impersonate="chrome",
                timeout=REQUEST_TIMEOUT,
                max_retries=2,
                retry_backoff=2.0,
                min_delay=0.2,
                max_delay=0.5,
            )
        )
    return _tls.subito_scraper


def _ricrea_subito_scraper() -> SubitoScraper:
    scraper = getattr(_tls, "subito_scraper", None)
    if scraper is not None:
        scraper.close()
        del _tls.subito_scraper
    _metric("session.hades_recreated")
    return _subito_scraper_thread()


def _marketplace_from_url(url: str) -> str | None:
    host = urllib.parse.urlparse(url or "").netloc.lower()
    if "subito.it" in host:
        return "Subito"
    if "vinted.it" in host:
        return "Vinted"
    return None


def _estrai_meta(html_text: str, prop: str) -> str:
    pattern = re.escape(prop)
    m = re.search(
        rf'<meta[^>]+property=["\']{pattern}["\'][^>]+content=["\'](.*?)["\']',
        html_text,
        re.S | re.I,
    )
    if not m:
        m = re.search(
            rf'<meta[^>]+content=["\'](.*?)["\'][^>]+property=["\']{pattern}["\']',
            html_text,
            re.S | re.I,
        )
    return html_lib.unescape(m.group(1)).strip() if m else ""


def _parse_prezzo(raw: object) -> float:
    if raw is None:
        return 0.0
    testo = str(raw).replace("\xa0", " ").replace("&nbsp;", " ")
    m = re.search(
        r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})|\d+(?:[.,]\d{1,2})?|\d+", testo
    )
    if not m:
        return 0.0
    valore = m.group(0)
    if "," in valore:
        valore = valore.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", valore):
        valore = valore.replace(".", "")
    try:
        return float(valore)
    except ValueError:
        return 0.0


def _prezzo_da_offers(offers: object) -> float:
    if isinstance(offers, list) and offers:
        offers = offers[0]
    if isinstance(offers, dict):
        return _parse_prezzo(offers.get("price"))
    return 0.0


def _parse_subito(html_text: str) -> dict:
    titolo = ""
    descrizione = ""
    prezzo = 0.0

    blocchi = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_text,
        re.S | re.I,
    )
    for blocco in blocchi:
        try:
            data = json.loads(blocco)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and "@graph" in data:
            oggetti = data["@graph"]
        elif isinstance(data, list):
            oggetti = data
        else:
            oggetti = [data]
        for obj in oggetti:
            if not isinstance(obj, dict):
                continue
            tipo = obj.get("@type")
            if isinstance(tipo, list):
                tipo = tipo[0] if tipo else None
            if tipo not in ("Product", "Book") and not (
                "name" in obj and "offers" in obj
            ):
                continue
            titolo = titolo or html_lib.unescape(str(obj.get("name") or "")).strip()
            descrizione = descrizione or html_lib.unescape(
                str(obj.get("description") or "")
            ).strip()
            prezzo = prezzo or _prezzo_da_offers(obj.get("offers"))
            if titolo and descrizione and prezzo:
                break

    if not titolo:
        titolo = _estrai_meta(html_text, "og:title")
    if not descrizione:
        descrizione = _estrai_meta(html_text, "og:description")
    if not prezzo:
        prezzo = _parse_prezzo(_estrai_meta(html_text, "product:price:amount"))

    return {
        "titolo_annuncio": titolo,
        "descrizione_annuncio": descrizione,
        "prezzo": prezzo,
        "errore_scraping": not bool(titolo),
    }


def _parse_vinted(html_text: str) -> dict:
    titolo = _estrai_meta(html_text, "og:title")
    if titolo.endswith("| Vinted"):
        titolo = titolo[: -len("| Vinted")].strip()
    descrizione = _estrai_meta(html_text, "og:description")

    prezzo = 0.0
    idx = html_text.find('data-testid="item-price"')
    if idx != -1:
        finestra = re.sub(r"<[^>]+>", " ", html_text[idx : idx + 800])
        prezzo = _parse_prezzo(html_lib.unescape(finestra))
    if not prezzo:
        prezzo = _parse_prezzo(_estrai_meta(html_text, "product:price:amount"))

    return {
        "titolo_annuncio": titolo,
        "descrizione_annuncio": descrizione,
        "prezzo": prezzo,
        "errore_scraping": not bool(titolo),
    }


def _risultato_scraping(
    marketplace: str,
    status: str,
    *,
    titolo: str = "",
    descrizione: str = "",
    prezzo: float = 0.0,
    messaggio: str = "",
    fonte: str = "dettaglio",
) -> dict:
    errore = status in FETCH_RETRYABLE_STATUSES
    if errore:
        titolo = "ERRORE SCRAPING"
        descrizione = f"Recupero annuncio non riuscito [{status}]: {messaggio}"
    elif status == FETCH_NOT_FOUND:
        titolo = "ANNUNCIO NON DISPONIBILE"
        descrizione = f"Annuncio non più disponibile: {messaggio}"
    return {
        "titolo_annuncio": titolo,
        "descrizione_annuncio": descrizione,
        "prezzo": float(prezzo or 0.0),
        "errore_scraping": errore,
        "fetch_status": status,
        "marketplace": marketplace,
        "fonte_scraping": fonte,
    }


def _finalizza_scraping(dati: dict) -> dict:
    marketplace = dati.get("marketplace") or "Sconosciuto"
    status = dati.get("fetch_status") or FETCH_TRANSIENT
    _metric(f"fetch.{marketplace}.{status}")
    return dati


def _canonical_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url or "")
    host = parsed.netloc.lower().removeprefix("www.")
    path = urllib.parse.unquote(parsed.path).rstrip("/")
    return f"{host}{path}".lower()


def _subito_ad_id(url: str) -> str | None:
    path = urllib.parse.urlparse(url or "").path
    match = re.search(r"-(\d+)\.htm/?$", path)
    return match.group(1) if match else None


def _stesso_annuncio_subito(url: str, candidate: object) -> bool:
    candidate_url = str(getattr(candidate, "url", "") or "")
    if _canonical_url(url) and _canonical_url(url) == _canonical_url(candidate_url):
        return True
    target_id = _subito_ad_id(url)
    if not target_id:
        return False
    if _subito_ad_id(candidate_url) == target_id:
        return True
    urn = str(getattr(candidate, "id", "") or "")
    return target_id in re.findall(r"\d{6,}", urn)


def _titolo_da_url(url: str) -> str:
    nome = urllib.parse.urlparse(url or "").path.rstrip("/").split("/")[-1]
    nome = re.sub(r"-\d+\.htm$", "", nome)
    return urllib.parse.unquote(nome).replace("-", " ").strip()


def _status_da_eccezione(exc: Exception) -> int | None:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int):
        return status
    match = re.search(r"\b(403|429|500|502|503|504)\b", str(exc))
    return int(match.group(1)) if match else None


def _retry_sleep(tentativo: int) -> None:
    attesa = SCRAPE_RETRY_BACKOFF ** tentativo + random.uniform(
        0, SCRAPE_RETRY_JITTER
    )
    if attesa > 0:
        time.sleep(attesa)


def _fallback_subito_hades(
    url: str,
    titoli_target: list[str],
    controller: HostController,
    scraper: SubitoScraper | None = None,
) -> dict | None:
    """Cerca l'annuncio esatto su Hades; non accetta mai un risultato simile."""
    scraper_iniettato = scraper is not None
    if scraper is None:
        scraper = _subito_scraper_thread()

    query_candidates = list(
        dict.fromkeys(
            query.strip()
            for query in [*titoli_target, _titolo_da_url(url)]
            if query and query.strip()
        )
    )
    for query in query_candidates:
        try:
            controller.before_request()
            risultati = scraper.search_by_query(
                query, limit=50, use_fallback=False
            )
            controller.on_success()
            _metric("hades.query.success")
        except CircuitOpenError:
            return None
        except Exception as exc:
            status = _status_da_eccezione(exc)
            _metric(f"hades.query.http.{status or 'network'}")
            if status in (403, 429):
                blocks = controller.on_block()
                if blocks >= 2 and not scraper_iniettato:
                    scraper = _ricrea_subito_scraper()
            else:
                controller.on_transient()
            continue

        for candidate in risultati:
            if not _stesso_annuncio_subito(url, candidate):
                continue
            _metric("hades.exact_match")
            return _risultato_scraping(
                "Subito",
                FETCH_PARTIAL,
                titolo=str(getattr(candidate, "title", "") or ""),
                descrizione="",
                prezzo=float(getattr(candidate, "price", None) or 0.0),
                messaggio="Dati parziali da Hades: descrizione non disponibile.",
                fonte="hades",
            )
        _metric("hades.no_exact_match")
    return None


def fetch_listing(
    url: str,
    titolo_target: str | None = None,
    *,
    titoli_target: list[str] | None = None,
    session=None,
    controller: HostController | None = None,
    hades_scraper: SubitoScraper | None = None,
) -> dict:
    """Recupera un annuncio con rate limit condiviso, retry e fallback esatto."""
    marketplace = _marketplace_from_url(url)
    if marketplace is None:
        return _finalizza_scraping(
            _risultato_scraping(
                "Sconosciuto",
                FETCH_TRANSIENT,
                messaggio=f"marketplace non supportato: {url}",
            )
        )

    controller = controller or _controller_for(marketplace)
    session_iniettata = session is not None
    session = session or _sessione_thread()
    headers = {
        "Accept-Language": "it-IT,it;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    titoli = list(
        dict.fromkeys(
            titolo.strip()
            for titolo in [*(titoli_target or []), titolo_target]
            if titolo and titolo.strip()
        )
    )
    ultimo_status = FETCH_TRANSIENT
    ultimo_errore = "errore sconosciuto"

    for tentativo in range(1, SCRAPE_MAX_RETRIES + 1):
        try:
            controller.before_request()
        except CircuitOpenError as exc:
            ultimo_status = FETCH_BLOCKED
            ultimo_errore = str(exc)
            break

        try:
            resp = session.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        except Exception as exc:
            ultimo_status = FETCH_TRANSIENT
            ultimo_errore = str(exc)
            controller.on_transient()
            _metric(f"http.{marketplace}.network")
            if tentativo < SCRAPE_MAX_RETRIES:
                _retry_sleep(tentativo)
            continue

        status_code = resp.status_code
        _metric(f"http.{marketplace}.{status_code}")
        if status_code == 200:
            dati = (
                _parse_subito(resp.text)
                if marketplace == "Subito"
                else _parse_vinted(resp.text)
            )
            if dati["titolo_annuncio"]:
                controller.on_success()
                return _finalizza_scraping(
                    _risultato_scraping(
                        marketplace,
                        FETCH_OK,
                        titolo=dati["titolo_annuncio"],
                        descrizione=dati["descrizione_annuncio"],
                        prezzo=dati["prezzo"],
                    )
                )
            ultimo_status = FETCH_TRANSIENT
            ultimo_errore = "pagina 200 ma contenuto non riconosciuto"
            controller.on_transient()
        elif status_code in (404, 410):
            controller.on_success()
            return _finalizza_scraping(
                _risultato_scraping(
                    marketplace,
                    FETCH_NOT_FOUND,
                    messaggio=f"HTTP {status_code}",
                )
            )
        elif status_code in (403, 429):
            ultimo_status = FETCH_BLOCKED
            ultimo_errore = f"HTTP {status_code}"
            blocks = controller.on_block()
            if blocks >= 2 and not session_iniettata:
                session = _ricrea_sessione_thread()
        else:
            ultimo_status = FETCH_TRANSIENT
            ultimo_errore = f"HTTP {status_code}"
            controller.on_transient()
            if not 500 <= status_code < 600:
                break

        if tentativo < SCRAPE_MAX_RETRIES:
            _retry_sleep(tentativo)

    if marketplace == "Subito":
        fallback = _fallback_subito_hades(
            url, titoli, controller, scraper=hades_scraper
        )
        if fallback is not None:
            return _finalizza_scraping(fallback)

    return _finalizza_scraping(
        _risultato_scraping(
            marketplace,
            ultimo_status,
            messaggio=ultimo_errore,
        )
    )


def estrai_dettagli_extra(item: dict) -> str:
    """Raccoglie eventuali campi extra presenti nel JSON (condizioni, edizione, città, venditore, ecc.)."""
    campi_esclusi = {
        "url", "isbn_target", "titolo_target",
        "titolo_annuncio", "titolo", "title",
        "descrizione_annuncio", "descrizione", "description",
        "prezzo", "price", "errore_scraping",
    }
    parti = []
    for k, v in item.items():
        if k in campi_esclusi or v in (None, "", [], {}):
            continue
        if isinstance(v, (dict, list)):
            v_str = json.dumps(v, ensure_ascii=False)[:250]
        else:
            v_str = str(v)[:200]
        parti.append(f"{k}={v_str}")
    return " ; ".join(parti) if parti else "Nessun dettaglio extra nel JSON"


def _raggruppa_per_url(
    standard: list[tuple[str, dict]],
) -> dict[str, list[tuple[str, dict]]]:
    gruppi: dict[str, list[tuple[str, dict]]] = {}
    for ck, item in standard:
        gruppi.setdefault(str(item.get("url", "")), []).append((ck, item))
    return gruppi


def scarica_annunci(
    standard: list[tuple[str, dict]], max_workers: int | None = None
) -> list[tuple[str, dict, dict]]:
    """Scarica una sola volta ogni URL e riusa il risultato per tutti i target."""
    gruppi = _raggruppa_per_url(standard)
    if not gruppi:
        return []

    def scarica_gruppo(url: str, gruppo: list[tuple[str, dict]]):
        titoli = list(
            dict.fromkeys(
                str(item.get("titolo_target") or "").strip()
                for _, item in gruppo
                if str(item.get("titolo_target") or "").strip()
            )
        )
        try:
            dati = fetch_listing(url, titoli_target=titoli)
        except Exception as exc:  # barriera di sicurezza per non perdere il chunk
            marketplace = _marketplace_from_url(url) or "Sconosciuto"
            dati = _risultato_scraping(
                marketplace, FETCH_TRANSIENT, messaggio=str(exc)
            )
        return gruppo, dati

    risultati: list[tuple[str, dict, dict]] = []
    workers = max_workers or SCRAPING_WORKERS
    with ThreadPoolExecutor(max_workers=workers) as pool:
        fut_map = {
            pool.submit(scarica_gruppo, url, gruppo): url
            for url, gruppo in gruppi.items()
        }
        for fut in as_completed(fut_map):
            gruppo, dati = fut.result()
            if len(gruppo) > 1:
                _metric("dedup.url_riusato", len(gruppo) - 1)
            for ck, item in gruppo:
                dati_target = dict(dati)
                dati_target["dettagli_extra"] = estrai_dettagli_extra(item)
                risultati.append((ck, item, dati_target))
    return risultati


def _testo_preliminare(item: dict) -> str:
    slug = urllib.parse.unquote(urllib.parse.urlparse(item.get("url", "")).path)
    slug = slug.replace("-", " ").replace("/", " ").replace(".", " ")
    return " ".join(
        [
            str(item.get("titolo_target", "")),
            str(item.get("categoria", "")),
            slug,
        ]
    )


def classifica_concorso_preliminare(item: dict) -> bool:
    """Classifica CONCORSO prima di qualsiasi richiesta di rete.

    Salta lo scraping solo quando il TARGET stesso e' un libro concorso: non basta
    che l'URL di un lotto o di un romanzo contenga la parola "concorsi".
    """
    return concorso_in_titolo(str(item.get("titolo_target") or ""))


def listing_da_target(item: dict) -> dict:
    return {
        "titolo_annuncio": str(item.get("titolo_target") or "Titolo target non disponibile"),
        "descrizione_annuncio": "Scraping non eseguito: annuncio classificato come CONCORSO.",
        "dettagli_extra": estrai_dettagli_extra(item),
        "prezzo": 0.0,
        "errore_scraping": False,
        "fetch_status": "SKIPPED_CONCORSO",
        "scraping_saltato": True,
        "marketplace": _marketplace_from_url(item.get("url", "")) or "",
    }


def is_libro_concorso(
    target_info: dict, listing_info: dict, analisi: dict | None = None
) -> bool:
    """Identifica i libri concorso da sottoporre a revisione manuale.

    Richiede che ci sia un segnale concorso coerente E che l'annuncio non sia un
    mismatch palese del prodotto (ISBN diverso, titolo di tutt'altro libro, offerta
    di lavoro): i mismatch vanno al filtro affidabilita' STANDARD e scartati.
    """
    analisi = analisi or analizza_parametri_testuali(target_info, listing_info)
    if analisi.get("isbn_match") is False:
        return False
    url = str(target_info.get("url") or "")
    if "/offerte-lavoro/" in url:
        return False

    tt = str(target_info.get("titolo_target") or "")
    ta = str(listing_info.get("titolo_annuncio") or "")
    desc = str(listing_info.get("descrizione_annuncio") or "")

    if not (concorso_in_titolo(tt) or concorso_contestuale(desc[:400]) or concorso_in_titolo(ta)):
        return False

    # Se abbiamo i dati reali dell'annuncio, il titolo annuncio deve essere coerente:
    # un romanzo che cita "polizia" nella trama non diventa un manuale per concorsi.
    if ta and not listing_info.get("scraping_saltato"):
        ta_conc = concorso_in_titolo(ta) or concorso_contestuale(ta)
        if not ta_conc and analisi.get("isbn_match") is not True:
            return False
        ov_t, ok = _sovrapposizione_titoli(tt, ta)
        if ok and ov_t < 0.2 and analisi.get("isbn_match") is not True:
            return False

    return concorso_in_titolo(tt) or concorso_in_titolo(ta) or analisi.get("isbn_match") is True


def analizza_parametri_testuali(target_info: dict, listing_info: dict) -> dict:
    """Estrae parametri e segnali oggettivi dal testo senza chiamare l'LLM."""
    titolo = listing_info.get("titolo_annuncio", "")
    desc = listing_info.get("descrizione_annuncio", "")
    extra = listing_info.get("dettagli_extra", "")
    testo = f"{titolo}\n{desc}\n{extra}"

    isbn_target_raw = str(target_info.get("isbn_target", ""))
    isbn_target = normalize_isbn(isbn_target_raw) or isbn_target_raw
    isbn_trovati = find_isbns(testo)

    target_cmp = normalize_identifier(isbn_target_raw)
    trovati_cmp = {normalize_identifier(x) for x in isbn_trovati}
    isbn_match = None
    if target_cmp and trovati_cmp:
        isbn_match = target_cmp in trovati_cmp

    anni_trovati = re.findall(r"\b(19\d\d|20[0-2]\d)\b", testo)
    edizioni_trovate = re.findall(r"\b(\d{1,2}[ª°]?\s*ed(?:\.|izione)?|edizione\s+\d{1,2})\b", testo, re.I)
    volumi_trovati = re.findall(r"\b(?:vol\.?|volume|tomo|parte)\s*\d+\b", testo, re.I)

    segnali = []
    if isbn_match is True:
        segnali.append(f"ISBN target {isbn_target} presente nel testo")
    elif isbn_match is False:
        segnali.append(f"ISBN diverso dal target (trovati: {isbn_trovati}, target: {isbn_target})")

    if len(desc.strip()) < 35:
        segnali.append("Descrizione molto corta (<35 caratteri)")

    if listing_info.get("prezzo", 0.0) <= 0:
        segnali.append("Prezzo assente o pari a 0")

    ov_titoli, ov_det = _sovrapposizione_titoli(
        str(target_info.get("titolo_target") or ""), str(titolo or "")
    )
    if ov_det and isbn_match is not True and ov_titoli < 0.2:
        segnali.append(
            f"Titolo annuncio poco sovrapponibile al titolo target ({ov_titoli:.0%} parole in comune): verifica che non sia un prodotto diverso"
        )

    for pat, label in PATTERNS_SOSPETTI:
        if re.search(pat, testo, re.I):
            segnali.append(label)

    return {
        "isbn_match": isbn_match,
        "isbn_trovati": isbn_trovati,
        "anni_trovati": anni_trovati,
        "edizioni_trovate": edizioni_trovate,
        "volumi_trovati": volumi_trovati,
        "lunghezza_desc": len(desc.strip()),
        "sovrapposizione_titoli": round(ov_titoli, 3) if ov_det else None,
        "segnali": segnali,
        "riassunto_indizi": " | ".join(segnali) if segnali else "Nessun segnale anomalo rilevato via regex",
    }


def pre_filtra_testo(
    listing_info: dict, analisi: dict, url: str | None = None
) -> dict | None:
    """Scarta a costo zero i casi palesi di copia/PDF/spirale non negati esplicitamente."""
    url_eff = str(url if url is not None else listing_info.get("url", ""))
    if "/offerte-lavoro/" in url_eff.lower():
        return {
            "confidence_score": 5,
            "confidence_level": "REJECTED",
            "is_original": False,
            "is_exact_match": False,
            "reasons": [
                "Pre-filtro automatico: URL in categoria offerte di lavoro, non e' un libro."
            ],
        }

    testo = f"{listing_info.get('titolo_annuncio', '')} {listing_info.get('descrizione_annuncio', '')}"
    # Controlla TUTTI i match: un primo match negato ("no pdf") non deve nascondere
    # un secondo match non negato piu' avanti nel testo.
    for match in REGEX_FOTOCOPIE_PDF.finditer(testo):
        finestra = testo[max(0, match.start() - 35) : min(len(testo), match.end() + 35)]
        if REGEX_NEGAZIONE_COPIA.search(finestra):
            continue
        return {
            "confidence_score": 5,
            "confidence_level": "REJECTED",
            "is_original": False,
            "is_exact_match": False,
            "reasons": [
                f"Pre-filtro automatico: rilevato '{match.group(0)}' senza negazione esplicita."
            ],
        }
    return None


# ==============================================================================
# 5. VALUTAZIONE BATCH CON GEMINI
# ==============================================================================
def normalizza_valutazione(ev: dict, analisi: dict) -> dict:
    score = max(0, min(100, int(ev.get("confidence_score", 0))))
    is_original = bool(ev.get("is_original", False))
    is_exact_match = bool(ev.get("is_exact_match", False))
    reasons = list(ev.get("reasons") or ["Nessuna motivazione fornita."])

    # Coerenza minima con i segnali testuali estratti dal codice
    if analisi.get("isbn_match") is False and is_exact_match:
        is_exact_match = False
        score = min(score, 30)
        reasons.append("Coerenza codice: ISBN nel testo non corrisponde al target.")

    if not is_exact_match:
        score = min(score, 34)

    if not is_original:
        score = min(score, 20)
        level = "REJECTED"
    elif score >= 82 and is_exact_match:
        level = "VERIFIED"
    elif score >= SOGLIA_AFFIDABILITA and is_exact_match:
        level = "ACCEPTABLE"
    elif score >= 35:
        level = "SUSPICIOUS"
    else:
        level = "REJECTED"

    return {
        "confidence_score": score,
        "confidence_level": level,
        "is_original": is_original,
        "is_exact_match": is_exact_match,
        "reasons": reasons,
    }


def _eval_errore_llm(messaggio: str) -> dict:
    return {
        "confidence_score": 0,
        "confidence_level": "ERRORE_VALUTAZIONE",
        "is_original": None,
        "is_exact_match": None,
        "reasons": [f"Valutazione LLM non completata: {messaggio}"],
        "errore_valutazione": True,
    }


def valuta_batch_con_llm(
    api_key: str, batch_items: list[tuple[dict, dict, dict]]
) -> list[dict]:
    blocchi = []
    for idx, (target_info, listing_info, analisi) in enumerate(batch_items):
        desc = listing_info["descrizione_annuncio"][:MAX_DESC_CHARS]
        blocco = (
            f"=== ITEM item_id={idx} ===\n"
            f"TARGET: ISBN/EAN={target_info.get('isbn_target', 'N/D')} | "
            f"Titolo={target_info.get('titolo_target', 'N/D')}\n"
            f"ANNUNCIO: Titolo={listing_info['titolo_annuncio']} | "
            f"Prezzo={listing_info['prezzo']} EUR\n"
            f"DETTAGLI EXTRA: {listing_info.get('dettagli_extra', 'N/D')}\n"
            f"PARAMETRI ESTRATTI: ISBN_match={analisi['isbn_match']} | "
            f"Anni={analisi['anni_trovati']} | Edizioni={analisi['edizioni_trovate']} | "
            f"Volumi={analisi['volumi_trovati']} | Segnali={analisi['riassunto_indizi']}\n"
            f"DESCRIZIONE: {desc}\n"
        )
        blocchi.append(blocco)

    prompt_utente = (
        f"Valuta questi {len(batch_items)} annunci (item_id da 0 a {len(batch_items) - 1}):\n\n"
        + "\n".join(blocchi)
    )
    modelli = [GEMINI_MODEL]
    if GEMINI_FALLBACK_MODEL and GEMINI_FALLBACK_MODEL not in modelli:
        modelli.append(GEMINI_FALLBACK_MODEL)
    ultimo_errore = "errore sconosciuto"

    for model_index, modello in enumerate(modelli):
        tentativi_modello = MAX_RETRIES if model_index == 0 else 2
        if model_index:
            print(f"  [!] Passo al modello Gemini fallback: {modello}")

        for tentativo in range(1, tentativi_modello + 1):
            try:
                risultato = chiama_gemini_api(api_key, prompt_utente, modello)
                mappa = {}
                for ev in risultato.get("evaluations", []):
                    if not isinstance(ev, dict) or "item_id" not in ev:
                        continue
                    try:
                        item_id_int = int(ev["item_id"])
                    except (TypeError, ValueError):
                        continue
                    mappa[item_id_int] = ev
                if not mappa:
                    raise RuntimeError("risposta Gemini priva di evaluations")

                out = []
                for idx, (_, _, analisi) in enumerate(batch_items):
                    if idx in mappa:
                        valutazione = normalizza_valutazione(mappa[idx], analisi)
                        valutazione["modello_llm"] = modello
                        out.append(valutazione)
                    else:
                        out.append(
                            _eval_errore_llm(
                                f"elemento {idx} assente nella risposta batch di {modello}"
                            )
                        )
                return out
            except Exception as exc:
                # Le eccezioni requests possono contenere l'URL con la chiave.
                msg = str(exc).replace(api_key, "***")
                ultimo_errore = f"{modello}: {msg}"
                non_ripetibile = any(
                    code in msg
                    for code in ("HTTP 400", "HTTP 401", "HTTP 403", "HTTP 404")
                )
                if non_ripetibile:
                    break  # prova direttamente il modello fallback
                if tentativo < tentativi_modello:
                    attesa = (
                        15 * tentativo
                        if ("429" in msg or "RESOURCE_EXHAUSTED" in msg)
                        else 3 * tentativo
                    )
                    print(
                        f"  [!] Errore API {modello} ({msg[:80]}). "
                        f"Riprovo tra {attesa}s ({tentativo}/{tentativi_modello})"
                    )
                    time.sleep(attesa)

    return [_eval_errore_llm(ultimo_errore) for _ in batch_items]


# ==============================================================================
# 6. ANALISI ECONOMICA (riuso BookRules/BuybackQuote/Listing)
# ==============================================================================
def calcola_economia(target_info: dict, listing_info: dict) -> dict | None:
    """Calcola margini ed esito senza confondere dati mancanti e non convenienza."""
    if not all((BuybackQuote, Listing, BookRules, CostEstimates, decimal_or_none)):
        return None

    momox = decimal_or_none(target_info.get("valutazione_momox"))
    prezzo = decimal_or_none(listing_info.get("prezzo"))
    base = {
        "momox": float(momox) if momox is not None else None,
        "prezzo_annuncio": float(prezzo) if prezzo is not None else None,
        "margine_lordo": None,
        "margine_netto": None,
        "opportunita": None,
        "stato": "NON_DETERMINABILE",
    }
    if momox is None or momox <= 0:
        return {**base, "motivo": "Valutazione Momox assente o pari a 0."}
    if prezzo is None or prezzo <= 0:
        return {**base, "motivo": "Prezzo annuncio assente o pari a 0."}

    identifier = normalize_identifier(str(target_info.get("isbn_target", "")))
    url = str(target_info.get("url", ""))
    if identifier is None:
        return {**base, "motivo": "ISBN/EAN target non valido."}
    if not url.startswith(("http://", "https://")):
        return {**base, "motivo": "URL annuncio non valido."}

    try:
        quote = BuybackQuote(
            provider="momox",
            identifier=identifier,
            price=momox,
            title=str(target_info.get("titolo_target") or "") or None,
        )
        listing = Listing(
            title=str(listing_info.get("titolo_annuncio") or "Annuncio"),
            url=url,
            price=prezzo,
            identifier=identifier,
            marketplace=str(
                listing_info.get("marketplace")
                or _marketplace_from_url(url)
                or "Sconosciuto"
            ),
        )
        stime = CostEstimates.from_values(
            inbound_shipping=0,
            outbound_shipping=OUTBOUND_SHIPPING,
            marketplace_fee_percent=MARKETPLACE_FEE_PERCENT,
            packaging=PACKAGING,
        )
        regole = BookRules(min_gross_margin=MIN_GROSS_MARGIN, estimates=stime)
        opportunita = regole.evaluate(quote, listing)
        lordo = momox - prezzo
        fee = momox * MARKETPLACE_FEE_PERCENT / Decimal("100")
        netto = (
            lordo
            - stime.inbound_shipping
            - stime.outbound_shipping
            - stime.packaging
            - fee
        )
        if opportunita is not None:
            netto = opportunita.net_margin

        economia = {
            **base,
            "margine_lordo": float(lordo),
            "margine_netto": float(netto),
            "soglia_margine_lordo": float(MIN_GROSS_MARGIN),
        }
        if lordo <= MIN_GROSS_MARGIN:
            return {
                **economia,
                "stato": "NON_CONVENIENTE",
                "opportunita": False,
                "motivo": (
                    f"Margine lordo {lordo:.2f} EUR non superiore alla soglia "
                    f"{MIN_GROSS_MARGIN:.2f} EUR."
                ),
            }
        if netto <= 0:
            return {
                **economia,
                "stato": "NON_CONVENIENTE",
                "opportunita": False,
                "motivo": f"Margine netto stimato {netto:.2f} EUR non positivo.",
            }
        return {
            **economia,
            "stato": "CONVENIENTE",
            "opportunita": True,
            "motivo": (
                f"Margine lordo {lordo:.2f} EUR e margine netto stimato "
                f"{netto:.2f} EUR superiori alle soglie."
            ),
        }
    except (ValueError, InvalidOperation):
        return {**base, "motivo": "Dati economici non validi."}


def arricchisci_economia(record: dict, target_info: dict, listing_info: dict) -> None:
    """Calcola margini e collega ``conveniente`` alla reale idoneita' del prodotto.

    Un margine teorico positivo tra prezzo annuncio e valutazione Momox NON e' una
    opportunita' se l'annuncio e' scartato, non corrisponde al libro target (ISBN
    diverso / is_exact_match=False), non e' originale o non e' affidabile.
    Aggiorna inoltre il valore Momox usando quello corrente dell'input.
    """
    target_out = record.get("target")
    if isinstance(target_out, dict) and "valutazione_momox" in target_info:
        target_out["valutazione_momox"] = target_info.get("valutazione_momox")

    economia = calcola_economia(target_info, listing_info)
    if economia is None:
        record["conveniente"] = None
        return

    stato_prezzo = economia["stato"]
    economia["stato_prezzo"] = stato_prezzo
    motivo_prezzo = economia.get("motivo", "")
    record["economia"] = economia

    if stato_prezzo == "NON_CONVENIENTE":
        economia["opportunita"] = False
        record["conveniente"] = False
        return
    if stato_prezzo != "CONVENIENTE":
        record["conveniente"] = None
        return

    analisi = record.get("analisi_testuale") or {}
    evaluation = record.get("evaluation") or {}
    isbn_match = analisi.get("isbn_match")
    is_original = evaluation.get("is_original")
    is_exact_match = evaluation.get("is_exact_match")
    level = evaluation.get("confidence_level")

    blocchi: list[str] = []
    if isbn_match is False:
        blocchi.append("ISBN presente nell'annuncio diverso dal target")
    if is_original is False:
        blocchi.append("articolo segnalato come non originale/copia")
    if is_exact_match is False:
        blocchi.append("prodotto non corrispondente al target (is_exact_match=False)")

    # Solo vecchi concorsi non valutati (MANUAL_REVIEW senza score) restano manuali;
    # i concorsi valutati con score seguono la stessa regola di affidabilita' degli altri.
    if record.get("categoria") == "CONCORSO" and level == "MANUAL_REVIEW":
        if blocchi:
            economia["stato"] = "NON_IDONEO_PRODOTTO"
            economia["opportunita"] = False
            economia["motivo"] = (
                f"{motivo_prezzo} Non considerato occasione: {'; '.join(blocchi)}."
            )
            record["conveniente"] = False
        else:
            economia["stato"] = "DA_VERIFICARE_MATCH"
            economia["opportunita"] = None
            economia["motivo"] = (
                f"Margine teorico positivo da verificare manualmente (ISBN/prodotto non ancora confermati): {motivo_prezzo}"
            )
            record["conveniente"] = None
        return

    if level in {"ERRORE_VALUTAZIONE", "ERRORE_SCRAPING", "LLM_DISABILITATO"}:
        economia["motivo"] = f"{motivo_prezzo} Valutazione non completata ({level})."
        record["conveniente"] = None
        return
    if record.get("affidabile") is not True and not blocchi:
        blocchi.append(
            f"annuncio non affidabile (livello {level or 'N/D'}, sotto soglia o non verificato)"
        )

    if blocchi:
        economia["stato"] = "NON_IDONEO_PRODOTTO"
        economia["opportunita"] = False
        economia["motivo"] = (
            f"{motivo_prezzo} Margine non realizzabile: {'; '.join(blocchi)}."
        )
        record["conveniente"] = False
    else:
        economia["stato"] = "CONVENIENTE"
        economia["opportunita"] = True
        record["conveniente"] = True


# ==============================================================================
# 7. CACHE, RECORD FINALE E REPORT
# ==============================================================================
def calcola_cache_key(item: dict) -> str:
    payload = json.dumps(
        {
            "url": item.get("url", ""),
            "isbn_target": item.get("isbn_target", ""),
            "titolo_target": item.get("titolo_target", ""),
            "titolo_annuncio": item.get("titolo_annuncio") or item.get("titolo") or item.get("title") or "",
            "descrizione_annuncio": item.get("descrizione_annuncio") or item.get("descrizione") or item.get("description") or "",
            "prezzo": item.get("prezzo", item.get("price", "")),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def carica_cache(cache_path: Path) -> dict:
    """Carica la cache scartando gli errori di scraping (da ritentare) e i formati legacy."""
    cache = {}
    if not cache_path.exists():
        return cache
    with open(cache_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = rec.get("cache_key") or rec.get("target", {}).get("url")
            if not key:
                continue
            listing = rec.get("listing", {})
            evaluation = rec.get("evaluation", {})
            if rec.get("errore_scraping") or listing.get("errore_scraping"):
                continue  # vecchi errori: ritenta
            if listing.get("fetch_status") in FETCH_RETRYABLE_STATUSES:
                continue
            if (
                rec.get("errore_valutazione")
                or evaluation.get("errore_valutazione")
                or evaluation.get("errore_scraping")
            ):
                continue
            reasons = " ".join(str(r) for r in evaluation.get("reasons", []))
            if (
                "Errore API Gemini" in reasons
                or "Valutazione LLM non completata" in reasons
                or "Errore nel recupero dei dati dell'annuncio" in reasons
            ):
                continue  # elimina anche i falsi REJECTED delle vecchie esecuzioni
            if evaluation.get("confidence_level") in {
                "LLM_DISABILITATO",
                "ERRORE_VALUTAZIONE",
                "ERRORE_SCRAPING",
            }:
                continue
            if rec.get("categoria") not in ("STANDARD", "CONCORSO"):
                continue  # formato legacy: ricalcola
            cache[key] = rec
    return cache


def record_cacheable(rec: dict) -> bool:
    """Solo esiti realmente completi (o NON_FOUND definitivo) sono persistibili.

    Gli errori di scraping ritentabili, le valutazioni LLM incomplete e le
    esecuzioni con ``--no-llm`` non devono diventare record definitivi.
    ``NOT_FOUND`` è invece un esito definitivo: l'annuncio non esiste più e
    non ha senso ritentarlo a ogni avvio.
    """
    listing = rec.get("listing", {})
    evaluation = rec.get("evaluation", {})
    if rec.get("errore_scraping") or listing.get("errore_scraping"):
        return False
    if listing.get("fetch_status") in FETCH_RETRYABLE_STATUSES:
        return False
    if (
        rec.get("errore_valutazione")
        or evaluation.get("errore_valutazione")
        or evaluation.get("errore_scraping")
    ):
        return False
    if evaluation.get("confidence_level") in {
        "ERRORE_VALUTAZIONE",
        "ERRORE_SCRAPING",
        "LLM_DISABILITATO",
        FETCH_BLOCKED,
        FETCH_TRANSIENT,
    }:
        return False
    reasons = " ".join(str(r) for r in evaluation.get("reasons", []))
    return not any(
        marker in reasons
        for marker in (
            "Valutazione LLM non completata",
            "Errore API Gemini",
            "Errore nel recupero dei dati dell'annuncio",
        )
    )


def costruisci_record_concorso(
    cache_key: str,
    target_info: dict,
    listing_info: dict,
    analisi: dict,
    eval_res: dict | None = None,
) -> dict:
    if eval_res is not None:
        return costruisci_record_standard(
            cache_key, target_info, listing_info, analisi, eval_res, categoria="CONCORSO"
        )
    # Fallback legacy per chiamanti che non passano una valutazione (MANUAL_REVIEW).
    return {
        "cache_key": cache_key,
        "filter_version": FILTER_LOGIC_VERSION,
        "categoria": "CONCORSO",
        "revisione_manuale_richiesta": True,
        "affidabile": None,
        "esito": "MANUAL_REVIEW",
        "target": target_info,
        "listing": listing_info,
        "analisi_testuale": analisi,
        "evaluation": {
            "confidence_score": None,
            "confidence_level": "MANUAL_REVIEW",
            "is_original": None,
            "is_exact_match": None,
            "reasons": [
                "Record concorso legacy non valutato (viene rivalutato al prossimo run)."
            ],
        },
    }


def costruisci_record_standard(
    cache_key: str,
    target_info: dict,
    listing_info: dict,
    analisi: dict,
    eval_res: dict,
    categoria: str = "STANDARD",
) -> dict:
    score = eval_res.get("confidence_score")
    affidabile = (
        isinstance(score, (int, float))
        and score >= SOGLIA_AFFIDABILITA
        and eval_res.get("is_original") is True
        and eval_res.get("is_exact_match") is True
    )
    return {
        "cache_key": cache_key,
        "filter_version": FILTER_LOGIC_VERSION,
        "categoria": categoria,
        "revisione_manuale_richiesta": (
            categoria == "CONCORSO" and eval_res.get("confidence_level") == "MANUAL_REVIEW"
        ),
        "affidabile": affidabile,
        "esito": eval_res.get("confidence_level"),
        "target": target_info,
        "listing": listing_info,
        "analisi_testuale": analisi,
        "evaluation": eval_res,
    }


def _listing_riusabile(listing: dict) -> bool:
    """True se il record di cache contiene gia' testo reale dell'annuncio scaricato."""
    if not listing or listing.get("errore_scraping") or listing.get("scraping_saltato"):
        return False
    fetch_status = listing.get("fetch_status")
    if fetch_status in FETCH_RETRYABLE_STATUSES or fetch_status in {
        FETCH_NOT_FOUND,
        "SKIPPED_CONCORSO",
    }:
        return False
    titolo = str(listing.get("titolo_annuncio") or "")
    return bool(titolo) and titolo not in {"ERRORE SCRAPING", "ANNUNCIO NON DISPONIBILE"}


def _cached_da_rivalutare(cached: dict, item: dict) -> str | None:
    """Decide se un record di cache va riusato o rivalutato con la logica corrente.

    Restituisce ``None`` (riuso cosi'), ``"testo"`` (rivaluta pre-filtro/LLM riusando
    il testo gia' scaricato, SENZA nuovo scraping) oppure ``"scarica"`` (serve nuovo
    scraping perche' il vecchio record aveva saltato lo scraping per errore).
    I record con ``filter_version`` aggiornata non vengono rivalutati a oltranza.
    """
    if cached.get("filter_version") == FILTER_LOGIC_VERSION:
        return None

    listing = cached.get("listing") or {}
    categoria = cached.get("categoria")

    if categoria == "CONCORSO":
        # v3: anche i concorsi vanno valutati per affidabilita' con score.
        # Senza testo reale scaricato servono una pagina e uno scraping; con testo
        # gia' presente basta rivalutare con pre-filtro/LLM senza riscaricare.
        if not _listing_riusabile(listing):
            return "scarica"
        return "testo"

    if categoria == "STANDARD" and _listing_riusabile(listing):
        analisi = cached.get("analisi_testuale") or analizza_parametri_testuali(item, listing)
        url = str(item.get("url") or "")
        pre_nuovo = pre_filtra_testo(listing, analisi, url=url)
        reasons = (cached.get("evaluation") or {}).get("reasons") or []
        vecchio_prefiltro = bool(reasons) and str(reasons[0]).startswith(
            "Pre-filtro automatico:"
        )
        if vecchio_prefiltro and pre_nuovo is None:
            # Prima scartato dal vecchio regex (es. "stampato" da solo): ora passa -> LLM.
            return "testo"
        if cached.get("affidabile") is True:
            if pre_nuovo is not None:
                return "testo"
            isbn_m = analisi.get("isbn_match")
            ov, ok = _sovrapposizione_titoli(
                str(item.get("titolo_target") or ""),
                str(listing.get("titolo_annuncio") or ""),
            )
            if isbn_m is False or (ok and ov < 0.2 and isbn_m is not True):
                # Vecchi "AFFIDABILI" con titolo completamente diverso (es. smartwatch per target ECG).
                return "testo"

    return None


def _isbn_label(record: dict) -> str:
    """Riga ISBN automatica: target collegato all'annuncio + ISBN trovati nel testo."""
    target = record.get("target", {})
    analisi = record.get("analisi_testuale", {})
    trovati = analisi.get("isbn_trovati") or []
    trovati_label = (
        ", ".join(f"`{value}`" for value in trovati) if trovati else "nessuno nel testo"
    )
    match = analisi.get("isbn_match")
    match_label = "N/D" if match is None else str(match)
    isbn_target = target.get("isbn_target") or "N/D"
    return (
        f"- **ISBN target:** `{isbn_target}` | "
        f"**ISBN nell'annuncio:** {trovati_label} | **ISBN match:** `{match_label}`"
    )


def _momox_label(record: dict) -> str:
    """Valore Momox dell'ISBN target, ricavato automaticamente dal record.

    Preferisce ``economia.momox`` (calcolato dall'algoritmo); in fallback usa
    ``target.valutazione_momox`` presente nei record storici/cache.
    """
    valore = (record.get("economia") or {}).get("momox")
    if valore is None:
        valore = record.get("target", {}).get("valutazione_momox")
    if valore in (None, ""):
        return "N/D"
    try:
        return f"{float(valore):.2f} EUR"
    except (TypeError, ValueError):
        return str(valore)


def _is_lock_error(exc: OSError) -> bool:
    """True per lock temporanei Windows (Accesso negato / condivisione violata)."""
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32, 33)


def _replace_con_retry(tmp_path: Path, dst_path: Path, max_attesa: float = 20.0) -> None:
    """``os.replace`` robusto su Windows contro lock temporanei di AV/editor."""
    inizio = time.monotonic()
    attesa = 0.25
    tentativo = 0
    while True:
        tentativo += 1
        try:
            os.replace(tmp_path, dst_path)
            return
        except OSError as exc:
            if not _is_lock_error(exc):
                raise
            # Se il file destinazione fosse segnato sola lettura, sblocca l'attributo.
            if dst_path.exists() and not os.access(dst_path, os.W_OK):
                try:
                    dst_path.chmod(0o666)
                except OSError:
                    pass
            trascorso = time.monotonic() - inizio
            if trascorso >= max_attesa:
                raise
            time.sleep(min(attesa, max(0.05, max_attesa - trascorso)))
            attesa = min(attesa * 1.6, 2.0)


def _scrivi_atomico(path: Path, scrivi_fn, *, max_attesa: float = 20.0) -> None:
    """Scrive su un file temporaneo UNICO e poi lo sostituisce con retry Windows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            scrivi_fn(fp)
            fp.flush()
        _replace_con_retry(tmp_path, path, max_attesa=max_attesa)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def scrivi_json_atomico(path: Path, data) -> None:
    _scrivi_atomico(
        path, lambda fp: json.dump(data, fp, ensure_ascii=False, indent=2)
    )


def scrivi_testo_atomico(path: Path, text: str) -> None:
    _scrivi_atomico(path, lambda fp: fp.write(text))


def _chiave_ordinamento_affidabilita(r: dict) -> tuple:
    """Ordine di affidabilita' unico per score puro decrescente (concorsi mescolati).

    0. Tutti i record con score numerico, per score decrescente (a parita' score:
       prima affidabile=True, poi conveniente=True, poi ISBN coincidente)
    1. Eventuali record senza score (vecchi MANUAL_REVIEW non ancora rivalutati)
    2. Errori / non disponibili in fondo
    """
    listing = r.get("listing", {})
    evaluation = r.get("evaluation", {})
    level = str(evaluation.get("confidence_level") or r.get("esito") or "")
    fetch_status = listing.get("fetch_status")
    score = evaluation.get("confidence_score")
    has_score = isinstance(score, (int, float))
    score_num = float(score) if has_score else -1.0

    is_error_or_nf = (
        listing.get("errore_scraping")
        or fetch_status in FETCH_RETRYABLE_STATUSES
        or fetch_status == FETCH_NOT_FOUND
        or level in {"ERRORE_VALUTAZIONE", "ERRORE_SCRAPING", "LLM_DISABILITATO", "ANNUNCIO_NON_DISPONIBILE"}
    )

    if is_error_or_nf:
        tier = 2
    elif not has_score:
        tier = 1
    else:
        tier = 0

    isbn_m = (r.get("analisi_testuale") or {}).get("isbn_match")
    isbn_rank = 0 if isbn_m is True else (1 if isbn_m is None else 2)
    aff_rank = 0 if r.get("affidabile") is True else 1
    conv_rank = 0 if r.get("conveniente") is True else 1
    titolo_target = str(r.get("target", {}).get("titolo_target") or "")
    # Tutti i record con score ordinati per puro punteggio decrescente, mescolati
    # tra concorsi e standard; a parita' di score prima affidabile=True.
    return (tier, -score_num, aff_rank, conv_rank, isbn_rank, titolo_target)


def _badge_per_record(item: dict) -> tuple[str, str]:
    l = item.get("listing", {})
    ev = item.get("evaluation", {})
    score = ev.get("confidence_score")
    score_label = f"{score}/100" if isinstance(score, (int, float)) else "N/D"
    fetch_status = l.get("fetch_status") or "LEGACY"
    eval_level = ev.get("confidence_level") or item.get("esito") or "N/D"

    if (
        l.get("errore_scraping")
        or fetch_status in FETCH_RETRYABLE_STATUSES
        or eval_level == "ERRORE_SCRAPING"
    ):
        badge = f"ERRORE SCRAPING {fetch_status}"
    elif fetch_status == FETCH_NOT_FOUND or eval_level == "ANNUNCIO_NON_DISPONIBILE":
        badge = "NON DISPONIBILE"
    elif eval_level in {"ERRORE_VALUTAZIONE", "LLM_DISABILITATO"}:
        badge = eval_level.replace("_", " ")
    elif item.get("categoria") == "CONCORSO" and eval_level != "MANUAL_REVIEW":
        badge = ("AFFIDABILE" if item.get("affidabile") is True else "SCARTATO") + " (CONCORSO)"
    elif item.get("categoria") == "CONCORSO" or eval_level == "MANUAL_REVIEW":
        badge = "CONCORSO - REVISIONE MANUALE"
    else:
        badge = "AFFIDABILE" if item.get("affidabile") is True else "SCARTATO"
    return badge, score_label


def _write_card(f, idx: int, item: dict) -> None:
    t = item.get("target", {})
    l = item.get("listing", {})
    ev = item.get("evaluation", {})
    a = item.get("analisi_testuale", {})
    econ = item.get("economia") or {}
    badge, score_label = _badge_per_record(item)
    fetch_status = l.get("fetch_status") or "LEGACY"
    eval_level = ev.get("confidence_level") or item.get("esito") or "N/D"

    f.write(f"### {idx}. {l.get('titolo_annuncio', 'N/D')} [{badge} - {score_label}]\n")
    f.write(f"- **URL:** {t.get('url', 'N/D')}\n")
    f.write(f"- **Prezzo:** {l.get('prezzo', 'N/D')} EUR | **Momox:** {_momox_label(item)} | **Livello:** `{eval_level}` | **Fetch:** `{fetch_status}`\n")
    f.write(f"- **Target:** `{t.get('isbn_target', 'N/D')}` ({t.get('titolo_target', 'N/D')})\n")
    f.write(f"{_isbn_label(item)}\n")
    if econ:
        f.write(f"- **Economia:** `{econ.get('stato', 'N/D')}` — {econ.get('motivo', '')}\n")
    if eval_level != "MANUAL_REVIEW":
        f.write(f"- **Originale:** `{ev.get('is_original')}` | **Match Esatto:** `{ev.get('is_exact_match')}`\n")
    f.write(f"- **Parametri testo:** {a.get('riassunto_indizi', 'N/D')}\n")
    for reason in ev.get("reasons", []):
        f.write(f"- {reason}\n")
    f.write("\n")


def genera_report(
    risultati: list,
    output_md: Path = OUTPUT_MD,
    concorso_json: Path = CONCORSO_JSON,
    concorso_md: Path | None = None,
):
    concorso_md_path = (
        Path(concorso_md)
        if concorso_md is not None
        else Path(output_md).with_name("libri_concorso.md")
    )
    concorsi = sorted(
        (r for r in risultati if r.get("categoria") == "CONCORSO"),
        key=_chiave_ordinamento_affidabilita,
    )
    standard = [r for r in risultati if r.get("categoria") != "CONCORSO"]
    affidabili_count = sum(1 for r in standard if r.get("affidabile") is True)
    affidabili_totali = sum(1 for r in risultati if r.get("affidabile") is True)
    concorsi_affidabili = sum(
        1 for r in concorsi if r.get("affidabile") is True
    )
    opportunita_confermate_totali = sum(
        1
        for r in risultati
        if r.get("affidabile") is True and r.get("conveniente") is True
    )
    fetch_counts: Counter[str] = Counter(
        str(r.get("listing", {}).get("fetch_status") or "LEGACY")
        for r in risultati
    )
    eval_counts: Counter[str] = Counter(
        str(
            r.get("evaluation", {}).get("confidence_level")
            or r.get("esito")
            or "N/D"
        )
        for r in risultati
    )
    econ_counts: Counter[str] = Counter(
        str((r.get("economia") or {}).get("stato") or "N/D") for r in risultati
    )
    errori_count = sum(
        1
        for r in risultati
        if r.get("listing", {}).get("errore_scraping")
        or r.get("listing", {}).get("fetch_status") in FETCH_RETRYABLE_STATUSES
        or r.get("evaluation", {}).get("confidence_level")
        in {"ERRORE_SCRAPING", "ERRORE_VALUTAZIONE", "LLM_DISABILITATO"}
    )
    operational_metrics = fetch_metrics_snapshot()

    ordinati_per_affidabilita = sorted(risultati, key=_chiave_ordinamento_affidabilita)

    def _fmt_counts(counter: Counter[str]) -> str:
        return (
            ", ".join(f"{key}={value}" for key, value in sorted(counter.items()))
            or "nessuno"
        )

    scrivi_json_atomico(concorso_json, concorsi)

    def _write_concorso_md(f):
        f.write("# Solo Libri Concorsi (Valutati per Affidabilità)\n\n")
        f.write(f"- **Totale CONCORSO:** `{len(concorsi)}`\n")
        f.write(f"- **CONCORSO affidabili (`score >= {SOGLIA_AFFIDABILITA}`):** `{sum(1 for r in concorsi if r.get('affidabile') is True)}`\n")
        f.write("- **Nota:** anche i concorsi sono valutati per affidabilità (pre-filtro + LLM, score, originalità e match) e qui sono ordinati per score decrescente.\n\n")
        for idx, item in enumerate(concorsi, 1):
            _write_card(f, idx, item)

    _scrivi_atomico(concorso_md_path, _write_concorso_md)

    def _write_md(f):
        f.write("# Report Affidabilità Annunci (Concorsi Inclusi)\n\n")
        f.write(f"- **Totale annunci analizzati:** `{len(risultati)}`\n")
        f.write(f"- **Categoria CONCORSO (tag per file separato, valutati anche per affidabilità):** `{len(concorsi)}`\n")
        f.write(f"- **AFFIDABILI TOTALI (inclusi concorsi, `score >= {SOGLIA_AFFIDABILITA}`):** `{affidabili_totali}` (di cui CONCORSO: `{concorsi_affidabili}`; Standard: `{affidabili_count}`)\n")
        f.write(f"- **OPPORTUNITA' CONFERMATE TOTALI (affidabili E convenienti, inclusi concorsi):** `{opportunita_confermate_totali}`\n")
        f.write(f"- **Standard NON AFFIDABILI / SCARTATI:** `{len(standard) - affidabili_count}`\n")
        f.write(f"- **Errori da ritentare:** `{errori_count}`\n")
        f.write(f"- **Stati fetch:** `{_fmt_counts(fetch_counts)}`\n")
        f.write(f"- **Livelli valutazione:** `{_fmt_counts(eval_counts)}`\n")
        f.write(f"- **Esiti economia:** `{_fmt_counts(econ_counts)}`\n")
        f.write("- **Ordine elenco:** affidabilità decrescente unica (concorsi valutati mescolati per score: AFFIDABILI -> SUSPICIOUS / SCARTATI -> errori / non disponibili); i concorsi hanno tag `(CONCORSO)`\n")
        f.write(f"- **Solo concorsi in file separati:** `{concorso_md_path.name}` (Markdown) e `{Path(concorso_json).name}` (JSON)\n")
        f.write("- **Valore Momox per ISBN:** automatico da `economia.momox`/`target.valutazione_momox`, affiancato al prezzo di ogni annuncio\n")
        f.write("- **ISBN collegato:** automatico per ogni scheda (`isbn_target` della riga input + ISBN trovati nel testo dell'annuncio)\n")
        f.write(f"- **Metriche operative:** `{_fmt_counts(Counter(operational_metrics))}`\n\n")

        f.write("## Elenco Unico Ordinato per Affidabilità (CONCORSO Inclusi)\n\n")
        for idx, item in enumerate(ordinati_per_affidabilita, 1):
            _write_card(f, idx, item)

    _scrivi_atomico(output_md, _write_md)
    print(f"File concorsi salvati in: {concorso_json} e {concorso_md_path}", flush=True)
    print(f"Report Markdown salvato in: {output_md}", flush=True)


# ==============================================================================
# 8. MAIN PIPELINE
# ==============================================================================
def _eval_scraping_fallito(dati: dict | None = None) -> dict:
    """Valutazione placeholder coerente con ``fetch_status``.

    ``NOT_FOUND`` è definitivo e cacheabile; ``BLOCKED``/``TRANSIENT_ERROR``
    sono ritentabili e ``record_cacheable`` li esclude dalla cache.
    """
    fetch_status = (dati or {}).get("fetch_status") or FETCH_TRANSIENT
    if fetch_status == FETCH_NOT_FOUND:
        return {
            "confidence_score": None,
            "confidence_level": "ANNUNCIO_NON_DISPONIBILE",
            "is_original": None,
            "is_exact_match": None,
            "reasons": ["Annuncio non più disponibile: esito definitivo, non verrà ritentato."],
            "errore_scraping": False,
        }
    return {
        "confidence_score": None,
        "confidence_level": "ERRORE_SCRAPING",
        "is_original": None,
        "is_exact_match": None,
        "reasons": [
            f"Errore nel recupero dei dati dell'annuncio [{fetch_status}] "
            "(verrà ritentato al prossimo avvio)."
        ],
        "errore_scraping": True,
        "errore_valutazione": True,
    }


def _eval_llm_disabilitato() -> dict:
    return {
        "confidence_score": None,
        "confidence_level": "LLM_DISABILITATO",
        "is_original": None,
        "is_exact_match": None,
        "reasons": ["Valutazione LLM saltata (--no-llm): risultato non salvato in cache."],
        "errore_valutazione": True,
    }


def _archivia_per_restart(path: Path) -> Path | None:
    """Sposta un file di output/cache in un backup datato (modalità --from-zero)."""
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.stem}.bak-fromzero-{stamp}{path.suffix}")
    path.replace(backup)
    return backup


def _ordina_risultati(records: list[dict]) -> list[dict]:
    """Ordine unico per snapshot realtime e output finale."""
    return sorted(
        records,
        key=lambda x: (
            1 if x.get("categoria") == "CONCORSO" else 0,
            1 if x.get("affidabile") is True else 0,
            x.get("evaluation", {}).get("confidence_score") or -1,
        ),
        reverse=True,
    )


def main():
    parser = argparse.ArgumentParser(description="Filtra e valuta annunci Subito/Vinted.")
    parser.add_argument("--limit", type=int, default=None, help="Elabora solo i primi N annunci (test).")
    parser.add_argument("--no-llm", action="store_true", help="Salta Gemini: verifica solo scraping e pre-filtro.")
    modalita = parser.add_mutually_exclusive_group()
    modalita.add_argument(
        "--resume",
        action="store_true",
        help="Riprende dalla cache/progresso esistente (comportamento predefinito).",
    )
    modalita.add_argument(
        "--from-zero",
        action="store_true",
        help="Archivia cache, progressi e output precedenti e ricomincia da zero.",
    )
    args = parser.parse_args()
    reset_scraping_state()

    if not INPUT_JSON.exists():
        raise FileNotFoundError(f"File '{INPUT_JSON}' non trovato.")

    with open(INPUT_JSON, "r", encoding="utf-8") as f:
        annunci = json.load(f)
    if args.limit:
        annunci = annunci[: args.limit]

    api_key = None if args.no_llm else carica_api_key()

    if args.from_zero:
        for path in (CACHE_FILE, PROGRESS_JSONL, OUTPUT_JSON, OUTPUT_MD, CONCORSO_JSON, CONCORSO_MD):
            backup = _archivia_per_restart(path)
            if backup is not None:
                print(f"Modalità --from-zero: archiviato {path.name} -> {backup.name}")
        cache: dict[str, dict] = {}
    else:
        # --resume (o nessun flag): riuso la cache valida già salvata in precedenza.
        cache = carica_cache(CACHE_FILE)
    risultati_totali: list[dict] = []
    da_elaborare: list[tuple[str, dict]] = []  # da scaricare via rete
    da_rivalutare_testo: list[tuple[str, dict, dict]] = []  # testo gia' in cache, no re-scrape
    visti: set[str] = set()

    for item in annunci:
        ck = calcola_cache_key(item)
        if ck in visti:
            continue
        visti.add(ck)
        cached = cache.get(ck)
        if cached is None:
            da_elaborare.append((ck, item))
            continue

        modo = _cached_da_rivalutare(cached, item)
        if modo is None:
            # Ricomputa economia/conveniente con regole correnti e Momox fresco.
            arricchisci_economia(cached, item, cached.get("listing") or {})
            risultati_totali.append(cached)
        elif modo == "scarica":
            da_elaborare.append((ck, item))
        else:  # "testo"
            dati = dict(cached.get("listing") or {})
            dati.pop("scraping_saltato", None)
            dati["dettagli_extra"] = estrai_dettagli_extra(item)
            da_rivalutare_testo.append((ck, item, dati))

    # Nessuno skip pre-scraping: anche i concorsi vengono scaricati e valutati per
    # affidabilita'; la categoria CONCORSO resta solo un tag per il file separato.
    standard = list(da_elaborare)
    totale_previsto = len(visti)
    nuovi_da_fare = len(da_elaborare) + len(da_rivalutare_testo)

    print(
        f"Modello: {GEMINI_MODEL} (fallback: {GEMINI_FALLBACK_MODEL}) | Batch: {BATCH_SIZE} | RPM: {RPM_LIMIT} | "
        f"Worker scraping: {SCRAPING_WORKERS} | LLM: {'OFF' if args.no_llm else 'ON'} | "
        f"Modalità: {'from-zero' if args.from_zero else 'resume'}\n"
        f"Totale input unici: {totale_previsto} | Cache valida riusata subito: {len(risultati_totali)} | "
        f"Nuovi da elaborare: {nuovi_da_fare} -> da scaricare da web (tutti valutati): {len(standard)}, "
        f"da rivalutare su testo gia' in cache (zero scraping): {len(da_rivalutare_testo)}",
        flush=True,
    )

    elaborati_count = len(risultati_totali)
    interrotto = False
    intervallo_minimo = 60.0 / RPM_LIMIT
    chunk_size = max(BATCH_SIZE * 3, 30)

    with (
        open(CACHE_FILE, "a", encoding="utf-8") as cache_fp,
        open(PROGRESS_JSONL, "a", encoding="utf-8") as progress_fp,
    ):

        def salva(rec: dict, *, cacheable: bool | None = None) -> None:
            """Accoda il record e lo scarica subito su cache (se valida) e progressi.

            Il flush immediato fa sì che un'interruzione improvvisa perda al
            massimo il record in elaborazione, non l'intero batch.
            """
            nonlocal elaborati_count
            rec["filter_version"] = FILTER_LOGIC_VERSION
            risultati_totali.append(rec)
            persistibile = record_cacheable(rec) if cacheable is None else cacheable
            if persistibile:
                cache_fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
                cache_fp.flush()
            progress_fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
            progress_fp.flush()
            elaborati_count += 1

        ultimo_snapshot_ts = [0.0]

        def salva_snapshot(*, report: bool = False, force: bool = False) -> None:
            """Aggiorna snapshot JSON e report senza mai bloccare il run su lock file.

            Su Windows un file aperto in un viewer o scansionato dall'antivirus fa
            fallire ``os.replace``: i dati sono comunque gia' salvi nei .jsonl.
            """
            now = time.monotonic()
            if not force and (now - ultimo_snapshot_ts[0]) < SNAPSHOT_MIN_INTERVAL:
                return
            ultimo_snapshot_ts[0] = now
            ordinati = _ordina_risultati(risultati_totali)
            try:
                scrivi_json_atomico(OUTPUT_JSON, ordinati)
            except OSError as exc:
                print(
                    f"  [!] Snapshot {OUTPUT_JSON.name} non aggiornato ora "
                    f"(file occupato, dati al sicuro in cache): {exc}",
                    flush=True,
                )
            if report:
                try:
                    genera_report(ordinati)
                except OSError as exc:
                    print(
                        f"  [!] Report non aggiornato ora (file occupato): {exc}",
                        flush=True,
                    )

        def esegui_lotto(estratti: list[tuple[str, dict, dict]]) -> None:
            da_llm = []
            for ck, item, dati in estratti:
                analisi = analizza_parametri_testuali(item, dati)
                categoria_item = (
                    "CONCORSO"
                    if (
                        classifica_concorso_preliminare(item)
                        or is_libro_concorso(item, dati, analisi)
                    )
                    else "STANDARD"
                )

                # Scraping non valutabile: errori ritentabili senza cache;
                # NOT_FOUND è definitivo e viene salvato come esito specifico.
                fetch_status = dati.get("fetch_status")
                if (
                    dati.get("errore_scraping")
                    or fetch_status in FETCH_RETRYABLE_STATUSES
                    or fetch_status == FETCH_NOT_FOUND
                ):
                    rec = costruisci_record_standard(
                        ck, item, dati, analisi, _eval_scraping_fallito(dati),
                        categoria=categoria_item,
                    )
                    arricchisci_economia(rec, item, dati)
                    salva(rec)
                    continue

                # Pre-filtro anti-fotocopie/PDF/spirale applicato ANCHE ai concorsi
                pre = pre_filtra_testo(dati, analisi, url=item.get("url", ""))
                if pre is not None:
                    rec = costruisci_record_standard(
                        ck, item, dati, analisi, pre, categoria=categoria_item
                    )
                    arricchisci_economia(rec, item, dati)
                    salva(rec)
                    continue

                if args.no_llm:
                    rec = costruisci_record_standard(
                        ck, item, dati, analisi, _eval_llm_disabilitato(),
                        categoria=categoria_item,
                    )
                    arricchisci_economia(rec, item, dati)
                    salva(rec, cacheable=False)
                    continue

                da_llm.append((ck, item, dati, analisi, categoria_item))

            cache_fp.flush()
            print(f"[{elaborati_count}/{totale_previsto}] completati", flush=True)
            salva_snapshot(report=True)

            # Valutazione batch su Gemini (anche i concorsi vengono valutati con score)
            for b_start in range(0, len(da_llm), BATCH_SIZE):
                t0 = time.time()
                batch = da_llm[b_start : b_start + BATCH_SIZE]
                batch_input = [
                    (item, dati, analisi) for _, item, dati, analisi, _ in batch
                ]
                valutazioni = valuta_batch_con_llm(api_key, batch_input)

                for (ck, item, dati, analisi, categoria_item), ev in zip(batch, valutazioni):
                    rec = costruisci_record_standard(
                        ck, item, dati, analisi, ev, categoria=categoria_item
                    )
                    arricchisci_economia(rec, item, dati)
                    salva(rec)

                cache_fp.flush()
                salva_snapshot()
                print(f"[{elaborati_count}/{totale_previsto}] completati", flush=True)

                trascorso = time.time() - t0
                if trascorso < intervallo_minimo:
                    time.sleep(intervallo_minimo - trascorso)

        try:
            salva_snapshot(report=True, force=True)

            # 1. Rivalutazioni con testo gia' scaricato in cache: ZERO scraping.
            for start in range(0, len(da_rivalutare_testo), chunk_size):
                chunk = da_rivalutare_testo[start : start + chunk_size]
                esegui_lotto(chunk)

            # 2. Tutti gli altri (compresi i concorsi) vengono scaricati e valutati.
            for start in range(0, len(standard), chunk_size):
                chunk = standard[start : start + chunk_size]
                estratti = scarica_annunci(chunk)
                esegui_lotto(estratti)

        except KeyboardInterrupt:
            interrotto = True
            print("\n[!] Interrotto dall'utente (Ctrl+C). Salvo i risultati...")
        finally:
            # Best-effort sempre: anche in caso di errore imprevisto l'output riflette
            # tutti i record processati finora (e i .jsonl sono gia' flushati).
            ordinati_finali = _ordina_risultati(risultati_totali)
            try:
                scrivi_json_atomico(OUTPUT_JSON, ordinati_finali)
            except OSError as exc:
                print(f"[!] Salvataggio finale {OUTPUT_JSON.name} non riuscito: {exc}")
            try:
                genera_report(ordinati_finali)
            except OSError as exc:
                print(f"[!] Salvataggio finale report non riuscito: {exc}")

    if interrotto:
        print("Riavvia lo script per riprendere dalla cache.")
    else:
        print(f"Completato: {len(risultati_totali)}/{totale_previsto} annunci in output.", flush=True)


if __name__ == "__main__":
    main()
