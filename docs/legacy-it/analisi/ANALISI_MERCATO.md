# Analisi di mercato

Questa analisi descrive il modello economico del progetto, non un mercato
specifico osservato oggi. I numeri concreti dipendono da annunci e offerte
reali; le stime di costo sono in `config/arbitrage.toml` e vanno riviste con i
tuoi dati.

## Il modello

Il progetto cerca un disallineamento tra due prezzi:

1. quanto costa comprare un libro usato su eBay, Vinted o Subito;
2. quanto un servizio di riacquisto (Momox, in futuro Libraccio) paga per lo
   stesso ISBN.

L'arbitraggio esiste quando il secondo prezzo supera il primo di un margine
sufficiente a coprire spedizioni, commissioni, imballaggio e tempo.

```
compra a P  →  spedizione e imballaggio  →  rivendi a Q
profitto lordo = Q − P
profitto netto = Q − P − costi_accessori
```

## Canali

### Acquisto

| Canale | Vantaggi | Limiti |
|---|---|---|
| Vinted | Prezzi bassi, molti privati, spedizione tracciata | Qualità variabile, disponibilità limitata |
| eBay | Catalogo ampio, ricerca per ISBN | Prezzi spesso più alti, commissioni |
| Subito | Prezzi competitivi, trattativa | Contatto diretto, meno standardizzato, da verificare |

### Vendita

| Canale | Vantaggi | Limiti |
|---|---|---|
| Momox | Prezzo immediato, nessun annuncio da gestire | Offerta variabile, stati senza offerta, spedizione a carico |
| Libraccio | Alternativa italiana | Flusso autenticato, non ancora integrato |
| Rivendita su marketplace | Prezzo potenzialmente più alto | Tempo, annunci, resi, commissioni |

## Costi da considerare

Le stime attuali del mercato libri sono:

| Voce | Valore predefinito |
|---|---|
| Spedizione in entrata | 0,00 € (spesso inclusa nell'annuncio) |
| Spedizione in uscita | 2,50 € |
| Commissione marketplace | 0,00 % |
| Imballaggio | 0,20 € |

La soglia di occasione resta però il **margine lordo**: un annuncio entra nel
report solo se `prezzo_di_riacquisto − prezzo_annuncio > 4,00 €`. Le stime
servono a mostrare il margine netto previsto, non a scartare occasioni con
margine lordo positivo.

Questa scelta è prudente: il margine lordo è il dato più affidabile, mentre le
stime di costo sono ipotesi. Se in futuro vorrai selezionare solo occasioni con
margine netto positivo, basterà cambiare la regola, non i dati.

I mercati media (CD, DVD, videogiochi) usano la stessa regola con parametri
propri: soglia minima dell'offerta Momox a 8,00 € e margine lordo a 4,00 €.
La valutazione resta affidata a Momox: Medimops è solo una sorgente di EAN.

## Indicatori da seguire

| Indicatore | Domanda a cui risponde |
|---|---|
| Margine lordo medio | Quanto spazio c'è tra acquisto e riacquisto |
| Margine netto medio | Quanto resta dopo costi accessori |
| ROI | Quanto rende il capitale investito |
| Vendite senza costo | Quanto è affidabile l'utile dichiarato |
| Tasso di `no_offer` | Quanti ISBN non sono acquistabili |
| Tempo medio di vendita | Quanto capitale resta immobilizzato |
| Tasso di reso/annullo | Quanto è stabile il ricavo |

I primi tre sono già calcolati dal registro economico. Gli altri richiedono
dati che il sistema inizierà a raccogliere quando la pipeline sarà usata in modo
continuativo.

## Rischi

1. **ISBN errato o edizione diversa.** Un annuncio può sembrare conveniente ma
   riferirsi a un'altra edizione. Il matching per ISBN riduce il rischio, non
   lo elimina.
2. **Prezzo di riacquisto volatile.** Momox può cambiare l'offerta tra la
   scansione e l'acquisto. Il prezzo salvato ha una data: verificalo prima di
   comprare.
3. **Condizioni del libro.** Usura, sottolineature o ex biblioteca possono
   ridurre o annullare l'offerta.
4. **Costi non previsti.** Spedizione, imballaggio e commissioni erodono il
   margine lordo.
5. **Capitale immobilizzato.** Un libro invenduto occupa spazio e denaro.
6. **Dipendenza da un solo compratore.** Se Momox riduce le offerte, il modello
   si ferma. Per questo Libraccio resta una priorità della Fase 3.

## Limiti dell'analisi

- Non contiene prezzi di mercato correnti: quelli si ottengono solo con
  richieste live o con i tuoi snapshot.
- I registri economici reali sono ancora vuoti: margine netto, ROI, tasso di
  reso e tempo medio di vendita non sono misurati, solo definiti.
- Non stima la domanda dei lettori: il progetto compra per rivendere a un
  compratore professionale, non per vendere al dettaglio.
- Non include la fiscalità, per scelta esplicita della Fase 1.
- Le stime di costo predefinite sono prudenziali ma generiche; i valori reali
  vanno inseriti in `business.db` man mano che registri le transazioni.

## Conclusione

Il modello è sostenibile solo se il margine lordo supera con regolarità i costi
accessori e se il tempo di rotazione resta basso. La priorità non è aumentare il
numero di annunci scansionati, ma misurare il margine netto reale e ridurre le
vendite senza costo. Il registro economico esiste esattamente per questo.
