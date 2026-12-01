"""Rezepte aus Cookidoo lesen – über die angemeldete Cookidoo-Integration von Home Assistant (keine zweite Anmeldung).

Gelesen werden die eigenen Listen („Meine Listen“, z. B. „Ideen“) und gespeicherte Sammlungen von Cookidoo, je Rezept
die Zutaten mit Mengen. Rezeptdetails werden zwischengespeichert; Listen und neue Rezepte werden höchstens alle
NEU_LADEN_STUNDEN neu gelesen (Rezepte ändern sich selten, Cookidoo soll nicht bei jedem Abgleich gefragt werden).
"""
from __future__ import annotations

import logging
import time

_LOGGER = logging.getLogger(__name__)
NEU_LADEN_STUNDEN = 6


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


async def _rufen(cookidoo, methode, *args):
    """Aufruf mit einmaliger Token-Erneuerung (Cookidoo-Anmeldungen laufen nach einigen Stunden ab)."""
    try:
        return await getattr(cookidoo, methode)(*args)
    except Exception as exc:  # noqa: BLE001 – Fehlerklassen gehören zur Bibliothek der Cookidoo-Integration
        if "auth" not in type(exc).__name__.lower():
            raise
        await cookidoo.refresh_token()
        return await getattr(cookidoo, methode)(*args)


async def sammlungen(cookidoo):
    """[(schlüssel, name, rezepte)] aller eigenen Listen und gespeicherten Sammlungen."""
    out = []
    for art, zaehlen, holen in (("eigen", "count_custom_collections", "get_custom_collections"),
                                ("cookidoo", "count_managed_collections", "get_managed_collections")):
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
    return basis.replace("/foundation/", "/recipes/recipe/").rstrip("/") + f"/{rid}" if "/foundation/" in basis else None


async def rezepte_laden(cookidoo, auswahl, zwischenspeicher, jetzt=None):
    """(rezepte, neuer_zwischenspeicher). auswahl: Schlüssel der gewählten Listen. Rezeptdetails aus dem
    Zwischenspeicher, neue werden nachgeladen; Listen neu lesen, wenn die Auswahl sich änderte oder sie älter sind
    als NEU_LADEN_STUNDEN."""
    jetzt = jetzt or time.time()
    z = dict(zwischenspeicher or {})
    details = dict(z.get("details") or {})
    frisch = z.get("auswahl") == sorted(auswahl) and jetzt - z.get("zeit", 0) < NEU_LADEN_STUNDEN * 3600
    if not frisch:
        ids, namen = [], {}
        for schluessel, _name, rezepte in await sammlungen(cookidoo):
            if schluessel in auswahl:
                for r in rezepte:
                    if r.id not in namen:
                        ids.append(r.id)
                        namen[r.id] = r.name
        for rid in ids:
            if rid in details:
                continue
            try:
                d = await _rufen(cookidoo, "get_recipe_details", rid)
            except Exception as exc:  # noqa: BLE001 – ein fehlendes Rezept hält die anderen nicht auf
                _LOGGER.warning("Cookidoo-Rezept %s nicht lesbar: %s", rid, exc)
                continue
            details[rid] = {"id": rid, "name": d.name, "portionen": getattr(d, "serving_size", None),
                            "zeit": round((getattr(d, "total_time", 0) or 0) / 60) or None,
                            "link": rezept_link(cookidoo, rid),
                            "zutaten": [{"name": i.name, "menge": i.description} for i in d.ingredients]}
        z = {"auswahl": sorted(auswahl), "zeit": jetzt, "reihenfolge": [i for i in ids if i in details],
             "details": {i: details[i] for i in ids if i in details}}
    return [z["details"][i] for i in z.get("reihenfolge", []) if i in z.get("details", {})], z
