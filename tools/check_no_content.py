#!/usr/bin/env python3
"""Leak guard: refuse to commit or push book content, personal reading data or secrets.

Usage:
  python3 -I tools/check_no_content.py --staged        # pre-commit hook
  python3 -I tools/check_no_content.py --all           # every tracked file (pre-push, CI)
  python3 -I tools/check_no_content.py --paths a b     # specific files (tests)
  python3 -I tools/check_no_content.py --build-fingerprints [ROOT ...]

Checks, in order:
1. forbidden file types (PDF, EPUB, images, archives, databases, office files…);
2. forbidden names/paths (manifests, capture journals, OCR output, workspace folders,
   "Full Text …", "AI Summary …", highlight notes "Markdown: …");
3. size: any file over 300 KB;
4. secrets: tokens and private keys by pattern;
5. local denylist (optional): literal strings, one per line, in
   <workspace>/leakguard/denylist.txt — e-mail addresses, names, Drive ids you never
   want in Git. Kept outside the repository on purpose;
6. book text (optional): sampled 10-word shingles of your local book texts, built with
   --build-fingerprints into <workspace>/leakguard/shingles.txt. A passage of more
   than ~150 words from any fingerprinted text is caught with near certainty; a short
   quotation may not be (documented limitation).

Standard library only. Exit 1 if anything is found.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN_EXT = {
    ".pdf", ".epub", ".mobi", ".azw", ".azw3", ".djvu", ".cbz", ".cbr", ".ibooks",
    ".png", ".jpg", ".jpeg", ".heic", ".heif", ".webp", ".tif", ".tiff", ".gif", ".bmp",
    ".docx", ".doc", ".pptx", ".xlsx", ".odt", ".rtf", ".pages", ".key", ".numbers",
    ".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".npy", ".npz", ".sqlite", ".db", ".pkl",
    ".ttf", ".otf", ".woff", ".woff2", ".mp3", ".m4a", ".mp4", ".mov", ".pem", ".p12",
}
FORBIDDEN_NAME = [
    re.compile(r"(^|/)manifest\.json$"), re.compile(r"(^|/)(captures|events|uploads|results)\.jsonl$"),
    re.compile(r"(^|/)pages\.json$"), re.compile(r"(^|/)(captures|ocr|review|output|work|pages|books)/"),
    re.compile(r"BookCapture/"), re.compile(r"book-captures/"), re.compile(r"(^|/)Full Text", re.I),
    re.compile(r"(^|/)AI Summary", re.I), re.compile(r"(^|/)Markdown[:_ ]"), re.compile(r"(^|/)\.env(\.|$)"),
    re.compile(r"credentials?\.json$", re.I), re.compile(r"token\.json$", re.I), re.compile(r"client_secret", re.I),
    re.compile(r"(^|/)status\.(json|md)$"), re.compile(r"(^|/)RECOVERY"),
]
SECRET = [
    re.compile(r"gh[opsu]_[A-Za-z0-9]{30,}"), re.compile(r"github_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"), re.compile(r"\bsk-[A-Za-z0-9]{32,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"), re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"), re.compile(r"ya29\.[A-Za-z0-9_-]{20,}"),
    re.compile(r'"refresh_token"\s*:\s*"[^"]{10,}"'), re.compile(r"AIza[0-9A-Za-z_-]{35}"),
]
MAX_BYTES = 300_000
SHINGLE_K = 10
SAMPLE_MOD = 16
REPO = Path(__file__).resolve().parent.parent
GUARD_DIR = Path(os.environ.get("BOOKCAP_HOME", str(REPO.parent / "workspace"))) / "leakguard"
# Code folders are never fingerprinted as "book text" (they sit inside book-notes).
NOT_BOOK_TEXT = [REPO, REPO.parent / "upstream-book-capture"]
ALLOW_TEXT_FILES = {"LICENSE", "NOTICE.md"}


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def shingle_hashes(text: str, sample: bool = True):
    w = words(text)
    for i in range(len(w) - SHINGLE_K + 1):
        h = int.from_bytes(hashlib.sha1(" ".join(w[i:i + SHINGLE_K]).encode()).digest()[:8], "big")
        if not sample or h % SAMPLE_MOD == 0:
            yield h


def load_set(name: str) -> set:
    p = GUARD_DIR / name
    if not p.exists():
        return set()
    if name == "shingles.txt":
        return {int(x) for x in p.read_text().split() if x.strip()}
    return {ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def staged_files() -> list[tuple[str, bytes]]:
    out = []
    for name in git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0"):
        if name:
            blob = subprocess.run(["git", "show", f":{name}"], capture_output=True, check=True).stdout
            out.append((name, blob))
    return out


def tracked_files() -> list[tuple[str, bytes]]:
    out = []
    for name in git("ls-files", "-z").split("\0"):
        if name and Path(name).exists():
            out.append((name, Path(name).read_bytes()))
    return out


def check(files: list[tuple[str, bytes]]) -> list[str]:
    problems: list[str] = []
    deny = load_set("denylist.txt")
    shingles = load_set("shingles.txt")
    self_name = "tools/check_no_content.py"
    for name, data in files:
        low = name.lower()
        ext = Path(low).suffix
        if ext in FORBIDDEN_EXT:
            problems.append(f"{name}: file type {ext} is never committed (book content, images, binaries)")
            continue
        for pat in FORBIDDEN_NAME:
            if pat.search(name):
                problems.append(f"{name}: path looks like processing output or personal reading data ({pat.pattern})")
                break
        if len(data) > MAX_BYTES:
            problems.append(f"{name}: {len(data):,} bytes (limit {MAX_BYTES:,}); large files are not expected here")
        if b"\0" in data[:4096]:
            problems.append(f"{name}: binary file")
            continue
        text = data.decode("utf-8", errors="replace")
        if name != self_name:
            for pat in SECRET:
                if pat.search(text):
                    problems.append(f"{name}: looks like a secret ({pat.pattern[:30]}…)")
        for lit in deny:
            if lit and lit.lower() in text.lower():
                problems.append(f"{name}: contains a denylisted string (see {GUARD_DIR / 'denylist.txt'})")
                break
        if shingles and Path(name).name not in ALLOW_TEXT_FILES:
            hits = sum(1 for h in shingle_hashes(text) if h in shingles)
            if hits >= 2:
                problems.append(f"{name}: {hits} passages match fingerprinted book text")
    return problems


def strip_generated(text: str) -> str:
    """Drafts written by this tool (textexport) contain the tool's own boilerplate; keep only
    the book text so the code that writes the boilerplate is not flagged as a leak."""
    if 'method: "personal-book-capture' not in text[:3000]:
        return text
    text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)
    text = re.sub(r"^\*Conventions of this machine draft.*?\*\n", "", text, flags=re.S | re.M)
    return text.split("\n## Transcription notes")[0]


def build_fingerprints(roots: list[Path]) -> int:
    GUARD_DIR.mkdir(parents=True, exist_ok=True)
    hs: set[int] = set()
    n = 0
    for root in roots:
        for p in root.rglob("*"):
            if any(p.resolve().is_relative_to(x.resolve()) for x in NOT_BOOK_TEXT if x.exists()):
                continue
            if p.suffix.lower() in (".md", ".txt") and p.is_file():
                try:
                    t = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if len(t) < 2000:
                    continue
                hs.update(shingle_hashes(strip_generated(t)))
                n += 1
    (GUARD_DIR / "shingles.txt").write_text("\n".join(str(h) for h in sorted(hs)) + "\n")
    print(f"fingerprinted {n} text file(s): {len(hs):,} sampled shingles -> {GUARD_DIR / 'shingles.txt'}")
    return 0


def main(argv: list[str]) -> int:
    if "--build-fingerprints" in argv:
        roots = [Path(a).expanduser() for a in argv[argv.index("--build-fingerprints") + 1:]] or [
            Path.home() / "Documents/context/book-notes", GUARD_DIR.parent / "books"]
        return build_fingerprints([r for r in roots if r.exists()])
    if "--staged" in argv:
        files = staged_files()
    elif "--paths" in argv:
        files = [(p, Path(p).read_bytes()) for p in argv[argv.index("--paths") + 1:]]
    else:
        files = tracked_files()
    problems = check(files)
    if problems:
        print("leak guard: refusing — " + str(len(problems)) + " problem(s):", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        return 1
    print(f"leak guard: {len(files)} file(s) clean")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
