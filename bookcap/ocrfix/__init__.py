"""Deterministic, recorded repairs of known Apple Vision failure modes.

Measured on a 208-page book captured live (CER 0.30 % against the book's own text layer),
the largest causes of error were not body text:

* **Garbled closing quotes.** Vision wrote characters from the Vietnamese block
  (U+1E00–U+1EFF, e.g. "ại", "ạẠạ") where the book has a closing quotation mark (it writes
  only straight quotes otherwise). Such letters do not occur in an English text, so the run
  is removed; a closing '"' is written only where a quotation is open (odd number of '"' on
  the page before it), otherwise nothing is written. An i/l glued to the run is treated as
  part of it only if the book never uses the longer word.
* **Page numbers (folios).** Old-style figures were read as letters ("12" → "i2", "10" → "IO")
  or not at all. A folio token is corrected only when the book's page sequence (neighbouring
  pages) predicts exactly that number; a missing folio is recovered by a magnified re-read of
  the margin, accepted only if it reads exactly the predicted number.

Nothing here invents text: every change is either removal of impossible characters,
punctuation where a quotation is provably open, or a number that two independent signals
agree on. Each change is recorded on the line (`repairs`) and the raw OCR stays in the cache.
"""

# The repairs live in submodules; every name stays importable from bookcap.ocrfix.
from .columns import (
    column_order,
    find_gutter,
    mark_read_across,
    split_column_lines,
)
from .facing import (
    Strip,
    blank_strip,
    facing_strip,
    facing_strips,
    keep_missed,
)
from .lines import (
    _CAP_FONTS,
    _CAPTION,
    _COMMON,
    _CONFUSIONS,
    _ITALIC_LOOKALIKE,
    _LOOKALIKE,
    _LOOKALIKE_SRC,
    _MARKER,
    _SW,
    _SYMBOLS,
    DIGIT_SUFFIX,
    DIGIT_TOKEN,
    J_AS_F,
    SOFT_EDGES,
    _attach_drop_cap,
    _bars,
    _body_lines,
    _dot_before_digits,
    _edits,
    _folio_token,
    _inner_ink,
    _is_check_mark,
    _middle_in,
    _paragraph_end,
    _Read,
    _read,
    _read_band,
    _read_symbol,
    _real_words,
    _same_line,
    _symbol_shape,
    _table_cells,
    _trim_left_fragment,
    _word_at,
    apply_corrections,
    attach_blanks,
    attach_line_starts,
    body_width,
    book_bigrams,
    book_labels,
    cap_by_shape,
    caption_regions,
    correct_confusions,
    cover_meta,
    drop_ghost_lines,
    drop_ornaments,
    drop_reread_duplicates,
    drop_rule_dots,
    edge_softness,
    facing_figure_out,
    figure_text_out,
    fix_line_edges,
    fix_lookalikes,
    ink_softness,
    margin_numbers,
    mark_labels,
    mark_running_heads,
    measure_baselines,
    read_arrow_formula,
    reader_text_lines,
    reader_typography,
    recover_folio,
    recover_missed_lines,
    recover_standalone,
    repair_folio,
    repair_glyphs,
    reread_clipped_starts,
    reread_marked_lines,
    reread_suspects,
    separate_figure_regions,
    separate_figure_text,
    split_merged_lines,
    trim_to_ink,
)
from .pronoun import fix_pronoun
from .quote_ink import (
    _QP_NOTE,
    _QP_TAIL,
    _comma_like,
    _ink_components,
    closing_double_after_single,
    outer_quote_from_ink,
    quote_tail_from_ink,
    restore_quote_punctuation,
)
from .quotes import (
    CONFUSABLE,
    GARBAGE,
    GLUED_I,
    WORD_AFTER,
    WORD_BEFORE,
    _fix_text,
    book_vocabulary,
    repair_quotes,
    strip_glued_i,
)
from .reader_text import (
    _RT_CLEAN,
    _RT_QSTYLE,
    _RT_QUOTES,
    _ink_columns,
    _rows_left_to_right,
    _rt_benign,
    _rt_core,
    _rt_glued_note,
    _rt_lev,
    _rt_other_number,
    _rt_punctuated,
    _rt_style,
    _rt_tokens,
    _trim_run,
    correct_from_reader_text,
    fill_gap_lines,
    fill_lost_runs,
    fit_word_boxes,
    reader_word,
    reconcile_lines,
    relay_words,
    split_spaced_words,
)
from .wordlist import (
    _DICT,
    dictionary,
    known_word,
)
