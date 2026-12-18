"""Which of OCR's words are pixels of a picture is told by rendering, not by where images are.

Since 1.3.2 OCR's words on a placed image were left out of a page's words, so that a correct layer of an
illustrated book was kept. Where an image lay was taken as proof that the words there were its pixels. That was
wrong both ways: a layer missing a third of a page passed whenever an image (a light tint, a white strip, a
2%-opacity picture) lay under or over the missing lines, and correct layers were still replaced when a figure
was a full-bleed plate, cropped by a clip path, labelled with vector text, or set on a page texture. A sampled
page with images is now rendered once more without them: a word is left out only when its ink leaves that
render (or what stays is not what the page shows). A failing page whose layer lacks words drawn as shapes (no
text), and has only printed ones, stops the book for review instead of rebuilding it; a layer with words the
page doesn't print is rebuilt, figure or not. Every text here is invented, and every PDF is generated here."""

from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pikepdf
from PIL import Image, ImageDraw

from bookcap import native, pdfverify, status as status_mod
from bookcap.routes import pdf_source
from tests.helpers import TempWorkspace, _font
from tests.test_layer_check import BANK, OTHER
from tests.test_output_files import OneBook

MAC = native.is_macos()
W, H = 432, 648  # the generated pages, in points


# ---------------------------------------------------------------- a small PDF writer for generated pages
def _ttf() -> str | None:
    for p in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            return p
    return None


def outlined(text: str, x: float, y: float, size: float) -> str:
    """Content-stream operators that draw `text` as filled outlines (shapes, no text: what a text extractor
    can't read), baseline at (x, y) in PDF points."""
    from fontTools.pens.basePen import BasePen
    from fontTools.ttLib import TTFont

    font = TTFont(_ttf())
    glyphs, cmap = font.getGlyphSet(), font.getBestCmap()
    k = size / font["head"].unitsPerEm
    ops: list[str] = []

    class Pen(BasePen):
        def __init__(self, x0: float) -> None:
            super().__init__(glyphs)
            self.x0 = x0

        def _p(self, pt) -> str:
            return f"{self.x0 + pt[0] * k:.2f} {y + pt[1] * k:.2f}"

        def _moveTo(self, pt):
            ops.append(f"{self._p(pt)} m")

        def _lineTo(self, pt):
            ops.append(f"{self._p(pt)} l")

        def _curveToOne(self, p1, p2, p3):
            ops.append(f"{self._p(p1)} {self._p(p2)} {self._p(p3)} c")

        def _closePath(self):
            ops.append("h")

    for ch in text:
        g = glyphs[cmap.get(ord(ch), ".notdef")]
        g.draw(Pen(x))
        x += g.width * k
    return " ".join(ops) + " f" if ops else ""


class Page:
    """One generated page: text in the layer (Helvetica), text drawn as outlines (not in the layer), invisible
    layer text, vector rectangles and images (placed, clipped, faint, in a form, or inline)."""

    def __init__(self) -> None:
        self.ops: list[str] = []
        self.images: list[tuple[str, Image.Image]] = []
        self.forms: list[tuple[str, str, str]] = []

    def text(self, s: str, x: float, y: float, size: float = 11, mode: str = "text") -> Page:
        """mode: text (drawn, in the layer), outline (drawn as shapes, not in the layer), invisible (in the
        layer, not drawn)."""
        s = s.replace("(", "").replace(")", "")
        if mode == "outline":
            self.ops.append(f"q 0 g {outlined(s, x, y, size)} Q")
        else:
            tr = "3 Tr " if mode == "invisible" else ""
            self.ops.append(f"BT {tr}/F1 {size} Tf {x:.2f} {y:.2f} Td ({s}) Tj ET")
        return self

    def rect(self, x: float, y: float, w: float, h: float, grey: float = 0) -> Page:
        self.ops.append(f"q {grey} g {x} {y} {w} {h} re f Q")
        return self

    def image(self, im: Image.Image, box, clip=None, alpha: float | None = None, form: bool = False) -> Page:
        name = f"Im{len(self.images)}"
        self.images.append((name, im))
        x, y, w, h = box
        draw = f"q {w} 0 0 {h} {x} {y} cm /{name} Do Q"
        if clip:
            draw = f"q {clip[0]} {clip[1]} {clip[2]} {clip[3]} re W n {draw} Q"
        if alpha is not None:
            gs = f"GS{round(alpha * 100)}"
            self.forms.append(("gs", gs, str(alpha)))
            draw = f"q /{gs} gs {draw} Q"
        if form:
            fname = f"Fm{len(self.forms)}"
            self.forms.append(("form", fname, draw))
            draw = f"q /{fname} Do Q"
        self.ops.append(draw)
        return self

    def inline(self, im: Image.Image, box) -> Page:
        g = im.convert("L")
        x, y, w, h = box
        data = g.tobytes().hex().encode()
        self.ops.append(
            f"q {w} 0 0 {h} {x} {y} cm BI /W {g.width} /H {g.height} /CS /G /BPC 8 /F /AHx ID\n"
            + data.decode()
            + ">\nEI Q"
        )
        return self

    def body(self, y0: float, y1: float, seed: int, mode=lambda k: "text", x: float = 54) -> Page:
        rng = random.Random(seed)
        y, k = y0, 0
        while y > y1:
            self.text(" ".join(rng.choice(BANK) for _ in range(8)), x, y, 11, mode(k))
            y -= 15
            k += 1
        return self


def write_pdf(path: Path, pages: list[Page], rotate_tree: int | None = None) -> Path:
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
    )
    for pg in pages:
        xobjects = pikepdf.Dictionary()
        for name, im in pg.images:
            rgb = im.convert("RGB")
            st = pikepdf.Stream(pdf, rgb.tobytes())
            st.Type, st.Subtype, st.Width, st.Height = pikepdf.Name.XObject, pikepdf.Name.Image, *rgb.size
            st.ColorSpace, st.BitsPerComponent = pikepdf.Name.DeviceRGB, 8
            xobjects[f"/{name}"] = st
        gstates = pikepdf.Dictionary()
        for kind, name, body in pg.forms:
            if kind == "gs":
                gstates[f"/{name}"] = pikepdf.Dictionary(Type=pikepdf.Name.ExtGState, ca=float(body), CA=float(body))
        for kind, name, body in pg.forms:
            if kind == "form":
                f = pikepdf.Stream(pdf, body.encode())
                f.Type, f.Subtype, f.BBox = pikepdf.Name.XObject, pikepdf.Name.Form, [0, 0, W, H]
                f.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(dict(xobjects.items())), ExtGState=gstates)
                xobjects[f"/{name}"] = f
        res = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font), XObject=xobjects, ExtGState=gstates)
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            Resources=res,
            Contents=pikepdf.Stream(pdf, "\n".join(pg.ops).encode("latin-1")),
        )
        if rotate_tree is None:
            page.MediaBox = [0, 0, W, H]
        pdf.pages.append(pikepdf.Page(page))
    if rotate_tree is not None:  # the page size and turn inherited from the page tree
        pdf.Root.Pages.MediaBox = [0, 0, W, H]
        pdf.Root.Pages.Rotate = rotate_tree
    pdf.save(path)
    return path


def picture(words: int, size=(900, 600), seed: int = 4, ground: int = 245) -> Image.Image:
    """A picture with `words` words printed in it (a chart's labels, a map's names) and some drawing."""
    rng = random.Random(seed)
    im = Image.new("L", size, ground)
    d = ImageDraw.Draw(im)
    f = _font(max(18, size[1] // 20))
    x, y = 30, 30
    for _ in range(words):
        w = rng.choice(OTHER)
        if x + 20 * len(w) > size[0] - 30:
            x, y = 30, y + int(size[1] / 11)
        d.text((x, y), w, fill=20, font=f)
        x += 20 * len(w) + 30
    for k in range(4):
        d.rectangle([60 + 150 * k, size[1] - 120, 140 + 150 * k, size[1] - 40], fill=90 + 25 * k)
    return im


def tint(level: int = 238) -> Image.Image:
    return Image.new("L", (40, 40), level)


def texture() -> Image.Image:
    rng = random.Random(5)
    im = Image.new("L", (432, 648), 244)
    d = ImageDraw.Draw(im)
    for _ in range(3000):
        x, y = rng.randrange(432), rng.randrange(648)
        d.point((x, y), fill=rng.randrange(225, 240))
    return im


# ---------------------------------------------------------------- the renders' evidence, on arrays
def arrays(shown_glyph: bool, bare_glyph: bool, shown_ground: int = 255, bare_ground: int = 191):
    """A word's box, 20 x 80 pixels: the page's render (`shown`) and the render without images (`bare`), with or
    without glyph strokes in each."""
    shown = np.full((20, 80), shown_ground, np.uint8)
    bare = np.full((20, 80), bare_ground, np.uint8)
    for x in range(4, 76, 6):  # strokes, 2 pixels wide
        if shown_glyph:
            shown[4:16, x : x + 2] = 0
        if bare_glyph:
            bare[4:16, x : x + 2] = 0
    return pdf_source.PageInks(shown, bare)


WHOLE = (0.0, 0.0, 1.0, 1.0)


class InkEvidence(unittest.TestCase):
    def test_pixels_of_an_image_are_not_drawn(self):
        self.assertFalse(arrays(shown_glyph=True, bare_glyph=False).drawn(WHOLE))

    def test_text_drawn_over_a_tint_is_drawn(self):
        self.assertTrue(arrays(True, True, shown_ground=238).drawn(WHOLE))

    def test_text_under_a_faint_image_is_drawn(self):
        self.assertTrue(arrays(True, True, shown_ground=250).drawn(WHOLE))

    def test_text_hidden_under_an_opaque_image_is_not_what_the_page_shows(self):
        """The page shows another picture there: the drawn strokes aren't seen."""
        inks = arrays(False, True, shown_ground=255)
        inks.shown[2:18, 1:79] = 120  # a flat grey patch of the picture covers the strokes
        inks.shown[8:12, 10:70] = 0
        self.assertFalse(inks.drawn(WHOLE))
        self.assertFalse(inks.seen(WHOLE))

    def test_a_blank_box_is_drawn(self):
        """No ink on the page in the box: no evidence that a word there is part of a picture."""
        self.assertTrue(arrays(False, False).drawn(WHOLE))

    def test_seen_layer_words(self):
        self.assertTrue(arrays(True, True).seen(WHOLE))  # drawn text
        self.assertFalse(arrays(True, False).seen(WHOLE))  # an invisible OCR layer over a picture

    def test_white_lettering_shows_on_the_grey_ground(self):
        shown = np.full((20, 80), 40, np.uint8)  # a dark photograph
        bare = np.full((20, 80), 191, np.uint8)
        for x in range(4, 76, 6):
            shown[4:16, x : x + 2] = 255
            bare[4:16, x : x + 2] = 255
        self.assertTrue(pdf_source.PageInks(shown, bare).drawn(WHOLE))

    def test_renders_of_another_size_are_refused(self):
        with self.assertRaises(ValueError):
            pdf_source.PageInks(np.zeros((10, 10)), np.zeros((10, 11)))


class Verdict(unittest.TestCase):
    """What a failing page means (`layer_verdict`)."""

    def verdict(self, **c) -> dict:
        check = {"agrees": False, "precision": 1.0, "recall": 1.0, "in_order": 0.5, "ocr_confidence": 0.99, **c}
        return pdf_source.layer_verdict({3: check}, {3: "the old miller"}, "en-US")

    def test_words_the_page_does_not_print_rebuild_even_with_a_figure(self):
        v = self.verdict(precision=0.7, recall=0.7, figure_words=12)
        self.assertEqual((v["bad"], v["review"]), ([3], []))

    def test_an_ornament_that_excused_nothing_is_no_figure_page(self):
        """The layer reads in another order; no word was left out: not a figure's doing."""
        v = self.verdict(figure_words=0)
        self.assertEqual((v["bad"], v["review"]), ([3], []))

    def test_order_on_a_figure_page_reviews(self):
        v = self.verdict(figure_words=9)
        self.assertEqual((v["bad"], v["review"]), ([], [3]))

    def test_missing_drawn_lettering_reviews(self):
        v = self.verdict(recall=0.8, drawn=1.0)
        self.assertEqual((v["bad"], v["review"]), ([], [3]))

    def test_missing_pixels_of_a_scan_rebuild(self):
        v = self.verdict(recall=0.65, drawn=0.0)
        self.assertEqual((v["bad"], v["review"]), ([3], []))


class Rendered(TempWorkspace):
    """The two renders of generated pages (`page_inks`), and which words they say are pixels of a picture."""

    def inks(self, page: Page, **kw) -> pdf_source.PageInks:
        pdf = write_pdf(self.tmp / "p.pdf", [page], **kw)
        return pdf_source.page_inks(pdf, [1], self.tmp / "inks")[1]

    @staticmethod
    def box(x: float, y: float, w: float, h: float) -> tuple:
        """A box in points from the bottom left, as shares of the page from the top left."""
        return (x / W, (H - y - h) / H, (x + w) / W, (H - y) / H)

    def test_vector_text_over_and_under_images_is_drawn(self):
        pg = Page()
        pg.image(tint(), (40, 400, 350, 60))  # a light tint under a line
        pg.rect(60, 420, 120, 9)
        pg.rect(60, 300, 120, 9)  # a line under a 2%-opacity picture
        pg.image(picture(0, seed=2), (40, 280, 350, 60), alpha=0.02)
        pg.image(Image.new("L", (8, 8), 255), (40, 200, 350, 16))  # a white strip
        pg.rect(60, 203, 120, 9)
        pg.image(picture(0, ground=30), (40, 100, 350, 60))  # white lettering over a dark picture
        pg.rect(60, 120, 120, 9, grey=1)
        inks = self.inks(pg)
        for y in (420, 300, 203, 120):
            self.assertTrue(inks.drawn(self.box(60, y, 120, 9)), y)

    def test_pixels_of_images_are_not_drawn(self):
        """Wherever an image is drawn: placed, clipped, inside a form, inline."""
        bars = Image.new("L", (200, 40), 255)
        for x in range(10, 190, 8):  # strokes, as letters have
            ImageDraw.Draw(bars).rectangle([x, 10, x + 3, 30], fill=0)
        pg = Page()
        pg.image(bars, (60, 500, 200, 40))
        pg.image(bars, (40, 400, 300, 60), clip=(60, 400, 200, 60))
        pg.image(bars, (60, 300, 200, 40), form=True)
        pg.inline(bars, (60, 200, 200, 40))
        inks = self.inks(pg)
        for y in (500, 410, 300, 200):
            self.assertFalse(inks.drawn(self.box(80, y + 12, 150, 16)), y)

    def test_an_inherited_turn_and_size(self):
        """A page whose size and /Rotate come from the page tree renders turned, as OCR's render does."""
        pg = Page().rect(60, 500, 100, 10)
        pdf = write_pdf(self.tmp / "t.pdf", [pg], rotate_tree=90)
        inks = pdf_source.page_inks(pdf, [1], self.tmp / "inks")[1]
        h, w = inks.shown.shape
        self.assertGreater(w, h)  # shown turned: wider than tall
        ref = self.tmp / "ref.png"
        pdf_source.render_page(pdf, 1, ref, dpi=pdf_source.INK_DPI)
        with Image.open(ref) as im:
            self.assertEqual(im.size, (w, h))

    def test_which_layer_words_are_seen(self):
        """Drawn over a picture: seen. Covered by a picture laid over it (a scan over its own text), or
        invisible (an OCR layer): not seen."""
        pg = Page().text("the old miller counted herons", 60, 500).image(picture(6, seed=9), (40, 470, 350, 60))
        pg.image(tint(), (40, 280, 350, 60)).text("the old miller counted herons", 60, 300)
        pg.text("the old miller counted herons", 60, 200, mode="invisible")
        inks = self.inks(pg)
        self.assertFalse(inks.seen(self.box(60, 497, 160, 12)))
        self.assertTrue(inks.seen(self.box(60, 297, 160, 12)))
        self.assertFalse(inks.seen(self.box(60, 197, 160, 12)))

    def test_an_unreadable_pdf_gives_no_evidence(self):
        bad = self.tmp / "bad.pdf"
        bad.write_bytes(b"%PDF-1.4 not a pdf")
        self.assertEqual(pdf_source.page_inks(bad, [1], self.tmp / "inks"), {})


class Regions(unittest.TestCase):
    """`figure_regions` with the renders: a picture the layer reads (an OCR layer over a scan) is no figure;
    vector lettering seen over a picture doesn't make it a page."""

    @staticmethod
    def layer(n: int) -> dict:
        lines = [{"text": "word", "words": [{"text": "word", "box": [50, 50 + 20 * k, 30, 10]}]} for k in range(n)]
        return {"width": 400, "height": 600, "lines": lines}

    class Inks:
        def __init__(self, seen: bool) -> None:
            self._seen = seen

        def seen(self, box) -> bool:
            return self._seen

        def drawn(self, box) -> bool:
            return self._seen

    def test_a_picture_under_seen_lettering_is_a_figure(self):
        page = (0.0, 0.0, 1.0, 1.0)  # a background texture, or a full-bleed plate
        self.assertEqual(pdf_source.figure_regions([page], self.layer(30), 0, self.Inks(True)), [page])  # type: ignore[arg-type]

    def test_a_picture_under_an_unseen_layer_is_a_page(self):
        page = (0.0, 0.0, 1.0, 1.0)
        self.assertEqual(pdf_source.figure_regions([page], self.layer(3), 0, self.Inks(False)), [])  # type: ignore[arg-type]
        self.assertEqual(pdf_source.figure_regions([page], self.layer(2), 0, self.Inks(False)), [page])  # type: ignore[arg-type]

    def test_without_renders_every_layer_word_counts(self):
        page = (0.0, 0.0, 1.0, 1.0)
        self.assertEqual(pdf_source.figure_regions([page], self.layer(3)), [])

    def test_no_render_no_excuse(self):
        self.assertIsNone(pdf_source.figure_test([(0, 0, 1, 1)], None))
        self.assertIsNone(pdf_source.figure_test([], arrays(True, False)))


# ---------------------------------------------------------------- whole decisions, with Vision (macOS)
def _caption(pg: Page, y: float, n: int) -> None:
    pg.text(f"Figure {n}. Herons counted along the copper shore at dawn", 54, y, 9)


def correct_books() -> dict[str, list[Page]]:
    """Illustrated layouts with correct layers that 1.3.2 replaced."""
    plain = Page().body(590, 60, 1)
    bleed = Page().image(picture(14, (900, 1170), 6), (0, 88, W, 560))  # a full-bleed plate, 86% of the page
    _caption(bleed, 66, 2)
    clip = Page().body(590, 420, 3).body(200, 60, 4)
    clip.image(picture(16, (900, 600), 7), (30, 205, 372, 248), clip=(54, 225, 324, 190))  # cropped by its frame
    _caption(clip, 212, 3)
    labels = Page().image(picture(20, (900, 900), 8, ground=225), (54, 280, 324, 324))
    labels.text("The Northern Valleys", 140, 580, 13).text("Scale 0 50 100 km", 64, 290, 7).text("N", 350, 580, 10)
    _caption(labels, 262, 4)
    labels.body(240, 60, 5)
    textured = [Page().image(texture(), (0, 0, W, H)).body(590, 60, 9)]
    figure = Page().image(texture(), (0, 0, W, H)).body(590, 450, 10)
    figure.image(picture(18, seed=11), (54, 225, 324, 216))
    _caption(figure, 210, 5)
    figure.body(190, 60, 12)
    return {
        "bleed": [plain, bleed],
        "clipped": [plain, clip],
        "labelled": [plain, labels],
        "textured": textured + [figure],
    }


def wrong_books() -> dict[str, list[Page]]:
    """Layers that lack a part of a page whose lines are drawn as outlines over or under an image: the image
    must not excuse them. And a substituted layer on a page with a small ornament, which must rebuild."""
    lower = lambda y0: lambda k: "outline" if 590 - 15 * k < y0 else "text"  # noqa: E731
    tinted = Page().image(tint(), (48, 60, 336, 280)).body(590, 60, 21, lower(330))
    faint = Page().body(590, 60, 22, lower(330)).image(picture(0, seed=3), (48, 60, 336, 280), alpha=0.02)
    strips = Page()
    for k in range(36):
        y = 590 - 15 * k
        if k % 2:
            strips.image(Image.new("L", (8, 8), 255), (54, y - 3, 324, 14))
    strips.body(590, 60, 23, lambda k: "outline" if k % 2 else "text")
    orn = Page().text("Chapter Two", 170, 590, 18).image(picture(0, (300, 120), 4), (156, 530, 120, 48))
    rng = random.Random(24)
    for k in range(28):
        y, words = 500 - 15 * k, [rng.choice(BANK) for _ in range(8)]
        layer = [rng.choice(OTHER) if rng.random() < 0.35 else w for w in words]
        orn.text(" ".join(words), 54, y, 11, "outline").text(" ".join(layer), 54, y, 11, "invisible")
    plain = Page().body(590, 60, 25)
    return {"tinted": [plain, tinted], "faint": [plain, faint], "strips": [plain, strips], "ornament": [plain, orn]}


def scan_over_text(missing_every: int = 0) -> Page:
    """A scanned page laid over its own text layer (drawn text, covered by the page image), as some scanning
    apps write it; with `missing_every`, every so many lines are missing from the layer."""
    rng = random.Random(41)
    lines = [" ".join(rng.choice(BANK) for _ in range(8)) for _ in range(34)]
    k2 = 2  # the scan's pixels per point
    scan = Image.new("L", (W * k2, H * k2), 250)
    d, f = ImageDraw.Draw(scan), _font(11 * k2)
    pg = Page()
    for k, t in enumerate(lines):
        y = 590 - 15 * k
        d.text((54 * k2, (H - y - 9) * k2), t, fill=15, font=f)
        if not missing_every or k % missing_every:
            pg.text(t, 54, y)
    return pg.image(scan, (0, 0, W, H))


@unittest.skipUnless(MAC and _ttf(), "needs macOS Vision")
class Decisions(TempWorkspace):
    """The decision on generated books (OCR'd for real, no pipeline): correct illustrated layers are kept; a
    layer missing lines drawn over or under an image is not; a figure drawn with outlined labels stops for
    review."""

    def decide(self, name: str, pages: list[Page]) -> tuple[str, dict]:
        from bookcap import ocr as ocr_mod

        pdf = write_pdf(self.tmp / f"{name}.pdf", pages)
        with tempfile.TemporaryDirectory(dir=self.tmp) as td:
            per = pdf_source.page_text_and_ink(pdf, Path(td))
        sample = pdf_source.layer_sample(per)
        renders = pdf_source.render_pages(pdf, sample, self.tmp / f"r-{name}")
        res = ocr_mod.ocr_images([renders[p] for p in sample], self.tmp / "ocr", "en-US", 2)
        layers = [p["layer"] for p in per]
        checks = pdf_source.check_text_layer(pdf, layers, {p: res[renders[p]] for p in sample}, self.tmp / f"i-{name}")
        texts = {p: "\n".join(ln["text"] for ln in layers[p - 1]["lines"]) for p in checks}
        v = pdf_source.layer_verdict(checks, texts, "en-US")
        return ("rebuild" if v["bad"] else "review" if v["review"] else "keep"), checks

    def test_correct_illustrated_layers_are_kept(self):
        for name, pages in correct_books().items():
            with self.subTest(name):
                verdict, checks = self.decide(name, pages)
                self.assertEqual(verdict, "keep", checks)
                self.assertTrue(any(c.get("figure_words", 0) > 3 for c in checks.values()), checks)

    def test_missing_lines_over_or_under_an_image_are_not_excused(self):
        for name, pages in wrong_books().items():
            with self.subTest(name):
                verdict, checks = self.decide(name, pages)
                if name == "ornament":
                    self.assertEqual(verdict, "rebuild", checks)
                else:  # every layer word is printed and the missing lines are drawn as shapes: for review
                    self.assertEqual(verdict, "review", checks)
                    self.assertLess(checks[2]["recall"], pdfverify.LAYER_MATCH_MIN)
                    self.assertEqual(checks[2].get("figure_words", 0), 0, checks[2])

    def test_a_scan_over_its_own_text_is_compared_with_every_word(self):
        """The page image covers the layer's words: it is the page, not a figure. A layer missing every third
        line is rebuilt; a whole one is kept."""
        verdict, checks = self.decide("scan-whole", [scan_over_text(), scan_over_text()])
        self.assertEqual(verdict, "keep", checks)
        verdict, checks = self.decide("scan-short", [scan_over_text(), scan_over_text(3)])
        self.assertEqual(verdict, "rebuild", checks)
        self.assertEqual(checks[2]["figure_words"], 0, checks[2])

    def test_outlined_labels_stop_for_review(self):
        """A vector diagram whose labels are outlines: no layer has them, and nothing tells them from a layer
        missing text: the book stops for review, it isn't rebuilt."""
        pg = Page().body(590, 380, 31)
        for k in range(9):
            x, y = 54 + (k % 3) * 110, 330 - (k // 3) * 48
            pg.rect(x, y, 100, 34, grey=0.85)
            pg.text(f"{BANK[k]} {BANK[k + 9]}", x + 4, y + 20, 8, "outline").text(OTHER[k], x + 4, y + 8, 8, "outline")
        pg.body(160, 60, 32)
        verdict, checks = self.decide("diagram", [Page().body(590, 60, 33), pg])
        self.assertEqual(verdict, "review", checks)
        self.assertEqual(checks[2]["drawn"], 1.0)


@unittest.skipUnless(MAC and _ttf(), "needs macOS Vision")
class ReviewRun(TempWorkspace):
    def redo(self, book_id: str, choice: str) -> None:
        import contextlib
        import io

        from bookcap import cli

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(["redo", book_id, "--stage", "acquire", "--text-layer", choice])
        self.assertIn(code, (0, 3), out.getvalue())  # 3: the book stopped for review

    def test_a_layer_missing_drawn_lines_stops_the_book(self):
        """The whole run: the layer is kept, not replaced, and the book waits at NEEDS_REVIEW at its acquire
        stage, with the command that keeps the layer. Going there from a replaced layer takes the earlier
        run's Markdown out of output/ and puts the kept PDF in place of the rebuilt one (no second copy);
        `--text-layer keep` then finishes the book with that PDF."""
        from bookcap import library, status
        from bookcap.pipeline import Pipeline

        pdf = write_pdf(self.tmp / "tinted.pdf", wrong_books()["tinted"])
        self.cfg.ocr_languages = "en-US"
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Tinted", "author": "Tester"})
        Pipeline(self.cfg, b, log=lambda s: None).run()
        b.load()
        self.assertEqual(b.state, "NEEDS_REVIEW")
        self.assertEqual(b.stage("acquire")["mode"], "preserve")
        self.assertEqual(b.stage("acquire")["text_layer_figure_pages"], [2])
        hint = next(s["detail"] for s in b.m["suspects"] if s["kind"] == "text_layer_figure_pages")
        self.assertIn(f"`bin/bookcap redo {b.book_id} --stage acquire --text-layer keep`", hint)
        self.assertEqual(status.book_status(b)["stage"], "acquire")
        out = b.output_dir
        self.assertEqual(list(out.glob("*.md")), [])

        self.redo(b.book_id, "replace")  # rebuilt from OCR: PDF_READY, with its Markdown
        b = library.resolve(self.cfg, b.book_id)
        self.assertEqual((b.state, b.stage("acquire")["mode"]), ("PDF_READY", "rebuild"))
        rebuilt = Path(b.m["artifacts"]["searchable_pdf"]["path"])
        self.assertEqual([p.name for p in out.glob("*.pdf")], [rebuilt.name])
        self.assertEqual(len(list(out.glob("*.md"))), 1)

        self.redo(b.book_id, "check")  # back to the check: review again
        b = library.resolve(self.cfg, b.book_id)
        self.assertEqual(b.state, "NEEDS_REVIEW")
        self.assertEqual(list(out.glob("*.md")), [])  # the replaced layer's text is gone
        self.assertNotIn("full_text_draft", b.m["artifacts"])
        self.assertEqual([p.name for p in out.glob("*.pdf")], [rebuilt.name])  # the PDF, replaced in place
        kept = rebuilt.read_bytes()

        self.redo(b.book_id, "keep")
        b = library.resolve(self.cfg, b.book_id)
        self.assertEqual((b.state, b.stage("acquire")["mode"]), ("PDF_READY", "preserve"))
        self.assertEqual([p.name for p in out.glob("*.pdf")], [rebuilt.name])
        self.assertEqual(rebuilt.read_bytes(), kept)
        self.assertEqual(len(list(out.glob("*.md"))), 1)


class StatusStage(OneBook):
    """`status` and `show` name the acquire stage for a book held at the text-layer review (the decision is
    `redo --stage acquire --text-layer …`), not the next stage, which hasn't run."""

    def test_status_names_the_acquire_stage_for_a_text_layer_review(self):
        b = self.book
        b.m["state"] = "NEEDS_REVIEW"
        for st in ("acquire", "ocr", "analyze", "pdf", "validate"):  # validation stopped the book
            b.m["stages"][st] = {"status": "done"}
        b.m["validation"] = {"blocking": ["text_layer_figure_pages: the text layer was kept, but …"]}
        self.assertEqual(status_mod.book_status(b)["stage"], "acquire")
        b.m["validation"] = {"blocking": ["completeness unverified: …"]}
        self.assertEqual(status_mod.book_status(b)["stage"], "structure")  # the next stage, as before


if __name__ == "__main__":
    unittest.main()
