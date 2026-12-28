"""Real miniature PDF fixtures exercise discovery, integrity, rendering and resume."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quellen as q

try:
    import pymupdf as fitz
except ImportError:
    import fitz


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pdf_bytes(retailer, count):
    with fitz.open() as document:
        for i in range(1, count + 1):
            rotated = retailer == "EDEKA" and i == 7
            page = document.new_page(width=120 if rotated else 80, height=80 if rotated else 120)
            page.insert_text((5, 15), f"{retailer} PAGE {i}", fontsize=6)
            if rotated:
                page.set_rotation(90)
        return document.tobytes(garbage=4, deflate=True, no_new_id=True)


class QuellenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals = {r: pdf_bytes(r, count) for r, count in q.EXPECTED_COUNTS.items()}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home, self.code, self.state = self.root / "home", self.root / "code", self.root / "state"
        self.home.mkdir(); self.code.mkdir()
        self.sources = [{"retailer": r, "sha256": sha(raw), "page_count": q.EXPECTED_COUNTS[r]} for r, raw in self.originals.items()]
        self.plan = {"sources": self.sources,
                     "pages": [{"retailer": r, "pdf_sha256": sha(self.originals[r]), "pdf_page_1based": n}
                               for r, indices in q.FIXED_PAGES.items() for n in indices],
                     "excluded_pages": [["PENNY", 12], ["REWE", 9], ["EDEKA", 5]],
                     "source_metadata": {r: {"source_url": f"https://example.org/{r}?page=1", "brochure_id": "test-" + r,
                                              "valid_from": "2026-11-16", "valid_to": "2026-11-21"} for r in self.originals},
                     "allow_network": False, "plan_id": "fixed-nine-source-test"}
        self.write_plan()
        self.home_patch = patch.object(q.Path, "home", return_value=self.home)
        self.home_patch.start()
        self.progress = []

    def tearDown(self):
        self.home_patch.stop()
        self.tmp.cleanup()

    def write_plan(self):
        (self.code / "quellenplan.json").write_text(json.dumps(self.plan))

    def place_sources(self):
        normal = self.home / "angebotsfinder-cache/data"
        hidden = self.home / ".angebotsfinder-pdfs"
        uploads = self.state / "uploads"
        for p in (normal, hidden, uploads):
            p.mkdir(parents=True, exist_ok=True)
        (normal / "penny.PDF").write_bytes(self.originals["PENNY"])
        (hidden / "opaque_cached_document").write_bytes(self.originals["REWE"])
        with zipfile.ZipFile(uploads / "source-upload.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("documents/edeka_without_extension", self.originals["EDEKA"])
            z.writestr("other.txt", "Not a PDF")

    def prepare(self):
        return q.prepare_sources(self.code, self.state, lambda text, **fields: self.progress.append((text, fields)))

    def test_real_nine_pages_from_pdf_extensionless_cache_and_zip(self):
        self.place_sources()
        before = {str(p.relative_to(self.home)): sha(p.read_bytes()) for p in self.home.rglob("*") if p.is_file()}
        result = self.prepare()
        self.assertEqual(len(result["pages"]), 9)
        self.assertEqual([(p["retailer"], p["page"]) for p in result["pages"]], [(r, n) for r, ns in q.FIXED_PAGES.items() for n in ns])
        self.assertEqual(set(result["source_paths"]), set(q.FIXED_PAGES))
        output = Path(result["inputs_dir"])
        self.assertEqual(output, self.state / "work/inputs")
        self.assertEqual(len(list(output.glob("*.jpg"))), 9)
        self.assertEqual(len({p["sha256"] for p in result["pages"]}), 9)
        for page in result["pages"]:
            raw = (output / page["file"]).read_bytes()
            self.assertEqual(sha(raw), page["sha256"])
            pix = fitz.Pixmap(raw)
            self.assertEqual((pix.width, pix.height), (page["width"], 3600))
            self.assertEqual(page["pdf_page_count"], q.EXPECTED_COUNTS[page["retailer"]])
            self.assertEqual(page["original_pdf_sha256"], sha(self.originals[page["retailer"]]))
            self.assertIn("page=" + str(page["page"]), page["source_url"])
            with fitz.open(output / page["pdf_file"]) as document:
                self.assertEqual(len(document), 1)
                self.assertIn(f"{page['retailer']} PAGE {page['page']}", document[0].get_text())
            self.assertTrue(page["native_pdf_lines"])
            for line in page["native_pdf_lines"]:
                self.assertEqual(line["engine"], "pdf_text")
                x0, y0, x1, y1 = line["box"]
                self.assertTrue(0 <= x0 < x1 <= page["width"])
                self.assertTrue(0 <= y0 < y1 <= page["height"])
        after = {str(p.relative_to(self.home)): sha(p.read_bytes()) for p in self.home.rglob("*") if p.is_file()}
        self.assertEqual(before, after, "Discovery must leave previous projects unchanged")
        self.assertTrue(any(fields.get("done") == 9 for text, fields in self.progress))

    def test_resume_reuses_integrity_checked_renderings(self):
        self.place_sources()
        first = self.prepare()
        hashes = [p["sha256"] for p in first["pages"]]
        with patch.object(q, "_native_lines", side_effect=AssertionError("Valid rendering should be reused")):
            second = self.prepare()
        self.assertEqual(hashes, [p["sha256"] for p in second["pages"]])

    def test_missing_originals_report_three_precise_sources_without_inference(self):
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        details = caught.exception.details
        self.assertEqual(details["state"], "waiting_for_sources")
        self.assertEqual({s["retailer"] for s in details["missing_sources"]}, set(q.FIXED_PAGES))
        self.assertFalse((self.state / "work/inputs/input.json").exists())
        self.assertTrue((self.state / "source_inventory.json").is_file())

    def test_same_hash_but_wrong_whole_document_page_count_is_rejected(self):
        self.place_sources()
        short = pdf_bytes("PENNY", 1)
        (self.home / "angebotsfinder-cache/data/penny.PDF").write_bytes(short)
        self.plan["sources"][0]["sha256"] = sha(short)
        for page in self.plan["pages"]:
            if page["retailer"] == "PENNY":
                page["pdf_sha256"] = sha(short)
        self.write_plan()
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        self.assertEqual([s["retailer"] for s in caught.exception.missing_sources], ["PENNY"])
        self.assertTrue(any("Originalumfang 1 statt 46" in e["error"] for e in caught.exception.details["scan"]["errors"]))

    def test_wrong_hash_does_not_substitute_old_single_page_or_other_pdf(self):
        self.place_sources()
        (self.home / "angebotsfinder-cache/data/penny.PDF").write_bytes(pdf_bytes("PENNY", 1))
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        self.assertEqual([s["retailer"] for s in caught.exception.missing_sources], ["PENNY"])

    def test_plan_cannot_relabel_an_old_page_as_a_new_page(self):
        self.plan["pages"][0]["pdf_page_1based"] = 12
        self.write_plan()
        with self.assertRaisesRegex(ValueError, "neun festgelegten"):
            self.prepare()

    def test_zip_traversal_member_is_neither_extracted_nor_accepted(self):
        self.place_sources()
        with zipfile.ZipFile(self.state / "uploads/source-upload.zip", "w") as z:
            z.writestr("../edeka.pdf", self.originals["EDEKA"])
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        self.assertEqual([s["retailer"] for s in caught.exception.missing_sources], ["EDEKA"])
        self.assertFalse((self.state / "edeka.pdf").exists())

    def test_project_symlinks_are_not_followed(self):
        project = self.home / "angebotsfinder-links"
        project.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        for retailer, raw in self.originals.items():
            p = outside / (retailer + ".pdf");p.write_bytes(raw)
            (project / p.name).symlink_to(p)
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        self.assertEqual(len(caught.exception.missing_sources), 3)

    def test_byte_budget_stops_reading_and_is_reported(self):
        self.place_sources()
        with patch.object(q, "MAX_BYTES", 1):
            with self.assertRaises(q.SourceUnavailable) as caught:
                self.prepare()
        self.assertTrue(caught.exception.details["scan"]["scan_limited"])
        self.assertLessEqual(caught.exception.details["scan"]["bytes_checked"], 1024)

    def test_observed_https_links_only_and_exact_hash_for_network_fallback(self):
        self.plan["allow_network"] = True
        self.write_plan()
        requested = []
        def fetch(url, limit):
            requested.append(url)
            for retailer in self.originals:
                page_url = f"https://example.org/{retailer}?page=1"
                pdf_url = f"https://cdn.example.org/original-{retailer}.pdf"
                if url == page_url:
                    return f'<a href="{pdf_url}">Original PDF</a><a href="http://bad.example/bad.pdf">x</a>'.encode(), url
                if url == pdf_url:
                    return self.originals[retailer], url
            raise AssertionError("The module invented an unobserved URL: " + url)
        with patch.object(q, "_url_bytes", side_effect=fetch):
            result = self.prepare()
        self.assertEqual(len(result["pages"]), 9)
        self.assertEqual(len(requested), 6)

    def test_fallback_download_with_other_hash_is_not_accepted(self):
        self.plan["allow_network"] = True
        self.write_plan()
        with patch.object(q, "_url_bytes", return_value=(pdf_bytes("WRONG", 1), "https://cdn.example.org/wrong.pdf")):
            with self.assertRaises(q.SourceUnavailable) as caught:
                self.prepare()
        self.assertEqual(len(caught.exception.missing_sources), 3)

    def test_pdf_dependency_install_is_binary_pinned_and_private(self):
        (self.code / "ocr").mkdir()
        (self.code / "ocr/pip.pyz").write_bytes(b"test-placeholder")
        self.state.mkdir()
        result = types.SimpleNamespace(returncode=0, stdout="installed")
        with patch.object(q, "_import_fitz", side_effect=[None, fitz]), patch.object(q.subprocess, "run", return_value=result) as run:
            self.assertIs(q._fitz(self.code, self.state, None), fitz)
        args = run.call_args.args[0]
        self.assertIn("PyMuPDF==1.26.6", args)
        self.assertIn("--only-binary=:all:", args)
        target = Path(args[args.index("--target") + 1])
        self.assertTrue(target.is_relative_to(self.state))
        self.assertNotIn("sudo", args)


class LinkParsing(unittest.TestCase):
    def test_html_and_json_pdf_urls_are_observed_and_deduplicated(self):
        raw = b'<a href="/a.pdf?x=1&amp;y=2">PDF</a><script>{"pdf_url":"https:\\/\\/cdn.example.org\\/b.pdf"}</script>'
        self.assertEqual(q._pdf_links(raw, "https://example.org/page"), ["https://example.org/a.pdf?x=1&y=2", "https://cdn.example.org/b.pdf"])

    def test_private_and_non_https_urls_are_rejected(self):
        for url in ("http://example.org/x.pdf", "https://192.168.178.120/x.pdf", "https://localhost/x.pdf", "file:///tmp/x.pdf"):
            with self.assertRaises(ValueError):
                q._https(url)


class UploadedSourceSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals = {r: pdf_bytes(r, count) for r, count in q.EXPECTED_COUNTS.items()}
    setUp = QuellenTests.setUp
    tearDown = QuellenTests.tearDown
    write_plan = QuellenTests.write_plan
    prepare = QuellenTests.prepare
    place_sources = QuellenTests.place_sources

    def upload(self, retailer, count, original_name=None, raw=None, filename=None):
        raw = pdf_bytes("NEW " + retailer, count) if raw is None else raw
        path = self.state / "uploads" / (filename or f"quelle-{sha(raw)[:24]}.pdf")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        path.with_suffix(".meta.json").write_text(json.dumps({"original_name": original_name or retailer + ".pdf", "sha256": sha(raw)}))
        return path

    def test_three_new_named_uploads_render_nine_pages_and_freeze_resume(self):
        for retailer, count in zip(q.FIXED_PAGES, (8, 9, 10)):
            self.upload(retailer, count)
        result = self.prepare()
        self.assertEqual(result["mode"], "uploaded_new_sources")
        self.assertEqual(len(result["pages"]), 9)
        path = Path(result["selected_plan_path"])
        frozen = path.read_bytes()
        plan = q.load_selected_plan(self.state)
        self.assertEqual(plan["mode"], "uploaded_new_sources")
        self.assertEqual(plan["plan_id"], result["plan_id"])
        self.assertTrue(plan["selection_frozen_before_inference"])
        self.assertEqual({s["page_count"] for s in plan["sources"]}, {8, 9, 10})
        self.assertEqual(len({p["original_pdf_sha256"] for p in result["pages"]}), 3)
        for retailer in q.FIXED_PAGES:
            own = [p for p in result["pages"] if p["retailer"] == retailer]
            self.assertEqual(len(own), 3)
            self.assertEqual(len({p["page"] for p in own}), 3)
            self.assertTrue(all(p["valid_from"] is None and p["valid_to"] is None and p["source_url"] is None for p in own))
        self.upload("PENNY", 11)
        for original in (self.state / "uploads").glob("*.pdf"):
            original.unlink()
        resumed = self.prepare()
        self.assertEqual(path.read_bytes(), frozen)
        self.assertEqual([p["sha256"] for p in resumed["pages"]], [p["sha256"] for p in result["pages"]])

    def test_unlabelled_or_ambiguous_names_do_not_guess_the_retailer(self):
        self.upload("PENNY", 8, original_name="PENNY-REWE.pdf")
        self.upload("REWE", 9)
        self.upload("EDEKA", 10)
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        self.assertEqual(caught.exception.details["uploaded_fallback"]["missing_upload_retailers"], ["PENNY"])
        self.assertFalse((self.state / "selected-sources-plan.json").exists())

    def test_known_original_cannot_be_relabelled_to_bypass_old_page_exclusions(self):
        self.upload("PENNY", 8)
        self.upload("REWE", 46, raw=self.originals["PENNY"])
        self.upload("EDEKA", 10)
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        fallback = caught.exception.details["uploaded_fallback"]
        self.assertEqual(fallback["missing_upload_retailers"], ["REWE"])
        self.assertTrue(any("bekannten Original-Händler PENNY" in e["error"] for e in fallback["scan"]["errors"]))

    def test_three_renamings_of_the_same_pdf_cannot_become_three_sources(self):
        raw = pdf_bytes("SAME", 8)
        for i, retailer in enumerate(q.FIXED_PAGES):
            self.upload(retailer, 8, raw=raw, filename=f"source-{i}.pdf")
        with self.assertRaises(q.SourceUnavailable) as caught:
            self.prepare()
        self.assertTrue(caught.exception.details["uploaded_fallback"]["duplicate_uploaded_sha256"])
        self.assertFalse((self.state / "selected-sources-plan.json").exists())

    def test_original_document_upload_excludes_all_previously_used_pages(self):
        self.plan["excluded_pages"] = [["PENNY", n] for n in (1, 6, 12, 23, 31)]
        self.write_plan()
        self.upload("PENNY", 46, raw=self.originals["PENNY"])
        self.upload("REWE", 9)
        self.upload("EDEKA", 10)
        result = self.prepare()
        self.assertEqual(result["mode"], "uploaded_new_sources")
        selected = {p["page"] for p in result["pages"] if p["retailer"] == "PENNY"}
        self.assertEqual(len(selected), 3)
        self.assertFalse(selected & {1, 6, 12, 23, 31})

    def test_all_three_pinned_originals_are_preferred_when_present(self):
        self.place_sources()
        for retailer, count in zip(q.FIXED_PAGES, (8, 9, 10)):
            self.upload(retailer, count)
        result = self.prepare()
        self.assertEqual(result["mode"], "pinned_original_sources")
        self.assertIsNone(result["selected_plan_path"])
        self.assertEqual({p["original_pdf_sha256"] for p in result["pages"]}, {sha(v) for v in self.originals.values()})

    def test_frozen_selection_cannot_be_silently_modified(self):
        for retailer, count in zip(q.FIXED_PAGES, (8, 9, 10)):
            self.upload(retailer, count)
        self.prepare()
        path = self.state / "selected-sources-plan.json"
        plan = json.loads(path.read_text())
        plan["pages"][0]["pdf_page_1based"] += 1
        path.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, "verändert"):
            self.prepare()


if __name__ == "__main__":
    unittest.main()


class Wochenwahl(unittest.TestCase):
    def test_prefer_week(self):
        from quellen import prefer_week
        pages = [{'retailer': 'A', 'valid_from': '2026-11-23', 'valid_to': '2026-11-28', 'n': 1},
                 {'retailer': 'A', 'valid_from': '2026-11-30', 'valid_to': '2026-12-05', 'n': 2},
                 {'retailer': 'B', 'valid_from': '2026-11-23', 'valid_to': '2026-11-29', 'n': 3},
                 {'retailer': 'B', 'valid_from': '2026-11-30', 'valid_to': '2026-12-05', 'n': 4},
                 {'retailer': 'C', 'valid_from': '2026-11-16', 'valid_to': '2026-11-21', 'n': 5},
                 {'retailer': 'C', 'valid_from': '2026-11-23', 'valid_to': '2026-11-28', 'n': 6},
                 {'retailer': 'A', 'valid_from': '2026-12-07', 'valid_to': '2026-12-12', 'n': 7}]  # übernächste Woche
        pick = lambda today: sorted(p['n'] for p in prefer_week(pages, today))
        self.assertEqual(pick('2026-11-25'), [1, 3, 6])      # mitten in der Woche: laufende Prospekte
        self.assertEqual(pick('2026-11-28'), [2, 3, 6])      # Samstag: A endet heute -> Folgewoche; C hat keine Folgewoche
        self.assertEqual(pick('2026-11-29'), [2, 4, 6])      # Sonntag: B endet heute -> Folgewoche; C nur der jüngste abgelaufene


class ZweiWochenImVoraus(unittest.TestCase):
    """0.9.36: 28.12., ein von Hand gestarteter Wochenlauf am Montag: Die Hauptprospekte von ALDI und LIDL waren schon in KW51
    abgerufen und fielen aus der Auswahl, sobald es Aufträge aus KW53 gab (LIDL 338 -> 61 Angebote)."""

    def test_noch_gueltige_prospekte_aelterer_abrufwochen_zaehlen(self):
        import quellen
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / 'auftraege').mkdir()
            (state / 'x.pdf').write_bytes(b'%PDF-')
            seite = lambda sha, bis, von='2026-12-28': {  # noqa: E731
                'retailer': 'ALDI_NORD', 'pdf_sha256': sha, 'pdf_page_1based': 1, 'pdf_path': str(state / 'x.pdf'),
                'valid_from': von, 'valid_to': bis, 'source_url': 'https://x/' + sha}
            jobs = {'2026-KW51': [seite('haupt', '2027-01-02'), seite('alt', '2026-12-19', '2026-12-14'), seite('ohne', None, None),
                                  seite('jahr', '2026-01-02', '2025-12-28')],
                    '2026-KW52': [seite('nachtrag', '2027-01-02')]}
            schreiben = lambda: [(state / 'auftraege' / (w + '-a.json')).write_text(json.dumps({'woche': w, 'seiten': s}))  # noqa: E731
                                 for w, s in jobs.items()]
            (state / 'prospektart.json').write_text(json.dumps(
                {s: {'art': 'wochenprospekt', 'zeichen': 900} for s in ('haupt', 'alt', 'ohne', 'jahr', 'nachtrag', 'neu')}))
            auswahl = lambda: {p['pdf_sha256'] for p in quellen._week_pages(state)['seiten']}  # noqa: E731
            schreiben()
            self.assertEqual(quellen.zielprospekte(state, '2026-12-28'), ['haupt', 'jahr', 'nachtrag', 'ohne'])
            jobs['2026-KW53'] = [seite('neu', '2027-01-02')]  # Montag: erster Abruf der neuen Kalenderwoche
            schreiben()
            self.assertEqual(auswahl(), {'haupt', 'jahr', 'nachtrag', 'neu'}, 'gültige bleiben, abgelaufene und undatierte nicht')


class Jahreswechsel(unittest.TestCase):
    """0.9.34: ALDI „28.12. – 2.1.“ galt am 28.12.2026 als 2025/26, war damit abgelaufen und fehlte in KW53 ganz."""

    def test_jahr_ohne_jahreszahl(self):
        import datetime as d
        from beschaffung.woche import validity
        for text, heute, soll in (
                ('Angebote ab Montag 28.12. bis Samstag, 2.1.', d.date(2026, 12, 28), ('2026-12-28', '2027-01-02')),
                ('gültig vom 28.12. bis 2.1.', d.date(2027, 1, 2), ('2026-12-28', '2027-01-02')),
                ('gültig vom 4.1. bis 9.1.', d.date(2026, 12, 30), ('2027-01-04', '2027-01-09')),
                ('gültig vom 24.11. bis 29.11.2026', d.date(2026, 11, 20), ('2026-11-24', '2026-11-29'))):
            self.assertEqual(validity(text, heute), soll, text)

    def test_falsch_gespeicherte_prospekte_werden_berichtigt(self):
        from beschaffung.woche import fix_year
        self.assertEqual(fix_year({'n': 1, 'valid_from': '2025-12-28', 'valid_to': '2026-01-02'}, '2026-KW53'),
                         {'n': 1, 'valid_from': '2026-12-28', 'valid_to': '2027-01-02'})
        for seite in ({'valid_from': '2026-12-21', 'valid_to': '2026-12-26'}, {'valid_from': None, 'valid_to': None}, {}):
            self.assertEqual(fix_year(seite, '2026-KW53'), seite)


class BildseiteOhneTextebene(unittest.TestCase):
    def test_image_only_page_in_text_flyer_is_not_selected(self):
        import fitz
        from quellen import offer_density
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            doc = fitz.open()
            for i in range(4):
                page = doc.new_page(width=400, height=600)
                if i != 2:  # Seite 3: nur ein Bild (Vollbildwerbung)
                    for y in range(60, 560, 40):
                        page.insert_text((30, y), f'Artikel {y} je 500 g 1 kg = 3,98 1.99', fontsize=9)
                else:
                    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 40), 0)
                    pix.clear_with(200)
                    page.insert_image(page.rect, pixmap=pix)
            path = state / 'p.pdf'
            doc.save(path)
            pages = [{'pdf_path': str(path), 'pdf_sha256': 'x', 'pdf_page_1based': n, 'retailer': 'LIDL'} for n in (2, 3)]
            cache = {'x:3': {'preise': 14, 'methode': 'schnell_ocr'}}  # Eintrag aus 0.9.0
            self.assertGreater(offer_density(fitz, pages[0], state, None, cache), 0)
            self.assertEqual(offer_density(fitz, pages[1], state, None, cache), 0)
            self.assertEqual(cache['x:3']['methode'], 'bildseite_ohne_textebene')
