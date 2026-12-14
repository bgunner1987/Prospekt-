# Paperless-KI 7.0

Jede Nacht im Paperless-Fenster des Jetson (01:55–04:15 deutscher Zeit), nachdem Paperless auf dem Raspberry die neuen
Dokumente importiert und klassifiziert hat, ordnet das Modell auf dem Jetson den Posteingang so ein, wie du es
sonst von Hand machen würdest:

- **Korrespondent**: wer das Dokument ausgestellt hat (vorhandener Eintrag oder neu angelegt)
- **Dokumenttyp**: vorhandener Typ, nur wenn keiner passt ein neuer
- **Datum**: das Ausstellungsdatum, nur wenn es wörtlich im Text steht
- **Titel**: ein sprechender Titel, wenn bisher nur ein Scan- oder Dateiname drinsteht
- **Tags**: bis zu drei passende Tags, keine Status-Tags wie „bezahlt“

Sichere Fälle verlassen den Posteingang. Unsichere bekommen `GPT-Unklar` und bleiben drin, damit du sie
dir ansiehst. Jeder Lauf schreibt ein Journal und kann mit einem Befehl zurückgenommen werden.

## Neu in 7.0.4

- **Behoben: Zeitzone.** Der Raspberry läuft auf GMT, das Paperless-Fenster des Jetson ist deutsche Zeit. Der
  Zeitplan stand dadurch auf 03:00 GMT, also 04:00 Uhr deutscher Zeit, und die Fensterprüfung rechnete ebenfalls
  in GMT. Jetzt steht `Europe/Berlin` im Zeitplan wie beim alten 6.x-Plan, und alle Fensterprüfungen rechnen in
  `zeitzone`. Auch die Umstellung auf Sommerzeit ist damit abgedeckt.
- **Wecken ohne Warten auf KI-Dienste:** Bisher lief jeder Lauf über `wol_demand.py run`. Das wartet, bis
  Ollama und der Schutzdienst laufen, und das ist tagsüber nie der Fall. Mein Helfer startet Ollama aber selbst.
  Jetzt zählt nur noch, dass der Jetson per SSH antwortet. Schläft er, gehen Magic Packets der vorhandenen
  WoL-Steuerung raus. Deren gemeinsame Aktivitätssperre verhindert weiterhin den Standby während des Laufs.
- Das Update fragt nach dem Jetson-Helfer nur noch, wenn auf dem Jetson eine ältere Fassung läuft.

## Neu in 7.0.3

- **Behoben: Der tägliche Lauf wurde nie aktiviert.** Der Installer hat das Einschalten des Zeitplans nicht
  geprüft. Brach die Einrichtung vorher ab oder schlug `systemctl` fehl, blieb der Zeitplan still aus.
  Jetzt richtet auch das Update den Zeitplan ein, prüft ihn und meldet laut, wenn er nicht aktiv ist.
  Bei der Ersteinrichtung kommt der Zeitplan vor den langen Tests. Fehlt Linger, bietet der Installer an,
  es einzuschalten.
- **Nachtfenster statt 08:30:** Auf dem Jetson gehört die GPU tagsüber dem Sprachassistenten (Ollama ist dann
  aus). Für Paperless ist 01:55–04:15 reserviert. Der Lauf startet jetzt darin, standardmäßig zur Uhrzeit
  deines alten 6.x-Tagesplans. Vom Zeitplan gestartete Läufe außerhalb des Fensters, z. B. nachgeholt nach
  einem Neustart, wecken den Jetson nicht. 10 Minuten vor Fensterende beginnt kein neues Dokument mehr.
- **Jetson-Helfer 3:** Er stellt Ollama so wieder her, wie er es vorgefunden hat. War Ollama aus, bleibt es
  danach aus. Endet die Verbindung des Pi, hört er sofort auf zu warten und gibt die Sperren frei.
- Den heutigen Paperless-Import stößt die KI jetzt mit genau der Befehlszeile an, die deine vorhandene
  sudo-Regel erlaubt.
- `status` zeigt, ob der Zeitplan aktiv ist, wann er zuletzt lief, Linger und den Abbruchgrund der letzten Läufe.

## Neu in 7.0.2

- **Rücksicht auf den Sprachassistenten:** Der Jetson-Helfer fängt erst an, wenn kein anderes Modell in Ollama
  geladen ist und mindestens 5000 MiB Speicher frei sind. Bis dahin hält er nichts an und startet nichts neu.
  Er wartet bis zu 10 Minuten, danach meldet er „besetzt“, und der Lauf wird nach 20 Minuten wiederholt (bis zu
  viermal). Danach folgt der nächste Tageslauf.
- **Notbremse:** Fällt der freie Speicher während eines Laufs unter 450 MiB, hält der Helfer Ollama sofort an,
  damit Sprachassistent und System weiterlaufen. Der Lauf bricht ab und wird später wiederholt.
- **Update ohne Eingriff am Jetson:** Bei vorhandener Installation ersetzt `install.py` nur die Programmdateien
  und erneuert die Datei des Jetson-Helfers. Ollama wird dabei nicht angehalten, das geht also auch tagsüber.
  Mit `--vollstaendig` wird wie bei der Ersteinrichtung alles getestet.
- Beide Grenzen lassen sich auf dem Jetson in `/etc/paperless-ki-sitzung.json` anpassen, z. B.
  `{"frei_mib": 4500, "notgrenze_mib": 450}` (Datei muss root gehören).

## Neu in 7.0.1

- **Behoben: lange, zahlenlastige Dokumente sprengten den Kontext.** Rechnungen mit Positionstabellen oder
  Kontoauszüge kamen auf rund 10 000 Token, das Modell hat aber nur 8192. Ollama hat dann den Anfang des
  Prompts abgeschnitten: Anweisung, Haushaltsnamen, Katalog und Briefkopf. Das Modell sah nur noch den Rest
  der Tabelle, und das Dokument landete auf „GPT-Unklar“. Die Textmenge wird jetzt mit einer Schätzung
  bemessen, die am echten qwen3.5-Tokenizer kalibriert ist. Dabei zählt jede Ziffer als eigenes Token.
- **Kontrollwort:** Ganz oben im Prompt steht ein Wort, das das Modell zurückgeben muss. Fehlt es, hat das
  Modell den Anfang nicht gesehen oder antwortet fehlerhaft. Dann folgt ein zweiter Versuch mit halb so
  viel Text. Scheitert auch der, bleibt das Dokument **unangetastet** (kein „GPT-Unklar“) und kommt im
  nächsten Lauf wieder dran.
- **Selbsttest:** Zu Beginn jedes Laufs ordnet das Modell einen Probebrief mit bekannter Lösung ein.
  Antwortet es falsch („der Jetson hat einen Schluckauf“), wird kein Dokument angefasst. Der Lauf meldet
  sich als vorübergehend gescheitert und wird später wiederholt.
- **`bericht`:** zeigt zu jedem Dokument eines Laufs die Rohantwort des Modells, die Begründung je Feld und
  Kennzahlen (Prompt-Token, Laufzeit, Ladezeit).

## Was anders ist als 6.2.x – und warum

| | 6.2.6 | 7.0 |
|---|---|---|
| Modellaufrufe pro Dokument | rund 8–12 (Erkennung, Belegreparatur, Zweckprüfung, Inventar, Identität, Tags, Tag-Prüfung) | **1**, dazu eine kurze Rückfrage nur dann, wenn mehrere vorhandene Korrespondenten passen |
| Text pro Aufruf | höchstens 7000 Byte, in Häppchen zerlegt | das Dokument am Stück, bis etwa 14 000 Zeichen (Anfang und Schluss mit Fußzeile) |
| Datum | wird nicht gesetzt | Ausstellungsdatum, gegen den Text geprüft |
| Titel | bleibt der Dateiname | sprechender Titel im Stil deines Archivs |
| Dein Archiv als Vorbild | 3 Textschnipsel, nur für Tags | ähnliche, bereits abgelegte Dokumente („Mehr wie dieses“ von Paperless) mit Titel, Korrespondent, Typ und Tags |
| Empfänger | das Modell muss die Rollen selbst klären, das scheitert oft | die Namen im Haushalt sind bekannt; der Empfänger kann nie Korrespondent werden |
| Paperless-Klassifikator | nicht genutzt | seine Vorschläge fließen als Hinweis ein; stimmt das Modell zu, gilt das als Bestätigung |
| Logo und Briefkopf | nur OCR-Text | auf Wunsch zusätzlich die erste Seite als Bild (qwen3.5 kann Bilder lesen; `doktor` prüft vorher, ob dein Jetson das schafft) |
| Auf dem Jetson | root-Gateway, eigene systemd-Unit je Auftrag, Prüfsummen-Pins auf installierte Dateien, eigene OCR | ein kleiner Helfer, der Ollama genau für die Dauer der SSH-Verbindung reserviert und danach alles wiederherstellt |
| Code | ~136 kB dicht gepackt in 14 Modulen, dazu ~139 kB aus der 4.1-Fassung, auf die 6.x zugreift | ~95 kB lesbar formatiert, nur Python-Standardbibliothek, keine Bezüge auf alte Fassungen |

Warum so? Die 6.x-Fassung hat jede Teilentscheidung durch weitere Modellaufrufe absichern lassen, jeweils
mit sehr kleinem Textausschnitt. Ein 4B-Modell sieht dabei nie das ganze Dokument, und jede zusätzliche Prüfung
ist eine weitere Chance zum Ablehnen. Das kostet Zeit und lässt viele eigentlich klare Dokumente im Posteingang.

7.0 dreht das um: **Das Modell bekommt einmal alles, was ein Mensch zum Einordnen bräuchte** (ganzer Text,
erste Seite als Bild, Katalog, ähnliche Dokumente aus deinem Archiv, Vorschlag von Paperless, wer im Haushalt
wohnt). **Geprüft wird danach mit Code**, nicht mit weiteren Modellfragen: Steht der Name im Text? Gibt es
den Korrespondenten schon, eventuell mit anderer Schreibweise? Steht das Datum wirklich im Dokument? So
bleibt die Sicherheit erhalten, aber mit einem Bruchteil der Modellzeit. Wie schnell es auf deinem Jetson
läuft, ist nicht gemessen; der Bericht zeigt die Sekunden pro Dokument.

## Wie entschieden wird

**Korrespondent**
- Das Modell nennt den Absender. Der Name wird mit dem Katalog abgeglichen, tolerant gegenüber Rechtsform,
  Groß-/Kleinschreibung, Umlauten und OCR-Fehlern („Stadtwerke Lüneburg GmbH“ = „Stadtwerke Lüneburg“,
  „Telekom“ = „Telekom Deutschland GmbH“, „Vodafcne“ = „Vodafone“).
- Passen mehrere vorhandene Einträge (z. B. zwei Sparkassen), fragt das Programm das Modell kurz nach.
- Ein neuer Korrespondent wird nur angelegt, wenn sein Name im Dokument steht (oder das Modell ihn mit hoher
  Sicherheit auf dem Seitenbild erkennt, z. B. als Logo).
- Nennt das Modell jemanden aus dem Haushalt, wird das verworfen.
- Ein vorhandener Name, der nirgends im Text auftaucht und den auch Paperless nicht vorschlägt, wird nicht übernommen.

**Dokumenttyp**: vorhandene Typen haben Vorrang. Deutsche Zusammensetzungen werden auf das Grundwort
abgebildet („Stromrechnung“ → „Rechnung“), wenn es den Typ gibt. Neue Typen nur mit mindestens mittlerer Sicherheit.

**Datum**: nur das Ausstellungsdatum (nicht Fälligkeit oder Zeitraum), nur wenn es so im Text steht, und
nicht in der Zukunft.

**Titel**: Standard `wenn_dateiname`: Nur Titel wie `Scan_20240312_0001`, `doc00123` oder der
Original-Dateiname werden ersetzt. Von dir gepflegte Titel bleiben.

**Tags**: höchstens 3 zusätzlich, davon höchstens 1 neuer. Vorhandene Tags bleiben immer. Status-Tags
(`nie_setzen_tags`) setzt die KI nie. Personen-Tags (`personen_tags`) nur, wenn die Person im Dokument
genannt wird.

**Posteingang**: wird nur entfernt, wenn Korrespondent und Dokumenttyp sicher sind. Stimmen Modell und
die automatische Paperless-Zuordnung überein, zählt das als sicher.

## Installation (vom iPhone aus)

1. Die ZIP (z. B. `Paperless_KI_7.0.1.zip`) auf dem iPhone speichern.
2. Im SSH-Terminal auf dem Raspberry den Inhalt von `UPLOAD_BLOCK.txt` einfügen. Er zeigt eine Adresse an.
3. Die Adresse in Safari öffnen, die ZIP auswählen und zurück ins Terminal wechseln.
4. Der Installer startet von selbst und
   - übernimmt Paperless-Adresse und Token aus der bisherigen 6.x-Installation,
   - fragt nach den Namen im Haushalt (Vorschlag aus deinem Paperless-Profil),
   - bereitet den Jetson in einem Schritt vor (fragt dabei nach SSH- und sudo-Kennwort des Jetson):
     eigener SSH-Schlüssel, der nur den Tunnel zu Ollama öffnen darf, und der kleine Reservierungs-Helfer,
   - prüft alles mit `doktor` und zeigt eine Vorschau mit 3 Dokumenten (schreibt nichts),
   - richtet den täglichen Lauf ein und schaltet den alten Tagesplan `paperless-ki-v6.timer` ab (umkehrbar).

Ohne iPhone: ZIP auf den Pi kopieren, entpacken, `python3 -B -u Paperless_KI_7.0.1/install.py`.

Die Installation schreibt nichts nach Paperless. Konfiguration, Arbeitsstand und Berichte liegen in
`~/paperless-ki`. Die 6.x-Dateien bleiben unangetastet.

## Bedienung

```
python3 ~/paperless-ki/paperless_ki.py pruefen --limit 5     # Vorschau, schreibt nichts
python3 ~/paperless-ki/paperless_ki.py pruefen --ids 812     # ein bestimmtes Dokument ansehen
python3 ~/paperless-ki/paperless_ki.py lauf                  # jetzt ablegen (macht sonst der Zeitplan)
python3 ~/paperless-ki/paperless_ki.py rueckgaengig          # letzten Lauf zurücknehmen
python3 ~/paperless-ki/paperless_ki.py rueckgaengig --objekte-loeschen   # dabei angelegte, ungenutzte Einträge löschen
python3 ~/paperless-ki/paperless_ki.py status
python3 ~/paperless-ki/paperless_ki.py bericht                # warum so eingeordnet
python3 ~/paperless-ki/paperless_ki.py doktor
```

Jeder Lauf legt unter `~/paperless-ki/laeufe/<Zeit>/` einen `bericht.html` (handytauglich, mit Links zu
den Dokumenten), `bericht.json` und das Schreibjournal ab. Protokoll des Zeitplans:
`journalctl --user -u paperless-ki -n 80`.

Bereits bearbeitete Dokumente werden nicht noch einmal angefasst. Dokumente, bei denen ein technischer
Fehler auftrat, werden bis zu dreimal erneut versucht. Dokumente, die die 6.x-Fassung mit `GPT-Unklar` im
Posteingang gelassen hat, nimmt 7.0 beim ersten Lauf mit.

**Wake-on-LAN**: Antwortet der Jetson nicht per SSH, schickt die KI Magic Packets über die vorhandene
WoL-Steuerung `~/jetson-wol` (0.4). Während des Laufs hält sie deren Aktivitätssperre, damit der Jetson nicht in
den Standby geht. Danach wird das Modell entladen, und der Standby ist wieder erlaubt. Ein leerer Posteingang
weckt den Jetson nicht.

**Reihenfolge in der Nacht**: Ist `warte_auf_dienst` gesetzt (der Installer trägt `paperless-daily.service` ein,
wenn es ihn gibt), wartet die KI auf den heutigen Import und startet ihn notfalls selbst – wie der bisherige
Tagesplan.

## Fehlersuche: Warum wurde ein Dokument so eingeordnet?

```
python3 ~/paperless-ki/paperless_ki.py bericht               # letzter Lauf, alle Dokumente
python3 ~/paperless-ki/paperless_ki.py bericht --id 812      # letzter Lauf mit Dokument 812
python3 ~/paperless-ki/paperless_ki.py pruefen --ids 812     # heute noch einmal ansehen, ohne zu schreiben
python3 ~/paperless-ki/paperless_ki.py lauf --ids 812        # neu einordnen (auch mit GPT-Unklar)
python3 ~/paperless-ki/paperless_ki.py lauf --erneut         # alle Posteingangsdokumente erneut versuchen
```

So liest du den Bericht:

| Hinweis | Bedeutung |
|---|---|
| `prompt_tokens` nahe an `num_ctx` (8192) | Der Prompt war zu lang, der Anfang wurde abgeschnitten (in 7.0.1 behoben). |
| `Kein Absender erkannt` mit leerer Rohantwort | Das Modell hat nichts geliefert; bei mehreren Dokumenten auf einmal eher ein Jetson-Problem. |
| `steht nicht im Dokumenttext` | Der Name stammt vermutlich nur aus dem Logo; das Seitenbild würde helfen. |
| `Modell nennt den Empfänger` | `eigene_namen` prüfen. |
| `nur mit Sicherheit "niedrig"` | Das Modell war sich wirklich unsicher; das Dokument von Hand ansehen. |

## Tagsüber und der Sprachassistent

Tagsüber hat der Sprachassistent die GPU, und Ollama ist aus. Für Paperless reserviert der Jetson nachts
**01:55–04:15** (`zeitfenster`), und der tägliche Lauf startet darin (`uhrzeit`). Wer `uhrzeit` ändert, führt
danach `install.py` aus. Von Hand gestartete Befehle (`pruefen`, `lauf`, `doktor`) sind tagsüber harmlos: Der
Helfer wartet bis zu 10 Minuten auf freien Speicher und meldet dann „Jetson besetzt“, ohne etwas anzufassen.
Sinnvoll testen lässt sich also nur im Nachtfenster.

## Konfiguration (`~/paperless-ki/config.json`)

Nur abweichende Werte müssen drinstehen; alle Möglichkeiten zeigt `config.beispiel.json`. Die wichtigsten:

| Schlüssel | Bedeutung |
|---|---|
| `eigene_namen` | Namen im Haushalt. **Wichtig**: Diese Personen sind Empfänger, nie Korrespondent. |
| `personen_tags` | Tags für Personen (z. B. Kinder); werden nur gesetzt, wenn die Person im Text steht. |
| `tag_hinweise` | Kurzbeschreibung, was ein Tag bei dir bedeutet, z. B. `"Steuer": "für die Steuererklärung"`. |
| `nie_setzen_tags` | Tags, die nur du setzt (Status). |
| `titel_setzen` | `wenn_dateiname` (Standard), `immer` oder `nie`. |
| `datum_setzen` | `true`/`false`. |
| `neue_korrespondenten`, `neue_dokumenttypen`, `neue_tags` | Neuanlage erlauben. |
| `mindest_sicherheit` | `mittel` (Standard) oder `hoch` für vorsichtigeres Ablegen. |
| `seitenbild` | erste Seite als Bild mitschicken. Standard aus; `doktor` testet, ob der Jetson es schafft, und der Installer bietet es dann an. Braucht `pdftoppm` (`poppler-utils`), sonst das Vorschaubild über Pillow. |
| `modell`, `num_ctx` | Standard `qwen3.5:4b-q4_K_M` mit 8192 Token Kontext. |
| `uhrzeit` | täglicher Start, muss im `zeitfenster` liegen; nach Änderung `install.py` erneut ausführen. |
| `zeitfenster` | Paperless-Fenster des Jetson, Standard `01:55-04:15`; leer = kein Fensterzwang. |
| `zeitzone` | Zeitzone für `uhrzeit` und `zeitfenster`, Standard `Europe/Berlin` (der Raspberry selbst läuft auf GMT). |
| `zeitbudget_minuten` | höchstens so lange je Lauf, der Rest folgt am nächsten Tag. |
| `ssh_tunnel.aktiv` | `false`, wenn Ollama auf dem Jetson direkt im Netz erreichbar sein soll (dann `ollama_url`). |
| `wol.mac` | nur ohne WoL-Steuerung: MAC des Jetson für ein eigenes Magic Packet. |

## Was auf dem Jetson passiert

Gebraucht werden Ollama mit `qwen3.5:4b-q4_K_M` (ist schon da) und der normale SSH-Dienst. Der Installer
hinterlegt zwei Dinge:

- In `~/.ssh/authorized_keys` einen eigenen Schlüssel des Pi mit
  `restrict,port-forwarding,permitopen="127.0.0.1:11434",command="sudo -n /usr/bin/python3 -I /usr/local/lib/paperless-ki/jetson_sitzung.py"`.
  Er kann keine Shell öffnen, nichts anderes ausführen und nur diesen einen Port weiterleiten.
- Den Helfer `/usr/local/lib/paperless-ki/jetson_sitzung.py` (root, ca. 150 Zeilen) mit einer passenden
  Zeile in `/etc/sudoers.d/paperless-ki`.

Der Helfer lebt genau so lange wie die SSH-Verbindung eines Laufs:

1. Er nimmt die beiden gemeinsamen Sperren `/run/paperless-production-*.lock`, die auch 6.x, die
   WoL-Steuerung und der Angebotsfinder benutzen. Läuft dort gerade etwas, wartet er bis zu 20 Minuten,
   danach meldet der Pi „Jetson besetzt“ und versucht es später erneut.
2. Er hält den KI-Schutzdienst `paperless-guard` an, damit kein anderer Client nebenher ein zweites Modell lädt.
3. Er startet Ollama mit den Speichergrenzen, die auch die 6.x-Produktion benutzt hat (5 GiB / 5,5 GiB),
   über ein Drop-in unter `/run` – ein Neustart des Jetson setzt das also immer zurück.
4. Endet die Verbindung (Lauf fertig, Abbruch, Netzwerk weg), entlädt er das Modell, entfernt das Drop-in,
   startet Ollama neu und den Schutzdienst wieder.

Whisper bzw. die Sprachsteuerung fasst der Helfer nicht an. Das bisherige 6.x-Gateway kann installiert
bleiben, wird aber nicht mehr benutzt. Wer den Helfer nicht möchte, beantwortet die Frage im Installer mit
„nein“; dann gibt es nur den reinen Tunnel (`"sitzung": false`).

## Zurück zu 6.2.x

```
python3 ~/paperless-ki/install.py --zuruecksetzen
```

schaltet den Zeitplan der 7.0 aus und den alten Tagesplan wieder ein. Bereits geschriebene Metadaten nimmst du
mit `rueckgaengig` je Lauf zurück.

## Ehrliche Grenzen

- Getestet ist alles gegen ein **simuliertes** Paperless und ein **simuliertes** Ollama (echte HTTP-Aufrufe,
  echter Schreib- und Rücknahmeweg, echtes `pdftoppm`). Gegen deinen echten Jetson und dein Archiv lief es noch
  nicht. Deshalb zuerst `pruefen` und die ersten Berichte ansehen.
- Wie gut qwen3.5:4b mit dem neuen Prompt bei deinen Dokumenten liegt, ist nicht gemessen.
- Das Seitenbild ist anfangs aus. Bildmodelle brauchten auf deinem Jetson beim Angebotsfinder eigene Einstellungen;
  ob es hier mit den 6.x-Speichergrenzen klappt, zeigt erst `doktor` auf dem echten Gerät. Lehnt Ollama ein Bild
  während eines Laufs ab, geht es für den Rest des Laufs automatisch nur mit Text weiter.
- Es gibt keine eigene OCR mehr; genutzt wird der Text aus Paperless. Das Seitenbild hilft, wenn der Briefkopf
  schlecht erkannt wurde.
- Speicherpfade und benutzerdefinierte Felder (z. B. Betrag) werden noch nicht gesetzt.

## Tests

```
python3 -B -m unittest discover -s tests -t . -v
```
