"""Batch queue.

A batch is a TOML file the operator writes and approves:

    [batch]
    name = "pilot-1"
    approved = true          # nothing runs without this line

    [[book]]
    source = "pdf"           # pdf | photos | apple_books
    path = "~/Books/Some Book.pdf"
    title = "Some Book"
    author = "A. Author"

`bookcap batch add` registers each book (duplicate sources are detected and
reused, never processed twice); `bookcap batch run` processes them:

* UI capture (Apple Books) runs one book at a time in the foreground, under a
  global GUI lock;
* everything after capture (OCR, PDF, validation) runs in a thread pool, with
  OCR processes bounded globally;
* transient failures retry with bounded exponential backoff; a book that keeps
  failing becomes FAILED and the batch continues;
* PAUSED / NEEDS_REVIEW books are left for the operator and listed in the report;
* books already PDF_READY / SUMMARY_PENDING / COMPLETE are skipped after their
  artifacts are re-hashed.
"""

from __future__ import annotations

import os
import random
import threading
import time
import tomllib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import library, ocr as ocr_mod
from .config import Config, require_bool
from .manifest import Book
from .pipeline import Pipeline
from .status import write_status
from .util import (
    BookcapError,
    LockBusy,
    TransientError,
    atomic_write_json,
    file_lock,
    now_iso,
    read_json,
)

DONE_STATES = {"PDF_READY", "SUMMARY_PENDING", "READY_FOR_APPROVAL", "APPROVED", "COMPLETE"}
HOLD_STATES = {"PAUSED", "NEEDS_REVIEW", "FAILED", "SKIPPED"}


def load_batch(path: Path) -> dict:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    if "batch" not in data or "book" not in data:
        raise BookcapError("a batch file needs a [batch] table and at least one [[book]]")
    return data


def job_to_source(job: dict) -> tuple[dict, dict, dict | None]:
    t = job.get("source")
    if t not in ("pdf", "epub", "photos", "apple_books"):
        raise BookcapError(f"unknown source '{t}' (use pdf, epub, photos or apple_books)")
    src = {"type": t, "title": job.get("title", ""), "author": job.get("author", "")}
    if t in ("pdf", "epub", "photos"):
        if not job.get("path"):
            raise BookcapError(f"{t} job needs a path")
        src["path"] = os.path.expanduser(job["path"])
    if t == "apple_books":
        if not src["title"]:
            raise BookcapError("apple_books job needs the title shown in the Books window")
        if job.get("window_title"):
            src["window_title"] = job["window_title"]
    opts = {
        k: job[k]
        for k in ("profile", "rtl", "start", "expected_printed_range", "order_file", "capture_dpi")
        if k in job
    }
    auth = None
    if "authorized" in job:
        note = job["authorized"]
        if not isinstance(note, str) or not note.strip():
            raise BookcapError(
                f"job '{src['title'] or src.get('path')}': authorized must be a quoted, non-empty "
                f'reason (for example: authorized = "the publisher permits a personal copy")'
            )
        auth = {"note": note.strip(), "recorded": now_iso()}
    rng = opts.get("expected_printed_range")
    if rng is not None:
        check_page_range(rng, "expected_printed_range")
    return src, opts, auth


def check_page_range(rng, name: str = "expected range") -> None:
    """A printed page range: two whole numbers, first >= 1, first <= last."""
    ok = (
        isinstance(rng, (list, tuple))
        and len(rng) == 2
        and all(isinstance(x, int) and not isinstance(x, bool) for x in rng)
        and 1 <= rng[0] <= rng[1]
    )
    if not ok:
        example = f"{name} 1 240" if name.startswith("--") else "[1, 240]"
        raise BookcapError(
            f"{name} must be two page numbers, first at least 1 and not after last (for example: {example})"
        )


def add_batch(cfg: Config, path: Path) -> dict:
    data = load_batch(path)
    approved = require_bool(path, "approved", data["batch"]["approved"]) if "approved" in data["batch"] else False
    name = data["batch"].get("name") or path.stem
    jobs = data["book"]
    if len(jobs) > cfg.limits.max_books_per_batch:
        raise BookcapError(
            f"batch has {len(jobs)} books; limit is {cfg.limits.max_books_per_batch} (limits.max_books_per_batch)"
        )
    added: list[str] = []
    existing: list[str] = []
    seen: set[str] = set()
    parsed = []
    for job in jobs:  # validate everything before registering anything
        src, opts, auth = job_to_source(job)
        if "path" in src and not Path(src["path"]).exists():
            raise BookcapError(f"source not found: {src['path']}")
        if src["type"] == "apple_books" and not auth:
            raise BookcapError(
                f"apple_books job '{src['title']}' needs authorized = \"<why this capture is permitted>\""
            )
        fp = library.fingerprint({**src, "path": str(Path(src["path"]).resolve())} if "path" in src else src)
        if fp in seen:
            raise BookcapError(f"duplicate job in the batch file: {src.get('title') or src.get('path')}")
        seen.add(fp)
        parsed.append((src, opts, auth))
    for src, opts, auth in parsed:
        b, created = library.register(cfg, src, opts, auth)
        (added if created else existing).append(b.book_id)
    # two `batch add`s at once: the second waits, then adds its batch to the first one's file
    with file_lock(cfg.queue_dir / "batches.lock", blocking=True):
        q = read_json(cfg.queue_dir / "batches.json", {"batches": {}})
        q["batches"][name] = {
            "file": str(path.resolve()),
            "books": added + existing,
            "approved": approved,
            "added": now_iso(),
        }
        atomic_write_json(cfg.queue_dir / "batches.json", q)
    return {"batch": name, "added": added, "already_registered": existing, "approved": q["batches"][name]["approved"]}


class Runner:
    def __init__(
        self,
        cfg: Config,
        log: Callable[[str], None] | None = None,
        driver_factory=None,
        sleep: Callable[[float], None] = time.sleep,
        until: str | None = None,
    ):
        self.cfg = cfg
        self.log = log or print
        self.driver_factory = driver_factory
        self.sleep = sleep
        self.until = until
        self.busy: dict[str, str] = {}  # book id -> why it was not run (BUSY)
        self._status_lock = threading.Lock()
        ocr_mod.GLOBAL_OCR_SLOTS = threading.BoundedSemaphore(max(1, cfg.limits.max_ocr_workers))

    def _status(self) -> None:
        with self._status_lock:
            write_status(self.cfg)

    def _with_retries(self, book: Book, fn: Callable[[], str]) -> str:
        L = self.cfg.limits
        attempt = 0
        t0 = time.monotonic()
        while True:
            try:
                st = fn()
                self._status()
                return st
            except LockBusy as e:
                # another bookcap process (a second batch run, a `run` in another terminal) is working on
                # this book, or is capturing another book on screen: report it, rather than stop the whole batch
                why = e.reason or "another bookcap process is working on it"
                self.busy[book.book_id] = why
                self.log(f"[{book.book_id}] busy: {why}; not run")
                return "BUSY"
            except TransientError as e:
                attempt += 1
                if attempt > L.max_retries or time.monotonic() - t0 > L.stage_timeout_s:
                    book.load()
                    book.fail("batch", f"transient error persisted after {attempt} attempts: {e}")
                    self._status()
                    return book.state
                backoff = min(L.backoff_max_s, L.backoff_base_s * 2 ** (attempt - 1)) * random.uniform(0.5, 1.0)
                book.load()
                book.record_retry("batch", attempt, str(e), backoff)
                book.unstick_stages()  # the failed stage runs again on the next attempt
                self.log(f"[{book.book_id}] transient error, retry {attempt}/{L.max_retries} in {backoff:.0f}s: {e}")
                self.sleep(backoff)

    def run(self, book_ids: list[str], approved: bool) -> dict:
        if not approved:
            raise BookcapError(
                "this batch is not approved: set `approved = true` in its [batch] table "
                "(or pass --approve) once you have reviewed it"
            )
        if len(book_ids) > self.cfg.limits.max_books_per_batch:
            raise BookcapError(f"{len(book_ids)} books exceed limits.max_books_per_batch")
        t0 = time.monotonic()
        books = [library.resolve(self.cfg, i) for i in book_ids]
        todo, skipped, done_before, held_before = [], [], [], {}
        for b in books:
            if b.state in DONE_STATES and (b.slimmed or self._artifacts_ok(b)):
                skipped.append(b.book_id)
                done_before.append(b.book_id)
            elif b.state in HOLD_STATES:
                skipped.append(b.book_id)
                held_before[b.book_id] = b.state
            else:
                todo.append(b)
        deferred: dict[str, str] = {}
        gui = [b for b in todo if b.m["source"]["type"] in ("apple_books", "sim") and not b.stage_done("acquire")]
        rest = [b for b in todo if b not in gui]
        results: dict[str, str] = {}
        self._status()
        with ThreadPoolExecutor(max_workers=max(1, min(2, len(todo)))) as pool:
            futures = {}
            for b in rest:
                futures[b.book_id] = pool.submit(self._process, b)
            for i, b in enumerate(gui):
                if self.cfg.disk_low():
                    self.log("disk space below minimum: not starting further captures")
                    for later in gui[i:]:
                        deferred[later.book_id] = "not started: free disk space below limits.min_free_disk_gb"
                    break
                self.log(f"[{b.book_id}] UI capture (foreground, one at a time)")
                st = self._with_retries(
                    b,
                    lambda b=b: Pipeline(self.cfg, b, self.log, self.driver_factory).run(  # type: ignore[misc]
                        until="CAPTURED_ONLY"
                    ),
                )
                if b.stage_done("acquire") and st not in HOLD_STATES:
                    futures[b.book_id] = pool.submit(self._process, b)
                else:
                    results[b.book_id] = st
            for bid, fut in futures.items():
                results[bid] = fut.result()
        self._status()
        # every requested book gets an outcome: where this run left it, or why it was not run
        outcome: dict[str, str] = {}
        for bid in book_ids:
            b = library.resolve(self.cfg, bid)
            if bid in deferred:
                outcome[bid] = "DEFERRED"
            elif bid in results:
                outcome[bid] = results[bid]
            elif bid in held_before:
                outcome[bid] = held_before[bid]
            else:
                outcome[bid] = b.state
        attention = sorted(bid for bid, st in outcome.items() if st in HOLD_STATES or st in ("DEFERRED", "BUSY"))
        report = {
            "finished": now_iso(),
            "elapsed_s": round(time.monotonic() - t0, 1),
            "results": results,
            "skipped_already_done_or_held": skipped,
            "already_done": done_before,
            "held_before_run": held_before,
            "deferred": deferred,
            "outcome": outcome,
            "needs_attention": attention,
            **({"busy": dict(self.busy)} if self.busy else {}),
        }
        atomic_write_json(self.cfg.queue_dir / "last_run.json", report)
        return report

    def _process(self, b: Book) -> str:
        return self._with_retries(b, lambda: Pipeline(self.cfg, b, self.log, self.driver_factory).run(until=self.until))

    @staticmethod
    def _artifacts_ok(b: Book) -> bool:
        from .util import sha256_file

        for a in b.m.get("artifacts", {}).values():
            p = Path(a["path"])
            if not p.exists() or sha256_file(p) != a["sha256"]:
                return False
        return True
