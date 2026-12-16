"""Reliable, resumable screen-by-screen capture.

Per screen the engine:

 1. checks the reader is running, frontmost, showing the expected window, at the
    baseline size, on an unlocked and awake display;
 2. issues exactly one navigation key event, addressed to the reader's process;
 3. polls the window until three consecutive frames are identical (adaptive
    settle, not a fixed delay), retrying a turn that did not register;
 4. proves adjacency with a back-step: one "previous" must show the last
    committed screen exactly and one "next" must return to the candidate. If
    "previous" shows something else, the turn skipped screens: the engine walks
    back to the last committed screen, then forward again, committing the
    skipped screens in order before the candidate;
 5. commits atomically: image renamed into place, sha256 recorded, one fsync'd
    journal line appended. Nothing is ever deleted: upstream deleted the last
    three captures whenever three looked alike.

End of book is declared only when "next" repeatedly changes nothing, "previous"
still works (so the app is responsive and focused), and "next" again returns to
the same last screen; a reader-supplied position, when available, must agree.
Anything else pauses the job with instructions. Restarting resumes from the
journal: committed files are re-hashed, and the reader's current screen is
matched against the captures to find the position (forward replay, or a short
backward search when the reader is ahead).
"""

from __future__ import annotations

import contextlib
import itertools
import logging
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from .. import imaging
from ..config import Limits
from ..manifest import Book
from ..util import (
    NeedsIntervention,
    Skip,
    append_jsonl,
    dir_size,
    free_disk_bytes,
    now_iso,
    read_jsonl,
    repair_jsonl_tail,
    rewrite_jsonl,
    sha256_file,
)
from .driver import Context, Location, ReaderDriver

logger = logging.getLogger(__name__)

# Screenshots of an unchanged window are bit-identical on macOS (lossless PNG,
# deterministic rendering), so "same screen" tolerates almost nothing: fewer than
# 0.002 % of pixels may differ by more than 2 grey levels (a caret, at most).
# Looser tolerances merged distinct pages that differ only in a caption
# (tests 10c) and accepted a grey loading placeholder for a white blank page
# (pilot, PDF page 206). Both are configurable in [limits] if a reader needs it.
SAME_FRACTION = 0.00002
PIXEL_DELTA = 2
# A screen saved in an earlier session can come back re-rendered: Books redraws the same page with a
# scattering of pixels a few grey levels off (measured 2026-12-01: up to 0.9 % of pixels, never more than
# 30 levels). Matching a live screen to a SAVED one therefore also accepts a re-render: no pixel more than
# RERENDER_DELTA levels off (any text or caption change moves pixels by far more; the closest pair of real
# neighbouring pages measured had 2e-5 of pixels beyond it), the same mean brightness (a grey loading
# placeholder is not a white page), AND the reader's page number equal to the one saved with that screen.
# Without a saved page number only the strict match applies. Same-session comparisons stay strict.
RERENDER_DELTA = 32
RERENDER_FRACTION = 0.000002
RERENDER_MEAN = 1.0
MAX_GAP = 8  # longest skip the engine will try to repair by walking back
RESUME_BACKSEARCH = 8


@dataclass
class Frame:
    path: Path
    arr: np.ndarray  # grayscale content region
    stats: imaging.ImageStats
    t: float


@dataclass
class Settle:
    kind: str  # changed | unchanged | unstable | invalid
    frame: Frame | None
    elapsed: float
    frames: int
    note: str = ""


def diff_fraction(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 1.0
    return float((np.abs(a.astype(np.int16) - b.astype(np.int16)) > PIXEL_DELTA).mean())


def same(a: Frame, b: Frame) -> bool:
    if a.stats.pixel_sha256 == b.stats.pixel_sha256:
        return True
    return diff_fraction(a.arr, b.arr) < SAME_FRACTION


def rerendered(a: Frame, b: Frame) -> bool:
    """The same screen drawn again: only faint pixel drift between `a` and `b` (see RERENDER_DELTA)."""
    if a.arr.shape != b.arr.shape:
        return False
    d = np.abs(a.arr.astype(np.int16) - b.arr.astype(np.int16))
    return (
        float((d > RERENDER_DELTA).mean()) < RERENDER_FRACTION
        and abs(float(a.arr.mean()) - float(b.arr.mean())) < RERENDER_MEAN
    )


_ASK = object()


class CaptureEngine:
    def __init__(
        self,
        book: Book,
        driver: ReaderDriver,
        limits: Limits,
        log: Callable[[str], None] | None = None,
        start_policy: str = "beginning",
    ):
        self.book = book
        self.d = driver
        self.L = limits
        self.clock = driver.clock
        self.log = log or (lambda s: None)
        self.start_policy = start_policy
        self.tmp = book.captures_dir / ".tmp"
        self.tmp.mkdir(parents=True, exist_ok=True)
        self._tmp_counter = itertools.count(1)
        self.records: list[dict] = []
        self._frames_cache: dict[int, Frame] = {}
        cap = book.m.setdefault("capture", {})
        cap.setdefault("presses", 0)
        cap.setdefault("verify_mode", limits.verify_mode)
        cap.setdefault("sessions", [])
        self.cap = cap
        self.t_start = self.clock.now()
        self._last_loc: Location | None = None
        global SAME_FRACTION, PIXEL_DELTA
        SAME_FRACTION, PIXEL_DELTA = limits.same_fraction, limits.same_pixel_delta

    # ------------------------------------------------------------------ io
    def _tmp_path(self) -> Path:
        return self.tmp / f"frame-{os.getpid()}-{next(self._tmp_counter):06d}.png"

    def grab(self) -> Frame:
        """One validated screenshot. Corrupt / partial files are retried."""
        last_err = ""
        for attempt in range(3):
            p = self._tmp_path()
            try:
                self.d.capture(p)
                arr = imaging.load_gray(p, self.d.content_crop)
                st = imaging.stats(arr)
                base = self.cap.get("baseline", {}).get("image_shape")
                if base and list(arr.shape) != list(base):
                    with contextlib.suppress(FileNotFoundError):
                        p.unlink()
                    if not getattr(self, "_restoring", False):
                        self._restoring = True
                        try:
                            self.check_context()  # restores the window size if it can
                        finally:
                            self._restoring = False
                        p = self._tmp_path()
                        self.d.capture(p)
                        arr = imaging.load_gray(p, self.d.content_crop)
                        st = imaging.stats(arr)
                    if list(arr.shape) != list(base):
                        raise NeedsIntervention(
                            f"capture size changed from {base} to {list(arr.shape)} (window resized or moved to another display)",
                            self._restore_size_instructions(),
                            code="geometry",
                        )
                return Frame(p, arr, st, self.clock.now())
            except imaging.ImageInvalid as e:
                last_err = str(e)
                self.book.suspect("corrupt_screenshot", "info", last_err, stage="acquire", attempt=attempt + 1)
                with contextlib.suppress(FileNotFoundError):
                    p.unlink()
                self.clock.sleep(0.3)
        raise NeedsIntervention(
            f"screenshots keep failing validation: {last_err}",
            "Check that the reader window is visible and that Screen Recording permission is granted.",
            code="capture_failed",
        )

    def _discard(self, f: Frame | None) -> None:
        if f is not None:
            with contextlib.suppress(FileNotFoundError):
                f.path.unlink()

    # ------------------------------------------------------------------ settle
    def settle(self, reference: Frame, timeout: float | None = None, initial_delay: float = 0.15) -> Settle:
        """Poll until the screen differs from `reference` and holds still for
        `settle_stable_frames` consecutive frames, or until the timeout."""
        timeout = timeout or self.L.settle_timeout_s
        t0 = self.clock.now()
        self.clock.sleep(initial_delay)
        prev: Frame | None = None
        stable = 0
        n = 0
        while True:
            f = self.grab()
            n += 1
            elapsed = self.clock.now() - t0
            if same(f, reference):
                stable = 0
                self._discard(prev)
                prev = f
                if elapsed >= timeout:
                    return Settle("unchanged", f, elapsed, n)
            else:
                if prev is not None and not same(prev, reference) and same(f, prev):
                    stable += 1
                else:
                    stable = 1
                self._discard(prev)
                prev = f
                needed = self.L.settle_stable_frames
                # A blank frame right after a page with content is usually a
                # loading placeholder: demand a longer stillness before trusting it.
                if f.stats.blank and not reference.stats.blank:
                    needed += 4
                if stable >= needed:
                    return Settle("changed", f, elapsed, n)
                if elapsed >= timeout:
                    return Settle("unstable", f, elapsed, n, "screen never held still")
            self.clock.sleep(self.L.settle_poll_s)

    def still(self) -> Frame:
        """A frame of the current screen once it holds still (no navigation)."""
        f = self.grab()
        for _ in range(int(self.L.settle_timeout_s / max(self.L.settle_poll_s, 0.05)) + 1):
            self.clock.sleep(self.L.settle_poll_s)
            g = self.grab()
            if same(f, g):
                self._discard(f)
                h = self.grab()
                if same(g, h):
                    self._discard(g)
                    return h
                self._discard(g)
                f = h
                continue
            self._discard(f)
            f = g
        raise NeedsIntervention(
            "the reader window never held still (animation, video or loading screen)",
            "Make sure a normal text page is showing, then resume.",
            code="unstable",
        )

    # ------------------------------------------------------------------ guards
    def check_context(self) -> Context:
        ctx = self.d.context()
        if ctx.screen_locked or ctx.display_asleep or not ctx.app_running:
            if ctx.screen_locked:
                raise NeedsIntervention(
                    "the screen is locked",
                    "Unlock the Mac. UI capture cannot run while locked; it is not bypassed.",
                    code="locked",
                )
            if ctx.display_asleep:
                raise NeedsIntervention(
                    "the display is asleep",
                    "Wake the display. `bookcap` keeps it awake with caffeinate while it runs.",
                    code="asleep",
                )
            raise NeedsIntervention(
                "the reader app is not running or its window closed", self._reopen_instructions(), code="app_gone"
            )
        if not ctx.capture_allowed:
            raise Skip("the reader window does not permit screen capture (protected content); not circumvented")
        if not ctx.frontmost:
            self.book.suspect("focus_lost", "info", "reader lost focus; re-activating once", stage="acquire")
            if not self.d.ensure_focus():
                raise NeedsIntervention(
                    "the reader app lost focus and could not be brought back",
                    "Click the reader window (and close any dialog), then resume.",
                    code="focus",
                )
            ctx = self.d.context()
            if not ctx.frontmost:
                raise NeedsIntervention(
                    "the reader app lost focus and could not be brought back",
                    "Click the reader window (and close any dialog), then resume.",
                    code="focus",
                )
        base = self.cap.get("baseline")
        if base:
            if ctx.bounds and base.get("bounds"):
                bw, bh = base["bounds"][2], base["bounds"][3]
                if abs(ctx.bounds[2] - bw) > 1 or abs(ctx.bounds[3] - bh) > 1:
                    restored = self.d.restore_bounds(tuple(base["bounds"]))
                    self.book.suspect(
                        "window_resized",
                        "warn",
                        f"window size changed to {ctx.bounds[2]:.0f}x{ctx.bounds[3]:.0f}; restore {'ok' if restored else 'failed'}",
                        stage="acquire",
                    )
                    if not restored:
                        raise NeedsIntervention(
                            "the reader window was resized (reflow changes pagination)",
                            self._restore_size_instructions(),
                            code="geometry",
                        )
                    self.clock.sleep(1.0)
                    ctx = self.d.context()
                elif abs(ctx.bounds[0] - base["bounds"][0]) > 1 or abs(ctx.bounds[1] - base["bounds"][1]) > 1:
                    self.book.event("window_moved", bounds=list(ctx.bounds))
            if base.get("displays") and ctx.displays != base["displays"]:
                self.book.suspect("display_changed", "warn", "display configuration changed", stage="acquire")
                base["displays"] = ctx.displays
            if base.get("window_title") and ctx.window_title and ctx.window_title != base["window_title"]:
                raise NeedsIntervention(
                    f"the reader window now shows '{ctx.window_title}', not '{base['window_title']}'",
                    "Re-open the book being captured, then resume.",
                    code="wrong_book",
                )
        return ctx

    def check_limits(self) -> None:
        n = len(self.records)
        if n >= self.L.max_screens_per_book:
            raise NeedsIntervention(
                f"screen limit reached ({n}); capture is NOT complete",
                "Raise limits.max_screens_per_book in config.toml if the book is really this long, then resume.",
                code="limit",
            )
        if (self.clock.now() - self.t_start) / 60 > self.L.max_capture_minutes:
            raise NeedsIntervention(
                "capture time limit reached; capture is NOT complete",
                "Resume to continue from the last committed screen.",
                code="limit",
            )
        if n % 25 == 0:
            if free_disk_bytes(self.book.root) < self.L.min_free_disk_gb * 1e9:
                raise NeedsIntervention(
                    "free disk space below the configured minimum", "Free disk space, then resume.", code="disk"
                )
            if dir_size(self.book.captures_dir) > self.L.max_book_cache_gb * 1e9:
                raise NeedsIntervention(
                    "this book's capture cache exceeded max_book_cache_gb",
                    "Raise the limit or free space, then resume.",
                    code="disk",
                )

    def press(self, direction: str) -> None:
        self.cap["presses"] = self.cap.get("presses", 0) + 1
        self.d.press(direction)

    def turn(self, direction: str, reference: Frame, attempts: int | None = None) -> Settle:
        """One page turn: press once, wait for the screen to settle. If nothing
        changed, wait once more without pressing (a late render must not become a
        double turn), re-check focus, and press again; bounded."""
        attempts = attempts or (self.L.nav_retries + 1)
        r = None
        for k in range(attempts):
            if k:
                self.check_context()
            self.press(direction)
            r = self.settle(reference)
            if r.kind == "unchanged":
                self._discard(r.frame)
                r = self.settle(reference, initial_delay=0)
            if r.kind != "unchanged":
                if r.kind == "unstable":
                    r = self._wait_unstable(reference, r)
                r = self._resolve_placeholder(r, reference)
                r.note = f"attempts={k + 1}"
                if k:
                    self.book.suspect(
                        "turn_retried",
                        "info",
                        f"a '{direction}' press had to be repeated {k} time(s)",
                        stage="acquire",
                        seq=len(self.records),
                    )
                return r
            if k < attempts - 1:
                self._discard(r.frame)
        return r

    def _resolve_placeholder(self, r: Settle, reference: Frame) -> Settle:
        """A blank screen right after a page with content is usually a loading
        placeholder: wait once more for it to be replaced. A blank that stays is
        a real blank page."""
        if r.kind == "changed" and r.frame.stats.blank and not reference.stats.blank:
            r2 = self.settle(r.frame, initial_delay=0)
            if r2.kind == "changed":
                self._discard(r.frame)
                return r2
            self._discard(r2.frame)
        return r

    def _mask_stuck_card(self) -> bool:
        """A reader card that won't close (Books' "You finished this book!" card can ignore its own Close
        button) may be painted white when it sits in the page's bottom margin and that area was blank on
        every recent kept screen, so nothing of the book can be under it. True when the card is (now)
        masked; False leaves the capture to pause."""
        box_of = getattr(self.d, "overlay_box", None)
        set_mask = getattr(self.d, "set_mask", None)
        box = box_of() if box_of else None
        if not (box and set_mask):
            return False
        mask = getattr(self.d, "mask", None)
        if mask and mask[0] <= box[0] and mask[1] <= box[1] and mask[2] >= box[2] and mask[3] >= box[3]:
            return True
        x0, y0, x1, y1 = box
        if y0 < 0.85 or not self.records:
            return False
        from PIL import Image

        for seq in range(max(1, len(self.records) - 19), len(self.records) + 1):
            with Image.open(self.frame_of(seq).path) as im:
                g = np.asarray(im.convert("L"))
            h, w = g.shape
            region = g[int(y0 * h) : int(y1 * h), int(x0 * w) : int(x1 * w)]
            if region.size == 0 or (region < 200).mean() > 0.002:
                return False
        set_mask(box)
        self.book.event("overlay_masked", seq=len(self.records), box=[round(v, 4) for v in box])
        self.book.suspect(
            "overlay_masked",
            "warn",
            "a reader card that would not close was painted white in the bottom margin "
            f"from screen {len(self.records) + 1} on (the area was blank on the screens before it)",
            stage="acquire",
            seq=len(self.records),
        )
        return True

    def _past_overlay(self, r: Settle, expected: Frame) -> Settle:
        """A verification turn that doesn't show the expected screen may only have a reader pop-up on it
        (Books' "You finished this book!" card comes back on every screen after the point Books counts as
        the end): close it and look again. Only on a mismatch, so normal turns cost nothing extra."""
        if r.kind != "changed" or same(r.frame, expected):
            return r
        dismiss = getattr(self.d, "dismiss_overlays", None)
        if not (dismiss and dismiss()):
            return r
        self.book.event("overlay_dismissed", seq=len(self.records), at="verify")
        self._discard(r.frame)
        return replace(r, frame=self.still())

    def return_to(self, target: Frame, current: Frame, direction: str, placeholder_ok: bool = False):
        """Navigate one step in `direction` and require `target`. Corrects one
        overshoot. Returns None, or the real screen when `target` was a blank
        loading placeholder (placeholder_ok)."""
        r = self.turn(direction, current)
        if r.kind == "unchanged":
            self._discard(r.frame)
            raise NeedsIntervention(
                f"the '{direction}' key stopped working during verification",
                "Click the reader window and close any dialog, then resume.",
                code="nav",
            )
        r = self._past_overlay(r, target)
        if same(r.frame, target):
            self._discard(r.frame)
            return None
        if placeholder_ok and target.stats.blank and not r.frame.stats.blank:
            return r.frame
        opp = "prev" if direction == "next" else "next"
        r2 = self.turn(opp, r.frame)
        self._discard(r.frame)
        if r2.kind == "changed" and same(r2.frame, target):
            self._discard(r2.frame)
            self.book.suspect(
                "overshoot_corrected",
                "info",
                "a verification turn went one screen too far and was corrected",
                stage="acquire",
                seq=len(self.records),
            )
            return None
        self._discard(r2.frame)
        raise NeedsIntervention(
            "navigation is not reversible here (unexpected jump during verification)",
            self._position_instructions(),
            code="unexpected_navigation",
        )

    # ------------------------------------------------------------------ commit
    def _links(self) -> list[dict] | None:
        """Links on the screen the reader is showing now (None when the driver can't tell)."""
        fn = getattr(self.d, "links", None)
        if not fn:
            return None
        try:
            return fn()
        except Exception:
            logger.debug("driver probe failed", exc_info=True)
            return None

    def commit(
        self,
        f: Frame,
        verified: str,
        settle: Settle | None = None,
        flags: list[str] | None = None,
        location: Location | None = None,
        links: list[dict] | None = None,
    ) -> dict:
        seq = len(self.records) + 1
        name = f"screen_{seq:06d}.png"
        dst = self.book.captures_dir / name
        if dst.exists():
            self._quarantine(dst)
        os.replace(f.path, dst)
        rec = {
            "seq": seq,
            "file": name,
            "sha256": sha256_file(dst),
            "pixel_sha256": f.stats.pixel_sha256,
            "shape": list(f.arr.shape),
            "blank": bool(f.stats.blank),
            "ink": round(f.stats.ink_fraction, 5),
            "t": now_iso(),
            "verified": verified,
            "settle_s": round(settle.elapsed, 3) if settle else None,
            "flags": flags or [],
            "location": vars(location) if location else None,
        }
        if links:
            rec["links"] = links
        if links is not None or verified in ("start", "location", "backstep"):
            pfn = getattr(self.d, "print_label", None)
            if pfn:
                try:
                    lab = pfn()
                except Exception:
                    logger.debug("could not read the reader's page label", exc_info=True)
                    lab = None
                rec["print_label"] = lab
                rec["label_kind"] = "print" if getattr(self.d, "print_map", False) else "reader"
            fn = getattr(self.d, "page_text", None)
            if fn:
                try:
                    txt = fn()
                except Exception:
                    logger.debug("could not read the reader's page text", exc_info=True)
                    txt = None
                if txt:
                    rec["page_text"] = txt
        append_jsonl(self.book.captures_journal, rec)
        self.records.append(rec)
        f.path = dst
        self._frames_cache = {k: v for k, v in self._frames_cache.items() if k >= seq - 3}
        self._frames_cache[seq] = f
        if seq % 10 == 0:
            self._checkpoint()
        self.log(f"  committed {name} [{verified}]" + (f" {flags}" if flags else ""))
        return rec

    def _checkpoint(self) -> None:
        self.cap["count"] = len(self.records)
        self.cap["last_committed"] = self.records[-1]["file"] if self.records else None
        self.book.save()

    def _quarantine(self, p: Path) -> None:
        q = self.book.captures_dir / ".orphans"
        q.mkdir(exist_ok=True)
        shutil.move(str(p), str(q / f"{p.stem}-{int(self.clock.now() * 1000)}{p.suffix}"))

    def _matches_saved(self, live: Frame, seq: int, loc=_ASK) -> bool:
        """Is `live` the saved screen `seq`? Strict match, or a re-render of it on the same reader page
        number (see RERENDER_DELTA). A re-render is adopted as that screen's reference for the rest of
        this session (its saved file is untouched), so later strict comparisons see today's rendering."""
        saved = self.frame_of(seq)
        if same(live, saved):
            return True
        want = (self.records[seq - 1].get("location") or {}) if seq <= len(self.records) else {}
        if want.get("current") is None or not rerendered(live, saved):
            return False
        loc = self.d.location() if loc is _ASK else loc
        if not loc or loc.kind != want.get("kind") or loc.current != want["current"]:
            return False
        self._frames_cache[seq] = Frame(saved.path, live.arr.copy(), live.stats, live.t)
        self.book.event("rerender_matched", seq=seq, page=loc.current)
        return True

    def frame_of(self, seq: int) -> Frame:
        if seq in self._frames_cache:
            return self._frames_cache[seq]
        rec = self.records[seq - 1]
        p = self.book.captures_dir / rec["file"]
        arr = imaging.load_gray(p, self.d.content_crop)
        f = Frame(p, arr, imaging.stats(arr), 0.0)
        self._frames_cache[seq] = f
        return f

    # ------------------------------------------------------------------ journal / resume
    def load_journal(self) -> None:
        fix = repair_jsonl_tail(self.book.captures_journal)
        if fix and fix["action"] == "quarantined":
            self.book.suspect(
                "journal_torn_tail",
                "warn",
                f"an interrupted journal write ({fix['bytes']} bytes) was moved to "
                f"{Path(fix['to']).name}; resuming from the last complete record",
                stage="acquire",
            )
        recs = read_jsonl(self.book.captures_journal)
        valid: list[dict] = []
        for r in recs:
            p = self.book.captures_dir / r["file"]
            if not p.exists() or sha256_file(p) != r["sha256"]:
                self.book.suspect(
                    "journal_truncated",
                    "warn",
                    f"{r['file']} missing or altered; resuming from the record before it",
                    stage="acquire",
                    seq=r["seq"],
                )
                break
            valid.append(r)
        if len(valid) < len(recs):
            rewrite_jsonl(self.book.captures_journal, valid)
        keep = {r["file"] for r in valid}
        for p in sorted(self.book.captures_dir.glob("screen_*.png")):
            if p.name not in keep:
                self._quarantine(p)
        for p in self.tmp.glob("*.png"):
            p.unlink()
        self.records = valid

    def _saved_location(self) -> Location | None:
        """The page number saved with the last committed screen, once the resume has proved the reader
        is back on it. Without it the checks that rely on page numbers (identical blank pages mid-book,
        a book that ends in blank pages) would see a frozen reader."""
        saved = (self.records[-1].get("location") or {}) if self.records else {}
        if saved.get("current") is None or not saved.get("kind"):
            return None
        return Location(saved["current"], saved.get("total"), saved["kind"], raw=saved.get("raw", ""))

    def _jump_to_last_page(self) -> None:
        """A reopened book can be anywhere: with page numbers, press straight to the last committed
        page (no waiting per screen), then clear the reader's "back to page N" badge with one turn
        forward and back. The usual check below then proves the position."""
        want = (self.records[-1].get("location") or {}).get("current")
        loc = self.d.location()
        if not want or not loc or loc.kind != "page" or loc.current == want:
            return
        for _ in range(3):
            diff = want - loc.current
            if not diff:
                break
            for _ in range(abs(diff)):
                self.press("next" if diff > 0 else "prev")
                self.clock.sleep(self.L.fast_rewind_gap_s)
            self.clock.sleep(1.0)
            loc = self.d.location()
            if not loc:
                return
        self.press("next")
        self.clock.sleep(1.0)
        self.press("prev")
        self.clock.sleep(1.2)
        self.book.event("resume_jump", to_page=want, reached=loc.current if loc else None)

    def locate(self) -> None:
        """Bring the reader to the last committed screen (or prove it is there)."""
        self._jump_to_last_page()
        last = self.frame_of(len(self.records))
        dismiss = getattr(self.d, "dismiss_overlays", None)
        if dismiss and dismiss():
            self.book.event("overlay_dismissed", seq=len(self.records), at="resume")
        cur = self.still()
        if self._matches_saved(cur, len(self.records)):
            self._discard(cur)
            self.book.event("resume_position", how="at_last_committed", seq=len(self.records))
            return
        # Behind: the current screen is an earlier committed one -> replay forward, re-verifying.
        cur_loc = self.d.location()
        for seq in range(len(self.records) - 1, 0, -1):
            if self._matches_saved(cur, seq, cur_loc):
                self._discard(cur)
                self.book.event("resume_position", how="replay_forward", from_seq=seq, to_seq=len(self.records))
                ref = self.frame_of(seq)
                for nxt in range(seq + 1, len(self.records) + 1):
                    self.check_context()
                    r = self.turn("next", ref)
                    if r.kind == "changed" and not self._matches_saved(r.frame, nxt):
                        r = self._past_overlay(r, self.frame_of(nxt))
                    if r.kind != "changed" or not self._matches_saved(r.frame, nxt):
                        self._discard(r.frame)
                        raise NeedsIntervention(
                            f"replay to the last committed screen diverged at screen {nxt}",
                            self._position_instructions(),
                            code="position",
                        )
                    self._discard(r.frame)
                    ref = self.frame_of(nxt)
                return
        # Ahead: walk back looking for the last committed screen; screens passed
        # on the way are uncommitted and get committed in order afterwards.
        stack = [cur]
        for _ in range(RESUME_BACKSEARCH):
            self.check_context()
            r = self.turn("prev", stack[-1])
            if r.kind != "changed":
                self._discard(r.frame)
                break
            if not self._matches_saved(r.frame, len(self.records)):
                r = self._past_overlay(r, last)
            if self._matches_saved(r.frame, len(self.records)):
                last = self.frame_of(len(self.records))
                self._discard(r.frame)
                self.book.event("resume_position", how="was_ahead", ahead_by=len(stack))
                ref = last
                for f in reversed(stack):
                    r2 = self.turn("next", ref)
                    if r2.kind != "changed" or not same(r2.frame, f):
                        self._discard(r2.frame)
                        raise NeedsIntervention(
                            "could not re-walk the uncommitted screens after resume",
                            self._position_instructions(),
                            code="position",
                        )
                    self._discard(f)
                    self.commit(r2.frame, "backstep-resume", r2, flags=["committed_after_resume"])
                    ref = r2.frame
                return
            stack.append(r.frame)
        for f in stack:
            self._discard(f)
        raise NeedsIntervention(
            "the reader is not showing any captured screen and the last one was not found nearby",
            self._position_instructions(),
            code="position",
        )

    # ------------------------------------------------------------------ main
    def run(self) -> dict:
        self.book.event("capture_session_start", committed=len(self.records))
        self.cap["sessions"].append({"started": now_iso()})
        self.load_journal()
        ctx = self.check_context()
        if not self.records:
            self._start(ctx)
        else:
            self.log(f"resuming after {len(self.records)} committed screens")
            self.locate()
            self._last_loc = self._saved_location()
        while True:
            outcome = self.step()
            if outcome is not None:
                self._checkpoint()
                self.cap["sessions"][-1]["ended"] = now_iso()
                self.book.save()
                return outcome

    def _start(self, ctx: Context) -> None:
        first = self.still()
        self._check_blocked(first)
        self.cap["baseline"] = {
            "bounds": list(ctx.bounds) if ctx.bounds else None,
            "displays": ctx.displays,
            "window_title": ctx.window_title,
            "image_shape": list(first.arr.shape),
        }
        self.book.save()
        # Fast rewind: with the reader's own page number, press "previous" (page - 1) times without
        # waiting for each screen (nothing is captured on the way back), until it reads page 1.
        # The proof below is unchanged: one more "previous" must change nothing.
        loc = self.d.location()
        if self.start_policy == "beginning" and loc and loc.kind == "page" and loc.current > 1:
            fast = 0
            for _ in range(3):
                n = loc.current - 1
                for _ in range(n):
                    self.press("prev")
                    self.clock.sleep(self.L.fast_rewind_gap_s)
                fast += n
                self.clock.sleep(1.0)
                loc = self.d.location()
                if not loc or loc.current <= 1:
                    break
            if fast:
                # After a multi-page jump Apple Books shows a "back to page N" badge in the footer of
                # the page it lands on; one ordinary turn forward and back clears it.
                self.press("next")
                self.clock.sleep(1.0)
                self.press("prev")
                self.clock.sleep(1.2)
                self.book.event("fast_rewind", presses=fast, reached=loc.current if loc else None)
                self.log(f"fast rewind: {fast} presses to page {loc.current if loc else '?'}")
                self._discard(first)
                first = self.still()
                self._check_blocked(first)
                self.cap["baseline"]["image_shape"] = list(first.arr.shape)
                self.book.save()
        # Prove we are at the first screen: "previous" must change nothing.
        self.press("prev")
        r = self.settle(first)
        rewound = 0
        while r.kind == "changed":
            if self.start_policy != "beginning":
                self._discard(r.frame)
                raise NeedsIntervention(
                    "the book is not open at its first screen",
                    "Open the book at its first page (cover), or re-run with --start current.",
                    code="start",
                )
            rewound += 1
            if rewound > self.L.max_screens_per_book:
                raise NeedsIntervention(
                    "could not reach the beginning of the book", "Open the first page manually.", code="start"
                )
            self._discard(first)
            first = r.frame
            self.press("prev")
            r = self.settle(first)
        self._discard(r.frame)
        if rewound:
            self.book.event("rewound_to_start", presses=rewound)
            self.log(f"rewound {rewound} screens to the beginning")
        self.cap["start"] = {"verified": True, "rewound": rewound, "evidence": "previous-key changed nothing"}
        self._last_loc = self.d.location()
        self.commit(first, "start", location=self._last_loc, links=self._links())

    def _check_blocked(self, f: Frame) -> None:
        if f.stats.black:
            raise Skip(
                "the reader window captures as black: protected rendering or missing Screen Recording "
                "permission; capture is not circumvented"
            )

    def step(self) -> dict | None:
        self.check_limits()
        self.check_context()
        last = self.frame_of(len(self.records))
        self.press("next")
        r = self.settle(last)
        if r.kind == "unchanged":
            # A reader-reported position that advanced by exactly one page means the
            # next page really looks identical (blank or repeated page): keep it.
            loc = self.d.location()
            if loc and self._last_loc and loc.kind == self._last_loc.kind and loc.current == self._last_loc.current + 1:
                self.commit(r.frame, "location", r, ["identical_to_previous"], location=loc)
                self._last_loc = loc
                return None
            self._discard(r.frame)
            r = self.settle(last, initial_delay=0)  # late render, not a missed press
            forced = r.kind != "unchanged"
            attempts = 1
            if r.kind == "unchanged":
                self._discard(r.frame)
                r = self.turn("next", last, attempts=self.L.nav_retries)
                attempts += int((r.note or "attempts=0").split("=")[1]) if r.kind != "unchanged" else self.L.nav_retries
                forced = True
            if r.kind == "unchanged":
                self._discard(r.frame)
                return self.end_probe(attempts)
        else:
            forced, attempts = False, 1
            if r.kind == "unstable":
                r = self._wait_unstable(last, r)
            r = self._resolve_placeholder(r, last)
        cand = r.frame
        dismiss = getattr(self.d, "dismiss_overlays", None)
        if dismiss and dismiss():
            # a reader pop-up was up (Books' "Keep reading" card or a store window): take the screen again
            self._discard(cand)
            cand = self.still()
            self.book.event("overlay_dismissed", seq=len(self.records) + 1)
            if dismiss() and not self._mask_stuck_card():
                # still (or again) up after closing it: never keep a screen with a pop-up on it
                self._discard(cand)
                raise NeedsIntervention(
                    "a reader pop-up stays on the page after it is closed",
                    "Close the card or window over the book page by hand, then resume.",
                    code="overlay",
                )
            if getattr(self.d, "mask", None):
                self._discard(cand)
                cand = self.still()
        self._check_blocked(cand)
        flags: list[str] = []
        if attempts > 1 or forced:
            flags.append(f"turn_retried_{max(1, attempts - 1)}")
            self.book.suspect(
                "unchanged_then_advanced",
                "info",
                f"the turn after screen {len(self.records)} needed more than one try: a dropped key press, "
                "a slow render, or an identical repeated screen (no distinct content can be lost either way)",
                stage="acquire",
                seq=len(self.records),
            )
        loc = self.d.location()
        suspicious = self._location_suspicious(loc)
        if suspicious:
            flags.append(suspicious)
        n = len(self.records)
        mode = self.cap.get("verify_mode", "every")
        # "location": the reader's own page number advancing by exactly one is the adjacency proof;
        # a missing, repeated, skipped or backwards number falls back to the back-step proof.
        located = bool(
            loc
            and self._last_loc
            and loc.kind == self._last_loc.kind == "page"
            and loc.current == self._last_loc.current + 1
        )
        if cand.stats.blank and located and mode == "location" and not forced and not suspicious:
            # The page number proves the turn: a blank screen here is a blank page. (Validation lists
            # every page accepted this way, so a mistaken one shows up in review.)
            self.commit(cand, "location", r, flags + ["blank_page"], location=loc, links=self._links())
            self._last_loc = loc
            return None
        verify = (
            forced
            or suspicious
            or mode == "every"
            or cand.stats.blank
            or (mode == "location" and not located)
            or (mode == "sample" and n % max(1, self.L.verify_sample_every) == 0)
        )
        if verify:
            for _ in range(3):
                res = self.backstep(cand, last)
                if isinstance(res, Frame):  # cand was a loading placeholder; res is the real screen
                    self.book.suspect(
                        "loading_placeholder",
                        "info",
                        "a blank placeholder was replaced by the real screen",
                        stage="acquire",
                        seq=len(self.records),
                    )
                    self._discard(cand)
                    cand = res
                    continue
                break
            else:
                raise NeedsIntervention(
                    "the screen after a page turn kept changing during verification",
                    "Check the reader window, then resume.",
                    code="unstable",
                )
            for f in res:
                self.commit(f, "backstep-recovered", flags=["skipped_screen_recovered"])
            if res:
                self.book.suspect(
                    "multi_advance",
                    "warn",
                    f"one turn advanced {len(res) + 1} screens; {len(res)} skipped screen(s) recovered",
                    stage="acquire",
                    seq=len(self.records),
                )
            loc = self.d.location() or loc
            self.commit(cand, "backstep", r, flags, location=loc, links=self._links())
        else:
            how = "location" if (loc and self._last_loc and loc.current == self._last_loc.current + 1) else "none"
            self.commit(cand, how, r, flags, location=loc, links=self._links())
        if loc:
            self._last_loc = loc
        return None

    def _wait_unstable(self, last: Frame, r: Settle) -> Settle:
        for _ in range(3):
            self._discard(r.frame)
            r = self.settle(last, timeout=self.L.settle_timeout_s * 2, initial_delay=0)
            if r.kind == "changed":
                self.book.suspect(
                    "delayed_render", "info", "screen took long to settle", stage="acquire", seq=len(self.records)
                )
                return r
        self._discard(r.frame)
        raise NeedsIntervention(
            "the screen after a page turn never held still (loading, animation or overlay)",
            "Check the reader window for a dialog or loading indicator, then resume.",
            code="unstable",
        )

    def _location_suspicious(self, loc: Location | None) -> str | None:
        prev = self._last_loc
        if not loc or not prev or loc.kind != prev.kind:
            return None
        if loc.current < prev.current:
            return "location_went_backwards"
        if loc.kind == "page" and loc.current > prev.current + 1:
            return "location_jumped"
        return None

    def backstep(self, cand: Frame, last: Frame):
        """Prove `cand` directly follows `last`. Returns the frames of skipped
        screens (reading order) if the turn advanced more than one screen, or a
        Frame if `cand` turned out to be a loading placeholder. Leaves the reader
        showing `cand`."""
        self.check_context()
        r = self.turn("prev", cand)
        if r.kind == "unchanged":
            self._discard(r.frame)
            raise NeedsIntervention(
                "the 'previous page' key stopped working, so page turns cannot be verified",
                "Click the reader window and close any dialog, then resume.",
                code="nav",
            )
        r = self._past_overlay(r, last)
        y = r.frame
        if same(y, last):
            self._discard(y)
            rep = self.return_to(cand, last, "next", placeholder_ok=True)
            return rep if rep is not None else []
        if cand.stats.blank and not y.stats.blank and not last.stats.blank:
            # 'prev' from a placeholder may land somewhere odd; go forward and look again.
            rep = self.return_to(cand, y, "next", placeholder_ok=True)
            if rep is not None:
                return rep
        # Skipped screens: walk back to `last`.
        stack = [y]
        for _ in range(MAX_GAP):
            self.check_context()
            r = self.turn("prev", stack[-1])
            if r.kind != "changed":
                self._discard(r.frame)
                break
            if same(r.frame, last):
                self._discard(r.frame)
                out: list[Frame] = []
                ref = last
                for f in reversed(stack):
                    r2 = self.turn("next", ref)
                    if r2.kind != "changed" or not same(r2.frame, f):
                        self._discard(r2.frame)
                        raise NeedsIntervention(
                            "could not re-walk skipped screens consistently",
                            self._position_instructions(),
                            code="unexpected_navigation",
                        )
                    self._discard(f)
                    out.append(r2.frame)
                    ref = r2.frame
                self.return_to(cand, ref, "next")
                return out
            stack.append(r.frame)
        for f in stack:
            self._discard(f)
        raise NeedsIntervention(
            f"after a page turn, the previous committed screen ({self.records[-1]['file']}) is not within {MAX_GAP} "
            "screens behind: the reader jumped (link, search, chapter menu or restart)",
            self._position_instructions(),
            code="unexpected_navigation",
        )

    def end_probe(self, attempts: int) -> dict:
        """'next' changed nothing after retries. Decide: end of book, or a stuck app."""
        dismiss = getattr(self.d, "dismiss_overlays", None)
        if dismiss and dismiss():
            self.book.event("overlay_dismissed", seq=len(self.records), at="end")
        last = self.frame_of(len(self.records))
        self.check_context()
        r = self.turn("prev", last)
        if r.kind == "unchanged":
            self._discard(r.frame)
            ended = self._end_on_identical_pages(last, attempts)
            if ended:
                return ended
            if len(self.records) == 1:
                raise NeedsIntervention(
                    "on the first screen the reader ignores both 'next' and 'previous'",
                    "Click the reader window so it has keyboard focus (and check the book has more than one "
                    "page), then resume.",
                    code="frozen",
                )
            raise NeedsIntervention(
                "the reader ignores both 'next' and 'previous': frozen app, modal dialog or lost key focus",
                "Bring the reader forward, close any dialog, make sure the book page is showing, then resume.",
                code="frozen",
            )
        if len(self.records) >= 2 and not self._matches_saved(r.frame, len(self.records) - 1):
            r = self._past_overlay(r, self.frame_of(len(self.records) - 1))
        back = r.frame
        if len(self.records) >= 2 and not self._matches_saved(back, len(self.records) - 1):
            self._discard(back)
            raise NeedsIntervention(
                "'previous' from the last screen did not show the screen before it",
                self._position_instructions(),
                code="unexpected_navigation",
            )
        self.return_to(last, back, "next")
        self._discard(back)
        self._confirm_end(last)
        loc = self.d.location() or self._last_loc
        evidence = {
            "next_noop_presses": attempts,
            "previous_works": True,
            "returned_to_last": True,
            "location": vars(loc) if loc else None,
        }
        if loc and loc.total and loc.current < loc.total:
            raise NeedsIntervention(
                f"'next' does nothing but the reader reports position {loc.current} of {loc.total}",
                "The reader may be showing a menu or the end of a sample. Check the window, then resume.",
                code="false_end",
            )
        return self._end(evidence)

    END_CONFIRM_PRESSES = 2
    END_CONFIRM_WAIT_S = 3.0

    def _confirm_end(self, last: Frame) -> None:
        """Back on the last screen, press 'next' again after a pause before calling it the end: a reader
        that ignored a streak of presses (lag, a lost key) moves now, and ending would drop the rest of
        the book. A move pauses the capture instead (resume continues from the last saved screen)."""
        before = self.d.location()
        for _ in range(self.END_CONFIRM_PRESSES):
            self.clock.sleep(self.END_CONFIRM_WAIT_S)
            self.check_context()
            self.press("next")
            r = self.settle(last)
            self._discard(r.frame)
            now = self.d.location()
            moved = before and now and (now.kind, now.current) != (before.kind, before.current)
            if r.kind != "unchanged" or moved:
                raise NeedsIntervention(
                    "'next' worked again after the end-of-book check: the reader had ignored the earlier presses",
                    "Nothing is lost. Resume; the capture continues from the last saved screen.",
                    code="false_end",
                )

    def _end_on_identical_pages(self, last: Frame, attempts: int) -> dict | None:
        """'previous' changed no pixels, but the reader's page number went back: the pages before the
        last look identical (a book that ends in blank pages). Return to the last page by page number
        and end there. None when the page number gives no such proof (a frozen reader)."""
        before, loc = self._last_loc, self.d.location()
        if not (
            before
            and loc
            and loc.kind == before.kind
            and loc.current < before.current
            and before.current - loc.current <= self.L.nav_retries + 1
        ):
            return None
        for _ in range(before.current - loc.current):
            self.press("next")
            r = self.settle(last)
            self._discard(r.frame)
            if r.kind != "unchanged":
                raise NeedsIntervention(
                    "returning to the last screen showed a different page",
                    self._position_instructions(),
                    code="unexpected_navigation",
                )
        back = self.d.location()
        if not back or back.current != before.current:
            raise NeedsIntervention(
                "could not return to the last page after checking 'previous'",
                self._position_instructions(),
                code="unexpected_navigation",
            )
        self._confirm_end(last)
        if back.total and back.current < back.total:
            raise NeedsIntervention(
                f"'next' does nothing but the reader reports position {back.current} of {back.total}",
                "The reader may be showing a menu or the end of a sample. Check the window, then resume.",
                code="false_end",
            )
        return self._end(
            {
                "next_noop_presses": attempts,
                "previous_works": True,
                "returned_to_last": True,
                "proof": "reader page number (the pages before the last look identical)",
                "location": vars(back),
            }
        )

    def _end(self, evidence: dict) -> dict:
        self.cap["end"] = {"verified": True, "at": now_iso(), **evidence}
        self.cap["status"] = "ended"
        self.book.event("end_of_book", screens=len(self.records), **evidence)
        self.log(f"end of book after {len(self.records)} screens")
        return {"screens": len(self.records), "end": self.cap["end"]}

    # ------------------------------------------------------------------ instructions
    def _position_instructions(self) -> str:
        last = self.records[-1]["file"] if self.records else "(none)"
        target = self.book.root / "RECOVERY_TARGET.png"
        if self.records:
            with contextlib.suppress(Exception):
                shutil.copyfile(self.book.captures_dir / last, target)
        return (
            f"Open the book in the reader at the screen shown in `{target}` (the last committed capture, {last}). "
            "Any nearby screen also works: on resume the engine searches back and forth for it. "
            "Do not resize the window."
        )

    def _restore_size_instructions(self) -> str:
        b = (self.cap.get("baseline") or {}).get("bounds")
        size = f"{b[2]:.0f}x{b[3]:.0f} points" if b else "its original size"
        return (
            f"Restore the reader window to {size} (pagination depends on it), keep it on the same display, then resume."
        )

    def _reopen_instructions(self) -> str:
        return (
            "Re-open the reader and the same book, keep the window at its original size, "
            "and navigate to (or near) the last captured screen. " + self._position_instructions()
        )
