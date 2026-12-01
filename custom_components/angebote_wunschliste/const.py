"""Konstanten der Integration Angebote-Wunschliste."""
DOMAIN = "angebote_wunschliste"
CONF_URL = "url"
CONF_WISHLIST = "wunschliste"
CONF_SHOPPING = "einkaufsliste"
CONF_PREFIX = "praefix"
CONF_INTERVAL = "intervall"
CONF_MAX = "max_vorschlaege"
CONF_ZUTATEN = "zutatenliste"  # Cookidoo-Zutatenliste (optional, 0.4.0): Zutaten im Angebot hochholen
CONF_REZEPTLISTEN = "rezeptlisten"  # Cookidoo-Listen für Rezeptvorschläge (optional, 0.5.0)
CONF_VORRAT = "vorrat"  # Freitext: Zutaten, die bei Rezeptvorschlägen nicht mitzählen
CONF_ERGAENZEN = "einkauf_ergaenzen"  # normale Einträge der Einkaufsliste mit Angeboten ergänzen (0.3.0)
DEFAULT_PREFIX = "Wunsch: "
DEFAULT_INTERVAL = 15  # Minuten
DEFAULT_MAX = 2
DEFAULT_ERGAENZEN = True
SOFORT_SEKUNDEN = 5  # nach einer Änderung an Wunsch- oder Einkaufsliste so bald abgleichen
DEFAULT_VORRAT = "Wasser, Salz, Pfeffer, Eiswürfel"
