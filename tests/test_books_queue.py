"""The Apple Books queue runner: books are opened, captured and closed in order; a book that doesn't
open or pauses is recorded and the queue continues; a locked Mac stops the queue."""

import json
from pathlib import Path

from bookcap import books_queue
from tests.helpers import TempWorkspace


class Queue(TempWorkspace):
    def make_queue(self, n=3):
        q = {"name": "t", "authorized": "test",
             "books": [{"title": f"Book {i}", "author": "A", "asset_id": str(100 + i)} for i in range(n)]}
        p = self.tmp / "q.json"
        p.write_text(json.dumps(q))
        return p

    def test_order_skips_and_stop(self):
        opened, closed = [], []
        def runner(b):
            t = b.m["source"]["title"]
            if t == "Book 1":
                b.m["recovery"] = {"reason": "the reader app lost focus"}
                return "PAUSED"
            return "SUMMARY_PENDING"
        waiter = lambda title, **k: None if title == "Book 2" else title
        rep = books_queue.run_queue(self.cfg, self.make_queue(4), log=lambda s: None, opener=opened.append,
                                    waiter=waiter, closer=closed.append, runner=runner)
        out = [(r["title"], r["outcome"]) for r in rep["results"]]
        self.assertEqual(out, [("Book 0", "captured"), ("Book 1", "needs attention"), ("Book 2", "did not open"),
                               ("Book 3", "captured")])
        self.assertEqual(opened, ["100", "101", "102", "102", "103"])   # a book that does not open is tried twice
        self.assertEqual(closed, ["Book 0", "Book 3"])
        self.assertTrue(Path(str(self.tmp / "q") + "-report.md").exists())

    def test_locked_mac_stops_queue(self):
        def runner(b):
            b.m["recovery"] = {"reason": "preflight failed: screen is locked or the screen saver is running"}
            return "PAUSED"
        rep = books_queue.run_queue(self.cfg, self.make_queue(3), log=lambda s: None, opener=lambda i: None,
                                    waiter=lambda t, **k: t, closer=lambda w: True, runner=runner)
        self.assertEqual([r["outcome"] for r in rep["results"]], ["needs attention", "not started", "not started"])
        self.assertIn("locked", rep["stopped"])

    def test_already_captured_is_skipped(self):
        p = self.make_queue(1)
        calls = []
        books_queue.run_queue(self.cfg, p, log=lambda s: None, opener=calls.append, waiter=lambda t, **k: t,
                              closer=lambda w: True, runner=lambda b: "SUMMARY_PENDING")
        from bookcap import library
        b = library.all_books(self.cfg)[0]
        b.transition("SUMMARY_PENDING", "test", force=True)
        rep = books_queue.run_queue(self.cfg, p, log=lambda s: None, opener=calls.append, waiter=lambda t, **k: t,
                                    closer=lambda w: True, runner=lambda b: "SUMMARY_PENDING")
        self.assertEqual(rep["results"][0]["outcome"], "already captured")
        self.assertEqual(calls, ["100"])

    def test_captured_book_still_processing_is_not_opened(self):
        """A run stopped after a book's capture finished: the next run only processes it, without
        opening the reader (no Books window appears for it)."""
        p = self.make_queue(1)
        books_queue.run_queue(self.cfg, p, log=lambda s: None, opener=lambda i: None, waiter=lambda t, **k: t,
                              closer=lambda w: True, runner=lambda b: "SUMMARY_PENDING")
        from bookcap import library
        b = library.all_books(self.cfg)[0]
        with b.locked():
            b.m["stages"]["acquire"]["status"] = "done"
            b.m["stages"]["ocr"] = {"status": "running"}
            b.save()
        b.transition("OCR", "test", force=True)
        opened, ran = [], []
        rep = books_queue.run_queue(self.cfg, p, log=lambda s: None, opener=opened.append, waiter=lambda t, **k: t,
                                    closer=lambda w: True, runner=lambda b: ran.append(1) or "SUMMARY_PENDING")
        self.assertEqual(opened, [])
        self.assertEqual(ran, [1])
        self.assertEqual(rep["results"][0]["outcome"], "captured")
