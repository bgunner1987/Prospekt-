# Review des Stands 0.5.9 (26.11.2026)

Grundlage: vollständige Durchsicht aller 77 Dateien aus `Angebotsfinder_Neunseiten_059.zip`
(~8.300 Zeilen Python/JSON) und eigene Ausführung der Testsuite. Der Ausgangsstand liegt
unverändert im ersten Commit dieses Repos (`55d1c96`).

## Kurzfassung

| Bereich | Stand 0.5.9 | Bewertung |
| --- | --- | --- |
| Testsuite | 156 Tests, hier nachvollzogen: **alle grün** (29 s) | Tests prüfen Abläufe mit simulierten OCR-/GPU-Antworten, nicht die Erkennungsqualität |
| Selbstständiger Internetdownload | **nicht vorhanden** | Kernanforderung verfehlt (siehe 1) |
| OCR mit Wortpositionen | vorhanden (RapidOCR PP-OCRv5, 7 Ansichten je Seite, optional Tesseract-TSV) | solide |
| Layoutanalyse | Preisanker → Spalten → Trennlinien → Konturkästen | vorhanden, rein geometrisch |
| Visuelle Objekterkennung | Jetson-Aufgabe `object_scan` (maskierte Ausschnitte, Qwen + Gemma) | Ergebnis wird **kaum verwertet** (siehe 3) |
| Preis-Produkt-Zuordnung | Punktwert je Preis, gierig und unabhängig je Preis | **keine Exklusivität** – Ursache für Doppel- und Fehlzuordnungen (siehe 2) |
| Widerspruchsprüfung | offene Befunde (Betrag, Rolle, Besitzer, Beschreibung ohne Preis) | wichtige Widerspruchsarten fehlen (siehe 4) |
| Gezielte Wiederholung | lokale OCR-Stufen + 2 Bildmodellrunden | jede Seite/jede Zeile wird geprüft, nicht nur Unklares (siehe 5) |
| Qualitätsmessung | `accuracy_percentage: null` | **kein Werkzeug**, das Ergebnisse mit einer Referenz vergleicht (siehe 6) |
| Weboberfläche, Diagnose-ZIP, Wiederaufnahme, GPU-/Paperless-Koordination | vorhanden und sorgfältig | beibehalten |

## 1. Beschaffung: kein autonomer Wochenabruf

`quellen.py` sucht **drei bestimmte PDFs** anhand fest eingetragener SHA-256-Prüfsummen
(Prospekte 16.–21.11.2026) auf der lokalen Festplatte. Der „Internetabruf“ (`_download`) ruft nur
die drei fest hinterlegten weekli.de-URLs ab und akzeptiert ein PDF nur, wenn es **bytegenau** dem
alten Prüfsummenstand entspricht. Für jede neue Woche endet der Lauf daher zwangsläufig in
„Warten auf vollständige Originalprospekte“. Der Ausweg ist ein manueller Upload, also genau das,
was die Anforderung ausschließt.

Außerdem fehlen:
- ein Zeitplan (wöchentlich, mehrtägige Nachkontrolle, z. B. für spät veröffentlichte REWE-Prospekte),
- händlerspezifische Abruflogik (Lidl, ALDI Nord, PENNY, REWE, EDEKA, Netto, Rossmann),
- die Erkennung bereits bekannter, unveränderter Seiten über Wochen hinweg,
- die Verarbeitung *aller* Seiten. Der gesamte Ablauf ist auf **genau 9 Seiten, genau 3 Händler**
  festgelegt (`util.verify_dataset`, `fresh.prepare_observations`, `quellen._render`, `jetson/handoff.MAX_PAGES`).

0.5.9 ist damit ein Versuchsaufbau für einen einzigen Neunseitenlauf, kein wöchentliches System.

## 2. Zuordnung: jeder Preis entscheidet für sich allein

`autonomy/ledger.py::resolve` bewertet jeden Preis gegen jede Beschreibung (`relationship_score`)
und übernimmt die beste Beschreibung, sobald Punktwert ≥ 1,45 und Abstand zum Zweitbesten ≥ 0,55.
Dabei wird nicht berücksichtigt, ob dieselbe Beschreibung schon einen anderen Verkaufspreis besitzt
oder ob eine Nachbarbeschreibung ohne Preis bleibt. Daraus folgen genau die in der Übergabe
beschriebenen Fehler:

- „Kartoffelpreis 4,99 € bei Roter Bete“: Die Rote-Bete-Beschreibung kann ihren eigenen Preis
  *und* den Kartoffelpreis erhalten. Die Kartoffelbeschreibung bleibt ohne Preis. Beides wird nur
  als zwei getrennte offene Befunde sichtbar, nicht als zusammenhängender Widerspruch.
- „0,99-€-Schild mehrfach zugeordnet“: Mehrere OCR-Lesungen derselben Stelle werden nur über
  Überlappungsregeln zusammengeführt (`same_occurrence`, `physical_groups`). Bleiben zwei Lesungen
  getrennt, erhalten sie unabhängig voneinander Besitzer.

## 3. Bildobjekte ↔ Preise ↔ Angebotsgruppen

Objekte aus dem Jetson (`purpose: objects`) werden in `pipeline.analyse` gesammelt, beeinflussen die
Zuordnung aber nur über:
- `relationship_score`: höchstens +0,6 Punkte bei ≥ 2 gemeinsamen Wörtern zwischen
  Verpackungsaufdruck und Werbetext,
- `finish_graph`: ein Objekt-Beschreibungs-Link entsteht nur bei ≥ 2 gemeinsamen Wörtern und gilt
  erst bei zwei Modellfamilien als „supported“.

Der Objekt-Prompt verlangt ausdrücklich nur Text **auf der Verpackung**, und Werbetexte werden
maskiert. Verpackungsaufdruck („MILKA“) und Werbetext („Milka Schokolade 100-g-Tafel“) teilen deshalb
selten zwei Wörter. Das erklärt die „41 Ergebniszeilen ohne nutzbare Objektverknüpfung“.
Es gibt **keine räumliche Objekt-Angebots-Zuordnung** (Objekt im selben Angebotskasten/derselben
Spalte) und **keinen Mengenabgleich** (3 Pflanzen, 4 Preise), wie in Abschnitt 7 der Übergabe gefordert.
Die Dreifach-Verknüpfung in `jetson/vision.py` (`LINK`, `summarize`) ist in 0.5.9 nicht mehr
eingebunden (`retry_worker.run` ersetzt `worker.run`), also toter Code.

## 4. Fehlende Widerspruchsarten

Vorhanden: Betrag unsicher, Rolle unbestätigt, Preis ohne Beschreibung, Beschreibung ohne Preis,
Rechenkonflikt Menge × Grundpreis. Es fehlen:
- Beschreibung besitzt mehrere verschiedene Verkaufspreise ohne Variantenstruktur,
- dieselbe physische Preisstelle gehört mehreren Angeboten,
- Streich-/UVP-Preis nicht höher als der Verkaufspreis, App-Preis nicht niedriger als der Normalpreis,
- Preis-Objekt-Mengenabgleich je Angebotsbereich,
- Rückwärtsprüfung „freier Preis ↔ freie Nachbarbeschreibung“ als zusammenhängender Befund
  (mit Lösungsvorschlag statt zwei isolierter Befunde).

## 5. Wiederholungen nicht auf Unklares konzentriert

`refine.plans` erzeugt für **jeden** offenen Befund drei OCR-Stufen. `refine.vision_plan` erzeugt
je Seite 2 Abdeckungs- und 4 Objektaufgaben sowie für **jede** Zeile eine Zuordnungsaufgabe, jeweils
für beide Modelle und ggf. eine zweite Runde. Bei 9 Seiten ist das vertretbar. Für einen Wochenlauf
mit allen Seiten (PENNY 46 + REWE 32 + EDEKA 26 = 104 Seiten, mit Lidl/ALDI deutlich mehr) ergibt
das grob 104 × ~30 Aufgaben × 2 Modelle ≈ 6.000 Bildanfragen. Bei ca. 60–120 s je Anfrage auf dem
Orin Nano (Annahme, nicht gemessen) sind das mehrere Tage statt des 24-Stunden-Rahmens.
Bildmodelle müssen daher gezielt auf Widersprüche angesetzt werden.

## 6. Keine Qualitätsmessung

Weder Referenzformat noch Auswertungswerkzeug existieren. „156 Tests bestanden“ sagt nichts über die
Erkennungsquote, und die Paketdokumentation sagt das auch selbst. Für die geforderten Kennzahlen
(Vollständigkeit, Zuordnungsrichtigkeit, Rollen, Varianten, Fehlende, Falsche/Doppelte,
Widersprüche, Korrekturqualität) fehlt die Messgrundlage.

## 7. Kleinere Befunde

- `observations.py` (Wiederverwendung alter 0.4.4-OCR) und `worker.run`/`vision.py`-Teile werden nicht mehr verwendet.
- Viele Pfade/Versionen sind mehrfach hart codiert (`-059`, `0.5.9`, `0.4.6` in `jetson/common.py`).
- Die Codedichte (mehrere Anweisungen je Zeile, sehr lange Zeilen) erschwert Review und Fehlersuche.
- `local_labels` behandelt nur App/UVP/statt/Bonus. „Streichpreis“ ohne Text (durchgestrichene Zahl)
  wird nur über die Höhenregel „kleiner, höherer Betrag unter großem Preis“ erkannt.

## Was in 0.6.0 geändert wurde

Siehe `CHANGELOG.md` und die Messung in `pruefstand/ERGEBNIS.md`.
