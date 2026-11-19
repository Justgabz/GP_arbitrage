# Guida d'uso

## Percorsi separati

La pipeline libri e la pipeline media sono separate. Il codice legacy è stato
archiviato in `data/legacy/app/` (backup in `/tmp/opencode/backups/`); i suoi
dati, credenziali e risultati sono stati migrati nella nuova struttura. Le guide
originali restano in `data/legacy/app/README.md` e `data/legacy/app/info.txt`.

```bash
# Crea tutti i database di mercato e i registri economici
.venv/bin/arbitrage db init --all

# Libri: valutazione Momox, con salvataggio
.venv/bin/arbitrage value tests/datasets/books_baseline.txt

# Libri: valutazione + annunci eBay/Vinted + occasioni + export
.venv/bin/arbitrage scan tests/datasets/books_baseline.txt

# Media: CD, DVD o videogiochi
.venv/bin/arbitrage media value ean_cd.txt --market cd
.venv/bin/arbitrage media scan ean_cd.txt --market cd
.venv/bin/arbitrage media scan ean_dvd.txt --market dvd --scrapers ebay
```

Input: un ISBN/EAN/UPC per riga, anche nel formato `ISBN | Titolo`. Le righe
vuote, i commenti che iniziano con `#`, i duplicati e gli identificatori non
validi vengono saltati.

I comandi libri (`value`, `scan`) accettano solo mercati con
`pipeline = "books"`; i comandi `media` solo mercati con `pipeline = "media"`.
Un mercato sbagliato viene rifiutato prima di contattare la rete.

Opzioni utili:

| Opzione | Effetto |
|---|---|
| `--market books` | Mercato libri (comandi `value`/`scan` e `business`) |
| `--market cd` | Mercato media; usare con i comandi `media` |
| `--reevaluate` | Rivaluta anche i codici già presenti |
| `--retry-errors` | Riprova solo gli errori salvati |
| `--min-price` | Soglia minima di offerta Momox (solo `value`) |
| `--scrapers ebay vinted` | Limita i marketplace interrogati (solo `scan`) |
| `--limit N` | Annunci massimi per marketplace |
| `--force` | Ripete le ricerche già registrate |
| `--export-dir DIR` | Cambia la directory export |
| `--no-export` | Non scrive JSON/CSV |
| `--json` | Output leggibile da script |

## Scoprire candidati su Medimops

Medimops serve a trovare nuovi EAN/ISBN; la valutazione economica resta affidata
a Momox. Il crawl alterna i cataloghi e salva ogni codice nel database del
proprio mercato.

```bash
# Elenco cataloghi e mercati di destinazione
.venv/bin/arbitrage harvest medimops --list-catalogs

# Tutti i cataloghi (libri inclusi)
.venv/bin/arbitrage harvest medimops --limit 100

# Solo CD, DVD e videogiochi
.venv/bin/arbitrage harvest medimops games music movies --limit 200

# Un singolo catalogo, con batch piccolo
.venv/bin/arbitrage harvest medimops games-switch --limit 20 --batch-size 5

# I libri restano nel loro database e nel loro file
.venv/bin/arbitrage harvest medimops books --limit 50
.venv/bin/arbitrage value data/candidates/books/medimops.txt

# I media vanno valutati con il comando del mercato corretto
.venv/bin/arbitrage media value data/candidates/cd/medimops.txt --market cd
.venv/bin/arbitrage media scan data/candidates/cd/medimops.txt --market cd
```

| Opzione | Effetto |
|---|---|
| `--limit N` | Ferma il crawl dopo N nuovi codici (0 = illimitato) |
| `--batch-size N` | Prodotti per catalogo a ogni giro (default 100) |
| `--max-pages N` | Limite di sicurezza di pagine per catalogo |
| `--skip-books` | Esclude il catalogo libri |
| `--no-files` | Salva solo nei database, senza file candidates |
| `--json` | Riepilogo JSON |
| `Ctrl+C` | Interrompe e salva comunque i risultati già ottenuti |

I duplicati (anche tra esecuzioni diverse) vengono saltati. I file
`data/candidates/<mercato>/medimops.txt` sono rigenerabili dal database e non
vanno spostati in un altro mercato.

Per controllare cosa è stato salvato:

```bash
# Conteggio candidati del mercato (include anche altre sorgenti)
.venv/bin/arbitrage db status --market games

# File pronto per la valutazione
head data/candidates/games/medimops.txt

# Dettaglio con prezzo Medimops e URL del prodotto
.venv/bin/python - <<'PY'
from arbitrage.storage.market import MarketDatabase
for row in MarketDatabase("data/markets/games.db").harvest_candidates():
    print(row["identifier"], row["title"], row["source"], row["list_price_cents"])
PY
```

## Registro economico

Il registro contiene solo transazioni reali, non stime. Ogni mercato ha il suo
file e i suoi ID: specifica sempre `--market` per evitare ambiguità.

```bash
# Acquisto: 2 copie a 5,00 € con 2,00 € di spedizione
.venv/bin/arbitrage business purchase \
  --market books --title "Libro" --quantity 2 --unit-cost 5.00 --shipping 2.00

# Vendita collegata all'acquisto 1 dello stesso mercato
.venv/bin/arbitrage business sale \
  --market books --title "Libro" --quantity 1 --gross 20.00 \
  --shipping-charged 3.00 --fees 2.00 --shipping 2.00 --purchase-id 1

# Spesa attribuita a un mercato
.venv/bin/arbitrage business expense \
  --market cd --category software --amount 9.99

# Report di un mercato oppure aggregato globale in sola lettura
.venv/bin/arbitrage business report --market books
.venv/bin/arbitrage business report
```

Il report distingue incasso lordo, incasso netto, COGS, margine, spese
operative, utile netto e ROI. Se `uncosted_sales` è maggiore di zero, le vendite
senza costo rendono l'utile provvisorio: leggi anche `known_profit`.

Definizioni complete ed esempio numerico in
[GESTIONE_BUSINESS.md](GESTIONE_BUSINESS.md).

## Import dei dati storici

```bash
# Anteprima, nessuna scrittura
.venv/bin/arbitrage db import-legacy --dry-run

# Import reale
.venv/bin/arbitrage db import-legacy
```

Il file originale non viene modificato. L'import è atomico e confronta i
conteggi attesi con quelli scritti. Dettagli in [DATABASE.md](DATABASE.md).

## Controllare che tutto funzioni

Dalla radice del repository:

```bash
# Test offline
.venv/bin/python -m pytest

# Import, credenziali presenti e moduli riconosciuti
.venv/bin/arbitrage doctor

# Stato dei database (tutti i mercati)
.venv/bin/arbitrage db status --market cd
.venv/bin/arbitrage db init --all

# Backup di tutti i database
.venv/bin/arbitrage db backup

# Dashboard locale
.venv/bin/arbitrage dashboard --open

# Confronto deterministico con il baseline
.venv/bin/python scripts/replay_baseline.py --fail-on-regression
```

`doctor` mostra solo se una credenziale è presente, mai il suo valore.

## Interpretare il confronto

Per Momox il diff segnala:

- `added` / `removed`: identificatori comparsi o scomparsi;
- `status_changes`: passaggi tra `offer`, `no_offer` ed `error`;
- `price_changes`: differenze di prezzo;
- `metadata_changes`: titolo, tipo o errore differenti;
- `regressions`: offerte perse, cioè `offer → no_offer/error`.

Per eBay e Vinted il confronto usa la coppia query + URL e segnala annunci
aggiunti/rimossi, prezzo e spedizione cambiati.

Un replay con tutti i contatori a zero significa che il refactoring non ha
cambiato il risultato sul dataset registrato. Non dimostra che ogni possibile
annuncio online sia corretto: per quello servono anche i tuoi test live.

## Dove sono i dati

```
data/
├── markets/
│   ├── books.db              # libri: valutazioni, annunci e occasioni
│   ├── cd.db                 # media
│   ├── dvd.db                # media
│   └── games.db              # media
├── business/
│   ├── books.db              # economia dei libri
│   ├── cd.db                 # economia dei CD
│   ├── dvd.db                # economia dei DVD
│   └── games.db              # economia dei videogiochi
├── candidates/<mercato>/     # file EAN/UPC opzionali
├── exports/<mercato>/        # JSON e CSV
├── baseline/books/           # snapshot di riferimento
└── replay/books/             # risultati del replay
```

`data/` è esclusa da Git. I percorsi sono modificabili in
`config/arbitrage.toml`.

## Dashboard locale

```bash
# Avvia su 127.0.0.1:8765 e apri il browser
.venv/bin/arbitrage dashboard --open

# Porta o host diversi
.venv/bin/arbitrage dashboard --host 127.0.0.1 --port 9000
```

La dashboard è sola lettura sui database: guardare una schermata non crea file
né directory. Le uniche azioni che scrivono sono *Export*, *Backup* e
l'avvio esplicito di uno *Scan*. Lo scan usa il motore libri o media in base al
mercato scelto. Dettagli in [docs/DASHBOARD.md](DASHBOARD.md).

Con il programma fermo, copia i file `.db` del mercato e il suo registro
economico insieme agli eventuali file `-wal` e `-shm`. In alternativa conserva
gli export JSON/CSV. Non copiare un database mentre è in scrittura.
