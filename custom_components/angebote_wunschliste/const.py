"""Konstanten der Integration Angebote-Wunschliste."""

DOMAIN = "angebote_wunschliste"
CONF_URL = "url"
CONF_WISHLIST = "wunschliste"
CONF_SHOPPING = "einkaufsliste"
CONF_PREFIX = "praefix"
CONF_INTERVAL = "intervall"
CONF_MAX = "max_vorschlaege"
CONF_ZUTATEN = "zutatenliste"  # Cookidoo-Zutatenliste (optional, 0.4.0): Zutaten im Angebot hochholen
CONF_REZEPTLISTEN = (
    "rezeptlisten"  # Cookidoo-Listen für Rezeptvorschläge (optional, 0.5.0)
)
CONF_RIG_STECKDOSE = "rig_steckdose"  # schaltbare Steckdose des Rigs (optional, 0.8.0)
CONF_SORTIEREN = "sortieren"  # Abteilungsnummer vorn („03. Butter“): Cookidoo sortiert nach Alphabet und Zahlen
CONF_REIHENFOLGE = "reihenfolge"  # Reihenfolge der Abteilungen (eine je Zeile)
CONF_KI = "ki_aufgabe"  # KI-Aufgabe (ai_task.*, optional, 0.11.0): ordnet unbekannte Einträge einer Abteilung zu
CONF_VORRAT = "vorrat"  # Freitext: Zutaten, die bei Rezeptvorschlägen nicht mitzählen
CONF_ERGAENZEN = "einkauf_ergaenzen"  # normale Einträge der Einkaufsliste mit Angeboten ergänzen (0.3.0)
DEFAULT_PREFIX = "W: "  # bis 0.8.3 „Wunsch: “ (wird automatisch umgestellt)
ALTER_PREFIX = "Wunsch: "
DEFAULT_INTERVAL = 15  # Minuten
DEFAULT_MAX = 2
DEFAULT_ERGAENZEN = True
SOFORT_SEKUNDEN = (
    5  # nach einer Änderung an Wunsch- oder Einkaufsliste so bald abgleichen
)
DEFAULT_VORRAT = "Wasser, Salz, Pfeffer, Eiswürfel"
RIG_TAKT_SEKUNDEN = 60  # so oft fragt Home Assistant den Pi, ob das Rig gebraucht wird
DEFAULT_SORTIEREN = True
KI_PAUSE_SEKUNDEN = (
    3600  # Eintrag nach einer gescheiterten KI-Anfrage so lange nicht erneut fragen
)
LISTEN_WARTEN_SEKUNDEN = 600  # so lange wartet der Abgleich still, wenn eine To-do-Liste noch nicht geladen ist
SCHREIB_PAUSE_SEKUNDEN = (
    900  # nach einem gescheiterten Schreiben: erste Pause, danach doppelt so lang …
)
SCHREIB_PAUSE_MAX = 6 * 3600  # … höchstens so lang
CONF_NACH_MAERKTEN = "nach_maerkten"  # Einkauf nach Märkten (0.13.0): Märkte wählen, Liste nach Markt und Abteilung
DEFAULT_NACH_MAERKTEN = True
MARKT_WARTEN_SEKUNDEN = 120  # nach dem letzten Umschalten eines Markts so lange warten, dann die Liste umsortieren
