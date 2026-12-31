#!/usr/bin/env python3
"""Run before a push: the quick CI checks and the tests the change can break.

    python3 scripts/preflight.py                 a branch that is ready to land
    python3 scripts/preflight.py --full          every related test too: 20 minutes or more
    python3 scripts/preflight.py --stage build   a draft: the version bump is still owed
    python3 scripts/preflight.py --plan          print what would run, run nothing

Everything runs on HEAD merged with a freshly fetched origin/main, as CI does, in a
throwaway checkout under the temp directory. The branch, its working tree and its index are
never touched. Uncommitted work is not covered, and the run names it.

  Quick checks (this machine): the steps of scripts/gate-runner.py's table named in QUICK,
  the generated-rules check and pylint.
  Tests (Windows and Linux): the changed test files and those named after a changed file.
  Everything else --full would run is listed as NOT RUN. --full adds what the repository's
  maps connect to the change. Both are a part of CI's set, not all of it; CI stays the gate.
  Deselected tests (slow, wallclock, quarantined) of the selected files are never run here,
  with or without --full. A separate collection counts them; any makes the result INCOMPLETE.
  Known skips (Windows): a crew test that did not run and is not in
  scripts/baselines/windows-skips.json fails, by scripts/check-test-skips.py's own rule.

On Windows the Linux tests run in the default WSL distribution. A platform, tool or step that
is not available is NOT RUN with its reason, never a pass, and nothing is installed for it.
So is a platform on which no selected test ran.

Exit 0: everything selected ran and passed, on both platforms: PASS with --full,
else QUICK PASS. Exit 1: something failed. Exit 2: refused, nothing ran. Exit 3: nothing
failed, but something selected did NOT RUN. Results: .work/preflight/<head sha>.json, with
the logs in a directory beside it.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import importlib.util
import json
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL, NOT_RUN, INCOMPLETE = "PASS", "FAIL", "NOT RUN", "INCOMPLETE"
QUICK_PASS = "QUICK PASS"
EXITS = {PASS: 0, QUICK_PASS: 0, FAIL: 1, INCOMPLETE: 3}
EXIT_REFUSED = 2
PLATFORMS = ("windows", "linux")
LINUX_SECONDS = 5400
CREW_TESTS = "plugin/crew/tests/"

# Steps of gate-runner.py's table, by name: a renamed one stops the run.
QUICK = ("check-marketplace", "check-changelog", "check-crew-docs", "check-instructions",
         "sync-updates", "standards-export", "crew-config-reference-fresh", "crew-guides-fresh",
         "check-tooling-pr", "ruff")
# Crew tests that read the whole tree, so any crew change can break them.
WHOLE_TREE = tuple(CREW_TESTS + name for name in (
    "test_sabotage_harness.py", "test_review_checks.py", "test_optin_inventory.py",
    "test_crew_never.py", "test_worktree_config.py", "test_guard_linear.py"))
# Crew tests that check every file of one folder, so they cover a changed one directly.
SCANNERS = (("plugin/crew/tests/*.py", CREW_TESTS + "test_msys_tmp_pin.py"),
            ("plugin/crew/hooks/scripts/*.py", CREW_TESTS + "test_complexity.py"))
# Drives the real claude CLI, so it is run by hand (CLAUDE.md, "Promotion").
BY_HAND = ("scripts/_test/drift-detection.sh",)
PYTEST_STEPS = ("pytest-crew", "pytest-components")
NO_TESTS = "exit 5"  # gate-runner.py's reason when pytest collected nothing to run
SUITE_COMMAND = re.compile(r"^(?:python3|bash) (\S*_test/\S+\.(?:py|sh))$")


class Refused(Exception):
    """Nothing was run."""


class CannotRun(Exception):
    """A leg could not be set up."""


def host_platform() -> str:
    return "windows" if os.name == "nt" else sys.platform


def other_platform() -> str:
    return next(name for name in PLATFORMS if name != host_platform())


def step_result(name: str, state: str, reason: str = "", **more) -> dict:
    return {"name": name, "state": state, "reason": reason, "seconds": 0.0, "argv": [], **more}


# ---- git ------------------------------------------------------------------

def clean_env() -> dict:
    """Without what git sets for a hook: GIT_DIR would point every git call at the caller's
    repository instead of the throwaway one."""
    drop = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_PREFIX",
            "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")
    return {key: value for key, value in os.environ.items() if key not in drop}


def git(cwd: str, *args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    # safe.directory: WSL reads a repository that Windows owns.
    return subprocess.run(["git", "-c", "safe.directory=*", "-c", "core.quotePath=false", *args],
                          cwd=cwd, env=clean_env(), capture_output=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, timeout=timeout, check=False)


def git_out(cwd: str, *args: str) -> str:
    done = git(cwd, *args)
    if done.returncode != 0:
        raise CannotRun(f"git {' '.join(args)}: {done.stderr.strip() or done.returncode}")
    return done.stdout.strip()


def names(cwd: str, *args: str) -> list:
    return [path for path in git_out(cwd, *args, "-z").split("\0") if path]


def fetch_main(root: str) -> dict:
    try:
        done = git(root, "fetch", "--quiet", "--no-tags", "origin",
                   "+refs/heads/main:refs/remotes/origin/main", timeout=180)
    except subprocess.TimeoutExpired:
        return step_result("fetch", NOT_RUN, "git fetch origin main timed out")
    if done.returncode != 0:
        why = (done.stderr.strip().splitlines() or ["no message"])[-1]
        return step_result("fetch", NOT_RUN, f"origin/main may be old: {why}")
    return step_result("fetch", PASS)


def build_merge(source: str, head: str, main: str, dest: str) -> dict:
    """Make `dest` a checkout of `head` merged into `main`, shaped like CI's pull request
    merge commit (first parent main). It borrows `source`'s objects and writes only in `dest`.
    Returns the `merge` step."""
    git_out(os.path.dirname(dest), "init", "--quiet", "--template=", dest)
    # LF, as CI checks out: Git for Windows' default would rewrite the generated files to CRLF.
    git_out(dest, "config", "core.autocrlf", "false")
    info = os.path.join(dest, ".git", "objects", "info")
    os.makedirs(info, exist_ok=True)
    with open(os.path.join(info, "alternates"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(os.path.join(source, "objects").replace("\\", "/") + "\n")
    git_out(dest, "update-ref", "refs/remotes/origin/main", main)
    # check-crew-docs.py picks its base from these too.
    for line in git_out(source, "for-each-ref", "--format=%(objectname) %(refname)",
                        "refs/remotes/origin/release").splitlines():
        sha, ref = line.split(" ", 1)
        git_out(dest, "update-ref", ref, sha)
    git_out(dest, "checkout", "--quiet", "--detach", main)
    done = git(dest, "-c", "user.name=preflight", "-c", "user.email=preflight@example.invalid",
               "-c", "commit.gpgSign=false", "-c", "core.hooksPath=/dev/null", "merge", "--quiet",
               "--no-ff", "-m", f"Merge {head} into {main}", head)
    if done.returncode == 0:
        return step_result("merge", PASS)
    conflicts = names(dest, "diff", "--name-only", "--diff-filter=U")
    if conflicts:
        return step_result("merge", FAIL, f"conflicts with origin/main: {', '.join(conflicts)}")
    return step_result("merge", NOT_RUN, f"git merge: {done.stderr.strip() or done.stdout.strip()}")


@contextlib.contextmanager
def throwaway():
    """A directory that is gone afterwards. git writes its objects read-only, which stops
    a delete on Windows, and a process that just ended can hold a file for a moment."""
    path = tempfile.mkdtemp(prefix="preflight-")
    os.chmod(path, 0o755)  # a suite that drops root's privileges still reads the tree
    try:
        yield path
    finally:
        for _ in range(20):
            for folder, _dirs, files in os.walk(path):
                for name in files if os.name == "nt" else ():
                    with contextlib.suppress(OSError):
                        os.chmod(os.path.join(folder, name), stat.S_IWRITE)
            shutil.rmtree(path, ignore_errors=True)
            if not os.path.exists(path):
                break
            time.sleep(0.5)
        else:
            print(f"preflight: could not remove {path}; delete it by hand", file=sys.stderr)


# ---- what to run -----------------------------------------------------------

def load(root: str, path: str):
    """The module at `path` in the tree under test, whose rules are the ones that count."""
    full = os.path.join(root, path)
    name = os.path.basename(path)[:-3].replace("-", "_")
    try:
        spec = importlib.util.spec_from_file_location(name, full)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # a dataclass looks its own module up
        spec.loader.exec_module(module)
    except (OSError, ImportError, SyntaxError) as exc:
        raise CannotRun(f"{path} cannot be loaded: {exc}") from exc
    return module


def path_matches(path: str, glob: str) -> bool:
    folder = os.path.join(REPO, "plugin", "crew", "hooks", "scripts")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import crew_ticket  # pylint: disable=import-outside-toplevel
    return crew_ticket.path_matches(path, glob)


def mapped_tests(root: str, path: str) -> set:
    """The test files and script suites `.crew/verify.json` names for this path."""
    try:
        with open(os.path.join(root, ".crew", "verify.json"), encoding="utf-8") as fh:
            rules = json.load(fh)["rules"]
        found = set()
        for rule in rules:
            if rule.get("reach", "local") != "local" or not any(
                    path_matches(path, glob) for glob in rule["paths"]):
                continue
            for command in rule["run"]:
                found.update(re.findall(CREW_TESTS + r"test_\w+\.py", command))
                suite = SUITE_COMMAND.match(command)
                if suite:
                    found.add(suite.group(1))
        return found
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CannotRun(f".crew/verify.json cannot be read: {exc!r}") from exc


def named_tests(path: str, crew_tests: list) -> set:
    """crew_state.py -> test_crew_state.py and test_crew_state_*.py; a test -> itself; and the
    SCANNERS of the path's folder."""
    scan = {test for glob, test in SCANNERS if test in crew_tests and fnmatch.fnmatchcase(path, glob)}
    if path in crew_tests:
        return scan | {path}
    stem, suffix = os.path.splitext(path.rsplit("/", 1)[-1])
    if not path.startswith("plugin/crew/") or suffix not in (".py", ".sh", ".ps1"):
        return scan
    wanted = CREW_TESTS + "test_" + stem.replace("-", "_")
    return scan | {test for test in crew_tests if test == wanted + ".py" or test.startswith(wanted + "_")}


def named_suites(root: str, path: str) -> set:
    """scripts/tool.py -> scripts/_test/tool.py or tool.sh; a changed suite -> itself."""
    folder, _, name = path.rpartition("/")
    if folder == "scripts/_test":
        wanted = {path} if path.endswith((".py", ".sh")) else set()
    elif folder == "scripts" and name.endswith((".py", ".sh", ".ps1")):
        wanted = {f"scripts/_test/{os.path.splitext(name)[0]}{suffix}" for suffix in (".py", ".sh")}
    else:
        wanted = set()
    return {suite for suite in wanted - set(BY_HAND) if os.path.isfile(os.path.join(root, suite))}


def component_tests(root: str, path: str, folder: str) -> set:
    """The test files in a component's test directory named after `path`, or `path` itself."""
    files = [name for name in os.listdir(os.path.join(root, folder)) if fnmatch.fnmatchcase(name, "test_*.py")] \
        if os.path.isdir(os.path.join(root, folder)) else []
    if path in {folder + name for name in files}:
        return {path}
    wanted = "test_" + os.path.splitext(path.rsplit("/", 1)[-1])[0].replace("-", "_")
    return {folder + name for name in files if name == wanted + ".py" or name.startswith(wanted + "_")}


def select_tests(root: str, changed: list, full: bool) -> dict:
    """wide_selection() with --full. Otherwise only the test files that are changed or named
    after a changed file, `not_run` naming everything of the wide selection that is left out,
    and `unmatched` the changed paths no such test covers."""
    wide = wide_selection(root, changed)
    if full:
        return {**wide, "not_run": []}
    ci = load(root, "scripts/ci-select.py")
    folders = {key: tests for key, _, tests in ci.COMPONENTS if key != "crew" and tests}
    crew, files, suites, unmatched = set(), set(), set(), []
    for path in changed:
        folder = folders.get(ci.component_of(path)[0])
        own = named_tests(path, crew_files(root)), named_suites(root, path), \
            component_tests(root, path, folder) if folder else set()
        if not any(own):
            unmatched.append(path)
        crew |= own[0]
        suites |= own[1]
        files |= own[2]
    not_run = [test for test in wide["crew"] if test not in crew]
    not_run += [f"other tests in {folder}" if any(name.startswith(folder) for name in files) else folder
                for folder in wide["dirs"]]
    not_run += wide["steps"] + [suite for suite in wide["suites"] if suite not in suites]
    if os.name == "nt" and not crew:
        not_run.append("known-skips")
    return {"crew": sorted(crew), "dirs": sorted(files), "steps": [], "suites": sorted(suites),
            "unmatched": unmatched, "not_run": not_run}


def crew_files(root: str) -> list:
    folder = os.path.join(root, CREW_TESTS)
    return sorted(CREW_TESTS + name for name in (os.listdir(folder) if os.path.isdir(folder) else ())
                  if fnmatch.fnmatchcase(name, "test_*.py"))


def wide_selection(root: str, changed: list) -> dict:
    """What the changed paths can break, as far as the repository's own maps say:

    crew       crew test files: the changed ones, those named after a changed script, those
               .crew/verify.json or ci-select.py's READERS name, and WHOLE_TREE
    dirs       other components' directories in CI's combined pytest run
    steps      gate-runner.py steps that belong to a changed component
    suites     script suites: changed ones under scripts/_test/, and those verify.json names
    unmatched  changed paths none of that covers; only CI tests them
    """
    gate, ci = load(root, "scripts/gate-runner.py"), load(root, "scripts/ci-select.py")
    crew_tests = crew_files(root)
    components = {key: (prefix, tests) for key, prefix, tests in ci.COMPONENTS if key != "crew"}
    tests, keys, unmatched, always = set(), set(), [], set()
    for path in changed:
        found = named_tests(path, crew_tests) | mapped_tests(root, path) | named_suites(root, path)
        if path.startswith("scripts/_test/") and path.endswith((".py", ".sh")):
            found.add(path)
        for glob, target in ci.READERS:
            if glob == "*":
                always.add(target)
            elif fnmatch.fnmatchcase(path, glob):
                found.add(target)
        found.add(ci.component_of(path)[0])
        owners = found & components.keys()
        found = {item for item in found if item and "/" in item and item not in BY_HAND
                 and os.path.isfile(os.path.join(root, item))}
        keys |= owners
        tests |= found
        if not found and not owners:
            unmatched.append(path)
    if any(path.startswith("plugin/crew/") for path in changed):
        always.update(WHOLE_TREE)
    steps, covered = [], set()
    for step in gate.TABLE:
        if set(gate.COMBINED_DIRS) <= set(step.argv):
            continue
        if any((step.cwd + "/").startswith(components[key][0])
               or any(arg.startswith(components[key][0]) for arg in step.argv) for key in keys):
            steps.append(step.name)
            covered.update(step.argv)
    crew = {test for test in tests | always if test.startswith(CREW_TESTS)}
    return {"crew": sorted(crew), "dirs": sorted(components[key][1] for key in keys if components[key][1]),
            "steps": steps, "suites": sorted(tests - crew - covered), "unmatched": unmatched}


def build_table(root: str, chosen: dict, job: dict, out: str) -> list:
    """The leg's steps, in gate-runner.py's --table form. With --full the
    quick checks go one after the other, then the tests (group A) beside pylint and the script
    suites (group B). Otherwise the tests are few, so all but the guide check run beside pylint."""
    early, group = ({}, "B") if job["full"] else ({"phase": "heavy", "group": "A"}, "A")
    gate = load(root, "scripts/gate-runner.py")
    known = {step.name: step for step in gate.TABLE}
    missing = sorted({*QUICK, *chosen["steps"]} - known.keys())
    if missing:
        raise CannotRun(f"scripts/gate-runner.py has no step {', '.join(missing)}; update QUICK")

    def copied(name: str, **changes) -> dict:
        step = known[name]
        return {"name": name, "phase": step.phase, "group": step.group, "argv": list(step.argv),
                "cwd": step.cwd, "timeout": step.timeout, "needs": list(step.needs),
                "pytest": step.pytest, **changes}

    def pytest_step(name: str, paths: list, junit: str, config: tuple) -> dict:
        return {"name": name, "phase": "heavy", "group": "A", "timeout": 1800, "pytest": True,
                "argv": ["{python}", "-m", "pytest", *paths, *config, "-n", "4", "-m",
                         "not wallclock", *gate.NO_CACHE, "-o", "faulthandler_timeout=300",
                         f"--junitxml={os.path.join(out, 'junit', junit, 'junit.xml')}"]}

    def collect_step(step: dict) -> dict:
        """The same selection, collected without xdist: under -n the "N deselected" line is
        never printed."""
        argv = list(step["argv"])
        del argv[argv.index("-n"):argv.index("-n") + 2]
        argv = [arg for arg in argv if not arg.startswith("--junitxml=")]
        return {**step, "name": "collect-" + step["name"], "argv": [*argv, "--collect-only"], "timeout": 600}

    table = []
    if job["quick"]:
        table = [copied(name, **early) for name in QUICK]
        if not job["full"]:
            known_slow = table[QUICK.index("crew-guides-fresh")]
            known_slow["group"] = "B"  # so neither group waits long for the other
        if job["stage"] == "build":
            table[0]["argv"].append("--pending-bump")
        table.append({"name": "rules-fresh", "phase": "cheap", "argv": [
            "{python}", "plugin/crew/hooks/scripts/crew_instructions.py", "rules", "--root", ".", "--check"], **early})
        # run-pylint.py, not the table's step: Windows cannot start a command that long.
        table.append({"name": "pylint", "phase": "heavy", "group": "B", "timeout": 1200,
                      "argv": ["{python}", "scripts/run-pylint.py"], "needs": ["pylint"]})
    if chosen["crew"]:
        # As each CI platform runs them; the known-skip names depend on it.
        table.append(pytest_step("pytest-crew", chosen["crew"], "crew-windows-core",
                                 () if os.name == "nt" else gate.COMBINED_CONFIG))
    if chosen["dirs"]:
        table.append(pytest_step("pytest-components", chosen["dirs"], "components", gate.COMBINED_CONFIG))
    table += [collect_step(step) for step in table if step["name"] in PYTEST_STEPS]
    table += [copied(name, phase="heavy", group=group) for name in chosen["steps"]]
    timeouts = {arg: step.timeout for step in gate.TABLE for arg in step.argv}
    for path in chosen["suites"]:
        name = path.removeprefix("scripts/_test/").removesuffix(".py").replace("/", "-")
        shell = path.endswith(".sh")
        table.append({"name": f"suite-{name}", "phase": "heavy", "group": group,
                      "argv": ["bash" if shell else "{python}", path],
                      "needs": ["bash"] if shell else [], "timeout": max(900, timeouts.get(path, 0))})
    return table


# ---- one platform -----------------------------------------------------------

def leg_env() -> dict:
    env = clean_env()
    if os.name == "nt":
        # Git's own bash: System32's bash.exe is WSL, and would test the other platform.
        exec_path = git(REPO, "--exec-path").stdout.strip()
        folder = os.path.normpath(os.path.join(exec_path, "..", "..", "..", "bin"))
        if os.path.isfile(os.path.join(folder, "bash.exe")):
            env["PATH"] = folder + os.pathsep + env.get("PATH", "")
    elif "microsoft" in platform.release().lower():
        # WSL adds the Windows PATH, whose .exe tools are not Linux ones.
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", os.defpath).split(os.pathsep)
                                      if not p.startswith("/mnt/"))
        env.setdefault("LANG", "C.UTF-8")
    return env


def tail(path: str, count: int) -> list:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return [line.rstrip() for line in fh if line.strip()][-count:]
    except OSError:
        return []


def run_table(root: str, table: list, out: str) -> list:
    """Every step of `table`, run by the merged tree's gate-runner.py. A step it has no
    result for is NOT RUN."""
    os.makedirs(out, exist_ok=True)
    source, log, gate_out = (os.path.join(out, name) for name in ("table.json", "gate-runner.log", "gate"))
    with open(source, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(table, indent=1))
    with open(log, "wb") as fh:
        done = subprocess.run([sys.executable, os.path.join(root, "scripts", "gate-runner.py"), "--root", root,
                               "--table", source, "--out", gate_out], cwd=root, env=leg_env(), stdout=fh,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, check=False)
    try:
        with open(os.path.join(gate_out, "status.json"), encoding="utf-8") as fh:
            got = {row["name"]: row for row in json.load(fh)["steps"]}
    except (OSError, ValueError, KeyError, TypeError):
        got = {}
    why = f"gate-runner.py recorded no result (exit {done.returncode}): {' '.join(tail(log, 1))}"
    steps = []
    for item in table:
        row = got.get(item["name"])
        if row is None:
            steps.append(step_result(item["name"], NOT_RUN, why))
            continue
        state = row["state"] if row["state"] in (PASS, FAIL) else NOT_RUN
        steps.append({**step_result(item["name"], state, row["reason"]), "argv": row["argv"],
                      "seconds": row["seconds"], "log": f"gate/logs/{item['name']}.log"})
    return steps


def test_counts(out: str, step: dict) -> tuple:
    """(ran, skipped) of a pytest step, or None without a test report."""
    folder = "crew-windows-core" if step["name"] == "pytest-crew" else "components"
    try:
        cases = list(ET.parse(os.path.join(out, "junit", folder, "junit.xml")).getroot().iter("testcase"))
    except (OSError, ET.ParseError):
        return None
    skipped = sum(case.find("skipped") is not None for case in cases)
    return len(cases) - skipped, skipped


def deselected(out: str, step: dict) -> dict:
    """The NOT RUN step for what a collect step says pytest deselected, or None for nothing.
    A collection that cannot be read is NOT RUN too, never "nothing"."""
    name = "deselected-" + step["name"].removeprefix("collect-")
    lines = tail(os.path.join(out, step.get("log", "")), 5) if step.get("log") else []
    summary = next((line for line in reversed(lines) if re.search(r"tests? collected", line)), None)
    if summary is None or not (step["state"] == PASS or step["reason"] == NO_TESTS):
        return step_result(name, NOT_RUN, f"could not count the deselected tests: {step['reason'] or step['state']}")
    found = re.search(r"(\d+) deselected", summary)
    if not found:
        return None
    return step_result(name, NOT_RUN, f"{found[1]} tests deselected (slow, wallclock or quarantined)")


def account(out: str, steps: list, test_names: set) -> list:
    """`steps` as reported: each collect step becomes its deselected count, a pytest step that
    collected nothing is NOT RUN, and a `tests` step says when no test ran at all."""
    reported, selected, ran = [], False, False
    for step in steps:
        if step["name"].startswith("collect-"):
            left = deselected(out, step)
            reported += [left] if left else []
            continue
        reported.append(step)
        if step["name"] not in test_names:
            continue
        selected = True
        if step["name"] in PYTEST_STEPS:
            if step["state"] == FAIL and step["reason"] == NO_TESTS:
                step["state"], step["reason"] = NOT_RUN, f"no tests selected (pytest {NO_TESTS})"
            counts = test_counts(out, step) if step["state"] != NOT_RUN else None
            if counts:
                step["tests"] = f"{counts[0]} tests ran, {counts[1]} skipped"
            elif step["state"] != NOT_RUN:
                step["tests"] = "no test report"
            ran = ran or step["state"] == FAIL or bool(counts and counts[0])
        else:
            ran = ran or step["state"] in (PASS, FAIL)
    if not ran:
        reported.append(step_result("tests", NOT_RUN, "no test ran" if selected else "no tests selected"))
    return reported


def known_skips(root: str, out: str, tests: str) -> dict:
    """The Windows crew run's skips against the baseline, judged by check-test-skips.py."""
    if tests not in (PASS, FAIL):
        return step_result("known-skips", NOT_RUN, "the crew tests did not run")
    checker = load(root, "scripts/check-test-skips.py")
    problems, _ = checker.check_core_skips(
        os.path.join(out, "junit"), os.path.join(root, "scripts", "baselines", "windows-skips.json"))
    return step_result("known-skips", FAIL if problems else PASS, "; ".join(problems))


def leg_state(steps: list) -> str:
    states = {step["state"] for step in steps}
    if FAIL in states:
        return FAIL
    if any(step.get("name") == "tests" and step["state"] == NOT_RUN for step in steps):
        return NOT_RUN  # the platform ran no test, whatever else passed
    if states == {PASS}:
        return PASS
    return INCOMPLETE if PASS in states else NOT_RUN


def run_leg(job: dict, out: str, plan: bool = False) -> dict:
    """One platform, on this machine: merge, select, run. `job` is the same for both."""
    leg = {"state": NOT_RUN, "reason": "", "python": platform.python_version(), "tree": None, "steps": []}
    try:
        with throwaway() as folder:
            root = os.path.join(folder, "repo")
            merge = build_merge(job["source"], job["head"], job["main"], root)
            leg["steps"].append(merge)
            if merge["state"] == PASS:
                leg["tree"] = git_out(root, "rev-parse", "HEAD^{tree}")
                changed = names(root, "diff", "--name-only", "--no-renames", "HEAD^1", "HEAD")
                leg["selected"] = select_tests(root, changed, job["full"])
                leg["not_run"] = leg["selected"]["not_run"]
                table = build_table(root, leg["selected"], job, out)
                if plan:
                    leg["plan"] = table
                    return leg
                chosen = leg["selected"]
                test_names = {*PYTEST_STEPS, *chosen["steps"], *(step["name"] for step in table
                                                                if step["name"].startswith("suite-"))}
                leg["steps"] += account(out, run_table(root, table, out), test_names)
                leg["reason"] = next((step["reason"] for step in leg["steps"] if step["name"] == "tests"), "")
                crew = [step["state"] for step in leg["steps"] if step["name"] == "pytest-crew"]
                if os.name == "nt" and (crew or job["full"]):
                    leg["steps"].append(known_skips(root, out, crew[0] if crew else NOT_RUN))
    except (CannotRun, OSError, subprocess.SubprocessError) as exc:
        leg["steps"].append(step_result("setup", NOT_RUN, str(exc)))
        leg["reason"] = str(exc)
    leg["state"] = leg_state(leg["steps"])
    return leg


# ---- Linux from Windows ------------------------------------------------------

def find_wsl() -> tuple:
    """(command prefix, "") for a WSL that can run Python, else (None, reason)."""
    found = shutil.which("wsl.exe")
    if not found:
        return None, "no wsl.exe on this machine"
    try:
        done = subprocess.run([found, "-e", "python3", "-c", "print('ready')"], capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"WSL did not start: {exc}"
    if done.returncode != 0 or b"ready" not in done.stdout:
        text = (done.stderr + done.stdout).replace(b"\0", b"").decode("utf-8", "replace")
        return None, f"WSL cannot run python3 (exit {done.returncode}): {' '.join(text.split())[:200]}"
    return [found, "-e"], ""


def read_leg(argv: list, out: str, timeout: float) -> dict:
    """Run a leg elsewhere and read the leg.json it must write in `out`."""
    log = os.path.join(out, "leg.log")
    try:
        with open(log, "wb") as fh:
            code = subprocess.run(argv, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  timeout=timeout, check=False).returncode
        if code != 0:
            raise CannotRun(f"exit {code}: {' '.join(tail(log, 2))}")
        with open(os.path.join(out, "leg.json"), encoding="utf-8") as fh:
            leg = json.load(fh)
        if leg["state"] != leg_state(leg["steps"]):
            raise CannotRun("its result does not match its steps")
        return leg
    except (CannotRun, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        return {"state": NOT_RUN, "reason": str(exc), "tree": None, "steps": []}


def other_leg(name: str, job: dict, out: str) -> dict:
    prefix, why = find_wsl() if (host_platform(), name) == ("windows", "linux") else (
        None, f"no {name} is reachable from this host")
    if prefix is None:
        return {"state": NOT_RUN, "reason": why, "tree": None, "steps": []}

    def inside(path: str) -> str:
        done = subprocess.run([*prefix, "wslpath", "-a", path.replace("\\", "/")], capture_output=True,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60,
                              check=False)
        if done.returncode != 0 or not done.stdout.startswith("/"):
            raise CannotRun(f"WSL has no path for {path}")
        return done.stdout.strip()

    try:
        remote = {**job, "source": inside(job["source"]), "quick": False}
        argv = [*prefix, "timeout", "-k", "60", str(LINUX_SECONDS), "python3",
                inside(os.path.abspath(__file__)), "--leg", json.dumps(remote), "--leg-out", inside(out)]
    except (CannotRun, OSError, subprocess.SubprocessError) as exc:
        return {"state": NOT_RUN, "reason": str(exc), "tree": None, "steps": []}
    return read_leg(argv, out, LINUX_SECONDS + 180)


# ---- the whole run ------------------------------------------------------------

def verdict(fetch: dict, legs: dict, full: bool) -> tuple:
    states = [leg["state"] for leg in legs.values()]
    if FAIL in states:
        return FAIL, EXITS[FAIL]
    complete = (fetch["state"] == PASS and set(PLATFORMS) <= legs.keys()
                and set(states) == {PASS} and len({leg["tree"] for leg in legs.values()}) == 1)
    overall = (PASS if full else QUICK_PASS) if complete else INCOMPLETE
    return overall, EXITS[overall]


def write_json(path: str, data: dict) -> None:
    text = json.dumps(data, indent=1) + "\n"
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(path + ".tmp", path)


def report_leg(name: str, leg: dict, out: str) -> None:
    where = f" (python {leg['python']})" if leg.get("python") else ""
    print(f"{name}: {leg['state']}{where}{' - ' + leg['reason'] if leg['reason'] else ''}")
    for step in leg["steps"]:
        notes = "; ".join(text for text in (step["reason"], step.get("tests")) if text)
        print(f"  {step['state']:<8} {step['name']}  {step['seconds']:g}s{'  ' + notes if notes else ''}")
        if step["state"] == FAIL and step.get("log"):
            log = os.path.join(out, name, *step["log"].split("/"))
            print(f"           log: {log}")
            for line in tail(log, 12):
                print(f"           | {line}")
    if leg.get("not_run"):
        print(f"  NOT RUN, --full runs them: {', '.join(leg['not_run'])}")
    if leg.get("selected", {}).get("unmatched"):
        print(f"  no test selected for: {', '.join(leg['selected']['unmatched'])}")


def make_job(args) -> tuple:
    """(job, fetch step, uncommitted paths), or Refused."""
    try:
        root = os.path.normpath(git_out(args.root, "rev-parse", "--show-toplevel"))
        fetch = step_result("fetch", NOT_RUN, "--no-fetch: origin/main may be old") if args.no_fetch \
            else fetch_main(root)
        job = {"source": git_out(root, "rev-parse", "--path-format=absolute", "--git-common-dir"),
               "head": git_out(root, "rev-parse", "HEAD"), "stage": args.stage, "quick": True, "full": args.full,
               "main": git_out(root, "rev-parse", "--verify", "refs/remotes/origin/main")}
        if git(root, "merge-base", "--is-ancestor", job["head"], job["main"]).returncode == 0:
            raise Refused("HEAD has nothing that origin/main does not have")
        loose = names(root, "diff", "--name-only", "HEAD") + names(
            root, "ls-files", "--others", "--exclude-standard")
        return root, job, fetch, sorted(set(loose))
    except CannotRun as exc:
        raise Refused(str(exc)) from exc


def run(args) -> int:
    started = time.monotonic()
    root, job, fetch, loose = make_job(args)
    host = host_platform()
    print(f"preflight: {job['head'][:12]} merged with origin/main {job['main'][:12]}, stage {args.stage}")
    if fetch["state"] != PASS:
        print(f"fetch: {fetch['state']} - {fetch['reason']}")
    if loose:
        print(f"NOT covered, not committed: {', '.join(loose[:10])}{' ...' if len(loose) > 10 else ''}")
    if args.plan:
        leg = run_leg(job, os.path.join(root, ".work", "preflight", "plan"), plan=True)
        for step in leg.get("plan", ()):
            print(f"  {step['name']}: {' '.join(step['argv'])}")
        report_leg(host, {**leg, "reason": leg["reason"] or "planned only"}, root)
        return 0 if "plan" in leg else 1
    base = os.path.join(root, ".work", "preflight")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.join(base, f"{job['head'][:12]}-{stamp}-{os.urandom(4).hex()}")
    result = {"head": job["head"], "main": job["main"], "stage": args.stage, "full": args.full, "started": stamp,
              "overall": INCOMPLETE, "fetch": fetch, "uncommitted": loose, "legs": {}}
    receipt = os.path.join(base, job["head"] + ".json")
    others = [name for name in PLATFORMS if name != host]
    for name in (host, *others):
        os.makedirs(os.path.join(out, name))
    write_json(receipt, result)  # so an interrupted run leaves no older pass behind

    def other(name: str) -> None:
        result["legs"][name] = other_leg(name, job, os.path.join(out, name))

    threads = [threading.Thread(target=other, args=(name,)) for name in others]
    for thread in threads:
        thread.start()
    result["legs"][host] = run_leg(job, os.path.join(out, host))
    report_leg(host, result["legs"][host], out)
    for thread in threads:
        thread.join()
    for name in others:
        # A thread that raised left nothing: that platform did not run.
        leg = result["legs"].setdefault(
            name, {"state": NOT_RUN, "reason": "it ended without a result", "tree": None, "steps": []})
        report_leg(name, leg, out)
    result["overall"], code = verdict(fetch, result["legs"], args.full)
    result["seconds"] = round(time.monotonic() - started, 1)
    write_json(receipt, result)
    if args.stage == "build":
        print("stage build: the version bump is still owed; run --stage land before landing")
    if result["overall"] == QUICK_PASS:
        print("QUICK PASS covers the quick checks and the tests named after the changed files only")
    if result["overall"] == INCOMPLETE:
        print("INCOMPLETE is not a pass: see each NOT RUN above")
    print(f"preflight: {result['overall']} in {result['seconds']:g}s  {receipt}")
    return code


def stop(_signum, _frame) -> None:
    raise SystemExit(1)  # so the throwaway checkout is removed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", default=".", help="a directory in the repository (default: here)")
    parser.add_argument("--stage", choices=("build", "land"), default="land",
                        help="build: a missing version bump is reported as pending, as CI does for a draft")
    parser.add_argument("--full", action="store_true",
                        help="also run every test the repository's maps connect to the change (slow)")
    parser.add_argument("--no-fetch", action="store_true", help="use origin/main as it is; never a full pass")
    parser.add_argument("--plan", action="store_true", help="print the steps and run none")
    parser.add_argument("--leg", help=argparse.SUPPRESS)
    parser.add_argument("--leg-out", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if args.leg:
        signal.signal(signal.SIGTERM, stop)
        write_json(os.path.join(args.leg_out, "leg.json"), run_leg(json.loads(args.leg), args.leg_out))
        return 0
    try:
        return run(args)
    except Refused as exc:
        print(f"preflight: refused, nothing ran: {exc}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
