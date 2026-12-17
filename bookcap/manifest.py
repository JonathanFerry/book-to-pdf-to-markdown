"""Durable per-book processing manifest and state machine.

Layout of one book in the workspace:

    books/<book_id>/
      manifest.json      state, stage records, flags, artifacts (atomic rewrite)
      events.jsonl       append-only log of every transition and notable event
      captures.jsonl     append-only journal of committed screen captures (route C)
      lock               held by the process working on the book
      captures/          screen_000001.png …            (route C)
      pages/             page_0001.png …               (normalized page images)
      ocr/               page_0001.json …              (per-page OCR / text-layer JSON)
      review/            crops + tasks for multimodal review
      output/            searchable PDF, derived text, validation report
      RECOVERY.md        written whenever the book pauses
      drive_pdf.json     written by contrib/library/slim.py: the book was slimmed (see Book.slimmed)

States (per the operator brief):

    PENDING → CAPTURING → OCR → VALIDATING → PDF_READY → SUMMARY_PENDING → COMPLETE
    plus PAUSED, NEEDS_REVIEW, FAILED, SKIPPED

`CAPTURING` covers every acquisition route (GUI capture, photo import, PDF
analysis). A book only reaches PDF_READY when validation found no unresolved
completeness or quality problem; otherwise it stops at NEEDS_REVIEW with the
reasons listed, and a person decides.
"""

from __future__ import annotations

import os
import resource
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .util import (
    BookcapError,
    append_jsonl,
    atomic_write_json,
    atomic_write_text,
    file_lock,
    now_iso,
    read_json,
)

SCHEMA_VERSION = 1

STATES = [
    "PENDING",
    "CAPTURING",
    "OCR",
    "VALIDATING",
    "PDF_READY",
    "SUMMARY_PENDING",
    "READY_FOR_APPROVAL",
    "APPROVED",
    "COMPLETE",
    "PAUSED",
    "NEEDS_REVIEW",
    "FAILED",
    "SKIPPED",
]
PIPELINE = [
    "PENDING",
    "CAPTURING",
    "OCR",
    "VALIDATING",
    "PDF_READY",
    "SUMMARY_PENDING",
    "READY_FOR_APPROVAL",
    "APPROVED",
    "COMPLETE",
]
TERMINAL_OK = {"PDF_READY", "SUMMARY_PENDING", "READY_FOR_APPROVAL", "APPROVED", "COMPLETE"}
NEEDS_HUMAN = {"PAUSED", "NEEDS_REVIEW", "FAILED"}

# Legal transitions. Anything may move to PAUSED/FAILED/SKIPPED/NEEDS_REVIEW;
# leaving those requires an explicit operator command (resume/accept/redo).
_FORWARD = {
    "PENDING": {"CAPTURING"},
    "CAPTURING": {"OCR"},
    "OCR": {"VALIDATING"},
    "VALIDATING": {"PDF_READY"},
    "PDF_READY": {"SUMMARY_PENDING"},
    "SUMMARY_PENDING": {"READY_FOR_APPROVAL", "COMPLETE"},  # COMPLETE: a summary recorded from outside (legacy)
    "READY_FOR_APPROVAL": {"APPROVED"},
    "APPROVED": {"COMPLETE"},  # COMPLETE: both files uploaded and verified
    "COMPLETE": set(),
}
_ESCAPE = {"PAUSED", "FAILED", "SKIPPED", "NEEDS_REVIEW"}

# contrib/library/slim.py writes this file into a finished book's folder, naming the book's PDF on Drive, before
# it moves the book's working files (source copy, page images, OCR, local PDF) to the Mac Trash.
SLIM_MARKER = "drive_pdf.json"

STAGES = ["acquire", "ocr", "analyze", "pdf", "validate", "structure", "text", "summary"]
STAGE_STATE = {
    "acquire": "CAPTURING",
    "ocr": "OCR",
    "analyze": "OCR",
    "pdf": "VALIDATING",
    "validate": "VALIDATING",
    "structure": "VALIDATING",
    "text": "VALIDATING",
    "summary": "SUMMARY_PENDING",
}


class Book:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.manifest_path = self.root / "manifest.json"
        self.events_path = self.root / "events.jsonl"
        self.captures_journal = self.root / "captures.jsonl"
        self.lock_path = self.root / "lock"
        self._m: dict[str, Any] | None = None

    # ---------- paths
    @property
    def book_id(self) -> str:
        return self.m["book_id"]

    def d(self, name: str) -> Path:
        p = self.root / name
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def captures_dir(self) -> Path:
        return self.d("captures")

    @property
    def pages_dir(self) -> Path:
        return self.d("pages")

    @property
    def ocr_dir(self) -> Path:
        return self.d("ocr")

    @property
    def output_dir(self) -> Path:
        return self.d("output")

    @property
    def review_dir(self) -> Path:
        return self.d("review")

    @property
    def slimmed(self) -> bool:
        """slim.py moved this book's working files to the Trash: nothing can be rebuilt from what is left."""
        return (self.root / SLIM_MARKER).exists()

    # ---------- manifest io
    @classmethod
    def create(
        cls, root: Path, book_id: str, source: dict, options: dict | None = None, authorization: dict | None = None
    ) -> Book:
        root = Path(root)
        if (root / "manifest.json").exists():
            raise BookcapError(f"book already exists: {root}")
        root.mkdir(parents=True, exist_ok=True)
        b = cls(root)
        b._m = {
            "schema": SCHEMA_VERSION,
            "book_id": book_id,
            "created": now_iso(),
            "updated": now_iso(),
            "source": source,
            "options": options or {},
            "authorization": authorization,
            "state": "PENDING",
            "state_history": [{"state": "PENDING", "at": now_iso(), "reason": "created"}],
            "stages": {s: {"status": "pending", "attempts": 0} for s in STAGES},
            "suspects": [],
            "retries": [],
            "failures": [],
            "chapters": {"status": "unchecked"},
            "pdf": {"status": "pending"},
            "validation": {"status": "pending"},
            "artifacts": {},
            "resources": {"elapsed_s": 0.0, "cpu_s": 0.0, "disk_bytes": 0, "ai_tokens_est": 0},
            "recovery": None,
        }
        b.save()
        b.event("created", source_type=source.get("type"))
        return b

    @classmethod
    def open(cls, root: Path) -> Book:
        b = cls(root)
        if b.load() is None:
            raise BookcapError(f"no manifest at {root}")
        return b

    def load(self) -> dict | None:
        self._m = read_json(self.manifest_path)
        if self._m is not None and not isinstance(self._m, dict):
            self._m = None
            raise ValueError(f"{self.manifest_path} is not a JSON object")
        if self._m is not None and self._m.get("schema") != SCHEMA_VERSION:
            raise BookcapError(f"unsupported manifest schema {self._m.get('schema')} in {self.manifest_path}")
        return self._m

    @property
    def m(self) -> dict:
        if self._m is None:
            self.load()
        if self._m is None:
            raise BookcapError(f"manifest missing: {self.manifest_path}")
        return self._m

    def save(self) -> None:
        self.m["updated"] = now_iso()
        atomic_write_json(self.manifest_path, self.m)

    def event(self, event: str, **data: Any) -> None:
        rec = {"at": now_iso(), "event": event, **data}
        append_jsonl(self.events_path, rec)

    @contextmanager
    def locked(self) -> Iterator[Book]:
        with file_lock(self.lock_path):
            self.load()
            yield self

    # ---------- state machine
    @property
    def state(self) -> str:
        return self.m["state"]

    def transition(self, new: str, reason: str = "", force: bool = False) -> None:
        if new not in STATES:
            raise BookcapError(f"unknown state {new}")
        old = self.state
        if old == new:
            return
        allowed = _FORWARD.get(old, set()) | _ESCAPE
        if not force and new not in allowed:
            raise BookcapError(f"illegal transition {old} -> {new}")
        self.m["state"] = new
        self.m["state_history"].append({"state": new, "at": now_iso(), "reason": reason, "from": old})
        if old == "PAUSED" and new in PIPELINE:
            self.m["recovery"] = None
        self.save()
        self.event("state", old=old, new=new, reason=reason)

    def advance_to(self, target: str, reason: str = "") -> None:
        """Walk forward through the pipeline to `target` (each hop recorded)."""
        if target not in PIPELINE:
            raise BookcapError(f"{target} is not a pipeline state")
        cur = self.state
        if cur in PIPELINE and PIPELINE.index(cur) >= PIPELINE.index(target):
            return
        if cur not in PIPELINE:
            raise BookcapError(f"cannot advance from {cur}; resume or accept first")
        for st in PIPELINE[PIPELINE.index(cur) + 1 : PIPELINE.index(target) + 1]:
            self.transition(st, reason)

    def pause(self, reason: str, instructions: str, code: str = "paused") -> None:
        prev = self.m.get("recovery") or {}
        resume_state = self.state if self.state in PIPELINE else prev.get("resume_state", "PENDING")
        if self.state != "PAUSED":
            self.transition("PAUSED", reason)
        self.m["recovery"] = {
            "reason": reason,
            "instructions": instructions,
            "code": code,
            "at": now_iso(),
            "resume_state": resume_state,
        }
        self.save()
        atomic_write_text(self.root / "RECOVERY.md", _recovery_md(self, reason, instructions))

    def fail(self, stage: str, error: str) -> None:
        """Stop the book at FAILED: record the failure and write RECOVERY.md with the reason and what to do."""
        self.record_failure(stage, error)
        self.transition("FAILED", error)
        atomic_write_text(self.root / "RECOVERY.md", _failure_md(self, stage, error))

    def leave_hold(self, reason: str) -> str:
        """Operator resume/accept: return from PAUSED/FAILED/NEEDS_REVIEW to the
        pipeline state the book was in. Returns that state."""
        if self.state not in NEEDS_HUMAN:
            return self.state
        rec = self.m.get("recovery") or {}
        target = rec.get("resume_state")
        if not target:
            for h in reversed(self.m["state_history"]):
                if h["state"] in PIPELINE:
                    target = h["state"]
                    break
        target = target or "PENDING"
        self.transition(target, reason, force=True)
        with_path = self.root / "RECOVERY.md"
        if with_path.exists():
            with_path.rename(self.root / f"RECOVERY.resolved-{int(time.time())}.md")
        return target

    # ---------- stage bookkeeping
    def stage(self, name: str) -> dict:
        return self.m["stages"].setdefault(name, {"status": "pending", "attempts": 0})

    @contextmanager
    def running_stage(self, name: str) -> Iterator[dict]:
        st = self.stage(name)
        st["status"] = "running"
        st["attempts"] = st.get("attempts", 0) + 1
        st["started"] = now_iso()
        st.pop("error", None)
        self.save()
        self.event("stage_start", stage=name, attempt=st["attempts"])
        t0 = time.monotonic()
        r0 = resource.getrusage(resource.RUSAGE_CHILDREN)
        s0 = resource.getrusage(resource.RUSAGE_SELF)
        try:
            yield st
        except BaseException as e:
            st["status"] = "failed"
            st["error"] = f"{type(e).__name__}: {e}"
            raise
        else:
            st["status"] = "done"
        finally:
            r1 = resource.getrusage(resource.RUSAGE_CHILDREN)
            s1 = resource.getrusage(resource.RUSAGE_SELF)
            el = time.monotonic() - t0
            cpu = (r1.ru_utime + r1.ru_stime - r0.ru_utime - r0.ru_stime) + (
                s1.ru_utime + s1.ru_stime - s0.ru_utime - s0.ru_stime
            )
            st["finished"] = now_iso()
            st["elapsed_s"] = round(st.get("elapsed_s_total", 0) + el, 2)
            st["elapsed_s_total"] = st["elapsed_s"]
            st["cpu_s"] = round(st.get("cpu_s", 0) + cpu, 2)
            res = self.m["resources"]
            res["elapsed_s"] = round(res.get("elapsed_s", 0) + el, 2)
            res["cpu_s"] = round(res.get("cpu_s", 0) + cpu, 2)
            self.save()
            self.event("stage_end", stage=name, status=st["status"], elapsed_s=round(el, 2), error=st.get("error"))

    def stage_done(self, name: str) -> bool:
        return self.stage(name).get("status") == "done"

    def unstick_stages(self, statuses: tuple[str, ...] = ("running", "failed")) -> None:
        """Stages left `running` (a run that was stopped) or `failed` go back to pending, so the next run
        does them again. Saves the manifest."""
        for s in self.m["stages"].values():
            if s.get("status") in statuses:
                s["status"] = "pending"
        self.save()

    def reset_stage(self, name: str, cascade: bool = True) -> None:
        names = STAGES[STAGES.index(name) :] if cascade else [name]
        for n in names:
            self.m["stages"][n] = {"status": "pending", "attempts": 0}
        self.save()
        self.event("stage_reset", stages=names)

    # ---------- flags
    def suspect(self, kind: str, severity: str, detail: str, **where: Any) -> None:
        """Record a suspected problem. severity: info | warn | review | error."""
        rec = {"kind": kind, "severity": severity, "detail": detail, "at": now_iso(), **where}
        self.m["suspects"].append(rec)
        self.event("suspect", **rec)

    def clear_suspects(self, kinds: set[str] | None = None, stage: str | None = None) -> None:
        keep = []
        for s in self.m["suspects"]:
            if kinds is not None and s["kind"] not in kinds or stage is not None and s.get("stage") != stage:
                keep.append(s)
        self.m["suspects"] = keep

    def record_retry(self, stage: str, attempt: int, error: str, backoff_s: float) -> None:
        rec = {"stage": stage, "attempt": attempt, "error": error, "backoff_s": round(backoff_s, 1), "at": now_iso()}
        self.m["retries"].append(rec)
        self.save()
        self.event("retry", **rec)

    def record_failure(self, stage: str, error: str) -> None:
        rec = {"stage": stage, "error": error, "at": now_iso()}
        self.m["failures"].append(rec)
        self.save()

    def set_artifact(self, key: str, path: Path, sha256: str, **extra: Any) -> None:
        self.m["artifacts"][key] = {"path": str(path), "sha256": sha256, "bytes": os.path.getsize(path), **extra}
        self.save()


def drive_file_kind(name: str | None) -> str:
    """What a slimmed book's file on Drive is, from its name: an EPUB book keeps its EPUB, others a PDF."""
    return "EPUB" if (name or "").lower().endswith(".epub") else "PDF"


def slimmed_notice(book: Book) -> str:
    """Why bookcap leaves a slimmed book as it is, and how to work on it again."""
    try:
        rec = read_json(book.root / SLIM_MARKER, {})
    except (OSError, ValueError):  # the marker alone says the book was slimmed; its details are optional
        rec = {}
    name = rec.get("name") if isinstance(rec, dict) else None
    folder = rec.get("folder") if isinstance(rec, dict) else None
    where = f" as {name}" + (f" in {folder}" if folder else "") if name else ""
    return (
        f"{book.book_id} was slimmed: its {drive_file_kind(name)} is on Drive{where}, and its working files "
        f"(source copy, page images, OCR, local copy) went to the Mac Trash, so bookcap leaves it as it is ({book.state}). "
        f"To work on it again, put those files back from the Trash (Finder: Put Back), delete "
        f"{book.root / SLIM_MARKER} and run the command again; or move the folder {book.root} out of the "
        f"books folder and add the source again."
    )


def refuse_if_slimmed(book: Book) -> None:
    """Stop a command that would reset or rebuild a slimmed book, before it changes anything."""
    if book.slimmed:
        raise BookcapError(slimmed_notice(book))


def _recovery_md(book: Book, reason: str, instructions: str) -> str:
    return (
        f"# Paused: {book.m['source'].get('title') or book.book_id}\n\n"
        f"- Book id: `{book.book_id}`\n"
        f"- Paused at: {now_iso()}\n"
        f"- Reason: {reason}\n\n"
        f"## What to do\n\n{instructions}\n\n"
        f"Then run:\n\n```bash\nbin/bookcap resume {book.book_id}\n```\n\n"
        "Nothing already captured is lost: the manifest and captures journal record every committed step.\n"
    )


def _failure_md(book: Book, stage: str, error: str) -> str:
    bid = book.book_id
    redo = (
        f"- If the same stage fails again on a damaged working file, start that stage over:\n"
        f"  `bin/bookcap redo {bid} --stage {stage}` (finished earlier stages are kept).\n"
        if stage in STAGES and stage != "acquire"
        else ""
    )
    return (
        f"# Failed: {book.m['source'].get('title') or bid}\n\n"
        f"- Book id: `{bid}`\n"
        f"- Failed at: {now_iso()}\n"
        f"- Stage: {stage}\n"
        f"- Reason: {error}\n\n"
        "## What to do\n\n"
        "- Fix the cause the reason names: a missing tool (`bin/bookcap doctor` lists what is needed), a source file\n"
        "  that moved or changed, a full disk.\n"
        f"- The full error, with the traceback, is the last `traceback` entry in `{book.events_path}`.\n"
        f"{redo}\n"
        f"Then run:\n\n```bash\nbin/bookcap resume {bid}\n```\n\n"
        "`resume` retries the stage that failed. Stages that finished before it are kept.\n"
    )
