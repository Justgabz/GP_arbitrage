import re
import sys

from bs4 import BeautifulSoup
from curl_cffi import requests

DEFAULT_ISBN = "9788821455414"
HOME_URL = "https://www.comprovendolibri.it/"
SEARCH_URL = "https://www.comprovendolibri.it/cercatitolo200.asp"


def fetch_comprovendolibri_html(isbn: str) -> str:
    """Interroga CVL e restituisce l'HTML decodificato dei risultati."""
    session = requests.Session(impersonate="chrome110")
    session.get(HOME_URL, timeout=10)
    response = session.post(
        SEARCH_URL,
        data={"cercaisbn": isbn, "BTcerca": "Cerca"},
        timeout=15,
    )
    response.raise_for_status()
    # Il sito dichiara iso-8859-1 ma usa byte Windows-1252 (es. 0x80 = €).
    return response.content.decode("windows-1252", errors="replace")


def parse_comprovendolibri(html: str, isbn: str) -> list[dict]:
    """Estrae gli annunci dall'HTML di una pagina di risultati CVL."""
    soup = BeautifulSoup(html, "html.parser")
    blocchi = soup.find_all("div", id=lambda value: value and value.startswith("Titolo"))
    if not blocchi:
        blocchi = soup.find_all("div", style=re.compile(r"border-bottom", re.I))
    if not blocchi:
        blocchi = soup.find_all("table")

    annunci = []
    for blocco in blocchi:
        testo = blocco.get_text(separator=" ", strip=True)
        if "€" not in testo and "EUR" not in testo:
            continue

        titolo_tag = next(
            (link for link in blocco.find_all("a") if link.get_text(strip=True)), None
        )
        titolo = (
            titolo_tag.get_text(" ", strip=True)
            if titolo_tag
            else None
        ) or (titolo_tag.get("title") if titolo_tag else None)
        if not titolo:
            continue

        prezzo_match = re.search(r"€\s*(\d+[.,]\d{2})|(\d+[.,]\d{2})\s*€", testo)
        if not prezzo_match:
            continue
        prezzo = float((prezzo_match.group(1) or prezzo_match.group(2)).replace(",", "."))

        condizioni_match = re.search(
            r"condizioni:\s*(.{0,120}?)(?:\s+Autore:|\s+In vendita da|$)",
            testo,
            re.IGNORECASE,
        )
        condizioni = (
            condizioni_match.group(1).strip()
            if condizioni_match
            else "Non specificate"
        )

        isbn_match = re.search(r"ISBN:\s*([\dXx-]{10,17})", testo)
        isbn_annuncio = isbn_match.group(1) if isbn_match else isbn

        link = blocco.find("a", href=re.compile(r"ordina\.asp", re.I))
        href = link.get("href") if link else None
        url = (
            href
            if href and href.startswith("http")
            else f"https://www.comprovendolibri.it/{href.lstrip('/')}"
            if href
            else "N/A"
        )

        annunci.append(
            {
                "marketplace": "Comprovendolibri",
                "isbn": isbn_annuncio,
                "titolo": titolo,
                "prezzo": prezzo,
                "condizioni": condizioni,
                "url": url,
            }
        )

    return annunci


def scrape_comprovendolibri(isbn: str) -> list[dict]:
    try:
        html = fetch_comprovendolibri_html(isbn)
    except requests.RequestsError as exc:
        print(f"[-] Errore di connessione a CVL: {exc}")
        return []
    return parse_comprovendolibri(html, isbn)


def main() -> int:
    isbn = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ISBN
    print(f"[*] Ricerca su Comprovendolibri per ISBN {isbn}...")
    risultati = scrape_comprovendolibri(isbn)
    print(f"[v] {len(risultati)} annunci trovati")
    for res in risultati:
        print(f"{res['isbn']} | €{res['prezzo']:.2f} | {res['condizioni']} | {res['url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
