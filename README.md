# GP Arbitrage

Progetto locale per arbitraggio di libri e media (CD, DVD, videogiochi):
ricerca EAN/UPC, valutazione Momox, confronto con annunci eBay/Vinted, report
delle occasioni e registro economico di acquisti, vendite e spese.

> **Stato:** Fasi 0, 1, 2, 4 (dashboard locale) e 5 (architettura media)
> completate. La pipeline libri resta separata; una pipeline media dedicata
> gestisce CD, DVD e videogiochi con database di mercato ed economici distinti.
> Medimops è integrato come **sorgente di EAN/ISBN**: i codici trovati vengono
> salvati nel database del proprio mercato e valutati successivamente con Momox.

## Cosa funziona oggi

| Componente | Responsabilità |
|---|---|
| `arbitrage scan` | Pipeline libri: valutazione, annunci, occasioni, export |
| `arbitrage value` | Solo valutazione Momox dei libri con salvataggio |
| `arbitrage media` | Pipeline media: `value` e `scan` per CD, DVD, videogiochi |
| `arbitrage harvest medimops` | Scopre EAN/ISBN dai cataloghi Medimops e li salva per mercato |
| `arbitrage business` | Acquisti, vendite, spese, report e ROI per mercato |
| `arbitrage db` | Inizializzazione, stato, import e backup dei dati |
| `arbitrage dashboard` | Dashboard unica con routing libri/media |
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

I 162 test sono offline: non richiedono rete né credenziali. Le credenziali
reali restano in `.env` (radice del progetto) e non vengono stampate.

## Configurazione

Le impostazioni non segrete sono in [`config/arbitrage.toml`](config/arbitrage.toml):
percorsi dei database, soglie, mercati e parametri delle integrazioni. Un file
alternativo si passa con `--config` oppure con la variabile `ARBITRAGE_CONFIG`.

Token e credenziali restano in variabili d'ambiente e non vengono mai salvati
nella configurazione, negli export o nelle fixture.

## Uso della nuova pipeline

```bash
# Crea tutti i database e i registri economici per mercato
.venv/bin/arbitrage db init --all

# Libri: solo valutazione Momox
.venv/bin/arbitrage value tests/datasets/books_baseline.txt

# Libri: valutazione + ricerca annunci + occasioni + export
.venv/bin/arbitrage scan tests/datasets/books_baseline.txt

# Media: solo valutazione Momox di un mercato
.venv/bin/arbitrage media value ean_cd.txt --market cd

# Media: valutazione + annunci + occasioni + export
.venv/bin/arbitrage media scan ean_cd.txt --market cd
.venv/bin/arbitrage media scan ean_dvd.txt --market dvd --scrapers ebay
```

### Scoperta candidati con Medimops

Medimops è una sorgente di identificatori, non un provider di valutazione: i
codici estratti vengono poi valutati con Momox.

```bash
# Elenca i cataloghi disponibili (nessuna richiesta di rete)
.venv/bin/arbitrage harvest medimops --list-catalogs

# Tutti i cataloghi, alternati, fino a 100 nuovi codici
.venv/bin/arbitrage harvest medimops --limit 100

# Solo CD, DVD e videogiochi (i libri restano nella loro pipeline)
.venv/bin/arbitrage harvest medimops games music movies --limit 200

# Solo libri: ISBN salvati in data/markets/books.db
.venv/bin/arbitrage harvest medimops books --limit 50

# Valutazione Momox dei candidati appena salvati
.venv/bin/arbitrage value data/candidates/books/medimops.txt
.venv/bin/arbitrage media value data/candidates/cd/medimops.txt --market cd
.venv/bin/arbitrage media scan data/candidates/cd/medimops.txt --market cd
```

Ogni categoria scrive solo nel proprio database e nel proprio file:

| Catalogo | Database | File candidati |
|---|---|---|
| libri | `data/markets/books.db` | `data/candidates/books/medimops.txt` |
| CD | `data/markets/cd.db` | `data/candidates/cd/medimops.txt` |
| DVD | `data/markets/dvd.db` | `data/candidates/dvd/medimops.txt` |
| giochi | `data/markets/games.db` | `data/candidates/games/medimops.txt` |

Il catalogo libri è incluso di default; `--skip-books` lo esclude. Nessun file
o database mescola libri e media. `Ctrl+C` interrompe il crawl senza perdere i
codici già salvati; una nuova esecuzione salta i duplicati.

Input: un ISBN/EAN per riga, anche nel formato `ISBN | Titolo`.
Output: i libri scrivono in `data/markets/books.db` ed `data/exports/books/`;
i media in `data/markets/<mercato>.db` ed `data/exports/<mercato>/`.
I comandi libri rifiutano i mercati media e viceversa.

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
│   ├── books.db          # valutazioni, annunci, occasioni dei libri
│   ├── cd.db             # pipeline media
│   ├── dvd.db            # pipeline media
│   └── games.db          # pipeline media
├── business/
│   ├── books.db          # economia dei libri
│   ├── cd.db             # economia dei CD
│   ├── dvd.db            # economia dei DVD
│   └── games.db          # economia dei videogiochi
├── candidates/<mercato>/ # file EAN/UPC per mercato (es. medimops.txt)
└── exports/
    ├── books/
    ├── cd/
    ├── dvd/
    └── games/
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
- [Gestione del business](docs/GESTIONE_BUSINESS.md)
- [Analisi di mercato](docs/analisi/ANALISI_MERCATO.md)
- [Valutazione del progetto](docs/analisi/VALUTAZIONE_PROGETTO.md)
- [Piano d'azione](docs/strategia/PIANO_AZIONE.md)
- [Decisioni architetturali](docs/decisioni/ADR.md)
- [Migrazione dal legacy](docs/MIGRAZIONE.md)
- [Baseline della Fase 0](docs/BASELINE.md)

## Limiti noti

- Subito non è implementato e il selftest lo salta.
- Libraccio richiede un flusso autenticato non ancora supportato.
- Vinted può fallire in apertura sessione con HTTP 406.
- Gli harvester ISBN sono migrati come moduli (`arbitrage harvest vinted|catalogs`),
  ma scrivono ancora nei file TXT/CSV storici in `data/estrazione_libri/`; solo
  Medimops alimenta la tabella `harvest_candidates`.
- Le transazioni economiche si inseriscono a mano.
- I tipi `item_type` restituiti da Momox per CD/DVD vanno verificati con EAN
  reali: la pipeline media è fail-closed su tipo assente o non atteso.
- Medimops è solo una sorgente di identificatori: le quotazioni restano Momox.
  I cataloghi (URL e filtro ISBN italiani) sono definiti in
  `src/arbitrage/integrations/catalogs/medimops.py`.
- Nessuna logica fiscale e nessun mercato senza EAN/UPC.
