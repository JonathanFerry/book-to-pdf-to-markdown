"""Which of OCR's words are pixels of a picture is told by rendering, not by where images are.

Since 1.3.2 OCR's words on a placed image were left out of a page's words, so that a correct layer of an
illustrated book was kept. Where an image lay was taken as proof that the words there were its pixels. That was
wrong both ways: a layer missing a third of a page passed whenever an image (a light tint, a white strip, a
2%-opacity picture) lay under or over the missing lines, and correct layers were still replaced when a figure
was a full-bleed plate, cropped by a clip path, labelled with vector text, or set on a page texture. A sampled
page with images is now rendered once more without them: a word is left out only when its ink leaves that
render (or what stays is not what the page shows). A failing page whose layer lacks words drawn as shapes (no
text), and has only printed ones, stops the book for review instead of rebuilding it; a layer with words the
page doesn't print is rebuilt, figure or not.

The render without images was drawn on one grey ground, so lettering near that grey (light grey, yellow, most
pastels) over a dark picture left no ink there and was taken for the picture's pixels: a layer missing it was
kept. It is now rendered on a white and on a black ground, and a pixel is drawn where the two agree, whatever
its colour. Touching images (a scan cut into strips) are one picture, so a layer on some strips can't excuse
the others; only words the layer lacks are left out; and a picture painted through a tiling pattern is an
image. Every text here is invented, and every PDF is generated here."""

from __future__ import annotations

import itertools
import random
import tempfile
import unittest
from collections import Counter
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
        self.patterns: list[tuple[str, str, tuple]] = []

    def text(self, s: str, x: float, y: float, size: float = 11, mode: str = "text", colour: str = "0 g") -> Page:
        """mode: text (drawn, in the layer), outline (drawn as shapes, not in the layer), invisible (in the
        layer, not drawn). colour: its fill colour operator ("0.8 g", "1 0.85 0 rg")."""
        s = s.replace("(", "").replace(")", "")
        if mode == "outline":
            self.ops.append(f"q {colour} {outlined(s, x, y, size)} Q")
        else:
            tr = "3 Tr " if mode == "invisible" else ""
            self.ops.append(f"q {colour} BT {tr}/F1 {size} Tf {x:.2f} {y:.2f} Td ({s}) Tj ET Q")
        return self

    def rect(self, x: float, y: float, w: float, h: float, grey: float = 0, colour: str | None = None) -> Page:
        self.ops.append(f"q {colour or f'{grey} g'} {x} {y} {w} {h} re f Q")
        return self

    def patterned(self, im: Image.Image, box) -> Page:
        """A picture drawn as the cell of a tiling pattern that fills its box (no image is drawn directly)."""
        name = f"Im{len(self.images)}"
        self.images.append((name, im))
        pname = f"P{len(self.patterns)}"
        self.patterns.append((pname, name, tuple(box)))
        x, y, w, h = box
        self.ops.append(f"q /Pattern cs /{pname} scn {x} {y} {w} {h} re f Q")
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

    def body(self, y0: float, y1: float, seed: int, mode=lambda k: "text", x: float = 54, colour: str = "0 g") -> Page:
        rng = random.Random(seed)
        y, k = y0, 0
        while y > y1:
            self.text(" ".join(rng.choice(BANK) for _ in range(8)), x, y, 11, mode(k), colour)
            y -= 15
            k += 1
        return self


def to_unicode(swap) -> bytes:
    """A ToUnicode CMap for codes 32-126 that maps each to itself, or to `swap(c)` (a font's broken encoding: the
    page shows its letters, and its text layer reads others)."""
    pairs = [f"<{c:02X}> <{ord(swap(chr(c))):04X}>" for c in range(32, 127)]
    return (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CIDSystemInfo << /Registry (Adobe) "
        "/Ordering (UCS) /Supplement 0 >> def /CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
        "1 begincodespacerange <00> <FF> endcodespacerange\n"
        f"{len(pairs)} beginbfchar\n" + "\n".join(pairs) + "\nendbfchar endcmap CMapName currentdict /CMap "
        "defineresource pop end end\n"
    ).encode()


def write_pdf(path: Path, pages: list[Page], rotate_tree: int | None = None, swap=None) -> Path:
    """The pages as a PDF; `swap`: the text layer reads each letter c as swap(c) (`to_unicode`)."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
    )
    if swap is not None:
        font.ToUnicode = pikepdf.Stream(pdf, to_unicode(swap))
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
        patterns = pikepdf.Dictionary()
        for pname, iname, (x, y, w, h) in pg.patterns:
            cell = pikepdf.Stream(pdf, f"q {w} 0 0 {h} 0 0 cm /{iname} Do Q".encode())
            cell.PatternType, cell.PaintType, cell.TilingType = 1, 1, 1
            cell.BBox, cell.XStep, cell.YStep, cell.Matrix = [0, 0, w, h], w, h, [1, 0, 0, 1, x, y]
            cell.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary({f"/{iname}": xobjects[f"/{iname}"]}))
            patterns[f"/{pname}"] = pdf.make_indirect(cell)
            del xobjects[f"/{iname}"]  # drawn only through the pattern
        res = pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=font), XObject=xobjects, ExtGState=gstates, Pattern=patterns
        )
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
def arrays(shown_glyph: bool, bare_glyph: bool, shown_ground: int = 255, glyph: int = 0, filled: int | None = None):
    """A word's box, 20 x 80 pixels: the page's render (`shown`) and the renders without images on a white and a
    black ground, with or without glyph strokes (of grey `glyph`) in each. `filled`: the page is filled with this
    grey under its pictures (the same on both grounds)."""
    shown = np.full((20, 80), shown_ground, np.uint8)
    white = np.full((20, 80), 255 if filled is None else filled, np.uint8)
    black = np.full((20, 80), 0 if filled is None else filled, np.uint8)
    for x in range(4, 76, 6):  # strokes, 2 pixels wide
        if shown_glyph:
            shown[4:16, x : x + 2] = glyph
        if bare_glyph:
            white[4:16, x : x + 2] = glyph
            black[4:16, x : x + 2] = glyph
    return pdf_source.PageInks(shown, white, black)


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

    def test_lettering_of_any_colour_over_a_dark_picture_is_drawn(self):
        """White, light grey (0.6-0.85) or yellow (grey 226) lettering over a dark photograph: drawn, the same on
        both grounds. The same pixels in the picture are not."""
        for glyph in (153, 184, 204, 217, 226, 255):
            with self.subTest(glyph):
                self.assertTrue(arrays(True, True, shown_ground=40, glyph=glyph).drawn(WHOLE))
                self.assertFalse(arrays(True, False, shown_ground=40, glyph=glyph).drawn(WHOLE))

    def test_dark_lettering_over_a_light_picture(self):
        self.assertTrue(arrays(True, True, shown_ground=230).drawn(WHOLE))
        self.assertFalse(arrays(True, False, shown_ground=230).drawn(WHOLE))

    def test_lettering_over_a_picture_on_a_filled_page(self):
        """A page filled white under its picture: the fill is the same on both grounds, but it is flat, not ink.
        Lettering over the picture is drawn; pixels of the picture, light or dark, are not."""
        self.assertTrue(arrays(True, True, shown_ground=40, glyph=204, filled=255).drawn(WHOLE))
        self.assertTrue(arrays(True, True, shown_ground=235, glyph=20, filled=255).drawn(WHOLE))
        self.assertFalse(arrays(True, False, shown_ground=235, glyph=20, filled=255).drawn(WHOLE))
        self.assertFalse(arrays(True, False, shown_ground=40, glyph=204, filled=255).drawn(WHOLE))

    def test_renders_of_another_size_are_refused(self):
        with self.assertRaises(ValueError):
            pdf_source.PageInks(np.zeros((10, 10)), np.zeros((10, 11)), np.zeros((10, 11)))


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
        line = "the old miller counted herons"
        pg = Page()
        pg.image(tint(), (40, 400, 350, 60))  # a light tint under a line
        pg.text(line, 60, 420, mode="outline")
        pg.text(line, 60, 300, mode="outline")  # a line under a 2%-opacity picture
        pg.image(picture(0, seed=2), (40, 280, 350, 60), alpha=0.02)
        pg.image(Image.new("L", (8, 8), 255), (40, 200, 350, 16))  # a white strip
        pg.text(line, 60, 203)
        pg.image(picture(0, ground=30), (40, 100, 350, 60))  # white lettering over a dark picture
        pg.text(line, 60, 120, colour="1 g")
        inks = self.inks(pg)
        for y in (420, 300, 203, 120):
            self.assertTrue(inks.drawn(self.box(60, y - 2, 150, 10)), y)

    def test_light_and_coloured_lettering_over_a_dark_picture_is_drawn(self):
        """Lettering in grey 0.6-0.85 or yellow over a dark banner: drawn, outlines or text. The same lettering
        as pixels of the banner: not drawn."""
        colours = ("0.6 g", "0.72 g", "0.85 g", "1 g", "1 0.85 0 rg")
        pg = Page()
        pg.image(Image.new("RGB", (40, 40), (35, 35, 35)), (40, 330, 350, 270))
        for k, colour in enumerate(colours):
            pg.text("the old miller counted herons", 60, 580 - 18 * k, 11, "outline", colour)
            pg.text("the old miller counted herons", 230, 580 - 18 * k, 9, "text", colour)
        banner = Image.new("RGB", (700, 250), (35, 35, 35))
        d, f = ImageDraw.Draw(banner), _font(22)
        for k, rgb in enumerate(((153, 153, 153), (184, 184, 184), (217, 217, 217), (255, 255, 255), (255, 217, 0))):
            d.text((20, 10 + 44 * k), "the old miller counted herons", fill=rgb, font=f)
        pg.image(banner, (40, 60, 350, 125))
        inks = self.inks(pg)
        for k, colour in enumerate(colours):
            with self.subTest(colour):
                self.assertTrue(inks.drawn(self.box(60, 578 - 18 * k, 150, 10)))
                self.assertTrue(inks.drawn(self.box(230, 578 - 18 * k, 120, 8)))
                self.assertFalse(inks.drawn(self.box(50, 185 - 5 - 22 * (k + 1), 150, 12)))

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

    def test_a_picture_drawn_through_a_tiling_pattern(self):
        """A figure painted as a pattern's cell is an image box, and its pixels are not drawn."""
        bars = Image.new("L", (200, 40), 255)
        for x in range(10, 190, 8):
            ImageDraw.Draw(bars).rectangle([x, 10, x + 3, 30], fill=0)
        pg = Page().patterned(bars, (60, 300, 200, 40)).text("the old miller counted herons", 60, 500)
        pdf = write_pdf(self.tmp / "pat.pdf", [pg])
        boxes = pdf_source.page_image_boxes(pdf, [1])[1]
        self.assertEqual(len(boxes), 1)
        for got, want in zip(boxes[0], self.box(60, 300, 200, 40), strict=True):
            self.assertAlmostEqual(got, want, places=3)
        inks = pdf_source.page_inks(pdf, [1], self.tmp / "inks")[1]
        self.assertFalse(inks.drawn(self.box(80, 312, 150, 16)))
        self.assertTrue(inks.drawn(self.box(60, 498, 150, 10)))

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

    def test_a_scan_in_strips_is_one_picture(self):
        """Strips that share their edges are one picture: the layer on some of them makes all of them the page's
        picture (its other strips are not figures)."""
        strips = [(0.1, 0.1 + 0.13 * k, 0.9, 0.1 + 0.13 * (k + 1)) for k in range(6)]
        self.assertEqual(pdf_source.picture_regions(strips), [(0.1, 0.1, 0.9, 0.88)])

        class Some:  # the layer's words are unseen (an OCR layer) on the strips with an even index
            seen = staticmethod(lambda box: int(((box[1] + box[3]) / 2 - 0.1) / 0.13) % 2 == 1)

        lines = [
            {"text": "word", "words": [{"text": "word", "box": [50 + 60 * j, 70 + 13 * k, 30, 8]}]}
            for k in range(36)
            for j in range(3)
        ]
        layer = {"width": 400, "height": 600, "lines": lines}
        self.assertEqual(pdf_source.figure_regions(strips, layer, 0, Some()), [])  # type: ignore[arg-type]
        self.assertEqual(pdf_source.figure_regions(strips[1::2], layer, 0, Some()), strips[1::2])  # type: ignore[arg-type]

    def test_a_figure_in_tiles_is_one_figure(self):
        tiles = [(0.2 + 0.15 * i, 0.3 + 0.1 * j, 0.35 + 0.15 * i, 0.4 + 0.1 * j) for i in range(2) for j in range(2)]
        region = pdf_source.picture_regions(tiles)
        self.assertEqual(len(region), 1)
        self.assertEqual(pdf_source.figure_regions(tiles, self.layer(3), 0, self.Inks(True)), region)  # type: ignore[arg-type]

    def test_pictures_apart_stay_apart(self):
        """Two figures a line apart, or meeting at a corner only, are two pictures."""
        a, b = (0.1, 0.1, 0.5, 0.3), (0.1, 0.32, 0.5, 0.5)
        self.assertEqual(len(pdf_source.picture_regions([a, b])), 2)
        self.assertEqual(len(pdf_source.picture_regions([a, (0.5, 0.3, 0.9, 0.5)])), 2)
        self.assertEqual(len(pdf_source.picture_regions([a, (0.1, 0.3005, 0.5, 0.5)])), 1)

    def test_a_scan_with_a_separate_picture_has_no_figures(self):
        """Pictures covering most of the page, the layer read on one: a scan, its other pictures included."""
        scan, photo = (0.05, 0.05, 0.95, 0.6), (0.05, 0.65, 0.95, 0.95)
        lines = [{"text": "w", "words": [{"text": "w", "box": [60, 60 + 12 * k, 30, 8]}]} for k in range(20)]
        layer = {"width": 400, "height": 600, "lines": lines}
        self.assertEqual(pdf_source.figure_regions([scan, photo], layer, 0, self.Inks(False)), [])  # type: ignore[arg-type]
        small = (0.3, 0.7, 0.5, 0.8)  # the same with a small photo and a small scan: the photo is a figure
        self.assertEqual(
            pdf_source.figure_regions([(0.05, 0.05, 0.5, 0.5), small], layer, 0, self.Inks(False)), [small]
        )  # type: ignore[arg-type]

    def test_a_picture_under_most_of_the_text_is_the_background(self):
        """A figure covering half the page or more with more than half of the layer's words on it is the page's
        background: its words are the page's text, never lettering over a picture. A banner under half of them,
        or a large picture under a few, is a picture with lettering on it."""
        words = [(0.1, y, 0.3, y + 0.01) for y in (0.1, 0.2, 0.3, 0.6, 0.7, 0.8)]
        whole, lower, small = (0, 0, 1, 1), (0, 0.5, 1, 1), (0, 0.55, 1, 0.9)
        self.assertEqual(pdf_source.backgrounds([whole], words), [whole])
        self.assertEqual(pdf_source.backgrounds([lower, small], words), [])  # three of six words: not most
        self.assertEqual(pdf_source.backgrounds([lower], words + [(0.1, 0.9, 0.3, 0.91)]), [lower])
        self.assertEqual(pdf_source.backgrounds([small], words + [(0.1, 0.85, 0.3, 0.86)] * 4), [])  # 35% of it

    def test_no_lettering_over_the_background(self):
        """Seen words over a picture are lettering; over the picture the page is set on, they are its text."""
        layer = self.layer(10)  # words at y 50-230 of 600, x 50-80 of 400
        top = (0.1, 0.05, 0.3, 0.2)  # a small picture under the first four words
        self.assertEqual(pdf_source.lettering_on_figures(layer, [top], self.Inks(True)), {0, 1, 2, 3})
        self.assertEqual(pdf_source.lettering_on_figures(layer, [(0, 0, 1, 1)], self.Inks(True)), set())
        self.assertEqual(pdf_source.lettering_on_figures(layer, [(0, 0, 1, 1), top], self.Inks(True)), {0, 1, 2, 3})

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


def busy(seed: int = 7) -> Image.Image:
    """A dark, busy photograph-like picture."""
    rng = random.Random(seed)
    im = Image.new("L", (900, 560), 40)
    d = ImageDraw.Draw(im)
    for _ in range(2500):
        x, y, r = rng.randrange(900), rng.randrange(560), rng.randrange(4, 30)
        d.ellipse([x, y, x + r, y + r], fill=rng.randrange(0, 255))
    return im


def banner(colour: str, mode: str, seed: int, picture_im: Image.Image | None = None) -> list[Page]:
    """A plain page, then a page whose lower half is lettering in `colour` over a dark picture: in the layer
    (mode "text") or drawn as outlines the layer lacks ("outline")."""
    pg = Page().body(590, 345, seed)
    pg.image(picture_im or Image.new("RGB", (40, 40), (35, 35, 35)), (48, 60, 336, 275))
    pg.body(320, 70, seed + 1, lambda k: mode, colour=colour)
    return [Page().body(590, 60, seed + 2), pg]


def scan_in_strips(rows: int, layered) -> Page:
    """A page scanned at 2 pixels per point and placed as `rows` touching strips, with an invisible OCR layer
    over the lines of the strips `layered` picks (by index)."""
    rng = random.Random(51)
    lines = [" ".join(rng.choice(BANK) for _ in range(8)) for _ in range(34)]
    k2, top, bottom = 2, 600, 80
    scan = Image.new("L", (W * k2, H * k2), 250)
    d, f = ImageDraw.Draw(scan), _font(11 * k2)
    pg = Page()
    for k, t in enumerate(lines):
        y = 590 - 15 * k
        d.text((54 * k2, (H - y - 9) * k2), t, fill=15, font=f)
        if layered(min(rows - 1, int((top - y) / ((top - bottom) / rows)))):
            pg.text(t, 54, y, mode="invisible")
    step = (top - bottom) / rows
    for r in range(rows):
        y1 = top - r * step  # the strip's top, in points from the bottom
        crop = scan.crop((0, round((H - y1) * k2), W * k2, round((H - y1 + step) * k2)))
        pg.image(crop, (0, y1 - step, W, step))
    return pg


BANNER = (48 / W, (H - 335) / H, 384 / W, (H - 60) / H)  # the banner's picture, as shares of the page (from the top)


def _on(box, region) -> bool:
    return pdfverify.inside(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), region)


def ocr_like(layer: dict, read=lambda k: True, region=BANNER, misread=lambda k: False) -> dict:
    """What OCR at 300 dpi would read of a page whose text layer is `layer` (a correct one, read from the PDF):
    its words, in pixels, keeping of those on `region` the ones `read` picks (by their order there), and
    misreading those `misread` picks (a letter wrong: "lanterm")."""
    k, f = 300 / 72, 0
    w, h = float(layer["width"]), float(layer["height"])
    lines = []
    for ln in layer["lines"]:
        kept = []
        for wd in ln["words"]:
            x0, y0, bw, bh = wd["box"]
            if _on((x0 / w, y0 / h, (x0 + bw) / w, (y0 + bh) / h), region):
                f += 1
                if not read(f - 1):
                    continue
                if misread(f - 1):
                    wd = {**wd, "text": wd["text"][:-1] + ("m" if wd["text"][-1] != "m" else "n")}
            kept.append({"text": wd["text"], "box": [v * k for v in wd["box"]]})
        if kept:
            text = " ".join(x["text"] for x in kept)
            lines.append({"text": text, "confidence": 1.0, "box": [v * k for v in ln["box"]], "words": kept})
    return {"width": w * k, "height": h * k, "lines": lines}


def tokens_on(reading: dict, region) -> list[str]:
    """A reading's words whose centre is on `region` (shares of the page)."""
    return [
        t for _ln, wd, box in pdfverify._word_boxes(reading) if _on(box, region) for t in pdfverify.words(wd["text"])
    ]


def verdict_of(pdf: Path, layers: list[dict], ocr: dict[int, dict], workdir: Path) -> tuple[str, dict]:
    checks = pdf_source.check_text_layer(pdf, layers, ocr, workdir)
    texts = {p: "\n".join(ln["text"] for ln in layers[p - 1]["lines"]) for p in checks}
    v = pdf_source.layer_verdict(checks, texts, "en-US")
    return ("rebuild" if v["bad"] else "review" if v["review"] else "keep"), checks


@unittest.skipUnless(_ttf(), "needs a TrueType font for outlined lettering")
class Yields(TempWorkspace):
    """The decision on the real PDF and its renders, with OCR's reading made from the correct layer, reading any
    share of the lettering over a picture: what OCR makes of light lettering over a busy photograph differs
    between macOS versions, and so does how much of it it reads. A layer that has the lettering is never
    rebuilt (every word it has is printed): it is kept while what OCR misreads or doesn't find of it is a
    minority (15% of the page's layer words, a third of the lettering), and stops for review beyond that. A
    layer that lacks it stops for review once OCR reads enough of it to fail the check (90% of the page's words
    in the layer), misread or not; when OCR reads (almost) none of it, nothing shows the layer lacks it, and it
    is kept. A page set on a picture (a texture under all its text) has no lettering: a layer with a letter
    swapped throughout, or with other words, is rebuilt there as anywhere."""

    def layers(self, name: str, pages: list[Page], swap=None) -> tuple[Path, list[dict]]:
        pdf = write_pdf(self.tmp / f"{name}.pdf", pages, swap=swap)
        with tempfile.TemporaryDirectory(dir=self.tmp) as td:
            return pdf, [p["layer"] for p in pdf_source.page_text_and_ink(pdf, Path(td))]

    def test_lettering_over_a_picture_whatever_ocr_reads_of_it(self):
        # (share of the lettering OCR reads, every how many of those it misreads) where the layer that has the
        # lettering is kept: what is left out is 15% of the page's 272 words or fewer. The page has 136 words of
        # lettering. 0.75: 34 not read; 0.85 and 10: 20 not read and 12 misread; 1 and 10: 14 misread (the page
        # agrees whole).
        kept = {(0.75, 0), (0.85, 0), (0.85, 10), (1, 0), (1, 10)}
        for colour, im in (("1 g", busy()), ("0.75 g", None), ("1 0.85 0 rg", busy(9))):
            has, truth = self.layers("has", banner(colour, "text", 70, im))
            lacks, lacking = self.layers("lacks", banner(colour, "outline", 70, im))
            n = len(tokens_on(truth[1], BANNER))
            self.assertGreater(n, 130)
            for share, wrong in itertools.product((0, 0.05, 0.25, 0.5, 0.75, 0.85, 1), (0, 10, 2, 1)):
                with self.subTest(colour=colour, share=share, misread_every=wrong):
                    reading = ocr_like(
                        truth[1], lambda k, m=share * n: k < m, misread=lambda k, e=wrong: e and k % e == 0
                    )
                    ocr = {1: ocr_like(truth[0]), 2: reading}
                    verdict, checks = verdict_of(has, truth, ocr, self.tmp / "i-has")
                    self.assertEqual(verdict, "keep" if (share, wrong) in kept else "review", checks)
                    verdict, checks = verdict_of(lacks, lacking, ocr, self.tmp / "i-lacks")
                    self.assertEqual(verdict, "keep" if share <= 0.05 else "review", checks)

    def test_lettering_ocr_reads_as_other_words(self):
        """OCR reads the lettering as words unlike it (the picture's light and dark read as letters): the layer
        that has the lettering is never rebuilt for it, since its other words are printed. A few such words
        pass; a third of the lettering or more stops for review."""
        has, truth = self.layers("has", banner("1 g", "text", 70, busy()))
        for every, want in ((20, "keep"), (3, "review"), (1, "review")):
            with self.subTest(every=every):
                reading = ocr_like(truth[1])
                k = 0
                for ln in reading["lines"]:
                    for wd in ln["words"]:
                        if _on(_share_box(wd["box"], reading), BANNER):
                            if k % every == 0:
                                wd["text"] = "qzxv"
                            k += 1
                    ln["text"] = " ".join(wd["text"] for wd in ln["words"])
                verdict, checks = verdict_of(has, truth, {1: ocr_like(truth[0]), 2: reading}, self.tmp / "i-g")
                self.assertEqual(verdict, want, checks)

    def test_a_page_set_on_a_texture(self):
        """Every page on a paper texture (an image under all of its text): a correct layer is kept, also when OCR
        misreads a word in twenty; a layer that reads "c" for every "e", or whose letters are all shifted
        (garbage), is rebuilt, and so is the same "c"-for-"e" layer without the texture."""
        pages = [Page().image(texture(), (0, 0, W, H)).body(590, 60, 90 + k) for k in range(2)]
        plain = [Page().body(590, 60, 90 + k) for k in range(2)]
        _pdf, truth = self.layers("truth", pages)
        ocr = {p: ocr_like(truth[p - 1], region=WHOLE) for p in (1, 2)}
        some = {p: ocr_like(truth[p - 1], region=WHOLE, misread=lambda k: k % 20 == 0) for p in (1, 2)}
        e_for_c = lambda c: "c" if c == "e" else c  # noqa: E731
        shifted = lambda c: chr((ord(c) - 97 + 3) % 26 + 97) if c.islower() else c  # noqa: E731
        for name, book, swap, readings, want in (
            ("correct", pages, None, ocr, "keep"),
            ("correct-misread", pages, None, some, "keep"),
            ("e-as-c", pages, e_for_c, ocr, "rebuild"),
            ("shifted", pages, shifted, ocr, "rebuild"),
            ("e-as-c-plain", plain, e_for_c, ocr, "rebuild"),
        ):
            with self.subTest(name):
                pdf, layers = self.layers(name, book, swap)
                verdict, checks = verdict_of(pdf, layers, readings, self.tmp / f"i-{name}")
                self.assertEqual(verdict, want, checks)
                self.assertTrue(all("unread_words" not in c for c in checks.values()), checks)

    def test_a_layer_with_other_words_over_the_lettering_is_not_kept(self):
        """Lettering the layer says something else of (a broken font encoding): OCR's reading of it is drawn
        ink, not pixels of the picture, so the layer lacks those words, however much of the rest OCR reads."""
        _pdf, truth = self.layers("has", banner("1 g", "text", 70, busy()))
        wrong = [dict(pg) for pg in truth]
        wrong[1] = {**truth[1], "lines": []}
        for ln in truth[1]["lines"]:
            ws = [{**wd, "text": "quillon" if _on_pts(wd["box"], truth[1]) else wd["text"]} for wd in ln["words"]]
            wrong[1]["lines"].append({**ln, "text": " ".join(wd["text"] for wd in ws), "words": ws})
        has = self.tmp / "has.pdf"
        for share in (0.25, 1):
            with self.subTest(share=share):
                ocr = {1: ocr_like(truth[0]), 2: ocr_like(truth[1], lambda k, m=share * 200: k < m)}
                verdict, checks = verdict_of(has, wrong, ocr, self.tmp / "i-wrong")
                self.assertNotEqual(verdict, "keep", checks)

    def test_a_scan_in_strips(self):
        """OCR reads the whole scan: a layer on every other strip is rebuilt, one on all of them is kept."""
        full, truth = self.layers("full", [scan_in_strips(6, lambda r: True)] * 2)
        ocr = {1: ocr_like(truth[0]), 2: ocr_like(truth[1])}
        some, layers = self.layers("some", [scan_in_strips(6, lambda r: True), scan_in_strips(6, lambda r: r % 2 == 0)])
        verdict, checks = verdict_of(some, layers, ocr, self.tmp / "i-some")
        self.assertEqual(verdict, "rebuild", checks)
        self.assertEqual(checks[2]["figure_words"], 0, checks[2])
        allp, layers = self.layers("all", [scan_in_strips(6, lambda r: True), scan_in_strips(3, lambda r: True)])
        verdict, checks = verdict_of(allp, layers, ocr, self.tmp / "i-all")
        self.assertEqual(verdict, "keep", checks)


def _share_box(box, reading: dict):
    w, h = float(reading["width"]), float(reading["height"])
    return (box[0] / w, box[1] / h, (box[0] + box[2]) / w, (box[1] + box[3]) / h)


def _on_pts(box, layer: dict) -> bool:
    w, h = float(layer["width"]), float(layer["height"])
    return _on((box[0] / w, box[1] / h, (box[0] + box[2]) / w, (box[1] + box[3]) / h), BANNER)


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
        self.ocr = {p: res[renders[p]] for p in sample}
        return verdict_of(pdf, layers, self.ocr, self.tmp / f"i-{name}")

    def lettering_read(self, colour: str, seed: int, im=None) -> tuple[float, float]:
        """Of the banner's lettering (as the layer that has it reads), the share OCR read on page 2 (`self.ocr`),
        and the share of OCR's words on the page that are there and are neither a word of it nor like one
        (garbled beyond a misreading, or the picture's pixels read as letters)."""
        import difflib

        pdf = write_pdf(self.tmp / "truth.pdf", banner(colour, "text", seed, im))
        with tempfile.TemporaryDirectory(dir=self.tmp) as td:
            truth = pdf_source.page_text_and_ink(pdf, Path(td))[1]["layer"]
        want = tokens_on(truth, BANNER)
        got = tokens_on(self.ocr[2], BANNER)
        hit = sum((Counter(want) & Counter(got)).values())
        known = set(want)
        far = [t for t in got if t not in known and not difflib.get_close_matches(t, known, 1, 0.6)]
        return hit / len(want), len(far) / max(1, len(tokens_on(self.ocr[2], (0, 0, 1, 1))))

    def check_lettering(self, name: str, colour: str, seed: int, im=None) -> None:
        """Whatever Vision reads of the lettering, neither layer is rebuilt: every word either has is printed, and
        what OCR reads of the lettering is drawn. A layer that lacks it stops for review when OCR read a quarter
        of it or more, and is kept when OCR read almost none of it (nothing shows it lacks anything). A layer that
        has it is kept when OCR read nine in ten of its words and little else there (no garbled words: those can
        be the picture's pixels or lettering read past recognition, and the renders decide); with less, what is
        left out may pass the 15% the check leaves out, and it may stop for review. Between those, how much
        Vision reads decides, and nothing more is asserted (`Yields` covers every share, without Vision)."""
        verdict, checks = self.decide(f"lacks-{name}", banner(colour, "outline", seed, im))
        read, _ = self.lettering_read(colour, seed, im)
        self.assertIn(verdict, ("keep", "review"), (read, checks))
        if read >= 0.25:
            self.assertEqual(verdict, "review", (read, checks))
        elif read <= 0.03:
            self.assertEqual(verdict, "keep", (read, checks))
        verdict, checks = self.decide(f"has-{name}", banner(colour, "text", seed, im))
        read, garbled = self.lettering_read(colour, seed, im)
        self.assertIn(verdict, ("keep", "review"), (read, garbled, checks))
        if read >= 0.9 and garbled <= 0.03:
            self.assertEqual(verdict, "keep", (read, garbled, checks))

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

    def test_light_or_coloured_lettering_over_a_dark_picture(self):
        """Lettering in grey 0.6-0.85 or yellow over a dark banner (`check_lettering`)."""
        for k, colour in enumerate(("0.6 g", "0.75 g", "0.85 g", "1 0.85 0 rg")):
            with self.subTest(colour):
                self.check_lettering(f"plain{k}", colour, 60 + k)

    def test_white_text_over_a_busy_picture(self):
        """White lettering over a busy photograph (`check_lettering`), which Vision reads little of."""
        for k in range(3):
            with self.subTest(k):
                self.check_lettering(f"busy{k}", "1 g", 70 + k, busy(7 + k))

    def test_a_scan_in_strips_with_a_layer_on_some_of_them(self):
        """The strips are one page picture: a layer on every other strip is rebuilt; one on all of them is kept.
        Asserted when OCR read the scan well enough for its whole layer (page 1) to agree (`Yields` without
        Vision)."""
        verdict, checks = self.decide(
            "strips-some", [scan_in_strips(6, lambda r: True), scan_in_strips(6, lambda r: r % 2 == 0)]
        )
        if not checks[1]["agrees"]:
            self.skipTest(f"Vision read too little of the scan to compare: {checks[1]}")
        self.assertEqual(verdict, "rebuild", checks)
        self.assertEqual(checks[2]["figure_words"], 0, checks[2])
        verdict, checks = self.decide(
            "strips-all", [scan_in_strips(6, lambda r: True), scan_in_strips(3, lambda r: True)]
        )
        self.assertEqual(verdict, "keep", checks)

    def test_a_figure_drawn_through_a_pattern_is_a_figure(self):
        pg = Page().body(590, 440, 81).patterned(picture(16, seed=12), (54, 240, 324, 190)).body(205, 60, 82)
        _caption(pg, 226, 6)
        verdict, checks = self.decide("pattern", [Page().body(590, 60, 83), pg])
        self.assertEqual(verdict, "keep", checks)
        fig = (54 / W, (H - 430) / H, 378 / W, (H - 240) / H)
        if len(tokens_on(self.ocr[2], fig)) > 3:  # OCR read the figure's words: they were left out
            self.assertGreater(checks[2].get("figure_words", 0), 3, checks)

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
