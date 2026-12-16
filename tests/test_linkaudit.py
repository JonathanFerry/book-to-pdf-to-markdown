"""The link audit flags links whose destination doesn't make sense, and passes ones that do."""

import unittest

from bookcap.linkaudit import audit


def page(*lines):
    return {"ocr": {"lines": [{"text": t} for t in lines]}}


class Audit(unittest.TestCase):
    def setUp(self):
        self.pages = [
            page("Book 08", "A. Author"),
            page("Contents", "Prologue", "14 March 1911", "Interlude", "16 March 1911", "Epilogue"),
            page("PROLOGUE", "In a quiet courtyard"),
            page("14 MARCH 1911", "Suppose rain is a song"),
            page("INTERLUDE", "Book 08 and Smith"),
            page("16 MARCH 1911", "In this world"),
            page("EPILOGUE", "The bell garden"),
            page("CHAPTER 5", "Rest is useful"),
        ]

    def contents(self, **wrong):
        tg = {"Prologue": 3, "14 March 1911": 4, "Interlude": 5, "16 March 1911": 6, "Epilogue": 7, **wrong}
        return [{"page": 2, "text": t, "target": p} for t, p in tg.items()]

    def test_right_contents_pass(self):
        self.assertEqual(audit(self.contents(), self.pages)["problems"], [])

    def test_wrong_contents_entry_is_flagged(self):
        r = audit(self.contents(Interlude=6), self.pages)
        self.assertEqual(len(r["problems"]), 1)
        self.assertIn("'Interlude' opens p. 6", r["problems"][0])

    def test_back_links_and_chapters(self):
        placed = self.contents() + [
            {"page": 4, "text": "14 MARCH 1911", "target": 2},
            {"page": 3, "text": "5", "meaning": "chapter 5", "target": 8},
            {"page": 3, "text": "chapter eight", "target": 8},
        ]
        probs = audit(placed, self.pages)["problems"]
        self.assertEqual(len(probs), 1)
        self.assertIn("doesn't start chapter 8", probs[0])

    def test_incomplete_address(self):
        r = audit([{"page": 1, "text": "www.6ofthese.-", "target": "http://www.6ofthese.-"}], self.pages)
        self.assertIn("incomplete address", r["problems"][0])

    def test_index_number_must_open_its_printed_page(self):
        idx = page(*[f"term{k}, {k + 10}" for k in range(7)])
        pages = [page("a"), page("b"), idx]
        placed = [{"page": 3, "text": "11", "target": 1}, {"page": 3, "text": "12", "target": 1}]
        probs = audit(placed, pages, ["10-11", "12-13", "x"])["problems"]
        self.assertEqual(len(probs), 1)
        self.assertIn("not printed page 12", probs[0])


if __name__ == "__main__":
    unittest.main()


def _blue_page(rows, h=1000, w=1000):
    """A synthetic page: rows of (y, [(x, text, blue), ...]) drawn as filled word boxes, with the OCR
    dict blue_runs reads. Word boxes are 12 px per character, 30 px tall."""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (w, h), "white")
    dr = ImageDraw.Draw(im)
    lines = []
    for y, words in rows:
        ws = []
        for x, t, blue in words:
            box = [x, y, 12 * len(t), 30]
            dr.rectangle([x, y, x + box[2], y + 30], fill=(20, 40, 220) if blue else (20, 20, 20))
            ws.append({"text": t, "box": box})
        x0 = ws[0]["box"][0]
        x1 = max(b["box"][0] + b["box"][2] for b in ws)
        lines.append({"text": " ".join(t for _, t, _ in words), "box": [x0, y, x1 - x0, 30], "words": ws})
    return im, {"width": w, "height": h, "lines": lines}


class SplitAddresses(unittest.TestCase):
    def runs(self, rows):
        import pathlib
        import tempfile

        from bookcap.pdfbuild import blue_runs

        im, ocr = _blue_page(rows)
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d, "p.png")
            im.save(p)
            return blue_runs(p, ocr), ocr

    def test_address_over_three_lines_is_one_link(self):
        out, _ = self.runs(
            [
                (100, [(20, "Industry", False), (130, "Report,", False), (500, "www.indus-", True)]),
                (140, [(20, "trynews.com/a-while-gizmocos-", True)]),
                (180, [(20, "pad-had-1.", True), (200, "Next", False), (270, "note", False)]),
            ]
        )
        whole = "www.industrynews.com/a-while-gizmocos-pad-had-1"  # (the sentence's stop is not the address's)
        self.assertEqual([r["text"] for r in out], [whole] * 3)
        self.assertFalse(any(r.get("incomplete") for r in out))

    def test_note_number_on_the_row_is_not_part_of_the_address(self):
        out, _ = self.runs(
            [
                (100, [(20, "47", True), (60, "Wikiquote,", False), (500, "https://en.wik-", True)]),
                (140, [(60, "iquote.org/wiki/Gardening.", True)]),
            ]
        )
        texts = {r["shown"]: r["text"] for r in out}
        self.assertEqual(texts["https://en.wik-"], "https://en.wikiquote.org/wiki/Gardening")
        self.assertEqual(texts["iquote.org/wiki/Gardening."], "https://en.wikiquote.org/wiki/Gardening")

    def test_continuation_drawn_black_is_read_from_the_text(self):
        out, _ = self.runs(
            [
                (100, [(20, "The", False), (80, "Atlantic:", False), (500, "www.the-", True)]),
                (140, [(20, "atlantic.com/health/x/", False)]),
            ]
        )
        self.assertEqual({r["text"] for r in out}, {"www.theatlantic.com/health/x/"})
        self.assertEqual(len(out), 2)

    def test_address_cut_at_the_page_end_is_marked_incomplete(self):
        out, _ = self.runs([(900, [(20, "accessed", False), (500, "www.isr.u-", True)])])
        self.assertTrue(out[0].get("incomplete"))

    def test_across_pages(self):
        from bookcap.pdfbuild import continue_across_pages

        a, oa = self.runs([(900, [(20, "at", False), (500, "http://x.gov/teen_drivers/factsh-", True)])])
        b, ob = self.runs([(100, [(20, "eet.html.", True)]), (140, [(20, "More", False)])])
        c, oc = self.runs([(100, [(20, "fectiveness", False), (200, "of", False)])])
        extra = {0: a, 1: b, 2: [dict(r) for r in a], 3: c}
        continue_across_pages(extra, {0: oa, 1: ob, 2: oa, 3: oc})
        self.assertEqual(extra[0][0]["text"], "http://x.gov/teen_drivers/factsheet.html.")
        self.assertEqual(extra[1][0]["text"], "http://x.gov/teen_drivers/factsheet.html.")
        self.assertFalse(extra[0][0].get("incomplete"))
        self.assertTrue(extra[2][0].get("incomplete"))  # "fectiveness" is not an address
        self.assertEqual(len(extra[3]), 0)

    def test_hyphen_at_the_break(self):
        from bookcap.pdfbuild import join_address

        words = {"program", "pro", "gram", "true", "to", "sleep", "polls", "tran", "script", "transcript"}
        self.assertEqual(join_address("www.the-", "atlantic.com", words), "www.theatlantic.com")
        self.assertEqual(join_address("x.org/fow_tran-", "script.html", words), "x.org/fow_transcript.html")
        self.assertEqual(join_address("x.org/arts-pro-", "gram.", words), "x.org/arts-program.")
        self.assertEqual(join_address("x.com/while-gizmocos-", "pad", words), "x.com/while-gizmocos-pad")
        self.assertEqual(join_address("x.com/staying-true-", "to-values", words), "x.com/staying-true-to-values")
        self.assertEqual(join_address("x.org/sleep-", "polls-data", words), "x.org/sleep-polls-data")
        self.assertEqual(join_address("x.org/a/", "b.html", words), "x.org/a/b.html")


class SplitAddressNeighbours(unittest.TestCase):
    runs = SplitAddresses.runs

    def test_second_address_on_the_continuation_line_is_its_own_link(self):
        out, _ = self.runs(
            [
                (100, [(20, "see", False), (500, "www.ivx.org/whysmallcom-", True)]),
                (140, [(20, "panies;", True), (120, "https://www.bram-", True)]),
                (180, [(20, "wellco.com/x.", True)]),
            ]
        )
        by = {r["shown"]: r["text"] for r in out}
        self.assertEqual(by["panies;"], "www.ivx.org/whysmallcompanies")
        self.assertEqual(by["https://www.bram-"], "https://www.bramwellco.com/x")
        self.assertEqual(by["wellco.com/x."], "https://www.bramwellco.com/x")


class HyphenPlurals(unittest.TestCase):
    def test_plurals_count_as_words(self):
        from bookcap.pdfbuild import join_address

        words = {"sleep", "poll", "company", "function", "com"}
        self.assertEqual(join_address("x.org/sleep-", "polls-data", words), "x.org/sleep-polls-data")
        self.assertEqual(join_address("x.com/big-com-", "panies", words), "x.com/big-companies")
        self.assertEqual(join_address("x.com/business-func-", "tions/a", words), "x.com/business-functions/a")
