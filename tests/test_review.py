#!/usr/bin/env python3
"""Offline tests for the parts of review.py that are code, not model calls.

    python3 -m unittest discover tests
"""
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "review", ROOT / ".claude" / "skills" / "pillars" / "review.py")
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)

PILLAR = {"id": "functional", "name": "Functional", "checks": [("F1", "Claims list")]}


def finding(severity="blocking"):
    return {"id": "functional-1", "check": "F1", "severity": severity, "file": "a.py",
            "line": 3, "claim": "c", "evidence": "e", "failure_scenario": "s", "fix": "x"}


def output(verdict, findings=(), questions=(), result="pass"):
    return {"verdict": verdict, "summary": "why", "questions": list(questions),
            "checks": [{"id": "F1", "result": result, "note": "n"}], "findings": list(findings)}


def decide(out, status=None):
    verified = {"functional-1": {"id": "functional-1", "status": status, "reason": "r"}} if status else {}
    return review.decide(PILLAR, out, None, verified)


class Decide(unittest.TestCase):
    def test_confirmed_blocking_denies(self):
        r = decide(output("deny", [finding()]), "confirmed")
        self.assertEqual((r["verdict"], len(r["blocking"])), ("deny", 1))

    def test_refuted_blocking_is_dismissed(self):
        r = decide(output("approve", [finding()]), "refuted")
        self.assertEqual((r["verdict"], len(r["dismissed"])), ("approve", 1))

    def test_pre_existing_blocking_becomes_advisory(self):
        r = decide(output("approve", [finding()]), "pre_existing")
        self.assertEqual((r["verdict"], len(r["blocking"]), len(r["advisory"])), ("approve", 0, 1))

    def test_unverified_blocking_needs_review(self):
        for status in ("unverifiable", None):
            r = decide(output("deny", [finding()]), status)
            self.assertEqual((r["verdict"], len(r["questions"])), ("needs_review", 1))

    def test_deny_with_nothing_confirmed_never_approves(self):
        self.assertEqual(decide(output("deny"))["verdict"], "needs_review")
        self.assertEqual(decide(output("deny", [finding()]), "refuted")["verdict"], "needs_review")

    def test_question_or_unclear_check_needs_review(self):
        self.assertEqual(decide(output("approve", questions=["q"]))["verdict"], "needs_review")
        self.assertEqual(decide(output("approve", result="unclear"))["verdict"], "needs_review")

    def test_unreported_check_is_unclear(self):
        out = output("approve")
        out["checks"] = []
        r = decide(out)
        self.assertEqual((r["verdict"], r["checks"][0]["result"]), ("needs_review", "unclear"))

    def test_failed_reviewer_needs_review(self):
        r = review.decide(PILLAR, None, "timed out", {})
        self.assertEqual(r["verdict"], "needs_review")

    def test_clean_approves(self):
        self.assertEqual(decide(output("approve", [finding("advisory")]))["verdict"], "approve")


class Overall(unittest.TestCase):
    def test_worst_call_wins(self):
        calls = lambda *v: review.overall([{"verdict": x} for x in v])
        self.assertEqual(calls("approve", "needs_review", "deny"), "DENY")
        self.assertEqual(calls("approve", "needs_review"), "NEEDS REVIEW")
        self.assertEqual(calls("approve", "approve"), "APPROVE")


class Escape(unittest.TestCase):
    def test_neutralises_markup(self):
        s = review.esc("a <b> | @someone\n[x](http://example.com)")
        self.assertNotIn("<", s)
        self.assertNotIn("\n", s)
        self.assertNotIn(" | ", s)
        self.assertNotIn("@someone", s)
        self.assertNotIn("](", s)

    def test_location_cannot_close_its_code_span(self):
        self.assertEqual(review.loc({"file": "a`b.py", "line": 1}).count("`"), 2)


class Scope(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo, self.work = Path(self.tmp.name, "repo"), Path(self.tmp.name, "work")
        self.repo.mkdir()
        self.work.mkdir()
        self.cwd = os.getcwd()
        os.chdir(self.repo)
        self.git("init", "-q", "-b", "main")
        Path("tracked.py").write_text("a = 1\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "base")

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
                       check=True, capture_output=True)

    def scoped(self, target=""):
        label, checkout = review.scope(target, self.work)
        files = [f["path"] for f in json.loads((self.work / "pr.json").read_text(encoding="utf-8"))["files"]]
        return (self.work / "diff.patch").read_text(encoding="utf-8"), files, checkout

    def test_working_tree_includes_untracked_files(self):
        Path("tracked.py").write_text("a = 2\n", encoding="utf-8")
        Path("new.py").write_text("b = 1\n", encoding="utf-8")
        diff, files, checkout = self.scoped()
        self.assertIn("+a = 2", diff)
        self.assertIn("+b = 1", diff)
        self.assertEqual((sorted(files), checkout), (["new.py", "tracked.py"], "head"))

    def test_working_tree_leaves_out_ignored_files(self):
        Path(".gitignore").write_text("*.log\n", encoding="utf-8")
        Path("x.log").write_text("noise\n", encoding="utf-8")
        diff, files, _ = self.scoped()
        self.assertNotIn("noise", diff)
        self.assertEqual(files, [".gitignore"])

    def test_range_reviewed_from_another_branch_is_base_checkout(self):
        self.git("checkout", "-q", "-b", "feature")
        Path("tracked.py").write_text("a = 3\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "change a")
        self.assertEqual(self.scoped("main..feature")[2], "head")
        self.git("checkout", "-q", "main")
        diff, files, checkout = self.scoped("feature")
        self.assertIn("+a = 3", diff)
        self.assertEqual((files, checkout), (["tracked.py"], "base branch"))


if __name__ == "__main__":
    unittest.main()
