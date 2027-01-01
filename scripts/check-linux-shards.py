#!/usr/bin/env python3
"""The fan-in for the sharded Linux test jobs: pass only when nothing was lost.

    python3 scripts/check-linux-shards.py --python 3.12 --event <event_name> \
        --artifacts <dir> --select-result <result> --combined <true|false> --crew <true|false> \
        --splits <n> --wallclock-splits <n> --job combined=<result> --job wallclock=<result>

`.github/workflows/pytest-crew.yml` runs the combined set and crew's wallclock
set as parallel shards (pytest-split). Branch protection requires the checks
`test (3.11)`, `test (3.12)` and `test (3.13)`; the job behind each runs this
script for its Python version, so it fails closed: anything it cannot read,
find or match is a failure.

It passes when the select job and both shard jobs succeeded and, for each set
that scripts/ci-select.py selected, the shards
`crew-linux-<python>-<set>-<k>/` (k = 1..splits) together ran exactly the
tests they each collected, every test exactly once. That partition check is
scripts/check-windows-shards.py's `check_partition`, not a second copy.

A set may be unselected only on a pull_request, and must then have left no
artifact.

`--minimal` is for pr-tests.yml, which has no wallclock job: the combined set is
checked the same way, and a wallclock result or artifact is a failure.

Exit 0: pass. Exit 1: a failure, one `::error::` line per problem. Exit 2: usage.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Both shard jobs always run and gate their steps, so neither may be skipped.
REQUIRED_JOBS = ("combined", "wallclock")


def _load_partition():
    path = os.path.join(HERE, "check-windows-shards.py")
    spec = importlib.util.spec_from_file_location("check_windows_shards", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SHARDS = _load_partition()


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--python", required=True, help="the Python version whose shards to check")
    ap.add_argument("--event", required=True, help="github.event_name")
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--select-result", required=True)
    ap.add_argument("--combined", required=True, help="ci-select's `combined` output")
    ap.add_argument("--crew", help="ci-select's `crew` output")
    ap.add_argument("--splits", type=int, required=True, help="combined-set shard count")
    ap.add_argument("--wallclock-splits", type=int)
    ap.add_argument("--minimal", action="store_true", help="there is no wallclock job (pr-tests.yml)")
    ap.add_argument("--job", type=SHARDS._job, action="append", required=True,  # pylint: disable=protected-access
                    help="NAME=RESULT for each shard job; repeat")
    args = ap.parse_args(argv)
    if args.minimal and (args.crew is not None or args.wallclock_splits is not None):
        ap.error("--minimal takes no --crew or --wallclock-splits")
    if not args.minimal and (args.crew is None or args.wallclock_splits is None):
        ap.error("--crew and --wallclock-splits are required without --minimal")
    if args.splits < 1 or (not args.minimal and args.wallclock_splits < 1):
        ap.error("shard counts must be >= 1")
    return args


def check_set(args, name: str, selected: str, splits: int) -> list:
    """Problems for one split set, given ci-select's answer for it."""
    prefix = f"crew-linux-{args.python}-"
    if selected == "true":
        return SHARDS.check_partition(args.artifacts, splits, name, set_prefix=prefix,
                                      label=f"{name} shard")
    if selected != "false":
        return [f"the {name} set's selection is {selected!r}, not true or false"]
    if args.event != "pull_request":
        return [f"the {name} set was not selected on a {args.event!r} event; only a "
                "pull_request may skip it"]
    present = os.listdir(args.artifacts) if os.path.isdir(args.artifacts) else []
    left = sorted(d for d in present if d.startswith(prefix + name))
    if left:
        return [f"the {name} set was not selected, but left artifacts: {', '.join(left)}"]
    print(f"::notice::{name} set SKIPPED, not passed: scripts/ci-select.py did not select it")
    return []


def main(argv=None) -> int:
    args = parse_args(argv)
    problems = []
    named = [name for name, _ in args.job]
    for name in REQUIRED_JOBS:
        want = 0 if args.minimal and name == "wallclock" else 1
        if named.count(name) != want:
            problems.append(f"{named.count(name)} results given for job {name}, expected {want}")
    if args.select_result != "success":
        problems.append(f"the select job's result is {args.select_result!r}, so which suites "
                        "had to run is unknown")
    problems += [f"job {name}: result {result!r}" for name, result in args.job
                 if result != "success"]
    problems += check_set(args, "combined", args.combined, args.splits)
    if args.minimal:
        present = os.listdir(args.artifacts) if os.path.isdir(args.artifacts) else []
        problems += [f"unexpected artifact {name}: this workflow has no wallclock job"
                     for name in sorted(present) if "-wallclock" in name]
        print("::notice::wallclock set NOT RUN here; pytest-crew.yml runs it nightly")
    else:
        problems += check_set(args, "wallclock", args.crew, args.wallclock_splits)
    for problem in problems:
        print(f"::error::{SHARDS.escape_annotation(problem)}")
    print(f"test ({args.python}): " + (f"FAIL, {len(problems)} problem(s)" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
