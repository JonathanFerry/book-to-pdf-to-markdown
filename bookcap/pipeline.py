"""Per-book pipeline: acquire → OCR → analyze → PDF → validate → text → summary handoff.

Every stage is idempotent and checkpointed in the manifest; rerunning a book
skips finished stages after checking their artifacts still hash correctly.
Stages can be re-run on their own (`bookcap redo <book> --stage ocr`), which
resets that stage and the ones after it, never the capture.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import analysis, imaging, native, ocr as ocr_mod, ocrfix, pdfbuild, pdfverify, strip as strip_mod
from .config import Config
from .manifest import NEEDS_HUMAN, Book, refuse_if_slimmed, slimmed_notice
from .routes import epub_source, pdf_source, photos as photos_route
from .util import (
    BookcapError,
    LockBusy,
    NeedsIntervention,
    Skip,
    TransientError,
    atomic_copy,
    atomic_write_json,
    dir_size,
    file_lock,
    now_iso,
    read_json,
    read_jsonl,
    safe_filename,
    sha256_file,
    word_chars,
)

logger = logging.getLogger(__name__)


def _garbled(line: str) -> bool:
    """Mostly words the macOS spell checker doesn't know (an OCR misreading), lower-case words only."""
    ws = [w for w in re.findall(r"\b[a-z][a-z']+\b", line) if len(w) >= 3]
    if len(ws) < 4:
        return False
    try:
        import subprocess

        res = subprocess.run(
            [str(native.ensure_built()), "spell"], input="\n".join(ws), capture_output=True, text=True, timeout=60
        )
        unknown = set(json.loads(res.stdout.strip().split("\n")[-1]).get("unknown", []))
    except Exception:
        logger.debug("spell check unavailable", exc_info=True)
        return False
    return sum(1 for w in ws if w in unknown) >= 0.5 * len(ws)


RESCAN_DPI = 200  # a rescanned PDF page: about the size of a Books capture
# why a book that needs the screen is not run while another process captures (the workspace's GUI lock)
GUI_BUSY = "another bookcap process is capturing a book on screen (one capture at a time)"
HANDOFF_OFF_UNTIL = (
    "note: --until SUMMARY_PENDING needs the summary hand-off, which is off (summary_handoff in config.toml): "
    "books stop at PDF_READY"
)
# the conversion stages that run on the OCR text; with all of them done, a book's conversion is finished
POST_OCR_STAGES = ("analyze", "pdf", "validate", "structure", "text")
# the summary hand-off's files in output/, as the book's artifacts: summary-handoff.json and SUMMARY_HANDOFF.md
HANDOFF_KEYS = ("summary_handoff", "summary_handoff_note")
# files beside the Markdown that versions before 1.3.4 wrote under these names without recording them
COMPANIONS = {
    "uncertain": "uncertain.json",
    "summary_handoff": "summary-handoff.json",
    "summary_handoff_note": "SUMMARY_HANDOFF.md",
}


def rescan_page_order(n: int, swaps) -> list[int]:
    """Source page for each output position of a rescanned PDF, after swapping pairs bound out of order."""
    order = list(range(1, n + 1))
    for a, b in swaps or []:
        if not (1 <= a <= n and 1 <= b <= n) or a == b:
            raise BookcapError(f"page swap {a},{b} is outside the book's {n} pages")
        order[a - 1], order[b - 1] = order[b - 1], order[a - 1]
    return order


class Pipeline:
    def __init__(
        self,
        cfg: Config,
        book: Book,
        log: Callable[[str], None] | None = None,
        driver_factory: Callable[[Book], object] | None = None,
    ):
        self.cfg = cfg
        self.book = book
        self.log = log or print
        self.driver_factory = driver_factory

    # ------------------------------------------------------------------ helpers
    @property
    def src(self) -> dict:
        return self.book.m["source"]

    @property
    def route(self) -> str:
        return self.src["type"]

    def rel(self, p: Path) -> str:
        return os.path.relpath(p, self.book.root)

    def absp(self, rel: str) -> Path:
        return (self.book.root / rel).resolve()

    def pages_index(self) -> dict:
        idx = read_json(self.book.root / "pages.json")
        if idx is None:
            raise BookcapError("pages.json missing: acquisition has not completed")
        return idx

    def ocr_for(self, entry: dict) -> dict | None:
        if not entry.get("ocr"):
            return None
        return read_json(self.absp(entry["ocr"]))

    def title_author(self) -> tuple[str, str]:
        return self.src.get("title") or self.book.book_id, self.src.get("author") or ""

    def artifact_name(self, ext: str) -> str:
        t, a = self.title_author()
        name = f"{t} by {a}" if a else t
        return safe_filename(name.replace(": ", " - ").replace(":", " -")) + ext

    def _disk_guard(self) -> None:
        if self.cfg.disk_low():
            raise NeedsIntervention(
                "free disk space is below limits.min_free_disk_gb",
                "Free some disk space (or lower the limit in config.toml), then resume.",
                code="disk",
            )

    # ------------------------------------------------------------------ run
    def run(self, until: str | None = None) -> str:
        """Take the book as far as `until` (default: config's end state, PDF_READY unless the summary hand-off
        is on). SUMMARY_PENDING is reached only with the hand-off on; without it the book stops at PDF_READY."""
        until = until or self.cfg.end_state
        b = self.book
        with b.locked():
            if b.slimmed:
                # its working files are in the Trash: checking its artifacts would reset stages that can't run
                self.log(slimmed_notice(b))
                return b.state
            if b.state in NEEDS_HUMAN or b.state in ("SKIPPED", "COMPLETE"):
                return b.state
            try:
                self._disk_guard()
                self._verify_done_artifacts()
                self._follow_handoff_setting()
                self._check_ocr_settings()
                order = [
                    ("acquire", "CAPTURING", self.stage_acquire),
                    ("ocr", "OCR", self.stage_ocr),
                    ("analyze", "OCR", self.stage_analyze),
                    ("pdf", "VALIDATING", self.stage_pdf),
                    ("validate", "VALIDATING", self.stage_validate),
                    ("structure", "VALIDATING", self.stage_structure),
                    ("text", "VALIDATING", self.stage_text),
                ]
                for name, state, fn in order:
                    if b.stage_done(name):
                        continue
                    b.advance_to(state, f"stage {name}")
                    with b.running_stage(name) as st:
                        fn(st)
                    if b.state == "NEEDS_REVIEW":
                        self._drop_stale_text()
                        return b.state
                    if until == "CAPTURED_ONLY" and name == "acquire":
                        return b.state
                if b.state == "VALIDATING":
                    v = b.m.get("validation") or {}
                    if v.get("status") not in (None, "PDF_READY") and not v.get("accepted_by_operator"):
                        # a later stage redone on a book validation stopped: the stop still stands
                        b.transition("NEEDS_REVIEW", "; ".join(v.get("blocking", [])[:5]) or "validation needs review")
                        self._drop_stale_text()
                        return b.state
                    b.advance_to("PDF_READY", "validation passed")
                if self.cfg.summary_handoff and until in ("SUMMARY_PENDING", "COMPLETE") and b.state == "PDF_READY":
                    with b.running_stage("summary") as st:
                        self.stage_summary_prepare(st)
                    b.advance_to("SUMMARY_PENDING", "summary handoff prepared")
                b.m["resources"]["disk_bytes"] = dir_size(b.root)
                b.save()
                return b.state
            except NeedsIntervention as e:
                b.pause(e.reason, e.instructions, e.code)
                self.log(f"PAUSED: {e.reason}")
                return b.state
            except Skip as e:
                b.record_failure(self._current_stage(), str(e))
                b.transition("SKIPPED", str(e))
                self.log(f"SKIPPED: {e}")
                return b.state
            except (TransientError, LockBusy):
                raise  # (LockBusy: the screen is in use by another process's capture; the caller says BUSY)
            except Exception as e:  # permanent failure of this book; the batch continues
                b.fail(self._current_stage(), f"{type(e).__name__}: {e}")
                self.log(f"FAILED: {type(e).__name__}: {e}")
                import traceback

                b.event("traceback", text=traceback.format_exc()[-4000:])  # (where it failed, for the fix)
                return b.state

    def _check_ocr_settings(self) -> None:
        """A book read with other OCR languages than config.toml now names is not silently mixed: ask.
        A book whose conversion is finished (every stage after OCR done) has nothing left to mix and is
        left alone: `ocr_languages` is workspace-wide, and changing it must not pause the finished books."""
        st = self.book.m["stages"].get("ocr") or {}
        rec = st.get("languages")
        if all(self.book.stage_done(s) for s in POST_OCR_STAGES):
            return
        for lang in ocr_mod.unsupported_languages(self.cfg.ocr_languages):
            self.log(
                f"warning: ocr_languages names {lang}, which Apple Vision on this Mac doesn't read: scanned pages "
                f"in its script can't be read (a text layer in it is kept without an OCR check)"
            )
        if (
            self.book.stage_done("ocr")
            and rec is not None
            and ocr_mod.language_list(rec) != ocr_mod.language_list(self.cfg.ocr_languages)
        ):
            raise NeedsIntervention(
                f"this book was read with OCR languages {rec}, but config.toml now says {self.cfg.ocr_languages}",
                f"Run `bin/bookcap redo {self.book.book_id} --stage ocr` to read it again with the new languages, "
                f"or set ocr_languages back in config.toml.",
                code="ocr_settings",
            )

    def _follow_handoff_setting(self) -> None:
        """A converted book whose Markdown was written with the summary hand-off on while it is off now, or the
        other way round, gets its Markdown written again (only the header's hand-off fields and the date
        differ), and with the hand-off off its hand-off files are removed: SUMMARY_PENDING goes back to
        PDF_READY. Books past the summary stage (READY_FOR_APPROVAL, APPROVED, COMPLETE) are left as they are."""
        b = self.book
        if b.state not in ("PDF_READY", "SUMMARY_PENDING") or not b.stage_done("text"):
            return
        had = (b.m["stages"].get("text") or {}).get("handoff_fields")
        if had is None:  # written before the setting was recorded: read the header
            art = (b.m.get("artifacts") or {}).get("full_text_draft") or {}
            try:
                head = Path(art.get("path", "")).read_text(encoding="utf-8")[:6000].split("\n---", 1)[0]
            except OSError:
                return
            had = '\nframework: "summary-framework' in head
        arts = b.m.get("artifacts") or {}
        stale = [k for k in HANDOFF_KEYS if k in arts]
        if had == self.cfg.summary_handoff and (self.cfg.summary_handoff or not stale):
            return
        on = self.cfg.summary_handoff
        self.log(
            f"the summary hand-off is {'on' if on else 'off'} now (summary_handoff in config.toml): writing the "
            f"Markdown again {'with' if on else 'without'} its hand-off header fields"
            + ("" if on else "; the hand-off files are removed")
        )
        if not on:
            for k in stale:
                self._remove_own(k)
        b.reset_stage("text")
        b.transition("VALIDATING", f"summary hand-off turned {'on' if on else 'off'}", force=True)

    def _remove_own(self, key: str) -> str | None:
        """Forget the book's `key` artifact and remove its file from output/ if it is still as this tool wrote it
        (its digest is the one recorded, and it is no symlink): its name, or None when the file is gone, changed
        or not the tool's (then it is left as it is)."""
        art = (self.book.m.get("artifacts") or {}).pop(key, None)
        if art is None:
            return None
        f = Path(art["path"])
        if f.is_symlink() or not f.is_file() or sha256_file(f) != art["sha256"]:
            return None
        f.unlink()
        return f.name

    def _drop_stale_text(self) -> None:
        """A book stopped for review before its text stage ran again keeps no Markdown of an earlier run: the
        Markdown, its uncertain.json and the summary hand-off files are removed from output/ if they are still as
        this tool wrote them, as a turned-off hand-off's files are (`_follow_handoff_setting`); a changed one is
        left. They describe a PDF and a text the book no longer has; the text stage writes them again once the
        review is done."""
        b = self.book
        if b.stage_done("text"):
            return
        if "full_text_draft" not in (b.m.get("artifacts") or {}):
            return
        removed = [n for n in (self._remove_own(k) for k in ("full_text_draft", "uncertain", *HANDOFF_KEYS)) if n]
        b.event("stale_text_removed", files=removed)
        b.save()
        if removed:
            self.log(f"removed the earlier run's text from output/ (the book stopped for review): {', '.join(removed)}")

    def _current_stage(self) -> str:
        for name, st in self.book.m["stages"].items():
            if st.get("status") in ("running", "failed"):
                return name
        return "unknown"

    def _resolve_pending(self) -> None:
        """A run stopped between moving a file into output/ and recording it (`_commit`): the file that is there
        with the digest the record was to have is the book's; a pending record whose file isn't there is
        dropped (the move never happened)."""
        b = self.book
        pending = b.m.pop("artifacts_pending", None) or {}
        for key, rec in pending.items():
            f = Path(rec["path"])
            if not f.is_symlink() and f.is_file() and sha256_file(f) == rec["sha256"]:
                b.set_artifact(key, f, rec["sha256"], **rec.get("extra", {}))
                b.event("artifact_recovered", artifact=key, path=str(f))
        if pending:
            b.save()

    def _adopt_companions(self) -> None:
        """Once per book: a book whose Markdown an earlier version recorded gets a record of that version's
        uncertain.json and hand-off files (still under their names, no symlink), which it wrote but didn't
        record, so they are replaced in place like the Markdown rather than kept beside a new "(r2)"."""
        b = self.book
        if b.m.get("companions_recorded"):
            return
        arts = b.m.setdefault("artifacts", {})
        if "full_text_draft" in arts:
            for key, name in COMPANIONS.items():
                f = b.output_dir / name
                if key not in arts and f.is_file() and not f.is_symlink():
                    b.set_artifact(key, f, sha256_file(f), derived=True)
        b.m["companions_recorded"] = True
        b.save()

    def settle_outputs(self) -> None:
        """Before anything is placed in output/ (the book's lock held): a placement a stopped run left half done
        is settled (`_resolve_pending`), and an earlier version's unrecorded companion files are recorded
        (`_adopt_companions`)."""
        self._resolve_pending()
        self._adopt_companions()

    def _verify_done_artifacts(self) -> None:
        """A finished stage whose outputs were deleted or altered is reset (idempotent rerun), once the records
        are settled (`settle_outputs`)."""
        self.settle_outputs()
        for key, art in list(self.book.m.get("artifacts", {}).items()):
            p = Path(art["path"])
            if not p.exists() or sha256_file(p) != art["sha256"]:
                stage = {"searchable_pdf": "pdf", "permanent_source": "pdf", "full_text_draft": "text"}.get(key)
                self.book.event("artifact_changed", artifact=key, path=str(p))
                del self.book.m["artifacts"][key]
                if stage:
                    self.book.reset_stage(stage)
                    if self.book.state in ("PDF_READY", "SUMMARY_PENDING", "COMPLETE", "VALIDATING"):
                        self.book.transition("VALIDATING", f"{key} changed on disk; rebuilding", force=True)

    # ------------------------------------------------------------------ acquire
    def stage_acquire(self, st: dict) -> None:
        fn = {
            "pdf": self._acquire_pdf,
            "photos": self._acquire_photos,
            "epub": self._acquire_epub,
            "apple_books": self._acquire_capture,
            "sim": self._acquire_capture,
        }.get(self.route)
        if fn is None:
            raise Skip(f"source type '{self.route}' is not supported yet")
        if self.route in ("pdf", "epub", "photos"):
            # the source is read again from the start: an earlier read's flags (`redo --stage acquire`) go
            self.book.clear_suspects(stage="acquire")
        fn(st)

    def _acquire_pdf_rescan(self, st: dict, base: Path) -> None:
        """Normalise a PDF through the same process as a captured book: every page
        is rendered as an image (reader markup already removed, annotations hidden) and goes through Vision
        OCR, figure handling and the even text layer, as if the reader had shown it. Completeness is the
        source's page count."""
        b = self.book
        n = st["pdf_info"]["pages"]
        labels = pdf_source.page_labels(base) or {}
        out = b.d("pages")
        order = rescan_page_order(n, b.m.get("options", {}).get("swap_pages"))
        made = out / "rendered_from.json"  # which source page each render holds (a swap changes it)
        try:
            prev = {int(k): v for k, v in json.loads(made.read_text()).items()}
        except (OSError, ValueError):
            prev = {}
        pages = []
        for i in range(1, n + 1):
            srcp = order[i - 1]
            dst = out / f"page_{i:04d}.png"
            if prev.get(i, i) != srcp or not imaging.is_complete_image(dst):
                pdf_source.render_page(base, srcp, dst, RESCAN_DPI)
            # the printed label belongs to the position: the swapped pages were bound in the wrong order
            lab = labels.get(i) if isinstance(labels, dict) else (labels[i - 1] if i - 1 < len(labels) else None)
            pages.append(
                {
                    "index": i,
                    "image": self.rel(dst),
                    "dpi": RESCAN_DPI,
                    "ocr_kind": "vision",
                    **({"print_label": str(lab)} if lab else {}),
                    "source_ref": {"pdf_page": srcp, "verified": True},
                }
            )
        atomic_write_json(made, {str(i): order[i - 1] for i in range(1, n + 1)})
        st["rescan"] = {
            "pages": n,
            "dpi": RESCAN_DPI,
            "labels": bool(labels),
            **(
                {"swapped": [[a, b2] for a, b2 in b.m["options"]["swap_pages"]]}
                if b.m.get("options", {}).get("swap_pages")
                else {}
            ),
        }
        if b.m.get("options", {}).get("clean_scan"):
            # a scanned book: white paper, straight text, centred on pages of one size; the renders stay
            from . import scanclean

            srcs = [self.absp(p["image"]) for p in pages]
            dsts = [out / "clean" / Path(p["image"]).name for p in pages]
            st["scan_clean"] = scanclean.clean_book(srcs, dsts, bitonal=pdf_source.is_bitonal(base))
            for p, d in zip(pages, dsts, strict=False):
                p["image"] = self.rel(d)
        atomic_write_json(b.root / "pages.json", {"route": "capture", "pages": pages})

    def _acquire_pdf(self, st: dict) -> None:
        b = self.book
        src = Path(self.src["path"])
        orig = b.d("source") / "original.pdf"
        if not orig.exists() or sha256_file(orig) != self.src["fingerprint"].split(":", 1)[1]:
            atomic_copy(src, orig)
        if sha256_file(orig) != self.src["fingerprint"].split(":", 1)[1]:
            raise BookcapError("source PDF changed while copying")
        os.chmod(orig, 0o444)
        info = pdf_source.inspect_pdf(orig)
        st["pdf_info"] = {k: v for k, v in info.items() if k != "content_hashes"}
        damaged = pdf_source.damaged_pages(orig)
        if damaged:
            b.suspect(
                "damaged_pages",
                "review",
                f"the text or picture data of {len(damaged)} page(s) is cut off or broken (first: {damaged[:5]}), so "
                "part of them is probably missing: get a whole copy of the PDF",
                stage="acquire",
            )
        base = orig
        if info["markup"]:
            clean = b.d("source") / "clean.pdf"
            res = pdf_source.clean_copy(orig, clean)
            st["markup_removed"] = res
            b.suspect(
                "user_markup_removed",
                "info",
                f"removed {res['removed']} markup annotation(s) on {info['markup_pages']} page(s) "
                f"({', '.join(f'{k[1:]}: {v}' for k, v in info['markup'].items())}); page content unchanged",
                stage="acquire",
            )
            base = clean
        if b.m.get("options", {}).get("rescan"):
            return self._acquire_pdf_rescan(st, base)
        work = b.d("work")
        with tempfile.TemporaryDirectory(dir=work) as td:
            per_page = pdf_source.page_text_and_ink(base, Path(td))
        labels = pdf_source.page_labels(base)
        text_layers = b.d("ocr") / "text_layer"
        text_layers.mkdir(exist_ok=True)
        need_ocr, blank = pdf_source.pages_without_text(per_page)
        # a short caption alone on a page has less ink than a speckled blank one: read such pages before calling
        # them blank, and read them in full like the others when there are words on them
        empty = [p["page"] for p in per_page if p["page"] in set(blank) and p["chars"] == 0]
        faint = pdf_source.render_pages(base, empty, b.d("work") / "render300", dpi=300) if empty else {}
        read = ocr_mod.ocr_images(
            [faint[n] for n in empty], b.d("ocr") / "cache", self.cfg.ocr_languages, self.cfg.limits.max_ocr_workers
        )
        lettered = {n for n in empty if pdf_source.has_words(read[faint[n]])}
        need_ocr = sorted({*need_ocr, *lettered})
        blank = [n for n in blank if n not in lettered]
        st["captions_on_empty_pages"] = sorted(lettered)
        # Compare the text layer with OCR of the rendered page: an even spread of pages, and every page whose
        # layer is short for its ink. Each compared page must agree (pdfverify.layer_check), without OCR's words
        # that are pixels of a figure (pdf_source.check_text_layer: no text layer has the words of a picture).
        sample = pdf_source.layer_sample(per_page)
        renders = pdf_source.render_pages(base, sample + need_ocr, b.d("work") / "render300", dpi=300)
        ocr_res = ocr_mod.ocr_images(
            [renders[p] for p in sample + need_ocr],
            b.d("ocr") / "cache",
            self.cfg.ocr_languages,
            self.cfg.limits.max_ocr_workers,
        )
        layers = [p["layer"] for p in per_page]
        sampled = {p: ocr_res[renders[p]] for p in sample}
        agree = pdf_source.text_layer_agreement(layers, sampled)
        st["text_layer_agreement"] = agree
        with tempfile.TemporaryDirectory(dir=work) as td:
            checks = pdf_source.check_text_layer(base, layers, sampled, Path(td))
        st["text_layer_check"] = checks
        layer_texts = {p: "\n".join(ln["text"] for ln in layers[p - 1]["lines"]) for p in checks}
        verdict = pdf_source.layer_verdict(checks, layer_texts, self.cfg.ocr_languages)
        replace_layer = self._text_layer_decision(st, checks, verdict)
        if replace_layer:
            mode = "rebuild"
        elif need_ocr:
            mode = "repair"
        else:
            mode = "preserve-clean" if info["markup"] else "preserve"
        st["mode"] = mode
        analysis_imgs = (
            pdf_source.render_pages(base, [p["page"] for p in per_page], b.d("work") / "render72", dpi=72)
            if mode != "rebuild"
            else {}
        )
        if mode == "rebuild":
            renders = pdf_source.render_pages(base, [p["page"] for p in per_page], b.d("work") / "render300", dpi=300)
        pages = []
        for p in per_page:
            n = p["page"]
            lp = text_layers / f"page_{n:04d}.json"
            atomic_write_json(lp, p["layer"])
            entry = {
                "index": n,
                "pdf_page": n,
                "source_ref": {"pdf_page": n},
                "chars_text_layer": p["chars"],
                "ink": p["ink"],
                "label": labels[n - 1] if labels else None,
            }
            if mode == "rebuild" or n in need_ocr:
                entry.update({"image": self.rel(renders[n]), "dpi": 300, "ocr_kind": "vision"})
            else:
                entry.update({"ocr": self.rel(lp), "ocr_kind": "text_layer"})
                if n in analysis_imgs:
                    entry["analysis_image"] = self.rel(analysis_imgs[n])
            if n in blank:
                entry["blank"] = True
            pages.append(entry)
        atomic_write_json(
            b.root / "pages.json",
            {
                "route": "pdf",
                "mode": mode,
                "base_pdf": self.rel(base),
                "pages": pages,
                "need_ocr": need_ocr,
                "blank_pages": blank,
            },
        )
        b.m["pdf"]["mode"] = mode
        # no sampled page had enough letters on both sides: nothing was compared, which is not agreement
        agreement = (
            f"text layer checked on {len(checks)} page(s), {sum(c['agrees'] for c in checks.values())} agree"
            if checks
            else "text layer not compared"
        )
        self.log(f"PDF route: {len(pages)} pages, mode {mode}, {len(need_ocr)} page(s) need OCR, {agreement}")

    def _text_layer_decision(self, st: dict, checks: dict[int, dict], verdict: dict) -> bool:
        """Whether a PDF's text layer is replaced by OCR of its pages (`pdf_source.layer_verdict`), said in the
        run and the book's suspects. The book's `text_layer` option (`redo --text-layer`) can keep the layer, or
        replace it, whatever the check says."""
        b = self.book
        choice = (b.m.get("options") or {}).get("text_layer")
        bad, figp = verdict["bad"], verdict["review"]
        keep_hint = f"`bin/bookcap redo {b.book_id} --stage acquire --text-layer keep`"
        if choice == "keep":
            if bad or figp:
                pages = sorted(bad + figp)
                st["text_layer_kept_by_request"] = pages
                b.suspect(
                    "text_layer_kept",
                    "info",
                    f"the text layer was kept as asked (redo --text-layer keep), although it disagrees with OCR on "
                    f"{len(pages)} of {len(checks)} compared page(s) ({', '.join(f'p. {p}' for p in pages[:10])})",
                    stage="acquire",
                )
                self.log(f"text layer kept as asked, although it disagrees with OCR on page(s) {pages[:10]}")
            return False
        if choice == "replace":
            why = "it was replaced by OCR of the page images, as asked (redo --text-layer replace)"
            st["text_layer_bad_pages"] = bad
            b.suspect("text_layer_replaced", "info", why, stage="acquire")
            self.log(f"text layer replaced: {why}")
            return True
        if bad:
            faults = "; ".join(f"p. {p}: {pdfverify.layer_fault(checks[p])}" for p in bad[:5])
            more = f" (and {len(bad) - 5} more)" if len(bad) > 5 else ""
            why = (
                f"the text layer says something else than the printed page on {len(bad)} of "
                f"{len(checks)} compared page(s) ({faults}{more}); it was replaced by OCR of the page images. "
                f"If the layer is right after all, {keep_hint} keeps it"
            )
            st["text_layer_bad_pages"] = bad
            b.suspect("text_layer_replaced", "info", why, stage="acquire")
            self.log(f"text layer replaced: {why}")
            return True
        if figp:
            # What the layer lacks or reads in another order on those pages is explained by a figure, by
            # lettering drawn as shapes, or by more lettering over a picture than OCR may be excused for. The rest
            # of the book agrees: the layer is kept, and the book stops for review rather than passing or being
            # rebuilt.
            faults = "; ".join(f"p. {p}: {pdfverify.layer_fault(checks[p])}" for p in figp[:5])
            more = f" (and {len(figp) - 5} more)" if len(figp) > 5 else ""
            printed = all(checks[p]["precision"] >= pdfverify.LAYER_MATCH_MIN for p in figp)
            st["text_layer_figure_pages"] = figp
            b.suspect(
                "text_layer_figure_pages",
                "review",
                f"the text layer was kept, but on {len(figp)} page(s) it disagrees with OCR in a way a figure, "
                f"lettering drawn as shapes (not text) or lettering over a picture that OCR can't read can explain"
                f"{'; nine in ten or more of the words it has there are printed' if printed else ''} "
                f"({faults}{more}). Compare those pages with the PDF; then {keep_hint} keeps the layer, "
                f"`--text-layer replace` rebuilds the book from OCR of its pages",
                stage="acquire",
            )
            self.log(f"text layer kept, for review: it disagrees with OCR on page(s) {figp[:10]}")
        if verdict["unchecked"]:
            # Vision can't read this script, and read the page as junk: OCR is no evidence against the layer, and
            # would replace a correct layer with junk. The layer is kept, unchecked, and the book says so.
            unreadable = sorted(set(verdict["unchecked"].values()))[0]
            st["text_layer_unchecked"] = unreadable
            b.suspect(
                "text_layer_unchecked",
                "info",
                f"the text layer is in {unreadable} script, which Apple Vision can't read with OCR languages "
                f"{self.cfg.ocr_languages}: the layer was kept without an OCR check",
                stage="acquire",
            )
            self.log(
                f"text layer kept without an OCR check: it is in {unreadable} script, which Apple Vision "
                f"doesn't read with ocr_languages = {self.cfg.ocr_languages}"
            )
        elif any("placed" in c for c in checks.values()):
            placed = min(c["placed"] for c in checks.values() if "placed" in c)
            self.log(
                f"text layer kept: it reads in another order than OCR (two columns or another layout), and has "
                f"the same words in the same places (at least {placed:.1%} of them)"
            )
        return False

    def _source_unchanged(self, when: str) -> None:
        """The source still is what was registered (its fingerprint: the file's digest, or for an unpacked
        EPUB or a photo folder the digest over its file names and contents). Checked before and after
        reading it, so a folder changed mid-run cannot be recorded under the old identity."""
        from . import library

        now = library.fingerprint({"type": self.src["type"], "path": self.src["path"]})
        if now != self.src["fingerprint"]:
            raise BookcapError(
                f"the source at {self.src['path']} changed since it was registered ({when}); nothing "
                f"was taken from it. Register it again as a new book (bin/bookcap add-{self.src['type']} …); "
                f"this book's existing output is unchanged"
            )

    def _acquire_epub(self, st: dict) -> None:
        b = self.book
        src = Path(self.src["path"])
        self._source_unchanged("before reading")
        info = epub_source.inspect_epub(src)  # raises Skip for DRM
        st["epub"] = {k: v for k, v in info.items() if k != "spine"} | {"spine_items": len(info["spine"])}
        if info["missing"]:
            raise BookcapError(f"EPUB spine references missing files: {info['missing'][:5]}")
        orig = b.d("source") / "original.epub"
        epub_source.copy_epub(src, orig)
        self._source_unchanged("while it was copied")
        pmap = epub_source.print_page_map(orig)
        blocks, marks, found = epub_source.spine_text(orig, info["spine"], pmap)
        if pmap["present"] and found != len(pmap["targets"]):
            pmap["problems"].append(f"only {found} of {len(pmap['targets'])} page anchors were found in the text")
            pmap["complete"] = False
        st["print_page_map"] = {k: v for k, v in pmap.items() if k != "targets"} | {"anchors_found": found}
        self.log(
            "print page map: "
            + (
                "complete, printed pages " + "-".join(map(str, pmap["arabic"]))
                if pmap["complete"]
                else ("present but incomplete (" + "; ".join(pmap["problems"][:2]) + ")")
                if pmap["present"]
                else "none; citations fall back to paragraphs"
            )
        )
        second = epub_source.second_extraction(orig, info["spine"])
        pages = []
        for i, (sp, bl, _sec) in enumerate(zip(info["spine"], blocks, second, strict=False), 1):
            pages.append(
                {
                    "index": i,
                    "href": sp["href"],
                    "linear": sp["linear"],
                    "blocks": len(bl),
                    "letters": sum(len(word_chars(t, digits=False)) for _, t in bl),
                }
            )
        atomic_write_json(
            b.root / "work" / "epub_text.json",
            {"blocks": blocks, "second": second, "page_marks": marks if pmap["complete"] else None},
        )
        atomic_write_json(
            b.root / "pages.json",
            {
                "route": "epub",
                "mode": "preserve-epub",
                "pages": pages,
                "toc_entries": info["toc_entries"],
                "toc_unresolved": info["toc_unresolved"],
                "epub": self.rel(orig),
            },
        )
        for k in ("ocr", "analyze"):
            b.stage(k)["note"] = "not applicable: EPUB text is the source's own"
        self.log(f"EPUB route: {len(pages)} spine items, {info['toc_entries']} contents entries, DRM-free")

    def _acquire_photos(self, st: dict) -> None:
        b = self.book
        src = Path(self.src["path"])
        self._source_unchanged("before reading")
        photos = photos_route.list_photos(src)
        if not photos:
            raise Skip(f"no supported photos in {src}")
        work = b.d("work") / "photos"
        items = photos_route.normalize_all(photos, work)
        self._source_unchanged("while the photos were read")
        cands = photos_route.split_spreads(items, work)
        imgs = [Path(c["image"]) for c in cands]
        ocr_res = ocr_mod.ocr_images(
            imgs, b.d("ocr") / "cache", self.cfg.ocr_languages, self.cfg.limits.max_ocr_workers
        )
        ocr_by = {c["image"]: ocr_res[Path(c["image"])] for c in cands}
        tilted = photos_route.deskew_candidates(cands, ocr_by, work)
        if tilted:
            res2 = ocr_mod.ocr_images(
                [Path(c["image"]) for c in tilted],
                b.d("ocr") / "cache",
                self.cfg.ocr_languages,
                self.cfg.limits.max_ocr_workers,
            )
            for c in tilted:
                ocr_by[c["image"]] = res2[Path(c["image"])]
            b.event("deskewed", photos=len(tilted))
        order_file = None
        if b.m["options"].get("order_file"):
            order_file = photos_route.read_order_file(b.m["options"]["order_file"])
        inf = photos_route.infer_order(cands, ocr_by, order_file, b.m["options"].get("expected_printed_range"))
        for f in inf["flags"]:
            if f["kind"] == "order_file_mismatch":
                self.log(f"warning: {f['detail']}")
        dups = photos_route.find_duplicates(
            cands,
            ocr_by,
            inf["analyses"],
            lambda c: ocrfix.margin_numbers(Path(c["image"]), native.ensure_built()),
        )
        dropped = {d for _, d in dups}
        for i, j, dist in photos_route.visual_duplicates(cands, dropped, ocr_by):
            b.suspect(
                "possible_duplicate_photo",
                "review",
                f"{cands[i]['photo']} and {cands[j]['photo']} look alike (distance {dist}) but their text could not "
                "confirm it; both kept",
                stage="acquire",
                photo=cands[j]["photo"],
            )
        for keep, drop in dups:
            b.suspect(
                "duplicate_photo_removed",
                "warn",
                f"{cands[drop]['photo']} shows the same page as {cands[keep]['photo']}; kept the sharper one",
                stage="acquire",
                photo=cands[drop]["photo"],
            )
        used = [c for i, c in enumerate(cands) if i not in dropped]
        for f in inf["flags"] + photos_route.quality_flags(used, ocr_by):
            b.suspect(f["kind"], f["severity"], f["detail"], stage="acquire", photo=f.get("photo"))
        order = [i for i in inf["order"] if i not in dropped]
        pages = []
        pdir = b.pages_dir
        for k, i in enumerate(order, 1):
            c = cands[i]
            dst = pdir / f"page_{k:04d}.png"
            if not dst.exists() or sha256_file(dst) != sha256_file(c["image"]):
                atomic_copy(Path(c["image"]), dst)
            pages.append(
                {
                    "index": k,
                    "image": self.rel(dst),
                    "dpi": 300,
                    "ocr_kind": "vision",
                    "source_ref": {
                        "photo": c["photo"],
                        "half": c["half"],
                        "sha256": c["sha256"],
                        "deskewed_deg": c.get("deskewed_deg"),
                    },
                    "printed": c.get("printed"),
                    "inferred_printed": c.get("inferred_printed"),
                }
            )
        atomic_write_json(
            b.root / "pages.json",
            {
                "route": "photos",
                "pages": pages,
                "order_method": inf["method"],
                "disagreements": inf["disagreements"],
                "duplicates": [(cands[k]["photo"], cands[d]["photo"]) for k, d in dups],
            },
        )
        photos_route.write_preview(b.output_dir / "order-preview.html", cands, inf["order"], dropped, inf["method"])
        with open(b.output_dir / "order.tsv", "w") as f:
            f.write("position\tphoto\thalf\tprinted\tdropped\n")
            for k, i in enumerate(inf["order"], 1):
                c = cands[i]
                f.write(
                    f"{k}\t{c['photo']}\t{c['half'] or ''}\t{c.get('printed') or ''}\t{'yes' if i in dropped else ''}\n"
                )
        st.update(
            {
                "photos": len(photos),
                "candidates": len(cands),
                "spreads": sum(1 for c in cands if c["spread"]) // 2,
                "order_method": inf["method"],
                "duplicates": len(dups),
                "pages": len(pages),
            }
        )
        self.log(
            f"photos route: {len(photos)} photos -> {len(pages)} pages (order by {inf['method']}, {len(dups)} duplicate(s))"
        )

    def _capture_driver(self):
        b = self.book
        if self.driver_factory:
            return self.driver_factory(b)
        from .capture.macos import PROFILES, MacReaderDriver

        prof = PROFILES[b.m["options"].get("profile", "books")]
        return MacReaderDriver(
            prof,
            expected_title=self.src.get("window_title") or self.src.get("title"),
            rtl=bool(b.m["options"].get("rtl")),
        )

    def recheck_end(self) -> str:
        """Re-check a finished capture's end with the book open: jump to the last saved page and turn on
        (the engine's resume, then its end check with the extra 'next' presses). Returns:
        "confirmed"     nothing follows; only the re-check is recorded (no stage or state changes);
        "more pages"    screens followed: the capture is reopened and the book rebuilt from all its screens
                        (or paused, if the re-check itself paused, for the next run to resume);
        "needs attention" the re-check could not tell (book state unchanged; reason recorded);
        "not applicable" not a finished reader capture."""
        from .capture.engine import CaptureEngine

        b = self.book
        with b.locked():
            cap = b.m.get("capture") or {}
            if b.slimmed:  # its screens are in the Trash: nothing to rebuild more pages from
                self.log(slimmed_notice(b))
                return "not applicable"
            if (
                self.route not in ("apple_books", "sim")
                or cap.get("status") != "ended"
                or not b.captures_journal.exists()
            ):
                return "not applicable"
            driver = self._capture_driver()
            pf = driver.preflight()
            rec = {"at": now_iso()}
            if not pf.ok:
                rec.update(result="needs attention", reason="preflight: " + "; ".join(pf.problems))
                b.m["capture"]["end_recheck"] = rec
                b.save()
                return rec["result"]
            if hasattr(driver, "remember_windows"):
                driver.remember_windows()
            acq = b.m["stages"].get("acquire") or {}
            if (acq.get("normalize") or {}).get("print_page_numbers") == "available" and hasattr(driver, "print_map"):
                driver.print_map = True
            n0 = len(read_jsonl(b.captures_journal))
            err = None
            awake = None
            if self.route == "apple_books":
                from .capture.macos import keep_awake

                awake = keep_awake(os.getpid())
            try:
                with file_lock(self.cfg.gui_lock, busy=GUI_BUSY):
                    CaptureEngine(
                        b, driver, self.cfg.limits, log=self.log, start_policy=b.m["options"].get("start", "beginning")
                    ).run()
            except NeedsIntervention as e:
                err = e
            finally:
                if awake:
                    awake.terminate()
            n1 = len(read_jsonl(b.captures_journal))
            rec.update(screens_before=n0, screens_after=n1)
            if n1 == n0 and err is None:
                rec["result"] = "confirmed"
                b.m["capture"]["end_recheck"] = rec
                b.event("end_rechecked", result="confirmed", screens=n0)
                b.save()
                self.log(f"end re-check: confirmed after {n0} screens")
                return rec["result"]
            if n1 == n0 and err.code != "false_end":
                rec.update(result="needs attention", reason=err.reason)
                b.m["capture"]["end_recheck"] = rec
                b.event("end_rechecked", result="needs attention", reason=err.reason)
                b.save()
                self.log(f"end re-check: could not tell ({err.reason})")
                return rec["result"]
            # The book went on past its recorded end: reopen the capture and rebuild everything after it.
            rec["result"] = "more pages"
            b.m["capture"]["end_recheck"] = rec
            b.m["capture"]["status"] = "capturing"
            b.event("end_rechecked", result="more pages", screens_before=n0, screens_after=n1)
            keep = {k: acq[k] for k in ("normalize", "preflight") if k in acq}
            b.reset_stage("acquire")
            b.m["stages"]["acquire"].update(keep)
            b.m.pop("validation", None)
            if err is not None:
                b.pause(
                    "end re-check: the book goes on past its recorded end; " + err.reason,
                    "Resume (or run the queue again) to capture the rest; the book is then rebuilt.",
                    code="false_end",
                )
                b.m["recovery"]["resume_state"] = "CAPTURING"
                b.save()
                self.log(f"end re-check: more pages; paused ({err.reason})")
                return rec["result"]
            b.transition("CAPTURING", "end re-check found more pages", force=True)
            b.save()
            self.log(f"end re-check: {n1 - n0} more screen(s); rebuilding the book")
        self.run()
        return rec["result"]

    def _acquire_capture(self, st: dict) -> None:
        from .capture.engine import CaptureEngine

        b = self.book
        if self.route == "apple_books" and not (b.m.get("authorization") or {}).get("note"):
            raise Skip("no authorization recorded for this title; capture not attempted")
        driver = self._capture_driver()
        pf = driver.preflight()
        if hasattr(driver, "remember_windows"):
            driver.remember_windows()
        st["preflight"] = {"problems": pf.problems, "warnings": pf.warnings}
        if not pf.ok:
            if any("does not allow screen capture" in p for p in pf.problems):
                raise Skip("; ".join(pf.problems))
            raise NeedsIntervention(
                "preflight failed: " + "; ".join(pf.problems),
                "Fix the listed conditions (open the book, unlock the Mac, grant permissions in System Settings › "
                "Privacy & Security), then resume.",
                code="preflight",
            )
        if hasattr(driver, "normalize_view") and not b.captures_journal.exists():
            self._normalize_view(driver, st)
        if (st.get("normalize") or {}).get("print_page_numbers") == "available" and hasattr(driver, "print_map"):
            driver.print_map = True  # also on resume, where normalization doesn't run again
        awake = None
        if self.route == "apple_books":
            from .capture.macos import keep_awake

            awake = keep_awake(os.getpid())
        try:
            with file_lock(self.cfg.gui_lock, busy=GUI_BUSY):
                engine = CaptureEngine(
                    b, driver, self.cfg.limits, log=self.log, start_policy=b.m["options"].get("start", "beginning")
                )
                result = engine.run()
        finally:
            if awake:
                awake.terminate()
            before = (st.get("normalize") or {}).get("view_before")
            if before and hasattr(driver, "restore_view_settings") and b.m.get("capture", {}).get("status") == "ended":
                driver.restore_view_settings(before)  # put the reader's theme back once the book is done
        st["result"] = {"screens": result["screens"]}
        if getattr(driver, "pointer_moves", 0):
            st["pointer_moves"] = st.get("pointer_moves", 0) + driver.pointer_moves
            b.event("pointer_moved_off_reader", times=driver.pointer_moves)
        self.build_capture_pages(st, getattr(driver, "content_crop", None), getattr(driver, "p", None))

    def build_capture_pages(self, st: dict, crop=None, prof=None, force: bool = False) -> None:
        """Page images (pages/) from the committed screens: chrome masked, letter-shaped, reader
        highlights removed; links mapped to page pixels. Settings recorded at capture time win, so a
        rebuild (`bookcap rebuild-pages`) reproduces the capture's geometry without the reader app."""
        b = self.book
        recs = read_jsonl(b.captures_journal)
        dpi = float(b.m["options"].get("capture_dpi", 144))
        crop = st.get("content_crop") or crop
        size_in = st.get("page_size_in") or (
            list(prof.page_size_in) if prof and getattr(prof, "page_size_in", None) else None
        )
        st["page_size_in"] = size_in
        aspect = size_in[0] / size_in[1] if size_in else None
        st["content_crop"] = list(crop) if crop else None
        pages = []
        cut = []
        clean_highlights = self.route == "apple_books" and b.m["options"].get("remove_highlights", True)
        hl = st["highlights"] = {"cleaned": [], "left": [], "undone": []}
        for r in recs:
            src = b.captures_dir / r["file"]
            dst = b.pages_dir / f"page_{r['seq']:04d}.png"
            if force or not imaging.is_complete_image(dst) or dst.stat().st_mtime < src.stat().st_mtime:
                if crop and imaging.mask_cuts_text(src, crop):
                    cut.append(r["seq"])
                imaging.save_page_from_capture(src, dst, crop, aspect=aspect)
                if clean_highlights:
                    self._clean_highlights(dst, r["seq"], hl, r.get("page_text"))
                    with imaging.Image.open(dst) as im:
                        im.load()
                        recolored, nv = imaging.recolor_visited_links(im)
                    if nv:
                        imaging.save_image_atomic(recolored, dst, format="PNG")
                        hl.setdefault("visited_links_recolored", []).append(r["seq"])
            page_dpi = dpi
            with imaging.Image.open(dst) as im:
                pw = im.width
                if size_in:
                    page_dpi = round(im.height / size_in[1], 3)  # the image maps onto the page exactly
            page_links = None
            win_w = ((b.m.get("capture") or {}).get("baseline") or {}).get("bounds") or [0, 0, 0, 0]
            if r.get("links") and win_w[2]:
                with imaging.Image.open(src) as im:
                    cw, ch = im.size
                k, offx = cw / win_w[2], max(0, (pw - cw) // 2)  # window points -> page pixels
                chrome_px = (crop[1] if crop else 0) * ch
                page_links = []
                for ln in r["links"]:
                    x, y, w, h = ln["rect_pt"]
                    if (y + h) * k <= chrome_px:
                        continue  # inside the masked reader chrome
                    page_links.append(
                        {
                            "text": ln["text"],
                            "url": ln.get("url", ""),
                            "box": [round(x * k + offx, 1), round(y * k, 1), round(w * k, 1), round(h * k, 1)],
                        }
                    )
            pages.append(
                {
                    "index": r["seq"],
                    "image": self.rel(dst),
                    "dpi": page_dpi,
                    "ocr_kind": "vision",
                    **(
                        {"ocr_image": hl["ocr_image"][str(r["seq"])]}
                        if str(r["seq"]) in hl.get("ocr_image", {})
                        else {}
                    ),
                    **({"links": page_links} if page_links else {}),
                    **({"page_text": r["page_text"]} if r.get("page_text") else {}),
                    **(
                        {"print_label": r.get("print_label")}
                        if "print_label" in r
                        else {"print_label": str(r["location"]["current"])}
                        if self.route == "apple_books"
                        and (r.get("location") or {}).get("kind") == "page"
                        and (st.get("normalize") or {}).get("print_page_numbers") != "available"
                        else {}
                    ),
                    "source_ref": {"screen": r["file"], "verified": r["verified"], "location": r.get("location")},
                }
            )
        if hl["cleaned"] or hl["left"] or hl["undone"]:
            self.log(
                f"highlights: removed on {len(hl['cleaned'])} page(s); left in place on "
                f"{len({x['seq'] for x in hl['left']} | set(hl['undone']))} page(s)"
            )
        if hl["left"] or hl["undone"]:
            b.suspect(
                "highlight_left_in_place",
                "info",
                f"reader highlights left in place (cleaning was unsafe) on pages "
                f"{sorted({x['seq'] for x in hl['left']} | set(hl['undone']))[:30]}",
                stage="acquire",
            )
        if cut:
            b.suspect(
                "chrome_mask_cuts_text",
                "review",
                f"the reader-chrome mask crosses a line of text on {len(cut)} screen(s): {cut[:20]}",
                stage="acquire",
            )
        atomic_write_json(b.root / "pages.json", {"route": "capture", "pages": pages})

    def _clean_highlights(self, dst: Path, seq: int, hl: dict, reader_text: list[str] | None = None) -> None:
        """Remove the reader's highlight fill from one page image (imaging.remove_highlight_tint), keeping
        it only if nothing was lost: every line of 3+ words in the original's OCR must be found in the
        cleaned page's OCR (possibly inside a longer line), and >= 95% of the original's characters must
        reappear; text the cleaned page adds (once the yellow is gone) is fine. The searchable text is read from the original capture
        (kept in pages/highlighted/), so cleaning changes only the picture."""
        import difflib

        with imaging.Image.open(dst) as im:
            im.load()
            cleaned, stats = imaging.remove_highlight_tint(im)
        for x in stats["left"]:
            hl["left"].append({"seq": seq, **x})
        if not stats["bands"]:
            return
        keep = self.book.d("pages") / "highlighted"
        keep.mkdir(parents=True, exist_ok=True)
        orig = keep / dst.name
        atomic_copy(dst, orig)
        tmp = dst.with_name(f".{dst.name}.clean.png")
        cleaned.save(tmp, format="PNG")

        def lines(path):
            for attempt in range(2):  # Vision occasionally hangs on one call: one retry
                try:
                    r = native.call("ocr", str(path), timeout=90)
                    return [" ".join(ln["text"].split()) for ln in r.get("lines", [])]
                except Exception:
                    logger.debug("Vision OCR call failed (attempt %s)", attempt, exc_info=True)
                    if attempt:
                        return None

        a, c = lines(orig), lines(tmp)
        if a is None or c is None:
            # the check couldn't run: keep the page as captured (highlight left in) rather than fail the book
            tmp.unlink(missing_ok=True)
            hl["undone"].append(seq)
            hl.setdefault("check_failed", []).append(seq)
            return

        # nothing lost, extra is fine (removing the yellow can let OCR read more), in any order: each line
        # of the original, letters and digits only, must be in the cleaned page's text (a line may have
        # merged with the next one)
        letters = word_chars

        whole = letters(" ".join(c))
        cl = [letters(x) for x in c]

        def found(line):
            k = letters(line)
            if (
                not k
                or k in whole
                or any(difflib.SequenceMatcher(None, k, y, autojunk=False).ratio() >= 0.8 for y in cl)
            ):
                return True
            # the fill's edge read as a letter of its own ("I Let me give" for "Let me give"): the line without
            # its one-character words
            k2 = letters(" ".join(w for w in line.split() if len(letters(w)) > 1))
            return (
                bool(k2)
                and k2 != k
                and len(k2) >= 8
                and (
                    k2 in whole or any(difflib.SequenceMatcher(None, k2, y, autojunk=False).ratio() >= 0.8 for y in cl)
                )
            )

        # a line the original misread into garble (the yellow can merge two lines into nonsense) is not
        # text the cleaning could lose
        a = [x for x in a if not _garbled(x)]
        missing = [x for x in a if len(x.split()) >= 3 and not found(x)]
        agree = sum(len(letters(x)) for x in a if found(x)) / max(1, sum(len(letters(x)) for x in a))
        ok = not missing and agree >= 0.95
        if not ok and not getattr(self, "_hl_retry", False):
            # Vision reads a line differently now and then: one more look before keeping the yellow
            self._hl_retry = True
            try:
                tmp.unlink(missing_ok=True)
                return self._clean_highlights(dst, seq, hl, reader_text)
            finally:
                self._hl_retry = False
        if not ok:
            # OCR reads the cleaned page differently (Vision can run two tightly set lines together once
            # the fill between them is gone), but the picture itself may have lost nothing: when every
            # letter's ink is still there, keep the cleaned picture and read the text from the original
            with imaging.Image.open(orig) as a_im, imaging.Image.open(tmp) as c_im:
                if imaging.ink_kept(a_im, c_im):
                    os.replace(tmp, dst)
                    hl["cleaned"].append(seq)
                    hl.setdefault("ocr_image", {})[str(seq)] = self.rel(orig)
                    return
        if ok:
            os.replace(tmp, dst)
            hl["cleaned"].append(seq)
            # the cleaned page passed the check (it reads everything the original did, often more: the
            # yellow can hide words from OCR), so the searchable text is read from it; the original stays
            # in pages/highlighted/
        else:
            tmp.unlink(missing_ok=True)
            hl["undone"].append(seq)

    MIN_PAGE_PX = 1400  # page image height; Books at default size on a Retina display gives ~1900

    def _normalize_view(self, driver, st: dict) -> None:
        """Fresh captures only: reset the text size, set a portrait window, then prove from one probe
        screenshot that the reader shows a single page at a usable resolution. Resumes keep the
        geometry recorded in the capture baseline instead."""
        b = self.book
        facts = driver.normalize_view()
        if facts.get("skipped"):
            st["normalize"] = facts
            return
        probe = b.d("work") / "normalize_probe.png"
        driver.capture(probe)
        arr = imaging.load_gray(probe, getattr(driver, "content_crop", None))
        ev = imaging.spread_evidence(arr)
        facts["probe"] = {"image_px": [int(arr.shape[1]), int(arr.shape[0])], **ev}
        bw, bh = (facts.get("bounds") or [0, 0, 0, 0])[2:4]
        st["normalize"] = facts
        b.save()
        problems = []
        if bh and bw / bh > 0.85:
            problems.append(f"the window is not portrait ({bw:.0f}x{bh:.0f})")
        if ev["two_pages"]:
            problems.append("the reader still shows two pages side by side")
        if arr.shape[0] < self.MIN_PAGE_PX:
            problems.append(f"page image is {arr.shape[0]} px tall, under {self.MIN_PAGE_PX}")
        if problems:
            raise NeedsIntervention(
                "view normalization failed: " + "; ".join(problems),
                "Leave the book window out of full screen on the larger display, then resume.",
                code="geometry",
            )
        b.event(
            "view_normalized",
            **{
                k: facts[k]
                for k in ("font_reset", "print_page_numbers", "bounds", "target_bounds", "clamped_to", "display")
                if k in facts
            },
        )
        self.log(
            "print page map: "
            + {
                "available": "the reader has one (capture verifies with digital page numbers)",
                "unavailable": "none for this title; digital page numbers are used",
            }.get(facts.get("print_page_numbers"), "could not be checked")
        )

    # ------------------------------------------------------------------ OCR
    def stage_ocr(self, st: dict) -> None:  # noqa: C901
        b = self.book
        idx = self.pages_index()
        if idx["route"] == "epub":
            st["note"] = "not applicable (EPUB)"
            return
        todo = [e for e in idx["pages"] if e.get("ocr_kind") == "vision"]
        # pages carrying a reader's handwriting (named per book): OCR reads a copy with the pen whited out,
        # so the text layer holds the printed text only; the page image keeps the handwriting
        hand = set((b.m.get("options") or {}).get("handwriting_pages") or [])
        pen: dict[int, dict] = {}
        for e in todo:
            if e.get("ocr_image_for") in ("handwriting", "facing page"):
                e.pop("ocr_image", None)
                e.pop("ocr_image_for", None)
            if e["index"] in hand:
                from . import handwriting

                dst = b.d("work") / "ocr-no-handwriting" / f"page_{e['index']:04d}.png"
                pen[e["index"]] = handwriting.erase_pen(self.absp(e.get("ocr_image") or e["image"]), dst)
                e["ocr_image"] = self.rel(dst)
                e["ocr_image_for"] = "handwriting"
        # A page whose reader highlights were removed is read from its original capture (same geometry;
        # OCR reads it as well as any page), so cleaning the picture never changes the searchable text.
        imgs = [self.absp(e.get("ocr_image") or e["image"]) for e in todo]
        res = ocr_mod.ocr_images(imgs, b.d("ocr") / "cache", self.cfg.ocr_languages, self.cfg.limits.max_ocr_workers)
        strips: dict[int, ocrfix.Strip] = {}
        if idx["route"] != "capture":
            # a strip of the facing page at the edge of a scan: such a page is read again from a copy without it
            strips = ocrfix.facing_strips([(res[img], img) for img in imgs])
            first = {k: res[imgs[k]] for k in strips}
            for k, strip in strips.items():
                e = todo[k]
                imgs[k] = ocrfix.blank_strip(
                    imgs[k], strip, b.d("work") / "ocr-no-facing" / f"page_{e['index']:04d}.png"
                )
                e["ocr_image"] = self.rel(imgs[k])
                e.setdefault("ocr_image_for", "facing page")
            res |= ocr_mod.ocr_images(
                [imgs[k] for k in strips], b.d("ocr") / "cache", self.cfg.ocr_languages, self.cfg.limits.max_ocr_workers
            )
            st["facing_strip_pages"] = [todo[k]["index"] for k in strips]
            st["facing_strip_scraps"] = sum(len(s.scraps) for s in strips.values())
        st["languages"] = self.cfg.ocr_languages
        st["ocr_cache_schema"] = ocr_mod.CACHE_SCHEMA
        datas = []
        for e, img in zip(todo, imgs, strict=False):
            data = json.loads(json.dumps(res[img]))  # copy: the cache keeps the raw OCR
            data["image_sha256"] = sha256_file(img)
            if e.get("ocr_image_for") == "handwriting":
                data["read_from"] = "a copy with the reader's handwriting whited out (the page image keeps it)"
            elif e.get("ocr_image_for") == "facing page":
                data["read_from"] = "a copy without the strip of the facing page at its edge (the page image keeps it)"
            elif e.get("ocr_image"):
                data["read_from"] = "original capture (highlights removed from the page image only)"
            if (k := len(datas)) in strips:
                data["facing_strip"] = strips[k].scraps  # what was left out
                if kept := ocrfix.keep_missed(data, first[k], strips[k]):
                    data["first_reading_kept"] = kept
                    st["facing_strip_words_kept"] = st.get("facing_strip_words_kept", 0) + len(" ".join(kept).split())
            datas.append(data)
        passes = (b.m.get("options") or {}).get("ocr_passes")
        if passes:
            # an old scan misread differently from one picture of the page to the next: read every page a few
            # more times (enlarged, thickened, softened) and keep, word by word, what most readings agree on
            from . import ocrvote

            names = ocrvote.variant_names(passes)
            extra = ocrvote.run_passes(
                imgs,
                b.d("work") / "ocr_passes",
                names,
                lambda ps: ocr_mod.ocr_images(
                    ps, b.d("ocr") / "cache", self.cfg.ocr_languages, self.cfg.limits.max_ocr_workers
                ),
            )
            allp = [[d] + [ocrvote.scaled(x, s) for s, x in ex] for d, ex in zip(datas, extra, strict=False)]
            unknown = native.spell_unknown(ocrvote.vocabulary(allp), self.cfg.ocr_languages.split(",")[0].split("-")[0])
            vs = [ocrvote.vote_page(ps, unknown) for ps in allp]
            st["ocr_passes"] = {
                "passes": ["base"] + names,
                "words_replaced": sum(v["replaced"] for v in vs),
                "words_added": sum(v["added"] for v in vs),
                "pages_changed": [e["index"] for e, v in zip(todo, vs, strict=False) if v["replaced"] or v["added"]],
                "samples": [[e["index"], o, n] for e, v in zip(todo, vs, strict=False) for o, n in v["samples"]][:60],
            }
        # what OCR (and any voting) still read of the pen marks leaves the text
        for e, data, img in zip(todo, datas, imgs, strict=False):
            if e.get("ocr_image_for") == "handwriting":
                from PIL import Image as _Image

                from . import handwriting

                with _Image.open(img) as im_:
                    iw = im_.width
                pm = pen[e["index"]]
                pm["words_dropped"] = handwriting.drop_pen_words(data, pm["marks"], pm["x_height_px"], iw)
        if hand:
            st["handwriting"] = {
                "pages": sorted(pen),
                "pen_marks": sum(p["pen_marks"] for p in pen.values()),
                "pixels_erased": sum(p["pixels_erased"] for p in pen.values()),
                "words_dropped": sum(p.get("words_dropped", 0) for p in pen.values()),
            }
        st["ornaments_dropped"] = sum(ocrfix.drop_ornaments(d) for d in datas)
        cyrillic = ocr_mod.cyrillic_expected(self.cfg.ocr_languages)
        st["lookalikes_fixed"] = sum(ocrfix.fix_lookalikes(d, cyrillic) for d in datas)
        rec = 0
        for e, d in zip(todo, datas, strict=False):
            if e.get("page_text"):
                rec += ocrfix.recover_standalone(d, e["page_text"], self.absp(e.get("ocr_image") or e["image"]))
        st["recovered_from_reader_text"] = rec
        # the book's usual line (height, width), for pages with too few lines to have one of their own
        _hs = sorted(ln["box"][3] for d in datas for ln in d.get("lines", []) if ln.get("box"))
        _ws = sorted(ln["box"][2] for d in datas for ln in d.get("lines", []) if ln.get("box"))
        book_line = (_hs[len(_hs) // 2], _ws[len(_ws) // 2]) if len(_hs) >= 50 else None
        # two printed lines OCR read as one garbled line: cut and re-read
        st["merged_lines_split"] = sum(
            ocrfix.split_merged_lines(
                d, self.absp(e.get("ocr_image") or e["image"]), book_line[0] if book_line else None
            )
            for e, d in zip(todo, datas, strict=False)
        )
        # lines OCR read right across two dense columns: cut at the gutter (a reader app's columns have their own rules)
        if idx["route"] != "capture":
            st["column_lines_cut"] = sum(
                ocrfix.split_column_lines(d, self.absp(e.get("ocr_image") or e["image"]))
                for e, d in zip(todo, datas, strict=False)
            )
        # one printed line read twice (OCR's own reading and our re-read), one of them garbled
        st["reread_duplicates_dropped"] = sum(ocrfix.drop_reread_duplicates(d) for d in datas)
        # whole lines OCR skipped (re-read from the band of ink no OCR line covers)
        missed, unread, missed_pages = 0, 0, []
        labels = ocrfix.book_labels(datas)
        for e, d in zip(todo, datas, strict=False):
            a, u = ocrfix.recover_missed_lines(d, self.absp(e.get("ocr_image") or e["image"]), labels, book_line)
            missed += a
            unread += u
            if a:
                missed_pages.append(e["index"])
        # a recovered band can be two printed lines read as one (a drop cap and the line under it, which
        # OCR skipped together: "Lnorth wind came over the hill"); split it, then read
        # again what is still uncovered (the drop cap itself)
        again = [k for k, e in enumerate(todo) if e["index"] in missed_pages]
        for k in again:
            img_k = self.absp(todo[k].get("ocr_image") or todo[k]["image"])
            if ocrfix.split_merged_lines(datas[k], img_k, book_line[0] if book_line else None):
                st["merged_lines_split"] += 1
                st["reread_duplicates_dropped"] += ocrfix.drop_reread_duplicates(datas[k])
                a, u = ocrfix.recover_missed_lines(datas[k], img_k, labels, book_line)
                missed += a
                unread = max(0, unread - a) if a else unread
        st["missed_lines_recovered"] = missed
        st["missed_lines_pages"] = missed_pages
        if idx["route"] != "capture":
            # with most of one column skipped, a page didn't look like two columns until now
            for k in again:
                if not datas[k].get("gutter"):
                    img_k = self.absp(todo[k].get("ocr_image") or todo[k]["image"])
                    st["column_lines_cut"] += ocrfix.split_column_lines(datas[k], img_k)
            st["two_column_pages"] = [e["index"] for e, d in zip(todo, datas, strict=False) if d.get("gutter")]
        # a line OCR marked as unreadable in places (¿ for lost curly quotes), whether OCR's own reading or
        # a skipped line just re-read: read again on its own
        st["marked_lines_reread"] = sum(
            ocrfix.reread_marked_lines(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        # the first letters of a line OCR left off ("inted" for "pointed"): read again with the word
        st["clipped_starts_reread"] = sum(
            ocrfix.reread_clipped_starts(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        # list numbers, bullets and blanks OCR left off the start of a line
        st["line_starts_attached"] = sum(
            ocrfix.attach_line_starts(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        st["ink_bands_unread"] = unread
        # words printed inside pictures (covers, diagram labels, logos) leave the searchable text; the
        # picture keeps them and its description (review queue) stands in for them in the source text
        fig, fig_pages = 0, []
        # only for reader captures: their own type is always crisp, so soft-edged words are a picture's
        # (a scanned or photographed page is soft everywhere)
        sep = [copy.deepcopy(d) for d in datas] if idx["route"] == "capture" else []
        counts = [
            ocrfix.separate_figure_text(c, e.get("page_text"), self.absp(e.get("ocr_image") or e["image"]))
            for e, c in zip(todo, sep, strict=False)
        ]
        rescan = bool((b.m["stages"].get("acquire") or {}).get("rescan"))
        texty = [c for d, c in zip(datas, sep, strict=False) if d.get("lines")]
        # (a scan cleaned to crisp black and white, --clean-scan, no longer looks soft: it is a scan all the same)
        scanned = bool((b.m.get("options") or {}).get("clean_scan"))
        if (rescan and texty and sum(1 for c in texty if c.get("picture_page")) > 0.5 * len(texty)) or (
            rescan and scanned
        ):
            # a rescanned PDF whose pages are photographs or scans: its words are soft everywhere, so the
            # rule can't tell a picture's words from the page's own; all of its text stays in the text layer
            st["figure_text_skipped"] = "photographed or scanned pages: soft type everywhere"
            sep, counts = [], []
        for i, (e, k) in enumerate(zip(todo, counts, strict=False)):
            datas[i] = sep[i]
            fig += k
            if k:
                fig_pages.append(e["index"])
        st["figure_text_lines"] = fig
        st["boxes_trimmed_to_ink"] = sum(
            ocrfix.trim_to_ink(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        # fill-in blanks along a line (and rating scales) that OCR left out or read short
        st["blanks_attached"] = sum(
            ocrfix.attach_blanks(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        # a blank placed at a line's start can have a word and a bullet before it ("■ If ____ happens")
        for _ in range(2):
            st["line_starts_attached"] += sum(
                ocrfix.attach_line_starts(d, self.absp(e.get("ocr_image") or e["image"]))
                for e, d in zip(todo, datas, strict=False)
            )
        # the dots of a printed upright rule that OCR read as bullets at the start of the lines beside it
        st["rule_dots_dropped"] = sum(
            ocrfix.drop_rule_dots(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        # each line's baseline from its ink: selection is centred on the text, not on OCR's box
        st["baselines_measured"] = sum(
            ocrfix.measure_baselines(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        # marks at a line's ends that OCR drops or misreads (a tick read as "/", a comma at the margin, the
        # dash before a quotation's source)
        st["line_edges_fixed"] = sum(
            ocrfix.fix_line_edges(d, self.absp(e.get("ocr_image") or e["image"]))
            for e, d in zip(todo, datas, strict=False)
        )
        if idx["route"] != "capture":
            st["read_across_pages"] = [
                e["index"]
                for e, d in zip(todo, datas, strict=False)
                if ocrfix.mark_read_across(d, self.absp(e.get("ocr_image") or e["image"]))
            ]
        # the cover (first page, a picture with no reader text): title and author as printed on it
        first = next(
            ((e, d) for e, d in zip(todo, datas, strict=False) if e["index"] == 1 and not e.get("page_text")), None
        )
        if first:
            title, author = self.title_author()
            d1 = first[1]
            cov = ocrfix.cover_meta({**d1, "lines": d1.get("lines", []) + d1.get("figure_lines", [])}, title, author)
            if cov:
                b.m["cover"] = cov
                st["cover"] = cov
        st["figure_text_pages"] = fig_pages
        st["quote_repairs"] = ocrfix.repair_quotes(datas, self.cfg.ocr_languages)
        # the mark before each closing quote, read from the ink (OCR drops or misreads it: '."' -> '"')
        st["quote_punct_restored"] = (
            sum(
                ocrfix.restore_quote_punctuation(d, self.absp(e.get("ocr_image") or e["image"]))
                for e, d in zip(todo, datas, strict=False)
            )
            if self.cfg.ocr_languages.lower().startswith("en")
            else 0
        )
        st["glyph_repairs"] = ocrfix.repair_glyphs(datas)
        # the pronoun "I" read as the number 1 ("so 1 made"): scans in English only (a reader's own text settles it)
        if idx["route"] != "capture" and self.cfg.ocr_languages.lower().startswith("en"):
            st["pronoun_repairs"] = ocrfix.fix_pronoun(datas)
        # pages with no reader text (pictures of pages, forms): a letter misread in rounded type
        # ("taced" / "faced"), where one usual confusion explains the word and the spell checker agrees
        if idx["route"] == "capture":
            conf = ocrfix.correct_confusions(
                [d for e, d in zip(todo, datas, strict=False) if not e.get("page_text")],
                ocrfix.book_vocabulary(datas),
                native.spell_unknown,
                ocrfix.book_bigrams(datas),
            )
            st["confusion_repairs"] = len(conf)
            st["confusion_samples"] = conf[:40]
        # words OCR misread, corrected from the reader's own text of the screen ("Fabrenheit", "L" for "8")
        fixes = []
        st["reader_lines_set"] = 0
        for e, data in zip(todo, datas, strict=False):
            if e.get("page_text"):
                # a slanted ghost line OCR read across several real ones first leaves
                st["ghost_lines_dropped"] = st.get("ghost_lines_dropped", 0) + ocrfix.drop_ghost_lines(
                    data, e["page_text"]
                )
                fixes += [
                    {**f, "page": e["index"]}
                    for f in ocrfix.correct_from_reader_text(
                        data,
                        e["page_text"],
                        self.absp(e.get("ocr_image") or e["image"]) if (e.get("ocr_image") or e.get("image")) else None,
                    )
                ]
                # then each line set to the reader's words for it, where the two agree well enough
                st["reader_lines_set"] = st.get("reader_lines_set", 0) + len(
                    ocrfix.reconcile_lines(data, e["page_text"])
                )
                # and lines OCR never read, set in the gap the page leaves for them
                st["reader_lines_filled"] = st.get("reader_lines_filled", 0) + ocrfix.fill_gap_lines(
                    data, e["page_text"], self.absp(e.get("ocr_image") or e["image"])
                )
                # and what the gap rule leaves: a line beside a drop cap under a heading, a page's first or last line
                st["reader_lost_runs_filled"] = st.get("reader_lost_runs_filled", 0) + ocrfix.fill_lost_runs(
                    data, e["page_text"], self.absp(e.get("ocr_image") or e["image"])
                )
                # last, the book's own dashes ("level\u2014listen") where OCR read hyphens
                st["reader_typography"] = st.get("reader_typography", 0) + ocrfix.reader_typography(
                    data, e["page_text"]
                )
                # then the outer quote of a nested close the reader's text left out ('said.\u2019' printed
                # 'said.\u2019 \u201d'), read from the ink: after the dashes, which are set only on lines whose
                # words still match the reader's one for one (an added quote the reader lacks breaks that)
                st["outer_quotes_from_ink"] = st.get("outer_quotes_from_ink", 0) + ocrfix.outer_quote_from_ink(
                    data, e["page_text"], self.absp(e.get("ocr_image") or e["image"])
                )
        st["reader_text_corrections"] = len(fixes)
        st["reader_text_samples"] = fixes[:40]
        # a book with misreads OCR repeats (named per book): its suspect words read again from the ink
        opts = b.m.get("options") or {}
        if opts.get("reread_suspects"):
            from collections import Counter

            def core(t):
                return re.sub(r"^[^\w&]+|[^\w&]+$", "", t or "")

            cnt = Counter(
                core(w.get("text")).lower() for d in datas for ln in d.get("lines", []) for w in (ln.get("words") or [])
            )
            letters = sorted(
                {
                    core(w.get("text"))
                    for d in datas
                    for ln in d.get("lines", [])
                    for w in (ln.get("words") or [])
                    if re.search(r"[A-Za-z]", w.get("text") or "")
                }
            )
            unknown = native.spell_unknown(letters, self.cfg.ocr_languages.split(",")[0].split("-")[0])
            vocab = {w for w, c in cnt.items() if c >= 2}
            extra = set(opts.get("reread_words") or [])
            sus = []
            for e, data in zip(todo, datas, strict=False):
                for c in ocrfix.reread_suspects(
                    data, self.absp(e.get("ocr_image") or e["image"]), unknown, extra, vocab=vocab
                ):
                    sus.append({**c, "page": e["index"]})
            st["suspects_reread"] = len(sus)
            st["suspect_samples"] = sus[:80]
        # the rest of a figure's words: labels the reader drew crisp, which the softness test above can't
        # tell from the page's own type, found from the figures on the page image (bookcap/figures.py). Only
        # where that test ran (reader captures, not photographed or scanned pages); a book can turn it off
        # with options.figure_regions = false, and put a single line right with an ocr_corrections entry
        if sep and opts.get("figure_regions", True):
            fr, fr_pages = 0, []
            for e, data in zip(todo, datas, strict=False):
                k = ocrfix.separate_figure_regions(data, self.absp(e.get("ocr_image") or e["image"]))
                fr += k
                if k:
                    fr_pages.append(e["index"])
            st["figure_region_lines"] = fr
            st["figure_region_pages"] = fr_pages
        if opts.get("ocr_corrections"):
            fixed = []
            for e, data in zip(todo, datas, strict=False):
                fixed += ocrfix.apply_corrections(
                    data, self.absp(e.get("ocr_image") or e["image"]), e["index"], opts["ocr_corrections"]
                )
            st["corrections_applied"] = fixed
        if opts.get("labels_last"):
            st["labels_marked"] = sum(ocrfix.mark_labels(d) for d in datas)
        # last, each word's box snapped to its own ink, so a selection takes whole words and no more
        st["word_boxes_fitted"] = sum(
            ocrfix.fit_word_boxes(data, self.absp(e.get("ocr_image") or e["image"]))
            for e, data in zip(todo, datas, strict=False)
            if e.get("image") or e.get("ocr_image")
        )
        for e, data in zip(todo, datas, strict=False):
            out = b.ocr_dir / f"page_{e['index']:04d}.json"
            atomic_write_json(out, data)
            e["ocr"] = self.rel(out)
        atomic_write_json(b.root / "pages.json", idx)
        st["pages_ocrd"] = len(todo)
        st["engine"] = "apple-vision"
        self.log(
            f"OCR: {len(todo)} page(s) via Vision, {len(idx['pages']) - len(todo)} from the text layer; "
            f"{st['quote_repairs']} garbled quote(s) repaired; {missed} skipped line(s) re-read"
            + (f" (pages {missed_pages[:10]})" if missed_pages else "")
            + (f"; {unread} band(s) of ink still unread" if unread else "")
            + (f"; {fig} line(s) of picture text left out of the text layer (pages {fig_pages[:10]})" if fig else "")
        )

    # ------------------------------------------------------------------ analyze
    def stage_analyze(self, st: dict) -> None:
        b = self.book
        idx = self.pages_index()
        if idx["route"] == "epub":
            atomic_write_json(
                b.output_dir / "analysis.json", {"pages": [], "book": {"flags": [], "printed_sequence": {}}}
            )
            st["note"] = "not applicable (EPUB)"
            return
        results, book_level = self._analyze_pages(idx)
        repaired = self._repair_folios(idx, results)
        if repaired:
            st["folio_repairs"] = repaired
            results, book_level = self._analyze_pages(idx)
        # words inside figures (a diagram's labels) leave the text, crisp or not; re-analyse if any moved
        if idx["route"] == "capture":
            moved = 0
            ocrs = [o for o, _ in results]
            bw = ocrfix.body_width(ocrs)
            # photographed or scanned pages (found at OCR): their paper isn't flat white, so a figure's box
            # can take in the captions and running text around it; all their words stay in the text layer
            photographed = bool((b.m["stages"].get("ocr") or {}).get("figure_text_skipped"))
            for i, (e, (o, pa)) in enumerate(zip(idx["pages"], results, strict=False)):
                if e.get("ocr_kind") == "vision" and e.get("image"):
                    k = 0
                    if not photographed:
                        k += ocrfix.figure_text_out(
                            o, [f["bbox"] for f in pa.figures], self.absp(e["image"]), bw, e.get("page_text")
                        )
                        if i + 1 < len(ocrs):
                            k += ocrfix.facing_figure_out(o, ocrs[i + 1], bw, e.get("page_text"))
                    if i == 0 and self.route == "pdf" and o.get("lines") and not ocrfix._body_lines(o["lines"], bw):
                        # a rescanned PDF's cover is a picture (a Books capture finds this by soft edges)
                        o["picture_page"] = True
                        o.setdefault("figure_lines", []).extend(o["lines"])
                        k += len(o["lines"])
                        o["lines"] = []
                    if k:
                        atomic_write_json(self.absp(e["ocr"]), o)
                        moved += k
            for i in ocrfix.mark_running_heads(ocrs):
                atomic_write_json(self.absp(idx["pages"][i]["ocr"]), ocrs[i])
                moved += 1
            if moved:
                st["figure_text_moved"] = moved
                results, book_level = self._analyze_pages(idx)
        page_records = []
        for _, pa in results:
            page_records.append(
                {
                    "page": pa.page,
                    "printed": pa.printed,
                    "printed_num": pa.printed_num,
                    "printed_kind": pa.printed_kind,
                    "printed_candidates": pa.printed_candidates,
                    "columns": pa.columns,
                    "mean_conf": pa.mean_conf,
                    "chars": pa.chars,
                    "flags": pa.flags,
                    "figures": pa.figures,
                    "order": pa.order,
                    "roles": {str(k): v for k, v in pa.roles.items()},
                    "headings": pa.heading_lines,
                }
            )
        self._finish_analysis(st, page_records, book_level)

    def _repair_folios(self, idx: dict, results) -> dict:
        """Correct misread page numbers on OCR'd pages when the page sequence predicts them
        (ocrfix.repair_folio), and recover missed ones by a magnified margin re-read that must
        match the prediction (ocrfix.recover_folio). Returns counts."""
        pas = [pa for _, pa in results]
        entries = idx["pages"]
        known = {i: pa.printed_num for i, pa in enumerate(pas) if pa.printed_kind == "arabic" and pa.printed_num}
        fixed = recovered = 0
        for i, (e, (o, pa)) in enumerate(zip(entries, results, strict=False)):
            if e.get("ocr_kind") != "vision" or not e.get("image"):
                continue
            expected = known.get(i)
            if expected is None:
                prev = max((j for j in known if j < i), default=None)
                nxt = min((j for j in known if j > i), default=None)
                if prev is None or nxt is None or known[nxt] - known[prev] != nxt - prev:
                    continue
                expected = known[prev] + (i - prev)
            margin = [k for k, r in pa.roles.items() if r in ("page_number", "page_number_top", "header", "footer")]
            path = self.absp(e["ocr"])
            n = ocrfix.repair_folio(o, expected, margin)
            if (
                not n
                and i not in known
                and ocrfix.recover_folio(o, self.absp(e["image"]), expected, native.ensure_built())
            ):
                recovered += 1
                n = 1
            elif n:
                fixed += n
            if n:
                atomic_write_json(path, o)
        return {"corrected": fixed, "recovered": recovered} if (fixed or recovered) else {}

    def _analyze_pages(self, idx: dict):
        L = self.cfg.limits
        results = []
        texts = (self.book.m.get("strip_lines") or {}).get("texts") or []
        for e in idx["pages"]:
            o = self.ocr_for(e) or {"width": 1, "height": 1, "lines": []}
            img = e.get("image") or e.get("analysis_image")
            img = self.absp(img) if img else None
            if texts and img and o.get("lines"):
                # checked as it will be in the PDF: without the lines the owner asked to leave out
                img, o, _, _ = strip_mod.strip_page(img, o, texts, self.book.d("work") / "stripped")
            pa = analysis.analyze_page(
                e["index"], o, img, None, L.low_confidence_line, L.low_confidence_page, scan=idx["route"] != "capture"
            )
            if e.get("label"):
                # The PDF's own page labels are the strongest page-number evidence.
                pa.printed_candidates.insert(0, (e["label"], 5, "pdf-label"))
            if e.get("blank"):
                pa.flags = [f for f in pa.flags if f["kind"] != "ink_without_text"]
            results.append((o, pa))
        analysis.calm_display_pages(results, self._pdf_pictures(idx, results))
        return results, analysis.analyze_book(results, idx["route"])

    def _pdf_pictures(self, idx: dict, results: list) -> dict[int, list]:
        """On the PDF route, the pictures the source PDF draws (`pdf_source.picture_regions` of its image boxes,
        shares of the page) on the pages OCR found almost no text on: where a page's photograph is, exactly,
        which its render can only guess (`analysis.calm_display_pages`)."""
        few = [pa.page for _, pa in results if any(f["kind"] == "near_empty_ocr" for f in pa.flags)]
        if idx.get("route") != "pdf" or not idx.get("base_pdf") or not few:
            return {}
        import pikepdf

        by_index = {e["index"]: e.get("pdf_page") for e in idx["pages"]}
        wanted = {by_index[p]: p for p in few if by_index.get(p)}
        try:
            images = pdf_source.page_images(self.absp(idx["base_pdf"]), sorted(wanted))
        except (OSError, pikepdf.PdfError):
            logger.debug("could not read the source PDF's image boxes", exc_info=True)
            return {}
        return {wanted[n]: pdf_source.picture_regions(v["boxes"]) for n, v in images.items()}

    def _finish_analysis(self, st: dict, page_records: list, book_level: dict) -> None:
        b = self.book
        atomic_write_json(b.output_dir / "analysis.json", {"pages": page_records, "book": book_level})
        b.clear_suspects(stage="analyze")
        counts: dict[str, int] = {}
        for r in page_records:
            for f in r["flags"]:
                counts[f["kind"]] = counts.get(f["kind"], 0) + 1
        for f in book_level["flags"]:
            counts[f["kind"]] = counts.get(f["kind"], 0) + 1
            b.suspect(f["kind"], f["severity"], f["detail"], stage="analyze", page=f.get("page"))
        st["flag_counts"] = counts
        st["printed_sequence"] = book_level["printed_sequence"]
        b.save()

    # ------------------------------------------------------------------ PDF
    def has_print_edition(self) -> bool:
        """The reader showed print-edition page numbers for this book (captures record which kind)."""
        try:
            return any(r.get("label_kind") == "print" for r in read_jsonl(self.book.captures_journal))
        except Exception:
            logger.debug("could not read the capture journal", exc_info=True)
            return False

    def _pdf_pages(self) -> list[dict]:
        idx = self.pages_index()
        printed = self.has_print_edition() if idx["route"] == "capture" else True
        if printed and idx["route"] == "capture" and not any(e.get("print_label") for e in idx["pages"]):
            printed = False  # the reader offers print numbers but shows none (an empty map): page numbers
        if (self.book.m["stages"].get("acquire") or {}).get("rescan", {}).get("labels"):
            printed = True  # a rescanned PDF's own page labels
        pages = [
            {
                "image": self.absp(e["image"]),
                "ocr": self.ocr_for(e),
                "dpi": e.get("dpi", 144),
                "links": e.get("links"),
                "page_text": e.get("page_text"),
                # no print edition: the PDF page number itself (page 53 in Preview shows 53)
                "print_label": e.get("print_label") if printed else str(n + 1),
                "print_edition": printed,
                "level": idx["route"] == "capture",
            }
            for n, e in enumerate(idx["pages"])
        ]
        texts = (self.book.m.get("strip_lines") or {}).get("texts") or []
        if texts:
            # lines the owner asked to leave out (bookcap strip-lines): painted over in a copy of the page
            # image and dropped from its text; the saved pages stay as captured
            out_dir, removed, kept = self.book.d("work") / "stripped", 0, []
            for n, p in enumerate(pages):
                if not p["ocr"]:
                    continue
                p["image"], p["ocr"], k, why = strip_mod.strip_page(p["image"], p["ocr"], texts, out_dir)
                removed += k
                kept += [f"page {n + 1}: {w}" for w in why]
                if k:
                    # (the stamp's own words in the reader's text and its link, often to the stamper's site)
                    want = {strip_mod._norm(t) for t in texts}
                    if p.get("page_text"):
                        p["page_text"] = [t for t in p["page_text"] if strip_mod._norm(t) not in want]
                    if p.get("links"):
                        p["links"] = [ln for ln in p["links"] if strip_mod._norm(ln.get("text", "")) not in want]
            self._strip_report = {"lines_removed": removed, "kept": kept}
        return pages

    def _place_artifact(self, built: Path, key: str, **extra) -> Path:
        """Move a freshly built file into output/ under its name (`built.name`), and record it as the book's `key`
        artifact (with `extra` fields). A file there with the same content is used as it is (the plain name or an
        earlier "(rN)" version). The book's own previous `key` artifact under that name, or one of its "(rN)"
        versions, as this tool wrote it (its digest is the one recorded), is replaced in place, atomically. Any
        other file is never touched: the new one is then written beside it as "name (rN).ext". A symlink is never
        the tool's own file, whatever it points to: it is left as it is, and so is its target. Every move is
        recorded before it is made (`_commit`), so a run stopped in between still knows the file is its own."""
        b = self.book
        final = b.output_dir / built.name
        stem, ext = final.stem, final.suffix
        versions = re.compile(re.escape(stem) + r" \(r(\d+)\)" + re.escape(ext))
        family = [final] if final.exists() or final.is_symlink() else []
        family += sorted(
            (f for f in b.output_dir.iterdir() if versions.fullmatch(f.name)),
            key=lambda f: int(versions.fullmatch(f.name).group(1)),  # type: ignore[union-attr]
        )
        if not family:
            return self._commit(built, final, key, sha256_file(built), extra)
        files = [f for f in family if not f.is_symlink() and f.is_file()]  # a link is never the tool's file
        new_sha = sha256_file(built)
        prev = (b.m.get("artifacts") or {}).get(key) or {}
        same = next(
            (f for f in sorted(files, key=lambda f: str(f) != prev.get("path")) if sha256_file(f) == new_sha), None
        )
        if same is not None:
            built.unlink()
            b.set_artifact(key, same, new_sha, **extra)
            return same
        if final in files and _same_but_pdf_id(final, built):
            # the same PDF, its /ID random (a PDF that repaired a scan before 1.3.1): replaced in place
            return self._commit(built, final, key, new_sha, extra)
        own = next(
            (f for f in files if str(f) == prev.get("path") and sha256_file(f) == prev.get("sha256")),
            None,
        )
        if own is not None:
            # this book's previous result, as the tool wrote it: the new one takes its place
            b.event("artifact_replaced", name=own.name, previous_sha256=prev.get("sha256"))
            return self._commit(built, own, key, new_sha, extra)
        k = 2
        while (b.output_dir / f"{stem} (r{k}){ext}").exists() or (b.output_dir / f"{stem} (r{k}){ext}").is_symlink():
            k += 1
        target = b.output_dir / f"{stem} (r{k}){ext}"
        b.event("artifact_version", previous=final.name, new=target.name)
        return self._commit(built, target, key, new_sha, extra)

    def _commit(self, built: Path, target: Path, key: str, sha: str, extra: dict) -> Path:
        """Move `built` to `target` (atomically) and record it as the book's `key` artifact. The record-to-be is
        saved first as pending (`_resolve_pending` settles it if the run stops before the move is recorded)."""
        b = self.book
        b.m.setdefault("artifacts_pending", {})[key] = {"path": str(target), "sha256": sha, "extra": extra}
        b.save()
        os.replace(built, target)
        b.m["artifacts_pending"].pop(key, None)
        if not b.m["artifacts_pending"]:
            del b.m["artifacts_pending"]
        b.set_artifact(key, target, sha, **extra)  # saves the manifest
        return target

    def stage_pdf(self, st: dict) -> None:
        b = self.book
        idx = self.pages_index()
        title, author = self.title_author()
        stage_dir = b.d("work") / "pdf"
        stage_dir.mkdir(exist_ok=True)
        built = stage_dir / self.artifact_name(".pdf")
        ana = read_json(b.output_dir / "analysis.json") or {"pages": []}
        if idx["route"] == "epub":
            built = stage_dir / self.artifact_name(".epub")
            atomic_copy(self.absp(idx["epub"]), built)
            final = self._place_artifact(built, "permanent_source")
            b.m["pdf"].update(
                {
                    "status": "not_applicable",
                    "path": str(final),
                    "sha256": sha256_file(final),
                    "bytes": final.stat().st_size,
                    "mode": "preserve-epub",
                }
            )
            b.save()
            st["mode"] = "preserve-epub"
            self.log(f"EPUB preserved: {final.name}")
            return
        if idx["route"] == "pdf":
            base = self.absp(idx["base_pdf"])
            mode = idx["mode"]
            if mode == "rebuild":
                self._build_from_images(built, title, author, ana)
            else:
                need = {e["index"] - 1: self.ocr_for(e) for e in idx["pages"] if e.get("ocr_kind") == "vision"}
                if need:
                    pdfbuild.overlay_text_layer(base, built, need)
                else:
                    atomic_copy(base, built)
                _set_metadata(built, title, author, self.src.get("fingerprint", ""))
            st["mode"] = mode
        else:
            self._build_from_images(built, title, author, ana)
            st["mode"] = "searchable-from-images"
        final = self._place_artifact(built, "searchable_pdf")
        b.m["pdf"].update(
            {
                "status": "built",
                "path": str(final),
                "sha256": sha256_file(final),
                "bytes": final.stat().st_size,
                "mode": st["mode"],
            }
        )
        b.save()
        self.log(f"PDF: {final.name} ({final.stat().st_size / 1e6:.1f} MB)")

    def _build_from_images(self, out: Path, title: str, author: str, ana: dict) -> None:
        pages = self._pdf_pages()
        idx = self.pages_index()
        if any("print_label" in e for e in idx["pages"]):
            labels = pdfbuild.page_labels_from_print_labels([p.get("print_label") for p in pages])
        else:
            printed = [(p.get("printed_num"), p.get("printed_kind")) for p in ana.get("pages", [])]
            labels = pdfbuild.page_labels_from_printed(printed) if any(n for n, _ in printed) else None
        rep = pdfbuild.build_searchable_pdf(
            out,
            pages,
            title,
            author,
            jpeg_quality=self.cfg.limits.pdf_jpeg_quality,
            page_labels=labels,
            created=self.book.m["created"],
            extra_info={"BookcapSource": self.src.get("fingerprint", "")[:23]},
        )
        if getattr(self, "_strip_report", None):
            self.book.stage("pdf")["stripped"] = {**self._strip_report, "kept": self._strip_report["kept"][:50]}
            self.log(
                f"stripped: {self._strip_report['lines_removed']} line(s) removed"
                + (
                    f"; {len(self._strip_report['kept'])} kept: {self._strip_report['kept'][:3]}"
                    if self._strip_report["kept"]
                    else ""
                )
            )
        if rep.get("web_printed"):
            self.book.stage("pdf")["web_printed"] = rep["web_printed"]
            self.log(f"printed addresses linked: {rep['web_printed']}")
        else:
            self.book.stage("pdf").pop("web_printed", None)
        if rep.get("links"):
            self.book.stage("pdf")["links"] = {
                **rep["links"],
                "unresolved": rep["links"]["unresolved"][:50],
                "unplaced": rep["links"]["unplaced"][:50],
            }
            lk = rep["links"]
            self.log(
                f"links: {lk['web']} web/email, {lk['internal']} internal kept; {len(lk['unresolved'])} without a "
                f"recoverable target; {len(lk['unplaced'])} not found on the page"
            )
            if lk.get("notes", {}).get("found"):
                nt = lk["notes"]
                self.log(
                    f"notes: {nt['linked']} of {nt['found']} linked to their in-text references"
                    + (f"; unmatched: {nt['unmatched'][:10]}" if nt["unmatched"] else "")
                )

    # ------------------------------------------------------------------ validate
    def stage_validate(self, st: dict) -> None:
        from .validate import evaluate

        report = evaluate(self)
        atomic_write_json(self.book.output_dir / "validation.json", report)
        self.book.m["validation"] = {
            "status": report["decision"],
            "completeness": report["completeness"]["status"],
            "blocking": report["blocking"][:30],
            "blocking_count": len(report["blocking"]),
            "blocking_keys": report.get("blocking_keys", []),
            "accepted_earlier": len(report.get("accepted_earlier", [])),
            "cleared_by_reader_text": len(report.get("cleared_by_reader_text", [])),
            "at": now_iso(),
            "review_queue": report["review_queue"]["items"],
        }
        self.book.m["pdf"]["verify"] = {"ok": report["pdf"]["ok"], "problems": report["pdf"]["problems"][:10]}
        self.book.save()
        st["decision"] = report["decision"]
        if report.get("rtl_passages"):
            self.log(
                f"note: right-to-left passage(s) on page(s) {report['rtl_passages']['pages'][:10]}: the Markdown may "
                f"give their words in the wrong order; check them against the PDF (validation.json rtl_passages)"
            )
        if report["decision"] != "PDF_READY":
            self.book.transition("NEEDS_REVIEW", "; ".join(report["blocking"][:5]) or "validation needs review")
            self.log("NEEDS_REVIEW: " + "; ".join(report["blocking"][:5]))

    # ------------------------------------------------------------------ structure / text / summary
    def stage_structure(self, st: dict) -> None:
        """Divisions from the PDF outline or the printed contents page (structure.py). An operator override
        (`bookcap structure set`) wins. An unresolved structure is a flag, not a stop: the source gate in
        `bookcap produce` refuses to summarize until it is resolved."""
        from . import structure

        b = self.book
        override = b.root / "structure_override.json"
        res = structure.load_override(override) if override.exists() else structure.detect(self)
        if not override.exists() and res.get("divisions"):
            found = structure.doubts(res)
            if found:  # matched entries can still be wrong; summaries wait until the operator confirms or corrects
                res["doubts"] = found
                res["problems"] = res.get("problems", []) + [f"doubt: {x}" for x in found]
                res["ok"] = False
        atomic_write_json(b.output_dir / "structure.json", res)
        b.clear_suspects(stage="structure")
        for pr in res.get("problems", []):
            b.suspect("structure_unresolved", "warning", pr, stage="structure")
        st["method"], st["ok"], st["divisions"] = res.get("method"), res.get("ok"), len(res.get("divisions", []))
        # the text export depends on the structure: regenerate it
        if b.stage("text").get("status") == "done":
            b.m["stages"]["text"] = {"status": "pending", "attempts": 0}

    def run_text_only(self) -> None:
        """Regenerate the derived source text (after `bookcap meta`), without touching other stages."""
        refuse_if_slimmed(self.book)
        with self.book.locked():
            self.settle_outputs()
            with self.book.running_stage("text") as st:
                self.stage_text(st)

    def stage_text(self, st: dict) -> None:
        from .textexport import export_full_text

        built, uncertain = export_full_text(self)
        out = self._place_artifact(built, "full_text_draft", derived=True)
        if uncertain is not None:
            self._place_artifact(uncertain, "uncertain", derived=True)
        st["file"] = out.name
        st["handoff_fields"] = self.cfg.summary_handoff  # the header's hand-off fields (_follow_handoff_setting)

    def stage_summary_prepare(self, st: dict) -> None:
        """The optional summary hand-off (config `summary_handoff`), from contrib/bookcap_contrib/handoff.py."""
        out = contrib_module("handoff").prepare_handoff(self)
        st["handoff"] = str(out)


def contrib_module(name: str):
    """A module of the optional personal workflow in contrib/bookcap_contrib, which is not packaged with
    bookcap: imported from this checkout's contrib/ folder."""
    import importlib
    import sys

    from .config import REPO_ROOT

    path = str(REPO_ROOT / "contrib")
    if path not in sys.path:
        sys.path.append(path)
    return importlib.import_module(f"bookcap_contrib.{name}")


_PDF_ID = re.compile(rb"/ID\s*\[\s*<[0-9A-Fa-f]*>\s*<[0-9A-Fa-f]*>\s*\]")


def _same_but_pdf_id(a: Path, b: Path) -> bool:
    """Two PDF files are byte for byte the same except their /ID (the file identifier in the trailer)."""
    if a.suffix.lower() != ".pdf" or a.stat().st_size != b.stat().st_size:
        return False
    x, y = a.read_bytes(), b.read_bytes()
    return x != y and _PDF_ID.sub(b"/ID[]", x) == _PDF_ID.sub(b"/ID[]", y)


def _set_metadata(pdf_path: Path, title: str, author: str, source_fp: str) -> None:
    """Set Title/Author on a copied PDF without touching page content (verified)."""
    import pikepdf

    with pikepdf.open(pdf_path, allow_overwriting_input=True) as pdf:
        before = [pdf_source._content_hash(p) for p in pdf.pages]
        if title:
            pdf.docinfo["/Title"] = title
        if author:
            pdf.docinfo["/Author"] = author
        pdf.docinfo["/BookcapSource"] = source_fp[:23]
        with pdf.open_metadata(set_pikepdf_as_editor=False) as meta:
            if title:
                meta["dc:title"] = title
            if author:
                meta["dc:creator"] = [author]
        tmp = pdf_path.with_name(f".{pdf_path.name}.tmp")
        pdf.save(tmp, deterministic_id=True)  # same input -> same bytes (reruns reuse the artifact)
    with pikepdf.open(tmp) as chk:
        after = [pdf_source._content_hash(p) for p in chk.pages]
    if after != before:
        tmp.unlink()
        raise BookcapError("page content changed while setting metadata")
    tmp.replace(pdf_path)
