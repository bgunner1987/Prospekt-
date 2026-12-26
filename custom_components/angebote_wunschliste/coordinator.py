"""Abgleich (regelmäßig und kurz nach jeder Änderung an Wunsch- oder Einkaufsliste): Angebotstabelle vom Pi holen,
Wünsche als „W: …“ auf die Einkaufsliste setzen und normale Einträge mit Angeboten ergänzen.

Abteilungsnummern („11. Badeschaum“): Wörterbuch und Suchbegriffe vom Rig; was dort unbekannt ist, ordnet die gewählte
KI-Aufgabe von Home Assistant (ai_task, z. B. Google Gemini) einmal zu, noch im selben Abgleich. Ändert jemand die
Nummer von Hand, gilt die künftig für diesen Eintrag. Beides steht dauerhaft in .storage/…abteilungen.

Start: Beim Einrichten wird nur die Angebotstabelle geprüft (sonst ConfigEntryNotReady); der erste Abgleich läuft erst,
wenn Home Assistant gestartet ist. Sind die To-do-Listen dann noch nicht geladen (Cookidoo meldet sich erst nach dem
Anmelden), wartet der Abgleich still bis zu LISTEN_WARTEN_SEKUNDEN; erscheint die Liste, gleicht er sofort ab.

Schreiben: Lehnt die Liste einen Text ab (Cookidoo: HTTP 4xx), wird einmal eine einfache Fassung geschrieben und für
diesen Text gemerkt (.storage/…texte). Andere Fehler pausieren diesen Eintrag (15 Minuten, dann länger), statt ihn
bei jedem Abgleich erneut zu versuchen; der Grund steht einmal im Protokoll.

Rechnen (0.13.2): Abgleich und Rezeptvorschläge rechnen in einem eigenen, kurzen Python-Prozess (rechenkern.py),
nicht mehr im Prozess von Home Assistant - vorher hing Home Assistant bei jedem Abgleich bis zu einer Minute. Sind
die Eingaben dieselben wie beim letzten Mal, gilt das gespeicherte Ergebnis, ohne neu zu rechnen.
"""

import asyncio
from datetime import timedelta
import hashlib
import logging
import os
import pickle
import sys
import tempfile
import time

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import (
    abgleich,
    angebotsdatei,
    cookidoo_quelle,
    logik,
    rechenkern,
    rezepte,
    rigsteuerung,
)
from .const import (
    ALTER_PREFIX,
    CONF_INTERVAL,
    CONF_KI,
    CONF_NACH_MAERKTEN,
    CONF_PREFIX,
    CONF_REZEPTLISTEN,
    CONF_RIG_STECKDOSE,
    CONF_SHOPPING,
    CONF_URL,
    CONF_VORRAT,
    CONF_WISHLIST,
    CONF_ZUTATEN,
    DEFAULT_INTERVAL,
    DEFAULT_NACH_MAERKTEN,
    DEFAULT_PREFIX,
    DEFAULT_VORRAT,
    DOMAIN,
    KI_PAUSE_SEKUNDEN,
    LISTEN_WARTEN_SEKUNDEN,
    MARKT_WARTEN_SEKUNDEN,
    SCHREIB_PAUSE_MAX,
    SCHREIB_PAUSE_SEKUNDEN,
)

_LOGGER = logging.getLogger(__name__)
REIHENFOLGE = [
    "entfernen",
    "kopie_entfernen",
    "kopf_entfernen",
    "aendern",
    "ergaenzen",
    "kopf_aendern",
    "kopf_oeffnen",
    "zutat_zurueck",
    "zutat_abhaken",
    "zutat_hoch",
    "hinzufuegen",
    "kopf_hinzufuegen",
]
SCHREIBEN = (
    "aendern",
    "ergaenzen",
    "hinzufuegen",
    "zutat_hoch",
    "kopf_aendern",
    "kopf_hinzufuegen",
)  # schreiben Text
UMBENENNEN = (
    "aendern",
    "ergaenzen",
    "kopf_aendern",
)  # schreiben über update_item (rename), die übrigen über add_item
ERSATZ_MERKEN = 300  # so viele abgelehnte Texte samt Ersatzfassung bleiben gespeichert
RECHENKERN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rechenkern.py")
RECHEN_ZEIT_MAX = 900  # Sekunden; länger rechnet der eigene Prozess nie (sonst abbrechen und im Notfallweg rechnen)
NOTFALL_SEKUNDEN = 3600  # nach einem Fehler des eigenen Prozesses so lange im Prozess von Home Assistant rechnen


def _einpacken(job):
    """Auftrag als Pickle und sein Fingerabdruck (gleiche Eingaben -> gleiches Ergebnis)."""
    blob = pickle.dumps(job, protocol=pickle.HIGHEST_PROTOCOL)
    return blob, hashlib.sha256(blob).hexdigest()


async def csv_holen(hass, url, zeit=30):
    session = async_get_clientsession(hass)
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=zeit)) as antwort:
        antwort.raise_for_status()
        return await antwort.read()


type WunschConfigEntry = ConfigEntry[WunschKoordinator]


class WunschKoordinator(DataUpdateCoordinator):
    config_entry: WunschConfigEntry

    def __init__(self, hass, entry):
        self.entry = entry
        einst = {**entry.data, **entry.options}
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(
                minutes=int(einst.get(CONF_INTERVAL, DEFAULT_INTERVAL))
            ),
        )
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.store_einkauf = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.einkauf"
        )  # ergänzte normale Einträge
        self.store_zutaten = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.zutaten"
        )  # hochgeholte Rezeptzutaten
        self.store_rezepte = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.rezepte"
        )  # Rezeptdetails aus Cookidoo
        self._aktuell = []
        self._rezept_aufgabe = (
            None  # Laden der Rezepte im Hintergrund (Merkliste: einige hundert Rezepte)
        )
        self._rezept_fehler = None
        self._preise = {}  # preisliste.csv vom Pi (Richtpreise für Gesamtkosten); bleibt bei Abruffehlern
        # frühere Angebote (angebote.csv vom Pi) für „*“ vor Bestpreisen: liegt als Datei im Zwischenordner, der
        # Rechenprozess liest sie von dort (0.13.2); _verlauf_lokal nur für den Notfallweg im eigenen Prozess
        self._verlauf_zeit = 0
        self._verlauf_info = None
        self._verlauf_lokal_obj = None
        self._verlauf_lokal_sha = None
        self._ordner = os.path.join(tempfile.gettempdir(), f"{DOMAIN}_{entry.entry_id}")
        self._merk = {}  # Art der Rechnung -> (Fingerabdruck der Eingaben, Ergebnis als Pickle)
        self._notfall_bis = 0  # bis dahin im Prozess von Home Assistant rechnen (eigener Prozess ging nicht)
        self.store_rig = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.rig"
        )  # Steckdose von uns eingeschaltet?
        self.rig = {}  # letzter Stand für den Sensor „Rig“
        self.store_abteilungen = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.abteilungen"
        )  # von Hand / per KI
        self._ki_pause = {}  # Eintrag -> Zeit, ab der die KI wieder gefragt wird (nach Fehlern)
        self._ki_stand = {}  # letzte KI-Anfrage für den Sensor
        self._wb = None
        self.store_texte = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.texte"
        )  # abgelehnter Text -> Ersatzfassung
        self._ersatz = None
        self._schreib_pause = {}  # Text -> {'n', 'bis', 'grund'} nach gescheitertem Schreiben
        self._wartet_seit = None  # seit wann eine To-do-Liste fehlt (Start: Cookidoo noch nicht angemeldet)
        self.rig_erreichbar = True
        self.rezept_auswahl = None  # Auswahl-Entität (select.py) für den Knopf „Rezept auf die Einkaufsliste“
        # Einkauf nach Märkten (0.13.0): aus = abgewählte Märkte (Schalter), angewandt = die, mit denen die Liste
        # gerade sortiert ist (erst 2 Minuten nach dem letzten Umschalten), woche = Angebotswoche der Tabelle (neue
        # Prospekte ausgewertet: alle Märkte wieder an)
        self.store_maerkte = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.maerkte")
        self.maerkte = {
            "aus": [],
            "angewandt": [],
            "woche": None,
            "zurueckgesetzt": None,
        }
        self._markt_timer = None
        self.markt_wartet_bis = None

    # ------------------------------------------------------------ Einkauf nach Märkten

    @property
    def nach_maerkten(self):
        return bool(self.einst.get(CONF_NACH_MAERKTEN, DEFAULT_NACH_MAERKTEN))

    async def maerkte_laden(self):
        gespeichert = await self.store_maerkte.async_load() or {}
        self.maerkte.update({k: v for k, v in gespeichert.items() if k in self.maerkte})
        if (
            self.maerkte["aus"] != self.maerkte["angewandt"]
        ):  # Neustart während der Wartezeit: gleich übernehmen
            self.maerkte["angewandt"] = list(self.maerkte["aus"])
            await self.store_maerkte.async_save(self.maerkte)

    def markt_an(self, markt):
        return markt not in self.maerkte["aus"]

    async def markt_setzen(self, markt, an):
        """Schalter umgelegt: merken und die Liste erst 2 Minuten nach dem letzten Umschalten neu sortieren."""
        from homeassistant.helpers.event import async_call_later

        aus = set(self.maerkte["aus"])
        (aus.discard if an else aus.add)(markt)
        self.maerkte["aus"] = [k for k, _, _ in logik.MAERKTE if k in aus]
        await self.store_maerkte.async_save(self.maerkte)
        if self._markt_timer:
            self._markt_timer()
        self._markt_timer = async_call_later(
            self.hass, MARKT_WARTEN_SEKUNDEN, self._maerkte_uebernehmen
        )
        self.markt_wartet_bis = dt_util.now() + timedelta(seconds=MARKT_WARTEN_SEKUNDEN)
        self.async_update_listeners()

    async def _maerkte_uebernehmen(self, _jetzt=None):
        self._markt_timer = None
        self.markt_wartet_bis = None
        self.maerkte["angewandt"] = list(self.maerkte["aus"])
        await self.store_maerkte.async_save(self.maerkte)
        _LOGGER.info(
            "Einkauf nach Märkten: %s",
            ", ".join(self.markt_namen(self.maerkte["angewandt"])) or "keiner",
        )
        await self.async_request_refresh()

    def markt_namen(self, aus):
        return [logik.MARKT_NAME[k] for k, _, _ in logik.MAERKTE if k not in aus]

    def markt_abbrechen(self):
        if self._markt_timer:
            self._markt_timer()
            self._markt_timer = None

    async def tabelle_pruefen(self):
        """Vor dem Einrichten: Angebotstabelle erreichbar und lesbar? Sonst ConfigEntryNotReady (Home Assistant
        versucht es später erneut). Der eigentliche Abgleich läuft erst nach dem Start (__init__.py).
        """
        url = self.einst[CONF_URL]
        try:
            raw = await csv_holen(self.hass, url, zeit=10)
            await self.hass.async_add_executor_job(angebotsdatei.aus_bytes, raw)
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="tabelle_nicht_erreichbar",
                translation_placeholders={
                    "url": url,
                    "fehler": str(exc) or type(exc).__name__,
                },
            ) from exc
        except ValueError as exc:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="tabelle_unlesbar",
                translation_placeholders={"url": url, "fehler": str(exc)},
            ) from exc

    def _nicht_bereit(self, listen):
        """To-do-Listen, die (noch) nicht geladen sind: beim Start, oder wenn die Cookidoo-Anmeldung hakt."""
        out = []
        for liste in listen:
            zustand = self.hass.states.get(liste)
            if zustand is None or zustand.state == STATE_UNAVAILABLE:
                out.append(liste)
        return out

    @property
    def einst(self):
        einst = {**self.entry.data, **self.entry.options}
        if (
            einst.get(CONF_PREFIX) == ALTER_PREFIX
        ):  # gewünscht: „W: “ statt „Wunsch: “; Einträge werden umbenannt
            einst[CONF_PREFIX] = DEFAULT_PREFIX
        return einst

    async def _eintraege(self, liste, status=("needs_action",)):
        antwort = await self.hass.services.async_call(
            "todo",
            "get_items",
            {"entity_id": liste, "status": list(status)},
            blocking=True,
            return_response=True,
        )
        return list((antwort or {}).get(liste, {}).get("items", []))

    async def _rufen(self, dienst, liste, daten):
        await self.hass.services.async_call(
            "todo", dienst, {"entity_id": liste, **daten}, blocking=True
        )

    # ------------------------------------------------------------ Rechnen im eigenen Prozess (0.13.2)

    def _verlauf_ablegen(self, roh):
        """angebote.csv vom Pi im Zwischenordner ablegen (läuft im Executor); ältere Stände löschen."""
        sha = hashlib.sha256(roh).hexdigest()
        os.makedirs(self._ordner, exist_ok=True)
        datei = os.path.join(self._ordner, f"angebote_{sha[:20]}.csv")
        if not os.path.exists(datei):
            tmp = f"{datei}.tmp"
            with open(tmp, "wb") as f:
                f.write(roh)
            os.replace(tmp, datei)
        for name in os.listdir(self._ordner):
            if (
                name.startswith("angebote_")
                and name.endswith(".csv")
                and os.path.join(self._ordner, name) != datei
            ):
                os.remove(os.path.join(self._ordner, name))
        return {"datei": datei, "sha": sha, "ordner": self._ordner}

    def _lokal_rechnen(self, art, args):
        """Notfallweg (läuft im Executor): rechnen wie bis 0.13.1 im Prozess von Home Assistant."""
        info = self._verlauf_info
        if info and self._verlauf_lokal_sha != info["sha"]:
            try:
                self._verlauf_lokal_obj, _ = rechenkern.verlauf_laden(info)
            except Exception as exc:  # noqa: BLE001 - ohne Verlauf fehlen nur die Sterne
                _LOGGER.debug("Angebotsdatenbank nicht lesbar: %s", exc)
                self._verlauf_lokal_obj = None
            self._verlauf_lokal_sha = info["sha"]
        if self._wb is None:
            self._wb = abgleich.Woerterbuch.laden()
        verlauf = self._verlauf_lokal_obj if info else None
        return rechenkern.ARTEN[art](**args, verlauf=verlauf, wb=self._wb)

    async def _prozess(self, blob):
        """rechenkern.py als eigenen Prozess starten; liefert dessen Antwort (Pickle)."""
        # -P: Ordner der Integration nicht in den Suchpfad (select.py hieße sonst wie das Python-Modul select)
        # -s: keine Pakete aus dem Benutzerordner. PYTHONHASHSEED fest: gleichwertige Angebote werden in jedem
        # Rechenprozess gleich gewählt (sonst wechselte z. B. „Milch“ bei jedem Rechnen zwischen zwei Marken).
        umgebung = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        umgebung["PYTHONHASHSEED"] = "0"
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-P",
            "-s",
            RECHENKERN,
            __package__ or DOMAIN,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=umgebung,
        )
        try:
            async with asyncio.timeout(RECHEN_ZEIT_MAX):
                aus, fehler = await proc.communicate(blob)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError(
                f"Rechenprozess nach {RECHEN_ZEIT_MAX} Sekunden abgebrochen"
            ) from None
        except asyncio.CancelledError:  # Home Assistant fährt herunter oder lädt neu: Prozess nicht weiterlaufen lassen
            if proc.returncode is None:
                proc.kill()
            raise
        if proc.returncode != 0 or not aus:
            raise RuntimeError(
                f"Rechenprozess endete mit {proc.returncode}: "
                f"{fehler.decode('utf-8', 'replace').strip()[-300:]}"
            )
        return aus

    async def _rechnen_lassen(self, art, args):
        """Rechnung „rechnen“ (Abgleich) oder „rezepte“: im eigenen Prozess, bei gleichen Eingaben gar nicht."""
        job = {"art": art, "args": args, "verlauf": self._verlauf_info}
        blob, fingerabdruck = await self.hass.async_add_executor_job(_einpacken, job)
        merk = self._merk.get(art)
        if merk and merk[0] == fingerabdruck:
            return await self.hass.async_add_executor_job(pickle.loads, merk[1])
        ergebnis_pickle = None
        if time.time() >= self._notfall_bis:
            try:
                antwort = await self.hass.async_add_executor_job(
                    pickle.loads, await self._prozess(blob)
                )
            except Exception as exc:  # noqa: BLE001 - Prozess ging nicht: eine Weile im eigenen Prozess rechnen
                self._notfall_bis = time.time() + NOTFALL_SEKUNDEN
                _LOGGER.warning(
                    "Eigener Rechenprozess nicht möglich (%s); rechne eine Stunde lang wie bisher in "
                    "Home Assistant",
                    exc,
                )
            else:
                if antwort.get("ok"):
                    ergebnis_pickle = antwort["ergebnis"]
                    _LOGGER.debug(
                        "%s im eigenen Prozess: %.1f s", art, antwort.get("dauer", 0)
                    )
                    if antwort.get("verlauf_fehler"):
                        _LOGGER.debug(
                            "Angebotsdatenbank nicht lesbar: %s",
                            antwort["verlauf_fehler"],
                        )
                elif antwort.get(
                    "wertfehler"
                ):  # Tabelle unlesbar: wie bisher als Fehler melden
                    raise ValueError(antwort.get("fehler"))
                else:  # unerwarteter Fehler: im Notfallweg noch einmal (dort zeigt er sich, wie bisher, im Protokoll)
                    _LOGGER.warning(
                        "Rechenprozess meldet %s: %s",
                        antwort.get("art"),
                        antwort.get("spur") or antwort.get("fehler"),
                    )
        if ergebnis_pickle is None:
            ergebnis = await self.hass.async_add_executor_job(
                self._lokal_rechnen, art, args
            )
            ergebnis_pickle = await self.hass.async_add_executor_job(
                pickle.dumps, ergebnis, pickle.HIGHEST_PROTOCOL
            )
        self._merk[art] = (fingerabdruck, ergebnis_pickle)
        return await self.hass.async_add_executor_job(pickle.loads, ergebnis_pickle)

    async def _ki_einordnen(self, ki, sortierung):
        """Unbekannte Einträge (sonst „Sonstiges“) von der KI-Aufgabe einer Abteilung zuordnen lassen.
        Liefert {schlüssel: {'abteilung', 'quelle': 'ki'}}; Fehler halten den Abgleich nicht auf.
        """
        jetzt = time.time()
        offen = [
            (k, t)
            for k, t in sortierung.offen.items()
            if self._ki_pause.get(k, 0) <= jetzt
        ][: logik.KI_JE_ANFRAGE]
        if not offen:
            return {}
        texte = [t for _, t in offen]
        try:
            async with asyncio.timeout(90):
                antwort = await self.hass.services.async_call(
                    "ai_task",
                    "generate_data",
                    {
                        **logik.ki_anfrage(texte, sortierung.reihenfolge),
                        "entity_id": ki,
                    },
                    blocking=True,
                    return_response=True,
                )
        except Exception as exc:  # noqa: BLE001 - KI nicht erreichbar, Kontingent, falsche Antwort: später noch einmal
            for k, _ in offen:
                self._ki_pause[k] = jetzt + KI_PAUSE_SEKUNDEN
            self._ki_stand = {
                "fehler": f"{type(exc).__name__}: {exc}",
                "zeit": dt_util.now().isoformat(timespec="seconds"),
            }
            _LOGGER.warning("Abteilungen per KI (%s) nicht ermittelt: %s", ki, exc)
            return {}
        ergebnis = logik.ki_antwort(texte, (antwort or {}).get("data"))
        neu = {}
        for k, t in offen:
            if t in ergebnis:
                neu[k] = {"abteilung": ergebnis[t], "quelle": "ki"}
            else:
                self._ki_pause[k] = jetzt + KI_PAUSE_SEKUNDEN
        self._ki_stand = {
            "fehler": None,
            "zeit": dt_util.now().isoformat(timespec="seconds"),
            "zuletzt": {t: ergebnis.get(t) for t in texte},
        }
        _LOGGER.info("Abteilungen per KI: %s", {t: ergebnis.get(t) for t in texte})
        return neu

    async def _async_update_data(self):
        einst = self.einst
        liste, wliste, zliste = (
            einst[CONF_SHOPPING],
            einst[CONF_WISHLIST],
            einst.get(CONF_ZUTATEN) or None,
        )
        fehlt = self._nicht_bereit([wliste, liste])
        if fehlt:
            jetzt = time.time()
            self._wartet_seit = self._wartet_seit or jetzt
            if (
                jetzt - self._wartet_seit < LISTEN_WARTEN_SEKUNDEN
            ):  # Start: Listen kommen gleich, dann sofort abgleichen
                _LOGGER.debug("Abgleich wartet auf %s", ", ".join(fehlt))
                return {**(self.data or {}), "wartet_auf": fehlt}
            raise UpdateFailed(f"To-do-Liste nicht verfügbar: {', '.join(fehlt)}")
        self._wartet_seit = None
        if zliste and self._nicht_bereit([zliste]):
            _LOGGER.debug("Zutatenliste %s noch nicht geladen", zliste)
            zliste = None
        try:
            raw = await csv_holen(self.hass, einst[CONF_URL])
        except (aiohttp.ClientError, TimeoutError) as exc:
            # Ohne Tabelle wird nichts entfernt: die Einkaufsliste bleibt, wie sie ist
            raise UpdateFailed(
                f"Angebotstabelle nicht abrufbar ({einst[CONF_URL]}): {exc}"
            ) from exc
        zutaten = einkauf_alle = None
        try:
            wuensche = await self._eintraege(wliste)
            einkauf_alle = await self._eintraege(liste, ("needs_action", "completed"))
            einkauf = [e for e in einkauf_alle if e.get("status") == "needs_action"]
        except HomeAssistantError as exc:
            raise UpdateFailed(f"To-do-Liste nicht lesbar: {exc}") from exc
        if zliste:
            try:
                zutaten = await self._eintraege(zliste, ("needs_action", "completed"))
            except (
                HomeAssistantError
            ) as exc:  # Zutatenliste ist Zusatz: Rest läuft weiter
                _LOGGER.warning("Zutatenliste %s nicht lesbar: %s", zliste, exc)
        try:  # Preisliste neben der Angebotstabelle (Angebotsfinder ab 0.9.15): Bestpreise „*“, Gesamtkosten von Rezepten
            roh = await csv_holen(
                self.hass, einst[CONF_URL].rsplit("/", 1)[0] + "/preisliste.csv"
            )
            self._preise = await self.hass.async_add_executor_job(
                rezepte.preisliste_lesen, roh
            )
        except Exception as exc:  # noqa: BLE001 - ohne Preisliste fehlen nur Sternchen und Gesamtkosten
            _LOGGER.debug("Preisliste nicht abrufbar: %s", exc)
        if (
            time.time() - self._verlauf_zeit > 6 * 3600
        ):  # Angebotsdatenbank des Pi höchstens alle 6 Stunden holen
            try:
                roh = await csv_holen(
                    self.hass, einst[CONF_URL].rsplit("/", 1)[0] + "/angebote.csv"
                )
                self._verlauf_info = await self.hass.async_add_executor_job(
                    self._verlauf_ablegen, roh
                )
                self._verlauf_zeit = time.time()
            except Exception as exc:  # noqa: BLE001 - ohne Verlauf fehlen nur die Sternchen; in 30 Minuten noch einmal
                _LOGGER.debug("Angebotsdatenbank nicht abrufbar: %s", exc)
                self._verlauf_zeit = time.time() - 6 * 3600 + 1800
        gedaechtnis = await self.store.async_load() or {}
        gedaechtnis_einkauf = await self.store_einkauf.async_load() or {}
        gedaechtnis_zutaten = await self.store_zutaten.async_load() or {}
        zuordnungen = await self.store_abteilungen.async_load() or {}
        heute = dt_util.now().date()
        if self._ersatz is None:
            self._ersatz = dict(
                (await self.store_texte.async_load() or {}).get("ersatz") or {}
            )
        markt_args = (
            list(self.maerkte["angewandt"]) if self.nach_maerkten else None,
            self.maerkte.get("woche"),
            dict(self._ersatz),
        )

        def auftrag(zuordnungen_jetzt):
            return {
                "raw": raw,
                "wuensche": wuensche,
                "einkauf": einkauf,
                "gedaechtnis": gedaechtnis,
                "gedaechtnis_einkauf": gedaechtnis_einkauf,
                "einst": einst,
                "heute": heute,
                "zutaten": zutaten,
                "einkauf_alle": einkauf_alle,
                "gedaechtnis_zutaten": gedaechtnis_zutaten,
                "zuordnungen": zuordnungen_jetzt,
                "maerkte_aus": markt_args[0],
                "woche_vorher": markt_args[1],
                "ersatz": markt_args[2],
            }

        try:
            ergebnis = await self._rechnen_lassen("rechnen", auftrag(zuordnungen))
            sortierung = ergebnis[-1]
            ki_neu = {}
            if sortierung and sortierung.offen and einst.get(CONF_KI):
                ki_neu = await self._ki_einordnen(einst[CONF_KI], sortierung)
            if ki_neu:  # gleich mit den neuen Abteilungen rechnen: „Badeschaum“ wird direkt zu „11. Badeschaum“
                ergebnis = await self._rechnen_lassen(
                    "rechnen", auftrag({**sortierung.zuordnungen, **ki_neu})
                )
                sortierung = ergebnis[-1]
        except (
            ValueError
        ) as exc:  # Tabelle unlesbar (z. B. falsche Adresse liefert HTML)
            raise UpdateFailed(f"Angebotstabelle unlesbar: {exc}") from exc
        (
            n_alle,
            n_aktuell,
            aktionen,
            neu,
            uebersicht,
            e_neu,
            e_uebersicht,
            z_neu,
            z_uebersicht,
            (woche, neue_woche),
        ) = ergebnis[:-1]
        if woche and (
            not self.maerkte.get("woche") or list(woche) > list(self.maerkte["woche"])
        ):
            if neue_woche:  # neue Prospekte ausgewertet: wieder alle Märkte; wer wählt, wählt für die neue Woche
                self.markt_abbrechen()
                self.markt_wartet_bis = None
                self.maerkte.update(
                    aus=[],
                    angewandt=[],
                    zurueckgesetzt=dt_util.now().isoformat(timespec="seconds"),
                )
                _LOGGER.info(
                    "Einkauf nach Märkten: neue Angebotswoche %d-KW%02d, alle Märkte wieder an",
                    *woche,
                )
            self.maerkte["woche"] = list(woche)
            await self.store_maerkte.async_save(self.maerkte)
        if sortierung and sortierung.zuordnungen != zuordnungen:
            await self.store_abteilungen.async_save(sortierung.zuordnungen)
        for k, z in (sortierung.gelernt if sortierung else {}).items():
            _LOGGER.info("Abteilung von Hand: %s -> %s", k, z["abteilung"])
        ersatz_vorher = dict(self._ersatz)
        fehler, neue = await self._ausfuehren(
            aktionen, liste, zliste, einkauf, neu, e_neu, z_neu
        )
        if self._ersatz != ersatz_vorher:
            self._ersatz = dict(list(self._ersatz.items())[-ERSATZ_MERKEN:])
            await self.store_texte.async_save({"ersatz": self._ersatz})
        if neue:  # uid der neuen Einträge nachtragen (die Liste vergibt sie)
            nach_text = {e["summary"]: e["uid"] for e in await self._eintraege(liste)}
            for z in neu.values():
                if (
                    z.get("geschrieben")
                    and not z.get("uid")
                    and z["geschrieben"] in nach_text
                ):
                    z["uid"] = nach_text[z["geschrieben"]]
            for z in z_neu.values():
                if z.get("text") and not z.get("uid") and z["text"] in nach_text:
                    z["uid"] = nach_text[z["text"]]
        await self.store.async_save(neu)
        await self.store_einkauf.async_save(e_neu)
        await self.store_zutaten.async_save(z_neu)
        rezept_daten = await self._rezeptvorschlaege(einst, heute, raw)
        zuordnungen = sortierung.zuordnungen if sortierung else zuordnungen
        abteilungen = {
            "von_hand": sum(
                1 for z in zuordnungen.values() if z.get("quelle") == "hand"
            ),
            "per_ki": sum(1 for z in zuordnungen.values() if z.get("quelle") == "ki"),
            "ohne_abteilung": sorted((sortierung.offen if sortierung else {}).values()),
            "ki": einst.get(CONF_KI),
            **self._ki_stand,
        }
        if neue_woche:
            self.async_update_listeners()  # Schalter wieder an (vor dem Ergebnis, das kommt gleich)
        return {
            "angebote": n_alle,
            "aktuell": n_aktuell,
            "wuensche": uebersicht,
            "einkaufsliste": e_uebersicht,
            "zutaten": z_uebersicht,
            "abteilungen": abteilungen,
            **rezept_daten,
            "fehler": fehler,
            "ersatzfassungen": len(self._ersatz or {}),
            "stand": dt_util.now().isoformat(timespec="seconds"),
        }

    async def _ausfuehren(self, aktionen, liste, zliste, einkauf, neu, e_neu, z_neu):
        """Aktionen auf den Listen ausführen; Gedächtnis (neu, e_neu, z_neu) an das tatsächlich Geschriebene anpassen.
        Liefert (fehler für den Sensor, neue Einträge angelegt?).
        """
        fehler, neue, jetzt = [], False, time.time()
        vorhanden = {e["summary"]: e["uid"] for e in einkauf}
        for a in sorted(aktionen, key=lambda x: REIHENFOLGE.index(x.art)):
            text = self._ersatz.get(a.text, a.text) if a.text else a.text
            pause = self._schreib_pause.get(a.text) if a.art in SCHREIBEN else None
            try:
                if (
                    pause and pause["bis"] > jetzt
                ):  # kürzlich gescheitert: nicht bei jedem Abgleich erneut versuchen
                    raise HomeAssistantError(
                        f"pausiert bis {dt_util.as_local(dt_util.utc_from_timestamp(pause['bis'])):%H:%M} "
                        f"({pause['grund']})"
                    )
                if a.art in UMBENENNEN and text == a.alt:
                    pass  # Ersatzfassung steht schon da
                elif (
                    a.art == "hinzufuegen" and text in vorhanden
                ):  # schon da: übernehmen statt verdoppeln
                    neu[a.wunsch_uid]["uid"] = vorhanden[text]
                elif a.art in ("entfernen", "kopie_entfernen", "kopf_entfernen"):
                    await self._rufen("remove_item", liste, {"item": [a.uid]})
                elif (
                    a.art == "kopf_oeffnen"
                ):  # abgehakte Überschrift: wieder öffnen, die Gruppe ist noch da
                    await self._rufen(
                        "update_item", liste, {"item": a.uid, "status": "needs_action"}
                    )
                elif a.art == "kopf_hinzufuegen" and text in vorhanden:
                    pass
                elif a.art in SCHREIBEN:
                    text = await self._schreiben(liste, a, text)
                    neue = neue or a.art in ("hinzufuegen", "zutat_hoch")
                    if a.art == "zutat_hoch":
                        try:  # Zutat abhaken, damit sie nicht doppelt dasteht
                            await self._rufen(
                                "update_item",
                                zliste,
                                {"item": a.uid, "status": "completed"},
                            )
                        except HomeAssistantError as exc:
                            z_neu[a.wunsch_uid]["abhaken_offen"] = True
                            fehler.append(f"Zutat abhaken {a.alt}: {exc}")
                elif a.art in ("zutat_abhaken", "zutat_zurueck"):
                    status = "completed" if a.art == "zutat_abhaken" else "needs_action"
                    await self._rufen(
                        "update_item", zliste, {"item": a.uid, "status": status}
                    )
                if a.art in ("hinzufuegen", "aendern"):
                    neu[a.wunsch_uid]["geschrieben"] = text
                elif a.art == "ergaenzen" and a.uid in e_neu:
                    e_neu[a.uid]["geschrieben"] = text
                elif a.art == "zutat_hoch":
                    z_neu[a.wunsch_uid]["text"] = text
                if self._schreib_pause.pop(a.text, None):
                    _LOGGER.info("Wunschliste: wieder geschrieben: %s", text)
                _LOGGER.info("Wunschliste: %s %s", a.art, text or a.alt)
            except HomeAssistantError as exc:
                fehler.append(f"{a.art} {a.text or a.alt}: {exc}")
                if a.art in SCHREIBEN and not (pause and pause["bis"] > jetzt):
                    kette, _art = logik.schreibfehler(exc)
                    n = (pause or {}).get("n", 0) + 1
                    self._schreib_pause[a.text] = {
                        "n": n,
                        "grund": str(exc)[:120],
                        "bis": jetzt
                        + min(SCHREIB_PAUSE_SEKUNDEN * 2 ** (n - 1), SCHREIB_PAUSE_MAX),
                    }
                    (_LOGGER.warning if n == 1 else _LOGGER.debug)(
                        "Wunschliste: %s „%s“ gescheitert, nächster Versuch in %d Minuten. Ursache: %s",
                        a.art,
                        a.text,
                        (self._schreib_pause[a.text]["bis"] - jetzt) // 60,
                        kette,
                    )
                elif a.art not in SCHREIBEN:
                    _LOGGER.warning(
                        "Wunschliste: %s %s: %s",
                        a.art,
                        a.alt,
                        logik.schreibfehler(exc)[0],
                    )
                if (
                    a.art == "ergaenzen"
                ):  # Text blieb, wie er war: beim nächsten Lauf von dort aus weiter
                    if a.uid in e_neu:
                        e_neu[a.uid]["geschrieben"] = a.alt
                elif (
                    a.art == "zutat_hoch"
                ):  # nicht angelegt: beim nächsten Lauf erneut versuchen
                    z_neu.pop(a.wunsch_uid, None)
                elif a.art == "zutat_abhaken":
                    z_neu[a.wunsch_uid]["abhaken_offen"] = True
                elif a.art == "hinzufuegen":
                    neu[a.wunsch_uid].update(uid=None, geschrieben=None, angebote=[])
                elif a.art == "aendern":
                    neu[a.wunsch_uid].update(geschrieben=a.alt)
                elif (
                    a.art == "entfernen"
                ):  # Eintrag blieb stehen: weiter als unserer merken, nächstes Mal entfernen
                    neu[a.wunsch_uid] = {
                        **neu.get(a.wunsch_uid, {}),
                        "uid": a.uid,
                        "geschrieben": a.alt,
                        "angebote": [],
                    }
                elif a.art == "kopie_entfernen" and a.wunsch_uid in z_neu:
                    z_neu[a.wunsch_uid].pop("zurueck", None)
        return fehler, neue

    async def _schreiben(self, liste, a, text):
        """Eintrag anlegen oder umbenennen; liefert den geschriebenen Text.
        Abgelaufene Cookidoo-Anmeldung: erneuern und einmal wiederholen. Text abgelehnt (HTTP 4xx, z. B. zu lang oder
        Sonderzeichen): einmal die einfache Fassung schreiben und für diesen Text merken.
        """

        async def rufen(t):
            if a.art in UMBENENNEN:
                await self._rufen("update_item", liste, {"item": a.uid, "rename": t})
            else:
                await self._rufen("add_item", liste, {"item": t})

        try:
            await rufen(text)
            return text
        except HomeAssistantError as exc:
            kette, art = logik.schreibfehler(exc)
            if art == "anmeldung" and await cookidoo_quelle.anmeldung_erneuern(
                self.hass
            ):
                await rufen(text)
                return text
            einfach = logik.einfacher_text(
                text,
                eigen=a.art
                in ("hinzufuegen", "aendern", "kopf_aendern", "kopf_hinzufuegen"),
            )
            if art != "abgelehnt" or not einfach or einfach == text:
                raise
            _LOGGER.warning(
                "Wunschliste: „%s“ abgelehnt (%s); schreibe stattdessen „%s“",
                text,
                kette,
                einfach,
            )
            if not (a.art in UMBENENNEN and einfach == a.alt):
                await rufen(einfach)
            self._ersatz[a.text] = einfach
            return einfach

    async def _rezeptvorschlaege(self, einst, heute, raw):
        """Rezepte der gewählten Cookidoo-Listen nach den Angeboten bewerten (Zusatz: Fehler halten nichts auf).
        Die Rezepte selbst lädt eine Hintergrundaufgabe (beim ersten Mal einige Minuten); bis dahin und bei Fehlern
        gelten die gespeicherten.
        """
        auswahl = list(einst.get(CONF_REZEPTLISTEN) or [])
        if not auswahl:
            return {}
        zwischenspeicher = await self.store_rezepte.async_load() or {}
        cookidoo = cookidoo_quelle.client(self.hass)
        laedt = False
        if cookidoo is None:
            self._rezept_fehler = (
                "Cookidoo-Integration nicht eingerichtet oder nicht geladen"
            )
        elif not cookidoo_quelle.ist_frisch(zwischenspeicher, auswahl):
            if self._rezept_aufgabe is None or self._rezept_aufgabe.done():
                self._rezept_aufgabe = self.hass.async_create_background_task(
                    self._rezepte_laden(cookidoo, auswahl, zwischenspeicher),
                    f"{DOMAIN}_rezepte",
                )
            laedt = True
        liste = cookidoo_quelle.aus_zwischenspeicher(zwischenspeicher)
        vorrat = rezepte.vorrat_lesen(einst.get(CONF_VORRAT, DEFAULT_VORRAT))
        preise = self._preise  # im Abgleich eben geholt
        vorschlaege = await self._rechnen_lassen(
            "rezepte",
            {
                "liste": liste,
                "raw": raw,
                "heute": heute,
                "vorrat": vorrat,
                "preise": preise,
            },
        )
        return {
            "rezepte": vorschlaege,
            "rezepte_gesamt": len(liste),
            "rezepte_fehler": self._rezept_fehler,
            "rezepte_laden": laedt,
        }

    async def _rezepte_laden(self, cookidoo, auswahl, zwischenspeicher):
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        try:
            _, neu = await cookidoo_quelle.rezepte_laden(
                cookidoo,
                auswahl,
                zwischenspeicher,
                session=async_get_clientsession(self.hass),
            )
            await self.store_rezepte.async_save(neu)
            self._rezept_fehler = None
        except Exception as exc:  # noqa: BLE001 - Cookidoo nicht erreichbar: gespeicherte Rezepte bleiben
            self._rezept_fehler = f"Cookidoo: {exc}"
            _LOGGER.warning("Rezeptvorschläge: %s", self._rezept_fehler)
            # nicht sofort wieder versuchen, aber nach etwa einer Stunde; gespeicherte Rezepte bleiben
            nochmal = time.time() - (cookidoo_quelle.NEU_LADEN_STUNDEN - 1) * 3600
            await self.store_rezepte.async_save(
                dict(zwischenspeicher, auswahl=sorted(auswahl), zeit=nochmal)
            )
        await self.async_request_refresh()

    async def rig_pruefen(self, _jetzt=None):
        """Steckdose des Rigs nach dem Stand des Pi schalten (alle RIG_TAKT_SEKUNDEN)."""
        einst = self.einst
        steckdose = einst.get(CONF_RIG_STECKDOSE)
        if not steckdose:
            return
        zustand = self.hass.states.get(steckdose)
        if zustand is None or zustand.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            # Steckdose (noch) nicht verfügbar, z. B. beim Start: nichts schalten und nichts vergessen - sonst gälte sie
            # als „aus“, und die Steckdose, die wir eingeschaltet haben, würde nach dem Herunterfahren nicht ausgeschaltet
            self.rig = dict(
                self.rig,
                steckdose="nicht verfügbar",
                stand=dt_util.now().isoformat(timespec="seconds"),
            )
            self.async_update_listeners()
            return
        gemerkt = await self.store_rig.async_load() or {}
        try:
            roh = await csv_holen(
                self.hass, einst[CONF_URL].rsplit("/", 1)[0] + "/rig-strom.json"
            )
            import json

            pi = json.loads(roh.decode("utf-8") or "{}")
        except Exception as exc:  # noqa: BLE001 - Pi nicht erreichbar: nichts schalten
            if self.rig_erreichbar:
                _LOGGER.info("Rig-Stand vom Pi nicht abrufbar: %s", exc)
            self.rig_erreichbar = False
            self.rig = dict(self.rig, fehler=f"Pi nicht erreichbar: {exc}")
            self.async_update_listeners()
            return
        if not self.rig_erreichbar:
            _LOGGER.info("Rig-Stand vom Pi wieder abrufbar")
        self.rig_erreichbar = True
        an = zustand.state == "on"
        aktion, von_uns, text, zyklus = rigsteuerung.entscheiden(
            pi, an, bool(gemerkt.get("von_uns")), time.time(), gemerkt.get("zyklus")
        )
        fehler = None
        if aktion:
            try:
                await self.hass.services.async_call(
                    "switch",
                    "turn_on" if aktion == "an" else "turn_off",
                    {"entity_id": steckdose},
                    blocking=True,
                )
                _LOGGER.info("Rig: %s", text)
            except (
                HomeAssistantError
            ) as exc:  # nicht geschaltet: beim nächsten Takt noch einmal von vorn
                fehler, von_uns, zyklus = (
                    f"Steckdose nicht geschaltet: {exc}",
                    bool(gemerkt.get("von_uns")),
                    gemerkt.get("zyklus"),
                )
        if von_uns != bool(gemerkt.get("von_uns")) or (zyklus or {}) != (
            gemerkt.get("zyklus") or {}
        ):
            await self.store_rig.async_save(
                {"von_uns": von_uns, "zyklus": zyklus, "zeit": time.time()}
            )
        self.rig = {
            "phase": rigsteuerung.PHASEN.get(pi.get("phase"), pi.get("phase") or "aus"),
            "text": text,
            "bedarf": bool(pi.get("bedarf")),
            "heruntergefahren": pi.get("heruntergefahren"),
            "steckdose": "an"
            if (aktion == "an" or (an and aktion != "aus"))
            else "aus",
            "von_uns_eingeschaltet": von_uns,
            "fehler": fehler,
            "stand": dt_util.now().isoformat(timespec="seconds"),
        }
        self.async_update_listeners()
