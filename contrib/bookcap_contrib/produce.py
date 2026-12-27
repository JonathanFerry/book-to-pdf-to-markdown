"""Production: from a validated permanent source to an approved three-level summary (summary-framework 3.2).

Stages (QUALITY_CONTROL.md, overview), each checkpointed in the manifest under ``production``:

    source     source gate: completeness evidence, structure, text checks, metadata → locked source text
    write      one writer agent: chapter analysis, then the three-level summary (draft kept read-only)
    check      mechanical checks (check_summary.py)
    validate   one fresh validator agent: source-grounded findings, no fixes
    correct-N  one corrector agent: verifies each finding against the book, targeted edits, log, diff
    recheck-N  one short agent: every changed passage against the book (N ≤ 2; a second round only for a
               significant recheck problem)
    decide     status by rule → READY_FOR_APPROVAL, or NEEDS_REVIEW with reasons

Every stage is idempotent: rerunning skips finished stages, adopts outputs an interrupted agent completed,
and relaunches an agent at most ``max_agent_attempts`` times. Nothing here uploads; approval is a separate
operator command (`bookcap approve`). Highlight notes are never read.
"""

from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import bookcap
from bookcap.util import (
    BookcapError,
    atomic_write_json,
    atomic_write_text,
    now_iso,
    read_json,
    read_jsonl,
    sha256_file,
    word_chars,
)

from .agents import AgentFailed, AwaitingAgent, NeedsAudit, Task, checker_command, run_task

FW = Path(__file__).resolve().parent / "fwtools"  # the summary checkers
CORE_FW = Path(bookcap.__file__).resolve().parent / "fwtools"  # check_fulltext (the Markdown text check)
BLOCKING_ISSUES = ("missing-page", "order-uncertain", "unreadable", "figure-not-represented")
MAX_ROUNDS = 2


def run_tool(script: str, args: Sequence[str | Path], out_json: Path) -> dict:
    """Run a framework checker (stdlib only, isolated interpreter) and return its JSON report."""
    r = subprocess.run(
        [
            sys.executable,
            "-I",
            str((CORE_FW if (CORE_FW / script).exists() else FW) / script),
            *map(str, args),
            "--json",
            str(out_json),
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    if not out_json.exists():
        raise BookcapError(f"{script} produced no report: {(r.stderr or r.stdout)[-400:]}")
    rep = json.loads(out_json.read_text(encoding="utf-8"))
    rep["exit"] = r.returncode
    return rep


def fm_split(text: str) -> tuple[str, str]:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return (m.group(1), text[m.end() :]) if m else ("", text)


def fm_set(text: str, values: dict) -> str:
    """Set front-matter keys (adding missing ones), keeping order and comments of the rest."""
    head, body = fm_split(text)
    lines = head.split("\n") if head else []
    seen = set()
    for i, line in enumerate(lines):
        m = re.match(r"^([A-Za-z_][\w-]*):", line)
        if m and m.group(1) in values:
            k = m.group(1)
            lines[i] = f"{k}: {yaml_value(values[k])}"
            seen.add(k)
    lines += [f"{k}: {yaml_value(v)}" for k, v in values.items() if k not in seen]
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def fm_get(text: str) -> dict:
    head, _ = fm_split(text)
    out = {}
    for line in head.split("\n"):
        m = re.match(r'^([A-Za-z_][\w-]*):\s*"?(.*?)"?\s*(?:#.*)?$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def yaml_value(v) -> str:
    if isinstance(v, list):
        return "[" + ", ".join(v) + "]"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    s = str(v)
    if re.fullmatch(r"[A-Za-z0-9_.-]+", s) and not re.fullmatch(r"\d{4}|\d+\.\d+", s):
        return s
    return '"' + s.replace('"', "'") + '"'


FICTION_NOTE = (
    "\n**This book is fiction.** `SUMMARY_FICTION.md` (in the inputs) is the fiction variant. Where it names a rule "
    "or a layout, it replaces the one in the policy and template: the Level 1 labels, the Level 2 sub-headings, Level 3 "
    "sections led by **Events.**, `### The ending` in place of the Closing argument, and the Index of Characters, "
    "Places and Themes. Everything else stands.\n"
)


class Producer:
    def __init__(self, cfg, book, backend: str = "session", log=print):
        from bookcap.pipeline import Pipeline

        self.cfg, self.book, self.backend, self.log = cfg, book, backend, log
        self.pl = Pipeline(cfg, book, log=log)
        self.p = book.root / "production"
        self.qc = self.p / "qc"
        self.ledger = self.p / "costs.jsonl"

    # ------------------------------------------------------------------ names and records
    @property
    def pm(self) -> dict:
        return self.book.m.setdefault("production", {"stages": {}, "round": 0})

    def st(self, name: str) -> dict:
        return self.pm["stages"].setdefault(name, {"status": "pending", "attempts": 0})

    def display_name(self) -> str:
        t, a = self.pl.title_author()
        return f"{t} by {a}" if a else t

    @property
    def summary_name(self) -> str:
        return "Summary - " + self.pl.artifact_name(".md")

    @property
    def source_name(self) -> str:
        return "Source Text - " + self.pl.artifact_name(".md")

    @property
    def summary(self) -> Path:
        return self.p / self.summary_name

    @property
    def source_text(self) -> Path:
        return self.p / "source" / self.source_name

    def permanent(self) -> dict:
        arts = self.book.m["artifacts"]
        return arts.get("searchable_pdf") or arts.get("permanent_source") or {}

    def done(self, name: str, **info) -> None:
        s = self.st(name)
        s.update(status="done", finished=now_iso(), **info)
        self.book.save()
        self.book.event("production_stage", stage=name, status="done")

    def hold(self, reason: str, instructions: str) -> str:
        b = self.book
        self.pm["hold"] = {"reason": reason, "instructions": instructions, "at": now_iso()}
        b.transition("NEEDS_REVIEW", reason)
        atomic_write_text(
            b.root / "RECOVERY.md",
            f"# Needs review: {b.book_id}\n\n**Why:** {reason}\n\n**What to do:** {instructions}\n",
        )
        self.log(f"NEEDS_REVIEW: {reason}")
        return b.state

    # ------------------------------------------------------------------ run
    def run(self, until: str = "READY_FOR_APPROVAL") -> str:
        b = self.book
        if b.state in ("PDF_READY", "VALIDATING", "PENDING", "CAPTURING", "OCR"):
            self.pl.run(until="SUMMARY_PENDING")
            b.load()
        if b.state not in ("SUMMARY_PENDING",):
            return b.state
        with b.locked():
            self.p.mkdir(exist_ok=True)
            self.qc.mkdir(exist_ok=True)
            for _name, s in self.pm["stages"].items():
                if s.get("status") == "running":  # a previous process died here
                    s["status"] = "interrupted"
            b.save()
            try:
                if self.stage_source() != "ok":
                    return b.state
                if until == "source":
                    return "SOURCE_OK"
                self.stage_write()
                if self.st("check").get("status") != "done":
                    rep = self.stage_check("check")
                    self.done("check", fails=len(rep["fails"]), warns=len(rep["warns"]))
                if until == "write":
                    return "WRITTEN"
                self.stage_validate()
                for r in self.all_rounds():
                    changed = self.stage_correct(r)
                    if not changed:
                        break
                    problems = self.stage_recheck(r)
                    # a second (final) round fixes what the recheck found; readability-only notes don't need one
                    if not any(p.get("severity") in ("significant", "minor", "citation") for p in problems):
                        break
                for r in self.extra_rounds():  # operator/audit findings rounds (--add-findings)
                    if self.stage_correct(r):
                        self.stage_recheck(r)
                return self.stage_decide()
            except AwaitingAgent as e:
                self.pm["awaiting"] = {"stage": e.stage, "prompt": str(e.prompt_file), "at": now_iso()}
                b.save()
                self.log(
                    f"AWAITING AGENT: {e.stage} — run the prompt in {e.prompt_file}, then rerun `bookcap produce {b.book_id}`"
                )
                return f"AWAITING_AGENT:{e.stage}"

    # ------------------------------------------------------------------ source gate
    def stage_source(self) -> str:
        b, s = self.book, self.st("source")
        draft = b.m["artifacts"].get("full_text_draft")
        if not draft:
            return self.hold("no source text has been derived", "Run `bin/bookcap run` to finish the source stages.")
        struct = read_json(b.output_dir / "structure.json") or {}
        if (
            s.get("status") == "done"
            and s.get("draft_sha256") == draft["sha256"]
            and self.source_text.exists()
            and sha256_file(self.source_text) == s.get("sha256")
        ):
            return "ok"
        if s.get("status") == "done" and self.st("write").get("status") == "done":
            return self.hold(
                "the source text changed after the summary was written",
                "Check why the source changed. To summarize the new text, run `bookcap produce <book> --redo write`; "
                "to keep the old one, restore it.",
            )
        s.update(status="running", attempts=s.get("attempts", 0) + 1, started=now_iso())
        b.save()
        problems, notes = [], []
        val = b.m.get("validation", {})
        if val.get("status") != "PDF_READY":
            problems.append(f"source validation is {val.get('status')} (completeness {val.get('completeness')})")
        if struct.get("method") not in ("epub_headings",) and not struct.get("ok"):
            problems.append(
                "chapter structure unresolved: " + "; ".join(struct.get("problems", ["structure.json missing"]))
            )
        rep = run_tool("check_fulltext.py", [draft["path"]], self.qc / "source_check.json")
        for f in rep.get("fails", []):
            # a jump in the printed page numbers ("pages 18-19 missing") is no missing page when validation
            # proved every screen of the capture follows the last: the book's own numbering skips
            if val.get("completeness") == "verified" and re.match(r"markers: pages \d+-\d+ missing between", f):
                notes.append(f"printed page numbers skip ({f.split(' (')[0][9:]}); completeness proven by capture")
                continue
            problems.append(f"check_fulltext: {f}")
        text = Path(draft["path"]).read_text(encoding="utf-8")
        issues = re.findall(r"⟦issue: ([a-z-]+):", fm_split(text)[1].split("\n## Transcription notes")[0])
        blocking = [i for i in issues if i in BLOCKING_ISSUES]
        if blocking:
            problems.append(f"{len(blocking)} blocking source issue(s): {', '.join(sorted(set(blocking)))}")
        status = "verified" if not issues else ("verified_with_issues" if not blocking else "unverified")
        if issues:
            notes.append(f"{len(issues)} open issue marker(s): {', '.join(sorted(set(issues)))}")
        if problems:
            s.update(status="failed", problems=problems)
            b.save()
            return self.hold(
                "source gate: " + "; ".join(problems[:4]),
                "Resolve the source problems (review queue, `bookcap structure set`, or a better source), "
                "then run `bookcap produce` again.",
            )
        self.source_text.parent.mkdir(parents=True, exist_ok=True)
        locked = fm_set(text, {"extraction_status": status, "open_issues": len(issues)})
        if self.source_text.exists():
            self.source_text.chmod(0o644)
        atomic_write_text(self.source_text, locked)
        self.source_text.chmod(0o444)
        self.done(
            "source",
            sha256=sha256_file(self.source_text),
            draft_sha256=draft["sha256"],
            extraction_status=status,
            warnings=rep.get("warns", [])[:20],
            notes=notes,
            structure=struct.get("method"),
            divisions=len(struct.get("divisions", [])),
        )
        self.log(f"source gate passed: {status}; {len(rep.get('warns', []))} warning(s) to note")
        return "ok"

    # ------------------------------------------------------------------ agent stages
    def is_fiction(self) -> bool:
        return (self.book.m.get("meta") or {}).get("form") == "fiction"

    def fw_docs(self) -> dict:
        """The framework documents an agent reads: policy and template, plus the fiction variant for fiction."""
        fw = self.cfg.summary_framework_dir
        docs = {"SUMMARY_POLICY.md": fw / "SUMMARY_POLICY.md", "SUMMARY_TEMPLATE.md": fw / "SUMMARY_TEMPLATE.md"}
        if self.is_fiction():
            docs["SUMMARY_FICTION.md"] = fw / "SUMMARY_FICTION.md"
        return docs

    def form_note(self) -> str:
        return FICTION_NOTE if self.is_fiction() else ""

    def frontmatter(self) -> str:
        meta = fm_get(self.source_text.read_text(encoding="utf-8"))
        perm = self.permanent()
        t, a = self.pl.title_author()
        vals = {
            "doc_type": "book_summary",
            "format": "three-level",
            "title": t,
            "author": a,
            "published": meta.get("published", ""),
            "edition": meta.get("edition", ""),
            "category": meta.get("category", ""),
            "topics": [],
            "genre": "",
            "read": meta.get("read", ""),
            "processed": date.today().isoformat(),
            "book_id": self.book.book_id,
            "source_file": Path(perm.get("path", "")).name,
            "source_sha256": perm.get("sha256", ""),
            "source_text_sha256": self.st("source")["sha256"],
            "location_scheme": meta.get("location_scheme", "printed_page"),
            "summary_policy": "3.2",
            "extraction_status": self.st("source")["extraction_status"],
            "validation_status": "incomplete",
            "validation_rounds": 0,
            "accepted_issues": 0,
        }
        if self.is_fiction():
            vals["form"] = "fiction"
        return "\n".join(f"{k}: {yaml_value(v)}" for k, v in vals.items()) + "\n"

    def authoritative(self) -> dict:
        """Front-matter keys the pipeline owns (the writer may not change them)."""
        perm = self.permanent()
        meta = fm_get(self.source_text.read_text(encoding="utf-8"))
        return {
            "doc_type": "book_summary",
            "format": "three-level",
            "book_id": self.book.book_id,
            "source_file": Path(perm.get("path", "")).name,
            "source_sha256": perm.get("sha256", ""),
            "source_text_sha256": self.st("source")["sha256"],
            "summary_policy": "3.2",
            "extraction_status": self.st("source")["extraction_status"],
            **{k: meta[k] for k in ("published", "edition", "category", "read") if meta.get(k)},
            **({"form": "fiction"} if self.is_fiction() else {}),
        }

    def _agent(self, task: Task, name: str) -> None:
        s = self.st(name)
        while True:
            if (
                s.get("status") != "done"
                and s.get("attempts", 0) >= self.cfg.limits.max_agent_attempts
                and task.problems()
            ):
                raise _Hold(
                    f"agent stage {name} failed {s['attempts']} time(s): {s.get('error', '')}",
                    f"Look at {task.root}, fix the cause, then `bookcap produce <book> --redo {name}`.",
                )
            self._budget_guard(name)
            s.update(
                status="running",
                attempts=s.get("attempts", 0)
                + (0 if self.backend == "session" and s.get("status") == "awaiting" else 1),
                started=now_iso(),
                backend=self.backend,
            )
            self.book.save()
            try:
                run_task(self.book, task, self.cfg, self.backend, self.ledger, self.log)
                s.pop("error", None)
                return
            except AwaitingAgent:
                s["status"] = "awaiting"
                self.book.save()
                raise
            except NeedsAudit as e:
                s.update(status="unaudited", error=str(e))
                self.pm["audit_hold"] = name
                self.book.save()
                raise _Hold(
                    f"agent stage {name}: outputs not adopted: {e.reason}",
                    f"Check the outputs in {task.out_dir}. Then either record the agent's transcript, which is "
                    f"audited against these outputs: `bin/bookcap produce {self.book.book_id} --record-usage {name} "
                    f"TOKENS SECONDS --transcript PATH`, or adopt them yourself: `bin/bookcap produce "
                    f'{self.book.book_id} --adopt-unaudited {name} --note "why"`. Then rerun `bin/bookcap produce '
                    f"{self.book.book_id}`.",
                ) from e
            except BookcapError as e:
                # the task could not start (its input files are missing): the stage did not run, so it is
                # not left "running"
                s.update(status="failed", error=str(e))
                self.book.save()
                raise
            except AgentFailed as e:
                s.update(status="failed", error=str(e))
                self.book.save()
                self.log(f"{name}: {e}")
                if "not logged in" in str(e):
                    raise _Hold(
                        str(e), "Log the Claude CLI in (`claude`, then /login), or rerun with `--runner session`."
                    ) from e

    def _budget_guard(self, name: str) -> None:
        spent = sum(r.get("cost_usd_api_rate") or 0 for r in read_jsonl(self.ledger))
        cap = self.cfg.limits.max_agent_usd_per_book
        if self.backend == "cli" and cap and spent >= cap:
            raise _Hold(
                f"agent budget for this book reached (${spent:.0f} of ${cap:.0f} at API rates) before {name}",
                "Raise limits.max_agent_usd_per_book in config.toml if this book needs more, then rerun.",
            )

    def stage_write(self) -> None:
        if self.st("write").get("status") == "done" and self.summary.exists():
            return
        root = self.p / "tasks" / "write"
        root.mkdir(parents=True, exist_ok=True)
        fmf = root / "frontmatter.yaml"
        atomic_write_text(fmf, self.frontmatter())

        def check(out: Path) -> list[str]:
            t = (out / self.summary_name).read_text(encoding="utf-8")
            return [] if "doc_type: book_summary" in t[:3000] else ["summary has no book_summary front matter"]

        basis = substantive_words(self.source_text)
        band = (
            f"about {round(basis * 0.08, -2):,.0f}-{round(basis * 0.15, -2):,.0f} words in all three levels "
            f"(8-15% of the book's {basis:,} substantive words); over {round(basis * 0.20, -2):,.0f} (20%) needs a "
            f"documented editorial exception"
        )
        task = Task(
            "write",
            root,
            "write",
            {
                "title": self.pl.title_author()[0],
                "author": self.pl.title_author()[1],
                "source_name": self.source_name,
                "summary_name": self.summary_name,
                "band": band,
                "form_note": self.form_note(),
            },
            {
                self.source_name: self.source_text,
                **self.fw_docs(),
                "check_summary.py": FW / "check_summary.py",
                "frontmatter.yaml": fmf,
            },
            [self.summary_name, "analysis.md"],
            check,
            self.cfg.limits.agent_timeout_write_s,
            commands=[checker_command(root, self.summary_name, self.source_name, analysis=True)],
        )
        self._agent(task, "write")
        out = task.out_dir
        text = fm_set((out / self.summary_name).read_text(encoding="utf-8"), self.authoritative())
        v0 = self.qc / "draft_v0.md"
        if v0.exists():
            v0.chmod(0o644)
        atomic_write_text(v0, text)
        v0.chmod(0o444)
        atomic_write_text(self.summary, text)
        shutil.copyfile(out / "analysis.md", self.p / "analysis.md")
        self.done(
            "write",
            words=len(re.findall(r"\S+", fm_split(text)[1])),
            draft_sha256=sha256_file(v0),
            writer_report=read_json(out / "writer_report.json"),
        )

    def stage_check(self, label: str) -> dict:
        args: list[str | Path] = [self.summary, self.source_text]
        perm = self.permanent().get("path")
        if perm and Path(perm).exists():
            args += ["--source", perm]
        if (self.p / "analysis.md").exists():
            args += ["--analysis", self.p / "analysis.md"]
        rep = run_tool("check_summary.py", args, self.qc / f"{label}.json")
        self.pm.setdefault("checks", {})[label] = {
            "fails": len(rep["fails"]),
            "warns": len(rep["warns"]),
            "info": {
                k: rep["info"].get(k)
                for k in (
                    "words",
                    "words_by_level",
                    "pct_of_book",
                    "citations",
                    "quoted_share_pct",
                    "copied_unquoted_words",
                )
            },
        }
        self.book.save()
        return rep

    def stage_validate(self) -> None:
        if self.st("validate").get("status") == "done" and (self.qc / "validation.json").exists():
            return

        def check(out: Path) -> list[str]:
            try:
                v = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                return [f"validation.json is not valid JSON: {e}"]
            return (
                []
                if isinstance(v.get("issues"), list) and isinstance(v.get("chapters"), dict)
                else ["validation.json lacks issues/chapters"]
            )

        t, a = self.pl.title_author()
        task = Task(
            "validate",
            self.p / "tasks" / "validate",
            "validate",
            {
                "title": t,
                "author": a,
                "source_name": self.source_name,
                "summary_name": self.summary_name,
                "form_note": self.form_note(),
            },
            {
                self.source_name: self.source_text,
                self.summary_name: self.summary,
                "analysis.md": self.p / "analysis.md",
                "check.json": self.qc / "check.json",
                **self.fw_docs(),
            },
            ["validation.json"],
            check,
            self.cfg.limits.agent_timeout_review_s,
        )
        self._agent(task, "validate")
        shutil.copyfile(task.out_dir / "validation.json", self.qc / "validation.json")
        if (task.out_dir / "validation.md").exists():
            shutil.copyfile(task.out_dir / "validation.md", self.qc / "validation.md")
        v = read_json(self.qc / "validation.json")
        counts: dict[str, int] = {}
        for i in v["issues"]:
            counts[i.get("severity", "?")] = counts.get(i.get("severity", "?"), 0) + 1
        self.done(
            "validate",
            issues=counts,
            citations_checked=v.get("citations_checked"),
            citations_wrong=v.get("citations_wrong"),
            chapters_not_ok={k: c for k, c in v["chapters"].items() if not str(c).lower().startswith("ok")},
        )

    def extra_rounds(self) -> list[int]:
        return [x["round"] for x in self.pm.get("extra_rounds", [])]

    def all_rounds(self) -> list[int]:
        return list(range(1, MAX_ROUNDS + 1)) + self.extra_rounds()

    def last_check(self, r: int) -> Path:
        """The newest mechanical report before round r (rounds may have been skipped)."""
        for k in range(r - 1, 0, -1):
            if (self.qc / f"check_round{k}.json").exists():
                return self.qc / f"check_round{k}.json"
        return self.qc / "check.json"

    def findings_for(self, r: int) -> list[dict]:
        extra = {x["round"]: x for x in self.pm.get("extra_rounds", [])}
        if r in extra:
            return (read_json(Path(extra[r]["findings"])) or {}).get("findings", [])
        if r == 1:
            return read_json(self.qc / "validation.json")["issues"]
        rc = read_json(self.qc / f"recheck_{r - 1}.json") or {}
        return [
            p
            for p in rc.get("problems", [])
            if p.get("severity") in ("significant", "minor", "citation", "readability")
        ]

    def stage_correct(self, r: int) -> bool:
        """Returns True when the round changed the summary (a recheck is then due)."""
        name = f"correct-{r}"
        s = self.st(name)
        if s.get("status") == "done":
            return bool(s.get("changed"))
        findings = self.findings_for(r)
        last = read_json(self.last_check(r)) or {}
        if not findings and not last.get("fails"):
            self.done(name, changed=False, note="nothing to correct")
            return False
        root = self.p / "tasks" / name
        (root / "out").mkdir(parents=True, exist_ok=True)
        fpath = root / "findings.json"
        atomic_write_json(fpath, {"round": r, "findings": findings})
        working = root / "out" / self.summary_name

        def check(out: Path) -> list[str]:
            c = read_json(out / "corrections.json") or {}
            if not isinstance(c.get("decisions"), list):
                return ["corrections.json lacks decisions"]
            return (
                []
                if "doc_type: book_summary" in (out / self.summary_name).read_text(encoding="utf-8")[:3000]
                else ["summary front matter lost"]
            )

        t, a = self.pl.title_author()
        task = Task(
            name,
            root,
            "correct",
            {
                "title": t,
                "author": a,
                "round": r,
                "source_name": self.source_name,
                "summary_name": self.summary_name,
                "form_note": self.form_note(),
            },
            {
                self.source_name: self.source_text,
                "findings.json": fpath,
                "check.json": self.last_check(r),
                **self.fw_docs(),
                "check_summary.py": FW / "check_summary.py",
            },
            [self.summary_name, "corrections.json"],
            check,
            self.cfg.limits.agent_timeout_review_s,
            seed={self.summary_name: self.summary},
            commands=[checker_command(root, self.summary_name, self.source_name)],
        )
        # the working copy is seeded, so "done" means corrections.json exists too
        self._agent(task, name)
        before = self.summary.read_text(encoding="utf-8")
        after = fm_set(working.read_text(encoding="utf-8"), self.authoritative())
        diff = "".join(
            difflib.unified_diff(
                before.splitlines(True), after.splitlines(True), f"before round {r}", f"after round {r}", n=2
            )
        )
        atomic_write_text(self.qc / f"round{r}.diff", diff)
        shutil.copyfile(task.out_dir / "corrections.json", self.qc / f"corrections_round{r}.json")
        log_md = task.out_dir / "Corrections log.md"
        if log_md.exists():
            with open(self.p / "Corrections log.md", "a", encoding="utf-8") as f:
                f.write(f"\n\n<!-- round {r} -->\n" + log_md.read_text(encoding="utf-8"))
        atomic_write_text(self.summary, after)
        rep = self.stage_check(f"check_round{r}")
        dec = read_json(self.qc / f"corrections_round{r}.json")["decisions"]
        tally: dict[str, int] = {}
        for d in dec:
            tally[d.get("decision", "?")] = tally.get(d.get("decision", "?"), 0) + 1
        self.done(name, changed=bool(diff), decisions=tally, diff_lines=diff.count("\n"), fails_after=len(rep["fails"]))
        return bool(diff)

    def stage_recheck(self, r: int) -> list[dict]:
        name = f"recheck-{r}"
        if self.st(name).get("status") == "done":
            return (read_json(self.qc / f"recheck_{r}.json") or {}).get("problems", [])

        def check(out: Path) -> list[str]:
            v = read_json(out / "recheck.json") or {}
            if not isinstance(v.get("problems"), list):
                return ["recheck.json lacks problems"]
            if not isinstance(v.get("verified_fixes"), list) or not isinstance(v.get("chapters_verified"), list):
                return ["recheck.json lacks verified_fixes/chapters_verified verification lists"]
            return []

        t, a = self.pl.title_author()
        root = self.p / "tasks" / name
        root.mkdir(parents=True, exist_ok=True)
        val = read_json(self.qc / "validation.json") or {}
        done_ch = set()
        for k in range(1, r):
            done_ch |= {_ckey(x) for x in (read_json(self.qc / f"recheck_{k}.json") or {}).get("chapters_verified", [])}
        todo = {
            ch: verdict
            for ch, verdict in (val.get("chapters") or {}).items()
            if not str(verdict).lower().startswith("ok") and _ckey(ch) not in done_ch
        }
        atomic_write_json(root / "chapters_to_verify.json", {"chapters": todo})
        task = Task(
            name,
            root,
            "recheck",
            {
                "title": t,
                "author": a,
                "round": r,
                "source_name": self.source_name,
                "summary_name": self.summary_name,
                "form_note": self.form_note(),
            },
            {
                self.source_name: self.source_text,
                self.summary_name: self.summary,
                **self.fw_docs(),
                "changes.diff": self.qc / f"round{r}.diff",
                "corrections.json": self.qc / f"corrections_round{r}.json",
                "findings.json": self.p / "tasks" / f"correct-{r}" / "findings.json",
                "chapters_to_verify.json": root / "chapters_to_verify.json",
            },
            ["recheck.json"],
            check,
            self.cfg.limits.agent_timeout_recheck_s,
        )
        self._agent(task, name)
        shutil.copyfile(task.out_dir / "recheck.json", self.qc / f"recheck_{r}.json")
        v = read_json(self.qc / f"recheck_{r}.json")
        sev: dict[str, int] = {}
        for p in v["problems"]:
            sev[p.get("severity", "?")] = sev.get(p.get("severity", "?"), 0) + 1
        self.done(name, passages_checked=v.get("passages_checked"), problems=sev)
        return v["problems"]

    # ------------------------------------------------------------------ decision
    def stage_decide(self) -> str:
        b = self.book
        val = read_json(self.qc / "validation.json")
        rechecks = [
            k for k in self.pm["stages"] if k.startswith("recheck-") and self.pm["stages"][k].get("status") == "done"
        ]
        decisions = {}
        for r in self.all_rounds():
            for d in (read_json(self.qc / f"corrections_round{r}.json") or {}).get("decisions", []):
                decisions[d.get("finding")] = d
        # A corrector's claim of "fixed" is NOT proof of a fix. A separate
        # recheck must explicitly verify that finding against the source, and
        # the corresponding correction round must have changed the document.
        # Significant rejected findings require operator adjudication.
        verified_fixes: set = set()
        verified_chapters: set = set()
        for r in self.all_rounds():
            if self.st(f"recheck-{r}").get("status") != "done":
                continue
            diff_file = self.qc / f"round{r}.diff"
            if not diff_file.exists() or not diff_file.read_text(encoding="utf-8").strip():
                continue
            rc = read_json(self.qc / f"recheck_{r}.json") or {}
            disputed = {p.get("id") for p in rc.get("problems", [])}
            verified_fixes.difference_update(disputed)
            verified_fixes.update(str(x) for x in rc.get("verified_fixes", []) if str(x) not in disputed)
            verified_chapters.update(_ckey(x) for x in rc.get("chapters_verified", []))
        open_sig, accepted = [], 0
        for i in val["issues"]:
            d = decisions.get(i.get("id"))
            if d and d.get("decision") == "accepted":
                accepted += 1
            if i.get("severity") == "significant":
                if not (d and d.get("decision") == "fixed" and i.get("id") in verified_fixes):
                    open_sig.append(i.get("id"))
        # A significant issue first discovered in a correction recheck must
        # also be independently verified after its subsequent fix. Don't
        # mistake a later recheck's silence for proof that it is resolved.
        for r in self.all_rounds():
            if self.st(f"recheck-{r}").get("status") != "done":
                continue
            result = read_json(self.qc / f"recheck_{r}.json") or {}
            for issue in result.get("problems", []):
                iid = issue.get("id")
                if issue.get("severity") == "significant" and iid not in verified_fixes:
                    open_sig.append(iid)
        last_r = max(
            [
                int(k.split("-")[1])
                for k in self.pm["stages"]
                if k.startswith("recheck-") and self.pm["stages"][k].get("status") == "done"
            ]
            or [0]
        )
        if last_r:
            rc = read_json(self.qc / f"recheck_{last_r}.json") or {}
            fixed_later = {
                d.get("finding")
                for d in (read_json(self.qc / f"corrections_round{last_r + 1}.json") or {}).get("decisions", [])
                if d.get("decision") in ("fixed", "rejected")
            }
            open_sig += [
                p.get("id")
                for p in rc.get("problems", [])
                if p.get("severity") == "significant" and p.get("id") not in fixed_later
            ]
            open_minor = [
                p
                for p in rc.get("problems", [])
                if p.get("severity") != "significant" and p.get("id") not in fixed_later
            ]
        else:
            open_minor = []
        text = fm_set(
            self.summary.read_text(encoding="utf-8"),
            {"validation_status": "provisional", "validation_rounds": 1 + len(rechecks), "accepted_issues": accepted},
        )
        atomic_write_text(self.summary, text)
        final = self.stage_check("check_final")
        unresolved_chapters = [
            k
            for k, c in val["chapters"].items()
            if not str(c).lower().startswith("ok") and _ckey(k) not in verified_chapters
        ]
        blocking = []
        if unresolved_chapters:
            blocking.append("chapter(s) not independently verified as restored: " + ", ".join(unresolved_chapters[:6]))
        # The primary use is a rereadable reference, not a short clone of the
        # book. A high ratio needs intentional editorial work, not an auto
        # accepted warning or simply more citations.
        pct = final.get("info", {}).get("pct_of_book", 0)
        exc = self.pm.get("length_exception")
        if pct and final.get("info", {}).get("summarized_book_words", 0) >= 5000 and pct > 20:
            if exc and exc.get("reason"):
                text = fm_set(self.summary.read_text(encoding="utf-8"), {"length_exception": exc["reason"]})
                atomic_write_text(self.summary, text)
            else:
                blocking.append(
                    f"summary is {pct:.1f}% of substantive book text (>20%); compress it, or record a "
                    'documented editorial exception with `bookcap produce <book> --length-exception "why"`'
                )
        if final["fails"]:
            blocking.append(f"{len(final['fails'])} mechanical FAIL(s) remain: " + "; ".join(final["fails"][:3]))
        if open_sig:
            blocking.append(f"significant issue(s) still open: {', '.join(map(str, open_sig[:10]))}")
        if self.st("source").get("extraction_status") == "unverified":
            blocking.append("the source is unverified")
        if not last_r:
            open_minor = []
        review = self.review_md(val, decisions, final, open_sig, accepted, blocking, open_minor)
        atomic_write_text(self.p / "REVIEW.md", review)
        if blocking:
            text = fm_set(text, {"validation_status": "incomplete"})
            atomic_write_text(self.summary, text)
            self.done("decide", outcome="incomplete", blocking=blocking)
            return self.hold(
                "; ".join(blocking),
                f"Read {self.p / 'REVIEW.md'}; fix and `bookcap produce <book> --redo correct-1`, or accept.",
            )
        self.done(
            "decide",
            outcome="ready",
            accepted_issues=accepted,
            summary_sha256=sha256_file(self.summary),
            open_minor=[p.get("id") for p in open_minor],
        )
        b.advance_to("READY_FOR_APPROVAL", "quality control passed")
        b.m["summary"] = {
            "path": str(self.summary),
            "sha256": sha256_file(self.summary),
            "status": "provisional",
            "recorded": now_iso(),
        }
        b.save()
        self.log(f"READY_FOR_APPROVAL: review {self.p / 'REVIEW.md'}")
        return b.state

    def review_md(self, val, decisions, final, open_sig, accepted, blocking, open_minor=()) -> str:
        sev: dict[str, int] = {}
        for i in val["issues"]:
            sev[i.get("severity", "?")] = sev.get(i.get("severity", "?"), 0) + 1
        dec: dict[str, int] = {}
        for d in decisions.values():
            dec[d.get("decision", "?")] = dec.get(d.get("decision", "?"), 0) + 1
        from .agents import transcript_cost

        costs = read_jsonl(self.ledger)
        for c in costs:  # older session-runner lines: price them from their audited transcript
            tr = (c.get("audit") or {}).get("transcript")
            if c.get("cost_usd_api_rate") is None and tr and Path(tr).exists():
                c["cost_usd_api_rate"] = transcript_cost(Path(tr))["usd"]
        usd = sum(c.get("cost_usd_api_rate") or 0 for c in costs)
        toks = sum(c.get("total_tokens") or 0 for c in costs)
        info = final["info"]
        src = self.st("source")
        lines = [
            f"# Review: {self.display_name()}",
            "",
            f"**Outcome:** {'READY FOR APPROVAL' if not blocking else 'NEEDS REVIEW'}"
            + ("" if not blocking else " — " + "; ".join(blocking)),
            "",
            "## Files proposed for Google Drive",
            "",
            f"- Read Books: `{self.upload_names()['book']}` ({Path(self.permanent().get('path', '')).name}, sha256 {self.permanent().get('sha256', '')[:12]}…)",
            f"- Book Summaries: `{self.upload_names()['summary']}`",
            "",
            "## Source gate",
            "",
            f"- Extraction status: {src.get('extraction_status')}; structure: {src.get('structure')} ({src.get('divisions')} divisions)",
            f"- Notes: {'; '.join(src.get('notes', [])) or 'none'}; text warnings: {len(src.get('warnings', []))}",
            "",
            "## Quality control",
            "",
            f"- Validator findings: {sev or 'none'}; citations checked {val.get('citations_checked')}, wrong {val.get('citations_wrong')}",
            f"- Decisions: {dec or 'none'}; accepted: {accepted}; open significant: {len(open_sig)}",
            f"- Chapters not ok at validation: {({k: c for k, c in val['chapters'].items() if not str(c).lower().startswith('ok')}) or 'none'}",
            f"- Recheck: {[self.pm['stages'][k].get('problems') for k in sorted(self.pm['stages']) if k.startswith('recheck-')] or 'not needed'}",
            f"- Final mechanical check: {len(final['fails'])} FAIL, {len(final['warns'])} WARN",
            "",
        ]
        lines += [f"  - WARN {w[:220]}" for w in final["warns"][:25]]
        # figure write-ups, for spot checks against the PDF page (WORKFLOW 3a)
        figs, page = [], ""
        for ln in self.source_text.read_text(encoding="utf-8").splitlines() if self.source_text.exists() else []:
            for m in re.finditer(r"⟦PDF (\d+)(?: · p\. ([^⟧]+))?⟧|\{Figure: (.+?)\}(?=\s*$|\s*\n|\s*⟦)", ln):
                if m.group(1):
                    page = f"PDF {m.group(1)}" + (f" (p. {m.group(2)})" if m.group(2) else "")
                elif m.group(3):
                    figs.append(f"- {page}: {m.group(3)[:300]}")
        lines += ["", "## Figure write-ups (spot-check against the PDF page)", ""] + (figs or ["- none"])
        if open_minor:
            lines += ["", "## Open minor findings from the last recheck (for your decision at approval)", ""]
            lines += [
                f"- {p.get('id')} ({p.get('severity')}), {p.get('location', '')[:80]}: {p.get('suggested_fix', '')[:240]}"
                for p in open_minor
            ]
        lines += [
            "",
            "## Quality record",
            "",
            f"- Words: {info.get('words'):,} ({info.get('pct_of_book')}% of {info.get('summarized_book_words'):,} book words); by level {info.get('words_by_level')}",
            f"- Citations: {info.get('citations')}; quoted share {info.get('quoted_share_pct')}%; copied unquoted words {info.get('copied_unquoted_words')}",
            f"- Repetition across levels: {info.get('repeated_8gram_share')}",
            f"- Findings per 1,000 words: {round(1000 * len(val['issues']) / max(info.get('words') or 1, 1), 2)}",
            "",
            "## Cost",
            "",
            f"- Agent runs: {len(costs)}; tokens recorded: {toks:,}; API-rate estimate: ${usd:.2f} "
            f"(not a bill on the subscription)",
            "",
        ]
        lines += [
            f"  - {c.get('stage')}: {c.get('backend')}, {c.get('total_tokens') or ''} tokens, {c.get('wall_s')} s"
            + (f", ${c['cost_usd_api_rate']:.2f}" if c.get("cost_usd_api_rate") else "")
            for c in costs
        ]
        lines += ["", f"Overall judgement from the validator: {val.get('overall', '')}", ""]
        return "\n".join(lines)

    def upload_names(self) -> dict:
        perm = Path(self.permanent().get("path", "x.pdf"))
        return {"book": f"{self.display_name()}{perm.suffix}", "summary": f"Summary: {self.display_name()}.md"}

    # ------------------------------------------------------------------ operator actions
    def approve(self, note: str) -> str:
        b = self.book
        with b.locked():
            if b.state != "READY_FOR_APPROVAL":
                raise BookcapError(f"{b.book_id} is {b.state}; only READY_FOR_APPROVAL books can be approved")
            if sha256_file(self.summary) != self.st("decide").get("summary_sha256"):
                raise BookcapError("the summary changed after quality control; rerun `bookcap produce` first")
            text = fm_set(self.summary.read_text(encoding="utf-8"), {"validation_status": "production"})
            atomic_write_text(self.summary, text)
            perm = self.permanent()
            if sha256_file(perm["path"]) != perm["sha256"]:
                raise BookcapError("the permanent source file changed since it was validated")
            appr = {
                "at": now_iso(),
                "note": note,
                "summary_sha256": sha256_file(self.summary),
                "source_sha256": perm["sha256"],
                "names": self.upload_names(),
            }
            b.m["approval"] = appr
            b.m["summary"] = {
                "path": str(self.summary),
                "sha256": appr["summary_sha256"],
                "status": "production",
                "recorded": now_iso(),
            }
            b.transition("APPROVED", f"approved: {note}")
            b.save()
            return b.state

    def add_findings(self, path: Path, note: str = "") -> int:
        """Queue one targeted correction round from operator or audit findings (a JSON list, or {"findings": [...]}):
        the corrector verifies and fixes them, a fresh recheck verifies the changed passages, then `decide` re-runs.
        Earlier rounds and their records are kept. Returns the round number."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        findings = data["findings"] if isinstance(data, dict) else data
        if not findings or not all(isinstance(f, dict) and f.get("id") for f in findings):
            raise BookcapError("findings must be a non-empty list of objects with an id")
        with self.book.locked():
            r = max(self.all_rounds()) + 1
            dst = self.qc / f"operator_findings_round{r}.json"
            atomic_write_json(
                dst, {"round": r, "note": note, "added": now_iso(), "source": str(path), "findings": findings}
            )
            self.pm.setdefault("extra_rounds", []).append({"round": r, "findings": str(dst), "note": note})
            for name in (f"correct-{r}", f"recheck-{r}", "decide"):
                self.pm["stages"][name] = {"status": "pending", "attempts": 0}
            if self.book.state in ("NEEDS_REVIEW", "READY_FOR_APPROVAL", "APPROVED"):
                self.book.m.pop("approval", None)
                self.book.transition("SUMMARY_PENDING", f"operator findings round {r}", force=True)
            self.book.save()
            self.book.event("operator_findings", round=r, n=len(findings), note=note)
        return r

    def record_length_exception(self, reason: str) -> None:
        """An explicit editorial decision that a summary over 20% of the book is justified (QC part F)."""
        if not reason or len(reason.strip()) < 20:
            raise BookcapError("give the editorial reason in a sentence (at least 20 characters)")
        with self.book.locked():
            info = (self.pm.get("checks") or {}).get("check_final", {}).get("info", {})
            self.pm["length_exception"] = {
                "reason": reason.strip(),
                "at": now_iso(),
                "pct_of_book": info.get("pct_of_book"),
            }
            self.book.save()
            self.book.event("length_exception", reason=reason.strip())

    def release_audit_hold(self, stage: str) -> bool:
        """After evidence is recorded for the stage the book was held on, let production continue."""
        with self.book.locked():
            if self.book.state == "NEEDS_REVIEW" and self.pm.get("audit_hold") == stage:
                self.pm.pop("audit_hold", None)
                self.pm.pop("hold", None)
                self.pm["stages"].setdefault(stage, {})["status"] = "interrupted"
                self.book.transition("SUMMARY_PENDING", f"audit evidence recorded for {stage}", force=True)
                self.book.save()
                return True
        return False

    def redo(self, stage: str) -> None:
        """Reset a production stage and everything after it (agent outputs are kept as files, not reused)."""
        order = (
            ["source", "write", "check", "validate"]
            + [f"{k}-{r}" for r in self.all_rounds() for k in ("correct", "recheck")]
            + ["decide"]
        )
        if stage not in order:
            raise BookcapError(f"unknown production stage {stage}; one of {', '.join(order)}")
        with self.book.locked():
            if order.index(stage) <= order.index("write"):
                self.pm.pop("length_exception", None)  # a new summary needs a new editorial decision
            for name in order[order.index(stage) :]:
                if name in self.pm["stages"]:
                    self.pm["stages"][name] = {"status": "pending", "attempts": 0}
                t = self.p / "tasks" / name
                if t.exists() and name != "source":
                    t.rename(self.p / "tasks" / f"{name}.superseded-{int(__import__('time').time())}")
            if self.book.state in ("NEEDS_REVIEW", "READY_FOR_APPROVAL", "APPROVED"):
                self.book.m.pop("approval", None)
                self.book.transition("SUMMARY_PENDING", f"redo from {stage}", force=True)
            self.book.save()


def _ckey(s) -> str:
    """Chapter keys compared loosely: 'Chapter 2: Big Leaps', 'chapter 2 big leaps' and 'Chapter 2 – Big Leaps' match."""
    return word_chars(str(s))


def substantive_words(source_text: Path) -> int:
    """Words in the divisions a summary covers (front matter and back matter such as notes excluded)."""
    from .fwtools import check_summary as cs

    ft = cs.load_fulltext(str(source_text))
    return sum(d["words"] for d in ft["divs"] if not cs.BACK.match(re.sub(r"[*_]", "", d["title"]))) or ft["words"]


class _Hold(Exception):
    def __init__(self, reason: str, instructions: str):
        super().__init__(reason)
        self.reason, self.instructions = reason, instructions


def produce(cfg, book, backend="session", until="READY_FOR_APPROVAL", log=print) -> str:
    pr = Producer(cfg, book, backend, log)
    try:
        return pr.run(until)
    except _Hold as h:
        with book.locked():
            return pr.hold(h.reason, h.instructions)
