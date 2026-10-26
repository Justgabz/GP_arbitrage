from curl_cffi import requests
from bs4 import BeautifulSoup
import re

def scrape_comprovendolibri(isbn: str):
    print(f"[*] Ricerca su Comprovendolibri per ISBN {isbn}...")
    
    # URL di ricerca diretta
    url = f"https://www.comprovendolibri.it/ricerca.asp?cerca={isbn}"
    
    # curl_cffi simula perfettamente l'impronta TLS di un browser reale
    try:
        response = requests.get(
            url,
            impersonate="chrome110",
            timeout=10
        )
        response.raise_for_status()
    except requests.RequestsError as e:
        print(f"[-] Errore di connessione a CVL: {e}")
        return []

    # Parsifica l'HTML
    soup = BeautifulSoup(response.text, 'html.parser')
    
    annunci = []
    
    # Su CVL, i risultati sono solitamente contenuti in div specifici o tabelle.
    # Spesso ogni annuncio è racchiuso in un tag con una classe specifica, 
    # ma un approccio euristico robusto sui siti legacy è cercare i link al dettaglio.
    
    # Troviamo tutti i blocchi che potrebbero rappresentare un libro
    # NOTA: Devi ispezionare l'HTML per confermare la classe esatta (es. 'contenitore_libro', 'riga_risultato')
    # Qui usiamo un'euristica basata sulla presenza del simbolo dell'Euro o della parola "Condizioni"
    
    blocchi_risultato = soup.find_all('div', style=re.compile(r'border-bottom', re.I)) 
    if not blocchi_risultato:
        # Fallback: cerchiamo direttamente il testo
        blocchi_risultato = soup.find_all('table')

    for blocco in blocchi_risultato:
        testo_blocco = blocco.get_text(separator=' ', strip=True)
        
        # Filtriamo blocchi irrilevanti
        if '€' not in testo_blocco and 'EUR' not in testo_blocco:
            continue
            
        try:
            # 1. Estrazione Titolo (Spesso nel primo tag <a> o <b> forte)
            titolo_tag = blocco.find('a')
            titolo = titolo_tag.text.strip() if titolo_tag else "Titolo non trovato"
            
            # 2. Estrazione Prezzo tramite espressione regolare (cerca "€ 15,00" o "15.00 €")
            match_prezzo = re.search(r'€\s*(\d+[.,]\d{2})', testo_blocco)
            if match_prezzo:
                prezzo_str = match_prezzo.group(1).replace(',', '.')
                prezzo = float(prezzo_str)
            else:
                continue # Salta se non c'è un prezzo chiaro
                
            # 3. Estrazione Condizioni
            # Su CVL le condizioni sono scritte testualmente (es. "Condizioni: Ottimo", "Sottolineato")
            match_condizioni = re.search(r'Condizioni:\s*([^\-]+)', testo_blocco, re.IGNORECASE)
            condizioni = match_condizioni.group(1).strip() if match_condizioni else "Non specificate"
            
            # 4. Estrazione URL Venditore/Annuncio
            url_annuncio = "N/A"
            if titolo_tag and 'href' in titolo_tag.attrs:
                href = titolo_tag['href']
                url_annuncio = href if href.startswith('http') else f"https://www.comprovendolibri.it/{href}"

            annunci.append({
                'marketplace': 'Comprovendolibri',
                'isbn': isbn,
                'titolo': titolo,
                'prezzo': prezzo,
                'condizioni': condizioni,
                'url': url_annuncio
            })
            
        except Exception as e:
            # Ignora gli errori di parsing sul singolo blocco per non far crashare il loop
            pass

    return annunci

# Test dello script
risultati = scrape_comprovendolibri("9788821455414")
for res in risultati:
    print(f"{res['isbn']} | €{res['prezzo']:.2f} | {res['condizioni']} | {res['url']}")