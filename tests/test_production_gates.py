"""Regression tests for weaknesses found while reviewing PR #1: audit bypass on retry, recheck inputs,
chapter-key matching, the documented length exception, and connector-style Drive metadata."""

import json
import os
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
            if calls["n"] == 2:          # the validator's first run touches a file outside its folder
                return {"audited": True, "clean": False, "tool_calls": 2,
                        "flags": [{"tool": "Read", "path": "/Users/x/other-book.md"}]}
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
        f.write_text(json.dumps({"findings": [{"id": "A1", "severity": "minor", "category": "framework",
                                               "location": "Chapter 2", "suggested_fix": "restore a conditional step"}]}))
        r = Producer(self.cfg, self.book).add_findings(f, "external audit")
        self.assertEqual(r, 3)
        self.assertEqual(self.book.state, "SUMMARY_PENDING")
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("targeted"), 2)
        self.assertEqual(self.calls().count("check"), 2)
        qc = self.book.root / "production" / "qc"
        self.assertTrue((qc / "round3.diff").read_text().strip())
        self.assertTrue((qc / "recheck_3.json").exists())
        self.assertTrue((qc / "round1.diff").exists())          # earlier rounds kept
