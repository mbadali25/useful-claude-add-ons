"""CLDDEV-333: `_promote_gate.py --language powershell` answers as promote-gate.ps1.

Two readings of one table of cases (the decision corpus, plus PS_CASES below for
what only a PowerShell command or promote-gate.ps1's own map reading can show):

1. `test_the_python_gate_decides` runs the python gate alone and holds it to the
   recorded exit status and phrase. It needs no PowerShell, so it runs everywhere.
2. `test_the_two_gates_agree` (slow) runs promote-gate.ps1 and the python gate
   over the same repository, payload and environment, on PowerShell 7 and on
   Windows PowerShell 5.1, and compares the exit status, the whole message, the
   in-flight marker and the incident rows.

DIFFERS is the list of accepted differences. In each the python gate blocks, and
promote-gate.ps1 either blocks with other words or does not block. An entry holds
what promote-gate.ps1 answers (its exit status and its own words, per PowerShell
where the two versions differ) and the reason, so a change in either gate's answer
is a failure, and so is a case that starts to agree. No entry may make the python
gate the laxer one.

promote-gate.ps1 has a fixed 16 s deadline counted from its own start (L-0703). A
loaded host can spend it, and that gate then refuses for the deadline, which says
nothing about the case: such a pair is run again, at most RUNS times, and still
has to agree. A last run that hits the deadline is a failure, never a pass, whatever
the two answered.

Every gate gets a console of its own (CREATE_NO_WINDOW), so on Windows the code
page is the system's and not the one the test runner happens to have. Windows
PowerShell 5.1 on a UTF-8 console has its own case in test_promote_gate_dispatch.py
(CLDDEV-343).
"""
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import promote_gate_corpus as corpus
from promote_gate_corpus import GOOD, PROD, STAGING, case

_SCRIPTS = pathlib.Path(context._ROOT) / "hooks" / "scripts"  # pylint: disable=protected-access
_GATE = _SCRIPTS / "_promote_gate.py"
_PS1 = _SCRIPTS / "promote-gate.ps1"
_SHELLS = {"pwsh7": crew_fixtures.resolve_pwsh(), "ps51": crew_fixtures.resolve_windows_powershell()}

OPEN = {"marker": False}
UNREADABLE = "This is NOT a pass. Crew cannot tell whether this command deploys, so it"


def _env(**changes):
    """The staging entry with `changes`; a value of None drops the key."""
    entry = dict(STAGING, **changes)
    return {"staging": {k: v for k, v in entry.items() if v is not None}, "prod": PROD}


def _text(text):
    """A map given as text, for what json.dumps cannot write."""
    return {"map_text": text}


#: `work_text` not given: the working map stays the committed one.
SAME = ...


def ps(name, command, code, why=None, *, map_text=None, tool_input=None, row=None, link=None,
       work_text=SAME, **kwargs):
    """One case of this table: `map_text` replaces the committed map's text,
    `work_text` then replaces the working copy's alone (None deletes it),
    `tool_input` the payload's, `row` the environment cell of the staging row.
    `link` adds a clean second worktree and one link (a junction on Windows):
    "work" puts `.work/link` on that worktree's docs/, "project" makes the
    project dir itself a link inside that worktree, with no `cwd` in the payload."""
    return dict(case(name, command, code, why, **kwargs), map_text=map_text, tool_input=tool_input,
                row=row, link=link, work_text=work_text)


#: A committed map with no `environments` key, and one edit of it (CLDDEV-378).
RULES = '{"verify": []}\n'
EDITED = '{"verify": [], "note": "edited"}\n'
ADDED = '{"environments": {"staging": %s}}\n' % json.dumps(STAGING)
NO_OBJECT = "holds no object of environments"


def _was(name, command, code, why=None, *, committed=RULES, work=EDITED):
    """A case whose committed map is `committed` and whose working map is `work`."""
    return ps(name, command, code, why, state=OPEN, map_text=committed, work_text=work)


#: The project has an uncommitted file; the second worktree is clean.
DIRTY = {"marker": False, "untracked": True}


_ENTRY = json.dumps(STAGING)

PS_CASES = (
    # --- the leading chain ---------------------------------------------------
    ps("set-location-into-the-repo", "Set-Location <root>; deploy-stg", 0, state=OPEN),
    ps("set-location-in-any-case-with-literalpath", "SET-LOCATION -LiteralPath '<root>'; deploy-stg", 0,
       state=OPEN),
    ps("sl-push-location-and-chdir-chain", "sl <root>; Push-Location docs; chdir ..; deploy-stg", 0,
       state=OPEN),
    ps("a-chain-into-a-directory-that-is-no-repo", "Set-Location <root>/..; deploy-stg", 2,
       "is not inside a git worktree", state=OPEN),
    ps("a-chain-that-resolves-nowhere", "Set-Location ./nowhere; deploy-stg", 2, "does not resolve",
       state=OPEN),
    ps("a-chain-into-a-variable", "Set-Location $there; deploy-stg", 2, "is expanded by the shell",
       state=OPEN),
    ps("a-chain-with-a-backtick", "cd do`cs; deploy-stg", 2, "is expanded by the shell", state=OPEN),
    ps("a-single-quoted-dollar-is-a-name", "cd '$there'; deploy-stg", 2, "does not resolve", state=OPEN),
    ps("a-pop-location-later", "deploy-stg; Pop-Location", 2, "changes directory after", state=OPEN),
    ps("a-set-location-later-in-any-case", "deploy-stg; set-LOCATION docs", 2, "changes directory after",
       state=OPEN),
    ps("a-working-directory-parameter", "Start-Process x -WorkingDirectory docs; deploy-stg", 2,
       "changes directory after", state=OPEN),
    ps("make-with-a-directory", "make -C docs; deploy-stg", 2, "changes directory after", state=OPEN),
    # --- links: `..` after one is the directory the link is in, not its target's parent
    ps("up-from-a-link", "cd .work/link; cd ..; deploy-stg", 2, "is dirty", state=DIRTY, link="work"),
    ps("up-from-a-link-in-one-path", "cd .work/link/..; deploy-stg", 2, "is dirty", state=DIRTY,
       link="work"),
    ps("up-from-a-payload-cwd-on-a-link", "cd ..; deploy-stg", 2, "is dirty", state=DIRTY, link="work",
       cwd="<root>/.work/link"),
    ps("a-payload-cwd-that-goes-up-from-a-link", "deploy-stg", 2, "is dirty", state=DIRTY, link="work",
       cwd="<root>/.work/link/.."),
    ps("git-c-up-from-a-link", "git -C .work/link/.. status; deploy-stg", 2, "is dirty", state=DIRTY,
       link="work"),
    ps("into-a-link", "cd .work/link; deploy-stg", 0, state=DIRTY, link="work"),
    ps("nowhere-from-a-link", "cd .work/link; cd nowhere; deploy-stg", 2, "does not resolve", state=OPEN,
       link="work"),
    ps("up-from-a-name-that-is-not-there", "cd nowhere/..; deploy-stg", 0, state=OPEN),
    ps("up-from-a-project-dir-that-is-a-link", "cd ../..; deploy-stg", 0, state=DIRTY, link="project"),
    ps("nowhere-from-a-project-dir-that-is-a-link", "cd nowhere; deploy-stg", 2, "does not resolve",
       state=OPEN, link="project"),
    ps("an-edited-map-in-a-project-dir-that-is-a-link", "deploy-stg", 2, "has uncommitted changes",
       state={"marker": False, "edit_map": True}, link="project"),
    # --- git -------------------------------------------------------------------
    ps("git-dir-in-the-environment", "$env:GIT_DIR = 'x'; deploy-stg", 2, "by a route the gate does not",
       state=OPEN),
    ps("git-with-a-git-dir", "git --git-dir=x status; deploy-stg", 2, "by a route the gate does not",
       state=OPEN),
    ps("git-c-the-same-tree", "git -C <root> status; deploy-stg", 0, state=OPEN),
    ps("git-c-feeding-a-sha", "deploy-stg $(git -C <root> rev-parse HEAD)", 0, state=OPEN),
    ps("git-c-nowhere", "git -C ./nowhere status; deploy-stg", 2, "does not resolve", state=OPEN),
    ps("git-c-twice", "git -C <root> -C docs status; deploy-stg", 2, "given more than once", state=OPEN),
    ps("git-c-a-variable", "git -C $there status; deploy-stg", 2, "'$there'", state=OPEN),
    ps("git-c-with-no-value", "deploy-stg; git -C", 2, "with no value", state=OPEN),
    ps("git-with-an-unlisted-option", "git --exec-path=x status; deploy-stg", 2,
       "git global option", state=OPEN),
    ps("git-with-an-expanded-word", "git $verb; deploy-stg", 2, "'git $verb'", state=OPEN),
    ps("git-inside-quotes", "echo 'git status'; deploy-stg", 2, "inside quoted text", state=OPEN),
    ps("a-backtick-escapes-the-quote", "echo `\"; git status; deploy-stg", 0, state=OPEN),
    ps("a-backslash-escapes-nothing", "echo \"a\\\"; git status; deploy-stg", 0, state=OPEN),
    ps("git-in-another-case", "GIT -C ./nowhere status; deploy-stg", 2, "does not resolve", state=OPEN),
    # --- line ends, and what is not a command -------------------------------------
    ps("a-trailing-newline", "deploy-stg\n", 0, state=OPEN),
    ps("two-lines", "echo hi\r\ndeploy-stg", 0, state=OPEN),
    ps("a-lone-cr-inside-the-deploy", "deploy-\rstg", 0, state=OPEN),
    ps("a-dispatch-over-two-lines", "gh workflow run deploy.yml `\n -f environment=production", 2, None,
       state={"staging_row": None, "runbook": "fresh", "marker": True}),
    ps("a-blank-command", " \t\n", 0, state=OPEN),
    ps("no-command-at-all", "", 0, state=OPEN, tool_input={}),
    ps("keys-in-another-case", "", 2, "has no all-pass row", tool_input={"COMMAND": "deploy-prod"},
       state={"staging_row": None, "runbook": "fresh", "marker": True}),
    ps("a-truncated-payload", "", 2, "does not parse as", state=OPEN,
       raw_payload='{"tool_input": {"command": "deploy-prod"'),
    ps("a-command-that-is-a-list", "", 2, "could not compare the command", state=OPEN,
       tool_input={"command": ["deploy-prod"]}),
    # --- the values ----------------------------------------------------------------
    ps("the-row-names-the-environment-in-another-case", "deploy-prod", 0, state=GOOD, row="Staging"),
    ps("rollback-none-in-another-case", "deploy-stg", 0, state=OPEN, envs=_env(rollback="None")),
    ps("requires-is-one-name", "deploy-stg", 2, "'setup'", state=OPEN,
       envs=dict(_env(requires="setup"), setup=STAGING | {"deploy": "deploy-setup"})),
    ps("rollback-is-true", "deploy-stg", 2, "invalid rollback value", state=OPEN, envs=_env(rollback=True)),
    ps("rollback-is-empty", "deploy-stg", 2, "invalid rollback value", state=OPEN, envs=_env(rollback="")),
    ps("rollback-is-a-pattern", "deploy-stg", 2, "does not exist", state=OPEN,
       envs=_env(rollback="docs/x.tx?")),
    ps("the-human-marker-is-named", "deploy-stg", 2, "then create the marker: New-Item -ItemType File",
       state=OPEN, envs=_env(requireHuman=True)),
    # --- the map ---------------------------------------------------------------------
    ps("a-map-with-no-environments", "deploy-stg", 0, state=OPEN, map_text="{}\n"),
    ps("environments-is-null", "echo hi", 2, "is not an object", state=OPEN,
       map_text='{"environments": null}\n'),
    ps("the-map-is-a-list", "echo hi", 2, "does not hold a JSON object", state=OPEN, map_text="[]\n"),
    ps("a-malformed-map-blocks-any-command", "echo hi", 2, UNREADABLE, state=OPEN, map_text="{ nope\n"),
    ps("an-entry-that-is-no-object", "echo hi", 2, "is not an object.", state=OPEN, envs={"staging": 1}),
    ps("a-deploy-that-is-null", "echo hi", 2, "(it is null)", state=OPEN,
       envs={"staging": {"deploy": None}}),
    ps("a-deploy-that-holds-a-number", "echo hi", 2, "not a command or a list of commands", state=OPEN,
       envs={"staging": {"deploy": ["deploy-stg", 1]}}),
    ps("a-github-that-is-a-string", "echo hi", 2, "has a `github` that is not", state=OPEN,
       envs=_env(github="deploy.yml")),
    ps("a-require-human-that-is-a-list", "echo hi", 2, "has a `requireHuman` that is", state=OPEN,
       envs=_env(requireHuman=[])),
    ps("a-name-with-a-comma", "echo hi", 2, "has the environment name", state=OPEN,
       envs={"a,b": STAGING}),
    ps("a-name-that-is-empty", "echo hi", 2, "has the environment name", state=OPEN, envs={"": STAGING}),
    ps("a-repeated-key", "echo hi", 2, "duplicate key", state=OPEN,
       map_text='{"environments": {"staging": %s, "staging": %s}}\n' % (_ENTRY, _ENTRY)),
    ps("a-key-repeated-in-another-case", "echo hi", 2, None, state=OPEN,
       map_text='{"environments": {"staging": %s, "Staging": %s}}\n' % (_ENTRY, _ENTRY)),
    ps("a-trailing-comma", "echo hi", 2, UNREADABLE, state=OPEN,
       map_text='{"environments": {"staging": %s,}}\n' % _ENTRY),
    ps("a-map-with-a-byte-order-mark", "deploy-stg", 0, state=OPEN,
       map_text="\ufeff" + json.dumps({"environments": {"staging": STAGING}})),
    # --- a committed map with no `environments`, and a working copy that differs ------
    _was("no-environments-then-edited", "Get-Location", 0),
    _was("no-environments-then-deleted", "Get-Location", 0, work=None),
    _was("no-environments-then-one-added", "echo hi", 0, work=ADDED),
    _was("no-environments-then-its-deploy", "deploy-stg", 2, "uncommitted changes", work=ADDED),
    _was("no-environments-then-a-dispatch", "gh workflow run other.yml", 0),
    _was("an-empty-map-then-edited", "Get-Location", 0, committed="{}\n"),
    _was("an-empty-environments-then-edited", "Get-Location", 0, committed='{"environments": {}}\n'),
    _was("committed-environments-null", "Get-Location", 2, NO_OBJECT, committed='{"environments": null}\n'),
    _was("committed-environments-a-string", "Get-Location", 2, NO_OBJECT,
         committed='{"environments": "staging"}\n'),
    _was("committed-environments-a-list", "Get-Location", 2, NO_OBJECT,
         committed='{"Environments": [{"a": 1}]}\n'),
    _was("committed-map-an-empty-list", "Get-Location", 2, NO_OBJECT, committed="[]\n"),
    _was("committed-map-a-one-object-list", "Get-Location", 2, NO_OBJECT, committed=f"[{RULES}]\n"),
    _was("committed-map-null", "Get-Location", 2, NO_OBJECT, committed="null\n"),
    _was("committed-map-a-string", "Get-Location", 2, NO_OBJECT, committed='"{}"\n'),
    _was("committed-map-a-repeated-key", "Get-Location", 2, "duplicate key",
         committed='{"verify": [], "verify": []}\n'),
    _was("committed-map-a-list-then-deleted", "Get-Location", 2, NO_OBJECT, committed="[]\n", work=None),
    ps("committed-deploy-then-environments-dropped", "deploy-stg", 2, "uncommitted changes", state=OPEN,
       work_text=RULES),
    # --- the emergency lane ------------------------------------------------------------
    ps("an-incident-does-not-skip-an-unreadable-map", "deploy-stg", 2, UNREADABLE, map_text="{ nope\n",
       state={"marker": False, "incident": "open"}),
    ps("an-incident-skips-a-directory-it-cannot-tell", "cd $there; deploy-stg", 0,
       state={"marker": False, "incident": "open"}),
)

CASES = tuple(dict(ps(c["name"], c["command"], c["code"], c["why"]), **c) for c in corpus.CASES) + PS_CASES

_NOT_PARSED = ".crew/verify.json could not be read or parsed, so no pre-deploy check ran. "
_PARSER = ("Same refusal, same three lines after it. Only the parser's own words inside the first line "
           "differ: .NET's there, python's here, and the two PowerShells already differ from each other.")

#: case name -> (promote-gate.ps1's exit status, its words, why the two differ).
#: The words are one string, or one per PowerShell.
DIFFERS = {
    "a-committed-map-that-is-not-json": (2, _NOT_PARSED, _PARSER),
    "a-malformed-map-blocks-any-command": (2, _NOT_PARSED, _PARSER),
    "an-incident-does-not-skip-an-unreadable-map": (2, _NOT_PARSED, _PARSER),
    "a-trailing-comma": (
        2, {"ps51": _NOT_PARSED + "Invalid JSON primitive",
            "pwsh7": "could not be read as a workflow dispatch (_promote_dispatch.py failed)"},
        "PowerShell 7 parses the comma, so promote-gate.ps1 only refuses once the python dispatch "
        "reader fails on the same map, with a traceback. The python gate refuses the map itself."),
    "a-name-that-is-empty": (
        2, _NOT_PARSED,
        "ConvertFrom-Json cannot hold an empty key and throws, so promote-gate.ps1 never reaches its own "
        "empty-name refusal. The python gate prints that refusal, which names the fault."),
    "a-key-repeated-in-another-case": (
        2, _NOT_PARSED,
        "ConvertFrom-Json throws on the two keys, so promote-gate.ps1 never reaches its own scan. The "
        "python gate prints that scan's refusal, which names both keys."),
    "rollback-is-a-pattern": (
        2, "'docs/x.tx?' has no 'last verified: YYYY-MM-DD' line",
        "Test-Path reads the value as a wildcard, so promote-gate.ps1 judges whichever file it matches. "
        "The python gate takes no pattern for a runbook."),
    "rollback-is-true": (
        0, "",
        "promote-gate.ps1 compares true with 'none', which PowerShell finds equal to a true left side, "
        "and with a rollbackReason beside it allows a deploy that names no plan. Refused here."),
    "a-truncated-payload": (
        0, "",
        "promote-gate.ps1 allows any payload it cannot parse. One that names a tool input may hold a "
        "deploy, so the python gate refuses it as could-not-tell."),
    "a-command-that-is-a-list": (
        2, "PROMOTION BLOCKED (prod, sha ",
        "PowerShell calls Replace on each member of the list, so promote-gate.ps1 judges the members as "
        "if they were a command. The python gate refuses a command that is not text."),
}

RUNS = 3
_OUT_OF_TIME = re.compile("the gate's deadline (?:was left|passed)")


def _link(at, target):
    if os.name == "nt":
        import _winapi  # pylint: disable=import-outside-toplevel,import-error
        _winapi.CreateJunction(str(target), str(at))
    else:
        os.symlink(target, at, target_is_directory=True)


def _add_link(root, kind):
    second = root.parent / "second"
    corpus._git(root, "worktree", "add", "-q", "--detach", str(second))  # pylint: disable=protected-access
    if kind == "work":
        _link(root / ".work" / "link", second / "docs")
    else:
        (second / ".work").mkdir()
        _link(second / ".work" / "project", root)


def _build(tmp_path, spec):
    root, short, full, base = corpus.build(tmp_path, spec)
    if spec["map_text"] is not None:
        (root / ".crew" / "verify.json").write_text(spec["map_text"], encoding="utf-8")
        for args in (("add", "-A"), ("commit", "-q", "-m", "map")):
            corpus._git(root, *args)  # pylint: disable=protected-access
        full = corpus._git(root, "rev-parse", "HEAD")  # pylint: disable=protected-access
        short = corpus._git(root, "rev-parse", "--short", "HEAD")  # pylint: disable=protected-access
    if spec["work_text"] is None:
        (root / ".crew" / "verify.json").unlink()
    elif spec["work_text"] is not SAME:
        (root / ".crew" / "verify.json").write_text(spec["work_text"], encoding="utf-8")
    if spec["row"]:
        log = root / ".work" / "PROMOTIONS.md"
        log.write_text(log.read_text(encoding="utf-8").replace("| staging |", f"| {spec['row']} |"),
                       encoding="utf-8")
    if spec["link"]:
        _add_link(root, spec["link"])
    sent = corpus.payload(root, spec, short, full, base)
    if spec["raw_payload"] is None:
        body = json.loads(sent)
        if spec["link"] == "project":
            del body["cwd"]
        body["tool_name"] = "PowerShell"
        if spec["tool_input"] is not None:
            body["tool_input"] = spec["tool_input"]
        sent = json.dumps(body).encode()
    return root, sent


def _run_env(tmp_path, root):
    """OS is set everywhere: promote-gate.ps1 stands down without it, and a gate
    that stood down has not been compared."""
    env = crew_fixtures.isolated_home_env(tmp_path / "home")
    linked = root.parent / "second" / ".work" / "project"
    env.update(CLAUDE_PROJECT_DIR=str(linked if linked.exists() else root), CREW_PYTHON=sys.executable,
               PYTHONIOENCODING="utf-8", OS="Windows_NT")
    return env


def _side_effects(root):
    """What a run leaves behind: the in-flight marker, and the rows less their time."""
    marker, rows = root / ".crew" / ".deploy-in-flight", root / ".crew" / "incident-skips.log"
    left = marker.read_text(encoding="utf-8-sig").strip() if marker.exists() else None
    skipped = [line.split("\t")[1:] for line in rows.read_text(encoding="utf-8-sig").splitlines()] \
        if rows.exists() else []
    for path in (marker, rows):
        path.unlink(missing_ok=True)
    return left, skipped


def _message(data):
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def _run(argv, root, env, sent):
    proc = subprocess.run(argv, input=sent, capture_output=True, env=env, cwd=str(root), check=False,
                          timeout=170, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return (proc.returncode, _message(proc.stderr)) + _side_effects(root)


def _python_gate(root, env, sent):
    return _run([sys.executable, str(_GATE), "--language", "powershell"], root, env, sent)


@pytest.mark.parametrize("spec", CASES, ids=[c["name"] for c in CASES])
def test_the_python_gate_decides(spec, tmp_path):
    root, sent = _build(tmp_path, spec)
    code, message, marker, _rows = _python_gate(root, _run_env(tmp_path, root), sent)
    assert code == spec["code"], message
    if spec["why"]:
        assert spec["why"] in message, message
    if code == 2:
        assert marker is None, "a blocked deploy must leave no in-flight marker"
        assert message, "a block says why"


@pytest.mark.slow
@pytest.mark.parametrize("shell", [
    pytest.param(name, marks=pytest.mark.skipif(path is None, reason=f"{name} not installed - NOT compared"))
    for name, path in _SHELLS.items()])
@pytest.mark.parametrize("spec", CASES, ids=[c["name"] for c in CASES])
def test_the_two_gates_agree(spec, shell, tmp_path):
    root, sent = _build(tmp_path, spec)
    env = _run_env(tmp_path, root)
    for _ in range(RUNS):
        old = _run([_SHELLS[shell], "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                    str(_PS1)], root, env, sent)
        new = _python_gate(root, env, sent)
        if not _OUT_OF_TIME.search(old[1] + new[1]):
            break
    else:
        pytest.fail(f"NOT compared: a gate ran out of time in each of {RUNS} runs.\n{old[1]}\n{new[1]}")
    if spec["name"] not in DIFFERS:
        assert new == old
        return
    code, words, _why = DIFFERS[spec["name"]]
    words = words[shell] if isinstance(words, dict) else words
    assert new != old, f"{spec['name']} agrees now: take it out of DIFFERS"
    assert new[0] == 2 and new[2] is None, "an accepted difference may only be a refusal"
    assert old[0] == code and (words in old[1] if words else old[1] == ""), old[1]
    if isinstance(words, str) and words.startswith(_NOT_PARSED):
        assert new[1].splitlines()[-3:] == old[1].splitlines()[-3:]


_BASH = crew_fixtures.resolve_bash()


@pytest.mark.skipif(_BASH is None, reason="no MSYS/POSIX bash - promote-gate.sh NOT run")
@pytest.mark.parametrize("work", [EDITED, None], ids=["edited", "deleted"])
def test_a_committed_map_without_environments_allows_an_ordinary_command(work, tmp_path):
    """The bash gate's answer to the same state, which the two readings above must give."""
    spec = _was("bash", "git status", 0, work=work)
    root, sent = _build(tmp_path, spec)
    body = dict(json.loads(sent), tool_name="Bash")
    code, message, _marker, _rows = _run([_BASH, (_SCRIPTS / "promote-gate.sh").as_posix()], root,
                                         _run_env(tmp_path, root), json.dumps(body).encode())
    assert code == 0, message


def test_every_accepted_difference_names_a_case_and_a_reason():
    names = {c["name"] for c in CASES}
    assert len(names) == len(CASES)
    assert set(DIFFERS) <= names
    assert all(len(why) > 20 for _code, _words, why in DIFFERS.values())
    refused = {c["name"] for c in CASES if c["code"] == 2}
    assert set(DIFFERS) <= refused, "only a refusal may differ"


# --- the language is stated, never guessed --------------------------------------

@pytest.mark.parametrize("argv", [["--language"], ["--language", "cmd"], ["powershell"],
                                  ["--language", "PowerShell"], ["--language", "bash", "x"]])
def test_a_language_the_gate_does_not_know_blocks(argv, tmp_path):
    root, sent = _build(tmp_path, CASES[0])
    code, message, *_ = _run([sys.executable, str(_GATE)] + argv, root, _run_env(tmp_path, root), sent)
    assert code == 2 and "was not told a command language it knows" in message, message


def test_no_language_is_bash_and_the_flag_says_the_same(tmp_path):
    """The live Bash call passes no argument; its answer is the one it always gave."""
    spec = ps("x", "deploy-stg; Pop-Location", 2, state=OPEN)
    root, sent = _build(tmp_path, spec)
    env = _run_env(tmp_path, root)
    default = _run([sys.executable, str(_GATE)], root, env, sent)
    assert default == _run([sys.executable, str(_GATE), "--language", "bash"], root, env, sent)
    assert default != _python_gate(root, env, sent)


def test_a_crash_in_powershell_mode_is_a_block(tmp_path, monkeypatch, capsys):
    import _promote_gate  # pylint: disable=import-outside-toplevel
    monkeypatch.chdir(tmp_path)

    def boom(self, raw):
        raise RuntimeError("boom")
    monkeypatch.setattr(_promote_gate.PowerShellGate, "run", boom)
    monkeypatch.setattr(sys, "stdin", type("In", (), {"buffer": type("B", (), {"read": lambda s: b"{}"})()})())
    assert _promote_gate.main(["--language", "powershell"]) == 2
    assert re.search(r"failed to run.*This is not a pass", capsys.readouterr().err, re.S)
