# Valutazione del progetto

Valutazione dello stato al **19 novembre 2026**, dopo le Fasi 0, 1, 2, 4 e 5.
Non è una descrizione pubblicitaria: elenca cosa funziona, cosa manca e cosa
può rompersi. I numeri dei database sono stati rilevati sui file locali.

## Cosa è stato costruito

| Area | Stato |
|---|---|
| Baseline deterministica | 30 ISBN Momox, 3 annunci eBay, 23 Vinted, replay senza regressioni |
| Test offline | 192 test pytest, nessuna rete o credenziale richiesta |
| Selftest legacy | 13 OK, 1 skip noto (`subito`), 0 fail (in `data/legacy/app/`) |
| Configurazione | `config/arbitrage.toml` con percorsi, mercati, soglie e integrazioni |
| Modelli e calcoli | `core/` senza I/O, prezzi in centesimi, economia in `Decimal` |
| Storage | SQLite per mercato + registro economico separato per ogni mercato |
| Pipeline libri | valutazione, ricerca, ripresa ricerche, occasioni, storico ed export (scan legacy, invariato) |
| Pipeline media | motore unico per CD/DVD/giochi/vinili con filtro `item_type` fail-closed |
| Secondo scan | `scan2` (discovery) per libri e media da Medimops, libri nello stesso `books.db` |
| Raccolta EAN | `harvest medimops` per tutti i mercati, gestibile dalla dashboard; harvester librari migrati come moduli |
| Export leggibili | sette file per mercato, incluso `momox_results.json` con valutazione, scraper e candidati |
| Adapter | Momox, eBay e Vinted riscritti e testati offline |
| CLI | `doctor`, `bench`, `db`, `value`, `scan`, `media`, `harvest`, `business`, `dashboard` |
| Dashboard | pannello locale read-only con scan, export e backup |
| Import legacy | 6.098 record, conteggi coincidenti, file originale intatto |

Dati presenti nei database: `books` 6.099 valutazioni, 7.181 voci nello storico,
16.096 annunci, 313 occasioni; `games` 120 valutazioni, 781 annunci e 106
occasioni. I file candidati Medimops sono presenti in tutti i mercati (books 83,
CD 36, DVD 20, giochi 258, vinili 89) e i corrispondenti export contengono
sette file ciascuno, incluso `momox_results.json`. CD, DVD e vinili hanno ancora
zero valutazioni. I registri economici non contengono ancora alcuna transazione.

## Punti di forza

1. **Riproducibilità.** Baseline e fixture permettono di confrontare versioni
   diverse sullo stesso input, senza dipendere dal mercato live.
2. **Separazione delle responsabilità.** Valutazione, ricerca, regole e
   persistenza sono moduli distinti; `core/` non fa rete né disco.
3. **Dati separati.** Ogni mercato ha un DB di mercato e un registro economico
   propri. L'aggregato globale è calcolato in sola lettura.
4. **Percorsi e soglie configurabili.** Non ci sono valori sparsi nel codice;
   la dashboard applica gli stessi runner della CLI.
5. **Nessuna segretezza nei dati.** Token e cookie restano in ambiente e non
   finiscono in configurazione, export o fixture.
6. **Legacy conservato.** Il codice storico è archiviato in `data/legacy/app/`
   e usato solo per il confronto offline, senza interrompere il flusso attuale.

## Debolezze e debito tecnico

1. **Manca la prova live.** Nessuno ha ancora confrontato la nuova pipeline con
   il vecchio flusso su un lotto reale: il confronto offline copre solo 2 ISBN.
2. **Registri economici vuoti.** Senza acquisti, vendite e spese reali non si
   può misurare margine netto, ROI, tasso di accettazione o rotazione.
3. **Subito assente** e **Libraccio bloccato** dal flusso autenticato.
4. **Vinted fragile.** In apertura sessione può restituire HTTP 406; il
   comportamento non è gestito in modo esplicito.
5. **Triage non implementato.** Lo storico c'è (`valuation_history`), ma non
   esistono stati `dormant`, `next_review_at`, coda attiva né esperimenti sulla
   cadenza di rivalutazione.
6. **Classificazione "no price".** `MomoxClient` tratta ancora la risposta senza
   prezzo e senza status come `error`, mentre i 3.399 record storici sono già
   stati riclassificati come `no_offer` nel DB.
7. **Harvester librari ibridi.** Sono moduli nuovi, ma scrivono ancora nei file
   TXT/CSV storici invece che nella tabella `harvest_candidates`.
8. **Dipendenze non dichiarate.** `python-dotenv` e `vinted-scraper` sono usati
   a runtime ma assenti da `pyproject.toml`: ricreando il venv gli harvester
   potrebbero non partire.
9. **CD/DVD non validati.** I tipi `item_type` Momox vanno verificati con EAN
   reali; la pipeline è fail-closed, quindi oggi non produce occasioni errate,
   ma nemmeno risultati.

## Rischi tecnici

| Rischio | Impatto | Mitigazione |
|---|---|---|
| Divergenza legacy/nuovo | Risultati diversi tra i due percorsi | Replay e test condivisi prima di ogni modifica; prova live da fare |
| Offerta Momox cambiata | Acquisto in perdita | Data di verifica salvata, controllo prima dell'acquisto |
| Blocco o rate limit | Scansione incompleta | `AdaptiveDelay`, ripresa da `search_state`, pagine dettaglio Vinted disattivate |
| Dati senza costo | Utile sovrastimato | `uncosted_sales`, `known_profit`, ROI prudente |
| Perdita del database | Storico non ricostruibile | `arbitrage db backup`, export JSON/CSV |
| Credenziali committate | Esposizione | `.gitignore`, oscuramento nelle fixture, `doctor` stampa solo la presenza |
| Triage assente | Chiamate Momox e ricerche inutili quando i codici crescono | Piano pronto in `PIANO_analisi_mercato.md`, da implementare con dati reali |

## Giudizio per area

### Libri

La pipeline è pronta per un uso controllato: valutazione, ricerca, occasioni,
persistenza, storico ed export funzionano e sono testati offline. Prima di
considerarla matura mancano la prova live, la gestione esplicita di Vinted 406
e la classificazione coerente di `no price`.

### Media

L'architettura è completa e i giochi hanno già dati reali raccolti da Medimops.
CD e DVD sono configurati ma vuoti: la prossima verifica utile è una piccola
prova live con EAN noti per confermare i tipi restituiti da Momox.

### Business e dashboard

Il registro copre acquisti, vendite, incassi, margini e ROI, e la dashboard lo
mostra con filtri e grafici. È adatto a misurare l'attività reale, ma richiede
inserimento manuale: finché i DB sono vuoti, ogni cifra è una stima.

## Raccomandazione

1. Eseguire una scansione libri su un lotto controllato e confrontarla con
   `test1.py`, poi registrare le transazioni reali per almeno un ciclo completo.
2. Solo dopo autorizzare la Fase 3: audit degli scraper, Vinted 406, Subito e
   Libraccio.
3. Avviare il triage dello storico (Fase 1 e 2 del piano di mercato) prima che
   il numero di codici cresca: serve per non rivalutare ISBN senza potenziale.
4. Fare una prova CD/DVD con EAN reali e dichiarare le dipendenze mancanti in
   `pyproject.toml`.
