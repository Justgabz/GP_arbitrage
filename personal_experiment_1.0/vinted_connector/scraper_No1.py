#vinted-api-wrapper (creata da Pawikoski)
#https://github.com/Pawikoski/vinted-api-wrapper

from vinted import Vinted

# 1. Inizializza il client specificando il dominio italiano ("it")
vinted = Vinted(domain="it")

# 2. Definisci l'URL della ricerca
url = "https://www.vinted.it/catalog?search_text=9788821455414"

try:
    print("Ricerca in corso su Vinted...")
    
    # 3. Esegui la ricerca passando direttamente l'URL
    # Il wrapper si occuperà di convertire l'URL in una chiamata API valida
    risultati = vinted.search(url)
    
    # Controlla se la ricerca ha prodotto risultati
    # I risultati solitamente sono contenuti in una lista all'interno della risposta
    items = risultati.items if hasattr(risultati, 'items') else risultati

    if not items:
        print("Nessun libro trovato per questo ISBN.")
    else:
        print(f"Trovati {len(items)} libri:\n")
        
        # 4. Itera sugli articoli trovati ed estrai i dettagli che ti interessano
        for item in items:
            # L'oggetto 'item' è una dataclass contenente tutti i dettagli dell'annuncio
            titolo = item.title
            prezzo = item.price
            valuta = getattr(item, 'currency', 'EUR') # Usa un fallback se la valuta non è definita
            url_articolo = getattr(item, 'url', 'N/D')
            
            print(f"Titolo: {titolo}")
            print(f"Prezzo: {prezzo} {valuta}")
            print(f"URL: {url_articolo}")
            print("-" * 40)

except Exception as e:
    print(f"Errore durante l'estrazione: {e}")