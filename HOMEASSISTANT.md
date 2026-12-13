# Angebote-Wunschliste für Home Assistant

Wünsche von einer **Wunschliste** (To-do-Liste in Home Assistant) kommen automatisch auf die **Einkaufsliste**, sobald
sie laut Angebotsfinder in einem Prospekt der Woche im Angebot sind:

```
W: M&M's / Peanut Penny 1,99
W: Schokolade / Fin Carré Lidl 0,75 · Lindt Edeka 2,99
W: Tamagotchi / Penny 14,99 (unsicher)
Butter / *Kerrygold Penny 1,66 · Weihbauer Rewe 1,99
```

* **„W:“ davor:** Jeder im Haus sieht, dass der Eintrag von der Wunschliste kam und nicht eilig ist (bis 0.8.3
  „Wunsch:“; vorhandene Einträge werden automatisch umbenannt).
* **„*“ = Bestpreis:** Das Angebot ist für genau diesen Wunsch bzw. Eintrag so günstig wie in keiner früheren Woche
  der Angebotsdatenbank des Pi (`angebote.csv`, seit Beginn der Aufzeichnung). Verglichen wird der Grundpreis je kg
  bzw. l mit App-Preis; haben weder Angebot noch frühere einen Grundpreis, der Preis. Ein früheres Angebot genügt –
  am Anfang heißt „*“ also „günstiger als alles bisher Gesehene“, mit jeder Woche wird die Aussage stärker.
* **Sortiert nach Abteilungen** (ab 0.10.0): Jeder Eintrag bekommt vorn die Nummer seiner Abteilung, zweistellig mit
  Punkt – die Cookidoo-App sortiert „Zusätzliche Einkäufe“ nach Alphabet und Zahlen, so steht die Liste in der
  Reihenfolge des Markts: `01. Kartoffeln …`, `03. Butter / *Kerrygold Penny 1,66`, `08. W: Duplo / Penny 1,99`,
  `11. Toilettenpapier`. Abteilungen: 01 Obst & Gemüse, 02 Brot & Backwaren, 03 Kühlregal, 04 Fleisch, Wurst & Fisch,
  05 Nudeln, Reis & Konserven, 06 Backen & Würzen, 07 Frühstück, 08 Süßes & Knabbereien, 09 Getränke, 10 Tiefkühl,
  11 Drogerie & Haushalt, 12 Sonstiges. Zugeordnet über das Wörterbuch (jeder Begriff hat eine Abteilung), sonst über
  die Suchbegriffe vom Rig der gefundenen Angebote, sonst Sonstiges. Die Reihenfolge lässt sich in den Optionen ändern
  (eine Abteilung je Zeile, der Anfang des Namens genügt). Ausschalten entfernt die Nummern. Mengen wie „10 Eier“
  bleiben Mengen (die Nummer hat immer einen Punkt).
  **To-do-Karte im Dashboard:** Sie zeigt die Liste ohne Einstellung in der Reihenfolge, in der die Einträge
  angelegt wurden. Zum Sortieren in der Karte die Anzeigereihenfolge auf alphabetisch (A–Z) stellen, in YAML
  `display_order: alpha_asc`. Die Cookidoo-App sortiert von selbst.
* **Unbekannte Einträge per KI einordnen** (ab 0.11.0, optional): Kennt weder das Wörterbuch noch das Rig einen
  Eintrag („Badeschaum“, „Blumenerde“), fragt die Integration einmal die gewählte KI-Aufgabe von Home Assistant, in
  welche Abteilung er gehört – noch im selben Abgleich, „Badeschaum“ wird also nach wenigen Sekunden direkt zu
  „11. Badeschaum“. Die Antwort wird dauerhaft gespeichert, jeder Eintrag wird nur einmal gefragt (höchstens zehn je
  Anfrage). An den Anbieter geht nur der Text des Eintrags (ohne Notiz nach dem Komma). Einrichten: Integration
  „Google Generative AI“ (oder eine andere mit KI-Aufgaben) → „KI-Aufgabe hinzufügen“; danach in den Optionen der
  Angebote-Wunschliste unter „KI-Aufgabe für unbekannte Einträge“ die neue Entität `ai_task.…` wählen. Ist die KI nicht
  erreichbar, bleibt der Eintrag bei „12.“ und wird nach einer Stunde erneut versucht – der Abgleich läuft weiter.
* **Nummer von Hand ändern = merken** (ab 0.11.0): Steht etwas in der falschen Abteilung, einfach die Nummer in der
  App ändern („11. Badeschaum“ → „05. Badeschaum“). Die Integration lässt den Eintrag so und nimmt diese Abteilung
  künftig für ihn – auch nächste Woche, vor Wörterbuch und KI. Gilt ebenso für „W:“-Einträge. Stand im Sensor
  „Wünsche im Angebot“, Attribut `abteilungen` (von Hand, per KI, Einträge ohne Abteilung, letzter Fehler).
* **Produktart:** Ein spezieller Wunsch (Marke oder Produkt wie „Kinder Bueno“, „Kerrygold“, „Milka“) passt nicht auf
  ein Angebot, das eine andere Produktart nennt („Kinder Bueno Eis“, „Kerrygold Cheddar“). Wer „Kinder Bueno Eis“
  schreibt, bekommt das Eis. Allgemeine Wünsche („Saft“, „Käse“) umfassen ihre Arten weiter (Apfelsaft, Schafskäse).
* **Allgemein oder speziell:** „Schokolade“ findet passende Schokoladen (auch Vollmilch-, Zartbitterschokolade, keine
  Schokokekse). „M&M's“ oder „Ferrero Rocher“ finden nur genau diesen Artikel. „Handschuhe Aldi“ sucht nur bei Aldi.
  Gesucht wird nur im Artikelnamen, nicht im Kleingedruckten – ungefragt soll nichts Falsches auf die Liste.
* **Kerrygold → Butter, M&M's → Schokolinsen:** Ab Angebotsfinder 0.9.13 vergibt das Rig einmal je Woche zu jedem
  Artikel Einkaufsbegriffe (CSV-Spalte „Suchbegriffe“). Damit findet „Butter“ auch „Kerrygold Original“ (aber nicht
  „Kerrygold Extra“, das ist Streichfett) und „Schokolinsen“ auch „M&M'S Peanut“. Ein spezieller Wunsch wie „M&M's“
  sucht weiterhin nur diesen Artikel. Ohne die Spalte (ältere Tabelle, Rig aus) gilt nur das eingebaute Wörterbuch.
* **Produktwelten:** Süßwaren, Tierfutter, Spirituosen und Körperpflege passen nur, wenn der Wunsch oder Eintrag selbst
  dazugehört. „Eier“ findet keine Schoko-Eier, „Lachs“ kein Katzenfutter mit Lachs, „Kartoffeln“ keine
  Marzipankartoffeln; „Schokoeier“, „Kekse“ (auch Schokokekse) und Marken wie „Milka“ finden ihre Artikel weiter.
* **„(unsicher)“:** Das Angebot stammt aus einer Zeile, die der Angebotsfinder mit „bitte prüfen“ markiert hat
  (nicht bestätigt, nach Messung meist trotzdem richtig).
* **Der Wunsch bleibt auf der Wunschliste.** Auf der Einkaufsliste abhaken = gekauft: Für dieselben Angebote kommt er
  nicht wieder, beim nächsten Angebot (nächste Woche, anderer Händler) schon. Angebot vorbei: Der Eintrag
  verschwindet. Von Hand geändert: Er gehört euch und wird nicht mehr angefasst. Steht der Artikel schon normal auf der
  Einkaufsliste, kommt kein zweiter Eintrag. Wunsch auf der Wunschliste abhaken oder löschen = nicht mehr gewünscht.
* **Normale Einträge der Einkaufsliste** (ab 0.3.0) bekommen das Angebot angehängt: „Butter“ wird zu
  „Butter / Kerrygold Penny 2,22“, „Mais, Dosen“ zu „Mais, Dosen / Gemüsemais Aldi 1,49“. Text nach einem Komma ist
  eine Notiz und keine Suchbedingung („Kartoffeln, kleines Netz“ sucht Kartoffeln). Ist das Angebot vorbei, steht
  wieder nur „Butter“ da. Von Hand geändert: Der neue Text gilt als Eintrag (steht unser Zusatz noch dahinter, wird er
  erkannt). Ohne Angebot bleibt der Eintrag, wie er ist. Abschaltbar in den Optionen.
* **Rezeptzutaten aus Cookidoo** (ab 0.4.0, optional): Die Zutatenliste der Rezepte kann Home Assistant nur abhaken,
  nicht umbenennen. Ist eine Zutat im Angebot, holt die Integration sie deshalb in „Zusätzliche Einkäufe“ hoch –
  „Butter, 250 g / Kerrygold Penny 2,22“ – und hakt sie in der Zutatenliste ab, damit sie nicht doppelt dasteht (in der
  Cookidoo-App erscheint sie unter dem Rezept als vorhanden). Danach ist es ein normaler Eintrag: Angebot vorbei ->
  „Butter, 250 g“, er bleibt in „Zusätzliche Einkäufe“. Wird die Kopie gelöscht statt abgehakt, kommt die Zutat
  zurück ins Rezept; hakt jemand die Zutat in der App wieder auf, verschwindet die unveränderte Kopie. In beiden
  Fällen wird diese Zutat nicht noch einmal hochgeholt. Wird ein Rezept von der Einkaufsliste genommen, bleiben schon
  hochgeholte Zutaten in „Zusätzliche Einkäufe“ stehen. Einschalten: in den Optionen die Cookidoo-Zutatenliste wählen.
* **Wann:** alle 15 Minuten (einstellbar) und **wenige Sekunden nach jeder Änderung** an Wunsch- oder Einkaufsliste
  (neuer oder gelöschter Eintrag). „Jetzt abgleichen“ (Aktion `angebote_wunschliste.abgleichen`) gleicht sofort ab.
  Die Angebote selbst ändern sich einmal je Woche (Wochenlauf des Angebotsfinders, sonntags).
* **Ohne Angebotstabelle passiert nichts:** Ist der Pi nicht erreichbar, bleibt die Einkaufsliste, wie sie ist.

## Steckdose des Rigs (ab 0.8.0, Angebotsfinder ab 0.9.16)

*Angebote-Wunschliste → Konfigurieren → „Steckdose des Rigs“* (z. B. `switch.eve_energy_20ebo8301_2`). Home Assistant
fragt den Pi jede Minute (`…/rig-strom.json`) und schaltet die Steckdose **ein**, wenn der Wochenlauf das Rig braucht,
und **aus**, wenn der Pi es sicher heruntergefahren hat. Ausgeschaltet wird nur, was Home Assistant selbst
eingeschaltet hat; meldet der Pi kein sicheres Aus, bleibt der Strom an. Sensor `sensor.angebote_wunschliste_rig`:
Stand (wird eingeschaltet, läuft, fährt herunter, aus, Fehler) mit Text. Einrichtung auf Rig und Pi (BIOS, SSH-Schlüssel,
sudoers-Regel): README des Angebotsfinders, Abschnitt „Steckdose des Rigs“.

**Stromzyklus** (ab 0.11.1, Angebotsfinder ab 0.9.20): Kommt das Rig nach dem Einschalten nicht hoch – etwa weil die
Steckdose schon an war, das Rig aber aus (das BIOS startet es nur, wenn der Strom wiederkommt) –, bittet der Pi nach
10 Minuten um einen Stromzyklus: Home Assistant schaltet die Steckdose aus, lässt sie 10 Minuten aus und schaltet sie
wieder ein (dann „von uns“, also nach der Arbeit auch wieder aus). Der Pi bittet nur darum, wenn das Rig weder auf
Ollama noch auf SSH antwortet, und höchstens zweimal je Woche.

## Rezeptvorschläge aus Cookidoo (ab 0.5.0)

Rezepte aus eurer **Merkliste** und euren Cookidoo-Listen werden jede Woche nach den Angeboten bewertet: Je Rezept
steht, **wie viele Zutaten im Angebot sind**, was diese Angebote **an der Kasse** kosten (ganze Packungen, so viele
wie das Rezept braucht; App-Preis, wenn günstiger), was davon **anteilig aufs Rezept** entfällt (Rezeptmenge ×
Grundpreis; steht die Menge nicht in g, kg, ml oder l, zählt die Packung und es heißt „ca.“), was das **ganze
Gericht** ungefähr kostet und **pro Portion** (Zutaten ohne Angebot zum üblichen Prospektpreis der letzten Wochen aus
der Preisliste des Angebotsfinders, ab 0.9.15; fehlt ein Preis, steht die Zutat unter „ohne Preis“), wie viel ihr gegenüber
dem Streichpreis **spart** und welche Zutaten **nicht im Angebot** sind. Oben steht das Rezept, mit dem ihr am
meisten Angebote nutzt. Was ihr immer im Haus habt, tragt ihr unter **„Vorrat“** ein (Standard: Wasser, Salz, Pfeffer,
Eiswürfel); „Öl“ gilt dabei auch für Olivenöl.

Die Gesamtkosten sind eine **Schätzung**: Für Zutaten ohne Angebot gibt es keinen Ladenpreis, nur die Prospekte der
letzten Wochen (`preisliste.csv` auf dem Pi: je Begriff der typische Angebots-Grundpreis, nur aus Artikeln, die genau
das sind – „Hähnchen-Gyros mit Zwiebeln“ zählt nicht für Zwiebeln). Wenige Wochen Daten = wenige Preise; die Liste
wird mit jedem Wochenlauf vollständiger. Gewürze, Vanille usw. stehen oft unter „ohne Preis“.

**Einrichten:** Die Cookidoo-Integration von Home Assistant muss eingerichtet sein (sie liefert die Anmeldung, es gibt
keine zweite). Dann *Angebote-Wunschliste → Konfigurieren → „Cookidoo-Listen für Rezeptvorschläge“* und die Listen
ankreuzen: die **Merkliste**, eigene Listen und gespeicherte Kollektionen. Die Merkliste liest die Integration über
dieselbe Adresse wie die Cookidoo-Web-App (die Cookidoo-Bibliothek von Home Assistant kennt sie nicht); ändert
Cookidoo diese Adresse, steht der Fehler im Sensor und die gespeicherten Rezepte bleiben. Beim ersten Mal werden alle
Rezepte einzeln geladen (Merkliste mit 247 Rezepten: einige Minuten, im Hintergrund); danach nur neue. Selbst
erstellte Rezepte („Meine Kreationen“) werden nicht gelesen.

Danach gibt es:

* Sensor `sensor.angebote_wunschliste_rezeptvorschlage` (Anzahl Rezepte mit Zutaten im Angebot; Attribut `rezepte`:
  die besten 10 mit allen Angaben, darunter `gesamt` und `pro_portion`). Listen werden höchstens alle 6 Stunden neu gelesen, neue Rezepte dann nachgeladen.
* Auswahl `select.angebote_wunschliste_rezept_wahlen` und Knopf `button.angebote_wunschliste_rezept_auf_die_einkaufsliste`:
  Rezept wählen, Knopf drücken – die Zutaten kommen auf die Cookidoo-Einkaufsliste. Ist die Zutatenliste eingerichtet
  (siehe oben), holt die Integration die Zutaten im Angebot danach mit Preis in „Zusätzliche Einkäufe“.
* Aktion `angebote_wunschliste.rezept_einkaufen` mit `rezept_id` (für Automationen).

**Dashboard-Karte** (*Dashboard bearbeiten → Karte hinzufügen → Manuell*, alles einfügen): oben die Übersicht als
Tabelle (Angebote, an der Kasse, Gesamtkosten, pro Portion), darunter zum Aufklappen die fünf besten Rezepte mit jeder
Zutat, darunter Auswahl und Knopf „Rezept auf die Einkaufsliste“.

```yaml
type: vertical-stack
cards:
  - type: markdown
    title: Rezeptideen der Woche
    content: |
      {%- set s = 'sensor.angebote_wunschliste_rezeptvorschlage' -%}
      {%- set rs = state_attr(s, 'rezepte') or [] -%}
      {%- if state_attr(s, 'rezepte_werden_geladen') %}
      <ha-alert alert-type="info">Rezepte werden aus Cookidoo geladen …</ha-alert>
      {%- endif %}
      {%- if state_attr(s, 'fehler') %}
      <ha-alert alert-type="warning">{{ state_attr(s, 'fehler') }}</ha-alert>
      {%- endif %}
      {%- if rs %}

      | | Rezept | Angebote | Kasse | gesamt | Portion |
      |:-:|:--|:-:|--:|--:|--:|
      {%- for r in rs %}
      | {{ loop.index }} | [{{ r.name }}]({{ r.link }}) | {{ r.im_angebot }}/{{ r.zutaten }} | {{ r.summe }} € | {{ '' if r.gesamt_vollstaendig else 'ca. ' }}{{ r.gesamt }} € | {{ (r.pro_portion ~ ' €') if r.pro_portion else '–' }} |
      {%- endfor %}

      <small>Kasse: Angebote dieser Woche, ganze Packungen. gesamt: fürs Rezept anteilig, Zutaten ohne Angebot zum
      üblichen Prospektpreis; „ca.“, wenn Mengen oder Preise fehlen.</small>
      {%- for r in rs[:5] %}

      <details><summary><b>{{ r.name }}</b> · {{ r.im_angebot }} von {{ r.zutaten }} im Angebot{% if r.ersparnis %} · {{ r.ersparnis }} € gespart{% endif %}{% if r.zeit %} · {{ r.zeit }} min{% endif %}</summary>

      {% for a in r.angebote -%}
      - **{{ a.zutat }}** {{ a.menge }}: {{ a.text }}{% if a.anteilig %} (fürs Rezept {{ a.anteilig }} €){% endif %}
      {% endfor -%}
      {% for p in r.richtpreise -%}
      - {{ p.zutat }} {{ p.menge }}: ca. {{ p.preis }} € ({{ p.quelle }})
      {% endfor -%}
      {% if r.ohne_preis %}- ohne Preis: {{ r.ohne_preis | join(', ') }}{% endif %}

      </details>
      {%- endfor %}
      {%- else %}
      Keine Rezepte mit Zutaten im Angebot.
      {%- endif %}
  - type: entities
    entities:
      - entity: select.angebote_wunschliste_rezept_wahlen
        name: Rezept
      - entity: button.angebote_wunschliste_rezept_auf_die_einkaufsliste
        name: Auf die Einkaufsliste
```

## Voraussetzungen

1. **Angebotsfinder ab 0.9.11 auf dem Pi** (ab 0.9.13 mit Suchbegriffen vom Rig). Ab dieser Version behält die Fortschrittsseite ihre Adresse, auch nach
   einem Neustart oder einem neuen Paket. Die Angebotstabelle liegt dort unter `…/angebotstabelle.csv`
   (Link „Als CSV herunterladen“ auf der Seite „Angebotstabelle der Woche“).
2. **Eine Wunschliste:** *Einstellungen → Geräte & Dienste → Integration hinzufügen → „Lokale To-do-Liste“*, Name
   „Wunschliste“.
3. **Die Einkaufsliste:** Bei **Cookidoo** die Liste **„Zusätzliche Einkäufe“** wählen. Die Zutatenliste von Cookidoo
   nimmt keine neuen Einträge an und lässt sich nicht umbenennen (Home Assistant kann dort nur abhaken); Zutaten aus
   Rezepten werden deshalb nicht ergänzt.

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
| Vorsatz | `W: ` |
| Einkaufsliste mit Angeboten ergänzen | an |
| Cookidoo-Zutatenliste (optional) | Cookidoo „Zutatenliste“ (Rezeptzutaten im Angebot hochholen) |
| Angebote je Wunsch | 2 (gilt auch für normale Einträge; 1 = nur das günstigste) |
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
