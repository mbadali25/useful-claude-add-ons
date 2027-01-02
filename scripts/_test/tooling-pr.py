#!/usr/bin/env python3
"""Sabotage suite for scripts/check-tooling-pr.py -- tooling PRs land alone.

Every case in `CASES` builds a throwaway git repository in a temp directory, with
a fake `refs/remotes/origin/main`, and runs the checker's `check(root)` against
it. The `path_cases` hand `judge()` a list of paths and need no repository.
Nothing touches this repository's own files or refs.

The must-block cases are what the rule exists for: a change to crew's
review/gate harness that also carries feature work. The must-allow cases keep
it honest: the harness with its own tests and docs, a branch that touches no
harness path, and a lane that merged main (whose feature files are main's,
not the lane's). A missing `origin/main` must say TOOL MISSING and exit 77 --
"nothing to compare against" is not "nothing changed" (T-0087).

Run: python3 scripts/_test/tooling-pr.py
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(os.path.dirname(HERE), "check-tooling-pr.py")


def load_checker():
    spec = importlib.util.spec_from_file_location("check_tooling_pr", TARGET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(root: str, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL).stdout.strip()


def write(root: str, rel: str, text: str = "x\n") -> None:
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def commit(root: str, paths: list[str], message: str) -> None:
    for rel in paths:
        write(root, rel, f"{message}\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


def repo(tmp: str, origin: bool = True) -> str:
    """A repo on `main` with one seed commit, origin/main at it, and a lane
    branch checked out."""
    root = os.path.join(tmp, "repo")
    os.makedirs(root)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "core.autocrlf", "false")
    commit(root, ["README.md"], "seed")
    if origin:
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(root, "checkout", "-qb", "lane")
    return root


HARNESS_FILE = "plugin/crew/hooks/scripts/review_ledger.py"


def case_harness_feature(tmp: str) -> str:
    root = repo(tmp)
    commit(root, [HARNESS_FILE, "plugin/obsidian-vault/x.py"], "harness plus feature")
    return root


def case_harness_crew_feature(tmp: str) -> str:
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/review_run.py",
                  "plugin/crew/hooks/scripts/crew_tracker.py"], "harness plus crew feature")
    return root


def case_harness_uncommitted_feature(tmp: str) -> str:
    root = repo(tmp)
    commit(root, [HARNESS_FILE], "harness")
    write(root, "skills/x/SKILL.md")
    return root


def case_harness_tests_docs(tmp: str) -> str:
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/review_verdict.py", "plugin/crew/tests/test_x.py",
                  "plugin/crew/README.md", "CHANGELOG.md", "plugin/PLUGINS.md",
                  ".crew/codemap/crew.md"], "harness with tests and docs")
    return root


def case_harness_budgets(tmp: str) -> str:
    """BUDGETS.md's line-count claim moves with every crew .md edit (owner,
    2026-09-28), so a harness change that edits a command file carries it."""
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/review_verdict.py", "plugin/crew/commands/review.md",
                  "plugin/crew/BUDGETS.md"], "harness with its budget re-measure")
    return root


def case_feature_only(tmp: str) -> str:
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/crew_tracker.py"], "feature only")
    return root


def case_merged_main(tmp: str) -> str:
    """The lane changes the harness and merges main, which had gained a
    feature file; main then moves again. Neither feature file is the lane's."""
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/review_run.py"], "lane harness change")
    git(root, "checkout", "-q", "main")
    commit(root, ["plugin/gizmoduck/y.py"], "main feature")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(root, "checkout", "-q", "lane")
    git(root, "merge", "-q", "--no-ff", "--no-edit", "refs/remotes/origin/main")
    git(root, "checkout", "-q", "main")
    commit(root, ["plugin/gizmoduck/z.py"], "main moves again")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(root, "checkout", "-q", "lane")
    return root


def case_table_copy(tmp: str) -> str:
    """The crate's copy of the table moves with crew_hook.py: both are harness."""
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/crew_hook.py", NEW_CRATE + "src/table.rs"], "a table change")
    return root


def case_table_copy_and_feature(tmp: str) -> str:
    """The Rust table is harness itself, so feature work does not ride with it."""
    root = repo(tmp)
    commit(root, [NEW_CRATE + "src/table.rs", FEATURE], "table copy, feature")
    return root


# CLDDEV-404: the Rust hook crate, before and after its move into the plugin.
OLD_CRATE = "rust/crew-hook/"
NEW_CRATE = "plugin/crew/hooks/native/crew-hook/"
CRATE_FILES = (".cargo/config.toml", ".gitattributes", "Cargo.lock", "Cargo.toml", "report.py",
               "rust-toolchain.toml", "rustfmt.toml", "src/main.rs", "src/payload.rs", "src/table.rs")
WORKFLOW = ".github/workflows/rust-hook.yml"
PARITY = "scripts/_test/rust-hook-parity.py"
FEATURE = "skills/x/SKILL.md"
# What the move edits beside the ten files: three harness paths, then what may ride along.
MOVE_EDITS = ("scripts/check-tooling-pr.py", WORKFLOW, PARITY, ".crew/verify.json", "scripts/_test/tooling-pr.py",
              "plugin/crew/tests/test_rust_crate_place.py", "docs/crew/rust-dispatcher.md", "CHANGELOG.md",
              "plugin/crew/.claude-plugin/plugin.json")
# Both sides of ten renames, plus the three harness paths of MOVE_EDITS.
MOVED_OK = "OK - 23 harness"


def moved(tmp: str, how: str = "commit", source: str = OLD_CRATE, dest: str = NEW_CRATE,
          renames: bool = True) -> str:
    """A lane that moves the crate from `source`, where origin/main has it, to `dest`.

    `how`: `commit`, `stage` or `worktree` (old files deleted, new ones untracked)."""
    root = repo(tmp)
    git(root, "checkout", "-q", "main")
    for name in CRATE_FILES:
        write(root, source + name, "".join(f"{name} line {n}\n" for n in range(20)))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "the crate")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(root, "checkout", "-q", "lane")
    git(root, "merge", "-q", "--ff-only", "main")
    git(root, "config", "diff.renames", "true" if renames else "false")
    git(root, "config", "status.renames", "true" if renames else "false")
    for name in CRATE_FILES:
        os.makedirs(os.path.dirname(os.path.join(root, dest + name)), exist_ok=True)
        os.replace(os.path.join(root, source + name), os.path.join(root, dest + name))
    for rel in MOVE_EDITS:
        write(root, rel, "moved\n")
    if how != "worktree":
        git(root, "add", "-A")
    if how == "commit":
        git(root, "commit", "-qm", "move the crate")
    return root


def _kinds(root: str, *args: str) -> set[str]:
    """The first letter of each status git reports, to prove a fixture has the shape it claims."""
    return {line[:1] for line in git(root, "diff", "--name-status", *args).splitlines()}


def case_move_committed(tmp: str) -> str:
    root = moved(tmp)
    assert "R" in _kinds(root, "origin/main...HEAD") and "D" not in _kinds(root, "origin/main...HEAD")
    return root


def case_move_and_feature(tmp: str) -> str:
    root = moved(tmp)
    commit(root, [FEATURE], "feature")
    return root


def case_move_as_delete_and_add(tmp: str) -> str:
    root = moved(tmp, renames=False)
    assert _kinds(root, "origin/main...HEAD") == {"A", "D"}
    return root


def case_move_staged(tmp: str) -> str:
    root = moved(tmp, "stage")
    assert "R" in _kinds(root, "--cached") and not _kinds(root, "origin/main...HEAD")
    return root


def case_move_worktree_only(tmp: str) -> str:
    root = moved(tmp, "worktree")
    assert _kinds(root) == {"D"} and not _kinds(root, "--cached")
    return root


def case_move_rolled_back(tmp: str) -> str:
    """The rollback docs/crew/rust-dispatcher.md describes: the files go back, HARNESS stays."""
    return moved(tmp, source=NEW_CRATE, dest=OLD_CRATE)


def _harness_with(tmp: str, other: str, message: str = "harness plus other") -> str:
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/review_verdict.py", other], message)
    return root


def case_harness_autopilot_feature(tmp: str) -> str:
    """A new subcommand in a seam consumer, undeclared: file level cannot tell
    it from a seam edit, so it blocks."""
    return _harness_with(tmp, "plugin/crew/hooks/scripts/crew_autopilot.py")


def case_harness_status_undeclared(tmp: str) -> str:
    return _harness_with(tmp, "plugin/crew/hooks/scripts/crew_status.py")


def case_harness_implement_prompt(tmp: str) -> str:
    return _harness_with(tmp, "plugin/crew/commands/implement.md")


def case_harness_agent_prompt(tmp: str) -> str:
    return _harness_with(tmp, "plugin/crew/agents/developer.md")


def case_harness_other_eval(tmp: str) -> str:
    return _harness_with(tmp, "plugin/crew/evals/pm-does-not-write-code/prompt.md")


def case_declared_non_seam(tmp: str) -> str:
    """A trailer cannot admit a file outside SEAM."""
    return _harness_with(tmp, "plugin/crew/hooks/scripts/crew_tracker.py",
                         "harness\n\nTooling-seam: plugin/crew/hooks/scripts/crew_tracker.py")


def case_harness_declared_seam(tmp: str) -> str:
    root = repo(tmp)
    commit(root, [HARNESS_FILE, "plugin/crew/hooks/scripts/crew_status.py",
                  "plugin/crew/commands/status.md"],
           "harness with its status consumer\n\n"
           "Tooling-seam: plugin/crew/hooks/scripts/crew_status.py\n"
           "Tooling-seam: plugin/crew/commands/status.md")
    write(root, "plugin/crew/hooks/scripts/crew_status.py", "edited after the declaration\n")
    return root


def case_harness_optin_autopilot_undeclared(tmp: str) -> str:
    """L-0724: the moved command is a seam at its new path too, so it needs the trailer."""
    return _harness_with(tmp, "plugin/crew-autopilot/commands/autopilot.md")


def case_harness_optin_autopilot_declared(tmp: str) -> str:
    return _harness_with(tmp, "plugin/crew-autopilot/commands/autopilot.md",
                         "harness\n\nTooling-seam: plugin/crew-autopilot/commands/autopilot.md")


def case_harness_review_prompts(tmp: str) -> str:
    root = repo(tmp)
    commit(root, ["plugin/crew/commands/review.md", "plugin/crew/agents/reviewer.md",
                  "plugin/crew/evals/qa-reviewer-stays-read-only/prompt.md"],
           "the reviewer's prompts are harness")
    return root


def case_worktree_rename(tmp: str) -> str:
    """` R` from `git add -N`: the old path follows as its own field."""
    root = os.path.join(tmp, "repo")
    os.makedirs(root)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "core.autocrlf", "false")
    commit(root, ["README.md", "a/feature.py"], "seed with a feature file long enough")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(root, "checkout", "-qb", "lane")
    commit(root, [HARNESS_FILE], "harness")
    os.makedirs(os.path.join(root, "b"))
    os.replace(os.path.join(root, "a", "feature.py"), os.path.join(root, "b", "feature.py"))
    git(root, "add", "-N", "b/feature.py")
    return root


def case_harness_root_readme(tmp: str) -> str:
    """Root README.md's "What's new" is generated from CHANGELOG.md (L-1518),
    so a harness change that adds a CHANGELOG entry carries it."""
    root = repo(tmp)
    commit(root, [HARNESS_FILE, "CHANGELOG.md", "README.md"], "harness with its README line")
    return root


def case_harness_shell_suite(tmp: str) -> str:
    """The hooks' shell/python regression suites live beside the scripts and are tests like any other."""
    root = repo(tmp)
    commit(root, [HARNESS_FILE, "plugin/crew/hooks/scripts/_test/test_flavour_guard.py"], "harness with its suite")
    return root


def case_harness_standards_exports(tmp: str) -> str:
    """The standards exports carry the crew version, so a harness change that bumps it regenerates them."""
    root = repo(tmp)
    commit(root, [HARNESS_FILE, "AGENTS.md", "REVIEW.md", ".cursor/BUGBOT.md"], "harness with its re-stamped exports")
    return root


def case_harness_readme_and_feature(tmp: str) -> str:
    """The README entry admits only itself: a feature file beside it still blocks."""
    root = repo(tmp)
    commit(root, [HARNESS_FILE, "README.md", "skills/x/SKILL.md"], "harness, README, feature")
    return root


def case_harness_nested_readme(tmp: str) -> str:
    """Only the root README is listed: a skill's own README is not docs of the harness."""
    return _harness_with(tmp, "skills/x/README.md")


def case_harness_hooks_registration(tmp: str) -> str:
    """hooks.json and the dispatcher's three files are harness (L-0727), and they ride
    with the claim-carrying docs and the declared crew_instructions.py seam."""
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/hooks.json", "plugin/crew/hooks/scripts/crew_hook.py",
                  "plugin/crew/hooks/scripts/crew-hook.sh", "plugin/crew/hooks/scripts/crew-hook.ps1",
                  "plugin/crew/hooks/scripts/crew_instructions.py", "INSTALLATION.md", "plugin/README.md"],
           "the dispatcher\n\nTooling-seam: plugin/crew/hooks/scripts/crew_instructions.py")
    return root


def case_hooks_json_alone_is_harness(tmp: str) -> str:
    """hooks.json with a feature file: the registration is harness now."""
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/hooks.json", "plugin/crew/hooks/scripts/crew_tracker.py"],
           "hooks.json plus a feature")
    return root


def case_dispatcher_launcher_with_feature(tmp: str) -> str:
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/crew-hook.ps1", "skills/x/SKILL.md"], "launcher plus a feature")
    return root


def case_instructions_undeclared(tmp: str) -> str:
    """crew_instructions.py rides only when a commit declares it."""
    root = repo(tmp)
    commit(root, ["plugin/crew/hooks/scripts/crew_hook.py", "plugin/crew/hooks/scripts/crew_instructions.py"],
           "dispatcher and its renderer, undeclared")
    return root


def case_no_origin(tmp: str) -> str:
    root = repo(tmp, origin=False)
    commit(root, [HARNESS_FILE], "harness")
    return root


# (label, builder, expected exit, text the output must contain)
CASES = [
    ("must-block harness+feature", case_harness_feature, 1, "plugin/obsidian-vault/x.py"),
    ("must-block harness+crew-feature", case_harness_crew_feature, 1,
     "plugin/crew/hooks/scripts/crew_tracker.py"),
    ("must-block harness+uncommitted-feature", case_harness_uncommitted_feature, 1,
     "skills/x/SKILL.md"),
    ("must-allow harness+tests+docs", case_harness_tests_docs, 0, "OK"),
    ("must-allow harness+budgets", case_harness_budgets, 0, "OK"),
    ("must-allow feature-only", case_feature_only, 0, "no harness path changed"),
    ("must-allow merged-main", case_merged_main, 0, "OK"),
    ("must-report no-origin", case_no_origin, 77, "TOOL MISSING"),
    ("must-block harness+autopilot-feature", case_harness_autopilot_feature, 1,
     "  plugin/crew/hooks/scripts/crew_autopilot.py"),
    ("must-block harness+status-undeclared", case_harness_status_undeclared, 1,
     "  plugin/crew/hooks/scripts/crew_status.py"),
    ("must-block harness+implement-prompt", case_harness_implement_prompt, 1,
     "  plugin/crew/commands/implement.md"),
    ("must-block harness+agent-prompt", case_harness_agent_prompt, 1,
     "  plugin/crew/agents/developer.md"),
    ("must-block harness+other-eval", case_harness_other_eval, 1,
     "  plugin/crew/evals/pm-does-not-write-code/prompt.md"),
    ("must-block declared-non-seam", case_declared_non_seam, 1,
     "  plugin/crew/hooks/scripts/crew_tracker.py"),
    ("must-block worktree-rename", case_worktree_rename, 1, "\n  a/feature.py"),
    ("must-allow harness+declared-seam", case_harness_declared_seam, 0, "OK"),
    ("must-block harness+optin-autopilot-undeclared", case_harness_optin_autopilot_undeclared, 1,
     "  plugin/crew-autopilot/commands/autopilot.md"),
    ("must-allow harness+optin-autopilot-declared-seam", case_harness_optin_autopilot_declared, 0, "OK"),
    ("must-allow harness+review-prompts", case_harness_review_prompts, 0, "OK"),
    ("must-allow harness+root-readme", case_harness_root_readme, 0, "OK"),
    ("must-allow harness+standards-exports", case_harness_standards_exports, 0, "OK"),
    ("must-allow harness+hooks-shell-suite", case_harness_shell_suite, 0, "OK"),
    ("must-block harness+readme+feature", case_harness_readme_and_feature, 1,
     "  skills/x/SKILL.md"),
    ("must-block harness+nested-readme", case_harness_nested_readme, 1, "  skills/x/README.md"),
    ("must-allow hooks-registration+claim-docs+declared-seam", case_harness_hooks_registration, 0, "OK"),
    ("must-block hooks.json+feature", case_hooks_json_alone_is_harness, 1,
     "  plugin/crew/hooks/scripts/crew_tracker.py"),
    ("must-block launcher+feature", case_dispatcher_launcher_with_feature, 1, "  skills/x/SKILL.md"),
    ("must-block dispatcher+undeclared-crew_instructions", case_instructions_undeclared, 1,
     "  plugin/crew/hooks/scripts/crew_instructions.py"),
    ("must-allow dispatcher+rust-table-copy", case_table_copy, 0, "OK - 2 harness"),
    ("must-block rust-table-copy+feature", case_table_copy_and_feature, 1, "  skills/x/SKILL.md"),
    ("must-allow crate-move committed", case_move_committed, 0, MOVED_OK),
    ("must-block crate-move+feature", case_move_and_feature, 1, "  " + FEATURE),
    ("must-allow crate-move as delete and add", case_move_as_delete_and_add, 0, MOVED_OK),
    ("must-allow crate-move staged", case_move_staged, 0, MOVED_OK),
    ("must-allow crate-move worktree only", case_move_worktree_only, 0, MOVED_OK),
    ("must-allow crate-move rolled back", case_move_rolled_back, 0, MOVED_OK),
]


def _crate(place: str) -> list[str]:
    return [place + name for name in CRATE_FILES]


def path_cases(checker) -> list[tuple[str, list[str], tuple[str, ...], list[str] | None]]:
    """(label, changed paths, HARNESS to judge by, paths that must be refused; None: not a harness change).

    CLDDEV-404. These need no repository: only which list a path is in decides them."""
    now = checker.HARNESS
    temporary = OLD_CRATE + "**"
    before = tuple(g for g in now if g not in (temporary, "plugin/crew/hooks/native/**", WORKFLOW, PARITY)
                   ) + (OLD_CRATE + "src/table.rs",)
    move = _crate(OLD_CRATE) + _crate(NEW_CRATE) + list(MOVE_EDITS)
    cases = []
    matcher = "plugin/crew/hooks/scripts/verify_match.py"
    scripts = "plugin/crew/hooks/scripts/"
    receipt = scripts + "ci_receipt.py"
    pattern = scripts + "verify_gate*.py"
    port = [scripts + name for name in ("verify_gate.py", "verify_gate_output.py", "verify_gate_base.py",
                                        "verify_gate_lock.py", "verify_gate_run.py", "verify_gate_receipt.py",
                                        "verify_gateway.py")]
    revert = ["scripts/check-tooling-pr.py", receipt]
    cases.append(("gate port rollback, HARNESS kept", revert, now, []))
    cases.append(("gate port plain revert", revert, tuple(g for g in now if g not in (pattern, receipt)), [receipt]))
    for path in (scripts + "verify_gateway.sh", scripts + "verify-gate.py", scripts + "xverify_gate.py",
                 "plugin/crew/hooks/verify_gate.py"):
        cases.append((f"look-alike {path}", [HARNESS_FILE, path], now, [path]))
    # A deletion still appears in changed_paths when the matcher goes back into the gate.
    rollback = ["plugin/crew/hooks/scripts/verify-gate.sh", matcher, ".crew/verify.json",
                "plugin/crew/tests/sabotage.py"]
    for path in (_crate(NEW_CRATE) + _crate(OLD_CRATE)
                 + ["plugin/crew/hooks/native/build.py", WORKFLOW, PARITY, matcher, receipt] + port):
        cases.append((f"{path} alone", [path], now, []))
        cases.append((f"{path} + feature", [path, FEATURE], now, [FEATURE]))
    cases += [
        ("matcher rollback, HARNESS kept", rollback, now, []),
        ("matcher rollback, HARNESS restored too", rollback, tuple(g for g in now if g != matcher), [matcher]),
        ("old table + crew_hook.py", [OLD_CRATE + "src/table.rs", "plugin/crew/hooks/scripts/crew_hook.py"], now, []),
        ("feature files only", [FEATURE, "plugin/gizmoduck/y.py"], now, None),
        ("crate move, old place not harness", move, tuple(g for g in now if g != temporary), _crate(OLD_CRATE)),
        ("crate move, new place not harness", move,
         tuple(g for g in now if g != "plugin/crew/hooks/native/**"), _crate(NEW_CRATE)),
        # The checker does not judge a half-done move; plugin/crew/tests/test_rust_crate_place.py does.
        ("partial crate move", _crate(NEW_CRATE) + _crate(OLD_CRATE)[:-1], now, []),
        ("plain revert, HARNESS restored too", move, before,
         _crate(NEW_CRATE) + [p for p in _crate(OLD_CRATE) if not p.endswith("table.rs")] + [WORKFLOW, PARITY]),
    ]
    for path in ("plugin/crew/hooks/native-x/a.rs", "rust/other/a.rs", "rust/crew-hook2/a.rs",
                 ".github/workflows/rust-hook2.yml", "scripts/_test/rust-hook-parity2.py",
                 "plugin/obsidian-vault/hooks/native/a.rs", "scripts/gate-runner.py",
                 "scripts/install-prerequisites.sh", "scripts/install-prerequisites.ps1", ".gitignore",
                 "scripts/_test/installer-requirements.py", "plugin/crew/hooks/scripts/verify_match2.py",
                 "plugin/crew/hooks/scripts/verify_match.sh"):
        cases.append((f"look-alike {path}", [HARNESS_FILE, path], now, [path]))
    return cases


def run_path_cases(checker) -> tuple[int, int]:
    passed = failed = 0
    real = checker.HARNESS
    for label, paths, harness, refused in path_cases(checker):
        checker.HARNESS = harness
        try:
            code, lines = checker.judge(sorted(paths), set())
        finally:
            checker.HARNESS = real
        if refused is None:
            good = (code, lines) == (0, ["tooling-pr: no harness path changed"])
        elif refused:
            good = code == 1 and sorted(lines[1:]) == sorted(f"  {p}" for p in refused)
        else:
            # The verification map rides along without counting as a harness path.
            count = len(paths) - paths.count(".crew/verify.json")
            good = code == 0 and f"OK - {count} harness" in lines[0]
        passed, failed = passed + good, failed + (not good)
        print(f"  {'ok  ' if good else 'FAIL'} paths: {label}")
        if not good:
            print(f"       expected refused={refused}, got {code}:")
            for line in lines:
                print(f"       | {line}")
    return passed, failed


def main() -> int:
    checker = load_checker()
    passed, failed = run_path_cases(checker)
    for label, builder, want_code, want_text in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            root = builder(tmp)
            code, lines = checker.check(root)
        text = "\n".join(lines)
        if code == want_code and want_text in text:
            passed += 1
            print(f"  ok   {label}")
        else:
            failed += 1
            print(f"  FAIL {label}")
            print(f"       expected exit {want_code} with {want_text!r}, got {code}:")
            for line in lines:
                print(f"       | {line}")
    print(f"\ntooling-pr: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
