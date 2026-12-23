"""A strip of the facing page at the edge of a scan, and columns that a picture fills or narrows. Fixtures are made at run
time with invented words."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from bookcap import analysis, library, native, ocrfix
from bookcap.pipeline import Pipeline
from bookcap.util import read_json
from tests import test_ocr_pdf
from tests.helpers import PARAGRAPHS, TempWorkspace, cer, text_page, wrap
from tests.test_dense_columns import LEFT, LH, RIGHT, STEP, WIDTH, line

W, H = 1600, 2400
SCRAPS = ["nes", "ble-", "the", "rrect", "ot", "ngs,"]


def text_line(k, x=200, w=1200):
    return line(f"row{k} zorbel quindle fasp morrow tarn yavel plim", x, 200 + k * STEP, w)


def scrap(k, w=50, x=0):
    return line(SCRAPS[k % len(SCRAPS)], x, 208 + 3 * k * STEP, w)


class Scan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def scan(self, lines, right=False, name="page.png"):
        """The page and its picture, a block of ink for each word; mirrored when the strip is to be at the right."""
        if right:
            for ln in lines:
                for part in (ln, *ln["words"]):
                    part["box"][0] = W - part["box"][0] - part["box"][2]
        im = Image.new("L", (W, H), 250)
        pen = ImageDraw.Draw(im)
        for x, y, w, h in (word["box"] for ln in lines for word in ln["words"]):
            pen.rectangle((x, y + 4, x + w - 1, y + h - 4), fill=20)
        im.save(self.tmp / name)
        return {"width": W, "height": H, "lines": lines}, self.tmp / name


class FacingStrip(Scan):
    def page(self, scraps=6, n=40, w=50, x=0, own=200):
        return [text_line(k, own, W - own - 200) for k in range(n)] + [scrap(k, w, x) for k in range(scraps)]

    def test_a_strip_at_either_edge(self):
        for right in (False, True):
            with self.subTest(right=right):
                ocr, image = self.scan(self.page(), right)
                strip = ocrfix.facing_strip(ocr, image)
                self.assertEqual((strip.right, strip.scraps), (right, SCRAPS))
                blank = ocrfix.blank_strip(image, strip, self.tmp / "copy" / "page.png")
                before, after = Image.open(image), Image.open(blank)
                at = W - 60 if right else 0
                self.assertLess(before.crop((at, 0, at + 60, H)).getextrema()[0], 50)
                self.assertGreater(after.crop((at, 0, at + 60, H)).getextrema()[0], 240)
                # the page's own text is untouched
                box = (0, 0, W - 150, H) if right else (150, 0, W, H)
                self.assertEqual(before.crop(box).tobytes(), after.crop(box).tobytes())

    def test_a_strip_that_leans(self):
        lines = [text_line(k, 200 + k) for k in range(40)] + [scrap(k, 30 + 6 * k) for k in range(12)]
        strip = ocrfix.facing_strip(*self.scan(lines))
        self.assertGreater(strip.bottom, strip.top)
        self.assertEqual(len(strip.scraps), 12)

    def test_the_pages_own_text_at_the_edge_stays(self):
        """A tightly cut scan: short lines and pieces of lines stand at the edge like the full ones."""
        self.assertIsNone(ocrfix.facing_strip(*self.scan(self.page(own=4))))

    def test_text_close_to_the_scraps_stays(self):
        self.assertIsNone(ocrfix.facing_strip(*self.scan(self.page(own=70))))

    def test_notes_in_the_margin_stay(self):
        """Line numbers and notes with paper around them, near the edge or not."""
        for x in (10, 60):
            with self.subTest(x=x):
                self.assertIsNone(ocrfix.facing_strip(*self.scan(self.page(x=x))))

    def test_words_only_the_first_reading_has_are_kept(self):
        """The copy without the strip is read again, and that reading passes over a short line and the end of a long one."""
        short = line("Yavel.", 200, 200 + 40 * STEP, 90)
        first = [*self.page(n=40), short, line("• |", 700, 200 + 40 * STEP, 60)]
        ocr, image = self.scan(first)
        strip = ocrfix.facing_strip(ocr, image)
        again = [text_line(k, 200, W - 400) for k in range(40)]
        again[7]["text"], again[7]["words"] = "row7 zorbel quindle fasp morrow", again[7]["words"][:5]
        last = again[7]["words"][-1]["box"]
        again[7]["box"][2] = last[0] + last[2] - 200
        read = {"width": W, "height": H, "lines": again}
        self.assertEqual(ocrfix.keep_missed(read, ocr, strip), ["tarn yavel plim", "Yavel."])
        end, alone = read["lines"][-2:]
        self.assertGreater(end["box"][0], last[0] + last[2] - 1)
        self.assertEqual((alone["text"], alone["box"]), ("Yavel.", [float(v) for v in short["box"]]))
        self.assertEqual(ocrfix.keep_missed(read, ocr, strip), [])

    def test_line_numbers_stay(self):
        lines = [text_line(k) for k in range(40)] + [line(str(5 * k), 0, 208 + 3 * k * STEP, 40) for k in range(1, 9)]
        self.assertIsNone(ocrfix.facing_strip(*self.scan(lines)))

    def test_one_or_two_scraps_count_only_in_a_book_with_more_such_pages(self):
        few = self.scan(self.page(scraps=1), name="few.png")
        many = [self.scan(self.page(), name=f"{k}.png") for k in range(3)]
        other = self.scan(self.page(scraps=1), right=True, name="other.png")
        none = self.scan(self.page(scraps=0), name="none.png")
        self.assertEqual(list(ocrfix.facing_strips([few, *many[:2]])), [1, 2])
        self.assertEqual(sorted(ocrfix.facing_strips([few, *many, other, none])), [0, 1, 2, 3])


@unittest.skipUnless(native.is_macos(), "needs macOS Vision")
class FacingStripInAScan(TempWorkspace):
    def test_the_scraps_stay_out_of_the_text(self):
        """A scan with the beginnings of the facing page's lines at its right edge, read by the real OCR."""
        texts = [f"Page {i + 1}. " + " ".join(PARAGRAPHS[i : i + 4]) for i in range(3)]

        def with_strip(lines, size):
            im, facing = (
                text_page(lines, size=size, font_px=28),
                text_page(wrap(" ".join(PARAGRAPHS[2:8]), 70), size=size),
            )
            left = min(x for x in range(size[0]) if facing.crop((x, 0, x + 1, size[1])).getextrema()[0] < 100)
            im.paste(facing.crop((left - 5, 0, left + 30, size[1])), (size[0] - 35, 0))
            return im

        src = self.tmp / "scan.pdf"
        with mock.patch.object(test_ocr_pdf, "text_page", with_strip):
            test_ocr_pdf.make_text_pdf(src, texts, image_only={0, 1, 2}, tmp=self.tmp)
        b, _ = library.register(self.cfg, {"type": "pdf", "path": str(src), "title": "Synthetic", "author": "Tester"})
        Pipeline(self.cfg, b, log=lambda s: None).run()
        stage = b.m["stages"]["ocr"]
        self.assertEqual(stage["facing_strip_pages"], [1, 2, 3])
        for k, (text, page) in enumerate(zip(texts, read_json(b.root / "pages.json")["pages"], strict=True)):
            data = read_json(b.root / page["ocr"])
            self.assertGreaterEqual(len(data["facing_strip"]), 3)  # how many Vision reads depends on macOS
            self.assertIn("facing page", data["read_from"])
            self.assertLess(cer(" ".join(wrap(text, 70)), " ".join(ln["text"] for ln in data["lines"])), 0.02, k)


def column_line(k, right=False, w=WIDTH):
    text = f"{'right' if right else 'left'}{k} zorbel quindle fasp"
    return line(text, RIGHT + WIDTH - w if right else LEFT, 200 + k * STEP, w)


def order(ocr):
    return [ocr["lines"][i]["text"].split()[0].lower() for i in analysis.analyze_page(1, ocr).order]


class PicturesInColumns(unittest.TestCase):
    def check(self, lefts, rights, narrow_left=(), narrow_right=()):
        lines = [column_line(k, False, 480 if k in narrow_left else WIDTH) for k in lefts]
        lines += [column_line(k, True, 480 if k in narrow_right else WIDTH) for k in rights]
        ocr = {"width": W, "height": H, "lines": sorted(lines, key=lambda ln: ln["box"][1])}
        self.assertEqual(ocrfix.split_column_lines(ocr), 0)
        self.assertIsNotNone(ocr.get("gutter"))
        self.assertEqual(order(ocr), [f"left{k}" for k in lefts] + [f"right{k}" for k in rights])

    def test_a_picture_fills_most_of_a_column(self):
        self.check(range(40), range(32, 40))

    def test_pictures_at_the_top_of_one_and_the_foot_of_the_other(self):
        self.check(range(24, 44), range(28))

    def test_a_picture_that_reaches_into_the_other_column(self):
        """More lines stand beside it than below it."""
        self.check(range(26, 44), range(44), narrow_right=range(25))
        self.check(range(44), range(26, 44), narrow_left=range(25))

    def test_two_pictures_reaching_in(self):
        self.check(range(20, 46), range(24), narrow_left=range(32, 46), narrow_right=range(16))

    def captioned(self, lines, *caption):
        """The reading order of a page with a caption, its rows given as (text, row, x, width)."""
        extra = [line(text, x, 200 + k * STEP, w, 24) for text, k, x, w in caption]
        ocr = {"width": W, "height": H, "lines": sorted([*lines, *extra], key=lambda ln: ln["box"][1])}
        ocrfix.split_column_lines(ocr)
        self.assertIsNotNone(ocr.get("gutter"))
        return order(ocr)

    def article(self, k, right=False):
        """A heading in two centred lines and the first line of its first paragraph, from row `k` of a column."""
        x = RIGHT if right else LEFT
        rows = [
            ("ZORBEL TARN MORROW", 0, 60, 570),
            ("QUINDLE FASP", 1, 180, 330),
            ("Start yavel plim osk", 2.5, 50, 640),
        ]
        return [line(text, x + dx, 200 + (k + dk) * STEP, w) for text, dk, dx, w in rows]

    CAPTION = (("Caption zorbel quindle fasp morrow tarn yavel plim wem", 24.6, LEFT, 900),)
    TAIL = (("tail zorbel", 25.3, 380, 180), ("end quindle", 25.3, 570, 170))

    def test_a_caption_goes_with_the_text_under_its_picture(self):
        """A picture at the top of the left column that reaches into the right one. The caption is read whole, after the
        heading and before the text."""
        lines = [column_line(k, True, 480 if k < 27 else WIDTH) for k in range(44)]
        lines += [*self.article(27), *(column_line(k) for k in range(31, 44))]
        got = self.captioned(lines, *self.CAPTION, *self.TAIL)
        self.assertEqual(got[:7], ["zorbel", "quindle", "caption", "tail", "end", "start", "left31"])
        self.assertEqual(got[-44:], [f"right{k}" for k in range(44)])

    def test_a_caption_above_its_picture_beside_a_heading(self):
        lines = [*(column_line(k, True, 480 if k < 26 else WIDTH) for k in range(3, 44))]
        lines += [line("ZORBEL TARN", RIGHT + 300, 200 + k * STEP, 300) for k in range(2)]
        lines += [*self.article(27), *(column_line(k) for k in range(31, 44))]
        rows = [(f"Row{k} zorbel quindle fasp", k * 0.7, 400, 560) for k in range(4)]
        got = self.captioned(lines, *rows)
        self.assertEqual(got[:7], ["zorbel", "quindle", "row0", "row1", "row2", "row3", "start"])

    def test_a_caption_does_not_break_a_sentence(self):
        """The right column begins under the picture; the left one goes on from above it."""
        lines = [column_line(k) for k in (*range(10), *range(24, 44))] + [column_line(k, True) for k in range(24, 44)]
        got = self.captioned(lines, ("Caption zorbel quindle fasp morrow tarn yavel plim wem", 22, LEFT, 1400))
        columns = [f"left{k}" for k in (*range(10), *range(24, 44))] + [f"right{k}" for k in range(24, 44)]
        self.assertEqual(got, [*columns, "caption"])

    def test_a_captions_last_line_at_the_foot_is_no_footer(self):
        lines = [column_line(k, True, 480 if k > 20 else WIDTH) for k in range(44)] + [
            column_line(k) for k in range(28)
        ]
        caption = ("Caption zorbel quindle fasp morrow tarn yavel plim wem", 43, LEFT, 900)
        got = self.captioned(lines, caption, ("tail zorbel", 43.7, 460, 180))
        self.assertEqual(got[got.index("caption") + 1], "tail")

    def test_a_caption_with_text_beside_it_in_both_columns(self):
        """The picture takes up the left column and part of the right one; both have text beside the caption."""
        lines = [column_line(k, True, 480 if k < 21 else WIDTH) for k in range(44)]
        lines += [column_line(k, False, 600) for k in (17, 18, 19, *range(21, 44))]
        lines += [line("Start yavel plim osk", LEFT + 50, 200 + 20 * STEP, 550)]
        got = self.captioned(lines, ("Caption", 19.4, 692, 126))
        self.assertEqual(got[got.index("caption") + 1], "start")

    def test_the_end_of_a_paragraph_across_the_page_is_no_column(self):
        """Its last line, short and in two pieces, one on either side of the gutter."""
        intro = [line(f"intro{k} zorbel quindle fasp morrow tarn", LEFT, 200 + k * STEP, 1400) for k in range(8)]
        intro += [
            line("ends zorbel quindle fasp", LEFT, 200 + 8 * STEP, 820),
            line("last tarn", 960, 200 + 8 * STEP, 300),
        ]
        columns = [column_line(k, side) for side in (False, True) for k in range(12, 44)]
        got = self.captioned([*intro, *columns])
        self.assertEqual(got[8:10], ["ends", "last"])
        self.assertEqual(got[10:], [f"left{k}" for k in range(12, 44)] + [f"right{k}" for k in range(12, 44)])

    def test_a_misread_box_across_both_columns(self):
        """OCR takes pieces of several rows of both columns for one tall line."""
        lines = [column_line(k, side) for side in (False, True) for k in range(44)]
        got = self.captioned([*lines, line("wet endea for", 600, 200 + 6 * STEP, 460, 4 * STEP)])
        got.remove("wet")
        self.assertEqual(got, [f"left{k}" for k in range(44)] + [f"right{k}" for k in range(44)])

    def test_a_line_without_words_across_both_columns(self):
        """The pattern of a photo in the left column, read as a blank to fill in."""
        lines = [column_line(k) for k in (*range(6), *range(18, 44))] + [column_line(k, True) for k in range(44)]
        got = self.captioned([*lines, line("____/____/________", LEFT + 20, 200 + 12 * STEP, 900)])
        self.assertEqual([w for w in got if "_" not in w][:7], [*(f"left{k}" for k in range(6)), "left18"])

    def test_words_in_pictures_do_not_part_the_columns(self):
        """A picture in each column at the same height, with words in it: no column's text ends or starts there."""
        rows = (*range(12), *range(28, 44))
        lines = [column_line(k, side) for side in (False, True) for k in rows]
        for k, x, text in (
            (14, 200, "HEAVY BAND"),
            (14, 1100, "LUG CASE"),
            (19, 1200, "88"),
            (23, 1200, "89"),
            (26, 250, "PLATES CUT"),
        ):
            lines.append(line(text, x, 200 + k * STEP, 30 * len(text), 24))
        got = [word for word in self.captioned(lines) if word[:4] in ("left", "righ")]
        self.assertEqual(got, [f"left{k}" for k in rows] + [f"right{k}" for k in rows])

    def test_a_columns_first_and_last_lines_count(self):
        """Under a picture across the page they stand a little apart from the other lines, but only they show that the
        columns run on."""
        rows = (*range(12), *range(28, 44))
        words = {"left11": "left11 zorbel under-", "right11": "right11 zorbel fasp.", "right28": "Right28 zorbel fasp"}
        words |= {"left29": "Left29 zorbel fasp", "left42": "left42 zorbel fasp."}
        lines = []
        for side, name in ((False, "left"), (True, "right")):
            for k in rows:
                y = 200 + k * STEP + {28: -20, 43: 20}.get(k, 0)
                text = words.get(f"{name}{k}", f"{name}{k} zorbel quindle fasp")
                lines.append(line(text, RIGHT if side else LEFT, y, WIDTH))
        got = self.captioned(lines, ("Caption zorbel quindle", 25, 600, 400))
        self.assertEqual([w for w in got if w != "caption"], [f"{n}{k}" for n in ("left", "right") for k in rows])

    def test_a_caption_goes_before_the_whole_heading(self):
        """The caption of a picture in the middle of the left column, over a heading in two lines."""
        lines = [column_line(k, True, 480 if 8 < k < 27 else WIDTH) for k in range(44)]
        lines += [column_line(k) for k in range(9)]
        lines += [line("MORROW ZORBEL TARN QUINDLE", LEFT, 200 + 26 * STEP, WIDTH)]
        lines += [line("QUINDLE FASP YAVEL", LEFT + 90, 200 + 27 * STEP, 510)]
        lines += [self.article(27)[2], *(column_line(k) for k in range(31, 44))]
        got = self.captioned(lines, ("Caption zorbel quindle fasp morrow tarn yavel plim wem", 24.6, LEFT, 900))
        self.assertEqual(got[8:13], ["left8", "caption", "morrow", "quindle", "start"])

    def test_the_authors_name_in_a_drawn_title(self):
        columns = [column_line(k) for k in range(10, 44)] + [column_line(k, True) for k in range(10, 44)]
        title = line("Zorbel Quindle", LEFT, 200, 1300, 5 * LH)
        author = line("by Morrow Tarn", RIGHT + 100, 200 + 4 * LH, 400)
        ocr = {"width": W, "height": H, "lines": [title, author, *columns]}
        ocrfix.split_column_lines(ocr)
        self.assertEqual(order(ocr)[:3], ["zorbel", "by", "left10"])
        # a tall box over several rows of the text is a misread, not a title
        ocr = {"width": W, "height": H, "lines": [line("zorbel fasp", 700, 200 + 30 * STEP, 500, 4 * STEP), *columns]}
        ocrfix.split_column_lines(ocr)
        got = [w for w in order(ocr) if w != "zorbel"]
        self.assertEqual(got.index("right34"), got.index("right33") + 1)

    def test_blocks_of_text_that_never_stand_side_by_side(self):
        lines = [column_line(k) for k in range(20)] + [column_line(k, True) for k in range(24, 44)]
        self.assertIsNone(ocrfix.find_gutter({"width": W, "height": H, "lines": lines}))


class BlankBesideAPicture(Scan):
    def test_a_pictures_edge_is_not_a_blank_in_the_other_column(self):
        """The foot of a picture's frame, on the baseline of a line of the other column."""
        lines = [column_line(k, right) for k in range(12) for right in (False, True) if right or k < 6]
        ocr, image = self.scan(lines)
        ocr["gutter"] = 800
        y = 200 + 9 * STEP + int(0.75 * LH)
        with Image.open(image) as im:
            ImageDraw.Draw(im).rectangle((500, y, RIGHT - 15, y + 2), fill=0)
            im.save(image)
        texts = [ln["text"] for ln in ocr["lines"]]
        ocrfix.attach_blanks(ocr, image)
        self.assertEqual([ln["text"] for ln in ocr["lines"]], texts)
        ocr.pop("gutter")
        self.assertEqual(ocrfix.attach_blanks(ocr, image), 1)


if __name__ == "__main__":
    unittest.main()
