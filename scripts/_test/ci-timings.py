#!/usr/bin/env python3
"""Suite for scripts/ci-timings.py. `gh` is replaced in-process; nothing reaches GitHub.

Run: python3 scripts/_test/ci-timings.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ci-timings.py")
spec = importlib.util.spec_from_file_location("ci_timings", SCRIPT)
ct = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ct)

SHA = "a" * 40


def run_row(**over):
    row = {"databaseId": 1, "workflowName": "Pytest", "headSha": SHA, "event": "push",
           "status": "completed", "conclusion": "success",
           "createdAt": "2026-01-01T00:00:00Z", "attempt": 1}
    row.update(over)
    return row


def job(name, created, started, done, conclusion="success"):
    at = "2026-01-01T00:{:02d}:00Z".format
    return {"name": name, "conclusion": conclusion, "labels": ["ubuntu-latest"],
            "created_at": at(created), "started_at": at(started), "completed_at": at(done)}


JOBS = [job("win (1/2)", 0, 1, 11), job("win (2/2)", 0, 5, 9), job("t (3.12, 1)", 1, 2, 4),
        job("skipped", 0, 0, 30, "skipped")]


class Suite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.runs = [run_row()]
        self.jobs = JOBS
        real = ct.gh
        ct.gh = self.fake_gh
        self.addCleanup(setattr, ct, "gh", real)

    def fake_gh(self, args):
        self.calls.append(args)
        if args[:2] == ["run", "list"]:
            return json.dumps(self.runs)
        if args[:2] == ["run", "view"]:
            return json.dumps(self.runs[0])
        return "".join(json.dumps(j) + "\n" for j in self.jobs)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ct.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def record(self, *extra, name="a.json"):
        code, _, err = self.cli("record", "--commit", SHA, "--out", self.path(name), *extra)
        self.assertEqual(code, 0, err)
        return ct.load(self.path(name))

    def test_measures_wall_runner_wait_and_drops_skipped(self):
        flow = self.record()["samples"][0]["workflows"][0]
        self.assertEqual((flow["wall"], flow["runner"], len(flow["jobs"])), (11, 16, 3))
        summary = ct.summarise(ct.load(self.path("a.json")))
        self.assertEqual(summary[("Pytest", "push", "set", "win")],
                         {"runner": 14, "longest": 10, "wait": 5, "jobs": 2})
        self.assertIn(("Pytest", "push", "set", "t (3.12)"), summary)

    def test_only_read_calls(self):
        self.record()
        for call in self.calls:
            self.assertIn(call[:2], (["run", "list"], ["api", "--method"]))
            if call[0] == "api":
                self.assertEqual(call[2], "GET")

    def test_run_id_record(self):
        code, out, err = self.cli("record", "--run", "1")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["samples"][0]["label"], "run 1")

    def test_refuses_red_and_unfinished_unless_allowed(self):
        for over in ({"conclusion": "failure"}, {"conclusion": "cancelled"},
                     {"status": "queued", "conclusion": ""}):
            self.runs = [run_row(**over)]
            code, _, err = self.cli("record", "--commit", SHA, "--out", self.path("r.json"))
            self.assertEqual(code, 2, over)
            self.assertIn("not green", err)
            self.assertFalse(os.path.exists(self.path("r.json")))
        self.runs = [run_row(conclusion="failure")]
        self.record("--allow-red", name="r.json")

    def test_newest_run_per_workflow_wins(self):
        self.runs = [run_row(databaseId=2, createdAt="2026-01-01T00:00:00Z"),
                     run_row(databaseId=1, createdAt="2025-12-31T00:00:00Z", conclusion="failure")]
        flows = self.record()["samples"][0]["workflows"]
        self.assertEqual([f["run_id"] for f in flows], [2])

    def test_bad_input(self):
        self.assertEqual(self.cli("record", "--commit", "abc123")[0], 2)
        self.assertEqual(self.cli("record")[0], 2)
        self.assertEqual(self.cli("show", self.path("absent.json"))[0], 2)
        self.runs = []
        self.assertEqual(self.cli("record", "--commit", SHA)[0], 2)

    def test_gh_failure_is_could_not_tell(self):
        def broken(_args):
            raise ct.GhFailed("boom")
        ct.gh = broken
        self.assertEqual(self.cli("record", "--commit", SHA)[0], 3)

    def test_compare_reports_change_and_one_sided_rows(self):
        self.record()
        self.jobs = [job("win (1/2)", 0, 1, 6), job("new", 0, 1, 2)]
        self.record(name="b.json")
        code, out, err = self.cli("compare", self.path("a.json"), self.path("b.json"))
        self.assertEqual(code, 0, err)
        self.assertIn("wall 11.0 -> 6.0 (-5.0, -45%)", out)
        self.assertIn("new: only in after", out)
        self.assertIn("t (3.12): only in before", out)
        code, out, _ = self.cli("show", self.path("a.json"))
        self.assertIn("| Pytest [push] | 11.0 | 16.0 | 10.0 | 5.0 | 3 |", out)

    def test_median_over_samples(self):
        data = self.record()
        other = json.loads(json.dumps(data["samples"][0]))
        other["workflows"][0]["wall"] = 31
        data["samples"].append(other)
        self.assertEqual(ct.summarise(data)[("Pytest", "push", "workflow", "")]["wall"], 21)


if __name__ == "__main__":
    sys.exit(unittest.main())
