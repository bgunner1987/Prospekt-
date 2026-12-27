"""Abgleich der Listen mit der Angebotstabelle vom Pi, regelmäßig und kurz nach jeder Änderung an einer Liste.

Wünsche kommen als „W: …“ auf die Einkaufsliste, normale Einträge werden mit Angeboten ergänzt.

Abteilungsnummern („11. Badeschaum“): Wörterbuch und Suchbegriffe vom Rig; was dort unbekannt ist, ordnet die gewählte
KI-Aufgabe von Home Assistant (ai_task, z. B. Google Gemini) einmal zu, noch im selben Abgleich. Ändert jemand die
Nummer von Hand, gilt die künftig für diesen Eintrag. Beides steht dauerhaft in .storage/…abteilungen.

Start: Beim Einrichten wird nur die Angebotstabelle geprüft (sonst ConfigEntryNotReady); der erste Abgleich läuft erst,
wenn Home Assistant gestartet ist. Sind die To-do-Listen dann noch nicht geladen (Cookidoo meldet sich erst nach dem
Anmelden), wartet der Abgleich still bis zu LISTEN_WARTEN_SEKUNDEN; erscheint die Liste, gleicht er sofort ab.

Schreiben: Lehnt die Liste einen Text ab (Cookidoo: HTTP 4xx), wird einmal eine einfache Fassung geschrieben und für
diesen Text gemerkt (.storage/…texte). Andere Fehler pausieren diesen Eintrag (15 Minuten, dann länger), statt ihn
bei jedem Abgleich erneut zu versuchen; der Grund steht einmal im Protokoll.

Rechnen: Abgleich und Rezeptvorschläge rechnen in einem eigenen Prozess (rechner.py), nicht im Prozess von Home
Assistant.
"""

import asyncio
from collections.abc import Collection, Iterable
import csv
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import json
import logging
import time
from typing import Any, override

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
    UpdateFailedUnreachable,
)
from homeassistant.util import dt as dt_util

from . import angebotsdatei, cookidoo_quelle, logik, rezepte, rigsteuerung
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
from .rechner import Rechner
from .wunschliste import Aktion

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
# schreiben Text
SCHREIBEN = (
    "aendern",
    "ergaenzen",
    "hinzufuegen",
    "zutat_hoch",
    "kopf_aendern",
    "kopf_hinzufuegen",
)
# schreiben über update_item (rename), die übrigen über add_item
UMBENENNEN = ("aendern", "ergaenzen", "kopf_aendern")
# so viele abgelehnte Texte samt Ersatzfassung bleiben gespeichert
ERSATZ_MERKEN = 300
# Angebotsdatenbank des Pi höchstens so oft holen (Sekunden); nach einem Fehler nach der zweiten Zeit erneut
VERLAUF_TAKT = 6 * 3600
VERLAUF_NOCHMAL = 1800
# eingestellte Entitäten, deren Fehlen als Reparaturhinweis erscheint (Schlüssel der Übersetzung: <Feld>_fehlt)
EINGESTELLTE = (
    CONF_WISHLIST,
    CONF_SHOPPING,
    CONF_ZUTATEN,
    CONF_KI,
    CONF_RIG_STECKDOSE,
)

type Gedaechtnis = dict[str, dict[str, Any]]
type Eintraege = list[dict[str, Any]]
type WunschConfigEntry = ConfigEntry[WunschKoordinator]


async def csv_holen(hass: HomeAssistant, url: str, zeit: float = 30) -> bytes:
    """Datei vom Pi holen."""
    session = async_get_clientsession(hass)
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=zeit)) as antwort:
        antwort.raise_for_status()
        return await antwort.read()


async def tabelle_holen(hass: HomeAssistant, url: str, zeit: float = 30) -> bytes:
    """Angebotstabelle vom Pi holen.

    Eine ganz leere Datei ist keine Tabelle ohne Angebote (die hätte eine Kopfzeile): ValueError, damit der Abgleich
    dann nicht alle Einträge von der Einkaufsliste räumt.
    """
    raw = await csv_holen(hass, url, zeit)
    if not raw.strip():
        raise angebotsdatei.DateiFehler("Datei ist leer")
    return raw


async def neue_einkaufsliste(hass: HomeAssistant, entry_id: str) -> None:
    """Gedächtnis auf eine andere Einkaufsliste umstellen (der Eintrag ist dabei entladen).

    Es merkt sich die Einträge der alten Liste. Auf der neuen fehlen sie; ohne Umstellen gälten alle Wünsche als
    abgehakt und kämen für die laufenden Angebote nicht mehr auf die Liste.
    """
    wuensche = Store[Gedaechtnis](hass, 1, f"{DOMAIN}.{entry_id}")
    gedaechtnis = await wuensche.async_load() or {}
    for z in gedaechtnis.values():
        z.update(uid=None, geschrieben=None, angebote=[])
    await wuensche.async_save(gedaechtnis)
    for teil in (".einkauf", ".zutaten"):
        await Store[Gedaechtnis](hass, 1, f"{DOMAIN}.{entry_id}{teil}").async_remove()


class ListeNichtVerfuegbar(HomeAssistantError):
    """To-do-Liste gerade nicht verfügbar: nichts geschrieben, der nächste Abgleich holt es nach."""


def _uids_finden(
    gedaechtnis: Gedaechtnis, feld: str, eintraege: Eintraege, vergeben: set[str]
) -> None:
    """Uid gemerkter Einträge ohne uid am gemerkten Text finden; offene Einträge vor abgehakten, jede uid nur einmal."""
    offen_zuerst = sorted(eintraege, key=lambda e: e.get("status") == "completed")
    for z in gedaechtnis.values():
        if not z.get(feld) or z.get("uid"):
            continue
        for e in offen_zuerst:
            if e["summary"] == z[feld] and e["uid"] not in vergeben:
                z["uid"] = e["uid"]
                vergeben.add(e["uid"])
                break


def fehlergrund(exc: BaseException) -> str:
    """Kurzer Grund ohne die Adresse der Tabelle (sie enthält den Zugangsschlüssel)."""
    if isinstance(exc, aiohttp.ClientResponseError):
        return f"HTTP {exc.status}"
    if isinstance(exc, aiohttp.InvalidURL):
        return type(exc).__name__
    return str(exc) or type(exc).__name__


def _jetzt_text() -> str:
    """Zeitpunkt für die Attribute."""
    return dt_util.now().isoformat(timespec="seconds")


@dataclass
class _Lauf:
    """Was beim Ausführen der Aktionen eines Abgleichs zusammenkommt."""

    liste: str
    zliste: str | None
    vorhanden: dict[str, str]  # Text -> uid auf der Einkaufsliste
    gelesen: dict[str, dict[str, Any]]  # uid -> Eintrag, mit dem gerechnet wurde
    neu: Gedaechtnis
    e_neu: Gedaechtnis
    z_neu: Gedaechtnis
    fehler: list[str] = field(default_factory=list)
    angelegt: bool = False  # neue Einträge: deren uid vergibt die Liste


class WunschKoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Holt die Angebotstabelle und hält Einkaufs-, Wunsch- und Zutatenliste auf Stand."""

    config_entry: WunschConfigEntry

    def __init__(self, hass: HomeAssistant, entry: WunschConfigEntry) -> None:
        """Speicher anlegen; gelesen und geschrieben wird erst beim ersten Abgleich."""
        self.entry = entry
        # „intervall“ steht nur noch in Einträgen von vor 0.14.0 und gilt dort weiter
        minuten = int(self.einst.get(CONF_INTERVAL, DEFAULT_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(minutes=minuten),
        )

        def speicher(teil: str) -> Store[dict[str, Any]]:
            return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}{teil}")

        self.store = speicher("")  # Wünsche
        self.store_einkauf = speicher(".einkauf")  # ergänzte normale Einträge
        self.store_zutaten = speicher(".zutaten")  # hochgeholte Rezeptzutaten
        self.store_rezepte = speicher(".rezepte")  # Rezeptdetails aus Cookidoo
        self.store_rig = speicher(".rig")  # Steckdose von uns eingeschaltet?
        self.store_abteilungen = speicher(".abteilungen")  # von Hand / per KI
        self.store_texte = speicher(".texte")  # abgelehnter Text -> Ersatzfassung
        self.store_maerkte = speicher(".maerkte")

        self.rechner = Rechner(hass, entry.entry_id)
        # Laden der Rezepte im Hintergrund (Merkliste: einige hundert Rezepte)
        self._rezept_aufgabe: asyncio.Task[None] | None = None
        self._rezept_fehler: str | None = None
        # Rezept-ID der Auswahl (select.py) für den Knopf „Rezept auf die Einkaufsliste“
        self.gewaehltes_rezept: str | None = None
        # preisliste.csv vom Pi (Richtpreise für Gesamtkosten); bleibt bei Abruffehlern
        self._preise: dict[str, dict[str, Any]] = {}
        self._verlauf_zeit = 0.0
        self.rig: dict[str, Any] = {}  # letzter Stand für den Sensor „Rig“
        self.rig_erreichbar = True
        # Eintrag -> Zeit, ab der die KI wieder gefragt wird (nach Fehlern)
        self._ki_pause: dict[str, float] = {}
        self._ki_stand: dict[str, Any] = {}  # letzte KI-Anfrage für den Sensor
        # abgelehnter Text -> Ersatzfassung; aus dem Speicher ab dem ersten Abgleich
        self._ersatz: dict[str, str] = {}
        self._ersatz_geladen = False
        # Text -> {'n', 'bis', 'grund'} nach gescheitertem Schreiben
        self._schreib_pause: dict[str, dict[str, Any]] = {}
        # seit wann eine To-do-Liste fehlt (Start: Cookidoo noch nicht angemeldet)
        self._wartet_seit: float | None = None
        self._fehlt_seit: dict[str, float] = {}  # Feld -> seit wann die Entität fehlt
        # Einkauf nach Märkten (0.13.0): aus = abgewählte Märkte (Schalter), angewandt = die, mit denen die Liste
        # gerade sortiert ist (erst 2 Minuten nach dem letzten Umschalten), woche = Angebotswoche der Tabelle (neue
        # Prospekte ausgewertet: alle Märkte wieder an)
        self.maerkte: dict[str, Any] = {
            "aus": [],
            "angewandt": [],
            "woche": None,
            "zurueckgesetzt": None,
        }
        self._markt_timer: CALLBACK_TYPE | None = None
        self.markt_wartet_bis: datetime | None = None
        # entladen: dieser Koordinator schreibt nichts mehr (nach dem Neuladen gibt es einen neuen)
        self._beendet = False
        self._schreibt: asyncio.Task[None] | None = None

    async def beenden(self) -> None:
        """Eintrag wird entladen: begonnenes Schreiben samt Merken abwarten, danach nichts mehr schreiben."""
        self._beendet = True
        if self._schreibt:
            await asyncio.wait([self._schreibt])

    @property
    def einst(self) -> dict[str, Any]:
        """Einstellungen aus Einrichtung und Optionen."""
        einst = {**self.entry.data, **self.entry.options}
        if einst.get(CONF_PREFIX) == ALTER_PREFIX:
            # gewünscht: „W: “ statt „Wunsch: “; Einträge werden umbenannt
            einst[CONF_PREFIX] = DEFAULT_PREFIX
        return einst

    def _neben_tabelle(self, datei: str) -> str:
        """Adresse einer Datei, die der Pi neben der Angebotstabelle bereitstellt."""
        return f"{self.einst[CONF_URL].rsplit('/', 1)[0]}/{datei}"

    # ------------------------------------------------------------ Einkauf nach Märkten

    @property
    def nach_maerkten(self) -> bool:
        """Ist der Einkauf nach Märkten eingeschaltet?"""
        return bool(self.einst.get(CONF_NACH_MAERKTEN, DEFAULT_NACH_MAERKTEN))

    async def maerkte_laden(self) -> None:
        """Gewählte Märkte aus dem Speicher holen."""
        gespeichert = await self.store_maerkte.async_load() or {}
        self.maerkte.update({k: v for k, v in gespeichert.items() if k in self.maerkte})
        if self.maerkte["aus"] != self.maerkte["angewandt"]:
            # Neustart während der Wartezeit: gleich übernehmen
            self.maerkte["angewandt"] = list(self.maerkte["aus"])
            await self.store_maerkte.async_save(self.maerkte)

    def markt_an(self, markt: str) -> bool:
        """Will man diesen Markt anfahren?"""
        return markt not in self.maerkte["aus"]

    async def markt_setzen(self, markt: str, an: bool) -> None:
        """Schalter umgelegt: merken und die Liste erst 2 Minuten nach dem letzten Umschalten neu sortieren."""
        aus = set(self.maerkte["aus"])
        (aus.discard if an else aus.add)(markt)
        self.maerkte["aus"] = [k for k, _, _ in logik.MAERKTE if k in aus]
        await self.store_maerkte.async_save(self.maerkte)
        self.markt_abbrechen()
        self._markt_timer = async_call_later(
            self.hass, MARKT_WARTEN_SEKUNDEN, self._maerkte_uebernehmen
        )
        self.markt_wartet_bis = dt_util.now() + timedelta(seconds=MARKT_WARTEN_SEKUNDEN)
        self.async_update_listeners()

    async def _maerkte_uebernehmen(self, _jetzt: datetime) -> None:
        """Wartezeit vorbei: Liste nach den jetzt gewählten Märkten sortieren."""
        self._markt_timer = None
        self.markt_wartet_bis = None
        self.maerkte["angewandt"] = list(self.maerkte["aus"])
        await self.store_maerkte.async_save(self.maerkte)
        _LOGGER.info(
            "Einkauf nach Märkten: %s",
            ", ".join(self.markt_namen(self.maerkte["angewandt"])) or "keiner",
        )
        await self.async_request_refresh()

    def markt_namen(self, aus: Collection[str]) -> list[str]:
        """Namen der Märkte, die nicht abgewählt sind."""
        return [logik.MARKT_NAME[k] for k, _, _ in logik.MAERKTE if k not in aus]

    @callback
    def markt_abbrechen(self) -> None:
        """Wartezeit nach dem Umschalten abbrechen."""
        if self._markt_timer:
            self._markt_timer()
            self._markt_timer = None

    async def _woche_uebernehmen(
        self, woche: list[int] | None, neue_woche: bool
    ) -> None:
        """Angebotswoche der Tabelle merken; neue Prospekte ausgewertet: wieder alle Märkte."""
        bisher = self.maerkte["woche"]
        if not woche or (bisher and list(woche) <= list(bisher)):
            return
        if neue_woche:  # wer wählt, wählt für die neue Woche
            self.markt_abbrechen()
            self.markt_wartet_bis = None
            self.maerkte.update(aus=[], angewandt=[], zurueckgesetzt=_jetzt_text())
            _LOGGER.info(
                "Einkauf nach Märkten: neue Angebotswoche %d-KW%02d, alle Märkte wieder an",
                *woche,
            )
        self.maerkte["woche"] = list(woche)
        await self.store_maerkte.async_save(self.maerkte)

    # ------------------------------------------------------------ Tabelle und Listen lesen

    async def tabelle_pruefen(self) -> None:
        """Vor dem Einrichten: Angebotstabelle erreichbar und lesbar?

        Sonst ConfigEntryNotReady (Home Assistant versucht es später erneut). Der eigentliche Abgleich läuft erst nach
        dem Start (__init__.py).
        """
        try:
            raw = await tabelle_holen(self.hass, self.einst[CONF_URL], zeit=10)
            await self.hass.async_add_executor_job(angebotsdatei.aus_bytes, raw)
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="tabelle_nicht_erreichbar",
                translation_placeholders={"fehler": fehlergrund(exc)},
            ) from exc
        except (ValueError, csv.Error) as exc:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="tabelle_unlesbar",
                translation_placeholders={"fehler": str(exc)},
            ) from exc

    def _nicht_bereit(self, listen: Iterable[str]) -> list[str]:
        """To-do-Listen, die (noch) nicht geladen sind: beim Start, oder wenn die Cookidoo-Anmeldung hakt."""
        return [
            liste
            for liste in listen
            if (zustand := self.hass.states.get(liste)) is None
            # „unbekannt“: Liste da, ihre Einträge aber noch nicht (sie sähe leer aus)
            or zustand.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        ]

    def _muss_bereit_sein(self, liste: str) -> None:
        """Nicht verfügbare Listen nicht lesen und nicht schreiben."""
        if self._nicht_bereit([liste]):
            raise ListeNichtVerfuegbar(
                translation_domain=DOMAIN,
                translation_key="liste_nicht_verfuegbar",
                translation_placeholders={"listen": liste},
            )

    def _fehlende_melden(self) -> None:
        """Eingestellte Entitäten, die es nicht mehr gibt, als Reparaturhinweis zeigen (und wieder wegnehmen).

        Erst nach LISTEN_WARTEN_SEKUNDEN: Beim Start erscheinen manche später. Nur vorübergehend nicht verfügbare
        stehen noch im Entitätsverzeichnis und zählen nicht.
        """
        einst, jetzt = self.einst, time.time()
        verzeichnis = er.async_get(self.hass)
        for feld in EINGESTELLTE:
            entitaet = einst.get(feld)
            problem = f"{feld}_fehlt_{self.entry.entry_id}"
            if (
                not entitaet
                or self.hass.states.get(entitaet) is not None
                or verzeichnis.async_get(entitaet) is not None
            ):
                self._fehlt_seit.pop(feld, None)
                ir.async_delete_issue(self.hass, DOMAIN, problem)
            elif (
                jetzt - self._fehlt_seit.setdefault(feld, jetzt)
                >= LISTEN_WARTEN_SEKUNDEN
            ):
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    problem,
                    config_entry_id=self.entry.entry_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR
                    if feld in (CONF_WISHLIST, CONF_SHOPPING)
                    else ir.IssueSeverity.WARNING,
                    translation_key=f"{feld}_fehlt",
                    translation_placeholders={"entitaet": entitaet},
                )

    async def _eintraege(
        self, liste: str, status: Iterable[str] = ("needs_action",)
    ) -> Eintraege:
        """Einträge einer To-do-Liste mit diesem Status."""
        self._muss_bereit_sein(liste)
        antwort: Any = await self.hass.services.async_call(
            "todo",
            "get_items",
            {"entity_id": liste, "status": list(status)},
            blocking=True,
            return_response=True,
        )
        return list((antwort or {}).get(liste, {}).get("items", []))

    async def _rufen(self, dienst: str, liste: str, daten: dict[str, Any]) -> None:
        """Eine To-do-Liste ändern.

        Nicht verfügbare Entitäten überspringt Home Assistant ohne Fehler; das darf nicht als geschrieben gelten.
        """
        self._muss_bereit_sein(liste)
        await self.hass.services.async_call(
            "todo", dienst, {"entity_id": liste, **daten}, blocking=True
        )

    async def _zusatzdateien_holen(self) -> None:
        """Preisliste und Angebotsdatenbank vom Pi holen; ohne sie fehlen nur Sternchen und Gesamtkosten."""
        try:
            # neben der Angebotstabelle (Angebotsfinder ab 0.9.15)
            roh = await csv_holen(self.hass, self._neben_tabelle("preisliste.csv"))
            self._preise = await self.hass.async_add_executor_job(
                rezepte.preisliste_lesen, roh
            )
        except Exception as exc:  # noqa: BLE001 - Zusatz: hält den Abgleich nicht auf
            _LOGGER.debug("Preisliste nicht abrufbar: %s", fehlergrund(exc))
        if time.time() - self._verlauf_zeit <= VERLAUF_TAKT:
            return
        try:
            roh = await csv_holen(self.hass, self._neben_tabelle("angebote.csv"))
            await self.rechner.verlauf_setzen(roh)
            self._verlauf_zeit = time.time()
        except Exception as exc:  # noqa: BLE001 - Zusatz: hält den Abgleich nicht auf
            _LOGGER.debug("Angebotsdatenbank nicht abrufbar: %s", fehlergrund(exc))
            self._verlauf_zeit = time.time() - VERLAUF_TAKT + VERLAUF_NOCHMAL

    # ------------------------------------------------------------ Abgleich

    async def _ki_einordnen(
        self, ki: str, sortierung: logik.Sortierung
    ) -> dict[str, dict[str, str]]:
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
                antwort: Any = await self.hass.services.async_call(
                    "ai_task",
                    "generate_data",
                    {
                        **logik.ki_anfrage(texte, sortierung.reihenfolge),
                        "entity_id": ki,
                    },
                    blocking=True,
                    return_response=True,
                )
        except Exception as exc:  # noqa: BLE001 - nicht erreichbar, Kontingent, falsche Antwort: später noch einmal
            for k, _ in offen:
                self._ki_pause[k] = jetzt + KI_PAUSE_SEKUNDEN
            self._ki_stand = {
                "fehler": f"{type(exc).__name__}: {exc}",
                "zeit": _jetzt_text(),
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
        zuletzt = {t: ergebnis.get(t) for t in texte}
        self._ki_stand = {"fehler": None, "zeit": _jetzt_text(), "zuletzt": zuletzt}
        _LOGGER.info("Abteilungen per KI: %s", zuletzt)
        return neu

    @override
    async def _async_update_data(self) -> dict[str, Any]:
        """Einmal abgleichen: lesen, rechnen, schreiben, merken."""
        einst = self.einst
        liste, wliste = einst[CONF_SHOPPING], einst[CONF_WISHLIST]
        self._fehlende_melden()
        if fehlt := self._nicht_bereit([wliste, liste]):
            jetzt = time.time()
            self._wartet_seit = self._wartet_seit or jetzt
            if jetzt - self._wartet_seit < LISTEN_WARTEN_SEKUNDEN:
                # Start: Listen kommen gleich, dann sofort abgleichen
                _LOGGER.debug("Abgleich wartet auf %s", ", ".join(fehlt))
                return {**(self.data_or_none or {}), "wartet_auf": fehlt}
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN,
                translation_key="liste_nicht_verfuegbar",
                translation_placeholders={"listen": ", ".join(fehlt)},
            )
        self._wartet_seit = None
        zliste: str | None = einst.get(CONF_ZUTATEN) or None
        if zliste and self._nicht_bereit([zliste]):
            _LOGGER.debug("Zutatenliste %s noch nicht geladen", zliste)
            zliste = None
        # Ohne Tabelle wird nichts entfernt: die Einkaufsliste bleibt, wie sie ist
        try:
            raw = await tabelle_holen(self.hass, einst[CONF_URL])
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN,
                translation_key="tabelle_nicht_erreichbar",
                translation_placeholders={"fehler": fehlergrund(exc)},
            ) from exc
        except ValueError as exc:
            raise self._tabelle_unlesbar(exc) from exc
        try:
            wuensche = await self._eintraege(wliste)
            einkauf_alle = await self._eintraege(liste, ("needs_action", "completed"))
        except HomeAssistantError as exc:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="liste_nicht_lesbar",
                translation_placeholders={"fehler": str(exc)},
            ) from exc
        einkauf = [e for e in einkauf_alle if e.get("status") == "needs_action"]
        zutaten = None
        if zliste:
            try:
                zutaten = await self._eintraege(zliste, ("needs_action", "completed"))
            except (
                HomeAssistantError
            ) as exc:  # Zutatenliste ist Zusatz: Rest läuft weiter
                _LOGGER.warning("Zutatenliste %s nicht lesbar: %s", zliste, exc)
        await self._zusatzdateien_holen()
        if not self._ersatz_geladen:
            texte = await self.store_texte.async_load() or {}
            self._ersatz = dict(texte.get("ersatz") or {})
            self._ersatz_geladen = True
        zuordnungen = await self.store_abteilungen.async_load() or {}
        heute = dt_util.now().date()
        gedaechtnis = await self.store.async_load() or {}
        gedaechtnis_zutaten = await self.store_zutaten.async_load() or {}
        # neue Einträge, die nach dem Schreiben nicht zu lesen waren: jetzt zuordnen, bevor sich ihr Text ändert
        vergeben = {
            z["uid"]
            for z in (*gedaechtnis.values(), *gedaechtnis_zutaten.values())
            if z.get("uid")
        }
        _uids_finden(gedaechtnis, "geschrieben", einkauf_alle, vergeben)
        _uids_finden(gedaechtnis_zutaten, "text", einkauf_alle, vergeben)
        auftrag = {
            "raw": raw,
            "wuensche": wuensche,
            "einkauf": einkauf,
            "gedaechtnis": gedaechtnis,
            "gedaechtnis_einkauf": await self.store_einkauf.async_load() or {},
            "einst": einst,
            "heute": heute,
            "zutaten": zutaten,
            "einkauf_alle": einkauf_alle,
            "gedaechtnis_zutaten": gedaechtnis_zutaten,
            "zuordnungen": zuordnungen,
            "maerkte_aus": list(self.maerkte["angewandt"])
            if self.nach_maerkten
            else None,
            "woche_vorher": self.maerkte["woche"],
            "ersatz": dict(self._ersatz),
        }
        try:
            ergebnis = await self.rechner.rechnen("rechnen", auftrag)
            sortierung: logik.Sortierung | None = ergebnis[-1]
            if sortierung and sortierung.offen and einst.get(CONF_KI):
                ki_neu = await self._ki_einordnen(einst[CONF_KI], sortierung)
                if ki_neu:
                    # gleich mit den neuen Abteilungen rechnen: „Badeschaum“ wird direkt zu „11. Badeschaum“
                    auftrag["zuordnungen"] = {**sortierung.zuordnungen, **ki_neu}
                    ergebnis = await self.rechner.rechnen("rechnen", auftrag)
                    sortierung = ergebnis[-1]
        except (ValueError, csv.Error) as exc:
            # z. B. falsche Adresse liefert HTML
            raise self._tabelle_unlesbar(exc) from exc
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
        await self._woche_uebernehmen(woche, neue_woche)
        if sortierung:
            if sortierung.zuordnungen != zuordnungen:
                await self.store_abteilungen.async_save(sortierung.zuordnungen)
                zuordnungen = sortierung.zuordnungen
            for k, z in sortierung.gelernt.items():
                _LOGGER.info("Abteilung von Hand: %s -> %s", k, z["abteilung"])
        lauf = _Lauf(
            liste=liste,
            zliste=zliste,
            vorhanden={e["summary"]: e["uid"] for e in einkauf},
            gelesen={e["uid"]: e for e in (*einkauf_alle, *(zutaten or []))},
            neu=neu,
            e_neu=e_neu,
            z_neu=z_neu,
        )
        if self._beendet:  # inzwischen entladen: der neue Koordinator schreibt
            return self.data_or_none or {}
        # eigene Aufgabe: Wird der Abgleich beim Entladen abgebrochen, bleibt sonst Geschriebenes ungemerkt
        self._schreibt = self.hass.async_create_task(
            self._schreiben_und_merken(aktionen, lauf), f"{DOMAIN} Listen schreiben"
        )
        await asyncio.shield(self._schreibt)
        rezept_daten = await self._rezeptvorschlaege(einst, heute, raw)
        quellen = [z.get("quelle") for z in zuordnungen.values()]
        if neue_woche:
            # Schalter wieder an (vor dem Ergebnis, das kommt gleich)
            self.async_update_listeners()
        return {
            "angebote": n_alle,
            "aktuell": n_aktuell,
            "wuensche": uebersicht,
            "einkaufsliste": e_uebersicht,
            "zutaten": z_uebersicht,
            "abteilungen": {
                "von_hand": quellen.count("hand"),
                "per_ki": quellen.count("ki"),
                "ohne_abteilung": sorted(sortierung.offen.values())
                if sortierung
                else [],
                "ki": einst.get(CONF_KI),
                **self._ki_stand,
            },
            **rezept_daten,
            "fehler": lauf.fehler,
            "ersatzfassungen": len(self._ersatz),
            "stand": _jetzt_text(),
        }

    @staticmethod
    def _tabelle_unlesbar(exc: Exception) -> UpdateFailed:
        """Fehler für eine Tabelle, die sich nicht lesen lässt."""
        return UpdateFailed(
            translation_domain=DOMAIN,
            translation_key="tabelle_unlesbar",
            translation_placeholders={"fehler": str(exc)},
        )

    # ------------------------------------------------------------ Listen schreiben

    async def _schreiben_und_merken(
        self, aktionen: Iterable[Aktion], lauf: _Lauf
    ) -> None:
        """Listen schreiben und das Gedächtnis dazu speichern, immer beides."""
        await self._ausfuehren(aktionen, lauf)
        await self.store.async_save(lauf.neu)
        await self.store_einkauf.async_save(lauf.e_neu)
        await self.store_zutaten.async_save(lauf.z_neu)

    async def _inzwischen_geaendert(self, a: Aktion, lauf: _Lauf) -> bool:
        """Hat jemand den Eintrag seit dem Lesen geändert, abgehakt oder gelöscht?

        Das Rechnen dazwischen dauert auf dem Pi bis zu einer Minute.
        """
        liste = lauf.zliste if a.art.startswith("zutat_") else lauf.liste
        if not a.uid or not liste:
            return False
        vorher = lauf.gelesen.get(a.uid, {})
        for e in await self._eintraege(liste, ("needs_action", "completed")):
            if e["uid"] == a.uid:
                return any(e.get(k) != vorher.get(k) for k in ("summary", "status"))
        return True

    async def _ausfuehren(self, aktionen: Iterable[Aktion], lauf: _Lauf) -> None:
        """Aktionen auf den Listen ausführen; das Gedächtnis an das tatsächlich Geschriebene anpassen."""
        ersatz_vorher = dict(self._ersatz)
        jetzt = time.time()
        for a in sorted(aktionen, key=lambda x: REIHENFOLGE.index(x.art)):
            pause = (
                self._schreib_pause.get(a.text)
                if a.text and a.art in SCHREIBEN
                else None
            )
            if pause and pause["bis"] > jetzt:
                # kürzlich gescheitert: nicht bei jedem Abgleich erneut versuchen
                bis = dt_util.as_local(dt_util.utc_from_timestamp(pause["bis"]))
                lauf.fehler.append(
                    f"{a.art} {a.text}: pausiert bis {bis:%H:%M} ({pause['grund']})"
                )
                self._zuruecknehmen(a, lauf)
                continue
            try:
                if await self._inzwischen_geaendert(a, lauf):
                    # von Hand geändert gilt: der nächste Abgleich rechnet damit
                    self._zuruecknehmen(a, lauf)
                    continue
                text = await self._aktion(
                    a, self._ersatz.get(a.text or "", a.text or ""), lauf
                )
            except ListeNichtVerfuegbar as exc:
                # ohne Pause: sobald die Liste wieder da ist, wird nachgeholt
                lauf.fehler.append(f"{a.art} {a.text or a.alt}: {exc}")
                self._zuruecknehmen(a, lauf)
                continue
            except Exception as exc:  # noqa: BLE001 - was schon geschrieben ist, muss gemerkt werden
                lauf.fehler.append(f"{a.art} {a.text or a.alt}: {exc}")
                self._schreibfehler_merken(a, exc, jetzt)
                self._zuruecknehmen(a, lauf)
                continue
            if a.art in ("hinzufuegen", "aendern"):
                lauf.neu[a.wunsch_uid]["geschrieben"] = text
            elif a.art == "ergaenzen" and a.uid in lauf.e_neu:
                lauf.e_neu[a.uid]["geschrieben"] = text
            elif a.art == "zutat_hoch":
                lauf.z_neu[a.wunsch_uid]["text"] = text
            if a.text and self._schreib_pause.pop(a.text, None):
                _LOGGER.info("Wunschliste: wieder geschrieben: %s", text)
            _LOGGER.info("Wunschliste: %s %s", a.art, text or a.alt)
        if self._ersatz != ersatz_vorher:
            self._ersatz = dict(list(self._ersatz.items())[-ERSATZ_MERKEN:])
            await self.store_texte.async_save({"ersatz": self._ersatz})
        if lauf.angelegt:
            await self._uids_nachtragen(lauf)

    async def _aktion(self, a: Aktion, text: str, lauf: _Lauf) -> str:
        """Eine Aktion ausführen; liefert den Text, der danach auf der Liste steht."""
        if a.art in SCHREIBEN:
            if a.art in UMBENENNEN and text == a.alt:
                return text  # Ersatzfassung steht schon da
            if text in lauf.vorhanden and a.art == "hinzufuegen":
                # schon da: übernehmen statt verdoppeln
                lauf.neu[a.wunsch_uid]["uid"] = lauf.vorhanden[text]
                return text
            if text in lauf.vorhanden and a.art == "kopf_hinzufuegen":
                return text
            text = await self._schreiben(lauf.liste, a, text)
            lauf.angelegt = lauf.angelegt or a.art in ("hinzufuegen", "zutat_hoch")
            if a.art == "zutat_hoch":
                try:  # Zutat abhaken, damit sie nicht doppelt dasteht
                    await self._zutat_setzen(a, lauf, "completed")
                except Exception as exc:  # noqa: BLE001 - die Zutat steht schon auf der Einkaufsliste
                    lauf.z_neu[a.wunsch_uid]["abhaken_offen"] = True
                    lauf.fehler.append(f"Zutat abhaken {a.alt}: {exc}")
        elif a.art in ("entfernen", "kopie_entfernen", "kopf_entfernen"):
            await self._rufen("remove_item", lauf.liste, {"item": [a.uid]})
        elif a.art == "kopf_oeffnen":
            # abgehakte Überschrift: wieder öffnen, die Gruppe ist noch da
            await self._rufen(
                "update_item", lauf.liste, {"item": a.uid, "status": "needs_action"}
            )
        elif a.art == "zutat_abhaken":
            await self._zutat_setzen(a, lauf, "completed")
        else:  # zutat_zurueck
            await self._zutat_setzen(a, lauf, "needs_action")
        return text

    async def _zutat_setzen(self, a: Aktion, lauf: _Lauf, status: str) -> None:
        """Zutat auf der Zutatenliste abhaken oder wieder öffnen."""
        if lauf.zliste:
            await self._rufen(
                "update_item", lauf.zliste, {"item": a.uid, "status": status}
            )

    async def _schreiben(self, liste: str, a: Aktion, text: str) -> str:
        """Eintrag anlegen oder umbenennen; liefert den geschriebenen Text.

        Abgelaufene Cookidoo-Anmeldung: erneuern und einmal wiederholen. Text abgelehnt (HTTP 4xx, z. B. zu lang oder
        Sonderzeichen): einmal die einfache Fassung schreiben und für diesen Text merken.
        """

        async def rufen(t: str) -> None:
            if a.art in UMBENENNEN:
                await self._rufen("update_item", liste, {"item": a.uid, "rename": t})
            else:
                await self._rufen("add_item", liste, {"item": t})

        try:
            await rufen(text)
        except HomeAssistantError as exc:
            kette, art = logik.schreibfehler(exc)
            if art == "anmeldung" and await cookidoo_quelle.anmeldung_erneuern(
                self.hass
            ):
                await rufen(text)
                return text
            einfach = logik.einfacher_text(
                text, eigen=a.art not in ("ergaenzen", "zutat_hoch")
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
            if a.text:
                self._ersatz[a.text] = einfach
            return einfach
        return text

    def _schreibfehler_merken(
        self, a: Aktion, exc: Exception, jetzt: float
    ) -> None:
        """Fehler protokollieren und einen Text, der sich nicht schreiben ließ, eine Weile pausieren."""
        kette, _art = logik.schreibfehler(exc)
        if a.art not in SCHREIBEN or not a.text:
            _LOGGER.warning("Wunschliste: %s %s: %s", a.art, a.alt, kette)
            return
        n = self._schreib_pause.get(a.text, {}).get("n", 0) + 1
        dauer = min(SCHREIB_PAUSE_SEKUNDEN * 2 ** (n - 1), SCHREIB_PAUSE_MAX)
        self._schreib_pause[a.text] = {
            "n": n,
            "grund": str(exc)[:120],
            "bis": jetzt + dauer,
        }
        _LOGGER.log(
            logging.WARNING if n == 1 else logging.DEBUG,
            "Wunschliste: %s „%s“ gescheitert, nächster Versuch in %d Minuten. Ursache: %s",
            a.art,
            a.text,
            dauer // 60,
            kette,
        )

    @staticmethod
    def _zuruecknehmen(a: Aktion, lauf: _Lauf) -> None:
        """Aktion ging nicht: Gedächtnis so lassen, dass der nächste Lauf von dort aus weitermacht."""
        if a.art == "ergaenzen":  # Text blieb, wie er war
            if a.uid in lauf.e_neu:
                lauf.e_neu[a.uid]["geschrieben"] = a.alt
        elif a.art == "zutat_hoch":  # nicht angelegt: beim nächsten Lauf erneut
            lauf.z_neu.pop(a.wunsch_uid, None)
        elif a.art == "zutat_abhaken":
            lauf.z_neu[a.wunsch_uid]["abhaken_offen"] = True
        elif a.art == "hinzufuegen":
            lauf.neu[a.wunsch_uid].update(uid=None, geschrieben=None, angebote=[])
        elif a.art == "aendern":
            lauf.neu[a.wunsch_uid].update(geschrieben=a.alt)
        elif a.art == "entfernen":
            # Eintrag blieb stehen: weiter als unserer merken, nächstes Mal entfernen
            lauf.neu[a.wunsch_uid] = {
                **lauf.neu.get(a.wunsch_uid, {}),
                "uid": a.uid,
                "geschrieben": a.alt,
                "angebote": [],
            }
        elif a.art == "kopie_entfernen" and a.wunsch_uid in lauf.z_neu:
            lauf.z_neu[a.wunsch_uid].pop("zurueck", None)

    async def _uids_nachtragen(self, lauf: _Lauf) -> None:
        """Uid der neuen Einträge merken (die Liste vergibt sie)."""
        try:
            eintraege = await self._eintraege(lauf.liste)
        except Exception as exc:  # noqa: BLE001 - nicht schlimm: der nächste Abgleich findet sie an ihrem Text
            _LOGGER.debug("Neue Einträge noch nicht lesbar: %s", exc)
            return
        vergeben = {
            z["uid"] for z in (*lauf.neu.values(), *lauf.z_neu.values()) if z.get("uid")
        }
        _uids_finden(lauf.neu, "geschrieben", eintraege, vergeben)
        _uids_finden(lauf.z_neu, "text", eintraege, vergeben)

    # ------------------------------------------------------------ Rezeptvorschläge

    async def _rezeptvorschlaege(
        self, einst: dict[str, Any], heute: date, raw: bytes
    ) -> dict[str, Any]:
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
                # gehört zum Eintrag: endet beim Entladen, sonst schriebe sie nach dem Neuladen die alte Auswahl
                self._rezept_aufgabe = self.entry.async_create_background_task(
                    self.hass,
                    self._rezepte_laden(cookidoo, auswahl, zwischenspeicher),
                    f"{DOMAIN}_rezepte",
                )
            laedt = True
        liste = cookidoo_quelle.aus_zwischenspeicher(zwischenspeicher)
        vorschlaege = await self.rechner.rechnen(
            "rezepte",
            {
                "liste": liste,
                "raw": raw,
                "heute": heute,
                "vorrat": rezepte.vorrat_lesen(einst.get(CONF_VORRAT, DEFAULT_VORRAT)),
                "preise": self._preise,  # im Abgleich eben geholt
            },
        )
        return {
            "rezepte": vorschlaege,
            "rezepte_gesamt": len(liste),
            "rezepte_fehler": self._rezept_fehler,
            "rezepte_laden": laedt,
        }

    async def _rezepte_laden(
        self, cookidoo: Any, auswahl: list[str], zwischenspeicher: dict[str, Any]
    ) -> None:
        """Rezepte aus Cookidoo holen und danach neu abgleichen."""
        try:
            _, neu = await cookidoo_quelle.rezepte_laden(
                cookidoo,
                auswahl,
                zwischenspeicher,
                session=async_get_clientsession(self.hass),
            )
            self._rezept_fehler = None
        except Exception as exc:  # noqa: BLE001 - Cookidoo nicht erreichbar: gespeicherte Rezepte bleiben
            self._rezept_fehler = f"Cookidoo: {exc}"
            _LOGGER.warning("Rezeptvorschläge: %s", self._rezept_fehler)
            # nicht sofort wieder versuchen, aber nach etwa einer Stunde
            nochmal = time.time() - (cookidoo_quelle.NEU_LADEN_STUNDEN - 1) * 3600
            neu = {**zwischenspeicher, "auswahl": sorted(auswahl), "zeit": nochmal}
        await self.store_rezepte.async_save(neu)
        await self.async_request_refresh()

    # ------------------------------------------------------------ Steckdose des Rigs

    async def rig_pruefen(self, _jetzt: datetime | None = None) -> None:
        """Steckdose des Rigs nach dem Stand des Pi schalten (alle RIG_TAKT_SEKUNDEN)."""
        steckdose = self.einst.get(CONF_RIG_STECKDOSE)
        if not steckdose:
            return
        zustand = self.hass.states.get(steckdose)
        if zustand is None or zustand.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            # Steckdose (noch) nicht verfügbar, z. B. beim Start: nichts schalten und nichts vergessen - sonst gälte sie
            # als „aus“, und die Steckdose, die wir eingeschaltet haben, würde nach dem Herunterfahren nicht ausgeschaltet
            self.rig = {
                **self.rig,
                "steckdose": "nicht verfügbar",
                "stand": _jetzt_text(),
            }
            self.async_update_listeners()
            return
        gemerkt = await self.store_rig.async_load() or {}
        try:
            roh = await csv_holen(self.hass, self._neben_tabelle("rig-strom.json"))
            pi = json.loads(roh or b"{}")
            if not isinstance(pi, dict):
                raise ValueError("unerwartete Antwort")  # noqa: TRY301, TRY004 - wie jede andere unlesbare Antwort
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            # Pi nicht erreichbar: nichts schalten
            grund = fehlergrund(exc)
            if self.rig_erreichbar:
                _LOGGER.info("Rig-Stand vom Pi nicht abrufbar: %s", grund)
            self.rig_erreichbar = False
            self.rig = {**self.rig, "fehler": f"Pi nicht erreichbar: {grund}"}
            self.async_update_listeners()
            return
        if not self.rig_erreichbar:
            _LOGGER.info("Rig-Stand vom Pi wieder abrufbar")
        self.rig_erreichbar = True
        an = zustand.state == "on"
        # „versucht“: Einschalten begonnen, Erfolg nie bestätigt (Fehler, Neustart); ist sie an, waren wir das
        versucht = bool(gemerkt.get("versucht"))
        von_uns_vorher = bool(gemerkt.get("von_uns")) or (an and versucht)
        aktion, von_uns, text, zyklus = rigsteuerung.entscheiden(
            pi, an, von_uns_vorher, time.time(), gemerkt.get("zyklus")
        )
        fehler = None
        versucht = aktion == "an"
        if versucht and not gemerkt.get("versucht"):
            gemerkt = {**gemerkt, "versucht": True, "zeit": time.time()}
            await self.store_rig.async_save(gemerkt)
        if aktion:
            try:
                await self.hass.services.async_call(
                    "switch",
                    "turn_on" if aktion == "an" else "turn_off",
                    {"entity_id": steckdose},
                    blocking=True,
                )
                versucht = False
                _LOGGER.info("Rig: %s", text)
            except HomeAssistantError as exc:
                # nicht geschaltet: beim nächsten Takt noch einmal von vorn
                fehler = f"Steckdose nicht geschaltet: {exc}"
                von_uns, zyklus = von_uns_vorher, gemerkt.get("zyklus") or {}
        neu = {
            "von_uns": von_uns,
            "zyklus": zyklus,
            **({"versucht": True} if versucht else {}),
        }
        if neu != {
            "von_uns": bool(gemerkt.get("von_uns")),
            "zyklus": gemerkt.get("zyklus") or {},
            **({"versucht": True} if gemerkt.get("versucht") else {}),
        }:
            await self.store_rig.async_save({**neu, "zeit": time.time()})
        phase = pi.get("phase") or "aus"
        self.rig = {
            "phase": rigsteuerung.PHASEN.get(phase, phase),
            "text": text,
            "bedarf": bool(pi.get("bedarf")),
            "heruntergefahren": pi.get("heruntergefahren"),
            "steckdose": "an" if aktion == "an" or (an and aktion != "aus") else "aus",
            "von_uns_eingeschaltet": von_uns,
            "fehler": fehler,
            "stand": _jetzt_text(),
        }
        self.async_update_listeners()
