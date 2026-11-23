# Guida sviluppatore

## Stato dell'implementazione

La Fase 2 ha introdotto il package `arbitrage`, lo storage SQLite, la
configurazione centrale e la pipeline libri. La Fase 5 ha aggiunto la pipeline
media e l'isolamento dei registri economici per mercato. Il codice legacy è
stato archiviato in `data/legacy/app/` e non è più operativo: dati, credenziali
e risultati sono stati migrati nella nuova struttura.

```
src/arbitrage/
├── __main__.py                  # python -m arbitrage
├── core/                        # nessun I/O di rete o database
│   ├── config.py                # TOML, percorsi, mercati
│   ├── identifiers.py           # ISBN/EAN
│   ├── models.py                # modelli Pydantic
│   └── economy.py               # formule economiche pure
├── integrations/
│   ├── buyback/                 # base + Momox
│   ├── catalogs/                # cataloghi Medimops (sorgente di EAN)
│   ├── enrichment/              # titolo → ISBN (Google Books/Open Library)
│   ├── marketplaces/            # eBay + Vinted
│   └── net/                     # sessione HTTP e rate limit
├── markets/
│   ├── catalog_harvest.py       # routing Medimops → DB e file del mercato
│   ├── discovery/
│   │   └── scan_runner.py       # secondo scan: run_discovery_scan, DB books condiviso
│   ├── books/
│   │   ├── rules.py             # decisione pura
│   │   ├── valuation.py         # provider → database
│   │   ├── pipeline.py          # orchestrazione
│   │   ├── scan_runner.py       # costruzione e run_scan (CLI + dashboard)
│   │   ├── export.py            # JSON/CSV
│   │   ├── harvest_catalogs.py  # harvester Simone + Open Library
│   │   └── harvest_vinted.py    # reverse search e titolo → ISBN
│   └── media/
│       ├── pipeline.py          # motore unico CD/DVD/giochi + filtro item_type
│       ├── sources.py           # composizione eBay per media
│       └── scan_runner.py       # provider, scraper, regole e run_media_scan
├── storage/
│   ├── database.py              # SQLite condiviso
│   ├── market.py                # schema di mercato
│   ├── business.py              # registro economico di un file
│   ├── business_registry.py     # selezione per mercato + aggregato read-only
│   └── backup.py                # backup consistente con sqlite3.Connection.backup
├── dashboard/
│   ├── service.py             # lettura, filtri, export/backup, routing scan
│   ├── server.py              # HTTP stdlib, API, static
│   └── static/                # index.html, app.js, style.css
├── diagnostics/                 # fixture, replay, metriche
└── cli/                         # parser e comandi

scripts/
├── capture_baseline.py          # cattura live, dati legacy mai sovrascritti
├── replay_baseline.py           # esecuzione offline e diff
└── migrate_legacy.py            # import con dry-run

tests/
├── datasets/books_baseline.txt
├── integration/                 # adapter, pipeline, fixture
└── unit/                        # core, storage, CLI
```

## Eseguire i test

```bash
.venv/bin/python -m pytest
.venv/bin/python -m pytest tests/unit
.venv/bin/python -m pytest tests/integration
.venv/bin/python data/legacy/app/selftest.py
```

Situazione attuale: **192 test pytest raccolti**, selftest **13 OK, 1 SKIP, 0
FAIL**. I test pytest sono offline. Quelli live futuri useranno il marker `live`
e richiederanno un'attivazione esplicita. Il selftest si trova nell'archivio
legacy: `data/legacy/app/selftest.py` (la vecchia cartella
`personal_experiment_1.0/` non esiste più).

`pyproject.toml` dichiara `beautifulsoup4` e `curl-cffi`. L'ambiente corrente
include anche `python-dotenv` e `vinted-scraper`, usati a runtime ma non
dichiarati: se ricrei il venv, installali esplicitamente per gli harvester.

## Come funzionano le fixture

La chiave è SHA-256 di metodo, URL, parametri e body. Gli header non entrano
nella chiave perché token e user agent possono cambiare tra esecuzioni.

- `RecordingSession` inoltra la richiesta reale e salva la risposta.
- `ReplaySession` restituisce la risposta registrata e fallisce se manca.
- token, password, cookie e chiavi API vengono oscurati, inclusi quelli nel
  body JSON;
- il replay usa credenziali fittizie per superare i soli controlli locali.

Vinted usa una libreria che possiede la sessione HTTP: qui la fixture viene
registrata al confine `client.search(params)`. Copriamo quindi parsing,
paginazione e conversione in `Listing`, non il transport HTTP interno.

## Convenzioni di codice

### Confini

- `core/` non fa rete e non apre file o database.
- Gli adapter non conoscono database, regole o export.
- Le regole commerciali sono pure e non persistono nulla.
- La pipeline coordina, ma non contiene formule economiche.
- Un repository viene aperto sul database di un solo mercato.
- `MediaPipeline` non eredita da `BooksPipeline`: condivide solo i moduli
  generici. Un nuovo mercato media è una configurazione, non un nuovo algoritmo.
- Il provider di valutazione è scelto da `build_provider`; la pipeline riceve
  solo `BuybackQuote` e non importa classi concrete di Momox o Medimops.

### Dati

- Prezzi nel database: interi in centesimi (`*_cents`).
- Calcoli economici: `Decimal`, arrotondamento `ROUND_HALF_UP` ai centesimi.
- Ratio: quattro decimali.
- Timestamp: ISO 8601 in UTC.
- Identificatori: sempre normalizzati prima di scrivere.

### Configurazione

- Ogni nuova impostazione non segreta va in `config/arbitrage.toml` e in un
  modello Pydantic in `core/config.py`.
- I segreti restano in variabili d'ambiente.
- Non aggiungere percorsi o soglie direttamente nel codice dei comandi.
- In modalità isolata ogni mercato deve avere `business_database` distinto,
  `pipeline` coerente e, se media, una sezione `[markets.<nome>.media]`.

## Sorgente cataloghi Medimops

Medimops è già integrato come **sorgente di identificatori**, non come provider
di valutazione. Il flusso è:

```
MedimopsCatalogClient → CatalogItem → run_medimops_harvest → database di mercato
                                                          → candidates/<mercato>/medimops.txt
                                                          → (scan2) data/exports/<mercato>/momox_results.json
```

I file `medimops.txt` sono derivati dal DB: `--sync-files` e
`POST /api/harvest/sync-files` li rigenerano senza nuovo crawl.

Punti da modificare:

| Cosa | File |
|---|---|
| Cataloghi, URL e filtro ISBN italiani | `integrations/catalogs/medimops.py::CATALOGS` |
| Parsing HTML, paginazione, retry | `integrations/catalogs/medimops.py` |
| Routing categoria → mercato e salvataggio | `markets/catalog_harvest.py` |
| Opzioni CLI | `cli/harvest.py` |
| Rigenerazione file e export unificato | `markets/catalog_harvest.py::export_candidate_files`, `markets/books/export.py::build_product_results` |
| Controllo dalla dashboard | `dashboard/service.py` + API `/api/harvest*` |
| Ritardi, timeout e retry | `[integrations.medimops]` in `config/arbitrage.toml` |

Per aggiungere un catalogo basta aggiungere un `CatalogTarget` con:

- `key`: identificatore stabile usato dalla CLI;
- `name`: descrizione leggibile;
- `category`: `books`, `music`, `movies` o `games`;
- `market`: nome del mercato configurato (`books`, `cd`, `dvd`, `games`,
  `vinyl`);
- `search_url`: pagina di catalogo Medimops;
- `only_italian_isbn`: filtro opzionale per i libri;
- `min_list_price`: prezzo di listino minimo, scarta prodotti poco redditizi;
- `profit_hint`: euristica di profitto salvata nelle note del candidato.

Sono presenti 10 cataloghi (`games-switch`, `games-ps5`, `games-xbox`,
`music-iron-maiden`, `music-cd-boxset`, `vinyl-schallplatte`, `movies-dvd`,
`movies-blu-ray-box`, `books-italian`, `books-bestseller`).

La categoria `books` deve puntare a un mercato con `pipeline = "books"`; tutte
le altre a un mercato `pipeline = "media"`. La validazione avviene all'avvio e
un abbinamento errato interrompe il comando prima di scrivere.

I test offline usano un client finto e verificano routing, deduplica,
rigenerazione dei file, export unificato e scritture della dashboard; non
chiamano Medimops. Per una prova live controllata:

```bash
.venv/bin/arbitrage harvest medimops games --limit 1 --batch-size 1
```

## Pipeline media e provider di valutazione Medimops

Il motore è unico: `MediaPipeline` riceve `allowed_item_types` e una
configurazione economica. CD, DVD e giochi sono tre istanze diverse dello stesso
codice. Il runner `markets/media/scan_runner.py` assembla:

```
config mercato ──► build_provider ──► BookValuationService
               ├─► build_scrapers ──► EbayMediaSource / Vinted
               ├─► build_rules ─────► BookRules + stime del mercato
               └─► MediaPipeline(database, valuation, scrapers, rules,
                                 allowed_item_types=media.item_types)
```

### Secondo scan (discovery)

`markets/discovery/scan_runner.py` riutilizza `MediaPipeline` con parametri
dedicati. È il comando `arbitrage scan2` (alias `discovery`) ed è anche la
scheda "Scan discovery" della dashboard.

- Per `books` legge `[markets.books.discovery]` e scrive nello **stesso**
  `data/markets/books.db` dello scan legacy. `allow_unknown_item_type = true`
  ammette valutazioni senza `item_type`, come richiesto dai dati reali.
- Per gli altri mercati usa `[markets.<nome>.media]` come fallback; il mercato
  `vinyl` resta fail-closed finché non è verificato con EAN reali.
- Gli export vanno in `data/exports/<mercato>/`, la stessa cartella degli altri
  comandi; per `books` il DB resta condiviso con lo scan legacy.
- La pipeline `markets/books/pipeline.py` non è stata toccata: il gruppo `legacy`
  della CLI richiama gli stessi handler di `value` e `scan`.

Questa parte riguarda un eventuale **provider di riacquisto** Medimops, diverso
dalla sorgente di cataloghi descritta sopra. Oggi la valutazione resta Momox.
Se in futuro Medimops esporrà un'API di riacquisto, il lavoro esterno è
produrre un retriever che risponda a una sola domanda: **quanto paga oggi
Medimops per questo EAN/UPC?** Il contratto da rispettare è
`BuybackProvider` in `integrations/buyback/base.py`:

```python
from arbitrage.core.models import BuybackQuote
from arbitrage.integrations.buyback.base import BuybackProvider

class MedimopsClient(BuybackProvider):
    provider_name = "Medimops"

    def lookup(self, identifier: str) -> BuybackQuote:
        # identifier è già canonico (EAN/UPC/ISBN).
        # Restituire error=... per un errore definitivo, price=None per no_offer.
        return BuybackQuote(
            provider=self.provider_name,
            identifier=identifier,
            price=...,          # Decimal | None
            title=...,
            item_type=...,      # fondamentale per il filtro media
            currency="EUR",
        )
```

Passi di integrazione nel progetto:

1. aggiungere `integrations/buyback/medimops.py` con la classe sopra;
2. aggiungere un ramo `elif name == "medimops"` in
   `markets/media/scan_runner.py::build_provider`;
3. impostare `valuation_provider = "medimops"` in
   `[markets.<nome>.media]` (la configurazione è già letta e validata);
4. aggiungere un test offline con risposte sintetiche e, se disponibili,
   fixture reali;
5. aggiornare `doctor`, documentazione e, se cambia la forma dei dati, lo
   schema `MarketDatabase`.

Non serve toccare `MediaPipeline`, `BookValuationService`, `BookRules`, gli
scraper o la dashboard: ricevono già `BuybackQuote` e non conoscono il provider.
Il filtro `item_type` resta fail-closed, quindi un retriever che non popola
`item_type` produrrà `unknown_item_type` invece di occasioni errate.

### CLI

- Ogni gruppo di comandi ha un modulo in `cli/` con `register(subparsers)` e una
  funzione `handler`.
- Gli errori attesi (`ConfigError`, `MarketplaceError`, `ProviderError`,
  `ValueError`, `OSError`, `sqlite3.Error`) vengono convertiti in un messaggio
  leggibile da `run`.
- I comandi che producono dati supportano `--json` quando ha senso.

## Aggiungere un test

1. Scegli un input rappresentativo e deterministico.
2. Registra la risposta o crea una fixture sintetica minima.
3. Esegui l'adapter reale tramite `ReplaySession`, oppure inietta un client
   finto al confine del modulo.
4. Confronta valori di dominio, non timestamp né ordine degli annunci.
5. Aggiungi un caso negativo: input non valido, `no_offer`, HTTP di errore.
6. Per lo storage, usa sempre `tmp_path`: nessun test deve toccare `data/`.

## Aggiungere un comando o un adapter

1. Definisci il contratto nel modulo corretto (`BuybackProvider`,
   `MarketplaceSource` o funzione pura).
2. Implementa l'adapter senza accedere al database.
3. Registra il comando in `cli/__main__.py`.
4. Aggiungi il test offline.
5. Aggiorna la documentazione e, se cambia i dati, `docs/DATABASE.md`.

## Regole per il refactoring

- `main` non viene toccato senza richiesta.
- Nessun commit, branch o tag senza conferma.
- `test1.py`, la valutazione e gli harvester restano pipeline distinte.
- Una modifica è accettabile se test e replay non peggiorano, salvo differenze
  motivate e documentate.
- I database sono separati per mercato; i componenti condivisi non devono
  contenere riferimenti specifici ai libri.
- Non introdurre logica fiscale finché non viene richiesta.
