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

import concurrent.futures
import contextlib
import importlib.util
import io
import itertools
import json
import os
import pathlib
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
# Each stub check fails when its own file name is listed in fail.txt, and prints a suite's count.
STUB = ("import os, sys\n"
        "bad = os.path.basename(__file__) in open('fail.txt').read().split()\n"
        "print('0 passed, 1 failed' if bad else '1 passed, 0 failed')\n"
        "sys.exit(bad)\n")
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
        write(self.work, "scripts/baselines/linux-skips.json", json.dumps({"sets": {"combined": []}}))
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


def cleanup(folder: str, case: str) -> None:
    if not preflight.remove_tree(folder):
        try:
            names = ascii(os.listdir(folder))
        except OSError:
            names = "could not tell"
        print(f"{case} left {folder}: {names}", file=sys.stderr)


class Case(unittest.TestCase):
    def setUp(self):
        holder = tempfile.mkdtemp(prefix="preflight-suite-")
        self.addCleanup(cleanup, holder, self.id())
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


class StepTemp(Case):
    def test_leftovers(self):
        write(self.repo.work, "scripts/_test/tool.py", """import os, pathlib, tempfile
root = tempfile.gettempdir()
if os.name == 'nt':
    assert root == os.environ['TMPDIR'] and os.path.basename(root).startswith('gstep-')
    assert all(os.getenv(key) != root for key in ('TMP', 'TEMP'))
pathlib.Path(root, 'crumb').touch()
print('1 passed, 0 failed')
""")
        self.repo.commit("suite")
        with mock.patch.dict(os.environ, TMPDIR=self.tmp):
            _, out, result = self.run_it()
        self.assertEqual(self.host(result)["suite-tool"]["state"], "PASS", out)
        base = pathlib.Path(self.repo.work, ".work", "preflight")
        path, = base.glob(f"*/{preflight.host_platform()}/gate/status.json")
        rows = json.loads(path.read_bytes())["steps"]
        temp = next(row["temp"] for row in rows if row["name"] == "suite-tool")
        self.assertEqual((temp["state"], temp["names"], temp["root"]), ("left", ["crumb"], None))
        self.assertEqual(os.listdir(self.tmp), [])


class TempCleanup(unittest.TestCase):
    def test_cleanup_reports_folder(self):
        folder = tempfile.mkdtemp()
        err = io.StringIO()
        with open(os.path.join(folder, "held"), "wb"), contextlib.redirect_stderr(err), \
                mock.patch.object(preflight.time, "sleep"), contextlib.ExitStack() as stack:
            if os.name != "nt":
                stack.enter_context(mock.patch.object(shutil, "rmtree"))
            cleanup(folder, self.id())
        self.assertTrue(preflight.remove_tree(folder))
        for part in (folder, self.id(), "held"):
            self.assertIn(part, err.getvalue())

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_held_file(self):
        runner = preflight.load(preflight.REPO, "scripts/gate-runner.py")
        root = tempfile.mkdtemp()
        self.addCleanup(cleanup, root, self.id())
        with open(os.path.join(root, "held"), "wb"):
            temp = runner.finish_temp(root)
            self.assertEqual((temp["state"], temp["root"]), ("left", root))

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_junction(self):
        runner = preflight.load(preflight.REPO, "scripts/gate-runner.py")
        root = tempfile.mkdtemp()
        self.addCleanup(cleanup, root, self.id())
        target = tempfile.mkdtemp()
        self.addCleanup(cleanup, target, self.id())
        write(target, "keep", "safe")
        done = subprocess.run([shutil.which("cmd.exe"), "/d", "/c", "mklink", "/J", "j", target],
                              cwd=root, check=False, capture_output=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIsNone(runner.finish_temp(root)["root"])
        self.assertTrue(os.path.isfile(os.path.join(target, "keep")))


class Runs(Case):
    def test_tar_round_trip(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        _, out, result = self.run_it()
        self.assertEqual(self.host(result)["tar-round-trip"]["state"], "PASS", out)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_tar_round_trip_needs_force_local(self):
        script = preflight.TAR_ROUND_TRIP
        self.assertIn("--force-local ", script)
        env = preflight.leg_env()
        bash = shutil.which("bash", path=env["PATH"])
        self.assertIsNotNone(bash)
        # GNU tar only treats a colon before the first slash as a remote host.
        folder = pathlib.Path(self.tmp, "archive").as_posix() if os.name == "nt" else "a:b"
        for command in (script, script.replace("--force-local ", "")):
            done = subprocess.run([bash, "-c", command, "tar-round-trip", folder],
                                  env=env, cwd=self.repo.work, capture_output=True,
                                  timeout=30, check=False)
            if command == script:
                self.assertEqual(done.returncode, 0, done.stderr)
            else:
                self.assertNotIn(done.returncode, (0, 77), done.stderr)

    def test_missing_tar_is_not_run(self):
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        script = preflight.TAR_ROUND_TRIP.replace("tar ", "no-such-preflight-tar ")
        with mock.patch.object(preflight, "TAR_ROUND_TRIP", script):
            _, out, result = self.run_it()
        self.assertEqual(self.host(result)["tar-round-trip"]["state"], "NOT RUN", out)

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
              "import sys\nprint('1 cases')\nsys.exit(b'\\r' in open('shared.txt', 'rb').read())\n")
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

    def test_a_shallow_source_is_refused(self):
        """The throwaway checkout borrows objects, not .git/shallow, so history checks skip."""
        shallow = self.repo.work + "-shallow"
        git(os.path.dirname(shallow), "clone", "-q", "--depth", "1",
            pathlib.Path(self.repo.origin).as_uri(), shallow)
        self.repo.work = shallow
        git(shallow, "checkout", "-q", "-b", "feat")
        write(shallow, "scripts/tool.py", "x = 1\n")
        self.repo.commit("tool")
        code, out, result = self.run_it()
        self.assertEqual(code, 2, out)
        self.assertIn("shallow", out)
        self.assertIsNone(result)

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
        step = preflight.known_skips(self.repo.work, self.junit(self.SKIPPED), {"ran": 0, "skipped": 1})
        self.assertEqual(step["state"], "FAIL")
        self.assertIn("test_a::test_s", step["reason"])

    def test_a_listed_skip_passes(self):
        write(self.repo.work, "scripts/baselines/windows-skips.json", json.dumps({"sets": {
            "default": [{"reason": "why", "tests": ["plugin.crew.tests.test_a::test_s"]}],
            "slow": [], "wallclock": []}}))
        step = preflight.known_skips(self.repo.work, self.junit(self.SKIPPED), {"ran": 1, "skipped": 1})
        self.assertEqual(step["state"], "PASS", step)

    def test_no_test_result_is_not_a_pass(self):
        for crew in ({}, {"ran": 0, "skipped": 0}, {"ran": 3, "skipped": 0}):
            step = preflight.known_skips(self.repo.work, os.path.join(self.tmp, "none"), crew)
            self.assertNotEqual(step["state"], "PASS", crew)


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


OK = "def test_ok():\n    pass\n\n\n"
MARKED = "import pytest\n\n\n@pytest.mark.{}\ndef test_x():\n    {}\n\n\n"
UNIT = ("import unittest\n\n\nclass T(unittest.TestCase):\n"
        "    def test_a(self):\n        {}\n\n    def test_b(self):\n        {}\n\n\nunittest.main()\n")
SKIPPED, HANG = "self.skipTest('no tool')", "import time\ntime.sleep(600)\n"
UNLISTED = "FAIL" if os.name == "nt" else None  # there known-skips fails an unlisted crew skip, as CI does


class EveryInput(Case):
    """Every way a step can end, through the real gate-runner.py, pytest and unittest, with the
    state it must have, its leg's state and the exit code beside a green leg on the other platform.
    A row here is the specification: preflight.py may give a PASS to the rows marked so only."""

    # name: (test file, step state, leg state). A second file that passes: see BESIDE.
    PYTEST = {
        "passed": (OK, "PASS", "PASS"),
        "failed": ("def test_no():\n    assert False\n", "FAIL", "FAIL"),
        "listed skip beside a pass": (OK + MARKED.format("skip(reason='listed')", "pass"), "PASS", "PASS"),
        "only a listed skip": (MARKED.format("skip(reason='listed')", "pass"), "NOT RUN", "NOT RUN"),
        "unlisted skip beside a pass": (OK + MARKED.format("skip(reason='new')", "pass"),
                                        "INCOMPLETE", UNLISTED or "INCOMPLETE"),
        "only an unlisted skip": (MARKED.format("skip(reason='new')", "pass"), "NOT RUN", UNLISTED or "NOT RUN"),
        "xfail beside a pass": (OK + MARKED.format("xfail", "assert False"), "INCOMPLETE", UNLISTED or "INCOMPLETE"),
        "importorskip": ("import pytest\npytest.importorskip('no_such_module')\n\n\n" + OK,
                         "NOT RUN", UNLISTED or "NOT RUN"),
        "importorskip beside a pass": ("import pytest\npytest.importorskip('no_such_module')\n\n\n" + OK,
                                       "INCOMPLETE", UNLISTED or "INCOMPLETE"),
        "deselected beside a pass": (OK + MARKED.format("wallclock", "assert False"), "INCOMPLETE", "INCOMPLETE"),
        "deselected by conftest": (OK + MARKED.format("slow", "assert False"), "INCOMPLETE", "INCOMPLETE"),
        "only deselected": (MARKED.format("wallclock", "assert False"), "NOT RUN", "NOT RUN"),
        "0 collected": ("x = 1\n", "NOT RUN", "NOT RUN"),
        "collection error": ("raise RuntimeError('no')\n", "FAIL", "FAIL"),
        "crash": ("import os\n\n\ndef test_crash():\n    os._exit(0)\n", "FAIL", "FAIL"),
        "timeout": ("import time\n\n\ndef test_hang():\n    time.sleep(600)\n", "NOT RUN", "NOT RUN"),
    }
    BESIDE = ("importorskip beside a pass",)
    LISTED = ("listed skip beside a pass", "only a listed skip")
    SUITES = {
        "passed": ("print('2 passed, 0 failed')\n", "PASS", "PASS"),
        "passed, unittest": (UNIT.format("pass", "pass"), "PASS", "PASS"),
        "failed": ("print('1 passed, 1 failed')\nraise SystemExit(1)\n", "FAIL", "FAIL"),
        "failed with exit 0": ("print('1 passed, 1 failed')\n", "FAIL", "FAIL"),
        "one case skipped": ("print('SKIP: no pwsh')\nprint('2 passed, 0 failed')\n", "INCOMPLETE", "INCOMPLETE"),
        "one case counted as not run": ("print('2 passed, 0 failed, 1 not run')\n", "INCOMPLETE", "INCOMPLETE"),
        "one case skipped, unittest": (UNIT.format("pass", SKIPPED), "INCOMPLETE", "INCOMPLETE"),
        "a check skipped for missing history": (
            "print('  note: no history for marketplace.json - skipping the version-drift check')\n"
            "print('2 passed, 0 failed')\n", "NOT RUN", "NOT RUN"),
        "everything skipped": ("print('\\x1b[90mSKIPPED: needs Windows\\x1b[0m')\n", "NOT RUN", "NOT RUN"),
        "everything skipped, unittest": (UNIT.format(SKIPPED, SKIPPED), "NOT RUN", "NOT RUN"),
        "0 ran": ("print('0 passed, 0 failed')\n", "NOT RUN", "NOT RUN"),
        "0 ran, unittest": ("import unittest\nunittest.main()\n", "NOT RUN", "NOT RUN"),
        "exit 0 and silent": ("x = 1\n", "NOT RUN", "NOT RUN"),
        "exit 77": ("print('2 passed, 0 failed')\nraise SystemExit(77)\n", "NOT RUN", "NOT RUN"),
        "crash": ("print('2 passed, 0 failed')\nraise RuntimeError('no')\n", "FAIL", "FAIL"),
        "timeout": ("print('2 passed, 0 failed', flush=True)\n" + HANG, "NOT RUN", "NOT RUN"),
        "tool missing": ("print('2 passed, 0 failed')\n", "NOT RUN", "NOT RUN"),
    }
    # As crew's conftest deselects `slow` and `quarantine`; under -n only the workers see it.
    CONFTEST = ("def pytest_collection_modifyitems(config, items):\n"
                "    drop = [item for item in items if item.get_closest_marker('slow')]\n"
                "    if drop:\n"
                "        config.hook.pytest_deselected(items=drop)\n"
                "        items[:] = [item for item in items if item not in drop]\n")

    def commit(self, files: dict) -> str:
        git(self.repo.work, "checkout", "-q", "-f", "--detach", "main")
        for path, text in files.items():
            write(self.repo.work, path, text)
        return self.repo.commit("row")

    def rows(self):
        """(kind, name, head, expected step state or None, expected leg state)"""
        tests = "plugin/crew/tests/"
        listed = [f"{module}::test_x" for module in ("plugin.crew.tests.test_new", "test_new")]
        for name, (text, step, leg) in self.PYTEST.items():
            files = {tests + "test_new.py": text, tests + "conftest.py": self.CONFTEST}
            if name in self.BESIDE:
                files[tests + "test_other.py"] = OK
            if name in self.LISTED:
                group = [{"reason": "listed", "tests": listed}]
                files["scripts/baselines/windows-skips.json"] = json.dumps(
                    {"sets": {"default": group, "slow": [], "wallclock": []}})
                files["scripts/baselines/linux-skips.json"] = json.dumps({"sets": {"combined": group}})
            yield "pytest-crew", name, self.commit(files), step, leg
        for name, (text, step, leg) in self.SUITES.items():
            yield "suite-new", name, self.commit({"scripts/_test/new.py": text}), step, leg
        yield "", "no tests selected", self.commit({"rust/odd.rs": ""}), None, "NOT RUN"

    def test_every_input_state(self):
        rows = list(self.rows())
        git(self.repo.work, "checkout", "-q", "feat")
        build = preflight.build_table

        def run(row):
            kind, name, head, _, _ = row
            out = tempfile.mkdtemp(prefix="row-", dir=self.tmp)
            job = {"source": os.path.join(self.repo.work, ".git"), "head": head, "stage": "land", "quick": False,
                   "full": False, "main": git(self.repo.work, "rev-parse", "main")}

            def table(*args):
                steps = build(*args)
                for step in steps if name in ("timeout", "tool missing") else ():
                    step.update({"timeout": 5} if name == "timeout" else {"needs": ["no-such-tool"]})
                return steps

            return row, preflight.run_leg(job, out, build=table), kind

        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            done = list(pool.map(run, rows))
        codes = {"PASS": ("QUICK PASS", 0), "FAIL": ("FAIL", 1)}
        for (_, name, _, step_state, leg_state), leg, kind in done:
            with self.subTest(step=kind, input=name):
                steps = {step["name"]: step for step in leg["steps"]}
                if step_state:
                    self.assertEqual(steps[kind]["state"], step_state, steps)
                    self.assertTrue(step_state == "PASS" or steps[kind]["reason"], steps)
                self.assertEqual(leg["state"], leg_state, steps)
                green = {"tree": leg["tree"], "steps": [{"state": "PASS", "ran": 1}]}
                legs = {preflight.host_platform(): leg, preflight.other_platform(): green}
                want = codes.get(leg_state, ("INCOMPLETE", 3))
                self.assertEqual(preflight.verdict({"state": "PASS"}, legs, full=False), want, steps)


class NotRunTests(Case):
    def test_a_partial_run_ends_with_exit_3_and_says_why(self):
        write(self.repo.work, "plugin/crew/tests/test_new.py", OK + MARKED.format("wallclock", "assert False"))
        self.repo.commit("mixed")
        for args in ((), ("--full",)):
            code, out, result = self.run_it(*args)
            self.assertIn("1 tests deselected", self.host(result)["pytest-crew"]["reason"], out)
            self.assertEqual((result["legs"][preflight.host_platform()]["state"], code), ("INCOMPLETE", 3), out)

    def test_a_leg_without_a_test_says_which_kind(self):
        write(self.repo.work, "rust/odd.rs", "")
        self.repo.commit("no test")
        _, out, result = self.run_it()
        leg = result["legs"][preflight.host_platform()]
        self.assertEqual((leg["state"], leg["reason"]), ("NOT RUN", "no tests selected"), out)


class OnMain(Case):
    """CLDDEV-413: a failing test step is run on origin/main too. What that shows is a note beside the
    failure: the step stays a FAIL and the exit code 1, whatever main does."""

    TEST, SUITE = "plugin/crew/tests/test_new.py", "scripts/_test/new.py"

    def broken(self, path: str, text: str) -> None:
        """`path` fails on main; the branch changes the script it is named after."""
        self.repo.advance_main(path, text)
        write(self.repo.work, "plugin/crew/hooks/scripts/new.py" if path == self.TEST else "scripts/new.py", "")
        write(self.repo.work, "detail.txt", "other")

    def check(self, step: str = "suite-new") -> str:
        """The note on a step, which must have failed the run."""
        self.repo.commit("row")
        code, out, result = self.run_it()
        got = self.host(result)[step]
        self.assertEqual((got["state"], result["overall"], code), ("FAIL", "FAIL", 1), out)
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertIn(got.get("on_main", ""), out)
        return got.get("on_main", "")

    def test_a_test_that_fails_on_main_too_is_a_failure_with_a_note(self):
        self.broken(self.TEST, "import os\n\n\ndef test_old():\n    assert 1 == 2\n\n\n"
                               "def test_mine():\n    assert not os.path.exists('detail.txt')\n\n\n" + OK)
        note = self.check("pytest-crew")
        self.assertRegex(note, r"^main also fails here, 1 of 2: \S*test_new::test_old$")

    def test_values_that_pytest_shortens_hide_no_failure(self):
        """Both reports read alike: the difference is in the part that pytest leaves out."""
        self.broken(self.TEST, "import os\n\n\ndef test_old():\n    seen = list(range(5000))\n"
                               "    seen[2500] = os.path.exists('detail.txt')\n    assert not seen\n")
        self.assertIn("main also fails here, 1 of 1", self.check("pytest-crew"))

    def test_a_suite_that_fails_on_main_too_is_a_failure_with_a_note(self):
        self.broken(self.SUITE, "print('  FAIL  a case')\nprint('2 passed, 1 FAILED')\nraise SystemExit(1)\n")
        self.assertEqual(self.check(), "main also fails here (exit 1)")

    def test_a_failure_that_main_does_not_have_gets_no_note(self):
        self.broken(self.SUITE, "import os\nprint('1 cases')\nraise SystemExit(os.path.exists('detail.txt'))\n")
        self.assertEqual(self.check(), "")

    def test_a_check_is_not_run_on_main(self):
        self.repo.advance_main("fail.txt", "check-changelog.py")
        write(self.repo.work, "scripts/tool.py", "x = 1\n")
        self.assertEqual(self.check("check-changelog"), "")

    def test_no_way_of_printing_a_failure_hides_it(self):
        ends = {"flat": "print('  FAIL  a')\nprint('got: 1')\nprint('1 passed, 1 failed')\n",
                "late": "print('  FAIL  a')\nprint('1 passed, 1 failed')\nprint('ERROR: and this')\n",
                "bare": "print('1 passed, 0 failed')\n"}
        for name, text in ends.items():
            write(self.repo.work, f"scripts/_test/{name}.py", text + "raise SystemExit(1)\n")
        self.repo.commit("suites")
        code, out, result = self.run_it()
        self.assertEqual(({name: self.host(result)[f"suite-{name}"]["state"] for name in ends}, code),
                         (dict.fromkeys(ends, "FAIL"), 1), out)

    def test_a_comparison_that_cannot_be_made_changes_nothing(self):
        step = {"name": "suite-new", "state": "FAIL", "reason": "exit 1", "ran": 1}
        steps, table = [dict(step)], [{"name": "suite-new", "argv": ["{python}", self.SUITE]}]
        with contextlib.redirect_stderr(io.StringIO()) as err:
            preflight.compare_with_main({"source": self.tmp, "main": "0" * 40}, self.tmp, table, steps, self.tmp)
        self.assertEqual(steps, [step])
        self.assertIn("not run on origin/main", err.getvalue())

    def test_main_is_run_in_a_checkout_of_its_own(self):
        """Resetting the first checkout deleted a file through a link that a suite had left in it."""
        outside = os.path.join(os.path.dirname(self.tmp), "outside")
        write(outside, "mine.txt", "x")
        write(self.repo.work, "data/mine.txt", "x")
        self.broken(self.SUITE, "import os, shutil, subprocess\nshutil.rmtree('data', ignore_errors=True)\n"
                                f"there = {outside!r}\n"
                                "if os.name == 'nt':\n"
                                "    subprocess.run(['cmd', '/c', 'mklink', '/J', 'data', there], check=True)\n"
                                "else:\n    os.symlink(there, 'data')\n"
                                "print('1 passed, 1 failed')\nraise SystemExit(1)\n")
        self.assertEqual(self.check(), "main also fails here (exit 1)")
        self.assertEqual(os.listdir(outside), ["mine.txt"])

    def test_the_result_is_saved_before_main_is_run(self):
        """A leg stopped while main's tests run still reports the failure it found."""
        self.broken(self.TEST, "def test_old():\n    assert 1 == 2\n")
        head = self.repo.commit("row")
        git(self.repo.work, "fetch", "-q", "origin")
        job = {"source": os.path.join(self.repo.work, ".git"), "head": head, "quick": False, "full": False,
               "main": git(self.repo.work, "rev-parse", "origin/main"), "stage": "land"}
        out = os.path.join(os.path.dirname(self.tmp), "leg")
        with mock.patch.object(preflight, "compare_with_main", side_effect=SystemExit(1)), \
                self.assertRaises(SystemExit):
            preflight.run_leg(job, out)
        with open(os.path.join(out, "leg.json"), encoding="utf-8") as fh:
            leg = json.load(fh)
        self.assertEqual((leg["state"], preflight.leg_state(leg["steps"])), ("FAIL", "FAIL"))


class Timeouts(Case):
    def test_a_suite_gets_four_times_its_measured_time_and_never_less_than_before(self):
        suites = {"slow": 500, "quick": 5, "unmeasured": None}
        rules = [{"paths": ["x"], "run": [f"python3 scripts/_test/{name}.py"],
                  **({"seconds": seconds} if seconds else {})} for name, seconds in suites.items()]
        write(self.repo.work, ".crew/verify.json", json.dumps({"rules": rules}))
        chosen = {"crew": [], "dirs": [], "steps": [], "suites": [f"scripts/_test/{name}.py" for name in suites]}
        job = {"quick": False, "full": False, "stage": "land"}
        table = preflight.build_table(self.repo.work, chosen, job, self.tmp)
        self.assertEqual({step["name"]: step["timeout"] for step in table},
                         {"suite-slow": 2000, "suite-quick": 900, "suite-unmeasured": 900})


class Scratch(Case):
    """CLDDEV-413: checkouts were left behind by a killed run and by a process a timeout missed."""

    LEAVES = ("import subprocess, sys\n"
              "kid = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], creationflags=0x208,\n"
              "                       stdin=-3, stdout=-3, stderr=-3)\n"
              "print('kid', kid.pid)\nprint('1 passed, 0 failed', flush=True)\n")

    def test_a_dead_runs_checkout_is_removed_and_a_live_ones_kept(self):
        code = ("import importlib.util, os, sys, tempfile\n"
                "spec = importlib.util.spec_from_file_location('preflight', sys.argv[1])\n"
                "module = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\n"
                "tempfile.tempdir = sys.argv[2]\n"
                "with module.throwaway() as folder:\n    os.mkdir(os.path.join(folder, 'repo'))\n    os._exit(0)\n")
        subprocess.run([sys.executable, "-c", code, os.path.join(SCRIPTS, "preflight.py"), self.tmp], check=True)
        dead, = os.listdir(self.tmp)
        foreign = os.path.join(self.tmp, "preflight-other")
        os.mkdir(foreign)  # no owner file: not known to be a run's
        with preflight.throwaway() as live, contextlib.redirect_stdout(io.StringIO()) as out:
            preflight.remove_abandoned()
            self.assertTrue(os.path.isdir(live))
            self.assertIn(dead, os.listdir(self.tmp), "too young to judge")
            os.utime(os.path.join(self.tmp, dead, preflight.OWNER), (0, 0))
            os.utime(os.path.join(live, preflight.OWNER), (0, 0))
            preflight.remove_abandoned()
            self.assertEqual(sorted(os.listdir(self.tmp)), sorted([os.path.basename(live), "preflight-other"]))
            self.assertIn(dead, out.getvalue())

    def link(self, target: str, path: str) -> None:
        """A directory link: a junction on Windows, which needs no privilege and is no symlink to os.walk."""
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", path, target], check=True, capture_output=True)
        else:
            os.symlink(target, path)

    def test_a_delete_never_leaves_its_directory(self):
        outside = os.path.join(os.path.dirname(self.tmp), "outside")
        write(outside, "sub/kept.txt", "x")
        kept = os.path.join(outside, "sub", "kept.txt")
        os.chmod(kept, 0o444)
        self.addCleanup(os.chmod, kept, 0o644)
        tree = os.path.join(self.tmp, "tree")
        write(tree, "own/file.txt", "x")
        os.chmod(os.path.join(tree, "own", "file.txt"), 0o444)
        self.link(outside, os.path.join(tree, "own", "link"))
        self.assertTrue(preflight.remove_tree(tree))
        self.assertEqual(os.stat(kept).st_mode & 0o777, 0o444)

    def test_an_entry_that_is_a_link_is_not_a_dead_run(self):
        outside = os.path.join(os.path.dirname(self.tmp), "outside")
        write(outside, preflight.OWNER, "")
        write(outside, "kept.txt", "x")
        os.utime(os.path.join(outside, preflight.OWNER), (0, 0))
        path = os.path.join(self.tmp, "preflight-link")
        self.link(outside, path)
        with mock.patch.object(preflight, "remove_tree") as removed:
            preflight.remove_abandoned()
        removed.assert_not_called()
        self.assertEqual(sorted(os.listdir(outside)), ["kept.txt", preflight.OWNER])

    @unittest.skipUnless(os.name == "nt", "Windows: elsewhere gate-runner.py signals the process group")
    def test_a_process_a_suite_leaves_behind_is_stopped(self):
        write(self.repo.work, "scripts/_test/new.py", self.LEAVES)
        self.repo.commit("leaves")
        _, out, result = self.run_it()
        self.assertEqual(self.host(result)["suite-new"]["state"], "PASS", out)
        self.assertEqual(os.listdir(self.tmp), [], out)


class Judge(unittest.TestCase):
    """The rules alone, over every combination of what a step can report."""

    def test_only_a_full_run_is_a_pass(self):
        states = ("PASS", "FAIL", "SKIP", "NOT RUN", "COULD-NOT-TELL", "")
        for state, ran, failed, listed, unlisted, gaps in itertools.product(
                states, (None, 0, 3), (0, 1), (0, 2), ((), ("a::b",)), ((), ("2 tests deselected",))):
            tests = preflight.seen(ran, failed, listed, unlisted, gaps)
            got, reason = preflight.judge({"state": state, "reason": ""}, tests)
            full = state == "PASS" and ran == 3 and not (failed or unlisted or gaps)
            self.assertEqual(got == "PASS", full, (state, tests))
            if state == "FAIL" or (state == "PASS" and failed):
                self.assertEqual(got, "FAIL", (state, tests))
            elif not full:
                self.assertEqual(got, "INCOMPLETE" if state == "PASS" and ran else "NOT RUN", (state, tests))
            self.assertTrue(full or reason or state == "FAIL", (state, tests))

    def test_a_check_is_a_pass_on_exit_0_only(self):
        for state, want in (("PASS", "PASS"), ("FAIL", "FAIL"), ("NOT RUN", "NOT RUN"), ("odd", "NOT RUN")):
            self.assertEqual(preflight.judge({"state": state, "reason": ""}, None)[0], want)

    def test_a_leg_and_the_verdict_pass_only_when_every_step_does_and_a_test_ran(self):
        states = ("PASS", "FAIL", "NOT RUN", "INCOMPLETE", "odd")
        for first, second, ran, fetch in itertools.product(states, states, (None, 0, 2), ("PASS", "NOT RUN")):
            steps = [{"state": first}, {"state": second, "ran": ran}]
            green = {"tree": "t", "steps": [{"state": "PASS", "ran": 1}]}
            # The state a leg claims is not evidence.
            overall, code = preflight.verdict(
                {"state": fetch}, {"windows": green, "linux": {"state": "PASS", "tree": "t", "steps": steps}}, True)
            clean = first == second == "PASS" and ran == 2
            self.assertEqual(preflight.leg_state(steps) == "PASS", clean, steps)
            self.assertEqual((overall, code) == ("PASS", 0), clean and fetch == "PASS", (steps, fetch))
            self.assertEqual((overall, code) == ("FAIL", 1), "FAIL" in (first, second), (steps, fetch))
            self.assertEqual(code == 0, overall == "PASS")

    def test_a_step_that_did_not_finish_vouches_for_no_test(self):
        steps = [{"state": "PASS"}, {"state": "NOT RUN", "ran": 2}]
        self.assertEqual(preflight.leg_state(steps), "NOT RUN")

    def test_a_result_that_cannot_be_read_is_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            step = preflight.step_result("pytest-crew", "PASS")
            got = preflight.pytest_seen(preflight.REPO, tmp, step, preflight.step_result("collect-pytest-crew", "PASS"))
        self.assertIsNone(got["ran"])
        self.assertEqual(preflight.judge(step, got)[0], "NOT RUN")

    def test_a_linux_id_is_compared_from_its_file_on(self):
        for test, want in (("plugin.crew.tests.test_a::test_b[x.test_c]", "test_a::test_b[x.test_c]"),
                           ("skills.doc-builder.scripts._test.test_a.TestB::test_c", "test_a.TestB::test_c"),
                           ("test_a::test_b", "test_a::test_b"), ("odd::test_b", "odd::test_b")):
            self.assertEqual(preflight.short_id(test), want)

    def test_a_selected_test_without_a_result_is_a_gap(self):
        """The run ended with exit 0, but its report holds fewer tests than were selected."""
        case = "<testcase classname='m' name='test_{}'/>"
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, "junit/crew-windows-core/junit.xml", f"<testsuite>{case.format('a')}</testsuite>")
            write(tmp, "junit/collect-pytest-crew/junit.xml", "<testsuite/>")
            write(tmp, "c.log", "3 tests collected in 0.1s\n")
            collect = {**preflight.step_result("collect-pytest-crew", "PASS"), "log": "c.log"}
            step = preflight.step_result("pytest-crew", "PASS")
            state, reason = preflight.judge(step, preflight.pytest_seen(preflight.REPO, tmp, step, collect))
        self.assertEqual((state, reason), ("INCOMPLETE", "2 selected tests have no result"))

    def test_the_output_formats_the_suites_print(self):
        table = ((["# tests 3", "# pass 2", "# fail 0", "# skipped 1", "# todo 0"], 2, 1),
                 (["ok   a", "PASS: b", "all cases passed"], 2, 0), (["[ok] a", "all 26 cases passed"], 26, 0),
                 (["shellcheck-directives: 28 cases, 88 files"], 28, 0),
                 (["license-consistency: 4 scenario(s) passed"], 4, 0),
                 (["Ran 9 tests in 0.1s", "OK (skipped=2)"], 7, 2), (["SKIPPED: all of it"], 0, 1),
                 (["Ran 1 test in 0.1s", "OK (expected failures=1)"], 0, 1), (["done"], None, 0), ([], None, 0))
        for lines, ran, skipped in table:
            got = preflight.suite_seen(lines)
            self.assertEqual((got["ran"], len(got["unlisted"]), got["failed"]), (ran, skipped, 0), lines)


class Verdict(unittest.TestCase):
    GREEN = {"tree": "t", "steps": [{"state": "PASS", "ran": 1}]}

    def test_a_green_default_run_is_a_quick_pass_not_a_pass(self):
        both = {"windows": self.GREEN, "linux": self.GREEN}
        self.assertEqual(preflight.verdict({"state": "PASS"}, both, full=False), ("QUICK PASS", 0))
        self.assertEqual(preflight.verdict({"state": "PASS"}, both, full=True), ("PASS", 0))

    def test_a_platform_that_is_not_available_is_never_a_pass(self):
        gone = {"state": "NOT RUN", "reason": "no wsl.exe on this machine", "tree": None, "steps": []}
        for legs in ({"windows": self.GREEN}, {"windows": self.GREEN, "linux": gone}, {}):
            self.assertEqual(preflight.verdict({"state": "PASS"}, legs, full=False), ("INCOMPLETE", 3))

    def test_legs_that_tested_different_trees_are_never_a_pass(self):
        legs = {"windows": self.GREEN, "linux": {**self.GREEN, "tree": "other"}}
        self.assertEqual(preflight.verdict({"state": "PASS"}, legs, full=False), ("INCOMPLETE", 3))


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
    def test_only_a_saved_failure_outlives_a_stopped_leg(self):
        for state, sleep, want in (("FAIL", False, "FAIL"), ("FAIL", True, "FAIL"), ("PASS", False, "NOT RUN"),
                                   ("PASS", True, "NOT RUN")):
            with self.subTest(state=state, sleep=sleep), tempfile.TemporaryDirectory() as tmp:
                saved = {"state": state, "reason": "", "tree": "t",
                         "steps": [{"name": "s", "state": state, "reason": "", "seconds": 1, "ran": 1}]}
                write(tmp, "leg.json", json.dumps(saved))
                code = "import sys, time\ntime.sleep(60 * int(sys.argv[1]))\nsys.exit(124)"
                leg = preflight.read_leg([sys.executable, "-c", code, str(int(sleep))], tmp, timeout=3)
                self.assertEqual(leg["state"], want, leg)
                self.assertTrue(leg["reason"])

    def test_a_failure_recorded_before_the_stop_is_a_failure(self):
        """gate-runner.py writes each step's result as it ends, long before the leg's own file."""
        def row(name, state, reason=""):
            return {"name": name, "state": state, "reason": reason, "seconds": 1, "argv": ["x"]}
        bad, ok = row("suite-a", "FAIL", "exit 1"), row("suite-b", "PASS")
        cases = (({"gate/status.json": {"steps": [ok, bad]}}, "FAIL"),
                 ({"gate/status.json": {"steps": [ok]}, "gate/heavy-part.json": {"steps": {"suite-a": bad}}}, "FAIL"),
                 ({"gate/status.json": {"steps": [bad]}, "leg.json": "{"}, "FAIL"),
                 ({"gate/status.json": "{", "gate/heavy-part.json": {"steps": {"suite-a": bad}}}, "FAIL"),
                 ({"gate/status.json": {"steps": [ok]}}, "NOT RUN"), ({"gate/status.json": [1]}, "NOT RUN"),
                 ({"gate/status.json": {"steps": [row("pytest-crew", "FAIL", "exit 5"),
                                                  row("collect-pytest-crew", "FAIL", "exit 2")]}}, "NOT RUN"),
                 ({"main/gate/status.json": {"steps": [bad]}}, "NOT RUN"))
        for files, want in cases:
            for code in ("raise SystemExit(124)", "import time; time.sleep(60)"):
                with self.subTest(files=files, code=code), tempfile.TemporaryDirectory() as tmp:
                    for name, data in files.items():
                        write(tmp, name, data if isinstance(data, str) else json.dumps(data))
                    leg = preflight.read_leg([sys.executable, "-c", code], tmp, timeout=2)
                    self.assertEqual((leg["state"], preflight.leg_state(leg["steps"])), (want, want), leg)
                    self.assertEqual(preflight.verdict({"state": "PASS"}, {"linux": leg}, False)[1],
                                     1 if want == "FAIL" else 3)
                    self.assertTrue(leg["reason"])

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
