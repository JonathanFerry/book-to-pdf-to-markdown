"""A job and an OCR result are reused only for the same request.

Registration: the preserved copy of a PDF and its rescan are two jobs, in either order, and repeating
either returns it. OCR: a cached result is reused for the same image, languages and options, and read
again when the languages change. Vision is replaced by a fake; all files are generated.
"""

from __future__ import annotations

import argparse
from unittest import mock

from PIL import Image

from bookcap import cli, library, ocr
from bookcap.util import BookcapError, NeedsIntervention, atomic_write_json, sha256_file
from tests.helpers import TempWorkspace


class RescanIdentity(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.pdf = self.tmp / "demo.pdf"
        Image.new("RGB", (160, 240), "white").save(self.pdf, "PDF")
        self.src = {"title": "Demo", "type": "pdf", "path": str(self.pdf)}
        self.digest = sha256_file(self.pdf)

    def check_pair(self, first_rescan: bool):
        a, created_a = library.register(self.cfg, self.src, {"rescan": first_rescan})
        b, created_b = library.register(self.cfg, self.src, {"rescan": not first_rescan})
        self.assertTrue(created_a and created_b)
        self.assertNotEqual(a.book_id, b.book_id)
        self.assertNotEqual(a.root, b.root)
        for mode, expected in ((first_rescan, a), (not first_rescan, b), (first_rescan, a)):
            same, created = library.register(self.cfg, self.src, {"rescan": mode})
            self.assertFalse(created)
            self.assertEqual(same.book_id, expected.book_id)
        self.assertEqual(len(library.all_books(self.cfg)), 2)
        self.assertEqual(sha256_file(self.pdf), self.digest)  # the original is untouched

    def test_preserve_then_rescan(self):
        self.check_pair(first_rescan=False)

    def test_rescan_then_preserve(self):
        self.check_pair(first_rescan=True)

    def test_existing_ids_are_kept(self):
        original, _ = library.register(self.cfg, self.src)
        self.assertNotIn("rescan", original.book_id)
        scan, _ = library.register(self.cfg, self.src, {"rescan": True})
        self.assertTrue(scan.book_id.endswith("-rescan"))
        reopened = library.resolve(self.cfg, original.book_id)
        self.assertEqual(reopened.root, original.root)

    def test_taken_folder_name_gets_a_suffix(self):
        """Another file whose digest starts the same (or a stray manifest) never blocks registration."""
        first, _ = library.register(self.cfg, self.src)
        other = self.tmp / "other.pdf"
        Image.new("RGB", (160, 240), "black").save(other, "PDF")
        fp = library.fingerprint({"type": "pdf", "path": str(other)})
        taken = self.cfg.books_dir / f"demo-{fp.split(':', 1)[1][:8]}"
        taken.mkdir(parents=True)
        (taken / "manifest.json").write_text("{}")  # unreadable: skipped by all_books, name still taken
        b, created = library.register(self.cfg, {"title": "Demo", "type": "pdf", "path": str(other)})
        self.assertTrue(created)
        self.assertEqual(b.book_id, taken.name + "-2")
        self.assertNotEqual(b.book_id, first.book_id)

    def test_conflicting_options_are_reported_not_dropped(self):
        library.register(self.cfg, self.src, {"rescan": True})
        with self.assertRaises(BookcapError) as cm:
            library.register(self.cfg, self.src, {"rescan": True, "clean_scan": True})
        self.assertIn("clean_scan", str(cm.exception))
        photos = self.tmp / "photos"
        photos.mkdir()
        Image.new("RGB", (40, 60), "white").save(photos / "p1.jpg")
        psrc = {"title": "Pics", "type": "photos", "path": str(photos)}
        library.register(self.cfg, psrc, {"expected_printed_range": [1, 10]})
        self.assertFalse(library.register(self.cfg, psrc, {"expected_printed_range": [1, 10]})[1])
        with self.assertRaises(BookcapError):
            library.register(self.cfg, psrc, {"expected_printed_range": [1, 12]})


class OCRCacheKey(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.image = self.tmp / "page.png"
        Image.new("L", (160, 240), 255).save(self.image)
        self.cache = self.tmp / "cache"
        self.calls = []

        def fake(jobs, languages, timeout):
            self.calls.append(languages)
            for _, out in jobs:
                atomic_write_json(out, {"languages": ocr.language_list(languages), "lines": []})
            return [{"ok": True} for _ in jobs]

        p = mock.patch.object(ocr.native, "ocr_batch", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)

    def read(self, langs):
        return ocr.ocr_images([self.image], self.cache, langs)[self.image]

    def test_same_request_reuses_changed_language_reads_again(self):
        self.assertEqual(self.read("en-US")["languages"], ["en-US"])
        self.assertEqual(self.read("en-US")["languages"], ["en-US"])
        self.assertEqual(self.read("fr-FR")["languages"], ["fr-FR"])
        self.assertEqual(self.read("fr-FR")["languages"], ["fr-FR"])  # a second restart reuses it
        self.assertEqual(self.calls, ["en-US", "fr-FR"])

    def test_language_order_is_part_of_the_request(self):
        self.read("en-US,fr-FR")
        self.read("en-US, fr-FR")  # same list, other spacing
        self.read("fr-FR,en-US")
        self.assertEqual(self.calls, ["en-US,fr-FR", "fr-FR,en-US"])

    def test_old_cache_entry_is_reused_only_for_the_same_languages(self):
        sha = sha256_file(self.image)
        self.cache.mkdir()
        legacy = self.cache / f"{sha}.json"
        atomic_write_json(legacy, {"languages": ["en-US"], "lines": [], "from": "legacy"})
        self.assertEqual(self.read("en-US")["from"], "legacy")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.read("de-DE")["languages"], ["de-DE"])
        self.assertEqual(self.calls, ["de-DE"])
        self.assertTrue(legacy.exists())  # never deleted by a mismatch

    def test_old_entry_without_recorded_languages_is_not_trusted(self):
        self.cache.mkdir()
        atomic_write_json(self.cache / f"{sha256_file(self.image)}.json", {"lines": []})
        self.read("en-US")
        self.assertEqual(self.calls, ["en-US"])

    def test_key_ignores_worker_count(self):
        ocr.ocr_images([self.image], self.cache, "en-US", workers=1)
        ocr.ocr_images([self.image], self.cache, "en-US", workers=6)
        self.assertEqual(self.calls, ["en-US"])


class RedoPageAndSettings(TempWorkspace):
    def setUp(self):
        super().setUp()
        pdf = self.tmp / "demo.pdf"
        Image.new("RGB", (160, 240), "white").save(pdf, "PDF")
        self.book, _ = library.register(self.cfg, {"title": "Demo", "type": "pdf", "path": str(pdf)})

    def test_redo_page_removes_the_entry_for_the_file_ocr_reads(self):
        root = self.book.root
        display, ocr_input = root / "display.png", root / "ocr_input.png"
        Image.new("L", (160, 240), 255).save(display)
        Image.new("L", (160, 240), 0).save(ocr_input)
        atomic_write_json(
            root / "pages.json",
            {
                "route": "pdf",
                "pages": [{"index": 1, "image": "display.png", "ocr_image": "ocr_input.png", "ocr_kind": "vision"}],
            },
        )
        cache = root / "ocr" / "cache"
        keep = ocr.cached_ocr_path(cache, sha256_file(display), self.cfg.ocr_languages)
        drop = ocr.cached_ocr_path(cache, sha256_file(ocr_input), self.cfg.ocr_languages)
        for f in (keep, drop):
            atomic_write_json(f, {"lines": []})
        with mock.patch.object(cli, "cmd_run", return_value=0), mock.patch("builtins.print"):
            cli.cmd_redo_page(self.cfg, argparse.Namespace(book=self.book.book_id, page=1))
        self.assertFalse(drop.exists())
        self.assertTrue(keep.exists())

    def test_changed_languages_after_ocr_ask_for_a_redo(self):
        from bookcap.pipeline import Pipeline

        st = self.book.stage("ocr")
        st.update({"status": "done", "languages": "en-US"})
        self.book.save()
        self.cfg.ocr_languages = "fr-FR"
        pl = Pipeline(self.cfg, self.book)
        with self.assertRaises(NeedsIntervention) as cm:
            pl._check_ocr_settings()
        self.assertIn("redo", cm.exception.instructions)
        self.cfg.ocr_languages = "en-US"
        pl._check_ocr_settings()  # same languages: no stop

    def test_changed_languages_leave_a_finished_book_alone(self):
        """ocr_languages is workspace-wide: changing it for the next book paused every finished one."""
        from bookcap.pipeline import POST_OCR_STAGES, Pipeline

        self.book.stage("ocr").update({"status": "done", "languages": "en-US"})
        for s in POST_OCR_STAGES:
            self.book.stage(s)["status"] = "done"
        self.book.save()
        self.cfg.ocr_languages = "ru-RU,en-US"
        Pipeline(self.cfg, self.book)._check_ocr_settings()  # finished: no stop
        self.book.stage("text")["status"] = "pending"  # a stage after OCR still to run: it would mix languages
        with self.assertRaises(NeedsIntervention):
            Pipeline(self.cfg, self.book)._check_ocr_settings()
