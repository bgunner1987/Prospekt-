"""Wecken ohne Bereitschaftspruefung: nur SSH/Port muss antworten; Standby-Sperre der WoL-Steuerung."""
import contextlib
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pki import config, wake  # noqa: E402


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class FakeControl:
    """Nachbau der Teile von wol_demand, die genutzt werden: locked(), Manager.activity/touch/send_magic."""

    def __init__(self, folder, on_packet=None):
        self.events = []
        self.on_packet = on_packet
        control = self

        class Manager:
            activity = Path(folder) / 'activity.lock'

            def touch(self):
                control.events.append('touch')

            def send_magic(self):
                control.events.append('magic')
                if control.on_packet:
                    control.on_packet()

        @contextlib.contextmanager
        def locked(path, shared=False, nonblocking=False):
            control.events.append(('lock', path.name, shared))
            yield
            control.events.append('unlock')

        self.module = type('wol_demand', (), {'locked': staticmethod(locked)})
        self.pair = (self.module, Manager())


def cfg_for(port):
    return config._merge(config.DEFAULTS, {'paperless_token': 'x' * 12, 'ssh_tunnel': {'aktiv': False},
                                           'ollama_url': f'http://127.0.0.1:{port}',
                                           'wol': {'warten_sekunden': 30}})


class WakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_awake_jetson_is_not_woken_but_kept_from_standby(self):
        server = socket.socket()
        server.bind(('127.0.0.1', 0))
        server.listen()
        control = FakeControl(self.tmp.name)
        with wake.awake(cfg_for(server.getsockname()[1]), control.pair):
            control.events.append('lauf')
        server.close()
        self.assertEqual(control.events, [('lock', 'activity.lock', True), 'touch', 'lauf', 'touch', 'unlock'])

    def test_sleeping_jetson_is_woken_until_it_answers(self):
        port = free_port()
        server = socket.socket()
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        packets = []

        def wake_up():
            packets.append(1)
            if len(packets) == 2:  # wacht nach dem zweiten Magic Packet auf
                server.bind(('127.0.0.1', port))
                server.listen()
        control = FakeControl(self.tmp.name, wake_up)
        original = wake.time.sleep
        wake.time.sleep = lambda s: None
        try:
            with wake.awake(cfg_for(port), control.pair):
                pass
        finally:
            wake.time.sleep = original
            server.close()
        self.assertEqual(control.events.count('magic'), 2)

    def test_unreachable_without_wol_is_a_temporary_problem(self):
        cfg = cfg_for(free_port())
        cfg['wol']['wrapper'] = ''
        with self.assertRaises(wake.Unreachable):
            with wake.awake(cfg):
                pass

    def test_real_wol_demand_module_is_loaded_without_running_it(self):
        folder = Path(self.tmp.name) / 'jetson-wol'
        folder.mkdir()
        (folder / 'wol_config.json').write_text('{}')
        (folder / 'wol_meter.py').write_text('class Meter: pass\nclass Error(Exception): pass\n')
        (folder / 'wol_demand.py').write_text(
            'from wol_meter import Meter, Error\nimport contextlib\n'
            '@contextlib.contextmanager\ndef locked(path, shared=False, nonblocking=False):\n    yield\n'
            'class Manager:\n    activity = None\n    def touch(self): pass\n    def send_magic(self): pass\n'
            'if __name__ == "__main__":\n    raise SystemExit("darf nicht laufen")\n')
        cfg = cfg_for(1)
        cfg['wol']['wrapper'] = str(folder / 'wol_demand.py')
        module, manager = wake.wol_control(cfg)
        self.assertTrue(hasattr(manager, 'send_magic'))
        self.assertNotIn(str(folder), sys.path)


if __name__ == '__main__':
    unittest.main()
