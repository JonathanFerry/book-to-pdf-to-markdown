"""The release gate: a version is released only from the commit of main that CI passed on."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import bookcap
from tests.helpers import TempWorkspace

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release_gate", ROOT / "tools" / "release_gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

SHA, OTHER = "a" * 40, "b" * 40


def ci_run(**change) -> dict:
    run = {"id": 7, "head_sha": SHA, "event": "push", "head_branch": "main", "status": "completed"}
    return run | {"conclusion": "success", "html_url": "https://example.org/run/7"} | change


def all_jobs(**ended) -> list[dict]:
    return [{"name": n, "conclusion": ended.get(n.replace("-", "_"), "success")} for n in gate.REQUIRED_JOBS]


class Ci(unittest.TestCase):
    def why(self, runs, jobs=None) -> str:
        return " ".join(gate.ci_problems(SHA, runs, jobs or {7: all_jobs()})[0])

    def test_a_passed_run_on_the_commit_itself(self):
        self.assertEqual(self.why([ci_run()]), "")

    def test_no_other_run_counts(self):
        for change in (
            {"head_sha": OTHER},  # the commit before
            {"event": "pull_request"},  # the pull request's own run
            {"head_branch": "qa/other"},
        ):
            with self.subTest(change):
                self.assertIn("has not run", self.why([ci_run(**change)]))
        self.assertIn("has not run", self.why([]))

    def test_unfinished_failed_and_cancelled_runs(self):
        self.assertIn("still in_progress", self.why([ci_run(status="in_progress", conclusion=None)]))
        for end in ("failure", "cancelled", "timed_out", None):
            with self.subTest(end):
                self.assertIn(f"ended as {end}", self.why([ci_run(conclusion=end)]))

    def test_every_job_must_have_passed(self):
        self.assertIn("full-suite", self.why([ci_run()], {7: all_jobs(full_suite="skipped")}))
        self.assertIn("safeguards has not passed (not run)", self.why([ci_run()], {7: all_jobs()[:2]}))

    def test_the_newest_run_decides(self):
        jobs = {7: all_jobs(), 8: all_jobs()}
        self.assertIn("failure", self.why([ci_run(id=8, conclusion="failure"), ci_run()], jobs))
        self.assertEqual(self.why([ci_run(conclusion="failure"), ci_run(id=8)], jobs), "")


class Commit(unittest.TestCase):
    def test_the_checkout_must_be_the_newest_commit_of_main(self):
        self.assertEqual(gate.commit_problems(SHA, SHA, SHA, ""), [])
        self.assertIn("checkout is", gate.commit_problems(SHA, OTHER, SHA, "")[0])
        self.assertIn("main is at", gate.commit_problems(SHA, SHA, OTHER, "")[0])
        self.assertIn("uncommitted", gate.commit_problems(SHA, SHA, SHA, " M bookcap/ocr.py\n")[0])


class Version(TempWorkspace):
    def tree(self, code="1.2.3", cited="1.2.3", logged="1.2.3", date="2026-01-02", body="- A change."):
        (self.tmp / "bookcap").mkdir(exist_ok=True)
        (self.tmp / "bookcap/__init__.py").write_text(f'__version__ = "{code}"\n')
        (self.tmp / "CITATION.cff").write_text(f'cff-version: 1.2.0\nversion: "{cited}"\ndate-released: "2026-01-02"\n')
        (self.tmp / "CHANGELOG.md").write_text(
            f"# Changelog\n\n## v{logged} \u2014 {date}\n\n{body}\n\n## v1.0.0 \u2014 2025-01-01\n\n- Old.\n"
        )
        return gate.version_problems("1.2.3", self.tmp)

    def test_every_file_must_name_the_version(self):
        self.assertEqual(self.tree(), [])
        for change, where in (
            ({"code": "1.2.2"}, "__init__"),
            ({"cited": "1.2.2"}, "CITATION"),
            ({"logged": "1.2.2"}, "CHANGELOG"),
            ({"date": "2026-01-03"}, "dated"),
            ({"body": ""}, "empty"),
        ):
            with self.subTest(where):
                problems = self.tree(**change)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(where, problems[0])
        self.assertTrue(gate.version_problems("v1.2.3", self.tmp))
        self.assertTrue(gate.version_problems("1.2.3; echo", self.tmp))

    def test_this_repository_agrees_with_itself(self):
        self.assertEqual(gate.version_problems(bookcap.__version__), [])


class WholeCommand(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.answers = {
            "/git/ref/heads/main": {"object": {"sha": SHA}},
            "/runs?": {"workflow_runs": [ci_run()]},
            "/runs/7/jobs": {"jobs": all_jobs()},
            "/matching-refs/tags/": [],
        }

    def gate(self) -> tuple[int, str, str]:
        """main() with these answers from GitHub: (exit code, what it said, the release notes)."""

        def fake(*cmd):
            if cmd[0] == "git":
                return SHA if cmd[1] == "rev-parse" else ""
            for part, answer in self.answers.items():
                if part in cmd[2]:
                    return json.dumps(answer)
            raise subprocess.CalledProcessError(1, cmd, stderr="no connection")

        notes = self.tmp / "notes.md"
        said = io.StringIO()
        args = ["--sha", SHA, "--version", bookcap.__version__, "--repo", "o/r", "--notes", str(notes)]
        with mock.patch.object(gate, "run", fake), redirect_stdout(said), redirect_stderr(said):
            code = gate.main(args)
        return code, said.getvalue(), notes.read_text(encoding="utf-8") if notes.exists() else ""

    def test_a_cleared_release_gets_its_notes(self):
        code, said, notes = self.gate()
        self.assertEqual(code, 0, said)
        self.assertIn(f"Released from {SHA}", notes)
        self.assertIn("https://example.org/run/7", notes)
        self.assertNotRegex(notes, r"\]\(docs/")  # a relative link leads nowhere on the release page

    def test_a_refusal_writes_no_notes(self):
        self.answers["/runs?"] = {"workflow_runs": [ci_run(conclusion="cancelled")]}
        self.answers["/matching-refs/tags/"] = [{"ref": f"refs/tags/v{bookcap.__version__}"}]
        code, said, notes = self.gate()
        self.assertEqual((code, notes), (1, ""))
        self.assertIn("cancelled", said)
        self.assertIn("has a tag already", said)

    def test_no_answer_is_a_refusal(self):
        for part in list(self.answers):
            with self.subTest(part):
                kept = self.answers.pop(part)
                code, said, _ = self.gate()
                self.answers[part] = kept
                self.assertEqual(code, 1)
                self.assertIn("could not check everything", said)


class Workflows(unittest.TestCase):
    def setUp(self):
        self.checks = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
        self.release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")

    def test_the_gate_requires_every_job_of_the_checks(self):
        jobs = re.findall(r"^  ([\w-]+):$", self.checks.split("\njobs:\n", 1)[1], re.M)
        self.assertEqual(sorted(jobs), sorted(gate.REQUIRED_JOBS))

    def test_a_newer_push_never_cancels_the_run_of_a_commit_on_main(self):
        self.assertIn("group: checks-${{ github.event_name == 'push' && github.sha || github.ref }}", self.checks)

    def test_the_gate_comes_before_publishing_the_same_commit(self):
        self.assertLess(self.release.index("tools/release_gate.py --sha"), self.release.index("gh release create"))
        self.assertIn('--sha "$GITHUB_SHA"', self.release)
        self.assertIn('--target "$GITHUB_SHA"', self.release)
        self.assertNotIn("continue-on-error", self.release)

    def test_actions_are_pinned_to_commits(self):
        for uses in re.findall(r"uses: (\S+)", self.checks + self.release):
            self.assertRegex(uses, r"@[0-9a-f]{40}$")


class DependencyAudit(unittest.TestCase):
    """An advisory is ignored in CI only for a reason that is checked here."""

    def test_the_one_exception_and_its_reason(self):
        checks = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
        ignored = re.findall(r"--ignore-vuln (\S+)", checks)
        self.assertEqual(ignored, ["GHSA-rr9w-vmjp-9cg9"])  # Pillow's ImageMath, on hostile pixel values
        self.assertIn(ignored[0], (ROOT / "docs/TESTING.md").read_text(encoding="utf-8"))
        me = Path(__file__).resolve()
        for folder in ("bookcap", "contrib", "examples", "scripts", "tests", "tools"):
            for p in (ROOT / folder).rglob("*.py"):
                if p.resolve() != me:
                    self.assertNotIn("ImageMath", p.read_text(encoding="utf-8"), p)


if __name__ == "__main__":
    unittest.main()
