"""Deterministic reader-app simulator with fault injection.

Models what the capture engine cannot control in a real reader: key presses
that are dropped or registered twice, slow renders, page-turn animations,
loading placeholders, focus loss, window resizing, unexpected jumps, frozen
apps, crashes, corrupted screenshots and protected (black) windows. Time is
virtual, so a test of an eight-second settle timeout takes milliseconds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .driver import Clock, Context, Location, Preflight
from .pagetext import visible_text


class VirtualClock(Clock):
    def __init__(self) -> None:
        self.t = 1000.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        if s > 0:
            self.t += s


class SimCrash(BaseException):
    """Simulates the capture process dying (terminal closed, kill -9, power loss).
    A BaseException, like KeyboardInterrupt, so no handler can turn it into a clean state."""


@dataclass
class Faults:
    # miss/double/triple/late/delay/jump are keyed by the count of "next" presses;
    # focus/quit/lock/resize/crash/freeze by the count of all presses.
    miss_next: set[int] = field(default_factory=set)  # "next" presses that are dropped
    double_next: set[int] = field(default_factory=set)  # press numbers whose "next" advances 2
    triple_next: set[int] = field(default_factory=set)
    late_register: set[int] = field(default_factory=set)  # dropped now, applied with the following poll window
    delay: dict[int, float] = field(default_factory=dict)  # press -> seconds before the new screen appears
    blank_while_loading: bool = False  # show a white placeholder during the delay
    spinner_while_loading: bool = False  # animated loading indicator during the delay
    animation_s: float = 0.0  # cross-fade duration of every turn
    focus_loss: dict[int, bool] = field(default_factory=dict)  # press -> recoverable?
    resize_at: set[int] = field(default_factory=set)
    restore_allowed: bool = True
    jump: dict[int, int] = field(default_factory=dict)  # press -> screen index to jump to
    stale_location: set[int] = field(default_factory=set)  # after this press the reader still reports the old position
    freeze_from: int | None = None  # press number from which keys are ignored
    freeze_until: int | None = None  # ... until this press number (None = forever)
    crash_at_press: set[int] = field(default_factory=set)  # raise SimCrash during this press
    crash_at_capture: set[int] = field(default_factory=set)  # raise SimCrash during this capture
    quit_at: set[int] = field(default_factory=set)  # app quits on this press
    corrupt_capture: set[int] = field(default_factory=set)  # capture numbers written truncated
    black: bool = False  # protected window: captures are black
    sharing_none: bool = False  # window opts out of capture
    locked_at: set[int] = field(default_factory=set)  # screen locks on this press
    finished_card_from: int | None = None  # screen index from which a "You finished this book!"
    # card appears on every screen until closed
    sticky_card: bool = False  # closing the card does nothing (it stays up)
    card_over_text: bool = False  # the card sits over the body text, not the margin
    rerender_drift: int = 0  # grey levels added to a fixed scattering of pixels:
    # a reopened book redrawn slightly differently


def _font(size: int):
    for p in (
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


WORDS = [
    "the",
    "of",
    "and",
    "to",
    "in",
    "that",
    "is",
    "for",
    "it",
    "with",
    "as",
    "was",
    "on",
    "be",
    "by",
    "this",
    "are",
    "not",
    "or",
    "from",
    "at",
    "which",
    "but",
    "have",
    "an",
    "they",
    "one",
    "you",
    "all",
    "were",
    "her",
    "would",
    "there",
    "their",
    "will",
    "when",
    "who",
    "him",
    "been",
    "has",
    "more",
    "if",
    "out",
    "so",
    "said",
    "what",
    "up",
    "its",
    "about",
    "into",
    "than",
    "them",
    "can",
    "only",
    "other",
    "new",
    "some",
    "could",
    "time",
    "these",
    "two",
    "may",
    "then",
    "do",
    "first",
    "any",
    "my",
    "now",
    "such",
    "like",
    "our",
    "over",
    "man",
    "me",
    "even",
    "most",
    "made",
    "after",
    "also",
    "did",
    "many",
    "before",
    "must",
    "through",
    "back",
    "years",
    "where",
    "much",
    "your",
    "way",
    "well",
    "down",
    "should",
    "because",
    "each",
    "just",
    "those",
    "people",
    "how",
    "too",
    "little",
    "state",
    "good",
    "very",
    "make",
    "world",
    "still",
    "own",
    "see",
    "men",
    "work",
    "long",
    "get",
    "here",
    "between",
    "both",
    "life",
    "being",
    "under",
    "never",
    "day",
    "same",
    "another",
    "know",
    "while",
    "last",
    "might",
    "us",
    "great",
    "old",
    "year",
    "off",
    "come",
    "since",
    "against",
    "go",
    "came",
    "right",
    "used",
    "take",
    "three",
    "evidence",
    "model",
    "cause",
    "effect",
    "emotion",
    "reason",
]


def make_text_screens(
    n: int,
    size: tuple[int, int] = (480, 640),
    seed: int = 7,
    lines: int = 18,
    page_numbers: bool = True,
    blanks: set[int] | None = None,
    repeats: set[int] | None = None,
    uniform: bool = False,
) -> tuple[list[np.ndarray], list[str]]:
    """Synthetic book screens with known text. `blanks`: indices rendered blank;
    `repeats`: indices that duplicate the previous screen exactly."""
    rng = np.random.default_rng(seed)
    font = _font(max(10, size[1] // 40))
    small = _font(max(8, size[1] // 55))
    screens: list[np.ndarray] = []
    texts: list[str] = []
    w, h = size
    for i in range(n):
        if repeats and i in repeats and screens:
            screens.append(screens[-1].copy())
            texts.append(texts[-1])
            continue
        im = Image.new("L", size, 250)
        dr = ImageDraw.Draw(im)
        body = []
        if not (blanks and i in blanks):
            y = int(h * 0.08)
            for ln in range(lines):
                if uniform:
                    # Same layout on every page (fixed word lengths), different letters:
                    # distinct pages that look alike at thumbnail scale.
                    letters = "abcdefghijklmnopqrstuvwxyz"
                    line = " ".join(
                        "".join(letters[int(c)] for c in rng.integers(0, 26, size=L)) for L in (4, 7, 3, 6, 5, 8, 4)
                    )
                else:
                    k = int(rng.integers(5, 10))
                    line = " ".join(WORDS[int(j)] for j in rng.integers(0, len(WORDS), size=k))
                    if ln == 0:
                        line = f"Screen {i + 1}: " + line
                dr.text((int(w * 0.08), y), line, fill=20, font=font)
                body.append(line)
                y += int(h * 0.82 / lines)
        if page_numbers and not (blanks and i in blanks):
            dr.text((w // 2 - 10, int(h * 0.94)), str(i + 1), fill=40, font=small)
        screens.append(np.asarray(im, dtype=np.uint8).copy())
        texts.append("\n".join(body))
    return screens, texts


class SimReader:
    name = "sim"

    def __init__(
        self,
        screens: list[np.ndarray],
        faults: Faults | None = None,
        clock: VirtualClock | None = None,
        location_mode: str | None = None,
        start_index: int = 0,
        title: str = "Sim Book",
    ):
        self.screens = screens
        self.faults = faults or Faults()
        self.clock = clock or VirtualClock()
        self.location_mode = location_mode
        self.report_total = True  # Apple Books reports "Page 12" with no total: set False
        self.title = title
        self.idx = start_index
        self.presses = 0
        self.next_presses = 0
        self.captures = 0
        self.frontmost = True
        self.running = True
        self.locked = False
        self.bounds = (100.0, 100.0, float(screens[0].shape[1]), float(screens[0].shape[0]))
        self.base_bounds = self.bounds
        self.content_crop = None
        self._transition: tuple[int, int, float, float, float] | None = None  # from, to, start, delay, anim
        self._late: list[int] = []
        self._card = False
        self.log: list[tuple[str, int, int]] = []  # (event, press_no, idx)

    # --- driver interface
    def preflight(self) -> Preflight:
        return Preflight(True, [], [], {"sim": True})

    def context(self) -> Context:
        return Context(
            app_running=self.running,
            frontmost=self.frontmost,
            window_id=1 if self.running else None,
            window_title=self.title,
            bounds=self.bounds if self.running else None,
            displays="sim-display",
            screen_locked=self.locked,
            display_asleep=False,
            capture_allowed=not self.faults.sharing_none,
        )

    def ensure_focus(self) -> bool:
        if getattr(self, "_focus_recoverable", True):
            self.frontmost = True
        return self.frontmost

    def restore_bounds(self, bounds) -> bool:
        if self.faults.restore_allowed:
            self.bounds = tuple(bounds)
            return True
        return False

    def location(self) -> Location | None:
        if self.location_mode is None:
            return None
        idx = self._shown_index()
        if self.presses in self.faults.stale_location and idx > 0:
            idx -= 1
        return Location(idx + 1, len(self.screens) if self.report_total else None, self.location_mode, raw="sim")

    def _settle_transition(self) -> None:
        if self._transition:
            frm, to, start, delay, anim = self._transition
            if self.clock.now() >= start + delay + anim:
                self._transition = None

    def _shown_index(self) -> int:
        self._settle_transition()
        if self._transition:
            frm, to, start, delay, anim = self._transition
            if self.clock.now() < start + delay:
                return frm
        return self.idx

    def press(self, direction: str) -> None:
        self.presses += 1
        n = self.presses
        f = self.faults
        if n in f.crash_at_press:
            raise SimCrash(f"crash during press {n}")
        if n in f.locked_at:
            self.locked = True
        if n in f.quit_at:
            self.running = False
        if n in f.focus_loss:
            self.frontmost = False
            self._focus_recoverable = f.focus_loss[n]
        if n in f.resize_at:
            self.bounds = (self.bounds[0], self.bounds[1], self.bounds[2] - 40, self.bounds[3])
        if not self.running or not self.frontmost:
            self.log.append(("ignored", n, self.idx))
            return
        if f.freeze_from is not None and n >= f.freeze_from and (f.freeze_until is None or n < f.freeze_until):
            self.log.append(("frozen", n, self.idx))
            return
        for pending in self._late:
            self.idx = max(0, min(len(self.screens) - 1, self.idx + pending))
        self._late.clear()
        step = 1 if direction == "next" else -1
        k = n
        if direction == "next":
            self.next_presses += 1
            k = self.next_presses
            n = k
            if n in f.miss_next:
                self.log.append(("missed", n, self.idx))
                return
            if n in f.late_register:
                self._late.append(1)
                self.log.append(("late", n, self.idx))
                return
            if n in f.double_next:
                step = 2
            if n in f.triple_next:
                step = 3
        frm = self.idx
        to = f.jump[n] if direction == "next" and n in f.jump else max(0, min(len(self.screens) - 1, self.idx + step))
        self.idx = to
        if to != frm and f.finished_card_from is not None and to >= f.finished_card_from:
            self._card = True
        if to != frm:
            delay = f.delay.get(n, 0.05) if direction == "next" else 0.05
            self._transition = (frm, to, self.clock.now(), delay, f.animation_s)
        self.log.append((direction, n, self.idx))

    def _render(self) -> np.ndarray:
        if self.faults.black:
            return np.zeros_like(self.screens[0])
        # A late-registered key takes effect when the app gets round to it.
        if self._late and self.clock.now() > 0:
            pass
        self._settle_transition()
        if self._transition:
            frm, to, start, delay, anim = self._transition
            t = self.clock.now() - start
            if t < delay:
                if self.faults.spinner_while_loading:
                    im = Image.new("L", (self.screens[0].shape[1], self.screens[0].shape[0]), 250)
                    dr = ImageDraw.Draw(im)
                    a = int(t * 720) % 360
                    cx, cy = im.size[0] // 2, im.size[1] // 2
                    dr.pieslice((cx - 20, cy - 20, cx + 20, cy + 20), a, a + 90, fill=60)
                    return np.asarray(im, dtype=np.uint8)
                if self.faults.blank_while_loading:
                    return np.full_like(self.screens[0], 250)
                return self.screens[frm]
            if anim > 0 and t < delay + anim:
                alpha = (t - delay) / anim
                return (self.screens[frm] * (1 - alpha) + self.screens[to] * alpha).astype(np.uint8)
        if self._card:
            arr = self.screens[self.idx].copy()
            h, w = arr.shape[:2]
            x0, y0, x1, y1 = self._card_box()
            arr[int(y0 * h) : int(y1 * h), int(x0 * w) : int(x1 * w)] = 200  # the card
            return arr
        return self.screens[self.idx]

    def overlay_box(self):
        if not self._card:
            return None
        return self._card_box()

    def _card_box(self):
        h, w = self.screens[0].shape[:2]
        top = 0.5 if self.faults.card_over_text else 0.9
        return (0.6, top, (w - 10) / w, top + 0.09)

    def set_mask(self, box) -> None:
        self.mask = box

    def dismiss_overlays(self) -> bool:
        if self._card:
            self._card = self.faults.sticky_card
            return True
        return False

    def capture(self, path: Path) -> None:
        self.captures += 1
        c = self.captures
        if c in self.faults.crash_at_capture:
            raise SimCrash(f"crash during capture {c}")
        arr = self._render()
        if self.faults.rerender_drift:
            arr = arr.astype(np.int16)
            pick = np.random.default_rng(11).random(arr.shape) < 0.005  # 0.5 % of pixels, same ones every time
            arr = np.clip(arr + np.where(pick, self.faults.rerender_drift, 0), 0, 255).astype(np.uint8)
        if getattr(self, "mask", None):
            arr = arr.copy()
            h, w = arr.shape[:2]
            arr[int(self.mask[1] * h) :, int(self.mask[0] * w) :] = 250  # the page background
        if self.bounds[2] != self.base_bounds[2]:
            arr = arr[:, : int(self.bounds[2])]
        im = Image.fromarray(arr)
        path.parent.mkdir(parents=True, exist_ok=True)
        if c in self.faults.corrupt_capture:
            import io

            buf = io.BytesIO()
            im.save(buf, format="PNG")
            path.write_bytes(buf.getvalue()[: len(buf.getvalue()) // 3])
            return
        im.save(path, format="PNG", compress_level=1)


class SimBooks(SimReader):
    """A simulated reader that also gives each screen's text and links, as Apple Books' accessibility tree does:
    `pages` has, per screen, the items of `ax-texts` and the links the driver lists. The tree can give one element
    twice, gives a heading's level as its value, and lists a line that is nothing but a link only as a link."""

    def __init__(self, screens: list[np.ndarray], pages: list[tuple[list[dict], list[dict]]], **kw):
        super().__init__(screens, **kw)
        self.pages = pages

    def links(self) -> list[dict]:
        return self.pages[self._shown_index()][1]

    def page_text(self, links: list[dict] | None = None) -> list[str]:
        texts = self.pages[self._shown_index()][0]
        return visible_text(texts, links or [], self.bounds[:2], lambda v: v == self.title)
