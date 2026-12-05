"""Multi-pass OCR voting for hard scans (Jonathan, 2026-12-05; opt-in per book: `options.ocr_passes`).

An old scanned book printed in thin type is misread the same few ways ("oi" for "of", "inith" for "fifth",
"197%" for 1976, a footnote's "26" as "<6"), and which word goes wrong changes with the picture OCR is given.
So each page is read several more times from slightly different versions of the same page image (enlarged,
strokes thickened, softened) and every word keeps the reading most passes agree on.

All versions keep the page's geometry (only enlarged by a known factor), so the passes are aligned by their
word boxes: words of different passes that cover the same ink are one *slot*, and each pass votes for what it
read there (or for nothing). A reading the spell checker knows counts a little more than a garbled one: the
image tie-breaker that needs no extra OCR. The first pass (the pipeline's usual reading) is kept wherever the
vote is not clear, and no word of it is ever removed for want of votes: voting replaces readings and adds the
words most passes see and the first pass missed (a list number, a footnote mark), never deletes.
"""

from __future__ import annotations

import re
from pathlib import Path

# name -> (scale, filter): the extra passes. Chosen on a bitonal 200-dpi scan whose thin strokes break up:
# enlarging, thickening and softening each repair different words.
VARIANTS: dict[str, tuple[float, str]] = {
    "x2": (2.0, ""),
    "x2_thick": (2.0, "min3"),
    "x15_thick": (1.5, "min3"),
    "blur": (1.0, "blur0.8"),
    "x2_blur": (2.0, "blur1.2"),
    "x15": (1.5, ""),
}
DEFAULT_PASSES = len(VARIANTS)
KNOWN_BONUS = 1.5            # a spelled-correctly reading's vote weight against a garbled one's
MARGIN = 2.0                 # how far a reading must lead the base's own to replace it

_EDGE = "\"'“”‘’()[]{}.,;:!?*—–-"
_ODD = re.compile(r"[^\x20-\x7e“”‘’—–é]")      # characters this kind of book does not print
_INNER_ODD = re.compile(r"[<>|\\^~_#@{}%$&+=]")  # stray glyphs inside a word ("example<6", "bottom!%!")


def variant_names(n) -> list[str]:
    """The first n extra passes (n true / non-numeric: all of them)."""
    names = list(VARIANTS)
    if n is True or not isinstance(n, int):
        return names
    return names[:max(0, min(n, len(names)))]


def make_variant(img, name: str):
    """The page image for one pass (PIL image in, PIL image out)."""
    from PIL import Image, ImageFilter
    scale, filt = VARIANTS[name]
    im = img.convert("L")
    if scale != 1.0:
        im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    if filt.startswith("min"):
        im = im.filter(ImageFilter.MinFilter(int(filt[3:])))
    elif filt.startswith("blur"):
        im = im.filter(ImageFilter.GaussianBlur(float(filt[4:])))
    return im


def scaled(data: dict, scale: float) -> dict:
    """An OCR result read from an image `scale` times the page's size, in the page's own pixels."""
    def sb(b):
        return [v / scale for v in b] if b else b
    lines = []
    for ln in data.get("lines", []):
        lines.append({**ln, "box": sb(ln.get("box")),
                      "words": [{**w, "box": sb(w.get("box"))} for w in ln.get("words") or []]})
    return {**data, "lines": lines}


# ------------------------------------------------------------------ voting

def core_word(tok: str) -> str | None:
    """The word to spell-check in a token ('example26' -> 'example', '(fifth' -> 'fifth'); None for
    numbers and marks."""
    t = tok.strip(_EDGE)
    t = re.sub(r"(?<=[A-Za-z])\d{1,3}$", "", t)       # a footnote mark after a word
    t = t.strip(_EDGE)
    if not t or not re.search(r"[A-Za-z]", t):
        return None
    return t


def plausible(tok: str, unknown: set[str]) -> bool:
    """A reading that looks like printed text: no stray glyphs, and a word the spell checker knows."""
    if _ODD.search(tok):
        return False
    inner = tok.strip(_EDGE)
    if "%" in tok and not re.search(r"\d%[^%]*$", tok):
        return False                       # a per cent sign follows a number ("bell!%!" is a misread)
    if _INNER_ODD.search(inner.rstrip("%")):
        return False
    w = core_word(tok)
    if w is None:
        # digits and marks: fine unless letters and digits are mixed up ("197%" is fine, "1O76" is not)
        return not re.search(r"\d[A-Za-z]|[A-Za-z]\d", inner)
    if re.search(r"\d", w):
        return False
    return all(p not in unknown and p.lower() not in unknown for p in re.split(r"[-'’]", w) if p)


def _overlap(a, b) -> tuple[float, float]:
    """Overlap of two boxes across and down, each as a share of the smaller box."""
    ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if ox <= 0 or oy <= 0:
        return 0.0, 0.0
    return ox / max(1e-6, min(a[2], b[2])), oy / max(1e-6, min(a[3], b[3]))


def _same_ink(a, b) -> bool:
    fx, fy = _overlap(a, b)
    return fx >= 0.5 and fy >= 0.5


def _tokens(data: dict, p: int) -> list[dict]:
    out = []
    for li, ln in enumerate(data.get("lines", [])):
        for wi, w in enumerate(ln.get("words") or []):
            b = w.get("box")
            if w.get("text") and b and b[2] > 0 and b[3] > 0:
                out.append({"p": p, "line": li, "word": wi, "text": w["text"], "box": list(b)})
    return out


def slots(passes: list[dict]) -> list[list[dict]]:
    """Words of all passes grouped by the ink they cover (pass 0 is the base reading)."""
    toks = [t for p, d in enumerate(passes) for t in _tokens(d, p)]
    parent = list(range(len(toks)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    order = sorted(range(len(toks)), key=lambda i: toks[i]["box"][1])
    for a_i, i in enumerate(order):
        bi = toks[i]["box"]
        for j in order[a_i + 1:]:
            bj = toks[j]["box"]
            if bj[1] > bi[1] + bi[3]:
                break
            if toks[i]["p"] != toks[j]["p"] and _same_ink(bi, bj):
                parent[find(i)] = find(j)
    groups: dict[int, list[dict]] = {}
    for i, t in enumerate(toks):
        groups.setdefault(find(i), []).append(t)
    return list(groups.values())


def reading(slot: list[dict], p: int) -> str | None:
    ts = sorted((t for t in slot if t["p"] == p), key=lambda t: t["box"][0])
    return " ".join(t["text"] for t in ts) if ts else None


def _dashes(r: str) -> str:
    return re.sub(r"[-–—]+", "-", r)


def _all_plausible(r: str, unknown: set[str]) -> bool:
    return all(plausible(t, unknown) for t in r.split())


def choose(readings: list[str | None], unknown: set[str]) -> tuple[str | None, float, float]:
    """The winning reading of one slot, its score and the base reading's score. None (nothing there) is a
    reading too: a pass that saw no word in the slot votes for it."""
    score: dict = {}
    for r in readings:
        w = 1.0
        if r is not None and _all_plausible(r, unknown):
            w = KNOWN_BONUS
        score[r] = score.get(r, 0.0) + w
    base = readings[0]
    best = max(score, key=lambda r: (score[r], r == base))
    return best, score[best], score.get(base, 0.0)


def vote_page(passes: list[dict], unknown: set[str]) -> dict:
    """Vote passes[1:] into passes[0] (all in the page's own pixels); passes[0] is changed in place.
    Returns {"replaced": n, "added": n, "samples": [(old, new), ...]}."""
    base = passes[0]
    n = len(passes)
    stats = {"replaced": 0, "added": 0, "samples": []}
    if n < 3:
        return stats
    lines = base.get("lines", [])
    edits: dict[int, list] = {}            # base line -> [(word indexes, new words)]
    adds = []                              # (new words) to place
    for sl in slots(passes):
        rs = [reading(sl, p) for p in range(n)]
        best, sc, base_sc = choose(rs, unknown)
        if best is None or best == rs[0] or sc - base_sc < MARGIN:
            continue
        if rs[0] is not None and _all_plausible(rs[0], unknown) and not _all_plausible(best, unknown):
            continue                       # a word the spell checker knows is never voted into a garbled one
        if rs[0] is not None and len(best.split()) != len(rs[0].split()) and \
                abs(len(best.replace(" ", "")) - len(rs[0].replace(" ", ""))) > 1:
            continue                       # a slot chained across words another pass read out of line: the
            #                                same characters split differently ("1942(21") is all it may change
        if rs[0] is not None and _dashes(rs[0]) == _dashes(best):
            continue                       # "--" and "-" differ only in how a dash's halves joined up
        donor = next(p for p in range(1, n) if rs[p] == best)
        new = [{"text": t["text"], "box": [round(v, 3) for v in t["box"]]}
               for t in sorted((t for t in sl if t["p"] == donor), key=lambda t: t["box"][0])]
        if rs[0] is None:
            # a word most passes read and the base missed: only on a clear majority of all passes
            if sum(1 for r in rs if r == best) * 2 <= n:
                continue
            adds.append(new)
            continue
        mine = [t for t in sl if t["p"] == 0]
        if len({t["line"] for t in mine}) != 1:
            continue                       # one pass's word spans two of the base's lines: leave it
        li = mine[0]["line"]
        edits.setdefault(li, []).append(({t["word"] for t in mine}, new))
        stats["replaced"] += 1
        if len(stats["samples"]) < 40:
            stats["samples"].append((rs[0], best))
    for li, es in edits.items():
        ln = lines[li]
        words = ln.get("words") or []
        drop = set().union(*(e[0] for e in es))
        kept = [w for k, w in enumerate(words) if k not in drop]
        kept += [w for e in es for w in e[1]]
        _set_words(ln, kept)
    for new in adds:
        cy = sum(w["box"][1] + w["box"][3] / 2 for w in new) / len(new)
        hgt = max(w["box"][3] for w in new)
        x0 = min(w["box"][0] for w in new)
        x1 = max(w["box"][0] + w["box"][2] for w in new)
        host = None
        for ln in lines:
            b = ln.get("box")
            if not b or not ln.get("words"):
                continue
            oy = min(b[1] + b[3], cy + hgt / 2) - max(b[1], cy - hgt / 2)
            fy = oy / max(1e-6, min(b[3], hgt))
            gap = max(b[0] - x1, x0 - (b[0] + b[2]), 0)
            if fy >= 0.5 and gap <= 4 * max(b[3], hgt):
                host = ln
                break
        if host is not None:
            _set_words(host, (host.get("words") or []) + new)
        else:
            ln = {"text": "", "confidence": 0.5, "words": [], "voted": True}
            _set_words(ln, new)
            at = next((k for k, l2 in enumerate(lines) if l2.get("box") and l2["box"][1] + l2["box"][3] / 2 > cy),
                      len(lines))
            lines.insert(at, ln)
        stats["added"] += 1
        if len(stats["samples"]) < 40:
            stats["samples"].append((None, " ".join(w["text"] for w in new)))
    return stats


def _set_words(ln: dict, words: list[dict]) -> None:
    """A line's words (sorted along it), its text and box from them; a stale alternative reading goes."""
    words = sorted(words, key=lambda w: w["box"][0])
    ln["words"] = words
    ln["text"] = " ".join(w["text"] for w in words)
    x0 = min(w["box"][0] for w in words)
    y0 = min(w["box"][1] for w in words)
    x1 = max(w["box"][0] + w["box"][2] for w in words)
    y1 = max(w["box"][1] + w["box"][3] for w in words)
    old = ln.get("box")
    if old:
        nb = [min(old[0], x0), min(old[1], y0), 0, 0]
        nb[2] = max(old[0] + old[2], x1) - nb[0]
        nb[3] = max(old[1] + old[3], y1) - nb[1]
        if [round(v, 3) for v in nb] != [round(v, 3) for v in old]:
            ln["box"] = nb
            ln.pop("quad", None)
    else:
        ln["box"] = [x0, y0, x1 - x0, y1 - y0]
    ln.pop("alternatives", None)
    ln["voted"] = True


def vocabulary(passes_by_page: list[list[dict]]) -> list[str]:
    """Every word core read by any pass (for one spell-checker call per book)."""
    out = set()
    for passes in passes_by_page:
        for d in passes:
            for ln in d.get("lines", []):
                for w in ln.get("words") or []:
                    c = core_word(w.get("text", ""))
                    if c and not re.search(r"\d", c):
                        out.update(p for p in re.split(r"[-'’]", c) if p)
    return sorted(out)


def run_passes(images: list[Path], work: Path, names: list[str], ocr) -> list[list[tuple[float, dict]]]:
    """OCR every page in every extra pass. `ocr(paths) -> {path: data}` is the cached OCR; the pass images
    are made, read and deleted (the OCR cache is keyed by the image's content, so a rerun makes the same
    image and reads nothing). Returns per page [(scale, data), ...] in `names` order."""
    from PIL import Image
    out: list[list[tuple[float, dict]]] = [[] for _ in images]
    for name in names:
        d = work / name
        d.mkdir(parents=True, exist_ok=True)
        paths = []
        for k, img in enumerate(images):
            p = d / f"{k:04d}_{img.stem}.png"
            with Image.open(img) as im:
                make_variant(im, name).save(p)
            paths.append(p)
        try:
            res = ocr(paths)
            for k, p in enumerate(paths):
                out[k].append((VARIANTS[name][0], res[p]))
        finally:
            for p in paths:
                p.unlink(missing_ok=True)
    return out
