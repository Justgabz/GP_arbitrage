# Personal experiment

Questo progetto sperimentale cerca libri tramite ISBN, controlla le offerte di
riacquisto Momox e confronta gli annunci dei marketplace attualmente integrati.
È una copia autonoma dei componenti: le modifiche qui non aggiornano il package
principale in `../src/book_business/`.

## Funzionalità e stato

- **Momox**: cerca il prezzo di riacquisto per ISBN e conserva anche le risposte
  senza offerta e gli errori.
- **Vinted**: cerca gli annunci usando `vinted_scraper`.
- **eBay**: cerca tramite Browse API e accetta gli annunci in cui l'ISBN cercato
  (anche nella forma equivalente ISBN-10/ISBN-13) compare nei dati testuali o
  strutturati restituiti per l'annuncio. I risultati restano da verificare
  manualmente.
- **Subito**: non è ancora integrato nel flusso. `subito_connector/` è vuota e
  `test1.py` al momento accetta solo `vinted` ed `ebay`.

Il flusso principale è in `test1.py`; i modelli condivisi sono in
`book_business/models.py`, la ricerca eBay in
`book_business/scrapers/market_source.py` e le valutazioni Momox in
`momox_connector/reverse_search.py`.

## Requisiti

- Python 3.11 o superiore.
- Credenziali Momox per la valutazione dei libri.
- Credenziali eBay Developer per usare eBay.
- Accesso a Internet per le ricerche sui servizi esterni.

Le dipendenze di base sono definite nel progetto principale, un livello sopra
questa cartella. `vinted_scraper` è una dipendenza aggiuntiva di questo
esperimento.

## Installazione

Dalla directory che contiene `personal_experiment/`, entra nella cartella e crea
un ambiente virtuale:

```bash
cd personal_experiment
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ..
python -m pip install vinted-scraper
```

Su Windows, attiva l'ambiente con:

```powershell
.venv\Scripts\Activate.ps1
```

Se esiste già un ambiente virtuale per questo progetto, attivalo e verifica che
contenga sia le dipendenze definite in `../pyproject.toml` sia `vinted_scraper`.
Puoi controllare che il comando principale sia disponibile con:

```bash
python test1.py --help
```

## Configurazione delle credenziali

Il file `.env` va tenuto nella directory principale del progetto (la directory
che contiene `personal_experiment/`), non va aggiunto a Git e non va condiviso.
`python-dotenv` cerca il file anche nelle directory superiori quando lanci gli
script da `personal_experiment/`.

Se non hai già un `.env`, puoi partire dal modello `../.env.example` e impostare
solo i valori necessari:

```dotenv
# Momox: necessario per la valutazione Momox
MOMOX_API_TOKEN="token-autorizzato"
MOMOX_CLIENT_VERSION=""

# eBay: necessario quando usi lo scraper eBay
EBAY_CLIENT_ID="client-id"
EBAY_CLIENT_SECRET="client-secret"
EBAY_ENVIRONMENT="production"
EBAY_MARKETPLACE_ID="EBAY_IT"

# Facoltativo: arricchimento titoli con Google Books
GOOGLE_BOOKS_API_KEY=""
```

Per usare eBay Sandbox imposta `EBAY_ENVIRONMENT="sandbox"` e usa credenziali
Sandbox. `MOMOX_CLIENT_VERSION` è facoltativo nel codice corrente.

Momox viene interrogato tramite un endpoint interno non documentato, non
un'API pubblica supportata: usalo solo se sei autorizzato. Se il servizio
nega l'accesso o applica un rate limit, interrompi l'uso; il progetto non
aggira CAPTCHA o blocchi.

Le richieste consecutive a Momox ed eBay hanno una pausa casuale predefinita
tra 0,5 e 1 secondo; la prima richiesta non attende. Se ricevi risposte di
accesso negato o rate limit, interrompi la scansione invece di ridurre ancora
la pausa.

## File di input

Il file predefinito è `estrazione_libri/isbn_candidates.txt`, relativo alla
directory `personal_experiment/`. Accetta un ISBN per riga oppure il formato
`ISBN | Titolo`. Le righe vuote, quelle che iniziano con `#` e gli ISBN non
validi vengono ignorati; gli ISBN duplicati sono elaborati una volta sola.

Se Momox restituisce il titolo del prodotto, quello ha la precedenza sul titolo
del file. Senza titolo disponibile viene usato il valore
`TITOLO_NON_TROVATO`.

### Cercare nuovi ISBN potenzialmente di alto valore

`estrazione_libri/estrai_altri_libri.py` mantiene la scansione dei cataloghi
Edizioni Simone e aggiunge 30 ricerche mirate su Open Library, filtrate per
lingua italiana o inglese in base al titolo. Le ricerche coprono soprattutto
manuali e atlanti medici (medicina interna, anatomia,
chirurgia, patologia e farmacologia), oltre a codici giuridici e testi per le
professioni sanitarie, aree emerse tra le offerte Momox più alte già raccolte.
Il punteggio dà priorità anche ai libri corposi quando Open Library indica il
numero di pagine. È una stima per ordinare i candidati, non una previsione del
prezzo Momox: ISBN e disponibilità vanno verificati da Momox.

Per avviare subito le nuove ricerche, senza riscorrere prima Simone:

```bash
python estrazione_libri/estrai_altri_libri.py --catalog openlibrary --limit 50
```

Il limite è il numero di nuovi ISBN per esecuzione. Le ricerche usano il
checkpoint esistente, non cancellano i risultati e saltano ISBN già nel CSV/TXT.
Per vedere le fonti e le opzioni:

```bash
python estrazione_libri/estrai_altri_libri.py --list-catalogs
python estrazione_libri/estrai_altri_libri.py --help
```

### Arricchire gli ISBN con i titoli (facoltativo)

`estrazione_libri/enrich_books.py` legge `isbn_candidates.txt` e prova a
recuperare i titoli prima da Google Books e poi da Open Library. Per eseguirlo:

```bash
python estrazione_libri/enrich_books.py
```

Il risultato predefinito è `estrazione_libri/libri_con_isbn.txt`, con una riga
`ISBN | Titolo` per libro. Questa operazione è facoltativa: `test1.py` legge
direttamente `isbn_candidates.txt` e può ottenere il titolo dalla risposta
Momox. `GOOGLE_BOOKS_API_KEY` è facoltativa; senza chiave lo script avvisa che
Google Books potrebbe applicare limiti e tenta comunque il fallback su Open
Library. Questo strumento richiede inoltre il pacchetto Python `requests`.

Se non è già installato nell'ambiente virtuale:

```bash
python -m pip install requests
```

## Flusso principale

Esegui dalla directory `personal_experiment/` con l'ambiente virtuale attivo:

```bash
python test1.py
```

Il comando:

1. controlla gli ISBN con Momox;
2. considera per la ricerca di annunci le offerte Momox superiori a 8 euro;
3. interroga Vinted ed eBay (entrambi sono selezionati per impostazione
   predefinita);
4. salva i risultati nel JSON e le occasioni con margine lordo superiore a 4
   euro nel file `occasioni.txt`.

Per scegliere gli scraper:

```bash
python test1.py --scrapers vinted
python test1.py --scrapers ebay
python test1.py --scrapers vinted ebay
```

`--limit` imposta il numero massimo di annunci eBay da esaminare per ISBN; lo
scraper Vinted attuale non applica questo limite. eBay non limita il prezzo
massimo alla valutazione Momox. Il margine riportato è lordo e non sottrae i
costi di spedizione. Il file delle occasioni usa il miglior annuncio
complessivo, non genera una sezione separata per ogni marketplace.

Opzioni utili:

```bash
python test1.py --help

# Usa un input diverso
python test1.py ./estrazione_libri/altri_isbn.txt

# Imposta il limite e i percorsi di output
python test1.py --limit 50 \
  --output ./momox_connector/risultati.json \
  --opportunities-output ./occasioni_personalizzate.txt
```

## Valutazioni Momox senza ricerca marketplace

Per valutare l'elenco predefinito senza avviare gli scraper:

```bash
python -m momox_connector.reverse_search
```

Per controllare un singolo ISBN:

```bash
python -m momox_connector.momox_lookup 9780306406157
```

Per passare un file diverso o ignorare le valutazioni Momox già salvate:

```bash
python -m momox_connector.reverse_search ./estrazione_libri/altri_isbn.txt
python -m momox_connector.reverse_search --reevaluate
```

Gli ISBN con errori Momox già salvati vengono saltati per impostazione
predefinita, come le altre voci in cache, e non sono considerati offerte.
Usa `--retry-errors` per riprovare solo questi ISBN; `--reevaluate` ripete
invece tutte le valutazioni.

Questi comandi non cercano annunci sui marketplace. `test1.py` esegue invece
prima la valutazione Momox e poi la ricerca degli annunci.

## Ricerca eBay indipendente

Per fare una ricerca eBay generica, non collegata alla valutazione Momox:

```bash
python -m ebay_connector.ebay_search \
  --query "libri universitari" \
  --min-price 5 \
  --max-price 50 \
  --limit 20 \
  --category-ids "171243" \
  --currency EUR \
  --condition USED \
  --buying-option FIXED_PRICE \
  --sort bestMatch
```

Questo comando mostra i risultati a terminale e non li aggiunge all'archivio
JSON del flusso principale. Puoi visualizzare tutte le opzioni con:

```bash
python -m ebay_connector.ebay_search --help
```

## Risultati e cache

Per impostazione predefinita, i risultati vengono salvati in
`momox_connector/momox_results.json`. La struttura è:

```json
{
  "results": {
    "9780306406157": {
      "status": "offer",
      "price": "20.00",
      "title": "Titolo del libro",
      "error": null,
      "valutato": true,
      "esito": "Profitto",
      "scrapers_searched": ["vinted", "ebay"],
      "best_listing": {
        "title": "Annuncio meno caro in assoluto",
        "url": "https://example.com/listing",
        "price": "6.00",
        "currency": "EUR",
        "isbn": "9780306406157",
        "shipping_cost": null,
        "marketplace": "eBay"
      },
      "best_listings": {
        "vinted": {
          "title": "Annuncio meno caro su Vinted",
          "url": "https://example.com/vinted-listing",
          "price": "8.00",
          "currency": "EUR",
          "isbn": "9780306406157",
          "shipping_cost": null,
          "marketplace": "Vinted"
        },
        "ebay": {
          "title": "Annuncio meno caro su eBay",
          "url": "https://example.com/ebay-listing",
          "price": "6.00",
          "currency": "EUR",
          "isbn": "9780306406157",
          "shipping_cost": null,
          "marketplace": "eBay"
        }
      }
    }
  }
}
```

`best_listing` è il più economico fra i marketplace cercati;
`best_listings` contiene al massimo un annuncio, il meno caro, per ogni scraper
che ha trovato risultati. Gli annunci non migliori non vengono conservati.
`scrapers_searched` registra gli scraper già interrogati per quell'ISBN, anche
quando non hanno trovato annunci. Nelle esecuzioni successive gli scraper già
registrati vengono saltati.

Per aggiornare i risultati degli scraper, azzera la loro cache e rilancia il
flusso:

```bash
python test1.py --reset-status
```

Questo mantiene le valutazioni Momox ma cancella gli esiti e gli annunci degli
scraper presenti nell'archivio; il flusso prosegue e li cerca di nuovo.

Per cancellare l'intero archivio e rifare anche le richieste Momox:

```bash
python test1.py --reset-all
```

`--reevaluate` da solo aggiorna Momox, ma non cancella gli annunci già salvati
né forza una nuova interrogazione degli scraper. Per conservare i risultati,
puoi specificare un file JSON diverso con `--output`.

## Aggiungere uno scraper

Per collegare un nuovo marketplace al flusso di `test1.py`:

1. implementa uno scraper che restituisca annunci con i campi usati da
   `Listing` in `book_business/models.py` (`title`, `url`, `price`, `currency`,
   `isbn`, `shipping_cost`, `marketplace`);
2. assicurati che lo scraper verifichi l'ISBN dell'annuncio, invece di
   assumere che una corrispondenza testuale della ricerca sia sufficiente;
3. importa la classe in `test1.py`, aggiungi il suo nome alle scelte di
   `--scrapers` e inizializzala nella sezione `active_scrapers`;
4. usa un nome stabile: viene scritto come chiave di `best_listings` e in
   `scrapers_searched` e determina se il sito verrà interrogato di nuovo.

Per gli scraper diversi da eBay, il flusso corrente li interroga con
`search(query=isbn, max_price=None)`. eBay ha un percorso dedicato perché
restituisce annunci con ISBN verificato e supporta `limit` e ordinamento per
prezzo.

`vinted_connector/scraper_working.py` è l'implementazione Vinted usata dal
flusso. `scraper.py`, `scraper3.py` e `scraper_No1.py` sono prove alternative e
non vengono selezionate. Anche `comprovendolibri_connector/` non è integrato:
per usarlo nel flusso servono un'interfaccia compatibile con `Listing` e le
modifiche elencate sopra.
