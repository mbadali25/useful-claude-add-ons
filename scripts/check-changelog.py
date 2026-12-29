#!/usr/bin/env python3
"""Every version a branch sets owes a CHANGELOG.md line naming that exact version.

    python3 scripts/check-changelog.py [--root <repo>] [--base <ref>]

THE RULE (owner, 2026-11-09; CLAUDE.md "Scope discipline"). A branch that sets
a marketplace entry's `version` - a bump, a re-bump after main moved, a new
entry - leaves CHANGELOG.md naming `<name> <version>` in one of two forms:

  * an entry heading (`###` or `####`) that contains `<name> <version>`, as
    every entry does today: `### Fixed - crew 1.3.16: <title>`;
  * a re-number line, for a version that carries no change of its own, written
    in the block directly under `## [Unreleased]` and before its first `###`
    (the generator in `scripts/sync-updates.py` reads only `###` entries):

        - crew 1.3.14: re-bump only - <why: what it follows, or what carries the change>

    It counts anywhere in `## [Unreleased]` (CLDDEV-399): git puts another
    lane's `###` entry above it when the two merge, and each PR alone is green.
    In any other `## [` section it counts only before the first `###`.

A re-number line without a reason after `re-bump only` does not count.

WHICH VERSIONS. Only the ones the branch itself introduces, so history is
never asked to backfill. The versions are read from `.claude-plugin/marketplace.json`
(the file every plugin and skill registers in; `check-marketplace.py` already
holds each `plugin.json` equal to it) at every commit in `<base>..HEAD` that
changed that file, merges included (`git log -m`: a merge of main resolved to a
new number sets a version too), plus HEAD. A version equal to the one at the
merge base is not new. A version the branch set and then replaced is still
owed: it reached main's history through the merge, and the missing 1.3.2-1.3.5
were exactly that.

ORDER. For each version the branch introduces and still ships at HEAD, its
first heading must precede every lower version of that plugin. The convention
`<Kind> - <name> <version>: <title>` lets us use the first version for that
name in each earlier heading and ignore later references in its title.
Re-number lines alone have no heading to order.

FRAGMENTS (CLDDEV-161). A lane that sets no version leaves its note in
`changelog.d/<TICKET>.md` instead of CHANGELOG.md, so two lanes never edit the
same lines. A fragment is one or more parts, each a heading naming a marketplace
entry WITHOUT a version, then its body:

    #### Fixed - crew: <title>

    - **Summary.** <one sentence for a user>

`python3 scripts/sync-updates.py --assemble`, run in the landing commit that sets
the version, turns them into one `###` entry per plugin and deletes them. The
rule above does not change: a fragment never stands in for the entry a version
owes. Two things fail here, both on the files in the work tree:

  * a fragment assembly could not use (wrong file name, unknown plugin, a
    version in the heading, a `#`-`###` heading, an unclosed code fence);
  * a fragment left behind for a plugin whose version this branch set: that
    version would ship without the note.

WHAT THIS DOES NOT CHECK. That the entry describes the change truthfully; that
the version was bumped at all (`check-marketplace.py`'s drift check owns that);
uncommitted edits (commit first, as CLAUDE.md says for the gate); a plugin
whose entry was removed; the order of entries the branch did not set (history
has inversions; it is never reordered).

<base> is `--base`, else `origin/$GITHUB_BASE_REF` (a pull_request run), else
`origin/main`.

Exit 0: no problems. Exit 1: one line per missing or misplaced entry.
Exit 77: the check could not tell (the base is not a ref, git
failed, no CHANGELOG.md, an unparseable marketplace.json). 77 is never a pass.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Collection, Iterator
from typing import NamedTuple

MARKETPLACE = ".claude-plugin/marketplace.json"
CHANGELOG = "CHANGELOG.md"
FRAGMENT_DIR = "changelog.d"
FRAGMENT_NAME = re.compile(r"([A-Z][A-Z0-9]*)-(\d+)\.md")
PART_HEADING = re.compile(
    r"#### (Added|Changed|Fixed|Removed|Deprecated|Security)\s+[\u2014\u2013-]\s+"
    r"`?([A-Za-z0-9][\w.-]*)`?:\s+(\S.*)")
EXIT_UNKNOWN = 77


class Unknown(Exception):
    """The check could not tell; never a pass."""


class Part(NamedTuple):
    """One `####` part of a changelog fragment."""
    ticket: str
    kind: str
    name: str
    title: str
    body: str


def _git(root: str, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", stdin=subprocess.DEVNULL, check=False)
    if done.returncode != 0:
        raise Unknown(f"git {' '.join(args)} -> {done.returncode}: {done.stderr.strip()}")
    return done.stdout


def versions_at(root: str, rev: str) -> dict[str, str]:
    """{entry name: version} in marketplace.json at `rev`; {} when it is absent there."""
    probe = subprocess.run(["git", "cat-file", "-e", f"{rev}:{MARKETPLACE}"], cwd=root,
                           capture_output=True, stdin=subprocess.DEVNULL, check=False)
    if probe.returncode != 0:
        return {}
    return parse_versions(_git(root, "show", f"{rev}:{MARKETPLACE}"), f"at {rev[:12]}")


def parse_versions(text: str, where: str) -> dict[str, str]:
    """{entry name: version} from marketplace.json's `text`."""
    try:
        data = json.loads(text)
        return {p["name"]: str(p["version"]) for p in data["plugins"] if "version" in p}
    except (ValueError, KeyError, TypeError) as exc:
        raise Unknown(f"{MARKETPLACE} {where} does not parse: {exc}") from exc


def resolve_base(root: str, explicit: str | None) -> str:
    if explicit:
        base = explicit
    elif os.environ.get("GITHUB_BASE_REF"):
        base = f"origin/{os.environ['GITHUB_BASE_REF']}"
    else:
        base = "origin/main"
    probe = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{base}^{{commit}}"], cwd=root,
                           capture_output=True, stdin=subprocess.DEVNULL, check=False)
    if probe.returncode != 0:
        raise Unknown(f"{base} is not a ref here, so the check did not run")
    return base


def introduced(root: str, base: str) -> dict[tuple[str, str], str]:
    """{(name, version): short sha that set it} for the versions this branch sets."""
    merge_base = _git(root, "merge-base", base, "HEAD").strip()
    old = versions_at(root, merge_base) if merge_base else {}
    found: dict[tuple[str, str], str] = {}
    # -m: a merge commit is listed when its tree differs from ANY parent.
    log = _git(root, "log", "-m", "--format=%H", f"{base}..HEAD", "--", MARKETPLACE)
    revs = list(dict.fromkeys([*log.split(), _git(root, "rev-parse", "HEAD").strip()]))
    for rev in revs:
        for name, version in versions_at(root, rev).items():
            if old.get(name) != version:
                found.setdefault((name, version), rev[:7])
    return found


def _token(version: str) -> str:
    return rf"(?<![\d.]){re.escape(version)}(?![\d]|\.\d)"


def _heading(name: str, token: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w.-])`?{re.escape(name)}`?[\s:]*v?{token}")


def _lines(text: str) -> Iterator[tuple[int, str, bool]]:
    """Yield line number, text and entry-heading flag outside fenced code."""
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            yield number, line, bool(re.match(r"#{3,4}\s", line))


def covered(text: str, name: str, version: str) -> bool:
    """True when CHANGELOG `text` has an entry heading or a re-number line for the pair."""
    heading = _heading(name, _token(version))
    ledger = re.compile(
        rf"^[-*]\s+[*`]*{re.escape(name)}[*`]*\s+{_token(version)}[*`]*:\s+re-bump only"
        r"\s*[-–—:,;]\s*\S", re.IGNORECASE)
    top_block = False  # between a `## [` heading and the first `###` under it
    unreleased = False  # anywhere in `## [Unreleased]`: a merge moves entries above a line
    for _, line, is_heading in _lines(text):
        if line.startswith("## "):
            top_block = line.startswith("## [")
            unreleased = line.startswith("## [Unreleased]")
        elif line.startswith("### "):
            top_block = False
        if is_heading and heading.search(line):
            return True
        if (unreleased or top_block) and ledger.match(line):
            return True
    return False


def order_problems(text: str, head_versions: dict[str, str]) -> list[str]:
    """Report the nearest lower version above each new HEAD entry."""
    problems = []
    for name, version in sorted(head_versions.items()):
        if not re.fullmatch(r"\d+\.\d+\.\d+", version):
            continue
        current = tuple(map(int, version.split(".")))
        heading = _heading(name, _token(version))
        entry = _heading(name, r"(?<![\d.])(\d+\.\d+\.\d+)(?![\w]|\.\d)")
        nearest = None
        for number, line, is_heading in _lines(text):
            if not is_heading:
                continue
            if heading.search(line):
                if nearest:
                    older, above = nearest
                    problems.append(
                        f"ORDER: {name} {version} (line {number}) sits below {name} {older} "
                        f"(line {above}); move its entry above every older {name} entry")
                break
            match = entry.search(line)
            if match and tuple(map(int, match[1].split("."))) < current:
                nearest = match[1], number
    return problems


def _parse_fragment(ticket: str, text: str, names: Collection[str]) -> tuple[list[Part], list[str]]:
    """(parts, what is wrong) for one fragment's text."""
    parts: list[Part] = []
    problems: list[str] = []
    heading: tuple[str, str, str] | None = None
    body: list[str] = []
    fenced = False

    def close() -> None:
        if heading:
            parts.append(Part(ticket, *heading, "\n".join(body).strip()))

    # Not splitlines(): the body is joined again, so only a newline may split it.
    for number, line in enumerate(text.split("\n"), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and re.match(r"#{1,4}(\s|$)", line):
            match = PART_HEADING.fullmatch(line.rstrip())
            if not match:
                problems.append(f"line {number}: `{line.strip()}` is not a part heading "
                                "`#### <Kind> - <name>: <title>` (no version: the landing sets it)")
                continue
            if match[2] not in names:
                problems.append(f"line {number}: {match[2]} is not an entry in {MARKETPLACE}")
            close()
            heading, body = (match[1], match[2], match[3]), []
            continue
        if heading:
            body.append(line)
        elif line.strip() and not problems:
            problems.append(f"line {number}: text before the first `####` part heading")
    close()
    if fenced:
        problems.append("a code fence is never closed")
    if not parts and not problems:
        problems.append("it has no `####` part")
    return parts, problems


def fragments(root: str, names: Collection[str]) -> tuple[list[Part], list[str], list[str]]:
    """(parts in ticket order, fragment paths, problems) for changelog.d/ on disk.

    Every file there is read or reported, so a note is never dropped in silence.
    """
    folder = os.path.join(root, FRAGMENT_DIR)
    if not os.path.lexists(folder):
        return [], [], []
    parts: list[Part] = []
    paths: list[str] = []
    problems: list[str] = []
    found = []
    try:
        for entry in sorted(os.listdir(folder)):
            match = FRAGMENT_NAME.fullmatch(entry)
            if match and os.path.isfile(os.path.join(folder, entry)):
                found.append((match[1], int(match[2]), entry))
            else:
                problems.append(f"{FRAGMENT_DIR}/{entry}: a fragment is a file named <TICKET>.md, "
                                "such as CLDDEV-161.md")
        for _, _, entry in sorted(found):
            with open(os.path.join(folder, entry), encoding="utf-8-sig") as fh:
                got, wrong = _parse_fragment(entry[:-len(".md")], fh.read(), names)
            parts.extend(got)
            paths.append(f"{FRAGMENT_DIR}/{entry}")
            problems.extend(f"{FRAGMENT_DIR}/{entry}: {line}" for line in wrong)
    except (OSError, UnicodeDecodeError) as exc:
        raise Unknown(f"{FRAGMENT_DIR}/ could not be read: {exc}") from exc
    return parts, paths, problems


def check(root: str, base: str) -> list[str]:
    path = os.path.join(root, CHANGELOG)
    if not os.path.isfile(path):
        raise Unknown(f"no {CHANGELOG} in {root}")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    problems = []
    found = introduced(root, base)
    for (name, version), sha in sorted(found.items()):
        if not covered(text, name, version):
            problems.append(
                f"MISSING: {name} {version} (set in {sha}) has no {CHANGELOG} entry. Add a `###` "
                f"heading naming `{name} {version}`, or, when it only re-numbers, under "
                f"`## [Unreleased]` before its first `###`: "
                f"`- {name} {version}: re-bump only - <why>`")
    head = versions_at(root, "HEAD")
    problems.extend(order_problems(text, {name: version for name, version in head.items()
                                          if (name, version) in found}))
    parts, _, wrong = fragments(root, head)
    problems.extend(f"FRAGMENT: {line}" for line in wrong)
    for name in sorted({part.name for part in parts}):
        if (name, head.get(name)) in found:
            tickets = ", ".join(dict.fromkeys(p.ticket for p in parts if p.name == name))
            problems.append(
                f"UNASSEMBLED: this branch sets {name} {head[name]} but {FRAGMENT_DIR}/ still holds "
                f"{name} parts ({tickets}). Run `python3 scripts/sync-updates.py --assemble` in the "
                f"commit that sets the version")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument("--base", default=None)
    args = parser.parse_args(argv)
    try:
        base = resolve_base(args.root, args.base)
        problems = check(args.root, base)
    except Unknown as exc:
        print(f"check-changelog: could not tell: {exc}", file=sys.stderr)
        return EXIT_UNKNOWN
    for line in problems:
        print(f"check-changelog: {line}", file=sys.stderr)
    if problems:
        return 1
    print(f"check-changelog: every version set since {base} has a {CHANGELOG} entry")
    return 0


if __name__ == "__main__":
    sys.exit(main())
