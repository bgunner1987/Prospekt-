"""Find exact complete source PDFs, then render nine frozen, previously unused pages.

Existing projects are searched read-only. Accepted source copies, dependencies,
and derived pages are written exclusively inside this run's state directory.
"""
import datetime
import hashlib
import html
from html.parser import HTMLParser
import importlib
import io
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

FIXED_PAGES = {"PENNY": (11, 25, 38), "REWE": (8, 16, 26), "EDEKA": (7, 15, 22)}
EXPECTED_COUNTS = {"PENNY": 46, "REWE": 32, "EDEKA": 26}
MAX_FILES = 18000
MAX_DEPTH = 14
MAX_BYTES = 1536 * 1024**2
MAX_SECONDS = 180
MAX_PDF_BYTES = 128 * 1024**2
MAX_ARCHIVE_BYTES = 512 * 1024**2
MAX_ARCHIVE_MEMBERS = 12000
MAX_ARCHIVE_INFLATED = 768 * 1024**2
MAX_REMOTE_REQUESTS = 18
RENDER_HEIGHT = 3600
SKIP_DIRS = {".git", "node_modules", "__pycache__", "python-pakete", "python-pakete-neu", "download-cache", "pdf-runtime"}


class SourceUnavailable(RuntimeError):
    def __init__(self, details):
        self.details = dict(details)
        self.details.setdefault("state", "waiting_for_sources")
        self.missing_sources = self.details.get("missing_sources", [])
        names = ", ".join(s["retailer"] for s in self.missing_sources)
        super().__init__(self.details.get("message") or "Vollständige Originalprospekte fehlen: " + names)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def _write(path, raw):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Verknüpfter Ausgabepfad: " + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".quellen-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _atomic(path, value):
    _write(path, json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode())


def _emit(progress, text, **fields):
    if progress is not None:
        progress(text, state=fields.pop("state", "running"), stage="sources", **fields)


def _plan(code_root):
    raw = _json(Path(code_root) / "quellenplan.json")
    if not isinstance(raw, dict):
        raise ValueError("quellenplan.json fehlt")
    plan = raw.get("plan", raw)
    sources, pages = plan.get("sources", []), plan.get("pages", [])
    if len(sources) != 3 or {s.get("retailer") for s in sources} != set(FIXED_PAGES):
        raise ValueError("Quellenplan benötigt PENNY, REWE und EDEKA je einmal")
    byretailer = {s["retailer"]: s for s in sources}
    if len({s.get("sha256") for s in sources}) != 3:
        raise ValueError("Drei unterschiedliche Original-PDFs sind erforderlich")
    for source in sources:
        if not re.fullmatch(r"[a-f0-9]{64}", str(source.get("sha256", ""))):
            raise ValueError("Ungültige Original-Prüfsumme")
        if source.get("page_count") != EXPECTED_COUNTS[source["retailer"]]:
            raise ValueError("Geplanter Originalumfang stimmt nicht")
    selected = [(p.get("retailer"), p.get("pdf_page_1based")) for p in pages]
    required = {(r, n) for r, indices in FIXED_PAGES.items() for n in indices}
    if len(selected) != 9 or set(selected) != required:
        raise ValueError("Der Versuch benötigt genau die neun festgelegten neuen Seiten")
    if set(selected) & {tuple(p) for p in plan.get("excluded_pages", [])}:
        raise ValueError("Eine festgelegte Seite wurde bereits verwendet")
    for p in pages:
        if p.get("pdf_sha256") != byretailer[p["retailer"]]["sha256"]:
            raise ValueError("Seite und Original-PDF passen nicht zusammen")
    ident = plan.get("plan_id") or _sha(json.dumps(plan, sort_keys=True).encode())
    return plan, byretailer, pages, ident, plan.get("source_metadata", raw.get("source_metadata", {}))


def _import_fitz(paths=()):
    for path in (None, *paths):
        if path is not None:
            path = Path(path)
            if not ((path / "pymupdf/__init__.py").is_file() or (path / "fitz/__init__.py").is_file()):
                continue
            sys.path.insert(0, str(path))
        for name in ("pymupdf", "fitz"):
            try:
                module = importlib.import_module(name)
                if all(hasattr(module, attr) for attr in ("open", "Matrix", "Rect")):
                    return module
            except (ImportError, OSError):
                for partial in list(sys.modules):
                    if partial == name or partial.startswith(name + "."):
                        sys.modules.pop(partial, None)
        if path is not None:
            try:
                sys.path.remove(str(path))
            except ValueError:
                pass
    return None


def _fitz(code_root, state, progress):
    cached = _json(state / "pdf-runtime.json", {}).get("path")
    candidates = [state / "pdf-runtime", state / "python-pakete"]
    if cached:
        p = Path(cached)
        if p.is_absolute() and p.resolve().is_relative_to(state.resolve()) and not p.is_symlink():
            candidates.insert(0, p)
    for pattern in ("angebotsfinder*/zustand/python-pakete", "angebotsfinder*/*/zustand/python-pakete", ".angebotsfinder*/python-pakete"):
        candidates.extend(p for p in Path.home().glob(pattern) if not p.is_symlink())
    module = _import_fitz(candidates)
    if module is not None:
        return module
    pip = Path(code_root) / "ocr/pip.pyz"
    if not pip.is_file():
        raise SourceUnavailable({"message": "Private PDF-Laufzeit fehlt; ocr/pip.pyz ist nicht vorhanden", "dependency": "PyMuPDF==1.26.6"})
    _emit(progress, "Private PDF-Laufzeit vorbereiten · PyMuPDF 1.26.6")
    target = Path(tempfile.mkdtemp(prefix="pdf-runtime-", dir=state))
    command = [sys.executable, "-I", str(pip), "--isolated", "install", "--disable-pip-version-check",
               "--index-url", "https://pypi.org/simple", "--only-binary=:all:", "--no-deps", "--no-compile",
               "--cache-dir", str(state / "download-cache"), "--target", str(target), "PyMuPDF==1.26.6"]
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600, text=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SourceUnavailable({"message": "Private PDF-Laufzeit konnte nicht vorbereitet werden: " + str(exc), "dependency": "PyMuPDF==1.26.6"}) from exc
    if result.returncode or (module := _import_fitz([target])) is None:
        raise SourceUnavailable({"message": "Private PDF-Laufzeit konnte nicht geladen werden", "dependency": "PyMuPDF==1.26.6", "detail": result.stdout[-1500:]})
    _atomic(state / "pdf-runtime.json", {"path": str(target), "version": "1.26.6"})
    return module


class _Budget:
    def __init__(self):
        self.started = time.monotonic()
        self.stats = {"files_checked": 0, "bytes_checked": 0, "archives_checked": 0, "members_checked": 0,
                      "scan_limited": False, "remote_requests": 0, "errors": []}

    def allowed(self):
        yes = self.stats["files_checked"] <= MAX_FILES and self.stats["bytes_checked"] < MAX_BYTES and time.monotonic() - self.started < MAX_SECONDS
        if not yes:
            self.stats["scan_limited"] = True
        return yes

    def read(self, stream, limit):
        if limit > MAX_PDF_BYTES or not self.allowed():
            self.stats["scan_limited"] = True
            return None
        chunks, size = [], 0
        while self.allowed():
            block = stream.read(min(1024 * 1024, limit + 1 - size))
            self.stats["bytes_checked"] += len(block)
            if not block:
                return b"".join(chunks)
            chunks.append(block);size += len(block)
            if size > limit:
                return None
        return None

    def error(self, source, error):
        if len(self.stats["errors"]) < 25:
            self.stats["errors"].append({"source": str(source), "error": str(error)[:400]})


def _roots(state):
    roots = [state / "sources", state / "uploads"]
    for pattern in ("angebotsfinder*", ".angebotsfinder*"):
        roots.extend(Path.home().glob(pattern))
    unique = []
    for root in roots:
        if not root.is_symlink() and root.is_dir() and root.resolve() not in unique:
            unique.append(root.resolve())
    return unique


def _paths(roots, budget):
    files, seen = [], set()
    stack = [(p, 0) for p in reversed(roots)]
    while stack and len(files) < MAX_FILES and budget.allowed():
        directory, depth = stack.pop()
        try:
            with os.scandir(directory) as scan:
                entries = sorted(scan, key=lambda e: e.name)
            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth < MAX_DEPTH and entry.name not in SKIP_DIRS and not entry.name.startswith("pdf-runtime-"):
                        stack.append((Path(entry.path), depth + 1))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                info = entry.stat(follow_symlinks=False)
                ident = (info.st_dev, info.st_ino)
                if ident in seen or not 0 < info.st_size <= MAX_ARCHIVE_BYTES:
                    continue
                seen.add(ident);files.append((Path(entry.path), info.st_size))
                if len(files) >= MAX_FILES:
                    budget.stats["scan_limited"] = True
                    break
        except OSError as exc:
            budget.error(directory, exc)
    if stack:
        budget.stats["scan_limited"] = True
    def priority(item):
        suffix = item[0].suffix.casefold()
        return (0 if suffix == ".pdf" else 2 if suffix == ".zip" else 1 if not suffix else 3, str(item[0]))
    return sorted(files, key=priority)


def _accept(raw, locator, sources, found, state, fitz, budget, progress):
    if raw is None or b"%PDF-" not in raw[:1024]:
        return
    sha = _sha(raw)
    matches = [s for retailer, s in sources.items() if retailer not in found and s["sha256"] == sha]
    if not matches:
        return
    source = matches[0]
    try:
        with fitz.open(stream=raw, filetype="pdf") as document:
            if document.needs_pass or len(document) != source["page_count"]:
                raise ValueError(f"Originalumfang {len(document)} statt {source['page_count']} oder verschlüsselte PDF")
    except Exception as exc:
        budget.error(locator, exc)
        return
    canonical = state / "sources" / (sha + ".pdf")
    if canonical.is_symlink():
        raise ValueError("Verknüpfte Originalkopie")
    if not canonical.is_file() or _sha(canonical.read_bytes()) != sha:
        _write(canonical, raw)
    found[source["retailer"]] = {"path": str(canonical), "sha256": sha, "page_count": source["page_count"], "discovered_at": str(locator)}
    _emit(progress, f"Originalquelle gefunden · {source['retailer']} · {len(found)}/3", done=len(found), total=3)


def _scan_archive(path, sources, found, state, fitz, budget, progress):
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            names = [i.filename for i in infos]
            if len(infos) > MAX_ARCHIVE_MEMBERS or len(names) != len(set(names)) or sum(i.file_size for i in infos) > MAX_ARCHIVE_INFLATED:
                raise ValueError("Archivumfang liegt über dem Suchlimit")
            budget.stats["archives_checked"] += 1
            infos.sort(key=lambda i: (not i.filename.casefold().endswith(".pdf"), i.filename))
            for info in infos:
                if len(found) == 3 or not budget.allowed():
                    break
                name = PurePosixPath(info.filename)
                if info.is_dir() or name.is_absolute() or ".." in name.parts or "\\" in info.filename or info.flag_bits & 1:
                    continue
                if stat.S_ISLNK(info.external_attr >> 16) or not 0 < info.file_size <= MAX_PDF_BYTES:
                    continue
                budget.stats["members_checked"] += 1
                with archive.open(info) as stream:
                    head = stream.read(1024);budget.stats["bytes_checked"] += len(head)
                    if b"%PDF-" not in head:
                        continue
                    tail = budget.read(stream, MAX_PDF_BYTES - len(head))
                    if tail is not None:
                        _accept(head + tail, str(path) + "!" + info.filename, sources, found, state, fitz, budget, progress)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, EOFError) as exc:
        budget.error(path, exc)


def _scan(paths, sources, found, state, fitz, budget, progress):
    for path, size in paths:
        if len(found) == 3 or not budget.allowed() or budget.stats["files_checked"] >= MAX_FILES:
            break
        budget.stats["files_checked"] += 1
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                head = stream.read(1024);budget.stats["bytes_checked"] += len(head)
                if b"%PDF-" in head:
                    if size > MAX_PDF_BYTES:
                        continue
                    tail = budget.read(stream, MAX_PDF_BYTES - len(head))
                    if tail is not None:
                        _accept(head + tail, path, sources, found, state, fitz, budget, progress)
                elif head.startswith(b"PK"):
                    _scan_archive(path, sources, found, state, fitz, budget, progress)
        except (OSError, ValueError) as exc:
            budget.error(path, exc)


def _https(url):
    value = urlsplit(url)
    if value.scheme != "https" or not value.hostname or value.username or value.password:
        raise ValueError("Nur beobachtete HTTPS-Quellen sind zulässig")
    host = value.hostname.casefold()
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".localhost", ".internal")):
        raise ValueError("Lokale Netzwerkadresse ist keine öffentliche Prospektquelle")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Private Netzwerkadresse ist keine öffentliche Prospektquelle")
    return url


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return super().redirect_request(request, fp, code, msg, headers, _https(newurl))


def _url_bytes(url, limit):
    started = time.monotonic()
    request = Request(_https(url), headers={"User-Agent": "Angebotsfinder/0.6.0 source-verification"})
    with build_opener(_Redirect()).open(request, timeout=25) as response:
        final = _https(response.geturl())
        head = response.read(1024)
        effective = limit if b"%PDF-" in head else min(limit, 4 * 1024**2)
        if int(response.headers.get("Content-Length", "0")) > effective:
            raise ValueError("Prospekt-Download über dem Größenlimit")
        parts, size = [head], len(head)
        while size <= effective and time.monotonic() - started <= 60:
            part = response.read(min(256 * 1024, effective + 1 - size))
            if not part:
                return b"".join(parts), final
            parts.append(part);size += len(part)
        raise ValueError("Prospekt-Download überschreitet das Größen- oder Zeitlimit")


def _pdf_links(raw, base):
    links, seen = [], set()
    def add(value, explicit=False):
        value = html.unescape(value).replace("\\/", "/")
        if not explicit and not re.search(r"\.pdf(?:$|[?#&])", value, re.I):
            return
        try:
            url = _https(urljoin(base, value))
        except ValueError:
            return
        if url not in seen:
            seen.add(url);links.append(url)
    class Parser(HTMLParser):
        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            explicit = (values.get("type") or "").lower() == "application/pdf"
            for key in ("href", "src", "data", "data-pdf", "data-pdf-url"):
                if values.get(key):
                    add(values[key], explicit or "pdf" in key)
    text = raw.decode("utf-8", errors="replace")
    try:
        Parser().feed(text)
    except Exception:
        pass
    for value in re.findall(r'https?:[\\/]{2,}[^\s"<>]+?\.pdf(?:\?[^\s"<>]*)?', text, re.I):
        add(value)
    for value in re.findall(r'"(?:pdf|pdfUrl|pdf_url|downloadPdf|download_pdf)"\s*:\s*"([^"\n]+)"', text, re.I):
        add(value, True)
    return links[:8]


def _download(plan, metadata, sources, found, state, fitz, budget, progress):
    if plan.get("allow_network", True) is False:
        return
    visited = set()
    for retailer, source in sources.items():
        if retailer in found:
            continue
        meta = metadata.get(retailer, {})
        urls = [source.get("source_url"), meta.get("source_url")]
        urls += source.get("source_urls", []) + meta.get("source_urls", [])
        for url in dict.fromkeys(u for u in urls if isinstance(u, str)):
            if retailer in found or budget.stats["remote_requests"] >= MAX_REMOTE_REQUESTS:
                break
            try:
                if url in visited:
                    continue
                visited.add(url);budget.stats["remote_requests"] += 1
                _emit(progress, "Fehlende Originalquelle prüfen · " + retailer)
                raw, observed_url = _url_bytes(url, MAX_PDF_BYTES)
                budget.stats["bytes_checked"] += len(raw)
                if b"%PDF-" in raw[:1024]:
                    _accept(raw, observed_url, sources, found, state, fitz, budget, progress)
                    continue
                for link in _pdf_links(raw, observed_url):
                    if retailer in found or budget.stats["remote_requests"] >= MAX_REMOTE_REQUESTS or budget.stats["bytes_checked"] >= MAX_BYTES:
                        break
                    if link in visited:
                        continue
                    visited.add(link);budget.stats["remote_requests"] += 1
                    _emit(progress, "Beobachteten PDF-Link prüfen · " + retailer)
                    pdf, final = _url_bytes(link, MAX_PDF_BYTES)
                    budget.stats["bytes_checked"] += len(pdf)
                    _accept(pdf, final, sources, found, state, fitz, budget, progress)
            except (OSError, ValueError) as exc:
                budget.error(url, exc)


def _native_lines(page, fitz, sx, sy, sha, index):
    groups = {}
    for item in page.get_text("words"):
        if len(item) < 8 or not str(item[4]).strip():
            continue
        rect = fitz.Rect(item[:4]) * page.rotation_matrix
        box = [rect.x0 * sx, rect.y0 * sy, rect.x1 * sx, rect.y1 * sy]
        if box[2] > box[0] and box[3] > box[1]:
            groups.setdefault((item[5], item[6]), []).append((item[7], str(item[4]), box))
    result = []
    for (block, line), words in sorted(groups.items()):
        words.sort(key=lambda item: item[0]);boxes = [item[2] for item in words]
        ident = f"pdf-p{index}-b{block}-l{line}"
        result.append({"id": ident, "text": " ".join(w[1] for w in words),
                       "box": [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)],
                       "score": 1.0, "engine": "pdf_text", "text_ids": [ident],
                       "source_original_pdf_sha256": sha, "source_page": index,
                       "geometry_method": "native_word_rectangles_rotation_and_render_scale"})
    return result


def _source_url(meta, number):
    url = meta.get("source_url", "")
    if not url:
        return None
    value = urlsplit(url);query = parse_qsl(value.query, keep_blank_values=True)
    if any(key == "page" for key, val in query):
        query = [(key, str(number) if key == "page" else val) for key, val in query]
        url = urlunsplit((value.scheme, value.netloc, value.path, urlencode(query), value.fragment))
    return url


def _render_one(fitz, pdf_path, pdf_sha, number, i, retailer, meta, plan_id):
    """Rendert eine Original-PDF-Seite auf RENDER_HEIGHT Pixel und liefert Metadaten."""
    name, pdf_name = f"seite-{i}.jpg", f"seite-{i}.pdf"
    with fitz.open(pdf_path) as document:
        page = document[number - 1]
        scale = RENDER_HEIGHT / page.rect.height
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        if pix.height != RENDER_HEIGHT:
            from PIL import Image
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            image = image.resize((max(1, round(image.width * RENDER_HEIGHT / image.height)), RENDER_HEIGHT), Image.Resampling.LANCZOS)
            buf = io.BytesIO();image.save(buf, "JPEG", quality=95)
            jpeg, width, height = buf.getvalue(), image.width, image.height
        else:
            jpeg, width, height = pix.tobytes("jpeg", jpg_quality=95), pix.width, pix.height
        with fitz.open() as one:
            one.insert_pdf(document, from_page=number - 1, to_page=number - 1)
            single = one.tobytes(garbage=4, deflate=True, no_new_id=True)
        sx, sy = width / page.rect.width, height / page.rect.height
        embedded = sorted({(int(im[2]), int(im[3])) for im in page.get_images(full=True)})
        entry = {"file": name, "pdf_file": pdf_name, "sha256": _sha(jpeg), "pdf_sha256": _sha(single),
                 "width": width, "height": height, "retailer": retailer, "page": number,
                 "valid_from": meta.get("valid_from"), "valid_to": meta.get("valid_to"),
                 "source_url": _source_url(meta, number), "brochure_id": meta.get("brochure_id"),
                 "region_id": meta.get("region_id", "archive-test"), "original_pdf_sha256": pdf_sha,
                 "pdf_page_count": len(document), "pdf_points": [page.rect.width, page.rect.height],
                 "embedded_image_sizes": [list(s) for s in embedded], "pdf_text_characters": len(page.get_text()),
                 "render_note": f"Original-PDF-Seite auf {height} Pixel Höhe gerendert; Vergrößerung ergänzt keine Quelldetails.",
                 "native_pdf_lines": _native_lines(page, fitz, sx, sy, pdf_sha, number),
                 "source_document_path": str(pdf_path), "selection_plan_id": plan_id,
                 "render_transform": {"scale_x": sx, "scale_y": sy, "rotation_degrees": page.rotation}}
    return entry, jpeg, single


def _render(pages, sources, found, metadata, state, fitz, plan_id, progress):
    output = state / "work/inputs"
    if any(p.is_symlink() for p in (output, *output.parents)):
        raise ValueError("Verknüpfter Eingabeordner")
    output.mkdir(parents=True, exist_ok=True)
    previous = _json(output / "input.json", [])
    previous_by_page = {(p.get("retailer"), p.get("page")): p for p in previous if isinstance(p, dict)}
    results = []
    for i, selected in enumerate(pages, 1):
        retailer, number = selected["retailer"], selected["pdf_page_1based"]
        source, meta = sources[retailer], metadata.get(retailer, {})
        name, pdf_name = f"seite-{i}.jpg", f"seite-{i}.pdf"
        _emit(progress, f"Neue Seite rendern · {retailer} {number} · {i}/{len(pages)}", done=i - 1, total=len(pages))
        existing = previous_by_page.get((retailer, number))
        if existing and existing.get("file") == name and existing.get("pdf_file") == pdf_name and existing.get("original_pdf_sha256") == source["sha256"]:
            if (output / name).is_file() and (output / pdf_name).is_file() and _sha((output / name).read_bytes()) == existing.get("sha256") and _sha((output / pdf_name).read_bytes()) == existing.get("pdf_sha256"):
                results.append(existing);continue
        entry, jpeg, single = _render_one(fitz, found[retailer]["path"], source["sha256"], number, i, retailer, meta, plan_id)
        _write(output / name, jpeg);_write(output / pdf_name, single);results.append(entry)
    if len(results) != len(pages) or len({(p["original_pdf_sha256"], p["page"]) for p in results}) != len(pages):
        raise ValueError("Die ausgewählten Seiten wurden nicht vollständig und eindeutig erzeugt")
    _atomic(output / "input.json", results)
    _emit(progress, f"{len(results)} neue Originalseiten bereit · OCR wird vorbereitet", done=len(results), total=len(results))
    return output, results


def _selected_digest(plan):
    value = {key: item for key, item in plan.items() if key != "plan_id"}
    return _sha(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def _load_selected(state):
    path = state / "selected-sources-plan.json"
    if not path.exists():
        return None
    if path.is_symlink():
        raise ValueError("Verknüpfter Quellenwahlplan")
    plan = _json(path)
    if not isinstance(plan, dict) or plan.get("mode") != "uploaded_new_sources" or plan.get("plan_id") != _selected_digest(plan):
        raise ValueError("Gespeicherter Quellenwahlplan wurde verändert")
    sources, pages = plan.get("sources", []), plan.get("pages", [])
    if len(sources) != 3 or {s.get("retailer") for s in sources} != set(FIXED_PAGES) or len({s.get("sha256") for s in sources}) != 3:
        raise ValueError("Gespeicherte Quellenwahl benötigt drei unterschiedliche Händler-PDFs")
    byretailer = {s["retailer"]: s for s in sources}
    if any(not re.fullmatch(r"[a-f0-9]{64}", str(s.get("sha256", ""))) or type(s.get("page_count")) is not int or s["page_count"] < 3 for s in sources):
        raise ValueError("Ungültiger Umfang oder Hash im Quellenwahlplan")
    if len(pages) != 9 or len({(p.get("retailer"), p.get("pdf_page_1based")) for p in pages}) != 9:
        raise ValueError("Gespeicherte Quellenwahl benötigt genau neun unterschiedliche Seiten")
    for retailer, source in byretailer.items():
        own = [p for p in pages if p.get("retailer") == retailer]
        if len(own) != 3 or any(p.get("pdf_sha256") != source["sha256"] or type(p.get("pdf_page_1based")) is not int or not 1 <= p["pdf_page_1based"] <= source["page_count"] for p in own):
            raise ValueError("Seiten und Quellen des gespeicherten Plans passen nicht zusammen")
    return plan


def load_selected_plan(state):
    """Read and validate the frozen upload selection; None before any selection."""
    return _load_selected(Path(state))


def _uploaded_selection(default_plan, sources, state, fitz, progress):
    """Accept explicitly retailer-named uploads; never infer retailer from content."""
    uploads = state / "uploads"
    if uploads.is_symlink() or not uploads.is_dir():
        return None, {"missing_upload_retailers": list(FIXED_PAGES)}
    budget, candidates = _Budget(), {}
    for path, size in _paths([uploads], budget):
        if not budget.allowed() or budget.stats["files_checked"] >= MAX_FILES:
            break
        if size > MAX_PDF_BYTES or path.suffix.casefold() in (".json", ".zip"):
            continue
        budget.stats["files_checked"] += 1
        sidecar = path.with_suffix(".meta.json")
        try:
            if sidecar.is_symlink() or (sidecar.exists() and sidecar.stat().st_size > 65536):
                continue
            meta = _json(sidecar, {})
            name = meta.get("original_name", path.name)
            if not isinstance(name, str):
                continue
            retailers = [r for r in FIXED_PAGES if re.search(r"(?<![a-z])" + re.escape(r) + r"(?![a-z])", name, re.I)]
            if len(retailers) != 1:
                continue
            retailer = retailers[0]
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                raw = budget.read(stream, MAX_PDF_BYTES)
            if raw is None or b"%PDF-" not in raw[:1024]:
                continue
            sha = _sha(raw)
            if meta.get("sha256") not in (None, sha):
                budget.error(path, "Upload-Metadaten und PDF-Prüfsumme widersprechen sich")
                continue
            known_owner = next((r for r, source in sources.items() if source["sha256"] == sha), None)
            if known_owner is not None and known_owner != retailer:
                budget.error(path, "Dateiname widerspricht dem bekannten Original-Händler " + known_owner)
                continue
            with fitz.open(stream=raw, filetype="pdf") as document:
                count = len(document)
                if document.needs_pass or not 3 <= count <= 3000:
                    budget.error(path, "Neuer vollständiger Prospekt benötigt mindestens drei lesbare Seiten")
                    continue
            # Most recently uploaded explicit retailer name wins, then SHA for
            # ties. Once all three are present this choice is frozen on disk.
            rank = (path.stat().st_mtime_ns, sha)
            if retailer not in candidates or rank > candidates[retailer]["rank"]:
                candidates[retailer] = {"rank": rank, "raw": raw, "retailer": retailer, "sha256": sha,
                                        "page_count": count, "original_name": name, "path": str(path)}
        except (OSError, ValueError, RuntimeError) as exc:
            budget.error(path, exc)
    missing = [r for r in FIXED_PAGES if r not in candidates]
    details = {"missing_upload_retailers": missing, "scan": budget.stats}
    if missing:
        return None, details
    if len({c["sha256"] for c in candidates.values()}) != 3:
        details["message"] = "Es werden drei unterschiedliche vollständige PDFs benötigt, je eine für PENNY, REWE und EDEKA."
        details["duplicate_uploaded_sha256"] = True
        return None, details
    selected_sources, selected_pages, selected_metadata = [], [], {}
    excluded = {(r, n) for r, n in default_plan.get("excluded_pages", [])}
    for retailer in FIXED_PAGES:
        candidate = candidates[retailer]
        unused = [n for n in range(1, candidate["page_count"] + 1)
                  if candidate["sha256"] != sources[retailer]["sha256"] or (retailer, n) not in excluded]
        if len(unused) < 3:
            details["message"] = "Weniger als drei bisher unbenutzte Seiten für " + retailer
            return None, details
        indices = (len(unused) // 4, len(unused) // 2, 3 * len(unused) // 4)
        chosen = [unused[index] for index in indices]
        if len(set(chosen)) != 3:
            chosen = [unused[0], unused[len(unused) // 2], unused[-1]]
        canonical = state / "sources" / (candidate["sha256"] + ".pdf")
        _write(canonical, candidate["raw"])
        selected_sources.append({key: candidate[key] for key in ("retailer", "sha256", "page_count", "original_name")})
        selected_pages.extend({"retailer": retailer, "pdf_sha256": candidate["sha256"], "pdf_page_1based": n} for n in chosen)
        selected_metadata[retailer] = {"source_url": None, "valid_from": None, "valid_to": None,
                                       "brochure_id": candidate["sha256"][:32], "region_id": "uploaded"}
    selected = {"mode": "uploaded_new_sources", "required_pages": 9, "selection_frozen_before_inference": True,
                "selection_method": "three_spaced_indices_per_retailer_before_ocr", "sources": selected_sources,
                "pages": selected_pages, "source_metadata": selected_metadata, "allow_network": False}
    selected["plan_id"] = _selected_digest(selected)
    _atomic(state / "selected-sources-plan.json", selected)
    _emit(progress, "Drei neue hochgeladene Prospekte geprüft · Auswahl von neun Seiten eingefroren", done=3, total=3)
    return selected, details


def prepare_sources(code_root, state, progress=None):
    """Return pages9/inputs_dir/input_json/source_paths, or SourceUnavailable.

    progress(text, state='running', stage='sources', **details) is optional.
    Upload fallback may put complete PDFs or ZIPs under STATE/uploads.
    """
    code_root, state = Path(code_root).resolve(), Path(state).resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    plan, sources, pages, plan_id, metadata = _plan(code_root)
    selected = _load_selected(state)
    if selected is not None:
        plan, pages, plan_id, metadata = selected, selected["pages"], selected["plan_id"], selected["source_metadata"]
        sources = {s["retailer"]: s for s in selected["sources"]}
    fitz, budget, found = _fitz(code_root, state, progress), _Budget(), {}
    roots = _roots(state)
    _emit(progress, "Vollständige Originalprospekte in vorhandenen Projektordnern suchen", done=0, total=3)
    _scan(_paths(roots, budget), sources, found, state, fitz, budget, progress)
    fallback_details = None
    if len(found) != 3 and selected is None:
        selected, fallback_details = _uploaded_selection(plan, sources, state, fitz, progress)
        if selected is not None:
            plan, pages, plan_id, metadata = selected, selected["pages"], selected["plan_id"], selected["source_metadata"]
            sources = {s["retailer"]: s for s in selected["sources"]}
            found = {r: {"path": str(state / "sources" / (s["sha256"] + ".pdf")), "sha256": s["sha256"],
                         "page_count": s["page_count"], "discovered_at": "explicit_uploaded_pdf"} for r, s in sources.items()}
    if len(found) != 3:
        _download(plan, metadata, sources, found, state, fitz, budget, progress)
    missing = [dict(s) for retailer, s in sources.items() if retailer not in found]
    inventory = {"plan_id": plan_id, "source_paths": {r: s["path"] for r, s in found.items()},
                 "sources": found, "missing_sources": missing, "scan": budget.stats, "search_roots": [str(p) for p in roots]}
    if fallback_details is not None:
        inventory["uploaded_fallback"] = fallback_details
    _atomic(state / "source_inventory.json", inventory)
    if missing:
        inventory["state"] = "waiting_for_sources"
        inventory["message"] = "Vollständige Original-PDFs fehlen: " + ", ".join(f"{s['retailer']} ({s['page_count']} Seiten)" for s in missing)
        _emit(progress, inventory["message"], state="waiting_for_sources", missing_sources=missing, scan=budget.stats)
        raise SourceUnavailable(inventory)
    output, metadata_pages = _render(pages, sources, found, metadata, state, fitz, plan_id, progress)
    return {"pages": metadata_pages, "inputs_dir": str(output), "input_json": str(output / "input.json"),
            "plan_id": plan_id, "source_paths": inventory["source_paths"], "source_inventory": inventory,
            "mode": "uploaded_new_sources" if selected is not None else "pinned_original_sources",
            "selected_plan_path": str(state / "selected-sources-plan.json") if selected is not None else None}


# ---------------------------------------------------------------------------
# 0.6.0: selbstständiger Wochenabruf als primäre Quelle.

def _load_weekly(state):
    path = state / "selected-sources-plan.json"
    if not path.is_file() or path.is_symlink():
        return None
    plan = _json(path)
    if not isinstance(plan, dict) or plan.get("mode") != "weekly_download":
        return None
    if plan.get("plan_id") != _selected_digest(plan):
        raise ValueError("Gespeicherte Wochenauswahl wurde verändert")
    for p in plan["pages"]:
        if not Path(p["pdf_path"]).is_file() or _sha(Path(p["pdf_path"]).read_bytes()) != p["pdf_sha256"]:
            raise ValueError("Archivierter Prospekt fehlt oder wurde verändert: " + p["pdf_path"])
    return plan


def offer_density(fitz, page, state, engine_factory=None, cache=None):
    """Anzahl gedruckter Preise einer Prospektseite (Grundlage der Angebotsseiten-Auswahl).

    Zuerst aus dem PDF-Text. Enthält der kaum Preise (häufig sind Preise Grafiken),
    liest eine einzelne Schnell-OCR der ganzen Seite nach. Ergebnisse werden je
    Prospekt und Seite in zustand/angebotsdichte.json gespeichert.
    """
    from beschaffung.woche import count_prices, MIN_PRICES
    path = state / "angebotsdichte.json"
    cache = cache if cache is not None else _json(path, {})
    key = f"{page['pdf_sha256']}:{page['pdf_page_1based']}"
    if key in cache and "textebene" in cache[key]:
        return cache[key]["preise"]
    with fitz.open(page["pdf_path"]) as document:
        pdf_page = document[page["pdf_page_1based"] - 1]
        page_text = pdf_page.get_text()
        if len(page_text.strip()) < 50 and _has_text_layer(document):
            # 0.9.1: reine Bildseite in einem Prospekt mit Textebene (Lidl-Vollbildseite) nicht wählen; sie bräuchte den
            # langsamen OCR-/Bildweg, während jede andere Seite exakt aus der Textebene gelesen wird.
            cache[key] = {"preise": 0, "methode": "bildseite_ohne_textebene", "retailer": page.get("retailer"), "textebene": False}
            _atomic(path, cache)
            return 0
        if key in cache:  # Eintrag vor 0.9.1: Preiszahl gilt, Textebene ist jetzt geprüft
            cache[key]["textebene"] = True
            _atomic(path, cache)
            return cache[key]["preise"]
        count, method = count_prices([page_text]), "pdf_text"
        if count < MIN_PRICES and engine_factory is not None:
            try:
                engine = engine_factory()
                scale = 1800 / pdf_page.rect.height
                pix = pdf_page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                import numpy as np
                from PIL import Image
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                result = engine(np.array(image), use_cls=False, text_score=.35, box_thresh=.4)
                lines = []
                if result.boxes is not None:
                    for i, (poly, text, score) in enumerate(zip(result.boxes, result.txts, result.scores)):
                        pts = poly.tolist()
                        lines.append({"id": str(i), "text": str(text), "score": float(score),
                                      "box": [min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)]})
                from autonomy.textnorm import assemble_superscripts, normalize_lines
                lines = assemble_superscripts(normalize_lines(lines))
                ocr_texts = [l["text"] for l in lines if not l.get("superscript_part_of")]
                ocr = count_prices(ocr_texts)
                page_text += " " + " ".join(ocr_texts)
                if ocr > count:
                    count, method = ocr, "schnell_ocr"
            except Exception as exc:  # OCR nicht verfügbar: Textzählung bleibt maßgeblich
                method = "pdf_text; OCR nicht möglich: " + str(exc)[:120]
    from beschaffung.einordnung import classify
    kind = classify([page_text])
    if kind["art"] == "sonderprospekt":
        # Reise-/Tarif-/Spielwarenseite: Preise ja, aber kein normales Wochenangebot.
        count, method = 0, "sonderseite (" + str(kind["sonder"]) + " Reise/Tarif/Spielwaren-Begriffe)"
    cache[key] = {"preise": count, "methode": method, "retailer": page.get("retailer"), "art": kind, "textebene": True}
    _atomic(path, cache)
    return count


_TEXT_LAYER = {}


def _has_text_layer(document):
    """Hat der Prospekt auf irgendeiner Seite eine Textebene? Dann werden seine reinen Bildseiten nicht gewählt
    (0.9.3: Der Lidl-Prospekt ab 30.11. hat nur auf 6 von 78 Seiten Text; zwei gewählte Bildseiten ergaben nichts)."""
    key = (document.name, len(document))
    if key not in _TEXT_LAYER:
        _TEXT_LAYER[key] = any(len(document[i].get_text().strip()) >= 50 for i in range(len(document)))
    return _TEXT_LAYER[key]


def _usable_flyer_page(page):
    """Sonderprospekte und Bildfolgen ohne bekannte, ausreichende Auflösung nicht auswählen."""
    from beschaffung.abruf import flyer_relevant
    if not flyer_relevant(page.get("prospekt_url"), page.get("source_url")):
        return False
    if str(page.get("source_url", "")).startswith("bilder:") and page.get("bildhoehe", 0) < 1200:
        return False
    return True


def _flyer_kind(state, page, cache, fitz=None):
    """Prospektart eines archivierten PDFs am Inhalt (auch für vor dieser Prüfung archivierte Prospekte)."""
    from beschaffung.einordnung import classify
    sha = page["pdf_sha256"]
    if sha not in cache:
        texts = []
        if fitz is not None:
            try:
                with fitz.open(page["pdf_path"]) as document:
                    texts = [document[i].get_text() for i in range(min(len(document), 10))]
            except Exception:
                texts = []
        cache[sha] = classify(texts)
        _atomic(state / "prospektart.json", cache)
    return cache[sha]


def _week_pages(state, fitz=None):
    """Alle Seiten aus den Aufträgen der jüngsten zwei Abrufwochen; welcher Prospekt gilt, entscheidet danach prefer_week
    nach dem Gültigkeitsdatum. (Bis 0.9.5 nur die jüngste Abrufwoche: Die ab Montag gültigen Prospekte von EDEKA, PENNY,
    LIDL und REWE waren schon am Wochenende davor abgerufen worden und fehlten dann in der Auswahl.)
    0.9.36: Dazu ältere Aufträge (bis acht Abrufwochen) mit Prospekten, die in der jüngsten Abrufwoche noch gelten. ALDI
    und LIDL erscheinen zwei Wochen im Voraus; ab Montag fielen ihre Hauptseiten sonst aus der Auswahl."""
    kinds = _json(state / "prospektart.json", {})
    jobs = [_json(p) for p in sorted((state / "auftraege").glob("*.json"))] if (state / "auftraege").is_dir() else []
    jobs = [j for j in jobs if isinstance(j, dict) and j.get("seiten")]
    if not jobs:
        return None
    weeks = sorted({j["woche"] for j in jobs})
    week = weeks[-1]
    monday = datetime.date.fromisocalendar(int(week[:4]), int(week[-2:]), 1).isoformat()
    # Seitenbilder, deren Original-PDF später doch noch geladen wurde (0.9.35)
    archived = (_json(state / "archiv" / "index.json", {}) or {}).get("pdfs") or {}
    replaced = {sha for sha, item in archived.items() if item.get("ersetzt_durch") in archived}
    pages, seen = [], set()
    for job in jobs:
        if job["woche"] not in weeks[-8:]:
            continue
        for page in job["seiten"]:
            key = (page["pdf_sha256"], page["pdf_page_1based"])
            if key[0] in replaced:
                continue
            from beschaffung.einordnung import acceptable
            from beschaffung.woche import fix_year
            page = fix_year(page, job["woche"])
            if job["woche"] not in weeks[-2:] and (page.get("valid_to") or "") < monday:
                continue
            if not _usable_flyer_page(page) or not acceptable(_flyer_kind(state, page, kinds, fitz)):
                continue
            if key not in seen and Path(page["pdf_path"]).is_file():
                seen.add(key)
                pages.append(page)
    return {"id": week + "-" + _sha(json.dumps(sorted(seen)).encode())[:10], "woche": week, "seiten": pages}


def selection_choice(config, env=None):
    """Seitenauswahl aus quellen.json/quellen-eigene.json; AF_ALLE_SEITEN=1 im Startblock wertet alle Angebotsseiten der
    Woche aus (0.9.8), ohne eine Datei zu bearbeiten."""
    env = os.environ if env is None else env
    choice = dict(config.get("auswahl", {}))
    if env.get("AF_ALLE_SEITEN") == "1":
        choice["modus"] = "alle"
    return choice


def prefer_week(pages, today):
    """Je Händler nur die Prospekte der passendsten Woche: laufend (heute gültig) vor der Folgewoche vor einem Prospekt,
    der heute endet (Samstagabend: die Angebote ab Montag sind nützlicher), vor abgelaufenen. Seiten ohne Datum gelten
    als laufend."""
    def rank(p):
        start, end = p.get("valid_from") or "", p.get("valid_to") or "9999"
        if start <= today <= end:
            return 2 if end == today else 0
        return 1 if start > today else 3
    best, latest, nearest = {}, {}, {}
    for p in pages:
        best[p["retailer"]] = min(best.get(p["retailer"], 9), rank(p))
        if rank(p) == 3:
            latest[p["retailer"]] = max(latest.get(p["retailer"], ""), p.get("valid_to") or "")
        if rank(p) == 1:  # Folgewoche: nur die nächste, nicht schon die übernächste (ALDI/Lidl veröffentlichen zwei Wochen)
            nearest[p["retailer"]] = min(nearest.get(p["retailer"], "9999"), p.get("valid_from") or "")
    return [p for p in pages if rank(p) == best[p["retailer"]] and (rank(p) != 3 or (p.get("valid_to") or "") == latest[p["retailer"]])
            and (rank(p) != 1 or (p.get("valid_from") or "") == nearest[p["retailer"]])]


def target_pages(pages, today, only_valid=False):
    """Seiten der passenden Prospektwoche (prefer_week). only_valid (Wochenlauf, 0.9.14): abgelaufene Prospekte nie –
    sonst stünde sonntags für einen Händler ohne neuen Prospekt noch die Vorwoche in der Tabelle."""
    if only_valid:
        pages = [p for p in pages if (p.get("valid_to") or "9999") >= today]
    return prefer_week(pages, today) if pages else []


def zielprospekte(state, today, fitz=None):
    """Prüfsummen der Prospekte, die für den Stichtag (Wochenlauf: Montag der Zielwoche) gelten."""
    job = _week_pages(Path(state), fitz)
    return sorted({p["pdf_sha256"] for p in target_pages(job["seiten"], today, True)}) if job else []


def prepare_weekly_sources(code_root, state, progress=None, fetch=None, engine_factory=None, render=True):
    """Ruft aktuelle Prospekte selbst ab, wählt Seiten aus und friert die Auswahl ein.

    Liefert dasselbe Format wie prepare_sources oder None, wenn kein Abruf eine
    verwendbare neue Seite ergab (dann greift der bisherige Rückfallweg).
    render=False (0.9.14): Seitenbilder nicht rendern – die Angebotstabelle liest die PDF-Textebene direkt; Bilder braucht
    nur der OCR-Weg für reine Bildprospekte (dann erneut mit render=True aufrufen).
    AF_ABRUF_ERLEDIGT=1: der Wochenlauf hat gerade abgerufen; dessen Ergebnis wird verwendet statt neu abzurufen.
    """
    code_root, state = Path(code_root).resolve(), Path(state).resolve()
    plan = _load_weekly(state)
    if plan is None and os.environ.get("AF_OHNE_ABRUF") == "1":
        return None
    if plan is None:
        sys.path.insert(0, str(code_root))
        from beschaffung import woche
        config = woche.load_config(state, code_root / "beschaffung" / "quellen.json")
        if fetch is None and os.environ.get("AF_ABRUF_ERLEDIGT") == "1":
            fetch = lambda st, log=None: _json(Path(st) / "archiv" / "letzter-abruf.json", {}) or {}  # noqa: E731
        _emit(progress, "Aktuelle Prospekte der Händler selbstständig abrufen")
        report = (fetch or woche.run)(state, log=lambda text: _emit(progress, text))
        fitz_density = _fitz(code_root, state, progress)
        job = _week_pages(state, fitz_density)
        if not job:
            _emit(progress, "Kein neuer Prospekt abrufbar · Abrufprotokoll in archiv/letzter-abruf.json",
                  weekly_fetch={r: e["status"] for r, e in report.get("haendler", {}).items()})
            return None
        today = (os.environ.get("AF_HEUTE") or datetime.date.today().isoformat())[:10]
        job = dict(job, seiten=target_pages(job["seiten"], today, os.environ.get("AF_WOCHENLAUF") == "1"))
        if not job["seiten"]:
            _emit(progress, "Noch kein Prospekt für die Woche ab " + today)
            return None
        used = {(p["pdf_sha256"], p["pdf_page_1based"]) for p in _json(state / "verwendete-seiten.json", [])}
        choice = selection_choice(config)
        if choice.get("modus") == "alle":
            used = set()  # vollständige Wochentabelle: auch schon in Stichproben verwendete Seiten
        if engine_factory is None:
            holder = {}

            def engine_factory():
                if "engine" not in holder:
                    from autonomy.refine import make_runtime
                    holder["engine"] = make_runtime(code_root, state)
                return holder["engine"]
        cache = _json(state / "angebotsdichte.json", {})
        notes = []

        def density(page):
            _emit(progress, f"Angebotsseiten suchen · {page['retailer']} Seite {page['pdf_page_1based']}")
            return offer_density(fitz_density, page, state, engine_factory, cache)
        pages = woche.select(job, choice.get("modus", "stichprobe"), choice.get("seiten_je_haendler", 3), used,
                             density=density if choice.get("nur_angebotsseiten", True) else None,
                             min_prices=choice.get("mindestpreise_je_seite", woche.MIN_PRICES), log=notes.append)
        for note in notes:
            _emit(progress, note)
        if not pages:
            _emit(progress, "Keine unbenutzten Angebotsseiten in den abgerufenen Prospekten · " + " | ".join(notes))
            return None
        plan = {"mode": "weekly_download", "job_id": job["id"], "week": job["woche"], "selection_frozen_before_inference": True,
                "selection_method": choice.get("modus", "stichprobe"), "pages": pages, "selection_notes": notes,
                "retailers": sorted({p["retailer"] for p in pages}), "allow_network": True}
        plan["plan_id"] = _selected_digest(plan)
        _atomic(state / "selected-sources-plan.json", plan)
        _emit(progress, f"{len(pages)} neue Seiten von {len(plan['retailers'])} Händlern ausgewählt und eingefroren", done=0, total=len(pages))
    if not render:
        return {"pages": [], "unrendered": True, "plan_id": plan["plan_id"], "mode": "weekly_download",
                "selected_plan_path": str(state / "selected-sources-plan.json"),
                "source_inventory": {"job_id": plan["job_id"], "week": plan["week"]}}
    fitz = _fitz(code_root, state, progress)
    output = state / "work/inputs"
    output.mkdir(parents=True, exist_ok=True)
    previous = {(p.get("original_pdf_sha256"), p.get("page")): p for p in _json(output / "input.json", []) if isinstance(p, dict)}
    results = []
    for i, page in enumerate(plan["pages"], 1):
        _emit(progress, f"Neue Seite rendern · {page['retailer']} {page['pdf_page_1based']} · {i}/{len(plan['pages'])}", done=i - 1, total=len(plan["pages"]))
        existing = previous.get((page["pdf_sha256"], page["pdf_page_1based"]))
        if existing and existing.get("file") == f"seite-{i}.jpg" and (output / existing["file"]).is_file() and _sha((output / existing["file"]).read_bytes()) == existing["sha256"]:
            results.append(existing)
            continue
        meta = {"valid_from": page.get("valid_from"), "valid_to": page.get("valid_to"), "source_url": page.get("source_url"),
                "brochure_id": page["pdf_sha256"][:32], "region_id": "wochenabruf"}
        entry, jpeg, single = _render_one(fitz, page["pdf_path"], page["pdf_sha256"], page["pdf_page_1based"], i, page["retailer"], meta, plan["plan_id"])
        _write(output / entry["file"], jpeg)
        _write(output / entry["pdf_file"], single)
        results.append(entry)
    _atomic(output / "input.json", results)
    return {"pages": results, "inputs_dir": str(output), "input_json": str(output / "input.json"), "plan_id": plan["plan_id"],
            "mode": "weekly_download", "selected_plan_path": str(state / "selected-sources-plan.json"),
            "source_inventory": {"job_id": plan["job_id"], "week": plan["week"]}}
