"""What to do next, in plain words, for a book in any state: printed by `run`, `resume` and `batch run`.

Each hint names the real files and a `bin/bookcap` command that is valid in that state, so the operator
never has to decode a pipeline state to know whether anything is left to do.
"""

from __future__ import annotations

from pathlib import Path

ARTIFACT_LABELS = (
    ("searchable_pdf", "PDF"),
    ("permanent_source", "kept source"),
    ("full_text_draft", "page-cited text"),
    ("summary_handoff_note", "summary hand-off note"),
)


def outputs(book) -> list[str]:
    """The book's finished files that exist on disk, labelled."""
    lines = []
    for key, label in ARTIFACT_LABELS:
        a = (book.m.get("artifacts") or {}).get(key)
        if a and Path(a["path"]).exists():
            lines.append(f"{label}: {a['path']}")
    return lines


def _last_error(book) -> str:
    """Why the book stopped at FAILED or SKIPPED: the last recorded failure, else the state change's reason."""
    failures = book.m.get("failures") or []
    if failures and failures[-1].get("error"):
        return str(failures[-1]["error"]).strip()
    return str((book.m.get("state_history") or [{}])[-1].get("reason") or "").strip()


def next_steps(
    book, state: str | None = None, batch: str | None = None, handoff: bool | None = None, busy: str = ""
) -> list[str]:
    """Lines to print after an operation left `book` in `state` (default: its current state). `handoff`: the
    summary hand-off setting now (None: not known); `busy`: why a BUSY book was not run."""
    st = state or book.state
    bid = book.book_id
    recovery = book.root / "RECOVERY.md"
    why = ((book.m.get("recovery") or {}).get("reason") or "").strip()
    if st in ("PDF_READY", "SUMMARY_PENDING"):
        return (
            ["converted: nothing more is needed"]
            + [f"  {x}" for x in outputs(book)]
            + [f"optional: check every page with `bin/bookcap qa {bid}`"]
            + (
                [
                    f"(SUMMARY_PENDING only means the optional summary stage has not run; "
                    f"`bin/bookcap produce {bid}` starts it)"
                ]
                if st == "SUMMARY_PENDING" and handoff is not False
                else [
                    "(SUMMARY_PENDING: the summary hand-off was on when this book was converted and is off now; "
                    f"`bin/bookcap run {bid}` takes it to PDF_READY and removes its hand-off files)"
                ]
                if st == "SUMMARY_PENDING"
                else []
            )
        )
    if st == "PAUSED":
        return [
            f"paused{': ' + why if why else ''}",
            f"read {recovery}, fix the cause it names, then `bin/bookcap resume {bid}`",
        ]
    if st == "FAILED":
        error = _last_error(book) or why
        where = recovery if recovery.exists() else book.events_path
        return [
            f"failed{': ' + error if error else ''}",
            f"read {where}; once the cause is fixed, `bin/bookcap resume {bid}`",
        ]
    if st == "NEEDS_REVIEW":
        return [
            f"needs your review: the checks found problems listed in {book.output_dir / 'validation.json'}",
            f"look at them (`bin/bookcap show {bid}`); fix one with `bin/bookcap redo {bid} --stage STAGE` "
            f'or `bin/bookcap redo-page`, or accept what you checked with `bin/bookcap accept {bid} --note "what you checked"`',
        ]
    if st == "SKIPPED":
        reason = _last_error(book) or why
        return [
            f"skipped{': ' + reason if reason else ''}",
            "nothing will be done with this source; register another copy if you have one",
        ]
    if st == "DEFERRED":
        return [
            "not started: free disk space was below limits.min_free_disk_gb",
            f"free some space, then `bin/bookcap batch run {batch}`"
            if batch
            else f"free some space, then `bin/bookcap run {bid}`",
        ]
    if st == "BUSY":
        return [
            f"not run: {busy or 'another bookcap process was working on this book'}",
            f"when it has finished, `bin/bookcap batch run {batch}`"
            if batch
            else f"when it has finished, `bin/bookcap run {bid}`",
        ]
    if st == "READY_FOR_APPROVAL":
        return [
            f"summary ready: read {book.root / 'production' / 'REVIEW.md'}",
            f'approve with `bin/bookcap approve {bid} --note "…"`',
        ]
    if st in ("APPROVED", "COMPLETE"):
        return ["approved" if st == "APPROVED" else "complete"] + [f"  {x}" for x in outputs(book)]
    return [f"in progress ({st}); `bin/bookcap run {bid}` continues it"]
