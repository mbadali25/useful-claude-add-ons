#!/usr/bin/env python3
"""Make a pull request branch ready to land, in one run (REPO-03).

    python3 scripts/land-prep.py [--repo DIR] [--apply] [--set NAME=X.Y.Z]
        [--changelog "Fixed - NAME: <title>"] [--trailer "Key: value"] [--no-fetch] [--gh CMD]

Build branches carry no version. The lander runs this once, on the branch, after
the review: it

  1. merges origin/main with a merge commit (never a rebase);
  2. sets the next version of every plugin or skill whose files differ from
     main, in marketplace.json, plugin.json and plugin/PLUGINS.md;
  3. writes the changelog: assembles the changelog.d/ fragments, moves an entry
     the branch already had to its new number at the top, and leaves a
     `re-bump only` line for a number the branch set and lost;
  4. regenerates .claude/rules and everything scripts/sync-updates.py owns;
  5. commits, then runs sync-updates.py --check, crew_instructions.py rules
     --check, check-changelog.py and check-marketplace.py on the result.

THE DEFAULT IS A DRY RUN. All of the work happens in a temporary clone, so a dry
run, a conflict and a failed check leave the branch, the index and the files
alone. --apply fast-forwards the branch to the finished commits, and refuses if
the checkout has left the branch or the branch has moved since the run began. Both
fetch origin first (--no-fetch skips it), and both refuse a branch that lacks
commits origin/<branch> has. It never pushes and never touches a pull request;
the new head still needs its review and its green CI.

THE NUMBER is one patch above main's, and the next one up while an open pull
request (`gh pr list`) or another local worktree holds it. When that cannot be
read it stops: could not tell. --set NAME=X.Y.Z chooses the number instead, and
is how a minor or major bump is made.

CONFLICTS. Only text a tool or this script owns is resolved: the version numbers,
the changelog entries each side added, the README and AGENTS.md generated blocks,
and wholly generated files (main's copy, then regenerated). Those parts are set
equal and git merges the rest again; if anything else conflicts, it stops and
names the files. Merge origin/main by hand then, and run this again.

LIMITS. graphify-out/GRAPH_REPORT.md is taken from main in a conflict, not
rebuilt. Built guides (docs/guides/) are not rebuilt: a conflict there stops. The
checks are the four above, not the whole gate. In the temporary clone only the
commit hooks run (pre-commit, pre-merge-commit, prepare-commit-msg, commit-msg);
post-commit, post-checkout and every other hook do not. A file a commit hook
leaves in that tree is not committed unless the hook stages it itself.

Exit: 0 ready (or nothing to do); 1 stopped: a conflict, a missing changelog note
or a failed check; 2 usage, or a branch it refuses; 3 could not tell.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from types import ModuleType
from typing import NoReturn

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = "origin/main"
MARKETPLACE = ".claude-plugin/marketplace.json"
CHANGELOG = "CHANGELOG.md"
PLUGINS_DOC = "plugin/PLUGINS.md"
RULES = ("plugin/crew/hooks/scripts/crew_instructions.py", "rules", "--root", ".")
SYNC = ("scripts/sync-updates.py",)
STOPPED, USAGE, UNKNOWN = 1, 2, 3

SEMVER = re.compile(r"\d+\.\d+\.\d+")
VERSION_LINE = re.compile(r'^(\s*"version":\s*")([^"]*)(")', re.M)
VERSION_CLAIM = re.compile(r"([0-9][0-9.]*)(<!--\s*claim:\s*plugin-version:([\w.-]+)\s*-->)")
GENERATED = re.compile(r"REVIEW\.md|\.cursor/BUGBOT\.md|docs/review-rules/[^/]+\.md|"
                       r"plugin/crew/tests/data/optin_inventory\.json|graphify-out/GRAPH_REPORT\.md")
RULES_FILE = re.compile(r"\.claude/rules/[^/]+\.md")
RULES_MARK = "crew:generated"
BLOCKS = {
    "README.md": re.compile(r"(?<=<!-- BEGIN CHANGELOG\.md -->).*?(?=<!-- END CHANGELOG\.md -->)", re.S),
    "AGENTS.md": re.compile(r"<!-- crew-standards-export start.*?<!-- crew-standards-export end -->", re.S),
}
COMMIT_HOOKS = ("pre-commit", "pre-merge-commit", "prepare-commit-msg", "commit-msg")
KEPT_CONFIG = ("user.name", "user.email", "user.signingkey", "commit.gpgsign", "gpg.format", "gpg.program")


def stop(message: str, code: int = STOPPED) -> NoReturn:
    print(f"land-prep: {message}", file=sys.stderr)
    raise SystemExit(code)


def load(name: str) -> ModuleType:
    """A sibling script as a module: each keeps its own format and rules."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHANGES = load("check-changelog")
SYNC_UPDATES = load("sync-updates")
FREE_VERSION = load("next-free-version")


def attempt(root: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, encoding="utf-8",
                          errors="surrogateescape", stdin=subprocess.DEVNULL, check=False)


def git(root: str, *args: str) -> str:
    done = attempt(root, *args)
    if done.returncode != 0:
        stop(f"git {' '.join(args)} failed ({done.returncode}): {(done.stderr or done.stdout).strip()}", UNKNOWN)
    return done.stdout


def is_ancestor(root: str, older: str, newer: str) -> bool:
    return attempt(root, "merge-base", "--is-ancestor", older, newer).returncode == 0


def read(root: str, rel: str) -> str:
    with open(os.path.join(root, rel), encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read()


def write(root: str, rel: str, text: str) -> None:
    data = text.encode("utf-8", "surrogateescape")
    with open(os.path.join(root, rel), "wb") as fh:
        fh.write(data)


def triple(version: str, where: str) -> tuple[int, ...]:
    if not SEMVER.fullmatch(version):
        stop(f"{where} is {version!r}, not MAJOR.MINOR.PATCH; set the version by hand", UNKNOWN)
    return tuple(int(part) for part in version.split("."))


def dotted(number: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in number)


# --- the version files ----------------------------------------------------------------------

def sources(text: str) -> dict[str, str]:
    """{entry name: its folder} from marketplace.json's text."""
    return {p["name"]: p["source"].removeprefix("./").rstrip("/")
            for p in json.loads(text)["plugins"] if isinstance(p.get("source"), str)}


def with_versions(rel: str, text: str, versions: dict[str, str]) -> str:
    """`text` of one version file with each entry named in `versions` at that number."""
    if rel == PLUGINS_DOC:
        return VERSION_CLAIM.sub(lambda m: versions.get(m[3], m[1]) + m[2], text)
    data = json.loads(text)
    entries = data["plugins"] if rel == MARKETPLACE else [data]
    want = [dict(e, version=versions.get(e["name"], e["version"])) if "version" in e else e for e in entries]
    found = iter([e["version"] for e in want if "version" in e])
    # The entries' version lines come in the entries' order; the parse below proves it.
    out = VERSION_LINE.sub(lambda m: m[1] + next(found, m[2]) + m[3], text)
    again = json.loads(out)
    if (again["plugins"] if rel == MARKETPLACE else [again]) != want:
        stop(f"cannot place the versions in {rel}: its layout is not the one this script knows", UNKNOWN)
    return out


# --- the changelog --------------------------------------------------------------------------

def unreleased(text: str) -> tuple[list[str], list[tuple[int, int]], list[int]]:
    """(lines, [start, end) of each ### entry, line-block line numbers) under [Unreleased]."""
    lines = text.split("\n")
    starts: list[int] = []
    notes: list[int] = []
    fenced = inside = False
    end = len(lines)
    for index, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif fenced:
            continue
        elif line.startswith("## "):
            if inside:
                end = index
                break
            inside = line.lower().startswith("## [unreleased]")
        elif inside and line.startswith("### "):
            starts.append(index)
        elif inside and not starts and line.startswith("- "):
            notes.append(index)
    return lines, list(zip(starts, [*starts[1:], end])), notes


def take_own(text: str, base: str) -> tuple[str, list[str], list[str]]:
    """(text without them, entries, one-line notes) `text` adds under [Unreleased] over `base`."""
    base_lines, base_entries, _ = unreleased(base)
    old_headings = {base_lines[start] for start, _ in base_entries}
    old_lines = set(base_lines)
    lines, entries, notes = unreleased(text)
    drop: set[int] = set()
    own, own_notes = [], []
    for start, end in entries:
        if lines[start] not in old_headings:
            own.append("\n".join(lines[start:end]).rstrip("\n"))
            drop.update(range(start, end))
    for index in notes:
        if lines[index] not in old_lines:
            own_notes.append(lines[index])
            drop.add(index)
            # The only note of its block takes one of the two blank lines around it along.
            if not lines[index - 1].strip() and index + 1 < len(lines) and not lines[index + 1].strip():
                drop.add(index + 1)
    return "\n".join(line for i, line in enumerate(lines) if i not in drop), own, own_notes


def put_notes(text: str, notes: list[str]) -> str:
    """One-line notes directly under `## [Unreleased]`."""
    if not notes:
        return text
    lines = text.split("\n")
    at = next((i for i, line in enumerate(lines) if line.lower().startswith("## [unreleased]")), None)
    if at is None:
        stop(f"{CHANGELOG} has no '## [Unreleased]' heading")
    rest = lines[at + 1:]
    while rest and not rest[0].strip():
        rest.pop(0)
    gap = [] if rest and rest[0].startswith("- ") else [""]
    return "\n".join([*lines[:at + 1], "", *notes, *gap, *rest])


def put_back(text: str, entries: list[str], notes: list[str]) -> str:
    if entries:
        text = SYNC_UPDATES.insert_entries(text, "\n\n".join(entries))
    return put_notes(text, notes)


# --- merging main ---------------------------------------------------------------------------

def merge_text(work: str, ours: str, base: str, theirs: str) -> str | None:
    """git's three-way merge of three texts, or None when it conflicts."""
    names = []
    with tempfile.TemporaryDirectory(dir=os.path.dirname(work)) as tmp:
        for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
            write(tmp, name, text)
            names.append(os.path.join(tmp, name))
        done = attempt(work, "merge-file", "-p", *names)
    return done.stdout if done.returncode == 0 else None


def resolve(work: str, rel: str) -> str | None:
    """The merged text of a conflicted file when only owned parts conflict, else None."""
    stages = [attempt(work, "show", f":{stage}:{rel}") for stage in (1, 2, 3)]
    if any(done.returncode != 0 for done in stages):
        return None  # added, deleted or renamed on one side
    base, ours, theirs = (done.stdout for done in stages)
    if GENERATED.fullmatch(rel) or (RULES_FILE.fullmatch(rel) and RULES_MARK in ours and RULES_MARK in theirs):
        return theirs
    if rel == CHANGELOG:
        rest, entries, notes = take_own(ours, base)
        merged = merge_text(work, rest, base, theirs)
        return None if merged is None else put_back(merged, entries, notes)
    if rel in BLOCKS:
        block = BLOCKS[rel].search(theirs)
        if block:
            ours, base = (BLOCKS[rel].sub(lambda _: block[0], text, count=1) for text in (ours, base))
    elif rel in (MARKETPLACE, PLUGINS_DOC) or rel.endswith("/.claude-plugin/plugin.json"):
        if rel == PLUGINS_DOC:
            versions = {m[3]: m[1] for m in VERSION_CLAIM.finditer(theirs)}
        else:
            data = json.loads(theirs)
            versions = {e["name"]: e["version"] for e in data.get("plugins", [data]) if "version" in e}
        ours, base = (with_versions(rel, text, versions) for text in (ours, base))
    else:
        return None  # a real conflict
    return merge_text(work, ours, base, theirs)


def merge_main(work: str, branch: str, main: str, trailers: list[str]) -> None:
    done = attempt(work, "-c", "rerere.enabled=false", "merge", "--no-ff", "--no-commit", main)
    paths = [p for p in git(work, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if p]
    if done.returncode != 0 and not paths:
        stop(f"git merge {MAIN} failed: {(done.stderr or done.stdout).strip()}", UNKNOWN)
    real = []
    for rel in paths:
        text = resolve(work, rel)
        if text is None:
            real.append(rel)
            continue
        write(work, rel, text)
        git(work, "add", "--", rel)
        print(f"  resolved {rel} (versions, changelog entries or generated text only)")
    if real:
        stop(f"CONFLICT merging {MAIN} ({main[:9]}) in {len(real)} file(s):\n  " + "\n  ".join(real)
             + f"\nNothing was changed. On {branch}: git merge origin/main, resolve these, commit, run this again.")
    commit(work, f"Merge {MAIN} ({main[:9]}) into {branch}", trailers)


def commit(work: str, subject: str, trailers: list[str]) -> None:
    args = ["commit", "-q", "-m", subject]
    for trailer in trailers:
        args += ["--trailer", trailer]
    done = attempt(work, *args)
    if done.returncode != 0:
        stop(f"git commit failed: {(done.stderr or done.stdout).strip()}")


# --- choosing the numbers -------------------------------------------------------------------

def held_numbers(root: str, branch: str, fetch: bool, gh: str) -> tuple[dict[str, dict[str, str]], list[str]]:
    """({name: {version: who holds it}}, what could not be read)."""
    held: dict[str, dict[str, str]] = {}
    unread: list[str] = []

    def note(versions: dict[str, str], who: str) -> None:
        for name, version in versions.items():
            held.setdefault(name, {}).setdefault(version, who)

    prs, why = list_prs(root, gh)
    if prs is None:
        unread.append(f"the open pull requests ({why})")
    for number, head, oid in prs or []:
        if head == branch:
            continue
        if fetch and attempt(root, "cat-file", "-e", f"{oid}^{{commit}}").returncode != 0:
            attempt(root, "fetch", "origin", f"refs/pull/{number}/head")
        try:
            CHANGES._git(root, "cat-file", "-e", f"{oid}^{{commit}}")  # pylint: disable=protected-access
            note(CHANGES.versions_at(root, oid), f"#{number} ({head})")
        except CHANGES.Unknown as exc:
            unread.append(f"#{number} ({head}): {exc}")
    here = os.path.realpath(root)
    for record in git(root, "worktree", "list", "--porcelain").split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in record.splitlines())
        path, head = fields.get("worktree", ""), fields.get("HEAD", "")
        manifest = os.path.join(path, MARKETPLACE)
        if not os.path.isfile(manifest) or os.path.realpath(path) == here:
            continue
        try:
            with open(manifest, encoding="utf-8") as fh:
                versions = CHANGES.parse_versions(fh.read(), "on disk")
            # A copy of this branch's own history, such as a reviewer's, holds nothing.
            if not (is_ancestor(root, head, "HEAD") and versions == CHANGES.versions_at(root, head)):
                note(versions, f"worktree {path}")
        except (CHANGES.Unknown, OSError, UnicodeDecodeError) as exc:
            unread.append(f"worktree {path}: {exc}")
    return held, unread


def list_prs(root: str, gh: str):
    """next-free-version's reader, run in `root` so gh asks about that repository."""
    before = os.getcwd()
    os.chdir(root)
    try:
        return FREE_VERSION.list_open_prs(gh)
    finally:
        os.chdir(before)


def choose(name: str, mains: str, lanes: str | None, held: dict[str, str]) -> str:
    """One patch above main's version, or the next one nobody holds."""
    floor = triple(mains, f"{name} on {MAIN}")
    if lanes is not None:
        lane = triple(lanes, f"{name} on the branch")
        if lane[:2] > floor[:2]:
            stop(f"the branch sets {name} {lanes}, more than a patch above main's {mains}. "
                 f"To keep it: --set {name}={lanes}")
    number = dotted((*floor[:2], floor[2] + 1))
    while number in held:
        print(f"  {name} {number} is held by {held[number]}; trying the next")
        floor = triple(number, name)
        number = dotted((*floor[:2], floor[2] + 1))
    return number


def plan_versions(args, root: str, work: str, lane: str, main: str, branch: str) -> dict[str, str]:
    """{entry: new version} for every entry on main that this branch changes."""
    on_main = CHANGES.versions_at(work, main)
    on_lane = CHANGES.versions_at(work, lane)
    before = CHANGES.versions_at(work, git(work, "merge-base", main, lane).strip())
    folders = sources(read(work, MARKETPLACE))
    changed = [name for name in on_main if name in folders and (
        attempt(work, "diff", "--quiet", main, "HEAD", "--", folders[name]).returncode != 0
        or on_lane.get(name, before.get(name)) != before.get(name))]
    asked: dict[str, str] = {}
    for item in args.set:
        name, _, version = item.partition("=")
        if name not in changed:
            stop(f"--set {item}: this branch does not change an entry named {name!r}", USAGE)
        if not SEMVER.fullmatch(version) or triple(version, name) <= triple(on_main[name], name):
            stop(f"--set {item}: give a MAJOR.MINOR.PATCH above main's {on_main[name]}", USAGE)
        asked[name] = version
    if not changed:
        return {}
    held, unread = held_numbers(root, branch, not args.no_fetch, args.gh)
    if unread and set(changed) - set(asked):
        stop("could not tell which versions are taken:\n  " + "\n  ".join(unread)
             + "\nFix that, or choose the number yourself with --set NAME=X.Y.Z", UNKNOWN)
    for line in unread:
        print(f"  note: not read, so --set was not compared with it: {line}")
    chosen = {}
    for name in changed:
        taken = held.get(name, {})
        if name in asked and asked[name] in taken:
            stop(f"--set {name}={asked[name]}: held by {taken[asked[name]]}")
        own = on_lane.get(name)
        moved = own if own != before.get(name) and own != on_main[name] else None
        chosen[name] = asked.get(name) or choose(name, on_main[name], moved, taken)
        print(f"  {name} {on_main[name]} -> {chosen[name]}")
    return chosen


# --- the landing commit ---------------------------------------------------------------------

def run_script(work: str, *argv: str) -> tuple[int, str]:
    if not os.path.isfile(os.path.join(work, argv[0])):
        return 1, f"{argv[0]} does not exist on this branch"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    env.pop("GITHUB_BASE_REF", None)
    done = subprocess.run([sys.executable, *argv], cwd=work, capture_output=True, encoding="utf-8",
                          errors="replace", env=env, stdin=subprocess.DEVNULL, check=False)
    return done.returncode, (done.stdout + done.stderr).strip()


def must(work: str, *argv: str) -> None:
    code, output = run_script(work, *argv)
    if code != 0:
        stop(f"{' '.join(argv)} failed ({code}):\n{output}")


def lane_versions(work: str, main: str, lane: str) -> list[tuple[str, str]]:
    """Every (name, version) the branch set. Not check-changelog's introduced(): after the merge
    that one leaves out a number main has since taken, and the branch's own entry still names it."""
    before = CHANGES.versions_at(work, git(work, "merge-base", main, lane).strip())
    found: dict[tuple[str, str], None] = {}
    for rev in [*git(work, "log", "-m", "--format=%H", f"{main}..{lane}", "--", MARKETPLACE).split(), lane]:
        for name, version in CHANGES.versions_at(work, rev).items():
            if before.get(name) != version:
                found[name, version] = None
    return list(found)


def write_changelog(work: str, main: str, lane: str, chosen: dict[str, str], extra: list[str]) -> None:
    """Number the branch's own entries, and give every version it owes a line."""
    text = read(work, CHANGELOG)
    for item in extra:
        part = CHANGES.PART_HEADING.fullmatch(f"#### {item}")
        if not part or part[2] not in chosen:
            stop(f"--changelog {item!r}: write \"Fixed - <name>: <title>\" for one of: "
                 + (", ".join(chosen) or "(no entry gets a version)"), USAGE)
        if not CHANGES.covered(text, part[2], chosen[part[2]]):
            text = put_back(text, [f"### {part[1]} - {part[2]} {chosen[part[2]]}: {part[3]}"], [])
    base = attempt(work, "show", f"{git(work, 'merge-base', main, lane).strip()}:{CHANGELOG}").stdout
    _, own, _ = take_own(attempt(work, "show", f"{lane}:{CHANGELOG}").stdout, base)
    headings = {block.split("\n", 1)[0] for block in own}
    set_here = [(name, version) for name, version in lane_versions(work, main, lane)
                if name in chosen and version != chosen[name]]
    # The branch's own entries only: main may hold another entry for the same number.
    lines, entries, _ = unreleased(text)
    moved, drop = [], set()
    for start, end in entries:
        if lines[start] not in headings:
            continue
        heading = lines[start]
        for name, version in set_here:
            token = re.compile(rf"(?<![\w.-])(`?{re.escape(name)}`?[\s:]*v?){re.escape(version)}(?![\d]|\.\d)")
            heading = token.sub(lambda m, new=chosen[name]: m[1] + new, heading, count=1)
        if heading != lines[start]:
            moved.append("\n".join([heading, *lines[start + 1:end]]).rstrip("\n"))
            drop.update(range(start, end))
    if moved:
        text = put_back("\n".join(line for i, line in enumerate(lines) if i not in drop), moved, [])
    owed = [f"- {name} {version}: re-bump only - main moved before this landed, so it ships as {chosen[name]}."
            for name, version in set_here if not CHANGES.covered(text, name, version)]
    write(work, CHANGELOG, put_notes(text, owed))
    missing = [name for name in chosen if not CHANGES.covered(text, name, chosen[name])]
    if missing:
        stop(f"no changelog note for {', '.join(missing)}. Add changelog.d/<TICKET>.md with a part "
             f"`#### Fixed - {missing[0]}: <title>` and commit it, or pass "
             f"--changelog \"Fixed - {missing[0]}: <title>\"")


def landing(work: str, main: str, lane: str, chosen: dict[str, str], args) -> None:
    """Versions, changelog and generated files, in one commit when anything changed."""
    # Whatever a hook of the merge commit left in the clone is not part of the landing.
    git(work, "reset", "-q", "--hard")
    git(work, "clean", "-q", "-f", "-d")
    folders = sources(read(work, MARKETPLACE))
    own_files = {f"{folders[name]}/.claude-plugin/plugin.json" for name in chosen}
    for rel in (MARKETPLACE, PLUGINS_DOC, *sorted(own_files)):
        if os.path.isfile(os.path.join(work, rel)):
            write(work, rel, with_versions(rel, read(work, rel), chosen))
    must(work, *RULES)
    if os.path.isdir(os.path.join(work, CHANGES.FRAGMENT_DIR)):
        must(work, *SYNC, "--assemble")
    if chosen:
        write_changelog(work, main, lane, chosen, args.changelog)
    must(work, *SYNC)
    git(work, "add", "-A")
    if attempt(work, "diff", "--cached", "--quiet").returncode != 0:
        numbers = ", ".join(f"{name} {version}" for name, version in chosen.items())
        commit(work, f"chore: set {numbers} for landing" if numbers else "chore: regenerate for landing",
               args.trailer)


def check(work: str, main: str) -> None:
    failed = []
    for argv in ((*SYNC, "--check"), (*RULES, "--check"),
                 ("scripts/check-changelog.py", "--base", main), ("scripts/check-marketplace.py",)):
        code, output = run_script(work, *argv)
        print(f"  {'ok  ' if code == 0 else 'FAIL'} {' '.join(argv[:2])}")
        if code != 0:
            failed.append(f"{' '.join(argv)} ({code}):\n{output}")
    if failed:
        stop("the prepared commit fails its checks, so nothing was changed:\n" + "\n".join(failed))


# --- the temporary clone --------------------------------------------------------------------

def remove(folder: str) -> None:
    # git writes its objects read-only, which Windows will not delete.
    for parent, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(parent, name)
            if not os.path.islink(path):
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    shutil.rmtree(folder, ignore_errors=True)
    if os.path.exists(folder):
        print(f"land-prep: note: could not remove {folder}", file=sys.stderr)


def commit_hooks(root: str, folder: str) -> str:
    """A hooks folder for the clone that passes on `root`'s commit hooks and no other."""
    theirs = git(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks").strip()
    ours = os.path.join(folder, "hooks")
    os.mkdir(ours)
    for name in COMMIT_HOOKS:
        hook = os.path.join(theirs, name)
        if os.path.isfile(hook) and os.access(hook, os.X_OK):
            shim = os.path.join(ours, name)
            write(ours, name, f'#!/bin/sh\nexec {shlex.quote(hook.replace(os.sep, "/"))} "$@"\n')
            os.chmod(shim, 0o755)
    return ours


def make_clone(root: str, folder: str, branch: str, main: str) -> str:
    """A clone of `branch` that shares `root`'s objects, with origin/main at `main`."""
    work = os.path.join(folder, "tree")
    config = {"core.autocrlf": "false", "core.longpaths": "true", "gc.auto": "0", "maintenance.auto": "false"}
    for key in KEPT_CONFIG:
        value = attempt(root, "config", "--get", key).stdout.strip()
        if value:
            config[key] = value
    config["core.hooksPath"] = commit_hooks(root, folder)
    git(root,"clone", "-q", "--shared", "--no-tags", "--single-branch", "--branch", branch,
        *(part for key, value in config.items() for part in ("-c", f"{key}={value}")), root, work)
    git(work, "update-ref", f"refs/remotes/{MAIN}", main)
    return work


def prepare(args, root: str, branch: str) -> int:
    main = git(root, "rev-parse", "--verify", f"{MAIN}^{{commit}}").strip()
    lane = git(root, "rev-parse", "HEAD").strip()
    print(f"land-prep: {branch} ({lane[:9]}) onto {MAIN} ({main[:9]})", flush=True)
    folder = tempfile.mkdtemp(prefix="land-prep-")
    try:
        work = make_clone(root, folder, branch, main)
        if is_ancestor(work, main, "HEAD"):
            print("  main is already merged")
        else:
            merge_main(work, branch, main, args.trailer)
        if attempt(work, "diff", "--quiet", main, "HEAD").returncode == 0:
            print("land-prep: nothing to do, main already has everything on this branch")
            return 0
        landing(work, main, lane, plan_versions(args, root, work, lane, main, branch), args)
        check(work, main)
        head = git(work, "rev-parse", "HEAD").strip()
        if head == lane:
            print("land-prep: nothing to do, the branch is ready")
            return 0
        print(git(work, "log", "--first-parent", "--format=  %h %s", f"{lane}..HEAD").rstrip())
        print(git(work, "diff", "--stat", main, "HEAD").rstrip())
        if not args.apply:
            print("land-prep: dry run, nothing was changed. Run it again with --apply to move the branch")
            return 0
        git(root, "fetch", "-q", "--no-tags", work, "HEAD")
        now = attempt(root, "symbolic-ref", "-q", "HEAD").stdout.strip()
        if now != f"refs/heads/{branch}" or git(root, "rev-parse", "HEAD").strip() != lane:
            stop(f"the checkout is no longer {branch} at {lane[:9]} (HEAD is {now or 'detached'}), "
                 "so nothing was moved. Check the branch out again and rerun", USAGE)
        done = attempt(root, "merge", "-q", "--ff-only", head)
        if done.returncode != 0:
            stop(f"could not fast-forward {branch} to {head[:9]}: {(done.stderr or done.stdout).strip()}")
        print(f"land-prep: {branch} is at {head}. Not pushed: this head needs its review and green CI")
        return 0
    finally:
        remove(folder)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make a pull request branch ready to land (dry run by default).")
    parser.add_argument("--repo", default=".", help="a checkout of the branch (default: here)")
    parser.add_argument("--apply", action="store_true", help="move the branch to the prepared commits")
    parser.add_argument("--set", action="append", default=[], metavar="NAME=X.Y.Z", help="choose a version")
    parser.add_argument("--changelog", action="append", default=[], metavar="TEXT",
                        help='an entry for a change with no note: "Fixed - NAME: <title>"')
    parser.add_argument("--trailer", action="append", default=[], help="a trailer for each new commit")
    parser.add_argument("--no-fetch", action="store_true", help="use the refs this clone already has")
    parser.add_argument("--gh", default="gh", help="the gh command (default: gh)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    top = attempt(args.repo, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        stop(f"{args.repo} is not a git checkout: {top.stderr.strip()}", USAGE)
    root = top.stdout.strip()
    head = attempt(root, "symbolic-ref", "-q", "HEAD").stdout.strip()
    if not head.startswith("refs/heads/") or head == "refs/heads/main":
        stop(f"check out the pull request's branch first (HEAD is {head or 'detached'})", USAGE)
    if git(root, "status", "--porcelain").strip():
        stop("the work tree has uncommitted or untracked files; commit or move them first", USAGE)
    if not args.no_fetch:
        git(root, "fetch", "-q", "origin")
    branch = head.removeprefix("refs/heads/")
    pushed = f"refs/remotes/origin/{branch}"
    if (attempt(root, "rev-parse", "-q", "--verify", pushed).returncode == 0
            and not is_ancestor(root, pushed, "HEAD")):
        stop(f"{branch} is behind origin/{branch}: origin/{branch} has commits it lacks. "
             "Bring them in (git merge --ff-only, or a merge if both moved) and rerun", USAGE)
    try:
        return prepare(args, root, branch)
    except CHANGES.Unknown as exc:
        stop(f"could not tell: {exc}", UNKNOWN)


if __name__ == "__main__":
    sys.exit(main())
