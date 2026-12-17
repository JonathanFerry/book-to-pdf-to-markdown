"""A normal conversion stays on this Mac: no model runner and no Drive call.

Every entry point to an agent (the Claude CLI) or to Drive is replaced by a function that fails the
test if called, and a generated PDF is converted to SUMMARY_PENDING (the end of `bookcap run` with the
optional summary hand-off on, the furthest a conversion goes).
"""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from bookcap import library, native
from bookcap.pipeline import Pipeline
from bookcap_contrib import agents, upload
from tests.helpers import TempWorkspace
from tests.test_ocr_pdf import make_text_pdf


def forbidden(name):
    def fail(*a, **k):
        raise AssertionError(f"a normal conversion called {name}")

    return fail


class LocalConversionBoundary(TempWorkspace):
    @unittest.skipUnless(native.is_macos(), "needs macOS PDFKit to validate the PDF")
    def test_run_to_summary_pending_calls_no_model_and_no_drive(self):
        pdf = self.tmp / "local.pdf"
        make_text_pdf(
            pdf, [f"Page {i}. An ordinary page of text with enough words to count as text." * 3 for i in range(3)]
        )
        self.cfg.summary_handoff = True
        book, _ = library.register(self.cfg, {"type": "pdf", "path": str(pdf), "title": "Local"})
        real_run = subprocess.run

        def no_claude(cmd, *a, **k):
            argv = cmd if isinstance(cmd, (list, tuple)) else [cmd]
            if argv and "claude" in str(argv[0]).rsplit("/", 1)[-1]:
                raise AssertionError("a normal conversion started the Claude CLI")
            return real_run(cmd, *a, **k)

        patches = [
            mock.patch.object(agents, n, forbidden(f"agents.{n}")) for n in ("run_cli", "run_task", "claude_command")
        ]
        patches += [
            mock.patch.object(upload, n, forbidden(f"upload.{n}"))
            for n in ("execute", "prepare_connector", "record", "plan")
        ]
        patches.append(mock.patch("subprocess.run", side_effect=no_claude))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        state = Pipeline(self.cfg, book, log=lambda s: None).run(until="SUMMARY_PENDING")
        self.assertEqual(state, "SUMMARY_PENDING")
        self.assertFalse((book.root / "tasks").exists())  # no agent task folder was made

    def test_the_converter_never_imports_contrib(self):
        """bookcap/ is the converter; contrib/ may import it, never the other way round. The one way in is
        pipeline.contrib_module, by name, for the optional summary hand-off config.toml turns on."""
        import re
        from pathlib import Path

        root = Path(library.__file__).resolve().parent
        hits = [
            f"{p.relative_to(root)}:{i}"
            for p in root.rglob("*.py")
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if re.search(r"^\s*(from|import)\s+bookcap_contrib\b", line)
        ]
        self.assertEqual(hits, [])
