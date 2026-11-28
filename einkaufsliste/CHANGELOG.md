# Änderungen

## 0.2.0

* **Wunschliste:** eine zweite To-do-Liste in Home Assistant. Wünsche im Angebot kommen als „Wunsch: Ofenkäse /
  Rougette Lidl 2,49“ auf die Einkaufsliste. Abgehakt = kommt erst beim nächsten Angebot wieder, Angebot vorbei =
  Eintrag verschwindet, von Hand geändert = wird nicht mehr angefasst, kein Doppel zu normalen Einträgen.
  Beschreibung auf der Wunschliste zeigt, wo und bis wann es den Wunsch gibt. Dashboard-Abschnitt und
  Handy-Meldung „Wunsch im Angebot“.
* **Händler im Eintrag** wird zum Filter: „Handschuhe bei Aldi“, „Butter Lidl“.
* Heute gültige Angebote stehen vor kommenden. Ein kommendes Angebot desselben Artikels erscheint zusätzlich,
  wenn es günstiger ist („Rougette Lidl 2,49 · Rougette Aldi 2,29 ab Mo“).
* „M&M's“, „Lay's“: Apostroph und & werden richtig zusammengezogen. Begriff „Ofenkäse“; Camembert und Brie als Käse.
* Fehler behoben: Ein kopierter, doppelt ergänzter Eintrag („… / Kerrygold Penny 1,99 / Meggle Lidl 2,19“) wird
  wieder ganz auf den Ursprung zurückgeführt.
* Vorbereitet für ein eigenes GitHub-Repository: `.gitignore`, Tests in GitHub Actions (Python 3.9/3.11/3.13,
  Jetson-Programm unter 3.8), Release mit ZIP und Startblock bei Versions-Tags. Das Paket liegt jetzt in `dist/`
  dieses Ordners.

## 0.1.0

* Erste Version: Einkaufsliste in Home Assistant um Prospektangebote ergänzen (Wörterbuch, Komposita, Synonyme,
  Rangfolge nach Grundpreis), Sensor und Dashboard, optionaler Jetson-Abgleich, Startblock mit ZIP.
