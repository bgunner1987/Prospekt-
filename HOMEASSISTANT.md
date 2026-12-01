# Angebote-Wunschliste für Home Assistant

Wünsche von einer **Wunschliste** (To-do-Liste in Home Assistant) kommen automatisch auf die **Einkaufsliste**, sobald
sie laut Angebotsfinder in einem Prospekt der Woche im Angebot sind:

```
Wunsch: M&M's / Peanut Penny 1,99
Wunsch: Schokolade / Fin Carré Lidl 0,75 · Lindt Edeka 2,99
Wunsch: Tamagotchi / Original-Tamagotchi Penny 14,99 (unsicher)
```

* **„Wunsch:“ davor:** Jeder im Haus sieht, dass der Eintrag automatisch kam und nicht eilig ist.
* **Allgemein oder speziell:** „Schokolade“ findet passende Schokoladen (auch Vollmilch-, Zartbitterschokolade, keine
  Schokokekse). „M&M's“ oder „Ferrero Rocher“ finden nur genau diesen Artikel. „Handschuhe Aldi“ sucht nur bei Aldi.
  Gesucht wird nur im Artikelnamen, nicht im Kleingedruckten – ungefragt soll nichts Falsches auf die Liste.
* **Kerrygold → Butter, M&M's → Schokolinsen:** Ab Angebotsfinder 0.9.13 vergibt das Rig einmal je Woche zu jedem
  Artikel Einkaufsbegriffe (CSV-Spalte „Suchbegriffe“). Damit findet „Butter“ auch „Kerrygold Original“ (aber nicht
  „Kerrygold Extra“, das ist Streichfett) und „Schokolinsen“ auch „M&M'S Peanut“. Ein spezieller Wunsch wie „M&M's“
  sucht weiterhin nur diesen Artikel. Ohne die Spalte (ältere Tabelle, Rig aus) gilt nur das eingebaute Wörterbuch.
* **„(unsicher)“:** Das Angebot stammt aus einer Zeile, die der Angebotsfinder mit „bitte prüfen“ markiert hat
  (nicht bestätigt, nach Messung meist trotzdem richtig).
* **Der Wunsch bleibt auf der Wunschliste.** Auf der Einkaufsliste abhaken = gekauft: Für dieselben Angebote kommt er
  nicht wieder, beim nächsten Angebot (nächste Woche, anderer Händler) schon. Angebot vorbei: Der Eintrag
  verschwindet. Von Hand geändert: Er gehört euch und wird nicht mehr angefasst. Steht der Artikel schon normal auf der
  Einkaufsliste, kommt kein zweiter Eintrag. Wunsch auf der Wunschliste abhaken oder löschen = nicht mehr gewünscht.
* **Ohne Angebotstabelle passiert nichts:** Ist der Pi nicht erreichbar, bleibt die Einkaufsliste, wie sie ist.

## Voraussetzungen

1. **Angebotsfinder ab 0.9.11 auf dem Pi** (ab 0.9.13 mit Suchbegriffen vom Rig). Ab dieser Version behält die Fortschrittsseite ihre Adresse, auch nach
   einem Neustart oder einem neuen Paket. Die Angebotstabelle liegt dort unter `…/angebotstabelle.csv`
   (Link „Als CSV herunterladen“ auf der Seite „Angebotstabelle der Woche“).
2. **Eine Wunschliste:** *Einstellungen → Geräte & Dienste → Integration hinzufügen → „Lokale To-do-Liste“*, Name
   „Wunschliste“.
3. **Die Einkaufsliste:** Bei **Cookidoo** die Liste **„Zusätzliche Einkäufe“** wählen. Die Zutatenliste von Cookidoo
   nimmt keine neuen Einträge an (Home Assistant kann dort nur abhaken).

## Installation

**Mit HACS** (Repository muss öffentlich sein, HACS installiert nicht aus privaten Repositories):
*HACS → ⋮ → Benutzerdefinierte Repositories →* Adresse des Repositorys, Typ *Integration* → „Angebote-Wunschliste“
installieren → Home Assistant neu starten.

**Ohne HACS:** den Ordner `custom_components/angebote_wunschliste` nach `/config/custom_components/` kopieren (z. B. mit
dem Add-on *File editor* oder *Samba*) und Home Assistant neu starten.

## Einrichten

*Einstellungen → Geräte & Dienste → Integration hinzufügen → „Angebote-Wunschliste“*:

| Feld | Beispiel |
|---|---|
| Adresse der Angebotstabelle | `http://192.168.178.120:45745/…/angebotstabelle.csv` |
| Wunschliste | `todo.wunschliste` |
| Einkaufsliste | Cookidoo „Zusätzliche Einkäufe“ |
| Vorsatz | `Wunsch: ` |
| Angebote je Wunsch | 2 |
| Abgleich alle … Minuten | 15 |

Danach gibt es den Sensor `sensor.angebote_wunschliste_wunsche_im_angebot` (Anzahl der Wünsche im Angebot; Attribute:
welche Wünsche mit welchen Angeboten, welche ohne Angebot) und die Aktion `angebote_wunschliste.abgleichen` für einen
sofortigen Abgleich. Alles läuft lokal; es wird nur die Tabelle vom Pi gelesen.

## Geprüft

* Abgleich mit der echten Angebotstabelle vom 30.11.2026 (140 Artikel).
* Integration gegen echtes Home Assistant 2026.2 (`pytest tests_ha`): zwei lokale To-do-Listen, Tabelle per HTTP –
  hinzufügen, „(unsicher)“, spezielle und allgemeine Wünsche, abhaken, Angebot vorbei, Pi nicht erreichbar,
  Einrichtungsfehler.
* **Nicht geprüft:** Cookidoo selbst (die Liste „Zusätzliche Einkäufe“ sollte Einträge anlegen, umbenennen und löschen
  können; bitte beim ersten Lauf ansehen).
