# Operator guide

Everything you type, in one place. All commands are `bin/bookcap …` from the repository folder.
`<workspace>` is the folder named `workspace` next to the repository, or `$BOOKCAP_HOME` if set. `<book>` is the book id that `add-…` prints; any unique prefix
works (e.g. the first few words of the title).

## What you do by hand, and what runs unattended

| You do | Runs on its own |
|---|---|
| Decide a source is authorized; for Apple Books, write the authorization note | Everything after the source is registered |
| Photos: shoot the pages (any order); give the expected first/last printed page | Orientation, spreads, order, duplicates, OCR, PDF, checks |
| Apple Books: open the book, leave the Mac **unlocked and awake**, don't touch it during capture | Page turns, verification, recovery from dropped/double turns, end of book |
| Read `status.md` when convenient; act on PAUSED / NEEDS_REVIEW books | Retries of transient failures, skipping finished books |
| Rebuild the library and approve its Drive upload (see "Adding a finished book to the library") | Text extraction, page markers, highlight placement |
| Only when you ask for one book's summary: read `production/REVIEW.md`, approve, authorize uploads | Summary, validation, corrections, recheck, status decision |

UI capture cannot run while the screen is locked, the display sleeps or another user session is
active. `bookcap` keeps the display awake with `caffeinate` while it runs and **pauses** (it does
not pretend to continue) if the Mac locks.

## Commands

### Register a source

```bash
bin/bookcap add-pdf "/path/Book.pdf" --title "Full Title: Subtitle" --author "Author Name"
bin/bookcap add-epub "/path/Book.epub" --title "…" --author "…"     # DRM-free only; kept as is
bin/bookcap add-photos "/path/photo-folder" --title "…" --author "…" --expected-range 1 320
bin/bookcap add-books --title "Title as shown in Books" --author "…" \
    --authorized "Publisher permits a personal copy (their e-mail of 2026-11-23)"
```

* Registering the same source twice returns the existing book (no duplicate job).
* Photos: JPEG, HEIC, PNG, TIFF, WebP; any file names. `--expected-range` lets the system prove the
  first and last pages are there; without it the book ends in NEEDS_REVIEW. So does a book where a page inside
  the range shows no number (a chapter's first page, a blank): the message names those photos, so check that each
  is the page it was taken for, then `accept`. `--order-file` gives an
  explicit order (one photo name per line, `name#left` / `name#right` for spread halves); names that match
  no photo, and photos it leaves out (they go to the end), are printed as warnings and flagged, and an order
  file that names none of the photos is refused. Photos with no
  readable page number stay where capture order puts them among the numbered ones (a title or contents
  page shot before page 1 stays before it) and take a missing number between their neighbours when there
  is one; each one left without a number is flagged with where it went. To change a registered photo
  book's order file or range: `bin/bookcap redo <book> --stage acquire --order-file FILE` (`off` goes back
  to printed numbers) or `--expected-range FIRST LAST`.
* EPUB: a DRM-free `.epub` (or an unpacked EPUB folder) is preserved byte for byte; FairPlay/Adobe-protected
  EPUBs are reported and skipped. Apple Books' own library folder is protected by macOS and is not read.
* Apple Books options: `--rtl` for right-to-left books, `--start current` to begin where the book is
  open instead of rewinding to the first page.

### Process, resume, inspect

```bash
bin/bookcap run <book>        # does every remaining stage; safe to repeat
bin/bookcap status            # table of all books (also <workspace>/status.md / status.json)
bin/bookcap show <book>       # one book's stages, flags and artifacts
bin/bookcap resume <book>     # after you fixed the cause of a PAUSED (or FAILED) book
bin/bookcap qa <book>         # checks every page; writes books/<book>/qa/report.json
bin/bookcap qa <book> --out review.html   # and an HTML page of the flagged pages (outside the repository)
```

A converted book ends at `PDF_READY`: its searchable PDF (or kept EPUB) and page-cited Markdown are in
`<workspace>/books/<book>/output/`, and `run` prints their paths. Nothing more is needed. (With the
optional summary hand-off turned on, see below, it ends at `SUMMARY_PENDING` instead.)

A later run (a `redo`, a changed setting) replaces the book's own PDF and Markdown in place only while they are
as it wrote them. A file you edited, renamed into place, or replaced by a symlink is left as it is, and the new
file is written beside it as `… (r2).pdf` or `… (r2).md`; `run` prints the paths of the book's current files.

A paused or failed book has `<workspace>/books/<book>/RECOVERY.md` saying what happened and what to do. For a capture
that lost its place it also has `RECOVERY_TARGET.png`: open the book at (or near) that screen and
resume; the engine finds its position by itself.

A book slimmed by `contrib/library/slim.py` (its folder has `drive_pdf.json`) has its PDF on Drive and its
working files in the Mac Trash. bookcap leaves it as it is: `run`, `resume` and `batch run` print why and
change nothing, and the commands that would rebuild part of it (`redo`, `redo-page`, `rebuild-pages`,
`recapture`, `accept`, `strip-lines`, `meta`, `structure set|accept`, `produce`, `summary prepare`,
`regress`) refuse. `summary record` still records a summary, which only changes the manifest
(SUMMARY_PENDING → COMPLETE). An EPUB book keeps its EPUB on Drive, not a PDF. `slim.py --book <id>`
exits 1 when it left the named book as it was (not finished, no matching Drive copy, locked). To work on it again, put its files back from the Trash (Finder: Put Back), delete its `drive_pdf.json` and run the command
again; or move its folder out of `books/` and add the source again.

### Fix part of a book without starting over

```bash
bin/bookcap redo-page <book> 47          # re-OCR page 47 only (others come from the cache)
bin/bookcap redo <book> --stage ocr      # re-run OCR and everything after it (never re-captures)
bin/bookcap redo <book> --stage pdf      # rebuild/repair the searchable PDF, then re-validate
bin/bookcap redo <book> --stage validate # re-run validation
bin/bookcap redo <book> --stage acquire  # a PDF, EPUB or photo book: read its source again, then everything after
bin/bookcap redo <book> --stage acquire --text-layer keep     # a PDF: keep its own text layer (replace; check: the default)
bin/bookcap recapture <book> --from 120  # keep screens 1–119, capture again from there
bin/bookcap check-pdf "/any/file.pdf" --find word1 word2   # independent text-layer check of any PDF
```

A line someone else stamped on the pages (a download site's name on its own line) can be left out of the
PDF at the owner's request. Each page line reading exactly that text is painted over with the surrounding
paper and dropped from the text layer and the links. The saved pages are not changed, and a line touching
other print is kept and reported:

```bash
bin/bookcap strip-lines <book> --text "Example.com" --note "why, and who asked"   # then: redo --stage pdf
bin/bookcap strip-lines <book> --clear
```

### Review

```bash
bin/bookcap show <book>                         # see why it is NEEDS_REVIEW
open <workspace>/books/<book>/output/order-preview.html   # photos: inferred order
bin/bookcap accept <book> --note "checked pages 1-10 and the gap at p. 88 is a blank"   # after checking
bin/bookcap review export <book> --max-tokens 100000         # uncertain regions -> agent batches
bin/bookcap review import <book> results.json                # guarded merge of agent results
```

The review agent's definition is `examples/page-reviewer.md`. Copy it to `.claude/agents/page-reviewer.md`,
then in Claude Code from this folder ask it to process a batch file. Imports reject invented or over-long text.

**What stops a book.** For a book captured from Apple Books, validation reads every page of the finished
PDF against Apple Books' own text of that page (`bookcap/readercheck.py`). A page stops the book when half
a line or more of Apple's words is missing from it and from the pages around it (a table's numbers and a
picture's words are read from the page image instead and don't count), or when its letters are badly off;
the book stops when its overall coverage or letters fall under 99%. The rough signals (OCR unsure of a page,
ink without words, two pages alike) stop a book only when Apple's text doesn't settle them: a page whose
text matches Apple's, a page Apple shows no words on either (a picture), a page Apple shows twice (the book
prints it twice) are listed in `validation.json` under `cleared_by_reader_text`, not asked about.

A scan or photo book also stops at a page that looks like two columns read straight across, or where one line in the
middle of the columns was, or where text runs round a box and too few full lines show the columns
(`columns_read_across`: compare the page's text with its image), and when its images show
two facing pages each (`facing_pages`: split the scan into single pages and add it again, or the page numbers cited
are wrong for half the text).

**What a scan's text leaves out.** The picture of a page often shows a strip of the facing page at its edge, with the
cut-off ends of that page's lines. Where three or more of them stand hard against the edge, with a clear band down the
page between them and its own text, they are not read as text: OCR reads a copy without the strip, and the page image
keeps it. Once a book has three such pages, one or two scraps on the same side of another page are enough. The pages
are listed in the manifest under `stages.ocr.facing_strip_pages`, and the words left out in each page's
`ocr/page_NNNN.json` under `facing_strip`. The second reading can pass over a word or a short line of the page itself;
what only the first one had is kept, and listed under `first_reading_kept`.

A file that stops early, as after an interrupted copy, stops the book too, because what is left of it still
looks like a page: a cut-off JPEG or PNG photo (`damaged_photo`) and a PDF page whose text or picture data is cut
off or broken (`damaged_pages`). Get a whole copy and add it again.

**Decisions stay decided, for the finding you saw.** `bookcap accept` prints how many problems it is
accepting and where the full list is, then records each one in the book's `options.accepted_flags` under a
key made of its check, page and a digest of the finding as shown (its detail: the region, the missing
words, the measured rate). The same finding after a rebuild is listed under `accepted_earlier` and does not
stop the book again. A different finding on the same page (another region, other missing text) has a
different key and stops the book. Acceptances recorded before these keys (by kind and page only) are asked
about once more and listed under `reopened_legacy_acceptances`.

### Regression set (before merging a change)

```bash
bin/bookcap regress                 # rebuild the set from saved screens and compare (about an hour)
bin/bookcap regress --update        # after a change is rolled out: the workspace books become the key
bin/bookcap regress --set <id> …    # choose the books (kept in workspace/regression/books.json)
```

The set needs each book's saved screens. If you clear a book's `captures/` to save space, capture it
again before its next regression run. A book slimmed by `contrib/library/slim.py` has its screens in the
Trash, so `regress` refuses it (in `--set`, and in a set chosen before it was slimmed).

Run it before merging any change that can alter a book's PDF or text (OCR, analysis, PDF building, the
reader-text corrections). The key is each book as it stands in the workspace, the reviewed PDF on Drive. A
page whose text changed is judged against Apple Books' text: better or the same is reported as a change;
worse is a difference. Merge only with no differences, and put the summary line in the pull request.

### Batches

```bash
cp examples/batch.example.toml <workspace>/batch-1.toml   # edit; set approved = true when ready
bin/bookcap batch add <workspace>/batch-1.toml
bin/bookcap batch run batch-1
bin/bookcap batch list
```

`batch run` prints a JSON report on standard output (its log goes to standard error), with an `outcome`
for every book in the batch (the state this run left it in, a state it was already held in, or `DEFERRED`
when it was not started, e.g. for low disk space) and lists the ones that need you under `needs_attention`. For each of those, and after every `run` or `resume`, it prints what to do next:
the finished files' paths, or the `bin/bookcap` command that fits the state (`bookcap/hints.py`). Exit codes: **0** every book reached the requested
stage or was already done; **1** at least one book needs attention; **2** an error stopped the batch.
`run`, `resume` and `redo` (one book) exit **0** when the book is converted, **3** when it is held
(PAUSED, NEEDS_REVIEW, FAILED, SKIPPED) and **2** on an error; `produce` does the same.

A book that another bookcap process is working on (a second `batch run`, a `run` in another terminal)
is not touched: its outcome is `BUSY`, it is listed under `needs_attention` and the batch exits 1. Run it
again when the other process has finished.

Limits (concurrency, retries, timeouts, disk, batch size, AI token budget) are in
`<workspace>/config.toml` under `[limits]`; defaults in `bookcap/config.py`.

### Settings in config.toml

`<workspace>/config.toml` is optional; `bin/bookcap doctor` prints the values in use.

| Key | Default | What it does |
|---|---|---|
| `ocr_languages` | `"en-US"` | Apple Vision's recognition languages, most likely first, comma-separated (e.g. `"ru-RU,en-US"` for a Russian book with English). Affects scanned pages and photos; an EPUB or a PDF with a good text layer needs no setting. Must be languages Apple Vision reads on this Mac (`doctor` warns about others; see [Scripts and languages](#scripts-and-languages)). Changing it pauses books still being converted (their pages would be read two ways); finished books are left alone. |
| `summary_handoff` | `false` | `true` turns on the optional summary hand-off: converted books end at `SUMMARY_PENDING` with `output/SUMMARY_HANDOFF.md` (`… (r2).md` beside an edited one; `run` prints its path), and their Markdown header carries the summary framework's fields. Needs `summary_framework_dir`. Changing it later: `bin/bookcap run <book>` writes a finished book's Markdown again with or without the fields (off, it also removes the hand-off files it wrote, if unchanged, and the book goes back to `PDF_READY`); `batch run` leaves finished books alone. `--until SUMMARY_PENDING` with the hand-off off says so, and books stop at `PDF_READY`. |
| `uploads_enabled` | `false` | Allows `upload prepare` (contrib). |
| `[limits]` | see `bookcap/config.py` | Concurrency, retries, timeouts, disk, batch size, AI token budget. |

### Scripts and languages

bookcap is tuned on books in Latin script; that is where most of its tests and all of its real-book runs
are. For other scripts, this is what the tests cover, and nothing more is claimed:

| Script | EPUB | PDF with a text layer | Scan or photos (Apple Vision OCR) |
|---|---|---|---|
| Latin | supported | supported | supported (`ocr_languages` default `en-US`) |
| Cyrillic | supported | supported; the layer is checked against OCR | supported; Vision reads Cyrillic with `en-US` too, `ru-RU` or `uk-UA` is best |
| Chinese (Simplified) | supported | supported | supported with `ocr_languages = "zh-Hans,en-US"` |
| Greek | not tested | kept, **without** an OCR check (see below) | **not supported**: Vision can't read Greek |
| Arabic, Hebrew (right to left) | kept as it is | **not supported** | **not supported** |
| Japanese, Korean, others | not tested | not tested | not tested |

"Supported" means the tests convert generated books in that script (an EPUB, a PDF with a text layer, an
image-only scan) to PDF_READY, with their text and their chapter titles from the contents page or the EPUB's
headings right. Notes:

- **Vision's languages.** `ocr_languages` must name languages Apple Vision reads on your Mac (they vary with
  the macOS version). `bin/bookcap doctor` and each `run` warn about one it doesn't read; Greek (`el-GR`) and
  Hebrew (`he-IL`) are among them.
- **A text layer Vision can't check.** A PDF's text layer is compared with OCR of the page, and a layer that
  says something else than the page, on any compared page, is replaced by OCR, and the run says so and why.
  When the layer is in a script Vision can't read with your `ocr_languages` (Greek always; Chinese without
  `zh-Hans`) and Vision reads the page only as junk, OCR is no evidence, so the layer is kept as it is, and
  the run and `show` say it was not checked. When Vision reads the page confidently (an English page under a
  layer of Greek or Chinese letters, as a broken font encoding gives), the layer is replaced.
- **Layout.** Each compared page must have the same words as OCR both ways (9 in 10 or more), in OCR's
  order or in the same places on the page, so a correct layer in two columns (or any layout OCR reads in
  another order) is kept, and a layer with missing, extra, doubled, foreign or misplaced lines is not.
  That tolerance of about 10% per page means small differences can pass: a layer with 5% of its words
  changed, every number changed, or one to three lines missing per page is kept, so check numbers that
  matter against the page.
- **Figures.** Words inside a picture (a chart's labels, a map, a facsimile, a screenshot, code shown as an
  image) can't be in any text layer, so OCR's words that are pixels of a placed image don't count against the
  layer. Which words those are is told by rendering the compared page once more without its images: a word
  that leaves that render is a picture's; text or lettering drawn over or under an image (a tint, a page
  texture, a faint picture, a map's vector labels) still counts. Nine in ten of the layer's own words must
  still be on the page, but for one exception: lettering of the layer's that the page shows over a picture
  (white words over a photograph) and that OCR misreads or doesn't find is left out of the comparison, while
  it is a minority (at most 15% of the page's layer words and a third of the lettering over pictures). It is
  never left out when one letter substitution explains most of the misreadings (a font's broken encoding),
  nor over a picture the page is set on, one that covers half the page or more and lies under most of its
  text (a paper texture, a tint, a full-bleed photograph): words there are compared like any others. A layer
  that lacks such lettering is caught only as far as OCR reads it. A scan, whose layer lies unseen on its
  image (invisible, or covered by it), is compared with every word.
- **Pages held for review.** Lettering drawn as shapes (outlined labels in a diagram, a logo) is on the page
  but in no text layer, and nothing tells it from a layer that lacks text. When nine in ten or more of a
  page's layer words are printed but the layer lacks words that are mostly drawn as shapes (or, on a page with
  a figure, reads in another order), the layer is kept and the book stops at `NEEDS_REVIEW`
  (`text_layer_figure_pages`) naming those pages. A layer that misses lines of text drawn as outlines stops
  the same way, and so does a page that disagrees in more lettering over a picture than may be left out (see
  Figures) while nine in ten of the layer's other words, at least half of its words, are printed. A known case of a correct layer stopped this way: a raster map with words in it under
  dense vector line work (a grid every 18 pt or closer, or hatching), whose lines count as drawn marks in the
  boxes of the map's words, so those words are not taken for the picture's pixels; a sparser grid (every
  36 pt or more) is kept. Look at the pages, then run `bin/bookcap redo <book> --stage acquire --text-layer
  keep` to keep the layer, or `--text-layer replace` to rebuild the book from OCR of its pages. The same
  option overrides the check for any PDF (`check` goes back to it); when a layer was replaced, the run's
  message names the `keep` command.
- **Right to left.** From a PDF's text layer or OCR, the Markdown would give Arabic or Hebrew lines in the
  wrong order, so a PDF, scan or photo book in which right-to-left letters are 5% of the text or more stops at
  `NEEDS_REVIEW` with "right-to-left text is not supported". An EPUB is not stopped: its text comes from the
  XHTML in logical order. A shorter passage (an epigraph, a quotation) doesn't stop the book: its pages are
  named in the run's log and in `validation.json` (`rtl_passages`) for you to check, and the Markdown marks
  each such page with `⟦issue: right-to-left: …⟧` (its letters or words may be in reverse order).
- **Chinese text** is joined across line ends without a space, as it is printed. A Chinese PDF typeset by
  macOS (Pages, Preview) gives CJK radicals to one text extractor and the ideographs to another (⺠ and 民);
  the checks fold the radicals to their ideographs before comparing.

### Adding a finished book to the library

Once a book is `PDF_READY`, its QA is done and `structure show` looks right, rebuild the library with
the tools in `contrib/library/` and `contrib/highlights/` (commands in [LIBRARY.md](LIBRARY.md)). That writes the book's
library file (full text with page markers, your highlights at the top and marked ★ in the text) and
the master index. Nothing is uploaded unless you authorize it. The book needs a row in the "Have Read" sheet of
your Book List export (`notes_root` in LIBRARY.md) and, for highlights, a highlight note from `contrib/highlights/`.

### Summary production, approval and Drive (optional; details in PRODUCTION.md)

Optional and off by default: an LLM-written summary per book, run only when you want one. It is the
owner's own workflow and lives in `contrib/`; it needs `summary_handoff = true` in config.toml and a
summary framework folder (`summary_framework_dir`), which is not part of this repository. With the
hand-off off, `produce` and `summary prepare` refuse and say which line to add.

```bash
bin/bookcap structure show <book>                     # chapter divisions (contents page / PDF outline)
bin/bookcap structure set <book> divisions.json       # [{"title": "…", "pdf_page": n}, …] when detection failed
bin/bookcap structure accept <book>                   # the detected divisions are right despite a "doubt:" problem
bin/bookcap meta <book> --set category=… read=YYYY-MM-DD [edition="Publisher, 2018"]
bin/bookcap produce <book> --runner cli               # unattended (needs a logged-in `claude` CLI)
bin/bookcap produce <book> --runner session           # stops at AWAITING_AGENT:<stage>; run PROMPT.txt, rerun
bin/bookcap produce <book> --record-usage write 412000 1800 --transcript <agent.jsonl>   # session runner
bin/bookcap produce <book> --redo correct-1           # reset a stage and the ones after it
bin/bookcap approve <book> --note "read REVIEW.md; ok"
bin/bookcap upload plan <book>
bin/bookcap upload prepare <book> --i-authorize-upload   # needs uploads_enabled = true
bin/bookcap upload record <book> --kind book --drive-id … --md5 … --size …
bin/bookcap index                                     # <workspace>/library/INDEX.md (or --out DIR)
```

Re-running production never repeats capture or a finished stage; an interrupted agent's finished
outputs are adopted. The old handoff commands (`summary prepare|record`, `upload-plan`) remain for
compatibility. `summary record` refuses a book that is not finished.

## States

`PENDING → CAPTURING → OCR → VALIDATING → PDF_READY`: a converted book stops at `PDF_READY`. With the
summary hand-off on it goes on to `SUMMARY_PENDING → READY_FOR_APPROVAL → APPROVED → COMPLETE`
(COMPLETE = both permanent files uploaded and verified, or the summary recorded). Also
`PAUSED` (needs you; see RECOVERY.md), `NEEDS_REVIEW` (validation could not prove completeness or
quality; see `show`), `FAILED` (permanent error; RECOVERY.md gives the reason; `resume` retries), `SKIPPED` (not processable:
encrypted, capture blocked, no authorization).

## Where files are

`<workspace>/` (override with `BOOKCAP_HOME`): `books/<book>/output/` holds the searchable PDF,
`validation.json`, `analysis.json`, `structure.json` and the derived source text; `books/<book>/production/`
holds the summary, the chapter analysis, `qc/` (draft_v0, checks, validation, corrections, diffs,
rechecks), `tasks/` (each agent's folder), `REVIEW.md` and `costs.jsonl`;
`captures/`, `pages/`, `ocr/` are the local processing cache. Nothing here is uploaded or committed.

## Keeping private files out of Git

Everything bookcap makes from a book lives in the workspace (`$BOOKCAP_HOME`, else `../workspace`
next to the repository). bookcap, setup, the library scripts and the leak guard share one definition of
it (`bookcap.config.workspace_root`) and refuse a workspace inside the repository, symlinks included; an
old workspace there is not moved for you. `bookcap qa --out review.html` pages embed page images: write
them to the workspace or another folder outside the repository. `.gitignore` also lists workspace file
names at the repository root as a backstop, and the pre-push hook checks every file version and commit
message being pushed, not only the files as they are now.

