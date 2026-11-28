"""Zusatzwissen vom Jetson (lokales Sprachmodell über Ollama) – asynchron und zwischengespeichert.

Der Listenlauf (alle paar Minuten) fragt nie selbst. Er
  * nutzt vorhandene Antworten aus zustand/ki-wissen.json und
  * schreibt offene Fragen nach zustand/ki-fragen.json.
Der Befehl 'ki' (eigener, seltener Zeitplan) beantwortet diese Fragen gebündelt auf dem Jetson – nur, wenn der
Jetson frei ist (siehe jetson_textfragen.py). Bis dahin gilt der Abgleich mit dem Wörterbuch.

Drei Fragearten:
  begriff    unbekannter Eintrag -> Oberbegriff, Suchwörter, Ausschlüsse   ("Klopapier" -> Toilettenpapier …)
  pruefen    passen diese Angebote zum Eintrag? + Kurzname                 ("Butter": Erdnussbutter nein, Kerrygold ja)
  einordnen  Angebot -> 1–3 Einkaufslisten-Begriffe                        ("Hakle Comfort 3-lagig" -> Toilettenpapier)
Antworten bleiben gültig, solange sich Eintrag bzw. Artikeltext nicht ändern (auch über Wochen).
"""
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

HIER = Path(__file__).resolve().parent
BUCHSTABEN = 'ABCDEFGH'
SYSTEM = ('Du hilfst bei einer deutschen Einkaufsliste und kennst die Artikel deutscher Supermärkte und Drogerien. '
          'Antworte ausschließlich mit einem JSON-Objekt im verlangten Format, ohne Erklärungen.')
WORT_OK = re.compile(r"^[\wÄÖÜäöüß&'+ .,-]{2,40}$")


class KIFehler(RuntimeError):
    pass


def _h(*teile):
    return hashlib.sha1('|'.join(teile).encode()).hexdigest()[:20]


def _atomar(pfad, daten):
    pfad = Path(pfad)
    tmp = pfad.with_name('.' + pfad.name + '.neu')
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, pfad)


def _lesen(pfad, ersatz):
    try:
        return json.loads(Path(pfad).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ersatz


class Wissen:
    """Gespeicherte Antworten. Fehlt die Datei, ist das Wissen leer (Abgleich nur mit dem Wörterbuch)."""

    def __init__(self, pfad=None):
        self.pfad = Path(pfad) if pfad else None
        d = _lesen(self.pfad, {}) if self.pfad else {}
        self.begriffe = d.get('begriffe', {})
        self.urteile = d.get('urteile', {})
        self.einordnungen = d.get('einordnung', {})

    def speichern(self):
        if self.pfad:
            _atomar(self.pfad, {'version': 1, 'begriffe': self.begriffe, 'urteile': self.urteile,
                                'einordnung': self.einordnungen, 'gespeichert': time.time()})

    def begriff(self, schluessel):
        return self.begriffe.get(schluessel)

    def urteil(self, suche, angebot):
        return self.urteile.get(_h(suche.schluessel, angebot.text_schluessel))

    def einordnung(self, angebot):
        e = self.einordnungen.get(angebot.text_schluessel)
        return e.get('begriffe') if e else None

    def aufraeumen(self, max_alter_tage=120):
        grenze = time.time() - max_alter_tage * 86400
        for tabelle in (self.begriffe, self.urteile, self.einordnungen):
            for k in [k for k, v in tabelle.items() if v.get('zeit', 0) < grenze]:
                del tabelle[k]


# ------------------------------------------------------------------ Fragen sammeln (im Listenlauf)

def fragen_sammeln(ergebnisse, angebote, wissen, max_pruef_angebote=8, einordnen=True):
    """ergebnisse: [(suche, treffer_liste)]. Liefert nur Fragen, deren Antwort noch fehlt."""
    begriffe, pruefen, gesehen = [], [], set()
    for suche, treffer in ergebnisse:
        if not suche.terme or suche.schluessel in gesehen:
            continue
        gesehen.add(suche.schluessel)
        if suche.unbekannt and wissen.begriff(suche.schluessel) is None:
            begriffe.append({'schluessel': suche.schluessel, 'eintrag': suche.eintrag})
        offen = [t for t in sorted(treffer, key=lambda t: (-t.staerke, t.angebot.preis_cent)) if t.ki is None]
        offen = offen[:max_pruef_angebote]
        if offen:
            pruefen.append({'schluessel': suche.schluessel, 'eintrag': suche.eintrag,
                            'angebote': [{'key': t.angebot.text_schluessel, 'text': _angebot_text(t.angebot)} for t in offen]})
    einordnung = []
    if einordnen:
        gesehen_a = set()
        for a in angebote:
            if a.text_schluessel in gesehen_a or a.text_schluessel in wissen.einordnungen:
                continue
            gesehen_a.add(a.text_schluessel)
            einordnung.append({'key': a.text_schluessel, 'text': _angebot_text(a)})
    return {'erstellt': time.time(), 'begriffe': begriffe, 'pruefen': pruefen, 'einordnen': einordnung}


def _angebot_text(a):
    t = a.artikel + (f' ({a.variante})' if a.variante else '')
    if a.beschreibung:
        t += ' – ' + a.beschreibung[:90]
    return re.sub(r'\s+', ' ', t).strip()[:160]


# ------------------------------------------------------------------ Aufgaben bauen und Antworten auswerten

def aufgaben_bauen(fragen, max_aufgaben=40, je_einordnung=15):
    """Reihenfolge nach Nutzen: Begriffe, Trefferprüfung, zuletzt die Einordnung aller Angebote."""
    aufgaben = []
    for f in fragen.get('begriffe', []):
        aufgaben.append({'id': 'b-' + _h(f['schluessel']), 'art': 'begriff', 'meta': {'schluessel': f['schluessel']},
                         'system': SYSTEM, 'max_tokens': 300, 'prompt': (
            f'Auf einer deutschen Einkaufsliste steht: "{f["eintrag"]}".\n'
            'Unter welchen Wörtern findet man diesen Artikel in Supermarkt-Prospekten? Nenne den üblichen Oberbegriff, '
            'gleichbedeutende Wörter und typische Unterarten (einzelne Wörter) sowie ähnlich klingende Produkte, die NICHT gemeint sind.\n'
            'Format: {"oberbegriff": "Toilettenpapier", "suchwoerter": ["Toilettenpapier", "Klopapier", "WC-Papier"], '
            '"nicht": ["Küchenrolle"]}')})
    for f in fragen.get('pruefen', []):
        liste = f['angebote'][:len(BUCHSTABEN)]
        zeilen = '\n'.join(f'{BUCHSTABEN[i]}: {a["text"]}' for i, a in enumerate(liste))
        aufgaben.append({'id': 'p-' + _h(f['schluessel'], *[a['key'] for a in liste]), 'art': 'pruefen',
                         'meta': {'schluessel': f['schluessel'], 'keys': [a['key'] for a in liste]},
                         'system': SYSTEM, 'max_tokens': 60 + 40 * len(liste), 'prompt': (
            f'Auf der Einkaufsliste steht: "{f["eintrag"]}".\n'
            'Welche dieser Angebote kann man dafür kaufen? Ein Angebot passt, wenn es genau diese Art Produkt ist '
            '(andere Marke, Sorte oder Packungsgröße ist in Ordnung). Es passt nicht, wenn es nur ähnlich heißt oder ein '
            'anderes Produkt ist (für "Butter" passen z. B. Erdnussbutter, Butterkekse und Buttermilch nicht).\n'
            f'{zeilen}\n'
            '"kurz" ist ein sehr kurzer Name für die Einkaufsliste: die Marke oder die Sorte, höchstens 3 Wörter.\n'
            'Format: {"A": {"passt": true, "kurz": "Kerrygold"}, "B": {"passt": false}}')})
    offen = fragen.get('einordnen', [])
    for i in range(0, len(offen), je_einordnung):
        teil = offen[i:i + je_einordnung]
        zeilen = '\n'.join(f'{n + 1}: {a["text"]}' for n, a in enumerate(teil))
        aufgaben.append({'id': 'e-' + _h(*[a['key'] for a in teil]), 'art': 'einordnen', 'meta': {'keys': [a['key'] for a in teil]},
                         'system': SYSTEM, 'max_tokens': 40 + 25 * len(teil), 'prompt': (
            'Ordne jedem Supermarkt-Angebot 1 bis 3 allgemeine Begriffe zu, so wie man sie auf einen Einkaufszettel schreibt '
            '(ohne Marke, z. B. "Butter", "Toilettenpapier", "Hackfleisch", "Äpfel", "Waschmittel").\n'
            f'{zeilen}\n'
            'Format: {"1": ["Butter"], "2": ["Toilettenpapier"]}')})
    return aufgaben[:max_aufgaben]


def _json(text):
    t = (text or '').strip()
    if t.startswith('```'):
        t = t.split('\n', 1)[-1].rsplit('```', 1)[0]
    start, ende = t.find('{'), t.rfind('}')
    if start < 0 or ende <= start:
        raise ValueError('kein JSON-Objekt')
    d = json.loads(t[start:ende + 1])
    if not isinstance(d, dict):
        raise ValueError('kein JSON-Objekt')
    return d


def _woerter(liste, maximal=20):
    if isinstance(liste, str):
        liste = [liste]
    if not isinstance(liste, list):
        return []
    return [w.strip() for w in liste if isinstance(w, str) and WORT_OK.match(w.strip())][:maximal]


def _ja(wert):
    if isinstance(wert, bool):
        return wert
    if isinstance(wert, str):
        w = wert.strip().casefold()
        if w in ('ja', 'yes', 'true', 'passt', 'j'):
            return True
        if w in ('nein', 'no', 'false', 'passt nicht', 'n'):
            return False
    return None


def antworten_auswerten(aufgaben, antworten, wissen, modell=''):
    """Prüft jede Antwort streng; Ungültiges wird verworfen (die Frage bleibt offen). Liefert Zähler."""
    jetzt = time.time()
    zaehler = {'begriffe': 0, 'urteile': 0, 'einordnungen': 0, 'ungueltig': 0}
    for a in aufgaben:
        roh = antworten.get(a['id'])
        if roh is None:
            continue
        try:
            d = _json(roh)
        except ValueError:
            zaehler['ungueltig'] += 1
            continue
        if a['art'] == 'begriff':
            such = _woerter(d.get('suchwoerter'))
            ober = d.get('oberbegriff') if isinstance(d.get('oberbegriff'), str) and WORT_OK.match(d.get('oberbegriff', '').strip()) else None
            if not such and not ober:
                zaehler['ungueltig'] += 1
                continue
            wissen.begriffe[a['meta']['schluessel']] = {'oberbegriff': ober.strip() if ober else None, 'suchwoerter': such,
                                                        'nicht': _woerter(d.get('nicht')), 'zeit': jetzt, 'modell': modell}
            zaehler['begriffe'] += 1
        elif a['art'] == 'pruefen':
            for i, key in enumerate(a['meta']['keys']):
                eintrag = d.get(BUCHSTABEN[i]) if BUCHSTABEN[i] in d else d.get(BUCHSTABEN[i].lower())
                if isinstance(eintrag, dict):
                    passt = _ja(eintrag.get('passt'))
                    kurz = eintrag.get('kurz') if isinstance(eintrag.get('kurz'), str) and WORT_OK.match(eintrag['kurz'].strip()) else None
                else:
                    passt, kurz = _ja(eintrag), None
                if passt is None:
                    continue
                wissen.urteile[_h(a['meta']['schluessel'], key)] = {'passt': passt, 'kurz': kurz.strip() if kurz and passt else None,
                                                                    'zeit': jetzt, 'modell': modell}
                zaehler['urteile'] += 1
        elif a['art'] == 'einordnen':
            for i, key in enumerate(a['meta']['keys']):
                begriffe = _woerter(d.get(str(i + 1)), 3)
                if begriffe:
                    wissen.einordnungen[key] = {'begriffe': begriffe, 'zeit': jetzt, 'modell': modell}
                    zaehler['einordnungen'] += 1
    return zaehler


# ------------------------------------------------------------------ Ausführen

def _angebotsfinder_beschaeftigt(status_datei):
    """Pi-seitige Vorprüfung: läuft gerade die Bildprüfung des Angebotsfinders auf dem Jetson?"""
    s = _lesen(Path(status_datei).expanduser(), {}) if status_datei else {}
    if s.get('stage') == 'vision' and s.get('state') == 'running' and time.time() - float(s.get('updated') or 0) < 3 * 3600:
        return 'Die Bildprüfung des Angebotsfinders läuft gerade auf dem Jetson.'
    return None


def _ssh_optionen(einst):
    if einst.get('ssh_optionen'):
        opts = einst['ssh_optionen']
    else:
        d = _lesen(Path(einst.get('ssh_datei', '~/angebotsfinder-mehrseiten-060/zustand/ssh.json')).expanduser(), {})
        opts = d.get('options') or []
    if not isinstance(opts, list) or not all(isinstance(o, str) for o in opts):
        raise KIFehler('SSH-Optionen sind keine Liste von Texten.')
    return opts


def anfrage_bauen(aufgaben, einst):
    return {'modell': einst.get('modell', 'qwen3.5:4b-q4_K_M'), 'budget_s': int(einst.get('budget_s', 240)),
            'min_frei_mib': int(einst.get('min_frei_mib', 5000)), 'sperrzeiten': einst.get('sperrzeiten', ['01:55-04:15']),
            'erlaubt': einst.get('erlaubt', []), 'num_ctx': int(einst.get('num_ctx', 4096)),
            'aufgaben': [{k: a[k] for k in ('id', 'system', 'prompt', 'max_tokens')} for a in aufgaben]}


def ausfuehren(aufgaben, einst, nur_pruefen=False):
    """Führt die Aufgaben aus. einst['weg']: 'jetson' (per SSH), 'ollama' (Adresse direkt) oder 'aus'.
    Liefert das Ergebnis des Läufers: {'status', 'grund', 'antworten', 'diagnose'}."""
    weg = einst.get('weg', 'jetson')
    if weg == 'aus':
        return {'status': 'uebersprungen', 'grund': 'Jetson-Abgleich ist ausgeschaltet.', 'antworten': {}}
    beschaeftigt = _angebotsfinder_beschaeftigt(einst.get('angebotsfinder_status', '~/angebotsfinder-mehrseiten-060/zustand/status.json'))
    if beschaeftigt:
        return {'status': 'uebersprungen', 'grund': beschaeftigt, 'antworten': {}}
    anfrage = anfrage_bauen(aufgaben, einst)
    anfrage['nur_pruefen'] = bool(nur_pruefen)
    if weg == 'ollama':
        import jetson_textfragen
        url = einst.get('ollama_url') or 'http://127.0.0.1:11434'
        return jetson_textfragen.ausfuehren(anfrage, ollama=url, auf_jetson=False)
    if weg != 'jetson':
        raise KIFehler(f'Unbekannter Weg {weg!r} (erlaubt: jetson, ollama, aus)')
    quelle = (HIER / 'jetson_textfragen.py').read_text(encoding='utf-8')
    programm = quelle + '\n\nhaupt(' + repr(json.dumps(anfrage, ensure_ascii=False)) + ')\n'
    befehl = ['ssh', *_ssh_optionen(einst), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
              einst.get('host', 'user@192.168.178.210'), 'python3 -I -B -']
    try:
        p = subprocess.run(befehl, input=programm, capture_output=True, text=True, timeout=anfrage['budget_s'] + 120)
    except subprocess.TimeoutExpired:
        raise KIFehler('Der Jetson hat nicht rechtzeitig geantwortet.') from None
    except OSError as exc:
        raise KIFehler(f'ssh nicht startbar: {exc}') from None
    zeilen = [z for z in p.stdout.splitlines() if z.startswith('{')]
    if not zeilen:
        fehler = (p.stderr or p.stdout).strip()[-400:]
        raise KIFehler(f'Keine Antwort vom Jetson (ssh-Rückgabe {p.returncode}): {fehler}')
    try:
        return json.loads(zeilen[-1])
    except ValueError:
        raise KIFehler('Unlesbare Antwort vom Jetson.') from None
