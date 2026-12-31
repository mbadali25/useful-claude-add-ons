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
  Known skips (Windows): a crew test that did not run and is not in
  scripts/baselines/windows-skips.json fails, by scripts/check-test-skips.py's own rule.

judge() turns every result into a state, and leg_state() and verdict() combine the states.
A test step is a PASS only when every test in the files selected for it either ran and passed
or is a skip CI has too: one listed in scripts/baselines/windows-skips.json (crew tests on
Windows) or linux-skips.json (the combined run on Linux). A step where no test ran is NOT RUN,
whatever its exit code and the lists say. A step that ran only some is INCOMPLETE: another skip,
or a deselected test (slow, wallclock, quarantined), which --full does not run either. A script
suite is judged by the counts and SKIP lines it prints, and has no list: any skip counts.

A test step that fails is run again on origin/main alone, the failing files only. When every failure
is there too, with the same detail, the step FAILS ON MAIN: this change did not cause it, and it is
still not a pass. Any doubt leaves it a FAIL. Checks are not compared.

On Windows the Linux tests run in the default WSL distribution. A platform, tool or step that
is not available is NOT RUN with its reason, never a pass, and nothing is installed for it.
So is a platform on which no selected test ran.

Exit 0: every step on both platforms is a PASS: PASS with --full, else QUICK PASS. Exit 1:
something failed. Exit 2: refused, nothing ran (a shallow clone is refused). Exit 3: nothing
failed that passes on origin/main, but something selected did not run or FAILS ON MAIN.
Results: .work/preflight/<head sha>.json, with the logs in a directory beside it.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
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
from datetime import datetime, timezone
from xml.etree import ElementTree

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL, NOT_RUN, INCOMPLETE = "PASS", "FAIL", "NOT RUN", "INCOMPLETE"
ON_MAIN = "FAILS ON MAIN"
QUICK_PASS = "QUICK PASS"
EXITS = {PASS: 0, QUICK_PASS: 0, FAIL: 1, INCOMPLETE: 3}
EXIT_REFUSED = 2
PLATFORMS = ("windows", "linux")
LINUX_SECONDS = 5400
SUITE_SECONDS, MARGIN = 900, 4  # a suite's time limit: the least, and how often its measured time
OWNER = "owner.lock"  # in the throwaway directory, locked for as long as its run lives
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
NO_TESTS = "exit 5"  # gate-runner.py's reason when pytest or unittest had nothing to run
SUITE_COMMAND = re.compile(r"^(?:python3|bash) (\S*_test/\S+\.(?:py|sh))$")
# A check that says it left itself out for want of history, and then exits 0.
NO_HISTORY = re.compile(r"\s*(?:note: )?(?:no history|not a git checkout)\b.*\bskipping\b")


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


def is_link(path: str) -> bool:
    """A symlink, or on Windows any reparse point: os.walk goes into a junction. What cannot be
    read counts as one, so nobody follows it."""
    try:
        found = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISLNK(found.st_mode) or bool(getattr(found, "st_file_attributes", 0) & 0x400)


def remove_tree(path: str) -> bool:
    """git writes its objects read-only, which stops a delete on Windows, and a process that
    just ended can hold a file for a moment. Nothing behind a link is touched."""
    for _ in range(20):
        for folder, dirs, files in os.walk(path) if os.name == "nt" else ():
            dirs[:] = [name for name in dirs if not is_link(os.path.join(folder, name))]
            for name in files:
                full = os.path.join(folder, name)
                with contextlib.suppress(OSError):
                    if not is_link(full):
                        os.chmod(full, stat.S_IWRITE)
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path):
            return True
        time.sleep(0.5)
    print(f"preflight: could not remove {path}; delete it by hand", file=sys.stderr)
    return False


def lock(handle) -> bool:
    """Whether this process now holds the open file. The system lets go when the holder ends,
    however it ends."""
    try:
        if os.name == "nt":
            import msvcrt  # pylint: disable=import-outside-toplevel,import-error
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # pylint: disable=import-outside-toplevel,import-error
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def remove_abandoned() -> None:
    """The directories of runs that were killed: `throwaway` made them and nobody holds their
    OWNER file. One without that file is not known to be ours, a link is not what `throwaway`
    makes, and one under a minute old may not be locked yet; all stay."""
    for name in os.listdir(tempfile.gettempdir()):
        path = os.path.join(tempfile.gettempdir(), name)
        owner = os.path.join(path, OWNER)
        try:
            if not name.startswith("preflight-") or is_link(path) or is_link(owner):
                continue
            if time.time() - os.stat(owner).st_mtime < 60:
                continue
            with open(owner, "r+b") as handle:
                dead = lock(handle)
        except OSError:
            continue
        if dead and remove_tree(path):
            print(f"preflight: removed {path}, left behind by a run that was stopped")


@contextlib.contextmanager
def throwaway():
    """A directory that is gone afterwards."""
    path = tempfile.mkdtemp(prefix="preflight-")
    os.chmod(path, 0o755)  # a suite that drops root's privileges still reads the tree
    try:
        with open(os.path.join(path, OWNER), "w+b") as owner:
            lock(owner)
            yield path
    finally:
        remove_tree(path)


@contextlib.contextmanager
def no_survivors():
    """Yields a function that takes a started process. On Windows whatever that process started is
    ended with the block, or with this run. gate-runner.py's taskkill walks parent ids, and Git
    Bash's children lose theirs: a hung one kept the checkout as its directory. Elsewhere
    gate-runner.py signals the whole process group."""
    if os.name != "nt":
        yield lambda process: None
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (class 9), all zero but LimitFlags: KILL_ON_JOB_CLOSE.
    limits = (ctypes.c_uint32 * (36 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28))()
    limits[4] = 0x2000
    kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))

    def take(process) -> None:
        # pylint: disable-next=protected-access
        if not kernel.AssignProcessToJobObject(job, ctypes.c_void_p(int(process._handle))):
            print("preflight: a process that a suite leaves behind will not be stopped", file=sys.stderr)
    try:
        yield take
    finally:
        kernel.TerminateJobObject(job, 1)
        kernel.CloseHandle(job)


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


def measured_seconds(root: str) -> dict:
    """{script suite: the longest `seconds` of a `.crew/verify.json` rule that runs it}."""
    found = {}
    try:
        with open(os.path.join(root, ".crew", "verify.json"), encoding="utf-8") as fh:
            rules = json.load(fh)["rules"]
        for rule in rules:
            for suite in filter(None, map(SUITE_COMMAND.match, rule["run"])):
                found[suite[1]] = max(found.get(suite[1], 0), rule.get("seconds") or 0)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CannotRun(f".crew/verify.json cannot be read: {exc!r}") from exc
    return found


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

    def pytest_step(name: str, paths: list, config: tuple) -> dict:
        return {"name": name, "phase": "heavy", "group": "A", "timeout": 1800, "pytest": True,
                "argv": ["{python}", "-m", "pytest", *paths, *config, "-n", "4", "-m",
                         "not wallclock", *gate.NO_CACHE, "-o", "faulthandler_timeout=300"]}

    def with_report(step: dict) -> list:
        """A pytest step writing its JUnit, and the same selection collected without xdist: under
        -n pytest never prints how many tests were deselected."""
        if step["argv"][1:3] != ["-m", "pytest"]:
            return [step]
        argv, name = step["argv"], "collect-" + step["name"]
        workers = argv.index("-n")
        return [{**step, "argv": [*argv, f"--junitxml={junit_path(out, step['name'])}"]},
                {**step, "name": name, "timeout": 600, "argv": [
                    *argv[:workers], *argv[workers + 2:], "--collect-only", f"--junitxml={junit_path(out, name)}"]}]

    # CI's --rootdir gives a test whose file is named on the command line an id without the file.
    combined = (*gate.COMBINED_CONFIG, "--rootdir", ".")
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
        table.append(pytest_step("pytest-crew", chosen["crew"], () if os.name == "nt" else combined))
    if chosen["dirs"]:
        table.append(pytest_step("pytest-components", chosen["dirs"], combined))
    table += [copied(name, phase="heavy", group=group) for name in chosen["steps"]]
    timeouts = {arg: step.timeout for step in gate.TABLE for arg in step.argv}
    measured = measured_seconds(root)
    for path in chosen["suites"]:
        name = path.removeprefix("scripts/_test/").removesuffix(".py").replace("/", "-")
        shell = path.endswith(".sh")
        table.append({"name": f"suite-{name}", "phase": "heavy", "group": group,
                      "argv": ["bash" if shell else "{python}", path],
                      "needs": ["bash"] if shell else [],
                      "timeout": max(SUITE_SECONDS, timeouts.get(path, 0), MARGIN * measured.get(path, 0))})
    return [each for step in table for each in with_report(step)]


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


def tail(path: str, count) -> list:
    """The last `count` lines that are not blank; every one for None."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return [line.rstrip() for line in fh if line.strip()][-(count or 0):]
    except OSError:
        return []


def run_table(root: str, table: list, out: str) -> list:
    """Every step of `table`, run by the merged tree's gate-runner.py. A step it has no
    result for is NOT RUN."""
    os.makedirs(out, exist_ok=True)
    source, log, gate_out = (os.path.join(out, name) for name in ("table.json", "gate-runner.log", "gate"))
    with open(source, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(table, indent=1))
    argv = [sys.executable, os.path.join(root, "scripts", "gate-runner.py"), "--root", root,
            "--table", source, "--out", gate_out]
    with open(log, "wb") as fh, no_survivors() as take, subprocess.Popen(
            argv, cwd=root, env=leg_env(), stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL) as done:
        take(done)
        try:
            done.wait()
        except BaseException:  # a stopped run: leaving the block would wait for the whole table
            done.kill()
            raise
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


def junit_path(out: str, name: str) -> str:
    # check-test-skips.py reads the Windows crew run under the name of CI's artifact.
    return os.path.join(out, "junit", "crew-windows-core" if name == "pytest-crew" else name, "junit.xml")


# What a test step's own output says. `ran` None: it does not say. `unlisted`: the skips on no
# list. `gaps`: other tests of the selection without a result.
def seen(ran, failed: int = 0, listed: int = 0, unlisted=(), gaps=()) -> dict:
    return {"ran": ran, "failed": failed, "listed": listed, "unlisted": list(unlisted), "gaps": list(gaps)}


def judge(step: dict, tests, unchecked: str = "") -> tuple:
    """(state, reason) of a step gate-runner.py finished, the only place either is decided.
    `tests` is seen() for a test step and None for a check, whose exit code is its whole answer,
    unless `unchecked`, its own line saying it skipped for missing history, says otherwise."""
    state, reason = step["state"], step["reason"]
    if state == FAIL and reason == NO_TESTS and tests is not None and tests["ran"] == 0:
        return NOT_RUN, f"no tests selected ({NO_TESTS})" + "".join(f"; {gap}" for gap in tests["gaps"])
    if state == FAIL:
        return FAIL, "; ".join([reason, *(tests["gaps"] if tests else ())])
    if state != PASS:
        return NOT_RUN, reason or f"unknown result {state}"
    if unchecked:
        return NOT_RUN, unchecked
    if tests is None:
        return PASS, reason
    if tests["failed"]:
        return FAIL, f"exit 0, but its output has {tests['failed']} failed"
    gaps = list(tests["gaps"])
    if tests["unlisted"]:
        shown = ", ".join(tests["unlisted"][:5]) + (", ..." if len(tests["unlisted"]) > 5 else "")
        gaps.insert(0, f"{len(tests['unlisted'])} skipped and on no skip list: {shown}")
    if tests["ran"] is None:
        return NOT_RUN, "; ".join(["exit 0, but its output does not say that a test ran", *gaps])
    if tests["ran"] <= 0:
        return NOT_RUN, "; ".join(["no test ran", *gaps])
    return (INCOMPLETE, "; ".join(gaps)) if gaps else (PASS, reason)


def short_id(test: str) -> str:
    """The id from the test file on: the Linux list was recorded without the directories."""
    return re.sub(r"^(?:[^.:]+\.)+?(?=test_)", "", test)


def listed_skips(checker, root: str) -> set:
    """The skips CI has on this platform. A list that cannot be read excuses nothing."""
    name, key = ("windows-skips.json", "default") if os.name == "nt" else ("linux-skips.json", "combined")
    try:
        return checker.read_baseline(os.path.join(root, "scripts", "baselines", name), (key,))[key]
    except checker.Unreadable:
        return set()


def pytest_seen(root: str, out: str, step: dict, collect: dict) -> dict:
    """From the JUnit of the run, and from the collection for how many tests it should hold."""
    checker = load(root, "scripts/check-test-skips.py")
    listed = listed_skips(checker, root) if step["name"] in PYTEST_STEPS else set()
    lines = tail(os.path.join(out, collect["log"]), 5) if collect.get("log") else []
    summary = next((line for line in reversed(lines) if re.search(r"tests? collected", line)), None)
    gaps, selected, modules = [], 0, {}
    try:
        if summary is None or not (collect["state"] == PASS or collect["reason"] == NO_TESTS):
            raise checker.Unreadable(collect["reason"] or "no summary line")
        modules = checker.not_run(checker.read_junit(junit_path(out, collect["name"])))
        selected = int((re.match(r"\D*?(\d+)(?:/\d+)? tests? collected", summary) or [0, 0])[1])
        left = re.search(r"(\d+) deselected", summary)
        if left:
            gaps.append(f"{left[1]} tests deselected (slow, wallclock or quarantined)")
    except checker.Unreadable as exc:
        gaps.append(f"could not count the tests left out: {exc}")
    try:
        tests = checker.read_junit(junit_path(out, step["name"]))
    except checker.Unreadable as exc:
        return seen(None, gaps=[f"no readable test report ({exc})", *gaps])
    missing = selected - len(tests.keys() - modules.keys())
    if missing > 0:
        gaps.append(f"{missing} selected tests have no result")
    skipped = checker.not_run(tests).keys() | modules.keys()
    unlisted = {test for test in skipped if (test if os.name == "nt" else short_id(test)) not in listed}
    return seen(len(tests.keys() - skipped), sum(result[0] in ("error", "failure") for result in tests.values()),
                len(skipped) - len(unlisted), sorted(unlisted), gaps)


def suite_seen(lines: list) -> dict:
    """From the output of a script suite: unittest's and node's totals, "N passed" or "N cases"
    lines, else its ok/PASS lines. A line that starts with SKIP or NOT RUN is a skip."""
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", line).strip() for line in lines]

    def total(pattern: str, among: list) -> int:
        return sum(int(number) for line in among for number in re.findall(pattern, line))

    skips = [line for line in lines if re.match(r"(SKIP|SKIPPED|NOT RUN|NOT VERIFIED|TOOL MISSING)\b", line)]
    unit = [line for line in lines if re.match(r"Ran \d+ tests? in ", line)]
    node = [line for line in lines if re.match(r"[#\u2139] (pass|fail|skipped|todo) \d+$", line)]
    counts = [line for line in lines if re.search(r"\b\d+ (passed|cases|scenario\(s\))(\W|$)", line)]
    if unit:
        ends = [line for line in lines if re.match(r"(OK|FAILED|NO TESTS RAN)\b", line)]
        skipped = total(r"(?:skipped|expected failures)=(\d+)", ends)
        ran, failed = total(r"^Ran (\d+)", unit) - skipped, total(r"(?:^FAILED \(|, )(?:failures|errors)=(\d+)", ends)
    elif node:
        skipped, failed = total(r"(?:skipped|todo) (\d+)$", node), total(r"fail (\d+)$", node)
        ran = total(r"pass (\d+)$", node) + failed
    elif counts:
        skipped = total(r"\b(\d+) (?:skipped|not run|deselected|xfailed)\b", counts)
        failed = total(r"\b(\d+) (?:failed|errors?)\b", counts[-1:])
        ran = total(r"\b(\d+) (?:passed|cases|scenario)", counts[-1:]) + failed
    else:
        skipped, failed = 0, 0
        ran = sum(bool(re.match(r"(ok|PASS|\[ok\])\b|\[ok\]", line)) for line in lines) or None
    extra = skipped - len(skips)
    return seen(0 if ran is None and skips else ran, failed,
                unlisted=[line[:120] for line in skips] + ["one it only counts"] * extra)


def account(root: str, out: str, steps: list, test_names: set) -> list:
    """The leg's steps as judged. A `collect-` step is part of the pytest step it belongs to."""
    by_name, reported = {step["name"]: step for step in steps}, []
    for step in steps:
        name = step["name"]
        if name.startswith("collect-"):
            continue
        tests = None
        lines = tail(os.path.join(out, step["log"]), None) if step.get("log") else []
        if name in test_names:
            collect = by_name.get("collect-" + name)
            tests = pytest_seen(root, out, step, collect) if collect else suite_seen(lines)
        state, reason = judge(step, tests, next((line.strip() for line in lines if NO_HISTORY.match(line)), ""))
        step = {**step, "state": state, "reason": reason, "exit": step["reason"]}
        if tests is not None:
            skipped = tests["listed"] + len(tests["unlisted"])
            # A step that is NOT RUN vouches for no test, whatever it printed before it stopped.
            step.update(ran=0 if state == NOT_RUN else tests["ran"] or 0, skipped=skipped)
            if state != NOT_RUN and tests["ran"] is not None:
                step["tests"] = f"{tests['ran']} tests ran, {skipped} skipped ({tests['listed']} as in CI)"
        reported.append(step)
    return reported


# ---- the same failure on origin/main ----------------------------------------------

def same_text(text: str) -> str:
    """Without what differs between two runs of one failure: the names of temporary directories, and
    the address in an object's repr. Any other number stays, an exit code in hex above all."""
    return re.sub(r"pytest-of-[^/\\\s]+[/\\]+pytest-\d+|popen-gw\d+|(?<=[/\\])tmp(?:\.\w{10}|\w{8})\b"
                  r"|(?<= at )0x[0-9a-fA-F]+(?=>)", "*", text).strip()


def test_failures(path: str) -> dict:
    """{test: what its failure says} from a JUnit file, or None if that cannot be told. That is the
    whole report: the source down to the line that failed, its number and the error. Empty for a
    test whose report lacks the line or the error."""
    found = {}
    try:
        for case in ElementTree.parse(path).getroot().iter("testcase"):
            for bad in (*case.findall("error"), *case.findall("failure")):
                lines = [line for line in map(same_text, (bad.text or "").splitlines()) if line]
                told = all(any(re.match(part, line) for line in lines) for part in (r"E\s+\S", r">\s+\S|\S+:\d+: in "))
                found.setdefault(f"{case.get('classname', '')}::{case.get('name', '')}", []).append(
                    lines if told else [])
    except (OSError, ElementTree.ParseError):
        return None
    return {test: sum(parts, []) if all(parts) else [] for test, parts in found.items()} or None


def suite_failures(lines: list) -> dict:
    """{FAIL line: its detail} from a script suite's output, or None unless those are all of its
    failures: as many as the suite counts, told apart, and no crash beside them. The detail starts
    with the case it is indented under and the last line before that is no failure, since suites
    use one label in several cases. It is empty when the suite printed nothing below the FAIL line;
    unittest's holds the source lines and their numbers."""
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", line).rstrip() for line in lines]
    unit = any(re.match(r"Ran \d+ tests? in ", line) for line in lines)
    head = re.compile(r"(?:FAIL|ERROR): " if unit else r"\s*(?:FAIL|ERROR)\b:?\s+\S")
    found, told, detail, indent, total, before, case, current = {}, set(), None, 0, 0, "", "", ""
    for line in lines:
        depth = len(line) - len(line.lstrip())
        if head.match(line):
            name = " ".join(same_text(line).split())
            under = case if depth and case else before
            if name in found:
                name += f" (after: {under})"
            if name in found:
                return None
            detail, indent = found.setdefault(name, [] if unit else list(dict.fromkeys((under, before)))), depth
            current = name
        elif unit and re.match(r"={5}|Ran \d", line):
            detail = None
        elif not unit and (depth <= indent or detail is None):
            detail, before = None, same_text(line)
            case = before if line and not depth else case
            if line.startswith("Traceback "):
                return None
        elif detail is not None and not re.match(r"-{5}|Traceback ", line):
            detail.append(same_text(line))
            told.add(current)
        counted = re.findall(r"\b(?:failures|errors)=(\d+)" if unit else r"\b(\d+) (?:failed|errors?)\b", line, re.I)
        if counted and detail is None:
            total = sum(map(int, counted))
    if not found or total != len(found):
        return None
    return {name: detail if name in told else [] for name, detail in found.items()}


def failures(out: str, step: dict) -> dict:
    """What failed in a test step, or None when its output does not say all of it."""
    if step.get("exit") != "exit 1":
        return None
    if step["argv"][1:3] == ["-m", "pytest"]:
        return test_failures(junit_path(out, step["name"]))
    return suite_failures(tail(os.path.join(out, step["log"]), None))


def on_main_row(root: str, item: dict, failed: dict, out: str) -> dict:
    """The table row that repeats `item` on main's tree, or None if main has no such test. Only
    the files with a failure: fewer tests at once also means fewer failures from load."""
    argv = item["argv"]
    if argv[1:3] != ["-m", "pytest"]:
        return item if os.path.isfile(os.path.join(root, argv[1])) else None
    parts = {part for test in failed for part in re.split(r"[.:]+", test.split("[")[0])}
    keep = [arg for arg in argv if not (arg.endswith(".py") and "/" in arg) or (
        os.path.basename(arg)[:-3] in parts and os.path.isfile(os.path.join(root, arg)))]
    if not any(arg.endswith((".py", "/")) for arg in keep):
        return None
    return {**item, "argv": [f"--junitxml={junit_path(out, item['name'])}" if arg.startswith("--junitxml=") else arg
                             for arg in keep]}


def compare_with_main(root: str, table: list, steps: list, out: str) -> None:
    """Turn a failed test step into FAILS ON MAIN when all of its failures are main's too, and say
    in its reason which are. It leaves main's tree in `root`, so it comes last."""
    failed = {step["name"]: failures(out, step) for step in steps if step["state"] == FAIL and "ran" in step}
    failed = {name: found for name, found in failed.items() if found}
    if not failed:
        return
    main_out = os.path.join(out, "main")
    try:
        # Only unittest names the line that failed. Another script suite's output can be compared
        # when the suite is the same file on both sides, not when an equal text may be another check.
        differ = set(names(root, "diff", "--name-only", "HEAD", "refs/remotes/origin/main"))
        for step in steps:
            lines = [detail[:1] for detail in failed.get(step["name"], {}).values()]
            if lines and step["argv"][1] in differ and not all(re.match('File "', "".join(line)) for line in lines):
                del failed[step["name"]]
                step["reason"] += f"; not compared: {step['argv'][1]} differs on origin/main"
        git_out(root, "checkout", "--quiet", "--force", "--detach", "refs/remotes/origin/main")
        git_out(root, "clean", "-ffdxq")
        rows = [on_main_row(root, item, failed[item["name"]], main_out) for item in table if item["name"] in failed]
        rows = [row for row in rows if row]
        done = {step["name"]: step for step in run_table(root, rows, main_out)} if rows else {}
    except (CannotRun, OSError, subprocess.SubprocessError) as exc:
        done = {}
        print(f"preflight: failures not compared with origin/main: {exc}", file=sys.stderr)
    for step in steps:
        name = step["name"]
        if name not in failed or name not in done:
            continue
        there = failures(main_out, {**done[name], "exit": done[name]["reason"]}) or {}
        same = sorted(test for test, detail in failed[name].items() if detail and there.get(test) == detail)
        new = sorted(failed[name].keys() - set(same))
        step["on_main"] = same
        if same:
            step["reason"] += f"; on origin/main too: {', '.join(same)}"
            if new:
                step["reason"] += f"; not on origin/main: {', '.join(new)}"
            else:
                step["state"] = ON_MAIN


def known_skips(root: str, out: str, crew: dict) -> dict:
    """The Windows crew run's skips against the baseline, judged by check-test-skips.py."""
    if not crew.get("ran") and not crew.get("skipped"):
        return step_result("known-skips", NOT_RUN, "the crew tests did not run")
    checker = load(root, "scripts/check-test-skips.py")
    problems, _ = checker.check_core_skips(
        os.path.join(out, "junit"), os.path.join(root, "scripts", "baselines", "windows-skips.json"))
    return step_result("known-skips", FAIL if problems else PASS, "; ".join(problems))


def leg_state(steps: list) -> str:
    """PASS only when every step is a PASS and a test ran."""
    states = {step["state"] for step in steps}
    if FAIL in states:
        return FAIL
    if not any((step.get("ran") or 0) > 0 and step["state"] != NOT_RUN for step in steps):
        return NOT_RUN  # the platform ran no test, whatever else passed
    return PASS if states == {PASS} else INCOMPLETE


def run_leg(job: dict, out: str, plan: bool = False, build=build_table) -> dict:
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
                table = build(root, leg["selected"], job, out)
                if plan:
                    leg["plan"] = table
                    return leg
                chosen = leg["selected"]
                test_names = {*PYTEST_STEPS, *chosen["steps"], *(step["name"] for step in table
                                                                if step["name"].startswith("suite-"))}
                steps = account(root, out, run_table(root, table, out), test_names)
                leg["steps"] += steps
                if not any(step.get("ran") for step in steps):
                    leg["reason"] = "no test ran" if any("ran" in step for step in steps) else "no tests selected"
                crew = [step for step in steps if step["name"] == "pytest-crew"]
                if os.name == "nt" and (crew or job["full"]):
                    leg["steps"].append(known_skips(root, out, crew[0] if crew else {}))
                leg["state"] = leg_state(leg["steps"])
                if leg["state"] == FAIL:  # main's tests can outlast the leg's time limit
                    write_json(os.path.join(out, "leg.json"), leg)
                compare_with_main(root, table, steps, out)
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
    """Run a leg elsewhere and read the leg.json it must write in `out`. Of a leg that was stopped
    only a FAIL counts: it saves that before it runs main's tests."""
    log, stopped = os.path.join(out, "leg.log"), ""
    try:
        try:
            with open(log, "wb") as fh:
                code = subprocess.run(argv, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                      timeout=timeout, check=False).returncode
            stopped = f"exit {code}: {' '.join(tail(log, 2))}" if code != 0 else ""
        except subprocess.TimeoutExpired as exc:
            stopped = str(exc)
        if stopped and not os.path.isfile(os.path.join(out, "leg.json")):
            raise CannotRun(stopped)
        with open(os.path.join(out, "leg.json"), encoding="utf-8") as fh:
            leg = json.load(fh)
        if leg["state"] != leg_state(leg["steps"]):
            raise CannotRun("its result does not match its steps")
        if stopped and leg["state"] != FAIL:
            raise CannotRun(stopped)
        if stopped:
            leg["reason"] = f"stopped early, so its failures may not be compared with origin/main: {stopped}"
        return leg
    except (CannotRun, OSError, ValueError, KeyError, TypeError) as exc:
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
    """From the steps, not from a state a leg claims."""
    states = [leg_state(leg["steps"]) for leg in legs.values()]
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
        print(f"  {step['state']:<10} {step['name']}  {step['seconds']:g}s{'  ' + notes if notes else ''}")
        if step["state"] in (FAIL, ON_MAIN) and step.get("log"):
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
        if git_out(root, "rev-parse", "--is-shallow-repository") != "false":
            raise Refused("this is a shallow clone, so the history checks would skip; "
                          "run git fetch --unshallow first")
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
    remove_abandoned()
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
        print("INCOMPLETE is not a pass: see each step above that is not a PASS")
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
        remove_abandoned()
        write_json(os.path.join(args.leg_out, "leg.json"), run_leg(json.loads(args.leg), args.leg_out))
        return 0
    try:
        return run(args)
    except Refused as exc:
        print(f"preflight: refused, nothing ran: {exc}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
