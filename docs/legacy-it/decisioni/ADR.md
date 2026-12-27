# Decisioni architetturali

Registro sintetico delle scelte che influenzano più moduli. Ogni decisione
indica contesto, scelta e conseguenze.

## ADR-001 — SQLite, un file per mercato

**Stato:** mercato confermato; la parte economica è stata superata da ADR-012.

**Contesto:** libri e mercati media hanno dati diversi ma struttura simile. Il
denaro reale è comune.

**Decisione:** un database SQLite per mercato (`data/markets/books.db`,
`cd.db`, `dvd.db`, `games.db`). La versione iniziale usava un unico
`data/business.db` con righe taggate per mercato; ora ogni mercato ha anche il
proprio registro economico.

**Conseguenze:** una pipeline non può leggere il database di un altro mercato;
l'aggregato globale è calcolato in sola lettura; gli export restano separati per
mercato. SQLite è locale, transazionale e leggibile dalla dashboard.

## ADR-002 — Prezzi in centesimi, economia in Decimal

**Contesto:** i float introducono errori nei totali.

**Decisione:** i prezzi sono interi in centesimi nel database; i calcoli
economici usano `Decimal` e arrotondano ai centesimi con `ROUND_HALF_UP`.

**Conseguenze:** nessun errore di virgola mobile persistito; conversioni
esplicite ai bordi; i ratio sono arrotondati a quattro decimali.

## ADR-003 — Configurazione TOML, segreti in ambiente

**Contesto:** soglie e percorsi cambiano spesso; le credenziali non devono
finire nel repository.

**Decisione:** `config/arbitrage.toml` contiene solo impostazioni non segrete.
Token e credenziali restano in variabili d'ambiente caricate dal `.env` legacy.

**Conseguenze:** un'unica fonte per i parametri; nessun segreto in configurazione
o export; `--config` permette configurazioni di test isolate.

## ADR-004 — Baseline deterministico prima del refactoring

**Contesto:** confrontare due esecuzioni live non dimostra nulla, perché il
mercato cambia.

**Decisione:** registrare risposte HTTP sanificate e rieseguire il codice sulle
stesse fixture. Il confronto produce regressioni esplicite.

**Conseguenze:** le modifiche sono verificabili offline; le fixture non
sostituiscono i test live; ogni nuova fonte richiede la propria fixture.

## ADR-005 — La soglia resta il margine lordo

**Contesto:** le stime di spedizione, commissione e packaging sono ipotesi.

**Decisione:** un annuncio è un'occasione se
`prezzo_riacquisto − prezzo_annuncio > margine_lordo_minimo`. Le stime servono
solo a mostrare il margine netto previsto.

**Conseguenze:** regola stabile e facile da spiegare; il margine netto è
informativo, non selettivo; cambiare la regola non richiede modificare i dati.

## ADR-006 — Ruoli separati e non sovrapposti

**Contesto:** valutazione, ricerca annunci e raccolta ISBN hanno ritmi e rischi
diversi.

**Decisione:** `markets/books/valuation.py` valuta, gli adapter cercano annunci,
`rules.py` decide, `pipeline.py` coordina. Gli harvester restano separati.

**Conseguenze:** ogni modulo è testabile da solo; una fonte rotta non blocca la
valutazione; la migrazione degli harvester può avvenire senza riscrivere la
pipeline.

## ADR-007 — Export JSON/CSV come fotografia, non come fonte di verità

**Contesto:** serve leggere i dati senza SQLite, ma non si vogliono due
archivi da mantenere allineati.

**Decisione:** gli export vengono rigenerati dal database e sono di sola
lettura. Le modifiche passano dal database.

**Conseguenze:** nessun conflitto tra copie; gli export possono essere cancellati
e ricreati; chi vuole analizzare i dati usa JSON o CSV.

## ADR-008 — Il legacy resta finché non è dimostrata l'equivalenza

**Stato:** superato di fatto. I file operativi sono stati archiviati in
`data/legacy/app/` e rimossi dalla cartella di lavoro; l'equivalenza offline è
verificata, ma la prova live e la conferma dell'utente per una rimozione
definitiva mancano ancora.

**Contesto:** `test1.py`, gli harvester e `momox_search.py` erano usati
quotidianamente quando è iniziato il refactoring.

**Decisione originale:** non eliminare né spostare i file legacy finché test e
replay non confermavano l'equivalenza e l'utente non approvava.

**Decisione applicata:** archiviare il codice in `data/legacy/app/` (escluso da
Git), usarlo solo nel confronto offline e conservare gli originali nella storia
Git. I percorsi operativi sono ora quelli del package `arbitrage`.

**Conseguenze:** nessuna interruzione operativa, ma il confronto end-to-end
resta limitato ai 2 ISBN con fixture marketplace; la prova live resta un
prerequisito per chiudere la migrazione.

## ADR-009 — Nessuna logica fiscale in questa fase

**Contesto:** IVA, imposte e contributi dipendono dal regime personale e
cambiano nel tempo.

**Decisione:** il registro misura incassi, costi, margini e ROI al lordo della
fiscalità.

**Conseguenze:** i numeri sono confrontabili e semplici; la parte fiscale verrà
aggiunta separatamente se richiesta; nessun dato fiscale viene dedotto.

## ADR-010 — Nessuna logica videogiochi prima della validazione dei libri

**Stato:** superato da ADR-012.

**Contesto:** il refactoring deve prima dimostrarsi stabile sul mercato
esistente.

**Decisione:** `games.db` e la configurazione del mercato sono solo segnaposto.
Nessun adapter, pipeline o test giochi viene implementato ora.

## ADR-011 — Dashboard locale con standard library e accesso read-only

**Contesto:** serviva un pannello di controllo per stato scansioni, occasioni,
registro economico, configurazione, export e backup, senza introdurre nuove
dipendenze runtime né rischiare di alterare i database solo guardandoli.

**Decisione:** la dashboard usa `http.server` della standard library con una SPA
statica (HTML/CSS/JS). I database vengono aperti in modalità `read_only=True`
(`mode=ro` + `PRAGMA query_only = ON`) e solo dopo `Path.is_file()`. Le uniche
scritture sono esplicite: export e backup. Il backup usa
`sqlite3.Connection.backup` in un file temporaneo poi spostato. La CSP consente
stili inline ma non script inline.

**Conseguenze:** nessuna dipendenza nuova; nessun database viene creato o
modificato dalla lettura; backup consistenti anche con `-wal`/`-shm`; la
dashboard resta locale e non autenticata. I grafici sono canvas senza librerie
esterne.

## ADR-012 — Un motore media, mercati configurati e registri economici isolati

**Contesto:** CD, DVD e videogiochi condividono lo stesso flusso (EAN/UPC →
valutazione → annunci → regole → occasioni), ma non devono contaminare i libri.
Serve anche un punto chiaro per aggiungere in futuro Medimops come provider.

**Decisione:**

- `MediaPipeline` è unico; `cd`, `dvd` e `games` sono configurazioni con
  `item_types`, soglie e stime proprie.
- Non eredita da `BooksPipeline`; riusa i moduli generici
  (`BookValuationService`, `BookRules`, `export_market`, adapter e storage).
- Il filtro `item_type` è fail-closed: tipo assente/non consentito salta gli
  scraper e produce un conteggio esplicito, senza creare occasioni.
- Ogni mercato ha un database di mercato e un database economico dedicati. I
  percorsi devono essere tutti diversi; la configurazione rifiuta ibridi.
- L'economia globale è un'aggregazione in sola lettura. Gli ID acquisto sono
  locali e non vengono mai risolti in un altro registro.
- Il provider di valutazione è scelto da `build_provider`; Medimops si aggiunge
  implementando `BuybackProvider` e un ramo della factory.
- La CLI espone `arbitrage media value|scan`; i comandi libri e media si
  rifiutano a vicenda. La dashboard instrada in base a `pipeline`.

**Conseguenze:** un nuovo mercato media compatibile con EAN richiede
configurazione e test, non un nuovo algoritmo. I libri restano invariati e
verificati dallo stesso baseline. Costo accettato: più file SQLite da
inizializzare e includere nei backup, con nomi espliciti per evitare collisioni."
