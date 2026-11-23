"""Crash-safe file primitives, hashing, locking and subprocess helpers.

Every durable write in the pipeline goes through `atomic_write_*`: write to a
temp file in the same directory, fsync it, rename over the target, fsync the
directory. A crash at any point leaves either the old file or the new file,
never a truncated one. Append-only journals use `append_jsonl`, which fsyncs
each record; a torn final line (crash mid-append) is detected and dropped by
`read_jsonl`.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator


class BookcapError(Exception):
    """Base error. `transient` errors may be retried by the queue."""

    transient = False


class TransientError(BookcapError):
    transient = True


class NeedsIntervention(BookcapError):
    """The job must pause; `instructions` tell the operator what to do."""

    def __init__(self, reason: str, instructions: str = "", code: str = "paused"):
        super().__init__(reason)
        self.reason = reason
        self.instructions = instructions
        self.code = code


class Skip(BookcapError):
    """The job cannot or must not be processed (e.g. encrypted, capture blocked)."""


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path | str, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def atomic_write_text(path: Path | str, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path | str, obj: Any) -> None:
    atomic_write_bytes(path, (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))


def atomic_copy(src: Path | str, dst: Path | str) -> None:
    """Copy src to dst atomically (temp + fsync + rename)."""
    src, dst = Path(src), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            shutil.copyfileobj(inp, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, dst)
        _fsync_dir(dst.parent)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def read_json(path: Path | str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def append_jsonl(path: Path | str, record: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def read_jsonl(path: Path | str) -> list[dict]:
    """Read a journal, dropping a torn trailing record left by a crash."""
    out: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().split("\n")
    except FileNotFoundError:
        return out
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            if i >= len(lines) - 2:  # torn tail only; corruption elsewhere is an error
                break
            raise BookcapError(f"corrupt journal record at line {i + 1} of {path}")
    return out


def rewrite_jsonl(path: Path | str, records: Iterable[dict]) -> None:
    text = "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in records)
    atomic_write_text(path, text)


def sha256_file(path: Path | str, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def md5_file(path: Path | str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


@contextlib.contextmanager
def file_lock(path: Path | str, blocking: bool = False) -> Iterator[None]:
    """Exclusive advisory lock. Non-blocking by default: a second runner on the
    same book fails fast instead of interleaving writes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(f.fileno(), flags)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise BookcapError(f"another bookcap process holds {path}") from e
            raise
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()}\n")
        f.flush()
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        f.close()


@dataclass
class RunResult:
    returncode: int
    stdout: str
    stderr: str
    elapsed: float


def run(cmd: list[str], timeout: float = 600, input_text: str | None = None, check: bool = True) -> RunResult:
    """Run a command with a hard timeout. Timeouts are transient errors."""
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise TransientError(f"timeout after {timeout}s: {cmd[0]}") from e
    except FileNotFoundError as e:
        raise BookcapError(f"required tool not found: {cmd[0]}") from e
    res = RunResult(p.returncode, p.stdout, p.stderr, time.monotonic() - t0)
    if check and p.returncode != 0:
        raise BookcapError(f"{Path(cmd[0]).name} exited {p.returncode}: {p.stderr.strip()[:500]}")
    return res


def dir_size(path: Path | str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(root, name)).st_size
    return total


def free_disk_bytes(path: Path | str) -> int:
    p = Path(path)
    while not p.exists():
        p = p.parent
    return shutil.disk_usage(p).free


def slugify(text: str, max_len: int = 48) -> str:
    out = []
    for ch in text.lower():
        if ch.isalnum():
            out.append(ch)
        elif out and out[-1] != "-":
            out.append("-")
    s = "".join(out).strip("-")
    return s[:max_len].rstrip("-") or "book"


def safe_filename(name: str, max_len: int = 120) -> str:
    bad = '/\\:*?"<>|\0'
    s = "".join("-" if c in bad else c for c in name).strip().strip(".")
    return s[:max_len] or "untitled"
