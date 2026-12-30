#!/usr/bin/env python3
"""The fan-in for crew's sharded Windows CI: pass only when nothing was lost.

    python3 scripts/check-windows-shards.py --shards 12 --slow-shards 3 --wallclock-parts 3 \
        --artifacts <dir> --decide-result <result> --run <true|false> --event <event_name> \
        --job default=<result> --job slow=<result> --job wallclock=<result>

`.github/workflows/pytest-crew.yml` splits the Windows half of
`crew-shell-matrix` into parallel jobs: the default set in `--shards` groups
and the `slow` set in `--slow-shards` groups (both by pytest-split), and the
`wallclock` set in `--wallclock-parts` parts, each a job of its own that runs
its tests serially. Branch protection
requires ONE check, `crew-shell-matrix (windows-latest)`, and that check is the
job that runs this script. So this script is the only thing standing between a
lost test and a green required check, and it fails closed: anything it cannot
read, find or match is a failure, never a pass.

It passes when either

- the decide job succeeded and said `run=false` on a `pull_request` (a PR
  that changes nothing under plugin/crew/ or the workflow), and every Windows
  job was skipped; or
- the decide job succeeded and said `run=true`, every Windows job's result is
  `success`, nothing is newly skipped (check-test-skips.py), and each split set's shards ran exactly that set -- the
  default set across `crew-windows-default-<k>/` (k = 1..shards), the slow
  set across `crew-windows-slow-<k>/` (k = 1..slow-shards) and the wallclock
  set across `crew-windows-wallclock-<k>/` (k = 1..wallclock-parts), each
  checked the same way:

  * each shard's artifact directory holds `collected.txt` (that shard's
    `pytest --collect-only -q` of the WHOLE set, before splitting) and
    `junit.xml` (what the shard ran); a missing shard directory, or one
    numbered past the shard count, fails, naming it;
  * every shard collected the same node ids, in the same order (pytest-split
    assumes it), and the count matches pytest's own "N tests collected" line;
  * every collected test appears in exactly one shard's JUnit, exactly once
    (a testcase recorded twice is a failure), and no shard's
    JUnit names a test the collection does not have.

  An unsplit `crew-windows-default/`, `crew-windows-slow/` or
  `crew-windows-wallclock/` artifact (the layouts before each set was split)
  is unexpected: a stale job uploading one fails the gate rather than being ignored.

JUnit records (classname, name), not node ids. A node id is mapped the way
pytest's junitxml does it (`_pytest.junitxml.mangle_test_address`): the file
path loses `.py` and its separators become dots, `::` parts join with dots,
and the last part (with any `[params]`) is the name. Two node ids that map to
the same pair make the run fail as ambiguous rather than be counted once.

`--core-shards N` is for pr-tests.yml, whose one Windows job is `core`, a list of
whole test files: the same rules over `crew-windows-core-<k>/` (k = 1..N), in place
of the three sets.

Exit 0: pass. Exit 1: a failure, one `::error::` line per problem. Exit 2: usage.
"""

from __future__ import annotations

import argparse
import collections
import importlib.util
import os
import re
import sys
import xml.etree.ElementTree as ET

SET_PREFIX = "crew-windows-"
COLLECTED = "collected.txt"
JUNIT = "junit.xml"
_COUNT_RE = re.compile(r"^(?:(\d+)/)?(\d+) tests? collected")
_NO_TESTS_RE = re.compile(r"^no tests collected")
# Every Windows job the workflow runs. One the call does not report is a
# failure: a job dropped from the fan-in's `needs` must not pass unseen.
REQUIRED_JOBS = ("default", "slow", "wallclock")
# The split sets, each in shards `crew-windows-<name>-<k>/`: set name -> the
# label its problems are reported under. An unsplit `crew-windows-<name>/`
# beside a split set's shards is a stale layout and fails.
SPLIT_SETS = {"default": "shard", "slow": "slow shard", "wallclock": "wallclock part",
              "core": "core shard"}


def escape_annotation(text: str) -> str:
    """GitHub's workflow-command data encoding: a test name holding a line
    break must not start a command line of its own."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def mangle(nodeid: str) -> tuple:
    """(classname, name) as pytest's junitxml writes them for `nodeid`."""
    path, bracket, params = nodeid.partition("[")
    names = path.split("::")
    names[0] = re.sub(r"\.py$", "", names[0].replace("/", "."))
    names[-1] += bracket + params
    return ".".join(names[:-1]), names[-1]


def read_collected(path: str) -> tuple:
    """(node ids, problems) from a `pytest --collect-only -q` transcript.

    The ids are the leading lines up to the first blank one; every one must be
    a node id. The summary line further down must state the same count."""
    try:
        # Written on Windows by a redirected python: CRLF line ends, which
        # newline=None (universal newlines) reads as "\n". Strict decoding: a
        # transcript that is not UTF-8 is a failure, not a guess.
        # Split on "\n" only: str.splitlines() also breaks on U+2028, U+0085
        # and other characters a node id may legally hold.
        with open(path, encoding="utf-8", errors="strict", newline=None) as fh:
            lines = fh.read().split("\n")
    except (OSError, UnicodeDecodeError) as exc:
        return [], [f"{path}: cannot read: {exc}"]
    ids = []
    i = 0
    while i < len(lines) and lines[i].strip():
        line = lines[i].strip()
        if "::" not in line:
            return [], [f"{path}:{i + 1}: not a node id: {line!r}"]
        ids.append(line)
        i += 1
    stated = None
    for line in lines[i:]:
        text = line.strip().strip("=").strip()
        match = _COUNT_RE.match(text)
        if match:
            stated = int(match.group(1) or match.group(2))
            break
        if _NO_TESTS_RE.match(text):
            stated = 0
            break
    problems = []
    if stated is None:
        problems.append(f"{path}: no 'N tests collected' line; the collection did not finish")
    elif stated != len(ids):
        problems.append(f"{path}: pytest says {stated} tests collected, the list has {len(ids)}")
    if not ids:
        problems.append(f"{path}: collected no tests")
    return ids, problems


def read_junit(path: str) -> tuple:
    """(set of (classname, name), problems) for every testcase in a JUnit file.

    pytest writes one testcase per test, so a name recorded twice means the
    test ran twice: that is reported, not folded into the set."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        return set(), [f"{path}: cannot read: {exc}"]
    counts = collections.Counter(
        (case.get("classname", ""), case.get("name", "")) for case in root.iter("testcase"))
    problems = [f"{c}::{n} ran {k} times" for (c, n), k in sorted(counts.items()) if k > 1]
    return set(counts), problems[:20]


def check_partition(artifacts: str, shards: int, set_name: str = "default",
                    set_prefix: str = SET_PREFIX, label: str = "") -> list:
    """The shards `<set_prefix><set_name>-<k>/` (k = 1..shards) together ran
    exactly the set each of them collected, every test exactly once.
    scripts/check-linux-shards.py passes its own prefix and label."""
    label = label or SPLIT_SETS[set_name]
    prefix = f"{set_prefix}{set_name}-"
    problems = []
    collections = {}
    ran = {}
    for k in range(1, shards + 1):
        shard_dir = os.path.join(artifacts, f"{prefix}{k}")
        if not os.path.isdir(shard_dir):
            problems.append(f"{label} {k}: no artifact directory {shard_dir}")
            continue
        ids, found = read_collected(os.path.join(shard_dir, COLLECTED))
        problems += [f"{label} {k}: {p}" for p in found]
        if ids:
            collections[k] = ids
        keys, found = read_junit(os.path.join(shard_dir, JUNIT))
        problems += [f"{label} {k}: {p}" for p in found]
        if keys or not found:
            ran[k] = keys
    present = os.listdir(artifacts) if os.path.isdir(artifacts) else []
    extra_dirs = sorted(
        name for name in present
        if name.startswith(prefix)
        and name[len(prefix):] not in {str(k) for k in range(1, shards + 1)})
    problems += [f"unexpected {label} artifact {name} (expected {shards} shards)"
                 for name in extra_dirs]
    if f"{set_prefix}{set_name}" in present:
        problems.append(f"unexpected artifact {set_prefix}{set_name}: the {set_name} set is "
                        f"split into {shards} shards ({prefix}1..{shards}), so an unsplit "
                        "artifact is a stale layout")
    if not collections:
        return problems + [f"no {label} produced a usable collection; nothing to check against"]
    reference_shard = min(collections)
    reference = collections[reference_shard]
    for k, ids in sorted(collections.items()):
        if ids != reference:
            only_here = sorted(set(ids) - set(reference))[:5]
            only_there = sorted(set(reference) - set(ids))[:5]
            problems.append(
                f"{label} {k} collected a different {set_name} set than {label} {reference_shard} "
                f"({len(ids)} vs {len(reference)}; only in {k}: {only_here}; "
                f"only in {reference_shard}: {only_there})")
    expected = {}
    for nodeid in reference:
        key = mangle(nodeid)
        if key in expected:
            problems.append(f"ambiguous JUnit name {key}: {expected[key]} and {nodeid}")
        expected[key] = nodeid
    seen = {}
    for k, keys in sorted(ran.items()):
        for key in sorted(keys - expected.keys())[:20]:
            problems.append(f"{label} {k} ran {key[0]}::{key[1]}, "
                            f"which the {set_name} set does not collect")
        for key in keys & expected.keys():
            if key in seen:
                problems.append(f"{expected[key]} ran in {label} {seen[key]} and {label} {k}")
            else:
                seen[key] = k
    if len(ran) == shards:
        missing = [nodeid for key, nodeid in expected.items() if key not in seen]
        for nodeid in missing[:20]:
            problems.append(f"{nodeid} was collected but ran in no {label}")
        if len(missing) > 20:
            problems.append(f"... and {len(missing) - 20} more tests ran in no {label}")
    if not problems:
        per_shard = ", ".join(f"{label} {k}: {len(ran[k])}" for k in sorted(ran))
        print(f"{set_name} set: {len(reference)} tests collected by each of {shards} shards; "
              f"{per_shard}; each ran exactly once")
    return problems


def check_skips(artifacts: str, core: bool = False) -> list:
    """A skipped test is in the JUnit, so check_partition counts it as run. This
    fails one that is not on the recorded list (CLDDEV-331)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "check-test-skips.py")
    spec = importlib.util.spec_from_file_location("check_test_skips", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    problems, notices = (module.check_core_skips if core else module.check_skips)(artifacts)
    for notice in notices:
        print(f"::notice::{escape_annotation(notice)}")
    return problems


def _job(text: str) -> tuple:
    name, sep, result = text.partition("=")
    if not sep or not name:
        raise argparse.ArgumentTypeError(f"{text!r} is not NAME=RESULT")
    return name, result


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--shards", type=int, help="default-set shard count")
    ap.add_argument("--slow-shards", type=int, help="slow-set shard count")
    ap.add_argument("--wallclock-parts", type=int, help="wallclock-set part count")
    ap.add_argument("--core-shards", type=int, help="core-set shard count, in place of the three above")
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--decide-result", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--event", required=True, help="github.event_name")
    ap.add_argument("--job", type=_job, action="append", required=True,
                    help="NAME=RESULT for every Windows job; repeat")
    args = ap.parse_args(argv)
    full = (args.shards, args.slow_shards, args.wallclock_parts)
    if args.core_shards is not None:
        if full != (None, None, None):
            ap.error("--core-shards replaces --shards, --slow-shards and --wallclock-parts")
        if args.core_shards < 1:
            ap.error("--core-shards must be >= 1")
        return args
    if None in full:
        ap.error("--shards, --slow-shards and --wallclock-parts are required without --core-shards")
    if args.shards < 1:
        ap.error("--shards must be >= 1")
    if args.slow_shards < 1:
        ap.error("--slow-shards must be >= 1")
    if args.wallclock_parts < 1:
        ap.error("--wallclock-parts must be >= 1")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    problems = []
    named = [name for name, _ in args.job]
    for name in REQUIRED_JOBS if args.core_shards is None else ("core",):
        if name not in named:
            problems.append(f"no result given for Windows job {name}")
    for name in sorted({n for n in named if named.count(n) > 1}):
        problems.append(f"Windows job {name}: result given more than once")
    if args.decide_result != "success":
        problems.append(f"the decide job's result is {args.decide_result!r}, so whether the "
                        "Windows jobs had to run is unknown")
    elif args.run not in ("true", "false"):
        problems.append(f"the decide job's run output is {args.run!r}, not true or false")
    elif args.run == "false" and args.event != "pull_request":
        problems.append(f"the decide job said skip on a {args.event!r} event; only a "
                        "pull_request may skip the Windows jobs")
    elif args.run == "false":
        ran = [f"{name}={result}" for name, result in args.job if result != "skipped"]
        if ran:
            problems.append("the decide job said skip, but these jobs did not skip: "
                            + ", ".join(ran))
        else:
            print("::notice::crew-shell-matrix (windows-latest) SKIPPED, not passed: this PR "
                  "changes nothing under plugin/crew/ or in the workflow that runs them.")
    else:
        for name, result in args.job:
            if result != "success":
                problems.append(f"Windows job {name}: result {result!r}")
        if args.core_shards is None:
            problems += check_partition(args.artifacts, args.shards, "default")
            problems += check_partition(args.artifacts, args.slow_shards, "slow")
            problems += check_partition(args.artifacts, args.wallclock_parts, "wallclock")
        else:
            problems += check_partition(args.artifacts, args.core_shards, "core")
        problems += check_skips(args.artifacts, core=args.core_shards is not None)
    for problem in problems:
        print(f"::error::{escape_annotation(problem)}")
    if problems:
        print(f"crew-shell-matrix (windows-latest): FAIL, {len(problems)} problem(s)")
        return 1
    print("crew-shell-matrix (windows-latest): PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
