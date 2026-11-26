# Angebotsfinder 0.5.9 – neuer Neunseitenversuch

Dieses Paket führt einen neuen Erkennungslauf auf dem Server-Pi und dem vorhandenen Jetson aus. Es enthält die Software, Modelle für die lokale OCR, den Webserver, die Jetson-Übergabe und Tests. Frühere Erkennungsergebnisse werden nicht als Ergebnis dieses Laufs übernommen.

## Start

1. Die ZIP auf dem iPhone oder Computer herunterladen.
2. Den im Chat ausgegebenen vollständigen Startblock auf dem Server-Pi als `user`, ohne vorangestelltes `sudo`, einfügen.
3. Den angezeigten Upload-Link öffnen und **Angebotsfinder_Neunseiten_059.zip** auswählen. Nach der Prüfung öffnet sich die Fortschrittsseite.
4. Das Terminal zunächst offen lassen. Die Quellensuche, das Rendern und die erste lokale OCR laufen vor der Jetson-Übergabe. Anschließend gegebenenfalls das SSH-/sudo-Passwort für den Jetson im Terminal eingeben.
5. Erst bei **ERKENNUNG LÄUFT** kann das Terminal geschlossen werden. CPU-Nachprüfung, Bildmodelle und Abholung arbeiten dann selbstständig weiter. **ERKENNUNG BEENDET** bezeichnet einen bereits abgeschlossenen gespeicherten Lauf.

Ein kleiner Stromverbrauch beweist keinen Stillstand. Die Website zeigt den tatsächlich überwachten Prozess, die aktuelle Stufe und gegebenenfalls den Grund einer Pause. Falls kein Prozess mehr arbeitet, wird das ausdrücklich angezeigt. Den gleichen Startblock erneut ausführen setzt gespeicherte Arbeit fort.

## Welche neun Seiten?

Der bevorzugte feste Versuch verwendet drei bisher unbenutzte Seiten je Händler:

| Händler | PDF-Seiten | Vollständiger Originalumfang |
| --- | --- | --- |
| PENNY | 11, 25, 38 | 46 Seiten |
| REWE | 8, 16, 26 | 32 Seiten |
| EDEKA | 7, 15, 22 | 26 Seiten |

Diese Auswahl wird vor der Erkennung festgelegt. Die drei vollständigen Original-PDFs sind **nicht in dieser Software-ZIP enthalten**. Die Software sucht sie anhand ihrer Prüfsummen in vorhandenen Projektordnern, in ZIP-Dateien und unter den hochgeladenen Quellen. Die im alten Paket enthaltenen sechs Einzelseiten reichen dafür nicht aus. Ein Internetabruf funktioniert nur, wenn die bekannte Quellenseite tatsächlich eine passende PDF-Verknüpfung liefert; das ist hier nicht nachgewiesen.

Fehlende Quellen erscheinen als **Warten auf vollständige Originalprospekte**. Die Website nimmt PDF-/ZIP-Dateien entgegen. Sie meldet keine laufende Erkennung, solange die benötigten Bilder fehlen.

Für andere neue Prospekte können drei vollständige PDFs mit **PENNY**, **REWE** beziehungsweise **EDEKA** im Dateinamen hochgeladen werden. Daraus wird vor der OCR ein neuer, gespeicherter Plan mit drei Seiten je Händler gebildet. Die Dateinamen legen ausschließlich die Händlerzugehörigkeit fest. Artikel und Preise werden automatisch erkannt und nicht vom Nutzer bestätigt.

## Wie sich die Verfahren ergänzen

1. **Originale und Geometrie:** PDF-Prüfsummen, tatsächlicher Seitenumfang, neue Seitenbilder und native PDF-Texte mit korrekten Koordinaten. Native PDF-Texte zählen nicht als zweites OCR-Verfahren.
2. **Text und Preisvorkommen:** PP-OCR liest alle Seiten. Weitere Ansichten prüfen Flächen, Kontext, Details und Kontrast. Vorhandenes Tesseract liefert eine zusätzliche Lesefamilie. Jeder gedruckte Preis bleibt als Vorkommen erhalten; ein Kontur- oder Objektfilter darf keine Preise entfernen.
3. **Unabhängige Bildabdeckung:** Beide vorhandenen Bildmodelle lesen zusätzlich überlappende Seitenbereiche. Das funktioniert auch dort, wo die OCR noch keinen Artikel gefunden hat.
4. **Produkte und Gruppen:** Separate Bildanfragen beschreiben sichtbare Produkte. Bereits gelesene Werbetexte und Preise werden für diese Anfragen mit dokumentierten Masken ausgeblendet. Die ursprünglichen Bilder bleiben unverändert. Objektbeschreibungen, Verpackungswörter und Positionen helfen anschließend bei der Gruppenbildung.
5. **Betrag, Preisart und Artikel:** Diese drei Beziehungen erhalten eigene Belege. Eine reine Zahlenanfrage bestätigt weder UVP/App/Grundpreis noch den Artikel. Benachbarte Angebote und widersprüchliche Lesungen bleiben getrennt.
6. **Varianten:** Zeilen wie unterschiedliche Pfannengrößen erhalten eigene Angebotspreise und gegebenenfalls eigene UVP. Gleiche Preise verschmelzen verschiedene Varianten nicht. Ein gedruckter ab-Preis bleibt an der Gruppe.
7. **Gezielte Wiederholung:** Jeder erkannte Artikel erhält eine Bildprüfung. Offene Zahlen bekommen bei geeigneter isolierter Stelle eine eigene Zahlenlesung; offene Zuordnungen eine Kontextansicht. Bei Widerspruch folgt höchstens eine zweite Modellrunde mit veränderter Ansicht. Zahlenlesungen behalten dabei dieselbe ursprüngliche Zahlenregion.
8. **Abschluss:** Eine begrenzte letzte OCR-Prüfung vergleicht neue Widersprüche. Ungelöste Fälle werden mit Rohbelegen exportiert. Der Ablauf wartet auf keine manuelle Artikelentscheidung und wiederholt unveränderte Aufgaben nicht endlos.

## Website und Downloads

Die lokale Website zeigt Fortschritt, aktuelle Wartezustände, alle neun Seiten und die erkannten Artikel-/Preisbeziehungen. Die Preistabelle enthält Varianten als einzelne Zeilen. Die Diagnose-ZIP enthält Originalausschnitte, OCR-Belege, Modellantworten, Prüfsummen, Ressourcenwerte und den tatsächlich verwendeten Seitenplan. SSH-Verbindungsdaten und Passwörter gehören nicht zum Diagnoseexport.

## Nachtbetrieb

Dieser Versuch darf ausdrücklich auch nachts rechnen. Das Paperless-Fenster **01:55 bis 04:15 Uhr, Europe/Berlin**, zusätzliche bekannte Reservierungen und laufende Import-/Klassifikationsjobs behalten Vorrang. Danach prüft ein eigener Timer die automatische Fortsetzung. Bei nicht lesbarem Steuerungszustand wird pausiert.

Die vorhandene GPU-Sperre und die Wiederherstellung von Whisper bleiben aktiv. Nach der Bildprüfung richtet sich Whisper nach seinem ursprünglichen Zeitplan; diese Version schreibt keinen neuen produktiven Tages-/Nachtplan. Ollama und die beiden bestehenden Modellrevisionen werden nicht aktualisiert.

Eigener Pi-Zustand: `~/angebotsfinder-mehrseiten-059/zustand/`. Eigene Jetson-Einheit: `angebotsfinder-mehrseiten-059.service` mit Wiederaufnahmetimer. Alte Versionsordner und Dienste werden nicht überschrieben.

## Was wurde hier geprüft?

Automatisierte Tests prüfen unter anderem den Start ohne vorhandenen Zustandsordner, echte lokale HTTP-Uploads/Downloads, neun echte PDF-Renderings aus erzeugten Test-PDFs, frische Datensätze, geometrische Zuordnungen, Varianten, Masken und Rohbelege, Wiederaufnahme sowie Nachtpausen und Dienstübergaben. GPU-/Ollama-Antworten und die OCR-Engine werden in Integrationstests simuliert; die neue Software wurde hier nicht auf dem Jetson des Nutzers ausgeführt.

Ein bestandener Softwaretest ist kein Nachweis einer höheren Erkennungsquote. Für die neun neuen Originalseiten gibt es hier noch keine gemessene Genauigkeit und keine zugesicherte Vollständigkeit. Die Website unterscheidet bestandene Belegprüfungen von nach allen Verfahren offen gebliebenen Fällen. Es findet kein automatischer Import in produktive Preisbestände statt.

Die früher gezeigte elektrische Leistung wird nur als Nutzerbeobachtung dokumentiert: ungefähr 7,6 W in Ruhe, meist 10–14 W und Spitzen um 20 W. Das sind keine gemessenen kWh dieses Laufs. Arbeitsspeicher, Laufzeit und andere verfügbare Ressourcenwerte werden separat protokolliert.

Tests im entpackten Programmordner: `python3 -B -m unittest discover -s tests -v`.
