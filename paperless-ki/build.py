#!/usr/bin/env python3
"""Baut Paperless_KI_<Version>.zip (Programm, Tests, Anleitung) in den angegebenen Ordner."""
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pki import VERSION  # noqa: E402

FILES = ['paperless_ki.py', 'install.py', 'README.md', 'UPLOAD_BLOCK.txt', 'config.beispiel.json', 'build.py',
         'TESTERGEBNIS.txt']
FOLDERS = ['pki', 'jetson', 'tests']


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / 'dist')
    out.mkdir(parents=True, exist_ok=True)
    short = '.'.join(VERSION.split('.')[:2])
    target = out / f'Paperless_KI_{short}.zip'
    root = f'Paperless_KI_{short}'
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(HERE / name, f'{root}/{name}')
        for folder in FOLDERS:
            for path in sorted((HERE / folder).rglob('*.py')):
                archive.write(path, f'{root}/{path.relative_to(HERE)}')
    print(target)


if __name__ == '__main__':
    main()
