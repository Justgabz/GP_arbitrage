# SETUP — installazione, uso e gestione del progetto

Questa guida copre due situazioni:

1. **primo avvio su un PC nuovo** (clone da GitHub, ambiente, credenziali, dati);
2. **gestione quotidiana e trasferimento tra PC** (comandi, backup, aggiornamenti Git).

Il codice è in Git. **Non** lo sono le credenziali (`.env`) e i dati locali
(`data/`: database, export, baseline, archivio legacy). Il template delle
credenziali è [`.env.example`](.env.example); la configurazione non segreta è
[`config/arbitrage.toml`](config/arbitrage.toml).

---

## 1. Prerequisiti

- Git con accesso HTTPS a `https://github.com/Justgabz/GP_arbitrage.git`;
- Python **3.11 o superiore** (nell'ambiente di sviluppo è usato Python 3.12);
- connessione di rete solo per gli scan/harvester live, non per i test.

Su Windows sostituisci `.venv/bin/python` con `.venv\Scripts\python.exe` e
`python3 -m venv` con `py -3.12 -m venv`.

---

## 2. Installazione da zero

Dalla cartella in cui vuoi tenere il progetto:

```bash
git clone https://github.com/Justgabz/GP_arbitrage.git
cd GP_arbitrage

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[dev]'
```

Il comando installa il pacchetto in modalità editabile, crea il comando
`.venv/bin/arbitrage` e installa tutte le dipendenze runtime (`beautifulsoup4`,
`curl-cffi`, `python-dotenv`, `vinted-scraper`, `pydantic`, `requests`) e
`pytest`.

Controllo immediato:

```bash
.venv/bin/python -m pytest
.venv/bin/arbitrage doctor
```

I test sono **211**, tutti offline. `doctor` verifica gli import e segnala solo
se una credenziale è presente, mai il suo valore. Al primo avvio, senza `.env`,
alcune credenziali risultano `INFO: non caricata`: è normale, vedi il passo
successivo.

### Credenziali

```bash
cp .env.example .env
# modifica .env inserendo i valori reali
```

Variabili usate dal progetto:

| Variabile | Dove serve |
|---|---|
| `GOOGLE_BOOKS_API_KEY` | arricchimento titolo → ISBN negli harvester |
| `MOMOX_API_TOKEN` | valutazioni Momox |
| `EBAY_CLIENT_ID` | ricerca annunci eBay |
| `EBAY_CLIENT_SECRET` | ricerca annunci eBay |

`.env` è nella `.gitignore`: **non committarlo e non condividerlo in chiaro**.
Se aggiungi una nuova variabile, aggiorna solo `.env.example` nel commit.

### Database iniziali

```bash
.venv/bin/arbitrage db init --all
.venv/bin/arbitrage db status --market books
```

Vengono creati i database vuoti in `data/markets/`, `data/business/` e le
directory `data/exports/`, `data/candidates/`. Se vuoi mantenere lo storico
del vecchio PC, fermati qui e segui prima il paragrafo 4.

### Primo avvio della dashboard

```bash
.venv/bin/arbitrage dashboard --open
```

La dashboard resta su `127.0.0.1:8765`; si può cambiare con
`--host` e `--port`. Guardare le pagine non scrive dati: scrivono solo
l'avvio esplicito di uno scan/harvester, Export, Backup e il form dei movimenti
economici.

---

## 3. Uso quotidiano

Tutti i comandi vanno eseguiti dalla radice del repository. La forma generale è
`arbitrage <gruppo> <comando> [opzioni]`; `--config FILE` oppure la variabile
`ARBITRAGE_CONFIG` permettono di usare una configurazione alternativa.

| Attività | Comando |
|---|---|
| Stato di import/configurazione | `.venv/bin/arbitrage doctor` |
| Dashboard | `.venv/bin/arbitrage dashboard --open` |
| Stato DB di un mercato | `.venv/bin/arbitrage db status --market books` |
| Valutazione libri (legacy) | `.venv/bin/arbitrage legacy value tests/datasets/books_baseline.txt` |
| Scan libri (legacy) | `.venv/bin/arbitrage legacy scan tests/datasets/books_baseline.txt` |
| Scoperta EAN da Medimops | `.venv/bin/arbitrage harvest medimops --limit 100` |
| Rigenera file candidati da DB | `.venv/bin/arbitrage harvest medimops --sync-files` |
| Scan discovery di un mercato | `.venv/bin/arbitrage scan2 data/candidates/games/medimops.txt --market games` |
| Registro economico | `.venv/bin/arbitrage business report --market books` |
| Report aggregato (sola lettura) | `.venv/bin/arbitrage business report` |
| Backup consistente dei DB | `.venv/bin/arbitrage db backup` |
| Test offline | `.venv/bin/python -m pytest` |
| Confronto con il baseline | `.venv/bin/python scripts/replay_baseline.py --fail-on-regression` |

Mercati configurati: `books`, `cd`, `dvd`, `games`, `vinyl`. I libri dei due
scan finiscono nello stesso `data/markets/books.db`; gli altri mercati hanno un
DB dedicato. Ogni mercato ha anche un registro economico separato in
`data/business/<mercato>.db`.

Dopo uno scan, i risultati sono in `data/exports/<mercato>/`; il file
`momox_results.json` raccoglie valutazione, annunci, esito e candidato di
origine. La dashboard espone gli stessi flussi nelle schede Scan legacy,
Scan discovery, Harvester e Business.

`replay_baseline.py`, il selftest `data/legacy/app/selftest.py` e gli snapshot
in `data/baseline/` funzionano **solo se hai copiato `data/`** dal PC vecchio:
quei file non sono presenti in un clone pulito.

Dettagli operativi: [README.md](README.md), [GUIDA_USO.md](docs/GUIDA_USO.md),
[GUIDA_SVILUPPATORE.md](docs/GUIDA_SVILUPPATORE.md),
[DATABASE.md](docs/DATABASE.md), [DASHBOARD.md](docs/DASHBOARD.md).

---

## 4. Trasferimento tra PC e backup

### Dal PC vecchio

1. Chiudi dashboard, scan e harvester: i database SQLite non vanno copiati
   mentre sono in scrittura.
2. Crea un backup consistente:

   ```bash
   .venv/bin/arbitrage db backup --output /percorso/backup
   ```

3. Copia in un supporto sicuro:
   - l'intera cartella `data/` (include DB, registro codici in `registry/`, `-wal`/`-shm`, export, baseline,
     candidati e legacy);
   - il file `.env` (contiene segreti: trasferiscilo in modo protetto);
   - `config/arbitrage.toml` **solo se lo avevi modificato localmente** senza
     committarlo (in questo caso valuta prima di fare il commit).

### Sul PC nuovo

1. Segui il paragrafo 2 fino all'installazione delle dipendenze.
2. Incolla `.env` e `data/` nella radice del repository. Non sovrascrivere DB
   già popolati senza averne prima fatto una copia.
3. Verifica:

   ```bash
   .venv/bin/arbitrage doctor
   .venv/bin/arbitrage db status --market books
   .venv/bin/python -m pytest
   ```

Se non copi `data/`, il progetto funziona lo stesso: ricrei i DB con
`db init --all`, ma perdi lo storico delle valutazioni, i candidati già
scoperti, i movimenti economici registrati e la possibilità di fare replay.

---

## 5. Lavorare sul codice e aggiornare la repo

Il riferimento aggiornato è il branch `main` su GitHub. Un vecchio branch
locale chiamato `main` può essere rimasto indietro: prima di lavorare,
aggiorna sempre da GitHub.

```bash
git status
git pull --ff-only

git checkout -b nome-modifica
# modifica il codice...
.venv/bin/python -m pytest
.venv/bin/arbitrage doctor

git add <file>
git commit -m "descrizione breve"
git push -u origin nome-modifica
```

Regole importanti:

- non committare `.env`, `data/`, `.venv/`, `__pycache__`, `*.db`: sono già
  ignorati da Git;
- ogni nuova impostazione non segreta va in `config/arbitrage.toml` e nel
  modello Pydantic in `src/arbitrage/core/config.py`;
- i segreti restano solo in `.env`;
- se cambia il comportamento o lo schema dei dati, aggiorna README/docs e, per
  lo schema, `docs/DATABASE.md`;
- prima di un commit importante esegui test e `doctor`;
- non fare `push --force` su `main`.

Per approfondire architettura, convenzioni e punto di ingresso della CLI:
[docs/ARCHITETTURA.md](docs/ARCHITETTURA.md) e
[docs/GUIDA_SVILUPPATORE.md](docs/GUIDA_SVILUPPATORE.md).

---

## 6. Limiti noti e problemi comuni

- **Subito** è integrato come scraper (CLI, runner e dashboard), ma va ancora
  validato su annunci reali. **Libraccio** richiede un flusso autenticato non
  supportato.
- **Vinted** può rispondere HTTP 406 in apertura sessione.
- I tipi `item_type` di Momox per CD/DVD/vinili vanno verificati con EAN reali:
  la pipeline media resta fail-closed.
- Non c'è logica fiscale; i movimenti economici non si modificano o cancellano
  dalla UI, ma solo da CLI o direttamente nel registro.
- `doctor` non controlla `GOOGLE_BOOKS_API_KEY`, che serve invece agli
  harvester: se la ricerca titolo → ISBN non funziona, controlla `.env`.
- Errori di import `vinted_scraper`/`dotenv`: ripeti
  `.venv/bin/python -m pip install -e '.[dev]'`.
- Database bloccato o export vuoti: ferma dashboard/scan/harvester prima di
  copiare o backuppare i file `.db`.
