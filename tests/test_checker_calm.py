"""The checker doesn't stop a book for what is by design: a contents entry whose heading is set over several
lines, a dedication without a heading, a cover or a part opener in display type. It still flags a wrong
target and a page whose few words are body-size."""

import unittest

from bookcap import analysis
from bookcap.linkaudit import audit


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
