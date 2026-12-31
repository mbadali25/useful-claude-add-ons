#!/usr/bin/env python3
"""Suite for scripts/preflight.py.

Every case works in a throwaway repository under a temp directory. That repository holds
the real gate-runner.py, ci-select.py, check-test-skips.py and gate-venv.py beside stub
checks, so a run is real but takes seconds. WSL is never started: the cases that need a
second platform replace the one function that finds it. Nothing is installed.

Needs pytest and pytest-xdist, as the gate runner's pytest steps do; without them the
suite exits 77 (NOT VERIFIED).

Run: python3 scripts/_test/preflight.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
COPIED = ("gate-runner.py", "ci-select.py", "check-test-skips.py", "gate-venv.py")
# Each stub check fails when its own file name is listed in fail.txt.
STUB = ("import os, sys\n"
        "sys.exit(1 if os.path.basename(__file__) in open('fail.txt').read().split() else 0)\n")
STUBS = ("scripts/check-marketplace.py", "scripts/check-changelog.py", "scripts/check-crew-docs.py",
         "scripts/check_instructions.py", "scripts/sync-updates.py", "scripts/check-tooling-pr.py",
         "scripts/run-pylint.py", "scripts/_test/tool.py", "docs/guides/crew/src/build.py",
         "docs/guides/crew/src/config_reference.py", "plugin/crew/hooks/scripts/crew_standards.py",
         "plugin/crew/hooks/scripts/crew_instructions.py")
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def load():
    spec = importlib.util.spec_from_file_location("preflight", os.path.join(SCRIPTS, "preflight.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


preflight = load()


def git(cwd: str, *args: str) -> str:
    done = subprocess.run(["git", "-C", cwd, *args], capture_output=True, encoding="utf-8",
                          check=False, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr}")
    return done.stdout.strip()


def write(root: str, path: str, text: str) -> None:
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


class Repo:
    """`work`, on branch `feat`, one commit ahead of its origin's main."""

    def __init__(self, tmp: str):
        self.origin, self.work = os.path.join(tmp, "origin.git"), os.path.join(tmp, "work")
        git(tmp, "init", "-q", "--bare", "-b", "main", self.origin)
        git(tmp, "init", "-q", "-b", "main", self.work)
        git(self.work, "remote", "add", "origin", self.origin)
        for name in COPIED:
            os.makedirs(os.path.join(self.work, "scripts"), exist_ok=True)
            shutil.copy(os.path.join(SCRIPTS, name), os.path.join(self.work, "scripts", name))
        for path in STUBS:
            write(self.work, path, STUB)
        for path in preflight.WHOLE_TREE:
            write(self.work, path, "def test_ok():\n    pass\n")
        write(self.work, "plugin/crew/tests/test_sendkeys_structural_gate.py",
              "def test_ok():\n    pass\n")
        write(self.work, "plugin/gizmoduck/pytest.ini", "[pytest]\n")
        write(self.work, "scripts/baselines/windows-skips.json", json.dumps(
            {"sets": {name: [] for name in ("default", "slow", "wallclock")}}))
        write(self.work, ".crew/verify.json", json.dumps({"rules": [
            {"paths": ["scripts/tool.py"], "run": ["python3 scripts/_test/tool.py"]},
            {"paths": ["plugin/crew/hooks/scripts/alpha.py"],
             "run": ["python3 -m pytest plugin/crew/tests/test_mapped.py -q"]}]}))
        write(self.work, "plugin/crew/tests/test_mapped.py", "def test_ok():\n    pass\n")
        write(self.work, "fail.txt", "")
        write(self.work, ".gitignore", ".work/\n__pycache__/\n")
        write(self.work, "shared.txt", "base\n")
        write(self.work, "ruff.toml", 'exclude = ["*"]\n')  # the stubs are not lint clean
        self.commit("main")
        git(self.work, "push", "-q", "origin", "main")
        git(self.work, "checkout", "-q", "-b", "feat")

    def commit(self, message: str) -> str:
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", message)
        return git(self.work, "rev-parse", "HEAD")

    def advance_main(self, path: str, text: str) -> str:
        """One more commit on origin's main, which `work` has not fetched."""
        other = self.work + "-other"
        git(os.path.dirname(self.work), "clone", "-q", self.origin, other)
        write(other, path, text)
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "main moved")
        git(other, "push", "-q", "origin", "main")
        return git(other, "rev-parse", "HEAD")

    def state(self) -> tuple:
        return (git(self.work, "rev-parse", "HEAD"), git(self.work, "symbolic-ref", "HEAD"),
                git(self.work, "status", "--porcelain"), git(self.work, "worktree", "list"),
                git(self.work, "for-each-ref", "refs/heads"))


class Case(unittest.TestCase):
    def setUp(self):
        # pylint: disable-next=consider-using-with
        temporary = tempfile.TemporaryDirectory(prefix="preflight-suite-", ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        holder = temporary.name
        self.tmp = os.path.join(holder, "tmp")
        os.mkdir(self.tmp)
        env = mock.patch.dict(os.environ, {**GIT_ENV, "HEAVY_RUN": "none", "CREW_GATE_VENV": "none"})
        env.start()
        self.addCleanup(env.stop)
        # The throwaway checkouts go here, so a case can see that none is left.
        temp = mock.patch.object(tempfile, "tempdir", self.tmp)
        temp.start()
        self.addCleanup(temp.stop)
        self.repo = Repo(holder)

    def run_it(self, *args: str, wsl=(None, "no wsl.exe on this machine")):
        out = io.StringIO()
        with mock.patch.object(preflight, "find_wsl", return_value=wsl), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = preflight.main(["--root", self.repo.work, *args])
        path = os.path.join(self.repo.work, ".work", "preflight",
                            git(self.repo.work, "rev-parse", "HEAD") + ".json")
        result = None
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                result = json.load(fh)
        return code, out.getvalue(), result

    def host(self, result) -> dict:
        leg = result["legs"][preflight.host_platform()]
        return {step["name"]: step for step in leg["steps"]}


class Runs(Case):
    def test_clean_change_runs_and_reports_the_other_platform_as_not_run(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        before = self.repo.state()
        code, out, result = self.run_it("--full")
        steps = self.host(result)
        for name in ("check-marketplace", "check-changelog", "check-crew-docs", "check-instructions",
                     "sync-updates", "rules-fresh", "standards-export", "suite-tool", "pytest-crew"):
            self.assertEqual(steps[name]["state"], "PASS", (name, out))
        other = preflight.other_platform()
        self.assertEqual(result["legs"][other]["state"], "NOT RUN")
        self.assertIn(f"{other}: NOT RUN", out)
        self.assertEqual(result["overall"], "INCOMPLETE", out)
        self.assertEqual(code, 3)
        self.assertEqual(self.repo.state(), before)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_the_default_runs_direct_tests_and_lists_the_rest_as_not_run(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        write(self.repo.work, "plugin/crew/hooks/scripts/alpha.py", "x = 1\n")
        write(self.repo.work, "plugin/crew/tests/test_alpha.py", "def test_ok():\n    pass\n")
        self.repo.commit("both")
        _, out, result = self.run_it()
        steps, leg = self.host(result), result["legs"][preflight.host_platform()]
        self.assertEqual((steps["suite-tool"]["state"], steps["pytest-crew"]["state"]), ("PASS", "PASS"), out)
        self.assertIn("plugin/crew/tests/test_alpha.py", steps["pytest-crew"]["argv"])
        for name in ("plugin/crew/tests/test_mapped.py", *preflight.WHOLE_TREE):
            self.assertNotIn(name, steps["pytest-crew"]["argv"])
            self.assertIn(name, leg["not_run"])
        self.assertIn("NOT RUN, --full runs them", out)
        self.assertIn("plugin/crew/tests/test_mapped.py", out)
        self.assertIs(result["full"], False)

    def test_the_default_without_a_crew_test_does_not_claim_the_skip_comparison(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        _, out, result = self.run_it()
        self.assertNotIn("known-skips", self.host(result))
        if os.name == "nt":
            self.assertIn("known-skips", result["legs"]["windows"]["not_run"], out)

    def test_the_checkout_has_lf_whatever_git_is_configured_to_do(self):
        """Git for Windows turns core.autocrlf on, and the generated-file checks need LF."""
        write(self.repo.work, "scripts/_test/eol.py",
              "import sys\nsys.exit(b'\\r' in open('shared.txt', 'rb').read())\n")
        self.repo.commit("eol")
        config = os.path.join(os.path.dirname(self.tmp), "gitconfig")
        with open(config, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("[core]\n\tautocrlf = true\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": config}):
            _, out, result = self.run_it()
        self.assertEqual(self.host(result)["suite-eol"]["state"], "PASS", out)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_another_user_can_read_the_checkout(self):
        """Some suites drop root's privileges; mkdtemp's 0700 would hide the tree from them."""
        with preflight.throwaway() as folder:
            self.assertEqual(os.stat(folder).st_mode & 0o777, 0o755)

    def test_every_failing_check_is_reported_in_one_run(self):
        write(self.repo.work, "fail.txt", "check-changelog.py crew_instructions.py tool.py")
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("broken")
        code, out, result = self.run_it()
        steps = self.host(result)
        self.assertEqual(code, 1)
        for name in ("check-changelog", "rules-fresh", "suite-tool"):
            self.assertEqual(steps[name]["state"], "FAIL", out)
        self.assertEqual(steps["check-marketplace"]["state"], "PASS")

    def test_a_failing_changed_test_fails_the_run(self):
        write(self.repo.work, "plugin/crew/tests/test_new.py", "def test_no():\n    assert False\n")
        self.repo.commit("bad test")
        code, out, result = self.run_it()
        self.assertEqual(self.host(result)["pytest-crew"]["state"], "FAIL", out)
        self.assertEqual(code, 1)

    def test_it_tests_the_merge_with_a_main_that_moved(self):
        """Green on the branch alone, red with main: only the merge shows it."""
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        moved = self.repo.advance_main("fail.txt", "tool.py")
        code, out, result = self.run_it()
        self.assertEqual(result["main"], moved)
        self.assertEqual(self.host(result)["suite-tool"]["state"], "FAIL", out)
        self.assertEqual(code, 1)

    def test_a_conflict_with_main_fails_and_names_the_file(self):
        write(self.repo.work, "shared.txt", "ours\n")
        self.repo.commit("ours")
        self.repo.advance_main("shared.txt", "theirs\n")
        before = self.repo.state()
        code, out, result = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("shared.txt", out)
        self.assertEqual(self.host(result)["merge"]["state"], "FAIL")
        self.assertEqual(self.repo.state(), before)

    def test_a_failed_fetch_is_not_run_never_a_pass(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        git(self.repo.work, "remote", "set-url", "origin", os.path.join(self.tmp, "gone.git"))
        code, out, result = self.run_it()
        self.assertEqual(code, 3)
        self.assertEqual(result["fetch"]["state"], "NOT RUN")
        self.assertIn("fetch: NOT RUN", out)

    def test_uncommitted_work_is_named_as_not_covered(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        write(self.repo.work, "scripts/tool.py", "x = 2\n")
        _, out, result = self.run_it()
        self.assertEqual(result["uncommitted"], ["scripts/tool.py"])
        self.assertIn("NOT covered", out)

    def test_nothing_ahead_of_main_is_refused(self):
        code, out, _ = self.run_it()
        self.assertEqual(code, 2)
        self.assertIn("nothing", out)

    def test_build_stage_defers_only_the_version_bump(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        for stage, wanted in (("build", True), ("land", False)):
            _, out, result = self.run_it("--stage", stage)
            argv = self.host(result)["check-marketplace"]["argv"]
            self.assertEqual("--pending-bump" in argv, wanted, stage)
            self.assertEqual("version bump is still owed" in out, wanted, stage)

    def test_two_runs_in_the_same_second_keep_separate_output(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        with mock.patch.object(preflight, "datetime") as clock:
            clock.now.return_value.strftime.return_value = "20261230T000000Z"
            codes = [self.run_it()[0] for _ in range(2)]
        self.assertEqual(codes[0], codes[1])
        base = os.path.join(self.repo.work, ".work", "preflight")
        self.assertEqual(sum("20261230T000000Z" in name for name in os.listdir(base)), 2)

    def test_plan_runs_nothing(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        code, out, result = self.run_it("--plan")
        self.assertEqual(code, 0)
        self.assertIsNone(result)
        self.assertIn("suite-tool", out)


class KnownSkips(Case):
    """The Windows comparison, on a JUnit a run wrote. The platform is an argument, so these
    run everywhere."""

    def junit(self, body: str) -> str:
        out = os.path.join(self.tmp, "out")
        write(out, "junit/crew-windows-core/junit.xml", f"<testsuites><testsuite>{body}</testsuite></testsuites>")
        return out

    SKIPPED = '<testcase classname="plugin.crew.tests.test_a" name="test_s"><skipped message="why"/></testcase>'

    def test_an_unlisted_skip_fails(self):
        step = preflight.known_skips(self.repo.work, self.junit(self.SKIPPED), "PASS")
        self.assertEqual(step["state"], "FAIL")
        self.assertIn("test_a::test_s", step["reason"])

    def test_a_listed_skip_passes(self):
        write(self.repo.work, "scripts/baselines/windows-skips.json", json.dumps({"sets": {
            "default": [{"reason": "why", "tests": ["plugin.crew.tests.test_a::test_s"]}],
            "slow": [], "wallclock": []}}))
        step = preflight.known_skips(self.repo.work, self.junit(self.SKIPPED), "PASS")
        self.assertEqual(step["state"], "PASS", step)

    def test_no_test_result_is_not_a_pass(self):
        for state in ("NOT RUN", "PASS"):
            step = preflight.known_skips(self.repo.work, os.path.join(self.tmp, "none"), state)
            self.assertNotEqual(step["state"], "PASS", state)


class Selection(Case):
    def pick(self, *paths: str, full: bool = True) -> dict:
        for path in paths:
            if not os.path.exists(os.path.join(self.repo.work, path)):
                write(self.repo.work, path, "")
        return preflight.select_tests(self.repo.work, list(paths), full)

    def test_changed_named_and_mapped_crew_tests(self):
        write(self.repo.work, "plugin/crew/tests/test_alpha_more.py", "")
        write(self.repo.work, "plugin/crew/tests/test_alphabet.py", "")
        got = self.pick("plugin/crew/hooks/scripts/alpha.py", "plugin/crew/tests/test_changed.py")
        for name in ("test_changed", "test_alpha_more", "test_mapped", "test_sabotage_harness"):
            self.assertIn(f"plugin/crew/tests/{name}.py", got["crew"])
        self.assertNotIn("plugin/crew/tests/test_alphabet.py", got["crew"])

    def test_a_deleted_test_is_not_run(self):
        got = preflight.select_tests(self.repo.work, ["plugin/crew/tests/test_gone.py"], full=True)
        self.assertNotIn("plugin/crew/tests/test_gone.py", got["crew"])

    def test_a_changed_script_suite_and_a_mapped_one(self):
        write(self.repo.work, "scripts/_test/other.sh", "")
        got = self.pick("scripts/_test/other.sh", "scripts/tool.py")
        self.assertEqual(got["suites"], ["scripts/_test/other.sh", "scripts/_test/tool.py"])

    def test_a_changed_component_runs_its_own_gate_runner_steps(self):
        got = self.pick("skills/jira-manager/scripts/x.sh")
        self.assertIn("jira-manager-jq-absence", got["steps"])

    def test_a_changed_combined_component_runs_its_directory(self):
        self.assertIn("skills/notify/tests/", self.pick("skills/notify/scripts/x.py")["dirs"])

    def test_the_default_picks_only_tests_named_after_the_change(self):
        for name in ("test_x.py", "test_x_more.py", "test_xylophone.py"):
            write(self.repo.work, f"skills/notify/tests/{name}", "")
        got = self.pick("skills/notify/scripts/x.py", "scripts/tool.py", "rust/odd.rs",
                        "plugin/crew/hooks/scripts/alpha.py", full=False)
        self.assertEqual(got["dirs"], ["skills/notify/tests/test_x.py", "skills/notify/tests/test_x_more.py"])
        self.assertEqual(got["suites"], ["scripts/_test/tool.py"])
        self.assertEqual((got["crew"], got["steps"]), ([], []))
        self.assertIn("other tests in skills/notify/tests/", got["not_run"])
        self.assertIn("plugin/crew/tests/test_mapped.py", got["not_run"])
        self.assertEqual(got["unmatched"], ["rust/odd.rs", "plugin/crew/hooks/scripts/alpha.py"])

    def test_a_test_that_scans_the_changed_folder_is_picked_in_both_modes(self):
        pin, size = (f"plugin/crew/tests/{name}.py" for name in ("test_msys_tmp_pin", "test_complexity"))
        for path in (pin, size):
            write(self.repo.work, path, "")
        for full in (True, False):
            self.assertIn(pin, self.pick("plugin/crew/tests/test_new.py", full=full)["crew"])
            self.assertIn(size, self.pick("plugin/crew/hooks/scripts/alpha.py", full=full)["crew"])
            self.assertNotIn(pin, self.pick("scripts/tool.py", full=full)["crew"])

    def test_the_default_lists_a_component_step_it_leaves_out(self):
        got = self.pick("skills/jira-manager/scripts/x.sh", full=False)
        self.assertEqual(got["steps"], [])
        self.assertIn("jira-manager-jq-absence", got["not_run"])

    def test_the_full_selection_leaves_nothing_out(self):
        self.assertEqual(self.pick("skills/jira-manager/scripts/x.sh", "scripts/tool.py")["not_run"], [])

    def test_a_path_no_test_covers_is_listed(self):
        self.assertIn("rust/odd.rs", self.pick("rust/odd.rs", "scripts/tool.py")["unmatched"])
        self.assertNotIn("scripts/tool.py", self.pick("rust/odd.rs", "scripts/tool.py")["unmatched"])


class NotRunTests(Case):
    """A test that did not run is never inside a pass, and a selection with nothing to run
    is not a failure."""

    MIXED = ("import pytest\n\ndef test_ok():\n    pass\n\n"
             "@pytest.mark.wallclock\ndef test_timed():\n    assert False\n\n"
             "@pytest.mark.slow\ndef test_slow():\n    assert False\n")
    # As crew's conftest deselects `slow` and `quarantine`; under -n only the workers see it.
    CONFTEST = ("def pytest_collection_modifyitems(config, items):\n"
                "    drop = [item for item in items if item.get_closest_marker('slow')]\n"
                "    if drop:\n"
                "        config.hook.pytest_deselected(items=drop)\n"
                "        items[:] = [item for item in items if item not in drop]\n")

    def leg(self, result) -> dict:
        return result["legs"][preflight.host_platform()]

    def test_deselected_tests_are_not_run_and_the_leg_is_not_a_pass(self):
        write(self.repo.work, "plugin/crew/tests/conftest.py", self.CONFTEST)
        write(self.repo.work, "plugin/crew/tests/test_new.py", self.MIXED)
        self.repo.commit("mixed")
        for args in ((), ("--full",)):
            code, out, result = self.run_it(*args)
            steps, leg = self.host(result), self.leg(result)
            self.assertEqual(steps["pytest-crew"]["state"], "PASS", out)
            step = steps["deselected-pytest-crew"]
            self.assertEqual(step["state"], "NOT RUN", out)
            self.assertIn("2 tests deselected", step["reason"])
            self.assertEqual(leg["state"], "INCOMPLETE", out)
            both = {"windows": leg, "linux": leg}
            self.assertEqual(preflight.verdict({"state": "PASS"}, both, bool(args))[0], "INCOMPLETE")
            self.assertEqual(code, 3)

    def test_nothing_deselected_adds_no_step(self):
        write(self.repo.work, "plugin/crew/tests/test_new.py", "def test_ok():\n    pass\n")
        self.repo.commit("plain")
        _, out, result = self.run_it()
        self.assertEqual([name for name in self.host(result) if "deselected" in name or name == "tests"], [], out)

    def test_a_changed_file_of_only_deselected_tests_is_not_a_failure(self):
        write(self.repo.work, "plugin/crew/tests/test_new.py",
              "import pytest\n\n@pytest.mark.wallclock\ndef test_timed():\n    pass\n")
        self.repo.commit("only wallclock")
        code, out, result = self.run_it()
        steps = self.host(result)
        self.assertEqual(steps["pytest-crew"]["state"], "NOT RUN", out)
        self.assertIn("no tests selected", steps["pytest-crew"]["reason"])
        self.assertIn("1 tests deselected", steps["deselected-pytest-crew"]["reason"])
        self.assertEqual(self.leg(result)["state"], "NOT RUN", out)
        self.assertEqual(code, 3, out)

    def test_a_leg_with_no_test_selected_is_not_run(self):
        write(self.repo.work, "rust/odd.rs", "")
        self.repo.commit("no test")
        _, out, result = self.run_it()
        leg = self.leg(result)
        self.assertEqual((leg["state"], leg["reason"]), ("NOT RUN", "no tests selected"), out)

    def test_a_leg_whose_tests_were_all_skipped_is_not_run(self):
        write(self.repo.work, "plugin/crew/tests/test_new.py",
              "import pytest\n\n@pytest.mark.skip(reason='elsewhere')\ndef test_no():\n    pass\n")
        write(self.repo.work, "scripts/baselines/windows-skips.json", json.dumps({"sets": {
            "default": [{"reason": "elsewhere", "tests": ["plugin.crew.tests.test_new::test_no"]}],
            "slow": [], "wallclock": []}}))
        self.repo.commit("skipped")
        _, out, result = self.run_it()
        self.assertEqual(self.leg(result)["state"], "NOT RUN", out)

    def test_a_count_that_could_not_be_read_is_not_zero(self):
        step = preflight.deselected(self.tmp, preflight.step_result("collect-pytest-crew", "PASS"))
        self.assertEqual(step["state"], "NOT RUN", step)


class Verdict(unittest.TestCase):
    @staticmethod
    def leg(*states: str) -> dict:
        return {"state": preflight.leg_state([{"state": s} for s in states]), "tree": "t"}

    def test_only_everything_run_and_green_is_a_pass(self):
        ok = {"state": "PASS", "reason": ""}
        table = ((("PASS",), ("PASS",), "PASS", 0), (("PASS",), ("NOT RUN",), "INCOMPLETE", 3),
                 (("PASS", "NOT RUN"), ("PASS",), "INCOMPLETE", 3), (("PASS",), (), "INCOMPLETE", 3),
                 (("PASS",), ("FAIL",), "FAIL", 1), (("NOT RUN", "FAIL"), ("PASS",), "FAIL", 1))
        for windows, linux, overall, code in table:
            legs = {"windows": self.leg(*windows), "linux": self.leg(*linux)}
            self.assertEqual(preflight.verdict(ok, legs, full=True), (overall, code), (windows, linux))

    def test_a_green_default_run_is_a_quick_pass_not_a_pass(self):
        ok, green = {"state": "PASS"}, {"windows": self.leg("PASS"), "linux": self.leg("PASS")}
        self.assertEqual(preflight.verdict(ok, green, full=False), ("QUICK PASS", 0))
        red = {**green, "linux": self.leg("PASS", "FAIL")}
        self.assertEqual(preflight.verdict(ok, red, full=False), ("FAIL", 1))

    def test_a_missing_leg_or_a_failed_fetch_is_never_a_pass(self):
        ok, bad = {"state": "PASS"}, {"state": "NOT RUN"}
        one = {"windows": self.leg("PASS")}
        both = {**one, "linux": self.leg("PASS")}
        self.assertEqual(preflight.verdict(ok, one, full=False)[0], "INCOMPLETE")
        self.assertEqual(preflight.verdict(bad, both, full=False)[0], "INCOMPLETE")

    def test_legs_that_tested_different_trees_are_never_a_pass(self):
        legs = {"windows": self.leg("PASS"), "linux": {**self.leg("PASS"), "tree": "other"}}
        self.assertEqual(preflight.verdict({"state": "PASS"}, legs, full=False)[0], "INCOMPLETE")


class RunnerStatus(unittest.TestCase):
    def test_a_status_write_outlasts_a_reader(self):
        """gate-runner.py's outer process reads the file its inner one replaces. Windows refuses
        the replace while a reader has it open, which ended a whole group of steps. Its own suite
        does not run on Windows, so the case is here."""
        gate = preflight.load(preflight.REPO, "scripts/gate-runner.py")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "status.json")
            gate.write_status(path, {"n": 1})
            reader = open(path, encoding="utf-8")  # pylint: disable=consider-using-with
            closing = threading.Timer(0.3, reader.close)
            closing.start()
            try:
                gate.write_status(path, {"n": 2})
            finally:
                closing.join()
                reader.close()
            self.assertEqual(gate.read_json(path), {"n": 2})
            self.assertEqual(os.listdir(tmp), ["status.json"])


class LinuxLeg(unittest.TestCase):
    def test_wsl_that_dies_or_writes_nothing_is_not_run(self):
        """The second platform's exit code alone never makes it a pass."""
        with tempfile.TemporaryDirectory() as tmp:
            for argv in ([sys.executable, "-c", "raise SystemExit(0)"],
                         [sys.executable, "-c", "raise SystemExit(9)"], [os.path.join(tmp, "absent")]):
                leg = preflight.read_leg(argv, tmp, timeout=60)
                self.assertEqual(leg["state"], "NOT RUN", argv)
                self.assertTrue(leg["reason"])

    def test_no_wsl_gives_a_reason(self):
        with mock.patch.object(preflight.shutil, "which", return_value=None):
            found, reason = preflight.find_wsl()
        self.assertIsNone(found)
        self.assertTrue(reason)


def main() -> int:
    missing = [m for m in ("pytest", "xdist") if importlib.util.find_spec(m) is None]
    if missing:
        print(f"preflight suite: {', '.join(missing)} not importable; NOT VERIFIED")
        return 77
    return 0 if unittest.main(argv=[sys.argv[0], *sys.argv[1:]], exit=False).result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
