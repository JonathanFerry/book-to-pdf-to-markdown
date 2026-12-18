"""contrib/tools/benchmark.py: reading a transcription, splitting the Markdown by page and scoring (no network)."""

import contextlib
import importlib.util
import io
import json
import tempfile
import tomllib
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("benchmark", ROOT / "contrib" / "tools" / "benchmark.py")
assert spec is not None and spec.loader is not None
bm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bm)


def page(body, head="", foot=""):
    return {"head": head, "body": body, "foot": foot}


class Transcription(unittest.TestCase):
    def test_visible_text_only(self):
        html = (
            "<style>.x{}</style><div><p>The <i>quick</i>\nbrown&#160;fox<sup class='reference'>[1]</sup> ran.</p>"
            "<p>Second<br>line<span style='display: none'>hidden <b>too</b></span></p></div>"
            "<ol><li><span class='mw-cite-backlink'>↑</span> A note.</li></ol>"
        )
        self.assertEqual(bm.html_text(html), "The quick brown fox ran.\nSecond\nline\nA note.")

    def test_head_and_foot_are_told_from_the_text(self):
        raw = (
            '<noinclude><pagequality level="4" user="X" />{{rh|12|HEAD}}</noinclude>Body<ref>a note</ref> text.'
            "<noinclude>{{smallrefs}}<references/>{{c|12}}</noinclude>"
        )
        self.assertEqual(bm.parts(raw), ("{{rh|12|HEAD}}", "Body<ref>a note</ref> text.", "{{c|12}}"))
        self.assertEqual(bm.parts("Only text."), ("", "Only text.", ""))


class Scoring(unittest.TestCase):
    def test_pages_of(self):
        md = "front\n⟦PDF 1 · p. 7⟧\n## A Heading\nOne {p3}two ⟦issue: unclear⟧\n⟦PDF 3⟧\nthree"
        got = bm.pages_of(md)
        self.assertEqual(sorted(got), [1, 3])
        self.assertEqual(got[1].split(), ["A", "Heading", "One", "two"])

    def test_notes_at_the_end_of_the_file_are_not_the_book(self):
        self.assertEqual(bm.pages_of("⟦PDF 1⟧\ntext\n\n## Transcription notes\n\n- Source: x")[1].split(), ["text"])

    def test_every_kind_of_error_counts(self):
        same = bm.score_page(page("“Well,” he said—slowly."), '"Well," he said -- slowly.')
        self.assertEqual((same["char_errors"], same["word_errors"], same["printed_errors"]), (0, 0, 0))
        wrong = bm.score_page(page("The modern barn."), "the modem barn")
        self.assertEqual((wrong["char_errors"], wrong["word_errors"]), (2, 1))
        self.assertEqual(wrong["printed_errors"], 4)  # two letters, the capital and the full stop
        self.assertEqual(bm.score_page(page("lost page"), "")["word_errors"], 2)
        self.assertEqual(bm.score_page(page(""), "extra")["char_errors"], 5)

    def test_a_kept_running_head_is_counted_apart(self):
        p = page("The text of the page.", head="THE TITLE 12", foot="")
        dropped, kept = (
            bm.score_page(p, "The text of the page."),
            bm.score_page(p, "12 THE TITLE The text of the page."),
        )
        self.assertEqual((dropped["char_errors"], dropped["margin"], dropped["margin_kept"]), (0, 1, 0))
        self.assertEqual((kept["margin"], kept["margin_kept"]), (1, 1))
        misread = bm.score_page(p, "THE TITLE 12 The test of the page.")
        self.assertEqual((misread["char_errors"], misread["margin_kept"]), (1, 1))

    def test_word_broken_over_a_page_turn(self):
        pages = [page("She asked for permis-"), page("sion to go.")]
        self.assertEqual(bm.carry_broken_words(pages), ["", "permis"])
        self.assertEqual(pages[0]["body"], "She asked for")
        self.assertEqual(bm.score_page(pages[1], "permission to go.", "permis")["word_errors"], 0)
        headed = bm.score_page(pages[1] | {"head": "HEAD"}, "permis-\nHEAD\nsion to go.", "permis")
        self.assertEqual((headed["word_errors"], headed["margin_kept"]), (0, 1))

    def test_missing_page_is_scored_as_all_errors(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "5"
            d.mkdir()
            (d / "001.json").write_text(json.dumps(page("alpha beta")))
            (d / "002.json").write_text(json.dumps(page("gamma")))
            (d / "got.md").write_text("⟦PDF 1⟧\nalpha beta", encoding="utf-8")
            res = bm.score([{"index": 5, "year": 1900, "pages": [[1, 11], [2, 12]]}], Path(t))
        self.assertEqual((res["total"]["chars"], res["total"]["char_errors"]), (14, 5))
        self.assertEqual(res["works"][0]["pages"][1]["revision"], 12)
        self.assertIn("| [5](https://en.wikisource.org/?curid=5) | 1900 | 2 | 3 | 35.71% |", bm.report(res))

    def test_interval_is_repeatable_and_holds_the_rate(self):
        works = [[bm.score_page(page("a" * 100), "a" * (100 - k))] for k in range(10)]
        low, high = bm.interval(works, "cer")
        self.assertEqual((low, high), bm.interval(works, "cer"))
        self.assertLess(low, 0.045)
        self.assertGreater(high, 0.045)


class Download(unittest.TestCase):
    def test_waits_when_told_to_and_caches(self):
        busy = urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": "40"}, None)
        with tempfile.TemporaryDirectory() as t, mock.patch.object(bm.time, "sleep") as sleep:
            web = bm.Web(Path(t), pause=0)
            with mock.patch.object(bm.urllib.request, "urlopen", side_effect=[busy, io.BytesIO(b"ok")]) as get:
                self.assertEqual(web.get("https://example.org/a"), b"ok")
                self.assertEqual(web.get("https://example.org/a"), b"ok")
            self.assertEqual(get.call_count, 2)
            self.assertIn(mock.call(40), sleep.call_args_list)

    def test_other_errors_stop(self):
        gone = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        fails = mock.patch.object(bm.urllib.request, "urlopen", side_effect=gone)
        with tempfile.TemporaryDirectory() as t, fails, self.assertRaises(urllib.error.HTTPError):
            bm.Web(Path(t), pause=0).get("https://example.org/a")

    def test_api_error_is_reported(self):
        with tempfile.TemporaryDirectory() as t:
            web = bm.Web(Path(t))
            answer = json.dumps({"error": {"info": "bad rev"}}).encode()
            with mock.patch.object(web, "get", return_value=answer), self.assertRaisesRegex(SystemExit, "bad rev"):
                web.api(action="query")


class Command(unittest.TestCase):
    def test_refuses_a_folder_inside_the_repository(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            bm.main(["score", "--out", str(ROOT / "bench")])
        self.assertIn("outside this repository", err.getvalue())

    def test_sample_file(self):
        works = tomllib.loads(bm.SAMPLE.read_text(encoding="utf-8"))["work"]
        self.assertEqual(len({w["index"] for w in works}), len(works))
        for w in works:
            self.assertEqual(len(w["pages"]), 15)
            self.assertTrue(1800 <= w["year"] < 1930)


class Conversion(unittest.TestCase):
    def test_a_book_stopped_for_review_is_accepted_recorded_and_scored(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "7"
            book = d / "workspace" / "books" / "sample-7"
            (book / "output").mkdir(parents=True)
            (book / "manifest.json").write_text("{}", encoding="utf-8")
            (d / "001.jpg").write_bytes(b"")
            calls = []

            def bookcap(cmd, **_):
                calls.append(cmd[1])
                if calls == ["run", "accept", "run"]:
                    (book / "output" / "Full Text draft - Sample 7.md").write_text("text", encoding="utf-8")
                return mock.Mock(stdout="sample-7: NEEDS_REVIEW\n" if len(calls) == 1 else "", stderr="")

            with mock.patch.object(bm.subprocess, "run", bookcap):
                bm.convert({"index": 7, "pages": [[1, 1]]}, Path(tmp))
            self.assertEqual(calls, ["run", "accept", "run"])
            self.assertTrue((d / "stopped.txt").exists())
            self.assertEqual((d / "got.md").read_text(encoding="utf-8"), "text")


if __name__ == "__main__":
    unittest.main()
