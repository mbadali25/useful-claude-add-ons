#!/usr/bin/env python3
"""Fail when a Windows test that used to run is now skipped (CLDDEV-331).

    python3 scripts/check-test-skips.py check  --artifacts <dir>
    python3 scripts/check-test-skips.py record --artifacts <dir> --run <id> --sha <commit>

`scripts/check-windows-shards.py` proves that every collected Windows test is in
exactly one shard's JUnit. A skipped test is in the JUnit too, so to that check a
skip looks like a run. This one reads the outcome.

`check` compares the `crew-windows-*` artifacts of one CI run with
`scripts/baselines/windows-skips.json`, the tests that did not run on Windows when
the baseline was recorded. A skipped or xfailed test that is not on that list fails,
by name and with its reason, whether it is an old test newly skipped or a new test
that never ran. If the skip is right, add it to the list in the same change, where a
reviewer sees it. A listed test that runs now, or is gone, is a notice: take it off
the list, or a later skip of it would pass.

It fails closed: a set with no artifact, an unreadable JUnit, a set with no tests or
an unreadable baseline is a failure. It does not check that every shard is there;
check-windows-shards.py does. Both layouts of a set are read, `crew-windows-<set>/`
and `crew-windows-<set>-<k>/`.

`record` rewrites that list, `scripts/baselines/linux-skips.json` (the same for the Linux
`combined` set; no CI job checks it, scripts/preflight.py reads it) and
`scripts/baselines/tests.json`: for each platform
and set, how many tests there are, how they ended and how long they took, per file,
with a digest of the test names. Record from a green run of main only.

Exit 0: pass. Exit 1: a failure, one `::error::` line per problem. Exit 2: usage.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

BASELINES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "baselines")
SKIPS = os.path.join(BASELINES, "windows-skips.json")
LINUX_SKIPS = os.path.join(BASELINES, "linux-skips.json")
TESTS = os.path.join(BASELINES, "tests.json")
WINDOWS_SETS = ("default", "slow", "wallclock")
_DIR_RE = re.compile(r"^crew-(windows|linux-\d+\.\d+)-([a-z]+)(?:-(\d+))?$")
SHOWN = 50


class Unreadable(Exception):
    """An input that cannot be read or does not say what it must."""


def escape_annotation(text: str) -> str:
    """GitHub's workflow-command data encoding, so a test name or a skip reason
    holding a line break cannot start a command line of its own."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def outcome(case) -> tuple:
    """(outcome, reason) of one JUnit testcase. pytest writes an xfail as a
    `skipped` element whose type is pytest.xfail."""
    for tag in ("error", "failure"):
        if case.find(tag) is not None:
            return tag, ""
    skipped = case.find("skipped")
    if skipped is None:
        return "passed", ""
    kind = "xfailed" if skipped.get("type") == "pytest.xfail" else "skipped"
    return kind, skipped.get("message") or ""


def read_junit(path: str) -> dict:
    """{test: (outcome, reason, seconds, file)} of one JUnit file. A test is
    `classname::name`, as JUnit names it."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise Unreadable(f"{path}: cannot read: {exc}") from exc
    tests = {}
    for case in root.iter("testcase"):
        classname = case.get("classname", "")
        test = f"{classname}::{case.get('name', '')}"
        if test in tests:
            raise Unreadable(f"{path}: {test} is recorded twice")
        tests[test] = (*outcome(case), float(case.get("time") or 0), classname)
    return tests


def read_sets(artifacts: str) -> dict:
    """{(platform, set): {test: (outcome, reason, seconds, file)}} for every
    crew artifact directory."""
    if not os.path.isdir(artifacts):
        raise Unreadable(f"no artifact directory {artifacts}")
    found = {}
    for name in sorted(os.listdir(artifacts)):
        match = _DIR_RE.match(name)
        if not match:
            continue
        path = os.path.join(artifacts, name, "junit.xml")
        tests = found.setdefault(match.group(1, 2), {})
        for test, result in read_junit(path).items():
            if test in tests:
                raise Unreadable(f"{path}: {test} is recorded twice in the {match.group(2)} set")
            tests[test] = result
    return found


def not_run(tests: dict) -> dict:
    return {test: reason for test, (kind, reason, _, _) in tests.items()
            if kind in ("skipped", "xfailed")}


def read_baseline(path: str, sets: tuple = WINDOWS_SETS) -> dict:
    """{set: set of tests that did not run}."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        listed = {}
        for name in sets:
            names = [test for group in data["sets"][name] for test in group["tests"]]
            if not all(isinstance(test, str) for test in names):
                raise TypeError(f"{name}: a test name is not a string")
            listed[name] = set(names)
        return listed
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Unreadable(f"{path}: cannot read the baseline: {exc!r}") from exc


def check_skips(artifacts: str, baseline: str = SKIPS) -> tuple:
    """(problems, notices) for one run's Windows artifacts."""
    try:
        listed = read_baseline(baseline)
        sets = read_sets(artifacts)
    except Unreadable as exc:
        return [str(exc)], []
    problems, notices = [], []
    for name in WINDOWS_SETS:
        tests = sets.get(("windows", name))
        if not tests:
            problems.append(f"the Windows {name} set has no test results in {artifacts}")
            continue
        skipped = not_run(tests)
        new = sorted(skipped.keys() - listed[name])
        problems += [f"{test} is newly not run on Windows ({name} set, {tests[test][0]}): "
                     f"{skipped[test] or 'no reason given'}. Make it run, or if the skip is right "
                     "add it to scripts/baselines/windows-skips.json" for test in new[:SHOWN]]
        if len(new) > SHOWN:
            problems.append(f"... and {len(new) - SHOWN} more in the {name} set")
        stale = sorted(listed[name] - skipped.keys())
        if stale:
            notices.append(f"{len(stale)} test(s) on the {name} list now run or are gone; "
                           f"take them off {os.path.basename(baseline)}: {', '.join(stale[:5])}")
        print(f"{name} set: {len(tests)} tests, {len(skipped)} not run, {len(new)} of them new")
    return problems, notices


def check_core_skips(artifacts: str, baseline: str = SKIPS) -> tuple:
    """The same for pr-tests.yml's one Windows set, `core`: files of the default
    set, so that set's list applies. A listed test that runs now is not reported;
    the nightly full run does that."""
    try:
        listed = read_baseline(baseline)["default"]
        tests = read_sets(artifacts).get(("windows", "core"))
    except Unreadable as exc:
        return [str(exc)], []
    if not tests:
        return [f"the Windows core set has no test results in {artifacts}"], []
    skipped = not_run(tests)
    new = sorted(skipped.keys() - listed)
    print(f"core set: {len(tests)} tests, {len(skipped)} not run, {len(new)} of them new")
    return [f"{test} is newly not run on Windows (core set, {tests[test][0]}): "
            f"{skipped[test] or 'no reason given'}. Make it run, or if the skip is right "
            "add it to scripts/baselines/windows-skips.json" for test in new], []


def grouped_skips(tests: dict) -> list:
    groups = collections.defaultdict(list)
    for test, reason in not_run(tests).items():
        # A reason can quote a temp directory or a number that differs per run. It
        # is for the reader; `check` compares names only.
        groups[" ".join(reason.split())[:200]].append(test)
    return [{"reason": reason, "tests": sorted(names)} for reason, names in sorted(groups.items())]


def linux_skips(sets: dict) -> list:
    """The Linux combined set's skips, on any Python version."""
    merged = {}
    for (platform, name), tests in sorted(sets.items()):
        if platform.startswith("linux-") and name == "combined":
            merged.update({test: tests[test] for test in not_run(tests)})
    return grouped_skips(merged)


def totals(tests: dict) -> dict:
    kinds = collections.Counter(kind for kind, *_ in tests.values())
    return {"tests": len(tests), **{kind: kinds[kind] for kind in sorted(kinds)},
            "seconds": round(sum(seconds for _, _, seconds, _ in tests.values()), 1)}


def summary(tests: dict) -> dict:
    files = collections.defaultdict(dict)
    for test, result in tests.items():
        # A class in a file is part of the classname; the file is up to `test_*`.
        parts = result[3].split(".")
        end = next((i for i, part in enumerate(parts) if part.startswith("test_")), len(parts) - 1)
        files[".".join(parts[:end + 1])][test] = result
    digest = hashlib.sha256("\n".join(sorted(tests)).encode("utf-8")).hexdigest()
    return {**totals(tests), "names_sha256": digest,
            "files": {name: totals(files[name]) for name in sorted(files)}}


def dump(path: str, data: dict, compact: bool = False) -> None:
    text = json.dumps(data, indent=1, ensure_ascii=True)
    if compact:  # one file per line instead of one number per line
        text = re.sub(r"\{\s+(\"tests\": \d+,[^{}]*?)\s+\}",
                      lambda m: "{" + " ".join(m.group(1).split()) + "}", text)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")


def record_linux(sets: dict, source: dict, folder: str) -> None:
    dump(os.path.join(folder, os.path.basename(LINUX_SKIPS)), {
        "_about": "Tests of the combined run that do not run on Linux in CI. Read by scripts/preflight.py.",
        "recorded_from": source, "sets": {"combined": linux_skips(sets)}})


def record(artifacts: str, run: str, sha: str, folder: str) -> int:
    sets = read_sets(artifacts)
    missing = [name for name in WINDOWS_SETS if not sets.get(("windows", name))]
    bad = [f"{platform} {name}: {test}" for (platform, name), tests in sorted(sets.items())
           for test, (kind, *_) in tests.items() if kind in ("error", "failure")]
    if missing or bad:
        raise Unreadable(f"not a complete green run: missing sets {missing}, failed tests {bad[:5]}")
    source = {"run": run, "commit": sha}
    dump(os.path.join(folder, os.path.basename(SKIPS)), {
        "_about": "Tests that do not run on Windows. Checked by scripts/check-test-skips.py.",
        "recorded_from": source,
        "sets": {name: grouped_skips(sets["windows", name]) for name in WINDOWS_SETS}})
    if any(platform.startswith("linux-") and name == "combined" for platform, name in sets):
        record_linux(sets, source, folder)
    dump(os.path.join(folder, os.path.basename(TESTS)), {
        "_about": "What each crew test job ran, how it ended and how long it took. A record to "
                  "compare with, not a gate. Written by scripts/check-test-skips.py record.",
        "recorded_from": source,
        "sets": {f"{platform} {name}": summary(tests)
                 for (platform, name), tests in sorted(sets.items())}}, compact=True)
    print(f"recorded {sum(map(len, sets.values()))} results from run {run}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="compare one run's Windows skips with the baseline")
    check.add_argument("--artifacts", required=True)
    check.add_argument("--baseline", default=SKIPS)
    rec = commands.add_parser("record", help="write the baseline from a green run of main")
    rec.add_argument("--artifacts", required=True)
    rec.add_argument("--run", required=True, help="GitHub Actions run id")
    rec.add_argument("--sha", required=True)
    rec.add_argument("--folder", default=BASELINES)
    args = parser.parse_args(argv)
    if args.command == "record":
        try:
            return record(args.artifacts, args.run, args.sha, args.folder)
        except Unreadable as exc:
            print(f"::error::{escape_annotation(str(exc))}")
            return 1
    problems, notices = check_skips(args.artifacts, args.baseline)
    for notice in notices:
        print(f"::notice::{escape_annotation(notice)}")
    for problem in problems:
        print(f"::error::{escape_annotation(problem)}")
    print(f"Windows skips: FAIL, {len(problems)} problem(s)" if problems else "Windows skips: PASS")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
