"""Route B: photographs or scans of a physical book.

Order is decided from three independent signals and their disagreements are
reported rather than silently resolved:

1. printed page numbers read by OCR (strongest; works whatever the camera did),
2. capture time from EXIF (DateTimeOriginal + sub-seconds),
3. natural filename order (IMG_9 before IMG_10).

Two-page spreads are split at the gutter. Duplicates (re-shot pages) keep the
sharper photo and are recorded. Blurred, dark or tiny photos are flagged.
An HTML contact sheet (`output/order-preview.html`) and `order.tsv` show the
inferred order; an `order_file` option overrides it.
"""

from __future__ import annotations

import base64
import html
import io
import re
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from .. import analysis, imaging, native
from ..library import PHOTO_EXT
from ..util import BookcapError, atomic_write_text, sha256_file, word_chars


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def read_order_file(path: Path | str) -> list[str]:
    """An order file's entries: one photo name per line (NAME#left / NAME#right for a spread's halves)."""
    f = Path(path)
    if not f.is_file():
        raise BookcapError(
            f"order file not found: {f}; put it back, or give another with "
            "`bin/bookcap redo BOOK --stage acquire --order-file FILE` (`off` orders by page numbers again)"
        )
    return [ln.strip() for ln in f.read_text().splitlines() if ln.strip()]


def order_file_mismatch(entries: list[str], photos: list[tuple[str, str | None]]) -> tuple[list[str], list[str]]:
    """(entries naming no photo, photos no entry names) for an order file and (photo name, half) pairs.
    Refuses an order file that names none of the photos: it would order nothing."""
    names = {n for n, _ in photos} | {f"{n}#{h}" for n, h in photos if h}
    unknown = [e for e in entries if e not in names]
    if entries and len(unknown) == len(entries):
        raise BookcapError(
            f"the order file names none of the {len({n for n, _ in photos})} photos "
            f"(first entries: {', '.join(entries[:3])}); it wants one photo file name per line, "
            "as in the folder (NAME#left / NAME#right for a spread's halves)"
        )
    listed = set(entries)
    unlisted = sorted({n for n, h in photos if n not in listed and not (h and f"{n}#{h}" in listed)}, key=natural_key)
    return unknown, unlisted


def exif_time(info: dict) -> float | None:
    dt = info.get("datetime_original") or info.get("datetime_tiff")
    if not dt:
        return None
    try:
        t = datetime.strptime(dt, "%Y:%m:%d %H:%M:%S").timestamp()
    except ValueError:
        return None
    sub = info.get("subsec")
    if sub and str(sub).isdigit():
        t += int(sub) / (10 ** len(str(sub)))
    return t


def list_photos(src: Path) -> list[Path]:
    return sorted(
        [p for p in src.iterdir() if p.is_file() and p.suffix.lower() in PHOTO_EXT and not p.name.startswith(".")],
        key=lambda p: natural_key(p.name),
    )


def normalize_all(photos: list[Path], work: Path, max_dim: int = 4000) -> list[dict]:
    """EXIF-orient every photo into a PNG working copy. Originals are never modified."""
    work.mkdir(parents=True, exist_ok=True)
    out = []
    for i, p in enumerate(photos):
        sha = sha256_file(p)
        dst = work / f"{sha[:16]}.png"
        if imaging.is_complete_image(dst):
            info = native.exif(p)
            info.update({"out_width": None})
        else:
            # written under a temporary name and renamed when complete: a stopped run leaves no cut-off copy
            tmp = imaging.partial_path(dst)
            try:
                info = native.normalize(p, tmp, max_dim=max_dim)
                tmp.replace(dst)
            finally:
                tmp.unlink(missing_ok=True)
        g = imaging.load_gray(dst)
        st = imaging.stats(imaging.crop_page(g))
        out.append(
            {
                "photo": p.name,
                "sha256": sha,
                "normalized": str(dst),
                "filename_rank": i,
                "exif_time": exif_time(info),
                "orientation": info.get("orientation", 1),
                "width": g.shape[1],
                "height": g.shape[0],
                "blur": round(imaging.blur_score(imaging.crop_page(g)), 1),
                "mean": round(st.mean, 1),
                "blank": bool(st.blank),
                "cut_off": imaging.is_cut_off(p),
            }
        )
    return out


def split_spreads(items: list[dict], work: Path) -> list[dict]:
    """Return page candidates: one per photo, or two for a detected two-page spread."""
    cands = []
    for it in items:
        g = imaging.load_gray(it["normalized"])
        small = np.asarray(Image.fromarray(g).resize((max(1, g.shape[1] // 4), max(1, g.shape[0] // 4))))
        gut = imaging.find_gutter(small)
        if gut and imaging.lines_run_vertically(small):
            # a single page photographed sideways (no EXIF orientation): the space between two paragraphs,
            # turned upright, looks like a spread's gutter. Not split; the page is turned by its text angle
            # after OCR (deskew_candidates), as a tilted photo is
            gut = None
        if gut:
            x = gut[0] * 4
            with Image.open(it["normalized"]) as im:
                im.load()
                margin = int(im.width * 0.01)
                halves = [
                    ("left", im.crop((0, 0, min(im.width, x + margin), im.height))),
                    ("right", im.crop((max(0, x - margin), 0, im.width, im.height))),
                ]
                for side, part in halves:
                    dst = work / f"{it['sha256'][:16]}-{side}.png"
                    if not imaging.is_complete_image(dst):
                        imaging.save_image_atomic(part, dst)
                    cands.append(
                        {**it, "half": side, "image": str(dst), "spread": True, "gutter_strength": round(gut[1], 3)}
                    )
        else:
            cands.append({**it, "half": None, "image": it["normalized"], "spread": False})
    return cands


def text_angle(ocr: dict) -> float:
    """Median tilt of the text lines in degrees (image coordinates, y down; positive =
    lines fall to the right)."""
    angles = []
    for ln in ocr.get("lines", []):
        q = ln.get("quad")
        if q and len(ln.get("text", "")) > 15 and abs(q[2] - q[0]) > 1:
            angles.append(float(np.degrees(np.arctan2(q[3] - q[1], q[2] - q[0]))))
    return float(np.median(angles)) if len(angles) >= 3 else 0.0


def deskew_candidates(cands: list[dict], ocr_by: dict[str, dict], work: Path, min_deg: float = 0.5) -> list[dict]:
    """Rotate tilted photos upright (a copy; originals untouched) so the text layer is
    horizontal: tilted text runs are extracted in inconsistent order by PDF readers."""
    changed = []
    for c in cands:
        ang = text_angle(ocr_by[c["image"]])
        c["tilt_deg"] = round(ang, 2)
        if abs(ang) >= min_deg:
            dst = work / f"{Path(c['image']).stem}-deskew.png"
            if not imaging.is_complete_image(dst):
                with Image.open(c["image"]) as im:
                    im.load()
                    fill = int(np.median(np.asarray(im.convert("L"))))
                    rotated = im.rotate(
                        ang,
                        resample=Image.Resampling.BICUBIC,
                        expand=True,
                        fillcolor=fill if im.mode == "L" else (fill, fill, fill),
                    )
                    imaging.save_image_atomic(rotated, dst)
            c["original_image"] = c["image"]
            c["image"] = str(dst)
            c["deskewed_deg"] = round(ang, 2)
            changed.append(c)
    return changed


def visual_duplicates(cands: list[dict], already: set[int], ocr_by: dict[str, dict]) -> list[tuple[int, int, float]]:
    """Pairs that look alike at thumbnail scale where at least one photo yielded (almost) no
    text, so text could not confirm or rule out a re-shot page. (All text pages look alike at
    thumbnail scale, so this is never used to compare two readable pages.)"""
    letters = [
        sum(len(word_chars(ln["text"], digits=False)) for ln in ocr_by[c["image"]].get("lines", [])) for c in cands
    ]
    sigs = []
    for c in cands:
        g = imaging.load_gray(c["image"])
        sigs.append(imaging.signature(g, 48))
    out = []
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            if i in already or j in already or min(letters[i], letters[j]) >= 80:
                continue
            d = imaging.sig_distance(sigs[i], sigs[j])
            if d < 6.0:
                out.append((i, j, round(d, 2)))
    return out


def _place_unnumbered(cands: list[dict], capture_order: list[int], expected_range=None):
    """Order numbered pages by number and put each unnumbered page (title and contents pages, chapter
    openers, blank pages, pages whose number OCR missed) where capture order puts it among them.

    Unnumbered photos come in runs between two numbered neighbours in capture order. A run takes the
    missing page numbers that lie between those neighbours, in capture order: from the start of the gap,
    or, for a run before the first numbered page, from its end (so the title and contents pages shot
    before page 1 stay ahead of it and the unread folios just before the first read number are filled).
    Inferred numbers are recorded as inferred, never as read. Pages left over stay next to their run, in
    capture order, and are flagged with where they were put. A page whose neighbours are out of sequence
    (photos shot out of order) takes the nearest missing number and is flagged."""
    flags = []
    nums = {cands[i]["printed_num"] for i in range(len(cands)) if cands[i]["printed_num"] is not None}
    lo, hi = min(nums), max(nums)
    if expected_range:
        lo, hi = min(lo, int(expected_range[0])), max(hi, int(expected_range[1]))
    missing = sorted(set(range(lo, hi + 1)) - nums)
    pos = {i: r for r, i in enumerate(capture_order)}
    key: dict[int, tuple] = {}
    for i in range(len(cands)):
        if cands[i]["printed_num"] is not None:
            key[i] = (cands[i]["printed_num"], 0, pos[i])

    def flag(i, detail):
        flags.append(
            {
                "kind": "order_uncertain",
                "severity": "review",
                "page": None,
                "photo": cands[i]["photo"],
                "detail": f"{cands[i]['photo']} has no readable page number{detail}",
            }
        )

    def assign(i, n):
        missing.remove(n)
        key[i] = (n, 1, pos[i])
        cands[i]["inferred_printed"] = n

    # runs of unnumbered photos, each with its numbered neighbours in capture order
    runs: list[tuple[int | None, list[int], int | None]] = []
    before, run = None, []
    for i in capture_order:
        if cands[i]["printed_num"] is None:
            run.append(i)
            continue
        if run:
            runs.append((before, run, cands[i]["printed_num"]))
        before, run = cands[i]["printed_num"], []
    if run:
        runs.append((before, run, None))

    for before, run, after in runs:
        if before is not None and after is not None and before >= after:
            # neighbours out of sequence: nothing says where these belong; take the nearest gap, else stay put
            for i in run:
                guess = before + 1
                left = next(
                    (j for j in run if cands[j]["photo"] == cands[i]["photo"] and cands[j]["half"] == "left"), None
                )
                if cands[i]["half"] == "right" and left in key and key[left][0] + 1 in missing:
                    assign(i, key[left][0] + 1)  # spread halves stay together: the right half follows the left one
                elif missing:
                    target = min(missing, key=lambda m: (abs(m - guess), m))  # noqa: B023
                    assign(i, target)
                    if abs(target - guess) > 2:
                        flag(i, f"; placed at missing page {target}")
                else:
                    key[i] = (before + 0.5, 1, pos[i])
                    flag(i, f" and no missing page number fits it; placed by capture order after page {before}")
            continue
        gaps = [m for m in missing if (before is None or m > before) and (after is None or m < after)]
        n = min(len(run), len(gaps))
        # before the first numbered page: the last photos of the run fill the gaps just before it
        fill = run[len(run) - n :] if before is None else run[:n]
        for i, m in zip(fill, gaps[len(gaps) - n :] if before is None else gaps[:n], strict=True):
            assign(i, m)
        extra = run[: len(run) - n] if before is None else run[n:]
        for i in extra:
            if before is None:
                first = key[fill[0]][0] if fill else (after if after is not None else hi)  # (after: never None here)
                key[i] = (first - 0.5, 1, pos[i])
                flag(i, f" and no missing page number fits it; placed by capture order before page {first}")
            else:
                last = key[fill[-1]][0] if fill else before
                key[i] = (last + 0.5, 1, pos[i])
                flag(i, f" and no missing page number fits it; placed by capture order after page {last}")
    return sorted(range(len(cands)), key=lambda i: key[i]), flags


def infer_order(
    cands: list[dict], ocr: dict[str, dict], order_file: list[str] | None = None, expected_range=None
) -> dict:
    """Decide reading order. Returns {"order": [cand indices], "method", "disagreements", "flags"}."""
    flags: list[dict] = []
    pas = []
    for i, c in enumerate(cands):
        pas.append(analysis.analyze_page(i + 1, ocr[c["image"]], scan=True))
    analysis.filter_to_folio_class(pas)
    for c, pa in zip(cands, pas, strict=False):
        c["printed"] = pa.printed
        c["printed_num"] = pa.printed_num if pa.printed_kind == "arabic" else None
    dated = all(c["exif_time"] is not None for c in cands)

    def capture_key(i):
        c = cands[i]
        side = 0 if c["half"] in (None, "left") else 1
        if dated:
            return (c["exif_time"], c["filename_rank"], side)
        return (c["filename_rank"], side)

    capture_order = sorted(range(len(cands)), key=capture_key)
    if order_file:
        unknown, unlisted = order_file_mismatch(order_file, [(c["photo"], c["half"]) for c in cands])
        if unknown:
            flags.append(
                {
                    "kind": "order_file_mismatch",
                    "severity": "warn",
                    "page": None,
                    "detail": f"the order file names {len(unknown)} photo(s) that are not in the folder (ignored): "
                    + ", ".join(unknown[:20])
                    + (" …" if len(unknown) > 20 else ""),
                }
            )
        if unlisted:
            flags.append(
                {
                    "kind": "order_file_mismatch",
                    "severity": "warn",
                    "page": None,
                    "detail": f"{len(unlisted)} photo(s) are not in the order file and were put at the end: "
                    + ", ".join(unlisted[:20])
                    + (" …" if len(unlisted) > 20 else ""),
                }
            )
        pos = {}
        for k, entry in enumerate(order_file):
            pos[entry] = k

        def key(i):
            c = cands[i]
            name = c["photo"] + (f"#{c['half']}" if c["half"] else "")
            return (pos.get(name, pos.get(c["photo"], 10**6)), 0 if c["half"] in (None, "left") else 1)

        order = sorted(range(len(cands)), key=key)
        method = "order_file"
    else:
        numbered = [i for i in range(len(cands)) if cands[i]["printed_num"] is not None]
        if len(numbered) >= max(2, 0.5 * len(cands)):
            method = "printed_page_numbers"
            order, slot_flags = _place_unnumbered(cands, capture_order, expected_range)
            flags += slot_flags
        else:
            method = "capture_time" if dated else "filename"
            order = capture_order
            flags.append(
                {
                    "kind": "order_unverified",
                    "severity": "review",
                    "page": None,
                    "detail": f"too few printed page numbers ({len(numbered)}/{len(cands)}) to verify order; used {method}",
                }
            )
    # Disagreements between the chosen order and the capture sequence
    pos_cap = {i: r for r, i in enumerate(capture_order)}
    disagreements = []
    for r, i in enumerate(order):
        if abs(pos_cap[i] - r) >= 1 and method != "filename":
            disagreements.append(
                {
                    "photo": cands[i]["photo"],
                    "half": cands[i]["half"],
                    "capture_position": pos_cap[i] + 1,
                    "chosen_position": r + 1,
                    "printed": cands[i]["printed"],
                }
            )
    if disagreements:
        flags.append(
            {
                "kind": "order_disagreement",
                "severity": "warn",
                "page": None,
                "detail": f"{len(disagreements)} photo(s) are placed differently from {'capture time' if dated else 'filename'} order; "
                "see order-preview.html",
            }
        )
    return {
        "order": order,
        "method": method,
        "capture_order": capture_order,
        "disagreements": disagreements,
        "flags": flags,
        "analyses": pas,
    }


def find_duplicates(cands: list[dict], ocr: dict[str, dict], analyses, margin_reader=None) -> list[tuple[int, int]]:
    """Pairs (keep, drop) of candidates showing the same page. When only one of two alike photos has a read page
    number, margin_reader(cand) (a magnified re-read of the other's margins: a set of numbers) can tell them
    apart: a different number read there means two pages, however alike (forms, worksheets)."""
    keys = [analysis.page_text_key(ocr[c["image"]], pa) for c, pa in zip(cands, analyses, strict=False)]
    sh = [analysis.shingles(k) for k in keys]
    pairs = []
    dropped = set()
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            if i in dropped or j in dropped:
                continue
            if len(keys[i]) < 80 or len(keys[j]) < 80:
                continue
            a, b = cands[i]["printed_num"], cands[j]["printed_num"]
            if a is not None and b is not None and a != b:
                continue  # two different printed numbers are two pages, however alike (forms, worksheets)
            same_num = a is not None and a == b
            jac = len(sh[i] & sh[j]) / max(1, len(sh[i] | sh[j]))
            if jac > 0.80 and margin_reader is not None and (a is None) != (b is None):
                read, unread = (a, j) if a is not None else (b, i)
                again = margin_reader(cands[unread])
                if again and read not in again:
                    continue  # the unread page's number, read magnified, is another one: two pages
            if jac > 0.80 or (same_num and jac > 0.5):
                keep, drop = (i, j) if cands[i]["blur"] >= cands[j]["blur"] else (j, i)
                pairs.append((keep, drop))
                dropped.add(drop)
    return pairs


def quality_flags(cands: list[dict], ocr: dict[str, dict]) -> list[dict]:
    flags = []
    blurs = [c["blur"] for c in cands]
    med = float(np.median(blurs)) if blurs else 0
    for c in cands:
        name = c["photo"] + (f" ({c['half']})" if c["half"] else "")
        lines = ocr[c["image"]].get("lines", [])
        conf = np.mean([ln["confidence"] for ln in lines]) if lines else 0
        if c.get("cut_off"):
            flags.append(
                {
                    "kind": "damaged_photo",
                    "severity": "review",
                    "photo": name,
                    "detail": f"{name} is cut off or damaged, so part of the page is missing: copy it from the camera "
                    "again and add the folder again",
                }
            )
        if not lines and c.get("blank"):
            continue  # a blank page has no edges to be sharp: not a blur problem
        if med and c["blur"] < 0.35 * med:
            # Blur matters when it hurts recognition; a soft but well-read photo is a warning only.
            flags.append(
                {
                    "kind": "blurred_photo",
                    "severity": "review" if conf < 0.9 else "warn",
                    "photo": name,
                    "detail": f"sharpness {c['blur']:.0f} vs median {med:.0f}; OCR confidence {conf:.2f}",
                }
            )
        if c["mean"] < 60:
            flags.append(
                {
                    "kind": "dark_photo",
                    "severity": "review",
                    "photo": name,
                    "detail": f"mean brightness {c['mean']:.0f}",
                }
            )
        if min(c["width"], c["height"]) < 900:
            flags.append(
                {
                    "kind": "low_resolution",
                    "severity": "warn",
                    "photo": name,
                    "detail": f"{c['width']}x{c['height']} px",
                }
            )
        if lines:
            angles = []
            for ln in lines:
                q = ln.get("quad")
                if q and len(ln["text"]) > 15:
                    angles.append(np.degrees(np.arctan2(q[3] - q[1], q[2] - q[0])))
            if angles and abs(float(np.median(angles))) > 3:
                flags.append(
                    {
                        "kind": "skewed_photo",
                        "severity": "info",
                        "photo": name,
                        "detail": f"text tilted {float(np.median(angles)):.1f}°; text layer follows the tilt",
                    }
                )
    return flags


def write_preview(path: Path, cands: list[dict], order: list[int], dropped: set[int], method: str) -> None:
    rows = []
    for rank, i in enumerate(order):
        c = cands[i]
        with Image.open(c["image"]) as im:
            im.thumbnail((160, 220))
            buf = io.BytesIO()
            im.convert("L").save(buf, format="JPEG", quality=60)
        b64 = base64.b64encode(buf.getvalue()).decode()
        state = "dropped (duplicate)" if i in dropped else ""
        rows.append(
            f"<figure><img src='data:image/jpeg;base64,{b64}'><figcaption>#{rank + 1} · {html.escape(c['photo'])}"
            f"{' · ' + c['half'] if c['half'] else ''}<br>printed p. {html.escape(str(c.get('printed') or '–'))} {state}</figcaption></figure>"
        )
    atomic_write_text(
        path,
        "<!doctype html><meta charset=utf-8><title>Order preview</title>"
        "<style>body{font:13px -apple-system,sans-serif;margin:16px}figure{display:inline-block;margin:6px;width:170px;vertical-align:top}"
        "img{border:1px solid #ccc;max-width:160px}</style>"
        f"<h1>Inferred page order ({html.escape(method)})</h1><p>Check the first and last pages and any flagged photo. "
        "To override, list photo names in reading order in an order file (one per line; add #left/#right for spread halves).</p>"
        + "".join(rows),
    )
