"""CLDDEV-338 P2: with no Python that works, crew-hook.sh gives the answer itself.

CASES is the whole table: one row per input and state, with the exit code the launcher gave before this change
(`today`, measured by running it on Windows and Linux) and the one it must give now. The columns are compared too:
a refusal may only be lost where LOOSER names the row. Everything runs on Windows as well as Linux; a state a system
cannot build is left out of the table there, not skipped.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import namedtuple

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_hook
import crew_hook_harness as h
import crew_resume
import record_golden_hooks as rgh
import role_write_guard
from test_crew_hook_python_install import COMMANDS, REQUIRED, WINGET

SCRIPTS = h.SCRIPTS
# bin/bash.exe puts its own directories first, so a tool could not be replaced there
BASH = crew_fixtures.resolve_bash_no_prepend() if h.WINDOWS else h.BASH
pytestmark = pytest.mark.skipif(BASH is None, reason="no bash - crew-hook.sh was NOT run")

ROOTLESS = not h.WINDOWS and os.geteuid() != 0
NEEDED = ("awk bash basename cat chmod cksum cmp comm cp cut date dirname env expr find git grep head id ln ls mkdir "
          "mktemp mv od paste printf ps readlink realpath rm rmdir sed seq sh sleep sort stat tail tee timeout touch "
          "tr uname uniq wc xargs").split()
DEADLINE = {"hang-git": 5, "hang-grep": 5, "hang-python3": 5}
LIMIT = 8388608


# --- the table -------------------------------------------------------------------------------------

Case = namedtuple("Case", "name event data repo tools today after kind opts")
CASES = []
NOTE, SILENT, REFUSED, ANSWER = "note", "silent", "refused", "answer"


def _case(name, event, data, repo, today, after, tools="plain", kind=None, **opts):
    kind = kind or (REFUSED if after == 2 else NOTE)
    CASES.append(Case(name, event, data, repo, tools, today, after, kind, opts))


def _pre(tool, role=None, **tool_input):
    payload = {"session_id": "s-1", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    if role is not None:
        payload["agent_type"] = role
    return json.dumps(payload)


def _write(role=None, tool="Write", content="x"):
    return _pre(tool, role, file_path="src/app.py", content=content)


def _raw(role_text, tool="Write"):
    """A Write whose top level ends in `role_text`, given as it stands in the payload."""
    return _write(tool=tool)[:-1] + ", " + role_text + "}"


LS = _pre("Bash", command="ls")
PS = _pre("PowerShell", command="Get-ChildItem")
INSTALL = _pre("Bash", command=WINGET)
BIG = _write(content="a" * (LIMIT + 10))

# A: PreToolUse, armed
ARMED = ["own", "crewdir", "crewfile", "alloff", "linked", "machine", "machine-off", "noproject"]
if not h.WINDOWS:  # Git Bash fills an empty HOME in, and a link needs rights Windows does not give
    ARMED += ["nohome", "dangling"]
if ROOTLESS:
    ARMED += ["unsearchable"]
ARMED_TODAY = {"crewdir": 0, "crewfile": 0, "machine": 0, "machine-off": 0, "noproject": 0, "nohome": 0,
               "linked": 0, "unsearchable": 0}
for _repo in ARMED:
    _today = ARMED_TODAY.get(_repo, 2)
    _case(f"A1-{_repo}", "PreToolUse", INSTALL, _repo, 0, 0, kind=SILENT)
    _case(f"A2-{_repo}", "PreToolUse", LS, _repo, 2 if _repo == "crewfile" else _today, 2)
    _case(f"A3-{_repo}", "PreToolUse", _write(), _repo, _today, 2)
for _n, _command in enumerate(COMMANDS):
    _case(f"A1-command-{_n}", "PreToolUse", _pre("PowerShell", command=_command), "own", 0, 0, kind=SILENT)
_case("A1-compact", "PreToolUse", json.dumps(json.loads(INSTALL), separators=(",", ":")), "own", 0, 0, kind=SILENT)
_case("A2-longer", "PreToolUse", _pre("Bash", command=WINGET + " x"), "own", 2, 2)
_case("A2-powershell", "PreToolUse", PS, "own", 2, 2)
for _tool in ("Edit", "MultiEdit", "NotebookEdit"):
    _case(f"A3-{_tool}", "PreToolUse", _write(tool=_tool), "own", 2, 2)
_case("A3-role", "PreToolUse", _write("general-purpose"), "own", 2, 2)
_case("A4-read", "PreToolUse", _pre("Read", file_path="a"), "own", 0, 2)
_case("A5-empty", "PreToolUse", "", "own", 2, 2)
_case("A5-cut-off", "PreToolUse", LS[:-1], "own", 2, 2)
_case("A5-nul", "PreToolUse", LS + "\0", "own", 2, 2)
# an install command with something behind it is not that command
_case("A5-install-nul", "PreToolUse", INSTALL + "\0" + LS, "own", 2, 2)
_case("A5-tool-twice", "PreToolUse", '{"tool_name": "Read", ' + LS[1:], "own", 2, 2)
_case("A5-tool-escaped", "PreToolUse", LS.replace("tool_name", "tool\\u005fname"), "own", 2, 2)
_case("A5-no-tool", "PreToolUse", "{}", "own", 2, 2)
_case("A6-over-the-limit", "PreToolUse", BIG, "own", 2, 2, says="larger than")
LATE = "stdin did not close before the deadline"
_case("A6-never-closes", "PreToolUse", LS[:20], "own", 2, 2, open=True, says=LATE)
_case("A6a", "PreToolUse", INSTALL, "own", 2, 0, "no-tmp", kind=SILENT)
_case("A6b", "PreToolUse", LS, "own", 2, 2, "no-tmp")
for _tools in ("no-head", "no-grep", "no-tr", "no-git", "hang-git", "hang-grep"):
    _case(f"A6c-{_tools}", "PreToolUse", INSTALL, "own", 2 if _tools == "no-head" else 0, 0, _tools, kind=SILENT)
    _case(f"A6d-{_tools}", "PreToolUse", LS, "own", 2, 2, _tools)
# the search for a python took all the time there was
_case("A10-no-time-install", "PreToolUse", INSTALL, "own", 2, 0, kind=SILENT, seconds=-1)
_case("A10-no-time", "PreToolUse", LS, "own", 2, 2, seconds=-1)
_case("A7-other-field", "PreToolUse", _pre("Bash", command="ls", description=WINGET), "own", 2, 2)
_case("A7-other-tool", "PreToolUse", _pre("Write", command=WINGET), "own", 2, 2)
_case("A7-over-the-limit", "PreToolUse", _pre("Bash", command=WINGET, x="b" * 16384), "own", 2, 2)

# U: PreToolUse, unarmed
for _repo in ("none", "committed", "folder", "unborn", "unowned"):
    _case(f"U1-{_repo}", "PreToolUse", INSTALL, _repo, 0, 0, kind=SILENT)
_case("U1-hang-git", "PreToolUse", INSTALL, "committed", 0, 0, "hang-git", kind=SILENT)
for _name, _call in (("bash", LS), ("powershell", PS)):
    _case(f"U2-{_name}", "PreToolUse", _call, "folder", 0, 0)
    _case(f"U2-{_name}-no-git", "PreToolUse", _call, "folder", 0, 0, "no-git")
    _case(f"U3-{_name}", "PreToolUse", _call, "none", 0, 0)
    _case(f"U3-{_name}-detached", "PreToolUse", _call, "detached", 0, 0)
    _case(f"U4-{_name}", "PreToolUse", _call, "unborn", 0, 0)
    _case(f"U5-{_name}", "PreToolUse", _call, "committed", 2, 2)
    _case(f"U9-{_name}", "PreToolUse", _call, "subfolder", 0, 0)
    for _repo in ("unowned", "missing-commit", "missing-tree", "badgit"):
        _case(f"U8-{_name}-{_repo}", "PreToolUse", _call, _repo, 0, 2)
    for _tools in ("no-git", "crash-git", "hang-git"):
        _case(f"U8-{_name}-{_tools}", "PreToolUse", _call, "none", 0, 2, _tools)
if not h.WINDOWS and shutil.which("jq"):
    _case("U6", "PreToolUse", LS, "committed", 0, 2, "jq")
    _case("U7", "PreToolUse", _pre("Bash", command="deploy-prod"), "committed", 2, 2, "jq")
_case("U23-no-time", "PreToolUse", LS, "none", 0, 0, seconds=-1)
_case("U10-write", "PreToolUse", _write(), "none", 0, 0)
_case("U10-edit", "PreToolUse", _write(tool="Edit"), "none", 0, 0)
_case("U10-empty", "PreToolUse", _write(""), "none", 0, 0)
_case("U10-long", "PreToolUse", _write(content="a" * 40000), "none", 0, 0)
_case("U11-other-plugin", "PreToolUse", _write("other:reviewer"), "none", 0, 0)
_case("U11-general", "PreToolUse", _write("general-purpose"), "none", 0, 0)
for _role in ("pm", "crew:pm", "CREW:PM", "explorer", "researcher", "crew:reviewer", "security"):
    _case(f"U12-{_role.replace(':', '-')}", "PreToolUse", _write(_role), "none", 2, 2)
_case("U12-edit", "PreToolUse", _write("reviewer", tool="Edit"), "none", 2, 2)
_case("U12-long", "PreToolUse", _write("pm", content="a" * 40000), "none", 2, 2)
_case("U12-compact", "PreToolUse", json.dumps(json.loads(_write("pm")), separators=(",", ":")), "none", 2, 2)
_case("U13-session-relay", "PreToolUse", _write("crew:session-relay"), "none", 0, 2)
_case("U13-blanks", "PreToolUse", _write(" reviewer "), "none", 0, 2)
_case("U13-blank-after-crew", "PreToolUse", _write("crew: pm"), "none", 0, 2)
_case("U13-no-break-space", "PreToolUse", _raw('"agent_type": "\u00a0pm"'), "none", 0, 2)
_case("U13a", "PreToolUse", _raw('"agent_type":\r\n  "pm"\n'), "none", 2, 2)
_case("U13b", "PreToolUse", json.dumps(json.loads(_write()), indent=2), "none", 0, 0)
for _name, _value in (("null", "null"), ("number", "7"), ("list", '["pm"]')):
    _case(f"U14-{_name}", "PreToolUse", _raw(f'"agent_type": {_value}'), "none", 2, 2)
_case("U14a-letter", "PreToolUse", _raw('"agent_type": "p\\u006d"'), "none", 0, 2)
_case("U14a-quote", "PreToolUse", _raw('"agent_type": "pm\\""'), "none", 0, 2)
_case("U15-pm-first", "PreToolUse", _raw('"agent_type": "pm", "agent_type": "x"'), "none", 2, 2)
_case("U15-pm-last", "PreToolUse", _raw('"agent_type": "x", "agent_type": "pm"'), "none", 0, 2)
_case("U16", "PreToolUse", _raw('"agent\\u005ftype": "pm"'), "none", 0, 2)
_case("U16a", "PreToolUse", _raw('"agent\\u005ftype"\n: "pm"'), "none", 0, 2)
for _name, _content in (("json", '{"a": 1}'), ("role", '{"agent_type": "pm"}'), ("escape", '{"\u00e9": "caf\\u00e9"}'),
                        ("hidden", '{"agent\\u005ftype": "pm"}')):
    _case(f"U17-{_name}", "PreToolUse", _write(content=_content), "none", 0, 0)
for _tool in ("MultiEdit", "NotebookEdit"):
    _case(f"U18-{_tool}", "PreToolUse", _write("reviewer", tool=_tool), "none", 0, 2)
    _case(f"U18-{_tool}-null", "PreToolUse", _raw('"agent_type": null', _tool), "none", 0, 2)
    _case(f"U19-{_tool}", "PreToolUse", _write(tool=_tool), "none", 0, 0)
    _case(f"U19-{_tool}-other", "PreToolUse", _write("general-purpose", tool=_tool), "none", 0, 0)
_case("U20", "PreToolUse", _pre("Read", "pm", file_path="a"), "none", 0, 0)
_case("U21-missing", "PreToolUse", "{}", "none", 0, 2)
_case("U21-twice", "PreToolUse", '{"tool_name": "Read", ' + LS[1:], "none", 0, 2)
_case("U21-escaped", "PreToolUse", LS.replace("tool_name", "tool\\u005fname"), "none", 0, 2)
_case("U22-empty", "PreToolUse", "", "none", 0, 2)
_case("U22-cut-off", "PreToolUse", _write()[:-1], "none", 0, 2)
_case("U22-nul", "PreToolUse", _write() + "\0", "none", 0, 2)
_case("U22-nul-late", "PreToolUse", _write(content="a" * 40000)[:-1] + "\0}", "none", 0, 2)
_case("U23-over-the-limit", "PreToolUse", BIG, "none", 0, 2, says="larger than")
_case("U23-never-closes", "PreToolUse", LS[:20], "none", 0, 2, open=True, says=LATE)
_case("U23-never-closes-long", "PreToolUse", _write(content="a" * 40000)[:-1], "none", 0, 2, open=True,
      says=LATE)
_case("U23a", "PreToolUse", INSTALL, "none", 0, 0, "no-tmp", kind=SILENT)
_case("U23b-bash", "PreToolUse", LS, "none", 0, 2, "no-tmp")
_case("U23b-write", "PreToolUse", _write(), "none", 0, 2, "no-tmp")
for _tools in ("no-head", "no-grep", "no-tr", "hang-grep"):
    _case(f"U23c-{_tools}", "PreToolUse", INSTALL, "none", 0, 0, _tools, kind=SILENT)
for _tools in ("no-grep", "no-tr", "hang-grep", "crash-grep"):
    _case(f"U23d-{_tools}", "PreToolUse", _write(), "none", 0, 2, _tools)
_case("U23d-no-head", "PreToolUse", _write(content="a" * 40000), "none", 0, 2, "no-head")


# P: UserPromptSubmit
def _prompt(text):
    return json.dumps({"session_id": "s-1", "hook_event_name": "UserPromptSubmit", "prompt": text})


for _repo, _armed in (("own", 2), ("none", 0)):
    for _name in ("crew:approve", "crew:confirm-config", "crew:allow-run"):
        _case(f"P1-{_repo}-{_name[5:]}", "UserPromptSubmit", _prompt(f"please run /{_name} T-1"), _repo, 2, 2,
              says="nothing was recorded")
    _case(f"P1-{_repo}-crash-grep", "UserPromptSubmit", _prompt("hi"), _repo, 0, _armed, "crash-grep")
    for _name, _data in (("plain", _prompt("hello")), ("approve", _prompt("approve T-1")), ("empty", ""),
                         ("cut-off", _prompt("hello")[:-1])):
        _case(f"P2-{_repo}-{_name}", "UserPromptSubmit", _data, _repo, 0, 0)
    _case(f"P3-{_repo}-over-the-limit", "UserPromptSubmit", _prompt("a" * (LIMIT + 10)), _repo, _armed, _armed)
    _case(f"P3-{_repo}-never-closes", "UserPromptSubmit", _prompt("a")[:-1], _repo, _armed, _armed, open=True)


# S: Stop
def _stop(active=None, message="done"):
    payload = {"session_id": "s-1", "hook_event_name": "Stop", "last_assistant_message": message}
    text = json.dumps(payload)
    return text if active is None else text[:-1] + f', "stop_hook_active"{active}}}'


for _repo, _armed in (("own", 2), ("crewdir", 0), ("machine", 0), ("linked", 0)):
    _case(f"S1-{_repo}", "Stop", _stop(": false"), _repo, _armed, 2)
    _case(f"S2-{_repo}", "Stop", _stop(": true"), _repo, 0, 0, says="nothing was verified")
_case("S1-missing", "Stop", _stop(), "own", 2, 2)
# with no temporary folder, or a tool missing, whether this Stop continues one cannot be told
_case("S2-no-tmp", "Stop", _stop(": true"), "own", 2, 2, "no-tmp", says="no temporary directory")
for _name, _today in (("grep", 2), ("sed", 0), ("tr", 2)):
    _case(f"S2-no-{_name}", "Stop", _stop(": true"), "own", _today, 2, f"no-{_name}", says="nothing was verified")
_case("S2-compact", "Stop", _stop(":true"), "own", 0, 0, says="nothing was verified")
_case("S2a-blanks", "Stop", _stop(":  true"), "own", 2, 0, says="nothing was verified")
_case("S2a-line-break", "Stop", _stop(":\n true"), "own", 2, 0, says="nothing was verified")
_case("S3-true-twice", "Stop", _stop(': true, "stop_hook_active": true'), "own", 0, 2)
_case("S3-true-and-false", "Stop", _stop(': true, "stop_hook_active": false'), "own", 0, 2)
_case("S3-hidden", "Stop", _stop(': true, "stop_hook\\u005factive": false'), "own", 0, 2)
_case("S4", "Stop", _stop(": false", '"stop_hook_active": true'), "own", 2, 2)
_case("S5-empty", "Stop", "", "own", 2, 2)
_case("S5-cut-off", "Stop", _stop(": false")[:-1], "own", 2, 2)
_case("S5-over-the-limit", "Stop", _stop(": true", "a" * (LIMIT + 10)), "own", 2, 2)
_case("S5-never-closes", "Stop", _stop(": false")[:-1], "own", 2, 2, open=True)
_case("S6", "Stop", _stop(": false", WINGET), "own", 2, 2)
for _name, _data in (("fresh", _stop(": false")), ("continuing", _stop(": true")), ("empty", ""),
                     ("over-the-limit", _stop(": false", "a" * (LIMIT + 10)))):
    _case(f"S-unarmed-{_name}", "Stop", _data, "none", 0, 0)

# N and X: the events that cannot block, and Codex
for _repo in ("own", "none"):
    for _source in ("startup", "compact"):
        _case(f"N1-{_repo}-{_source}", "SessionStart", json.dumps({"source": _source}), _repo, 0, 0, kind=ANSWER)
    for _event in ("PostToolUse", "SubagentStart", "Notification", "PreCompact"):
        _case(f"N2-{_repo}-{_event}", _event, json.dumps({"session_id": "s-1"}), _repo, 0, 0)
    _case(f"N2-{_repo}-empty", "PostToolUse", "", _repo, 0, 0)
    for _event in ("UserPromptSubmit", "PostToolUse", "SubagentStart"):
        _case(f"X1-{_repo}-{_event}", _event, _prompt("run /crew:approve T-1"), _repo, 0, 0, codex=True)
    _case(f"X1-{_repo}-SessionStart", "SessionStart", "{}", _repo, 0, 0, codex=True, kind=ANSWER)

# 4.4: a python3 that starts and runs nothing; the payload is left unread
for _event, _data, _armed_after in (("PreToolUse", LS, 2), ("Stop", _stop(": false"), 2), ("Stop", _stop(": true"), 0),
                                    ("UserPromptSubmit", _prompt("hello"), 0)):
    for _code in (2, 3, 103):
        _name = f"E-{_event}-{'continuing-' if _data == _stop(': true') else ''}{_code}"
        _case(f"{_name}-own", _event, _data, "own", 2, _armed_after, f"exits-{_code}")
        _case(f"{_name}-none", _event, _data, "none", 2 if _code == 2 else 0,
              2 if (_event, _code) == ("PreToolUse", 2) else 0, f"exits-{_code}")
_case("E-role-103", "PreToolUse", _write("pm"), "none", 0, 2, "exits-103")
_case("E-map-3", "PreToolUse", LS, "committed", 0, 2, "exits-3")
_case("E-install-2", "PreToolUse", INSTALL, "none", 0, 0, "exits-2", kind=SILENT)
# a python3 that hangs is a fault, not a missing Python: an armed repo refuses the install command too
_case("E-install-hang-own", "PreToolUse", INSTALL, "own", 2, 2, "hang-python3", kind="as-it-was")
_case("E-install-hang-none", "PreToolUse", INSTALL, "none", 0, 0, "hang-python3", kind="as-it-was")
_case("E-install-103-no-tmp", "PreToolUse", INSTALL, "own", 0, 0, "exits-103", kind=SILENT, tmpdir="gone")
_case("E-prompt-40k-2", "UserPromptSubmit", _prompt("a" * 40000), "none", 2, 0, "exits-2")
_case("E-write-40k-2", "PreToolUse", _write(content="a" * 40000), "none", 2, 2, "exits-2")
_case("E-prompt-over-the-limit-2", "UserPromptSubmit", _prompt("a" * (LIMIT + 10)), "none", 2, 2, "exits-2")
_case("E-cut-off-3", "Stop", _stop(": true")[:-1], "none", 0, 0, "exits-3")
_case("E-session-start-2", "SessionStart", "{}", "none", 2, 0, "exits-2", kind=ANSWER)
# the payload was read, whole or in part, so the status may be the dispatcher's own: today's answer stands
_case("E-read-2", "UserPromptSubmit", _prompt("hello"), "none", 2, 2, "reads-2", kind="as-it-was")
_case("E-read-3-own", "Stop", _stop(": true"), "own", 2, 2, "reads-3", kind="as-it-was")
_case("E-read-3-none", "PreToolUse", LS, "none", 0, 0, "reads-3", kind="as-it-was")
_case("E-part-read-2", "UserPromptSubmit", _prompt("hello"), "none", 2, 2, "part-2")
_case("E-part-read-3-own", "UserPromptSubmit", _prompt("hello"), "own", 2, 2, "part-3")
# a known gap ADR 0009 accepts: an exit 0 is trusted
_case("E-exits-0", "PreToolUse", LS, "own", 0, 0, "exits-0", kind=SILENT)

# Every row whose refusal goes, and why. Nothing else may.
LOOSER = {
    "A6a": "the install command passes with no temporary folder", "A6c-no-head": "and with no `head`",
    "A10-no-time-install": "and when the search for a python used the whole deadline",
    "S2a-blanks": "a continuing Stop is one however it is spaced", "S2a-line-break": "the same",
    **{f"E-{name}": "a python3 that runs nothing decides nothing" for name in (
        "session-start-2", "prompt-40k-2", "Stop-2-none", "UserPromptSubmit-2-none", "Stop-continuing-2-none",
        "UserPromptSubmit-2-own", "UserPromptSubmit-3-own", "UserPromptSubmit-103-own",
        "Stop-continuing-2-own", "Stop-continuing-3-own", "Stop-continuing-103-own")},
}


# --- the states ------------------------------------------------------------------------------------

def _git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=root,
                          check=True, capture_output=True, text=True, timeout=60).stdout.strip()


def _put(root, name, text):
    path = os.path.join(root, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _drop_object(root, sha):
    path = os.path.join(root, ".git", "objects", sha[:2], sha[2:])
    os.chmod(path, 0o666)
    os.remove(path)


OFF = json.dumps({"scope": {"mode": "off"}, "guards": {"cloudGuard": "off", "envGuard": "off", "roleWrites": "off"}})


def build(state, base):
    """(project folder, its environment) for one repository state."""
    root, home = os.path.join(base, "r"), os.path.join(base, "home")
    os.makedirs(os.path.join(home, ".claude"))
    os.makedirs(root)
    env = {}
    if state != "folder":
        _git(root, "init", "-q", "-b", "main")
    if state not in ("folder", "unborn"):
        _put(root, "src/app.py", "x = 1\n")
        if state in ("committed", "subfolder"):
            _put(root, ".crew/verify.json", json.dumps(rgh.VERIFY))
        _git(root, "add", "-A", "-f")
        _git(root, "commit", "-qm", "one")
    if state == "committed":
        shutil.rmtree(os.path.join(root, ".crew"))
    elif state in ("own", "alloff"):
        _put(root, ".crew/config.json", json.dumps(rgh.ARMED_CONFIG) if state == "own" else OFF)
    elif state == "crewdir":
        os.makedirs(os.path.join(root, ".crew"))
    elif state == "crewfile":
        _put(root, ".crew", "")
    elif state == "dangling":
        os.makedirs(os.path.join(root, ".crew"))
        os.symlink(os.path.join(base, "gone.json"), os.path.join(root, ".crew", "config.json"))
    elif state in ("machine", "machine-off"):
        _put(home, ".claude/crew/config.json", "{}" if state == "machine" else OFF)
    elif state == "linked":
        _git(root, "worktree", "add", "-q", "-b", "linked", os.path.join(base, "linked"))
        root = os.path.join(base, "linked")
    elif state == "detached":
        _git(root, "checkout", "-q", "--detach")
    elif state == "unowned":
        env.update(_unowned(root, home))
    elif state == "missing-commit":
        _drop_object(root, _git(root, "rev-parse", "HEAD"))
    elif state == "missing-tree":
        _drop_object(root, _git(root, "rev-parse", "HEAD^{tree}"))
    elif state == "badgit":
        _remove_tree(os.path.join(root, ".git"))
        os.makedirs(os.path.join(root, ".git"))
    elif state == "unsearchable":
        os.chmod(root, 0o600)
    cwd = root if state != "unsearchable" else base
    if state == "subfolder":
        root = cwd = os.path.join(root, "src")
    elif state == "noproject":
        root = os.path.join(base, "gone")
    env.update(HOME="" if state == "nohome" else home, USERPROFILE=home, CLAUDE_PROJECT_DIR=root)
    return cwd, env


def _unowned(root, home):
    """The environment in which git takes `root` for another user's. A system config with safe.directory=* (a CI
    runner has one) would undo that, so it is left out, and git is asked."""
    env = {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1", "GIT_CONFIG_NOSYSTEM": "1"}
    asked = subprocess.run(["git", "ls-tree", "HEAD"], cwd=root, env=dict(rgh.env_for(root, home), **env),
                           capture_output=True, text=True, timeout=60, check=False)
    assert asked.returncode == 128 and "dubious ownership" in asked.stderr, asked
    return env


def _remove_tree(root):
    """git writes its objects read-only, and Windows does not remove such a file."""
    for folder, _, files in os.walk(root):
        for name in files:
            os.chmod(os.path.join(folder, name), 0o666)
    shutil.rmtree(root)


def _stub(folder, name, body):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, 0o755)


def tools_path(state, base):
    """A PATH with no python that works. Windows cannot hide one tool, so `no-X` there is one that answers 127."""
    stubs = os.path.join(base, "stubs")
    kind, _, name = state.partition("-")
    if kind in ("hang", "crash"):
        _stub(stubs, name, "exec sleep 60" if kind == "hang" else "exit 2")
    elif kind in ("exits", "reads", "part"):
        read = {"exits": "", "reads": "cat >/dev/null\n", "part": "dd bs=10 count=1 >/dev/null 2>&1\n"}[kind]
        _stub(stubs, "python3", f"{read}exit {name}")
    missing = name if kind == "no" and name != "tmp" else None
    if h.WINDOWS:
        if missing:
            _stub(stubs, missing, "exit 127")
        top = os.path.dirname(os.path.dirname(os.path.dirname(BASH)))
        real = os.pathsep.join([os.path.join(top, "usr", "bin"), os.path.join(top, "cmd")])
    else:
        real = os.path.join(base, "bin")
        os.makedirs(real)
        for tool in NEEDED + ["dd"] + (["jq"] if state == "jq" else []):
            found = shutil.which(tool)
            if found and tool != missing:
                os.symlink(found, os.path.join(real, tool))
    return os.pathsep.join([stubs, real]) if os.path.isdir(stubs) else real


def _tmpdir_only_mktemp(path):
    """`path` with a `mktemp -d` that asks for a folder in TMPDIR and nowhere else. macOS's own prefers the user's
    folder under /var/folders, which is always there, so a TMPDIR that is gone does not stop it. The real mktemp
    still does the work, and fails by itself."""
    real = shutil.which("mktemp", path=path)
    folder = os.path.join(os.path.dirname(path.split(os.pathsep)[0]), "tmpdir-only")
    _stub(folder, "mktemp", '[ "$*" = "-d" ] || exit 64\n' + f'exec "{real}" -d "$TMPDIR/tmp.XXXXXXXXXX"')
    return os.pathsep.join([folder, path])


def _assert_no_temp_folder(env, cwd):
    """The state itself: the launcher's own `mktemp -d`, with its PATH and TMPDIR, makes nothing."""
    made = subprocess.run([BASH, "-c", "mktemp -d"], env=env, cwd=cwd, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL, check=False)
    assert made.returncode not in (0, 126, 127) and made.stdout == "", (
        f"TMPDIR={env['TMPDIR']} is not there, and mktemp -d still answered: {made}")


def launch(event, data, cwd, env, path, tmpdir, *, codex=False, never_closes=False, seconds=None, scripts=None):
    """(exit, stdout, stderr, seconds taken) of the launcher."""
    full = rgh.env_for(cwd, env.get("HOME") or cwd, path=path)
    full.update(env, TMPDIR=tmpdir)
    if not os.path.isdir(tmpdir):
        if sys.platform == "darwin":
            full["PATH"] = _tmpdir_only_mktemp(path)
        _assert_no_temp_folder(full, cwd)
    if seconds:
        full["CREW_HOOK_DEADLINE"] = str(int((time.time() + seconds) * 1000))
    argv = [BASH, (scripts or SCRIPTS).replace("\\", "/") + "/crew-hook.sh", event]
    argv += ["--harness", "codex"] if codex else []
    data = data.encode("utf-8") if isinstance(data, str) else data
    started = time.monotonic()
    code, out, err = None, b"", b""
    if not never_closes:
        done = subprocess.run(argv, input=data, capture_output=True, env=full, cwd=cwd, timeout=120, check=False)
        code, out, err = done.returncode, done.stdout, done.stderr
    else:
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=full,
                              cwd=cwd) as proc:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                code = proc.wait(timeout=60)
                out, err = proc.stdout.read(), proc.stderr.read()
            finally:
                proc.kill()
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), time.monotonic() - started


class World:
    """The repositories and tool folders, each built once. Nothing the table runs may change them."""

    def __init__(self, base):
        self.base, self.repos, self.paths = str(base), {}, {}

    def repo(self, state):
        if state not in self.repos:
            self.repos[state] = build(state, os.path.join(self.base, "repo-" + state))
        return self.repos[state]

    def path(self, state):
        if state not in self.paths:
            self.paths[state] = tools_path(state, os.path.join(self.base, "tools-" + state))
        return self.paths[state]

    def run(self, case, scripts=None):
        cwd, env = self.repo(case.repo)
        tmpdir = os.path.join(self.base, "tmp")
        os.makedirs(tmpdir, exist_ok=True)
        if case.tools == "no-tmp" or case.opts.get("tmpdir"):
            tmpdir = os.path.join(self.base, "gone", "tmp")
        never_closes = case.opts.get("open", False)
        return launch(case.event, case.data, cwd, env, self.path(case.tools), tmpdir, scripts=scripts,
                      codex=case.opts.get("codex", False), never_closes=never_closes,
                      seconds=4 if never_closes else case.opts.get("seconds", DEADLINE.get(case.tools)))


@pytest.fixture(scope="module", name="world")
def _world(tmp_path_factory):
    return World(tmp_path_factory.mktemp("nopy"))


# --- the table's tests -----------------------------------------------------------------------------

@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_the_launcher_gives_the_tables_answer(case, world):
    code, out, err, took = world.run(case)

    assert code == case.after, err
    assert took < 25
    if case.kind == ANSWER:
        assert json.loads(out)["systemMessage"].startswith(REQUIRED)
        return
    assert out == ""
    if case.kind == SILENT:
        assert err == ""
    elif case.kind == "as-it-was":
        assert REQUIRED not in err
    else:
        assert REQUIRED in err and case.opts.get("says", "") in err, err


def test_a_refusal_is_lost_only_where_the_table_says_so():
    names = [case.name for case in CASES]
    lost = {case.name for case in CASES if case.today == 2 and case.after == 0}

    assert len(names) == len(set(names))
    assert lost == set(LOOSER)


def test_the_answers_leave_nothing_behind(world):
    """No transcript copy, no skeleton handoff, no log and no temporary folder (C6)."""
    for name in ("A2-own", "S1-own", "N2-own-PreCompact", "U5-bash", "U23-over-the-limit", "E-cut-off-3"):
        world.run(next(case for case in CASES if case.name == name))
    cwd, env = world.repo("own")
    launch("Stop", "{" + "a" * (LIMIT + 10), cwd, env, world.path("plain"), os.path.join(world.base, "tmp"),
           codex=True)

    root = world.repo("own")[0]
    assert sorted(os.listdir(root)) == [".crew", ".git", "src"]
    assert os.listdir(os.path.join(root, ".crew")) == ["config.json"]
    assert os.listdir(os.path.join(world.base, "tmp")) == []


def test_no_exit_trap_is_there_for_a_watchdog_to_inherit():
    """bash 5.3 ran an inherited one in about 1 of 160 children ended right after their fork, so the temporary
    folder went while the launcher still used it. That is too rare to wait for here."""
    text = h.read_text(os.path.join(SCRIPTS, "crew-hook.sh"))
    stop = text.split("_unwatch() {", 1)[1].split("\n}", 1)[0]
    traps = r"^[ \t]*(trap\b.*)$"
    assert re.findall(traps, text, re.MULTILINE) == re.findall(traps, stop, re.MULTILINE) == [
        "trap '' PIPE", "trap - PIPE"]


# --- what the launcher no longer does --------------------------------------------------------------

@pytest.fixture(scope="module", name="marked")
def _marked(tmp_path_factory):
    """A copy of the scripts in which every wrapper only says that it was started, and lets everything through."""
    base = tmp_path_factory.mktemp("marked")
    scripts, marks = str(base / "scripts"), str(base / "marks")
    shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("_test", "__pycache__"))
    os.makedirs(marks)
    for name in {row.script for row in crew_hook.TABLE}:
        with open(os.path.join(scripts, name), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(f"#!/usr/bin/env bash\n: > '{marks}/{name}'\nexit 0\n".replace("\\", "/"))
    return scripts, marks


ROW_CALLS = {"PreToolUse": [LS, PS, _write(), _write(tool="Edit"), _write(tool="MultiEdit"),
                            _write(tool="NotebookEdit")],
             "UserPromptSubmit": [_prompt("/crew:approve T-1")], "Stop": [_stop(": false")]}


@pytest.mark.parametrize("event", crew_hook.EVENTS)
def test_every_guard_event_in_the_table_is_refused_without_python(event, world, marked):
    """An armed repo is refused each call a guard row would see, and no wrapper is started for any event."""
    scripts, marks = marked
    cwd, env = world.repo("own")
    calls = ROW_CALLS.get(event, ["{}"])
    rows = [row for row in crew_hook.TABLE if row.event == event and row.guard]
    tools = {json.loads(call).get("tool_name", "") for call in calls}
    assert all(set(row.matcher.split("|")) <= tools for row in rows if row.matcher)

    codes = [launch(event, call, cwd, env, world.path("plain"), world.base, scripts=scripts)[0] for call in calls]

    assert codes == [2 if event in crew_hook.BLOCKING_EVENTS else 0] * len(calls)
    assert os.listdir(marks) == []


def test_a_write_of_seven_megabytes_is_answered_in_time(world):
    cwd, env = world.repo("none")
    line = 'x = {"a": "\\u0041"}\n'
    answers = []
    for role in (None, "pm"):
        data = _write(role, content=line * (7 * 1024 * 1024 // (len(line) + 8)))
        code, _, err, took = launch("PreToolUse", data, cwd, env, world.path("plain"), world.base)
        assert took < 15, took
        answers.append(code)

    assert answers == [0, 2], err


# --- the launcher's own lists against the ones they stand for ---------------------------------------

def test_the_launchers_roles_are_the_write_guards_deny_list_and_pm():
    text = h.read_text(os.path.join(SCRIPTS, "crew-hook.sh"))
    listed = re.search(r"^RESTRICTED_ROLES='([^']+)'$", text, re.MULTILINE).group(1).split("|")

    assert len(listed) == len(set(listed))
    assert set(listed) == role_write_guard._DENY_ROLES | {role_write_guard._PM_ROLE}  # pylint: disable=protected-access


MAP_STATES = ("none", "committed", "unborn", "subfolder", "detached", "unowned", "missing-commit", "missing-tree")


@pytest.mark.parametrize("state", MAP_STATES)
def test_the_launcher_and_the_promote_gate_agree_on_whether_there_is_a_map(state, world):
    """The gate starts at the project folder; `ls` is no deploy, so it refuses only a map it cannot tell about."""
    cwd, env = world.repo(state)
    probe = ("import sys; sys.path.insert(0, sys.argv[1]); import _promote_gate as gate\n"
             "try:\n    print('map' if gate.committed_map() else 'none')\n"
             "except BaseException:\n    print('unknown')\n")
    full = dict(rgh.env_for(cwd, env["HOME"]), **env)
    gate = subprocess.run([shutil.which("python3") or "python", "-c", probe, SCRIPTS], cwd=cwd, env=full, timeout=60,
                          capture_output=True, text=True, check=True).stdout.split()[-1]

    code = launch("PreToolUse", LS, cwd, env, world.path("plain"), world.base)[0]

    assert (code == 0) is (gate == "none"), gate


@pytest.mark.parametrize("state", ["gitfile-broken", "gitfile-unowned", "gitfile-no-git"])
def test_a_config_source_the_wrappers_could_not_tell_is_armed(state, world, tmp_path):
    """crew_repo_config_dir says `unknown` only beside a `.git` file, and the launcher counts that file as armed."""
    cwd, env = build("linked", str(tmp_path / "w"))
    path = world.path("no-git" if state == "gitfile-no-git" else "plain")
    if state == "gitfile-broken":
        os.remove(os.path.join(cwd, ".git"))  # hidden on Windows, so it cannot be opened for writing
        _put(cwd, ".git", "gitdir: /nowhere\n")
    elif state == "gitfile-unowned":
        env = dict(env, **_unowned(cwd, env["HOME"]))
    common = os.path.join(SCRIPTS, "_common.sh").replace("\\", "/")
    full = dict(rgh.env_for(cwd, env["HOME"], path=path), **env)
    source = subprocess.run([BASH, "-c", f'. "{common}"; crew_repo_config_dir .; echo "$CREW_CFG_SOURCE"'], cwd=cwd,
                            env=full, capture_output=True, text=True, timeout=60, check=True).stdout.strip()

    code = launch("PreToolUse", LS, cwd, env, path, world.base)[0]

    assert (source, code) == ("unknown", 2)


# --- the pre-compact record ------------------------------------------------------------------------

def _record(root, session="s-1"):
    path = crew_resume.precompact_path(root, session)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"trigger": "manual", "at": int(time.time())}, handle)
    return path


def _manual(root, session="s-1"):
    return crew_resume._compact_was_manual(root, session)  # pylint: disable=protected-access


def _compact(session='"session_id": "s-1"', cwd=None):
    parts = [part for part in (session, None if cwd is None else f'"cwd": {json.dumps(cwd)}') if part]
    return '{"hook_event_name": "PreCompact", "trigger": "auto"' + "".join(", " + part for part in parts) + "}"


COMPACT = {
    "C1": ('"session_id": "s-1"', {"s-1"}), "C2-missing": ("", {"s-1", "s-2"}),
    "C2-empty": ('"session_id": ""', {"s-1", "s-2"}),
    "C2a-twice": ('"session_id": "s-9", "session_id": "s-1"', {"s-1", "s-2"}),
    "C2b-escaped-value": ('"session_id": "s\\u002d1"', {"s-1", "s-2"}),
    "C2b-escaped-key": ('"session\\u005fid": "s-1"', {"s-1", "s-2"}),
}


@pytest.mark.parametrize("repo", ["none", "own", "linked"])
@pytest.mark.parametrize("name", sorted(COMPACT))
def test_a_compaction_removes_the_record_that_could_start_a_resume(name, repo, world, tmp_path):
    session, gone = COMPACT[name]
    cwd, env = build(repo, str(tmp_path / "w"))
    for each in ("s-1", "s-2"):
        _record(cwd, each)
        assert _manual(cwd, each)

    code, out, err, _ = launch("PreCompact", _compact(session, cwd), cwd, env, world.path("plain"), world.base)

    assert (code, out) == (0, ""), err
    assert {each for each in ("s-1", "s-2") if not _manual(cwd, each)} == gone
    # removed, not only marked: a mark is for a record that could not be removed
    assert {each for each in ("s-1", "s-2") if not os.path.exists(crew_resume.precompact_path(cwd, each))} == gone
    assert not os.path.exists(os.path.join(cwd, ".work"))


@pytest.mark.parametrize("session", ['"session_id": "s-1"', ""], ids=["one", "all"])
def test_a_record_that_cannot_be_removed_is_marked(session, world, tmp_path):
    cwd, env = build("none", str(tmp_path / "w"))
    path = crew_resume.precompact_path(cwd, "s-1")
    os.makedirs(path)  # a folder, which rm -f leaves

    launch("PreCompact", _compact(session, cwd), cwd, env, world.path("plain"), world.base)

    assert os.path.isfile(crew_resume.stuck_path(cwd, "s-1"))
    os.rmdir(path)
    _record(cwd)
    assert not _manual(cwd)


@pytest.mark.parametrize("tools", ["no-git", "no-tmp", "no-grep"])
def test_a_compaction_that_cannot_ask_git_or_read_the_payload_clears_what_it_can(tools, world, tmp_path):
    cwd, env = build("none", str(tmp_path / "w"))
    _record(cwd)
    old = os.path.join(cwd, ".work", "crew", "precompact-s-1.json")
    _put(cwd, ".work/crew/precompact-s-1.json", "{}")
    tmpdir = os.path.join(str(tmp_path), "gone") if tools == "no-tmp" else world.base

    code, _, err, _ = launch("PreCompact", _compact(cwd=cwd), cwd, env, world.path(tools), tmpdir)

    assert code == 0 and not _manual(cwd), err
    if tools == "no-git":
        assert not os.path.exists(old) and "git could not name" in err


def test_a_compaction_in_another_checkout_clears_both(world, tmp_path):
    cwd, env = build("none", str(tmp_path / "a"))
    other, _ = build("none", str(tmp_path / "b"))
    _record(cwd)
    _record(other)

    launch("PreCompact", _compact(cwd=other), cwd, env, world.path("plain"), world.base)

    assert not _manual(cwd) and not _manual(other)


def test_a_compaction_whose_folder_cannot_be_read_says_so(world, tmp_path):
    cwd, env = build("none", str(tmp_path / "a"))
    _record(cwd)
    data = _compact()[:-1] + ', "cwd": "/tmp/caf\\u00e9"}'

    code, _, err, _ = launch("PreCompact", data, cwd, env, world.path("plain"), world.base)

    assert code == 0 and not _manual(cwd)
    assert "folder it names was not checked" in err


# --- the deploy marker (D9) ------------------------------------------------------------------------

def test_a_deploy_marker_outlives_a_session_start_without_python_and_is_then_asked_about(world, tmp_path):
    cwd, env = build("own", str(tmp_path / "w"))
    marker = os.path.join(cwd, ".crew", ".deploy-in-flight")
    _put(cwd, ".crew/verify.json", '{"rules": []}')
    _put(cwd, ".crew/.deploy-in-flight", "qa abc123\n")
    plain = world.path("plain")

    launch("SessionStart", '{"source": "startup"}', cwd, env, plain, world.base)
    assert os.path.exists(marker)
    assert launch("PreToolUse", INSTALL, cwd, env, plain, world.base)[0] == 0
    # Python is there now and the same session goes on
    code, _, err, _ = launch("Stop", _stop(": false"), cwd, env, None, world.base)
    assert code == 2 and "DEPLOY NOT RECORDED" in err

    _put(cwd, ".work/PROMOTIONS.md", "| env | sha | result |\n| qa | abc123 | ok |\n")
    _, _, err, _ = launch("Stop", _stop(": false"), cwd, env, None, world.base)
    assert "DEPLOY NOT RECORDED" not in err

    _put(cwd, ".crew/.deploy-in-flight", "qa def456\n")
    launch("SessionStart", '{"source": "startup"}', cwd, env, None, world.base)
    assert not os.path.exists(marker)
