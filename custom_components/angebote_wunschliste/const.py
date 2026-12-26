"""Konstanten der Integration Angebote-Wunschliste."""

from collections.abc import Mapping
from typing import Any

DOMAIN = "angebote_wunschliste"

CONF_URL = "url"
CONF_WISHLIST = "wunschliste"
CONF_SHOPPING = "einkaufsliste"
CONF_PREFIX = "praefix"
# Minuten; seit 0.14.0 nicht mehr einstellbar, gilt aber weiter, wenn es im Eintrag schon steht
CONF_INTERVAL = "intervall"
CONF_MAX = "max_vorschlaege"
# normale Einträge der Einkaufsliste mit Angeboten ergänzen (0.3.0)
CONF_ERGAENZEN = "einkauf_ergaenzen"
# Cookidoo-Zutatenliste (optional, 0.4.0): Zutaten im Angebot hochholen
CONF_ZUTATEN = "zutatenliste"
# Cookidoo-Listen für Rezeptvorschläge (optional, 0.5.0)
CONF_REZEPTLISTEN = "rezeptlisten"
# Freitext: Zutaten, die bei Rezeptvorschlägen nicht mitzählen
CONF_VORRAT = "vorrat"
# schaltbare Steckdose des Rigs (optional, 0.8.0)
CONF_RIG_STECKDOSE = "rig_steckdose"
# Abteilungsnummer vorn („03. Butter“): Cookidoo sortiert nach Alphabet und Zahlen
CONF_SORTIEREN = "sortieren"
# Reihenfolge der Abteilungen (eine je Zeile)
CONF_REIHENFOLGE = "reihenfolge"
# KI-Aufgabe (ai_task.*, optional, 0.11.0): ordnet unbekannte Einträge einer Abteilung zu
CONF_KI = "ki_aufgabe"
# Einkauf nach Märkten (0.13.0): Märkte wählen, Liste nach Markt und Abteilung
CONF_NACH_MAERKTEN = "nach_maerkten"

DEFAULT_PREFIX = "W: "
# bis 0.8.3 (wird automatisch umgestellt)
ALTER_PREFIX = "Wunsch: "
DEFAULT_INTERVAL = 15
DEFAULT_MAX = 2
DEFAULT_ERGAENZEN = True
DEFAULT_VORRAT = "Wasser, Salz, Pfeffer, Eiswürfel"
DEFAULT_SORTIEREN = True
DEFAULT_NACH_MAERKTEN = True

# nach einer Änderung an Wunsch- oder Einkaufsliste so bald abgleichen
SOFORT_SEKUNDEN = 5
# so oft fragt Home Assistant den Pi, ob das Rig gebraucht wird
RIG_TAKT_SEKUNDEN = 60
# Eintrag nach einer gescheiterten KI-Anfrage so lange nicht erneut fragen
KI_PAUSE_SEKUNDEN = 3600
# so lange wartet der Abgleich still, wenn eine To-do-Liste noch nicht geladen ist
LISTEN_WARTEN_SEKUNDEN = 600
# nach einem gescheiterten Schreiben: erste Pause, danach doppelt so lang, höchstens SCHREIB_PAUSE_MAX
SCHREIB_PAUSE_SEKUNDEN = 900
SCHREIB_PAUSE_MAX = 6 * 3600
# nach dem letzten Umschalten eines Markts so lange warten, dann die Liste umsortieren
MARKT_WARTEN_SEKUNDEN = 120

# Verbindung (Angebotstabelle, Listen): steht in den Daten des Eintrags, alles Übrige in den Optionen
VERBINDUNG = (CONF_URL, CONF_WISHLIST, CONF_SHOPPING)


def listen_id(einst: Mapping[str, Any]) -> str:
    """Eindeutige Kennung eines Eintrags: jede Kombination aus Wunsch- und Einkaufsliste nur einmal."""
    return f"{einst[CONF_WISHLIST]}->{einst[CONF_SHOPPING]}"
