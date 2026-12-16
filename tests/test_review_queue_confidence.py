"""12-05: a flagged line set from the reader's text (no OCR confidence of its own) still makes a review task;
it no longer stops validation with a KeyError."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from bookcap import review


class ReviewQueueLineWithoutConfidence(unittest.TestCase):
    def test_line_without_confidence(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            Image.new("L", (400, 300), 255).save(d / "p.png")
            ocr = {
                "width": 400,
                "height": 300,
                "lines": [{"text": "Zorbit quill", "box": [10, 10, 100, 20], "from_reader_text": True}],
            }
            book = SimpleNamespace(review_dir=d / "review", m={"resources": {}})
            pl = SimpleNamespace(
                book=book,
                pages_index=lambda: {"pages": [{"index": 1, "image": "p.png"}]},
                ocr_for=lambda e: ocr,
                absp=lambda r: d / r,
                cfg=SimpleNamespace(limits=SimpleNamespace(ai_token_budget_per_book=10**6)),
            )
            ana = {"pages": [{"page": 1, "flags": [{"kind": "possible_misread", "lines": [0]}]}]}
            out = review.build_review_queue(pl, ana)
        self.assertEqual(out["items"], 1)


if __name__ == "__main__":
    unittest.main()
