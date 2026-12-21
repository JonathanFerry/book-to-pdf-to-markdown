# Upstream audit: masterleopold/book-capture

Audited: `https://github.com/masterleopold/book-capture` at commit
`ab057b8be306cb6a7ad509bfd5aa57d81e8dc410` (2026-07-27, "docs: split CLAUDE.md…"), MIT licence,
© 2026 Yoichiro Hara. Every source file was read (3,353 lines: 9 Node scripts, 1 Swift file,
8 command prompts, 2 agent prompts, 1 skill, docs). Upstream has no tests and no CI ("No build, no
tests, no CI. Verification is running the thing." — its CLAUDE.md).

Upstream issue #2, "[Bug] some screenshots missed or skipped" (Mac Kindle; open): on a second book
some pages "were skipped or lost … and then [the tool] didn't have a way to cleanly recover". A
commenter points at `captureWindow` not checking `screencapture`'s return code.

## How the upstream capture loop works

`capture-books-app.mjs` (Apple Books) and `capture-kindle-mac.mjs` (Kindle) are the same loop:

1. find the largest on-screen window of the app (inline `swift -e`, recompiled per call);
2. `screencapture -l <id>` to a temp PNG, re-encode to 2000-px WebP q85 at `page_NNN.webp`;
3. compare with the previous page by a 9×8 grayscale dHash (match = Hamming ≤ 5 of 64);
4. `System Events` → `key code` (right/left arrow or Page Down) **to whichever app is frontmost**;
5. `sleep(2000)`; repeat. Three consecutive dHash matches = "end of book": delete the last three
   files and stop.

## Findings

| # | Finding | Evidence | Effect |
|---|---|---|---|
| F1 | Fixed 2 s wait after every key press; no check that the page finished turning | `PAGE_RENDER_WAIT = 2000` | A slow render is captured as the old page (duplicate); a queued key can then turn two pages (silent gap) |
| F2 | Duplicates are only used for end-of-book; a single duplicate is stored as a page; a double turn has no signal at all | loop body | Missed turns → duplicate pages; double turns → **missing pages with no warning** |
| F3 | End of book = 3 consecutive dHash matches, then the last 3 files are **deleted** | `DUPLICATE_THRESHOLD = 3`, `unlink` | Distinct pages that look alike at 9×8 px end the capture early and delete real pages. Measured on a real 208-page book: 11 of 207 consecutive distinct page pairs match under this rule (no run of three in that book). Reproduced deterministically with a run of figure plates (tests 10c) |
| F4 | Key presses go to the frontmost app; focus is never checked; the screenshot is taken by window id regardless of focus | `sendKeystroke` via System Events | If anything takes focus (notification click, dialog, another app), keys go elsewhere, the reader shows the same page, three "identical" pages follow, and the run ends early and deletes them. **Most plausible mechanism for issue #2**, and it applies to Apple Books identically |
| F5 | No journal or manifest; non-atomic writes straight to the final name; no hashes | `writePageImage` → `sharp().toFile(final)` | A crash mid-write leaves a truncated page with a valid name; nothing records what was captured or where the app was |
| F6 | Restart overwrites: Kindle always starts at `page_001`; Books `--start-page` overwrites existing files without checking | `pageNum = 0` / `flags.startPage - 1` | "No way to cleanly recover" (issue #2) |
| F7 | The captured window is "the largest window of the app"; the book is never identified | `getWindowIdByOwner` | Could capture the library window or another book |
| F8 | Default direction is right-to-left (Japanese vertical text): for an English book the default "next" key goes **backwards** | `nextKey = flags.horizontal ? 'right arrow' : 'left arrow'` | Opened mid-book: captured in reverse; opened at the start: three no-op presses → "end of book" after one page |
| F9 | `screencapture` success is not checked for content | — | Without Screen Recording permission (or for an off-screen window) captures are blank/wallpaper and pass as pages. (The issue-2 comment about the exit code is inaccurate for `execFileAsync`, which does reject on non-zero exit; the content problem is real) |
| F10 | Vision OCR default languages `['ja','en']`; the Swift sorter switches to right-to-left ordering whenever the first language is `ja` | `isRTLLanguage(languages)`; `extract-text.mjs` calls with defaults | For English books, lines sharing a row (two columns, tables) are ordered right-to-left |
| F11 | OCR resume skips page numbers already present even if the image changed | `processedPages` | A re-captured page keeps stale OCR |
| F12 | Low-confidence pages are re-read by an agent told to "fix obvious OCR-like artifacts"; the result is merged without any check against the image or Vision | `agents/ocr-reader.md` | Permits invented text |
| F13 | No searchable PDF anywhere; PDFs with a text layer are refused (`--force` rasterizes them) | `capture-pdf.mjs` | The permanent artifact this project needs does not exist upstream |
| F14 | Photo import orders by capture time or filename only; no page-number check, duplicates, blur or spread detection | `import-photos.mjs` | Mis-ordered photo sets produce subtly scrambled text |
| F15 | Kindle Cloud Reader capture launches Chromium with `--disable-blink-features=AutomationControlled` | `kindle-capture.mjs` | This hides automation from the website, i.e. bot-detection evasion. **Removed** in this fork |
| F16 | The pipeline ends in AI-written thematic Obsidian notes (content-writer agent) | `commands/capture.md` step 4 | A competing summarization system; not used (the operator's summary framework is the summarizer) |

## Does issue #2 affect Apple Books?

Yes. The Apple Books script is the same loop with the same failure modes F1–F9. Apple Books adds
two of its own: pagination of reflowable books depends on window size (a resize mid-run reflows the
book, so later screens no longer line up with earlier ones), and the toolbar/HUD appears when the
pointer moves. Neither is handled upstream.

## Changes made (where each finding is fixed)

| Finding | Fix | Code | Test |
|---|---|---|---|
| F1 | Adaptive settle: poll until 3 identical frames; late-render wait before any retry | `capture/engine.py` `settle`, `turn` | test_06 |
| F2 | Back-step adjacency proof for every screen; skipped screens recovered in order; duplicates never committed | `engine.backstep`, `step` | test_02, test_03, test_04 |
| F3 | End of book needs: next no-op after retries + previous still works + return to the same screen + reader position not contradicting; never deletes | `engine.end_probe` | test_10, 10b, 10c |
| F4 | Key events posted to the reader's pid only, after a last-moment frontmost check; one re-activation, else pause | `native` `key --pid`, `macos.press`, `engine.check_context` | test_07 |
| F5 | Atomic writes + sha256 + fsync'd append-only journal; orphans quarantined | `util.py`, `engine.commit`, `load_journal` | test_08b, test_12b |
| F6 | Resume from the journal; position found by matching captures (forward replay, back search) | `engine.locate` | test_08, test_09, 09b |
| F7 | Window chosen by expected title; title, size and display checked every step | `macos._target`, `engine.check_context` | test_window_resize |
| F8 | Default left-to-right; `--rtl` flag; start verified (previous = no-op) and rewound if needed | `macos.MacReaderDriver`, `engine._start` | test_starts_mid_book_rewinds |
| F9 | Every frame fully decoded and checked; black/blank windows → SKIPPED (not circumvented) | `engine.grab`, `_check_blocked` | test_12, test_protected_window_is_skipped |
| F10 | `en-US` default; reading order computed from geometry (columns detected) | `analysis.reading_order` | test_two_column_reading_order |
| F11 | OCR cache keyed by image sha256 | `ocr.ocr_images` | test_17 |
| F12 | Review queue with guardrails: agreement with Vision, length limit, `[illegible]` only | `review.py`, `examples/page-reviewer.md` | — (no agent call in tests) |
| F13 | Searchable PDF builder + independent verification; existing PDFs preserved | `pdfbuild.py`, `pdfverify.py`, `routes/pdf_source.py` | test_16, TestPDFRoute |
| F14 | Order from printed page numbers, cross-checked with EXIF time and filename; spreads, duplicates, blur | `routes/photos.py` | test_15, 15b, 15c |
| F15 | Cloud Reader capture removed | — | — |
| F16 | Theme/note generation removed; summary handoff to the existing framework instead (opt-in, in contrib) | `contrib/bookcap_contrib/handoff.py` | — |

Removed upstream files (in upstream's history at `ab057b8`, and in this repository's at `b4b3628`): `scripts/*.mjs`, `scripts/vision-ocr.swift`
(replaced by `native/BookcapNative.swift`), `commands/`, `agents/content-writer.md`, `skills/`,
`templates/`, `.claude-plugin/`, upstream community files. `agents/ocr-reader.md` became
`examples/page-reviewer.md` with stricter rules.
