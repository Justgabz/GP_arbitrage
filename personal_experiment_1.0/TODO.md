# TODO - GP Arbitrage

Organizzato per priorità. Aggiornare man mano che i task vengono completati.

## P0 - CRITICO (Impatto immediato sulla redditività)

| Task | File | Stato | Note |
|---|---|---|---|
| **Sourcing media non-libro (giochi, CD, DVD, vinili)** | `global_arbitrage.py`, `vinted_connector/`, `ebay_connector/` | [ ] Da fare | La valutazione Momox multi-categoria è pronta (`global_arbitrage.py`, `--scan`). Manca la ricerca automatica degli annunci: cataloghi Vinted per videogiochi/CD/DVD, categoria eBay corretta e matching per titolo/EAN. Nel frattempo usare `--scan` nei mercatini. |
| **Adapter Momox Fashion (vestiti)** | Nuovo modulo `book_business/buyback/momox_fashion.py` | [ ] Da fare | momox.it copre solo media. L'abbigliamento passa da momox fashion e richiede marca, taglia e condizioni, non un semplice EAN. Verificare se esiste un endpoint accessibile con le credenziali attuali; altrimenti flusso manuale/app. |
| **Definire i canali di recupero per libri evidenziati/rifiutati** | `PIANO_analisi_mercato.md` §3.7 | [ ] Da fare | Prima di acquistare libri evidenziati/sottolineati: verificare la policy Momox e il costo del reso, scegliere 2 canali di uscita (uno locale e uno online), testare 10-20 libri e misurare il ricavo netto. Studiare Libraccio come salvataggio e mappare le librerie locali di Catania come ultima spiaggia. Regola: non comprare un libro evidenziato se il recupero locale atteso non copre costo + margine. Checklist completa nel piano. |
| **Aggiungere paginazione a Vinted in test1.py** | `vinted_connector/scraper_working.py` | [x] Fatto | `VintedBrowseScraper` ora scorre fino a 10 pagine (configurabili via `max_pages`), con delay tra richieste, stop su HTTP 400 / pagina vuota / pagina ripetuta e deduplica degli annunci. Aggiunti `--vinted-max-pages`, `--vinted-per-page` e `--test-vinted-isbn` per verificare la paginazione su un singolo ISBN. |
| **Integrare Subito.it nel flusso principale** | `subito_connector/*`, `test1.py`, `book_business/scrapers/` | [ ] Da fare | Marketplace italiano molto rilevante per libri usati. Creare uno scraper compatibile con `Listing` e integrarlo in `test1.py`. |
| **Calcolo margine netto** | `test1.py`, `momox_connector/momox_search.py` | [ ] Da fare | Il margine attuale è lordo (prezzo Momox - prezzo annuncio). Sottrarre spedizione (quando disponibile) e stimare/aggiungere commissioni marketplace (es. eBay). Aggiornare `MINIMUM_MARGIN` e logiche di filtro. |
| **Gestione rate limit più resiliente** | `book_business/buyback/momox.py`, `book_business/scrapers/market_source.py` | [ ] Da fare | Attualmente in caso di 403/429 il flusso si interrompe. Implementare retry con backoff esponenziale, jitter e ripresa dopo cooldown invece di fermare tutto. |

## P1 - ALTA (Miglioramenti importanti)

| Task | File | Stato | Note |
|---|---|---|---|
| **Integrare Comprovendolibri** | `comprovendolibri_connector/*`, `test1.py` | [ ] Da fare | Già presente nella codebase ma non integrato. Spesso ha buoni prezzi per testi universitari/medici. Creare interfaccia compatibile con `Listing`. |
| **Separare `no_offer` da `error`** | `book_business/buyback/momox.py`, `momox_connector/momox_search.py` | [x] Fatto | `product_error`/`no_offer`/`rejected` non sono più trattati come errori. Aggiunto `global_arbitrage.py --reclassify-errors` per correggere i record storici. |
| **Migliorare matching ISBN su Vinted** | `vinted_connector/scraper_working.py` | [ ] Da fare | Attualmente viene passato l'ISBN come query e si assume corrispondenza. Migliorare estrazione/verifica ISBN da titolo/descrizione come fa eBay. |
| **Configurazione centralizzata** | `config/settings.toml`, `book_business/config.py`, `config_cli.py` | [x] Fatto | Implementata con TOML + Pydantic. Soglie (`momox.search_min_price`, `momox.potential_min_price`, `opportunities.min_gross_margin`), delay, paginazione, cataloghi e percorsi. Comandi: `python config_cli.py validate/show/get`. |
| **Migliorare gestione token eBay** | `book_business/scrapers/market_source.py` | [ ] Da fare | Salvare/cache token in file con scadenza invece di solo in memoria. Riduce chiamate OAuth inutili tra esecuzioni. |
| **Sistema di notifiche** | Nuovo modulo (es. `notifications/`) | [ ] Da fare | Notifiche su nuove opportunità (Telegram Bot, Email, Discord webhook). Utile per non dover controllare `occasioni.txt` manualmente. |
| **Studiare il meccanismo Libraccio** | `PIANO_analisi_mercato.md` §3.7, Libraccio online | [ ] Da fare | Verificare: quotazione per ISBN, max 3 copie, spedizione entro 5 giorni, condizioni (no pagine mancanti/strappate, no evidenti sottolineature), testi scolastici più tollerati, pagamento dopo controllo, costi buono/bonifico/PayPal, cosa succede se il libro viene rifiutato. Testare 3-5 libri prima di usarlo su larga scala. |
| **Mappare le librerie locali di Catania** | `PIANO_analisi_mercato.md` §3.7 | [ ] Da fare | Contattare La Fumettolibreria (Via A. Di Sangiuliano 359), Mercatino dell'Usato Catania Stazione Centrale, Libraccio e librerie scolastiche di Catania/Acireale/Giarre/Paternò/Misterbianco. Registrare: acquisto diretto o conto vendita, % del prezzo, contanti/credito, se accettano evidenziati, durata e contatti. |
| **Confronto buyback internazionali** | `book_business/buyback/`, `PIANO_analisi_mercato.md` | [ ] Da fare | Verificare Ziffit/World of Books: accettano libri in italiano? quotano online? quanto costa spedire dall'Italia? Confrontare il netto con Momox e Libraccio. |
| **Pre-filtro condizioni dagli annunci** | `test1.py`, filtri dedicati | [ ] Da fare | Rilevare parole chiave ("evidenziato", "sottolineato", "scritto", "fotocopie", "ex biblioteca") e stimare il rischio rifiuto Momox già in fase di acquisto. |

## P2 - MEDIA (Ottimizzazioni e qualità)

| Task | File | Stato | Note |
|---|---|---|---|
| **Tracking storico prezzi** | Nuovo modulo + `momox_results.json`/DB | [ ] Da fare | Tracciare variazioni prezzi Momox nel tempo per capire trend e valutare se "aspettare" o vendere subito. |
| **Parallelizzazione controllata** | `test1.py`, `momox_connector/momox_search.py` | [ ] Da fare | Parallelizzare valutazioni Momox dove possibile rispettando rate limits. Usare `ThreadPoolExecutor` con semafori/rate limiter. |
| **Filtri avanzati** | `test1.py`, filtri dedicati | [ ] Da fare | Filtrare per peso stimato, editore poco redditizio, lingua, anno di pubblicazione. Evitare libri costosi da spedire. |
| **Blacklist dinamica** | Nuovo file `blacklist.json` + logica filtro | [ ] Da fare | Imparare da opportunità perse/non redditizie e escludere automaticamente editori/ISBN ricorsivi. |
| **Migliorare report occasioni** | `test1.py` (`save_opportunities`) | [ ] Da fare | Arricchire `occasioni.txt` con margine netto, costo spedizione stimato, ROI %, link diretti, data scoperta. Anche export CSV. |
| **Dashboard web minimal** | Nuova cartella `web/` (Flask/FastAPI + semplice UI) | [ ] Da fare | Visualizzazione `momox_results.json` e `occasioni.txt` in browser. Filtri, ordinamento per margine, statistiche rapide. |
| **Registro recuperi libri scartati** | `data/transactions` (futuro) | [ ] Da fare | Per ogni libro rifiutato/evidenziato: canale, prezzo di vendita, spese, giorni di giacenza, netto. Serve a misurare quali canali funzionano e ad aggiornare la regola di acquisto. |

## P3 - BASSA (Nice to have / sperimentali)

| Task | File | Stato | Note |
|---|---|---|---|
| **Integrazione altri buyback** | Nuovi provider in `book_business/buyback/` | [ ] Da fare | Aggiungere Ziffit, World of Books, ecc. per confronto prezzi buyback e massimizzare margine. |
| **Stima costo spedizione** | Nuovo modulo `shipping_estimator.py` | [ ] Da fare | Stimare peso/spedizione in base a caratteristiche libro (pagine, formato) per calcolo margine più realistico. |
| **Scoring predittivo** | Nuovo modulo ML | [ ] Da fare | Usare storico dati per predire probabilità di vendita/rate di acquisizione. Probabilmente eccessivo ora, utile solo con molto storico. |
| **Pipeline "one-click"** | Nuovo script `run_pipeline.py` | [ ] Da fare | Esegue sourcing → valutazione Momox → ricerca marketplace → generazione report in sequenza con logging unificato. |
| **Auto-scheduling** | `cron/` o systemd | [ ] Da fare | Automazione con `cron`/`systemd timer` per esecuzioni giornaliere/orarie. Da usare con cautela per evitare rate limit. |

## Note generali
- **Priorità pratica**: Concentrarsi su P0 prima di tutto. Paginazione Vinted + Subito + margine netto sono quelli con maggiore impatto sulla redditività. Prima di aumentare gli acquisti, chiudere anche il task sui canali di recupero per i libri evidenziati.
- **Testing**: Per ogni nuovo scraper/testare con pochi ISBN prima di scansioni massive.
- **Rate limiting**: Mantenere sempre pause tra richieste e rispettare i blocchi (403/429). Mai forzare.
- **Recupero libri**: Libraccio è comodo ma selettivo (no evidenziazioni evidenti); le librerie locali sono l'ultima spiaggia e pagano poco. Testare su pochi libri prima di usare un canale su larga scala.
- **Dati**: `momox_results.json` è il cuore del sistema - fare backup prima di modifiche strutturali.