# Task: check the corrected passages of the summary of *{title}* by {author} (round {round})

The summary was corrected after an independent review. You check **only the passages that changed**, against the complete book. Find problems; don't fix them.

## Folders (read and write nothing else)
- Input, read only: `{in_dir}`
- Output, write only here: `{out_dir}`

No web, connectors or subagents.

## Inputs
- `{source_name}`: the complete book.
- `{summary_name}`: the corrected summary.
- `changes.diff`: what changed, as a unified diff. `+` lines are new text.
- `corrections.json`: why each change was made.

## Check every changed passage
- **Accuracy:** it is accurate against the cited pages.
- **Citations:** it cites the right page.
- **No new errors:** none introduced, such as a hardened hedge, a wrong number, an altered quotation or a broken framework.
- **Rejected findings:** each rejection in `corrections.json` is justified by the book.

Write `{out_dir}/recheck.json`:

`{{"passages_checked": n, "problems": [{{"id": "R1", "severity": "significant|minor|citation|readability", "location": "…", "summary_text": "…", "book_says": "…", "pages": "…", "suggested_fix": "…"}}], "rejections_disputed": ["finding ids"], "overall": "…"}}`

Reply with one line: passages checked, problems by severity.
