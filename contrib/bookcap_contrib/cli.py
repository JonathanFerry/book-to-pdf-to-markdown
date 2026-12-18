"""Commands of the personal library workflow: summary production, approval, Drive upload, the index.

`bin/bookcap produce|approve|upload|upload-plan|index …` runs them (it forwards to this module), and so
does `contrib/bin/bookcap-contrib`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bookcap import library
from bookcap.cli import _verbose_logging
from bookcap.config import load_config
from bookcap.manifest import refuse_if_slimmed
from bookcap.pipeline import Pipeline
from bookcap.util import BookcapError

from . import handoff, upload


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def _plan_report(cfg, b, with_state: bool = False) -> dict:
    items = upload.plan(b, cfg)
    return {
        "uploads_enabled": cfg.uploads_enabled,
        **({"state": b.state} if with_state else {}),
        "plan": items,
        "ledger": list(upload.ledger_state(b).values()),
        "notes": upload.plan_notes(b, cfg, items),
    }


def cmd_upload_plan(cfg, a):
    _print(_plan_report(cfg, library.resolve(cfg, a.book)))
    return 0


def _require_handoff(cfg) -> None:
    if not cfg.summary_handoff:
        raise BookcapError(
            f"the summary hand-off is off: converted books end at PDF_READY. To use the summary workflow, add "
            f"`summary_handoff = true` to {cfg.home / 'config.toml'} and run the book again"
        )


def cmd_summary(cfg, a):
    b = library.resolve(cfg, a.book)
    if a.action == "prepare":
        refuse_if_slimmed(b)  # its handoff would point at the PDF and text in the Trash
        _require_handoff(cfg)
        pl = Pipeline(cfg, b)
        with b.locked():  # it records its files in the book's manifest
            pl.settle_outputs()
            print(handoff.prepare_handoff(pl))
    else:
        if not a.summary:
            raise BookcapError("summary record needs --summary <path to the approved summary>")
        handoff.record_summary(b, Path(a.summary))
        print(f"recorded; book is {b.state}")
    return 0


def cmd_produce(cfg, a):
    from .agents import record_operator_adoption, record_session_usage
    from .produce import Producer, produce

    b = library.resolve(cfg, a.book)
    refuse_if_slimmed(b)  # its source text and PDF are in the Trash
    _require_handoff(cfg)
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
        _print(_plan_report(cfg, b, with_state=True))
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
    p = argparse.ArgumentParser(prog="bookcap", description="Personal library workflow (contrib): summaries and Drive")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="also log fallbacks and skipped optional checks to stderr"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("upload-plan", help="show what would be uploaded to Drive (uploads are off)")
    s.add_argument("book")
    s.set_defaults(fn=cmd_upload_plan)
    _add_production_commands(sub)
    return p


def _add_production_commands(sub) -> None:
    """Summary hand-off and production, approval, Drive upload and the index."""
    s = sub.add_parser("summary", help="the summary hand-off: prepare it, or record an approved summary")
    s.add_argument("action", choices=["prepare", "record"])
    s.add_argument("book")
    s.add_argument("--summary", help="record: the approved summary's file")
    s.set_defaults(fn=cmd_summary)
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
    s = sub.add_parser(
        "upload",
        help="Drive uploads of an approved book: plan | prepare | record (planning and ledger only)",
        description="Plans, prepares and records Drive uploads of an approved book. bookcap transfers nothing "
        "itself: a Drive connector or tool you run does the upload, and `record` logs it in the ledger.",
    )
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
