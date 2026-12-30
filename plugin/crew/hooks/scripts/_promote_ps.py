#!/usr/bin/env python3
"""What the promotion gate reads differently when the command is PowerShell (CLDDEV-333).

`_promote_gate.py --language powershell` uses this module where promote-gate.ps1
and the bash reading differ: the directory a command runs from, the wording of
an unreadable map, and PowerShell's own notion of a path. Everything the two
languages share (the dispatch reader, the github rule, the verdict, the review
search) stays in the modules both already call.

Nothing here is reached by a live PowerShell call yet: promote-gate.ps1 is still
the hook for the PowerShell tool. Until it is retired, a rule changed in one of
the two is changed in the other, and test_promote_gate_powershell_parity.py
compares them.

    records(command)                          the directory records, in promote-gate.ps1's order
    environments(command, head_map, dirty)    [name, ...], or None when the map gates nothing
"""
import json
import os
import re
import shutil
import subprocess
import unicodedata

import _promote_match
import _promote_tree

MAP = _promote_match.MAP

# --------------------------------------------------------------------------
# which directory the deploy runs from

# A token: double-quoted, single-quoted, or a word. Unlike bash's, a backtick
# does not end the word: it is PowerShell's escape character, and a word that
# holds one is a word the gate does not read (see _value).
_TOKEN = r"""(?:"([^"]*)"|'([^']*)'|([^\s;&|()]+))"""
_CD = re.compile(r"\s*(?:cd|chdir|sl|Set-Location|pushd|Push-Location)(?:\s+-(?:Literal)?Path)?\s+"
                 + _TOKEN + r"\s*(?:&&|;)", re.IGNORECASE)
_MIDCD = re.compile(r"""(?:^|(?<=[\s;&|(){}'"`]))"""
                    r"(?:cd|chdir|sl|Set-Location|pushd|popd|Push-Location|Pop-Location)"
                    r"""(?=$|[\s;&|)'"`])""", re.IGNORECASE)
# Case-sensitive, and with no `=`: `$env:GIT_DIR = 'x'` counts.
_GITDIR = re.compile(r"--git-dir\b|--work-tree\b|\bGIT_DIR\b|\bGIT_WORK_TREE\b")
_TOOLDIR = re.compile(r"(?:^|(?<=[\s(;&|/`'\"]))(?:env\b[^;&|\n]*?\s(?:-C|--chdir\b)"
                      r"|g?make\b[^;&|\n]*?\s(?:-C|--directory\b))|-WorkingDirectory\b",
                      re.IGNORECASE)
_GIT = re.compile(r"""(?:^|(?<=[\s(;&|/`'"]))git(?:\.exe)?(?=$|[\s;&|)'"`])""", re.IGNORECASE)
_ARG = re.compile(r"\s+" + _TOKEN)


def _value(match):
    """The token's text, and whether PowerShell would expand it: a `$` or a
    backtick in anything but single quotes."""
    dq, sq, bare = match.groups()
    if sq is not None:
        return sq, False
    text = dq if dq is not None else bare
    return text, ("$" in text or "`" in text)


def executed(command):
    """Per character: True where PowerShell EXECUTES the text (unquoted, or
    inside `$(...)` even within double quotes), and True where it is inside
    `$(...)`. The twin of _promote_tree.executed with the backtick as the escape
    character: a backslash escapes nothing here, and a backtick opens nothing."""
    out = [True] * len(command)
    sub = [False] * len(command)
    stack = ["U"]           # U unquoted, S single, D double, X $( )
    i = 0
    while i < len(command):
        c, top = command[i], stack[-1]
        out[i] = top in ("U", "X")
        sub[i] = top == "X"
        if top == "S":
            if c == "'":
                stack.pop()
        elif c == "`":
            if i + 1 < len(command):
                out[i + 1] = out[i]
            i += 2
            continue
        elif top == "D" and c == '"':
            stack.pop()
        elif command.startswith("$(", i):
            stack.append("X")
            out[i + 1] = True
            i += 2
            continue
        elif top in ("U", "X") and c == "'":
            stack.append("S")
            out[i] = False
        elif top in ("U", "X") and c == '"':
            stack.append("D")
            out[i] = False
        elif top == "X" and c == ")":
            stack.pop()
        i += 1
    return out, sub


def _git_records(command, match):
    """git's global options after one `git` word. A `bad` token is the whole
    subject of the refusal, as promote-gate.ps1 words it."""
    pos, dirs = match.end(), []
    while True:
        arg = _ARG.match(command, pos)
        if not arg:
            break
        text, expands = _value(arg)
        if expands:
            return [("bad", f"'git {text}'")]
        if not text.startswith("-"):
            break
        if text in ("-C", "-c"):
            given = _ARG.match(command, arg.end())
            if not given:
                return [("bad", f"'git {text}' with no value")]
            value, expands = _value(given)
            if text == "-C":
                if expands or value == "-":
                    return [("bad", f"'{value}'")]
                dirs.append(value)
            pos = given.end()
            continue
        if text.startswith(("--git-dir", "--work-tree")):
            return [("gitdir", text)]
        if text not in _promote_tree._GIT_FLAGS:  # pylint: disable=protected-access
            return [("bad", f"'git global option {text}'")]
        pos = arg.end()
    if len(dirs) > 1:
        return [("bad", "git -C given more than once")]
    return [("C", dirs[0])] if dirs else [("bare", "")]


def records(command):
    """Every record for a PowerShell `command`, in the order promote-gate.ps1
    acts on them (the first refusal is the one printed). The kinds are
    _promote_tree.records's, and `expanded`: a directory of the leading chain
    the shell would expand."""
    out, pos = [], 0
    while True:
        match = _CD.match(command, pos)
        if not match:
            break
        text, expands = _value(match)
        out.append(("expanded" if expands or text == "-" else "cd", text))
        pos = match.end()
    for match in _MIDCD.finditer(command[pos:]):
        out.append(("midcd", match.group(0).strip()))
    for match in _GITDIR.finditer(command):
        out.append(("gitdir", match.group(0)))
    for match in _TOOLDIR.finditer(command):
        out.append(("midcd", match.group(0).strip()))
    live, sub = executed(command)
    for match in _GIT.finditer(command):
        if not live[match.start()]:
            out.append(("bad", "'git' inside quoted text"))
            continue
        for kind, text in _git_records(command, match):
            out.append(("Crun" if kind == "C" and not sub[match.start()] else kind, text))
    for match in _promote_tree._HEX.finditer(command):  # pylint: disable=protected-access
        out.append(("hex", match.group(0)))
    return out


def resolve_dir(base, target):
    """The path of `target` as PowerShell's Set-Location reaches it from `base`, or
    '' when it is no directory. LOGICAL, never physical: PowerShell keeps a link's
    own name, so `..` after a link is the directory the link is in. Resolving the
    link first would judge a tree the deploy does not run in. No MSYS conversion:
    `/c/work` is `\\c\\work` on the current drive to PowerShell, never `C:/work`."""
    home = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME") or os.path.expanduser("~")
    if target == "~":
        target = home
    elif target.startswith(("~/", "~\\")):
        target = os.path.join(home, target[2:])
    if os.name == "nt" and re.match(r"[\\/](?![\\/])", target):
        # Rooted, with no drive: the command's current drive, which is `base`'s.
        # promote-gate.ps1 reads it on the project's; where the two differ the
        # directory is could-not-tell.
        if os.path.splitdrive(base)[0].lower() != os.path.splitdrive(os.getcwd())[0].lower():
            return ""
    path = os.path.abspath(
        target if os.path.isabs(target) or re.match(r"[\\/]|[A-Za-z]:", target)
        else os.path.join(base, target))
    return path if os.path.isdir(path) else ""


def is_pattern(path):
    """Test-Path without -LiteralPath, which promote-gate.ps1 uses for the runbook
    and the approval marker, reads these as a wildcard: never the file so named."""
    return re.search(r"[*?\[`]", path) is not None


# --------------------------------------------------------------------------
# the map

def fold(text):
    """_promote_match.fold, plus the characters .NET's OrdinalIgnoreCase folds
    and it keeps (the Greek letters with iota subscript, onto their title case),
    so this never matches less than promote-gate.ps1 does."""
    return "".join(c.upper() if len(c.upper()) == 1 else c.title() if len(c.title()) == 1 else c
                   for c in text)


def _refuse(why):
    raise _promote_match.Unreadable(why, 4)


def _parse(text, unparsed):
    """The JSON of `text`; refused where a key repeats, exactly or ignoring case."""
    try:
        return json.loads(text, object_pairs_hook=_promote_match.no_case_twins)
    except _promote_match.CaseTwins as exc:
        why = str(exc).replace("it contains", "contains").replace("which one is policy",
                                                                  "which value is policy")
        _refuse(f"{unparsed[0]} {why}.")
    except (ValueError, RecursionError) as exc:
        _refuse(f"{unparsed[1]} {exc}")
    return None


def _check_names(envs, where):
    for name in envs:
        if _promote_match.bad_name(name):
            shown = "".join("?" if unicodedata.category(c) == "Cc" else c for c in name)
            _refuse(f"{where} has the environment name `{shown}`, which is empty, holds a control "
                    "character or holds a comma - a name the gate cannot report or record.")
    same = _promote_match.same_names(envs)
    if same:
        _refuse(f"{where} {same}.")


def _committed_deploys(cfg):
    """Every command a committed entry declares, read as leniently as
    promote-gate.ps1 reads it: each string counts, whatever sits beside it."""
    found = []
    for entry in cfg if isinstance(cfg, list) else [cfg]:
        declared = _promote_match.deploy_of(entry) if isinstance(entry, dict) else []
        found += declared if isinstance(declared, list) else [declared]
    return [d for d in found if isinstance(d, str) and d]


def _working_deploys(name, cfg):
    """The commands one working entry declares; a malformed entry refuses the map."""
    where = f"environment `{name}` in .crew/verify.json"
    if not isinstance(cfg, dict):
        _refuse(f"{where} is not an object.")
    keys = {_promote_match.fold(key): value for key, value in cfg.items()}
    github = keys.get("GITHUB")
    if "GITHUB" in keys and not isinstance(github, dict) and not (
            isinstance(github, list) and github and all(isinstance(e, dict) for e in github)):
        _refuse(f"{where} has a `github` that is not an object or a non-empty list of objects.")
    if isinstance(keys.get("REQUIREHUMAN"), (list, dict)):
        _refuse(f"{where} has a `requireHuman` that is a list or an object, not true or false.")
    declared = keys.get("DEPLOY", [])
    if declared is None:
        _refuse(f"{where} has a `deploy` that is not a command or a list of commands (it is null).")
    declared = [declared] if isinstance(declared, str) else declared
    if not isinstance(declared, list) or not all(isinstance(d, str) for d in declared):
        _refuse(f"{where} has a `deploy` that is not a command or a list of commands.")
    return [d for d in declared if d]


def _matching(command, envs, deploys):
    """The environments of `envs` whose declared deploy `command` contains. A
    command that is not a string cannot be compared, so it is refused."""
    hits = []
    for name, cfg in envs.items():
        declared = deploys(name, cfg)
        if declared and not isinstance(command, str):
            raise Uncomparable(name)
        if any(fold(d) in fold(command) for d in declared):
            hits.append(name)
    return hits


class Uncomparable(Exception):
    """The command is not text, so environment `args[0]` cannot be ruled out."""


def _committed_map(blob):
    git = shutil.which("git")
    code, data = 127, b""
    if git is not None:
        try:
            shown = subprocess.run([git, "cat-file", "blob", blob], capture_output=True, check=False,
                                   timeout=10, stdin=subprocess.DEVNULL)
            code, data = shown.returncode, shown.stdout
        except (OSError, subprocess.SubprocessError):
            pass
    where = "the committed .crew/verify.json"
    if code != 0:
        _refuse(f"{where} could not be read (git cat-file exited {code}).")
    doc = _parse(data.decode("utf-8-sig", errors="replace"), (where, f"{where} does not parse:"))
    # No `environments` key declares none, as in the working map (CLDDEV-378).
    envs = _promote_match.get_ci(doc, "environments", {}) if isinstance(doc, dict) else None
    if not isinstance(envs, dict):
        _refuse(f"{where} holds no object of environments.")
    _check_names(envs, where)
    return envs


def environments(command, head_map="", map_dirty=""):
    """Every environment `command` deploys to, in map order; None when the map
    declares no `environments` at all and is clean, so nothing is gated. Raises
    _promote_match.Unreadable with promote-gate.ps1's wording."""
    text = command.replace("\r", "").rstrip("\n") if isinstance(command, str) else command
    hits = []
    if map_dirty and head_map:
        hits = _matching(text, _committed_map(head_map), lambda _name, cfg: _committed_deploys(cfg))
    if not os.path.exists(MAP):
        return hits
    unread = ".crew/verify.json could not be read or parsed, so no pre-deploy check ran."
    try:
        with open(MAP, encoding="utf-8-sig", errors="replace") as handle:
            raw = handle.read()
    except OSError as exc:
        _refuse(f"{unread} {exc}")
    doc = _parse(raw, (MAP, unread))
    if not isinstance(doc, dict):
        _refuse(".crew/verify.json does not hold a JSON object.")
    declared = any(_promote_match.fold(key) == "ENVIRONMENTS" for key in doc)
    if not declared:
        return hits if hits or map_dirty else None
    envs = _promote_match.get_ci(doc, "environments", None)
    if not isinstance(envs, dict):
        _refuse("`environments` in .crew/verify.json is not an object, so no environment can be "
                "read out of it.")
    if hits:
        return hits
    _check_names(envs, ".crew/verify.json")
    return _matching(text, envs, _working_deploys)
