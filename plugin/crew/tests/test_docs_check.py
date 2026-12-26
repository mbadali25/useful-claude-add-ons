"""T-0022: `crew_docs_check.py` -- per-document verdicts, read-only.

    python3 -m pytest plugin/crew/tests/test_docs_check.py -q

Every repository is a throwaway git repo under tmp_path with its scope base
recorded at the fixture commit, so the changed set is exactly what each test
writes after it. Nothing touches the real repo or ~/.claude. The command-text
tests at the bottom pin `/crew:docs`, `/crew:implement` step 6 and
`/crew:done`'s docs check.
"""
import json
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_docs_check
import crew_refresh_check
import crew_standards
import scope_base

_ROOT = context._ROOT  # pylint: disable=protected-access
_SCRIPT = os.path.join(_ROOT, "hooks", "scripts", "crew_docs_check.py")
_COMMANDS = os.path.join(_ROOT, "commands")
T = "T-1"
CHANGELOG_HEAD = "# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n\n- first\n"


def _git(root, *args):
    subprocess.run(["git", "-C", str(root)] + list(args), check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)


def _write(root, rel, text):
    path = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _market(*entries):
    return json.dumps({"name": "m", "plugins": [
        {"name": name, "source": f"./plugin/{name}", "version": version}
        for name, version in entries]}, indent=2) + "\n"


def _repo(tmp_path, market=True, changelog=True, security=True, todo=True, branch=None,
          start_version="1.0.0"):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "T")
    _write(root, "README.md", "root readme\n")
    _write(root, "plugin/crew/README.md", "crew readme\n")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 1\n")
    _write(root, "plugin/crew/commands/go.md", "go\n")
    _write(root, "src/lib.py", "y = 1\n")
    if market:
        _write(root, ".claude-plugin/marketplace.json", _market(("crew", start_version)))
    if changelog:
        _write(root, "CHANGELOG.md", CHANGELOG_HEAD)
    if security:
        _write(root, "SECURITY.md", "report to x\n")
    if todo:
        _write(root, "TODO.md", "# TODO\n")
    _write(root, ".gitignore", ".work/\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture")
    if branch:
        _git(root, "checkout", "-q", "-b", branch)
    os.makedirs(os.path.join(str(root), ".work", "tickets", T), exist_ok=True)
    _, status = scope_base.record(str(root), T)
    assert status == "recorded"
    return root


def _head(root):
    return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()


def _docs_json(root, reasons=None, deferred=None):
    _write(root, f".work/tickets/{T}/docs.json",
           json.dumps({"reasons": reasons or {}, "deferred": deferred or []}))


def _bump(root, version="1.0.1"):
    _write(root, ".claude-plugin/marketplace.json", _market(("crew", version)))


def _changelog(root, entry):
    _write(root, "CHANGELOG.md", CHANGELOG_HEAD.replace(
        "## [Unreleased]\n", f"## [Unreleased]\n\n{entry}\n"))


def _check(root, pending_bump=False):
    if pending_bump:
        return crew_docs_check.ticket_docs(str(root), T, pending_bump=True)
    return crew_docs_check.ticket_docs(str(root), T)


def _verdict(result, doc):
    rows = [d for d in result["documents"] if d["doc"] == doc]
    assert len(rows) == 1, (doc, result)
    return rows[0]["verdict"], rows[0]["reason"]


def _snapshot(root):
    found = {}
    for base, dirs, files in os.walk(str(root)):
        dirs[:] = [d for d in dirs if d != "objects"]
        for name in files:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                found[path] = handle.read()
    return found


# --- CHANGELOG: mechanical, never waived --------------------------------------

def test_changed_plugin_without_changelog_is_missing(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)

    got = _check(root)

    assert got["status"] == "missing"
    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.1)")
    assert verdict == "MISSING" and "`crew` 1.0.1" in reason


def test_changelog_reason_does_not_waive(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _docs_json(root, reasons={"CHANGELOG.md": "internal only",
                              "CHANGELOG.md (crew 1.0.1)": "internal only"})

    got = _check(root)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.1)")[0]) == ("missing", "MISSING")


@pytest.mark.parametrize("entry", [
    "### Fixed - `crew` 1.0.1: app counts to two",
    "### Fixed — crew 1.0.1: app counts to two",
], ids=["backticked", "bare-name-before-version"])
def test_changelog_entry_names_version_is_updated(tmp_path, entry):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _changelog(root, entry)

    got = _check(root)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.1)")[0]) == ("ok", "updated")


@pytest.mark.parametrize("entry", [
    "### Fixed - `crew` 1.0.0: names the old version",
    "### Fixed - crew, at last 1.0.1: a bare name not right before the version",
    "### Fixed - crewmate 1.0.1: another word that starts with the name",
    "### Fixed - `crew` 1.0.10: a longer version is not this one",
    "### Fixed - `crew` 1.0.1.1: a dotted extension is not this one",
    "### Fixed - `crew` 1.0.1-rc.1: a prerelease is not this one",
    "### Fixed - `crew` 1.0.1+build5: build metadata is not this one",
    "### Fixed - `crew` 1.0.1_2: an underscored suffix is not this one",
], ids=["old-version", "bare-name-apart", "bare-name-prefix", "prefix-version", "dotted-suffix", "prerelease",
        "build", "underscore"])
def test_changelog_entry_that_does_not_name_this_version_is_missing(tmp_path, entry):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _changelog(root, entry)

    assert _verdict(_check(root), "CHANGELOG.md (crew 1.0.1)")[0] == "MISSING"


def test_changelog_line_outside_unreleased_does_not_count(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _write(root, "CHANGELOG.md", CHANGELOG_HEAD + "\n- `crew` 1.0.1: filed under 0.1.0\n")

    assert _verdict(_check(root), "CHANGELOG.md (crew 1.0.1)")[0] == "MISSING"


def test_release_paths_only_needs_no_changelog(tmp_path):
    root = _repo(tmp_path)
    _bump(root)
    _write(root, "TODO.md", "# TODO\n- later\n")
    _write(root, "plugin/crew/.claude-plugin/plugin.json", '{"version": "1.0.1"}\n')
    _write(root, "plugin/crew/BUDGETS.md", "budgets\n")
    _write(root, ".work/tickets/T-1/notes.md", "scratch\n")

    got = _check(root)

    assert (got["status"], _verdict(got, "CHANGELOG.md")) == (
        "ok", ("not needed", "no marketplace entry's source changed"))


def test_release_paths_are_t0008s_list():
    assert crew_docs_check.RELEASE_PATHS is crew_refresh_check.RELEASE_BOOKKEEPING


def test_change_outside_every_entry_needs_no_changelog(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")

    assert _verdict(_check(root), "CHANGELOG.md")[0] == "not needed"


def test_no_marketplace_changelog_is_judgement(tmp_path):
    root = _repo(tmp_path, market=False)
    _write(root, "src/lib.py", "y = 2\n")

    assert _verdict(_check(root), "CHANGELOG.md")[0] == "MISSING"
    _docs_json(root, reasons={"CHANGELOG.md": "refactor, nothing observable"})
    assert _verdict(_check(root), "CHANGELOG.md") == (
        "not needed", "refactor, nothing observable")


def test_no_changelog_is_not_applicable(tmp_path):
    root = _repo(tmp_path, changelog=False)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    assert _verdict(_check(root), "CHANGELOG.md")[0] == "not applicable"


# --- the version bump: owed at land, checked strictly by /crew:done ------------
#
# Owner decision 2026-12-01 ("Pre-landing mode"). REPO-03 puts the bump on the land
# branch after review, so before review a changed plugin still declares the version of
# the range's start. `--pending-bump` (the pre-review call) reports that CHANGELOG row
# as `pending at land` -- only when the version is KNOWN to be unchanged; anything it
# cannot tell, and every other row, still blocks. The default (/crew:done) is strict
# and also refuses changed content whose version did not move. These cases build on a
# feature branch: like check-marketplace.py, the flag is ignored on branch main. (So do
# the CHANGELOG cases above that bump: on the integration branch a bump cannot be told
# to be the ticket's, review 1 F1, and reads `unknown`.)

def test_pending_bump_unchanged_version_is_pending_at_land(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root, pending_bump=True)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.0)")
    assert (got["status"], verdict) == ("ok", "pending at land"), got
    assert "1.0.0 is unchanged" in reason and "/crew:done" in reason
    assert crew_docs_check.exit_code(got) == 0


def test_pending_bump_ignores_an_old_version_line(tmp_path):
    # The old-version line neither satisfies nor is needed: the row stays pending.
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _changelog(root, "- `crew` 1.0.0: app counts to two")

    assert _verdict(_check(root, pending_bump=True), "CHANGELOG.md (crew 1.0.0)")[0] == (
        "pending at land")


def test_strict_unchanged_version_is_missing_and_names_the_bump(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.0)")
    assert (got["status"], verdict) == ("missing", "MISSING")
    assert "1.0.0 is unchanged" in reason and "no version bump" in reason


def test_strict_old_version_line_without_a_bump_is_missing(tmp_path):
    # The hole the decision closes: a line naming the unchanged version used to read
    # `updated`, so a forgotten bump passed both runs.
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _changelog(root, "- `crew` 1.0.0: app counts to two")

    got = _check(root)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0]) == ("missing", "MISSING")


def test_pending_bump_with_a_bumped_version_still_needs_its_line(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)

    got = _check(root, pending_bump=True)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.1)")[0]) == ("missing", "MISSING")
    _changelog(root, "- `crew` 1.0.1: app counts to two")
    assert _verdict(_check(root, pending_bump=True), "CHANGELOG.md (crew 1.0.1)")[0] == "updated"


def test_pending_bump_a_new_entry_is_not_pending(tmp_path):
    # Absent at the range's start: its version is new, not "unchanged".
    root = _repo(tmp_path, branch="feature")
    _write(root, ".claude-plugin/marketplace.json", _market(("crew", "1.0.0"), ("new", "0.1.0")))
    _write(root, "plugin/new/app.py", "z = 1\n")

    got = _check(root, pending_bump=True)

    assert (got["status"], _verdict(got, "CHANGELOG.md (new 0.1.0)")[0]) == ("missing", "MISSING")


def test_pending_bump_without_a_version_is_not_pending(tmp_path):
    root = _repo(tmp_path)
    # Empty at both ends: "" == "" must not read as a version known to be unchanged.
    _write(root, ".claude-plugin/marketplace.json", _market(("crew", "")))
    _git(root, "commit", "-qam", "no version")
    _git(root, "checkout", "-q", "-b", "feature")
    assert scope_base.record(str(root), "T-3")[1] in ("recorded", "recorded-fallback")
    assert scope_base.resolve(str(root), "T-3")[0] == _head(root)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = crew_docs_check.ticket_docs(str(root), "T-3", pending_bump=True)

    assert _verdict(got, "CHANGELOG.md (crew (no version))")[0] == "MISSING"
    assert crew_docs_check.exit_code(got) == 1


def _marketplace_unreadable_at_base(monkeypatch):
    real = crew_docs_check._git_bytes  # pylint: disable=protected-access

    def failing(top, *args):
        if args and args[0] in ("ls-tree", "cat-file") and any(
                str(a).endswith("marketplace.json") for a in args):
            return None
        return real(top, *args)
    monkeypatch.setattr(crew_docs_check, "_git_bytes", failing)


def test_pending_bump_start_version_unreadable_is_unknown(tmp_path, monkeypatch):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _marketplace_unreadable_at_base(monkeypatch)

    got = _check(root, pending_bump=True)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0]) == ("unknown", "unknown")
    assert crew_docs_check.exit_code(got) == 1


def test_pending_bump_start_marketplace_corrupt_is_unknown(tmp_path):
    root = _repo(tmp_path)
    _write(root, ".claude-plugin/marketplace.json", "{not json\n")
    _git(root, "commit", "-qam", "corrupt marketplace")
    _git(root, "checkout", "-q", "-b", "feature")
    scope_base.record(str(root), "T-3")
    assert scope_base.resolve(str(root), "T-3")[0] == _head(root)
    _write(root, ".claude-plugin/marketplace.json", _market(("crew", "1.0.0")))
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = crew_docs_check.ticket_docs(str(root), "T-3", pending_bump=True)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0]) == ("unknown", "unknown")


def test_strict_start_version_unreadable_is_unknown(tmp_path, monkeypatch):
    # Whether the version moved cannot be told: never `updated`, even with a line.
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: app counts to two")
    _marketplace_unreadable_at_base(monkeypatch)

    got = _check(root)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.1)")[0]) == ("unknown", "unknown")


@pytest.mark.parametrize("trigger,doc", [
    ("plugin/crew/commands/go.md", "plugin/crew/README.md"),
    ("plugin/crew/hooks/scripts/scope_guard.py", "SECURITY.md"),
], ids=["readme", "security"])
def test_pending_bump_other_rows_still_block(tmp_path, trigger, doc):
    root = _repo(tmp_path, branch="feature")
    _write(root, trigger, "changed\n")

    got = _check(root, pending_bump=True)

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "pending at land"
    assert (got["status"], _verdict(got, doc)[0]) == ("missing", "MISSING")
    assert crew_docs_check.exit_code(got) == 1


def test_pending_bump_deferral_missing_from_todo_still_blocks(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _docs_json(root, deferred=[_DEFER])

    got = _check(root, pending_bump=True)

    assert (got["status"], _verdict(got, "TODO.md")[0]) == ("missing", "MISSING")


def test_pending_bump_no_scope_base_still_unknown(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = crew_docs_check.ticket_docs(str(root), "T-2", pending_bump=True)

    assert got["status"] == "unknown" and crew_docs_check.exit_code(got) == 1


def test_pending_bump_is_ignored_on_main(tmp_path):
    root = _repo(tmp_path)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root, pending_bump=True)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0]) == ("missing", "MISSING")
    assert "--pending-bump is ignored on the integration branch main" in got["reason"]


def test_pending_bump_on_a_detached_head_is_strict(tmp_path):
    # Review 1, F2: a detached HEAD is not `main`, but own_changes cannot tell the
    # ticket's range there (merged_main cannot), so the range is not KNOWN to be
    # pre-landing and the flag waives nothing.
    root = _repo(tmp_path, branch="feature")
    _git(root, "checkout", "-q", "--detach")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root, pending_bump=True)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.0)")
    assert verdict == "MISSING", got
    assert "no version bump" in reason


def test_pending_bump_when_the_branch_cannot_be_told_is_strict(tmp_path, monkeypatch):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    monkeypatch.setattr(crew_docs_check, "_head_ref", lambda _top: None)

    got = _check(root, pending_bump=True)

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "MISSING"
    assert "could not tell which branch HEAD is on" in got["reason"]


def test_pending_bump_on_main_is_ignored_when_a_tag_is_also_named_main(tmp_path):
    # Review 1, F4 (P6): `rev-parse --abbrev-ref HEAD` prints `heads/main` here; the
    # full ref from `symbolic-ref` does not change its spelling.
    root = _repo(tmp_path)
    _git(root, "tag", "main")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root, pending_bump=True)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0]) == ("missing", "MISSING")
    assert "--pending-bump is ignored on the integration branch main" in got["reason"]


def test_pending_bump_is_ignored_on_an_integration_branch_not_called_main(tmp_path):
    # Review 1, F4 (P7): the integration branch is scope_base.base_branch's, as
    # merged_main reads it.
    root = _repo(tmp_path)
    _git(root, "branch", "-m", "main", "master")
    _write(root, ".crew/config.json", '{"tickets": {"baseBranch": "master"}}\n')
    assert scope_base.base_branch(str(root)) == ("master", None)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root, pending_bump=True)

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "MISSING", got
    assert "--pending-bump is ignored on the integration branch master" in got["reason"]


def test_a_bump_made_on_the_integration_branch_is_unknown(tmp_path):
    # Review 1, F1: on the integration branch every commit since the base counts as the
    # ticket's, so a bump there may be another landing's; it is never `updated`.
    root = _repo(tmp_path)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: app counts to two")

    got = _check(root)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.1)")
    assert verdict == "unknown", got
    assert "could not tell whether this ticket made the bump" in reason
    assert crew_docs_check.exit_code(got) == 1


@pytest.mark.parametrize("version,verdict,why", [
    ("1.0.0 ", "unknown", "not a plain semantic version"),
    ("v1.0.0", "unknown", "not a plain semantic version"),
    ("1.0", "unknown", "not a plain semantic version"),
    ("0.9.0", "MISSING", "not higher than"),
    ("1.0.0-rc.1", "MISSING", "not higher than"),
    ("1.0.1", "updated", "names `crew` 1.0.1"),
    ("1.1.0-rc.1", "updated", "names `crew` 1.1.0-rc.1"),
    ("1.0.0+b", "MISSING", "not higher than"),
    ("1.0.0.1", "unknown", "not a plain semantic version"),
    ("1.0.01", "unknown", "not a plain semantic version"),
    ("01.0.1", "unknown", "not a plain semantic version"),
], ids=["trailing-space", "v-prefix", "two-part", "downgrade", "pre-release-below", "patch",
        "pre-release-above", "build-metadata-only", "four-part", "leading-zero-patch",
        "leading-zero-major"])
@pytest.mark.parametrize("pending_bump", [False, True], ids=["strict", "flag"])
def test_a_moved_version_must_be_a_strictly_higher_semver(tmp_path, version, verdict, why,
                                                         pending_bump):
    # Review 1, F5 (P8): "moved" means strictly higher, not merely different; a
    # garbled version cannot be compared (`unknown`), a lower one is no bump.
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root, version)
    _changelog(root, f"- `crew` {version}: app counts to two")

    got = _check(root, pending_bump=pending_bump)

    row = [d for d in got["documents"] if d["doc"].startswith("CHANGELOG.md (crew")]
    assert len(row) == 1 and (row[0]["verdict"], why in row[0]["reason"]) == (verdict, True), got


def test_semver_precedence_follows_semver_2_0_0():
    # Review 2, N6: the spec's own chain, so a pre-release compares by identifier (numeric
    # identifiers numerically and below alphanumeric ones, a shorter set below a longer
    # one), a release outranks its pre-releases, and build metadata is ignored.
    chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
             "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.0.1", "1.1.0", "2.0.0", "10.0.0"]
    # pylint: disable=protected-access
    keys = [crew_docs_check._semver_key(v) for v in chain]
    assert None not in keys
    assert keys == sorted(keys) and len(set(keys)) == len(keys)
    assert crew_docs_check._semver_key("1.0.0+a") == crew_docs_check._semver_key("1.0.0+b")
    for text in ("1.0.0.1", "01.0.0", "1.00.0", "1.0", "v1.0.0", " 1.0.0", "1.0.0-", ""):
        assert crew_docs_check._semver_key(text) is None, text


@pytest.mark.parametrize("start,version,verdict", [
    ("1.0.0-rc.2", "1.0.0-rc.10", "updated"),
    ("1.0.0-rc.2", "1.0.0-rc.1", "MISSING"),
    ("1.0.0-rc.2", "1.0.0", "updated"),
    ("1.0.0-rc.2", "1.0.0-rc.2+b", "MISSING"),
    ("1.0", "1.0.1", "unknown"),
    ("2026.12.01", "2026.12.02", "unknown"),
    ("v1.0.0", "1.0.1", "unknown"),
], ids=["numeric-identifiers", "lower-identifier", "release-above-pre", "build-only",
        "start-two-part", "start-calver", "start-v-prefix"])
def test_the_start_version_is_compared_too(tmp_path, start, version, verdict):
    # Review 2, N6: a start that is not plain semver is `unknown` (never compared), and a
    # pre-release start orders by semver precedence.
    root = _repo(tmp_path, branch="feature", start_version=start)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root, version)
    _changelog(root, f"- `crew` {version}: app counts to two")

    got = _check(root)

    row = [d for d in got["documents"] if d["doc"].startswith("CHANGELOG.md (crew")]
    assert len(row) == 1 and row[0]["verdict"] == verdict, got
    if verdict == "unknown":
        assert "plain semver" in row[0]["reason"], row


def test_a_bump_when_the_branch_cannot_be_told_is_unknown(tmp_path, monkeypatch):
    # Review 2, N6: `_unattributed`'s could-not-tell branch with a bump (the only earlier
    # could-not-tell test had none). Both modes.
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: app counts to two")
    monkeypatch.setattr(crew_docs_check, "_head_ref", lambda _top: None)

    for pending_bump in (False, True):
        got = _check(root, pending_bump=pending_bump)

        verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.1)")
        assert verdict == "unknown", got
        assert "could not tell which branch HEAD is on" in reason, reason
        # Review 3, R4: git failing is not a config problem; the row says so.
        assert "could not tell why; check that git runs in this work tree" in reason, reason
        assert "tickets.baseBranch" not in reason, reason


def test_on_the_integration_branch_the_row_gives_that_remedy_first(tmp_path):
    # Review 3, R3: HEAD on the integration branch, spelled `refs/heads/<x>`. merged_main
    # reads that spelling as the branch itself (CLDDEV-168), so the range is told and
    # whether it landed is not. The remedy is D1's.
    root = _repo(tmp_path)
    _git(root, "branch", "-m", "main", "master")
    _write(root, ".crew/config.json", '{"tickets": {"baseBranch": "refs/heads/master"}}\n')
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: app counts to two")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "land on master")
    base = scope_base.resolve(str(root), T)[0]
    own = crew_refresh_check.own_changes(str(root), base, T)
    assert (own["told"], own["landed"]) == (True, None), own

    got = _check(root)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.1)")
    assert verdict == "unknown", got
    assert "cannot be closed on the integration branch" in reason, reason
    assert "BEFORE landing" not in reason, reason


@pytest.mark.parametrize("own,on_ref,where,says", [
    ({"told": False, "landed": None,
      "note": "every path since the base is judged - unknown: tickets.baseBranch 'nosuch' "
              "names no commit here (tried origin/nosuch, nosuch); nothing dropped"},
     None, "could not tell the integration branch: tickets.baseBranch 'nosuch' names no "
           "commit here (tried origin/nosuch, nosuch)",
     "fix tickets.baseBranch in the crew config"),
    ({"told": False, "landed": None,
      "note": "every path since the base is judged - unknown: git merge-base HEAD main gave "
              "no answer; nothing dropped"},
     False, "", "could not tell why git found no merge-base; check the clone is not shallow"),
    ({"told": False, "landed": None,
      "note": "every path since the base is judged - could not tell: git could not read HEAD"},
     False, "", "could not tell why; check that git runs in this work tree"),
    ({"told": True, "landed": None, "note": ""}, None,
     "could not tell which branch the integration ref 'main' names",
     "spell tickets.baseBranch as refs/heads/<branch> or <remote>/<branch>"),
], ids=["misconfigured-base-branch", "no-merge-base", "git-failing", "unresolvable-ref"])
def test_a_cause_outside_d1_to_d4_says_what_to_check(own, on_ref, where, says):
    # Review 3, R4: a misconfigured tickets.baseBranch, a shallow clone, git failing and an
    # integration ref git cannot resolve to a branch each name their own check, not a
    # D-remedy and not the bare note.
    got = crew_docs_check._unattributed(own, on_ref, where)  # pylint: disable=protected-access

    assert says in got, got
    assert "BEFORE landing" not in got and "check out the ticket branch" not in got, got


def test_unattributed_reports_the_integration_branch_before_an_untold_range():
    # Review 3, R3, as a unit: both causes hold; D1's remedy wins.
    got = crew_docs_check._unattributed(  # pylint: disable=protected-access
        {"told": False, "landed": True, "note": "x"}, True, "the integration branch master")

    assert "cannot be closed on the integration branch" in got, got
    assert "BEFORE landing" not in got, got


def test_a_feature_branch_is_not_on_an_integration_ref_git_finds_ambiguous(tmp_path):
    # Review 3, R1: a tag also named `main` makes the default ref `main` ambiguous. On a
    # feature branch, whether it is the integration branch cannot be told, so the flag
    # waives nothing.
    root = _repo(tmp_path, branch="feature")
    _git(root, "tag", "main")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root, pending_bump=True)

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "MISSING", got
    assert "could not tell which branch the integration ref 'main' names" in got["reason"], got


def _remote_repo(tmp_path, remote, local, value):
    """A repo whose integration branch `local` also exists as `<remote>/<local>`, named in
    `tickets.baseBranch` as `value`; HEAD is on `local`."""
    root = _repo(tmp_path)
    _git(root, "branch", local)
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(root, "remote", "add", remote, str(bare))
    _git(root, "push", "-q", remote, local)
    _write(root, ".crew/config.json", json.dumps({"tickets": {"baseBranch": value}}) + "\n")
    assert scope_base.base_branch(str(root))[0] == (value if "/" in value else f"{remote}/{local}")
    _git(root, "checkout", "-q", local)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    return root


_REMOTE_SPELLINGS = [
    ("origin", "develop", "develop"),
    ("upstream", "develop", "upstream/develop"),
    ("origin", "develop", "remotes/origin/develop"),
    ("upstream", "develop", "refs/remotes/upstream/develop"),
    ("fork/up", "develop", "fork/up/develop"),
    ("fork/up", "develop", "remotes/fork/up/develop"),
    ("fork/up", "develop", "refs/remotes/fork/up/develop"),
]
_REMOTE_IDS = ["origin-remote", "upstream-remote", "remotes-prefix", "full-remote-ref",
               "slash-remote", "slash-remote-remotes-prefix", "slash-remote-full-ref"]


@pytest.mark.parametrize("remote,local,value", _REMOTE_SPELLINGS, ids=_REMOTE_IDS)
def test_the_flag_is_ignored_on_a_remote_spelled_integration_branch(tmp_path, remote, local,
                                                                    value):
    # Review 2, N4/N6: `origin/<x>` loses its remote (the removeprefix mutation) and so
    # does any other remote's `<remote>/<x>`. Review 3, R1: `remotes/<r>/<x>` and a remote
    # whose name contains `/` too.
    root = _remote_repo(tmp_path, remote, local, value)

    got = _check(root, pending_bump=True)

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "MISSING", got
    assert "--pending-bump is ignored on the integration branch develop" in got["reason"], got


@pytest.mark.parametrize("remote,local,value", _REMOTE_SPELLINGS, ids=_REMOTE_IDS)
@pytest.mark.parametrize("pending_bump", [False, True], ids=["strict", "flag"])
def test_another_landings_bump_on_the_integration_branch_is_not_credited(tmp_path, remote,
                                                                        local, value,
                                                                        pending_bump):
    # Review 3, R1 (review 1's F1 world): HEAD on the local integration branch, its remote
    # ref not moved past the ticket's base, and another landing's bump and CHANGELOG line
    # committed there since. Whatever the spelling of tickets.baseBranch, that bump is
    # never this ticket's: `unknown`, never `updated`.
    root = _remote_repo(tmp_path, remote, local, value)
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: another landing")
    _git(root, "add", ".claude-plugin/marketplace.json", "CHANGELOG.md")
    _git(root, "commit", "-q", "-m", "another landing")
    base = scope_base.resolve(str(root), T)[0]

    got = _check(root, pending_bump=pending_bump)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.1)")
    assert verdict == "unknown", got
    assert "cannot be closed on the integration branch" in reason, reason
    assert crew_docs_check.exit_code(got) == 1
    assert crew_refresh_check.own_changes(str(root), base, T)["landed"] is None


def test_the_flag_is_ignored_when_the_integration_ref_is_a_full_head_ref(tmp_path):
    root = _repo(tmp_path)
    _git(root, "branch", "-m", "main", "master")
    _write(root, ".crew/config.json", '{"tickets": {"baseBranch": "refs/heads/master"}}\n')
    assert scope_base.base_branch(str(root)) == ("refs/heads/master", None)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    got = _check(root, pending_bump=True)

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "MISSING", got
    assert "--pending-bump is ignored on the integration branch master" in got["reason"], got


def test_integration_branch_names_cover_every_spelling(tmp_path):
    # Review 3, R1: the ref is resolved by git (`rev-parse --symbolic-full-name`) and the
    # remote stripped by `git remote`'s own names, so no spelling is split by guesswork.
    root = _repo(tmp_path)
    _git(root, "branch", "develop")
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    for remote in ("origin", "upstream", "fork/up"):
        _git(root, "remote", "add", remote, str(bare))
        _git(root, "push", "-q", remote, "main", "develop")
    _git(root, "tag", "v1")
    top = str(root)

    def names(ref):
        return crew_refresh_check.integration_branch_names(top, ref)

    assert names("main") == ["main"]
    assert names("refs/heads/main") == ["main"]
    for spelling in ("origin/develop", "remotes/origin/develop", "refs/remotes/origin/develop",
                     "upstream/develop", "refs/remotes/upstream/develop", "fork/up/develop",
                     "remotes/fork/up/develop", "refs/remotes/fork/up/develop"):
        assert names(spelling) == ["develop"], spelling
    assert names("origin/main") == ["main"]
    assert names("") == [] and names(None) == []
    # Could not tell: no such ref, a tag, a bare commit, a name git finds ambiguous,
    # and a remote-tracking ref two remotes' names both prefix.
    assert names("nosuch/develop") is None
    assert names("v1") is None
    assert names(_head(root)) is None
    _git(root, "tag", "main")
    assert names("main") is None
    assert names("refs/heads/main") == ["main"]
    # `git remote add` refuses a name prefixing another's, but config can still hold one.
    _git(root, "config", "remote.fork.url", str(bare))
    listed = subprocess.run(["git", "-C", str(root), "remote"], check=True, capture_output=True,
                            text=True, stdin=subprocess.DEVNULL).stdout.split()
    assert "fork" in listed and "fork/up" in listed, listed
    assert names("refs/remotes/fork/up/develop") is None
    assert names("refs/remotes/upstream/develop") == ["develop"]


def test_integration_branch_names_is_none_when_git_remote_fails(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(root, "remote", "add", "origin", str(bare))
    _git(root, "push", "-q", "origin", "main")
    real = crew_refresh_check.git_out

    def blind(top, *args):
        return None if args[:1] == ("remote",) else real(top, *args)

    monkeypatch.setattr(crew_refresh_check, "git_out", blind)

    assert crew_refresh_check.integration_branch_names(str(root), "origin/main") is None
    assert crew_refresh_check.integration_branch_names(str(root), "main") == ["main"]


def test_no_integration_ref_names_the_fix(tmp_path):
    # Review 2, D3: a `master` repo with no origin/HEAD has no integration ref; the row
    # says to set tickets.baseBranch.
    root = _repo(tmp_path)
    _git(root, "branch", "-m", "main", "master")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: app counts to two")
    assert scope_base.base_branch(str(root)) == (None, None)

    got = _check(root)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.1)")
    assert verdict == "unknown", got
    assert "set tickets.baseBranch" in reason, reason


_SHIPPED_TEXT = ("commands/implement.md", "commands/docs.md", "commands/done.md",
                 "skills/crew-docs/SKILL.md", "README.md", "hooks/scripts/crew_docs_check.py",
                 "hooks/scripts/crew_autopilot_docs.py")


@pytest.mark.parametrize("rel", _SHIPPED_TEXT)
def test_shipped_text_names_no_rule_of_this_repository(rel):
    # Review 1, F6: crew ships to other repositories; REPO-03 exists only in this one.
    with open(os.path.join(_ROOT, *rel.split("/")), encoding="utf-8") as handle:
        assert "REPO-03" not in handle.read(), rel


def test_runtime_rows_name_no_rule_of_this_repository(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    for pending_bump in (False, True):
        got = _check(root, pending_bump=pending_bump)
        assert "REPO-03" not in json.dumps(got), got


# --- CHANGELOG: a changelog.d/ fragment while the version is unchanged (CLDDEV-161) ---

_PART = "#### Fixed - crew: app counts to two\n\n- **Summary.** Two.\n"


def _fragment_lane(root, text=_PART, name="LANE-7.md"):
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _write(root, f"changelog.d/{name}", text)


@pytest.mark.parametrize("text", [_PART, _PART.replace("- crew:", "\u2014 `crew`:")],
                         ids=["bare", "backticked"])
def test_a_fragment_counts_while_the_version_is_unchanged(tmp_path, text):
    root = _repo(tmp_path, branch="feature")
    _fragment_lane(root, text)

    got = _check(root)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew 1.0.0)")
    assert (got["status"], verdict) == ("ok", "updated") and "changelog.d/LANE-7.md" in reason


@pytest.mark.parametrize("pending_bump", [False, True], ids=["strict", "pending-bump"])
def test_a_fragment_counts_for_a_versionless_entry(tmp_path, pending_bump):
    # Start and end versions are equal because both are empty.
    root = _repo(tmp_path, branch="feature", start_version="")
    _fragment_lane(root)

    got = _check(root, pending_bump=pending_bump)

    verdict, reason = _verdict(got, "CHANGELOG.md (crew (no version))")
    assert (got["status"], verdict) == ("ok", "updated") and "changelog.d/LANE-7.md" in reason, got


def test_an_unassembled_fragment_does_not_count_after_landing(tmp_path):
    root = _repo(tmp_path)
    _git(root, "branch", "-m", "main", "master")
    _write(root, ".crew/config.json", '{"tickets": {"baseBranch": "refs/heads/master"}}\n')
    _fragment_lane(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "land on master")
    # A close branch: on master itself whether it landed is not told (CLDDEV-168).
    _git(root, "checkout", "-q", "-b", "close")
    base = scope_base.resolve(str(root), T)[0]
    assert crew_refresh_check.own_changes(str(root), base, T)["landed"] is True

    verdict, reason = _verdict(_check(root), "CHANGELOG.md (crew 1.0.0)")

    assert verdict == "MISSING" and "no version bump" in reason, reason


@pytest.mark.parametrize("layout", ["tag-shares-the-name", "unlisted-remote"])
def test_an_unassembled_fragment_does_not_count_on_a_close_branch(tmp_path, layout):
    # CLDDEV-168: which branch the ref names cannot be told here, but it is not `close`,
    # so the lane still reads as landed and its fragment is still not enough.
    root = _repo(tmp_path)
    _git(root, "branch", "-m", "main", "master")
    value = "master" if layout == "tag-shares-the-name" else "gone/master"
    _write(root, ".crew/config.json", json.dumps({"tickets": {"baseBranch": value}}) + "\n")
    _fragment_lane(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "land on master")
    if layout == "tag-shares-the-name":
        _git(root, "tag", "master")
    else:
        _git(root, "update-ref", "refs/remotes/gone/master", "HEAD")
    _git(root, "checkout", "-q", "-b", "close")
    base = scope_base.resolve(str(root), T)[0]
    assert crew_refresh_check.own_changes(str(root), base, T)["landed"] is True

    verdict, reason = _verdict(_check(root), "CHANGELOG.md (crew 1.0.0)")

    assert verdict == "MISSING" and "no version bump" in reason, reason


def test_a_fragment_does_not_cover_a_version_the_ticket_sets(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _fragment_lane(root)
    _bump(root)

    verdict, reason = _verdict(_check(root), "CHANGELOG.md (crew 1.0.1)")

    assert verdict == "MISSING" and "must be assembled" in reason
    _changelog(root, "### Fixed - crew 1.0.1 - batch: LANE-7")
    assert _verdict(_check(root), "CHANGELOG.md (crew 1.0.1)")[0] == "updated"


@pytest.mark.parametrize("text,name", [
    (_PART.replace("crew", "other"), "LANE-7.md"),
    (_PART.replace("crew:", "crew 1.0.0:"), "LANE-7.md"),
    (f"```\n{_PART}```\n", "LANE-7.md"),
    ("- crew: a bullet\n", "LANE-7.md"),
    (_PART, "notes.md"),
], ids=["another-plugin", "versioned-heading", "fenced", "no-part-heading", "not-a-ticket-file"])
def test_a_fragment_that_does_not_name_the_plugin_is_missing(tmp_path, text, name):
    root = _repo(tmp_path, branch="feature")
    _fragment_lane(root, text, name)

    assert _verdict(_check(root), "CHANGELOG.md (crew 1.0.0)")[0] == "MISSING"


def test_a_fragment_from_before_this_ticket_does_not_count(tmp_path):
    root = _repo(tmp_path)
    _write(root, "changelog.d/LANE-7.md", _PART)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "another lane")
    scope_base.record(str(root), "T-3")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _write(root, "changelog.d/LANE-7.md", _PART + "- one more bullet\n")

    got = crew_docs_check.ticket_docs(str(root), "T-3")

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "MISSING"


def test_a_fragment_with_the_base_marketplace_corrupt_is_unknown(tmp_path):
    root = _repo(tmp_path)
    _write(root, ".claude-plugin/marketplace.json", "{not json\n")
    _git(root, "commit", "-qam", "corrupt marketplace")
    scope_base.record(str(root), "T-3")
    _write(root, ".claude-plugin/marketplace.json", _market(("crew", "1.0.0")))
    _fragment_lane(root)

    got = crew_docs_check.ticket_docs(str(root), "T-3")

    assert _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0] == "unknown"


# --- README, SECURITY.md, TODO.md: judgement with a reason --------------------

def _readme_trigger(root):
    _write(root, "plugin/crew/commands/go.md", "go faster\n")
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: go is faster")


def test_readme_trigger_without_reason_missing(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _readme_trigger(root)

    got = _check(root)

    assert (got["status"], _verdict(got, "plugin/crew/README.md")[0]) == ("missing", "MISSING")


def test_readme_reason_not_needed(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _readme_trigger(root)
    _docs_json(root, reasons={"plugin/crew/README.md": "wording only"})

    got = _check(root)

    assert (got["status"], _verdict(got, "plugin/crew/README.md")) == (
        "ok", ("not needed", "wording only"))


def test_readme_edited_is_updated(tmp_path):
    root = _repo(tmp_path)
    _readme_trigger(root)
    _write(root, "plugin/crew/README.md", "crew readme, go is faster\n")

    assert _verdict(_check(root), "plugin/crew/README.md")[0] == "updated"


def test_root_readme_when_entry_names_change(tmp_path):
    root = _repo(tmp_path)
    _write(root, ".claude-plugin/marketplace.json", _market(("crew", "1.0.0"), ("new", "0.1.0")))

    assert _verdict(_check(root), "README.md")[0] == "MISSING"


def test_no_readme_trigger_not_needed(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")

    assert _verdict(_check(root), "README.md") == ("not needed", "no README trigger changed")


def test_security_untouched_not_needed(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")

    assert _verdict(_check(root), "SECURITY.md") == (
        "not needed", "no security-relevant path changed")


def test_security_path_without_reason_missing(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/scope_guard.py", "guard = 1\n")
    _bump(root)
    _changelog(root, "- `crew` 1.0.1: a guard")

    got = _check(root)

    assert (got["status"], _verdict(got, "SECURITY.md")[0]) == ("missing", "MISSING")
    _docs_json(root, reasons={"SECURITY.md": "reporting policy unchanged"})
    assert _verdict(_check(root), "SECURITY.md") == ("not needed", "reporting policy unchanged")


_DEFER = {"key": "T-0099", "why": "ADRs are not measured", "unblock": "T-0040 lands"}


def test_deferred_missing_from_todo(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")
    _docs_json(root, deferred=[_DEFER])

    got = _check(root)

    assert (got["status"], _verdict(got, "TODO.md")[0]) == ("missing", "MISSING")
    _write(root, "TODO.md", "# TODO\n- T-0099: measure ADRs. Why: ADRs are not\n"
                            "  measured. Unblock: T-0040 lands.\n")
    assert _verdict(_check(root), "TODO.md")[0] == "updated"


@pytest.mark.parametrize("todo", [
    "# TODO\n- T-00990: ADRs are not measured; T-0040 lands\n",
    "# TODO\n- XT-0099: ADRs are not measured; T-0040 lands\n",
    "# TODO\n- T-0099: measure ADRs\n",
    "# TODO\n- T-0099: ADRs are not measured\n- other: T-0040 lands\n",
    "# TODO\n- T-1000: Notes for T-0099: ADRs are not measured; T-0040 lands\n",
    "# TODO\n## Notes for T-0099: ADRs are not measured; T-0040 lands\n",
    "# TODO\n- T-0099: measure ADRs\n## Other work: ADRs are not measured; T-0040 lands\n",
    "# TODO\n- T-0099: measure ADRs\n+ other: ADRs are not measured; T-0040 lands\n",
    "# TODO\n- T-0099: measure ADRs\n1. other: ADRs are not measured; T-0040 lands\n",
], ids=["longer-id", "prefixed-id", "no-why-or-unblock", "unblock-in-another-entry",
        "inside-another-entry", "heading-not-opening-with-the-key", "next-heading",
        "next-plus-bullet", "next-numbered-item"])
def test_deferred_todo_entry_must_be_its_own_with_why_and_unblock(tmp_path, todo):
    """T-0022 port review r2 FIX: the key as a whole id, and its own entry
    carries the recorded why and unblock."""
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")
    _docs_json(root, deferred=[_DEFER])
    _write(root, "TODO.md", todo)

    assert _verdict(_check(root), "TODO.md")[0] == "MISSING"


def test_nothing_deferred_todo_not_needed(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")

    assert _verdict(_check(root), "TODO.md") == ("not needed", "nothing deferred")


# --- unknown is its own value --------------------------------------------------

def test_no_scope_base_unknown(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")

    got = crew_docs_check.ticket_docs(str(root), "T-2")

    assert (got["status"], "no scope base" in got["reason"]) == ("unknown", True)
    assert crew_docs_check.exit_code(got) == 1


def test_fallback_equal_to_head_on_a_fresh_branch_unknown(tmp_path):
    root = _repo(tmp_path)
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, "src/lib.py", "y = 2\n")

    got = crew_docs_check.ticket_docs(str(root), "T-2")

    assert (got["status"], "hides the change" in got["reason"]) == ("unknown", True)


def test_fallback_base_off_the_default_branch_is_used(tmp_path):
    root = _repo(tmp_path)
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, "src/lib.py", "y = 2\n")
    _git(root, "commit", "-qam", "unrelated subject")

    got = crew_docs_check.ticket_docs(str(root), "T-2")

    assert (got["status"], got["base_source"]) == ("ok", "merge-base")


def test_fallback_with_the_ticket_behind_it_unknown(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")
    _git(root, "commit", "-qam", "T-2: pushed to main before the branch")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, "src/lib.py", "y = 3\n")
    _git(root, "commit", "-qam", "more")

    got = crew_docs_check.ticket_docs(str(root), "T-2")

    assert (got["status"], "may hide T-2's commits" in got["reason"]) == ("unknown", True)


def test_recorded_base_with_the_ticket_behind_it_unknown(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")
    _git(root, "commit", "-qam", "T-2: earlier work already on main")
    scope_base.record(str(root), "T-2")

    got = crew_docs_check.ticket_docs(str(root), "T-2")

    assert (got["status"], "may hide T-2's commits" in got["reason"]) == ("unknown", True)


def test_docs_json_corrupt_unknown(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")
    _write(root, f".work/tickets/{T}/docs.json", "{not json")

    got = _check(root)

    assert (got["status"], got["reason"].startswith("docs.json")) == ("unknown", True)


@pytest.mark.parametrize("body", [
    '[]', '{"reasons": ["x"]}', '{"deferred": [{"why": "x"}]}',
    '{"deferred": [{"key": "T-9"}]}', '{"deferred": [{"key": "T-9", "why": "x"}]}',
    '{"deferred": [{"key": "T-9", "why": " ", "unblock": "y"}]}'],
    ids=["list", "reasons-list", "no-key", "key-only", "no-unblock", "blank-why"])
def test_docs_json_misshapen_unknown(tmp_path, body):
    root = _repo(tmp_path)
    _write(root, f".work/tickets/{T}/docs.json", body)

    assert _check(root)["status"] == "unknown"


# --- git that cannot answer is unknown, never "absent" (review round 1 FIX) --------

def _git_fails_at_base(monkeypatch, commands=("ls-tree", "cat-file")):
    real = crew_docs_check._git_bytes  # pylint: disable=protected-access

    def failing(top, *args):
        if args and args[0] in commands:
            return None
        return real(top, *args)
    monkeypatch.setattr(crew_docs_check, "_git_bytes", failing)


def test_todo_base_unreadable_is_unknown_not_updated(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    _write(root, "TODO.md", "# TODO\n- T-0099: already filed before this ticket\n")
    _git(root, "commit", "-qam", "file T-0099 earlier")
    scope_base.record(str(root), "T-3")
    _write(root, "src/lib.py", "y = 2\n")
    _write(root, ".work/tickets/T-3/docs.json",
           json.dumps({"reasons": {}, "deferred": [{"key": "T-0099", "why": "x", "unblock": "y"}]}))
    _git_fails_at_base(monkeypatch)

    got = crew_docs_check.ticket_docs(str(root), "T-3")

    rows = {d["doc"]: d["verdict"] for d in got["documents"]}
    assert (got["status"], rows["TODO.md"]) == ("unknown", "unknown")


def test_changelog_base_unreadable_is_unknown_not_updated(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _changelog(root, "- `crew` 1.0.0: already released")
    _git_fails_at_base(monkeypatch)

    got = _check(root)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0]) == ("unknown", "unknown")
    assert crew_docs_check.exit_code(got) == 1


def test_changelog_base_listed_but_unreadable_is_unknown(tmp_path, monkeypatch):
    # ls-tree finds the file, cat-file cannot read it: still unknown, never "absent".
    root = _repo(tmp_path)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _changelog(root, "- `crew` 1.0.0: already released")
    _git_fails_at_base(monkeypatch, commands=("cat-file",))

    got = _check(root)

    assert (got["status"], _verdict(got, "CHANGELOG.md (crew 1.0.0)")[0]) == ("unknown", "unknown")


@pytest.mark.parametrize("commands", [("ls-tree", "cat-file"), ("cat-file",)])
def test_readme_base_marketplace_unreadable_is_unknown(tmp_path, monkeypatch, commands):
    # Only the README row reads git here: CHANGELOG has no touched entry, TODO
    # nothing deferred. A None base would read `crew` as an added entry.
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")
    _git_fails_at_base(monkeypatch, commands=commands)

    got = _check(root)

    assert (got["status"], _verdict(got, "README.md")[0]) == ("unknown", "unknown")


def test_readme_base_marketplace_corrupt_is_unknown(tmp_path):
    root = _repo(tmp_path)
    _write(root, ".claude-plugin/marketplace.json", "{not json\n")
    _git(root, "commit", "-qam", "corrupt marketplace")
    scope_base.record(str(root), "T-3")
    _write(root, ".claude-plugin/marketplace.json", _market(("crew", "1.0.0")))

    got = crew_docs_check.ticket_docs(str(root), "T-3")

    rows = {d["doc"]: d["verdict"] for d in got["documents"]}
    assert (got["status"], rows["README.md"]) == ("unknown", "unknown")


@pytest.mark.parametrize("line", [
    "- **T-0099**: ADRs are not measured; T-0040 lands",
    "* `T-0099` ADRs are not measured; T-0040 lands",
    "### T-0099: ADRs are not measured; T-0040 lands"])
def test_deferred_todo_entry_forms_that_count(tmp_path, line):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")
    _docs_json(root, deferred=[_DEFER])
    _write(root, "TODO.md", f"# TODO\n{line}\n")

    assert _verdict(_check(root), "TODO.md")[0] == "updated"


def test_todo_absent_at_base_counts_every_line_added(tmp_path):
    root = _repo(tmp_path, todo=False)
    _write(root, "src/lib.py", "y = 2\n")
    _write(root, "TODO.md", "# TODO\n- T-0099: deferred here; ADRs are not measured; "
                            "T-0040 lands\n")
    _docs_json(root, deferred=[_DEFER])

    assert _verdict(_check(root), "TODO.md")[0] == "updated"


# --- the CLI ---------------------------------------------------------------------

def _cli(root, *extra):
    return subprocess.run([sys.executable, _SCRIPT, "--root", str(root), "--ticket", T, *extra],
                          capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)


def test_cli_prints_one_line_per_document_and_not_measured(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    _bump(root)

    done = _cli(root)

    lines = done.stdout.splitlines()
    assert done.returncode == 1
    assert lines[0].startswith("docs-check T-1: missing - ")
    assert "CHANGELOG.md (crew 1.0.1): MISSING - " in done.stdout
    assert "SECURITY.md: not needed (no security-relevant path changed)" in lines
    assert lines[-1] == "adr, runbooks: not measured"


def test_cli_exit_zero_when_ok_and_two_on_usage(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")

    assert _cli(root).returncode == 0
    assert _cli(root, "--bogus").returncode == 2
    assert "SECURITY_PATHS" in _cli(root, "--explain").stdout


def test_cli_pending_bump_exits_zero_and_prints_pending(tmp_path):
    root = _repo(tmp_path, branch="feature")
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    strict, pending = _cli(root), _cli(root, "--pending-bump")

    assert strict.returncode == 1 and "CHANGELOG.md (crew 1.0.0): MISSING - " in strict.stdout
    assert pending.returncode == 0, pending.stdout
    assert "CHANGELOG.md (crew 1.0.0): pending at land - " in pending.stdout
    assert "--pending-bump" in _cli(root, "--explain").stdout


def test_cli_pending_bump_on_main_exits_one(tmp_path):
    root = _repo(tmp_path)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")

    done = _cli(root, "--pending-bump")

    assert done.returncode == 1 and "pending at land" not in done.stdout
    assert "ignored on the integration branch main" in done.stdout.splitlines()[0]


def test_check_writes_nothing(tmp_path):
    root = _repo(tmp_path)
    _write(root, "plugin/crew/hooks/scripts/app.py", "x = 2\n")
    # Stat-dirty but unchanged: `git diff` would rewrite .git/index here.
    os.utime(os.path.join(str(root), "README.md"), (1, 1))
    _docs_json(root, reasons={"README.md": "x"})
    before = _snapshot(root)

    for extra in ((), ("--json",), ("--explain",)):
        _cli(root, *extra)

    assert _snapshot(root) == before


# --- the commands: /crew:docs records, implement orders, done verifies -----------

def _command(name):
    with open(os.path.join(_COMMANDS, name), encoding="utf-8") as handle:
        return handle.read()


def test_docs_command_records_decisions_and_runs_the_check():
    text = _command("docs.md")
    assert "argument-hint: \"[ticket id] [--audit]\"" in text
    assert ".work/tickets/$1/docs.json" in text
    assert "crew_docs_check.py --root . --ticket $1" in text


def test_implement_orders_docs_check_before_refresh_and_review():
    text = _command("implement.md")
    step6 = text[text.index("## 6."):text.index("## 7.")]
    marks = ["/crew:docs $1", "crew_docs_check.py", "crew_refresh_check.py",
             "**Then, last, `/crew:review $1`**"]
    at = [step6.find(mark) for mark in marks]
    assert -1 not in at and at == sorted(at), dict(zip(marks, at))


def test_pre_review_calls_pass_pending_bump_and_done_does_not():
    implement = _command("implement.md")
    step6 = implement[implement.index("## 6."):implement.index("## 7.")]
    assert "crew_docs_check.py --root . --ticket $1 --pending-bump" in step6
    assert "crew_docs_check.py --root . --ticket $1 --pending-bump" in _command("docs.md")
    done = _command("done.md")
    check5 = done[done.index("## Check 5"):done.index("## Report")]
    assert "--pending-bump" not in check5.split("```")[1]
    assert "no version bump" in " ".join(check5.split())


def test_done_docs_check_never_edits():
    text = _command("done.md")
    section = " ".join(text[text.index("## Check 5"):text.index("## On all")].split())
    assert "crew_docs_check.py --root . --ticket \"$1\"" in section
    assert "do not edit a document here" in section.lower()
    assert "stales check 1's receipt" in section


# --- standards export (L-0718) -------------------------------------------------

_OVERLAY = ("---\nset: REPO\napplies-to: [\"**\"]\n{export}---\n\n## REPO-01 Local\n\n"
            "**Rule.** Do the local thing.\n\n**Self-check.**\n1. Did you? Pass: yes.\n")


def _overlay(root, opted_in, rule="Do the local thing."):
    export = 'export: ["review"]\n' if opted_in else ""
    _write(root, ".crew/standards.md", _OVERLAY.format(export=export).replace(
        "Do the local thing.", rule))


def test_a_standards_change_with_a_stale_export_is_missing(tmp_path):
    root = _repo(tmp_path)
    _overlay(root, True)
    assert crew_standards.export_write(str(root))[0] == 0
    _overlay(root, True, rule="Do another thing.")

    got = _check(root)

    verdict, reason = _verdict(got, "standards export")
    assert (got["status"], verdict) == ("missing", "MISSING") and "stale" in reason


def test_a_standards_change_with_a_fresh_export_is_updated(tmp_path):
    root = _repo(tmp_path)
    _overlay(root, True)
    assert crew_standards.export_write(str(root))[0] == 0

    got = _check(root)

    assert _verdict(got, "standards export")[0] == "updated"


def test_a_repo_not_opted_in_is_not_applicable(tmp_path):
    root = _repo(tmp_path)
    _overlay(root, False)

    got = _check(root)

    assert _verdict(got, "standards export")[0] == "not applicable"


def test_no_standards_change_adds_no_export_row(tmp_path):
    root = _repo(tmp_path)
    _write(root, "src/lib.py", "y = 2\n")

    got = _check(root)

    assert [d for d in got["documents"] if d["doc"] == "standards export"] == []


def test_an_export_check_that_exits_77_is_unknown(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    _overlay(root, True)
    monkeypatch.setattr(crew_docs_check, "_export_check", lambda top: (77, "skipped"))

    got = _check(root)

    assert (got["status"], _verdict(got, "standards export")[0]) == ("unknown", "unknown")


def test_an_unstartable_export_check_is_unknown_and_the_docs_check_exits_non_zero(
        tmp_path, monkeypatch):
    root = _repo(tmp_path)
    _overlay(root, True)
    real_run = subprocess.run

    def refuse_python(argv, *args, **kwargs):
        if argv and argv[0] == sys.executable:
            raise FileNotFoundError("no interpreter")
        kwargs.setdefault("check", False)
        return real_run(argv, *args, **kwargs)  # pylint: disable=subprocess-run-check

    monkeypatch.setattr(crew_docs_check.subprocess, "run", refuse_python)

    got = _check(root)

    assert _verdict(got, "standards export")[0] == "unknown"
    assert crew_docs_check.exit_code(got) != 0


def test_the_export_check_child_gets_a_constructed_environment(tmp_path, monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs.get("env") or {"unset": "1"})
        return subprocess.CompletedProcess(argv, 0, stdout=b"standards export current\n", stderr=b"")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setattr(crew_docs_check.subprocess, "run", fake_run)

    code, first = crew_docs_check._export_check(str(tmp_path))  # pylint: disable=protected-access

    assert (code, first) == (0, "standards export current")
    assert "ANTHROPIC_API_KEY" not in seen and "PATH" in seen
