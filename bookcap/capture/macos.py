"""Real reader driver for macOS (Apple Books; Preview for harness tests; Kindle experimental).

Capture uses the system `screencapture -l <window>` under the user's Screen
Recording grant; navigation posts one key event addressed to the reader's pid
(never "to whatever is frontmost", which is how upstream could type into the
wrong app after a focus change). If the window reports that it does not allow
capture, or captures as black, the title is reported as blocked and skipped:
nothing here works around content protection.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .. import native
from ..imaging import ImageInvalid
from ..util import NeedsIntervention, applescript_string, run, words as util_words
from .driver import Clock, Context, Location, Preflight
from .pagetext import visible_text

logger = logging.getLogger(__name__)

KEY_RIGHT, KEY_LEFT, KEY_DOWN, KEY_UP, KEY_PGDN, KEY_PGUP = 124, 123, 125, 126, 121, 116


@dataclass
class Profile:
    key: str
    app_name: str  # CGWindowList owner name
    bundle_id: str
    next_key: int
    prev_key: int
    content_crop: tuple[float, float, float, float] | None
    experimental: bool = False
    note: str = ""
    # Start-of-capture normalization (None = leave the window as the user set it).
    portrait_aspect: float | None = None  # window width / height that makes the reader show one page
    font_reset_menu: tuple[str, str] | None = None  # (menu, item) that resets the text size to default
    font_reset_key: int | None = None  # fallback: key code sent with Command (0 = code 29)
    overlays: tuple = ()  # reader pop-ups to close before a screenshot (button text)
    popup_windows: tuple = ()  # reader windows that pop up and take focus (title prefixes)
    view_settings: tuple = ()  # ((menu, submenu, item), ...) set before capture, e.g. Light theme
    print_pages_menu: tuple[str, str] | None = None  # (menu, item) that switches to print-edition page numbers
    page_size_in: tuple[float, float] | None = None  # PDF page size for this reader's pages (letter for Books)
    chrome_bottom_pt: float | None = None  # footer page number, masked when print labels replace it
    chrome_top_pt: float | None = None  # reader chrome (running title) height in points; overrides
    # content_crop's top so a taller window doesn't eat text


PROFILES = {
    "books": Profile(
        "books",
        "Books",
        "com.apple.iBooksX",
        KEY_RIGHT,
        KEY_LEFT,
        (0.0, 0.07, 1.0, 1.0),
        portrait_aspect=8.5 / 11,
        chrome_top_pt=44,
        chrome_bottom_pt=64,
        font_reset_menu=("View", "Reset Font Size to Default"),
        font_reset_key=29,
        page_size_in=(8.5, 11.0),
        print_pages_menu=("View", "Print Edition Page Numbers"),
        view_settings=(("View", "Theme", "Original"), ("View", "Appearance", "Light")),
        overlays=("Keep reading", "You finished this book", "Discover more books"),
        popup_windows=("You Might Like", "Books"),
        note="Apple Books. Right/left arrows turn pages in left-to-right books; use --rtl for right-to-left.",
    ),
    "preview": Profile(
        "preview",
        "Preview",
        "com.apple.Preview",
        KEY_RIGHT,
        KEY_LEFT,
        (0.0, 0.10, 1.0, 1.0),
        note="Preview in Single Page view; used for live harness tests with a PDF you own.",
    ),
    "kindle": Profile(
        "kindle",
        "Amazon Kindle",
        "com.amazon.Lassen",
        KEY_PGDN,
        KEY_PGUP,
        (0.0, 0.07, 1.0, 1.0),
        experimental=True,
        note="Untested on this Mac (Kindle app not installed).",
    ),
}

_LOC_PATTERNS = [
    (re.compile(r"\bpage\s+(\d+)\s+of\s+(\d+)\b", re.I), "page"),
    (re.compile(r"\blocation\s+(\d+)\s+of\s+(\d+)\b", re.I), "screen"),
    (re.compile(r"^\s*(\d+)\s+of\s+(\d+)\s*$", re.I), "page"),
    (re.compile(r"^\s*page\s+(\d+)\s*$", re.I), "page"),  # Apple Books: "Page 27" (no total)
]


def parse_location(texts: list[str]) -> Location | None:
    for t in texts:
        for pat, kind in _LOC_PATTERNS:
            m = pat.search(t)
            if m:
                total = int(m.group(2)) if (m.lastindex or 0) >= 2 else None
                return Location(int(m.group(1)), total, kind, raw=t)
    return None


def overlay_script(app_name: str, title: str) -> str:
    """AppleScript that finds the reader card holding a Close button in the named window and returns the
    card's position and size as "x,y,w,h", or "" when there is none."""
    return f'''
on findClose(e)
	tell application "System Events"
		repeat with k in (UI elements of e)
			try
				if role of k is "AXButton" and description of k is "Close" then return k
			end try
			set f to my findClose(k)
			if f is not missing value then return f
		end repeat
	end tell
	return missing value
end findClose
tell application "System Events" to tell process "{applescript_string(app_name)}"
	set b to my findClose(window "{applescript_string(title)}")
	if b is missing value then return ""
	set g to value of attribute "AXParent" of b
	set p to position of g
	set s to size of g
	return ((item 1 of p) as text) & "," & ((item 2 of p) as text) & "," & ((item 1 of s) as text) & "," & ((item 2 of s) as text)
end tell'''


class MacReaderDriver:
    def __init__(
        self, profile: Profile, expected_title: str | None = None, rtl: bool = False, clock: Clock | None = None
    ):
        self.p = profile
        self.name = profile.key
        self.expected_title = expected_title
        self.clock = clock or Clock()
        self._crop = profile.content_crop
        self.next_key, self.prev_key = (
            (profile.prev_key, profile.next_key) if rtl else (profile.next_key, profile.prev_key)
        )
        self._win: dict | None = None
        self.print_map = False  # set when the reader has a print page map: labels are read per screen

    @property
    def content_crop(self):
        """The profile's crop, with the top edge at a fixed point height when the profile gives one
        (Books' running title is 44 pt tall at any window size; a fraction would cut text on tall windows)."""
        if not self._crop or not self.p.chrome_top_pt:
            return self._crop
        w = self._win or self._target()
        if not w or not w["bounds"][3]:
            return self._crop
        ln, _, r, b = self._crop
        if self.p.chrome_bottom_pt:
            # the reader's footer (its page number, "Go back to page N" badge): page numbers come from
            # the reader itself instead (print labels, or its own numbers when there is no print map)
            b = 1 - self.p.chrome_bottom_pt / w["bounds"][3]
        return (ln, self.p.chrome_top_pt / w["bounds"][3], r, b)

    # ------------------------------------------------------------ discovery
    def _target(self) -> dict | None:
        wins = [
            w
            for w in native.windows(owner=self.p.app_name)
            if w["layer"] == 0 and w["bounds"][2] * w["bounds"][3] > 40000 and w["alpha"] > 0
        ]
        if not wins:
            return None
        if self.expected_title:
            # only the book's own window: never fall back to another (the library window would take
            # resizes, page turns and screenshots meant for the book)
            wins = [w for w in wins if self._title_ok(w["title"])]
            if not wins:
                return None
        w = max(wins, key=lambda w: w["bounds"][2] * w["bounds"][3])
        self._win = w
        return w

    def _title_ok(self, title: str) -> bool:
        if not self.expected_title:
            return True

        def norm(s):
            return " ".join(util_words(s))

        return norm(self.expected_title)[:40] in norm(title) or norm(title)[:40] in norm(self.expected_title)

    @staticmethod
    def _screensaver_running() -> bool:
        return subprocess.run(["pgrep", "-x", "ScreenSaverEngine"], capture_output=True).returncode == 0

    # ------------------------------------------------------------ driver interface
    def remember_windows(self) -> None:
        """Windows open when capture begins are never treated as pop-ups to close."""
        try:
            self.known_window_ids: set | None = {w["id"] for w in native.windows(owner=self.p.app_name)}
        except Exception:
            logger.debug("could not list windows at capture start", exc_info=True)
            self.known_window_ids = None

    def preflight(self) -> Preflight:
        problems: list[str] = []
        warnings: list[str] = []
        facts: dict = {"profile": self.p.key}
        if not native.is_macos():
            return Preflight(False, ["macOS is required for UI capture"], [], facts)
        s = native.session()
        facts["session"] = s
        if s["screen_locked"] or self._screensaver_running():
            problems.append(
                "screen is locked or the screen saver is running (UI capture cannot run unattended while locked)"
            )
        if not s["on_console"]:
            problems.append("this user session is not on the console (fast user switching)")
        if s["display_asleep"]:
            problems.append("display is asleep")
        if not s["screen_capture_access"]:
            problems.append("Screen Recording permission is not granted to the app running bookcap")
        if not s["accessibility_trusted"]:
            problems.append("Accessibility permission is not granted to the app running bookcap")
        if self.p.experimental:
            warnings.append(f"profile '{self.p.key}' is experimental: {self.p.note}")
        w = self._target() if not problems else None
        if not problems:
            if not w:
                problems.append(f"no visible {self.p.app_name} window; open the book first")
            else:
                facts["window"] = {k: w[k] for k in ("id", "title", "bounds", "sharing_state")}
                if w["sharing_state"] == 0:
                    problems.append(
                        "the reader window does not allow screen capture (protected); this title will be skipped"
                    )
                if self.expected_title and not self._title_ok(w["title"]):
                    problems.append(f"the open window is '{w['title']}', not '{self.expected_title}'")
        return Preflight(not problems, problems, warnings, facts)

    def context(self) -> Context:
        s = native.session()
        w = self._target()
        fm = native.frontmost()
        displays = json.dumps(native.screens(), sort_keys=True)
        if not w:
            return Context(False, False, None, "", None, displays, s["screen_locked"], s["display_asleep"])
        locked = s["screen_locked"] or self._screensaver_running()
        return Context(
            app_running=True,
            frontmost=fm.get("pid") == w["pid"],
            window_id=w["id"],
            window_title=w["title"],
            bounds=tuple(w["bounds"]),
            displays=displays,
            screen_locked=locked,
            display_asleep=s["display_asleep"],
            capture_allowed=w["sharing_state"] != 0,
        )

    def ensure_focus(self) -> bool:
        w = self._win or self._target()
        if not w:
            return False
        native.activate(w["pid"])
        self.clock.sleep(1.0)
        return native.frontmost().get("pid") == w["pid"]

    def _clear_pointer(self, w: dict) -> bool:
        """Hovering over the reader shows its toolbar and link highlights (the pointer itself is not
        in a window capture). If the pointer is over the window, move it just outside, on the same
        display, and let the toolbar fade. Returns True when it moved."""
        try:
            c = native.call("cursor", timeout=10)
        except Exception:
            logger.debug("could not read the pointer position", exc_info=True)
            return False
        x0, y0, ww, hh = w["bounds"]
        m = 6
        if not (x0 - m <= c["x"] <= x0 + ww + m and y0 - m <= c["y"] <= y0 + hh + m):
            return False
        try:
            screens = native.screens()
        except Exception:
            logger.debug("could not list screens", exc_info=True)
            screens = []
        primary_h = next((s["frame"][3] for s in screens if s["frame"][0] == 0 and s["frame"][1] == 0), 0)
        rects = [
            (s["frame"][0], primary_h - (s["frame"][1] + s["frame"][3]), s["frame"][2], s["frame"][3]) for s in screens
        ]
        cy = y0 + hh / 2
        spots = [(x0 - 40, cy), (x0 + ww + 40, cy), (x0 + ww / 2, y0 + hh + 40), (x0 + ww / 2, max(0, y0 - 40))]
        on_screen = [p for p in spots if any(rx <= p[0] < rx + rw and ry <= p[1] < ry + rh for rx, ry, rw, rh in rects)]
        tx, ty = (on_screen or spots)[0]
        native.call("move-cursor", "--x", str(int(tx)), "--y", str(int(ty)), timeout=10)
        self.pointer_moves = getattr(self, "pointer_moves", 0) + 1
        self.clock.sleep(0.8)  # the toolbar fades after the pointer leaves
        return True

    def capture(self, path: Path) -> None:
        w = self._win or self._target()
        if not w:
            raise ImageInvalid("reader window not found")
        self._clear_pointer(w)
        # Reader pop-ups (Books' end-of-book card) can appear a moment after a page turn: look for one
        # at most every 2 s (each look takes ~0.25 s) and close it before the screenshot.
        now = self.clock.now()
        if (self.p.overlays or self.p.popup_windows) and now - getattr(self, "_overlay_checked", -1e9) >= 2.0:
            self._overlay_checked = now
            if self.dismiss_overlays():
                self.overlays_closed = getattr(self, "overlays_closed", 0) + 1
        path.parent.mkdir(parents=True, exist_ok=True)
        res = run(["screencapture", "-x", "-o", "-t", "png", "-l", str(w["id"]), str(path)], timeout=30, check=False)
        if res.returncode != 0 or not path.exists() or path.stat().st_size == 0:
            self._win = None  # window id may be stale; re-discover next time
            raise ImageInvalid(f"screencapture failed (exit {res.returncode}): {res.stderr.strip()[:200]}")
        if getattr(self, "mask", None):
            paint_mask(path, self.mask)

    def overlay_box(self):
        """The bounds of the reader card that holds a Close button, as fractions of the window
        (x0, y0, x1, y1), or None. Read from the accessibility tree, nothing is pressed."""
        w = self._win or self._target()
        if not w:
            return None
        res = run(["osascript", "-e", overlay_script(self.p.app_name, w.get("title") or "")], timeout=60, check=False)
        try:
            x, y, cw, ch = (float(v) for v in res.stdout.strip().split(","))
        except ValueError:
            return None
        bx, by, bw, bh = w["bounds"]
        box = ((x - bx) / bw, (y - by) / bh, (x + cw - bx) / bw, (y + ch - by) / bh)
        if not (0 <= box[0] < box[2] <= 1.001 and 0 <= box[1] < box[3] <= 1.001):
            return None
        return box

    def set_mask(self, box) -> None:
        self.mask = box

    def press(self, direction: str) -> None:
        w = self._win or self._target()
        if not w:
            raise NeedsIntervention("reader window disappeared", "Re-open the book, then resume.", code="app_gone")
        # Last-moment focus check: never post a key while another app is in front.
        if native.frontmost().get("pid") != w["pid"]:
            raise NeedsIntervention(
                "another app came to the front just before a page turn",
                "Click the reader window, then resume.",
                code="focus",
            )
        native.key(w["pid"], self.next_key if direction == "next" else self.prev_key)

    def location(self) -> Location | None:
        w = self._win or self._target()
        if not w:
            return None
        try:
            ax = native.ax_texts(w["pid"], 300, window=(w.get("title") or "")[:40])
        except Exception:
            logger.debug("could not read the window's accessibility text", exc_info=True)
            return None
        texts = [t.get("value") or t.get("description") or t.get("title") or "" for t in ax.get("texts", [])]
        return parse_location(texts)

    def close_popup_windows(self) -> int:
        """Close reader windows that pop up and take the keyboard (Apple Books opens "You Might Like…"
        when a book is finished): File > Close on that window, then the book's window back in front."""
        n = 0
        known = getattr(self, "known_window_ids", None)
        for w in native.windows(owner=self.p.app_name):
            t = w.get("title") or ""
            if w["layer"] != 0 or not any(t.startswith(pfx) for pfx in self.p.popup_windows):
                continue
            if known is not None and w["id"] in known:
                continue  # was already open when capture began (the library window)
            esc = applescript_string(t)
            args = ["osascript"]
            # Close only if the pop-up really is the active window: File > Close acts on whichever window
            # is active, and that must never be the book.
            for line in [
                f'tell application "System Events" to tell process "{self.p.app_name}"',
                f'perform action "AXRaise" of window "{esc}"',
                "set frontmost to true",
                "delay 0.5",
                'set fw to value of attribute "AXFocusedWindow"',
                f'if (name of fw) is "{esc}" then',
                'click menu item "Close" of menu 1 of menu bar item "File" of menu bar 1',
                "else",
                'error "pop-up is not the active window"',
                "end if",
                "end tell",
            ]:
                args += ["-e", line]
            if run(args, timeout=30, check=False).returncode == 0:
                n += 1
        if n:
            self.clock.sleep(1.0)
            book = self._target()
            if book:
                esc = applescript_string(book["title"])
                run(
                    [
                        "osascript",
                        "-e",
                        f'tell application "System Events" to tell process "{self.p.app_name}" to '
                        f'perform action "AXRaise" of window "{esc}"',
                    ],
                    timeout=20,
                    check=False,
                )
                self.ensure_focus()
        return n

    def dismiss_overlays(self) -> bool:
        """Close reader pop-ups: windows that take focus ("You Might Like…") and cards that sit on the
        page (Apple Books' end-of-book "Keep reading…", by its own Close button). True when one closed."""
        if not (self.p.overlays or self.p.popup_windows):
            return False
        n = self.close_popup_windows() if self.p.popup_windows else 0
        w = self._win or self._target()
        if not w:
            return bool(n)
        for near in self.p.overlays:
            with contextlib.suppress(Exception):
                n += native.call(
                    "ax-dismiss",
                    "--pid",
                    str(w["pid"]),
                    "--near",
                    near,
                    "--window",
                    (w.get("title") or "")[:40],
                    timeout=30,
                ).get("pressed", 0)
        if n:
            self.clock.sleep(1.0)
        return bool(n)

    def print_label(self) -> str | None:
        """The print-edition page label of the visible screen ("57" or "57-58"): switch the reader to
        print page numbers, read the label, switch back to its own numbers (which prove adjacency)."""
        if not (self.print_map and self.p.print_pages_menu):
            loc = self.location()  # no print map: the reader's own page number
            return str(loc.current) if loc and loc.kind == "page" else None
        w = self._win or self._target()
        if not w:
            return None
        menu, item = self.p.print_pages_menu
        tell = f'tell application "System Events" to tell process "{self.p.app_name}" to '

        def click(name):
            return run(
                [
                    "osascript",
                    "-e",
                    tell + f'click menu item "{name}" of menu 1 of menu bar item "{menu}" of menu bar 1',
                ],
                timeout=20,
                check=False,
            )

        digital = self.location()
        click(item)

        def read() -> list[str]:
            out = []
            for t in native.ax_texts(w["pid"], 300, window=(w.get("title") or "")[:40]).get("texts", []):
                m = re.match(
                    r"^\s*pages?\s+([0-9ivxlcdm]+(?:\s*[-–]\s*[0-9ivxlcdm]+)?)\s*$", t.get("description") or "", re.I
                )
                if m:
                    out.append(re.sub(r"\s*[-–]\s*", "-", m.group(1)))
            return out

        labels = []
        try:
            # Books switches numbering a moment after the click: until the label differs from the
            # screen's own (digital) number it may still be the old one. Accept an equal label only
            # once it has held for the whole wait (a print and a digital number can coincide).
            for attempt in range(2):
                waited = 0.0
                while True:
                    self.clock.sleep(0.25)
                    waited += 0.25
                    labels = read()
                    if labels and (not digital or labels[0] != str(digital.current)):
                        break
                    if waited >= (2.0 if attempt == 0 else 3.0):
                        break
                if labels and (not digital or labels[0] != str(digital.current)):
                    break
                click(item)  # still the reader's own number: switch again, wait longer
        finally:
            click("Digital Book Page Numbers")
            self.clock.sleep(0.4)
        return labels[0] if labels else None

    def page_text(self, links: list[dict] | None = None) -> list[str] | None:
        """The visible page's text as the reader exposes it (Apple Books keeps note references in it,
        e.g. "all.1", where OCR drops the superscript). Running title and page label left out. `links`: the page's
        links (`links()`), whose text the reader gives nowhere else when a line is nothing but a link."""
        w = self._win or self._target()
        if not w:
            return None
        try:
            ax = native.ax_texts(w["pid"], 400, window=(w.get("title") or "")[:40])
        except Exception:
            logger.debug("could not read the window's accessibility text", exc_info=True)
            return None
        title = (ax.get("window_title") or "").strip()
        return visible_text(
            ax.get("texts", []),
            links or [],
            w["bounds"][:2],
            # (a paragraph that says "page 4 of 9" in passing is the book's)
            lambda v: v == title or (len(v.split()) <= 6 and parse_location([v]) is not None),
        )

    def links(self) -> list[dict]:
        """Links on the visible page, from the reader's accessibility tree: text, URL when the reader
        exposes one (Books does not), and the box in window points (top-left origin)."""
        w = self._win or self._target()
        if not w:
            return []
        try:
            res = native.call("ax-links", "--pid", str(w["pid"]), "--window", (w.get("title") or "")[:40], timeout=30)
        except Exception:
            logger.debug("could not read the window's links", exc_info=True)
            return []
        x0, y0, ww, hh = w["bounds"]
        out = []
        for ln in res.get("links", []):
            pos, size = ln.get("position") or [], ln.get("size") or []
            if len(pos) != 2 or len(size) != 2 or size[0] <= 0 or size[1] <= 0:
                continue
            x, y = pos
            if x + size[0] <= x0 or x >= x0 + ww or y + size[1] <= y0 or y >= y0 + hh:
                continue  # laid out off screen (an adjacent page in the reader's view)
            out.append(
                {
                    "text": (ln.get("text") or "").strip(),
                    "url": ln.get("url") or "",
                    "rect_pt": [round(x - x0, 2), round(y - y0, 2), round(size[0], 2), round(size[1], 2)],
                }
            )
        return out

    def restore_bounds(self, bounds) -> bool:
        x, y, wd, ht = bounds
        # The book's own window by name: "front window" can be the library window (minimum width
        # ~1000 pt), which silently takes the resize instead. Size first, then position: setting both
        # in one list is refused by System Events (-10003).
        cur = self._win or self._target()
        name = (cur or {}).get("title") or ""
        if not name:
            return False
        win = 'window "' + applescript_string(name) + '"'
        tell = f'tell application "System Events" to tell process "{self.p.app_name}" to '
        # move first, then size, then place again: sized on a shorter display first (the Mac's own, when
        # Books opened there), the height is clipped before the window ever reaches the capture display
        res = run(
            [
                "osascript",
                "-e",
                tell + f"set position of {win} to {{{int(x)}, {int(y)}}}",
                "-e",
                tell + f"set size of {win} to {{{int(wd)}, {int(ht)}}}",
                "-e",
                tell + f"set position of {win} to {{{int(x)}, {int(y)}}}",
            ],
            timeout=20,
            check=False,
        )
        w = None
        for _ in range(3):  # the window can be briefly missing while it redraws
            self.clock.sleep(1.0)
            self._win = None
            w = self._target()
            if w:
                break
        return bool(res.returncode == 0 and w and abs(w["bounds"][2] - wd) <= 1 and abs(w["bounds"][3] - ht) <= 1)

    def _reset_font(self, pid: int) -> str:
        if self.p.font_reset_menu:
            menu, item = self.p.font_reset_menu
            script = (
                f'tell application "System Events" to tell process "{self.p.app_name}" to click menu item '
                f'"{item}" of menu 1 of menu bar item "{menu}" of menu bar 1'
            )
            if run(["osascript", "-e", script], timeout=20, check=False).returncode == 0:
                return f"menu: {menu} > {item}"
        if self.p.font_reset_key is not None:
            native.key(pid, self.p.font_reset_key, cmd=True)
            return f"key: cmd+{self.p.font_reset_key}"
        return "none"

    def _print_page_numbers(self) -> str:
        """Whether the reader has a print page map for this book: 'available' or 'unavailable'
        ('unknown' if it can't be read). Capture keeps the reader on its own (digital) page numbers,
        which advance by exactly one per screen and so prove no screen was skipped; print labels
        cover ranges and repeat, so they can't."""
        if not self.p.print_pages_menu:
            return "unknown"
        menu, item = self.p.print_pages_menu
        tell = f'tell application "System Events" to tell process "{self.p.app_name}" to '
        ref = f'menu item "{item}" of menu 1 of menu bar item "{menu}" of menu bar 1'
        res = run(["osascript", "-e", tell + f"get enabled of {ref}"], timeout=20, check=False)
        if res.returncode != 0:
            return "unknown"
        if res.stdout.strip() != "true":
            return "unavailable"
        digital = f'menu item "Digital Book Page Numbers" of menu 1 of menu bar item "{menu}" of menu bar 1'
        run(["osascript", "-e", tell + f"click {digital}"], timeout=20, check=False)
        self.clock.sleep(0.8)
        return "available"

    def _submenu_state(self, menu: str, sub: str) -> str | None:
        """The checked item of a submenu (e.g. View > Appearance), or None."""
        ref = f'menu 1 of menu item "{sub}" of menu 1 of menu bar item "{menu}" of menu bar 1'
        tell = f'tell application "System Events" to tell process "{self.p.app_name}" to '
        names = run(["osascript", "-e", tell + f"get name of every menu item of {ref}"], timeout=20, check=False)
        marks = run(
            ["osascript", "-e", tell + f'get value of attribute "AXMenuItemMarkChar" of every menu item of {ref}'],
            timeout=20,
            check=False,
        )
        if names.returncode or marks.returncode:
            return None
        for n, m in zip(names.stdout.strip().split(", "), marks.stdout.strip().split(", "), strict=False):
            if m.strip() not in ("", "missing value"):
                return n.strip()
        return None

    def _click_submenu(self, menu: str, sub: str, item: str) -> bool:
        ref = f'menu item "{item}" of menu 1 of menu item "{sub}" of menu 1 of menu bar item "{menu}" of menu bar 1'
        tell = f'tell application "System Events" to tell process "{self.p.app_name}" to '
        return run(["osascript", "-e", tell + f"click {ref}"], timeout=20, check=False).returncode == 0

    def apply_view_settings(self) -> dict:
        """Set the reader's page theme for capture (a plain white page), returning what was set before
        so it can be put back afterwards."""
        before = {}
        for menu, sub, item in self.p.view_settings:
            prev = self._submenu_state(menu, sub)
            if prev and prev != item:
                before[sub] = prev
                self._click_submenu(menu, sub, item)
                self.clock.sleep(0.8)
        return before

    def restore_view_settings(self, before: dict) -> None:
        self.ensure_focus()
        for menu, sub, _ in self.p.view_settings:
            if sub in before:
                self._click_submenu(menu, sub, before[sub])
                self.clock.sleep(1.0)

    def normalize_view(self) -> dict:
        """Put the reader in a fixed, repeatable state before a fresh capture: default text size and a
        portrait window as tall as the display allows, so the reader lays out one page per screen.
        Returns the facts for the manifest; raises NeedsIntervention when the window can't be set."""
        facts: dict = {"profile": self.p.key}
        if (
            not (self.p.portrait_aspect or self.p.font_reset_menu or self.p.print_pages_menu)
            and self.p.font_reset_key is None
        ):
            facts["skipped"] = "profile has no normalization"
            return facts
        w = self._target()
        if not w:
            raise NeedsIntervention("reader window not found", "Open the book, then resume.", code="app_gone")
        if not self.ensure_focus():
            raise NeedsIntervention(
                "could not bring the reader to the front", "Click the reader window, then resume.", code="focus"
            )
        facts["view_before"] = self.apply_view_settings()
        facts["font_reset"] = self._reset_font(w["pid"])
        facts["print_page_numbers"] = self._print_page_numbers()
        self.clock.sleep(1.5)
        if self.p.portrait_aspect:
            screens = native.screens()
            if CAPTURE_DISPLAY == "secondary":
                # every capture on the same display (an iPad, a second display), so every book's
                # pages come out the same size: the window moves there whatever display Books opened on
                second = capture_display(screens)
                if second is None:
                    raise NeedsIntervention(
                        "the capture display (the iPad) is not connected",
                        "Connect the iPad as a display (Sidecar), then resume.",
                        code="geometry",
                    )
                screens = [second] + [s_ for s_ in screens if s_ is not second]
                fx, fy, fw, fh = _top_left_frame(second, screens)
                w = dict(w, bounds=[fx + fw // 4, fy + fh // 4, fw // 4, fh // 4])  # aim at that display
            target, disp = portrait_rect(w["bounds"], screens, self.p.portrait_aspect)
            facts["display"] = disp
            # The display may not report its menu bar (an iPad display did not on 11-24), and macOS then
            # keeps the window lower than asked and clamps a too-tall size unpredictably. So place a
            # small window at the top first, read where macOS lets it sit, and size from there.
            vx, vy, vw, vh = disp["visible_top_left"]
            self.restore_bounds((target[0], target[1], max(200, target[2] // 2), max(260, target[3] // 2)))
            top = ((self._target() or {}).get("bounds") or [0, vy])[1]
            ht = int(min(target[3], vy + vh - top - 4))
            wd = int(round(ht * self.p.portrait_aspect))
            target = (int(vx + (vw - wd) / 2), int(top), wd, ht)
            facts["target_bounds"] = list(target)
            ok = self.restore_bounds(target)
            got = (self._target() or {}).get("bounds")
            if not ok and got and got[2] == target[2] and got[3] < target[3]:
                # The system clamped the height (a menu bar the visible frame didn't report): keep the
                # height it allowed and refit the width to the same aspect.
                target = (got[0], got[1], int(round(got[3] * self.p.portrait_aspect)), got[3])
                facts["clamped_to"] = list(target)
                ok = self.restore_bounds(target)
                got = (self._target() or {}).get("bounds")
            if not ok:
                raise NeedsIntervention(
                    f"could not set the reader window to {target[2]}x{target[3]} (got {got})",
                    "Make sure the window is not full screen, then resume.",
                    code="geometry",
                )
            self.clock.sleep(2.0)  # let the reader reflow
        w = self._target()
        facts["bounds"] = list(w["bounds"]) if w else None
        return facts


import os as _os  # noqa: E402

CAPTURE_DISPLAY = _os.environ.get("BOOKCAP_CAPTURE_DISPLAY", "secondary")  # "secondary" | "any"


def capture_display(screens: list[dict]) -> dict | None:
    """The display captures run on: a second display (the iPad over Sidecar), the tallest if several.
    None when only the Mac's own display is connected."""
    others = [s for s in screens if not (s["frame"][0] == 0 and s["frame"][1] == 0)]
    return max(others, key=lambda s: (s.get("visible") or s["frame"])[3]) if others else None


def _top_left_frame(s: dict, screens: list[dict]):
    primary = next((x for x in screens if x["frame"][0] == 0 and x["frame"][1] == 0), screens[0])
    x, y, w, h = s["frame"]
    return x, primary["frame"][3] - (y + h), w, h


def portrait_rect(win_bounds, screens: list[dict], aspect: float, margin: int = 4):
    """Largest portrait rectangle (width = aspect x height) inside the visible area of the display
    that holds the window's centre. Window bounds are in global top-left coordinates; NSScreen frames
    are bottom-left, flipped against the primary display (the one at origin 0,0)."""
    primary = next((s for s in screens if s["frame"][0] == 0 and s["frame"][1] == 0), screens[0])
    ph = primary["frame"][3]
    cx = win_bounds[0] + win_bounds[2] / 2
    cy = win_bounds[1] + win_bounds[3] / 2

    def top_left(rect):
        x, y, w, h = rect
        return x, ph - (y + h), w, h

    def holds(s):
        x, y, w, h = top_left(s["frame"])
        return x <= cx < x + w and y <= cy < y + h

    disp = next((s for s in screens if holds(s)), primary)
    vx, vy, vw, vh = top_left(disp.get("visible") or disp["frame"])
    ht = int(vh - 2 * margin)
    wd = int(round(ht * aspect))
    if wd > vw - 2 * margin:
        wd = int(vw - 2 * margin)
        ht = int(round(wd / aspect))
    x = int(vx + (vw - wd) / 2)
    y = int(vy + margin)
    return (x, y, wd, ht), {"id": disp.get("id"), "scale": disp.get("scale"), "visible_top_left": [vx, vy, vw, vh]}


def keep_awake(pid: int) -> subprocess.Popen | None:
    """Prevent idle/display sleep while capture runs (standard `caffeinate`; it
    cannot and does not unlock a locked screen)."""
    try:
        return subprocess.Popen(["caffeinate", "-dimsu", "-w", str(pid)])
    except FileNotFoundError:
        return None


def paint_mask(path: Path, box, pad: float = 0.03) -> None:
    """Paint a stuck reader card and its shadow white (box: window fractions, padded above and to the
    left for the shadow, out to the window's edges right and below). The window's rounded corner, which
    the screenshot leaves transparent, stays transparent, so masked and unmasked screens still match."""
    import numpy as np
    from PIL import Image

    with Image.open(path) as im:
        im.load()
    a = np.asarray(im).copy()
    H, W = a.shape[:2]
    x0, y0 = int(max(0, box[0] - 1.7 * pad) * W), int(max(0, box[1] - pad / 3) * H)
    region = a[y0:, x0:]
    if a.ndim == 3 and a.shape[2] == 4:
        opaque = region[..., 3] == 255
        region[opaque, :3] = 255
    else:
        region[...] = 255
    Image.fromarray(a, mode=im.mode).save(path, format="PNG", compress_level=1)
