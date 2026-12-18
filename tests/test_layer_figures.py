"""A correct text layer of an illustrated book is kept.

Words that are pixels of a picture (labels in a chart or a map, a facsimile, a screenshot, code shown as an
image) are on the page, but no text layer can have them. They used to count as printed words the layer was
missing, so one figure page rebuilt a correct book from OCR. OCR's words that are pixels of a figure are now
left out of recall (how they are told from drawn text: test_layer_ink); precision still looks for the layer's
words among all of OCR's, and a scan (an image with the layer's unseen words on it) is compared with every
word. `redo --text-layer` can keep or replace the layer. Every text here is invented, and every PDF is generated here."""

from __future__ import annotations

import random
import unittest
from pathlib import Path

import pikepdf
from PIL import Image, ImageDraw

from bookcap import native, pdfverify
from bookcap.routes import pdf_source
from tests.helpers import TempWorkspace, _font
from tests.test_layer_check import BANK, OTHER, PX, body, column, reading

MAC = native.is_macos()
FIG = (0.125, 0.37, 0.875, 0.70)  # a half-page figure, as shares of the page


def on_fig(box) -> bool:
    """The test `layer_check` leaves words out by, here: the word's centre is on the figure (the renders that
    tell pixels of a picture from drawn text are tested in test_layer_ink)."""
    return pdfverify.inside(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), FIG)


def figure_words(n: int, box=FIG, seed: int = 5) -> list[tuple[str, float, float]]:
    """n words printed inside a picture: (text, x, y) in points on the 420 x 595 page of `reading`."""
    rng = random.Random(seed)
    x0, y0, x1, y1 = box[0] * 420, box[1] * 595, box[2] * 420, box[3] * 595
    out = []
    for k in range(n):
        out.append((rng.choice(OTHER), x0 + 10 + (k % 4) * (x1 - x0 - 20) / 4, y0 + 20 + (k // 4) * 14))
    return [w for w in out if w[2] < y1 - 5]


def figure_page() -> tuple[list, list]:
    """A page with text above and below a half-page figure: the layer (text and caption) and what is printed
    (the same, and the figure's 30 words)."""
    above = [(t, 40, 60 + 16 * k) for k, t in enumerate(body(10, 1))]
    below = [(t, 40, 445 + 16 * k) for k, t in enumerate(body(9, 2))]
    caption = [("Figure 3 the copper shore and the old granary", 40, 430)]
    layer = above + caption + below
    return layer, layer + figure_words(30)


class FigureCheck(unittest.TestCase):
    def test_words_in_a_figure_count_against_the_layer_without_figures(self):
        layer, printed = figure_page()
        c = pdfverify.layer_check(reading(layer), reading(printed, PX))
        self.assertLess(c["recall"], pdfverify.LAYER_MATCH_MIN)
        self.assertFalse(c["agrees"])

    def test_a_correct_layer_of_a_figure_page_agrees(self):
        layer, printed = figure_page()
        c = pdfverify.layer_check(reading(layer), reading(printed, PX), on_fig)
        self.assertTrue(c["agrees"], c)
        self.assertGreaterEqual(c["figure_words"], 25)
        self.assertEqual(c["recall"], 1.0)

    def test_missing_lines_outside_the_figure_still_disagree(self):
        layer, printed = figure_page()
        c = pdfverify.layer_check(reading(layer[: round(len(layer) * 0.65)]), reading(printed, PX), on_fig)
        self.assertLess(c["recall"], pdfverify.LAYER_MATCH_MIN)
        self.assertFalse(c["agrees"])

    def test_lines_from_another_text_still_disagree(self):
        layer, printed = figure_page()
        rng = random.Random(3)
        wrong = [(" ".join(rng.choice(OTHER) for _ in t.split()) if k % 3 == 0 else t, x, y) for k, (t, x, y) in enumerate(layer)]  # fmt: skip
        c = pdfverify.layer_check(reading(wrong), reading(printed, PX), on_fig)
        self.assertFalse(c["agrees"])

    def test_precision_counts_every_word_ocr_read(self):
        """A layer word that is printed only in the figure is still a printed word (a vector label)."""
        layer, printed = figure_page()
        label = figure_words(30)[:1]
        c = pdfverify.layer_check(reading(layer + label), reading(printed, PX), on_fig)
        self.assertEqual(c["precision"], 1.0)
        self.assertTrue(c["agrees"])

    def test_extra_layer_words_in_a_figure_still_fail_precision(self):
        """Words the layer has on the figure that nothing prints (a doubled or foreign layer) are not forgiven."""
        layer, printed = figure_page()
        extra = [("lantern basket falcon thistle orchard pebble", 60, 250 + 12 * k) for k in range(8)]
        c = pdfverify.layer_check(reading(layer + extra), reading(printed, PX), on_fig)
        self.assertLess(c["precision"], pdfverify.LAYER_MATCH_MIN)
        self.assertFalse(c["agrees"])

    def test_without_figures_the_check_is_what_it_was(self):
        page = column(body())
        with_test = pdfverify.layer_check(reading(page), reading(page, PX), lambda box: False)
        self.assertEqual(with_test.pop("figure_words"), 0)
        self.assertEqual(pdfverify.layer_check(reading(page), reading(page, PX)), with_test)

    def lettering(self, layer: dict) -> set[int]:
        """What `pdf_source.lettering_on_figures` says of the layer here: its words on the figure, as seen."""
        w, h = float(layer["width"]), float(layer["height"])
        out = set()
        for i, wd in enumerate(pdfverify._layer_words(layer)):
            x0, y0, bw, bh = (float(v) for v in wd["box"])
            if on_fig((x0 / w, y0 / h, (x0 + bw) / w, (y0 + bh) / h)):
                out.add(i)
        return out

    def lettering_page(self) -> tuple[list, list]:
        """The figure page's text and caption (180 words), and 13 lines of 8 words of lettering over its figure
        (104 words, each with an "e"): 284 words in all."""
        layer, _printed = figure_page()
        rng = random.Random(8)
        ewords = [w for w in BANK if "e" in w and len(w) > 2]
        shown = [(" ".join(rng.choice(ewords) for _ in range(8)), 60, 228 + 14 * k) for k in range(13)]
        return layer, shown

    def test_lettering_over_a_figure_that_ocr_cant_read_is_left_out(self):
        """White lettering over a busy photograph, in the layer, that OCR read nowhere: OCR is no evidence
        against what the page draws there, while it is a minority. Here 4 of its 13 lines (32 of the page's 284
        words, 11%): the page compared whole fails (89% of the layer's words read), and agrees without them. The
        same words, not lettering the page shows, fail precision."""
        layer, shown = self.lettering_page()
        lay = reading(layer + shown)
        ocr = reading(layer + shown[4:], PX)
        c = pdfverify.layer_check(lay, ocr, lambda box: False, self.lettering(lay))
        self.assertTrue(c["agrees"], c)
        self.assertEqual(c["unread_words"], 32)
        self.assertLess(c["precision"], pdfverify.LAYER_MATCH_MIN)  # the whole layer's, before leaving any out
        c = pdfverify.layer_check(lay, ocr, lambda box: False)
        self.assertFalse(c["agrees"])
        self.assertNotIn("unread_words", c)

    def test_too_much_unread_lettering_is_held(self):
        """6 of the 13 lines unread (48 words: more than a third of the lettering): the page is compared whole and
        fails; it would agree without them, so it is held (`lettering_held`), and the book stops for review."""
        layer, shown = self.lettering_page()
        lay = reading(layer + shown)
        c = pdfverify.layer_check(lay, reading(layer + shown[6:], PX), lambda box: False, self.lettering(lay))
        self.assertFalse(c["agrees"])
        self.assertEqual(c["lettering_held"], 48)
        self.assertNotIn("unread_words", c)
        self.assertEqual(pdf_source.layer_verdict({2: c}, {2: ""}, "en-US")["review"], [2])
        self.assertIn("too many to leave out", pdfverify.layer_fault(c))

    def test_a_layer_of_mostly_unread_lettering_is_compared_whole(self):
        """A layer whose words are mostly lettering over the figure that OCR read nowhere (garbage over a picture
        the page is printed on: OCR read the page's own text there): far past 15% of the page, and the rest is
        less than half the layer. Compared whole, the layer is wrong, and the book is rebuilt."""
        layer, shown = self.lettering_page()
        rng = random.Random(9)
        garbage = [(" ".join(rng.choice(OTHER) for _ in range(8)), x, y) for _t, x, y in shown]
        lay = reading(layer[:8] + garbage)
        c = pdfverify.layer_check(lay, reading(layer[:8] + shown, PX), lambda box: False, self.lettering(lay))
        self.assertFalse(c["agrees"])
        self.assertNotIn("lettering_held", c)
        self.assertLess(c["precision"], pdfverify.LAYER_MATCH_MIN)
        self.assertEqual(pdf_source.layer_verdict({2: c}, {2: ""}, "en-US")["bad"], [2])

    def test_lettering_ocr_misreads_is_left_out(self):
        """OCR's misreadings of lettering the layer has ("lantezn"), in its place, each a different letter: left
        out with the layer's word, while they are a minority. Without the lettering's indices they are words the
        layer lacks."""
        layer, shown = self.lettering_page()

        def misread(t: str, k: int) -> str:
            ws = t.split()
            for j, w in enumerate(ws):
                pos = (j + k) % len(w)
                ws[j] = w[:pos] + ("z" if w[pos] != "z" else "y") + w[pos + 1 :]
            return " ".join(ws)

        ocr = reading(layer + [(misread(t, k), x, y) for k, (t, x, y) in enumerate(shown[:4])] + shown[4:], PX)
        lay = reading(layer + shown)
        c = pdfverify.layer_check(lay, ocr, lambda box: False, self.lettering(lay))
        self.assertTrue(c["agrees"], c)
        self.assertEqual(c["misread_words"], 32)
        self.assertNotIn("substitution", c)
        c = pdfverify.layer_check(lay, ocr, lambda box: False)
        self.assertFalse(c["agrees"])

    def test_one_letter_swapped_throughout_is_not_a_misreading(self):
        """The same 32 words, but the layer has "c" for every "e" the page prints (a font's broken encoding, as
        a ToUnicode map that swaps a letter gives): one substitution explains every pair, so nothing is left
        out, and the page is a layer with words the page doesn't print."""
        layer, shown = self.lettering_page()
        wrong = [(t.replace("e", "c"), x, y) for t, x, y in shown[:4]] + shown[4:]
        lay = reading(layer + wrong)
        c = pdfverify.layer_check(lay, reading(layer + shown, PX), lambda box: False, self.lettering(lay))
        self.assertFalse(c["agrees"])
        self.assertEqual(c["substitution"], '"c" for "e"')
        self.assertEqual(c["misread_words"], 32)
        self.assertLess(c["precision"], pdfverify.LAYER_MATCH_MIN)
        self.assertEqual(pdf_source.layer_verdict({2: c}, {2: ""}, "en-US")["bad"], [2])
        self.assertIn("broken encoding", pdfverify.layer_fault(c))

    def test_misreadings_are_paired_by_index(self):
        """An OCR line without word boxes is one word: a misreading of it is left out of OCR's reading too (OCR's
        words are named by their index, not by the object `_word_boxes` makes for such a line)."""
        layer, shown = self.lettering_page()
        lay = reading(layer + shown)
        ocr = reading(layer + shown, PX)
        last = ocr["lines"][-1]  # the last line of lettering, read as its first word, misread, with no word boxes
        first = last.pop("words")[0]
        last.update(text=first["text"][:-1] + "z", box=first["box"])
        misread, used, pairs = pdfverify._misread(lay, ocr, self.lettering(lay))
        self.assertEqual((len(misread), len(used)), (1, 1))
        self.assertEqual(pairs, [(first["text"], last["text"])])
        dropped = pdfverify._drop_words(ocr, used)
        self.assertEqual(len(pdfverify._word_boxes(dropped)), len(pdfverify._word_boxes(ocr)) - 1)
        self.assertNotIn(last["text"], pdfverify._text(dropped))

    def test_substitution(self):
        self.assertIsNone(pdfverify.substitution([("thc", "the")] * 3))  # too few to tell
        self.assertEqual(
            pdfverify.substitution([("thc", "the"), ("bclls", "bells"), ("sharc", "share"), ("ab", "ab")]),
            '"c" for "e"',
        )
        diverse = [("lantezn", "lantern"), ("hcrons", "herons"), ("miilor", "miller"), ("quict", "quiet")]
        self.assertIsNone(pdfverify.substitution(diverse))

    def test_lettering_ocr_reads_otherwise_still_counts(self):
        """Lettering over a figure whose layer says something else than OCR reads there (a broken font encoding):
        OCR's words there are drawn, not pixels of the picture, so the layer lacks them; and lettering OCR read is
        compared like any other word."""
        layer, _printed = figure_page()  # the figure's own words are left out here: only the lettering is on it
        shown = [(body(1, 30 + k)[0], 60, 250 + 12 * k) for k in range(6)]
        wrong = [("lantern basket falcon thistle orchard pebble", 60, 250 + 12 * k) for k in range(6)]
        lay = reading(layer + wrong)
        c = pdfverify.layer_check(lay, reading(layer + shown, PX), lambda box: False, self.lettering(lay))
        self.assertLess(c["recall"], pdfverify.LAYER_MATCH_MIN)
        self.assertFalse(c["agrees"])
        lay = reading(layer + shown)
        c = pdfverify.layer_check(lay, reading(layer + shown, PX), lambda box: False, self.lettering(lay))
        self.assertTrue(c["agrees"], c)
        self.assertNotIn("unread_words", c)

    def test_the_words_the_layer_lacks(self):
        """Where OCR read the words a layer lacks: what `layer_verdict` asks the renders about."""
        layer, printed = figure_page()
        lacking = pdfverify.missing_words(reading(layer[:-3]), reading(printed, PX))
        self.assertEqual(len(lacking), 30 + 3 * 9)
        self.assertEqual(pdfverify.missing_words(reading(layer[:-3]), reading(printed, PX), on_fig), lacking[:27])
        self.assertTrue(all(b[1] > 0.7 for b in lacking[:27]))  # the last lines, below the figure


class Regions(unittest.TestCase):
    LAYER = reading(figure_page()[0])

    def test_a_figure_without_layer_words_is_a_region(self):
        self.assertEqual(pdf_source.figure_regions([FIG], self.LAYER), [FIG])

    def test_a_scan_is_never_a_region(self):
        """A page image under a hidden layer (without renders, every layer word on an image is taken as unseen):
        every word OCR reads counts."""
        self.assertEqual(pdf_source.figure_regions([(0, 0, 1, 1)], reading([("one line of the scan", 40, 60)])), [])

    def test_tiles_of_a_scan_are_not_regions(self):
        tiles = [(0, k / 4, 1, (k + 1) / 4) for k in range(4)]
        layer = reading(column(body(30), 60))
        self.assertEqual(pdf_source.figure_regions(tiles, layer), [])

    def test_an_image_with_the_layers_words_on_it_is_not_a_region(self):
        """A scan set smaller than the page, its OCR layer on it: compared with every word, so a short or wrong
        layer over it is still caught."""
        inset = (0.05, 0.05, 0.9, 0.9)
        layer = reading(column(body(30), 60))  # lines from y 60 to 524 of 595: on the image
        self.assertEqual(pdf_source.figure_regions([inset], layer), [])
        stub = reading(column(body(30), 60)[:1])  # a layer holding the first line only
        self.assertEqual(pdf_source.figure_regions([inset], stub), [])

    def test_a_small_image_is_not_a_region(self):
        self.assertEqual(pdf_source.figure_regions([(0.45, 0.9, 0.55, 0.95)], self.LAYER), [])


def image_pdf(path: Path, pages: list[dict]) -> None:
    """A PDF whose pages draw a 20 x 10 image with the given content stream, /Rotate and crop box."""
    pdf = pikepdf.new()
    img = pikepdf.Stream(pdf, bytes(200))
    img.Type, img.Subtype, img.Width, img.Height = pikepdf.Name.XObject, pikepdf.Name.Image, 20, 10
    img.ColorSpace, img.BitsPerComponent = pikepdf.Name.DeviceGray, 8
    for spec in pages:
        xobj = pikepdf.Dictionary(Im0=img)
        if "form" in spec:
            form = pikepdf.Stream(pdf, spec["form"].encode())
            form.Type, form.Subtype, form.BBox = pikepdf.Name.XObject, pikepdf.Name.Form, [0, 0, 400, 600]
            form.Matrix = spec.get("matrix", [1, 0, 0, 1, 0, 0])
            form.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=img))
            xobj = pikepdf.Dictionary(Im0=img, Fm0=form)
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 400, 600],
            Resources=pikepdf.Dictionary(XObject=xobj),
            Contents=pikepdf.Stream(pdf, spec["content"].encode()),
        )
        if "crop" in spec:
            page.CropBox = spec["crop"]
        if "rotate" in spec:
            page.Rotate = spec["rotate"]
        pdf.pages.append(pikepdf.Page(page))
    pdf.save(path)


class ImageBoxes(TempWorkspace):
    def test_where_images_are_drawn(self):
        f = self.tmp / "boxes.pdf"
        half = "q 300 0 0 200 50 100 cm /Im0 Do Q"  # x 50-350, y 100-300 (from the bottom) of 400 x 600
        image_pdf(
            f,
            [
                {"content": half},
                {"content": "q 400 0 0 600 0 0 cm /Im0 Do Q"},
                {"content": "q 2 0 0 2 0 0 cm q 150 0 0 100 25 50 cm /Im0 Do Q Q"},  # nested: the same box
                {"content": "q /Fm0 Do Q", "form": "q 300 0 0 200 0 0 cm /Im0 Do Q", "matrix": [1, 0, 0, 1, 50, 100]},
                {"content": half, "crop": [50, 100, 350, 500]},
                {"content": half, "rotate": 90},
                {"content": "BT ET"},
                {"content": half, "crop": [50, 100, 50, 500]},  # a crop box with no width
            ],
        )
        boxes = pdf_source.page_image_boxes(f, [1, 2, 3, 4, 5, 6, 7, 8])
        want = (0.125, 0.5, 0.875, 0.8333)
        self.assertEqual(boxes[1], [want])
        self.assertEqual(boxes[2], [(0.0, 0.0, 1.0, 1.0)])
        self.assertEqual(boxes[3], [want])
        self.assertEqual(boxes[4], [want])
        self.assertEqual(boxes[5], [(0.0, 0.5, 1.0, 1.0)])  # the crop box is the page
        self.assertEqual(boxes[6], [(0.1667, 0.125, 0.5, 0.875)])  # turned clockwise: (x, y) to (1 - y, x)
        self.assertEqual(boxes[7], [])
        self.assertEqual(boxes[8], [])


def plate(path: Path, n: int, rng: random.Random, words: int, size=(900, 600)) -> Path:
    """A picture with `words` words printed in it (a chart's labels, a facsimile's lines)."""
    im = Image.new("L", size, 250)
    d = ImageDraw.Draw(im)
    f = _font(30)
    x, y = 30, 30
    for _ in range(words):
        w = rng.choice(OTHER)
        if x + 20 * len(w) > size[0] - 30:
            x, y = 30, y + 52
        d.text((x, y), w, fill=20, font=f)
        x += 20 * len(w) + 30
    for k in range(5):  # some drawing
        d.rectangle([60 + 150 * k, size[1] - 160, 140 + 150 * k, size[1] - 60], fill=90 + 25 * k)
    p = path.parent / f"plate{n}.jpg"
    im.save(p, quality=90)
    return p


def illustrated_pdf(
    path: Path, figures: dict[int, tuple[int, str]], n_pages: int = 8, hidden: frozenset[int] = frozenset()
) -> Path:
    """An illustrated book with a correct text layer (Helvetica 11 pt on a 432 x 648 page): text pages, and on
    the pages in `figures` ({page: (words in the picture, 'plate' | 'half')}) a picture with words in it: a
    full-page plate with a caption, or a half-page figure between paragraphs. The `hidden` pages also get
    invisible lines of another text under the caption: a layer that says what the page doesn't print."""
    rng = random.Random(7)
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
    )

    def lines(y: float, y_end: float) -> list[str]:
        out = []
        while y > y_end:
            out.append(f"BT /F1 11 Tf 54 {y:.0f} Td ({' '.join(rng.choice(BANK) for _ in range(9))}) Tj ET")
            y -= 15
        return out

    for n in range(1, n_pages + 1):
        ops = [f"BT /F1 9 Tf 210 30 Td ({n}) Tj ET"]
        res = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
        if n in figures:
            words, kind = figures[n]
            img = plate(path, n, rng, words, (900, 1200) if kind == "plate" else (900, 600))
            st = pikepdf.Stream(pdf, img.read_bytes())
            with Image.open(img) as im:
                st.Type, st.Subtype, st.Width, st.Height = pikepdf.Name.XObject, pikepdf.Name.Image, *im.size
            st.ColorSpace, st.BitsPerComponent, st.Filter = pikepdf.Name.DeviceGray, 8, pikepdf.Name.DCTDecode
            res.XObject = pikepdf.Dictionary(Im0=st)
            if kind == "plate":  # 324 x 432 pt from the top, then the caption
                ops += ["q 324 0 0 432 54 156 cm /Im0 Do Q"]
                ops += [f"BT /F1 9 Tf 54 130 Td (Plate {n}. The granary and the ferry landing at dawn) Tj ET"]
                if n in hidden:
                    ops += [f"BT 3 Tr /F1 9 Tf 54 {110 - 11 * k} Td ({' '.join(OTHER[:9])}) Tj ET" for k in range(6)]
            else:  # text, a 324 x 216 pt figure, its caption, text
                ops += lines(590, 450) + ["q 324 0 0 216 54 225 cm /Im0 Do Q"]
                ops += [f"BT /F1 9 Tf 54 205 Td (Figure {n}. Herons counted along the copper shore) Tj ET"]
                ops += lines(180, 50)
        else:
            ops += lines(590, 50)
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, 432, 648],
            Resources=res,
            Contents=pikepdf.Stream(pdf, "\n".join(ops).encode("latin-1")),
        )
        pdf.pages.append(pikepdf.Page(page))
    pdf.save(path)
    return path


class TextLayerOption(TempWorkspace):
    """`redo --text-layer keep|replace|check` is saved for a PDF's own layer, and refused elsewhere. The pipeline
    is stubbed: no OCR runs."""

    def setUp(self):
        super().setUp()
        from unittest import mock

        from bookcap.pipeline import Pipeline

        self.enterContext(mock.patch.object(native, "is_macos", return_value=True))
        self.enterContext(mock.patch.object(Pipeline, "run", lambda p, until="": "PDF_READY"))

    def cli(self, *args) -> tuple[int, str]:
        import contextlib
        import io

        from bookcap import cli

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(args))
        return code, out.getvalue()

    def test_the_option_is_saved_and_cleared(self):
        from bookcap import library
        from tests.test_ocr_pdf import make_text_pdf

        make_text_pdf(self.tmp / "t.pdf", ["the old miller counted herons along the copper shore"])
        self.assertEqual(self.cli("add-pdf", str(self.tmp / "t.pdf"), "--title", "Copper Shore")[0], 0)
        for choice, want in (("keep", "keep"), ("replace", "replace"), ("check", None)):
            code, out = self.cli("redo", "copper-shore", "--stage", "acquire", "--text-layer", choice)
            self.assertEqual(code, 0, out)
            self.assertEqual(library.resolve(self.cfg, "copper-shore").m["options"].get("text_layer"), want)
        code, out = self.cli("redo", "copper-shore", "--stage", "ocr", "--text-layer", "keep")
        self.assertEqual(code, 2)
        self.assertIn("--stage acquire", out)

    def test_refused_for_a_rescanned_pdf(self):
        from tests.test_ocr_pdf import make_text_pdf

        make_text_pdf(self.tmp / "r.pdf", ["the old miller counted herons along the copper shore"])
        self.cli("add-pdf", str(self.tmp / "r.pdf"), "--title", "Rescanned Shore", "--rescan")
        code, out = self.cli("redo", "rescanned-shore", "--stage", "acquire", "--text-layer", "keep")
        self.assertEqual(code, 2)
        self.assertIn("without --rescan", out)


@unittest.skipUnless(MAC, "needs macOS Vision")
class EndToEnd(TempWorkspace):
    def run_book(self, pdf: Path, title: str = "Illustrated") -> tuple:
        from bookcap import library
        from bookcap.pipeline import Pipeline

        logs: list[str] = []
        self.cfg.ocr_languages = "en-US"
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": title, "author": "Tester"})
        Pipeline(self.cfg, b, log=logs.append).run()
        b.load()
        return b, logs

    def test_an_illustrated_book_keeps_its_layer(self):
        """A full-page plate with words in it (short for its ink: always compared) and a half-page figure with 30
        words: both pages agree once the pictures' words are left out, and the book is preserved."""
        pdf = illustrated_pdf(self.tmp / "illustrated.pdf", {4: (12, "plate"), 7: (30, "half")})
        b, logs = self.run_book(pdf)
        acq = b.stage("acquire")
        self.assertEqual(acq["mode"], "preserve", logs)
        checks = acq["text_layer_check"]
        self.assertIn("4", {str(p) for p in checks})
        self.assertTrue(all(c["agrees"] for c in checks.values()), checks)
        self.assertGreater(checks.get(4, checks.get("4"))["figure_words"], 5)
        self.assertNotIn("text_layer_replaced", [s["kind"] for s in b.m["suspects"]])
        self.assertEqual(b.state, "PDF_READY", b.m.get("validation"))

    def test_a_figure_page_whose_layer_has_unprinted_words_is_rebuilt(self):
        """A plate page whose layer also has lines nothing prints (invisible text of another text): a figure can't
        explain words the page doesn't print, so the page is bad and the book is rebuilt, not held for review.
        (A figure page held for review, and `redo --text-layer keep`: test_layer_ink.ReviewRun.)"""
        pdf = illustrated_pdf(self.tmp / "hidden.pdf", {4: (12, "plate")}, hidden=frozenset({4}))
        b, logs = self.run_book(pdf, "Hidden Lines")
        acq = b.stage("acquire")
        self.assertEqual(acq["mode"], "rebuild", logs)
        self.assertEqual(acq["text_layer_bad_pages"], [4])
        self.assertNotIn("text_layer_figure_pages", acq)
        why = next(s["detail"] for s in b.m["suspects"] if s["kind"] == "text_layer_replaced")
        self.assertIn(f"`bin/bookcap redo {b.book_id} --stage acquire --text-layer keep` keeps it", why)


if __name__ == "__main__":
    unittest.main()
