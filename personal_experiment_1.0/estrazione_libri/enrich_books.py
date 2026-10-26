from __future__ import annotations

import argparse
import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

# Carica le variabili d'ambiente (per la chiave API di Google)
load_dotenv()

GOOGLE_BOOKS_URL = "https://www.googleapis.com/books/v1/volumes"
OPEN_LIBRARY_URL = "https://openlibrary.org/search.json"

DEFAULT_INPUT = Path(__file__).with_name("isbn_candidates.txt")
DEFAULT_OUTPUT = Path(__file__).with_name("libri_con_isbn.txt")


def extract_isbns(input_path: Path) -> list[str]:
    """Legge gli ISBN validi e univoci dal file di input."""
    isbns = []
    seen_isbns: set[str] = set()
    with input_path.open(encoding="utf-8") as source:
        for line in source:
            raw_isbn = line.strip()
            if not raw_isbn or raw_isbn.startswith("#"):
                continue
            isbn = _clean_isbn(raw_isbn)
            if not _is_valid_isbn(isbn):
                print(f"[!] ISBN non valido, saltato: {raw_isbn}")
                continue
            if isbn not in seen_isbns:
                isbns.append(isbn)
                seen_isbns.add(isbn)
    return isbns


def _clean_isbn(value: str) -> str:
    return re.sub(r"[^0-9Xx]", "", value).upper()


def _is_valid_isbn(value: str) -> bool:
    isbn = _clean_isbn(value)
    if len(isbn) == 13 and isbn.isdigit():
        checksum = sum(
            int(digit) * (1 if index % 2 == 0 else 3)
            for index, digit in enumerate(isbn[:12])
        ) 
        return (10 - checksum % 10) % 10 == int(isbn[-1])
    if len(isbn) == 10 and re.fullmatch(r"\d{9}[\dX]", isbn):
        checksum = sum(
            (10 - index) * (10 if digit == "X" else int(digit))
            for index, digit in enumerate(isbn)
        )
        return checksum % 11 == 0
    return False


def _get_title_google(isbn: str, session: requests.Session, api_key: str | None, api_state: dict) -> str | None:
    """Tenta di recuperare il titolo da Google Books con Circuit Breaker."""
    # Se l'interruttore è scattato, saltiamo Google Books istantaneamente
    if api_state.get("google_disabled"):
        return None

    params = {"q": f"isbn:{isbn}"}
    if api_key:
        params["key"] = api_key

    max_retries = 5
    
    for attempt in range(max_retries):
        try:
            response = session.get(GOOGLE_BOOKS_URL, params=params, timeout=10)
            
            if response.status_code == 200:
                data = response.json()
                if data.get("totalItems", 0) > 0:
                    title = data["items"][0]["volumeInfo"].get("title")
                    if title and isinstance(title, str) and title.strip():
                        return title.strip()
                return None

            if response.status_code in (500, 502, 503, 504):
                ritardo = 2 ** attempt
                print(f"    [Debug] Google 503/50x. Tentativo {attempt + 1}/{max_retries}. Attesa {ritardo}s...")
                time.sleep(ritardo)
                
                # Se fallisce l'ultimo tentativo, disabilitiamo l'API
                if attempt == max_retries - 1:
                    print("    [!] Google Books inaccessibile (5 errori 50x di fila). Circuit Breaker: OFF.")
                    api_state["google_disabled"] = True
                continue
                
            # Errori client (400, 403, 404, 429) escono dal ciclo senza ritentare
            print(f"    [Debug GoogleBooks] HTTP {response.status_code} per ISBN {isbn}")
            
            # Se è un 429 (Rate Limit) o 403 (Forbidden), disabilitiamo subito l'API
            if response.status_code in (403, 429):
                print("    [!] Errore di permessi/limiti. Circuit Breaker: OFF.")
                api_state["google_disabled"] = True
                
            break

        except requests.RequestException as exc:
            ritardo = 2 ** attempt
            print(f"    [Debug] Timeout/Errore di rete. Tentativo {attempt + 1}/{max_retries}. Attesa {ritardo}s...")
            time.sleep(ritardo)
            if attempt == max_retries - 1:
                print("    [!] Impossibile connettersi a Google Books (Timeout continui). Circuit Breaker: OFF.")
                api_state["google_disabled"] = True

    return None


def _get_title_openlibrary(isbn: str, session: requests.Session) -> str | None:
    """Tenta di recuperare il titolo da Open Library (Fallback)."""
    try:
        response = session.get(
            OPEN_LIBRARY_URL,
            params={"isbn": isbn, "limit": 1, "fields": "title"},
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
        documents = data.get("docs", [])
        if documents:
            title = documents[0].get("title")
            if title and isinstance(title, str) and title.strip():
                return title.strip()
    except requests.RequestException:
        pass
    return None


def get_title(isbn: str, session: requests.Session, api_key: str | None, api_state: dict) -> str:
    """Risolve l'ISBN usando un pattern a cascata (Google -> OpenLibrary)."""
    title = _get_title_google(isbn, session, api_key, api_state)
    if title:
        return title
        
    title = _get_title_openlibrary(isbn, session)
    if title:
        return title
        
    return "NON_TROVATO"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Recupera i titoli degli ISBN candidati tramite API multiple."
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    api_key = os.getenv("GOOGLE_BOOKS_API_KEY")
    print(f"[i] Chiave API Google Books: {'trovata' if api_key else 'non trovata'}")
    if not api_key:
        print("[!] Avviso: GOOGLE_BOOKS_API_KEY non trovata. Si procederà senza, rischio errore 429.")

    try:
        isbns = extract_isbns(args.input)
    except OSError as exc:
        parser.error(f"Impossibile leggere il file ISBN: {exc}")
    
    if not isbns:
        parser.error(f"Nessun ISBN valido trovato in {args.input}.")

    results = []
    
    # Inizializza lo stato globale delle API
    api_state = {
        "google_disabled": False
    }
    
    with requests.Session() as session:
        for index, isbn in enumerate(isbns):
            title = get_title(isbn, session, api_key, api_state)
            results.append(f"{isbn} | {title}")
            print(f"{isbn} -> {title}")
            
            if index + 1 < len(isbns):
                time.sleep(1)

    try:
        args.output.write_text("\n".join(results) + "\n", encoding="utf-8")
    except OSError as exc:
        parser.error(f"Impossibile scrivere il file di output: {exc}")

    print(f"\n[v] Completato. File creato: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())