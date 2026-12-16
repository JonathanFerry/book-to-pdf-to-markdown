#!/usr/bin/env python3
"""Draw docs/img/before-after.png, the README figure, from the invented demo book.

    .venv/bin/python scripts/readme_figure.py            # macOS; writes docs/img/before-after.png

It runs part 1 of examples/demo.py (a generated 3-page PDF whose pages 2 and 3 are scans with no text
layer) through the real command line in a temporary folder, then draws scanned page 3 before and after
conversion, with the demo phrase selected in the new text layer, and the page-cited Markdown for it.
Nothing outside the temporary folder is read; the labels are filled in from the files it produced.
"""

from __future__ import annotations

import contextlib
import io
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "examples"))
sys.path.insert(0, str(ROOT))

import demo  # noqa: E402  (examples/demo.py)
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

OUT = ROOT / "docs" / "img" / "before-after.png"
PAGE = 3
CROP = (60, 62, 450, 190)  # points on the A4 page: the chapter line and the demo phrase's line
W, PANEL_W, PAD = 1600, 700, 28
INK, MUTED, RULE, SELECT, ACCENT = (32, 33, 36), (98, 102, 110), (214, 218, 224), (120, 170, 255, 110), (37, 99, 235)
SANS = ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf"]
MONO = ["/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/SFNSMono.ttf"]
SYMBOLS = ["/System/Library/Fonts/Apple Symbols.ttf"]  # has the ⟦ ⟧ citation brackets


def load(paths: list[str], size: int, index: int = 0):
    for p in paths:
        if Path(p).exists():
            return ImageFont.truetype(p, size, index=index)
    return ImageFont.load_default(size=size)


def draw_mixed(d: ImageDraw.ImageDraw, xy, text: str, font, fallback, fill) -> int:
    """Draw text, using the fallback font for the citation brackets; return the end x."""
    x, y = xy
    for part in re.split(r"([⟦⟧])", text):
        if not part:
            continue
        f = fallback if part in "⟦⟧" else font
        d.text((x, y), part, font=f, fill=fill)
        x += d.textlength(part, font=f)
    return int(x)


def render(pdf: Path, scale: float, work: Path, tag: str) -> Image.Image:
    dpi = round(72 * scale)
    stem = work / tag
    subprocess.run(
        ["pdftoppm", "-f", str(PAGE), "-l", str(PAGE), "-r", str(dpi), "-png", str(pdf), str(stem)], check=True
    )
    img = Image.open(next(work.glob(f"{tag}*.png"))).convert("RGB")
    x0, y0, x1, y1 = (round(v * dpi / 72) for v in CROP)
    return img.crop((x0, y0, x1, y1))


def page_text(pdf: Path) -> str:
    r = subprocess.run(["pdftotext", "-f", str(PAGE), "-l", str(PAGE), str(pdf), "-"], capture_output=True, text=True)
    return r.stdout


def phrase_boxes(pdf: Path, phrase: str) -> list[tuple[float, float, float, float]]:
    """Word boxes (points) of the phrase in the PDF's text layer, as pdftotext reports them."""
    xml = subprocess.run(
        ["pdftotext", "-f", str(PAGE), "-l", str(PAGE), "-bbox", str(pdf), "-"], capture_output=True, text=True
    ).stdout
    words = [
        (float(a), float(b), float(c), float(e), w)
        for a, b, c, e, w in re.findall(
            r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]+)<', xml
        )
    ]
    want = phrase.split()
    for i in range(len(words) - len(want) + 1):
        if [w[4].strip(".,").lower() for w in words[i : i + len(want)]] == want:
            return [w[:4] for w in words[i : i + len(want)]]
    raise SystemExit(f"the phrase {phrase!r} is not in the text layer of page {PAGE}")


def fade_right(img: Image.Image, width: int = 90) -> Image.Image:
    """Fade the cropped lines into the background at the right edge."""
    bg = Image.new("RGB", img.size, (255, 255, 255))
    mask = Image.new("L", img.size, 0)
    md = ImageDraw.Draw(mask)
    for i in range(width):
        md.line([(img.width - width + i, 0), (img.width - width + i, img.height)], fill=round(255 * i / width))
    return Image.composite(bg, img, mask)


def panel(canvas: Image.Image, x: int, y: int, title: str, note: str, body: Image.Image) -> None:
    d = ImageDraw.Draw(canvas)
    d.text((x, y), title, font=load(SANS, 30, 1), fill=INK)
    d.text((x, y + 42), note, font=load(SANS, 24), fill=MUTED)
    by = y + 90
    canvas.paste(body, (x, by))
    d.rectangle([x - 1, by - 1, x + body.width, by + body.height], outline=RULE, width=2)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bookcap-figure-"))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            r = demo.part1(tmp)
        phrase = r["phrase"]
        src = tmp / "work" / "demo.pdf"
        outdir = tmp / "workspace" / "books" / r["book"] / "output"
        pdf = next(outdir.glob("*.pdf"))
        md = next(outdir.glob("Full Text draft - *.md")).read_text(encoding="utf-8")

        scale = PANEL_W / (CROP[2] - CROP[0])
        before = fade_right(render(src, scale, tmp, "before"))
        after = render(pdf, scale, tmp, "after").convert("RGBA")
        sel = Image.new("RGBA", after.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sel)
        for x0, y0, x1, y1 in phrase_boxes(pdf, phrase):
            sd.rectangle(
                [
                    (x0 - CROP[0]) * scale - 3,
                    (y0 - CROP[1]) * scale - 2,
                    (x1 - CROP[0]) * scale + 6,
                    (y1 - CROP[1]) * scale + 2,
                ],
                fill=SELECT,
            )
        after = fade_right(Image.alpha_composite(after, sel).convert("RGB"))

        before_chars = len(page_text(src).strip())
        after_words = len(page_text(pdf).split())

        # The Markdown for page 3: its marker line and the first sentence after it.
        at = md.index(f"⟦PDF {PAGE}⟧")
        lines = md[at:].split("\n")
        marker_line = lines[0]
        sentence = next(ln for ln in lines[1:] if ln.strip()).split(". ")[0] + "."

        mono, mono_b = load(MONO, 28), load(MONO, 28, 1)
        sym = load(SYMBOLS, 32)
        top = PAD
        body_h = before.height
        md_y = top + 90 + body_h + 70
        H = md_y + 90 + 140 + PAD
        canvas = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(canvas)

        lx, rx = PAD + 12, W - PAD - 12 - PANEL_W
        panel(canvas, lx, top, "Before: a scanned page", f"image only; text layer: {before_chars} characters", before)
        panel(
            canvas,
            rx,
            top,
            "After: searchable PDF",
            f"text layer: {after_words} words; the demo phrase selected",
            after,
        )
        # arrow between the panels
        ay = top + 90 + body_h // 2
        d.line([(lx + PANEL_W + 14, ay), (rx - 22, ay)], fill=ACCENT, width=5)
        d.polygon([(rx - 10, ay), (rx - 26, ay - 11), (rx - 26, ay + 11)], fill=ACCENT)

        d.text((lx, md_y), "After: Markdown, every passage under its page", font=load(SANS, 30, 1), fill=INK)
        d.text((lx, md_y + 42), "Full Text draft - Demo Book by A. Author.md", font=load(SANS, 24), fill=MUTED)
        box = [lx - 1, md_y + 89, W - PAD - 12, md_y + 90 + 140]
        d.rectangle(box, fill=(246, 248, 250), outline=RULE, width=2)
        tx, ty = lx + 24, md_y + 90 + 26
        end = draw_mixed(
            d, (tx, ty), marker_line.split(" ", 2)[0] + " " + marker_line.split(" ", 2)[1], mono_b, sym, ACCENT
        )
        d.text((end + 17, ty), " ".join(marker_line.split(" ")[2:]), font=mono, fill=INK)
        ty += 62
        pre, _, post = sentence.partition(phrase)
        x = tx
        d.text((x, ty), pre, font=mono, fill=INK)
        x += d.textlength(pre, font=mono)
        w = d.textlength(phrase, font=mono)
        d.rectangle([x - 3, ty - 4, x + w + 3, ty + 34], fill=(219, 232, 255))
        d.text((x, ty), phrase, font=mono, fill=INK)
        d.text((x + w, ty), post + " …", font=mono, fill=INK)

        OUT.parent.mkdir(parents=True, exist_ok=True)
        canvas = canvas.quantize(colors=64, method=Image.Quantize.MEDIANCUT)
        canvas.save(OUT, optimize=True)
        print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size:,} bytes, {W}x{H})")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
