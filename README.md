# Angebotsfinder 0.9.19 – Angebotstabelle aus den Prospekt-PDFs, Bildprüfung auf dem Jetson, Messung großer Bildmodelle auf dem Rig

Der Server-Pi ruft die aktuellen Prospekte selbst ab (örtliche Zeitungsbeilagen), archiviert sie und wählt je Händler
3 Angebotsseiten aus. Die Angebote werden **direkt aus der Textebene der Original-PDFs** gelesen: Preise, Namen, Mengen
und Grundpreise stehen dort exakt. Nach wenigen Sekunden steht die **Angebotstabelle der Woche** auf der Webseite
(mit Suche, als CSV und in der Angebotsdatenbank). Jede Zeile ist „bestätigt“ (unabhängig geprüft, z. B. Menge ×
Grundpreis = Preis), „wahrscheinlich“ oder „unsicher“ (mit Grund). Danach prüfen **Qwen und Gemma auf dem Jetson**
(lokal, ohne Internetdienste) jede Zuordnung Preis ↔ Artikel an Bildausschnitten nach; einstimmig bestätigte Zeilen
werden hochgestuft. Reine Bildprospekte laufen wie bisher über OCR und Jetson.

Was sich geändert hat und warum: `CHANGELOG.md`. Gemessene Qualität an echten Seiten: `VALIDIERUNG.json`
(`pdf_textebene_messung`), Messwerkzeug `pruefstand/pdf_messung.py`.

**Home Assistant:** Wunschliste → Einkaufsliste mit Angeboten, siehe [HOMEASSISTANT.md](HOMEASSISTANT.md).

## Angebotstabelle der Woche

**Angezeigt werden nur verlässliche Zeilen** (bestätigt oder eindeutig zugeordnet). Unsichere Stellen sind ausgeblendet
– auch aus CSV und Datenbank –, damit nichts von Hand nachgeprüft werden muss. Die vollständige Liste steht nur in der
Diagnose (`angebotstabelle-alle.csv`).

Link „Angebotstabelle der Woche“ auf der Webseite (`angebotstabelle.html`), dazu `angebotstabelle.csv` (Semikolon,
für Tabellenkalkulation) und `angebotstabelle.json`. Je Artikel: Händler, Seite, Artikel, Variante, Beschreibung,
Preis, App-/Kartenpreis, Streichpreis/UVP, Rabatt, Grundpreis, Gültigkeit, Status und Beleg.

* **bestätigt**: Der Preis stammt aus der Textebene und die Rechenprobe Menge × Grundpreis = Preis verbindet ihn
  unabhängig mit dem Artikeltext. Auf neuen Seiten der ersten Pi-Läufe: 76 von 76 richtig.
* **wahrscheinlich**: Preis exakt, Zuordnung nur über die eindeutige Lage (meist Non-Food ohne Grundpreis); auf neuen
  Seiten rund 9 von 10 richtig. Diese Zeilen prüft die Bildprüfung auf dem Jetson nach.
* **unsicher**: Zuordnung knapp oder Prüfung widersprüchlich.
* **offen für die Bildprüfung**: Preise, die im PDF nur als Grafik gesetzt sind (z. B. große Aktionspfeile), und
  Seiten ohne Textebene.

Gemessen an echten Seiten der KW48 (REWE, PENNY, EDEKA, Kaufland, Lidl, ALDI Nord; 791 Angebote, von Hand am
Seitenbild geprüft) und zwei echten Pi-Tabellen; Zahlen in CHANGELOG und VALIDIERUNG.json.

## Bildprüfung auf dem Jetson (ab 0.9.0)

Preise und Texte stammen exakt aus der Textebene; offen ist nur, was zusammengehört. Deshalb lesen die Bildmodelle
nicht frei, sondern beantworten Auswahlfragen zu Ausschnitten, die der Pi aus der PDF-Seite schneidet:

* **Preisfrage**: Der Preis ist magenta umrahmt. Zu welcher Beschreibung gehört er? Antworten: die eigene, die
  nächstbesten anderen Beschreibungen der Seite (aus der Textebene) und „keine“. Dieselbe Frage wird ein zweites Mal
  mit verschobener Reihenfolge gestellt (ein Modell, das immer „A“ sagt, fällt so auf).
* **Gegenfrage**: Die Beschreibung ist umrahmt. Welcher der nahen Preise gehört dazu?
* **Zwei Modelle**: qwen3.5:4b und gemma4:e2b beantworten alle Fragen unabhängig.

Hochgestuft auf „bestätigt“ (Beleg „Bildprüfung: Qwen und Gemma einig“) wird eine Zeile nur, wenn alle sechs
Antworten mit der Textebene übereinstimmen und sie nur wegen der Lage offen war (nicht z. B. wegen eines
widersprüchlichen Grundpreises). Bereits bestätigte Zeilen werden mit einer Frage gegengeprüft und nur dann
herabgestuft, wenn beide Modelle in beiden Reihenfolgen widersprechen. Die Antworten stehen in der Spalte
„Bildprüfung“. Die Tabelle steht sofort; die Bildprüfung läuft danach im Hintergrund, Whisper und Nachtjobs
behalten Vorrang, Speicherpunkte überstehen Unterbrechungen. Ohne Jetson: `AF_OHNE_JETSON=1`.

Anmeldung am Jetson ohne Terminal: Startblock mit `AF_JETSON_PASSWORT='…'` davor ausführen (das Passwort bleibt
nur in der Umgebung des Laufs). Ohne die Variable fragt das Terminal nach dem SSH-/sudo-Passwort; scheitert die
Anmeldung, holt ein erneuter Start die Bildprüfung nach.

Geprüft werden die Zeilen, die nur wegen der Lage noch offen sind. Bestätigte Zeilen zusätzlich gegenprüfen:
`AF_BILD_GEGENPRUEFUNG=1` (etwa doppelte Jetson-Zeit). Laufzeit: Der Jetson rechnet den Bildteil der Modelle auf
der CPU; die Fortschrittsseite zeigt die gemessene Dauer je Antwort und die Restzeit. Bildseiten ohne Textebene
werden bei der Auswahl übersprungen, solange der Prospekt sonst eine Textebene hat.

Messlauf der Bildmodelle: Startblock mit `AF_MESSLAUF=1` davor. Statt der Bildprüfung beantworten Qwen und Gemma
dann auf 16 von Hand geprüften Seiten (`pruefstand/messlauf.json`, Seiten aus dem Archiv des Pi) drei Fragearten;
Auswertung mit `python3 pruefstand/messlauf_auswertung.py messlauf-plan.json vision-evidence/bericht.json`.

## Große Bildmodelle auf dem Rig (ab 0.9.4)

Ein Rechner mit mehreren Grafikkarten im Heimnetz („Rig“, anfangs 56 GB, seit 19.12. 36 GB Grafikspeicher: RTX 3060 und 3 × RTX 3070) kann Bildmodelle der 30- bis
70-Milliarden-Klasse rechnen, die auf dem Jetson nicht laufen. Auf dem Rig nur: aktueller NVIDIA-Treiber, Ollama,
in Ollama „Expose Ollama to the network“ (bzw. Umgebungsvariable `OLLAMA_HOST=0.0.0.0`), Port 11434 in der Firewall
für das private Netz frei, Energiesparen aus. Alles Weitere macht der Pi.

Messung: Startblock mit `AF_RIG_MESSUNG=1` davor. Der Pi sucht das Rig (Port 11434 im eigenen Netz; `AF_RIG=<IP>`
legt es fest), baut aus allen Referenzseiten seines Archivs (`pruefstand/rig_referenz.json`) die Fragen der
Bildprüfung mit 896er-Ausschnitten, lädt die Modelle auf das Rig (`AF_RIG_MODELLE=a,b,c`, Standard in
`angebote/rig.py`) und misst eins nach dem anderen. Läuft im Hintergrund, setzt nach Unterbrechungen fort, Stand auf
der Fortschrittsseite. Ergebnis `zustand/rig/auswertung.txt` (auch in der Kurzdiagnose): Treffer je Frage und für
Regeln wie „p1, p2 und n1 bestätigen“ die Fehlerquote mit 95-%-Obergrenze. Ab 0.9.27 zusätzlich
`zustand/rig/nicht_bestaetigt.txt`: je richtiger offener Zeile, die die Sonntagsmodelle nicht bestätigen, welches
Modell welche Frage ablehnt und was es stattdessen gewählt hat. Die Wochentabelle bleibt unverändert. Ab 0.9.28
steht in den Rig-Ausschnitten jede Antwortmöglichkeit (alle Beschreibungen bzw. alle Preise der Frage); große
Ausschnitte werden höchstens auf die doppelte PDF-Größe verkleinert und bis 1344 Bildpunkte lang. Ab 0.9.29 speichert die
Prüfung der Wochentabelle einen Ausfall des Rigs (HTTP 5xx, llama-server abgestürzt, keine Antwort) nicht mehr als
ungültige Antwort: Modell entladen, eine Minute warten, noch ein Versuch; fällt es wieder aus, hält die Prüfung an, und
der nächste stündliche Wochenlauf fragt die übrigen Fragen (hat der Wochenlauf das Rig eingeschaltet, startet es dafür
neu). Ab 0.9.30 baut die Auswertung aus den vorhandenen Antworten Gegenproben: künstlich falsche Zeilen aus der
Beschreibung einer richtigen Zeile und dem Preis einer Nachbarzeile, auf den Referenzseiten über 400. Damit rechnet sie
die Sonntagsregeln durch („jedes Modell alle Fragen“, „Gegenfrage bei einem“, „zwei von drei Modellen“), siehe unten.

Seitenblick (ab 0.9.32, nur Messung): Startblock mit `AF_RIG_MESSUNG=1 AF_RIG_SEITENBLICK=1` davor. Statt kleiner
Ausschnitte bekommt das Rig die ganze Referenzseite (1600 Bildpunkte lang). Jeder große Preis aus der Textebene hat einen
magentafarbenen Rahmen mit Nummer („#7“), jede Beschreibung einen blauen Rahmen mit Buchstaben. Das Modell nennt je
Nummer den Buchstaben, S (durchgestrichen/alter Preis) oder X (keine passt). Preise und Texte kommen weiter exakt aus der
PDF, das Modell ordnet nur zu und kann so auch eine andere Beschreibung vorschlagen, statt nur abzulehnen. Standardmodelle
sind qwen3-vl:32b-instruct und gemma4:31b (`AF_RIG_MODELLE` ändert das), Kontext 8192. Ergebnis:
`zustand/rig/seitenblick/auswertung.txt`, oben die Kurzfassung je Modell und für beide zusammen: bestätigte richtige und
falsche offene Zeilen, richtige und falsche Korrekturen, Fehlerquote aller gebildeten Paare und wie viele der von der
Sonntagsregel nicht bestätigten Zeilen der Seitenblick bestätigt. Darunter folgt je Seite jede Abweichung vom Leser. Die
Bildprüfungs-Messung bleibt unberührt.

Seitenblick in der Sonntagsprüfung (ab 0.9.33): Nach der Bildprüfung der Wochentabelle gehen die Seiten, auf denen noch
Zeilen nur wegen der Lage offen sind, als ganze Seite ans Rig. Bestätigt wird eine solche Zeile, wenn beide
Seitenblick-Modelle zu ihrem Preis die eigene Beschreibung nennen; das zweite Modell sieht nur Seiten, auf denen das
erste etwas bestätigt hat. Ausgenommen sind Zeilen, bei denen die Bildprüfung einhellig einen anderen Artikel sieht,
und Zeilen, deren Beschreibung selbst einen anderen Preis nennt. Ob der Seitenblick sonntags mitprüft, entscheidet die
Seitenblick-Auswertung bei jedem Paketstart (Abschnitt „Seitenblick in der Sonntagsprüfung“ in
`zustand/rig/seitenblick/auswertung.txt`): Er wird nur eingeschaltet, wenn er auf den Referenzseiten zusammen mit der
Sonntagsregel keine falsche Zeile zusätzlich bestätigt und höchstens 2 % der Gegenproben (Beschreibung einer Zeile mit
dem Preis der nächsten, 95-%-Obergrenze). `AF_RIG_SEITENBLICK_WOCHE=0` im Startblock schaltet ihn ab, `=1` ein.
Antworten bleiben in `zustand/rig/woche/seitenblick-<Modell>.jsonl`, ein neuer Lauf setzt fort. Ein Fehler im
Seitenblick lässt die Tabelle so, wie die Bildprüfung sie geschrieben hat (`zustand/seitenblick-fehler.json`).

Ab 0.9.21 schaltet die Messung das Rig selbst ein, wie der Wochenlauf: Ist es aus, meldet der Pi Bedarf, Home Assistant
schaltet die Steckdose ein (mit Stromzyklus, falls es nicht hochkommt), und nach der Messung fährt der Pi es per SSH
herunter. Hat jemand das Rig von Hand eingeschaltet, bleibt es an. `AF_RIG_STROM=0` schaltet das ab. Läuft gleichzeitig
die Prüfung der Wochentabelle, fährt die zuletzt fertige Arbeit das Rig herunter. Steht ein Modell ausdrücklich in
`AF_RIG_MODELLE` und wurde früher abgebrochen (z. B. qwen3-vl:32b mit drei Karten: „out of memory“), wird es neu
gemessen; seine ungültigen Antworten werden neu gefragt, gültige bleiben. Liegt ein Modell zu weniger als 90 % im
Grafikspeicher (Rest auf der CPU), bricht die Messung es ab: Für die Wochenprüfung mit rund 2000 Fragen je Modell wäre
es zu langsam.

Ab 0.9.22 ordnet die Auswertung Antworten über Bild und Frage zu, nicht über die laufende Nummer der Aufgabe (eine
neue Referenzseite im Archiv verschiebt die Nummern), und rechnet bei jedem Paketstart neu. Für die Wochenprüfung
wählt der Pi das Paar mit den meisten gemeinsamen Bestätigungen. Ab 0.9.23 nie zwei Fassungen desselben Modells
(etwa qwen3.5:27b und qwen3.5:27b-q8_0), sondern zwei Modellfamilien.

Ab 0.9.5 prüft das Rig auch die Wochentabelle, sobald es erreichbar ist (statt des Jetson): nur wegen der Lage offene
Zeilen werden bestätigt, wenn jedes Modell in beiden Reihenfolgen der Preisfrage die eigene Beschreibung wählt und die
Gegenfrage keinen anderen Preis nennt (ab 0.9.30 zählt dabei der eigene App-Preis mit). Die Modelle wählt der Pi nach
der Messung (höchstens 1 % falsch bestätigt auf den Referenzseiten), bis dahin qwen3.5:27b. Während der Wochenprüfung
pausiert die Messung.

Ab 0.9.30 wählt der Pi auch die Regel nach der Messung. Zur Wahl stehen „jedes Modell alle Fragen“, „jedes Modell
beide Preisfragen, Gegenfrage bei einem“ und „zwei von drei Modellen alle Fragen“. Gewählt wird die Regel mit den
meisten Bestätigungen, solange höchstens 1 % falsch bestätigt wird und höchstens 2 % der Gegenproben (95-%-Obergrenze).
Es prüfen immer mindestens zwei Modelle verschiedener Familien. Die Wahl ist in `auswertung.txt` mit „→“ markiert.
Später fragende Modelle fragen nur Zeilen, deren Ergebnis sie noch ändern können. Von Hand:
`AF_RIG_PRUEFMODELLE=a,b[,c]` und `AF_RIG_PRUEFREGEL=streng|gegenfrage_einer|zwei_von_drei`.

Rig unter Linux: Ollama 0.40 rechnet über Vulkan, wenn der CUDA-Treiber beim Start noch nicht bereit ist (am 21.12.
Absturz mit „ErrorDeviceLost“, Grafikkarte hing). Abhilfe ist die systemd-Ergänzung
`/etc/systemd/system/ollama.service.d/zz-cuda.conf`:

```
[Unit]
After=systemd-modules-load.service
[Service]
ExecStartPre=-+/usr/sbin/modprobe nvidia-uvm
ExecStartPre=-+/usr/bin/timeout 60 /usr/bin/nvidia-smi -L
Environment="OLLAMA_VULKAN=0"
```

Prüfen: `journalctl -u ollama -b 0 | grep 'inference compute'` zeigt je Karte `library=CUDA`.

Messen: `python3 pruefstand/csv_messung.py angebotstabelle.csv pruefstand/pdf_referenz_….json --fehler` zählt eine
Pi-Tabelle gegen eine von Hand geprüfte Referenz, einschließlich richtiger und falscher Hochstufungen.

## Wochenlauf (ab 0.9.13, sonntags ab 0.9.14)

Der Pi wertet jede Woche **von selbst** aus, ohne Startblock: **sonntags ab 07:30** (crontab, `zeitplan.wochenlauf` in
`beschaffung/quellen.json`, Standard `"So 07:30-21:30"`) ruft er die Prospekte der **kommenden Woche** ab (Stichtag
Montag; REWE und Co. veröffentlichen sie bis Samstagabend), liest **alle Seiten** (`AF_ALLE_SEITEN=1`), schreibt
Angebotstabelle, Datenbank und Preisverlauf und lässt danach auf dem **Rig** die Zuordnungen prüfen und
**Suchbegriffe** vergeben (siehe unten). Abgelaufene Prospekte zählen nie: Hat ein Händler noch keinen Prospekt für die
neue Woche, fehlt er, statt mit den Angeboten der Vorwoche in der Tabelle zu stehen. Der Jetson wird nicht benutzt
(tagsüber Spracherkennung).

Stündliche Versuche bis 21:30: Ist das Rig noch aus, steht die Tabelle trotzdem (Textebene), und Bildprüfung und
Suchbegriffe kommen, sobald das Rig antwortet. Erscheint im Laufe des Sonntags noch ein Prospekt für die Woche, wird
neu ausgewertet (gespeicherte Rig-Antworten und Suchbegriffe werden wiederverwendet, gefragt wird nur Neues). Ist die
Woche fertig geprüft und kein Prospekt hinzugekommen, tun weitere Versuche nichts. Protokoll: `zustand/wochenlauf.log`.
Die Rig-Adresse merkt sich der Pi beim ersten erfolgreichen Kontakt (`zustand/rig/adresse.json`).

**Steckdose des Rigs (ab 0.9.16):** Der Wochenlauf meldet in `zustand/rig-strom.json` (Webansicht), dass er das Rig
braucht; Home Assistant (Integration Angebote-Wunschliste, Option „Steckdose des Rigs“) schaltet die Steckdose ein, das
Rig startet mit dem Strom (BIOS: *Restore on AC/Power Loss = Power On*). Der Pi wartet bis zu 10 Minuten, prüft die
Tabelle auf dem Rig, vergibt die Suchbegriffe und fährt das Rig per SSH herunter (`sudo -n systemctl poweroff`). Erst
wenn es eine Minute lang weder auf Ollama noch auf SSH antwortet, meldet er „heruntergefahren“ und Home Assistant
schaltet die Steckdose aus. Scheitert das Herunterfahren, bleibt der Strom an (Fehler auf dem Sensor „Rig“). War das
Rig schon an (von Hand), wird es weder angefordert noch ausgeschaltet; läuft die Rig-Messung, bleibt es an. Höchstens
zwei Anforderungen je Woche (kein Ein-Aus-Pendeln). Kein Home-Assistant-Schlüssel auf dem Pi.

**Stromzyklus (ab 0.9.20, Home Assistant ab 0.11.1):** Antwortet das Rig nach 10 Minuten weder auf Ollama noch auf
SSH (z. B. Steckdose war schon an, Rig aber aus – „Power On“ greift nur, wenn der Strom wiederkommt), meldet der Pi
`"zyklus"` in `rig-strom.json`: Home Assistant schaltet die Steckdose aus, nach 10 Minuten wieder ein, und der Pi wartet
bis zu 21 Minuten weiter. Antwortet SSH, läuft das Rig: dann nie Strom weg. Höchstens zwei Zyklen je Woche.

**Wochenlauf von Hand anstoßen** (z. B. nachdem das Rig von Hand eingeschaltet wurde), genau wie aus der crontab und
unabhängig vom Terminal:
`nohup sh -c "$(crontab -l | grep 'client.py.* wochenlauf' | sed -E 's/^([^ ]+ +){5}//')" >/dev/null 2>&1 &`,
Protokoll: `tail -f ~/angebotsfinder-mehrseiten-060/zustand/wochenlauf.log`. Läuft schon einer, tut der zweite nichts.
Ist das Rig diese Woche schon zweimal angefordert worden: `nohup env AF_RIG_ANFORDERN=1 sh -c …` (ab 0.9.36).

Einmal einrichten:
1. Rig-BIOS (ASRock H110 Pro BTC+: *Advanced → Chipset Configuration → Restore on AC/Power Loss*): **Power On**.
2. Auf dem Pi: `[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -t ed25519 -N '' -f ~/.ssh/id_ed25519` und
   `ssh-copy-id <rig-benutzer>@192.168.178.223`.
3. Auf dem Rig: `echo "$USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" | sudo tee /etc/sudoers.d/angebotsfinder-poweroff`,
   `sudo chmod 440 /etc/sudoers.d/angebotsfinder-poweroff`, `sudo visudo -c`.
4. Prüfen vom Pi (fährt nichts herunter): `ssh <rig-benutzer>@192.168.178.223 sudo -n -l /usr/bin/systemctl poweroff`
   muss den Pfad ausgeben, ohne nach einem Passwort zu fragen.
5. Heißt der Benutzer auf dem Rig nicht `user`: einmal `AF_RIG_SSH=<rig-benutzer>@192.168.178.223` vor den Startblock.
6. In Home Assistant die Steckdose in den Optionen der Integration wählen; die Steckdose normal **aus** lassen.

Das Rig wird **nur für den Wochenlauf** gebraucht. Der Prospektabruf Mo–Sa 06:40 und 18:40 läuft allein auf dem Pi
(lädt nur neue Prospekte ins Archiv) und braucht das Rig nicht.

Bekannte Grenze: Kaufland-Prospekte gelten Donnerstag bis Mittwoch. Der Sonntagslauf nimmt den Prospekt, der am Montag
gilt; der Prospekt ab Donnerstag kommt erst im nächsten Sonntagslauf in die Tabelle.

**Suchbegriffe:** Einmal je Woche fragt der Pi das Rig (Textmodell, ohne Bild) zu jedem angezeigten Artikel, unter
welchen Wörtern man ihn auf den Einkaufszettel schreibt: „Kerrygold Original“ → Butter, „M&M'S Peanut“ →
Schokolinsen, Schokodragees, Schokolade, „Kerrygold Extra“ → Streichfett (keine Butter). Die Begriffe stehen in der
Tabelle unter dem Artikel, in der CSV-Spalte „Suchbegriffe“ und gelten für Home Assistant und den Preisverlauf.
Gespeichert je Artikeltext in `zustand/rig/suchbegriffe.json`: Ein Artikel, der in einer späteren Woche wieder
auftaucht, behält seine Begriffe, auch wenn das Rig aus ist; gefragt werden nur neue Artikel (eine Woche: wenige Minuten).

**Preisverlauf** (`preisverlauf.html`): je Begriff das günstigste Angebot **jeder Kalenderwoche** (KW 49 · 30.11.–05.12.),
nicht je Tag – Prospektpreise gelten eine Woche. Wochen ohne Angebot stehen als „kein Angebot“ darin; dasselbe Angebot
mehrfach erfasst zählt einmal. Vollständig wird der Verlauf ab den Wochen, die der Wochenlauf ganz auswertet (frühere
Läufe waren Stichproben).

**Preisliste** (`preisliste.csv`, ab 0.9.15, neben der Angebotstabelle): je Begriff der typische Angebots-Grundpreis
(Median, €/kg bzw. €/l) aus allen Wochen der Datenbank, dazu der Normalpreis (aus Streichpreisen, wenn mindestens zwei
glaubhafte vorliegen). Gezählt werden nur Artikel, die genau das Produkt sind (Treffer ist das letzte Wort des
Artikelnamens, nichts mit „mit/oder/und“), mindestens zwei Angebote, Ausreißer (Faktor 3) weg. Home Assistant schätzt
damit die Gesamtkosten von Rezepten. Ab 0.9.18 zusätzlich je Begriff der günstigste Grundpreis der Wochen vor der
neuesten und in wie vielen Wochen es ihn gab: Home Assistant setzt „*“ vor Bestpreise.

**Neues Paket, fertige Woche (ab 0.9.18):** Ist die Woche schon vom Rig geprüft, behält ein neues Paket sie und schreibt
nur Tabelle, Datenbank, Preisverlauf und Preisliste neu – das Rig muss dafür nicht laufen. Neu auswerten:
`AF_NEU_AUSWERTEN=1` vor den Startblock.

Seitenauswahl: Standard 3 Angebotsseiten je Händler (über den Prospekt verteilt). Ganze Woche einmalig:
`AF_ALLE_SEITEN=1` vor den Startblock setzen. Dauerhaft alle Seiten:
`{"auswahl": {"modus": "alle"}}` in `~/angebotsfinder-mehrseiten-060/zustand/quellen-eigene.json`.

## Versionen

Jedes ausgelieferte Paket hat eine eigene Versionsnummer: `Angebotsfinder_0.8.5.zip`, danach 0.8.6 usw.
Startseite, Webansicht und Terminal zeigen Version und Paketkennung (z. B. „0.8.5 · Paket 1a2b3c4d“), daran ist
erkennbar, welches Paket gerade läuft. Jedes Paket wird in einen eigenen Ordner
`~/angebotsfinder-mehrseiten-060/<Version>-<Prüfsumme>` entpackt; `~/angebotsfinder-mehrseiten-060/aktuell` zeigt
immer auf das zuletzt gestartete Paket.

Der Datenordner `~/angebotsfinder-mehrseiten-060/zustand` (Prospektarchiv, Angebotsdatenbank, verwendete Seiten)
und die Jetson-Ordner behalten ihren Namen über alle Versionen, damit nichts verloren geht. Die interne Kennung
„0.6.0“ in Belegen und Statusdateien ist der Datenstand zwischen Pi und Jetson, nicht die Paketversion.

**Neues Paket = neuer Lauf.** Startet ein anderes Paket als das, das den vorhandenen Lauf begonnen hat, wird dieser
Lauf automatisch nach `zustand/fruehere-laeufe/` verschoben (wie bei „Andere Seiten auswählen“, aber seine Seiten
bleiben wählbar). Das neue Paket ruft die Prospekte neu ab und wählt neu aus. Derselbe Startblock ein zweites Mal
setzt dagegen den eigenen Lauf fort. (Bis 0.6.0 zeigte ein neues Paket ohne Neuauswahl-Anforderung den alten Lauf.)

## Start

1. `Angebotsfinder_<Version>.zip` herunterladen.
2. Den im Chat ausgegebenen Startblock auf dem Server-Pi als `user`, ohne `sudo`, einfügen.
3. Den angezeigten Upload-Link öffnen und die ZIP auswählen. Danach öffnet sich die Fortschrittsseite.
4. Der Start richtet den **wiederkehrenden Prospektabruf** ein (crontab des Benutzers, Mo–Sa 06:40 und 18:40,
   kein sudo nötig) und den **Wochenlauf** (sonntags ab 07:30, siehe oben) und ruft sofort die aktuellen Prospekte ab.
5. Die Seitenauswahl wird **vor** der Erkennung eingefroren (Standard: alle Angebotsseiten der Wochenprospekte,
   siehe `beschaffung/quellen.json` → `auswahl`). Danach laufen Rendern, OCR und lokale Nachprüfung.
6. Nach der Angebotstabelle startet die Bildprüfung: gegebenenfalls das SSH-/sudo-Passwort des Jetson im Terminal
   eingeben. Ab **FERTIG** (oder ERKENNUNG LÄUFT) darf das Terminal geschlossen werden. Den Startblock erneut
   ausführen setzt gespeicherte Arbeit fort.

Abruf ohne Erkennungslauf (z. B. zum Prüfen der Quellen):

```
python3 -I -B ~/angebotsfinder-mehrseiten-060/aktuell/beschaffung/woche.py --zustand ~/angebotsfinder-mehrseiten-060/zustand
python3 -I -B ~/angebotsfinder-mehrseiten-060/aktuell/beschaffung/zeitplan.py anzeigen
```

## Woher kommen die Seiten?

**Hauptquelle: die örtlichen Zeitungsbeilagen.** Der Pi lädt die öffentliche Ortsseite
<https://www.weekli.de/bleckede>. Sie verlinkt alle Prospekte, die in Bleckede als Beilage verteilt werden.
Jede Prospektseite nennt Händler, Markt mit Postleitzahl, Seitenzahl und Gültigkeit und bietet einen
Download-Knopf. Verwendet wird nur, was die Seite einem Besucher selbst anbietet:

1. Nur Prospekte der eingetragenen Händler (`namen`) für die Postleitzahlen unter `standort.plz`, gültig ab heute,
   ohne Sonderprospekte.
2. Zuerst das **Original-PDF** über den Download-Knopf: das Druck-PDF mit Vektorgrafik und Textebene
   (bei REWE stehen alle Artikel, Preise und Grundpreise exakt als Text darin, eine zweite, von der OCR
   unabhängige Lesart). Es wird nur verwendet, wenn es **vollständig** ist (Dateiende vorhanden, Seitenzahl
   wie angekündigt). Live zeigte sich: Beim ersten Abruf erzeugt das Portal die Datei erst und bricht nach
   etwa 45 s ab (REWE 34 S. ohne Bilder ab Seite 20, EDEKA 29 S. ab Seite 8, PENNY 50 S. und Lidl 78 S. ganz
   unlesbar). Spätere Abrufe lieferten dieselben Prospekte vollständig (PENNY 50 MB, REWE 33 MB, alle Seiten mit
   Bildern). Deshalb wird ein abgeschnittenes PDF nach 1 und nach 3 Minuten erneut geladen.
3. Erst wenn es dann noch unvollständig ist, werden die **Seitenbilder in 2200 px** geladen (je Seite eine
   JPEG-Datei, einzeln mit Wiederholung), unverändert unter `zustand/archiv/bilder/<Händler>/<Code>/` abgelegt und
   verlustfrei zu einem PDF gebündelt.
4. Bekannte Prospekte (gleicher Prospektcode) werden nicht erneut geladen.

**Soll-Liste:** Die öffentliche Ortsseite <https://www.kaufda.de/Bleckede> nennt unabhängig davon, welche Beilagen
es diese Woche mit wie vielen Seiten gibt. Je Händler steht im Abrufbericht unter `soll_abgleich`, ob alle erwarteten
Prospekte geladen wurden (`fehlend` = Seitenzahlen, die noch fehlen).

**Weitere Wege** (nur wenn die Ortsseite für einen Händler nichts liefert, z. B. ALDI Nord): der
händlerunabhängige Abruf ab den Händlerseiten. Händlerspezifisch sind nur Startadressen, erlaubte Hosts und
Erkennungswörter in `beschaffung/quellen.json`. ALDI Nord stellt seinen Wochenprospekt im iPaper-Viewer mit
„PDF herunterladen“ bereit; dieser Download (`GetPDF.ashx`) wird erkannt.

1. Startseite laden, Prospekt-/Handzettel-/Viewer-Links und eingebettete PDF-Adressen sammeln
   (HTML, eingebettetes JSON, JSON-Antworten), begrenzte Breitensuche nur über erlaubte HTTPS-Hosts.
2. Bevorzugt das **Original-PDF**. Gibt es nur Seitenbilder, wird die hochauflösendste Bildfolge geladen,
   unverändert archiviert und zusätzlich als PDF gebündelt.
3. Prüfung: lesbar, unverschlüsselt, Mindestseitenzahl, Händlername im Text (falls Text vorhanden),
   Gültigkeitszeitraum aus dem Prospekttext.
4. Ablage im Archiv nach Woche und Prüfsumme. Bekannte Prospekte werden nicht erneut verarbeitet.
5. **Seiten-Fingerabdruck** (normierter PDF-Text + Bild-Hash): Seiten, die einer früheren Woche
   entsprechen, gelten als unverändert und werden nicht erneut erkannt.
6. Neue Seiten werden als Auftrag abgelegt. Der Abruf läuft Mo–Sa zweimal täglich, damit auch
   später veröffentlichte Prospekte (z. B. REWE) erfasst werden.

**Eigene Startadressen:** Die Programmdateien sind per Prüfsumme geschützt. Zusätzliche Adressen (z. B. die
Handzettel-Seite eines bestimmten Markts oder ein Prospekt-PDF-Link) gehören in
`~/angebotsfinder-mehrseiten-060/zustand/quellen-eigene.json` und werden vor den mitgelieferten versucht:

```json
{"haendler": {"EDEKA": {"start": ["https://…/handzettel"], "hosts": ["beispiel-markt.de"]},
              "NETTO": {"aktiv": true}}}
```

**Abrufbericht:** `python3 -I -B ~/angebotsfinder-mehrseiten-060/aktuell/beschaffung/woche.py --zustand ~/angebotsfinder-mehrseiten-060/zustand --bericht`
zeigt je Händler Anfragen mit Status und Server, gefundene Prospekt-Kandidaten, übersprungene fremde Hosts und
abgelehnte PDFs. `--nur PENNY,ALDI_NORD` (ohne `--bericht`) ruft gezielt einzelne Händler ab.
Zugriffssperren (HTTP 403) werden protokolliert, aber nicht umgangen.

**Welche Prospekte:** Bevorzugt werden Wochen-/Aktionsprospekte. Sonderprospekte (Reisen, Tarife, Mobilfunk, Spielwaren,
Urlaub, Möbel/Küche …) werden nicht verwendet (je Händler mit `"ausschluss"` erweiterbar). Seitenbildfolgen müssen
mindestens 1200 px hoch sein, Vorschaubilder werden verworfen. Bis zu 3 Prospekte je Händler und Woche.

**Nur Angebotsseiten:** Vor der Auswahl zählt der Pi die gedruckten Preise je Seite (aus dem PDF-Text, sonst mit
einer einzelnen Schnell-OCR). Seiten mit weniger als 4 Preisen (Titel, Rezepte, Marken-, Coupon- und Serviceseiten)
werden übersprungen. Geprüft wird über den Prospekt verteilt, bis je Händler genug Angebotsseiten gefunden sind.
Ergebnis je Seite: `zustand/angebotsdichte.json`. Alle Aufträge der aktuellen Woche werden zusammengeführt
(Händler, die später veröffentlichen, kommen hinzu).

**Andere Seiten auswählen:** Knopf „Andere Seiten auswählen“ auf der Webseite (oder
`touch ~/angebotsfinder-mehrseiten-060/zustand/neue-auswahl-angefordert`), danach den Startblock erneut ausführen.
Der bisherige Lauf wird nach `zustand/fruehere-laeufe/` verschoben, seine Seiten gelten als verwendet und werden
nicht erneut gewählt. Archiv, Laufzeiten und OCR-Speicherpunkte bleiben erhalten. Auf dem Jetson wird ein
abgeschlossener eigener Auftrag nach `/var/lib/angebotsfinder-mehrseiten-060/fruehere/` verschoben, ein laufender
eigener Auftrag geordnet angehalten (Whisper-Wiederherstellung wie gewohnt). Modell-Speicherpunkte bleiben erhalten.

**Live-Stand (26.11.2026, aus der Entwicklungsumgebung):** Die weekli-Ortsseite Bleckede lieferte REWE (34 S.),
EDEKA (29 + 7 S.), PENNY (50 S.) und Lidl (43 + 36 + 78 S.) mit Markt 21354; die Seitenzahlen stimmen mit der kaufDA-Liste
überein. Ein vollständiger Probeabruf (`--nur REWE,PENNY`) archivierte beide als Original-PDF, Soll-Abgleich ohne Lücke. Die Seitenbilder (cdn.static-weekli.net) und das ALDI-PDF (cdn.ipaper.io) waren dort gesperrt und sind
erst auf dem Pi live erreichbar; dafür gibt es Testfälle mit nachgebildeten Seiten. REWE-, EDEKA- und Netto-Webseiten
sperren automatische Abrufe (403); das wird nicht umgangen, die Beilagen kommen über die Ortsseite.
Gelingt kein Abruf, greift der bisherige Weg (vorhandene Original-PDFs bzw. Upload über die Website).

**Anderer Ort:** In `zustand/quellen-eigene.json` z. B.
`{"standort": {"plz": ["21354", "21357"]}, "portale": {"weekli": {"url": "https://www.weekli.de/<ort>"}}}`.

## Angebotsdatenbank (für Speisepläne und Einkaufslisten)

Alle Artikel mit Preisen landen in `~/angebotsfinder-mehrseiten-060/zustand/angebote.db` (SQLite, bleibt über alle
Läufe erhalten) und als `angebote.csv`. Beides ist auch auf der Webseite herunterladbar. Je Datensatz: Woche, Händler,
Artikel, Variante, Menge, Preis, App-Preis, Streichpreis, Grundpreis, Gültigkeit, **Status** (`bestaetigt`/`offen`),
**Quelle** (`prospekt` = Prospekterkennung, `webseite` = Angebotsliste der Händler-Webseite), Prospektseite und Belegverweis.

Hauptweg ist die **Prospekterkennung** aus der PDF-Textebene (Quelle `prospekt_pdf`); für reine Bildprospekte
OCR, Zuordnung, Widerspruchsprüfung und Bildmodelle (Quelle `prospekt`). Standard ist die Stichprobe mit 3 Seiten je
Händler (`auswahl.modus = "stichprobe"`). Prospekte gibt es unabhängig davon, wie ein Händler
seine Webseite gestaltet.

Optional (standardmäßig aus) lassen sich die **Angebotslisten der Händler-Webseiten** als Gegencheck einschalten
(`{"webangebote": {"aktiv": true}}` in `zustand/quellen-eigene.json`). Fällt diese Quelle aus, ändert sich am Hauptweg nichts.

Der **Abgleich** bestätigt Prospekt-Datensätze, wenn Preis und Artikelname mit der Webseite übereinstimmen, und zählt
Webseiten-Angebote, die in der Prospekterkennung fehlen (Messgröße für Vollständigkeit auf echten Daten).

```
python3 -I -B ~/angebotsfinder-mehrseiten-060/aktuell/datenbank.py --zustand ~/angebotsfinder-mehrseiten-060/zustand statistik
python3 -I -B ~/angebotsfinder-mehrseiten-060/aktuell/datenbank.py --zustand ~/angebotsfinder-mehrseiten-060/zustand abgleich
python3 -I -B ~/angebotsfinder-mehrseiten-060/aktuell/datenbank.py --zustand ~/angebotsfinder-mehrseiten-060/zustand suche butter
python3 -I -B ~/angebotsfinder-mehrseiten-060/aktuell/datenbank.py --zustand ~/angebotsfinder-mehrseiten-060/zustand suche --nur-bestaetigt milch
```

**Nur normale Wochenprospekte:** Die Prospektart wird am Inhalt erkannt (Lebensmittelbegriffe und Grundpreise gegen
Reise-, Tarif-, Mobilfunk- und Spielwarenbegriffe), nicht am Dateinamen. Sonderprospekte werden beim Abruf abgelehnt und
auch aus dem Archiv nicht ausgewählt.

## Wie die Verfahren zusammenspielen

1. **Original und Geometrie:** Seitenbilder aus dem Original-PDF, native PDF-Texte mit Koordinaten (kein zweites OCR-Verfahren).
2. **OCR mit Wortpositionen:** PP-OCRv5 in 7 Ansichten je Seite, optional Tesseract-TSV in der Nachprüfung.
3. **Normalisierung (neu):** hochgestellte Cent-Ziffern werden mit der Euro-Ziffer zu einem Betrag zusammengesetzt
   („1.“ + „19“ → 1,19 € statt Scheinpreis 0,19 €), „-99“ → „-.99“, l/I/| in Mengen- und Grundpreisangaben,
   getrennt gelesene Wörter einer Zeile („ohne“ | „App 0.99“) werden für Rollenhinweise zusammen betrachtet.
4. **Layout und Beschreibungen:** Preisanker, Spalten, Trennlinien, Konturkästen; Beschreibungsblöcke aus OCR-Zeilen
   (inkl. kurzer Non-Food-Texte wie „Mistelzweig / mit Schleife“).
5. **Exklusive Zuordnung (neu):** alle großen Preisschilder einer Seite werden gemeinsam zugeordnet
   (jedes Schild höchstens einem Angebot, jede Beschreibung höchstens ein Hauptpreis und ein App-Preis).
   Bestätigt wird nur bei deutlichem Abstand zur zweitbesten Gesamtlösung. Mehrere Lesungen derselben
   Preisstelle zählen als ein Schild.
6. **Widerspruchsprüfung (neu):** u. a. mehrere Verkaufspreise ohne Variante, Streichpreis nicht höher,
   App-Preis nicht niedriger, freier Preis neben freier Beschreibung, Produkte ↔ Preise je Angebot.
   Jeder Widerspruch nimmt betroffene Freigaben zurück und nennt die Verfahren, die ihn klären können.
7. **Gezielte Nachprüfung:** lokale OCR-Stufen (Kontext, Detail, Kontrast) nur für offene Befunde.
   Bildmodelle: bei bis zu 12 Seiten Vollprüfung, darüber nur offene Befunde und Widersprüche
   (Wochenläufe mit allen Seiten würden sonst mehrere Tage GPU-Zeit benötigen).
8. **Abschluss:** ungelöste Fälle bleiben mit Rohbelegen offene Befunde. Es wird kein Preis erfunden.

Datenstruktur aller Zwischenergebnisse und Belege: `docs/DATENMODELL.md`.

## Website und Downloads

Fortschritt, Wartezustände, alle Seiten mit erkannten Preis-/Artikelbeziehungen, Varianten als eigene Zeilen,
**Widersprüche je Seite** und Diagnose-ZIP. Der Link auf der Webseite liefert die **Kurzdiagnose** (Berichte, Status,
Fehler mit Fundstelle `fehler.json`, Protokollenden, Abrufprotokoll, Seitenplan, Seitenbilder bis 25 MB; üblicherweise
wenige MB, zum Verschicken gedacht). Die **Vollversion** mit allen Seitenbildern, Ausschnitten, OCR-Speicherpunkten und
Quell-PDFs gibt es unter derselben Adresse mit `download-voll.zip` statt `download.zip` (bei vielen Seiten über 1 GB).
SSH-Verbindungsdaten und Passwörter gehören nicht zum Diagnoseexport.

## Laufzeit

Die Angebotstabelle aus der Textebene braucht auf dem Pi Sekunden je Seite. Nur reine Bildprospekte durchlaufen den
langsamen Bildweg. Mit der Auswahl „alle“ verarbeitet ein Lauf sämtliche Angebotsseiten der Woche (bei REWE, EDEKA, PENNY, Lidl
und ALDI Nord etwa 200–300 Seiten). OCR mit sieben Ansichten je Seite, lokale Nachprüfung und anschließend die zwei
Bildmodelle auf dem Jetson brauchen dafür viele Stunden; der Fortschritt steht auf der Webseite. Der Jetson-Auftrag
wird dateiweise übertragen und entpackt (Grenze 1,2 GB, der Jetson prüft vorher seinen freien Speicher).

## Nachtbetrieb

Unverändert gegenüber 0.5.9: Das Paperless-Fenster **01:55 bis 04:15 Uhr** (Europe/Berlin), weitere bekannte
Reservierungen und laufende Import-/Klassifikationsjobs haben Vorrang. GPU-Sperre und Whisper-Wiederherstellung
bleiben aktiv. Ollama und die beiden Modellrevisionen werden nicht aktualisiert.
Eigener Pi-Zustand: `~/angebotsfinder-mehrseiten-060/zustand/`. Eigene Jetson-Einheit:
`angebotsfinder-mehrseiten-060.service` mit Wiederaufnahmetimer.

## Was wurde geprüft – und was nicht

* 197 automatisierte Tests (156 aus 0.5.9 + 41 neue), alle bestanden. Darunter das Regressionsorakel mit
  35/35 Preisankern auf sechs echten Altseiten (PENNY, REWE, EDEKA).
* **Prüfstand** (`pruefstand/`): echte OCR- und Zuordnungskette auf synthetischen Prospektseiten mit
  exakt bekannter Referenz, inklusive eines zurückgehaltenen Seitensatzes, der nicht zur Entwicklung verwendet wurde.
  Ergebnisse und Grenzen: `pruefstand/ERGEBNIS.md`.
* **Nicht geprüft:** echte, neue Händlerprospekte (in der Entwicklungsumgebung nicht abrufbar), die Bildmodelle
  auf dem Jetson und der Live-Abruf der Händlerseiten. Ein bestandener Test oder ein guter Prüfstandswert ist
  kein Nachweis der Erkennungsquote auf echten Prospekten. Diese Messung ist der nächste Schritt (siehe unten).

### Echte Seiten messen

Für echte Seiten eine Referenz im Prüfstandformat anlegen (`pruefstand/referenz.json` als Vorlage:
je Angebot Region, Titel, Preise mit Rolle und Box) und auswerten:

```
python3 pruefstand/auswerten.py ~/angebotsfinder-mehrseiten-060/zustand/analysis.json referenz.json --json auswertung.json
```

Tests im entpackten Programmordner: `python3 -B -m unittest discover -s tests -v`.
