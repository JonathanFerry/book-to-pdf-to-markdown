"""Shared fixtures. Everything is generated at test time: no book content, image
or PDF is stored in the repository."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from bookcap.capture.sim import _font
from bookcap.ocrfix.wordlist import dictionary

needs_word_list = unittest.skipUnless(dictionary(), "needs a system word list at /usr/share/dict/words")

PARAGRAPHS = [
    "Reliable capture means every page is accounted for. A sequence of file names proves nothing about completeness.",
    "The engine proves each page turn by stepping back one screen and checking that it sees the page it saved before.",
    "When a key press is dropped the screen does not change, so the engine waits, retries, and records what happened.",
    "When one press turns two pages, the step back reveals the skipped page, which is captured before moving on.",
    "End of book is declared only when the next page never comes while the previous page still responds normally.",
    "Optical character recognition is checked against independent extractors after the searchable document is built.",
    "Figures and tables carry meaning in their layout; they are flagged for inspection of the image itself.",
    "Nothing in this process deletes a capture; suspicious screens are kept and reported for a person to judge.",
]


class TempWorkspace(unittest.TestCase):
    """Each test gets its own BOOKCAP_HOME."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="bookcap-test-"))
        self._old = os.environ.get("BOOKCAP_HOME")
        os.environ["BOOKCAP_HOME"] = str(self.tmp / "ws")
        from bookcap.config import load_config

        self.cfg = load_config()
        self.cfg.limits.min_free_disk_gb = 0.5

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("BOOKCAP_HOME", None)
        else:
            os.environ["BOOKCAP_HOME"] = self._old
        shutil.rmtree(self.tmp, ignore_errors=True)


def text_page(
    lines: list[str],
    size=(1240, 1754),
    number: str | None = None,
    header: str | None = None,
    font_px: int = 34,
    margin: int = 110,
) -> Image.Image:
    """A printed-page-like image (≈150 dpi A5-ish) with known text."""
    im = Image.new("L", size, 252)
    d = ImageDraw.Draw(im)
    f = _font(font_px)
    small = _font(int(font_px * 0.75))
    y = margin
    if header:
        d.text((margin, int(size[1] * 0.035)), header, fill=40, font=small)
    for ln in lines:
        d.text((margin, y), ln, fill=15, font=f)
        y += int(font_px * 1.55)
    if number:
        d.text((size[0] // 2 - 20, int(size[1] * 0.95)), number, fill=40, font=small)
    return im


def wrap(text: str, width: int = 58) -> list[str]:
    out, cur = [], ""
    for w in text.split():
        if len(cur) + len(w) + 1 > width:
            out.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        out.append(cur)
    return out


def book_pages(n: int, first_number: int = 1, seed: int = 3) -> tuple[list[Image.Image], list[str]]:
    rng = np.random.default_rng(seed)
    imgs, texts = [], []
    for i in range(n):
        paras = [PARAGRAPHS[int(k)] for k in rng.permutation(len(PARAGRAPHS))[:4]]
        body = f"Page {first_number + i} begins here. " + " ".join(paras)
        lines = wrap(body)
        imgs.append(text_page(lines, number=str(first_number + i), header="TEST BOOK"))
        texts.append(" ".join(lines))
    return imgs, texts


def letters(s: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]", "", s.lower())


def cer(ref: str, hyp: str) -> float:
    """Character error rate on letters/digits (Levenshtein / len(ref))."""
    a, b = letters(ref), letters(hyp)
    if not a:
        return 0.0 if not b else 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(a)
