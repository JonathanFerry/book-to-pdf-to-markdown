"""Multimodal review queue (upstream's ocr-reader re-read, made safe and budgeted).

Validation turns uncertain regions into tasks: low-confidence lines, near-empty
OCR on inked pages, figures, tables and formulas. Each task has a crop image
and an estimated token cost. Tasks are processed by the `page-reviewer` agent
(`examples/page-reviewer.md`, installed as `.claude/agents/page-reviewer.md`) inside Claude Code; no API key is needed and
nothing runs automatically.

Import guardrails (`import_results`):
* a transcription may only replace low-confidence text; where Vision was
  confident, the reviewer's words must agree (token agreement ≥ 0.6) or the
  result is rejected;
* `[illegible]` is the only allowed stand-in for unreadable words; a result
  may never be longer than ~1.6× the region's OCR text unless Vision found
  (almost) nothing;
* figure/table descriptions are stored as descriptions, never as page text.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from .util import BookcapError, append_jsonl, atomic_write_json, read_json, read_jsonl, words

IMAGE_TOKENS_DIV = 750  # Claude vision: tokens ≈ width × height / 750
OUTPUT_TOKENS = 400
PROMPT_TOKENS = 350


def _crop(src: Path, box, out: Path, scale: tuple[float, float], pad: float = 12) -> tuple[int, int]:
    with Image.open(src) as im:
        sx, sy = scale
        x, y, w, h = box
        ln, t = max(0, int((x - pad) * sx)), max(0, int((y - pad) * sy))
        r, b = min(im.width, int((x + w + pad) * sx)), min(im.height, int((y + h + pad) * sy))
        c = im.crop((ln, t, r, b))
        c.thumbnail((1568, 1568))
        out.parent.mkdir(parents=True, exist_ok=True)
        c.convert("RGB").save(out, format="PNG")
        return c.width, c.height


def build_review_queue(pl, ana: dict) -> dict:
    b = pl.book
    idx = pl.pages_index()
    tasks: list[dict] = []
    crops = b.review_dir / "crops"
    by_index = {e["index"]: e for e in idx["pages"]}
    for p in ana["pages"]:
        e = by_index.get(p["page"])
        if not e:
            continue
        img = e.get("image") or e.get("analysis_image")
        ocr = pl.ocr_for(e)
        if not img or not ocr:
            continue
        src = pl.absp(img)
        with Image.open(src) as im:
            scale = (im.width / float(ocr["width"]), im.height / float(ocr["height"]))
        for f in p["flags"]:
            kind = f["kind"]
            if kind in ("low_confidence_lines", "possible_misread", "possible_dropcap"):
                for li in f.get("lines", [])[:20]:
                    line = ocr["lines"][li]
                    tid = f"p{p['page']:04d}-l{li:03d}"
                    out = crops / f"{tid}.png"
                    w, h = _crop(src, line["box"], out, scale)
                    if any(t["id"] == tid for t in tasks):
                        continue
                    tasks.append(
                        {
                            "id": tid,
                            "page": p["page"],
                            "kind": "transcribe_line",
                            "line": li,
                            "reason": kind,
                            "hint": f.get("detail") if kind != "low_confidence_lines" else None,
                            "ocr_text": line["text"],
                            "confidence": line.get("confidence", 1.0),
                            "crop": str(out),
                            "est_tokens": w * h // IMAGE_TOKENS_DIV + OUTPUT_TOKENS + PROMPT_TOKENS,
                        }
                    )
            elif kind == "figure" and p["page"] == 1 and b.m.get("cover"):
                continue  # the cover: its title and author are read from its OCR instead
            elif kind in (
                "figure",
                "table_suspect",
                "math_suspect",
                "near_empty_ocr",
                "ink_without_text",
                "low_confidence_page",
            ):
                box = f.get("bbox") or [0, 0, float(ocr["width"]), float(ocr["height"])]
                tid = f"p{p['page']:04d}-{kind}-{len([t for t in tasks if t['page'] == p['page']])}"
                out = crops / f"{tid}.png"
                w, h = _crop(src, box, out, scale, pad=4)
                tasks.append(
                    {
                        "id": tid,
                        "page": p["page"],
                        "kind": "describe_visual"
                        if kind in ("figure", "table_suspect", "math_suspect")
                        else "transcribe_page",
                        "reason": kind,
                        "ocr_text": "\n".join(ln["text"] for ln in ocr["lines"])[:4000],
                        "crop": str(out),
                        "est_tokens": w * h // IMAGE_TOKENS_DIV + OUTPUT_TOKENS * 2 + PROMPT_TOKENS,
                    }
                )
    total = sum(t["est_tokens"] for t in tasks)
    budget = pl.cfg.limits.ai_token_budget_per_book
    atomic_write_json(
        b.review_dir / "tasks.json",
        {"tasks": tasks, "est_tokens": total, "budget": budget, "within_budget": total <= budget},
    )
    b.m["resources"]["ai_tokens_est_queue"] = total
    return {
        "items": len(tasks),
        "est_tokens": total,
        "within_budget": total <= budget,
        "by_kind": {k: sum(1 for t in tasks if t["kind"] == k) for k in {t["kind"] for t in tasks}},
    }


def batches(book, size: int = 25, max_tokens: int | None = None) -> list[list[dict]]:
    q = read_json(book.review_dir / "tasks.json") or {"tasks": []}
    done = {r["id"] for r in read_jsonl(book.review_dir / "results.jsonl")}
    todo = [t for t in q["tasks"] if t["id"] not in done]
    if max_tokens is not None:
        acc, keep = 0, []
        for t in todo:
            if acc + t["est_tokens"] > max_tokens:
                break
            acc += t["est_tokens"]
            keep.append(t)
        todo = keep
    return [todo[i : i + size] for i in range(0, len(todo), size)]


def _tokens(s: str) -> list[str]:
    return words(s.replace("’", "'").replace("'", ""), cjk_pairs=True)


def check_result(task: dict, result: dict) -> tuple[bool, str]:
    if task["kind"] in ("transcribe_line", "transcribe_page"):
        text = result.get("text", "")
        if not isinstance(text, str):
            return False, "text missing"
        stripped = text.replace("[illegible]", "")
        o = _tokens(task.get("ocr_text", ""))
        r = _tokens(stripped)
        if len(o) >= 4:
            if len(r) > 1.6 * len(o) + 3:
                return False, "reviewer text much longer than the region's OCR: possible invention"
            common = len(set(o) & set(r)) / max(1, len(set(o)))
            if task.get("confidence", 0) >= 0.3 and common < 0.6:
                return False, f"reviewer text agrees with OCR on only {common:.0%} of words"
        return True, "ok"
    if task["kind"] == "describe_visual":
        if not result.get("description"):
            return False, "description missing"
        return True, "ok"
    return False, "unknown task kind"


def import_results(book, results: list[dict], reviewer: str = "claude-agent") -> dict:
    q = read_json(book.review_dir / "tasks.json")
    if not q:
        raise BookcapError("no review queue for this book")
    tasks = {t["id"]: t for t in q["tasks"]}
    accepted = rejected = 0
    for r in results:
        t = tasks.get(r.get("id"))
        if not t:
            rejected += 1
            continue
        ok, why = check_result(t, r)
        rec = {
            "id": t["id"],
            "page": t["page"],
            "kind": t["kind"],
            "accepted": ok,
            "why": why,
            "reviewer": reviewer,
            **{k: v for k, v in r.items() if k in ("text", "description", "confidence", "illegible")},
        }
        append_jsonl(book.review_dir / "results.jsonl", rec)
        accepted += ok
        rejected += not ok
        book.event("review_result", id=t["id"], accepted=ok, why=why)
    return {"accepted": accepted, "rejected": rejected}
