"""Single-image OCR goes through one long-lived helper per process, not a new process per image: two
rebuild workers launching ~25 helpers a second made WindowServer stop responding (12-01 23:49)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw, ImageFont

from bookcap import native

MAC = native.is_macos()


def _image(d, text):
    im = Image.new("L", (1200, 200), 255)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Georgia.ttf", 48)
    except OSError:
        font = ImageFont.load_default(48)
    ImageDraw.Draw(im).text((40, 60), text, fill=0, font=font)
    f = Path(d, f"{abs(hash(text))}.png")
    im.save(f)
    return str(f)


@unittest.skipUnless(MAC, "needs macOS Vision")
class OcrHelper(unittest.TestCase):
    def tearDown(self):
        native._stop_helpers()
        native._helpers.clear()

    def test_many_reads_one_process_same_result(self):
        with tempfile.TemporaryDirectory() as d:
            imgs = [_image(d, t) for t in ("The quick brown fox", "jumps over the lazy dog", "Pack my box")]
            with mock.patch.object(native, "run", wraps=native.run) as spawned:
                got = [native.call("ocr", i, timeout=60) for i in imgs]
                self.assertEqual(spawned.call_count, 0)          # no process per image
            self.assertEqual(len({h.p.pid for h in native._helpers.values()}), 1)
            with mock.patch.dict(os.environ, {"BOOKCAP_OCR_SPAWN": "1"}):
                want = [native.call("ocr", i, timeout=60) for i in imgs]
            self.assertEqual(got, want)
            self.assertIn("quick brown fox", " ".join(l["text"] for l in got[0]["lines"]))

    def test_a_dead_helper_is_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            img = _image(d, "Resilient reading")
            native.call("ocr", img, timeout=60)
            h = next(iter(native._helpers.values()))
            first = h.p.pid
            h.p.kill()
            h.p.wait()
            self.assertIn("Resilient", " ".join(l["text"] for l in native.call("ocr", img, timeout=60)["lines"]))
            self.assertNotEqual(h.p.pid, first)       # a fresh helper took over

    def test_bad_image_raises_and_helper_survives(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(native.BookcapError):
                native.call("ocr", str(Path(d, "missing.png")), timeout=60)
            img = _image(d, "Still working")
            self.assertIn("Still", " ".join(l["text"] for l in native.call("ocr", img, timeout=60)["lines"]))


if __name__ == "__main__":
    unittest.main()
