"""Jetson-Helfer: Reservierung, Wiederherstellung und Besetzt-Fall (simuliertes systemctl und Ollama)."""
import fcntl
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pki import jetson  # noqa: E402
from tests import fakes  # noqa: E402

HELPER = Path(__file__).resolve().parent.parent / 'jetson' / 'jetson_sitzung.py'
FAKE_SSH = Path(__file__).resolve().parent / 'fake_ssh.py'


def environment(root, ollama_url, wait=1200):
    systemctl = root / 'systemctl'
    systemctl.write_text('#!/bin/sh\necho "$@" >> "$(dirname "$0")/systemctl.log"\n'
                         '[ "$1" = "is-active" ] && exit 0\nexit 0\n')
    systemctl.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != 'SUDO_USER'}
    env.update(PAPERLESS_KI_SITZUNG_TEST='1', PAPERLESS_KI_SITZUNG_ROOT=str(root),
               PAPERLESS_KI_SYSTEMCTL=str(systemctl), PAPERLESS_KI_OLLAMA=ollama_url, PAPERLESS_KI_WARTEN=str(wait))
    return env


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
        self.assertEqual(proc.stdout.readline().strip(), 'BEREIT')
        dropin = self.root / 'run/systemd/system/ollama.service.d/zz-paperless-ki.conf'
        self.assertIn('MemoryMax=5905580032', dropin.read_text())
        self.assertEqual(self.log()[:4], ['is-active --quiet paperless-guard.service', 'stop paperless-guard.service',
                                          'daemon-reload', 'restart ollama.service'])
        proc.stdin.close()
        self.assertEqual(proc.stdout.read().strip(), 'ENDE')
        self.assertEqual(proc.wait(30), 0)
        proc.stdout.close()
        self.assertFalse(dropin.exists())
        self.assertEqual(self.log()[4:], ['daemon-reload', 'restart ollama.service', 'start paperless-guard.service'])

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
