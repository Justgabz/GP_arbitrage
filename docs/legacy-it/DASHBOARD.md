# Dashboard locale

La dashboard è un'interfaccia di controllo del progetto GP Arbitrage che gira
interamente sul computer locale. Non è un'applicazione server e non richiede
dipendenze runtime oltre alla standard library di Python.

## Avvio

```bash
.venv/bin/arbitrage dashboard
.venv/bin/arbitrage dashboard --host 127.0.0.1 --port 8765 --open
.venv/bin/arbitrage --config /percorso/custom.toml dashboard
```

Per default ascolta solo su `127.0.0.1:8765`. L'opzione `--open` apre il
browser dopo mezzo secondo. La dashboard si ferma con `Ctrl+C`.

## Cosa mostra e permette

### Panoramica

- schede per ogni mercato configurato: pipeline (`books`/`media`), database
  presente o assente, valutazioni, candidati acquisiti (es. Medimops), annunci,
  occasioni e distribuzione annunci per marketplace;
- freschezza dei dati: ultima valutazione, ultimo annuncio, ultima occasione;
- migliore occasione per ogni mercato;
- snapshot economico aggregato: vendite, incasso netto, utile netto, ROI e
  numero di registri economici coinvolti;
- avvisi: database mancanti, registri economici mancanti, export o backup
  assenti.

### Occasioni

- filtro per mercato, marketplace, margine netto minimo e numero di righe;
- elenco con ISBN, titolo, canale, prezzi di acquisto e riacquisto, margini
  lordo e netto e rapporto.

### Valutazioni

- filtro per mercato, stato (`Con offerta`, `Senza offerta`, `Errore`) e numero
  di righe;
- elenco di tutte le valutazioni salvate nel database del mercato, ordinate per
  offerta decrescente, con EAN/ISBN, titolo, tipo, stato, offerta, domanda e
  data del controllo;
- i conteggi per stato sono calcolati sull'intero database, non solo sulle
  righe mostrate.

### Business

- pannello **Nuovo movimento** con un solo form per entrate e uscite generiche;
- filtri per mercato e canale;
- KPI: vendite, incasso lordo/netto, COGS, margine, spese operative, utile
  netto, ROI;
- grafici su canvas: incasso e utile per mese, ROI e margine per mese;
- tabelle di vendite (con economia per riga), acquisti (con quantità venduta) e
  spese operative;
- con filtro **Globale** i dati vengono aggregati in sola lettura dai registri
  dei singoli mercati. Le vendite sono riconciliate solo con acquisti dello
  stesso file; due ID acquisto uguali in mercati diversi restano distinti.

Il pannello **Nuovo movimento** ha solo cinque campi: **Tipo** (`Entrata` o
`Uscita`), **Data**, **Mercato**, **Descrizione** e **Importo**. La data è
opzionale (vuota = oggi), l'importo deve essere non negativo e accetta virgola o
punto decimale. Il selettore del mercato segue quello del filtro e rimanda al
mercato predefinito se il filtro è **Globale**. Dopo l'invio la riga di esito
mostra l'ID assegnato; KPI, grafici e tabelle si aggiornano e i campi descrizione
e importo si svuotano.

Le entrate sono salvate come vendite senza costo e le uscite come spese
operative: si usano quindi gli endpoint `/api/business/sale` e
`/api/business/expense`, con gli stessi modelli e registri della CLI. I dettagli
avanzati — acquisti, ISBN, quantità, commissioni, spedizioni, acquisti collegati
e costi del venduto — restano disponibili nei comandi `arbitrage business` e negli
endpoint API dedicati, ma non compaiono nella dashboard. Poiché le entrate
generiche non hanno un costo, `uncosted_sales`, utile e ROI sono provvisori finché
i costi non vengono registrati con la CLI. La UI inserisce nuovi movimenti, non
modifica o elimina quelli esistenti.

### Configurazione

- sola lettura della configurazione attiva: valuta, mercati, integrazioni,
  percorsi, credenziali (solo presenza, mai valori);
- le modifiche passano da `config/arbitrage.toml` e richiedono il riavvio della
  dashboard.

### Dati e backup

- elenco degli export esistenti con dimensioni e date;
- pulsanti per generare export di un mercato;
- elenco dei backup esistenti;
- pulsante per creare un backup di tutti i database configurati.

## Scan dalla dashboard

La dashboard ha tre schede operative dedicate:

- **Scan prodotti Momox** (ex scheda "Scan legacy"): la modalità di default nell'UI è
  **Globale prodotti Momox** (`pipeline: "unified"` → `run_product_scan`), che valuta
  ogni codice una sola volta su Momox, instrada per `item_type` su libri/CD/DVD/giochi e
  scrive `annunci_campione.json` cumulativo multi-mercato. Restano selezionabili dal
  menu Modalità scan le modalità `legacy` (motore storico su mercato specifico) e
  `discovery`. Le chiamate API che non passano `pipeline` mantengono per compatibilità
  il comportamento storico (`run_scan`/`run_media_scan`).
- **Scan discovery**: il secondo scan generico. Invia `pipeline: "discovery"` e
  usa `run_discovery_scan` con `MediaPipeline`. Per `books` scrive nello stesso
  `data/markets/books.db`; per CD, vinili, DVD e giochi usa il database del
  mercato. Può ammettere valutazioni senza `item_type` solo dove la
  configurazione lo consente (`allow_unknown_item_type`).
- **Harvester**: controllo completo dei cataloghi Medimops (vedi sotto).

Tutte e tre le schede condividono lo stesso input:

- area di testo per EAN/UPC/ISBN (uno per riga, anche `EAN | Titolo`);
- mercato, limite annunci, soglia del provider;
- opzioni: rivaluta, riprova errori, forza ricerche, no export;
- selezione scraper (eBay, Vinted);
- caricamento dai file candidati del mercato o da file locale.

Il motore viene scelto così:

- richiesta `pipeline: "discovery"` → `run_discovery_scan` e `MediaPipeline`;
- altrimenti `pipeline = "books"` → `run_scan` e `BooksPipeline`;
- altrimenti `pipeline = "media"` → `run_media_scan` e `MediaPipeline`.

Il riepilogo mostra i conteggi specifici: per media e discovery anche riusati,
tipo non consentito, tipo sconosciuto e sotto soglia. Un solo scan alla volta.
I dati restano compatibili con CLI, database ed export.

## Dati ed export

Il pulsante **Export** produce sette file in `data/exports/<mercato>/`:
`valuations.json`, `valuations.csv`, `listings.csv`, `opportunities.json`,
`opportunities.csv`, `summary.json` e `momox_results.json`.

`momox_results.json` è l'equivalente discovery del file legacy: ha un oggetto
top-level `results` indicizzato per ISBN/EAN e, per ogni prodotto, unisce stato e
prezzo Momox, tipo articolo, eventuali annunci eBay/Vinted, esito
dell'opportunità e candidato Medimops di origine. È rigenerabile ogni volta che
serve, senza modificare i database.

## Harvester dalla dashboard

La scheda **Harvester** gestisce tre sorgenti di identificatori, selezionabili
singolarmente o tutte insieme in sequenza (`Medimops → Vinted → Cataloghi`):

- **Medimops** (tutti i mercati): elenca i cataloghi con mercato di destinazione,
  prezzo minimo ed euristica di profitto. Usa limite, batch, pagine massime e delay.
- **Vinted** (solo libri): estrae ISBN dai titoli degli annunci in modalità
  `isbn`, senza scaricare le pagine dettaglio. Usa **Pagine max per catalogo**
  (0 = 10). Scrive in `data/estrazione_libri/isbn_potenziali.txt`.
- **Cataloghi Simone / Open Library** (solo libri): usa **Limite nuovi codici**
  (0 = fino ad **Annulla**) e riprende dal checkpoint. Scrive i file TXT/CSV in
  `data/estrazione_libri/`.

Il selettore **Harvester da avviare** sceglie la sorgente; il pannello dei
cataloghi Medimops e le opzioni non applicabili vengono disattivati di conseguenza.
Il pulsante **Avvia harvester** esegue i job selezionati in un unico thread in
background: lo stato mostra quale sorgente è in corso, il progresso è raccolto
dalle righe stampate dagli harvester storici e il risultato finale ha una riga
per sorgente con conteggio dei nuovi codici. **Annulla** ferma il giro corrente
e quelli successivi.

Sempre disponibili:

- rigenerare i file `data/candidates/<mercato>/medimops.txt` dai database con
  **Rigenera file da DB** (idempotente, senza crawl);
- vedere, per ogni mercato, quanti candidati Medimops sono già salvati e se il
  file `data/candidates/<mercato>/medimops.txt` esiste.

La scrittura avviene solo all'avvio esplicito di un crawl. Anche
**Rigenera file da DB** è un'azione esplicita: riscrive solo i file derivati,
senza toccare i DB.

## Principi di sicurezza

- **Lettura di default.** Le schermate aprono i database esistenti con
  `mode=ro` e `PRAGMA query_only = ON`. Guardare una schermata non crea file,
  non crea directory e non inizializza database.
- **`Path.is_file()` prima di aprire in lettura.** Se un database non esiste, la
  dashboard lo segnala come assente; solo un'azione esplicita può crearlo.
- **Le scritture sono esplicite.** Solo i pulsanti *Export*, *Backup*, *Scan*,
  *Harvester*, *Rigenera file da DB* e *Registra movimento* producono modifiche
  o file nuovi. La registrazione di un movimento inizializza il registro
  economico del mercato se non esiste ancora.
- **Un registro per mercato.** L'aggregato globale è calcolato in memoria; la
  dashboard non crea un database economico comune.
- **Nessun segreto viene letto.** La dashboard controlla solo se le variabili
  d'ambiente sono presenti, mai il loro valore.
- **CSP restrittiva.** `default-src 'self'`, stili inline consentiti, script e
  fetch solo same-origin, niente frame, niente form esterni.
- **Bind locale.** L'host predefinito è `127.0.0.1`; non esporre la dashboard
  su una rete senza motivo.

## API JSON

| Endpoint | Metodo | Descrizione |
|---|---|---|
| `/api/health` | GET | Stato del server |
| `/api/summary` | GET | Panoramica mercati, business, export, backup |
| `/api/opportunities` | GET | Occasioni con filtri `market`, `marketplace`, `min_margin`, `limit` |
| `/api/valuations` | GET | Valutazioni con filtri `market`, `status`, `limit` |
| `/api/business` | GET | Registro con filtri `market`, `channel`; senza `market` aggrega in lettura |
| `/api/business/purchase` | POST | Registra un acquisto avanzato (non usato dal form UI) |
| `/api/business/sale` | POST | Registra una vendita, eventualmente collegata a un acquisto |
| `/api/business/expense` | POST | Registra una spesa operativa |
| `/api/config` | GET | Configurazione in sola lettura |
| `/api/exports` | GET | Elenco export |
| `/api/backups` | GET | Elenco backup |
| `/api/candidates` | GET | File candidati, filtro opzionale `market` |
| `/api/candidates/load` | POST | Contenuto di un file (`{"name": ..., "market": ...}`) |
| `/api/scan` | POST | Avvia scan legacy, media o discovery (`options.pipeline`) |
| `/api/scan/status` | GET | Stato, progresso e risultato dello scan |
| `/api/scan/cancel` | POST | Richiede l'annullamento dello scan |
| `/api/harvesters` | GET | Tre harvester disponibili, cataloghi Medimops e candidati per mercato |
| `/api/harvest/status` | GET | Stato, sorgente corrente, progresso, risultati per sorgente |
| `/api/harvest` | POST | Avvia uno o tutti (`{"target": "all"\|"medimops"\|"vinted"\|"catalogs", ...}`) |
| `/api/harvest/sync-files` | POST | Rigenera i file candidate dai DB (`{"catalogs": [...]}` opzionale) |
| `/api/harvest/cancel` | POST | Richiede l'annullamento dell'harvester |
| `/api/export` | POST | Genera export di un mercato (`{"market": "books"}`) |
| `/api/backup` | POST | Crea backup di tutti i database configurati |

Tutte le risposte sono JSON UTF-8. Gli errori hanno forma
`{"error": "..."}` e un codice HTTP coerente (400, 404, 409, 500); 409 segnala
che uno scan o un harvester è già in corso.

Gli endpoint di scrittura economica accettano JSON. Il form UI invia solo
`market`, `date` e `title`/`gross`/`status` per le entrate, oppure `market`,
`date`, `category`, `description` e `amount` per le uscite. Gli endpoint avanzati
accettano inoltre `quantity`, `notes`, `identifier`, `marketplace`, `channel`,
`shipping`, `fees`, `purchase_id` e `cost_basis`. Ogni risposta contiene l'ID del
nuovo movimento e i totali calcolati.

## Backup

`arbitrage db backup` usa l'API `sqlite3.Connection.backup` invece di copiare i
file: SQLite produce una copia consistente anche in presenza di file `-wal` e
`-shm`. In modalità isolata la destinazione predefinita è
`data/backups/<mercato>-<market|business>-{YYYYMMDDTHHMMSSZ}.db`.

```bash
.venv/bin/arbitrage db backup
.venv/bin/arbitrage db backup --output /percorso/backup --json
```

Il comando crea un file per ogni database esistente (mercati + business), salta
quelli assenti e restituisce codice 1 se non è stato creato alcun backup.

## Test e sviluppo

La dashboard è coperta da test unitari (`tests/unit/test_dashboard.py`), HTTP
(`tests/unit/test_dashboard_server.py`) e di isolamento/routing
(`tests/unit/test_dashboard_markets.py`). I test verificano che la lettura non
crei database né directory, che i filtri funzionino, che lo scan scelga il
runner corretto (legacy, media o discovery), che l'harvester instradi i cataloghi,
che la rigenerazione dei file candidati e gli export/backup producano i file
attesi e che le scritture economiche finiscano
nel registro del mercato corretto rispettando le validazioni. I test usano
`tmp_path` e non toccano `data/`. Il secondo scan è coperto anche da
`tests/unit/test_discovery.py`.

Per sviluppare l'interfaccia, modifica i file in
`src/arbitrage/dashboard/static/`. Il server serve file statici con protezione
contro path traversal. La CSP consente stili inline ma non script inline: il
JavaScript va in `app.js`.

## Limiti

- nessuna autenticazione: la dashboard è pensata per uso locale;
- i movimenti economici possono essere inseriti, non modificati o cancellati
  dalla UI: per correggerli serve la CLI o una modifica diretta al registro;
- nessuna logica fiscale o IVA;
- Subito è selezionabile come scraper ma richiede validazione su annunci reali;
  Libraccio resta non implementato.
