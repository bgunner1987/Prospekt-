# Einkaufsliste mit Angeboten 0.2.0

Ergänzt die Einkaufsliste in Home Assistant automatisch um passende Angebote aus den Prospekten der Woche:

```
Butter         →  Butter / Markenbutter Aldi 1,59 · Kerrygold Penny 1,99 · Meggle Lidl 2,19 (App 1,89)
Hack           →  Hack / Hackfleisch gemischt Penny 2,99 · Schweinehack Rewe 3,49 · Rinderhackfleisch Lidl 4,99
Klopapier      →  Klopapier / Hakle Kaufland 3,99 (App 3,49) · Kokett Aldi 4,49
Rinderhack     →  Rinderhack / Rinderhackfleisch Lidl 4,99
Brot           →  Brot                      (kein Angebot: Eintrag bleibt, wie er ist)
```

(Beispiele aus der mitgelieferten, erfundenen Beispieltabelle; `einkauf.py demo` zeigt sie.)

* **Eigenständig:** liest nur die CSV der Prospekterkennung (`SCHNITTSTELLE.md`), schreibt nur in die
  To-do-Liste von Home Assistant. Kein gemeinsamer Code mit dem Angebotsfinder; wenn eins ausfällt, läuft das
  andere weiter.
* **Auf dem Pi**, Python 3.9+ ohne Zusatzpakete, Benutzer-crontab ohne sudo.
* **Synonyme und Wortbildung:** Klopapier = Toilettenpapier = WC-Papier; Hack findet Rinderhack, Schweinehack und
  Hackfleisch gemischt; Butter findet Süßrahmbutter, aber weder Erdnussbutter noch Buttermilch, Butterkekse oder
  Kräuterbutter.
* **Wunschliste:** Wünsche wie „Ofenkäse“, „M&M's“ oder „Handschuhe Aldi“ kommen als „Wunsch: …“ auf die
  Einkaufsliste, sobald sie im Prospekt sind (siehe unten).
* **Jetson optional:** ein lokales Sprachmodell prüft Treffer nach, ordnet Angebote ohne Stichwort ein und lernt
  unbekannte Einträge. Das passiert asynchron und nur, wenn der Jetson frei ist (siehe unten).

## Installation

1. `Einkaufsliste_<Version>.zip` herunterladen.
2. Den Startblock (im Chat) auf dem Server-Pi als `user` ohne `sudo` einfügen.
3. Den angezeigten Upload-Link öffnen und die ZIP auswählen.
4. Im Terminal geht es weiter:
   * Adresse von Home Assistant (z. B. `http://homeassistant.local:8123` oder `http://192.168.178.x:8123`)
   * **Langzeit-Zugangstoken**: in Home Assistant unten links auf den eigenen Namen → *Sicherheit* →
     *Langlebige Zugangstoken* → *Token erstellen*. Am besten einen eigenen HA-Benutzer „Einkaufsliste“ anlegen
     (ohne Admin-Rechte) und den Token dort erstellen.
   * die Liste auswählen (alle To-do-Listen werden angezeigt)
   * optional die Wunschliste auswählen
   * Vorschau: was sich ändern würde, **bevor** etwas geschrieben wird
   * Zeitplan einrichten (alle 5 Minuten) und einmal ausführen

Programm: `~/einkaufsliste-angebote/<Version>-<Prüfsumme>/`, `~/einkaufsliste-angebote/aktuell` zeigt auf die
laufende Version. Einstellungen und Zustand: `~/einkaufsliste-angebote/zustand/` (Token nur für den Benutzer
lesbar). Eine neue Version wird genauso installiert; vorhandene Einstellungen werden übernommen.

## Home Assistant

**Liste:** funktioniert mit jeder To-do-Liste in HA (Einkaufsliste, Lokale To-do-Liste, Bring!, …). Geschrieben
wird über `todo.update_item`. Der Zusatz steht hinter ` / ` im Namen des Eintrags. Kann die Liste
Beschreibungen (z. B. *Lokale To-do-Liste*), kommen dort zusätzlich Details hin (Artikelname, Grundpreis, gültig
bis). Eigener Text in der Beschreibung bleibt erhalten.

```
Butter / Markenbutter Aldi 1,59 · Kerrygold Penny 1,99 · Meggle Lidl 2,19 (App 1,89)
  Angebote (automatisch):
  • Deutsche Markenbutter – Aldi 1,59 €, 6,36 €/kg, bis Sa 05.12.
  • KERRYGOLD Original Irische Butter – Penny 1,99 €, 7,96 €/kg, bis Sa 05.12.
  • Meggle Feine Butter – Lidl 2,19 €, mit App 1,89 €, 8,76 €/kg, bis Sa 05.12.
```

Bei jedem Lauf wird der ursprüngliche Eintrag zurückgewonnen und der Zusatz neu berechnet. Läuft ein Angebot ab,
steht wieder nur „Butter“ da, wird ein anderes günstiger, ändert sich der Zusatz. Ändert jemand den Eintrag
(„Kerrygold Butter“), gilt der neue Text. Abgehakte Einträge werden nicht angefasst.

**Dashboard:** `homeassistant/dashboard-ansicht.yaml` ist eine fertige Ansicht „Einkauf“ mit der Liste und
einer Übersicht aller Angebote zur Liste. Die Übersicht stammt aus dem Sensor `sensor.einkaufsliste_angebote`,
den das Programm setzt (Zustand = Anzahl der Einträge mit Angebot, Attribute = Vorschläge je Eintrag).
Optional: `homeassistant/automation-benachrichtigung.yaml` meldet neue Angebote aufs Handy.

**Zurücknehmen:** `einkauf.py zuruecksetzen` entfernt alle Zusätze und Wunsch-Einträge, `einkauf.py zeitplan entfernen`
den Zeitplan.

**Händler im Eintrag:** „Butter Aldi“ oder „Handschuhe bei Aldi“ sucht nur bei diesem Händler.

## Wunschliste

Eine zweite To-do-Liste in Home Assistant für Dinge, die ihr gern hättet, *wenn* sie im Angebot sind:
„Ofenkäse“, „M&M's“, „Handschuhe Aldi“, „Raclette-Käse“ … Sobald ein Wunsch im Prospekt ist, steht er auf der
Einkaufsliste, klar gekennzeichnet:

```
Wunsch: Ofenkäse / Rougette Lidl 2,49 · Rougette Aldi 2,29 ab Mo
Wunsch: M&M's / Peanut Penny 1,99
Wunsch: Handschuhe bei Aldi / Arbeitshandschuhe Aldi 3,99
```

**Anlegen:** in Home Assistant *Einstellungen → Geräte & Dienste → Integration hinzufügen → „Lokale To-do-Liste“*,
Name „Wunschliste“ (ergibt `todo.wunschliste`). Danach `einkauf.py einrichten` erneut ausführen und die Liste wählen
(oder `"wunschliste": {"liste": "todo.wunschliste"}` in `einstellungen.json`).

**Regeln:**
* Nur Treffer im Artikelnamen, nichts aus dem Kleingedruckten. Ungefragt soll nichts Falsches auf die Liste kommen.
* **Abgehakt** (gekauft) oder gelöscht: kommt für dieselben Angebote nicht wieder. Ein neues Angebot (z. B. nächste
  Woche, anderer Händler) setzt den Wunsch erneut auf die Liste.
* **Angebot vorbei:** der Wunsch-Eintrag verschwindet wieder von der Einkaufsliste.
* **Von Hand geändert** („Ofenkäse für Samstag“): gehört euch und wird nicht mehr angefasst.
* **Steht der Artikel schon normal auf der Einkaufsliste**, wird kein zweiter Eintrag angelegt.
* Der Wunsch selbst bleibt auf der Wunschliste (Wünsche wiederholen sich). Wunsch abhaken oder löschen = nicht mehr
  gewünscht; ein noch offener Wunsch-Eintrag wird dann weggeräumt.
* Kann die Wunschliste Beschreibungen (Lokale To-do-Liste kann es), steht dort, wo und bis wann es den Wunsch gerade gibt.
* Einstellungen: `"wunschliste": {"liste": "todo.wunschliste", "praefix": "Wunsch: ", "max_vorschlaege": 2}`.

Dashboard: Abschnitt „Wunschliste“ in `homeassistant/dashboard-ansicht.yaml`. Handy-Meldung, sobald ein Wunsch im
Angebot ist: `homeassistant/automation-wunsch-im-angebot.yaml`.

## Wie der Abgleich arbeitet

1. **Eintrag bereinigen:** Mengen und Notizen fallen weg (`2x Butter`, `500 g Hack`, `Milch (die gute)`).
   Der Eintrag selbst bleibt in der Liste unverändert.
2. **Begriff nachschlagen** (`begriffe.json`, ~150 Begriffe):
   * *gleichbedeutend* (`woerter`): Klopapier, Toilettenpapier, WC-Papier
   * *Unterarten* (`unterarten`): „Nudeln“ findet Spaghetti und Penne, „Spaghetti“ findet keine Penne
   * *zusammengesetzt*: „Rinderhack“ = Bestimmungswort „Rind“ + Begriff Hackfleisch, also Rinderhackfleisch und
     „Hackfleisch vom Rind“, aber kein Schweinehack
   * *unbekannt*: das Wort selbst (und, sobald vorhanden, die Antwort des Jetson)
3. **Deutsche Wortbildung:** Der Begriff am Wortende passt (Süß­rahm**butter**, Cocktailrispen**tomaten**), am
   Wortanfang nicht (**Butter**milch, **Tomaten**mark). Ausnahmen je Begriff (`nicht`): Erdnussbutter,
   Himbeereis bei Reis, Motoröl bei Öl, Toilettenpapierhalter …
4. **Zusatzwörter** müssen im Angebot vorkommen (Name oder Kleingedrucktes): „Kerrygold Butter“, „Milch fettarm“,
   „Toilettenpapier 3-lagig“.
5. **Rangfolge:** Treffer im Artikelnamen vor Treffern nur im Kleingedruckten; günstigster Grundpreis zuerst (nur
   gleiche Einheit), sonst günstigster Preis; je Kurzname nur das günstigste Angebot; `unsicher` erkannte Zeilen
   werden nicht vorgeschlagen.
6. **Kurzname:** die Sorte, wenn sie spezieller ist als der Eintrag (Rinderhackfleisch, Weidemilch, Barilla
   Spaghetti), sonst die Marke (Kerrygold, Hakle, Pril), dazu Unterscheider wie „gemischt“ oder „Bio“.

**Eigene Begriffe:** `~/einkaufsliste-angebote/zustand/begriffe-eigene.json` (gleiches Format, ergänzt die
mitgelieferten Begriffe):

```json
{"begriffe": [
  {"name": "Butter", "woerter": ["Ghee"]},
  {"name": "Kaffee", "unterarten": ["Dallmayr Prodomo"]},
  {"name": "Hundefutter", "nicht": ["Hundebett"]}
]}
```

Testen ohne Home Assistant: `einkauf.py suche Butter Hack Klopapier` zeigt, was vorgeschlagen würde und welche
Angebote warum passen.

## Jetson (optional, standardmäßig aus)

Das Wörterbuch deckt die üblichen Einträge ab. Der Jetson hilft dort, wo es nicht reicht:

| Frage | Beispiel | Wirkung |
| --- | --- | --- |
| Begriff | „WC-Rollen“ ist unbekannt | Oberbegriff Toilettenpapier + Suchwörter |
| Prüfen | passt „Kerrygold Extra“ zu „Butter“? | unpassende Treffer fallen weg, Kurzname vom Modell |
| Einordnen | „Softie Comfort 3-lagig“ | wird als Toilettenpapier gefunden, obwohl das Wort fehlt |

**Asynchron:** Der Listenlauf (alle 5 Minuten) fragt nie selbst. Er nutzt vorhandene Antworten und legt offene
Fragen ab (`zustand/ki-fragen.json`). `einkauf.py ki` (Zeitplan alle 30 Minuten) beantwortet sie gebündelt
(Standard höchstens 240 s je Sitzung) und wendet die Antworten sofort an. Antworten bleiben gespeichert, solange
sich Eintrag bzw. Artikeltext nicht ändern (`zustand/ki-wissen.json`).

**Nur wenn der Jetson frei ist.** Das kleine Programm `jetson_textfragen.py` wird per SSH (gleiche Verbindung wie
der Angebotsfinder, `ssh.json`) übergeben. Es läuft als `user` ohne sudo, installiert, startet oder stoppt nichts
und lädt nichts herunter. Vor dem ersten Modellaufruf prüft es:

1. keine Sperrzeit (Paperless 01:55–04:15), optional nur in erlaubten Zeitfenstern
2. kein Paperless-Import/-Klassifikationsjob aktiv
3. die Sperre des Angebotsfinders ist frei. Sie wird während der Fragen gehalten: Will die Bildprüfung in
   dieser Zeit starten, pausiert sie geordnet und setzt danach selbst fort (vorhandenes Verhalten des
   Angebotsfinders). Auf dem Pi wird zusätzlich vorher geprüft, ob dessen Bildprüfung gerade läuft.
4. Ollama läuft schon, das Modell ist vorhanden (Standard `qwen3.5:4b-q4_K_M`, das der Angebotsfinder ohnehin nutzt)
5. kein anderes Modell ist geladen
6. genug freier Arbeitsspeicher neben Whisper (Standard 5000 MiB `MemAvailable`, während der Fragen mindestens 700 MiB)

Danach wird das Modell entladen. Trifft eine Bedingung nicht zu, heißt es „übersprungen“ mit Grund, und der
nächste Versuch folgt nach 30 Minuten.

```
python3 -I -B ~/einkaufsliste-angebote/aktuell/einkauf.py jetson-pruefen   # nur prüfen, lädt kein Modell
```

Einschalten in `zustand/einstellungen.json`: `"ki": {"aktiv": true}` und danach `einkauf.py zeitplan einrichten`.
Andere Wege: `"weg": "ollama", "ollama_url": "http://…:11434"` (z. B. ein Ollama auf dem Pi oder im Netz) oder
`"weg": "aus"`.

## Einstellungen (`zustand/einstellungen.json`)

```json
{
  "homeassistant": {"url": "http://homeassistant.local:8123", "token": "…", "liste": "todo.einkaufsliste",
                    "ssl_pruefen": true, "sensor": "sensor.einkaufsliste_angebote"},
  "angebote": {"dateien": ["~/angebotsfinder-mehrseiten-060/zustand/angebotstabelle.csv",
                           "~/angebotsfinder-mehrseiten-060/zustand/angebote.csv"],
               "status_ausschliessen": ["unsicher"], "vorschau_tage": 3},
  "anzeige": {"trenner": " / ", "zwischen": " · ", "max_vorschlaege": 3, "max_zeichen": 100, "app_preis": true,
              "beschreibung": "auto", "im_namen": true, "haendler_namen": {"PENNY": "Penny"}},
  "wunschliste": {"liste": null, "praefix": "Wunsch: ", "max_vorschlaege": 2, "beschreibung": "auto"},
  "zeitplan": {"minuten": 5, "ki_minuten": 30},
  "ki": {"aktiv": false, "weg": "jetson", "host": "user@192.168.178.210", "modell": "qwen3.5:4b-q4_K_M",
         "budget_s": 240, "min_frei_mib": 5000, "sperrzeiten": ["01:55-04:15"], "erlaubt": [],
         "angebote_einordnen": true}
}
```

Nur die Werte eintragen, die vom Standard abweichen. `beschreibung`: `auto` (wenn die Liste es kann), `ja`, `nein`.
`im_namen: false`: Angebote nur in der Beschreibung, Namen bleiben sauber (gut für Bring! und für die Sprachausgabe
„Was steht auf der Einkaufsliste?“). Das wirkt nur bei Listen mit Beschreibung, sonst bleibt der Zusatz im Namen.
`sensor`: leer lassen, um keinen Sensor zu setzen.

## Befehle

```
P=~/einkaufsliste-angebote/aktuell/einkauf.py
python3 -I -B $P einrichten      # Verbindung, Liste, Vorschau, Zeitplan
python3 -I -B $P probe           # zeigt, was sich ändern würde (schreibt nichts)
python3 -I -B $P lauf            # einmal ausführen
python3 -I -B $P suche Butter    # nur die Angebotstabelle befragen
python3 -I -B $P status          # letzter Lauf, Quellen, Jetson, Zeitplan
python3 -I -B $P demo            # Vorführung mit Beispieldaten
python3 -I -B $P zuruecksetzen   # alle Zusätze entfernen
python3 -I -B $P zeitplan anzeigen|einrichten|entfernen
```

Protokoll: `~/einkaufsliste-angebote/zustand/lauf.log` (nur Änderungen und Fehler).

## Was geprüft ist und was nicht

* 85 automatische Tests unter Python 3.9 und 3.13 (`python3 -B -m unittest discover -s tests` im Programmordner),
  Jetson-Programm zusätzlich unter 3.8 geladen: Wunschliste (hinzufügen, abhaken, nächstes Angebot, Angebot vorbei,
  von Hand geändert, Doppelte, Beschreibungen), Abgleich (Synonyme,
  Komposita, Fallen wie Erdnussbutter/Himbeereis/Tomatenmark), CSV-Formate beider Dateien, kompletter Lauf gegen
  ein nachgebautes Home Assistant (REST-API inkl. alter Antwortform, Beschreibungen, Fehler, Token), alle
  Schutzprüfungen des Jetson-Programms, SSH-Übergabe, Kreislauf Liste → Jetson → bessere Liste mit
  nachgebautem Ollama, Startblock-Installation.
* **Nicht geprüft:** echtes Home Assistant, echte Wochentabelle des Pi (die Beispieltabelle ist erfunden), der
  echte Jetson (Speicherbedarf von Qwen neben Whisper, Verhalten der Sperre unter Last). Die Trefferquote auf
  echten Listen und Prospekten ist noch nicht gemessen. Dafür eignet sich `einkauf.py probe` bzw.
  `suche` mit der echten Tabelle.
