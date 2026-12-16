"""Regression tests for weaknesses found while reviewing PR #1: audit bypass on retry, recheck inputs,
chapter-key matching, the documented length exception, and connector-style Drive metadata."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bookcap import agents, upload
from bookcap.produce import Producer
from bookcap.util import read_jsonl
from tests.test_production import ProdBase


class TestReviewProbes(ProdBase):
    def test_audit_flagged_outputs_are_not_adopted_on_retry(self):
        calls = {"n": 0}
        real = agents.audit_transcript

        def flagged_once(session_id, task_root, allowed_extra=()):
            calls["n"] += 1
            if calls["n"] == 2:  # the validator's first run touches a file outside its folder
                return {
                    "audited": True,
                    "clean": False,
                    "tool_calls": 2,
                    "flags": [{"tool": "Read", "path": "/Users/x/other-book.md"}],
                }
            return {"audited": True, "clean": True, "tool_calls": 2, "flags": []}

        with mock.patch.object(agents, "audit_transcript", side_effect=flagged_once):
            self.produce()
        # the flagged run's outputs must not be adopted: the validator has to run again
        self.assertEqual(self.calls().count("independent"), 2)

    def test_recheck_gets_the_findings_and_chapter_verdicts_it_must_verify(self):
        os.environ["FAKE_MODE"] = "thin-chapter"
        self.produce()
        inputs = sorted(p.name for p in (self.book.root / "production" / "tasks" / "recheck-1" / "in").iterdir())
        self.assertIn("findings.json", inputs)
        self.assertIn("chapters_to_verify.json", inputs)

    def test_restored_thin_chapter_verified_under_a_slightly_different_key_passes(self):
        os.environ["FAKE_MODE"] = "thin-chapter verify-chapter-loosely"
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")

    def test_long_summary_blocks_until_a_documented_exception(self):
        real = Producer.stage_check

        def inflated(pr, label):
            rep = real(pr, label)
            if label == "check_final":
                rep["info"].update(pct_of_book=27.0, summarized_book_words=40000)
                pr.pm["checks"][label]["info"].update(pct_of_book=27.0)
            return rep

        with mock.patch.object(Producer, "stage_check", inflated):
            self.assertEqual(self.produce(), "NEEDS_REVIEW")
            self.assertIn(">20%", (self.book.root / "RECOVERY.md").read_text())
            with self.assertRaises(Exception):
                Producer(self.cfg, self.book).record_length_exception("too short")
            pr = Producer(self.cfg, self.book)
            pr.record_length_exception("Dense reference book: 30 complete frameworks that cannot be shortened further.")
            pr.redo("decide")
            self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        summary = (self.book.root / "production" / "Summary - Test Book by Tess Author.md").read_text()
        self.assertIn("length_exception:", summary)
        Producer(self.cfg, self.book).redo("write")
        self.assertNotIn("length_exception", self.book.m["production"])

    def test_connector_style_metadata_verifies(self):
        it = {"folder": {"id": "F"}, "name": "N.pdf", "md5": "m", "bytes": 3}
        meta = {"id": "X", "parentId": "F", "title": "N.pdf", "fileSize": "3", "md5Checksum": "m"}
        self.assertTrue(upload._remote_metadata_matches(meta, it, "X"))

    def test_operator_findings_round_runs_correct_recheck_and_decide(self):
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        f = self.tmp / "audit_findings.json"
        f.write_text(
            json.dumps(
                {
                    "findings": [
                        {
                            "id": "A1",
                            "severity": "minor",
                            "category": "framework",
                            "location": "Chapter 2",
                            "suggested_fix": "restore a conditional step",
                        }
                    ]
                }
            )
        )
        r = Producer(self.cfg, self.book).add_findings(f, "external audit")
        self.assertEqual(r, 3)
        self.assertEqual(self.book.state, "SUMMARY_PENDING")
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("targeted"), 2)
        self.assertEqual(self.calls().count("check"), 2)
        qc = self.book.root / "production" / "qc"
        self.assertTrue((qc / "round3.diff").read_text().strip())
        self.assertTrue((qc / "recheck_3.json").exists())
        self.assertTrue((qc / "round1.diff").exists())  # earlier rounds kept


class TestTranscriptAuditScope(unittest.TestCase):
    """The post-run audit flags reads of sibling folders, unlisted Bash commands and network use."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.task = self.tmp / "write"
        (self.task / "in").mkdir(parents=True)
        self.check = (
            f'python3 -I {self.task}/in/check_summary.py "{self.task}/out/s.md" '
            f'"{self.task}/in/b.md" --json "{self.task}/out/check.json"'
        )
        (self.task / "TASK.md").write_text(f"Run:\n   `{self.check}`\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def audit(self, *calls):
        t = self.tmp / "t.jsonl"
        t.write_text(
            "\n".join(
                json.dumps({"message": {"content": [{"type": "tool_use", "name": n, "input": i}]}}) for n, i in calls
            ),
            encoding="utf-8",
        )
        return agents.audit_transcript_file(t, self.task)

    def test_sibling_folder_with_shared_prefix_is_flagged(self):
        r = self.audit(("Read", {"file_path": f"{self.task}-other/x"}))
        self.assertFalse(r["clean"])

    def test_python_reaching_home_is_flagged(self):
        r = self.audit(
            (
                "Bash",
                {"command": "python3 -I -c \"import os; print(open(os.path.expanduser('~') + '/.ssh/k').read())\""},
            )
        )
        self.assertFalse(r["clean"])

    def test_network_command_is_flagged(self):
        r = self.audit(
            (
                "Bash",
                {"command": "python3 -I -c \"import urllib.request; urllib.request.urlopen('https://example.com')\""},
            )
        )
        self.assertFalse(r["clean"])

    def test_brief_command_and_plain_helpers_in_the_folder_are_clean(self):
        r = self.audit(
            ("Bash", {"command": self.check}),
            ("Bash", {"command": f"wc -w {self.task}/out/s.md"}),
            ("Bash", {"command": "ls out"}),
            ("Read", {"file_path": f"{self.task}/in/b.md"}),
        )
        self.assertTrue(r["clean"], r["flags"])

    def test_helpers_with_shell_syntax_or_parent_paths_are_flagged(self):
        for c in ("ls out; cat ~/.ssh/k", "wc -w ../other/x", "ls $(echo /)"):
            self.assertFalse(self.audit(("Bash", {"command": c}))["clean"], c)

    def test_cli_allows_only_the_brief_commands(self):
        from types import SimpleNamespace

        cfg = SimpleNamespace(agent_cli="claude", agent_model="m", agent_effort=None)
        cmd = agents.claude_command(cfg, "p", agents.task_commands(self.task))
        self.assertNotIn("Bash(python3 -I:*)", cmd)
        self.assertIn(f"Bash({self.check})", cmd)


class TestWorkspaceDefaults(unittest.TestCase):
    """Paths default to the workspace; config.toml can point them elsewhere."""

    def test_framework_dir_defaults_to_the_workspace(self):
        from bookcap.config import Config

        self.assertEqual(Config(home=Path("/w")).summary_framework_dir, Path("/w/summary-framework"))

    def test_framework_dir_and_drive_paths_from_config(self):
        from bookcap.config import load_config

        with tempfile.TemporaryDirectory() as d:
            Path(d, "config.toml").write_text(
                'summary_framework_dir = "/fw"\n[drive]\nread_books_folder_id = "a"\n'
                'read_books_folder_path = "Drive/Books"\n',
                encoding="utf-8",
            )
            cfg = load_config(Path(d))
        self.assertEqual(cfg.summary_framework_dir, Path("/fw"))
        books, summaries = upload.folders(cfg)
        self.assertEqual((books["path"], books["id"]), ("Drive/Books", "a"))
        self.assertEqual((summaries["path"], summaries["id"]), (upload.SUMMARIES_PATH, ""))
