"""Batches and the Books queue when books fail, wait or are interrupted: every book asked for gets an outcome, one
book's trouble never stops or changes another, and nothing runs without approval."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from unittest import mock

from bookcap import books_queue, cli, library
from bookcap.manifest import Book
from bookcap.pipeline import Pipeline
from bookcap.queue import Runner, add_batch
from bookcap.util import BookcapError, atomic_write_json, file_lock, read_json
from tests.helpers import TempWorkspace
from tests.portable import PortablePipeline, needs_pdf_tools


@needs_pdf_tools
class Batch(PortablePipeline):
    def setUp(self):
        super().setUp()
        self.apple = self.stand_ins()
        self.slept: list[float] = []

    def runner(self, cfg=None, until=None, **kw) -> Runner:
        return Runner(self.cfg, until=until, log=lambda s: None, sleep=self.slept.append, **kw)

    def batch_run(self, name="b", approve=False) -> tuple[int, dict, str]:
        """`bookcap batch run`: its exit code, the report on stdout, and what it told the operator on stderr."""
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(cli, "Runner", self.runner),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.cmd_batch_run(self.cfg, argparse.Namespace(name=name, until=None, approve=approve))
        return code, json.loads(out.getvalue()), err.getvalue()

    def add(self, *paths, approved=True, name="b"):
        toml = f'[batch]\nname = "{name}"\napproved = {str(approved).lower()}\n'
        for p in paths:
            toml += f'[[book]]\nsource = "pdf"\npath = "{p}"\ntitle = "{p.stem}"\nauthor = "A. Tester"\n'
        f = self.tmp / f"{name}.toml"
        f.write_text(toml)
        return add_batch(self.cfg, f)

    def test_a_broken_book_does_not_stop_the_others(self):
        broken = self.tmp / "broken.pdf"
        broken.write_bytes(b"%PDF-1.4\n%not a document\n")
        ids = self.add(self.pdf("first.pdf"), broken, self.pdf("last.pdf", image_only={1}))["added"]
        code, rep, err = self.batch_run()
        self.assertEqual(rep["outcome"], dict(zip(ids, ["PDF_READY", "FAILED", "PDF_READY"], strict=True)))
        self.assertEqual((code, rep["needs_attention"]), (1, [ids[1]]))
        self.assertIn(f"{ids[1]}: FAILED", err)
        done = {i: library.resolve(self.cfg, i).m["artifacts"]["searchable_pdf"]["sha256"] for i in (ids[0], ids[2])}
        # a second run redoes nothing, still names the failed book, and doesn't retry it unasked
        code, rep, _ = self.batch_run()
        self.assertEqual((code, rep["results"], rep["held_before_run"]), (1, {}, {ids[1]: "FAILED"}))
        self.assertEqual(sorted(rep["already_done"]), sorted(done))
        for i, sha in done.items():
            self.assertEqual(library.resolve(self.cfg, i).m["artifacts"]["searchable_pdf"]["sha256"], sha)

    def test_an_unapproved_batch_converts_nothing(self):
        ids = self.add(self.pdf("one.pdf"), approved=False)["added"]
        with self.assertRaisesRegex(BookcapError, "not approved"):
            self.batch_run()
        self.assertEqual(library.resolve(self.cfg, ids[0]).state, "PENDING")
        self.assertFalse((self.cfg.queue_dir / "last_run.json").exists())
        code, rep, _ = self.batch_run(approve=True)
        self.assertEqual((code, rep["outcome"]), (0, {ids[0]: "PDF_READY"}))
        stored = read_json(self.cfg.queue_dir / "batches.json")["batches"]["b"]["approved"]
        self.assertIs(stored, False)  # --approve is for that run only

    def test_a_stored_approval_that_is_not_true_or_false_is_refused(self):
        self.add(self.pdf("one.pdf"))
        q = read_json(self.cfg.queue_dir / "batches.json")
        q["batches"]["b"]["approved"] = "false"  # a non-empty string: true to `if`
        atomic_write_json(self.cfg.queue_dir / "batches.json", q)
        with self.assertRaisesRegex(BookcapError, "not true or false"):
            self.batch_run()

    def test_a_batch_with_a_missing_source_registers_none_of_its_books(self):
        with self.assertRaisesRegex(BookcapError, "source not found"):
            self.add(self.pdf("one.pdf"), self.tmp / "missing.pdf")
        self.assertEqual(library.all_books(self.cfg), [])
        self.assertFalse((self.cfg.queue_dir / "batches.json").exists())

    def test_a_passing_error_is_retried_and_recorded(self):
        ids = self.add(self.pdf("one.pdf", image_only={1}))["added"]
        faults = ["Vision busy", "Vision busy"]
        self.apple.before_read = lambda image: faults.pop() if image.stem == "page_0002" and faults else None
        code, rep, _ = self.batch_run()
        self.assertEqual((code, rep["outcome"][ids[0]]), (0, "PDF_READY"))
        self.assertEqual(len(self.slept), 2)
        book = library.resolve(self.cfg, ids[0])
        self.assertEqual([r["attempt"] for r in book.m["retries"]], [1, 2])
        self.assertEqual(self.apple.read.count("page_0001.png"), 1)  # a page read before the error isn't read again

    def test_an_error_that_stays_ends_in_failed_not_in_a_loop(self):
        ids = self.add(self.pdf("one.pdf", image_only={1}), self.pdf("two.pdf"))["added"]
        self.apple.before_read = lambda image: "Vision down" if "one" in str(image) and "0002" in image.stem else None
        code, rep, _ = self.batch_run()
        self.assertEqual((code, rep["outcome"]), (1, {ids[0]: "FAILED", ids[1]: "PDF_READY"}))
        self.assertEqual(len(self.slept), self.cfg.limits.max_retries)
        self.assertTrue(all(0 < s <= self.cfg.limits.backoff_max_s for s in self.slept))
        self.assertIn("Vision down", library.resolve(self.cfg, ids[0]).m["failures"][-1]["error"])

    def test_a_book_open_in_another_process_is_busy_and_untouched(self):
        ids = self.add(self.pdf("one.pdf"), self.pdf("two.pdf"))["added"]
        with Book(library.resolve(self.cfg, ids[0]).root).locked():
            code, rep, err = self.batch_run()
        self.assertEqual((code, rep["outcome"]), (1, {ids[0]: "BUSY", ids[1]: "PDF_READY"}))
        self.assertIn(f"{ids[0]}: BUSY", err)
        self.assertEqual(library.resolve(self.cfg, ids[0]).state, "PENDING")
        self.assertEqual(self.batch_run()[0], 0)  # free again: it is simply run

    def test_low_disk_defers_captures_and_converts_nothing_blindly(self):
        book, _, reader = self.screen_book(4)
        atomic_write_json(
            self.cfg.queue_dir / "batches.json", {"batches": {"b": {"books": [book.book_id], "approved": True}}}
        )
        run = lambda: self.runner(driver_factory=lambda b: reader).run([book.book_id], approved=True)  # noqa: E731
        with mock.patch("bookcap.config.free_disk_bytes", return_value=0):
            rep = run()
        self.assertEqual((rep["outcome"], reader.presses), ({book.book_id: "DEFERRED"}, 0))
        self.assertIn("free disk space", rep["deferred"][book.book_id])
        self.assertEqual(run()["outcome"], {book.book_id: "PDF_READY"})

    def test_a_capture_waits_for_the_screen_and_says_so(self):
        book, _, reader = self.screen_book(4)
        with file_lock(self.cfg.gui_lock):
            rep = self.runner(driver_factory=lambda b: reader).run([book.book_id], approved=True)
        self.assertEqual(rep["outcome"], {book.book_id: "BUSY"})
        self.assertIn("capturing a book on screen", rep["busy"][book.book_id])

    def test_a_batch_killed_part_way_is_finished_by_the_next_run(self):
        ids = self.add(*[self.pdf(f"{n}.pdf") for n in ("one", "two", "three")])["added"]
        victim, real = library.resolve(self.cfg, ids[1]).root, Pipeline.stage_pdf

        def die(pl, st):
            if pl.book.root == victim:
                raise KeyboardInterrupt
            return real(pl, st)

        with mock.patch.object(Pipeline, "stage_pdf", die), self.assertRaises(KeyboardInterrupt):
            self.batch_run()
        self.assertFalse((self.cfg.queue_dir / "last_run.json").exists())  # no report claims it finished
        self.assertNotEqual(library.resolve(self.cfg, ids[1]).state, "PDF_READY")
        code, rep, _ = self.batch_run()
        self.assertEqual((code, set(rep["outcome"].values())), (0, {"PDF_READY"}))
        self.assertEqual(library.resolve(self.cfg, ids[1]).m["stages"]["acquire"]["attempts"], 1)


class BooksQueue(TempWorkspace):
    """The Apple Books queue: what it does with each book, with the reader and the pipeline stubbed."""

    def queue(self, *books, **kw) -> dict:
        path = self.tmp / "q.json"
        items = [{"title": t, "author": "A", "asset_id": str(k), **x} for k, (t, x) in enumerate(books, 1)]
        path.write_text(json.dumps({"name": "q", "authorized": "test", "books": items}))
        self.opened, self.closed = [], []
        args = {
            "opener": self.opened.append,
            "waiter": lambda title, **k: title,
            "closer": self.closed.append,
            "runner": lambda b: "PDF_READY",
            **kw,
        }
        return books_queue.run_queue(self.cfg, path, log=lambda s: None, **args)

    def book(self, title="One", state=None, **stages) -> Book:
        src = {"type": "apple_books", "title": title, "author": "A"}
        b, _ = library.register(
            self.cfg, src, {"profile": "books", "rtl": False, "start": "beginning"}, {"note": "test"}
        )
        for name, status in stages.items():
            b.stage(name)["status"] = status
        b.save()
        if state:
            b.transition(state, "test", force=True)
        return b

    def outcomes(self, rep) -> list[str]:
        return [r["outcome"] for r in rep["results"]]

    def test_a_crash_in_one_book_is_reported_and_the_next_one_runs(self):
        def runner(b):
            if b.m["source"]["title"] == "One":
                raise RuntimeError("reader crashed")
            return "PDF_READY"

        rep = self.queue(("One", {}), ("Two", {}), runner=runner)
        self.assertEqual(self.outcomes(rep), ["needs attention", "captured"])
        self.assertIn("RuntimeError: reader crashed", rep["results"][0]["reason"])
        self.assertEqual(self.closed, ["One", "Two"])
        self.assertEqual(read_json(self.tmp / "q-report.json")["results"], rep["results"])
        self.assertIn("| One | needs attention |", (self.tmp / "q-report.md").read_text())

    def test_a_crash_while_processing_a_captured_book(self):
        self.book(acquire="done")

        def runner(b):
            raise RuntimeError("no memory")

        rep = self.queue(("One", {}), runner=runner)
        self.assertEqual((self.outcomes(rep), self.opened), (["needs attention"], []))
        self.assertIn("no memory", rep["results"][0]["reason"])

    def test_a_paused_book_is_resumed_at_the_stage_it_stopped(self):
        b = self.book(acquire="running")
        b.transition("CAPTURING", "test", force=True)
        b.pause("the reader app lost focus", "", "focus")
        seen = []

        def runner(b):
            seen.append((b.state, b.stage("acquire")["status"]))
            return "PDF_READY"

        self.assertEqual(self.outcomes(self.queue(("One", {}), runner=runner)), ["captured"])
        self.assertEqual(seen, [("CAPTURING", "pending")])

    def test_a_stage_left_running_by_a_killed_session_starts_again(self):
        self.book(state="CAPTURING", acquire="running")
        seen = []
        self.queue(("One", {}), runner=lambda b: seen.append(b.stage("acquire")["status"]) or "PDF_READY")
        self.assertEqual(seen, ["pending"])

    def test_a_book_waiting_for_review_is_neither_opened_nor_run(self):
        b = self.book(state="NEEDS_REVIEW")
        b.m["validation"] = {"blocking": ["end of book not proven"]}
        b.save()
        rep = self.queue(("One", {}), runner=lambda b: self.fail("it was run"))
        self.assertEqual((self.outcomes(rep), self.opened), (["captured, needs review"], []))
        self.assertEqual(rep["results"][0]["reason"], "end of book not proven")
        self.assertEqual(library.resolve(self.cfg, b.book_id).state, "NEEDS_REVIEW")

    def test_a_review_stop_is_reported_with_its_reasons(self):
        def runner(b):
            b.m["validation"] = {"blocking": ["page count mismatch"]}
            return "NEEDS_REVIEW"

        rep = self.queue(("One", {}), runner=runner)
        self.assertEqual(self.outcomes(rep), ["captured, needs review"])
        self.assertEqual((rep["results"][0]["reason"], self.closed), ("page count mismatch", ["One"]))

    def test_a_paused_book_keeps_its_window_open(self):
        def runner(b):
            b.m["recovery"] = {"reason": "the window changed size"}
            return "PAUSED"

        self.assertEqual(self.outcomes(self.queue(("One", {}), runner=runner)), ["needs attention"])
        self.assertEqual(self.closed, [])

    def test_recheck_of_a_book_that_does_not_open_or_fails(self):
        b = self.book(state="PDF_READY")
        b.m.setdefault("capture", {})["status"] = "ended"
        b.save()
        item = ("One", {"book_id": b.book_id, "recheck_end": True})
        rep = self.queue(item, waiter=lambda title, **k: None, rechecker=lambda b: self.fail("not open"))
        self.assertEqual((self.outcomes(rep), len(self.opened)), (["did not open"], 2))

        def rechecker(b):
            raise RuntimeError("no window")

        rep = self.queue(item, rechecker=rechecker)
        self.assertEqual((self.outcomes(rep), self.closed), (["needs attention"], ["One"]))
        self.assertEqual(library.resolve(self.cfg, b.book_id).state, "PDF_READY")

    def test_a_window_counts_only_when_it_is_new_and_stays(self):
        """Books' library window can show a book's title for a moment; another book's window never counts."""
        win = lambda i, title: {"id": i, "title": title, "layer": 0, "alpha": 1}  # noqa: E731
        looks = [[win(1, "One")], [win(1, "Library")], [win(2, "Two")], [win(3, "One")], [win(3, "One")]]
        with mock.patch.object(books_queue, "_windows", side_effect=looks) as looked:
            self.assertEqual(books_queue.wait_for_window("One", sleep=lambda s: None, before={1: "Library"}), "One")
        self.assertEqual(looked.call_count, 5)
        with mock.patch.object(books_queue, "_windows", return_value=[win(2, "Two")]):
            self.assertIsNone(books_queue.wait_for_window("One", timeout=9, sleep=lambda s: None))
