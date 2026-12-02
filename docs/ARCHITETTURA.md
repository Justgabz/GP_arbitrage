# Architettura

Questo documento spiega **come è fatto il progetto e come si legge il codice**.
È pensato per essere letto dall'alto verso il basso: prima il modello mentale,
poi i moduli, poi il viaggio di un singolo ISBN attraverso l'intero sistema.
Per i comandi quotidiani vedi [GUIDA_USO.md](GUIDA_USO.md), per lo schema
SQLite vedi [DATABASE.md](DATABASE.md), per le scelte progettuali vedi
[decisioni/ADR.md](decisioni/ADR.md).

## 1. Il modello mentale

Il progetto fa una sola cosa, ripetuta per più mercati: trova un codice
(EAN/ISBN/UPC), chiede quanto vale, cerca quanto costa, decide se conviene e
salva il risultato.

```text
  [1] SCOPRI           [2] VALUTA         [3] CERCA          [4] DECIDI        [5] MOSTRA
  EAN / ISBN      →    Momox         →    eBay / Vinted →    BookRules    →   SQLite + export
  (harvester)          (provider)         (scraper)          (regole pure)    + CLI + dashboard
                            │                   │
                            ▼                   ▼
                     valuations +          listings +
                     valuation_history     search_state
```

| Livello | Domanda a cui risponde | Codice | Dato prodotto |
|---|---|---|---|
| Scoperta | "Quali codici provo?" | `integrations/catalogs/medimops.py`, `markets/books/harvest_*.py` | `harvest_candidates`, file TXT/CSV |
| Valutazione | "Quanto paga Momox?" | `integrations/buyback/momox.py`, `markets/books/valuation.py` | `valuations`, `valuation_history` |
| Ricerca | "A quanto si trova usato?" | `integrations/marketplaces/`, `markets/media/sources.py` | `listings`, `search_state` |
| Decisione | "Il margine basta?" | `markets/books/rules.py`, `core/models.py::Opportunity` | `opportunities` |
| Persistenza e UI | "Dove lo vedo?" | `storage/`, `dashboard/`, `cli/` | DB, export JSON/CSV, pagine web |

**Le tre regole d'oro del codice:**

1. `core/` è puro: modelli, identificatori ed economia non fanno rete né disco.
2. Gli adapter non conoscono database, regole o export: parlano solo in modelli
   (`Candidate`, `BuybackQuote`, `Listing`).
3. Le pipeline coordinano e persistono, ma non contengono formule economiche.

Ogni mercato ha un proprio database di mercato e un proprio registro economico.
Una pipeline riceve sempre e solo il database del suo mercato.

## 2. Struttura del repository

```
config/
└── arbitrage.toml              # unica fonte delle impostazioni non segrete

src/arbitrage/
├── __init__.py, __main__.py    # metadati e `python -m arbitrage`
├── core/                       # senza I/O di rete o database
│   ├── config.py               # TOML → modelli Pydantic, validazione mercati
│   ├── identifiers.py          # normalizzazione e validazione ISBN/EAN/UPC
│   ├── models.py               # Candidate, BuybackQuote, Listing, Opportunity,
│   │                           #   Purchase, Sale, Expense, PropertyBag
│   └── economy.py              # COGS, margine, utile, ROI, report mensili
├── integrations/
│   ├── buyback/
│   │   ├── base.py             # contratto BuybackProvider + ProviderError
│   │   └── momox.py            # MomoxClient: lookup → BuybackQuote
│   ├── catalogs/
│   │   └── medimops.py         # CATALOGS, parsing HTML/JSON-LD, paginazione
│   ├── enrichment/
│   │   └── title_lookup.py     # titolo → ISBN (Google Books / Open Library)
│   ├── marketplaces/
│   │   ├── ebay.py             # Browse API, OAuth, ISBN dai dettagli
│   │   └── vinted.py           # client Vinted iniettabile
│   └── net/
│       ├── http.py             # MarketplaceScraper, UA rotation, delay
│       └── rate_limit.py       # AdaptiveDelay (backoff esponenziale)
├── markets/
│   ├── catalog_harvest.py      # routing Medimops → mercato + file candidati
│   ├── discovery/
│   │   └── scan_runner.py      # run_discovery_scan: secondo scan, DB books condiviso
│   ├── books/
│   │   ├── valuation.py        # identificatori → quotazioni salvate
│   │   ├── rules.py            # soglie e CostEstimates (funzioni pure)
│   │   ├── pipeline.py         # BooksPipeline: orchestrazione dello scan
│   │   ├── scan_runner.py      # run_scan, usato da CLI e dashboard
│   │   ├── export.py           # 6 file JSON/CSV leggibili
│   │   ├── harvest_catalogs.py # harvester Simone + Open Library
│   │   └── harvest_vinted.py   # reverse search Vinted e titolo → ISBN
│   └── media/
│       ├── pipeline.py         # MediaPipeline: stesso motore + filtro item_type
│       ├── sources.py          # EbayMediaSource (senza categoria libri implicita)
│       └── scan_runner.py      # build_provider/scrapers/rules + run_media_scan
├── storage/
│   ├── database.py             # connessione SQLite condivisa
│   ├── market.py               # schema e repository di un mercato
│   ├── business.py             # acquisti, vendite, spese, report di un file
│   ├── business_registry.py    # selezione per mercato + aggregato read-only
│   └── backup.py               # backup consistente con sqlite3.Connection.backup
├── dashboard/
│   ├── service.py              # letture, filtri, export, backup, routing scan
│   ├── server.py               # http.server + API JSON
│   └── static/                 # index.html, app.js, style.css
├── diagnostics/
│   ├── fixtures.py             # registrazione/replay HTTP e sanitizzazione
│   ├── metrics.py              # riepiloghi e diff degli snapshot
│   └── vinted_fixtures.py      # fixture al confine del client Vinted
└── cli/
    ├── __main__.py             # parser, doctor, bench, gestione errori
    ├── common.py               # caricamento config e .env
    ├── db.py                   # init, status, import legacy, backup
    ├── books.py, media.py      # value e scan con guardia sul tipo di mercato
    ├── harvest.py              # vinted, catalogs, medimops
    ├── business.py             # purchase, sale, expense, report
    └── dashboard.py            # avvio del server locale

scripts/                        # cattura baseline, replay, confronto, migrazione
tests/                          # unit (core/storage/CLI) e integration (adapter/pipeline)
data/                           # ignorato da Git: DB, export, baseline, fixture, legacy
```

Il codice storico è conservato in `data/legacy/app/`: non è più il percorso
operativo, ma viene ancora usato da `scripts/compare_pipelines_offline.py` per
il confronto con la nuova pipeline.

## 3. Responsabilità dei moduli, nel dettaglio

### `core/` — il linguaggio comune

- `identifiers.py::normalize_identifier` accetta ISBN-10/13, EAN e UPC,
  verifica il checksum e restituisce la forma canonica (oppure `None`). È il
  primo filtro su ogni input: righe non valide vengono saltate, non salvate.
- `models.py` definisce i confini tra i moduli. `BuybackQuote.status` è una
  proprietà calcolata: `offer` se c'è un prezzo, `no_offer` se il provider ha
  risposto ma non offre, `error` se la chiamata è fallita. `Opportunity`
  calcola da sola `total_cost`, `gross_margin`, `net_margin` e `ratio`.
- `economy.py` contiene le formule reali (`calculate_sale`, `build_report`,
  `monthly_series`) usate sia dalla CLI sia dalla dashboard. Prezzi in
  centesimi nel database, calcoli in `Decimal` con `ROUND_HALF_UP`.

### `integrations/` — il confine con il mondo esterno

- `buyback/base.py::BuybackProvider` è il contratto: `lookup(identifier) →
  BuybackQuote`. Aggiungere un nuovo compratore significa implementare questo
  metodo, non toccare le pipeline.
- `buyback/momox.py::MomoxClient.lookup` chiama l'endpoint configurato, usa
  `AdaptiveDelay` e converte gli status del provider: `rejected`, `no_offer`,
  `product_error` e `not_found` diventano `no_offer`; risposte senza prezzo
  sono ancora classificate come `error` (gap noto, vedi §11).
- `marketplaces/ebay.py::EbayBrowseScraper` ottiene il token OAuth, cerca per
  ISBN con `require_isbn=True` e, quando serve, recupera l'ISBN dai dettagli
  dell'oggetto. `find()` è l'adattamento alla pipeline.
- `marketplaces/vinted.py::VintedBrowseScraper.search` restituisce `Listing`
  normalizzati. La sessione HTTP è iniettabile: i test sostituiscono il
  confine `client.search(params)` con una fixture.
- `net/http.py::MarketplaceScraper` centralizza sessione `curl_cffi`, rotazione
  degli User-Agent e pausa tra richieste. `net/rate_limit.py::AdaptiveDelay`
  raddoppia il ritardo su errore (`slow_down`) e lo recupera gradualmente
  (`speed_up`), con jitter.

### `markets/` — le pipeline

- `BookValuationService` (`books/valuation.py`) fa una cosa sola: legge i
  candidati, riusa le valutazioni recenti, chiama il provider per i nuovi e
  scrive su `valuations` + `valuation_history`. Non cerca annunci e non
  calcola margini.
- `BookRules` (`books/rules.py`) è puro: scarta valute diverse, applica la
  soglia di margine lordo e usa `CostEstimates` solo per mostrare il margine
  netto previsto. La soglia di selezione resta il lordo (ADR-005).
- `BooksPipeline` (`books/pipeline.py`) orchestra valutazione → ricerca →
  regole → salvataggio → export e produce un `ScanReport` con i conteggi.
- `MediaPipeline` (`media/pipeline.py`) è lo stesso motore con un filtro in più
  su `item_type` e conteggi dedicati (`unknown_item_type`,
  `wrong_item_type`). Non eredita da `BooksPipeline`. L'opzione
  `allow_unknown_item_type` (default `False`) lo rende fail-open solo dove
  richiesto.
- `discovery/scan_runner.py` è il secondo scan: riutilizza `MediaPipeline` con
  `allow_unknown_item_type` preso dalla configurazione. Per `books` usa una
  sezione `[markets.books.discovery]` dedicata e scrive nello **stesso**
  `books.db` dello scan legacy, condividendo `data/exports/books/`. La pipeline
  `books/pipeline.py` resta invariata.
- I `scan_runner.py` sono il punto di assemblaggio: convertono la
  configurazione in oggetti concreti (provider, scraper, regole, directory di
  export) e sono usati sia dalla CLI sia dalla dashboard, così le due
  interfacce non duplicano logica.

### `storage/` — la persistenza

- `MarketDatabase` apre un solo file SQLite e offre metodi per valutazioni,
  storico, annunci, occasioni, candidati di raccolta e stato delle ricerche.
  Ogni scrittura di una valutazione produce anche una riga in
  `valuation_history`.
- `BusinessDatabase` gestisce acquisti, vendite e spese di **un** file. Gli ID
  sono locali: una vendita può essere riconciliata solo con un acquisto dello
  stesso registro.
- `BusinessRegistry` seleziona il registro del mercato o, senza `--market`,
  somma i registri esistenti in sola lettura. Non crea un database comune.
- `backup.py` usa `sqlite3.Connection.backup`, quindi produce copie coerenti
  anche con file `-wal` e `-shm`.

### `dashboard/`, `diagnostics/`, `cli/`

- La dashboard è un server `http.server` con SPA statica. `service.py` apre i
  DB consultati con `mode=ro` e `PRAGMA query_only = ON` dopo aver verificato
  `Path.is_file()`: guardare una pagina non crea file. Scrivono solo Export,
  Backup, Scan, Harvester (ognuno in un thread, con lock e richiesta di annullo)
  e la registrazione di movimenti generici entrata/uscita dalla scheda Business,
  che usa gli stessi modelli della CLI senza mostrare i dettagli avanzati.
  Le schede operative sono Scan legacy, Scan
  discovery, Harvester e Business.
- `diagnostics/fixtures.py` calcola la chiave di una richiesta come SHA-256 di
  metodo, URL, parametri e body (non degli header, così token diversi non
  cambiano la chiave) e oscura segreti prima di salvare. `metrics.py` confronta
  snapshot per stato, prezzo e metadati.
- `cli/__main__.py` registra i gruppi di comandi e traduce le eccezioni attese
  in messaggi leggibili. `--config` (o `ARBITRAGE_CONFIG`) permette di usare
  una configurazione isolata.

## 4. Il viaggio di un ISBN in uno scan

Questo è il percorso esatto eseguito da `arbitrage legacy scan` (alias storico:
`arbitrage scan`, libri), `arbitrage media scan` (CD/DVD/giochi) e
`arbitrage scan2` (discovery, tutti i mercati). Le pipeline differiscono solo
al punto 5: lo scan2 usa `MediaPipeline` e, per i libri, il DB condiviso.

1. **Input.** Il runner riceve testo (CLI: file riga per riga; dashboard:
   textarea). `parse_candidates_text()` / `read_candidates()` saltano righe
   vuote, commenti `#` e identificatori non validi, gestiscono il formato
   `EAN | Titolo` e deduplicano. Output: `Candidate(identifier, title)`.
2. **Assemblaggio.** `run_scan()` / `run_media_scan()` / `run_discovery_scan()`
   carica `.env`, apre il DB del mercato, costruisce `MomoxClient` con ritardi e
   retry configurati, sceglie gli scraper abilitati, crea `BookRules` con la
   soglia e le stime del mercato e decide la directory di export
   (`data/exports/<mercato>` per tutti i runner). Se non c'è nessuno scraper,
   si ferma prima di chiamare la rete.
3. **Valutazione.** `evaluate_many()` controlla `get_valuation()`: se esiste
   già un'offerta o un `no_offer` e non è stato chiesto `--reevaluate`, riutilizza
   il dato (`reused`); un `error` viene saltato senza `--retry-errors`. Negli
   altri casi chiama `provider.lookup()` e scrive `upsert_valuation()`, che
   aggiorna `valuations` e aggiunge una riga a `valuation_history`. Un errore
   temporaneo non sovrascrive un'offerta già nota.
4. **Primo filtro.** `is_valuable()` applica `min_buyback_price` (6,50 € per i
   libri, 8,00 € per i media). Sotto soglia: `below_threshold`, niente ricerca.
5. **Filtro di tipo.** Per i libri `_is_book()` accetta solo `book`, tipo
   vuoto o assente. Per i media `MediaPipeline` accetta solo i
   `item_types` configurati: tipo vuoto → `unknown_item_type`, tipo non
   consentito → `wrong_item_type`. In entrambi i casi la valutazione resta
   salvata, ma non parte alcuna ricerca (fail-closed). Lo scan discovery
   mantiene questo comportamento tranne dove `allow_unknown_item_type = true`
   (attivo per i libri, i cui `item_type` reali sono spesso assenti); il
   mercato `vinyl` resta fail-closed finché non è verificato con EAN reali.
6. **Ricerca annunci.** `searched_marketplaces()` dice quali scraper sono già
   stati usati per quell'identificatore; vengono interrogati solo quelli
   mancanti (o tutti con `--force`). Ogni `scraper.find()` produce `Listing`,
   che finiscono in `listings` con chiave `(identifier, url)` e timestamp
   `first_seen_at` / `last_seen_at`; `mark_searched()` aggiorna `search_state`.
   Se la ricerca era già stata fatta, si riusano gli annunci salvati.
7. **Regole.** Per ogni annuncio `BookRules.evaluate()` verifica la valuta,
   calcola `buyback_price − buy_price` e accetta solo se il margine lordo
   supera `min_gross_margin` (4,00 €). Le stime di spedizione, fee e packaging
   servono solo al margine netto previsto.
8. **Salvataggio.** `replace_opportunities()` sostituisce in blocco le
   occasioni del singolo identificatore, così non restano risultati vecchi.
   Il report ordina per `ratio`, poi per margine lordo decrescente.
9. **Export e riepilogo.** `export_market()` scrive sei file nella directory
   del mercato (`valuations.json/.csv`, `listings.csv`,
   `opportunities.json/.csv`, `summary.json`) come fotografia del DB. Il
   `ScanResult` finale contiene DB usato, conteggi, occasioni e percorsi degli
   export; la CLI lo stampa, la dashboard lo mostra a fine scansione.

Il tracciamento "già cercato" è la chiave del risparmio: ripetere uno scan non
rifiuta le richieste eBay/Vinted già fatte, a meno di `--force`. `--reevaluate`
e `--retry-errors` controllano invece le chiamate Momox.

## 5. Libri e media: cosa cambia davvero

| Aspetto | Libri (`BooksPipeline`) | Media (`MediaPipeline`) |
|---|---|---|
| Mercati | `books` | `cd`, `dvd`, `games` |
| DB | `data/markets/books.db` | un file per mercato |
| Provider | Momox | Momox (punto di estensione in `build_provider`) |
| Filtro articolo | tipo `book` o vuoto | `item_types` del mercato, fail-closed |
| eBay | adapter libri, `require_isbn=True`, categoria configurata | `EbayMediaSource`, `require_isbn=False`, categoria/condizione del mercato |
| Soglia offerta | 6,50 € | 8,00 € |
| Regole | `BookRules`, margine lordo 4,00 € | le stesse formule, parametri del mercato |
| Conteggi extra | `not_book` | `wrong_item_type`, `unknown_item_type` |

Non esiste un "algoritmo giochi": `games` è una configurazione con
`item_types = ["game", "videogame"]`, verificata su EAN reali. CD e DVD hanno
`item_types = ["cd"]` e `["dvd"]` e la configurazione avvisa esplicitamente
che i tipi restituiti da Momox vanno verificati su EAN reali prima di fidarsi.

## 6. Le sorgenti di identificatori

La scoperta è volutamente separata dalla valutazione: un harvester può essere
rotto senza bloccare gli scan.

| Comando | Codice | Dove scrive | Caratteristiche |
|---|---|---|---|
| `harvest medimops` | `integrations/catalogs/medimops.py` + `markets/catalog_harvest.py` | `harvest_candidates` del mercato + `data/candidates/<mercato>/medimops.txt` | 10 cataloghi in 5 mercati: giochi (`games-switch`, `games-ps5`, `games-xbox`), musica/vinili (`music-iron-maiden`, `music-cd-boxset`, `vinyl-schallplatte`), film (`movies-dvd`, `movies-blu-ray-box`), libri (`books-italian`, `books-bestseller`). Parsing HTML/JSON-LD, deduplica, `min_list_price` e `profit_hint`, `Ctrl+C` salva il già raccolto, file derivato dal DB e rigenerabile con `--sync-files`. Gestibile anche dalla dashboard |
| `harvest catalogs` | `markets/books/harvest_catalogs.py` | `data/estrazione_libri/isbn_potenziali.{csv,txt}` | cataloghi Simone + Open Library, filtro sul prezzo di listino, checkpoint per riprendere, export atomico con file temporaneo |
| `harvest vinted` | `markets/books/harvest_vinted.py` + `integrations/enrichment/title_lookup.py` | `data/estrazione_libri/isbn_potenziali.txt`; in `--mode evaluate` anche `books.db` e l'archivio JSON legacy | reverse search dei titoli, risoluzione titolo → ISBN con Google Books/Open Library e cache, pagine dettaglio disattivate di default (causa di 429) |

Medimops scrive oggi nella tabella `harvest_candidates` di tutti e cinque i
mercati; gli altri due harvester usano ancora i file TXT/CSV storici come
registro grezzo. I file `medimops.txt` sono derivati dal DB e rigenerabili con
`harvest medimops --sync-files` oppure `POST /api/harvest/sync-files`.

Ogni harvester, oltre al proprio output, registra i codici nuovi nel registro
trasversale `data/registry/codes.db` tramite `arbitrage.registry`. Il modulo
`registry/codes.py` è l'unico punto di scrittura; `registry/sync.py` riallinea
il registro dalle fonti già esistenti e applica il triage. Dettagli in
[GESTIONE_CODICI.md](GESTIONE_CODICI.md).

## 7. Dati e isolamento

| Tabella | Contenuto | Ciclo di vita |
|---|---|---|
| `valuations` | stato corrente di ogni identificatore | aggiornata a ogni valutazione |
| `valuation_history` | una riga per ogni scrittura | append-only, usata per ricostruire il tempo |
| `listings` | annunci eBay/Vinted | aggiornati per coppia `(identifier, url)` |
| `search_state` | coppie `(identifier, marketplace)` già interrogate | usata per riprendere gli scan |
| `opportunities` | occasioni calcolate | sostituite in blocco per identificatore |
| `harvest_candidates` | codici scoperti non ancora valutati | deduplicati per identificatore |
| `purchases`, `sales`, `expenses` | transazioni reali | nei registri `data/business/<mercato>.db` |

Ogni mercato ha una coppia di file (`data/markets/<mercato>.db` e
`data/business/<mercato>.db`). L'unica eccezione è `data/markets/books.db`:
è condiviso dallo scan legacy e dallo scan discovery, così i libri provenienti
da Medimops non generano un database parallelo. La configurazione rifiuta
comunque due mercati distinti che puntano allo stesso DB. L'aggregato globale
di report e dashboard è un calcolo in sola lettura sugli ID locali di ogni
registro.

Gli export non sono una seconda fonte di verità: si rigenerano dal DB con
`arbitrage legacy value` / `arbitrage legacy scan` / `arbitrage scan2` /
`arbitrage media ...` (oppure con i pulsanti della dashboard). L'export operativo
di ogni mercato vive in `data/exports/<mercato>/` e contiene sette file, incluso
`momox_results.json`, costruito da `markets/books/export.py::build_product_results`
per tutti i mercati. `momox_results.json` usa un oggetto `results` indicizzato
per identificatore e unisce valutazione, listing degli scraper, opportunità e
candidato Medimops. Non esiste più una copia in `data/exports/discovery/`: anche
`scan2` aggiorna direttamente `data/exports/<mercato>/`. Ogni file viene scritto
in modo atomico tramite un file temporaneo e `os.replace`.

## 8. Configurazione e segreti

`config/arbitrage.toml` è l'unica fonte delle impostazioni non segrete ed è
letto da modelli Pydantic in `core/config.py`, che validano:

- `pipeline = "books" | "media"` coerente con il comando usato;
- presenza della sezione `[markets.<nome>.media]` per i mercati media;
- `business_database` diverso per ogni mercato in modalità isolata;
- percorsi risolti dalla radice del progetto;
- abbinamento corretto tra catalogo Medimops e tipo di mercato.

Token e credenziali restano in `.env` alla radice, caricati con `python-dotenv`
(in modo opzionale) e mai stampati: `doctor` mostra solo se una variabile è
presente. `.gitignore` esclude `data/`, `.env` e gli artefatti dei test.

Dipendenze dichiarate in `pyproject.toml`: `beautifulsoup4` e `curl-cffi`
(Python ≥ 3.11). Nell'ambiente sono presenti anche `python-dotenv` e
`vinted-scraper`, che oggi sono importati a runtime ma non dichiarati: da
tenere presente se si ricrea l'ambiente da zero.

## 9. Dashboard

`arbitrage dashboard` avvia `http.server` su `127.0.0.1:8765` e serve una SPA
in `dashboard/static/`. API principali:

| Endpoint | Uso |
|---|---|
| `/api/summary`, `/api/config` | panoramica mercati/economia e configurazione in sola lettura |
| `/api/valuations`, `/api/opportunities`, `/api/business` | tabelle filtrabili per mercato, stato, canale |
| `/api/candidates`, `/api/candidates/load` | scelta del file di input per uno scan |
| `/api/scan`, `/api/scan/status`, `/api/scan/cancel` | scan in background, progresso, annullo |
| `/api/harvesters`, `/api/harvest/status`, `/api/harvest`, `/api/harvest/cancel`, `/api/harvest/sync-files` | tre harvester selezionabili, crawl in background e rigenerazione file candidati Medimops |
| `/api/export`, `/api/backup`, `/api/exports`, `/api/backups` | scritture esplicite e elenchi |

La scelta del motore avviene in `DashboardService`: se
`options.pipeline == "discovery"` richiama `run_discovery_scan`, altrimenti
mantiene il comportamento storico (`run_scan` per `books`, `run_media_scan` per
`media`). Sono gli stessi runner usati dalla CLI. Tutti i DB vengono aperti in
sola lettura; un solo scan e un solo harvester alla volta.

## 10. Test e baseline

- **211 test pytest**, tutti offline (nessuna rete né credenziale); il marker
  `live` è disponibile ma disattivato di default.
- `diagnostics/fixtures.py` registra e riproduce le risposte HTTP con chiavi
  SHA-256 e dati sensibili oscurati.
- `scripts/capture_baseline.py` cattura lo snapshot; `replay_baseline.py`
  verifica zero regressioni; `compare_new_vs_baseline.py` e
  `compare_pipelines_offline.py` confrontano adapter e pipeline vecchia/nuova.
- Il confronto end-to-end copre solo i due ISBN per cui esistono fixture
  eBay/Vinted; gli altri 9 ISBN sopra soglia hanno solo la valutazione Momox.

Dettagli e limiti in [BASELINE.md](BASELINE.md).

## 11. Cosa non è ancora implementato

- Subito: adapter presente (`integrations/marketplaces/subito.py`) e collegato
  a CLI, runner e dashboard; resta da validare su annunci reali.
- Libraccio: servono il flusso autenticato e una decisione sull'automazione.
- Vinted 406: il comportamento è documentato ma non gestito con retry mirato.
- Triage ISBN (stati `dormant`, `next_review_at`, coda attiva, esperimento
  sulla cadenza, rischio condizione e canali di recupero): descritto in
  [PIANO_analisi_mercato.md](../PIANO_analisi_mercato.md), non ancora in codice.
- `MomoxClient` classifica ancora la risposta "no price" senza status come
  `error`, benché il piano chieda `no_offer`; i 3.399 record storici sono già
  stati riclassificati nel DB.
- Tipi `item_type` di CD/DVD/vinili da verificare con EAN reali; il mercato
  `vinyl` e la pipeline media restano fail-closed.
- Transazioni economiche: registrabili dalla dashboard e da CLI; la UI non
  supporta ancora modifiche o cancellazioni.
- Nessuna logica fiscale.

## 12. Fasi di lavoro

- **Fase 0 — completata:** baseline, fixture, replay, pytest, guide.
- **Fase 1 — completata:** analisi, piano, registro economico senza fiscalità.
- **Fase 2 — completata:** package, storage, configurazione, pipeline libri,
  adapter, CLI, test e documentazione.
- **Fase 3 — da autorizzare:** audit scraper, Subito, Libraccio, Vinted 406.
  Gli harvester sono già stati migrati come moduli, ma il resto è aperto.
- **Fase 4 — completata in locale:** dashboard stdlib, accesso read-only,
  export e backup.
- **Fase 5 — architettura completata:** motore media unico, registri economici
  separati, CLI `media`, routing della dashboard e raccolta Medimops. Resta la
  verifica sul campo dei tipi CD/DVD/vinili.
- **Due scan — completati:** alias `legacy` senza toccare gli handler storici e
  nuovo `scan2` (discovery) per tutti i mercati. Libri discovery nello stesso
  `books.db`, export per mercato condivisi, harvester gestibili dalla dashboard.

Ogni fase richiede conferma prima di passare alla successiva.

## 13. Come estendere il sistema

| Vuoi aggiungere... | Tocca | Non toccare |
|---|---|---|
| un provider di riacquisto | `integrations/buyback/<nome>.py` con `BuybackProvider`, poi il ramo in `build_provider` (media) o l'equivalente libri | pipeline, regole, dashboard |
| un mercato media | una sezione `[markets.<nome>]` in `config/arbitrage.toml` con `pipeline = "media"`, DB dedicati, `item_types`, stime | `MediaPipeline` |
| uno scraper marketplace | una classe con `marketplace_name` e `find(identifier, limit)`, più la costruzione nei runner | `BookRules`, storage |
| un catalogo di EAN | un `CatalogTarget` in `CATALOGS` e, se serve, il parsing in `medimops.py` | il routing in `catalog_harvest.py` |
| una tabella o una colonna | `storage/market.py::SCHEMA` + `docs/DATABASE.md` + test con `tmp_path` | i file `data/` reali |
