# GP Arbitrage

Progetto locale per arbitraggio di libri e media (CD, DVD, videogiochi):
ricerca EAN/UPC, valutazione Momox, confronto con annunci eBay/Vinted, report
delle occasioni e registro economico di acquisti, vendite e spese.

> **Stato:** Fasi 0, 1, 2, 4 (dashboard locale) e 5 (architettura media)
> completate. Esistono **due scan**: lo scan *legacy*, che è la pipeline libri
> storica invariata sui ~10.000 ISBN degli harvester, e lo scan *discovery*,
> dedicato a libri, CD, vinili, DVD e videogiochi presi da Medimops. I libri di
> entrambi gli scan finiscono nello **stesso `data/markets/books.db`**. Medimops
> è solo una **sorgente di EAN/ISBN**: la valutazione resta affidata a Momox.

## Cosa funziona oggi

| Componente | Responsabilità |
|---|---|
| `arbitrage legacy scan` | **Scan legacy**: pipeline libri storica invariata (alias: `arbitrage scan`) |
| `arbitrage legacy value` | Solo valutazione Momox dei libri (alias: `arbitrage value`) |
| `arbitrage scan2` | **Scan discovery**: libri, CD, vinili, DVD e giochi da Medimops (alias: `arbitrage discovery`) |
| `arbitrage media` | Pipeline media storica: `value` e `scan` per CD, DVD, videogiochi |
| `arbitrage harvest medimops` | Scopre EAN/ISBN dai cataloghi Medimops e li salva per mercato |
| `arbitrage business` | Acquisti, vendite, spese, report e ROI per mercato |
| `arbitrage db` | Inizializzazione, stato, import e backup dei dati |
| `arbitrage codes` | Registro trasversale dei codici: `sync`, `triage`, `status`, `export` |
| `arbitrage dashboard` | Dashboard con Scan legacy, Scan discovery, Harvester e registro Business |
| `arbitrage doctor` | Controllo di import e credenziali |
| `arbitrage bench` | Riepilogo e confronto degli snapshot |

Il codice legacy è stato archiviato in `data/legacy/app/` e non è più operativo:
dati, credenziali e risultati sono stati migrati nella nuova struttura.

## Installazione

Dalla radice del repository, usando il virtual environment già presente:

```bash
.venv/bin/python -m pip install -e '.[dev]'
```

Verifica rapida:

```bash
.venv/bin/python -m pytest
.venv/bin/arbitrage doctor
```

I 211 test sono offline: non richiedono rete né credenziali. Le credenziali
reali restano in `.env` (radice del progetto, creato da `.env.example`) e non
vengono stampate. Per l'installazione su un PC nuovo e la gestione quotidiana,
vedi [SETUP.md](SETUP.md).

## Configurazione

Le impostazioni non segrete sono in [`config/arbitrage.toml`](config/arbitrage.toml):
percorsi dei database, soglie, mercati e parametri delle integrazioni. Un file
alternativo si passa con `--config` oppure con la variabile `ARBITRAGE_CONFIG`.

Token e credenziali restano in variabili d'ambiente e non vengono mai salvati
nella configurazione, negli export o nelle fixture.

## I due scan

| Scan | Comando | Sorgente |
|---|---|---|
| **Legacy** | `arbitrage legacy scan` (alias storico: `arbitrage scan`) | ~10.000 ISBN degli harvester storici |
| **Discovery** | `arbitrage scan2` (alias: `arbitrage discovery`) | Cataloghi Medimops |

La pipeline legacy è **invariata**: il gruppo `legacy` richiama gli stessi
handler di `value` e `scan`. I libri dei due scan condividono `books.db`.

```bash
# Crea tutti i database e i registri economici per mercato
.venv/bin/arbitrage db init --all

# SCAN LEGACY: pipeline libri storica
.venv/bin/arbitrage legacy value tests/datasets/books_baseline.txt
.venv/bin/arbitrage legacy scan tests/datasets/books_baseline.txt

# SCAN DISCOVERY: libri da Medimops -> stesso books.db
.venv/bin/arbitrage scan2 data/candidates/books/medimops.txt --market books

# SCAN DISCOVERY: CD, vinili, DVD, giochi
.venv/bin/arbitrage scan2 data/candidates/cd/medimops.txt --market cd
.venv/bin/arbitrage scan2 data/candidates/vinyl/medimops.txt --market vinyl
.venv/bin/arbitrage scan2 data/candidates/dvd/medimops.txt --market dvd
.venv/bin/arbitrage scan2 data/candidates/games/medimops.txt --market games

# Comandi media storici, ancora disponibili
.venv/bin/arbitrage media value ean_cd.txt --market cd
.venv/bin/arbitrage media scan ean_cd.txt --market cd
```

### Scoperta candidati con Medimops

Medimops è una sorgente di identificatori, non un provider di valutazione: i
codici estratti vengono poi valutati con Momox.

```bash
# Elenca i cataloghi disponibili (nessuna richiesta di rete)
.venv/bin/arbitrage harvest medimops --list-catalogs

# Tutti i cataloghi, alternati, fino a 100 nuovi codici
.venv/bin/arbitrage harvest medimops --limit 100

# CD, DVD, vinili e videogiochi (i libri restano nello stesso books.db)
.venv/bin/arbitrage harvest medimops games music movies --limit 200

# Solo libri: ISBN salvati in data/markets/books.db
.venv/bin/arbitrage harvest medimops books --limit 50

# Rigenera i file candidates da tutti i DB, senza crawl
.venv/bin/arbitrage harvest medimops --sync-files

# Un solo comando valuta i candidati di ogni mercato
.venv/bin/arbitrage scan2 data/candidates/books/medimops.txt --market books
.venv/bin/arbitrage scan2 data/candidates/cd/medimops.txt --market cd
.venv/bin/arbitrage scan2 data/candidates/vinyl/medimops.txt --market vinyl
.venv/bin/arbitrage scan2 data/candidates/dvd/medimops.txt --market dvd
.venv/bin/arbitrage scan2 data/candidates/games/medimops.txt --market games
```

I nuovi cataloghi puntano ad articoli ad alto valore di listino e a franchising
molto cercati (PS5, Xbox, CD box set, vinili, Blu-ray/4K, bestseller), cioè
prodotti che tendono a essere svenduti usati. Ogni catalogo ha un
`min_list_price` che scarta i prodotti troppo economici.

Ogni categoria scrive solo nel proprio database e nel proprio file:

| Catalogo | Database | File candidati |
|---|---|---|
| libri | `data/markets/books.db` | `data/candidates/books/medimops.txt` |
| CD | `data/markets/cd.db` | `data/candidates/cd/medimops.txt` |
| vinili | `data/markets/vinyl.db` | `data/candidates/vinyl/medimops.txt` |
| DVD | `data/markets/dvd.db` | `data/candidates/dvd/medimops.txt` |
| giochi | `data/markets/games.db` | `data/candidates/games/medimops.txt` |

I file candidati sono presenti per tutti i mercati (books 83, CD 36, DVD 20,
giochi 258, vinili 89) e `--sync-files` li ricrea in modo idempotente dal DB.
Ogni export di mercato produce sette file in `data/exports/<mercato>/`, incluso
`momox_results.json`: un indice per identificatore con valutazione Momox, listing
degli scraper, esito dell'opportunità e candidato Medimops di origine.

Il catalogo libri è incluso di default; `--skip-books` lo esclude. Nessun file
o database mescola libri e media; i libri discovery condividono però `books.db`
con lo scan legacy. `Ctrl+C` interrompe il crawl senza perdere i codici già
salvati; una nuova esecuzione salta i duplicati.

Gli harvester si controllano anche dalla dashboard nella sezione **Harvester**.

Input: un ISBN/EAN per riga, anche nel formato `ISBN | Titolo`.
Output discovery: `data/markets/<mercato>.db` ed `data/exports/<mercato>/`, la
stessa cartella export usata dagli altri comandi: non esiste più una copia in
`data/exports/discovery/`.

## Registro economico

Ogni mercato ha il proprio file: `data/business/books.db`, `cd.db`, `dvd.db`,
`games.db`. Non esistono collegamenti tra acquisti e vendite di file diversi.

```bash
# Acquisto nei libri
.venv/bin/arbitrage business purchase \
  --market books --unit-cost 5.00 --shipping 2.00 --quantity 2

# Vendita collegata all'acquisto 1 dello stesso mercato
.venv/bin/arbitrage business sale \
  --market books --gross 20.00 --shipping-charged 3.00 --fees 2.00 \
  --shipping 2.00 --purchase-id 1

# Spesa attribuita esplicitamente a un mercato
.venv/bin/arbitrage business expense --market cd --amount 9.99

# Report di un mercato oppure aggregato globale in sola lettura
.venv/bin/arbitrage business report --market books
.venv/bin/arbitrage business report
```

Per le operazioni correnti usa la dashboard, scheda **Business** → **Nuovo
movimento**: scegli `Entrata` o `Uscita`, data, mercato, descrizione e importo.
KPI, grafici e tabelle si aggiornano subito. Per acquisti collegati, commissioni
e costi del venduto restano i comandi `arbitrage business` qui sopra.

Il report calcola incasso lordo e netto, COGS, margine, spese, utile netto e
ROI. Le definizioni complete sono in
[docs/GESTIONE_BUSINESS.md](docs/GESTIONE_BUSINESS.md).

## Baseline e controllo delle regressioni

```bash
.venv/bin/python scripts/replay_baseline.py --fail-on-regression

.venv/bin/arbitrage bench summarize \
  data/baseline/books/momox_snapshot.json
.venv/bin/arbitrage bench compare \
  data/baseline/books/momox_snapshot.json data/replay/books/momox_snapshot.json
.venv/bin/arbitrage bench compare-listings \
  data/baseline/books/vinted_snapshot.json data/replay/books/vinted_snapshot.json
```

Il replay riproduce **30/30 valutazioni Momox, 3/3 annunci eBay e 23/23 annunci
Vinted senza differenze**. Per rinnovare il baseline e per i limiti dei test
live leggere [docs/BASELINE.md](docs/BASELINE.md).

## Dati e mercati

```
data/
├── markets/
│   ├── books.db          # valutazioni, annunci, occasioni di TUTTI i libri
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
├── registry/
│   └── codes.db             # registro trasversale dei codici e stato di triage
├── candidates/<mercato>/ # file EAN/UPC per mercato (es. medimops.txt)
└── exports/
    ├── books/            # export libri (legacy; condiviso se si usa scan2 books)
    ├── cd/
    ├── dvd/
    ├── games/
    └── vinyl/
```

Un database di mercato e un registro economico per ogni mercato, senza file
condivisi. La dashboard può mostrare un'aggregazione globale, ma la calcola in
lettura e non crea un registro comune. Dettagli e schema in
[docs/DATABASE.md](docs/DATABASE.md).

## Documentazione

- [Dashboard locale](docs/DASHBOARD.md)
- [Guida d'uso](docs/GUIDA_USO.md)
- [Guida sviluppatore](docs/GUIDA_SVILUPPATORE.md)
- [Architettura](docs/ARCHITETTURA.md)
- [Database](docs/DATABASE.md)
- [Gestione codici e harvesting](docs/GESTIONE_CODICI.md)
- [Gestione del business](docs/GESTIONE_BUSINESS.md)
- [Analisi di mercato](docs/analisi/ANALISI_MERCATO.md)
- [Valutazione del progetto](docs/analisi/VALUTAZIONE_PROGETTO.md)
- [Piano d'azione](docs/strategia/PIANO_AZIONE.md)
- [Decisioni architetturali](docs/decisioni/ADR.md)
- [Migrazione dal legacy](docs/MIGRAZIONE.md)
- [Baseline della Fase 0](docs/BASELINE.md)

## Limiti noti

- Subito è integrato come scraper configurabile, ma va ancora validato su
  annunci reali; il selftest legacy continua a saltarlo.
- Libraccio richiede un flusso autenticato non ancora supportato.
- Vinted può fallire in apertura sessione con HTTP 406.
- Gli harvester ISBN sono migrati come moduli (`arbitrage harvest vinted|catalogs`),
  ma scrivono ancora nei file TXT/CSV storici in `data/estrazione_libri/`; solo
  Medimops alimenta la tabella `harvest_candidates`.
- I movimenti economici si registrano dalla dashboard o da CLI, ma non si
  possono ancora modificare o cancellare dalla UI.
- I tipi `item_type` restituiti da Momox per CD/DVD/vinili vanno verificati con
  EAN reali: la pipeline media è fail-closed su tipo assente o non atteso. Lo
  scan discovery può ammettere tipo mancante solo dove configurato
  (`allow_unknown_item_type`, attivo per i libri); il mercato `vinyl` resta
  fail-closed finché non viene verificato con EAN reali.
- Medimops è solo una sorgente di identificatori: le quotazioni restano Momox.
  I cataloghi (URL, `min_list_price` e filtro ISBN italiani) sono definiti in
  `src/arbitrage/integrations/catalogs/medimops.py`.
- Nessuna logica fiscale e nessun mercato senza EAN/UPC.
