# Pilot results and scale-up criteria

Pilot run 2026-11-23 on **book A**: a 208-page trade non-fiction PDF the owner bought (unencrypted,
real text layer, carrying the owner's Apple Pencil markup). It exists in two independent forms: the
PDF and a letter-by-letter verified transcription with page markers, which serves as ground truth.
The book is named only in the local report (outside Git). Every number below was measured with
`tools/pilot.py`; nothing is estimated unless it says so.

## How accuracy is measured

Letters and digits only (case, spacing, punctuation and hyphenation ignored), per page, with
`rapidfuzz` Levenshtein distance. Two figures are always reported, because they answer different
questions:

* **CER** (order-sensitive edit distance / letters): counts a passage that sits on a neighbouring
  page, or in a different order, twice. The transcription moves pull quotes and footnotes after
  their paragraph, so CER against it overstates real errors.
* **Content error** (letters missing + letters extra, order-independent, per page): whether text is
  lost or invented.

Pure OCR error is measured separately: Vision OCR of each page image against the PDF's own text
layer for the same page (same running heads, same layout), which isolates recognition mistakes.

## Results

### Route A: existing PDF (real run, real book)

| Measure | Result |
|---|---|
| Decision | `preserve-clean`: text layer agrees with Vision OCR on 8 sampled pages (median similarity 1.000); 72 reader-markup annotations on 71 pages removed from the copy; page content streams verified byte-identical; original untouched |
| State | SUMMARY_PENDING (PDF_READY passed) |
| Second extraction (poppler vs pypdf) | content agreement min 0.998 over 194 text pages; 6 pages differ only in block order (pull quotes, letter-spaced titles) |
| PDFKit (Preview's engine) | opens; 12/12 sampled mid-line words found on the right page |
| Location references | 194/194 printed-page markers agree with the transcription; 0 wrong |
| Derived text vs transcription | CER 1.84 %, content error **0.44 %** (458 letters missing, 570 extra, of 232,937); inspected: the differences are pull quotes and footnotes placed on the neighbouring page by the transcription, plus kept margin lines |
| Time / size | 28 s end to end (first run); clean PDF 3.3 MB (the 33 MB original was mostly annotation images) |

### Route C engine on real pages: 208-page capture with injected faults

The real capture engine, OCR, PDF builder and validator, driving a simulated reader that shows
book A's actual pages (rendered at 144 dpi from the markup-free copy), with faults injected: 8
dropped page turns, 5 double turns, 10 slow renders with blank placeholders, a page-turn
animation on every turn, 1 focus loss, 1 crash of the capture process mid-book (then resumed), and
a start 5 pages into the book (rewound).

| Measure | Result |
|---|---|
| Completeness | **208/208 pages captured exactly once, in order** (sequence of pixel hashes equal), including 12 identical blank pages; completeness `verified` by navigation proof |
| Recovery | crash at press ~333 → resumed from the journal, no page lost or repeated |
| Faults surfaced in the manifest | 2 multi-screen turns recovered, 4 retried turns, 1 focus loss |
| Searchable PDF | verified: 3 extractors on every page, PDFKit search, word positions, renders vs images, qpdf |
| Pure OCR error (Vision vs text layer) | **CER 0.35 %**, content error 0.22 %, WER 2.25 % (word errors include line-break splits); worst pages: contents page (dot leaders), back cover |
| Derived text vs transcription | CER 1.91 %, content error 0.56 % |
| Location references | 154/194 printed numbers recovered from OCR, **0 wrong**; 40 left unlabelled (never guessed) |
| Time | 15 min of reader time simulated (≈ 4.3 s per page with full verification); 61 s of processing (OCR 8 s, validation 22 s) |
| Disk | 65 MB cache for the book (captures 31 MB), PDF 27.7 MB |

### Route B: photographs (synthetic phone photos of 40 real pages)

Pages rendered at 220 dpi and turned into phone-like photos (page on a darker surface, ±2.5° tilt,
uneven light, blur, noise, JPEG), shuffled file names, capture times out of order (one page shot
last), every ninth photo stored rotated with an EXIF orientation tag, one two-page spread, one
blurred re-shot duplicate; in one run one page left out.

| Measure | Complete set | One page left out |
|---|---|---|
| State | NEEDS_REVIEW | NEEDS_REVIEW |
| Missing page | — | **detected** ("1 page missing: 39 photographed pages for printed pages 1–40") |
| Duplicate re-shot | detected and dropped (sharper kept) | same |
| EXIF rotation, spread | applied; spread split | same |
| Printed numbers read | 23 of 40 (≥ 2 misread) | similar |
| Order | 36 of 40 correct; 4 misplaced at the start; caught as a repeated page number → NEEDS_REVIEW | same |
| OCR (derived text vs transcription) | CER 2.3 %, content error 1.5 % (mostly kept margin lines) | same |
| Time / disk | 63 s; ~300 MB cache for 40 pages | same |

### Live UI capture (real reader, real key presses), 2026-11-23

Book A's markup-free copy open in macOS Preview (Single Page, Zoom to Fit, 760×940-pt window), the
real driver: `screencapture -l` of the window, key events posted to Preview's process, the
reader's own "Page n of 208" read through Accessibility.

| Measure | Result |
|---|---|
| Completeness | **208/208 pages, exactly once, in order**: the reader's own page counter on the committed screens reads 1, 2, … 208 with no gap or repeat |
| Proof | start proven; all 207 adjacencies proven by back-step; end at "Page 208 of 208" after 3 no-op presses with "previous" still working |
| Anomalies | none occurred live (no dropped or double turns, no focus loss) |
| Time | capture 18.0 min for 208 pages (627 key presses, 5.2 s/page with verification); OCR 12 s, PDF 5 s, validation 25 s |
| Pure OCR error (Vision vs the PDF's own text layer) | CER 0.30 %, content error 0.21 % as captured; **0.278 % / 0.155 % after the recorded repairs** (see below) |
| Searchable PDF | verified (pypdf 1.000 mean, PDFKit 0.999, poppler 0.9995; search, positions, renders); PDF_READY → SUMMARY_PENDING |
| Size | PDF 45.6 MB; 344 MB processing cache for the book (full-resolution captures) |

One verifier false alarm was found and fixed: on the contents page poppler reads the columns in a
different order (similarity 0.948, identical letters). Order-only differences are now reported,
not failed; pages whose letters differ still fail.

#### Where the OCR differences come from (live run, 717 differing letters of 235,508)

| Cause | Letters | Fix |
|---|---|---|
| Page numbers: old-style figures read as letters ("12" → "i2"), not seen, or listed at the top where the reference stores them at the end | 424 | corrected only when the page sequence predicts the number; missed ones re-read in the magnified margin and accepted only on an exact match (34 + 11 repairs, all matching the printed page); the position difference remains and is not an error |
| Vision writes Vietnamese-block letters ("ại", "ạẠạ") for closing quotes; never a correct ” | 76 + 16 | removed; a closing `"` written only where a quotation is open on the page (98 repairs) |
| Contents page (number column read as a separate column) and covers | 117 | none needed (order, display type) |
| The reference stores a decorative arrow glyph as the letter "r" | 26 | none: the OCR is right |
| Decorative chapter-opening letter not read (a chapter's first word loses its large initial) | ~12 | flagged for the page reviewer, never guessed |
| Italic capitals misread (J read as F, I as l, f as t) at confidence 1.0 | ~23 | flagged (spell checker + book vocabulary) for the page reviewer, never auto-corrected |

Vision's own settings do not help: language correction off (0.324 %), the older model (0.336 %) and a smaller
minimum text height (0.304 %) were all no better than the default. After the repairs, body-text errors fall from
about 150 to about 88 letters (0.037 %, roughly one per six pages); 20 of the remaining cases are flagged
(2 false alarms: real surnames). Every repair is recorded on its line with the raw text kept.

Not yet shown live: recovery from an interruption (shown in simulation and in the 208-page fault
pilot), and Apple Books itself (Preview stands in for the reader mechanics; Books' page-turn
animation and reflow are covered by the simulator only).

## Scale-up criteria

Chosen so that each one either removes a way of losing pages silently or bounds the cost of a
problem across 80 books. A criterion is "met" only with the evidence named.

| # | Criterion | Evidence required | Status |
|---|---|---|---|
| S1 | No known silent page-loss failure | all fault scenarios end complete-and-exact or paused/needs-review; pilot exactness by hash sequence | **met** (simulated reader, 24 engine tests, 208-page pilot); photo route detects missing pages by count |
| S2 | Reliable interruption recovery | resume after a crash completes exactly | **met** in simulation and the 208-page pilot; a live interruption has not been run |
| S3 | Searchable PDF creation | independent verification passes on every page | **met** (routes A, C-sim; photos pass except where order is uncertain) |
| S4 | OCR quality | screen capture pure CER ≤ 1 %; derived content error ≤ 1 % | **met** for screen captures (0.35 % / 0.56 %); photos 2.3 % / 1.5 %: **not met** (needs review queue use or better photos) |
| S5 | Visual content | every figure/table/formula flagged and queued; spot-check on a figure-heavy book | flags and queue **built and tested on synthetic pages**; **not yet measured** on a figure-heavy real book (book A has almost none) |
| S6 | Uncertain completeness flagged | heuristic evidence never reaches PDF_READY | **met** (tests 15b/15c, 10b, photo pilots) |
| S7 | Correct location references | 0 wrong printed-page references | **met** (0 wrong in routes A and C-sim; unknown left blank) |
| S8 | Queue behaviour | isolation of failures, idempotent rerun, retries, approval | **met** (tests 17, 18 and queue tests) |
| S9 | Bounded resources | limits enforced; per-book disk known | **met** for limits; photo cache (~7.5 MB/page) needs a cleanup step before an 80-book photo run |
| S10 | No accidental upload or leakage | no upload path enabled; leak guard on commit, push and CI | **met** |
| S11 | Live reader validated | ≥ 50 live screens captured exactly once with a known reference | **met** with Preview (208/208, reader counter 1–208); **open** for Apple Books itself |

**Recommendation.** Route A (existing PDFs) can run as a batch now; the capture mechanics are proven live in Preview; EPUB preservation is tested on synthetic EPUBs only, so try one real DRM-free EPUB first. Apple Books
capture should wait for one live Apple Books title, and the photo route needs either an explicit order file
or more work on page-number reading before unattended use.
