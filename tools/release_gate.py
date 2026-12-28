#!/usr/bin/env python3
"""Release gate: may this commit be released? Run by .github/workflows/release.yml before it publishes.

Usage:
  python3 -I tools/release_gate.py --sha FULL_SHA --version X.Y.Z --repo OWNER/NAME [--notes FILE]

Refuses (exit 1, with every reason) unless all of these hold:
1. the checkout is that commit, unchanged, and it is what main points at now;
2. the `checks` workflow ran on that exact commit after it reached main (a push run, not the pull request's:
   that one tested a different commit), and the run and each job in REQUIRED_JOBS succeeded;
3. bookcap/__init__.py, CITATION.cff and the newest CHANGELOG.md entry all name the version, and the changelog
   and the citation agree on the date;
4. the version has no tag or release yet.

--notes writes the changelog entry, plus a link to the run that passed, as the release notes.
Standard library only; reads GitHub through the `gh` command. It publishes nothing itself.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = "checks.yml"
# Every job of the workflow (tests/test_release_gate.py compares the two), so none can be dropped unnoticed.
REQUIRED_JOBS = ("checks", "full-suite", "safeguards")


def ci_problems(sha: str, runs: list[dict], jobs: dict[int, list[dict]]) -> tuple[list[str], str]:
    """Why CI does not clear `sha`, and the address of the run that decides. `runs`: the workflow's runs as GitHub's
    API gives them; `jobs`: each run's jobs, by run id."""
    mine = [r for r in runs if r.get("head_sha") == sha and r.get("event") == "push" and r.get("head_branch") == "main"]
    if not mine:
        return [f"CI has not run on {sha[:7]} on main (a pull request's run tests another commit)"], ""
    run = max(mine, key=lambda r: r["id"])  # one run per commit; if there are more, the newest decides
    url = run.get("html_url", "")
    if run.get("status") != "completed":
        return [f"CI is still {run.get('status')} on {sha[:7]}: {url}"], url
    out = []
    if run.get("conclusion") != "success":
        out.append(f"CI ended as {run.get('conclusion')} on {sha[:7]}: {url}")
    ended = {j["name"]: j.get("conclusion") for j in jobs.get(run["id"], [])}
    for name in REQUIRED_JOBS:
        if ended.get(name) != "success":
            out.append(f"the job {name} has not passed ({ended.get(name) or 'not run'}): {url}")
    return out, url


def changelog_entry(text: str) -> tuple[str, str, str]:
    """(version, date, body) of the newest entry."""
    parts = re.split(r"^## v(\S+) \u2014 (\d{4}-\d\d-\d\d)[ \t]*$", text, flags=re.M)
    if len(parts) < 4:
        return "", "", ""
    return parts[1], parts[2], parts[3].strip()


def version_problems(version: str, root: Path = REPO) -> list[str]:
    out = []
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return [f"{version!r} is not a version number like 1.2.3"]
    init = (root / "bookcap" / "__init__.py").read_text(encoding="utf-8")
    cff = (root / "CITATION.cff").read_text(encoding="utf-8")
    logged, date, body = changelog_entry((root / "CHANGELOG.md").read_text(encoding="utf-8"))

    def field(pattern: str, text: str) -> str:
        m = re.search(pattern, text, re.M)
        return m.group(1) if m else ""

    for where, got in (
        ("bookcap/__init__.py", field(r'^__version__ = "([^"]+)"', init)),
        ("CITATION.cff", field(r'^version: "?([^"\s]+)', cff)),
        ("the newest CHANGELOG.md entry", logged),
    ):
        if got != version:
            out.append(f"{where} says {got or 'nothing'}, not {version}")
    cited = field(r'^date-released: "?([^"\s]+)', cff)
    if cited != date:
        out.append(f"CITATION.cff is dated {cited or 'nothing'}, the changelog entry {date or 'nothing'}")
    if logged == version and not body:
        out.append("the changelog entry is empty")
    return out


def commit_problems(sha: str, head: str, main_tip: str, changed: str) -> list[str]:
    out = []
    if head != sha:
        out.append(f"the checkout is {head[:7]}, not {sha[:7]}")
    if main_tip != sha:
        out.append(f"main is at {main_tip[:7]}, not {sha[:7]}: release the newest commit")
    if changed.strip():
        out.append("the checkout has uncommitted changes")
    return out


def run(*cmd: str) -> str:
    return subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()


def api(path: str) -> dict:
    return json.loads(run("gh", "api", path))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="May this commit be released?")
    ap.add_argument("--sha", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--notes", type=Path)
    a = ap.parse_args(argv)
    try:
        base = f"repos/{a.repo}"
        problems = commit_problems(
            a.sha,
            run("git", "rev-parse", "HEAD"),
            api(f"{base}/git/ref/heads/main")["object"]["sha"],
            run("git", "status", "--porcelain", "--untracked-files=no"),
        )
        runs = api(f"{base}/actions/workflows/{WORKFLOW}/runs?head_sha={a.sha}&per_page=100")["workflow_runs"]
        jobs = {r["id"]: api(f"{base}/actions/runs/{r['id']}/jobs?per_page=100")["jobs"] for r in runs}
        ci, url = ci_problems(a.sha, runs, jobs)
        problems += ci + version_problems(a.version)
        # (an answer that lists, so "not there" can't be confused with a failed request)
        tags = json.loads(run("gh", "api", f"{base}/git/matching-refs/tags/v{a.version}"))
        if any(t["ref"] == f"refs/tags/v{a.version}" for t in tags):
            problems.append(f"v{a.version} has a tag already")
    except (subprocess.CalledProcessError, KeyError, ValueError) as e:
        detail = (getattr(e, "stderr", "") or str(e)).strip()
        problems = [f"could not check everything, so nothing is released: {detail[:300]}"]
    if problems:
        print(f"release gate: v{a.version} is refused:", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        return 1
    if a.notes:
        body = changelog_entry((REPO / "CHANGELOG.md").read_text(encoding="utf-8"))[2]
        # links in the changelog are relative to the repository
        body = re.sub(r"\]\((?!https?:|#)([^)]+)\)", rf"](https://github.com/{a.repo}/blob/v{a.version}/\1)", body)
        a.notes.write_text(f"{body}\n\nReleased from {a.sha} after [CI passed on it]({url}).\n", encoding="utf-8")
    print(f"release gate: v{a.version} may be released from {a.sha[:7]} ({url})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
