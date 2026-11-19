# INFO D'USO
- venv/bin/arbitrage dashboard: apre dashboard ; accoglie anche opzioni
# SPIEGAZIONI
venv/bin contiene gli eseguibili
venv/bin/arbitrage è un comando dentro il venv.
se gli passo l'argomento dashboard, argomento posizionale.
Quindi la regola è: arbitrage <sottocomando> [opzioni].

# POSSO PREVEDERE A QUANTO MOMOX VENDE UN PRODOTTO
guardo il loro mercato Medimops ,se vendono un gioco a 40, lo valutano a circa 15, quindi devo fare

Estrazione codici e rodotti Medimops --> valutazione momox --> ricerca con i vari scraer
easy!

2. Dumps di Database Esterni (Il metodo strutturato)

Se vuoi mappare interi mercati per poi testare gli EAN sulle API di valutazione di Momox, usa i database di settore gratuiti:

    Videogiochi (IGDB): L'Internet Game Database (acquisito da Twitch/Amazon) offre un'API gratuita. Puoi estrarre i metadati di tutti i giochi PS4/Switch/Retro, inclusi i barcode.

    Musica (Discogs): Discogs rilascia mensilmente dei Data Dumps XML gratuiti di tutto il loro database. Contengono milioni di release con i relativi codici a barre (EAN/UPC).

    Azione: Importi i dump nel tuo SQLite locale e crei un batch script che interroga le API di valutazione Momox durante la notte (usando il tuo adaptive delay per non farti bannare) per registrare quali EAN superano la soglia di profitto.

    Il tuo rules engine necessita solo di una piccola astrazione: sganciare la convalida stretta del checksum ISBN-13 per accettare EAN/UPC generici, e aggiungere una variabile category_multiplier per calcolare il margine (le spedizioni per un CD pesano e costano meno di un libro di testo).