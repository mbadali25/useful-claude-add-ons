#!/usr/bin/env python3
"""Suite for scripts/next-free-version.py (CLDDEV-166).

Every case builds a throwaway origin + clone in a temp directory and runs the
real script against the clone with --repo. Nothing touches this repository's
own files or any real config, and nothing is installed.

Cases: the ticket's acceptance fixture (main 211; 207, 213, 215 -> flags 207
below main, prints 216); an unreadable ref ("could not tell", next-free line
says NOT SAFE, exit 3); writes nothing (clean git status and an unchanged .git
tree); duplicates and equals-main flagged; an uncommitted worktree bump counted;
gh absent -> PARTIAL, never a silent wrong number; a PR head the clone lacks ->
could not tell; plugin.json disagreeing with marketplace.json -> could not tell.

Run: python3 scripts/_test/next-free-version.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "next-free-version.py")
PY = sys.executable

ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
           GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)


def sh(cwd: str, *args: str) -> str:
    p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, encoding="utf-8",
                       env=ENV, check=False)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr}")
    return p.stdout.strip()


def manifest(version: str, with_plugin_json: str | None = None) -> dict:
    return {"marketplace": json.dumps({"plugins": [
        {"name": "crew", "source": "./plugin/crew", "version": version},
        {"name": "other", "source": "./skills/other", "version": "9.9.9"}]}),
        "plugin": json.dumps({"name": "crew", "version": with_plugin_json or version})}


def write_tree(root: str, version: str, plugin_json_version: str | None = None) -> None:
    m = manifest(version, plugin_json_version)
    os.makedirs(os.path.join(root, ".claude-plugin"), exist_ok=True)
    os.makedirs(os.path.join(root, "plugin", "crew", ".claude-plugin"), exist_ok=True)
    with open(os.path.join(root, ".claude-plugin", "marketplace.json"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(m["marketplace"])
    plugin_path = os.path.join(root, "plugin", "crew", ".claude-plugin", "plugin.json")
    with open(plugin_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(m["plugin"])


class Fixture:
    """origin (bare) + clone, main at `main`, one pushed branch per entry."""

    def __init__(self, tmp: str, main: str, branches: dict):
        self.origin = os.path.join(tmp, "origin.git")
        self.clone = os.path.join(tmp, "clone")
        self.tmp = tmp
        sh(tmp, "init", "--bare", "-b", "main", self.origin)
        sh(tmp, "clone", self.origin, self.clone)
        sh(self.clone, "checkout", "-b", "main")
        write_tree(self.clone, main)
        sh(self.clone, "add", "-A")
        sh(self.clone, "commit", "-m", f"main {main}")
        sh(self.clone, "push", "origin", "main")
        for name, spec in branches.items():
            self.branch(name, spec)
        sh(self.clone, "checkout", "main")
        sh(self.clone, "fetch", "origin")

    def branch(self, name: str, spec) -> None:
        sh(self.clone, "checkout", "-b", name, "main")
        if spec == "BAD-JSON":
            os.makedirs(os.path.join(self.clone, ".claude-plugin"), exist_ok=True)
            bad_path = os.path.join(self.clone, ".claude-plugin", "marketplace.json")
            with open(bad_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("{not json")
        elif isinstance(spec, tuple):
            write_tree(self.clone, spec[0], spec[1])
        else:
            write_tree(self.clone, spec)
        sh(self.clone, "add", "-A")
        sh(self.clone, "commit", "--allow-empty", "-m", f"{name} {spec}")
        sh(self.clone, "push", "origin", name)
        sh(self.clone, "checkout", "main")

    def run(self, *args: str, env: dict | None = None):
        p = subprocess.run([PY, SCRIPT, "--repo", self.clone, *args], capture_output=True,
                           encoding="utf-8", env=dict(ENV, **(env or {})), check=False)
        return p.returncode, p.stdout, p.stderr


def snapshot(root: str) -> dict:
    out = {}
    for d, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            st = os.stat(p)
            out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns)
    return out


FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILURES.append(name)
        if detail:
            print("     " + detail.replace("\n", "\n     "))


def line_for(out: str, needle: str) -> str:
    return next((ln for ln in out.splitlines() if needle in ln), "")


def stub_gh(tmp: str, payload) -> str:
    path = os.path.join(tmp, "gh_stub.py").replace("\\", "/")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"import json,sys\nprint(json.dumps({payload!r}))\n")
    return f'"{PY.replace(chr(92), "/")}" "{path}"'


def main() -> int:
    tmp_root = tempfile.mkdtemp(prefix="nfv-")
    try:
        def fresh(main_v, branches):
            d = tempfile.mkdtemp(dir=tmp_root)
            return Fixture(d, main_v, branches)

        # 1. The ticket's acceptance fixture.
        fx = fresh("1.3.211", {"b207": "1.3.207", "b213": "1.3.213", "b215": "1.3.215"})
        rc, out, err = fx.run("--no-worktrees")
        check("acceptance: exit 0", rc == 0, out + err)
        check("acceptance: lists main and all three branches",
              all(v in out for v in ("1.3.211", "1.3.207", "1.3.213", "1.3.215")), out)
        check("acceptance: 207 flagged below main", "BELOW main" in line_for(out, "1.3.207"), out)
        check("acceptance: prints 1.3.216", "next free: 1.3.216" in out, out)
        check("acceptance: 213 and 215 not flagged", "BELOW" not in line_for(out, "1.3.213")
              and "BELOW" not in line_for(out, "1.3.215"), out)

        # 2. Writes nothing.
        before_git = snapshot(os.path.join(fx.clone, ".git"))
        before_tree = snapshot(fx.clone)
        fx.run()
        # Snapshot first: `git status` itself refreshes .git/index.
        unchanged = (snapshot(os.path.join(fx.clone, ".git")) == before_git
                     and snapshot(fx.clone) == before_tree)
        status = sh(fx.clone, "status", "--porcelain")
        check("writes nothing: git status clean", status == "", status)
        check("writes nothing: .git tree and working tree unchanged", unchanged)

        # 3. Unreadable ref: could not tell, NOT SAFE, exit 3.
        fx = fresh("1.3.211", {"b213": "1.3.213", "broken": "BAD-JSON"})
        rc, out, err = fx.run("--no-worktrees")
        check("unreadable: exit 3", rc == 3, f"rc={rc}\n{out}{err}")
        check("unreadable: listed as could not tell", "could not tell" in line_for(out, "origin/broken"), out)
        check("unreadable: next-free says NOT SAFE", "NOT SAFE" in line_for(out, "next free"), out)
        check("unreadable: still above what was read", "1.3.214" in line_for(out, "next free"), out)

        # 4. Unresolvable --ref is also could not tell.
        rc, out, err = fx.run("--no-worktrees", "--ref", "no-such-ref")
        check("missing ref: could not tell, exit 3", rc == 3 and "could not tell" in line_for(out, "no-such-ref"),
              f"rc={rc}\n{out}{err}")

        # 5. Duplicates above main and equals-main.
        fx = fresh("1.3.211", {"d1": "1.3.214", "d2": "1.3.214", "same": "1.3.211",
                               "low1": "1.3.200", "low2": "1.3.200"})
        rc, out, err = fx.run("--no-worktrees")
        check("duplicate: flagged above main", "DUPLICATE" in line_for(out, "origin/d1")
              and "DUPLICATE" in line_for(out, "origin/d2"), out)
        check("equals main: flagged", "EQUALS main" in line_for(out, "origin/same"), out)
        check("duplicate below main: not noise", "DUPLICATE" not in line_for(out, "origin/low1"), out)
        check("duplicate: next free is 1.3.215", "next free: 1.3.215" in out, out)

        # 6. plugin.json disagreeing with marketplace.json.
        fx = fresh("1.3.211", {"split": ("1.3.230", "1.3.229")})
        rc, out, err = fx.run("--no-worktrees")
        check("manifest disagreement: could not tell, exit 3",
              rc == 3 and "could not tell" in line_for(out, "origin/split"), f"rc={rc}\n{out}")

        # 7. An uncommitted worktree bump counts.
        fx = fresh("1.3.211", {"b213": "1.3.213"})
        wt = os.path.join(fx.tmp, "wt")
        sh(fx.clone, "worktree", "add", "-b", "wip", wt, "main")
        write_tree(wt, "1.3.240")
        rc, out, err = fx.run()
        check("worktree: uncommitted 1.3.240 listed", "worktree" in line_for(out, "1.3.240"), out)
        check("worktree: next free is 1.3.241", "next free: 1.3.241" in out, out)
        rc, out, err = fx.run("--no-worktrees")
        check("--no-worktrees: ignores it", "next free: 1.3.214" in out, out)

        # 8. gh absent: PARTIAL, not a silent number.
        rc, out, err = fx.run("--no-worktrees", "--open-prs", "--gh", os.path.join(fx.tmp, "no-such-gh"))
        check("gh absent with --open-prs: exits non-zero (3)", rc == 3, f"rc={rc}\n{out}")
        check("gh absent: PARTIAL labelled", "PARTIAL" in out, out)
        check("gh absent: next-free line carries PARTIAL", "PARTIAL" in line_for(out, "next free"), out)
        check("gh absent: still reads origin branches", "next free: 1.3.214" in out, out)

        # 9. gh present: PR head read; a head the clone lacks is could not tell.
        sha = sh(fx.clone, "rev-parse", "origin/b213")
        gh = stub_gh(fx.tmp, [{"number": 7, "headRefName": "b213", "headRefOid": sha},
                               {"number": 8, "headRefName": "forked", "headRefOid": "0" * 40}])
        rc, out, err = fx.run("--no-worktrees", "--open-prs", "--gh", gh)
        check("gh: PR number shown on the head it read", "PR #7" in line_for(out, "origin/b213"), out)
        check("gh: absent head is could not tell, NOT SAFE, exit 3",
              rc == 3 and "could not tell" in line_for(out, "PR #8") and "NOT SAFE" in out, f"rc={rc}\n{out}")

        # 9b. Without --open-prs nothing is partial: exit 0.
        rc, out, err = fx.run("--no-worktrees")
        check("no --open-prs: exit 0, no PARTIAL", rc == 0 and "PARTIAL" not in out, f"rc={rc}\n{out}")

        # 9c. Fetch time: FETCH_HEAD mtime, labelled apart from "ref last moved".
        fh = os.path.join(fx.clone, ".git", "FETCH_HEAD")
        check("fixture: FETCH_HEAD exists after the fixture's fetch", os.path.exists(fh))
        rc, out, err = fx.run("--no-worktrees")
        last = line_for(out, "last fetch:")
        check("FETCH_HEAD present: last fetch time printed with the --fetch hint",
              last != "" and "could not tell" not in last and "--fetch" in last, out)
        check("per-ref stamp is labelled as ref last moved", "ref last moved" in out
              and "fetched" not in line_for(out, "origin/b213").lower(), out)
        os.remove(fh)
        rc, out, err = fx.run("--no-worktrees")
        last = line_for(out, "last fetch:")
        check("FETCH_HEAD absent: last fetch could not tell, with the --fetch hint, exit still 0",
              "could not tell" in last and "--fetch" in last and rc == 0, f"rc={rc}\n{out}")

        # 10. Base unreadable: no silent default.
        rc, out, err = fx.run("--no-worktrees", "--base", "origin/nope")
        check("base unreadable: exit 3 and NOT SAFE", rc == 3 and "NOT SAFE" in out, f"rc={rc}\n{out}")

        # 11. Not a repo: exit 2 on stderr.
        p = subprocess.run([PY, SCRIPT, "--repo", tmp_root], capture_output=True,
                           encoding="utf-8", env=ENV, check=False)
        check("not a git repo: exit 2 with stderr",
              p.returncode == 2 and "not a git repository" in p.stderr, p.stdout + p.stderr)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    print(f"\n{len(FAILURES)} failed" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
