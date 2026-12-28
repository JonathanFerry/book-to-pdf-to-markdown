"""Independent verification of a searchable PDF.

A PDF passes only if three independent text extractors (poppler `pdftotext`,
pure-Python `pypdf`, and Apple PDFKit, the engine Preview uses) all return
each page's OCR text in page order; PDFKit search finds sampled words on the
right page; `pdftotext -bbox` places sampled words where OCR saw them; the
rendered page still looks like the source image (so the text layer really is
invisible); `qpdf --check` finds no structural error; and title/author are set.
"""

from __future__ import annotations

import difflib
import html
import itertools
import random
import re
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from . import native
from .util import is_cjk, run, word_chars, words


def letters(s: str) -> str:
    """The letters (any script) and digits that text comparisons count, lower-cased (util.word_chars)."""
    return word_chars(s)


def similarity(a: str, b: str) -> float:
    a, b = letters(a), letters(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return 2 * sum(m.size for m in sm.get_matching_blocks()) / (len(a) + len(b))


# A text layer agrees with OCR of its page when both readings hold the same words: this share of the layer's
# words is on the page (precision), and this share of the page's words is in the layer (recall). Correct layers,
# in one or two columns, score 0.95-1.0 both ways (Chinese 0.95-0.99, its OCR misreads a character now and
# then); a layer missing a third of its lines, or with a third of them from another text, about 0.7.
LAYER_MATCH_MIN = 0.9
# ...and its words are where the page prints them (in the same places as OCR's), or come in the same order as
# OCR reads them. Two columns read across fail the order and pass the places; lines in the wrong places fail both.
LAYER_ORDER_MIN = 0.85
# OCR of a page is weak below this confidence (letters weighted): Vision reading a script it doesn't know (a
# Greek page read as Latin) gives 0.3-0.5, a clear page 0.95-1.0.
OCR_CONFIDENT = 0.8
# a page with fewer letters than this in its OCR is not compared (a title page, a figure)
COMPARE_MIN_LETTERS = 40


def _placed_words(page: dict) -> list[tuple[str, float, float, float]]:
    """A page reading's words (util.words; Chinese and Japanese as character pairs), each with its place: the
    centre of the word as fractions of the page's width and height, and its line's height (same unit)."""
    w, h = float(page.get("width") or 0), float(page.get("height") or 0)
    if w <= 0 or h <= 0:
        return []
    out = []
    for ln in page.get("lines", []):
        box = ln.get("box") or [0, 0, 0, 0]
        for wd in ln.get("words") or [{"text": ln.get("text", ""), "box": box}]:
            toks = words(wd.get("text", ""), cjk_pairs=True)
            x0, y0, bw, bh = (float(v) for v in (wd.get("box") or box))
            for k, t in enumerate(toks):
                out.append((t, (x0 + bw * (k + 0.5) / len(toks)) / w, (y0 + bh / 2) / h, float(box[3]) / h))
    return out


def inside(pt: tuple[float, float], box: tuple[float, float, float, float]) -> bool:
    """A point (x, y) is in a box (x0, y0, x1, y1), all as shares of the page."""
    return box[0] <= pt[0] <= box[2] and box[1] <= pt[1] <= box[3]


# a page turned a quarter, half or three quarters (/Rotate) may be read in another frame than its text layer
_TURNS = (
    lambda x, y: (x, y),
    lambda x, y: (1 - x, 1 - y),
    lambda x, y: (1 - y, x),
    lambda x, y: (y, 1 - x),
)


def _placed_matches(layer: list, ocr: list) -> int:
    """How many layer words have a word of OCR's that says the same, in the same place on the page (each OCR
    word used once): within its line's height and 5% of the page's width. The best of the four turns."""
    pool: dict[str, list[int]] = {}
    for i, (t, *_rest) in enumerate(ocr):
        pool.setdefault(t, []).append(i)
    best = 0
    for turn in _TURNS:
        used: set[int] = set()
        for t, lx, ly, _lh in layer:
            x, y = turn(lx, ly)
            pick, dist = None, 9.0
            for i in pool.get(t, ()):
                if i in used:
                    continue
                _, ox, oy, oh = ocr[i]
                dx, dy = abs(ox - x), abs(oy - y)
                if dx <= 0.05 and dy <= max(0.006, 0.6 * oh) and dx + dy < dist:
                    pick, dist = i, dx + dy
            if pick is not None:
                used.add(pick)
        best = max(best, len(used))
        if best >= len(layer):
            break
    return best


def _share(hit: int, n: int) -> float:
    """hit of n, as a share; one word short counts as all of them on a page of few words (a single misread)."""
    if n == 0:
        return 1.0
    return 1.0 if n - hit <= 1 and n < 1 / (1 - LAYER_MATCH_MIN) else hit / n


def ocr_confidence(ocr: dict) -> float:
    """OCR's confidence in a page: its lines' confidences weighted by their letters."""
    num = den = 0.0
    for ln in ocr.get("lines", []):
        n = len(letters(ln.get("text", "")))
        num += n * float(ln.get("confidence", 0) or 0)
        den += n
    return num / den if den else 0.0


def _word_boxes(page: dict) -> list[tuple[dict, dict, tuple[float, float, float, float]]]:
    """A page reading's words, each with its line and its box (x0, y0, x1, y1) as shares of the page; a line
    without word boxes is one word, with the line's box. Empty when the reading has no page size."""
    w, h = float(page.get("width") or 0), float(page.get("height") or 0)
    if w <= 0 or h <= 0:
        return []
    out = []
    for ln in page.get("lines", []):
        for wd in ln.get("words") or [{"text": ln.get("text", ""), "box": ln.get("box") or [0, 0, 0, 0]}]:
            x0, y0, bw, bh = (float(v) for v in (wd.get("box") or [0, 0, 0, 0]))
            out.append((ln, wd, (x0 / w, y0 / h, (x0 + bw) / w, (y0 + bh) / h)))
    return out


def _off_figures(ocr: dict, excuse) -> tuple[dict, int]:
    """OCR's reading of a page without the words `excuse` (a test of a word's box, as shares of the page) says
    are pixels of a picture, and how many words were left out."""
    if excuse is None:
        return ocr, 0
    kept: dict[int, list] = {}
    dropped = 0
    for ln, wd, box in _word_boxes(ocr):
        if excuse(box):
            dropped += len(words(wd.get("text", ""), cjk_pairs=True))
        else:
            kept.setdefault(id(ln), []).append(wd)
    if not dropped:
        return ocr, 0
    lines = []
    for ln in ocr.get("lines", []):
        if id(ln) in kept:
            ws = kept[id(ln)]
            lines.append({**ln, "text": " ".join(wd.get("text", "") for wd in ws), "words": ws})
    return {**ocr, "lines": lines}, dropped


def missing_words(layer: dict, ocr: dict, excuse=None) -> list[tuple[float, float, float, float]]:
    """Where OCR read the words the layer lacks: the boxes (as shares of the page) of OCR's words that no word
    of the layer with the same letters matches in the same place (as `_placed_matches` places them: the best
    of the four turns), leaving out the words `excuse` leaves out. When either reading has no places, the
    words beyond what the layer has of each (as multisets, like `layer_check`'s recall), in reading order."""
    lacking = _unmatched(layer, ocr)
    return lacking if excuse is None else [b for b in lacking if not excuse(b)]


def _lacking_only(layer: dict, ocr: dict, excuse):
    """`excuse` narrowed to the words the layer lacks (`missing_words`): a word the layer has where OCR read it
    is compared like any other, whatever lies under it (light lettering the layer reads over a photograph)."""
    if excuse is None:
        return None
    lacking = set(_unmatched(layer, ocr))
    return lambda box: box in lacking and excuse(box)


def _unmatched(layer: dict, ocr: dict) -> list[tuple[float, float, float, float]]:
    """`missing_words` with nothing excused."""
    toks = [(t, box) for _ln, wd, box in _word_boxes(ocr) for t in words(wd.get("text", ""), cjk_pairs=True)]
    lw = _placed_words(layer)
    if not lw or not toks:
        lt = "\n".join(ln.get("text", "") for ln in layer.get("lines", []))
        bag = Counter(t for t, *_ in lw) or Counter(words(lt, cjk_pairs=True))
        out = []
        for t, box in toks:
            if bag[t] > 0:
                bag[t] -= 1
            else:
                out.append(box)
        return out
    best: list[tuple[float, float, float, float]] | None = None
    for turn in _TURNS:
        pool: dict[str, list[tuple[float, float]]] = {}
        for t, lx, ly, _lh in lw:
            pool.setdefault(t, []).append(turn(lx, ly))
        unmatched = []
        for t, box in toks:
            x, y, oh = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, box[3] - box[1]
            spots = pool.get(t, [])
            near = [
                i for i, (px, py) in enumerate(spots) if abs(px - x) <= 0.05 and abs(py - y) <= max(0.006, 0.6 * oh)
            ]
            if near:
                spots.pop(min(near, key=lambda i: abs(spots[i][0] - x) + abs(spots[i][1] - y)))
            else:
                unmatched.append(box)
        if best is None or len(unmatched) < len(best):
            best = unmatched
    return best or []


# OCR's word in the place of a word of lettering the layer has (`layer_check`'s `unread`), not the same word
# but this close to it (`similarity`), is a misreading of it: "lantem" for "lantern" in white over a photograph.
MISREAD_MIN = 0.6
# Lettering over a picture that OCR misreads or reads nowhere is left out of the comparison only while it is a
# minority: this share of the page's layer words at most, and a third of the lettering (the layer's words over
# figures) at most. Lettering OCR can't read is a local thing (a title over a photograph); a page whose words
# are mostly left out is a layer problem, and is compared whole.
MISREAD_MAX_SHARE = 0.15
MISREAD_MAX_LETTERING = 1 / 3
# Misreadings are not left out when one letter substitution ("c" in the layer where OCR reads "e") explains
# more than this share of them, and there are this many or more: that is a font's broken encoding, not OCR
# misreading lettering over a picture (whose misreadings differ word by word).
SUBSTITUTION_SHARE = 0.5
SUBSTITUTION_MIN_PAIRS = 4


def _misread(layer: dict, ocr: dict, unread: set[int]) -> tuple[set[int], set[int], list[tuple[str, str]]]:
    """OCR's misreadings of the layer's words at `unread`: (the layer words' indices, the indices of OCR's words
    as `_word_boxes` lists them, the pairs' texts (layer word, OCR's word)). An OCR word is one when it stands
    in the layer word's place (its centre within the word's width, or 2% of the page, across and 60% of its
    height up or down), is not that word, and is MISREAD_MIN like it; a layer word OCR read as itself there has
    none. Places are compared unturned: on a turned page nothing pairs."""
    w, h = float(layer.get("width") or 0), float(layer.get("height") or 0)
    boxes = _word_boxes(ocr)
    if w <= 0 or h <= 0 or not boxes:
        return set(), set(), []
    centres = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for _ln, _wd, b in boxes]
    lay, used, pairs = set(), set(), []
    for i, wd in enumerate(_layer_words(layer)):
        text = wd.get("text", "")
        if i not in unread or not letters(text):
            continue
        x0, y0, bw, bh = (float(v) for v in (wd.get("box") or [0, 0, 0, 0]))
        cx, cy, dx, dy = (x0 + bw / 2) / w, (y0 + bh / 2) / h, max(0.02, bw / w / 2), 0.6 * bh / h
        near = [j for j, (ox, oy) in enumerate(centres) if j not in used and abs(ox - cx) <= dx and abs(oy - cy) <= dy]
        if any(letters(boxes[j][1].get("text", "")) == letters(text) for j in near):
            continue
        best = max(near, key=lambda j: similarity(text, boxes[j][1].get("text", "")), default=None)
        if best is not None and similarity(text, boxes[best][1].get("text", "")) >= MISREAD_MIN:
            lay.add(i)
            used.add(best)
            pairs.append((text, boxes[best][1].get("text", "")))
    return lay, used, pairs


def _drop_words(ocr: dict, drop: set[int]) -> dict:
    """A reading without its words at `drop` (indices as `_word_boxes` lists them: lines then words, a line
    without word boxes being one word)."""
    lines, k = [], 0
    for ln in ocr.get("lines", []):
        ws = ln.get("words")
        if not ws:
            if k not in drop:
                lines.append(ln)
            k += 1
            continue
        kept = [wd for j, wd in enumerate(ws, k) if j not in drop]
        k += len(ws)
        if len(kept) == len(ws):
            lines.append(ln)
        elif kept:
            lines.append({**ln, "text": " ".join(wd.get("text", "") for wd in kept), "words": kept})
    return {**ocr, "lines": lines}


def substitution(pairs: list[tuple[str, str]]) -> str | None:
    """The one letter substitution that explains most misread pairs (layer word, OCR's word), as `"c" for "e"` (the
    layer's letters for OCR's), when it explains more than SUBSTITUTION_SHARE of them and there are
    SUBSTITUTION_MIN_PAIRS or more; None otherwise."""
    if len(pairs) < SUBSTITUTION_MIN_PAIRS:
        return None
    seen: Counter = Counter()
    for a, b in pairs:
        a, b = letters(a), letters(b)
        ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        seen.update({(a[i1:i2], b[j1:j2]) for op, i1, i2, j1, j2 in ops if op != "equal"})
    if not seen:
        return None
    (mine, theirs), n = seen.most_common(1)[0]
    if n <= SUBSTITUTION_SHARE * len(pairs):
        return None
    return f'"{mine}" for "{theirs}"'


def _without_unread(layer: dict, every: Counter, unread: set[int], misread: set[int]) -> tuple[dict, int]:
    """The layer without those of its words at `unread` (their indices, lines then words, a line without word
    boxes being one word) that OCR misread (`misread`) or read nowhere on the page (`every`: OCR's words, the
    layer's other words taking theirs first), and how many words were left out."""
    rest = every - Counter(
        t
        for i, wd in enumerate(_layer_words(layer))
        if i not in unread
        for t in words(wd.get("text", ""), cjk_pairs=True)
    )
    lines, dropped, i = [], 0, 0
    for ln in layer.get("lines", []):
        kept = []
        for wd in ln.get("words") or [None]:
            toks = words((wd or ln).get("text", ""), cjk_pairs=True)
            if i in misread or (i in unread and any(rest[t] <= 0 for t in toks)):
                dropped += len(toks)
            else:
                if i in unread:
                    rest.subtract(toks)
                kept.append(wd)
            i += 1
        if len(kept) == len(ln.get("words") or [None]):
            lines.append(ln)
        elif kept:
            lines.append({**ln, "text": " ".join(wd.get("text", "") for wd in kept), "words": kept})
    return {**layer, "lines": lines}, dropped


# Letter-spaced type (a cover's "T H E  C O P P E R  S H O R E", tracked capitals in a byline) is stored in some
# text layers as one word per letter or letter pair, so the layer's words are single letters that OCR, which
# reads the page's words, never has: a correct cover read 54% precision. Such a run is put back into words by
# the spacing the layer itself gives: within a word the letters stand SPACED_LETTER_GAP times closer than the
# gaps between words. A run is SPACED_RUN_MIN or more short pieces (SPACED_PIECE_MAX letters or fewer, at least
# half of them single letters) in one line, left to right, whose typical gap is under SPACED_GAP_MAX of the
# line's height: tracked letters stand about 0.08 of it apart, a word space in running text 0.13-0.27, so a
# list of single letters set with ordinary spaces ("A B C D") is left as it is.
SPACED_RUN_MIN = 4
SPACED_PIECE_MAX = 3
SPACED_LETTER_GAP = 2.0
SPACED_GAP_MAX = 0.1


def _gaps(piece: list[dict]) -> list[float]:
    """The gaps between neighbouring pieces of a line, left to right, in the layer's units."""
    return [float(b["box"][0]) - (float(a["box"][0]) + float(a["box"][2])) for a, b in itertools.pairwise(piece)]


def _spaced_runs(ws: list[dict]) -> list[tuple[int, int]]:
    """The (start, end) index ranges of a line's words that are letter-spaced type (see SPACED_RUN_MIN)."""
    runs, i = [], 0
    while i < len(ws):
        j = i
        while j < len(ws) and len(letters(ws[j].get("text", ""))) <= SPACED_PIECE_MAX and ws[j].get("box"):
            j += 1
        piece = ws[i:j]
        singles = sum(len(letters(wd.get("text", ""))) == 1 for wd in piece)
        xs = [float(wd["box"][0]) for wd in piece]
        if len(piece) >= SPACED_RUN_MIN and 2 * singles >= len(piece) and xs == sorted(xs):
            gaps = sorted(_gaps(piece))
            height = max(float(wd["box"][3]) for wd in piece)
            if height > 0 and gaps[len(gaps) // 2] < SPACED_GAP_MAX * height:
                runs.append((i, j))
        i = max(j, i + 1)
    return runs


def _join_run(piece: list[dict]) -> list[dict]:
    """A run of letter-spaced pieces as its words: a gap SPACED_LETTER_GAP times the run's typical (median)
    gap between letters, or wider, starts a new word."""
    gaps = _gaps(piece)
    typical = max(sorted(gaps)[len(gaps) // 2], 0.0)
    height = max(float(wd["box"][3]) for wd in piece)
    cut = max(SPACED_LETTER_GAP * typical, typical + 0.1 * height)
    groups, cur = [], [piece[0]]
    for g, wd in zip(gaps, piece[1:], strict=True):
        if g >= cut:
            groups.append(cur)
            cur = []
        cur.append(wd)
    groups.append(cur)
    out = []
    for grp in groups:
        x0 = min(float(wd["box"][0]) for wd in grp)
        y0 = min(float(wd["box"][1]) for wd in grp)
        x1 = max(float(wd["box"][0]) + float(wd["box"][2]) for wd in grp)
        y1 = max(float(wd["box"][1]) + float(wd["box"][3]) for wd in grp)
        out.append({**grp[0], "text": "".join(wd.get("text", "") for wd in grp), "box": [x0, y0, x1 - x0, y1 - y0]})
    return out


def join_spaced_letters(layer: dict) -> tuple[dict, int]:
    """The layer with its letter-spaced runs (`_spaced_runs`) put back into words (`_join_run`), and how many
    pieces were joined. Only the comparison with OCR reads it; the layer in the PDF is not changed."""
    lines, joined = [], 0
    for ln in layer.get("lines", []):
        ws = ln.get("words") or []
        runs = _spaced_runs(ws)
        if not runs:
            lines.append(ln)
            continue
        new: list[dict] = []
        k = 0
        for i, j in runs:
            new.extend(ws[k:i])
            grouped = _join_run(ws[i:j])
            joined += (j - i) - len(grouped)
            new.extend(grouped)
            k = j
        new.extend(ws[k:])
        lines.append({**ln, "text": " ".join(wd.get("text", "") for wd in new), "words": new})
    return ({**layer, "lines": lines} if joined else layer), joined


def _layer_words(page: dict) -> list[dict]:
    """A page reading's words, lines then words; a line without word boxes is one word."""
    return [wd for ln in page.get("lines", []) for wd in (ln.get("words") or [ln])]


def _text(page: dict) -> str:
    return "\n".join(ln.get("text", "") for ln in page.get("lines", []))


def _every(ocr: dict) -> list[tuple[str, float, float, float]]:
    """OCR's words, placed (`_placed_words`), or unplaced when the reading has no page size."""
    return _placed_words(ocr) or [(t, 0.0, 0.0, 0.0) for t in words(_text(ocr), cjk_pairs=True)]


def _compare(layer: dict, ocr: dict, every: list, excuse) -> dict:
    """`layer_check` of a layer against OCR's reading, nothing of the layer left out; `every`: OCR's words that
    precision looks for the layer's words among."""
    ocr, dropped = _off_figures(ocr, _lacking_only(layer, ocr, excuse))
    lt, ot = _text(layer), _text(ocr)
    lw, ow = _placed_words(layer), _placed_words(ocr)
    placeable = bool(lw and ow)  # both readings say where their words are
    lw = lw or [(t, 0.0, 0.0, 0.0) for t in words(lt, cjk_pairs=True)]
    ow = ow or [(t, 0.0, 0.0, 0.0) for t in words(ot, cjk_pairs=True)]
    layer_bag = Counter(t for t, *_ in lw)
    precision = _share(sum((layer_bag & Counter(t for t, *_ in every)).values()), len(lw))
    recall = _share(sum((layer_bag & Counter(t for t, *_ in ow)).values()), len(ow))
    in_order = similarity(lt, ot)
    res: dict = {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "in_order": round(in_order, 4),
        "ocr_confidence": round(ocr_confidence(ocr), 4),
    }
    if excuse is not None:
        res["figure_words"] = dropped
    content = precision >= LAYER_MATCH_MIN and recall >= LAYER_MATCH_MIN
    if content and in_order < LAYER_ORDER_MIN and placeable:
        hit = _placed_matches(lw, ow)
        res["placed"] = round(min(_share(hit, len(lw)), _share(hit, len(ow))), 4)
    res["agrees"] = content and (in_order >= LAYER_ORDER_MIN or res.get("placed", 0) >= LAYER_MATCH_MIN)
    return res


def layer_check(layer: dict, ocr: dict, excuse=None, unread: set[int] | None = None) -> dict | None:
    """How one page's text layer agrees with OCR of the page: None when OCR read too little to compare.
    `precision`: the share of the layer's words that OCR read on the page; `recall`: the share of OCR's words
    that the layer has (both as multisets, in any order); `in_order`: the letters' in-order similarity;
    `placed`: the smaller of the two shares counting only words in the same place on the page. The layer
    `agrees` when precision and recall are both LAYER_MATCH_MIN or more, and it reads in OCR's order or has
    its words in OCR's places. So missing lines, extra or doubled lines, lines from another text, and lines
    moved elsewhere on the page all fail; two columns read across instead of down each column pass.
    `excuse`: a test of an OCR word's box (x0, y0, x1, y1, as shares of the page) that says the word is pixels
    of a picture, which no text layer can have (`pdf_source.figure_test`). Those of them the layer lacks
    (`missing_words`) are left out of recall, order and places (`figure_words` counts them, when `excuse` is
    given); a word the layer has in that place is compared like any other. Precision still looks for the
    layer's words among all of OCR's.
    `unread`: the indices (as `_layer_words` lists them) of the layer's words that the page shows as lettering
    over a figure (`pdf_source.text_layer_checks`): white or light lettering over a busy photograph, which OCR
    may not read at all, or misread. Those of them OCR read nowhere on the page, or misread in their place
    (`_misread`: a word of OCR's like it, not it), are left out of the comparison with those misreadings
    (`unread_words`, `misread_words` count them): OCR is no evidence against what the page itself draws there.
    Only while they are few (MISREAD_MAX_SHARE of the page's layer words, MISREAD_MAX_LETTERING of the
    lettering), and not when one letter substitution explains most misreadings (`substitution`: a broken font
    encoding); otherwise the page is compared whole. When it then disagrees, but nine in ten of the layer's
    other words are printed and they are at least half of its words, `lettering_held` counts the lettering
    left out: too much to pass the page for, too little evidence to call the layer wrong (the page stops for
    review). `precision` is always the whole layer's, before anything is left out. A layer that lacks such lettering is
    caught only as far as OCR reads it: when OCR reads (almost) none of it, nothing shows the layer lacks it."""
    if len(letters(_text(ocr))) < COMPARE_MIN_LETTERS:
        return None
    whole = _compare(layer, ocr, _every(ocr), excuse)
    if not unread or whole["agrees"]:
        return whole
    misread, misreadings, pairs = _misread(layer, ocr, unread)
    if misreadings:
        ocr = _drop_words(ocr, misreadings)
    every = _every(ocr)
    trimmed, left_out = _without_unread(layer, Counter(t for t, *_ in every), unread, misread)
    if not left_out:
        return whole
    swap = substitution(pairs)
    if swap:
        return {**whole, "substitution": swap, "misread_words": len(misreadings)}
    excused = _compare(trimmed, ocr, every, excuse)
    toks = [len(words(wd.get("text", ""), cjk_pairs=True)) for wd in _layer_words(layer)]
    lettering = sum(n for i, n in enumerate(toks) if i in unread)
    few = left_out <= MISREAD_MAX_SHARE * sum(toks) and left_out <= MISREAD_MAX_LETTERING * lettering
    if few and excused["agrees"]:
        res = {**excused, "precision": whole["precision"], "unread_words": left_out}
        if misreadings:
            res["misread_words"] = len(misreadings)
        return res
    if excused["precision"] >= LAYER_MATCH_MIN and 2 * left_out <= sum(toks):
        return {**whole, "lettering_held": left_out}
    return whole


def layer_fault(c: dict) -> str:
    """What is wrong with a page's layer (a `layer_check` that doesn't agree), in a few words."""
    if c.get("lettering_held"):
        return (
            f"OCR misread or didn't find {c['lettering_held']} of its words of lettering over a picture, too many "
            "to leave out (or the page disagrees without them too); nine in ten or more of its other words are printed"
        )
    fault = _fault(c)
    if c.get("substitution"):
        fault += f" (it has {c['substitution']} in word after word: a font's broken encoding)"
    return fault


def _fault(c: dict) -> str:
    if c["recall"] < LAYER_MATCH_MIN and c["precision"] < LAYER_MATCH_MIN:
        return f"{c['recall']:.0%} of the printed words are in it, and {c['precision']:.0%} of its words are printed"
    if c["recall"] < LAYER_MATCH_MIN:
        return f"only {c['recall']:.0%} of the printed words are in it"
    if c["precision"] < LAYER_MATCH_MIN:
        return f"only {c['precision']:.0%} of its words are printed on the page (extra or doubled lines)"
    return "its lines are not where the page prints them"


def search_words(text: str) -> list[str]:
    """Words to search a page for: letters of any script, seven or more in a row; Chinese and Japanese,
    written without spaces, give their first four characters in a row. Right-to-left words are left out
    (PDFKit's search of them depends on how the PDF stores their order; such text is checked elsewhere)."""
    out = []
    for seq in re.findall(r"[^\W\d_]+", text):
        if unicodedata.bidirectional(seq[0]) in ("R", "AL"):
            continue
        for cjk, g in itertools.groupby(seq, is_cjk):
            w = "".join(g)
            if cjk and len(w) >= 4:
                out.append(w[:4])
            elif not cjk and len(w) >= 7:
                out.append(w)
    return out


def content_overlap(a: str, b: str) -> float:
    """Order-independent content agreement: overlap of letter multisets (1.0 = same letters)."""
    from collections import Counter

    ca, cb = Counter(letters(a)), Counter(letters(b))
    na, nb = sum(ca.values()), sum(cb.values())
    if not na and not nb:
        return 1.0
    return sum((ca & cb).values()) / max(na, nb)


def ocr_page_text(ocr: dict | None) -> str:
    if not ocr:
        return ""
    return "\n".join(ln.get("text", "") for ln in ocr.get("lines", []) if not ln.get("exclude_from_text_layer"))


def pdftotext_pages(pdf: Path, timeout: float = 600) -> list[str]:
    out = run(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], timeout=timeout).stdout
    pages = out.split("\f")
    if pages and pages[-1].strip() == "":
        pages = pages[:-1]
    return pages


def pypdf_pages(pdf: Path) -> list[str]:
    import pypdf

    r = pypdf.PdfReader(str(pdf))
    return [(p.extract_text() or "") for p in r.pages]


def bbox_words(pdf: Path, page: int, timeout: float = 120) -> list[tuple[str, float, float, float, float]]:
    out = run(["pdftotext", "-bbox", "-f", str(page), "-l", str(page), str(pdf), "-"], timeout=timeout).stdout
    words = []
    for m in re.finditer(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>', out):
        words.append(
            (html.unescape(m.group(5)), float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)))
        )
    return words


def render_page(pdf: Path, page: int, dpi: float, out_prefix: Path) -> Path:
    run(
        [
            "pdftoppm",
            "-r",
            f"{dpi:.2f}",
            "-f",
            str(page),
            "-l",
            str(page),
            "-gray",
            "-png",
            "-singlefile",
            str(pdf),
            str(out_prefix),
        ],
        timeout=300,
    )
    return out_prefix.with_suffix(".png")


def _iou(a, b) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = ix * iy
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union if union > 0 else 0.0


def extractor_only(name: str, low: list, expected: list[str], extractors: dict[str, list[str]]) -> list:
    """The pages of `low` (1-based page first) where `name` is short of letters that every other extractor
    (at least two) finds in full: that extractor's reading (pdftotext on a facsimile printed sideways), not
    text missing from the layer."""
    others = [o for o in extractors if o != name]
    if len(others) < 2:
        return []
    return [
        x
        for x in low
        if all(
            content_overlap(expected[x[0] - 1], extractors[o][x[0] - 1] if x[0] - 1 < len(extractors[o]) else "")
            >= 0.99
            for o in others
        )
    ]


def misplaced_pages(expected: list[str], got: list[str]) -> list[int]:
    """1-based pages whose extracted text matches a neighbour's OCR better than its own. A page that holds
    every letter of its own OCR is in place, only read in another order (a facsimile retyped next door)."""
    misplaced = []
    for i in range(len(expected)):
        if len(letters(expected[i])) < 60 or i >= len(got):
            continue
        if content_overlap(expected[i], got[i]) >= 0.99:
            continue
        own = similarity(expected[i], got[i])
        for j in (i - 1, i + 1):
            if (
                0 <= j < len(expected)
                and len(letters(expected[j])) >= 60
                and similarity(expected[j], got[i]) > own + 0.05
            ):
                misplaced.append(i + 1)
    return misplaced


def verify_pdf(  # noqa: C901
    pdf: Path,
    pages: list[dict],
    title: str,
    author: str,
    *,
    sample: int = 6,
    min_similarity: float = 0.97,
    full_visual: bool = False,
    seed: int = 1,
) -> dict:
    """pages: the same list given to build_searchable_pdf ({"image","ocr","dpi"}).
    Returns {"ok": bool, "checks": {...}, "problems": [...]}."""
    problems: list[str] = []
    checks: dict = {}
    rng = random.Random(seed)
    # Structure
    q = run(["qpdf", "--check", str(pdf)], timeout=600, check=False)
    checks["qpdf_check"] = q.returncode == 0
    if q.returncode != 0:
        problems.append(f"qpdf --check failed: {q.stdout[-300:]}")
    info = run(["pdfinfo", str(pdf)], timeout=120).stdout
    n_pages = int(re.search(r"^Pages:\s+(\d+)", info, re.M).group(1))  # type: ignore[union-attr]  # (pdfinfo always prints it)
    checks["page_count"] = {"pdf": n_pages, "expected": len(pages)}
    if n_pages != len(pages):
        problems.append(f"PDF has {n_pages} pages, expected {len(pages)}")
    title_line = re.search(r"^Title:\s+(.*)$", info, re.M)
    author_line = re.search(r"^Author:\s+(.*)$", info, re.M)
    checks["metadata"] = {
        "title": title_line.group(1).strip() if title_line else "",
        "author": author_line.group(1).strip() if author_line else "",
    }
    if title and (not title_line or title_line.group(1).strip() != title):
        problems.append("title metadata missing or wrong")
    if author and (not author_line or author_line.group(1).strip() != author):
        problems.append("author metadata missing or wrong")
    if re.search(r"^Encrypted:\s+yes", info, re.M):
        problems.append("PDF is encrypted")
    # Text, three extractors
    expected = [ocr_page_text(p.get("ocr")) for p in pages]
    extractors = {"pdftotext": pdftotext_pages(pdf), "pypdf": pypdf_pages(pdf)}
    try:
        kit = native.pdfcheck(pdf)
        extractors["pdfkit"] = kit["page_text"]
    except Exception as e:
        problems.append(f"PDFKit could not open the PDF: {e}")
        kit = None
    per_page = []
    lows: dict[str, list] = {}
    for name, got in extractors.items():
        low = []
        reordered = []
        sims = []
        for i, exp in enumerate(expected):
            g = got[i] if i < len(got) else ""
            s = similarity(exp, g)
            sims.append(s)
            if letters(exp) and s < min_similarity:
                # Extractors legitimately read table cells and columns (a contents page)
                # in different orders. Same letters = only the order differs: reported,
                # not failed. Different letters = text lost or added: failed.
                c = content_overlap(exp, g)
                if c >= 0.99 or (i == 0 and c >= 0.85):
                    # (the cover: display type over a picture, read in a different order or split)
                    reordered.append((i + 1, round(s, 3), round(c, 4)))
                else:
                    low.append((i + 1, round(s, 3), round(c, 4)))
        checks[f"text_{name}"] = {
            "min": round(min(sims), 4) if sims else None,
            "mean": round(float(np.mean(sims)), 4) if sims else None,
            "pages_below": low[:20],
            "n_below": len(low),
            "pages_order_only": reordered[:20],
        }
        per_page.append(sims)
        lows[name] = low
    # One extractor short of letters that the other two find in full: that extractor's reading (pdftotext
    # on a facsimile printed sideways), not text missing from the layer. Reported, not failed.
    for name, low in lows.items():
        alone = extractor_only(name, low, expected, extractors)
        checks[f"text_{name}"]["pages_extractor_only"] = alone[:20]
        low = [x for x in low if x not in alone]
        if low:
            problems.append(f"{name}: {len(low)} page(s) whose extracted text differs from OCR (first: {low[:3]})")
    # Order: each page's text must match its own OCR better than its neighbours'
    misplaced = misplaced_pages(expected, extractors["pdftotext"])
    checks["page_order"] = {"misplaced": misplaced}
    if misplaced:
        problems.append(f"pages out of order or scrambled: {misplaced[:10]}")
    # Search (PDFKit) on sampled words
    text_pages = [i for i, e in enumerate(expected) if len(letters(e)) > 30]
    sample_pages = sorted(
        set(
            ([text_pages[0], text_pages[-1]] if text_pages else [])
            + rng.sample(text_pages, min(sample, len(text_pages)))
        )
    )
    queries = []
    for i in sample_pages:
        words = search_words(expected[i])
        if words:
            queries.append((rng.choice(words), i + 1))
    if kit is not None and queries:
        res = native.pdfcheck(pdf, [q for q, _ in queries])
        found = {f["query"]: f["pages"] for f in res["finds"]}
        miss = [(q, p) for q, p in queries if p not in found.get(q, [])]
        checks["search_pdfkit"] = {"queries": len(queries), "missed": miss}
        if miss:
            problems.append(f"PDFKit search did not find {len(miss)} sampled word(s) on their page: {miss[:3]}")
    # Word positions (pdftotext -bbox vs OCR word boxes)
    pos_checked, pos_bad = 0, []
    for i in [x for x in sample_pages if x != 0][:4]:  # (the cover: display type over a picture)
        p = pages[i]
        ocr = p.get("ocr")
        if not ocr:
            continue
        img_w, img_h = float(ocr["width"]), float(ocr["height"])
        dpi = float(p.get("dpi") or 144)
        with Image.open(p["image"]) as im:
            pw, ph = im.width * 72 / dpi, im.height * 72 / dpi
        sx, sy = pw / img_w, ph / img_h
        bw = bbox_words(pdf, i + 1)
        ocr_words = [(w["text"], w["box"]) for ln in ocr["lines"] for w in (ln.get("words") or [])]
        for text, box in rng.sample(ocr_words, min(8, len(ocr_words))):
            if len(text) < 4:
                continue
            ob = (box[0] * sx, box[1] * sy, (box[0] + box[2]) * sx, (box[1] + box[3]) * sy)
            cands = [w for w in bw if w[0] == text]
            pos_checked += 1
            if not cands or max(_iou(ob, w[1:]) for w in cands) < 0.3:
                pos_bad.append((i + 1, text))
    checks["word_positions"] = {"checked": pos_checked, "misplaced": pos_bad}
    if pos_checked and len(pos_bad) > max(1, pos_checked // 10):
        problems.append(f"{len(pos_bad)}/{pos_checked} sampled words are not where the page shows them")
    # Visual fidelity: rendered page vs source image
    vis_pages = range(len(pages)) if full_visual else sample_pages
    vis, vis_band = [], []
    with tempfile.TemporaryDirectory() as td:
        for i in vis_pages:
            p = pages[i]
            dpi = float(p.get("dpi") or 144)
            r = render_page(pdf, i + 1, dpi, Path(td) / f"r{i}")
            with Image.open(r) as a_im, Image.open(p["image"]) as b_im:
                # Compare at 1/4 scale after a light blur: JPEG block noise and the renderer's smoothing
                # of a black-and-white page's letter edges (a few percent of pixels) average out; a missing,
                # shifted or altered page does not.
                size = (max(1, a_im.width // 4), max(1, a_im.height // 4))
                soft = ImageFilter.GaussianBlur(1.5)
                a = np.asarray(a_im.convert("L").filter(soft).resize(size, Image.Resampling.BOX), dtype=np.float32)
                b = np.asarray(b_im.convert("L").filter(soft).resize(size, Image.Resampling.BOX), dtype=np.float32)
            diff = np.abs(a - b)
            d = float(diff.mean())
            # the worst band of rows (1/40 of the page): a line missing or added changes one band a lot and
            # the page's mean only a little (one line gone: mean 3.4, band 31; normal pages <= 6)
            n = max(1, diff.shape[0] // 40)
            band = max(float(diff[k : k + n].mean()) for k in range(0, max(1, diff.shape[0] - n + 1), n))
            vis.append((i + 1, round(d, 2)))
            vis_band.append((i + 1, round(band, 1)))
    checks["visual"] = {
        "pages": len(vis),
        "max_mean_abs_diff_quarter_scale": max((d for _, d in vis), default=0),
        "max_band_diff": max((d for _, d in vis_band), default=0),
        "detail": vis[:12],
    }
    bad_vis = [v for v in vis if v[1] > 4.0]
    if bad_vis:
        problems.append(f"rendered pages differ from the source images: {bad_vis[:3]}")
    bad_band = [v for v in vis_band if v[1] > 10.0]
    if bad_band:
        problems.append(
            f"part of a rendered page differs from its source image (a line missing or moved?): {bad_band[:3]}"
        )
    # Fonts
    fonts = run(["pdffonts", str(pdf)], timeout=120).stdout
    checks["fonts_embedded"] = "GlyphLessFont" in fonts or "yes" in fonts
    return {"ok": not problems, "checks": checks, "problems": problems}
