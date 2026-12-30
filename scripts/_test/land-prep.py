#!/usr/bin/env python3
"""Suite for scripts/land-prep.py.

Every case builds a throwaway bare origin and a clone of it in a temp directory
and runs the real script on the clone with --repo. The fixture carries the real
check-changelog.py and sync-updates.py; the generators, crew_instructions.py and
check-marketplace.py are small stand-ins (the real ones need the whole
repository), so what is proved here is the merge, the numbers, the changelog and
the stops. `gh` is a stand-in script too: no network, no real config.

Two mutations at the end prove the suite can go red: a version picker that
ignores the numbers other pull requests hold, and a conflict resolver that takes
main's side of anything.

Run: python3 scripts/_test/land-prep.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
SCRIPT = os.path.join(SCRIPTS, "land-prep.py")
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
           GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
           PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
ENV.pop("GITHUB_BASE_REF", None)

# A generator with sync-updates' contract: silent exit 1 when stale, --write to fix.
# It stamps crew's version and the source text into one file.
GENERATOR = '''import json, sys
MARK, OUT = {mark!r}, {out!r}
crew = [p for p in json.load(open(".claude-plugin/marketplace.json"))["plugins"] if p["name"] == "crew"]
want = "crew=" + crew[0]["version"] + "\\n"
try:
    have = open(OUT, encoding="utf-8").read()
except OSError:
    have = None
if "--write" in sys.argv:
    with open(OUT, "w", encoding="utf-8", newline="\\n") as fh:
        fh.write(want)
elif have != want:
    if MARK:
        print(MARK, file=sys.stderr)
    sys.exit(1)
'''
RULES = '''import os, sys
want = "<!-- crew:generated -->\\n" + open(".crew/codemap/crew.md", encoding="utf-8").read()
out = ".claude/rules/crew.md"
have = open(out, encoding="utf-8").read() if os.path.exists(out) else None
if "--check" in sys.argv:
    print("rules: up to date" if have == want else "stale: " + out)
    sys.exit(have != want)
os.makedirs(".claude/rules", exist_ok=True)
with open(out, "w", encoding="utf-8", newline="\\n") as fh:
    fh.write(want)
'''
CHECK_MARKETPLACE = '''import json, os, sys
bad = 0
for entry in json.load(open(".claude-plugin/marketplace.json"))["plugins"]:
    own = entry["source"] + "/.claude-plugin/plugin.json"
    if os.path.exists(own) and json.load(open(own))["version"] != entry["version"]:
        print("problem: " + entry["name"] + " versions differ")
        bad = 1
if os.path.exists("FAIL-MARKETPLACE"):
    print("problem: planted")
    bad = 1
if os.path.exists("SWITCH-CHECKOUT"):
    import subprocess
    target = open("SWITCH-CHECKOUT", encoding="utf-8").read().strip()
    subprocess.run(["git", "-C", target, "checkout", "-q", "main"], check=True)
sys.exit(bad)
'''
OLD_ENTRY = "### Fixed - crew 1.0.0: the first entry\n\n- **Summary.** Old.\n"
FRAGMENT = "#### Fixed - crew: a lane's own fix\n\n- **Summary.** It works now.\n"


def sh(cwd, *args, ok=True):
    done = subprocess.run(args, cwd=cwd, capture_output=True, encoding="utf-8", env=ENV,
                          stdin=subprocess.DEVNULL, check=False)
    if ok and done.returncode != 0:
        raise RuntimeError(f"{args} -> {done.returncode}\n{done.stdout}{done.stderr}")
    return done.stdout.strip()


def read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8", newline="") as fh:
        return fh.read()


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path) or root, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def market(root, crew, notify="2.0.0"):
    """Every file that states a version, as the real repository holds them."""
    entries = [{"name": "crew", "source": "./plugin/crew", "version": crew},
               {"name": "notify", "source": "./skills/notify", "version": notify}]
    write(root, ".claude-plugin/marketplace.json",
          json.dumps({"name": "m", "owner": {"name": "o"}, "plugins": entries}, indent=2) + "\n")
    write(root, "plugin/crew/.claude-plugin/plugin.json",
          json.dumps({"name": "crew", "version": crew, "author": {"name": "a"}}, indent=2) + "\n")
    write(root, "plugin/PLUGINS.md",
          f"# Plugins\n\n| **Version** | {crew}<!-- claim: plugin-version:crew --> |\n")


def entry(version, title, summary="New."):
    return f"### Fixed - crew {version}: {title}\n\n- **Summary.** {summary}\n\n"


def add_entry(root, text, ledger=""):
    log = read(root, "CHANGELOG.md")
    head = "## [Unreleased]\n\n"
    at = log.index(head) + len(head)
    first = log.index("### ", at)
    write(root, "CHANGELOG.md", log[:at] + ledger + log[at:first] + text + log[first:])


def generate(root):
    sh(root, sys.executable, "plugin/crew/hooks/scripts/crew_instructions.py", "rules", "--root", ".")
    sh(root, sys.executable, "scripts/sync-updates.py")


def commit(root, message):
    sh(root, "git", "add", "-A")
    sh(root, "git", "commit", "-q", "-m", message)


class Repo:
    """A bare origin with main at crew 1.0.0, and a clone on branch `lane`."""

    def __init__(self, tmp):
        self.tmp, self.root = tmp, os.path.join(tmp, "clone")
        origin = os.path.join(tmp, "origin.git")
        sh(tmp, "git", "init", "-q", "--bare", "-b", "main", origin)
        sh(tmp, "git", "clone", "-q", origin, self.root)
        sh(self.root, "git", "checkout", "-q", "-b", "main")
        for name in ("check-changelog.py", "sync-updates.py"):
            os.makedirs(os.path.join(self.root, "scripts"), exist_ok=True)
            shutil.copy(os.path.join(SCRIPTS, name), os.path.join(self.root, "scripts", name))
        write(self.root, "scripts/check-marketplace.py", CHECK_MARKETPLACE)
        write(self.root, "plugin/crew/hooks/scripts/crew_instructions.py", RULES)
        write(self.root, "plugin/crew/tests/optin_inventory.py",
              GENERATOR.format(mark="", out="plugin/crew/tests/data/optin_inventory.json"))
        write(self.root, "plugin/crew/hooks/scripts/crew_standards.py",
              GENERATOR.format(mark="standards export STALE", out="REVIEW.md"))
        write(self.root, "plugin/crew/tests/data/optin_inventory.json", "")
        write(self.root, "REVIEW.md", "")
        for name in ("plugin", "skills", "mcp-servers"):
            write(self.root, f"{name}/UPDATE.md", "# Update\n\n## News\n\nText.\n")
            write(self.root, f"{name}/README.md",
                  f"# {name}\n\n<!-- BEGIN {name}/UPDATE.md -->\n<!-- END {name}/UPDATE.md -->\n")
        write(self.root, "README.md", "# Repo\n\n<!-- BEGIN CHANGELOG.md -->\n<!-- END CHANGELOG.md -->\n")
        write(self.root, "CHANGELOG.md",
              "# Changelog\n\n## [Unreleased]\n\n- crew 0.9.9: re-bump only - history.\n\n" + OLD_ENTRY)
        write(self.root, ".crew/codemap/crew.md", "map\n")
        write(self.root, "plugin/crew/code.txt", "one\ntwo\nthree\n")
        write(self.root, "skills/notify/SKILL.md", "notify\n")
        market(self.root, "1.0.0")
        generate(self.root)
        commit(self.root, "main")
        sh(self.root, "git", "push", "-q", "origin", "main")
        sh(self.root, "git", "checkout", "-q", "-b", "lane")
        self.prs = []

    def main_moves(self, change, branch="main"):
        """Commit `change(root)` on origin's `branch` (cut from main), then return to the lane."""
        sh(self.root, "git", "checkout", "-q", "-B", branch, "origin/main")
        change(self.root)
        commit(self.root, f"{branch} moves")
        sh(self.root, "git", "push", "-q", "origin", branch)
        oid = sh(self.root, "git", "rev-parse", "HEAD")
        sh(self.root, "git", "checkout", "-q", "lane")
        return oid

    def open_pr(self, number, branch, change):
        self.prs.append({"number": number, "headRefName": branch,
                         "headRefOid": self.main_moves(change, branch)})

    def run(self, *args, script=SCRIPT, gh=None):
        listing = os.path.join(self.tmp, "prs.json")
        with open(listing, "w", encoding="utf-8") as fh:
            json.dump(self.prs, fh)
        fake = os.path.join(self.tmp, "gh.py")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write("import sys\nprint(open(sys.argv[1]).read())\n")
        posix = [p.replace("\\", "/") for p in (sys.executable, fake, listing)]
        command = gh or " ".join(f"'{p}'" for p in posix)
        done = subprocess.run([sys.executable, script, "--repo", self.root, "--gh", command, *args],
                              capture_output=True, encoding="utf-8", env=ENV, check=False,
                              stdin=subprocess.DEVNULL)
        return done.returncode, done.stdout + done.stderr

    def state(self):
        return (sh(self.root, "git", "rev-parse", "HEAD"), sh(self.root, "git", "status", "--porcelain"),
                sh(self.root, "git", "worktree", "list"), sh(self.root, "git", "branch", "--list"))

    def version(self, name="crew"):
        data = json.loads(read(self.root, ".claude-plugin/marketplace.json"))
        return next(p["version"] for p in data["plugins"] if p["name"] == name)


def lane_with_fragment(repo):
    write(repo.root, "plugin/crew/code.txt", "one\ntwo\nTHREE\n")
    write(repo.root, "changelog.d/CLDDEV-1.md", FRAGMENT)
    commit(repo.root, "lane work")


def lane_with_bump(repo, version="1.0.1"):
    write(repo.root, "plugin/crew/code.txt", "one\ntwo\nTHREE\n")
    market(repo.root, version)
    add_entry(repo.root, entry(version, "a lane's own fix"))
    generate(repo.root)
    commit(repo.root, "lane work, bumped")


def main_lands(version, line="ONE"):
    def change(root):
        write(root, "plugin/crew/code.txt", f"{line}\ntwo\nthree\n")
        market(root, version)
        add_entry(root, entry(version, "what main landed"), f"- crew {version}-x: main's own line.\n")
        generate(root)
    return change


def expect(condition, message, output=""):
    if not condition:
        raise AssertionError(f"{message}\n{output}")


def check_landed(repo, version, before):
    """The invariants of every applied run."""
    root = repo.root
    expect(repo.version() == version, f"crew is {repo.version()}, expected {version}")
    expect(json.loads(read(root, "plugin/crew/.claude-plugin/plugin.json"))["version"] == version, "plugin.json")
    expect(f"| {version}<!-- claim" in read(root, "plugin/PLUGINS.md"), "PLUGINS.md claim")
    expect(read(root, "REVIEW.md") == f"crew={version}\n", "standards export not regenerated")
    expect(f"**crew {version}**" in read(root, "README.md"), "README What's new not regenerated")
    expect(sh(root, "git", "status", "--porcelain") == "", "tree left dirty")
    sh(root, "git", "merge-base", "--is-ancestor", "origin/main", "HEAD")
    sh(root, "git", "merge-base", "--is-ancestor", before, "HEAD")
    sh(root, sys.executable, "scripts/check-changelog.py", "--root", ".")
    remote = sh(root, "git", "ls-remote", "origin", "lane")
    expect(remote == "", "something was pushed")


# --- cases ---------------------------------------------------------------------------------

def case_dry_run_changes_nothing(repo, script):
    lane_with_fragment(repo)
    repo.main_moves(main_lands("1.0.1"))
    before = repo.state()
    code, out = repo.run(script=script)
    expect(code == 0 and "crew 1.0.1 -> 1.0.2" in out and "dry run" in out, f"exit {code}", out)
    expect(repo.state() == before, "the dry run changed the repository", out)


def case_unbumped_lane_gets_main_plus_one(repo, script):
    lane_with_fragment(repo)
    repo.main_moves(main_lands("1.0.1"))
    before = repo.state()[0]
    code, out = repo.run("--apply", "--trailer", "Co-Authored-By: T <t@example.invalid>", script=script)
    expect(code == 0, f"exit {code}", out)
    check_landed(repo, "1.0.2", before)
    log = read(repo.root, "CHANGELOG.md")
    expect("a lane's own fix" in log and not os.path.exists(os.path.join(repo.root, "changelog.d", "CLDDEV-1.md")),
           "fragment not assembled", out)
    parents = sh(repo.root, "git", "rev-list", "--parents", "-n", "1", "HEAD~1").split()
    expect(len(parents) == 3, "main was not brought in by a merge commit", out)
    expect("Co-Authored-By: T" in sh(repo.root, "git", "log", "-1", "--format=%B"), "trailer missing")
    expect(read(repo.root, "plugin/crew/code.txt") == "ONE\ntwo\nTHREE\n", "a side was lost", out)


def case_second_run_is_a_no_op(repo, script):
    lane_with_fragment(repo)
    repo.main_moves(main_lands("1.0.1"))
    repo.run("--apply", script=script)
    before = repo.state()
    code, out = repo.run("--apply", script=script)
    expect(code == 0 and "nothing to do" in out, f"exit {code}", out)
    expect(repo.state() == before, "a second run changed something", out)


def case_bumped_lane_colliding_with_main(repo, script):
    # Both took 1.0.1: the version files, the changelog, the exports and the README all conflict.
    lane_with_bump(repo)
    repo.main_moves(main_lands("1.0.1"))
    before = repo.state()[0]
    code, out = repo.run("--apply", script=script)
    expect(code == 0, f"exit {code}", out)
    check_landed(repo, "1.0.2", before)
    log = read(repo.root, "CHANGELOG.md")
    expect(log.index("crew 1.0.2: a lane's own fix") < log.index("crew 1.0.1: what main landed"), "entry order", log)
    expect(log.count("a lane's own fix") == 1 and log.count("what main landed") == 1, "entry duplicated", log)


def case_bumped_lane_behind_main(repo, script):
    # The lane's 1.0.1 was never on main, so it is still owed a line.
    lane_with_bump(repo)
    repo.main_moves(main_lands("1.0.5"))
    before = repo.state()[0]
    code, out = repo.run("--apply", script=script)
    expect(code == 0, f"exit {code}", out)
    check_landed(repo, "1.0.6", before)
    expect("- crew 1.0.1: re-bump only - " in read(repo.root, "CHANGELOG.md"), "no line for the dropped number")


def case_real_conflict_stops(repo, script):
    write(repo.root, "plugin/crew/code.txt", "LANE\ntwo\nthree\n")
    write(repo.root, "changelog.d/CLDDEV-1.md", FRAGMENT)
    commit(repo.root, "lane work")
    repo.main_moves(main_lands("1.0.1"))
    before = repo.state()
    code, out = repo.run("--apply", script=script)
    expect(code == 1 and "plugin/crew/code.txt" in out and "CONFLICT" in out, f"exit {code}", out)
    expect(repo.state() == before, "a stopped run changed the repository", out)


def case_edited_version_row_is_still_a_conflict(repo, script):
    # A version file whose OTHER content conflicts is not mechanical.
    def describe(root, text):
        data = json.loads(read(root, "plugin/crew/.claude-plugin/plugin.json"))
        data["author"]["name"] = text
        write(root, "plugin/crew/.claude-plugin/plugin.json", json.dumps(data, indent=2) + "\n")

    describe(repo.root, "lane")
    write(repo.root, "changelog.d/CLDDEV-1.md", FRAGMENT)
    commit(repo.root, "lane work")
    repo.main_moves(lambda root: describe(root, "main"))
    code, out = repo.run("--apply", script=script)
    expect(code == 1 and "plugin/crew/.claude-plugin/plugin.json" in out, f"exit {code}", out)


def case_number_held_by_another_pr_is_skipped(repo, script):
    lane_with_fragment(repo)
    repo.open_pr(7, "other", lambda root: market(root, "1.0.1"))
    code, out = repo.run("--apply", script=script)
    expect(code == 0 and "#7" in out, f"exit {code}", out)
    expect(repo.version() == "1.0.2", f"took {repo.version()}", out)


def case_number_held_by_a_worktree_is_skipped(repo, script):
    lane_with_fragment(repo)
    other = os.path.join(repo.tmp, "other tree")
    sh(repo.root, "git", "worktree", "add", "-q", "--detach", other, "origin/main")
    market(other, "1.0.1")
    code, out = repo.run("--apply", script=script)
    expect(code == 0 and repo.version() == "1.0.2", f"exit {code}, took {repo.version()}", out)


def case_linked_worktree_lane(repo, script):
    # The usual setup: the lane is itself a linked worktree of the main clone.
    lane_with_fragment(repo)
    sh(repo.root, "git", "checkout", "-q", "main")
    linked = os.path.join(repo.tmp, "lane tree")
    sh(repo.root, "git", "worktree", "add", "-q", linked, "lane")
    repo.root = linked
    code, out = repo.run("--apply", script=script)
    expect(code == 0 and repo.version() == "1.0.1", f"exit {code}, took {repo.version()}", out)


def case_unlisted_prs_are_could_not_tell(repo, script):
    lane_with_fragment(repo)
    before = repo.state()
    code, out = repo.run("--apply", gh="no-such-gh-command", script=script)
    expect(code == 3 and "could not tell" in out, f"exit {code}", out)
    expect(repo.state() == before, "it went on without knowing", out)
    code, out = repo.run("--apply", "--set", "crew=1.0.4", gh="no-such-gh-command", script=script)
    expect(code == 0 and repo.version() == "1.0.4", f"--set did not override: exit {code}", out)


def case_set_must_be_above_main(repo, script):
    lane_with_fragment(repo)
    for value in ("crew=1.0.0", "crew=nonsense", "nobody=1.0.1"):
        code, out = repo.run("--set", value, script=script)
        expect(code == 2, f"--set {value}: exit {code}", out)


def case_chosen_minor_is_not_dropped(repo, script):
    lane_with_bump(repo, "1.1.0")
    repo.main_moves(main_lands("1.0.1"))
    code, out = repo.run(script=script)
    expect(code == 1 and "--set crew=1.1.0" in out, f"exit {code}", out)
    code, out = repo.run("--apply", "--set", "crew=1.1.0", script=script)
    expect(code == 0 and repo.version() == "1.1.0", f"exit {code}", out)


def case_no_note_stops(repo, script):
    write(repo.root, "plugin/crew/code.txt", "one\ntwo\nTHREE\n")
    commit(repo.root, "lane work")
    code, out = repo.run("--apply", script=script)
    expect(code == 1 and "changelog.d/" in out, f"exit {code}", out)
    code, out = repo.run("--apply", "--changelog", "Fixed - crew: said here", script=script)
    expect(code == 0 and "### Fixed - crew 1.0.1: said here" in read(repo.root, "CHANGELOG.md"), f"exit {code}", out)


def case_skill_is_bumped_and_others_are_not(repo, script):
    write(repo.root, "skills/notify/SKILL.md", "changed\n")
    write(repo.root, "changelog.d/CLDDEV-2.md", FRAGMENT.replace("crew", "notify"))
    commit(repo.root, "lane work")
    code, out = repo.run("--apply", script=script)
    expect(code == 0, f"exit {code}", out)
    expect((repo.version("notify"), repo.version()) == ("2.0.1", "1.0.0"), "wrong entries bumped", out)


def case_nothing_shipped_needs_no_version(repo, script):
    write(repo.root, "docs/note.md", "a note\n")
    commit(repo.root, "docs only")
    repo.main_moves(main_lands("1.0.1"))
    code, out = repo.run("--apply", script=script)
    expect(code == 0 and repo.version() == "1.0.1", f"exit {code}", out)


def case_landed_branch_is_left_alone(repo, script):
    lane_with_bump(repo)
    sh(repo.root, "git", "push", "-q", "origin", "lane:main")
    repo.main_moves(lambda root: write(root, "docs/note.md", "later\n"))
    before = repo.state()
    code, out = repo.run("--apply", script=script)
    expect(code == 0 and "main already has everything" in out, f"exit {code}", out)
    expect(repo.state() == before, "a landed branch was moved", out)


def case_rules_are_regenerated(repo, script):
    lane_with_fragment(repo)
    write(repo.root, ".crew/codemap/crew.md", "a newer map\n")
    commit(repo.root, "map changed, rules forgotten")
    code, out = repo.run("--apply", script=script)
    expect(code == 0 and "a newer map" in read(repo.root, ".claude/rules/crew.md"), f"exit {code}", out)


def case_failing_check_stops(repo, script):
    lane_with_fragment(repo)
    write(repo.root, "FAIL-MARKETPLACE", "")
    commit(repo.root, "planted")
    before = repo.state()
    code, out = repo.run("--apply", script=script)
    expect(code == 1 and "problem: planted" in out, f"exit {code}", out)
    expect(repo.state() == before, "a failed check still moved the branch", out)


def case_refuses_dirty_main_and_detached(repo, script):
    write(repo.root, "stray.txt", "x")
    expect(repo.run(script=script)[0] == 2, "a dirty tree was accepted")
    os.unlink(os.path.join(repo.root, "stray.txt"))
    sh(repo.root, "git", "checkout", "-q", "main")
    expect(repo.run(script=script)[0] == 2, "main was accepted")
    sh(repo.root, "git", "checkout", "-q", "--detach")
    expect(repo.run(script=script)[0] == 2, "a detached HEAD was accepted")


def case_checkout_switched_mid_run_is_refused(repo, script):
    # The stand-in checker switches the real checkout to main while the run is under way.
    lane_with_fragment(repo)
    write(repo.root, "SWITCH-CHECKOUT", repo.root)
    commit(repo.root, "planted")
    lane = repo.state()[0]
    local_main = sh(repo.root, "git", "rev-parse", "main")
    code, out = repo.run("--apply", script=script)
    expect(code == 2 and "nothing was moved" in out, f"exit {code}", out)
    expect(sh(repo.root, "git", "rev-parse", "main") == local_main, "local main was moved", out)
    expect(sh(repo.root, "git", "rev-parse", "lane") == lane, "the branch was moved", out)


def case_branch_behind_its_remote_is_refused(repo, script):
    lane_with_fragment(repo)
    sh(repo.root, "git", "push", "-q", "origin", "lane")
    sh(repo.root, "git", "reset", "-q", "--hard", "HEAD~1")
    before = repo.state()
    for flags in ((), ("--apply",)):
        code, out = repo.run(*flags, script=script)
        expect(code == 2 and "origin/lane" in out and "behind" in out, f"exit {code}", out)
    expect(repo.state() == before, "a refused run changed the repository", out)


def case_hook_written_files_are_not_committed(repo, script):
    lane_with_fragment(repo)
    repo.main_moves(main_lands("1.0.1"))
    ran = os.path.join(repo.tmp, "ran").replace("\\", "/")
    for name, body in (("post-commit", f"echo x >>'{ran}'\necho x >post-commit-wrote.txt\n"),
                       ("post-checkout", f"echo x >>'{ran}'\necho x >post-checkout-wrote.txt\n"),
                       ("prepare-commit-msg", "echo x >message-hook-wrote.txt\n")):
        path = os.path.join(repo.root, ".git", "hooks", name)
        write(repo.root, path, "#!/bin/sh\n" + body)
        os.chmod(path, 0o755)
    code, out = repo.run("--apply", script=script)
    expect(code == 0, f"exit {code}", out)
    tracked = sh(repo.root, "git", "ls-files")
    expect("wrote.txt" not in tracked, "a file a hook wrote was committed", tracked)
    expect(not os.path.exists(ran), "a post-commit or post-checkout hook ran", out)


CASES = {name[5:]: fn for name, fn in list(globals().items()) if name.startswith("case_")}


def run_all(script=SCRIPT, only=None, quiet=False):
    failed = []
    for name, case in CASES.items():
        if only and name not in only:
            continue
        # Read-only object files on Windows: ignore what cannot be removed.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                case(Repo(tmp), script)
            except (AssertionError, RuntimeError, OSError, ValueError, StopIteration) as exc:
                failed.append(name)
                if not quiet:
                    print(f"FAIL {name}: {exc}")
                continue
        if not quiet:
            print(f"ok   {name}")
    return failed


MUTATIONS = (
    ("ignore-held-numbers", "while number in held:", "while False:",
     "number_held_by_another_pr_is_skipped"),
    ("take-main-for-any-conflict", "return None  # a real conflict", "return theirs",
     "real_conflict_stops"),
)


def sabotage():
    """Each mutation of the script must turn its named case red."""
    source = read(SCRIPTS, "land-prep.py")
    for label, old, new, case in MUTATIONS:
        if source.count(old) != 1:
            print(f"FAIL sabotage {label}: {old!r} is in the script {source.count(old)} times, expected 1")
            return False
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            for name in ("check-changelog.py", "sync-updates.py", "next-free-version.py"):
                shutil.copy(os.path.join(SCRIPTS, name), tmp)
            write(tmp, "land-prep.py", source.replace(old, new))
            if run_all(os.path.join(tmp, "land-prep.py"), only={case}, quiet=True) != [case]:
                print(f"SABOTAGE NOT DETECTED: {label} left {case} green")
                return False
        print(f"ok   sabotage {label}: {case} went red")
    return True


def main():
    failed = run_all(only=set(sys.argv[1:]))
    if failed:
        print(f"{len(failed)} case(s) failed: {', '.join(failed)}")
        return 1
    if not sys.argv[1:] and not sabotage():
        return 1
    print("all cases passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
