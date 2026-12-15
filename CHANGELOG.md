# Changelog

Releases first, newest at the top. Below them, the pull requests behind this repository, oldest first.
They come from the original private development repository, where every change was reviewed and merged as a pull request; the commit history here keeps
one "Merge pull request #N" commit per entry. Book titles and authors are replaced with neutral labels
("Book 01", "A. Author"), as in the commit history. Dates are UTC.

## v1.1.0 — 2026-12-15

Fixes and checks from an outside engineering review of v1.0.0 (#10–#29). Python 3.12 or newer is now
required. Existing books' PDFs and text are unaffected: nothing below changes how they are made.

- Fixed: after a crash halfway through writing a journal line, the next record appended to that
  journal was unreadable and the one after it made the journal fail as corrupt. The torn bytes are now
  moved to `<journal>.torn` before the next append, a final record that only lost its newline is kept,
  and reading a journal never changes it. Found by an outside engineering review.
- Fixed: an operator's `bookcap accept` covered every later problem of the same kind on the same page, so
  a new finding there (another region, other missing text) went straight to PDF_READY. Acceptances are
  now recorded under a versioned key that includes a digest of the finding as shown; a changed finding
  is asked again, acceptances from older keys are asked once more, and `accept` records every problem,
  not only the first 30 it displays. Found by an outside engineering review.
- Fixed: an agent stage's outputs were adopted whenever its files existed and the last audit wasn't
  flagged, so a missing transcript or files edited after their audit still counted. Every audit now
  records the outputs' digests; outputs are adopted only with a clean audit or the operator's noted
  decision (`bookcap produce --adopt-unaudited`) recorded for exactly those files, otherwise the book
  stops for review. Three limits that nothing read (`tool_timeout_s`, `max_agent_usd_per_batch`,
  `ai_token_budget_per_batch`) load with a note, and docs/PRODUCTION.md lists what each limit enforces.
  Found by an outside engineering review (#22).
- `run`, `resume` and `batch run` print what to do next: a converted book's real file paths, or the
  `bin/bookcap` command that fits a held book's state. Found by an outside engineering review (#23).
- The command-line parser is built by one helper per group of commands instead of one long block; a
  dump of the whole parser is identical before and after (#24).
- The web-address rules moved unchanged from `pdfbuild.py` to `webaddress.py`; 1,654 sample cases give
  identical results (#25).
- `examples/demo.py`: a self-contained walkthrough on generated content (convert a mixed PDF, find a
  phrase under its page marker, run QA, show reuse; an interrupted and a skipped capture in the
  simulator), with a recorded run in docs/DEMO.md. The README gains a source/output/citation table and
  how OCR text is repaired (#26).
- Fixed: `bookcap qa` flagged nearly every line of a PDF whose own text layer was kept as off-centre (on
  a real 208-page book, 192 pages): a publisher's boxes follow font metrics, not the letters. Such a
  layer is now judged against its own usual offset per line size; on that book 192 flagged pages
  became 11 (#27).
- Fixed: `bookcap qa` paired the PDF's pages with the book's pages up to the shorter list, so a PDF with
  fewer pages produced a clean-looking report for part of the book; it also crashed on a PDF page whose
  own text layer was kept (`KeyError: 'image'`) and read OCR from a fixed path. QA now stops when the
  counts differ, moves the previous report aside so it never looks current, reads each page's recorded
  image and OCR path (shared with the HTML review), and points EPUB books to their own checks. Found by
  an outside engineering review (#12).
- Fixed: `uploads_enabled = "false"` in config.toml, or `approved = "false"` in a batch file, was read as
  true (a quoted word is a non-empty string). Both now must be real TOML booleans, missing means false,
  and any other value is refused with the file and key named, before anything is registered or queued.
  Limits are checked for type and range, blank capture authorizations and disordered photo page ranges
  are refused, and a bad config.toml is reported without a traceback. Found by an outside engineering
  review (#13).
- Changed: Python 3.12 or newer is required (the pinned NumPy needs it; the README said 3.11). Setup
  checks the interpreter and an existing `.venv` and stops with instructions instead of failing in pip.
  `requirements-optional.txt` pins `openpyxl` for the `library/` and `highlights/` scripts, and `bookcap
  doctor` lists it separately from what conversion needs. Found by an outside engineering review (#13).
- Fixed: registering a PDF with `--rescan` after its preserved copy failed with "book already exists". A
  rescan now gets its own id (`…-rescan`), either order works, a folder name already taken gets a numeric
  suffix, registration runs under a lock, existing ids are unchanged, and re-registering with different
  options is refused instead of silently ignored. Found by an outside engineering review (#14).
- Fixed: the OCR cache was keyed by the image alone, so reading the same image in another language
  returned the first language's result. The key now includes the ordered languages, the recognition
  options and a cache format version; an older entry is reused only when it records the same languages,
  and is never deleted. `redo-page` removes the entry for the file OCR actually reads, and a book whose
  OCR used other languages than config.toml now names pauses and asks for `redo --stage ocr`. Found by an
  outside engineering review (#14).
- README: the claims under "Why trust the output" describe what is tested ("Interrupted runs resume"
  instead of "Nothing is lost"; low-confidence lines flagged instead of "never guessed"), and the
  regression check is labelled as the maintainer's manual step on a private set. Found by an outside
  engineering review (#15).
- CI: no more unclosed-file warnings (144 in a full local run); GitHub Actions pinned to full commit
  SHAs; docs/TESTING.md describes the warning check and the dependency-review routine. Found by an
  outside engineering review (#16).
- Workspace data stays out of Git more reliably: one shared definition of the workspace that refuses a
  location inside the repository (symlinks included); `.gitignore` and the leak guard cover workspace
  file names; the pre-push hook checks every file version and message in the commits being pushed; setup
  keeps a hooks path you set yourself. Found by an outside engineering review (#17).
- Fixed: `batch run` exited 0 whatever happened, put finished and held books in one list, and left out
  captures not started for low disk space. Its report now gives every book an outcome (`DEFERRED` with a
  reason when it was not started) and a `needs_attention` list; it exits 1 when any book needs you. A
  regression check with no books chosen is an error instead of "0 of 0 books with no differences". .
  Found by an outside engineering review (#18).
- Fixed: a photo folder or unpacked EPUB changed after registration was processed under its old identity.
  Both routes re-check the source fingerprint before and after reading it and stop with instructions to
  register it again. Found by an outside engineering review (#19).
- docs/PRODUCTION.md says what stays on this Mac and what an agent can see: conversion makes no model or
  Drive call (now tested), an agent's task folder holds the book's full text, and the CLI's permission
  rules are not an operating-system sandbox (#20).
- Code comments, docstrings and messages refer to "the operator" instead of a named person, and no
  longer cite a private to-do list (#7).
- The 46 test files named by date (`test_fixes_1203d.py`, `test_reader_regressions_1206b.py`, …) are
  renamed by what they test (`test_word_boxes_and_short_misreads.py`, `test_reader_note_numbers.py`, …).
  Test contents are unchanged; older entries below use the old names, and the renaming commit lists
  every old → new pair.

## v1.0.0 — 2026-12-14

First versioned public release. Changes since #133:

- **Drive comparison** (`library/changed.py --remote`): files missing from the Drive for desktop copy
  are now reported as NEW, and each line says what it was compared against, so a lagging mount can't
  lead to a duplicate upload.
- **Reviewed build warnings:** `[structure_ok]` in `library.toml` lists structure warnings that were
  checked and are fine, with the reason. The build reports them as accepted, and warns when an entry
  no longer matches anything. Used for three warnings on two books.
- **Licence:** Apache-2.0 with a NOTICE file (keep it when you redistribute) and `CITATION.cff`. The
  upstream MIT licence stays in `LICENSE-UPSTREAM-MIT` for the code carried over.
- **For outside readers:** README rewritten (sample output, limits, forking and credit); docs no
  longer refer to one person's paths or decisions; `CLAUDE.md` holds only general project rules.
- **Housekeeping:** `.gitignore` covers editor and tool caches and Claude Code's personal files;
  version set to 1.0.0.

The entries below are the pull requests from the original private repository, oldest first.

## #1 — Harden production acceptance, remote upload verification, and summary compression

*Merged 2026-11-24*

#### Changes
- Fail closed when significant findings lack independently verified corrections, or chapter coverage remains thin/missing.
- Require source-grounded recheck evidence; add bogus-fix/thin-chapter regression tests.
- Require downloading actual remote files and verifying hashes/destination for upload records rather than trusting caller-provided checksums alone. Improve duplicate metadata verification.
- Make >20% compression of substantive books require editorial review, and target 8–15% as calibration rather than a rigid quota.
- Expand CI to cover production, EPUB, structure and summary tests.

#### Important follow-ups
- The current summary-framework policy/template are local files **outside GitHub**, so they need matching changes on the Mac before resuming production.
- Live CLI and authenticated Apple Books/Drive operations are not exercised by this PR.
- No book content, uploads, or existing pilot summaries are modified.

#### Review
This PR is intentionally open for review, **not merged**. CI will be checked before recommending adoption.

## #2 — EPUB page maps, PDF links and endnotes, highlight removal

*Merged 2026-11-24*

Capture and EPUB improvements from the 2026-11-24 live tests (Apple Books and a publisher EPUB).

- **EPUB print page map:** fixes a crash (a parser attribute clashed with Python 3.14's HTMLParser) and keeps the markers of pages anchored in text-less files. On a real 207-page publisher EPUB the source text has all 207 printed-page markers and passes check_fulltext.
- **Links:** link boxes are snapped to the OCR words they cover (Apple Books reports frames offset sideways), addresses cut short by the reader are completed from the page text, and validation reads every link back from the finished PDF.
- **Endnotes:** capture records the reader's page text; in-text note references (which Books does not expose as links and OCR drops) are found in it and linked to their notes and back. 9 of 9 on the test book, each matching the publisher's own EPUB links.
- **Print page numbers:** capture keeps Books on digital page numbers (the adjacency proof) and records whether a print map exists.
- **Highlights:** reader highlight fill in Books' own colours is removed from page images (coloured text, figures, shading and unknown tints are left in place and reported); each cleaned page is checked by OCR and the searchable text is read from the original capture. New `bookcap rebuild-pages BOOK` re-derives pages from saved screens.

Tests: unit tests for each part; full suite passes locally.

## #3 — Print labels, smaller PDFs, Apple Books queue runner

*Merged 2026-11-24*

Apple Books capture, ready for queue runs.

- **Print page labels** per screen (verified against a publisher EPUB page map: 92/94 screens matched; the 2 misses were a timing race, fixed), PDF page labels and text markers from them.
- **White theme** for capture, restored afterwards; **smaller PDFs** (text pages as 16-grey lossless: 42 MB → 19.5 MB on the test book).
- **Queue runner** `bookcap books-queue QUEUE.json`: opens owned titles by Apple Books link, captures, closes, resumes, reports. Handles Books' end-of-book cards and pop-up windows, reads each book's own window, resumes reopened books by page number.
- **Validation**: picture pages (drawings, photos) are noted, not review items; link check margin fixed.
- Footer always masked; page numbers taken from Books (print labels, else its own numbers).

Trial: Book 36 and Book 08 captured end to end through the runner and validated.

## #4 — Print-label hardening and link fixes from the three-book review

*Merged 2026-11-24*

Print-label hardening and link fixes from reviewing three captured books.

- **Print labels:** a slow switch to print numbers is retried; print pages never go backwards (a misread is dropped and filled from its neighbours). Re-verified against a publisher page map: 96/97 screens, source text 1–207 complete.
- **Links:** nested and blue-drawn links are found (Books' accessibility tree lists only some), contents entries resolve in reading order (repeated titles, number + title on one page, front matter between neighbours), headings link back to the contents, close matches tolerate an OCR misread but never a different number, in-text chapter references ("chapters 1 – 5", "chapter eight") link to their chapters, line-broken web addresses are joined.
- **Notes:** references after identical words are placed in reading order with longer context.

Three fresh captures rebuilt: all PDF_READY; Freedom and Book 50 have nothing unresolved, Book 08 has 5 links whose target can't be recovered (listed in its report).

## #5 — Links: every contents entry, front matter, heading back-links

*Merged 2026-11-24*

Second link review of Book 08: every contents entry linked (including ones Apple Books neither reports nor draws blue), front-matter entries matched by meaning (About the Author, Other Books, Title Page, Excerpt), chapter headings link back to the contents, OCR look-alike letters normalised. v3 audited link by link: Book 08 77/77, Book 36 20 + 6 notes, Book 50 79 + 9 notes (contents links match the EPUB's printed pages 25/25). Not merged.

## #6 — Index links, link audit, regression set, picture text and figures, text-layer fixes

*Merged 2026-11-24*

Everything since PR #5, from Jonathan's reviews of the three test books (Book 08, Book 36, Book 50). All three are approved and saved as the regression answer key.

#### Links
- Back-of-book index entries link to the screen where each cited print page begins (unit-tested; not yet tried on a real indexed book).
- Link audit in validation (`bookcap/linkaudit.py`): every link's destination is checked for meaning (contents entry opens that title, heading goes back to contents, index number opens that print page, web address complete).
- Visited-link purple repainted as link blue.

#### Searchable text
- Lines level on screen captures; paragraphs of 4+ lines on an even grid with a small gap between lines; a drop-cap first line joins its paragraph; headings and short blocks keep their own boxes.
- Ornaments dropped; display numerals OCR missed recovered from Books' page text; Cyrillic look-alikes fixed ("З Мау" → "3 May").
- Whole lines Vision skipped are re-read on their own (a line full of curly quotes went missing).
- Words inside pictures leave the text layer: soft-edged letters (covers, image title pages, logos, ads) and lines next to non-text ink that Books' own text lacks. Whole-page pictures have no text. Reader captures only.
- Line boxes trimmed to their ink (centred headings no longer select blank space).

#### Figures and covers
- Framed or shaded text boxes are not figures; a picture page is one figure.
- The cover's title and author are read from its OCR and checked against the record.
- `page-reviewer` writes up tables, figures and content images to Master Rules §7 (the redraw test); decorative images are marked `decorative: …` and left out. A content figure without a write-up blocks production; REVIEW.md lists the write-ups.

#### Pipeline
- `bookcap regress`: rebuilds the reviewed books from saved screens and compares links, labels, notes, decision, audit and a rebuild from the finished PDF with the answer key.
- Highlight-removal check ignores stray OCR fragments (a cleaned highlight had been undone).
- PDF-route check: an inked page with no words is a picture page.
- Tried and reverted: page images in strips (did not stop Preview's table detection; +26% size). Preview's own analysis of page pictures (Live Text selection and search, table boxes) is outside the PDF and accepted.

#### Checks
- 155 tests pass (`.venv/bin/python -m unittest discover -s tests -t .`).
- `bookcap regress`: 3 of 3 books unchanged.
- No book content in Git (leak guard clean on every commit).

## #7 — Capture: full-height reader window when a display hides its menu bar

*Merged 2026-11-24*

Fixes short, inconsistent reader windows during capture.

On 11-24 the iPad (Sidecar) display stopped reporting its menu bar, so the capture asked for a window 985 pt tall. macOS still keeps windows below the menu bar, so it clamped the size unpredictably: 956, 935 or 882 pt tall, or refused (a book paused with "could not set the reader window", another with a 1,380 px page). Earlier captures were all 963 pt.

- The window is first placed small at the top of the display; the capture reads where macOS lets it sit and sizes it to the height available from there (959 pt on the iPad display), at the 8.5:11 shape.
- Each book's log now records the display, the target size and the result, so a short window is visible.

Checked live: the restarted six-book trial got a 741×959 window, exactly the target. 155 tests pass.

## #8 — Trial fixes: page numbers, caption links, list markers and blanks, centred selection, highlight over pictures

*Merged 2026-11-27*

Fixes from the supervised trial (Book 34 and Book 25), all reviewed page by page in Preview.

**Capture and queue**
- Queue keeps going when one book fails; the highlight check retries a stuck OCR call.

**PDF**
- Page numbers drawn in the footer as Apple Books does: printed numbers with a print edition, PDF page numbers without one. Index links are off without a print edition, and pages with no text get no number.
- Text pages with link colour stored compactly (Book 25 117 → 46 MB).
- Worksheet, figure and table references link to their captions (Book 25 94 → 249 internal links); the link audit checks them.
- Chapter and contents links fixed; chapter headings link back to the contents.

**Text layer**
- Picture text detected by edge sharpness; cover subtitle lines on a coloured panel leave the text.
- List numbers, bullets, check boxes and fill-in blanks that OCR dropped are put back; rating scales become underscore lines.
- Two printed lines OCR merged into one garbled line are split and re-read.
- Repeated one-word labels ("Kay:") recovered.
- Selection centred on the text: bands hang from each line's measured baseline (drift of 2–3 px down a page now 0.1 px). Reversed headings are measured too.

**Highlights**
- The cleaning check compares lines as sets of letters; text is read from the cleaned page.
- A highlight over a black-and-white picture is divided back out (the SASCI form).

**Checks**
- 166 tests pass; `bookcap regress`: 3 of 3 approved books unchanged.

## #9 — bookcap qa: automatic page-by-page check, and the fixes it found

*Merged 2026-11-28*

Adds `bookcap qa`, an automatic page-by-page check, so review needs only judgement calls instead of rounds of spotting bugs.

**What it checks** (against what Preview actually selects, read from PDFKit through the new native `pdflines` command):
- missed ink: marks on the paper no selection covers (dropped numbers, bullets, blanks, labels)
- text inside pictures
- off-centre or empty selections
- merged lines
- garbled text
- leftover highlight

It writes one HTML review file per book: flagged pages with overlays, a "Questions for you" list from `qa/notes.json`, and 8 random clean pages to check the checks. `--accept` records passed flags so later runs leave them out.

**Pipeline fixes found by its first runs:**
- Diagram labels inside figures leave the text. Tables and text on grey panels stay.
- Chapter numerals, a wrapped "9).", and book-wide speaker labels ("la:") are recovered.
- Blanks: "■ If ____ happens", "____ ≠ ____", and a blank touched by an italic letter.
- The highlight check ignores lines OCR garbled on the original, and retries once.

**Results on the trial books**
- Book 34: 73 → 7 flagged pages.
- Book 25: 57 → 22 flagged pages (mostly tables and Latin quotations, left as questions).
- Tests pass; `bookcap regress`: 3 of 3 approved books unchanged.

## #10 — Fixes from the 2026-11-28 page-by-page QA review

*Merged 2026-11-29*

Fixes for every page Jonathan marked in the QA review of *Book 34* and *Book 25*, plus the four QA-check fixes his passes depended on. See the commit message for the full list.

- Tests: 181 pass (8 new in `tests/test_review_fixes.py`).
- `bookcap qa`: 0 flagged pages in both books (3 problems passed by Jonathan recorded with `--accept`).
- `bookcap regress`: 3 of 3 approved books unchanged.

## #11 — Night-run fixes: keep awake for the whole queue; PDF rescan route

*Merged 2026-11-29*

Why the 2026-11-29 night run stopped, and the fix; plus the PDF rescan route Jonathan asked for (normalise every book through the capture process).

- Root cause: caffeinate was held only during capture; during OCR the display slept and locked at 03:29, WindowServer exited at 03:32:20 and loginwindow closed the session (directLogoutReason: WindowServerExited), killing the run.
- Tests: 182 pass (rescan route test added).

## #12 — Fixes from the 2026-11-29 review of the night run

*Merged 2026-11-29*

Fixes for the 8 patterns Jonathan reviewed after the 2026-11-29 run, plus the iPad capture display.

- Links: contents pages must name headings found elsewhere; no fuzzy matches across numbers; publisher ad text and image links are not entries; bare domains are web links; copyright notice scoring; note links accepted; links over picture text verified.
- Text: check boxes taller than their line; short index entries on list pages; bare list numbers joined; illustrated pages without body text are pictures; drop caps (O, I) and display numerals; running heads (recurring on nearby pages) out of the text layer; a rescanned PDF cover is a picture.
- Grid: runs break at paragraph spacing, split where spacing changes, keep each line on its measured centre.
- Capture: always on the second display (iPad); move before resize; a short left-aligned page is not a spread; resume once after an end-of-book jump.
- QA: ornaments ignored, off-centre threshold 10%, foreign-language quotes, all-picture pages, no highlight check on pictures.
- Not fixed: thin display type (XY pull quotes) still sits low; the attempted fallback was reverted.

Tests: 183 pass. Regression: 3 of 3 approved books unchanged.

## #13 — Close a reader pop-up before failing a verification turn

*Merged 2026-11-30*

A book paused overnight at its last screen: Books showed its \"You finished this book!\" card on every screen of the publisher pages after the point it counts as the end, and the end check's step back compared the screen with the card on it.

- Verification turns (back-step, end check, return_to) close any reader pop-up and look again, only on a mismatch.
- Simulator: finished-card fault. Tests fail without the fix with the same error as the real run, pass with it. 185 tests pass.

## #14 — Close a reader pop-up before matching on resume

*Merged 2026-11-30*

Book 15 retry paused on resume: Books reopened with its \"finished\" card over the last screen, so nothing matched.

- Resume closes any reader pop-up before matching; the backward search looks past one on each screen.
- Test fails without the fix with the same error as the real run, passes with it. All tests pass.

## #15 — Pause when a reader pop-up stays up after it is closed

*Merged 2026-11-30*

Book 15 has the \"finished\" card on 57 kept screens: closing it had no effect and the screen was kept anyway.

- After closing a pop-up, check once more; if one is still up, pause instead of keeping the screen.
- Simulator sticky_card fault and test. All tests pass.

## #16 — Mask a reader card that won't close when it sits in the bottom margin

*Merged 2026-11-30*

Books' \"finished\" card ignores its own Close button on one book's back matter (checked live: the press reports success, the card stays).

- Card bounds read from the accessibility tree; masked white only when it sits in the bottom margin and that area was blank on the last 20 kept screens; otherwise the capture pauses as before.
- Checked on a real saved card screen: card gone, text above intact.
- Simulator tests for both outcomes; all tests pass.

## #17 — Queue: don't open Books for a book whose capture is already complete

*Merged 2026-11-30*

A restarted run opened an already-captured book in Books just to finish its processing; the window sat on the Mac display.

- Books whose capture is done are processed without opening the reader.
- Test fails without the fix, passes with it; all tests pass.

## #18 — Spread check: a lone right-aligned title is one page

*Merged 2026-11-30*

*Book 27* paused at view normalization with "the reader still shows two pages side by side". The probe was a single half-title page: one title line set right of centre, nothing else. That matched the "blank left page facing a printed right page" rule.

- `spread_evidence`: the blank-left rule now needs ≥ 4 text lines (reported as `text_lines`).
- Test: `test_single_page_with_a_right_aligned_title_is_not_a_spread` fails before, passes after.
- All 77 real normalization probes in the workspace, checked with the pipeline crop: none reads as a spread; the Elephant probe (gutter 0.1377, 1 line) now passes.
- Full suite: 190 tests OK.

## #19 — End of book: trailing blank pages are not a frozen reader

*Merged 2026-11-30*

*Book 01* paused at screen 374 with "the reader ignores both 'next' and 'previous'". The book ends with five blank pages (370–374) after an image-description appendix. At the end, 'next' did nothing, and 'previous' showed an identical white page, so the end check called it frozen. Books' page number had in fact gone back.

- `end_probe`: when 'previous' changes no pixels but the reader's page number went back (by at most the retry count), return to the last page by page number, confirm it, and end there. The evidence records the page-number proof. Without that proof it still pauses as before. The `false_end` check (position < total) still applies.
- Test: `test_book_ending_in_blank_pages_ends_by_page_number` fails before (reproduces the frozen pause), passes after.
- Full suite passes.

## #20 — Links: join web addresses split over several lines and pages

*Merged 2026-11-30*

The most common NEEDS_REVIEW flag was "links to an incomplete address": a web address broken across lines was linked from only its first piece. The old join handled only two adjacent blue runs.

Real failures it missed, from 9 books:
- addresses over three lines (*Book 17*, *Book 07*);
- a continuation on the next page (*Book 55*);
- a continuation drawn black (*Book 48* p.137);
- a note number on the row glued in (`https://en.wik47`, *Elephant*);
- two links on one continuation line merged into one.

Changes (`pdfbuild.py`):
- `_chain_addresses`: chains blue address pieces line by line. Only the next line's first word continues the address; the rest of that run becomes its own run and may start the next address. Note numbers are skipped. If the continuation isn't blue, an address-like first word is used instead.
- `continue_across_pages`: an address left open at the bottom of a page continues with the next page's first piece.
- An address that still can't be completed is left as plain text (counted in `web_incomplete`) instead of a link to half an address.
- `join_address`: the break hyphen is dropped in a host name and when the halves make one word (`pro-`+`gram`; plurals count); it's kept in hyphenated slugs and between two whole words (`sleep-`+`polls`). This is a heuristic: a few joins are inherently ambiguous (e.g. `fact-`+`sheet`).

Tests (synthetic pages): three-line address, note number on the row, black continuation, page-end incomplete, across pages, two links on one line, hyphen rules, plurals. Full suite passes. On the real pages every listed case now resolves; *Book 48* p.144 (next line not captured) stays unlinked.

## #21 — End of book: press 'next' again before ending

*Merged 2026-11-30*

Follow-up to #19, prompted by review: could the trailing-blank rule end a book early?

- **Blank pages mid-book (e.g. a chapter ending in two blanks):** not affected. 'next' moves the reader's page number, so the end check never runs. New test `test_blank_pages_ending_a_chapter_mid_book` captures all 16 screens.
- **Real gap:** the end check trusted "'next' did nothing after its retries". If the reader ignores that whole streak of presses, the book ended early. This was true before #19 on any page; #19 extended it to the last of several blank pages. Both new tests fail on main by ending early.

Fix: `_confirm_end`. Back on the last screen, after a 3 s pause and a focus check, press 'next' twice more. If the screen or page number moves, pause with `false_end` instead of ending. Resume continues from the last saved screen; tests prove the resumed capture is complete with no gaps or repeats. Cost: about 20 s per book.

The sim can now omit the page total (`report_total = False`), as Apple Books does.

Full suite passes.

## #22 — End re-check for finished captures

*Merged 2026-11-30*

Captures made before #21 could have ended early if Books ignored a streak of "next" presses. Of 81 captures, about 19 end on a last screen that doesn't prove the end on its own (a picture, a blank, notes, mid-text). This adds a way to re-check them on tonight's run.

- Queue items with `"recheck_end": true` (plus optional `"book_id"` to name the exact capture) open the finished book, run `Pipeline.recheck_end()` and close it.
- `recheck_end` reruns the capture engine from the last saved page: resume jumps there by page number, then the end check with #21's extra presses decides.
  - **confirmed**: only `capture.end_recheck` is recorded. No stage, artifact or state changes, and the book isn't opened again on later runs.
  - **more pages**: the capture is reopened (the print page map facts are kept), the rest is captured, and the book is rebuilt from every screen. If the re-check itself paused, the book is paused and the next run resumes it.
  - **needs attention**: the reason is recorded; the book's state is unchanged.
- `_capture_driver()` is factored out of `_acquire_capture`; the queue's open-book steps are factored into `_open()`.

Tests (sim, macOS): a real end is confirmed with identical stage attempts and PDF hash; a 6-screen capture whose book really has 8 screens gets the 2 missing screens and an 8-page rebuild. Queue: open, re-check and close; a confirmed book isn't reopened; a non-finished book is left alone. Full suite: 205 tests OK.

## #23 — Resume restores the last saved page number

*Merged 2026-12-01*

A resumed capture started with no page number for its last screen, so PR #19's blank-ending check and the mid-book identical-blank check could not use it. Book 01, resumed on its five trailing blank pages, paused as "frozen" again.

- `run()` sets the page number from the last committed screen's journal record after `locate()` proves the position.
- Tests (failing before): resume on trailing blank pages ends by page number; resume just before mid-book blank pages keeps them.

Full suite: 207 tests OK.

## #24 — Resume replay closes the finished card before comparing

*Merged 2026-12-01*

The resume's replay-forward step compared each turn with the saved screen without closing Books' "finished" card, which every other verifying turn closes (`_past_overlay`). An end re-check that reopened one screen before the end paused as "replay to the last committed screen diverged" (Book 19, twice overnight).

- Replay uses `_past_overlay` like the other verifying turns.
- Test (failing before): finished book reopened a screen before its end with the card on the last screen.

Full suite OK.

## #25 — Resume/end re-check: accept a re-rendered saved screen on the same page number

*Merged 2026-12-01*

#### Why
The 12-01 end re-checks of *Book 32* and *Book 19* stopped as "needs attention" three times each, although a hand probe proved both ends. Reopened, Books redraws their pages with faint pixel drift (up to 0.9 % of pixels, never more than 30 grey levels), so the strict same-screen test (`PIXEL_DELTA` 2, `SAME_FRACTION` 2e-5) never matches the saved screens.

#### Change
- `rerendered()`: no pixel more than 32 levels off, and mean brightness within 1 level.
- `CaptureEngine._matches_saved()`: a strict match, or `rerendered()` **and** the reader's page number equal to the one saved with that screen. A matched re-render becomes that screen's reference for the rest of the session, so later checks stay strict.
- Used where a live screen is compared with a screen saved in an earlier session: the resume `locate()` (at last, replay forward, walk back) and `end_probe`'s "previous" check. Same-session comparisons are unchanged.

#### Why not just loosen the thresholds
Measured across all captured books, the closest real neighbouring pages (*Book 59* 575–579, *Book 01* 370–374) differ in as few pixels as the drift does (4.6e-5 beyond 2 levels), but always by more than 32 levels. Pixel drift alone never matches. Without a saved page number, only the strict rule applies.

#### Tests
- `test_end_recheck_on_a_redrawn_book`: new sim fault `rerender_drift`. Fails on main, passes here.
- `test_redrawn_screen_needs_the_same_page_number`: drift without page numbers still pauses.
- `test_rerender_match_rejects_real_differences`: neighbouring text screens, a caption change and a grey placeholder versus a white page are all rejected; drift is accepted.
- Real screenshots: all 4 drifted Book 33/Book 20 screens are accepted, and the 4 closest real page pairs are rejected.
- Full suite: 211 tests OK.

## #26 — Drop doubled OCR lines; fix contents links to menus and list pages

*Merged 2026-12-01*

Two fixes from the 12-01 review triage.

**Doubled OCR lines.** `split_merged_lines` cuts a tall garbled line into its two printed lines and re-reads each. Often OCR had also returned one of those lines cleanly on its own (a chapter's first lines beside a drop cap), so the text layer held it twice. A split half is now dropped when a clean line sits in the same place, spans nearly all of it, and reads nearly the same. In the saved OCR this affects 45 lines in 13 books. A clean line that holds only the end of the printed line doesn't count, because the split half has words it lacks (2 such cases seen).

**Contents links.**
- A short menu (one or two pages) that the main contents links to, such as a P.S. section's list, now has its own reading order. Before, its entries had to land after the main contents' last target, so they went unlinked or wrong ("About the Author" opened the publisher's address page).
- A main-contents entry can open a page that is itself a list of links ("Also by A. Author"), when the entry is that page's heading. Before, it landed one page early.

A replay of link placement over all 85 linked books (old vs new code) changed only these: Book 47 (P.S. menu, 2 "Also by" titles now open their blurb pages), Book 01 "Also by", Book 32 "A Preview of…", Book 37 "Footnotes", and Notes/Index fixes in Book 14, Book 10 and Book 12. Each changed target was checked against its page's heading.

Tests: `tests/test_split_merged_dupes.py`, `tests/test_contents_runs.py`. Both fail on the old code. Full suite passes.

## #27 — Rescan of photographed pages: keep their text searchable

*Merged 2026-12-01*

A rescanned PDF runs through the reader-capture steps. One of them moves words with soft edges out of the text layer, treating them as a picture's words; that works because a reader draws its own type crisp. A PDF of photographed or scanned pages has soft type everywhere, so every page became a "picture page" and the PDF's text layer was nearly empty. A 202-page photographed guide came out with 513 searchable words, while Vision had read about 7,000 lines.

For a rescan, when that rule would turn more than half of the text pages into pictures, the book's pages are photographs or scans. The rule is then skipped for the whole book, and `figure_text_skipped` records why. A rescanned digital PDF with crisp type (Book 18) is unaffected: the rule still runs there.

Test: `test_rescan_of_photographed_pages_keeps_their_text` uses blurred image-only pages. It fails on the old code (all 15 lines moved out) and passes now. Full suite passes.

## #28 — Photographed rescans: keep figure-area words in the text layer

*Merged 2026-12-01*

Follow-up to #27. After OCR, the analyze stage moves words inside detected figures out of the text layer (`figure_text_out`, `facing_figure_out`). On photographed pages the paper is grey and uneven, so a figure's box also takes in the captions, body paragraphs and running heads around it. After #27, the photographed guide still had 1,232 lines moved this way. Whole pages ended up with no text (a chapter's opening paragraph; a photo caption).

When OCR has already found the book's pages photographed or scanned (`figure_text_skipped`, from #27), these two steps are skipped too. A diagram's labels then stay searchable, which is normal for a scanned book. The cover rule and running-head marking still run.

Test: the photographed-rescan test now runs with a figure step that moves every line out. It fails on the old code (text layer empty) and passes now. Full suite passes.

## #29 — Keep index text with blue links; read footnote-only pages; drop half-line re-reads

*Merged 2026-12-01*

#### What was wrong

- **Index and notes text dropped from the searchable layer.** `separate_figure_text` measures how soft a line's letter edges are, to tell a picture's words from the page's own. On a line that mixes black type with blue link type (an index entry, "Zajonc, Robert, 77, 159"), the blue letters sit between the black and the paper and read as soft mid-tones, so the whole line counted as picture text. A library-wide comparison found 5,268 lines in 54 books affected. Most are index and notes pages, for example *Book 03* pp. 166–216, *Book 14*'s index, *Book 01*'s index and *Book 10*'s notes. The checker only flagged a few of them (`ink_without_text`).
- **Footnote-only pages read as empty.** Vision returns nothing for a page holding only a short footnote in small type (*Book 02* pp. 234 and 236). `recover_missed_lines` already re-reads skipped ink, but it needed 3 or more lines on the page to know a line's size.
- **A half-line re-read kept next to the clean line** (*Book 29* p. 24). `_same_line` compared the half with the whole line's text.

#### Changes

- `ink_softness`: each ink (neutral, coloured) is measured on its own levels, and the crisper ink counts when it holds a real share of the line. A line in a single ink measures exactly as `edge_softness` does: the maximum difference across a full one-ink page is 0.0.
- `recover_missed_lines(book_line=...)`: on a page with fewer than 3 lines, it uses the book's median line size. Only bands shaped like a few lines of type are read: at most 5 lines tall, at least half a line wide, and ink density no more than 0.3.
- `_same_line`: also compares against the stretch of the clean line under the half.

#### Checked

- Softness replay on every page with picture text in the library: 5,268 lines turn crisp. Samples are index and notes entries. In *Book 38*, crisp images of documents also turn crisp. Only 28 lines turn soft, all borderline (1.28 to 1.31) and almost all already outside the searchable text.
- Footnote recovery dry run on every page with fewer than 3 OCR lines: 4 pages gained text, all genuine (*Book 02* pp. 234 and 236, *Book 16* p. 271 footnote, *Book 32* p. 385 photo caption).
- New tests in `tests/test_sparse_and_ink.py` and `tests/test_split_merged_dupes.py`. They fail on main and pass here, and the full suite passes (225).

## #30 — Checker: stop flagging covers, display openers, split headings and front matter

*Merged 2026-12-01*

#### Why

The 12-01 triage found that most NEEDS_REVIEW flags were the same few false alarms:

- covers and part or chapter openers with only a few words (*Book 53*, *Book 12*, Book 09, *Book 66*);
- contents entries whose heading is set over several lines (*Book 14*'s "PART 6", the *Book 05*'s wrapped Margin Manifesto title);
- dedications without a heading (*Book 40*, *Book 48*, *Book 65*, *Book 17*);
- a title page the ebook prints twice (*Book 57*);
- an address the book itself prints broken off (*Book 37*).

#### Changes

- `analysis.calm_display_pages`: `near_empty_ocr` becomes `display_page` (info) on the cover, or when the page's largest searchable line is at least 1.8× the book's usual line height. Measured on the flagged pages, display openers are 2.0–7.8× the usual height. Table pages and pages that lost their text are body-size, so they keep the flag on purpose. The *Book 03* index bug looked like that.
- `analyze_book`: a short page at the front that repeats another front page becomes `repeated_publisher_page` (info).
- `linkaudit`: contents entries now pass in three cases:
  - the target page's top, read as one run, starts with the entry;
  - the entry has 7 or more words and appears anywhere on the page with hyphen-broken words joined;
  - Dedication, Title Page or Epigraph opens a short front-matter page before the first chapter.
- `pdfverify`: a low similarity on page 1 with ≥ 0.85 letter overlap is reported as order-only.
- `pdfbuild.add_links`: an `http(s)` address ending in "-" is left as plain text and counted in `web_incomplete`.

#### Checked

- Audit replay on all 85 linked books (main's links): exactly 6 flags disappear, each confirmed on the page image. Those are the four dedications, *Book 14* PART 6 and the *Book 05* Margin Manifesto. *Book 23*'s wrong "BY THE WORLD AROUND YOU" target stays flagged; the 7-word minimum is there for it.
- New `tests/test_checker_calm.py`: 4 tests fail on main (the fifth checks that wrong targets are still flagged). The full suite passes (223).

## #31 — Contents links: split chapter openers, notes headings, wrapped entries

*Merged 2026-12-01*

#### What was wrong

- ***Book 20*** had no chapter links on its contents page. Its entries read "Chapter 6: Aging, the Skin…", but the openers print "CHAPTER 6" and the title on separate lines. Only 3 of 23 entries matched a heading, so the page wasn't recognised as a contents page. Its in-text "chapter six" references then fell through to the notes headings "Chapter 6".
- ***Coddling*** sent chapters 3–13 to the notes section. "Epigraph" and "INTRODUCTION | The Search for Wisdom" matched notes headings first, and contents order forced every later entry after them. Only chapter 10 was flagged.
- **Many other contents pages had unlinked entries** that the checker never saw.

#### Changes (`pdfbuild.add_links`)

- `_split_hits` (shared): an entry naming number and title matches an opener that prints them on separate lines, and a prefix such as INTRODUCTION is handled the same way. It counts toward recognising a contents page only for an entry set as a line of its own.
- `notes_zone`: a "Notes"/"Endnotes" heading page and the run of numbered-note pages after it. Contents entries don't open it unless they name notes, references, sources and the like.
- Wrapped entries: a second line opens the entry's page when the first line ran out to the margin and this one is indented under it, or when it starts in lower case. This doesn't apply to a line with its own heading page or one starting with a spelled-out number.
- The front-matter fallback doesn't pick page 1 except for Cover or Title Page.

#### Checked

- Replay on all 85 linked books: 597 links change against main.
  - Every changed target was checked automatically for whether the target page's heading shows the entry. The rest were reviewed by hand: chapter headings linking back to the contents, and front matter.
  - New links include every chapter of *Book 04*, *Book 21*, *Book 46*, *Book 49*, *Book 14*, *Book 10*, *Book 12*, *Book 29* and others. *Book 20*'s chapter references now open the chapters, and *Coddling*'s, *Book 48*'s, *Book 41*'s and *Book 24*'s contents leave the notes.
  - 13 links disappear. Each one was wrong: notes headings linking back to the contents, or entries that opened notes pages.
- New tests in `tests/test_contents_runs.py`. The split-opener and notes-heading tests fail on main, and the full suite passes (221).

## #32 — Read single images through one OCR helper per process

*Merged 2026-12-01*

#### What happened

On 2026-12-01 the Mac's login session ended twice in the middle of rebuilds (17:46 and 23:49). It looked like the computer had shut down. The system log at 23:49 shows the cause:

- In the 2 minutes before, the rebuild launched `bookcap-native` **2,934 times** (~25 a second). Most launches came from `native.call("ocr", …)` re-reading small strips of a page.
- Each launch registers with the window server, because the binary links AppKit for its capture commands. WindowServer logged **5,607** permission checks in that window.
- WindowServer stopped responding at 23:48:40. launchd tore it down at 23:49:00 and started a new one, which ends the login session and closes every app. No system sleep was recorded.

#### Change

`native.call("ocr", IMAGE, [--lang L] [--no-correction] [--revision N] [--min-height F])` now uses a long-lived `bookcap-native ocr-batch` helper. There's one helper per option set and Python process, and the language is sent per job.

- Results are the same: on real pages they are byte-for-byte equal to the spawn path.
- A helper that dies, hangs past the timeout or loses its pipe is replaced on the next read.
- `BOOKCAP_OCR_SPAWN=1` restores the old one-process-per-image path.

#### Checked

- `tests/test_ocr_helper.py`: many reads use one process and spawn nothing, the results equal the spawn path, a killed helper is replaced, and a bad image raises while the helper survives. The tests fail on main and pass here. The full suite passes (236).
- Real run: `redo book-13 --stage ocr` on this branch launched 0 per-strip helpers. WindowServer logged ~440 permission checks over 3¼ minutes, with the test suite and other apps running alongside, against 5,607 in 2 minutes before the crash.

## #33 — Triage fixes 12-02: contents targets, openers, indexes, duplicate lines, checker

*Merged 2026-12-02*

#### Why

The 12-02 triage of the 21 books still flagged after the 12-01 rebuild (`Review triage 2026-12-01.md`) found several real bugs and a set of recurring false alarms. This PR fixes both.

#### Changes

**OCR:** `drop_reread_duplicates` handles one printed line read twice: Apple's own reading plus our re-read of a merged line. It runs only when both copies sit on the same line and read alike.
- When one copy is a part of the other and lies inside it, the part goes.
- When both span the line, the copy with fewer dictionary words goes.
- A part that runs past the line's end is kept, because it holds words the other copy lacks.

Library scan: 10 lines in 7 books, each verified (*Book 29* p. 24, *Book 02* pp. 107 and 191, *Book 05*, *Book 48*, *Book 40*, *Book 61*).

**Contents and links (`add_links`):**
- **Opener beats mention.** A page that opens with the heading beats a page that names it further down. This applies to the main contents run only, and the first-three-lines check includes hyphen-broken headings ("CHAP-" / "TER 5").
- **No paragraph matches.** A title that starts and ends inside a full-width mixed-case line (a paragraph's first line) isn't a heading match.
- **Spaced and spelled-out chapters.** `_norm_words` splits letter-spaced "CHAPTERONE" and strips accents and look-alikes ("ı", "ł", "ø"). The chapter-number match accepts spelled-out numbers.
- **Contents-line repairs:**
  - a link fragment inside a numbered contents line is widened to the whole line;
  - a continuation must start its line;
  - an epigraph quoted under a chapter title gets the title's target;
  - prose lines (ending in a hyphenated break, or starting in lower case) aren't added as entries.
- **Index detection:** it counts only lines narrower than half the page, and recognises indexes that cite sections.
  - Section numbers aren't linked as pages.
  - In a section-citing index, an entry matched on another index page is unlinked.
  - Bare-number handling for note pairing still uses the old, broad test, so note pairing is unchanged.
- **Notes-section exclusion** applies to the main contents run and to title-like entries of 3 or more words.
- **Note-mark words on body pages** keep their notes targets.

**Checker:**
- `linkaudit` accepts a note link whose note links back, and a heading found under a chapter label.
- `calm_display_pages` treats a picture covering 35% or more of the page, plus its caption, as a display page.
- `pdfverify` skips the cover in the word-position sample.
- `add_links` leaves an address with no dot in its host as plain text.

#### Checked

- **Link replay on all 85 linked books against main:** 318 changes in 21 books (52 new, 38 moved, 228 removed).
  - About 170 of the removals are citation numbers in notes ("April 18, 2017" → p. 18, "Journal of Examples, 33, 393-418" → p. 33), confirmed on the pages. The rest are index sub-entries in *Book 12*'s section index, one broken address and an alphabet strip.
  - New and moved links were checked against their page headings. Highlights: *Book 40* (13 chapters), *Book 41* (10 entries off the notes), *Book 23* (Part I → p. 19, Chapter 1 → p. 20), *Book 06*, *Book 54*, *Book 14* PART 5, *Book 52* Chapter Nine.
  - Unchanged on purpose: *Book 34*, *Book 04*, the "See also" cross-references in *Book 27* and *Book 58*, and note pairing in *Book 01*.
- New tests: `tests/test_triage_1202.py` and `RereadDuplicates` in `tests/test_split_merged_dupes.py`. They fail on main. The full suite passes (247).

#### Not fixed here

- *Book 01*'s note pairing: a chapter 5 note opens a chapter 1–2 notes page. This is unchanged from main and needs its own fix.
- *Epigenetics*' "Figure 7.2" opens the page that mentions the figure, not the figure.
- *Coddling*'s "Appendix 1": OCR dropped the A.
- *Book 40*'s Chapter Eleven: OCR scrambled the opener.

## #34 — Links: notes paired per chapter, plus four contents/figure fixes

*Merged 2026-12-02*

Fixes the five small link bugs left from the 12-02 triage. One of them turned out to be bigger than it looked.

**Notes paired per chapter** (`pair_notes_by_chapter`): when notes are printed in sections ("Chapter 3" over notes 1, 2, 3 …), each section pairs only with references on that chapter's pages. Each chapter ends at the next chapter or back-matter entry in the contents. The notes zone starts at the first chapter heading after the last chapter's opener. Before this, one missed superscript slid every later note onto the next chapter's references.

Note links whose marker's chapter matches the notes section they open, on main → this branch:

| Book | Correct | Wrong |
|---|---|---|
| Book 01 | 3 → 183 | 78 → 0 |
| Coddling | 0 → 401 | 31 → 0 |
| Epigenetics | 8 → 76 | 33 → 1 |
| Book 20 | 5 → 380 | 68 → 0 |

Book 01's 11 that my checker still counts are appendix markers opening the appendix notes, which is correct. Epigenetics' one is a pre-existing in-text "Chapter I1" link.

**Contents and figures**
- Coddling: "ppendix 1" (OCR dropped the A) opens Appendix 1 instead of joining "Acknowledgments," above it.
- Book 40: Chapter Eleven is now linked. Its opener was read as "TER ELEVEN" / "CHAP".
- Book 54: You, Others and Fear/Worries open their sections, not the diagram's labels.
- Epigenetics: "Figure 7.2" opens its caption ("Figure 72 A summary of …", sentence case, dot lost). The same rule links about 40 other figure references in that book to their figures.

**Checks**
- Replayed every link in all 85 linked books against main 1347a8b. Changes appear only in the books above plus Book 11 (Chapter 13 newly linked, correct). Every link removed was a wrong note link.
- New tests in `tests/test_triage_1202b.py` fail on main. Full suite: 253 passing.

## #35 — Checker: accept a contents entry opening a mid-page section heading

*Merged 2026-12-02*

Book 54's "Fear/Worries" now opens p. 27 (PR #34), where FEARS/WORRIES heads its section partway down the page. The checker only looked at the top lines and flagged it. Now a short line anywhere on the target page that equals or nearly equals the entry passes; a page without one is still flagged (test in `tests/test_triage_1202b.py`; it fails on main). Full suite passes.

## #36 — strip-lines: leave a stamped line out of a book's PDF

*Merged 2026-12-02*

New `bookcap strip-lines BOOK --text … --note …` (and `--clear`), recorded in the book's manifest with the note and time.

When the PDF is built, each page line that reads exactly the given text is painted over with the median colour of the paper around it, in a copy of the page image under `work/stripped/`. The line is also dropped from the OCR text, the reader's page text and the page's links. The saved pages and captures are never changed. A line whose surroundings aren't plain paper is kept and reported in the build log and the pdf stage record.

The first use is a download-site stamp on 48 pages of one book, at the owner's request. A dry run on that book removed all 48 and kept none, and I checked the before/after pages by eye.

Tests: `tests/test_strip.py` (removed and dropped; kept when touching other print; whole-line matches only). Full suite passes. The operator guide is updated.

## #37 — Checker tuning: footnote-only pages, stripped lines, photo captions, unnumbered contents

*Merged 2026-12-02*

Follow-up to the six accepted false alarms (12-02).

- **Footnote alone on a page** (OCR): `split_merged_lines` now takes the book's usual line height for pages with fewer than 5 lines. Ink rows broken by up to 3 pixel rows are joined, and a re-read replaces the line only if it has a larger share of dictionary words. A library-wide dry run changed exactly 4 pages, all in Book 02 (pp. 215, 216, 217, 235), whose footnotes had been garbled in the text layer. Book 38 p. 134's classification banner stays as read.
- **strip-lines in analysis**: pages are checked without the stripped lines, both text and image. This clears Book 62' "low confidence" pages, whose only text was the stamp.
- **Photo with caption**: a picture of 10% or more of the page, with every text line (at most 3) right against it, counts as a display page (Book 02 p. 171).
- **Unnumbered contents**: `first_chapter` falls back to the first entry that isn't front matter (Book 03' Dedication).
- **Not changed on purpose:** low-confidence index and bibliography pages (Book 16). A real-word check can't tell them from garbled text: Book 02 p. 235's garble scored 91% real words. Repeated pages also stay flagged.

Tests: `tests/test_checker_tuning_1202.py` (5 of 6 fail on main; the sixth guards existing behaviour). Full suite passes.

## #38 — OCR re-reads keep OCR's own confidence

*Merged 2026-12-02*

Follow-up to #37. Lines that `split_merged_lines` re-reads were hard-coded to confidence 0.5. With #37 fixing Book 02' footnote pages, two correctly re-read pages (216, 217) counted as low confidence and pushed the book over the 2% share. `_read_band` now returns a tuple subclass carrying OCR's confidence for the line (it still unpacks as `(text, box, words)`, so other callers are unchanged), and the re-read halves use it. Missing confidence falls back to 0.5. Test added; full suite passes.

## #39 — OCR: paragraph-ending words, highlight-check edge letters, short URL prefixes

*Merged 2026-12-02*

Fixes from the 12-02 visual QA of 75 books (16,816 pages).

- **Paragraph-ending words**: `recover_missed_lines` now keeps a short band that starts at the left edge of a full-width line just above it, when it reads as 1–3 real words (no lone single letters except I/a). Italic Cyrillic look-alikes (и→u, п→n, т→m, к→k) are mapped back only in this case. Main-vs-branch dry run over all 75 books: 52 words recovered in 21 books, e.g. Book 07 p. 154 "do.”" and p. 69 "upon.", and many "it.", "done.", "rituals." endings.
- **Highlight cleaning check**: a line counts as found when it matches without its one-character tokens. The fill's edge was being read as a stray capital I ("I Let me give"), which made the check put the yellow back on 26 pages in 16 books.
- **join_address**: "wp-" + "content" keeps its hyphen; "pro-" + "gram" still joins.

Not included: re-reading tall gibberish lines (three lines read as one, lines beside a drop cap). The re-read box covers only part of the printed lines and dropped words in testing; it affects about 10 lines in the library, which are listed for manual follow-up.

Tests: `tests/test_paragraph_ends.py` (the new behaviours fail on main). Full suite passes.

## #40 — Keep a cleaned highlight page when its ink is provably intact

*Merged 2026-12-02*

**Problem.** The night QA run after #39 showed highlight cleaning was still undone on most pages it targeted (Book 49 pp. 32, 62, 89, 92 and others). The cleaned pictures were fine. The failure was Vision on the cleaned page: once the yellow fill between tightly set lines is gone, it runs two lines into one garbled line, and the OCR comparison then reads that as loss. A retry reproduces it.

**Change.**
- `imaging.ink_kept(before, after)` is a pixel-level proof: no dark stroke-core pixel (dark on all four sides) turns light, and new dark pixels are ≤0.1% of the original ink. Anti-aliased letter edges, which lighten when the fill goes, are excluded.
- `_clean_highlights`: when the OCR comparison fails (after its retry) but `ink_kept` holds, the cleaned picture is kept and `ocr_image` points the page at the original capture. `stage_ocr` already reads `ocr_image`, so the searchable text comes from the original read. When the proof fails, the page is undone as before.

**Checked.**
- On real pages, Book 49 pp. 32/62/89 are now cleaned with text from the original; p. 92 fails the proof and stays highlighted.
- New tests in `tests/test_highlight_ink_proof.py`: 3 of the 4 fail on main. Full suite: 274 OK.

## #41 — Phrase-keyed notes, bracketed addresses, three-line and drop-cap OCR fixes

*Merged 2026-12-02*

Fixes from the 12-02 morning report's leftovers.

**Links**
- Phrase-keyed notes ("GO TO NOTE REFERENCE IN TEXT", "[>]"): each note's key phrase (before the colon) is found in the text; places chosen as the largest set that keeps reading order. Book 10 433/481, Book 14 118/125, Book 37 97/101 (was 0 each). Phrases not printed word for word stay unlinked.
- Addresses in brackets / with the sentence's stop link to the web (Book 05 146 → ~350); the second half of a line-broken address ("Slovelan-" / "guages.com.") is not linked on its own.
- Footnote numbers printed "14." are notes (Book 05, Book 15, Book 45). Guard: when fewer than a quarter of them pair, none are paired and each stays the plain link it was (Book 49, whose pairs crossed chapters).
- Contents entries find openers printed as "1" / "Title" / "SUBTITLE" (Book 05: 12 more chapters).

Library replay (79 books, main vs this branch): 0 links lost; 8 moved, all corrections (addresses that opened a book page now open the site; a Book 10 note now opens its passage); ~885 gained.

**OCR**
- Merged lines: up to three printed lines, taller boxes, read from the column edge, a cut-off line taken in; a reading outside the old two-line case is kept only with more real words (`known_word` counts plurals and -ed/-ing forms).
- Drop caps continuing in lower case ("I"+"deas", "S"+"ix", "L"+"ong", "LONG"): the cap's full extent taken from the page; its letter from the letters that make a word, told apart by shape against serif renderings; an old "ring = O" test tightened.
- Lines with OCR's "¿" mark are read again and kept when they have fewer marks and more real words (41 of 106 library-wide in a dry run).

Tests: 19 new (all fail on main); full suite 293 OK.

## #42 — Rebuild follow-ups: note links audited as notes, crash guard, OCR fix ordering

*Merged 2026-12-02*

Follow-ups from rebuilding the 13 books after #41: 4 stopped at PDF link verification, 1 crashed.

- Note links carry kind \"note\" and are audited as notes (RSH notes pages read as an index; Book 10/SWW notes pages as contents).
- \"[>]\" back links keep their own text (verify_links \"sits on\").
- Footnote under its own reference: no link (Book 05 p. 134).
- Empty-region guard in split_merged_lines (Book 10 crash); failed books record a traceback event.
- ¿ re-read moved after skipped-line recovery (Book 04 p. 122); drop-cap growth for tall bands, gap bridging, trim only when the word clears the cap (Book 02 p. 164, Book 67 p. 15).

All 5 stopped books now pass. Tests: 3 new; full suite 296 OK.

## #43 — Split and re-read a recovered band that holds two printed lines

*Merged 2026-12-02*

The skipped-line recovery can read a drop cap plus the line under it (both skipped by OCR) as one tall garbled line; it ran after the split pass, so nothing cut it. Pages with recovered lines now get a second split, duplicate check and recovery pass.

Verified on a real rebuild: Book 05 p. 271 now reads \"Long time no see!\" / \"retirement through London, Scotland, ...\" (was \"Longeme no sough London\"); book still passes. Full suite 296 OK.

## #44 — Index A-Z bar, index run-on pages, short last index page, heading back links

*Merged 2026-12-02*

From Jonathan's review of Book 10 and Book 05.

- Chapter headings set over several lines link back to the contents (Book 05 +21, Book 10 +22).
- Index A-Z bar: each letter links to its section (heading, or first main entry between neighbouring headed letters; sub-entries excluded by indent).
- Short last index page counts as index (only after the last index page, mostly entries; notes pages excluded).
- Index numbers open the screen with the entry's words when the printed page runs on (Breonna Taylor, 10).

Library replay vs main: 0 links lost (one book read mid-rebuild, identical on re-replay); ~4,200 index links moved (+1 screen, 26 by +2 within a cited range); ~660 added. Not fixable here: an index number OCR read as a letter (Book 10 \"Zuckerberg, Mark, L\"); the cover's selectable words are Preview Live Text (no text layer in our PDF).

Tests: 4 new (all fail on main); full suite OK.

## #45 — Correct OCR misreads from the reader's own text of each screen

*Merged 2026-12-02*

Found from Book 10's index: OCR read \"Zuckerberg, Mark, 8\" as \"L\". Apple Books captures carry the reader's exact text for every screen (75 of 79 books), so OCR words are aligned to it and misreads replaced.

Safeguards (reader_word): replaced only where neighbouring text matches; within two letters; never drops a stop; never glues on a note number or the next word; never a number for a word; never half a line-broken word. Boxes kept; corrections recorded in the OCR stage (reader_text_corrections / samples).

Library dry run: ~12,700 corrections (about 6,300 word changes, the rest dashes and dropped curly quotes); 40-word samples reviewed at each step, excluded patterns found in them now have tests.

Tests: 5 new; full suite OK.

## #46 — OCR against the reader's text, round 2: skipped words, split words, table text

*Merged 2026-12-02*

Measured against the reader's text of every screen (5.95M OCR words, 75 books): wrong words 0.316% -> 0.048%; real missing words 0.145% -> ~0.095% before the kept table text is counted. Remaining errors are concentrated in tables, note numbers, web addresses and small caps; body prose is about 0.01%.

Changes: more misread rules (digits, lost first letter, i-for-quote, contractions, anchored single letters); skipped words re-inserted; split/joined words rewritten; misreads inside line-break-hyphenated words fixed across the break; soft-edged lines that the reader text has word for word stay in the text layer.

Tests: 5 new; full suite OK.

## #47 — Set each OCR line to the reader's words for it

*Merged 2026-12-02*

Prose OCR errors toward 0%, measured on the PDF's own words against the reader's text (5.95M words, 75 books).

| | before | after |
|---|---|---|
| all words wrong | 0.048% | 0.023% |
| prose wrong | 0.025% | 0.010% (true misreads ~0.002%) |

- reconcile_lines: each line takes the reader's words for its share of the text when the two agree well enough; guards for line-end hyphens, missing hyphens, note numbers, small caps, quote style, neighbouring lines' words and spaced ellipses (each found in a library dry run).
- Text and words kept in sync (repair_glyphs had changed text only: Fugate -> Jugate).

Not reachable this way: books without reader text (Book 18 and its rescan, Book 09, the old Book 50 pilot record); sidebar boxes and tables read in another order.

Tests: 5 new; full suite OK.

## #48 — Table and sidebar text from the reader's text; lines OCR never read

*Merged 2026-12-02*

Missing-text breakdown (5.95M words): 0.104% present in another order (searchable, no action); 0.086% table/box text kept out as picture text; 0.016% on a neighbouring screen; 0.003% never read.

- separate_figure_text: a soft-edged line is kept when all its words lie within a short window of the reader text, any order.
- fill_gap_lines: reader words missing between two read lines are set as lines in the gap the page leaves, when the gap has ink and the words are not picture text (12 lines library-wide in a dry run).

Tests: 3 new; full suite OK.

## #49 — Index run-on links pass the link audit; no A-Z link to its own page

*Merged 2026-12-02*

Four books of the final build stopped at the link audit after #44's index run-on change; the audit now accepts the one or two screens after the labelled one. An A-Z letter whose section starts on the bar's own page gets no link.

Book 33, Book 24, Book 01, Book 31: PDF stage redone, all pass. Tests: 2 new; full suite OK.

## #50 — Draw an index's A-Z bar as the whole alphabet in the text layer

*Merged 2026-12-02*

Book 14 stopped at the link check (A-Z links on the wrong letters: OCR read the bar as two words with a doubled and a missing letter). A line that is the bar is now drawn as one word, A-Z, across the line, so the evenly placed links sit on their letters. Book 14 redone: passes. Test added; full suite OK.

## #51 — Link audit: a heading may link back to its shorter contents entry

*Merged 2026-12-03*

Book 35 stopped at the link audit (heading \"THANK YOU FOR READING\" -> contents entry \"Thank You\"). The audit now accepts a target line of two or more words that begins the link text. Redone: passes. Test added; full suite OK.

## #52 — Keep reader-text lines that the analysis stage put in figures

*Merged 2026-12-03*

The final build's measurement showed picture text kept out still at 0.085%: #48's keep rule only ran in separate_figure_text (OCR stage), while the analysis stage's figure_text_out / facing_figure_out moved sidebar boxes and table cells with no reader-text check.

- `reader_text_lines(lines, reader_text)`: the existing keep rule (contiguous, or words within a 3n+2 window), factored out.
- figure_text_out and facing_figure_out take `reader_text` and never move those lines; pipeline passes each page's page_text.
- Dry run on the library: 2,310 of 13,338 figure lines on reader-text pages (~8.6k words) return to the text layer, mostly Book 01, Book 02, Book 06, Book 10.
- Tests: tests/test_figure_keep_1203.py; full suite 328 OK.

## #53 — Drop slanted ghost lines read across real lines

*Merged 2026-12-03*

Book 20 failed PDF verification after the 12-03 redo: "link '84' sits on 'A'" on p. 190. Vision had read a slanted band across three note lines as one low-confidence line ("84. theme eat sectorie one mementon…", 4× line height), and the note link landed on it.

- `ocrfix.drop_ghost_lines(ocr, reader_text)`: confidence ≤ 0.5, height ≥ 1.8× the page median, over ≥ 2 confident lines, < 70% of its words in the reader text → dropped. Runs before `correct_from_reader_text` (manifest `ghost_lines_dropped`).
- Library dry run: exactly 5 lines, all garbage (Book 31 p. 253, Book 67 p. 5, Book 05 p. 75, Coddling p. 174, Book 20 p. 190); nothing else.
- Tests: tests/test_ghost_lines_1203.py; full suite 331 OK.

## #54 — Selection highlights cover the whole printed word

*Merged 2026-12-03*

Found in the 12-03 exhaustive test of Book 05 (checked in Preview): double-clicking "Jones" highlighted "Jone".

**Cause:** text_layer_ops drew each word plus its trailing space as one run, with Tz scaling it to reach the next word. With equal-width glyphs, the word's letters got only n/(n+1) of that span, so short words lost their last letter.

**Fix:**
- Each word's letters span exactly its OCR box.
- The space is drawn as its own TJ, with its own Tz, filling the gap.
- Line runs are unchanged: one Tm per line, so PDFKit grouping is not affected.

**Measured on Book 05 p. 3** (ink outside the selection box, at 200 dpi):

| | Words cut by more than 10% | Median cut |
|---|---|---|
| Before | 62% | 12.4% |
| After | 2.9% | 0 |

- Preview double-click now covers "Jones" and "Headquarters" fully.
- pdftotext and PDFKit text are byte-identical before and after.

**Tests:**
- tests/test_selection_fit_1203.py. It fails on main and passes here.
- test_review_fixes now looks up the word without its trailing space.
- Full suite: 333 OK.

## #55 — Reader-text inserts must fit on their line (table rows)

*Merged 2026-12-03*

Found in the 12-03 rebuild: Book 01 p. 263 failed PDF verification (pdftotext text ≠ OCR).

**Cause:** correct_from_reader_text inserts up to 3 words OCR "skipped". A table row is one line of the reader's text but separate cells to OCR, so the row's other cells went into the cell holding the last number. Example: "Company A 5.67 10.54 0.69" in a 64 px box, which extracts as "Com is" and "Pan yA".

**Scope:** 136 lines in 17 books (Book 16 23, Book 01 22, Book 06 19, Book 20 17, Book 52 12, Book 07 10, …).

**Fix:** an insert needs the host line to keep ≥ 0.6 × the page's median width per character after the insert.

**Tests:**
- tests/test_insert_fit_1203.py: the table case fails on main and passes here; a body-line insert still works.
- Full suite OK.

## #56 — Printed dashes from the reader text; quotes stay straight for search

*Merged 2026-12-03*

Found in the 12-03 exhaustive test of Book 05: copied text read "level-listen" and "-ALBERT POPE" where the book prints em dashes.

- `ocrfix.reader_typography`: aligns OCR words to the reader text. Where a word matches but for its dashes, it takes the reader's em or en dash, one character for one, so the box still fits. Runs after the reader-text corrections (manifest `reader_typography`).
- **Quotes and apostrophes stay straight on purpose.** I tested in Preview: with a curly `I’ve` in the text layer, searching I've (as typed) finds nothing. With dashes restored, searching "listen to him" still finds and highlights the right place.
- Tests: tests/test_typography_1203.py. Full suite OK.

## #57 — Highlights over shaded boxes, overlapping highlights, rims

*Merged 2026-12-03*

Found in the 12-03 exhaustive test of Book 05: Jonathan's highlights were still visible on 8 pages.

**Causes:**
- Highlights over the book's grey sidebar boxes come out as yellow × grey (230,204,68), which is not a palette colour.
- One page's cleaning was undone because `ink_kept` counted yellow-tinted letter edges as lost ink.
- Overlapping highlights come out as yellow² (244,192,22). Seen in Book 15 p. 22 and Book 01 p. 126.

**Fix (imaging.remove_highlight_tint / ink_kept):**
- A band whose colour is a palette colour × a grey is cleaned back to that grey. This applies only when the band also contains that neutral grey. A yellow figure of the same colour has none, so Book 05 p. 181 stays untouched.
- Cleaned values are capped at the paper/box grey, so no white halo is left.
- Thin rims (≤ 12 rows) next to a cleaned band of the same hue are cleaned with it.
- `ink_kept` ignores pixels that were yellow-tinted before cleaning, in both images.
- The palette gains "yellow twice" (243,191,21).

**Dry run** on the raw captures of every left or undone page in the library (159 pages):
- 24 pages cleaned, with nothing left on 18 of them.
- I checked all 24 by eye, before and after.
- Design colours were untouched: covers, Book 38's slides, and the highlights printed inside its reproduced documents.

**Tests:**
- tests/test_highlight_shade_1203.py: the three fix tests fail on main; the figure guard passes on both.
- Full suite OK.

## #58 — Every blue address linked, only real addresses linked

*Merged 2026-12-03*

Found in the 12-03 exhaustive test of Book 05: 27 addresses printed in link blue were not clickable.

**Fix (pdfbuild):**
- A blue run that holds an address is split into one run per word, so "(www.example.com, www.example.org)" becomes two links.
- A chain can start after an opening bracket ("(www.rescuetime.-") or at a bare name's dot ("expowest.-").
- `_trim_address` drops trailing punctuation and closing brackets an address doesn't open ("…com)", "…com."), but keeps "wiki/X_(film)".
- `link_target` needs a real top-level domain: a common one, two letters, or a short name that isn't an English word.

**Library link replay** (regress_links) against main: +106 links, −21.
- The 106 added are all real addresses.
- The 21 removed were all wrong links: "www.youtube.v=WGwa3N43GB4", "www.adweek.The", "www.patagoPatagonia", "www.flyclear.com),87", "www.alexa.com—Toolbar", and "com)" pieces linking to an unrelated page in the book.

**Tests:**
- tests/test_address_runs_1203.py.
- 4 expectations in test_linkaudit no longer include the sentence's trailing punctuation in the address.
- Full suite OK.

## #59 — Gap fill anchors past a word broken at the line end

*Merged 2026-12-03*

Found in the exhaustive test of the rebuilt Book 05: p. 75 printed "…strangers star- / chicken seven days…", which drops a whole line.

**Cause:** Vision's only reading of that line was a slanted garble that took in the drop cap. #53 rightly drops it as a ghost. fill_gap_lines should then restore the line from the reader text, but it could not anchor on the line above, because that line ends in "star-" (the reader's "staring").

**Fix:**
- When the last word above is unmapped, step back to the word before it, one for one. The missing line then starts with the broken word's rest ("ing at me, …").
- Likewise, step forward when the first word of the line below is unmapped.

**Results:**
- Book 05 p. 75: the line is restored word for word.
- Book 44 p. 5: two lines restored.
- Book 20 p. 190: note 88's tail restored.
- I checked the other #53 drops against the reader text: Coddling p. 174 and Book 31 p. 253 lose nothing.

**Tests:** test_tables_boxes_1202i has a new case. Full suite OK.

## #60 — Filled lines: words laid across the line

*Merged 2026-12-03*

Found in the exhaustive test of the rebuilt Book 05: p. 75's restored line (from #59) extracted interleaved with the line above ("stariamforfnIiewrtCiygrAnf…").

**Cause:** fill_gap_lines creates the line's words 1 px wide at its left edge. relay_words then spread them over that same 1 px span, so every word was drawn in the same place. This has been the case since #48: the current library has 10 filled lines.

**Fix:** relay_words uses the line's own box when the words' span is under half the line's width.

**Tests:** the gap-fill test now checks that word boxes are ordered, non-empty and spread across the line. It fails on main. Full suite OK.

## #61 — Contents entries: title before the colon; headings with a note number

*Merged 2026-12-03*

Found in the 12-03 exhaustive test of Book 05: contents entries without a target.

**Fix:**
- Page keys also read with a trailing note number removed ("…RULES90").
- A link with a subtitle falls back to its title before the colon. The title needs at least two words, no digits, and must not be "Case Study" (labels many entries share).

**Library replay** against main: 0 lost, 8 new. I checked each against its target page:
- Book 32' Parts One–Four → their PART pages.
- Book 05's Processing Rules → page 290.
- Book 56: 3 chapter openers.

I tried a broader version that also joined headings set over two lines. It lost "Title Page" links in 12 books, so I dropped it.

**Tests:** ContentsTargets in tests/test_address_runs_1203.py. Full suite OK.

## #62 — Notes keyed by a blue phrase link back to the text

*Merged 2026-12-03*

Found while auditing dead links during the 12-03 exhaustive test: about 5,800 blue runs in the library have no target. The largest class is notes that start with a blue phrase of the text they comment on ("“really have grit”: Interview with…"). In the ebook each phrase jumps back to its place in the text; in our PDFs it did nothing.

**Fix:**
- Dead blue runs on back-matter pages qualify when they are in the second half of the book, on pages with 3 or more of them, and not on an index or contents page.
- Their phrases (two words or more) are placed with `phrase_note_targets`, the longest chain in the text's order, as for phrase-keyed notes (#41).

**Library replay** against main: 0 lost, about 2,100 new.
- Book 07 423, Book 03 325, Book 48 295, Book 46 218, Book 31 210, …
- 95% verified automatically: the phrase is on the target page.
- The rest I spot-checked are phrases hyphenated across a line ("frustrat- ed"), which my check doesn't join.
- Single-word keys are excluded as too common.

**Left for later:** linked index terms with no page numbers (Book 12) and "next chapter"/"chapter N" cross-references. They stay unlinked.

**Tests:** tests/test_phrase_links_1203.py fails on main and passes here. Full suite OK.

## #63 — Chapter links open chapters that print only their number

*Merged 2026-12-03*

Part of the 12-03 dead-link audit: 182 "chapter N" links in the library had no target.

**Fix:** a chapter link with no heading to match opens the page whose first line is the chapter's number alone ("7", "SEVEN", "CHAPTER SEVEN"). This applies only when at least three such openers run in order through the book.

**Library replay** against main:
- Book 28: 8 contents entries, plus 8 headings linking back to the contents.
- Book 04: 21 "see chapter N" references. Three old targets (pp. 143, 169, 227) were mid-chapter pages; they now go to the openers.
- Book 43 2, Book 22 1, Book 17 2.
- No other changes. (Book 60 showed up in one replay run only because the book was being rebuilt at that moment; run directly, it produces all 305 links.)

**Tests:** NumberOnlyOpeners in tests/test_phrase_links_1203.py. Full suite OK.

## #64 — Heading back links open the contents page that lists them

*Merged 2026-12-03*

Found in the 12-03 full rebuild: Book 17 and Book 12 failed PDF verification ("'NOTES' opens p. 6, which doesn't show that title"). Their contents run over two pages, and a heading's link back opened the first one.

**Fix:** a heading's back link opens the contents page that lists its entry.

**Library replay:** 323 back links changed in 24 books.
- The new target lists the heading for 322 of them; the old target did for only 13.
- The one exception is Book 11, p. 183: an entry phrased differently from its heading.

**Tests:** full suite OK. A synthetic test didn't capture the contents-page rules, so I verified against the library replay instead.

## #65 — Link audit: long names printed without their article

*Merged 2026-12-03*

Book 12 failed PDF verification on a correct link: "The National Society of Garden Design" opens p. 246, which prints "…National Society of Garden Design," mid-text.

**Fix:** in the audit's contents branch, a key of four words or more matches the target page's text once a leading the/a/an is removed. This changes the audit only; no links change.

**Tests:** tests/test_audit_article_1203.py fails on main with the real message and passes here. Full suite OK.

## #66 — Link audit: a chapter opener may spell its number

*Merged 2026-12-03*

Book 22 p. 93 'chapter two' correctly opens p. 19 (first line 'twO  Bouncing Checks'), but the audit only accepted 'chapter 2' or '2' and flagged it. Now a short top line whose first word is the number word passes. Test: tests/test_audit_spelled_opener_1203.py (passes the real case, still flags a wrong number). Full suite: 355 OK.

## #67 — Small highlights, compound hyphens at a line break, l for a closing bracket

*Merged 2026-12-03*

Found by the 12-03 exhaustive test of Book 05 (r18).

- **Small highlights** (imaging.remove_highlight_tint): a highlight on one short word ("1.", ~30 px wide) failed the 40 px fill-run test and was left. A band narrower than that is now cleaned when it is a solid block (≥ 50% fill, runs ≥ 60% of its width) of an exact Books highlight colour. Library scan of all 17,047 page images: 9 pages in 6 books change, all real leftover highlights (checked visually). The band also takes 2 px either side for the fill's soft edge: on the 3,620 raw highlighted pages, the extra changes are pale-yellow edge pixels, nothing darkened.
- **Compound hyphen at a break** (ocrfix.correct_from_reader_text): when the reader's word has its own hyphen at the break ("all-nighter"), the second half came out "-nighter". 2,445 lines in 73 books.
- **l for a closing bracket** (ocrfix.reader_word): "inactivel," / "[inactive]," is now corrected.

Tests: tests/test_exhaustive_fixes_1203b.py (7). Full suite 362 OK. Books need rebuild-pages.

## #68 — Baseline of a line whose box takes in a drop cap

*Merged 2026-12-03*

Book 05 p. 101: the second line of a drop-cap paragraph had a box spanning two rows (it took in the drop cap) and `measure_baselines` gave it the row above's baseline (longest body run, first one wins). Its words were then laid among the first line's in the text layer: pdftotext reads "It istoften", "ortoinformation".

Now, for a box ≥ 1.6× the page's median line height, the body run (≥ 0.7× the longest) nearest 75% down the box is taken; other lines are unchanged.

Library check (old vs new code on the same boxes, 17,047 pages): 24 lines change. Drawn and checked: every two-row drop-cap text line now sits on its own row (Book 02 ×3, Book 53, Book 56 ×2, Book 05 ×3, Book 40, Book 31); big glyphs (D, C, 13, 24, "news") move to their real bottoms; one lone drop-cap "S" (Book 05 p. 351) moves up; 5 lose a baseline and fall back to the box (Book 04 p. 122 was on the wrong row before; the rest are picture text).

Test: tests/test_dropcap_baseline_1203.py (fails on old code). Full suite 363 OK.

## #69 — Text layer: no second hyphen at a break, URLs split as printed, misreads on picture pages

*Merged 2026-12-03*

Second exhaustive pass on Book 05 (12-03, after #66–#68).

- **Second hyphen at a compound's break.** `reconcile_lines` took the rest of a word broken at its own hyphen as `-paid` ("second-lowest-" / "-paid"). Library dry run: 2,747 lines, all of them only this hyphen.
- **Web address broken after a slash.** The whole address went onto its first line and the next line repeated its end ("…/site/newsweek/" / "newsweek/"). The first line now keeps OCR's part. Where a segment's lengths differ too much to take it whole, misread words are now fixed one at a time, so "inactivel," becomes "[inactive],".
- **Misreads on pages with no reader text** (pictures of pages, forms, scanned PDFs): new `correct_confusions`. It applies only when the spell checker doesn't know the word, exactly one usual one-letter confusion gives a known word, the book uses that word (or it has 7+ letters), and the word isn't the second half of a line-end break. Dry run: 29 or so text-layer words, e.g. "taced"→"faced", "reincarnotion"→"reincarnation", "satety"→"safety". "loue" (love/lone) and "Info" are left as they are.

Apart from the hyphen repairs, the library dry run changes 9 lines: closing quotes, "MeO-DMT—but", "Co06"→"C006", a gclid letter, and two URL trailing periods.

Tests: tests/test_exhaustive_fixes_1203c.py. Full suite: 370 OK.

## #70 — Snap word boxes to ink, link printed addresses, fix short misreads

*Merged 2026-12-03*

Fourth exhaustive pass on Book 05 (Jonathan's checklist items 1, 2, 4; item 3 was the checker).

**Selection boundaries.** `ocrfix.fit_word_boxes` runs last in the OCR stage and snaps each word's box to its own ink: word breaks go to the gaps a space wide (when their count matches the words; otherwise each break moves to the nearest such gap), the first word reaches a drop cap, and a line that doesn't fit keeps its boxes. Words cut by more than 10%: Book 05 4.0% → 0.66%, Book 16 4.5% → 0.23%, Book 09 6.7% → 0.71%, Book 10 8.6% → 1.7%. Fixes "human resources" boxed as "an resourc", "know" without its w, "In" without its drop cap.

**Printed web addresses.** `pdfbuild.link_printed_addresses` links addresses printed as plain text (www., http(s)://, or a domain with a path), joins pieces split at a line end with or without a hyphen, and leaves names (Amazon.com, Authorize.Net) and still-broken addresses alone. Book 05 +63 links; library dry run +1,390.

**Short misreads.** `correct_confusions` also corrects a short lower-case non-word when the book's own word pairs settle it (Book 05 p215 "out ot it" → "out of it"). Library dry run: that one change only. "It" for "If" is left: a real word.

Tests: 377 OK (7 new).

## #71 — Keep printed-address links out of the reader-link check

*Merged 2026-12-03*

Rebuild g on #70 held 26 books for review with `page N: 2 link(s) in the PDF, 0 expected` and failed XY rescan and Book 64 with `KeyError: 'unresolved'`. Both came from the printed-address links #70 added.

- Printed-address links carry `/NM bookcap:printed-address`. `verify_links` leaves them out of the per-page count of reader links and checks only that each has a web address.
- Their count is returned and stored as top-level `web_printed`, not inside the reader-link report.
- 3 tests in `tests/test_fixes_1203e.py`. Full suite OK. Book 13 now SUMMARY_PENDING (was NEEDS_REVIEW).

## #72 — Drop figure numbers that pose as a run of page numbers

*Merged 2026-12-03*

Book 30 was held for review with printed-page gaps (65 -> 102, 77 -> 115) and backwards jumps (95 -> 62, 105 -> 76). Pages 106/109/116/117 carry one figure each, and their figure numbers (62, 65, 76, 77) supported each other as a run of page numbers inside the book's own run at offset 9.

- New `_drop_off_run` after `resolve_printed`: a page whose offset disagrees with a run that holds on both sides (at least 2 pages each side within 12, at least twice as many plus 2) takes a candidate fitting that run, or none.
- A real missing page shifts the offset on one side only, so its gap still shows (tested).
- Replayed on every book's stored candidates: only those 4 Book 30 pages change.
- 3 tests in `tests/test_fixes_1203f.py`. Full suite OK.

## #73 — Clean scanned pages: white, straight, unwarped, centred on one page size

*Merged 2026-12-03*

A scanned book should come out like a born-digital PDF (Book 18, Book 09): white paper, straight and unwarped lines, the text block centred on pages of one size, nothing of the scanner's edge or what lay under the page.

- New `bookcap/scanclean.py` (numpy + Pillow only): whiten, clear edge bands and the scan border, deskew, unwarp (smooth bow fitted per band; columns at their own heights and blank pages left alone), then a book-wide layout at one page size, centred across, with a common top margin.
- Used by a rescanned PDF with `clean_scan`: `add-pdf --rescan --clean-scan`, or `redo BOOK --stage acquire --clean-scan` on an existing rescan (acquire only re-renders there, nothing is captured).
- Renders stay in `pages/`; cleaned pages go to `pages/clean/` and are the page images the PDF and its checks use.
- 9 tests in `tests/test_scanclean.py`. Full suite OK. On Book 30's real pages: up to 0.9° straightened, no false unwarping (including the three-column magazine page), mastheads kept.

Not yet: finding a page photographed on a table (four corners, perspective). The photos route can call `clean_book` once that is added.

## #74 — Clean scans: keep 1-bit scans 1-bit; short pages keep their place

*Merged 2026-12-03*

Follow-up to #73 from Book 30's rebuild:

- Rendered pages differed from page images by ~4% (pages 21, 40, 221): a 1-bit scan resampled to greys went to JPEG. When every image in the source PDF is 1-bit (`pdf_source.is_bitonal`), cleaned pages are thresholded back to 1-bit and take the existing lossless path (~50 KB/page).
- Short pages (a portrait, a part title) keep their own height rather than moving up to the top margin.
- 2 more tests in `tests/test_scanclean.py`. Full suite OK.

## #75 — Keep a readable space between words whose boxes touch

*Merged 2026-12-03*

Book 17 p152 failed link verification because the text layer read `If we can show` as `Ifwe can show`. Word boxes fitted to their ink (#70) can touch, which left a space of 0.05 font sizes that pdftotext and search treat as no space. That happens 3-5 times a book (`Straightfrom`, `HiAll`, `pershirt`).

- `SPACE_MIN = 0.2` font sizes: a word gives up at most a quarter of its width so the space after it is at least that wide.
- `tests/test_fixes_1203i.py` fails before, passes after. Full suite: 394 OK.

## #76 — Visual check: soften letter edges; catch one changed band of a page

*Merged 2026-12-03*

- Book 30 (1-bit scan) failed `rendered pages differ` at ~4.4% only from the renderer smoothing letter edges. A 1.5 px blur on both images before the quarter-scale compare takes that out (4.4 -> 2.7).
- The page mean was blind to one missing line (3.4). New: the worst band of rows (1/40 of the page) over 10 is flagged. A missing line scores 16-32; sampled normal pages (Book 13, Book 05, Book 16, Book 09, Book 30) score 0.1-6.0.
- Full suite OK.

## #77 — Contents links: chapter openers before answer keys; text-less entries placed

*Merged 2026-12-03*

Book 34's contents links opened the answer key (one line: `Chapter 11 Public Speaking`) instead of the chapters, which are headed `CHAP-` / `TER 11` over the title.

- `_earlier_opener`: a contents link takes the first page after the contents whose first lines carry its `chapter N` label, when that page comes before the target it found. Applied to every contents link, before wrapped title lines copy their entry's target.
- `_under`: the `CHAP-` / `TER 1` join requires half the narrower line to overlap, so a title line beside the heading that grazes its edge is no longer taken (chapter 1).
- Links the reader reported with no text (only an address) are read from the line inside their frame (chapters 2, 4, 6, 8 were unlinked).
- Result: all 13 chapters open their own pages; the book passes. 4 tests; full suite OK.

## #78 — Contents: Chapter II is never close to Chapter I; Contents entry opens itself

*Merged 2026-12-03*

Book 42's contents opened Chapter I for every chapter I-X. `_close` compared only digits, so `chapter ii` was close to `chapter i`, and the order rule (the same page as the previous entry is allowed) took Chapter I's page.

- `_numbering`: Roman numerals and number words after a label (chapter, part, book, section, appendix) count as the heading's numbers.
- A contents page's own `Contents` entry opens that page (it opened the copyright page).
- Book 42 now: 7, 14, 20, 25, 29, 36, 43, 52, 62, 70 for Chapters I-X. Test added; full suite OK.

## #79 — Glyph repairs reach the words the text layer is drawn from

*Merged 2026-12-03*

1948's title page: the OCR line read `1948` after `repair_glyphs`, but the PDF said `I948`. The line's words, which the text layer draws, kept the misread. The same repair now applies to each word.

Library-wide: 82 lines in 4 books (XY rescan 73, Book 30 7, 1948 1, Book 32 1). Test added; full suite OK.

## #80 — Narrower minimum word space: 0.12 font sizes

*Merged 2026-12-03*

#75's 0.2 font-size minimum space trimmed words enough to cut their selection: Book 05 words cut over 10% went from 0.66% to 1.11%. pdftotext breaks words at 0.1, so 0.12 keeps `If we` apart and brings Book 05's cut rate to 0.63%. Merged-word joins drop from 16 to 7, and the 7 left are OCR's own splits (`a long` / `along`). Test from #75 still passes.

## #81 — A clean-scan book keeps all its words in the text layer

*Merged 2026-12-03*

Book 30 p122 (a three-column magazine reprint) lost 74 lines from the searchable text: title, editor's note and the tops of all three columns. The portrait and the dashed box round the editor's note made one figure over 62% of the page.

Scanned and photographed rescans already keep every word in the text layer, because a figure's box takes in the text around it there. They were recognised by soft type, which a scan cleaned to crisp black and white (#73/#74) no longer has. `--clean-scan` books are now treated as scans. Full suite OK.

## #82 — Clean scans: colour pages (covers, photo plates) stay as scanned

*Merged 2026-12-03*

Book 64 (Internet Archive scan: grey paper, heavy show-through) is the next `--clean-scan` book. Whitening clears its show-through, but its pale teal cover came out black and white.

- A page with 5% or more clearly coloured pixels (channel spread over 25) is kept exactly as scanned. Text pages measure 0%; Book 64's covers measure 16-19%.
- Test added; full suite OK.

## #83 — Clean scans: clear only real hairlines at the edge

*Merged 2026-12-03*

Book 30 p34: #73's blanket 1% border wipe cut into a running head that the tight scan set against the top edge.

- Only edge rows and columns that look like the glass's line are whitened: inked along over half the side, or in one stretch longer than 8% of it (a broken edge line). Letters are neither.
- A thin mark at the top or bottom (at most 3 rows, cut off by blank rows; a scanner's corner on Book 30 p200) no longer sets the text block's top.
- Tests updated; full suite OK.

## #84 — Clean scans: set printed rules and borders straight

*Merged 2026-12-03*

Jonathan, on Book 30 p122: the dashed box round Book 30's portrait is not a rectangle. Its left side leans ~0.3 deg and its bottom slopes ~0.7 deg, because the magazine page was reproduced slightly off-square. This is the unwarping he meant.

- `rule_tracks`: thin printed lines (rules, box borders, chart frames), found band by band, nearly level, away from the scan's own page edge.
- `straighten_rules`: each is set straight at its mean position by moving columns up/down (horizontal) or rows sideways (vertical). Between a box's facing borders the move goes over in proportion, carrying the contents; elsewhere it fades out within 50 px so text away from a rule keeps its own lines. Text-only pages are untouched.
- Book 30: 77 of 252 pages move 1.5-10 px; after, rules are within 0.9 px of straight.
- 2 tests; full suite OK.

## #85 — Rules set straight where they are, not by moving what they enclose

*Merged 2026-12-03*

Book 30 p18 (Jonathan): after #84 the sideways ad's text ran low-left to up-right. One side of its frame slopes 0.75 deg while its text is straight. #84 squared the frame by carrying everything between its sides over in proportion, which slanted the text.

Each rule is now set straight within 30 px of itself and nothing else moves:
- p18: text 0.0 deg, frame lines within 2 px of straight.
- p122: box still a rectangle (within 1 px), text level.

Full suite OK.

## #86 — Clean scans: clear a scanner's slanting or dashed edge line

*Merged 2026-12-03*

Book 30 p18: a slanting line along the top and dashed lines along the bottom (the scan's edges) counted as content. That made the page's block too tall for the page and pushed its running head against the top edge.

- `clear_edge_strays` whitens a band within 3% of the top or bottom when it is cut off from the page by 10 blank rows, spans more than half the width, is thin in every row, and is made of long strokes.
- Kept: a page number (narrow), and a running head even when clipped to the bottoms of its letters (p58).
- A row of one or two pixels (the end of an edge line) does not join the band to the page.
- Book 30: 9 pages touched, every removal a scanner line (checked visually). Test added; full suite OK.

## #87 — Read the mark before a closing quote from the ink

*Merged 2026-12-04*

Fix 1 of the 2026-12-04 Step 1 audit: the `.` `,` `?` `!` before a closing quote was dropped (garbled run removed with it) or misread (`.’` → `?'`), on 45–75% of text pages in about 20 books.

- `ocrfix.quote_tail_from_ink`: classifies a word's tail from the page image (trailing quote marks, then the glyph before them: period, comma, `!`, `?`, dash, or a letter).
- `ocrfix.restore_quote_punctuation`: applies it after `repair_quotes`; adds a quote only where OCR's reading was garbled or had a `?`/`!` the ink doesn't show; never deletes punctuation OCR read; skips ellipses and dashes. Each change is recorded as a `quote_punct` repair.
- Pipeline: runs in the OCR stage for English books (`quote_punct_restored` in the stage stats).
- Tests: `tests/test_quote_punct.py` (fixtures drawn at run time, invented words). Full suite: 413 OK.

Checked by eye on 40 random changes across four books (all right) and the audit's repro pages.

## #88 — Quote punctuation: baseline from the letters, keep agreed marks, skip notes

*Merged 2026-12-04*

Follow-up to #87 after checking 80 more changes by eye across 12 books: baseline from the crop's letters (one-word lines), page x-height for short lines, keep a mark OCR already read right, skip ellipses and footnote numbers after the quote. Tests: 416 OK.

## #89 — Structure from contents titles (no outline, no page numbers)

*Merged 2026-12-04*

Apple Books captures have no PDF outline and contents pages without page numbers, so `structure.json` resolved for almost no book and the source gate blocked `bookcap produce`.

**New method `contents_titles`** (`bookcap/structure_text.py`, called from `structure.detect` after the outline and printed-number methods):
- finds the contents page(s), at the front or the back of the book; continuation pages are kept only while their entries are found as openers;
- groups contents lines into entries (wrapped titles, bare labels like `RULE 1` / `Chapter 3` / `TWO`) by layout hints, preferring the grouping whose lines are confirmed on opener pages;
- an opener = a page whose first lines print the entry (normalized case/quotes/punctuation/number words/roman numerals/accents, fuzzy >=0.9 for OCR noise, but never a different label or number) with nothing above it but labels, short ornaments, running heads or another contents entry;
- entries are placed only when every longest order-preserving chain puts them on the same page; otherwise `ambiguous` / `out_of_order` / `none`, recorded as problems (structure not `ok`);
- non-blocking (listed under `notes`): navigation/publisher pages, part headings with no text (image pages), taglines between consecutively numbered chapters;
- each division records its evidence (contents page, matched lines, form, score); `entries_detail` keeps every entry's status and candidates.

Read-only run over the workspace OCR: 51 books fully resolved, 23 partly, 9 with no contents page (2 records have no OCR). Spot-checked 8 books by eye against page images.

Tests: `tests/test_structure_text.py` (invented fixtures). Full suite: 436 tests OK.

## #90 — Swap out-of-order rescan pages; keep NEEDS_REVIEW through later redos

*Merged 2026-12-05*

#### Summary
- New `--swap-pages A,B` on `redo --stage acquire` for rescanned PDFs. It swaps two pages that are bound out of order, re-renders them, and records each page's source page. First use: Book 09, PDF pages 59/60. Their folios read 60 and 59 (audit 12-04, fix 3).
- Bug fix: redoing a stage after `validate` on a NEEDS_REVIEW book skipped validation and ended at SUMMARY_PENDING. The pipeline now keeps the stored review stop unless the operator accepted it. Found when the 12-05 structure pass let 5 review books through.

#### Tests
- `tests/test_page_swap_review_1205.py`: swap order, bad swaps, re-render and reorder end to end, refusal on a preserved PDF, and the review stop surviving a structure redo, until accept.
- Full suite: 441 tests OK.

## #91 — PDF verification: no false alarm from one extractor or a retyped facsimile

*Merged 2026-12-05*

#### Summary
Audit 12-04, fix 4 (the validator false-alarm part).
- **One extractor short.** pdftotext read sideways facsimiles short, but PDFKit and pypdf found every letter. These pages are now reported in `pages_extractor_only`, not failed. Covers Book 30 pp. 18/34/116/203 and Book 64 p. 75.
- **Out-of-order alarm.** A page whose text holds every letter of its own OCR is no longer called out of order. Book 30 p. 122 is a facsimile retyped on p. 123.
- A real swap or real text loss still fails. Both cases have unit tests.

The "page jump" alarm from figure numbers, described in the audit, no longer appears in Book 30's current validation; an earlier rebuild already fixed it.

#### Tests
- `tests/test_verify_false_alarms_1205.py`.
- Full suite OK.
- Dry run on Book 30 and Book 64: no PDF-verification problems left.

## #92 — Quote punctuation: no change in the audit's three wrong patterns

*Merged 2026-12-05*

#### Summary
Round 1 of the 12-05 second-pass audit (`workspace/audit-2026-12-05/AUDIT-2.md`). Of 150 checked `quote_punct` repairs, 5.6% were wrong, in three patterns:
- **P1:** a closing quote added before the next word's opening quote (`Lincoln` → `Lincoln,'`; print has `Lincoln, “he`). Where OCR read no quote, the ink's quote must now sit against the word.
- **P2:** a real `?` turned into `,` (`You?` → `You,"`; print has `You?,”`).
- **P3:** a correct `.` turned into `?` (`parents."` → `parents?"`).

A mark OCR read is now changed only from `?`/`!`/`,` to the ink's period, from a `?` that was really the quote (`that,?`), or joined into `?!`. These rules produce a subset of the old changes.

#### Tests
- 4 new tests in `tests/test_quote_punct.py`. The three pattern tests fail on the old code.
- Full suite OK.
- Replay on the audit's checked repairs: all 24 wrong ones are now left alone and every correct one is kept. The replay can't reproduce 3 correct repairs on either version, because it runs on later, fitted word boxes.

## #93 — Keep the outer quote of a nested close (reader text)

*Merged 2026-12-05*

Fixes the 12-05 audit regression: a line ending in a nested quote (`end.’ ”`) lost its outer `”` when reconcile_lines set it from the reader's text (Book 26 pp. 54/64, ~25 lines library-wide).

- A closing-quote-only reader token left over at a line's end now joins the line's last word, unless the next line already starts with a closing quote.
- Tests: `tests/test_nested_quote_1205.py` (fails on main, passes here); full suite 453 OK.

## #94 — Multi-pass OCR voting for hard scans (opt-in per book)

*Merged 2026-12-05*

Adds `options.ocr_passes` (set with `redo <book> --stage ocr --ocr-passes N`). Each page is OCR'd again from enlarged / stroke-thickened / softened versions of the same image (geometry kept, so boxes map back by the scale factor); words are aligned by box into slots and each slot keeps the reading most passes agree on. Spell-checked readings weigh 1.5x; a known base word is never replaced by a garbled one; a reading must lead the base by 2 votes; dash runs are left alone; base words are never deleted; words most passes see and the base missed (list numbers) are added to their line. Off by default: no other book changes.

Tests: `tests/test_ocr_vote_1205.py` (invented strings).

## #95 — OCR voting: guard against slots chained across words

*Merged 2026-12-05*

Follow-up to #94: after rebuilding the Book 30 book, a few slots chained across words a pass read out of place replaced one base word with several ("The" -> "The had"). A replacement whose word count differs from the base's may now only re-split the same characters ("1942(21" -> "1942 (21"). Tests added.

## #96 — Columns read in turn, clipped line starts re-read, handwriting out of the text

*Merged 2026-12-05*

For Book 09 (scanned two-column manual), general where safe:

- **Column-aware reading order** (`analysis.column_blocks`, used by the level text layer and the analysis order): gutters found in line boxes, read column by column, split at spanning lines; recursive (several caption columns); a table with three or more rows of cells reads row by row. Guards: ≥3 lines each side, side by side over ≥2 lines, lines ≥4 line heights long, ≥30% of lines on each side start lower-case (contents labels, page-number columns, all-caps tables keep their rows). Running heads/folios peeled only when clear of the lines below/above.
  - Dry run over all 85 books (18,291 pages, text-layer drawing order and analysis order, old vs new): only Book 09 (126 pages), Book 01 (5 table pages) and Book 30 (1 newspaper page) change; no single-column page changes.
- **Clipped line starts** (`ocrfix.reread_clipped_starts`): Vision sometimes snaps a line to a coarse grid and drops its first letters; ink touching the first word (no space) on paper is re-read with the next words; kept only when the reading's word is a known word ending in the old one (or one whole lost word before it).
- **Handwriting out of the text layer** (`bookcap/handwriting.py`, `options.handwriting_pages`, `redo --handwriting-pages 198-202`): OCR reads a copy with pen strokes whited out (blobs taller than 1.8 x-heights, not a row of equal title letters, plus what they enclose); leftover non-words at a pen mark are dropped. Page images keep the handwriting. Only listed pages are touched.

Tests: `tests/test_columns_handwriting_1205.py` (invented fixtures); full suite 464 OK.

## #97 — Index pages: keep one-word lines OCR skipped, in their own rows

*Merged 2026-12-05*

Index pages lost their one-word entries from the text layer (Book 16 p. 253: two sub-entries under one heading, one under another; 10 words on that page).

**Why.** Vision skipped most lines on these index pages. The reader's own text has them, but:
- `fill_gap_lines` only set a skipped line when 3+ reader words were missing between two read lines, so a one- or two-word entry was always dropped.
- `correct_from_reader_text` glued a skipped word or two onto the next line ("production UNICEF supply and"), so the word sat in the wrong row.

**Fix.**
- `fill_gap_lines`: a word or two is now set between two lines whose boundary words match the reader exactly (letters only, so a stray comma such as "world," still anchors; a one-word line anchors via its neighbour). Each printed line of ink found in the gap becomes one row, never more rows than words. Each row is boxed to its own ink and must start at the column's edge. A speck, an empty gap or a centred ornament sets nothing.
- `correct_from_reader_text(…, image_path)`: a skipped word with letters is not glued onto a neighbour when the page shows a line of ink of its own between the two (same column, at most 4 lines of room, no other line such as a drop cap reaching in). Callers with no image keep the old behaviour.

**Dry run** (stage_ocr replayed read-only, old vs new reader-text steps on the same snapshot):
- Book 16: 13 index pages, about 47 entries added in their own rows, plus glued pairs split.
- Book 03: 10 index pages, glued entries split ("Chrome, 4–6" / "CIA, …"), 3 entries added.
- Book 07: +1 (a table header). Book 01: +4 (table cells). Book 56: 0. Book 41, Book 59, Book 05, Book 06, Book 12, Book 43, Book 63: 0.
- Words lost: none. Before the final guards, the dry run caught a drop cap beside a word ("errand."), a page range ("389–402.") and a centred ornament. Each now has a test.

Tests: `tests/test_index_short_lines_1205.py` (invented fixtures); the full suite passes.

## #98 — Columns: even split first; a table only when every break is shared

*Merged 2026-12-05*

Follow-up to #96, found checking the rebuilt Book 09's exam pages (pp. 201-202): two columns of numbered true/false items were split at the gap between the right-hand item numbers and their statements, then read as a table because some item breaks lined up.

- The most even gutter is tried first (then the widest gap).
- Table mode needs at least three shared row breaks and (nearly) every break on either side shared by the other.
- The running-text test counts only lines with letters (item numbers no longer count against it).

Library dry run (85 books, 18,291 pages, old vs new drawing order and analysis order): changes only on multi-column pages: Book 09, 5 table pages in Book 01 (113, 114, 119, 216, 263) and 1 newspaper page in Book 30 (122). No single-column page changes. New test for numbered two-column items; full suite 495 OK.

## #99 — Index pages: first/last entries and short headings over indented entries

*Merged 2026-12-05*

Follow-up to #97, from verifying the Book 16 rebuild against its index pages: 9 one-word entries were still missing.

- **Page edges.** An entry OCR skipped above the first line read or below the last (Book 16 p. 257, the last two entries; p. 258, the first and last) is now set from the reader's text. It needs the exact match of that edge line, at most two words, and lines of ink right there at the column's edge, one row per word at most.
- **Column check.** A one-word heading that barely overlaps the indented entry below it (p. 262, "toilets" over a sub-entry) was treated as another column, so three entries in that gap were skipped. Lines whose left edges are within two line heights now count as one column.

Dry run against main (stage_ocr replayed read-only on Book 16, Book 07, Book 05, Book 03, Book 59, Book 41, Book 06, Book 56, Book 43, Book 04, Book 13):
- Book 16: +7 entries on pp. 257, 258 and 262.
- Book 43 p. 56: +1 (a table cell's "24 percent" at the page foot, real text).
- Every other book: no change. Words lost: none.

The one entry pair left on Book 16 p. 257 sits around an entry that the reader's own text doesn't have. Those lines can't be anchored and are left alone.

## #100 — Review queue: lines without OCR confidence

*Merged 2026-12-05*

Validation stopped with `KeyError: confidence` on the Book 16 rebuild after #99. A line that `fill_gap_lines` set from the reader's text has no OCR confidence, and the review queue read `line["confidence"]` directly when such a line was flagged. It now uses `.get("confidence", 1.0)`, the same default analysis already uses. A test is added.

## #101 — Nested close: don't let the next line's opening quote block the outer quote

*Merged 2026-12-05*

Follow-up to #93 from AUDIT-3: about 25 nested closes still lacked their printed `”`. The guard skipped the fix when the next line began with any quote mark; a straight quote there is the next paragraph's opening quote. Now only a closing curly quote (`’` `”`) blocks it.

- Replay on Book 26: pp. 31, 55, 64 (×3), 114 now end `.’ ”` as printed.
- New test fails on main, passes here; full suite OK.

## #102 — Columns: captions, sidebars, ruled indexes; clipped thin letters re-read

*Merged 2026-12-05*

Round 2 for Book 09 after the 12-05 audit (AUDIT-3): pages still read across columns in every extractor (46, 60, 62, 69, 100, 132, 136, 162, 188), pages wrong only in the content stream (61, 123, 144, 159, 196), and clipped line starts (16, 76, 96, 111, 186, 201).

- Line extents for column finding skip leading marks (bullets OCR reads off dotted rules, stray blanks); a line reaching a little way over a gutter joins its side.
- Parts of a page set 2.5+ blank lines apart are read in turn.
- Inside a column already found: two-line captions and short names are columns, the running-text test is skipped, and a short narrow caption follows the text it sits beside. Many full-width lines may span a gutter when they form a block above or below the columns.
- A side's run of lines stays whole in the section it starts in (a heading beside a sidebar no longer cuts it).
- Table mode needs level cell tops; header/folio peel ignores lines on the same row.
- Capitalised lists are columns when a printed rule runs down the gutter (detected from OCR's stacked leading dots), and running text beside a large-type title is columns.
- `reread_clipped_starts`: thinner lost letters, and a first letter half outside the box and misread ("lou" for "You"); never an acronym.

Dry run (85 books, 18,291 pages, drawing order and analysis order vs. no column handling): only multi-column, table or diagram pages change; no single-column page changes. Outside Book 09: Book 11 217, Book 01 112-115, 119, 127, 216, 263, Book 02 43, 132, Book 38 102, Book 05 61, Coddling 181, Book 30 122, 188, Book 10 158, Book 20 131 (tables, worksheets, diagrams), effective only on their next rebuild.

Tests: 6 new (invented fixtures); full suite 505 OK.

## #103 — Dotted column rules: drop their dots from the text, keep the rule for layout

*Merged 2026-12-05*

Follow-up to #102 (Book 09, AUDIT-3). OCR reads a printed dotted rule's dots as bullets at the start of the lines beside it (`• the non-firing hand`), which put junk in the text and narrowed gutters for extractors.

- `ocrfix.drop_rule_dots`: drops those leading dots where the image has dots all the way down between them (a list's own bullets have blank paper between; non-paper windows such as slides are skipped). The rule is recorded in `ocr["rules"]` and used by column finding.
- The text layer's column finding uses the OCR line boxes, as the analysis does (a large-type title is still large).

Simulated on the 20 audit pages (current OCR + this change, built as the pipeline does): content-stream order (pypdf, `pdftotext -raw`) is right on all of them, including 196.

Library dry run: same changed set as #102 (only column/table/diagram pages; no single-column page changes). Rule dots outside Book 09: 1 (Book 27 p.213). Tests: 2 new; full suite 507 OK.

## #104 — Layout readers keep columns apart; suspect words re-read from the ink

*Merged 2026-12-05*

Book 09 round 3 (AUDIT-4).

- **Plain pdftotext.** Poppler rebuilds blocks from glyph positions. Measured on the Book 09 pages: it pulls a column's words into the next block when they sit within about 1.8 line heights, and it splits a block wherever the type size changes by 5%. Now:
  - side-by-side blocks closer than 2.2 line heights give up a little at their facing line ends (at most 0.4 of a line height or a third of the word);
  - a column run's lines share one type size;
  - the band splitting for side-by-side lines no longer crosses columns.
- **Column order.**
  - Full-width lines may sit both above and below the columns (p.36).
  - Inside a column layout, blocks well apart across are read left to right even when they are not side by side (p.123, step 4).
  - A short caption beside wrapped text is read at the page's end (p.188).
- **Dotted rules** broken into runs are found run by run (p.144's two sidebars).
- **`reread_suspects`** is opt-in per book (`redo --reread-suspects WORDS`). It reads these words again with their neighbours at three sizes:
  - spell-checker unknowns;
  - 2-3 digit numbers before a capital (lost caliber dots);
  - S?W pairs;
  - words the book lists.

  A change needs two sizes to agree. A lost dot or ampersand needs one size that sees it. A split vote counts only when one reading is a word the book uses elsewhere. On 15 Book 09 pages, all 28 changes were checked against the image crops.

Dry run, main vs this branch, every page (drawn operators plus analysis order): changes only on Book 09 and the same multi-column or table pages as #102/#103. No single-column page changes. Tests: 7 new; full suite 514 OK.

## #105 — Suspect words: a decimal point seen in the ink counts as a reading

*Merged 2026-12-05*

Follow-up to #104 for Book 09. OCR dropped a caliber's leading point at every size it tried, but the point is in the ink, inside OCR's box: the first blob from the left is small, sits on the digits' baseline and stands apart. That now counts as a reading for a suspect number (opt-in `options.reread_suspects` only). A number before "caliber" is also a suspect now.

A scan of all 923 plain numbers in the book found points only where print has them (calibers), plus contents and index leader dots. Those are never suspects, because the rule needs a capital or "caliber" after the number. Test added; full suite 515 OK.

## #106 — Book 09 round 4: wrapped-text sidebars, pledge columns, labels, checked corrections

*Merged 2026-12-05*

Book 09, AUDIT-5 items.

- **Reading order.**
  - Gutters whose crossing lines run through a column (a sidebar's long lines) rank below clean ones (p.130 regression).
  - Spans above and below the columns are allowed when the sides stand side by side (p.3's pledge columns).
  - A picture-side block that starts well down the page, or that doesn't continue the wrapped text, is read at the page's end (pp. 130, 188).
  - `options.labels_last`: a picture's labels beside the text are read last (p.71 "Case").
- **Plain pdftotext.**
  - Neighbouring blocks on column pages are set 6% apart in type size; poppler grows a block only within 5%.
  - Large-title runs keep their own size (p.60), and runs come from OCR's boxes.
- **`options.ocr_corrections`.** Per-book entries, each checked against the page image:
  - word-for-word replacements;
  - a missed line added only when the ink under the named line reads as the expected text (p.132 "aim.").
- **`reread_suspects`** keeps closing marks the OCR lost (p.189).

Dry run, main vs this branch, every page of the library (operators plus analysis order): changes outside Book 09 are only on table, form, diagram and column pages. These are Book 11 217, Book 52 62, Book 01 (11 table pages), Book 07 49, Book 02 43/87/132, Book 38 102, Book 05 61/215, Coddling 181, Epigenetics 124, Book 30 122/188, Book 10 158, Book 59 170, and Book 20 131/133. No single-column page changes. Tests: 4 new; full suite 519 OK.

## #107 — Book 09 round 4b: lone logo no longer defers a column; step numbers; picture-text drops

*Merged 2026-12-05*

Follow-up to #106 after checking r17 in all three extractors:
- p.3: a lone logo above the pledge columns made column 1 look like a late-starting side, so it was moved to the page's end. Deferral now needs the running text to have lines of its own above that point.
- Step numbers set large beside captions: on column pages they are read before their caption. With `labels_last` they leave the text layer, because they land inside a caption's sentence in plain pdftotext (p.74).
- `ocr_corrections` gains `{"page", "drop"}` for picture text checked on the image (p.130 magazine covers, p.188 portrait caption).

Dry run vs main (#106), every page: only Book 09 pages change. Full suite 519 OK.

## #108 — Column deferral: count only running-text lines clear of the other side

*Merged 2026-12-05*

A title centred across p.3's pledge columns counted as running text above column 1, which sent column 1 to the page's end in r18. Only lines clear of the other side's width count now. Dry run vs main, every page: only Book 09 pages 3, 162 and 190 change. Full suite 519 OK.

## #109 — Wider gutter trim on column pages; slanted drawing labels out of the text

*Merged 2026-12-05*

- Line ends facing a narrow gutter now give up to half a line height (was 0.4), so p.130's sidebar stays apart from its column in plain pdftotext.
- With `labels_last`, short slanted labels over a drawing (p.71) leave the text layer, because plain pdftotext spells them out one letter per line.

Dry run vs main, every page: changes only on Book 09 and on the column and table pages already listed for #106. Full suite 519 OK.

## #110 — Book 09 round 5: undo round-4 stream regressions; labels read last, not dropped

*Merged 2026-12-05*

AUDIT-6 ruled that Book 09 is judged on stream order (pypdf, `pdftotext -raw`). Round 4 broke pages that were right in r16. This PR restores them and keeps the AUDIT-5/6 fixes.

- **Labels stay in the text layer, read at the page's end:**
  - slanted drawing labels;
  - a row of photo names under the text;
  - the words and digits round a diagram, when three or more stand alone.
- **Step numbers:** a step's large number stays in the text layer again, read before its caption. Removing it changed the page layout and broke the caption columns.
- **Label correction:** a new correction type, `{"page", "label"}`, keeps a line of picture text and reads it last.
- **Leaders:** a run of dots (`..`) at the start of a phone number is not a printed rule.
- **Forms:** a side made of lines spread down the page (a form's blanks) is not a column.
- **Removed:** the round-4 page-end deferral rules, the per-block type sizes, and the title-size runs. They served plain `pdftotext` only, and the type sizes split words in `-raw`.

**Tests:** 8 new tests with invented fixtures; 6 of them fail on main. Full suite: 527 OK.

**Dry run (18,291 pages, main vs branch):**
- Book 09 changes, plus 28 pages in 13 other books. Each of those 28 is a column, table or form page under main (2 to 32 blocks), so no single-column page changes.
- 18 of the 28 change only in type size.
- 10 change order:
  - in 6 of them, deferred sidebars, tables or forms go back to their pre-round-4 order;
  - 4 tables or forms that main splits into columns become single blocks (Book 01 118, Book 07 49, Book 02 87, Coddling 181). They now match the pre-round-4 code.

## #111 — redo --ocr-corrections accepts drop and label entries

*Merged 2026-12-05*

The `--ocr-corrections` check rejected `{page, label}`, the entry type added in #110. The check is now `cli.valid_corrections` and accepts find/replace, below/text, drop and label entries. Added a test. Full suite passes.

## #112 — Nested close: keep the outer quote on a page's last line, before a misread opening quote, and after a broken word's rest

*Merged 2026-12-05*

`reconcile_lines` still dropped the outer quote of a nested close (`’ ”`) in three places:

- **The page's last line.** Nothing after it bounded its share of the reader's text, so closing quotes after its last matched word were left out. Now, when the line ends on a matched word and the reader's text after it is only closing quotes, they are included.
- **Before the next paragraph's opening quote that OCR read as a mark of its own** (e.g. `«`). The insert was `” “`, which the closing-quote-only rule refused. Now the closing part is kept and the opening quote is left to the next line.
- **A line holding only the rest of a broken word** (`resched-` / `ule.’`). Its body was empty after the head fix, so the line was skipped. Now a span of only closing quotes after it is added.

Dry run over all 16,738 reader-text pages (old vs new `reconcile_lines` on each page's OCR): 12 lines change, all adding `”`. 5 are the audit's targets and 7 more are genuine printed `’ ”` checked on the page images (3 in Book 07, 1 in Book 40, 3 in Book 53). No other line changes.

Tests: `tests/test_nested_quote_ends_1205.py` (invented text). Its 3 positive tests fail on the old code and its 4 guard tests pass on both. Full suite: 535 OK.

## #113 — Outer quote of a nested close read from the ink where the reader's text leaves it out

*Merged 2026-12-05*

Follow-up to #112. Some lines print a nested close (`’ ”`) but Apple Books' text has only `’` there, with no `”`. This shows up in the page's first paragraph, and `captures.jsonl` lacks it too. Reconciling with the reader's text can't add a mark the reader's text doesn't have, so the text layer kept only the `’`.

New `outer_quote_from_ink`, run after `reconcile_lines`/`fill_gap_lines` on reader-text pages. It considers a line whose last word ends in a letter, sentence punctuation and `’`, where the reader's text has that word with no `”` after it. It adds ` ”` only when `closing_double_after_single` finds all of the following in the ink right of the word:
- the last three components are top-heavy, comma-shaped marks at the top of the letters, using the `quote_like` limits from `quote_tail_from_ink` (#87/#88/#92);
- the last two are a pair: the same size, tops aligned, side by side;
- the third mark (`’`) is the same size and height, set against the mark before it, a space or less before the pair;
- the component before `’` is not a mark;
- nothing else follows on the line (the crop reaches well past the pair).

Lines the baseline measure skipped (a tall box around a word or two) take their baseline from the mode of their letters' bottoms and use the page's x-height.

Tests (`tests/test_outer_quote_ink_1206.py`, drawn at run time with invented words):
- adds the quote: a printed `’ ”`, and an unmeasured line;
- leaves the line alone: `’` alone, `’` plus a footnote number, `’ ”` plus a footnote number, a plural possessive, `’` plus a dash, `’` plus an ellipsis, a straight `"` already in the layer (not doubled), the reader already having `”`, and the reader lacking the word.

Full suite: 546 OK.

Dry run over the whole library (16,738 reader-text pages, main vs this branch): 28 lines change, all adding `”`. 21 are from the ink rule, and every one was checked on a crop of the page image as a printed `’ ”`. The other 7 come from #112 in books not yet rebuilt. Books touched: Book 13, Book 52, Book 24, Book 26, Book 28, Book 21, Book 40, Book 03, Book 06, Book 04, Book 63, Book 43, Book 62 (plus Book 07 and Book 53 from #112).

## #114 — Drop the gutter trim so selection covers whole words

*Merged 2026-12-05*

Removes `_part_blocks` (the column-gutter box trim from #106/#109). On Book 09 it made viewers highlight part words at column edges (p.31: "automati", "separat", "onsists"). Text, search and copy were always complete; stream order (the audit bar) is unchanged. Plain `pdftotext` splices on column pages return as a caveat.

Tests: 533 pass (the trim's two tests removed).

## #115 — Ink outer quote after the reader's dashes

*Merged 2026-12-05*

Follow-up to #113. The ink rule ran before `reader_typography`, which sets the book's dashes only on lines whose words still match the reader's one for one. An outer quote the reader's text lacks breaks that match, so on those lines em dashes stayed hyphens. In the #113 rebuild this happened on two lines: Book 43 p142 and Book 62 p11.

The rule now runs after `reader_typography`. Tests: a drawn fixture keeps the reader's dash and still gains the quote, and a source-order guard. Full suite OK.

## #116 — OCR corrections: missed step numbers put back on their ink; drop at a spot; junk words out

*Merged 2026-12-06*

Book 09 r22: the circled step numbers OCR missed, and the picture text Jonathan wants out of the text layer.

- **New correction `{"page", "at": [x, y, w, h], "text"}`**: reads the ink inside `at` again and adds the word there.
  - Strokes touching the box's edge (the ring round a step's number) are left out.
  - The word's box hugs its own ink, and the fitted-box pass leaves it alone (`fixed_box`).
  - If a short word was already read there (a misread like "G" for "5", or a box covering the whole ring), it is corrected and re-boxed instead of doubled.
  - The word is added when the new reading agrees. An entry marked `"seen": true` (checked on the page image by a reader) is added even when it doesn't: Vision reads many lone figures as nothing or as "cO" / "†7".
- **`drop` takes an optional `at` box**, so one of two same-text labels can be dropped.
- **`find` with an empty `replace`** takes junk words out of a line, such as a rule read as `_____`. If no words are left, the line leaves the text layer.
- **Stream order:** each step number is read right before the first line of the caption it heads. That caption is:
  - the text beside the number;
  - otherwise the nearest text below it in its column;
  - otherwise the text just above it (a number set under its caption).

  Before, numbers over photos were read as a row of their own.
- **Type size:** a corrected number no longer sets the page's usual line height. On pages with few lines, the tall digits had raised the median and enlarged the captions' type, which glued words in `pdftotext -raw`.

**Tests:** 11 new tests (invented fixtures, fake reader). Full suite: 557 OK after rebasing on main.

**Dry run:** text-layer order on every workspace page with a lone number (755 pages), branch vs no step rule. Only Book 09 pages change, because the rule needs a corrected number or a page in columns.

## #117 — Labels dropped by a correction still mark out the page's columns

*Merged 2026-12-06*

Follow-up to #116, found in the Book 09 r22 guard.

When a drawing's callout labels leave the text layer (as `drop` corrections), the caption left beside the body text stops looking like a column. pypdf then read it row by row with the text beside it:
- p.34: a parts-drawing caption interleaved with the column's last lines;
- p.104: a figure title joined the first body line.

The fix:
- Lines dropped by a correction are now marked (`dropped`) in `figure_lines`.
- The text layer uses them as layout hints when finding the page's columns.
- Hints apply only when the page's own lines show no columns, so pages whose columns still stand are unchanged (p.40 kept its order).

Effect, checked on Book 09's r22 OCR: only pp.34 and 104 change, back to their r21 order. No other book has `drop` corrections.

**Tests:** 1 new test (invented fixture), full suite 558 OK.

## #118 — Tables read across; a table heading read out of order isn't set again

*Merged 2026-12-06*

Regressions found after the 12-06 inkquotes rebuild (Book 52, Book 21, Book 07).

- `analysis.column_blocks`: a line counts as starting with a small letter only when its first letter starts a word. A percentile table's header ("95th ...") counted as lowercase running text, so the page split into columns and the table's first data column was read apart from its rows.
- `ocrfix.fill_gap_lines`: reader words that match an OCR line no reader word matched (read out of order: a table's first heading sorted after the cells level with it) are not set again from the reader's text. Book 07's table had its first heading twice, once boxed across the table's top rule.

Library-wide guard (text-layer ops + analysis order for all 85 books / 18,291 pages, old vs new): only Book 52 p62 changes. fill_gap_lines (rerun from each page's OCR without its reader-filled lines): 6 pages stop getting a duplicate (Book 07 185, Book 03 42, Book 01 165, Book 02 42, Book 10 104/129); each word is already an OCR line on its page. Book 09: no change.

Tests: tests/test_table_rows_1206.py (invented fixtures; 4 of 5 fail on main).

## #119 — Figure text from figure regions: crisp labels leave the text layer

*Merged 2026-12-06*

Jonathan's rule (2026-12-06): only text outside figures is selectable. The softness test (`separate_figure_text`) misses labels the reader drew crisp, so figures end up half-selectable.

- `bookcap/figures.py`: finds photo/drawing regions on the page image (plain numpy port of the r10 survey detector, checked cell for cell against scipy) and picks the text-layer lines that sit in them, beside them, or in callout clusters round them.
- Rule: in a figure the softness test already confirmed, all labels go except caption-like lines outside it; in an unconfirmed figure, only short non-caption lines inside or level with it, and not when the figure is text-heavy (table or slide images).
- `ocrfix.separate_figure_regions`, run in the OCR stage just before the book's corrections, only where the softness test runs. Option `figure_regions: false` turns it off.
- New correction `{page, keep, at?}` puts back a line the rule took.

Evaluation on 670 eye-judged lines across 42 books: 97% of moved lines are figure text. Library dry run: outside those 42 books it would touch only Book 53 title pages, a worksheet, a map caption and a cover credit, all protected by `keep` entries. Book 09 and the scans are untouched because the gate is off there.

Tests: 9 new; the full suite passes (572).

## #120 — Keep corrections survive the later picture-text steps

*Merged 2026-12-06*

A `keep` correction put a line back into the text layer, but figure_text_out ran after the corrections and its whole-page rule (no running text, 3+ picture lines) took it out again. Found on Book 11 p.243, a back-page ad whose blurb sits under a book-cover picture.

- `apply_corrections` marks a kept line `kept`.
- `reader_text_lines` counts `kept` lines as the book's own text, so every later step that respects reader text (figure_text_out, facing_figure_out) leaves them.
- 3 tests; the full suite passes (575).

## #121 — A keep correction also marks a line still in the text layer

*Merged 2026-12-06*

Follow-up to #120. On Book 11 p.243 the blurb lines are still in `ocr["lines"]` when the corrections run; `figure_text_out`'s whole-page rule takes them out afterwards. So the `keep` found nothing in `figure_lines` and did nothing. Now, when the line isn't in `figure_lines`, `keep` marks the matching line in `lines` as `kept`, and `reader_text_lines` leaves it in place.

- Verified on the real book: p.243 keeps its 8 lines (headline, blurb, "AVAILABLE AT SEEJESUS.NET"); the cover lettering stays out.
- 1 new test; the full suite passes (576).

## #122 — A missed-line correction can read its own box

*Merged 2026-12-06*

A \`below\` correction re-read only the band under the base line's own columns, so a note set flush left under a centred heading (Coddling p.213, endnote \"1. LaFreniere (2011).\") was never found. An optional \`at\` box ([x, y, w, h], OCR coordinates) is now read instead.

- Test: \`test_a_missed_line_read_in_its_own_box\` (without \`at\` nothing is added; with it the line lands flush left).
- Full suite: 577 OK. Checked on the real page: Vision reads \"1. LaFreniere (2011).\" exactly.

## #123 — Tables stay selectable

*Merged 2026-12-06*

Jonathan's decision (2026-12-06): tables are typeset text and stay selectable, captioned or not.

**Problem.** Some tables were half selectable: a cell's short wrapped last line (Book 01 p.113 "gages.", "ucts.") or a short cell (Book 06 p.21 "Player", "MF"; Book 01's score columns) left the text layer, because the reader's-text match needs 8+ characters or 2 words. Captioned tables ("Table n") were moved out whole since 7b2db73.

**Change** (`bookcap/ocrfix.py`)
- `figure_text_out`: only captioned *figures* move their area out; table captions no longer do.
- `reader_text_lines`: short lines count as the book's text when they continue the line above in the reader's text, or sit in a table grid (`_table_cells`: 3+ rows of 2+ aligned cells, at least half of them found in the reader's text — a bar chart's labels don't qualify).
- `separate_figure_text` checks the whole page; a captioned figure's area overrides the short-line keep.

**Checked.** Scanned all books: 970 lines on 97 pages come back, every page eye-checked. 12 pages of diagram/chart labels that come back are handled per book with drop corrections (workspace, not Git).

Tests: 3 new (`tests/test_tables_selectable_1206.py`), 2 updated to the new rule; full suite 580 OK.

## #124 — Reader text: take its punctuation; match table rows left to right

*Merged 2026-12-06*

The 12-06 text-layer scorecard reads each finished PDF the way Preview copies it and compares it with Apple Books' own page text. Its commonest remaining defect was a missing sentence stop: OCR read the word right but dropped its stop, question mark or closing quote. `reconcile_lines` treated the two words as the same and kept OCR's.

**Changes in `bookcap/ocrfix.py`**
- `_rt_punctuated`: a word whose letters match the reader's word takes the reader's punctuation around it. It only ever adds marks, because the reader's text drops the last stop of a paragraph carried over to the next page. OCR's letters (small caps), note numbers and hyphen breaks stay.
- `_rows_left_to_right`: lines OCR lists along one row, such as a table's cells, are aligned left to right. This fixes the Book 06 roster, where "Jan Novak" had been replaced by "6 Michael".
- `_rt_other_number`: a number is never swapped for a different one. When that happens the rows have been matched out of step; it is not a misread.

**Trial rebuild (before → after)**

| Book | Missing stops | Other missing punctuation |
|---|---|---|
| Book 06 | 17 → 6 | 49 → 9 |
| Book 11 | 8 → 2 | 25 → 3 |
| Book 39 | 8 → 1 | 13 → 6 |

Coverage is the same or better in all three. The guard showed changed letters only on Book 06' table pages, where names are now correct.

**Known gap:** wrapped two-line cells in the Book 06 richest-people table (p41) are still misgrouped by OCR itself.

Tests: 591 OK, including 11 new ones in `tests/test_reader_punctuation_1206.py`.

## #125 — Text-layer scorecard: bookcap scorecard

*Merged 2026-12-06*

Adds `bookcap scorecard [books] --out DIR`. It reads each finished PDF's text the way Preview copies it and compares that with Apple Books' own page text, page by page. The command is read-only.

**Changes**
- `native/BookcapNative.swift`: new `pdftext` command (PDFKit page strings), with a `native.pdftext()` wrapper.
- `bookcap/scorecard.py`: aligns each page's words and puts every difference in one class: missing, figure (allowed), moved, letters, spacing, missing sentence stop, other missing punctuation, extra. The reader text's own quirks are not counted as losses: a repeated paragraph, a screen page that runs past the printed page, and a carried-over paragraph's dropped stop.
- Output: `scorecard.json`, `rates.json` and `SCORECARD.md`. The proposed pass bar is coverage, order and letters ≥ 99.9%, ≤ 1 missing stop and ≤ 5 other missing marks per 10k words.
- `run()` builds the native helper once before starting its worker processes; when each worker built it, they raced.

**Checks**
- On 2 books, the numbers match the prototype script exactly.
- Tests: 601 OK, including 10 new ones in `tests/test_scorecard_1206.py`.

## #126 — Reader text: fix r13 audit regressions (note numbers, labels, margin order)

*Merged 2026-12-06*

The r13 audit rebuilt all 78 reader-text books with #124, then read every page whose letters or digits changed. It found these regressions, now fixed:

- **Note numbers:** OCR's "peace.30" is kept. The reader's "2.18" and "19752" are taken again; they were refused as other numbers.
- **Doubled note numbers:** a note number the reader glues to a word ("45Wikiquote") is not taken when OCR read that number in the margin on the same row. This also fixes the "6 6Wikipedia" doubles already in the PDFs.
- **Margin labels:** a margin label and its line (2 lines on a row) keep OCR's order. Only rows of 3 or more cells are sorted left to right. This fixes the lost "pist:", the doubled "per- perfectly", and Book 52's lost "3." and "Academic".
- **Labels:** no bracket is added to a figure label ("PRONUCLEUS).").
- **Blank-image mark:** the reader's blank-image mark (U+FFFC) is never taken.
- **Table numbers:** a table's numbers are kept when the reader's segment has a different length.

Replayed on 6 books, old code against new: every remaining letter change is a de-duplicated note number, a correct note number taken from the reader, or one Book 43 table cell that was wrong before as well. Tests: 601 existing plus 8 new pass.

## #127 — r14: Code p51 ellipsis, Book 02 p247 footnote split

*Merged 2026-12-06*

Two text gaps left after r13.

- **Book 23 p. 51**: OCR read ". . . I should" as "...1 should". The table-number guard in `reconcile_lines` treated "...1" as a number and kept OCR's. The guard now applies only when the reader's words also contain a number.
- **Book 02 p. 247**: a lone two-line footnote was read as one garbled line. `split_merged_lines` missed it because the short second line falls under the 45% ink level. Sparse pages now also try lower levels (0.3 and 0.2). The existing reads-better check still guards the change.

Checks:
- Both new tests fail on main and pass here.
- Full suite passes: 612 tests.
- Replaying `reconcile_lines` on 8 dumped books: only Code p51 changes.
- Sparse-page scan of every book's OCR: only Book 02 p247 changes.

Left as is: TtS p133 and GtG p284 table headers. The raw OCR misreads the cells, and step 2 writes tables up from the page image.

## #128 — Fiction variant support; cover no longer blocks production

*Merged 2026-12-07*

Wires the summary-framework fiction variant (SUMMARY_FICTION.md, approved by Jonathan 2026-12-07 for the Book 42 pilot) into the pipeline.

- `bookcap meta BOOK --set form=fiction|nonfiction`
- produce: fiction books get `form: fiction` in the front matter, SUMMARY_FICTION.md as an input to write/validate/correct/recheck, and a fiction note in each brief
- check_summary: fiction layout accepted (Premise/Themes, **Events.**, `### The ending`); nonfiction unchanged
- textexport: the cover figure is skipped, matching review export, so it no longer leaves a blocking `figure-not-represented` issue

Tests: new `tests/test_fiction_variant.py` (5); full suite 617 OK before the cover fix; check_summary + fiction tests rerun OK after it. The cover fix is verified on Book 42, which no longer shows the cover issue.

## #129 — check_summary: roman chapter numbers no longer match the wrong section

*Merged 2026-12-07*

Chapter keys are compared exactly first, then as a whole-word sub-key. Before, "chapter i" matched inside "chapter ii/iv/ix" and "chapter v" inside "chapter vi/vii/viii", so citation-placement (S5) and proportion (S12) checks for Book 42 scored chapters against the wrong sections (16 false warnings; 0 after the fix, matching an exact-match recount).

Test: `RomanChapterKeys` in tests/test_fiction_variant.py.

## #130 — Judge each book against Apple Books' own text; regression gate

*Merged 2026-12-09*

Step 1 freeze work: each book passes or fails on its own against Apple Books' text.

- **Reader-text gate** (`readercheck`): a page fails when a run of 5+ reader words is missing from the PDF, or its letters fall under 90%. Figure and table pages are noted, not stopped. pdftotext is a second reading; index A–Z bars are ignored.
- **False alarms cleared**: low-confidence, near-empty or ink-without-text pages, and duplicates, when the reader's text settles them. Accepted problems are recorded by key and never asked again.
- **Lost lines filled** (`fill_lost_runs`): drop-cap first lines and footnote tails put back from the reader's text.
- **Regression set**: 10 books, judged against the reader's text.

Regression: 10 of 10 books with no differences. Book 02 pages 166 and 234 are better; Book 16 now passes. Book 01 and Book 09 were fixed in this branch (a gate false alarm on table pages, and the rebuild of a file-source book). Library check: 71 books pass; 6 have real lost lines, which are being rebuilt.

Tests: 633 + new OK.

## #131 — Filled lines skip words their neighbours show; text layer as a third reading

*Merged 2026-12-09*

Follow-up to #130, found while rebuilding the books with lost lines:

- **fill_lost_runs**: a filled line no longer repeats a word its neighbour already shows. Book 20 p172 had \"51.Weimann,\" before the line \"51. Weimann, E., …\"; p188 had \"Neu-Neurol\".
- **Reader check**: the text layer's own lines are now a third reading. A boxed sidebar beside a column, which both PDF extractors read interleaved, no longer counts as lost (Book 20 p133). Real lost lines still fail, because the text layer lacks them too.

The regression result goes in a comment before merging.

## #132 — Hold summaries when a detected chapter structure looks wrong

*Merged 2026-12-09*

A detected structure can match every contents entry and still be wrong. The 81-book library build turned up four such books:
- **Book 05:** only the first contents page was read, so one chapter ran from p. 136 to the end.
- **Book 28:** labels were paired with the wrong titles ("… CHAPTER"), and chapter 8 and the epilogue were missing.
- **Book 64:** garbled titles ("Chapter Two: Chapter Three …").
- **Book 02:** the index division hid 30 pages of footnotes.

**Change**
- `structure.doubts()` flags three patterns in a detected structure:
  - a body division longer than max(60 pages, 30% of the book);
  - a garbled title;
  - an index longer than max(40 pages, 15% of the book).
- The structure stage adds the doubts to `problems` and sets `ok: false`, so the existing source gate holds the summary until the operator acts. Operator structures are never second-guessed.
- New `bookcap structure accept <book>` confirms a false alarm by keeping the detected divisions as the operator's.
- Separate commit: a docstring in `scanclean.py` named a denylisted book title, and the pre-push leak guard refused every push until that was fixed. The title is replaced with a generic phrase.

**Effect on the library:** the rules were dry-run on every detected structure in the workspace. The only hit is Book 38, whose chapter 3 really is 102 pages (NSA slides); it needs `structure accept` before its summary. The four books above already have operator structures.

A fourth rule (a chapter after back matter) was tried and dropped as too noisy.

**Checks:** unit tests 640/640, with 4 new tests in `tests/test_structure.py`. `bookcap regress` is running; the result will be added here before merge.

## #133 — Docs: per-book summaries closed; finished books go to the library build

*Merged 2026-12-10*

Docs only (README, CLAUDE.md, OPERATOR_GUIDE). No code change, so no regress run.

- Per-book summaries are closed (decided 2026-12-10). A finished book stops at PDF_READY and the library builder (book-notes/library-tools, outside this repo) makes its library file: full text plus highlights. The summary stages stay for on-request use.
- New operator-guide section: "Adding a finished book to the library".
- Notes that finished books' captures/ and ocr/ were trashed on 2026-12-10, so the regression set must be re-captured before the next regress.
