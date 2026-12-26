"""L-0753: `/crew:done` checks 4 and 5 judge the ticket's own diff.

    python3 -m pytest plugin/crew/tests/test_done_own_changes.py -q

Each case builds a throwaway git world under tmp_path. A ticket branch makes the
ticket's change. Meanwhile main lands another PR (a workflow edit, a code change that
an existing code map cites), and the ticket then merges main. There are three moments:

  pre-land  on the ticket branch, main merged in
  landed    on a close branch at main, right after the ticket's --no-ff merge
  later     on a close branch at main after a further release (1.0.2) landed

Must-allow: another PR's workflow and stale code map are not the ticket's, and the
ticket's own `## [1.0.1]` or `[Unreleased]` CHANGELOG entry is found at every
moment. Must-block: the ticket's own workflow edit, its own stale map, and a
missing entry still refuse. When which changes are main's cannot be told (a
detached HEAD, no receipt, a receipt head outside the history), the full set is
judged, so the other PR's changes refuse again.
"""
import json
import os
import shutil
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_docs_check
import crew_refresh_check
import scope_base

T = "T-0001"
CHANGELOG = "# Changelog\n\n## [Unreleased]\n\n## [1.0.0] - 2026-10-01\n\n- first\n"
STAGES = ("pre-land", "landed", "later")


def _git(root, *args):
    return subprocess.run(("git",) + args, cwd=str(root), check=True, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, timeout=30).stdout.strip()


def _write(root, rel, text):
    path = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _commit(root, message, **files):
    for rel, text in files.items():
        _write(root, rel.replace("__", "/"), text)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", message)
    return _git(root, "rev-parse", "HEAD")


def _market(version):
    return json.dumps({"name": "m", "plugins": [
        {"name": "crew", "source": "./plugin/crew", "version": version}]}, indent=2) + "\n"


def _codemap(name, anchor, cited):
    return f"# {name}\nanchor: {anchor}\n\n- `{cited}:1` - cited\n"


def _changelog_with(entry, section="## [Unreleased]"):
    if section == "## [Unreleased]":
        return CHANGELOG.replace("## [Unreleased]\n", f"## [Unreleased]\n\n{entry}\n")
    return CHANGELOG.replace("## [1.0.0]", f"{section}\n\n{entry}\n\n## [1.0.0]")


def _world(tmp_path, stage, entry="- `crew` 1.0.1: app counts to two",
           section="## [1.0.1] - 2026-10-09", own_workflow=False, refresh_own_map=True,
           main_entry=None, receipt=True, bump=True):
    """Build the world at `stage`. Returns the checkout to judge."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "core.autocrlf", "false")
    start = _commit(root, "fixture", **{
        ".gitignore": ".work/\n.crew/.*\n",
        ".claude-plugin__marketplace.json": _market("1.0.0"),
        "CHANGELOG.md": CHANGELOG, "SECURITY.md": "report to x\n", "TODO.md": "# TODO\n",
        "plugin__crew__hooks__scripts__app.py": "x = 1\n", "src__other.py": "y = 1\n",
        ".github__workflows__ci.yml": "on: push\n"})
    _commit(root, "maps", **{
        ".crew__codemap__app.md": _codemap("app", start, "plugin/crew/hooks/scripts/app.py"),
        ".crew__codemap__other.md": _codemap("other", start, "src/other.py")})
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-qb", "T-0001-work")
    os.makedirs(os.path.join(str(root), ".work", "tickets", T), exist_ok=True)
    assert scope_base.record(str(root), T)[1] == "recorded"
    files = {"plugin__crew__hooks__scripts__app.py": "x = 2\n"}
    if own_workflow:
        files[".github__workflows__ci.yml"] = "on: [push, pull_request]\n"
    reviewed = _commit(root, f"{T}: the change", **files)
    if refresh_own_map:
        _commit(root, f"{T}: re-anchor the app map", **{
            ".crew__codemap__app.md": _codemap("app", reviewed, "plugin/crew/hooks/scripts/app.py")})
    _git(root, "checkout", "-q", "main")
    other = {"src__other.py": "y = 2\n", ".github__workflows__ci.yml": "on: [push]\n"}
    if own_workflow:
        other.pop(".github__workflows__ci.yml")
    if main_entry:
        other["CHANGELOG.md"] = _changelog_with(main_entry)
    _commit(root, "another PR: other code and a workflow", **other)
    _git(root, "checkout", "-q", "T-0001-work")
    _git(root, "merge", "-q", "--no-edit", "main")
    version = {".claude-plugin__marketplace.json": _market("1.0.1")} if bump else {}
    if entry:
        version["CHANGELOG.md"] = (_changelog_with(entry, section) if not main_entry else
                                   _changelog_with(main_entry).replace(
                                       "## [Unreleased]\n", f"## [Unreleased]\n\n{entry}\n"))
    if version:
        _commit(root, f"crew 1.0.1: version for {T}" if bump else f"{T}: changelog", **version)
    if receipt:
        _write(root, f".work/tickets/{T}/review.json",
               json.dumps({"ticket": T, "base": base, "head": reviewed}))
    if stage == "pre-land":
        return root
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "Merge pull request #1 from o/T-0001-work",
         "T-0001-work")
    if stage == "later":
        with open(os.path.join(str(root), "CHANGELOG.md"), encoding="utf-8") as handle:
            current = handle.read()
        at = current.index("\n## [1") + 1
        _commit(root, "crew 1.0.2: another ticket", **{
            ".claude-plugin__marketplace.json": _market("1.0.2"),
            "CHANGELOG.md": current[:at] + "## [1.0.2] - 2026-10-10\n\n- `crew` 1.0.2: more\n\n"
                            + current[at:]})
    _git(root, "checkout", "-qb", "T-0001-done")
    return root


def _docs(root, pending_bump=False):
    if pending_bump:
        return crew_docs_check.ticket_docs(str(root), T, pending_bump=True)
    return crew_docs_check.ticket_docs(str(root), T)


def _row(result, prefix):
    rows = [d for d in result["documents"] if d["doc"].startswith(prefix)]
    assert len(rows) == 1, (prefix, result)
    return rows[0]


def _maps(root):
    result = crew_refresh_check.ticket_freshness(str(root), T, which=lambda _n: None)
    return result, {a["name"]: a["status"] for a in result["artifacts"] if a["kind"] == "codemap"}


# --- (a) the CHANGELOG entry this ticket added, wherever it sits ------------------

@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("entry,section", [
    ("- `crew` 1.0.1: app counts to two", "## [1.0.1] - 2026-10-09"),
    ("### Fixed — crew 1.0.1: app counts to two", "## [Unreleased]"),
], ids=["version-section", "unreleased-bare-name"])
def test_own_changelog_entry_is_found_at_every_moment(tmp_path, stage, entry, section):
    root = _world(tmp_path, stage, entry=entry, section=section)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert (row["doc"], row["verdict"]) == ("CHANGELOG.md (crew 1.0.1)", "updated"), row


@pytest.mark.parametrize("stage", STAGES)
def test_no_own_changelog_entry_is_missing(tmp_path, stage):
    root = _world(tmp_path, stage, entry=None)

    assert _row(_docs(root), "CHANGELOG.md (crew")["verdict"] == "MISSING"


@pytest.mark.parametrize("entry,section", [
    ("- `crew` 1.0.0: names the old version", "## [1.0.1] - 2026-10-09"),
    ("- `crew` 1.0.1: under another release's heading", "## [0.9.0] - 2026-09-01"),
], ids=["wrong-version", "wrong-section"])
def test_an_entry_for_another_version_or_section_is_missing(tmp_path, entry, section):
    root = _world(tmp_path, "landed", entry=entry, section=section)

    assert _row(_docs(root), "CHANGELOG.md (crew")["verdict"] == "MISSING"


@pytest.mark.parametrize("stage", ("pre-land", "landed"))
def test_an_entry_only_merged_main_added_is_not_the_tickets(tmp_path, stage):
    root = _world(tmp_path, stage, entry="- a line that names nothing",
                  main_entry="- `crew` 1.0.1: written by another PR")

    assert _row(_docs(root), "CHANGELOG.md (crew")["verdict"] == "MISSING"


# --- (a2) the version bump: owner decision 2026-12-01 ("Pre-landing mode") -------
#
# /crew:done (no flag) refuses the ticket's changed plugin content when its version
# did not move over the ticket's own range, whatever the CHANGELOG says: a line that
# names the unchanged version no longer satisfies it, so a forgotten bump cannot pass.
# Only the pre-review call (`--pending-bump`) reports the unbumped build as `pending
# at land`, and only before landing: once the landing merge is the range, it is strict.

@pytest.mark.parametrize("stage", STAGES)
def test_no_bump_is_missing_at_every_moment(tmp_path, stage):
    root = _world(tmp_path, stage, entry=None, bump=False)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert (row["doc"], row["verdict"]) == ("CHANGELOG.md (crew 1.0.0)", "MISSING"), row
    assert "no version bump" in row["reason"], row


@pytest.mark.parametrize("stage", STAGES)
def test_an_old_version_line_without_a_bump_is_missing(tmp_path, stage):
    root = _world(tmp_path, stage, entry="- `crew` 1.0.0: app counts to two",
                  section="## [Unreleased]", bump=False)

    got = _docs(root)

    assert _row(got, "CHANGELOG.md (crew")["verdict"] == "MISSING", got
    assert got["status"] == "missing"


def test_pending_bump_before_landing_is_pending_at_land(tmp_path):
    root = _world(tmp_path, "pre-land", entry=None, bump=False)

    got = _docs(root, pending_bump=True)

    row = _row(got, "CHANGELOG.md (crew")
    assert (row["doc"], row["verdict"]) == ("CHANGELOG.md (crew 1.0.0)", "pending at land"), got
    assert got["status"] == "ok", got


@pytest.mark.parametrize("stage", ("landed", "later"))
def test_pending_bump_after_landing_is_strict(tmp_path, stage):
    root = _world(tmp_path, stage, entry=None, bump=False)

    got = _docs(root, pending_bump=True)

    assert _row(got, "CHANGELOG.md (crew")["verdict"] == "MISSING", got


def test_pending_bump_still_finds_the_bumped_entry(tmp_path):
    root = _world(tmp_path, "pre-land")

    row = _row(_docs(root, pending_bump=True), "CHANGELOG.md (crew")

    assert (row["doc"], row["verdict"]) == ("CHANGELOG.md (crew 1.0.1)", "updated"), row


# --- (a3) review 1: the range the version is compared over ------------------------
#
# The flag waives only a range KNOWN to be pre-landing (F2), and the strict run never
# credits a bump it cannot tell is this ticket's: when own_changes falls back to every
# path since the base, or HEAD is on the integration branch, a version that moved since
# the base may be another landing's, so the row is `unknown`, never `updated` (F1).

def _main_bumped_world(tmp_path):
    """The ticket forgot its bump; before it lands another PR bumps crew to 1.0.1 on
    main with its own line, and the ticket merges main (review 1's P5)."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "core.autocrlf", "false")
    _commit(root, "fixture", **{
        ".gitignore": ".work/\n.crew/.*\n",
        ".claude-plugin__marketplace.json": _market("1.0.0"),
        "CHANGELOG.md": CHANGELOG, "TODO.md": "# TODO\n",
        "plugin__crew__hooks__scripts__app.py": "x = 1\n",
        "plugin__crew__hooks__scripts__b.py": "b = 1\n"})
    _git(root, "checkout", "-qb", "T-0001-work")
    os.makedirs(os.path.join(str(root), ".work", "tickets", T), exist_ok=True)
    assert scope_base.record(str(root), T)[1] == "recorded"
    _commit(root, f"{T}: the change", **{"plugin__crew__hooks__scripts__app.py": "x = 2\n"})
    _git(root, "checkout", "-q", "main")
    _commit(root, "another PR: crew 1.0.1", **{
        "plugin__crew__hooks__scripts__b.py": "b = 2\n",
        ".claude-plugin__marketplace.json": _market("1.0.1"),
        "CHANGELOG.md": _changelog_with("- `crew` 1.0.1: b counts to two")})
    _git(root, "checkout", "-q", "T-0001-work")
    _git(root, "merge", "-q", "--no-edit", "main")
    return root


def test_main_bumped_before_the_ticket_landed_is_strict_missing(tmp_path):
    # F3: the version is compared with merged main's (1.0.1), never the base's (1.0.0),
    # so main's bump and main's line are not this ticket's.
    root = _main_bumped_world(tmp_path)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert (row["doc"], row["verdict"]) == ("CHANGELOG.md (crew 1.0.1)", "MISSING"), row
    assert "no version bump" in row["reason"], row


def test_main_bumped_before_the_ticket_landed_is_pending_with_the_flag(tmp_path):
    root = _main_bumped_world(tmp_path)

    got = _docs(root, pending_bump=True)

    row = _row(got, "CHANGELOG.md (crew")
    assert (row["doc"], row["verdict"]) == ("CHANGELOG.md (crew 1.0.1)", "pending at land"), got
    assert got["status"] == "ok", got


def _main_bumped_detached(tmp_path):
    root = _main_bumped_world(tmp_path)
    _detach(root)
    return root


def _later_no_receipt(tmp_path):
    root = _world(tmp_path, "later", entry=None, bump=False, receipt=False)
    return root


def _later_on_main(tmp_path):
    root = _world(tmp_path, "later", entry=None, bump=False)
    _git(root, "checkout", "-q", "main")
    return root


def _later_detached(tmp_path):
    root = _world(tmp_path, "later", entry=None, bump=False)
    _detach(root)
    return root


@pytest.mark.parametrize("build", [_main_bumped_detached, _later_no_receipt, _later_on_main,
                                   _later_detached],
                         ids=["P5-pre-land-detached", "P2-later-no-receipt", "P3-later-on-main",
                              "P4-later-detached"])
@pytest.mark.parametrize("pending_bump", [False, True], ids=["strict", "flag"])
def test_a_forgotten_bump_whose_range_cannot_be_told_is_unknown(tmp_path, build, pending_bump):
    # Another landing bumped crew since the base and wrote its line; the ticket did
    # neither. Whose bump it is cannot be told, so the row is `unknown` (exit 1).
    root = build(tmp_path)

    got = _docs(root, pending_bump=pending_bump)

    row = _row(got, "CHANGELOG.md (crew")
    assert row["verdict"] == "unknown", got
    assert "could not tell whether this ticket made the bump" in row["reason"], row
    assert crew_docs_check.exit_code(got) == 1


@pytest.mark.parametrize("build,remedy", [
    (_later_on_main, "cannot be closed on the integration branch"),
    (_later_no_receipt, "run /crew:done BEFORE landing"),
    (_later_detached, "check out the ticket branch or the close branch"),
    (_main_bumped_detached, "HEAD is detached"),
], ids=["integration-branch", "no-receipt-after-landing", "detached-later", "detached-pre-land"])
def test_each_unknown_names_its_remedy(tmp_path, build, remedy):
    # Review 2, D1/D2/D4: the row says what to do, not just that it cannot tell.
    root = build(tmp_path)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert row["verdict"] == "unknown", row
    assert remedy in row["reason"], row
    assert "ticket branch or the close branch" in row["reason"] or "BEFORE landing" in row["reason"]


# --- review 2, N1: an entry another landing added is not this ticket's to credit --------

def _added_by_another_pr(tmp_path, empty_start=False):
    """After the ticket's base another PR adds plugin `new` 0.1.0 with its own CHANGELOG
    line; the ticket merges main and changes `plugin/new/` with no bump. `empty_start`:
    `new` is already listed at the base, with an empty version (review 3, R6)."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "core.autocrlf", "false")
    start_market = (json.dumps({"name": "m", "plugins": [
        {"name": "crew", "source": "./plugin/crew", "version": "1.0.0"},
        {"name": "new", "source": "./plugin/new", "version": ""}]}, indent=2) + "\n"
                    if empty_start else _market("1.0.0"))
    _commit(root, "fixture", **{
        ".gitignore": ".work/\n.crew/.*\n", ".claude-plugin__marketplace.json": start_market,
        "CHANGELOG.md": CHANGELOG, "TODO.md": "# TODO\n",
        "plugin__crew__hooks__scripts__app.py": "x = 1\n"})
    _git(root, "checkout", "-qb", "T-0001-work")
    os.makedirs(os.path.join(str(root), ".work", "tickets", T), exist_ok=True)
    assert scope_base.record(str(root), T)[1] == "recorded"
    _git(root, "checkout", "-q", "main")
    market = json.dumps({"name": "m", "plugins": [
        {"name": "crew", "source": "./plugin/crew", "version": "1.0.0"},
        {"name": "new", "source": "./plugin/new", "version": "0.1.0"}]}, indent=2) + "\n"
    _commit(root, "another PR: plugin new 0.1.0", **{
        "plugin__new__x.py": "n = 1\n", ".claude-plugin__marketplace.json": market,
        "CHANGELOG.md": _changelog_with("- `new` 0.1.0: first release")})
    _git(root, "checkout", "-q", "T-0001-work")
    _git(root, "merge", "-q", "--no-edit", "main")
    _commit(root, f"{T}: change new", **{"plugin__new__x.py": "n = 2\n"})
    return root


def _added_detached(tmp_path):
    root = _added_by_another_pr(tmp_path)
    _detach(root)
    return root


def _added_on_main(tmp_path):
    root = _added_by_another_pr(tmp_path)
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "-m", "Merge pull request #2 from o/T-0001-work",
         "T-0001-work")
    return root


def _added_no_receipt(tmp_path):
    root = _added_on_main(tmp_path)
    _git(root, "checkout", "-qb", "T-0001-done")
    return root


def _added_empty_start_detached(tmp_path):
    root = _added_by_another_pr(tmp_path, empty_start=True)
    _detach(root)
    return root


@pytest.mark.parametrize("build", [_added_detached, _added_on_main, _added_no_receipt,
                                   _added_empty_start_detached],
                         ids=["detached", "main", "no-receipt-after-landing",
                              "empty-start-version"])
@pytest.mark.parametrize("pending_bump", [False, True], ids=["strict", "flag"])
def test_an_entry_another_pr_added_is_not_credited_on_an_untold_range(tmp_path, build,
                                                                     pending_bump):
    root = build(tmp_path)

    got = _docs(root, pending_bump=pending_bump)

    row = _row(got, "CHANGELOG.md (new")
    assert row["verdict"] == "unknown", got
    assert "could not tell whether this ticket added the entry" in row["reason"], row
    assert crew_docs_check.exit_code(got) == 1


def test_an_entry_the_ticket_added_on_a_told_range_is_still_updated(tmp_path):
    # The converse: on the ticket branch the range is the ticket's own, so a new entry
    # with its own line is credited (the N1 rule only bites on an untold range).
    root = _added_by_another_pr(tmp_path)
    _write(root, "plugin/second/y.py", "z = 1\n")
    market = json.dumps({"name": "m", "plugins": [
        {"name": "crew", "source": "./plugin/crew", "version": "1.0.0"},
        {"name": "new", "source": "./plugin/new", "version": "0.1.0"},
        {"name": "second", "source": "./plugin/second", "version": "0.1.0"}]}, indent=2) + "\n"
    _commit(root, f"{T}: plugin second", **{
        ".claude-plugin__marketplace.json": market,
        "CHANGELOG.md": _changelog_with("- `second` 0.1.0: first\n- `new` 0.1.0: first release")})

    got = _docs(root)

    assert _row(got, "CHANGELOG.md (second")["verdict"] == "updated", got


# --- review 2, N5: landed is None, never False, when git cannot say --------------

def _on_main(root):
    _git(root, "checkout", "-q", "main")


def test_head_on_integration_compares_the_full_ref(tmp_path):
    # N5: a tag also named `main` makes `symbolic-ref --short` print `heads/main`; the
    # shared test compares the full ref, so HEAD on main is still on main.
    # Review 3, R1: the integration ref is resolved by git, so a name git finds ambiguous
    # (`main`, once a tag shares it) or a ref that does not exist is None, never a guess.
    root = _world(tmp_path, "pre-land")
    top = str(root)
    assert crew_refresh_check.head_on_integration(top, "main") is False
    _git(root, "checkout", "-q", "main")
    assert crew_refresh_check.head_on_integration(top, "main") is True
    _git(root, "tag", "main")
    assert crew_refresh_check.head_on_integration(top, "refs/heads/main") is True
    assert crew_refresh_check.head_on_integration(top, "main") is None
    assert crew_refresh_check.head_on_integration(top, "origin/main") is None
    _detach(root)
    assert crew_refresh_check.head_on_integration(top, "refs/heads/main") is None


@pytest.mark.parametrize("remote,value", [
    ("origin", "origin/main"), ("origin", "remotes/origin/main"),
    ("upstream", "refs/remotes/upstream/main"), ("fork/up", "fork/up/main"),
    ("fork/up", "remotes/fork/up/main"), ("fork/up", "refs/remotes/fork/up/main"),
], ids=["origin", "remotes-prefix", "full-remote-ref", "slash-remote",
        "slash-remote-remotes-prefix", "slash-remote-full-ref"])
def test_head_on_integration_reads_every_remote_spelling(tmp_path, remote, value):
    root = _world(tmp_path, "pre-land")
    top = str(root)
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(root, "remote", "add", remote, str(bare))
    _git(root, "push", "-q", remote, "main")
    assert crew_refresh_check.head_on_integration(top, value) is False
    _git(root, "checkout", "-q", "main")
    assert crew_refresh_check.head_on_integration(top, value) is True


def test_own_changes_landed_is_none_when_merged_main_names_no_ref(tmp_path, monkeypatch):
    # Review 3, R5: merged_main never answers a commit without a ref today; if it ever
    # does, whether HEAD is on the integration branch cannot be told -- None, not False.
    root = _world(tmp_path, "pre-land")
    top = str(root)
    base = scope_base.resolve(top, T)[0]
    monkeypatch.setattr(crew_refresh_check.merged_main, "resolve", lambda *_a, **_k: {
        "ref": None, "commit": base, "applies": False, "reason": "no ref"})

    own = crew_refresh_check.own_changes(top, base, T)

    assert (own["told"], own["landed"]) == (True, None), own


def test_own_changes_landed_is_false_on_a_ticket_branch_that_merged_main(tmp_path):
    # Review 3, R6: the `applies` short-circuit's own answer -- a ticket branch that
    # merged a main moved past its start is before landing.
    root = _world(tmp_path, "pre-land")
    top = str(root)
    base = scope_base.resolve(top, T)[0]

    own = crew_refresh_check.own_changes(top, base, T)

    assert (own["told"], own["narrowed"], own["landed"]) == (True, True, False), own


def test_own_changes_landed_is_none_when_git_cannot_name_the_branch(tmp_path, monkeypatch):
    # Main has not moved past the ticket's start, so merged_main does not apply and the
    # on-integration-branch test decides `landed`.
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "core.autocrlf", "false")
    _commit(root, "fixture", **{".gitignore": ".work/\n", "a.py": "x = 1\n"})
    _git(root, "checkout", "-qb", "T-0001-work")
    os.makedirs(os.path.join(str(root), ".work", "tickets", T), exist_ok=True)
    assert scope_base.record(str(root), T)[1] == "recorded"
    _commit(root, f"{T}: change", **{"a.py": "x = 2\n"})
    base = scope_base.resolve(str(root), T)[0]
    assert crew_refresh_check.own_changes(str(root), base, T)["landed"] is False
    real = crew_refresh_check.git_out

    def blind(top, *args):
        return None if args[:1] == ("symbolic-ref",) else real(top, *args)

    monkeypatch.setattr(crew_refresh_check, "git_out", blind)

    own = crew_refresh_check.own_changes(str(root), base, T)

    assert (own["told"], own["landed"]) == (True, None), own


@pytest.mark.parametrize("stage", ("landed", "later"))
def test_pending_bump_after_landing_without_a_receipt_is_strict(tmp_path, stage):
    # F2 (review 1's P1): the landing merge is not found, so the range is every path
    # since the base -- not a range known to be pre-landing -- and the flag waives nothing.
    root = _world(tmp_path, stage, entry=None, bump=False, receipt=False)

    got = _docs(root, pending_bump=True)

    row = _row(got, "CHANGELOG.md (crew")
    assert row["verdict"] in ("MISSING", "unknown"), got
    assert row["verdict"] != "pending at land"
    assert crew_docs_check.exit_code(got) == 1


@pytest.mark.parametrize("stage,blind,told,landed", [
    ("pre-land", None, True, False), ("landed", None, True, True),
    ("pre-land", "_detach", False, None), ("landed", "_detach", False, None),
    ("landed", "_drop_receipt", False, True), ("landed", "_foreign_receipt", False, True),
    ("pre-land", "_on_main", True, None),
], ids=["pre-land", "landed", "pre-land-detached", "landed-detached", "landed-no-receipt",
        "landed-foreign-receipt", "on-main"])
def test_own_changes_says_whether_it_told_the_range(tmp_path, stage, blind, told, landed):
    # The helpers are defined further down (the could-not-tell section), so by name.
    root = _world(tmp_path, stage)
    if blind:
        globals()[blind](root)
    base = scope_base.resolve(str(root), T)[0]

    own = crew_refresh_check.own_changes(str(root), base, T)

    assert (own["told"], own["landed"]) == (told, landed), own


# --- (b) SECURITY.md: only the ticket's own workflow changes ---------------------

@pytest.mark.parametrize("stage", STAGES)
def test_a_workflow_main_brought_in_is_not_the_tickets(tmp_path, stage):
    root = _world(tmp_path, stage)

    got = _docs(root)

    assert _row(got, "SECURITY.md")["verdict"] == "not needed", got
    assert got["status"] == "ok", got


@pytest.mark.parametrize("stage", STAGES)
def test_the_tickets_own_workflow_change_still_needs_security(tmp_path, stage):
    root = _world(tmp_path, stage, own_workflow=True)

    assert _row(_docs(root), "SECURITY.md")["verdict"] == "MISSING"


# --- (c) artifacts: only what the ticket made stale ------------------------------

@pytest.mark.parametrize("stage", STAGES)
def test_a_map_only_merged_main_made_stale_is_not_judged(tmp_path, stage):
    root = _world(tmp_path, stage)

    result, maps = _maps(root)

    assert maps == {"app": "fresh"}, result
    assert result["status"] == "fresh", result


@pytest.mark.parametrize("stage", STAGES)
def test_a_map_the_ticket_made_stale_is_stale(tmp_path, stage):
    root = _world(tmp_path, stage, refresh_own_map=False)

    result, maps = _maps(root)

    assert maps.get("app") == "stale", result
    assert "other" not in maps, result


# --- could not tell: the full set, never a narrower one --------------------------

def _detach(root):
    _git(root, "checkout", "-q", "--detach")


def _drop_receipt(root):
    os.remove(os.path.join(str(root), ".work", "tickets", T, "review.json"))


def _foreign_receipt(root):
    base = scope_base.resolve(str(root), T)[0]
    _write(root, f".work/tickets/{T}/review.json",
           json.dumps({"ticket": T, "base": base, "head": "1" * 40}))


def _other_tickets_receipt(root):
    path = os.path.join(str(root), ".work", "tickets", T, "review.json")
    with open(path, encoding="utf-8") as handle:
        receipt = json.load(handle)
    receipt["ticket"] = "T-0002"
    _write(root, f".work/tickets/{T}/review.json", json.dumps(receipt))


def _other_base_receipt(root):
    path = os.path.join(str(root), ".work", "tickets", T, "review.json")
    with open(path, encoding="utf-8") as handle:
        receipt = json.load(handle)
    receipt["base"] = _git(root, "rev-parse", "HEAD")
    _write(root, f".work/tickets/{T}/review.json", json.dumps(receipt))


def _garbled_receipt(root):
    _write(root, f".work/tickets/{T}/review.json", '{"head": ')


@pytest.mark.parametrize("stage,blind", [
    ("pre-land", _detach), ("landed", _detach), ("landed", _drop_receipt),
    ("landed", _foreign_receipt), ("landed", _garbled_receipt), ("landed", _other_tickets_receipt),
    ("landed", _other_base_receipt),
], ids=["pre-land-detached", "landed-detached", "landed-no-receipt", "landed-foreign-receipt",
        "landed-garbled-receipt", "landed-other-tickets-receipt", "landed-other-base-receipt"])
def test_could_not_tell_judges_the_full_set(tmp_path, stage, blind):
    root = _world(tmp_path, stage)
    blind(root)

    docs = _docs(root)
    result, maps = _maps(root)

    assert _row(docs, "SECURITY.md")["verdict"] == "MISSING", docs
    assert maps.get("other") == "stale", result
    assert "every path since the base is judged" in docs["reason"]
    assert "could not tell" in result["reason"]


def test_own_changes_names_the_landing_merge(tmp_path):
    root = _world(tmp_path, "landed")
    merge = _git(root, "rev-parse", "HEAD")

    base = scope_base.resolve(str(root), T)[0]
    own = crew_refresh_check.own_changes(str(root), base, T)

    assert (own["new"], own["old"], own["narrowed"]) == (
        merge, _git(root, "rev-parse", "HEAD^1"), True)
    assert own["paths"] == [".claude-plugin/marketplace.json", ".crew/codemap/app.md",
                            "CHANGELOG.md", "plugin/crew/hooks/scripts/app.py"]


# --- (d) a lane that landed through a batch branch (CLDDEV-162) -------------------
#
# Two unbumped lanes, each with a changelog.d/ part, are merged into batch/x; one
# landing commit there sets the version and assembles the parts, and batch/x is merged
# to main. T-0001's own range is its merge on batch/x, not the whole batch, and what
# settles its CHANGELOG row is its own part under the batch's version.

T1_PART = "#### Fixed - crew: app counts to two"
T2_PART = "#### Added - crew: a second file (T-0002)"
BATCH_ENTRY = (f"### Changed - crew 1.0.1 - batch: T-0001, T-0002\n\n{T1_PART} (T-0001)\n\n"
               f"{T2_PART}")
ONE_LINE = "- `crew` 1.0.1: app counts to two"


def _land_batch(root):
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "batch/x")
    _git(root, "checkout", "-qb", "close")


def _batch_world(tmp_path, stage, entry=BATCH_ENTRY, bump=True, lanes=("lane-1", "lane-2"),
                 fragment="T-0001"):
    """`stage`: lane (HEAD is the lane's branch, merged into batch/x), on-batch (HEAD is
    batch/x, not landed) or landed (HEAD is a close branch at main after batch/x landed)."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "T")
    _git(root, "config", "core.autocrlf", "false")
    base = _commit(root, "fixture", **{
        ".gitignore": ".work/\n.crew/\n", ".claude-plugin__marketplace.json": _market("1.0.0"),
        "CHANGELOG.md": CHANGELOG, "SECURITY.md": "report to x\n", "TODO.md": "# TODO\n",
        "plugin__crew__hooks__scripts__app.py": "x = 1\n",
        ".github__workflows__ci.yml": "on: push\n"})
    _git(root, "checkout", "-qb", "lane-1")
    os.makedirs(os.path.join(str(root), ".work", "tickets", T), exist_ok=True)
    assert scope_base.record(str(root), T)[1] == "recorded"
    files = {"plugin__crew__hooks__scripts__app.py": "x = 2\n"}
    if fragment:
        files[f"changelog.d__{fragment}.md"] = T1_PART + "\n"
    reviewed = _commit(root, f"{T}: the change", **files)
    _write(root, f".work/tickets/{T}/review.json",
           json.dumps({"ticket": T, "base": base, "head": reviewed}))
    _git(root, "checkout", "-qb", "lane-2", "main")
    _commit(root, "T-0002: another lane", **{
        "plugin__crew__hooks__scripts__two.py": "z = 1\n",
        "changelog.d__T-0002.md": T2_PART + "\n", ".github__workflows__ci.yml": "on: [push]\n"})
    _git(root, "checkout", "-q", "main")
    _commit(root, "another PR", **{"src__other.py": "y = 2\n"})
    _git(root, "checkout", "-qb", "batch/x")
    for lane in lanes:
        _git(root, "merge", "-q", "--no-ff", "--no-edit", lane)
    if stage == "lane":
        _git(root, "checkout", "-q", "lane-1")
        return root
    landing = {"CHANGELOG.md": _changelog_with(entry)} if entry else {}
    if bump:
        landing[".claude-plugin__marketplace.json"] = _market("1.0.1")
        shutil.rmtree(os.path.join(str(root), "changelog.d"))
    if landing:
        _commit(root, "crew 1.0.1: land the batch", **landing)
    if stage == "landed":
        _land_batch(root)
    return root


def _own(root):
    return crew_refresh_check.own_changes(str(root), scope_base.resolve(str(root), T)[0], T)


def test_a_batch_lane_closes_after_the_batch_landed(tmp_path):
    got = _docs(_batch_world(tmp_path, "landed"))

    row = _row(got, "CHANGELOG.md (crew")
    assert (row["doc"], row["verdict"]) == ("CHANGELOG.md (crew 1.0.1)", "updated"), got
    assert "T-0001" in row["reason"] and got["status"] == "ok", got


def test_a_batch_lane_is_judged_on_its_own_paths_only(tmp_path):
    # lane-2's workflow edit is not T-0001's, so it owes no SECURITY.md decision.
    root = _batch_world(tmp_path, "landed")

    own = _own(root)

    assert own["paths"] == ["plugin/crew/hooks/scripts/app.py"], own
    assert own["batch"]["merge"] == _git(root, "rev-parse", "batch/x~2"), own
    assert _row(_docs(root), "SECURITY.md")["verdict"] == "not needed"


def test_a_batch_lanes_part_may_be_named_by_its_fragment(tmp_path):
    # The crew ticket and the tracker ticket its fragment is named after may differ.
    root = _batch_world(tmp_path, "landed", fragment="L-0007",
                        entry=BATCH_ENTRY.replace("T-0001", "L-0007"))

    assert _row(_docs(root), "CHANGELOG.md (crew")["verdict"] == "updated"


@pytest.mark.parametrize("entry", [
    f"### Changed - crew 1.0.1 - batch: T-0001, T-0002\n\n{T2_PART}",
    BATCH_ENTRY.replace("two (T-0001)", "two (T-00010)"),
    BATCH_ENTRY.replace("two (T-0001)", "two (T-0001-2)"),
    f"### Changed - crew 1.0.1 - batch: T-0002\n\n{T2_PART}\n\n"
    f"### Fixed - crew 1.0.0 - batch: T-0001\n\n{T1_PART} (T-0001)",
    f"### Changed - crew 1.0.1 - batch: T-0002\n\n{T2_PART}\n\n- T-0001 is only mentioned",
], ids=["part-missing", "longer-id", "suffixed-id", "part-under-another-version", "mention-only"])
def test_a_batch_lane_without_its_own_part_is_missing(tmp_path, entry):
    row = _row(_docs(_batch_world(tmp_path, "landed", entry=entry)), "CHANGELOG.md (crew")

    assert row["verdict"] == "MISSING" and "T-0001" in row["reason"], row


def test_a_batch_that_landed_without_a_bump_is_missing(tmp_path):
    root = _batch_world(tmp_path, "landed", entry=None, bump=False)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert row["verdict"] == "MISSING" and "no version bump" in row["reason"], row


def test_a_lane_that_is_not_on_the_landed_batch_is_not_credited(tmp_path):
    root = _batch_world(tmp_path, "landed", lanes=("lane-2",))

    own = _own(root)

    assert own["told"] is False and own["batch"] is None, own
    assert _docs(root)["status"] != "ok"


def test_a_batch_lane_may_close_from_its_own_branch_before_the_batch_lands(tmp_path):
    got = _docs(_batch_world(tmp_path, "lane"))

    row = _row(got, "CHANGELOG.md (crew")
    assert (got["status"], row["verdict"]) == ("ok", "updated"), got
    assert "changelog.d/T-0001.md holds its part" in row["reason"], row


def test_a_batch_lane_without_a_part_cannot_close_before_the_batch_lands(tmp_path):
    root = _batch_world(tmp_path, "lane", fragment=None)

    assert _row(_docs(root), "CHANGELOG.md (crew")["verdict"] == "MISSING"


@pytest.mark.parametrize("bump", [True, False], ids=["assembled", "fragments-only"])
def test_the_batch_branch_itself_cannot_close_a_lane(tmp_path, bump):
    root = _batch_world(tmp_path, "on-batch", bump=bump, entry=BATCH_ENTRY if bump else None)

    got = _docs(root)

    row = _row(got, "CHANGELOG.md (crew")
    assert (got["status"], row["verdict"]) == ("unknown", "unknown"), got
    assert "batch" in row["reason"] and "has not landed" in row["reason"], row


def test_base_branch_set_to_the_batch_refuses(tmp_path):
    # tickets.baseBranch = batch/x makes batch/x the integration branch, so the lane reads
    # as landed there, where no landing has set the version.
    root = _batch_world(tmp_path, "lane")
    _write(root, ".crew/config.json", json.dumps({"tickets": {"baseBranch": "batch/x"}}))

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert row["verdict"] == "MISSING" and "no version bump" in row["reason"], row


def test_a_land_branch_with_one_lane_reads_as_an_ordinary_landing(tmp_path):
    root = _batch_world(tmp_path, "landed", lanes=("lane-1",), entry=ONE_LINE)

    assert _own(root)["batch"] is None
    assert _row(_docs(root), "CHANGELOG.md (crew")["verdict"] == "updated"


def test_main_merged_into_the_batch_is_not_another_lane(tmp_path):
    root = _batch_world(tmp_path, "on-batch", lanes=("lane-1",), entry=ONE_LINE)
    _git(root, "checkout", "-q", "main")
    _commit(root, "main moves", **{"src__third.py": "q = 1\n"})
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-edit", "main")
    _land_batch(root)

    assert _own(root)["batch"] is None


def test_a_lane_merged_into_the_batch_again_is_judged_on_both_merges(tmp_path):
    root = _batch_world(tmp_path, "on-batch")
    _git(root, "checkout", "-q", "lane-1")
    _commit(root, f"{T}: a late fix", **{"plugin__crew__hooks__scripts__late.py": "w = 1\n"})
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-1")
    _land_batch(root)

    assert _own(root)["paths"] == ["plugin/crew/hooks/scripts/app.py",
                                   "plugin/crew/hooks/scripts/late.py"]


def _review(root, head):
    """The receipt re-written for `head`, the base kept."""
    rel = f".work/tickets/{T}/review.json"
    with open(os.path.join(str(root), rel), encoding="utf-8") as handle:
        base = json.load(handle)["base"]
    _write(root, rel, json.dumps({"ticket": T, "base": base, "head": head}))


def _mixed_world(tmp_path, shape, fragment, entry=BATCH_ENTRY, land=True, late=None):
    """T-0001's lane holds T-0002's commits when it is reviewed: `merged-batch` (it merged
    batch/x, T-0002 on it), `merged-lane` (it merged lane-2), `built-on` (it started at
    lane-2). T-0002 is on batch/x first; then T-0001, the landing commit, main."""
    root = _batch_world(tmp_path, "lane", lanes=("lane-2",), fragment=None)
    if shape == "built-on":
        _git(root, "checkout", "-q", "-B", "lane-1", "lane-2")
        _commit(root, f"{T}: the change", **{"plugin__crew__hooks__scripts__app.py": "x = 2\n"})
    else:
        _git(root, "merge", "-q", "--no-ff", "--no-edit",
             "batch/x" if shape == "merged-batch" else "lane-2")
    files = {"plugin__crew__hooks__scripts__late.py": "w = 1\n", **(late or {})}
    if fragment:
        files[f"changelog.d__{fragment}.md"] = T1_PART + "\n"
    _review(root, _commit(root, f"{T}: more", **files))
    if land:
        _git(root, "checkout", "-q", "batch/x")
        _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-1")
        shutil.rmtree(os.path.join(str(root), "changelog.d"))
        _commit(root, "crew 1.0.1: land the batch", **{
            "CHANGELOG.md": _changelog_with(entry), ".claude-plugin__marketplace.json": _market("1.0.1")})
        _land_batch(root)
    return root


ONLY_T2 = f"### Changed - crew 1.0.1 - batch: T-0001, T-0002\n\n{T2_PART}"
SHAPES = ("merged-batch", "merged-lane", "built-on")


@pytest.mark.parametrize("shape", SHAPES)
def test_another_lanes_fragment_never_credits_this_one(tmp_path, shape):
    root = _mixed_world(tmp_path, shape, None, entry=ONLY_T2)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert row["verdict"] == "MISSING" and "T-0002" not in row["reason"], row


@pytest.mark.parametrize("shape", ("merged-batch", "merged-lane"))
@pytest.mark.parametrize("name", (T, "L-0007"))
def test_a_lane_that_merged_the_batch_before_review_closes_on_its_own_part(tmp_path, shape, name):
    # lane-2's workflow edit came in through T-0001's merge; it is still T-0002's.
    root = _mixed_world(tmp_path, shape, name, entry=BATCH_ENTRY.replace(T, name))

    got = _docs(root)

    assert _own(root)["paths"] == ["plugin/crew/hooks/scripts/app.py",
                                   "plugin/crew/hooks/scripts/late.py"]
    assert _row(got, "SECURITY.md")["verdict"] == "not needed", got
    assert (got["status"], _row(got, "CHANGELOG.md (crew")["verdict"]) == ("ok", "updated"), got


def test_a_lane_that_merged_the_batch_still_owes_its_own_workflow_edit(tmp_path):
    root = _mixed_world(tmp_path, "merged-batch", T, late={".github__workflows__own.yml": "on: push\n"})

    assert _row(_docs(root), "SECURITY.md")["verdict"] == "MISSING"


def test_a_lane_that_merged_its_own_side_branch_is_judged_on_it(tmp_path):
    root = _batch_world(tmp_path, "lane", lanes=("lane-2",))
    _git(root, "checkout", "-qb", "side")
    _commit(root, f"{T}: side", **{".github__workflows__side.yml": "on: push\n"})
    _git(root, "checkout", "-q", "lane-1")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "side")
    _review(root, _git(root, "rev-parse", "HEAD"))
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-1")
    _land_batch(root)

    assert _own(root)["paths"] == [".github/workflows/side.yml", "changelog.d/T-0001.md",
                                   "plugin/crew/hooks/scripts/app.py"]


def test_a_later_lane_that_merged_the_batch_adds_nothing_to_this_one(tmp_path):
    # lane-3's merge side holds T-0001's reviewed head, but only through batch/x.
    root = _batch_world(tmp_path, "on-batch")
    _git(root, "checkout", "-q", "-b", "lane-3", "main")
    _commit(root, "T-0003: third", **{".github__workflows__third.yml": "on: push\n"})
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "batch/x")
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-3")
    _land_batch(root)

    assert _own(root)["paths"] == ["plugin/crew/hooks/scripts/app.py"]


@pytest.mark.parametrize("shape", ("merged-batch", "merged-lane"))
@pytest.mark.parametrize("fragment,verdict", ((None, "MISSING"), (T, "updated")))
def test_before_landing_a_merged_in_fragment_is_not_this_lanes(tmp_path, shape, fragment, verdict):
    root = _mixed_world(tmp_path, shape, fragment, land=False)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert row["verdict"] == verdict and "T-0002" not in row["reason"], row


@pytest.mark.parametrize("name,verdict", ((T, "updated"), ("L-0007", "MISSING")))
def test_a_lane_reviewed_after_its_first_batch_merge_is_judged_on_both(tmp_path, name, verdict):
    # Merged, fixed, reviewed, merged again. The first merge looks like a lane T-0001 was
    # built on, so its paths are judged but its fragment credits nothing: a part naming
    # the ticket settles the row, one naming only that fragment does not.
    root = _batch_world(tmp_path, "on-batch", fragment=name, entry=BATCH_ENTRY.replace(T, name))
    _git(root, "checkout", "-q", "lane-1")
    _review(root, _commit(root, f"{T}: review fix",
                          **{"plugin__crew__hooks__scripts__late.py": "w = 1\n"}))
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-1")
    _land_batch(root)

    assert _own(root)["paths"] == ["plugin/crew/hooks/scripts/app.py",
                                   "plugin/crew/hooks/scripts/late.py"]
    assert _row(_docs(root), "CHANGELOG.md (crew")["verdict"] == verdict


def test_what_an_earlier_merge_of_the_lane_resolved_is_judged(tmp_path):
    # The first merge of the lane into the batch added a file of its own.
    root = _batch_world(tmp_path, "on-batch", lanes=("lane-2",))
    _git(root, "merge", "-q", "--no-ff", "--no-commit", "lane-1")
    _commit(root, "merge lane-1", **{".github__workflows__resolved.yml": "on: push\n"})
    _git(root, "checkout", "-q", "lane-1")
    _review(root, _commit(root, f"{T}: review fix",
                          **{"plugin__crew__hooks__scripts__late.py": "w = 1\n"}))
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-1")
    _land_batch(root)

    assert ".github/workflows/resolved.yml" in _own(root)["paths"]


def test_a_lane_started_at_the_batch_is_not_credited_with_what_was_on_it(tmp_path):
    # T-0003 was fast-forwarded onto batch/x and its part assembled before lane-1 merged.
    entry = f"{ONLY_T2}\n\n#### Added - crew: a third file (T-0003)"
    root = _batch_world(tmp_path, "lane", lanes=("lane-2",))
    _git(root, "checkout", "-q", "batch/x")
    _commit(root, "T-0003: third", **{
        "plugin__crew__hooks__scripts__three.py": "t = 1\n",
        "changelog.d__T-0003.md": "#### Added - crew: a third file\n"})
    _git(root, "checkout", "-q", "-B", "lane-1")
    _review(root, _commit(root, f"{T}: the change",
                          **{"plugin__crew__hooks__scripts__app.py": "x = 2\n"}))
    _git(root, "checkout", "-q", "batch/x")
    shutil.rmtree(os.path.join(str(root), "changelog.d"))
    _commit(root, "crew 1.0.1: land the batch", **{
        "CHANGELOG.md": _changelog_with(entry), ".claude-plugin__marketplace.json": _market("1.0.1")})
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-1")
    _land_batch(root)

    assert _own(root)["batch"] is not None
    row = _row(_docs(root), "CHANGELOG.md (crew")
    assert row["verdict"] == "MISSING" and "T-0003" not in row["reason"], row


def test_a_lane_built_on_top_of_this_one_is_judged_here_and_takes_no_credit(tmp_path):
    # The documented limit: lane-3's line holds T-0001's reviewed head, as T-0001 merged
    # again would, so its workflow edit is charged here. T-0001's own part still counts.
    root = _batch_world(tmp_path, "lane", lanes=("lane-1", "lane-2"), fragment="L-0007")
    _git(root, "checkout", "-q", "-b", "lane-3", "lane-1")
    _commit(root, "T-0003: third", **{".github__workflows__third.yml": "on: push\n"})
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-3")
    shutil.rmtree(os.path.join(str(root), "changelog.d"))
    _commit(root, "crew 1.0.1: land the batch", **{
        "CHANGELOG.md": _changelog_with(BATCH_ENTRY.replace(T, "L-0007")),
        ".claude-plugin__marketplace.json": _market("1.0.1")})
    _land_batch(root)

    got = _docs(root)

    assert _row(got, "SECURITY.md")["verdict"] == "MISSING", got
    assert _row(got, "CHANGELOG.md (crew")["verdict"] == "updated", got


@pytest.mark.parametrize("catches_up", (False, True))
def test_a_lane_built_on_one_that_moved_on_is_not_credited_with_its_fragment(tmp_path, catches_up):
    # lane-1 starts at lane-2, lane-2 gets one more commit, and batch/x merges lane-1 first:
    # no merged head is behind T-0001's, but lane-2's holds the commit that added its part.
    # `catches_up`: lane-2 merged batch/x in between, so its head holds T-0001's too.
    root = _batch_world(tmp_path, "lane", lanes=(), fragment=None)
    _git(root, "checkout", "-q", "-B", "lane-1", "lane-2")
    _review(root, _commit(root, f"{T}: the change",
                          **{"plugin__crew__hooks__scripts__app.py": "x = 2\n"}))
    _git(root, "checkout", "-q", "lane-2")
    _commit(root, "T-0002: one more", **{"plugin__crew__hooks__scripts__two.py": "z = 2\n"})
    _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-1")
    if catches_up:
        _git(root, "checkout", "-q", "lane-2")
        _git(root, "merge", "-q", "--no-ff", "--no-edit", "batch/x")
        _git(root, "checkout", "-q", "batch/x")
    _git(root, "merge", "-q", "--no-ff", "--no-edit", "lane-2")
    shutil.rmtree(os.path.join(str(root), "changelog.d"))
    _commit(root, "crew 1.0.1: land the batch", **{
        "CHANGELOG.md": _changelog_with(ONLY_T2), ".claude-plugin__marketplace.json": _market("1.0.1")})
    _land_batch(root)

    row = _row(_docs(root), "CHANGELOG.md (crew")

    assert row["verdict"] == "MISSING" and "T-0002" not in row["reason"], row


@pytest.mark.parametrize("stage", ("on-batch", "landed"))
def test_a_batch_git_cannot_read_is_unknown(tmp_path, monkeypatch, stage):
    root = _batch_world(tmp_path, stage)
    monkeypatch.setattr(crew_refresh_check, "_batch_lane",
                        lambda *_a: (None, "git could not list the batch"))

    got = _docs(root)

    assert got["status"] == "unknown", got
    row = _row(got, "CHANGELOG.md (crew")
    assert row["verdict"] == "unknown" and "git could not list the batch" in row["reason"], got
