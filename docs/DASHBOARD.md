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

## Cosa mostra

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

- filtri per mercato e canale;
- KPI: vendite, incasso lordo/netto, COGS, margine, spese operative, utile
  netto, ROI;
- grafici su canvas: incasso e utile per mese, ROI e margine per mese;
- tabelle di vendite (con economia per riga), acquisti (con quantità venduta) e
  spese operative;
- con filtro **Globale** i dati vengono aggregati in sola lettura dai registri
  dei singoli mercati. Le vendite sono riconciliate solo con acquisti dello
  stesso file; due ID acquisto uguali in mercati diversi restano distinti.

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

La scheda **Scan** permette di avviare una scansione completa senza usare la
CLI:

- area di testo per EAN/UPC/ISBN (uno per riga, anche `EAN | Titolo`);
- mercato, limite annunci, soglia del provider;
- opzioni: rivaluta, riprova errori, forza ricerche, no export;
- selezione scraper (eBay, Vinted).

La dashboard sceglie il motore in base al mercato:

- `pipeline = "books"` → `run_scan` e `BooksPipeline`;
- `pipeline = "media"` → `run_media_scan` e `MediaPipeline`, con filtro sui
  tipi di articolo del mercato.

Il riepilogo mostra i conteggi specifici: per i media anche riusati, tipo non
consentito, tipo sconosciuto e sotto soglia. Il pulsante avvia uno scan in
background e la pagina mostra il progresso e il risultato finale. Un solo scan
alla volta. I dati restano compatibili con CLI, database ed export.

I codici possono essere inseriti a mano, caricati dai file candidati del
mercato oppure da un file locale:

- libri: `data/candidates/` e `data/legacy/estrazione_libri/`;
- media: `data/candidates/` e `data/candidates/<mercato>/`.

## Principi di sicurezza

- **Sola lettura sui database.** I database esistenti vengono aperti con
  `mode=ro` e `PRAGMA query_only = ON`. Guardare una schermata non crea file,
  non crea directory e non inizializza database.
- **`Path.is_file()` prima di aprire.** Se un database non esiste, la dashboard
  lo segnala come assente e non lo crea.
- **Le scritture sono esplicite.** Solo i pulsanti *Export*, *Backup* e l'avvio
  di uno *Scan* producono modifiche o file nuovi.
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
| `/api/config` | GET | Configurazione in sola lettura |
| `/api/exports` | GET | Elenco export |
| `/api/backups` | GET | Elenco backup |
| `/api/candidates` | GET | File candidati, filtro opzionale `market` |
| `/api/candidates/load` | POST | Contenuto di un file (`{"name": ..., "market": ...}`) |
| `/api/scan` | POST | Avvia scan libri o media per il mercato scelto |
| `/api/scan/status` | GET | Stato, progresso e risultato dello scan |
| `/api/scan/cancel` | POST | Richiede l'annullamento dello scan |
| `/api/export` | POST | Genera export di un mercato (`{"market": "books"}`) |
| `/api/backup` | POST | Crea backup di tutti i database configurati |

Tutte le risposte sono JSON UTF-8. Gli errori hanno forma
`{"error": "..."}` e un codice HTTP coerente (400, 404, 500).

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
runner corretto e che export/backup producano i file attesi. I test usano
`tmp_path` e non toccano `data/`.

Per sviluppare l'interfaccia, modifica i file in
`src/arbitrage/dashboard/static/`. Il server serve file statici con protezione
contro path traversal. La CSP consente stili inline ma non script inline: il
JavaScript va in `app.js`.

## Limiti

- nessuna autenticazione: la dashboard è pensata per uso locale;
- nessuna scrittura di dati economici dalla UI (solo scan, export e backup);
- nessuna logica fiscale o IVA.
- Subito e Libraccio restano non implementati.
