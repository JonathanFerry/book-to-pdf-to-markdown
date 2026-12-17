"""Summary production (contrib/bookcap_contrib: produce.py, agents.py, upload.py) end to end on an invented book, with a fake
`claude` CLI playing each agent. Covers: the full run, resuming without redoing finished stages, a failed agent
retried within its bound, the session runner, the budget cap, an unauthenticated CLI, the source gate, an open
significant issue, approval, and the upload gates and verification."""

import json
import os
import subprocess
from pathlib import Path

from bookcap.util import md5_file, read_jsonl, sha256_file
from bookcap_contrib import upload
from bookcap_contrib.produce import Producer, produce
from tests import prodfix
from tests.helpers import TempWorkspace


class ProdBase(TempWorkspace):
    def setUp(self):
        super().setUp()
        self.state = prodfix.install_fake_cli(self.tmp)
        self.cfg.summary_framework_dir = prodfix.framework_dir(self.tmp)
        # the summary workflow runs with the hand-off on, here and for the CLI (which reads config.toml)
        self.cfg.summary_handoff = True
        self.cfg.home.mkdir(parents=True, exist_ok=True)
        with open(self.cfg.home / "config.toml", "a", encoding="utf-8") as f:
            f.write("summary_handoff = true\n")
        self.book = prodfix.make_book(self.cfg, self.tmp)
        os.environ.pop("FAKE_MODE", None)
        self.logs = []

    def tearDown(self):
        for k in ("BOOKCAP_CLAUDE", "FAKE_STATE", "FAKE_MODE", "BOOKCAP_CLAUDE_PROJECTS"):
            os.environ.pop(k, None)
        super().tearDown()

    def produce(self, backend="cli", until="READY_FOR_APPROVAL"):
        return produce(self.cfg, self.book, backend=backend, until=until, log=self.logs.append)

    def calls(self):
        return [c["brief"].split(":")[1].split(" ")[1] for c in read_jsonl(self.state / "calls.jsonl")]


class TestProduction(ProdBase):
    def test_full_run_reaches_ready_for_approval(self):
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls(), ["write", "independent", "targeted", "check"])
        p = self.book.root / "production"
        summary = (p / "Summary - Test Book by Tess Author.md").read_text()
        self.assertIn("validation_status: provisional", summary)
        self.assertIn("may become a chore for some people", summary)
        self.assertEqual(oct((p / "qc" / "draft_v0.md").stat().st_mode & 0o777), "0o444")
        self.assertIn("may become a chore (p. 2)", (p / "qc" / "draft_v0.md").read_text())
        self.assertTrue((p / "qc" / "round1.diff").read_text().strip())
        review = (p / "REVIEW.md").read_text()
        self.assertIn("READY FOR APPROVAL", review)
        self.assertIn("Summary: Test Book by Tess Author.md", review)
        costs = read_jsonl(p / "costs.jsonl")
        self.assertEqual(len(costs), 4)
        self.assertEqual(sum(c["cost_usd_api_rate"] for c in costs), 9.0)
        # the agents ran in their own task folders, with no MCP servers and no web tools
        for c in read_jsonl(self.state / "calls.jsonl"):
            self.assertIn("/production/tasks/", c["cwd"])
            self.assertIn("--strict-mcp-config", c["argv"])
            self.assertIn("WebFetch", c["argv"][c["argv"].index("--disallowedTools") + 1 :])

    def test_resume_does_not_redo_finished_stages(self):
        self.assertEqual(self.produce(until="write"), "WRITTEN")
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("write"), 1)
        self.assertEqual(len(self.calls()), 4)

    def test_interrupted_process_outputs_wait_for_the_operator(self):
        """Outputs left by a run whose audit was never recorded are not adopted on their own: the book stops for
        review, and continues once the operator adopts them with a reason."""
        self.produce(until="write")
        # a validator finished its work but the pipeline process died before recording it
        pr = Producer(self.cfg, self.book, "cli")
        pr.st("validate").update(status="running", attempts=1)
        self.book.save()
        out = self.book.root / "production" / "tasks" / "validate" / "out"
        out.mkdir(parents=True)
        (out / "validation.json").write_text(json.dumps({"issues": [], "chapters": {"Chapter 1: Small Steps": "ok"}}))
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        recovery = (self.book.root / "RECOVERY.md").read_text()
        self.assertIn("no transcript audit or operator decision", recovery)
        self.assertIn("--adopt-unaudited validate", recovery)
        from bookcap_contrib.cli import main

        self.assertEqual(
            main(
                [
                    "produce",
                    self.book.book_id,
                    "--adopt-unaudited",
                    "validate",
                    "--note",
                    "checked the findings file by hand",
                ]
            ),
            0,
        )
        self.book.load()
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertNotIn("independent", self.calls())
        self.assertNotIn("targeted", self.calls())  # nothing to correct
        adopted = [r for r in read_jsonl(self.book.root / "production" / "costs.jsonl") if r.get("operator_adopted")]
        self.assertEqual(adopted[0]["operator_adopted"]["note"], "checked the findings file by hand")

    def test_failed_agent_is_retried_once(self):
        os.environ["FAKE_MODE"] = "fail-validate-once"
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("independent"), 2)
        self.assertEqual(Producer(self.cfg, self.book).st("validate")["attempts"], 2)

    def test_session_runner_waits_for_the_operator(self):
        seen = []
        for _ in range(8):
            st = self.produce(backend="session")
            if not st.startswith("AWAITING_AGENT"):
                break
            seen.append(st.split(":")[1])
            prompt = Path(self.book.m["production"]["awaiting"]["prompt"])
            task_root = prompt.parent
            # the operator runs the agent with exactly this prompt (here: the fake CLI) and records its transcript
            r = subprocess.run(
                [os.environ["BOOKCAP_CLAUDE"], "-p", prompt.read_text()],
                cwd=task_root,
                check=True,
                capture_output=True,
                text=True,
            )
            sid = json.loads(r.stdout.strip().splitlines()[-1])["session_id"]
            transcript = self.state / "projects" / "fake-project" / f"{sid}.jsonl"
            from bookcap_contrib.agents import record_session_usage

            record_session_usage(
                self.book.root / "production" / "costs.jsonl", task_root.name, 0, 0, "", transcript, task_root
            )
        self.assertEqual(st, "READY_FOR_APPROVAL")
        self.assertEqual(seen, ["write", "validate", "correct-1", "recheck-1"])

    def test_budget_cap_stops_before_the_next_agent(self):
        self.cfg.limits.max_agent_usd_per_book = 2.0
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        self.assertEqual(self.calls(), ["write"])
        self.assertIn("budget", (self.book.root / "RECOVERY.md").read_text())

    def test_cli_not_logged_in_is_reported(self):
        os.environ["FAKE_MODE"] = "not-logged-in"
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        self.assertIn("/login", (self.book.root / "RECOVERY.md").read_text())

    def test_source_gate_blocks_a_missing_page(self):
        d = Path(self.book.m["artifacts"]["full_text_draft"]["path"])
        d.write_text(d.read_text().replace("⟦PDF 3 · p. 2⟧", "⟦issue: missing-page: printed page 2⟧\n\n⟦PDF 3 · p. 2⟧"))
        self.book.m["artifacts"]["full_text_draft"]["sha256"] = sha256_file(d)
        self.book.save()
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        self.assertEqual(self.calls(), [])

    def test_open_significant_issue_blocks_approval(self):
        os.environ["FAKE_MODE"] = "significant leave-open"
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        self.assertIn("V2", (self.book.root / "production" / "REVIEW.md").read_text())
        self.assertIn(
            "validation_status: incomplete",
            (self.book.root / "production" / "Summary - Test Book by Tess Author.md").read_text(),
        )

    def test_false_significant_fix_cannot_pass_approval(self):
        # The fake corrector claims V2 is fixed, but only edits V1.
        # The independent recheck verifies V1, not V2.
        os.environ["FAKE_MODE"] = "significant"
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        review = (self.book.root / "production" / "REVIEW.md").read_text()
        self.assertIn("V2", review)
        self.assertIn("significant", review)

    def test_thin_chapter_without_independent_restoration_blocks(self):
        os.environ["FAKE_MODE"] = "thin-chapter"
        self.assertEqual(self.produce(), "NEEDS_REVIEW")
        review = (self.book.root / "production" / "REVIEW.md").read_text()
        self.assertIn("Chapter 2", review)
        self.assertIn("not independently verified", review)

    def test_minor_recheck_problem_gets_one_more_round(self):
        os.environ["FAKE_MODE"] = "recheck-minor"
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("targeted"), 2)
        self.assertEqual(self.calls().count("check"), 2)
        self.assertIn(
            "the author concedes", (self.book.root / "production" / "Summary - Test Book by Tess Author.md").read_text()
        )

    def test_redo_reruns_from_a_stage(self):
        self.produce()
        Producer(self.cfg, self.book).redo("correct-1")
        self.assertEqual(self.book.state, "SUMMARY_PENDING")
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        self.assertEqual(self.calls().count("targeted"), 2)
        self.assertEqual(self.calls().count("write"), 1)


class TestApprovalAndUpload(ProdBase):
    def ready(self):
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        Producer(self.cfg, self.book).approve("pilot looks right")
        self.assertEqual(self.book.state, "APPROVED")

    def enable(self):
        self.cfg.uploads_enabled = True
        self.cfg.drive = {"read_books_folder_id": "FOLDER_BOOKS", "summaries_folder_id": "FOLDER_SUMMARIES"}

    def test_upload_is_refused_without_approval_and_authorization(self):
        self.produce()
        self.enable()
        with self.assertRaises(Exception):
            upload.prepare_connector(self.book, self.cfg, True)  # not approved yet
        Producer(self.cfg, self.book).approve("ok")
        self.cfg.uploads_enabled = False
        with self.assertRaises(Exception):
            upload.prepare_connector(self.book, self.cfg, True)  # uploads disabled
        self.enable()
        with self.assertRaises(Exception):
            upload.prepare_connector(self.book, self.cfg, False)  # not authorized for this run

    def test_prepare_record_and_complete(self):
        self.ready()
        self.enable()
        req = upload.prepare_connector(self.book, self.cfg, True)["requests"]
        self.assertEqual([r["kind"] for r in req], ["book", "summary"])
        b, s = req
        self.assertEqual(b["name"], "Test Book by Tess Author.pdf")
        self.assertEqual(s["name"], "Summary: Test Book by Tess Author.md")
        self.assertEqual(b["create_file"]["parentId"], "FOLDER_BOOKS")
        self.assertTrue(b["create_file"]["disableConversionToGoogleType"])
        self.assertTrue(b["create_file"]["base64Content"].startswith(f"sha256:{b['sha256']}:/"))
        self.assertIn("validation_status: production", Path(s["path"]).read_text())
        with self.assertRaises(Exception):
            upload.record(self.book, self.cfg, "book", "ID1", "0" * 32, b["bytes"])  # md5 mismatch
        # A local checksum alone is not proof that a Drive upload happened.
        with self.assertRaises(Exception):
            upload.record(self.book, self.cfg, "book", "ID1", md5_file(b["path"]), b["bytes"])
        readback_b = self.tmp / "drive-downloaded-book.pdf"
        readback_s = self.tmp / "drive-downloaded-summary.md"
        readback_b.write_bytes(Path(b["path"]).read_bytes())
        readback_s.write_bytes(Path(s["path"]).read_bytes())
        upload.record(
            self.book,
            self.cfg,
            "book",
            "ID1",
            md5_file(b["path"]),
            b["bytes"],
            downloaded_copy=readback_b,
            remote_parent=b["folder"]["id"],
            remote_name=b["name"],
        )
        self.assertEqual(self.book.state, "APPROVED")
        upload.record(
            self.book,
            self.cfg,
            "summary",
            "ID2",
            None,
            s["bytes"],
            downloaded_copy=readback_s,
            remote_parent=s["folder"]["id"],
            remote_name=s["name"],
        )
        self.assertEqual(self.book.state, "COMPLETE")
        again = upload.prepare_connector(self.book, self.cfg, True)["requests"]
        self.assertEqual({r["status"] for r in again}, {"already verified"})

    def test_wrong_remote_parent_or_bytes_cannot_verify(self):
        self.ready()
        self.enable()
        b = upload.prepare_connector(self.book, self.cfg, True)["requests"][0]
        path = self.tmp / "downloaded-bad.bin"
        path.write_bytes(Path(b["path"]).read_bytes())
        with self.assertRaises(Exception):
            upload.record(
                self.book,
                self.cfg,
                "book",
                "ID1",
                b["md5"],
                b["bytes"],
                downloaded_copy=path,
                remote_parent="WRONG",
                remote_name=b["name"],
            )
        path.write_bytes(b"not the real remote content")
        with self.assertRaises(Exception):
            upload.record(
                self.book,
                self.cfg,
                "book",
                "ID1",
                b["md5"],
                b["bytes"],
                downloaded_copy=path,
                remote_parent=b["folder"]["id"],
                remote_name=b["name"],
            )
        self.assertEqual(self.book.state, "APPROVED")

    def test_change_after_approval_voids_it(self):
        self.ready()
        self.enable()
        p = Path(self.book.m["summary"]["path"])
        p.write_text(p.read_text() + "\nlate edit\n")
        with self.assertRaises(Exception):
            upload.prepare_connector(self.book, self.cfg, True)

    def test_highlight_note_names_are_refused(self):
        self.ready()
        self.book.m["approval"]["names"]["summary"] = "Markdown: Test Book"
        with self.assertRaises(Exception):
            upload.plan(self.book, self.cfg)


class TestPlanNotesAndExitCodes(ProdBase):
    """An empty upload plan says why; `produce` exits like `run` (3 when the book is held); a missing framework
    file is an error message, not a traceback."""

    def test_empty_plan_says_why(self):
        notes = upload.plan_notes(self.book, self.cfg, upload.plan(self.book, self.cfg))
        self.assertTrue(any("only approved books are planned" in n for n in notes), notes)
        self.assertIn("uploads are off: uploads_enabled = false in config.toml", notes)

    def test_plan_names_a_missing_folder_id(self):
        self.assertEqual(self.produce(), "READY_FOR_APPROVAL")
        Producer(self.cfg, self.book).approve("ok")
        items = upload.plan(self.book, self.cfg)
        self.assertEqual(len(items), 2)
        notes = upload.plan_notes(self.book, self.cfg, items)
        self.assertTrue(any("no Drive folder id for 'Read Books'" in n for n in notes), notes)

    def test_produce_exit_codes(self):
        import contextlib
        import io
        from unittest import mock

        from bookcap_contrib import cli as contrib_cli, produce as produce_mod

        for state, code in (("READY_FOR_APPROVAL", 0), ("NEEDS_REVIEW", 3), ("FAILED", 3)):
            with (
                mock.patch.object(produce_mod, "produce", return_value=state),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(contrib_cli.main(["produce", self.book.book_id]), code, state)

    def test_missing_framework_file_is_a_clear_error(self):
        self.cfg.summary_framework_dir = self.tmp / "no-framework"
        with self.assertRaises(Exception) as cm:
            self.produce()
        self.assertIn("summary_framework_dir", str(cm.exception))
        self.assertIn("SUMMARY_POLICY.md", str(cm.exception))
        # the stage that could not start is not left "running" (status showed it as still working)
        self.book.load()
        stages = self.book.m["production"]["stages"]
        self.assertNotIn("running", [st.get("status") for st in stages.values()], stages)
