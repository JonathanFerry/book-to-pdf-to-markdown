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
    parts = [tuple(map(_value, _ends(x))) for x in labels.values() if x]
    if any(lo and hi and lo[0] == hi[0] and lo[1] > hi[1] for lo, hi in parts):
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
