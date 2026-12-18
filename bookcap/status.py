"""Human-readable and machine-readable status of every book in the workspace.

Written after every batch step to <workspace>/status.json and status.md, so
progress can be checked at any time without watching a terminal.
"""

from __future__ import annotations

from . import library
from .config import Config
from .util import atomic_write_json, atomic_write_text, now_iso, read_json, read_jsonl


def book_status(b) -> dict:
    m = b.m
    stage = next((n for n, s in m["stages"].items() if s.get("status") == "running"), None)
    if stage is None:
        stage = next((n for n, s in m["stages"].items() if s.get("status") != "done"), "done")
        if stage == "summary" and m["state"] == "PDF_READY":
            # every stage of the run is done; the summary is not run with the hand-off off (or --until PDF_READY)
            stage = "done"
    blocking = (m.get("validation") or {}).get("blocking") or []
    if m["state"] == "NEEDS_REVIEW" and any("text_layer_figure_pages" in x for x in blocking):
        # held for a decision about the PDF's own text layer, which `redo --stage acquire --text-layer
        # keep|replace` makes: not at the next stage, which hasn't run
        stage = "acquire"
    progress = {}
    if m["source"]["type"] in ("apple_books", "sim"):
        progress["screens_committed"] = len(read_jsonl(b.captures_journal))
    pages = read_json(b.root / "pages.json")
    if pages:
        progress["pages"] = len(pages["pages"])
    v = m.get("validation", {})
    holds = None
    if m["state"] == "PAUSED":
        holds = (m.get("recovery") or {}).get("reason")
    elif m["state"] == "NEEDS_REVIEW":
        holds = ((m.get("production") or {}).get("hold") or {}).get("reason") or "; ".join(v.get("blocking", [])[:3])
    elif m["state"] == "READY_FOR_APPROVAL":
        holds = "operator approval (production/REVIEW.md)"
    elif m["state"] in ("FAILED", "SKIPPED"):
        holds = m["failures"][-1]["error"] if m["failures"] else m["state_history"][-1].get("reason")
    return {
        "book_id": b.book_id,
        "title": m["source"].get("title"),
        "route": m["source"]["type"],
        "state": m["state"],
        "stage": stage,
        "progress": progress,
        "retries": len(m.get("retries", [])),
        "errors": [f["error"] for f in m.get("failures", [])][-3:],
        "awaiting": holds,
        "recovery_file": str(b.root / "RECOVERY.md") if m["state"] == "PAUSED" else None,
        "qc": {
            "completeness": v.get("completeness"),
            "decision": v.get("status"),
            "pdf_verified": (m.get("pdf", {}).get("verify") or {}).get("ok"),
            "review_queue_items": v.get("review_queue"),
            "suspects": len(m.get("suspects", [])),
        },
        "production": {k: v.get("status") for k, v in (m.get("production") or {}).get("stages", {}).items()} or None,
        "awaiting_agent": ((m.get("production") or {}).get("awaiting") or {}).get("stage")
        if m["state"] == "SUMMARY_PENDING"
        else None,
        "resources": m.get("resources"),
        "artifacts": {k: a["path"] for k, a in m.get("artifacts", {}).items()},
        "updated": m.get("updated"),
    }


def collect(cfg: Config) -> dict:
    books = [book_status(b) for b in library.all_books(cfg)]
    counts: dict[str, int] = {}
    for s in books:
        counts[s["state"]] = counts.get(s["state"], 0) + 1
    res = {
        "generated": now_iso(),
        "workspace": str(cfg.home),
        "counts": counts,
        "books": books,
        "totals": {
            "elapsed_s": round(sum((s["resources"] or {}).get("elapsed_s", 0) for s in books), 1),
            "cpu_s": round(sum((s["resources"] or {}).get("cpu_s", 0) for s in books), 1),
            "disk_bytes": sum((s["resources"] or {}).get("disk_bytes", 0) for s in books),
            "ai_tokens_est_queued": sum((s["resources"] or {}).get("ai_tokens_est_queue", 0) for s in books),
        },
    }
    return res


def render_md(st: dict) -> str:
    lines = [f"# Book capture status — {st['generated']}", "", "| State | Count |", "|---|---|"]
    for k, v in sorted(st["counts"].items()):
        lines.append(f"| {k} | {v} |")
    lines += [
        "",
        "| Book | Route | State | Stage | Progress | Completeness | PDF ok | Needs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for b in st["books"]:
        prog = ", ".join(f"{k} {v}" for k, v in b["progress"].items())
        stage = (
            b["stage"]
            if b["state"] not in ("SUMMARY_PENDING", "READY_FOR_APPROVAL", "APPROVED") or not b.get("production")
            else next((f"produce:{k}" for k, v in b["production"].items() if v != "done"), "produce:done")
            + (f" (awaiting agent: {b['awaiting_agent']})" if b.get("awaiting_agent") else "")
        )
        lines.append(
            f"| {b['title'] or b['book_id']} | {b['route']} | **{b['state']}** | {stage} | {prog} | "
            f"{b['qc']['completeness'] or ''} | {b['qc']['pdf_verified'] if b['qc']['pdf_verified'] is not None else ''} | "
            f"{(b['awaiting'] or '')[:120]} |"
        )
    t = st["totals"]
    lines += [
        "",
        f"Totals: {t['elapsed_s'] / 60:.1f} min elapsed, {t['cpu_s'] / 60:.1f} min CPU, "
        f"{t['disk_bytes'] / 1e9:.2f} GB on disk, ~{t['ai_tokens_est_queued']:,} review tokens queued (not spent).",
        "",
    ]
    waiting = [b for b in st["books"] if b["state"] in ("PAUSED", "NEEDS_REVIEW", "FAILED", "READY_FOR_APPROVAL")]
    if waiting:
        lines += ["## Waiting for you", ""]
        for b in waiting:
            lines.append(
                f"- **{b['title']}** ({b['state']}): {b['awaiting']}"
                + (f" — see `{b['recovery_file']}`" if b["recovery_file"] else "")
            )
    return "\n".join(lines) + "\n"


def write_status(cfg: Config) -> dict:
    st = collect(cfg)
    atomic_write_json(cfg.home / "status.json", st)
    atomic_write_text(cfg.home / "status.md", render_md(st))
    return st
