# Summary production (summary-framework 3.2)

`bookcap produce <book>` takes a book from its validated permanent file to one three-level summary that
is ready for your approval. The rules, layout and quality standards are those of the summary
framework (a folder outside Git, set as `summary_framework_dir` in `<workspace>/config.toml`; default
`<workspace>/summary-framework`). It is off unless `<workspace>/config.toml` sets `summary_handoff = true`;
then converted books end at `SUMMARY_PENDING` with a hand-off file, ready for `produce`. This page covers
how the pipeline runs them.

## Stages

| Stage | Kind | Reads | Writes (in `books/<id>/production/`) | Done when |
|---|---|---|---|---|
| `source` | script | `output/` source text, `structure.json`, validation | `source/Source Text - ….md` (read-only), `qc/source_check.json` | validation is PDF_READY, the structure is resolved, `check_fulltext` has 0 FAIL, and no blocking issue markers |
| `write` | agent | source text, policy, template, checker, `frontmatter.yaml` | `analysis.md`, `Summary - ….md`, `qc/draft_v0.md` (read-only) | the summary and analysis exist with book_summary front matter |
| `check` | script | summary, source text, permanent file, analysis | `qc/check.json` | always |
| `validate` | agent | source text, summary, analysis, check report | `qc/validation.json`, `.md` | valid JSON with issues and chapter verdicts |
| `correct-N` | agent | source text, findings, check report, checker; the working summary in its out folder | edited summary, `qc/corrections_roundN.json`, `qc/roundN.diff`, `Corrections log.md` | corrections.json lists a decision for each finding |
| `recheck-N` | agent | source text, summary, diff, corrections | `qc/recheck_N.json` | valid JSON |
| `decide` | script | everything above | front-matter status, `qc/check_final.json`, `REVIEW.md` | READY_FOR_APPROVAL, or NEEDS_REVIEW with reasons |

**Rounds.**
- `correct-1` is skipped when the validator found nothing and the check has no FAIL.
- `recheck-N` runs only when that round changed the summary.
- A second round runs when the recheck finds a significant, minor or citation problem. `MAX_ROUNDS` is 2.
- Findings still open after the last round are listed in REVIEW.md for your decision; a significant one blocks the book (NEEDS_REVIEW).

**Front matter.** The pipeline owns its keys (book id, hashes, format, policy, extraction status,
metadata) and re-applies them after every agent stage. The writer fills only `topics` and `genre`.

## Agents

Each agent stage is a task folder, `tasks/<stage>/`, with:
- `in/`: read-only copies of exactly the inputs allowed;
- `out/`: its only writable folder;
- `TASK.md`: the brief from `contrib/bookcap_contrib/briefs/`, filled in;
- `PROMPT.txt`: one line pointing to TASK.md.

| Runner | How | Use |
|---|---|---|
| `cli` | `claude -p PROMPT --output-format json --model <agent_model> --allowedTools Read(./**) Write(./out/**) Edit(./out/**) … --disallowedTools WebFetch WebSearch Task Agent --strict-mcp-config` in the task folder, with a timeout | unattended queues. It needs a logged-in CLI: run `claude` in a terminal, then `/login`, once |
| `session` | stops with `AWAITING_AGENT:<stage>`. The operating Claude session runs PROMPT.txt as one agent (Workflow or Agent tool), then reruns `bookcap produce` | when the CLI isn't logged in, or for supervised runs |

**Every run:**
- **Isolation.** cli runs are audited automatically from their transcripts. For session runs, pass `--transcript` with `--record-usage`. Flags are listed in `costs.jsonl`.
- **Costs.** `costs.jsonl` gets one line per agent run: turns, tokens, wall time, and the CLI's API-rate estimate. The estimate is not a bill on the subscription.
- **Resuming.** A rerun skips finished stages. It adopts an agent's outputs when the agent finished but the pipeline didn't record it. It relaunches a failed agent at most `max_agent_attempts` times; the writer brief tells a relaunched writer to continue from the files already in its out folder. After that the book is NEEDS_REVIEW with a RECOVERY.md.

## What stays on this Mac, and what an agent can see

- **Conversion is local.** `bookcap run` (to `PDF_READY`, or `SUMMARY_PENDING` with `summary_handoff = true`) uses Apple Vision,
  PDFKit and poppler on this Mac. It starts no model runner and makes no Drive call;
  `tests/test_local_conversion_boundary.py` converts a generated PDF with every agent and Drive entry
  point replaced by a failure. The summary handoff it writes is local metadata.
- **An agent sees its task folder.** Only `bookcap produce` starts agents. Each one gets `in/`: copies of
  the book's full source text, the framework documents, the checker and, for the later stages, the draft
  summary and its check results. With the `cli` runner, what an agent sends to the model is whatever it
  reads, so the book's text leaves this Mac for the model provider.
- **Permission rules, not a sandbox.** The `cli` runner limits the Claude CLI with its own permission rules:
  `--allowedTools` reads in the task folder and writes in `out/`; the only shell command it pre-approves is
  the exact checker command, which the code builds from the task's own paths (it is never read back from
  the brief, so a book title can't add one); no web tools, no sub-agents, no MCP servers. Glob, Grep, `ls`
  and `wc` get no rule of their own: the CLI ignores path limits on Glob/Grep rules and a bare rule would
  approve any path, so they run only where the CLI allows them without asking, the working directory
  (the task folder). Afterwards the transcript is audited. It flags:
  - any tool other than Read, Write, Edit, MultiEdit, NotebookEdit, Glob, Grep, LS, Bash and TodoWrite;
  - a file or search path that resolves outside the task folder, whether absolute, `~` or relative (taken
    from the task folder), including Glob patterns that start with `/`, `~` or `..`;
  - a write outside `out/` and `scratch/`;
  - a shell command that isn't the exact checker command or a plain `ls`, `wc` or `mkdir -p` (no shell
    syntax) whose paths all resolve inside the task folder (`mkdir -p` inside `out/` or `scratch/`).

  The audit reads paths from tool arguments; it can't see what a program the agent ran opened by
  itself. Those are the CLI's controls, not an operating-system boundary: the process runs as you, with
  your file and network access. For confinement enforced by the OS, run the CLI with its sandbox enabled
  (Claude Code's `sandbox` settings, and, on Claude Code 2.1.314 or later,
  `permissions.blockReadsOutsideWorkingDirectories`), or run supervised (the `session` runner) and watch it.
- **Audits.** Outputs are adopted only with evidence recorded for exactly those files: a clean transcript
  audit (the `cli` runner records one after every run; for a `session` run, `bookcap produce <book>
  --record-usage STAGE TOKENS SECONDS --transcript PATH`; the transcript must be the run of that task: it ran
  in the task folder or was given the task's PROMPT.txt, which carries a task id, it wrote the stage's
  required outputs, and it isn't already recorded for another stage) or your own decision, `bookcap produce <book>
  --adopt-unaudited STAGE --note "why"`. A flagged audit quarantines the outputs. A missing transcript, an
  audit with no tool calls, or outputs changed after their audit stop the book (NEEDS_REVIEW) with both
  options in RECOVERY.md. `tests/test_agent_adoption.py` covers each case with the fake CLI.
- **Drive needs three separate yeses.** `uploads_enabled = true` in config.toml, the book's approval
  (`bookcap approve`), and `--i-authorize-upload` on the run itself. A Drive file is recorded only after a
  downloaded copy of it is hashed and matches. Model access and Drive access are independent: one never
  implies the other.
- **What remains afterwards.** Each book's `tasks/<stage>/` folders (inputs, outputs, TASK.md), the
  transcripts' cost lines in `costs.jsonl`, REVIEW.md and the summary, all in the workspace, outside Git.

## Limits (`config.toml`)

```toml
agent_model = "claude-opus-5-5"   # the same capable model for writing, validation and correction
agent_effort = ""                 # CLI default
[limits]
max_agent_attempts = 2
max_agent_usd_per_book = 60       # API-rate estimate (cli runner); 0 = no cap
agent_timeout_write_s = 10800
agent_timeout_review_s = 7200
agent_timeout_recheck_s = 3600
min_free_disk_gb = 10
```

What these actually bound:

| Limit | Enforced by |
|---|---|
| `max_agent_attempts` | a stage is relaunched at most this many times, then NEEDS_REVIEW |
| `max_agent_usd_per_book` | checked before each `cli` agent run against the ledger's API-rate estimates |
| `agent_timeout_*_s` | wall-clock timeout on each `cli` agent process |
| `min_free_disk_gb` | batches start no capture below it (DEFERRED); a capture pauses below it |
| `max_screens_per_book`, `max_capture_minutes`, `max_book_cache_gb` | a capture pauses (never "complete") past any of them |
| `stage_timeout_s` | batch runs: no retry once a stage has run this long (checked between tries, not a hard stop) |
| `ai_token_budget_per_book` | `review export` reports whether its token estimate is within it (`within_budget`); it does not stop the export |
| `max_ai_concurrency` | advice printed with `review export`; you dispatch those agents |
| `tool_timeout_s`, `max_agent_usd_per_batch`, `ai_token_budget_per_batch` | **not enforced**; accepted so older configs still load, with a note |

External tools (OCR, pdftotext, qpdf, the native helper) each run with their own fixed timeout. Pillow
refuses images over 300 million pixels (`imaging.py`); there is no separate cap on PDF pages or file size,
so a very large import is bounded by disk (`min_free_disk_gb`) and those timeouts.

Weekly plan usage can't be read by the CLI. Check it between books (the app's usage card), and stop a
batch well before the weekly limit.

## Quality gates

- **Source gate:** see the `source` stage, and QUALITY_CONTROL.md part A.
- **Mechanical checks** (`contrib/bookcap_contrib/fwtools/check_summary.py`, S1-S17):
  - FAIL:
    - front-matter keys or hashes;
    - a missing level or chapter;
    - a citation to a page that doesn't exist;
    - a quotation not word for word in the book, or not on its cited page;
    - quoted share over 10%;
    - an unquoted 30-word run copied from the book;
    - process words;
    - a bloated Level 1 or 2.
  - WARN: anything else worth a look.
- **Decision rule (fail closed):** READY_FOR_APPROVAL needs a passed source gate, 0 FAIL, validation done, every significant finding corrected and independently verified in recheck, and every thin/missing chapter independently confirmed restored. Corrector claims alone (including "fixed" or "rejected") never satisfy the gate. Otherwise NEEDS_REVIEW for operator adjudication.
- **Compression review:** for a substantive book of at least 5,000 words, >20% summary/book-body compression automatically goes to NEEDS_REVIEW instead of silently accepting a length warning. Standard target: 8–15%. A dense outlier needs intentional editorial review, not a made-up word quota. Source-grounded fidelity always wins; never delete essential content merely to pass compression.
- **Documented exception:** `bookcap produce <book> --length-exception "why"` records your editorial reason (at least a sentence), writes it to the summary's front matter as `length_exception`, and re-runs `decide`. Redoing `write` or an earlier stage clears it.
- **Recheck inputs:** each recheck receives the round's `findings.json` and `chapters_to_verify.json` (chapters still marked thin or missing). Chapter names are matched ignoring case and punctuation.
- **Audited agents:** an agent whose transcript audit is unclean has its outputs moved to `out.rejected-<time>/` and the stage runs again; such outputs are never adopted.
- **Policy version:** summaries are written under `summary_policy: "3.2"`. The framework documents live outside Git (`summary_framework_dir`); keep their bands and gates in step with this code.

## Approval and upload

```bash
bin/bookcap approve <book> --note "…"          # sets validation_status: production; records both files' sha256
bin/bookcap upload prepare <book> --i-authorize-upload
# operating session: for each request, search the folder by name (skip a duplicate), then create_file
# with the given arguments (bytes by sha256 file reference, no conversion), then get_file_metadata
# Download each newly uploaded file BY ITS DRIVE ID to a separate local verification file.
# Fetch its actual metadata (id, parent, name, size, md5 if available) from Drive.
bin/bookcap upload record <book> --kind book --drive-id <id> --size <size> --remote-parent <books-folder-id> --remote-name "<book-name>" --downloaded-copy <downloaded-pdf> [--md5 <remote-md5>]
bin/bookcap upload record <book> --kind summary --drive-id <id> --size <size> --remote-parent <summaries-folder-id> --remote-name "<summary-name>" --downloaded-copy <downloaded-md> [--md5 <remote-md5>]
```

The operator MUST download both files back from their actual Drive IDs even if the connector returns an MD5. `record` independently hashes the downloaded bytes and checks the supplied destination ID/name, local SHA-256 and file size; a checksum or fake Drive ID alone can no longer mark a book COMPLETE. The operator must ensure the downloaded file and metadata are fetched from the *same* authenticated Drive ID—the local Python tool cannot authenticate this provenance itself. A future native Drive transport should verify IDs and parents in the same authenticated API session. The duplicate check is `search_files` with `title = '<name>' and parentId = '<folder id>'` (the connector does not accept `parents`).

**What upload refuses:**
- a book that isn't APPROVED;
- `uploads_enabled = false`;
- a run without `--i-authorize-upload`;
- a file changed since approval;
- missing folder ids;
- any name starting `Markdown:`.

`record` checks Drive's md5 and size against the local file and appends to `uploads.jsonl`. The book
becomes COMPLETE when both files verify. Only the two permanent files are ever planned, and nothing is
updated or overwritten. `upload-plan` (and `upload plan`) list under `notes` why something is not planned:
the book is not approved yet, it has no production summary, everything is already uploaded, a folder id is
missing, or uploads are off.

`produce` exits like `run`: **0** when the book reached the stage asked for (or stopped for an agent, with
`AWAITING_AGENT`), **3** when it is held (NEEDS_REVIEW, PAUSED, FAILED), **2** on an error.

## Batches

`bookcap batch` queues the source stages. For production, run `bookcap produce` per book. Books are
independent, so several can run side by side, and each ends in READY_FOR_APPROVAL, NEEDS_REVIEW or
PAUSED. `bookcap status` (and `status.md`) lists what waits for you.
