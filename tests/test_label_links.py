import unittest

from bookcap.pdfbuild import caption_pages, label_targets


def page(*lines):
    return {"ocr": {"lines": [{"text": t, "box": [x, y, 300, 30]} for t, x, y in lines]}}


class CaptionPages(unittest.TestCase):
    def test_captions_not_sentences(self):
        pages = [
            page(("Worksheet 1.1 (Weekly Plan for Tidying My Garden) is", 200, 100),
                 ("Worksheet 1.1", 136, 1400)),
            page(("Figure 1.1 is an example of how the chart could be laid out", 200, 100)),
            page(("Table 2.1 Typical Signs of Spring in Gardens", 187, 300)),
            page(("FIGURE 3.2. Harold Pemberton's coin toss example.", 260, 900),
                 ("Figure 4.2.", 137, 100)),
        ]
        caps = caption_pages(pages)
        self.assertEqual(caps[("worksheet", "1.1")][0], 0)
        self.assertEqual(caps[("worksheet", "1.1")][1][1], 1400)
        self.assertNotIn(("figure", "1.1"), caps)
        self.assertEqual(caps[("table", "2.1")][0], 2)
        self.assertEqual(caps[("figure", "3.2")][0], 3)
        self.assertNotIn(("figure", "4.2"), caps)


class LabelTargets(unittest.TestCase):
    def test_same_page_split_and_ranges(self):
        caps = {("worksheet", "1.1"): (20, [136, 1400, 200, 30]), ("worksheet", "2.3"): (47, [136, 90, 200, 30]),
                ("worksheet", "2.4"): (61, [136, 90, 200, 30]), ("figure", "7.1"): (179, [136, 90, 200, 30])}
        pending = [
            [20, [203, 1062, 220, 36], "Worksheet 1.1", None, "Worksheet 1.1"],     # caption on its own page
            [20, [136, 1400, 200, 30], "Worksheet 1.1", None, "Worksheet 1.1"],     # the caption itself
            [31, [564, 438, 243, 36], "Worksheets 2.1", None, "Worksheets 2.1"],
            [31, [946, 438, 50, 36], "2.3", None, "2.3"],                           # "Worksheets 2.1 - 2.3"
            [108, [900, 600, 100, 36], "Work-", None, "Work-"],
            [108, [204, 650, 160, 36], "sheet 2.4", None, "sheet 2.4"],
            [176, [1236, 611, 109, 42], "Figure", None, "Figure"],
            [176, [204, 658, 46, 39], "7.1.", None, "7.1."],
        ]
        label_targets(pending, caps)
        self.assertEqual(pending[0][3], ("page", 20, 1400))
        self.assertIsNone(pending[1][3])
        self.assertIsNone(pending[2][3])                 # no caption for 2.1 here: left alone
        self.assertEqual(pending[3][3], ("page", 47, 90))
        self.assertEqual(pending[4][3], ("page", 61, 90))
        self.assertEqual(pending[5][3], ("page", 61, 90))
        self.assertEqual(pending[6][3], ("page", 179, 90))
        self.assertEqual(pending[7][3], ("page", 179, 90))


if __name__ == "__main__":
    unittest.main()
