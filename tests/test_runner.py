import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from wib import cli


def python_only():
    return {"python": sys.executable, "node": None, "go": None, "cargo": None}


def run(*argv, tools=python_only):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(cli, "find_tools", tools), redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class RunnerTests(unittest.TestCase):
    def setUp(self):
        if not all((cli.repos_dir() / n).is_dir() for n in cli.SIBLINGS):
            self.skipTest(f"sibling repos not found under {cli.repos_dir()}")
        self.out = tempfile.mkdtemp(prefix="wib-test-")
        self.addCleanup(shutil.rmtree, self.out, True)

    def test_missing_toolchain_is_skipped(self):
        code, text, _ = run("run", "--out", self.out)
        self.assertEqual(code, 0, text)
        self.assertIn("[3/6] wave       SKIPPED (node not found)", text)
        self.assertIn("[4/6] labels     SKIPPED (cargo not found)", text)
        self.assertIn("[5/6] edi-out    SKIPPED (wave skipped)", text)
        self.assertIn("[6/6] notify     SKIPPED (go not found)", text)
        self.assertIn("[2/6] edi-in     passed  5 accepted, 1 held (DEMO-ORD-1003: QTY001) -> 997 AK9*R", text)

    def test_require_all_with_missing_tool_exits_2(self):
        code, _, err = run("run", "--require-all", "--out", self.out)
        self.assertEqual(code, 2)
        self.assertIn("labels (cargo not found)", err)

    def test_missing_sibling_exits_2(self):
        empty = tempfile.mkdtemp(prefix="wib-empty-")
        self.addCleanup(shutil.rmtree, empty, True)
        with mock.patch.dict(os.environ, {"WIB_REPOS": empty}):
            code, _, err = run("run", "--out", self.out)
        self.assertEqual(code, 2)
        self.assertIn("sibling repo missing", err)
        self.assertEqual(run("run", "--orders", "0")[0], 2)  # usage error

    def test_json_report_shape(self):
        code, text, _ = run("run", "--format", "json", "--out", self.out)
        self.assertEqual(code, 0)
        report = json.loads(text)
        self.assertEqual(report, json.loads((Path(self.out) / "run-report.json").read_text(encoding="utf-8")))
        self.assertEqual([s["name"] for s in report["stages"]], ["orders", "edi-in", "wave", "labels", "edi-out", "notify"])
        for s in report["stages"]:
            self.assertTrue({"name", "status", "seconds", "counts"} <= set(s))
            self.assertIn(s["status"], ("passed", "failed", "skipped"))
        self.assertEqual([c["rule"] for c in report["checks"]][-1], "STG001")
        for c in report["checks"]:
            self.assertEqual(set(c), {"rule", "status", "message"})
        self.assertTrue((Path(self.out) / "run-report.md").exists())


@unittest.skipUnless(shutil.which("cargo") and shutil.which("go") and shutil.which("node"),
                     "CI only: needs node, go and cargo")
class FullFlowTests(unittest.TestCase):
    def test_full_flow_with_seed_7(self):
        out = tempfile.mkdtemp(prefix="wib-full-")
        self.addCleanup(shutil.rmtree, out, True)
        code, text, err = run("run", "--require-all", "--format", "json", "--out", out, tools=cli.find_tools)
        self.assertEqual(code, 0, text + err)
        report = json.loads(text)
        self.assertEqual({s["status"] for s in report["stages"]}, {"passed"})
        self.assertEqual({c["status"] for c in report["checks"]}, {"held"})
        wave = report["stages"][2]["counts"]
        self.assertEqual(wave["unplaced_lines"], 1)
        self.assertEqual(report["stages"][3]["counts"]["labels"], wave["pallets"])
        self.assertTrue(list((Path(out) / "labels").glob("P*.svg")))
