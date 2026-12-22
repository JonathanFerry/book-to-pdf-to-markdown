"""Capture-engine regression tests against the fault-injecting simulator.

Each test states what it proves. "Proves" here means: for the modelled fault,
the engine either captures every screen exactly once in reading order, or stops
(PAUSED / SKIPPED) without claiming completion. The simulator's behaviour is a
model of a reader app; see docs/TESTING.md for what a model cannot show.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from bookcap import imaging
from bookcap.capture import engine as engine_mod
from bookcap.capture.engine import CaptureEngine
from bookcap.capture.pagetext import visible_text
from bookcap.capture.sim import Faults, SimBooks, SimCrash, SimReader, make_text_screens
from bookcap.config import Limits
from bookcap.manifest import Book
from bookcap.util import NeedsIntervention, Skip, read_jsonl
from tests.helpers import TempWorkspace


def sha(arr: np.ndarray) -> str:
    return hashlib.sha256(arr.tobytes()).hexdigest()


class EngineCase(TempWorkspace):
    N = 14

    def make(self, faults: Faults | None = None, n: int | None = None, start: int = 0, location=None, **kw):
        n = n or self.N
        screens, _ = make_text_screens(n, **kw)
        self.screens = screens
        self.sim = SimReader(screens, faults or Faults(), location_mode=location, start_index=start)
        self.book = Book.create(self.tmp / f"book{len(list(self.tmp.iterdir()))}", "b", {"type": "sim", "title": "Sim"})
        self.limits = Limits()
        return self.sim

    def engine(self) -> CaptureEngine:
        return CaptureEngine(self.book, self.sim, self.limits)

    def committed_indices(self) -> list[int]:
        index = {}
        for i, s in enumerate(self.screens):
            index.setdefault(sha(s), i)
        return [index.get(r["pixel_sha256"], -1) for r in read_jsonl(self.book.captures_journal)]

    def assert_complete(self, expected: list[int] | None = None):
        exp = expected if expected is not None else list(range(len(self.screens)))
        self.assertEqual(self.committed_indices(), exp)
        cap = self.book.m["capture"]
        self.assertTrue(cap["start"]["verified"])
        self.assertTrue(cap["end"]["verified"])
        # Files on disk == journal, nothing deleted, nothing extra.
        files = sorted(p.name for p in self.book.captures_dir.glob("screen_*.png"))
        self.assertEqual(files, [r["file"] for r in read_jsonl(self.book.captures_journal)])

    def kinds(self) -> list[str]:
        return [s["kind"] for s in self.book.m["suspects"]]


class TestScenarios(EngineCase):
    def test_01_normal_capture(self):
        """1. A normal multi-page capture commits every screen once, in order, with start, every
        adjacency and end proven by navigation."""
        self.make()
        out = self.engine().run()
        self.assertEqual(out["screens"], self.N)
        self.assert_complete()
        verified = {r["verified"] for r in read_jsonl(self.book.captures_journal)}
        self.assertLessEqual(verified, {"start", "backstep"})

    def test_02_turn_does_not_advance(self):
        """2. Dropped key presses: the engine notices the unchanged screen, re-sends exactly one
        turn at a time, and still captures every screen exactly once."""
        self.make(Faults(miss_next={2, 9, 10, 23}))
        self.engine().run()
        self.assert_complete()
        self.assertTrue({"unchanged_then_advanced", "turn_retried"} & set(self.kinds()))

    def test_03_turn_advances_too_far(self):
        """3. A press that turns two or three screens: the back-step exposes the skip, the skipped
        screens are recovered and committed in reading order."""
        self.make(Faults(double_next={5}, triple_next={20}))
        self.engine().run()
        self.assert_complete()
        self.assertGreaterEqual(self.kinds().count("multi_advance"), 2)
        flags = [r["flags"] for r in read_jsonl(self.book.captures_journal)]
        self.assertTrue(any("skipped_screen_recovered" in f for f in flags))

    def test_04_duplicate_screenshot_never_committed_twice(self):
        """4. A turn that fails leaves the same screen on display; that duplicate is never committed
        as a second page (upstream kept such duplicates as separate pages)."""
        self.make(Faults(miss_next={4, 5}))
        self.engine().run()
        hashes = [r["pixel_sha256"] for r in read_jsonl(self.book.captures_journal)]
        self.assertEqual(len(hashes), len(set(hashes)))
        self.assert_complete()

    def test_05_missing_page_cannot_pass_silently(self):
        """5. A jump far beyond what the back-step can bridge (e.g. a link or menu jump) pauses the
        job; screens after the jump are not committed as if contiguous."""
        self.make(Faults(jump={8: 12}), n=20)
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "unexpected_navigation")
        idx = self.committed_indices()
        self.assertEqual(idx, list(range(len(idx))))  # contiguous prefix only

    def test_06_delayed_transition_and_loading_placeholder(self):
        """6. Slow renders, a blank loading placeholder and an animated spinner: the engine waits
        for a stable, non-placeholder screen and never commits the placeholder."""
        f = Faults(delay={3: 2.5, 9: 6.0, 15: 1.0}, blank_while_loading=True, animation_s=0.4)
        self.make(f)
        self.engine().run()
        self.assert_complete()
        self.make(Faults(delay={4: 3.0, 12: 2.0}, spinner_while_loading=True))
        self.engine().run()
        self.assert_complete()

    def test_07_focus_loss(self):
        """7. Focus loss: the press is never delivered elsewhere; the engine re-activates the reader
        once and continues, or pauses if the reader cannot be brought back."""
        self.make(Faults(focus_loss={6: True, 17: True}))
        self.engine().run()
        self.assert_complete()
        self.assertIn("focus_lost", self.kinds())
        self.make(Faults(focus_loss={6: False}))
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertIn(cm.exception.code, ("focus",))

    def test_08_crash_mid_capture_then_resume(self):
        """8 + 9. A crash in the middle of a page turn or a screenshot loses nothing: a new process
        resumes from the journal and finishes with every screen exactly once."""
        for faults in (Faults(crash_at_press={11}), Faults(crash_at_capture={60}), Faults(crash_at_press={2})):
            with self.subTest(faults=faults):
                self.make(faults)
                with self.assertRaises(SimCrash):
                    self.engine().run()
                self.sim.faults.crash_at_press.clear()
                self.sim.faults.crash_at_capture.clear()
                self.engine().run()  # fresh engine = restarted process
                self.assert_complete()

    def test_08b_crash_between_rename_and_journal(self):
        """8b. Crash after the image was renamed into place but before its journal line: the orphan
        file is quarantined (not deleted) and the screen is committed again on resume."""
        self.make()
        real = engine_mod.append_jsonl
        calls = {"n": 0}

        def flaky(path, rec):
            calls["n"] += 1
            if calls["n"] == 6:
                raise SimCrash("power loss")
            return real(path, rec)

        with mock.patch.object(engine_mod, "append_jsonl", flaky), self.assertRaises(SimCrash):
            self.engine().run()
        self.engine().run()
        self.assert_complete()
        self.assertTrue(any((self.book.captures_dir / ".orphans").iterdir()))

    def test_08c_crash_during_journal_write(self):
        """8c. Power loss halfway through writing a journal line: resume moves the torn bytes aside
        (kept, not deleted), re-commits that screen, and a second interruption later resumes too.
        Every screen ends up exactly once, in order, with one journal record each."""
        self.make()
        real = engine_mod.append_jsonl

        def torn_at(n):
            calls = {"n": 0}

            def flaky(path, rec):
                calls["n"] += 1
                if calls["n"] == n:
                    line = json.dumps(rec, sort_keys=True).encode()
                    with open(path, "ab") as f:
                        f.write(line[: len(line) // 2])
                    raise SimCrash("power loss mid-write")
                return real(path, rec)

            return flaky

        for n in (6, 4):  # second crash comes 4 records into the resumed run
            with mock.patch.object(engine_mod, "append_jsonl", torn_at(n)), self.assertRaises(SimCrash):
                self.engine().run()
        self.engine().run()
        self.assert_complete()
        torn = self.book.captures_journal.with_name(self.book.captures_journal.name + ".torn")
        self.assertEqual(len(torn.read_bytes().splitlines()), 2)
        self.assertIn("journal_torn_tail", self.kinds())
        recs = read_jsonl(self.book.captures_journal)
        self.assertEqual(len(recs), len({r["seq"] for r in recs}))

    def test_09_resume_when_reader_moved(self):
        """9. Resume after the reader was moved ahead or back while the job was stopped: the engine
        finds its position by matching captures and continues without gaps or repeats."""
        self.make(Faults(crash_at_press={16}))
        with self.assertRaises(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press.clear()
        self.sim.idx = min(self.sim.idx + 3, self.N - 1)  # someone paged ahead
        self.engine().run()
        self.assert_complete()
        self.make(Faults(crash_at_press={20}))
        with self.assertRaises(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press.clear()
        self.sim.idx = 1  # someone paged back
        self.engine().run()
        self.assert_complete()

    def test_09b_resume_far_away_pauses_with_instructions(self):
        """9b. If the reader is nowhere near the last capture, resume pauses with a recovery target."""
        self.make(Faults(crash_at_press={16}), n=30)
        with self.assertRaises(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press.clear()
        self.sim.idx = 29
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "position")
        self.assertTrue((self.book.root / "RECOVERY_TARGET.png").exists())

    def test_10_false_end_of_book(self):
        """10. A frozen reader (ignores every key for a while) is not mistaken for the end of the
        book: the job pauses; after the freeze, resume completes the book."""
        self.make(Faults(freeze_from=14, freeze_until=40))
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "frozen")
        self.assertNotIn("end", self.book.m["capture"])
        self.sim.faults.freeze_from = None
        self.engine().run()
        self.assert_complete()

    def test_10b_reader_position_contradicts_end(self):
        """10b. 'next' blocked while the reader reports page 6 of 14: paused as a false end."""
        self.make(Faults(freeze_from=None), location="screen")
        sim = self.sim
        orig = sim.press

        def blocked(direction):
            if direction == "next" and sim.idx == 5:
                sim.presses += 1
                return
            return orig(direction)

        sim.press = blocked
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "false_end")

    def test_10c_upstream_dhash_false_end(self):
        """10c. Regression for upstream's end-of-book rule (3 consecutive 9x8 dHash matches end the
        capture and delete the last 3 pages). Distinct pages that look alike at thumbnail scale (a
        run of plates that differ only in their caption) satisfy that rule; here every one is kept."""
        from PIL import Image, ImageDraw

        from bookcap.capture.sim import _font

        screens = []
        for i in range(12):
            im = Image.new("L", (900, 1200), 250)
            d = ImageDraw.Draw(im)
            d.rectangle((120, 150, 780, 850), outline=30, width=6)
            for k in range(8):
                d.line((150, 200 + 80 * k, 750, 820 - 60 * k), fill=60, width=4)
            d.text((120, 900), f"Plate {i + 1}. Observed values for condition {chr(65 + i)}", fill=20, font=_font(30))
            screens.append(__import__("numpy").asarray(im, dtype="uint8").copy())
        hashes = [imaging.dhash64(s) for s in screens]
        run = best = 0
        for a, b in zip(hashes, hashes[1:], strict=False):
            run = run + 1 if imaging.hamming(a, b) <= 5 else 0
            best = max(best, run)
        self.assertGreaterEqual(best, 3, "fixture must satisfy upstream's 3-in-a-row end rule")
        self.screens = screens
        self.sim = SimReader(screens)
        self.book = Book.create(self.tmp / "dh", "dh", {"type": "sim", "title": "x"})
        self.limits = Limits()
        self.engine().run()
        self.assert_complete()

    def test_11_legitimate_blank_or_repeated_pages(self):
        """11. Blank pages and an exactly repeated page do not end the capture. With a reader-reported
        page number the repeated page is kept as its own screen; without one it is collapsed and
        recorded (identical content: nothing distinct can be lost)."""
        self.make(Faults(), n=16, blanks={4, 5, 6}, repeats={10})
        self.engine().run()
        idx = self.committed_indices()
        self.assertEqual(idx[-1], 15)
        self.assertEqual(sorted(set(idx)), [i for i in range(16) if i not in (5, 6, 10)] or idx)
        self.make(Faults(), n=16, repeats={10}, location="page")
        self.engine().run()
        recs = read_jsonl(self.book.captures_journal)
        self.assertEqual(len(recs), 16)
        self.assertIn("identical_to_previous", recs[10]["flags"])

    def test_12_corrupted_screenshot(self):
        """12. Truncated screenshot files are rejected by full decoding and retaken; a capture that
        keeps failing pauses instead of committing a broken file."""
        self.make(Faults(corrupt_capture={5, 40, 41, 90}))
        self.engine().run()
        self.assert_complete()
        self.assertIn("corrupt_screenshot", self.kinds())
        self.make(Faults(corrupt_capture=set(range(30, 200))))
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "capture_failed")

    def test_12b_corrupted_file_on_disk_before_resume(self):
        """12b. A committed capture damaged on disk is detected on resume (sha256); the journal is cut
        back to the last good screen and the rest is captured again."""
        self.make(Faults(crash_at_press={25}))
        with self.assertRaises(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press.clear()
        recs = read_jsonl(self.book.captures_journal)
        victim = self.book.captures_dir / recs[3]["file"]
        victim.write_bytes(victim.read_bytes()[:200])
        self.engine().run()
        self.assert_complete()
        self.assertIn("journal_truncated", self.kinds())


class TestGuards(EngineCase):
    def test_protected_window_is_skipped(self):
        """Protected (black) windows and windows that refuse capture are skipped, not worked around."""
        self.make(Faults(black=True))
        with self.assertRaises(Skip):
            self.engine().run()
        self.make(Faults(sharing_none=True))
        with self.assertRaises(Skip):
            self.engine().run()

    def test_window_resize(self):
        """A resized window is restored to its baseline size, or the job pauses (reflow)."""
        self.make(Faults(resize_at={9}))
        self.engine().run()
        self.assert_complete()
        self.assertIn("window_resized", self.kinds())
        self.make(Faults(resize_at={9}, restore_allowed=False))
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "geometry")

    def test_lock_and_quit(self):
        """Screen lock and an app that quits pause the job (UI capture cannot run locked)."""
        self.make(Faults(locked_at={7}))
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "locked")
        self.make(Faults(quit_at={7}))
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "app_gone")

    def test_screen_limit_is_not_completion(self):
        """Hitting max_screens_per_book pauses; it never marks the book complete."""
        self.make(n=30)
        self.limits.max_screens_per_book = 10
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "limit")
        self.assertNotIn("end", self.book.m["capture"])

    def test_starts_mid_book_rewinds(self):
        """A book left open mid-way is rewound to its first screen before capture starts."""
        self.make(start=6)
        self.engine().run()
        self.assert_complete()
        self.assertEqual(self.book.m["capture"]["start"]["rewound"], 6)

    def test_start_current_policy_refuses_mid_book(self):
        self.make(start=4)
        e = self.engine()
        e.start_policy = "current"
        with self.assertRaises(NeedsIntervention) as cm:
            e.run()
        self.assertEqual(cm.exception.code, "start")

    def test_same_screen_metric_separates_text_pages(self):
        """The screen-equality metric never confuses two different text screens, while identical
        re-captures compare equal (calibration for SAME_FRACTION)."""
        screens, _ = make_text_screens(30, size=(900, 1200), lines=24)
        fr = [engine_mod.diff_fraction(a, b) for a, b in zip(screens, screens[1:], strict=False)]
        self.assertGreater(min(fr), engine_mod.SAME_FRACTION * 10)
        self.assertEqual(engine_mod.diff_fraction(screens[3], screens[3].copy()), 0.0)


def piece(value: str, x: float, y: float, w: float = 300, h: float = 20, role: str = "AXStaticText") -> dict:
    return {"role": role, "value": value, "position": [x, y], "size": [w, h]}


def link(text: str, x: float, y: float, w: float = 200, h: float = 20) -> dict:
    return {"text": text, "url": "", "rect_pt": [x, y, w, h]}


class TestPageText(EngineCase):
    """The reader's own text of each screen, recorded with it."""

    def test_the_text_recorded_has_every_line_of_the_page(self):
        """A line the page prints twice is recorded twice, one element listed twice once, and a line that is
        nothing but a link in its place, though the reader lists it only among the links."""
        pages = [
            (
                [
                    piece("2", 100, 110, 200, 30, "AXHeading"),
                    piece("The Lantern Test", 100, 110, 200, 30),
                    piece("How bright is the first lantern?", 100, 160),
                    piece("Not at all", 100, 190),
                    piece("Not at all", 101, 191, 298, 18),  # the element inside the last one
                    piece("How bright is the second lantern?", 100, 220),
                    piece("Not at all", 100, 250),
                    piece("See the orchard map for both.", 100, 310),
                ],
                [link("example.org/lanterns", 0, 180), link("orchard map", 60, 210, 80)],
            )
        ] * 3
        screens, _ = make_text_screens(3)
        self.screens = screens
        self.sim = SimBooks(screens, pages)
        self.book = Book.create(self.tmp / "text", "b", {"type": "sim", "title": "Sim"})
        self.limits = Limits()
        self.engine().run()
        for r in read_jsonl(self.book.captures_journal):
            self.assertEqual(
                r["page_text"],
                [
                    "The Lantern Test",
                    "How bright is the first lantern?",
                    "Not at all",
                    "How bright is the second lantern?",
                    "Not at all",
                    "example.org/lanterns",
                    "See the orchard map for both.",
                ],
            )

    def test_the_windows_own_text_is_left_out(self):
        texts = [piece("The Glass Orchard", 0, 0), piece("Page 4", 0, 700), piece("Lanterns burn low.", 0, 50)]
        got = visible_text(texts, [link("Page 4", 0, 700)], (0, 0), lambda v: v in ("The Glass Orchard", "Page 4"))
        self.assertEqual(got, ["Lanterns burn low."])

    def test_a_link_goes_in_its_own_column_and_after_the_last_line(self):
        texts = [piece("Left top.", 0, 0), piece("Left foot.", 0, 100), piece("Right top.", 400, 0)]
        got = visible_text(
            texts, [link("left.example", 0, 50), link("right.example", 400, 50)], (0, 0), lambda v: False
        )
        self.assertEqual(got, ["Left top.", "left.example", "Left foot.", "Right top.", "right.example"])
        self.assertEqual(visible_text([], [link("only.example", 0, 0)], (0, 0), lambda v: False), ["only.example"])

    def test_without_boxes_a_repeat_can_not_be_told_from_a_second_listing(self):
        texts = [{"value": "Not at all"}, {"value": "Very much"}, {"value": "Not at all"}]
        got = visible_text(texts, [link("example.org", 0, 0)], (0, 0), lambda v: False)
        self.assertEqual(got, ["Not at all", "Very much"])  # the links are still recorded beside the text


class TestMacReaderText(unittest.TestCase):
    def test_a_sentence_that_names_a_page_is_the_books_own(self):
        """Only a piece that is the page number is the window's; and a link's box is in the window's points."""
        from bookcap.capture import macos

        d = macos.MacReaderDriver.__new__(macos.MacReaderDriver)
        d._win = {"pid": 1, "title": "The Glass Orchard", "bounds": (500.0, 40.0, 800.0, 1000.0)}
        said = "The keeper marked page 4 of 9 in red before the frost came."
        ax = {
            "window_title": "The Glass Orchard",
            "texts": [
                piece("The Glass Orchard", 520, 50),
                piece(said, 520, 100),
                piece("Then he slept.", 520, 200),
                piece("Page 4", 520, 900),
                piece("4 of 9", 520, 920),
            ],
        }
        with mock.patch.object(macos.native, "ax_texts", return_value=ax):
            self.assertEqual(d.page_text([link("example.org", 20, 100)]), [said, "example.org", "Then he slept."])
            self.assertEqual(d.page_text(), [said, "Then he slept."])


if __name__ == "__main__":
    unittest.main()


class TestLocationVerify(EngineCase):
    """verify_mode="location": the reader's page number advancing by one is the adjacency proof,
    so each screen costs one key press; anything else falls back to the back-step proof."""

    def test_blank_pages_ending_a_chapter_mid_book(self):
        """Two blank pages that end a chapter: 'next' moves the page number, so the capture goes on
        (the end-of-book check never runs)."""
        self.make(Faults(), n=16, blanks={7, 8}, location="page")
        self.sim.report_total = False
        self.engine().run()
        self.assert_complete(list(range(8)) + [7] + list(range(9, 16)))

    def test_ignored_presses_on_mid_book_blanks_do_not_end_the_book(self):
        """The reader ignores every 'next' (first press and retries) on the last of four blank pages,
        with no page total to compare: before calling it the end, the engine presses 'next'
        again from the last page; it moves, so this pauses instead of ending the book early."""
        self.make(Faults(miss_next={10, 11, 12}), n=16, blanks={6, 7, 8, 9}, location="page")
        self.sim.report_total = False
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "false_end")
        self.assertNotEqual(self.book.m["capture"].get("status"), "ended")
        self.engine().run()
        self.assert_complete(list(range(6)) + [6] * 4 + list(range(10, 16)))

    def test_ignored_presses_on_a_printed_page_do_not_end_the_book(self):
        """The same streak of ignored presses on an ordinary page (an older gap, not only blanks)."""
        self.make(Faults(miss_next={6, 7, 8}), n=16, location="page")
        self.sim.report_total = False
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertEqual(cm.exception.code, "false_end")
        self.engine().run()  # resume: the rest of the book, no gaps
        self.assert_complete()

    def test_page_numbers_replace_backsteps(self):
        self.make(location="page")
        self.engine().run()
        self.assert_complete()
        recs = read_jsonl(self.book.captures_journal)
        self.assertEqual([r["verified"] for r in recs[1:]], ["location"] * (self.N - 1))
        self.assertLess(self.sim.presses, 2 * self.N)  # every-mode costs ~3 presses per screen

    def test_double_advance_is_caught_by_the_page_number(self):
        self.make(Faults(double_next={4}), location="page")
        self.engine().run()
        self.assert_complete()
        self.assertIn("multi_advance", self.kinds())

    def test_stale_page_number_falls_back_to_backstep(self):
        self.make(Faults(stale_location={5, 6}), location="page")
        self.engine().run()
        self.assert_complete()
        verified = [r["verified"] for r in read_jsonl(self.book.captures_journal)]
        self.assertIn("backstep", verified)

    def test_no_page_numbers_means_backstep_every_screen(self):
        self.make()
        self.engine().run()
        self.assert_complete()
        recs = read_jsonl(self.book.captures_journal)
        self.assertEqual({r["verified"] for r in recs[1:]}, {"backstep"})

    def test_fast_rewind_by_page_number(self):
        """Opened mid-book with page numbers: rewinds by pressing 'previous' (page - 1) times without
        waiting on each screen, then proves the start as usual."""
        self.make(location="page", start=9)
        self.engine().run()
        self.assert_complete()
        self.assertTrue(self.book.m["capture"]["start"]["verified"])
        self.assertEqual(self.book.m["capture"]["start"]["rewound"], 0)  # nothing left for the slow walk

    def test_blank_pages_need_no_backstep_with_page_numbers(self):
        """Blank pages whose page number advanced by one are accepted with no back-step."""
        self.make(Faults(), n=16, blanks={4, 5, 6}, location="page")
        self.engine().run()
        self.assert_complete([0, 1, 2, 3, 4, 4, 4] + list(range(7, 16)))  # identical blanks share a hash
        recs = read_jsonl(self.book.captures_journal)
        self.assertEqual({r["verified"] for r in recs[1:]}, {"location"})
        self.assertEqual(sum(("blank_page" in r["flags"]) or ("identical_to_previous" in r["flags"]) for r in recs), 3)

    def test_book_ending_in_blank_pages_ends_by_page_number(self):
        """A book whose last pages are all blank: at the end 'next' does nothing and
        'previous' shows an identical white page. The reader's page number proves 'previous' worked,
        so this is the end of the book, not a frozen reader."""
        self.make(Faults(), n=16, blanks={11, 12, 13, 14, 15}, location="page")
        self.engine().run()
        self.assert_complete(list(range(11)) + [11] * 5)
        self.assertTrue(self.book.m["capture"]["end"]["verified"])
        self.assertEqual(self.sim.location().current, 16)  # left on the last page

    def test_resume_on_trailing_blank_pages_ends_by_page_number(self):
        """Resumed: the capture stopped on the book's trailing blank pages. After the
        resume, 'next' does nothing and 'previous' shows an identical white page; the page number saved
        with the last screen proves 'previous' worked, so the book ends instead of pausing as frozen."""
        self.make(Faults(crash_at_press={14}), n=16, blanks={11, 12, 13, 14, 15}, location="page")
        with contextlib.suppress(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press = set()
        self.sim._transition = None
        self.engine().run()
        self.assert_complete(list(range(11)) + [11] * 5)
        self.assertTrue(self.book.m["capture"]["end"]["verified"])

    def test_resume_then_blank_pages_mid_book(self):
        """Resumed just before blank pages ending a chapter: the saved page number lets the identical
        blank screens be kept as pages, not treated as a stuck reader."""
        self.make(Faults(crash_at_press={6}), n=14, blanks={7, 8}, location="page")
        with contextlib.suppress(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press = set()
        self.sim._transition = None
        self.engine().run()
        self.assert_complete(list(range(7)) + [7, 7] + list(range(9, 14)))

    def test_resume_after_reopen_jumps_by_page_number(self):
        """A reopened book is far from where capture stopped: the page number takes it straight back."""
        self.make(Faults(crash_at_press={12}), location="page")
        with contextlib.suppress(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press = set()
        self.sim.idx = 2  # the reader reopened near the start
        self.sim._transition = None
        self.engine().run()
        self.assert_complete()
        events = [json.loads(ln) for ln in self.book.events_path.read_text().splitlines()]
        self.assertTrue(any(e.get("event") == "resume_jump" for e in events))


class FinishedCard(EngineCase):
    def test_finished_card_on_every_back_matter_screen(self):
        """The reader counts the book as finished before its last screen (publisher pages follow) and
        shows a "finished" card again after every turn. The card is closed before each screen is kept,
        and the end check's step back, which brings the card back, closes it before comparing, so the
        book ends proven instead of pausing."""
        self.make(Faults(finished_card_from=9))
        self.engine().run()
        self.assert_complete()
        events = [json.loads(ln) for ln in self.book.events_path.read_text().splitlines()]
        self.assertTrue(any(e.get("event") == "overlay_dismissed" and e.get("at") == "verify" for e in events))

    def test_finished_card_with_page_numbers(self):
        self.make(Faults(finished_card_from=9), location="page")
        self.engine().run()
        self.assert_complete()

    def test_resume_with_finished_card_showing(self):
        """A capture stopped in the back matter: reopened, the reader shows the "finished" card over the
        last screen. Resume closes it before matching, instead of pausing as 'not showing any captured
        screen'."""
        self.make(Faults(finished_card_from=9, crash_at_press={30}), location="page")
        with contextlib.suppress(SimCrash):
            self.engine().run()
        self.sim.faults.crash_at_press = set()
        self.sim._transition = None
        self.sim._card = True  # the card is up when the book reopens
        self.engine().run()
        self.assert_complete()

    def test_end_recheck_replays_past_the_finished_card(self):
        """An end re-check: the finished book reopens a screen before
        its end, and the turn onto the last screen brings back the "finished" card. The replay closes it
        before comparing, as every other verifying turn does, instead of pausing as 'diverged'."""
        self.make(Faults(finished_card_from=11), n=12, location="page")
        self.engine().run()
        self.assert_complete()
        self.sim.idx = 10  # reopened one screen before the last
        self.sim._transition = None
        self.sim._card = False
        self.engine().run()
        self.assert_complete()

    def test_end_recheck_on_a_redrawn_book(self):
        """An end re-check: reopened, Books draws
        every page with faint pixel drift, so no live screen strictly matches its saved copy. With the
        reader's page number agreeing, the re-render is accepted and the end is confirmed, nothing added."""
        self.make(n=12, location="page")
        self.engine().run()
        self.assert_complete()
        self.sim.faults.rerender_drift = 24
        for idx in (11, 10):  # reopened on the last screen, and one before it
            self.sim.idx = idx
            self.sim._transition = None
            self.engine().run()
            self.assert_complete()
        events = [json.loads(ln) for ln in self.book.events_path.read_text().splitlines()]
        self.assertTrue(any(e.get("event") == "rerender_matched" for e in events))

    def test_redrawn_screen_needs_the_same_page_number(self):
        """Faint drift alone never makes a match: without the reader's page number agreeing (here the
        reader reports none), a redrawn reopened book pauses for a person, as before."""
        self.make(n=12, location="page")
        self.engine().run()
        self.sim.faults.rerender_drift = 24
        self.sim.location_mode = None
        self.sim.idx = 10
        self.sim._transition = None
        with self.assertRaises(NeedsIntervention):
            self.engine().run()

    def test_rerender_match_rejects_real_differences(self):
        """The re-render test keeps distinct text screens apart, and a grey loading placeholder apart
        from a white page; it accepts the drift it is for."""
        screens, _ = make_text_screens(30, size=(900, 1200), lines=24)

        def fr(a):
            return engine_mod.Frame(Path("x"), a, imaging.stats(a), 0.0)

        for a, b in zip(screens, screens[1:], strict=False):
            self.assertFalse(engine_mod.rerendered(fr(a), fr(b)))
        caption = screens[4].copy()
        caption[1100:1110, 100:160] = 0  # a short caption line differs
        self.assertFalse(engine_mod.rerendered(fr(screens[4]), fr(caption)))
        white = np.full((1200, 900), 250, np.uint8)
        self.assertFalse(engine_mod.rerendered(fr(white), fr(np.full_like(white, 230))))
        pick = np.random.default_rng(3).random(screens[4].shape) < 0.01
        drift = np.clip(screens[4].astype(np.int16) + np.where(pick, 30, 0), 0, 255).astype(np.uint8)
        self.assertTrue(engine_mod.rerendered(fr(screens[4]), fr(drift)))

    def test_card_that_will_not_close_is_masked_in_the_margin(self):
        """Closing the card has no effect, but it sits in the bottom margin, blank on every kept screen
        before it: it is painted white and the capture completes with every screen in order."""
        self.make(Faults(finished_card_from=9, sticky_card=True), location="page")
        self.engine().run()
        self.assert_complete()
        events = [json.loads(ln) for ln in self.book.events_path.read_text().splitlines()]
        self.assertTrue(any(e.get("event") == "overlay_masked" for e in events))

    def test_card_that_will_not_close_over_text_pauses(self):
        """The same card over the body text: nothing with the card on it is kept, the capture pauses."""
        self.make(Faults(finished_card_from=9, sticky_card=True, card_over_text=True), location="page")
        with self.assertRaises(NeedsIntervention) as cm:
            self.engine().run()
        self.assertIn("pop-up stays", str(cm.exception))
        self.assertEqual(self.committed_indices(), list(range(9)))
