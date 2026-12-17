"""Model stages: prepare an isolated task folder, run one agent, verify its outputs, record its cost.

Two backends, chosen per run (`bookcap produce --runner`):

* ``cli``: runs the agent headlessly with the Claude Code CLI on the operator's own subscription
  (``claude -p``). It is restricted to its task folder by permission rules, with no MCP servers, no web and
  no subagents, and has a wall-clock timeout. The operator's own Claude Code configuration is kept out of the
  run (see ``claude_command``): no user or local settings, allow rules, hooks, CLAUDE.md, skills or memory. The CLI's JSON result (turns, tokens, API-rate cost estimate)
  goes in the book's cost ledger. Needs a logged-in CLI (`claude` → /login, once).
* ``session``: the task is prepared and the stage waits (``AwaitingAgent``). An operating Claude session
  launches the agent with the prompt in ``PROMPT.txt`` (Workflow or Agent tool), then reruns
  ``bookcap produce``, which verifies the outputs and continues. ``bookcap produce record-usage`` adds the
  session's token count to the ledger.

Either way, a stage is done only when its required outputs exist and pass their checks; a relaunch is
bounded (``max_agent_attempts``) and continues from whatever a stopped agent left in its output folder.

Outputs are adopted only with evidence tied to them: a clean transcript audit recorded with the digests of
the output files as they are now (the cli runner records one after every run; for the session runner,
``bookcap produce --record-usage … --transcript``, which must be this task's run: started in the task folder
or with its prompt, which carries the task id, and the writer of its required outputs), or the operator's explicit, noted decision to adopt
them unaudited (``bookcap produce --adopt-unaudited STAGE --note …``). A flagged audit quarantines the
outputs; a missing, incomplete or out-of-date audit stops the book for review (``NeedsAudit``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from bookcap.util import BookcapError, append_jsonl, atomic_write_json, atomic_write_text, now_iso, read_jsonl

BRIEFS = Path(__file__).resolve().parent / "briefs"
PRE = (
    "You are one isolated agent in a book-processing pipeline. Read the task file {task} and follow it exactly. "
    "It names the only folders you may read and write; open nothing else on this computer, and use no web search, "
    "web fetch, connector tools or subagents. Put any temporary or helper files only in {scratch} "
    "(not in a shared scratchpad). Task id: {task_id}."
)
TASK_ID_FILE = "TASK_ID"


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
    # Exact shell commands the agent may run (built in code by checker_command, never read back from the brief)
    commands: list[str] = field(default_factory=list)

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
        missing = [str(src) for src in [*(self.seed or {}).values(), *self.inputs.values()] if not Path(src).is_file()]
        if missing:
            raise BookcapError(
                f"input file(s) for this task not found: {', '.join(missing)}. The summary framework's files come "
                "from config.toml summary_framework_dir (default <workspace>/summary-framework)"
            )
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
            .format(
                in_dir=self.in_dir,
                out_dir=self.out_dir,
                check_cmd=self.commands[0] if self.commands else "",
                **self.fields,
            )
        )
        atomic_write_text(self.task_file, text)
        write_task_commands(self.root, self.commands)
        prompt = PRE.format(task=self.task_file, scratch=self.root / "scratch", task_id=task_id(self.root))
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


# Read-only helpers the audit accepts with plain path arguments inside the task folder; anything else on a Bash
# line is flagged. The CLI allows none of them explicitly: its built-in read-only set already lets `ls`/`wc` run
# inside the working directory (the task folder) and asks, so denies in -p mode, for paths outside it. The one
# CLI rule, `Bash(mkdir -p ./out:*)`, is a prefix rule, so the CLI itself would also run `mkdir -p ./out/../x`;
# the transcript audit is what catches a path like that.
_SIMPLE_CMDS = ("ls", "wc", "mkdir -p")
_SHELL_META = re.compile(r"[;&|`$<>(){}\\*?!~\n]")
# Tools an agent may use; any other tool (web, connectors, subagents, desktop-app tools) is flagged.
ALLOWED_TOOLS = frozenset(
    {"Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS", "Bash", "TodoWrite"}
)
_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_PATH_KEYS = ("file_path", "path", "notebook_path")
COMMANDS_FILE = "commands.json"


def checker_command(task_root: Path, summary_name: str, source_name: str, analysis: bool = False) -> str:
    """The exact checker invocation for a task, built from paths constructed here and quoted for the shell, so
    a title (which ends up in the file names) can't add words, commands or shell syntax to it."""
    root = Path(task_root)
    for name in (summary_name, source_name):
        if "/" in name or "\x00" in name or "\n" in name or name in ("", ".", ".."):
            raise BookcapError(f"unsafe file name for the checker command: {name!r}")
    argv = ["python3", "-I", str(root / "in" / "check_summary.py"), str(root / "out" / summary_name)]
    argv.append(str(root / "in" / source_name))
    if analysis:
        argv += ["--analysis", str(root / "out" / "analysis.md")]
    argv += ["--json", str(root / "out" / "check.json")]
    return shlex.join(argv)


def task_id(task_root: Path) -> str:
    """The task's id, made once when it is first prepared and kept: the session runner's prompt carries it, so a
    transcript can be tied to this task (see bind_session_transcript)."""
    f = Path(task_root) / TASK_ID_FILE
    try:
        tid = f.read_text(encoding="utf-8").strip()
    except OSError:
        tid = ""
    if not re.fullmatch(r"[0-9a-f]{16,64}", tid):
        tid = secrets.token_hex(12)
        if f.exists():
            f.chmod(0o644)
        atomic_write_text(f, tid + "\n")
        f.chmod(0o444)
    return tid


def write_task_commands(task_root: Path, commands: list[str]) -> None:
    """Record the task's exact commands next to TASK.md, where the audit reads them (read-only to the agent)."""
    f = Path(task_root) / COMMANDS_FILE
    if f.exists():
        f.chmod(0o644)
    atomic_write_json(f, {"commands": list(commands)})
    f.chmod(0o444)


def task_commands(task_root: Path) -> list[str]:
    """The exact commands recorded for the task when it was prepared (none if it has no record)."""
    f = Path(task_root) / COMMANDS_FILE
    try:
        cmds = json.loads(f.read_text(encoding="utf-8")).get("commands", [])
    except (OSError, json.JSONDecodeError, AttributeError):
        return []
    return [c for c in cmds if isinstance(c, str)]


# Settings for the agent run, passed with --settings. User and local settings are not loaded at all
# (--setting-sources project), so none of the operator's own allow rules, default mode or hooks apply; these deny
# rules are a second line for network commands, which -p mode would refuse anyway as unapproved.
AGENT_SETTINGS = {
    "permissions": {
        "defaultMode": "dontAsk",
        "deny": [
            "WebFetch",
            "WebSearch",
            "Bash(curl:*)",
            "Bash(wget:*)",
            "Bash(nc:*)",
            "Bash(ssh:*)",
            "Bash(scp:*)",
            "Bash(rsync:*)",
        ],
    },
    "disableAllHooks": True,
    "autoMemoryEnabled": False,
}
# Environment added to the agent run: auto-memory off even if a settings source the CLI still reads turns it on.
AGENT_ENV = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


def claude_command(cfg, prompt: str, commands: list[str] | tuple[()] = ()) -> list[str]:
    """The argv for one headless agent run. Besides the task's permission rules, it keeps the operator's own
    Claude Code setup out of the run: only project settings (the task folder has none) plus AGENT_SETTINGS are
    loaded, the permission mode is dontAsk (anything not allowed here is refused, never asked), and safe mode
    turns off CLAUDE.md files, skills, plugins, hooks and custom agents."""
    exe = os.environ.get("BOOKCAP_CLAUDE", cfg.agent_cli)
    cmd = [
        exe,
        "-p",
        prompt,
        "--output-format",
        "json",
        "--model",
        cfg.agent_model,
        "--permission-mode",
        "dontAsk",
        "--setting-sources",
        "project",
        "--settings",
        json.dumps(AGENT_SETTINGS, separators=(",", ":")),
        "--safe-mode",
        "--disable-slash-commands",
        "--allowedTools",
        "Read(./**)",
        "Write(./out/**)",
        "Edit(./out/**)",
        "MultiEdit(./out/**)",
        # No bare Glob/Grep/ls/wc rules: a bare rule pre-approves the tool for any path, and the CLI ignores path
        # specifiers on Glob/Grep. Unlisted, they still run without approval inside the working directory (the task
        # folder), and calls outside it need an approval that -p mode can't give.
        *[f"Bash({c})" for c in commands],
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
            claude_command(cfg, prompt, task.commands),
            cwd=task.root,
            env={**os.environ, **AGENT_ENV},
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
    if r.get("backend") == "session":
        missing = sorted(set(task.required) - set(task.seed or {}) - _written_since_last_flag(ledger, task.stage))
        if missing:
            return (
                False,
                f"the recorded transcript never wrote {', '.join(missing)}, so it is not the run that made them",
            )
    return True, "clean transcript audit"


def _written_since_last_flag(ledger: Path, stage: str) -> set[str]:
    """Output files (relative to out/) written by the stage's clean session runs since its last flagged run
    (whose outputs were quarantined): a relaunched agent continues from what a stopped one left."""
    written: set[str] = set()
    for r in read_jsonl(ledger):
        a = r.get("audit") or {}
        if r.get("stage") != stage or not a.get("audited"):
            continue
        if not a.get("clean", False):
            written.clear()
        elif r.get("backend") == "session":
            written |= set(a.get("written") or [])
    return written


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


def audit_transcript(
    session_id: str, task_root: Path, allowed_extra: list[Path] | tuple[()] = (), commands: list[str] | None = None
) -> dict:
    """Audit a cli agent's transcript, found by its session id in the CLI's projects folder."""
    projects = projects_dir()
    hits = list(projects.glob(f"*/{session_id}.jsonl")) if session_id else []
    if not hits:
        return {"audited": False, "note": "transcript not found"}
    return audit_transcript_file(hits[0], task_root, allowed_extra, commands)


def _resolve(p: str, base: Path) -> Path | None:
    """A path as the agent's tool would see it: ~ expanded, relative paths taken from the task folder."""
    try:
        q = Path(os.path.expanduser(p))
        return (q if q.is_absolute() else base / q).resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _inside(p: str, allowed: list[Path], base: Path | None = None) -> bool:
    rp = _resolve(p, base or allowed[0])
    return rp is not None and any(rp.is_relative_to(a) for a in allowed)


def _glob_root(pattern: str) -> str | None:
    """The fixed leading directory of a glob pattern when it could leave the search root (absolute, ~ or ..)."""
    if not (pattern.startswith(("/", "~")) or ".." in Path(pattern).parts):
        return None
    parts = []
    for part in Path(pattern).parts:
        if any(ch in part for ch in "*?[{"):
            break
        parts.append(part)
    return str(Path(*parts)) if parts else pattern


def _bash_ok(command: str, exact: list[str], allowed: list[Path], writable: list[Path]) -> bool:
    """A Bash command is allowed only if it is one of the task's exact commands, or a plain ls/wc/mkdir -p with
    no shell syntax whose path arguments all resolve inside the task folder (mkdir: inside out/ or scratch/)."""
    command = command.strip()
    if command in exact:
        return True
    if _SHELL_META.search(command):
        return False
    try:
        argv = shlex.split(command)
    except ValueError:
        return False
    for c in _SIMPLE_CMDS:
        words = c.split()
        if argv[: len(words)] == words:
            rest = argv[len(words) :]
            # only short flag clusters (-l, -la, -w); a long option can carry a path (--files0-from=/etc/x)
            if any(a.startswith("--") or (a.startswith("-") and not a[1:].isalpha()) for a in rest):
                return False
            args = [a for a in rest if not a.startswith("-")]
            scope = writable if c == "mkdir -p" else allowed
            return all(_inside(a, scope, allowed[0]) for a in args)
    return False


def audit_transcript_file(
    path: Path, task_root: Path, allowed_extra: list[Path] | tuple[()] = (), commands: list[str] | None = None
) -> dict:
    """Flag tool calls in an agent transcript that name a path outside its task folder (absolute, ~ or relative,
    resolved from the task folder), write outside its out/ and scratch/ folders, run a Bash command that is not
    one of the task's exact commands or a plain in-folder ls/wc/mkdir -p, or use any tool not in ALLOWED_TOOLS.
    Works for cli transcripts and session-runner agents (Workflow/Agent transcripts) alike."""
    root = Path(task_root).resolve()
    allowed = [root] + [Path(p).resolve() for p in allowed_extra]
    writable = [root / "out", root / "scratch"]
    exact = task_commands(task_root) if commands is None else list(commands)
    flags, calls = [], 0
    written: set[str] = set()
    cwds: set[str] = set()
    prompts: list[str] = []
    for line in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(x, dict):
            continue
        if isinstance(x.get("cwd"), str):
            cwds.add(x["cwd"])
        content = (x.get("message") or {}).get("content") or []
        if x.get("type") == "user" or (x.get("message") or {}).get("role") == "user":
            # the prompt the agent was given: plain user text, never a tool result (which could be a file it read)
            if isinstance(content, str):
                prompts.append(content)
            else:
                prompts += [str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type") == "text"]
        if not isinstance(content, list):
            continue
        for c in content:
            if not isinstance(c, dict) or c.get("type") != "tool_use":
                continue
            calls += 1
            name, inp = c.get("name"), c.get("input") or {}
            if not isinstance(inp, dict):
                inp = {}
            if name not in ALLOWED_TOOLS:
                flags.append({"tool": name, "detail": "tool not allowed"})
                continue
            if name == "Bash":
                cmd = str(inp.get("command", ""))
                if not _bash_ok(cmd, exact, allowed, writable):
                    flags.append({"tool": name, "detail": "command not allowed", "command": cmd[:200]})
                continue
            paths = [str(inp[k]) for k in _PATH_KEYS if isinstance(inp.get(k), str) and inp[k]]
            if name in ("Glob", "Grep"):
                for k in ("pattern", "glob") if name == "Glob" else ("glob",):
                    g = inp.get(k)
                    if isinstance(g, str) and (r := _glob_root(g)) is not None:
                        paths.append(r)
            scope = writable if name in _WRITE_TOOLS else allowed
            for p in paths:
                if not _inside(p, scope, root):
                    flags.append({"tool": name, "path": p[:200]})
                elif name in _WRITE_TOOLS and (rp := _resolve(p, root)) is not None and rp.is_relative_to(root / "out"):
                    written.add(str(rp.relative_to(root / "out")))
            # absolute paths mentioned anywhere else in the input (kept from the first audit; content is not parsed)
            text = json.dumps(inp)
            for p in re.findall(r"(?<![\w.])(/(?:Users|private|tmp|Volumes|var)/[^\s\"'\\]+)", text):
                if p not in paths and not _inside(p, allowed) and "/.claude/projects/" not in p:
                    flags.append({"tool": name, "path": p[:200]})
    tid_file = root / TASK_ID_FILE
    tid = tid_file.read_text(encoding="utf-8").strip() if tid_file.is_file() else ""
    return {
        "audited": True,
        "transcript": str(path),
        "tool_calls": calls,
        "flags": flags[:50],
        "clean": not flags,
        "written": sorted(written),
        "in_task_folder": bool(cwds) and all(_resolve(c, root) == root for c in cwds),
        "task_id_in_prompt": bool(tid) and any(tid in t for t in prompts),
    }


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
    rec["audit"] = audit_transcript(res.get("session_id", ""), task.root, commands=task.commands)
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
        audit = audit_transcript_file(Path(transcript), task_root)
        bind_session_transcript(ledger, stage, Path(transcript), audit)
        rec["audit"] = audit
        rec["transcript_sha256"] = hashlib.sha256(Path(transcript).read_bytes()).hexdigest()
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


def bind_session_transcript(ledger: Path, stage: str, transcript: Path, audit: dict) -> None:
    """Refuse a transcript that isn't this task's run: it must have run in the task folder or have been given the
    task's prompt (which carries its task id), and must not be one already recorded for another stage. Whether
    it wrote the stage's outputs is checked when they are adopted (adoption_evidence)."""
    if not (audit.get("in_task_folder") or audit.get("task_id_in_prompt")):
        raise BookcapError(
            f"{transcript} is not this task's run: it neither ran in the task folder nor was given the task's "
            f"prompt (PROMPT.txt, with its task id). Record the transcript of the agent that ran that prompt, or "
            f"adopt the outputs yourself with --adopt-unaudited {stage} --note …"
        )
    resolved = str(Path(transcript).resolve())
    digest = hashlib.sha256(Path(transcript).read_bytes()).hexdigest()
    for r in read_jsonl(ledger):
        if r.get("stage") == stage or r.get("backend") != "session":
            continue
        a = r.get("audit") or {}
        same_path = a.get("transcript") and str(Path(a["transcript"]).resolve()) == resolved
        if same_path or r.get("transcript_sha256") == digest:
            raise BookcapError(
                f"{transcript} is already recorded for stage {r.get('stage')}; each stage needs its own run"
            )


# API-rate prices per token (USD) for the cost estimate of session-runner agents; the cli runner reports its own.
PRICES = {
    "claude-opus-5-5": {"in": 4e-6, "out": 20e-6, "cache_read": 0.2e-6, "cache_write_5m": 5e-6, "cache_write_1h": 8e-6}
}


def transcript_cost(path: Path) -> dict:
    """Tokens and an API-rate estimate from an agent transcript's per-request usage (each request counted once)."""
    seen: set = set()
    t: dict = {"requests": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0}
    t["usd"] = 0.0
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
        price = PRICES.get(m.get("model", ""))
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
        if price is None:  # no rate known for this model: no estimate rather than another model's rate
            t["usd"] = None
        elif t["usd"] is not None:
            t["usd"] += (
                vals["input"] * price["in"]
                + vals["output"] * price["out"]
                + vals["cache_read"] * price["cache_read"]
                + w5 * price["cache_write_5m"]
                + w1 * price["cache_write_1h"]
            )
    if t["usd"] is not None:
        t["usd"] = round(t["usd"], 2)
    return t


def write_json_safely(path: Path, obj) -> None:
    atomic_write_json(path, obj)
