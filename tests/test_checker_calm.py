"""The checker doesn't stop a book for what is by design: a contents entry whose heading is set over several
lines, a dedication without a heading, a cover or a part opener in display type, a full-page photograph with a
short caption (on the PDF route, where the photograph is comes from the PDF's own image boxes). It still flags a
wrong target and a page whose few words are body-size. Every text here is invented, and every PDF is generated
here."""

import unittest

from bookcap import analysis, native
from bookcap.linkaudit import audit
from tests.helpers import TempWorkspace


def page(*lines):
    return {"ocr": {"lines": [{"text": t, "box": [100, 100 + 40 * i, 500, 30]} for i, t in enumerate(lines)]}}


class ContentsHeadings(unittest.TestCase):
    def setUp(self):
        self.pages = [
            page("Cover"),
            page(
                "Contents",
                "Dedication",
                "Chapter 1: Alpha",
                "PART 2: FIND THE PATH",
                "Chapter 2: Beta",
                "The Garden Charter: Eleven Rules for Reaching Sustainability Fast",
            ),
            page("For my brother,", "who taught me to swim."),
            page("CHAPTER 1", "Alpha", "body text here"),
            page("PART 2", "FIND THE PATH"),
            page("CHAPTER 2", "Beta", "body"),
            page("lots of body text", "THE GARDEN CHARTER", "Eleven Rules for Reaching Sustainabil-", "ity Fast"),
            page("Something else entirely", "body"),
        ]

    def placed(self, **wrong):
        tg = {
            "Dedication": 3,
            "Chapter 1: Alpha": 4,
            "PART 2: FIND THE PATH": 5,
            "Chapter 2: Beta": 6,
            "The Garden Charter: Eleven Rules for Reaching Sustainability Fast": 7,
            **wrong,
        }
        return [{"page": 2, "text": t, "target": p} for t, p in tg.items()]

    def test_split_and_wrapped_headings_and_a_dedication_pass(self):
        self.assertEqual(audit(self.placed(), self.pages)["problems"], [])

    def test_wrong_targets_still_flagged(self):
        probs = audit(self.placed(**{"PART 2: FIND THE PATH": 8, "Dedication": 8}), self.pages)["problems"]
        self.assertEqual(len(probs), 2)


def _pa(page, flags):
    pa = analysis.PageAnalysis(page, 1000, 1400, [], {}, None, None, None, 1, 1.0, [], 10)
    pa.flags = [dict(f, page=page) for f in flags]
    return pa


class DisplayPages(unittest.TestCase):
    def results(self, big):
        body = [
            (
                {"width": 1000, "lines": [{"text": "x" * 60, "box": [100, 100 + 40 * i, 800, 30]} for i in range(30)]},
                _pa(p, []),
            )
            for p in range(2, 6)
        ]
        opener = (
            {"width": 1000, "lines": [{"text": "PART ONE", "box": [300, 300, 400, big]}]},
            _pa(6, [{"kind": "near_empty_ocr", "severity": "review", "detail": "only 8 characters"}]),
        )
        cover = (
            {"width": 1000, "lines": [{"text": "TITLE", "box": [300, 300, 400, 30]}]},
            _pa(1, [{"kind": "near_empty_ocr", "severity": "review", "detail": "only 5 characters"}]),
        )
        return [cover] + body + [opener]

    def test_cover_and_display_opener_are_calmed(self):
        res = self.results(big=70)
        self.assertEqual(analysis.calm_display_pages(res), 2)
        for _, pa in (res[0], res[-1]):
            self.assertEqual([f["kind"] for f in pa.flags], ["display_page"])

    def test_body_size_few_words_keep_the_flag(self):
        res = self.results(big=30)
        self.assertEqual(analysis.calm_display_pages(res), 1)  # only the cover
        self.assertEqual(res[-1][1].flags[0]["kind"], "near_empty_ocr")


class PhotoPlates(unittest.TestCase):
    """A full-bleed photograph with a caption of a few words: the render finds a small part of a dark photograph
    as a figure (3% of the page), the PDF's image boxes say it covers 92%."""

    def results(self):
        res = DisplayPages().results(big=30)[1:-1]  # body pages 2-5
        plate = _pa(6, [{"kind": "near_empty_ocr", "severity": "review", "detail": "only 22 characters"}])
        plate.figures = [{"bbox": [400, 500, 150, 230], "area_frac": 0.025}]
        plate.flags.append({"kind": "figure", "severity": "review", "detail": "non-text graphic 2% of page", "page": 6})
        caption = {"width": 1000, "lines": [{"text": "Lemon tart with thyme.", "box": [100, 1310, 300, 30]}]}
        return res + [(caption, plate)]

    def test_a_photograph_the_pdf_draws_over_the_page_calms_its_caption(self):
        res = self.results()
        self.assertEqual(analysis.calm_display_pages(res, {6: [(0.0, 0.0, 1.0, 0.92)]}), 1)
        pa = res[-1][1]
        self.assertEqual([f["kind"] for f in pa.flags], ["figure", "display_page"])
        self.assertIn("a picture (92% of the page) and its caption", pa.flags[-1]["detail"])
        self.assertEqual(pa.figures, [{"bbox": [0.0, 0.0, 1000.0, 1288.0], "area_frac": 0.92}])
        self.assertIn("92% of page", pa.flags[0]["detail"])

    def test_without_the_pdfs_boxes_or_with_a_small_picture_the_flag_stays(self):
        for pictures in (None, {}, {6: [(0.1, 0.1, 0.4, 0.4)]}, {5: [(0.0, 0.0, 1.0, 1.0)]}):
            with self.subTest(pictures):
                res = self.results()
                self.assertEqual(analysis.calm_display_pages(res, pictures), 0)
                self.assertEqual(res[-1][1].flags[0]["kind"], "near_empty_ocr")
                self.assertEqual(res[-1][1].figures[0]["area_frac"], 0.025)


def photo(seed: int):
    """A soft photograph of food: blurred blobs around one mid-tone colour, nothing sharp in it."""
    import random

    from PIL import Image, ImageDraw, ImageFilter

    rng = random.Random(seed)
    ground = tuple(rng.randrange(120, 200) for _ in range(3))
    im = Image.new("RGB", (900, 1240), ground)
    d = ImageDraw.Draw(im)
    for _ in range(500):
        x, y, r = rng.randrange(900), rng.randrange(1240), rng.randrange(10, 120)
        d.ellipse([x, y, x + r, y + r], fill=tuple(max(0, min(255, c + rng.randrange(-90, 90))) for c in ground))
    return im.filter(ImageFilter.GaussianBlur(4))


@unittest.skipUnless(native.is_macos(), "needs macOS Vision")
class PlateBook(TempWorkspace):
    def test_a_cookbook_with_captioned_plates_is_ready(self):
        """Six pages of text and two full-bleed photographs, each with a 22-letter caption under it: the book
        is preserved and ready (1.3.4 stopped it at near_empty_ocr for page 6); that plate is a picture and its
        caption, 89% of the page."""
        from bookcap import library
        from bookcap.pipeline import Pipeline
        from tests.test_layer_ink import H, Page, W, write_pdf

        pages = []
        for k in range(8):
            if k in (2, 5):
                pages.append(Page().image(photo(k), (0, 70, W, H - 70)).text("Lemon tart with thyme.", 54, 40, 9))
            else:
                pages.append(Page().body(600, 60, 40 + k))
        pdf = write_pdf(self.tmp / "plates.pdf", pages)
        self.cfg.ocr_languages = "en-US"
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Plates", "author": "Tester"})
        logs: list[str] = []
        Pipeline(self.cfg, b, log=logs.append).run()
        b.load()
        self.assertEqual(b.state, "PDF_READY", (b.m.get("validation"), logs))
        import json

        pa = {p["page"]: p for p in json.loads((b.output_dir / "analysis.json").read_text())["pages"]}
        self.assertFalse([n for n in pa if any(f["kind"] == "near_empty_ocr" for f in pa[n]["flags"])])
        # the plate on page 6 has ink the render doesn't take for a picture: the PDF's image box calms it
        self.assertIn("display_page", [f["kind"] for f in pa[6]["flags"]], pa[6]["flags"])
        self.assertEqual([f["area_frac"] for f in pa[6]["figures"]], [0.892])


class BrokenOffAddress(unittest.TestCase):
    def test_address_the_book_prints_broken_off_stays_text(self):
        import pikepdf

        from bookcap import pdfbuild

        t1, t2 = "http://www.example.org/press/announce-publication-survey-.", "http://www.example.org/whole/page.html"
        o = {
            "width": 850,
            "height": 1100,
            "lines": [{"text": t1, "box": [100, 100, 600, 30]}, {"text": t2, "box": [100, 140, 600, 30]}],
        }
        pages = [
            {
                "image": "/nonexistent.png",
                "dpi": 100,
                "ocr": o,
                "links": [
                    {"text": t1, "url": "", "box": [100, 100, 600, 30]},
                    {"text": t2, "url": "", "box": [100, 140, 600, 30]},
                ],
            }
        ]
        pdf = pikepdf.new()
        pdf.add_blank_page(page_size=(612, 792))
        rep = pdfbuild.add_links(pdf, pages)
        self.assertEqual([e["target"] for e in rep["placed"]], [t2])
        self.assertEqual(rep["web_incomplete"], 1)


if __name__ == "__main__":
    unittest.main()
