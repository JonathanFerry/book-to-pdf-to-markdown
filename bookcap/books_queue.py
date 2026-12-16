"""Apple Books queue: capture several owned titles one after another without supervision.

A queue file (JSON) lists the books:

    {"name": "trial-1", "authorized": "why capturing these titles is permitted",
     "books": [{"title": "Book 08", "author": "A. Author", "asset_id": "100000001"}]}

For each book the runner registers it, opens it by its Apple Books link (`ibooks://assetid/<id>`, the
standard macOS way to open a book you own; no clicks), waits for its reading window, runs the normal
capture pipeline, closes the window through Books' File > Close menu, and records the outcome. A book
that doesn't open, pauses or fails is recorded and the queue moves on. A locked or sleeping Mac stops
the queue: every later book would fail the same way. Nothing here sends a keyboard shortcut.

Store ids come from Apple's public search (`lookup_asset_ids`); a book you don't own opens only its
store page, which the runner never clicks, so it is recorded as "did not open".
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import library
from .util import atomic_write_json, atomic_write_text, now_iso, run

logger = logging.getLogger(__name__)

DONE_STATES = ("PDF_READY", "SUMMARY_PENDING", "READY_FOR_APPROVAL", "APPROVED", "COMPLETE")


def lookup_asset_ids(title: str, author: str = "", limit: int = 3) -> list[dict]:
    """Candidates from Apple's public book search (sends only the title and author)."""
    q = urllib.parse.urlencode(
        {"term": f"{title} {author}".strip(), "entity": "ebook", "limit": limit, "country": "us"}
    )
    with urllib.request.urlopen(f"https://itunes.apple.com/search?{q}", timeout=30) as r:
        data = json.load(r)
    return [
        {"asset_id": str(x["trackId"]), "title": x.get("trackName", ""), "author": x.get("artistName", "")}
        for x in data.get("results", [])
    ]


def open_book(asset_id: str) -> None:
    run(["open", f"ibooks://assetid/{asset_id}"], timeout=30, check=False)


def _windows() -> list[dict]:
    from . import native

    return [w for w in native.windows(owner="Books") if w["layer"] == 0 and w["alpha"] > 0]


def wait_for_window(title: str, timeout: float = 120.0, sleep=time.sleep, before: dict | None = None) -> str | None:
    """The title of the Books reading window for `title`, once it is open and stable (None on timeout).
    A window counts only if it is new since the link was opened (or already had this title), and it
    still has the title on the next look: Books' library window can show a book's title for a moment
    while the book opens."""
    from .capture.macos import PROFILES, MacReaderDriver

    d = MacReaderDriver(PROFILES["books"], expected_title=title)
    before = before or {}
    seen: dict[int, int] = {}
    waited = 0.0
    while waited <= timeout:
        for w in _windows():
            ok = w["title"] and d._title_ok(w["title"]) and (w["id"] not in before or d._title_ok(before[w["id"]]))
            if ok:
                seen[w["id"]] = seen.get(w["id"], 0) + 1
                if seen[w["id"]] >= 2:
                    return w["title"]
        sleep(3)
        waited += 3
    return None


def window_snapshot() -> dict:
    try:
        return {w["id"]: w["title"] for w in _windows()}
    except Exception:
        logger.debug("could not list reader windows", exc_info=True)
        return {}


def applescript_string(s: str) -> str:
    """The text of an AppleScript string literal: backslashes first, then double quotes."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def close_book(window_title: str) -> bool:
    """Close a Books reading window through the File menu (never a keyboard shortcut)."""
    t = applescript_string(window_title)
    script = [
        'tell application "System Events" to tell process "Books"',
        f'perform action "AXRaise" of window "{t}"',
        "set frontmost to true",
        "delay 0.6",
        'set fw to value of attribute "AXFocusedWindow"',
        f'if (name of fw) is "{t}" then',
        'click menu item "Close" of menu 1 of menu bar item "File" of menu bar 1',
        "else",
        'error "the book is not the active window"',
        "end if",
        "end tell",
    ]
    args = ["osascript"]
    for line in script:
        args += ["-e", line]
    return run(args, timeout=30, check=False).returncode == 0


def run_queue(
    cfg,
    queue_path: Path,
    *,
    log: Callable[[str], None] = print,
    opener=open_book,
    waiter=wait_for_window,
    closer=close_book,
    runner=None,
    rechecker=None,
) -> dict:
    """Capture every book in the queue file; write <queue>-report.json and .md next to it."""
    from .pipeline import Pipeline

    q = json.loads(Path(queue_path).read_text())
    note = q.get("authorized") or ""
    runner = runner or (lambda b: Pipeline(cfg, b, log=log).run(until="SUMMARY_PENDING"))
    rechecker = rechecker or (lambda b: Pipeline(cfg, b, log=log).recheck_end())
    results = []
    # keep the Mac awake for the whole run, not only while a book is being captured: between captures (a
    # book's OCR takes 10-15 minutes) the display slept and locked, and the next capture couldn't run
    # (2026-11-29 03:29). The heartbeat also counts as user activity, so no screen saver or lock comes up.
    awake = _stay_awake() if runner_is_live(runner, opener) else None
    try:
        return _run_items(cfg, q, queue_path, note, runner, opener, waiter, closer, log, results, rechecker)
    finally:
        if awake:
            awake.set()


def runner_is_live(runner, opener) -> bool:
    return opener is open_book


def _stay_awake():
    """caffeinate for this process's lifetime, plus a once-a-minute user-activity heartbeat. Returns an
    Event that stops the heartbeat."""
    import os
    import threading

    from .capture.macos import keep_awake

    keep_awake(os.getpid())
    stop = threading.Event()

    def beat():
        while not stop.wait(60):
            run(["caffeinate", "-u", "-t", "1"], timeout=10, check=False)

    threading.Thread(target=beat, daemon=True).start()
    return stop


def bring_books_forward() -> None:
    """Books in front before a capture starts (an app left in front paused the first title, 2026-11-29)."""
    run(["osascript", "-e", 'tell application "Books" to activate'], timeout=15, check=False)
    time.sleep(1.5)


def _open(item, title, opener, waiter):
    before = window_snapshot() if opener is open_book else {}
    opener(item["asset_id"])
    win = waiter(item.get("window_title") or title, before=before)
    if not win:  # e.g. the Mac had just woken: one more try
        opener(item["asset_id"])
        win = waiter(item.get("window_title") or title, before=before)
    return win


def _recheck(b, item, title, rec, opener, waiter, closer, rechecker, log) -> None:
    """A `recheck_end` item: open the finished book and re-check that its capture reached the real end."""
    done = (b.m.get("capture") or {}).get("end_recheck") or {}
    if done.get("result") == "confirmed":
        rec.update(outcome="end already re-checked", state=b.state)
        log(f"{title}: end already re-checked")
        return
    if (b.m.get("capture") or {}).get("status") != "ended" or b.state in ("PAUSED", "FAILED", "SKIPPED"):
        rec.update(outcome="end re-check not applicable", state=b.state)
        log(f"{title}: end re-check not applicable ({b.state})")
        return
    log(f"{title}: opening for an end re-check")
    win = _open(item, title, opener, waiter)
    if not win:
        rec.update(outcome="did not open", reason="no reading window appeared")
        log(f"{title}: did not open")
        return
    try:
        if opener is open_book:
            bring_books_forward()
        result = rechecker(b)
    except Exception as e:
        rec.update(outcome="needs attention", state=b.state, reason=f"{type(e).__name__}: {e}"[:300])
        log(f"{title}: end re-check failed ({type(e).__name__}: {e}); continuing with the next book")
        closer(win)
        return
    b.load()
    why = ((b.m.get("capture") or {}).get("end_recheck") or {}).get("reason", "")
    rec.update(outcome=f"end re-check: {result}", state=b.state, reason=why[:300])
    log(f"{title}: end re-check: {result} ({b.state})" + (f" ({why})" if why else ""))
    if b.state != "PAUSED":
        closer(win)


def _run_items(cfg, q, queue_path, note, runner, opener, waiter, closer, log, results, rechecker=None) -> dict:
    stop_reason = None
    for item in q["books"]:
        title, author = item["title"], item.get("author", "")
        rec = {"title": title, "author": author, "asset_id": item.get("asset_id"), "started": now_iso()}
        results.append(rec)
        if stop_reason:
            rec.update(outcome="not started", reason=stop_reason)
            continue
        src = {"type": "apple_books", "title": title, "author": author}
        if item.get("window_title"):
            src["window_title"] = item["window_title"]
        if item.get("book_id"):
            b = library.resolve(cfg, item["book_id"])  # a specific earlier capture
        else:
            b, _ = library.register(
                cfg,
                src,
                {"profile": "books", "rtl": False, "start": "beginning"},
                {"note": note, "recorded": now_iso()},
            )
        rec["book_id"] = b.book_id
        if item.get("recheck_end"):
            _recheck(b, item, title, rec, opener, waiter, closer, rechecker, log)
            rec["ended"] = now_iso()
            continue
        if b.state in DONE_STATES:
            rec.update(outcome="already captured", state=b.state)
            log(f"{title}: already captured ({b.state})")
            continue
        if b.state == "NEEDS_REVIEW":
            why = (b.m.get("validation") or {}).get("blocking") or []
            rec.update(outcome="captured, needs review", state=b.state, reason="; ".join(why)[:300])
            log(f"{title}: captured earlier; waiting for review")
            continue
        if b.state in ("PAUSED", "FAILED"):
            # resume a book a previous run left on hold (same as `bookcap resume`)
            with b.locked():
                for s in b.m["stages"].values():
                    if s.get("status") in ("running", "failed"):
                        s["status"] = "pending"
                b.leave_hold("queue run resumed it")
        elif any(s.get("status") == "running" for s in b.m["stages"].values()):
            # a run that was killed mid-stage (the session ended): that stage starts again
            with b.locked():
                for s in b.m["stages"].values():
                    if s.get("status") == "running":
                        s["status"] = "pending"
                b.save()
        if (b.m["stages"].get("acquire") or {}).get("status") == "done":
            # capture already complete (a run stopped while processing): finish without opening the
            # reader, so no Books window appears (on the Mac display) for a book that needs no capture
            log(f"{title}: capture complete; processing")
            try:
                state = runner(b)
            except Exception as e:
                rec.update(outcome="needs attention", state=b.state, reason=f"{type(e).__name__}: {e}"[:300])
                log(f"{title}: failed ({type(e).__name__}: {e}); continuing with the next book")
                rec["ended"] = now_iso()
                continue
            rec.update(outcome="captured" if state in DONE_STATES else "captured, needs review", state=state)
            log(f"{title}: {state}")
            rec["ended"] = now_iso()
            continue
        log(f"{title}: opening")
        win = _open(item, title, opener, waiter)
        if not win:
            rec.update(
                outcome="did not open",
                reason="no reading window appeared (not owned, not downloaded, or a different title)",
            )
            log(f"{title}: did not open")
            continue
        try:
            if opener is open_book:
                bring_books_forward()
            state = runner(b)
            why0 = (b.m.get("recovery") or {}).get("reason") or ""
            if state == "PAUSED" and ("came to the front" in why0 or "not reversible" in why0) and opener is open_book:
                # another app took the front (a notification, an app finishing), or Books jumped on the last
                # page (its end-of-book card; a resume proves the end properly): bring Books back, resume once
                log(f"{title}: paused ({why0[:60]}); bringing Books back and resuming once")
                with b.locked():
                    for s_ in b.m["stages"].values():
                        if s_.get("status") in ("running", "failed"):
                            s_["status"] = "pending"
                    b.leave_hold("queue resumed it after another app came to the front")
                bring_books_forward()
                state = runner(b)
        except Exception as e:  # one book's failure must not stop the queue
            rec.update(outcome="needs attention", state=b.state, reason=f"{type(e).__name__}: {e}"[:300])
            log(f"{title}: failed ({type(e).__name__}: {e}); continuing with the next book")
            closer(win)
            rec["ended"] = now_iso()
            continue
        why = ""
        if state not in DONE_STATES:
            why = (b.m.get("recovery") or {}).get("reason") or (b.m.get("state_history") or [{}])[-1].get("reason", "")
        rec.update(
            state=state,
            reason=why,
            outcome="captured"
            if state in DONE_STATES
            else "captured, needs review"
            if state == "NEEDS_REVIEW"
            else "needs attention",
        )
        if state == "NEEDS_REVIEW":
            rec["reason"] = "; ".join((b.m.get("validation") or {}).get("blocking") or [])[:300]
        log(f"{title}: {state}" + (f" ({why})" if why else ""))
        if state == "PAUSED" and ("locked" in why.lower() or "asleep" in why.lower()):
            stop_reason = "the Mac was locked or asleep; the queue stopped"
        if state in DONE_STATES or state == "NEEDS_REVIEW":
            closer(win)
        rec["ended"] = now_iso()
    report = {
        "queue": q.get("name") or Path(queue_path).stem,
        "finished": now_iso(),
        "results": results,
        "stopped": stop_reason,
    }
    base = Path(queue_path).with_suffix("")
    atomic_write_json(Path(f"{base}-report.json"), report)
    lines = [f"# Queue {report['queue']}: report ({report['finished']})", ""]
    if stop_reason:
        lines += [f"**Stopped:** {stop_reason}", ""]
    lines += ["| Book | Outcome | State | Note |", "|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['title']} | {r['outcome']} | {r.get('state', '')} | {r.get('reason', '')} |")
    atomic_write_text(Path(f"{base}-report.md"), "\n".join(lines) + "\n")
    return report
