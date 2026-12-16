"""Synthetic fixtures for the summary-production tests: an invented two-chapter book in source-text form,
a three-level summary of it that passes the mechanical checks, and a fake `claude` CLI that plays the
writer, validator, corrector and rechecker. No real book content."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

CH1 = [
    (
        "1",
        "The garden study followed 48 volunteers for 12 weeks while each tended one small plot every morning. "
        "Volunteers who kept a written log of their watering were far more likely to keep going than those who did not. "
        "The author reads this as evidence that tiny visible records make a habit easier to sustain over time. ",
    ),
    (
        "2",
        "A record works, the author argues, because it turns an invisible effort into something a person can see and count. "
        "Seeing the count grow gives a small reward each day, and that reward pulls the person back the next morning. "
        "The author warns that a record may become a chore if it asks for more than a minute of attention. ",
    ),
]
CH2 = [
    (
        "3",
        "Large changes, the second chapter claims, rarely begin as large changes; they grow from small steps that were kept. "
        "The author describes a bakery that added one new loaf each month until its menu had doubled in two years. "
        "Not every leap can be broken into steps, the author concedes, and some decisions must be taken whole. ",
    ),
    (
        "4",
        "The method the author offers has three parts: name the smallest useful step, attach it to an existing routine, "
        "and record each day it happens. "
        "The author ends by urging readers to start today with one step so small that skipping it would feel silly. ",
    ),
]


def source_text(pdf_sha: str) -> str:
    body = [
        "# Test Book by Tess Author",
        "",
        "*Conventions of this test file.*",
        "",
        "⟦PDF 1⟧",
        "",
        "## Front matter",
        "",
        "Test Book. Copyright 2020 by Tess Author.",
        "",
    ]
    pdf = 2
    for title, pages in (("Chapter 1: Small Steps", CH1), ("Chapter 2: Big Leaps", CH2)):
        for i, (printed, text) in enumerate(pages):
            body.append(f"⟦PDF {pdf} · p. {printed}⟧")
            body.append("")
            if i == 0:
                body += [f"## {title}", ""]
            body += [text * 3, ""]
            pdf += 1
    body += ["## Transcription notes", "", "- Invented test text.", ""]
    fm = [
        "---",
        "doc_type: book_full_text",
        "derived: true",
        'title: "Test Book"',
        'author: "Tess Author"',
        'published: "2020"',
        'edition: "Test Press, 2020"',
        'isbn: ""',
        'category: "Testing"',
        'read: "2026-01-01"',
        'book_id: "test-book"',
        'source_file: "Test Book by Tess Author.pdf"',
        f'source_sha256: "{pdf_sha}"',
        'source: "test"',
        "source_type: pdf_text_layer",
        "location_scheme: printed_page",
        'structure: "contents_page, 3 divisions, 3 confirmed"',
        "extracted: 2026-11-23",
        'method: "test"',
        "extraction_status: unverified",
        "open_issues: 0",
        'framework: "summary-framework 3.0"',
        "---",
        "",
    ]
    return "\n".join(fm) + "\n".join(body)


SUMMARY_BODY = """
# Test Book — Summary

*Tess Author, 2020 (Test Press, 2020). Page citations are to the printed pages of `Test Book by Tess Author.pdf`.*

## Level 1: Quick Refresher

**Thesis.** Durable change comes from small, recorded steps attached to routines, not from dramatic resolutions (Ch. 1).

**Key ideas.**
- **Visible record**: writing down each repetition makes effort countable and rewarding (Ch. 1).
- **Step method**: shrink the action, anchor it to a routine, log it (Ch. 2).

**What the book concludes.** Big transformations are mostly accumulations of kept small steps, though some choices cannot be split.

**Most useful takeaways.**
1. Keep a one-minute log of the habit.
2. Begin today with a step too small to skip.

## Level 2: Conceptual Overview

### The argument
The book links two claims: records sustain habits, and sustained small habits add up to large change (pp. 1-4).

### Essential concepts and distinctions
A visible record differs from a goal because it counts what was done rather than what is hoped for (p. 2).

### The evidence
A twelve-week gardening study and a growing bakery menu illustrate the two claims (pp. 1, 3).

### Putting it into practice
The three-part step method turns the argument into a daily routine (p. 4).

### Caveats and limits
Logging can turn into a burden, and some decisions cannot be broken down (pp. 2-3).

### How the parts connect
*Interpretation:* the record of chapter one is also the third part of the method in chapter two (pp. 2, 4).

## Level 3: Chapter-by-Chapter Reference

### Chapter 1: Small Steps

**Argument.** Keeping a log of a habit raises the chance of continuing it, because the log makes effort visible and gives a daily reward (pp. 1-2).

**Evidence.**
- **Garden study** (study): 48 volunteers were followed for 12 weeks; those who logged their watering kept going more often (p. 1).

**Qualifications.** A log that takes more than about a minute may become a chore (p. 2).

### Chapter 2: Big Leaps

**Argument.** Large changes usually grow out of small kept steps rather than starting large (p. 3).

**Evidence.**
- **Bakery** (case): one new loaf a month doubled the menu in two years (p. 3).

**Qualifications.** Some decisions cannot be split into steps and must be made whole (p. 3).

**Methods.**

#### Step method (p. 4)
Purpose: start a habit that lasts.
1. **Smallest step**: name the least useful action (p. 4).
2. **Anchor**: attach it to an existing routine (p. 4).
3. **Record**: log each day it happens (p. 4).

### Closing argument

1. **Recap** (p. 4): small steps, anchored and recorded, make change last.
2. **The charge** (p. 4): start today with a tiny step.
3. **The last word** (p. 4): a step so small that skipping it would feel silly.

*Rests on:* step 1 rests on Chapter 1 (pp. 1-2).

## Index of Concepts and Methods

| Term | Kind | Chapter | Pages |
|---|---|---|---|
| Visible record | concept | Chapter 1 | 2 |
| Step method | framework | Chapter 2 | 4 |
"""


def summary_text(source_sha: str = "", pdf_sha: str = "") -> str:
    fm = [
        "---",
        "doc_type: book_summary",
        "format: three-level",
        'title: "Test Book"',
        'author: "Tess Author"',
        'published: "2020"',
        'edition: "Test Press, 2020"',
        'category: "Testing"',
        "topics: [habits, change]",
        'genre: "practical self-help"',
        'read: "2026-01-01"',
        "processed: 2026-11-23",
        "book_id: test-book",
        'source_file: "Test Book by Tess Author.pdf"',
        f'source_sha256: "{pdf_sha}"',
        f'source_text_sha256: "{source_sha}"',
        "location_scheme: printed_page",
        'summary_policy: "3.0"',
        "extraction_status: verified",
        "validation_status: incomplete",
        "validation_rounds: 0",
        "accepted_issues: 0",
        "---",
    ]
    return "\n".join(fm) + "\n" + SUMMARY_BODY


ANALYSIS = """# Analysis: Test Book

## Chapter 1: Small Steps
| ID | Tier | Type | Item | Pages |
|---|---|---|---|---|
| C1-01 | L | claim | Logging volunteers continued watering more often | 1 |

## Chapter 2: Big Leaps
| ID | Tier | Type | Item | Pages |
|---|---|---|---|---|
| C2-01 | L | framework | Step method: 3 steps | 4 |
"""

FAKE_CLI = r"""#!/usr/bin/env python3
import json, os, re, sys
from pathlib import Path
argv = sys.argv[1:]
prompt = argv[argv.index("-p") + 1]
task = Path(re.search(r"task file (\S+TASK\.md)", prompt).group(1))
root = task.parent
out = root / "out"
out.mkdir(exist_ok=True)
brief = task.read_text(encoding="utf-8").splitlines()[0]
mode = os.environ.get("FAKE_MODE", "")
calls = Path(os.environ["FAKE_STATE"]) / "calls.jsonl"
with open(calls, "a") as f:
    f.write(json.dumps({"brief": brief, "cwd": os.getcwd(), "argv": argv[2:]}) + "\n")
fx = Path(os.environ["FAKE_STATE"])
def summary_name():
    return re.search(r"`([^`]*Summary - [^`]+\.md)`", task.read_text(encoding="utf-8")).group(1).split("/")[-1]
if "not-logged-in" in mode:
    print(json.dumps({"type": "result", "is_error": True, "result": "Failed to authenticate: OAuth session expired"}))
    sys.exit(1)
if brief.startswith("# Task: write"):
    (out / "analysis.md").write_text((fx / "analysis.md").read_text())
    (out / summary_name()).write_text((fx / "summary.md").read_text())
    (out / "writer_report.json").write_text(json.dumps({"check_fails": 0}))
elif brief.startswith("# Task: independent review"):
    marker = fx / "validate_failed_once"
    if "fail-validate-once" in mode and not marker.exists():
        marker.write_text("x")
        print(json.dumps({"type": "result", "is_error": False, "result": "stopped early", "num_turns": 2,
                          "total_cost_usd": 0.5, "usage": {"input_tokens": 10, "output_tokens": 5}}))
        sys.exit(0)
    issues = [{"id": "V1", "severity": "minor", "category": "qualification", "location": "Level 3 > Chapter 1",
               "summary_text": "may become a chore", "book_says": "may become a chore", "pages": "p. 2",
               "suggested_fix": "keep the hedge"}]
    if "significant" in mode:
        issues.append({"id": "V2", "severity": "significant", "category": "omission", "location": "Chapter 2",
                       "summary_text": "", "book_says": "x", "pages": "p. 3", "suggested_fix": "add it"})
    (out / "validation.json").write_text(json.dumps({"issues": issues,
        "chapters": {"Chapter 1: Small Steps": "ok", "Chapter 2: Big Leaps": "thin: missing crucial reasoning" if "thin-chapter" in mode else "ok"}, "citations_checked": 20,
        "citations_wrong": 0, "overall": "sound"}))
elif brief.startswith("# Task: targeted corrections"):
    s = out / summary_name()
    t = s.read_text()
    s.write_text(t.replace("may become a chore", "may become a chore for some people") if "round 2" not in brief
                 else t.replace("must be made whole", "must, the author concedes, be made whole"))
    dec = [{"finding": "V1", "decision": "fixed", "reason": "hedge kept", "correction": "added scope"}]
    if "significant" in mode and "leave-open" not in mode:
        dec.append({"finding": "V2", "decision": "fixed", "reason": "added", "correction": "added"})
    (out / "corrections.json").write_text(json.dumps({"round": 1, "decisions": dec}))
elif brief.startswith("# Task: check the corrected"):
    probs = []
    if "recheck-minor" in mode and "(round 1)" in brief:
        probs = [{"id": "R1", "severity": "minor", "location": "Chapter 2", "suggested_fix": "restore a hedge"}]
    chapters = ["chapter 2 big leaps"] if "verify-chapter-loosely" in mode else []
    (out / "recheck.json").write_text(json.dumps({"passages_checked": 1, "problems": probs,
        "verified_fixes": ["V1"], "chapters_verified": chapters}))
# a transcript where the real CLI keeps one: the files this run read and wrote (see agents.audit_transcript)
import uuid
sid = str(uuid.uuid4())
if "no-transcript" not in mode:
    tr = Path(os.environ["BOOKCAP_CLAUDE_PROJECTS"]) / "fake-project" / f"{sid}.jsonl"
    tr.parent.mkdir(parents=True, exist_ok=True)
    uses = [{"type": "tool_use", "name": "Read", "input": {"file_path": str(task)}}]
    uses += [{"type": "tool_use", "name": "Write", "input": {"file_path": str(f)}} for f in sorted(out.rglob("*")) if f.is_file()]
    if "out-of-scope" in mode:
        uses.append({"type": "tool_use", "name": "Read", "input": {"file_path": "/Users/someone/another-book.md"}})
    lines = [{"type": "user", "cwd": os.getcwd(), "sessionId": sid, "message": {"role": "user", "content": prompt}}]
    lines += [{"type": "assistant", "cwd": os.getcwd(), "sessionId": sid, "message": {"content": [u]}} for u in uses]
    tr.write_text("".join(json.dumps(x) + "\n" for x in lines))
print(json.dumps({"type": "result", "is_error": False, "result": "done", "num_turns": 7, "session_id": sid,
                  "total_cost_usd": 2.25, "duration_ms": 1000,
                  "usage": {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 1000,
                            "cache_creation_input_tokens": 200}}))
"""


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def make_book(cfg, tmp: Path):
    """A SUMMARY_PENDING book with a permanent 'PDF', a derived source text and a resolved structure."""
    from bookcap.manifest import Book

    root = cfg.books_dir / "test-book"
    b = Book.create(
        root,
        "test-book",
        {
            "type": "pdf",
            "title": "Test Book",
            "author": "Tess Author",
            "path": str(tmp / "orig.pdf"),
            "fingerprint": "f" * 64,
        },
    )
    out = b.output_dir
    out.mkdir(parents=True, exist_ok=True)
    pdf = out / "Test Book by Tess Author.pdf"
    pdf.write_bytes(b"%PDF-1.4 invented test bytes\n")
    src = out / "Full Text draft - Test Book by Tess Author.md"
    src.write_text(source_text(sha(pdf)), encoding="utf-8")
    (out / "structure.json").write_text(
        json.dumps({"method": "contents_page", "ok": True, "divisions": [{}, {}, {}], "problems": []})
    )
    b.set_artifact("searchable_pdf", pdf, sha(pdf))
    b.set_artifact("full_text_draft", src, sha(src), derived=True)
    b.m["validation"] = {"status": "PDF_READY", "completeness": "verified"}
    b.transition("SUMMARY_PENDING", "test fixture", force=True)
    b.save()
    return b


def install_fake_cli(tmp: Path) -> Path:
    state = tmp / "fake"
    state.mkdir(exist_ok=True)
    (state / "summary.md").write_text(summary_text(), encoding="utf-8")
    (state / "analysis.md").write_text(ANALYSIS, encoding="utf-8")
    exe = state / "claude"
    exe.write_text(FAKE_CLI, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    os.environ["BOOKCAP_CLAUDE"] = str(exe)
    os.environ["FAKE_STATE"] = str(state)
    os.environ["BOOKCAP_CLAUDE_PROJECTS"] = str(state / "projects")
    return state


def framework_dir(tmp: Path) -> Path:
    fw = tmp / "framework"
    fw.mkdir(exist_ok=True)
    (fw / "SUMMARY_POLICY.md").write_text("# Policy (test)\n")
    (fw / "SUMMARY_TEMPLATE.md").write_text("# Template (test)\n")
    (fw / "WORKFLOW.md").write_text("# Workflow (test)\n")
    return fw
