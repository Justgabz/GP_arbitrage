# PROSSIMO SVILUPPO
la cosa che sta bloccando il profitto è la quantità esorbitante di annunci falsi e non validi,specialmente su subito.
ecco che succede molto spesso: gli annunci che hanno un certo isbn associato su vinted molto spesso sono fotocopie del prodotto oppure il prodotto non ha effettivamente l'isbn dichiarato oppure il prodotto presenta evidenziature,bisognerebbe automatizzare il controllo di queste cose per togliere la perdita di tempo nel controllare ogni singolo annuncio.vorrei applicare un algoritmo che calcola diciamo l'affidabilità e la coerenza di un annuncio:ad esempio se sono sicuro che quel prodotto con quell' isbn è esattamente ciò che sto cercando è affidabile,se invece è ,ad esempio,una fotocopia del libro con quell'isbn,non è affidabile

# MA PRIMA! consolida il progetto, assicurati che sia solido e funzionante e completo,in articolare completa un pochino la parte dei nuovi mercati,fai un bel commit e poi procedi al potenziamento del progetto





* aggiungere una sezione analisi mercato, dove analizzo andamento valutazioni degli isbn, esempio: analizzo se il valore un libro è destinato solo a scendere ,se e cosi si scarta direttamente da isbn potenziali, in generale dovrei applicare un algoritmo che mi liberi dagli isbn che non hanno seranza di crescita,e per capire ciò stavo ensando di applicare un analisi di mercato,non so bene come ancora.la domanda che mi pongo e: un libro momox può solo scendere di valore, se si allora non ha senso ri-valutare libri che erano gia stati valutati basssi,e allora si salta er questi libri sia la rivalutazione sia la ricerca sul web,devono essere totalmente scartati,salvati si,ma come scartati,da non toccare.

* i libri potrebbero essere sottolineati evidenziati... momox non li accetta,dovrei fare una statistica man mano che mi arrivano i libri di quanti ne sono riuscito a vendere e quanti no, e anche una statistica sul margine lordo,netto e il costo. magari devo applicare criteri piu rigidi sul controllo e la valutazione della qualità/autenticità libro, magari automatizzando qualcosa er risparmiare tempo.
* valutare gli isbn raccolti una volta al mese è sicuro con momox?o devo scendere ogni due settimane? stavo ensando di schedulare una rivalutazione dei libri ogni tot tempo per capire quali scartare e dove andare a pescare nuovi isbn potenziali nel tempo. devo fare un database anche dove salvo lo storico delle valutazioni fatte nel tempo,cosi posso fare un analisi di mercato piu approfondita e so dove andare a mirare

# ALTRO
 * è da aggiungere una sezione economia e business nel progetto che si occupa di mercato e statistica e analisi profonda dei dati
 * automatizzare e mettere ancora piu ordine: creare un server dove io osso mandare richieste e c'è un agente che accoglie le richieste e fa modifiche su codebase; avvia scripts, manda risultati di operazioni fatte ecc....
 * assicurarsi che il readme sia aggiornato e info.txt comleto, e assicurarsi la presenza di una documentazione della codebase che discute struttura del codice,come è fatto,che logica segue,come interpretarlo e come metterci mano
* questo è un po piu esterno al progetto,ma potrei creare un sito web /app ovviamente privata che gestisce il mio business,e una delle sottosezioni è propio questo business di arbitraggio: dal sito web comunico con il server, questo si collega a uno dei punti elencati in questo file

