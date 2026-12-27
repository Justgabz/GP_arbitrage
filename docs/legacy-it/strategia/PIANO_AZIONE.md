# Piano d'azione

Il lavoro procede per fasi. Ogni fase si ferma e richiede una conferma esplicita
prima della successiva. Stato aggiornato al **19 novembre 2026**: codice, test e
documentazione sono allineati sullo stato attuale; il confronto live con il
vecchio flusso resta da fare.

## Fase 0 — Baseline e sicurezza delle modifiche (completata)

Obiettivo: poter modificare il codice senza perdere la possibilità di verificare
che i risultati siano rimasti gli stessi.

- dataset fisso di 30 ISBN;
- cattura di Momox, eBay e Vinted;
- fixture offline con credenziali oscurate;
- confronto automatico e `--fail-on-regression`;
- test pytest e selftest (oggi in `data/legacy/app/selftest.py`);
- documentazione di baseline, uso, sviluppo, architettura e migrazione.

**Criterio di uscita:** replay con zero regressioni. Raggiunto.

## Fase 1 — Valutazioni, analisi e business tracking (completata)

Obiettivo: capire il valore economico e misurare il denaro reale.

- analisi di mercato e valutazione del progetto;
- definizioni di incasso lordo/netto, COGS, margine, utile e ROI;
- registro di acquisti, vendite e spese;
- report globale e per mercato;
- nessuna logica fiscale o IVA.

**Criterio di uscita:** report coerente su dati di prova e documentazione
leggibile. Raggiunto. I registri economici reali, però, sono ancora vuoti:
vanno alimentati con transazioni vere.

## Fase 2 — Refactoring architetturale (completata)

Obiettivo: separare le responsabilità e introdurre storage e configurazione,
senza cambiare gli esiti sui dati registrati.

- package `core`, `integrations`, `markets`, `storage`, `diagnostics`, `cli`;
- configurazione centrale TOML;
- SQLite per mercato e registro economico per mercato;
- import legacy atomico con dry-run;
- pipeline libri con ripresa delle ricerche ed export;
- adapter Momox, eBay e Vinted testati offline.

**Criterio di uscita:** test verdi, replay senza regressioni. Raggiunto. All'epoca
erano 96 test; oggi sono 181.

## Fase 3 — Audit e consolidamento degli scraper (da autorizzare)

Obiettivo: rendere affidabili le fonti e chiudere i casi aperti.

Priorità aggiornata:

1. **Vinted 406.** Riprodurre l'apertura sessione fallita, aggiungere un retry
   mirato e un test che non mascheri l'errore.
2. **Subito.** Prova di lettura controllata; se funziona, modulo standalone con
   fixture e test. Se non funziona, documentare il blocco e chiudere il caso.
3. **Libraccio.** Capire il flusso autenticato con l'utente; nessuna automazione
   di credenziali. Se serve un account, il modulo resta manuale.
4. **Matching ISBN.** Ridurre i falsi positivi tra edizioni e annunci senza
   ISBN.
5. **Rate limit e retry.** Misurare latenza e blocchi reali, tarare i parametri.
6. **Confronto live.** Eseguere il nuovo percorso su un lotto reale e
   confrontarlo con il vecchio `test1.py`, poi registrare le transazioni in
   `data/business/<mercato>.db`.

L'ordine 4 della versione precedente (migrazione harvester) è stato assolto:
`arbitrage harvest vinted|catalogs|medimops` esiste e i moduli risiedono in
`markets/books/` e `integrations/catalogs/`. Resta il limite che i due
harvester librari scrivono ancora nei file TXT/CSV storici.

**Criterio di uscita:** ogni fonte ha un test offline, un comportamento
documentato e nessuna regressione sulla baseline.

## Fase 4 — Dashboard (completata in locale)

Obiettivo: controllare il sistema senza ricordare comandi. Implementata con la
standard library (`http.server`) e SPA statica, senza nuove dipendenze runtime.

- stato scansioni e occasioni per mercato;
- registro economico con filtri per mercato e canale;
- configurazione di soglie e percorsi in sola lettura;
- grafici di margine, ROI e vendite nel tempo su canvas;
- export e backup espliciti;
- avvio di scan libri o media dalla pagina **Scan**.

I database vengono aperti in sola lettura e non vengono creati guardandoli.

**Criterio di uscita:** raggiunto per le operazioni locali. Subito e Libraccio
restano fuori dalla dashboard finché non vengono implementati.

## Fase 5 — Architettura media (completata)

Obiettivo: gestire CD, DVD e videogiochi senza contaminare i libri.

- `MediaPipeline` unico per i tre mercati, con filtro `item_type` fail-closed;
- database di mercato e registro economico separati per ogni mercato;
- CLI `arbitrage media value|scan` con guardie reciproche verso i comandi libri;
- routing della dashboard in base a `pipeline = "books" | "media"`;
- Medimops come sorgente di EAN/ISBN, non come provider di valutazione.

**Criterio di uscita:** raggiunto a livello di architettura e test. Resta da
verificare sul campo il tipo restituito da Momox per CD e DVD.

## Backlog trasversale

| Priorità | Elemento | Stato |
|---|---|---|
| Alta | Prova live della nuova pipeline sullo stesso lotto del legacy | Da fare |
| Alta | Alimentazione dei registri economici con transazioni reali | Da fare |
| Alta | Riconciliazione cumulativa acquisto → vendite | Completata |
| Alta | Backup automatico dei database | Completato (`arbitrage db backup`) |
| Media | Importazione movimenti da CSV | Da fare |
| Media | Gestione resi e note di credito | Da fare |
| Media | Report per periodo (mese, trimestre) | Parziale (serie mensili in dashboard) |
| Media | Triage ISBN con storico, stati e coda attiva | Completato: vedi [GESTIONE_CODICI.md](../GESTIONE_CODICI.md) |
| Bassa | Conversione valutaria | Da fare |
| Bassa | Supporto videogiochi | Architettura completata; validazione live mancante |

Il piano dettagliato del triage è in
[PIANO_analisi_mercato.md](../../PIANO_analisi_mercato.md).

## Regole permanenti

- `main` non viene toccato senza richiesta.
- Nessun commit, branch o tag senza conferma.
- Nessuna rimozione definitiva dei file legacy senza conferma: l'archivio in
  `data/legacy/app/` resta come riferimento e viene usato dal confronto offline.
- Nessuna logica fiscale finché non viene richiesta esplicitamente.
- Ogni modifica è accettabile solo se test e replay non peggiorano, salvo
  differenze motivate e documentate.
