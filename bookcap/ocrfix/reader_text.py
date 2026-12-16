"""Words and lines corrected from the reader's own page text."""

from __future__ import annotations

import re

from PIL import Image

# --- words corrected from the reader's own text -------------------------------------------------------

_RT_CLEAN = str.maketrans({"­": None, "​": None, " ": " ", " ": " ", " ": " ", " ": " "})
_RT_QUOTES = set("\"'“”‘’—–")


def _rt_tokens(s: str) -> list[str]:
    import unicodedata

    return re.findall(r"\S+", unicodedata.normalize("NFKC", (s or "").translate(_RT_CLEAN)))


def _rt_style(t: str) -> str:
    return (
        t.replace("’", "'")
        .replace("‘", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("—", "-")
        .replace("–", "-")
        .replace("′", "'")
    )


def _rt_core(s: str) -> str:
    return re.sub(r"^[^\w]+|[^\w]+$", "", s)


def _rt_lev(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def reader_word(ocr_word: str, reader: str, anchored: bool = False) -> str | None:
    """The reader's word in place of OCR's when OCR misread it ("Fabrenheit", "tound", "L" for "8",
    "18-80" for "78-80", a dash read as a hyphen, curly quotes dropped); None to leave OCR's word. Never
    drops a stop or other mark OCR read, never glues on a note number the page sets apart ("Roy" / "6Roy",
    "nature." / "nature.3"), never takes a word that differs by more than two letters."""
    x, y = ocr_word, reader
    if x == y:
        return None
    if re.search(r"[-\u00ad]$", x) and not re.search(r"[-\u2014\u2013]$", y):
        return None  # half a word broken at the line's end ("shad-" / "shadow.")
    sx, sy = _rt_style(x), _rt_style(y)
    if sx == sy:
        return y if "-" in x and ("—" in y or "–" in y) else None
    cx, cy = _rt_core(sx), _rt_core(sy)
    if not cx or not cy:
        return None
    if cx == cy:
        extra, lost = set(y) - set(x), set(x) - set(y)
        return y if extra and extra <= _RT_QUOTES and not (lost - _RT_QUOTES - {";", ":"}) else None
    words_x = bool(re.search(r"[^\W\d_]", cx))
    if words_x and (
        (cx in cy and re.fullmatch(r"\d+", cy.replace(cx, "", 1)))
        or (cy in cx and re.fullmatch(r"\d+", cx.replace(cy, "", 1)))
    ):
        return None
    if words_x and re.sub(r"\d+$", "", cx) == re.sub(r"\d+$", "", cy):
        return None

    def tail(t):
        return re.sub(r"[\W\d_]+$", "", t)

    if tail(cx) == tail(cy) and re.search(r"\d\W*$", cy) and not re.search(r"\d\W*$", cx):
        return None
    if (cy.startswith(cx) and re.match(r"[\W_]+[^\W_]", cy[len(cx) :])) or (
        cy.endswith(cx) and re.search(r"[^\W_][\W_]+$", cy[: -len(cx)])
    ):
        return None  # the next word joined on ("1." / "1.I", "losers" / "losers\u2014a"), not "(ames" / "(James"
    if (cx.isdigit() and not re.search(r"\d", cy) or cy.isdigit() and not re.search(r"\d", cx)) and len(cx) != len(cy):
        return None  # a number for a word ("3" / "To")
    if (
        cx.startswith(cy)
        and len(cx) > len(cy)
        and re.search(r"[^\W_]", cx[len(cy) :])
        and not (cx[len(cy) :] in ("i", "I", "l") and set(y) & set("\u201d\u2019\"')]"))
    ):
        # (OCR has more than the reader there: "1x2" / "1"; but its "i" for a closing quote, "talki" / "talk.\u201d",
        # or its "l" for a closing bracket, "inactivel," / "[inactive],", is a misread)
        return None  # (OCR has more than the reader there: "1x2" / "1")
    # (compared letter for letter, apostrophes aside: "Tve" / "I've")
    lx, ly = re.sub(r"['\u2019]", "", cx), re.sub(r"['\u2019]", "", cy)
    if _rt_lev(lx, ly) > 2:
        return None
    import difflib

    if len(ly) >= 4 and difflib.SequenceMatcher(None, lx, ly).ratio() < 0.6:
        return None
    if len(cx) == 1 and len(cy) == 1 and cx.isalpha() == cy.isalpha() and not anchored:
        return None  # one letter for another: only with the text either side matching
    return y


def correct_from_reader_text(ocr: dict, page_text, image_path=None) -> list[dict]:  # noqa: C901
    """Words OCR misread, corrected from the reader's own text of the same screen (Apple Books captures):
    OCR's words and the reader's are aligned in order, and a word is replaced only where the text either
    side of it matches (or it ends the page's text), and only as `reader_word` allows. Boxes are kept.
    Words OCR skipped between two lines are not put onto either when the page (`image_path`) shows a line
    of ink of their own between them: fill_gap_lines sets them there. Returns the corrections made
    ({"from", "to"})."""
    import difflib

    if not page_text:
        return []
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s))]
    # the line's text and its words say the same first: repairs made to the text (quotes, glyphs) go into
    # the words, which the PDF's text layer is drawn from; the reader's text then has the last word
    for line in ocr.get("lines", []):
        toks = _rt_tokens(line.get("text", ""))
        if line.get("words") and len(line["words"]) == len(toks):
            # (small edits only, word by word: a text that says something else altogether is a slip of an
            # earlier step, and the words, which sit where the page prints them, are kept)
            if all(
                w.get("text", "") == t or _rt_lev(_rt_style(w.get("text", "")), _rt_style(t)) <= 2
                for w, t in zip(line["words"], toks, strict=False)
            ):
                for w, t in zip(line["words"], toks, strict=False):
                    w["text"] = t
    start_words = {id(ln): [w.get("text", "") for w in ln.get("words") or []] for ln in ocr.get("lines", [])}
    slots = []  # (line, word index or None, token index in the line's text)
    A = []
    for line in ocr.get("lines", []):
        words = line.get("words") or []
        if words and len(words) == len(_rt_tokens(line.get("text", ""))):
            for k, w in enumerate(words):
                slots.append((line, k, None))
                A.append(w.get("text", ""))
        else:
            for k, t in enumerate(_rt_tokens(line.get("text", ""))):
                slots.append((line, None, k))
                A.append(t)
    if not A or not B:
        return []
    sm = difflib.SequenceMatcher(None, [_rt_style(a) for a in A], [_rt_style(b) for b in B], autojunk=False)
    ops = sm.get_opcodes()
    pairs = []
    blocks = []
    hyfix = []
    inserts = []
    figs = re.sub(r"[\W_]", "", " ".join(ln.get("text", "") for ln in ocr.get("figure_lines", []))).lower()
    for k, (op, a0, a1, b0, b1) in enumerate(ops):
        if (
            op == "insert"
            and b1 - b0 <= 3
            and 0 < k < len(ops) - 1
            and ops[k - 1][0] == "equal"
            and ops[k + 1][0] == "equal"
        ):
            # words OCR skipped with the text either side read ("the shape of" / "the of"): the reader's
            # words go in beside their neighbour, unless they are a picture's words, kept out by design
            t = " ".join(B[b0:b1])
            key = re.sub(r"[\W_]", "", t).lower()
            if re.search(r"[A-Za-z0-9]", t) and not (key and key in figs) and key != "image":
                inserts.append((a0, t))
            continue
        if op != "replace" or max(a1 - a0, b1 - b0) > 3 or not (k > 0 and ops[k - 1][0] == "equal"):
            continue
        if a1 - a0 != b1 - b0:
            after = k + 1 >= len(ops) or ops[k + 1][0] == "equal"

            def letters(ts):
                return re.sub(r"[^A-Za-z\u00c0-\u024f]", "", "".join(ts)).lower()

            ja, jb = "".join(A[a0:a1]), " ".join(B[b0:b1])
            hy = [d for d in range(a0, a1 - 1) if re.search(r"[-\u00ad]$", A[d])]
            if after and len(hy) == 1 and a1 - a0 == b1 - b0 + 1:
                # a word broken at the line's end with a misread in it ("mutu-" "ally" "belpful." / "mutually"
                # "helpful."): compare the word whole, then put the reader's spelling back across the break
                h = hy[0]
                joined = A[:h] + [A[h][:-1] + A[h + 1]] + A[h + 2 :]
                for d in range(b1 - b0):
                    ai = a0 + d if a0 + d < h else a0 + d + 1
                    x, y = (joined[a0 + d], B[b0 + d])
                    if a0 + d == h:
                        fx = reader_word(x, y, True)
                        cut = len(A[h]) - 1
                        if (
                            fx
                            and len(fx) > cut
                            and _rt_core(_rt_style(fx))[:2].lower() == _rt_core(_rt_style(x))[:2].lower()
                        ):
                            # a compound's own hyphen at the break ("all-" "nighter" / "all-nighter") stays
                            # with the first half only, not "all-" "-nighter"
                            rest = fx[cut + 1 :] if fx[cut] in "-\u2010\u2011" else fx[cut:]
                            if rest:
                                hyfix.append((h, fx[:cut] + "-", rest))
                    else:
                        pairs.append((ai, y))
                continue
            same_line = slots[a0][0] is slots[a1 - 1][0]  # (never joined across a line break)
            if (
                after
                and same_line
                and letters(A[a0:a1]) != letters(B[b0:b1])
                and not any(re.search(r"[-\u00ad]$", t) for t in A[a0:a1])
                and (
                    difflib.SequenceMatcher(None, _rt_style(ja), _rt_style(jb.replace(" ", ""))).ratio() >= 0.75
                    or _rt_lev(letters(A[a0:a1]), letters(B[b0:b1])) <= 2
                )
            ):  # ("Hater" / "I later")
                blocks.append((a0, a1, B[b0:b1]))  # OCR split or joined words wrongly ("okayiDe" / "okay.\u201d De")
            else:
                pairs.append((a0, B[b0]))  # ("Mark, L ABCDEF..." / "Mark, 8"): the first word only
            continue
        if not (k + 1 >= len(ops) or ops[k + 1][0] in ("equal", "delete", "insert")):
            continue
        pairs.extend((a0 + d, B[b0 + d], True) for d in range(a1 - a0))
    made = []
    touched = set()
    for pr in pairs:
        ai, y = pr[0], pr[1]
        new = reader_word(A[ai], y, len(pr) > 2 and pr[2])
        if not new:
            continue
        line, wi, ti = slots[ai]
        if wi is not None:
            line["words"][wi]["text"] = new
        else:
            toks = _rt_tokens(line.get("text", ""))
            toks[ti] = new
            line["text"] = " ".join(toks)
        touched.add(id(line))
        made.append({"from": A[ai], "to": new})
    # inserted words must fit on their line: a table's row is one line of the reader's text but separate
    # cells to OCR, and "Company A 5.67 10.54" was put into the 64 px cell that holds "0.69"
    per = sorted(
        ln["box"][2] / len(ln.get("text", ""))
        for ln in ocr.get("lines", [])
        if ln.get("box") and len(ln.get("text", "")) >= 10
    )
    per_char = per[len(per) // 2] if per else 0.0

    def fits(line, t) -> bool:
        if not per_char or not line.get("box"):
            return True
        n = len(" ".join(w.get("text", "") for w in line["words"]) if line.get("words") else line.get("text", ""))
        return line["box"][2] / max(1, n + 1 + len(t)) >= 0.6 * per_char

    gray = None
    if image_path is not None and inserts:
        try:
            import numpy as np

            with Image.open(image_path) as im:
                gray = np.asarray(im.convert("L"))
        except Exception:
            gray = None

    def own_line_between(a, b) -> bool:
        # an index's one-word entry ("problem") OCR skipped between two entries it read: a printed line of
        # its own sits in the room between the two lines' boxes (a line's height of room, with ink in it)
        if gray is None or not a.get("box") or not b.get("box"):
            return False
        sx_ = gray.shape[1] / float(ocr.get("width") or gray.shape[1])
        sy_ = gray.shape[0] / float(ocr.get("height") or gray.shape[0])
        ax_, bx_ = a["box"], b["box"]
        lh_ = min(ax_[3], bx_[3])
        y0_, y1_ = int((ax_[1] + ax_[3]) * sy_), int(bx_[1] * sy_)
        if y1_ - y0_ < 0.6 * lh_ * sy_ or y1_ - y0_ > 4 * lh_ * sy_:
            return False  # (no room, or a heading's or a picture's space, not a skipped line)
        if min(ax_[0] + ax_[2], bx_[0] + bx_[2]) - max(ax_[0], bx_[0]) < 0.5 * min(ax_[2], bx_[2]):
            return False  # (not one column: a folio above a chapter's first line)
        x0_, x1_ = int(min(ax_[0], bx_[0]) * sx_), int(max(ax_[0] + ax_[2], bx_[0] + bx_[2]) * sx_)
        if x1_ - x0_ < 2:
            return False
        for o_ in ocr.get("lines", []):
            ob = o_.get("box")
            if o_ is a or o_ is b or not ob:
                continue
            if (
                ob[1] < bx_[1]
                and ob[1] + ob[3] > ax_[1] + ax_[3]
                and ob[0] < max(ax_[0] + ax_[2], bx_[0] + bx_[2])
                and ob[0] + ob[2] > min(ax_[0], bx_[0]) - lh_
            ):
                return False  # (another line reaches into the room: a drop cap beside the two)
        inked_ = ((gray[y0_:y1_, x0_:x1_] < 140).sum(axis=1) > 0.02 * (x1_ - x0_)).sum()
        return inked_ >= 0.4 * lh_ * sy_

    for a0, t in inserts:
        # beside the word before, on its line; at a line's start (a paragraph's "\u201cI" beside a drop
        # cap), before the word that follows
        prev_line = slots[a0 - 1][0] if a0 > 0 else None
        nxt = slots[a0] if a0 < len(slots) else None
        host = (
            nxt[0]
            if nxt is not None and (prev_line is None or prev_line is not nxt[0])
            else (slots[a0 - 1][0] if a0 > 0 else None)
        )
        if host is None or not fits(host, t):
            continue
        # (only words fill_gap_lines can set: a page range alone, "117-29.", stays beside its neighbour)
        if (
            prev_line is not None
            and nxt is not None
            and prev_line is not nxt[0]
            and re.search(r"[A-Za-z]", t)
            and own_line_between(prev_line, nxt[0])
        ):
            continue
        if nxt is not None and (prev_line is None or prev_line is not nxt[0]):
            line, wi, ti = nxt
            if wi is not None:
                line["words"][wi]["text"] = t + " " + line["words"][wi]["text"]
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = t + " " + toks[ti]
                line["text"] = " ".join(toks)
        else:
            line, wi, ti = slots[a0 - 1]
            if wi is not None:
                line["words"][wi]["text"] = line["words"][wi]["text"] + " " + t
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = toks[ti] + " " + t
                line["text"] = " ".join(toks)
        touched.add(id(line))
        made.append({"from": "", "to": t})
    for h, first, second in hyfix:
        if (first, second) == (A[h], A[h + 1]):
            continue
        for ai, t in ((h, first), (h + 1, second)):
            if t == A[ai]:
                continue
            line, wi, ti = slots[ai]
            if wi is not None:
                line["words"][wi]["text"] = t
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = t
                line["text"] = " ".join(toks)
            touched.add(id(line))
        made.append({"from": A[h] + " " + A[h + 1], "to": first + " " + second})
    for a0, a1, bb in blocks:
        # the reader's words over OCR's: one each, the rest with the last; OCR's leftover words emptied
        n = a1 - a0
        new = bb[: n - 1] + [" ".join(bb[n - 1 :])] if len(bb) >= n else bb + [""] * (n - len(bb))
        for d, t in enumerate(new):
            line, wi, ti = slots[a0 + d]
            if wi is not None:
                line["words"][wi]["text"] = t
            else:
                toks = _rt_tokens(line.get("text", ""))
                toks[ti] = t
                line["text"] = " ".join(x for x in toks if x)
            touched.add(id(line))
        made.append({"from": " ".join(A[a0:a1]), "to": " ".join(bb)})
    for line in ocr.get("lines", []):
        if line.get("words") and any(w.get("text") == "" for w in line["words"]):
            line["words"] = [w for w in line["words"] if w.get("text") != ""]
            split_spaced_words(line)
            if id(line) in touched:
                relay_words(line)
            line["text"] = " ".join(w.get("text", "") for w in line["words"])
            continue
        if line.get("words"):
            split_spaced_words(line)
            was, now = start_words.get(id(line), []), [w.get("text", "") for w in line["words"]]
            changed_n = sum(1 for a_, b_ in zip(was, now, strict=False) if a_ != b_)
            if id(line) in touched and (len(was) != len(now) or (changed_n >= 2 and changed_n > 0.3 * len(now))):
                relay_words(line)  # mostly other words now: OCR's boxes were sized for those
            joined = " ".join(w.get("text", "") for w in line["words"])
            if joined != line.get("text"):
                line["text"] = joined
                if id(line) in touched:
                    line.setdefault("repairs", []).append({"kind": "reader_text"})
    return made


def _rows_left_to_right(lines: list[dict]) -> list[dict]:
    """OCR's lines in the order the reader's text runs: lines OCR listed one after another on the same row
    (a table's cells, read date, position, number, name) put left to right, so each cell meets its own
    words ("5", "Jan Novak", "Mar. 3, 1990", "Defense"). Only rows of three cells or more: a speaker's
    label in the margin beside its line ("Thera-" / "pist:") keeps OCR's order. Lines a row apart keep OCR's
    order."""
    hs = sorted(ln["box"][3] for ln in lines if ln.get("box"))
    if not hs:
        return lines
    mh = hs[len(hs) // 2]
    out, run = [], []

    def mid(ln):
        return ln["box"][1] + ln["box"][3] / 2

    for ln in lines:
        if run and ln.get("box") and run[0].get("box") and abs(mid(ln) - mid(run[0])) <= 0.5 * mh:
            run.append(ln)
            continue
        out += sorted(run, key=lambda q: q["box"][0]) if len(run) > 2 else run
        run = [ln]
    out += sorted(run, key=lambda q: q["box"][0]) if len(run) > 2 else run
    return out


_RT_QSTYLE = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "′": "'", "«": '"', "»": '"'})


def _rt_punctuated(x: str, y: str) -> str:
    """OCR's word `x` with the reader's punctuation round it, where the reader's word `y` is the same word
    (the same letters, capitals aside) carrying marks OCR lost: a sentence's stop ("online" / "online."),
    its question mark, a closing quote ("massacre\"" / "massacre.\""). OCR's letters stay (small capitals,
    a note number). Only marks are added, never taken away: the reader's text drops the stop of a paragraph
    carried over to the next page, and OCR's mark is the page's. Returns `x` when nothing is to be added."""
    if "\ufffc" in y:
        return x
    m_x = re.fullmatch(r"(\W*)(.*?\w)(\W*)", x)
    m_y = re.fullmatch(r"(\W*)(.*?\w)(\W*)", y)
    if not m_x or not m_y or m_x.group(2).lower() != m_y.group(2).lower():
        return x
    import collections

    for g in (1, 3):
        have = collections.Counter(m_x.group(g).translate(_RT_QSTYLE))
        want = collections.Counter(m_y.group(g).translate(_RT_QSTYLE).replace("-", ""))
        if have - want:
            return x  # OCR has a mark the reader's word lacks: the page's, kept as read
    if re.search(r"[()\[\]]", m_y.group(1) + m_y.group(3)) and not re.search(r"[()\[\]]", m_x.group(1) + m_x.group(3)):
        return x  # a bracket OCR did not see: the reader's word is another one (a label)
    lead = m_y.group(1) if len(m_y.group(1).translate(_RT_QSTYLE)) > len(m_x.group(1)) else m_x.group(1)
    trail = m_y.group(3) if len(m_y.group(3).translate(_RT_QSTYLE)) > len(m_x.group(3)) else m_x.group(3)
    if "-" in m_y.group(3) or "­" in m_y.group(3):
        trail = m_x.group(3)
    # (guillemets OCR read for the page's curly quotes, "And?»": the reader's quotes)
    if re.search("[«»]", m_x.group(1)) and m_x.group(1).translate(_RT_QSTYLE) == m_y.group(1).translate(_RT_QSTYLE):
        lead = m_y.group(1)
    if re.search("[«»]", m_x.group(3)) and m_x.group(3).translate(_RT_QSTYLE) == m_y.group(3).translate(_RT_QSTYLE):
        trail = m_y.group(3)
    return lead + m_x.group(2) + trail


def _rt_other_number(x: str, y: str) -> bool:
    """OCR read a number and the reader's word in its place is a different number: a table's rows met out
    of step (rank "29" given to the row above), not a misread, for print's digits read true. OCR's stays."""
    if x[-1:] in ".,;:" and y.startswith(x) and y[len(x) :].isdigit() and len(y) - len(x) <= 3:
        return False  # the same number with its note number, which OCR missed ("1931." / "1931.8")
    cx, cy = re.sub(r"[^\w.,]", "", x).strip(".,"), re.sub(r"[^\w.,]", "", y).strip(".,")
    # (the same count of digits: "1975-" / "19752" is the year and its note number, which the reader has)
    return (
        bool(re.fullmatch(r"[\d.,]+", cx) and re.fullmatch(r"[\d.,]+", cy))
        and cx != cy
        and len(re.sub(r"\D", "", cx)) == len(re.sub(r"\D", "", cy))
    )


def _rt_glued_note(x: str, y: str) -> str | None:
    """The note number the reader's text runs into a note's first word ("45Wikiquote," for OCR's
    "Wikiquote,"), or None."""
    g = re.fullmatch(r"(\d{1,3})(\D.*)", y)
    return g.group(1) if g and _rt_core(x) and _rt_core(g.group(2)).lower() == _rt_core(x).lower() else None


def _rt_benign(x: str, y: str) -> bool:
    """OCR's word and the reader's differ only in what the page prints otherwise: capitals (small caps,
    "SOCIAL" / "social"), a note number the page sets apart ("event." / "event.79", "world." /
    "world.V"), or quote style."""
    cx, cy = _rt_core(_rt_style(x)), _rt_core(_rt_style(y))
    if cx.lower() == cy.lower():
        return True
    m = re.fullmatch(r"(.*?\w[.,;:!?)\]”’\"']+)(\d{1,3})", x)
    if m and _rt_core(_rt_style(m.group(1))).lower() == cy.lower():
        return True  # OCR's note number after the stop, which the reader's text leaves out

    def strip(t):
        return re.sub(r"(?:\d+|[IVXivx]+)$", "", re.sub(r"[\W_]+$", "", t))

    if cx and strip(cy) and (strip(cy) == cx or strip(cy) == strip(cx)) and cy != cx:
        return bool(re.search(r"(\d+|[IVXivx]+)$", cy)) and len(cy) > len(cx)
    return False


def split_spaced_words(line: dict) -> int:
    """A word box that now holds several words (a correction put "I later" where OCR read "Hater", or a
    skipped word beside its neighbour) becomes one box per word, the box shared out by letter count, so
    each word is drawn where the page shows it. Returns the number of boxes split."""
    out, n = [], 0
    for w in line.get("words") or []:
        parts = (w.get("text") or "").split()
        if len(parts) <= 1 or not w.get("box"):
            out.append(w)
            continue
        x, y, bw, bh = w["box"]
        total = sum(len(p_) for p_ in parts) + (len(parts) - 1)
        at = x
        for _k, p_ in enumerate(parts):
            width = bw * len(p_) / max(1, total)
            out.append(
                {**{kk: vv for kk, vv in w.items() if kk not in ("text", "box")}, "text": p_, "box": [at, y, width, bh]}
            )
            at += width + bw / max(1, total)
        n += 1
    if n:
        line["words"] = out
    return n


def relay_words(line: dict) -> None:
    """The line's word boxes laid out afresh across the line, each as wide as its share of the letters
    (a line whose words were mostly replaced: OCR's boxes were for other words)."""
    ws = [w for w in line.get("words") or [] if w.get("box")]
    if not ws:
        return
    x0 = min(w["box"][0] for w in ws)
    x1 = max(w["box"][0] + w["box"][2] for w in ws)
    if line.get("box") and x1 - x0 < 0.5 * line["box"][2]:
        # words not placed yet (a line set from the reader's text, its words at the line's start): the
        # line's own box is their span
        x0, x1 = line["box"][0], line["box"][0] + line["box"][2]
    y, h = line["box"][1], line["box"][3]
    total = sum(len(w.get("text", "")) for w in ws) + (len(ws) - 1)
    unit = (x1 - x0) / max(1, total)
    at = x0
    for w in ws:
        width = unit * len(w.get("text", ""))
        w["box"] = [at, y, width, h]
        at += width + unit


def reconcile_lines(ocr: dict, page_text) -> list[dict]:  # noqa: C901
    """Each OCR line of the page's text set to the reader's own words for it (Apple Books captures): the
    reader's text is aligned to OCR's in order, a line's share of it is what lies between the last word
    matched on the lines before and the first matched on the lines after, and the line takes it where
    the two agree well enough (half its words matched, or, for a line OCR garbled whole, a line between
    two matched lines of about the same length). A word broken at the line's end keeps its break; a note
    number, small capitals and quote style stay as the page prints them; picture placeholders are
    skipped. Boxes are kept: the reader's words go into OCR's words in order. Returns the lines changed."""
    import difflib

    if not page_text:
        return []
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s)) if w not in ("Image", "￼")]
    lines = [
        ln for ln in ocr.get("lines", []) if ln.get("words") and len(ln["words"]) == len(_rt_tokens(ln.get("text", "")))
    ]
    if not lines or not B:
        return []
    lines = _rows_left_to_right(lines)
    # notes' numbers OCR read apart, in the margin, as lines of their own ("45" beside "Wikiquote, …")
    margin_nums = [
        (_rt_core(ln["text"]), ln["box"][1] + ln["box"][3] / 2, ln["box"][3])
        for ln in lines
        if ln.get("box") and re.fullmatch(r"\d{1,3}", _rt_core(ln.get("text", "")))
    ]

    def beside(num, ln):
        return (
            num is not None
            and bool(ln.get("box"))
            and any(
                n_ == num and abs(m_ - (ln["box"][1] + ln["box"][3] / 2)) <= max(h_, ln["box"][3])
                for n_, m_, h_ in margin_nums
            )
        )

    A, owner = [], []
    for li, ln in enumerate(lines):
        for w in ln["words"]:
            A.append(w.get("text", ""))
            owner.append(li)
    sm = difflib.SequenceMatcher(None, [_rt_style(a) for a in A], [_rt_style(b) for b in B], autojunk=False)
    amap = [None] * len(A)
    only_ocr = [False] * len(A)  # words on the page the reader's text doesn't have (a running head)
    for op, a0, a1, b0, _b1 in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                amap[a0 + d] = b0 + d
        elif op == "delete":
            for d in range(a1 - a0):
                only_ocr[a0 + d] = True
    hs = sorted(ln["box"][3] for ln in lines if ln.get("box"))
    med_h = hs[len(hs) // 2] if hs else 0
    starts = []
    k = 0
    for ln in lines:
        starts.append(k)
        k += len(ln["words"])
    starts.append(len(A))
    first = [
        next((amap[j] for j in range(starts[li], starts[li + 1]) if amap[j] is not None), None)
        for li in range(len(lines))
    ]
    last = [
        next((amap[j] for j in range(starts[li + 1] - 1, starts[li] - 1, -1) if amap[j] is not None), None)
        for li in range(len(lines))
    ]
    changed = []
    for li, ln in enumerate(lines):
        n = len(ln["words"])
        anch = sum(1 for j in range(starts[li], starts[li + 1]) if amap[j] is not None)
        prev = next((last[q] for q in range(li - 1, -1, -1) if last[q] is not None), None)
        nxt = next((first[q] for q in range(li + 1, len(lines)) if first[q] is not None), None)
        # (with nothing matched before the line, its share reaches back as many words as it has before its
        # first match: "Tpainted the whole ..." / "I painted the whole ..."; likewise after its last)
        lead = next((j - starts[li] for j in range(starts[li], starts[li + 1]) if amap[j] is not None), 0)
        trail = next(
            (starts[li + 1] - 1 - j for j in range(starts[li + 1] - 1, starts[li] - 1, -1) if amap[j] is not None), 0
        )

        def letters_of(ts):
            return re.sub(r"[^\w]", "", "".join(ts)).lower()

        def reach(fixed, ocr_part, back):
            # how far the share reaches past the line's last match: the reader's words whose letters best
            # match what OCR read there ("Thiked" / "I" "hiked"), at most two words more
            if not ocr_part:
                return fixed
            want = letters_of(ocr_part)
            best = None
            for extra in range(0, 3):
                k_ = len(ocr_part) + extra
                cand = B[max(0, fixed - k_) : fixed] if back else B[fixed : fixed + k_]
                cost = (
                    _rt_lev(want, letters_of(cand)) if abs(len(want) - len(letters_of(cand))) <= 2 else 9,
                    abs(len(want) - len(letters_of(cand))),
                )
                if best is None or cost < best[0]:
                    best = (cost, k_)
            k_ = best[1] if best[0][0] <= 2 else len(ocr_part)
            return max(0, fixed - k_) if back else min(len(B), fixed + k_)

        lo = (
            (prev + 1)
            if prev is not None
            else (
                reach(first[li], [A[j] for j in range(starts[li], starts[li] + lead)], True)
                if first[li] is not None
                else None
            )
        )
        hi = (
            nxt
            if nxt is not None
            else (
                reach(last[li] + 1, [A[j] for j in range(starts[li + 1] - trail, starts[li + 1])], False)
                if last[li] is not None
                else None
            )
        )
        if lo is None or hi is None or hi <= lo:
            continue
        if (
            nxt is None
            and last[li] is not None
            and trail == 0
            and hi < len(B)
            and all(re.fullmatch(r"[’”]+", t) for t in B[hi:])
        ):
            # the page's last line ending on a matched word, the reader's text ending with closing quotes
            # after it (a nested close, 'end.’ ”'): they are this line's
            hi = len(B)
        if anch:
            # the line's own matched words bound its share on their side when no neighbour does
            lo = min(lo, first[li])
            hi = max(hi, last[li] + 1)
        span = B[lo:hi]
        words = [w.get("text", "") for w in ln["words"]]
        # a word broken at the end of the line before, or of this line, keeps OCR's part of it
        head_fix = None
        if (
            li > 0
            and re.search(r"[-­]$", lines[li - 1]["words"][-1].get("text", ""))
            and span
            and amap[starts[li]] is None
        ):
            # the rest of a word broken at the line before ("quently" of "frequently"): its spelling from
            # the reader's word, after the part on the line before
            whole, part = span[0], lines[li - 1]["words"][-1].get("text", "")[:-1]
            rest = whole[len(part) :] if len(whole) > len(part) else ""
            # (a compound broken at its own hyphen, "second-lowest-" / "paid": the hyphen is the line
            # before's already, not the start of this line's part)
            if rest[:1] in ("-", "‐", "‑"):
                rest = rest[1:]
            first_w = ln["words"][0].get("text", "")
            if rest and rest != first_w and _rt_lev(rest.lower(), first_w.lower()) <= 1:
                head_fix = rest
            head_ok = bool(rest) and _rt_lev(rest.lower(), first_w.lower()) <= 1
            span = span[1:]
            words_from = 1
        else:
            words_from = 0
            head_ok = False
        words_to = n
        tail_fix = None
        if re.search(r"[-­]$", words[-1]) and amap[starts[li + 1] - 1] is None and span:
            # the reader's whole word for OCR's first part ("tre-" / "frequently"): the part is corrected
            # to the reader's spelling, the break kept
            whole, frag = span[-1], words[-1][:-1]
            cut = len(frag)
            if len(whole) > cut and _rt_lev(frag.lower(), whole[:cut].lower()) <= 1 and whole[:cut] != frag:
                tail_fix = whole[:cut] + "-"
            span = span[:-1]
            words_to = n - 1
        body = words[words_from:words_to]
        if head_fix or tail_fix:
            before = ln.get("text", "")
            if head_fix:
                ln["words"][0]["text"] = head_fix
            if tail_fix:
                ln["words"][-1]["text"] = tail_fix
            ln["text"] = " ".join(w.get("text", "") for w in ln["words"])
            changed.append({"from": before, "to": ln["text"]})
        if (
            not body
            and span
            and n == 1
            and words_from == 1
            and head_ok
            and not re.search(r"[-­]$", words[-1])
            and re.fullmatch(r"[’”]+(?: [’”]+)*", " ".join(span))
            and not (li + 1 < len(lines) and lines[li + 1]["words"][0].get("text", "")[:1] in "’”")
        ):
            # a line holding only the rest of a broken word ("resched-" / "ule.’") and the outer quote of
            # a nested close after it: the quote closes this line
            before = ln.get("text", "")
            ln["words"][0]["text"] = ln["words"][0].get("text", "") + " " + " ".join(span)
            ln["text"] = " ".join(w.get("text", "") for w in ln["words"])
            ln.setdefault("repairs", []).append({"kind": "reader_line"})
            changed.append({"from": before, "to": ln["text"]})
            continue
        if not body or not span:
            continue
        # a word OCR read without its line-end hyphen ("park" / next line "ing lot"): the reader's whole
        # word is not taken for it, or the line after would repeat its end
        if li + 1 < len(lines) and amap[starts[li + 1] - 1] is None and span:
            nxt_first = _rt_core(lines[li + 1]["words"][0].get("text", "")).lower()
            last_b, last_a = _rt_core(span[-1]).lower(), _rt_core(body[-1]).lower()
            # (a web address broken after a slash: "…/site/" then "newsweek/")
            if (
                last_a
                and nxt_first
                and last_b.startswith(last_a)
                and len(last_a) < len(last_b)
                and last_b[len(last_a) :].lstrip("/.-_").startswith(nxt_first[:3])
            ):
                span = span[:-1]
                body = body[:-1]
                words_to -= 1
                if not body or not span:
                    continue
        own = n - sum(1 for j in range(starts[li], starts[li + 1]) if only_ocr[j])
        ok = anch >= 1 and anch >= 0.5 * own and 0.5 <= len(span) / max(1, len(body)) <= 2
        if not ok and anch == 0 and prev is not None and nxt is not None:
            # a line OCR garbled whole (a script face, a dedication; a drop cap's lines read as one tall
            # line), between two matched lines: about as long as the printed lines it covers
            rows = max(1, round(ln["box"][3] / med_h)) if med_h and ln.get("box") else 1
            ca, cb = sum(len(x) for x in body), sum(len(x) for x in span)
            ok = 0.7 <= cb / max(1, ca) <= 1.4 * rows and len(span) <= (2 * len(body) + 2) * rows
        if not ok:
            continue
        sm2 = difflib.SequenceMatcher(None, [_rt_style(a) for a in body], [_rt_style(b) for b in span], autojunk=False)
        new = list(body)
        did = False
        for op, a0, a1, b0, b1 in sm2.get_opcodes():
            if op == "equal" or op == "delete":
                continue
            if op == "insert":
                # only between two of the line's words, and only words: at the line's ends they may be the
                # neighbouring line's, and dots spaced out (". . .") are OCR's "..." already
                t = " ".join(span[b0:b1])
                op_m = re.fullmatch(r"([’”]+(?: [’”]+)*)(?: [“‘]+)+", t)
                if (
                    a0 == len(body)
                    and op_m
                    and li + 1 < len(lines)
                    and amap[starts[li + 1]] is None
                    and not re.search(r"[^\W_]", lines[li + 1]["words"][0].get("text", ""))
                ):
                    # the next paragraph's opening quote after it ("’ ” “"), which OCR read as a mark of its
                    # own at the next line's start ("«"): that one is the next line's
                    t = op_m.group(1)
                if 0 < a0 < len(body) and re.search(r"[^\W_]", t):
                    new[a0 - 1] = new[a0 - 1] + " " + t
                    did = True
                elif (
                    a0 == len(body)
                    and words_to == n
                    and re.fullmatch(r"[’”]+(?: [’”]+)*", t)
                    and not (li + 1 < len(lines) and lines[li + 1]["words"][0].get("text", "")[:1] in "’”")
                ):
                    # the outer quote of a nested close ('end.’ ”', a no-break space between): a token of
                    # its own in the reader's text, it closes this line, never opens the next (a straight quote OCR
                    # read at the next line's start is that line's opening quote)
                    new[a0 - 1] = new[a0 - 1] + " " + t
                    did = True
                continue
            seg_a, seg_b = body[a0:a1], span[b0:b1]
            # (at the line's ends, no more words than OCR read there, unless the line on that side ends or
            # starts on a matched word, so the words between can only be this line's: "Thiked" / "I hiked")
            open_start = a0 == 0 and words_from == 0 and not (li == 0 or amap[starts[li] - 1] is not None)
            open_end = (
                a1 == len(body) and words_to == n and not (li + 1 >= len(lines) or amap[starts[li + 1]] is not None)
            )
            if (open_start or open_end) and len(seg_b) > len(seg_a):
                if len(seg_a) == 0:
                    continue
                seg_b = seg_b[-len(seg_a) :] if open_start and not open_end else seg_b[: len(seg_a)]
            if not re.search(r"[^\W_]", " ".join(seg_b)):
                continue
            if "\ufffc" in " ".join(seg_b):
                continue  # the reader's mark for a blank the page prints ("nothing to\ufffc; he")
            if (
                len(seg_a) != len(seg_b)
                and seg_a
                and re.search(r"\d", " ".join(seg_b))
                and all(re.fullmatch(r"[\d.,]+", _rt_core(x) or "x") for x in seg_a)
            ):
                # a table's numbers met out of step with the reader's: OCR's stay (numbers both sides; not
                # an ellipsis OCR ran into a word, "...1" for ". . . I")
                continue
            if len(seg_a) == len(seg_b) and all(_rt_benign(x, y) for x, y in zip(seg_a, seg_b, strict=False)):
                # the same words: the reader's marks OCR lost round them (a stop, a closing quote) are taken
                for d, (x, y) in enumerate(zip(seg_a, seg_b, strict=False)):
                    if new[a0 + d] == x and _rt_punctuated(x, y) != x:
                        new[a0 + d] = _rt_punctuated(x, y)
                        did = True
                continue
            # (only what fits where OCR read: about as long, so the word is drawn in its own place; a web
            # address that runs on to the next line is not put into its first part's box)
            la, lb = sum(len(_rt_core(x)) for x in seg_a), sum(len(_rt_core(y)) for y in seg_b)
            if not (0.6 <= lb / max(1, la) <= 1.6) and not (la <= 3 and lb <= 6):
                if len(seg_a) == len(seg_b):
                    # word for word, each where it fits on its own: a web address the reader has whole
                    # beside a misread word ("newsweek/" "inactivel," / "www.…/newsweek/" "[inactive],")
                    # (only a misread letter or two: not a list's number glued on, "YOUR" / "6.YOUR", nor
                    # punctuation alone)
                    for d, (x, y) in enumerate(zip(seg_a, seg_b, strict=False)):
                        ax, ay = re.sub(r"[\W_]", "", x), re.sub(r"[\W_]", "", y)
                        same_len = len(ax) == len(ay) or (
                            len(ax) == len(ay) + 1 >= 5
                            and ax.isalpha()
                            and ay.isalpha()
                            and ax.lower().startswith(ay.lower())
                        )
                        if (
                            ax
                            and ay
                            and ax != ay
                            and same_len
                            and _rt_lev(ax.lower(), ay.lower()) <= 2
                            and not _rt_benign(x, y)
                            and not _rt_other_number(x, y)
                        ):
                            new[a0 + d] = y
                            did = True
                continue
            if len(seg_a) == len(seg_b):
                repl = [
                    x
                    if _rt_other_number(x, y) or beside(_rt_glued_note(x, y), ln)
                    else y
                    if not _rt_benign(x, y)
                    else _rt_punctuated(x, y)
                    for x, y in zip(seg_a, seg_b, strict=False)
                ]
            else:
                m = len(seg_a)
                repl = (
                    seg_b[: m - 1] + [" ".join(seg_b[m - 1 :])] if len(seg_b) >= m else seg_b + [""] * (m - len(seg_b))
                )
            if a1 == len(body) and words_to == n and li + 1 < len(lines) and repl:
                # the line's last word is not given the next line's start: a web address broken after a
                # slash ("…/site/" then "newsweek/") keeps its first part here, or the next line repeats it
                nxt_first = _rt_core(lines[li + 1]["words"][0].get("text", "")).lower()
                x_, y_ = _rt_core(seg_a[-1]).lower(), _rt_core(repl[-1]).lower()
                if (
                    nxt_first
                    and x_
                    and len(x_) < len(y_)
                    and y_.startswith(x_)
                    and y_[len(x_) :].lstrip("/.-_ ").startswith(nxt_first)
                ):
                    repl[-1] = seg_a[-1]
            new[a0:a1] = repl
            did = True
        if not did:
            continue
        before = ln.get("text", "")
        old_words = [w.get("text", "") for w in ln["words"]]
        for d, t in enumerate(new):
            ln["words"][words_from + d]["text"] = t
        ln["words"] = [w for w in ln["words"] if w.get("text") != ""]
        split_spaced_words(ln)
        now = [w.get("text", "") for w in ln["words"]]
        changed_n = sum(1 for a_, b_ in zip(old_words, now, strict=False) if a_ != b_)
        if len(now) != len(old_words) or (changed_n >= 2 and changed_n > 0.3 * len(now)):
            relay_words(ln)  # mostly other words now: OCR's boxes were sized for those
        ln["text"] = " ".join(w.get("text", "") for w in ln["words"])
        if ln["text"] != before:
            ln.setdefault("repairs", []).append({"kind": "reader_line"})
            changed.append({"from": before, "to": ln["text"]})
    return changed


def fill_gap_lines(ocr: dict, page_text, image_path) -> int:  # noqa: C901
    """Lines OCR never read, from the reader's own text (Apple Books captures): where the reader's words
    between two read lines are missing from OCR's text, and the page leaves room for them (a gap of one
    or more lines' spacing between the two, with ink in it, not a picture's), they are set as lines in
    that gap, each word as wide as its share of the letters. A word or two (an index's one-word entries) is set
    only between two exactly read lines, each row boxed to its own ink. Returns the number of lines added."""
    import difflib

    import numpy as np
    from PIL import Image

    if not page_text:
        return 0
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s)) if w not in ("Image", "￼")]
    lines = sorted(
        (lin for lin in ocr.get("lines", []) if lin.get("words") and lin.get("box")), key=lambda lin: lin["box"][1]
    )
    if len(lines) < 4 or not B:
        return 0
    A, owner = [], []
    for li, lin in enumerate(lines):
        for w in lin["words"]:
            A.append(w.get("text", ""))
            owner.append(li)
    sm = difflib.SequenceMatcher(None, [_rt_style(a) for a in A], [_rt_style(b) for b in B], autojunk=False)
    amap = {}
    for op, a0, a1, b0, _b1 in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                amap[a0 + d] = b0 + d
    first_w, last_w = {}, {}
    for j, li in enumerate(owner):
        first_w.setdefault(li, j)
        last_w[li] = j
    steps = [
        b["box"][1] - a["box"][1]
        for a, b in zip(lines, lines[1:], strict=False)
        if 0 < b["box"][1] - a["box"][1] < 3 * a["box"][3]
    ]
    if len(steps) < 3:
        return 0
    step = sorted(steps)[len(steps) // 2]
    hs = sorted(lin["box"][3] for lin in lines)
    lh = hs[len(hs) // 2]
    figs = {
        re.sub(r"[\W_]", "", t).lower() for lin in ocr.get("figure_lines", []) for t in _rt_tokens(lin.get("text", ""))
    }
    with Image.open(image_path) as im:
        g = np.asarray(im.convert("L"))
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])

    def flat(t):
        return re.sub(r"[\W_]", "", _rt_style(t)).lower()

    def ink_rows(y0, y1, x0, x1, wmax, left, nmax):
        # each printed line of ink in [y0, y1) (searched across the column and as far again to the right, a
        # long entry under short ones) as (x0, y, x1) in page units, at most nmax of them, each a line's
        # height and starting at the column's edge (an entry or a sub-entry's indent, not an ornament centred
        # under a heading); None for a speck, an empty gap, or anything else
        sx0, sx1 = max(0, x0 - int(0.5 * lh * sx)), min(g.shape[1], x1 + int(wmax * sx))
        region = g[max(0, y0) : y1, sx0:sx1] < 140
        on = np.where(region.sum(axis=1) > 0)[0]
        bands_ = []
        for r_ in on:
            if bands_ and r_ - bands_[-1][1] <= 2:
                bands_[-1][1] = r_
            else:
                bands_.append([r_, r_])
        bands_ = [b_ for b_ in bands_ if b_[1] + 1 - b_[0] >= 0.3 * lh * sy]
        if not bands_ or len(bands_) > nmax or any(b_[1] + 1 - b_[0] > 1.6 * lh * sy for b_ in bands_):
            return None
        out = []
        for r0_, r1_ in bands_:
            cols = np.where(region[r0_ : r1_ + 1].sum(axis=0) > 0)[0]
            mid = (max(0, y0) + (r0_ + r1_ + 1) / 2) / sy
            out.append((float((sx0 + cols[0]) / sx), float(mid - lh / 2), float((sx0 + cols[-1] + 1) / sx)))
        if any(sp[0] > left + 2 * lh for sp in out):
            return None
        return out

    # lines OCR read whose words matched none of the reader's: a line read out of the reader's order (a
    # table's first heading, level with the others but sorted after them) is not missing
    matched = {owner[j] for j in amap}
    unmatched = {
        flat(" ".join(w.get("text", "") for w in lin["words"])) for li, lin in enumerate(lines) if li not in matched
    }
    unmatched.discard("")

    def read_elsewhere(words):
        return flat(" ".join(words)) in unmatched

    def place(missing, spans):
        # one or two words over the rows found: one row each, the rest with the last
        n = len(spans)
        chunks = [[t] for t in missing[: n - 1]] + [missing[n - 1 :]]
        for (x0_, y_, x1_), ch in zip(spans, chunks, strict=False):
            ln = {
                "text": " ".join(ch),
                "box": [x0_, y_, x1_ - x0_, lh],
                "from_reader_text": True,
                "words": [{"text": t, "box": [x0_, y_, 1, lh]} for t in ch],
            }
            relay_words(ln)
            added.append(ln)

    def edge_words(words):
        return (
            1 <= len(words) <= 2
            and re.search(r"[A-Za-z]", " ".join(words))
            and not any(re.sub(r"[\W_]", "", t).lower() in figs for t in words)
        )

    added = []
    # an index's first or last entry OCR skipped, above the first line read or below the last: the reader's
    # words before or after that line's exact match, set on the lines of ink right there
    fl, ll = lines[0], lines[-1]
    cx0 = min(lin["box"][0] for lin in lines)
    cx1 = max(lin["box"][0] + lin["box"][2] for lin in lines)
    wmax = max(lin["box"][2] for lin in lines)
    k = amap.get(first_w[0])
    if k is not None and flat(A[first_w[0]]) == flat(B[k]) and edge_words(B[:k]) and not read_elsewhere(B[:k]):
        y1 = int(fl["box"][1] * sy)
        spans = ink_rows(int(y1 - (k + 0.5) * step * sy), y1, int(cx0 * sx), int(cx1 * sx), wmax, cx0, k)
        if spans:
            place(B[:k], spans)
    k = amap.get(last_w[len(lines) - 1])
    if (
        k is not None
        and flat(A[last_w[len(lines) - 1]]) == flat(B[k])
        and edge_words(B[k + 1 :])
        and not read_elsewhere(B[k + 1 :])
    ):
        y0 = int((ll["box"][1] + ll["box"][3]) * sy)
        n_ = len(B) - k - 1
        spans = ink_rows(
            y0, min(g.shape[0], int(y0 + (n_ + 0.5) * step * sy)), int(cx0 * sx), int(cx1 * sx), wmax, cx0, n_
        )
        if spans:
            place(B[k + 1 :], spans)
    for li in range(len(lines) - 1):
        a, b = lines[li], lines[li + 1]
        gap = b["box"][1] - a["box"][1]
        rows = round(gap / step) - 1
        if rows < 1 or gap > 6 * step:
            continue
        ax, bx = a["box"], b["box"]
        if (
            min(ax[0] + ax[2], bx[0] + bx[2]) - max(ax[0], bx[0]) < 0.5 * min(ax[2], bx[2])
            and abs(ax[0] - bx[0]) > 2 * lh
        ):
            continue  # (not one column; an index's short heading over an indented entry is)
        i_end, j_start = amap.get(last_w[li]), amap.get(first_w[li + 1])
        head = None
        if i_end is None:
            # the line above ends in a word broken at the line's end ("star-" / the reader's "staring"):
            # anchor on the word before it, one for one; the broken word's rest starts the missing line
            for j in range(last_w[li] - 1, max(first_w[li], last_w[li] - 2) - 1, -1):
                if j in amap:
                    i_end = amap[j] + (last_w[li] - j)
                    break
            stem = A[last_w[li]].rstrip("-\u00ad")
            if (
                i_end is not None
                and A[last_w[li]].endswith(("-", "\u00ad"))
                and i_end < len(B)
                and _rt_style(B[i_end]).lower().startswith(_rt_style(stem).lower())
                and len(B[i_end]) > len(stem)
            ):
                head = B[i_end][len(stem) :]
        if j_start is None:
            for j in range(first_w[li + 1] + 1, min(last_w[li + 1], first_w[li + 1] + 2) + 1):
                if j in amap:
                    j_start = amap[j] - (j - first_w[li + 1])
                    break
        # a one-word line whose word OCR read with a stray comma ("world," for the reader's "world"): anchored
        # by its neighbouring word on the next or previous line, when the letters agree
        if j_start is None and first_w[li + 1] + 1 in amap:
            k = amap[first_w[li + 1] + 1] - 1
            if 0 <= k < len(B) and flat(A[first_w[li + 1]]) == flat(B[k]) != "":
                j_start = k
        if i_end is None and not head and last_w[li] - 1 in amap:
            k = amap[last_w[li] - 1] + 1
            if 0 <= k < len(B) and flat(A[last_w[li]]) == flat(B[k]) != "":
                i_end = k
        if i_end is None or j_start is None or j_start - i_end - 1 < 1:
            continue
        # both anchors the very words the two lines end and start with (a comma OCR added aside)
        exact = (
            j_start < len(B)
            and flat(A[last_w[li]]) == flat(B[i_end])
            and flat(A[first_w[li + 1]]) == flat(B[j_start]) != ""
        )
        # a word or two (an index's one-word entries "problem", "sickest" under a heading) only between two
        # lines both read exactly, and no more rows than words: one or two words loosely anchored could be a
        # misread word of a neighbouring line
        short = j_start - i_end - 1 < 3
        if short and (not exact or head):
            continue
        missing = ([head] if head else []) + B[i_end + 1 : j_start]
        if not re.search(r"[A-Za-z]", " ".join(missing)):
            continue
        if read_elsewhere(missing):
            continue
        if sum(1 for t in missing if re.sub(r"[\W_]", "", t).lower() in figs) > 0.5 * len(missing):
            continue  # a picture's words, kept out by design
        # the gap has ink where the missing lines would be
        x0, x1 = int(min(ax[0], bx[0]) * sx), int(max(ax[0] + ax[2], bx[0] + bx[2]) * sx)
        y0, y1 = int((ax[1] + ax[3]) * sy), int(bx[1] * sy)
        if y1 - y0 < 0.6 * lh * sy:
            continue
        spans = None
        if short:
            # a word or two: each printed line of ink in the gap (searched across the column and as far again
            # to the right, a long entry under short ones) is a row, no more rows than words; a speck or
            # an empty gap sets nothing. Each row is boxed to its own ink.
            spans = ink_rows(y0, y1, x0, x1, max(ax[2], bx[2]), min(ax[0], bx[0]), len(missing))
            if spans is None:
                continue
            rows = len(spans)
        else:
            inked = ((g[y0:y1, x0:x1] < 140).sum(axis=1) > 0.02 * (x1 - x0)).sum()
            if inked < 0.4 * rows * lh * sy:
                continue
        # the words shared out over the missing rows by letters, each row a line of its own
        total = sum(len(t) + 1 for t in missing)
        per = total / rows
        chunks, cur, acc = [], [], 0
        for t in missing:
            if cur and acc + len(t) > per * (len(chunks) + 1) and len(chunks) < rows - 1:
                chunks.append(cur)
                cur = []
            cur.append(t)
            acc += len(t) + 1
        chunks.append(cur)
        width = max(ax[2], bx[2])
        left = min(ax[0], bx[0])
        for r, ch in enumerate(chunks):
            y = ax[1] + step * (r + 1)
            n_ = sum(len(t) for t in ch) + len(ch) - 1
            w_ = width * (n_ / max(1, per)) if r == len(chunks) - 1 else width
            box = [left, y, min(width, w_), lh]
            if spans and r < len(spans):
                y = spans[r][1]
                box = [spans[r][0], y, spans[r][2] - spans[r][0], lh]
            ln = {
                "text": " ".join(ch),
                "box": box,
                "from_reader_text": True,
                "words": [{"text": t, "box": [box[0], y, 1, lh]} for t in ch],
            }
            relay_words(ln)
            added.append(ln)
    if added:
        ocr["lines"] = sorted(ocr["lines"] + added, key=lambda lin: (lin.get("box") or [0, 0])[1])
    return len(added)


def _trim_run(run: list, prev, nxt, flat) -> list:
    """A lost run without the words its neighbouring lines already show: a word the next line starts
    with ("51.Harlow" before "51. Harlow, E."), one the line before ends with, and the part of a
    hyphen-broken word the line before already holds ("Neurol" after "Ann Neu-" becomes "rol")."""
    run = list(run)
    if nxt is not None:
        nf = flat(nxt.get("text", ""))
        while run and flat(run[-1]) and nf.startswith(flat(run[-1])):
            run.pop()
    if prev is not None:
        pt = prev.get("text", "").rstrip()
        pf = flat(pt)
        while run and flat(run[0]) and pf.endswith(flat(run[0])):
            run.pop(0)
        if run and re.search(r"\w[-\u2010\u00ad]$", pt):
            frag = flat(pt.split()[-1])
            if frag and flat(run[0]).startswith(frag) and len(flat(run[0])) > len(frag):
                n, k = 0, 0
                while k < len(run[0]) and n < len(frag):
                    if flat(run[0][k]):
                        n += 1
                    k += 1
                run[0] = run[0][k:]
    return run


def fill_lost_runs(ocr: dict, page_text, image_path, min_run: int = 4) -> int:  # noqa: C901
    """A last pass for lines OCR never read that `fill_gap_lines` leaves: a run of the reader's words (at
    least `min_run`) that OCR's text of the page doesn't have anywhere, between the words OCR read before
    and after it (or before the first line read, or after the last), set on the lines of ink in that room
    that no line read covers. This takes the cases the gap rule skips: the line beside a drop cap under a
    centred heading, a page's first or last line (a footnote's tail), a line under a short heading. Runs that
    are mostly a picture's words, or that OCR read elsewhere on the page, are left; a room with no free line of
    ink sets nothing. Returns the number of lines added."""
    import difflib

    import numpy as np
    from PIL import Image

    if not page_text:
        return 0
    texts = page_text if isinstance(page_text, list) else [page_text]
    B = [w for s in texts for w in _rt_tokens(str(s)) if w not in ("Image", "\ufffc")]
    lines = sorted(
        (
            lin
            for lin in ocr.get("lines", [])
            if lin.get("words") and lin.get("box") and not lin.get("exclude_from_text_layer")
        ),
        key=lambda lin: lin["box"][1],
    )
    if len(lines) < 2 or len(B) < min_run:
        return 0

    def flat(t):
        return re.sub(r"[\W_]", "", _rt_style(t)).lower()

    A, owner = [], []
    for li, lin in enumerate(lines):
        for w in lin["words"]:
            A.append(w.get("text", ""))
            owner.append(li)
    sm = difflib.SequenceMatcher(None, [flat(a) for a in A], [flat(b) for b in B], autojunk=False)
    bmap = {}
    for op, a0, a1, b0, _b1 in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                bmap[b0 + d] = a0 + d
    page_flat = flat(
        " ".join(A + [lin.get("text", "") for lin in ocr.get("lines", []) if lin.get("exclude_from_text_layer")])
    )
    figs = {flat(t) for lin in ocr.get("figure_lines", []) for t in _rt_tokens(lin.get("text", ""))}
    fig_flat = flat(" ".join(lin.get("text", "") for lin in ocr.get("figure_lines", [])))
    hs = sorted(lin["box"][3] for lin in lines)
    lh = hs[len(hs) // 2]
    steps = [
        b["box"][1] - a["box"][1]
        for a, b in zip(lines, lines[1:], strict=False)
        if 0.8 * lh < b["box"][1] - a["box"][1] < 2.5 * lh
    ]
    step = sorted(steps)[len(steps) // 2] if steps else 1.4 * lh
    per_line = sorted(len(lin.get("text", "")) for lin in lines)[int(0.75 * (len(lines) - 1))] or 60
    try:
        with Image.open(image_path) as im:
            g = np.asarray(im.convert("L"))
    except Exception:
        return 0
    sx = g.shape[1] / float(ocr.get("width") or g.shape[1])
    sy = g.shape[0] / float(ocr.get("height") or g.shape[0])
    added = []

    def free_bands(y0, y1, x0, x1):
        y0, y1 = max(0, int(y0 * sy)), min(g.shape[0], int(y1 * sy))
        x0, x1 = max(0, int(x0 * sx)), min(g.shape[1], int(x1 * sx))
        if y1 - y0 < 0.5 * lh * sy or x1 - x0 < 4:
            return []
        reg = g[y0:y1, x0:x1] < 140
        on = np.where(reg.sum(axis=1) > 0.01 * (x1 - x0))[0]
        bands = []
        for r in on:
            if bands and r - bands[-1][1] <= 2:
                bands[-1][1] = r
            else:
                bands.append([r, r])
        out = []
        for r0, r1 in bands:
            if r1 + 1 - r0 < 0.3 * lh * sy:
                continue
            top, bot = (y0 + r0) / sy, (y0 + r1 + 1) / sy
            mid = (top + bot) / 2
            if any(
                lin["box"][1] <= mid <= lin["box"][1] + lin["box"][3]
                for lin in ocr.get("lines", []) + added
                if lin.get("box")
            ):
                continue  # a line OCR read (or one just set) already covers it
            cols = np.where(reg[r0 : r1 + 1].any(axis=0))[0]
            out.append((x0 / sx + cols[0] / sx, max(top, mid - lh / 2), x0 / sx + (cols[-1] + 1) / sx))
        return out

    i = 0
    while i < len(B):
        if i in bmap:
            i += 1
            continue
        j = i
        while j < len(B) and j not in bmap:
            j += 1
        run = B[i:j]
        i = j
        if len(run) < min_run or not re.search(r"[A-Za-z]", " ".join(run)):
            continue
        rf = flat(" ".join(run))
        if len(rf) < 12 or rf in page_flat or rf in fig_flat:
            continue  # read elsewhere on the page, or a picture's words
        if sum(1 for t in run if flat(t) in figs) > 0.5 * len(run):
            continue
        k0 = j - len(run) - 1
        prev = lines[owner[bmap[k0]]] if k0 >= 0 and k0 in bmap else None
        nxt = lines[owner[bmap[j]]] if j < len(B) and j in bmap else None
        if prev is None and nxt is None:
            continue
        run = _trim_run(run, prev, nxt, flat)
        if not run:
            continue
        rows = max(1, round(sum(len(t) + 1 for t in run) / per_line + 0.3))
        ref = [lin for lin in (prev, nxt) if lin]
        wide = max(ref, key=lambda lin: lin["box"][2])
        x0, x1 = wide["box"][0], wide["box"][0] + wide["box"][2]
        if prev is not None and nxt is not None:
            y0, y1 = prev["box"][1] + prev["box"][3], nxt["box"][1]
            if y1 - y0 > (rows + 5) * step:
                continue  # (a heading's space above a chapter's first line is allowed)
        elif nxt is not None:
            y0, y1 = nxt["box"][1] - (rows + 0.6) * step, nxt["box"][1]
        else:
            y0, y1 = prev["box"][1] + prev["box"][3], prev["box"][1] + prev["box"][3] + (rows + 0.6) * step
        spans = free_bands(y0, y1, x0, x1)
        if not spans or len(spans) > rows + 1:
            continue
        n = len(spans)
        total = sum(len(t) + 1 for t in run)
        chunks, cur, acc = [], [], 0
        for t in run:
            if cur and acc + len(t) > total / n * (len(chunks) + 1) and len(chunks) < n - 1:
                chunks.append(cur)
                cur = []
            cur.append(t)
            acc += len(t) + 1
        chunks.append(cur)
        for (sx0, y, sx1), ch in zip(spans, chunks, strict=False):
            ln = {
                "text": " ".join(ch),
                "box": [sx0, y, sx1 - sx0, lh],
                "from_reader_text": True,
                "lost_run": True,
                "words": [{"text": t, "box": [sx0, y, 1, lh]} for t in ch],
            }
            relay_words(ln)
            added.append(ln)
    if added:
        ocr["lines"] = sorted(ocr["lines"] + added, key=lambda lin: (lin.get("box") or [0, 0])[1])
    return len(added)


def _ink_columns(gray, y0: int, y1: int, x0: int, x1: int, thr: float):
    """Which columns of the band [y0, y1) x [x0, x1) hold ink (darker than thr)."""
    band = gray[max(0, y0) : max(max(0, y0) + 1, y1), max(0, x0) : max(max(0, x0) + 1, x1)]
    return (band < thr).any(axis=0)


def fit_word_boxes(ocr: dict, image_path) -> int:  # noqa: C901
    """Snap each word's box to the word's own ink, so selecting a word selects all of it and no more.
    OCR's word boxes, and words set from the reader's text over them, can sit a letter short ("in" ending
    inside the n) or slid along the line ("human resources" boxed as "an resourc"). In each level line the
    spaces between words are the gaps in the ink at least about a space wide: when there is one such gap
    per word break the boxes take them in order; otherwise each break moves to the nearest such gap close
    to where it was. The line's first word reaches left over ink that touches it (a drop cap's "I" in
    "In"), its last word right to its own last stroke. A line whose result doesn't fit its words (a gap
    count far off, a word squeezed or stretched past half or twice its width) keeps its boxes. Returns how
    many lines moved."""
    import numpy as np

    lines = [
        lin
        for lin in ocr.get("lines", [])
        if lin.get("words")
        and lin.get("box")
        and all(w.get("box") for w in lin["words"])
        and not lin.get("exclude_from_text_layer")
        and not lin.get("fixed_box")
    ]  # a word boxed by hand on its own ink (see _word_at)
    if not lines:
        return 0
    try:
        with Image.open(image_path) as im:
            g = np.asarray(im.convert("L"), dtype=np.int16)
    except Exception:
        return 0
    W, H = float(ocr.get("width") or g.shape[1]), float(ocr.get("height") or g.shape[0])
    kx, ky = g.shape[1] / W, g.shape[0] / H
    thr = float(np.percentile(g, 95)) - 60
    moved = 0
    for ln in lines:
        q = ln.get("quad")
        if q and len(q) == 8 and abs(q[5] - q[7]) > 0.03 * max(1.0, abs(q[4] - q[6])):
            continue  # a tilted line: its boxes aren't level runs of ink
        words = ln["words"]
        lx, ly, lw, lh = ln["box"]
        if lh <= 4 or lw <= 4:
            continue
        # the band: the line's middle (x-height and caps), clear of the lines above and below
        y0, y1 = int((ly + 0.2 * lh) * ky), int((ly + 0.8 * lh) * ky)
        pad = 1.2 * lh
        X0 = int(max(0, (lx - pad) * kx))
        X1 = int(min(g.shape[1], (lx + lw + pad) * kx))
        cols = _ink_columns(g, y0, y1, X0, X1, thr)
        if not cols.any():
            continue

        def to_px(x):
            return x * kx - X0  # noqa: B023

        def to_oc(c):
            return (c + X0) / kx  # noqa: B023

        # gaps in the ink: (start, end) column ranges with no ink
        gaps, c, n = [], 0, len(cols)
        while c < n:
            if not cols[c]:
                s = c
                while c < n and not cols[c]:
                    c += 1
                gaps.append((s, c))
            else:
                c += 1
        hpx = lh * ky
        space = [gp for gp in gaps if gp[1] - gp[0] >= 0.13 * hpx and gp[0] > 0 and gp[1] < n]
        starts = [to_px(w["box"][0]) for w in words]
        ends = [to_px(w["box"][0] + w["box"][2]) for w in words]
        inner = [gp for gp in space if starts[0] < (gp[0] + gp[1]) / 2 < ends[-1]]
        breaks = []
        if len(words) > 1 and len(inner) == len(words) - 1:
            breaks = inner
        elif len(words) > 1:
            prev = -1
            for k in range(len(words) - 1):
                b = (ends[k] + starts[k + 1]) / 2
                cand = [
                    gp
                    for gp in gaps
                    if gp[1] - gp[0] >= 0.08 * hpx
                    and (gp[0] + gp[1]) / 2 > prev
                    and abs((gp[0] + gp[1]) / 2 - b) <= 0.9 * hpx
                ]
                if not cand:
                    breaks = []
                    break
                gp = min(cand, key=lambda gp: abs((gp[0] + gp[1]) / 2 - b) - 0.5 * (gp[1] - gp[0]))
                breaks.append(gp)
                prev = (gp[0] + gp[1]) / 2
            if len(breaks) != len(words) - 1 or len(set(breaks)) != len(breaks):
                breaks = []
        if len(words) > 1 and not breaks:
            continue
        # each word's span of columns: from the break before it to the break after it
        lefts = [None] + [gp[1] for gp in breaks]
        rights = [gp[0] for gp in breaks] + [None]

        # the line's ends: ink touching the first word's box (gaps under a space wide), within reach
        def reach(c, step, limit, gap=0.13):
            last, blank = c, 0
            c += step
            while 0 <= c < n and blank < gap * hpx and (c - limit) * step <= 0:  # noqa: B023
                if cols[c]:  # noqa: B023
                    last, blank = c, 0
                else:
                    blank += 1
                c += step
            return last

        def ink_in(a, b):
            return np.nonzero(cols[max(0, int(a)) : max(0, int(b))])[0]  # noqa: B023

        first = ink_in(starts[0] - 0.15 * hpx, ends[0] if len(words) == 1 else lefts[1] if lefts[1] else ends[0])
        last = ink_in(starts[-1] if len(words) == 1 else rights[-2], ends[-1] + 0.15 * hpx)
        if not len(first) or not len(last):
            continue
        f0 = int(max(0, starts[0] - 0.15 * hpx)) + int(first[0])
        l1 = int(rights[-2] if len(words) > 1 else starts[-1]) + int(last[-1])
        # a drop cap sits a little apart from the rest of its word ("I" + "n a 200-year-old..."): reach it
        # when it stands taller than the line
        lefts[0] = reach(f0, -1, int(max(0, starts[0] - pad * kx)))
        if lefts[0] == f0 and words[0].get("text", "")[:1].isupper():
            # a column of ink taller than one and a half lines, unbroken: a drop cap, not the line above
            probe = int(max(0, f0 - 0.6 * hpx))
            ya, yb = int(max(0, (ly - 1.5 * lh) * ky)), int(min(g.shape[0], (ly + lh) * ky))
            blk = g[ya:yb, X0 + probe : X0 + f0] < thr
            tall = []
            for cc in range(blk.shape[1]):
                col, best, run = blk[:, cc], 0, 0
                for v in col:
                    run = run + 1 if v else 0
                    best = max(best, run)
                tall.append(best >= 1.4 * hpx)
            near = [cc for cc, t_ in enumerate(tall) if t_]
            if near and f0 - (probe + near[-1]) < 0.45 * hpx:
                lefts[0] = probe + near[0]
        rights[-1] = reach(l1, 1, int(min(n - 1, ends[-1] + 0.6 * hpx))) + 1
        new, ok = [], True
        for k in range(len(words)):
            a, b = lefts[k], rights[k]
            seg = ink_in(a, b)
            if not len(seg):
                ok = False
                break
            a2, b2 = a + int(seg[0]), a + int(seg[-1]) + 1
            ow = ends[k] - starts[k]
            if ow > 0 and not (0.5 * ow <= b2 - a2 <= 2.0 * ow + 0.3 * hpx):
                ok = False
                break
            new.append((max(0, a2 - 1), min(n, b2 + 1)))
        if not ok:
            continue
        changed = False
        for w, (a, b) in zip(words, new, strict=False):
            nb = [round(to_oc(a), 1), w["box"][1], round(to_oc(b) - to_oc(a), 1), w["box"][3]]
            if abs(nb[0] - w["box"][0]) > 0.5 or abs(nb[2] - w["box"][2]) > 0.5:
                w["box"] = nb
                changed = True
        if changed:
            xs = [w["box"][0] for w in words]
            xe = [w["box"][0] + w["box"][2] for w in words]
            ln["box"] = [min(xs), ly, max(xe) - min(xs), lh]
            moved += 1
    return moved
