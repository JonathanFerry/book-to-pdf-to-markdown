"""12-03: a book held for review with "printed page numbers jump 65 -> 102"
and "goes backwards 95 -> 62": figure pages each carrying one figure ("Figure 62", "Figure 65" three
pages on) backed each other up as a run of page numbers inside the book's own run (offset 9)."""

import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from bookcap.analysis import resolve_printed


def pages(spec):
    """spec: {page: [candidate numbers]} for pages 1..max."""
    out = []
    for i in range(1, max(spec) + 1):
        out.append(
            SimpleNamespace(
                page=i,
                printed_candidates=[(str(n), 1, "bottom-foot-end") for n in spec.get(i, [])],
                printed_num=None,
                printed_kind=None,
                printed=None,
            )
        )
    return out


ELLIOTT = {
    60: [51],
    61: [52],
    62: [53],
    63: [54],
    65: [56],
    68: [59],
    78: [69],
    80: [71],
    81: [72],
    82: [73],
    86: [77],
    87: [78],
    90: [81],
    93: [84],
    94: [85],
    96: [87],
    99: [90],
    100: [91],
    101: [92],
    103: [94],
    104: [95],
    106: [62],
    109: [65],
    111: [102],
    112: [103],
    114: [105],
    116: [76],
    117: [77],
    124: [115],
    127: [118],
    128: [119],
    130: [121],
}


class FigureNumbersNotPages(unittest.TestCase):
    def test_elliott_figure_pages(self):
        ps = pages(ELLIOTT)
        resolve_printed(ps)
        got = {p.page: p.printed_num for p in ps if p.printed_num is not None}
        for fig in (106, 109, 116, 117):
            self.assertNotIn(fig, got)
        self.assertTrue(all(pg - n == 9 for pg, n in got.items()), got)

    def test_real_missing_pages_still_show(self):
        # pages 1-20 numbered 1-20, then four pages missing: 21-40 numbered 25-44
        spec = {i: [i] for i in range(1, 21)}
        spec.update({i: [i + 4] for i in range(21, 41)})
        ps = pages(spec)
        resolve_printed(ps)
        self.assertEqual(ps[19].printed_num, 20)
        self.assertEqual(ps[20].printed_num, 25)

    def test_figure_page_takes_its_page_number_candidate(self):
        spec = {i: [i + 2] for i in range(1, 31)}
        spec[15] = [40, 17]
        spec[18] = [43, 20]
        ps = pages(spec)
        resolve_printed(ps)
        self.assertEqual(ps[14].printed_num, 17)


if __name__ == "__main__":
    unittest.main()
