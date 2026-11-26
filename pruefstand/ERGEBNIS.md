# Prüfstand: Messung 0.5.9 gegen 0.6.0 (26.11.2026)

## Was hier gemessen wurde – und was nicht

* **Gemessen:** die echte CPU-Erkennungskette beider Versionen (PP-OCRv5 in 7 Ansichten, Seitenanalyse,
  Preisinventar, Zuordnung, Varianten, Widerspruchsprüfung) auf **synthetischen Prospektseiten mit exakt
  bekannter Referenz**. Beide Versionen lesen identische OCR-Rohdaten (gemeinsamer OCR-Speicher).
* **Nicht gemessen:** echte neue Händlerprospekte (in der Entwicklungsumgebung nicht abrufbar) und die
  Bildmodelle auf dem Jetson. Die Werte sind **kein Nachweis der Erkennungsquote auf echten Prospekten.**
  Echte Prospekte haben Fotos, Verläufe, schräge Schilder, Überlappungen und Schriften, die der Prüfstand
  nur teilweise nachbildet.
* **Gegen Überanpassung:** Der *zurückgehaltene* Satz (anderes Raster, dichter, andere Zufallswerte) wurde
  erst nach Abschluss der Entwicklung gemessen und nicht zum Optimieren verwendet. Die Fehler des
  Entwicklungssatzes wurden einzeln auf ihre Ursache untersucht. Zwei Ursachen lagen im Generator
  (unlesbarer App-Hinweis, Text außerhalb des Angebotskastens); sie wurden im Generator behoben und
  0.5.9 wurde danach neu gemessen.
* Zusätzlich gilt das Regressionsorakel auf **sechs echten Altseiten** (PENNY, REWE, EDEKA) weiter:
  35/35 große Preisanker mit richtigem Betrag und richtiger Beschreibung.

Nachbauen: `python3 pruefstand/erzeugen.py <ordner>` (bzw. `--zurueckgehalten`), `lauf.py`, `auswerten.py`.
Rohwerte je Seite und Fehler: `pruefstand/ergebnisse/*.json`.

## Kennzahlen

„Angebot korrekt“ = Hauptpreis gefunden **und** der richtigen Beschreibung zugeordnet.
„Stiller Fehler“ = falscher Preis, falsche Zuordnung oder falsche Rolle, aber automatisch als geprüft freigegeben.
Das ist für einen Betrieb ohne menschliche Kontrolle die wichtigste Kennzahl.
„+ Nachprüfung“ = zusätzlich die begrenzten lokalen OCR-Stufen (Abdeckung, Kontext, Detail, Kontrast).

### Entwicklungssatz (9 Seiten, 72 Angebote, 2 Spalten)

| Kennzahl | 0.5.9 | 0.6.0 | 0.6.0 + Nachprüfung |
| --- | --- | --- | --- |
| Sichtbare Verkaufspreise erkannt | 74/84 (88,1 %) | 81/84 (96,4 %) | 82/84 (97,6 %) |
| Angebote korrekt | 51/72 (70,8 %) | 69/72 (95,8 %) | 70/72 (97,2 %) |
| Fehlende Angebote | 21 | 3 | 2 |
| Zuordnungen richtig / falsch / fehlend | 69 / 8 / 14 | 96 / 0 / 2 | 98 / 1 / 1 |
| Zuordnungspräzision | 89,6 % | 100 % | 99,0 % |
| Preisrollen richtig | 123/157 (78,3 %) | 161/164 (98,2 %) | 162/166 (97,6 %) |
| Varianten | 0/3 | 3/3 | 3/3 |
| Beschreibungen mit fremden Preisen | 5 | 0 | 0 |
| Doppelt gezählte Preisstellen | 1 | 0 | 4 ¹ |
| Scheinpreise | 7 | 2 | 1 |
| Offene Befunde | 63 | 12 | 14 |
| Automatisch freigegeben und richtig | 58 | 95 | 95 |
| **Stille Fehler** | **5** | **0** | **0** |

### Zurückgehaltener Satz (9 Seiten, 135 Angebote, 3 Spalten, dichter)

| Kennzahl | 0.5.9 | 0.6.0 | 0.6.0 + Nachprüfung |
| --- | --- | --- | --- |
| Sichtbare Verkaufspreise erkannt | 128/155 (82,6 %) | 145/155 (93,5 %) | 147/155 (94,8 %) |
| Angebote korrekt | 97/135 (71,9 %) | 125/135 (92,6 %) | 126/135 (93,3 %) |
| Fehlende Angebote | 38 | 10 | 9 |
| Zuordnungen richtig / falsch / fehlend | 126 / 7 / 14 | 162 / 0 / 2 | 162 / 2 / 2 |
| Zuordnungspräzision | 94,7 % | 100 % | 98,8 % |
| Preisrollen richtig | 239/276 (86,6 %) | 291/293 (99,3 %) | 294/295 (99,7 %) |
| Varianten | 0/3 | 3/3 | 3/3 |
| Beschreibungen mit fremden Preisen | 3 | 0 | 1 ² |
| Scheinpreise | 2 | 1 | 1 |
| Offene Befunde | 67 | 23 | 26 |
| Automatisch freigegeben und richtig | 118 | 152 | 148 |
| **Stille Fehler** | **4** | **0** | **0** |

¹ Alle vier innerhalb derselben Variantenzeile (Pfanne): zwei Lesungen derselben Inline-Preise werden nicht
zusammengeführt. Kein anderes Angebot betroffen, die Preistabelle zeigt jeden Wert einmal. Restmangel für 0.6.1.

² Die Nachprüfung erzeugte eine Fehlzuordnung (Mineralwasser erhielt App- und ohne-App-Preis der Roten Bete
darunter, ausgelöst durch den Rechenzufall 1,5 l × 0,33 € ≈ 0,50 €). In einer ersten Fassung war das ein
**stiller Fehler**. Daraufhin wurden die Widerspruchsarten `mehrere_app_preise` und
`ueberzaehlige_preise_neben_leerer_beschreibung` ergänzt. Jetzt ist der Fall ein offener Widerspruch mit der
Strategie „Zuordnung prüfen“ für die Bildmodelle, keine Freigabe.

## Fehlerursachen (zurückgehaltener Satz)

| Ursache | 0.5.9 | 0.6.0 |
| --- | --- | --- |
| Angebot fehlt (Hauptpreis nicht richtig zugeordnet) | 38 | 10 |
| Preisrolle falsch | 37 | 2 |
| Preis nicht erkannt (OCR hat ihn nicht gelesen) | 27 | 10 |
| Preis ohne Zuordnung | 14 | 2 |
| Falsche Zuordnung | 7 | 0 |
| Beschreibung mit Preisen mehrerer Angebote | 3 | 0 |
| Varianten fehlen | 3 | 0 |
| Scheinpreise | 2 | 1 |

Die verbleibenden Fehler in 0.6.0 sind überwiegend **OCR-Auslassungen** (Preis wurde gar nicht gelesen,
z. B. „-.50“ mit verschlucktem Strich). Genau dafür sind die Abdeckungsaufgaben der Bildmodelle auf dem Jetson da.
Ihre Wirkung ist hier nicht gemessen.

## Qualität der automatischen Fehlerkorrektur (lokale Nachprüfung)

| Stufe | Aufträge (Entw. / Zur.) | Ergebnis geändert | offene Befunde danach (Entw. / Zur.) |
| --- | --- | --- | --- |
| Abdeckung | 36 / 36 | ja | 15 / 22 |
| Kontext | 15 / 21 | ja | 15 / 24 |
| Detail | 14 / 24 | ja | 17 / 24 |
| Kontrast | 16 / 24 | ja | 14 / 24 |

Bewertung: Die Nachprüfung findet zusätzliche Preise (Entw. +1, Zur. +2 Verkaufspreise) und Angebote (+1 / +1).
Sie erzeugt aber auch neue Fehlzuordnungen (+1 / +2), die jetzt als Widerspruch offen bleiben.
Sie ist also nützlich, aber kein Selbstläufer. Jede Stufe muss weiterhin durch die Widerspruchsprüfung
abgesichert sein. Die Zahl offener Befunde sinkt dadurch nicht automatisch. Laufzeit hier (4 CPU-Kerne,
x86): ca. 2–3 Minuten je 9 Seiten; auf dem Raspberry Pi 5 entsprechend länger.

## Ursachen der Verbesserung (schrittweise gemessen, Entwicklungssatz, „Angebote korrekt“)

Während der Entwicklung wurde der Generator zweimal korrigiert (A → B: App-Hinweis lesbar; B → C: kein Text
außerhalb der Angebotskästen). Vergleichbar sind nur Zeilen mit demselben Seitenstand; 0.5.9 wurde auf jedem
Stand neu gemessen.

| Seitenstand | Codestand | Angebote korrekt | stille Fehler |
| --- | --- | --- | --- |
| A | 0.5.9 | 69,4 % | 7 |
| A | + hochgestellte Cents, l/I/\|-Normalisierung | 84,7 % | 1 |
| A | + Zeilenwörter zusammenführen, kurze Non-Food-Texte, Merkmalsregel | 94,4 % | 0 |
| B | 0.5.9 | 68,1 % | 6 |
| B | + Varianten („∅“, „je“), „-.99“ | 94,4 % (Varianten 3/3) | 0 |
| B | + exklusive globale Zuordnung, Widerspruchsprüfung | 97,2 % | 0 |
| C | 0.5.9 | 70,8 % | 5 |
| C | 0.6.0 final (zusätzlich Rollenhinweise aus Nachbarwörtern, Bildpaket-Fixes) | 95,8 % | 0 |
