"""Chapter divisions from a contents page that prints no page numbers (structure.py, method 3).

Reflowable ebooks captured screen by screen (Apple Books) have no PDF outline, and their contents pages
list titles only. The structure is still in the text layer: each contents entry is printed again, as its own
line or lines, at the top of the page where that division starts. This module

1. finds the contents page(s): a page near the front whose first lines say "Contents", plus the following
   pages while they still look like a list;
2. parses the entries: one per line, with wrapped lines and bare labels ("Chapter 3", "RULE 1", "Two")
   joined to the title they belong to;
3. finds, for every entry, the pages after the contents where the entry (normalized: case, punctuation,
   quotes, number words, small OCR noise) is a whole line or group of lines among the page's first lines,
   below nothing but other short lines;
4. assigns the entries to pages in contents order, with strictly increasing pages. An entry is resolved
   only when its page is forced: the earliest and the latest order-preserving assignment agree. A subtitle
   printed on the same opener directly below its chapter title joins that division.

Nothing is guessed. An entry with no opener, or with more than one possible opener, stays unresolved and
the structure is not `ok`; navigation-only entries (cover, title page, copyright, dedication, …) may be
missing without blocking. Every resolved division records the contents line and the opener lines it matched.
Pure functions over [{index, rows: [(text, [x, y, w, h])]}]; unit-tested with invented pages.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

NUMBER_WORDS = {
    w: str(i)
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
NUMBER_WORDS.update(
    {"twentyone": "21", "twentytwo": "22", "twentythree": "23", "twentyfour": "24", "twentyfive": "25", "thirty": "30"}
)
LABEL_WORDS = {
    "chapter",
    "part",
    "rule",
    "lesson",
    "book",
    "section",
    "step",
    "law",
    "day",
    "principle",
    "habit",
    "secret",
    "key",
    "stage",
    "phase",
    "letter",
    "act",
    "volume",
}
ROMAN = re.compile(r"^[ivxlc]{1,6}$")
CONTENTS_HEAD = re.compile(r"^(table of )?contents?$")
# Entries that are reader navigation, not divisions of the text: they may have no opener page.
OPTIONAL = re.compile(
    r"^(cover|title( page)?|half title|copyright( page| notice)?|contents|table of contents|dedication|epigraph|"
    r"epigraphs|welcome|begin reading|maps?|frontispiece|newsletters?|sign up.*|also by\b.*|other books by\b.*|"
    r"books by\b.*|by the same author.*|praise( for\b.*)?|about the (author|authors|publisher)s?\b.*|"
    r"table of (illustrations|figures)|list of (illustrations|figures|tables)|illustrations|"
    r"(an )?excerpt from\b.*|(a )?preview of\b.*|reading group guide.*|discover more.*|"
    r"copyright( and| &) permissions|newsletter sign ?up|permissions|credits|photo credits|endorsements|"
    r"sample chapter( from)?\b.*|read an excerpt\b.*|buy the book|connect (on|with)\b.*|extra libris|"
    r"more from\b.*|other titles\b.*|footnotes)$"
)
REPEATED = 5  # a title at the top of more pages than this is a running head or a watermark
LIST_PAGES_MAX = 6  # a contents list continues for at most this many pages after its header page
TOP_LINES = 7  # an opener's title starts within the page's first lines …
ABOVE_MAX_CHARS = 48  # … below nothing but short lines (labels, ornaments, running heads)
GROUP_MAX = 4  # a title may wrap over up to four OCR lines
FUZZY = 0.9  # similarity for titles of 12+ characters (OCR noise); shorter ones must be equal


def _roman(s: str) -> int:
    vals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
    t = 0
    for i, ch in enumerate(s):
        v = vals[ch]
        t += -v if i + 1 < len(s) and vals[s[i + 1]] > v else v
    return t


def norm(s: str) -> str:
    """Comparable form of a title: lower case, straight quotes, no punctuation, number words and label
    roman numerals as digits. 'CHAPTER ONE: The “Real” Start' and 'Chapter 1 — The "Real" Start' agree."""
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = s.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("&", " and ").replace("'s ", "s ").replace("'", "")
    s = re.sub(r"[^\w\s]|_", " ", s)
    toks = s.split()
    out = []
    for i, t in enumerate(toks):
        if t in NUMBER_WORDS:
            t = NUMBER_WORDS[t]
        elif (
            i > 0
            and toks[i - 1] in LABEL_WORDS
            and not ROMAN.match(t)
            and re.fullmatch(r"[ivxt1l]{1,5}", t)
            and ROMAN.match(t.replace("t", "i").replace("1", "i").replace("l", "i"))
        ):
            t = str(_roman(t.replace("t", "i").replace("1", "i").replace("l", "i")))  # 'RULE TI' is RULE II
        elif ROMAN.match(t) and (
            i == 0 and len(toks) <= 1 or i > 0 and toks[i - 1] in LABEL_WORDS or i == 0 and len(toks) > 1 and t != "i"
        ):
            t = str(_roman(t))
        out.append(t)
    return " ".join(out)


def is_label(s: str) -> bool:
    """'Chapter 3', 'RULE 1', 'Part Two', 'Two', 'IV', '7' — a bare division label with no title."""
    n = norm(s).split()
    if not n:
        return False
    if len(n) == 1:
        return n[0].isdigit()
    return len(n) == 2 and n[0] in LABEL_WORDS and n[1].isdigit()


def split_label(s: str) -> tuple[str, str]:
    """('chapter 3', 'rivers and roads') from 'Chapter Three: Rivers and Roads'; ('', title) without label."""
    n = norm(s).split()
    if len(n) >= 2 and n[0] in LABEL_WORDS and n[1].isdigit():
        return " ".join(n[:2]), " ".join(n[2:])
    if len(n) >= 2 and n[0].isdigit():
        return n[0], " ".join(n[1:])
    return "", " ".join(n)


def similar(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if min(len(a), len(b)) < 12 or 2 * min(len(a), len(b)) / (len(a) + len(b)) < FUZZY:
        return 0.0
    m = SequenceMatcher(None, a, b, autojunk=False)
    return m.ratio() if m.quick_ratio() >= FUZZY else 0.0


def _join(a: str, b: str) -> str:
    a = a.rstrip()
    if re.search(r"[a-z]-$", a) and b[:1].islower():
        return a[:-1] + b.lstrip()
    return f"{a} {b.strip()}"


def _sorted_rows(rows):
    return [r for r in sorted(rows, key=lambda r: (round(r[1][1] / 8), r[1][0])) if str(r[0]).strip()]


NUMBER_TAIL = re.compile(r"(?:\s*(?:\.{2,}|…+|(?:\s?\.\s?){3,}))?\s+(\d{1,4}|[ivxlcdm]{1,7})\s*$", re.I)
NUMBER_LINE = re.compile(r"^[\d\s.…]+$|^[ivxlcdm]{1,7}$", re.I)
LEADER_TAIL = re.compile(r"\s*(?:\.{2,}|…+|(?:\s?\.\s?){3,})\s*(?:\d{1,4}|[ivxlcdm]{1,7})\s*$", re.I)


def without_leader(title: str) -> str:
    """A contents line's title without its dot leader and page number ('The Mill . . . 1' -> 'The Mill').
    A number with no leader before it stays: it may be part of the title."""
    return LEADER_TAIL.sub("", title).rstrip() or title


def contents_lines(rows, page_index: int, head: bool) -> list[dict]:
    """The list lines of one contents page, top to bottom, each with a hint whether it continues the line
    above (lower-case start, a hyphenated break, a much tighter gap than the page's usual entry gap, or a
    bare label above). On the header page only the lines below the 'Contents' heading count."""
    rows = _sorted_rows(rows)
    if head:
        for k, (t, _) in enumerate(rows[:3]):
            if CONTENTS_HEAD.match(norm(t) or "x"):
                rows = rows[k + 1 :]
                break
    keep = []
    for t, b in rows:
        s = re.sub(r"\s+", " ", t).strip(" •·|")
        if not s or s.lower() == "page" or CONTENTS_HEAD.match(norm(s) or "x"):
            continue
        number = bool(NUMBER_LINE.match(s)) and not is_label(s)
        keep.append({"text": s, "page": page_index, "y": b[1], "number": number})
    gaps = [keep[i + 1]["y"] - keep[i]["y"] for i in range(len(keep) - 1)]
    med = sorted(gaps)[len(gaps) // 2] if gaps else 0
    for i, ln in enumerate(keep):
        if not i:
            ln["hint"] = bool(re.match(r"^[a-z]", ln["text"]))
            continue
        prev, s = keep[i - 1], ln["text"]
        first = norm(s).split()[:1]
        nav = OPTIONAL.match(norm(s)) or OPTIONAL.match(norm(prev["text"]))
        ln["hint"] = bool(
            ln["number"]
            or not nav
            and (
                prev["text"].endswith("-")
                or (re.match(r"^[^\w]*[a-z]", s) and first and not first[0].isdigit())
                or (med and ln["y"] - prev["y"] < 0.62 * med)
                or is_label(prev["text"])
            )
        )
    return keep


def variants(parts: list[str]) -> list[tuple[str, bool, int]]:
    """Normalized forms an opener may print for a contents entry made of `parts` (its lines), each with
    whether it keeps the entry's label: the whole entry; its first line(s) when they are more than a bare
    label; the title without its label (a contents 'Chapter 3: Rivers' may open as just 'Rivers'); for a bare
    label, its number alone ('Chapter 7' opening as '7'); and a 'Foreword by <name>' without the name.
    The third item is how many of the entry's lines the form uses. A line ending in '...' (a contents page that
    quotes each chapter's first words) is a prefix form, marked by a trailing '…'."""
    out = []
    tail = NUMBER_TAIL.sub("", parts[-1]) if len(parts[-1]) > 6 and not is_label(parts[-1]) else parts[-1]
    if tail and tail != parts[-1]:  # a printed page number after the title ('Habits ..... 17')
        out += [(v, lab, k) for v, lab, k in variants(parts[:-1] + [tail])]
    for k in range(len(parts), 0, -1):
        raw = " ".join(parts[:k])
        whole = norm(raw)
        if k < len(parts) and is_label(whole):
            continue
        label, title = split_label(raw)
        worded = bool(label)
        if label and title and is_label(title):
            continue  # two bare labels ('Chapter I Chapter II') are two entries, never one
        if re.search(r"(\.\.\.|…)\s*$", parts[k - 1]) and len(whole) >= 20:
            out.append((whole + " …", worded, k))
            if label and title:
                out.append((title + " …", False, k))
        out.append((whole, worded, k))
        if label.isdigit() and title:  # contents 'THREE Title', opener 'CHAPTER THREE / Title'
            out.append((f"chapter {label} {title}", True, k))
        if label and title:
            out.append((title, False, k))
        if label and not title and " " in label:
            out.append((label.split()[-1], False, k))
        m = re.match(r"^(.+?) (?:by [a-z][a-z .]+)$", whole) or re.match(r"^(.+?)\s*•", raw)
        if m and len(norm(m.group(1))) >= 5:
            out.append((norm(m.group(1)), worded, k))
    seen, res = set(), []
    for v, lab, k in out:
        if v and v not in seen and (len(v) >= 3 or is_label(v)):
            seen.add(v)
            res.append((v, lab, k))
    return res


def _label_line(text: str, known: frozenset = frozenset()) -> bool:
    """A line that may stand above an opener's title: a bare label ('PART TWO', '3'), a very short line (an
    ornament or an OCR'd label such as 'Chapter S'), an index's alphabet bar, or another contents entry
    (a part heading printed above its first chapter)."""
    n = norm(text)
    return (
        is_label(text)
        or bool(re.match(r"^(part|book|section)( \w+)?$", n))
        or (len(n) <= 12 and len(n.split()) <= 2)
        or (re.fullmatch(r"[a-z ]+", n) is not None and len(set(n.replace(" ", ""))) >= 20)
        or n in known
        or split_label(text)[1] in known
    )


def page_groups(
    rows, furniture: frozenset = frozenset(), known: frozenset = frozenset()
) -> list[tuple[int, int, str, bool]]:
    """(first line, last line, normalized text, top) of every group of up to GROUP_MAX consecutive lines
    that starts among the page's first TOP_LINES lines below nothing but short lines. `top`: nothing above it
    but bare labels ('PART TWO', '3') and page furniture (a running head or watermark), as on an opener."""
    rows = _sorted_rows(rows)
    out = []
    for s in range(min(TOP_LINES, len(rows))):
        if s and len(rows[s - 1][0].strip()) > ABOVE_MAX_CHARS:
            break
        strong = all(_label_line(rows[k][0], known) or norm(rows[k][0]) in furniture for k in range(s))
        text = ""
        for e in range(s, min(s + GROUP_MAX, len(rows))):
            text = _join(text, rows[e][0]) if text else rows[e][0]
            out.append((s, e, norm(text), strong))
    return out


class Openers:
    """Every page's top line groups, indexed for exact and fuzzy title lookup."""

    def __init__(self, pages: list[dict], known: frozenset = frozenset()):
        self.exact: dict[str, list] = {}
        self.by_len: dict[int, list] = {}
        seen: dict[str, int] = {}
        for p in pages:
            for t in {norm(r[0]) for r in _sorted_rows(p["rows"])[:2]}:
                seen[t] = seen.get(t, 0) + 1
        self.furniture = frozenset(t for t, c in seen.items() if c > max(REPEATED, len(pages) // 10) and t)
        for p in pages:
            for s, e, text, strong in page_groups(p["rows"], self.furniture, known):
                g = (p["index"], s, e, text, strong)
                self.exact.setdefault(text, []).append(g)
                self.by_len.setdefault(len(text), []).append(g)
        self.cache: dict[tuple, dict] = {}

    def find(self, parts: tuple, lo: int, hi: int) -> dict[int, dict]:
        """{pdf page: evidence} of the pages lo < page < hi whose top lines print a form of the entry.
        Only the best kind of evidence the entry has anywhere counts: a form with the entry's label beats one
        without it, and a title with nothing but labels above it beats one lower on the page (a chapter-end
        summary or a closing restatement of the title). A title repeated on following pages (a running
        head) counts once, at the first page of the run."""
        key = (parts, lo, hi)
        if key in self.cache:
            return self.cache[key]
        out: dict[int, tuple] = {}
        for v, labelled, used in variants(list(parts)):
            prefix = v.endswith(" …")
            if prefix:
                pre = v[:-2]
                hits = [(g, 1.0) for t, gs in self.exact.items() if len(pre) >= 15 and t.startswith(pre) for g in gs]
                v = pre
            else:
                hits = [(g, 1.0) for g in self.exact.get(v, [])]
            lab = split_label(v)[0]  # OCR noise may blur letters, never a chapter's label or number
            nums = re.findall(r"\d+", v)
            if len(v) >= 12 and not prefix:
                for n in range(int(len(v) * 0.82), int(len(v) * 1.22) + 1):
                    for g in self.by_len.get(n, []):
                        if (
                            g[3] != v
                            and (not lab or g[3].startswith(lab + " "))
                            and not any(a != b for a, b in zip(re.findall(r"\d+", g[3]), nums, strict=False))
                        ):
                            sc = similar(g[3], v)
                            if sc >= FUZZY:
                                hits.append((g, sc))
            for (page, s, e, text, strong), sc in hits:
                if not lo < page < hi:
                    continue
                rank = (labelled, strong, sc, -s, len(v))
                if page not in out or rank > out[page][0]:
                    out[page] = (
                        rank,
                        {
                            "first_line": s,
                            "last_line": e,
                            "matched": text,
                            "form": v,
                            "score": round(sc, 3),
                            "labelled": labelled,
                            "top": strong,
                            "lines_used": used,
                        },
                    )
        # a title below running text (a chapter-end 'Chapter Summary', a closing restatement) is never an
        # opener; it is kept only as a recorded weaker match
        lower = sorted(k for k, r in out.items() if not r[0][1])
        out = {k: r for k, r in out.items() if r[0][1]}
        dropped = lower
        if out:
            tier = max(r[0][:2] for r in out.values())
            dropped = sorted(lower + [k for k, r in out.items() if r[0][:2] < tier])
            out = {k: r for k, r in out.items() if r[0][:2] == tier}
        runs: dict[int, dict] = {}
        last: int | None = None
        start = 0  # (set with the first run)
        for k in sorted(out):
            if last is not None and k - last <= 2:
                runs[start]["run_pages"] = k - start + 1
            else:
                start = k
                runs[k] = dict(out[k][1])
                if dropped:
                    runs[k]["weaker_matches"] = dropped[:8]
            last = k
        self.cache[key] = runs
        return runs


def segment(lines: list[dict], find) -> list[dict]:
    """Group contents lines into entries. Grouping that lets more lines be found as opener titles wins;
    otherwise the layout hints decide. A group of page numbers alone is dropped."""
    n = len(lines)
    best: list = [(0, 0)] + [None] * n
    back = [0] * (n + 1)
    for i in range(1, n + 1):
        for k in range(1, min(GROUP_MAX, i) + 1):
            grp = lines[i - k : i]
            if k > 1 and any(OPTIONAL.match(norm(g["text"])) for g in grp):
                continue  # a navigation line ('Dedication') is an entry of its own
            hit = find(tuple(g["text"] for g in grp))
            found = max((ev.get("lines_used", k) for ev in hit.values()), default=0)
            hint = sum(1 if g["hint"] else -1 for g in grp[1:]) + (0 if i - k == 0 else (-1 if grp[0]["hint"] else 1))
            sc = (best[i - k][0] + found * 10, best[i - k][1] + hint)
            if best[i] is None or sc > best[i]:
                best[i], back[i] = sc, k
    out, i = [], n
    while i > 0:
        k = back[i]
        grp = lines[i - k : i]
        if not all(g["number"] for g in grp):
            out.append(
                {
                    "parts": [g["text"] for g in grp if not g["number"]]
                    if not grp[0]["number"]
                    else [g["text"] for g in grp],
                    "page": grp[0]["page"],
                }
            )
        i -= k
    out.reverse()
    for e in out:
        e["text"] = " ".join(e["parts"])
        e["optional"] = bool(OPTIONAL.match(norm(e["text"])))
    return out


def chain(cands: list[dict[int, dict]]) -> list[tuple[str, int | None]]:
    """Resolve entries to pages in contents order. Openers must follow each other: a later entry starts on a
    later page, or lower on the same page. The longest such chains through the candidates are the evidence.
    An entry is 'resolved' only when every longest chain includes it, on the same page; 'ambiguous' when
    every longest chain includes it but on different pages; 'out_of_order' when some or all longest chains
    leave it out (its openers contradict the order of the others); 'none' without any opener."""
    nodes = [(i, p, c[p]["first_line"]) for i, c in enumerate(cands) for p in sorted(c)]

    def before(a, b):
        # the same page counts for two different lines (a title and its subtitle, a part and its chapter),
        # never for one line claimed by two entries (two chapters with the same title)
        return a[0] < b[0] and (a[1] < b[1] or a[1] == b[1] and a[2] != b[2])

    n = len(nodes)
    f, cf = [1] * n, [1] * n  # longest chain ending at a node, and how many such chains
    for x in range(n):
        for y in range(x):
            if before(nodes[y], nodes[x]):
                if f[y] + 1 > f[x]:
                    f[x], cf[x] = f[y] + 1, cf[y]
                elif f[y] + 1 == f[x]:
                    cf[x] += cf[y]
    g, cg = [1] * n, [1] * n  # longest chain starting at a node, and how many
    for x in range(n - 1, -1, -1):
        for y in range(x + 1, n):
            if before(nodes[x], nodes[y]):
                if g[y] + 1 > g[x]:
                    g[x], cg[x] = g[y] + 1, cg[y]
                elif g[y] + 1 == g[x]:
                    cg[x] += cg[y]
    best = max(f, default=0)
    total = sum(c for c, a in zip(cf, f, strict=False) if a == best)
    through: dict[int, dict[int, int]] = {}
    for (i, p, _), a, b, ca, cb in zip(nodes, f, g, cf, cg, strict=False):
        if a + b - 1 == best:
            through.setdefault(i, {}).setdefault(p, 0)
            through[i][p] += ca * cb
    out: list[tuple[str, int | None]] = []
    for i, c in enumerate(cands):
        t = through.get(i, {})
        if not c:
            out.append(("none", None))
        elif sum(t.values()) < total:
            out.append(("out_of_order", None))
        elif len(t) == 1:
            out.append(("resolved", next(iter(t))))
        else:
            out.append(("ambiguous", None))
    return out


def _header_pages(pages: list[dict]) -> list[int]:
    n = len(pages)
    front, back = max(40, n // 5), max(15, n // 10)
    out = []
    for i, p in enumerate(pages):
        if not (i < front or i >= n - back):
            continue
        rows = _sorted_rows(p["rows"])
        heads = [norm(r[0]) for r in rows[:3]]
        if any(CONTENTS_HEAD.match(h) for h in heads) and not any(norm(r[0]) == "begin reading" for r in rows[:5]):
            out.append(i)
    return out


def _found_share(entries, find) -> tuple[int, int]:
    real = [e for e in entries if not e["optional"]]
    return sum(0 < len(find(tuple(e["parts"]))) <= REPEATED for e in real), len(real)


def match_contents(pages: list[dict]) -> dict | None:
    """Divisions of a book whose contents page has no page numbers, or None when no contents page is found.
    pages: [{index, rows: [(text, box)]}] in PDF order. Returns {contents_pages, entries: [...]}; each entry
    has a status ('resolved' with pdf_page and evidence, 'same_page' (a subtitle or second line of the entry
    above, on its opener), 'skipped_navigation', 'none', 'ambiguous', 'out_of_order') and its candidate pages."""
    heads = _header_pages(pages)
    if not heads:
        return None
    known = set()  # short lines of the contents pages (and the pages after them), as printed
    for h in heads:
        for q in pages[h : h + 1 + LIST_PAGES_MAX]:
            for t, _ in q["rows"]:
                if len(t.strip()) <= ABOVE_MAX_CHARS:
                    known.add(norm(t))
                    known.add(split_label(t)[1])
    index = Openers(pages, frozenset(k for k in known if len(k) >= 4))
    best: Any = None
    for h in heads:
        front = h < len(pages) / 2
        lines = contents_lines(pages[h]["rows"], pages[h]["index"], True)
        block = [h]
        for j in range(h + 1, min(h + 1 + LIST_PAGES_MAX, len(pages))):
            if j in heads:
                break
            more = contents_lines(pages[j]["rows"], pages[j]["index"], False)
            if sum(len(x["text"]) >= 60 for x in more) > 0.5 * len(more):
                break  # mostly full lines: running text, not a list
            lo, hi = (pages[j]["index"], 10**9) if front else (0, pages[h]["index"])

            def look(parts, lo=lo, hi=hi):
                return index.find(parts, lo, hi)

            found, total = _found_share(segment(more, look), look)
            if not more or not total or found < 0.5 * total or found < min(2, total):
                break
            block.append(j)
            lines += more
        lo, hi = (pages[block[-1]]["index"], 10**9) if front else (0, pages[h]["index"])

        def find(parts, lo=lo, hi=hi):
            return index.find(parts, lo, hi)

        entries = segment(lines, find)
        score = _found_share(entries, find)[0]
        if best is None or score > best[0]:
            best = (score, block, entries, find)
    _, block, entries, find = best
    cands = [find(tuple(e["parts"])) for e in entries]
    repeated = {i for i, c in enumerate(cands) if len(c) > REPEATED}
    req = [i for i, e in enumerate(entries) if not e["optional"]]
    status = dict(zip(req, chain([{} if i in repeated else cands[i] for i in req]), strict=False))
    for i in repeated:
        if i in status:
            status[i] = ("repeated", None)
    # Navigation entries count only where they fit uniquely between the resolved entries around them.
    for i, e in enumerate(entries):
        if not e["optional"]:
            continue
        lo = max(
            ((status[j][1], cands[j][status[j][1]]["first_line"]) for j in req if j < i and status[j][0] == "resolved"),
            default=(0, 0),
        )
        hi = min(
            ((status[j][1], cands[j][status[j][1]]["first_line"]) for j in req if j > i and status[j][0] == "resolved"),
            default=(10**9, 0),
        )
        fit = [p for p in cands[i] if lo < (p, cands[i][p]["first_line"]) < hi]
        status[i] = ("resolved", fit[0]) if len(fit) == 1 else ("skipped_navigation", None)
    out, last = [], None
    for i, e in enumerate(entries):
        st, pg = status[i]
        rec = {
            "contents_title": e["text"],
            "contents_page": e["page"],
            "optional": e["optional"],
            "status": st,
            "pdf_page": pg,
            "candidates": sorted(cands[i])[:8],
        }
        if pg is not None:
            rec["evidence"] = cands[i][pg]
            # a line printed on the same opener just below the entry above it (a subtitle, or the title under
            # a bare label) belongs to that division; a chapter opening on its part's page is its own division
            if (
                last is not None
                and out[last]["pdf_page"] == pg
                and not split_label(e["text"])[0]
                and not norm(out[last]["contents_title"]).startswith("part")
            ):
                rec["status"] = "same_page"
                rec["joins"] = last
            else:
                last = i
        out.append(rec)
    _blocking(out)
    return {"contents_pages": [pages[i]["index"] for i in block], "entries": out}


def _blocking(out: list[dict]) -> None:
    """Mark which unresolved entries leave the structure unproven. Not blocking, with the reason recorded:
    navigation and publisher pages (cover, praise, a sample chapter …); a part heading whose opener has no
    text (an image page), since the chapters are the divisions summarized; and an unnumbered line between
    two consecutively numbered chapters, which the numbering shows is not a chapter of its own (a tagline
    printed under the chapter title in the contents)."""
    for i, r in enumerate(out):
        r["blocking"] = False
        if r["status"] in ("resolved", "same_page"):
            continue
        if r["optional"]:
            r["note"] = "navigation or publisher page"
            continue
        t = norm(r["contents_title"])
        if re.match(r"^part \d+\b|^part\b", t) and r["status"] in ("none", "out_of_order"):
            r["note"] = "part heading not printed as text (image page?); its chapters are the divisions"
            continue
        if not split_label(r["contents_title"])[0]:
            before: Any = next((x for x in reversed(out[:i]) if x["status"] == "resolved"), None)
            after = next((x for x in out[i + 1 :] if x["status"] == "resolved"), None)
            nb = split_label(before["contents_title"])[0].split() if before else []
            na = split_label(after["contents_title"])[0].split() if after else []
            between = [x for x in out[out.index(before) + 1 : out.index(after)]] if before and after else []
            if (
                nb
                and na
                and nb[:-1] == na[:-1]
                and nb[-1].isdigit()
                and na[-1].isdigit()
                and int(na[-1]) == int(nb[-1]) + 1
                and all(not split_label(x["contents_title"])[0] for x in between)
            ):
                r["note"] = f"description under '{before['contents_title'][:40]}': its numbering continues after it"
                continue
        r["blocking"] = True
