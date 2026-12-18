"""`bookcap` command line. Run `bookcap -h` or see docs/OPERATOR_GUIDE.md."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import platform
import re
import shutil
import sys
from pathlib import Path

from . import hints, library, native, review as review_mod, status as status_mod
from .config import load_config
from .manifest import STAGES, refuse_if_slimmed
from .pipeline import Pipeline
from .queue import Runner, add_batch
from .util import BookcapError, read_json, read_jsonl, rewrite_jsonl


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


UNREAD_HELP = (
    "scanned pages in its script can't be read (a text layer in it is kept without an OCR check); "
    "see Scripts and languages in docs/OPERATOR_GUIDE.md"
)


def cmd_doctor(cfg, a) -> int:
    ok = True
    print(f"workspace: {cfg.home}")
    print(f"  OCR languages: {cfg.ocr_languages} (ocr_languages in config.toml)")
    print(
        f"  summary hand-off: {'on' if cfg.summary_handoff else 'off'}; converted books end at {cfg.end_state} "
        f"(summary_handoff in config.toml)"
    )
    if not native.is_macos():
        print(
            f"  this is {platform.system() or 'not macOS'}: adding, converting and capturing books need macOS (Apple "
            "Vision, PDFKit, textutil); `status`, `show` and the contrib library scripts work here"
        )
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
        from . import ocr as ocr_mod

        for lang in ocr_mod.unsupported_languages(cfg.ocr_languages):
            print(f"  WARN ocr_languages names {lang}, which Apple Vision on this Mac doesn't read: {UNREAD_HELP}")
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
    print("optional (contrib/library/ and contrib/highlights/ scripts only; not needed to convert books):")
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


def _check_pdf(path: str) -> None:
    """Refuse a file that isn't a PDF pikepdf can open (or needs a password) now, not at `run`."""
    import pikepdf

    p = Path(os.path.expanduser(path))
    if not p.is_file():
        return  # library.register reports a missing source
    try:
        with pikepdf.open(p):
            pass
    except pikepdf.PasswordError:
        raise BookcapError(f"{p} needs a password to open; save an unlocked copy and add that") from None
    except (pikepdf.PdfError, OSError) as e:
        raise BookcapError(f"{p} is not a readable PDF ({e})") from None


def cmd_add_pdf(cfg, a):
    _check_pdf(a.path)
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
    import zipfile

    p = Path(os.path.expanduser(a.path))
    if p.is_file() and not zipfile.is_zipfile(p):  # (an unpacked EPUB folder is checked at `run`)
        raise BookcapError(f"{p} is not an EPUB (an EPUB is a zip file)")
    return _register(cfg, {"type": "epub", "path": a.path, "title": a.title, "author": a.author}, {}, None)


def _check_order_file(path: str, folder: str) -> str:
    """The order file's full path, once it is found and names at least one photo in the folder; names that
    match nothing, and photos it leaves out (they go to the end of the book), are printed as warnings."""
    from .routes import photos as photos_route

    f = Path(path).expanduser().resolve()
    entries = photos_route.read_order_file(f)
    src = Path(folder).expanduser()
    if src.is_dir():
        bare = [e.removesuffix("#left").removesuffix("#right") for e in entries]
        unknown, unlisted = photos_route.order_file_mismatch(
            bare, [(p.name, None) for p in photos_route.list_photos(src)]
        )
        if unknown:
            print(f"warning: the order file names photo(s) not in {src}: {', '.join(unknown[:20])}", file=sys.stderr)
        if unlisted:
            print(
                f"warning: photo(s) not in the order file go to the end of the book: {', '.join(unlisted[:20])}",
                file=sys.stderr,
            )
    return str(f)


def cmd_add_photos(cfg, a):
    from .routes import photos as photos_route

    src = Path(os.path.expanduser(a.dir))
    if src.is_dir() and not photos_route.list_photos(src):
        raise BookcapError(f"no photos in {src} (JPEG, HEIC, PNG, TIFF or WebP files)")
    opts = {}
    if a.expected_range:
        from .queue import check_page_range

        check_page_range(a.expected_range, "--expected-range")
        opts["expected_printed_range"] = a.expected_range
    if a.order_file:
        opts["order_file"] = _check_order_file(a.order_file, a.dir)
    return _register(cfg, {"type": "photos", "path": a.dir, "title": a.title, "author": a.author}, opts, None)


def cmd_add_books(cfg, a):
    opts = {"profile": a.profile, "rtl": a.rtl, "start": a.start}
    src = {"type": "apple_books", "title": a.title, "author": a.author}
    if a.window_title:
        src["window_title"] = a.window_title
    from .util import now_iso

    return _register(cfg, src, opts, {"note": a.authorized, "recorded": now_iso()} if a.authorized else None)


def _until_note(cfg, a) -> None:
    """Say so when --until asks for SUMMARY_PENDING with the hand-off off: the books stop at PDF_READY."""
    if getattr(a, "until", None) == "SUMMARY_PENDING" and not cfg.summary_handoff:
        from .pipeline import HANDOFF_OFF_UNTIL

        print(HANDOFF_OFF_UNTIL, file=sys.stderr)


def cmd_run(cfg, a):
    _until_note(cfg, a)
    b = library.resolve(cfg, a.book)
    st = Pipeline(cfg, b).run(until=a.until)
    status_mod.write_status(cfg)
    print(f"{b.book_id}: {st}")
    b.load()
    if not b.slimmed:  # (a slimmed book's notice, printed by the run, says what can be done)
        for line in hints.next_steps(b, st, handoff=cfg.summary_handoff):
            print(f"  {line}")
    return 0 if st in ("PDF_READY", "SUMMARY_PENDING", "READY_FOR_APPROVAL", "APPROVED", "COMPLETE") else 3


def cmd_resume(cfg, a):
    _until_note(cfg, a)
    b = library.resolve(cfg, a.book)
    with b.locked():
        if b.slimmed:
            pass  # left as it is: `run` says why
        elif b.state in ("PAUSED", "FAILED"):
            paused = b.state == "PAUSED"
            b.unstick_stages()
            target = b.leave_hold("operator resumed" if paused else "operator retry after failure")
            if paused:
                print(f"resuming from {target}")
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


def _redo_photo_options(b, a, route, opts: dict) -> None:
    """`redo --order-file` / `--expected-range`: a photo book's reading order, applied by --stage acquire."""
    order_file = getattr(a, "order_file", None)
    rng = getattr(a, "expected_range", None)
    if order_file is None and rng is None:
        return
    given = " and ".join(n for n, v in (("--order-file", order_file), ("--expected-range", rng)) if v is not None)
    if route != "photos":
        raise BookcapError(f"{given} is for a photo book (add-photos)")
    if a.stage != "acquire":
        raise BookcapError(f"{given} changes the photos' order: use it with --stage acquire")
    if rng is not None:
        from .queue import check_page_range

        check_page_range(rng, "--expected-range")
        opts["expected_printed_range"] = rng
    if order_file in ("", "off"):
        opts.pop("order_file", None)
    elif order_file is not None:
        f = Path(order_file).expanduser().resolve()
        if not f.is_file():
            raise BookcapError(f"--order-file: no such file: {f}")
        opts["order_file"] = _check_order_file(str(f), (b.m.get("source") or {}).get("path") or "")


def _redo_options(b, a) -> dict:
    """The book's options with every `redo` option applied, each one checked; nothing is saved here, so an
    option that is refused leaves all of them unsaved."""
    import copy

    opts = copy.deepcopy(b.m.get("options") or {})
    rescan = (b.m.get("source") or {}).get("type") == "pdf" and opts.get("rescan")
    if getattr(a, "clean_scan", False):
        if not rescan:
            raise BookcapError("--clean-scan is for a rescanned PDF (add-pdf --rescan)")
        opts["clean_scan"] = True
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
        opts["swap_pages"] = sw
    if getattr(a, "ocr_passes", None) is not None:
        if a.ocr_passes < 0:
            raise BookcapError("--ocr-passes wants 0 (off) or a number of extra passes")
        if a.ocr_passes:
            opts["ocr_passes"] = a.ocr_passes
        else:
            opts.pop("ocr_passes", None)
    if getattr(a, "reread_suspects", None) is not None:
        words = [w.strip() for w in a.reread_suspects.split(",") if w.strip()]
        if a.reread_suspects.strip().lower() == "off":
            opts.pop("reread_suspects", None)
            opts.pop("reread_words", None)
        else:
            opts["reread_suspects"] = True
            opts["reread_words"] = words
    if getattr(a, "labels_last", None) is not None:
        if a.labels_last == "on":
            opts["labels_last"] = True
        else:
            opts.pop("labels_last", None)
    if getattr(a, "ocr_corrections", None) is not None:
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
    if getattr(a, "handwriting_pages", None) is not None:
        opts["handwriting_pages"] = parse_pages(a.handwriting_pages)
    route = (b.m.get("source") or {}).get("type")
    if getattr(a, "text_layer", None) is not None:
        if route != "pdf" or rescan:
            raise BookcapError("--text-layer is for a PDF added without --rescan (its own text layer)")
        if a.stage != "acquire":
            raise BookcapError("--text-layer is used with --stage acquire")
        if a.text_layer == "check":
            opts.pop("text_layer", None)
        else:
            opts["text_layer"] = a.text_layer
    _redo_photo_options(b, a, route, opts)
    if a.stage == "acquire" and route not in ("pdf", "epub", "photos"):
        # a PDF, EPUB or photo book's acquire only reads its source again: nothing is captured
        raise BookcapError(
            f"redo never re-captures: use `bookcap recapture {b.book_id} --from N` to capture again from "
            "screen N (it keeps the committed screens before it)"
        )
    return opts


def cmd_redo(cfg, a):
    _until_note(cfg, a)
    b = library.resolve(cfg, a.book)
    with b.locked():
        refuse_if_slimmed(b)
        opts = _redo_options(b, a)  # every option checked before any is saved
        if opts != (b.m.get("options") or {}):
            b.m["options"] = opts
            b.save()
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
    print(f"report: {b.root / 'qa' / 'report.json'}")
    if out:
        print(f"review: {out}")
    elif r["flagged"]:
        print(f"to look at the flagged pages side by side: `bin/bookcap qa {b.book_id} --out review.html`")
    return 0


def cmd_regress(cfg, a):
    """Rebuild the reviewed books from their saved screens and compare with the answer key."""
    from . import regress

    reg = cfg.home / "regression"
    if a.set:
        reg.mkdir(parents=True, exist_ok=True)
        ids = [library.resolve(cfg, x).book_id for x in a.set]
        regress.refuse_slimmed(cfg, ids)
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
        refuse_if_slimmed(b)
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
        refuse_if_slimmed(b)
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
        refuse_if_slimmed(b)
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
    _until_note(cfg, a)
    b = library.resolve(cfg, a.book)
    with b.locked():
        refuse_if_slimmed(b)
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
    captured pages are not changed. Rebuild with `bin/bookcap redo BOOK --stage pdf`."""
    import datetime

    b = library.resolve(cfg, a.book)
    with b.locked():
        refuse_if_slimmed(b)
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
    print(f"now rebuild: bin/bookcap redo {b.book_id} --stage pdf")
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
    _until_note(cfg, a)
    # stdout carries the JSON report only, so it can be piped to a JSON reader: the run's log (printed) and
    # anything else printed while it runs go to stderr
    with contextlib.redirect_stdout(sys.stderr):
        rep = Runner(cfg, until=a.until).run(bt["books"], approved=stored or a.approve)
    _print(rep)
    # exit codes: 0 every book is where it was asked to go (or was already done); 1 at least one book
    # needs you (PAUSED, NEEDS_REVIEW, FAILED, SKIPPED or not started); 2 an error stopped the batch
    if rep["needs_attention"]:
        print(f"{len(rep['needs_attention'])} book(s) need attention:", file=sys.stderr)
        for bid in rep["needs_attention"]:
            book = library.resolve(cfg, bid)
            print(f"{bid}: {rep['outcome'][bid]}", file=sys.stderr)
            busy = (rep.get("busy") or {}).get(bid, "")
            for line in hints.next_steps(
                book, rep["outcome"][bid], batch=a.name, handoff=cfg.summary_handoff, busy=busy
            ):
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

    rows = scorecard.run(cfg.books_dir, Path(a.out), a.books or None, workers=a.workers)
    md = Path(a.out) / "SCORECARD.md"
    if not rows:
        # only Apple Books captures carry the reader's page text; "0 of 0 scored books pass" said nothing
        print(f"{scorecard.NONE_SCORED}: only Apple Books captures can be scored; see {md}")
        return 0
    m = re.search(r"\*\*(\d+ of \d+) scored books pass", md.read_text())
    print(f"{m.group(1) if m else '?'} scored books pass; see {md}")
    return 0


# ---------------------------------------------------------------- production (summary-framework 3.2)
def cmd_meta(cfg, a):
    """Record bibliographic/reading metadata (from the copyright page and the Book List); regenerates the source text."""
    b = library.resolve(cfg, a.book)
    allowed = {"published", "edition", "isbn", "category", "read", "form"}
    with b.locked():
        refuse_if_slimmed(b)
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
    refuse_if_slimmed(b)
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
    then = f" and `bin/bookcap produce {b.book_id}`" if cfg.summary_handoff else ""
    print(f"structure override recorded; rerun `bin/bookcap run {b.book_id}`{then}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """The command line: one helper per group of related commands, in the order `--help` lists them."""
    from . import __version__

    p = argparse.ArgumentParser(prog="bookcap", description="Reliable, resumable book capture → searchable PDF")
    p.add_argument("--version", action="version", version=f"bookcap {__version__}")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="also log fallbacks and skipped optional checks to stderr"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    _add_setup_and_source_commands(sub)
    _add_processing_commands(sub)
    _add_status_and_queue_commands(sub)
    _add_library_commands(sub)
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
        s.add_argument(
            "--until",
            choices=["PDF_READY", "SUMMARY_PENDING"],
            help="stop at this state (default PDF_READY; SUMMARY_PENDING with summary_handoff = true in config.toml)",
        )
        s.set_defaults(fn=fn)
    s = sub.add_parser("redo", help="re-run a stage and those after it (never re-captures)")
    s.add_argument("book")
    s.add_argument("--stage", required=True, choices=[x for x in STAGES if x != "summary"])
    s.add_argument("--until")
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
    s.add_argument(
        "--text-layer",
        choices=["check", "keep", "replace"],
        help="a PDF's own text layer: keep it whatever the OCR check says, replace it with OCR of the pages, "
        "or check it (the default; use with --stage acquire)",
    )
    s.add_argument(
        "--order-file",
        metavar="FILE",
        help="a photo book: its reading order, one photo name per line (#left/#right for spread halves; "
        "'off' goes back to printed page numbers; use with --stage acquire)",
    )
    s.add_argument(
        "--expected-range",
        nargs=2,
        type=int,
        metavar=("FIRST", "LAST"),
        help="a photo book: the printed page range the photos must cover (use with --stage acquire)",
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
    s.add_argument("--until")
    s.set_defaults(fn=cmd_rebuild_pages)
    s = sub.add_parser("redo-page", help="re-OCR one page and rebuild downstream")
    s.add_argument("book")
    s.add_argument("page", type=int)
    s.add_argument("--until")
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
    s.add_argument("--until")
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
    s.add_argument("--until")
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
    """Metadata and chapter structure."""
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


def _add_check_commands(sub) -> None:
    """Checks on finished PDFs."""
    s = sub.add_parser("qa", help="check every page of a built book; write a review file of flagged pages")
    s.add_argument("book")
    s.add_argument("--out", help="also write an HTML review page of the flagged pages to this file")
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


# Commands of the personal library workflow, in contrib/ (bin/bookcap forwards them there).
CONTRIB_COMMANDS = ("upload-plan", "summary", "produce", "approve", "upload", "index")
CAPTURE_COMMANDS = ("add-books", "books-queue", "recapture")  # Apple Books capture: macOS only
# Converting a PDF, EPUB or photos needs macOS too (Apple Vision OCR, PDFKit, textutil): refused up front
# rather than registering a book that can only fail.
CONVERT_COMMANDS = ("add-pdf", "add-epub", "add-photos", "run", "resume", "redo", "redo-page", "rebuild-pages")
CONVERT_BATCH_COMMANDS = ("add", "run")


def startup_problem(command: str | None, batch_command: str | None = None) -> str | None:
    """Why `command` cannot run here at all, checked before anything is read or written; else None."""
    if not native.SRC.exists():
        return (
            "bookcap is installed without its repository checkout (a plain `pip install .`), so it can't find its "
            "native helper or workspace. Run it from a checkout: `bin/bookcap`, or `pip install -e <checkout>`."
        )
    if command in CAPTURE_COMMANDS and not native.is_macos():
        return (
            f"Apple Books capture requires macOS (this is {platform.system() or 'another system'}): "
            f"`{command}` can't run here."
        )
    converts = command in CONVERT_COMMANDS or (command == "batch" and batch_command in CONVERT_BATCH_COMMANDS)
    if converts and not native.is_macos():
        name = f"batch {batch_command}" if command == "batch" else command
        return (
            f"converting books requires macOS (Apple Vision OCR, PDFKit, textutil; this is "
            f"{platform.system() or 'another system'}): `{name}` can't run here. `status`, `show` and the contrib "
            "library scripts work here."
        )
    return None


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if args and args[0] in CONTRIB_COMMANDS:
        print(
            f"`{args[0]}` is part of the contrib workflow: run it as `bin/bookcap {args[0]} …` from the repository",
            file=sys.stderr,
        )
        return 2
    p = build_parser()
    a = p.parse_args(argv)
    problem = startup_problem(a.cmd, getattr(a, "bcmd", None))
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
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
