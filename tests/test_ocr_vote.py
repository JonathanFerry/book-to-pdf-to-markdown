"""Multi-pass OCR voting (options.ocr_passes): invented words only."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from bookcap import ocrvote

UNKNOWN = {"zorb", "qlimt", "vlarn", "ploon"}  # what the (fake) spell checker does not know


def page(*lines):
    """lines: (text, y) with words 50 px apart from x=100, 40 px wide, 20 px tall."""
    out = []
    for text, y in lines:
        words = [{"text": t, "box": [100 + 50 * i, y, 40, 20]} for i, t in enumerate(text.split())]
        out.append({"text": text, "confidence": 0.9, "box": [100, y, 50 * len(words) - 10, 20], "words": words})
    return {"width": 600, "height": 400, "lines": out}


def texts(d):
    return [ln["text"] for ln in d["lines"]]


class Voting(unittest.TestCase):
    def test_majority_replaces_a_misread_word(self):
        base = page(("the zorb of gleam", 50))
        others = [page(("the orbit of gleam", 50)) for _ in range(4)] + [page(("the zorb of gleam", 50))]
        st = ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["the orbit of gleam"])
        self.assertEqual(st["replaced"], 1)
        self.assertTrue(base["lines"][0]["voted"])

    def test_known_word_breaks_a_split_vote(self):
        # three readings of one word: the known one wins on the bonus though it has no more votes
        base = page(("a qlimt bell", 50))
        others = [
            page(("a qlimt bell", 50)),
            page(("a vlarn bell", 50)),
            page(("a vlarn bell", 50)),
            page(("a climb bell", 50)),
            page(("a climb bell", 50)),
            page(("a climb bell", 50)),
        ]
        ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["a climb bell"])

    def test_known_base_word_never_becomes_garbled(self):
        base = page(("seven of nine", 50))
        others = [page(("seven ploon nine", 50)) for _ in range(6)]
        ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["seven of nine"])

    def test_close_vote_keeps_the_base(self):
        base = page(("by [4] steps", 50))
        others = [page(("by 14] steps", 50)) for _ in range(3)] + [page(("by [4] steps", 50)) for _ in range(2)]
        ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["by [4] steps"])

    def test_digits_and_footnote_marks(self):
        base = page(("in late 197% the sample<6 rose", 50))
        others = [page(("in late 1976 the sample26 rose", 50)) for _ in range(5)]
        ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["in late 1976 the sample26 rose"])

    def test_dash_runs_are_left_alone(self):
        base = page(("alpha -- beta", 50))
        others = [page(("alpha - beta", 50)) for _ in range(6)]
        ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["alpha -- beta"])

    def test_missing_list_number_is_added_to_its_line(self):
        base = page(("rule one", 50), ("rule two", 100))

        def with_number():
            d = page(("rule one", 50), ("rule two", 100))
            d["lines"].insert(
                1, {"text": "2)", "box": [40, 100, 30, 20], "words": [{"text": "2)", "box": [40, 100, 30, 20]}]}
            )
            return d

        others = [with_number() for _ in range(4)] + [page(("rule one", 50), ("rule two", 100))]
        st = ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["rule one", "2) rule two"])
        self.assertEqual(st["added"], 1)
        self.assertEqual(base["lines"][1]["box"][0], 40)

    def test_a_word_only_a_minority_sees_is_not_added(self):
        base = page(("rule one", 50))

        def extra():
            d = page(("rule one", 50))
            d["lines"].append(
                {"text": "x", "box": [400, 300, 20, 20], "words": [{"text": "x", "box": [400, 300, 20, 20]}]}
            )
            return d

        others = [extra(), extra()] + [page(("rule one", 50)) for _ in range(4)]
        ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["rule one"])

    def test_no_base_word_is_deleted(self):
        base = page(("keep every word", 50))
        others = [page(("keep word", 50)) for _ in range(6)]
        for d in others:  # 'every' missing in all other passes: the words keep their own places
            d["lines"][0]["words"][1]["box"] = [200, 50, 40, 20]
        ocrvote.vote_page([base] + others, UNKNOWN)
        self.assertEqual(texts(base), ["keep every word"])

    def test_merged_word_in_another_pass_is_one_slot(self):
        base = page(("gold fish swim", 50))

        def merged():
            d = page(("gold fish swim", 50))
            ln = d["lines"][0]
            ln["words"] = [ln["words"][0], {"text": "fish,swim", "box": [150, 50, 90, 20]}]
            return d

        slots = ocrvote.slots([base, merged(), merged()])
        joined = [s for s in slots if any(t["text"] == "fish,swim" for t in s)][0]
        self.assertEqual(ocrvote.reading(joined, 0), "fish swim")
        self.assertEqual(ocrvote.reading(joined, 1), "fish,swim")

    def test_a_slot_that_gains_other_words_is_left_alone(self):
        # other passes read a longer stretch over the base's one word (a line read out of place)
        base = page(("the zorb sat", 50))

        def longer():
            d = page(("the zorb sat", 50))
            d["lines"][0]["words"][1] = {"text": "quiet blue orbit", "box": [150, 50, 40, 20]}
            return d

        ocrvote.vote_page([base] + [longer() for _ in range(6)], UNKNOWN)
        self.assertEqual(texts(base), ["the zorb sat"])

    def test_same_characters_split_differently_may_change(self):
        base = page(("by 1942(21 then", 50))

        def split():
            d = page(("by 1942(21 then", 50))
            ln = d["lines"][0]
            ln["words"][1:2] = [{"text": "1942", "box": [150, 50, 25, 20]}, {"text": "(21", "box": [178, 50, 12, 20]}]
            return d

        ocrvote.vote_page([base] + [split() for _ in range(6)], UNKNOWN)
        self.assertEqual(texts(base), ["by 1942 (21 then"])

    def test_too_few_passes_change_nothing(self):
        base = page(("the zorb", 50))
        ocrvote.vote_page([base, page(("the orbit", 50))], UNKNOWN)
        self.assertEqual(texts(base), ["the zorb"])


class Plausible(unittest.TestCase):
    def test_rules(self):
        self.assertTrue(ocrvote.plausible("sample26", UNKNOWN))
        self.assertFalse(ocrvote.plausible("sample<6", UNKNOWN))
        self.assertFalse(ocrvote.plausible("zorb", UNKNOWN))
        self.assertTrue(ocrvote.plausible("(orbit),", UNKNOWN))
        self.assertTrue(ocrvote.plausible("12.48%", UNKNOWN))
        self.assertTrue(ocrvote.plausible("5)", UNKNOWN))
        self.assertFalse(ocrvote.plausible("1O76", UNKNOWN))
        self.assertFalse(ocrvote.plausible("bell!%!", UNKNOWN))
        self.assertTrue(ocrvote.plausible("well-known", UNKNOWN))
        self.assertFalse(ocrvote.plausible("well-zorb", UNKNOWN))


class Passes(unittest.TestCase):
    def test_variants_scale_and_boxes_map_back(self):
        im = Image.new("L", (100, 80), 255)
        for name in ocrvote.VARIANTS:
            v = ocrvote.make_variant(im, name)
            s = ocrvote.VARIANTS[name][0]
            self.assertEqual(v.size, (round(100 * s), round(80 * s)))
        d = ocrvote.scaled(
            {"lines": [{"text": "a", "box": [20, 40, 10, 8], "words": [{"text": "a", "box": [20, 40, 10, 8]}]}]}, 2.0
        )
        self.assertEqual(d["lines"][0]["words"][0]["box"], [10, 20, 5, 4])

    def test_variant_names(self):
        self.assertEqual(ocrvote.variant_names(True), list(ocrvote.VARIANTS))
        self.assertEqual(len(ocrvote.variant_names(2)), 2)

    def test_run_passes_reads_and_removes_images(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            img = td / "page_0001.png"
            Image.new("L", (60, 40), 255).save(img)
            seen = []

            def fake_ocr(paths):
                seen.extend(paths)
                self.assertTrue(all(p.exists() for p in paths))
                out = {}
                for p in paths:
                    with Image.open(p) as im:
                        out[p] = {"lines": [], "width": im.width}
                return out

            out = ocrvote.run_passes([img], td / "work", ["x2", "blur"], fake_ocr)
            self.assertEqual([s for s, _ in out[0]], [2.0, 1.0])
            self.assertEqual(out[0][0][1]["width"], 120)
            self.assertFalse(any(p.exists() for p in seen))


if __name__ == "__main__":
    unittest.main()
