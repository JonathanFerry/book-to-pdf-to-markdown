"""Results of the image review (`bookcap review import`): a reviewer may fill in what OCR could not read, and never
replace what it did read. Rejected results are recorded as rejected."""

from __future__ import annotations

from types import SimpleNamespace

from PIL import Image

from bookcap import library, review
from bookcap.util import BookcapError, atomic_write_json, read_json, read_jsonl
from tests.helpers import TempWorkspace

LINE = "the harbour master walked along the quay every morning"


def task(**kw) -> dict:
    return {
        "id": "p0001-l000",
        "page": 1,
        "kind": "transcribe_line",
        "ocr_text": LINE,
        "confidence": 0.5,
        "est_tokens": 800,
    } | kw


class Guardrails(TempWorkspace):
    def test_what_is_accepted(self):
        for t, result, why in (
            (task(), {"text": LINE.replace("quay", "wharf")}, "one word corrected"),
            (task(), {"text": LINE.replace("every", "[illegible]")}, "a word given as unreadable"),
            (task(confidence=0.1), {"text": "a different reading of this whole printed line"}, "OCR was only guessing"),
            (task(ocr_text=""), {"text": "a page OCR read nothing on"}, "nothing to disagree with"),
            (task(kind="describe_visual"), {"description": "a chart of tides"}, "a described figure"),
        ):
            with self.subTest(why):
                self.assertEqual(review.check_result(t, result), (True, "ok"))

    def test_what_is_refused(self):
        for t, result, reason in (
            (task(), {"text": "an unrelated sentence about something else"}, "agrees with OCR on only"),
            (task(), {"text": " ".join([LINE] * 3)}, "possible invention"),
            (task(confidence=0.1), {"text": " ".join([LINE] * 3)}, "possible invention"),
            (task(), {"text": None}, "text missing"),
            (task(), {}, "agrees with OCR on only 0%"),  # no text at all
            (task(kind="describe_visual"), {"text": LINE}, "description missing"),
            (task(kind="rewrite"), {"text": LINE}, "unknown task kind"),
        ):
            with self.subTest(reason):
                ok, why = review.check_result(t, result)
                self.assertFalse(ok)
                self.assertIn(reason, why)


class Import(TempWorkspace):
    def setUp(self):
        super().setUp()
        pdf = self.tmp / "demo.pdf"
        Image.new("RGB", (160, 240), "white").save(pdf, "PDF")
        self.book, _ = library.register(self.cfg, {"title": "Demo", "type": "pdf", "path": str(pdf)})

    def tasks(self, n=3):
        ts = [task(id=f"p000{i}-l000", page=i) for i in range(1, n + 1)]
        atomic_write_json(self.book.review_dir / "tasks.json", {"tasks": ts})

    def test_nothing_to_import_into(self):
        with self.assertRaisesRegex(BookcapError, "no review queue"):
            review.import_results(self.book, [{"id": "p0001-l000", "text": LINE}])

    def test_each_result_is_recorded_with_its_verdict(self):
        self.tasks()
        got = review.import_results(
            self.book,
            [
                {"id": "p0001-l000", "text": LINE},
                {"id": "p0002-l000", "text": "an unrelated sentence about something else"},
                {"id": "p0009-l000", "text": "a task nobody gave"},
            ],
        )
        self.assertEqual(got, {"accepted": 1, "rejected": 2})
        recs = read_jsonl(self.book.review_dir / "results.jsonl")
        self.assertEqual([(r["id"], r["accepted"]) for r in recs], [("p0001-l000", True), ("p0002-l000", False)])
        self.assertIn("agrees with OCR", recs[1]["why"])

    def test_an_interrupted_review_goes_on_with_what_is_left(self):
        self.tasks()
        self.assertEqual([[t["page"] for t in b] for b in review.batches(self.book, size=2)], [[1, 2], [3]])
        review.import_results(self.book, [{"id": "p0002-l000", "text": LINE}])
        self.assertEqual([[t["page"] for t in b] for b in review.batches(self.book, size=2)], [[1, 3]])

    def test_the_token_budget_is_a_ceiling(self):
        self.tasks()
        for budget, n in ((0, 0), (799, 0), (800, 1), (2399, 2), (2400, 3)):
            with self.subTest(budget):
                self.assertEqual(sum(map(len, review.batches(self.book, max_tokens=budget))), n)


class Queue(TempWorkspace):
    def test_flags_become_tasks_with_their_own_picture(self):
        """A crop shows the flagged line (in image pixels, OCR's boxes may be in another scale); a line flagged twice
        is one task, and the queue says when it is over the book's budget."""
        root = self.tmp
        page = Image.new("L", (400, 600), 255)
        page.paste(0, (100, 200, 300, 220))  # the second line's ink
        page.save(root / "page.png")
        ocr = {
            "width": 200,
            "height": 300,
            "lines": [
                {"text": "clear", "box": [50, 20, 100, 10], "confidence": 1.0},
                {"text": "unclear", "box": [50, 100, 100, 10], "confidence": 0.3},
            ],
        }
        book = SimpleNamespace(review_dir=root / "review", m={"resources": {}})
        pl = SimpleNamespace(
            book=book,
            cfg=self.cfg,
            pages_index=lambda: {"pages": [{"index": 1, "image": "page.png"}, {"index": 2}]},
            absp=lambda p: root / p,
            ocr_for=lambda e: ocr if e["index"] == 1 else None,
        )
        flags = [
            {"kind": "low_confidence_lines", "lines": [1]},
            {"kind": "possible_misread", "lines": [1], "detail": "rn for m?"},
            {"kind": "figure", "bbox": [0, 0, 200, 90]},
            {"kind": "ink_without_text"},
            {"kind": "printed_page_gap"},
        ]
        ana = {"pages": [{"page": 1, "flags": flags}, {"page": 2, "flags": flags}, {"page": 3, "flags": flags}]}
        got = review.build_review_queue(pl, ana)
        self.assertEqual(got["by_kind"], {"transcribe_line": 1, "describe_visual": 1, "transcribe_page": 1})
        tasks = read_json(book.review_dir / "tasks.json")["tasks"]
        self.assertEqual((tasks[0]["ocr_text"], tasks[0]["confidence"]), ("unclear", 0.3))
        with Image.open(tasks[0]["crop"]) as crop:
            self.assertEqual(crop.size, (248, 68))
            self.assertEqual(crop.convert("L").getpixel((124, 34)), 0)
        self.assertTrue(got["within_budget"])
        self.cfg.limits.ai_token_budget_per_book = got["est_tokens"] - 1
        self.assertFalse(review.build_review_queue(pl, ana)["within_budget"])
