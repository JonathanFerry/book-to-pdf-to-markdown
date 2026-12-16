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
        empty = self.tmp / "empty.jsonl"  # the task's run (it ran in the task folder), but it did nothing
        empty.write_text(json.dumps({"type": "user", "cwd": str(task.root), "message": {"content": "go"}}) + "\n")
        ledger = self.tmp / "costs.jsonl"
        agents.record_session_usage(ledger, "write", 0, 0, "", empty, task.root)
        ok, why = agents.adoption_evidence(ledger, task)
        self.assertFalse(ok)
        self.assertIn("no tool calls", why)

    # --- the session runner's transcript must be this task's run --------------------------------------------
    def session_task(self):
        fields = dict.fromkeys(("title", "author", "source_name", "summary_name", "band", "form_note"), "x")
        task = agents.Task("write", self.tmp / "tasks" / "write", "write", fields, {}, ["summary.md"])
        task.prepare()
        (task.out_dir / "summary.md").write_text("the summary\n")
        return task

    def transcript(self, name, *uses, cwd=None, prompt=None):
        lines = []
        if prompt is not None:
            lines.append({"type": "user", "cwd": cwd or "/elsewhere", "message": {"role": "user", "content": prompt}})
        for u in uses:
            lines.append({"type": "assistant", "cwd": cwd or "/elsewhere", "message": {"content": [u]}})
        tr = self.tmp / name
        tr.write_text("".join(json.dumps(x) + "\n" for x in lines))
        return tr

    @staticmethod
    def write(p):
        return {"type": "tool_use", "name": "Write", "input": {"file_path": str(p)}}

    def test_unrelated_session_transcript_is_refused(self):
        task, ledger = self.session_task(), self.tmp / "costs.jsonl"
        tr = self.transcript("other.jsonl", {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}})
        with self.assertRaisesRegex(BookcapError, "not this task's run"):
            agents.record_session_usage(ledger, "write", 1, 1.0, transcript=tr, task_root=task.root)
        self.assertFalse(agents.adoption_evidence(ledger, task)[0])

    def test_session_transcript_that_never_wrote_the_outputs_is_not_evidence(self):
        task, ledger = self.session_task(), self.tmp / "costs.jsonl"
        tr = self.transcript(
            "ls.jsonl", {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}, cwd=str(task.root)
        )
        agents.record_session_usage(ledger, "write", 1, 1.0, transcript=tr, task_root=task.root)
        ok, why = agents.adoption_evidence(ledger, task)
        self.assertFalse(ok)
        self.assertIn("never wrote summary.md", why)

    def test_session_transcript_given_the_task_prompt_is_evidence(self):
        task, ledger = self.session_task(), self.tmp / "costs.jsonl"
        tr = self.transcript(
            "agent.jsonl", self.write(task.out_dir / "summary.md"), prompt=task.prompt_file.read_text()
        )
        agents.record_session_usage(ledger, "write", 1, 1.0, transcript=tr, task_root=task.root)
        self.assertEqual(agents.adoption_evidence(ledger, task), (True, "clean transcript audit"))

    def test_task_id_read_from_a_file_does_not_bind(self):
        task, ledger = self.session_task(), self.tmp / "costs.jsonl"
        tid = agents.task_id(task.root)
        tr = self.tmp / "read.jsonl"
        tr.write_text(
            json.dumps(
                {
                    "type": "user",
                    "cwd": "/elsewhere",
                    "message": {"role": "user", "content": [{"type": "tool_result", "content": f"Task id: {tid}."}]},
                }
            )
            + "\n"
            + json.dumps({"type": "assistant", "message": {"content": [self.write(task.out_dir / "summary.md")]}})
            + "\n"
        )
        with self.assertRaisesRegex(BookcapError, "not this task's run"):
            agents.record_session_usage(ledger, "write", 1, 1.0, transcript=tr, task_root=task.root)

    def test_task_id_is_kept_across_prepares(self):
        task = self.session_task()
        first = task.prompt_file.read_text()
        task.prepare()
        self.assertEqual(task.prompt_file.read_text(), first)
        self.assertIn(agents.task_id(task.root), first)

    def test_one_transcript_cannot_serve_two_stages(self):
        task, ledger = self.session_task(), self.tmp / "costs.jsonl"
        tr = self.transcript("agent.jsonl", self.write(task.out_dir / "summary.md"), cwd=str(task.root))
        agents.record_session_usage(ledger, "write", 1, 1.0, transcript=tr, task_root=task.root)
        with self.assertRaisesRegex(BookcapError, "already recorded for stage write"):
            agents.record_session_usage(ledger, "validate", 1, 1.0, transcript=tr, task_root=task.root)

    def test_relaunched_session_agent_may_continue_from_a_stopped_one(self):
        task, ledger = self.session_task(), self.tmp / "costs.jsonl"
        task.required = ["summary.md", "analysis.md"]
        (task.out_dir / "analysis.md").write_text("analysis\n")
        first = self.transcript("a1.jsonl", self.write(task.out_dir / "analysis.md"), cwd=str(task.root))
        agents.record_session_usage(ledger, "write", 1, 1.0, transcript=first, task_root=task.root)
        second = self.transcript("a2.jsonl", self.write(task.out_dir / "summary.md"), cwd=str(task.root))
        agents.record_session_usage(ledger, "write", 1, 1.0, transcript=second, task_root=task.root)
        self.assertTrue(agents.adoption_evidence(ledger, task)[0])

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
            "".join(
                json.dumps({"type": "assistant", "cwd": str(task), "message": {"content": [w]}}) + "\n"
                for w in (
                    {"type": "tool_use", "name": "Write", "input": {"file_path": str(f)}}
                    for f in sorted((task / "out").iterdir())
                )
            )
        )
        self.assertEqual(
            main(["produce", self.book.book_id, "--record-usage", "write", "10", "1", "--transcript", str(tr)]), 0
        )
        self.book.load()
        self.assertEqual(self.book.state, "SUMMARY_PENDING")
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("write"), 1)
