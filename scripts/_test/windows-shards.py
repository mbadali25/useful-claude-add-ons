#!/usr/bin/env python3
"""Suite for scripts/check-windows-shards.py, the fail-closed fan-in behind the
required `crew-shell-matrix (windows-latest)` check.

Every case builds shard artifacts in a temp directory and runs the checker as
a subprocess. The failing cases are the point: each is one way a test could be
lost, or a Windows job not run, while the required check still went green.

Run: python3 scripts/_test/windows-shards.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from xml.sax.saxutils import quoteattr

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKER = os.path.join(os.path.dirname(HERE), "check-windows-shards.py")

IDS = [
    "plugin/crew/tests/test_a.py::test_one",
    "plugin/crew/tests/test_a.py::test_two[ps1]",
    "plugin/crew/tests/test_a.py::test_two[sh]",
    "plugin/crew/tests/test_b.py::TestThing::test_x[a-b]",
    "plugin/crew/tests/test_b.py::TestThing::test_y",
    "plugin/crew/tests/sub/test_c.py::test_z[x::y]",
]
SLOW_IDS = [f"plugin/crew/tests/test_a.py::test_matrix[{shell}-case{n}]"
            for n in (1, 2, 3) for shell in ("sh", "ps1")]
WALL_IDS = [f"plugin/crew/tests/test_w.py::test_bound[{n}]" for n in range(1, 7)]
# A checker that hangs is a failed case, not a hung CI job.
CHECKER_TIMEOUT = 60
JOBS_OK = ["--job", "default=success", "--job", "slow=success", "--job", "wallclock=success"]


def mangle(nodeid):
    path, bracket, params = nodeid.partition("[")
    names = path.split("::")
    names[0] = names[0].replace("/", ".")[:-3]
    names[-1] += bracket + params
    return ".".join(names[:-1]), names[-1]


def collected_text(ids, stated=None, deselected=0):
    count = len(ids) if stated is None else stated
    summary = (f"{count}/{count + deselected} tests collected ({deselected} deselected) in 1.0s"
               if deselected else f"{count} tests collected in 1.0s")
    return "\n".join(ids) + "\n\n" + summary + "\n"


def junit_text(ids):
    cases = "".join(f"<testcase classname={quoteattr(c)} name={quoteattr(n)} time=\"0.1\"/>"
                    for c, n in (mangle(i) for i in ids))
    return ('<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" '
            f'tests="{len(ids)}">{cases}</testsuite></testsuites>')


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def build_shards(root, set_name, groups, collected):
    """groups: one list of node ids per shard of `set_name` (what its JUnit
    names), None for a shard with no artifact. collected: one transcript per
    shard."""
    for k, ran in enumerate(groups, start=1):
        if ran is None:
            continue
        d = os.path.join(root, f"crew-windows-{set_name}-{k}")
        write(os.path.join(d, "collected.txt"), collected[k - 1])
        write(os.path.join(d, "junit.xml"), junit_text(ran))


def build(root, groups, collected=None, shards=3, whole=True, slow_groups=None,
          slow_collected=None):
    """groups: one list of node ids per default shard. `whole` also writes a
    complete wallclock artifact and the slow shards: `slow_groups` (default a
    complete 3-way partition) with `slow_collected` transcripts (default the
    whole slow set in every shard)."""
    if whole:
        build_shards(root, "wallclock", good_wall_parts(),
                     [collected_text(WALL_IDS, deselected=9)] * 3)
        slow_groups = good_slow_groups() if slow_groups is None else slow_groups
        build_shards(root, "slow", slow_groups,
                     slow_collected or [collected_text(SLOW_IDS, deselected=9)] * len(slow_groups))
    build_shards(root, "default", groups,
                 collected or [collected_text(IDS, deselected=3)] * len(groups))
    return shards


def good_groups():
    return [IDS[0::3], IDS[1::3], IDS[2::3]]


def good_wall_parts():
    return [WALL_IDS[0:2], WALL_IDS[2:4], WALL_IDS[4:6]]


def good_slow_groups():
    return [SLOW_IDS[0::3], SLOW_IDS[1::3], SLOW_IDS[2::3]]


def run(root, extra=None, run_flag="true", decide="success", jobs=None, shards=3,
        event="pull_request", slow_shards=3):
    argv = [sys.executable, CHECKER, "--shards", str(shards), "--slow-shards", str(slow_shards),
            "--wallclock-parts", "3",
            "--artifacts", root,
            "--decide-result", decide, "--run", run_flag, "--event", event] + (JOBS_OK if jobs is None else jobs)
    try:
        proc = subprocess.run(argv + (extra or []), capture_output=True, text=True, check=False,
                              stdin=subprocess.DEVNULL, timeout=CHECKER_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, f"checker did not finish within {CHECKER_TIMEOUT}s"
    return proc.returncode, proc.stdout + proc.stderr


def case_complete_partition_passes(root):
    build(root, good_groups())
    return run(root), (0, "each ran exactly once")


def case_newly_skipped_test_fails(root):
    # Every test is in exactly one shard's JUnit; one of them did not run.
    build(root, good_groups())
    path = os.path.join(root, "crew-windows-slow-2", "junit.xml")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    skipped = '><skipped type="pytest.skip" message="deliberate"/></testcase>'
    write(path, text.replace("/>", skipped, 1))
    return run(root), (1, "newly not run on Windows (slow set, skipped): deliberate")


def case_skip_decision_passes_with_notice(root):
    jobs = ["--job", "default=skipped", "--job", "slow=skipped", "--job", "wallclock=skipped"]
    return run(root, run_flag="false", jobs=jobs), (0, "SKIPPED, not passed")


def case_skip_decision_on_a_push_fails(root):
    jobs = ["--job", "default=skipped", "--job", "slow=skipped", "--job", "wallclock=skipped"]
    return run(root, run_flag="false", jobs=jobs, event="push"), (1, "only a pull_request may skip")


def case_slow_complete_partition_passes(root):
    build(root, good_groups())
    return run(root), (0, "slow set: 6 tests collected by each of 3 shards; slow shard 1: 2, "
                          "slow shard 2: 2, slow shard 3: 2; each ran exactly once")


def case_slow_shard_missing_fails(root):
    build(root, good_groups())
    shutil.rmtree(os.path.join(root, "crew-windows-slow-2"))
    return run(root), (1, "slow shard 2: no artifact directory")


def case_slow_shard_extra_fails(root):
    build(root, good_groups(), slow_groups=good_slow_groups() + [[]])
    return run(root), (1, "unexpected slow shard artifact crew-windows-slow-4 (expected 3 shards)")


def case_slow_ran_nothing_fails(root):
    build(root, good_groups(), slow_groups=[[], [], []])
    return run(root), (1, f"{SLOW_IDS[0]} was collected but ran in no slow shard")


def case_slow_test_in_no_shard_fails(root):
    groups = good_slow_groups()
    lost = groups[2].pop()
    build(root, good_groups(), slow_groups=groups)
    return run(root), (1, f"{lost} was collected but ran in no slow shard")


def case_slow_test_in_two_shards_fails(root):
    groups = good_slow_groups()
    groups[0].append(groups[1][0])
    build(root, good_groups(), slow_groups=groups)
    return run(root), (1, f"{groups[1][0]} ran in slow shard 1 and slow shard 2")


def case_slow_shards_collected_differently_fails(root):
    same = collected_text(SLOW_IDS, deselected=9)
    other = collected_text(SLOW_IDS[:-1], deselected=10)
    build(root, good_groups(), slow_collected=[same, same, other])
    return run(root), (1, "slow shard 3 collected a different slow set than slow shard 1")


def case_slow_shard_ran_an_uncollected_test_fails(root):
    groups = good_slow_groups()
    groups[1].append("plugin/crew/tests/test_a.py::test_matrix[sh-case9]")
    build(root, good_groups(), slow_groups=groups)
    return run(root), (1, "which the slow set does not collect")


def case_old_single_slow_layout_fails(root):
    # The layout before L-1507: one unsplit crew-windows-slow/ and no shards.
    build(root, good_groups(), slow_groups=[])
    d = os.path.join(root, "crew-windows-slow")
    write(os.path.join(d, "collected.txt"), collected_text(SLOW_IDS, deselected=9))
    write(os.path.join(d, "junit.xml"), junit_text(SLOW_IDS))
    return run(root), (1, "unexpected artifact crew-windows-slow: the slow set is split")


def case_old_slow_artifact_beside_complete_shards_fails(root):
    build(root, good_groups())
    d = os.path.join(root, "crew-windows-slow")
    write(os.path.join(d, "collected.txt"), collected_text(SLOW_IDS, deselected=9))
    write(os.path.join(d, "junit.xml"), junit_text(SLOW_IDS))
    return run(root), (1, "unexpected artifact crew-windows-slow: the slow set is split")


def case_old_single_default_layout_fails(root):
    # An unsplit crew-windows-default/ beside complete default shards: main
    # before L-1507 ignored it, the shared partition code rejects it.
    build(root, good_groups())
    d = os.path.join(root, "crew-windows-default")
    write(os.path.join(d, "collected.txt"), collected_text(IDS, deselected=3))
    write(os.path.join(d, "junit.xml"), junit_text(IDS))
    return run(root), (1, "unexpected artifact crew-windows-default: the default set is split")


def case_slow_set_empty_fails(root):
    # Every slow shard collected nothing: an empty slow set is a failure, not
    # a vacuous pass.
    empty = "\nno tests collected (40 deselected) in 0.5s\n"
    build(root, good_groups(), slow_groups=[[], [], []], slow_collected=[empty] * 3)
    rc, text = run(root)
    ok = all(f"slow shard {k}: " in text and "collected no tests" in text for k in (1, 2, 3))
    return (rc if ok else 98, text), (1, "no slow shard produced a usable collection")


def _build_durations(argv):
    builder = os.path.join(os.path.dirname(HERE), "build-windows-durations.py")
    proc = subprocess.run([sys.executable, builder] + argv, capture_output=True, text=True,
                          check=False, stdin=subprocess.DEVNULL, timeout=CHECKER_TIMEOUT)
    return proc.returncode, proc.stdout + proc.stderr


def case_durations_build_then_expand_names_only_timed_functions(root):
    build(root, good_groups())
    committed = os.path.join(root, "committed.json")
    rc, text = _build_durations([root, "--output", committed])
    if rc != 0:
        return (rc, text), (0, "times")
    collected = os.path.join(root, "collected.txt")
    new = "plugin/crew/tests/test_new.py::test_never_timed"
    write(collected, collected_text(["plugin/crew/tests/test_a.py::test_two[new-case]", new]))
    out = os.path.join(root, "expanded.json")
    rc, text = _build_durations(["--expand", collected, "--durations", committed, "--output", out])
    with open(out, encoding="utf-8") as fh:
        expanded = fh.read()
    ok = "test_two[new-case]" in expanded and new not in expanded
    return (rc if ok else 98, text + expanded), (0, ": 1 times")


def case_durations_expand_without_the_file_fails(root):
    collected = os.path.join(root, "collected.txt")
    write(collected, collected_text(IDS))
    return (_build_durations(["--expand", collected, "--durations", os.path.join(root, "none.json"),
                              "--output", os.path.join(root, "out.json")]),
            (1, "none.json"))


def case_slow_shards_flag_missing_is_usage_error(root):
    build(root, good_groups())
    argv = [sys.executable, CHECKER, "--shards", "3", "--artifacts", root,
            "--decide-result", "success", "--run", "true", "--event", "push"] + JOBS_OK
    proc = subprocess.run(argv, capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=CHECKER_TIMEOUT)
    return (proc.returncode, proc.stdout + proc.stderr), (2, "--slow-shards")


def case_wallclock_collected_nothing_fails(root):
    build(root, good_groups())
    for k in (1, 2, 3):
        d = os.path.join(root, f"crew-windows-wallclock-{k}")
        write(os.path.join(d, "collected.txt"), "\nno tests collected in 0.1s\n")
        write(os.path.join(d, "junit.xml"), junit_text([]))
    return run(root), (1, "wallclock part 1: ")


def case_wallclock_ran_an_uncollected_test_fails(root):
    build(root, good_groups())
    write(os.path.join(root, "crew-windows-wallclock-1", "junit.xml"),
          junit_text(WALL_IDS[0:2] + ["plugin/crew/tests/test_w.py::test_other"]))
    return run(root), (1, "which the wallclock set does not collect")


def case_wallclock_part_missing_fails(root):
    build(root, good_groups())
    shutil.rmtree(os.path.join(root, "crew-windows-wallclock-3"))
    return run(root), (1, "wallclock part 3: no artifact directory")


def case_wallclock_test_in_no_part_fails(root):
    build(root, good_groups())
    write(os.path.join(root, "crew-windows-wallclock-2", "junit.xml"), junit_text(WALL_IDS[2:3]))
    return run(root), (1, "test_bound[4] was collected but ran in no wallclock part")


def case_old_unsplit_wallclock_beside_parts_fails(root):
    build(root, good_groups())
    d = os.path.join(root, "crew-windows-wallclock")
    write(os.path.join(d, "collected.txt"), collected_text(WALL_IDS))
    write(os.path.join(d, "junit.xml"), junit_text(WALL_IDS))
    return run(root), (1, "unexpected artifact crew-windows-wallclock")


def case_skip_decision_but_a_job_ran_fails(root):
    jobs = ["--job", "default=skipped", "--job", "slow=failure", "--job", "wallclock=skipped"]
    return run(root, run_flag="false", jobs=jobs), (1, "did not skip: slow=failure")


def case_decide_job_failed_fails(root):
    build(root, good_groups())
    return run(root, decide="failure"), (1, "whether the Windows jobs had to run is unknown")


def case_decide_output_empty_fails(root):
    build(root, good_groups())
    return run(root, run_flag=""), (1, "not true or false")


def case_crlf_collection_from_windows_passes(root):
    crlf = collected_text(IDS, deselected=3).replace("\n", "\r\n")
    build(root, good_groups(), collected=[crlf, crlf, crlf])
    return run(root), (0, "each ran exactly once")


def case_unicode_line_separator_in_an_id_passes(root):
    # U+2028 and U+0085 are line breaks to str.splitlines() but not to pytest:
    # an id holding one is one record, not two.
    ids = IDS + ["plugin/crew/tests/test_u.py::test_sep[a\u2028b]",
                 "plugin/crew/tests/test_u.py::test_sep[c\x85d]"]
    text = collected_text(ids, deselected=3)
    build(root, [ids[0::3], ids[1::3], ids[2::3]], collected=[text, text, text])
    return run(root), (0, "8 tests collected by each of 3 shards")


def case_annotation_text_cannot_forge_a_workflow_command(root):
    groups = good_groups()
    groups[0].append("plugin/crew/tests/test_x.py::test_bad[a\n::warning::forged]")
    build(root, groups)
    rc, text = run(root)
    if any(line.startswith("::warning::forged") for line in text.splitlines()):
        rc = 99
    return (rc, text), (1, "%0A::warning::forged")


def case_shard_job_failed_fails(root):
    build(root, good_groups())
    jobs = ["--job", "default=failure", "--job", "slow=success", "--job", "wallclock=success"]
    return run(root, jobs=jobs), (1, "Windows job default: result 'failure'")


def case_slow_job_cancelled_fails(root):
    build(root, good_groups())
    jobs = ["--job", "default=success", "--job", "slow=cancelled", "--job", "wallclock=success"]
    return run(root, jobs=jobs), (1, "Windows job slow: result 'cancelled'")


def case_wallclock_job_not_reported_fails(root):
    build(root, good_groups())
    jobs = ["--job", "default=success", "--job", "slow=success"]
    return run(root, jobs=jobs), (1, "no result given for Windows job wallclock")


def case_job_reported_twice_fails(root):
    build(root, good_groups())
    return run(root, jobs=JOBS_OK + ["--job", "slow=failure"]), (1, "result given more than once")


def case_missing_shard_artifact_fails(root):
    groups = good_groups()
    groups[2] = None
    build(root, groups)
    return run(root), (1, "shard 3: no artifact directory")


def case_missing_junit_fails(root):
    build(root, good_groups())
    os.remove(os.path.join(root, "crew-windows-default-2", "junit.xml"))
    return run(root), (1, "shard 2:")


def case_missing_collection_fails(root):
    build(root, good_groups())
    os.remove(os.path.join(root, "crew-windows-default-1", "collected.txt"))
    return run(root), (1, "shard 1:")


def case_test_in_no_shard_fails(root):
    groups = good_groups()
    lost = groups[1].pop()
    build(root, groups)
    return run(root), (1, f"{lost} was collected but ran in no shard")


def case_test_twice_in_one_shard_fails(root):
    groups = good_groups()
    groups[0].append(groups[0][0])
    build(root, groups)
    return run(root), (1, "shard 1: plugin.crew.tests.test_a::test_one ran 2 times")


def case_slow_test_ran_twice_fails(root):
    groups = good_slow_groups()
    groups[0].append(groups[0][0])
    build(root, good_groups(), slow_groups=groups)
    return run(root), (1, "slow shard 1: plugin.crew.tests.test_a::test_matrix[sh-case1] ran 2 times")


def case_test_in_two_shards_fails(root):
    groups = good_groups()
    groups[0].append(groups[1][0])
    build(root, groups)
    return run(root), (1, f"{groups[1][0]} ran in shard 1 and shard 2")


def case_extra_test_fails(root):
    groups = good_groups()
    groups[2].append("plugin/crew/tests/test_d.py::test_new")
    build(root, groups)
    return run(root), (1, "which the default set does not collect")


def case_shards_collected_differently_fails(root):
    other = collected_text(IDS[:-1], deselected=3)
    same = collected_text(IDS, deselected=3)
    build(root, good_groups(), collected=[same, other, same])
    return run(root), (1, "shard 2 collected a different default set")


def case_same_set_other_order_fails(root):
    reordered = collected_text(list(reversed(IDS)), deselected=3)
    same = collected_text(IDS, deselected=3)
    build(root, good_groups(), collected=[same, reordered, same])
    return run(root), (1, "shard 2 collected a different default set")


def case_count_line_disagrees_fails(root):
    bad = collected_text(IDS, stated=len(IDS) + 1)
    same = collected_text(IDS)
    build(root, good_groups(), collected=[bad, same, same])
    return run(root), (1, "pytest says 7 tests collected, the list has 6")


def case_unfinished_collection_fails(root):
    cut = "\n".join(IDS) + "\n"
    same = collected_text(IDS)
    build(root, good_groups(), collected=[same, same, cut])
    return run(root), (1, "no 'N tests collected' line")


def case_empty_collection_fails(root):
    empty = "\nno tests collected (6 deselected) in 0.5s\n"
    build(root, [[], [], []], collected=[empty, empty, empty])
    return run(root), (1, "collected no tests")


def case_garbage_in_collection_fails(root):
    junk = "plugin/crew/tests/test_a.py: 3\n" + collected_text(IDS)
    same = collected_text(IDS)
    build(root, good_groups(), collected=[junk, same, same])
    return run(root), (1, "not a node id")


def case_unreadable_junit_fails(root):
    build(root, good_groups())
    write(os.path.join(root, "crew-windows-default-1", "junit.xml"), "<testsuites><testsuite>")
    return run(root), (1, "shard 1:")


def case_extra_shard_artifact_fails(root):
    build(root, good_groups() + [[]], collected=None)
    return run(root), (1, "unexpected shard artifact crew-windows-default-4")


def case_four_shards_complete_passes(root):
    groups = [IDS[0::4], IDS[1::4], IDS[2::4], IDS[3::4]]
    build(root, groups)
    return run(root, shards=4), (0, "each ran exactly once")


def case_no_artifacts_at_all_fails(root):
    return run(root), (1, "no shard produced a usable collection")


# ---- --core-shards: pr-tests.yml's one Windows set ---------------------------------

def build_core(root, groups):
    build_shards(root, "core", groups, [collected_text(IDS, deselected=3)] * len(groups))


def run_core(root, *extra, result="success", run_flag="true", event="push"):
    argv = [sys.executable, CHECKER, "--core-shards", "2", "--artifacts", root, "--decide-result", "success",
            "--run", run_flag, "--event", event, "--job", f"core={result}", *extra]
    proc = subprocess.run(argv, capture_output=True, text=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=CHECKER_TIMEOUT)
    return proc.returncode, proc.stdout + proc.stderr


def case_core_complete_partition_passes(root):
    build_core(root, [IDS[0::2], IDS[1::2]])
    return run_core(root), (0, "core set: 6 tests collected by each of 2 shards")


def case_core_lost_test_fails(root):
    build_core(root, [IDS[0::2], IDS[1::2][:-1]])
    return run_core(root), (1, f"{IDS[5]} was collected but ran in no core shard")


def case_core_missing_shard_fails(root):
    build_core(root, [IDS[0::2], None])
    return run_core(root), (1, "core shard 2: no artifact directory")


def case_core_failed_job_fails(root):
    build_core(root, [IDS[0::2], IDS[1::2]])
    return run_core(root, result="failure"), (1, "Windows job core: result 'failure'")


def case_core_newly_skipped_test_fails(root):
    build_core(root, [IDS[0::2], IDS[1::2]])
    path = os.path.join(root, "crew-windows-core-1", "junit.xml")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    write(path, text.replace("/>", '><skipped type="pytest.skip" message="deliberate"/></testcase>', 1))
    return run_core(root), (1, "newly not run on Windows (core set, skipped): deliberate")


def case_core_skip_on_a_pr_passes_with_notice(root):
    return (run_core(root, result="skipped", run_flag="false", event="pull_request"),
            (0, "SKIPPED, not passed"))


def case_core_skip_on_a_push_fails(root):
    return run_core(root, result="skipped", run_flag="false"), (1, "only a pull_request may skip")


def case_core_with_the_full_counts_is_a_usage_error(root):
    return run_core(root, "--shards", "3"), (2, "--core-shards replaces")


CASES = [(name[len("case_"):], fn) for name, fn in sorted(globals().items())
         if name.startswith("case_")]


def main() -> int:
    passed = failed = 0
    for name, fn in CASES:
        with tempfile.TemporaryDirectory() as root:
            got, want = fn(root)
        rc, text = got
        want_rc, needle = want
        if rc == want_rc and needle in text:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}\n       expected rc {want_rc} with {needle!r}\n"
                  f"       got rc {rc}:\n" + "\n".join("         " + l for l in text.splitlines()))
    print(f"\nwindows-shards: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
