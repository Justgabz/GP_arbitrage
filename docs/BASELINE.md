# Baseline della Fase 0

Data di cattura: **9 novembre 2026**. Il baseline appartiene al codice in
`data/legacy/app/`, prima del refactoring architetturale.

## Perché serve

Confrontare due esecuzioni live non dimostra una regressione: annunci e prezzi
cambiano nel tempo. Le fixture registrano una risposta una sola volta e
permettono di eseguire versioni diverse sullo stesso input.

## Dataset

`tests/datasets/books_baseline.txt` contiene 30 ISBN univoci, scelti dai dati
storici per coprire offerte e risposte `no_offer`. Il file è versionato perché
contiene soltanto identificatori bibliografici, non dati personali.

## Risultati registrati

| Componente | Risultato |
|---|---|
| Momox | 30 record: 16 `offer`, 14 `no_offer`, 0 errori |
| Valore complessivo delle offerte | 367,26 € |
| Offerta media / mediana | 22,95 € / 21,30 € |
| eBay | 3 annunci su 2 ISBN; spedizione presente su tutti |
| Vinted | 23 annunci su 2 ISBN; spedizione non disponibile dal client attuale |

Il replay offline ha riprodotto tutti i record con **zero cambiamenti di stato,
prezzo, spedizione o metadati**.

Durante i tentativi live Vinted ha restituito una volta HTTP 406 in apertura
sessione e ha funzionato al tentativo successivo. Il fatto è registrato come
comportamento da analizzare nella Fase 3; il sistema di cattura non lo
trasforma in un falso successo.

## Confronto nuovo codice vs baseline (offline)

Due script eseguono il codice nuovo sulle stesse fixture e confrontano i
risultati con la baseline, senza rete e senza toccare i database reali.

### Livello adapter

```bash
.venv/bin/python scripts/compare_new_vs_baseline.py \
  --fail-on-difference
```

Esegue i nuovi adapter Momox, eBay e Vinted sulle fixture registrate dal legacy.
Risultato attuale:

| Componente | Baseline | Nuovo | Differenze |
|---|---|---|---|
| Momox | 30 | 30 | 0 (stessi ISBN, stati e prezzi) |
| eBay | 3 | 3 | 0 (stessi URL, prezzi e spedizioni) |
| Vinted | 23 | 23 | 0 (stessi URL e prezzi) |

Codice di uscita 0: nessuna differenza. Codice 1: almeno un identificatore,
annuncio, prezzo o metadato non coincide.

### Livello pipeline completa

```bash
.venv/bin/python scripts/compare_pipelines_offline.py
```

Esegue `data/legacy/app/test1.py` (archiviato) e la nuova `BooksPipeline` sulle stesse
fixture, poi confronta valutazioni, annunci e occasioni. Risultato attuale sul
sottoinsieme coperto dalle fixture eBay/Vinted (2 ISBN):

| Voce | Legacy | Nuovo | Differenze |
|---|---|---|---|
| Valutazioni | 2 | 2 | 0 |
| Annunci | 26 | 26 | 0 |
| Occasioni | 7 | 7 | 0 |

Il confronto normalizza i prezzi ai centesimi: il nuovo database salva interi in
centesimi e li riesporta con due decimali (`20.00`), mentre il legacy conserva
la forma originale (`20.0`). Non è una differenza di valore.

**Limite attuale:** le fixture eBay/Vinted sono state registrate solo per i due
ISBN interrogati durante la cattura. Gli altri 9 ISBN con offerta Momox sopra
soglia non hanno fixture di annunci, quindi il confronto end-to-end non li
copre. Il livello adapter copre invece tutte le 30 valutazioni Momox. Per
estendere il confronto servono nuove fixture, non una modifica al codice.

Nessuno dei due script dimostra l'equivalenza su dati live: quella richiede una
prova controllata dell'utente, perché annunci e prezzi cambiano nel tempo.

## File locali

```
data/baseline/books/
├── manifest.json
├── momox_snapshot.json
├── ebay_snapshot.json
├── vinted_snapshot.json
└── fixtures/
    ├── momox/
    ├── ebay/
    └── vinted/

data/replay/books/
├── momox_snapshot.json
├── ebay_snapshot.json
├── vinted_snapshot.json
├── momox_diff.json
├── ebay_diff.json
├── vinted_diff.json
└── replay_summary.json
```

`data/` è ignorata da Git. Le fixture oscurano token, credenziali e cookie; non
vanno comunque pubblicate senza una verifica.

## Verifica dopo una modifica

```bash
.venv/bin/python scripts/replay_baseline.py --fail-on-regression
```

Codice di uscita 0: nessuna regressione. Codice 1: almeno un'offerta è diventata
`no_offer`/`error`, oppure un annuncio registrato non viene più restituito.

Per il dettaglio:

```bash
.venv/bin/arbitrage bench compare \
  data/baseline/books/momox_snapshot.json data/replay/books/momox_snapshot.json
```

## Nuova cattura live

Richiede credenziali valide e va fatta con moderazione:

```bash
# Solo Momox, tutto il dataset
.venv/bin/python scripts/capture_baseline.py

# Aggiunge eBay ai primi due ISBN del dataset
.venv/bin/python scripts/capture_baseline.py --include-ebay

# Aggiorna soltanto componenti specifici
.venv/bin/python scripts/capture_baseline.py \
  --ebay-only --ebay-isbns 9788821457111 9788821455414
.venv/bin/python scripts/capture_baseline.py \
  --vinted-only --vinted-isbns 9788821457111 9788821455414
```

Una nuova cattura aggiorna il riferimento: non usarla per "far passare" un test
dopo una regressione senza prima capirne la causa.
