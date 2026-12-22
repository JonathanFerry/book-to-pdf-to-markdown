"""Put back the lines Apple Books leaves out of a page's text, from the page's own PDF.

Asked for the text of a visible page, Books can give the right length of a paragraph from one line too far down. It
happens to the paragraphs that meet the edge of the page: the one that opens it, and the one that runs off its foot.
The page's text then has one or more of these faults, with nothing in it to show for them:

  a lost first line   the paragraph starts at its second line ("nised that the first line was gone")
  a lost last line    the one line of a paragraph that fits at the foot of the page is not there at all
  an overrun          the page's last paragraph goes on into the first words of the next page
  a lost last mark    the paragraph that opens the page ends one character short: a full stop, a closing quote, the
                      last figure of a note's number, a letter of a word broken at the foot of the page
  a stray copy        a paragraph with one line on the page is not there, and its length of the text one line further
                      down stands in its place: the first words of the next paragraph, or of the next page

And anywhere on a page:

  text given twice    a paragraph that holds others (a list item with its own list or second paragraph) is given with
                      their text inside it, line under line, and then they are given again as paragraphs

Captures made before 1.6.0 have two faults more:

  a repeat            a line the book prints twice on a page (an answer in a dialogue, the scale under each question
                      of a form, a value in a table) was kept only once
  a link              a line that is nothing but a link (a web address, a title in a list of books) was left out of
                      the page's text and kept only among its links

The converter's PDF is made from the picture of the page, so it has every line. `repair` compares the two, page by
page, and returns the pages with those lines put back and overruns cut, and a note of every change. It changes only
what fits these patterns exactly:

  - the reader's text has the line nowhere on this page, nor on the pages beside it (so text the reader gives in
    another order is never doubled), or it has it fewer times than the page prints it;
  - it is one printed line, in the type size of the page's text, outside every figure the converter found;
  - it stands right before a paragraph of the reader's text, or is the first or last line of the page;
  - a link is put back only where its text is printed on lines of its own, in the wording kept with the link;
  - an overrun is cut only where the next page prints it as its first words and, once repaired, holds it;
  - text given twice is cut from the paragraph that holds it only where all of it comes again right after, and the page
    prints it fewer times than the reader's text has it;
  - a last mark is added only to a page's first paragraph, where the printed line ends as the paragraph does but for
    that one character;
  - a stray copy is taken out only where the line it stands for is put back.

Any other printed line of three words or more that the reader's text lacks is returned as `unsure`: look at the page.
So is a shorter one that opens or ends the page or is a web address. Not reported at all: other short lines, headings,
page numbers, lines printed on many pages that the reader's text leaves out (running heads, link labels), words in a
figure, and lines the reader has other words for. The reader's text is otherwise untouched.

A page whose text a person has read against the print is left as it is: its entry in the book's pages.json has
`"page_text_checked": true`. Correct `page_text` there when a restored line is misread or should not be in the text.

Where the PDF's own text layer is wrong, a lost line can't be seen: this finds lines, it does not prove there are none.

A repeat or a link has the reader's own wording. Any other restored line is worded as the PDF's text layer has it, which
is OCR: it can hold a misread character that the reader's text would not, so build_library.py names each one (RESTORED)
to be read against the page.
"""

from __future__ import annotations

import collections
import difflib
import html
import itertools
import re
import statistics
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

SAME_LINE = 0.2  # a printed line with at most this share of its words in the reader's text is missing from it
FURNITURE = 4  # a line printed on this many pages is a running head or a link label
SIZE = (0.72, 1.35)  # a line's height against the page's text: outside it, a title, a caption or a footnote mark
LEAST = 3  # words: a shorter line (a drop cap, a label, the end of a word) is never put back, and seldom reported
SHORT = 12  # letters and digits: a shorter line can match a neighbouring page by chance
RUNS = 90  # characters: a paragraph this long is on two lines or more
LONG = 16  # and a line this long can not, even in the middle of a word

_TOKEN = re.compile(r"[^\W_]+(?:['’ʼ][^\W_]+)*")
_APOS = re.compile(r"['’ʼ]")
_HYPHEN = re.compile(r"[^\W\d_][-\u2010\u00ad]$")
_ADDRESS = re.compile(r"^\S*[a-z]\.[a-z]{2,}\S*$")  # a web address
_OPENERS = "“‘\"'([{—– "
_MARKS = ".,;:?!…)]\"'"  # what the last character of a paragraph can be, with quotes straight
_STRAIGHT = str.maketrans({**dict.fromkeys("“”", '"'), **dict.fromkeys("‘’ʼ", "'"), **dict.fromkeys("—–‐", "-")})


@dataclass
class Line:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass
class Page:
    """One PDF page: its size in points and its printed lines in reading order."""

    width: float
    height: float
    lines: list[Line]


@dataclass
class Change:
    page: int
    # "first line", "last line", "own line", "repeated line", "link", "overrun", "stray copy", "given twice",
    # "last mark" or "unsure"
    kind: str
    text: str  # the words put back, cut, or in doubt
    para: int = -1  # the paragraph of the repaired page that holds them
    line: int = -1  # the printed line they are on (its place in Page.lines)


@dataclass
class _Reader:
    """A page's paragraphs from the reader, with each word's paragraph and place in it."""

    paras: list[str]
    words: list[str] = field(default_factory=list)
    where: list[tuple[int, int, int]] = field(default_factory=list)  # (paragraph, start, end)
    starts: dict[int, int] = field(default_factory=dict)  # index of a paragraph's first word -> the paragraph

    def __post_init__(self):
        for k, p in enumerate(self.paras):
            for i, (w, a, b) in enumerate(_tokens(p)):
                if i == 0:
                    self.starts[len(self.words)] = k
                self.words.append(w)
                self.where.append((k, a, b))


def _tokens(s: str) -> list[tuple[str, int, int]]:
    """(word, start, end) for each word of `s`: lower case, apostrophes dropped, ligatures spelt out."""
    out = []
    for m in _TOKEN.finditer(s):
        w = _APOS.sub("", unicodedata.normalize("NFKC", m.group())).lower()
        if w:
            out.append((w, m.start(), m.end()))
    return out


def _words(s: str) -> list[str]:
    return [w for w, _, _ in _tokens(s)]


def read_layout(pdf: Path | str) -> list[Page]:
    """Every page's printed lines with their boxes (pdftotext -bbox-layout); OSError if the PDF can't be read."""
    r = subprocess.run(["pdftotext", "-bbox-layout", str(pdf), "-"], capture_output=True, text=True)
    if r.returncode != 0:
        raise OSError(f"its PDF's lines can't be read: {r.stderr.strip() or r.returncode}")
    return parse_layout(r.stdout)


def parse_layout(xml: str) -> list[Page]:
    num = r'"([\d.-]+)"'
    pages = []
    for m in re.finditer(rf"<page width={num} height={num}>(.*?)</page>", xml, re.S):
        lines = []
        for ln in re.finditer(rf"<line xMin={num} yMin={num} xMax={num} yMax={num}>(.*?)</line>", m.group(3), re.S):
            text = " ".join(html.unescape(w) for w in re.findall(r"<word [^>]*>(.*?)</word>", ln.group(5), re.S))
            lines.append(Line(*(float(ln.group(i)) for i in range(1, 5)), text))
        pages.append(Page(float(m.group(1)), float(m.group(2)), lines))
    return pages


def _printed(lines: list[Line]) -> tuple[list[str], list[int]]:
    """The page's words and the line each is on; a word broken at a line end belongs, whole, to its first line."""
    toks = [_words(ln.text) for ln in lines]
    for i in range(len(lines) - 1):
        if toks[i] and toks[i + 1] and _HYPHEN.search(lines[i].text):
            toks[i][-1] += toks[i + 1].pop(0)
    words, on = [], []
    for i, t in enumerate(toks):
        words += t
        on += [i] * len(t)
    return words, on


def _align(words: list[str], on: list[int], reader: list[str]) -> list[int]:
    """For each printed word, its place in the reader's words, or -1.

    Words that are only printed can often be counted from more than one place ("... it is lit. / It is lit. / ...": the
    lost line, or its last word and the end of the line before). They are taken as whole lines where they can be."""
    blocks = difflib.SequenceMatcher(None, words, reader, autojunk=False).get_matching_blocks()
    match = [-1] * len(words)
    for i, j, k in blocks:
        for d in range(k):
            match[i + d] = j + d

    def whole(a, b):
        return (a == 0 or on[a] != on[a - 1]) and (b == len(on) or on[b] != on[b - 1])

    for at, ((i, j, k), (i2, j2, k2)) in enumerate(zip(blocks, blocks[1:], strict=False)):
        misread = j2 - j - k  # one word of the line below, in the reader's words and not matched
        a, b = i + k, i2 - misread
        if misread > 1 or a >= b or whole(a, b):
            continue
        i0, j0, k0 = blocks[at - 1] if at else (0, 0, 0)
        back = ahead = 0
        while back < k and words[a - 1 - back] == words[b - 1 - back]:
            back += 1
            # when all of the block moves down, the printed words just above it join the gap
            top = i0 + k0 if back == k and j0 + k0 == j else a - back
            if whole(top, b - back):
                for d in range(back):
                    match[b - 1 - d], match[a - 1 - d] = match[a - 1 - d], -1
                break
        else:
            while not misread and ahead < k2 and words[a + ahead] == words[b + ahead]:
                ahead += 1
                if whole(a + ahead, b + ahead):
                    for d in range(ahead):
                        match[a + d], match[b + d] = match[b + d], -1
                    break
    return match


def _holds(words: list[str], key: str) -> bool:
    """Whether the words, run together, hold `key`; a short one from the start of a word on ("D: Did she answer?" is not
    in "And did she answer?")."""
    text, starts = "".join(words), {0, *itertools.accumulate(len(w) for w in words)}
    at = text.find(key)
    while at >= 0 and at not in starts and len(key) < LONG:
        at = text.find(key, at + 1)
    return at >= 0


def _same_letters(printed: list[str], reader: list[str], back: bool = False) -> int:
    """How many of the reader's words, from the first on, are together the printed ones, split otherwise; 0 if not.
    With `back`, both lists run backwards."""
    want, got = "".join(printed[::-1] if back else printed), ""
    for k, w in enumerate(reader, 1):
        got = w + got if back else got + w
        if len(got) >= len(want):
            return k if got == want else 0
    return 0


def _level(a: Line, b: Line) -> bool:
    """Whether two printed lines stand side by side (columns, the cells of a table)."""
    return min(a.y1, b.y1) - max(a.y0, b.y0) > 0.5 * min(a.height, b.height)


def _labels(layout: list[Page], joined: dict[int, str]) -> set[str]:
    """The lines printed on many pages that the reader's text leaves out: running heads, link labels. A line it has on
    most of its pages is text (an entry in the reading list of each chapter, the scale under a form)."""
    on = collections.defaultdict(set)
    for n, pg in enumerate(layout, 1):
        for ln in pg.lines:
            on["".join(_words(ln.text))].add(n)
    often = {k: ns for k, ns in on.items() if k and len(ns) >= FURNITURE}
    return {k for k, ns in often.items() if 2 * sum(k in joined.get(n, "") for n in ns) <= len(ns)}


def _is_label(key: str, labels: set[str]) -> bool:
    """Whether a line is one of those printed on many pages, allowing for a misread letter or two."""
    return key in labels or any(
        abs(len(x) - len(key)) <= 2 and len(key) >= SHORT and difflib.SequenceMatcher(None, x, key).ratio() > 0.9
        for x in labels
    )


def _capitals(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) >= 0.8 * len(letters)


def _in_figure(ln: Line, figures: list[tuple[float, float, float, float]]) -> bool:
    x, y = (ln.x0 + ln.x1) / 2, (ln.y0 + ln.y1) / 2
    return any(a <= x <= a + w and b <= y <= b + h for a, b, w, h in figures)


def _pictures(figures: list, lines: list[Line], order: list[int], missing: set[int]) -> list:
    """The figures that are pictures. The converter can take a ruled table for one; its cells are in the reader's text."""
    out = []
    for f in figures:
        inside = [li for li in order if _in_figure(lines[li], [f])]
        if len(inside) < 3 or sum(li in missing for li in inside) > len(inside) / 2:
            out.append(f)
    return out


def _typeset(text: str, curly: bool) -> str:
    """`text` with the quotes the reader's text uses: OCR writes most of them straight."""
    if not curly:
        return text
    text = re.sub(r"(?<=[^\W_])'(?=[^\W_])", "’", text)
    text = re.sub(r"(^|[\s(\[“—–])'(?=\d0s|em\b|til\b|tis\b|twas\b)", r"\1’", text)
    text = re.sub(r"(^|[\s(\[—–‘])\"(?=\S)", r"\1“", text).replace('"', "”")
    return re.sub(r"(^|[\s(\[—–“])'(?=\S)", r"\1‘", text).replace("'", "’")


def _join(first: str, rest: str, vocabulary: collections.Counter) -> str:
    """A printed line and the paragraph that goes on from it. A word broken between them is made whole, keeping its
    hyphen only when the book writes it with one."""
    m = re.search(r"([^\W\d_]+)[-\u2010\u00ad]$", first)
    tail = re.match(r"[^\W\d_]+", rest)
    if not m or not tail:
        dash = re.search(r"\S[-–—/]$", first) or re.match(r"[–—]\S", rest)
        return first + rest if dash else f"{first} {rest}"
    whole = (m.group(1) + tail.group()).lower()
    split = f"{m.group(1)}-{tail.group()}".lower()
    if tail.group()[0].isupper() or vocabulary[split] > vocabulary[whole]:
        return first + rest
    return first[:-1] + rest


def _goes_on(ln: Line, nxt: Line, column: tuple[float, float], right: float) -> bool:
    """Whether the paragraph goes on from printed line `ln` to `nxt`: the line is full, that is, it starts at the
    left and the first word of the next one would not have fitted on it."""
    if _HYPHEN.search(ln.text):
        return True
    if ln.x1 - ln.x0 < 0.6 * (column[1] - column[0]):
        return False  # a short line in the middle or at the right: a title, a name under a quotation, an address
    letter = (nxt.x1 - nxt.x0) / max(1, len(nxt.text))
    word = nxt.text.split()[0] if nxt.text.split() else ""
    return ln.x1 + letter * (len(word) + 1) > right - 0.5 * letter


def _column(layout: list[Page]) -> tuple[float, float]:
    """The left and right edges of the book's text: the usual ones of its full pages."""
    full = [pg for pg in layout if len(pg.lines) >= 12] or [pg for pg in layout if pg.lines]
    if not full:
        return 0.0, 0.0
    return (
        statistics.median(min(ln.x0 for ln in pg.lines) for pg in full),
        statistics.median(max(ln.x1 for ln in pg.lines) for pg in full),
    )


def _nested(paras: list[str], here: list[str]) -> tuple[list[str], list[tuple[int, str]]]:
    """(the page's paragraphs without the inner lines that the paragraphs right after them give again, [(paragraph, the
    text cut from its end)]). `here`: the page's printed words."""
    printed = "".join(here)
    keys = ["".join(_words(p)) for p in paras]
    whole = "".join(keys)
    out, cuts = [], []
    for i, p in enumerate(paras):
        parts = p.split("\n")
        again = set(itertools.accumulate(keys[i + 1 :]))
        for a in range(len(parts) if len(parts) > 1 else 0):
            key = "".join(_words(" ".join(parts[a:])))
            start = key[: 2 * SHORT]
            if key in again and printed.count(start) < whole.count(start):
                cuts.append((len(out), " ".join(" ".join(parts[a:]).split())))
                parts = parts[:a]
                break
        if kept := " ".join(" ".join(parts).split()):
            out.append(kept)
    return out, cuts


def _overruns(readers: dict[int, _Reader], printed: dict[int, tuple[list[str], list[int]]]) -> dict[int, tuple]:
    """{page: (index of the first word of its reader text that belongs to the next page, how many of that word's letters
    are this page's)}."""
    out = {}
    for n, r in readers.items():
        (here, on), ahead = printed.get(n, ([], [])), printed.get(n + 1, ([], []))[0]
        above = [w for w, li in zip(here, on, strict=True) if li != on[-1]]
        if not here or not ahead or len(r.words) < 8:
            continue
        for k in range(min(len(r.words) - 4, len(ahead), 200), 1, -1):
            tail = r.words[-k:]
            # the last word can be cut short, and the first can be the end of a word broken across the pages
            if tail[:-1] != ahead[: k - 1] or not ahead[k - 1].startswith(tail[-1]):
                continue
            # a paragraph that is all the next page's words can stand where this page's last line should
            stands = len(r.words) - k in r.starts and above[-3:] == r.words[-k - 3 : -k]
            if len("".join(tail)) >= 8 and here[-k:] != tail and (here[-3:] == r.words[-k - 3 : -k] or stands):
                out[n] = len(r.words) - k, 0
            break
        if n not in out and n + 1 in readers:
            k = _doubled(r.words, readers[n + 1].words, here, ahead)
            if k:
                first = r.words[-k]
                out[n] = len(r.words) - k, len(first) - len(readers[n + 1].words[0])
    return out


def _doubled(words: list[str], following: list[str], here: list[str], ahead: list[str]) -> int:
    """How many of the page's last words open the next page's text as well, when only that page prints them. (The
    reader has them in full on both, so the print need not be read without a fault to tell.) The first can be a word
    broken across the pages: whole here, its end there."""
    end = words[-1]
    for k in range(min(len(words) - 4, len(following)), 7, -1):
        if following[k - 1] != end or words[-k + 1 :] != following[1:k]:
            continue
        if words[-k] != following[0] and words[-k] != here[-1] + following[0]:
            continue
        tail = words[-k:]
        blocks = difflib.SequenceMatcher(None, tail, ahead[: k + 10], autojunk=False).get_matching_blocks()
        there = sum(b.size for b in blocks) > 0.8 * k
        parts = {tuple(here[i : i + 4]) for i in range(len(here) - 3)}
        both = sum(tuple(tail[i : i + 4]) in parts for i in range(k - 3)) > 0.2 * (k - 3)
        return k if there and not both else 0
    return 0


def _plain(s: str) -> str:
    """`s` without spaces and with straight quotes and hyphens, to compare the reader's text with OCR."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s)).replace("...", "…").translate(_STRAIGHT)


def _last_mark(r: _Reader, page: Page, printed: tuple[list[str], list[int]], curly: bool) -> tuple[str, int]:
    """(the character the page prints after the reader's first paragraph and the reader leaves out, its line), or
    ("", -1); ("", its line) if the character printed can hardly stand there. The printed line must end as the paragraph
    does, but for that character."""
    words, on = printed
    last = max((i for i, (k, _, _) in enumerate(r.where) if k == 0), default=-1)
    if last < 0 or not words:
        return "", -1
    place = {j: i for i, j in enumerate(_align(words, on, r.words)) if j >= 0}
    if last in place:
        li = on[place[last]]
    elif last - 1 in place and place[last - 1] + 1 < len(words):  # the last word is itself cut short
        li = on[place[last - 1] + 1]
    else:
        return "", -1
    end = _plain(r.paras[0][r.where[last][1] :])  # its last word and what follows it
    for i in (li, li + 1):
        if i >= len(page.lines) or (i > li and not _HYPHEN.search(page.lines[li].text)):
            break  # the next line only when it has the rest of a word broken here
        text = _plain(page.lines[i].text)
        broken = len(r.paras) == 1 and i == on[-1] and bool(_HYPHEN.search(page.lines[i].text))
        text = text[:-1] if broken else text
        if not text[:-1].endswith(end) and not (i > li and end.endswith(text[:-1])):
            continue
        c = text[-1]
        # OCR misreads a note's number for a mark and the reverse, and adds commas: only what can stand here is taken
        if len(r.paras) > 1 and _plain(r.paras[1]) == c:
            break  # it is a paragraph of its own in the reader's text
        if c == ",":
            fits = len(r.paras) > 1 and r.paras[1][:1] in "“‘\"'"
        elif c in ".?!…:;":
            fits = end[-1] not in ".?!:;" and not (c in "?!" and re.search(r"[\"'.?!)\]]\d*$", _plain(r.paras[0][-8:])))
        elif c.isdigit():
            fits = not end[-1].isalpha()
        else:
            fits = c in _MARKS or (broken and c.isalpha())
        if fits:
            return ({'"': "”", "'": "’"}.get(c, c) if curly else c), i
        if c in _MARKS or c.isdigit():
            return "", i
    return "", -1


def _unmarked(r: _Reader, before: _Reader | None, after: _Reader | None) -> str:
    """What seems to be missing at the end of the page's first paragraph when the PDF's text layer has no more than the
    reader's text, or "": a paragraph that goes on from the page before runs over lines and ends in a bare letter with
    another paragraph below it, or a quotation opens in it and does not close."""
    first = r.paras[0]
    above = before.paras[-1] if before and before.paras else ""
    goes_on = bool(above) and not re.search(r"[.?!:][\"'”’)\]\d]*$", above)
    if len(r.paras) > 1 and goes_on and len(first) > RUNS and first[-1].isalpha():
        return "its paragraph ends without a mark"
    below = r.paras[1] if len(r.paras) > 1 else after.paras[0] if after and after.paras else ""
    whole = f"{above} {first}" if goes_on else first
    if first[-1] in ".?!,…—" and whole.count("“") > whole.count("”") and not below.startswith("“"):
        return "a quotation opens and does not close"
    return ""


def _stray(r: _Reader, here: list[str]) -> bool:
    """Whether the page's first paragraph is only a copy of the words after it, which the page prints once."""
    n = sum(k == 0 for k, _, _ in r.where)
    first, rest = "".join(r.words[:n]), "".join(r.words[n:])
    return len(first) >= SHORT and rest.startswith(first) and "".join(here).count(first[: 2 * SHORT]) < 2


def repair(
    pages: dict[int, list[str]],
    layout: list[Page],
    figures: dict[int, list[tuple[float, float, float, float]]] | None = None,
    headings: dict[int, list[str]] | None = None,
    links: dict[int, list[str]] | None = None,
    checked: set[int] | None = None,
) -> tuple[dict[int, list[str]], list[Change]]:
    """({PDF page: its paragraphs, repaired}, changes) for a book's reader text.

    `pages`: {PDF page: the reader's paragraphs, with their line breaks}, only pages whose text is the reader's.
    `layout`: the PDF's pages.
    `figures`: {PDF page: (x, y, width, height) boxes in points}. `headings`: {PDF page: titles of the sections that
    start on it}, which the library prints itself. `links`: {PDF page: the texts of its links}. `checked`: pages a
    person has read against the print, which stay as they are."""
    figures, checked = figures or {}, checked or set()
    often = collections.Counter("".join(_words(t)) for ts in (links or {}).values() for t in ts)
    links = {n: [t for t in ts if often["".join(_words(t))] < FURNITURE] for n, ts in (links or {}).items()}
    titles = {n: ["".join(_words(h)) for h in hs] for n, hs in (headings or {}).items()}
    everywhere = {h for hs in titles.values() for h in hs if h}
    column = _column(layout)
    printed = {n: _printed(layout[n - 1].lines) for n in range(1, len(layout) + 1)}
    changes: list[Change] = []
    for n in [n for n in pages if n in printed and n not in checked]:
        paras, cuts = _nested(pages[n], printed[n][0])
        pages = {**pages, n: paras} if cuts else pages
        changes += [Change(n, "given twice", t, k) for k, t in cuts]
    pages = {n: [" ".join(p.split()) for p in ps] for n, ps in pages.items()}
    readers = {n: _Reader(list(p)) for n, p in pages.items() if 1 <= n <= len(layout)}
    text = " ".join(p for ps in pages.values() for p in ps)
    curly = text.count("’") + text.count("“") > text.count("'") + text.count('"')
    vocabulary = collections.Counter(w.lower() for w in re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", text))

    cuts = {n: at for n, at in _overruns(readers, printed).items() if n not in checked}
    for n, (at, letters) in cuts.items():
        k, a, _ = readers[n].where[at]
        a += letters
        paras = readers[n].paras
        lost = " ".join([paras[k][a:], *paras[k + 1 :]])
        kept = paras[k][:a].rstrip(_OPENERS)
        readers[n] = _Reader(paras[:k] + ([kept] if kept else []))
        changes.append(Change(n, "overrun", lost, len(readers[n].paras) - 1))

    for n, r in readers.items():
        whole_cut = n in cuts and len(r.paras) == 1  # what is left of the page's only paragraph ends where it should
        if n in checked or not r.words or whole_cut or _stray(r, printed[n][0]):
            continue
        mark, li = _last_mark(r, layout[n - 1], printed[n], curly)
        if mark:
            readers[n] = _Reader([r.paras[0] + mark, *r.paras[1:]])
            changes.append(Change(n, "last mark", f"{r.paras[0][-30:]}{mark}", 0, li))
        elif li >= 0:
            changes.append(Change(n, "unsure", f"{r.paras[0][-30:]} [its last character is unclear]", 0, li))
        elif why := _unmarked(r, readers.get(n - 1), readers.get(n + 1)):
            changes.append(Change(n, "unsure", f"{r.paras[0][-30:]} [{why}]", 0))

    joined = {n: "".join(r.words) for n, r in readers.items()}
    labels = _labels(layout, joined)
    whole = {n: {"".join(_words(p)) for p in r.paras} for n, r in readers.items()}
    texts = {n: r.words for n, r in readers.items()}
    out = {n: list(p) for n, p in pages.items()}
    for n, r in readers.items():
        if n in checked:
            continue

        def repaired(r, n=n):
            return _repair_page(
                n,
                r,
                layout[n - 1],
                printed[n],
                texts,
                joined,
                whole,
                labels,
                figures.get(n, []),
                everywhere,
                titles.get(n, []),
                links.get(n, []),
                column,
                curly,
                vocabulary,
            )

        if _stray(r, printed[n][0]):
            paras, found = repaired(_Reader(r.paras[1:]))
            if any(c.para == 0 and c.line == printed[n][1][0] and c.kind != "unsure" for c in found):
                out[n] = paras
                changes += [Change(n, "stray copy", r.paras[0]), *found]
                continue
        out[n], found = repaired(r)
        changes += found
    for c in [c for c in changes if c.kind == "overrun"]:
        # the next page must hold what was cut here, or the cut would lose it
        if not "".join(_words(" ".join(out.get(c.page + 1, [])))).startswith("".join(_words(c.text))):
            changes.remove(c)
            changes = [x for x in changes if x.page != c.page] + [Change(c.page, "unsure", c.text)]
            out[c.page] = list(pages[c.page])
    return out, sorted(changes, key=lambda c: c.page)


def _linked(links: list[str], order: list[int], missing: set[int], keys: dict[int, str]) -> dict[int, tuple[str, int]]:
    """{the first printed line of a link that is on lines of its own: (its text, its last line)}, of lines missing from
    the reader's text."""
    texts = {"".join(_words(t)): re.sub(r"\s+", " ", t).strip() for t in links}
    out = {}
    for at, li in enumerate(order):
        key = ""
        for last in order[at : at + 4]:
            if last not in missing:
                break
            key += keys[last]
            if key in texts:
                out[li] = (texts[key], last)
                break
    return out


def _repair_page(  # noqa: C901
    n, r, page, printed, texts, joined, whole, labels, figures, headings, titles, links, column, curly, vocabulary
):
    words, on = printed
    paras = list(r.paras)
    if not words or not r.words:
        return paras, []
    match = _align(words, on, r.words)
    lines = page.lines
    of = collections.defaultdict(list)  # line -> its words' places in `words`
    for i, li in enumerate(on):
        of[li].append(i)
    order = [li for li in range(len(lines)) if of[li]]
    missing = {li for li in order if sum(match[i] >= 0 for i in of[li]) <= SAME_LINE * len(of[li])}
    body = [li for li in order if li not in missing]
    if not body:
        return paras, []
    boxes, figures = figures, _pictures(figures, lines, order, missing)
    tables = [f for f in boxes if f not in figures]
    height = statistics.median(lines[li].height for li in body)
    right = max(lines[li].x1 for li in body)
    beside = [texts[m] for m in (n - 1, n, n + 1) if m in texts]
    near = set().union(*(whole.get(m, set()) for m in (n - 1, n, n + 1)))

    changes: list[Change] = []
    before: dict[
        int, list[tuple[str, str, int]]
    ] = {}  # paragraph -> the lines put back in front of it, with their kind
    after: list[tuple[str, str, int]] = []
    keys = {li: "".join(words[i] for i in of[li]) for li in order}
    prints, has = collections.Counter(keys.values()), collections.Counter("".join(_words(p)) for p in paras)
    repeats = {li for li in missing if 0 < has[keys[li]] < prints[keys[li]]}
    linked = {
        li: v
        for li, v in _linked(links, order, missing - repeats, keys).items()
        if not any("".join(_words(v[0])) in t for t in titles)
    }
    # a line is put back only when it is lost alone; beside one that runs on into the text, numbers, words in a picture
    # and labels don't count (a line of its own there may be a chart's title)
    lost = missing - repeats
    aside = {
        li
        for li in lost
        if keys[li].isdigit() or _in_figure(lines[li], figures) or _is_label("".join(_words(lines[li].text)), labels)
    }
    until = -1
    for at, li in enumerate(order):
        if li not in missing or at <= until:
            continue
        ln, key, repeat = lines[li], keys[li], li in repeats
        link, last = linked.get(li, ("", li))
        printed_key = "".join(_words(ln.text))
        if key.isdigit() or _in_figure(ln, figures):
            continue
        short = len(_words(ln.text)) < LEAST and not (repeat or link)
        edge = not titles and (at == 0 or at + 1 == len(order))
        if short and (len(key) < 8 or not (edge or _ADDRESS.search(ln.text))):
            continue
        if not repeat and _is_label(printed_key, labels):
            continue
        if key in titles or any(len(key) >= SHORT and key in t for t in titles):
            continue
        if not (repeat or link) and (key in headings or printed_key in headings):
            continue
        if not (repeat or link) and (key in near or (len(key) >= SHORT and any(_holds(t, key) for t in beside))):
            continue
        # the reader's words on either side of the line, and what the reader has in its place
        above = next((i for i in range(of[li][0] - 1, -1, -1) if match[i] >= 0), -1)
        prev = match[above] if above >= 0 else -1
        below = next((i for i in range(of[last][-1] + 1, len(words)) if match[i] >= 0), None)
        nxt = match[below] if below is not None else len(r.words)
        # words the two split otherwise ("don-t-/say") are not in the line's place
        prev += _same_letters(words[above + 1 : of[li][0]], r.words[prev + 1 : nxt])
        nxt -= _same_letters(words[of[last][-1] + 1 : below][::-1], r.words[prev + 1 : nxt][::-1], back=True)
        instead = "".join(r.words[prev + 1 : nxt])
        if nxt - prev - 1 > 2 or difflib.SequenceMatcher(None, instead, key).ratio() > 0.5:
            continue  # the reader has other words here: the line was misread, not lost
        text = _typeset(re.sub(r"\s+", " ", ln.text).strip(), curly)
        if repeat:
            text = next(p for p in paras if "".join(_words(p)) == key)  # the reader's own wording of it
        if link:
            until = order.index(last)
            beside_it = any(k != li and k != last and of[k] and _level(ln, x) for k, x in enumerate(lines))
            into = next((p for w, p in r.starts.items() if prev < w <= nxt), None)
            if beside_it or (into is None and below is not None):
                changes.append(Change(n, "unsure", link, line=li))
            elif into is None:
                after.append((link, "link", li))
            else:
                before.setdefault(into, []).append((link, "link", li))
            continue
        first = next((p for w, p in r.starts.items() if prev < w <= nxt), None)
        under = lines[on[below]] if below is not None else None
        if under is not None and _HYPHEN.search(ln.text):
            under = lines[li + 1]  # it can hold no more than the end of the word broken here
        near_it = under is not None and under.y0 - ln.y0 < 2.2 * max(height, ln.height)
        one = near_it and _goes_on(ln, under, column, right)
        company = lost - aside if one else lost
        alone = not company & {order[i] for i in (at - 1, at + 1) if 0 <= i < len(order)}
        # a chapter's first line can be tall: its drop cap reaches down beside the next one
        drop = one and first is not None and len(of[li]) >= 6 and SIZE[1] * height < ln.height < 5 * height
        sized = drop or SIZE[0] * height <= ln.height <= SIZE[1] * height
        beside_it = any(k != li and of[k] and _level(ln, x) and not (drop and x is under) for k, x in enumerate(lines))
        title = _capitals(text) and not one and not repeat  # a chart's title, more often than not
        echo = not repeat and len(key) < SHORT and key in joined[n]  # a few words the page has elsewhere
        doubt = short or title or echo or not (alone or repeat) or (not repeat and _in_figure(ln, tables))
        if doubt or beside_it or not sized:
            changes.append(Change(n, "unsure", text, line=li))
        elif at + 1 == len(order) and not instead:
            if _HYPHEN.search(text):
                text = text[:-1]  # the reader breaks such a word between the pages without its hyphen
            after.append((text, "repeated line" if repeat else "last line", li))
        elif first is None or below is None:
            changes.append(Change(n, "unsure", text, line=li))
        else:
            kind = "repeated line" if repeat else "first line" if one else "own line"
            before.setdefault(first, []).append((text, kind, li))

    done = []
    for k, p in enumerate(paras):
        put = before.get(k, [])
        for i, (text, kind, li) in enumerate(put):
            if kind == "first line" and i + 1 == len(put):  # it goes on into the paragraph, appended just below
                p = _join(text, p, vocabulary)
                changes.append(Change(n, kind, text, len(done), li))
            else:
                done.append(text)
                changes.append(Change(n, kind, text, len(done) - 1, li))
        done.append(p)
    for text, kind, li in after:
        done.append(text)
        changes.append(Change(n, kind, text, len(done) - 1, li))
    return done, changes
