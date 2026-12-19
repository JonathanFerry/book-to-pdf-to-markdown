"""Running text of a scan that looks like a heading or a page's foot. Fixtures use invented words."""

import unittest

from bookcap import analysis

W, H = 2000, 1300
STEP, LH = 40, 30
LEFT, RIGHT = 100, 1050


def ln(text, x, y, w=850, h=LH):
    return {"text": text, "box": [x, y, w, h], "confidence": 1.0}


def column(name, x, rows, last):
    """A column of one long sentence whose last line stands at the bottom edge of a landscape page."""
    top = 1200 - STEP * (rows - 1)
    lines = [ln(f"{name}{k} zorbel quindle fasp morrow tarn wem yavel", x, top + STEP * k) for k in range(rows - 1)]
    return [*lines, ln(last, x, 1200, 20 * len(last))]


def landscape():
    return {
        "width": W,
        "height": H,
        "lines": [*column("left", LEFT, 24, "where the plim is."), *column("right", RIGHT, 24, "and the tarrock too.")],
    }


def portrait(*lines):
    return {"width": 1000, "height": 1600, "lines": list(lines)}


def text(k, y, start="Zorbel"):
    return ln(f"{start}{k} quindle fasp morrow tarn wem yavel osk", 100, y, 800)


def analyzed(ocr, scan=True):
    pa = analysis.analyze_page(1, ocr, scan=scan)
    analysis.analyze_book([(ocr, pa)], "pdf" if scan else "capture")
    return pa, [ocr["lines"][i]["text"] for i in pa.order]


class TestColumnFoot(unittest.TestCase):
    def test_a_columns_last_line_stays_in_its_column(self):
        pa, texts = analyzed(landscape())
        self.assertEqual(pa.heading_lines, [])
        self.assertEqual(set(pa.roles.values()), {"body"})
        at = texts.index("where the plim is.")
        self.assertTrue(texts[at - 1].startswith("left22"))
        self.assertTrue(texts[at + 1].startswith("right0"))
        self.assertEqual(texts[-1], "and the tarrock too.")

    def test_a_page_number_and_a_centred_foot_are_not_text(self):
        ocr = landscape()
        ocr["lines"] = [x for x in ocr["lines"] if x["box"][1] < 1150]
        ocr["lines"] += [ln("48", 980, 1240, 40), ln("Yavel Press", 700, 1200, 220)]
        pa = analysis.analyze_page(1, ocr, scan=True)
        roles = {x["text"]: pa.roles[i] for i, x in enumerate(ocr["lines"])}
        self.assertEqual((roles["48"], roles["Yavel Press"]), ("page_number", "footer"))

    def test_a_reader_apps_screens_keep_their_own_rules(self):
        pa, _ = analyzed(landscape(), scan=False)
        self.assertEqual(len(pa.heading_lines), 2)


class TestTallBoxes(unittest.TestCase):
    def rows(self, k, odd):
        """Twelve lines of text, line k replaced."""
        lines = [text(n, 300 + 45 * n, "zorbel") for n in range(12)]
        lines[k] = odd
        return portrait(*lines)

    def headings(self, ocr, scan=True):
        pa, _ = analyzed(ocr, scan)
        return [ocr["lines"][i]["text"] for i in pa.heading_lines]

    def test_a_tall_box_in_mid_sentence_is_text(self):
        t = "zorbel5 quindle fasp morrow tarn wem yavel osk"
        ocr = self.rows(5, ln(t, 100, 300 + 45 * 5 - 8, 800, 46))
        self.assertEqual(self.headings(ocr), [])
        self.assertEqual(self.headings(ocr, scan=False), [t])

    def test_a_tall_box_that_opens_a_sentence_is_text(self):
        ocr = self.rows(5, ln("Morrow quindle fasp zorbel tarn wem yavel osk", 100, 300 + 45 * 5 - 8, 800, 46))
        self.assertEqual(self.headings(ocr), [])

    def test_bigger_type_is_a_heading(self):
        # its letters are wider as well as taller, whatever the text under it starts with
        ocr = self.rows(5, ln("The Yavel and the Plim", 100, 300 + 45 * 5 - 8, 700, 46))
        self.assertEqual(self.headings(ocr), ["The Yavel and the Plim"])

    def test_a_narrow_heading_between_sentences_is_a_heading(self):
        lines = [text(n, 300 + 45 * n) for n in range(12)]
        lines[4]["text"] += "."
        lines[5] = ln("Quindle And Tarrock In The Old Yavel", 100, 300 + 45 * 5 - 8, 640, 46)
        self.assertEqual(self.headings(portrait(*lines)), ["Quindle And Tarrock In The Old Yavel"])


if __name__ == "__main__":
    unittest.main()
