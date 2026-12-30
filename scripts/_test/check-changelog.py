#!/usr/bin/env python3
"""Suite for scripts/check-changelog.py: must-fail and must-pass cases.

Every case builds a throwaway git repo in a temp directory (origin/main is a
local ref there) and runs the real checker against it with --root. Nothing
touches this repository's files. Six mutations at the end prove the suite
can go red. Accepting every entry and ignoring intermediate versions must
each fail at least one case. Two cover the changelog.d/ fragments (CLDDEV-161):
ignoring what is wrong with one, and ignoring the ones left behind.

Each case runs with GITHUB_BASE_REF cleared unless the case sets it, so the
result does not depend on the caller (a CI run of a stacked PR exports it).
Leaking the variable proves the isolation matters. The drop-order-rule
mutation disables ordering checks and must fail exactly the two misplaced-entry cases.

Run: python3 scripts/_test/check-changelog.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(os.path.dirname(HERE), "check-changelog.py")


def load():
    spec = importlib.util.spec_from_file_location("check_changelog", TARGET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sh(cwd, *args):
    done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"{args} -> {done.returncode}\n{done.stderr}")
    return done.stdout.strip()


def write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path) or root, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def market(root, crew, other="1.0.0"):
    write(root, ".claude-plugin/marketplace.json", json.dumps({"plugins": [
        {"name": "crew", "source": "./plugin/crew", "version": crew},
        {"name": "other", "source": "./plugin/other", "version": other}]}, indent=2))


HEAD = "# Changelog\n\n## [Unreleased]\n\n"
OLD = "### Fixed - crew 1.3.0: the first entry\n\n- **Summary.** old.\n"


def log(*, ledger="", entries=""):
    """A changelog: the pre-### block (ledger), then new entries, then history."""
    return HEAD + ledger + ("\n" if ledger else "") + entries + OLD


def commit(root, message):
    sh(root, "git", "add", "-A")
    sh(root, "git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
       "--no-gpg-sign", "-m", message)


def repo(tmp):
    """main at crew 1.3.0, origin/main pointing at it, a branch checked out."""
    sh(tmp, "git", "init", "-q", "-b", "main")
    market(tmp, "1.3.0")
    write(tmp, "CHANGELOG.md", log())
    commit(tmp, "base")
    sh(tmp, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    sh(tmp, "git", "checkout", "-q", "-b", "lane")
    return tmp


@contextlib.contextmanager
def isolated_env(overrides=None):
    """GITHUB_BASE_REF is removed for the case, then `overrides` applied; restored after."""
    saved = os.environ.pop("GITHUB_BASE_REF", None)
    try:
        os.environ.update(overrides or {})
        yield
    finally:
        os.environ.pop("GITHUB_BASE_REF", None)
        if saved is not None:
            os.environ["GITHUB_BASE_REF"] = saved


def run(module, root):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = module.main(["--root", root])
    return code, err.getvalue()


def bump(tmp, version, changelog, message=None):
    market(tmp, version)
    write(tmp, "CHANGELOG.md", changelog)
    commit(tmp, message or f"crew {version}")


def cases(module):
    """(label, expected exit code, expected text or None, env or None, builder) rows."""
    rows = []

    def case(label, code, text=None, env=None):
        def deco(fn):
            rows.append((label, code, text, env, fn))
            return fn
        return deco

    @case("PASS no version set by the branch", 0)
    def _(tmp):
        write(tmp, "x.txt", "x")
        commit(tmp, "unrelated")

    @case("PASS bump with an entry heading", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="### Fixed - crew 1.3.1: a fix\n\n- **Summary.** s.\n\n"))

    @case("PASS bump with a backticked heading", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="### Fixed - `crew` 1.3.1: a fix\n\n- **Summary.** s.\n\n"))

    @case("PASS re-bump only line with a reason", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(ledger="- crew 1.3.1: re-bump only - no change from 1.3.0's content\n"))

    @case("PASS history is never asked to backfill (1.3.0 stays, 9.9.9 never mentioned)", 0)
    def _(tmp):
        write(tmp, "CHANGELOG.md", log())  # unchanged; old versions have no extra entries
        write(tmp, "y.txt", "y")
        commit(tmp, "unrelated")

    @case("PASS every intermediate version covered", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(ledger="- crew 1.3.1: re-bump only - first\n"))
        bump(tmp, "1.3.2", log(ledger="- crew 1.3.1: re-bump only - first\n"
                                      "- crew 1.3.2: re-bump only - second\n"))

    @case("PASS a version set only by a merge commit, covered", 0)
    def _(tmp):
        sh(tmp, "git", "checkout", "-q", "-b", "side")
        write(tmp, "side.txt", "s")
        commit(tmp, "side work")
        sh(tmp, "git", "checkout", "-q", "lane")
        write(tmp, "lane.txt", "l")
        commit(tmp, "lane work")
        sh(tmp, "git", "-c", "user.email=t@t", "-c", "user.name=t", "merge", "-q", "--no-ff",
           "--no-commit", "--no-gpg-sign", "side")
        market(tmp, "1.3.4")
        write(tmp, "CHANGELOG.md", log(ledger="- crew 1.3.4: re-bump only - follows the merge\n"))
        commit(tmp, "Merge side; crew 1.3.4")

    @case("PASS a new entry in the marketplace with its heading", 0)
    def _(tmp):
        with open(os.path.join(tmp, ".claude-plugin/marketplace.json"), encoding="utf-8") as fh:
            data = json.loads(fh.read())
        data["plugins"].append({"name": "fresh", "source": "./plugin/fresh", "version": "0.1.0"})
        write(tmp, ".claude-plugin/marketplace.json", json.dumps(data))
        write(tmp, "CHANGELOG.md", log(entries="### Added - fresh 0.1.0: a new plugin\n\n- s\n\n"))
        commit(tmp, "add fresh")

    previous = "### Fixed - crew 1.3.1: main fix\n"
    current = "### Fixed - crew 1.3.2: lane fix\n"
    misplaced = ("ORDER: crew 1.3.2 (line 6) sits below crew 1.3.1 (line 5); "
                 "move its entry above every older crew entry")

    def advance_main(tmp, version="1.3.1", entries=previous):
        sh(tmp, "git", "checkout", "-q", "main")
        bump(tmp, version, log(entries=entries))
        sh(tmp, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
        sh(tmp, "git", "checkout", "-q", "lane")
        sh(tmp, "git", "merge", "-q", "--ff-only", "main")

    @case("FAIL new entry below an older main entry", 1, misplaced)
    def _(tmp):
        advance_main(tmp)
        bump(tmp, "1.3.2", log(entries=previous + current))

    @case("FAIL multi-plugin entry below an older main entry", 1, misplaced)
    def _(tmp):
        advance_main(tmp)
        bump(tmp, "1.3.2", log(entries=previous + "### Fixed - crew 1.3.2 and other 1.0.1: x\n"))

    @case("PASS new entry above an older main entry", 0)
    def _(tmp):
        advance_main(tmp)
        bump(tmp, "1.3.2", log(entries=current + previous))

    @case("PASS inversion already on main", 0)
    def _(tmp):
        history = "### Fixed - crew 1.2.9: x\n### Fixed - crew 1.2.10: y\n"
        advance_main(tmp, "1.3.0", history)
        bump(tmp, "1.3.1", log(entries=previous + history))

    @case("PASS HEAD has only a re-number line", 0)
    def _(tmp):
        advance_main(tmp)
        bump(tmp, "1.3.2", log(ledger="- crew 1.3.2: re-bump only - follows main\n",
                               entries=previous))

    @case("PASS another plugin interleaves crew entries", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(entries=previous + "### Fixed - other 1.0.0: x\n"))

    @case("PASS title mentions an older version", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="### Fixed - crew 1.3.1: undo what crew 1.2.9 did\n"))

    @case("PASS fenced example above the entry", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="```\n### Fixed - crew 1.0.0: x\n```\n" + previous))

    @case("FAIL bump with no CHANGELOG entry", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log())

    @case("FAIL a replaced intermediate version has no entry", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log())
        bump(tmp, "1.3.2", log(ledger="- crew 1.3.2: re-bump only - second\n"))

    @case("FAIL 1.3.1 does not cover 1.3.10 (prefix of a longer number)", 1, "crew 1.3.10")
    def _(tmp):
        bump(tmp, "1.3.10", log(entries="### Fixed - crew 1.3.1: older\n\n- s\n\n"))

    @case("FAIL a re-bump line with no reason", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log(ledger="- crew 1.3.1: re-bump only\n"))

    rebump = "- crew 1.3.1: re-bump only - 1.3.2 carries the change\n"

    # CLDDEV-399: git merges another lane's entry above a lane's re-number line.
    @case("PASS a re-bump line a merge left under a later entry in Unreleased", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="### Fixed - other 1.0.0: x\n\n- s\n\n" + rebump + "\n"))

    @case("PASS a re-bump line at the very end of Unreleased", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log() + "\n" + rebump)

    @case("FAIL a re-bump line below an entry in a released section", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log() + "\n## [1.0.0]\n\n### Fixed - other 0.9.0: x\n\n" + rebump)

    @case("PASS a re-bump line in the top block of a released section", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log() + "\n## [1.0.0]\n\n" + rebump)

    @case("FAIL a re-bump line outside any release section", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log() + "\n## Notes\n\n" + rebump)

    @case("FAIL a fenced re-bump line under an entry in Unreleased", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log() + "\n```\n" + rebump + "```\n")

    @case("FAIL a mention in a bullet is not an entry", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="### Fixed - crew 1.3.2: other\n\n- follows crew 1.3.1 here\n\n"))

    @case("FAIL the entry names another plugin", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="### Fixed - other 1.3.1: not crew\n\n- s\n\n"))

    @case("FAIL a line inside a fenced block is not an entry", 1, "crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log(entries="```\n### Fixed - crew 1.3.1: example\n```\n\n"))

    @case("FAIL a new marketplace entry with no CHANGELOG line", 1, "fresh 0.1.0")
    def _(tmp):
        data = {"plugins": [{"name": "fresh", "source": "./plugin/fresh", "version": "0.1.0"}]}
        write(tmp, ".claude-plugin/marketplace.json", json.dumps(data))
        commit(tmp, "add fresh")

    good = "#### Fixed - crew: a lane fix\n\n- **Summary.** s.\n"
    entry = "### Fixed - crew 1.3.1: a fix\n\n- **Summary.** s.\n\n"

    def fragment(tmp, text, name="CLDDEV-1.md"):
        write(tmp, f"changelog.d/{name}", text)
        commit(tmp, f"fragment {name}")

    @case("PASS a lane with a fragment and no version change", 0)
    def _(tmp):
        fragment(tmp, good)

    @case("PASS a fragment with several parts, a backticked name and a fenced heading", 0)
    def _(tmp):
        fragment(tmp, good + "\n```\n### Fixed - crew 1.0.0: an example\n```\n\n##### deep\n\n"
                             "#### Added \u2014 `other`: a thing\n")

    @case("PASS crew is set and assembled while another plugin's fragment waits", 0)
    def _(tmp):
        bump(tmp, "1.3.1", log(entries=entry))
        fragment(tmp, "#### Added - other: a thing\n")

    @case("FAIL a version set with neither an entry nor a fragment", 1, "MISSING: crew 1.3.1")
    def _(tmp):
        bump(tmp, "1.3.1", log())

    @case("FAIL a fragment does not stand in for the entry a version owes", 1, "MISSING: crew 1.3.1")
    def _(tmp):
        write(tmp, "changelog.d/CLDDEV-1.md", good)
        bump(tmp, "1.3.1", log())

    @case("FAIL a fragment left behind beside the version's entry", 1,
          "UNASSEMBLED: this branch sets crew 1.3.1")
    def _(tmp):
        write(tmp, "changelog.d/CLDDEV-1.md", good)
        bump(tmp, "1.3.1", log(entries=entry))

    for label, text, want in (
            ("a version in the part heading", "#### Fixed - crew 1.3.1: x\n", "line 1: `#### Fixed - crew 1.3.1: x`"),
            ("an unknown plugin", "#### Fixed - crw: x\n", "crw is not an entry"),
            ("an unknown kind", "#### Tweaked - crew: x\n", "is not a part heading"),
            ("no title", "#### Fixed - crew:\n", "is not a part heading"),
            ("a ### heading that would split the entry", good + "\n### Fixed - crew: x\n",
             "line 5: `### Fixed - crew: x` is not a part heading"),
            ("a ## heading that would end the section", good + "\n## [1.0.0]\n", "is not a part heading"),
            ("text before the first part", "note\n\n" + good, "text before the first"),
            ("an unclosed code fence", good + "\n```\nx\n", "a code fence is never closed"),
            ("nothing in it", "", "it has no `####` part")):
        case(f"FAIL a fragment with {label}", 1, want)(lambda tmp, text=text: fragment(tmp, text))

    for name in ("notes.md", "clddev-1.md", "CLDDEV-1.txt", "CLDDEV-1/x.md"):
        case(f"FAIL fragment changelog.d/{name} is reported, never skipped", 1, "a fragment is a file named")(
            lambda tmp, name=name: fragment(tmp, good, name))

    @case("UNKNOWN a fragment that is not UTF-8 (exit 77, never a pass)", 77, "could not be read")
    def _(tmp):
        fragment(tmp, good)
        with open(os.path.join(tmp, "changelog.d", "CLDDEV-1.md"), "wb") as fh:
            fh.write(b"#### Fixed - crew: \xff\n")

    def stack(tmp):
        """crew 1.3.1 on the lane with no entry, then a ref for it, then 1.3.2 with an entry."""
        market(tmp, "1.3.1")
        commit(tmp, "crew 1.3.1, no entry (the stacked base)")
        sh(tmp, "git", "update-ref", "refs/remotes/origin/feat/stacked-base", "HEAD")
        bump(tmp, "1.3.2", log(entries="### Fixed - crew 1.3.2: on the stack\n\n- s\n\n"))

    case("PASS stacked on a non-main base: GITHUB_BASE_REF names it", 0,
         env={"GITHUB_BASE_REF": "feat/stacked-base"})(stack)
    case("FAIL the same stack measured from origin/main owes the base's version", 1, "crew 1.3.1")(stack)

    @case("UNKNOWN GITHUB_BASE_REF names a branch with no origin ref (exit 77, never a pass)", 77,
          "not a ref", env={"GITHUB_BASE_REF": "missing/branch"})
    def _(tmp):
        write(tmp, "x.txt", "x")
        commit(tmp, "unrelated")

    @case("UNKNOWN origin/main is not a ref (exit 77, never a pass)", 77, "not a ref")
    def _(tmp):
        sh(tmp, "git", "update-ref", "-d", "refs/remotes/origin/main")

    return rows


def run_all(module, about="", skip=None):
    """Failing labels of the cases whose label contains `about` and not `skip`.

    The mutation runs narrow it: each case builds a git repo, and gate-runner
    stops this suite at 300 s.
    """
    failures = []
    for label, code, text, env, build in cases(module):
        if about not in label or (skip and skip in label):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            repo(tmp)
            build(tmp)
            with isolated_env(env):
                got, err = run(module, tmp)
        ok = got == code and (text is None or text in err)
        print(("ok   " if ok else "FAIL ") + label + ("" if ok else f"  (exit {got}, wanted {code}; {err.strip()})"))
        if not ok:
            failures.append(label)
    return failures


def main():
    module = load()
    failures = run_all(module)
    if failures:
        print(f"{len(failures)} case(s) failed")
        return 1
    # Sabotage: each mutated checker must turn the suite red.
    original = module.covered
    module.covered = lambda *_a, **_k: True
    with contextlib.redirect_stdout(io.StringIO()):
        accept_all = run_all(module, skip="fragment")
    module.covered = original
    original_introduced = module.introduced

    def final_only(root, base):
        found = original_introduced(root, base)
        top = {}
        for (name, version), sha in found.items():
            top[name] = max(top.get(name, (version, sha)), (version, sha),
                            key=lambda p: [int(x) for x in p[0].split(".")])
        return {(n, v): s for n, (v, s) in top.items()}

    module.introduced = final_only
    with contextlib.redirect_stdout(io.StringIO()):
        final_only_failures = run_all(module, skip="fragment")
    module.introduced = original_introduced
    # Third mutation: the variable leaks in and the isolation is a no-op.
    saved_ref = os.environ.get("GITHUB_BASE_REF")
    original_isolated = globals()["isolated_env"]
    try:
        os.environ["GITHUB_BASE_REF"] = "feat/sabotage-not-a-ref"
        globals()["isolated_env"] = lambda *_a, **_k: contextlib.nullcontext()
        with contextlib.redirect_stdout(io.StringIO()):
            leak_failures = run_all(module, "PASS bump")
    finally:
        globals()["isolated_env"] = original_isolated
        if saved_ref is None:
            os.environ.pop("GITHUB_BASE_REF", None)
        else:
            os.environ["GITHUB_BASE_REF"] = saved_ref
    original_order = module.order_problems
    try:
        module.order_problems = lambda *_a, **_k: []
        with contextlib.redirect_stdout(io.StringIO()):
            order_failures = run_all(module, skip="fragment")
    finally:
        module.order_problems = original_order
    original_fragments = module.fragments
    try:
        module.fragments = lambda *a: (*original_fragments(*a)[:2], [])
        with contextlib.redirect_stdout(io.StringIO()):
            malformed_failures = run_all(module, "fragment")
        module.fragments = lambda *a: ([], [], original_fragments(*a)[2])
        with contextlib.redirect_stdout(io.StringIO()):
            leftover_failures = run_all(module, "fragment")
    finally:
        module.fragments = original_fragments
    expected_order = {
        "FAIL new entry below an older main entry",
        "FAIL multi-plugin entry below an older main entry",
    }
    for label, red in (("accept-everything", accept_all), ("ignore-intermediates", final_only_failures),
                       ("leak-base-ref", leak_failures), ("drop-order-rule", order_failures),
                       ("accept-malformed-fragments", malformed_failures),
                       ("ignore-leftover-fragments", leftover_failures)):
        if not red:
            print(f"SABOTAGE NOT DETECTED: the {label} mutation left the suite green")
            return 1
        if label == "drop-order-rule" and set(red) != expected_order:
            print(f"SABOTAGE drop-order-rule: missing {sorted(expected_order.difference(red))}, "
                  f"unexpected {sorted(set(red) - expected_order)}")
            return 1
        print(f"ok   sabotage {label}: {len(red)} case(s) went red")
    print("all cases passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
