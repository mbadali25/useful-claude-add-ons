#!/usr/bin/env python3
"""The test times pytest-crew.yml shards crew's Windows tests by.

    gh run download <run-id> -p 'crew-windows-*' -D <dir>     # once per green run
    python3 scripts/build-windows-durations.py <dir> [<dir> ...]     # rebuild the file
    python3 scripts/build-windows-durations.py --expand <collected.txt> --output <json>

The committed file holds one time per test FUNCTION, not per parametrised case
(about 14,000 lines, not 53,000): the mean over its cases of each case's median
`junit.xml` time (setup, call and teardown) across the runs given. CI runs
`--expand` to turn it into the per-node-id file pytest-split reads, for the
tests that job collected. A function the file does not name is left out there,
and pytest-split gives it the average, so every test is still assigned to a
shard. The times only balance the shards; check-windows-shards.py is what
proves every test ran exactly once.
"""

from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import os
import statistics
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
DURATIONS = os.path.join(HERE, "baselines", "windows-durations.json")
SETS = ("default", "slow", "wallclock")


def _checker():
    """check-windows-shards.py, for its node id <-> JUnit name rules."""
    spec = importlib.util.spec_from_file_location(
        "check_windows_shards", os.path.join(HERE, "check-windows-shards.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def function_of(nodeid: str) -> str:
    return nodeid.partition("[")[0]


def read_run(run_dir: str, checker) -> dict:
    """{node id: seconds} for one run; raises ValueError on an unreadable shard."""
    times = {}
    shards = sorted(
        name for name in os.listdir(run_dir)
        if any(name.startswith(f"{checker.SET_PREFIX}{s}-") for s in SETS))
    if not shards:
        raise ValueError(f"{run_dir}: no shard artifacts")
    for name in shards:
        shard = os.path.join(run_dir, name)
        ids, problems = checker.read_collected(os.path.join(shard, checker.COLLECTED))
        if problems:
            raise ValueError("; ".join(problems))
        by_key = {checker.mangle(nodeid): nodeid for nodeid in ids}
        for case in ET.parse(os.path.join(shard, checker.JUNIT)).getroot().iter("testcase"):
            key = (case.get("classname", ""), case.get("name", ""))
            if key in by_key:
                times[by_key[key]] = float(case.get("time", "0"))
    return times


def build(run_dirs: list) -> dict:
    """{function: seconds per case} over the runs."""
    checker = _checker()
    cases = collections.defaultdict(list)
    for run_dir in run_dirs:
        for nodeid, seconds in read_run(run_dir, checker).items():
            cases[nodeid].append(seconds)
    functions = collections.defaultdict(list)
    for nodeid, seen in cases.items():
        functions[function_of(nodeid)].append(statistics.median(seen))
    return {name: round(statistics.mean(v), 3) for name, v in sorted(functions.items())}


def expand(collected: str, durations: str) -> dict:
    """{node id: seconds} for the collected tests whose function has a time."""
    ids, problems = _checker().read_collected(collected)
    if problems:
        raise ValueError("; ".join(problems))
    with open(durations, encoding="utf-8") as fh:
        times = json.load(fh)
    return {i: times[function_of(i)] for i in ids if function_of(i) in times}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("run_dirs", nargs="*", help="one directory of artifacts per run")
    ap.add_argument("--expand", metavar="COLLECTED", help="write per-node-id times for these tests")
    ap.add_argument("--durations", default=DURATIONS, help="the committed file --expand reads")
    ap.add_argument("--output", help="default: the committed file (required with --expand)")
    args = ap.parse_args(argv)
    if bool(args.expand) == bool(args.run_dirs):
        ap.error("give run directories or --expand, not both")
    if args.expand and not args.output:
        ap.error("--expand needs --output")
    try:
        times = expand(args.expand, args.durations) if args.expand else build(args.run_dirs)
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"build-windows-durations: {exc}", file=sys.stderr)
        return 1
    if not times:
        print("build-windows-durations: no test times found", file=sys.stderr)
        return 1
    output = args.output or DURATIONS
    text = json.dumps(times, indent=0, separators=(",", ":")) + "\n"
    with open(output, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"{output}: {len(times)} times")
    return 0


if __name__ == "__main__":
    sys.exit(main())
