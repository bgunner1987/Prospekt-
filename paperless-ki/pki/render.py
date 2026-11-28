"""Erste Seite als PNG fuer das Bildmodell: pdftoppm wenn vorhanden, sonst Paperless-Vorschaubild."""
import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import paperless

PNG = b'\x89PNG\r\n\x1a\n'
JPEG = b'\xff\xd8\xff'


def tokens(max_px):
    """Grobe Tokenzahl eines A4-Seitenbilds fuer Qwen-Bildmodelle (32x32 Pixel je Token)."""
    return int((max_px / 32) ** 2 * 0.72) + 80


def first_page(api, doc, max_px):
    """PNG/JPEG-Bytes oder None. Fehler hier verhindern nie die Textanalyse."""
    if shutil.which('pdftoppm'):
        try:
            data = api.download(doc['id'])
            if data.startswith(b'%PDF-'):
                with tempfile.TemporaryDirectory() as folder:
                    source = Path(folder) / 'dokument.pdf'
                    source.write_bytes(data)
                    subprocess.run(['pdftoppm', '-f', '1', '-l', '1', '-png', '-scale-to', str(max_px),
                                    '-singlefile', str(source), str(Path(folder) / 'seite')],
                                   check=True, capture_output=True, timeout=90)
                    return (Path(folder) / 'seite.png').read_bytes()
            if data.startswith((PNG, JPEG)) and len(data) < 8 * 1024 ** 2:
                return data
        except (paperless.PaperlessError, subprocess.SubprocessError, OSError):
            pass
    return thumbnail_png(api, doc, max_px)


def thumbnail_png(api, doc, max_px):
    try:
        from PIL import Image  # python3-pil ist auf Raspberry Pi OS meist vorhanden
    except ImportError:
        return None
    try:
        data = api.thumbnail(doc['id'])
        with Image.open(io.BytesIO(data)) as image:
            image = image.convert('RGB')
            image.thumbnail((max_px, max_px))
            out = io.BytesIO()
            image.save(out, format='PNG')
            return out.getvalue()
    except Exception:  # Vorschaubild ist optional
        return None


def test_page(max_px):
    """Weisse A4-Seite mit schwarzem Balken als PNG (fuer den Bildtest in doktor)."""
    import struct
    import zlib
    width, height = int(max_px * 0.707), max_px
    white, black = b'\xff\xff\xff', b'\x00\x00\x00'
    rows = []
    for y in range(height):
        line = black * width if height // 10 <= y < height // 10 + 40 else white * width
        rows.append(b'\x00' + line)

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    return PNG + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(b''.join(rows), 9)) + chunk(b'IEND', b'')
