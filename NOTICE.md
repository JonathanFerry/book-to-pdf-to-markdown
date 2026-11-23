# Notice and attribution

personal-book-capture is derived from **book-capture** by Yoichiro Hara
(`https://github.com/masterleopold/book-capture`), used under the MIT licence.

- Upstream commit this work starts from: `ab057b8be306cb6a7ad509bfd5aa57d81e8dc410` (2026-07-27).
- The upstream history is preserved in this repository's Git history; the upstream remote is
  `upstream`.
- The original copyright and permission notice is kept in `LICENSE`, as the MIT licence requires.
- Ideas and code carried over: window capture through `screencapture -l`, CGWindowList window lookup,
  Apple Vision OCR with a multimodal re-read of uncertain pages, EXIF-orientation handling for photos,
  natural filename ordering, Poppler for PDFs.
- Rewritten: capture loop, OCR wrapper, PDF handling, photo import, all orchestration. See
  `docs/upstream-audit.md` for what changed and why.

The glyphless OCR font used in the text layer is generated at run time with fontTools (MIT); the
approach (an invisible text layer in a Type0/Identity-H font with a ToUnicode map) follows the
technique used by Tesseract's PDF renderer and OCRmyPDF.
