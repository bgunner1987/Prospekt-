"""Small deterministic geometry and persistence contracts."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

VERSION = '0.6.0'


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(value).hexdigest()


def read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def area(b):
    return max(0, b[2]-b[0]) * max(0, b[3]-b[1])


def intersection(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def center(b):
    return (b[0]+b[2])/2, (b[1]+b[3])/2


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def distance(a, b):
    return (max(a[0]-b[2], b[0]-a[2], 0)**2 + max(a[1]-b[3], b[1]-a[3], 0)**2)**.5


def pad(box, width, height, x=30, y=None):
    y = x if y is None else y
    return [max(0, round(box[0]-x)), max(0, round(box[1]-y)),
            min(width, round(box[2]+x)), min(height, round(box[3]+y))]
