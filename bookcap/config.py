"""Workspace location and safety limits.

The workspace holds every book-derived file: captures, OCR, manifests, PDFs,
logs. By default it is the `workspace` folder next to this repository
(../workspace), deliberately outside the Git repository;
BOOKCAP_HOME overrides it. Limits come from <workspace>/config.toml when
present; every key is optional.
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from .util import BookcapError, free_disk_bytes

REPO_ROOT = Path(__file__).resolve().parent.parent


class WorkspaceInRepoError(BookcapError):
    """The workspace would sit inside this Git checkout, where its book data could be committed."""


def workspace_root() -> Path:
    """$BOOKCAP_HOME (~ expanded; a relative path is taken from the current folder), else the folder
    `workspace` next to this repository. Used by bookcap, setup, the library scripts and the leak guard.
    Refuses a workspace equal to or inside the checkout, symlinks included; nothing is moved."""
    raw = os.environ.get("BOOKCAP_HOME")
    p = Path(raw).expanduser() if raw else REPO_ROOT.parent / "workspace"
    if not p.is_absolute():
        p = Path.cwd() / p
    real, repo = p.resolve(), REPO_ROOT.resolve()
    if real == repo or repo in real.parents:
        raise WorkspaceInRepoError(
            f"the workspace {p} is inside this repository ({repo}). Everything in a workspace is book data "
            f"and must stay outside Git. Set BOOKCAP_HOME to a folder outside the repository (for example "
            f"~/bookcap-workspace) and move any existing workspace there yourself; nothing was moved."
        )
    return p


@dataclass
class Limits:
    # Concurrency
    max_ocr_workers: int = 3  # parallel Vision OCR processes
    max_ai_concurrency: int = 2  # advice printed with `review export` (agents are dispatched by you)
    # Retries / timeouts
    max_retries: int = 3  # transient-failure retries per stage
    backoff_base_s: float = 5.0  # exponential backoff base (5, 10, 20 … capped)
    backoff_max_s: float = 300.0
    stage_timeout_s: float = 6 * 3600  # batch runs: no retry after a stage has run this long (checked between tries)
    tool_timeout_s: float = 900  # NOT ENFORCED: accepted for old configs; each tool call has its own timeout
    # Capture safety
    max_screens_per_book: int = 4000  # hard stop -> PAUSED, never "complete"
    max_capture_minutes: float = 600
    settle_timeout_s: float = 8.0  # wait for a page transition to settle
    settle_poll_s: float = 0.25
    settle_stable_frames: int = 2  # consecutive identical frames = settled
    nav_retries: int = 2  # re-sends of a page turn that did not register
    fast_rewind_gap_s: float = 0.15  # pause between "previous" presses when rewinding by page number
    verify_mode: str = "location"  # location | every | sample | off. location: the reader's page number
    # +1 proves adjacency; otherwise the back-step proof runs
    verify_sample_every: int = 10
    same_pixel_delta: int = 2  # grey levels a pixel may change and still be "the same screen"
    same_fraction: float = 0.00002  # share of pixels allowed beyond that (a caret)
    # Disk
    min_free_disk_gb: float = 10.0  # refuse to start / pause below this
    max_book_cache_gb: float = 8.0  # per-book processing cache
    # Batch
    max_books_per_batch: int = 10
    # AI (multimodal review) budget; estimated tokens, see review.py
    ai_token_budget_per_book: int = 250_000
    ai_token_budget_per_batch: int = 1_500_000  # NOT ENFORCED: accepted for old configs
    # Production (summary) agents
    max_agent_attempts: int = 2  # launches per agent stage before the book goes to NEEDS_REVIEW
    max_agent_usd_per_book: float = 60.0  # API-rate estimate reported by the CLI (cli runner); 0 = no cap
    max_agent_usd_per_batch: float = 400.0  # NOT ENFORCED: accepted for old configs
    agent_timeout_write_s: float = 3 * 3600
    agent_timeout_review_s: float = 2 * 3600
    agent_timeout_recheck_s: float = 3600
    # OCR quality thresholds
    low_confidence_line: float = 0.5
    low_confidence_page: float = 0.80
    pdf_jpeg_quality: float = 0.82


@dataclass
class Config:
    home: Path = field(default_factory=workspace_root)
    limits: Limits = field(default_factory=Limits)
    ocr_languages: str = "en-US"
    uploads_enabled: bool = False  # Drive uploads stay off until the operator authorizes them
    agent_cli: str = "claude"  # Claude Code CLI for the cli runner
    agent_model: str = "claude-opus-5-5"  # the same capable model for writing, validation and correction
    agent_effort: str = ""  # empty = the CLI's default effort
    drive: dict = field(default_factory=dict)  # folder ids, from config.toml [drive]; never in Git
    # The optional summary hand-off (contrib/bookcap_contrib/handoff.py): off by default, so a converted book
    # ends at PDF_READY. `summary_handoff = true` in config.toml turns it on: every converted book then gets
    # output/SUMMARY_HANDOFF.md, its Markdown header names the summary framework, and it ends at
    # SUMMARY_PENDING, ready for `bin/bookcap produce`.
    summary_handoff: bool = False
    summary_framework_dir: Path | None = (
        None  # config.toml summary_framework_dir; default <workspace>/summary-framework
    )

    def __post_init__(self):
        if self.summary_framework_dir is None:
            self.summary_framework_dir = self.home / "summary-framework"

    def disk_low(self) -> bool:
        """Free space in the workspace is below limits.min_free_disk_gb: no new work is started."""
        return free_disk_bytes(self.home) < self.limits.min_free_disk_gb * 1e9

    @property
    def end_state(self) -> str:
        """Where `run` takes a book by default: SUMMARY_PENDING with the summary hand-off on, else PDF_READY."""
        return "SUMMARY_PENDING" if self.summary_handoff else "PDF_READY"

    @property
    def books_dir(self) -> Path:
        return self.home / "books"

    @property
    def queue_dir(self) -> Path:
        return self.home / "queue"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def gui_lock(self) -> Path:
        return self.home / "locks" / "gui.lock"


# Limits that must be above zero (a zero worker count or timeout would stall or fail every run), and
# shares that must lie between 0 and 1. Every other limit must be zero or more.
_POSITIVE = {
    "max_ocr_workers",
    "max_ai_concurrency",
    "stage_timeout_s",
    "tool_timeout_s",
    "max_screens_per_book",
    "max_capture_minutes",
    "settle_timeout_s",
    "settle_poll_s",
    "settle_stable_frames",
    "max_books_per_batch",
    "max_agent_attempts",
    "agent_timeout_write_s",
    "agent_timeout_review_s",
    "agent_timeout_recheck_s",
    "verify_sample_every",
}
_SHARE = {"low_confidence_line", "low_confidence_page", "pdf_jpeg_quality", "same_fraction"}


# Limits a config may still set but nothing reads; setting one prints a note instead of failing.
UNENFORCED = {
    "tool_timeout_s": "each external tool call has its own fixed timeout",
    "ai_token_budget_per_batch": "only ai_token_budget_per_book is checked",
    "max_agent_usd_per_batch": "only max_agent_usd_per_book is checked",
}


class ConfigError(BookcapError):
    """A setting in config.toml or a batch file that has the wrong type or range. The message names
    the file and the key and gives a safe example; it never repeats the value (which may be private)."""


def require_bool(path: Path | str, key: str, value) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(
            f"{path}: '{key}' must be true or false, a TOML boolean without quotes (for example: {key} = false)"
        )
    return value


_CHOICES = {"verify_mode": ("location", "every", "sample", "off")}


def _check_limit(path: Path, key: str, kind: str, value):
    if kind == "str":
        if value not in _CHOICES.get(key, (value,)) or not isinstance(value, str):
            raise ConfigError(f"{path}: limits.{key} must be one of {', '.join(_CHOICES[key])} (quoted)")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind == "int" and not isinstance(value, int)):
        raise ConfigError(
            f"{path}: limits.{key} must be {'a whole number' if kind == 'int' else 'a number'}, "
            f"without quotes (for example: {key} = {getattr(Limits(), key)})"
        )
    if value < 0 or (key in _POSITIVE and value == 0) or (key in _SHARE and value > 1):
        rng = "between 0 and 1" if key in _SHARE else "above zero" if key in _POSITIVE else "zero or more"
        raise ConfigError(f"{path}: limits.{key} must be {rng} (default {getattr(Limits(), key)})")
    return float(value) if kind == "float" else value


def load_config(home: Path | None = None) -> Config:
    cfg = Config(home=home or workspace_root())
    path = cfg.home / "config.toml"
    if path.exists():
        try:
            with open(path, "rb") as f:
                data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path} is not valid TOML: {e}") from None
        lim = data.get("limits", {})
        if not isinstance(lim, dict):
            raise ConfigError(f"{path}: 'limits' must be a table ([limits])")
        known = {f.name: f.type for f in fields(Limits)}
        for k, v in lim.items():
            if k not in known:
                raise ConfigError(f"{path}: unknown limit '{k}'")
            setattr(cfg.limits, k, _check_limit(path, k, str(known[k]), v))
            if k in UNENFORCED:
                print(f"note: {path}: limit '{k}' is accepted but not enforced ({UNENFORCED[k]})", file=sys.stderr)
        for k in ("ocr_languages", "agent_cli", "agent_model", "agent_effort", "summary_framework_dir"):
            if k in data and not isinstance(data[k], str):
                raise ConfigError(f"{path}: '{k}' must be a quoted string")
        if "ocr_languages" in data:
            cfg.ocr_languages = data["ocr_languages"]
        if "summary_handoff" in data:
            cfg.summary_handoff = require_bool(path, "summary_handoff", data["summary_handoff"])
        if "uploads_enabled" in data:
            cfg.uploads_enabled = require_bool(path, "uploads_enabled", data["uploads_enabled"])
        if "drive" in data:
            if not isinstance(data["drive"], dict):
                raise ConfigError(f"{path}: 'drive' must be a table ([drive])")
            cfg.drive = dict(data["drive"])
        for k in ("agent_cli", "agent_model", "agent_effort"):
            if k in data:
                setattr(cfg, k, data[k])
        if "summary_framework_dir" in data:
            cfg.summary_framework_dir = Path(data["summary_framework_dir"]).expanduser()
    return cfg
