"""2026-12-06: tables are typeset text and stay selectable. A short line of a table, too short
for the reader's-text match on its own (a cell's wrapped last word "ucts.", a cell "MF" or "2.67"), stays
when it sits like a table's text and the reader's text has it right there. A diagram's or chart's labels
still leave."""

import unittest

from bookcap import ocrfix


def L(text, x, y, w, h=30):
    return {"text": text, "box": [x, y, w, h], "words": [{"text": text, "box": [x, y, w, h]}]}


class ShortTableLines(unittest.TestCase):
    def test_wrapped_last_line_of_a_cell(self):
        a = L("at making cotton-based household prod-", 100, 100, 450)
        b = L("ucts.", 100, 128, 60)
        reader = [
            "Harlow Mills: Could become the finest in the region at making cotton-based household products. Notes: ..."
        ]
        self.assertIn(id(b), ocrfix.reader_text_lines([a, b], reader))
        self.assertNotIn(id(b), ocrfix.reader_text_lines([a, b], reader, short=False))

    def test_cells_of_a_table(self):
        rows = [
            ("No.", "Player", "Birth Date", "Position"),
            ("1", "Tomas Verlik", "Feb. 2, 1989", "MF"),
            ("2", "Pavel Ostrak", "Feb. 4, 1988", "GK"),
            ("3", "Jan Morek", "Feb. 6, 1988", "MF"),
        ]
        lines = [L(t, 100 + 250 * c, 100 + 40 * r, 120) for r, row in enumerate(rows) for c, t in enumerate(row)]
        reader = [" ".join(" ".join(r) for r in rows)]
        keep = ocrfix.reader_text_lines(lines, reader)
        for t in ("Player", "MF", "GK", "1"):
            self.assertTrue(any(ln["text"] == t and id(ln) in keep for ln in lines), t)

    def test_chart_labels_are_not_a_table(self):
        # a bar chart's labels line up like a table, but the reader's text has none of them
        rows = [("Denmark", "22%"), ("Finland", "19%"), ("Ireland", "14%"), ("UK", "14%")]
        lines = [L(t, 100 + 300 * c, 100 + 40 * r, 100) for r, row in enumerate(rows) for c, t in enumerate(row)]
        reader = ["In Ireland 14 percent of people answered correctly, and in the UK too."]
        keep = ocrfix.reader_text_lines(lines, reader)
        self.assertFalse(any(id(ln) in keep for ln in lines))


if __name__ == "__main__":
    unittest.main()
