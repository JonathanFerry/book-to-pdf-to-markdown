# Testing: what is proven and what stays heuristic

Run: `.venv/bin/python -m unittest discover -b -s tests -t .` (1,549 tests as of v1.6.8;
`-b` hides the output of passing tests). CI runs every test on a macOS runner. On Linux it
runs the same discovery: tests that need macOS (Vision, PDFKit, textutil; 125 in that job) skip themselves with
`skipUnless(native.is_macos())`, so a new portable test runs on both without being listed anywhere.
Linux needs `poppler-utils`, `qpdf` and a system word list at `/usr/share/dict/words` (`wamerican` on Debian and
Ubuntu; macOS has one). Tests that need the word list skip themselves with `tests.helpers.needs_word_list`.
The Linux job also runs the leak guard, Ruff (`ruff check`, `ruff format --check`), mypy over `bookcap` and
`contrib/bookcap_contrib` (eight modules with known errors are listed as skipped in `pyproject.toml`), and a
coverage report. A third job, `safeguards`, runs the leak guard over the whole history and the dependency audit. Dependabot proposes security updates only. Every fixture (page images, PDFs, photos) is generated at run time.

## Coverage

Measured on both systems, lines and branches together, for the `bookcap` package (`contrib/` is tested but not
counted). No code is excluded by hand; coverage.py itself skips an interface's empty declarations (`capture/driver.py`). The two figures answer different questions:

| Job | What it can run | v1.6.7 | v1.6.8 | CI fails under |
|---|---|---|---|---|
| Linux (`checks`) | everything but the calls to Apple Vision, PDFKit, textutil and Apple Books | 71% | 82% | 80% |
| macOS (`full-suite`) | everything but a live Apple Books window | 84% | 85% | 83% |

The Linux figure is lower because the macOS-only tests skip there, not because the code is untested. Each threshold is
about two points under what its own job measured, so it catches a loss without failing on noise.

`tests/portable.py` lets the pipeline's own tests run on Linux: it stands in for the Apple calls only (what Vision reads
on a page is known, because the test drew the page) and leaves the stages, the manifest, Poppler, pypdf and qpdf real.
The stand-ins also shut out a real Vision process that an earlier test left running. A pass there says that the pipeline handles a reading correctly, not that Vision reads correctly; that is proven on macOS.

| Test file | What it proves |
|---|---|
| `test_recovery.py` | a run killed between two stages, or between moving a finished file and recording it, continues and redoes nothing; a damaged or missing PDF is rebuilt; a held book stays held until it is accepted, and only a book waiting for review can be; a changed language, a page no tool can read or an unproven end never passes |
| `test_queues.py` | an unapproved batch converts nothing; a busy, crashing or failing book doesn't stop the others and is reported; retries end |
| `test_review_import.py` | a reviewer may fill in what OCR could not read but not replace good text; every result is recorded with its verdict, an interrupted review goes on with what is left, and the token budget is a ceiling |
| `test_pdf_verification.py` | a PDF with a missing line, pages out of order, a changed picture, misplaced words or encryption fails, each for its own reason |
| `test_fulltext_check.py` | the Markdown check finds lost, repeated and unordered pages |
| `test_portable_routes.py` | photos, EPUBs and the regression gate: what is missing from a source is found, a rebuild that differs is never called the same |
| `test_ocr_helper_process.py` | a helper that hangs, dies or answers short is replaced or refused, never taken as complete |
| `test_leakguard_protections.py`, `test_release_gate.py` | see below |

These tests were checked by breaking the code on purpose, 23 times (a check switched off, a save left out, an off-by-one):
each breakage makes at least one of them fail.

## The capture engine against a fault-injecting simulator

`bookcap/capture/sim.py` models a reader app on a virtual clock. A test passes only if the engine
commits **exactly** the book's screens, once each, in order, with start and end proven — or stops
(PAUSED/SKIPPED) without claiming completion.

| # (brief) | Test | What it proves |
|---|---|---|
| 1 | `test_01_normal_capture` | every screen once, in order; all adjacencies proven by back-step |
| 2 | `test_02_turn_does_not_advance` | dropped key presses are retried one at a time; nothing lost or doubled |
| 3 | `test_03_turn_advances_too_far` | 2- and 3-screen jumps are detected and the skipped screens recovered in order |
| 4 | `test_04_duplicate_screenshot_never_committed_twice` | an unchanged screen is never stored as a second page |
| 5 | `test_05_missing_page_cannot_pass_silently` | a jump beyond repair pauses; only the contiguous prefix is committed |
| 6 | `test_06_delayed_transition_and_loading_placeholder` | slow renders, white placeholders and an animated spinner are waited out, never committed |
| 7 | `test_07_focus_loss` | focus loss: one re-activation then continue, or pause; keys never go elsewhere |
| 8 | `test_08_crash_mid_capture_then_resume`, `test_08b_…`, `test_08c_…` | process death during a press, a screenshot, between file rename and journal append, or halfway through writing a journal line loses nothing; resume completes exactly, also after a second interruption |
| 9 | `test_09_resume_when_reader_moved`, `test_09b_…` | resume finds the position when the reader was moved ahead or back; pauses with a recovery target when it is far away |
| 10 | `test_10_false_end_of_book`, `10b`, `10c` | a frozen reader pauses (not "end"); a reader reporting "6 of 14" contradicts an apparent end; distinct look-alike pages that satisfy **upstream's** end rule are all captured |
| 11 | `test_11_legitimate_blank_or_repeated_pages` | blank pages don't end the book; an exactly repeated page is kept when the reader reports positions |
| 12 | `test_12_corrupted_screenshot`, `12b` | truncated screenshots are retaken; persistent failure pauses; a damaged committed file is detected by hash on resume and re-captured |
| — | `TestGuards` | protected/black windows are SKIPPED; resize restored or paused; lock and quit pause; the screen limit never means "complete"; mid-book start is rewound; the screen-equality metric separates text pages |

## OCR, visuals, PDFs, routes, batch

| # | Test | What it proves |
|---|---|---|
| — | `test_clean_page_accuracy` | Vision CER < 1 % on a clean synthetic page; header/page number recognised |
| 13 | `test_13_low_confidence_page_is_flagged` | a degraded page is flagged for review, not passed off as text |
| 14 | `test_14_table_and_diagram_are_flagged_for_image_review` | a table and a causal diagram are flagged; the diagram region is located; the caption is not taken as the figure |
| — | `test_two_column_reading_order` | columns are read in order |
| 15 | `test_15_…`, `15b`, `15c` | photos in wrong name/time order, one camera-rotated, a two-page spread, a re-shot duplicate: order from printed page numbers, rotation applied, spread split, duplicate dropped and recorded; a missing photo is caught; without an expected range the book is NEEDS_REVIEW |
| 16 | `test_16_searchable_pdf_generation_and_extraction` | poppler, pypdf and PDFKit each extract every page's text (≥ 0.97 similarity, CER < 2 % against the drawn text); PDFKit search hits the right page; word boxes match; renders equal the source images; labels and metadata correct; qpdf clean |
| — | `test_scrambled_pages_are_detected` | a PDF whose pages are out of order is caught |
| — | `TestPDFRoute` | route A preserves page content byte for byte, strips reader markup (keeps links), repairs image-only pages, skips encrypted PDFs |
| 17 | `test_17_rerun_is_idempotent` | a finished book reruns with no OCR and no stage re-run; a deleted PDF is rebuilt byte-identically |
| — | `test_crash_during_capture_then_rerun_resumes` | resume through the whole pipeline after a mid-capture kill |
| 18 | `test_18_batch_with_one_failed_book` | one corrupt source fails, three books complete, the status files say so, a rerun skips finished books |
| — | approval / duplicates / retries | unapproved batches don't run; duplicate jobs are refused; transient failures back off exponentially (bounded) and persistent ones end FAILED |
| — | `TestManifest` | torn journal tails skipped on read and moved to `<journal>.torn` before the next append (also mid-UTF-8, missing newline, repeated), corrupt middles refused, atomic writes leave no partial file, legal transitions only, one process per book |
| — | `TestLeakGuard`, `test_leakguard_protections.py` | PDFs, images, manifests, journals, tokens, denylisted strings and fingerprinted book text are refused; also books and archives in other formats, files renamed to look like text, a tool's or a Kindle's exported text, credential files, a home folder's path, a Google Drive link, a denylisted author, and anything of this kind anywhere in the history |
| — | `TestQuoteRepair`, `TestFolioRepair`, `TestSuspectFlags` | garbled closing quotes are repaired only inside an open quotation and never eat a real letter ("If", "Jimi", hyphenated words); a folio is corrected only to the predicted number and never duplicated; italic misreads and unread drop caps are flagged, never changed |
| — | `test_margins.py` | in a scanned book, running heads, page numbers and scanner stamps that repeat or count on across neighbouring pages leave the text; what only looks like one stays: chapter titles, numbered poems, letters and exercises, dates, years, first lines of verse, table heads, repeated last lines; numbered poems don't number the pages; a reader app's screens are untouched; a book whose words are mostly misread is stopped for review, one with British spelling, new words or words broken over lines isn't |
| — | `TestEpub` | a DRM-free EPUB is preserved byte for byte with paragraph markers; FairPlay, Adobe ADEPT and encrypted EPUBs are skipped; font obfuscation alone is allowed |
| — | `test_safety_stops.py` | each check that can stop a book is made to fail on its own, and the book stops with that reason: every review flag, the page count, the PDF checks (changed pages, a page without text, two tools reading different text, leftover markup, search), low OCR confidence, missing words against Apple Books' own text, broken links, the start, turns and end of a capture, and an EPUB's missing chapter or contents entry |
| — | `test_photo_completeness.py` | a photographed book is proven complete only when every page's own number was read; a picture, blank or cover that fills the place of a missing page is named and stops the book |
| — | `test_damaged_sources.py` | a JPEG or PNG photo that stops early, and a PDF page whose text or picture data is cut off or broken, stop the book; extra bytes after a picture and a missing checksum don't |

## Failures these tests found in this implementation (and fixed)

* Per-word text matrices made PDFKit split slightly tilted OCR lines into reversed one-word lines
  (found by a randomized fixture; text layer now writes one run per line).
* A 0.05 % "same screen" tolerance merged distinct pages differing only in a caption and declared a
  one-screen book complete (test 10c); a 40-grey-level pixel tolerance accepted a grey loading
  placeholder for a white blank page (pilot). Tolerance is now bit-level with a caret allowance.
* The printed-page resolver hid a missing page by out-voting the pages before the gap (test 15b);
  in the photo pilot, placing unnumbered pages into number gaps hid a left-out page. Basing completeness
  on the page count didn't settle it, because an unnumbered picture or cover makes up the count: since
  1.5.5 a page counts as proven only when its own number was read.
* Photo statistics (ink, blur, spread gutter) were taken over the whole frame, so the dark surface
  around a photographed page made a blank page look inked and blurred and hid a spread's gutter.
* A dropped key during verification, focus loss during verification and placeholders during the
  return step (tests 2, 6, 7).

## What remains heuristic or unproven

* **The simulator is a model.** It cannot reproduce every behaviour of Apple Books (e.g. its exact
  animations, iCloud loading, overlays). A live Apple Books pilot run is the check for that.
* Reading order on complex layouts, header/footer detection, table/figure/formula detection,
  footnote detection and chapter headings are heuristics; they flag, they do not prove.
* OCR continuity across page boundaries is not used as proof of completeness anywhere.
* The leak guard's lists of titles, private strings and book fingerprints exist only on the owner's Mac, so CI checks
  file types, names, content signatures, secrets, paths and links, but not titles or book text.
* The book-text leak check samples 1 in 16 ten-word shingles: long passages are caught with
  near certainty, a short quotation may not be.

## Summary production (summary-framework 3.2)

No test calls a model. `tests/prodfix.py` builds an invented two-chapter book (source text, permanent
"PDF", structure) and a fake `claude` executable that plays writer, validator, corrector and rechecker.

| Test file | What it proves |
|---|---|
| `test_structure.py` | contents-page parsing (dot leaders, wrapped titles, roman numerals, a contents page joined into one paragraph); titles canonicalised; each division confirmed against the top of its page, with a one-page offset for chapter title pages; missing or unconfirmed entries are reported as problems |
| `test_check_summary.py` | a clean three-level summary passes; each injected defect is caught: an invented quotation, a quotation on the wrong page, a citation to a missing page, a missing chapter, a 35-word unquoted copy of the book, a changed number (WARN), process words, a missing level, a bloated Level 1, repetition across levels (WARN), a source-text hash mismatch |
| `test_production.py` | the full run to READY_FOR_APPROVAL (4 agent stages, isolated task folders, no MCP or web tools, the read-only draft, the diff, REVIEW.md, the cost ledger); resuming without redoing a finished stage; adopting an interrupted agent's finished outputs; one bounded retry of a failed agent; the session runner end to end; the per-book budget cap; an unauthenticated CLI; the source gate blocking a missing page; an open significant finding blocking approval; `--redo`; approval voided by a later edit; upload refused without approval, enablement or per-run authorization; connector requests (new file, sha256 file reference, no conversion); md5/size verification; COMPLETE after both files verify; duplicate uploads skipped; highlight-note names refused |

On real books, `contrib/tools/pilot.py text` compares the derived source text with a trusted transcription
(page-level word and character error rates; agreement of the chapter starts).

`test_production_gates.py` (review of PR #1): an agent whose transcript audit is unclean has its outputs
quarantined and is run again, never adopted; the recheck receives the findings and the chapters it must
verify; a restored chapter verified under a differently punctuated name passes; a summary over 20% of the
book blocks until a documented editorial exception is recorded, which a new `write` clears; Drive
connector-style metadata (`parentId`, `title`, `fileSize`) verifies. The transcript audit flags absolute,
`~` and relative paths outside the task folder (Read, Glob, Grep, `ls`, `wc`), writes outside `out/` and
`scratch/`, and any tool not on its allow-list; a backticked command in a book title never reaches the CLI's
allow-list or the audit's; the CLI gets no bare Glob, Grep, `ls` or `wc` rule.

## Releases

Publish with the `release` workflow, never by hand: `gh workflow run release.yml -f version=X.Y.Z`. It runs
`tools/release_gate.py`, which refuses unless the `checks` workflow passed, with every job, on the exact commit `main`
points at. A pull request's run doesn't count: it tested another commit. It also refuses when the code, the citation and
the changelog don't name the same version, when the tag exists, or when GitHub doesn't answer. Every commit on `main` gets
a run that later pushes don't cancel. The gate can't stop someone with write access from creating a release outside it.

## Known vulnerabilities

CI runs `pip-audit` over the pinned packages and everything they install, and fails on a known vulnerability. One is excepted:

| Advisory | Package | Why it is excepted | Until |
|---|---|---|---|
| GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940, medium) | pillow, all versions up to 13.0.0 | No fixed version exists (checked 2026-12-27). A crafted image can crash a program that divides pixels with `ImageMath`. Nothing here uses `ImageMath`, and a test fails if that changes. | Pillow releases a fix: raise the pin and remove the exception |

The audit covers Python packages. It doesn't cover Poppler, qpdf, macOS or the GitHub runners.

## Warnings and dependencies

- CI runs on every pull request and every push to `main`. Check a change for unclosed files with
  `.venv/bin/python -W always::ResourceWarning -m unittest discover -s tests -t .`: it should report none.
- GitHub Actions in `.github/workflows/` are pinned to full commit SHAs, with the release they
  came from in a comment. To update one, look up the new release's commit
  (`gh api repos/actions/checkout/commits/<tag> --jq .sha`), read its release notes, and change the SHA
  and the comment together.
- Python packages are pinned in `requirements.txt` (core), `requirements-dev.txt` and, where present,
  `requirements-optional.txt`. Every few months, or when a security advisory names one of them, check
  `pip list --outdated` in the virtual environment, raise one pin at a time, and merge only with the full
  suite green on macOS.
