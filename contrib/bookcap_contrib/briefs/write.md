# Task: write the comprehensive three-level summary of *{title}* by {author}

You write the permanent reference summary of this book from its **complete text**. It will be someone's lasting copy of the book: years later, without rereading it, they must be able to recover what the author claims, why, on what evidence, with what caveats, and how to apply the methods.

## Folders (read and write nothing else)
- Input, read only: `{in_dir}`
- Output, write only here: `{out_dir}`

Open nothing else on this computer: no other folders, no web, no connectors, no subagents. Run no command except the checker command below. If your memory of the book differs from the text, the text wins; add no outside knowledge.

## Inputs
- `{source_name}`: the complete book. `⟦PDF n · p. m⟧` starts page n of the permanent file, printed page m: cite the printed page, `(p. m)`, or `(PDF n)` when a page has no printed number. `## ` headings are the book's divisions; `{{Figure: …}}` describes a picture; `⟦issue: …⟧` marks text the extraction could not read with confidence.
- `SUMMARY_POLICY.md`: the rules. They win every conflict.
- `SUMMARY_TEMPLATE.md`: the layout (parts B and C).
- `frontmatter.yaml`: the summary's front matter. Copy it exactly; fill in only `topics` and `genre`.
- `check_summary.py`: the mechanical checker.
{form_note}
## Compression and rereadability
The summary is a **rereadable synthesis of the book's most valuable knowledge**, not an abbreviated reproduction of it. Calibration for this book: **{band}**. These bands guide editorial judgement; they are not quotas, and they never justify losing essential content.
- **Must stay:** central concepts and arguments; causal mechanisms; important qualifications; each study or example that demonstrates something not shown elsewhere (its design, key number, conclusion and limits, without the surrounding narrative); every meaningful step of each usable framework, stated concisely; the author's conclusions.
- **Protect first, whatever the length:**
  - complete frameworks, including conditional steps ("if…, then…"), warning signs and fallbacks;
  - the book's own names for methods, concepts and sections, in bold and in the index (as aliases if you use another label);
  - the argument links that hold the book together;
  - a page citation on each item of a long list.
- **Compress hard:** several interchangeable illustrations of one point (keep the best one, mention the others in a clause); secondary anecdotes; decorative and biographical detail; repeated explanation; chronological retelling of cases.
- **One citation can cover a compact block** or a supported paragraph; don't cite every sentence when one citation covers the group.
- **Don't inflate** Level 1 or 2 to reach their suggested lengths: a straightforward book gets a shorter overview. Levels 1 and 2 must stand alone for a person rereading the book; Level 3 is the reference they, or an LLM, consult selectively.
- **A framework-dense practical book** (many complete methods and step lists) may need about 15-18%: then give the reason in `writer_report.json` under `length_reason`.
- **If your first draft is well over the band,** tighten structure and examples before the mechanical check. If the book genuinely needs more (a dense technical reference), say why, with examples, in `writer_report.json` under `length_reason`.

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
