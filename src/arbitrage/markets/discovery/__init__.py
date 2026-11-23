"""Secondo scan: pipeline generica basata sui cataloghi (Medimops).

Non sostituisce la pipeline libri storica: ``markets/books`` resta lo scan
legacy. Questo pacchetto gestisce libri, CD, DVD, vinili e videogiochi con un
unico motore e configura il database per mercato. I libri di entrambi gli scan
condividono ``data/markets/books.db``.
"""
