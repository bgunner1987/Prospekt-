"""Jetson wecken und waehrend des Laufs wach halten.

Bewusst ohne die Bereitschaftspruefung der WoL-Steuerung: Die wartet, bis Ollama und der Schutzdienst
laufen - tagsueber nie der Fall (GPU beim Sprachassistenten) und fuer uns unnoetig, weil der Jetson-Helfer
Ollama selbst startet. Hier zaehlt nur, dass der Jetson per SSH erreichbar ist.

Von der vorhandenen WoL-Steuerung (~/jetson-wol) werden nur genutzt: ihr Magic Packet (richtige MAC und
Broadcast-Adresse) und ihre gemeinsame Aktivitaetssperre, die den Standby waehrend des Laufs verhindert.
"""
import contextlib
import importlib.util
import socket
import sys
import time
import urllib.parse

from . import config as config_mod, jetson


class Unreachable(RuntimeError):
    """Jetson auch nach Wake-on-LAN nicht erreichbar; spaeter erneut versuchen."""


def target(cfg):
    tunnel = cfg['ssh_tunnel']
    if tunnel.get('aktiv'):
        return tunnel['ziel'].split('@')[-1], 22
    url = urllib.parse.urlsplit(cfg['ollama_url'])
    return url.hostname, url.port or 11434


def reachable(host, port, timeout=3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wol_control(cfg):
    """(modul, Manager) der vorhandenen WoL-Steuerung oder None."""
    path = config_mod.home_path(cfg['wol'].get('wrapper') or '')
    if not path.is_file() or not path.with_name('wol_config.json').is_file():
        return None
    folder = str(path.parent)
    try:
        spec = importlib.util.spec_from_file_location('paperless_ki_wol_demand', path)
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, folder)
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path.remove(folder)
        return module, module.Manager()
    except Exception as exc:  # fremdes Programm: lieber ohne als gar nicht
        print(f'WoL-Steuerung nicht nutzbar ({type(exc).__name__}: {exc}); weiter ohne.', flush=True)
        return None


@contextlib.contextmanager
def awake(cfg, control=None):
    host, port = target(cfg)
    control = control if control is not None else wol_control(cfg)
    with contextlib.ExitStack() as stack:
        if control:
            module, manager = control
            # Gemeinsame Aktivitaetssperre: der WoL-Waechter legt den Jetson nicht schlafen, solange wir laufen.
            stack.enter_context(module.locked(manager.activity, shared=True))
            manager.touch()
            stack.callback(manager.touch)
        if not reachable(host, port):
            mac = cfg['wol'].get('mac')
            if control:
                send = control[1].send_magic
            elif mac:
                send = lambda: jetson.magic_packet(mac, cfg['wol'].get('broadcast', '255.255.255.255'))  # noqa: E731
            else:
                raise Unreachable(f'Jetson ({host}) nicht erreichbar und keine Wake-on-LAN-Steuerung eingerichtet.')
            print('Jetson schläft; wecke ihn per Wake-on-LAN ...', flush=True)
            deadline = time.monotonic() + max(30, cfg['wol'].get('warten_sekunden', 240))
            while not reachable(host, port):
                if time.monotonic() >= deadline:
                    raise Unreachable(f'Jetson ({host}) ist auch nach Wake-on-LAN nicht erreichbar.')
                send()
                time.sleep(8)
            time.sleep(5)  # SSH-Dienst kurz fertig starten lassen
            print('Jetson ist wach.', flush=True)
        yield
