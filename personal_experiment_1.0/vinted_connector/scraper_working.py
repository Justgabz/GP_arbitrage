import logging
from decimal import Decimal, InvalidOperation
from vinted_scraper import VintedScraper as GigliumVintedScraper
from book_business.models import Listing

logger = logging.getLogger(__name__)

class VintedBrowseScraper:
    def __init__(self, domain: str = "https://www.vinted.it"):
        # Salviamo il dominio base per ricostruire gli URL relativi
        # rstrip("/") evita doppi slash se il dominio finisce già con /
        self.domain = domain.rstrip("/") 
        self.client = GigliumVintedScraper(domain)
        
    def search(self, query: str, max_price: float = None) -> list[Listing]:
        listings = []
        try:
            # Vinted vuole dict per i parametri
            items = self.client.search({"search_text": query})
            
            if not items:
                return listings

            for item in items:
                try:
                    prezzo_val = Decimal(str(item.price))
                except (InvalidOperation, TypeError):
                    continue
                    
                if max_price is not None and prezzo_val > Decimal(str(max_price)):
                    continue

                # FIX: Trasforma l'URL relativo in URL assoluto per Pydantic
                raw_url = str(item.url) if item.url else ""
                if raw_url.startswith("/"):
                    absolute_url = f"{self.domain}{raw_url}"
                elif not raw_url.startswith("http"):
                    absolute_url = f"{self.domain}/{raw_url}"
                else:
                    absolute_url = raw_url

                listings.append(
                    Listing(
                        title=item.title,
                        url=absolute_url,
                        price=prezzo_val,
                        currency=item.currency or "EUR",
                        isbn=query, # Assumendo che 'query' sia l'ISBN
                        shipping_cost=None,
                        marketplace="Vinted"
                    )
                )
            
        except Exception as e:
            logger.warning(f"Errore durante l'estrazione da Vinted per {query}: {e}")
            
        return listings