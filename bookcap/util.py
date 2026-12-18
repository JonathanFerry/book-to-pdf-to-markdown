"""Crash-safe file primitives, hashing, locking and subprocess helpers.

Every durable write in the pipeline goes through `atomic_write_*`: write to a
temp file in the same directory, fsync it, rename over the target, fsync the
directory. A crash at any point leaves either the old file or the new file,
never a truncated one. Append-only journals use `append_jsonl`, which fsyncs
each record. A torn final line (crash mid-append) is skipped by `read_jsonl`,
which never changes the file, and is moved aside by `repair_jsonl_tail` (called
by the next `append_jsonl`) so that later records stay readable.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import functools
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class BookcapError(Exception):
    """Base error. `transient` errors may be retried by the queue."""

    transient = False


class TransientError(BookcapError):
    transient = True


class LockBusy(BookcapError):
    """Another bookcap process holds the lock (a book's, or the workspace's). `reason` says which, in words."""

    def __init__(self, message: str, reason: str = ""):
        super().__init__(message)
        self.reason = reason


class NeedsIntervention(BookcapError):
    """The job must pause; `instructions` tell the operator what to do."""

    def __init__(self, reason: str, instructions: str = "", code: str = "paused"):
        super().__init__(reason)
        self.reason = reason
        self.instructions = instructions
        self.code = code


class Skip(BookcapError):
    """The job cannot or must not be processed (e.g. encrypted, capture blocked)."""


# What counts as a letter, in every script: one definition for the whole package (the text checks, the
# ornament filter, the photo and EPUB counts). A letter is any Unicode letter (Latin, Cyrillic, Greek,
# Arabic, Hebrew, CJK ...); a digit is a decimal digit. Text is NFKC-normalized first, so a ligature ("ﬁ")
# counts as its letters and a full-width digit as the digit; superscript and subscript marks (a footnote's
# "¹") are dropped before that, so they don't join the word they mark.
_NOT_WORD_CHAR = re.compile(r"[\W_]+")
_NOT_LETTER = re.compile(r"[\W\d_]+")
_LETTER = re.compile(r"[^\W\d_]")
_WORD = re.compile(r"[^\W_]+")
# CJK radicals that fonts draw with an ideograph's glyph (PingFang through CoreText: Pages and Preview
# exports), so one extractor returns the radical and another the ideograph (pypdf "⺠", pdftotext "民").
# NFKC folds the Kangxi radicals (U+2F00-U+2FDF) but only two of the CJK Radicals Supplement; these are the
# rest that have an equivalent unified ideograph (Unicode's EquivalentUnifiedIdeograph.txt).
_CJK_RADICALS = {
    0x2E83: 0x4E5A, 0x2E87: 0x20628, 0x2E8E: 0x5140, 0x2E8F: 0x5C23, 0x2E90: 0x5C22, 0x2E92: 0x5DF3,
    0x2E93: 0x5E7A, 0x2E94: 0x5F51, 0x2E95: 0x5F50, 0x2E99: 0x6535, 0x2E9B: 0x65E1, 0x2E9E: 0x6B7A,
    0x2E9F: 0x6BCD, 0x2EA0: 0x6C11, 0x2EA2: 0x6C3A, 0x2EA4: 0x722B, 0x2EA6: 0x4E2C, 0x2EA8: 0x72AD,
    0x2EAB: 0x7F52, 0x2EAF: 0x7CF9, 0x2EB1: 0x7F53, 0x2EB2: 0x7F52, 0x2EB9: 0x8002, 0x2EBA: 0x8080,
    0x2EBE: 0x8279, 0x2EBF: 0x8279, 0x2EC1: 0x864E, 0x2EC3: 0x8980, 0x2EC4: 0x897F, 0x2EC5: 0x89C1,
    0x2EC6: 0x89D2, 0x2EC9: 0x8D1D, 0x2ECB: 0x8F66, 0x2ECC: 0x8FB6, 0x2ED1: 0x9577, 0x2ED2: 0x9578,
    0x2ED3: 0x957F, 0x2ED4: 0x95E8, 0x2ED6: 0x961D, 0x2ED8: 0x9752, 0x2ED9: 0x97E6, 0x2EDA: 0x9875,
    0x2EDB: 0x98CE, 0x2EDC: 0x98DE, 0x2EDD: 0x98DF, 0x2EDF: 0x98E0, 0x2EE2: 0x9A6C, 0x2EE3: 0x9AA8,
    0x2EE4: 0x9B3C, 0x2EE5: 0x9C7C, 0x2EE6: 0x9E1F, 0x2EE7: 0x5364, 0x2EE8: 0x9EA6, 0x2EE9: 0x9EC4,
    0x2EEA: 0x9EFE, 0x2EEB: 0x6589, 0x2EEC: 0x9F50, 0x2EED: 0x6B6F, 0x2EEE: 0x9F7F, 0x2EF0: 0x9F99,
    0x2EF1: 0x9F9C, 0x2EF2: 0x4E80, 0x2EF3: 0x9F9F,
}  # fmt: skip


@functools.lru_cache(maxsize=4096)
def _is_mark(c: str) -> bool:
    """A superscript or subscript character (a footnote mark "¹", "ⁿ", "₂"), a fraction ("½") or another
    number that is not a digit (a circled "①"): marks beside a word, not part of it."""
    return unicodedata.category(c) == "No" or unicodedata.decomposition(c).startswith(("<super>", "<sub>", "<fraction>"))  # fmt: skip


def normalize_text(s: str | None) -> str:
    """`s` as the text checks compare it: superscript and subscript marks, fractions and circled numbers
    replaced by spaces (`_is_mark`: "The Mill¹" is "The Mill ", as before 1.3.0), then NFKC (a ligature "ﬁ" is "fi", a
    full-width digit a digit, a Kangxi radical its ideograph) with the CJK radicals above folded to their
    ideographs. ASCII is returned as it is."""
    s = s or ""
    if s.isascii():
        return s
    s = "".join(" " if not c.isascii() and _is_mark(c) else c for c in s)
    return unicodedata.normalize("NFKC", s).translate(_CJK_RADICALS)


def word_chars(s: str | None, digits: bool = True, lower: bool = True) -> str:
    """The letters (any script) and, unless `digits` is False, the decimal digits of `s`, in order, with
    everything else (spaces, punctuation, symbols) removed; lower-cased unless `lower` is False. For ASCII
    text this is exactly [a-z0-9] after lower-casing."""
    s = (_NOT_WORD_CHAR if digits else _NOT_LETTER).sub("", normalize_text(s))
    return s.lower() if lower else s


def words(s: str | None, lower: bool = True, fold_accents: bool = False, cjk_pairs: bool = False) -> list[str]:
    """The words of `s` in any script: runs of letters and digits (what [a-z0-9]+ was for ASCII text), after
    `normalize_text`; lower-cased unless `lower` is False. `fold_accents` drops accents first (NFKD without
    combining marks: "André" is "andre", "й" is "и"), for matching titles and quotes typed without them.
    `cjk_pairs`: Chinese and Japanese, written without spaces, give each pair of neighbouring characters as a
    word (a lone character as itself), so a title matches inside a longer line ("粮仓" in "第三章粮仓")."""
    s = normalize_text(s)
    if fold_accents and not s.isascii():
        s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    found = _WORD.findall(s.lower() if lower else s)
    if not cjk_pairs or s.isascii():
        return found
    out: list[str] = []
    for w in found:
        for k, g in itertools.groupby(w, is_cjk):
            run = "".join(g)
            if k and len(run) > 1:
                out.extend(run[i : i + 2] for i in range(len(run) - 1))
            else:
                out.append(run)
    return out


_LINE_END_HYPHEN = re.compile(r"(?<=[^\W_])[-\u2010\u00ad]\n(?=([^\W\d_]))")


def join_line_hyphens(t: str) -> str:
    """A word broken by a hyphen at a line end, the next line going on in lower case ("prod-" / "ucts",
    "мель-" / "ница"), as one word: the hyphen and the line break removed. One rule for every reading
    that compares text across line ends."""
    return _LINE_END_HYPHEN.sub(lambda m: "" if m.group(1).islower() else m.group(0), t)


def is_cjk(c: str) -> bool:
    """`c` is a Han ideograph, kana or a CJK radical: a script written without spaces between words."""
    o = ord(c)
    return (
        0x2E80 <= o <= 0x2FDF  # radicals
        or 0x3040 <= o <= 0x30FF  # hiragana, katakana
        or 0x3400 <= o <= 0x4DBF
        or 0x4E00 <= o <= 0x9FFF
        or 0xF900 <= o <= 0xFAFF
        or 0x20000 <= o <= 0x3FFFF
    )


def has_letter(s: str | None) -> bool:
    """`s` holds at least one letter of any script."""
    return bool(_LETTER.search(s or ""))


def rtl_letters(s: str | None) -> int:
    """How many of `s`'s characters are right-to-left letters (Arabic, Hebrew, Syriac, Thaana ...)."""
    return sum(1 for c in s or "" if unicodedata.bidirectional(c) in ("R", "AL"))


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def fsync_dir(path: Path) -> None:
    """Flush a directory's entries (a rename into it) to disk; a directory that can't be opened is left as it is."""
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
        fsync_dir(path.parent)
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
        fsync_dir(dst.parent)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def read_json(path: Path | str, default: Any = None) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


TORN_SUFFIX = ".torn"
_TAIL_CHUNK = 64 * 1024


def _line_start(f, end: int) -> int:
    """Offset just after the last b"\n" before `end` (0 if none). Reads backwards
    in chunks, so the cost depends on the last line's length, not the file's."""
    pos = end
    while pos > 0:
        step = min(_TAIL_CHUNK, pos)
        pos -= step
        f.seek(pos)
        i = f.read(step).rfind(b"\n")
        if i >= 0:
            return pos + i + 1
    return 0


def _repair_tail_locked(f, path: Path) -> dict | None:
    size = f.seek(0, os.SEEK_END)
    if size == 0:
        return None
    f.seek(size - 1)
    has_newline = f.read(1) == b"\n"
    content_end = size - 1 if has_newline else size
    start = _line_start(f, content_end)
    f.seek(start)
    tail = f.read(content_end - start)
    if not tail.strip():
        return None
    try:
        json.loads(tail.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        pass
    else:
        if has_newline:
            return None
        f.seek(0, os.SEEK_END)  # a whole record that only lost its newline
        f.write(b"\n")
        f.flush()
        os.fsync(f.fileno())
        return {"action": "newline_restored", "offset": start, "bytes": len(tail)}
    side = path.with_name(path.name + TORN_SUFFIX)
    with open(side, "ab") as q:  # keep every damaged tail for diagnosis
        q.write(tail + b"\n")
        q.flush()
        os.fsync(q.fileno())
    f.truncate(start)
    f.flush()
    os.fsync(f.fileno())
    return {"action": "quarantined", "offset": start, "bytes": len(tail), "to": str(side)}


def repair_jsonl_tail(path: Path | str) -> dict | None:
    """Make a journal safe to append to after a crash mid-append.

    The final line is either a whole record (a missing newline is restored)
    or a torn one: its bytes are appended to `<journal>.torn` and cut
    from the journal, leaving every complete record in place. Returns what was
    done, or None when the journal was already clean. Corruption before the last
    line is not touched here; `read_jsonl` still reports it as an error."""
    path = Path(path)
    try:
        f = open(path, "r+b")  # noqa: SIM115  (closed by the `with f` below)
    except FileNotFoundError:
        return None
    with f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            return _repair_tail_locked(f, path)
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def append_jsonl(path: Path | str, record: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    with open(path, "a+b") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            _repair_tail_locked(f, path)
            f.seek(0, os.SEEK_END)
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def read_jsonl(path: Path | str) -> list[dict]:
    """Read a journal. A torn final record left by a crash is skipped (the file
    is not changed); a damaged record anywhere else is an error."""
    out: list[dict] = []
    try:
        with open(path, "rb") as f:
            lines = f.read().split(b"\n")
    except FileNotFoundError:
        return out
    last = len(lines) - 1
    while last >= 0 and not lines[last].strip():
        last -= 1
    for i, raw in enumerate(lines):
        if not raw.strip():
            continue
        try:
            out.append(json.loads(raw.decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError):
            if i == last:  # torn tail from a crash mid-append
                break
            raise BookcapError(f"corrupt journal record at line {i + 1} of {path}") from None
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


def md5_file(path: Path | str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


@contextlib.contextmanager
def file_lock(path: Path | str, blocking: bool = False, busy: str = "") -> Iterator[None]:
    """Exclusive advisory lock. Non-blocking by default: a second runner on the
    same book fails fast instead of interleaving writes. `busy` is the reason a held lock gives (LockBusy)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")  # noqa: SIM115  (held for the lock's lifetime)
    try:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(f.fileno(), flags)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise LockBusy(f"{busy} ({path})" if busy else f"another bookcap process holds {path}", busy) from e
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


def applescript_string(s: str) -> str:
    """The text of an AppleScript string literal: backslashes first, then double quotes."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def safe_filename(name: str, max_len: int = 120) -> str:
    bad = '/\\:*?"<>|\0'
    s = "".join("-" if c in bad else c for c in name).strip().strip(".")
    return s[:max_len] or "untitled"
