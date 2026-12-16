"""Model stages: prepare an isolated task folder, run one agent, verify its outputs, record its cost.

Two backends, chosen per run (`bookcap produce --runner`):

* ``cli``: runs the agent headlessly with the Claude Code CLI on the operator's own subscription
  (``claude -p``). It is restricted to its task folder by permission rules, with no MCP servers, no web and
  no subagents, and has a wall-clock timeout. The CLI's JSON result (turns, tokens, API-rate cost estimate)
  goes in the book's cost ledger. Needs a logged-in CLI (`claude` → /login, once).
* ``session``: the task is prepared and the stage waits (``AwaitingAgent``). An operating Claude session
  launches the agent with the prompt in ``PROMPT.txt`` (Workflow or Agent tool), then reruns
  ``bookcap produce``, which verifies the outputs and continues. ``bookcap produce record-usage`` adds the
  session's token count to the ledger.

Either way, a stage is done only when its required outputs exist and pass their checks; a relaunch is
bounded (``max_agent_attempts``) and continues from whatever a stopped agent left in its output folder.

Outputs are adopted only with evidence tied to them: a clean transcript audit recorded with the digests of
the output files as they are now (the cli runner records one after every run; for the session runner,
``bookcap produce --record-usage … --transcript``), or the operator's explicit, noted decision to adopt
them unaudited (``bookcap produce --adopt-unaudited STAGE --note …``). A flagged audit quarantines the
outputs; a missing, incomplete or out-of-date audit stops the book for review (``NeedsAudit``).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from bookcap.util import BookcapError, append_jsonl, atomic_write_json, atomic_write_text, now_iso, read_jsonl

BRIEFS = Path(__file__).resolve().parent / "briefs"
PRE = (
    "You are one isolated agent in a book-processing pipeline. Read the task file {task} and follow it exactly. "
    "It names the only folders you may read and write; open nothing else on this computer, and use no web search, "
    "web fetch, connector tools or subagents. Put any temporary or helper files only in {scratch} "
    "(not in a shared scratchpad)."
)


class AwaitingAgent(Exception):
    """The stage's task is prepared; an operating session must run the agent (session backend)."""

    def __init__(self, stage: str, prompt_file: Path):
        super().__init__(f"{stage}: waiting for an agent run; prompt in {prompt_file}")
        self.stage, self.prompt_file = stage, prompt_file


class AgentFailed(Exception):
    pass


class NeedsAudit(Exception):
    """The stage's outputs exist but nothing ties a clean audit (or an operator decision) to them."""

    def __init__(self, stage: str, reason: str):
        super().__init__(f"{stage}: outputs not adopted: {reason}")
        self.stage, self.reason = stage, reason


@dataclass
class Task:
    stage: str  # write | validate | correct-1 | recheck-1 | …
    root: Path  # production/tasks/<stage>/
    brief: str  # brief name in bookcap/briefs (write, validate, correct, recheck)
    fields: dict  # placeholders for the brief
    inputs: dict  # name in in/ -> source path (copied, read-only)
    required: list[str]  # output files (relative to out/) that must exist when done
    check: Callable[[Path], list[str]] | None = None  # extra output check -> problems
    timeout_s: float = 3 * 3600
    seed: dict | None = None  # name in out/ -> source path, copied in when absent (e.g. the corrector's working copy)

    @property
    def in_dir(self) -> Path:
        return self.root / "in"

    @property
    def out_dir(self) -> Path:
        return self.root / "out"

    @property
    def task_file(self) -> Path:
        return self.root / "TASK.md"

    @property
    def prompt_file(self) -> Path:
        return self.root / "PROMPT.txt"

    def prepare(self) -> str:
        self.in_dir.mkdir(parents=True, exist_ok=True)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.root / "scratch").mkdir(exist_ok=True)
        for name, src in (self.seed or {}).items():
            if not (self.out_dir / name).exists():
                shutil.copyfile(src, self.out_dir / name)
        for name, src in self.inputs.items():
            dst = self.in_dir / name
            src = Path(src)
            if dst.exists():
                if dst.stat().st_size == src.stat().st_size and dst.read_bytes() == src.read_bytes():
                    continue
                dst.chmod(0o644)
            shutil.copyfile(src, dst)
            dst.chmod(0o444)
        text = (
            (BRIEFS / f"{self.brief}.md")
            .read_text(encoding="utf-8")
            .format(in_dir=self.in_dir, out_dir=self.out_dir, **self.fields)
        )
        atomic_write_text(self.task_file, text)
        prompt = PRE.format(task=self.task_file, scratch=self.root / "scratch")
        atomic_write_text(self.prompt_file, prompt)
        return prompt

    def quarantine(self, why: str) -> Path:
        """Move this attempt's outputs aside (never deleted) so a retry can't adopt them."""
        dst = self.root / f"out.rejected-{int(time.time())}"
        n = 1
        while dst.exists():  # two rejections within a second keep both
            n += 1
            dst = self.root / f"out.rejected-{int(time.time())}-{n}"
        if self.out_dir.exists():
            self.out_dir.rename(dst)
            atomic_write_text(dst / "REJECTED.txt", why + "\n")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        return dst

    def problems(self) -> list[str]:
        missing = [
            r for r in self.required if not (self.out_dir / r).exists() or (self.out_dir / r).stat().st_size == 0
        ]
        if missing:
            return [f"missing output: {', '.join(missing)}"]
        return self.check(self.out_dir) if self.check else []


# Commands a brief tells its agent to run, quoted in backticks (the checker invocation).
_BRIEF_CMD = re.compile(r"`(python3 -I [^`\n]+)`")
# Read-only helpers the agent may run with plain arguments; anything else on a Bash line is flagged.
_SIMPLE_CMDS = ("ls", "wc", "mkdir -p")
_SHELL_META = re.compile(r"[;&|`$<>(){}\\*?!~\n]")


def task_commands(task_root: Path) -> list[str]:
    """The exact commands the task's brief (its TASK.md) tells the agent to run."""
    f = Path(task_root) / "TASK.md"
    if not f.exists():
        return []
    return sorted(set(_BRIEF_CMD.findall(f.read_text(encoding="utf-8"))))


def claude_command(cfg, prompt: str, commands: list[str] = ()) -> list[str]:
    exe = os.environ.get("BOOKCAP_CLAUDE", cfg.agent_cli)
    cmd = [
        exe,
        "-p",
        prompt,
        "--output-format",
        "json",
        "--model",
        cfg.agent_model,
        "--allowedTools",
        "Read(./**)",
        "Write(./out/**)",
        "Edit(./out/**)",
        "MultiEdit(./out/**)",
        "Glob",
        "Grep",
        *[f"Bash({c})" for c in commands],
        "Bash(ls:*)",
        "Bash(wc:*)",
        "Bash(mkdir -p ./out:*)",
        "--disallowedTools",
        "WebFetch",
        "WebSearch",
        "Task",
        "Agent",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
    ]
    if cfg.agent_effort:
        cmd += ["--effort", cfg.agent_effort]
    return cmd


def run_cli(task: Task, cfg, log: Callable[[str], None]) -> dict:
    """One headless agent run in the task folder. Returns the CLI's JSON result (plus timing)."""
    prompt = task.prepare()
    t0 = time.monotonic()
    logf = task.root / f"agent-{int(time.time())}.log"
    try:
        r = subprocess.run(
            claude_command(cfg, prompt, task_commands(task.root)),
            cwd=task.root,
            capture_output=True,
            text=True,
            timeout=task.timeout_s,
        )
    except subprocess.TimeoutExpired:
        raise AgentFailed(f"agent timed out after {task.timeout_s / 60:.0f} min") from None
    except FileNotFoundError:
        raise AgentFailed(f"agent CLI not found: {cfg.agent_cli}") from None
    atomic_write_text(logf, (r.stdout or "") + "\n--- stderr ---\n" + (r.stderr or ""))
    try:
        res = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        raise AgentFailed(f"agent CLI returned no JSON result (exit {r.returncode}); see {logf.name}") from None
    res["wall_s"] = round(time.monotonic() - t0, 1)
    if r.returncode != 0 and not res.get("is_error"):
        raise AgentFailed(f"agent CLI exited with status {r.returncode}; see {logf.name}")
    if res.get("is_error"):
        msg = str(res.get("result", ""))[:300]
        if "authenticate" in msg.lower() or "login" in msg.lower():
            raise AgentFailed(
                f"the Claude CLI is not logged in ({msg}); run `claude` and /login once, or use --runner session"
            )
        raise AgentFailed(f"agent error: {msg}")
    return res


def cost_record(stage: str, res: dict, backend: str) -> dict:
    u = res.get("usage") or {}
    return {
        "at": now_iso(),
        "stage": stage,
        "backend": backend,
        "model": ",".join((res.get("modelUsage") or {}).keys()) or res.get("model", ""),
        "wall_s": res.get("wall_s") or round((res.get("duration_ms") or 0) / 1000, 1),
        "turns": res.get("num_turns"),
        "input_tokens": u.get("input_tokens"),
        "cache_read_tokens": u.get("cache_read_input_tokens"),
        "cache_write_tokens": u.get("cache_creation_input_tokens"),
        "output_tokens": u.get("output_tokens"),
        "total_tokens": res.get("total_tokens"),
        "cost_usd_api_rate": res.get("total_cost_usd"),
        "session_id": res.get("session_id"),
    }


def projects_dir() -> Path:
    """Where the Claude CLI keeps transcripts (overridable for tests)."""
    return Path(os.environ.get("BOOKCAP_CLAUDE_PROJECTS") or Path.home() / ".claude" / "projects")


def output_digests(out_dir: Path) -> dict[str, str]:
    """sha256 of every file in an output folder, by path relative to it: what an audit or a decision covers."""
    import hashlib

    out_dir = Path(out_dir)
    return (
        {
            str(f.relative_to(out_dir)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(out_dir.rglob("*"))
            if f.is_file()
        }
        if out_dir.exists()
        else {}
    )


def adoption_evidence(ledger: Path, task: Task) -> tuple[bool, str]:
    """Whether the stage's current outputs may be adopted: the latest evidence for the stage must be a clean,
    complete audit or an operator decision, recorded for exactly these output files."""
    recs = [
        r for r in read_jsonl(ledger) if r.get("stage") == task.stage and (r.get("audit") or r.get("operator_adopted"))
    ]
    if not recs:
        return False, "no transcript audit or operator decision is recorded for this stage"
    r = recs[-1]
    if r.get("outputs") != output_digests(task.out_dir):
        return False, "the output files changed after their audit or decision was recorded"
    if r.get("operator_adopted"):
        return True, "adopted by the operator: " + r["operator_adopted"].get("note", "")
    a = r["audit"]
    if not a.get("audited"):
        return False, f"the transcript was not audited ({a.get('note', 'no transcript')})"
    if not a.get("tool_calls"):
        return False, "the audited transcript records no tool calls, so it cannot be the run that wrote these files"
    if not a.get("clean", False):
        return False, "the transcript audit flagged this run"
    return True, "clean transcript audit"


def record_operator_adoption(ledger: Path, stage: str, task_root: Path, note: str) -> dict:
    """The operator's explicit decision to adopt a stage's outputs without a transcript audit."""
    if not note or len(note.strip()) < 10:
        raise BookcapError("say why these outputs can be adopted without an audit (--note, a sentence)")
    out = Path(task_root) / "out"
    if not output_digests(out):
        raise BookcapError(f"no outputs to adopt in {out}")
    rec = {
        "at": now_iso(),
        "stage": stage,
        "backend": "operator",
        "cost_usd_api_rate": None,
        "operator_adopted": {"note": note.strip()},
        "outputs": output_digests(out),
    }
    append_jsonl(ledger, rec)
    return rec


def audit_transcript(session_id: str, task_root: Path, allowed_extra: list[Path] = ()) -> dict:
    """Audit a cli agent's transcript, found by its session id in the CLI's projects folder."""
    projects = projects_dir()
    hits = list(projects.glob(f"*/{session_id}.jsonl")) if session_id else []
    if not hits:
        return {"audited": False, "note": "transcript not found"}
    return audit_transcript_file(hits[0], task_root, allowed_extra)


def _inside(p: str, allowed: list[Path]) -> bool:
    try:
        rp = Path(p).resolve()
    except (OSError, RuntimeError):
        return False
    return any(rp.is_relative_to(a) for a in allowed)


def _bash_ok(command: str, exact: list[str]) -> bool:
    """A Bash command is allowed only if it is one of the brief's exact commands, or a plain ls/wc/mkdir -p
    with no shell syntax (paths are checked separately)."""
    command = command.strip()
    if command in exact:
        return True
    if _SHELL_META.search(command) or ".." in command:
        return False
    return any(command == c or command.startswith(c + " ") for c in _SIMPLE_CMDS)


def audit_transcript_file(path: Path, task_root: Path, allowed_extra: list[Path] = ()) -> dict:
    """Flag tool calls in an agent transcript that name files outside its task folder, run a Bash command
    that is not on the task's allow-list, or use a tool it was not meant to have (web, connectors,
    subagents). Works for cli transcripts and session-runner agents (Workflow/Agent transcripts) alike."""
    allowed = [Path(task_root).resolve()] + [Path(p).resolve() for p in allowed_extra]
    exact = task_commands(task_root)
    flags, calls = [], 0
    for line in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        for c in (x.get("message") or {}).get("content") or []:
            if not isinstance(c, dict) or c.get("type") != "tool_use":
                continue
            calls += 1
            name, inp = c.get("name"), c.get("input") or {}
            if (
                name in ("WebFetch", "WebSearch", "Task", "Agent")
                or str(name).startswith("mcp__")
                and "ccd_" not in str(name)
            ):
                flags.append({"tool": name, "detail": "tool not allowed"})
                continue
            if name == "Bash" and not _bash_ok(str(inp.get("command", "")), exact):
                flags.append(
                    {"tool": name, "detail": "command not allowed", "command": str(inp.get("command", ""))[:200]}
                )
                continue
            text = json.dumps(inp)
            for p in re.findall(r"(?<![\w.])(/(?:Users|private|tmp|Volumes|var)/[^\s\"'\\]+)", text):
                if not _inside(p, allowed) and "/.claude/projects/" not in p:
                    flags.append({"tool": name, "path": p[:200]})
    return {"audited": True, "transcript": str(path), "tool_calls": calls, "flags": flags[:50], "clean": not flags}


def last_audit(ledger: Path, stage: str) -> dict | None:
    recs = [r for r in read_jsonl(ledger) if r.get("stage") == stage and r.get("audit")]
    return recs[-1]["audit"] if recs else None


def run_task(book, task: Task, cfg, backend: str, ledger: Path, log: Callable[[str], None]) -> dict:
    """Run (or adopt) one agent stage. Returns a summary dict; raises AwaitingAgent or AgentFailed.
    Outputs whose run was flagged by the transcript audit are never adopted: they are quarantined. Outputs
    without a clean audit or operator decision recorded for them are not adopted either (NeedsAudit)."""
    if not task.problems():
        a = last_audit(ledger, task.stage)
        if a and a.get("audited") and not a.get("clean", True):
            task.quarantine(f"transcript audit flagged this run: {a.get('flags', [])[:5]}")
            raise AgentFailed("the agent's transcript audit was not clean; its outputs were quarantined")
        ok, why = adoption_evidence(ledger, task)
        if not ok:
            raise NeedsAudit(task.stage, why)
        return {"status": "done", "adopted": True, "evidence": why}
    if backend == "session":
        task.prepare()
        raise AwaitingAgent(task.stage, task.prompt_file)
    if backend != "cli":
        raise BookcapError(f"unknown agent backend: {backend}")
    log(f"{book.book_id}: running agent stage {task.stage} (cli, model {cfg.agent_model})")
    res = run_cli(task, cfg, log)
    rec = cost_record(task.stage, res, "cli")
    rec["audit"] = audit_transcript(res.get("session_id", ""), task.root)
    rec["outputs"] = output_digests(task.out_dir)
    append_jsonl(ledger, rec)
    if rec["audit"].get("audited") and not rec["audit"].get("clean", True):
        task.quarantine(f"transcript audit flagged this run: {rec['audit'].get('flags', [])[:5]}")
        raise AgentFailed("agent attempted an out-of-scope operation; outputs quarantined; see cost ledger audit flags")
    probs = task.problems()
    if probs:
        raise AgentFailed("; ".join(probs))
    ok, why = adoption_evidence(ledger, task)
    if not ok:
        raise NeedsAudit(task.stage, why)
    return {"status": "done", "cost": rec}


def record_session_usage(
    ledger: Path,
    stage: str,
    tokens: int,
    duration_s: float,
    note: str = "",
    transcript: Path | None = None,
    task_root: Path | None = None,
) -> dict:
    rec = {
        "at": now_iso(),
        "stage": stage,
        "backend": "session",
        "total_tokens": tokens,
        "wall_s": duration_s,
        "note": note,
        "cost_usd_api_rate": None,
    }
    if transcript and task_root:
        rec["audit"] = audit_transcript_file(Path(transcript), task_root)
        rec["outputs"] = output_digests(Path(task_root) / "out")
        c = transcript_cost(Path(transcript))
        rec.update(
            requests=c["requests"],
            output_tokens=c["output"],
            cache_read_tokens=c["cache_read"],
            cost_usd_api_rate=c["usd"],
            cost_basis="transcript usage at API rates",
        )
    append_jsonl(ledger, rec)
    return rec


# API-rate prices per token (USD) for the cost estimate of session-runner agents; the cli runner reports its own.
PRICES = {
    "claude-opus-5-5": {"in": 4e-6, "out": 20e-6, "cache_read": 0.2e-6, "cache_write_5m": 5e-6, "cache_write_1h": 8e-6}
}


def transcript_cost(path: Path) -> dict:
    """Tokens and an API-rate estimate from an agent transcript's per-request usage (each request counted once)."""
    seen, t = (
        set(),
        {"requests": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0, "usd": 0.0},
    )
    for line in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        m = x.get("message") or {}
        if x.get("type") != "assistant" or not m.get("usage") or m.get("id") in seen:
            continue
        seen.add(m.get("id"))
        u = m["usage"]
        price = PRICES.get(m.get("model", ""), PRICES["claude-opus-5-5"])
        w1 = (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
        w5 = (u.get("cache_creation_input_tokens") or 0) - w1
        vals = {
            "input": u.get("input_tokens") or 0,
            "output": u.get("output_tokens") or 0,
            "cache_read": u.get("cache_read_input_tokens") or 0,
            "cache_write_5m": w5,
            "cache_write_1h": w1,
        }
        t["requests"] += 1
        for k, v in vals.items():
            t[k] += v
        t["usd"] += (
            vals["input"] * price["in"]
            + vals["output"] * price["out"]
            + vals["cache_read"] * price["cache_read"]
            + w5 * price["cache_write_5m"]
            + w1 * price["cache_write_1h"]
        )
    t["usd"] = round(t["usd"], 2)
    return t


def write_json_safely(path: Path, obj) -> None:
    atomic_write_json(path, obj)
