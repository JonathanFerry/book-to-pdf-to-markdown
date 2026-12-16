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
- `findings.json`: the findings this round was asked to fix, as the reviewer wrote them.
- `chapters_to_verify.json`: chapters the reviewer marked thin or missing that still need confirming. Use these exact names in `chapters_verified`.
{form_note}
## Check every changed passage
Treat a corrector's `fixed`/ `rejected` claim as untrusted. Compare the changed text and the source for each finding. Only list a finding in `verified_fixes` if its substantive error was actually resolved by a document change and you confirmed that correction against the original book. A claimed fix with no meaningful diff is NOT verified. A disputed rejection is not verified. For a chapter previously marked thin or missing, list it in `chapters_verified` only after independently checking the restored chapter against the full source. Record unresolved findings in `problems`, using their original finding ID when possible.

- **Accuracy:** it is accurate against the cited pages.
- **Citations:** it cites the right page.
- **No new errors:** none introduced, such as a hardened hedge, a wrong number, an altered quotation or a broken framework.
- **Rejected findings:** each rejection in `corrections.json` is justified by the book.

Write `{out_dir}/recheck.json`:

`{{"passages_checked": n, "verified_fixes": ["V1"], "chapters_verified": ["Chapter 1: Example"], "problems": [{{"id": "R1", "severity": "significant|minor|citation|readability", "location": "…", "summary_text": "…", "book_says": "…", "pages": "…", "suggested_fix": "…"}}], "rejections_disputed": ["finding ids"], "overall": "…"}}`

Reply with one line: passages checked, problems by severity.
