"""`bookcap` command line. Run `bookcap -h` or see docs/OPERATOR_GUIDE.md."""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sys
from pathlib import Path

from . import hints, library, native, review as review_mod, status as status_mod, summary_iface, upload
from .config import load_config
from .manifest import STAGES
from .pipeline import Pipeline
from .queue import Runner, add_batch
from .util import BookcapError, read_json, read_jsonl, rewrite_jsonl


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def cmd_doctor(cfg, a) -> int:
    ok = True
    print(f"workspace: {cfg.home}")
    py_ok = sys.version_info >= (3, 12)
    print(f"  {'ok ' if py_ok else 'OLD'} python {sys.version.split()[0]} (3.12+ required)")
    ok &= py_ok
    for tool in ("pdftotext", "pdftoppm", "pdfinfo", "pdffonts", "qpdf", "swiftc", "screencapture", "caffeinate"):
        found = shutil.which(tool)
        print(f"  {'ok ' if found else 'MISSING'} {tool}")
        ok &= bool(found)
    try:
        native.ensure_built()
        s = native.session()
        print(f"  ok  bookcap-native ({native.BIN})")
        print(
            f"  {'ok ' if s['screen_capture_access'] else 'NO '} Screen Recording permission (needed for Apple Books capture)"
        )
        print(f"  {'ok ' if s['accessibility_trusted'] else 'NO '} Accessibility permission (needed for page turns)")
        print(
            f"  {'ok ' if not s['screen_locked'] else 'NO '} screen unlocked; display {'asleep' if s['display_asleep'] else 'awake'}"
        )
    except BookcapError as e:
        print(f"  MISSING bookcap-native: {e}")
        ok = False
    try:
        import fontTools  # noqa: F401
        import pikepdf  # noqa: F401
        import pypdf  # noqa: F401

        print("  ok  python packages (pikepdf, pypdf, fonttools, pillow, numpy)")
    except ImportError as e:
        print(f"  MISSING python package: {e}")
        ok = False
    print("optional (library/ and highlights/ scripts only; not needed to convert books):")
    try:
        import openpyxl  # noqa: F401

        print("  ok  openpyxl")
    except ImportError:
        print("  --  openpyxl not installed (pip install -r requirements-optional.txt)")
    print(f"  uploads_enabled = {cfg.uploads_enabled} (keep false until you authorize uploads)")
    return 0 if ok else 1


def _register(cfg, src, opts, auth) -> int:
    b, created = library.register(cfg, src, opts, auth)
    print(("registered " if created else "already registered (same source): ") + b.book_id)
    print(f"  folder: {b.root}")
    print(f"  next:   bin/bookcap run {b.book_id}")
    return 0


def cmd_add_pdf(cfg, a):
    return _register(
        cfg,
        {"type": "pdf", "path": a.path, "title": a.title, "author": a.author},
        {
            **({"rescan": True} if getattr(a, "rescan", False) else {}),
            **({"clean_scan": True} if getattr(a, "clean_scan", False) else {}),
        },
        None,
    )


def cmd_add_epub(cfg, a):
    return _register(cfg, {"type": "epub", "path": a.path, "title": a.title, "author": a.author}, {}, None)


def cmd_add_photos(cfg, a):
    opts = {}
    if a.expected_range:
        from .queue import check_page_range

        check_page_range(a.expected_range, "--expected-range")
        opts["expected_printed_range"] = a.expected_range
    if a.order_file:
        opts["order_file"] = str(Path(a.order_file).resolve())
    return _register(cfg, {"type": "photos", "path": a.dir, "title": a.title, "author": a.author}, opts, None)


def cmd_add_books(cfg, a):
    opts = {"profile": a.profile, "rtl": a.rtl, "start": a.start}
    src = {"type": "apple_books", "title": a.title, "author": a.author}
    if a.window_title:
        src["window_title"] = a.window_title
    from .util import now_iso

    return _register(cfg, src, opts, {"note": a.authorized, "recorded": now_iso()} if a.authorized else None)


def cmd_run(cfg, a):
    b = library.resolve(cfg, a.book)
    st = Pipeline(cfg, b).run(until=a.until)
    status_mod.write_status(cfg)
    print(f"{b.book_id}: {st}")
    b.load()
    for line in hints.next_steps(b, st):
        print(f"  {line}")
    return 0 if st in ("PDF_READY", "SUMMARY_PENDING", "READY_FOR_APPROVAL", "APPROVED", "COMPLETE") else 3


def cmd_resume(cfg, a):
    b = library.resolve(cfg, a.book)
    with b.locked():
        if b.state == "PAUSED":
            for _name, s in b.m["stages"].items():
                if s.get("status") in ("running", "failed"):
                    s["status"] = "pending"
            target = b.leave_hold("operator resumed")
            print(f"resuming from {target}")
        elif b.state == "FAILED":
            for _name, s in b.m["stages"].items():
                if s.get("status") in ("running", "failed"):
                    s["status"] = "pending"
            b.leave_hold("operator retry after failure")
    return cmd_run(cfg, a)


def valid_corrections(corr) -> bool:
    """A book's OCR corrections file: a list of {page, find, replace}, {page, below, text}, {page, drop},
    {page, keep}, {page, label} or {page, at, text} (see ocrfix.apply_corrections)."""
    return isinstance(corr, list) and all(
        isinstance(c, dict)
        and "page" in c
        and (
            "find" in c
            and "replace" in c
            or "below" in c
            and "text" in c
            or "drop" in c
            or "keep" in c
            or "label" in c
            or "at" in c
            and "text" in c
            and isinstance(c["at"], list)
            and len(c["at"]) == 4
        )
        for c in corr
    )


def parse_pages(spec: str) -> list[int]:
    """ "198-202,205" -> [198, 199, 200, 201, 202, 205]; "" -> [] (none)."""
    out: set[int] = set()
    for part in (spec or "").replace(" ", "").split(","):
        if not part:
            continue
        try:
            if "-" in part:
                lo, hi = (int(v) for v in part.split("-", 1))
                if hi < lo:
                    raise ValueError
                out.update(range(lo, hi + 1))
            else:
                out.add(int(part))
        except ValueError:
            raise BookcapError(f"page list wants numbers and ranges like 198-202,205 (got {part!r})") from None
    return sorted(out)


def cmd_redo(cfg, a):
    b = library.resolve(cfg, a.book)
    with b.locked():
        rescan = (b.m.get("source") or {}).get("type") == "pdf" and (b.m.get("options") or {}).get("rescan")
        if getattr(a, "clean_scan", False):
            if not rescan:
                raise BookcapError("--clean-scan is for a rescanned PDF (add-pdf --rescan)")
            b.m.setdefault("options", {})["clean_scan"] = True
            b.save()
        if getattr(a, "swap_pages", None):
            if not rescan:
                raise BookcapError("--swap-pages is for a rescanned PDF (add-pdf --rescan)")
            sw = []
            for x in a.swap_pages:
                try:
                    p1, p2 = (int(v) for v in x.split(","))
                except ValueError:
                    raise BookcapError(f"--swap-pages wants two page numbers like 59,60 (got {x!r})") from None
                sw.append([p1, p2])
            b.m.setdefault("options", {})["swap_pages"] = sw
            b.save()
        if getattr(a, "ocr_passes", None) is not None:
            if a.ocr_passes < 0:
                raise BookcapError("--ocr-passes wants 0 (off) or a number of extra passes")
            opts = b.m.setdefault("options", {})
            if a.ocr_passes:
                opts["ocr_passes"] = a.ocr_passes
            else:
                opts.pop("ocr_passes", None)
            b.save()
        if getattr(a, "reread_suspects", None) is not None:
            opts = b.m.setdefault("options", {})
            words = [w.strip() for w in a.reread_suspects.split(",") if w.strip()]
            if a.reread_suspects.strip().lower() == "off":
                opts.pop("reread_suspects", None)
                opts.pop("reread_words", None)
            else:
                opts["reread_suspects"] = True
                opts["reread_words"] = words
            b.save()
        if getattr(a, "labels_last", None) is not None:
            opts = b.m.setdefault("options", {})
            if a.labels_last == "on":
                opts["labels_last"] = True
            else:
                opts.pop("labels_last", None)
            b.save()
        if getattr(a, "ocr_corrections", None) is not None:
            opts = b.m.setdefault("options", {})
            if a.ocr_corrections in ("", "off"):
                opts.pop("ocr_corrections", None)
            else:
                try:
                    corr = json.loads(Path(a.ocr_corrections).read_text())
                except (OSError, ValueError) as ex:
                    raise BookcapError(f"--ocr-corrections wants a JSON list file ({ex})") from ex
                if not valid_corrections(corr):
                    raise BookcapError(
                        "--ocr-corrections: each entry needs page and find/replace, below/text, drop, keep, label or at/text"
                    )
                opts["ocr_corrections"] = corr
            b.save()
        if getattr(a, "handwriting_pages", None) is not None:
            b.m.setdefault("options", {})["handwriting_pages"] = parse_pages(a.handwriting_pages)
            b.save()
        if a.stage == "acquire" and not rescan:
            # a rescanned PDF's acquire only renders its pages again: nothing is captured
            raise BookcapError(
                "use `bookcap recapture` to redo capture (it keeps the committed screens before the chosen one)"
            )
        b.reset_stage(a.stage)
        if b.state in (
            "PDF_READY",
            "SUMMARY_PENDING",
            "READY_FOR_APPROVAL",
            "APPROVED",
            "COMPLETE",
            "NEEDS_REVIEW",
            "FAILED",
        ):
            target = "CAPTURING" if a.stage == "acquire" else "OCR" if a.stage in ("ocr", "analyze") else "VALIDATING"
            b.transition(target, f"operator redo from stage {a.stage}", force=True)
    return cmd_run(cfg, a)


def cmd_qa(cfg, a):
    """Check every page of a built book against its page images; write the review file."""
    from . import qa

    b = library.resolve(cfg, a.book)
    pdf = Path(b.m.get("pdf", {}).get("path") or "")
    if not pdf.exists():
        raise BookcapError("no built PDF for this book yet")
    if a.accept:
        pages = [int(x) for x in a.accept.replace(",", " ").split()]
        print(f"accepted {qa.accept(b, pages, a.note or '')} problem(s) on pages {pages}")
        return 0
    out = Path(a.out).expanduser() if a.out else None
    r = qa.run(b, pdf, out, sample=a.sample)
    kinds = ", ".join(f"{k} {v}" for k, v in sorted(r["kinds"].items())) or "none"
    print(f"{r['pages']} pages, {r['flagged']} flagged ({kinds}); sample {r['sample']}")
    if out:
        print(f"review: {out}")
    return 0


def cmd_regress(cfg, a):
    """Rebuild the reviewed books from their saved screens and compare with the answer key."""
    from . import regress

    reg = cfg.home / "regression"
    if a.set:
        reg.mkdir(parents=True, exist_ok=True)
        ids = [library.resolve(cfg, x).book_id for x in a.set]
        (reg / "books.json").write_text(json.dumps({"books": ids}, indent=1))
        print("regression set: " + ", ".join(ids))
        if not a.update:
            return 0
    rep = regress.run(cfg, update=a.update, workers=a.workers)
    bad = [k for k, v in rep.items() if v.get("differences")]
    print(
        f"regression: {len(rep) - len(bad)} of {len(rep)} books with no differences"
        + (f"; DIFFERENCES in {bad}: do not merge" if bad else "")
    )
    return 3 if bad else 0


def cmd_books_queue(cfg, a):
    """Capture every Apple Books title in a queue file, one after another (see books_queue.py)."""
    from .books_queue import run_queue

    rep = run_queue(cfg, Path(a.queue))
    status_mod.write_status(cfg)
    done = sum(1 for r in rep["results"] if r["outcome"] in ("captured", "already captured"))
    print(
        f"queue {rep['queue']}: {done} of {len(rep['results'])} captured; report: {Path(a.queue).with_suffix('')}-report.md"
    )
    return 0 if done == len(rep["results"]) else 3


def cmd_rebuild_pages(cfg, a):
    """Re-derive a captured book's page images from its saved screens (no reader app), then OCR,
    PDF and validation again."""
    from .pipeline import Pipeline

    b = library.resolve(cfg, a.book)
    with b.locked():
        if not b.captures_journal.exists():
            raise BookcapError("this book has no captured screens")
        pl = Pipeline(cfg, b, log=print)
        pl.build_capture_pages(b.stage("acquire"), force=True)
        b.save()
        b.reset_stage("ocr")
        if b.state not in ("PENDING", "CAPTURING", "OCR"):
            b.transition("OCR", "operator rebuilt page images from the saved screens", force=True)
    return cmd_run(cfg, a)


def cmd_redo_page(cfg, a):
    b = library.resolve(cfg, a.book)
    with b.locked():
        idx = read_json(b.root / "pages.json")
        e = next((p for p in idx["pages"] if p["index"] == a.page), None)
        if not e:
            raise BookcapError(f"no page {a.page}")
        src = e.get("ocr_image") or e.get("image")  # the file OCR actually reads (pipeline.stage_ocr)
        if src:
            from . import ocr as ocr_mod
            from .util import sha256_file

            sha = sha256_file((b.root / src).resolve())
            cache = b.root / "ocr" / "cache"
            for f in (ocr_mod.cached_ocr_path(cache, sha, cfg.ocr_languages), cache / f"{sha}.json"):
                if f.exists():
                    f.unlink()
        b.reset_stage("ocr")
        if b.state not in ("PENDING", "CAPTURING", "OCR"):
            b.transition("OCR", f"operator re-OCR of page {a.page}", force=True)
    print(f"page {a.page} will be re-OCR'd; other pages come from the OCR cache")
    return cmd_run(cfg, a)


def cmd_recapture(cfg, a):
    b = library.resolve(cfg, a.book)
    with b.locked():
        recs = read_jsonl(b.captures_journal)
        if a.from_screen < 2 or a.from_screen > len(recs) + 1:
            raise BookcapError(f"--from must be between 2 and {len(recs) + 1}")
        keep = recs[: a.from_screen - 1]
        rewrite_jsonl(b.captures_journal, keep)
        b.m.setdefault("capture", {}).pop("end", None)
        b.m["capture"]["status"] = "running"
        b.reset_stage("acquire")
        b.event("recapture", from_screen=a.from_screen, kept=len(keep))
        b.transition("CAPTURING", f"operator recapture from screen {a.from_screen}", force=True)
    print(f"kept screens 1–{a.from_screen - 1}; open the book at (or near) screen {a.from_screen - 1} and run again")
    return 0


def cmd_accept(cfg, a):
    b = library.resolve(cfg, a.book)
    with b.locked():
        if b.state != "NEEDS_REVIEW":
            raise BookcapError(f"book is {b.state}, not NEEDS_REVIEW")
        # every problem being accepted, not only the first 30 the manifest keeps for display
        report = read_json(b.output_dir / "validation.json", {})
        keys = b.m["validation"].get("blocking_keys", [])
        texts = report.get("blocking") or b.m["validation"].get("blocking", [])
        if len(texts) != len(keys):
            texts = [""] * len(keys)
        print(f"accepting {len(keys)} problem(s); the full list is in {b.output_dir / 'validation.json'}")
        b.m["validation"]["accepted_by_operator"] = {
            "note": a.note,
            "count": len(keys),
            "blocking_at_acceptance": b.m["validation"].get("blocking", []),
        }
        # the decision stays with the book: the same finding on a later rebuild is not asked again; a
        # changed finding has a different key (validate.evidence_key) and is asked again
        import datetime

        at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        acc = b.m.setdefault("options", {}).setdefault("accepted_flags", {})
        for k, t in zip(keys, texts, strict=False):
            acc[k] = {"note": a.note, "at": at, "kind": "operator_exception", **({"problem": t} if t else {})}
        b.save()
        b.transition("VALIDATING", "operator accepted: " + a.note, force=True)
        b.stage("validate")["status"] = "done"
        b.save()
    print("accepted; continuing")
    return cmd_run(cfg, a)


def cmd_strip_lines(cfg, a):
    """Lines to leave out of the book's permanent PDF (a stamp an earlier handler set on its own line); the
    captured pages are not changed. Rebuild with `bookcap redo BOOK --stage pdf`."""
    import datetime

    b = library.resolve(cfg, a.book)
    with b.locked():
        if a.clear:
            b.m.pop("strip_lines", None)
            b.event("strip_lines_cleared")
        else:
            if not a.text or not a.note:
                raise BookcapError("give --text (one or more) and --note, or --clear")
            b.m["strip_lines"] = {
                "texts": a.text,
                "note": a.note,
                "recorded": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            b.event("strip_lines_set", texts=a.text, note=a.note)
        b.save()
    _print(b.m.get("strip_lines"))
    print(f"now rebuild: bookcap redo {b.book_id} --stage pdf")
    return 0


def cmd_status(cfg, a):
    st = status_mod.write_status(cfg)
    if a.json:
        _print(st)
    else:
        print(status_mod.render_md(st))
        print(f"(also written to {cfg.home / 'status.md'} and status.json)")
    return 0


def cmd_show(cfg, a):
    b = library.resolve(cfg, a.book)
    _print(status_mod.book_status(b) | {"suspects": b.m["suspects"][-25:], "stages": b.m["stages"]})
    return 0


def cmd_batch_add(cfg, a):
    _print(add_batch(cfg, Path(a.file)))
    return 0


def cmd_batch_run(cfg, a):
    q = read_json(cfg.queue_dir / "batches.json", {"batches": {}})
    if a.name not in q["batches"]:
        raise BookcapError(f"no batch named {a.name}; add it first")
    bt = q["batches"][a.name]
    stored = bt.get("approved", False)
    if not isinstance(stored, bool):
        raise BookcapError(f"batch {a.name}: its stored approval is not true or false; add the batch file again")
    rep = Runner(cfg, until=a.until).run(bt["books"], approved=stored or a.approve)
    _print(rep)
    # exit codes: 0 every book is where it was asked to go (or was already done); 1 at least one book
    # needs you (PAUSED, NEEDS_REVIEW, FAILED, SKIPPED or not started); 2 an error stopped the batch
    if rep["needs_attention"]:
        print(f"{len(rep['needs_attention'])} book(s) need attention:", file=sys.stderr)
        for bid in rep["needs_attention"]:
            book = library.resolve(cfg, bid)
            print(f"{bid}: {rep['outcome'][bid]}", file=sys.stderr)
            for line in hints.next_steps(book, rep["outcome"][bid], batch=a.name):
                print(f"  {line}", file=sys.stderr)
        return 1
    return 0


def cmd_batch_list(cfg, a):
    _print(read_json(cfg.queue_dir / "batches.json", {"batches": {}}))
    return 0


def cmd_review_export(cfg, a):
    b = library.resolve(cfg, a.book)
    bs = review_mod.batches(b, a.size, a.max_tokens)
    q = read_json(b.review_dir / "tasks.json") or {}
    print(
        f"{sum(len(x) for x in bs)} task(s) in {len(bs)} batch(es); queue estimate {q.get('est_tokens', 0):,} tokens "
        f"(budget {q.get('budget', 0):,})."
    )
    for i, batch in enumerate(bs, 1):
        out = b.review_dir / f"batch_{i:02d}.json"
        out.write_text(json.dumps(batch, indent=2))
        print(f"  {out}")
    print(
        f"Dispatch each batch to the page-reviewer agent (.claude/agents/page-reviewer.md), at most "
        f"{cfg.limits.max_ai_concurrency} at a time (limits.max_ai_concurrency), then run `bookcap review import`."
    )
    return 0


def cmd_review_import(cfg, a):
    b = library.resolve(cfg, a.book)
    results = json.loads(Path(a.results).read_text())
    _print(review_mod.import_results(b, results))
    return 0


def cmd_summary(cfg, a):
    b = library.resolve(cfg, a.book)
    if a.action == "prepare":
        pl = Pipeline(cfg, b)
        print(summary_iface.prepare_handoff(pl))
    else:
        summary_iface.record_summary(b, Path(a.summary))
        print(f"recorded; book is {b.state}")
    return 0


def cmd_upload_plan(cfg, a):
    b = library.resolve(cfg, a.book)
    _print(
        {
            "uploads_enabled": cfg.uploads_enabled,
            "plan": upload.plan(b, cfg),
            "ledger": list(upload.ledger_state(b).values()),
        }
    )
    return 0


def cmd_check_pdf(cfg, a):
    from . import pdfverify

    pages = pdfverify.pdftotext_pages(Path(a.pdf))
    kit = native.pdfcheck(Path(a.pdf), a.find or None)
    _print(
        {
            "pages": len(pages),
            "pages_without_text": [i + 1 for i, t in enumerate(pages) if len(pdfverify.letters(t)) < 10],
            "pdfkit_pages": kit["page_count"],
            "title": kit["title"],
            "author": kit["author"],
            "finds": kit["finds"],
        }
    )
    return 0


def cmd_scorecard(cfg, a):
    """Score finished PDFs' text layers against the reader's own page text (read-only)."""
    from . import scorecard

    scorecard.run(cfg.books_dir, Path(a.out), a.books or None, workers=a.workers)
    m = re.search(r"\*\*(\d+ of \d+) scored books pass", (Path(a.out) / "SCORECARD.md").read_text())
    print(f"{m.group(1) if m else '?'} scored books pass; see {Path(a.out) / 'SCORECARD.md'}")
    return 0


# ---------------------------------------------------------------- production (summary-framework 3.2)
def cmd_meta(cfg, a):
    """Record bibliographic/reading metadata (from the copyright page and the Book List); regenerates the source text."""
    b = library.resolve(cfg, a.book)
    allowed = {"published", "edition", "isbn", "category", "read", "form"}
    with b.locked():
        meta = b.m.setdefault("meta", {})
        for kv in a.set or []:
            k, _, v = kv.partition("=")
            if k not in allowed:
                raise BookcapError(f"unknown metadata key {k!r}; one of {', '.join(sorted(allowed))}")
            if k == "form" and v not in ("fiction", "nonfiction"):
                raise BookcapError("form is fiction or nonfiction")
            meta[k] = v
        if b.stage("text").get("status") == "done":
            b.m["stages"]["text"] = {"status": "pending", "attempts": 0}
        b.save()
    if b.state in ("SUMMARY_PENDING", "PDF_READY", "READY_FOR_APPROVAL"):
        Pipeline(cfg, b).run_text_only()
    _print(b.m.get("meta"))
    return 0


def cmd_structure(cfg, a):
    b = library.resolve(cfg, a.book)
    if a.action == "show":
        _print(read_json(b.output_dir / "structure.json"))
        return 0
    if (
        a.action == "accept"
    ):  # the detected divisions are right (a doubt was a false alarm): keep them as the operator's
        cur = read_json(b.output_dir / "structure.json") or {}
        divs = [
            {"title": d["title"], "pdf_page": d["pdf_page"], "kind": d["kind"], "as_is": True}
            for d in cur.get("divisions", [])
            if d.get("confirmation") != "implied"
        ]
        if not divs:
            raise SystemExit("no detected divisions to accept; use `bookcap structure set`")
        (b.root / "structure_override.json").write_text(
            json.dumps(divs, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    else:
        src = Path(a.file)
        json.loads(src.read_text(encoding="utf-8"))
        shutil.copyfile(src, b.root / "structure_override.json")
    with b.locked():
        for s in ("structure", "text"):
            b.m["stages"][s] = {"status": "pending", "attempts": 0}
        b.save()
    print("structure override recorded; rerun `bookcap run` and `bookcap produce`")
    return 0


def cmd_produce(cfg, a):
    from .agents import record_operator_adoption, record_session_usage
    from .produce import Producer, produce

    b = library.resolve(cfg, a.book)
    ledger, tasks = b.root / "production" / "costs.jsonl", b.root / "production" / "tasks"
    if a.record_usage:
        stage, tokens, secs = a.record_usage
        _print(
            record_session_usage(
                ledger,
                stage,
                int(tokens),
                float(secs),
                a.note or "",
                Path(a.transcript) if a.transcript else None,
                tasks / stage,
            )
        )
        if a.transcript and Producer(cfg, b, a.runner).release_audit_hold(stage):
            print(f"audit recorded for {stage}; rerun `bin/bookcap produce {b.book_id}` to continue")
        return 0
    if a.adopt_unaudited:
        _print(record_operator_adoption(ledger, a.adopt_unaudited, tasks / a.adopt_unaudited, a.note or ""))
        if Producer(cfg, b, a.runner).release_audit_hold(a.adopt_unaudited):
            print(f"{a.adopt_unaudited} adopted by you; rerun `bin/bookcap produce {b.book_id}` to continue")
        return 0
    if a.add_findings:
        r = Producer(cfg, b, a.runner).add_findings(Path(a.add_findings), a.note or "")
        print(f"queued operator findings as correction round {r}")
    if a.length_exception:
        pr = Producer(cfg, b, a.runner)
        pr.record_length_exception(a.length_exception)
        pr.redo("decide")
    if a.redo:
        Producer(cfg, b, a.runner).redo(a.redo)
    st = produce(cfg, b, backend=a.runner, until=a.until)
    print(f"{b.book_id}: {st}")
    if st.startswith("AWAITING_AGENT"):
        print(f"prompt: {(b.m.get('production') or {}).get('awaiting', {}).get('prompt')}")
    return 0 if st in ("READY_FOR_APPROVAL", "SOURCE_OK", "WRITTEN") or st.startswith("AWAITING_AGENT") else 3


def cmd_approve(cfg, a):
    from .produce import Producer

    b = library.resolve(cfg, a.book)
    print(f"{b.book_id}: {Producer(cfg, b).approve(a.note)}")
    _print(b.m.get("approval") or {})
    return 0


def cmd_upload(cfg, a):
    b = library.resolve(cfg, a.book)
    if a.action == "plan":
        _print(
            {
                "uploads_enabled": cfg.uploads_enabled,
                "state": b.state,
                "plan": upload.plan(b, cfg),
                "ledger": list(upload.ledger_state(b).values()),
            }
        )
    elif a.action == "prepare":
        with b.locked():
            _print(upload.prepare_connector(b, cfg, a.i_authorize_upload))
    else:
        with b.locked():
            _print(
                upload.record(
                    b,
                    cfg,
                    a.kind,
                    a.drive_id,
                    a.md5,
                    a.size,
                    a.sha256,
                    downloaded_copy=a.downloaded_copy,
                    remote_parent=a.remote_parent,
                    remote_name=a.remote_name,
                )
            )
    return 0


def cmd_index(cfg, a):
    import subprocess

    tool = Path(__file__).resolve().parent / "fwtools" / "library_index.py"
    out = Path(a.out).expanduser() if a.out else cfg.home / "library"
    r = subprocess.run(
        [sys.executable, "-I", str(tool), str(cfg.books_dir), "--out", str(out)], capture_output=True, text=True
    )
    print(r.stdout or r.stderr)
    return r.returncode


def build_parser() -> argparse.ArgumentParser:
    """The command line: one helper per group of related commands, in the order `--help` lists them."""
    p = argparse.ArgumentParser(prog="bookcap", description="Reliable, resumable book capture → searchable PDF")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="also log fallbacks and skipped optional checks to stderr"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    _add_setup_and_source_commands(sub)
    _add_processing_commands(sub)
    _add_status_and_queue_commands(sub)
    _add_library_commands(sub)
    _add_production_commands(sub)
    _add_check_commands(sub)
    return p


def _add_setup_and_source_commands(sub) -> None:
    """Doctor and registering a source."""
    s = sub.add_parser("doctor", help="check prerequisites and macOS permissions")
    s.set_defaults(fn=cmd_doctor)
    s = sub.add_parser("add-pdf", help="register an existing PDF")
    s.add_argument("path")
    s.add_argument("--title", required=True)
    s.add_argument("--author", default="")
    s.add_argument(
        "--rescan",
        action="store_true",
        help="render every page and process it like a captured book (OCR, figures, even selection)",
    )
    s.add_argument(
        "--clean-scan",
        action="store_true",
        help="with --rescan, for a scanned book: white paper, straightened text, centred on pages of one size",
    )
    s.set_defaults(fn=cmd_add_pdf)
    s = sub.add_parser("add-epub", help="register a DRM-free EPUB (file or unpacked folder); it is preserved as is")
    s.add_argument("path")
    s.add_argument("--title", required=True)
    s.add_argument("--author", default="")
    s.set_defaults(fn=cmd_add_epub)
    s = sub.add_parser("add-photos", help="register a folder of page photos")
    s.add_argument("dir")
    s.add_argument("--title", required=True)
    s.add_argument("--author", default="")
    s.add_argument(
        "--expected-range",
        nargs=2,
        type=int,
        metavar=("FIRST", "LAST"),
        help="printed page range the photos must cover",
    )
    s.add_argument("--order-file", help="explicit reading order (one photo name per line, #left/#right for spreads)")
    s.set_defaults(fn=cmd_add_photos)
    s = sub.add_parser("add-books", help="register an Apple Books title for UI capture")
    s.add_argument("--title", required=True, help="book title (as shown in the Books window)")
    s.add_argument("--author", default="")
    s.add_argument("--authorized", required=True, help="why capturing this title is permitted for your personal use")
    s.add_argument("--profile", default="books", choices=["books", "preview", "kindle"])
    s.add_argument("--rtl", action="store_true")
    s.add_argument("--start", default="beginning", choices=["beginning", "current"])
    s.add_argument("--window-title")
    s.set_defaults(fn=cmd_add_books)


def _add_processing_commands(sub) -> None:
    """Processing, redoing and repairing a book."""
    for name, fn, h in (
        ("run", cmd_run, "process a book (resumes automatically)"),
        ("resume", cmd_resume, "resume a PAUSED/FAILED book after fixing the cause"),
    ):
        s = sub.add_parser(name, help=h)
        s.add_argument("book")
        s.add_argument("--until", default="SUMMARY_PENDING", choices=["PDF_READY", "SUMMARY_PENDING"])
        s.set_defaults(fn=fn)
    s = sub.add_parser("redo", help="re-run a stage and those after it (never re-captures)")
    s.add_argument("book")
    s.add_argument("--stage", required=True, choices=[x for x in STAGES if x != "summary"])
    s.add_argument("--until", default="SUMMARY_PENDING")
    s.add_argument(
        "--clean-scan", action="store_true", help="a rescanned scanned book: clean its pages (use with --stage acquire)"
    )
    s.add_argument(
        "--swap-pages",
        action="append",
        metavar="A,B",
        help="a rescanned PDF whose pages A and B are in the wrong order: swap them (use with --stage "
        "acquire; repeatable)",
    )
    s.add_argument(
        "--ocr-passes",
        type=int,
        metavar="N",
        help="an old scan OCR misreads: read each page N more times from varied images and vote word "
        "by word (0 turns it off; use with --stage ocr)",
    )
    s.add_argument(
        "--reread-suspects",
        metavar="WORDS",
        help="a scan OCR misreads the same way often: read its suspect words again from the ink at "
        "three sizes (WORDS: extra words seen misread, comma-separated, may be empty; 'off' turns"
        " it off; use with --stage ocr)",
    )
    s.add_argument(
        "--labels-last",
        choices=["on", "off"],
        help="a book with picture labels beside its text (parts of a drawing): read them at the end of"
        " their page (use with --stage ocr)",
    )
    s.add_argument(
        "--ocr-corrections",
        metavar="FILE",
        help="a JSON list of this book's corrections checked against the page images: {page, find, "
        "replace}, {page, below, text}, {page, drop}, {page, keep} or {page, label} ('off' "
        "clears; use with --stage ocr)",
    )
    s.add_argument(
        "--handwriting-pages",
        metavar="PAGES",
        help="pages carrying a reader's handwriting (e.g. 198-202): kept on the page images, left out "
        'of the text layer (use with --stage ocr; "" clears)',
    )
    s.set_defaults(fn=cmd_redo)
    s = sub.add_parser("regress", help="rebuild the reviewed books from saved screens and compare with the answer key")
    s.add_argument("--update", action="store_true", help="save the current results as the answer key")
    s.add_argument("--set", nargs="+", help="choose the regression books (ids or titles)")
    s.add_argument("--workers", type=int, default=3, help="books rebuilt at a time")
    s.set_defaults(fn=cmd_regress)
    s = sub.add_parser("books-queue", help="capture several Apple Books titles from a queue file, one after another")
    s.add_argument("queue")
    s.set_defaults(fn=cmd_books_queue)
    s = sub.add_parser(
        "rebuild-pages", help="re-derive a captured book's page images from its saved screens (no reader app)"
    )
    s.add_argument("book")
    s.add_argument("--until", default="SUMMARY_PENDING")
    s.set_defaults(fn=cmd_rebuild_pages)
    s = sub.add_parser("redo-page", help="re-OCR one page and rebuild downstream")
    s.add_argument("book")
    s.add_argument("page", type=int)
    s.add_argument("--until", default="SUMMARY_PENDING")
    s.set_defaults(fn=cmd_redo_page)
    s = sub.add_parser("recapture", help="discard captured screens from N on and capture again from there")
    s.add_argument("book")
    s.add_argument("--from", dest="from_screen", type=int, required=True)
    s.set_defaults(fn=cmd_recapture)
    s = sub.add_parser("strip-lines", help="leave a stamped line (e.g. a download site's name) out of the PDF")
    s.add_argument("book")
    s.add_argument("--text", action="append")
    s.add_argument("--note")
    s.add_argument("--clear", action="store_true")
    s.set_defaults(fn=cmd_strip_lines)
    s = sub.add_parser("accept", help="accept a NEEDS_REVIEW book after checking it")
    s.add_argument("book")
    s.add_argument("--note", required=True)
    s.add_argument("--until", default="SUMMARY_PENDING")
    s.set_defaults(fn=cmd_accept)


def _add_status_and_queue_commands(sub) -> None:
    """Status, batches and the page-review queue."""
    s = sub.add_parser("status", help="show every book's state")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("show", help="details for one book")
    s.add_argument("book")
    s.set_defaults(fn=cmd_show)
    bp = sub.add_parser("batch", help="batch queue").add_subparsers(dest="bcmd", required=True)
    s = bp.add_parser("add")
    s.add_argument("file")
    s.set_defaults(fn=cmd_batch_add)
    s = bp.add_parser("run")
    s.add_argument("name")
    s.add_argument("--approve", action="store_true")
    s.add_argument("--until", default="SUMMARY_PENDING")
    s.set_defaults(fn=cmd_batch_run)
    s = bp.add_parser("list")
    s.set_defaults(fn=cmd_batch_list)
    rp = sub.add_parser("review", help="multimodal review queue").add_subparsers(dest="rcmd", required=True)
    s = rp.add_parser("export")
    s.add_argument("book")
    s.add_argument("--size", type=int, default=25)
    s.add_argument("--max-tokens", type=int)
    s.set_defaults(fn=cmd_review_export)
    s = rp.add_parser("import")
    s.add_argument("book")
    s.add_argument("results")
    s.set_defaults(fn=cmd_review_import)


def _add_library_commands(sub) -> None:
    """Summary handoff, metadata and chapter structure."""
    s = sub.add_parser("summary", help="summary-framework handoff")
    s.add_argument("action", choices=["prepare", "record"])
    s.add_argument("book")
    s.add_argument("--summary")
    s.set_defaults(fn=cmd_summary)
    s = sub.add_parser("upload-plan", help="show what would be uploaded to Drive (uploads are off)")
    s.add_argument("book")
    s.set_defaults(fn=cmd_upload_plan)
    s = sub.add_parser("meta", help="record published/edition/isbn/category/read for a book")
    s.add_argument("book")
    s.add_argument("--set", nargs="*", metavar="KEY=VALUE")
    s.set_defaults(fn=cmd_meta)
    s = sub.add_parser(
        "structure", help="show the detected chapter structure, set it by hand, or accept it as detected"
    )
    s.add_argument("action", choices=["show", "set", "accept"])
    s.add_argument("book")
    s.add_argument("file", nargs="?")
    s.set_defaults(fn=cmd_structure)


def _add_production_commands(sub) -> None:
    """Summary production, approval, Drive upload and the index."""
    s = sub.add_parser("produce", help="source gate, summary, validation, corrections, recheck → READY_FOR_APPROVAL")
    s.add_argument("book")
    s.add_argument("--runner", choices=["session", "cli"], default="session")
    s.add_argument("--until", default="READY_FOR_APPROVAL", choices=["source", "write", "READY_FOR_APPROVAL"])
    s.add_argument("--redo", help="reset this production stage and the ones after it first")
    s.add_argument(
        "--record-usage",
        nargs=3,
        metavar=("STAGE", "TOKENS", "SECONDS"),
        help="session runner: log an agent run's usage",
    )
    s.add_argument("--transcript", help="with --record-usage: the agent's transcript (.jsonl), audited for file access")
    s.add_argument(
        "--adopt-unaudited",
        metavar="STAGE",
        help="adopt a stage's current outputs without a transcript audit (needs --note)",
    )
    s.add_argument(
        "--add-findings",
        metavar="FILE",
        help="queue one targeted correction round from operator/audit findings (JSON), then recheck and re-decide",
    )
    s.add_argument(
        "--length-exception",
        metavar="REASON",
        help="record a documented editorial exception for a summary over 20%% of the book, then re-decide",
    )
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_produce)
    s = sub.add_parser("approve", help="approve a READY_FOR_APPROVAL book's two files for upload")
    s.add_argument("book")
    s.add_argument("--note", required=True)
    s.set_defaults(fn=cmd_approve)
    s = sub.add_parser("upload", help="Drive uploads of an approved book: plan | prepare | record")
    s.add_argument("action", choices=["plan", "prepare", "record"])
    s.add_argument("book")
    s.add_argument("--i-authorize-upload", action="store_true")
    s.add_argument("--kind", choices=["book", "summary"])
    s.add_argument("--drive-id")
    s.add_argument("--md5")
    s.add_argument("--sha256")
    s.add_argument("--size", type=int)
    s.add_argument("--downloaded-copy", help="fresh bytes downloaded from this Drive file id for local hashing")
    s.add_argument("--remote-parent", help="parent ID read from Drive metadata")
    s.add_argument("--remote-name", help="file name read from Drive metadata")
    s.set_defaults(fn=cmd_upload)
    s = sub.add_parser(
        "index", help="regenerate INDEX.md from the summaries' front matter (default <workspace>/library)"
    )
    s.add_argument("--out")
    s.set_defaults(fn=cmd_index)


def _add_check_commands(sub) -> None:
    """Checks on finished PDFs."""
    s = sub.add_parser("qa", help="check every page of a built book; write a review file of flagged pages")
    s.add_argument("book")
    s.add_argument("--out")
    s.add_argument("--sample", type=int, default=8)
    s.add_argument("--accept", help="pages whose current problems you checked and passed (e.g. '188 263')")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_qa)
    s = sub.add_parser("scorecard", help="score finished PDFs' text layers against the reader's page text (read-only)")
    s.add_argument("books", nargs="*")
    s.add_argument("--out", required=True)
    s.add_argument("--workers", type=int, default=6)
    s.set_defaults(fn=cmd_scorecard)
    s = sub.add_parser("check-pdf", help="independent text-layer check of any PDF")
    s.add_argument("pdf")
    s.add_argument("--find", nargs="*")
    s.set_defaults(fn=cmd_check_pdf)


def _verbose_logging() -> None:
    """Debug messages from bookcap's modules go to stderr; normal output (stdout) is unchanged."""
    h = logging.StreamHandler(sys.stderr)
    h.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger("bookcap")
    root.addHandler(h)
    root.setLevel(logging.DEBUG)


def main(argv=None) -> int:
    p = build_parser()
    a = p.parse_args(argv)
    if a.verbose:
        _verbose_logging()
    try:
        cfg = load_config()
        return a.fn(cfg, a)
    except BookcapError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
