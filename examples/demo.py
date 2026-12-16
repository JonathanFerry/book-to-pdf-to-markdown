#!/usr/bin/env python3
"""A complete, self-contained walkthrough of bookcap on generated content.

    .venv/bin/python examples/demo.py            # a few seconds on an Apple Silicon Mac

Part 1 runs the real command line (bin/bookcap) in a temporary workspace:
  1. makes a 3-page PDF: page 1 has a text layer, pages 2 and 3 are scanned images with no text,
     each page carrying its own made-up phrase;
  2. registers it and converts it (OCR on the scanned pages, a searchable PDF, page-cited Markdown);
  3. finds page 3's phrase in the Markdown under its page marker, and in the PDF's text layer;
  4. checks every page with `bookcap qa`;
  5. runs the conversion again to show that finished work is reused, not redone.
Part 2 drives the capture engine against the built-in reader simulator (no reader app, no screen):
  an interrupted capture resumes with every screen exactly once, and a skipped page stops the capture
  instead of passing silently.

No personal data, no capture permission, no uploads and no model access are needed; nothing is written
outside the temporary folder, which is removed at the end (pass --keep to keep it).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PHRASES = [
    "the lighthouse keeper counted nine herons",
    "a copper kettle sang beside the ferry ramp",
    "seventeen lanterns drifted past the granary",
]


def font(size: int):
    from PIL import ImageFont

    for f in (
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size=size)


def page_text(n: int) -> list[str]:
    return (
        [
            f"Chapter {n}",
            "",
            f"On this page {PHRASES[n - 1]}.",
            "The rest of the page is ordinary prose so that the page reads like a page of a book,",
            "with sentences long enough to fill a few lines of type across the measure.",
        ]
        + [""] * 3
        + [str(n)]
    )


def make_pdf(path: Path, work: Path) -> None:
    """Page 1 with a real text layer; pages 2 and 3 as greyscale scans (JPEG, no text layer)."""
    import pikepdf
    from PIL import Image, ImageDraw

    pdf = pikepdf.new()
    helv = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font,
            Subtype=pikepdf.Name.Type1,
            BaseFont=pikepdf.Name.Helvetica,
            Encoding=pikepdf.Name.WinAnsiEncoding,
        )
    )
    for n in (1, 2, 3):
        lines = page_text(n)
        if n == 1:
            ops = ["BT /F1 13 Tf 72 760 Td 20 TL"] + [f"({ln}) Tj T*" for ln in lines] + ["ET"]
            res = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=helv))
            content = "\n".join(ops).encode("latin-1")
        else:
            im = Image.new("L", (1240, 1754), 250)
            d = ImageDraw.Draw(im)
            f, y = font(30), 150
            for ln in lines:
                d.text((150, y), ln, fill=25, font=f)
                y += 50
            jp = work / f"scan{n}.jpg"
            im.save(jp, quality=88)
            st = pikepdf.Stream(pdf, jp.read_bytes())
            st.Type, st.Subtype = pikepdf.Name.XObject, pikepdf.Name.Image
            st.Width, st.Height, st.ColorSpace, st.BitsPerComponent = 1240, 1754, pikepdf.Name.DeviceGray, 8
            st.Filter = pikepdf.Name.DCTDecode
            res = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=st))
            content = b"q 595 0 0 842 0 0 cm /Im0 Do Q"
        pdf.pages.append(
            pikepdf.Page(
                pikepdf.Dictionary(
                    Type=pikepdf.Name.Page,
                    MediaBox=[0, 0, 595, 842],
                    Resources=res,
                    Contents=pikepdf.Stream(pdf, content),
                )
            )
        )
    pdf.save(path)


def bookcap(env: dict, *args: str, ok=(0,)) -> str:
    """Run bin/bookcap, echo the command and its output, return stdout."""
    print(f"\n$ bin/bookcap {' '.join(args)}")
    # the same interpreter as the demo, whether or not the checkout has its own .venv
    env = {**env, "BOOKCAP_PYTHON": sys.executable}
    r = subprocess.run([str(ROOT / "bin" / "bookcap"), *args], env=env, capture_output=True, text=True)
    out = (r.stdout + r.stderr).rstrip()
    print("\n".join("  " + ln for ln in out.splitlines()[:40]))
    if r.returncode not in ok:
        raise SystemExit(f"bin/bookcap {args[0]} exited {r.returncode}")
    return r.stdout


def part1(tmp: Path) -> dict:
    print("=" * 72 + "\nPart 1: a mixed PDF through the real command line\n" + "=" * 72)
    ws, work = tmp / "workspace", tmp / "work"
    work.mkdir()
    env = dict(os.environ, BOOKCAP_HOME=str(ws))
    src = work / "demo.pdf"
    make_pdf(src, work)
    print(f"made {src.name}: page 1 has a text layer; pages 2-3 are scans with no text")
    out = bookcap(env, "add-pdf", str(src), "--title", "Demo Book", "--author", "A. Author")
    book_id = re.search(r"registered (\S+)", out).group(1)
    t0 = time.monotonic()
    bookcap(env, "run", book_id)
    first = time.monotonic() - t0
    outdir = ws / "books" / book_id / "output"
    md = next(outdir.glob("Full Text draft - *.md"))
    pdf = next(p for p in outdir.glob("*.pdf"))
    text = md.read_text(encoding="utf-8")
    want = PHRASES[2]
    at = text.find(want)
    marker = re.findall(r"⟦PDF \d+[^⟧]*⟧", text[:at])[-1] if at >= 0 else None
    print(f"\nthe Markdown ({md.name}) has {want!r} under {marker}")
    if at < 0 or not marker.startswith("⟦PDF 3"):
        raise SystemExit("demo failed: page 3's phrase is not under page 3's marker")
    bookcap(env, "check-pdf", str(pdf), "--find", want)
    bookcap(env, "qa", book_id, ok=(0, 1, 3))
    t0 = time.monotonic()
    bookcap(env, "run", book_id)
    again = time.monotonic() - t0
    print(f"\nfirst conversion {first:.1f} s; the same command again {again:.1f} s (finished stages are reused)")
    return {
        "book": book_id,
        "pages": 3,
        "ocr_pages": 2,
        "phrase": want,
        "marker": marker,
        "first_run_s": round(first, 1),
        "second_run_s": round(again, 1),
    }


def part2(tmp: Path) -> dict:
    print("\n" + "=" * 72 + "\nPart 2: capture faults in the reader simulator (no app, virtual clock)\n" + "=" * 72)
    from bookcap.capture.engine import CaptureEngine
    from bookcap.capture.sim import Faults, SimCrash, SimReader, make_text_screens
    from bookcap.config import Limits
    from bookcap.manifest import Book
    from bookcap.util import NeedsIntervention, read_jsonl

    screens, _ = make_text_screens(12)
    sim = SimReader(screens, Faults(crash_at_press={6}))
    book = Book.create(tmp / "sim-crash", "sim-crash", {"type": "sim", "title": "Sim"})
    try:
        CaptureEngine(book, sim, Limits()).run()
    except SimCrash:
        print(f"capture killed after {len(read_jsonl(book.captures_journal))} committed screens (simulated crash)")
    sim.faults.crash_at_press.clear()
    CaptureEngine(book, sim, Limits()).run()
    n = len(read_jsonl(book.captures_journal))
    hashes = {r["pixel_sha256"] for r in read_jsonl(book.captures_journal)}
    total = len(screens)
    print(f"a new process resumed from the journal: {n} of {total} screens, each once ({len(hashes)} distinct)")
    if n != total or len(hashes) != total:
        raise SystemExit("demo failed: the resumed capture is not every screen exactly once")
    screens, _ = make_text_screens(20)
    sim = SimReader(screens, Faults(jump={8: 12}))
    book = Book.create(tmp / "sim-jump", "sim-jump", {"type": "sim", "title": "Sim"})
    try:
        CaptureEngine(book, sim, Limits()).run()
        raise SystemExit("demo failed: a skipped page did not stop the capture")
    except NeedsIntervention as e:
        kept = len(read_jsonl(book.captures_journal))
        print(f"a page turn that jumped ahead stopped the capture ({e.code}): {kept} screens kept, all before the jump")
    return {"resumed_screens": n, "screens": total, "stopped_at_jump_after": kept}


def main() -> int:
    keep = "--keep" in sys.argv
    tmp = Path(tempfile.mkdtemp(prefix="bookcap-demo-"))
    try:
        r1 = part1(tmp)
        r2 = part2(tmp)
        commit = (
            subprocess.run(
                ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
            ).stdout.strip()
            or "unknown"
        )
        print("\n" + "=" * 72 + "\nSummary\n" + "=" * 72)
        print(
            json.dumps(
                {
                    "commit": commit,
                    "python": platform.python_version(),
                    "macos": platform.mac_ver()[0],
                    **r1,
                    "capture": r2,
                },
                indent=1,
                ensure_ascii=False,
            )
        )
    finally:
        if keep:
            print(f"\nkept {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
