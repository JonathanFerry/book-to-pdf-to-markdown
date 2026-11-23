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
from ..util import atomic_write_json, atomic_write_text, sha256_file


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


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
    return sorted([p for p in src.iterdir() if p.is_file() and p.suffix.lower() in PHOTO_EXT and not p.name.startswith(".")],
                  key=lambda p: natural_key(p.name))


def normalize_all(photos: list[Path], work: Path, max_dim: int = 4000) -> list[dict]:
    """EXIF-orient every photo into a PNG working copy. Originals are never modified."""
    work.mkdir(parents=True, exist_ok=True)
    out = []
    for i, p in enumerate(photos):
        sha = sha256_file(p)
        dst = work / f"{sha[:16]}.png"
        if dst.exists():
            info = native.exif(p)
            info.update({"out_width": None})
        else:
            info = native.normalize(p, dst, max_dim=max_dim)
        g = imaging.load_gray(dst)
        st = imaging.stats(g)
        out.append({
            "photo": p.name, "sha256": sha, "normalized": str(dst), "filename_rank": i,
            "exif_time": exif_time(info), "orientation": info.get("orientation", 1),
            "width": g.shape[1], "height": g.shape[0],
            "blur": round(imaging.blur_score(g), 1), "mean": round(st.mean, 1),
        })
    return out


def split_spreads(items: list[dict], work: Path) -> list[dict]:
    """Return page candidates: one per photo, or two for a detected two-page spread."""
    cands = []
    for it in items:
        g = imaging.load_gray(it["normalized"])
        small = np.asarray(Image.fromarray(g).resize((max(1, g.shape[1] // 4), max(1, g.shape[0] // 4))))
        gut = imaging.find_gutter(small)
        if gut:
            x = gut[0] * 4
            with Image.open(it["normalized"]) as im:
                im.load()
                margin = int(im.width * 0.01)
                halves = [("left", im.crop((0, 0, min(im.width, x + margin), im.height))),
                          ("right", im.crop((max(0, x - margin), 0, im.width, im.height)))]
                for side, part in halves:
                    dst = work / f"{it['sha256'][:16]}-{side}.png"
                    if not dst.exists():
                        part.save(dst)
                    cands.append({**it, "half": side, "image": str(dst), "spread": True,
                                  "gutter_strength": round(gut[1], 3)})
        else:
            cands.append({**it, "half": None, "image": it["normalized"], "spread": False})
    return cands


def text_angle(ocr: dict) -> float:
    """Median tilt of the text lines in degrees (image coordinates, y down; positive =
    lines fall to the right)."""
    angles = []
    for l in ocr.get("lines", []):
        q = l.get("quad")
        if q and len(l.get("text", "")) > 15 and abs(q[2] - q[0]) > 1:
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
            if not dst.exists():
                with Image.open(c["image"]) as im:
                    im.load()
                    fill = int(np.median(np.asarray(im.convert("L"))))
                    im.rotate(ang, resample=Image.Resampling.BICUBIC, expand=True,
                              fillcolor=fill if im.mode == "L" else (fill, fill, fill)).save(dst)
            c["original_image"] = c["image"]
            c["image"] = str(dst)
            c["deskewed_deg"] = round(ang, 2)
            changed.append(c)
    return changed


def visual_duplicates(cands: list[dict], already: set[int], ocr_by: dict[str, dict]) -> list[tuple[int, int, float]]:
    """Pairs that look alike at thumbnail scale where at least one photo yielded (almost) no
    text, so text could not confirm or rule out a re-shot page. (All text pages look alike at
    thumbnail scale, so this is never used to compare two readable pages.)"""
    letters = [sum(len(re.sub(r"[^A-Za-z]", "", l["text"])) for l in ocr_by[c["image"]].get("lines", [])) for c in cands]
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


def infer_order(cands: list[dict], ocr: dict[str, dict], order_file: list[str] | None = None) -> dict:
    """Decide reading order. Returns {"order": [cand indices], "method", "disagreements", "flags"}."""
    flags: list[dict] = []
    pas = []
    for i, c in enumerate(cands):
        pa = analysis.analyze_page(i + 1, ocr[c["image"]])
        pas.append(pa)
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
        pos = {}
        for k, entry in enumerate(order_file):
            pos[entry] = k
        def key(i):
            c = cands[i]
            name = c["photo"] + (f"#{c['half']}" if c["half"] else "")
            return (pos.get(name, pos.get(c["photo"], 10 ** 6)), 0 if c["half"] in (None, "left") else 1)
        order = sorted(range(len(cands)), key=key)
        method = "order_file"
    else:
        numbered = [i for i in range(len(cands)) if cands[i]["printed_num"] is not None]
        if len(numbered) >= max(2, 0.5 * len(cands)):
            method = "printed_page_numbers"
            # Unnumbered pages keep their place relative to the capture sequence:
            # they follow the nearest numbered page captured before them.
            anchor = {}
            last_num = -1.0
            for rank, i in enumerate(capture_order):
                if cands[i]["printed_num"] is not None:
                    last_num = cands[i]["printed_num"]
                    anchor[i] = (last_num, 0, rank)
                else:
                    anchor[i] = (last_num, 1, rank)
            order = sorted(range(len(cands)), key=lambda i: anchor[i])
        else:
            method = "capture_time" if dated else "filename"
            order = capture_order
            flags.append({"kind": "order_unverified", "severity": "review", "page": None,
                          "detail": f"too few printed page numbers ({len(numbered)}/{len(cands)}) to verify order; used {method}"})
    # Disagreements between the chosen order and the capture sequence
    pos_cap = {i: r for r, i in enumerate(capture_order)}
    disagreements = []
    for r, i in enumerate(order):
        if abs(pos_cap[i] - r) >= 1 and method != "filename":
            disagreements.append({"photo": cands[i]["photo"], "half": cands[i]["half"],
                                  "capture_position": pos_cap[i] + 1, "chosen_position": r + 1,
                                  "printed": cands[i]["printed"]})
    if disagreements:
        flags.append({"kind": "order_disagreement", "severity": "warn", "page": None,
                      "detail": f"{len(disagreements)} photo(s) are placed differently from {'capture time' if dated else 'filename'} order; "
                                "see order-preview.html"})
    return {"order": order, "method": method, "capture_order": capture_order,
            "disagreements": disagreements, "flags": flags, "analyses": pas}


def find_duplicates(cands: list[dict], ocr: dict[str, dict], analyses) -> list[tuple[int, int]]:
    """Pairs (keep, drop) of candidates showing the same page."""
    keys = [analysis.page_text_key(ocr[c["image"]], pa) for c, pa in zip(cands, analyses)]
    sh = [analysis.shingles(k) for k in keys]
    pairs = []
    dropped = set()
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            if i in dropped or j in dropped:
                continue
            if len(keys[i]) < 80 or len(keys[j]) < 80:
                continue
            same_num = cands[i]["printed_num"] is not None and cands[i]["printed_num"] == cands[j]["printed_num"]
            jac = len(sh[i] & sh[j]) / max(1, len(sh[i] | sh[j]))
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
        conf = np.mean([l["confidence"] for l in lines]) if lines else 0
        if med and c["blur"] < 0.35 * med:
            # Blur matters when it hurts recognition; a soft but well-read photo is a warning only.
            flags.append({"kind": "blurred_photo", "severity": "review" if conf < 0.9 else "warn", "photo": name,
                          "detail": f"sharpness {c['blur']:.0f} vs median {med:.0f}; OCR confidence {conf:.2f}"})
        if c["mean"] < 60:
            flags.append({"kind": "dark_photo", "severity": "review", "photo": name, "detail": f"mean brightness {c['mean']:.0f}"})
        if min(c["width"], c["height"]) < 900:
            flags.append({"kind": "low_resolution", "severity": "warn", "photo": name,
                          "detail": f"{c['width']}x{c['height']} px"})
        if lines:
            angles = []
            for l in lines:
                q = l.get("quad")
                if q and len(l["text"]) > 15:
                    angles.append(np.degrees(np.arctan2(q[3] - q[1], q[2] - q[0])))
            if angles and abs(float(np.median(angles))) > 3:
                flags.append({"kind": "skewed_photo", "severity": "info", "photo": name,
                              "detail": f"text tilted {float(np.median(angles)):.1f}°; text layer follows the tilt"})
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
        rows.append(f"<figure><img src='data:image/jpeg;base64,{b64}'><figcaption>#{rank + 1} · {html.escape(c['photo'])}"
                    f"{' · ' + c['half'] if c['half'] else ''}<br>printed p. {html.escape(str(c.get('printed') or '–'))} {state}</figcaption></figure>")
    atomic_write_text(path, "<!doctype html><meta charset=utf-8><title>Order preview</title>"
                      "<style>body{font:13px -apple-system,sans-serif;margin:16px}figure{display:inline-block;margin:6px;width:170px;vertical-align:top}"
                      "img{border:1px solid #ccc;max-width:160px}</style>"
                      f"<h1>Inferred page order ({html.escape(method)})</h1><p>Check the first and last pages and any flagged photo. "
                      "To override, list photo names in reading order in an order file (one per line; add #left/#right for spread halves).</p>"
                      + "".join(rows))
