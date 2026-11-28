#!/usr/bin/env python3
"""Ersatz fuer ssh in Tests: leitet -L lokal weiter und startet als 'Fernbefehl' den Jetson-Helfer."""
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path


def pipe(a, b):
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def forward(local_port, remote_port):
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(('127.0.0.1', local_port))
    server.listen(16)
    while True:
        client, _ = server.accept()
        upstream = socket.create_connection(('127.0.0.1', remote_port))
        threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
        threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()


def main():
    args = sys.argv[1:]
    spec = args[args.index('-L') + 1].split(':')
    threading.Thread(target=forward, args=(int(spec[1]), int(spec[3])), daemon=True).start()
    if '-N' in args:
        threading.Event().wait()
    helper = Path(__file__).resolve().parent.parent / 'jetson' / 'jetson_sitzung.py'
    env = {k: v for k, v in os.environ.items() if k != 'SUDO_USER'}
    raise SystemExit(subprocess.run([sys.executable, '-B', str(helper)], env=env).returncode)


if __name__ == '__main__':
    main()
