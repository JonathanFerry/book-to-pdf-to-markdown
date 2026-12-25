"""How the library files name a page, and how the lookup tools read it back.

A book with printed page numbers is cited by them: `[p. 105 · PDF 93]` starts PDF page 93, printed page 105. One
PDF page can hold several printed ones (`[p. 1-2 · PDF 10]`), and one printed page can spread over several PDF
pages, so the PDF number stays in the marker as the page's own id. `[PDF 5]` is a page of such a book with no
printed number. A book without printed numbers has `[p. N]`, its PDF page. An EPUB has no PDF: "file page"
stands in for "PDF". Files built before 1.4.0 have `[p. N · printed X]` and say to cite N, so they are looked up by N."""

import re

UNITS = ("PDF", "file page")
PAGE_RE = re.compile(
    r"^\[(?:p\. (?P<n>\d+)(?: · printed (?P<old>[^\]]*))?"
    r"|p\. (?P<label>[^\]]+?) · (?:PDF|file page) (?P<id>\d+)"
    r"|(?:PDF|file page) (?P<bare>\d+))\]\n",
    re.M,
)
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def marker_page(m):
    """(PDF page, printed label or "") of a PAGE_RE match."""
    return int(m["n"] or m["id"] or m["bare"]), m["old"] or m["label"] or ""


def ref(page, label, numbered, unit="PDF"):
    """How to cite a page: "p. 105", or "PDF 5" when the book has printed numbers but this page has none."""
    if not numbered:
        return f"p. {page}"
    return f"p. {label}" if label else f"{unit} {page}"


def marker(page, label, numbered, unit="PDF"):
    """The line that starts a page in a book file."""
    r = ref(page, label, numbered, unit)
    return f"[{r} · {unit} {page}]" if numbered and label else f"[{r}]"


def _ends(label):
    """First and last printed page of a label ("1-2" -> "1", "2"; "xi" -> "xi", "xi")."""
    parts = re.split(r"\s*[-–]\s*", label.strip())
    return parts[0], parts[-1]


def _value(s):
    """A printed page number as (kind, number), or None: roman and arabic pages are separate sequences."""
    s = s.strip().lower()
    if re.fullmatch(r"[0-9]+", s):
        return "arabic", int(s)
    if not re.fullmatch(r"[ivxlcdm]+", s):
        return None
    v = [_ROMAN[c] for c in s]
    return "roman", sum(-a if b > a else a for a, b in zip(v, v[1:] + [0], strict=True))


def _same(a, b):
    return a.replace("–", "-").strip().lower() == b.replace("–", "-").strip().lower()


def _span(text):
    """A printed page or range as (kind, first, last), or None: "104–105" -> ("arabic", 104, 105)."""
    lo, hi = map(_value, _ends(text))
    return (lo[0], lo[1], hi[1]) if lo and hi and lo[0] == hi[0] and lo[1] <= hi[1] else None


def _covers(label, want):
    """Whether a page labelled `label` holds the printed page `want`, or part of the range `want`."""
    a, b = _span(label), _span(want)
    if a and b and a[0] == b[0]:
        return a[1] <= b[2] and b[1] <= a[2]
    return bool(b) and b[1] == b[2] and b[:2] in map(_value, _ends(label))


def is_page(text):
    """Whether text has the form of a page as cited: "105", "p. 105", "xi", "1-2", "PDF93". A book can have other
    labels ("cover", "A-12"); resolve() knows them."""
    t = re.sub(r"^pp?\.\s*", "", text.strip(), flags=re.I)
    return bool(re.fullmatch(r"(?:pdf|file page)\s*(?:p\.\s*)?[0-9]+(?:\s*[-–]\s*[0-9]+)?", t, re.I)) or all(
        map(_value, _ends(t))
    )


def resolve(text, labels):
    """The PDF pages a citation names. labels: {PDF page: printed label or ""} of one book. "105", "p. 105", "xi"
    and "104–105" are printed pages in a book that has them, else PDF pages; "PDF 93" (or "pdf93") is always one. A
    label the book has word for word ("cover", "3-12") comes first."""
    t = re.sub(r"^pp?\.\s*", "", text.strip(), flags=re.I)
    m = re.fullmatch(r"(?:pdf|file page)\s*(?:p\.\s*)?([0-9]+)(?:\s*[-–]\s*([0-9]+))?", t, re.I)
    if m or not any(labels.values()):
        m = m or re.fullmatch(r"([0-9]+)(?:\s*[-–]\s*([0-9]+))?", t)
        return [p for p in sorted(labels) if int(m[1]) <= p <= int(m[2] or m[1])] if m else []
    exact = [p for p in sorted(labels) if labels[p] and _same(labels[p], t)]
    if _chapter_and_page(labels.values()):
        # "3-1", "3-2": chapter and page, not ranges, so "5" is not in "3-12"
        return exact
    if len(_ends(t)) == 2 and _value(_ends(t)[0]) and not _span(t):  # "ix–3" runs on from the front matter
        first, last = ([p for p in sorted(labels) if labels[p] and _covers(labels[p], e)] for e in _ends(t))
        if first and last and first[0] <= last[-1]:
            return [p for p in sorted(labels) if first[0] <= p <= last[-1]]
    return sorted({*exact, *(p for p in labels if labels[p] and _covers(labels[p], t))})


def printed_range(first, last, labels, unit="PDF"):
    """PDF pages first..last as a citation in the book's printed numbers ("pp. 104–118")."""
    named = [labels[p] for p in range(first, last + 1) if labels.get(p)]
    if named:
        a, b = _ends(named[0])[0], _ends(named[-1])[1]
        return f"p. {a}" if a == b else f"pp. {a}–{b}"
    if any(labels.values()):
        return f"{unit} {first}" + (f"–{last}" if last != first else "")
    return f"p. {first}" if first == last else f"pp. {first}–{last}"


def _chapter_and_page(labels):
    """Whether a book's labels are chapter and page ("3-1", "3-2"), not ranges. One that runs backwards in a book of
    ranges ("299-297") is a misread."""
    spans = [tuple(map(_value, _ends(x))) for x in labels if x]
    back = sum(1 for lo, hi in spans if lo and hi and lo[0] == hi[0] and lo[1] > hi[1])
    return back > 0.05 * len(spans)


def _opens_section(paras, titles, before):
    """Whether a screen starts with the opening of a section that begins on it. The title is looked for behind nothing
    but short lines; one that isn't in the text (a picture, or another wording) counts when the text before the screen
    (`before`) ends a sentence and the screen starts one."""

    def squash(s):
        return re.sub(r"[\W_]+", "", s).lower()

    if not titles or not paras:
        return False
    names = [squash(part) for t in titles for part in (t, *re.split(r"[:–—|]", t))]
    names = [n for n in names if len(n) >= 3]
    top = ""
    for p in paras[:4]:
        if len(p) > 120:
            break
        top += squash(p)
    if any(n in top for n in names):
        return True
    if any(n in squash(p) for p in paras if len(p) <= 120 for n in names):
        return False  # the title stands further down
    first = re.search(r"\w", paras[0])
    ended = re.search(r"[.!?…:][\W\d]*$", before.strip()) or not before.strip()
    return bool(ended and first and not first[0].islower())


def continued_labels(pages, titles):
    """The labels of a captured book's screens, each with the printed page its first words belong to.

    The reader names only the printed pages that begin on a screen. Where a page ends part way down it, the words
    above that point are on the page before, so "42" after "41" becomes "41-42". A screen that opens a section
    starts a page. pages: [{"page", "label", "paras"}] in order; titles: {PDF page: [titles of the sections that
    begin on it]}. Returns {PDF page: label}. A label that doesn't follow on from the one before stays as it is, and
    so does a book whose every screen is one printed page, or whose labels are chapter and page."""
    out = {p["page"]: p["label"] for p in pages}
    if _chapter_and_page(out.values()):
        return out
    ends = [tuple(map(_value, _ends(p["label"]))) if p["label"] else (None, None) for p in pages]
    steps = [(a[1], b[0]) for a, b in zip(ends, ends[1:], strict=False) if a[1] and b[0] and a[1][0] == b[0][0]]
    if all(lo == hi for lo, hi in ends) and all(b[1] == a[1] + 1 for a, b in steps):
        return out
    for i in range(1, len(pages)):
        (a0, a), (b, b1), p = ends[i - 1], ends[i], pages[i]
        if not (a0 and a and b and b1 and a[0] == b[0] and 1 <= b[1] - a[1] <= 2):  # 2: a blank page between them
            continue
        if any(lo[0] == hi[0] and lo[1] > hi[1] for lo, hi in ((a0, a), (b, b1))):  # a misread
            continue
        before = pages[i - 1]["paras"][-1] if pages[i - 1]["paras"] else ""
        if not _opens_section(p["paras"], titles.get(p["page"], []), before):
            out[p["page"]] = f"{_ends(pages[i - 1]['label'])[1]}-{_ends(p['label'])[1]}"
    return out


def holds(label, page):
    """Whether the single printed page `page` is one of those `label` names."""
    return bool(label) and _value(page) is not None and _covers(label, page)
