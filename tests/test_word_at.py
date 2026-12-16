"""OCR corrections that put a missed short word back where it is printed (a step's number in its ring), take
junk words out of a line, and drop one of two labels that read alike (2026-12-06). Fixtures are drawn at run
time with invented words; Vision is stood in for by a fake reader."""

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import ocrfix, pdfbuild
from bookcap.cli import valid_corrections

LH = 50


def line(text, x, y, w, h=LH):
    ws = text.split()
    step = w / max(1, len(ws))
    return {
        "text": text,
        "box": [x, y, w, h],
        "words": [{"text": t, "box": [x + k * step, y, step * 0.8, h]} for k, t in enumerate(ws)],
    }


def ringed_page(d, centres, r=96):
    """A white page with a ring round a solid block (the 'number') at each centre."""
    im = Image.new("L", (3400, 2200), 255)
    dr = ImageDraw.Draw(im)
    for cx, cy in centres:
        dr.ellipse((cx - r, cy - r, cx + r, cy + r), outline=60, width=9)
        dr.rectangle((cx - 20, cy - 45, cx + 20, cy + 45), fill=30)
    p = Path(d) / "page.png"
    im.save(p)
    return p


def inner(cx, cy, r=96):
    h = 0.62 * r
    return [cx - h, cy - h, 2 * h, 2 * h]


def drawn_order(ocr):
    ops, _ = pdfbuild.text_layer_ops(ocr, 600, 400, level=True)
    out = []
    for row in ops.split("\n"):
        hexes = re.findall(r"<([0-9A-F]+)>", row)
        t = "".join(chr(int(h[i : i + 4], 16)) for h in hexes for i in range(0, len(h), 4)).strip()
        if t:
            out.append(t)
    return out


def captions_with_rings():
    lines = []
    for c in range(3):
        for k in range(5):
            lines.append(line(f"cap{c} zorbel {k} plim tarrock wem", 300 + c * 1100, 700 + k * 60, 950))
    return {"width": 3400, "height": 2200, "lines": lines}


CENTRES = [(400 + c * 1100, 520) for c in range(3)]


class WordAt(unittest.TestCase):
    def test_a_missed_number_is_added_on_its_own_ink(self):
        ocr = captions_with_rings()
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", lambda *a: [("2", None, [])]),
        ):
            img = ringed_page(d, CENTRES)
            done = ocrfix.apply_corrections(ocr, img, 7, [{"page": 7, "at": inner(*CENTRES[1]), "text": "2"}])
        self.assertEqual(len(done), 1)
        got = [ln for ln in ocr["lines"] if ln["text"] == "2"]
        self.assertEqual(len(got), 1)
        x, y, w, h = got[0]["box"]
        # the block's ink (40 x 90 around the centre), not the ring (192 across)
        self.assertAlmostEqual(x, CENTRES[1][0] - 20, delta=2)
        self.assertAlmostEqual(w, 41, delta=3)
        self.assertAlmostEqual(h, 91, delta=3)
        self.assertTrue(got[0].get("fixed_box"))

    def test_a_different_reading_is_not_added_unless_seen(self):
        ocr = captions_with_rings()
        n = len(ocr["lines"])
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", lambda *a: [("cO", None, [])]),
        ):
            img = ringed_page(d, CENTRES)
            self.assertEqual(
                ocrfix.apply_corrections(ocr, img, 7, [{"page": 7, "at": inner(*CENTRES[0]), "text": "3"}]), []
            )
            self.assertEqual(len(ocr["lines"]), n)
            done = ocrfix.apply_corrections(
                ocr, img, 7, [{"page": 7, "at": inner(*CENTRES[0]), "text": "3", "seen": True}]
            )
        self.assertEqual(done[0]["read"], "cO")
        self.assertEqual(len(ocr["lines"]), n + 1)

    def test_a_word_already_there_is_reboxed_and_corrected_not_doubled(self):
        ocr = captions_with_rings()
        cx, cy = CENTRES[2]
        ocr["lines"].append(line("G", cx - 96, cy - 96, 192, 192))  # misread, boxed on the ring
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", lambda *a: [("5", None, [])]),
        ):
            img = ringed_page(d, CENTRES)
            c = [{"page": 7, "at": inner(cx, cy), "text": "5"}]
            done = ocrfix.apply_corrections(ocr, img, 7, c)
            again = ocrfix.apply_corrections(ocr, img, 7, c)
        self.assertEqual(done[0]["old"], "G")
        self.assertEqual(again, [])  # nothing left to do
        got = [ln for ln in ocr["lines"] if ln["text"] in ("5", "G")]
        self.assertEqual([ln["text"] for ln in got], ["5"])
        self.assertLess(got[0]["box"][2], 60)

    def test_the_fitted_box_is_kept(self):
        ocr = captions_with_rings()
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", lambda *a: [("1", None, [])]),
        ):
            img = ringed_page(d, CENTRES)
            ocrfix.apply_corrections(ocr, img, 7, [{"page": 7, "at": inner(*CENTRES[0]), "text": "1"}])
            before = [ln for ln in ocr["lines"] if ln["text"] == "1"][0]["box"][:]
            ocrfix.fit_word_boxes(ocr, img)
        self.assertEqual([ln for ln in ocr["lines"] if ln["text"] == "1"][0]["box"], before)

    def test_each_number_reads_before_its_caption(self):
        ocr = captions_with_rings()
        with tempfile.TemporaryDirectory() as d:
            img = ringed_page(d, CENTRES)
            for k, (cx, cy) in enumerate(CENTRES):
                with mock.patch.object(ocrfix.lines, "_read_band", lambda *a, k=k: [(str(k + 1), None, [])]):
                    ocrfix.apply_corrections(ocr, img, 7, [{"page": 7, "at": inner(cx, cy), "text": str(k + 1)}])
        got = drawn_order(ocr)
        for k in range(3):
            self.assertEqual(got.index(f"cap{k} zorbel 0 plim tarrock wem") - 1, got.index(str(k + 1)), got)

    def test_added_numbers_leave_the_captions_type_alone(self):
        # a page of few lines: three numbers set large must not become the page's usual type size
        ocr = {
            "width": 3400,
            "height": 2200,
            "lines": [line(f"cap{c} zorbel plim tarrock", 300 + c * 1100, 700, 950, h=70) for c in range(3)],
        }

        def caption_sizes(o):
            ops = pdfbuild.text_layer_ops(o, 600, 400, level=True)[0].split("\n")
            return [
                re.search(r"/FBC ([0-9.]+) Tf", r).group(1) for r in ops if "/FBC" in r and "<0063006100700031>" in r
            ]

        before = caption_sizes(ocr)
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(ocrfix.lines, "_read_band", lambda *a: [("2", None, [])]),
        ):
            img = ringed_page(d, CENTRES)
            for cx, cy in CENTRES:
                ocrfix.apply_corrections(ocr, img, 7, [{"page": 7, "at": inner(cx, cy), "text": "2"}])
        self.assertEqual(sum(ln["text"] == "2" for ln in ocr["lines"]), 3)
        self.assertEqual(caption_sizes(ocr), before)

    def _fixed_num(self, text, x, y):
        ln = line(text, x, y, 50, h=92)
        ln["fixed_box"] = True
        return ln

    def test_a_number_beside_its_caption_reads_before_the_captions_first_line(self):
        lines = [line("Running head words here", 2000, 60, 1000)]
        lines += [line(f"cap zorbel {k} plim tarrock wem", 400, 400 + k * 60, 1000) for k in range(6)]
        lines += [line(f"other column {k} quindle fasp morrow", 2000, 400 + k * 60, 1000) for k in range(6)]
        lines.append(self._fixed_num("3", 250, 440))  # level with the caption's 2nd line
        got = drawn_order({"width": 3400, "height": 2200, "lines": lines})
        self.assertEqual(got.index("3") + 1, got.index("cap zorbel 0 plim tarrock wem"), got)

    def test_a_number_under_its_caption_reads_before_it(self):
        lines = [line("Running head words here", 2000, 60, 1000)]
        lines += [line(f"cap zorbel {k} plim tarrock wem", 400, 400 + k * 48, 1000) for k in range(4)]  # boxes overlap
        lines += [line(f"other column {k} quindle fasp morrow", 2000, 400 + k * 60, 1000) for k in range(8)]
        lines.append(self._fixed_num("4", 500, 680))  # just under the caption
        got = drawn_order({"width": 3400, "height": 2200, "lines": lines})
        self.assertEqual(got.index("4") + 1, got.index("cap zorbel 0 plim tarrock wem"), got)

    def test_valid_corrections_accepts_at(self):
        self.assertTrue(valid_corrections([{"page": 3, "at": [1, 2, 3, 4], "text": "4"}]))
        self.assertFalse(valid_corrections([{"page": 3, "at": [1, 2], "text": "4"}]))


class DropAndStrike(unittest.TestCase):
    def test_drop_at_takes_the_label_in_that_box_only(self):
        ocr = {
            "width": 3400,
            "height": 2200,
            "lines": [
                line("Zorbel", 300, 400, 150),
                line("Zorbel", 2000, 400, 150),
                line("body text about zorbels here", 300, 1200, 1500),
            ],
        }
        done = ocrfix.apply_corrections(ocr, None, 4, [{"page": 4, "drop": "Zorbel", "at": [1900, 350, 400, 200]}])
        self.assertEqual(len(done), 1)
        self.assertEqual([ln["box"][0] for ln in ocr["lines"] if ln["text"] == "Zorbel"], [300])
        self.assertEqual(ocr["figure_lines"][0]["box"][0], 2000)

    def test_empty_replace_takes_junk_words_out(self):
        ocr = {
            "width": 3400,
            "height": 2200,
            "lines": [line("_____ PLIM GUIDE: Tarrock", 0, 150, 1200), line("____/_____/__", 100, 200, 3000)],
        }
        ocrfix.apply_corrections(
            ocr,
            None,
            9,
            [{"page": 9, "find": "_____", "replace": ""}, {"page": 9, "find": "____/_____/__", "replace": ""}],
        )
        self.assertEqual([ln["text"] for ln in ocr["lines"]], ["PLIM GUIDE: Tarrock"])
        self.assertGreater(ocr["lines"][0]["box"][0], 0)
        self.assertEqual(len(ocr["figure_lines"]), 1)
        self.assertTrue(valid_corrections([{"page": 9, "find": "_____", "replace": ""}]))


class DroppedLabelsKeepTheLayout(unittest.TestCase):
    def page(self):
        lines = [line("Running head words here", 100, 60, 1200)]
        lines += [line(f"body zorbel text {k} goes on quindle fasp", 1900, 300 + k * 60, 1300) for k in range(25)]
        lines += [
            line("Drawn caption plim tarrock wem,", 200, 1750, 900),
            line("with yavel parts shown.", 200, 1810, 800),
        ]
        labels = [
            line(t, 200 + 300 * (k % 3), 300 + 200 * k, 300)
            for k, t in enumerate(
                ["zorb rod", "plim pin", "fasp cup", "wem stop", "yavel guard", "quin spring", "morrow strap"]
            )
        ]
        return {"width": 3400, "height": 2200, "lines": lines + labels}

    def test_a_caption_left_alone_reads_before_the_text_beside_it(self):
        ocr = self.page()
        corr = [
            {"page": 5, "drop": t}
            for t in ["zorb rod", "plim pin", "fasp cup", "wem stop", "yavel guard", "quin spring", "morrow strap"]
        ]
        ocrfix.apply_corrections(ocr, None, 5, corr)
        self.assertTrue(all(ln.get("dropped") for ln in ocr["figure_lines"]))
        got = drawn_order(ocr)
        cap = got.index("Drawn caption plim tarrock wem,")
        self.assertEqual(got[cap + 1], "with yavel parts shown.")
        self.assertTrue(all(not t.startswith("body") for t in got[:cap]), got)
        for ln in ocr["figure_lines"]:
            ln.pop("dropped")
        got = drawn_order(ocr)  # without them, read by rows
        cap = got.index("Drawn caption plim tarrock wem,")
        self.assertTrue(got[cap + 1].startswith("body"), got)


if __name__ == "__main__":
    unittest.main()
