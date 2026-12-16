#!/usr/bin/env python3
"""Pilot harness: run the real pipeline on a book you own and measure it against a
trusted transcription. Holds no book data; every output goes to --out (outside Git).

  .venv/bin/python tools/pilot.py capture --pdf BOOK.pdf --truth "Full Text.md" --out DIR [--pages 1-208]
  .venv/bin/python tools/pilot.py photos  --pdf BOOK.pdf --truth "Full Text.md" --out DIR --pages 15-54
  .venv/bin/python tools/pilot.py pdfroute --book-id ID --truth "Full Text.md" --out DIR

capture: renders the PDF's pages (annotations hidden) to screen-sized images and
drives the real CaptureEngine against a simulated reader with realistic faults
(dropped and doubled page turns, slow renders with loading placeholders, a page-turn
animation, a focus loss, a crash with resume), then OCRs, builds and verifies the
searchable PDF and compares OCR text with the truth file page by page.

photos: makes phone-photo-like images of a page range (tilt, uneven light, blur,
noise, JPEG, EXIF rotation on some, shuffled names and misleading capture times, one
two-page spread, one duplicate re-shot, one page left out) and runs route B.

The truth file is a summary-framework full text with ⟦PDF n …⟧ markers.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rapidfuzz.distance import Levenshtein  # noqa: E402

MARK = re.compile(r"⟦PDF (\d+)(?: · p\. [^⟧]+)?⟧")


def truth_pages(path: Path) -> dict[int, str]:
    raw = path.read_text(encoding="utf-8")
    raw = re.sub(r"^---\n.*?\n---\n", "", raw, flags=re.S)
    raw = raw.split("\n## Transcription notes")[0]
    parts = MARK.split(raw)
    pages = {}
    for i in range(1, len(parts) - 1, 2):
        pages[int(parts[i])] = parts[i + 1]
    return pages


def clean_truth(t: str) -> str:
    t = re.sub(r"\{[^}]*\}", " ", t)  # tags
    t = re.sub(r"⟦[^⟧]*⟧", " ", t)  # issue markers
    t = re.sub(r"^#+\s*Chapter \d+:\s*", "", t, flags=re.M)
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    return t


def norm(s: str) -> str:
    import unicodedata

    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", s).lower())  # NFKC: ligatures -> letters


def norm_words(s: str) -> list[str]:
    import unicodedata

    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKC", s).lower())


def compare(truth: dict[int, str], got: dict[int, str]) -> dict:
    """Character and word error rates on letters/digits only (case, spacing, punctuation
    and hyphenation ignored). Page-level and whole-book."""
    rows = []
    tot_c = tot_ce = tot_w = tot_we = 0
    for n in sorted(truth):
        t = clean_truth(truth[n])
        g = clean_truth(got.get(n, ""))
        tc, gc = norm(t), norm(g)
        tw, gw = norm_words(t), norm_words(g)
        ce = Levenshtein.distance(tc, gc)
        we = Levenshtein.distance(tw, gw)
        tot_c += len(tc)
        tot_ce += ce
        tot_w += len(tw)
        tot_we += we
        rows.append(
            {
                "page": n,
                "chars": len(tc),
                "char_errors": ce,
                "cer": round(ce / len(tc), 5) if tc else (0 if not gc else 1),
                "words": len(tw),
                "word_errors": we,
                "wer": round(we / len(tw), 5) if tw else 0,
            }
        )
    # Order-independent content check: letters missing from / added to each page.
    from collections import Counter

    miss = extra = 0
    for n in sorted(truth):
        ct, cg = Counter(norm(clean_truth(truth[n]))), Counter(norm(clean_truth(got.get(n, ""))))
        miss += sum((ct - cg).values())
        extra += sum((cg - ct).values())
    all_t = norm("".join(clean_truth(truth[n]) for n in sorted(truth)))
    all_g = norm("".join(clean_truth(got.get(n, "")) for n in sorted(truth)))
    return {
        "pages": rows,
        "chars": tot_c,
        "char_errors": tot_ce,
        "cer": round(tot_ce / max(1, tot_c), 5),
        "words": tot_w,
        "word_errors": tot_we,
        "wer": round(tot_we / max(1, tot_w), 5),
        "book_level_cer": round(Levenshtein.distance(all_t, all_g) / max(1, len(all_t)), 5),
        "letters_missing": miss,
        "letters_extra": extra,
        "content_error_rate": round((miss + extra) / max(1, tot_c), 5),
    }


def parse_range(r: str, n: int) -> list[int]:
    if not r:
        return list(range(1, n + 1))
    a, b = r.split("-")
    return list(range(int(a), int(b) + 1))


def render(pdf: Path, pages: list[int], dpi: int, out: Path) -> dict[int, Path]:
    from bookcap.util import run

    out.mkdir(parents=True, exist_ok=True)
    res = {}
    for p in pages:
        dst = out / f"p{p:04d}.png"
        if not dst.exists():
            run(
                [
                    "pdftoppm",
                    "-hide-annotations",
                    "-r",
                    str(dpi),
                    "-f",
                    str(p),
                    "-l",
                    str(p),
                    "-gray",
                    "-png",
                    "-singlefile",
                    str(pdf),
                    str(dst.with_suffix("")),
                ],
                timeout=300,
            )
        res[p] = dst
    return res


def ocr_text_by_page(book) -> dict[int, str]:
    from bookcap.util import read_json

    idx = read_json(book.root / "pages.json")
    out = {}
    for e in idx["pages"]:
        o = read_json(book.root / e["ocr"]) if e.get("ocr") else {"lines": []}
        out[e["index"]] = "\n".join(l["text"] for l in o["lines"])
    return out


def cmd_capture(a) -> None:
    from bookcap import library, imaging
    from bookcap.capture.sim import Faults, SimCrash, SimReader
    from bookcap.config import load_config
    from bookcap.pipeline import Pipeline
    from bookcap.util import dir_size, read_jsonl

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ["BOOKCAP_HOME"] = str(out / "ws")
    cfg = load_config()
    truth = truth_pages(Path(a.truth))
    pages = parse_range(a.pages, max(truth))
    t0 = time.time()
    imgs = render(Path(a.pdf), pages, a.dpi, out / "render")
    t_render = time.time() - t0
    screens = [np.asarray(Image.open(imgs[p]).convert("L"), dtype=np.uint8) for p in pages]
    rng = random.Random(11)
    n = len(screens)
    nexts = 3 * n
    faults = Faults(
        miss_next=set(rng.sample(range(5, nexts), max(1, n // 25))),
        double_next=set(rng.sample(range(5, nexts), max(1, n // 40))),
        delay={k: rng.choice([1.5, 3.0, 5.0]) for k in rng.sample(range(5, nexts), max(1, n // 20))},
        blank_while_loading=True,
        animation_s=0.35,
        focus_loss={int(n * 1.3): True},
        crash_at_press={int(n * 1.6)},
    )
    sim = SimReader(screens, faults, start_index=min(5, n - 1), title="pilot")
    b, _ = library.register(cfg, {"type": "sim", "title": a.title, "author": a.author, "pilot": "capture"})
    log = open(out / "pipeline.log", "a")
    say = lambda s: (log.write(s + "\n"), log.flush())
    t1 = time.time()
    crashed = False
    try:
        Pipeline(cfg, b, say, lambda bk: sim).run()
    except SimCrash:
        crashed = True
        sim.faults.crash_at_press.clear()
        b.load()
        say(f"--- simulated crash at press {sim.presses}; state {b.state}; resuming")
    st = Pipeline(cfg, b, say, lambda bk: sim).run()
    t_pipe = time.time() - t1
    recs = read_jsonl(b.captures_journal)
    import hashlib

    sha = {hashlib.sha256(s.tobytes()).hexdigest(): pages[i] for i, s in enumerate(screens)}
    captured = [sha.get(r["pixel_sha256"]) for r in recs]
    # Identity by sequence of pixel hashes (identical blank pages share a hash).
    expected_seq = [hashlib.sha256(s.tobytes()).hexdigest() for s in screens]
    exact_once = [r["pixel_sha256"] for r in recs] == expected_seq
    got = ocr_text_by_page(b)
    got_by_pdf = {pages[i - 1]: t for i, t in got.items()}
    cmp_ = compare({p: truth[p] for p in pages}, got_by_pdf)
    draft = b.m["artifacts"].get("full_text_draft")
    cmp_d = None
    if draft:
        dt = truth_pages_from_draft(Path(draft["path"]).read_text(encoding="utf-8"))
        cmp_d = compare({p: truth[p] for p in pages}, {pages[i - 1]: t for i, t in dt.items() if i - 1 < len(pages)})
    report = {
        "route": "capture (real engine, simulated reader with faults, real Vision OCR)",
        "state": st,
        "crash_and_resume": crashed,
        "pages_in_book_range": len(pages),
        "screens_committed": len(recs),
        "every_page_exactly_once_in_order": exact_once,
        "identical_page_groups": len(expected_seq) - len(set(expected_seq)),
        "presses": sim.presses,
        "faults_injected": {
            "dropped_turns": len(faults.miss_next),
            "double_turns": len(faults.double_next),
            "slow_renders": len(faults.delay),
            "focus_losses": 1,
            "crashes": 1,
        },
        "suspects": {
            k: sum(1 for s in b.m["suspects"] if s["kind"] == k) for k in {s["kind"] for s in b.m["suspects"]}
        },
        "validation": b.m["validation"],
        "pdf_verify": b.m["pdf"].get("verify"),
        "pdf_bytes": b.m["pdf"].get("bytes"),
        "disk_bytes_book": dir_size(b.root),
        "elapsed_s": {
            "render": round(t_render, 1),
            "pipeline_wall": round(t_pipe, 1),
            "stages": {k: v.get("elapsed_s") for k, v in b.m["stages"].items()},
            "virtual_capture_s": round(sim.clock.now() - 1000.0, 1),
        },
        "ocr_accuracy_raw_page_text": {k: v for k, v in cmp_.items() if k != "pages"},
        "ocr_accuracy_derived_text": {k: v for k, v in (cmp_d or {}).items() if k != "pages"},
        "worst_pages": sorted(cmp_["pages"], key=lambda r: -r["cer"])[:12],
        "book_id": b.book_id,
    }
    (out / "capture_report.json").write_text(json.dumps(report, indent=2, default=str))
    (out / "capture_pages.json").write_text(json.dumps(cmp_["pages"], indent=1))
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "state",
                    "every_page_exactly_once_in_order",
                    "screens_committed",
                    "ocr_accuracy_raw_page_text",
                    "ocr_accuracy_derived_text",
                    "elapsed_s",
                )
            },
            indent=2,
            default=str,
        )
    )


def photo_like(im: Image.Image, rng: random.Random) -> Image.Image:
    """Phone-photo-ish: page on a darker surface, small tilt, uneven light, blur, noise."""
    g = im.convert("L")
    w, h = g.size
    canvas = Image.new("L", (int(w * 1.12), int(h * 1.08)), 90)
    canvas.paste(g, (int(w * 0.06), int(h * 0.04)))
    canvas = canvas.rotate(rng.uniform(-2.5, 2.5), resample=Image.Resampling.BICUBIC, fillcolor=90)
    arr = np.asarray(canvas, dtype=np.float32)
    yy, xx = np.mgrid[0 : arr.shape[0], 0 : arr.shape[1]]
    light = 0.82 + 0.18 * (xx / arr.shape[1]) * (1 - 0.3 * yy / arr.shape[0])
    arr = arr * light + np.random.default_rng(rng.randrange(1 << 30)).normal(0, 4, arr.shape)
    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 0.9)))
    return out.convert("RGB")


def cmd_photos(a) -> None:
    from bookcap import library
    from bookcap.config import load_config
    from bookcap.pipeline import Pipeline
    from bookcap.util import dir_size

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ["BOOKCAP_HOME"] = str(out / "ws")
    cfg = load_config()
    truth = truth_pages(Path(a.truth))
    pages = parse_range(a.pages, max(truth))
    imgs = render(Path(a.pdf), pages, 220, out / "render220")
    rng = random.Random(5)
    shoot = list(pages)
    left_out = None
    if not a.complete:
        left_out = shoot[len(shoot) // 2]
        shoot.remove(left_out)
    reshoot = shoot[len(shoot) // 3]
    spread = (shoot[-2], shoot[-1])
    order = shoot[:-2]
    late = order.pop(5)  # one page photographed out of sequence, at the end
    order.append(late)
    src = out / "photos"
    if src.exists():
        shutil.rmtree(src)
    src.mkdir()
    names = list(range(1000, 1000 + len(order) + 3))
    rng.shuffle(names)
    t = 0

    def save(im, name, rot):
        from PIL import Image as I

        if rot:
            im = im.transpose(I.Transpose.ROTATE_90)
        exif = I.Exif()
        exif[0x0112] = 6 if rot else 1
        exif.get_ifd(0x8769)[0x9003] = f"2026:11:22 10:{t // 60:02d}:{t % 60:02d}"
        im.save(src / f"IMG_{name}.JPG", quality=86, exif=exif)

    k = 0
    for p in order:
        save(photo_like(Image.open(imgs[p]), rng), names[k], rot=(k % 9 == 4))
        k += 1
        t += 7
    a_, b_ = Image.open(imgs[spread[0]]).convert("L"), Image.open(imgs[spread[1]]).convert("L")
    sp = Image.new("L", (a_.width + b_.width + 40, max(a_.height, b_.height)), 252)
    sp.paste(a_, (0, 0))
    sp.paste(b_, (a_.width + 40, 0))
    save(photo_like(sp, rng), names[k], rot=False)
    k += 1
    t += 7
    save(photo_like(Image.open(imgs[reshoot]), rng).filter(ImageFilter.GaussianBlur(1.0)), names[k], rot=False)
    b, _ = library.register(
        cfg,
        {"type": "photos", "path": str(src), "title": a.title, "author": a.author},
        {"expected_printed_range": [int(x) for x in a.expected.split("-")]} if a.expected else {},
    )
    t1 = time.time()
    st = Pipeline(cfg, b, lambda s: None).run()
    idx = json.loads((b.root / "pages.json").read_text())
    got = ocr_text_by_page(b)
    # map pages back to PDF pages via printed numbers (offset from the truth's markers)
    printed = [p.get("printed") for p in idx["pages"]]
    report = {
        "route": "photos (synthetic phone photos of real pages, real Vision OCR)",
        "state": st,
        "photos": len(order) + 2,
        "pages_built": len(idx["pages"]),
        "order_method": idx["order_method"],
        "printed_sequence_seen": printed,
        "duplicates_dropped": idx["duplicates"],
        "page_left_out": left_out,
        "validation": b.m["validation"],
        "suspects": [(s["kind"], s["detail"]) for s in b.m["suspects"]][:30],
        "pipeline_wall_s": round(time.time() - t1, 1),
        "disk_bytes_book": dir_size(b.root),
        "book_id": b.book_id,
    }
    # accuracy on pages present (match each built page to the truth page with the best CER)
    draft = b.m["artifacts"].get("full_text_draft")
    if draft:
        got = {i: t for i, t in truth_pages_from_draft(Path(draft["path"]).read_text(encoding="utf-8")).items()}
    tp = {p: clean_truth(truth[p]) for p in pages}
    matched = {}
    order_seen = []
    for i, txt in sorted(got.items()):
        if len(norm(txt)) < 30:
            continue
        best = min(tp, key=lambda p: Levenshtein.normalized_distance(norm(tp[p])[:1500], norm(clean_truth(txt))[:1500]))
        matched[best] = txt
        order_seen.append(best)
    cmp_ = compare({p: truth[p] for p in matched}, matched)
    report["ocr_accuracy_on_present_pages"] = {k: v for k, v in cmp_.items() if k != "pages"}
    report["worst_pages"] = sorted(cmp_["pages"], key=lambda r: -r["cer"])[:8]
    report["recovered_order_correct"] = order_seen == sorted(order_seen)
    report["page_map"] = [
        {
            "built": e["index"],
            "photo": e["source_ref"]["photo"],
            "half": e["source_ref"]["half"],
            "printed_read": e.get("printed"),
        }
        for e in idx["pages"]
    ]
    report["order_seen_pdf_pages"] = order_seen
    (out / "photos_report.json").write_text(json.dumps(report, indent=2, default=str))
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "state",
                    "pages_built",
                    "order_method",
                    "ocr_accuracy_on_present_pages",
                    "recovered_order_correct",
                    "validation",
                )
            },
            indent=2,
            default=str,
        )
    )


def cmd_pdfroute(a) -> None:
    from bookcap import library
    from bookcap.config import load_config

    cfg = load_config()
    b = library.resolve(cfg, a.book_id)
    truth = truth_pages(Path(a.truth))
    draft = Path(b.m["artifacts"]["full_text_draft"]["path"]).read_text(encoding="utf-8")
    got = truth_pages_from_draft(draft)
    cmp_ = compare(truth, got)
    layer = ocr_text_by_page(b)
    cmp_layer = compare(truth, layer)
    rep = {
        "route": "pdf (preserve-clean)",
        "validation": b.m["validation"],
        "pdf": b.m["pdf"],
        "derived_text_vs_truth": {k: v for k, v in cmp_.items() if k != "pages"},
        "raw_text_layer_vs_truth": {k: v for k, v in cmp_layer.items() if k != "pages"},
        "worst_pages_derived": sorted(cmp_["pages"], key=lambda r: -r["cer"])[:12],
        "stages": {k: v.get("elapsed_s") for k, v in b.m["stages"].items()},
    }
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "pdfroute_report.json").write_text(json.dumps(rep, indent=2, default=str))
    print(json.dumps({k: rep[k] for k in ("derived_text_vs_truth", "raw_text_layer_vs_truth")}, indent=2))


def cmd_live(a) -> None:
    """Score a live UI capture (one screen = one PDF page, e.g. Preview in Single Page view)."""
    from bookcap import library
    from bookcap.config import load_config
    from bookcap.util import read_jsonl

    cfg = load_config()
    b = library.resolve(cfg, a.book_id)
    truth = truth_pages(Path(a.truth))
    recs = read_jsonl(b.captures_journal)
    first = int(a.first_page)
    got = {first + i - 1: t for i, t in ocr_text_by_page(b).items()}
    pages = sorted(p for p in truth if first <= p < first + len(recs))
    cmp_ = compare({p: truth[p] for p in pages}, got)
    # each screen should match its own page better than any neighbour
    misplaced = []
    for p in pages:
        own = Levenshtein.normalized_distance(norm(clean_truth(truth[p])), norm(got.get(p, "")))
        for q in (p - 1, p + 1):
            if (
                q in truth
                and len(norm(truth[q])) > 200
                and Levenshtein.normalized_distance(norm(clean_truth(truth[q])), norm(got.get(p, ""))) < own - 0.1
            ):
                misplaced.append(p)
    rep = {
        "route": "live UI capture",
        "state": b.state,
        "screens": len(recs),
        "pages_expected": a.expected or None,
        "capture": b.m.get("capture"),
        "suspects": [(s["kind"], s["detail"]) for s in b.m["suspects"]],
        "misplaced_screens": misplaced,
        "ocr_accuracy": {k: v for k, v in cmp_.items() if k != "pages"},
        "worst_pages": sorted(cmp_["pages"], key=lambda r: -r["cer"])[:10],
        "validation": b.m["validation"],
        "stages": {k: v.get("elapsed_s") for k, v in b.m["stages"].items()},
    }
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "live_report.json").write_text(json.dumps(rep, indent=2, default=str))
    print(json.dumps({k: rep[k] for k in ("state", "screens", "misplaced_screens", "ocr_accuracy")}, indent=2))


def heading_pages(text: str) -> list[tuple[int, str]]:
    """(PDF page, heading) for every `## ` division heading in a full-text file."""
    text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S).split("\n## Transcription notes")[0]
    out, page = [], 0
    for line in text.split("\n"):
        for m in MARK.finditer(line):
            page = int(m.group(1))
        if line.startswith("## "):
            out.append((page, line[3:].strip()))
    return out


def cmd_text(a) -> None:
    """Compare the derived source text (the summary pipeline's input) with a trusted transcription:
    page-by-page text accuracy and agreement of the division (chapter) starts."""
    from bookcap.config import load_config
    from bookcap.manifest import Book

    cfg = load_config()
    book = Book.open(cfg.books_dir / a.book_id)
    draft = Path(book.m["artifacts"]["full_text_draft"]["path"]).read_text(encoding="utf-8")
    truth_text = Path(a.truth).read_text(encoding="utf-8")
    got, truth = truth_pages_from_draft(draft), truth_pages(Path(a.truth))
    rep = compare(truth, got)
    th, gh = heading_pages(truth_text), heading_pages(draft)
    tp = {p for p, h in th if not h.lower().startswith(("praise", "contents"))}
    gp = {p for p, h in gh if h.lower() != "front matter"}
    rep["divisions"] = {
        "truth": th,
        "derived": gh,
        "truth_starts_missing": sorted(tp - gp),
        "derived_starts_extra": sorted(gp - tp),
    }
    worst = sorted(rep["pages"], key=lambda r: -r["wer"])[:8]
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "text_report.json").write_text(json.dumps(rep, indent=2, default=str))
    print(
        f"pages {len(rep['pages'])} | words {rep['words']:,} | WER {rep['wer']:.4f} | CER {rep['cer']:.4f} | "
        f"content error rate {rep['content_error_rate']:.4f}"
    )
    print(
        f"divisions: truth {len(th)}, derived {len(gh)}; truth starts missing {rep['divisions']['truth_starts_missing']}; "
        f"derived extra {rep['divisions']['derived_starts_extra']}"
    )
    print("worst pages (WER):", [(r["page"], r["wer"]) for r in worst])


def truth_pages_from_draft(text: str) -> dict[int, str]:
    text = text.split("\n## Transcription notes")[0]
    text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)
    parts = MARK.split(text)
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("capture", "photos"):
        s = sub.add_parser(name)
        s.add_argument("--pdf", required=True)
        s.add_argument("--truth", required=True)
        s.add_argument("--out", required=True)
        s.add_argument("--pages", default="")
        s.add_argument("--title", default="Pilot")
        s.add_argument("--author", default="")
        s.add_argument("--dpi", type=int, default=144)
        s.add_argument("--expected", default="")
        s.add_argument("--complete", action="store_true", help="photos: do not leave a page out")
    s = sub.add_parser("pdfroute")
    s.add_argument("--book-id", required=True)
    s.add_argument("--truth", required=True)
    s.add_argument("--out", required=True)
    s = sub.add_parser("text")
    s.add_argument("--book-id", required=True)
    s.add_argument("--truth", required=True)
    s.add_argument("--out", required=True)
    s = sub.add_parser("live")
    s.add_argument("--book-id", required=True)
    s.add_argument("--truth", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--first-page", default="1")
    s.add_argument("--expected", type=int, default=0)
    a = p.parse_args()
    {"capture": cmd_capture, "photos": cmd_photos, "pdfroute": cmd_pdfroute, "live": cmd_live, "text": cmd_text}[a.cmd](
        a
    )


if __name__ == "__main__":
    main()
