# Database

Il progetto usa SQLite locale. Ci sono due tipi di file, con responsabilità
diverse, e in modalità isolata ogni mercato ha una coppia di file. L'unica
eccezione è `books.db`: è condiviso dallo scan legacy e dallo scan discovery,
così i libri trovati su Medimops non creano un database parallelo.

```
data/
├── markets/
│   ├── books.db          # TUTTI i libri: scan legacy + discovery
│   ├── cd.db             # pipeline media
│   ├── dvd.db            # pipeline media
│   ├── games.db          # pipeline media
│   └── vinyl.db          # pipeline media (vinili)
├── business/
│   ├── books.db          # economia dei libri
│   ├── cd.db             # economia dei CD
│   ├── dvd.db            # economia dei DVD
│   ├── games.db          # economia dei videogiochi
│   └── vinyl.db          # economia dei vinili
├── candidates/<mercato>/ # file EAN/UPC opzionali
├── exports/
│   ├── books/            # JSON e CSV leggibili (libri)
│   ├── cd/
│   ├── dvd/
│   ├── games/
│   └── vinyl/
└── legacy/               # copie di sicurezza dei dati importati
```

I percorsi sono configurabili in `config/arbitrage.toml`. Se sono relativi,
vengono risolti dalla radice del repository. `data/` è esclusa da Git.

## Perché separati

- Un database per mercato evita che una pipeline libri o media possa leggere o
  modificare dati di un altro mercato.
- Anche l'economia è separata per mercato. Gli ID acquisto e vendita sono
  locali al file: una vendita può essere collegata solo a un acquisto dello
  stesso registro.
- L'aggregato globale di report e dashboard è calcolato in sola lettura,
  sommando i registri esistenti. Non viene creato alcun file condiviso e non
  vengono copiate righe.
- Lo schema del mercato è condiviso tra libri, CD, DVD e giochi; i dati no.

## Database di mercato (`books.db`)

### `valuations`

Stato corrente di ogni identificatore valutato.

| Colonna | Significato |
|---|---|
| `identifier` | ISBN/EAN canonico, chiave primaria |
| `provider` | Servizio di riacquisto, oggi `Momox` |
| `status` | `offer`, `no_offer` o `error` |
| `price_cents` | Prezzo in centesimi interi |
| `title`, `item_type`, `description` | Metadati del provider |
| `demand_rating`, `warehouse_status` | Indicatori del provider |
| `currency` | Valuta, oggi `EUR` |
| `checked_at` | Ultima verifica |
| `error` | Messaggio dell'ultimo errore |

### `valuation_history`

Una riga per ogni scrittura di `valuations`. Serve a ricostruire come è
cambiata una valutazione senza perdere lo stato precedente.

### `listings`

Annunci trovati su eBay/Vinted. La chiave unica è `(identifier, url)`: lo stesso
annuncio non viene duplicato, ma prezzo e data di ultima vista vengono
aggiornati.

### `opportunities`

Occasioni calcolate dalle regole del mercato. Vengono **sostituite** in blocco
per ogni identificatore a ogni scansione, così non restano occasioni vecchie.
Contiene margine lordo e netto previsti, non transazioni reali.

### `harvest_candidates`

Identificatori scoperti dai cataloghi o da ricerche inverse, in attesa di
valutazione. La colonna `source` distingue la provenienza (`medimops`, harvester
libri, import manuale). La chiave primaria è l'identificatore, quindi lo stesso
codice non viene duplicato.

`arbitrage harvest medimops` scrive qui i codici trovati; i file
`data/candidates/<mercato>/medimops.txt` sono un export derivato dalla tabella,
nel formato `EAN | Titolo` accettato da `arbitrage scan2` (discovery, per tutti i
mercati), `arbitrage legacy value` e `arbitrage media value`.

### `search_state`

Coppie `(identifier, marketplace)` già interrogate. Permette di riprendere una
scansione senza ripetere richieste inutili. `--force` ignora questo stato.

## Database economico (`data/business/<mercato>.db`)

Ogni mercato ha il proprio file con lo stesso schema. I nomi delle tabelle e
delle colonne non cambiano: cambia solo il file aperto.

### `purchases`

Acquisto reale: quantità, costo unitario, spedizione e altre spese. Il costo
sbarcato è calcolato, non memorizzato, per evitare valori duplicati.

### `sales`

Vendita reale: prezzo, spedizione addebitata, commissioni, spedizione pagata,
altre spese, stato. Può riferirsi a un acquisto (`purchase_id`) oppure indicare
un costo (`cost_basis`), mai entrambi.

### `expenses`

Spese operative del mercato a cui appartiene il file. In modalità isolata il
comando richiede o attribuisce sempre una spesa a un mercato: non esistono più
spese duplicate automaticamente su tutti i mercati. Il campo `market` resta
nullable per compatibilità dello schema e per il vecchio registro globale.

Le formule e il significato dei totali sono in
[GESTIONE_BUSINESS.md](GESTIONE_BUSINESS.md).

## Prezzi e arrotondamenti

- I prezzi sono salvati come **centesimi interi** (`price_cents`), così non
  esistono errori di virgola mobile nel database.
- I calcoli economici usano `Decimal` e arrotondano ai centesimi con
  `ROUND_HALF_UP`.
- I ratio (ROI, margine percentuale) sono arrotondati a quattro decimali.

## Registro dei codici (`data/registry/codes.db`)

Indice trasversale di tutti gli ISBN/EAN, di qualunque mercato e fonte. Non
contiene prezzi e non sostituisce i database di mercato: ne è il registro di
identità e di stato. Procedure e regole in [GESTIONE_CODICI.md](GESTIONE_CODICI.md).

| Tabella | Contenuto |
|---|---|
| `identifiers` | Una riga per codice: `identifier` (chiave), `market`, `markets`, `title`, `sources`, `first_seen_at`, `last_seen_at`, `state`, `next_review_at`, `discarded_reason`, `notes` |
| `code_events` | Storia append-only: `discovered` alla scoperta, `triaged` a ogni cambio di stato, con motivo |
| `source_files` | Manifest dei file importati, con SHA-256, righe e codici |

Gli stati sono `new`, `candidate`, `watch`, `dormant`, `no_offer`, `error` e
`discarded`. Le importazioni e gli harvester non modificano mai `state`,
`next_review_at` e `discarded_reason`.

## Comandi

```bash
# Crea o aggiorna tutti i database di mercato e i registri economici
.venv/bin/arbitrage db init --all

# Solo un mercato
.venv/bin/arbitrage db init --market cd

# Conteggi e stato
.venv/bin/arbitrage db status
.venv/bin/arbitrage db status --market cd --json

# Anteprima dell'import legacy, senza scrivere
.venv/bin/arbitrage db import-legacy --dry-run

# Import reale nel mercato libri
.venv/bin/arbitrage db import-legacy
```

Con `--all` viene stampato un riepilogo JSON; senza `--market` viene usato il
mercato predefinito. L'import legacy è consentito solo su un mercato con
`pipeline = "books"`.

## Import dei dati storici

`import_legacy_results` legge `momox_results.json` e scrive nel database del
mercato libri. Il file originale non viene modificato.

L'import è una singola transazione: o entra tutto, o non entra nulla. I record
malformati vengono contati in `skipped` e non interrompono gli altri.

Verifica eseguita sul file storico:

| Voce | Valore |
|---|---|
| Record importati | 6.098 |
| Offerte | 2.699 |
| Senza offerta | 3.399 |
| Errori | 0 |
| Identificatori con ricerche precedenti | 482 |
| Annunci memorizzati | 11.143 su 11.809 rilevati |
| Esito | Conteggi di stato coincidenti |

La differenza sugli annunci è attesa: lo stesso URL può comparire sia in
`listings` sia in `best_listings`, e la chiave unica lo memorizza una sola
volta.

Per rieseguire il confronto:

```bash
.venv/bin/python scripts/migrate_legacy.py --dry-run
.venv/bin/python scripts/migrate_legacy.py
```

## Export

`arbitrage legacy value`, `arbitrage legacy scan`, `arbitrage media value`,
`arbitrage media scan` e `arbitrage scan2` scrivono nella directory del mercato:

- libri: `data/exports/books/`;
- media e discovery: `data/exports/<mercato>/`, ad esempio `data/exports/cd/`.

Non esiste più una directory `discovery/`: `scan2` aggiorna direttamente
l'export del mercato. Per i libri il database resta lo stesso dello scan legacy
(`data/markets/books.db`).

Contengono gli stessi file:

- `valuations.json` / `valuations.csv`
- `listings.csv`
- `opportunities.json` / `opportunities.csv`
- `summary.json`

Gli export sono una fotografia leggibile del database, non una seconda fonte di
verità. Per modificare i dati si usa il database, poi si riesporta.

## Backup e ripristino

`arbitrage db backup` usa l'API `sqlite3.Connection.backup` e produce una copia
consistente anche in presenza dei file `-wal` e `-shm`. In modalità isolata ogni
file ha un nome univoco: `<mercato>-market` e `<mercato>-business`. La
destinazione predefinita è
`data/backups/<mercato>-<tipo>-{YYYYMMDDTHHMMSSZ}.db`.

```bash
.venv/bin/arbitrage db backup
.venv/bin/arbitrage db backup --output /percorso/backup --json
```

La dashboard apre i database in sola lettura (`mode=ro` + `PRAGMA query_only`)
e non li crea se mancanti: controlla `Path.is_file()` prima di aprire. Per
backup manuali con il programma fermo, copia i file `.db` insieme ai `-wal` e
`-shm` solo se non ci sono connessioni attive.
