"""The long-lived OCR helper process when it hangs, dies or answers with an error (`native._OcrHelper`,
`native.ocr_batch`), with a small script in the helper's place. Reading with Apple Vision itself: test_ocr_helper.py."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from bookcap import native
from bookcap.util import BookcapError, TransientError
from tests.helpers import TempWorkspace
from tests.portable import AppleStandIns

SCRIPT = """#!{python}
import json, pathlib, sys, time
for line in sys.stdin:
    job = json.loads(line)
    what = pathlib.Path(job["image"]).stem
    if what == "die":
        sys.exit(9)
    if what == "hang":
        time.sleep(60)
    if what == "bad":
        print(json.dumps({{"ok": False, "error": "cannot read image"}}), flush=True)
        continue
    pathlib.Path(job["out"]).write_text(json.dumps({{"lines": [{{"text": what}}], "args": sys.argv[1:]}}))
    print(json.dumps({{"ok": True, "image": job["image"]}}), flush=True)
"""


class Helper(TempWorkspace):
    def setUp(self):
        super().setUp()
        exe = self.tmp / "helper"
        exe.write_text(SCRIPT.format(python=sys.executable))
        exe.chmod(0o755)
        for p in (mock.patch.object(native, "ensure_built", lambda: exe), mock.patch.object(native, "_helpers", {})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(native._stop_helpers)  # (runs before the patches are undone)

    def read(self, name: str, *opts, timeout=20.0) -> str:
        return native.call("ocr", f"{name}.png", *opts, timeout=timeout)["lines"][0]["text"]

    def pid(self) -> int:
        (helper,) = native._helpers.values()
        return helper.p.pid

    def test_one_process_reads_many_images(self):
        self.assertEqual(self.read("one"), "one")
        pid = self.pid()
        self.assertEqual([self.read("two"), self.read("three", "--lang", "de-DE")], ["two", "three"])
        self.assertEqual(self.pid(), pid)
        self.read("four", "--no-correction")  # other options: a process of its own
        self.assertEqual(len(native._helpers), 2)

    def test_a_helper_that_dies_or_hangs_is_replaced(self):
        for fault, timeout in (("die", 20.0), ("hang", 0.5)):
            with self.subTest(fault):
                self.read("before")
                pid = self.pid()
                with self.assertRaises(TransientError):  # to be tried again, never an empty page
                    self.read(fault, timeout=timeout)
                self.assertEqual(self.read("after"), "after")
                self.assertNotEqual(self.pid(), pid)

    def test_an_image_it_cannot_read_is_an_error_and_the_helper_goes_on(self):
        self.read("one")
        pid = self.pid()
        with self.assertRaisesRegex(BookcapError, "cannot read image"):
            self.read("bad")
        self.assertEqual((self.read("two"), self.pid()), ("two", pid))

    def batch(self, *names: str, timeout=20.0):
        jobs = [(Path(f"{n}.png"), self.tmp / f"{n}.json") for n in names]
        return native.ocr_batch(jobs, "en-US,de-DE", timeout=timeout)

    def test_a_batch_that_stops_early_is_never_taken_for_complete(self):
        self.assertEqual([r["ok"] for r in self.batch("one", "bad", "two")], [True, False, True])
        self.assertEqual(
            json.loads((self.tmp / "two.json").read_text())["args"], ["ocr-batch", "--lang", "en-US,de-DE"]
        )
        with self.assertRaisesRegex(TransientError, "returned 1 of 3 results"):
            self.batch("one", "die", "two")
        with self.assertRaisesRegex(TransientError, "timed out"):
            self.batch("hang", timeout=0.5)
        self.assertEqual(self.batch(), [])


class StandIns(TempWorkspace):
    def test_a_helper_left_running_never_answers_for_a_stand_in(self):
        """On a Mac the helper of an earlier test stays open. Real readings then got into simulated pages, and a
        test passed or failed by what ran before it. Afterwards everything is as it was, for the tests that follow."""
        names = ("is_macos", "ensure_built", "_helpers", "ocr_batch", "pdfcheck", "pdftext", "exif", "normalize")
        before = {n: getattr(native, n) for n in names}
        left = mock.Mock()

        class Inner(unittest.TestCase):
            def runTest(self):
                AppleStandIns().start(self)
                with self.assertRaises(BookcapError):
                    native.call("ocr", "page.png")

        with mock.patch.object(native, "_helpers", {(): left}):
            result = Inner().run()
            self.assertEqual(native._helpers, {(): left})
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        left.read.assert_not_called()
        for n in names:
            self.assertIs(getattr(native, n), before[n], n)
