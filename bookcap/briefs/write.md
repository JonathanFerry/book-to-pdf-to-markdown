# Task: write the comprehensive three-level summary of *{title}* by {author}

You write the permanent reference summary of this book from its **complete text**. It will be someone's lasting copy of the book: years later, without rereading it, they must be able to recover what the author claims, why, on what evidence, with what caveats, and how to apply the methods.

## Folders (read and write nothing else)
- Input, read only: `{in_dir}`
- Output, write only here: `{out_dir}`

Open nothing else on this computer: no other folders, no web, no connectors, no subagents. Run scripts with `python3 -I`. If your memory of the book differs from the text, the text wins; add no outside knowledge.

## Inputs
- `{source_name}`: the complete book. `⟦PDF n · p. m⟧` starts page n of the permanent file, printed page m: cite the printed page, `(p. m)`, or `(PDF n)` when a page has no printed number. `## ` headings are the book's divisions; `{{Figure: …}}` describes a picture; `⟦issue: …⟧` marks text the extraction could not read with confidence.
- `SUMMARY_POLICY.md`: the rules. They win every conflict.
- `SUMMARY_TEMPLATE.md`: the layout (parts B and C).
- `frontmatter.yaml`: the summary's front matter. Copy it exactly; fill in only `topics` and `genre`.
- `check_summary.py`: the mechanical checker.

## Compression and rereadability (production calibration)
The objective is a **rereadable synthesis**, not a miniature rewrite of the source. For an ordinary nonfiction book, aim initially for **8–15% of its substantive words in all three levels combined**, and usually no more than 20%. These are editorial calibration bands, NOT permission to lose essential content; dense reference works can be exceptions with documented reasons. The Level 3 reference should give the idea, its underlying argument or mechanism, the strongest diagnostic evidence, meaningful qualifications, and usable steps of each framework **in compact prose**. Summarize secondary anecdotes in clauses, combine examples proving the same point, omit decorative detail, and do not retell every case chronologically. Keep complete framework steps but shorten their explanations. A content-inventory entry need not consume a separate paragraph. Cite source material at the end of coherent statements or blocks; don't add a citation after every sentence when a single citation covers a group. Avoid extending the text just to satisfy a fixed template heading. Do not expand to hit a length minimum. If you're substantially over the calibration band after a first draft, tighten the structure before the mechanical checker and explain any unavoidable exception in writer_report.json.

The repository's source-agnostic writer brief must agree with SUMMARY_POLICY.md. If the external framework still permits 8–25% without compression review, request synchronization before processing a large batch; do not silently discard load-bearing content.

## Work efficiently, without losing quality
- Read the book in a few large consecutive reads (for example, 800-1,200 lines at a time), front to back. Don't make many small exploratory reads.
- Write each file in one or a few writes.
- After drafting, check specific pages; don't re-read the whole book.
- If `{out_dir}` already holds `analysis.md` or `parts/` from an interrupted attempt, read them, check them against the book, and continue from them instead of starting over.

## Steps
1. **Read the whole book**, including the front and back matter that carry content.
2. **Chapter analysis.** Write `{out_dir}/analysis.md` (template part C), chapter by chapter: each chapter's central claim, then every item tiered L, S or M, with its pages. Include content-bearing figures and tables.
3. **Level 3.** Write it chapter by chapter into `{out_dir}/parts/`, in book order:
   - every L item in full, and every S item at least compressed;
   - frameworks complete, in blocks;
   - figures described in words;
   - a citation on every substantive statement.

   Then write the **Closing argument** from a fresh reading of the final chapter and every conclusion, epilogue or afterword passage.
4. **Level 2** (about 1,500-2,500 words). Write it under the six sub-headings, from the analysis and Level 3: one coherent explanation of how the book's thinking fits together, with page citations. Don't walk through the chapters one by one.
5. **Level 1** (about 300-600 words): thesis, key ideas, conclusions, takeaways.
   - The levels add depth; they don't repeat. No sentence of Level 1 reappears in Level 2 or 3, and Level 2 doesn't copy Level 3's sentences.
6. **Index of Concepts and Methods.**
7. **Join** everything into `{out_dir}/{summary_name}`, starting with the front matter from `frontmatter.yaml`:
   - `topics`: 3-10 lowercase noun phrases;
   - `genre`: one phrase.
8. **Check.** Run:

   `python3 -I {in_dir}/check_summary.py "{out_dir}/{summary_name}" "{in_dir}/{source_name}" --analysis "{out_dir}/analysis.md" --json "{out_dir}/check.json"`

   - Fix every FAIL.
   - Review every WARN and fix the real ones: uncited statements, a number not on its cited page, copied runs, repetition between levels, length.
   - Check each quotation and number you wrote against its page.
9. **Report.** Write `{out_dir}/writer_report.json`:

   `{{"words_by_level": {{…}}, "check_fails": n, "check_warns": n, "unresolved": ["…"]}}`

Reply with three lines:
1. words by level, and the total as a % of the book's words;
2. citations and the quoted share;
3. the check's FAIL and WARN counts.
