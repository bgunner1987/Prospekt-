# Schnittstelle Prospekterkennung → Einkaufsliste

Die beiden Programme teilen **keinen Code** und laufen getrennt. Die einzige Verbindung ist eine CSV-Datei, die die
Erkennung schreibt und die Einkaufsliste nur liest. Fällt die Erkennung aus oder läuft gerade neu, bleibt die
Einkaufsliste unverändert. Fehlt die Datei ganz, wird nichts entfernt.

```
  Angebotsfinder (Pi + Jetson)                    Einkaufsliste (Pi)                  Home Assistant
  Prospekte → Erkennung → angebotstabelle.csv ──► einkauf.py lauf (alle 5 min) ──► todo.einkaufsliste
                        → angebote.csv (DB)    ──►      │                          sensor.einkaufsliste_angebote
                                                        └─ einkauf.py ki (alle 30 min) ◄──► Jetson (Ollama, nur wenn frei)
```

## Dateien

Standardmäßig (änderbar in `einstellungen.json` → `angebote.dateien`, Reihenfolge = Vorrang):

1. `~/angebotsfinder-mehrseiten-060/zustand/angebotstabelle.csv`: Wochentabelle des letzten Laufs (genaueste Statusangaben).
2. `~/angebotsfinder-mehrseiten-060/zustand/angebote.csv`: Export der Angebotsdatenbank (alle Läufe und Wochen, auch Seiten früherer Auswahlen).

Gleiche Angebote in beiden Dateien zählen einmal (Händler + Artikel + Variante + Preis + gültig bis), es gilt die
zuerst genannte Datei. Die Erkennung schreibt beide Dateien atomar (erst `.neu`, dann umbenennen). So liest die
Einkaufsliste nie eine halbe Datei.

## Format

* Trennzeichen `;` (auch `,` oder Tabulator werden erkannt), UTF-8 mit oder ohne BOM.
* Erste Zeile = Spaltennamen. Reihenfolge egal, Groß-/Kleinschreibung, Umlaute, Leer- und Sonderzeichen in den
  Namen egal (`Gültig bis` = `gueltig_bis`).
* Beträge in Euro mit Komma oder Punkt (`1,99`, `1.99`, `-.99`). Ein Apostroph vor `=+-@` (Formelschutz der
  Datenbank) wird entfernt.

| Feld | Pflicht | Spaltennamen (Beispiele) | Inhalt |
| --- | --- | --- | --- |
| Händler | ja | `Händler`, `haendler` | `PENNY`, `ALDI_NORD`, `Kaufland` … (Anzeige: Penny, Aldi, Kaufland) |
| Artikel | ja | `Artikel`, `artikel` | Name, wie im Prospekt (`KERRYGOLD Original Irische Butter`) |
| Preis | ja | `Preis €`, `preis_eur` | Verkaufspreis ohne App/Karte |
| Variante | nein | `Variante` | Sorte/Größe bei Sammelangeboten |
| Beschreibung | nein | `Beschreibung` | Kleingedrucktes (`je 250-g-Packung (1 kg = 7.96)`); wird für Zusatzwörter wie „fettarm“, „3-lagig“ durchsucht |
| App-Preis | nein | `App-/Kartenpreis €`, `app_preis_eur` | wird als „(App 1,49)“ angezeigt |
| Streichpreis | nein | `Streichpreis/UVP €` | nur Beschreibung/Sensor |
| Grundpreis | nein | `Grundpreis` (`7,96 €/kg`, auch Bereich `7,96 – 9,20 €/kg`) oder `grundpreis_eur` + `grundpreis_einheit` | Rangfolge: günstigster Grundpreis zuerst (nur gleiche Einheit) |
| Gültig von/bis | nein | `gültig von`, `gültig bis` (`2026-11-30` oder `30.11.2026`) | abgelaufene Angebote fallen weg, kommende werden bis 3 Tage vorher als „ab Mo“ gezeigt |
| Woche | nein | `woche` (`2026-KW49`) | Ersatz für „gültig bis“ (Samstag der Woche) |
| Status | nein | `Status` | `bestätigt`, `wahrscheinlich`, `offen`, `unsicher`; **`unsicher` wird nicht vorgeschlagen** |
| Suchbegriffe | nein | `Suchbegriffe`, `Oberbegriffe` | *Vorschlag, siehe unten* |

Zeilen ohne Preis oder ohne Artikel (z. B. `(Preis ohne erkannte Beschreibung)`) werden übersprungen.

## Vorschläge für die Erkennung (optional, nichts davon ist nötig)

1. **Spalte `Suchbegriffe`**: allgemeine Einkaufsbegriffe je Angebot, getrennt mit `|`
   (`Toilettenpapier|Klopapier`). Wenn die Bildprüfung auf dem Jetson ohnehin Qwen geladen hat, kostet das
   Einordnen der ~800 Wochenangebote wenige Minuten und spart der Einkaufsliste eigene Jetson-Läufe. Die
   Einkaufsliste nutzt die Spalte schon heute, wenn sie existiert (wie die Einordnung durch den Jetson).
2. **Spalte `Menge`** in der Wochentabelle (`250 g`, `8 x 150 Blatt`), sie steht bisher nur im Datenbank-Export.
3. **Händler mit Markt**, falls später mehrere Filialen desselben Händlers verglichen werden sollen (`PENNY Bleckede`).
