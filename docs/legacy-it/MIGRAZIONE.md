# Migrazione dal codice legacy

## Stato

La migrazione del codice è completata a livello di architettura, ma non è
ancora dichiarata conclusa: manca la prova live di equivalenza e la conferma
dell'utente. I file operativi della vecchia cartella `personal_experiment_1.0/`
sono stati archiviati in `data/legacy/app/` e rimossi dal working tree; la
storia Git conserva gli originali. `data/` è esclusa da Git, quindi l'archivio
locale non viene versionato.

Il codice legacy **non è più il percorso operativo**, ma resta utilizzabile per
il confronto: `scripts/compare_pipelines_offline.py` esegue ancora
`data/legacy/app/test1.py` sulle fixture registrate.

## Mappatura

| Vecchio percorso | Nuovo percorso | Stato |
|---|---|---|
| `test1.py` | `markets/books/pipeline.py` | Nuova pipeline disponibile e testata |
| `momox_connector/momox_search.py` | `integrations/buyback/momox.py` | Migrato e testato offline |
| `estrai_altri_libri.py` | `markets/books/harvest_catalogs.py` | Migrato come modulo; scrive ancora i file TXT/CSV storici |
| `vinted_reverse_search.py` | `markets/books/harvest_vinted.py` | Migrato come modulo; usa i file TXT/JSON storici |
| `enrich_books.py` / `title_lookup.py` | `integrations/enrichment/title_lookup.py` | Migrato e usato da `harvest_vinted` |
| `book_business/buyback/momox.py` | `integrations/buyback/momox.py` | Migrato e testato |
| `book_business/scrapers/` | `integrations/marketplaces/` | eBay e Vinted migrati |
| cataloghi Medimops | `integrations/catalogs/medimops.py` | Nuova sorgente di EAN per tutti i mercati |
| `momox_results.json` | `data/markets/books.db` | Import disponibile e verificato |

Subito è stato aggiunto come adapter nella nuova architettura e può essere
usato come scraper, ma richiede ancora una prova su annunci reali. Libraccio
non è stato migrato: richiede un flusso autenticato.

## Confronto con il vecchio flusso

`main` non viene modificato. Il confronto affidabile non è "esegui due volte e
guarda cosa esce", perché i dati online cambiano. Si usano le fixture registrate
dalla baseline, che congelano le risposte HTTP su un input fisso.

Tre verifiche distinte, da non confondere:

1. `scripts/replay_baseline.py` esegue gli adapter **legacy** sulle fixture:
   dimostra che il codice vecchio è stabile, non che il nuovo sia equivalente.
2. `scripts/compare_new_vs_baseline.py` esegue i **nuovi adapter** sulle stesse
   fixture e li confronta con gli snapshot.
3. `scripts/compare_pipelines_offline.py` esegue `test1.py` e la nuova
   `BooksPipeline` sullo stesso input e confronta valutazioni, annunci e
   occasioni.

Risultati registrati:

| Verifica | Componente | Record | Differenze |
|---|---|---|---|
| Replay legacy | Momox / eBay / Vinted | 30 / 3 / 23 | 0 regressioni |
| Nuovi adapter vs baseline | Momox / eBay / Vinted | 30 / 3 / 23 | 0 |
| Pipeline end-to-end (2 ISBN) | Valutazioni / annunci / occasioni | 2 / 26 / 7 | 0 |

Il confronto end-to-end copre solo i 2 ISBN per cui esistono fixture eBay/Vinted;
gli altri 9 ISBN sopra soglia hanno solo la valutazione Momox. Dettagli e limiti
sono in [BASELINE.md](BASELINE.md).

## Import dei dati storici

```bash
.venv/bin/arbitrage db import-legacy --dry-run
.venv/bin/arbitrage db import-legacy

.venv/bin/python scripts/migrate_legacy.py --dry-run
.venv/bin/python scripts/migrate_legacy.py
```

Caratteristiche: file originale non modificato, import in una sola transazione,
record malformati contati e saltati, conteggi attesi confrontati con quelli
scritti, URL duplicati tra `listings` e `best_listings` deduplicati.

Verifica eseguita su una configurazione temporanea:

| Voce | Valore |
|---|---|
| Record | 6.098 |
| Offerte | 2.699 |
| Senza offerta | 3.399 |
| Errori | 0 |
| Ricerche precedenti | 482 identificatori |
| Annunci memorizzati | 11.143 su 11.809 rilevati |
| Conteggi di stato | Coincidenti |

La differenza sugli annunci è attesa per la deduplicazione degli URL.

## Cosa manca prima di considerare la migrazione conclusa

1. Provare la nuova pipeline su un lotto reale e confrontarla con `test1.py`
   (il confronto offline è verde; manca la prova live).
2. Registrare fixture eBay/Vinted per i 9 ISBN sopra soglia ancora scoperti.
3. Gestire esplicitamente il caso Vinted HTTP 406.
4. Validare Subito su annunci reali e chiudere o documentare Libraccio.
5. Portare i due harvester librari a scrivere in `harvest_candidates`, mantenendoli
   separati dalla pipeline di scan.
6. Allineare la classificazione di "Momox response contains no price" a
   `no_offer`, come già fatto sui dati storici.
7. Ottenere la conferma dell'utente prima di eliminare definitivamente
   l'archivio in `data/legacy/app/`.

## Dati legacy e Git

`.gitignore` esclude `data/`, `.env` e gli artefatti dei test. I file legacy
rimossi dal working tree restano nella storia Git: non è stata riscritta alcuna
storia e non è stato forzato alcun commit. Prima di una pulizia definitiva:

1. verificare che l'archivio `data/legacy/app/` contenga ancora `momox_results.json`
   e gli harvester originali;
2. mantenere il DB `data/markets/books.db` e un backup recente;
3. mantenere l'originale in sola lettura;
4. abilitare la nuova pipeline solo dopo il test dell'utente.
