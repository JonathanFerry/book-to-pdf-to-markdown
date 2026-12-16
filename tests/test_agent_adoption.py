"""Agent outputs are adopted only with evidence tied to them: a clean transcript audit
recorded with the outputs' digests, or the operator's explicit decision. Uses the fake CLI in prodfix."""

import json
import os

from bookcap.util import BookcapError, read_jsonl
from bookcap_contrib import agents
from bookcap_contrib.cli import main
from tests.test_production import ProdBase


class AgentAdoption(ProdBase):
    def ledger(self):
        return read_jsonl(self.book.root / "production" / "costs.jsonl")

    def test_clean_cli_runs_record_their_outputs(self):
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        for r in self.ledger():
            self.assertTrue(r["audit"]["audited"] and r["audit"]["clean"], r)
            self.assertTrue(r["outputs"], r)

    def test_cli_run_without_a_transcript_stops_for_review(self):
        os.environ["FAKE_MODE"] = "no-transcript"
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        self.assertIn("transcript was not audited", (self.book.root / "RECOVERY.md").read_text())
        self.assertEqual(self.calls(), ["write"])  # nothing after the unaudited stage ran

    def test_out_of_scope_read_quarantines_and_never_adopts(self):
        os.environ["FAKE_MODE"] = "out-of-scope"
        st = self.produce()
        self.assertNotEqual(st, "READY_FOR_APPROVAL")
        task = self.book.root / "production" / "tasks" / "write"
        self.assertTrue(list(task.glob("out.rejected-*")))

    def test_outputs_edited_after_their_audit_are_not_adopted(self):
        self.assertEqual(self.produce(until="write"), "WRITTEN")
        from bookcap_contrib.produce import Producer

        pr = Producer(self.cfg, self.book, "cli")
        pr.st("write")["status"] = "interrupted"  # as if the process died after the agent's audit
        self.book.save()
        out = self.book.root / "production" / "tasks" / "write" / "out" / "analysis.md"
        out.write_text(out.read_text() + "\nadded later\n")
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        self.assertIn("changed after their audit", (self.book.root / "RECOVERY.md").read_text())

    def test_a_transcript_with_no_tool_calls_is_not_evidence(self):
        task = agents.Task("write", self.tmp / "t", "write", {}, {}, ["a.txt"])
        (task.out_dir).mkdir(parents=True)
        (task.out_dir / "a.txt").write_text("x")
        empty = self.tmp / "empty.jsonl"
        empty.write_text("")
        ledger = self.tmp / "costs.jsonl"
        agents.record_session_usage(ledger, "write", 0, 0, "", empty, task.root)
        ok, why = agents.adoption_evidence(ledger, task)
        self.assertFalse(ok)
        self.assertIn("no tool calls", why)

    def test_operator_adoption_needs_a_reason_and_outputs(self):
        with self.assertRaises(BookcapError):
            agents.record_operator_adoption(self.tmp / "c.jsonl", "write", self.tmp / "t", "short")
        with self.assertRaises(BookcapError):
            agents.record_operator_adoption(self.tmp / "c.jsonl", "write", self.tmp / "t", "a long enough reason here")

    def test_session_transcript_releases_the_hold(self):
        os.environ["FAKE_MODE"] = "no-transcript"
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        os.environ["FAKE_MODE"] = ""
        # the operator found the transcript of that run elsewhere; here: a clean one written for the test
        task = self.book.root / "production" / "tasks" / "write"
        tr = self.tmp / "write.jsonl"
        tr.write_text(
            json.dumps(
                {
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "name": "Write",
                                "input": {"file_path": str(task / "out" / "analysis.md")},
                            }
                        ]
                    }
                }
            )
            + "\n"
        )
        self.assertEqual(
            main(["produce", self.book.book_id, "--record-usage", "write", "10", "1", "--transcript", str(tr)]), 0
        )
        self.book.load()
        self.assertEqual(self.book.state, "SUMMARY_PENDING")
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("write"), 1)
