from playwright.sync_api import sync_playwright
import urllib.parse

def scrape_vinted_api_json(isbn):
    print(f"Lancio browser headless per cercare: {isbn}...")
    
    with sync_playwright() as p:
        # 1. Mascheriamo il browser per non farlo sembrare un bot
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"]
        )
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 720}
        )
        page = context.new_page()
        
        api_data = []

        # 2. Handler universale: non guarda l'URL, guarda i dati
        def handle_response(response):
            print(f"[DEBUG] Intercettata risposta: {response.url} con status {response.status}")
            if response.status == 200:
                try:
                    # Controlla solo le risposte di tipo JSON
                    if "application/json" in response.headers.get("content-type", ""):
                        json_response = response.json()
                        
                        # Euristica: è il JSON del catalogo se ha una lista 'items' con dei libri dentro
                        if 'items' in json_response and isinstance(json_response['items'], list):
                            if len(json_response['items']) > 0 and 'title' in json_response['items'][0]:
                                print(f"[+] Trovato endpoint dinamico Vinted: {response.url}")
                                api_data.append(json_response)
                except Exception:
                    pass # Ignora i JSON corrotti o che non corrispondono

        page.on("response", handle_response)
        
        url = f"https://www.vinted.it/catalog?search_text={urllib.parse.quote(isbn)}"
        page.goto(url)
        
        # 3. Invece del generico time.sleep, aspettiamo che l'interfaccia React renderizzi gli oggetti.
        # Questo garantisce che la chiamata di rete sia andata a buon fine.
        try:
            page.wait_for_selector('[data-testid="grid-item"]', timeout=8000)
        except Exception:
            print("[-] Nessun articolo caricato a schermo (o ISBN non trovato o blocco temporaneo).")
        
        # Aspetta che tutte le richieste di rete in background finiscano
        page.wait_for_load_state("networkidle", timeout=3000)
        
        browser.close()
        
        return api_data[0] if api_data else None

if __name__ == "__main__":
    isbn = "9788821455414"
    dati = scrape_vinted_api_json(isbn)

    if dati and 'items' in dati:
        libri = dati['items']
        print(f"\nTrovati {len(libri)} libri tramite intercettazione API!\n")
        
        for libro in libri:
            titolo = libro.get('title')
            # Gestione sicura del prezzo (Vinted può variare la struttura del dict 'price')
            prezzo_obj = libro.get('price')
            if isinstance(prezzo_obj, dict):
                prezzo = prezzo_obj.get('amount')
                valuta = prezzo_obj.get('currency_code', 'EUR')
            else:
                prezzo = prezzo_obj
                valuta = libro.get('currency', 'EUR')
                
            url = libro.get('url')
            
            print(f"Titolo: {titolo}")
            print(f"Prezzo: {prezzo} {valuta}")
            print(f"URL: {url}")
            print("-" * 40)
    else:
        print("\nNessun dato intercettato. Prova a impostare headless=False per risolvere un eventuale CAPTCHA DataDome manuale.")