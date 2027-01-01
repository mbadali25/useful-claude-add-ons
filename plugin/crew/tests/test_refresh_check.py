"""T-0008: the artifacts a ticket's changes reach stay current before done.

    python3 -m pytest plugin/crew/tests/test_refresh_check.py -q

`crew_refresh_check.ticket_freshness` answers, per code map, diagram and code
graph, `fresh`, `stale` or `unknown` -- scoped to the paths THIS ticket changed
(its scope base against the working tree plus untracked files), never to a raw
anchor lag. Each case below builds a real git repository, because the question
is what git answers: whether a cited path moved since an anchor, including an
edit nobody committed yet.

The must-refuse cases (`stale`, `unknown`) and the must-allow case (an anchor
lag caused only by commits outside the cited paths) are both here, and
`sabotage_refresh.py` mutates the check three ways to prove the must-refuse
ones can fail.
"""
import hashlib
import json
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
from crew_fixtures import commit_file, head_sha, make_repo

import crew_refresh_check
import scope_base

_ROOT = context._ROOT  # pylint: disable=protected-access
_CHECK_PY = os.path.join(_ROOT, "hooks", "scripts", "crew_refresh_check.py")
_COMMANDS = os.path.join(_ROOT, "commands")
TICKET = "T-0001"


def _git(root, *args):
    return subprocess.run(("git",) + args, cwd=root, check=True, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, timeout=30).stdout.strip()


def _write(root, rel, text):
    path = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _commit(root, rel, text):
    _write(root, rel, text)
    commit_file(root, rel)


def _graphify(_name):
    return "/opt/fake/bin/graphify"


def _no_graphify(_name):
    return None


def _repo(tmp_path):
    """A repo with two source files, a scope base for TICKET at HEAD, and
    nothing refreshed yet. Returns (root, start sha)."""
    root = make_repo(tmp_path)
    _commit(root, "src/app.py", "print('app')\n")
    _commit(root, "src/other.py", "print('other')\n")
    start = head_sha(root, length=40)
    scope_base.record(str(root), TICKET)
    return root, start


def _codemap(root, name, anchor, cites):
    body = f"# {name}\nanchor: {anchor}\n\n" + "".join(f"- `{c}:1` - cited\n" for c in cites)
    _commit(root, f".crew/codemap/{name}.md", body)


def _diagram(root, name, anchor, anchors=None):
    body = f"%% Generated from repo@{anchor} on 2026-09-25.\n"
    if anchors is not None:
        body += "%% Anchors: " + ", ".join(anchors) + "\n"
    body += "flowchart LR\n  a --> b\n"
    _commit(root, f"docs/diagrams/{name}.mmd", body)


def _graph(root, built):
    _write(root, "graphify-out/GRAPH_REPORT.md", "# report\n")
    commit_file(root, "graphify-out/GRAPH_REPORT.md")
    _commit(root, "graphify-out/graph.json",
            json.dumps({"nodes": [], "links": [], "built_at_commit": built}))


def _artifact(result, kind, name):
    for item in result["artifacts"]:
        if item["kind"] == kind and item["name"] == name:
            return item
    raise AssertionError(f"no {kind} {name!r} in {result['artifacts']}")


def _check(root, which=_graphify):
    return crew_refresh_check.ticket_freshness(str(root), TICKET, which=which)


def test_codemap_citing_changed_path_behind_is_stale(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)

    assert result["status"] == "stale"
    assert _artifact(result, "codemap", "app")["command"] == "/crew:onboard --refresh app"


def test_codemap_refreshed_is_fresh(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    _codemap(root, "app", head_sha(root, length=40), ["src/app.py"])

    result = _check(root)

    assert (result["status"], _artifact(result, "codemap", "app")["status"]) == ("fresh", "fresh")


def test_anchor_lag_outside_cited_paths_is_fresh(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _codemap(root, "app", head_sha(root, length=40), ["src/app.py"])
    _commit(root, "src/other.py", "print('a version bump, say')\n")
    _commit(root, "src/third.py", "print('and another')\n")

    result = _check(root)

    assert result["status"] == "fresh", result


def test_uncommitted_edit_in_cited_path_is_stale(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _codemap(root, "app", head_sha(root, length=40), ["src/app.py"])
    _write(root, "src/app.py", "print('edited, not committed')\n")

    item = _artifact(_check(root), "codemap", "app")

    assert (item["status"], "commit, then refresh" in item["reason"]) == ("stale", True), item


def test_deleted_cited_path_is_stale(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py", "src/other.py"])
    _git(root, "rm", "-q", "src/app.py")
    _git(root, "commit", "-q", "-m", "remove app")

    assert _artifact(_check(root), "codemap", "app")["status"] == "stale"


def test_unresolvable_anchor_is_unknown(tmp_path):
    root, _start = _repo(tmp_path)
    _codemap(root, "app", "deadbeef", ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)

    assert (result["status"], _artifact(result, "codemap", "app")["status"]) == ("unknown", "unknown")


def test_codemap_not_citing_a_changed_path_is_out_of_scope(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/other.py", "print('changed')\n")

    result = _check(root)

    assert [a for a in result["artifacts"] if a["kind"] == "codemap"] == []


def test_diagram_behind_is_stale(tmp_path):
    root, start = _repo(tmp_path)
    _diagram(root, "architecture", start[:8], ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    item = _artifact(_check(root), "diagram", "architecture")

    assert (item["status"], item["command"]) == ("stale", "/crew:diagram refresh")


def test_diagram_without_anchors_line_in_scope(tmp_path):
    root, start = _repo(tmp_path)
    _diagram(root, "process", start[:8])
    _commit(root, "src/other.py", "print('changed')\n")

    assert _artifact(_check(root), "diagram", "process")["status"] == "stale"


def test_graph_behind_is_stale(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    _commit(root, "src/app.py", "print('changed')\n")

    item = _artifact(_check(root), "graph", "graphify-out")

    assert (item["status"], item["command"], item["runs"]) == (
        "stale", "/crew:graph --refresh", "graphify update .")


def test_graph_rebuilt_after_the_change_is_fresh(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _graph(root, head_sha(root, length=40))

    assert _artifact(_check(root), "graph", "graphify-out")["status"] == "fresh"


def test_graphify_missing_is_unknown(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _graph(root, head_sha(root, length=40))

    item = _artifact(_check(root, which=_no_graphify), "graph", "graphify-out")

    assert (item["status"], "graphify missing" in item["reason"]) == ("unknown", True), item


def _stale_graph_with(tmp_path, files):
    """The stale graph of `test_graph_behind_is_stale`, plus `files` committed
    after it -- each a change the ticket made, so the graph is in scope."""
    root, start = _repo(tmp_path)
    _graph(root, start)
    for rel, text in files.items():
        _commit(root, rel, text)
    return root


def test_graph_refresh_refused_while_denylisted_path_uncovered(tmp_path, capsys):
    """T-0064: graphify reads a tracked `.env` that no `.graphifyignore`
    excludes, so naming its command would put the secret in the graph."""
    root = _stale_graph_with(tmp_path, {".env": "PW=x\n"})

    item = _artifact(_check(root), "graph", "graphify-out")
    code = crew_refresh_check.main(["--root", str(root), "--ticket", TICKET])
    out = capsys.readouterr().out

    assert (item["status"], item["refreshable"], ".env" in item["reason"],
            "crew_graph_ignore.py --write" in item["reason"], code,
            "stop - a refresh cannot settle this" in out) == (
        "unknown", False, True, True, 1, True), (item, out)


def test_graph_refresh_refusal_escapes_hostile_names(tmp_path, capsys):
    """The refusal names uncovered paths escaped: a raw ESC would reach the
    terminal, and a newline could forge a line of the check's output."""
    # ESC and LF cannot be in a Windows file name; U+202E (a format character)
    # and U+2028 (a line separator) can, and must be escaped the same way.
    names = (("Z\x1b[2J.PEM", "ID_RSA\ngraph-ignore  ok") if sys.platform != "win32"
             else ("Z\u202e[2J.PEM", "ID_RSA\u2028graph-ignore  ok"))
    root = _stale_graph_with(tmp_path, {name: "k\n" for name in names})

    item = _artifact(_check(root), "graph", "graphify-out")
    crew_refresh_check.main(["--root", str(root), "--ticket", TICKET])
    out = capsys.readouterr().out

    assert (item["refreshable"], any(c in out for c in "\x1b\u202e\u2028"),
            any(c in item["reason"] for c in "\n\u2028"),
            all(ascii(name) in item["reason"] for name in names)) == (
        False, False, False, True), (item, out)


def test_graph_refresh_named_once_covered(tmp_path):
    root = _stale_graph_with(tmp_path, {".env": "PW=x\n", ".graphifyignore": ".env\n"})

    item = _artifact(_check(root), "graph", "graphify-out")

    assert (item["status"], item["refreshable"], item["command"], item["runs"]) == (
        "stale", True, "/crew:graph --refresh", "graphify update ."), item


def test_graph_refresh_unknown_coverage_stops(tmp_path):
    root = _stale_graph_with(tmp_path, {".claude/settings.json": "{not json"})

    item = _artifact(_check(root), "graph", "graphify-out")

    assert (item["status"], item["refreshable"],
            item["reason"].startswith("denylist coverage unknown: ")) == (
        "unknown", False, True), item


def test_autopilot_does_not_settle_a_refused_graph(tmp_path):
    """The refusal reaches autopilot through the existing non-refreshable
    `unknown`, which `_settles` already stops on; no autopilot code changes."""
    import crew_autopilot  # pylint: disable=import-outside-toplevel
    root = _stale_graph_with(tmp_path, {".env": "PW=x\n"})

    item = _artifact(_check(root), "graph", "graphify-out")

    assert crew_autopilot._settles(item) is False, item  # pylint: disable=protected-access


def test_no_graph_file_is_not_applicable(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")

    assert _artifact(_check(root), "graph", "graphify-out")["status"] == "not applicable"


def test_no_scope_base_is_unknown(tmp_path):
    root = make_repo(tmp_path, git=False)

    result = _check(root)

    assert (result["status"], "no scope base" in result["reason"]) == ("unknown", True), result


def test_documents_never_fresh(tmp_path):
    root, _start = _repo(tmp_path)

    result = _check(root)

    assert (result["status"], result["documents"]) == ("fresh", "not measured")


# --- review round 1 (T-0008-tG6OPn) ---------------------------------------------

def _codemap_body(root, name, anchor, lines):
    _commit(root, f".crew/codemap/{name}.md", f"# {name}\nanchor: {anchor}\n\n" + "".join(lines))


def test_codemap_line_range_citation_is_in_scope(tmp_path):
    root, start = _repo(tmp_path)
    _codemap_body(root, "app", start, ["- `src/app.py:1-3` - cited as a range\n"])
    _commit(root, "src/app.py", "print('changed')\n")

    assert _artifact(_check(root), "codemap", "app")["status"] == "stale"


def test_codemap_dot_directory_citation_is_in_scope(tmp_path):
    root, start = _repo(tmp_path)
    _commit(root, ".github/wf.yml", "on: push\n")
    _codemap_body(root, "ci", start, ["- `.github/wf.yml:1` - the workflow\n"])
    _commit(root, ".github/wf.yml", "on: pull_request\n")

    assert _artifact(_check(root), "codemap", "ci")["status"] == "stale"


def test_a_trailing_slash_prose_mention_is_not_a_citation(tmp_path):
    root, start = _repo(tmp_path)
    _codemap_body(root, "other", start, ["- `src/` is the prefix this map is about\n",
                                         "- `src/other.py:1` - cited\n"])
    _commit(root, "src/app.py", "print('changed')\n")

    assert [a for a in _check(root)["artifacts"] if a["kind"] == "codemap"] == []


def test_codemap_with_no_parseable_citation_is_unknown(tmp_path):
    root, start = _repo(tmp_path)
    _codemap_body(root, "prose", start, ["The app is judged, not cited.\n"])
    _commit(root, "src/app.py", "print('changed')\n")

    item = _artifact(_check(root), "codemap", "prose")

    assert (item["status"], item["refreshable"]) == ("unknown", True), item


def test_fallback_scope_base_on_the_default_branch_is_unknown(tmp_path):
    root = make_repo(tmp_path)
    _git(root, "branch", "-M", "main")
    start = head_sha(root, length=40)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)

    assert (result["status"], "(fallback)" in result["reason"]) == ("unknown", True), result


def test_fallback_base_on_a_branch_ahead_of_main_is_judged_and_marked(tmp_path):
    root = make_repo(tmp_path)
    _git(root, "branch", "-M", "main")
    _commit(root, "src/app.py", "print('app')\n")
    _codemap(root, "app", head_sha(root, length=40), ["src/app.py"])
    _git(root, "checkout", "-q", "-b", "feature")
    _commit(root, "src/app.py", "print('changed on the branch')\n")

    result = _check(root)
    item = _artifact(result, "codemap", "app")

    assert (result["status"], item["status"], item["reason"].endswith("[fallback base]")) == (
        "stale", "stale", True), result


def test_a_library_call_never_rewrites_the_index(tmp_path, monkeypatch):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    app = os.path.join(str(root), "src", "app.py")
    later = os.stat(app).st_mtime + 5
    os.utime(app, (later, later))
    # T-0063: the uncommitted-artifact listing reads the index too.
    _write(root, ".crew/codemap/app.md", f"# app\nanchor: {start}\n\n- `src/app.py:1` - x\n")
    mapfile = os.path.join(str(root), ".crew", "codemap", "app.md")
    os.utime(mapfile, (later, later))
    index = os.path.join(str(root), ".git", "index")
    before = (os.stat(index).st_mtime_ns, _sha(index))
    monkeypatch.delenv("GIT_OPTIONAL_LOCKS", raising=False)

    _check(root)

    assert (os.stat(index).st_mtime_ns, _sha(index)) == before


def _sha(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def test_untracked_cited_file_is_stale(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py", "src/new.py"])
    _write(root, "src/new.py", "print('new, never added')\n")

    item = _artifact(_check(root), "codemap", "app")

    assert (item["status"], "commit, then refresh" in item["reason"]) == ("stale", True), item


def test_diagram_refreshed_is_fresh(tmp_path):
    root, start = _repo(tmp_path)
    _diagram(root, "architecture", start[:8], ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    _diagram(root, "architecture", head_sha(root, length=8), ["src/app.py"])

    assert _artifact(_check(root), "diagram", "architecture")["status"] == "fresh"


def test_release_bookkeeping_alone_stales_nothing(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "CHANGELOG.md", "# Changelog\n")
    _commit(root, "plugin/x/.claude-plugin/plugin.json", '{"version": "1.0.0"}\n')
    base = head_sha(root, length=40)
    _codemap(root, "release", base, ["CHANGELOG.md", "plugin/x/.claude-plugin/plugin.json"])
    _graph(root, base)
    scope_base.record(str(root), "T-0002")
    _commit(root, "CHANGELOG.md", "# Changelog\n\n## 1.0.1\n")
    _commit(root, "plugin/x/.claude-plugin/plugin.json", '{"version": "1.0.1"}\n')

    result = crew_refresh_check.ticket_freshness(str(root), "T-0002", which=_graphify)

    assert (result["status"], result["artifacts"]) == ("fresh", []), result


def test_diagram_anchors_naming_a_directory_reach_files_under_it(tmp_path):
    root, start = _repo(tmp_path)
    _diagram(root, "arch", start[:8], ["src/"])
    _commit(root, "src/app.py", "print('changed')\n")

    assert _artifact(_check(root), "diagram", "arch")["status"] == "stale"


def test_graph_without_a_tracked_report_names_the_code_only_build(tmp_path):
    root, start = _repo(tmp_path)
    _commit(root, "graphify-out/graph.json",
            json.dumps({"nodes": [], "links": [], "built_at_commit": start}))
    _commit(root, "src/app.py", "print('changed')\n")

    item = _artifact(_check(root), "graph", "graphify-out")

    assert (item["command"], item["runs"]) == (
        "/crew:graph --refresh", "graphify . --no-viz --code-only"), item


def test_graph_with_a_tracked_report_names_crew_graph_refresh(tmp_path):
    """L-0667: the hint names the command; the raw graphify line is `runs`,
    and the rendered line tells the session to run the command."""
    root, start = _repo(tmp_path)
    _graph(root, start)
    _commit(root, "src/app.py", "print('changed')\n")
    result = _check(root)
    item = _artifact(result, "graph", "graphify-out")
    line = [x for x in crew_refresh_check._render(TICKET, result).splitlines()  # pylint: disable=protected-access
            if x.startswith("  graph ")][0]

    assert (item["command"], item["runs"], line.endswith("refresh with /crew:graph --refresh")) \
        == ("/crew:graph --refresh", "graphify update .", True), (item, line)


def test_graph_without_a_graph_file_still_names_crew_graph_refresh(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")

    item = _artifact(_check(root), "graph", "graphify-out")

    assert (item["status"], item["command"], item["runs"]) == (
        "not applicable", "/crew:graph --refresh", "graphify . --no-viz --code-only"), item


def _report_only(tmp_path):
    """CLDDEV-276's shape: GRAPH_REPORT.md tracked, graph.json never built here."""
    root, _start = _repo(tmp_path)
    _write(root, "graphify-out/GRAPH_REPORT.md", "# report\n")
    commit_file(root, "graphify-out/GRAPH_REPORT.md")
    scope_base.record(str(root), "T-0276")
    return root


def _report_only_graph(root, which=_graphify):
    result = crew_refresh_check.ticket_freshness(str(root), "T-0276", which=which)
    return result["status"], [
        (a["status"], a["refreshable"], a["runs"]) for a in result["artifacts"]
        if a["kind"] == "graph"]


def test_a_tracked_report_with_no_graph_file_needs_a_build(tmp_path):
    root = _report_only(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")

    assert _report_only_graph(root) == ("stale", [("stale", True, "graphify update .")])


def test_a_tracked_report_with_no_graph_file_ignores_a_docs_only_change(tmp_path):
    root = _report_only(tmp_path)
    _commit(root, "docs/notes.md", "# notes\n")

    assert _report_only_graph(root) == ("fresh", [])


def test_a_tracked_report_with_no_graph_file_and_no_graphify_is_a_stop(tmp_path):
    root = _report_only(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")

    assert _report_only_graph(root, which=_no_graphify) == (
        "unknown", [("unknown", False, "graphify update .")])


def test_no_graph_file_and_a_git_that_cannot_list_the_report_is_unknown(tmp_path, monkeypatch):
    root = _report_only(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    real = crew_refresh_check._git_lines  # pylint: disable=protected-access
    monkeypatch.setattr(crew_refresh_check, "_git_lines", lambda top, *args: (
        None if args[0] == "ls-files" else real(top, *args)))

    status, graph = _report_only_graph(root)

    assert (status, graph[0][:2]) == ("unknown", ("unknown", False))


def test_an_anchor_naming_no_commit_is_refreshable(tmp_path):
    root, _start = _repo(tmp_path)
    _codemap(root, "app", "deadbeef", ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    done = _run_cli(root, "--ticket", TICKET)

    assert "refresh with /crew:onboard --refresh app" in done.stdout, done.stdout


def test_graphify_missing_is_a_stop_not_a_refresh(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _graph(root, head_sha(root, length=40))
    result = _check(root, which=_no_graphify)

    line = [x for x in crew_refresh_check._render(TICKET, result).splitlines()  # pylint: disable=protected-access
            if x.startswith("  graph ")][0]

    assert ("refresh with" in line, "stop" in line) == (False, True), line


def _approved_paths(root, cfg=None):
    if cfg is not None:
        _write(root, ".crew/config.json", json.dumps(cfg))
    return crew_refresh_check.refresh_artifact_paths(str(root))


def test_refresh_artifact_paths_default_to_the_four_dirs_and_the_one_file(tmp_path):
    root, _start = _repo(tmp_path)

    assert _approved_paths(root) == [".crew/codemap", "docs/diagrams", "graphify-out",
                                     ".claude/rules", "docs/reference/integrations.md"]


def test_refresh_artifact_paths_follow_the_configured_dirs(tmp_path):
    root, _start = _repo(tmp_path)

    paths = _approved_paths(root, {"docs": {"diagramsDir": "design/mmd"},
                                   "graph": {"out": "out/graph"}})

    assert paths == [".crew/codemap", "design/mmd", "out/graph", ".claude/rules",
                     "docs/reference/integrations.md"]


def test_a_configured_dir_naming_the_repo_root_is_never_an_artifact_dir(tmp_path):
    root, _start = _repo(tmp_path)

    paths = _approved_paths(root, {"docs": {"diagramsDir": "."}, "graph": {"out": "./"}})

    assert paths == [".crew/codemap", ".claude/rules", "docs/reference/integrations.md"]


def test_an_artifact_dir_reached_through_a_link_is_dropped(tmp_path):
    root, _start = _repo(tmp_path)
    os.makedirs(os.path.join(str(root), ".crew"), exist_ok=True)
    os.symlink(os.path.join(str(root), "src"), os.path.join(str(root), ".crew", "codemap"))

    paths = _approved_paths(root)

    assert (".crew/codemap" in paths, "src" in paths) == (False, False), paths


@pytest.mark.parametrize("rel,expected", [
    (".crew/codemap/crew.md", True),
    ("docs/diagrams/sub/a.mmd", True),
    (".crew/codemapX/crew.md", False),
    ("docs/diagrams-old/a.mmd", False),
    ("other/.crew/codemap/crew.md", False),
    (".crew/codemap/../config.json", False),
    (".crew/codemap/../../src/app.py", False),
    (".crew/codemap", False),
    ("src/app.py", False),
    (".CREW/codemap/crew.md", os.path.normcase("A") == "a"),
])
def test_is_refresh_artifact_matches_whole_segments_only(rel, expected):
    dirs = [".crew/codemap", "docs/diagrams", "graphify-out", ".claude/rules", "**"]

    assert crew_refresh_check.is_refresh_artifact(rel, dirs) is expected


@pytest.mark.parametrize("rel,expected", [
    ("docs/reference/integrations.md", True),
    ("docs/reference/api.md", False),
    ("docs/reference/flows/order-sync.md", False),
    ("docs/reference/integrations.md/x.md", False),
    ("docs/reference", False),
])
def test_the_reference_entry_admits_the_integrations_file_alone(rel, expected):
    dirs = [".crew/codemap", "docs/reference/integrations.md"]

    assert crew_refresh_check.is_refresh_artifact(rel, dirs) is expected


def test_implement_runs_a_refreshable_unknown_and_stops_on_the_rest():
    step = _section(_read("implement.md"), "## 6.")

    assert ("names no commit" in step, "An `unknown` line is a stop" in step,
            "missing tool" in step) == (True, False, True)


def _run_cli(root, *extra):
    env = dict(os.environ, PATH=os.environ.get("PATH", ""), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, _CHECK_PY, "--root", str(root), *extra],
                          capture_output=True, text=True, check=False, env=env,
                          stdin=subprocess.DEVNULL, timeout=60)


def _tree_digest(root):
    digest = {}
    for folder, _dirs, files in os.walk(str(root)):
        for name in files:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                digest[os.path.relpath(path, str(root))] = hashlib.sha256(handle.read()).hexdigest()
    return digest


def test_check_writes_nothing(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _write(root, "src/app.py", "print('edited, not committed')\n")
    before = _tree_digest(root)

    done = _run_cli(root, "--ticket", TICKET, "--json")

    assert (done.returncode, _tree_digest(root)) == (1, before), done.stderr


def test_cli_names_the_stale_artifact_and_its_command(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    done = _run_cli(root, "--ticket", TICKET)

    assert (done.returncode, "/crew:onboard --refresh app" in done.stdout) == (1, True), done.stdout


def test_cli_fresh_exits_zero_and_reports_documents_not_measured(tmp_path):
    root, _start = _repo(tmp_path)

    done = _run_cli(root, "--ticket", TICKET)

    assert (done.returncode, "documents: not measured" in done.stdout) == (0, True), done.stdout


def test_cli_usage_error_exits_two(tmp_path):
    root, _start = _repo(tmp_path)

    assert _run_cli(root, "--ticket", "../escape").returncode == 2


def _read(name):
    with open(os.path.join(_COMMANDS, name), encoding="utf-8") as handle:
        return handle.read()


def _section(text, heading):
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def test_implement_refreshes_between_docs_and_review():
    step = _section(_read("implement.md"), "## 6.")
    marks = ["/crew:docs", "crew_refresh_check.py --root . --ticket $1", "/crew:review $1"]

    positions = [step.find(mark) for mark in marks]

    assert -1 not in positions and positions == sorted(positions), dict(zip(marks, positions))


_REFRESH_COMMANDS = ("/crew:onboard", "/crew:diagram", "graphify")


def _fenced(text):
    return "".join(text.split("```")[1::2])


def test_done_check_4_never_runs_a_refresh_command():
    check = _section(_read("done.md"), "## Check 4")

    ran = [c for c in _REFRESH_COMMANDS if c in _fenced(check)]

    assert ("crew_refresh_check.py --root . --ticket \"$1\"" in _fenced(check),
            "do not run the refresh here" in check.lower(), ran) == (True, True, [])


def test_every_refresh_sabotage_anchor_is_present_exactly_once():
    """An edit that moves a line a mutation aims at would otherwise leave that
    mutation testing nothing until somebody paid for a full sabotage run."""
    import sabotage_refresh  # pylint: disable=import-outside-toplevel

    lost = []
    for label, target, find, _replace, _test in sabotage_refresh.REFRESH_MUTATIONS:
        with open(target, encoding="utf-8", newline="") as handle:
            if handle.read().count(find) != 1:
                lost.append(label)

    assert not lost, lost


# --- review round 2 (T-0008-TPCCYg) ---------------------------------------------

def _on_main_with_a_map(tmp_path):
    """A repo on `main`, no scope record, with a code map for src/app.py
    anchored at the commit that added it. Returns (root, anchor)."""
    root = make_repo(tmp_path)
    _git(root, "branch", "-M", "main")
    _commit(root, "src/app.py", "print('app')\n")
    anchor = head_sha(root, length=40)
    _codemap(root, "app", anchor, ["src/app.py"])
    return root, anchor


def test_fallback_on_main_with_pushed_commits_is_unknown(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    _commit(root, "src/other.py", "print('unrelated')\n")

    result = _check(root)

    assert (result["status"], f"may hide {TICKET}'s commits" in result["reason"]) == (
        "unknown", True), result


def test_fallback_after_a_fast_forward_into_main_is_unknown(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, "src/app.py", "print('changed')\n")
    commit_file(root, "src/app.py", f"{TICKET}: change the app")
    _git(root, "branch", "-f", "main", "feature")
    _commit(root, "src/other.py", "print('a follow-up')\n")

    result = _check(root)

    assert (result["status"], f"may hide {TICKET}'s commits" in result["reason"]) == (
        "unknown", True), result


def test_fallback_on_a_branch_whose_ticket_commits_are_ahead_of_main_is_judged(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _write(root, "README.md", "fixture, amended\n")
    commit_file(root, "README.md", "T-00012: another ticket, behind the base")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, "src/app.py", "print('changed')\n")
    commit_file(root, "src/app.py", f"{TICKET}: change the app")

    result = _check(root)

    assert (result["status"], result["base_source"],
            _artifact(result, "codemap", "app")["reason"].endswith("[fallback base]")) == (
        "stale", "merge-base", True), result


def test_a_recorded_base_says_so_in_the_result(tmp_path):
    root, _start = _repo(tmp_path)

    done = _run_cli(root, "--ticket", TICKET, "--json")

    assert json.loads(done.stdout)["base_source"] == "record", done.stdout


def test_fallback_with_a_detached_head_is_unknown(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _git(root, "checkout", "-q", "-b", "feature")
    _commit(root, "src/app.py", "print('changed')\n")
    _git(root, "checkout", "-q", "--detach")

    assert _check(root)["status"] == "unknown"


def test_hides_case_renders_a_stop_on_the_top_line(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    result = _check(root)

    top = crew_refresh_check._render(TICKET, result).splitlines()[0]  # pylint: disable=protected-access

    assert top == f"refresh-check {TICKET}: unknown - {result['reason']}; stop - {result['stop']}", top


def test_nothing_measured_renders_not_measured_and_a_stop(tmp_path):
    root = make_repo(tmp_path, git=False)
    result = _check(root)

    lines = crew_refresh_check._render(TICKET, result).splitlines()  # pylint: disable=protected-access

    assert lines == [
        f"refresh-check {TICKET}: unknown - {result['reason']}; stop - no scope base",
        "  not measured - no scope base",
        "  documents: not measured - /crew:docs is judgement",
    ], lines


@pytest.mark.parametrize("status,shown", [("fresh", True), ("stale", True), ("unknown", False)])
def test_no_codemap_cites_line_only_when_fresh_or_stale(status, shown):
    result = {"status": status, "reason": "r", "artifacts": [], "documents": "not measured",
              "stop": "s" if status == "unknown" else None}

    text = crew_refresh_check._render(TICKET, result)  # pylint: disable=protected-access

    assert ("no codemap, diagram or graph cites" in text) is shown, text


def _todo_map(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "TODO.md", "# TODO\n")
    base = head_sha(root, length=40)
    _codemap(root, "todo", base, ["TODO.md", "src/app.py"])
    scope_base.record(str(root), "T-0002")
    return root


def test_filing_a_todo_item_alone_stales_nothing(tmp_path):
    root = _todo_map(tmp_path)
    _commit(root, "TODO.md", "# TODO\n\n- a finding\n")

    result = crew_refresh_check.ticket_freshness(str(root), "T-0002", which=_graphify)

    assert (result["status"], [a for a in result["artifacts"] if a["kind"] == "codemap"]) == (
        "fresh", []), result


def test_a_code_change_cited_beside_todo_still_stales_the_map(tmp_path):
    root = _todo_map(tmp_path)
    _commit(root, "TODO.md", "# TODO\n\n- a finding\n")
    _commit(root, "src/app.py", "print('changed')\n")

    item = _artifact(crew_refresh_check.ticket_freshness(str(root), "T-0002", which=_graphify),
                     "codemap", "todo")

    assert (item["status"], item["reason"].startswith("src/app.py changed")) == ("stale", True), item


@pytest.mark.skipif(os.name == "nt", reason='Windows forbids `"` in a file name')
def test_an_untracked_file_git_would_quote_stales_the_graph(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    _write(root, 'src/we"ird.py', "print('untracked')\n")

    item = _artifact(_check(root), "graph", "graphify-out")

    assert item["status"] == "stale", item


def _unlistable(monkeypatch, root, rel):
    target = os.path.normcase(os.path.join(str(root), *rel.split("/")))
    real = os.listdir

    def listdir(path="."):
        if os.path.normcase(str(path)) == target:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(crew_refresh_check.os, "listdir", listdir)


@pytest.mark.parametrize("kind,rel", [("codemap", ".crew/codemap"), ("diagram", "docs/diagrams")])
def test_an_unlistable_artifact_dir_is_unknown(tmp_path, monkeypatch, kind, rel):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _diagram(root, "arch", start[:8], ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    _unlistable(monkeypatch, root, rel)

    result = _check(root)
    item = _artifact(result, kind, rel)

    assert (result["status"], item["status"], item["refreshable"]) == (
        "unknown", "unknown", False), result


@pytest.mark.skipif(os.name == "nt", reason="chmod 000 does not deny a directory listing on Windows")
@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0,
                    reason="root reads a chmod 000 directory anyway, so nothing is denied")
def test_a_chmod_000_codemap_dir_is_unknown(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    mapdir = os.path.join(str(root), ".crew", "codemap")
    os.chmod(mapdir, 0)
    try:
        result = _check(root)
    finally:
        os.chmod(mapdir, 0o755)

    assert result["status"] == "unknown", result


def test_an_unreadable_codemap_is_unknown(tmp_path, monkeypatch):
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    real = crew_refresh_check.read_text
    monkeypatch.setattr(crew_refresh_check, "read_text",
                        lambda p: None if p.endswith("app.md") else real(p))

    item = _artifact(_check(root), "codemap", "app")

    assert (item["status"], item["refreshable"]) == ("unknown", False), item


@pytest.mark.parametrize("name,text", [
    ("crew.json", '{"docs": {"diagramsDir": "design"'),
    ("config.json", '{"docs": {"diagramsDir": "design"'),
    ("crew.json", '["docs"]'),
], ids=["crew-json-truncated", "config-json-truncated", "crew-json-not-an-object"])
def test_a_corrupt_config_is_unknown_not_the_defaults(tmp_path, name, text):
    root, start = _repo(tmp_path)
    _commit(root, f".crew/{name}", json.dumps({"docs": {"diagramsDir": "design"}}))
    _commit(root, "design/arch.mmd", f"%% Generated from repo@{start[:8]} on 2026-09-25.\n"
            "%% Anchors: src/app.py\nflowchart LR\n  a --> b\n")
    _commit(root, "src/app.py", "print('changed')\n")
    _write(root, f".crew/{name}", text)

    result = _check(root)

    assert (result["status"], "config unreadable" in result["reason"]) == ("unknown", True), result


def test_an_unreadable_config_is_not_skipped_for_the_next_one(tmp_path, monkeypatch):
    root, _start = _repo(tmp_path)
    _commit(root, ".crew/crew.json", json.dumps({"docs": {"diagramsDir": "design"}}))
    real = crew_refresh_check.read_text
    monkeypatch.setattr(crew_refresh_check, "read_text",
                        lambda p: None if p.endswith("crew.json") else real(p))

    assert _check(root)["status"] == "unknown"


def test_implement_commits_the_refresh_before_review_and_stops_on_the_top_line():
    step = " ".join(_section(_read("implement.md"), "## 6.").split())

    assert ("Commit the refresh before `/crew:review $1` builds its bundle" in step,
            "on the top line" in step) == (True, True), step


def test_fallback_equal_to_head_on_a_fresh_branch_is_unknown(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _git(root, "checkout", "-q", "-b", "feature")

    result = _check(root)

    assert (result["status"], result["stop"]) == (
        "unknown", "the fallback scope base hides the change"), result


# --- review round 3 (T-0008-refresh-check--5uPdfQ) -------------------------------

def _successor_after_a_fast_forward(tmp_path, main_moves_on=False):
    """The reviewer's :603 repro. T-0001's first commit reaches `main` by a
    fast-forward, then a successor branch records its scope base with
    `scope_base.record` -- HEAD, since HEAD is the merge-base -- and commits
    something unrelated. With `main_moves_on`, `main` gains one more commit
    before the successor branches from the older tip, so the recorded base is
    a strict ancestor of the default ref's tip. Returns root."""
    root, anchor = _on_main_with_a_map(tmp_path)
    _git(root, "checkout", "-q", "-b", f"{TICKET}-work")
    _write(root, "src/app.py", "print('changed')\n")
    commit_file(root, "src/app.py", f"change app ({TICKET})")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--ff-only", f"{TICKET}-work")
    successor_from = "main"
    if main_moves_on:
        successor_from = head_sha(root, length=40)
        _commit(root, "src/third.py", "print('main moves on')\n")
    _git(root, "update-ref", "refs/remotes/origin/main", "main")
    _git(root, "checkout", "-q", "-b", f"{TICKET}-successor", successor_from)
    assert scope_base.record(str(root), TICKET)[1] == "recorded", anchor
    _commit(root, "src/other.py", "print('other')\n")
    return root


def test_a_record_after_a_fast_forward_into_main_is_unknown(tmp_path):
    root = _successor_after_a_fast_forward(tmp_path)

    result = _check(root)

    assert (result["status"], result["base_source"],
            f"may hide {TICKET}'s commits" in (result["stop"] or "")) == (
        "unknown", "record", True), result


def test_a_record_behind_the_default_tip_with_the_ticket_behind_it_is_unknown(tmp_path):
    root = _successor_after_a_fast_forward(tmp_path, main_moves_on=True)

    result = _check(root)

    assert (result["status"], result["base_source"],
            f"may hide {TICKET}'s commits" in (result["stop"] or "")) == (
        "unknown", "record", True), result


def test_a_record_behind_the_default_tip_with_no_ticket_commit_is_judged(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _git(root, "checkout", "-q", "-b", "feature")
    scope_base.record(str(root), TICKET)
    _git(root, "checkout", "-q", "main")
    _write(root, "src/third.py", "print('main moves on')\n")
    commit_file(root, "src/third.py", "T-00012: another ticket lands on main")
    _git(root, "update-ref", "refs/remotes/origin/main", "main")
    _git(root, "checkout", "-q", "feature")
    _write(root, "src/app.py", "print('changed')\n")
    commit_file(root, "src/app.py", f"{TICKET}: change the app")

    result = _check(root)

    assert (result["status"], result["base_source"], result["stop"]) == (
        "stale", "record", None), result


def test_a_record_that_may_hide_commits_prints_its_stop_and_exits_one(tmp_path):
    root = _successor_after_a_fast_forward(tmp_path)

    done = _run_cli(root, "--ticket", TICKET)
    top = done.stdout.splitlines()[0]

    assert (done.returncode, top.startswith(f"refresh-check {TICKET}: unknown"),
            "; stop - recorded base" in top) == (1, True, True), done.stdout


def _two_maps_behind_a_fallback(tmp_path):
    """The reviewer's :606 repro: m1 cites src/app.py and m2 src/other.py,
    both anchored on main; T-0001's change to src/app.py reaches main, then
    src/other.py changes and m2 is re-anchored past it. Returns root."""
    root = make_repo(tmp_path)
    _git(root, "branch", "-M", "main")
    _commit(root, "src/app.py", "print('app')\n")
    _commit(root, "src/other.py", "print('other')\n")
    start = head_sha(root, length=40)
    _codemap(root, "m1", start, ["src/app.py"])
    _codemap(root, "m2", start, ["src/other.py"])
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, "src/app.py", "print('changed')\n")
    commit_file(root, "src/app.py", f"{TICKET}: change app")
    _git(root, "branch", "-f", "main", "feature")
    _commit(root, "src/other.py", "print('other, changed')\n")
    _codemap(root, "m2", head_sha(root, length=40), ["src/other.py"])
    return root


def test_no_artifact_keeps_a_measured_fresh_under_a_fallback_that_may_hide(tmp_path):
    root = _two_maps_behind_a_fallback(tmp_path)

    result = _check(root)

    assert [(a["name"], a["status"], a["reason"].startswith(result["stop"]))
            for a in result["artifacts"] if a["kind"] == "codemap"] == [
        ("m2", "unknown", True)], result


def test_no_json_artifact_reads_fresh_under_a_fallback_that_may_hide(tmp_path):
    root = _two_maps_behind_a_fallback(tmp_path)

    done = _run_cli(root, "--ticket", TICKET, "--json")

    assert [a["status"] for a in json.loads(done.stdout)["artifacts"]
            if a["status"] == "fresh"] == [], done.stdout


def test_no_artifact_keeps_a_measured_fresh_under_a_record_that_may_hide(tmp_path):
    root = _successor_after_a_fast_forward(tmp_path)
    _codemap(root, "other", head_sha(root, length=40), ["src/other.py"])

    result = _check(root)

    assert [(a["name"], a["status"], a["reason"].startswith(result["stop"] or "-"))
            for a in result["artifacts"] if a["kind"] == "codemap"] == [
        ("other", "unknown", True)], result


def test_no_artifact_keeps_a_measured_status_under_a_fallback_equal_to_head(tmp_path):
    root, _anchor = _on_main_with_a_map(tmp_path)
    _write(root, "src/app.py", "print('uncommitted')\n")
    _git(root, "checkout", "-q", "-b", "feature")

    result = _check(root)

    assert [(a["status"], a["refreshable"]) for a in result["artifacts"]
            if a["kind"] == "codemap"] == [("unknown", False)], result


# crew_instructions.py joined in T-0094: the audit's rule admission is
# `expected_rules`, so an edit there can widen a blocking check.
_GUARD_MODULES = ("crew_refresh_check.py", "scope_guard.py", "completion_audit.py",
                  "crew_freshness.py", "scope_base.py", "crew_instructions.py",
                  "crew_diagrams.py", "crew_reference.py", "crew_graph_ignore.py")


def _gate_matches(path, pat):
    """verify-gate.sh's `matches()`, as written there."""
    import fnmatch  # pylint: disable=import-outside-toplevel
    cands = {pat}
    if pat.startswith("**/"):
        cands.add(pat[3:])
    cands.add(pat.replace("/**/", "/"))
    return any(fnmatch.fnmatch(path, c) for c in cands)


def _rule_suites(rule):
    """The test files a rule's pytest commands name (`::` selectors dropped)."""
    import re  # pylint: disable=import-outside-toplevel
    import shlex  # pylint: disable=import-outside-toplevel
    return [word.split("::")[0] for command in rule["run"] if "pytest" in command
            for word in shlex.split(command)
            if re.fullmatch(r"plugin/crew/tests/test_[\w.-]+\.py", word.split("::")[0])]


def _imports(test, stem):
    """Whether the test file at repo path `test` imports module `stem`: an
    `import <stem>` or `from <stem> import` line, which loads its code."""
    import re  # pylint: disable=import-outside-toplevel
    try:
        with open(os.path.join(_ROOT, "..", "..", test), encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return False
    return re.search(rf"^[ \t]*(?:import {stem}\b|from {stem} import\b)", text, re.M) is not None


def _runs_module_suite(rule, path):
    """H2b (C-0038, Codex FIX): a rule covers the module at `path` when one of
    its paths matches it AND its pytest run names a suite that imports it. Any
    rule that merely runs pytest is not enough: L-1508's `plugin/**/*.py` rule
    maps every module and runs only the tool-resolution suites."""
    stem = os.path.basename(path)[:-len(".py")]
    return (any(_gate_matches(path, p) for p in rule["paths"])
            and any(_imports(test, stem) for test in _rule_suites(rule)))


@pytest.mark.parametrize("name", _GUARD_MODULES)
def test_every_module_the_refresh_allowance_touches_runs_a_pytest_rule(name):
    """Review round 3 (.crew/verify.json:244): an edit to scope_guard.py ran
    only check-marketplace and lint, so dropping its approval gate passed the
    Stop gate. Each module the check or its allowance lives in must reach a
    rule that runs a suite importing it (`_runs_module_suite`)."""
    path = f"plugin/crew/hooks/scripts/{name}"
    with open(os.path.join(_ROOT, "..", "..", ".crew", "verify.json"),
              encoding="utf-8") as handle:
        rules = json.load(handle)["rules"]

    hits = [r for r in rules if _runs_module_suite(r, path)]

    assert hits, f"{path} maps to no rule that runs a suite importing it"


def test_a_broad_rule_running_the_modules_suite_counts():
    """Must-allow: breadth is not the question. A glob over every hook script
    that runs scope_guard.py's own suite covers it."""
    rule = {"paths": ["plugin/crew/hooks/scripts/*.py"],
            "run": ["python3 plugin/crew/tests/pytest_rule.py plugin/crew/tests/test_scope_guard.py -q"]}

    assert _runs_module_suite(rule, "plugin/crew/hooks/scripts/scope_guard.py")


def test_the_tool_resolution_catch_all_does_not_cover_the_guard_modules():
    """Must-block: L-1508's rule maps `plugin/**/*.py` and runs pytest, but no
    suite of these modules, so it never stands in for their own rule."""
    with open(os.path.join(_ROOT, "..", "..", ".crew", "verify.json"),
              encoding="utf-8") as handle:
        rules = json.load(handle)["rules"]
    catch_all = [r for r in rules if "plugin/**/*.py" in r["paths"]]

    assert (len(catch_all), [n for n in ("scope_guard.py", "scope_base.py", "crew_freshness.py")
                             if _runs_module_suite(catch_all[0], f"plugin/crew/hooks/scripts/{n}")]) == (1, [])


# --- T-0035: README embeds of the diagrams -----------------------------------

_EMBED_CMD = "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_diagrams.py embed --root ."


def _embedded_repo(tmp_path):
    """A repo whose plugin README carries a current embed of one diagram that
    anchors src/app.py's neighbour, committed, with the scope base after it."""
    import crew_diagrams  # pylint: disable=import-outside-toplevel
    root = make_repo(tmp_path)
    _commit(root, "src/app.py", "print('app')\n")
    _commit(root, "plugin/x/README.md", "# x\n")
    _commit(root, "plugin/x/a.py", "a\n")
    start = head_sha(root, length=40)
    _commit(root, "docs/diagrams/process-x.mmd",
            f"%% Generated from repo@{start[:8]} on 2026-10-04.\n%% Anchors: plugin/x/a.py\n"
            "%% Purpose: x.\nflowchart LR\n  a -->|go| b\n")
    assert crew_diagrams.main(["embed", "--root", str(root)]) == 0
    commit_file(root, "plugin/x/README.md")
    scope_base.record(str(root), TICKET)
    return root


def _embeds(result):
    return [a for a in result["artifacts"] if a["kind"] == "diagram-embeds"]


def test_current_embeds_add_no_line(tmp_path):
    """Must-allow: embeds that match their sources say nothing and refuse nothing."""
    root = _embedded_repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)

    assert (_embeds(result), result["status"]) == ([], "fresh")


def test_embed_drift_is_stale_with_command(tmp_path):
    root = _embedded_repo(tmp_path)
    with open(os.path.join(str(root), "plugin", "x", "README.md"), encoding="utf-8") as handle:
        text = handle.read()
    _commit(root, "plugin/x/README.md", text.replace("|go|", "|hand edit|"))

    result = _check(root)
    item = _artifact(result, "diagram-embeds", "plugin/x/README.md")

    assert (item["status"], item["command"], item["refreshable"], result["status"]) == \
        ("stale", _EMBED_CMD, True, "stale")
    assert "process-x" in item["reason"]
    assert "refresh with " + _EMBED_CMD in crew_refresh_check._render(  # pylint: disable=protected-access
        TICKET, result)


def test_embed_check_judges_all_diagrams(tmp_path):
    """A drifted embed is wrong whoever caused it: the ticket here changed
    only src/app.py, which no diagram anchors."""
    root = _embedded_repo(tmp_path)
    with open(os.path.join(str(root), "docs", "diagrams", "process-x.mmd"),
              encoding="utf-8") as handle:
        _write(root, "docs/diagrams/process-x.mmd", handle.read().replace("|go|", "|went|"))
    commit_file(root, "docs/diagrams/process-x.mmd")
    _commit(root, "src/app.py", "print('changed')\n")

    assert _artifact(_check(root), "diagram-embeds", "plugin/x/README.md")["status"] == "stale"


def test_embed_marker_problem_is_a_stop(tmp_path):
    root = _embedded_repo(tmp_path)
    _commit(root, "plugin/x/README.md", "# x\n<!-- crew-diagrams:begin -->\nno end\n")

    result = _check(root)
    item = _artifact(result, "diagram-embeds", "plugin/x/README.md")
    line = crew_refresh_check._render(TICKET, result)  # pylint: disable=protected-access

    assert (item["status"], item["refreshable"]) == ("stale", False)
    assert "needs judgement" in item["reason"] and "refresh with " + _EMBED_CMD not in line
    assert "stop - needs judgement" in line


def test_embed_unreadable_source_is_unknown(tmp_path):
    root = _embedded_repo(tmp_path)
    with open(os.path.join(str(root), "docs", "diagrams", "bad.mmd"), "wb") as handle:
        handle.write(b"\xff\xfe bad \xc3")
    commit_file(root, "docs/diagrams/bad.mmd")

    result = _check(root)
    items = _embeds(result)

    assert [(i["status"], i["refreshable"]) for i in items] == [("unknown", False)]
    assert result["status"] == "unknown"


def test_pending_embed_does_not_refuse(tmp_path):
    """Must-allow: a README a diagram targets that has never been embedded is
    not drift -- adopting is one `embed` run, not a refusal on upgrade."""
    root, start = _repo(tmp_path)
    _commit(root, "plugin/x/README.md", "# x\n")
    _commit(root, "plugin/x/a.py", "a\n")
    _diagram(root, "process-x", start[:8], ["plugin/x/a.py"])

    assert _embeds(_check(root)) == []


def test_implement_and_done_name_the_diagram_embeds():
    """The embed line reaches /crew:implement step 6 and /crew:done check 4
    through the existing `refresh with` / `stop` loop; the commands say so."""
    step = _section(_read("implement.md"), "## 6.")
    check4 = _section(_read("done.md"), "## Check 4")

    assert ("crew_diagrams.py" in step, "embed" in step) == (True, True)
    assert ("embed" in check4, "embed markers" in check4) == (True, True)


# --- T-0063: `fresh` means current AND committed ---------------------------------

def _refreshed_uncommitted(tmp_path):
    """A map refreshed to HEAD after the ticket's committed change, and left
    uncommitted -- TSS's eight unsaved artifacts that read `fresh`."""
    root, start = _repo(tmp_path)
    _codemap(root, "app", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    _write(root, ".crew/codemap/app.md",
           f"# app\nanchor: {head_sha(root, length=40)}\n\n- `src/app.py:1` - cited\n")
    return root


def test_refreshed_but_uncommitted_codemap_is_fresh_uncommitted(tmp_path):
    root = _refreshed_uncommitted(tmp_path)

    result = _check(root)

    assert (result["status"], _artifact(result, "codemap", "app")["status"],
            result["uncommitted"]) == (
        "fresh-uncommitted", "fresh-uncommitted", [".crew/codemap/app.md"]), result


def test_cli_fresh_uncommitted_exits_one(tmp_path):
    root = _refreshed_uncommitted(tmp_path)

    done = _run_cli(root, "--ticket", TICKET)
    top = done.stdout.splitlines()[0]

    assert (done.returncode, "fresh-uncommitted" in top, "commit" in top) == (
        1, True, True), done.stdout


def test_untracked_refresh_artifact_is_fresh_uncommitted(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _write(root, "docs/diagrams/architecture.mmd",
           f"%% Generated from repo@{head_sha(root, length=40)} on 2026-10-03.\n"
           "flowchart LR\n  a --> b\n")

    result = _check(root)

    assert (result["status"], _artifact(result, "diagram", "architecture")["status"],
            result["uncommitted"]) == (
        "fresh-uncommitted", "fresh-uncommitted", ["docs/diagrams/architecture.mmd"]), result


def test_staged_refresh_artifact_is_fresh_uncommitted(tmp_path):
    root = _refreshed_uncommitted(tmp_path)
    _git(root, "add", ".crew/codemap/app.md")

    result = _check(root)

    assert (result["status"], result["uncommitted"]) == (
        "fresh-uncommitted", [".crew/codemap/app.md"]), result


def test_ignored_graph_output_is_not_uncommitted(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, ".gitignore", "graphify-out/*\n!graphify-out/graph.json\n")
    _write(root, "graphify-out/manifest.json", "{}\n")

    result = _check(root)

    assert (result["status"], result["uncommitted"]) == ("fresh", []), result


def test_uncommitted_out_of_scope_refresh_path_still_counts(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    _write(root, ".claude/rules/x.md", "# a rule nobody committed\n")

    result = _check(root)

    assert (result["status"], result["uncommitted"]) == (
        "fresh-uncommitted", [".claude/rules/x.md"]), result


def test_stale_outranks_fresh_uncommitted(tmp_path):
    root = _refreshed_uncommitted(tmp_path)
    _codemap(root, "behind", head_sha(root, length=40), ["src/other.py"])
    _commit(root, "src/other.py", "print('moved')\n")

    result = _check(root)

    assert (result["status"], _artifact(result, "codemap", "behind")["status"],
            _artifact(result, "codemap", "app")["status"]) == (
        "stale", "stale", "fresh-uncommitted"), result


def test_uncommitted_listing_failure_is_unknown(tmp_path, monkeypatch):
    root = _refreshed_uncommitted(tmp_path)
    real = crew_refresh_check._moved_in_tree  # pylint: disable=protected-access
    monkeypatch.setattr(crew_refresh_check, "_moved_in_tree",
                        lambda top, sha, paths: None if sha == "HEAD" else real(top, sha, paths))

    result = _check(root)

    assert (result["status"], result["stop"]) == (
        "unknown", "git could not list uncommitted refresh artifacts"), result


def test_committing_the_refresh_reads_fresh(tmp_path):
    root = _refreshed_uncommitted(tmp_path)
    commit_file(root, ".crew/codemap/app.md")

    result = _check(root)

    assert (result["status"], result["uncommitted"]) == ("fresh", []), result


# --- T-0063: graphify's manifest confirms an unchanged graph ---------------------

def _md5(root, rel):
    with open(os.path.join(str(root), *rel.split("/")), "rb") as handle:
        return hashlib.md5(handle.read(), usedforsecurity=False).hexdigest()


def _manifest(root, entries):
    """`graphify-out/manifest.json` as graphify 0.9.65 writes it, git-ignored
    as this repo ignores it -- through `.git/info/exclude` here, so the ignore
    rule is not itself a code path the ticket changed."""
    with open(os.path.join(str(root), ".git", "info", "exclude"), "a",
              encoding="utf-8", newline="\n") as handle:
        handle.write("graphify-out/*\n!graphify-out/graph.json\n!graphify-out/GRAPH_REPORT.md\n")
    _write(root, "graphify-out/manifest.json", json.dumps(
        {path: {"mtime": 0, "seen": 0, "ast_hash": digest, "semantic_hash": ""}
         for path, digest in entries.items()}))


def test_graph_confirmed_by_the_manifest_is_fresh(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    _commit(root, "src/app.py", "print('changed, same topology')\n")
    _manifest(root, {"src/app.py": _md5(root, "src/app.py")})

    result = _check(root)
    graph = _artifact(result, "graph", "graphify-out")

    assert (result["status"], graph["status"], "manifest" in graph["reason"]) == (
        "fresh", "fresh", True), result


def test_graph_manifest_with_an_old_hash_is_stale(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    old = _md5(root, "src/app.py")
    _commit(root, "src/app.py", "print('changed')\n")
    _manifest(root, {"src/app.py": old})

    graph = _artifact(_check(root), "graph", "graphify-out")

    assert (graph["status"], graph["command"], graph["runs"]) == (
        "stale", "/crew:graph --refresh", "graphify update ."), graph


def test_graph_manifest_never_confirms_a_deleted_path(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    old = _md5(root, "src/other.py")
    _git(root, "rm", "-q", "src/other.py")
    _git(root, "commit", "-q", "-m", "delete other")
    _manifest(root, {"src/other.py": old})

    graph = _artifact(_check(root), "graph", "graphify-out")

    assert graph["status"] == "stale", graph


def test_graph_manifest_does_not_confirm_uncommitted_code(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    _write(root, "src/app.py", "print('edited, not committed')\n")
    _manifest(root, {"src/app.py": _md5(root, "src/app.py")})

    graph = _artifact(_check(root), "graph", "graphify-out")

    assert (graph["status"], "commit, then refresh" in graph["reason"]) == ("stale", True), graph


def test_graph_unparseable_manifest_is_the_sha_answer(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    _commit(root, "src/app.py", "print('changed')\n")
    _manifest(root, {})
    _write(root, "graphify-out/manifest.json", "{")

    graph = _artifact(_check(root), "graph", "graphify-out")

    assert (graph["status"], "manifest" in graph["reason"],
            "not usable" in graph["reason"]) == ("stale", True, True), graph


def test_graph_manifest_confirms_only_every_reached_path(tmp_path):
    root, start = _repo(tmp_path)
    _graph(root, start)
    _commit(root, "src/app.py", "print('changed')\n")
    old = _md5(root, "src/other.py")
    _commit(root, "src/other.py", "print('changed too')\n")
    _manifest(root, {"src/app.py": _md5(root, "src/app.py"), "src/other.py": old})

    graph = _artifact(_check(root), "graph", "graphify-out")

    assert graph["status"] == "stale", graph


# --- T-0036: docs/reference/integrations.md --------------------------------------

_INTEGRATIONS = "docs/reference/integrations.md"


def _reference(root, rel, anchor, cites):
    """A reference doc whose Generated header names `anchor` (none when
    `anchor` is None) and one `### ` entry citing each path."""
    body = (f"> Generated from repo@{anchor} on 2026-09-27. Every entry is anchored.\n\n"
            if anchor else "> Written by hand.\n\n")
    body += "## Shop\n\n### GET https://shop.example/orders\n"
    body += "".join(f"`{c}:1`\n" for c in cites) + "\nAuth: none\n"
    _commit(root, rel, body)


def test_reference_doc_citing_changed_path_behind_is_stale(tmp_path):
    root, start = _repo(tmp_path)
    _reference(root, _INTEGRATIONS, start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)
    item = _artifact(result, "reference", "integrations")

    assert (result["status"], item["status"], item["refreshable"]) == ("stale", "stale", True)
    assert item["command"] == "/crew:reference --integrations"


def test_reference_doc_refreshed_is_fresh(tmp_path):
    root, start = _repo(tmp_path)
    _reference(root, _INTEGRATIONS, start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    _reference(root, _INTEGRATIONS, head_sha(root, length=40), ["src/app.py"])

    result = _check(root)

    assert (result["status"], _artifact(result, "reference", "integrations")["status"]) == (
        "fresh", "fresh"), result


def test_reference_doc_not_citing_a_changed_path_is_out_of_scope(tmp_path):
    root, start = _repo(tmp_path)
    _reference(root, _INTEGRATIONS, start, ["src/other.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)

    assert [a for a in result["artifacts"] if a["kind"] == "reference"] == [], result


def test_reference_doc_without_generated_header_is_unknown_and_refreshable(tmp_path):
    root, _start = _repo(tmp_path)
    _reference(root, _INTEGRATIONS, None, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)
    item = _artifact(result, "reference", "integrations")

    assert (result["status"], item["status"], item["refreshable"]) == (
        "unknown", "unknown", True), result
    assert "Generated from" in item["reason"]


def test_reference_doc_citing_no_path_is_unknown(tmp_path):
    root, start = _repo(tmp_path)
    _commit(root, _INTEGRATIONS, f"> Generated from repo@{start} on 2026-09-27.\n\nNo citation.\n")
    _commit(root, "src/app.py", "print('changed')\n")

    item = _artifact(_check(root), "reference", "integrations")

    assert (item["status"], item["refreshable"]) == ("unknown", True), item


def test_an_unreadable_reference_doc_is_unknown_and_a_stop(tmp_path, monkeypatch):
    root, start = _repo(tmp_path)
    _reference(root, _INTEGRATIONS, start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    real = crew_refresh_check.read_text
    monkeypatch.setattr(crew_refresh_check, "read_text",
                        lambda p: None if p.endswith("integrations.md") else real(p))

    item = _artifact(_check(root), "reference", "integrations")

    assert (item["status"], item["refreshable"]) == ("unknown", False), item


def test_a_reference_doc_whose_presence_cannot_be_told_is_unknown(tmp_path, monkeypatch):
    root, start = _repo(tmp_path)
    _reference(root, _INTEGRATIONS, start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")
    real = crew_refresh_check.os.lstat

    def lstat(path, *args, **kwargs):
        if str(path).endswith("integrations.md"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(crew_refresh_check.os, "lstat", lstat)

    item = _artifact(_check(root), "reference", "integrations")

    assert (item["status"], item["refreshable"]) == ("unknown", False), item


def test_an_extensionless_anchor_reaches_the_reference_doc(tmp_path):
    root, start = _repo(tmp_path)
    _commit(root, "Dockerfile", "FROM scratch\n")
    _reference(root, _INTEGRATIONS, start, ["Dockerfile", "src/other.py"])
    _commit(root, "Dockerfile", "FROM alpine\n")

    item = _artifact(_check(root), "reference", "integrations")

    assert (item["status"], "Dockerfile" in item["reason"]) == ("stale", True), item


def test_an_anchor_only_in_a_fenced_example_is_no_citation(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    head = head_sha(root, length=40)
    _commit(root, _INTEGRATIONS, f"> Generated from repo@{head} on 2026-09-27.\n\n## Shop\n\n"
            "### GET https://shop.example/orders\n```\n`src/app.py:1`\n```\nAuth: none\n")

    item = _artifact(_check(root), "reference", "integrations")

    assert (item["status"], "cites no path" in item["reason"]) == ("unknown", True), item


def test_api_and_features_docs_are_not_judged(tmp_path):
    root, start = _repo(tmp_path)
    _reference(root, "docs/reference/api.md", start, ["src/app.py"])
    _reference(root, "docs/reference/features.md", start, ["src/app.py"])
    _reference(root, "docs/reference/flows/order-sync.md", start, ["src/app.py"])
    _commit(root, "src/app.py", "print('changed')\n")

    result = _check(root)

    assert [a for a in result["artifacts"] if a["kind"] == "reference"] == [], result


def test_a_reference_refresh_commit_stales_nothing(tmp_path):
    root, start = _repo(tmp_path)
    _codemap(root, "docs", start, ["docs/reference/integrations.md"])
    _reference(root, _INTEGRATIONS, start, ["src/other.py"])

    result = _check(root)

    assert result["status"] == "fresh", result


def test_a_header_inside_a_fenced_example_is_not_the_doc_header(tmp_path):
    root, _start = _repo(tmp_path)
    _commit(root, "src/app.py", "print('changed')\n")
    head = head_sha(root, length=40)
    _commit(root, _INTEGRATIONS,
            "# Integrations\n\n```\n> Generated from repo@" + head + " on 2026-09-27.\n```\n\n"
            "## Shop\n\n### GET https://shop.example/orders\n`src/app.py:1`\n\nAuth: none\n")

    item = _artifact(_check(root), "reference", "integrations")

    assert (item["status"], item["refreshable"]) == ("unknown", True), item


# --- CLDDEV-280: a SHA-256 repository ----------------------------------------

def _sha256_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_DEFAULT_HASH", "sha256")
    root, _start = _repo(tmp_path)
    if len(_git(root, "rev-parse", "HEAD")) != 64:
        pytest.skip("this git cannot create SHA-256 repositories (needs 2.29 or later)")
    return root


def test_sha256_integrations_anchored_at_the_full_head_id(tmp_path, monkeypatch):
    root = _sha256_repo(tmp_path, monkeypatch)
    _commit(root, "src/app.py", "print('changed')\n")
    _reference(root, _INTEGRATIONS, _git(root, "rev-parse", "HEAD"), ["src/app.py"])

    fresh = _check(root)
    _commit(root, "src/app.py", "print('changed again')\n")
    stale = _check(root)

    assert (_artifact(fresh, "reference", "integrations")["status"],
            _artifact(stale, "reference", "integrations")["status"]) == ("fresh", "stale"), (fresh, stale)


def test_sha256_codemap_anchored_at_the_full_head_id(tmp_path, monkeypatch):
    root = _sha256_repo(tmp_path, monkeypatch)
    _commit(root, "src/app.py", "print('changed')\n")
    _codemap(root, "app", _git(root, "rev-parse", "HEAD"), ["src/app.py"])

    fresh = _check(root)
    _commit(root, "src/app.py", "print('changed again')\n")
    stale = _check(root)

    assert (_artifact(fresh, "codemap", "app")["status"],
            _artifact(stale, "codemap", "app")["status"]) == ("fresh", "stale"), (fresh, stale)


@pytest.mark.parametrize("length,ok", [(40, True), (64, True), (7, False),
                                       (41, False), (63, False), (65, False)])
def test_full_sha_is_40_or_64_hex(length, ok):
    found = crew_refresh_check._FULL_SHA.match("a" * length)  # pylint: disable=protected-access
    assert bool(found) is ok
