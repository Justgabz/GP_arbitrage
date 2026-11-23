# Gestione del business

Questo documento spiega come il progetto misura il denaro reale. Non contiene
regole fiscali, IVA o regime d'impresa: il registro serve a capire se
l'attività guadagna, quanto capitale assorbe e quali canali rendono.

## Due tipi di numeri, mai mescolati

| Tipo | Dove vive | A cosa serve |
|---|---|---|
| Stime pre-acquisto | `data/markets/<mercato>.db` (tabella `opportunities`) | Decidere se vale la pena comprare un articolo |
| Transazioni reali | `data/business/<mercato>.db` | Sapere quanto hai incassato, speso e guadagnato |

Le stime di spedizione, commissione e packaging sono ipotesi configurabili.
Non sono movimenti contabili e non vanno inserite nei registri economici. Il
registro contiene solo fatti: acquisti effettuati, vendite incassate e spese
pagate. Stime e transazioni non vengono mai mescolate, nemmeno tra mercati.

## Un registro per mercato

Ogni mercato ha un file economico separato:

```
data/business/books.db
data/business/cd.db
data/business/dvd.db
data/business/games.db
```

Gli ID di acquisto e vendita sono **locali al file**. Due registri possono
avere entrambi un acquisto `1`: non sono lo stesso acquisto e la dashboard non
li collega mai tra loro. Una vendita collegata con `--purchase-id 1` viene
risolta solo nel registro del mercato indicato con `--market`.

Il comando `business report` senza `--market` produce un **aggregato globale in
sola lettura**: apre i registri esistenti, somma i totali e ricalcola margine e
ROI. Non crea un `business.db` comune, non copia righe e non modifica i file.
La dashboard usa lo stesso principio.

## Definizioni e formule

Tutti gli importi sono in euro e arrotondati ai centesimi.

| Voce | Formula |
|---|---|
| Costo sbarcato di un acquisto | `costo_unitario × quantità + spedizione_acquisto + altre_spese` |
| Costo sbarcato unitario | `costo_sbarcato / quantità` |
| Incasso lordo | `prezzo_vendita + spedizione_addebitata` |
| Costi della vendita | `commissioni + spedizione_pagata + altre_spese_vendita` |
| Incasso netto | `incasso_lordo − costi_vendita` |
| COGS | `costo_sbarcato_unitario × quantità_venduta` |
| Margine commerciale | `incasso_netto − COGS` |
| Spese operative | somma delle spese registrate nel registro del mercato |
| Utile netto | `margine_commerciale − spese_operative` |
| ROI | `utile_netto / (COGS + spese_operative)` |

### Esempio completo

Acquisti 2 copie a 5,00 € l'una, pagando 2,00 € di spedizione:

```
costo sbarcato       = 5,00 × 2 + 2,00 = 12,00 €
costo unitario       = 12,00 / 2       =  6,00 €
```

Vendi 1 copia a 20,00 € con 3,00 € di spedizione addebitata, 2,00 € di
commissioni e 2,00 € di spedizione pagata:

```
incasso lordo        = 20,00 + 3,00          = 23,00 €
costi della vendita  = 2,00 + 2,00           =  4,00 €
incasso netto        = 23,00 − 4,00          = 19,00 €
COGS                 = 6,00 × 1              =  6,00 €
margine commerciale  = 19,00 − 6,00          = 13,00 €
```

Se registri anche 4,00 € di spese operative:

```
utile netto = 13,00 − 4,00 = 9,00 €
ROI         = 9,00 / (6,00 + 4,00) = 0,90  (90%)
```

### Vendite senza costo

Una vendita può essere registrata senza collegarla a un acquisto e senza
indicare un costo. In quel caso:

- compare in `uncosted_sales`;
- contribuisce a incassi e margine come se il costo fosse zero;
- **non** contribuisce a `known_profit`, cioè all'utile delle sole vendite con
  costo noto.

Per questo `utile netto` e `ROI` vanno letti come stima provvisoria finché
`uncosted_sales` è maggiore di zero. `known_profit` è la cifra prudente, ma non
tiene conto delle spese operative.

## Stati di una vendita

| Stato | Effetto nel report |
|---|---|
| `paid` | Conta in incassi, margine e utile |
| `pending` | Conta come sopra, ma l'incasso netto finisce anche in `pending_receipts` |
| `cancelled` | Esclusa da tutti i totali, conteggiata in `cancelled_sales` |

## Registrare i movimenti dalla dashboard

Apri la dashboard, vai alla scheda **Business** e usa il pannello **Nuovo
movimento**. C'è un solo form con cinque campi:

- **Tipo**: `Entrata` o `Uscita`;
- **Data**: opzionale, vuota = oggi;
- **Mercato**: segue il filtro in alto; con filtro **Globale** usa il mercato
  predefinito, perché l'aggregato globale resta in sola lettura;
- **Descrizione**: testo libero;
- **Importo**: non negativo, con virgola o punto decimale.

Dopo l'invio il messaggio riporta l'ID e il totale; KPI, grafici e tabelle si
ricaricano e descrizione e importo si svuotano. La dashboard non permette di
correggere o cancellare un movimento già registrato.

Le entrate sono salvate come vendite senza costo tramite
`POST /api/business/sale`; le uscite come spese operative con categoria
`generale` tramite `POST /api/business/expense`. Vengono usati gli stessi modelli
Pydantic della CLI, quindi validazioni e formule non cambiano. Le entrate
generiche aumentano `uncosted_sales`: utile e ROI restano provvisori finché i
costi non vengono registrati con i comandi avanzati qui sotto.

## Registrare i movimenti da CLI

Tutti i comandi accettano `--config` prima del sottocomando se vuoi usare un
file TOML diverso da `config/arbitrage.toml`.

### Acquisto

```bash
.venv/bin/arbitrage business purchase \
  --date 2026-11-09 \
  --title "Netter. Atlante di anatomia umana" \
  --identifier 9788821457142 \
  --marketplace Vinted \
  --market books \
  --quantity 2 \
  --unit-cost 5.00 \
  --shipping 2.00 \
  --other 0.00
```

Il comando stampa `purchase_id`, costo totale e costo sbarcato unitario.
Conserva l'ID: serve per collegare la vendita.

### Vendita collegata a un acquisto

```bash
.venv/bin/arbitrage business sale \
  --date 2026-11-12 \
  --title "Netter. Atlante di anatomia umana" \
  --identifier 9788821457142 \
  --channel Momox \
  --market books \
  --quantity 1 \
  --gross 20.00 \
  --shipping-charged 3.00 \
  --fees 2.00 \
  --shipping 2.00 \
  --purchase-id 1 \
  --status paid
```

### Vendita con costo indicato a mano

Usa `--cost-basis` quando il costo è noto ma non esiste un acquisto registrato.
Non si può usare insieme a `--purchase-id`.

```bash
.venv/bin/arbitrage business sale \
  --gross 18.00 --cost-basis 6.00 --fees 1.50 --shipping 2.00
```

### Spesa operativa

In modalità isolata ogni spesa appartiene a un mercato. Se `--market` è omesso,
il comando usa il mercato predefinito; non distribuisce la spesa su più mercati.
Per una spesa realmente comune, registrala esplicitamente su un mercato oppure
dividila a mano tra i mercati con più comandi.

```bash
# Spesa attribuita al mercato libri
.venv/bin/arbitrage business expense \
  --date 2026-11-09 --market books --category imballaggi --amount 15.00

# Spesa attribuita ai CD
.venv/bin/arbitrage business expense \
  --date 2026-11-09 --market cd --category software --amount 9.99 \
  --description "Abbonamento"
```

### Report

```bash
# Aggregato globale in sola lettura (tutti i registri esistenti)
.venv/bin/arbitrage business report

# Solo mercato libri
.venv/bin/arbitrage business report --market books --json

# Solo mercato CD
.venv/bin/arbitrage business report --market cd --json
```

Il report mostra: vendite, vendite annullate, vendite senza costo, incasso
lordo e netto, COGS, margine commerciale, spese operative, utile netto, ROI,
incassi in attesa, utile noto, margine percentuale e riepiloghi per mercato e
canale.

## Serie mensili

Il registro espone anche una serie mensile (`monthly_series`) con gli stessi
totali del report, raggruppati per mese di acquisto/vendita/spesa. La dashboard
la usa per i grafici di incasso, utile, margine e ROI. Le vendite annullate non
contribuiscono.

## Regole pratiche

1. Registra l'acquisto quando paghi, non quando rivendi.
2. Inserisci la spedizione dell'acquisto: fa parte del costo sbarcato.
3. Registra la vendita dopo l'incasso, non quando pubblichi l'annuncio.
4. Collega la vendita all'acquisto quando possibile: è l'unico modo per avere
   un COGS automatico e un ROI affidabile.
5. Metti nelle commissioni sia la fee del marketplace sia quella del pagamento.
6. La spedizione addebitata all'acquirente è un ricavo; quella pagata è un costo.
7. Non registrare stime o previsioni: restano nel database del mercato.
8. La quantità venduta viene riconciliata cumulativamente: le vendite con stato
   `cancelled` non consumano quantità, quelle `pending` sì. Il totale delle
   vendite collegate a un acquisto non può superare la quantità acquistata.
9. Usa sempre il selettore del mercato nella dashboard o `--market` dalla CLI:
   evita di affidarti al mercato predefinito e rende immediatamente chiaro a
   quale registro appartiene.
10. Non copiare acquisti o vendite tra registri: gli ID locali perderebbero di
    significato. Per un trasferimento reale registra due movimenti distinti.

## Cosa il sistema non fa

- nessun calcolo di IVA, imposte o contributi;
- nessuna riconciliazione bancaria automatica;
- nessuna conversione valutaria: i campi valuta esistono, ma i totali assumono
  euro;
- nessuna gestione di resi o note di credito oltre allo stato `cancelled`;
- nessun magazzino fisico: il collegamento acquisto → vendita è facoltativo.

Queste scelte sono deliberate: prima si misura il denaro reale, poi si aggiunge
la parte fiscale se e quando serve.
