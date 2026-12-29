# Angebotsfinder 0.9.36 → 0.9.37

* **Suchbegriffe auch, wenn die Bildprüfung abbricht:** In der Nacht zum 29.12. fiel qwen3-vl auf dem Rig aus („timed out
  waiting for llama-server to start“). Damit entfielen auch die Suchbegriffe: ALDI 7 von 209 Artikeln, Kaufland 57 von 636.
  Jetzt werden sie trotzdem vergeben. Fällt das erste Modell auch dafür aus, übernimmt das nächste der Wochenprüfung,
  zuletzt qwen3.5:27b, falls es auf dem Rig liegt.
* Ein ausgefallenes Modell wird einmal neu geladen; danach werden nicht mehr alle übrigen Anfragen einzeln versucht.
* Der Grund eines Abbruchs steht auch in `zustand/rigcheck.log`.
* Bestätigt am Pi: Mit 0.9.35/0.9.36 kam das Original-PDF von Kaufland (636 Angebote), LIDL hat 369, ALDI 209.

# Angebotsfinder 0.9.35 → 0.9.36

* **LIDL 61 statt 338 Angebote, ALDI 5 statt rund 250** (Wochenlauf am Montag, 28.12.): Die Auswahl berücksichtigte nur
  Prospekte aus den letzten zwei Abrufwochen. ALDI und LIDL veröffentlichen zwei Wochen im Voraus; sonntags passte das,
  ab dem ersten Abruf am Montag fielen ihre Hauptseiten heraus. Ältere Aufträge zählen jetzt, solange der Prospekt gilt.
* `AF_RIG_ANFORDERN=1` vor einem von Hand gestarteten Wochenlauf: Das Rig darf öfter als zweimal je Woche angehen.

# Angebotsfinder 0.9.34 → 0.9.35

* **Kaufland KW53 ohne ein einziges Angebot:** Archiviert waren 100 Seiten ohne Text, vermutlich die Seitenbilder (auf
  dem Pi noch nicht nachgesehen). Bricht der Download des Original-PDFs dreimal ab, nimmt der Abruf sie als Ersatz; danach galt der Prospekt als bekannt, und das PDF wurde nie
  wieder versucht. Jetzt versucht jeder Abruf (Mo–Sa zweimal, sonntags stündlich) das Original-PDF erneut, solange der
  Prospekt gilt. Kommt es, ersetzt es die Bilder, und der nächste Wochenlauf wertet es aus.
* Zwischenspeicher von Prüfwerkzeugen (`.mypy_cache`, `.ruff_cache`) kommen nicht mehr ins Paket.

# Angebotsfinder 0.9.33 → 0.9.34

* **Jahreswechsel:** ALDI „28.12. – 2.1.“ wurde als 28.12.2025 bis 2.1.2026 gelesen, galt als abgelaufen und fehlte in der
  Wochentabelle KW53 ganz. Ohne Jahreszahl gilt jetzt das Jahr, das dem Abruftag am nächsten liegt. Schon falsch
  gespeicherte Prospekte werden beim Lesen berichtigt; der nächste Wochenlauf wertet sie als neuen Prospekt aus.
* **Suchbegriffe vom Rig:** Die Anweisung verbietet Zutaten und Füllungen als Suchbegriff.
* `pruefstand/abgleich_daten.py` sammelt auf dem Pi die Daten, um den Abgleich an der echten Liste zu messen.

# Home-Assistant-Integration 0.14.0 → 0.14.1

Gemeldet: „Rinderhackfleisch“ fand REWE „Börekstangen“. Durchgesehen an der echten Wochentabelle vom 28.12. (1016
Angebote) mit 179 üblichen Einträgen: 137 falsche oder unpassende Zuordnungen fallen weg.

Ursache: EDEKA, REWE und PENNY schreiben die ganze Beschreibung in den Artikelnamen („Börekstangen Strudelteigrolle,
gefüllt mit Rinderhackfleisch, je St.“). Der Weg für zusammengesetzte Einträge (Rind + Hackfleisch) übersprang die Prüfung
auf Zutaten. Das Rig hatte den Artikel richtig als „Börek“ eingeordnet, aber seine Suchbegriffe ergänzten nur Treffer.

* **Das Rig prüft mit:** Bei bekannten Begriffen muss ein Suchbegriff vom Rig das Gesuchte nennen. „Paprika“ findet
  keine Chio Tortillas mehr, „Eier“ kein Dessert-Ei, „Möhren“ keine Petersilienwurzeln, „Tomaten“ keinen Kaffeevollautomaten,
  „Zitronen“ keine kleinen Kuchen. Nicht für Marken („Hanuta“) und nicht ohne Suchbegriffe.
* **Zutaten, Füllungen, Geschmacksrichtungen, Gerichte, Feuerwerk** (Batterien, Kerzen, Erbsen) zählen nicht.
* **Gemischtes Hack** ist kein Rinderhack.
* **Mehr richtige Treffer:** „Rin der-Hackfleisch“ (Zeilenumbruch im PDF) wird erkannt; kleine Tippfehler in langen Wörtern
  („Back-Cammenbert“, „Ferro“) auch.
* **Günstigstes Angebot:** Bestätigte Zeilen gehen vor unsicheren. Fehlt der Grundpreis, wird er aus der Packungsgröße
  berechnet. „Nutella“ zeigte Lidl 5,79 (825 g) statt EDEKA 4,99, App 3,99 (750 g).
* Neue Begriffe: Bohnen, Erbsen, Kichererbsen, Handschuhe, Kuchen. Hartkäse ist kein Parmesan, Milchreis kein Reis,
  „Dessert“ kein Pudding.

# Home-Assistant-Integration 0.13.2 → 0.14.0

Alle vier Stufen der Integration Quality Scale (Stand je Regel in `quality_scale.yaml`), geprüft gegen Home Assistant
2026.12.3. **Braucht Home Assistant ab 2026.12.** Entitäten, IDs, Attribute, Aktionen und gespeicherte Daten bleiben.

Behoben:

* **Abgelaufene Cookidoo-Anmeldung:** Das Erneuern rief eine Funktion auf, die es in der Cookidoo-Bibliothek von Home
  Assistant 2026.12 nicht gibt, und scheiterte deshalb immer. Einträge pausierten dann, bis die Cookidoo-Integration
  sich selbst neu anmeldete.
* **Leere Angebotstabelle** (0 Bytes, etwa weil der Pi gerade schreibt) gilt als unlesbar. Bisher wären alle „W:“-Einträge
  und Angebote von der Einkaufsliste verschwunden. Eine Tabelle nur mit Kopfzeile heißt weiter „keine Angebote“.
* **„Konfigurieren“ löschte die Rezeptlisten**, wenn die Cookidoo-Integration gerade nicht lief, und gewählte Listen,
  die Cookidoo gerade nicht lieferte. Beides bleibt jetzt; solche Listen stehen mit „zurzeit nicht lesbar“ zur Auswahl.
* **Andere Einkaufsliste gewählt:** Alle Wünsche galten auf der neuen Liste als abgehakt und kamen für die laufenden
  Angebote nicht darauf.
* **Preis 0** in der Tabelle brach den Abgleich ab (Division durch null), ebenso eine Antwort zum Rig, die kein Objekt ist.
* Neue Einträge nicht zurücklesbar: Der Abgleich brach ab, ohne sich die geschriebenen Einträge zu merken. Er erkennt sie
  jetzt wieder, auch wenn sich das Angebot inzwischen geändert hat oder sie abgehakt sind.
* **Änderungen von Hand während des Abgleichs** (das Rechnen dauert auf dem Pi bis zu einer Minute) gelten: Umbenannte,
  abgehakte oder gelöschte Einträge werden nicht mehr überschrieben, entfernt oder noch einmal gekauft.
* **Einkaufsliste mitten im Schreiben nicht verfügbar** (Cookidoo) oder noch ohne Einträge („unbekannt“): Home Assistant
  überspringt solche Listen ohne Fehler. Das galt als geschrieben; jetzt holt es der nächste Abgleich nach.
* **Neu laden während eines Abgleichs:** Der alte und der neue Abgleich schrieben beide, Einträge standen doppelt da.
  Begonnenes Schreiben wird jetzt zu Ende gebracht und gemerkt, danach schreibt nur der neu geladene Eintrag.
* Wunsch gelöscht und gleich wieder angelegt: Sein Eintrag wurde entfernt und galt danach als abgehakt.
* **Steckdose des Rigs:** Meldete sie beim Einschalten einen Fehler, ging aber doch an, oder startete Home Assistant in
  dem Moment neu, blieb sie für immer an.
* Fehlermeldungen zeigen die Adresse der Tabelle nicht mehr (sie enthält den Schlüssel).

Neu und geändert:

* **Neu konfigurieren:** Adresse, Wunschliste und Einkaufsliste ändern, ohne neu einzurichten. Sie stehen nicht mehr
  unter „Konfigurieren“; bestehende Einträge werden beim ersten Start umgestellt.
* **Kein Feld „Abgleich alle … Minuten“ mehr** (Regel „appropriate-polling“): Es gelten 15 Minuten, ein früher
  eingestellter Wert bleibt.
* **Reparaturhinweis**, wenn eine gewählte Liste, KI-Aufgabe oder Steckdose nicht mehr existiert. **Diagnosedaten** ohne
  Schlüssel und ohne Listeneinträge. **Eigenes Symbol** in `brand/`.
* Namen, Symbole und Fehlermeldungen übersetzt (Deutsch, Englisch). „Wünsche im Angebot“ ist vor dem ersten Abgleich
  „unbekannt“ statt 0. Der Zeitpunkt `stand` wird nicht mehr in der Datenbank aufgezeichnet.
* Beim Löschen verschwindet auch der Ordner mit der Angebotsdatenbank unter `/tmp`. Neu angelegt ist er nur für Home Assistant lesbar.
* Alles mit Typangaben; `abgleich.py` und `angebotsdatei.py` auch in `angebote/einkauf` (gleiches Verhalten, auf 900
  erzeugten Angeboten verglichen). Der Rechenprozess liegt in `rechner.py`. Tests: 89 mit echtem Home Assistant.

# Angebotsfinder 0.9.32 → 0.9.33

Seitenblick in der Sonntagsprüfung. Ergebnis der Messung vom 22.12. auf 146 Referenzseiten: Mit beiden Modellen
(qwen3-vl:32b-instruct, gemma4:31b) bestätigt der Seitenblick zusammen mit der Sonntagsregel 405 statt 388 von 409
richtigen offenen Zeilen. qwen3-vl braucht 10,6 s je Seite, gemma4 83 s. Zwei der sieben falschen offenen Zeilen
bestätigten beide Modelle, die anderen fünf beantworteten sie mit der richtigen Beschreibung. Nach den Seitenbildern
sind die zwei bestätigten „ab“-Preise, deren Beschreibung selbst einen anderen Preis nennt (PENNY „ab 1.99“ neben
„Weihnachtsbaum-Deko … je Stück/Set 2.99“, „ab 6.99“ neben „Kleiderständer … je Stück 14.99“). Solche Zeilen gibt die
Sonntagsprüfung gar nicht ans Rig. Die Auswertung listet die falschen Zeilen jetzt einzeln auf, damit das am Pi
nachprüfbar ist.

* **Seitenblick nach der Bildprüfung:** Seiten, auf denen nach der Bildprüfung noch Zeilen nur wegen der Lage offen
  sind, gehen als ganze Seite ans Rig, genau wie in der Messung. Eine Zeile wird bestätigt, wenn beide Modelle zu ihrem
  Preis die eigene Beschreibung nennen. Erst fragt das schnellere Modell; das zweite sieht nur die Seiten, auf denen
  das erste etwas bestätigt hat. Nicht für Zeilen, bei denen die Bildprüfung einhellig einen anderen Artikel sieht.
* **Eingeschaltet nur nach Messung:** Die Seitenblick-Auswertung rechnet bei jedem Paketstart nach, ob das Modellpaar
  auf den Referenzseiten zusammen mit der Sonntagsregel eine falsche Zeile zusätzlich bestätigen würde, und zählt
  Gegenproben (Beschreibung einer Zeile mit dem Preis der nächsten). Eingeschaltet wird nur ohne zusätzliche falsche
  Bestätigung und mit höchstens 2 % bestätigten Gegenproben (95-%-Obergrenze). Neu in `auswertung.txt`: der Abschnitt
  „Seitenblick in der Sonntagsprüfung“ und die falschen offenen Zeilen einzeln. Startblock: `AF_RIG_SEITENBLICK_WOCHE=0`
  schaltet ab, `=1` ein.
* **Rig-Auswertung:** speichert je offene Zeile das Urteil der Sonntagsregel und ob alle Modelle dieselbe andere
  Beschreibung sehen. Die Seitenblick-Regel braucht das.
* Antworten bleiben gespeichert (`zustand/rig/woche/seitenblick-<Modell>.jsonl`). Fällt das Rig aus, setzt der nächste
  Wochenlauf fort. Jeder andere Fehler lässt die Tabelle so, wie die Bildprüfung sie geschrieben hat.
* Die Meldung nach der Sonntagsprüfung nennt die Zahl der Zeilen, die der Seitenblick bestätigt hat.

# Angebotsfinder 0.9.31 → 0.9.32

Seitenblick als Messung. Die Bildprüfung fragt je Zeile an einem kleinen Ausschnitt, ob Preis und Beschreibung
zusammengehören. Damit kann das Rig eine falsche Zuordnung ablehnen, aber nicht die richtige finden (REWE KW52 S. 30:
„0 von 3 bestätigen“, die Zeilen blieben „bitte prüfen“). Neu ist eine Messung mit der ganzen Seite.

* **Ganze Seite mit Nummern und Buchstaben:** Jeder große Preis der Textebene bekommt einen magentafarbenen Rahmen mit
  Nummer, auch durchgestrichene. Jede Beschreibung (eigene, benachbarte und solche ohne Preis) bekommt einen blauen
  Rahmen mit Buchstaben. Das Modell antwortet je Nummer mit Buchstabe, S oder X; Ollama erzwingt das Antwortformat.
* **Auswertung gegen die Referenzseiten** (`zustand/rig/seitenblick/auswertung.txt`): Bestätigungen und Korrekturen
  getrennt nach richtigen und falschen offenen Zeilen des Lesers, die durch die Rechenprobe bestätigten Zeilen als
  Kontrolle, Fehlerquote aller Paare mit 95-%-Obergrenze, beide Modelle zusammen und der Vergleich mit der
  Sonntagsregel. Dazu je Seite jede Abweichung vom Leser.
* Start: `AF_RIG_MESSUNG=1 AF_RIG_SEITENBLICK=1` im Startblock. Die Seitenbilder entstehen einmal auf dem Pi (rund
  70 MB). Antworten werden gespeichert, und nach einer Unterbrechung geht es weiter. Das Rig wird wie bei der Messung ein-
  und ausgeschaltet.
* Nur Messung: Die Wochentabelle und die Sonntagsprüfung ändern sich nicht.

# Angebotsfinder 0.9.30 → 0.9.31

Befund aus der Wochentabelle KW52, REWE S. 30. Bei 5 von 11 Angeboten war die Zuordnung falsch, darunter „Billiger
wird’s nicht!“ für 7,99 und das Impressum („REWE Markt GmbH, Domstr. 20 …“) für 7,99. Die Ursache steht im PDF:
REWE streicht den alten Preis mit einer **schrägen** roten Linie durch. Der Leser kannte nur waagerechte Linien. Deshalb
galten die alten Preise „7.99“ (über Aktion 5,99) und „8.99“ (über Aktion 7,99) als eigene Angebote, und die Preise
der Seite rutschten um eine Stelle weiter: Die Wandleuchte bekam 8,99, die Karaffen 7,99, das Partyspiel 17,99 und das
Impressum 7,99. Die Bildprüfung hatte richtig widersprochen; die Zeilen standen aber als „bitte prüfen“ in der Tabelle.

* **Schräg durchgestrichene Preise sind Streichpreise:** Eine dünne schräge Linie, die den Betrag in der Breite deckt
  und durch seine Mitte läuft, gilt als Durchstreichung. Auf REWE S. 30 stimmen damit alle 11 Angebote, mit den
  Streichpreisen dazu.
* **Impressum und Vertragstexte sind keine Beschreibung:** „Namen und Anschrift“, „Partnermärkte“, „zertifiziert
  durch DE-ÖKO-…“, „Vertragspartner“, „Preisverzeichnis“, „Sitz der Gesellschaft“ und Firmenname mit Postleitzahl und Ort
  gelten wie das übrige Kleingedruckte als rechtlicher Text. Dadurch stimmt auch Lidl KW50 S. 69 (Fotokalender 15,99
  statt „Entdecke weitere Fotoprodukte …“).
* Alle von Hand geprüften Referenzseiten ergeben dasselbe wie mit 0.9.30. In neun Prospekten (rund 22 000 Angebote)
  ändern sich nur REWE S. 30, Lidl S. 69 und Lidl S. 37. Auf Lidl S. 37 bleibt die Zuordnung falsch, denn der Artikel
  „Starter Paket“ steht nur im Bild; die 1,99 bekommt dort einen anderen Satz aus dem Kleingedruckten.
* Die geprüfte Woche bleibt beim Paketwechsel stehen. Die Änderung wirkt ab dem nächsten Wochenlauf (Sonntag).

# Angebotsfinder 0.9.29 → 0.9.30

Befund aus der Messung vom 21.12. (Ollama jetzt über CUDA): gemma4:31b bestätigt allein 386 der 409 richtigen offenen
Zeilen auf den Referenzseiten, qwen3.5:27b 372. Das Paar, das sonntags prüft, bestätigt zusammen aber nur 364, weil
jedes Modell jede Frage bestehen muss. Von den 45 nicht bestätigten Zeilen scheitern 16 nur an der Gegenfrage
(Beschreibung → Preis) eines der beiden Modelle. Bei einer Zeile war die Ablehnung sogar falsch: PENNY 4,44 € (App
3,99 €), beide Modelle nannten 3,99 €. Ob eine lockerere Regel sicher ist, ließ sich bisher nicht messen: Unter den
offenen Referenzzeilen sind nur 5 falsch zugeordnet.

* **Eigener App-Preis zählt in der Gegenfrage:** Nennt ein Modell zur Beschreibung den App-Preis der Zeile, ist das
  kein fremder Preis mehr. Gilt sonntags und in der Messung. Die Fragen bleiben gleich, gespeicherte Antworten gelten.
* **Gegenproben ohne Rig-Zeit:** Die Auswertung baut aus den vorhandenen Antworten künstlich falsche Zeilen. Dafür
  verbindet sie die Beschreibung einer richtigen Zeile mit dem Preis einer Nachbarzeile derselben Seite, auf den
  Referenzseiten 413 Stück. Zählt ein Modell eine solche Zeile als bestätigt, würde es auch eine echte
  Fehlzuordnung durchlassen. Statt 5 echter Fehler gibt es damit über 400 Prüffälle.
* **Sonntagsregeln nach Messung:** Die Auswertung rechnet für jedes Paar und jede Dreiergruppe fertig gemessener Modelle
  aus verschiedenen Familien drei Regeln durch:
  * „jedes Modell alle Fragen“ (bisher),
  * „jedes Modell beide Preisfragen, Gegenfrage bei einem“,
  * „zwei von drei Modellen alle Fragen“.

  Sonntags gilt die Regel, die die meisten richtigen Zeilen bestätigt. Bedingungen: höchstens 1 % echte Fehler, und
  von den Gegenproben höchstens 2 % bestätigt (95-%-Obergrenze), immer mit mindestens zwei Modellen. Ohne solche
  Werte bleibt es beim bisherigen Paar mit strenger Regel. Steht die Wahl in `auswertung.txt`, ist sie mit „→“
  markiert. `AF_RIG_PRUEFMODELLE` und `AF_RIG_PRUEFREGEL` legen Modelle und Regel von Hand fest.
* **Sonntags fragt jedes Modell nur, was die Entscheidung noch ändern kann:** Bei „zwei von drei“ fragen die ersten
  beiden Modelle alle Zeilen und das dritte nur die Zeilen, bei denen sie uneinig sind. Bei „Gegenfrage bei einem“
  fragt das zweite Modell alle Zeilen, deren Preisfragen das erste bestanden hat.
* `nicht_bestaetigt.txt` zählt nach der gewählten Regel. In `auswertung.txt` stehen fertig gemessene Paare jetzt bei
  den Sonntagsregeln; unter „Paar“ erscheinen nur noch teilweise gemessene.
* Rig (Hinweis, keine Programmänderung): Ollama 0.40 rechnet sonst über Vulkan, wenn der CUDA-Treiber beim Start noch
  nicht bereit ist. Auf dem Rig brach das am 21.12. mit „vk::Queue::submit: ErrorDeviceLost“ ab und die Grafikkarte
  blieb hängen. Die systemd-Ergänzung `/etc/systemd/system/ollama.service.d/zz-cuda.conf` behebt das: Sie lädt
  `nvidia-uvm`, wartet auf `nvidia-smi` und setzt `OLLAMA_VULKAN=0`. Seitdem läuft Ollama auf allen vier Karten über
  CUDA, und qwen3.5:27b braucht 2,9 s statt 4,0 s je Antwort.

# Angebotsfinder 0.9.28 → 0.9.29

Befund aus der Rig-Messung vom 21.12.: qwen3.5:27b brach nach 1520 von 2036 Antworten ab. Ollama meldete erst
„llama-server process has terminated: error loading model: vk::Queue::s…“ und danach bei jedem Versuch „timed out
waiting for llama-server to start“. Laut Ollama-Protokoll rechnet Ollama auf dem Rig über Vulkan
(`library=Vulkan`), nicht über CUDA. In der Prüfung der Wochentabelle am Sonntag hätte derselbe Ausfall jede
übrige Frage der Woche als „ungültige Antwort“ gespeichert. Die stündlichen Wiederholungen hätten diese gespeicherten
Antworten übernommen und nichts mehr gefragt: Die Zeilen wären für die ganze Woche unbestätigt geblieben.

* **Ausfall des Rigs ist keine Antwort mehr:** HTTP-Fehler außer 400 (llama-server abgestürzt, 5xx) und „dreimal keine
  Antwort“ speichert die Wochenprüfung nicht. Sie entlädt das Modell, wartet eine Minute und stellt dieselbe Frage
  noch einmal. Fällt das Modell wieder aus, hält sie an. Die bisherigen Antworten bleiben gespeichert, und der
  nächste stündliche Wochenlauf fragt die übrigen. Hat der Wochenlauf das Rig eingeschaltet, fährt er es dazwischen
  herunter und eine Stunde später wieder hoch. Ein Rig, das von Hand eingeschaltet wurde, bleibt an.
* HTTP 400 („Failed to load image“, nach dem PNG-Versuch) und unlesbare Antworten hängen an Bild und Frage. Sie
  werden weiter als ungültig gespeichert.
* Bis 0.9.28 gespeicherte Ausfälle in der Wochenprüfung werden beim nächsten Lauf neu gefragt.

# Angebotsfinder 0.9.27 → 0.9.28

Befund aus `rig/nicht_bestaetigt.txt` (21.12.) und den Ausschnitten der Referenzseiten: Bei 24 der 54 richtigen
Zeilen, die das Paar gemma4 + qwen3.5 nicht bestätigt, war die richtige Antwort gar nicht im Bild. Bei 19 fehlte die
richtige Beschreibung im Preisbild, bei 17 der richtige Preis im Namensbild (16 davon REWE, 5 PENNY, 3 EDEKA). Bei 49
der 54 fehlte mindestens eine der Antwortmöglichkeiten. Der Ausschnitt nahm nur Beschreibungen bzw. Preise bis zum
Vierfachen der Höhe des markierten Kastens auf; auf den REWE-Fleischseiten steht der Preis aber 170–200 pt neben
seinem Text. Die Modelle wählten dann die sichtbare Nachbarbeschreibung, lasen „Aktion“ oder antworteten „keine passt“.

* **Auf dem Rig steht jede Antwortmöglichkeit im Bild:** alle Beschreibungen der Preisfrage im Preisbild, alle Preise
  der Namensfrage im Namensbild. Gilt für die Messung und für die Prüfung der Wochentabelle am Sonntag. Die Modelle
  sehen damit auch das Muster der Seite (Text links, Preis rechts usw.).
* **Große Ausschnitte bleiben lesbar:** Sie werden nicht stärker als auf das Doppelte der PDF-Größe verkleinert
  (8-pt-Schrift rund 16 Bildpunkte hoch); dafür bis 1344 statt 896 Bildpunkte lange Kante. Kleine Ausschnitte bleiben
  Bildpunkt für Bildpunkt gleich, ihre gespeicherten Antworten gelten weiter.
* Auf den Referenzseiten bekommen 1293 von 2036 Fragen ein neues Bild; die Messung fragt nur diese neu (gemma4 +
  qwen3.5 zusammen grob 3,5 Stunden). Der Jetson-Weg bleibt unverändert.

# Angebotsfinder 0.9.26 → 0.9.27

Ergebnis der Messung vom 21.12. (mit PNG-Ausweichweg aus 0.9.26 jetzt alle Modelle auf denselben 409 richtigen offenen
Zeilen): gemma4:31b bestätigt allein 373, qwen3-vl:32b-instruct 368 (aber 1 der 5 falschen), qwen3.5:27b 363,
qwen3.5:27b-q8_0 358. Sonntags prüft weiter das Paar gemma4:31b + qwen3.5:27b: 355 von 409 bestätigt, keine falsche
(30.11.: 349). 54 richtige Zeilen bleiben unbestätigt; die schwächste Frage ist n1 (welcher Preis gehört zur
Beschreibung, 86 % Treffer gegen 93–95 % bei den Preisfragen).

* **Neu: `zustand/rig/nicht_bestaetigt.txt`.** Für jede richtige offene Zeile, die die Sonntagsmodelle nicht
  bestätigen, die Antwort jedes Modells auf jede Frage: angenommen, oder welche andere Beschreibung bzw. welchen anderen
  Preis es gewählt hat, dazu die freie Lesung (l1), Status und Gründe des Lesers, Bildnamen und Prospekt. Vorne die
  Zählung: welches Modell ablehnt (nur eins oder beide), welche Frage, nach Händler, Status und Grund. Außerdem die
  laut Referenz falschen Zeilen und ob das Paar sie bestätigt. Wird bei jedem Paketstart aus den gespeicherten Antworten
  neu gerechnet; das Rig muss dafür nicht laufen. Grundlage, um die Bildausschnitte gezielt zu verbessern.
* **Korrektur zu 0.9.26:** Ollama lehnt nicht jedes Bild ab, sondern nur rund 17 bestimmte Ausschnitte (2036 Fragen),
  und zwar bei allen Modellen, auch bei qwen3-vl (Auswertung: „davon 17 ungültig“). Ein paar davon folgten direkt
  aufeinander, deshalb brachen gemma4 und qwen3.5 nach fünf Ablehnungen in Folge ab. Ollama auf dem Rig hat sich nicht
  geändert. Mit dem PNG-Ausweichweg haben gemma4 und qwen3.5 jetzt keine ungültige Antwort mehr.

# Angebotsfinder 0.9.25 → 0.9.26

Befund vom 21.12. (Ollama-Protokoll des Rigs): Ollama 0.40.19 lehnt für gemma4:31b und qwen3.5:27b jedes Bild ab:
„failed to decode buffer as either image/audio/video“. Diese Modelle laufen in Ollama über llama.cpp, und dessen neuer
Bildleser kann unsere JPEG-Ausschnitte nicht öffnen. Die Ausschnitte schreibt MuPDF als progressives JPEG; ob genau das
der Grund ist, ist nicht geprüft. qwen3-vl läuft über Ollamas eigenen Weg und liest dieselben Bilder. Am 20.12. morgens
hatten gemma4 und qwen3.5 die Wochentabelle noch geprüft; Ollama auf dem Rig hat sich also dazwischen geändert.

* **Lehnt ein Modell ein JPEG ab, bekommt es dasselbe Bild als PNG**, verlustfrei aus dem JPEG umgewandelt (gleiche
  Bildpunkte), und ab dann gleich PNG. Gilt für die Messung und für die Prüfung der Wochentabelle am Sonntag: Dort
  hätte sonst qwen3.5:27b-q8_0 (ebenfalls llama.cpp) keine Zeile bestätigt. Gespeicherte Antworten bleiben gültig.
* **Korrektur zu meiner Vermutung vom 20.12.:** Das Rig ist am Abend sehr wohl hochgefahren. Die Messung fand es um
  21:50, beide Modelle brachen nach fünf abgelehnten Bildern ab, und der Pi fuhr das Rig um 21:55 wieder herunter.
  Die BIOS-Einstellung war nicht der Grund.

# Angebotsfinder 0.9.24 → 0.9.25

* **Jede Rig-Messung darf das Rig einschalten.** Die Anforderungen der Messung zählten je Tag, höchstens zwei. Am
  20.12. waren die nach den Messungen von 13:40 und 16:45 verbraucht; die dritte Messung am Abend meldete „Rig diese
  Woche schon 2-mal angefordert“ und wartete auf ein Rig, das niemand einschaltete. Jetzt hat jeder Start der Messung
  einen eigenen Zähler. Die Grenze schützt den stündlichen Wochenlauf vor Ein-Aus-Pendeln; Messungen startet nur der
  Startblock von Hand.

# Angebotsfinder 0.9.23 → 0.9.24

Befund aus der Messung vom 20.12. abends (gemma4:31b und qwen3.5:27b sollten ihre fehlenden Fragen nachholen):

* **Eine abgelehnte Bildfrage bricht kein Modell mehr ab.** Beide Modelle galten nach der ersten Anfrage als
  „abgebrochen – HTTP 400: Failed to load image or audio file“. Ollama lehnte nur dieses eine Bild ab; dieselbe
  Ablehnung bei einer späteren Frage wurde schon bisher als ungültige Antwort gespeichert, bei der ersten Frage eines
  Laufs aber als Ladefehler des Modells gewertet. Jetzt bricht ein Modell erst nach fünf Ablehnungen in Folge ab
  (z. B. ein Modell ohne Bildverarbeitung). Zeitgrenze für das Laden und die Prüfung des Grafikspeichers gelten für die
  erste echte Antwort.
* **Ungültige Antworten in der Auswertung:** je Modell Anzahl, häufigster Fehler und die betroffenen Bilder
  („davon 3 ungültig (häufigster Fehler, 3×: HTTP 400 …; Bilder r0123-p.jpg, …)“). Gespeicherte Antworten nennen dafür
  ab jetzt ihr Bild.
* Ergebnis qwen3-vl:32b-instruct (mit vier Karten ganz im Grafikspeicher, 3,9 s je Antwort): bestätigt 368 von 409
  richtigen offenen Zeilen, aber 1 der 5 falschen. Das Paar qwen3-vl + qwen3.5:27b-q8_0 bestätigt 352 von 409, keine
  falsche (30.11. gemma4 + qwen3.5: 349). Größere Modelle bringen also kaum etwas.

# Angebotsfinder 0.9.22 → 0.9.23

Befund aus der neu gerechneten Auswertung vom 20.12.:

* **Nie zwei Fassungen desselben Modells als Paar.** Mit 0.9.22 hätte der Pi sonntags qwen3.5:27b + qwen3.5:27b-q8_0
  gewählt (307 gemeinsame Bestätigungen). Das ist dasselbe Modell, einmal genauer gespeichert; es irrt an denselben
  Stellen, und die zweite Meinung wäre keine. Paare und die Ersatzwahl aus Einzelmodellen nehmen jetzt nur Modelle
  verschiedener Familien (Name vor dem Doppelpunkt: qwen3.5, gemma4, qwen3-vl, mistral-small3.2).
* **Korrektur zu 0.9.22:** Dort stand, eine Referenzseite mehr im Archiv habe die Aufgabennummern verschoben. Das
  Archiv ist unverändert. Wahrscheinlich erkennt der Pi seit den Lesekorrekturen vom 30.11. auf den Referenzseiten ein
  Angebot mehr (601 statt 600, auf 145 statt 144 Seiten), und der Plan wird bei jeder Änderung an Leser oder Messung
  neu gebaut. Dabei haben sich bei rund 330 Fragen Bildausschnitt oder Wortlaut geändert. Die alten Antworten von
  gemma4:31b, qwen3.5:27b und mistral-small3.2:24b passen deshalb nur noch zu 347 der 409 richtigen offenen Zeilen.
* **Folge:** Unter 90 % der offenen Zeilen gilt ein Modell als nicht fertig gemessen. Ohne Nachmessung würde der Pi
  sonntags nur qwen3.5:27b-q8_0 allein nehmen. Werden gemma4:31b und qwen3.5:27b mit `AF_RIG_MODELLE` erneut gemessen,
  fragt die Messung nur die fehlenden Fragen (gemma4 etwa 25 Minuten, qwen3.5 etwa 15 Minuten).
* Stand 20.12. auf den gemeinsamen 347 richtigen offenen Zeilen: gemma4:31b 314, qwen3.5:27b 308, mistral-small3.2 280
  (1 falsch); Paare gemma4 + q8 302, qwen3.5 + gemma4 301. Ein größeres Kontextfenster hilft nicht: jede Frage ist ein
  Ausschnitt mit rund 1000 Tokens, `num_ctx` 4096 reicht.

# Angebotsfinder 0.9.21 → 0.9.22

Befund aus der Messung vom 20.12. (qwen3.5:27b-q8_0 neu, qwen3-vl:32b-instruct erneut versucht):

* **Auswertung ordnete alte Antworten fremden Aufgaben zu.** Seit dem 30.11. liegt eine Referenzseite mehr im Archiv
  des Pi (145 statt 144, 601 statt 600 Angebote). Die Aufgaben sind durchnummeriert, die Nummern dahinter haben sich
  verschoben, und die Auswertung suchte Antworten über diese Nummer. Gemma4, qwen3.5 und mistral sahen dadurch deutlich
  schlechter aus (qwen3.5:27b p1 83,9 % statt 91,8 %), die neu gemessene q8-Fassung nicht. Jetzt werden Antworten über
  Bild und Frage zugeordnet (eine Antwort unter anderer Nummer wird gefunden, wenn Bild und Frage gleich sind). Die
  Messung fragt solche Antworten auch nicht neu.
* **Auswertung bei jedem Paketstart neu**, auch ohne Rig („RIG-AUSWERTUNG ERNEUERT: …“). So ist die Modellwahl für
  Sonntag gleich nach dem Update richtig.
* **Sonntags das beste Paar:** Die Wochenprüfung bestätigt nur, was beide Modelle bestätigen. Der Pi wählt deshalb das
  Paar mit den meisten gemeinsamen Bestätigungen (höchstens 1 % falsch) statt der zwei besten Einzelmodelle; bei
  Gleichstand das Paar der besseren Einzelmodelle.
* **Beschädigter Download wird wiederholt:** qwen3-vl:32b-instruct scheiterte am 20.12. mit „digest mismatch, file must
  be downloaded again“. Ollama verwirft die Datei; die Messung lädt jetzt bis zu fünfmal neu, statt das Modell als
  „nicht geladen“ zu überspringen.
* Erstes Ergebnis q8: qwen3.5:27b-q8_0 bestätigt 358 von 409 richtigen offenen Zeilen (qwen3.5:27b am 30.11.: 357),
  keine falsch, 3,9 s je Antwort, ganz im Grafikspeicher. Die genauere Fassung bringt allein also kaum etwas.

# Angebotsfinder 0.9.20 → 0.9.21

Das Rig hat seit dem 19.12. vier Grafikkarten (RTX 3060 12 GB und 3 × RTX 3070 8 GB, 36 GB statt 28 GB). Damit passen
Bildmodelle, die bisher nicht liefen. Die Messung auf den Referenzseiten entscheidet, ob eins davon die Wochenprüfung
verbessert (30.11.: gemma4:31b + qwen3.5:27b bestätigen 349 von 409 richtigen offenen Zeilen, keine falsche).

* **Abgebrochene Modelle neu messen:** Steht ein Modell ausdrücklich in `AF_RIG_MODELLE`, wird es nach einem früheren
  Abbruch neu versucht; ungültige gespeicherte Antworten werden neu gefragt. Gedacht für qwen3-vl:32b-instruct
  (20,9 GB; mit drei Karten „cudaMalloc failed: out of memory“ auf der ersten Karte) und qwen3.5:27b-q8_0 (30,0 GB,
  dasselbe Modell genauer gespeichert). Ohne `AF_RIG_MODELLE` bleiben abgebrochene Modelle übersprungen.
* **Messung schaltet das Rig selbst ein und aus:** Ist es aus, fordert der Pi die Steckdose über Home Assistant an
  (eigener Zähler „Messung <Datum>“, die zwei Versuche des Wochenlaufs bleiben), hält die Anforderung gültig und fährt
  das Rig nach der Messung per SSH herunter. Von Hand eingeschaltet: bleibt an. Läuft noch die Prüfung der
  Wochentabelle, fährt diese es danach herunter.
* **Teilweise auf der CPU: abbrechen ab unter 90 %** im Grafikspeicher (vorher 50 %). Ein Modell, das nicht ganz auf
  die Karten passt, wäre für die Wochenprüfung zu langsam.
* **Laufende Wochenprüfung an der Sperre erkannt** statt an der Prozessdatei. Am 20.12. startete der stündliche
  Wochenlauf während der Prüfung einen zweiten Prüfprozess, der sofort endete und die Prozessdatei überschrieb.
* Hinweis zum Protokoll vom 20.12.: „Rig läuft schon (nicht vom Wochenlauf eingeschaltet, bleibt an)“ war der falsche
  Text von 0.9.19 (in 0.9.20 korrigiert). Heruntergefahren wurde das Rig richtig.

# Home-Assistant-Integration 0.11.1 → 0.12.0

Aus dem Home-Assistant-Protokoll vom 1. bis 13.12.:

* **„Failed to save … to Cookidoo shopping list“ (27-mal):** Einträge haben jetzt höchstens 100 Zeichen. Passt das
  Angebot nicht ganz, fallen zuerst Kurzname, dann App-Preis, dann „(unsicher)“ weg (der Eintrag aus dem Protokoll hatte
  102 Zeichen). Lehnt die Liste einen Text trotzdem ab (HTTP 4xx), wird einmal eine einfache Fassung geschrieben
  (`03. W: LANDLIEBE Haltbare Milch 3,5 Prozent / Kaufland 0,99`; bei eigenen Einträgen ohne Angebot) und für diesen
  Text gemerkt. Abgelaufene Cookidoo-Anmeldung: erneuern, gleich noch einmal. Andere Fehler: Pause 15 Minuten, dann
  länger (höchstens 6 Stunden) statt Wiederholung bei jedem Abgleich. Im Protokoll steht einmal der eigentliche Grund
  (die Fehlerkette unter „Failed to save“, z. B. HTTP-Status). Ob Cookidoo an der Länge oder am „%“ scheiterte, ließ
  sich ohne Cookidoo-Zugang nicht klären.
* **„To-do-Liste nicht lesbar: … did not match any entities“ beim Start:** Ist eine Liste noch nicht geladen, wartet
  der Abgleich still (bis 10 Minuten) und gleicht ab, sobald sie erscheint. Erst danach gilt sie als fehlend.
* **„Waiting for integrations to complete setup“:** Das Einrichten prüft nur noch die Angebotstabelle (höchstens
  10 Sekunden; Pi aus: Home Assistant versucht es später erneut). Der erste Abgleich mit Listen, Cookidoo und
  KI-Aufgabe läuft erst nach dem Start. Die Integration wartet beim Start auch nicht mehr auf die Cookidoo-Integration
  (`after_dependencies` entfernt; Cookidoo wird erst beim Abgleich gebraucht).
* **Steckdose des Rigs:** War die Steckdose kurz „nicht verfügbar“ (z. B. beim Neustart), vergaß die Integration,
  dass sie sie eingeschaltet hatte, und schaltete sie nach dem Herunterfahren nicht mehr aus (vermutlich der Grund,
  warum sie seit dem 6.12. an war). Jetzt wird in diesem Zustand nichts geschaltet und nichts vergessen.
* **Entfernen gescheitert:** Ein eigener Eintrag, dessen Entfernen scheiterte, blieb bisher für immer stehen; jetzt
  wird er beim nächsten Abgleich erneut entfernt.
* **Integration Quality Scale, Stufen Bronze und Silver** (Stand je Regel in `quality_scale.yaml`): Aktionen in
  `async_setup` mit klaren Fehlermeldungen (`abgleichen` meldet jetzt, wenn der Abgleich scheitert), `runtime_data`,
  gemeinsame Basis-Entität mit Gerät „Angebote-Wunschliste“ (Entitäts-IDs und Namen bleiben), `PARALLEL_UPDATES`,
  Sensor „Rig“ nicht verfügbar, solange der Pi nicht antwortet (einmal protokolliert), Codeowner, Beschreibungen zu
  allen Feldern, Verbindung in `data` und übrige Einstellungen in `options` (bestehende Einträge bleiben, wie sie sind),
  gespeicherte Daten werden beim Löschen entfernt. Doku: Felder, Optionen, Aktionen, Entfernen. Tests: 32 mit echtem
  Home Assistant, Abdeckung über 95 %. Offen: Symbol über home-assistant/brands.
* Entfernt: ungenutzter Code für Beschreibungen an Listeneinträgen.

# Angebotsfinder 0.9.19 → 0.9.20 und Home-Assistant-Integration 0.11.0 → 0.11.1

* **Stromzyklus, wenn das Rig nicht hochkommt** (13.12.: Steckdose war seit der Vorwoche an, Rig aus; Einschalten
  änderte nichts, das BIOS startet das Rig nur, wenn der Strom wiederkommt). Antwortet das Rig nach 10 Minuten weder auf
  Ollama noch auf SSH, bittet der Pi Home Assistant um einen Stromzyklus (`zyklus` in `rig-strom.json`): Steckdose aus,
  10 Minuten aus lassen, wieder ein. Der Pi wartet danach bis zu 21 Minuten auf das Rig. Danach gilt die Steckdose als
  „von uns“ eingeschaltet und geht nach dem sicheren Herunterfahren wieder aus. Antwortet SSH (Rig läuft, nur Ollama
  nicht), nie Strom weg; höchstens zwei Zyklen je Woche. Beide Teile nötig (Pi 0.9.20, Integration 0.11.1); einzeln
  ändert sich nichts.
* War das Rig von Hand eingeschaltet, nachdem der Wochenlauf es angefordert hatte, sagt das Protokoll jetzt richtig
  „wird danach heruntergefahren“ (vorher: „bleibt an“, heruntergefahren wurde es trotzdem).
* README: Wochenlauf von Hand anstoßen.

# Home-Assistant-Integration 0.10.0 → 0.11.0

* **Unbekannte Einträge sofort einordnen** (gefragt: „Wer klassifiziert Badeschaum als Drogerieartikel?“): Kennen
  Wörterbuch und Rig einen Eintrag nicht, fragt die Integration die KI-Aufgabe von Home Assistant (`ai_task`, z. B.
  Google Gemini) einmal nach der Abteilung – noch im selben Abgleich, ohne Rig. Gefragt wird mit einer festen Auswahl
  der zwölf Abteilungen; die Antwort wird dauerhaft gespeichert (`.storage/angebote_wunschliste.<id>.abteilungen`).
  Option „KI-Aufgabe für unbekannte Einträge“ (leer = aus). Fehler halten den Abgleich nicht auf (erneut nach einer
  Stunde).
* **Aus Korrekturen lernen:** Wer die Nummer eines Eintrags von Hand ändert, behält sie, und die Abteilung gilt künftig
  für diesen Eintrag (vor Wörterbuch und KI), auch für „W:“-Einträge. Bisher hätte der nächste Abgleich die Nummer
  zurückgesetzt bzw. den Wunsch-Eintrag als fremd behandelt.
* Sensor „Wünsche im Angebot“: Attribut `abteilungen` (Anzahl von Hand / per KI, Einträge ohne Abteilung, KI-Fehler).

# Home-Assistant-Integration 0.9.1 → 0.10.0

* **Einkaufsliste nach Abteilungen sortiert** (Wunsch): Die Cookidoo-App sortiert „Zusätzliche Einkäufe“ nach
  Alphabet und Zahlen (Home Assistant kann dort nicht verschieben). Jeder Eintrag bekommt vorn die Nummer seiner
  Abteilung, zweistellig mit Punkt: „01. Kartoffeln“, „03. Butter / …“, „08. W: Duplo / …“, „11. Toilettenpapier“.
  Alle 155 Begriffe des Wörterbuchs haben eine Abteilung (`abteilung` in begriffe.json); unbekannte Einträge über die
  Suchbegriffe vom Rig ihrer Angebote, sonst „12. Sonstiges“. Optionen: an/aus (aus entfernt die Nummern) und die
  Reihenfolge der Abteilungen. Von Hand geänderte Einträge werden mit Nummer erkannt, nicht doppelt nummeriert.

# Home-Assistant-Integration 0.9.0 → 0.9.1

* **„*“ je Wunsch statt je Begriff** (gefragt: ab wann gibt es Sterne, Pfanner Eistee 0,99 € statt 1,29 €): Home
  Assistant holt alle 6 Stunden die Angebotsdatenbank des Pi (`angebote.csv`, alle Wochen) und vergleicht jedes Angebot
  mit den früheren Angeboten für genau diesen Wunsch bzw. Eintrag (gleiche Suche). „*“, wenn der Grundpreis (App-Preis
  eingerechnet) höchstens so hoch ist wie in jeder früheren Woche; ohne Grundpreis auf beiden Seiten der Preis. Ein
  früheres Angebot genügt (vorher: drei Wochen und Vergleich mit allen Eistees). Kein Pi-Update nötig.
* **Produktart-Regel** (gemeldet: „W: KINDER Bueno / … · Eis Kaufland 3,99“): Spezielle Wünsche (Marken, Produkte)
  passen nicht mehr auf Angebote, die eine andere Produktart aus dem Wörterbuch nennen (Kinder Bueno Eis, Kerrygold
  Cheddar, Milka-Eis, Cordon bleu mit Gouda). „Oder“-Angebote mit der eigenen Art und Formwörter nach Süßwaren
  („Milka Schoko Eier“) passen weiter; allgemeine Begriffe sind nicht betroffen. An allen echten Angeboten entfielen
  sieben Treffer.

# Angebotsfinder 0.9.18 → 0.9.19

* **Rig wurde nach langem Wochenlauf nicht heruntergefahren** (6.12.: ganze Woche mit 2259 Artikeln, Bildprüfung und
  2121 Suchbegriffe von morgens bis nach 16 Uhr). Die Anforderung „Rig wird gebraucht“ galt nur 2,5 Stunden; danach
  galt sie als erledigt, das Herunterfahren entfiel und die Steckdose blieb an. Jetzt fährt der Pi das Rig nach der
  Arbeit herunter, solange der Wochenlauf es angefordert hat – egal wie lange es dauerte; während das Rig arbeitet,
  wird die Anforderung laufend verlängert.

# Angebotsfinder 0.9.17 → 0.9.18 und Home-Assistant-Integration 0.8.4 → 0.9.0

* **„*“ vor Bestpreisen** (Wunsch): „Butter / *Kerrygold Penny 1,66“ – so günstig (Grundpreis, App-Preis eingerechnet)
  wie in keiner Woche davor. Der Pi schreibt dazu in `preisliste.csv` je Begriff den günstigsten Grundpreis der Wochen
  vor der neuesten und deren Anzahl; Home Assistant setzt den Stern erst ab drei Wochen Verlauf. Gilt für Wünsche,
  Einkaufsliste, hochgeholte Rezeptzutaten und Rezeptvorschläge.
* **„W:“ statt „Wunsch:“** (Wunsch). Wer den alten Vorsatz eingestellt hatte, bekommt automatisch „W:“; vorhandene
  Einträge werden umbenannt.
* **Neues Paket behält eine vom Rig geprüfte Woche** und schreibt nur die Ausgaben neu (Tabelle, Datenbank,
  Preisverlauf, Preisliste) – ohne Rig. Neu auswerten mit `AF_NEU_AUSWERTEN=1`.
* Mit dabei aus 0.8.2/0.8.3: korrigierte Wörterliste (Eier, Müsli, Toilettenpapier, Lauch, Nudeln, Essig, Wein …) und
  genauere Anweisung an das Rig für Suchbegriffe (gilt für neue Artikel; schon vergebene Begriffe bleiben gespeichert,
  damit der Sonntagslauf nicht noch einmal über eine Stunde Suchbegriffe vergibt).
# Home-Assistant-Integration 0.8.3 → 0.8.4

* Der Link „Dokumentation“ der Integration in Home Assistant führte auf eine 404-Seite, weil er auf den Branch `main`
  zeigte, den es im Repository nicht gibt. Er zeigt jetzt auf `HEAD`, also immer auf den Standardzweig, wie auch immer
  der heißt.

# Home-Assistant-Integration 0.8.2 → 0.8.3

* Gemeldet: Küchentücher als Toilettenpapier. Ursache: Das Rig hatte „Regina Küchentücher“ auch den Suchbegriff
  „Toilettenpapier“ gegeben. Ein Treffer nur über Suchbegriffe zählt jetzt nicht, wenn das Angebot erkennbar etwas
  anderes ist: ein Wort, das der Begriff ausschließt (Toilettenpapier: Küchentücher, Küchenrolle), ein Wort eines
  anderen bekannten Begriffs im Artikelnamen (Küchentücher -> Küchenrolle) oder eine andere Gattung als erster
  Suchbegriff. „Toilettenpapier oder Küchentücher“ (beides im Namen) passt weiter, ebenso M&M's zu Schokolinsen.
* Pi (mit dem nächsten Paket): genauere Anweisung an das Rig für Suchbegriffe („Küchentücher sind kein
  Toilettenpapier“ …) für neue Artikel.

# Home-Assistant-Integration 0.8.1 → 0.8.2

* Gemeldet am 3.12.: „Eier / Michel alkohol-freier Kaufland“ – „alkoholfreier“ endet auf „-eier“ und galt als
  Zusammensetzung mit Eier; „Müsli / Chicken Kaufland“ – „Crunchy“ war ein Müsli-Wort (jetzt nur „Crunchy Müsli“);
  „Toilettenpapier / Tempo“ – feuchtes Toilettenpapier zählt nicht mehr als Toilettenpapier (wer „feuchtes
  Toilettenpapier“ schreibt, findet es: ein Ausschluss, den der Eintrag selbst nennt, gilt für ihn nicht).
* Alle Begriffe an den echten Angeboten aller Wochen durchgesehen (Treffer über zusammengesetzte Wörter) und
  korrigiert: Lauch ≠ Knoblauch, Nudeln ≠ Zahnpasta, Essig ≠ „flüssig“/„durchlässig“, Wein ≠ Schwein/Wildschwein/
  Christrose/Rosen, Eis ≠ Götterspeise/Puffreis/„teilweise“, Deo ≠ Fensterrollo, Spülung ≠ Mundspülung,
  Pudding ≠ Géramont, Kekse ≠ Knabbergebäck, Reis ≠ Puffreis, Milch ≠ Müllermilch.
* Pi (Preisverlauf, Preisliste): gleiche Wörterliste, kommt mit dem nächsten Angebotsfinder-Paket.

# Angebotsfinder 0.9.16 → 0.9.17 und Home-Assistant-Integration 0.8.0 → 0.8.1

* **Produktwelten** (gemeldet: „Eier“ fand Schoko-Eier): Angebote aus den Welten Süßwaren (Schoko, Nougat, Marzipan,
  Praline, Fruchtgummi, Lakritz, Kakao, Ü-Ei …), Tierfutter (Hunde, Katzen …), Spirituosen (Likör, Whisky …) und
  Körperpflege (Shampoo, Duschgel, Spülung …) passen nur, wenn die Suche selbst dazugehört – im eigenen Text
  („Schokoeier“) oder über ihren Begriff (Kekse kennt Schokokekse, Eis Schokoladeneis). Bei bekannten Begriffen zählen
  Artikelname, Beschreibung und Suchbegriffe vom Rig; bei Marken und unbekannten Wünschen nur das getroffene Wort, damit
  „Milka“ weiter „Milka Schokolade“ findet. Gilt für Wunschliste, Einkaufsliste, Rezeptvorschläge, Preisverlauf und
  Preisliste. An den echten Angeboten aller Wochen (2746) entfielen genau vier Treffer, alle zu Recht:
  Marzipankartoffeln (Kartoffeln), Kuchenglasur Kakao/Vollmilch (Milch), Hundesnack mit Huhn (Hähnchen),
  Whisky „Cask Finish“ (Spülmaschinentabs).

# Angebotsfinder 0.9.15 → 0.9.16 und Home-Assistant-Integration 0.7.0 → 0.8.0

* **Steckdose des Rigs** (Wunsch: Rig nur bei Bedarf an): Der Wochenlauf meldet Bedarf in `zustand/rig-strom.json`,
  Home Assistant schaltet die gewählte Steckdose ein, der Pi wartet bis zu 10 Minuten auf das Rig, prüft, vergibt
  Suchbegriffe und fährt es per SSH herunter (`sudo -n systemctl poweroff`). Home Assistant schaltet erst aus, wenn
  der Pi meldet, dass das Rig eine Minute lang weder auf Ollama noch auf SSH antwortet, und nur, wenn es selbst
  eingeschaltet hat. Gescheitertes Herunterfahren: Strom bleibt an, Fehler auf dem Sensor „Rig“. Höchstens zwei
  Anforderungen je Woche. Kein Home-Assistant-Schlüssel auf dem Pi. Getestet mit simuliertem SSH und echter
  Home-Assistant-Testumgebung, nicht mit dem echten Rig und der Eve-Steckdose.
* Einkaufsliste (gemeldet am 2.12.): „Kinderschokolade“ ist eine Marke – nur noch Treffer im Artikelnamen, keine
  Suchbegriffe vom Rig (kam „FIN CARRÉ“ und eine K-Classic-Schokolade); „Ferrero kinder Schokolade“ (getrennt
  geschrieben) wird jetzt gefunden. Kein Kurzname „Grill-oder“ (aus „Grill- oder Ofenkäse“) und „Dtsch“ („Dtsch.“) mehr.
  Weitere Marken in der Liste `MARKEN` (abgleich.py).

# Angebotsfinder 0.9.14 → 0.9.15 und Home-Assistant-Integration 0.6.0 → 0.7.0

* **Gesamtkosten je Gericht** (Wunsch): Der Pi schreibt `preisliste.csv` (Richtpreise je Begriff aus den Prospekten
  aller Wochen der Datenbank: typischer Angebots-Grundpreis, Normalpreis aus Streichpreisen). Nur Artikel, die genau
  das Produkt sind („Hähnchen-Gyros mit Zwiebeln“ zählt nicht für Zwiebeln, „Milchreis“ nicht für Reis), mindestens
  zwei Angebote, Ausreißer und unglaubhafte Streichpreise („statt 49,00“ für Tomaten) weg. Geprüft an der echten
  Datenbank vom 30.11. (2746 Angebote): 54 Begriffe mit Richtpreis.
* Home Assistant liest die Preisliste neben der Angebotstabelle und rechnet je Rezept `gesamt` (Angebote anteilig +
  Zutaten ohne Angebot zum typischen Prospektpreis × Rezeptmenge) und `pro_portion`; was keinen Preis hat, steht unter
  `ohne_preis` und die Summe gilt als „ca.“.
* **Neue Dashboard-Karte** (HOMEASSISTANT.md): Tabelle mit Rang, Rezept (Link), Angeboten, Kasse, gesamt, pro Portion;
  die fünf besten zum Aufklappen mit jeder Zutat; Auswahl und Knopf „Auf die Einkaufsliste“. Im Test wird die Karte
  als YAML gelesen und mit der Vorlagen-Engine von Home Assistant gerendert (die bisherige Karte nutzte `content: >`;
  YAML faltet dabei Zeilen zusammen – Überschriften und Listen liefen ineinander).

# Home-Assistant-Integration 0.5.0 → 0.6.0

* **Merkliste** als Quelle für Rezeptvorschläge (Cookidoo „Meine Rezepte → Merkliste“). Die Cookidoo-Bibliothek von
  Home Assistant kennt sie nicht; gelesen wird dieselbe Adresse wie in der Web-App (GET /organize/<Sprache>/api/bookmark)
  mit der Anmeldung der Cookidoo-Integration (abgelaufene Anmeldung wird erneuert). Inoffiziell: Schlägt das fehl,
  steht der Fehler im Sensor, gespeicherte Rezepte bleiben, neuer Versuch nach etwa einer Stunde.
* Rezepte werden **im Hintergrund** geladen (beim ersten Mal alle einzeln, mit kurzer Pause zwischen den Abrufen;
  danach nur neue); der Abgleich der Listen wartet nicht darauf. Sensor-Attribut `rezepte_werden_geladen`.
* **Vorrat** als Freitextfeld (Standard „Wasser, Salz, Pfeffer, Eiswürfel“); „Öl“ gilt auch für Olivenöl, „Salz“ für
  Meersalz, aber nicht für Salzbrezeln.
* **Kosten:** „an der Kasse“ (ganze Packungen, so viele wie das Rezept braucht: 600 g Butter = 3 × 250 g) und „fürs
  Rezept“ anteilig über den Grundpreis (Rezeptmenge in g/kg/ml/l; sonst zählt die Packung, Kennzeichen „ca.“).
  Ersparnis je Packung.

# Home-Assistant-Integration 0.4.0 → 0.5.0

* **Rezeptvorschläge aus Cookidoo-Listen** (Wunsch: aus der Ideen-Liste Rezepte vorschlagen, die möglichst viele
  Angebote nutzen). In den Optionen Cookidoo-Listen wählen (eigene Listen und gespeicherte Sammlungen; die Anmeldung
  kommt von der Cookidoo-Integration). Sensor „Rezeptvorschläge“: je Rezept Zutaten im Angebot (mit Angebot), Summe der
  Angebotspreise, Ersparnis gegenüber dem Streichpreis, Zutaten ohne Angebot; die meisten Angebotszutaten zuerst.
  Auswahl „Rezept wählen“ und Knopf „Rezept auf die Einkaufsliste“ (setzt die Zutaten auf die Cookidoo-Einkaufsliste);
  Aktion `rezept_einkaufen`. Markdown-Karte in HOMEASSISTANT.md. Rezeptdetails werden zwischengespeichert, Listen
  höchstens alle 6 Stunden neu gelesen.
* Grenzen: Gesamtkosten eines Rezepts sind nicht berechenbar (keine Normalpreise); Lesezeichen und selbst erstellte
  Rezepte liest die Cookidoo-Schnittstelle nicht.
* Getestet gegen echtes Home Assistant mit simuliertem Cookidoo (Listen, Rezeptdetails, abgelaufene Anmeldung,
  Auswahl und Knopf, Karte mit der Vorlagen-Engine von Home Assistant gerendert). Gegen das echte Cookidoo nicht.

# Home-Assistant-Integration 0.3.0 → 0.4.0

* **Rezeptzutaten im Angebot hochholen** (Wunsch: Preise auch für Zutaten aus Cookidoo-Rezepten, in der Cookidoo-App
  sichtbar). Die Zutatenliste lässt sich über Home Assistant nur abhaken. Optional die Cookidoo-Zutatenliste wählen:
  Zutaten im Angebot kommen als „Butter, 250 g / Kerrygold Penny 2,22“ in „Zusätzliche Einkäufe“ und werden in der
  Zutatenliste abgehakt (nichts doppelt). Angebot vorbei: „Butter, 250 g“ bleibt in „Zusätzliche Einkäufe“. Kopie
  gelöscht -> Zutat zurück ins Rezept; Zutat in der App wieder aufgehakt -> unveränderte Kopie weg; danach wird diese
  Zutat nicht erneut geholt. Getestet gegen echtes Home Assistant mit drei lokalen To-do-Listen (Cookidoo selbst nicht).
* Änderungen an der Zutatenliste lösen den Abgleich ebenfalls nach wenigen Sekunden aus.

# Home-Assistant-Integration 0.2.1 → 0.3.0

* **Normale Einträge der Einkaufsliste werden mit Angeboten ergänzt** (wie in „Einkaufsliste 0.2.0“): „Butter“ ->
  „Butter / Kerrygold Penny 2,22“. Angebot vorbei: wieder „Butter“. Text nach einem Komma ist eine Notiz („Kartoffeln,
  kleines Netz“ sucht Kartoffeln). Von Hand geänderte Einträge: der neue Text gilt. Wunsch-Einträge bleiben außen vor;
  steht ein Wunsch schon normal auf der Liste, wird der normale Eintrag ergänzt statt ein zweiter angelegt. Gleiche
  Regeln wie bei Wünschen (nur Treffer im Artikelnamen oder über die Suchbegriffe vom Rig). Option „Einkaufsliste mit
  Angeboten ergänzen“ (Standard an); ausgeschaltet nimmt sie die eigenen Ergänzungen zurück.
* **Abgleich kurz nach jeder Änderung** an Wunsch- oder Einkaufsliste (neuer oder gelöschter Eintrag, nach etwa
  5 Sekunden), zusätzlich wie bisher alle 15 Minuten. „Jetzt abgleichen“ läuft sofort, ohne Wartezeit.
* Sensor-Attribut `einkaufsliste_im_angebot`: normale Einträge mit Angeboten.
* Getestet gegen echtes Home Assistant 2026.2 (zwei lokale To-do-Listen): ergänzen, sofort nach neuem Eintrag,
  Angebot vorbei, Option aus.

# Home-Assistant-Integration 0.2.0 → 0.2.1

* **Kein irreführender Hersteller bei speziellen Wünschen** (gemeldet: „Wunsch: Duplo / Ferrero Penny 1,99 · Kinder
  Rewe 1,99“ – im Prospekt stand „Ferrero Duplo oder Kinder Riegel“). Steht das Wunschwort selbst im Artikelnamen,
  kommt davor kein Hersteller mehr: „Wunsch: Duplo / Penny 1,99 · Rewe 1,99“. Eine Sorte direkt dahinter bleibt
  („Wunsch: M&M's / Peanut Penny 1,99“). Ein Kurzname, der nur den Wunsch wiederholt, entfällt („Pfanner Eistee / Lidl
  1,29“ statt „/ Pfanner Lidl 1,29“). Allgemeine Wünsche zeigen weiter die Marke („Butter / Kerrygold Penny 2,22“).
* Ohne Kurznamen erscheint je Händler das günstigste Angebot (bis zu „Angebote je Wunsch“, Standard 2).

# Änderungen 0.9.13 → 0.9.14

* **Wochenlauf sonntags für die kommende Woche** (Wunsch: REWE veröffentlicht bis Samstagabend, sonntags früh liegen
  alle Prospekte vor): crontab sonntags stündlich 07:30–21:30, Stichtag der kommende Montag. Abgelaufene Prospekte
  zählen nie (ein Händler ohne neuen Prospekt fehlt, statt mit der Vorwoche zu erscheinen). Erscheint im Laufe des
  Sonntags noch ein Prospekt für die Woche, wird neu ausgewertet; Rig-Antworten und Suchbegriffe kommen dabei aus dem
  Speicher. Ohne Prospekt für die neue Woche startet nichts (der Lauf der Vorwoche bleibt stehen).
* **Keine Seitenbilder mehr für die Textebene:** Bisher renderte jeder Lauf alle ausgewählten Seiten als Bild und
  Einzel-PDF („Neue Seite rendern · 37/400“), obwohl die Angebotstabelle direkt aus der PDF-Textebene liest. Gerendert
  wird nur noch, wenn wirklich der OCR-Weg für reine Bildprospekte gebraucht wird.
* **Neues Paket ohne neuen Abruf:** War die Woche fertig aus der Textebene ausgewertet, wertet ein neues Programmpaket
  dieselben Prospektseiten mit dem neuen Programm aus (Sekunden) statt neu abzurufen und auszuwählen. Rig-Antworten
  und Suchbegriffe kommen aus dem Speicher.
* Der Wochenlauf aus der crontab wartet nie auf Uploads und startet nie den OCR-/Jetson-Weg (niemand am Terminal);
  er versucht es eine Stunde später erneut.

# Änderungen 0.9.12 → 0.9.13

* **Wochenlauf ohne Startblock:** Die crontab des Pi startet montags ab 07:30 die Auswertung der ganzen Woche (alle
  Seiten der Wochenprospekte), danach Bildprüfung und Suchbegriffe auf dem Rig. Ist das Rig aus, steht die Tabelle
  trotzdem; stündliche Versuche bis 21:30 holen die Rig-Schritte nach, sobald es eingeschaltet ist. Fertig geprüfte
  Wochen werden nicht noch einmal ausgewertet. Kein Jetson (tagsüber Spracherkennung). Protokoll `zustand/wochenlauf.log`;
  Zeit einstellbar in `quellen.json` → `zeitplan.wochenlauf`. Der Pi merkt sich die Rig-Adresse (`zustand/rig/adresse.json`).
* **Suchbegriffe vom Rig:** Nach der Bildprüfung vergibt das Rig (Textmodell) je angezeigtem Artikel Einkaufsbegriffe
  („Kerrygold Original“ → Butter, „M&M'S Peanut“ → Schokolinsen, Schokolade; „Kerrygold Extra“ → Streichfett). Sie
  stehen unter dem Artikel in der Tabelle, in der neuen CSV-Spalte „Suchbegriffe“ und gelten im Preisverlauf und in der
  Home-Assistant-Integration. Gespeichert je Artikeltext: bekannte Artikel behalten ihre Begriffe in späteren Wochen
  auch ohne Rig; gefragt werden nur neue. Ein Fehler dabei hält die Tabelle nicht auf.
* **Preisverlauf je Kalenderwoche:** Wochen heißen „KW 49 · 30.11.–05.12.2026“, Wochen ohne Angebot zu einem Begriff
  stehen als „kein Angebot“ im Verlauf, dasselbe Angebot mehrfach erfasst (mehrere Läufe, zwei Prospekte) zählt einmal.
* Datenbank: Werden alle Zeilen einer Prospektseite nachträglich ausgeblendet, verschwinden auch ihre alten Einträge.
* Abgleich (Home Assistant, Preisverlauf): Ein Suchbegriff vom Rig zählt wie ein Treffer im Artikelnamen, auch wenn das
  Wort sonst nur im Kleingedruckten steht. Marken mit „&“ bleiben geschrieben, wie sie sind („M&M“, nicht „M&m“).
* Home-Assistant-Integration 0.2.0 (nutzt die Spalte „Suchbegriffe“; ältere Tabellen ohne die Spalte gehen weiter).

# Änderungen 0.9.11 → 0.9.12

* **Prüfprotokoll** unter der Angebotstabelle („Warum nicht bestätigt?“, aufklappbar): jede ausgeblendete und jede
  „bitte prüfen“-Zeile mit Händler, Seite, Preis, Grund (z. B. „Zuordnung nicht eindeutig“, „Grundpreis passt nicht“,
  „ab-Preis passt nicht zu Varianten“) und den Antworten der Bildmodelle.
* **Kein Artikelname = ausgeblendet:** Zeilen, deren „Artikel“ nur aus Zahlen, Einheiten, Verpackungs- oder
  Rabattwörtern besteht („1,00 € Rabatt2)“, „Ø: ca. 24 cm, ca. 7 L“, „4 x je 150-180-g-Dose“), erscheinen nicht mehr
  als „bitte prüfen“ (in der Woche vom 30.11. vier solche Zeilen).
* **Preisverlauf** (`preisverlauf.html`, Link oben in der Tabelle): je Begriff (Butter, Kaffee, Käse …) das günstigste
  Angebot jeder Woche aus der Angebotsdatenbank, verglichen über den Grundpreis (€/kg, €/l), dazu „bestes Angebot
  bisher“ und „diese Woche“; freie Suche nach Marken. Welche Angebote zu einem Begriff gehören, entscheidet dasselbe
  Wörterbuch wie in der Home-Assistant-Integration (Butter findet Kerrygold-Butter, aber keine Erdnussbutter).
  Die Datenbank wächst mit jedem Lauf; vollständige Wochen mit `AF_ALLE_SEITEN=1`.
* **Rossmann** eingeschaltet (`quellen.json`). Hinweis: weekli zeigt unter „Rossmann“ für Bleckede nur BUDNI-Prospekte
  (Barendorf); kaufDA führt den Rossmann-Prospekt nur als Seitenbilder. Ob rossmann.de selbst ein PDF mit Textebene
  liefert, zeigt das Abrufprotokoll des nächsten Laufs.
* Home-Assistant-Integration: „Crema“ ist kein Kaffee-Begriff mehr (fand Ramazzotti Crema Cappuccino).

# Änderungen 0.9.10 → 0.9.11

* **Feste Adresse der Fortschrittsseite:** Port und Zugangsteil der Webansicht bleiben über Neustarts und neue Pakete
  gleich (gespeichert in `zustand/preview-060.json`). So findet Home Assistant die Angebotstabelle immer unter derselben
  URL (`…/angebotstabelle.csv`). Ist der Port belegt, gibt es einen neuen Port mit gleichem Zugangsteil.
* **Home-Assistant-Integration „Angebote-Wunschliste“** im Repository (`custom_components/angebote_wunschliste`,
  Anleitung `HOMEASSISTANT.md`): Wünsche von einer To-do-Liste kommen als „Wunsch: …“ auf die Einkaufsliste (z. B.
  Cookidoo „Zusätzliche Einkäufe“), sobald sie im Angebot sind; Angebote aus „bitte prüfen“-Zeilen mit „(unsicher)“.
  Abgleichlogik aus „Einkaufsliste 0.2.0“ übernommen. Getestet gegen echtes Home Assistant 2026.2 (`tests_ha/`).
  Nicht Teil des Pi-Pakets.

# Änderungen 0.9.9 → 0.9.10

Befund 0.9.7 (30.11., 140 Artikel auf 18 neuen Seiten): Die Rig-Prüfung mit gemma4 + qwen3.5 bestätigte nur 7 von 40
offenen Zeilen. gemma4 hatte rund 30 davon bestätigt, aber **qwen3.5 wurde nur zu 9 Zeilen gefragt**: Die Auswahl für
das zweite Modell bekam die Antworten aller Zeilen statt nur der eigenen (Programmfehler, nur mit zwei Modellen
sichtbar). Behoben und mit einem Test für zwei Modelle abgesichert; die schon gegebenen Antworten liegen gespeichert
vor, ein neuer Lauf fragt nur die fehlenden nach.

Am Seitenbild geprüft (PENNY S. 43): alle 7 Zeilen richtig, 5 davon waren ausgeblendet.

# Änderungen 0.9.8 → 0.9.9

**Drei Stufen statt zwei** (Wunsch: Zwischenstufe mit praxisnahen Regeln):

| Anzeige | Regel | Referenzmessung (414 offene Zeilen, gemma4 + qwen3.5) |
|---|---|---|
| verlässlich | Rechenprobe oder Rig bestätigt, oder eindeutige Lage ohne Widerspruch | 349 vom Rig bestätigt, alle richtig |
| **bitte prüfen** | nicht bestätigt, aber nichts spricht klar dagegen – „bitte prüfen“ hinter dem Artikel | 52 von 54 richtig (96 %) |
| ausgeblendet | beide Bildmodelle wählen in beiden Reihenfolgen dieselbe andere Beschreibung, oder kein Artikeltext | 3 von 11 wirklich falsch |

* Tabelle (HTML), CSV (Artikel mit „– bitte prüfen“, neue Spalte „Anzeige“) und Datenbank (Status `pruefen`) führen die
  mittlere Stufe; die Zusammenfassung zählt „bitte prüfen“ und „ausgeblendet“ getrennt.
* Ehrlich: Die ausgeblendete Stufe ist das stärkste verfügbare Zeichen für einen Fehler, aber kein Beweis – auf den
  Referenzseiten waren dort 8 von 11 Zeilen trotzdem richtig.

# Änderungen 0.9.7 → 0.9.8

* **Ganze Woche auswerten:** `AF_ALLE_SEITEN=1` im Startblock wertet alle Angebotsseiten der aktuell gültigen
  Prospekte aus statt der Stichprobe von 3 Seiten je Händler – auch Seiten, die in früheren Testläufen schon verwendet
  wurden. (Bisher ließ der Modus „alle“ bereits verwendete Seiten weg.) Seiten ohne Textebene (bei Lidl der größte Teil
  des Hauptprospekts) bleiben weiterhin außen vor.
* Die Ausschnitte für die Rig-Prüfung liegen auf der SD-Karte/SSD des Pi statt im Arbeitsspeicher (bei einer ganzen
  Woche mehrere hundert Zeilen).

# Änderungen 0.9.6 → 0.9.7

Befund 0.9.6 (30.11., 140 Artikel, 131 angezeigt, 9 ausgeblendet). Am Seitenbild geprüft: 78 angezeigte Zeilen auf
9 Seiten, alle richtig. Die ausgeblendeten Zeilen dieser Seiten waren aber zum Teil richtig. Drei Leseprobleme behoben:

* **Mengenspanne kein Preis:** „versch. Sorten, für 0,75 - 1 L“ wurde als Variante zu 0,75 € gelesen; die Zeile fiel
  wegen „ab-Preis passt nicht zu den Varianten“ aus, obwohl die Rechenprobe stimmte (EDEKA Maggi 0,79). Jetzt bestätigt.
* **Lidl „kg-Preis = 16.49“** ist ein Grundpreis (Ware nach Gewicht), keine Variante. Die Rechenprobe läuft damit;
  passt sie nicht (Bioland-Käse ca. 209 g zu 3,09 bei kg-Preis 16,49), bleibt die Zeile zu Recht ausgeblendet.
* **Preis ohne Beschreibung:** Steht in derselben Zeile genau ein freier Artikeltext ohne anderen Preis dazwischen
  (PENNY Silikonartikel 3,99: Name links unten, Preis rechts unten, Bild dazwischen), wird er vorgeschlagen. Die Zeile
  bleibt „unsicher“, bis die Bildprüfung auf dem Rig sie bestätigt.
* Alle zehn Referenzsätze: 3 Zeilen mehr durch die Rechenprobe bestätigt, weiterhin 0 falsch bestätigt und 0 falsch
  „wahrscheinlich“.
* Die Kurzdiagnose enthält jetzt auch die Antworten der Rig-Prüfung zur Wochentabelle (`rig/woche/`).

# Änderungen 0.9.5 → 0.9.6

Befund aus dem 0.9.5-Lauf (30.11., 10:38): Die Wochentabelle wurde zum ersten Mal auf dem Rig geprüft (qwen3.5:27b):
5 Zeilen geprüft, alle 5 bestätigt, 26 von 34 Artikeln angezeigt. Zwei Fehler:

* **qwen3-vl:32b läuft auf dem Rig nicht:** Mit 896er-Bildern scheitert es an „cudaMalloc failed: out of memory“ auf der
  ersten Grafikkarte und liefert sonst leere Antworten – alle 98 Antworten ungültig, je Frage bis zu einer Minute.
  Die Messung bricht ein Modell jetzt ab, sobald mindestens die Hälfte von 20 Antworten ungültig ist, und nennt den
  häufigsten Fehler in der Auswertung. Danach geht es mit dem nächsten Modell weiter (gemma4:31b, mistral-small3.2:24b).
* **Nur ALDI und Kaufland in der Seitenauswahl:** Die ab Montag gültigen Prospekte von EDEKA, PENNY, LIDL und REWE
  wurden schon am Wochenende davor abgerufen und liegen im Archiv unter der Vorwoche. Die Auswahl nahm nur Aufträge der
  jüngsten Abrufwoche. Jetzt zählen die beiden jüngsten Abrufwochen; welcher Prospekt gilt, entscheidet wie bisher das
  Gültigkeitsdatum.

# Änderungen 0.9.4 → 0.9.5

**Das Rig prüft jetzt die Wochentabelle.** Erste Rig-Messung (qwen3.5:27b auf 3 Grafikkarten, 32 GB): 2,5 s je Antwort
statt 39–84 s auf dem Jetson. Nach Korrektur der Auswertung (siehe unten) bestätigt die neue Regel auf den ersten 100
offenen Referenzzeilen 90 von 99 richtigen Zeilen und keine falsche; die einzige falsche Zeile hat das Modell abgelehnt.

* **Bildprüfung auf dem Rig statt auf dem Jetson**, sobald das Rig erreichbar ist (`AF_RIG=<IP>`, die von der Messung
  gefundene Adresse oder Suche im Heimnetz; `AF_OHNE_RIG=1` schaltet zurück). Ausschnitte mit 896 Bildpunkten, dieselben
  Fragen wie auf dem Jetson. **Regel:** Eine nur wegen der Lage offene Zeile wird bestätigt, wenn jedes Modell in beiden
  Reihenfolgen der Preisfrage die eigene Beschreibung wählt und die Gegenfrage keinen anderen Preis nennt („nicht
  erkennbar“ ist erlaubt). Eine „wahrscheinliche“ Zeile wird ausgeblendet, sobald ein Modell eine andere Beschreibung wählt.
* **Modelle der Wochenprüfung** aus der Messung: die bis zu zwei besten fertig gemessenen Modelle, die auf den
  Referenzseiten höchstens 1 % falsch bestätigen (`AF_RIG_PRUEFMODELLE` legt sie fest); bis dahin qwen3.5:27b. Das zweite
  Modell fragt nur Zeilen, die das erste bestätigt hat. Antworten werden je Bild gespeichert, ein Neustart setzt fort.
* **Vorrang:** Während die Wochentabelle geprüft wird, pausiert die Messung (sonst lädt Ollama bei jeder Frage zwei
  Modelle im Wechsel). Ein neues Programmpaket beendet die Messung des alten Pakets; sie setzt mit gespeicherten
  Antworten fort.
* **Fehler in der Auswertung 0.9.4 behoben:** Sammelzeilen der Referenz („Kochtopf ab 19,99“, „Taschen ab 2,99“) zählten
  als falsch zugeordnet, obwohl sie richtig sind. Dadurch erschienen drei Bestätigungen als Fehler (Fehlerquote 3,5 %
  statt 0 %). Sie zählen jetzt weder richtig noch falsch, wie in `pruefstand/csv_messung.py`. Neue Regel „woche“ in der
  Auswertung entspricht genau der Wochenprüfung.
* **Seitenauswahl:** Reichen die unbenutzten Angebotsseiten eines Händlers nicht, werden bereits verwendete Seiten der
  aktuellen Prospekte erneut gewählt (KW49: vorher nur ALDI und Kaufland, weil die übrigen Seiten in Testläufen
  verbraucht waren).

# Änderungen 0.9.3 → 0.9.4

**Rig-Messung der großen Bildmodelle.** Die beiden kleinen Modelle auf dem Jetson treffen 68–79 %; für die
Zielrichtung 99 % braucht es Modelle der 30- bis 70-Milliarden-Klasse. Dafür steht jetzt ein Rechner mit sechs
Grafikkarten bereit (2 × RTX 3060 12 GB, 3 × RTX 3070 8 GB, RTX 2070 Super 8 GB = 56 GB Grafikspeicher), auf dem Ollama
die Schichten eines Modells über alle Karten verteilt. Mit `AF_RIG_MESSUNG=1` im Startblock:

* Der Pi **findet das Rig selbst** (Port 11434 im eigenen Heimnetz, ohne den Jetson; oder `AF_RIG=<IP>`) und sucht
  alle 2 Minuten weiter, falls das Rig noch nicht läuft.
* **Aufgaben aus allen von Hand geprüften Referenzseiten** im Prospektarchiv des Pi (`pruefstand/rig_referenz.json`,
  146 Seiten; lokal ergeben sie 600 Angebote, davon 417 offene Zeilen): Preisfrage in zwei Reihenfolgen (p1, p2),
  Gegenfrage (n1) und freies Lesen des Produktnamens (l1), Ausschnitte mit 896 Bildpunkten. Von den durch die
  Rechenprobe bestätigten Zeilen jede vierte zur Kalibrierung. 2034 Fragen je Modell.
* **Modelle laden sich selbst auf das Rig** (einmaliger, kostenloser Download aus dem Ollama-Verzeichnis, danach alles
  lokal): qwen3.5:27b, qwen3-vl:32b-instruct, gemma4:31b, qwen2.5vl:72b, mistral-small3.2:24b (`AF_RIG_MODELLE`
  ändert die Liste). Reicht der Speicherplatz nicht, entfernt die Messung nur Modelle, die sie selbst geladen und schon
  gemessen hat. Ein Modell, das zu mehr als der Hälfte auf der CPU liegt oder über 3 Minuten je Antwort braucht, wird
  übersprungen.
* Jede Antwort wird sofort gespeichert; ein Neustart (oder ein Neustart des Rigs) setzt fort. Die Messung läuft als
  eigener Hintergrundprozess und übersteht Laufwechsel; Stand auf der Fortschrittsseite („Rig-Messung: …“).
* **Auswertung gegen die Referenz** (`rig/auswertung.txt`, auch in der Kurzdiagnose): Treffer je Frage, Regeln wie
  „p1, p2 und n1 bestätigen“ mit Fehlerquote und 95-%-Obergrenze, Paare von Modellen, Korrekturvorschläge und die
  Schätzung, wie oft ein Modell eine falsche Zuordnung bestätigen würde.
* Die Fragen liegen jetzt in `jetson/fragen.py`; Jetson und Rig fragen wortgleich.

An der Wochentabelle ändert die Messung nichts. Erst wenn ein Modell (oder ein Paar) auf den Referenzseiten die 99 %
sicher erreicht, übernimmt das Rig die Bildprüfung im Wochenlauf.

# Änderungen 0.9.2 → 0.9.3

Achte Pi-Tabelle (0.9.2, 16 Seiten mit Text, 171 Angebote, am Seitenbild geprüft) mit der **ersten echten Bildprüfung**
auf dem Jetson: 167 richtig (97,7 %), **0 von 103 bestätigten Zeilen falsch**, alle 30 „wahrscheinlichen“ richtig.
Die Bildprüfung hat 14 Zeilen hochgestuft – alle 14 richtig. Aber: Einzeln lagen die Modelle nur bei 68 % (Gemma) bzw.
77–79 % (Qwen) richtig, ein Drittel der Antworten kippte schon bei vertauschter Antwortreihenfolge, und Uneinigkeit
traf 22 richtige Zeilen und nur einen echten Fehler. Fehler beheben können die beiden kleinen Modelle so nicht.
Laufzeit 4,3 Stunden für 56 Zeilen (Gemma 39 s, Qwen 84 s je Antwort; der Bildteil rechnet auf der CPU).

* **Die Tabelle zeigt nur noch verlässliche Zeilen** (bestätigt und wahrscheinlich; auf neuen Seiten über drei Läufe
  0 von 263 bzw. 3 von 99 falsch). Unsichere Zeilen erscheinen weder in Tabelle, CSV noch Datenbank, nur in der
  Diagnose (`angebotstabelle-alle.csv`). Widersprechen die Bildmodelle einer „wahrscheinlichen“ Zeile mehrheitlich,
  wird sie ebenfalls ausgeblendet (lieber weglassen als falsch zeigen).
* Gemma fragt zuerst (doppelt so schnell), Qwen nur noch Zeilen, denen Gemma zugestimmt hat.
* **Messlauf der Bildmodelle** (`AF_MESSLAUF=1`): auf 16 von Hand geprüften Seiten (153 Angebote) zwei neue Fragearten –
  „Was zeigt das Produktfoto?“ mit weiß abgedecktem Text und „Welcher Produktname gehört zum markierten Preis?“ frei
  gelesen – sowie die Preisfrage in voller Auflösung. Auswertung `pruefstand/messlauf_auswertung.py`. Erst wenn eine
  Regel mindestens 99 % trifft, kommt sie in den Wochenlauf.
* Lesefehler der achten Tabelle: App-Plakette über dem Preis darunter (EDEKA Lindt), Lidl-Plus-Normalpreis nicht
  durchgestrichen (Amaryllis), REWE „0,50 € Bonus“ ist kein Preis, umbrochener Grundpreis „(1 kg =“ / „666.00)“,
  Bildseiten werden nicht gewählt, sobald der Prospekt irgendwo Text hat (Lidl ab 30.11.: nur 6 von 78 Seiten mit Text).
* Stand auf allen zehn Referenzsätzen (1251 Angebote): 0 falsch bestätigt, 0 falsch wahrscheinlich.

# Änderungen 0.9.1 → 0.9.2

Befund aus dem 0.9.1-Lauf (Diagnose vom 29.11., 07:07): Tabelle in gut 4 Minuten fertig (137 Artikel, frische Seiten
der Woche ab 30.11.), die Bildprüfung startete aber nicht – die SSH-Anmeldung am Jetson wartete gut 6 Minuten auf ein
Passwort im Terminal und brach dann ab. Danach blieb die Webseite auf „Passwort eingeben“ stehen, und ein erneuter
Start hätte die Bildprüfung nicht nachgeholt.

* Unbeaufsichtigter Jetson-Start: Ist `AF_JETSON_PASSWORT` im Startblock gesetzt, meldet sich der Pi ohne Terminal an
  (SSH über SSH_ASKPASS, `sudo -S` über die Standardeingabe). Das Passwort steht nur in der Umgebung des Laufs – in
  keiner Datei des Pakets, keinem Protokoll, keiner Diagnose und nicht in Git.
* Ohne Passwort: deutlicher Hinweis mit Signalton, bis zu drei Anmeldeversuche, der fehlgeschlagene Schritt steht auf
  der Webseite. Den Startblock erneut auszuführen holt die Bildprüfung nach (die Tabelle bleibt).
* Wochenwahl: von der Folgewoche nur die nächste, nicht schon die übernächste (ALDI und Lidl hatten Seiten aus
  zwei Wochen gemischt).

Textlesung (Fehlerbilder der siebten Pi-Tabelle, Prospekte ab 30.11.):
* Ein Preis für zwei Artikel (ALDI Orangen 1 kg (kg = 1.99) und Clementinen 750 g (kg = 2.65), beide 1.99): der Text
  ohne eigenen Preis bekommt ihn, wenn die Rechenprobe für beide Artikel aufgeht – sonst nicht (REWE: Milchschnitte
  5 x 28 g x 14.21 ergab zufällig den Preis des Mandeldrinks daneben).
* Plaketten sind keine Produktnamen: „Weitere / Varianten erhältlich“, „Farbvariante“, „Im Aufsteller … erhältlich“,
  „Gutes für alle.“. Gleich lautende Beschreibungen („Multimedia-Zubehör / Versch. Modelle; Stück“) sind dagegen
  keine wiederholten Plaketten.
* Zweite Größe unter einem Preis mit gleich gebauter Größenangabe („Ca. 150–175 cm hoch“ / „Ca. 175–200 cm hoch“)
  wird Variante desselben Artikels.
* Zuordnung mit Ablehnungsoption: Ein Preis ohne passenden Text bleibt ohne Beschreibung, statt einen passenden Preis
  von seinem Text zu verdrängen (PENNY: Grafik „ab 3.99“ schob „Knusperlen 2.99“ auf die Ritter-Tanne).
* Text in eng anliegenden gefüllten Kästchen ist eine Bildbeschriftung („Hosen gewebt, Flanell“, „Im Alu-Rahmen-Koffer
  59-teilig“) und keine Artikelbeschreibung.
* ALDI-Hinweis „Aktionsartikel stehen nur in begrenzter Anzahl …“ und Copyright-Zeilen sind Rechtstexte.

Siebte Pi-Tabelle (0.9.1, 18 frische Seiten der Woche ab 30.11., am Seitenbild geprüft, 139 Angebote): 132 richtig
gefunden (95,0 %), **0 von 66 bestätigten Zeilen falsch**, 1 falsch „wahrscheinlich“ (ALDI Google-Play-Karte mit dem
Namen „Im Aufsteller …“). Automatisch bestätigt 47,5 % (viele Non-Food-Seiten: Haushalt, Kleidung, Pflanzen).
Mit 0.9.2 auf denselben Seiten: 136 gefunden, 67 bestätigt, 0 falsch bestätigt, 0 falsch wahrscheinlich.

| Paket | richtig gefunden | bestätigt, aber falsch | automatisch bestätigt |
|---|---|---|---|
| 0.8.3 | 142/149 (95,3 %) | 0/91 (0 %) | |
| 0.8.4 | 119/131 (90,8 %) | 2/93 (2,2 %) | |
| 0.8.5 | 143/151 (94,7 %) | 0/94 (0 %) | 62,3 % |
| 0.9.1 | 132/139 (95,0 %) | 0/66 (0 %) | 47,5 % |

* Stand auf allen neun Referenzsätzen (1081 Angebote): 0 falsch bestätigt, 0 falsch wahrscheinlich.

# Änderungen 0.9.0 → 0.9.1

Befund aus dem ersten 0.9.0-Lauf (Diagnose vom 29.11.): Unter 18 gewählten Seiten war eine Lidl-Vollbildseite ohne
Textebene. Deshalb lief **der ganze Lauf in den alten OCR-/Bildweg** (56 min OCR auf dem Pi, danach freie Bildlesung
auf dem Jetson: 233 von 532 Anfragen in 11 Stunden, Pause im Nachtfenster). Die neue Bildprüfung startete gar nicht.
Gemessen: Der Jetson rechnet den Bildteil der Modelle auf der CPU (Einstellung aus dem Ausgangsstand); ein
896×896-Bild braucht 275 s, eine alte Bildanfrage 70–280 s.

* Bildseiten ohne Textebene in einem Prospekt mit Textebene werden bei der Seitenauswahl übersprungen (es gibt genug
  andere Angebotsseiten). Einzelne Bildseiten schicken den Lauf nicht mehr in den OCR-Weg; der läuft nur noch, wenn
  keine Seite eine Textebene hat (reine Bildprospekte).
* Bildprüfung schlanker: Ausschnitte höchstens 576 statt 896 Bildpunkte (der CPU-Bildteil wird dadurch mehrfach
  schneller), die zweite Reihenfolge der Preisfrage direkt nach der ersten (gleiches Bild), geprüft werden nur Zeilen,
  die dadurch hochgestuft werden können. Gegenprüfung bestätigter Zeilen nur mit `AF_BILD_GEGENPRUEFUNG=1`.
* Fortschritt zeigt die gemessene Dauer je Antwort und die geschätzte Restzeit.
* Rahmen liegt ganz außerhalb des Textes (verdeckte vorher bei kleinen Ausschnitten Buchstaben).
* Die Kurzdiagnose enthält jetzt auch Angebotstabelle (CSV/JSON), Bildprüfplan und Bildprüfbericht.

# Änderungen 0.8.5 → 0.9.0

**Neu: Bildprüfung auf dem Jetson.** Nach der Angebotstabelle prüfen Qwen (qwen3.5:4b) und Gemma (gemma4:e2b) lokal auf
dem Jetson jede Zuordnung Preis ↔ Artikel nach – mit Auswahlfragen statt freiem Lesen, denn Preise und Texte kommen
exakt aus der Textebene; offen ist nur, was zusammengehört:
* Frage „Preis“: Ausschnitt mit magenta umrahmtem Preis – zu welcher Beschreibung gehört er? Antworten: die eigene, die
  nächstbesten anderen Beschreibungen der Seite und „keine“. Dieselbe Frage noch einmal mit verschobener Reihenfolge
  (deckt Positionsvorlieben der Modelle auf).
* Gegenfrage „Artikel“: Beschreibung umrahmt – welcher der nahen Preise gehört dazu?
* Beide Modelle beantworten alle Fragen. Hochgestuft auf „bestätigt“ wird eine Zeile nur, wenn alle sechs Antworten
  mit der Textebene übereinstimmen und sie nur wegen der Lage offen war. Eine schon bestätigte Zeile wird nur
  herabgestuft, wenn beide Modelle in beiden Reihenfolgen widersprechen.
* Neue Spalte „Bildprüfung“ in CSV und Webtabelle. Die Tabelle steht sofort; die Bildprüfung läuft danach im
  Hintergrund (Whisper und Nachtjobs behalten Vorrang, Speicherpunkte überstehen Unterbrechungen).
* Messwerkzeuge: `pruefstand/csv_messung.py` (Pi-CSV gegen Referenz, inkl. Hoch-/Herabstufungen der Bildprüfung),
  `pruefstand/bild_messung.py` (dieselben Fragen an ein erreichbares Ollama, Messung an einer Referenz).
* Wichtig: Die Trefferquote der Bildmodelle ist noch nicht gemessen. Erst die nächste Pi-Tabelle zeigt, wie viele
  Hochstufungen richtig sind; die Regel ist deshalb streng (Einstimmigkeit beider Modelle in allen Fragen).

Sechste echte Pi-Tabelle (0.8.5, KW48) am Seitenbild geprüft: 17 Seiten, 151 Angebote. 143 richtig gefunden
(94,7 %), **0 von 94 bestätigten Zeilen falsch**, 1 falsch „wahrscheinlich“ (EDEKA-Fußnote „… 3,0 - 5,4 kg: 31.23 €“).

| Paket | richtig gefunden | bestätigt, aber falsch | automatisch bestätigt |
|---|---|---|---|
| 0.8.0 | 54/70 (77 %) | 4/48 (8,3 %) | |
| 0.8.1 | 112/128 (87,5 %) | 5/96 (5,2 %) | |
| 0.8.2 | 94/98 (95,9 %) | 1/59 (1,7 %) | |
| 0.8.3 | 142/149 (95,3 %) | 0/91 (0 %) | |
| 0.8.4 | 119/131 (90,8 %) | 2/93 (2,2 %) | |
| 0.8.5 | 143/151 (94,7 %) | 0/94 (0 %) | 62,3 % |

Korrekturen aus der sechsten Tabelle (danach auf diesen Seiten 149/151 gefunden, 99 bestätigt, 0 falsch):
* Tausenderpunkt in Mengen: „2.000-g-Packung“, „je 1.240 g“ (ALDI Junge Ente, PENNY Saftige Happen waren deshalb unsicher).
* Weiches Trennzeichen am Zeilenende: „Weih-/nachtsglas“ → „Weihnachtsglas“ (vorher „Weih nachtsglas“).
* Fußnoten mit Vergleichspreisen der letzten 30 Tage sind keine Angebote.
* Kaufland: „-50% UVP 19.99“ / „je 9.99*“ als eigener Mini-Rahmen unter der Beschreibung gehört zu ihr (Fensterwischer,
  Staubwedel fehlten), UVP aus der Zeile darüber.
* Kaufland: „AKTION 129.00“ über „[XTRA-Logo als Grafik] NUR 99.99“ → Normalpreis 129.00, Kartenpreis 99.99.
* Kurze Hinweisschilder im Bild („Geschnitten ideal als Schnitzel“) verlieren gegen echte Beschreibungen (PENNY
  Chicken-Wings/Hackfleisch waren vertauscht, beide unsicher).
* Wochenwahl: Endet der laufende Prospekt heute (Samstag) und ist der Prospekt ab Montag schon da, wird dieser genommen.
* Stand auf allen acht Referenzsätzen (942 Angebote): 0 falsch bestätigt, 0 falsch wahrscheinlich.

# Änderungen 0.8.4 → 0.8.5

Fünfte echte Pi-Tabelle (0.8.4, KW48) am Seitenbild geprüft: 16 neue Seiten plus Seite 2 des kleinen EDEKA-Prospekts,
131 Angebote. Von 93 bestätigten Zeilen waren 2 falsch (2,2 %): ALDI „Gänsekeule 2.99“ (Preis und Grundpreis des
Wildlachsfilets daneben) und Lidl Macadamia mit Streichpreis „15.11“ (Datum „Ab So. 15.11“). Bei ALDI Edelbitter fehlte
„85 %/90 %“ im Namen. Über die letzten beiden Pi-Tabellen: 2 von 184 bestätigten Zeilen falsch (1,1 %).

Verlauf auf jeweils unbekannten Seiten (Pi-Tabellen):

| Paket | richtig gefunden | bestätigt, aber falsch |
|---|---|---|
| 0.8.0 | 54/70 (77 %) | 4/48 (8,3 %) |
| 0.8.1 | 112/128 (87,5 %) | 5/96 (5,2 %) |
| 0.8.2 | 94/98 (95,9 %) | 1/59 (1,7 %) |
| 0.8.3 | 142/149 (95,3 %) | 0/91 (0 %) |
| 0.8.4 | 119/131 (90,8 %) | 2/93 (2,2 %) |

Korrekturen:
* Zwei Spalten in einem PDF-Textblock (ALDI verzahnt „Gänsekeule“ rechts und „Wildlachsfilet“ links) werden getrennt.
* Datumsangaben ohne Schlusspunkt („Ab So. 15.11“) und mit Minuszeichen („9.11.−14.11.“) sind keine Preise.
* EDEKA-Kleinprospekt: nur App-Preis gedruckt („APP-PREIS 0,40 € Rabatt 0.99“) → Normalpreis = App-Preis + Rabatt
  (1.39); vorher fehlte der Normalpreis bei allen fünf Angeboten.
* Prozentzeilen ohne Minus („85 %/90 %“) gehören zum Produktnamen; „Bonus“ ist eine Plakette.
* „ohne PENNY App 1.29“ links neben dem App-Preis wird auch mit etwas größerem Abstand zugeordnet.
* Stand auf allen sieben Referenzsätzen (791 Angebote): 0 falsch bestätigt, 0 falsch wahrscheinlich.

# Änderungen 0.8.3 → 0.8.4

Vierte echte Pi-Tabelle (0.8.3, KW48) am Seitenbild geprüft: 18 neue Seiten, 149 Angebote. 142 richtig (95,3 %),
davon 91 bestätigt, 20 wahrscheinlich, 31 unsicher. **Keine einzige bestätigte oder wahrscheinliche Zeile falsch**
(0 von 111). Die 6 falschen Zeilen standen alle unter „unsicher“; 1 Preis nur als Grafik (REWE-Pfeil).

Verlauf auf jeweils unbekannten Seiten (Pi-Tabellen):

| Paket | richtig gefunden | bestätigt, aber falsch |
|---|---|---|
| 0.8.0 | 54/70 (77 %) | 4/48 (8,3 %) |
| 0.8.1 | 112/128 (87,5 %) | 5/96 (5,2 %) |
| 0.8.2 | 94/98 (95,9 %) | 1/59 (1,7 %) |
| 0.8.3 | 142/149 (95,3 %) | 0/91 (0 %) |

Korrekturen (die unsicheren Fehlzeilen der vierten Tabelle):
* Zeilen mit Betrag sind keine App-Plaketten: „App 6.49“ ist der Preis ohne App (PENNY Pandoro), „XTRA: (1 kg = 7.11)“
  ein Grundpreis des Nachbarartikels (Kaufland-Olivenöl stand ohne Normalpreis da).
* „ohne“ / „PENNY“ / „App 6.49“ über drei Zeilen und links neben dem Preis wird erkannt.
* Kachelgrenzen entscheiden nur noch, wenn der Preis eindeutig darin oder davor liegt (ALDI: Preisschild ragt halb in
  den Nachbarkasten; Adventsteelichthalter/Räuchermann waren vertauscht).
* Werbezeilen nur in Großbuchstaben („45 MILLIONEN 6.400 PRODUKT-KATEGORIEN“) sind keine Beschreibung.
* „je 230 g 5.49, UVP 6.99“ ist ein Artikelpreis (PENNY Ritter Sport Bunter Teller / Tanne).
* Ein ab-Preis, der dem günstigsten Einzelpreis eines Textes entspricht, darf auch über ein Produktbild hinweg
  zugeordnet werden.
* Stand auf allen sechs Referenzsätzen (660 Angebote): 0 falsch bestätigt, 0 falsch wahrscheinlich.

# Änderungen 0.8.2 → 0.8.3

Dritte echte Pi-Tabelle (0.8.2, KW48) am Seitenbild geprüft: 14 neue Seiten, 98 Angebote. 94 richtig (95,9 %),
2 fehlend (Grafikpreise in REWE-Pfeilen), 2 fehlend sonst; von 59 bestätigten Zeilen 1 falsch (1,7 %).

Verlauf auf jeweils unbekannten Seiten (Pi-Tabellen):

| Paket | richtig gefunden | bestätigt, aber falsch |
|---|---|---|
| 0.8.0 | 54/70 (77 %) | 4/48 (8,3 %) |
| 0.8.1 | 112/128 (87,5 %) | 5/96 (5,2 %) |
| 0.8.2 | 94/98 (95,9 %) | 1/59 (1,7 %) |

* PENNY Gourmetschinken: „ohne PENNY / App 1.89“ steht als eigene Spalte 20 pt neben der Beschreibung und wurde nicht
  angefügt; der App-Preis 1.49 stand als Normalpreis in der Tabelle (die Rechenprobe passt zum App-Preis).
  → Seitenspalten bis 3,5 Grundschriftbreiten werden angefügt, und zusätzlich: steht ein „ohne … App“-Preis beim
  Hauptpreis, der keinem Angebot zugeordnet ist, wird die Zeile nie „bestätigt“.
* Mengen nach einem Gleichheitszeichen zählen in der Rechenprobe („je 6 St. = 117 - 129-g-Packg.“ Kinder Bueno,
  „Abtropfgewicht = 150 g“ Böklunder).
* Beträge direkt hinter einer Abkürzung werden gelesen („je Pckg.7.99“, REWE Staubfilterbeutel fehlte).
* Messwerkzeug: Namen werden zuerst am Wortanfang gesucht („gesalzen“ trifft nicht „ungesalzen“), dann in Komposita.
* Stand auf allen fünf Referenzsätzen (509 Angebote): 0 falsch bestätigt; fehlend nur 3 sonstige und 6 Grafikpreise.

# Änderungen 0.8.1 → 0.8.2

Zweite echte Pi-Tabelle (0.8.1, KW48) am Seitenbild geprüft: 13 neue Seiten, 128 Angebote. 112 richtig (87,5 %),
5 von 96 bestätigten Zeilen falsch (5,2 %; bei 0.8.0 waren es 8 %), 14 fehlend, 2 Grafikpreise.

* Neue Freigaberegel (drei Stufen). Über beide Pi-Tabellen waren alle 76 per Rechenprobe bestätigten Zeilen richtig,
  aber 9 von 68 nur über die Lage bestätigten falsch. Deshalb:
  **bestätigt** nur mit Rechenprobe (Menge × Grundpreis = Preis), **wahrscheinlich** bei eindeutiger Lage ohne
  zweite Prüfung (geht an die Bildprüfung), **unsicher** bei knapper oder widersprüchlicher Zuordnung.
* Lidl Plus mit „Normalpreis: 2.65“ im Text: Normalpreis und App-Preis werden jetzt richtig getrennt (Miracel Whip
  fehlte, Mandeln/Mister Choc ohne Normalpreis, Volvic ohne App-Preis). Ein App-Preis wird nur noch einem direkt
  benachbarten Normalpreis zugeordnet (der App-Preis 1.49 landete bei der Milch nebenan).
* Grundpreislisten „1 kg = 5.99/5.70/6.66“ sind keine Preise (Nestlé stand mit 6.66 € in der Tabelle).
* Rechenprobe versteht „Liter = 1.99“ (ALDI), „Je 60/100 g; 1 kg = 41.50/24.90“ und „200 / 300 ml“ (dadurch
  z. B. ALDI Chivas Regal 19.99 / The Glenlivet 24.99 bestätigt statt vertauscht).
* Bildbeschriftungen werden gegenüber fett gesetzten Produktnamen zuverlässiger erkannt (Lidl Wasserkocher hatte
  den Namen „2 spülmaschinengeeignete Behälter“); Kacheln zählen nur, wenn sie eine Produktbeschreibung enthalten.
* PENNY: ein großes Preisschild, das nur den Preis eines Artikeltextes wiederholt („Strumpf mit Elch je Stück 7.99“),
  wird nicht mehr als eigenes Angebot „4er-Packung 7.99“ geführt; ein Preis, der zu keinem Artikelpreis im Text
  passt („ab 1.99“ bei „Weihnachtsbaum-Deko … 2.99“), ist unsicher.
* Messung (alle vier Referenzsätze, 411 Angebote): 229 bestätigt, 95 wahrscheinlich, 80 unsicher, 0 falsch
  bestätigt; gefunden 98,5 % / 98,7 % / 100 % / 96,9 %.

# Änderungen 0.8.0 → 0.8.1

Erste echte Pi-Tabelle (0.8.0, KW48) am Seitenbild geprüft: Auf den 10 Seiten, die der Pi neu ausgewählt hatte
(ALDI, EDEKA, Lidl, PENNY), waren 54 von 70 Angeboten richtig, 4 Zeilen falsch und trotzdem bestätigt, 16 fehlten.
Alle Ursachen sind allgemein behoben; dieselben Seiten jetzt: 70 von 70 richtig, 0 stille Fehler, 76 % bestätigt.

* Kaufland fehlte: Die nächste Filiale (Lüneburg, PLZ 21339) lag außerhalb der Ort-Postleitzahl. → zusätzliche
  Postleitzahlen je Händler (`plz` in quellen.json / quellen-eigene.json), für Kaufland eingetragen.
* EDEKA S. 28: Bei viel Kleingedrucktem wurde der durchgestrichene Preis „4.79“ zum Hauptpreis „2.29“ gezählt;
  7 von 8 Angeboten fehlten. → ein vollständiger Betrag wird nie mit anderen Preisstücken verbunden; ein deutlich
  kleinerer Betrag direkt am Hauptpreis ist dessen Streich-/Vergleichspreis.
* PENNY „3 KAUFEN – entspricht 0.33 je Stück“ und „Einzelpreis je Stück 0.49“ wurden als Artikel bestätigt.
  → Mehrkauf- und Einzelpreis-Hinweise sind keine Artikel; Preisplaketten sind keine Beschreibung.
* Werbeüberschriften („Traditionelle Backkunst.“) und mehrfach gesetzte Plaketten („Aus Schleswig-Holstein“,
  „Kühlregal“) werden nicht mehr als Produktbeschreibung genommen.
* Lidl „Mit Lidl Plus“ steht zwischen Normalpreis 12.99 und App-Preis 9.99 und wurde dem falschen Preis
  zugeordnet (Pizzaplatte „9.99“ bestätigt). → die Plakette gehört zum Preis darunter bzw. rechts davon.
* ALDI: Die hochgestellte 2 in „m² = 0.28“ galt als App-Fußnote (Backform „2.99, App 0.99“; das Geschenkpapier
  fehlte). → Fußnoten nur als eigenständiges Zeichen am Preis und nur mit echtem App-Fußnotentext.
* ALDI: Mengenplaketten „240 g“, „12 Stück“ wurden als Produktname genommen. → stehen jetzt in der Beschreibung.
* Kacheln: auch umrandete Kästen und große Hintergrundbilder (ganze Spalten) trennen Angebote; ein Preis, der
  am Rand seines Textkastens hängt, gehört zu diesem Kasten.
* Varianten mit Bildbeschriftung über dem Preis und gemeinsamem Text (Lidl „Gusseisenbräter 29.99“ /
  „Gusseisentopf, Servierpfanne 29.99“ zu „SILVERCREST Gusseisen-Kochgeschirr“).
* Rahmen ohne fett gesetzten Namen (Bildbeschriftungen) werden nachrangig zugeordnet.
* Seitenauswahl: Prospekte der laufenden Woche haben Vorrang vor bereits veröffentlichten Folgewochen-Prospekten.
* Messung (`pruefstand/pdf_messung.py`): Entwicklung 135 Angebote, zurückgehalten 78, Pi-Seiten 70 – jeweils
  0 stille Fehler; gefunden 98,5 % / 98,7 % / 100 %; automatisch bestätigt 79 % / 76 % / 76 %.

# Änderungen 0.7.1 → 0.8.0

Neuer Hauptweg: Die Angebote werden direkt aus der **Textebene der Prospekt-PDFs** gelesen statt per Bild-OCR.

* Befund: Alle Wochenprospekte der Ortsquelle (REWE, PENNY, EDEKA, Kaufland, Lidl) enthalten jeden Preis, Namen, jede
  Menge und jeden Grundpreis als exakten Text mit Position und Schrift. Die Textebene wurde seit 0.5 zwar gelesen und
  gespeichert, ging aber nie in die Auswertung ein; die Erkennung lief ausschließlich über OCR. Die lokalen
  OCR-Nachprüfstufen verschlechterten das Ergebnis messbar (offene Punkte 1160 → 1393, Widersprüche 189 → 342).
* `angebote/pdfleser.py`: Preise aus der Preisschrift (auch getrennt gesetzte Euro/Cent, Cent über dem Punkt),
  Beschreibungsrahmen des Layouts, Gesamtzuordnung Preis ↔ Beschreibung (Abstand, aus sicheren Paaren gelernte Lage,
  Kacheln, Absatzstil) und **Rechenprobe Menge × Grundpreis = Preis** als unabhängiger Zeuge.
  Sonderfälle: App-/XTRA-Preise (Fußnoten, „ohne PENNY App 2.29“, Kaufland „KNÜLLER 1.69 / XTRA 1.49“),
  „ab“-Preise mit Varianten im Text (Pfanne 20/24/28 cm), Einzelartikel mit eigenem Preis neben gemeinsamem Text,
  Gruppenüberschriften (Nordmanntanne Größe M/L/XL), zwei Artikel in einem Textrahmen, „… oder …“-Alternativen.
* Freigabe „bestätigt“ nur mit unabhängiger Bestätigung (Rechenprobe, eindeutige Lage, Rabatt passt, Preis und Name in
  einer Zeile); sonst „unsicher“ mit Grund. Preise, die nur als Grafik gesetzt sind, werden als offen ausgewiesen.
* `angebote/wochentabelle.py`: Unmittelbar nach der Seitenauswahl entsteht in Sekunden die **Angebotstabelle der Woche**
  (Webseite `angebotstabelle.html` mit Suche, CSV, JSON, Datenbank-Quelle `prospekt_pdf`). Haben alle Seiten eine
  Textebene, ist der Lauf damit fertig; die stundenlange Bild-OCR läuft nur noch für reine Bildprospekte.
* Seitenauswahl: Standard ist jetzt die Stichprobe mit 3 Angebotsseiten je Händler; über
  `zustand/quellen-eigene.json` → `{"auswahl": {"modus": "alle"}}` auf alle Seiten umschaltbar.
* Kaufland als Händler ergänzt (örtliche Beilage über das Portal).
* Messung an echten Seiten (KW48, von Hand am Seitenbild geprüft, `pruefstand/pdf_messung.py`):
  Entwicklungsseiten 135 Angebote: 98,5 % gefunden, 0 stille Fehler, 78,5 % automatisch bestätigt.
  Zurückgehaltene Seiten 78 Angebote: erste Messung 4 stille Fehler (App-Preis als Normalpreis eingetragen), nach
  allgemeiner Korrektur 98,7 % gefunden, 0 stille Fehler, 76,9 % automatisch bestätigt. Die zurückgehaltenen Seiten
  sind damit nicht mehr unabhängig; die nächste Woche liefert neue Prüfseiten.
* Bisheriger Bildweg (OCR-Nachprüfung, Jetson): die Textebene wird dort jetzt ebenfalls genutzt (offene Punkte
  1160 → 476 auf 71 echten Seiten), sobald die OCR sie auf der Seite bestätigt.

# Änderungen 0.7.0 → 0.7.1

Erster echter Lauf von 0.7.0 auf dem Pi brach nach Abruf und Seitenauswahl ab:
`invalid literal for int() with base 10: '-'`.

* Ursache: Grundpreise unter 1 € werden gedruckt als „(1 kg = -.89)“. Der Preis-Ausdruck erlaubt einen Strich als
  Euro-Teil, vier Stellen in `autonomy/ledger.py` lasen ihn trotzdem mit `int()`. Mit den bisherigen Testseiten trat das
  nie auf. → Ein gemeinsames `money_cents()` für alle Stellen (ledger, variants, price_pipeline); Test mit dem
  Original-Fehlerbild.
* Ein Programmfehler auf einer einzelnen Seite hält nicht mehr den ganzen Lauf an: Die Seite bleibt mit dem offenen
  Befund `analysefehler` (Fehlerart und Fundstelle) im Bericht (`seiten_mit_analysefehler`), alle anderen Seiten werden
  ausgewertet.
* Startfehler werden mit Fundstelle gemeldet (Terminal, Webseite) und mit Traceback in `zustand/fehler.json` abgelegt.
* Diagnose-ZIP war bei ca. 280 Seiten 1,1 GB groß (alle Seitenbilder, Quell-PDFs, Speicherpunkte). → Kurzdiagnose als
  Standard (Berichte, Status, Fehler, Protokollenden, Seitenbilder bis 25 MB); Vollversion über `download-voll.zip`.
  Auch die automatisch am Laufende erzeugte Diagnose ist nur noch die Kurzfassung.
* Jetson-Auftrag: Pi und Jetson hielten den ganzen Auftrag im RAM (Grenze 320 MB). Bei allen Angebotsseiten
  (~280 Seiten à 2,5 MB) wäre der Lauf nach der lokalen Nachprüfung mit „Jetson-Auftrag zu groß“ stehen geblieben.
  → Auftrag wird dateiweise geschrieben, übertragen und entpackt (Prüfsumme je Datei), Grenze 1,2 GB; der Jetson
  prüft vorher seinen freien Speicher und entfernt Seitenbilder früherer Aufträge.
* Verwendete Seiten: 0.7.0 markierte alle ausgewählten Seiten schon beim Vorbereiten als verwendet, also auch die
  ~280 Seiten des abgebrochenen Laufs. Ein neues Paket hätte keine Angebotsseiten mehr gefunden. → Seiten gelten erst
  als verwendet, wenn der Lauf abgeschlossen ist oder eine Neuauswahl angefordert wird; der abgebrochene Lauf eines
  älteren Pakets gibt seine Seiten beim Paketwechsel automatisch wieder frei.
* Angebotsdatenbank: Die neueste Auswertung einer Prospektseite ersetzt frühere Einträge dieser Seite (vorher blieben
  anders gelesene Artikel eines älteren Laufs als Doppel stehen).
* Lokale Nachprüfung: Der Bericht über alle Seiten wurde nach je 4 OCR-Ausschnitten neu berechnet (bei 71 Seiten
  ~10 s je Neuberechnung, bei ~280 Seiten auf dem Pi viele Stunden je Stufe). → höchstens alle 10 Minuten.
* Geprüft mit dem echten Pi-Ablauf (ohne Jetson) auf den echten REWE- (34 S.) und PENNY-Prospekten (50 S.) dieser
  Woche: 71 Angebotsseiten ausgewählt, gerendert, OCR, Auswertung ohne Seitenfehler, 631 Datenbankeinträge.
  Stichprobe REWE S. 4: alle 9 Angebote mit richtigem Preis und Grundpreis, 8 automatisch bestätigt; ein
  Artikelname falsch gekürzt („il“ statt „Meine Lieblinge“).

# Änderungen 0.6.0 → 0.7.0

## Versionen und Paketwechsel

Fehler bis 0.6.0: Jedes Paket hieß `Angebotsfinder_060.zip` und meldete sich als 0.6.0. Ein neues Paket setzte den
vorhandenen Lauf fort: Die fertige Auswertung (`complete.json` gleicher Version), die eingefrorene Seitenauswahl
(`selected-sources-plan.json`) und der vorbereitete Datensatz wurden übernommen. Ohne „Andere Seiten auswählen“ zeigte
das neue Paket deshalb weiter die alten Seiten (z. B. 3 Lidl-Seiten aus dem Lauf mit den Sonderprospekten). Die
Webansicht eines älteren Pakets lief weiter, solange `core/server.py` gleich blieb.

* Paketversion `RELEASE` (util.py), getrennt vom internen Daten-/Protokollstand `VERSION = 0.6.0` (Pi-Jetson-Belege,
  Zustands- und Jetson-Ordner bleiben gültig). ZIP-Name, Startseite, Webansicht, Terminal, Health, Diagnose-ZIP zeigen
  die Paketversion und die Paketkennung (Prüfsumme des SHA-Manifests).
* Jeder Lauf trägt seine Paketkennung (`zustand/lauf.json`). Startet ein anderes Paket, wird der Lauf automatisch
  archiviert, ohne seine Seiten als verwendet zu markieren; Archiv, Angebotsdatenbank und Speicherpunkte bleiben.
* Webansicht: Neustart bei jedem Paketwechsel (Fingerabdruck über das ganze Paket statt über eine Datei).
* Installationsordner `<Version>-<Prüfsumme>`, fester Verweis `~/angebotsfinder-mehrseiten-060/aktuell`.

# Änderungen 0.5.9 → 0.6.0

Jede Änderung ist im Prüfstand gemessen (`pruefstand/ERGEBNIS.md`). Die Ursachen wurden zuerst an
konkreten Fehlern nachgewiesen, danach behoben.

## Erkennung

| Änderung | Nachgewiesene Ursache in 0.5.9 | Datei |
| --- | --- | --- |
| Hochgestellte Cent-Ziffern werden mit der Euro-Ziffer zu **einem** Betrag zusammengesetzt | OCR liefert „1.“ und „19“ getrennt → Scheinpreis 0,19 €, echter Preis 1,19 € fehlt („Cent-Beträge als Europreise“) | `autonomy/textnorm.py`, `ocr/price_pipeline.py`, `autonomy/ledger.py` |
| „-99“ → „-.99“ bei großen Preisziffern | OCR verschluckt den Punkt im Strichpreis | `autonomy/textnorm.py` |
| l/I/\| in Mengen- und Grundpreisangaben | „(1 \| = 1.19)“ wurde nicht als Grundpreis erkannt und als Verkaufspreis gewertet; „1-I-Packung“ ohne Menge → Beschreibung verworfen | `autonomy/textnorm.py` |
| Wörter derselben Zeile werden zu einem Beschreibungsblock zusammengeführt | „Kaffee“ \| „Crema“ wurden zwei Beschreibungen | `ocr/price_pipeline.py` |
| Kurze Non-Food-Beschreibungen zulässig | „Mistelzweig / mit Schleife“ (< 25 Buchstaben, keine Menge) fiel weg → Preis ging zum Nachbarn (PENNY-Gestecke-Muster) | `ocr/price_pipeline.py` |
| Wortregel „induktion\|herdarten\|ultrakompakt“ ersetzt durch Regel für kurze Merkmalshinweise | Regel für eine frühere Seite verwarf echte Produkte („Pfanne, induktionsgeeignet“) | `autonomy/ledger.py` |
| Rollenhinweise aus getrennt gelesenen Nachbarwörtern („ohne“ \| „App 0.99“, „nur“ \| „mit“ \| „App“) | Normalpreis als App-Preis erkannt und automatisch freigegeben (stiller Fehler) | `autonomy/textnorm.py`, `autonomy/ledger.py` |
| Variantenklauseln: Durchmesserzeichen „∅“ (U+2205), „je 9.99“ | Varianten 0/3 erkannt | `autonomy/variants.py`, `autonomy/ledger.py` |
| **Exklusive seitenweite Zuordnung** (Kuhn-Munkres, „nicht zuordnen“ als Option, globaler Abstand) | jeder Preis entschied allein; eine Beschreibung erhielt eigenen und Nachbarpreis (Kartoffel-/Rote-Bete-Fall) | `autonomy/assignment.py` |
| Lesungen derselben Preisstelle = ein Schild in der Zuordnung | zwei Lesungen des 0,99-€-Schilds verdrängten eine Nachbarbeschreibung (echte EDEKA-Altseite) | `autonomy/assignment.py` |
| **Widerspruchsprüfung** mit Strategien; Widersprüche nehmen Freigaben zurück | Widersprüche blieben unerkannt oder als isolierte Einzelbefunde | `autonomy/assignment.py`, `autonomy/pipeline.py` |
| Räumliche Objekt-Beschreibungs-Verknüpfung, Produktbildfläche `image_box` je Zeile | Objekte wurden nur bei ≥ 2 gemeinsamen Wörtern verknüpft (41 Zeilen ohne Objekt) | `autonomy/assignment.py`, `autonomy/graph.py` |
| Einheitliche Belegstruktur `af-belege-1` | Belege über viele Felder verstreut | `autonomy/belege.py`, `docs/DATENMODELL.md` |

## Beschaffung und Ablauf

* `beschaffung/`: selbstständiger Abruf (HTML/JSON → PDF oder Seitenbildfolge), Archiv nach Prüfsumme,
  Gültigkeit aus dem Text, Seiten-Fingerabdrücke gegen Wiederverarbeitung, Aufträge, Stichprobe/alle Seiten.
* Zeitplan Mo–Sa 06:40/18:40 per Benutzer-crontab, wird beim Start automatisch eingerichtet (ohne sudo).
* Hauptlauf ruft zuerst selbst ab; der Prüfsummen-/Upload-Weg aus 0.5.9 ist nur noch Rückfall.
* Bindung an genau 9 Seiten / 3 Händler aufgehoben (N Seiten, beliebige Händler). Jetson-Auftragsgrenzen angehoben.
* Bildmodell-Aufgaben: Vollprüfung bis 12 Seiten, darüber gezielt nur offene Befunde und Widersprüche.
* Jetson-Speicher: Der Pi schickt nur Seiten mit Bildmodell-Aufgaben; Auftragsgrenze 384 MB / 800 Dateien
  (das Installationsskript hält den Auftrag im RAM); die Ergebnisabholung nimmt Ausschnittbilder nur bis
  48 MB mit, Bericht und Status immer vollständig.

## Nachtrag: Angebotsseiten und Neuauswahl

* Seitenauswahl nur unter Angebotsseiten (≥ 4 gedruckte Preise je Seite; PDF-Text, sonst Schnell-OCR),
  über den Prospekt verteilt; Händler ohne Angebotsseiten tragen nichts bei.
* Alle Aufträge der jüngsten Woche werden zusammengeführt (vorher nur der jüngste Auftrag).
* „Andere Seiten auswählen“: Webknopf bzw. Anforderungsdatei; beim nächsten Start werden eigene Prozesse beendet,
  der Lauf archiviert, seine Seiten als verwendet markiert (`laufwechsel.py`).
* Jetson: Folgeauftrag in derselben Version möglich (abgeschlossener Auftrag wird abgelegt, laufender eigener
  geordnet gestoppt; bei ausstehender Whisper-Wiederherstellung wird nichts überschrieben).
* Webansicht eines früheren Pakets wird beim Start erkannt (Code-Fingerabdruck) und ersetzt.
* Erster echter Abruf auf dem Pi ausgewertet: Link-Sammler hielt Bildbeschreibungen und Element-IDs für Adressen
  (ALDI Nord) → nur echte Adressen, nach Relevanz sortiert, Karriere/Login/Rezepte ausgeschlossen; PENNY-Startpfad
  war falsch (404) → Suche zusätzlich ab Start- und Angebotsseite; HTTP-Status, Server, Kandidaten und übersprungene
  fremde Hosts im Abrufbericht; `--bericht`; eigene Quellen in `zustand/quellen-eigene.json`; Prospekt-Viewer-Hosts.
* Zweiter echter Abruf ausgewertet: Lidl lieferte Spielwarenmagazin/Tarif-Flyer statt Aktionsprospekt, vermutlich als
  Vorschaubilder; PENNY-Prospektlink steckte hinter einem Teaserbild; ALDI-Nord-PDF liegt auf prd.an-pcm.com →
  Wochen-/Aktionsprospekte bevorzugt, Sonderprospekte (Reisen, Tarife, Mobilfunk, Spielwaren, Urlaub …) ausgeschlossen,
  Teaserbilder beschreiben den umschließenden Link, Skript-/Bilddateien nie verfolgt, Bildfolgen erst ab 1200 px,
  bis zu 3 Prospekte je Händler, eigenes Anfragebudget für Seitenbilder, an-pcm.com für ALDI Nord,
  Lidl-Datenschnittstelle als Versuch; frühere Vorschaubild-Seiten werden nicht mehr ausgewählt.
* Prospektart am Inhalt (beschaffung/einordnung.py): Reise-, Tarif-, Spielwaren- und andere Sonderprospekte werden
  beim Abruf abgelehnt und aus dem Archiv nicht ausgewählt, unabhängig vom Dateinamen; je Seite zusätzlich per OCR-Text.
* Angebotsdatenbank `angebote.db` (datenbank.py): alle Artikel/Varianten mit Preisen, Status, Quelle, Belegverweis;
  Suche, Statistik, CSV-Export, Download auf der Webseite; bleibt bei Neuauswahl erhalten.
* Zweite Quelle: Angebotslisten der Händler-Webseiten (beschaffung/angebotsliste.py) per schema.org/JSON/Microdata,
  Abgleich mit der Prospekterkennung (Bestätigung bei gleichem Preis und Namen; Lücken werden gezählt).
* Standard-Auswahl „alle“ Angebotsseiten der Wochenprospekte statt 3 Stichprobenseiten.
* Webseiten-Angebotslisten standardmäßig aus (Wunsch: Prospekte als Hauptweg, unabhängig von Webseitenänderungen);
  optional als Gegencheck einschaltbar.
* (Bis hier blieb die Versionsnummer 0.6.0; ab 0.7.0 zählt die Paketversion hoch, siehe oben.)

## Nachtrag: Zeitungsbeilagen des eigenen Orts als Hauptquelle

Ursache: Die Händlerseiten lieferten Sonderprospekte (Lidl), Teaserbilder (PENNY) oder sperrten ab (REWE, EDEKA: 403).
Die Prospekte, die als Beilage in der Zeitung liegen, stehen vollständig auf öffentlichen Ortsseiten.

* `beschaffung/portale.py`: weekli-Ortsseite Bleckede als Hauptquelle (Prospektdaten und Download-Knopf der
  Prospektseiten; keine direkten Schnittstellenaufrufe). Auswahl nach Händlername, Postleitzahl des Markts
  (`standort.plz`), Gültigkeit und Prospektart.
* Live festgestellt: Beim ersten Abruf erzeugt das Portal das PDF und bricht nach ca. 45 s ab (kein Dateiende). MuPDF
  repariert solche Dateien stillschweigend, aber ohne Bilder ab der Abbruchstelle (REWE ab S. 20 von 34, EDEKA ab S. 8
  von 29; PENNY 50 S. und Lidl 78 S. ganz unlesbar). Spätere Abrufe lieferten die vollständigen Druck-PDFs mit sauberer
  Textebene (Artikel, Preise, Grundpreise). → PDF nur, wenn vollständig (`%%EOF`, Seitenzahl wie angekündigt);
  abgeschnittene PDFs werden nach 1 und 3 Minuten erneut geladen; erst danach die 2200-px-Seitenbilder (je Seite mit
  einer Wiederholung), verlustfrei als PDF gebündelt, Originale im Archiv.
* kaufDA-Ortsseite als unabhängige Soll-Liste; Abgleich je Händler (`soll_abgleich` im Abrufbericht).
* Händlerseiten-Suche nur noch, wenn die Ortsseite für den Händler nichts liefert (ALDI Nord).
* ALDI Nord: iPaper-Viewer mit „PDF herunterladen“ → `GetPDF.ashx` wird als Prospekt-PDF erkannt.
* Seitenbilder werden mit MuPDF verlustfrei eingebettet (vorher Pillow: ca. 500 MB RAM bei 78 Seiten).
* Prospekte vom Portal: Händlername im PDF-Text nicht erforderlich (EDEKA-PDF hat eine verstümmelte Textebene);
  Gültigkeit aus den Portaldaten.
* `quellen-eigene.json`: zusätzlich `standort`, `portale`, `namen`, `ausschluss`, `max_prospekte`, `min_bildhoehe`.

## Messung

* `pruefstand/erzeugen.py`, `lauf.py`, `auswerten.py`: echte OCR- und Zuordnungskette auf Seiten mit exakter Referenz;
  Kennzahlen gemäß Projektübergabe einschließlich „stiller Fehler“ (falsch, aber automatisch freigegeben).
* `auswerten.py` funktioniert mit jeder Referenz im gleichen Format, auch für echte Seiten.

## Unverändert

GPU-/Whisper-Koordination, Paperless-Fenster, Jetson-Bildmodell-Protokolle, Weboberfläche (ergänzt), Diagnose-ZIP (ergänzt).
