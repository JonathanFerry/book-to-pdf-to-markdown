"""12-03: 'If we can go' came out of the text layer as "Ifwe": fitted word boxes
that touch left the space between them 0.05 font sizes wide, and text extraction joined the words."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from bookcap.pdfbuild import build_searchable_pdf


class TouchingWordsStaySeparate(unittest.TestCase):
    def test_touching_boxes_extract_as_two_words(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            img = d / "p.png"
            Image.new("L", (1000, 300), 255).save(img)
            ocr = {
                "width": 1000,
                "height": 300,
                "lines": [
                    {
                        "text": "If we can go",
                        "box": [100, 100, 520, 40],
                        "words": [
                            {"text": "If", "box": [100, 100, 40, 40]},
                            {"text": "we", "box": [140, 100, 60, 40]},
                            {"text": "can", "box": [212, 100, 90, 40]},
                            {"text": "go", "box": [314, 100, 120, 40]},
                        ],
                    }
                ],
            }
            out = d / "o.pdf"
            build_searchable_pdf(out, [{"image": str(img), "dpi": 144, "ocr": ocr}], "t", "a")
            txt = subprocess.run(["pdftotext", str(out), "-"], capture_output=True, text=True).stdout
            self.assertIn("If we can go", " ".join(txt.split()))


if __name__ == "__main__":
    unittest.main()
