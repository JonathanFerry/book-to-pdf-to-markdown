"""Image validation and comparison.

Why not upstream's dHash: upstream compares screens with a 9×8 grayscale dHash
and calls two screens "the same" at Hamming distance ≤ 5 of 64 bits. On a page
of body text, a 9×8 thumbnail is close to uniform grey, so two *different*
text pages can fall inside that threshold. Three such false matches in a row
end the capture and delete the last three captured pages (see
docs/upstream-audit.md, measured on real book pages). This module instead uses:

* `content_signature`: a 64×64 grayscale thumbnail of the content region —
  equality is judged by mean absolute difference, which distinguishes two text
  pages easily while tolerating antialiasing jitter;
* exact sha256 of decoded pixels for "byte-identical" checks;
* ink / blankness statistics for loading screens, blank pages and protected
  (black) windows;
* Laplacian variance for blur in photographs.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 300_000_000


class ImageInvalid(Exception):
    pass


@dataclass
class ImageStats:
    width: int
    height: int
    mean: float          # 0..255
    std: float
    ink_fraction: float  # fraction of "dark on light" pixels in the content region
    dark_fraction: float # fraction of near-black pixels (protected/black window detector)
    pixel_sha256: str

    @property
    def blank(self) -> bool:
        """Visually empty page (uniform), e.g. a white loading screen or a blank page."""
        return self.std < 3.0 or self.ink_fraction < 0.0008

    @property
    def black(self) -> bool:
        return self.dark_fraction > 0.97


def load_gray(path: Path | str, crop: tuple[float, float, float, float] | None = None) -> np.ndarray:
    """Decode an image fully (raises ImageInvalid on truncation/corruption) and return grayscale."""
    try:
        with Image.open(path) as im:
            im.load()  # forces full decode -> truncated files raise here
            im = ImageOps.exif_transpose(im) if im.format in ("JPEG", "MPO", "TIFF") else im
            g = im.convert("L")
    except Exception as e:  # PIL raises many types for bad data
        raise ImageInvalid(f"{Path(path).name}: {type(e).__name__}: {e}") from e
    if crop:
        w, h = g.size
        l, t, r, b = crop
        g = g.crop((int(l * w), int(t * h), int(r * w), int(b * h)))
    return np.asarray(g, dtype=np.uint8)


def stats(arr: np.ndarray) -> ImageStats:
    a = arr.astype(np.float32)
    mean = float(a.mean())
    std = float(a.std())
    # "Ink" relative to the page background: pixels much darker than the median.
    bg = float(np.median(a))
    ink = float(((bg - a) > 60).mean()) if bg > 100 else float(((a - bg) > 60).mean())
    dark = float((a < 16).mean())
    return ImageStats(arr.shape[1], arr.shape[0], mean, std, ink, dark,
                      hashlib.sha256(arr.tobytes()).hexdigest())


def validate_image(path: Path | str, expect_size: tuple[int, int] | None = None,
                   crop: tuple[float, float, float, float] | None = None) -> ImageStats:
    p = Path(path)
    if not p.exists():
        raise ImageInvalid(f"{p.name}: missing")
    if p.stat().st_size < 64:
        raise ImageInvalid(f"{p.name}: file too small ({p.stat().st_size} bytes)")
    full = load_gray(p)
    if expect_size and (abs(full.shape[1] - expect_size[0]) > 4 or abs(full.shape[0] - expect_size[1]) > 4):
        raise ImageInvalid(f"{p.name}: size {full.shape[1]}x{full.shape[0]} != expected {expect_size[0]}x{expect_size[1]}")
    region = full
    if crop:
        h, w = full.shape
        l, t, r, b = crop
        region = full[int(t * h):int(b * h), int(l * w):int(r * w)]
    return stats(region)


def signature(arr: np.ndarray, size: int = 64) -> np.ndarray:
    im = Image.fromarray(arr).resize((size, size), Image.Resampling.BOX)
    return np.asarray(im, dtype=np.float32)


def content_signature(path: Path | str, crop=None, size: int = 64) -> np.ndarray:
    return signature(load_gray(path, crop), size)


def sig_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Mean absolute difference of two signatures, in grey levels (0..255)."""
    return float(np.abs(a - b).mean())


# Thresholds in grey levels on the 64x64 signature. Calibrated in
# tests/test_imaging.py on rendered text pages: distinct pages of body text
# differ by > 4; re-captures of the same static screen differ by < 0.3.
SAME_SCREEN = 0.6
DIFFERENT_SCREEN = 2.0


def dhash64(arr: np.ndarray) -> int:
    """Upstream's 9x8 dHash, kept only to reproduce the upstream failure in tests."""
    im = Image.fromarray(arr).resize((9, 8), Image.Resampling.LANCZOS)
    a = np.asarray(im, dtype=np.int16)
    bits = (a[:, :-1] > a[:, 1:]).flatten()
    v = 0
    for i, bit in enumerate(bits):
        if bit:
            v |= 1 << i
    return v


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def blur_score(arr: np.ndarray) -> float:
    """Variance of a 4-neighbour Laplacian on a ~1000px-wide copy. Low = blurry."""
    h, w = arr.shape
    if w > 1000:
        im = Image.fromarray(arr).resize((1000, max(1, int(h * 1000 / w))), Image.Resampling.BOX)
        arr = np.asarray(im)
    a = arr.astype(np.float32)
    lap = (-4 * a[1:-1, 1:-1] + a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:])
    return float(lap.var())


def row_profile(arr: np.ndarray) -> np.ndarray:
    """Fraction of ink per row; used to find text bands and gutters."""
    a = arr.astype(np.float32)
    bg = float(np.median(a))
    ink = (bg - a) > 60
    return ink.mean(axis=1)


def col_profile(arr: np.ndarray) -> np.ndarray:
    a = arr.astype(np.float32)
    bg = float(np.median(a))
    ink = (bg - a) > 60
    return ink.mean(axis=0)


def find_gutter(arr: np.ndarray, lo: float = 0.35, hi: float = 0.65) -> tuple[int, float] | None:
    """Find a vertical spread gutter: an ink-free (or shadowed) column band near
    the centre with text on both sides. Returns (x, strength) or None."""
    h, w = arr.shape
    cp = col_profile(arr)
    a0, a1 = int(w * lo), int(w * hi)
    if a1 - a0 < 10:
        return None
    window = max(3, w // 100)
    smooth = np.convolve(cp, np.ones(window) / window, mode="same")
    mid = smooth[a0:a1]
    x = int(np.argmin(mid)) + a0
    left = smooth[int(w * 0.08):int(w * 0.40)].mean()
    right = smooth[int(w * 0.60):int(w * 0.92)].mean()
    if min(left, right) <= 0:
        return None
    strength = 1.0 - smooth[x] / (min(left, right) + 1e-6)
    # A real spread: both halves carry text, the centre is markedly emptier,
    # and the page is landscape-ish.
    if w / h > 1.15 and strength > 0.85 and min(left, right) > 0.01:
        return x, float(strength)
    return None
