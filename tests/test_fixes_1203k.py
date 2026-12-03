"""12-03: Book 34's contents opened the answer key ("Chapter 11 Public Speaking"
on one line there) instead of chapters headed "CHAP-" / "TER 11" over the title; chapter 1's opener
joined "CHAP-" with a title line beside it that grazed its edge; entries the reader reported with no
text (chapters 2, 4, 6, 8) were not linked at all."""

import unittest

from bookcap.pdfbuild import _earlier_opener, _under


class Openers(unittest.TestCase):
    def test_grazing_title_is_not_the_second_half(self):
        self.assertFalse(_under(135, 247, [373, 261, 903, 55]))     # "Are You Ready to Begin ..."
        self.assertTrue(_under(135, 247, [135, 294, 228, 45]))      # "TER 1"

    def test_opener_before_answer_key(self):
        heads = [set() for _ in range(300)]
        heads[238] = {"chapter 11", "public speaking"}
        heads[294] = {"chapter 11 public speaking"}
        self.assertEqual(_earlier_opener("Chapter 11 Public Speaking", ("page", 294), 7, {7}, heads), ("page", 238))

    def test_only_from_a_contents_page(self):
        heads = [set() for _ in range(300)]
        heads[238] = {"chapter 11"}
        self.assertEqual(_earlier_opener("Chapter 11", ("page", 294), 100, {7}, heads), ("page", 294))

    def test_no_opener_keeps_target(self):
        heads = [set() for _ in range(300)]
        self.assertEqual(_earlier_opener("Chapter 4", ("page", 81), 7, {7}, heads), ("page", 81))



class RomanChapters(unittest.TestCase):
    def test_chapter_ii_is_not_close_to_chapter_i(self):
        from bookcap.pdfbuild import _close
        self.assertFalse(_close("chapter ii", "chapter i"))
        self.assertFalse(_close("chapter viii", "chapter vii"))
        self.assertTrue(_close("if i were you", "if twere you"))


if __name__ == "__main__":
    unittest.main()
