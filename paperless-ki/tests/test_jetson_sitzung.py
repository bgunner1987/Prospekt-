"""Jetson-Helfer: Reservierung, Wiederherstellung und Besetzt-Fall (simuliertes systemctl und Ollama)."""
import fcntl
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pki import jetson  # noqa: E402
from tests import fakes  # noqa: E402

HELPER = Path(__file__).resolve().parent.parent / 'jetson' / 'jetson_sitzung.py'
FAKE_SSH = Path(__file__).resolve().parent / 'fake_ssh.py'


def set_free(root, mib):
    (root / 'proc').mkdir(exist_ok=True)
    (root / 'proc/meminfo').write_text(f'MemTotal: 7800000 kB\nMemAvailable: {mib * 1024} kB\n')


def environment(root, ollama_url, wait=1200):
    if not (root / 'proc/meminfo').exists():
        set_free(root, 7000)
    systemctl = root / 'systemctl'
    systemctl.write_text('#!/bin/sh\necho "$@" >> "$(dirname "$0")/systemctl.log"\n'
                         '[ "$1" = "is-active" ] && [ "$3" = "ollama.service" ] && [ -n "$OLLAMA_INAKTIV" ] && exit 3\n'
                         '[ "$1" = "is-active" ] && exit 0\nexit 0\n')
    systemctl.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != 'SUDO_USER'}
    env.update(PAPERLESS_KI_SITZUNG_TEST='1', PAPERLESS_KI_SITZUNG_ROOT=str(root),
               PAPERLESS_KI_SYSTEMCTL=str(systemctl), PAPERLESS_KI_OLLAMA=ollama_url, PAPERLESS_KI_WARTEN=str(wait))
    return env


def run_connected(env):
    """Helfer mit offener Verbindung (wie per SSH), bis er von selbst endet."""
    proc = subprocess.Popen([sys.executable, '-B', str(HELPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, env=env)
    out = proc.stdout.read()
    code = proc.wait(60)
    proc.stdin.close()
    proc.stdout.close()
    return code, out


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ollama = fakes.FakeOllama(lambda body: {'ok': True})

    def tearDown(self):
        self.ollama.close()
        self.tmp.cleanup()

    def log(self):
        path = self.root / 'systemctl.log'
        return path.read_text().splitlines() if path.exists() else []

    def test_reserves_until_connection_closes_then_restores(self):
        proc = subprocess.Popen([sys.executable, '-B', str(HELPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                text=True, env=environment(self.root, self.ollama.url))
        self.assertEqual(proc.stdout.readline().strip(), 'HALLO 3')
        self.assertEqual(proc.stdout.readline().strip(), 'BEREIT')
        dropin = self.root / 'run/systemd/system/ollama.service.d/zz-paperless-ki.conf'
        self.assertIn('MemoryMax=5905580032', dropin.read_text())
        self.assertEqual(self.log()[:5], ['is-active --quiet paperless-guard.service', 'is-active --quiet ollama.service',
                                          'stop paperless-guard.service', 'daemon-reload', 'restart ollama.service'])
        proc.stdin.close()
        self.assertEqual(proc.stdout.read().strip(), 'ENDE')
        self.assertEqual(proc.wait(30), 0)
        proc.stdout.close()
        self.assertFalse(dropin.exists())
        self.assertEqual(self.log()[5:], ['daemon-reload', 'restart ollama.service', 'start paperless-guard.service'])

    def test_busy_jetson_is_reported_without_touching_services(self):
        lock = self.root / 'run/paperless-production-v6.lock'
        lock.parent.mkdir(parents=True)
        with lock.open('a') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            proc = subprocess.run([sys.executable, '-B', str(HELPER)], capture_output=True, text=True, timeout=60,
                                  env=environment(self.root, self.ollama.url, wait=3))
        self.assertEqual(proc.returncode, 75)
        self.assertIn('WARTE', proc.stdout)
        self.assertIn('BESETZT', proc.stdout)
        self.assertEqual(self.log(), [])

    def test_voice_assistant_memory_use_is_respected(self):
        set_free(self.root, 3000)
        code, out = run_connected(environment(self.root, self.ollama.url, wait=3))
        self.assertEqual(code, 75)
        self.assertIn('WARTE nur 3000 MiB Speicher frei', out)
        self.assertIn('BESETZT nur 3000 MiB', out)
        self.assertEqual(self.log(), [])  # nichts angehalten, nichts neu gestartet

    def test_model_of_another_client_is_not_unloaded(self):
        self.ollama.loaded = ['qwen3:4b-instruct-2507-q4_K_M']
        code, out = run_connected(environment(self.root, self.ollama.url, wait=3))
        self.assertEqual(code, 75)
        self.assertIn('BESETZT Ollama wird gerade genutzt', out)
        self.assertEqual(self.log(), [])
        self.assertFalse([r for r in self.ollama.requests if r[0] == '/api/generate'])

    def test_waiting_stops_as_soon_as_the_pi_disconnects(self):
        set_free(self.root, 3000)
        started = time.monotonic()
        proc = subprocess.run([sys.executable, '-B', str(HELPER)], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=60, env=environment(self.root, self.ollama.url, wait=600))
        self.assertLess(time.monotonic() - started, 10)  # nicht 10 Minuten mit gehaltenen Sperren
        self.assertIn('BESETZT Pi hat die Verbindung beendet', proc.stdout)
        self.assertEqual(self.log(), [])

    def test_ollama_that_was_off_is_switched_off_again(self):
        env = environment(self.root, self.ollama.url)
        env['OLLAMA_INAKTIV'] = '1'  # tagsueber: GPU gehoert dem Sprachassistenten, Ollama ist aus
        proc = subprocess.Popen([sys.executable, '-B', str(HELPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                text=True, env=env)
        self.assertEqual(proc.stdout.readline().strip(), 'HALLO 3')
        self.assertEqual(proc.stdout.readline().strip(), 'BEREIT')
        proc.stdin.close()
        proc.stdout.read()
        proc.wait(30)
        proc.stdout.close()
        self.assertEqual(self.log()[-3:], ['daemon-reload', 'stop ollama.service', 'start paperless-guard.service'])

    def test_emergency_stop_when_memory_runs_out(self):
        proc = subprocess.Popen([sys.executable, '-B', str(HELPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=environment(self.root, self.ollama.url))
        self.assertEqual(proc.stdout.readline().strip(), 'HALLO 3')
        self.assertEqual(proc.stdout.readline().strip(), 'BEREIT')
        set_free(self.root, 300)
        deadline = time.monotonic() + 10
        while 'stop ollama.service' not in self.log() and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertIn('stop ollama.service', self.log())
        proc.stdin.close()
        proc.wait(30)
        self.assertIn('NOTSTOPP', proc.stderr.read())
        proc.stdout.close()
        proc.stderr.close()
        self.assertIn('start paperless-guard.service', self.log())  # danach normal wiederhergestellt

    def test_pi_tunnel_speaks_the_session_protocol(self):
        key = self.root / 'key'
        key.write_text('dummy')
        old = jetson.Tunnel.SSH
        jetson.Tunnel.SSH = str(FAKE_SSH)
        env_before = dict(os.environ)
        os.environ.update(environment(self.root, self.ollama.url))
        try:
            port = int(self.ollama.url.rsplit(':', 1)[1])
            with jetson.Tunnel('user@jetson', str(key), port, session=True) as tunnel:
                models = jetson.Ollama(tunnel.url, 'x').models()
                self.assertEqual(tunnel.helper_version, jetson.HELPER_VERSION)
                self.assertTrue((self.root / 'run/systemd/system/ollama.service.d/zz-paperless-ki.conf').exists())
            self.assertEqual(models, ['qwen3.5:4b-q4_K_M'])
            self.assertFalse((self.root / 'run/systemd/system/ollama.service.d/zz-paperless-ki.conf').exists())
            self.assertIn('start paperless-guard.service', self.log())
        finally:
            jetson.Tunnel.SSH = old
            os.environ.clear()
            os.environ.update(env_before)

    def test_sudo_environment_cannot_redirect_the_helper(self):
        env = environment(self.root, self.ollama.url)
        env['SUDO_USER'] = 'user'
        code = ('import runpy,sys; m = runpy.run_path(sys.argv[1]); '
                'print(m["TEST"], m["SYSTEMCTL"], m["ROOT"])')
        out = subprocess.run([sys.executable, '-B', '-c', code, str(HELPER)], capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout.split(), ['False', '/usr/bin/systemctl', '/'])


if __name__ == '__main__':
    unittest.main()
