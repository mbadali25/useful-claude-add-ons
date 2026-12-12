#!/usr/bin/env python3
"""List every declared version of one plugin and print the next free one.

A version declared by any open PR branch or worktree may not be reused, so the
next number must be above main and above every open head. This reads them all
and says which; it never writes anything.

Run: python3 scripts/next-free-version.py [--plugin crew] [--base origin/main]
         [--ref REF ...] [--no-discover] [--no-worktrees] [--open-prs]
         [--fetch] [--repo DIR]

Sources, each labelled in the output:
  base       the --base ref (default origin/main).
  branch     every refs/remotes/origin/* branch, unless --no-discover.
  --ref      each ref you name (branch, tag or sha).
  worktree   every `git worktree list` entry, read from its working tree, so an
             uncommitted bump counts. --no-worktrees skips them.
  --open-prs lists open pull requests with `gh` and reads each head's commit.
             gh is optional: without it (or if it fails) the run says PARTIAL
             and still reads every origin branch, which is a superset.

A declared version is the plugin's entry in .claude-plugin/marketplace.json.
When the plugin's own .claude-plugin/plugin.json exists at the same ref it must
agree, else that ref is "could not tell". A ref that cannot be read, parsed or
resolved is "could not tell": it is listed, it makes the next-free line say
NOT SAFE, and the exit code is 3. It is never skipped and never counted as 0.

Never writes: only `git show`, `git rev-parse`, `git for-each-ref`,
`git worktree list`, `git log -g` and file reads. It fetches only with --fetch.

Times: each per-ref "[ref last moved ...]" is when that remote ref last changed
(its reflog), not when it was fetched. One "last fetch:" line gives the mtime of
FETCH_HEAD in the git common dir, or "could not tell" when there is none; no
staleness threshold is applied. Pass --fetch to refresh.

Exit: 0 every ref read and nothing PARTIAL; 3 at least one ref could not tell,
the base could not be read, or the answer is PARTIAL (for example --open-prs was
asked for and gh is missing or failed) - the printed number is then marked
NOT SAFE or PARTIAL; 2 usage error or no git repository (message on stderr).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys

SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
MARKETPLACE = ".claude-plugin/marketplace.json"
EXIT_OK, EXIT_USAGE, EXIT_CNT = 0, 2, 3


def fail(msg: str, code: int = EXIT_USAGE):
    sys.stderr.write(f"next-free-version: {msg}\n")
    raise SystemExit(code)


def git(repo: str, *args: str) -> tuple[int, str, str]:
    try:
        p = subprocess.run(["git", "-C", repo, *args], capture_output=True,
                           encoding="utf-8", errors="replace", check=False)
    except OSError as exc:
        fail(f"cannot run git: {exc}")
    return p.returncode, p.stdout, p.stderr


def parse_version(text: str):
    m = SEMVER.match(text.strip()) if isinstance(text, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def fmt(v: tuple) -> str:
    return ".".join(str(x) for x in v)


def declared(marketplace_text: str, plugin_json_text: str | None, plugin: str):
    """Return (version tuple, None) or (None, reason)."""
    try:
        data = json.loads(marketplace_text)
    except ValueError as exc:
        return None, f"marketplace.json is not valid JSON ({exc})"
    entries = [e for e in data.get("plugins", []) if isinstance(e, dict) and e.get("name") == plugin]
    if len(entries) != 1:
        return None, f"marketplace.json has {len(entries)} entries named {plugin!r}, expected 1"
    ver = parse_version(entries[0].get("version"))
    if ver is None:
        return None, f"marketplace version {entries[0].get('version')!r} is not MAJOR.MINOR.PATCH"
    if plugin_json_text is not None:
        try:
            pj = parse_version(json.loads(plugin_json_text).get("version"))
        except (ValueError, AttributeError) as exc:
            return None, f"plugin.json unreadable ({exc})"
        if pj != ver:
            return None, (f"marketplace.json says {fmt(ver)} but plugin.json says "
                          f"{fmt(pj) if pj else 'no valid version'}")
    return ver, None


class Row:
    def __init__(self, label: str, sha: str | None, version, reason: str | None):
        self.labels = [label]
        self.sha = sha
        self.version = version
        self.reason = reason
        self.when = None


def source_path(marketplace_text: str, plugin: str) -> str | None:
    try:
        for e in json.loads(marketplace_text).get("plugins", []):
            if isinstance(e, dict) and e.get("name") == plugin and isinstance(e.get("source"), str):
                return e["source"].lstrip("./")
    except ValueError:
        pass
    return None


def read_at_ref(repo: str, ref: str, plugin: str):
    rc, sha, err = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    sha = sha.strip()
    if rc != 0 or not sha:
        return None, None, f"ref does not resolve ({err.strip() or 'no such commit'})"
    rc, mp, err = git(repo, "show", f"{sha}:{MARKETPLACE}")
    if rc != 0:
        return sha, None, f"cannot read {MARKETPLACE} ({err.strip()})"
    pj = None
    src = source_path(mp, plugin)
    if src:
        rc, out, _ = git(repo, "show", f"{sha}:{src}/.claude-plugin/plugin.json")
        pj = out if rc == 0 else None
    ver, why = declared(mp, pj, plugin)
    return sha, ver, why


def read_worktree(path: str, plugin: str):
    mp_path = os.path.join(path, *MARKETPLACE.split("/"))
    try:
        with open(mp_path, encoding="utf-8") as fh:
            mp = fh.read()
    except OSError as exc:
        return None, f"cannot read {MARKETPLACE} ({exc.strerror or exc})"
    pj = None
    src = source_path(mp, plugin)
    if src:
        try:
            with open(os.path.join(path, *src.split("/"), ".claude-plugin", "plugin.json"),
                      encoding="utf-8") as fh:
                pj = fh.read()
        except OSError:
            pj = None
    return declared(mp, pj, plugin)


def last_fetch(repo: str) -> str:
    """mtime of FETCH_HEAD in the common git dir, or a could-not-tell line."""
    hint = "pass --fetch to refresh"
    rc, out, _ = git(repo, "rev-parse", "--git-common-dir")
    if rc != 0 or not out.strip():
        return f"last fetch: could not tell (git common dir unknown; {hint})"
    common = out.strip()
    if not os.path.isabs(common):
        common = os.path.join(repo, common)
    try:
        mt = os.stat(os.path.join(common, "FETCH_HEAD")).st_mtime
    except OSError:
        return f"last fetch: could not tell (no FETCH_HEAD in {common}; {hint})"
    when = datetime.datetime.fromtimestamp(mt).astimezone().isoformat(timespec="seconds")
    return f"last fetch: {when} (FETCH_HEAD mtime; {hint})"


def ref_last_moved(repo: str, ref: str) -> str:
    rc, out, _ = git(repo, "log", "-g", "-1", "--date=iso-strict", "--format=%gd", ref)
    m = re.search(r"\{(.+)\}", out)
    return m.group(1) if rc == 0 and m else None


def add_row(rows: list, row: Row) -> None:
    """Merge a row into an existing one that is the same commit and version."""
    for r in rows:
        if row.sha and r.sha == row.sha and r.version == row.version and r.reason == row.reason:
            r.labels.extend(row.labels)
            return
    rows.append(row)


def list_open_prs(gh_cmd: str):
    """Return (list of (number, headRefName, oid), None) or (None, why)."""
    try:
        p = subprocess.run([*shlex.split(gh_cmd), "pr", "list", "--state", "open", "--limit", "200",
                            "--json", "number,headRefName,headRefOid"],
                           capture_output=True, encoding="utf-8", errors="replace", check=False)
    except OSError as exc:
        return None, f"gh not runnable ({exc.strerror or exc})"
    if p.returncode != 0:
        return None, f"gh exited {p.returncode}: {p.stderr.strip()[:200]}"
    try:
        return [(x["number"], x["headRefName"], x["headRefOid"]) for x in json.loads(p.stdout)], None
    except (ValueError, KeyError, TypeError) as exc:
        return None, f"gh output not understood ({exc})"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="List declared plugin versions; print the next free one.")
    ap.add_argument("--plugin", default="crew")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("--no-discover", action="store_true", help="do not list origin branches")
    ap.add_argument("--no-worktrees", action="store_true")
    ap.add_argument("--open-prs", action="store_true", help="also read open PR heads via gh")
    ap.add_argument("--gh", default="gh", help="gh command (default: gh)")
    ap.add_argument("--fetch", action="store_true", help="git fetch origin first (the only write)")
    ap.add_argument("--repo", default=".")
    args = ap.parse_args(argv)

    repo = os.path.abspath(args.repo)
    rc, top, err = git(repo, "rev-parse", "--show-toplevel")
    if rc != 0:
        fail(f"{repo} is not a git repository ({err.strip()})")
    repo = top.strip()
    if args.fetch:
        rc, _, err = git(repo, "fetch", "origin")
        if rc != 0:
            fail(f"git fetch origin failed: {err.strip()}", EXIT_CNT)

    notes: list[str] = []
    rows: list[Row] = []

    def add_ref(label: str, ref: str) -> Row:
        sha, ver, why = read_at_ref(repo, ref, args.plugin)
        row = Row(label, sha, ver, why)
        if sha:
            row.when = ref_last_moved(repo, ref) if ref.startswith(("origin/", "refs/remotes/")) else None
        add_row(rows, row)
        return row

    base_row = add_ref(f"base {args.base}", args.base)
    base_ok = base_row.version is not None

    seen_branches = set()
    if not args.no_discover:
        rc, out, err = git(repo, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin")
        if rc != 0:
            notes.append(f"PARTIAL: could not list origin branches ({err.strip()})")
        for name in out.split():
            if name in ("origin", "origin/HEAD") or name == args.base:
                continue
            seen_branches.add(name)
            add_ref(f"branch {name}", name)
    for ref in args.ref:
        add_ref(f"ref {ref}", ref)

    if args.open_prs:
        prs, why = list_open_prs(args.gh)
        if prs is None:
            notes.append(f"PARTIAL: open-PR list not read ({why}); every origin branch was read instead, "
                         "so forks and PRs without a local origin branch are not covered")
        else:
            for number, head, oid in prs:
                rc, _, _ = git(repo, "cat-file", "-e", f"{oid}^{{commit}}")
                if rc != 0:
                    add_row(rows, Row(f"PR #{number} ({head})", None, None,
                                      f"head commit {oid[:9]} is not in this clone; fetch to read it"))
                else:
                    add_ref(f"PR #{number} ({head})", oid)

    if not args.no_worktrees:
        rc, out, err = git(repo, "worktree", "list", "--porcelain")
        if rc != 0:
            notes.append(f"PARTIAL: could not list worktrees ({err.strip()})")
        cur_path, cur_head = None, None
        for line in out.splitlines() + [""]:
            if line.startswith("worktree "):
                cur_path = line[9:]
            elif line.startswith("HEAD "):
                cur_head = line[5:]
            elif line == "" and cur_path:
                ver, why = read_worktree(cur_path, args.plugin)
                add_row(rows, Row(f"worktree {cur_path}", cur_head, ver, why))
                cur_path, cur_head = None, None

    unreadable = [r for r in rows if r.version is None]
    readable = [r for r in rows if r.version is not None]

    base_ver = base_row.version
    print(f"plugin: {args.plugin}   repo: {repo}")
    print(last_fetch(repo))
    print("declared versions (version, source, flags):")
    for r in sorted(rows, key=lambda r: (r.version is None, r.version or (), r.labels[0])):
        flags = []
        if r.version is None:
            flags.append(f"COULD NOT TELL: {r.reason}")
        else:
            if r is not base_row and base_ver:
                if r.version < base_ver:
                    flags.append(f"BELOW main ({fmt(base_ver)})")
                elif r.version == base_ver and r.sha != base_row.sha:
                    flags.append("EQUALS main but is a different commit")
            # Only a version above main can still collide with a number someone will pick.
            twins = [o for o in readable if o is not r and o is not base_row and r is not base_row
                     and o.version == r.version and (base_ver is None or r.version > base_ver)]
            if twins:
                flags.append("DUPLICATE of " + ", ".join(o.labels[0] for o in twins))
        stamp = f"  [ref last moved {r.when}]" if r.when else ""
        ver = fmt(r.version) if r.version else "could not tell"
        print(f"  {ver:<15} {' + '.join(r.labels)}{stamp}" + (f"   <- {'; '.join(flags)}" if flags else ""))
    for n in notes:
        print(n)

    exit_code = EXIT_OK
    if readable:
        top_v = max(r.version for r in readable)
        nxt = (top_v[0], top_v[1], top_v[2] + 1)
        if unreadable or not base_ok:
            exit_code = EXIT_CNT
            why = (f"{len(unreadable)} ref(s) could not tell" if unreadable else "") + \
                  ("; base unreadable" if not base_ok and unreadable else "base unreadable" if not base_ok else "")
            print(f"next free: {fmt(nxt)} is NOT SAFE - {why}; it is only above what could be read "
                  f"(highest read {fmt(top_v)}).")
        else:
            tail = ""
            if notes:
                exit_code = EXIT_CNT
                tail = " (PARTIAL, see above; exit 3)"
            print(f"next free: {fmt(nxt)}  (highest declared {fmt(top_v)}){tail}")
    else:
        exit_code = EXIT_CNT
        print("next free: could not tell - no ref could be read; NOT SAFE.")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
