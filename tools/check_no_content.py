#!/usr/bin/env python3
"""Leak guard: refuse to commit or push book content, personal reading data or secrets.

Usage:
  python3 -I tools/check_no_content.py --staged        # pre-commit hook
  python3 -I tools/check_no_content.py --all           # every tracked file (pre-push, CI)
  python3 -I tools/check_no_content.py --pre-push      # every file version + message being pushed (stdin from git)
  python3 -I tools/check_no_content.py --paths a b     # specific files (tests)
  python3 -I tools/check_no_content.py --message FILE      # commit-msg hook
  python3 -I tools/check_no_content.py --build-titles BOOKLIST.xlsx
  python3 -I tools/check_no_content.py --build-fingerprints [ROOT ...]

Checks, in order:
1. forbidden file types (PDF, EPUB, images, archives, databases, office files, and data
   exports such as .csv/.tsv/.json, apart from the config files in ALLOW_DATA_FILES);
2. forbidden names/paths (manifests, capture journals, OCR output, workspace folders,
   "Full Text …", "AI Summary …", highlight notes "Markdown: …");
3. size: any file over 300 KB;
4. secrets: tokens and private keys by pattern;
5. local denylist (optional): literal strings, one per line, in
   <workspace>/leakguard/denylist.txt — e-mail addresses, names, Drive ids you never
   want in Git. Kept outside the repository on purpose;
6. book titles (optional), in file contents and in file names and paths: every title on your reading list, in
   <workspace>/leakguard/titles.txt (built with --build-titles from an export of the
   Book List .xlsx) plus hand-added short forms in titles-extra.txt. Matched without
   regard to case, line breaks or comment markers.
7. book text (optional): sampled 10-word shingles of your local book texts, built with
   --build-fingerprints into <workspace>/leakguard/shingles.txt. A passage of more
   than ~150 words from any fingerprinted text is caught with near certainty; a short
   quotation may not be (documented limitation).

Commit messages get checks 4-6 (secrets, denylist, titles): --message for the commit-msg hook,
--pre-push for the messages being pushed, --all for every message on the branch. --pre-push also
checks the names of the branches and tags being pushed (they are public once pushed).

Standard library only. Exit 1 if anything is found.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

FORBIDDEN_EXT = {
    ".pdf",
    ".epub",
    ".mobi",
    ".azw",
    ".azw3",
    ".djvu",
    ".cbz",
    ".cbr",
    ".ibooks",
    ".png",
    ".jpg",
    ".jpeg",
    ".heic",
    ".heif",
    ".webp",
    ".tif",
    ".tiff",
    ".gif",
    ".bmp",
    ".docx",
    ".doc",
    ".pptx",
    ".xlsx",
    ".xls",
    ".ods",
    # reading-list and highlight exports (Goodreads, StoryGraph, Books/Kindle export tools)
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".odt",
    ".rtf",
    ".pages",
    ".key",
    ".numbers",
    ".zip",
    ".tar",
    ".gz",
    ".tgz",
    ".7z",
    ".rar",
    ".npy",
    ".npz",
    ".sqlite",
    ".db",
    ".pkl",
    ".ttf",
    ".otf",
    ".woff",
    ".woff2",
    ".mp3",
    ".m4a",
    ".mp4",
    ".mov",
    ".pem",
    ".p12",
}
FORBIDDEN_NAME = [
    re.compile(r"(^|/)manifest\.json$"),
    re.compile(r"(^|/)(captures|events|uploads|results)\.jsonl$"),
    re.compile(r"(^|/)pages\.json$"),
    re.compile(r"(^|/)(captures|ocr|review|output|work|pages|books)/"),
    re.compile(r"BookCapture/"),
    re.compile(r"book-captures/"),
    re.compile(r"(^|/)Full Text", re.I),
    re.compile(r"(^|/)AI Summary", re.I),
    re.compile(r"(^|/)Markdown[:_ ]"),
    re.compile(r"(^|/)\.env(\.|$)"),
    re.compile(r"credentials?\.json$", re.I),
    re.compile(r"token\.json$", re.I),
    re.compile(r"client_secret", re.I),
    re.compile(r"(^|/)status\.(json|md)$"),
    re.compile(r"(^|/)RECOVERY"),
    # a workspace's own files, wherever they turn up: settings with paths and Drive ids, the reading
    # inventory, review pages (they embed page images), queue/regression/lock/log folders, databases
    re.compile(r"(^|/)(config|library)\.toml$"),
    re.compile(r"(^|/)inventory\.csv$"),
    re.compile(r"(^|/)review\.html$"),
    re.compile(r"(^|/)(workspace|leakguard|queue|regression|locks|logs|qa|notes|drive)/"),
    re.compile(r"\.(sqlite3?|db)(-[a-z]+)?$"),
]
SECRET = [
    re.compile(r"gh[oprsu]_[A-Za-z0-9]{30,}"),  # GitHub OAuth, refresh, server, user and personal tokens
    re.compile(r"github_pat_[A-Za-z0-9_]{40,}"),  # GitHub fine-grained token
    re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),  # Anthropic
    re.compile(r"\bsk-[A-Za-z0-9]{32,}"),  # OpenAI (legacy)
    re.compile(r"\bsk-(?:proj|svcacct|admin|or-v1)-[A-Za-z0-9_-]{20,}"),  # OpenAI project/service, OpenRouter
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"(?i)aws_secret_access_key\s*[=:]\s*[\"']?[A-Za-z0-9/+]{40}"),  # AWS secret key
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"xox[abeprs]-[A-Za-z0-9-]{10,}"),  # Slack tokens
    re.compile(r"xapp-\d-[A-Za-z0-9-]{10,}"),  # Slack app-level token
    re.compile(r"hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9_/-]{20,}"),  # Slack webhook URL
    re.compile(r"ya29\.[A-Za-z0-9_-]{20,}"),  # Google OAuth access token
    re.compile(r"GOCSPX-[A-Za-z0-9_-]{20,}"),  # Google OAuth client secret
    re.compile(r'"refresh_token"\s*:\s*"[^"]{10,}"'),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),  # Google API key
    re.compile(r"\b[rs]k_live_[A-Za-z0-9]{20,}"),  # Stripe live secret or restricted key
    re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"),  # npm
    re.compile(r"\bhf_[A-Za-z0-9]{34,}\b"),  # Hugging Face
]
MAX_BYTES = 300_000
SHINGLE_K = 10
SAMPLE_MOD = 16
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from bookcap.config import workspace_root  # noqa: E402  (same workspace as bookcap; refuses one in the repo)

GUARD_DIR = workspace_root() / "leakguard"
# Code folders are never fingerprinted as "book text" (they sit inside book-notes).
NOT_BOOK_TEXT = [REPO, REPO.parent / "upstream-book-capture"]
ALLOW_TEXT_FILES = {"LICENSE", "LICENSE-UPSTREAM-MIT", "NOTICE"}
# The only paths that may have an otherwise refused data extension (.json): tool configuration the repo may
# share. They still get every other check. Each needs a matching "!" line in .gitignore
# (tests/test_gitignore_sync.py).
ALLOW_DATA_FILES = (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json")
# README screenshots and GIFs. Make them from the invented demo book (examples/demo.py) only.
DOC_IMAGE_DIR = "docs/img/"
DOC_IMAGE_EXT = {".png", ".gif", ".jpg", ".jpeg", ".webp"}
DOC_IMAGE_MAX_BYTES = 2_000_000


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def shingle_hashes(text: str, sample: bool = True):
    w = words(text)
    for i in range(len(w) - SHINGLE_K + 1):
        h = int.from_bytes(hashlib.sha1(" ".join(w[i : i + SHINGLE_K]).encode()).digest()[:8], "big")
        if not sample or h % SAMPLE_MOD == 0:
            yield h


def load_set(name: str) -> set:
    p = GUARD_DIR / name
    if not p.exists():
        return set()
    if name == "shingles.txt":
        return {int(x) for x in p.read_text().split() if x.strip()}
    return {ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")}


NORM = re.compile(r"(?:\s|#|\*|//|_|-|\.)+")
APOSTROPHES = re.compile(r"['\u2018\u2019\u02bc`\u00b4]")  # straight, curly, modifier letter, backtick, acute
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")  # orchardLedger, HTMLLedger -> word starts


def norm(text: str) -> str:
    """Lowercase, apostrophes dropped (straight or curly alike), and runs of whitespace, comment markers,
    underscores, hyphens and dots as one space, so a title split across lines or written as a slug or a
    dotted name still matches."""
    return " " + NORM.sub(" ", APOSTROPHES.sub("", text).lower()) + " "


def load_titles() -> list[str]:
    out = []
    for name in ("titles.txt", "titles-extra.txt"):
        for t in load_set(name):
            n = norm(t).strip()
            if n:
                out.append(n)
    return sorted(set(out), key=len, reverse=True)


def title_hits(text: str, titles: list[str]) -> list[str]:
    """The titles `text` names, as written or in CamelCase (TheOrchardLedger, theOrchardLedger)."""
    forms = [norm(text)]
    split = CAMEL.sub(" ", text)
    if split != text:
        forms.append(norm(split))
    return [t for t in titles if any(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", n) for n in forms)]


def build_titles(xlsx: Path) -> int:
    """Titles from the Book List export: every cell "Title by Author" on any sheet. Writes the
    full title and, when it has a subtitle, the part before the colon (if 2+ words)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(xlsx) as z:
        root = ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
    cells = ["".join(x.text or "" for x in si.iter(f"{{{ns['m']}}}t")) for si in root.findall("m:si", ns)]
    titles: set[str] = set()
    for c in cells:
        if " by " not in c:
            continue
        title = c.rsplit(" by ", 1)[0].strip()
        for cand in {title, title.split(":")[0].strip()}:
            if len(cand.split()) >= 2 or (cand == title and len(cand) >= 6):
                titles.add(cand)
    GUARD_DIR.mkdir(parents=True, exist_ok=True)
    (GUARD_DIR / "titles.txt").write_text(
        "# Generated by check_no_content.py --build-titles; do not edit (use titles-extra.txt).\n"
        + "\n".join(sorted(titles))
        + "\n",
        encoding="utf-8",
    )
    print(f"{len(titles)} title(s) -> {GUARD_DIR / 'titles.txt'}")
    return 0


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def staged_files() -> list[tuple[str, bytes]]:
    out = []
    for name in git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split("\0"):
        if name:
            blob = subprocess.run(["git", "show", f":{name}"], capture_output=True, check=True).stdout
            out.append((name, blob))
    return out


ZERO = "0" * 40


def outgoing_commits(push_lines: str) -> list[str]:
    """The commits a push would send, from the lines git gives a pre-push hook:
    `<local ref> <local sha> <remote ref> <remote sha>`. A deletion sends nothing; a new branch, or a
    remote tip this clone doesn't have (a force push), sends what no remote-tracking branch has yet."""
    commits: list[str] = []
    for line in push_lines.splitlines():
        parts = line.split()
        if len(parts) != 4 or parts[1] == ZERO:
            continue
        local, remote = parts[1], parts[3]
        known = (
            remote != ZERO
            and subprocess.run(["git", "cat-file", "-e", f"{remote}^{{commit}}"], capture_output=True).returncode == 0
        )
        rng = [f"{remote}..{local}"] if known else [local, "--not", "--remotes"]
        for c in git("rev-list", *rng).split():
            if c not in commits:
                commits.append(c)
    return commits


def outgoing_files(commits: list[str]) -> list[tuple[str, bytes]]:
    """Every file version added or changed by these commits (merges compared with each parent),
    each distinct blob once, whatever the working folder holds now."""
    seen: set[str] = set()
    out = []
    for c in commits:
        raw = git("diff-tree", "-r", "-m", "--root", "--no-commit-id", "-z", "--diff-filter=ACMRT", c)
        fields = raw.split("\0")
        i = 0
        while i < len(fields) - 1:
            meta = fields[i].split()
            if len(meta) < 5:
                i += 1
                continue
            blob, status = meta[3], meta[4]
            i += 1
            if status.startswith(("R", "C")):
                i += 1  # renames and copies list the old path first
            name = fields[i]
            i += 1
            if blob in seen or blob == ZERO or meta[1] == "160000":
                continue
            seen.add(blob)
            data = subprocess.run(["git", "cat-file", "blob", blob], capture_output=True, check=True).stdout
            out.append((name, data))
    return out


def tracked_files() -> list[tuple[str, bytes]]:
    out = []
    for name in git("ls-files", "-z").split("\0"):
        if name and Path(name).exists():
            out.append((name, Path(name).read_bytes()))
    return out


def message_problems(label: str, text: str, deny: set, titles: list[str]) -> list[str]:
    """What a commit message must not carry: a reading-list title, a denylisted string or a secret."""
    out = []
    hits = title_hits(text, titles) if titles else []
    if hits:
        out.append(f'{label} names a book from your reading list (e.g. "{hits[0].strip()}")')
    low = text.lower()
    if any(lit and lit.lower() in low for lit in deny):
        out.append(f"{label} contains a denylisted string (see {GUARD_DIR / 'denylist.txt'})")
    for pat in SECRET:
        if pat.search(text):
            out.append(f"{label} looks like it contains a secret ({pat.pattern[:30]}…)")
            break
    return out


def path_problems(label: str, name: str, deny: set, titles: list[str]) -> list[str]:
    """A file, branch or tag name must not carry a reading-list title or a denylisted string either.
    Path separators and dots count as spaces, so "the.orchard.ledger/notes" matches like "the orchard ledger"."""
    spaced = re.sub(r"[./+]+", " ", name)
    hits = (title_hits(name, titles) or title_hits(spaced, titles)) if titles else []
    out = []
    if hits:
        out.append(f'{label} names a book from your reading list (e.g. "{hits[0].strip()}")')
    low = name.lower()
    if any(lit and lit.lower() in low for lit in deny):
        out.append(f"{label} contains a denylisted string (see {GUARD_DIR / 'denylist.txt'})")
    return out


def pushed_ref_names(push_lines: str) -> list[str]:
    """The local and remote ref names of a push (not of a deletion: that removes a name, it doesn't publish one)."""
    names: list[str] = []
    for line in push_lines.splitlines():
        parts = line.split()
        if len(parts) != 4 or parts[1] == ZERO:
            continue
        for ref in (parts[0], parts[2]):
            if ref not in names and ref != "HEAD":
                names.append(ref)
    return names


# What a forbidden file starts with, whatever it is named: a renamed PDF or image is still refused.
MAGIC = (
    (b"%PDF-", "PDF"),
    (b"PK\x03\x04", "zip archive (EPUB, Office file)"),
    (b"\x89PNG\r\n\x1a\n", "PNG image"),
    (b"\xff\xd8\xff", "JPEG image"),
    (b"GIF87a", "GIF image"),
    (b"GIF89a", "GIF image"),
    (b"II*\x00", "TIFF image"),
    (b"MM\x00*", "TIFF image"),
    (b"SQLite format 3\x00", "SQLite database"),
)


def binary_kind(data: bytes) -> str | None:
    """Why `data` is not a text file that may be committed (whatever its name says), or None."""
    for magic, what in MAGIC:
        if data.startswith(magic):
            return f"binary file ({what}, by its content)"
    if data[4:8] == b"ftyp":
        return "binary file (HEIC or MP4, by its content)"
    if b"\0" in data:  # the whole file: a small PDF can keep its first NUL past the first few KB
        return "binary file"
    return None


def check(files: list[tuple[str, bytes]]) -> list[str]:
    problems: list[str] = []
    deny = load_set("denylist.txt")
    shingles = load_set("shingles.txt")
    titles = load_titles()
    self_name = "tools/check_no_content.py"
    for name, data in files:
        low = name.lower()
        ext = Path(low).suffix
        problems += path_problems(f"{name}: the file name", name, deny, titles)
        if name.startswith(DOC_IMAGE_DIR) and ext in DOC_IMAGE_EXT:
            if len(data) > DOC_IMAGE_MAX_BYTES:
                problems.append(f"{name}: {len(data):,} bytes (limit {DOC_IMAGE_MAX_BYTES:,} for docs images)")
            continue
        if ext in FORBIDDEN_EXT and name not in ALLOW_DATA_FILES:
            problems.append(
                f"{name}: file type {ext} is never committed (book content, images, binaries, data exports)"
            )
            continue
        for pat in FORBIDDEN_NAME:
            if pat.search(name):
                problems.append(f"{name}: path looks like processing output or personal reading data ({pat.pattern})")
                break
        if len(data) > MAX_BYTES:
            problems.append(f"{name}: {len(data):,} bytes (limit {MAX_BYTES:,}); large files are not expected here")
        kind = binary_kind(data)
        if kind:
            problems.append(f"{name}: {kind}")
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
        hits = title_hits(text, titles) if titles else []
        if hits:
            problems.append(f'{name}: names {len(hits)} book(s) from your reading list (e.g. "{hits[0].strip()}")')
        if shingles and Path(name).name not in ALLOW_TEXT_FILES:
            hits = sum(1 for h in shingle_hashes(text) if h in shingles)
            if hits >= 2:
                problems.append(f"{name}: {hits} passages match fingerprinted book text")
    return problems


def strip_generated(text: str) -> str:
    """Drafts written by this tool (textexport) contain the tool's own boilerplate; keep only
    the book text so the code that writes the boilerplate is not flagged as a leak."""
    head = text[:3000]
    # drafts made before the rename say personal-book-capture
    if 'method: "book-to-pdf-to-markdown' not in head and 'method: "personal-book-capture' not in head:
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


def default_roots() -> list[Path]:
    """<workspace>/books, plus notes_root from <workspace>/library.toml when it is set."""
    roots = [GUARD_DIR.parent / "books"]
    lib = GUARD_DIR.parent / "library.toml"
    if lib.exists():
        import tomllib

        notes = tomllib.loads(lib.read_text(encoding="utf-8")).get("notes_root")
        if isinstance(notes, str) and notes:
            roots.append(Path(notes).expanduser())
    return roots


def main(argv: list[str]) -> int:
    if "--build-fingerprints" in argv:
        roots = [Path(a).expanduser() for a in argv[argv.index("--build-fingerprints") + 1 :]] or default_roots()
        return build_fingerprints([r for r in roots if r.exists()])
    if "--build-titles" in argv:
        return build_titles(Path(argv[argv.index("--build-titles") + 1]).expanduser())
    if "--message" in argv:
        msg = Path(argv[argv.index("--message") + 1]).read_text(encoding="utf-8", errors="replace")
        msg = "\n".join(ln for ln in msg.splitlines() if not ln.startswith("#"))
        problems = message_problems("commit message", msg, load_set("denylist.txt"), load_titles())
        if problems:
            print("leak guard: refusing commit message:", file=sys.stderr)
            for p in problems:
                print("  - " + p, file=sys.stderr)
            if any("reading list" in p for p in problems):
                print('Use a neutral label such as "Book 12" for a book.', file=sys.stderr)
            return 1
        return 0
    if "--pre-push" in argv:
        push_lines = sys.stdin.read()
        commits = outgoing_commits(push_lines)
        files = outgoing_files(commits)
        problems = check(files)
        titles, deny = load_titles(), load_set("denylist.txt")
        for ref in pushed_ref_names(push_lines):
            problems += path_problems(f"ref {ref}", ref, deny, titles)
        for c in commits:
            problems += message_problems(f"commit {c[:7]} message", git("show", "-s", "--format=%B", c), deny, titles)
        if problems:
            print(
                f"leak guard: refusing push — {len(problems)} problem(s) in {len(commits)} outgoing commit(s):",
                file=sys.stderr,
            )
            for p in problems:
                print("  - " + p, file=sys.stderr)
            return 1
        print(f"leak guard: {len(commits)} outgoing commit(s), {len(files)} file version(s) clean")
        return 0
    if "--staged" in argv:
        files = staged_files()
    elif "--paths" in argv:
        files = [(p, Path(p).read_bytes()) for p in argv[argv.index("--paths") + 1 :]]
    else:
        files = tracked_files()
    problems = check(files)
    if "--all" in argv:
        titles, deny = load_titles(), load_set("denylist.txt")
        log = git("log", "--format=%H%x00%B%x01")
        for entry in log.split("\x01"):
            if "\x00" in entry:
                sha, body = entry.strip().split("\x00", 1)
                problems += message_problems(f"commit {sha[:7]} message", body, deny, titles)
    if problems:
        print("leak guard: refusing — " + str(len(problems)) + " problem(s):", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        return 1
    print(f"leak guard: {len(files)} file(s) clean")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
