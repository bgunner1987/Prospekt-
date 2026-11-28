#!/usr/bin/env python3
"""Einkaufsliste mit Angeboten – ergänzt die Home-Assistant-Einkaufsliste um aktuelle Prospektangebote.

  Butter          ->  Butter / Kerrygold Penny 1,99 · Meggle Lidl 2,19
  Hack            ->  Hack / Hackfleisch gemischt Penny 2,99 · Rinderhackfleisch Lidl 4,99

Eigenständiges Programm: liest nur die Angebotstabelle (CSV) der Prospekterkennung, schreibt nur in die
To-do-Liste von Home Assistant. Läuft auf dem Pi, Python 3.9+ ohne Zusatzpakete.

Befehle (Zustand standardmäßig in ~/einkaufsliste-angebote/zustand):
  einrichten        Home Assistant verbinden, Liste wählen, Vorschau, Zeitplan
  lauf              einmal abgleichen und die Liste ergänzen (das macht der Zeitplan alle 5 Minuten)
  probe             wie lauf, schreibt aber nichts – zeigt, was sich ändern würde
  suche WORT …      nur Angebotstabelle: was würde zu WORT vorgeschlagen? (ohne Home Assistant)
  demo              alles offline mit Beispieldaten vorführen
  status            letzter Lauf, Quellen, Jetson
  ki                offene Fragen am Jetson beantworten (nur wenn eingeschaltet)
  jetson-pruefen    nur prüfen, ob der Jetson jetzt frei wäre (lädt kein Modell)
  zeitplan anzeigen|einrichten|entfernen
  zuruecksetzen     alle Zusätze aus der Liste entfernen (z. B. vor dem Deinstallieren)
"""
import argparse
import copy
import datetime
import fcntl
import getpass
import hashlib
import json
import os
import sys
import time
from pathlib import Path

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))

import abgleich  # noqa: E402
import angebotsdatei  # noqa: E402
import cronplan  # noqa: E402
import ki  # noqa: E402
import listeneintrag  # noqa: E402
import wunschliste  # noqa: E402
from ha_api import HAFehler, HomeAssistant  # noqa: E402

VERSION = '0.2.0'
BASIS = Path.home() / 'einkaufsliste-angebote'
STANDARD = {
    'homeassistant': {'url': 'http://homeassistant.local:8123', 'token': '', 'liste': 'todo.einkaufsliste',
                      'ssl_pruefen': True, 'sensor': 'sensor.einkaufsliste_angebote'},
    'angebote': {'dateien': ['~/angebotsfinder-mehrseiten-060/zustand/angebotstabelle.csv',
                             '~/angebotsfinder-mehrseiten-060/zustand/angebote.csv'],
                 'status_ausschliessen': ['unsicher'], 'vorschau_tage': 3},
    'anzeige': {'trenner': ' / ', 'zwischen': ' · ', 'max_vorschlaege': 3, 'max_zeichen': 100, 'app_preis': True,
                'beschreibung': 'auto', 'im_namen': True, 'haendler_namen': {}},
    'wunschliste': {'liste': None, 'praefix': 'Wunsch: ', 'max_vorschlaege': 2, 'beschreibung': 'auto'},
    'zeitplan': {'minuten': 5, 'ki_minuten': 30},
    'ki': {'aktiv': False, 'weg': 'jetson', 'host': 'user@192.168.178.210', 'ssh_optionen': None,
           'ssh_datei': '~/angebotsfinder-mehrseiten-060/zustand/ssh.json', 'ollama_url': None,
           'modell': 'qwen3.5:4b-q4_K_M', 'budget_s': 240, 'min_frei_mib': 5000, 'sperrzeiten': ['01:55-04:15'],
           'erlaubt': [], 'angebote_einordnen': True, 'max_aufgaben': 40,
           'angebotsfinder_status': '~/angebotsfinder-mehrseiten-060/zustand/status.json'},
}


# ------------------------------------------------------------------ Hilfen

def _mischen(basis, eigen):
    out = copy.deepcopy(basis)
    for k, v in (eigen or {}).items():
        out[k] = _mischen(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _lesen(pfad, ersatz=None):
    try:
        return json.loads(Path(pfad).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ersatz


def _atomar(pfad, daten, geheim=False):
    pfad = Path(pfad)
    tmp = pfad.with_name('.' + pfad.name + '.neu')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if geheim else 0o644)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(daten, f, ensure_ascii=False, indent=1)
    os.replace(tmp, pfad)


class Sperre:
    def __init__(self, pfad):
        self.pfad = pfad
        self.datei = None

    def __enter__(self):
        self.datei = open(self.pfad, 'a')
        try:
            fcntl.flock(self.datei, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.datei.close()
            return False
        return True

    def __exit__(self, *_):
        if self.datei and not self.datei.closed:
            self.datei.close()


class Umgebung:
    def __init__(self, zustand):
        self.zustand = Path(zustand).expanduser()
        self.zustand.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.einstellungen_datei = self.zustand / 'einstellungen.json'
        self.cfg = _mischen(STANDARD, _lesen(self.einstellungen_datei, {}))

    def pfad(self, name):
        return self.zustand / name

    def speichern(self):
        _atomar(self.einstellungen_datei, self.cfg, geheim=True)

    def ha(self):
        h = self.cfg['homeassistant']
        token = h.get('token') or ''
        if not token and h.get('token_datei'):
            token = Path(h['token_datei']).expanduser().read_text().strip()
        if not token:
            raise HAFehler('Kein Home-Assistant-Token eingerichtet. Zuerst "einrichten" ausführen.')
        return HomeAssistant(h['url'], token, ssl_pruefen=h.get('ssl_pruefen', True))

    def woerterbuch(self):
        return abgleich.Woerterbuch.laden(self.pfad('begriffe-eigene.json'))

    def wissen(self):
        return ki.Wissen(self.pfad('ki-wissen.json'))


def angebote_laden(cfg, heute):
    a = cfg['angebote']
    alle, bericht = angebotsdatei.alle_lesen(a['dateien'])
    alter = {}
    for b in bericht:
        if b.get('geaendert'):
            alter[Path(b['datei']).name] = (time.time() - b['geaendert']) / 86400
    aktuell = angebotsdatei.aktuelle(alle, heute, a.get('vorschau_tage', 3), tuple(a.get('status_ausschliessen', ['unsicher'])), alter)
    return alle, aktuell, bericht


def _haendler_index(angebote, cfg):
    """Händlerwort -> Händler der Tabelle ('aldi' -> {'ALDI_NORD'}); auch bekannte Händler ohne Angebote."""
    eigene = cfg['anzeige'].get('haendler_namen') or {}
    index = {}
    for roh in {a.haendler for a in angebote} | set(abgleich.HAENDLER_NAMEN):
        for w in abgleich.haendler_woerter_von(roh, eigene):
            index.setdefault(w, set()).add(roh)
    return index


def eintrag_abgleichen(text, angebote, wb, wissen, cfg, heute, cache, nur_stark=False, haendler_index=None):
    """Ein Listeneintrag -> (suche, treffer, vorschläge, zusatztext).
    Ein genannter Händler wird zum Filter ('Handschuhe Aldi'); nur_stark: nur Treffer im Artikelnamen (Wunschliste)."""
    index = haendler_index if haendler_index is not None else _haendler_index(angebote, cfg)
    such_text, haendler = abgleich.haendler_aus_eintrag(text, set(index))
    if haendler:
        erlaubt = set().union(*(index[h] for h in haendler))
        angebote = [a for a in angebote if a.haendler in erlaubt]
    suche = abgleich.suche_bauen(such_text, wb)
    if suche.unbekannt and wissen and wissen.begriff(suche.schluessel):
        suche = abgleich.suche_bauen(such_text, wb, wissen.begriff(suche.schluessel))
    treffer = abgleich.treffer_finden(suche, angebote, wb, cache, wissen)
    if nur_stark:
        treffer = [t for t in treffer if t.staerke >= 2]
    anz = cfg['anzeige']
    vorschlaege = abgleich.auswaehlen(suche, treffer, anz.get('haendler_namen'), max(5, anz['max_vorschlaege']), heute)
    zusatz = abgleich.zusatztext(vorschlaege[:anz['max_vorschlaege']], heute, anz['zwischen'], anz['max_zeichen'], anz['app_preis'])
    return suche, treffer, vorschlaege, zusatz


def _haendler_namen(angebote, cfg):
    eigene = cfg['anzeige'].get('haendler_namen') or {}
    return {abgleich.haendler_name(a.haendler, eigene) for a in angebote} | set(abgleich.HAENDLER_NAMEN.values()) | set(eigene.values())


def _stand_text(bericht, heute):
    ok = [b for b in bericht if b.get('status') == 'ok']
    if not ok:
        return None
    zeit = datetime.datetime.fromtimestamp(max(b['geaendert'] for b in ok))
    return f'Stand der Angebote: {zeit:%d.%m. %H:%M}'


# ------------------------------------------------------------------ Lauf

def lauf(umg, trocken=False, still=False, heute=None, ausgabe=print):
    cfg = umg.cfg
    heute = heute or datetime.date.today()
    with Sperre(umg.pfad('lauf.lock')) as frei:
        if not frei:
            if not still:
                ausgabe('Ein anderer Lauf ist gerade aktiv.')
            return {'status': 'beschaeftigt'}
        _log_kuerzen(umg.pfad('lauf.log'))
        status = {'version': VERSION, 'zeit': time.time(), 'trocken': trocken, 'fehler': []}
        alle, aktuell, bericht = angebote_laden(cfg, heute)
        status.update(quellen=bericht, angebote_gesamt=len(alle), angebote_aktuell=len(aktuell))
        if not any(b['status'] == 'ok' for b in bericht):
            status['fehler'].append('Keine Angebotstabelle lesbar: ' + '; '.join(f"{b['datei']} ({b['status']})" for b in bericht))
            if not trocken:
                _atomar(umg.pfad('status.json'), status)
            ausgabe(_zeit() + ' ' + status['fehler'][-1] + ' – Liste bleibt unverändert.')
            return status
        ha = umg.ha()
        liste = cfg['homeassistant']['liste']
        eintraege = ha.eintraege(liste)
        modus = cfg['anzeige'].get('beschreibung', 'auto')
        mit_beschreibung = modus == 'ja' or (modus == 'auto' and ha.beschreibung_moeglich(liste))
        # Zusatz im Namen (Standard) oder – wenn abgeschaltet und die Liste es kann – nur in der Beschreibung
        im_namen = bool(cfg['anzeige'].get('im_namen', True)) or not mit_beschreibung
        wb, wissen = umg.woerterbuch(), umg.wissen()
        gedaechtnis = _lesen(umg.pfad('gedaechtnis.json'), {}) or {}
        namen = _haendler_namen(alle, cfg)
        trenner = cfg['anzeige']['trenner']
        stand = _stand_text(bericht, heute)
        cache, ergebnisse, aenderungen, uebersicht = {}, [], [], []
        index = _haendler_index(alle, cfg)
        wl = cfg['wunschliste']
        wunsch_gedaechtnis = _lesen(umg.pfad('wuensche.json'), {}) or {}
        for e in eintraege:
            uid, summary = e['uid'], e['summary']
            if wl.get('liste') and wunschliste.ist_wunsch_eintrag(e, wunsch_gedaechtnis, wl.get('praefix')):
                continue  # gehört der Wunschliste
            original = listeneintrag.ursprung(summary, uid, gedaechtnis, trenner, namen, cfg['anzeige']['zwischen'])
            suche, treffer, vorschlaege, zusatz = eintrag_abgleichen(original, aktuell, wb, wissen, cfg, heute, cache,
                                                                     haendler_index=index)
            ergebnisse.append((suche, treffer))
            nachher = listeneintrag.neuer_text(original, zusatz, trenner) if im_namen else original
            a = listeneintrag.Aenderung(uid=uid, vorher=summary, nachher=nachher, original=original)
            if mit_beschreibung:
                neu = listeneintrag.neue_beschreibung(e.get('description'), [v.zeile(heute) for v in vorschlaege[:5]], stand)
                a.beschreibung_vorher, a.beschreibung_nachher = e.get('description'), neu
                a.beschreibung_aendern = (e.get('description') or None) != (neu or None)
            aenderungen.append(a)
            uebersicht.append({'eintrag': original, 'text': nachher,
                               'vorschlaege': [v.als_dict(heute) for v in vorschlaege[:cfg['anzeige']['max_vorschlaege']]]})
        geaendert = 0
        for a in aenderungen:
            if not a.noetig:
                continue
            if trocken:
                geaendert += 1
                continue
            try:
                ha.eintrag_aendern(liste, a.uid, a.nachher if a.name_aendern else None, a.beschreibung_nachher, a.beschreibung_aendern)
                geaendert += 1
                ausgabe(f'{_zeit()} {a.vorher!r} -> {a.nachher!r}' if a.name_aendern else f'{_zeit()} Beschreibung: {a.original!r}')
            except HAFehler as exc:
                status['fehler'].append(f'{a.original}: {exc}')
                a.nachher = a.vorher
        status.update(eintraege=len(eintraege), mit_angebot=sum(1 for u in uebersicht if u['vorschlaege']), geaendert=geaendert,
                      beschreibung=mit_beschreibung, uebersicht=uebersicht)
        wunsch_aktionen, wunsch_uebersicht = [], []
        if wl.get('liste'):
            try:
                wunsch_aktionen, wunsch_uebersicht = _wunschliste(umg, ha, eintraege, aenderungen, wunsch_gedaechtnis, alle, aktuell,
                                                                  wb, wissen, cache, index, heute, mit_beschreibung, ergebnisse,
                                                                  status, trocken, ausgabe)
            except HAFehler as exc:
                status['fehler'].append(f'Wunschliste: {exc}')
        status['wuensche'] = wunsch_uebersicht
        if trocken:
            return dict(status, aenderungen=aenderungen, wunsch_aktionen=wunsch_aktionen)
        _atomar(umg.pfad('gedaechtnis.json'), {a.uid: {'original': a.original, 'geschrieben': a.nachher, 'zeit': time.time()}
                                               for a in aenderungen})
        _sensor(umg, ha, status, uebersicht, aktuell, stand, wunsch_uebersicht)
        if cfg['ki'].get('aktiv'):
            fragen = ki.fragen_sammeln(ergebnisse, aktuell, wissen, einordnen=cfg['ki'].get('angebote_einordnen', True))
            _atomar(umg.pfad('ki-fragen.json'), fragen)
            status['ki_fragen'] = {k: len(fragen[k]) for k in ('begriffe', 'pruefen', 'einordnen')}
        _atomar(umg.pfad('status.json'), status)
        for f in status['fehler']:
            ausgabe(f'{_zeit()} FEHLER {f}')
        if not still and not geaendert:
            ausgabe(f'{_zeit()} {len(eintraege)} Einträge, {status["mit_angebot"]} mit Angebot, nichts zu ändern.')
        return status


def _wunschliste(umg, ha, eintraege, aenderungen, gedaechtnis, alle, aktuell, wb, wissen, cache, index, heute,
                 mit_beschreibung, ergebnisse, status, trocken, ausgabe):
    """Wünsche im Angebot auf die Einkaufsliste setzen bzw. wieder wegräumen (Regeln: wunschliste.py)."""
    cfg = umg.cfg
    wl, anz = cfg['wunschliste'], cfg['anzeige']
    liste, wliste = cfg['homeassistant']['liste'], wl['liste']
    wuensche = ha.eintraege(wliste)
    modus = wl.get('beschreibung', 'auto')
    wunsch_beschreibung = modus == 'ja' or (modus == 'auto' and ha.beschreibung_moeglich(wliste))
    treffer_je = {}
    for w in wuensche:
        suche, treffer, vorschlaege, _ = eintrag_abgleichen(w['summary'], aktuell, wb, wissen, cfg, heute, cache,
                                                            nur_stark=True, haendler_index=index)
        treffer_je[w['uid']] = (suche, vorschlaege)
        ergebnisse.append((suche, treffer))
    # nach den Änderungen dieses Laufs: Texte, wie sie jetzt auf der Liste stehen
    offen = {e['uid']: dict(e) for e in eintraege}
    for a in aenderungen:
        if a.uid in offen:
            offen[a.uid]['summary'] = a.nachher
    normale = {abgleich.suche_bauen(a.original, wb).schluessel for a in aenderungen}
    aktionen, neu, uebersicht = wunschliste.planen(
        wuensche, treffer_je, offen, gedaechtnis, wl, heute, {a.schluessel for a in alle}, normale,
        mit_beschreibung=mit_beschreibung, wunsch_beschreibung=wunsch_beschreibung, trenner=anz['trenner'],
        zwischen=anz['zwischen'], max_zeichen=anz['max_zeichen'], app_preis=anz['app_preis'])
    status.update(wuensche_offen=len(wuensche), wuensche_im_angebot=sum(1 for u in uebersicht if u['vorschlaege']))
    if trocken:
        return aktionen, uebersicht
    bekannt = set(offen)
    neue = []
    for a in sorted(aktionen, key=lambda x: ['entfernen', 'aendern', 'wunsch_beschreibung', 'hinzufuegen'].index(x.art)):
        try:
            if a.art == 'entfernen':
                ha.eintrag_entfernen(liste, a.uid)
                ausgabe(f'{_zeit()} Wunsch entfernt: {a.alt!r}')
            elif a.art == 'aendern':
                ha.eintrag_aendern(liste, a.uid, a.text if a.text != a.alt else None, a.beschreibung, mit_beschreibung)
                ausgabe(f'{_zeit()} {a.alt!r} -> {a.text!r}')
            elif a.art == 'wunsch_beschreibung':
                ha.eintrag_aendern(wliste, a.uid, None, a.beschreibung, True)
            elif a.art == 'hinzufuegen':
                ha.eintrag_hinzufuegen(liste, a.text, a.beschreibung if mit_beschreibung else None)
                neue.append(a)
                ausgabe(f'{_zeit()} Wunsch auf die Einkaufsliste: {a.text!r}')
        except HAFehler as exc:
            status['fehler'].append(f'Wunsch {a.text or a.alt}: {exc}')
            if a.art in ('aendern', 'hinzufuegen'):
                neu[a.wunsch_uid].update(uid=None, geschrieben=None, angebote=[]) if a.art == 'hinzufuegen' else \
                    neu[a.wunsch_uid].update(geschrieben=a.alt)
    if neue:  # uid der neuen Einträge nachschlagen
        frisch = [e for e in ha.eintraege(liste) if e['uid'] not in bekannt]
        for a in neue:
            treffer = next((e for e in frisch if e['summary'].strip() == a.text.strip()), None)
            if treffer:
                frisch.remove(treffer)
                neu[a.wunsch_uid].update(uid=treffer['uid'], geschrieben=treffer['summary'])
    _atomar(umg.pfad('wuensche.json'), neu)
    return aktionen, uebersicht


def _sensor(umg, ha, status, uebersicht, aktuell, stand, wunsch_uebersicht=()):
    name = umg.cfg['homeassistant'].get('sensor')
    if not name:
        return
    attribute = {'friendly_name': 'Einkaufsliste – Angebote', 'icon': 'mdi:sale',
                 'eintraege': [u for u in uebersicht if u['vorschlaege']], 'ohne_angebot': [u['eintrag'] for u in uebersicht if not u['vorschlaege']],
                 'wuensche': [u for u in wunsch_uebersicht if u['vorschlaege']],
                 'wuensche_ohne_angebot': [u['wunsch'] for u in wunsch_uebersicht if not u['vorschlaege']],
                 'angebote_aktuell': len(aktuell), 'stand': stand, 'version': VERSION}
    fingerabdruck = hashlib.sha1(json.dumps([status['mit_angebot'], attribute], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    letzter = _lesen(umg.pfad('sensor.json'), {}) or {}
    # nach einem HA-Neustart ist ein über die API gesetzter Sensor weg: spätestens alle 15 Minuten neu setzen
    if letzter.get('fingerabdruck') == fingerabdruck and time.time() - letzter.get('zeit', 0) < 900:
        return
    attribute['aktualisiert'] = datetime.datetime.now().isoformat(timespec='seconds')
    try:
        ha.sensor_setzen(name, status['mit_angebot'], attribute)
        _atomar(umg.pfad('sensor.json'), {'fingerabdruck': fingerabdruck, 'zeit': time.time()})
    except HAFehler as exc:
        status['fehler'].append(f'Sensor {name}: {exc}')


def _zeit():
    return datetime.datetime.now().strftime('%d.%m. %H:%M')


def _log_kuerzen(pfad, grenze=2 * 1024 * 1024):
    try:
        if pfad.stat().st_size > grenze:
            daten = pfad.read_bytes()[-512 * 1024:]
            pfad.write_bytes(daten[daten.find(b'\n') + 1:])
    except OSError:
        pass


# ------------------------------------------------------------------ KI / Jetson

def ki_lauf(umg, still=False, nur_pruefen=False, ausgabe=print):
    einst = umg.cfg['ki']
    if not einst.get('aktiv') and not nur_pruefen:
        if not still:
            ausgabe('Jetson-Abgleich ist ausgeschaltet ("ki": {"aktiv": true} in einstellungen.json).')
        return {'status': 'aus'}
    with Sperre(umg.pfad('ki.lock')) as frei:
        if not frei:
            return {'status': 'beschaeftigt'}
        if nur_pruefen:
            try:
                ergebnis = ki.ausfuehren([], einst, nur_pruefen=True)
            except ki.KIFehler as exc:
                ergebnis = {'status': 'fehler', 'grund': str(exc)}
            ausgabe(f"Jetson: {ergebnis.get('status')} – {ergebnis.get('grund') or ''}")
            if ergebnis.get('diagnose'):
                ausgabe(json.dumps(ergebnis['diagnose'], ensure_ascii=False, indent=1))
            return ergebnis
        fragen = _lesen(umg.pfad('ki-fragen.json'), {}) or {}
        aufgaben = ki.aufgaben_bauen(fragen, einst.get('max_aufgaben', 40))
        if not aufgaben:
            if not still:
                ausgabe('Keine offenen Fragen für den Jetson.')
            return {'status': 'nichts'}
        try:
            ergebnis = ki.ausfuehren(aufgaben, einst)
        except ki.KIFehler as exc:
            ergebnis = {'status': 'fehler', 'grund': str(exc), 'antworten': {}}
        wissen = umg.wissen()
        zaehler = ki.antworten_auswerten(aufgaben, ergebnis.get('antworten') or {}, wissen, einst.get('modell', ''))
        if any(zaehler[k] for k in ('begriffe', 'urteile', 'einordnungen')):
            wissen.aufraeumen()
            wissen.speichern()
        stand = {'zeit': time.time(), 'status': ergebnis.get('status'), 'grund': ergebnis.get('grund'), 'aufgaben': len(aufgaben),
                 'antworten': len(ergebnis.get('antworten') or {}), 'neu': zaehler, 'diagnose': ergebnis.get('diagnose')}
        _atomar(umg.pfad('ki-status.json'), stand)
        if not still or ergebnis.get('status') in ('ok', 'teilweise', 'fehler'):
            ausgabe(f"{_zeit()} Jetson: {ergebnis.get('status')} – {stand['antworten']}/{len(aufgaben)} "
                    f"beantwortet, neu: {zaehler}{' – ' + ergebnis['grund'] if ergebnis.get('grund') else ''}")
        if any(zaehler[k] for k in ('begriffe', 'urteile', 'einordnungen')):
            lauf(umg, still=True, ausgabe=ausgabe)
        return stand


# ------------------------------------------------------------------ Befehle

def befehl_einrichten(umg, args):
    h = umg.cfg['homeassistant']
    print(f'Einkaufsliste mit Angeboten {VERSION} – Einrichtung (Zustand: {umg.zustand})\n')
    url = args.url or input(f'Adresse von Home Assistant [{h["url"]}]: ').strip() or h['url']
    print('Langzeit-Zugangstoken: in Home Assistant unten links auf den eigenen Namen → Sicherheit →'
          ' "Langlebige Zugangstoken" → Token erstellen.')
    token = (Path(args.token_datei).expanduser().read_text().strip() if args.token_datei
             else getpass.getpass('Token einfügen (Eingabe bleibt unsichtbar; leer = bisherigen behalten): ').strip()) or h.get('token', '')
    ha = HomeAssistant(url, token, ssl_pruefen=h.get('ssl_pruefen', True))
    print('Verbindung:', ha.pruefen())
    listen = ha.todo_listen()
    if not listen:
        raise SystemExit('Keine To-do-Liste in Home Assistant gefunden.')
    vorschlag = next((i for i, l in enumerate(listen) if l['entity_id'] == h.get('liste')), None)
    if vorschlag is None:
        vorschlag = next((i for i, l in enumerate(listen) if any(w in l['entity_id'] for w in ('einkauf', 'shopping'))), 0)
    if args.liste:
        gewaehlt = args.liste
    else:
        for i, l in enumerate(listen, 1):
            besch = 'mit Beschreibung' if int(l['funktionen'] or 0) & 64 else 'ohne Beschreibung'
            print(f'  {i}) {l["name"]}  ({l["entity_id"]}, {l["offen"]} offen, {besch})')
        wahl = input(f'Welche Liste soll ergänzt werden? [{vorschlag + 1}]: ').strip()
        gewaehlt = listen[int(wahl) - 1 if wahl else vorschlag]['entity_id']
    h.update(url=url, token=token, liste=gewaehlt)
    wl = umg.cfg['wunschliste']
    andere = [l for l in listen if l['entity_id'] != gewaehlt]
    if args.wunschliste is not None:
        wl['liste'] = args.wunschliste or None
    elif andere:
        print('\nWunschliste (optional): Wünsche wie "Ofenkäse" oder "Handschuhe Aldi" landen als "Wunsch: …" auf der'
              ' Einkaufsliste, sobald sie im Angebot sind.')
        print('  0) keine Wunschliste')
        for i, l in enumerate(andere, 1):
            print(f'  {i}) {l["name"]}  ({l["entity_id"]})')
        vor = next((i for i, l in enumerate(andere, 1) if l['entity_id'] == wl.get('liste')), None)
        if vor is None:
            vor = next((i for i, l in enumerate(andere, 1) if 'wunsch' in l['entity_id']), 0)
        wahl = input(f'Welche Liste ist die Wunschliste? [{vor}]: ').strip()
        n = int(wahl) if wahl else vor
        wl['liste'] = andere[n - 1]['entity_id'] if n else None
    else:
        print('\nTipp: Für eine Wunschliste in Home Assistant eine zweite To-do-Liste anlegen (Einstellungen → Geräte & Dienste'
              ' → Integration hinzufügen → "Lokale To-do-Liste", Name "Wunschliste") und die Einrichtung erneut starten.')
    umg.speichern()
    print(f'\nGespeichert in {umg.einstellungen_datei} (nur für diesen Benutzer lesbar).')
    _, aktuell, bericht = angebote_laden(umg.cfg, datetime.date.today())
    for b in bericht:
        print(f"  Angebotsdatei {b['datei']}: {b['status']}" + (f", {b['zeilen']} Zeilen" if b.get('zeilen') is not None else ''))
    print(f'  davon jetzt gültig: {len(aktuell)}\n')
    befehl_probe(umg, args)
    if args.ja or input('\nZeitplan einrichten (alle %d Minuten)? [J/n]: ' % umg.cfg['zeitplan']['minuten']).strip().lower() in ('', 'j', 'ja', 'y'):
        for z in _zeitplan(umg):
            print('  ' + z)
    if args.ja or input('Jetzt einmal ausführen und die Liste ergänzen? [J/n]: ').strip().lower() in ('', 'j', 'ja', 'y'):
        lauf(umg)
    print('\nFERTIG. Rückgängig machen: einkauf.py zuruecksetzen; Zeitplan entfernen: einkauf.py zeitplan entfernen')


def _programmpfad():
    aktuell = BASIS / 'aktuell' / 'einkauf.py'
    return aktuell if aktuell.is_file() and aktuell.resolve() == Path(__file__).resolve() else Path(__file__).resolve()


def _zeitplan(umg):
    z = umg.cfg['zeitplan']
    return cronplan.einrichten(_programmpfad(), umg.zustand, z['minuten'], z['ki_minuten'], bool(umg.cfg['ki'].get('aktiv')))


def befehl_probe(umg, args):
    status = lauf(umg, trocken=True)
    if status.get('status') == 'beschaeftigt' or 'aenderungen' not in status:
        return
    print(f"{status['eintraege']} offene Einträge, {status['angebote_aktuell']} gültige Angebote"
          f" ({'mit' if status['beschreibung'] else 'ohne'} Beschreibung).")
    for a in status['aenderungen']:
        zeichen = '→' if a.name_aendern else '='
        print(f'  {a.vorher!r:40} {zeichen} {a.nachher!r}' if a.name_aendern else f'  {a.vorher!r:40} = unverändert')
        if a.beschreibung_aendern and a.beschreibung_nachher:
            for z in a.beschreibung_nachher.splitlines():
                print('        ' + z)
    if umg.cfg['wunschliste'].get('liste'):
        print(f"Wunschliste: {status.get('wuensche_offen', 0)} Wünsche, {status.get('wuensche_im_angebot', 0)} im Angebot.")
        texte = {'hinzufuegen': 'neu auf die Einkaufsliste', 'aendern': 'aktualisieren', 'entfernen': 'Angebot vorbei, entfernen',
                 'wunsch_beschreibung': 'Beschreibung auf der Wunschliste aktualisieren'}
        for a in status.get('wunsch_aktionen', []):
            print(f"  {texte[a.art]}: {a.text or a.alt or ''}")


def befehl_suche(umg, args):
    heute = _datum(args.heute)
    _, aktuell, bericht = angebote_laden(umg.cfg, heute)
    wb, wissen = umg.woerterbuch(), umg.wissen()
    print(f'{len(aktuell)} gültige Angebote aus ' + ', '.join(f"{Path(b['datei']).name} ({b['status']})" for b in bericht))
    for wort in args.werte:
        suche, treffer, vorschlaege, zusatz = eintrag_abgleichen(wort, aktuell, wb, wissen, umg.cfg, heute, {})
        art = {'wort': f'Begriff {suche.begriff}', 'unterart': f'Unterart von {suche.begriff}',
               'kompositum': f'zusammengesetzt aus {suche.begriff}', 'unbekannt': 'nicht im Wörterbuch'}[suche.art]
        print(f'\n{wort}  [{art}]')
        print(f'  Liste:  {listeneintrag.neuer_text(wort, zusatz, umg.cfg["anzeige"]["trenner"])}')
        for t in sorted(treffer, key=lambda t: (-t.staerke, t.angebot.preis_cent))[:args.anzahl]:
            a = t.angebot
            stark = 'Name' if t.staerke == 2 else 'Beschreibung'
            jet = '' if t.ki is None else (' Jetson: passt' if t.ki else ' Jetson: passt nicht')
            print(f'   {abgleich.haendler_name(a.haendler):9} {abgleich.euro(a.preis_cent):>6}  {a.artikel[:60]}'
                  f'  [{stark}, {a.status}{jet}]')


def befehl_demo(umg, args):
    heute = datetime.date(2026, 12, 1)
    cfg = copy.deepcopy(umg.cfg)
    cfg['angebote']['dateien'] = [str(HIER / 'beispiele' / 'angebotstabelle-beispiel.csv')]
    _, aktuell, _ = angebote_laden(cfg, heute)
    wb = abgleich.Woerterbuch.laden()
    print(f'Beispieltabelle (erfundene Angebote) mit {len(aktuell)} gültigen Angeboten, Stichtag {heute:%d.%m.%Y}.\n')
    for eintrag in ['Butter', 'Hack', 'Rinderhack', 'Klopapier', 'Milch', '2x Spülmittel', 'Nudeln', 'Eis', 'Kerrygold Butter',
                    'Erdnussbutter', 'Brot (vom Bäcker)']:
        _, _, _, zusatz = eintrag_abgleichen(eintrag, aktuell, wb, None, cfg, heute, {})
        print(f'  {eintrag:20} → {listeneintrag.neuer_text(eintrag, zusatz, cfg["anzeige"]["trenner"])}')
    print('\nOhne Treffer bleibt der Eintrag unverändert. Erdnussbutter, Butterkekse, Buttermilch und Kräuterbutter zählen nicht'
          ' als Butter; Schweinehack nicht als Rinderhack.')


def befehl_status(umg, args):
    s = _lesen(umg.pfad('status.json'))
    if not s:
        print('Noch kein Lauf.')
    else:
        print(f"Letzter Lauf: {datetime.datetime.fromtimestamp(s['zeit']):%d.%m.%Y %H:%M} (Version {s.get('version')})")
        print(f"  {s.get('eintraege', '?')} Einträge, {s.get('mit_angebot', '?')} mit Angebot, {s.get('geaendert', 0)} geändert;"
              f" {s.get('angebote_aktuell', '?')} gültige Angebote")
        for b in s.get('quellen', []):
            print(f"  Quelle {b['datei']}: {b['status']}" + (f" ({b['zeilen']} Zeilen)" if b.get('zeilen') is not None else ''))
        for f in s.get('fehler', []):
            print('  FEHLER', f)
        for u in s.get('uebersicht', []):
            if u['vorschlaege']:
                print(f"  {u['text']}")
        for u in s.get('wuensche', []):
            if u['vorschlaege']:
                lage = 'auf der Einkaufsliste' if u['auf_der_liste'] else ('abgehakt' if u['erledigt'] else 'steht schon normal auf der Liste' if u['doppelt'] else '')
                print(f"  Wunsch {u['wunsch']}: {u['vorschlaege'][0]['text']} ({lage})")
    k = _lesen(umg.pfad('ki-status.json'))
    if not umg.cfg['ki'].get('aktiv'):
        print('Jetson-Abgleich: ausgeschaltet')
    elif k:
        print(f"Jetson zuletzt {datetime.datetime.fromtimestamp(k['zeit']):%d.%m. %H:%M}: {k['status']} – {k.get('grund') or ''}"
              f" (neu: {k.get('neu')})")
    print('Zeitplan:', *(cronplan.anzeigen() or ['nicht eingerichtet']), sep='\n  ')


def befehl_zuruecksetzen(umg, args):
    ha = umg.ha()
    liste = umg.cfg['homeassistant']['liste']
    gedaechtnis = _lesen(umg.pfad('gedaechtnis.json'), {}) or {}
    wuensche = _lesen(umg.pfad('wuensche.json'), {}) or {}
    praefix = umg.cfg['wunschliste'].get('praefix')
    alle, _, _ = angebote_laden(umg.cfg, datetime.date.today())
    namen = _haendler_namen(alle, umg.cfg)
    n = 0
    for e in ha.eintraege(liste):
        if wunschliste.ist_wunsch_eintrag(e, wuensche, praefix):
            z = next((z for z in wuensche.values() if z.get('uid') == e['uid']), None)
            if z and e['summary'] == z.get('geschrieben'):  # nur eigene, unveränderte Wunsch-Einträge
                ha.eintrag_entfernen(liste, e['uid'])
                print(f"  {e['summary']!r} entfernt")
                n += 1
            continue
        original = listeneintrag.ursprung(e['summary'], e['uid'], gedaechtnis, umg.cfg['anzeige']['trenner'], namen,
                                          umg.cfg['anzeige']['zwischen'])
        eigen, unser = listeneintrag.beschreibung_trennen(e.get('description'))
        if original != e['summary'] or unser:
            ha.eintrag_aendern(liste, e['uid'], original if original != e['summary'] else None, eigen or None, bool(unser))
            print(f"  {e['summary']!r} -> {original!r}")
            n += 1
    wliste = umg.cfg['wunschliste'].get('liste')
    if wliste:
        for e in ha.eintraege(wliste):
            eigen, unser = listeneintrag.beschreibung_trennen(e.get('description'))
            if unser:
                ha.eintrag_aendern(wliste, e['uid'], None, eigen or None, True)
    _atomar(umg.pfad('gedaechtnis.json'), {})
    _atomar(umg.pfad('wuensche.json'), {})
    print(f'{n} Einträge zurückgesetzt. Der Zeitplan läuft weiter, bis "zeitplan entfernen" ausgeführt wird.')


def _datum(text):
    return datetime.date.fromisoformat(text) if text else datetime.date.today()


def main(argv=None):
    ap = argparse.ArgumentParser(description='Einkaufsliste mit Angeboten (Home Assistant + Prospekt-CSV)')
    ap.add_argument('--zustand', default=str(BASIS / 'zustand'), help='Ordner für Einstellungen und Zustand')
    ap.add_argument('befehl', choices=['einrichten', 'lauf', 'probe', 'suche', 'demo', 'status', 'ki', 'jetson-pruefen',
                                       'zeitplan', 'zuruecksetzen', 'version'])
    ap.add_argument('werte', nargs='*')
    ap.add_argument('--still', action='store_true', help='nur Änderungen und Fehler ausgeben (für den Zeitplan)')
    ap.add_argument('--url')
    ap.add_argument('--token-datei')
    ap.add_argument('--liste')
    ap.add_argument('--wunschliste', help='To-do-Liste der Wünsche (leer = keine)')
    ap.add_argument('--ja', action='store_true', help='Rückfragen beim Einrichten mit Ja beantworten')
    ap.add_argument('--heute', help='Stichtag JJJJ-MM-TT (für suche)')
    ap.add_argument('--anzahl', type=int, default=8)
    args = ap.parse_args(argv)
    if args.befehl == 'version':
        print(VERSION)
        return 0
    umg = Umgebung(args.zustand)
    try:
        if args.befehl == 'einrichten':
            befehl_einrichten(umg, args)
        elif args.befehl == 'lauf':
            lauf(umg, still=args.still)
        elif args.befehl == 'probe':
            befehl_probe(umg, args)
        elif args.befehl == 'suche':
            befehl_suche(umg, args)
        elif args.befehl == 'demo':
            befehl_demo(umg, args)
        elif args.befehl == 'status':
            befehl_status(umg, args)
        elif args.befehl == 'ki':
            ki_lauf(umg, still=args.still)
        elif args.befehl == 'jetson-pruefen':
            ki_lauf(umg, nur_pruefen=True)
        elif args.befehl == 'zeitplan':
            aktion = (args.werte or ['anzeigen'])[0]
            if aktion == 'einrichten':
                if args.werte[1:]:
                    umg.cfg['zeitplan']['minuten'] = int(args.werte[1])
                    umg.speichern()
                print(*_zeitplan(umg), sep='\n')
            elif aktion == 'entfernen':
                cronplan.entfernen()
                print('Zeitplan entfernt.')
            else:
                print(*(cronplan.anzeigen() or ['Kein Zeitplan eingerichtet.']), sep='\n')
        elif args.befehl == 'zuruecksetzen':
            befehl_zuruecksetzen(umg, args)
    except HAFehler as exc:
        print(f'{_zeit()} FEHLER {exc}', file=sys.stderr if not args.still else sys.stdout)
        if args.befehl == 'lauf':
            s = {'version': VERSION, 'zeit': time.time(), 'fehler': [str(exc)]}
            _atomar(umg.pfad('status.json'), s)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
