# Integration plan: summary framework and Google Drive

Status: **applied in summary-framework 3.0 (2026-11-23)**, on Jonathan's instruction: P1-P7 below
are in effect (the permanent book file is the PDF/EPUB; the Markdown text is derived and local), the
summary is produced by `bookcap produce` (docs/PRODUCTION.md), and uploads go through the Google Drive
connector after approval (transport option 1). No upload has been made. This file is kept as the
record of the proposal.

## 1. Where the two projects meet

```
authorized source ─► personal-book-capture ─► validated searchable PDF (permanent) ─┐
                                      └─► derived full-text draft + evidence ───────┤
                                                                                    ▼
                                         summary-framework 2.0, WORKFLOW steps 2–12
                                         (inventory, summary, checks, validation, approval)
                                                                                    ▼
                              Drive: Read Books ← PDF          Book Summaries ← summary
```

`bookcap summary prepare <book>` writes `output/summary-handoff.json` and `SUMMARY_HANDOFF.md`:
the permanent PDF (path, sha256), the derived draft, the validation evidence, the review queue and
the rules (complete source text only; never highlight notes; no upload without approval). The
framework session starts at WORKFLOW step 2 with that draft. `bookcap summary record <book>
--summary <file>` marks the book COMPLETE once the framework's summary is approved. Capture is never
repeated to redo a summary.

The framework (inspected read-only: 7 documents and 3 tools, version 2.0 of 2026-11-22) is complete
for its purpose. This project adds no summarization of its own (upstream's theme writer was removed).

## 2. The conflict to resolve

Framework 2.0 makes a full-text **Markdown** file the permanent source of truth in Read Books
(WORKFLOW steps 1–3 and 11, SUMMARY_TEMPLATE part A, QUALITY_CONTROL part A). Jonathan's new
decision makes the **searchable PDF (or a DRM-free EPUB)** the permanent artifact, with the summary
as the only other permanent file.

### Proposed framework changes (for approval; not applied)

| # | File | Change |
|---|---|---|
| P1 | WORKFLOW.md step 1, 11 | Permanent artifacts: the source PDF/EPUB (→ Read Books) and the summary (→ Book Summaries). The full-text Markdown becomes a **local derived file** in `library/<Title>/derived/`, regenerated from the PDF, not uploaded by default. |
| P2 | WORKFLOW.md step 2 | For captured/photographed books, step 2 starts from personal-book-capture's derived draft; for publisher PDFs, from the PDF text layer as today. Either way the Markdown is extracted *from the permanent PDF*, so every `⟦PDF n⟧` marker is a page of the file in Read Books. |
| P3 | SUMMARY_TEMPLATE.md A1 | Add `source_artifact: pdf \| epub`, `source_artifact_sha256`, and `derived: true`; `source_type` keeps its values (`capture` / `ocr` for captured and photographed books). |
| P4 | SUMMARY_TEMPLATE.md A2 item 4 | `⟦PDF n · p. m⟧` where n is the page index of the permanent PDF and m its page label: a citation opens the PDF at the cited page. |
| P5 | QUALITY_CONTROL.md A2 | Capture variant: accept bookcap's `validation.json` evidence (navigation proof or complete printed-page sequence, three-extractor agreement, rendered-page comparison) in place of "a second capture pass", plus the visual spot checks on every page in the review queue. |
| P6 | SUMMARY_TEMPLATE.md B1 / check_summary.py | Keep `full_text_sha256` (it pins the derived text the citations were checked against) and add `source_pdf_sha256`. |
| P7 | DESIGN_DECISIONS.md | Record the decision and its reason (one permanent book file that keeps layout, figures and page appearance; Markdown kept as a regenerable working file). |

Open question for Jonathan: whether a derived Markdown should still go to Drive for books whose
summaries are validated against it (useful for search across books in Drive; costs a third file).

### Markup and highlights

A PDF carrying Apple Pencil markup keeps it only as annotations. Route A writes the permanent copy
**without** markup annotations (content streams verified unchanged); the original is never
modified. In the pilot (book A), 72 markup annotations on 71 pages were removed. Highlight notes
(`Markdown: …`) are never inputs to this project or to the summary.

## 3. Google Drive

Destinations (folder ids in `~/Documents/context/book-notes/book-capture/workspace/config.toml`, never in Git):

* searchable book → `My Drive/Writings/Book Summaries/Read Books`, named `<Title> by <Author>.pdf`;
* approved summary → `My Drive/Writings/Book Summaries`.

`bookcap/upload.py` already implements, without any network code: the plan (`bookcap upload-plan`),
a resumable ledger per book (`uploads.jsonl`: planned → uploading → verified | failed), de-duplication
(search the folder for `appProperties.bookcap_sha256` or a matching md5 before creating), never
overwriting (always create; highlight-note names are refused), verification (Drive `md5Checksum`
and size must equal the local file), and the source id recorded in `appProperties`.

Transport, to choose when uploads are authorized:

1. **Claude session with the Google Drive connector** (no new credentials): create the file, read
   back its metadata, record the ledger entry. Simple; check the connector's file-size limit against
   the largest PDFs (the capture pilot's PDF is ~28 MB).
2. **A personal OAuth client** using the Drive API's resumable upload (survives network failures
   by design). Needs a one-time authorization by Jonathan for his personal account, stored outside
   Git (macOS Keychain). The existing `playlist-to-drive` tool's upload code is a model, but its
   credentials belong to a work account and must not be reused here.

Either transport plugs into `upload.Transport` (`find`, `create`, `metadata`). Uploads stay disabled
(`uploads_enabled = false`, plus `--i-authorize-upload` per run) until Jonathan decides.
