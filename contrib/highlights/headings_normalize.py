"""Chapter-heading clean-up for the notes (2026-11-20).

Approved:
  - One label scheme: "Chapter N: Title" (digits), "Chapter N" when the book gives no title,
    title only when the book doesn't number chapters, front/back matter as named.
  - ": " between label and title; a colon before "Where We ..." subtitles that run on;
    a stray " - (" becomes " (".
  - Ellipses as "…" (a space after it when words follow); curly quotes; uneven dash spacing becomes " - ".
  - APA title case on every heading (e.g. "Keep Your Promises to Yourself").
Added 2026-11-20 after the before/afters:
  - the book's own unit names: "Unit N: Title" with digits, Roman numerals too ("RULE 1 / ..." -> "Rule 1: ...")
  - one book's "Topic: Strategy" headings: title case, the book's order kept
  - "Foreword ... by <Name>" -> "Foreword"
"""

import re

NUM_WORDS = {
    w: i
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ]
    )
}
for tens, base in (("twenty", 20), ("thirty", 30)):
    for i, w in enumerate(["one", "two", "three", "four", "five", "six", "seven", "eight", "nine"], 1):
        NUM_WORDS[f"{tens}-{w}"] = base + i
NUM_WORDS["thirty"] = 30

SMALL = {
    "a",
    "an",
    "the",
    "and",
    "but",
    "or",
    "nor",
    "for",
    "yet",
    "as",
    "at",
    "by",
    "in",
    "of",
    "on",
    "per",
    "to",
    "via",
    "vs.",
    "vs",
    "v.",
}
PARTICLES = {"der", "van", "von", "de", "da", "du", "le", "la", "del", "di"}
ACRONYMS = {
    "MBA",
    "OKR",
    "OKRS",
    "CFR",
    "CFRS",
    "BHAG",
    "DNA",
    "CEO",
    "US",
    "USA",
    "NASA",
    "NSA",
    "IQ",
    "PPC",
    "DSM",
    "AI",
    "TV",
    "UK",
    "EU",
    "GDP",
    "PTSD",
    "ADHD",
    "OCD",
    "CBT",
    "FBI",
    "CIA",
    "KSM",
    "OK",
}
ROMAN = re.compile(r"^(?=[IVXLC]+$)M*(C[MD]|D?C{0,3})(X[CL]|L?X{0,3})(I[XV]|V?I{0,3})$")
UNIT = re.compile(
    r"^(RULE|Rule|LESSON|Lesson|PART|Part|HABIT|Habit|Life-Back|LIFE-BACK|STEP|Step|LAW|Law|PRINCIPLE|Principle)\b"
)
FRONT = ("introduction", "conclusion", "epilogue", "prologue", "afterword", "preface", "foreword", "overture", "coda")
LEAVE_BOOKS = ()


def _word(w, first, allcaps):
    m = re.match(r"^([“\"‘'(\[]*)(.*?)([”\"’'),.:;!?\]…]*)$", w)
    pre, core, post = m.groups()
    if not core:
        return w
    bare = core.strip(".")
    if ROMAN.match(bare) and len(bare) > 1:
        return w
    if re.fullmatch(r"([A-Za-z]\.){2,}", core + (post[:1] if post[:1] == "." else "")) or re.fullmatch(
        r"[a-zA-Z]\.[a-zA-Z]", core
    ):
        return pre + core.lower() + post  # p.m., a.m., e.g.
    if allcaps:
        up = core.upper()
        if up in ACRONYMS or (up.endswith("S") and up[:-1] in ACRONYMS):
            return (
                pre + (up[:-1] + "s" if up.endswith("S") and up[:-1] in ACRONYMS and up not in ACRONYMS else up) + post
            )
        core = core.lower()
    else:
        if (len(core) > 1 and core.isupper()) or re.search(r"[a-z][A-Z]", core):
            return w  # acronym or internal capital (iPhone, McDonald)
        if core in PARTICLES:
            return w  # name particle printed lowercase
    if not first and core.lower() in SMALL:
        return pre + core.lower() + post
    parts = core.split("-")
    out = []
    for i, p in enumerate(parts):
        if not p:
            out.append(p)
        elif i > 0 and p.lower() in SMALL:
            out.append(p.lower())
        else:
            out.append(p[0].upper() + p[1:])
    return pre + "-".join(out) + post


import json
import os
import sys  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library"))
import settings as _S  # noqa: E402

_EXC = _S.HIGHLIGHTS_DATA / "heading_exceptions.json"
# headings whose title case the rules get wrong (e.g. a particle that belongs to the verb: "Hand It On to Them"); private data
EXCEPTIONS = json.load(open(_EXC, encoding="utf-8")) if _EXC.exists() else {}


def title_case(s):
    letters = re.sub(r"[^A-Za-z]", "", s)
    allcaps = len(letters) > 3 and letters.isupper()
    toks = re.split(r"(\s+)", s)
    words = [i for i, t in enumerate(toks) if t and not t.isspace()]
    out, first = [], True
    for i, t in enumerate(toks):
        if not t or t.isspace():
            out.append(t)
            continue
        if t in ("-", "–", "—"):
            out.append(t)
            continue
        nxt = next((toks[j] for j in words if j > i), "")
        is_first = first or t[:1] in '“"‘'
        is_last = i == words[-1] or nxt[:1] == "("  # a word that ends a phrase before a bracket
        if t[:1] == "(" and re.sub(r"[^A-Za-z]", "", t).lower() in SMALL:
            w = t if not allcaps else t.lower()  # small word opening a bracket keeps the book's case
        else:
            w = _word(t, is_first or t[:1] == "(", allcaps)
        if is_last and not is_first:
            m = re.match(r"^([“\"‘'(\[]*)([a-z])", w)
            if m and re.sub(r"[^A-Za-z.]", "", w).lower() in SMALL:
                w = w[: m.start(2)] + m.group(2).upper() + w[m.end(2) :]
        out.append(w)
        first = bool(re.search(r"[:?!]['”’\")]*$", t))
    res = "".join(out)
    for a, b in EXCEPTIONS.items():
        res = res.replace(a, b)
    return res


def _punct(s):
    s = re.sub(r"\s*\.\s\.\s\.", "…", s)  # ". . ." -> "…"
    s = re.sub(r"…(?=[A-Za-z“\"])", "… ", s)  # a space after "…" when words follow
    s = re.sub(r'"([^"]*)"', r"“\1”", s)  # straight -> curly quotes
    s = re.sub(r"\s+[-–—]\s+\(", " (", s)  # "Concept - (Detail" -> "Concept (Detail"
    dashes = [(bool(m.group(1)), bool(m.group(2))) for m in re.finditer(r"(\s*)[—–](\s*)", s)]
    if dashes and (any(a != b for a, b in dashes) or len(set(dashes)) > 1):
        s = re.sub(r"\s*[—–]\s*", " - ", s)  # uneven dash spacing -> " - "
    s = re.sub(r"(?<=[a-z]) (Where We )", r": \1", s)  # run-on subtitle
    return s


def _num(tok):
    tok = tok.strip().rstrip(".:").lower()
    if tok.isdigit():
        return int(tok)
    return NUM_WORDS.get(tok)


def normalize_heading(h, book_title=""):
    """Return the cleaned heading, or the original when it's in a group left unchanged for now."""
    if not h or any(book_title.startswith(b) for b in LEAVE_BOOKS):
        return h
    s = h.strip()
    if re.match(r"^Foreword\b.*\bby\b", s):
        return "Foreword"
    m = re.match(
        r"^(RULE|Rule|LESSON|Lesson|PART|Part|HABIT|Habit|Life-Back|LIFE-BACK|STEP|Step|LAW|Law|PRINCIPLE|Principle)"
        r"\s+([0-9]+|[IVXLC]+|[A-Za-z-]+)\s*(?:[:./–—-]\s*|\s+)(.*)$",
        s,
    )
    if m:
        unit, num, rest = m.groups()
        n = _num(num)
        if n is None and ROMAN.match(num):
            vals, n, prev = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}, 0, 0
            for ch in reversed(num):
                v = vals[ch]
                n = n - v if v < prev else n + v
                prev = max(prev, v)
        if n is not None:
            unit = unit.capitalize() if unit.isupper() else unit
            rest = _punct(rest.strip())
            return f"{unit} {n}: {title_case(rest)}" if rest else f"{unit} {n}"
    label, title = None, None
    m = re.match(r"^(?:CHAPTER|Chapter)\s+([0-9]+|[A-Za-z-]+)\b\s*[:.\-–—]?\s*(.*)$", s)
    if m and _num(m.group(1)) is not None:
        label, title = _num(m.group(1)), m.group(2)
    if label is None:
        m = re.match(r"^(\d+)(?:\s*[.:]\s*|\s+[-–—]\s+|\s+(?=[A-Z“\"]))(.*)$", s)
        if m:
            label, title = int(m.group(1)), m.group(2)
    if label is None:
        m = re.match(r"^([A-Za-z]+(?:-[A-Za-z]+)?)(?:\s*[.:]\s+|\s+(?=[A-Z“\"]))(.*)$", s)
        if m and _num(m.group(1)) is not None and (m.group(1).isupper() or re.match(r"^[A-Za-z-]+[.:]", s)):
            label, title = _num(m.group(1)), m.group(2)
    if label is None and re.fullmatch(r"\d+", s):
        label, title = int(s), ""
    if label is None:
        m = re.match(r"^(" + "|".join(FRONT) + r")\s+(?=[A-Z“\"])(.*)$", s, re.I)
        if m and m.group(1).isupper():
            front = m.group(1).capitalize()
            rest = _punct(m.group(2).strip())
            return f"{front}: {title_case(rest)}" if rest else front
    if label is not None:
        title = _punct((title or "").strip())
        return f"Chapter {label}: {title_case(title)}" if title else f"Chapter {label}"
    return title_case(_punct(s))
