"""2026-12-05 (audit fix 4): two PDF-verification alarms on a scanned book that were the checker's, not
the PDF's. A facsimile printed sideways that pdftotext reads short while PDFKit and pypdf find every
letter; and a facsimile page whose words are read in another order, next to the page that retypes it."""

import unittest

from bookcap import pdfverify

A = (
    "The quick brown fox jumps over the lazy dog while the patient heron waits beside the "
    "quiet river for the evening tide to turn"
)
B = (
    "Seven silver lanterns hung along the harbour wall and every one of them swayed as the "
    "northern wind came in over the grey water"
)


class ExtractorOnlyTest(unittest.TestCase):
    def test_one_extractor_short_others_full(self):
        expected = [A, B]
        ex = {"pdftotext": [A, B[:40]], "pypdf": [A, B], "pdfkit": [A, B]}
        low = [(2, 0.3, 0.4)]
        self.assertEqual(pdfverify.extractor_only("pdftotext", low, expected, ex), low)

    def test_text_really_missing_is_kept(self):
        expected = [A, B]
        ex = {"pdftotext": [A, B[:40]], "pypdf": [A, B[:40]], "pdfkit": [A, B]}
        self.assertEqual(pdfverify.extractor_only("pdftotext", [(2, 0.3, 0.4)], expected, ex), [])

    def test_needs_two_other_extractors(self):
        ex = {"pdftotext": [B[:40]], "pypdf": [B]}
        self.assertEqual(pdfverify.extractor_only("pdftotext", [(1, 0.3, 0.4)], [B], ex), [])


class MisplacedTest(unittest.TestCase):
    def test_swapped_pages_are_found(self):
        self.assertEqual(pdfverify.misplaced_pages([A, B], [B, A]), [1, 2])

    def test_own_letters_in_another_order_is_in_place(self):
        # the facsimile (page 1) read column by column; page 2 retypes it in reading order
        words = A.split()
        scrambled = " ".join(words[1::2] + words[0::2])
        self.assertEqual(pdfverify.misplaced_pages([A, A], [scrambled, A]), [])


if __name__ == "__main__":
    unittest.main()
