"""Web and email addresses as a book prints them: recognising one, trimming the sentence's punctuation off
it, judging its top-level domain, and joining one that a line break split.

Pure text rules, moved unchanged out of pdfbuild.py (which still uses them under their old names). They
decide which printed text becomes a web link in the PDF, so a change here can change a book's links: run
the link tests (tests/test_link_addresses.py, test_links_brackets_and_openers.py, test_linkaudit.py,
test_paragraph_ends.py) and the regression check before merging one.
"""

from __future__ import annotations

import re

URL = re.compile(r"^(?:https?://|www\.)[^\s]+$|^(?:[a-z0-9-]+\.)+(?:com|org|net|edu|gov|io|co|uk)(?:/[^\s]*)?$", re.I)


EMAIL = re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$")


def trim_address(t: str) -> str:
    """An address without the sentence's punctuation after it or a closing bracket it doesn't open
    ("www.rescuetime.com)" is www.rescuetime.com; "en.wikipedia.org/wiki/X_(film)" keeps its bracket)."""
    while t and (
        t[-1] in ".,;:!?\u201d\u2019\"'"
        or (t[-1] in ")]}" and t.count(t[-1]) > t.count({")": "(", "]": "[", "}": "{"}[t[-1]]))
    ):
        t = t[:-1]
    return t


def bare_address(text: str) -> str | None:
    """An address as a link's text shows it in running prose ("(www.doodle.com)", "Donorschoose.org.",
    "(www.example.com.)", "(www.example-site.-" broken at a line end): the address alone, or None when the
    text is not one address."""
    t = (text or "").strip()
    if URL.match(t) or EMAIL.match(t):
        return t if t.endswith("-") else (trim_address(t) or t)
    s = t.lstrip("([{\u201c\u2018\"'")
    s = s if s.endswith("-") else trim_address(s)
    if s and (URL.match(s) or EMAIL.match(s)) and s != t:
        return s
    return None


TLDS = set(
    [
        "com",
        "org",
        "net",
        "edu",
        "gov",
        "mil",
        "int",
        "info",
        "biz",
        "name",
        "pro",
        "aero",
        "coop",
        "museum",
        "mobi",
        "asia",
        "tel",
        "travel",
        "jobs",
        "io",
        "co",
        "ai",
        "app",
        "dev",
        "me",
        "tv",
        "fm",
        "ly",
        "gl",
        "to",
        "ws",
        "cc",
        "la",
        "am",
        "im",
        "is",
        "it",
        "xyz",
        "online",
        "site",
        "blog",
        "news",
        "tech",
        "store",
        "shop",
        "media",
        "live",
        "life",
        "world",
        "today",
        "global",
        "email",
        "link",
        "club",
        "space",
        "website",
        "page",
        "cloud",
        "agency",
        "digital",
        "network",
        "solutions",
    ]
)


def real_tld(t: str) -> bool:
    """A host's last label is a real top-level domain: a common one, two letters (a country), or a short
    name that isn't an English word."""
    t = t.lower()
    if t in TLDS or re.fullmatch(r"[a-z]{2}", t):
        return True
    # a newer one (".nyc", ".berlin"): a short name that is not an English word ("www.the", "www.fool")
    return bool(re.fullmatch(r"[a-z]{3,6}", t)) and t not in dict_words()


_WORDS: set | None = None


URL_PIECE = re.compile(r"[A-Za-z0-9][/._=?&%#~-][A-Za-z0-9]")


def dict_words() -> set:
    global _WORDS
    if _WORDS is None:
        try:
            with open("/usr/share/dict/words") as f:
                _WORDS = {w.strip().lower() for w in f if w.strip().isalpha()}
        except OSError:
            _WORDS = set()
    return _WORDS


def join_address(head: str, tail: str, words: set | None = None) -> str:
    """Join two pieces of an address that a line break split. A hyphen at the break is the typesetter's
    in the host name, and in the path when the two halves make one word ("pro-" + "gram"); it belongs to
    the address in a hyphenated slug ("...-while-microsofts-" + "zune") or between two whole words
    ("sleep-" + "polls"). Without a word list only the slug rule applies."""
    if not head.endswith("-"):
        return head + tail
    body = head[:-1]
    if "/" not in re.sub(r"^[a-z]+://\s*", "", body, flags=re.I):
        return body + tail
    words = dict_words() if words is None else words
    seg = re.split(r"[/_.=?&]", body)[-1]
    left = seg.split("-")[-1].lower()
    right = re.match(r"[A-Za-z]*", tail).group(0).lower()  # type: ignore[union-attr]  # (can match nothing, never fails)

    def word(w):  # the system list has few plurals: "polls", "companies", "functions"
        return (
            w in words
            or (w.endswith("s") and w[:-1] in words)
            or (w.endswith("es") and w[:-2] in words)
            or (w.endswith("ies") and w[:-3] + "y" in words)
        )

    if left and right and word(left + right):
        return body + tail
    if "-" in seg or (left and right and word(left) and word(right)):
        return head + tail
    if left and right and len(left) <= 3 and not word(left) and word(right):
        return head + tail  # a short prefix on a word: "wp-" + "content" is wp-content
    return body + tail


ADDR_IN = re.compile(
    r"(?:https?://|www\.)[^\s\u2014\u2013()\[\]{}<>\"\u201c\u201d]+|"
    r"\b(?:[a-z0-9-]+\.)+(?:com|org|net|edu|gov)/[^\s\u2014\u2013()\[\]{}<>\"\u201c\u201d]*",
    re.I,
)


def printed_url(addr: str) -> str | None:
    """The address a printed web address opens, or None when it can't be one: a host without a common
    top-level domain ("www.examplesite.comor", two words run together), or no host at all ("www.")."""
    a = trim_address(addr)
    if a.endswith(("-", "_")):
        return None  # still broken (its end is on another page or already a link): not a whole address
    m = re.match(r"^(?:(https?)://)?([^/?#]+)(.*)$", a, re.I)
    if not m:
        return None
    host = m.group(2).lower()
    labels = host.split(".")
    if len(labels) < 2 or not all(labels) or not (labels[-1] in TLDS or re.fullmatch(r"[a-z]{2}", labels[-1])):
        return None
    if host.startswith("www.") and len(labels) < 3:
        return None
    return a if m.group(1) else "http://" + a


def address_goes_on(addr: str, nxt: str) -> bool:
    """Whether the next line's first word finishes an address that a line break split without a hyphen:
    "https://hbr." / "org/2015/05/...", "www.telegraph." / "co.uk/...", ".../site/" / "newsweek/",
    "...weightshock." / "htm.", "...parents_" / "b_2735929". Not a note number ("71."), not a word of
    prose, not a repeat of the address's own end, and not after an address that already looks whole
    (ending in a file name like ".html", or a bare host before anything but a path)."""
    tail = nxt.rstrip(".,;:)]}\u201d\u2019")
    if not tail or not re.fullmatch(r"[A-Za-z0-9_%~=&?#./:+-]+", tail) or re.fullmatch(r"\d{1,3}", tail):
        return False
    a = addr.rstrip(",;:)")
    if a.endswith(".") and re.fullmatch(r"(?:html?|shtml|php|aspx?|pdf|jsp|cfm)", tail, re.I):
        return True  # a file name broken before its extension ("weightshock." / "htm.")
    if not re.search(r"[/._=&?%-]|\d", tail):
        return False
    if a.rstrip(".").lower().endswith(tail.lower()):
        return False  # the address's end printed again
    body = re.sub(r"^[a-z]+://", "", a, flags=re.I)
    if re.search(r"\.(?:html?|shtml|php|aspx?|pdf|jsp|cfm)$", a, re.I):
        return False
    if "/" not in body:  # a host: only "org/..." after "hbr." or a path after "www.x.com"
        return bool(a.endswith(".") and re.match(r"^(?:[a-z]{2,6})(?:\.[a-z]{2})?(?:/|$)", tail)) or tail.startswith(
            "/"
        )
    return a[-1] in "/._=&?-~" or tail.startswith("/") or bool(re.search(r"[/_-]", tail)) and tail[0].islower()
