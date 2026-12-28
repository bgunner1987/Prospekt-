# Angebote-Wunschliste für Home Assistant

Wünsche von einer **Wunschliste** (To-do-Liste in Home Assistant) kommen automatisch auf die **Einkaufsliste**, sobald
sie laut Angebotsfinder in einem Prospekt der Woche im Angebot sind:

```
W: M&M's / Peanut Penny 1,99
W: Schokolade / Fin Carré Lidl 0,75 · Lindt Edeka 2,99
W: Tamagotchi / Penny 14,99 (unsicher)
Butter / *Kerrygold Penny 1,66 · Weihbauer Rewe 1,99
```

Der Angebotsfinder ist das Programm aus diesem Repository: Es läuft auf einem Rechner im Heimnetz (z. B. Raspberry Pi),
liest jede Woche die Prospekte und stellt die Angebote als Tabelle bereit ([README.md](README.md)). Die Integration holt
diese Tabelle und arbeitet mit To-do-Listen, die Home Assistant schon kennt – etwa „Lokale To-do-Liste“ oder Cookidoo.

## Wofür man es nutzt

* **Nichts verpassen:** Wünsche ohne Eile („Kinder Bueno“, „Raclette-Käse“) stehen auf der Wunschliste und erscheinen auf
  der Einkaufsliste erst, wenn sie im Angebot sind.
* **Günstig einkaufen:** Neben jedem normalen Eintrag steht, wo er diese Woche im Angebot ist.
* **Einkauf nach Märkten planen:** Märkte ankreuzen, die man anfährt; die Liste ist nach Markt und Abteilung geordnet.
* **Kochen, was günstig ist:** Rezepte aus Cookidoo nach den Angeboten der Woche.

## Was die Integration im Einzelnen macht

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
* **Nur wo das Produkt steht** (ab 0.13.1): Ein Wort zählt nicht, wenn es im Angebot nur eine Zutat, eine Marke oder
  einen Geschmack nennt. „Milch“ findet keinen „Schnittkäse aus Heumilch“, keinen „HEMME MILCH Fruchtjoghurt“ und
  keine „Milka Weihnachtsmann Alpenmilch“, wohl aber „Landliebe Landmilch“ oder „Weihenstephan Milch“. „Rucola“
  findet keine „Frischkäsezubereitung mit Rucola“. Unterarten wie „Rucola“ oder „Spaghetti“ übernehmen den
  Oberbegriff vom Rig nicht mehr: „Rucola“ findet keinen Feinkostsalat, nur weil das Rig ihn als „Salat“ eingeordnet
  hat. „Salat“ findet ihn weiter. Die Zutat endet am nächsten Komma bzw. „oder“, also bleibt „Trollinger mit
  Lemberger, Rotwein“ ein Wein und „AXE 3 in 1 Duschgel“ ein Duschgel.
* **Keine Zutaten, Füllungen und Gerichte, und das Rig prüft mit** (ab 0.14.1): „Rinderhackfleisch“ findet keine
  „Börekstangen, gefüllt mit Rinderhackfleisch“ und kein gemischtes Hack, „Knoblauch“ keine Soße mit Sorte Knoblauch.
  Hat das Rig Suchbegriffe vergeben, muss bei bekannten Begriffen einer davon das Gesuchte nennen: „Paprika“ findet
  keine „Chio Tortillas Paprika“ (Suchbegriff Tortillas). Für Marken und unbekannte Wünsche gilt das nicht.
* **Tippfehler** in langen Wörtern („Back-Cammenbert“) stören nicht (ab 0.14.1).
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
* **Wann:** alle 15 Minuten und **wenige Sekunden nach jeder Änderung** an Wunsch- oder Einkaufsliste
  (neuer oder gelöschter Eintrag). „Jetzt abgleichen“ (Aktion `angebote_wunschliste.abgleichen`) gleicht sofort ab.
  Die Angebote selbst ändern sich einmal je Woche (Wochenlauf des Angebotsfinders, sonntags).
* **Ohne Angebotstabelle passiert nichts:** Ist der Pi nicht erreichbar, bleibt die Einkaufsliste, wie sie ist.

## Einkauf nach Märkten (ab 0.13.0)

Die Option „Einkauf nach Märkten“ ist ab Werk an. Jeder Eintrag kommt dann in den günstigsten der gewählten Märkte: vorn
eine dreistellige Nummer (erste Ziffer Markt, dahinter die Abteilung), darüber eine Überschrift je Markt, ganz oben
„egal wo“ für alles ohne Angebot:

```
000 —— EGAL WO ——
001. Kartoffeln
500 —— PENNY ——
503. Butter › Kerrygold
```

* **Märkte wählen:** Schalter `switch.angebote_wunschliste_markt_aldi`, `…_edeka`, `…_rewe`, `…_lidl`, `…_penny`,
  `…_netto`, `…_kaufland` und `…_andere_markte`. Zwei Minuten nach dem letzten Umschalten wird die Liste neu sortiert.
* **Gleich teuer:** Es gilt der erste Markt, die anderen stehen in Klammern.
* **Neue Prospekte ausgewertet** (sonntags): Alle Märkte sind wieder an.
* Der Sensor `sensor.angebote_wunschliste_einkauf_nach_markten` zeigt die Märkte, nach denen die Liste gerade sortiert
  ist; Attribute: gewählte Märkte, `wartet_bis`, Angebotswoche.
* Ausschalten stellt die Anzeige mit Händler und Preis hinter dem Eintrag wieder her.

## Steckdose des Rigs (ab 0.8.0, Angebotsfinder ab 0.9.16)

*Angebote-Wunschliste → Konfigurieren → „Steckdose des Rigs“* (z. B. `switch.steckdose_rig`). Home Assistant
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

## Beispiele für Automationen

**Nachricht, sobald Wünsche im Angebot sind** (`notify.handy` durch das eigene Ziel ersetzen):

```yaml
alias: Wünsche im Angebot
triggers:
  - trigger: numeric_state
    entity_id: sensor.angebote_wunschliste_wunsche_im_angebot
    above: 0
actions:
  - action: notify.send_message
    target:
      entity_id: notify.handy
    data:
      message: >-
        Im Angebot: {{ state_attr('sensor.angebote_wunschliste_wunsche_im_angebot', 'im_angebot')
        | map(attribute='wunsch') | join(', ') }}
```

**Vor dem Einkauf frisch abgleichen**, z. B. beim Verlassen des Hauses:

```yaml
alias: Einkaufsliste vor dem Einkauf abgleichen
triggers:
  - trigger: state
    entity_id: input_boolean.einkaufen
    to: "on"
actions:
  - action: angebote_wunschliste.abgleichen
```

## Voraussetzungen

Home Assistant ab 2026.12.

1. **Angebotsfinder ab 0.9.11 auf dem Pi** (ab 0.9.13 mit Suchbegriffen vom Rig). Ab dieser Version behält die Fortschrittsseite ihre Adresse, auch nach
   einem Neustart oder einem neuen Paket. Die Angebotstabelle liegt dort unter `…/angebotstabelle.csv`
   (Link „Als CSV herunterladen“ auf der Seite „Angebotstabelle der Woche“).
2. **Eine Wunschliste:** *Einstellungen → Geräte & Dienste → Integration hinzufügen → „Lokale To-do-Liste“*, Name
   „Wunschliste“.
3. **Die Einkaufsliste:** Bei **Cookidoo** die Liste **„Zusätzliche Einkäufe“** wählen. Die Zutatenliste von Cookidoo
   nimmt keine neuen Einträge an und lässt sich nicht umbenennen (Home Assistant kann dort nur abhaken); Zutaten aus
   Rezepten werden deshalb nicht ergänzt.

<!-- ha-marketplace:exclude-start -->
## Installation

**Mit HACS** (Repository muss öffentlich sein, HACS installiert nicht aus privaten Repositories):
*HACS → ⋮ → Benutzerdefinierte Repositories →* Adresse des Repositorys, Typ *Integration* → „Angebote-Wunschliste“
installieren → Home Assistant neu starten.

**Ohne HACS:** den Ordner `custom_components/angebote_wunschliste` nach `/config/custom_components/` kopieren (z. B. mit
dem Add-on *File editor* oder *Samba*) und Home Assistant neu starten.
<!-- ha-marketplace:exclude-end -->

## Einrichten

*Einstellungen → Geräte & Dienste → Integration hinzufügen → „Angebote-Wunschliste“*. Beim Speichern holt die
Integration die Angebotstabelle einmal und prüft, ob sie lesbar ist (sonst Fehlermeldung im Formular).

**Verbindung** (später über *⋮ → Neu konfigurieren* änderbar; Optionen und alles Gelernte bleiben):

| Feld | Bedeutung | Beispiel |
|---|---|---|
| Adresse der Angebotstabelle (Pi) | Link „angebotstabelle.csv“ von der Fortschrittsseite des Angebotsfinders | `http://raspberrypi.local:45745/…/angebotstabelle.csv` |
| Wunschliste | To-do-Liste mit euren Wünschen; die Wünsche bleiben dort stehen | `todo.wunschliste` |
| Einkaufsliste | Liste, auf die „W: …“ geschrieben wird; bei Cookidoo „Zusätzliche Einkäufe“ | `todo.cookidoo_zusatzliche_einkaufe` |

**Optionen** (beim Einrichten mit abgefragt, später unter *Konfigurieren*):

| Option | Bedeutung | Standard |
|---|---|---|
| Vorsatz vor Wünschen | Text vor Wünschen auf der Einkaufsliste | `W: ` |
| Einkaufsliste mit Angeboten ergänzen | normale Einträge bekommen das Angebot angehängt („Butter / Kerrygold Penny 2,22“) | an |
| Nach Abteilungen sortieren | Nummer der Abteilung vor jedem Eintrag („03. Butter“) | an |
| Einkauf nach Märkten | Einträge unter dem günstigsten gewählten Markt, siehe oben | an |
| Reihenfolge der Abteilungen | eine je Zeile, Anfang des Namens genügt | Obst & Gemüse … Sonstiges |
| KI-Aufgabe für unbekannte Einträge | `ai_task.…`, ordnet unbekannte Einträge einer Abteilung zu | leer (aus) |
| Cookidoo-Zutatenliste | Rezeptzutaten im Angebot in die Einkaufsliste holen | leer (aus) |
| Steckdose des Rigs | schaltbare Steckdose, siehe unten | leer (aus) |
| Angebote je Wunsch | 1–5; gilt auch für normale Einträge | 2 |
| Cookidoo-Listen für Rezeptvorschläge | nur sichtbar mit Cookidoo-Integration | leer (aus) |
| Vorrat | Zutaten, die bei Rezeptvorschlägen nicht mitzählen | Wasser, Salz, Pfeffer, Eiswürfel |

Das Feld „Abgleich alle … Minuten“ gibt es seit 0.14.0 nicht mehr; es gelten 15 Minuten. Wer früher einen anderen Wert
eingestellt hat, behält ihn. Für andere Zeiten die Aktion `abgleichen` in einer Automation verwenden.

Wird über *Neu konfigurieren* eine andere **Einkaufsliste** gewählt, bleibt auf der alten stehen, was schon dort steht.

## Entitäten

Danach gibt es das Gerät „Angebote-Wunschliste“ mit dem Sensor `sensor.angebote_wunschliste_wunsche_im_angebot`
(Anzahl der Wünsche im Angebot; Attribute: welche Wünsche mit welchen Angeboten, welche ohne Angebot, Abteilungen,
Fehler beim Schreiben) und, je nach Optionen, `sensor.angebote_wunschliste_rezeptvorschlage`,
`sensor.angebote_wunschliste_rig`, `select.angebote_wunschliste_rezept_wahlen` und
`button.angebote_wunschliste_rezept_auf_die_einkaufsliste`. Mit „Einkauf nach Märkten“ kommen die Schalter der Märkte und
`sensor.angebote_wunschliste_einkauf_nach_markten` dazu. Die Entitäts-IDs gelten für Home Assistant auf Deutsch; in
anderen Sprachen werden sie beim ersten Anlegen aus dem englischen Namen gebildet. Bestehende IDs bleiben.

Alles läuft lokal; gelesen wird nur die Tabelle vom Pi (und, wenn gewählt, Cookidoo und die KI-Aufgabe).

**Unterstützt** werden der Angebotsfinder ab 0.9.11 und jede To-do-Liste in Home Assistant, die Einträge anlegen,
umbenennen, abhaken und löschen kann, dazu eine schaltbare Steckdose (`switch`), eine KI-Aufgabe (`ai_task`) und die
Cookidoo-Integration.

## Woher die Daten kommen und wie oft

| Was | Woher | Wann |
|---|---|---|
| Angebotstabelle, Preisliste | Pi, im Heimnetz | alle 15 Minuten und wenige Sekunden nach einer Änderung an den Listen |
| Angebotsdatenbank (für „*“) | Pi | höchstens alle 6 Stunden |
| Stand des Rigs | Pi | jede Minute, nur mit gewählter Steckdose |
| Wunsch-, Einkaufs- und Zutatenliste | Home Assistant | bei jedem Abgleich |
| Rezepte | Cookidoo-Integration | Listen höchstens alle 6 Stunden, Rezepte einmal |

Ist der Pi nicht erreichbar, sind die Sensoren „nicht verfügbar“ (die Märkte bleiben wählbar) und die Einkaufsliste
bleibt, wie sie ist. Das Protokoll nennt den Ausfall einmal und die Rückkehr einmal.

## Aktionen

**`angebote_wunschliste.abgleichen`** – Jetzt abgleichen: Wunsch- und Einkaufsliste sofort mit den Angeboten
abgleichen, ohne auf die nächsten 15 Minuten zu warten. Keine Felder. Scheitert der Abgleich (Pi nicht erreichbar, Tabelle
unlesbar, Liste nicht verfügbar), meldet die Aktion den Grund.

**`angebote_wunschliste.rezept_einkaufen`** – Rezept auf die Einkaufsliste: setzt die Zutaten eines Cookidoo-Rezepts
auf die Cookidoo-Einkaufsliste; Zutaten im Angebot holt die Integration danach mit Preis hoch.

| Feld | Bedeutung | Pflicht |
|---|---|---|
| `rezept_id` | ID aus dem Sensor „Rezeptvorschläge“, z. B. `r123456` | ja |

Ohne geladene Cookidoo-Integration oder mit leerer ID meldet die Aktion einen Eingabefehler.

## Start, Fehler und Protokoll (ab 0.12.0)

* **Der Start wird nicht aufgehalten.** Beim Einrichten prüft die Integration nur, ob die Angebotstabelle erreichbar
  und lesbar ist (höchstens 10 Sekunden). Ist der Pi aus, versucht Home Assistant das Einrichten später selbst erneut.
  Der erste Abgleich (Listen lesen und schreiben, Cookidoo, KI-Aufgabe) läuft erst, wenn Home Assistant gestartet ist.
* **Listen, die erst später bereit sind** (Cookidoo meldet sich nach dem Start erst an): Der Abgleich wartet still
  bis zu 10 Minuten und gleicht ab, sobald die Liste erscheint. Fehlt sie länger, ist der Sensor „nicht verfügbar“ und
  im Protokoll steht einmal, welche Liste fehlt.
* **Lange Einträge werden gekürzt:** Ein Eintrag hat höchstens 100 Zeichen. Passt das Angebot nicht ganz, fällt zuerst
  der Kurzname weg (der Wunsch steht ja vorn), dann der App-Preis, dann „(unsicher)“:
  `03. W: LANDLIEBE Haltbare Milch 3,5 % / *Kaufland 0,99 (App 0,88) ab Mo (unsicher)`. Ein Eintrag mit 102 Zeichen
  ließ sich bei Cookidoo nicht speichern (27 Fehlschläge im Protokoll, 1.–13.12.); ob es an der Länge oder am „%“ lag,
  verrät Home Assistant nicht, und eine Grenze von Cookidoo ist nicht dokumentiert.
* **Lehnt die Liste einen Text trotzdem ab** (Cookidoo antwortet mit HTTP 4xx), schreibt die Integration einmal eine
  einfache Fassung – bei „W:“-Einträgen Wunsch, Händler und Preis ohne Sonderzeichen
  (`03. W: LANDLIEBE Haltbare Milch 3,5 Prozent / Kaufland 0,99`), bei euren eigenen Einträgen den Eintrag ohne
  Angebot – und merkt sich das für diesen Text. Im Protokoll steht der eigentliche Grund, z. B.
  `CookidooRequestException: … ← ClientResponseError: 400, message='Bad Request'`.
* **Abgelaufene Cookidoo-Anmeldung:** wird erneuert, der Eintrag gleich noch einmal geschrieben (bis 0.13.2 schlug das
  Erneuern mit der aktuellen Cookidoo-Bibliothek immer fehl).
* **Andere Fehler** (Cookidoo nicht erreichbar, Serverfehler): Der Eintrag wird nicht bei jedem Abgleich neu versucht,
  sondern nach 15 Minuten, dann 30, 60 … bis höchstens 6 Stunden. Ins Protokoll kommt der erste Fehlschlag mit Grund
  (Warnung), Wiederholungen nur als Debug, der Erfolg danach als Info. Im Sensor steht `fehler` mit „pausiert bis …“.
* **Scheitert das Entfernen** eines eigenen Eintrags, bleibt er als eigener gemerkt und wird beim nächsten Abgleich
  erneut entfernt (bis 0.11 blieb er dann für immer stehen).
* **Rechnet neben Home Assistant** (ab 0.13.2): Abgleich und Rezeptvorschläge rechnen in einem eigenen, kurzen
  Python-Prozess (`rechenkern.py`) mit niedriger Priorität, nicht mehr im Prozess von Home Assistant. Gemessen am
  23.12.: Bis 0.13.1 hing Home Assistant bei jedem Abgleich (alle 15 Minuten) 30 bis 45 Sekunden, weil die
  Rezeptvorschläge rund 250 Rezepte gegen alle Angebote prüfen und Python in dieser Zeit den Rest von Home Assistant
  kaum rechnen ließ (Automationen verspätet, Ping-Sensoren mit Ausfällen). Sind Angebotstabelle, Listen, Rezepte und
  Einstellungen dieselben wie beim letzten Abgleich, gilt das gespeicherte Ergebnis, ohne neu zu rechnen. Die
  Textaufbereitung ist zwischengespeichert (Rezeptvorschläge mit der Tabelle vom 22.12.: 6–7 statt 24 Sekunden). Die
  Angebotsdatenbank des Pi liegt dafür samt Suchergebnissen im temporären Ordner von Home Assistant
  (`/tmp/angebote_wunschliste_<id>`). Startet der eigene Prozess nicht, rechnet die Integration eine Stunde lang wie
  bisher und schreibt eine Warnung ins Protokoll. Das Ergebnis ist in beiden Fällen dasselbe.

## Problembehebung

| Was man sieht | Ursache und Abhilfe |
|---|---|
| „Angebotstabelle nicht erreichbar“ beim Einrichten | Pi aus, Angebotsfinder nicht gestartet oder Adresse falsch. Link „angebotstabelle.csv“ auf der Fortschrittsseite neu kopieren. |
| „Unter der Adresse liegt keine lesbare Angebotstabelle“ | Die Adresse führt auf die Fortschrittsseite statt auf die CSV-Datei, oder die Datei ist leer. |
| Adresse hat sich geändert | *⋮ → Neu konfigurieren*, neue Adresse eintragen. |
| Reparaturhinweis „… gibt es nicht mehr“ | Eine gewählte Liste, KI-Aufgabe oder Steckdose fehlt seit mindestens 10 Minuten. Andere wählen; der Hinweis verschwindet von selbst. |
| Eintrag bekommt kein Angebot | Attribut `ohne_angebot` ansehen. Gesucht wird nur im Artikelnamen; ein allgemeineres Wort findet mehr. |
| Eintrag wird nicht geschrieben | Attribut `fehler` des Sensors „Wünsche im Angebot“ und das Protokoll nennen den Grund. |
| Rezeptvorschläge fehlen | Cookidoo-Integration geladen? Attribut `fehler` des Sensors „Rezeptvorschläge“. |

**Diagnosedaten** (*⋮ → Diagnosedaten herunterladen*) enthalten Einstellungen, Zählwerte und Zustände. Die Adresse der
Tabelle (mit Schlüssel) und der Vorrat sind geschwärzt, Listeneinträge stehen nicht darin.

## Bekannte Grenzen

* Es gibt nur Angebote, die der Angebotsfinder gelesen hat; normale Ladenpreise kennt die Integration nicht.
* Wörterbuch, Abteilungen und Zustandstexte sind deutsch. Namen, Dialoge und Meldungen gibt es auf Deutsch und Englisch.
* Einträge werden auf 100 Zeichen gekürzt.
* Die Zutatenliste von Cookidoo lässt sich nur abhaken, deshalb werden Zutaten in „Zusätzliche Einkäufe“ kopiert.
* Die Merkliste von Cookidoo wird über eine nicht dokumentierte Adresse gelesen und kann ausfallen.
* „Meine Kreationen“ aus Cookidoo werden nicht gelesen.
* Der Angebotsfinder wird im Netz nicht automatisch gefunden; die Adresse trägt man von Hand ein.

## Entfernen

1. *Einstellungen → Geräte & Dienste → Angebote-Wunschliste → ⋮ → Löschen.* Gerät und Sensoren verschwinden, die
   Aktionen mit dem nächsten Neustart; die gespeicherten Daten (`.storage/angebote_wunschliste.<id>…`) und den
   temporären Ordner löscht die Integration mit.
2. Einträge, die schon auf der Einkaufsliste stehen („W: …“, ergänzte Angebote, Nummern „03. “), bleiben dort stehen.
   Wer sie nicht mehr möchte, löscht sie in der Liste bzw. benennt sie zurück. Vorher in den Optionen „Nach
   Abteilungen sortieren“ und „Einkaufsliste mit Angeboten ergänzen“ ausschalten und einen Abgleich abwarten: Dann
   nimmt die Integration Nummern und Angebote selbst zurück.
3. Mit HACS: *HACS → Angebote-Wunschliste → ⋮ → Entfernen*, danach Home Assistant neu starten. Ohne HACS den Ordner
   `/config/custom_components/angebote_wunschliste` löschen und neu starten.
4. Eine Steckdose des Rigs, die die Integration eingeschaltet hat, bleibt im letzten Zustand.

## Qualität (Integration Quality Scale)

Die Integration erfüllt die Regeln aller vier Stufen (Bronze, Silver, Gold, Platinum) der
[Integration Quality Scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/rules), nach eigener
Prüfung – offiziell eingestuft werden nur Integrationen, die Home Assistant selbst mitliefert. Den Stand je Regel mit
Begründung der Ausnahmen (z. B. keine Anmeldung, keine automatische Erkennung) nennt
`custom_components/angebote_wunschliste/quality_scale.yaml`.

## Geprüft

* Abgleich mit der echten Angebotstabelle vom 30.11.2026 (140 Artikel).
* Integration gegen echtes Home Assistant 2026.12.3 (`pytest tests_ha`, 89 Tests): Einrichten, Neu konfigurieren und
  Optionen mit allen Fehlern, Umstellung alter Einträge, lokale To-do-Listen, Tabelle per HTTP, Wünsche, Ergänzungen,
  Märkte, Rezepte, Steckdose, Ausfälle, abgelehnte und gescheiterte Schreibversuche (nachgestellt), Reparaturhinweise,
  Diagnose, Entladen, Löschen; Rechnen im eigenen Prozess und im Notfallweg mit gleichem Ergebnis.
* Testabdeckung: jedes Modul über 95 % (`tests/` und `tests_ha/` zusammen).
* **Nicht geprüft:** Cookidoo selbst. Aufrufe und Namen sind nur mit der Cookidoo-Bibliothek von Home Assistant
  2026.12.3 abgeglichen. Ob Cookidoo an der Länge oder an einem Zeichen scheitert, zeigt das Protokoll beim nächsten
  Mal (Ursache hinter „Failed to save …“).
