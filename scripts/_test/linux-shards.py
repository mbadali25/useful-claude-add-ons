#!/usr/bin/env python3
"""Suite for scripts/check-linux-shards.py, the fail-closed fan-in behind the
required `test (3.11|3.12|3.13)` checks.

Each case builds shard artifacts in a temp directory and runs the checker as a
subprocess. The failing cases are the point: each is a way a test could be lost
while the check went green. The partition rules themselves are covered case by
case in windows-shards.py; here they are proven to be applied to this layout.
The last cases read pytest-crew.yml and check the jobs around the checker.

Run: python3 scripts/_test/linux-shards.py
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CHECKER = os.path.join(REPO, "scripts", "check-linux-shards.py")
TIMEOUT = 60


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FIX = _load("windows_shards_suite", os.path.join(HERE, "windows-shards.py"))
IDS = FIX.IDS
WALL = [f"plugin/crew/tests/test_w.py::test_bound[{n}]" for n in range(4)]


def shard(root, name, k, collected, ran, python="3.12"):
    d = os.path.join(root, f"crew-linux-{python}-{name}-{k}")
    FIX.write(os.path.join(d, "collected.txt"), FIX.collected_text(collected, deselected=2))
    FIX.write(os.path.join(d, "junit.xml"), FIX.junit_text(ran))


def build(root, python="3.12"):
    for k in (1, 2, 3):
        shard(root, "combined", k, IDS, IDS[k - 1::3], python)
    for k in (1, 2):
        shard(root, "wallclock", k, WALL, WALL[k - 1::2], python)


def run(root, **over):
    opts = {"python": "3.12", "event": "pull_request", "artifacts": root, "select-result": "success",
            "combined": "true", "crew": "true", "splits": "3", "wallclock-splits": "2"}
    jobs = over.pop("jobs", ["combined=success", "wallclock=success"])
    opts.update({k.replace("_", "-"): v for k, v in over.items()})
    argv = [sys.executable, CHECKER]
    for key, value in opts.items():
        argv += [f"--{key}", value]
    for job in jobs:
        argv += ["--job", job]
    done = subprocess.run(argv, capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    return done.returncode, done.stdout + done.stderr


def case_complete_shards_pass(root):
    build(root)
    return run(root), (0, "test (3.12): PASS")


def case_unsplit_subset_passes(root):
    # A PR that does not select crew's whole suite: one shard, no wallclock set.
    shard(root, "combined", 1, IDS[:2], IDS[:2])
    return run(root, crew="false", splits="1"), (0, "wallclock set SKIPPED, not passed")


def case_nothing_selected_on_a_pr_passes(root):
    return run(root, combined="false", crew="false", splits="1"), (0, "combined set SKIPPED, not passed")


def case_test_in_no_shard_fails(root):
    build(root)
    shard(root, "combined", 2, IDS, IDS[1::3][:-1])
    return run(root), (1, "was collected but ran in no combined shard")


def case_test_in_two_shards_fails(root):
    build(root)
    shard(root, "combined", 2, IDS, IDS[1::3] + IDS[:1])
    return run(root), (1, "ran in combined shard 1 and combined shard 2")


def case_missing_shard_fails(root):
    build(root)
    return run(root, splits="4"), (1, "combined shard 4: no artifact directory")


def case_extra_shard_fails(root):
    build(root)
    return run(root, splits="2"), (1, "unexpected combined shard artifact crew-linux-3.12-combined-3")


def case_lost_wallclock_test_fails(root):
    build(root)
    shard(root, "wallclock", 2, WALL, WALL[1:2])
    return run(root), (1, "was collected but ran in no wallclock shard")


def case_another_pythons_artifacts_do_not_count(root):
    build(root, python="3.13")
    return run(root), (1, "no combined shard produced a usable collection")


def case_failed_shard_job_fails(root):
    build(root)
    return run(root, jobs=["combined=failure", "wallclock=success"]), (1, "job combined: result 'failure'")


def case_skipped_shard_job_fails(root):
    build(root)
    return run(root, jobs=["combined=success", "wallclock=skipped"]), (1, "job wallclock: result 'skipped'")


def case_cancelled_shard_job_fails(root):
    build(root)
    return run(root, jobs=["combined=cancelled", "wallclock=success"]), (1, "job combined: result 'cancelled'")


def case_unreported_job_fails(root):
    build(root)
    return run(root, jobs=["combined=success"]), (1, "0 results given for job wallclock")


def case_job_reported_twice_fails(root):
    build(root)
    return run(root, jobs=["combined=success", "combined=success", "wallclock=success"]), \
        (1, "2 results given for job combined")


def case_failed_select_job_fails(root):
    build(root)
    return run(root, select_result="failure"), (1, "which suites had to run is unknown")


def case_empty_selection_fails(root):
    build(root)
    return run(root, combined=""), (1, "the combined set's selection is ''")


def case_unselected_off_a_pull_request_fails(root):
    build(root)
    return run(root, crew="false", event="push"), (1, "only a pull_request may skip it")


def case_unselected_set_that_left_an_artifact_fails(root):
    build(root)
    return run(root, crew="false"), (1, "was not selected, but left artifacts")


def _workflow():
    import yaml  # pylint: disable=import-outside-toplevel
    with open(os.path.join(REPO, ".github", "workflows", "pytest-crew.yml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)["jobs"]


def _steps(job, text):
    return [s for s in job["steps"] if text in str(s.get("run", ""))]


def case_the_required_job_always_runs_and_checks_every_shard_job(root):
    # The required names come from the `test` job's id and matrix. A skipped
    # required check counts as passed, so it must run whatever happened above.
    del root
    job = _workflow()["test"]
    checks = _steps(job, "scripts/check-linux-shards.py")
    ok = (str(job.get("if")).strip() == "always()" and "name" not in job
          and set(job["needs"]) == {"select", "test-combined", "test-wallclock"}
          and job["strategy"]["matrix"] == {"python-version": ["3.11", "3.12", "3.13"]}
          and len(checks) == 1 and checks[0]["if"] == "env.RUN_LEG == 'true'"
          and "continue-on-error" not in checks[0] and "continue-on-error" not in job)
    return (0 if ok else 1, repr({k: v for k, v in job.items() if k != "steps"})), (0, "")


def case_the_wallclock_shards_have_a_machine_to_themselves(root):
    # They assert elapsed time against a real bound: no xdist, and never on the
    # self-hosted pool, whose runners share one host with busy workers.
    del root
    job = _workflow()["test-wallclock"]
    runs = [s["run"] for s in _steps(job, "-m wallclock") if "--collect-only" not in s["run"]]
    ok = job["runs-on"] == "ubuntu-latest" and len(runs) == 1 and " -n " not in runs[0]
    return (0 if ok else 1, f"{job['runs-on']} {runs}"), (0, "")


# ---- pr-tests.yml: the small set a PR and a push run (owner, 2026-12-30) ----------

def minimal(root, *extra, event="push", combined="true", result="success"):
    argv = [sys.executable, CHECKER, "--minimal", "--python", "3.12", "--event", event,
            "--artifacts", root, "--select-result", "success", "--combined", combined,
            "--splits", "3", "--job", f"combined={result}", *extra]
    done = subprocess.run(argv, capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    return done.returncode, done.stdout + done.stderr


def build_combined(root, lose=0):
    for k in (1, 2, 3):
        shard(root, "combined", k, IDS, IDS[k - 1::3][lose if k == 2 else 0:])


def case_minimal_complete_passes(root):
    build_combined(root)
    return minimal(root), (0, "wallclock set NOT RUN here")


def case_minimal_lost_test_fails(root):
    build_combined(root, lose=1)
    return minimal(root), (1, "was collected but ran in no combined shard")


def case_minimal_failed_job_fails(root):
    build_combined(root)
    return minimal(root, result="failure"), (1, "job combined: result 'failure'")


def case_minimal_unselected_on_a_push_fails(root):
    return minimal(root, combined="false"), (1, "only a pull_request may skip it")


def case_minimal_with_a_wallclock_job_fails(root):
    build_combined(root)
    return minimal(root, "--job", "wallclock=success"), (1, "1 results given for job wallclock, expected 0")


def case_minimal_with_a_wallclock_artifact_fails(root):
    build(root)
    return minimal(root), (1, "unexpected artifact crew-linux-3.12-wallclock-1")


def case_without_minimal_the_wallclock_arguments_are_required(root):
    argv = [sys.executable, CHECKER, "--python", "3.12", "--event", "push", "--artifacts", root,
            "--select-result", "success", "--combined", "true", "--splits", "3", "--job", "combined=success"]
    done = subprocess.run(argv, capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    return (done.returncode, done.stderr), (2, "required without --minimal")


def _load_workflow(name):
    import yaml  # pylint: disable=import-outside-toplevel
    with open(os.path.join(REPO, ".github", "workflows", name), encoding="utf-8") as fh:
        text = yaml.safe_load(fh)
    # YAML 1.1 reads the bare key `on` as True.
    return text[True], text["jobs"]


def case_pr_tests_required_jobs_always_run_and_check_every_test_job(root):
    del root
    _, jobs = _load_workflow("pr-tests.yml")
    linux, windows = jobs["test"], jobs["crew-windows-gate"]
    ok = ("name" not in linux and linux["strategy"]["matrix"] == {"python-version": ["3.11", "3.12", "3.13"]}
          and set(linux["needs"]) == {"select", "test-combined"}
          and windows["name"] == "crew-shell-matrix (windows-latest)"
          and set(windows["needs"]) == {"crew-windows-decide", "crew-windows-core"})
    for job, script in ((linux, "scripts/check-linux-shards.py"), (windows, "scripts/check-windows-shards.py")):
        checks = _steps(job, script)
        # No `if:` on the check: all three legs report the one 3.12 run.
        ok = (ok and str(job.get("if")).strip() == "always()" and "continue-on-error" not in job
              and len(checks) == 1 and "if" not in checks[0] and "continue-on-error" not in checks[0])
    return (0 if ok else 1, f"{linux}\n{windows}"), (0, "")


def case_only_one_workflow_reports_the_required_test_names_on_a_pr(root):
    # Two workflows reporting one required name: either could satisfy it.
    del root
    small, _ = _load_workflow("pr-tests.yml")
    full, _ = _load_workflow("pytest-crew.yml")
    ok = (small.keys() == {"push", "pull_request"} and small["push"] == {"branches": ["main"]}
          and full.keys() == {"workflow_dispatch", "schedule"})
    return (0 if ok else 1, f"pr-tests.yml: {small}\npytest-crew.yml: {full}"), (0, "")


def case_pr_tests_shard_counts_agree(root):
    del root
    _, jobs = _load_workflow("pr-tests.yml")
    core, gate = jobs["crew-windows-core"], jobs["crew-windows-gate"]
    count = len(core["strategy"]["matrix"]["group"])
    runs = _steps(core, "--splits")
    ok = (len(runs) == 1 and f"--splits {count} " in runs[0]["run"]
          and f"--core-shards {count} " in _steps(gate, "check-windows-shards.py")[0]["run"])
    files = core["env"]["CORE_TESTS"].split()
    gone = [path for path in files if not os.path.isfile(os.path.join(REPO, path))]
    ok = ok and files and not gone and len(set(files)) == len(files)
    return (0 if ok else 1, f"{count} shards; missing files: {gone}"), (0, "")


CASES = [(name[len("case_"):], fn) for name, fn in sorted(globals().items())
         if name.startswith("case_")]


def main() -> int:
    failed = 0
    for name, fn in CASES:
        with tempfile.TemporaryDirectory() as root:
            (rc, text), (want_rc, needle) = fn(root)
        ok = rc == want_rc and needle in text
        failed += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
        if not ok:
            print(f"       expected rc {want_rc} with {needle!r}, got rc {rc}:\n{text}")
    print(f"\nlinux-shards: {len(CASES) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
