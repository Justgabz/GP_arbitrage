

# INFO D'USO
- venv/bin/arbitrage dashboard: apre dashboard ; accoglie anche opzioni
# SPIEGAZIONI
venv/bin contiene gli eseguibili
venv/bin/arbitrage è un comando dentro il venv.
se gli passo l'argomento dashboard, argomento posizionale.
Quindi la regola è: arbitrage <sottocomando> [opzioni].

# PER CAPIRE IL CODICE GUARDA GLI APPUNTI CHE PRENDO SU ARCHITETTURA.MD

Focus Umano (dove si genera il profitto): Devi concentrarti esclusivamente sulla logica e sugli algoritmi di scraping, retrieving dei codici (ISBN/EAN) e gestione degli annunci. L'AI non riesce a gestirli al 100% in autonomia, quindi è qui che devi saper mettere mano personalmente.

Audit da fare con l'agente: Fatti elencare e spiegare nel dettaglio tutti i componenti critici del flusso: criteri di ricerca, filtri applicati, cosa viene salvato, cosa viene scartato, quali dati vengono analizzati (e quali ignorati) e come vengono letti.

Area delegabile all'AI: Tutto il resto — organizzazione delle cartelle, gestione generale del progetto, interfaccia grafica (GUI) e tracciamento di entrate e uscite.

Motore di valutazione e rischio (nel Focus Umano): Oltre a scraping e codici, tieni sotto controllo diretto le regole di margine netto (includendo spedizione e commissioni) e i filtri anti-rifiuto di Momox (es. testi universitari sottolineati, edizioni regionali errate, dischi senza manuale).

Specifiche a priori (integrazione all'Audit): Usa l'audit solo per verificare il codice già scritto. Per ogni nuova funzione, inverti il flusso: scrivi prima tu le regole esatte (filtri, campi da leggere, gestione anti-bot) e poi fai tradurre tutto in codice all'AI.

Analisi dei numeri (precisazione sull'Area Delegabile): Delega all'AI il codice e la dashboard per tracciare entrate e uscite, ma mantieni tu il controllo sull'analisi dei dati reali (ROI netto per categoria, tasso di scarto, monitoraggio soglie DAC7), perché sono l'unico modo per capire se i tuoi filtri stanno davvero generando profitto.

# CONTROLLO PIPELINE — DA FARE SEMPRE (Focus Umano)
**Devi controllarla tu.** Harvester e scan2 scelgono quali codici provare e quali annunci usare: l'AI può preparare dashboard, file ed export, ma la verifica finale sul campo resta tua.

Dove guardare (tutti e tre gli harvester):
- Dashboard → **Harvester**: selettore **Harvester da avviare** = `Tutti` (Medimops → Vinted → Cataloghi, in sequenza) oppure uno singolare. Stato mostra la sorgente corrente; il risultato ha una riga per harvester. API: `POST /api/harvest` con `{"target": "all"|"medimops"|"vinted"|"catalogs"}`, `GET /api/harvesters`, `/api/harvest/status`, `POST /api/harvest/cancel`.
- **Medimops** (tutti i mercati): cataloghi, batch, limite, pagine massime, delay, **Rigenera file da DB**; CLI `venv/bin/arbitrage harvest medimops --list-catalogs` / `--limit N --batch-size N --max-pages N`.
- **Vinted** (solo libri): dalla dashboard usa **Pagine max per catalogo** (0 = 10); da CLI `venv/bin/arbitrage harvest vinted --mode isbn` (default; `--details` sconsigliato, causa 429). Esito: `data/estrazione_libri/isbn_potenziali.txt`, cache `data/estrazione_libri/`.
- **Cataloghi Simone / Open Library** (solo libri): dalla dashboard usa **Limite nuovi codici** (0 = fino ad Annulla); da CLI `venv/bin/arbitrage harvest catalogs --list-catalogs`, `--catalog ...`, `--limit N`, `--resume` / `--restart`. Riprende dal checkpoint salvato in `data/estrazione_libri/`.
- Codici trovati: `data/candidates/<mercato>/medimops.txt` e tabella `harvest_candidates` in `data/markets/<mercato>.db` (Medimops); i file TXT/cache di Vinted e cataloghi sopra.
- Secondo scan: dashboard → **Scan discovery** (spunte **Rivaluta** / **Ripeti ricerche**) oppure `venv/bin/arbitrage scan2 <file> --market <mercato>`.
- Esito: `data/exports/<mercato>/momox_results.json` + tabelle `valuations`, `listings`, `opportunities`, `search_state`; log recenti in `/tmp/opencode/scan2-*.log`.

Check minimo: righe del file = candidati nel DB; contatori `offers`, `below_threshold`, `wrong_item_type`, `skipped_searches`, `opportunities`; nel JSON `valutato`, `esito`, `scrapers_searched`, `best_listing`; battere Momox > 8 € (6,50 € libri) e margine lordo > 4 €.

Batch/limite: `100` = fino a 100 prodotti per catalogo per giro; `0` = nessun tetto, si ferma solo a esaurimento cataloghi, `--max-pages` o `Ctrl+C`. Se i dati sembrano vecchi: spunta **Rivaluta** + **Ripeti ricerche**, poi rigenera l'export.

# ALGORITMO ANNUNCI E OCCASIONI — SCRAPERS (Focus Umano)
**Devi controllare anche qui.** Sono gli scrapers a decidere quali annunci vedere e quali diventano occasioni: i contatori da soli non bastano.

Dove guardare:
- `config/arbitrage.toml`: `[markets.<mercato>.discovery]` (libri) e `[markets.<mercato>.media]` (altri) → `scrapers`, `ebay_category_ids`, `ebay_condition`, `item_types`, `allow_unknown_item_type`; `[integrations.ebay]` / `[integrations.vinted]` → marketplace, condizioni, pagine, `per_page`, delay.
- Codice: `src/arbitrage/markets/discovery/scan_runner.py::build_scrapers` (costruisce eBay/Vinted), `src/arbitrage/integrations/marketplaces/ebay.py` e `vinted.py` (query, filtri, paginazione), `MediaPipeline` (filtro `item_type`, scelta del `best_listing`, soglie), `src/arbitrage/markets/books/rules.py` (margine e costi).
- Comandi: `venv/bin/arbitrage scan2 <file> --market <mercato> --scrapers ebay vinted --limit N`; dashboard → **Scan discovery** con **Ripeti ricerche** (`--force`) per rivedere gli annunci già salvati.
- Dati: tabelle `listings`, `opportunities`, `search_state` in `data/markets/<mercato>.db`; `data/exports/<mercato>/momox_results.json` con `scrapers_searched`, `best_listing`, `esito`.

Check minimo: gli annunci sono davvero lo stesso prodotto (titolo/`item_type` corretto), prezzi e spedizione coerenti, condizione richiesta rispettata, nessun falso positivo tra le occasioni; Momox > 8 € (6,50 € libri) e margine lordo > 4 €; `wrong_item_type` e `below_threshold` non devono nascondere candidati buoni.

apparentemente c'è qualche problema con lo scraper di vinted : errore 406 