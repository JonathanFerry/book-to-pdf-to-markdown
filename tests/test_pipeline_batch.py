"""Photo route, whole-pipeline idempotency and resume, batch queue, manifest
durability and the leak guard."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from PIL import Image, ImageFilter

from bookcap import cli as cli_mod, library, native, ocr as ocr_mod
from bookcap.capture.sim import Faults, SimCrash, SimReader, make_text_screens
from bookcap.manifest import Book
from bookcap.pipeline import Pipeline
from bookcap.queue import Runner, add_batch
from bookcap.util import BookcapError, TransientError, append_jsonl, atomic_write_json, read_jsonl, repair_jsonl_tail
from tests.helpers import TempWorkspace, book_pages, cer
from tests.test_ocr_pdf import make_text_pdf

MAC = native.is_macos()
REPO = Path(__file__).resolve().parent.parent


def save_photo(im: Image.Image, path: Path, when: str | None, orientation: int = 1) -> None:
    """Write a JPEG 'camera photo' with EXIF capture time and orientation."""
    if orientation == 6:  # camera stored the pixels rotated; tag says rotate 90° CW to display
        im = im.transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[0x0112] = orientation
    if when:
        exif.get_ifd(0x8769)[0x9003] = when
    im.convert("RGB").save(path, format="JPEG", quality=88, exif=exif)


@unittest.skipUnless(MAC, "needs macOS Vision")
class TestPhotos(TempWorkspace):
    def make_photos(self, missing: set[int] = frozenset(), dup: int | None = None) -> tuple[Path, list[str]]:
        imgs, texts = book_pages(8, first_number=11)
        src = self.tmp / "photos"
        src.mkdir()
        # Shuffled file names and capture times that disagree with reading order: page 4 was
        # re-shot at the end; page 6 is rotated by the camera (EXIF 6); pages 7-8 are one spread.
        shots = [0, 1, 2, 4, 5, 3]
        t = 0
        names = []
        for k, i in enumerate(shots):
            if i in missing:
                continue
            name = f"IMG_{9 - k:04d}.JPG"
            save_photo(imgs[i], src / name, f"2026:11:20 10:{t:02d}:00", orientation=6 if i == 5 else 1)
            names.append(name)
            t += 1
        spread = Image.new("L", (2600, 1754), 252)
        spread.paste(imgs[6], (0, 0))
        spread.paste(imgs[7], (1360, 0))
        save_photo(spread, src / "IMG_0100.JPG", f"2026:11:20 10:{t:02d}:00")
        if dup is not None:
            save_photo(imgs[dup].filter(ImageFilter.GaussianBlur(1.2)), src / "IMG_0200.JPG", "2026:11:20 11:00:00")
        return src, texts

    def run_book(self, src: Path, **opts):
        b, _ = library.register(
            self.cfg, {"type": "photos", "path": str(src), "title": "Photo Book", "author": "A"}, opts
        )
        st = Pipeline(self.cfg, b, log=lambda s: None).run()
        return b, st

    def test_15_photo_order_rotation_spread_duplicate(self):
        """15. Wrong file-name and capture-time order, a camera-rotated photo, a two-page spread and a
        duplicate re-shot page: order is recovered from printed page numbers (disagreements reported),
        the rotation is applied, the spread is split, the duplicate is dropped and recorded, and with
        the expected printed range given the book verifies and produces a searchable PDF."""
        src, texts = self.make_photos(dup=2)
        b, st = self.run_book(src, expected_printed_range=[11, 18])
        idx = json.loads((b.root / "pages.json").read_text())
        printed = [p.get("printed") for p in idx["pages"]]
        self.assertEqual(printed, [str(n) for n in range(11, 19)])
        self.assertEqual(idx["order_method"], "printed_page_numbers")
        self.assertTrue(idx["disagreements"])
        self.assertTrue(idx["duplicates"])
        self.assertEqual(st, "PDF_READY", b.m["validation"])
        self.assertTrue((b.output_dir / "order-preview.html").exists())
        from bookcap import pdfverify

        pages = pdfverify.pdftotext_pages(Path(b.m["artifacts"]["searchable_pdf"]["path"]))
        for i, (t, g) in enumerate(zip(texts, pages, strict=False)):
            self.assertLess(cer(f"TEST BOOK {t} {11 + i}", g), 0.03, f"page {i}")

    def test_15b_missing_photo_is_detected(self):
        """15b. A missing page photo shows up as a printed-page gap: NEEDS_REVIEW, never complete."""
        src, _ = self.make_photos(missing={3})
        b, st = self.run_book(src, expected_printed_range=[11, 18])
        self.assertEqual(st, "NEEDS_REVIEW")
        self.assertTrue(any("gap" in x for x in b.m["validation"]["blocking"]))
        self.assertIn("failed", b.m["validation"]["completeness"])

    def test_15c_without_expected_range_needs_review(self):
        """15c. Without a stated first/last page the ends of the book cannot be proven: NEEDS_REVIEW."""
        src, _ = self.make_photos()
        b, st = self.run_book(src)
        self.assertEqual(st, "NEEDS_REVIEW")
        self.assertEqual(b.m["validation"]["completeness"], "heuristic")


class SimFactory:
    """Keeps one simulated reader per book across pipeline runs (the app outlives the process)."""

    def __init__(self, n=6, faults=None):
        self.n, self.faults, self.sims = n, faults, {}

    def __call__(self, book):
        if book.book_id not in self.sims:
            screens, _ = make_text_screens(self.n, size=(900, 1200), seed=zlib.crc32(book.book_id.encode()) % 1000)
            self.sims[book.book_id] = SimReader(screens, self.faults() if self.faults else Faults())
        return self.sims[book.book_id]


@unittest.skipUnless(MAC, "needs macOS Vision")
class TestPipeline(TempWorkspace):
    def sim_book(self, title="Sim", n=6):
        b, _ = library.register(self.cfg, {"type": "sim", "title": title, "author": "T", "n": n})
        return b

    def test_end_recheck_confirms_a_real_end_and_changes_nothing(self):
        fac = SimFactory()
        b = self.sim_book()
        self.assertEqual(Pipeline(self.cfg, b, lambda s: None, fac).run(), "PDF_READY")
        attempts = {k: v.get("attempts") for k, v in b.m["stages"].items()}
        pdf_sha = b.m["artifacts"]["searchable_pdf"]["sha256"]
        self.assertEqual(Pipeline(self.cfg, b, lambda s: None, fac).recheck_end(), "confirmed")
        b.load()
        self.assertEqual(b.state, "PDF_READY")
        self.assertEqual({k: v.get("attempts") for k, v in b.m["stages"].items()}, attempts)
        self.assertEqual(b.m["artifacts"]["searchable_pdf"]["sha256"], pdf_sha)
        self.assertEqual(b.m["capture"]["end_recheck"]["result"], "confirmed")

    def test_end_recheck_finds_pages_after_an_early_end_and_rebuilds(self):
        """A capture that ended early (the reader had ignored the presses): the re-check turns on from
        the last saved page, captures the rest and rebuilds the book from every screen."""
        fac = SimFactory(n=6)
        b = self.sim_book()
        self.assertEqual(Pipeline(self.cfg, b, lambda s: None, fac).run(), "PDF_READY")
        seed = zlib.crc32(b.book_id.encode()) % 1000
        longer, _ = make_text_screens(8, size=(900, 1200), seed=seed)
        fac.sims[b.book_id] = SimReader(longer, Faults(), start_index=5)
        self.assertEqual(Pipeline(self.cfg, b, lambda s: None, fac).recheck_end(), "more pages")
        b.load()
        self.assertEqual(b.state, "PDF_READY")
        self.assertEqual(len(read_jsonl(b.captures_journal)), 8)
        self.assertEqual(len(json.loads((b.root / "pages.json").read_text())["pages"]), 8)
        self.assertEqual(b.m["capture"]["end_recheck"]["result"], "more pages")

    def test_17_rerun_is_idempotent(self):
        """17. Running a finished book again does no work: no OCR call, no stage re-run, same
        artifacts. Deleting the PDF rebuilds only the PDF and what depends on it."""
        fac = SimFactory()
        b = self.sim_book()
        self.assertEqual(Pipeline(self.cfg, b, lambda s: None, fac).run(), "PDF_READY")
        attempts = {k: v["attempts"] for k, v in b.m["stages"].items()}
        pdf_sha = b.m["artifacts"]["searchable_pdf"]["sha256"]
        with mock.patch.object(ocr_mod.native, "ocr_batch", side_effect=AssertionError("OCR must not run")):
            self.assertEqual(Pipeline(self.cfg, b, lambda s: None, fac).run(), "PDF_READY")
            self.assertEqual({k: v["attempts"] for k, v in b.m["stages"].items()}, attempts)
            Path(b.m["artifacts"]["searchable_pdf"]["path"]).unlink()
            b.transition("PDF_READY", "test", force=True)
            st = Pipeline(self.cfg, b, lambda s: None, fac).run()
        self.assertEqual(st, "PDF_READY")
        self.assertEqual(b.m["artifacts"]["searchable_pdf"]["sha256"], pdf_sha)  # deterministic rebuild
        self.assertEqual(b.m["stages"]["acquire"]["attempts"], 1)

    def test_crash_during_capture_then_rerun_resumes(self):
        """A process killed mid-capture resumes from the journal on the next run, through the pipeline."""
        fac = SimFactory(n=10, faults=lambda: Faults(crash_at_press={9}))
        b = self.sim_book("Crashy", 10)
        with self.assertRaises(SimCrash):
            Pipeline(self.cfg, b, lambda s: None, fac).run()
        fac.sims[b.book_id].faults.crash_at_press.clear()
        b.load()
        self.assertEqual(b.state, "CAPTURING")
        self.assertEqual(Pipeline(self.cfg, b, lambda s: None, fac).run(), "PDF_READY")
        self.assertEqual(len(read_jsonl(b.captures_journal)), 10)

    def test_18_batch_with_one_failed_book(self):
        """18. A batch of four: one book has a corrupt source and fails; the others complete; the
        report and status files say exactly that. Rerunning skips the finished books."""
        good_pdf = self.tmp / "good.pdf"
        make_text_pdf(
            good_pdf,
            [f"Page {i}. This is a normal page of text with enough words to count as text." * 3 for i in range(3)],
        )
        bad_pdf = self.tmp / "bad.pdf"
        bad_pdf.write_bytes(b"%PDF-1.4\n%garbage that is not a valid document\n")
        batch = self.tmp / "batch.toml"
        batch.write_text(f'''[batch]
name = "t18"
approved = true

[[book]]
source = "pdf"
path = "{good_pdf}"
title = "Good PDF"
author = "A"

[[book]]
source = "pdf"
path = "{bad_pdf}"
title = "Broken PDF"
author = "B"
''')
        rep = add_batch(self.cfg, batch)
        sims = [self.sim_book(f"Sim {i}") for i in range(2)]
        ids = rep["added"] + [s.book_id for s in sims]
        fac = SimFactory()
        out = Runner(self.cfg, log=lambda s: None, driver_factory=fac, sleep=lambda s: None).run(ids, approved=True)
        states = out["results"]
        detail = {bid: library.resolve(self.cfg, bid).m["validation"].get("blocking") for bid in states}
        self.assertEqual(sorted(states.values()), ["FAILED", "PDF_READY", "PDF_READY", "PDF_READY"], detail)
        status = json.loads((self.cfg.home / "status.json").read_text())
        self.assertEqual(status["counts"].get("FAILED"), 1)
        self.assertIn("Waiting for you", (self.cfg.home / "status.md").read_text())
        again = Runner(self.cfg, log=lambda s: None, driver_factory=fac, sleep=lambda s: None).run(ids, approved=True)
        self.assertEqual(again["results"], {})
        self.assertEqual(len(again["skipped_already_done_or_held"]), 4)
        # every requested book has an outcome; the failed one needs attention, both times
        self.assertEqual(set(out["outcome"]), set(ids))
        self.assertEqual(len(out["needs_attention"]), 1)
        self.assertEqual(out["outcome"][out["needs_attention"][0]], "FAILED")
        self.assertEqual(set(again["outcome"]), set(ids))
        self.assertEqual(len(again["already_done"]), 3)
        self.assertEqual(list(again["held_before_run"].values()), ["FAILED"])
        self.assertEqual(again["needs_attention"], out["needs_attention"])

    def test_low_disk_defers_captures_and_batch_run_exits_1(self):
        """Captures not started for low disk space are reported as DEFERRED, never left out, and
        `batch run` exits 1 when any book needs attention, 0 when all are done."""
        import argparse

        sims = [self.sim_book(f"Sim {i}") for i in range(2)]
        ids = [s.book_id for s in sims]
        fac = SimFactory()
        with mock.patch("bookcap.config.free_disk_bytes", return_value=0):
            rep = Runner(self.cfg, log=lambda s: None, driver_factory=fac, sleep=lambda s: None).run(ids, approved=True)
        self.assertEqual(rep["outcome"], {i: "DEFERRED" for i in ids})
        self.assertEqual(rep["needs_attention"], sorted(ids))
        q = {"batches": {"b": {"books": ids, "approved": True}}}
        atomic_write_json(self.cfg.queue_dir / "batches.json", q)

        def runner(cfg, until):
            return Runner(cfg, until=until, log=lambda s: None, driver_factory=fac, sleep=lambda s: None)

        args = argparse.Namespace(name="b", until="SUMMARY_PENDING", approve=False)
        with (
            mock.patch("bookcap.config.free_disk_bytes", return_value=0),
            mock.patch.object(cli_mod, "Runner", runner),
            mock.patch.object(cli_mod, "_print"),
            mock.patch("sys.stderr"),
        ):
            self.assertEqual(cli_mod.cmd_batch_run(self.cfg, args), 1)
        with mock.patch.object(cli_mod, "Runner", runner), mock.patch.object(cli_mod, "_print"):
            self.assertEqual(cli_mod.cmd_batch_run(self.cfg, args), 0)

    def test_a_book_another_process_is_converting_is_reported_busy(self):
        """Two overlapping `batch run`s: the second found a book locked by the first, stopped with exit 2
        and wrote no report. Now that book's outcome is BUSY (needs attention, exit 1) and the rest run."""
        import argparse

        busy, free = self.sim_book("Busy"), self.sim_book("Free")
        ids = [busy.book_id, free.book_id]
        fac = SimFactory()
        atomic_write_json(self.cfg.queue_dir / "batches.json", {"batches": {"b": {"books": ids, "approved": True}}})

        def runner(cfg, until):
            return Runner(cfg, until=until, log=lambda s: None, driver_factory=fac, sleep=lambda s: None)

        with (
            Book(busy.root).locked(),
            mock.patch.object(cli_mod, "Runner", runner),
            mock.patch.object(cli_mod, "_print"),
        ):
            code = cli_mod.cmd_batch_run(self.cfg, argparse.Namespace(name="b", until=None, approve=False))
        self.assertEqual(code, 1)
        rep = json.loads((self.cfg.queue_dir / "last_run.json").read_text())
        self.assertEqual(rep["outcome"], {busy.book_id: "BUSY", free.book_id: "PDF_READY"})
        self.assertEqual(rep["needs_attention"], [busy.book_id])
        self.assertEqual(library.resolve(self.cfg, busy.book_id).state, "PENDING")  # untouched

    def test_a_capture_waiting_for_the_screen_says_so(self):
        """Another process capturing a different book on screen (the workspace's GUI lock) was reported as
        "another bookcap process was working on this book". The outcome (BUSY) was right; the reason now is."""
        import argparse
        import contextlib
        import io

        from bookcap.util import file_lock

        b = self.sim_book("Waits")
        fac = SimFactory()
        atomic_write_json(
            self.cfg.queue_dir / "batches.json", {"batches": {"g": {"books": [b.book_id], "approved": True}}}
        )

        def runner(cfg, until):
            return Runner(cfg, until=until, log=lambda s: None, driver_factory=fac, sleep=lambda s: None)

        err = io.StringIO()
        with (
            file_lock(self.cfg.gui_lock),
            mock.patch.object(cli_mod, "Runner", runner),
            mock.patch.object(cli_mod, "_print"),
            contextlib.redirect_stderr(err),
        ):
            code = cli_mod.cmd_batch_run(self.cfg, argparse.Namespace(name="g", until=None, approve=False))
        self.assertEqual(code, 1)
        rep = json.loads((self.cfg.queue_dir / "last_run.json").read_text())
        self.assertEqual(rep["outcome"], {b.book_id: "BUSY"})
        self.assertIn("capturing a book on screen", rep["busy"][b.book_id])
        self.assertIn("not run: another bookcap process is capturing a book on screen", err.getvalue())
        self.assertNotIn("was working on this book", err.getvalue())

    def test_regression_check_without_books_is_an_error_not_a_pass(self):
        from bookcap import regress

        with self.assertRaises(BookcapError) as cm:
            regress.run(self.cfg)
        self.assertIn("--set", str(cm.exception))
        (self.cfg.home / "regression").mkdir(parents=True)
        (self.cfg.home / "regression" / "books.json").write_text('{"books": []}')
        with self.assertRaises(BookcapError) as cm:
            regress.run(self.cfg)
        self.assertIn("empty", str(cm.exception))

    def test_batch_requires_approval_and_rejects_duplicates(self):
        """Batches never run unapproved; the same source twice in a batch is refused; registering an
        already-known source returns the existing book instead of a second job."""
        b = self.sim_book()
        with self.assertRaises(BookcapError):
            Runner(self.cfg, log=lambda s: None).run([b.book_id], approved=False)
        pdf = self.tmp / "x.pdf"
        make_text_pdf(pdf, ["Enough words on this page to be a page of text for the test." * 2])
        f = self.tmp / "dup.toml"
        f.write_text(
            f'[batch]\nname="d"\napproved=true\n[[book]]\nsource="pdf"\npath="{pdf}"\ntitle="X"\n'
            f'[[book]]\nsource="pdf"\npath="{pdf}"\ntitle="X again"\n'
        )
        with self.assertRaises(BookcapError):
            add_batch(self.cfg, f)
        b1, c1 = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "X"})
        b2, c2 = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "X"})
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(b1.book_id, b2.book_id)

    def test_transient_failures_retry_with_bounded_backoff(self):
        """Transient OCR failures are retried with exponential backoff (bounded), recorded in the
        manifest, and the book then completes; persistent ones end FAILED after max_retries."""
        b = self.sim_book("Flaky")
        fac = SimFactory()
        real = ocr_mod.ocr_images
        calls = {"n": 0}

        def flaky(*a, **k):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise TransientError("Vision busy")
            return real(*a, **k)

        sleeps = []
        with mock.patch.object(ocr_mod, "ocr_images", flaky):
            out = Runner(self.cfg, log=lambda s: None, driver_factory=fac, sleep=sleeps.append).run(
                [b.book_id], approved=True
            )
        self.assertEqual(out["results"][b.book_id], "PDF_READY")
        self.assertEqual(len(sleeps), 2)
        self.assertLess(sleeps[0], sleeps[1] * 1.01 + self.cfg.limits.backoff_base_s)
        self.assertTrue(all(s <= self.cfg.limits.backoff_max_s for s in sleeps))
        b.load()
        self.assertEqual(len(b.m["retries"]), 2)
        b2 = self.sim_book("Dead")
        with mock.patch.object(ocr_mod, "ocr_images", side_effect=TransientError("down")):
            out = Runner(self.cfg, log=lambda s: None, driver_factory=fac, sleep=lambda s: None).run(
                [b2.book_id], approved=True
            )
        self.assertEqual(out["results"][b2.book_id], "FAILED")


class TestManifest(TempWorkspace):
    def test_torn_journal_tail_is_dropped(self):
        p = self.tmp / "j.jsonl"
        for i in range(3):
            append_jsonl(p, {"seq": i})
        with open(p, "a") as f:
            f.write('{"seq": 3, "fi')
        self.assertEqual([r["seq"] for r in read_jsonl(p)], [0, 1, 2])

    def test_append_after_torn_tail_keeps_every_record(self):
        p = self.tmp / "torn.jsonl"
        append_jsonl(p, {"seq": 1})
        with open(p, "ab") as f:
            f.write(b'{"seq":')
        self.assertEqual(read_jsonl(p), [{"seq": 1}])
        self.assertEqual(p.read_bytes().count(b'{"seq":'), 2)  # reading changes nothing
        append_jsonl(p, {"seq": 2})
        append_jsonl(p, {"seq": 3})
        self.assertEqual([r["seq"] for r in read_jsonl(p)], [1, 2, 3])
        self.assertEqual((self.tmp / "torn.jsonl.torn").read_bytes(), b'{"seq":\n')

    def test_torn_tail_inside_a_multibyte_character(self):
        p = self.tmp / "utf8.jsonl"
        append_jsonl(p, {"t": "caf\u00e9"})
        with open(p, "ab") as f:
            f.write('{"t": "caf\u00e9'.encode("utf-8")[:-1])  # cut inside the 2-byte e-acute
        self.assertEqual(read_jsonl(p), [{"t": "caf\u00e9"}])
        append_jsonl(p, {"t": "x"})
        self.assertEqual(read_jsonl(p), [{"t": "caf\u00e9"}, {"t": "x"}])

    def test_whole_record_missing_its_newline_is_kept(self):
        p = self.tmp / "nl.jsonl"
        p.write_bytes(b'{"seq": 1}\n{"seq": 2}')
        append_jsonl(p, {"seq": 3})
        self.assertEqual([r["seq"] for r in read_jsonl(p)], [1, 2, 3])
        self.assertFalse((self.tmp / "nl.jsonl.torn").exists())

    def test_file_holding_only_a_torn_record(self):
        p = self.tmp / "only.jsonl"
        p.write_bytes(b'{"se')
        self.assertEqual(read_jsonl(p), [])
        append_jsonl(p, {"seq": 1})
        self.assertEqual(read_jsonl(p), [{"seq": 1}])

    def test_repeated_interruptions_and_repairs(self):
        p = self.tmp / "twice.jsonl"
        append_jsonl(p, {"seq": 1})
        for n, frag in ((2, b'{"seq": 9'), (3, b'{"s')):
            with open(p, "ab") as f:
                f.write(frag)
            self.assertEqual(repair_jsonl_tail(p)["action"], "quarantined")
            self.assertIsNone(repair_jsonl_tail(p))  # idempotent
            append_jsonl(p, {"seq": n})
        self.assertEqual([r["seq"] for r in read_jsonl(p)], [1, 2, 3])
        self.assertEqual((self.tmp / "twice.jsonl.torn").read_bytes().splitlines(), [b'{"seq": 9', b'{"s'])

    def test_damaged_record_before_the_tail_still_raises_after_repair(self):
        p = self.tmp / "mid.jsonl"
        p.write_bytes(b'{"a": 1}\nnot json\n{"a": 2}\n')
        self.assertIsNone(repair_jsonl_tail(p))
        with self.assertRaises(BookcapError):
            read_jsonl(p)

    def test_corrupt_middle_record_raises(self):
        p = self.tmp / "j2.jsonl"
        p.write_text('{"a":1}\nnot json\n{"a":2}\n{"a":3}\n')
        with self.assertRaises(BookcapError):
            read_jsonl(p)

    def test_atomic_write_leaves_no_partial_file(self):
        p = self.tmp / "m.json"
        atomic_write_json(p, {"ok": 1})
        with mock.patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            atomic_write_json(p, {"ok": 2})
        self.assertEqual(json.loads(p.read_text()), {"ok": 1})
        self.assertEqual([x.name for x in self.tmp.iterdir()], ["m.json"])

    def test_state_machine(self):
        b = Book.create(self.tmp / "sm", "sm", {"type": "sim"})
        with self.assertRaises(BookcapError):
            b.transition("PDF_READY")
        b.advance_to("OCR")
        b.pause("display asleep", "Wake it.")
        self.assertEqual(b.state, "PAUSED")
        self.assertTrue((b.root / "RECOVERY.md").exists())
        self.assertEqual(b.leave_hold("resumed"), "OCR")
        hist = [h["state"] for h in b.m["state_history"]]
        self.assertEqual(hist, ["PENDING", "CAPTURING", "OCR", "PAUSED", "OCR"])

    def test_second_process_cannot_work_on_same_book(self):
        b = Book.create(self.tmp / "lk", "lk", {"type": "sim"})
        with b.locked():
            code = (  # noqa: UP031
                "import sys; sys.path.insert(0, %r)\nfrom bookcap.manifest import Book\n"
                "from pathlib import Path\ntry:\n  b=Book.open(Path(%r))\n  b.locked().__enter__()\n  print('GOT')\n"
                "except Exception as e:\n  print('BLOCKED')"
            ) % (str(REPO), str(b.root))
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
        self.assertIn("BLOCKED", out)


class TestLeakGuard(TempWorkspace):
    def run_guard(self, files: dict[str, bytes], env_extra=None) -> tuple[int, str]:
        d = self.tmp / "repo"
        d.mkdir(exist_ok=True)
        names = []
        for n, data in files.items():
            p = d / n
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            names.append(n)
        env = dict(os.environ, BOOKCAP_HOME=str(self.tmp / "ws"))
        r = subprocess.run(
            [sys.executable, "-I", str(REPO / "tools/check_no_content.py"), "--paths", *names],
            cwd=d,
            capture_output=True,
            text=True,
            env=env,
        )
        return r.returncode, r.stderr + r.stdout

    def test_blocks_content_secrets_and_personal_strings(self):
        """The leak guard refuses PDFs, images, manifests, capture journals, tokens, denylisted
        strings and fingerprinted book text, and passes ordinary code."""
        code, _ = self.run_guard({"ok.py": b"print('hello')\n"})
        self.assertEqual(code, 0)
        for name, data in {
            "book.pdf": b"%PDF-1.4",
            "page.png": b"\x89PNG",
            "x/manifest.json": b"{}",
            "captures.jsonl": b"{}\n",
            "notes/Full Text - Something.md": b"text",
            "conf.py": b"TOKEN = 'ghp_" + b"a" * 36 + b"'\n",
        }.items():
            c, out = self.run_guard({name: data})
            self.assertEqual(c, 1, f"{name} should be refused: {out}")
        # docs/img/ may hold README screenshots, within a size cap; images elsewhere stay refused
        code, out = self.run_guard({"docs/img/demo.png": b"\x89PNG"})
        self.assertEqual(code, 0, out)
        code, _ = self.run_guard({"docs/img/big.png": b"\x89PNG" + b"0" * 2_000_000})
        self.assertEqual(code, 1)
        code, _ = self.run_guard({"docs/img/notes.pdf": b"%PDF-1.4"})
        self.assertEqual(code, 1)
        guard = self.tmp / "ws" / "leakguard"
        guard.mkdir(parents=True)
        (guard / "denylist.txt").write_text("someone@example.org\n")
        c, _ = self.run_guard({"readme.md": b"contact someone@example.org"})
        self.assertEqual(c, 1)
        book_text = " ".join(f"word{i % 97} sentence{i % 13} clause{i % 7}" for i in range(400))
        src = self.tmp / "books"
        src.mkdir()
        (src / "Full Text - B.md").write_text(book_text)
        subprocess.run(
            [sys.executable, "-I", str(REPO / "tools/check_no_content.py"), "--build-fingerprints", str(src)],
            env=dict(os.environ, BOOKCAP_HOME=str(self.tmp / "ws")),
            capture_output=True,
            check=True,
        )
        excerpt = " ".join(book_text.split()[300:600])
        c, out = self.run_guard({"docs/example.md": excerpt.encode()})
        self.assertEqual(c, 1, out)

    def test_reading_list_exports_are_refused_but_the_repos_own_config_is_not(self):
        for name in (
            "goodreads_library_export.csv",
            "reading.tsv",
            "highlights_export.json",
            "BookList.xls",
            "list.ods",
            "notes/highlights.jsonl",
        ):
            c, out = self.run_guard({name: b"Title,Author\nSome Book,A. Author\n"})
            self.assertEqual(c, 1, f"{name} should be refused: {out}")
        c, out = self.run_guard({".claude-plugin/plugin.json": b'{"name": "x"}\n'})
        self.assertEqual(c, 0, out)

    def test_reading_list_title_in_a_file_name_is_refused(self):
        guard = self.tmp / "ws" / "leakguard"
        guard.mkdir(parents=True)
        (guard / "titles.txt").write_text("The Invented Example Volume\n")
        for name in (
            "the-invented-example-volume notes.md",
            "the.invented.example.volume/notes.md",
            "docs/The Invented Example Volume.md",
        ):
            c, out = self.run_guard({name: b"chapter notes, nothing else\n"})
            self.assertEqual(c, 1, f"{name} should be refused: {out}")
            self.assertIn("the file name", out)
        self.assertEqual(self.run_guard({"docs/book-12 notes.md": b"chapter notes\n"})[0], 0)


class GuardedRepo(TempWorkspace):
    """A Git repository of its own to run the leak guard in."""

    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", "/dev/null")

    def git(self, *args) -> str:
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, files: dict[str, bytes] | None = None, remove: list[str] = (), msg: str = "change") -> str:
        for n, data in (files or {}).items():
            (self.repo / n).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / n).write_bytes(data)
            self.git("add", n)
        for n in remove:
            self.git("rm", "-q", n)
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def push(self, local: str, remote: str = "0" * 40, ref: str = "refs/heads/main") -> tuple[int, str]:
        line = f"{ref} {local} {ref} {remote}\n"
        r = subprocess.run(
            [sys.executable, "-I", str(REPO / "tools/check_no_content.py"), "--pre-push"],
            cwd=self.repo,
            input=line,
            capture_output=True,
            text=True,
            env=dict(os.environ, BOOKCAP_HOME=str(self.tmp / "ws")),
        )
        return r.returncode, r.stderr + r.stdout


class TestPrePushGuard(GuardedRepo):
    """The pre-push check reads the commits being pushed, not the working folder."""

    def test_file_added_then_removed_in_the_pushed_commits_is_refused(self):
        self.commit({"ok.py": b"print(1)\n"})
        self.commit({"book.pdf": b"%PDF-1.4"})
        tip = self.commit(remove=["book.pdf"])
        code, out = self.push(tip)  # new branch: every commit is outgoing
        self.assertEqual(code, 1, out)
        self.assertIn("book.pdf", out)

    def test_clean_commits_pass_and_only_new_commits_are_read(self):
        first = self.commit({"book.pdf": b"%PDF-1.4"})  # already on the remote
        self.commit(remove=["book.pdf"])
        tip = self.commit({"a.py": b"x = 1\n", "b.py": b"y = 2\n"})
        code, out = self.push(tip, remote=first)
        self.assertEqual(code, 0, out)
        self.assertIn("2 outgoing commit(s)", out)

    def test_secret_or_denylisted_string_in_a_pushed_message_is_refused(self):
        guard = self.tmp / "ws" / "leakguard"
        guard.mkdir(parents=True)
        (guard / "denylist.txt").write_text("private.person@example.org\n")
        tip = self.commit({"a.py": b"x = 1\n"}, msg="Fix upload for private.person@example.org")
        code, out = self.push(tip)
        self.assertEqual(code, 1, out)
        self.assertIn("denylisted", out)
        tip = self.commit(msg="Rotate " + "sk_" + "live_" + "x" * 30)
        code, out = self.push(tip, remote=self.git("rev-parse", "HEAD~1"))
        self.assertEqual(code, 1, out)
        self.assertIn("secret", out)

    def test_dirty_working_folder_does_not_matter(self):
        tip = self.commit({"a.py": b"x = 1\n"})
        (self.repo / "page.png").write_bytes(b"\x89PNG")  # untracked, never pushed
        self.assertEqual(self.push(tip)[0], 0)

    def test_branch_deletion_sends_nothing(self):
        self.commit({"book.pdf": b"%PDF-1.4"})
        line = f"(delete) {'0' * 40} refs/heads/old {self.git('rev-parse', 'HEAD')}"
        r = subprocess.run(
            [sys.executable, "-I", str(REPO / "tools/check_no_content.py"), "--pre-push"],
            cwd=self.repo,
            input=line,
            capture_output=True,
            text=True,
            env=dict(os.environ, BOOKCAP_HOME=str(self.tmp / "ws")),
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_reading_list_title_in_a_message_is_refused(self):
        guard = self.tmp / "ws" / "leakguard"
        guard.mkdir(parents=True)
        (guard / "titles.txt").write_text("the invented example volume\n")
        tip = self.commit({"a.py": b"x = 1\n"}, msg="Fix the Invented Example Volume page 3")
        code, out = self.push(tip)
        self.assertEqual(code, 1, out)

    def test_reading_list_title_in_a_branch_name_is_refused(self):
        guard = self.tmp / "ws" / "leakguard"
        guard.mkdir(parents=True)
        (guard / "titles.txt").write_text("the invented example volume\n")
        tip = self.commit({"a.py": b"x = 1\n"})
        code, out = self.push(tip, ref="refs/heads/fix/the-invented-example-volume")
        self.assertEqual(code, 1, out)
        self.assertIn("ref refs/heads/fix/the-invented-example-volume", out)
        self.assertEqual(self.push(tip, ref="refs/heads/fix/book-12")[0], 0)

    def test_workspace_inside_the_repository_is_refused(self):
        r = subprocess.run(
            [sys.executable, "-I", str(REPO / "tools/check_no_content.py"), "--all"],
            cwd=self.repo,
            capture_output=True,
            text=True,
            env=dict(os.environ, BOOKCAP_HOME=str(REPO / "workspace")),
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("inside this repository", r.stderr)


class TestWorkspaceLocation(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("BOOKCAP_HOME")
        self.addCleanup(
            lambda: (
                os.environ.__setitem__("BOOKCAP_HOME", self._old)
                if self._old is not None
                else os.environ.pop("BOOKCAP_HOME", None)
            )
        )

    def test_workspace_in_or_linked_into_the_repository_is_refused(self):
        from bookcap.config import WorkspaceInRepoError, workspace_root

        tmp = Path(tempfile.mkdtemp(prefix="bookcap-ws-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        link = tmp / "ws-link"
        link.symlink_to(REPO / "docs")
        for bad in (str(REPO), str(REPO / "workspace"), str(link)):
            os.environ["BOOKCAP_HOME"] = bad
            with self.assertRaises(WorkspaceInRepoError):
                workspace_root()
        os.environ["BOOKCAP_HOME"] = str(tmp / "ws")
        self.assertEqual(workspace_root(), tmp / "ws")
        os.environ["BOOKCAP_HOME"] = "~/bookcap-test-not-created"
        self.assertEqual(workspace_root(), Path.home() / "bookcap-test-not-created")


if __name__ == "__main__":
    unittest.main()
