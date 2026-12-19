"""Searchable PDF assembly.

Each page = the captured/photographed page image, full bleed, plus an
invisible text layer (PDF text render mode 3) built from the OCR words. Text
uses a generated glyphless TrueType font through a Type0/Identity-H font with
a ToUnicode CMap, so any BMP character round-trips through copy/paste and
search, and spaces between words are real space characters (Quartz drops
space glyphs from invisible text, which made extractors merge words). Each word is stretched (Tz) to its OCR box so
selections highlight the visible word.

The same text-layer writer repairs an existing PDF: `overlay_text_layer` adds
invisible text to chosen pages of a *copy* and leaves page appearance and the
original file untouched.
"""

from __future__ import annotations

import contextlib
import io
import logging
import math
import re
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pikepdf
from PIL import Image

from .config import workspace_root
from .util import atomic_copy, atomic_write_bytes, word_chars, words as util_words
from .webaddress import (
    ADDR_IN as _ADDR_IN,
    EMAIL as _EMAIL,
    URL as _URL,  # noqa: F401
    URL_PIECE as _URL_PIECE,
    address_goes_on as _address_goes_on,
    bare_address,
    join_address,
    printed_url as _printed_url,
    real_tld as _real_tld,
    trim_address as _trim_address,
)

logger = logging.getLogger(__name__)

FONT_NAME = "GlyphLessFont"
_ASC, _DESC, _ADV = 800, -200, 500
# the font's head.created/modified (seconds since 1904-01-01): fixed, so the same book gives the same PDF bytes in
# any workspace (fontTools would stamp the current time): 2026-01-01 00:00 UTC, an arbitrary date
_FONT_TIMESTAMP = 3850070400


def glyphless_font_bytes() -> bytes:
    """A two-glyph TrueType font whose glyphs are empty, 500 units wide."""
    cache = workspace_root() / "cache" / "glyphless.ttf"
    if cache.exists():
        return cache.read_bytes()
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "blank"])
    fb.setupCharacterMap({0x20: "blank"})
    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf({".notdef": empty, "blank": empty})
    fb.setupHorizontalMetrics({".notdef": (_ADV, 0), "blank": (_ADV, 0)})
    fb.setupHorizontalHeader(ascent=_ASC, descent=_DESC)
    fb.setupNameTable({"familyName": FONT_NAME, "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=_ASC, sTypoDescender=_DESC, usWinAscent=_ASC, usWinDescent=-_DESC)
    fb.setupPost()
    fb.font["head"].created = fb.font["head"].modified = _FONT_TIMESTAMP
    fb.font.recalcTimestamp = False
    buf = io.BytesIO()
    fb.save(buf)
    data = buf.getvalue()
    cache.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(cache, data)  # (a cut-off font would go into every later PDF of the workspace)
    return data


def _tounicode_cmap() -> bytes:
    ranges = [f"<{hi:02X}00> <{hi:02X}FF> <{hi:02X}00>" for hi in range(256) if not (0xD8 <= hi <= 0xDF)]
    blocks = []
    for i in range(0, len(ranges), 100):
        chunk = ranges[i : i + 100]
        blocks.append(f"{len(chunk)} beginbfrange\n" + "\n".join(chunk) + "\nendbfrange")
    return (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        + "\n".join(blocks)
        + "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode("ascii")


def make_font(pdf: pikepdf.Pdf) -> pikepdf.Object:
    font_file = pikepdf.Stream(pdf, glyphless_font_bytes())
    descriptor = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.FontDescriptor,
            FontName=pikepdf.Name(f"/{FONT_NAME}"),
            Flags=5,
            FontBBox=[0, _DESC, _ADV, _ASC],
            ItalicAngle=0,
            Ascent=_ASC,
            Descent=_DESC,
            CapHeight=_ASC,
            StemV=80,
            FontFile2=font_file,
        )
    )
    cid2gid = pikepdf.Stream(pdf, zlib.compress(b"\x00\x01" * 65536, 9))
    cid2gid.Filter = pikepdf.Name.FlateDecode
    cidfont = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.CIDFontType2,
            BaseFont=pikepdf.Name(f"/{FONT_NAME}"),
            CIDSystemInfo=pikepdf.Dictionary(Registry="Adobe", Ordering="Identity", Supplement=0),
            FontDescriptor=descriptor,
            DW=_ADV,
            CIDToGIDMap=cid2gid,
        )
    )
    tounicode = pikepdf.Stream(pdf, _tounicode_cmap())
    return pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type0,
            BaseFont=pikepdf.Name(f"/{FONT_NAME}"),
            Encoding=pikepdf.Name("/Identity-H"),
            DescendantFonts=[cidfont],
            ToUnicode=tounicode,
        )
    )


def _hex(text: str) -> str:
    out = []
    for ch in text:
        cp = ord(ch)
        if cp > 0xFFFF or 0xD800 <= cp <= 0xDFFF:
            cp = 0xFFFD
        out.append(f"{cp:04X}")
    return "<" + "".join(out) + ">"


def _text_centre(ln: dict) -> float:
    """The middle of a line's letters, from the tops of its capitals to the bottoms of its descenders:
    half an x-height above the measured baseline (capitals stand about 1.45 x-heights above it, descenders
    reach about 0.45 below). Without a measured baseline, the middle of the OCR box."""
    if ln.get("baseline") is not None and ln.get("x_height"):
        return ln["baseline"] - 0.5 * ln["x_height"]
    return ln["box"][1] + ln["box"][3] / 2.0


def _paragraph_grid(lines: list, med: float) -> dict:
    """Even selection for runs of body lines: lines that follow one another at the page's usual
    spacing are put on a straight, evenly spaced grid (a least-squares fit of their centres), all at the
    usual line height, with left edges within a few pixels of the run's margin snapped to it (an
    indented first line keeps its indent). OCR boxes wander with the letters in each line (a line
    without tall letters is shorter, an italic one taller), which made selection look uneven.
    Returns {id(line): (top, height, left)}."""
    body = [ln for ln in lines if ln.get("box") and 0.55 * med <= ln["box"][3] <= 1.5 * med]
    if len(body) < 3:
        return {}
    body.sort(key=lambda ln: ln["box"][1])
    centres = [_text_centre(ln) for ln in body]
    gaps = sorted(b - a for a, b in zip(centres, centres[1:], strict=False) if b > a)
    if not gaps:
        return {}
    pitch = gaps[len(gaps) // 2]
    # a taller line that sits at the paragraph's spacing (a first line with a drop cap, whose OCR box
    # reaches into the next line) belongs to the paragraph too, so it gets the same band
    # (not a word boxed on its own ink by a correction: a step's number in its ring over a caption)
    tall = [ln for ln in lines if ln.get("box") and 1.5 * med < ln["box"][3] <= 2.2 * med and not ln.get("fixed_box")]
    if tall:
        add = [t for t in tall if any(0.75 * pitch <= abs(_text_centre(t) - c) <= 1.35 * pitch for c in centres)]
        if add:
            body = sorted(body + add, key=lambda ln: ln["box"][1])
            centres = [_text_centre(ln) for ln in body]
    runs, cur = [], [0]
    for k in range(1, len(body)):
        g = centres[k] - centres[k - 1]
        # (a paragraph break with extra space starts a new run: fitted across it, the next paragraph's
        # first line was pulled up off its letters)
        if 0.8 * pitch <= g <= 1.2 * pitch:
            cur.append(k)
        else:
            runs.append(cur)
            cur = [k]
    runs.append(cur)

    def fit(idx):
        # fitted on the lines whose baseline was measured (a line without one has only its OCR box,
        # which moves with descenders); every line of the run is then placed on the fit
        pts = [(i, centres[k]) for i, k in enumerate(idx)]
        n_ = len(pts)
        mx = sum(i for i, _ in pts) / n_
        my = sum(c for _, c in pts) / n_
        sxx = sum((i - mx) ** 2 for i, _ in pts)
        slope = sum((i - mx) * (c - my) for i, c in pts) / sxx if sxx else pitch
        res = [abs(my + slope * (i - mx) - centres[k]) for i, k in enumerate(idx)]
        return mx, my, slope, res

    def band_of(idx, slope):
        rh = sorted(body[k]["box"][3] for k in idx)
        run_h = min(rh[len(rh) // 2], 1.5 * med) if rh else med
        return min(run_h, 0.82 * slope) if slope > 0 else run_h

    def pieces(idx):
        """Split a run where its line spacing changes (a list item set tighter or looser than the
        paragraph after it): one straight grid can't fit both."""
        mx, my, slope, res = fit(idx)
        band = band_of(idx, slope)
        if max(res) <= 0.12 * band or len(idx) < 8:
            return [idx]
        best = None
        for cut in range(4, len(idx) - 3):
            l_, r_ = idx[:cut], idx[cut:]
            e = max(max(fit(l_)[3]), max(fit(r_)[3]))
            if best is None or e < best[0]:
                best = (e, cut)
        if best and best[0] < 0.5 * max(res):
            return pieces(idx[: best[1]]) + pieces(idx[best[1] :])
        return [idx]

    out = {}
    for run0 in runs:
        if len(run0) < 4:
            continue  # a heading or a short block: its own boxes; even spacing is for paragraphs
        for run in pieces(run0):
            mx, my, slope, res = fit(run)
            band = band_of(run, slope)
            # a line whose measured centre is off (a bold or italic first line) is snapped onto the grid
            # with the rest: refit without it, at most one line in ten
            keep = list(range(len(run)))
            while max(res[i] for i in keep) > 0.25 * band and len(run) - len(keep) < max(1, len(run) // 10):
                keep.remove(max(keep, key=lambda i: res[i]))
                kk = [run[i] for i in keep]
                n_ = len(kk)
                xs = keep
                mx_, my = sum(xs) / n_, sum(centres[k] for k in kk) / n_
                sxx = sum((x - mx_) ** 2 for x in xs)
                slope = sum((x - mx_) * (centres[run[x]] - my) for x in xs) / sxx if sxx else pitch
                mx = mx_
                res = [abs(my + slope * (i - mx) - centres[k]) for i, k in enumerate(run)]
                band = band_of(run, slope)
            # lines that aren't evenly spaced (separate short blocks on a display page) would be pulled off
            # their letters by the fit: leave such a run on its own boxes
            if max(res[i] for i in keep) > 0.25 * band:
                continue
            lefts = sorted(body[k].get("words", [{"box": body[k]["box"]}])[0]["box"][0] for k in run)
            margin = lefts[len(lefts) // 2]
            for i, k in enumerate(run):
                if res[i] > 0.6 * band:
                    continue  # not this paragraph's line after all
                c = my + slope * (i - mx)
                if body[k].get("baseline") is not None and abs(centres[k] - c) <= 0.25 * band:
                    # the line's own measured centre: spacing in a block isn't always even (notes are set
                    # tighter within an entry than between entries), and the fit would pull lines off
                    # their letters; the fit only stands in for a measurement that is clearly off
                    c = centres[k]
                left = body[k].get("words", [{"box": body[k]["box"]}])[0]["box"][0]
                if abs(left - margin) <= 8:
                    left = margin
                out[id(body[k])] = (c - band / 2.0, band, left)
    return out


ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def alphabet_bar(text: str) -> bool:
    """A run of capitals that is an index's A-Z bar as OCR read it (a letter or few missing, doubled or
    misread: "ABCDEFGHIIKLMNOPQR STUVWXYZ")."""
    t = re.sub(r"[\s|]", "", text or "")
    if len(t) < 20 or not re.fullmatch(r"[A-Z]+", t):
        return False
    import difflib

    return difflib.SequenceMatcher(None, t, ALPHABET).ratio() >= 0.85


SPACE_MIN = 0.12  # the narrowest space between two words of a line, in font sizes (pdftotext breaks words at 0.1)


def column_order_blocks(
    flat: list[dict], med: float, H: float, rules: list | None = None, hints: list | None = None
) -> list[list[dict]]:
    """The text layer's level lines grouped into the page's columns, in reading order (see
    analysis.column_blocks); one group holding every line when the page isn't set in columns.
    `hints`: lines taken out of the text layer by a book's corrections (a picture's labels), which still
    mark out the page's columns: found with them, the columns are those the page had before."""
    from .analysis import column_blocks, rule_marks, text_box

    # a picture's labels (marked at OCR) after the page's text, where they split no sentence
    labels = [it for it in flat if it["line"].get("label")]
    if labels:
        rest = [it for it in flat if not it["line"].get("label")]
        return [b for b in column_order_blocks(rest, med, H, rules, hints) if b] + [labels]
    if hints:
        # only where the page's own lines show no columns (a caption left alone beside the text once the
        # labels round it went): where they still do, those columns stand
        own = column_order_blocks(flat, med, H, rules)
        if len(own) > 1:
            return own
        ghosts = [{"line": ln} for ln in hints]
        keep = {id(it) for it in flat}
        got = column_order_blocks(flat + ghosts, med, H, rules)
        return [b for b in ([it for it in blk if id(it) in keep] for blk in got) if b]
    # the lines as OCR found them (not as evened out for selection): the same layout the analysis sees,
    # with a title's large type still large
    boxes = [text_box(it["line"]) for it in flat]
    blocks = column_blocks(
        boxes,
        med,
        H,
        texts=[it["line"].get("text") or "" for it in flat],
        rules=list(rules or []) + rule_marks([it["line"] for it in flat], med),
    )
    if not blocks:
        return [flat]
    return [[flat[i] for i in blk] for blk in blocks]


def _step_captions(flat: list[dict], med: float, multi: bool) -> dict:
    """Each step's number set large in its ring (a corrected one, or any on a page in columns) and the
    first line of the caption it heads: {id(number item): caption's first item}. The caption is the text
    beside the number (to its right, level with it), else the nearest text below it in its column (the
    caption under the photo the number stands over), else the text just above it (a number set under its
    caption). From the line found, up to its paragraph's first line."""
    from .analysis import text_box

    def box(it):
        return text_box(it["line"])

    def num(it):
        return (
            bool(re.fullmatch(r"\d{1,2}", (it["line"].get("text") or "").strip()))
            and box(it)[3] >= 1.4 * med
            and (multi or bool(it["line"].get("fixed_box")))
        )

    nums = [it for it in flat if num(it)]
    text = [it for it in flat if not num(it) and re.search(r"\w", it["line"].get("text") or "")]
    out = {}

    def first_of_paragraph(it):
        while True:
            x, y, w, h = box(it)
            up = [
                o
                for o in text
                if o is not it
                and abs(box(o)[0] - x) <= 2 * med
                and box(o)[1] < y
                and -0.5 * med <= y - (box(o)[1] + box(o)[3]) <= 0.8 * med
            ]
            if not up:
                return it
            it = max(up, key=lambda o: box(o)[1])

    for n in nums:
        x, y, w, h = box(n)
        cx = x + w / 2.0
        beside = [
            o
            for o in text
            if 0 <= box(o)[0] - (x + w) <= 3 * med
            and box(o)[1] < y + h + 0.5 * med
            and box(o)[1] + box(o)[3] > y - 0.5 * med
        ]

        def cover(o):
            return box(o)[0] - med <= cx <= box(o)[0] + box(o)[2] + med  # noqa: B023

        below = [o for o in text if box(o)[1] >= y and cover(o)]
        above = [o for o in text if 0 <= y - (box(o)[1] + box(o)[3]) <= 4 * med and cover(o)]
        if beside:
            hit = min(beside, key=lambda o: box(o)[1])
        elif below:
            hit = min(below, key=lambda o: box(o)[1])
        elif above:
            hit = max(above, key=lambda o: box(o)[1])
        else:
            continue
        out[id(n)] = first_of_paragraph(hit)
    return out


def text_layer_ops(  # noqa: C901
    ocr: dict, page_w: float, page_h: float, font_res: str = "/FBC", level: bool = False
) -> tuple[str, int]:
    """PDF operators drawing every OCR word invisibly inside its box.

    Each OCR line is ONE text run: one text matrix at the line's start (rotated
    only for a clearly skewed line, >= 1.5°), then per word a horizontal scale
    (Tz) that makes the word plus its trailing space span exactly to the next
    word, and a TJ offset for any remaining gap. PDF readers group a line only
    when it is one continuous run; per-word matrices made PDFKit split slightly
    tilted lines into reversed one-word lines."""
    W, H = float(ocr.get("width") or 1), float(ocr.get("height") or 1)
    sx, sy = page_w / W, page_h / H
    ops = ["BT", "3 Tr"]
    nwords = 0
    lift_k = -_DESC / 1000.0
    # level=True (a screen capture: nothing is ever tilted): every line is drawn level, and body lines get
    # the page's typical line height, centred on their own, so selection looks even; headings and other
    # clearly larger or smaller lines keep their own height.
    # (a word boxed on its own ink by a correction, a step's number in its ring, is not the page's type)
    heights = sorted(
        ln["box"][3] for ln in ocr.get("lines", []) if ln.get("box") and ln["box"][3] > 0 and not ln.get("fixed_box")
    )
    med = heights[len(heights) // 2] if heights else 0
    grid = _paragraph_grid(ocr.get("lines", []), med) if level and med else {}
    items = []
    for line in ocr.get("lines", []):
        if line.get("exclude_from_text_layer"):
            continue
        lb = line.get("box") or [0, 0, 0, 0]
        words = [w for w in (line.get("words") or [{"text": line.get("text", ""), "box": lb}]) if w.get("text")]
        if not words:
            continue
        # an index's A-Z bar OCR read with letters missing or doubled ("ABCDEFGHIIK..."): the whole alphabet,
        # so each letter sits under its link (placed by the alphabet's order along the bar)
        if alphabet_bar(" ".join(w.get("text", "") for w in words)):
            words = [{**words[0], "text": ALPHABET, "box": list(lb)}]
        angle = 0.0
        q = line.get("quad")
        if not level and q and len(q) == 8 and abs(q[4] - q[6]) > 1e-6:
            a = -math.atan2((q[5] - q[7]) * sy, (q[4] - q[6]) * sx)
            if abs(a) >= math.radians(1.5):
                angle = a
        it = {"line": line, "words": words, "angle": angle, "q": q}
        if not angle:
            top, hgt = lb[1], lb[3]
            left = words[0]["box"][0]
            if id(line) in grid:
                top, hgt, left = grid[id(line)]
            elif level and med and 0.7 * med <= hgt <= 1.5 * med:
                top, hgt = _text_centre(line) - med / 2.0, med
            elif level and line.get("baseline") is not None:
                top = _text_centre(line) - hgt / 2.0
            it.update(top=top, hgt=hgt, left=left, right=max(w["box"][0] + w["box"][2] for w in words))
        items.append(it)
    flat = [it for it in items if not it["angle"]]
    if level and med:
        # a page set in columns (two columns of text, step captions side by side) is read column by column
        blocks = column_order_blocks(
            flat,
            med,
            H,
            [r["x"] for r in ocr.get("rules", [])],
            [ln for ln in ocr.get("figure_lines", []) if ln.get("dropped") and ln.get("box")],
        )
        blk_of = {id(it): b for b, mem in enumerate(blocks) for it in mem}
        if len(blocks) > 1:
            # one type size through a column: a reader starts a new block where the size changes by 5%
            # (each run of lines of a column on its own: a title's lines keep their size, apart from the text)
            for mem in blocks:
                run_, bot_ = [], None
                runs_ = []

                def ob(i):
                    return i["line"]["box"]  # OCR's own box: a title's lines are tall

                for i in sorted(mem, key=lambda i: ob(i)[1]):
                    if run_ and ob(i)[1] - bot_ > 0.6 * min(ob(i)[3], med * 1.5):
                        runs_.append(run_)
                        run_ = []
                    run_.append(i)
                    bot_ = max(bot_ if len(run_) > 1 else -1e9, ob(i)[1] + ob(i)[3])
                if run_:
                    runs_.append(run_)
                for run_ in runs_:
                    hs_ = sorted(i["hgt"] for i in run_)
                    m_ = hs_[len(hs_) // 2]
                    for i in run_:
                        if i["hgt"] != m_ and abs(i["hgt"] - m_) <= 0.2 * m_:
                            c_ = i["top"] + i["hgt"] / 2.0
                            i["top"], i["hgt"] = c_ - m_ / 2.0, m_
        # side by side at different heights (a chapter opener's tab label beside its title): split the
        # overlap between their bands, or a reader joins the two into one line. Not across columns: there a
        # line made shorter is set in smaller type, and a reader splits its column there
        for a in flat:
            for b in flat:
                if a is b or not (a["right"] <= b["left"]) or blk_of[id(a)] != blk_of[id(b)]:
                    continue
                ca, cb = a["top"] + a["hgt"] / 2.0, b["top"] + b["hgt"] / 2.0
                if abs(ca - cb) <= 0.3 * min(a["hgt"], b["hgt"]):
                    continue  # the same row (a speaker's label and its line)
                if max(a["hgt"], b["hgt"]) <= 1.2 * med and min(a["hgt"], b["hgt"]) >= 0.8 * med:
                    continue  # two columns of body text
                up, dn = (a, b) if ca < cb else (b, a)
                if up["top"] + up["hgt"] <= dn["top"]:
                    continue
                m = ((up["top"] + up["hgt"] / 2.0) + (dn["top"] + dn["hgt"] / 2.0)) / 2.0
                m = min(max(m, dn["top"]), up["top"] + up["hgt"])
                up["hgt"] = max(1.0, m - up["top"])
                dn["hgt"] = max(1.0, dn["top"] + dn["hgt"] - m)
                dn["top"] = m
        # lines sharing a row are drawn left to right with a space between them: drawn out of order (a
        # speaker's label after its line), PDFKit measured the line from the wrong end
        # each column's lines form their rows on their own, or a reader runs the columns' lines together
        rank = {}
        for b, members in enumerate(blocks):
            rows: list[list] = []
            for it in sorted(members, key=lambda i: i["top"] + i["hgt"] / 2.0):
                c = it["top"] + it["hgt"] / 2.0
                if rows and abs(c - rows[-1][0]) <= 0.5 * min(it["hgt"], rows[-1][1]["hgt"]):
                    rows[-1][2].append(it)
                else:
                    rows.append([c, it, [it]])

            # a step's number set large beside its caption (a circled "2") is read before the caption, not
            # inside the caption's line it happens to sit level with
            def big_num(i):
                return (
                    len(blocks) > 1
                    and re.fullmatch(r"\d{1,2}", (i["line"].get("text") or "").strip())
                    and i["line"]["box"][3] >= 1.4 * med
                )

            for r, (_, _, mem) in enumerate(rows):
                mem.sort(key=lambda i: i["left"])
                for j, it in enumerate(mem):
                    if big_num(it) and len(mem) > 1:
                        rank[id(it)] = (b, -1, 0)
                        it["block"] = b
                        it["space_after"] = False
                        continue
                    rank[id(it)] = (b, r, j)
                    it["block"] = b
                    it["space_after"] = j < len(mem) - 1
        # a step's number read right before the caption it heads
        for n_id, cap in _step_captions(flat, med, len(blocks) > 1).items():
            if id(cap) in rank and n_id in rank:
                b_, r_, _ = rank[id(cap)]
                rank[n_id] = (b_, r_, -1)
                next(i for i in flat if id(i) == n_id)["space_after"] = False
        items = sorted(
            items,
            key=lambda i: (
                rank.get(id(i), (-1, -1, 0))
                if not i["angle"]
                else (0, min((r for b_, r, _ in rank.values() if b_ == 0), default=0), -1)
            ),
        )
    if ocr.get("gutter") and items and not level:
        # a scan set in two dense columns: drawn a column at a time, so a selection runs down one, not across both
        from .ocrfix.columns import column_order

        items = [items[i] for i in column_order([it["line"] for it in items], list(range(len(items))), ocr["gutter"])]
    for it in items:
        line, words, angle, q = it["line"], it["words"], it["angle"], it["q"]
        c, s = math.cos(angle), math.sin(angle)
        if angle:
            fs = max(1.0, math.hypot((q[0] - q[6]) * sx, (q[1] - q[7]) * sy))
            x_span = q[4] - q[6]
            line_len = math.hypot((q[4] - q[6]) * sx, (q[5] - q[7]) * sy)
            starts = [(w["box"][0] - q[6]) / x_span * line_len for w in words]
            ends = [(w["box"][0] + w["box"][2] - q[6]) / x_span * line_len for w in words]
            ox, oy = q[6] * sx, page_h - q[7] * sy
            ox, oy = ox - s * lift_k * fs, oy + c * lift_k * fs
        else:
            top, hgt, left = it["top"], it["hgt"], it["left"]
            fs = max(1.0, hgt * sy)
            ox = left * sx
            oy = page_h - (top + hgt) * sy + lift_k * fs
            starts = [w["box"][0] * sx - ox for w in words]
            ends = [(w["box"][0] + w["box"][2]) * sx - ox for w in words]
        if any(b < a - 0.5 for a, b in zip(starts, starts[1:], strict=False)):
            order = sorted(range(len(words)), key=lambda i: starts[i])
            words = [words[i] for i in order]
            starts = [starts[i] for i in order]
            ends = [ends[i] for i in order]
        parts = [f"{font_res} {fs:.3f} Tf {c:.5f} {s:.5f} {-s:.5f} {c:.5f} {ox:.3f} {oy:.3f} Tm"]
        pen = 0.0
        for k, w in enumerate(words):
            last = k == len(words) - 1
            start = starts[k]
            # the word's letters span exactly its own box (a reader highlights each letter's advance: a
            # word stretched together with its space lost its last letter, "Indian|a"), then the space
            # spans the gap to the next word on its own scale
            span = max(0.5, ends[k] - start)
            if not last and starts[k + 1] - start > 0.5:
                span = min(span, starts[k + 1] - start)
                # words whose boxes (nearly) touch ("If" "we" in a tight italic): text extraction joins
                # them ("Ifwe") unless the space between is wide enough to read as one, so the word gives
                # up a little of its width (never more than a quarter) to a space of at least SPACE_MIN
                need = starts[k + 1] - start - SPACE_MIN * fs
                if span > need:
                    span = max(0.75 * span, need, 0.5)
            tz = 100.0 * span / (len(w["text"]) * _ADV / 1000.0 * fs)
            th = tz / 100.0
            gap = start - pen
            adj = -gap * 1000.0 / (fs * th) if abs(gap) > 0.01 else 0.0
            parts.append(f"{tz:.3f} Tz [{adj:.2f} {_hex(w['text'])}] TJ")
            pen = start + span
            if not last:
                sp = max(0.05 * fs, starts[k + 1] - pen)
                parts.append(f"{100.0 * sp / (_ADV / 1000.0 * fs):.3f} Tz [{_hex(' ')}] TJ")
                pen += sp
            nwords += 1
        if it.get("space_after"):
            # the space to the next line of the row, drawn after the last word (not squeezed into it)
            sp = 0.25 * fs
            parts.append(f"{100.0 * sp / (_ADV / 1000.0 * fs):.3f} Tz [{_hex(' ')}] TJ")
        ops.append(" ".join(parts))
    ops.append("ET")
    return "\n".join(ops) + "\n", nwords


# The page number as Apple Books draws it in its footer, measured on 1488x1926 captures (2x): San
# Francisco at weight 590, small optical size, 22 px, grey #808080, centred, baseline 88 px above the
# bottom edge. Matches Books' own numbers to within a pixel in width and 4% in ink.
FOOTER_FONT = "/System/Library/Fonts/SFNS.ttf"
FOOTER_REF_H = 1926.0


def draw_page_number(im: Image.Image, label: str) -> Image.Image:
    from PIL import ImageDraw, ImageFont

    s = im.height / FOOTER_REF_H
    try:
        font = ImageFont.truetype(FOOTER_FONT, max(8, round(22 * s)))
        font.set_variation_by_axes([100, 17, 400, 590])
    except Exception:
        logger.debug("footer font unavailable; using the default font", exc_info=True)
        font = ImageFont.load_default()
    im = im.copy()
    d = ImageDraw.Draw(im)
    grey = 128 if im.mode == "L" else (128, 128, 128)
    tw = d.textlength(label, font=font)
    d.text(((im.width - tw) / 2.0, im.height - 88 * s), label, fill=grey, font=font, anchor="ls")
    return im


def _palette_text_page(pdf: pikepdf.Pdf, im: Image.Image):
    """A text page with one accent colour (blue link text) on white: 16 colours (10 greys and 6 shades
    of the accent down to white), 4 bits per pixel, losslessly compressed. A fifth of a colour JPEG's
    size and identical to the eye. None when the page isn't like that (a photo, several colours), so it
    stays JPEG."""
    import numpy as np

    a = np.asarray(im, dtype=np.int32)
    lum = (a[..., 0] * 299 + a[..., 1] * 587 + a[..., 2] * 114) // 1000
    if not (((lum > 40) & (lum < 215)).mean() < 0.06 and (lum >= 250).mean() > 0.6):
        return None
    ch = a.max(axis=2) - a.min(axis=2)
    if ch.max() < 30:
        return None  # no colour at all: the grey route handles it
    accent = np.median(a[ch >= 0.6 * ch.max()], axis=0)
    greys = [[v, v, v] for v in np.linspace(0, 255, 10).round().astype(int)]
    ramp = [list((accent * t + 255 * (1 - t)).round().astype(int)) for t in (1, 0.8, 0.6, 0.42, 0.26, 0.12)]
    pal = [int(v) for rgb in greys + ramp for v in rgb]
    p = Image.new("P", (1, 1))
    p.putpalette(pal + [0] * (768 - len(pal)))
    q = im.quantize(palette=p, dither=Image.Dither.NONE)
    idx = np.asarray(q, dtype=np.uint8)
    back = np.asarray(pal, dtype=np.int32).reshape(16, 3)[idx]
    colour = ch > 40
    if colour.any() and np.abs(back[colour] - a[colour]).mean() > 8:
        return None  # a second colour the palette can't hold
    if idx.shape[1] % 2:
        idx = np.pad(idx, ((0, 0), (0, 1)))
    st = pikepdf.Stream(pdf, zlib.compress(((idx[:, 0::2] << 4) | idx[:, 1::2]).tobytes(), 9))
    st.Type = pikepdf.Name.XObject
    st.Subtype = pikepdf.Name.Image
    st.Width, st.Height = im.width, im.height
    st.ColorSpace = pikepdf.Array([pikepdf.Name.Indexed, pikepdf.Name.DeviceRGB, 15, pikepdf.String(bytes(pal))])
    st.BitsPerComponent = 4
    st.Filter = pikepdf.Name.FlateDecode
    return st


def _image_stream(
    pdf: pikepdf.Pdf, path: Path, jpeg_quality: float, page_number: str | None = None
) -> tuple[pikepdf.Stream, int, int]:
    with Image.open(path) as im:
        im.load()
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        if page_number:
            im = draw_page_number(im, page_number)
        if im.mode == "RGB":
            # Store as greyscale when the page carries no colour (smaller, same look).
            small = im.resize((max(1, im.width // 8), max(1, im.height // 8)))
            px = small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata()
            if max((max(p) - min(p)) for p in px) < 12:
                im = im.convert("L")
        import numpy as np

        if im.mode == "RGB":
            st = _palette_text_page(pdf, im)
            if st is not None:
                return st, im.width, im.height
        g = np.asarray(im, dtype=np.float32) if im.mode == "L" else None
        if g is not None and ((g > 40) & (g < 215)).mean() < 0.06 and (g == 255).mean() > 0.6:
            # Text pages on a white page (a reader capture; not photographed paper, whose grey tones would
            # band): 16 grey levels, losslessly
            # compressed. A quarter of a high-quality JPEG's size for type, no ringing around letters, and
            # OCR reads it identically. Pages with real mid-tones (a photo, a grey figure) stay JPEG.
            q = np.round(g / 17.0).astype(np.uint8)  # 0..15
            if q.shape[1] % 2:
                q = np.pad(q, ((0, 0), (0, 1)))
            packed = (q[:, 0::2] << 4) | q[:, 1::2]
            st = pikepdf.Stream(pdf, zlib.compress(packed.tobytes(), 9))
            st.Type = pikepdf.Name.XObject
            st.Subtype = pikepdf.Name.Image
            st.Width, st.Height = im.width, im.height
            st.ColorSpace = pikepdf.Name.DeviceGray
            st.BitsPerComponent = 4
            st.Filter = pikepdf.Name.FlateDecode
            return st, im.width, im.height
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=int(round(jpeg_quality * 100)), optimize=True)
        w, h, mode = im.width, im.height, im.mode
    st = pikepdf.Stream(pdf, buf.getvalue())
    st.Type = pikepdf.Name.XObject
    st.Subtype = pikepdf.Name.Image
    st.Width, st.Height = w, h
    st.ColorSpace = pikepdf.Name.DeviceGray if mode == "L" else pikepdf.Name.DeviceRGB
    st.BitsPerComponent = 8
    st.Filter = pikepdf.Name.DCTDecode
    return st, w, h


def build_searchable_pdf(
    out: Path,
    pages: list[dict],
    title: str,
    author: str,
    *,
    subject: str = "",
    keywords: str = "",
    jpeg_quality: float = 0.82,
    page_labels: list[tuple[int, str, int]] | None = None,
    outline: list[tuple[str, int]] | None = None,
    extra_info: dict | None = None,
    created: str | None = None,
) -> dict:
    """pages: [{"image": Path, "ocr": dict|None, "dpi": float}]. Written atomically."""
    pdf = pikepdf.new()
    font = make_font(pdf)
    report = []
    # the printed page number drawn in the footer, as the reader shows it (screen captures only; not on a
    # picture page such as the cover). It is part of the picture, not the searchable text.
    literal = {}
    for t in page_labels or []:
        if len(t) == 4:
            literal[t[0]] = t[3]
    for i, p in enumerate(pages):
        o = p.get("ocr") or {}
        # not on a picture page: one the reader drew as a picture, or one with no text at all (a drawing)
        num = literal.get(i) if (p.get("level") and not o.get("picture_page") and o.get("lines")) else None
        img, iw, ih = _image_stream(pdf, Path(p["image"]), jpeg_quality, page_number=num)
        dpi = float(p.get("dpi") or 144)
        pw, ph = iw * 72.0 / dpi, ih * 72.0 / dpi
        content = f"q {pw:.3f} 0 0 {ph:.3f} 0 0 cm /Im0 Do Q\n"
        nwords = 0
        if p.get("ocr"):
            ocr = dict(p["ocr"])
            # OCR coordinates are in the OCR image's pixels; it may differ from the stored image size.
            ops, nwords = text_layer_ops(ocr, pw, ph, level=bool(p.get("level")))
            content += ops
        page = pikepdf.Dictionary(
            Type=pikepdf.Name.Page,
            MediaBox=[0, 0, round(pw, 3), round(ph, 3)],
            Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=img), Font=pikepdf.Dictionary(FBC=font)),
            Contents=pikepdf.Stream(pdf, content.encode("latin-1")),
        )
        pdf.pages.append(pikepdf.Page(page))
        report.append({"page": i + 1, "words": nwords, "width_pt": round(pw, 2), "height_pt": round(ph, 2)})
    link_report = add_links(pdf, pages)
    printed = link_printed_addresses(pdf, pages)
    _finish(pdf, title, author, subject, keywords, page_labels, outline, extra_info, created)
    tmp = out.with_name(f".{out.name}.tmp")
    # Same inputs -> same bytes (fixed dates, deterministic /ID), so reruns are verifiable.
    pdf.save(tmp, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate, deterministic_id=True)
    pdf.close()
    tmp.replace(out)
    return {
        "pages": report,
        "bytes": out.stat().st_size,
        **({"links": link_report} if link_report else {}),
        **({"web_printed": printed} if printed else {}),
    }


# OCR sometimes reads Latin capitals as Cyrillic look-alikes ("З Мау 1950" for "3 May 1950")
_LOOKALIKE = str.maketrans("АВЕЗКМНОРСТУХаеорсухіІЗıİłŁøØ", "ABE3KMHOPCTYXaeopcyxiI3iIlLoO")


def _norm_words(t: str) -> str:
    """Lower-case words and numbers, with OCR's look-alike letters (Cyrillic "е", Turkish dotless "ı" in
    "Pairıng") and accents ("André") read as plain Latin letters."""
    import unicodedata

    t = unicodedata.normalize("NFKD", (t or "").translate(_LOOKALIKE))
    t = "".join(c for c in t if not unicodedata.combining(c))
    words = " ".join(util_words(t))
    # a letter-spaced opener read as one word ("CHAPTERONE", "CHAPTERSEVEN")
    return _GLUED.sub(r"\1 ", words)


_GLUED = re.compile(
    r"\b(chapter|part)(?=(?:\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
    r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b)"
)


_ROMAN_TOKEN = re.compile(r"^[ivxlc]{1,7}$")


def _numbering(s: str) -> list[str]:
    """A heading's numbers: digits, and roman numerals or number words standing after a label
    ("chapter ii", "part three")."""
    toks = s.split()
    out = re.findall(r"\d+", s)
    for a, b in zip(toks, toks[1:], strict=False):
        if a in ("chapter", "part", "book", "section", "appendix") and (_ROMAN_TOKEN.match(b) or b in _NUMBER_WORDS):
            out.append(b)
    return out


def _close(key: str, line: str) -> bool:
    """An OCR misread of the same heading: very similar letters, identical numbers ("IF TWERE YOU" is
    "IF I WERE YOU"; "CHAPTER 2" is never "CHAPTER 1", nor "CHAPTER II" "CHAPTER I")."""
    import difflib

    return (
        abs(len(line) - len(key)) <= 4
        and _numbering(key) == _numbering(line)
        and difflib.SequenceMatcher(None, key, line).ratio() >= 0.85
    )


def _line_hits(key: str, page_lines: list, exclude: int, fuzzy: bool) -> list[int]:
    hits = [j for j, lines in enumerate(page_lines) if j != exclude and key in lines]
    if hits or not fuzzy or len(key) < 8:
        return hits
    # OCR misreads a heading now and then ("IF TWERE YOU"): a close line counts
    return [j for j, lines in enumerate(page_lines) if j != exclude and any(_close(key, ln) for ln in lines)]


def _under(ax: float, aw: float, bb) -> bool:
    """A line below a heading's first half ("CHAP-") is its second half ("TER 1") when the two overlap
    across at least half the narrower one: a title set beside it that grazes its edge is not."""
    ov = min(ax + aw, bb[0] + bb[2]) - max(ax, bb[0])
    return ov >= 0.5 * min(aw, bb[2])


def _earlier_opener(text: str, tgt, i: int, hubs: set, heads_top: list):
    """A contents entry "Chapter 11 Public Speaking" whose exact words only a later page prints on one
    line (an answer key's "Chapter 11 Small Talk") while the chapter itself opens with "CHAPTER 11"
    (or "CHAP-" / "TER 11") over its title: the chapter's opener, the first page after the contents with
    that label among its first lines, comes first."""
    if not tgt or tgt[0] != "page" or i not in hubs:
        return tgt
    m = re.match(r"(chapter|part) (\d{1,3}|[ivxlc]{1,6}|[a-z]+)\b", _norm_words(text))
    if not m:
        return tgt
    lab = m.group(0)
    earlier = [j for j in range(i + 1, tgt[1]) if j not in hubs and lab in heads_top[j]]
    return ("page", earlier[0]) if earlier else tgt


def link_target(text: str, url: str, page_index: int, page_lines: list, hubs: set | None = None):
    """('uri', url) | ('page', index) | None. A reader that hides hrefs (Apple Books) leaves only the link's
    text. An address-shaped text is its own URL. Otherwise the target is a page with a line equal (or, for
    an OCR misread, very close) to the text: from a contents page, the first such page after it; from a
    heading that is itself a link (its text is on its own page), the contents page ("back to contents").
    Anything else has no recoverable target here and is left unlinked rather than guessed."""
    if url and re.match(r"^(https?|mailto):", url, re.I):
        return ("uri", url)
    t = (text or "").strip()
    if _URL.match(t):
        t = _trim_address(t)  # the sentence's full stop is not part of the address
        u = t if t.lower().startswith("http") else "http://" + t
        host = re.sub(r"^https?://", "", u, flags=re.I).split("/")[0].split("?")[0].split(":")[0]
        if "." not in host or not _real_tld(host.rsplit(".", 1)[1]):
            return None  # half an address broken without a hyphen ("www.the" / "atlantic.com"): unlinked
        return ("uri", u)
    if _EMAIL.match(t):
        return ("uri", "mailto:" + t)
    key = _norm_words(t)
    if len(key) < 3:
        return None
    hits = _line_hits(key, page_lines, page_index, fuzzy=True)
    if not hits and ":" in t:
        # a contents entry with its subtitle where the chapter prints only the title ("Outsourcing Life:
        # Off-loading the Rest..." / "Outsourcing Life"): the title alone, two words or more
        k2 = _norm_words(t.split(":", 1)[0])
        # (not a label many entries share: "Case Study: The Visitor", "Step 5: Plan the Week")
        if len(k2.split()) >= 2 and not re.search(r"\d", k2) and k2 not in ("case study", "case studies"):
            key = k2
            hits = _line_hits(key, page_lines, page_index, fuzzy=False)
    if not hits:
        return None
    hubs = hubs or set()
    if page_index not in hubs and key in page_lines[page_index]:
        back = [j for j in hits if j in hubs]
        if back:
            before = [j for j in back if j < page_index]
            return ("page", before[-1] if before else back[0])
        # no contents page to go back to: only the same words elsewhere, never a close match
        # ("PART ONE" is not "PART NINE")
        hits = _line_hits(key, page_lines, page_index, fuzzy=False)
        if not hits:
            return None
    content = [j for j in hits if j not in hubs] or hits
    after = [j for j in content if j > page_index]
    return ("page", after[0] if after else content[0])


def snap_link(ln: dict, ocr: dict | None):
    """Place a link on the OCR words it covers. A reader's reported link frame can be offset
    sideways (Apple Books' paged layout), so the box comes from the page's own words: the run of
    words on a line near the reported height whose text matches the link text (or extends it, when the
    reader cut the text short). Returns (box, ocr_text) or None."""
    import difflib

    key = _norm_words(ln.get("text", ""))
    if not key or not ocr:
        return None
    x, y, w, h = ln["box"]
    cy = y + h / 2
    best = None
    key_digits = re.findall(r"\d+", key)
    cands = list(ocr.get("lines", []))
    # a heading broken with a hyphen ("CHAP-" over "TER 5") is also tried as one line spanning both
    for a in ocr.get("lines", []):
        ta = (a.get("text") or "").strip()
        if ta.endswith("-") and len(ta) > 1 and ta[-2].isalpha() and a.get("box"):
            ax, ay, aw, ah = a["box"]
            below = [
                b
                for b in ocr.get("lines", [])
                if b.get("box") and ay + ah * 0.5 < b["box"][1] < ay + ah * 2.5 and _under(ax, aw, b["box"])
            ]
            if below:
                b = min(below, key=lambda ln: ln["box"][1])
                bx0, by0 = min(ax, b["box"][0]), ay
                bx1 = max(ax + aw, b["box"][0] + b["box"][2])
                by1 = b["box"][1] + b["box"][3]
                box = [bx0, by0, bx1 - bx0, by1 - by0]
                cands.append(
                    {
                        "text": ta[:-1] + (b.get("text") or "").strip(),
                        "box": box,
                        "words": [{"text": ta[:-1] + (b.get("text") or "").strip(), "box": box}],
                    }
                )
    for line in cands:
        lb = line.get("box") or [0, 0, 0, 0]
        dy = abs(lb[1] + lb[3] / 2 - cy)
        if dy > max(2.5 * h, 40):
            continue
        words = [wd for wd in (line.get("words") or [{"text": line.get("text", ""), "box": lb}]) if wd.get("text")]
        toks = [_norm_words(wd["text"]) for wd in words]
        for i in range(len(words)):
            acc = ""
            for j in range(i, len(words)):
                acc = (acc + " " + toks[j]).strip()
                if len(acc) > len(key) * 1.6 + 30:
                    break
                ratio = difflib.SequenceMatcher(None, key, acc).ratio()
                if acc.replace(" ", "").startswith(key.replace(" ", "")) and len(key) >= 6:
                    ratio = max(ratio, 0.9)
                if ratio < 0.8:
                    continue
                if key_digits and re.findall(r"\d+", acc) != key_digits:
                    continue  # "chapter 5" never sits on "chapter. I" or "chapter 6"
                score = (ratio, -dy)
                if best is None or score > best[0]:
                    bx = [wd["box"] for wd in words[i : j + 1]]
                    x0 = min(b[0] for b in bx)
                    y0 = min(b[1] for b in bx)
                    x1 = max(b[0] + b[2] for b in bx)
                    y1 = max(b[1] + b[3] for b in bx)
                    best = (score, [x0, y0, x1 - x0, y1 - y0], " ".join(wd["text"] for wd in words[i : j + 1]))
    return (best[1], best[2]) if best else None


_SUPERS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_NOTE_NUM = re.compile(r"^\d{1,3}$")
_GLUED_REF = re.compile(
    r"^(?=(?:.*[A-Za-z]){2}).*[A-Za-z.,;:!?)\]\"'”’](\d{1,3})[.,;:)\]”’\"']?$"
)  # a word (2+ letters) with a number stuck on


_AX_REF = re.compile(
    r"((?:[A-Za-z][A-Za-z'’]*[A-Za-z][.,;:!?)\]\"'”’]*)|(?:\d{1,3}(?:,\d{3})+[.,;:)\]”’]))(\d{1,3})(?=[\s.,;:)\]\"'”’]|$)"
)  # word or 1,000-style number


def _ax_ref_candidates(pages: list[dict]) -> list[dict]:
    """References from the reader's own page text (a number stuck to a word), placed on the page
    through the OCR words just before it, which OCR keeps even when it drops the superscript."""
    out, seen = [], set()
    for i, p in enumerate(pages):
        toks = []  # (token, line index, word) in reading order
        for li, line in enumerate((p.get("ocr") or {}).get("lines", [])):
            for w in line.get("words") or []:
                for t in _norm_words(w.get("text", "")).split():
                    toks.append((t, li, w))
        norms = [t for t, _, _ in toks]
        cursor = 0  # references are placed in reading order on the page
        for para in p.get("page_text") or []:
            for m in _AX_REF.finditer(para):
                ctx = _norm_words(para[: m.start(2)]).split()
                key = (int(m.group(2)), " ".join(ctx[-3:]), para[m.end() : m.end() + 30])
                if key in seen or not ctx:
                    continue
                # the longest context (6 words, down to 2) that occurs on the page after the previous
                # reference: two references after the same words ("...was well worth it.") stay apart
                hit = None
                for n in (6, 5, 4, 3, 2):
                    before = ctx[-n:]
                    found = [
                        k for k in range(cursor, len(toks) - len(before) + 1) if norms[k : k + len(before)] == before
                    ]
                    if found:
                        hit = (found[0], before)
                        break
                if hit:
                    k, before = hit
                    _, li, w = toks[k + len(before) - 1]
                    x, y, ww, hh = w["box"]
                    seen.add(key)
                    # the link covers the word the number is attached to plus the number's space
                    out.append(
                        {
                            "page": i,
                            "line": li,
                            "n": int(m.group(2)),
                            "box": [x, y, ww + hh * 0.6, hh],
                            "word": w["text"],
                            "order": (i, li, x),
                        }
                    )
                    cursor = k + len(before)
    out.sort(key=lambda r: r["order"])
    return out


def _ref_candidates(pages: list[dict]) -> list[dict]:
    """Note references in reading order: a number stuck to the end of a word ("all.1", "it²"),
    or a standalone number set noticeably smaller than its line (an OCR-split superscript)."""
    out = []
    for i, p in enumerate(pages):
        for li, line in enumerate((p.get("ocr") or {}).get("lines", [])):
            words = [w for w in (line.get("words") or []) if w.get("text")]
            heights = sorted(w["box"][3] for w in words) or [0]
            med = heights[len(heights) // 2]
            for wi, w in enumerate(words):
                t = w["text"].translate(_SUPERS).strip()
                m = _GLUED_REF.match(t)
                if m:
                    out.append({"page": i, "line": li, "n": int(m.group(1)), "box": list(w["box"])})
                elif _NOTE_NUM.match(t) and wi > 0 and med and w["box"][3] < 0.75 * med:
                    out.append({"page": i, "line": li, "n": int(t), "box": list(w["box"])})
    return out


def pair_notes(notes: list[dict], refs: list[dict]) -> dict[int, int]:
    """Match each note (in reading order) to its reference: the next candidate with the same number
    that comes before the note. Order does the disambiguation: a number like "2.0" or "3 years" is not
    glued to a word, and a stray match out of sequence is skipped over, never paired twice."""
    pairs: dict[int, int] = {}
    cur = 0
    for k, note in enumerate(notes):
        for j in range(cur, len(refs)):
            r = refs[j]
            if (r["page"], r["line"]) >= (note["page"], note["line"]):
                break
            if r["n"] == note["n"]:
                pairs[k] = j
                cur = j + 1
                break
    return pairs


_NOTES_OTHER = re.compile(
    r"^\s*(epilogue|appendix|preface|introduction|prologue|afterword|conclusion|"
    r"foreword|part\s+\w+)\b",
    re.I,
)
_NOTES_CHAPTER = re.compile(r"^\s*chapter\s+(\d{1,3})\s*(?:$|[:.\u2013\u2014-])", re.I)


_BACK_LINK = re.compile(r"^\s*(?:go to note reference(?: in(?: t[ext]{0,3})?)?|\[?\s*[>»]\s*\]?)\s*$", re.I)


def _joined_text(lines: list) -> tuple[str, list]:
    """A page's lines as one normalised run (a word broken with a hyphen at a line end joined again), with
    where each line starts in it."""
    run, starts = "", []
    for k, ln in enumerate(lines):
        t = (ln.get("text") or "").strip()
        nxt = (lines[k + 1].get("text") or "").strip() if k + 1 < len(lines) else ""
        starts.append(len(run))
        if t.endswith("-") and len(t) > 1 and t[-2].isalpha() and nxt[:1].islower():
            run += _norm_words(t[:-1])  # "occupa-" / "tional": one word
        else:
            run += _norm_words(t) + " "
    return run, starts


def note_key(lines: list, li: int, back_box, prev_lines: list | None = None) -> str | None:
    """The phrase a note is keyed to ("The longer you wait: A. Sample ..." keys "the longer you
    wait"): for a note whose back link follows it ("GO TO NOTE REFERENCE IN TEXT"), its first line, the line
    at the left margin above the back link (on the previous page when the note began there); for a note
    that opens with its back link ("[>] Harbour Institute survey: ..."), the rest of that line."""
    if not lines:
        return None
    line = lines[li]
    t = (line.get("text") or "").strip()
    lx = line["box"][0]
    if back_box[0] <= lx + 0.5 * line["box"][3] and not _BACK_LINK.match(t):
        first = re.sub(r"^\s*\[?\s*[>»]\s*\]?\s*", "", t)  # the back link opens the note's line
    else:
        # the lines since the previous note's back link (on the previous page too when none is above)
        seg = []
        for ls, rng in ((lines, range(li - 1, -1, -1)), (prev_lines or [], range(len(prev_lines or []) - 1, -1, -1))):
            stop = False
            for k in rng:
                if _BACK_LINK.match((ls[k].get("text") or "").strip()):
                    stop = True
                    break
                seg.append((ls, k))
            if stop:
                break
        first = None
        for ls, k in reversed(seg):
            tk = (ls[k].get("text") or "").strip()
            margin = min(ln["box"][0] for ln in ls if ln.get("box"))
            # the note's first line: at the left margin (a section heading "Chapter 1: ..." is centred)
            if ls[k]["box"][0] <= margin + ls[k]["box"][3] and ":" in tk[:120] and not re.match(r"https?:", tk):
                first = tk
                break
        if first is None:
            return None
    head = first.split(":", 1)
    if len(head) < 2 or len(head[0]) > 120:
        return None
    key = _norm_words(head[0])
    return key if len(key) >= 4 else None


def phrase_note_targets(keys: list, pages: list[dict], body: range) -> list:
    """For notes keyed by a phrase of the text (in reading order), where each phrase is: (page, line top) or
    None. A phrase can appear on several pages; notes run in the order of the text, so the places chosen
    are the largest set that keeps that order (a phrase found only out of order stays unlinked). A phrase
    broken across two pages counts on the page where it starts."""
    runs = {}
    for j in body:
        lines = (pages[j].get("ocr") or {}).get("lines") or []
        runs[j] = (lines, *_joined_text(lines))
    cands = []
    for key in keys:
        found = []
        if key:
            pat = " " + key + " "
            for j in body:
                lines, run, starts = runs[j]
                nxt = runs[j + 1][1][: len(key) + 40] if j + 1 in runs else ""
                text = " " + run + nxt + " "
                pos = text.find(pat)
                while pos >= 0 and pos + 1 < len(run):  # (it starts on this page)
                    k = max((n for n, s0 in enumerate(starts) if s0 <= pos), default=0)
                    found.append((j, lines[k]["box"][1] if lines else 0))
                    pos = text.find(pat, pos + 1)
        cands.append(found)
    # longest chain of (page, line top) that never goes back, one place per note at most
    best: dict = {}  # (place, note) -> (chain length, previous (place, note))
    for n, found in enumerate(cands):
        for c in set(found):
            prior = max(((v[0], k) for k, v in best.items() if k[0] <= c and k[1] < n), default=(0, None))
            best[(c, n)] = (prior[0] + 1, prior[1])
    out = [None] * len(keys)
    k = max(best, key=lambda q: (best[q][0], -q[1]), default=None)
    while k is not None:
        out[k[1]] = k[0]
        k = best[k][1]
    return out


def pair_notes_by_chapter(
    notes: list[dict], refs: list[dict], pages: list[dict], chap_start: dict, part_starts: list | None = None
) -> dict[int, int]:
    """pair_notes, one chapter at a time when the notes say which chapter they belong to. Notes printed in
    sections ("Chapter 3" over notes 1, 2, 3 ...) pair only with references on that chapter's pages, so a
    reference OCR missed costs one link instead of sliding every later note onto the next chapter's
    references. Sections without such a heading (or a book whose contents gives no chapter pages) are
    paired in one pass, as before."""
    if not notes or len(chap_start) < 2:
        return pair_notes(notes, refs)
    first_notes_page = notes[0]["page"]
    starts = sorted(set(chap_start.values()) | set(part_starts or []))
    # the notes' own headings, in reading order: "Chapter 3" opens that chapter's notes; any other
    # heading ("Epilogue", "Appendix 3.B") opens a section that belongs to no numbered chapter
    heads = []
    # (after the last chapter's opening page, which says "CHAPTER 13" too)
    for pg in range(max(first_notes_page - 1, max(chap_start.values()) + 1), notes[-1]["page"] + 1):
        for li, line in enumerate((pages[pg].get("ocr") or {}).get("lines", [])):
            t = line.get("text") or ""
            m = _NOTES_CHAPTER.match(t)
            if m:
                heads.append(((pg, li), int(m.group(1))))
            elif _NOTES_OTHER.match(t):
                heads.append(((pg, li), None))
    sections: list[list[int]] = []
    labels: list = []
    h = -1
    for k, note in enumerate(notes):
        at = (note["page"], note["line"])
        nh = h
        while nh + 1 < len(heads) and heads[nh + 1][0] < at:
            nh += 1
        # a new section at a heading, or where the numbering starts again
        if not sections or nh != h or note["n"] <= notes[sections[-1][-1]]["n"]:
            sections.append([k])
            labels.append(heads[nh][1] if nh >= 0 and nh != h else None)
        else:
            sections[-1].append(k)
        h = nh
    if sum(1 for c in labels if c is not None and c in chap_start) < 2:
        return pair_notes(notes, refs)
    # the notes start at their first chapter heading (a stray number on a body page is not the notes)
    first_notes_page = min(at[0] for at, c in heads if c is not None)
    pairs: dict[int, int] = {}
    covered = []
    for sec, c in zip(sections, labels, strict=False):
        if c is None or c not in chap_start:
            continue
        lo = chap_start[c]
        hi = min(next((s for s in starts if s > lo), first_notes_page), first_notes_page)
        covered.append((lo, hi))
        idx = [j for j, r in enumerate(refs) if lo <= r["page"] < hi]
        sub = pair_notes([notes[k] for k in sec], [refs[j] for j in idx])
        for a, b in sub.items():
            pairs[sec[a]] = idx[b]
    # sections with no chapter heading (an epilogue's, an appendix's): the references no chapter section used
    rest = [k for sec, c in zip(sections, labels, strict=False) if c is None or c not in chap_start for k in sec]
    if rest:
        # (never a reference on a page of a chapter whose notes have their own section)
        idx = [j for j, r in enumerate(refs) if not any(lo <= r["page"] < hi for lo, hi in covered)]
        sub = pair_notes([notes[k] for k in rest], [refs[j] for j in idx])
        for a, b in sub.items():
            pairs[rest[a]] = idx[b]
    return pairs


def _rect(box, sx, sy, ph, pad=2):
    x, y, w, h = box
    return [
        round((x - pad) * sx, 2),
        round(ph - (y + h + pad) * sy, 2),
        round((x + w + pad) * sx, 2),
        round(ph - (y - pad) * sy, 2),
    ]


_CHAPTER = re.compile(r"^chapters?\s+(\d{1,3})$", re.I)


_MATTER = re.compile(
    r"^(cover|about the author|(other )?books by .*|also by .*|title page|copyright( page)?|"
    r"dedication|epigraph|acknowledg(e)?ments|index|notes|bibliography|(an )?excerpt from .*)$"
)


def _matter_score(key: str, lines, cover_lines) -> int:
    """How well a page fits a front- or back-matter contents entry that has no heading of its own."""
    text = " ".join(lines)
    if any(key in ln for ln in lines):
        return 3
    m = re.match(r"^(?:an |read an )?excerpt from (.+)$", key)
    if m and m.group(1) in text:
        return 2
    if re.match(r"^(other )?books by|^also by", key) and any(
        ln.startswith("also by") or "books by" in ln for ln in lines
    ):
        return 2
    if key == "about the author" and re.search(r"\bauthor of\b|\bwas born\b|\blives in\b", text):
        return 2
    if key == "title page" and len(lines) <= 10 and sum(1 for ln in lines if ln and ln in cover_lines) >= 2:
        return 2
    if key.startswith("copyright") and "all rights reserved" in text:
        return 3  # the copyright notice itself, not a page that mentions it
    if key.startswith("copyright") and "copyright" in text:
        return 2
    return 0


def _ends_open(t: str) -> bool:
    return t.endswith("-")


def _next_row_start(box, runs, ocr, used):
    """What starts the line below `box`: the first blue run there that isn't a note number, else (the
    reader drew the rest of the address black) the line's first word when it looks like part of an
    address. None when there is no line below or it doesn't continue an address."""
    top, h = box[1], box[3]
    below = [ln for ln in (ocr or {}).get("lines", []) if top + 0.5 * h < ln["box"][1] < top + 2.5 * h]
    if not below:
        return None
    row_top = min(ln["box"][1] for ln in below)
    row = [ln for ln in below if ln["box"][1] < row_top + 0.5 * h]
    words = sorted(
        (
            w
            for ln in row
            for w in (ln.get("words") or [])
            if w.get("text") and not re.fullmatch(r"\d{1,3}[.)]?", w["text"].strip())
        ),
        key=lambda w: w["box"][0],
    )
    if not words:
        return None
    first = words[0]
    for r in runs:
        if (
            id(r) not in used
            and r["box"][1] < row_top + 0.5 * h
            and r["box"][1] + r["box"][3] > row_top
            and abs(r["box"][0] - first["box"][0]) < max(4, h * 0.3)
        ):
            return r
    if _URL_PIECE.search(first["text"]):
        return {"words": [first["text"]], "box": list(first["box"]), "pseudo": True}
    return None


def _split_run(r: dict, k: int) -> dict:
    """Cut run `r` before word k: `r` keeps words[:k], the returned run holds the rest."""

    def union(bs):
        x0, y0 = min(b[0] for b in bs), min(b[1] for b in bs)
        return [x0, y0, max(b[0] + b[2] for b in bs) - x0, max(b[1] + b[3] for b in bs) - y0]

    rest = {"words": r["words"][k:], "wboxes": r["wboxes"][k:], "box": union(r["wboxes"][k:])}
    r["words"], r["wboxes"], r["box"] = r["words"][:k], r["wboxes"][:k], union(r["wboxes"][:k])
    return rest


def _chain_addresses(runs: list, ocr) -> None:
    """Give every piece of a blue address that a line break split ("www.busi-" / "nessinsider.com/...-" /
    "tide-was-1.") the whole address. A chain whose last piece still ends in a break hyphen at the
    bottom of the page is marked incomplete (continue_across_pages finishes it or leaves it unlinked)."""
    used = set()

    def opening(t):
        return t.lstrip("([{\u201c\u2018\"'")

    def looks(w):
        return (
            bool(bare_address(w))
            or bool(_URL.match(opening(w).rstrip(".,;:)]}\u201d\u2019\"'")))
            or (opening(w).lower().startswith(("www.", "http")) and _ends_open(w))
        )

    # a run holding addresses among other words ("(www.example.com, www.example.org)", "Example.net
    # (www.example.net)"): each word is a run of its own, so each address can be one link
    for r in list(runs):
        if len(r["words"]) > 1 and len(r.get("wboxes", [])) == len(r["words"]) and any(looks(w) for w in r["words"]):
            while len(r["words"]) > 1:
                runs.append(_split_run(r, len(r["words"]) - 1))
    # a run whose last word starts an address ("see www.x.com/a-"): the address is a run of its own
    for r in list(runs):
        if (
            len(r["words"]) > 1
            and len(r.get("wboxes", [])) == len(r["words"])
            and _URL.match(r["words"][-1])
            and _ends_open(r["words"][-1])
        ):
            runs.append(_split_run(r, len(r["words"]) - 1))
    order = sorted(runs, key=lambda r: (r["box"][1], r["box"][0]))
    added = []
    n = -1
    while n + 1 < len(order):
        n += 1
        r = order[n]
        t = opening(" ".join(r["words"]).strip())  # "(www.rescuetime.-": the bracket isn't the address
        if id(r) in used or not ((_URL.match(t) or re.fullmatch(r"(?:[A-Za-z0-9-]+\.)+-", t)) and _ends_open(t)):
            continue  # ("expowest.-" / "com)": a bare name broken at its dot)
        pieces, addr = [r], t
        used.add(id(r))
        while _ends_open(addr) and len(pieces) < 6:
            nxt = _next_row_start(pieces[-1]["box"], runs, ocr, used)
            if nxt is None:
                break
            used.add(id(nxt))
            if nxt.get("pseudo"):
                added.append(nxt)
            elif len(nxt["words"]) > 1 and len(nxt.get("wboxes", [])) == len(nxt["words"]):
                # only the line's first word continues the address; the rest is its own run (and may
                # start the next address)
                rest = _split_run(nxt, 1)
                runs.append(rest)
                order.append(rest)
            addr = join_address(addr, nxt["words"][0].strip())
            pieces.append(nxt)
        if not _ends_open(addr):
            addr = _trim_address(addr) or addr  # "www.example.com)": the closing bracket goes
        for p in pieces:
            p["address"], p["chain"] = addr, n
            if _ends_open(addr):
                p["incomplete"] = True
    runs.extend(added)


def continue_across_pages(extra: dict, ocrs: dict) -> None:
    """An address whose last piece ends a page in a break hyphen continues at the top of the next page:
    join the next page's first piece (blue, or an address-like first word). If it can't be completed the
    pieces stay marked incomplete and are left unlinked rather than linked to half an address."""
    for i in sorted(extra):
        open_ = [r for r in extra[i] if r.get("incomplete")]
        if not open_ or i + 1 not in extra:
            continue
        chain = max(r["chain"] for r in open_)
        pieces = [r for r in open_ if r["chain"] == chain]
        ocr = ocrs.get(i + 1) or {}
        lines = sorted(ocr.get("lines", []), key=lambda ln: ln["box"][1])
        if not lines:
            continue
        first = min(
            (w for w in (lines[0].get("words") or []) if w.get("text")), key=lambda w: w["box"][0], default=None
        )
        if first is None:
            continue
        cont = next(
            (
                r
                for r in extra[i + 1]
                if abs(r["box"][1] - first["box"][1]) < first["box"][3] * 0.5
                and abs(r["box"][0] - first["box"][0]) < max(4, first["box"][3] * 0.3)
            ),
            None,
        )
        if cont is None and _URL_PIECE.search(first["text"]):
            cont = {"shown": first["text"], "text": first["text"], "box": list(first["box"])}
            extra[i + 1].append(cont)
        if cont is None:
            continue
        addr = join_address(pieces[0]["text"], cont.get("shown", cont["text"]).strip())
        for r in pieces + [cont]:
            r["text"], r["chain"] = addr, chain
            r.pop("incomplete", None)
            if _ends_open(addr):
                r["incomplete"] = True


def blue_runs(image_path, ocr: dict | None) -> list[dict]:
    """Runs of link-blue words on a page (a reader draws its links blue). The reader's accessibility
    tree can leave links out (Apple Books lists only every other contents entry), so the picture is the
    second source. Returns [{"text", "box"}] in reading order, one per run of consecutive blue words on
    a line; a bare number after a "chapter(s) N" run becomes "chapter M" (as in "chapters 1 - 5")."""
    import numpy as np

    if not ocr or not ocr.get("lines"):
        return []
    with Image.open(image_path) as im:
        a = np.asarray(im.convert("RGB")).astype(np.int16)
    sx = a.shape[1] / float(ocr.get("width") or a.shape[1])
    sy = a.shape[0] / float(ocr.get("height") or a.shape[0])
    runs = []
    for line in ocr["lines"]:
        cur = None
        for w in [w for w in (line.get("words") or []) if w.get("text")]:
            x, y, ww, hh = w["box"]
            reg = a[int(y * sy) : int((y + hh) * sy), int(x * sx) : int((x + ww) * sx)].reshape(-1, 3)
            ink = reg[reg.min(axis=1) < 200]
            blue = len(ink) > 8 and ((ink[:, 2] - ink[:, 0] > 60) & (ink[:, 2] - ink[:, 1] > 60)).mean() >= 0.6
            if blue:
                if cur is None:
                    cur = {"words": [], "box": list(w["box"]), "wboxes": []}
                if cur["words"] and cur["words"][-1].lower() in ("http://", "https://"):
                    cur["words"][-1] += w["text"]  # "https:// example.org": one address
                else:
                    cur["words"].append(w["text"])
                    cur["wboxes"].append(list(w["box"]))
                bx = cur["box"]
                x1, y1 = max(bx[0] + bx[2], x + ww), max(bx[1] + bx[3], y + hh)
                bx[0], bx[1] = min(bx[0], x), min(bx[1], y)
                bx[2], bx[3] = x1 - bx[0], y1 - bx[1]
            elif cur is not None:
                runs.append(cur)
                cur = None
        if cur is not None:
            runs.append(cur)
    _chain_addresses(runs, ocr)
    out, last_chapter_line = [], None
    for r in runs:
        if r.get("address"):
            out.append(
                {
                    "text": r["address"],
                    "shown": " ".join(r["words"]),
                    "box": r["box"],
                    "chain": r["chain"],
                    **({"incomplete": True} if r.get("incomplete") else {}),
                }
            )
            continue
        shown = text = " ".join(r["words"]).strip()
        if len(word_chars(text)) < 2 and not re.fullmatch(r"\d", text):
            continue  # stray blue punctuation
        if _chapter_number(text) is not None:
            last_chapter_line = r["box"][1]
        elif (
            re.fullmatch(r"\d{1,3}", text)
            and last_chapter_line is not None
            and abs(r["box"][1] - last_chapter_line) < r["box"][3]
        ):
            text = f"chapter {text}"  # "chapters 1 - 5": the 5 is chapter 5
        elif re.fullmatch(r"\d{1,3}[.)]?", text):
            continue  # a blue number on its own is a note number: handled elsewhere
        out.append({"text": text, "shown": shown, "box": r["box"]})
    return out


_NUMBER_WORDS = {
    w: n
    for n, w in enumerate(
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
_NUMBER_WORDS.update(
    {
        w: n
        for n, w in enumerate(
            [
                "zeroth",
                "first",
                "second",
                "third",
                "fourth",
                "fifth",
                "sixth",
                "seventh",
                "eighth",
                "ninth",
                "tenth",
                "eleventh",
                "twelfth",
            ]
        )
    }
)


_NOTESISH = re.compile(r"\b(notes?|endnotes|references|sources|bibliography|citations|works cited)\b")


def _chapter_number(text: str) -> int | None:
    """The chapter a phrase names: "chapter 5", "chapters 6", "chapter eight", "the first chapter"."""
    t = _norm_words(text)
    m = re.match(r"^(?:the )?chapters? (\w+)$", t) or re.match(r"^(?:the )?(\w+) chapter$", t)
    if not m:
        return None
    w = m.group(1)
    return int(w) if w.isdigit() else _NUMBER_WORDS.get(w)


_IDX_NUM = re.compile(r"(\d{1,4})(?:\s*[\u2013\u2014-]\s*(\d{1,4}))?")
_IDX_LINE = re.compile(
    r"^(?:[^\d\W].{0,90}?,\s*|\s*)\d{1,4}(?:\s*[\u2013\u2014-]\s*\d{1,4})?(?:\s*,\s*\d{1,4}(?:\s*[\u2013\u2014-]\s*\d{1,4})?)*[.,;]?$"
)


_IDX_SEC = r"(?:[a-z]{1,4}\.?\s?)?\d{1,3}\.\d{1,2}"
_IDX_SEC_LINE = re.compile(r"^[^\d\W].{0,90}?,\s*" + _IDX_SEC + r"(?:\s*,\s*" + _IDX_SEC + r")*[.,;]?$")


def _numbered_page(p: dict) -> bool:
    """Six or more lines ending in numbers ("term, 23, 45-47", or a citation "Bulletin, 140, 1205-1259."),
    of any width: an index, or notes full of citations. Its bare numbers are not note numbers."""
    lines = [ln.get("text", "").strip() for ln in (p.get("ocr") or {}).get("lines", [])]
    return sum(1 for t in lines if _IDX_LINE.match(t) and "," in t or re.match(r"^\d{1,4}(,\s*\d{1,4})+[.,]?$", t)) >= 6


def _index_hits(p: dict) -> tuple[int, int]:
    """(lines shaped "term, 23, 45-47", lines shaped "term, 5.1, 7.1") among a page's narrow lines. An
    index entry is a short line; a note or citation ending in page numbers ("Journal of Examples, 12,
    301-355.") runs the full width of the text."""
    o = p.get("ocr") or {}
    W = float(o.get("width") or 0) or 1e9
    pages_, sections = 0, 0
    for ln in o.get("lines", []):
        t = (ln.get("text") or "").strip()
        if ln.get("box") and ln["box"][2] >= 0.5 * W:
            continue
        if _IDX_LINE.match(t) and "," in t or re.match(r"^\d{1,4}(,\s*\d{1,4})+[.,]?$", t):
            pages_ += 1
        elif _IDX_SEC_LINE.match(t):
            sections += 1
    return pages_, sections


def index_pages(pages: list[dict]) -> set[int]:
    """Pages of a back-of-book index: at least six short lines shaped "term, 23, 45-47" (or a continuation
    line of page numbers), or "term, 5.1, 7.1" in an ebook index that cites sections."""
    found = {i for i, p in enumerate(pages) if sum(_index_hits(p)) >= 6}
    # the index's last page can hold only a line or two ("Zuckerberg, Mark, 8"): a page right after an
    # index page with an entry of its own is still the index
    # (only after the last index page, and only a page that is mostly entries: notes pages full of
    # "Press, 1975), 88." are not the index)
    j = max(found) + 1 if found else len(pages)
    while j < len(pages):
        # (a section's letter and the A-Z bar are part of an index page, not lines against it)
        ls = [
            ln
            for ln in (pages[j].get("ocr") or {}).get("lines", [])
            if (ln.get("text") or "").strip()
            and not re.fullmatch(r"[A-Z]|[A-Z\s|]{15,}", (ln.get("text") or "").strip())
        ]
        hits = sum(_index_hits(pages[j]))
        if not hits or hits < 0.4 * len(ls):
            break
        found.add(j)
        j += 1
    return found


def section_index(p: dict) -> bool:
    """An index page that cites sections ("5.1, 7.1"), not printed pages: its numbers aren't page links."""
    pg, sec = _index_hits(p)
    return sec > pg


def print_page_screens(labels: list) -> dict[int, int]:
    """Printed page number -> index of the screen where that page begins (from the reader's print
    labels, cleaned as for the source text)."""
    from .textexport import print_label_starts

    where = {}
    for i, starts in enumerate(print_label_starts(labels)):
        for x in starts:
            if x.isdigit():
                where.setdefault(int(x), i)
    return where


def index_links(page: dict, where: dict[int, int], screen_words: list | None = None) -> list[dict]:
    """Every page number on an index page as a link to the screen where that printed page begins: a
    range "45-47" gives one link per end, each on its own digits. Numbers that fall outside the book's
    printed pages are left out. With each screen's words, a printed page that runs on past the screen it
    begins on links to the screen that shows the entry's words ("Taylor, Breonna, 10": printed page 10
    begins on the screen labelled 9-10, but her name is on the next one)."""
    out = []
    for line in (page.get("ocr") or {}).get("lines", []):
        t = line.get("text", "").strip()
        if not (_IDX_LINE.match(t) and "," in t or re.match(r"^\d{1,4}(,\s*\d{1,4})+[.,]?$", t)):
            continue
        term = re.split(r",\s*\d", t, maxsplit=1)[0]
        term_words = {w for w in _norm_words(term).split() if len(w) >= 3 and w not in _IDX_STOP}
        for w in line.get("words") or []:
            wt = w.get("text", "")
            if not re.fullmatch(r"\d{1,4}(?:\s*[\u2013\u2014-]\s*\d{1,4})?[.,;]?", wt.strip()):
                continue  # a page number or range on its own, never digits inside a term
            for m in _IDX_NUM.finditer(wt):
                for g in (1, 2):
                    if not m.group(g):
                        continue
                    n = int(m.group(g))
                    a, b = m.start(g), m.end(g)
                    x, y, ww, hh = w["box"]
                    cw = ww / max(1, len(wt))
                    box = [x + a * cw, y, (b - a) * cw, hh]
                    tgt = where.get(n)
                    if tgt is not None and screen_words and term_words:
                        nxt = where.get(n + 1, tgt + 1)
                        span = [j for j in range(tgt, max(tgt, nxt) + 1) if j < len(screen_words)][:3]

                        def score(j):
                            return len(term_words & screen_words[j])  # noqa: B023

                        best = max(span, key=lambda j: (score(j), -j))
                        if score(best) > score(tgt):
                            tgt = best
                    out.append({"text": m.group(g), "box": box, "page": n, "target": tgt})
    return out


_IDX_STOP = {"and", "the", "for", "with", "see", "also", "from", "into", "about", "its", "his", "her", "their"}


def _overlap(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    return inter / max(1.0, min(a[2] * a[3], b[2] * b[3]))


_LABEL = re.compile(
    r"^\s*(figure|worksheet|table|form|exhibit|box)s?\s+((?:\d{1,3}|[IVX]{1,4})(?:\.\d{1,3})?)\b(.*)$", re.I
)


def caption_pages(pages: list[dict]) -> dict:
    """(kind, number) -> (page index, line box) of a numbered item's caption: a line that is just
    "Worksheet 1.1", or "Table 2.1" followed by a capitalised title. A sentence that starts with the label
    ("Figure 1.1 shows ...", "Worksheet 1.1 (Morning Plan ...) is") is a reference, not a caption."""
    out, mid = {}, {}
    for i, p in enumerate(pages):
        ocr = p.get("ocr") or {}
        for line in sorted(
            ocr.get("lines", []) + ocr.get("figure_lines", []), key=lambda ln: (ln.get("box") or [0, 0])[1]
        ):
            m = _LABEL.match(line.get("text") or "")
            if not m or not line.get("box"):
                continue
            rest = m.group(3).strip()
            words = re.findall(r"[A-Za-z][\w'-]*", rest)
            small = {"a", "an", "and", "the", "of", "for", "to", "in", "on", "or", "with", "your", "my", "vs"}
            titled = rest[:1].isupper() and all(w[0].isupper() or w.lower() in small for w in words)
            # "FIGURE 1.1. Rainfall by month ...": a label set in capitals is a caption whatever follows
            shouty = (
                m.group(1).isupper() and len(m.group(1)) > 1 and (not rest or rest[:1] in ".:" or rest[:1].isupper())
            )
            key = (m.group(1).lower(), m.group(2).upper())
            if (not rest or titled or shouty) and key not in out:
                out[key] = (i, list(line["box"]))
            elif re.match(r"\s*[A-Z][a-z]* [a-z]", rest):
                # a caption in sentence case ("Figure 7.2 A map of the garden ..."): used when no
                # title-case caption has the number
                mid.setdefault(key, (i, list(line["box"])))
    for (kind, num), hit in mid.items():
        if (kind, num) not in out and (kind, num.replace(".", "")) not in out:
            out[(kind, num)] = hit
    return out


def label_targets(pending: list, captions: dict) -> None:
    """A reference to a numbered worksheet, figure or table opens its caption's page at the caption, the
    same page included. Also read: a run broken at a line end ("Work-" / "sheet 2.4", "Table" / "2.1") and
    a bare number after a labelled run on the same line ("Worksheets 2.1 - 2.3": the 2.3 is Worksheet 2.3)."""
    last = None  # (page, y, kind) of the previous labelled reference
    k = 0
    while k < len(pending):
        e = pending[k]
        t = (e[2] or "").strip().lstrip("(").rstrip(".,;:)")
        group = [e]
        m = _LABEL.match(t)
        nxt = pending[k + 1] if k + 1 < len(pending) and pending[k + 1][0] == e[0] else None
        if not m and nxt is not None and re.fullmatch(r"[A-Za-z]+-?", t):
            joined = (t[:-1] if t.endswith("-") else t + " ") + (nxt[2] or "").strip().lstrip("(").rstrip(".,;:)")
            m = _LABEL.match(joined)
            if m:
                group.append(nxt)
        kind = num = None
        if m:
            kind, num = m.group(1).lower(), m.group(2).upper()
        elif (
            re.fullmatch(r"\d{1,3}\.\d{1,3}", t)
            and last
            and last[0] == e[0]
            and abs(e[1][1] - last[1]) < 3 * max(e[1][3], 1)
        ):
            kind, num = last[2], t
        if kind:
            last = (e[0], e[1][1], kind)
            # OCR drops the dot now and then ("Figure 71" for Figure 7.1)
            hit = captions.get((kind, num)) or captions.get((kind, num.replace(".", "")))
            if hit and not (hit[0] == e[0] and _overlap(e[1], hit[1]) > 0.3):
                for g in group:
                    g[3] = ("page", hit[0], hit[1][1])
        k += len(group)


def _address_text(text: str, box, lines: list) -> str:
    """A link's text as an address when it is one in brackets or with the sentence's stop ("(www.doodle.com)",
    "Donorschoose.org."); but not the second half of an address broken at a line end ("Slovelan-" /
    "guages.com."), which on its own names another site. Otherwise the text as it was."""
    if _URL.match(text or "") or not bare_address(text):
        return text
    at = [
        ln
        for ln in lines
        if ln.get("box")
        and min(ln["box"][1] + ln["box"][3], box[1] + box[3]) - max(ln["box"][1], box[1]) > 0.5 * box[3]
    ]
    own = min(at, key=lambda ln: abs(ln["box"][1] - box[1])) if at else None
    if own is not None and box[0] <= own["box"][0] + own["box"][3]:
        above = [ln for ln in lines if ln.get("box") and ln["box"][1] < own["box"][1] - 0.5 * own["box"][3]]
        prev = max(above, key=lambda ln: ln["box"][1]) if above else None
        if prev is not None and (prev.get("text") or "").rstrip().endswith("-"):
            return text
    return bare_address(text)


def index_letter_pages(pages: list[dict], index: set) -> dict[str, int]:
    """Where each letter's section of an index begins: its heading (the letter on a line of its own) or,
    with no heading ("A" opens straight onto "abortion, 13"), the first page between the neighbouring
    headed letters' pages with an entry that starts with it."""
    order = sorted(index)
    if not order:
        return {}
    texts = {j: [(ln.get("text") or "").strip() for ln in (pages[j].get("ocr") or {}).get("lines", [])] for j in order}
    # main entries only: a sub-entry is indented ("iPhone, 23" / "    Jobs's resistance to, 29-31")
    mains = {}
    for j in order:
        ls = [ln for ln in (pages[j].get("ocr") or {}).get("lines", []) if ln.get("box")]
        margin = min((ln["box"][0] for ln in ls if _IDX_LINE.match((ln.get("text") or "").strip())), default=0)
        mains[j] = [(ln.get("text") or "").strip() for ln in ls if ln["box"][0] <= margin + 0.6 * ln["box"][3]]
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    head = {}
    for c in letters:
        j = next((j for j in order if c in texts[j]), None)
        if j is not None and (not head or j >= max(head.values())):
            head[c] = j
    out = dict(head)
    for k, c in enumerate(letters):
        if c in out:
            continue
        lo = max([head[x] for x in letters[:k] if x in head], default=order[0])
        hi = min([head[x] for x in letters[k + 1 :] if x in head], default=order[-1])
        j = next(
            (j for j in order if lo <= j <= hi and any(_IDX_LINE.match(t) and t[:1].upper() == c for t in mains[j])),
            None,
        )
        if j is not None:
            out[c] = j
    return out


# the name (/NM) on links made over printed addresses: they are not among the reader's links that
# verify_links counts page by page
PRINTED_LINK_NAME = "bookcap:printed-address"


def link_printed_addresses(pdf, pages: list[dict]) -> int:
    """Web links over addresses printed as plain text ("(www.example.com)", "http://www.example.edu/...")
    that the reader didn't make links. An address broken at a line end ("www.example-" / "site.com/notes")
    is joined with the start of the next line and both pieces link to it. Names written as addresses
    without a scheme, "www." or a path ("Amazon.com", "Authorize.Net") stay plain text, as the book has
    them; so do words on pictures. Returns how many links it added."""
    added = 0
    for i, p in enumerate(pages):
        ocr = p.get("ocr") or {}
        lines = [lin for lin in ocr.get("lines", []) if lin.get("words")]
        if not lines:
            continue
        pg = pdf.pages[i]
        mb = [float(v) for v in pg.MediaBox]
        iw, ih = float(ocr.get("width") or 0), float(ocr.get("height") or 0)
        if not iw:
            with Image.open(p["image"]) as im:
                iw, ih = im.size
        sx, sy, ph = mb[2] / iw, mb[3] / ih, mb[3]
        old = list(pg.obj.get("/Annots") or [])
        rects = [[float(v) for v in a.Rect] for a in old if a.get("/Subtype") == pikepdf.Name.Link]

        def linked(box):
            cx, cy = (box[0] + box[2] / 2) * sx, ph - (box[1] + box[3] / 2) * sy  # noqa: B023
            return any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in rects)  # noqa: B023

        def sub_box(w, start, end):
            t = w.get("text") or ""
            x, y, bw, bh = w["box"]
            n = max(1, len(t))
            return [x + bw * start / n, y, bw * (end - start) / n, bh]

        new, used = [], set()
        for li, ln in enumerate(lines):
            ws = ln["words"]
            for wi, w in enumerate(ws):
                if (li, wi) in used or not w.get("box"):
                    continue
                t = w.get("text") or ""
                m = _ADDR_IN.search(t)
                if not m or linked(w["box"]):
                    continue
                addr, pieces = m.group(0), [sub_box(w, m.start(), m.end())]
                # the second half of an address broken at a hyphen whose first half isn't one on its own
                # ("(see Ama-" / "zon.com/webservices)"): join them; when that first half is already a
                # link, this half is part of it and is left alone
                if wi == 0 and m.start() == 0 and li and lines[li - 1]["words"]:
                    pw_ = lines[li - 1]["words"][-1]
                    head = re.search(r"[A-Za-z0-9.-]+-$", pw_.get("text") or "")
                    if head and pw_.get("box"):
                        if linked(pw_["box"]):
                            continue
                        addr = head.group(0)[:-1] + addr
                        pt = pw_.get("text") or ""
                        pieces.insert(0, sub_box(pw_, head.start(), len(pt)))
                # the address goes on in the next word on the line ("...item_id" "=1234&folder_id=5678")
                k = wi
                while (
                    k + 1 < len(ws)
                    and m.end() == len(t)
                    and ws[k + 1].get("box")
                    and (
                        re.match(r"^[=&?#/]", ws[k + 1].get("text") or "")
                        or addr[-1:] in "=&?#/"
                        and re.match(r"^[\w.~%-]", ws[k + 1].get("text") or "")
                        and "?" in addr
                    )
                ):
                    k += 1
                    more = re.match(r"[^\s\u2014\u2013()\[\]{}<>\"\u201c\u201d]+", ws[k]["text"]).group(0)
                    addr += more
                    pieces.append(sub_box(ws[k], 0, len(more)))
                    used.add((li, k))
                    t = ws[k]["text"]
                    m = re.match(r".*", more)
                    if len(more) < len(t):
                        break
                # broken at the line's end: the next line's first word finishes it (also after a "/": "...site/"
                # / "newsweek/")
                last = k == len(ws) - 1
                nxt = (
                    (lines[li + 1]["words"][0].get("text") or "")
                    if li + 1 < len(lines) and lines[li + 1]["words"]
                    else ""
                )
                if last and nxt and (addr.endswith("-") or _address_goes_on(addr, nxt)):
                    nw = lines[li + 1]["words"][0]
                    tail = re.match(r"[^\s\u2014\u2013()\[\]{}<>\"\u201c\u201d]+", nw.get("text") or "")
                    if tail and nw.get("box") and not linked(nw["box"]):
                        addr = join_address(addr, tail.group(0))
                        pieces.append(sub_box(nw, 0, tail.end()))
                        used.add((li + 1, 0))
                url = _printed_url(addr)
                if not url:
                    continue
                for b in pieces:
                    a = pikepdf.Dictionary(
                        Type=pikepdf.Name.Annot,
                        Subtype=pikepdf.Name.Link,
                        Rect=_rect(b, sx, sy, ph),
                        Border=[0, 0, 0],
                        A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String(url)),
                        NM=pikepdf.String(PRINTED_LINK_NAME),
                    )
                    new.append(pdf.make_indirect(a))
                added += 1
        if new:
            pg.obj.Annots = pikepdf.Array(old + new)
    return added


def add_links(pdf, pages: list[dict]) -> dict | None:  # noqa: C901
    """Link annotations for the links recorded on each page, placed on the OCR words they cover.
    Numbered links are notes: each is paired with its in-text reference (which a reader like Apple
    Books does not expose as a link) and the two are linked both ways."""
    if not any(p.get("links") for p in pages):
        return None
    page_lines = []
    body_lines = []  # the page's own text lines only (no words read off a picture)
    page_tops = []  # the top of each page read as one run ("2 from harbours to hilltops the story ...")
    heads_top = []  # each page's first three lines, normalised: where a heading that opens the page sits
    top_spans = []  # per page: (prefix cut from page_tops, [(start, end, full-width)] of its lines)
    geo = []
    for p in pages:
        ocr = p.get("ocr") or {}
        # what a page shows, for finding where a link goes: its picture text counts (a title page that
        # is an image is still the title page), though it is not part of the searchable text
        shown = sorted(
            ocr.get("lines", []) + ocr.get("figure_lines", []), key=lambda lin: (lin.get("box") or [0, 0])[1]
        )
        keys = {_norm_words(ln.get("text", "")) for ln in shown}
        # a heading broken across lines with a hyphen ("CHAP-" / "TER 1") also reads as one line
        for a in shown:
            ta = (a.get("text") or "").strip()
            if not (ta.endswith("-") and len(ta) > 1 and ta[-2].isalpha() and a.get("box")):
                continue
            ax, ay, aw, ah = a["box"]
            below = [
                b
                for b in shown
                if b.get("box") and ay + ah * 0.5 < b["box"][1] < ay + ah * 2.5 and _under(ax, aw, b["box"])
            ]
            if below:
                b = min(below, key=lambda lin: lin["box"][1])
                keys.add(_norm_words(ta[:-1] + (b.get("text") or "").strip()))
        # a heading with a note number stuck on ("A. AUTHOR PROCESSING RULES90") also reads without it
        keys |= {re.sub(r"(?<=[a-z])\d{1,3}$", "", k) for k in keys}
        page_lines.append(keys)
        body_lines.append({_norm_words(ln.get("text", "")) for ln in ocr.get("lines", [])})
        tops3 = {_norm_words(ln.get("text", "")) for ln in shown[:3]}
        for a in shown[:4]:  # a heading broken with a hyphen near the top ("CHAP-" / "TER 5")
            ta = (a.get("text") or "").strip()
            if ta.endswith("-") and len(ta) > 1 and ta[-2].isalpha() and a.get("box"):
                ax, ay, aw, ah = a["box"]
                below = [
                    b
                    for b in shown[:6]
                    if b.get("box") and ay + ah * 0.5 < b["box"][1] < ay + ah * 2.5 and _under(ax, aw, b["box"])
                ]
                if below:
                    tops3.add(_norm_words(ta[:-1] + (min(below, key=lambda lin: lin["box"][1]).get("text") or "")))
        heads_top.append(tops3)
        run, runw, skip = [], [], set()
        body_w = max((lin["box"][2] for lin in shown if lin.get("box")), default=1e9)
        for a in shown[:6]:
            if id(a) in skip:
                continue
            ta = (a.get("text") or "").strip()
            if ta.endswith("-") and len(ta) > 1 and ta[-2].isalpha() and a.get("box"):
                ax, ay, aw, ah = a["box"]
                below = [
                    b
                    for b in shown[:8]
                    if b.get("box") and ay + ah * 0.5 < b["box"][1] < ay + ah * 2.5 and _under(ax, aw, b["box"])
                ]
                if below:
                    b = min(below, key=lambda lin: lin["box"][1])
                    skip.add(id(b))
                    ta = ta[:-1] + (b.get("text") or "").strip()
            run.append(_norm_words(ta))
            # a full-width line in mixed case: the first line of a paragraph, not a display heading
            runw.append(
                bool(a.get("box"))
                and a["box"][2] >= max(0.8 * body_w, 0.5 * float(ocr.get("width") or 0))
                and bool(re.search(r"[a-z]{3}", ta))
            )
        whole_run = " ".join(run).strip()
        page_tops.append(re.sub(r"^(chapter|part|section)\s+", "", whole_run))
        # where each line of that run sits in it, and whether it is full-width body type
        spans, pos = [], 0
        for t_, w_ in zip(run, runw, strict=False):
            if t_:
                spans.append((pos, pos + len(t_), w_))
                pos += len(t_) + 1
        top_spans.append((len(whole_run) - len(page_tops[-1]), spans))
    screen_words = [
        set(_norm_words(" ".join(lin.get("text", "") for lin in (p.get("ocr") or {}).get("lines", []))).split())
        for p in pages
    ]
    for i, p in enumerate(pages):
        mb = [float(v) for v in pdf.pages[i].MediaBox]
        ocr = p.get("ocr") or {}
        iw, ih = float(ocr.get("width") or 0), float(ocr.get("height") or 0)
        if not iw:
            with Image.open(p["image"]) as im:
                iw, ih = im.size
        geo.append((mb[2] / iw, mb[3] / ih, mb[3]))
    web = internal = 0
    unresolved: list[str] = []
    unplaced: list[str] = []
    placed: list[dict] = []
    annots: dict[int, list] = {}
    notes: list[dict] = []
    backs: list = []  # (page, box, line) of each "GO TO NOTE REFERENCE IN TEXT" / "[>]"

    def add(i, box, text, tgt, dest_y=None, meaning=None, kind=None):
        nonlocal web, internal, web_incomplete
        if (
            tgt[0] == "uri"
            and re.match(r"^https?://", tgt[1])
            and (tgt[1].rstrip(".").endswith("-") or "." not in re.match(r"^https?://([^/]*)", tgt[1]).group(1))
        ):
            # an address the book itself prints broken ("...publication-autism-.", "https://youtube/..."): it can't open
            # anything, so it stays plain text rather than a link to a page that doesn't exist
            web_incomplete += 1
            return
        sx, sy, ph = geo[i]
        a = pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Link, Rect=_rect(box, sx, sy, ph), Border=[0, 0, 0]
        )
        if tgt[0] == "uri":
            a.A = pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String(tgt[1]))
            web += 1
        else:
            j = tgt[1]
            if dest_y is None:
                a.Dest = pikepdf.Array([pdf.pages[j].obj, pikepdf.Name.Fit])
            else:
                _, tsy, tph = geo[j]
                a.Dest = pikepdf.Array(
                    [pdf.pages[j].obj, pikepdf.Name.XYZ, None, round(tph - max(0, dest_y - 20) * tsy, 2), None]
                )
            internal += 1
        annots.setdefault(i, []).append(a)
        figs = (pages[i].get("ocr") or {}).get("figure_lines", [])
        over_pic = any(fl.get("box") and _overlap(box, fl["box"]) > 0.5 for fl in figs)
        placed.append(
            {
                "page": i + 1,
                "text": text,
                "target": tgt[1] if tgt[0] == "uri" else tgt[1] + 1,
                **({"meaning": meaning} if meaning and meaning != text else {}),
                **({"over_picture": True} if over_pic else {}),
                **({"kind": kind} if kind else {}),
            }
        )

    # contents pages: pages carrying many links (the contents, a list of chapters)
    # links the reader didn't report but drew in link blue
    extra: dict[int, list] = {}
    if any(p.get("links") for p in pages):
        for i, p in enumerate(pages):
            try:
                extra[i] = blue_runs(p["image"], p.get("ocr"))
            except Exception:
                logger.debug("could not measure link colour on page %s", i, exc_info=True)
                extra[i] = []
        continue_across_pages(extra, {i: p.get("ocr") for i, p in enumerate(pages)})
    index = index_pages(pages)
    _letters: dict = {}

    def letter_pages(ix):
        if not _letters and ix:
            _letters.update(index_letter_pages(pages, ix))
        return _letters

    numbered = index | {i for i, p in enumerate(pages) if _numbered_page(p)}

    def _entry_like(t: str) -> bool:
        # a contents entry, not a note number, a "see Worksheet 2.1" / "chapter 5" reference or an address
        t = (t or "").strip()
        if t.lower() in ("image", "picture", "graphic", "logo"):
            return False  # an image's link (the reader names it "image"), not an entry
        return not (
            _NOTE_NUM.match(t)
            or _LABEL.match(t)
            or _chapter_number(t.rstrip(".,;:)")) is not None
            or re.fullmatch(r"[\d.,;:()\s\u2013-]+", t)
            or _URL.match(t)
            or _EMAIL.match(t)
        )

    # the notes section: from a page headed "Notes" through the run of pages of numbered notes after it
    def _numbered(j) -> bool:
        ts = [(lin.get("text") or "").strip() for lin in ((pages[j].get("ocr") or {}).get("lines") or [])]
        c = sum(1 for t in ts if re.match(r"^\d{1,3}[.)]?\s+\S", t))
        return c >= 3 and c >= 0.2 * len(ts)

    notes_zone: set = set()
    j = 0
    while j < len(pages):
        if page_lines[j] & {"notes", "endnotes"} and _numbered(j):
            while j < len(pages) and _numbered(j):
                notes_zone.add(j)
                j += 1
        j += 1

    def _split_hits(key: str, exclude: int) -> list[int]:
        """Pages whose chapter opener prints the number and the title on separate lines ("CHAPTER 6" /
        "Tides, the Moon…") for an entry that names both ("Chapter 6: Tides, the Moon…"): the entry read
        without the word "chapter" against the top of the page as one run, or by its title alone when the
        opener's big numeral wasn't read; "Chapter 9 Further Steps" also matches a page whose heading
        is exactly "Chapter 9"."""
        bare = re.sub(r"^(chapter|part|section)\s+", "", key)

        def display(j, m, skip=0):
            # the heading's lines are display lines, not the full-width first line of a paragraph that
            # happens to start with the title ("1. LEAVE THE HARBOUR. We'll look at ...")
            cut, spans = top_spans[j]
            cut += skip
            end = cut + len(m)
            # rejected when the title starts and ends inside one such line ("1. LEAVE THE
            # HARBOUR. We'll look at the long road ..."); a subtitle under a display heading,
            # cut short by the contents entry's wrap, is fine
            return not any(w and s0 <= cut + 1 and end < e0 - 8 for s0, e0, w in spans)

        if bare == key:
            # "INTRODUCTION | The Quiet Valley" over "INTRODUCTION" / "The Quiet Valley"
            found = [
                j
                for j, t in enumerate(page_tops)
                if j != exclude
                and len(key.split()) >= 3
                and key not in page_lines[j]
                and t.startswith(key)
                and display(j, key)
            ]
            if not found and len(key.split()) >= 3 and not re.match(r"\d", key):
                # an opener that prints its number over the title ("1" / "First Steps and Missteps" /
                # "HOW TO BEGIN ...") for an entry without it (the contents shows the number as a picture)
                for j, t in enumerate(page_tops):
                    m = re.match(r"\d{1,3} ", t)
                    if j != exclude and m and t[m.end() :].startswith(key) and display(j, key, m.end()):
                        found.append(j)
            return found
        title = re.sub(r"^\d{1,3}\s+", "", bare)
        tops = [
            j
            for j, t in enumerate(page_tops)
            if j != exclude
            and (
                (len(bare.split()) >= 3 and t.startswith(bare) and display(j, bare))
                or (title != bare and len(title.split()) >= 2 and t.startswith(title) and display(j, title))
            )
        ]
        # "Chapter 9 Further Steps" / "Chapter Three: Harbour" also match a page headed "Chapter 9" /
        # "CHAPTER THREE"
        mnum = re.match(r"chapter (\d{1,3}|[a-z]+)\b", key)
        if mnum and not mnum.group(1).isdigit() and mnum.group(1) not in _NUMBER_WORDS:
            mnum = None
        numbered = (
            [j for j, lines in enumerate(page_lines) if j != exclude and f"chapter {mnum.group(1)}" in lines]
            if mnum and key != mnum.group(0)
            else []
        )
        rest = key[len(mnum.group(0)) :].strip() if mnum else ""
        if not tops and not numbered and len(rest.split()) >= 2:
            # a display opener OCR broke up ("CHAP" / "TER ELEVEN" above "CHESAPEAKE BEACH"): the number
            # among the first words of the page's top, then the title within two more words
            split_open = re.compile(rf"^(?:[a-z]+ ){{0,3}}{mnum.group(1)}(?: [a-z]+){{0,2}} {re.escape(rest)}\b")
            numbered = [j for j, t in enumerate(page_tops) if j != exclude and split_open.match(t)]
        return tops + numbered

    def _names_headings(i, texts) -> bool:
        """A contents page's entries name headings found elsewhere in the book; a list of the author's
        other books (titles found nowhere else) is not a contents page."""
        keys = [_norm_words(t) for t in texts if _entry_like(t)]

        # (a split opener counts only for an entry set as a line of its own, as a contents entry is; a page
        # of running text with references in it, "(Step 6: Rest)", is not a contents page)
        def own_line(k):
            return any(
                lin == k or lin.startswith(k) or (len(lin.split()) >= 3 and k.startswith(lin)) for lin in page_lines[i]
            )

        found = sum(
            1
            for k in keys
            if len(k) >= 3 and (_line_hits(k, page_lines, i, fuzzy=True) or (own_line(k) and _split_hits(k, i)))
        )
        return found >= 2 and found >= 0.25 * len(keys)

    hubs = {
        i
        for i, p in enumerate(pages)
        if i not in numbered
        and max(
            sum(1 for ln in (p.get("links") or []) if _entry_like(ln.get("text"))),
            sum(1 for r in extra.get(i, []) if _entry_like(r["text"])),
        )
        >= 5
        and (
            _names_headings(i, [ln.get("text", "") for ln in (p.get("links") or [])])
            or _names_headings(i, [r["text"] for r in extra.get(i, [])])
        )
    }
    where = print_page_screens([p.get("print_label") for p in pages]) if index else {}
    index_unlinked = 0
    web_incomplete = 0
    pending: list[list] = []  # [page, box, text, target or None] in reading order
    for i, p in enumerate(pages):
        ocr = p.get("ocr") or {}
        lines = ocr.get("lines", [])
        for ln in p.get("links") or []:
            snapped = snap_link(ln, ocr)
            if not snapped and _BACK_LINK.match(ln.get("text", "")) and lines:
                # a bare "[>]" (no words to match): the marker opening the line at the reported height
                y0 = ln["box"][1] + ln["box"][3] / 2
                near = [
                    lin
                    for lin in lines
                    if lin.get("box")
                    and abs(lin["box"][1] + lin["box"][3] / 2 - y0) < max(ln["box"][3], 30)
                    and re.match(r"\s*[\[(]?\s*[>»]", lin.get("text") or "")
                ]
                if near:
                    l0 = min(near, key=lambda lin: abs(lin["box"][1] + lin["box"][3] / 2 - y0))
                    w0 = (l0.get("words") or [{"box": l0["box"]}])[0]
                    snapped = (list(w0["box"]), (w0.get("text") or ""))
            if not snapped and re.fullmatch(r"[A-Z]", (ln.get("text") or "").strip()) and lines:
                # an index's A-Z bar, which OCR reads as one run of capitals ("ABCDEFGHIIKL..."): each
                # letter's place along the bar, the letters evenly spaced
                y0 = ln["box"][1] + ln["box"][3] / 2
                bar = [
                    lin
                    for lin in lines
                    if lin.get("box")
                    and abs(lin["box"][1] + lin["box"][3] / 2 - y0) < max(ln["box"][3], 30)
                    and re.fullmatch(r"[A-Z\s|]{15,}", (lin.get("text") or "").strip())
                ]
                if bar:
                    bx, by, bw, bh = bar[0]["box"]
                    k = ord(ln["text"].strip()) - ord("A")
                    snapped = ([bx + bw * k / 26, by, bw / 26, bh], ln["text"].strip())
            if not snapped and not (ln.get("text") or "").strip() and lines and ln.get("box"):
                # a link the reader reported with no text (a contents entry known only by its address,
                # "...chapter9.xhtml"): the first line that starts inside its frame, read from the page
                x, y, w, h = ln["box"]
                inside = [
                    lin
                    for lin in lines
                    if lin.get("box")
                    and y - 0.3 * lin["box"][3] <= lin["box"][1] <= y + h - 0.5 * lin["box"][3]
                    and x - 2 * lin["box"][3] <= lin["box"][0] <= x + w
                ]
                if inside:
                    l0 = min(
                        inside, key=lambda lin: (round(lin["box"][1] / max(1.0, 0.5 * lin["box"][3])), lin["box"][0])
                    )
                    snapped = (list(l0["box"]), l0.get("text") or "")
                    ln = {**ln, "text": l0.get("text") or ""}
            if not snapped:
                unplaced.append(ln.get("text", "")[:60])
                continue
            box, ocr_text = snapped
            text = ln.get("text", "")
            if text.strip().lower() in ("image", "picture", "graphic", "logo"):
                continue  # a picture's link: no words to sit on, no title to find
            if re.fullmatch(r"[A-Z]", text.strip()) and index and (i in index or i + 1 in index):
                # a letter of the index's A-Z bar: the index page where that letter's section begins (its
                # heading, the letter on a line of its own); a letter with no section is left unlinked
                sec = letter_pages(index).get(text.strip())
                if sec == i:
                    continue  # (that letter's section starts on this page: nowhere to go)
                pending.append([i, box, text, ("page", sec) if sec is not None else None, text])
                continue
            if i in numbered and re.fullmatch(r"[\d\u2013\u2014,\s-]+", text.strip()):
                continue  # index page numbers: linked below from the page itself
            if _BACK_LINK.match(text):
                # a note's way back to the text, keyed by a phrase of it, not a number: placed below
                li = min(range(len(lines)), key=lambda k: abs(lines[k]["box"][1] - box[1])) if lines else 0
                backs.append((i, box, li, text))
                continue
            if _NOTE_NUM.match(text.strip().rstrip(".")):
                # a note's number ("14", or "14." as a footnote prints it): paired with its reference below
                li = min(range(len(lines)), key=lambda k: abs(lines[k]["box"][1] - box[1])) if lines else 0
                notes.append(
                    {
                        "page": i,
                        "line": li,
                        "n": int(text.strip().rstrip(".")),
                        "box": box,
                        "dot": text.strip().endswith("."),
                        "text": text,
                    }
                )
                continue
            text = _address_text(text, box, lines)
            if _URL.match(text) and ocr_text.lower().startswith(text.lower()) and len(ocr_text) > len(text):
                text = text + ocr_text[len(text) :]  # the reader cut the address short
            cont = None
            if _URL.match(text) and text.endswith("-"):
                # an address broken across two lines ("www.10ofthose.-" / "com"): join the next line's
                # first word, drop the line-break hyphen, and link both pieces to the whole address
                below = sorted(
                    (lin for lin in lines if lin["box"][1] > box[1] + box[3] * 0.5), key=lambda lin: lin["box"][1]
                )
                if below and below[0].get("words"):
                    w0 = below[0]["words"][0]
                    text = text[:-1] + w0["text"]
                    cont = (list(w0["box"]), w0["text"])
            shown = ln.get("text", "")
            tgt = link_target(text, ln.get("url", ""), i, page_lines, hubs)
            if (
                tgt
                and tgt[0] == "page"
                and tgt[1] not in hubs
                and i not in hubs
                and box[1] < 0.25 * float(ocr.get("height") or 1e9)
                and _norm_words(text) in page_lines[i]
                and not page_lines[i] & {"contents", "table of contents"}
            ):
                tgt = None  # a chapter heading's own link goes back to the contents; none found: no guess
            pending.append([i, box, text, tgt, shown])
            if cont:
                pending.append([i, cont[0], text, tgt, cont[1]])
        # blue runs the reader didn't report, in their place among the page's links (reading order)
        taken = (
            [e[1] for e in pending if e[0] == i]
            + [n["box"] for n in notes if n["page"] == i]
            + [b[1] for b in backs if b[0] == i]
        )
        if i in index and p.get("print_edition", True) and not section_index(p):
            # an index: every page number links to the screen where that printed page begins (only with
            # print-edition page numbers: an index cites printed pages, which a book without them can't place)
            for L in index_links(p, where, screen_words):
                if L["target"] is None:
                    index_unlinked += 1
                    continue
                pending.append([i, L["box"], L["text"], ("page", L["target"]), L["text"]])
                taken.append(L["box"])
        for run in extra.get(i, []):
            if run.get("incomplete"):
                web_incomplete += 1
                continue  # half an address: plain text, not a wrong link
            if i in numbered and re.fullmatch(r"[\d\u2013\u2014,\s.-]+", run["text"].strip()):
                continue
            if any(_overlap(run["box"], b) > 0.3 for b in taken):
                continue
            n = _chapter_number(run["text"])
            text = (
                f"chapter {n}"
                if n is not None
                else _address_text(run["text"], run["box"], (p.get("ocr") or {}).get("lines", []))
            )
            pending.append(
                [i, run["box"], text, link_target(text, "", i, page_lines, hubs), run.get("shown", run["text"])]
            )
            taken.append(run["box"])
        # On a contents page every entry is a link, whether or not the reader reported it or drew it blue:
        # a line that matches a heading elsewhere, or names a usual front- or back-matter part.
        if i in hubs:
            for line in (p.get("ocr") or {}).get("lines", []):
                key = _norm_words(line.get("text", ""))
                # a link that is only a word of an entry line ("Stampede" of "Chapter Seventeen: The
                # Stampede Trail", the rest not drawn or reported as a link) stands for the whole entry
                lx, ly, lw, lh = line["box"]
                frags = [
                    e
                    for e in pending
                    if e[0] == i and _overlap(line["box"], e[1]) > 0.6 and e[1][2] < 0.6 * lw and e[1][0] > lx + lh
                ]
                if (
                    frags
                    and re.match(r"\s*(chapter|part|book|section|\d{1,3}[.:\s])", line.get("text") or "", re.I)
                    and not any(e[1][0] <= lx + lh and _overlap(line["box"], e[1]) > 0.3 for e in pending if e[0] == i)
                ):
                    for e in frags:
                        pending.remove(e)
                        taken[:] = [b for b in taken if b is not e[1]]
                lt = (line.get("text") or "").strip()
                if (
                    len(key) < 3
                    or key in ("contents", "table of contents")
                    or any(_overlap(line["box"], b) > 0.3 for b in taken)
                ):
                    continue
                if (lt.endswith("-") and not _URL.match(lt)) or lt[:1].islower():
                    continue  # a line of running prose (an epigraph printed on the contents page)
                hits_l = [
                    j for j in _line_hits(key, page_lines, i, fuzzy=True) if len(page_lines[j] & page_lines[i]) < 3
                ]  # the same ad or notice printed twice
                if (
                    any(j not in hubs for j in hits_l)
                    or _MATTER.match(key)
                    or any(j not in hubs for j in _split_hits(key, i))
                ):
                    pending.append([i, list(line["box"]), line["text"], None, line["text"]])
                    taken.append(line["box"])
        pending[-len(pending) :] = sorted(pending, key=lambda e: (e[0], e[1][1], e[1][0]))
    # Contents entries come in reading order: each one points to the first matching page after the
    # previous entry's target (a repeated title like "Interlude" gets the right one), never to a contents
    # page. An entry with no matching heading ("Cover", "Copyright") points between its neighbours:
    # "Cover" before the first one is the first page; a single page between the neighbours is the entry's
    # page; else the one page in that range whose text has the entry.
    for e in pending:
        if e[0] in hubs and e[3] is None and (_URL.match((e[2] or "").strip()) or _EMAIL.match((e[2] or "").strip())):
            e[3] = link_target(e[2], "", e[0], page_lines, hubs)  # an address on a contents page is a web link
    # every contents entry, however it was found (a reader link, a blue run the reader didn't report):
    # the chapter's own opener before a later page that prints the entry's words on one line
    for k in range(len(pending)):
        pending[k][3] = _earlier_opener(pending[k][2] or "", pending[k][3], pending[k][0], hubs, heads_top)
        if (
            pending[k][0] in hubs
            and _norm_words(pending[k][2] or "") in ("contents", "table of contents")
            and _norm_words(pending[k][2] or "") in heads_top[pending[k][0]]
        ):
            pending[k][3] = ("page", pending[k][0])  # the contents' own entry: this page
    on_hub = [k for k, e in enumerate(pending) if e[0] in hubs and (e[3] is None or e[3][0] == "page")]
    # Contents pages next to each other are one contents. A menu further on that the contents links to
    # (a P.S. section's own list) is a contents of its own, with its own reading order; any other page of
    # many links further on (notes pages, a list of the author's books) keeps the order it follows.
    run_of = {}
    for h in sorted(hubs):
        run_of[h] = run_of.get(h - 1, h)
    main_run = run_of[pending[on_hub[0]][0]] if on_hub else None
    menus: set = set()
    # a page's heading: its first two lines, picture text included
    heads = {}
    for h in hubs:
        _o = pages[h].get("ocr") or {}
        top2 = sorted(
            (_o.get("lines") or []) + (_o.get("figure_lines") or []), key=lambda lin: (lin.get("box") or [0, 0])[1]
        )[:2]
        heads[h] = {_norm_words(lin.get("text", "")) for lin in top2}
    prev_t = None
    outer_t = None
    entry_hits = {}
    entry_top = {}  # whether an entry's hits are pages that open with it (not mentions further down)
    for k in on_hub:
        key = _norm_words(pending[k][2])
        hits = []
        if len(key) >= 3:
            exact = _line_hits(key, page_lines, pending[k][0], fuzzy=False)
            close = [
                j
                for j, lines in enumerate(page_lines)
                if j != pending[k][0] and len(key) >= 8 and any(_close(key, ln) for ln in lines)
            ]
            hits = sorted({j for j in exact + close + _split_hits(key, pending[k][0]) if j not in hubs})
            main = run_of[pending[k][0]] == main_run  # (the book's contents, not a page of note marks)
            if (main or len(key.split()) >= 3) and not _NOTESISH.search(key):
                # the notes repeat the chapter titles as their own headings ("Chapter 3: The Untruth of
                # ..."; "Epigraph"): a contents entry opens the chapter, never its notes
                hits = [j for j in hits if j not in notes_zone]
            # a page that opens with the heading beats one that names it further down (an introduction's
            # overview "Part I. Life by the Harbour: ..." mid-page, a diagram's label "FEARS/WORRIES")
            split = set(_split_hits(key, pending[k][0]))
            at_top = [j for j in hits if j in split or key in heads_top[j] or any(_close(key, h) for h in heads_top[j])]
            if at_top and main:
                hits = at_top
            elif main:
                # a heading set in the text beats the same words as a label in a diagram ("FEARS/WORRIES"
                # in the eight-factor chart, then as the section's heading two pages on)
                body = [j for j in hits if key in body_lines[j] or any(_close(key, ln) for ln in body_lines[j])]
                if body:
                    hits = body
            entry_top[k] = bool(at_top) and main
            if not hits and run_of[pending[k][0]] == main_run:
                # the contents entry's page is itself a list of links ("Also by A. Author", titles that
                # link to a store; a P.S. section's menu): still the entry's page
                hits = sorted({j for j in exact if j in hubs and run_of[j] != main_run and key in heads[j]})
        entry_hits[k] = hits
    for pos, k in enumerate(on_hub):
        if pos and run_of[pending[k][0]] != run_of[pending[on_hub[pos - 1]][0]]:
            if run_of[pending[k][0]] in menus:
                if run_of[pending[on_hub[pos - 1]][0]] not in menus:
                    outer_t = prev_t
                prev_t = None  # a menu the contents links to starts its own order
            elif run_of[pending[on_hub[pos - 1]][0]] in menus:
                prev_t = outer_t  # after the menu, the order it interrupted goes on
        hits = entry_hits[k]
        # the same page as the previous entry is allowed (a chapter number and its title both link there)
        later = [j for j in hits if prev_t is None or j >= prev_t]
        if later:
            # an entry whose match jumps past where the next entry can go is the odd one out (the second
            # line of a long title matching some later heading): leave it unlinked, keep the order
            nxt = next(
                (entry_hits[q] for q in on_hub[pos + 1 :] if entry_hits[q] and pending[q][0] == pending[k][0]), []
            )  # the next entry on the same contents page
            nq = next((q for q in on_hub[pos + 1 :] if entry_hits[q] and pending[q][0] == pending[k][0]), None)
            if nq is not None and entry_top.get(k) and not entry_top.get(nq):
                nxt = []  # a mention further down a page doesn't outweigh a page that opens with the entry
            if any((prev_t is None or h >= prev_t) and h < later[0] for h in nxt):
                later = []
        pending[k][3] = ("page", later[0]) if later else None
        if pending[k][3]:
            prev_t = later[0]
            r = run_of.get(later[0])
            if (
                r is not None
                and run_of[pending[k][0]] == main_run
                and r != main_run
                and sum(1 for h in hubs if run_of[h] == r) <= 2
            ):
                menus.add(r)  # a short menu (not pages of notes) the main contents opens
    for pos, k in enumerate(on_hub):
        if pending[k][3]:
            continue
        own = run_of[pending[k][0]] in menus

        def same(q):
            return not own or run_of[pending[on_hub[q]][0]] == run_of[pending[k][0]]  # noqa: B023

        prev_t = next(
            (pending[on_hub[q]][3][1] for q in range(pos - 1, -1, -1) if pending[on_hub[q]][3] and same(q)), None
        )
        next_t = next(
            (pending[on_hub[q]][3][1] for q in range(pos + 1, len(on_hub)) if pending[on_hub[q]][3] and same(q)), None
        )
        key = _norm_words(pending[k][2])
        if prev_t is None and key == "cover":
            pending[k][3] = ("page", 0)
            continue
        lo = 0 if prev_t is None else prev_t + 1
        hi = (next_t - 1) if next_t is not None else len(pages) - 1
        rng = [
            j
            for j in range(lo, hi + 1)
            if j != pending[k][0]
            and (j not in hubs or _norm_words(pending[k][2]).startswith("copyright"))
            and (j != 0 or key in ("cover", "front cover", "title page"))
        ]  # the cover's "Author of" is not "About the Author"
        if len(rng) == 1 and _MATTER.match(key):
            # a front- or back-matter entry ("Cover", "Copyright") alone between its neighbours; any other
            # entry without a matching heading (a checklist printed as a picture) stays unlinked, not guessed
            pending[k][3] = ("page", rng[0])
            continue
        scores = {j: _matter_score(key, page_lines[j], page_lines[0]) for j in rng}
        best = max(scores.values(), default=0)
        cands = [j for j, v in scores.items() if v == best and v > 0]
        if len(cands) == 1:
            pending[k][3] = ("page", cands[0])
    # A contents entry that wraps onto a second line is one link: the second line ("Years Later" under "2. THE
    # MYTH OF CHARISMATIC LEADERSHIP: ... a Hundred") opens the entry's page, not a page of its own
    _marker = re.compile(r"^\s*(\d{1,3}[.\s\u2002\u2003]|chapter\b|part\b|rule\b|habit\b|lesson\b|step\b|book\b)", re.I)
    by_page: dict = {}
    for k in on_hub:
        by_page.setdefault(pending[k][0], []).append(k)
    for ks in by_page.values():
        ks = sorted(ks, key=lambda k: pending[k][1][1])
        right = max(pending[k][1][0] + pending[k][1][2] for k in ks)
        for q, k in zip(ks, ks[1:], strict=False):
            (qx, qy, qw, qh), (kx, ky, _, kh) = pending[q][1][:4], pending[k][1][:4]
            tq, tk = (pending[q][2] or "").strip(), (pending[k][2] or "").strip()
            if not tk or not pending[q][3] or ky - (qy + qh) > 0.5 * qh:
                continue
            if tk[0] in "\"\u201c\u2018'":
                # a chapter's epigraph listed under its title ("The Long Road" / "Every road begins
                # at a door ..."): the chapter, not a later page that quotes it again
                pending[k][3] = pending[q][3]
                continue
            # the line above ran out to the margin and this one is indented under its title (or starts in
            # lower case, mid-title); a line that opens its own heading ("Principles of Empathic
            # Communication" under a habit, "Epilogue" in a centred contents) is an entry of its own
            own = pending[k][3]
            kk = _norm_words(tk)
            if own and own[0] == "page" and page_tops[own[1]].startswith(" ".join(kk.split()[:3])):
                continue
            if tk[0].islower() and len(kk.split()[0]) >= 5:
                # OCR dropped the entry's first letter ("ppendix 1: How to Practise"): the one later page
                # whose top reads the same with one more letter in front ("APPENDIX 1 / How to Practise")
                lead = re.compile(r"[a-z]" + re.escape(" ".join(kk.split()[:3])) + r"\b")
                fixed = [j for j, top in enumerate(page_tops) if j > pending[k][0] and lead.match(top)]
                if len(fixed) == 1:
                    pending[k][3] = ("page", fixed[0])
                    continue
            if kk.split()[0] in _NUMBER_WORDS:
                continue  # "two Bouncing Checks": a numbered entry spelled out
            # (and it starts its own line: a word picked out mid-line is not the rest of a title)
            line_x = min(
                (
                    lin["box"][0]
                    for lin in (pages[pending[k][0]].get("ocr") or {}).get("lines", [])
                    if lin.get("box")
                    and min(lin["box"][1] + lin["box"][3], ky + kh) - max(lin["box"][1], ky) > 0.5 * kh
                ),
                default=kx,
            )
            if kx > line_x + kh:
                continue
            wrapped = qx + qw >= 0.85 * right and kx > qx + 0.5 * qh and _marker.match(tq) and not _marker.match(tk)
            if wrapped or tk[0].islower():
                pending[k][3] = pending[q][3]
    # A reference to a chapter in the text ("see Chapter 7") opens where the contents page says that
    # chapter starts; matching "Chapter 7" on later pages can land on a notes page that lists it.
    # (for pairing notes) where each chapter ends: the next chapter, or the next back-matter part the contents lists
    part_starts = sorted(
        {
            pending[k][3][1]
            for k in on_hub
            if pending[k][3] and pending[k][3][0] == "page" and _NOTES_OTHER.match(pending[k][2] or "")
        }
    )
    # a contents entry "Chapter 7" with no heading to match: the chapter opens on a page whose first line is
    # its number alone ("7", "SEVEN", "Chapter Seven"). Only when such openers run in
    # order through the book (at least three), each the first after the one before.
    after_hub = max(hubs) if hubs else -1
    openers: dict = {}
    for j in range(after_hub + 1, len(pages)):
        ls = sorted(((pages[j].get("ocr") or {}).get("lines") or []), key=lambda lin: (lin.get("box") or [0, 0])[1])
        if not ls:
            continue
        t = _norm_words(ls[0].get("text", ""))
        t = re.sub(r"^chapter ", "", t)
        n = int(t) if re.fullmatch(r"\d{1,3}", t) else _NUMBER_WORDS.get(t)
        if n and n not in openers and (not openers or (n > max(openers) and j > openers[max(openers)])):
            openers[n] = j
    if len(openers) >= 3:
        for e in pending:  # (the contents page's entries, and "see chapter 7" in the text)
            if e[3]:
                continue
            m = re.match(r"\s*chapters?\s+(\d{1,3})\b", e[2] or "", re.I)
            n = int(m.group(1)) if m else _chapter_number(e[2] or "")
            if n in openers and openers[n] != e[0]:
                e[3] = ("page", openers[n])
    chap_start = {}
    for k in on_hub:
        tgt = pending[k][3]
        if not tgt or tgt[0] != "page":
            continue
        # only an entry that says "Chapter N" (not a date like "14 April 1950" or another numbered entry)
        m = re.match(r"\s*chapter\s+(\d{1,3})\b", pending[k][2], re.I)
        if m and int(m.group(1)) not in chap_start:
            chap_start[int(m.group(1))] = tgt[1]
    for e in pending:
        m = re.match(r"\s*chapters?\s+(\d{1,3})\b", e[2] or "", re.I)
        n = int(m.group(1)) if m else None
        if n is None and re.match(r"\s*chapters?\b", e[2] or "", re.I):
            n = _chapter_number(e[2])
        if n is not None and n in chap_start:
            if chap_start[n] != e[0]:
                e[3] = ("page", chap_start[n])
            elif hubs and e[0] not in hubs:
                e[3] = ("page", min(hubs))  # a chapter's own heading links back to the contents
        elif re.fullmatch(r"\s*chapters?[\s.,;:]*", e[2] or "", re.I):
            e[3] = None  # "this chapter": no number, nothing to resolve
    for e in pending:
        if e[0] in index and section_index(pages[e[0]]) and e[3] and e[3][0] == "page" and e[3][1] in index:
            # an ebook index that cites sections ("5.1, 7.1"): a sub-entry ("sleep and") matched on another
            # index page is not a link (an index of printed pages keeps its "See also" cross-references)
            e[3] = None
    label_targets(pending, caption_pages(pages))
    # Headings link back: the heading a contents entry points to (near the top of its page) links to the
    # contents page that lists it. Not added where the reader already has
    # a link on that heading.
    starts = {}
    for h in sorted(hubs):
        starts[h] = starts.get(h - 1, h)
    for k in on_hub:
        tgt = pending[k][3]
        if not tgt or tgt[0] != "page" or tgt[1] in hubs:
            continue
        t, key = tgt[1], _norm_words(pending[k][2])
        _o = pages[t].get("ocr") or {}
        top = sorted(
            (_o.get("lines") or []) + (_o.get("figure_lines") or []), key=lambda lin: (lin.get("box") or [0, 0])[1]
        )[:4]
        line = next(
            (
                lin
                for lin in top
                if _norm_words(lin.get("text", "")) == key or _close(key, _norm_words(lin.get("text", "")))
            ),
            None,
        )
        if line is None:
            # an opener that sets the number and the title on lines of their own, or breaks the title
            # ("2" / "Maps That Change the Map" / "EVERY ROAD IS LONGER" for the entry "Maps That
            # Change the Map: Every Road Is Longer"): the first line that begins the entry's title
            title = re.sub(r"^(?:(?:chapter|part)\s+\w+|\d{1,3})\s+", "", key)
            head = " ".join(title.split()[:4])
            line = next(
                (
                    lin
                    for lin in top
                    if len(_norm_words(lin.get("text", "")).split()) >= 2
                    and (
                        title.startswith(_norm_words(lin.get("text", "")))
                        or _norm_words(lin.get("text", "")).startswith(head)
                    )
                ),
                None,
            )
        if not line or any(e[0] == t and _overlap(e[1], line["box"]) > 0.3 for e in pending):
            continue
        # (to the contents page that lists it: with a contents over two pages, "Notes" is on the second)
        pending.append([t, list(line["box"]), line["text"], ("page", pending[k][0]), line["text"]])
    pending.sort(key=lambda e: (e[0], e[1][1], e[1][0]))
    dead = []
    for i, box, text, tgt, shown in pending:
        if not tgt:
            dead.append((i, box, text, shown))
            continue
        add(i, box, shown, tgt[:2], dest_y=tgt[2] if len(tgt) > 2 else None, meaning=text)

    notes.sort(key=lambda n: (n["page"], n["line"]))
    refs = (
        (_ax_ref_candidates(pages) if any(p.get("page_text") for p in pages) else _ref_candidates(pages))
        if notes
        else []
    )
    pairs = pair_notes_by_chapter(notes, refs, pages, chap_start, part_starts)
    dotted = [k for k, n in enumerate(notes) if n.get("dot")]
    if dotted and sum(1 for k in dotted if k in pairs) < 0.25 * len(dotted):
        # notes numbered "14." whose references were mostly not found: the few pairs are as likely to be
        # another chapter's same number as the right one (note 2 on reference 21). None linked.
        pairs = {k: v for k, v in pairs.items() if not notes[k].get("dot")}
        for k in dotted:  # (each kept as the plain link it was before: its text's page, if any)
            tgt = link_target(notes[k]["text"], "", notes[k]["page"], page_lines, hubs)
            if tgt:
                add(notes[k]["page"], notes[k]["box"], notes[k]["text"], tgt[:2])
        notes = [n for n in notes if not n.get("dot")]
        pairs = pair_notes_by_chapter(notes, refs, pages, chap_start, part_starts)
    unmatched = []
    for k, note in enumerate(notes):
        if k not in pairs:
            unmatched.append(note["n"])
            continue
        r = refs[pairs[k]]
        if r["page"] == note["page"]:
            continue  # a footnote under its own reference: nothing to jump to
        add(
            r["page"],
            r["box"],
            r.get("word") or str(r["n"]),
            ("page", note["page"]),
            dest_y=note["box"][1],
            kind="note",
        )
        add(
            note["page"],
            note["box"],
            note.get("text") or str(note["n"]),
            ("page", r["page"]),
            dest_y=r["box"][1],
            kind="note",
        )
    phrase_notes = {"found": len(backs), "linked": 0}
    if backs:
        keys = []
        for i, box, li, _t in backs:
            lines = (pages[i].get("ocr") or {}).get("lines") or []
            prev = (pages[i - 1].get("ocr") or {}).get("lines") if i else None
            keys.append(note_key(lines, li, box, prev))
        first = min(b[0] for b in backs)
        for (i, box, _, shown_t), hit in zip(backs, phrase_note_targets(keys, pages, range(0, first)), strict=False):
            if hit and hit[0] not in hubs and hit[0] != i:
                add(i, box, shown_t, ("page", hit[0]), dest_y=hit[1], kind="note")
                phrase_notes["linked"] += 1
    # notes that start with a blue phrase of the text they comment on ("\u201ckept the lamp lit\u201d: Letter
    # to..."): each links back to the place that phrase is printed. Only on pages
    # after the book's text where several such phrases sit (a notes section), never an index (its terms are
    # alphabetical, not in the text's order); placed in the text's order, as phrase-keyed notes are.
    per_page: dict = {}
    for d in dead:
        per_page.setdefault(d[0], []).append(d)
    cut = int(0.5 * len(pages))
    cand = [d for d in dead if d[0] >= cut and d[0] not in index and d[0] not in hubs and len(per_page[d[0]]) >= 3]
    phrase_back = 0
    if cand:
        cand.sort(key=lambda d: (d[0], d[1][1], d[1][0]))
        keys = []
        for _, _, text, _ in cand:
            k = _norm_words(re.sub(r"[:;,.\s]+$", "", text))
            keys.append(k if len(k.split()) >= 2 else None)  # (one word is too common to place)
        first = min(d[0] for d in cand)
        hits = phrase_note_targets(keys, pages, range(0, first))
        for d, hit in zip(cand, hits, strict=False):
            if hit and hit[0] not in hubs and hit[0] != d[0]:
                add(d[0], d[1], d[3], ("page", hit[0]), dest_y=hit[1], kind="note")
                dead.remove(d)
                phrase_back += 1
    phrase_notes["linked"] += phrase_back
    phrase_notes["found"] += phrase_back
    unresolved.extend(d[3][:60] for d in dead)
    for i, lst in annots.items():
        pdf.pages[i].obj.Annots = pikepdf.Array([pdf.make_indirect(a) for a in lst])
    # placed is in page order for verification
    placed.sort(key=lambda e: e["page"])
    return {
        "web": web,
        "internal": internal,
        "unresolved": unresolved,
        "unplaced": unplaced,
        "placed": placed,
        "notes": {"found": len(notes), "linked": len(pairs), "unmatched": unmatched[:50]},
        "phrase_notes": phrase_notes,
        "index": {"pages": len(index), "unlinked_numbers": index_unlinked},
        "web_incomplete": web_incomplete,
    }


# pdftotext reading the words under one link: a few seconds at most; past this it is stuck
LINK_TEXT_TIMEOUT = 60


def _text_in_box(pdf_path: Path, n: int, r: list[float], ph: float, m: int) -> str:
    """What pdftotext reads on page n inside a link's rectangle `r` (PDF points, from the bottom; page height
    `ph`), widened by m points up and down."""
    import subprocess

    res = subprocess.run(
        [
            "pdftotext",
            "-f",
            str(n),
            "-l",
            str(n),
            "-x",
            str(int(r[0]) - 2),
            "-y",
            str(int(ph - r[3]) - m),
            "-W",
            str(int(r[2] - r[0]) + 5),
            "-H",
            str(int(r[3] - r[1]) + 1 + 2 * m),
            str(pdf_path),
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=LINK_TEXT_TIMEOUT,
    )
    return res.stdout


def verify_links(pdf_path, expected: dict) -> list[str]:
    """Read the finished PDF back: every placed link is there, sits on its own words (the PDF's text
    layer under the link box matches the link text) and points at an existing page or a URL."""
    import difflib
    import subprocess

    problems: list[str] = []
    placed = expected.get("placed") or []
    by_page: dict[int, list] = {}
    for e in placed:
        by_page.setdefault(e["page"], []).append(e)
    with pikepdf.open(pdf_path) as pdf:
        index = {pg.objgen: n + 1 for n, pg in enumerate(pdf.pages)}
        found = 0
        for n, pg in enumerate(pdf.pages, 1):
            links_ = [a for a in pg.obj.get("/Annots", []) if a.get("/Subtype") == pikepdf.Name.Link]
            annots = [a for a in links_ if str(a.get("/NM", "")) != PRINTED_LINK_NAME]
            for a in links_:
                if str(a.get("/NM", "")) == PRINTED_LINK_NAME and not str((a.get("/A") or {}).get("/URI", "")):
                    problems.append(f"page {n}: a printed-address link has no web address")
            want = by_page.get(n, [])
            if len(annots) != len(want):
                problems.append(f"page {n}: {len(annots)} link(s) in the PDF, {len(want)} expected")
                continue
            ph = float(pg.MediaBox[3])
            for a, e in zip(annots, want, strict=False):
                found += 1
                r = [float(v) for v in a.Rect]
                # a few points of margin: the invisible text layer draws a word a little taller than the
                # scanned word the link box was fitted to, and pdftotext only returns words fully inside
                m = 6
                try:
                    under_text = _text_in_box(pdf_path, n, r, ph, m)
                except subprocess.TimeoutExpired:
                    problems.append(f"page {n}: pdftotext took too long to read under link '{e['text'][:40]}'")
                    continue
                under = _norm_words(under_text)
                want_t = _norm_words(e["text"])
                if e.get("over_picture") and not under:
                    pass  # a link over a picture's own words (kept out of the text layer)
                elif difflib.SequenceMatcher(None, want_t, under).ratio() < 0.6 and want_t not in under:
                    problems.append(f"page {n}: link '{e['text'][:40]}' sits on '{under_text.strip()[:40]}'")
                if "/Dest" in a:
                    if index.get(a.Dest[0].objgen) != e["target"]:
                        problems.append(f"page {n}: link '{e['text'][:40]}' points to the wrong page")
                elif "/A" not in a:
                    problems.append(f"page {n}: link '{e['text'][:40]}' has no target")
        if found != len(placed):
            problems.append(f"{len(placed) - found} placed link(s) missing from the PDF")
    return problems


def _finish(pdf, title, author, subject, keywords, page_labels, outline, extra_info, created=None) -> None:
    when = datetime.now(UTC)
    if created:
        with contextlib.suppress(ValueError):
            when = datetime.strptime(created, "%Y-%m-%dT%H:%M:%S%z")
    now = when.astimezone(UTC).strftime("D:%Y%m%d%H%M%SZ")
    pdf.docinfo["/Title"] = title
    pdf.docinfo["/Author"] = author
    if subject:
        pdf.docinfo["/Subject"] = subject
    if keywords:
        pdf.docinfo["/Keywords"] = keywords
    pdf.docinfo["/Creator"] = "book-to-pdf-to-markdown"
    pdf.docinfo["/Producer"] = f"pikepdf {pikepdf.__version__}"
    pdf.docinfo["/CreationDate"] = now
    for k, v in (extra_info or {}).items():
        pdf.docinfo[f"/{k}"] = str(v)
    with pdf.open_metadata(set_pikepdf_as_editor=False, update_docinfo=False) as meta:
        meta["dc:title"] = title
        meta["dc:creator"] = [author] if author else []
        meta["xmp:CreatorTool"] = "book-to-pdf-to-markdown"
        meta["xmp:CreateDate"] = when.isoformat()
    pdf.Root.ViewerPreferences = pikepdf.Dictionary(DisplayDocTitle=True)
    if page_labels:
        nums = []
        for entry in page_labels:
            start_index, style, start_number = entry[:3]
            d = pikepdf.Dictionary()
            if len(entry) > 3 and entry[3]:
                d.P = pikepdf.String(entry[3])  # a literal label, e.g. "57–58" (print pages on this screen)
            elif style:
                d.S = pikepdf.Name(f"/{style}")
            if not (len(entry) > 3 and entry[3]):
                d.St = start_number
            nums += [start_index, d]
        pdf.Root.PageLabels = pikepdf.Dictionary(Nums=nums)
    if outline:
        with pdf.open_outline() as ol:
            for title_text, page_index in outline:
                ol.root.append(pikepdf.OutlineItem(title_text[:120], page_index))


def page_labels_from_print_labels(labels: list[str | None]) -> list[tuple]:
    """One literal page label per page from the reader's print-edition labels, cleaned the same way as
    the source text's markers (textexport.print_label_starts): the print pages beginning on the screen
    ("57", "57–58"), or the page it continues; a screen before any print page keeps its position."""
    from .textexport import print_label_starts

    out, last = [], None
    for i, starts in enumerate(print_label_starts(labels)):
        if starts:
            lab = starts[0] if len(starts) == 1 else f"{starts[0]}–{starts[-1]}"
            last = starts[-1]
        else:
            lab = last or str(i + 1)
        out.append((i, "", i + 1, lab))
    return out


def page_labels_from_printed(printed: list[tuple[int | None, str | None]]) -> list[tuple[int, str, int]]:
    """Build /PageLabels ranges from per-page (number, kind) where a page's number
    continues the previous one; unnumbered stretches get plain labels."""
    labels: list[tuple[int, str, int]] = []
    prev = None
    for i, (num, kind) in enumerate(printed):
        style = "D" if kind == "arabic" else ("r" if kind == "roman" else None)
        if num is None:
            # an unnumbered page continues the running sequence if one exists
            if prev and prev[1] in ("D", "r"):
                prev = (i, prev[1], prev[2] + 1)
                continue
            if prev is None or prev[1] is not None:
                labels.append((i, None, i + 1))
            prev = (i, None, i + 1)
            continue
        if prev and prev[1] == style and prev[2] + 1 == num:
            prev = (i, style, num)
            continue
        labels.append((i, style, num))
        prev = (i, style, num)
    return [(a, b or "", c) for a, b, c in labels]


def overlay_text_layer(src: Path, out: Path, page_ocr: dict[int, dict]) -> dict:
    """Copy `src` to `out` and add invisible text to the 0-based pages in
    `page_ocr` (OCR coordinates relative to each page's rendered image)."""
    atomic_copy(src, out)
    with pikepdf.open(out, allow_overwriting_input=True) as pdf:
        font = make_font(pdf)
        added = 0
        for idx, ocr in page_ocr.items():
            page = pdf.pages[idx]
            x0, y0, x1, y1 = [float(v) for v in page.mediabox]
            ops, n = text_layer_ops(ocr, x1 - x0, y1 - y0, font_res="/FBC")
            if x0 or y0:
                ops = f"q 1 0 0 1 {x0} {y0} cm\n{ops}Q\n"
            page.obj.Resources = page.obj.get("/Resources", pikepdf.Dictionary())
            fonts = page.obj.Resources.get("/Font", pikepdf.Dictionary())
            fonts.FBC = font
            page.obj.Resources.Font = fonts
            page.contents_add(pikepdf.Stream(pdf, ("q\n" + ops + "Q\n").encode("latin-1")), prepend=False)
            added += n
        # the /ID from the content: the same input gives the same bytes (a rebuild reuses the earlier PDF)
        pdf.save(out.with_name(f".{out.name}.tmp"), deterministic_id=True)
    out.with_name(f".{out.name}.tmp").replace(out)
    return {"pages": len(page_ocr), "words": added}
