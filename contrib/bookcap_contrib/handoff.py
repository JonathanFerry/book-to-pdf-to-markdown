"""The optional summary hand-off to a summary framework (config.toml `summary_framework_dir`, default
<workspace>/summary-framework). Off unless config.toml says `summary_handoff = true`.

bookcap does not summarize. With the hand-off on, every converted book gets a hand-off the framework's
WORKFLOW.md can start from (step 1 "Source" is satisfied; step 2 can begin from the derived text) and ends at
SUMMARY_PENDING; `bin/bookcap summary record` records the summary when the framework reports it done. It never
reads, passes on or modifies highlight notes.
"""

from __future__ import annotations

from pathlib import Path

from bookcap.manifest import TERMINAL_OK
from bookcap.util import BookcapError, atomic_write_json, atomic_write_text, now_iso, sha256_file


def prepare_handoff(pl) -> Path:
    b = pl.book
    title, author = pl.title_author()
    fw = pl.cfg.summary_framework_dir
    arts = b.m["artifacts"]
    handoff = {
        "prepared": now_iso(),
        "book_id": b.book_id,
        "title": title,
        "author": author,
        "permanent_source": arts.get("searchable_pdf") or arts.get("permanent_source"),
        "derived_full_text_draft": arts.get("full_text_draft"),
        "source_type_for_framework": {"pdf": "pdf_text_layer", "photos": "ocr", "capture": "capture", "epub": "epub"}[
            pl.pages_index()["route"]
        ],
        "validation": b.m["validation"],
        "review_queue": str(b.review_dir / "tasks.json"),
        "framework_dir": str(fw),
        "framework_present": (fw / "WORKFLOW.md").exists(),
        "rules": [
            "Use the complete source text only; never highlight notes ('Markdown: …').",
            "Do not upload anything to Google Drive without the operator's approval.",
            "The framework's files are changed only with the operator's approval.",
        ],
    }
    work = b.d("work") / "handoff"
    work.mkdir(exist_ok=True)
    atomic_write_json(work / "summary-handoff.json", handoff)
    atomic_write_text(
        work / "SUMMARY_HANDOFF.md",
        f"# Summary handoff: {title}\n\n"
        f"- Permanent source (PDF or EPUB): `{(arts.get('searchable_pdf') or arts.get('permanent_source') or {}).get('path')}`\n"
        f"- Derived full-text draft (input to framework step 2): `{(arts.get('full_text_draft') or {}).get('path')}`\n"
        f"- Validation: {b.m['validation'].get('status')} (completeness {b.m['validation'].get('completeness')})\n"
        f"- Review queue: `{b.review_dir / 'tasks.json'}`\n\n"
        f"Next: follow `{fw / 'WORKFLOW.md'}` from step 2. When the framework's summary is approved, record it with\n\n"
        f'```bash\nbin/bookcap summary record {b.book_id} --summary "<path to the approved summary>"\n```\n',
    )
    # placed in output/ as the book's files (a changed or foreign file there is left, and these go beside it)
    pl._place_artifact(work / "SUMMARY_HANDOFF.md", "summary_handoff_note")
    return pl._place_artifact(work / "summary-handoff.json", "summary_handoff")


def record_summary(book, summary_path: Path, status: str = "production") -> None:
    """Record a finished book's approved summary (its absolute path and digest). Takes the book's lock, so a
    `run` or `redo` on the book can't overwrite the record; refuses a book that is not finished."""
    p = Path(summary_path).expanduser().resolve()
    if not p.exists():
        raise BookcapError(f"summary not found: {p}")
    text = p.read_text(encoding="utf-8", errors="replace")
    if "doc_type: book_summary" not in text[:2000]:
        raise BookcapError("that file is not a summary-framework summary (no 'doc_type: book_summary' front matter)")
    with book.locked():
        if book.state not in TERMINAL_OK:
            raise BookcapError(
                f"{book.book_id} is {book.state}, not finished: a summary is recorded once its conversion is done"
            )
        book.m["summary"] = {"path": str(p), "sha256": sha256_file(p), "status": status, "recorded": now_iso()}
        book.save()
        if book.state == "SUMMARY_PENDING":
            book.transition("COMPLETE", "summary recorded")
