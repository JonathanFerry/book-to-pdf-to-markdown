# Architecture

## Layout

```
bookcap/
  cli.py            command line (bin/bookcap)
  config.py         workspace location, limits (overridable in <workspace>/config.toml)
  util.py           atomic writes, fsync'd journals, locks, hashing, subprocess with timeouts
  manifest.py       per-book manifest, state machine, stage records, event log
  library.py        book ids, source fingerprints, duplicate-job detection
  pipeline.py       per-book orchestration: acquire → ocr → analyze → pdf → validate → text → summary
  routes/pdf_source.py   route A: inspect, strip reader markup, repair or rebuild
  routes/photos.py       route B: orientation, deskew, spreads, order inference, duplicates, quality
  routes/epub_source.py  DRM-free EPUB: DRM check, structure, spine text, preserved as is
  capture/engine.py      route C: verified screen-by-screen capture with resume
  capture/macos.py       real reader driver (Apple Books; Preview for harness tests; Kindle experimental)
  capture/sim.py         deterministic reader simulator with fault injection (tests, pilots)
  ocr.py            Vision OCR (cached by image sha256, bounded concurrency), PDF text layer → same JSON
  ocrfix/           recorded repairs of measured Vision failures; every name is importable from bookcap.ocrfix
    wordlist.py       the system word list (is this an English word?)
    quotes.py         garbled closing quotes in the text, the book's vocabulary
    quote_ink.py      punctuation before a closing quote, read from the ink
    columns.py        two dense columns: lines OCR read across the gutter are cut there, each column read in turn
    insets.py         a box or picture set into both columns, the text running round it: told from the columns
    facing.py         a strip of the facing page at the edge of a scan: found, and left out of the copy OCR reads
    pronoun.py        the pronoun "I" that OCR read as the number 1
    lines.py          folios, glyph confusions, line-level repairs (merged, missed, clipped lines; figures)
    reader_text.py    words and lines corrected from the reader's own page text
  analysis.py       reading order, line roles, printed page numbers, quality flags, book-level checks
  pdfbuild.py       searchable PDF: page image + invisible text layer (glyphless Type0 font)
  pdfverify.py      independent PDF checks (3 extractors, search, positions, render, qpdf)
  scorecard.py      text-layer scorecard: PDF text as Preview copies it vs the reader's page text (read-only)
  validate.py       completeness and quality gate → PDF_READY or NEEDS_REVIEW
  review.py         multimodal review queue with import guardrails and token estimates
  structure.py      chapter divisions from the PDF outline or the printed contents page
  structure_text.py divisions from a contents page without page numbers: entries matched to their opener pages
  textexport.py     derived source text (summary-framework part A) with division headings and page markers
  fwtools/check_fulltext.py  checks a Markdown draft (page markers, divisions, front matter)
  queue.py          batches: approval, sequential UI capture, concurrent processing, retries
  status.py         status.json / status.md
native/BookcapNative.swift   Vision OCR, PDFKit check, windows/focus/session, pid-addressed key events, EXIF
tools/check_no_content.py    leak guard (hooks + CI)

contrib/                     the optional personal library workflow; imports bookcap (bookcap loads only handoff.py, when summary_handoff is on)
  bookcap_contrib/
    cli.py            summary, produce, approve, upload, upload-plan, index (bin/bookcap forwards these here)
    handoff.py        the summary hand-off after conversion (summary-handoff.json, SUMMARY_HANDOFF.md) and recording its result
    produce.py        summary production: source gate, write, check, validate, correct, recheck, decide, approve
    agents.py         isolated agent tasks; cli (headless `claude -p`) and session runners; cost ledger; audit
    briefs/           the writer, validator, corrector and recheck briefs (templates, invented examples)
    fwtools/          summary-framework checkers: check_summary (three-level), library_index
    upload.py         Drive upload plan, approval gate, connector requests, verification ledger
  library/            one searchable Markdown file per book, the master index, Drive comparison (docs/LIBRARY.md)
  highlights/         Apple Books highlights into one note per book (docs/LIBRARY.md)
  tools/pilot.py      pilot harness (measures against a trusted transcription)
  bin/bookcap-contrib runs bookcap_contrib.cli with contrib/ on the path
```

## Workspace (outside Git)

```
<workspace>/
  config.toml            limits, Drive folder ids and paths, summary_framework_dir, uploads_enabled = false
  status.json, status.md
  queue/                 batches.json, last_run.json
  leakguard/             denylist.txt, shingles.txt (local only)
  books/<book_id>/
    manifest.json        state, stages, flags, artifacts, resources (atomic rewrite)
    events.jsonl         append-only event log
    captures.jsonl       append-only capture journal (route C)
    pages.json           the unified page list every later stage reads
    source/              read-only copy of the source PDF (+ clean copy without markup)
    captures/ pages/     page images        ocr/   per-page OCR JSON + cache by image sha256
    review/              crops, tasks.json, results.jsonl
    output/              <Title by Author>.pdf, validation.json, analysis.json,
                         Full Text draft - ….md, uncertain.json, summary-handoff.json, order-preview.html
    RECOVERY.md          when paused or failed: what happened and what to do
```

`book_id` = slug of the title + 8 hex of the source fingerprint (sha256 of the PDF bytes; of the
photo names and hashes; of title|author for Apple Books). The same source never becomes two jobs.

## States and stages

```
PENDING → CAPTURING → OCR → VALIDATING → PDF_READY [→ SUMMARY_PENDING → READY_FOR_APPROVAL → APPROVED → COMPLETE]
                 └─────────┴──────┴──────────┴──────────────┴──→ PAUSED | NEEDS_REVIEW | FAILED | SKIPPED
```

| Stage | State | Idempotence |
|---|---|---|
| acquire | CAPTURING | capture resumes from its journal; PDF/photo acquisition re-derives from the source |
| ocr | OCR | cache keyed by image sha256; only uncached images are OCR'd |
| analyze | OCR | pure function of OCR + images |
| pdf | VALIDATING | deterministic bytes (fixed dates, deterministic /ID, an OCR font with a fixed date); never overwrites a different result (`(r2)`) |
| validate | VALIDATING | pure; writes validation.json |
| structure | VALIDATING | pure; writes structure.json (an operator override wins); resets `text` |
| text | VALIDATING | derived file, regenerated; placed like the PDF (below) |
| summary | SUMMARY_PENDING | only with `summary_handoff = true` (contrib `handoff.py`): handoff file; COMPLETE only when an approved summary is recorded |

A stage is marked done in the manifest only after its outputs are written atomically. On every
run, artifacts are re-hashed; a changed or missing artifact resets the stage that produced it.

The files a book's run puts in `output/` for the owner (the PDF or preserved EPUB, the Markdown, its
`uncertain.json`, and the summary hand-off's `SUMMARY_HANDOFF.md` and `summary-handoff.json`) are built in the
book's `work/` folder and moved in by one rule (`Pipeline._place_artifact`). A file there with the same content
is used as it is. The book's own previous file (the path and digest it recorded, unchanged) is replaced in
place by an atomic rename. Any other file, one the owner edited, wrote or renamed into place, is never touched,
and the new file goes beside it as `name (r2).ext` (the next free number); the record, and so the hand-off and
the library build, name that file. A symlink is never the book's own file, whatever it points to: the link and
its target are left, and the new file is written as `(rN)`. Each move is recorded in the manifest as pending
before it is made, so a run killed between the move and its record still finds the file is its own on resume.
A book stopped for review removes its earlier Markdown, `uncertain.json` and hand-off files only as it wrote
them. Versions before 1.3.4 wrote `uncertain.json` and the hand-off files without recording them: a book whose
Markdown such a version recorded takes them as its own on its next run (once), so they are replaced in place. The tool's own working records
(`analysis.json`, `validation.json`, `structure.json`, `order.tsv`, `order-preview.html`) are rewritten under
their names on every run.
Leaving PAUSED / NEEDS_REVIEW / FAILED needs an operator command (`resume`, `accept`, `redo`).

Rebuilding a book gives the same PDF bytes, in its own workspace or a copy of it in another one: the PDF's
date is the book's (its registration, or its source PDF's), the /ID is derived from the content, and the
invisible OCR font, cached in `<workspace>/cache/glyphless.ttf`, has a fixed date. (Before 1.2.0 the font
carried the time the cache was made, so another workspace, or a cleared `cache/`, gave other bytes.) A
workspace whose cached font was made before 1.2.0 keeps it, so its PDFs stay as they were; delete the file to
switch to the fixed font, knowing that a book rebuilt after that gets a new `(r2)` PDF. The same source
registered twice gets two registration dates, so its two PDFs differ in that date. Before 1.3.1 a scanned
PDF that was given a text layer (repair mode) got a random /ID; its first rebuild with 1.3.1 replaces that PDF
in place, since the two differ only in the /ID, rather than adding an `(r2)` copy.

A book slimmed by `contrib/library/slim.py` (it has a `drive_pdf.json`; its source copy, page images, OCR and
local PDF are in the Mac Trash) is left as it is: `run`, `resume` and `batch run` say so and change nothing,
and `redo`, `redo-page`, `rebuild-pages`, `recapture`, `accept`, `strip-lines`, `meta`, `structure set|accept`,
`produce`, `summary prepare` and `regress` refuse (`Book.slimmed`, `manifest.slimmed_notice`). `summary record`
still records a summary; it changes only the manifest (SUMMARY_PENDING → COMPLETE).

## Capture algorithm (route C)

Per screen:

1. **Context check**: reader running, frontmost (else one re-activation, else pause), window title =
   the book, window size = baseline (else restore or pause), display unchanged, screen unlocked,
   display awake, window allows capture (else SKIPPED).
2. **One key event**, posted to the reader's process id (never to "whatever is frontmost"), after a
   last-moment frontmost check.
3. **Adaptive settle**: poll the window (`screencapture -l`) every 0.25 s; the turn is complete when
   two consecutive frames (`limits.settle_stable_frames`) are identical and differ from the previous
   page. A blank frame after a page with content needs four more identical frames (loading placeholder). Nothing changed after 8 s → wait again
   without pressing (late render), then re-check focus and press again (bounded).
4. **Back-step proof**: "previous" must show the last committed screen bit-for-bit, then "next" must
   return to the candidate (one overshoot is corrected). If "previous" shows something else, the
   turn skipped screens: walk back (≤ 8) to the last committed screen and forward again, committing
   the skipped screens in order before the candidate.
5. **Commit**: image renamed into place, sha256 recorded, one fsync'd journal line appended.
   Nothing is deleted; leftovers are quarantined.

**Start**: "previous" must be a no-op (else the book is rewound, bounded). **End**: "next" does
nothing after retries, "previous" still works and shows the screen before the last, "next" returns
to the last, and a reader-reported position (if any) does not contradict. Otherwise PAUSED
(`frozen`, `false_end`, …). **Resume**: a journal line torn by a crash mid-write is moved to
`captures.jsonl.torn` (kept for diagnosis, reported as `journal_torn_tail`); committed files are
re-hashed; the journal is cut at the first bad record; the reader's current screen is matched against the captures (forward replay if
it is behind; a backward search if it is ahead); if it is nowhere near, PAUSED with
`RECOVERY_TARGET.png`.

"Same screen" means bit-identical within a caret-sized tolerance (≤ 0.002 % of pixels may differ by
> 2 grey levels): macOS screenshots of an unchanged window are bit-identical. Looser tolerances were
measured to merge distinct pages and to accept loading placeholders (see docs/TESTING.md).

## Completeness rules

See `bookcap/validate.py`. In short: PDF route = the source itself; capture route = navigation proof
(start, every adjacency, end); photo route = a printed page number read on every page between an expected
first and last printed page, without gaps or repeats. A page whose number was only worked out from its
neighbours doesn't count as read: it could be a picture beside a page nobody photographed. Anything weaker
is `heuristic` → NEEDS_REVIEW. Heuristic checks
(OCR overlap at page boundaries, near-duplicate neighbours, printed-number gaps on captures, chapter
headings) add flags; they never upgrade a book.

**What cannot be proven**: for reflowable Apple Books content without page numbers, the proof covers
every screen the reader shows, in its own order. Content the reader itself withholds (a sample, a
hidden chapter) or renders identically (two identical blank screens) cannot be distinguished by any
screen-based method. Photo sets cannot prove pages outside the expected printed range (e.g.
unnumbered back matter) were photographed.

## Searchable PDF

Each page is the page image (JPEG, greyscale when the page has no colour) at its physical size,
plus an invisible text layer (`3 Tr`) in a generated two-glyph TrueType font through
Type0/Identity-H with a ToUnicode CMap: every BMP character copies and searches correctly; spaces
are real characters. Each OCR line is one text run (one text matrix), each word stretched with `Tz`
to reach the next word, so selection highlights the visible word and every extractor keeps lines
together and in order. Slightly tilted photo lines (≥ 1.5°) are drawn along the line's baseline.

Existing PDFs keep their page content streams byte for byte (verified by hash): markup annotations
are removed from a copy, Title/Author are set, and image-only pages get an overlay text layer.

A PDF's own text layer is kept only when it says what the page prints. Pages are compared with Vision OCR of
the page rendered at 300 dpi: pages spread evenly from the first page with a layer to the last (8 pages, one
in 25 in a longer book, at most 16; the gaps between them differ by one page at most), and every page whose
layer is short for its ink (under 40% of the book's median letters per ink), whatever its length
(`pdf_source.layer_sample`). Each compared page must agree (`pdfverify.layer_check`): 90% of the layer's words
are on the page and 90% of the page's words are in the layer, and the words come in OCR's order or stand where
OCR read them (two columns read across instead of down pass on places). Words that are pixels of a figure
can't be in any layer, and are left out of the page's words (recall, order and places) when the layer lacks
them; a word the layer has where OCR read it is always compared. The layer's words that the page shows as
lettering over a figure (seen: taking the text away changes the page there) and that OCR read nowhere on the
page, or misread in their place (a word of OCR's there like it but not it, "lanterm" for "lantern"), are left
out of the comparison with those misreadings (`pdf_source.lettering_on_figures`, `pdfverify._misread`): how much
of white lettering over a busy photograph Vision reads, and how well, differs between macOS versions, and OCR
is no evidence against what the page itself draws. That is done only when the page compared whole disagrees,
and only while what is left out is a minority: 15% of the page's layer words at most and a third of the
lettering at most (`pdfverify.MISREAD_MAX_SHARE`, `MISREAD_MAX_LETTERING`); past that the page is compared whole,
and a page that then disagrees, while nine in ten of the layer's other words (at least half of its words) are
printed, stops for review (`lettering_held`) instead of being kept or rebuilt. Misreadings are never left out when one letter substitution explains most of them (`pdfverify.substitution`:
"c" in the layer for every "e" OCR reads, a broken font encoding). A figure that covers half the page or more with
most of the page's layer words on it (a paper texture, a tint, a scan's image under traced text, a full-bleed
photograph) is the page's background (`pdf_source.backgrounds`): its words are never lettering. A page's
`precision` is always the whole layer's, before anything is left out, and decides between rebuilding and
review. An invisible layer (OCR's over a scan) is never seen, so its words are always compared; a layer that
says something else than the lettering (other words) has no word like OCR's there, and lacks OCR's words. The
other way round, a layer that lacks such lettering is caught only as far as OCR reads it: it stops for review
once OCR reads enough of the lettering to fail the check, and when OCR reads (almost) none of it nothing shows
that the layer lacks anything, and it is kept. Images that
touch or overlap (a shared edge
within about 1 pt, their spans along it overlapping by half or more) are one picture: a scan cut into strips
or tiles, or a figure in pieces (`pdf_source.picture_regions`). Each compared page with a picture of 1% of the
page or more is rendered four times more at 150 dpi: as it is, without its images on a white and on a black
ground, and without its text (`pdf_source.page_inks`). A pixel is drawn where the two renders without images
agree (a mark of the page's own, of any colour: dark, light grey, yellow or white lettering alike) and picture
or ground where they differ. An OCR word is left out when its centre is on a figure and its box holds no drawn
ink that the page shows (`pdf_source.figure_test`): drawn ink seen on the page that is a fair part of the
page's ink in the box, or, over a busy picture whose light and dark are most of that ink, that covers 8% of the
box across 40% of its rows (lettering; a rule or frame line across a picture's word fills a few rows only). Text or shapes drawn over or under a picture (a tint, a
texture, a faint image, a white strip, a dark banner) stay in those renders and still count. A mark drawn in
the very colour of a fill under the picture (white lettering over a photograph laid on a page filled white)
can't be told from that fill and counts as the picture's. A picture with more than two of the layer's words on
it unseen (invisible, as an OCR layer is, or covered by the image: taking the text away doesn't change the
page there) is the page itself, a scan, and is compared with every word; so is every picture of a page whose
pictures cover half of it or more when one of them is such a scan (`pdf_source.figure_regions`). Images are
found wherever they are drawn: placed, inline, inside forms, and as the cell of a tiling pattern (the filled
area's box). The layer's own words are always looked for among all of OCR's. One page that
disagrees with confident OCR rebuilds the whole book from OCR (`text_layer_replaced`, with the pages, why, and
the command that keeps the layer), except a page whose layer words are printed (nine in ten or more) and whose
disagreement a figure or drawn lettering explains: the words it lacks are mostly drawn as shapes (outlined
lettering, which a correct layer lacks too), or OCR's words on a figure were left out and it still reads in
another order; and a page held for its lettering (`lettering_held`) (`pdf_source.layer_verdict`). Then the layer is kept and the book stops for review (`text_layer_figure_pages`).
The book's `text_layer` option (`redo --stage acquire --text-layer keep|replace`) overrides the check. Only when
OCR itself is weak (confidence under 0.8: Vision reading Greek or Hebrew as junk) and the layer is in a script
Vision can't read is the layer kept unchecked (`text_layer_unchecked`). Pages not sampled are not compared.

## Summary production

See [PRODUCTION.md](PRODUCTION.md). Production stages are recorded under `production.stages` in the
manifest, separately from the capture stages above, and use the book's lock.
