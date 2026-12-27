"""Wrapper around the compiled Swift helper `native/bookcap-native`.

The binary is rebuilt automatically when the Swift source is newer than it
(upstream's ensureVisionOCR only checked existence, so an edited source kept
serving a stale binary silently).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import platform
import subprocess
import threading
from pathlib import Path
from typing import Any

from .config import REPO_ROOT
from .util import BookcapError, TransientError, run

logger = logging.getLogger(__name__)

SRC = REPO_ROOT / "native" / "BookcapNative.swift"
BIN = REPO_ROOT / "native" / "bookcap-native"
_build_lock = threading.Lock()


def is_macos() -> bool:
    return platform.system() == "Darwin"


def ensure_built() -> Path:
    with _build_lock:
        if not SRC.exists():
            if BIN.exists():
                return BIN
            raise BookcapError(
                f"the native helper's source is missing ({SRC}); bookcap runs from a checkout of the repository "
                "(pip install -e .), not from a built wheel"
            )
        if BIN.exists() and BIN.stat().st_mtime >= SRC.stat().st_mtime:
            return BIN
        if not is_macos():
            raise BookcapError("bookcap-native requires macOS")
        tmp = BIN.with_suffix(".building")
        run(["swiftc", "-O", "-swift-version", "5", "-o", str(tmp), str(SRC)], timeout=600)
        os.replace(tmp, BIN)
        return BIN


class _OcrHelper:
    """One long-lived `bookcap-native ocr-batch` process that reads many single images.

    Every launch of the helper registers with the window server (it links AppKit for the capture
    commands), and the re-read steps OCR thousands of small strips per book. One process per strip
    means ~25 launches a second with two rebuild workers, and WindowServer, answering a permission
    check for each, can stop responding and end the login session. One helper per option set and
    Python process keeps that to a handful."""

    def __init__(self, opts: tuple):
        self.opts = opts
        self.p: Any = None  # the running helper (a Popen with pipes), or None
        self.lock = threading.Lock()

    def _start(self):
        self.p = subprocess.Popen(
            [str(ensure_built()), "ocr-batch", *self.opts],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def stop(self):
        if self.p is None:
            return
        if self.p.poll() is None:
            try:
                self.p.stdin.close()
                self.p.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                logger.debug("helper did not stop cleanly; killing it", exc_info=True)
                self.p.kill()
                self.p.wait()
        for f in (self.p.stdin, self.p.stdout):
            with contextlib.suppress(Exception):
                f.close()
        self.p = None

    def read(self, image: str, lang: str | None, timeout: float) -> dict:
        import select
        import tempfile

        with self.lock:
            if self.p is None or self.p.poll() is not None:
                self.stop()
                self._start()
            fd, out = tempfile.mkstemp(suffix=".json", prefix="bookcap-ocr-")
            os.close(fd)
            try:
                job = {"image": image, "out": out, **({"lang": lang} if lang else {})}
                self.p.stdin.write((json.dumps(job) + "\n").encode())
                self.p.stdin.flush()
                ready, _, _ = select.select([self.p.stdout], [], [], timeout)
                line = self.p.stdout.readline() if ready else b""
                if not line:
                    self.stop()  # hung or died: the next read starts a fresh one
                    raise TransientError(f"bookcap-native ocr: no answer in {timeout:.0f}s")
                reply = json.loads(line)
                if not reply.get("ok"):
                    raise BookcapError(f"bookcap-native ocr: {reply.get('error', 'failed')}")
                return json.loads(Path(out).read_text())
            except (BrokenPipeError, OSError) as e:
                self.stop()
                raise TransientError(f"bookcap-native ocr: helper failed ({e})") from e
            finally:
                Path(out).unlink(missing_ok=True)


_helpers: dict = {}
_helpers_lock = threading.Lock()


def _stop_helpers():
    for h in list(_helpers.values()):
        h.stop()


import atexit  # noqa: E402

atexit.register(_stop_helpers)


def _ocr_one(args: tuple, timeout: float) -> dict:
    """`ocr IMAGE [--lang L] [--no-correction] [--revision N] [--min-height F]` through a shared helper."""
    image, rest = args[0], list(args[1:])
    lang = None
    if "--lang" in rest:
        i = rest.index("--lang")
        lang = rest[i + 1] if i + 1 < len(rest) else None
        del rest[i : i + 2]
    key = tuple(rest)
    with _helpers_lock:
        h = _helpers.get(key) or _helpers.setdefault(key, _OcrHelper(key))
    return h.read(image, lang, timeout)


def call(*args: str, timeout: float = 120) -> dict:
    if args and args[0] == "ocr" and len(args) >= 2 and os.environ.get("BOOKCAP_OCR_SPAWN") != "1":
        return _ocr_one(tuple(args[1:]), timeout)
    exe = ensure_built()
    res = run([str(exe), *args], timeout=timeout, check=False)
    if res.returncode != 0:
        msg = res.stderr.strip()
        with contextlib.suppress(Exception):
            msg = json.loads(msg.splitlines()[-1]).get("error", msg)
        if res.returncode == 3:
            raise BookcapError(f"permission missing: {msg}")
        raise BookcapError(f"bookcap-native {args[0]}: {msg}")
    # split on "\n" only: str.splitlines() also splits on U+2028 etc., which occur in book text
    out = [ln for ln in res.stdout.strip().split("\n") if ln.strip()]
    return json.loads(out[-1]) if out else {}


def ocr(image: Path, out: Path, languages: str = "en-US", timeout: float = 300) -> dict:
    res = call("ocr", str(image), "--lang", languages, timeout=timeout)
    from .util import atomic_write_json

    atomic_write_json(out, res)
    return res


def ocr_batch(jobs: list[tuple[Path, Path]], languages: str = "en-US", timeout: float = 3600) -> list[dict]:
    """OCR many images in one Vision process. Each result is written atomically by the helper."""
    if not jobs:
        return []
    exe = ensure_built()
    payload = "".join(json.dumps({"image": str(i), "out": str(o)}) + "\n" for i, o in jobs)
    try:
        p = subprocess.run(
            [str(exe), "ocr-batch", "--lang", languages], input=payload, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired as e:
        raise TransientError(f"OCR batch timed out after {timeout}s") from e
    results = []
    for line in p.stdout.split("\n"):
        line = line.strip()
        if line:
            results.append(json.loads(line))
    if len(results) != len(jobs):
        raise TransientError(f"OCR batch returned {len(results)} of {len(jobs)} results (exit {p.returncode})")
    return results


def pdfcheck(pdf: Path, finds: list[str] | None = None, timeout: float = 300) -> dict:
    args = ["pdfcheck", str(pdf)]
    if finds:
        args += ["--find", "\x1f".join(finds)]
    return call(*args, timeout=timeout)


def pdftext(pdf: Path, timeout: float = 900) -> list[str]:
    """Every page's text as Preview copies it (PDFKit's page string)."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "pages.json"
        call("pdftext", str(pdf), str(out), timeout=timeout)
        return json.loads(out.read_text())["pages"]


def normalize(src: Path, dst: Path, max_dim: int | None = None, jpeg: float | None = None) -> dict:
    args = ["normalize", str(src), str(dst)]
    if max_dim:
        args += ["--max-dim", str(max_dim)]
    if jpeg:
        args += ["--jpeg", str(jpeg)]
    return call(*args, timeout=120)


def exif(path: Path) -> dict:
    return call("exif", str(path), timeout=60)


def session() -> dict:
    return call("session", timeout=30)


def frontmost() -> dict:
    return call("frontmost", timeout=30)


def windows(owner: str | None = None, pid: int | None = None, all_windows: bool = False) -> list[dict]:
    args = ["windows"]
    if owner:
        args += ["--owner", owner]
    if pid:
        args += ["--pid", str(pid)]
    if all_windows:
        args.append("--all")
    return call(*args, timeout=30)["windows"]


def screens() -> list[dict]:
    return call("screens", timeout=30)["screens"]


def key(pid: int, code: int, shift: bool = False, cmd: bool = False, alt: bool = False) -> dict:
    args = ["key", "--pid", str(pid), "--code", str(code)]
    if shift:
        args.append("--shift")
    if cmd:
        args.append("--cmd")
    if alt:
        args.append("--alt")
    return call(*args, timeout=30)


def activate(pid: int) -> dict:
    return call("activate", "--pid", str(pid), timeout=30)


def ax_texts(pid: int, max_n: int = 400, window: str | None = None) -> dict:
    args = ["ax-texts", "--pid", str(pid), "--max", str(max_n)]
    if window:
        args += ["--window", window]
    return call(*args, timeout=30)


_vision_languages: list[str] | None = None


def vision_languages() -> list[str] | None:
    """The OCR languages Apple Vision reads on this Mac ("en-US", "ru-RU", "zh-Hans" ...); None when they
    can't be asked (not macOS, or the helper failed)."""
    global _vision_languages
    if _vision_languages is None and is_macos():
        try:
            out = run([str(ensure_built()), "ocr-languages"], timeout=60).stdout.strip().splitlines()
            _vision_languages = list(json.loads(out[-1]).get("languages") or [])
        except (BookcapError, OSError, ValueError, IndexError):
            logger.debug("Vision's languages could not be read", exc_info=True)
            return None
    return _vision_languages


def spell_unknown(words: list[str], lang: str = "en") -> set[str]:
    """Words macOS's spell checker does not know (for flags only). Empty set off macOS."""
    words = sorted({w for w in words if w})
    if not words or not is_macos():
        return set()
    exe = ensure_built()
    p = subprocess.run(
        [str(exe), "spell", "--lang", lang], input="\n".join(words) + "\n", capture_output=True, text=True, timeout=300
    )
    if p.returncode != 0:
        return set()
    out = [ln for ln in p.stdout.strip().split("\n") if ln.strip()]
    return set(json.loads(out[-1]).get("unknown", [])) if out else set()
