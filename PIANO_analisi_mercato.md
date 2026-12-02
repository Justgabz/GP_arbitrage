# Piano analisi di mercato e triage ISBN

> Documento di riferimento redatto il **2026-11-06**.
> Stato al **2026-11-19**: **piano in attuazione parziale**. Il resto del
> documento è il piano originale, lasciato invariato come riferimento storico.
> Scopo: evitare di rivalutare o ricercare ISBN che non hanno potenziale, mantenendo
> comunque uno storico utile per decidere soglie e cadenze con i dati reali.

## Stato di attuazione (aggiornamento 19 novembre 2026)

| Elemento del piano | Stato |
|---|---|
| Storico append-only delle valutazioni | **Fatto**: tabella `valuation_history`, una riga per ogni scrittura; 7.181 record in `books` |
| Separazione `no_offer` / `error` sui dati storici | **Fatto**: 3.399 falsi errori riclassificati; import con 0 errori |
| Stessa classificazione nel codice corrente | **Da fare**: `MomoxClient` tratta ancora "no price" senza status come `error` |
| Stati `dormant` / `discarded`, `next_review_at`, coda attiva | **Fatto**: registro in `data/registry/codes.db`, stati e revisioni calcolati da `[triage]`; lo scan salta i codici non dovuti (`--ignore-triage` per forzare). `discarded` resta manuale |
| Report di triage in sola lettura | **Fatto**: `scripts/triage_report.py` e `arbitrage codes status` |
| Esperimento sulla cadenza (~500 ISBN) | **Da fare**: serve lo storico distribuito nel tempo |
| Rischio condizione e canali di recupero | **Da fare**: descritti nel piano, non ancora nel modello dati |
| Registro transazioni reali | **Struttura pronta**: DB `data/business/<mercato>.db`, ma ancora vuoti |

Il lavoro immediato è quindi la Fase 1 del piano (storico e classificazione a
livello di codice), poi la Fase 2 (report e triage in sola lettura) prima di
toccare la coda attiva delle ricerche.

---

## 1. Sintesi esecutiva

L'idea di scartare gli ISBN senza potenziale è corretta e diventa centrale quando
il numero di ISBN cresce. La formulazione però va precisata in tre punti:

1. **"Scartare" non significa cancellare dal TXT.**
   `estrazione_libri/isbn_potenziali.txt` è anche il registro dei libri già visti:
   se si rimuovono righe, la scansione Vinted li ritrova e li riaggiunge. Serve un
   registro grezzo immutabile + uno **stato separato** (`dormant`, `discarded`,
   `next_review_at`).
2. **"Il valore Momox può solo scendere" è un'ipotesi, non una legge.**
   Il prezzo Momox è un'offerta di acquisto, non il valore di mercato. Può salire
   se a Momox servono copie, scendere se hanno stock o se esce una nuova edizione.
   Senza storico non si può distinguere "prezzo stabilmente basso" da "prezzo in
   caduta".
3. **Il vero spreco non è la prima valutazione.**
   La prima chiamata Momox è l'unico modo per sapere se un ISBN vale. Lo spreco è
   **rivalutarlo** e **cercarlo sul web** quando è già chiaro che è morto.
   Oggi `test1.py` non rivaluta mai di default: il problema si presenta nel momento
   in cui si aggiunge la rivalutazione periodica.

---

## 2. Snapshot dei dati attuali

Rilevato mentre `test1.py` era ancora in esecuzione, quindi i numeri sono parziali
e in crescita.

| Metrica | Valore |
|---|---:|
| ISBN unici nel TXT | 5.955 |
| ISBN già valutati (nel sottoinsieme del TXT) | 1.863 |
| Offerte Momox | 995 |
| di cui a €0,15 | 630 (63%) |
| di cui sotto €8 | 730 (73%) |
| di cui ≥ €8 | 265 |
| "Errori" salvati | 868 |
| ISBN con ricerca marketplace | 226 |
| Esito ricerca | 36 profitto / 190 nessun profitto |
| Record con timestamp/storico | 0 |

### Cosa emerge

- **La massa di ISBN senza potenziale esiste già:** il 73% delle offerte è sotto la
  soglia di ricerca di €8.
- **Gli 868 "errori" sono tutti `Momox response contains no price`:** non sono
  errori di rete, sono risposte valide senza offerta. Vengono classificati come
  `error`, ma sono più simili a `no_offer`. Questo sporca le statistiche e rischia
  di far ritentare cose permanenti.
- **Il rendimento della ricerca è ~16%** (36 su 226). Il margine "Profitto" è però
  lordo, non netto: il dato reale è probabilmente peggiore.
- **Manca la materia prima per l'analisi del trend:** nessun record ha un timestamp
  o uno storico. C'è solo l'ultimo prezzo.

---

## 3. Analisi punto per punto delle idee

### 3.1 Analisi di mercato e scarto degli ISBN senza speranza

Punto più importante e condivisibile. Va impostato così:

- non cancellare: usare uno **stato** `dormant` / `discarded` con motivo e
  `next_review_at`;
- non giudicare da una sola valutazione: servono almeno 2-3 punti nel tempo;
- non guardare solo il prezzo Momox: il potenziale è il **margine netto atteso**;
- sfruttare l'edizione: se `title_lookup` rileva un'edizione più recente, la
  vecchia edizione è un candidato forte al declino;
- distinguere `no_offer` da `error`: "no price" non va ritentato come un errore di
  rete.

Regole di partenza ragionevoli, da validare con i dati:

| Offerta Momox | Stato | Ricerca web | Rivalutazione |
|---|---|---|---|
| ≤ €0,50 | `dormant` | no | 180 giorni |
| €0,50–3 | `dormant` | no | 90 giorni |
| €3–8 | `watch` | no | 30–60 giorni |
| ≥ €8 | `candidate` | sì | 14–30 giorni |
| "no price" | `no_offer` | no | 90–180 giorni |
| errore rete/HTTP | `error` | no | backoff |

Sono valori iniziali, non verità assolute. La soglia vera dovrebbe diventare
"margine netto atteso ≥ €X", non solo "Momox ≥ €8".

### 3.2 Qualità, sottolineature e statistiche di vendita

Manca un registro delle transazioni reali. `occasioni.txt` contiene solo
candidate, non acquisti/vendite. Senza sapere quanti libri sono stati comprati,
quanti Momox ha accettato, quanto è stato speso e quanto è stato incassato, non
si può calcolare:

- tasso di accettazione Momox;
- margine netto reale;
- sell-through rate;
- categorie/editrici con troppi rifiuti;
- costo delle spedizioni e dei resi.

Formula corretta:

```text
valore atteso = P(accettazione) × prezzo Momox − acquisto − spedizione − fee − costo reso
```

Oggi si sta ottimizzando solo il lordo. Basterebbe iniziare con un registro
manuale minimo:

- ISBN;
- prezzo di acquisto;
- condizioni;
- esito Momox (accettato/rifiutato e motivo);
- prezzo di vendita;
- spese.

Anche 20-30 righe danno una prima stima. In seguito si può automatizzare
l'estrazione di parole chiave dagli annunci ("sottolineato", "evidenziato",
"scritto", "mancante", "ex biblioteca", "fotocopie") per pre-filtrare.

### 3.3 Rivalutare ogni mese o ogni due settimane?

Risposta onesta: **non lo sappiamo ancora**. Non c'è lo storico per misurarlo.
Rivalutare tutti i 6.000 ISBN ogni due settimane è tanto lavoro e tanto rischio di
rate limit, per un beneficio ignoto.

Approccio a livelli:

- `hot` (offerta alta o occasione): ogni 1-2 settimane;
- `warm` (€8–20): ogni 30 giorni;
- `watch` (€3–8): ogni 60-90 giorni;
- `dormant` (< €3): ogni 6-12 mesi;
- `no_offer` / errori permanenti: quasi mai.

E soprattutto: **non decidere a priori**. Esperimento controllato:

- campione stratificato di ~500 ISBN (100 per fascia di prezzo);
- rivalutazione ogni 14 giorni per 8-12 settimane;
- registrazione di tutto;
- calcolo della matrice di transizione: quanti restano uguali, quanti salgono,
  quanti scendono, quanti superano la soglia €8.

Se meno dell'1% dei libri sotto €8 supera €8, si può dormire 6-12 mesi. Se il
5-10% sale, serve una cadenza più frequente. L'esperimento costa poco e risponde
alla domanda con i dati reali.

### 3.4 Sezione economia/business

Sì, ma non come applicazione separata subito. Meglio come pacchetto interno:

```text
analytics/
  db.py           # schema e migrazioni
  history.py      # registrazione valutazioni/annunci
  triage.py       # stati, filtri, coda attiva
  reports.py      # analisi prezzi, margini, trend
  transactions.py # acquisti/vendite/qualità
```

Il sito web e il server con agente vengono **dopo**: senza dati puliti non hanno
nulla da mostrare.

### 3.5 Server con agente e sito web

Idee valide, ma premature rispetto al problema attuale. Prima database, storia e
report. Poi un'interfaccia web minimale in lettura. Il server con agente che
modifica il codice è un progetto a sé, con implicazioni di sicurezza e
affidabilità: non va messo nella stessa fase.

### 3.6 Documentazione

README, `info.txt` e documentazione della codebase vanno aggiornati man mano che
si introducono storico, stati e coda attiva. Non conviene rimandarli alla fine.

### 3.7 Canali di recupero e rivendita (libri evidenziati o rifiutati)

Il problema non è solo "dove vendere un libro evidenziato": è **decidere prima
di comprarlo** se esiste un'uscita realistica. Un libro con evidenziazioni,
sottolineature o annotazioni è un candidato ad alto rischio di rifiuto Momox; se
non ha un canale di recupero, il suo valore atteso è negativo anche quando costa
pochissimo.

#### Tre tipi di uscita

1. **Buyback**: Momox, Libraccio, eventuali Ziffit/World of Books, librerie
   dell'usato. È veloce e richiede poco sforzo, ma paga poco. Automatizzabile
   solo in parte.
2. **Vendita diretta al cliente finale**: Vinted, eBay, Subito,
   Comprovendolibri, Amazon, gruppi studenti. Ha un margine lordo più alto, ma
   richiede tempo, foto, trattative, spedizioni e gestione dei resi.
   Parzialmente automatizzabile.
3. **Liquidazione locale**: librerie dell'usato, mercatini, lotti su
   Subito/Facebook. Incasso immediato e basso; non automatizzabile, ma è il modo
   più realistico per liberarsi di libri evidenziati o di valore minimo.

#### Tabella dei canali

| Canale | Tipo | Automatizzabile | Adatto a libri evidenziati | Note |
|---|---|---|---|---|
| Momox | Buyback | Sì, già integrato | No / rischio rifiuto | Veloce; verificare policy e costo del reso |
| Libraccio | Buyback online + negozi | Parziale: quotazione ISBN online, controllo manuale | Solo se evidenziazioni leggere; testi scolastici più tollerati | Libro integro, senza pagine mancanti/strappate; pagamento dopo controllo; max 3 copie per ISBN |
| Ziffit / World of Books / WeBuyBooks | Buyback internazionale | Parziale, quotazione via web | Da verificare | Verificare se accettano libri in italiano e spedizione dall'Italia |
| Vinted | Vendita diretta | Parziale, scraping; nessuna API pubblica | Sì, se descritto | Buono per lotti; gestire resi e spedizioni |
| eBay | Vendita diretta | Sì, API | Sì, se descritto | Commissioni; aste e lotti funzionano bene |
| Subito | Vendita diretta locale | Parziale | Sì | Zero commissioni, ritiro a mano, contanti |
| Comprovendolibri | Marketplace usato | Parziale, scraper già presente | Sì, se descritto | Target universitario; verificare fee |
| Mercatino dei libri | Marketplace usato | Parziale | Sì | Verificare traffico e commissioni |
| Amazon Marketplace | Vendita diretta | Sì, API | Solo se le condizioni sono dichiarabili | Commissioni e resi; meglio titoli di valore |
| Facebook Marketplace / gruppi | Vendita locale | No | Sì | Università e concorsi; nessuna fee, ma tempo e appuntamenti |
| Librerie usato / mercatini | Liquidazione | No | Spesso no o a poco | Acquisto diretto 10–30% del prezzo di copertina o conto vendita 50–60%; chiamare prima |
| Gruppi Telegram/WhatsApp/Discord | Vendita diretta | No | Sì, le note possono essere un plus | Alto recupero potenziale, molto tempo |

#### Confronto economico con Momox

Non basta confrontare i prezzi lordi. La formula da usare è:

```text
netto_momox   = prezzo_momox − spese_momox − costo_reso_atteso
netto_diretto = prezzo_vendita − commissioni − spedizione_a_tuo_carico
                − imballaggio − costo_reso_atteso
```

La vendita diretta conviene solo se `netto_diretto` è maggiore di
`netto_momox` **più il valore del tempo** impiegato (ad esempio +€2–3), e se il
tempo di vendita è accettabile. Per libri sotto €5–6 il netto diretto spesso è
nullo o negativo: meglio il lotto locale.

In generale la vendita diretta può superare Momox sul **lordo**, soprattutto per
manuali universitari e testi da concorso ancora richiesti; un buyback
alternativo raramente batte Momox, ma va verificato titolo per titolo perché su
alcuni ISBN può essere più conveniente.

#### Regola pratica per i libri evidenziati

- **Non mandarli a Momox** se il rischio di rifiuto è alto: il costo del reso
  può annullare il recupero.
- Comprare un libro evidenziato solo se:

  ```text
  prezzo_acquisto + costi ≤ recupero_locale_atteso − margine_minimo
  ```

- Formula prudenziale da validare: `prezzo_max ≈ recupero_locale_atteso × 0,7`.
- Se non esiste un canale di uscita, **non comprare**.
- Nell'annuncio scrivere chiaramente "con evidenziazioni e note" e mostrare le
  foto delle pagine peggiori.
- Vendere a lotti tematici: stesso esame, stesso concorso, stessa collana.
- Dopo un numero prestabilito di giorni senza vendita, abbassare il prezzo o
  liquidare il lotto.

#### Cosa devo verificare e fare io

1. **Policy Momox sui libri evidenziati**: cosa succede se rifiuta? il reso è a
   mio carico? è prevista la donazione? (da verificare su contratto/FAQ).
2. **Test pratico su 10–20 libri evidenziati**, distribuiti su 2–3 canali.
   Registrare per ogni libro: prezzo di vendita, commissioni, spedizione,
   imballaggio, giorni di giacenza e netto.
3. **Libraccio e librerie dell'usato locali**: verificare se prendono libri
   evidenziati, quanto pagano e se pagano in contanti o in credito.
4. **Ziffit / World of Books**: verificare se accettano ISBN italiani, se
   quotano online e quanto costa spedire dall'Italia.
5. **Fee e regole** di Vinted, Subito, eBay, Comprovendolibri e Amazon: chi paga
   la spedizione, come funzionano i resi, quali condizioni sono ammesse.
6. **Routine foto/descrizione**: creare un template di annuncio e una procedura
   rapida per fotografare le pagine rovinate.
7. **Soglia minima di lotto** e limite di spazio in casa: definire quando un
   libro non vale più lo sforzo e va donato o riciclato.
8. **Registro recuperi**: per ogni libro rifiutato o evidenziato, salvare canale,
   prezzo, spese, giorni e netto. Serve a capire quali canali funzionano davvero.

#### Libraccio: meccanismo da studiare

Libraccio è il candidato più interessante come **salvataggio automatico** per i
libri che Momox non accetta, perché la quotazione parte dall'ISBN. Va però
studiato prima di usarlo su larga scala.

- **Flusso online**: inserisci l'ISBN → Libraccio dice se lo compra e con quale
  valutazione → accetti la lista → spedisci entro 5 giorni → lo staff controlla
  le condizioni → il pagamento arriva dopo il controllo.
- **Limite**: massimo 3 copie per singolo ISBN.
- **Condizioni**: libro pienamente integro, senza pagine o copertine mancanti o
  strappate, con tutti gli allegati; niente copie omaggio; eserciziari solo non
  svolti o svolti a matita; niente grave usura o **evidenti sottolineature**.
- **Testi scolastici**: sono il caso più tollerante, perché possono presentare
  sottolineature, evidenziazioni e note a margine.
- **Libri rifiutati da Momox**: c'è rischio di rifiuto o di riduzione
  dell'importo; il giudizio finale è dello staff e l'importo indicato non è
  definitivo fino al controllo.
- **Pagamenti**: buono acquisto con +5% di extravalutazione, bonifico con
  +1,90 €, PayPal con +0,90 €.
- **Da verificare prima di spedire**: cosa succede se il libro non passa il
  controllo (reso, trattenuta, costo?), tempi reali, eventuale valore minimo,
  differenze tra vendita online e punto vendita fisico, convenienza del buono.
- **Strategia**: usarlo per libri integri con evidenziazioni leggere o per testi
  scolastici; confrontare sempre il netto con Subito/gruppi locali; non spedire
  libri con evidenziazioni pesanti.

#### Librerie locali: liquidazione di emergenza

Le librerie dell'usato sono l'ultima spiaggia: servono a liberare spazio e
recuperare qualcosa, non a massimizzare il margine.

- **Acquisto diretto**: pagano subito, spesso il 10–30% del prezzo di copertina
  (o pochi euro per libro). Il rischio di invenduto passa a loro.
- **Conto vendita**: espongono il libro e pagano quando lo vendono, di solito il
  50–60% del prezzo di vendita. Se non si vende entro la scadenza, te lo
  restituiscono.
- **Permuta/credito**: danno credito da spendere in libreria, spesso più del
  contante.

Cosa chiedere prima di portare i libri:

1. acquistate direttamente o prendete in conto vendita?
2. accettate libri con evidenziazioni?
3. pagate in contanti o in credito?
4. che percentuale del prezzo di copertina?
5. quanto dura il conto vendita?
6. cosa succede se il libro non si vende?

Farsi lasciare una ricevuta con elenco libri, prezzo concordato e durata.

**Dove andare a Catania e provincia** (verificare sempre prima per telefono):

- **La Fumettolibreria**, Via Antonino Di Sangiuliano 359, Catania — libri,
  riviste e fumetti usati.
- **Mercatino dell'Usato Catania Stazione Centrale** — verificare se acquista
  direttamente o prende in conto vendita.
- **Fera ’o Luni** — bancarelle di libri usati; possibile vendita in blocco, ma
  a prezzi molto bassi.
- **Libraccio** — verificare il punto vendita o il ritiro più vicino.
- **Librerie scolastiche di zona** — Catania, Acireale, Giarre, Paternò,
  Misterbianco e comuni vicini; sono le più propense per i testi scolastici.
- **Gruppi Facebook locali** — “Vendo/compro libri Università di Catania (We
  Love Unict)”, “Mercatino libri usati Catania”; non sono librerie, ma sono
  spesso più redditizi della liquidazione.

**Strategia**: usare la liquidazione locale solo quando Subito, Vinted e i
gruppi locali non hanno risposto e il libro occupa spazio. Meglio liquidare in
blocco che perdere tempo con singoli libri da pochi euro.

#### Cosa ha senso automatizzare

- **Confronto buyback**: confronto automatico tra la quotazione Momox e quella di
  altri buyback per lo stesso ISBN, con alert quando un'alternativa paga di più.
- **Libraccio**: la quotazione per ISBN è consultabile online, ma il controllo
  delle condizioni resta manuale; si può automatizzare la richiesta/elenco, non
  l'approvazione finale.
- **Dopo**: generazione di bozze annuncio (titolo, condizioni, prezzo) ed export
  CSV per eBay/Amazon.
- **Con cautela**: automazione browser su Vinted/Subito. È fragile e va
  verificata rispetto ai termini di servizio; meglio un flusso semi-automatico.
- **Non automatizzabile**: trattativa con librerie locali, gruppi studenti,
  mercatini e vendita a mano.

#### Impatto sul modello dati

Nel triage conviene aggiungere:

- `condition_risk`: rischio ricavato da parole chiave ("evidenziato",
  "sottolineato", "scritto", "fotocopie", "ex biblioteca");
- `recovery_channel`: canale scelto per il recupero;
- `recovery_net`: ricavo netto effettivo;
- `recovery_status`: `da_vendere`, `in_vendita`, `venduto`, `liquidato`,
  `donato`.

Valori utili per `recovery_channel`: `subito`, `vinted`, `ebay`,
`comprovendolibri`, `gruppi`, `libraccio`, `libreria_locale`, `liquidazione`,
`donazione`.

Questi campi permettono di misurare il recupero reale e di correggere la regola
di acquisto con i dati, invece di stimarla a priori.

---

## 4. Modello dati e architettura proposta

### 4.1 Strati

```text
Registro grezzo (append-only)
  isbn_potenziali.txt, isbn_candidates.txt, isbn_potenziali.csv
        ↓
Storico valutazioni e annunci (append-only)
  data/valuation_history.jsonl, data/listing_history.jsonl
        ↓
Stato e triage
  data/isbn_state.json  oppure  data/arbitrage.db (SQLite)
        ↓
Coda attiva
  estrazione_libri/queue_momox.txt
  estrazione_libri/queue_market.txt
        ↓
test1.py / scraper marketplace
        ↓
Transazioni e qualità
  data/transactions (SQLite/CSV)
        ↓
Report e dashboard
```

### 4.2 Stati di un ISBN

- `new`: mai valutato;
- `active` / `hot`: valutazione recente e potenziale alto;
- `watch`: sotto soglia ma non morto;
- `dormant`: sotto soglia, non da toccare fino a `next_review_at`;
- `discarded`: scartato con motivo (duplicato, non libro, qualità, ecc.);
- `candidate`: offerta ≥ soglia, da cercare sul web;
- `searched`: ricerca marketplace completata;
- `opportunity`: annuncio con margine sufficiente;
- `purchased` / `sold` / `rejected`: ciclo reale della transazione;
- `recovery`: libro rifiutato da Momox o troppo evidenziato, in attesa di
  rivendita locale/online o liquidazione.

### 4.3 Regola fondamentale

`isbn_potenziali.txt` **non va mai ripulito**. La deduplica della scansione
Vinted si basa su quel file. Gli stati e le code sono viste derivate, non
sostituiscono il registro grezzo.

### 4.4 Perché serve uno storico

Con una sola valutazione non si può rispondere a:

- il prezzo sta salendo o scendendo?
- è stabile sotto soglia o in caduta?
- quanto tempo impiega a scendere?
- quanti libri superano la soglia verso l'alto?
- conviene rivalutare ogni 14, 30 o 90 giorni?

Lo storico è il prerequisito di qualsiasi analisi del trend.

---

## 5. Roadmap in fasi

### Fase 0 — Aspettare e mettere in sicurezza

- attendere la fine di `test1.py` prima di toccare `momox_results.json`;
- backup di `momox_results.json`, `isbn_potenziali.txt`, `occasioni.txt`;
- congelare lo schema attuale prima di modificarlo.

### Fase 0.5 — Canali di recupero (prima di comprare)

Questa fase è trasversale e va fatta **prima** di aumentare gli acquisti:

- verificare la policy Momox sui libri evidenziati e il costo di un eventuale
  reso;
- scegliere due canali di uscita: uno locale (Subito/Facebook/libreria usato) e
  uno online (Vinted/eBay/Comprovendolibri);
- studiare Libraccio: quotazione per ISBN, condizioni accettate, limite copie,
  spedizione, pagamento dopo controllo e gestione dei rifiuti;
- mappare le librerie locali di Catania e provincia: chi acquista davvero, chi
  accetta evidenziati, percentuali e modalità di pagamento;
- testare 10–20 libri evidenziati e misurare il recupero netto per canale;
- definire la regola di acquisto: prezzo massimo, margine minimo, giorni massimi
  di giacenza;
- aggiungere al triage il rischio condizione e lo stato `recovery`.

Senza questa fase, un libro evidenziato acquistato "per Momox" è una perdita
quasi certa.

### Fase 1 — Storico e classificazione errori

Senza cambiare il comportamento:

- aggiungere `checked_at` a ogni valutazione (è già disponibile in
  `BuybackResult`);
- salvare uno storico append-only, ad esempio
  `data/valuation_history.jsonl`;
- separare `no_offer` da `error`: "no price" non è un errore di rete;
- registrare `run_id` e tipo di esecuzione.

Questa fase è a basso rischio e sblocca tutto il resto.

### Fase 2 — Report e triage in sola lettura

Uno script che produce:

- distribuzione prezzi per fascia;
- elenco "morti" (sotto soglia);
- elenco "candidati" (≥ soglia);
- ISBN senza offerta / con errore;
- coda attiva proposta, senza applicarla.

Serve per validare le soglie prima di automatizzare.

### Fase 3 — Coda attiva

`test1.py` non legge più tutto il TXT, ma una coda generata dal triage:

- nuovi ISBN → valutazione;
- candidati → ricerca marketplace;
- dormienti/scartati → esclusi finché non scade `next_review_at`.

Il TXT resta il registro grezzo; la coda è un file derivato.

### Fase 4 — Esperimento cadenza

Campione da ~500 ISBN, rivalutazione ogni 14 giorni per 8-12 settimane.
I risultati decidono soglie e tempi.

### Fase 5 — Registro transazioni e qualità

Tabella acquisti/vendite con condizioni, esito Momox, margine netto, motivi di
rifiuto. Da qui si ricava la probabilità di accettazione e i criteri di qualità.

### Fase 6 — Dashboard e automazione

Report CLI, poi dashboard web, poi scheduling. Il server/agente per ultimo.

---

## 6. Decisioni aperte

1. **Soglia "morto"**: €0,50, €1 o €3?
   Proposta: €0,50 = dormiente lungo, €3 = dormiente breve.
2. **Rivalutazione dei dormienti**: 90, 180 o 365 giorni?
3. **Database**: SQLite unico oppure JSONL append-only per lo storico e SQLite
   solo per i report?
   Proposta: JSONL come registro grezzo + SQLite per analisi/stato.
4. **Dati di vendita**: esiste già un foglio o registro di acquisti/vendite da
   importare, anche parziale?
5. **Priorità**: partire da storico+triage (consigliato) o prima dal registro
   qualità/transazioni?
6. **Canale di recupero predefinito** per i libri evidenziati: solo locale,
   solo online o entrambi con una regola di scelta?
7. **Soglia minima di recupero netto**: sotto quale valore non vale la pena
   vendere online e conviene liquidare/donare?
8. **Secondo buyback**: vale la pena integrare Libraccio/Ziffit o basta un
   confronto manuale per pochi titoli alla volta?
9. **Libraccio come salvataggio**: usarlo solo per testi scolastici e
   evidenziazioni leggere, o provarlo anche su libri generici integri?
10. **Liquidazione locale**: quale libreria di Catania usare come default e
    sotto quale valore accettare qualsiasi offerta pur di liberare spazio?

---

## 7. Note tecniche

- `momox_results.json` viene riscritto per intero a ogni ISBN: con lo storico
  questo diventa inefficiente. Meglio un log append-only o SQLite con WAL.
- `_load_results` accetta solo gli stati `offer`, `no_offer`, `error`: aggiungere
  nuovi stati nello stesso JSON richiede una modifica dello schema. Per questo è
  più sicuro tenere lo stato in un file/DB separato.
- Il client Momox distingue già `status == "rejected"` (nessuna offerta) da una
  risposta senza prezzo (oggi trattata come errore). La classificazione va
  corretta a monte.
- `occasioni.txt` viene sovrascritto a ogni esecuzione: senza snapshot non si può
  misurare l'evoluzione delle opportunità nel tempo.
- Il pre-filtro delle parole chiave di condizione ("evidenziato", "sottolineato",
  "scritto", "fotocopie") va usato **prima dell'acquisto**, non solo dopo il
  rifiuto Momox.
- Libraccio: l'importo ottenuto dall'ISBN è provvisorio fino al controllo
  manuale delle condizioni; non spedire libri con evidenziazioni evidenti.
- `title_lookup.py` ha già informazioni su edizioni e anni: sono un segnale
  prezioso per capire quando una vecchia edizione sta per perdere valore.
- Prima di ogni modifica strutturale: backup dei file dati.

---

## 8. Criterio di successo

Il piano funziona se, a parità di ISBN raccolti:

- diminuiscono le chiamate Momox di rivalutazione;
- diminuiscono le ricerche marketplace inutili;
- aumenta la percentuale di opportunità reali sulle ricerche fatte;
- ogni decisione di scarto è spiegabile con uno stato e un motivo;
- esiste uno storico che permette di rispondere alla domanda "conviene
  rivalutare ogni 14, 30 o 90 giorni?";
- nessun libro evidenziato viene acquistato senza un canale di uscita
  realistico;
- il recupero netto medio per canale è misurato e usato per aggiornare la regola
  di acquisto;
- esiste una lista verificata di librerie locali a Catania e una procedura di
  liquidazione di emergenza con prezzi e modalità chiare.
