"""Steckdose des Rigs: einschalten, wenn der Angebotsfinder das Rig braucht, ausschalten, wenn er es sicher
heruntergefahren hat (Pi: zustand/rig-strom.json, siehe angebote/rigstrom.py). Ohne Home Assistant testbar.

Regeln:
  * Bedarf gemeldet und noch gültig, Steckdose aus -> einschalten (und merken: „von uns“).
  * Kein Bedarf mehr, Pi meldet „heruntergefahren“, Steckdose an und von uns eingeschaltet -> ausschalten.
  * Sonst nichts: Wer die Steckdose von Hand einschaltet, behält sie an; meldet der Pi kein sicheres Aus (SSH oder
    sudoers fehlen, Rig hängt), bleibt der Strom an – lieber Strom verbraucht als ein hart abgeschaltetes System.
"""
from __future__ import annotations

PHASEN = {'einschalten': 'wird eingeschaltet', 'laeuft': 'läuft', 'herunterfahren': 'fährt herunter', 'aus': 'aus',
          'fehler': 'Fehler', 'nicht_erreichbar': 'nicht erreichbar', 'messung': 'Messung läuft'}


def entscheiden(pi, steckdose_an, von_uns, jetzt):
    """(aktion 'an'|'aus'|None, von_uns_neu, text)."""
    pi = pi or {}
    bedarf = bool(pi.get('bedarf')) and jetzt < (pi.get('bis') or 0)
    text = pi.get('text') or ''
    if bedarf and not steckdose_an:
        return 'an', True, 'Steckdose eingeschaltet: ' + (pi.get('grund') or 'Rig wird gebraucht')
    if not bedarf and steckdose_an and von_uns and pi.get('heruntergefahren'):
        return 'aus', False, 'Rig heruntergefahren – Steckdose ausgeschaltet'
    if not steckdose_an:
        von_uns = False
    return None, von_uns, text
