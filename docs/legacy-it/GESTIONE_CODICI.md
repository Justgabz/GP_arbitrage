# Gestione codici e harvesting

Questo documento spiega come vengono trovati, salvati, validati ed esportati gli
ISBN/EAN del progetto. Riferimenti: [DATABASE.md](DATABASE.md) per lo schema dei
database di mercato, [GUIDA_USO.md](GUIDA_USO.md) per i comandi di scan,
[PIANO_analisi_mercato.md](../PIANO_analisi_mercato.md) per le ragioni del triage.

## 1. Principio

Esistono **due livelli** di dati sui codici, con ruoli diversi:

| Livello | Dove | Cosa contiene | Chi lo scrive |
|---|---|---|---|
| **Registro dei codici** | `data/registry/codes.db` | Identità, provenienza, mercato, stato di triage, prossima revisione, storia degli eventi | Harvester (alla scoperta), `arbitrage codes sync`, `arbitrage codes triage` |
| **Dati di mercato** | `data/markets/<mercato>.db` | Valutazioni Momox, storico prezzi, annunci, occasioni, candidati Medimops | Scan e harvester Medimops |

Il registro è **l'indice unico** di tutti i codici conosciuti, di qualunque
mercato e fonte. Non contiene prezzi: quelli restano nei database di mercato, che
restano isolati tra loro. Un codice non viene mai cancellato: si scarta cambiando
stato, con un motivo.

## 2. Da dove arrivano i codici

| Fonte | Comando | File grezzo (deduplica) | Registro | Database di mercato |
|---|---|---|---|---|
| Medimops | `arbitrage harvest medimops` | `data/candidates/<mercato>/medimops.txt` (derivato) | sì, a ogni codice nuovo (`harvest:medimops`) | `harvest_candidates` |
| Vinted (ISBN) | `arbitrage harvest vinted` | `data/estrazione_libri/isbn_potenziali.txt` | sì, a ogni codice nuovo (`harvest:vinted`) | solo in `--mode evaluate` |
| Cataloghi Simone / Open Library | `arbitrage harvest catalogs` | `data/estrazione_libri/isbn_potenziali.{csv,txt}` | sì, a ogni export (`harvest:catalogs`) | no |
| Import storici | `arbitrage codes sync` | `data/legacy/estrazione_libri/*` | sì (`file:...`) | `valuations` importate da `momox_results.json` |
| **Google Books (nuovo)** | `arbitrage harvest googlebooks` | `data/candidates/books/googlebooks.txt` | sì, in batch (`harvest:googlebooks`) | `harvest_candidates` (solo nuovi ISBN, `source` altrui mai sovrascritta) |
| **MusicBrainz (nuovo)** | `arbitrage harvest musicbrainz` | `data/candidates/{cd,vinyl}/musicbrainz.txt` | sì, in batch (`harvest:musicbrainz`) | `harvest_candidates` per formato CD/vinile |
| **eBay GTIN (nuovo)** | `arbitrage harvest ebay` | `data/candidates/<mercato>/ebay.txt` | sì, in batch (`harvest:ebay`) | `harvest_candidates` con prezzo annuncio eBay in `list_price` |
| **Medimops nicchie (nuovo)** | `arbitrage harvest medimops-niche` | `data/candidates/<mercato>/medimops_niche.txt` | sì (`harvest:medimops_niche`) | `harvest_candidates` + skip URL già scaricati |
| **Batch multi-fonte** | `arbitrage harvest nuove-fonti` | `data/candidates/harvest_batch_new_codes.txt` | da ciascuna fonte | file unico pronto per `arbitrage scan` |

### Scan unificato prodotti Momox (`scan` e `legacy scan` sono la stessa cosa)

Da questa riforma `arbitrage scan` e `arbitrage legacy scan` puntano allo stesso motore
unificato (`markets/product_scan.py`) che cerca **prodotti in generale che Momox compra**:

- **Fase A (quotazione Momox globale):** deduplica i codici (ISBN-10/13, EAN, UPC), riusa le
  valutazioni già presenti in **qualsiasi** DB mercato (niente doppie chiamate Momox), salta i
  `discarded` del registro, usa un solo `MomoxClient` con circuit breaker su HTTP 403/429 e
  instrada per `item_type` reale di Momox (`book`→`books`, `game`→`games`, `dvd`→`dvd`,
  `cd`→`cd`, vinili espliciti→`vinyl`; i vinili che Momox etichetta `cd` finiscono su `cd` e
  vengono quindi effettivamente cercati). Nuovi `item_type` sconosciuti vengono elencati in
  `new_item_types` e salvati in `data/exports/unified_scan_last.json`.
- **Fase B (ricerca annunci per mercato):** scrive ogni valutazione **solo nel DB del mercato
  coerente**, applica soglia `min_buyback_price` e `BookRules` di quel mercato e cerca su
  Subito per codice esatto (`isbn_only`), eBay per parametro `gtin` esatto e Vinted limitato a
  `limit`. Di default l'output contiene **solo annunci trovati nella run corrente** sui
  marketplace richiesti (non vecchi listing sporchi di altri scrapers).
- `arbitrage legacy scan` resta alias identico (`handler` condiviso); `media scan` e `scan2`
  restano disponibili per compatibilità.
- File unici di nuovi codici prodotti dagli harvester nuovi:
  `data/candidates/harvest_latest_new_codes.txt` (ultima fonte) e
  `data/candidates/harvest_batch_new_codes.txt` (batch multi-fonte).

I file grezzi **restano**: la deduplica di Vinted e dei cataloghi li legge ancora.
Il registro viene aggiornato in parallelo, quindi i due livelli non divergono.

Per ogni codice il registro conserva:

- `identifier`: EAN-13 validato (ISBN-10 convertiti, UPC-12 con prefisso 0);
- `market` e `markets`: mercato principale e tutti i mercati in cui compare;
- `sources`: tutte le fonti che lo hanno trovato (si accumulano);
- `title`: il primo titolo non vuoto;
- `first_seen_at` / `last_seen_at`: primo import e ultimo import che lo ha visto;
- `state`, `next_review_at`, `discarded_reason`: stato di triage (sezione 3).

**Regola di assegnazione del mercato:** un ISBN che inizia per 978/979 va a
`books`. Un codice non ISBN va al mercato della fonte (`cd`, `dvd`, `games`,
`vinyl`). Un codice non ISBN presente solo in `books.db` va a `unknown`: è da
verificare a mano.

**Nota sulla colonna `sources`:** i codici importati dallo snapshot iniziale
hanno anche i percorsi di `data/exports/` e i nomi delle tabelle dei DB. È
provenienza vera ma verbosa. Non è un errore dei dati.

## 3. Stati di triage

Lo stato dice se un codice va rivalutato da Momox, quando e perché.

| Stato | Quando | Ricerca web | Prossima revisione (default) |
|---|---|---|---|
| `new` | scoperto, mai valutato | — | — |
| `candidate` | offerta ≥ soglia del mercato | sì | +14 giorni |
| `watch` | offerta tra soglia × `watch_ratio` e soglia | no | +30 giorni |
| `dormant` | offerta sopra soglia × `dormant_ratio` | no | +90 giorni |
| `dormant` | offerta sotto soglia × `dormant_ratio` | no | +180 giorni |
| `no_offer` | Momox non ha un'offerta | no | +120 giorni |
| `error` | errore di rete o HTTP | no | +1 giorno |
| `discarded` | scartato a mano, con motivo | no | — (mai sovrascritto) |

Le soglie in euro **non sono scritte nel codice**. Vengono da
`min_buyback_price` di ciascun mercato in `config/arbitrage.toml`
(libri 6,50 €, media 8,00 €). Se cambi la soglia, cambiano anche le fasce.

```toml
[triage]
watch_ratio = 0.375          # 0,375 × 8 € = 3 €
dormant_ratio = 0.0625       # 0,0625 × 8 € = 0,50 €
review_days_candidate = 14
review_days_watch = 30
review_days_dormant_mid = 90
review_days_dormant_low = 180
review_days_no_offer = 120
review_days_error = 1
```

### Effetto sullo scan

Quando un codice ha un'offerta o un "no offer" salvati e la sua revisione **non
è ancora dovuta**, lo scan non chiama Momox. Il dato salvato viene riusato e il
codice conta come `deferred` nel riepilogo.

Questo succede quando si rivaluta (`--reevaluate`, o il pulsante **Rivaluta**
della dashboard). Senza `--reevaluate` il comportamento è quello di sempre:
offerte e "no offer" già noti vengono riusati.

Per forzare comunque la rivalutazione:

```bash
.venv/bin/arbitrage legacy scan lista.txt --reevaluate --ignore-triage
```

`--ignore-triage` disattiva il controllo per quel comando soltanto. Vale per
`legacy value/scan`, `scan2`, `media value/scan`.

## 4. Comandi

### Registro

```bash
# Importa tutte le fonti note e applica il triage (idempotente)
.venv/bin/arbitrage codes sync
.venv/bin/arbitrage codes sync --dry-run      # calcola, non salva

# Ricalcola solo lo stato dalle valutazioni
.venv/bin/arbitrage codes triage --dry-run
.venv/bin/arbitrage codes triage

# Conteggi per stato e mercato
.venv/bin/arbitrage codes status
.venv/bin/arbitrage codes status --json

# Esporta (CSV con tutte le colonne, oppure TXT solo con i codici)
.venv/bin/arbitrage codes export --output /percorso/codici.csv
.venv/bin/arbitrage codes export --output /percorso/candidati.txt --format txt --state candidate
.venv/bin/arbitrage codes export --output /percorso/libri_dormienti.csv --state dormant --market books
```

### Report di triage (sola lettura)

```bash
.venv/bin/python scripts/triage_report.py
.venv/bin/python scripts/triage_report.py --market books --top 20
```

Mostra, per mercato, quanti codici ci sono per stato, quanti sono da rivalutare
adesso e i primi candidati.

### Scan

```bash
.venv/bin/arbitrage scan2 data/candidates/games/medimops.txt --market games --reevaluate
.venv/bin/arbitrage scan2 data/candidates/games/medimops.txt --market games --reevaluate --ignore-triage
```

## 5. Validazione: come controllare che il registro sia corretto

1. **Dopo ogni harvest**, `codes status`: il totale deve crescere dei codici
   trovati, senza duplicati.
2. **Prima di un sync**, `codes sync --dry-run`: mostra per ogni fonte quanti
   codici sono nuovi, aggiornati o non validi. Un numero alto di non validi è un
   segnale da controllare nel file sorgente.
3. **Dopo un sync**, rilanciare lo stesso sync: deve dare 0 nuovi e 0 cambi di
   stato. Se non è così, c'è un problema.
4. **Mercati**: `codes status` mostra la distribuzione. Un mercato con molti
   `unknown` va controllato, perché significa codici non ISBN senza fonte chiara.
5. **Campione a mano**: esporta i `candidate` con `codes export --state candidate`
   e verifica un paio di titoli e prezzi.

## 6. Portare i codici su un altro PC

Il registro sta in `data/`, quindi fa parte del backup standard. Servono:

- `data/` completa (incluso `data/registry/codes.db`);
- `.env` (trasferito in modo protetto);
- `codes/` è uno snapshot opzionale di sicurezza, non serve per ripristinare.

Sul PC nuovo:

```bash
.venv/bin/arbitrage codes status        # deve mostrare gli stessi conteggi
.venv/bin/arbitrage codes sync --dry-run # deve dare 0 nuovi
```

Se manca il registro ma ci sono i file grezzi, `codes sync` lo ricostruisce da
quelli. Se mancano sia il registro sia i file grezzi, bisogna ripristinare da
backup: il sync non può inventare codici.

Per una copia leggera dei soli codici da portare in giro:

```bash
.venv/bin/arbitrage codes export --output /supporto/codici_completi.csv
.venv/bin/arbitrage codes export --output /supporto/codici.txt --format txt
```

## 7. Limiti noti

- **Vinted e cataloghi scrivono ancora nei TXT** per la deduplica. Il registro li
  affianca ma non sostituisce ancora i file. Il passo successivo è far leggere la
  deduplica dal registro.
- **Lo stato `discarded` non ha un comando dedicato.** Oggi si imposta a mano
  sulla tabella `identifiers` con il motivo in `discarded_reason`. Un comando
  `codes discard` è da aggiungere.
- **Il registro non si aggiorna da solo dopo una valutazione.** Lo stato cambia
  quando si lancia `codes triage` o `codes sync`. Per un ciclo completo:
  scan, poi `codes sync`.
- **I codici non ISBN presenti solo in `books.db`** finiscono in `unknown`.
- **`first_seen_at` dei codici importati dallo snapshot** è la data di quel primo
  import, non la data reale della scoperta.
- **Una scrittura fallita nel registro durante un harvest** interrompe l'harvest
  con un errore esplicito. Il file grezzo è comunque scritto prima, quindi
  `codes sync` recupera il codice dopo.
