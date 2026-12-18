# contrib: optional library workflow

Tools that sit after the converter. They read what `bookcap` produced (the searchable PDF and its
page-marked text) and build a personal reading library from it. The converter works without them;
`bookcap/` loads one of them (`bookcap_contrib/handoff.py`) only when config.toml turns on
`summary_handoff`.

| Folder | What it does |
|---|---|
| `library/` | Builds one page-marked Markdown file per finished book, with your highlights on their pages, plus a master file and an index. Searches pages, prints pages and checks quotes. |
| `highlights/` | Reads your highlights and notes from an Apple Books backup into one Markdown note per book, and checks every highlight against the Books database. |
| `bookcap_contrib/` | The owner's optional LLM summary workflow: the hand-off written after conversion (`handoff.py`, `summary prepare|record`) and the summary stage (`produce`, `approve`), both needing `summary_handoff = true`; the library index (`index`) and Drive upload planning (`upload-plan`, `upload`). |
| `tools/` | `pilot.py`: runs the pipeline on a book you own and measures it against a trusted transcription. `benchmark.py`: the public OCR accuracy benchmark ([docs/BENCHMARK.md](../docs/BENCHMARK.md)). |
| `bin/` | `bookcap-contrib`, the entry point for the `bookcap_contrib` commands. |

## Running it

```bash
bin/bookcap produce <book>          # bin/bookcap forwards summary, produce, approve, upload, upload-plan and index here
contrib/bin/bookcap-contrib --help  # the same commands, called directly
python3 contrib/library/build_library.py
python3 -I contrib/highlights/refresh_highlights.py <backup dir> --install none
```

The highlight scripts need `openpyxl` (`pip install -r requirements-optional.txt`).

## Configuration

Everything personal stays in the workspace (`$BOOKCAP_HOME`, else the `workspace` folder next to the
repository), outside Git:

- `config.toml`: `summary_handoff = true` (the summary workflow; off by default), `summary_framework_dir`,
  `uploads_enabled` and the `[drive]` folder ids and paths. Turning `summary_handoff` on or off later
  applies to a finished book on its next `bin/bookcap run <book>` (Markdown header fields and hand-off files
  written or removed); `batch run` leaves finished books alone.
- `library.toml`: the library's paths, Drive mount, names and per-book lists. `cache` sets where the
  library build and the search index are written (throwaway; default `<workspace>/library-cache`).
- `library-text.toml` (optional): the wording of the generated library files. Without it, the
  scripts use [library/library-text.example.toml](library/library-text.example.toml).

## Slimmed books

`library/slim.py --apply` writes `drive_pdf.json` into a finished book's folder, naming its PDF on Drive, and
moves the book's working files (source copy, page images, OCR, local PDF) to the Mac Trash. The library
build still reads it. bookcap leaves a slimmed book as it is: `bin/bookcap run`, `resume` and `batch run`
print that it was slimmed and change nothing, and the commands that would rebuild part of it (`redo`,
`redo-page`, `rebuild-pages`, `recapture`, `accept`, `strip-lines`, `meta`, `structure set|accept`,
`produce`, `summary prepare`, `regress`) refuse; `summary record` still records a summary (SUMMARY_PENDING →
COMPLETE), changing only the manifest. To work on it again, put its files back from the Trash (Finder: Put Back) and delete its
`drive_pdf.json`, or move its folder out of the books folder and add the source again.

See [docs/LIBRARY.md](../docs/LIBRARY.md) and [docs/PRODUCTION.md](../docs/PRODUCTION.md).
