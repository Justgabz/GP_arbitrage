# Personal experiment

Questo progetto sperimentale cerca libri tramite ISBN, controlla le offerte di
riacquisto Momox e confronta gli annunci dei marketplace attualmente integrati.
È una copia autonoma dei componenti: le modifiche qui non aggiornano il package
principale in `../src/book_business/`.

## Funzionalità e stato

- **Momox**: cerca il prezzo di riacquisto per ISBN/EAN e conserva anche le
  risposte senza offerta e gli errori. Supporta libri, videogiochi, CD, DVD,
  Blu-ray e vinili; il tipo viene salvato nel risultato.
- **Arbitraggio globale**: `global_arbitrage.py` valuta codici a barre di media
  non-libro, con modalità scanner per mercatini e negozi dell'usato.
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
`momox_connector/momox_search.py`.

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

Le richieste consecutive a Momox ed eBay hanno pause configurabili. Per Momox
fanno fede `momox.request_delay` e `momox.request_max_delay` in
`config/settings.toml`; eBay applica una pausa casuale predefinita tra 0,5 e 1
secondo. Se ricevi risposte di accesso negato o rate limit, interrompi la
scansione invece di ridurre ancora la pausa.

## Configurazione applicativa

Le impostazioni non segrete stanno in `config/settings.toml` (formato TOML) e
vengono lette all'avvio di ogni script. Credenziali e token restano invece nel
file `.env`.

```toml
[momox]
# Soglia Momox per passare alla ricerca annunci (test1.py).
search_min_price = 6.50
# Soglia usata dalla scansione Vinted in --mode evaluate.
potential_min_price = 6.00

[opportunities]
min_gross_margin = 4.00

[catalogs.vinted]
max_pages = 10
request_delay = 1.5
```

Le sezioni `revaluation`, `title_lookup` e `catalogs.vinted.searches` sono già
presenti come predisposizione: `revaluation` non è ancora usata da nessuno
script, mentre `title_lookup` e `catalogs.vinted` alimentano i valori
predefiniti di `vinted_reverse_search.py` (sovrascrivibili da CLI). Per
sostituire le query Vinted predefinite basta popolare `catalogs.vinted.searches`.

Comandi di supporto:

```bash
python config_cli.py validate       # controlla sintassi e valori
python config_cli.py show           # mostra la configurazione effettiva
python config_cli.py path           # indica il file usato
python config_cli.py get momox.search_min_price
```

Il percorso del file può essere cambiato con la variabile d'ambiente
`ARBITRAGE_CONFIG` (utile per profili o test). Dopo una modifica riavvia lo
script: i valori vengono letti una sola volta per processo.

## File di input

Il file predefinito è `estrazione_libri/isbn_candidates.txt`, relativo alla
directory `personal_experiment/`. Accetta un ISBN per riga oppure il formato
`ISBN | Titolo`. Le righe vuote, quelle che iniziano con `#` e gli ISBN non
validi vengono ignorati; gli ISBN duplicati sono elaborati una volta sola.

Per impostazione predefinita `test1.py` unisce sempre anche
`estrazione_libri/isbn_candidates.txt` e `estrazione_libri/isbn_potenziali.csv`.
Usa `--no-extra-inputs` per elaborare **solo** il file indicato, senza le due
fonti aggiuntive:

```bash
python test1.py estrazione_libri/isbn_potenziali.txt --no-extra-inputs
```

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
2. considera per la ricerca di annunci le offerte Momox superiori alla soglia
   `momox.search_min_price` (default €6,50);
3. interroga Vinted ed eBay (entrambi sono selezionati per impostazione
   predefinita, salvo disattivazione in `config/settings.toml`);
4. salva i risultati nel JSON e tutti gli annunci con margine lordo superiore
   a `opportunities.min_gross_margin` (default €4,00) nel file `occasioni.txt`
   (non solo il più economico per ISBN), ordinati per rapporto costo/Momox
   crescente.

`occasioni.txt` mette in cima le occasioni con il rapporto più basso tra prezzo
di acquisto e valutazione Momox (es. 3/15 prima di 50/80). A parità di rapporto
viene prima il margine assoluto maggiore.

Per scegliere gli scraper:

```bash
python test1.py --scrapers vinted
python test1.py --scrapers ebay
python test1.py --scrapers vinted ebay
```

`--limit` imposta il numero massimo di annunci eBay da esaminare per ISBN; lo
scraper Vinted non applica questo limite perché scorre tutte le pagine
disponibili (fino a `catalogs.vinted.max_pages`, default 10, con pausa
`catalogs.vinted.request_delay` e stop su HTTP 400, pagina vuota o pagina
ripetuta). eBay non limita il prezzo massimo alla valutazione Momox. Il margine
riportato è lordo e non sottrae i costi di spedizione. La soglia è strettamente
superiore a `opportunities.min_gross_margin` (default €4,00). Il JSON conserva
tutti gli annunci trovati per ISBN, oltre ai campi preesistenti con il miglior
annuncio complessivo e il migliore per marketplace. Gli archivi creati prima di questa modifica
contengono solo i migliori annunci; per ricercare di nuovo i marketplace senza
cancellare le valutazioni Momox, esegui `python test1.py --reset-status`.

Opzioni utili:

```bash
python test1.py --help

# Usa un input diverso
python test1.py ./estrazione_libri/altri_isbn.txt

# Imposta il limite e i percorsi di output
python test1.py --limit 50 \
  --output ./momox_connector/risultati.json \
  --opportunities-output ./occasioni_personalizzate.txt

# Testa la paginazione Vinted su un solo ISBN (senza Momox/eBay)
python test1.py --test-vinted-isbn 9788891444301

# Forza 1 annuncio per pagina per verificare più pagine
python test1.py --test-vinted-isbn 9788891444301 --vinted-per-page 1

# Regola il throttle adattivo di Momox
python test1.py --momox-delay 0.2 --momox-max-delay 10 --momox-retries 3
```

Momox usa un ritardo adattivo: parte da `--momox-delay` (default 0,2 s, prima
richiesta immediata), raddoppia su HTTP 403/429/5xx o errori di rete fino a
`--momox-max-delay` (default 10 s), riprova fino a `--momox-retries` volte
(default 3) e poi recupera gradualmente. Un intervallo fisso di 0,5 s non
garantisce di evitare i blocchi.

`--test-vinted-isbn` stampa il numero di annunci letto per ogni pagina e termina
senza interrogare Momox o eBay. `--vinted-max-pages` (default 10) e
`--vinted-per-page` (default: 96, dimensione scelta da Vinted) controllano la
paginazione anche nel flusso normale.

## Selftest

`selftest.py` controlla moduli e scraper senza modificare i dati:

```bash
python selftest.py            # offline, nessuna rete
python selftest.py --live     # aggiunge Vinted, eBay, Momox, Comprovendolibri
python selftest.py --list     # elenca i controlli
```

Ogni controllo riporta `[ OK ]`, `[SKIP]` o `[FAIL]`; l'exit code è 1 se
almeno un controllo fallisce. `subito` risulta SKIP perché il connettore non è
ancora implementato.

## Valutazioni Momox senza ricerca marketplace

Per valutare l'elenco predefinito senza avviare gli scraper:

```bash
python -m momox_connector.momox_search
```

Per controllare un singolo ISBN:

```bash
python -m momox_connector.momox_lookup 9780306406157
```

Il modulo si chiama ora `momox_search.py`; `reverse_search.py` resta come
compatibilità per gli import e i comandi precedenti.

Per passare un file diverso o ignorare le valutazioni Momox già salvate:

```bash
python -m momox_connector.momox_search ./estrazione_libri/altri_isbn.txt
python -m momox_connector.momox_search --reevaluate
```

Gli ISBN con errori Momox già salvati vengono saltati per impostazione
predefinita, come le altre voci in cache, e non sono considerati offerte.
Usa `--retry-errors` per riprovare solo questi ISBN; `--reevaluate` ripete
invece tutte le valutazioni.

Questi comandi non cercano annunci sui marketplace. `test1.py` esegue invece
prima la valutazione Momox e poi la ricerca degli annunci.

## Ricerca inversa: Vinted verso ISBN/Momox

Lo script è nella root del progetto: `vinted_reverse_search.py`.

Il flusso predefinito **non scarica le pagine dettaglio degli annunci**. Prende
i titoli restituiti dalla ricerca Vinted, prova a ricavare l'ISBN dal titolo con
Google Books (se `GOOGLE_BOOKS_API_KEY` è configurata) e poi con Open Library,
e salva i risultati in `estrazione_libri/isbn_potenziali.txt`:

```bash
python vinted_reverse_search.py
```

Per estrarre e valutare subito con Momox, aggiornando anche il JSON:

```bash
python vinted_reverse_search.py --mode evaluate
```

Per valutare in un secondo momento gli ISBN estratti con `test1.py`:

```bash
python test1.py estrazione_libri/isbn_potenziali.txt
```

`--output` cambia il JSON delle valutazioni (usato solo da `--mode evaluate`);
`--potentials-output` cambia il TXT dei potenziali:

```bash
python vinted_reverse_search.py --mode evaluate \
  --output ./momox_connector/momox_results.json \
  --potentials-output ./estrazione_libri/isbn_potenziali.txt
```

Le ricerche partono da `concorso`, `universita` e `medicina`, poi proseguono con
altri argomenti accademici, medici e giuridici nell'ordine definito nello
script, limitandosi al catalogo Vinted "Libri e media". Per ogni ricerca esamina
fino a 10 pagine: Vinted ha rifiutato la pagina 11 con HTTP 400. `--max-pages`
riduce il numero di pagine per ricerca.

Perché non si scaricano più le pagine dettaglio: la ricerca Vinted restituisce
solo il titolo, quindi la versione precedente apriva una pagina `/items/{id}` per
ogni annuncio senza ISBN nel titolo. Con 96 annunci per pagina, 10 pagine e
decine di ricerche sono migliaia di richieste ravvicinate: DataDome le
interpreta come traffico automatico e risponde `403`/`429`. I lunghi cooldown
rendevano anche lo script apparentemente bloccato. La risoluzione del titolo usa
API pubbliche e la cache, quindi non tocca le pagine annuncio.

`--title-source` sceglie la fonte (`auto`, `google`, `openlibrary`, `none`),
`--title-delay` regola l'attesa tra le richieste ai cataloghi,
`--title-min-score` imposta il filtro di somiglianza del titolo e
`--title-cache` cambia il file
`estrazione_libri/title_isbn_cache.json`. Ogni titolo viene cercato una sola
volta; le risposte senza corrispondenza sicura vengono memorizzate e non
riprovate. Con `--title-source none` vengono salvati solo gli ISBN scritti
direttamente nei titoli.

Di default vengono salvati **tutti i candidati** trovati per ogni titolo, cioè
tutte le edizioni: è la modalità "più ISBN possibili". Qualche ISBN potrà essere
di un'edizione diversa o non pertinente, ma verrà comunque valutato e potrà
essere scartato dopo. Il filtro predefinito è `0` (restano esclusi solo i
risultati senza almeno due parole in comune); usa `--title-min-score` per alzarlo.

```bash
# default: tutte le edizioni, nessun filtro (soglia 0)
python vinted_reverse_search.py

# tutte le edizioni ma solo con somiglianza >= 0.65
python vinted_reverse_search.py --title-min-score 0.65

# al massimo 5 ISBN per titolo, solo Google Books (una richiesta per titolo)
python vinted_reverse_search.py --max-editions 5 --title-source google

# vecchio comportamento: un solo ISBN per titolo (miglior match)
python vinted_reverse_search.py --best-only
```

`--max-editions N` limita quanti ISBN salvare per singolo titolo (`0` = nessun
limite). `--best-only` ripristina la scelta del singolo ISBN migliore e riporta
la soglia predefinita a `0.65`. `--all-editions` resta accettato per
compatibilità, ma è già il comportamento predefinito.

La cache esistente viene aggiornata al primo passaggio: i titoli già risolti con
la vecchia modalità vengono ricercati di nuovo una volta per recuperare tutte le
edizioni. **Gli ISBN già presenti nel TXT vengono letti all'avvio e saltati**:
non vengono riscritti né rivalutati con Momox. Anche i duplicati trovati nella
stessa esecuzione vengono salvati una sola volta.

In `--mode evaluate` ogni ISBN nuovo comporta una chiamata Momox: per
massimizzare la raccolta conviene usare la modalità `isbn` e valutare in seguito
con `test1.py`.

`--details` riattiva il vecchio download delle pagine dettaglio (sconsigliato:
è la causa dei blocchi). In quel caso `--detail-delay`, `--detail-workers`,
`--max-vinted-price` e `--item-cache` regolano il comportamento. Le pagine
dettaglio non vengono più ritentate a lungo su `403`; al primo blocco la
scansione si ferma e conserva la cache parziale.

In `--mode evaluate` gli ISBN validi trovati vengono valutati una sola volta per
esecuzione; `--momox-delay`, `--momox-max-delay` e `--momox-retries` regolano il
throttle adattivo di Momox. Le valutazioni Momox già salvate in
`momox_connector/momox_results.json` vengono riutilizzate, mentre quelle
mancanti vengono richieste e salvate nel JSON subito dopo ogni singolo ISBN. Gli
ISBN sopra soglia sono aggiunti al TXT senza duplicati. `Ctrl+C` interrompe la
scansione senza perdere le valutazioni e la cache titoli già completate; in caso
di accesso negato o rate limit Momox la scansione si ferma.

## Arbitraggio globale: libri, videogiochi, CD, DVD e vinili

L'endpoint Momox è già multi-categoria: oltre ai libri restituisce il tipo
(`book`, `game`, `cd`, `dvd`, `blu-ray`, `vinyl`). Per valutare qualsiasi codice
a barre senza passare dal flusso libri usa `global_arbitrage.py`.

```bash
# Valuta un file di ISBN/EAN (formato: codice oppure "codice | titolo")
python global_arbitrage.py estrazione_libri/ean_candidates.txt --types game

# Solo videogiochi e CD sopra la soglia configurata, con export CSV
python global_arbitrage.py estrazione_libri/ean_candidates.txt \
  --types game,cd --csv data/opportunita_media.csv

# Modalità scanner: ogni codice inviato con Invio viene valutato al volo
python global_arbitrage.py --scan
```

La modalità `--scan` è pensata per un lettore di codici a barre (USB o Bluetooth):
è utile nei mercatini e nei negozi dell'usato per sapere subito quanto paga
Momox. Il comando mostra tipo, prezzo, `demand_rating` e titolo, tiene un
riepilogo dei candidati sopra soglia e un totale Momox stimato. Con `--csv`
esporta la lista della sessione:

```bash
python global_arbitrage.py --scan --types game,cd,dvd --csv data/scan_oggi.csv
```

Le soglie sono in `config/settings.toml`:

```toml
[items]
enabled_types = ["book", "game", "cd", "dvd", "blu-ray", "vinyl"]

[items.min_price_by_type]
book = 6.50
game = 8.00
cd = 4.00
dvd = 4.00
"blu-ray" = 5.00
vinyl = 6.00
```

Se un tipo non è elencato, viene usata `momox.search_min_price`. I risultati
finiscono nello stesso `momox_connector/momox_results.json` usato da `test1.py`,
così la cache è condivisa e le valutazioni già fatte non vengono ripetute.
`test1.py` continua a cercare annunci marketplace solo per gli ISBN dei libri;
per gli altri tipi la ricerca marketplace sarà aggiunta in una fase successiva.

Per correggere i vecchi record classificati come `error` ma in realtà privi di
offerta (`Momox response contains no price`):

```bash
python global_arbitrage.py --reclassify-errors
```

**Vestiti**: `momox.it` gestisce libri e media. L'abbigliamento passa da momox
fashion, che è un servizio separato e non usa questo endpoint. L'integrazione
richiede un adapter dedicato (marca/taglia/condizioni, non un semplice EAN) e
non è ancora disponibile.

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
      "item_type": "book",
      "demand_rating": 4,
      "warehouse_status": 1,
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
flusso e scorre automaticamente le pagine dei risultati (fino a 10, con stop su
HTTP 400, pagina vuota o pagina ripetuta). `scraper.py`, `scraper3.py` e
`scraper_No1.py` sono prove alternative e
non vengono selezionate. Anche `comprovendolibri_connector/` non è integrato:
per usarlo nel flusso servono un'interfaccia compatibile con `Listing` e le
modifiche elencate sopra.
