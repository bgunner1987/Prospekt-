"""Rezepte aus Cookidoo lesen - über die angemeldete Cookidoo-Integration von Home Assistant (keine zweite Anmeldung).

Gelesen werden die eigenen Listen („Meine Listen“, z. B. „Ideen“) und gespeicherte Sammlungen von Cookidoo, je Rezept
die Zutaten mit Mengen. Rezeptdetails werden zwischengespeichert; Listen und neue Rezepte werden höchstens alle
NEU_LADEN_STUNDEN neu gelesen (Rezepte ändern sich selten, Cookidoo soll nicht bei jedem Abgleich gefragt werden).
"""

import asyncio
import logging
import time
from urllib.parse import quote, urlparse

_LOGGER = logging.getLogger(__name__)
NEU_LADEN_STUNDEN = 6
MERKLISTE = "merkliste"
PAUSE = 0.2  # Sekunden zwischen zwei Rezeptabrufen (beim ersten Laden der Merkliste einige hundert)


def koordinator(hass):
    """Koordinator der geladenen Cookidoo-Integration (hält den angemeldeten Client) oder None."""
    for entry in hass.config_entries.async_entries("cookidoo"):
        k = getattr(entry, "runtime_data", None)
        if getattr(k, "cookidoo", None) is not None:
            return k
    return None


def client(hass):
    """Angemeldeter Cookidoo-Client der Cookidoo-Integration oder None."""
    k = koordinator(hass)
    return k.cookidoo if k is not None else None


async def rezept_einkaufen(hass, rid):
    """Zutaten eines Rezepts auf die Cookidoo-Einkaufsliste setzen (wie „Auf die Einkaufsliste“ in der App)."""
    k = koordinator(hass)
    if k is None:
        raise RuntimeError("Cookidoo-Integration nicht eingerichtet")
    await _rufen(k.cookidoo, "add_ingredient_items_for_recipes", [rid])
    if hasattr(k, "async_request_refresh"):
        await k.async_request_refresh()


async def anmeldung_erneuern(hass):
    """Cookidoo-Anmeldung erneuern (läuft nach einigen Stunden ab; die Cookidoo-Integration merkt es erst bei ihrer
    nächsten Abfrage, bis zu 90 Sekunden später). True, wenn erneuert.
    """
    k = koordinator(hass)
    if k is None:
        return False
    try:
        await k.cookidoo.refresh_token()
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("Cookidoo-Anmeldung nicht erneuert: %s", exc)
        return False
    return True


async def _rufen(cookidoo, methode, *args):
    """Aufruf mit einmaliger Token-Erneuerung (Cookidoo-Anmeldungen laufen nach einigen Stunden ab)."""
    try:
        return await getattr(cookidoo, methode)(*args)
    except Exception as exc:
        if "auth" not in type(exc).__name__.lower():
            raise
        await cookidoo.refresh_token()
        return await getattr(cookidoo, methode)(*args)


class _Rezept:
    def __init__(self, rid, name):
        self.id, self.name = rid, name


async def merkliste(cookidoo, session):
    """Rezepte der Merkliste (Lesezeichen). Die Cookidoo-Bibliothek von Home Assistant kennt sie nicht; abgefragt
    wird dieselbe Adresse wie in der Cookidoo-Web-App (GET /organize/<Sprache>/api/bookmark, Antwort
    {"bookmarks": [{"recipe": {"id", "title"}}]}) mit der Anmeldung der Cookidoo-Integration. Inoffiziell: ändert
    Cookidoo die Adresse, steht der Fehler im Sensor; die eigenen Listen funktionieren weiter.
    """
    loc = cookidoo.localization
    teile = urlparse(str(loc.url))
    url = f"{teile.scheme}://{teile.netloc}/organize/{quote(loc.language, safe='')}/api/bookmark"
    for versuch in (1, 2):
        kopf = {
            "Accept": "application/json",
            "Authorization": f"Bearer {cookidoo.auth_data.access_token}",
        }
        async with session.get(url, headers=kopf) as antwort:
            if antwort.status in (401, 403) and versuch == 1:
                await cookidoo.refresh_token()
                continue
            antwort.raise_for_status()
            daten = await antwort.json(content_type=None)
        break
    out = []
    for eintrag in (daten or {}).get("bookmarks") or []:
        r = (
            eintrag.get("recipe")
            if isinstance(eintrag, dict) and isinstance(eintrag.get("recipe"), dict)
            else eintrag
        )
        rid = (r or {}).get("id") or (r or {}).get("recipeId")
        if isinstance(rid, str) and rid:
            out.append(_Rezept(rid, (r.get("title") or r.get("name") or rid)))
    return out


async def sammlungen(cookidoo, session=None):
    """[(schlüssel, name, rezepte)]: Merkliste (wenn session), eigene Listen und gespeicherte Sammlungen."""
    out = []
    if session is not None:
        try:
            out.append((MERKLISTE, "Merkliste", await merkliste(cookidoo, session)))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Cookidoo-Merkliste nicht lesbar: %s", exc)
    for art, zaehlen, holen in (
        ("eigen", "count_custom_collections", "get_custom_collections"),
        ("cookidoo", "count_managed_collections", "get_managed_collections"),
    ):
        try:
            _, seiten = await _rufen(cookidoo, zaehlen)
            for seite in range(max(1, int(seiten or 0))):
                for s in await _rufen(cookidoo, holen, seite):
                    rezepte = [r for kapitel in s.chapters for r in kapitel.recipes]
                    out.append((f"{art}:{s.id}", s.name, rezepte))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Cookidoo-Sammlungen (%s) nicht lesbar: %s", art, exc)
    return out


def rezept_link(cookidoo, rid):
    """https://cookidoo.de/recipes/recipe/de-DE/r123 aus der Länderadresse der Anmeldung."""
    try:
        basis = str(cookidoo.localization.url)
    except AttributeError:
        return None
    return (
        basis.replace("/foundation/", "/recipes/recipe/").rstrip("/") + f"/{rid}"
        if "/foundation/" in basis
        else None
    )


def ist_frisch(zwischenspeicher, auswahl, jetzt=None):
    z = zwischenspeicher or {}
    return (
        z.get("auswahl") == sorted(auswahl)
        and (jetzt or time.time()) - z.get("zeit", 0) < NEU_LADEN_STUNDEN * 3600
    )


def aus_zwischenspeicher(zwischenspeicher):
    z = zwischenspeicher or {}
    return [
        z["details"][i] for i in z.get("reihenfolge", []) if i in z.get("details", {})
    ]


async def rezepte_laden(
    cookidoo, auswahl, zwischenspeicher, jetzt=None, session=None, pause=PAUSE
):
    """(rezepte, neuer_zwischenspeicher). auswahl: Schlüssel der gewählten Listen. Rezeptdetails aus dem
    Zwischenspeicher, neue werden nachgeladen; Listen neu lesen, wenn die Auswahl sich änderte oder sie älter sind
    als NEU_LADEN_STUNDEN.
    """
    jetzt = jetzt or time.time()
    z = dict(zwischenspeicher or {})
    details = dict(z.get("details") or {})
    if not ist_frisch(z, auswahl, jetzt):
        ids, namen = [], {}
        listen = await sammlungen(cookidoo, session if MERKLISTE in auswahl else None)
        fehlt = set(auswahl) - {k for k, _, _ in listen}
        if fehlt:  # Liste nicht lesbar (oder in Cookidoo gelöscht): gespeicherte Rezepte behalten, Fehler zeigen
            raise RuntimeError(
                "Cookidoo-Liste(n) nicht lesbar: "
                + ", ".join(sorted(fehlt))
                + " (in Cookidoo gelöscht? Dann in den Optionen neu wählen.)"
            )
        for schluessel, _name, rezepte in listen:
            if schluessel in auswahl:
                for r in rezepte:
                    if r.id not in namen:
                        ids.append(r.id)
                        namen[r.id] = r.name
        for rid in ids:
            if rid in details:
                continue
            if pause:
                await asyncio.sleep(pause)
            try:
                d = await _rufen(cookidoo, "get_recipe_details", rid)
            except Exception as exc:  # noqa: BLE001 - ein fehlendes Rezept hält die anderen nicht auf
                _LOGGER.warning("Cookidoo-Rezept %s nicht lesbar: %s", rid, exc)
                continue
            details[rid] = {
                "id": rid,
                "name": d.name,
                "portionen": getattr(d, "serving_size", None),
                "zeit": round((getattr(d, "total_time", 0) or 0) / 60) or None,
                "link": rezept_link(cookidoo, rid),
                "zutaten": [
                    {"name": i.name, "menge": i.description} for i in d.ingredients
                ],
            }
        z = {
            "auswahl": sorted(auswahl),
            "zeit": jetzt,
            "reihenfolge": [i for i in ids if i in details],
            "details": {i: details[i] for i in ids if i in details},
        }
    return aus_zwischenspeicher(z), z
