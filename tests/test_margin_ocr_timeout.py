"""A hung Vision call on a margin band is given up, not waited on forever."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from bookcap.ocrfix import lines


def _hang(cmd, **kw):
    assert kw.get("timeout") == lines.BAND_OCR_TIMEOUT
    raise subprocess.TimeoutExpired(cmd, kw["timeout"])


class MarginOcrTimeout(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.img = Path(self.td.name) / "page.png"
        Image.new("RGB", (400, 600), "white").save(self.img)

    def test_margin_numbers_gives_up_on_a_hung_band(self):
        with mock.patch.object(lines.subprocess, "run", side_effect=_hang) as run:
            self.assertEqual(lines.margin_numbers(self.img, Path("/nonexistent/native")), set())
        self.assertEqual(run.call_count, 2)

    def test_recover_folio_gives_up_on_a_hung_band(self):
        ocr = {"lines": [], "width": 400, "height": 600}
        with mock.patch.object(lines.subprocess, "run", side_effect=_hang) as run:
            self.assertFalse(lines.recover_folio(ocr, self.img, 7, Path("/nonexistent/native")))
        self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()
