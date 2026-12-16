"""An operator's acceptance covers the finding they saw, not every later finding of that kind on that page.

All inputs are generated in a temporary workspace; the PDF check and the review queue are stubbed so
the test exercises only the quality gate's decision.
"""

from __future__ import annotations

import argparse
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from bookcap import cli, library, validate
from bookcap.util import atomic_write_json
from tests.helpers import TempWorkspace


def flag(detail: str, page: int = 1, kind: str = "ink_without_text") -> dict:
    return {"kind": kind, "severity": "review", "page": page, "detail": detail}


class AcceptanceEvidence(TempWorkspace):
    def setUp(self):
        super().setUp()
        pdf = self.tmp / "demo.pdf"
        Image.new("RGB", (160, 240), "white").save(pdf, "PDF")
        self.book, _ = library.register(self.cfg, {"title": "Demo", "type": "pdf", "path": str(pdf)})
        self.book.m["pdf"]["path"] = str(pdf)
        self.book.stage("acquire")["pdf_info"] = {"pages": 2}
        self.pl = SimpleNamespace(
            book=self.book,
            title_author=lambda: ("Demo", ""),
            pages_index=lambda: {"route": "pdf", "pages": [{"index": 1}, {"index": 2}]},
        )
        stubs = [
            mock.patch.object(validate, "verify_preserved_pdf", return_value={"ok": True}),
            mock.patch.object(validate, "build_review_queue", return_value={"items": []}),
        ]
        for s in stubs:
            s.start()
            self.addCleanup(s.stop)

    def evaluate(self, *flags_by_page: list[dict]) -> dict:
        pages = [{"page": i + 1, "flags": fl} for i, fl in enumerate(flags_by_page)]
        atomic_write_json(self.book.output_dir / "analysis.json", {"book": {"flags": []}, "pages": pages})
        return validate.evaluate(self.pl)

    def accept(self, report: dict, note: str = "checked") -> None:
        acc = self.book.m.setdefault("options", {}).setdefault("accepted_flags", {})
        for k, t in zip(report["blocking_keys"], report["blocking"], strict=False):
            acc[k] = {"note": note, "problem": t}

    def test_same_finding_stays_accepted_changed_finding_reopens(self):
        first = self.evaluate([flag("Upper margin")], [])
        self.assertEqual(first["decision"], "NEEDS_REVIEW")
        self.accept(first)
        self.assertEqual(self.evaluate([flag("Upper margin")], [])["decision"], "PDF_READY")
        self.assertEqual(self.evaluate([flag("upper   margin")], [])["decision"], "PDF_READY")  # case/space only
        again = self.evaluate([flag("Bottom paragraph")], [])
        self.assertEqual(again["decision"], "NEEDS_REVIEW")
        self.assertEqual(len(again["blocking"]), 1)

    def test_second_region_on_an_accepted_page_reopens_only_the_new_one(self):
        self.accept(self.evaluate([flag("region 10,10,50,20")], []))
        rep = self.evaluate([flag("region 10,10,50,20"), flag("region 10,200,50,20")], [])
        self.assertEqual(rep["decision"], "NEEDS_REVIEW")
        self.assertEqual(len(rep["accepted_earlier"]), 1)
        self.assertEqual(len(rep["blocking"]), 1)
        self.assertIn("10,200", rep["blocking"][0])

    def test_finding_moved_to_another_page_reopens(self):
        self.accept(self.evaluate([flag("Upper margin", page=1)], []))
        self.assertEqual(self.evaluate([], [flag("Upper margin", page=2)])["decision"], "NEEDS_REVIEW")

    def test_legacy_kind_page_key_is_asked_once_then_kept(self):
        self.book.m.setdefault("options", {})["accepted_flags"] = {"ink_without_text:1": {"note": "old"}}
        rep = self.evaluate([flag("Upper margin")], [])
        self.assertEqual(rep["decision"], "NEEDS_REVIEW")
        self.assertEqual(len(rep["reopened_legacy_acceptances"]), 1)
        self.accept(rep)
        self.assertEqual(self.evaluate([flag("Upper margin")], [])["decision"], "PDF_READY")

    def test_key_is_versioned_and_excludes_notes_and_times(self):
        k = validate.evidence_key("ink_without_text:7", "ink_without_text (page 7): Upper margin")
        self.assertTrue(k.startswith("v2:ink_without_text:7:"))
        self.assertEqual(k, validate.evidence_key("ink_without_text:7", "ink_without_text (page 7):  upper margin "))

    def test_accept_command_records_every_problem_beyond_the_30_shown(self):
        many = [flag(f"region {i}") for i in range(31)]
        rep = self.evaluate(many, [])
        self.assertEqual(len(rep["blocking"]), 31)
        atomic_write_json(self.book.output_dir / "validation.json", rep)
        self.book.m["validation"] = {
            "status": "NEEDS_REVIEW",
            "blocking": rep["blocking"][:30],
            "blocking_count": 31,
            "blocking_keys": rep["blocking_keys"],
        }
        self.book.transition("NEEDS_REVIEW", "test", force=True)
        self.book.save()
        args = argparse.Namespace(book=self.book.book_id, note="all checked")
        with mock.patch.object(cli, "cmd_run", return_value=0), mock.patch("builtins.print") as out:
            cli.cmd_accept(self.cfg, args)
        self.assertIn("accepting 31 problem(s)", out.call_args_list[0].args[0])
        book = library.resolve(self.cfg, self.book.book_id)
        acc = book.m["options"]["accepted_flags"]
        self.assertEqual(len(acc), 31)
        self.assertTrue(all(v.get("problem") for v in acc.values()))
        self.pl.book = book
        self.book = book
        self.assertEqual(self.evaluate(many, [])["decision"], "PDF_READY")
        self.assertEqual(self.evaluate(many + [flag("region 99")], [])["decision"], "NEEDS_REVIEW")
