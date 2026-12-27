#!/usr/bin/env python3
"""Home Assistant prüfen: liest alles, ändert nichts, schreibt einen Bericht zum Weitergeben.

Läuft in der App „Advanced SSH & Web Terminal“ auf dem Home-Assistant-Gerät (Home Assistant OS), nur mit der
Python-Standardbibliothek:

    python3 -I /share/ha-pruefung/ha_pruefung.py            prüfen und Bericht im Heimnetz zum Herunterladen anbieten
    python3 -I /share/ha-pruefung/ha_pruefung.py --ohne-seite    nur prüfen, Bericht liegt unter /share/ha-pruefung

Passwörter, Schlüssel, E-Mail-Adressen, Standort und Internetadressen werden im Bericht geschwärzt. Netzlaufwerke
werden nicht gelesen (eine schlafende NAS wacht davon nicht auf).
"""

import base64
import collections
import datetime as dt
import difflib
import gzip
import html
import http.server
import json
import os
import re
import secrets
import signal
import socket
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

FASSUNG = "1.0"
API = os.environ.get("HAP_API", "http://supervisor")
KONFIG = Path(os.environ.get("HAP_KONFIG") or ("/homeassistant" if Path("/homeassistant").is_dir() else "/config"))
ABLAGE = Path(os.environ.get("HAP_ABLAGE", "/share/ha-pruefung"))
FREIGABE = Path(os.environ.get("HAP_FREIGABE", "/share"))
SEITE_MINUTEN = 15
MAX_ZEILEN = 120  # Einzelheiten je Befund im Bericht

FEHLER, WARNUNG, HINWEIS = "F", "W", "H"
STUFEN = {FEHLER: "❌ FEHLER", WARNUNG: "⚠️ WARNUNGEN", HINWEIS: "ℹ️ HINWEISE"}

JETZT = dt.datetime.now(dt.UTC)


def eingehaengt():
    """Eingehängte Ordner (Netzlaufwerke). Aus der Liste des Systems, damit die Laufwerke selbst nicht gefragt werden."""
    try:
        return {re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), z.split()[1]) for z in Path("/proc/self/mounts").read_text().splitlines()}
    except OSError:
        return set()


LAUFWERKE = eingehaengt()


def sag(text=""):
    """Ausgabe; ein geschlossenes Terminal (iPhone) bricht die Prüfung nicht ab."""
    try:
        print(text, flush=True)
    except OSError:
        pass


# ------------------------------------------------------------------------------------------------ Verbindungen


def schluessel():
    """Zugang zum Supervisor: Umgebung, sonst die Ablage der SSH-App."""
    if t := os.environ.get("SUPERVISOR_TOKEN"):
        return t
    for p in ("/run/s6/container_environment/SUPERVISOR_TOKEN", "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
        try:
            return Path(p).read_text().strip()
        except OSError:
            continue
    try:
        m = re.search(r'SUPERVISOR_TOKEN="?([^"\s]+)', Path("/etc/profile.d/homeassistant.sh").read_text())
        return m.group(1) if m else None
    except OSError:
        return None


def rest(pfad, methode="GET", roh=False, frist=60):
    """Eine Abfrage an Supervisor oder Home Assistant."""
    r = urllib.request.Request(API + pfad, method=methode, headers={"Authorization": f"Bearer {TOKEN}"})
    if methode == "POST":
        r.add_header("Content-Type", "application/json")
        r.data = b"{}"
    with urllib.request.urlopen(r, timeout=frist) as antwort:
        text = antwort.read().decode("utf-8", "replace")
    if roh:
        return text
    d = json.loads(text)
    return d["data"] if isinstance(d, dict) and d.get("result") == "ok" and "data" in d else d


class WsFehler(Exception):
    """Home Assistant hat eine Anfrage abgelehnt."""


class Ws:
    """Kleiner WebSocket-Client für die Home-Assistant-API."""

    def __init__(self):
        self.s = None
        self.nr = 0

    def verbinde(self):
        u = urllib.parse.urlsplit(API)
        self.s = socket.create_connection((u.hostname, u.port or 80), timeout=120)
        taste = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(
            f"GET /core/websocket HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {taste}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        self.f = self.s.makefile("rb")
        status = self.f.readline()
        while self.f.readline().strip():
            pass
        if b" 101 " not in status:
            raise WsFehler(f"Verbindung abgelehnt: {status.decode(errors='replace').strip()}")
        self.lies()
        self.sende({"type": "auth", "access_token": TOKEN})
        if self.lies().get("type") != "auth_ok":
            raise WsFehler("Anmeldung abgelehnt")

    def rahmen(self, art, daten):
        maske = os.urandom(4)
        n = len(daten)
        kopf = bytes([0x80 | art])
        if n < 126:
            kopf += bytes([0x80 | n])
        elif n < 65536:
            kopf += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            kopf += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.s.sendall(kopf + maske + bytes(b ^ maske[i % 4] for i, b in enumerate(daten)))

    def sende(self, d):
        self.rahmen(1, json.dumps(d).encode())

    def genau(self, n):
        b = self.f.read(n)
        if len(b) != n:
            raise ConnectionError("Verbindung beendet")
        return b

    def lies(self):
        teile = []
        while True:
            a, b = self.genau(2)
            n = b & 127
            if n == 126:
                n = struct.unpack(">H", self.genau(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self.genau(8))[0]
            daten = self.genau(n)
            art = a & 15
            if art == 9:
                self.rahmen(10, daten)
            elif art == 8:
                raise ConnectionError("Verbindung beendet")
            elif art in (0, 1, 2):
                teile.append(daten)
                if a & 0x80:
                    return json.loads(b"".join(teile))

    def frage(self, art, **mehr):
        """Eine Anfrage stellen; bei abgerissener Verbindung einmal neu verbinden."""
        for versuch in (1, 2):
            try:
                if self.s is None:
                    self.verbinde()
                self.nr += 1
                self.sende({"id": self.nr, "type": art, **mehr})
                while True:
                    d = self.lies()
                    if d.get("id") == self.nr and d.get("type") == "result":
                        break
                if not d["success"]:
                    raise WsFehler(d["error"].get("message") or d["error"].get("code"))
                return d["result"]
            except OSError:
                self.s = None
                self.nr = 0
                if versuch == 2:
                    raise
        return None


# ------------------------------------------------------------------------------------------------ Bericht


class Bericht:
    """Sammelt Befunde, Angaben und das, was sich nicht prüfen ließ."""

    def __init__(self):
        self.befunde = []
        self.angaben = []
        self.anhang = []
        self.offen = []

    def melde(self, stufe, bereich, art, titel, einzel=(), rat=""):
        """Ein Befund. einzel: Texte oder (Schlüssel, Text); der Schlüssel dient dem Vergleich mit dem letzten Mal."""
        paare = [e if isinstance(e, tuple) else (re.sub(r"\d+", "#", e), e) for e in einzel]
        self.befunde.append({"stufe": stufe, "bereich": bereich, "art": art, "titel": titel, "einzel": paare, "rat": rat})

    def angabe(self, name, wert):
        self.angaben.append((name, wert))

    def zahl(self, stufe):
        return sum(1 for b in self.befunde if b["stufe"] == stufe)


BERICHT = Bericht()
WS = Ws()
TOKEN = schluessel()


class Daten:
    """Alles, was mehrere Prüfungen brauchen."""

    zustaende: dict = {}
    register: dict = {}
    geraete: dict = {}
    aufgeteilt: dict = {}
    bereiche: dict = {}
    etagen: set = set()
    labels: set = set()
    eintraege: dict = {}
    aktionen: set = set()
    konfig: dict = {}
    automationen: dict = {}
    skripte: dict = {}
    dashboards: dict = {}
    geheim: set = set()


D = Daten()


def zeit(wert):
    """ISO-Text oder Sekunden als Zeitpunkt."""
    if not wert:
        return None
    try:
        if isinstance(wert, (int, float)):
            return dt.datetime.fromtimestamp(wert, dt.UTC)
        z = dt.datetime.fromisoformat(str(wert).replace("Z", "+00:00"))
        return z if z.tzinfo else z.replace(tzinfo=dt.UTC)
    except ValueError:
        return None


def tage(z):
    return (JETZT - z).total_seconds() / 86400 if z else None


def kurz(z):
    return z.astimezone(ORT).strftime("%d.%m.%Y %H:%M") if z else "nie"


def ortszeit(name):
    try:
        import zoneinfo

        return zoneinfo.ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ohne Zeitzonendaten gilt die Zeit des Geräts
        return dt.datetime.now().astimezone().tzinfo


ORT = dt.UTC


def groesse(n):
    for e in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or e == "TB":
            return f"{n:.0f} {e}" if e in ("B", "KB") else f"{n:.1f} {e}".replace(".", ",")
        n /= 1024
    return ""


def name_von(e):
    z = D.zustaende.get(e)
    r = D.register.get(e) or {}
    return (z or {}).get("attributes", {}).get("friendly_name") or r.get("name") or r.get("original_name") or e


def geraet_name(i):
    g = D.geraete.get(i) or {}
    return g.get("name_by_user") or g.get("name") or i[:8] + "…"


def raum_von(e):
    r = D.register.get(e) or {}
    a = r.get("area_id") or (D.geraete.get(r.get("device_id")) or {}).get("area_id")
    return D.bereiche.get(a, "")


def verwaist(e):
    """Karteileiche: steht noch im Register, aber keine Integration liefert die Entität mehr."""
    z = D.zustaende.get(e)
    return bool(z and z["state"] == "unavailable" and z["attributes"].get("restored"))


# ------------------------------------------------------------------------------------------------ Schwärzen

SCHWARZ = [
    (re.compile(r"eyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]+)?"), "***"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.+/=-]{8,}"), r"\1 ***"),
    # Adressen: nur Rechner und Port bleiben, Pfad und Anhang können Schlüssel enthalten
    (re.compile(r"\b([a-z][a-z0-9+]*://)(?:[^\s/@'\"]+@)?([^\s/'\"<>?#),]+)(?:[/?#][^\s'\"<>),]*)?", re.I), None),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}", re.I), "***@***"),
    (
        re.compile(
            r"(?i)((?:access_|refresh_|client_|id_)?(?:token|password|passwort|passwd|pwd|secret|api_?key|auth|credential"
            r"|signature|webhook_id)[\"']?\s*[=:]\s*[\"']?)(?!YES\b)([^\s\"',;&}\])]{3,})"
        ),
        r"\1***",
    ),
    (re.compile(r"\b[0-9a-fA-F]{24,}\b"), "***"),
    (re.compile(r"\b(?=[A-Za-z0-9+/_-]*[a-z])(?=[A-Za-z0-9+/_-]*[A-Z])(?=[A-Za-z0-9+/_-]*\d)[A-Za-z0-9+/_-]{24,}={0,2}"), "***"),
    (re.compile(r"\b([0-9a-f]{2}(?::[0-9a-f]{2}){2})(?::[0-9a-f]{2}){3}\b", re.I), r"\1:**:**:**"),
]
IP = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")


def privat(a, b):
    return a in (10, 127, 0) or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31) or (a == 169 and b == 254)


def nur_rechner(m):
    ziel = m.group(2)
    rechner = ziel.rsplit(":", 1)[0]
    ip = IP.fullmatch(rechner)
    if (ip and privat(int(ip[1]), int(ip[2]))) or re.search(r"\.local$|^localhost$|^[\w-]+$", rechner):
        return f"{m.group(1)}{ziel}/…"
    return f"{m.group(1)}{ziel}/…" if rechner in OEFFENTLICH else f"{m.group(1)}***"


# Adressen, die jeder kennt und die beim Verstehen eines Fehlers helfen
OEFFENTLICH = {"github.com", "api.github.com", "raw.githubusercontent.com", "www.home-assistant.io", "data-v2.hacs.xyz"}


def schwaerze(text):
    """Geheimes und Persönliches entfernen. Gilt für den ganzen Bericht."""
    for wert in sorted(D.geheim, key=len, reverse=True):
        text = text.replace(wert, "***")
    for muster, ersatz in SCHWARZ:
        text = muster.sub(ersatz or nur_rechner, text)
    return IP.sub(lambda m: m[0] if privat(int(m[1]), int(m[2])) or int(m[1]) > 255 else "*.*.*.*", text)


def lies_geheimes():
    """Werte aus secrets.yaml und den Standort zum Schwärzen merken (sie selbst kommen nirgends hin)."""
    bekannt = {"homeassistant", "mosquitto", "mariadb", "localhost", "supervisor"}
    bekannt |= {e["domain"] for e in D.eintraege.values()}
    namen = " ".join(D.zustaende)
    for p in (KONFIG / "secrets.yaml", KONFIG / "esphome/secrets.yaml"):
        try:
            zeilen = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for z in zeilen:
            m = re.match(r"\s*[\w-]+\s*:\s*(.+?)\s*$", z)
            if not m:
                continue
            wert = re.sub(r"\s+#.*$", "", m.group(1)).strip("\"' ")
            ip = IP.fullmatch(wert)
            if len(wert) >= 6 and wert.lower() not in bekannt and wert.lower() not in namen and not (ip and privat(int(ip[1]), int(ip[2]))):
                D.geheim.add(wert)
    for k in ("latitude", "longitude"):
        if D.konfig.get(k):
            D.geheim.add(str(D.konfig[k]))
    for k in ("external_url",):
        if rechner := urllib.parse.urlsplit(D.konfig.get(k) or "").hostname:
            if not re.fullmatch(r"[\d.]+", rechner):
                D.geheim.add(rechner)


# ------------------------------------------------------------------------------------------------ Verweise finden

DOMAENEN = set(
    "ai_task air_quality alarm_control_panel alert assist_satellite automation binary_sensor button calendar camera climate "
    "conversation counter cover date datetime device_tracker event fan group humidifier image input_boolean input_button "
    "input_datetime input_number input_select input_text lawn_mower light lock media_player notify number person plant "
    "proximity remote scene schedule script select sensor siren stt sun switch text time timer todo tts update vacuum "
    "valve wake_word water_heater weather zone".split()
)
KEINE_ENTITAET = set(
    "state states entity_id entity attributes attr name data id context last_changed last_updated last_reported value "
    "target detail type yaml yml json py js jinja png jpg jpeg svg gif webp mp3 wav html css csv log txt db".split()
)
# Hier steht ein Name, eine Definition oder eine Auslöserart, kein Verweis
KEIN_VERWEIS = set(
    "alias description id unique_id default_entity_id object_id name title icon event_type trigger platform condition "
    "triggers conditions message url path type mode".split()
)
HEX32 = re.compile(r"[0-9a-f]{32}")
AKTION = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
ENT = None
LISTE = None


def baue_muster():
    global ENT, LISTE  # noqa: PLW0603
    d = "|".join(sorted(DOMAENEN | {e.split(".")[0] for e in D.zustaende} | {e.split(".")[0] for e in D.register}))
    ENT = re.compile(rf"(?<![\w.$/\\-])(states\.)?((?:{d})\.[a-z0-9][a-z0-9_]*)")
    eins = rf"(?:{d})\.[a-z0-9_]+"
    LISTE = re.compile(rf"\s*{eins}(?:\s*,\s*{eins})*\s*,?\s*")


def entitaeten(text):
    """Entitäten in einem Text: (Entität, steht_fest). In Vorlagen zählt nur, was in Anführungszeichen oder states.… steht."""
    fest = bool(LISTE.fullmatch(text))
    for m in ENT.finditer(text):
        e, nach = m.group(2), text[m.end() : m.end() + 8]
        davor = text[m.start() - 1] if m.start() else ""
        if not fest and not m.group(1) and davor not in "\"'`":
            continue
        if e.endswith("_") or e.split(".")[1] in KEINE_ENTITAET or e in D.aktionen:
            continue
        # zusammengesetzte Namen: 'sensor.a' ~ x, sensor.a{{ x }}, sensor.a*, sensor.a[[x]], sensor.a${x}
        if re.match(r"[*($%{\\-]|\[\[|[A-Za-z]|[\"'`]\s*[~+]", nach):
            continue
        yield e, fest


def lauf(o, taste=""):
    """Alle Texte einer Konfiguration mit ihrem Schlüssel; abgeschaltete Schritte bleiben außen vor."""
    if isinstance(o, dict):
        if o.get("enabled") is False:
            return
        for k, v in o.items():
            if isinstance(k, str) and "." in k:
                yield "", k
            yield from lauf(v, str(k))
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from lauf(v, taste)
    elif isinstance(o, str):
        yield taste, o


def verweise(o):
    """Worauf eine Automation, ein Skript, ein Dashboard … verweist: {(Art, Kennung)}."""
    treffer = set()
    for taste, text in lauf(o):
        if taste in ("service", "action", "perform_action"):
            if AKTION.fullmatch(text):
                treffer.add(("aktion", text))
                continue
        elif taste == "device_id" and HEX32.fullmatch(text):
            treffer.add(("geraet", text))
            continue
        elif taste in ("area_id", "label_id", "floor_id") and re.fullmatch(r"[\w-]+", text):
            treffer.add((taste, text))
            continue
        elif taste == "entity_id" and HEX32.fullmatch(text):
            treffer.add(("kennung", text))
            continue
        if taste in KEIN_VERWEIS and "{" not in text and "[[[" not in text:
            continue
        treffer |= {("entitaet", e) for e, _ in entitaeten(text)}
    return treffer


# ------------------------------------------------------------------------------------------------ Daten holen


def hole():
    """Grunddaten; ohne sie geht nichts."""
    global ORT  # noqa: PLW0603
    D.konfig = rest("/core/api/config")
    ORT = ortszeit(D.konfig.get("time_zone") or "Europe/Berlin")
    D.zustaende = {z["entity_id"]: z for z in rest("/core/api/states")}
    D.aktionen = {f"{d['domain']}.{s}" for d in rest("/core/api/services") for s in d["services"]}
    D.register = {r["entity_id"]: r for r in WS.frage("config/entity_registry/list")}
    D.geraete = {g["id"]: g for g in WS.frage("config/device_registry/list")}
    D.eintraege = {e["entry_id"]: e for e in WS.frage("config_entries/get")}
    D.bereiche = {b["area_id"]: b["name"] for b in WS.frage("config/area_registry/list")}
    D.labels = {x["label_id"] for x in versuch("config/label_registry/list", [])}
    D.etagen = {x["floor_id"] for x in versuch("config/floor_registry/list", [])}
    D.aufgeteilt = versuch("config/device_registry/list_composite_splits", {})
    baue_muster()
    lies_geheimes()
    for e in D.zustaende:
        if e.startswith(("automation.", "script.")) and not verwaist(e):
            art = e.split(".")[0]
            try:
                k = WS.frage(f"{art}/config", entity_id=e)["config"]
            except WsFehler:
                k = None
            (D.automationen if art == "automation" else D.skripte)[e] = k or {}


def versuch(art, ersatz, **mehr):
    """Eine Anfrage, die ältere Fassungen vielleicht nicht kennen."""
    try:
        return WS.frage(art, **mehr)
    except WsFehler as f:
        BERICHT.offen.append(f"{art}: {f}")
        return ersatz


# ------------------------------------------------------------------------------------------------ Prüfungen: System


def pruefe_system():
    b = BERICHT
    k, su, ho = rest("/core/info"), rest("/supervisor/info"), rest("/host/info")
    try:
        bs = rest("/os/info")
    except urllib.error.HTTPError:
        bs = {}
    b.angabe("Home Assistant", f"{D.konfig.get('version')} auf {k.get('machine')}")
    b.angabe("Supervisor / Betriebssystem", f"{su.get('version')} / {ho.get('operating_system')}")
    alt = [
        f"{n}: {x.get('version')} → {x.get('version_latest')}"
        for n, x in (("Home Assistant", k), ("Supervisor", su), ("Betriebssystem", bs))
        if x.get("update_available")
    ]
    if alt:
        b.melde(HINWEIS, "System", "update_system", "Aktualisierungen für das System", alt)
    if D.konfig.get("recovery_mode") or D.konfig.get("safe_mode"):
        b.melde(FEHLER, "System", "notbetrieb", "Home Assistant läuft im Wiederherstellungs- oder abgesicherten Modus")
    if D.konfig.get("state") not in (None, "RUNNING"):
        b.melde(WARNUNG, "System", "start", f"Home Assistant ist noch nicht fertig gestartet ({D.konfig.get('state')})")

    frei, gesamt = ho.get("disk_free"), ho.get("disk_total")
    if frei is not None and gesamt:
        b.angabe("Speicher frei", f"{frei:.1f} von {gesamt:.1f} GB".replace(".", ","))
        if frei / gesamt < 0.15 or frei < 5:
            b.melde(
                FEHLER if frei / gesamt < 0.05 or frei < 2 else WARNUNG,
                "System",
                "speicher",
                f"Speicher wird knapp: {frei:.1f} von {gesamt:.1f} GB frei",
            )
    if (ho.get("disk_life_time") or 0) >= 80:
        b.melde(WARNUNG, "System", "lebensdauer", f"Datenträger zu {ho['disk_life_time']:.0f} % verschlissen (eigene Angabe)")

    zonen = {"Home Assistant": D.konfig.get("time_zone"), "Gerät": ho.get("timezone"), "Supervisor": su.get("timezone")}
    gesetzt = {v for v in zonen.values() if v}
    if len(gesetzt) > 1 and not (gesetzt <= {"UTC", "Etc/UTC"} or D.konfig.get("time_zone") == su.get("timezone")):
        b.melde(WARNUNG, "Widersprüche", "zeitzone", "Zeitzonen passen nicht zusammen", [f"{n}: {v}" for n, v in zonen.items()])
    if ho.get("dt_synchronized") is False:
        b.melde(WARNUNG, "System", "uhr", "Die Uhr des Geräts ist nicht mit einem Zeitserver abgeglichen")
    z = zeit(ho.get("dt_utc"))
    if z and abs((dt.datetime.now(dt.UTC) - z).total_seconds()) > 60:
        b.melde(WARNUNG, "Widersprüche", "uhr2", "Uhr des Geräts und der SSH-App weichen mehr als eine Minute ab")

    try:
        last = Path("/proc/loadavg").read_text().split()[:3]
        sp = dict(re.findall(r"^(\w+):\s+(\d+)", Path("/proc/meminfo").read_text(), re.M))
        frei_ram, ram = int(sp["MemAvailable"]) * 1024, int(sp["MemTotal"]) * 1024
        kerne = os.cpu_count() or 1
        b.angabe("Last / Arbeitsspeicher frei", f"{' '.join(last)} bei {kerne} Kernen / {groesse(frei_ram)} von {groesse(ram)}")
        if frei_ram / ram < 0.1:
            b.melde(WARNUNG, "System", "ram", f"Arbeitsspeicher knapp: nur {groesse(frei_ram)} frei")
        if float(last[2]) > kerne:
            b.melde(WARNUNG, "System", "last", f"Dauerhaft hohe Auslastung: {last[2]} in 15 Minuten bei {kerne} Kernen")
    except (OSError, KeyError, ValueError):
        pass
    temp = []
    for p in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            temp.append(int(p.read_text()) / 1000)
        except (OSError, ValueError):
            continue
    if temp:
        b.angabe("Temperatur Prozessor", f"{max(temp):.0f} °C")
        if max(temp) >= 75:
            b.melde(WARNUNG, "System", "temperatur", f"Prozessor ist {max(temp):.0f} °C heiß")

    innen = urllib.parse.urlsplit(D.konfig.get("internal_url") or "").hostname
    if innen and IP.fullmatch(innen):
        karten = rest("/network/info").get("interfaces", [])
        eigene = [a.split("/")[0] for i in karten for a in (i.get("ipv4") or {}).get("address", [])]
        if eigene and innen not in eigene:
            b.melde(
                WARNUNG,
                "Widersprüche",
                "interne_adresse",
                "Die eingestellte interne Adresse gehört nicht zu diesem Gerät",
                [f"eingestellt: {innen}", f"tatsächlich: {', '.join(eigene)}"],
                "Einstellungen → System → Netzwerk → Home-Assistant-URL",
            )


def pruefe_supervisor():
    b = BERICHT
    r = rest("/resolution/info")
    if r.get("unhealthy"):
        b.melde(FEHLER, "System", "ungesund", "Der Supervisor hält das System für beschädigt", r["unhealthy"])
    if r.get("unsupported"):
        b.melde(WARNUNG, "System", "nicht_unterstuetzt", "Der Supervisor hält die Installation für nicht unterstützt", r["unsupported"])
    if r.get("issues"):
        b.melde(
            WARNUNG,
            "System",
            "supervisor_meldung",
            "Meldungen des Supervisors",
            [f"{i.get('type')} ({i.get('context')}{': ' + i['reference'] if i.get('reference') else ''})" for i in r["issues"]],
        )
    m = [
        f"{x['name']} ({x.get('usage')}): {x.get('state')}"
        for x in rest("/mounts").get("mounts", [])
        if x.get("state") != "active"
    ]
    if m:
        b.melde(WARNUNG, "System", "netzlaufwerk", "Eingebundene Netzlaufwerke sind nicht verbunden", m)


def pruefe_apps():
    b = BERICHT
    apps = rest("/addons")["addons"]
    aus, alt, fehler, weg, zeilen = [], [], [], [], []
    for a in sorted(apps, key=lambda x: x["name"].lower()):
        zeilen.append(f"{a['name']} {a['version']}: {'läuft' if a['state'] == 'started' else a['state']}")
        if a["state"] == "error":
            fehler.append((a["slug"], a["name"]))
        elif a["state"] != "started":
            i = rest(f"/addons/{a['slug']}/info")
            if i.get("boot") == "auto" and i.get("startup") != "once":
                aus.append((a["slug"], f"{a['name']} ({a['state']})"))
        if a.get("update_available"):
            alt.append((a["slug"], f"{a['name']}: {a['version']} → {a['version_latest']}"))
        if a.get("detached") or a.get("available") is False:
            weg.append((a["slug"], a["name"]))
    b.anhang.append(("APPS", zeilen))
    if fehler:
        b.melde(FEHLER, "System", "app_fehler", "Apps im Fehlerzustand", fehler)
    if aus:
        b.melde(WARNUNG, "Widersprüche", "app_aus", "Apps sollen mit Home Assistant starten, laufen aber nicht", aus)
    if weg:
        b.melde(WARNUNG, "System", "app_ohne_quelle", "Apps ohne Quelle oder nicht mehr verfügbar: keine Aktualisierungen mehr", weg)
    if alt:
        b.melde(HINWEIS, "System", "app_update", "Aktualisierungen für Apps", alt)

    # Fehler in den Protokollen der laufenden Apps
    schlecht = re.compile(r"\b(ERROR|FATAL|CRITICAL|Traceback|panic)\b|\berror:", re.I)
    zeilen = []
    for a in apps:
        if a["state"] != "started":
            continue
        try:
            text = rest(f"/addons/{a['slug']}/logs?lines=300&no_colors", roh=True, frist=30)
        except (OSError, urllib.error.HTTPError):
            continue
        t = [z.strip() for z in re.sub(r"\x1b\[[\d;]*m", "", text).splitlines() if schlecht.search(z)]
        if t:
            zeilen.append((a["slug"], f"{a['name']}: {len(t)} von 300 Zeilen, zuletzt: {t[-1][:200]}"))
    if zeilen:
        b.melde(HINWEIS, "Protokoll", "app_protokoll", "Fehlerzeilen in den Protokollen der Apps", zeilen)


def pruefe_kern():
    """Kernelprotokoll: Unterspannung, Speicher- und Datenträgerfehler."""
    muster = {
        "Unterspannung (Netzteil oder Kabel)": r"under-?voltage detected|low voltage",
        "Arbeitsspeicher war voll, ein Programm wurde beendet": r"out of memory|oom-kill",
        "Fehler am Datenträger": r"I/O error|EXT4-fs error|mmc\d.*(error|timeout)|nvme.*(timeout|reset)|critical medium",
        "Prozessor gedrosselt": r"thermal.*throttl|cpu.*throttled",
        "USB-Gerät getrennt": r"USB disconnect",
    }
    ab = f"{JETZT - dt.timedelta(days=14):%Y-%m-%d}"
    zeilen = [z for z in rest("/host/logs/identifiers/kernel?lines=5000&format=verbose", roh=True).splitlines() if z[:10] >= ab]
    for text, m in muster.items():
        t = [z for z in zeilen if re.search(m, z, re.I)]
        if t:
            stufe = HINWEIS if text.startswith("USB") else FEHLER if "Datenträger" in text else WARNUNG
            BERICHT.melde(stufe, "System", f"kern_{text[:12]}", f"{text}: {len(t)}-mal in den letzten 14 Tagen", [("", f"zuletzt: {t[-1][:200]}")])


def pruefe_sicherungen():
    b = BERICHT
    i = WS.frage("backup/info")
    k = WS.frage("backup/config/info")["config"]
    sich = i["backups"]
    summe = sum(a.get("size") or 0 for s in sich for a in (s.get("agents") or {}).values())
    neu = max((z for s in sich if (z := zeit(s.get("date")))), default=None)
    orte = {o for s in sich for o in (s.get("agents") or {})}
    b.angabe("Sicherungen", f"{len(sich)}, zusammen {groesse(summe)}, neueste {kurz(neu)}, Orte: {', '.join(sorted(orte)) or 'keine'}")
    if not sich:
        b.melde(FEHLER, "Sicherungen", "keine", "Es gibt keine Sicherung")
        return
    if tage(neu) > 7:
        b.melde(WARNUNG, "Sicherungen", "alt", f"Die neueste Sicherung ist {tage(neu):.0f} Tage alt")
    if not k.get("automatic_backups_configured") or (k.get("schedule") or {}).get("recurrence") == "never":
        b.melde(WARNUNG, "Sicherungen", "nicht_automatisch", "Automatische Sicherungen sind nicht eingerichtet")
    vers, fertig = zeit(i.get("last_attempted_automatic_backup")), zeit(i.get("last_completed_automatic_backup"))
    if vers and (not fertig or vers - fertig > dt.timedelta(hours=1)):
        b.melde(
            FEHLER, "Sicherungen", "gescheitert", "Die letzte automatische Sicherung ist gescheitert",
            [f"versucht: {kurz(vers)}", f"zuletzt gelungen: {kurz(fertig)}"],
        )
    behalten = k.get("retention") or {}
    if k.get("automatic_backups_configured") and not behalten.get("copies") and not behalten.get("days"):
        b.melde(WARNUNG, "Sicherungen", "unbegrenzt", "Automatische Sicherungen werden nie gelöscht, es ist keine Grenze eingestellt",
                rat="Einstellungen → System → Backups: Aufbewahrung festlegen.")
    gruppen = collections.defaultdict(list)
    for s in sich:
        if not s.get("with_automatic_settings"):
            gruppen[re.sub(r"\W*\d[\w.:-]*.*$", "", s["name"]).strip() or s["name"]].append(sum(a.get("size") or 0 for a in (s.get("agents") or {}).values()))
    hand, platz = sum(map(len, gruppen.values())), sum(map(sum, gruppen.values()))
    if hand > 10 or platz > 50 * 1024**3:
        b.melde(
            WARNUNG, "Sicherungen", "von_hand",
            f"{hand} Sicherungen von Hand oder vor Updates belegen {groesse(platz)}; Home Assistant löscht sie nicht von selbst",
            [(n, f"{n}: {len(x)}, {groesse(sum(x))}") for n, x in sorted(gruppen.items(), key=lambda g: -sum(g[1]))],
        )
    if orte and orte <= {"hassio.local", "backup.local"}:
        b.melde(HINWEIS, "Sicherungen", "nur_hier", "Alle Sicherungen liegen nur auf dem Gerät selbst; fällt es aus, sind sie mit weg")
    if i.get("agent_errors"):
        b.melde(WARNUNG, "Sicherungen", "ort_fehler", "Sicherungsorte melden Fehler", [f"{o}: {f}" for o, f in i["agent_errors"].items()])


def pruefe_konfiguration():
    """Dieselbe Prüfung wie „Konfiguration prüfen“ in den Entwicklerwerkzeugen."""
    r = rest("/core/api/config/core/check_config", "POST", frist=300)
    if r.get("errors"):
        BERICHT.melde(
            FEHLER, "Integrationen", "yaml", "Die Konfiguration ist fehlerhaft, ein Neustart würde scheitern", r["errors"].splitlines()[:40]
        )
    if r.get("warnings"):
        BERICHT.melde(WARNUNG, "Integrationen", "yaml_warnung", "Warnungen in der Konfiguration", r["warnings"].splitlines()[:40])


# ------------------------------------------------------------------------------------------------ Prüfungen: Integrationen


def pruefe_integrationen():
    b = BERICHT
    schlecht = {
        "setup_error": "Einrichten gescheitert", "migration_error": "Umstellung gescheitert", "failed_unload": "Entladen gescheitert",
        "setup_retry": "nicht bereit, neuer Versuch läuft", "not_loaded": "nicht geladen",
    }
    f, w = [], []
    aktiv = [e for e in D.eintraege.values() if e.get("source") != "ignore"]
    for e in aktiv:
        if e.get("disabled_by") or e["state"] not in schlecht:
            continue
        zeile = (e["entry_id"], f"{e['domain']} „{e['title']}“: {schlecht[e['state']]}{': ' + e['reason'] if e.get('reason') else ''}")
        (w if e["state"] in ("setup_retry", "not_loaded") else f).append(zeile)
    if f:
        b.melde(FEHLER, "Integrationen", "eintrag_fehler", "Integrationen mit Fehler", f)
    if w:
        b.melde(WARNUNG, "Integrationen", "eintrag_wartet", "Integrationen, die gerade nicht laufen", w)
    aus = [(e["entry_id"], f"{e['domain']} „{e['title']}“") for e in aktiv if e.get("disabled_by")]
    if aus:
        b.melde(HINWEIS, "Integrationen", "eintrag_aus", "Abgeschaltete Integrationen", aus)
    doppelt = collections.Counter((e["domain"], e["title"].strip().lower()) for e in aktiv if not e.get("disabled_by"))
    if d := [f"{n}× {dom} „{t}“" for (dom, t), n in doppelt.items() if n > 1]:
        b.melde(WARNUNG, "Widersprüche", "eintrag_doppelt", "Integrationen doppelt eingerichtet (gleicher Name)", d)

    # Eigene Integrationen: Fassung auf der Platte gegen die geladene
    geladen = {m["domain"]: m for m in WS.frage("manifest/list") if not m.get("is_built_in")}
    neustart, tot, zeilen = [], [], []
    for p in sorted((KONFIG / "custom_components").glob("*/manifest.json")):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            b.melde(FEHLER, "Integrationen", "manifest", f"custom_components/{p.parent.name}: manifest.json ist unlesbar")
            continue
        dom, platte = m.get("domain"), str(m.get("version"))
        lauft = str(geladen[dom].get("version")) if dom in geladen else None
        zeilen.append(f"{m.get('name', dom)} ({dom}): {platte}{'' if lauft else ', nicht geladen'}")
        if lauft and lauft != platte:
            neustart.append((dom, f"{m.get('name', dom)}: läuft noch als {lauft}, installiert ist {platte}"))
        elif not lauft:
            tot.append((dom, f"{m.get('name', dom)} ({dom}) {platte}"))
    b.anhang.append(("EIGENE INTEGRATIONEN (custom_components)", zeilen))
    if neustart:
        b.melde(WARNUNG, "Widersprüche", "neustart", "Installiert, aber noch nicht aktiv: Home Assistant neu starten", neustart)
    if tot:
        b.melde(HINWEIS, "Aufräumen", "ungenutzt", "Eigene Integrationen installiert, aber nicht in Benutzung", tot)

    zahl = collections.Counter(e["domain"] for e in aktiv)
    b.anhang.append(("INTEGRATIONEN", [", ".join(f"{d}{f' ({n})' if n > 1 else ''}" for d, n in sorted(zahl.items()))]))
    if u := [(e, f"{name_von(e)}: {z['attributes'].get('installed_version')} → {z['attributes'].get('latest_version')}")
             for e, z in D.zustaende.items() if e.startswith("update.") and z["state"] == "on" and (D.register.get(e) or {}).get("platform") != "hassio"]:
        b.melde(HINWEIS, "Integrationen", "update", "Aktualisierungen für Integrationen, Karten und Geräte", u)


def pruefe_reparaturen():
    meldungen = [i for i in WS.frage("repairs/list_issues")["issues"] if not i["ignored"]]
    if not meldungen:
        return
    texte = versuch("frontend/get_translations", {"resources": {}}, language="de", category="issues",
                    integration=sorted({i["domain"] for i in meldungen}))["resources"]
    f, w = [], []
    for i in meldungen:
        titel = texte.get(f"component.{i['domain']}.issues.{i['translation_key'] or i['issue_id']}.title") or i["translation_key"] or i["issue_id"]
        for k, v in (i["translation_placeholders"] or {}).items():
            titel = titel.replace("{" + k + "}", str(v))
        ende = f" (geht ab {i['breaks_in_ha_version']} nicht mehr)" if i.get("breaks_in_ha_version") else ""
        rest_ = "" if "{" not in titel else f" {i['translation_placeholders'] or ''}"
        (f if i["severity"] in ("error", "critical") else w).append((f"{i['domain']}.{i['issue_id']}", f"{i['issue_domain'] or i['domain']}: {titel}{rest_}{ende}"))
    if f:
        BERICHT.melde(FEHLER, "Integrationen", "reparatur", "Offene Reparaturen (Fehler)", f)
    if w:
        BERICHT.melde(WARNUNG, "Integrationen", "reparatur_warnung", "Offene Reparaturen", w)


def pruefe_protokoll():
    log = WS.frage("system_log/list")
    for stufen, stufe, titel in ((("ERROR", "CRITICAL", "FATAL"), WARNUNG, "Fehler"), (("WARNING",), HINWEIS, "Warnungen")):
        teil = sorted((x for x in log if x["level"] in stufen), key=lambda x: -x["count"])
        zeilen = []
        for x in teil[:40]:
            text = " ".join(" ".join(str(m) for m in x["message"][-1:]).split())
            ende = [z for z in (x.get("exception") or "").strip().splitlines() if z.strip()]
            zeilen.append((
                f"{x['name']}|{re.sub(r'[0-9]+', '#', text[:80])}",
                f"{x['count']}× {x['name']}: {text[:300]}{' ← ' + ende[-1][:160] if ende else ''} (zuletzt {kurz(zeit(x['timestamp']))})",
            ))
        if zeilen:
            BERICHT.melde(stufe, "Protokoll", f"log_{titel}", f"{titel} im Protokoll seit dem letzten Neustart: {len(teil)} verschiedene", zeilen)


# ------------------------------------------------------------------------------------------------ Prüfungen: Entitäten


def pruefe_entitaeten():
    b = BERICHT
    zust = D.zustaende
    je = collections.Counter(e.split(".")[0] for e in zust)
    b.angabe("Bestand", f"{len(zust)} Entitäten, {len(D.geraete)} Geräte, {len(D.automationen)} Automationen, {len(D.skripte)} Skripte, {len(D.bereiche)} Bereiche")
    b.anhang.append(("ENTITÄTEN JE ART", [", ".join(f"{d} {n}" for d, n in je.most_common())]))

    # Karteileichen
    gruppen = collections.defaultdict(list)
    for e in zust:
        if verwaist(e):
            gruppen[(D.register.get(e) or {}).get("platform", "?")].append(e)
    if gruppen:
        b.melde(
            WARNUNG, "Aufräumen", "verwaist",
            f"Verwaiste Entitäten: im Register, aber keine Integration liefert sie mehr ({sum(map(len, gruppen.values()))})",
            [(p, f"{p}: {len(x)} – {', '.join(sorted(x)[:12])}{' …' if len(x) > 12 else ''}") for p, x in sorted(gruppen.items(), key=lambda t: -len(t[1]))],
            "Erst Verweise umstellen (siehe Widersprüche), dann löschen: Einstellungen → Geräte & Dienste → Entitäten, Filter Status „Nicht bereitgestellt“.",
        )

    # Geräte ohne Verbindung: alle Entitäten nicht verfügbar
    je_geraet = collections.defaultdict(list)
    einzeln = collections.defaultdict(list)
    for e, z in zust.items():
        if not verwaist(e):
            g = (D.register.get(e) or {}).get("device_id")
            je_geraet[g].append(z)
    weg = []
    for g, zz in je_geraet.items():
        nv = [z for z in zz if z["state"] == "unavailable"]
        if not nv:
            continue
        # Knöpfe, Aktualisierungen und Szenen bleiben oft verfügbar, auch wenn das Gerät weg ist
        kern = [z for z in zz if z["entity_id"].split(".")[0] not in ("button", "update", "scene", "event", "notify")]
        if g and all(z["state"] == "unavailable" for z in kern):
            r = D.register[nv[0]["entity_id"]]
            seit = min(z for x in nv if (z := zeit(x["last_changed"])))
            raum = raum_von(nv[0]["entity_id"])
            weg.append((g, f"{geraet_name(g)}{f' ({raum})' if raum else ''}, {r['platform']}: {len(nv)} Entitäten, seit {kurz(seit)}"))
        else:
            for z in nv:
                if z["entity_id"].startswith(("automation.", "script.")):
                    continue
                einzeln[(D.register.get(z["entity_id"]) or {}).get("platform", "ohne Register")].append(z["entity_id"])
    if weg:
        b.melde(WARNUNG, "Geräte und Entitäten", "geraet_weg", f"Geräte nicht erreichbar ({len(weg)})", sorted(weg, key=lambda x: x[1]),
                "Die Zeit beginnt beim letzten Neustart neu.")
    if einzeln:
        b.melde(
            HINWEIS, "Geräte und Entitäten", "nicht_verfuegbar",
            f"Einzelne Entitäten nicht verfügbar, das Gerät sonst schon ({sum(map(len, einzeln.values()))})",
            [(p, f"{p}: {', '.join(sorted(x)[:15])}{' …' if len(x) > 15 else ''}") for p, x in sorted(einzeln.items())],
        )

    # Batterien
    leer = []
    for e, z in zust.items():
        a = z["attributes"]
        if a.get("device_class") != "battery":
            continue
        try:
            if (e.startswith("sensor.") and a.get("unit_of_measurement") == "%" and float(z["state"]) <= 15) or (
                e.startswith("binary_sensor.") and z["state"] == "on"
            ):
                leer.append((e, f"{name_von(e)}: {z['state'] + ' %' if e.startswith('sensor.') else 'schwach'} ({e})"))
        except ValueError:
            continue
    if leer:
        b.melde(WARNUNG, "Geräte und Entitäten", "batterie", "Batterien fast leer", leer)

    # Stumme Geräte: verfügbar, melden aber nichts mehr
    start = min((z for x in zust.values() if (z := zeit(x.get("last_reported")))), default=JETZT)
    if tage(start) > 3:
        stumm = []
        for g, zz in je_geraet.items():
            if not g:
                continue
            mess = [z for z in zz if z["entity_id"].startswith("sensor.") and z["attributes"].get("device_class") in ("temperature", "humidity", "battery", "power", "illuminance")
                    and z["state"] not in ("unavailable", "unknown")]
            zuletzt = max((t for z in zz if (t := zeit(z.get("last_reported")))), default=None)
            if mess and zuletzt and tage(zuletzt) > 3:
                stumm.append((g, f"{geraet_name(g)} ({D.register[mess[0]['entity_id']]['platform']}): seit {tage(zuletzt):.0f} Tagen keine Meldung"))
        if stumm:
            b.melde(WARNUNG, "Geräte und Entitäten", "stumm", "Geräte gelten als verfügbar, melden aber seit Tagen nichts", stumm)

    # Integrationen, die selbst einen Fehler in einem Attribut nennen
    meldet = [
        (e, f"{name_von(e)} ({e}): {str(z['attributes'][k])[:300]}")
        for e, z in zust.items() for k in ("fehler", "error", "last_error", "error_message")
        if z["attributes"].get(k) and str(z["attributes"][k]).lower() not in ("none", "no error", "ok", "0", "false", "[]", "{}", "unknown")
    ]
    if meldet:
        b.melde(HINWEIS, "Geräte und Entitäten", "attribut_fehler", "Entitäten, die selbst einen Fehler nennen", meldet)

    # Nachfolger mit Nummer, Original verwaist oder tot
    folge = []
    for e in zust:
        m = re.fullmatch(r"(.+)_([2-9])", e)
        if m and m[1] in zust and zust[e]["state"] != "unavailable" and verwaist(m[1]):
            folge.append((e, f"{m[1]} ist verwaist, der Nachfolger heißt {e}"))
    if folge:
        b.melde(
            WARNUNG, "Widersprüche", "nachfolger", "Entitäten doppelt: die alte ist tot, die neue hat eine Nummer am Ende", folge,
            "Die alte löschen und die neue auf den alten Namen umbenennen, dann passen alle Verweise wieder.",
        )

    meld = WS.frage("persistent_notification/get")
    if meld:
        b.melde(HINWEIS, "Protokoll", "benachrichtigung", "Offene Benachrichtigungen in Home Assistant",
                [(m["notification_id"], f"{m.get('title') or m['notification_id']}: {' '.join(str(m.get('message')).split())[:250]}") for m in meld])


# ------------------------------------------------------------------------------------------------ Prüfungen: Verweise


def sammle_dashboards():
    """Alle Dashboards; das Übersichts-Dashboard kann automatisch erzeugt sein."""
    liste = [(None, "Übersicht")] + [(d["url_path"], d.get("title") or d["url_path"]) for d in WS.frage("lovelace/dashboards/list")]
    for pfad, titel in liste:
        try:
            D.dashboards[titel if titel not in D.dashboards else f"{titel} ({pfad})"] = WS.frage("lovelace/config", url_path=pfad)
        except WsFehler as f:
            # „No config found“: automatisch erzeugt, nichts zu prüfen
            if "no config" not in str(f).lower():
                BERICHT.melde(FEHLER, "Dashboards", f"dashboard_{pfad}", f"Dashboard „{titel}“ lässt sich nicht laden: {f}")


def yaml_dateien():
    aus = {".storage", ".cloud", ".git", "custom_components", "www", "blueprints", "deps", "tts", "backups", "node_modules", "__pycache__", "image", "media"}
    for ordner, unter, dateien in os.walk(KONFIG):
        unter[:] = sorted(u for u in unter if u not in aus and not u.startswith(".") and os.path.join(ordner, u) not in LAUFWERKE)
        for d in sorted(dateien):
            if d.endswith((".yaml", ".yml", ".jinja")) and d != "secrets.yaml":
                yield Path(ordner) / d


def yaml_verweise(p):
    """Verweise in einer YAML-Datei, zeilenweise: (Entität, Zeile). Ohne YAML-Leser, deshalb vorsichtig."""
    esp = "esphome" in p.relative_to(KONFIG).parts
    for nr, zeile in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        zeile = re.sub(r"(^|\s)#(?!\}).*$", "", zeile)
        m = re.match(r"\s*(?:-\s+)*(?:[\"']?([\w.-]+)[\"']?\s*:(?:\s+|$))?(?:-\s+)?(.*)$", zeile)
        taste, wert = m.group(1) or "", m.group(2).strip()
        if esp and taste != "entity_id":
            continue
        if taste in KEIN_VERWEIS and "{" not in wert:
            continue
        if taste in ("action", "service", "perform_action") and AKTION.fullmatch(wert.strip("\"' ")):
            continue
        if "." in taste and not wert:
            wert = taste
        nackt = wert.strip("\"'[] ")
        for e, _ in entitaeten(nackt if LISTE.fullmatch(nackt) else wert):
            yield e, nr


def pruefe_verweise():
    """Das Herzstück: Verweist etwas auf Entitäten, Geräte, Aktionen, die es nicht (mehr) gibt?"""
    b = BERICHT
    orte = collections.defaultdict(lambda: collections.defaultdict(list))  # (Art, Kennung) -> Bereich -> Orte

    def merke(bereich, wo, konfig):
        for v in verweise(konfig):
            orte[v][bereich].append(wo)

    for e, k in D.automationen.items():
        merke("logik", f"Automation „{name_von(e)}“{' (aus)' if D.zustaende[e]['state'] == 'off' else ''}", k)
    for e, k in D.skripte.items():
        merke("logik", f"Skript „{name_von(e)}“", k)
    for titel, k in D.dashboards.items():
        merke("anzeige", f"Dashboard „{titel}“", k)
    for e, z in D.zustaende.items():
        glieder = z["attributes"].get("entity_id")
        if isinstance(glieder, list) and not verwaist(e):
            for g in glieder:
                if isinstance(g, str) and AKTION.fullmatch(g):
                    orte[("entitaet", g)]["logik"].append(f"{'Szene' if e.startswith('scene.') else 'Gruppe'} „{name_von(e)}“")
        if e.startswith("person."):
            for g in z["attributes"].get("device_trackers") or []:
                orte[("entitaet", g)]["logik"].append(f"Person „{name_von(e)}“")
    try:
        for x in json.loads((KONFIG / ".storage/core.config_entries").read_text(encoding="utf-8"))["data"]["entries"]:
            if not x.get("disabled_by"):
                merke("logik", f"Einstellungen von {x['domain']} „{x['title']}“", [x.get("data"), x.get("options"), x.get("subentries")])
    except (OSError, ValueError, KeyError) as f:
        b.offen.append(f"Einstellungen der Integrationen: {type(f).__name__}")
    for p in yaml_dateien():
        rel = str(p.relative_to(KONFIG))
        if rel in ("automations.yaml", "scripts.yaml"):
            continue  # schon über Home Assistant gelesen, dort mit Namen
        try:
            anzeige = re.search(r"^views:|^\s*(?:-\s+)?cards:|type:\s*[\"']?custom:", p.read_text(encoding="utf-8", errors="replace"), re.M)
            for e, nr in yaml_verweise(p):
                orte[("entitaet", e)]["anzeige" if anzeige else "logik"].append(f"{rel}:{nr}")
        except OSError:
            continue

    def wo(bereiche):
        alle = list(dict.fromkeys(o for x in bereiche.values() for o in x))
        return "; ".join(alle[:6]) + (f"; und {len(alle) - 6} weitere" if len(alle) > 6 else "")

    kennungen = {r["id"] for r in D.register.values()}
    dom_ids = collections.defaultdict(list)
    for e in D.zustaende:
        if not verwaist(e):
            dom_ids[e.split(".")[0]].append(e)

    def aehnlich(e):
        d, o = e.split(".", 1)
        nah = difflib.get_close_matches(e, dom_ids[d], 1, 0.82) or [f"{x}.{o}" for x in dom_ids if x != d and f"{x}.{o}" in dom_ids[x]][:1]
        return f" – vielleicht {nah[0]}?" if nah else ""

    fehlt, nur_anzeige, aus, tot = [], [], [], []
    for (art, e), bereiche in sorted(orte.items()):
        if art == "kennung" and e not in kennungen:
            fehlt.append((e, f"Entität mit Kennung {e[:8]}… (gelöscht) ← {wo(bereiche)}"))
        if art != "entitaet":
            continue
        r = D.register.get(e)
        if e not in D.zustaende and r is None:
            (fehlt if "logik" in bereiche else nur_anzeige).append((e, f"{e}{aehnlich(e)} ← {wo(bereiche)}"))
        elif r and r.get("disabled_by"):
            aus.append((e, f"{e} ← {wo(bereiche)}"))
        elif verwaist(e):
            tot.append((e, f"{e}{aehnlich(e)} ← {wo(bereiche)}"))
    if fehlt:
        b.melde(FEHLER, "Widersprüche", "fehlt", f"Entitäten werden benutzt, existieren aber nicht ({len(fehlt)})", fehlt)
    if tot:
        b.melde(FEHLER, "Widersprüche", "benutzt_verwaist", f"Verwaiste Entitäten werden noch benutzt, sie liefern nie wieder einen Wert ({len(tot)})", tot)
    if aus:
        b.melde(WARNUNG, "Widersprüche", "benutzt_aus", f"Deaktivierte Entitäten werden benutzt ({len(aus)})", aus)
    if nur_anzeige:
        b.melde(WARNUNG, "Dashboards", "anzeige_fehlt", f"Entitäten auf Dashboards existieren nicht ({len(nur_anzeige)})", nur_anzeige)

    aktion = [(x, f"{x} ← {wo(o)}") for (art, x), o in sorted(orte.items()) if art == "aktion" and x not in D.aktionen]
    if aktion:
        b.melde(FEHLER, "Widersprüche", "aktion_fehlt", "Aktionen, die es nicht gibt", aktion,
                "Oft eine umbenannte App auf dem Handy (notify.mobile_app_…) oder eine Integration, die gerade nicht läuft.")
    g_weg, g_alt = [], []
    for (art, x), o in sorted(orte.items()):
        if art != "geraet":
            continue
        if x in D.aufgeteilt:
            g_alt.append((x, f"{geraet_name((D.aufgeteilt[x].get('split_ids') or [x])[0])} ({x[:8]}…) ← {wo(o)}"))
        elif x not in D.geraete:
            g_weg.append((x, f"Gerät {x[:8]}… ← {wo(o)}"))
        elif D.geraete[x].get("disabled_by"):
            g_weg.append((x, f"{geraet_name(x)} ist deaktiviert ← {wo(o)}"))
    if g_weg:
        b.melde(FEHLER, "Widersprüche", "geraet_fehlt", "Geräte werden benutzt, existieren aber nicht mehr oder sind deaktiviert", g_weg)
    if g_alt:
        b.melde(HINWEIS, "Widersprüche", "geraet_aufgeteilt", "Verweise auf alte Geräte-Kennungen, die Home Assistant aufgeteilt hat", g_alt)
    zuordnung = []
    for (art, x), o in sorted(orte.items()):
        menge = {"area_id": D.bereiche, "label_id": D.labels, "floor_id": D.etagen}.get(art)
        if menge is not None and x not in menge:
            zuordnung.append((x, f"{ {'area_id': 'Bereich', 'label_id': 'Label', 'floor_id': 'Etage'}[art]} „{x}“ ← {wo(o)}"))
    if zuordnung:
        b.melde(FEHLER, "Widersprüche", "bereich_fehlt", "Bereiche, Labels oder Etagen, die es nicht gibt", zuordnung)


# ------------------------------------------------------------------------------------------------ Prüfungen: Automationen

WIRKUNG = {
    "turn_on": "an", "turn_off": "aus", "toggle": "um", "open_cover": "auf", "close_cover": "zu", "lock": "verriegelt", "unlock": "entriegelt",
    "open_valve": "auf", "close_valve": "zu", "start": "start", "return_to_base": "zurück", "dock": "zurück",
}
GEGENTEIL = [{"an", "aus"}, {"auf", "zu"}, {"verriegelt", "entriegelt"}, {"start", "zurück"}]


def als_liste(x):
    return x if isinstance(x, list) else [] if x is None else [x]


def ausloeser(k):
    """Auslöser vereinheitlicht, damit gleiche als gleich erkannt werden."""
    for t in als_liste(k.get("triggers", k.get("trigger"))):
        if not isinstance(t, dict) or t.get("enabled") is False:
            continue
        t = {("trigger" if a == "platform" else a): (als_liste(v) if a == "entity_id" else v) for a, v in t.items() if a not in ("id", "alias", "enabled", "variables")}
        yield t


def wirkungen(o):
    """(Entität, Wirkung) aller Aktionen, auch in Verzweigungen."""
    if isinstance(o, dict):
        if o.get("enabled") is False:
            return
        a = o.get("action") or o.get("service")
        if isinstance(a, str) and "." in a and (w := WIRKUNG.get(a.split(".", 1)[1])):
            ziele = [o.get("entity_id"), (o.get("target") or {}).get("entity_id") if isinstance(o.get("target"), dict) else None,
                     (o.get("data") or {}).get("entity_id") if isinstance(o.get("data"), dict) else None]
            for z in ziele:
                for e in als_liste(z):
                    if isinstance(e, str) and AKTION.fullmatch(e):
                        yield e, w
        for v in o.values():
            yield from wirkungen(v)
    elif isinstance(o, list):
        for v in o:
            yield from wirkungen(v)


def ausloeser_text(t):
    art = str(t.get("trigger"))
    e = ", ".join(str(x) for x in als_liste(t.get("entity_id"))) or t.get("event_type") or t.get("at") or t.get("event") or t.get("topic") or ""
    grenze = "".join(f" {z} {t[k]}" for k, z in (("from", "von"), ("to", "→"), ("above", ">"), ("below", "<"), ("for", "für"), ("offset", "Versatz")) if t.get(k) not in (None, ""))
    if art == "template":
        e = " ".join(str(t.get("value_template")).split())[:80]
    return f"{art} {e}{grenze}".strip()


def pruefe_automationen():
    b = BERICHT
    kaputt, weg, aus, nie, alt, zeilen = [], [], [], [], [], []
    nach_id = {}
    for e in sorted(x for x in D.zustaende if x.startswith("automation.")):
        z = D.zustaende[e]
        a, k = z["attributes"], D.automationen.get(e) or {}
        nach_id[a.get("id")] = e
        zuletzt = zeit(a.get("last_triggered"))
        if verwaist(e):
            weg.append((e, f"„{name_von(e)}“ ({e})"))
            continue
        if z["state"] == "unavailable":
            kaputt.append((e, f"„{name_von(e)}“ ({e})"))
        elif z["state"] == "off":
            aus.append((e, f"„{name_von(e)}“, zuletzt {kurz(zuletzt)}"))
        elif not zuletzt:
            nie.append((e, f"„{name_von(e)}“"))
        elif tage(zuletzt) > 180:
            alt.append((e, f"„{name_von(e)}“, zuletzt {kurz(zuletzt)}"))
        if "use_blueprint" in k:
            wenn = f"Blaupause {k['use_blueprint'].get('path')}"
            tut = ""
        else:
            wenn = " | ".join(ausloeser_text(t) for t in ausloeser(k))
            schritte = k.get("actions", k.get("action"))
            w = [f"{x} {y}" for x, y in dict.fromkeys(wirkungen(schritte))]
            andere = sorted({v for art, v in verweise(schritte) if art == "aktion" and v.split(".")[1] not in WIRKUNG})
            tut = ", ".join(w + andere)
        bed = len(als_liste(k.get("conditions", k.get("condition"))))
        zeilen.append(f"{ {'on': '●', 'off': '○'}.get(z['state'], '✗')} {name_von(e)} | {kurz(zuletzt)} | {a.get('mode')} | WENN {wenn[:260]}{f' | {bed} Bed.' if bed else ''} | DANN {tut[:260]}")
    b.anhang.append(("AUTOMATIONEN (● an, ○ aus, ✗ defekt | zuletzt | Modus | Auslöser | Wirkung)", zeilen))
    b.anhang.append(("SKRIPTE (zuletzt | Wirkung)", [
        f"{name_von(e)} | {kurz(zeit(D.zustaende[e]['attributes'].get('last_triggered')))} | {', '.join([f'{x} {y}' for x, y in dict.fromkeys(wirkungen(k.get('sequence')))] + sorted({v for art, v in verweise(k.get('sequence')) if art == 'aktion' and v.split('.')[1] not in WIRKUNG}))[:260]}"
        for e, k in sorted(D.skripte.items())]))
    if kaputt:
        b.melde(FEHLER, "Automationen", "defekt", "Automationen mit fehlerhafter Konfiguration, laufen nicht", kaputt)
    if weg:
        b.melde(WARNUNG, "Aufräumen", "automation_verwaist", "Automationen gelöscht, stehen aber noch im Register", weg)
    if aus:
        b.melde(HINWEIS, "Automationen", "ausgeschaltet", "Ausgeschaltete Automationen", aus)
    if nie:
        b.melde(HINWEIS, "Automationen", "nie", "Eingeschaltet, aber noch nie ausgelöst", nie, "Bei neuen oder seltenen Automationen normal.")
    if alt:
        b.melde(HINWEIS, "Automationen", "lange_nicht", "Seit über 180 Tagen nicht ausgelöst", alt)
    namen = collections.defaultdict(list)
    for e in D.automationen:
        namen[name_von(e).strip().lower()].append(e)
    if d := [(n, f"„{name_von(x[0])}“: {', '.join(x)}") for n, x in namen.items() if len(x) > 1]:
        b.melde(WARNUNG, "Widersprüche", "name_doppelt", "Mehrere Automationen mit gleichem Namen", d)

    # Letzter Lauf mit Fehler
    laeufe = {}
    for art in ("automation", "script"):
        for t in WS.frage("trace/list", domain=art):
            if not t.get("not_triggered") and t["timestamp"]["start"] > (laeufe.get((art, t["item_id"])) or {"timestamp": {"start": ""}})["timestamp"]["start"]:
                laeufe[(art, t["item_id"])] = t
    f = []
    for (art, i), t in laeufe.items():
        if t.get("error") or t.get("script_execution") in ("error", "disallowed_recursion_detected", "failed_max_runs"):
            e = nach_id.get(i) if art == "automation" else f"script.{i}"
            if e in D.zustaende:
                f.append((e, f"„{name_von(e)}“ am {kurz(zeit(t['timestamp']['start']))} bei {t.get('last_step')}: {str(t.get('error') or t['script_execution'])[:250]}"))
    if f:
        b.melde(FEHLER, "Automationen", "lauf_fehler", "Der letzte Lauf endete mit einem Fehler", f)

    # Doppelte und gegenläufige
    fertig = {}
    for e, k in D.automationen.items():
        if D.zustaende[e]["state"] == "on" and k and "use_blueprint" not in k:
            schritte = k.get("actions", k.get("action"))
            je = collections.defaultdict(set)
            for x, w in wirkungen(schritte):
                je[x].add(w)
            fertig[e] = ({json.dumps(t, sort_keys=True, default=str): t for t in ausloeser(k)}, je, json.dumps(schritte, sort_keys=True, default=str),
                         json.dumps(k.get("conditions", k.get("condition")) or [], sort_keys=True, default=str))
    doppelt, gegen = [], []
    liste = sorted(fertig)
    for n, x in enumerate(liste):
        for y in liste[n + 1 :]:
            (tx, wx, sx, bx), (ty, wy, sy, by) = fertig[x], fertig[y]
            gleich = set(tx) & set(ty)
            if not gleich:
                continue
            if set(tx) == set(ty) and sx == sy and bx == by:
                doppelt.append((f"{x}|{y}", f"„{name_von(x)}“ und „{name_von(y)}“"))
                continue
            for z in sorted(set(wx) & set(wy)):
                if len(wx[z]) == len(wy[z]) == 1 and wx[z] | wy[z] in GEGENTEIL:
                    bed = " (beide mit Bedingungen, vielleicht gewollt)" if bx != "[]" and by != "[]" else ""
                    gegen.append((f"{x}|{y}|{z}", f"{z}: „{name_von(x)}“ → {min(wx[z])}, „{name_von(y)}“ → {min(wy[z])}, gleicher Auslöser {ausloeser_text(tx[min(gleich)])}{bed}"))
    if doppelt:
        b.melde(WARNUNG, "Widersprüche", "automation_doppelt", "Zwei Automationen machen genau dasselbe", doppelt)
    if gegen:
        b.melde(WARNUNG, "Widersprüche", "gegenlaeufig", "Automationen arbeiten beim selben Auslöser gegeneinander", gegen)


# ------------------------------------------------------------------------------------------------ Prüfungen: Rest


def pruefe_dashboards():
    b = BERICHT
    quellen = versuch("lovelace/resources", [])
    texte, fehlt, namen = [], [], collections.defaultdict(list)
    for q in quellen:
        pfad = urllib.parse.unquote(urllib.parse.urlsplit(q["url"]).path)
        namen[re.sub(r"^/hacsfiles/", "/local/community/", pfad)].append(q["url"])
        datei = None
        if pfad.startswith("/hacsfiles/"):
            datei = KONFIG / "www/community" / pfad[len("/hacsfiles/") :]
        elif pfad.startswith("/local/"):
            datei = KONFIG / "www" / pfad[len("/local/") :]
        if datei is None:
            texte.append(pfad)
            continue
        gz = datei.with_name(datei.name + ".gz")
        if not datei.is_file() and not gz.is_file():
            fehlt.append((pfad, pfad))
            continue
        try:
            texte.append(pfad + (datei.read_bytes() if datei.is_file() else gzip.decompress(gz.read_bytes())).decode("utf-8", "replace"))
        except (OSError, EOFError):
            continue
    if fehlt:
        b.melde(FEHLER, "Dashboards", "ressource_fehlt", "Eingetragene Karten-Dateien fehlen auf der Platte", fehlt,
                "Einstellungen → Dashboards → ⋮ → Ressourcen: Eintrag löschen oder die Karte in HACS neu herunterladen.")
    if d := [(p, f"{p} ({len(x)}×)") for p, x in namen.items() if len(x) > 1]:
        b.melde(WARNUNG, "Widersprüche", "ressource_doppelt", "Karten-Dateien doppelt eingetragen (zwei Fassungen können sich stören)", d)
    for p in (KONFIG / "custom_components").glob("**/*.js"):
        try:
            if p.stat().st_size < 8 * 1024**2:
                texte.append(p.name + p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    for p in yaml_dateien():
        if p.name == "configuration.yaml" or "packages" in p.parts:
            for u in re.findall(r"/local/([\w./-]+\.js)", p.read_text(encoding="utf-8", errors="replace")):
                try:
                    texte.append(u + (KONFIG / "www" / u).read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
    karten = collections.defaultdict(set)
    for titel, k in D.dashboards.items():
        for taste, t in lauf(k):
            if taste == "type" and t.startswith("custom:"):
                karten[t[7:]].add(titel)
    # Manche Module setzen Namen zusammen (mushroom-…); dann genügt der Anfang im Dateinamen
    ohne = [(n, f"custom:{n} auf {', '.join(sorted(x))}") for n, x in sorted(karten.items())
            if not any(n in t or (len(n.split("-")[0]) > 4 and n.split("-")[0] in t[:200].lower()) for t in texte)]
    if ohne:
        b.melde(WARNUNG, "Dashboards", "karte_ohne_datei", "Karten werden benutzt, aber keine installierte Datei liefert sie", ohne)
    b.angabe("Dashboards", f"{len(D.dashboards)}, {len(quellen)} Karten-Dateien, {len(karten)} verschiedene eigene Karten")


def pruefe_statistik():
    b = BERICHT
    i = WS.frage("recorder/info")
    if not i.get("recording") or not i.get("thread_running"):
        b.melde(FEHLER, "Energie und Statistik", "recorder", "Der Verlauf wird nicht aufgezeichnet")
    if i.get("backlog", 0) > (i.get("max_backlog") or 1e9) / 10:
        b.melde(WARNUNG, "Energie und Statistik", "recorder_rueckstand", f"Der Verlauf kommt nicht hinterher: {i['backlog']} Einträge warten")
    alt = KONFIG / "home-assistant_v2.db"
    if not i.get("db_in_default_location") and alt.is_file():
        z = dt.datetime.fromtimestamp(alt.stat().st_mtime, dt.UTC)
        b.melde(HINWEIS, "Aufräumen", "alte_datenbank", f"Alte Verlaufsdatenbank liegt noch da: {alt.name}, {groesse(alt.stat().st_size)}, zuletzt geändert {kurz(z)}; benutzt wird eine andere")
    b.angabe("Verlauf", "eigene Datenbank (z. B. MariaDB)" if not i.get("db_in_default_location") else "Standard (SQLite)")

    worte = {
        "units_changed": "Einheit passt nicht mehr zur Statistik", "mean_type_changed": "Art des Mittelwerts hat sich geändert",
        "state_class_removed": "keine Statistik mehr (state_class fehlt)", "entity_not_recorded": "vom Verlauf ausgeschlossen",
        "entity_no_longer_recorded": "wird nicht mehr aufgezeichnet", "no_state": "Entität gibt es nicht mehr", "unsupported_state_class": "ungültige state_class",
    }
    je = collections.defaultdict(list)
    for e, x in WS.frage("recorder/validate_statistics").items():
        for p in x:
            je[p["type"]].append(e)
    if je:
        b.melde(WARNUNG, "Widersprüche", "statistik", f"Statistiken passen nicht zu ihren Entitäten ({sum(map(len, je.values()))})",
                [(t, f"{worte.get(t, t)}: {len(x)} – {', '.join(sorted(x)[:25])}{' …' if len(x) > 25 else ''}") for t, x in je.items()],
                "Entwicklerwerkzeuge → Statistik: dort lässt sich jeder Eintrag beheben.")
    try:
        e = [(f"{p['type']}|{x[0]}", f"{p['type']}: {x[0]}{f' ({x[1]})' if x[1] is not None else ''}") for g in WS.frage("energy/validate").values() for y in g for p in y for x in p["affected_entities"]]
        if e:
            b.melde(WARNUNG, "Energie und Statistik", "energie", "Das Energie-Dashboard meldet Probleme", list(dict.fromkeys(e)))
    except WsFehler as f:
        b.offen.append(f"Energie-Dashboard: {f}")


def pruefe_sprache():
    b = BERICHT
    p = WS.frage("assist_pipeline/pipeline/list")
    fehlt, benutzt, zeilen = [], set(), []
    for x in p["pipelines"]:
        teile = {"Sprache→Text": x.get("stt_engine"), "Gespräch": x.get("conversation_engine"), "Text→Sprache": x.get("tts_engine")}
        benutzt |= {v for v in teile.values() if v}
        zeilen.append(f"{'★ ' if x['id'] == p.get('preferred_pipeline') else ''}{x['name']}: {', '.join(f'{n} {v}' for n, v in teile.items())}")
        for n, v in teile.items():
            if v and "." in v and (v not in D.zustaende or D.zustaende[v]["state"] == "unavailable"):
                fehlt.append((f"{x['name']}|{n}", f"„{x['name']}“: {n} nutzt {v}, das {'es nicht gibt' if v not in D.zustaende else 'nicht verfügbar ist'}"))
    b.anhang.append(("SPRACHASSISTENTEN (★ bevorzugt)", zeilen))
    if fehlt:
        b.melde(FEHLER, "Widersprüche", "assistent", "Sprachassistenten nutzen Dienste, die fehlen", fehlt)
    frei = [(e, f"{name_von(e)} ({e}, {(D.register.get(e) or {}).get('platform', '?')})") for e in D.zustaende
            if e.startswith(("stt.", "tts.", "wake_word.")) and e not in benutzt and not verwaist(e)]
    if frei:
        b.melde(HINWEIS, "Aufräumen", "sprachdienst_frei", "Sprachdienste, die kein Sprachassistent benutzt", frei,
                "Automationen können sie trotzdem benutzen (z. B. tts.speak); vor dem Entfernen dort nachsehen.")

    freigabe = WS.frage("homeassistant/expose_entity/list")
    frei_e = [e for e, x in freigabe["exposed_entities"].items() if x.get("conversation")]
    namen = collections.defaultdict(list)
    tot = []
    for e in frei_e:
        if e not in D.zustaende or verwaist(e):
            tot.append((e, e))
        else:
            namen[(e.split(".")[0], name_von(e).strip().lower(), raum_von(e))].append(e)
    if d := [("|".join(n[:2]), f"„{name_von(x[0])}“{f' in {n[2]}' if n[2] else ''}: {', '.join(x)}") for n, x in namen.items() if len(x) > 1]:
        b.melde(WARNUNG, "Widersprüche", "sprachname", "Für den Sprachassistenten freigegeben und gleich benannt: er kann sie nicht unterscheiden", d)
    if tot:
        b.melde(HINWEIS, "Aufräumen", "freigabe_tot", "Für den Sprachassistenten freigegeben, gibt es aber nicht mehr", tot)
    b.angabe("Sprachassistent", f"{len(p['pipelines'])} Assistenten, {len(frei_e)} Entitäten freigegeben")


def pruefe_dateien():
    """Überbleibsel in der Konfiguration und in /share. Netzlaufwerke bleiben unberührt."""
    b = BERICHT
    alle = {p: p.read_text(encoding="utf-8", errors="replace") for p in yaml_dateien() if "esphome" not in p.relative_to(KONFIG).parts}
    bekannt = {"configuration.yaml", "automations.yaml", "scripts.yaml", "scenes.yaml", "known_devices.yaml", "ui-lovelace.yaml", "customize.yaml"}
    lose = []
    for p in alle:
        if p.parent != KONFIG or p.name in bekannt:
            continue
        if not any(re.search(rf"(?:!include|filename:)\s*[\"']?(?:\./)?{re.escape(p.name)}", t) for q, t in alle.items() if q != p):
            lose.append((p.name, f"{p.name}, zuletzt geändert {kurz(dt.datetime.fromtimestamp(p.stat().st_mtime, dt.UTC))}"))
    if lose:
        b.melde(HINWEIS, "Aufräumen", "yaml_lose", "YAML-Dateien, die keine andere Datei einbindet", lose)

    # gleiche unique_id zweimal: Home Assistant verwirft die zweite
    kennungen = collections.defaultdict(list)
    for p, t in alle.items():
        for nr, z in enumerate(t.splitlines(), 1):
            if m := re.match(r"\s*(?:-\s+)?unique_id:\s*[\"']?([^\"'#{}]+?)[\"']?\s*(?:#.*)?$", z):
                kennungen[m[1]].append(f"{p.relative_to(KONFIG)}:{nr}")
    if d := [(k, f"{k}: {', '.join(x)}") for k, x in kennungen.items() if len(x) > 1]:
        b.melde(WARNUNG, "Widersprüche", "unique_id", "Dieselbe unique_id steht mehrfach in YAML", d, "Bei verschiedenen Arten (sensor und switch) erlaubt, sonst fällt eine weg.")

    zeilen = []
    try:
        for name in sorted(os.listdir(FREIGABE)):
            p = FREIGABE / name
            if p == ABLAGE or str(p) in LAUFWERKE or p.is_symlink():
                continue
            summe = 0
            for o, u, dd in os.walk(p) if p.is_dir() else ():
                u[:] = [x for x in u if os.path.join(o, x) not in LAUFWERKE]
                summe += sum(os.lstat(os.path.join(o, x)).st_size for x in dd)
            zeilen.append(f"{p.name}: {groesse(summe or p.lstat().st_size)}, geändert {kurz(dt.datetime.fromtimestamp(p.lstat().st_mtime, dt.UTC))}")
    except OSError as f:
        b.offen.append(f"{FREIGABE}: {f.strerror}")
    if zeilen:
        b.anhang.append((f"INHALT VON {FREIGABE} (ohne Netzlaufwerke)", zeilen))


PRUEFUNGEN = [
    ("System und Gerät", pruefe_system),
    ("Supervisor und Netzlaufwerke", pruefe_supervisor),
    ("Apps", pruefe_apps),
    ("Kernelprotokoll", pruefe_kern),
    ("Sicherungen", pruefe_sicherungen),
    ("Konfiguration (kann eine Minute dauern)", pruefe_konfiguration),
    ("Integrationen", pruefe_integrationen),
    ("Reparaturen", pruefe_reparaturen),
    ("Protokoll", pruefe_protokoll),
    ("Geräte und Entitäten", pruefe_entitaeten),
    ("Dashboards lesen", sammle_dashboards),
    ("Verweise: Gibt es alles, was benutzt wird?", pruefe_verweise),
    ("Automationen und Skripte", pruefe_automationen),
    ("Dashboards", pruefe_dashboards),
    ("Verlauf, Statistik, Energie", pruefe_statistik),
    ("Sprachassistent", pruefe_sprache),
    ("Dateien", pruefe_dateien),
]


# ------------------------------------------------------------------------------------------------ Ausgabe


def vergleich():
    """Neu und erledigt seit der letzten Prüfung."""
    jetzt = {schwaerze(f"{b['art']}|{k}"): schwaerze(t) for b in BERICHT.befunde if b["art"] not in ("update", "app_update") for k, t in (b["einzel"] or [("", b["titel"])])}
    datei = ABLAGE / "letzte.json"
    try:
        davor = json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        davor = None
    schreibe(datei, json.dumps({"zeit": JETZT.isoformat(), "befunde": jetzt}, ensure_ascii=False))
    if not davor:
        return None
    alt = davor["befunde"]
    return zeit(davor["zeit"]), [jetzt[k] for k in jetzt if k not in alt], [alt[k] for k in alt if k not in jetzt]


def schreibe(p, text):
    p.write_text(text, encoding="utf-8")
    p.chmod(0o600)


def baue_bericht(verg):
    b = BERICHT
    z = [
        f"HOME-ASSISTANT-PRÜFUNG vom {kurz(JETZT)} (Fassung {FASSUNG})",
        "Nur gelesen, nichts geändert. Passwörter, Schlüssel und Adressen sind geschwärzt.",
        "",
        f"ERGEBNIS: {b.zahl(FEHLER)} Fehler, {b.zahl(WARNUNG)} Warnungen, {b.zahl(HINWEIS)} Hinweise",
        "",
        "ANGABEN",
        *(f"  {n}: {w}" for n, w in b.angaben),
    ]
    if verg:
        seit, neu, weg = verg
        z += ["", f"SEIT DER LETZTEN PRÜFUNG ({kurz(seit)}): {len(neu)} neu, {len(weg)} erledigt"]
        z += [f"  + {t[:220]}" for t in neu[:40]] + [f"  ✓ {t[:220]}" for t in weg[:40]]
    nr = 0
    for stufe, titel in STUFEN.items():
        teil = sorted((x for x in b.befunde if x["stufe"] == stufe), key=lambda x: (x["bereich"] != "Widersprüche", x["bereich"]))
        if not teil:
            continue
        z += ["", "=" * 70, titel, "=" * 70]
        for x in teil:
            nr += 1
            z += ["", f"{nr}. [{x['bereich']}] {x['titel']}"]
            z += [f"   - {t}" for _, t in x["einzel"][:MAX_ZEILEN]]
            if len(x["einzel"]) > MAX_ZEILEN:
                z.append(f"   … und {len(x['einzel']) - MAX_ZEILEN} weitere")
            if x["rat"]:
                z.append(f"   → {x['rat']}")
    if b.offen:
        z += ["", "NICHT PRÜFBAR", *(f"  - {o}" for o in b.offen)]
    for titel, zeilen in b.anhang:
        if zeilen:
            z += ["", f"ANHANG: {titel}", *(f"  {t}" for t in zeilen)]
    return schwaerze("\n".join(z)) + "\n"


def eigene_adresse():
    """Adresse im Heimnetz (es wird nichts gesendet)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.178.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "homeassistant.local"
    finally:
        s.close()


def biete_an(text, dateiname):
    """Seite im Heimnetz mit Herunterladen und Kopieren; läuft im Hintergrund weiter, wenn das Terminal zugeht."""
    weg = "/" + secrets.token_urlsafe(12)
    seite = f"""<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Home-Assistant-Prüfung</title><body style="font:18px -apple-system,system-ui,sans-serif;margin:24px;max-width:46rem">
<h2>Home-Assistant-Prüfung</h2><p><a href="{weg}/{dateiname}" download style="display:inline-block;margin:0 8px 12px 0;padding:14px 20px;background:#03a9f4;color:#fff;border-radius:10px;text-decoration:none">Bericht herunterladen</a>
<button id="k" style="font:inherit;padding:13px 20px;border-radius:10px">Text kopieren</button></p>
<textarea id="t" readonly style="width:100%;height:60vh;font:13px ui-monospace,monospace;box-sizing:border-box">{html.escape(text)}</textarea>
<script>k.onclick=()=>{{t.focus();t.setSelectionRange(0,t.value.length);k.textContent=document.execCommand('copy')?'Kopiert ✓':'Bitte von Hand kopieren'}}</script></html>"""

    class Antwort(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == weg:
                daten, art = seite.encode(), "text/html; charset=utf-8"
            elif self.path == f"{weg}/{dateiname}":
                daten, art = text.encode(), "text/plain; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", art)
            self.send_header("Content-Length", str(len(daten)))
            self.send_header("Cache-Control", "no-store")
            if self.path != weg:
                self.send_header("Content-Disposition", f'attachment; filename="{dateiname}"')
            self.end_headers()
            self.wfile.write(daten)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Antwort)  # noqa: S104 - nur im Heimnetz, zufällige Adresse, 15 Minuten
    adresse = f"http://{eigene_adresse()}:{server.server_port}{weg}"
    if os.fork():
        server.socket.close()
        return adresse
    os.setsid()
    null = os.open(os.devnull, os.O_RDWR)
    for n in range(3):
        os.dup2(null, n)
    server.timeout = 5
    ende = time.monotonic() + SEITE_MINUTEN * 60
    while time.monotonic() < ende:
        server.handle_request()
    os._exit(0)


def main():
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    os.umask(0o077)
    sag(f"Home-Assistant-Prüfung {FASSUNG}: liest nur, ändert nichts.\n")
    if not TOKEN:
        sag("Kein Zugang gefunden. Bitte in der App „Advanced SSH & Web Terminal“ auf dem Home-Assistant-Gerät starten.")
        return 2
    try:
        ABLAGE.mkdir(parents=True, exist_ok=True)
        sag("· Daten holen …")
        hole()
    except (OSError, WsFehler, ValueError, KeyError) as f:
        sag(f"Home Assistant antwortet nicht wie erwartet: {type(f).__name__}: {schwaerze(str(f))}")
        return 2
    for name, was in PRUEFUNGEN:
        sag(f"· {name} …")
        try:
            was()
        except Exception as f:  # noqa: BLE001 - eine gescheiterte Prüfung darf die übrigen nicht verhindern
            zeile = f.__traceback__
            while zeile.tb_next:
                zeile = zeile.tb_next
            BERICHT.offen.append(f"{name}: {type(f).__name__}: {str(f)[:200]} (Zeile {zeile.tb_lineno})")
    try:
        verg = vergleich()
    except (OSError, ValueError, KeyError) as f:
        verg = None
        BERICHT.offen.append(f"Vergleich mit der letzten Prüfung: {type(f).__name__}")
    text = baue_bericht(verg)
    datei = ABLAGE / f"ha-pruefung_{JETZT.astimezone(ORT):%Y-%m-%d_%H%M}.txt"
    schreibe(datei, text)
    for alt in sorted(ABLAGE.glob("ha-pruefung_*.txt"))[:-10]:
        alt.unlink()

    b = BERICHT
    sag(f"\nERGEBNIS: {b.zahl(FEHLER)} Fehler, {b.zahl(WARNUNG)} Warnungen, {b.zahl(HINWEIS)} Hinweise\n")
    for x in b.befunde:
        if x["stufe"] == FEHLER or (x["stufe"] == WARNUNG and x["bereich"] == "Widersprüche"):
            sag(schwaerze(f"  {STUFEN[x['stufe']].split()[0]} {x['titel']}"))
    if b.offen:
        sag(f"  ({len(b.offen)} Punkte ließen sich nicht prüfen, steht im Bericht)")
    sag(f"\nBericht: {datei} ({groesse(len(text.encode()))})")
    if "--ohne-seite" not in sys.argv:
        sag(f"\nIn Safari öffnen (nur im Heimnetz, {SEITE_MINUTEN} Minuten lang):\n\n  {biete_an(text, datei.name)}\n")
        sag("Dort „Bericht herunterladen“ oder „Text kopieren“ und an Claude schicken.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
