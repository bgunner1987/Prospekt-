# Architektur und eigenes Repository

## Bausteine

```
 Prospekt-Repository (Angebotsfinder)              Einkaufsliste-Repository (dieses Programm)
 ─────────────────────────────────────             ───────────────────────────────────────────
 Abruf → Erkennung (Pi) → Bildprüfung (Jetson)
        │
        ▼  schreibt (atomar)                         liest
   angebotstabelle.csv, angebote.csv  ─────────────►  angebotsdatei.py   CSV → Angebote (Vertrag: SCHNITTSTELLE.md)
                                                      abgleich.py        Begriffe, Komposita, Rangfolge, Kurzname
                                                      begriffe.json      Wörterbuch (+ zustand/begriffe-eigene.json)
                                                      listeneintrag.py   Zusatz anhängen / Ursprung zurückgewinnen
                                                      wunschliste.py     Wünsche → „Wunsch: …“ auf der Einkaufsliste
                                                      ha_api.py          Home Assistant REST-API
                                                      einkauf.py         Befehle, Lauf, Einrichtung, Sensor
                                                      cronplan.py        Benutzer-crontab
                                                      ki.py              Fragen/Antworten für den Jetson (asynchron)
                                                      jetson_textfragen.py  läuft per SSH auf dem Jetson
                                                      homeassistant/     Dashboard + Automationen (YAML)
                                                      paket.py           ZIP + Startblock
```

Die einzige Verbindung zwischen beiden Programmen ist die CSV. Kein gemeinsamer Code, kein gemeinsamer Zustand,
eigene Zeitpläne. Beide dürfen unabhängig ausfallen, aktualisiert und versioniert werden.

## Vorschlag: eigenes Repository `einkaufsliste-angebote`

Der Ordner `einkaufsliste/` ist so aufgebaut, dass er 1:1 als Wurzel eines eigenen Repositorys funktioniert.
Dort laufen dann die Tests (`.github/workflows/tests.yml`) und Releases.

```
einkaufsliste-angebote/
  README.md  CHANGELOG.md  SCHNITTSTELLE.md  ARCHITEKTUR.md
  einkauf.py  abgleich.py  angebotsdatei.py  listeneintrag.py  wunschliste.py
  ha_api.py  cronplan.py  ki.py  jetson_textfragen.py  paket.py
  begriffe.json
  homeassistant/   dashboard-ansicht.yaml, automation-*.yaml
  beispiele/       angebotstabelle-beispiel.csv (erfunden, für Demo und Tests)
  tests/
  .github/workflows/tests.yml
```

**Umzug mit Verlauf:** `git subtree split --prefix=einkaufsliste` erzeugt aus diesem Repository einen Zweig, der
nur die Geschichte des Ordners enthält. Er wird ins neue Repository gepusht. Danach im Prospekt-Repository den Ordner
entfernen und in `README.md`/`SCHNITTSTELLE` auf das neue Repository verweisen.

**Ablauf danach:**
1. Änderung pushen → GitHub Actions testet unter Python 3.9, 3.11, 3.13 (Pi) und lädt das Jetson-Programm unter 3.8.
2. Version in `einkauf.py` erhöhen, `CHANGELOG.md` ergänzen, Tag `v0.2.1` setzen → GitHub erstellt ein Release mit
   `Einkaufsliste_0.2.1.zip` und dem fertigen Startblock im Release-Text.
3. Auf dem Pi wie gewohnt: Startblock einfügen, ZIP hochladen.

**Vertrag absichern:** `SCHNITTSTELLE.md` und `beispiele/angebotstabelle-beispiel.csv` beschreiben, was die
Einkaufsliste erwartet. Im Prospekt-Repository kann ein kleiner Test prüfen, dass die erzeugte
`angebotstabelle.csv` die Pflichtspalten (Händler, Artikel, Preis €) behält. So fällt eine Umbenennung dort auf,
bevor die Einkaufsliste leer bleibt.

**Später möglich (nicht nötig):** eine Home-Assistant-Integration (HACS) statt des Pi-Programms. Sie müsste die CSV
über das Netz vom Pi holen. Der Pi-Weg ist einfacher und hält Home Assistant frei von Zusatzcode.
