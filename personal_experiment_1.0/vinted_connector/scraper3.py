from curl_cffi import requests
import urllib.parse

def scrape_vinted_api_curl(isbn: str):
    # 1. Inizializziamo una Sessione. È vitale per mantenere i cookie tra una chiamata e l'altra.
    # impersonate="chrome110" inganna i controlli TLS di Cloudflare/DataDome a basso livello.
    session = requests.Session(impersonate="chrome110")
    
    print("[*] Fase 1: Visita la home per catturare i cookie di Vinted...")
    try:
        # Questa prima chiamata serve solo a far credere a DataDome che siamo un browser
        # e farci impostare i cookie come '_vinted_fr_session'
        session.get("https://www.vinted.it", timeout=10)
    except Exception as e:
        print(f"[-] Impossibile raggiungere Vinted: {e}")
        return []

    print(f"[*] Fase 2: Interrogazione API JSON per ISBN {isbn}...")
    # 2. Costruiamo l'URL dell'API interna (lo stesso che usa React)
    query = urllib.parse.quote(isbn)
    api_url = f"https://www.vinted.it/api/v2/catalog/items?search_text={query}"
    
    # Aggiungiamo header tipici di una richiesta AJAX per sembrare legittimi
    headers = {
        "Accept": "application/json, text/plain, */*",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": f"https://www.vinted.it/catalog?search_text={query}"
    }
    
    try:
        # Facciamo la chiamata all'API pass ando i cookie ottenuti al passaggio 1
        risposta = session.get(api_url, headers=headers, timeout=10)
         
        # Gestione degli esiti
        if risposta.status_code == 200:
            dati = risposta.json()
            annunci = dati.get('items', [])
            print(f"[v] Trovati {len(annunci)} libri su Vinted tramite API diretta!")
            return annunci
            
        elif risposta.status_code in [401, 403]:
            # DataDome ha capito che sei un bot analizzando la mancanza di esecuzione JS
            print("[-] Bloccato da DataDome (Errore 403/401).")
        else:
            print(f"[-] Errore imprevisto API Vinted: {risposta.status_code}")
            
    except Exception as e:
         print(f"[-] Errore di connessione API: {e}")
         
    return []

# Test
risultati = scrape_vinted_api_curl("9788821455414")
for libro in risultati:
    # I dati sono già in JSON, non serve BeautifulSoup!
    titolo = libro.get('title')
    prezzo = libro.get('price', {}).get('amount') or libro.get('price') # Il formato esatto dipende dalla versione API
    url = libro.get('url')
    print(f"Titolo: {titolo} | Prezzo: €{prezzo} | URL: {url}")