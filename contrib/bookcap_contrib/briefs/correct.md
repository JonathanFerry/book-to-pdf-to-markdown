# Task: targeted corrections to the summary of *{title}* by {author} (round {round})

An independent reviewer checked this summary against the complete book. You verify each finding against the book and make **targeted** corrections. You never regenerate the summary or rewrite a section wholesale: change only the passage at fault.

## Folders (read and write nothing else)
- Input, read only: `{in_dir}`
- Output, write only here: `{out_dir}`

`{out_dir}/{summary_name}` is the working summary, a copy for you to edit in place. No web, connectors or subagents. Run no command except the checker command below.

## Inputs
- `{source_name}`: the complete book.
- `findings.json`: the findings to resolve, from the validator or the recheck.
- `check.json`: the latest mechanical report.
- `SUMMARY_POLICY.md` and `SUMMARY_TEMPLATE.md`.
- `check_summary.py`.
{form_note}
## Steps
1. **Verify every finding against the book before changing anything.**
   - Read the cited pages and their context.
   - If the book doesn't support the finding, reject it and say why: reviewers make mistakes.
   - If the fix would make the summary worse, or the finding is a matter of taste, you may accept it as is, with a reason.
2. **Fix** every verified finding in `{out_dir}/{summary_name}`:
   - errors, unsupported claims, misattributions and citation problems first;
   - then omissions and thin coverage, L before S;
   - then readability problems.
   - Make room by compressing M-tier material and repetition, never by removing L or S content.
   - Keep the template structure, the citation style, and the rule that the body never mentions how it was made.
3. **Fix** every FAIL in `check.json`. Fix a WARN where it points to a real problem.
4. **Re-run the checker** and fix any new FAIL:

   `python3 -I {in_dir}/check_summary.py "{out_dir}/{summary_name}" "{in_dir}/{source_name}" --json "{out_dir}/check.json"`
5. **Record** every decision in `{out_dir}/corrections.json`:

   `{{"round": {round}, "decisions": [{{"finding": "V3", "decision": "fixed|rejected|accepted", "reason": "…", "correction": "what changed (before → after, short)", "book_evidence": "short exact quote, p. n"}}]}}`

   Also write a readable `{out_dir}/Corrections log.md`.

Reply with one line: findings fixed, rejected and accepted; FAIL/WARN after the last check.
