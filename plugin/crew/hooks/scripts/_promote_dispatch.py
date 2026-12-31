#!/usr/bin/env python3
"""promote-gate's dispatch matcher (T-0062): is a workflow dispatch the deploy
of an environment `.crew/verify.json` declares?

Both promote gates run this after their containment match, whatever it found,
and gate every environment it names too (group review r2). It reads the
command and every declared `deploy` with T-0009's dispatch reader,
`crew_dispatch.dispatch_read` -- the reader `cloud_guard.py` uses, never a
second one -- so `gh workflow run <wf> -f environment=x` and its REST twin, `gh api -X POST`
on the workflow's dispatch endpoint with `-f 'inputs[environment]=x'`, reach
the same environment.

    python3 _promote_dispatch.py "<command>"     (cwd: the project dir)
    python3 _promote_dispatch.py --shell powershell -   (L-0664: the command
            on stdin, read as PowerShell; promote-gate.ps1's call)

stdout, one record per line, tab-separated:

    env<TAB><name>    the command deploys to <name> (several: all apply)
    block<TAB><why>   could not tell, or a declared workflow fitting no
                      single environment: the gate blocks, naming <why>

and nothing at all when the command is not a deploy this reads: no declared
deploy is a dispatch, the command sends no dispatch, or it dispatches a
workflow file no declared deploy names. Exit 0 whenever it ran; anything else
is a crash, which the gate blocks on as "this is not a pass".

THE RULE.
- A declared deploy is a dispatch when the reader reads one in it. Each
  `$(...)` or backtick substitution in a DECLARED string becomes one
  placeholder word that string does not otherwise hold (`SUBSTITUTED`, or
  `SUBSTITUTED1`, ...), and an input whose declared value is that word is
  not compared (`-f ref=$(git rev-parse HEAD)`); a literal `SUBSTITUTED`
  written in the map is compared like any value. The command judged gets no such
  treatment: a substitution there is could-not-tell.
- Workflow names compare after dropping a leading `.github/workflows/`, and
  only names ending `.yml`/`.yaml`; a numeric id or a display name cannot be
  compared with a file name, so it is could-not-tell (U2).
- A dispatch of a declared workflow is the deploy of every environment whose
  declared dispatch names it and whose declared literal inputs all appear in
  the command with the same value; extra inputs are allowed (U3). Exactly one
  environment must fit. None, or several, blocks.
- The `environment` input is a selector, not an extra (L-0948): a command that
  gives it where a declared dispatch does not list it fits only the environment
  of that name (case ignored), so a development or qa dispatch is never read
  as the production deploy whose declaration omits `environment`; with no
  environment of that name declared it is could-not-tell, which blocks.
- One dispatch gives `environment` once. Two `environment` fields, in any
  flag spelling or letter case, are could-not-tell and are never retried; and
  a declared deploy is not stripped for the retry while what follows it on
  its own command still spells one (`<the dev deploy> -f
  environment=production`).
- Could not tell, which blocks: a dispatch-shaped command the reader refuses;
  a command input the reader cannot name or read; one input given two
  values; a workflow that is not a file name; a declared dispatch the reader
  itself cannot read. A map that declares no dispatch sees no change (U4).
- With the map dirty (`CREW_MAP_DIRTY`), the committed map (`CREW_HEAD_MAP`,
  a blob id) is matched first, as the containment match does.
- A line that cannot send a dispatch (`_could_send_a_dispatch`) is not read at
  all, so a variable on it is not could-not-tell.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

import _promote_match
import crew_dispatch
import crew_guards

PLACEHOLDER = "SUBSTITUTED"
SELECTOR = "environment"
_WORKFLOW_DIR = ".github/workflows/"


class Block(Exception):
    """The gate must block, for the reason carried. `records`: what the
    ordinary reading had found when one of `_ps_restarts` blocked."""

    records = ()


class Selector(Block):
    """The command selects an `environment` no declared deploy of its
    workflow names (L-0948)."""


def fold(text):
    """The promote gate's case fold for the map's keys."""
    return "".join(c.upper() if len(c.upper()) == 1 else c for c in text)


def get_ci(obj, name, default):
    keys = [k for k in obj if fold(k) == fold(name)]
    return obj[keys[0]] if keys else default


def placeholder(text):
    """The placeholder word for `text`: PLACEHOLDER, numbered past any
    spelling `text` already holds, so a literal value is never mistaken
    for a substitution."""
    word, count = PLACEHOLDER, 0
    while word in text:
        count += 1
        word = f"{PLACEHOLDER}{count}"
    return word


def substitute(text, word=PLACEHOLDER):
    """`text` with each `$(...)` and backtick substitution outside single
    quotes replaced by `word`. An unbalanced one is left as written, so the
    reader refuses the declared string (could not tell)."""
    out, i, quoted = [], 0, False
    while i < len(text):
        char = text[i]
        if char == "'":
            quoted = not quoted
        elif not quoted and text.startswith("$(", i):
            depth, j = 1, i + 2
            while j < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
            if depth == 0:
                out.append(word)
                i = j
                continue
        elif not quoted and char == "`":
            end = text.find("`", i + 1)
            if end != -1:
                out.append(word)
                i = end + 1
                continue
        out.append(char)
        i += 1
    return "".join(out)


def workflow_file(scope, whose):
    """The scope's workflow as a comparable file name, or Block."""
    named = scope.get("workflow")
    if named is None or scope.get("extra"):
        raise Block(f"{whose} names no single workflow")
    name = named[len(_WORKFLOW_DIR):] if named.startswith(_WORKFLOW_DIR) else named
    if not name.endswith((".yml", ".yaml")):
        raise Block(f"{whose} names the workflow `{named}`, which is not a "
                    "file name (an id or a display name cannot be compared "
                    "with a declared workflow file)")
    return name


def command_inputs(scope):
    """`{name: value}` for the command's inputs, or Block."""
    got = {}
    selectors = [name for name, _value, _why in scope.get("inputs", [])
                 if fold(name) == fold(SELECTOR)]
    if len(selectors) > 1:
        # One dispatch, two `environment` fields: which one the workflow gets
        # is gh's business, and a declared deploy stripped from the line would
        # leave the other unread. Never retried (`Selector`).
        raise Selector("the command gives the input `environment` two values, "
                       "or the same one twice, so which environment it deploys "
                       "cannot be told. Give it once")
    for name, value, why in scope.get("inputs", []):
        if value is None or name == "*":
            raise Block(f"the command's input cannot be read: {why}")
        if got.get(name, value) != value:
            raise Block(f"the command gives the input `{name}` two values")
        got[name] = value
    return got


def declared(envs):
    """Every declared dispatch as `(env, scope)`, plus the declared deploys
    the reader cannot read, as `(env, command, why)`."""
    found, unsure = [], []
    for env, cfg in envs.items():
        if not isinstance(cfg, dict):
            continue
        deploys = get_ci(cfg, "deploy", [])
        deploys = [deploys] if isinstance(deploys, str) else deploys
        if not isinstance(deploys, list):
            continue
        for command in deploys:
            if not isinstance(command, str) or not command.strip():
                continue
            word = placeholder(command)
            kind, why, scopes = crew_dispatch.dispatch_read(
                substitute(command, word), "bash")
            if kind == "unsure":
                unsure.append((env, command, why))
            found += [(env, dict(scope, placeholder=word)) for scope in scopes]
    return found, unsure


def fits(scope_inputs, decl, env=None):
    """Whether every literal input the declared dispatch gives is in the
    command with the same value.

    L-0948: the `environment` input is a SELECTOR, not an extra. A command
    that gives one the declared dispatch does not list fits only the
    environment of that very name, so `-f environment=development` is never
    read as the production deploy whose declaration leaves `environment` out."""
    if SELECTOR in scope_inputs and env is not None and not any(
            name == SELECTOR for name, _value, _why in decl.get("inputs", [])):
        if fold(scope_inputs[SELECTOR]) != fold(env):
            return False
    for name, value, why in decl.get("inputs", []):
        if value is None or name == "*":
            raise Block(f"a declared deploy's input cannot be read: {why}")
        if value == decl["placeholder"]:
            continue
        if scope_inputs.get(name) != value:
            return False
    return True


def match(scopes, envs, label):
    """The environments the command's dispatches deploy to under one map."""
    found, unsure = declared(envs)
    if unsure:
        env, command, why = unsure[0]
        raise Block(f"the deploy `{env}` declares in {label} looks like a "
                    f"workflow dispatch crew cannot read ({why}): `{command}`")
    names = {}
    for env, decl in found:
        names.setdefault(workflow_file(decl, f"the deploy `{env}` declares"),
                         []).append((env, decl))
    hits = []
    for scope in scopes:
        workflow = workflow_file(scope, "the command")
        if workflow not in names:
            continue
        inputs = command_inputs(scope)
        fit = sorted({env for env, decl in names[workflow] if fits(inputs, decl, env)})
        if len(fit) != 1:
            which = ("no declared environment" if not fit else
                     "more than one declared environment (" + ", ".join(fit) + ")")
            # Only when NO declared deploy of the workflow names the selected
            # environment (by its name or its own `environment` input): a
            # mismatch on another input is the plain message (L-0948 r1 NIT).
            chosen = inputs.get(SELECTOR)
            known = chosen is not None and any(
                fold(env) == fold(chosen) or any(
                    name == SELECTOR and value == chosen
                    for name, value, _why in decl.get("inputs", []))
                for env, decl in names[workflow])
            named = (f" (the command selects environment `{chosen}`, "
                     "which no declared deploy of this workflow names: declare "
                     "that environment's deploy with the same input)"
                     if not fit and chosen is not None and not known else "")
            # A command that selects an environment and fits none never takes
            # the retry that strips declared deploys (L-0948 r2 BLOCK): the
            # remainder would read as no dispatch and leave only containment's
            # substring hit to judge it.
            raise (Selector if not fit and chosen is not None else Block)(
                        f"the dispatch of `{workflow}` fits {which} in {label}"
                        f"{named}, so which environment's preconditions apply "
                        "cannot be told. Give the inputs a declared deploy "
                        "gives, literally")
        hits += [env for env in fit if env not in hits]
    return hits


def committed_envs():
    blob = os.environ.get("CREW_HEAD_MAP")
    if not (os.environ.get("CREW_MAP_DIRTY") and blob):
        return None
    git = shutil.which("git")
    if git is None:
        raise Block("the deploy map is uncommitted and git is not on PATH")
    proc = subprocess.run([git, "cat-file", "blob", blob], capture_output=True,
                          check=False, timeout=10, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise Block("the committed .crew/verify.json could not be read")
    # The strict reader the gates use: a duplicate key keeps the last value
    # under plain json, which is not the map the gate matched (round 13, F3).
    return get_ci(json.loads(proc.stdout.decode("utf-8-sig", errors="replace"),
                             object_pairs_hook=_promote_match.no_case_twins),
                  "environments", {})


def working_envs():
    if not os.path.exists(".crew/verify.json"):
        return None
    with open(".crew/verify.json", encoding="utf-8-sig", errors="replace") as fh:
        return get_ci(json.load(fh, object_pairs_hook=_promote_match.no_case_twins),
                      "environments", {})


_STRIPPED = "\x00"


def without_declared(command, maps, tails=None):
    """`command` with every declared deploy it contains (ignoring case, as
    the gates' containment match reads it) replaced by the word `true`.
    `tails`, a list, is given what follows each one on its own command: the
    text up to the next `;`, newline, `&` or `|`, or to the end of `command`
    when a quote stands in between (the separator may be inside it)."""
    texts = set()
    for _label, envs in maps:
        for cfg in envs.values():
            if isinstance(cfg, dict):
                deploys = get_ci(cfg, "deploy", [])
                deploys = [deploys] if isinstance(deploys, str) else deploys
                if isinstance(deploys, list):
                    texts.update(d for d in deploys if isinstance(d, str) and d.strip())
    for text in sorted(texts, key=len, reverse=True):
        folded, needle = fold(command), fold(text)
        at = folded.find(needle)
        while at != -1:
            command = command[:at] + _STRIPPED + command[at + len(text):]
            folded = fold(command)
            at = folded.find(needle, at + len(_STRIPPED))
    if tails is not None:
        for piece in command.split(_STRIPPED)[1:]:
            tail = re.split(r"[;\n&|]", piece, maxsplit=1)[0]
            tails.append(piece if re.search(r"[\"'`]", tail) else tail)
    return command.replace(_STRIPPED, "true")


def decide(command, shell="bash", plain=False):
    """The records to print for `command`, read as `shell` would run it.
    `plain`: read without this file's narrowings (`as_read` says when).

    The gates run this whether or not their containment match found an
    environment (group review r2), and add what it prints. A command holding
    a declared deploy the reader cannot read (`-f ref=$(git rev-parse HEAD)`)
    is read again with each declared deploy it contains replaced by `true`:
    containment already gates that part, and a dispatch in the rest still
    reads, or blocks."""
    maps = [(label, envs) for label, envs in (
        ("the committed .crew/verify.json", committed_envs()),
        (".crew/verify.json", working_envs())) if isinstance(envs, dict)]
    if not any(any(declared(envs)) for _label, envs in maps):
        return []
    try:
        return _decide(command, shell, maps, plain)
    except Selector:
        # L-0948: the command's own `environment` contradicts the declared
        # deploy it contains; stripping that deploy would hide the selector.
        raise
    except Block as why:
        tails = []
        rest = without_declared(command, maps, tails)
        if rest == command or _STRIPPED in command:
            raise
        if any(_SELECTOR_TEXT.search(re.sub(r"[\"'\\`^]", "", tail))
               or "$'" in tail for tail in tails):
            # What follows a stripped deploy on its own command still spells
            # an `environment` field: that deploy is not the whole of the
            # dispatch (`<the dev deploy> -f environment=production`), so
            # containment's hit on it must not be all that judges the line.
            # `$'...'` can spell the word with escapes, so it counts as one.
            raise
        # The rest is read as it was before any narrowing below (`plain`): a
        # line that held a declared deploy gets the reader's own answer for
        # every other word of it.
        return _joined(why.records, _decide(rest, shell, maps, plain=True))


# An `environment` field in a command's text, however the flag before it is
# spelled (`-f`, `-F`, `--field`, `--raw-field`, `inputs[environment]=`).
_SELECTOR_TEXT = re.compile(r"environment\s*\]?\s*=", re.IGNORECASE)


# --- lines that cannot send a dispatch --------------------------------------
#
# The reader refuses any dispatch-shaped line holding a variable, and it
# reads most command words made at run time as dispatch-shaped: `x=$(date);
# echo $x` was could-not-tell. `_Narrow` walks the line with the reader's own
# trigger and drops only the shapes below. It never adds a hit: it answers
# "no" exactly where the reader's trigger did, plus these. Anything else goes
# to the reader unchanged.
#
# - a lone assignment (`x=$(date)`), which runs nothing;
# - a command word made at run time with a flag neither `gh workflow run` nor
#   `gh api` has (`$PHP -l f.php`), or one script file as its only argument
#   (`$PY tool.py`);
# - a script file under a run-time directory (`"$S/run.sh"`);
# - a `gh api` GET of a variable path: a literal start, no field, body or
#   non-GET method, and no second variable word that could add one.
#
# No command-word shape applies when an argument spells part of a dispatch or
# is a code-string flag such as `-c` (`_names_a_dispatch`), or when the line
# says `workflow` or `dispatches`, redirects input (`<`) or pipes into a
# variable.
#
# NOT SEEN (README "Known limit"): a wrapper held in a variable (`$S -n
# $CMD`), a variable holding gh up to a flag that takes the next word as its
# value, and an unquoted variable in a read path or option value that splits
# into flags (`gh api repos/o/r/$P` with P holding ` -X POST`).
# A pipe whose receiving command word is made at run time (`cat f | $SH -s`).
_PIPE_INTO_VARIABLE = re.compile(r"(?<!\|)\|(?!\|)&?\s*(&\s*)?[\"']?[$`({]")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]*\])?\+?=")
_PS_VARIABLE = re.compile(r"\$(\{[^}]*\}|\([^)]*\)|[A-Za-z_][\w:]*|[?$^])")
# The flags `gh workflow run` and `gh api` take. Any other makes gh exit
# before it sends anything.
_GH_SHORT = frozenset("FfrRhXHqtpi")
_GH_VALUED_SHORT = frozenset("FfrRXHqtp")
_GH_VALUED_LONG = frozenset((
    "--field", "--raw-field", "--ref", "--repo", "--method", "--header",
    "--input", "--jq", "--template", "--preview", "--cache", "--hostname"))
_GH_LONG = _GH_VALUED_LONG | frozenset((
    "--json", "--help", "--include", "--paginate", "--slurp", "--silent",
    "--verbose"))
# `gh api` options that cannot make a request send anything.
_API_READ_OPTS = frozenset((
    "-H", "--header", "-q", "--jq", "-t", "--template", "-p", "--preview",
    "-i", "--include", "--paginate", "--slurp", "--silent", "--verbose",
    "--cache", "--hostname", "-X", "--method"))
_SCRIPT_ENDS = (".php", ".py", ".sh", ".ps1", ".js", ".mjs", ".ts", ".rb",
                ".pl")
# Names that run what their arguments say: never "a literal program".
# pylint: disable=protected-access
_NOT_A_PROGRAM = frozenset(("gh", "eval", "find", "parallel", "watch")).union(
    crew_guards._GATE_SHELLS, crew_guards._GATE_PWSH, crew_guards._GATE_OPAQUE,
    crew_guards._FALLBACK_WRAPPERS)
_HOLE = crew_guards._HOLE
# pylint: enable=protected-access


class _Word(str):
    """A PowerShell word made at run time: the reader's hole, keeping the
    text as written so its literal parts can still be seen."""

    raw = ""


def _shape(word):
    """`word` with each run-time part as the reader's hole, literal text
    kept."""
    if not isinstance(word, _Word):
        return str(word)
    shaped = _PS_VARIABLE.sub(_HOLE, word.raw)
    # A splat, or a word made some other way, stays a whole hole.
    return shaped if _HOLE in shaped and not word.raw.startswith("@") else _HOLE


def _names_a_dispatch(args, shell, code_flags=True):
    """True when an argument of a run-time command word is part of how a
    dispatch is spelled, or (`code_flags`) could make the word a shell
    running a string."""
    positionals = crew_dispatch._gh_words(args)[0]  # pylint: disable=protected-access
    if positionals and positionals[0] in ("run", "api", "workflow"):
        return True
    # `$SHELL -c ...`, `"$D/rbash" -lc ...`, `& $ps -Command ...`.
    code = re.compile(r"-[A-Za-z]*c[A-Za-z]*|-(com|enc)\w*",
                      re.IGNORECASE if shell == "powershell" else 0)
    if code_flags and any(code.fullmatch(arg) for arg in args):
        return True
    for arg in args:
        low = arg.lower()
        if re.search(r"\bworkflow\b|dispatches|environment=|inputs\[", low) \
                or low.endswith((".yml", ".yaml")) \
                or crew_dispatch._gh_name(arg):  # pylint: disable=protected-access
            return True
    return False


def _gh_rejects(args):
    """True when `args` hold a literal flag gh's dispatch commands lack."""
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg in ("--", "--%"):
            break
        elif arg.startswith("--"):
            name, sep, _value = arg.partition("=")
            if _HOLE not in name and name not in _GH_LONG:
                return True
            skip = not sep and name in _GH_VALUED_LONG
        elif arg.startswith("-"):
            for index, letter in enumerate(arg[1:], 1):
                if letter == _HOLE:
                    break
                if letter not in _GH_SHORT:
                    return True
                if letter in _GH_VALUED_SHORT:
                    skip = index == len(arg) - 1
                    break
    return False


# A PowerShell statement that opens with an EXPRESSION is never a command:
# PowerShell runs a program only by a literal command word, `&` or `.`, so
# `$x = ...`, `$x.Prop`, `[Environment]::GetEnvironmentVariable(...)`,
# `(...)`, `@{...}`, `{...}`, a number or a quoted string runs nothing by its
# first word. The reader counted that word as "a command word made at run
# time" (the hole) and refused the line. Only the first word is cleared: a
# `gh` or a `workflow` anywhere on the line, a call operator, or a construct
# that launches a program or runs code held in a value keeps the reader's
# answer, as does every other statement of the line (it is judged by its own
# command word).
_PS_EXPRESSION_START = re.compile(
    r"""^(?:
        \$(?:\{[^}]*\}|[A-Za-z_?^$][\w:]*)(?:\.\w|\[|\s*[-+*/%]?=|,|$|\|)  # $x.P $x[0] $x= $x,
      | \[[\w.,\[\] ]+\](?:::|\(|\[|\$|$)                            # [T]::M [T]( [T][U] [T]$x
      | [(@{,'"\d]                                                   # (..) @{..} {..} lists, strings, numbers
    )""", re.VERBOSE)
# The static members a PowerShell expression statement may call and still run
# nothing: a type is cleared by name, never by the shape of the brackets, and
# (round 4) a member by name too: `[Environment]::SetEnvironmentVariable`
# changes where a command word is looked up, `[Environment]::Exit` is not a
# read. `None`: every member of the type computes a value and nothing else.
_PS_ANY = None
_PS_FILE_READS = frozenset((
    "exists", "readalltext", "readalllines", "readallbytes", "readlines",
    "open", "openread", "opentext", "getattributes", "getlastwritetime",
    "getlastwritetimeutc", "getcreationtime", "getcreationtimeutc"))
# Writing a file runs nothing, but a file can be what a command word runs: a
# script, or a module that PowerShell loads by itself the first time a cmdlet
# of that name is called (a module earlier on `PSModulePath` shadows
# `Get-Date`: the author's pwsh 7 probe). So a write is on the list only for
# a line that holds NO cmdlet at all (`_ps_commands_listed`): expressions and
# keywords look no command up.
_PS_FILE_WRITES = frozenset((
    "writealltext", "writealllines", "writeallbytes", "appendalltext",
    "appendalllines", "create", "copy", "move", "delete", "openwrite",
    "createdirectory"))
_PS_STATIC_MEMBERS = (
    (r"environment", frozenset((
        "getenvironmentvariable", "getenvironmentvariables", "newline",
        "machinename", "username", "userdomainname", "osversion", "version",
        "is64bitprocess", "is64bitoperatingsystem", "processorcount",
        "currentdirectory", "systemdirectory", "getfolderpath", "tickcount",
        "processid", "commandline", "getcommandlineargs"))),
    (r"math|convert|string|int|int32|int64|long|double|decimal|bool|boolean|"
     r"byte|char|datetime|timespan|guid|version|uri|regex|array|"
     r"io\.path|text\.[\w.]+", _PS_ANY),
    (r"io\.file", _PS_FILE_READS | _PS_FILE_WRITES),
    (r"io\.directory", frozenset((
        "exists", "getfiles", "getdirectories", "getfilesystementries",
        "enumeratefiles", "enumeratedirectories", "getcurrentdirectory",
        "getparent", "createdirectory"))),  # createdirectory: a write, below
    (r"io\.driveinfo", frozenset(("getdrives", "new"))),
    (r"io\.(?:fileinfo|directoryinfo)|hashtable|psobject|pscustomobject|"
     r"xml\.(?:xmlreadersettings|xmldocument)", frozenset(("new",))),
    (r"security\.principal\.[\w.]+", frozenset(("getcurrent", "new"))),
    (r"xml\.xmlreader", frozenset(("create",))),
)
_PS_STATIC_MEMBERS = tuple(
    (re.compile(r"\[\s*(?:system\.)?(?:" + types + r")\s*\]", re.IGNORECASE),
     members) for types, members in _PS_STATIC_MEMBERS)


def _ps_static_listed(kind, member):
    """True when `[kind]::member` is a static member the whitelist holds."""
    for types, members in _PS_STATIC_MEMBERS:
        if types.fullmatch(kind):
            return members is _PS_ANY or member.lower() in members
    return False
# What keeps a PowerShell line out of the expression rule: a call operator, a
# launcher, or code held in a value. (The reader already treats a line naming
# gh, `workflow` or `dispatches` as dispatch-shaped; that check runs first.)
_PS_RUNS_SOMETHING = re.compile(
    r"&|(?<![\w.$])\.\s+[$\"'(\[]|\|\s*\.\s|"
    r"\b(?:iex|icm|saps|sajb|invoke-\w+|start-\w+|add-type|set-alias|"
    r"new-alias|sal|nal|register-\w+)\b|-comobject|"
    r"scriptblock|\.invoke|\.start\b|::start|diagnostics|\.run\(|\.exec\(|"
    r"shellexecute|wscript|shell\.application|activator|reflection|marshal",
    re.IGNORECASE)
_GH_TOKEN = re.compile(r"(?<![\w.-])gh(?:\.exe|\.cmd)?(?![\w-])", re.IGNORECASE)
# `_PS_RUNS_SOMETHING` names what is known to run a program; a method or a
# type it does not name ran one all the same (`$w.Create($c)`,
# `$t = [powershell]; $t::Create()...`, `$sh.Open($g)`). So the expression
# rule is also held to a WHITELIST over the whole line, and fails closed:
#
# - no call operator, launcher or code-in-a-value word anywhere on the line,
#   quoted or backtick-escaped or not (`& ($g) $a`, `i`ex $c`);
# - every `::` follows a type, and names a member, `_PS_STATIC_MEMBERS` lists
#   (never a variable or a parenthesis: `$t::Start(...)`,
#   `([type]$n)::Start(...)`);
# - every `.Name(` call is one of `_PS_INERT_METHODS`;
# - no member named at run time (`$x.$m($c)`, `$x."Create"($c)`);
# - no word naming a shell, a wrapper or an interpreter (`[void](cmd /c $c)`,
#   `1, (pwsh -c $c)`: the reader lets those run when they stand alone, so
#   the expression word in front of them was all that blocked), and no
#   script or program file (`[IO.File]::WriteAllText('z.ps1', $c); .\z.ps1`).
#
# A line that fails any of them keeps the reader's answer for every word.
_PS_INERT_METHODS = frozenset((
    "tostring", "substring", "read", "adddays", "addhours", "addminutes",
    "addseconds", "addmonths", "addyears", "trim", "trimstart", "trimend",
    "split", "toupper", "tolower", "startswith", "endswith", "contains",
    "indexof", "lastindexof", "padleft", "padright", "equals", "close",
    "dispose"))
_PS_METHOD_CALL = re.compile(r"\.\s*([A-Za-z_]\w*)\s*\(")
_PS_STATIC = re.compile(r"(\[[^\[\]]*\])?\s*::\s*([A-Za-z_]\w*)?")
_PS_DYNAMIC_MEMBER = re.compile(r"(?:(?<!\.)\.|::)\s*[\"'$(]")
_PS_WORD = re.compile(r"(?<![\w$.:-])[A-Za-z_][\w-]*(?![\w:-])")
_PS_RUNNERS = (_NOT_A_PROGRAM - frozenset((".", ":::", "::::"))) | frozenset((
    "python", "python3", "py", "node", "nodejs", "php", "ruby", "perl",
    "deno", "bun", "cscript", "wscript", "mshta", "rundll32", "regsvr32"))
_PS_PROGRAM_FILE = re.compile(
    r"\.(?:ps1|psm1|py|sh|js|mjs|ts|rb|pl|bat|cmd|vbs|wsf|hta|exe|com|lnk|msi)"
    r"(?!\w)", re.IGNORECASE)


# ROUND 4. The rules above judge the expression statements; three lines got
# past them by what an expression statement DEFINES for a literal command
# word elsewhere on the line, which the reader takes at its word:
#
#   $alias:h=('g'+'h'); h ('wor'+'kflow') run deploy.yml ...     an alias
#   $alias:h=$g; [void](h $w run deploy.yml ...)                 the same, cast
#   [IO.File]::WriteAllText($n,'@'+$c); .\x                      a file, then run
#
# On main the expression statement is a hole and the line is could-not-tell.
# So the whitelist now also holds EVERY COMMAND WORD of the line, and fails
# closed (`_ps_commands_listed`):
#
# - the text is plain (`_ps_mask`): ASCII, no backtick, no `#`, no control
#   character, no braced name (`${...}`), every quote opens and closes at a
#   word boundary, none doubled, a here-string only as `@'` newline ...
#   newline `'@` holding no quote.
#   Each string is then replaced by one variable, so no quote is left for
#   this reader and PowerShell to read differently;
# - no provider drive: `$alias:`, `$function:`, `$variable:`, an `alias:`,
#   `function:`, `variable:` or `env:` path in or out of a string, and no
#   assignment to `$env:NAME`
#   (`$env:PATH`, `$env:PATHEXT` change what a command word runs);
# - every command the PowerShell lexer reads in the masked text, at any
#   depth (a parenthesis, `$(...)` in a string, a script block, a hashtable
#   value, after `=`), opens with an expression, with `foreach`, `if`,
#   `elseif` or `else`, or with one of `_PS_SAFE_COMMANDS`: cmdlets that read
#   and print. Any other word in a command position (`h`, `.\x`, `cmd`,
#   `Set-Alias`, `7z`, `try`, `function`) refuses the line;
# - the same is read a second way, without the lexer, and both must agree:
#   every `=` of the masked text, and every `in`, is followed by an
#   expression, a listed keyword or a safe cmdlet (`$x[(1)]=.\x`,
#   `foreach ($i in .\x)`), and so is the first word after every `;`,
#   newline, brace, parenthesis and pipe (`_ps_segments_listed`);
# - a file is written only by a line that holds no cmdlet, and never by a
#   redirection (`>`); `$env:NAME` is only read: no `=`, `++` or `--` after
#   it in its statement, never a `foreach` variable, and nothing is assigned
#   to a parenthesis (`($env:PATH) = ...`). `PSModulePath` decides which
#   module a safe cmdlet's name loads;
# - a script block is only a BODY: after the parenthesis of `foreach`, `if`
#   or `elseif`, after `else`, after `ForEach-Object` or `Where-Object`, or
#   the braces of a hashtable. A block that is a value (`$h = { ... }`,
#   `@{e={ ... }}`, `.ForEach{ ... }`, `-replace 'a', { ... }`) can be handed
#   to the engine's command-lookup hooks, which decide what a safe cmdlet's
#   name runs;
# - `ForEach-Object` and `Where-Object` stand directly before a script
#   block. Bare, they take a member NAME, and `$PSDefaultParameterValues`
#   (which a safe cmdlet can reach: `Get-Content variable:...` hands back the
#   live table) can supply one: `ForEach-Object` then CALLS that method.
#   With the block written, real pwsh 7 runs the block (the author's probe).
#
# A line this passes runs the safe cmdlets and nothing else, so what its
# expressions write or define has no command word to reach.
_PS_SAFE_COMMANDS = frozenset((
    "get-date", "get-content", "get-item", "get-itemproperty",
    "get-itempropertyvalue", "get-childitem", "get-location", "get-process",
    "get-service", "get-winevent", "test-path", "join-path", "split-path",
    "resolve-path", "write-output", "write-host", "select-object",
    "sort-object", "measure-object", "where-object", "foreach-object",
    "format-table", "format-list", "out-string", "out-null", "select-string",
    "convertto-json", "convertfrom-json", "new-object",
    # `whoami` is a program, not a cmdlet: it prints the user name.
    "get-timezone", "whoami"))
# These take a member NAME as well as a script block (`ForEach-Object Invoke`
# calls a method): only the script-block form, which the lexer reads apart.
_PS_BLOCK_ONLY = frozenset(("foreach-object", "where-object"))
_PS_BLOCK_TAKER = re.compile(
    r"(?<![\w-])(?:foreach|where)-object(?![\w-])(?![ \t]*\{)", re.IGNORECASE)
_PS_KEYWORDS_READ = frozenset(("foreach", "if", "elseif", "else"))
_PS_NEW_ARRAY = re.compile(r"(?:byte|char|int|string|object)\[\]", re.IGNORECASE)
_PS_ASSIGNS = frozenset(("=", "+=", "-=", "*=", "/=", "%=", "??="))
_PS_NUMBER = r"-?\d+(?:\.\d+)?"
# A bare word that can open a statement without being a command name: a
# number or a list of them, the `-Name` left of a command the lexer split at
# a brace, `@` before a hashtable.
_PS_OPENER = re.compile(
    _PS_NUMBER + r"(?:(?:,|\.\.)" + _PS_NUMBER + r")*(?:,[$\[].*)?|"
    r"-[A-Za-z]+|@", re.DOTALL)
# A bare word that is an operand or an operator, never a command name. Not
# for a first word: `%` and `?` there are `ForEach-Object` and `Where-Object`.
_PS_OPERAND = re.compile(
    r"[$\[].*|" + _PS_OPENER.pattern + r"|[-+*/%,!]", re.DOTALL)
# Every type literal of the line, cast or static: `[Windows.Markup.XamlReader]
# $x` runs what the text says with no `::` on the line. An attribute
# (`[ValidateScript({...})]`) and a generic type are not in this form at all.
_PS_TYPE_OPENS = re.compile(r"\[\s*[A-Za-z_]")
_PS_TYPE = re.compile(r"\[\s*[A-Za-z_][\w.]*(?:\[\s*\])?\s*\]")
_PS_CASTS = re.compile(
    r"\[\s*(?:system\.)?(?:void|string|int|int32|int64|long|double|decimal|"
    r"bool|boolean|byte|char|object|datetime|timespan|guid|version|uri|regex|"
    r"array|hashtable|pscustomobject|ordered|xml)(?:\[\s*\])?\s*\]",
    re.IGNORECASE)
_PS_SCOPES = frozenset(("env", "script", "global", "local", "private", "using"))
_PS_QUALIFIED = re.compile(r"\$([A-Za-z_]\w*):")
_PS_ENV = re.compile(r"\$env:\w+", re.IGNORECASE)
_PS_ENV_SET = re.compile(r"=|\+\+|--")
_PS_GROUP_SET = re.compile(r"[)}][ \t]*(?:[-+*/%]=|\?\?=|=|\+\+|--)")
_PS_WRITES = re.compile(
    r"(?:io\.file|io\.directory)\s*\]\s*::\s*(?:"
    + "|".join(sorted(_PS_FILE_WRITES)) + r")(?!\w)", re.IGNORECASE)
_PS_NAMES_A_CMDLET = re.compile(
    r"(?<![\w-])(?:" + "|".join(sorted(_PS_SAFE_COMMANDS)) + r")(?![\w-])",
    re.IGNORECASE)
_PS_PROVIDER = re.compile(r"(?<![\w$])(?:alias|function|variable|env)\s*:",
                          re.IGNORECASE)
_PS_UNPLAIN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f`#]")
_PS_VERBATIM = re.compile(r"--%")
_PS_MASK = "$_Q"
_PS_AFTER_EQUALS = re.compile(
    r"(?:=|(?<![\w$.-])in(?=[ \t]))[ \t]*(?![ \t])"
    r"(?:(\n|$|[$\[(@{]|-?\d)|([^\s;|)}\]]*))")
_PS_SEGMENT = re.compile(r"[;\n{}()|]")
# What may stand before a `{`: see "a script block is only a BODY" above.
_PS_BODY = re.compile(
    r"(?:\)\s*|(?<![\w$.-])else\s*|@|"
    r"(?<![\w-])(?:foreach|where)-object[ \t]*)\Z", re.IGNORECASE)
_PS_DEPTH = 24


def _ps_subexpressions(body):
    """The text of each `$(...)` in the double-quoted `body`, or None when
    one is left open or holds a quote."""
    found, at = [], body.find("$(")
    while at != -1:
        depth, end = 1, at + 2
        while end < len(body) and depth:
            depth += {"(": 1, ")": -1}.get(body[end], 0)
            end += 1
        if depth or re.search(r"['\"]", body[at + 2:end - 1]):
            return None
        found.append(body[at + 2:end - 1])
        at = body.find("$(", end)
    return found


def _ps_mask(text):
    """`(masked, nested)` for a PowerShell text whose quotes read one way
    only: `masked` is `text` with every string as the variable `_PS_MASK`,
    `nested` the `$(...)` texts its double-quoted strings hold. None when the
    text is not plain (see ROUND 4 above)."""
    if not text.isascii() or _PS_UNPLAIN.search(text):
        return None
    if _PS_VERBATIM.search(text):
        return None  # a line whose quoting this reader does not model
    if "${" in text:
        return None  # a braced name: `${alias:h}`, `${function:h}`, `${a b}`
    out, nested, i = [], [], 0
    while i < len(text):
        char = text[i]
        if char not in "'\"":
            out.append(char)
            i += 1
            continue
        here = bool(out) and out[-1] == "@"
        if here:
            out.pop()
            if text[i + 1:i + 2] != "\n":
                return None  # `@'` with text after it on the line
            end = text.find("\n" + char + "@", i + 1)
            body = text[i + 2:end] if end > i else ""
            if end == -1 or re.search(r"['\"]", body):
                return None
            after = end + 3
        else:
            end, j = -1, i + 1
            while j < len(text):
                if text[j] == char:
                    end = j
                    break
                if char == '"' and text.startswith("$(", j):
                    depth, j = 1, j + 2
                    while j < len(text) and depth:
                        depth += {"(": 1, ")": -1}.get(text[j], 0)
                        j += 1
                    continue
                j += 1
            if end == -1:
                return None  # a string with no closing quote
            body, after = text[i + 1:end], end + 1
        before = out[-1][-1:] if out else ""
        if before and before not in " \t\n(,=+[{;:|-":
            return None  # a quote glued to a word: `h''`, `$x.'Name'`, `'a''b'`
        if text[after:after + 1] and text[after] not in " \t\n),;]}+|.[=-":
            return None  # a word glued to the closing quote, or a doubled quote
        if char == '"':
            inner = _ps_subexpressions(body)
            if inner is None:
                return None
            nested += inner
        out.append(_PS_MASK)
        i = after
    return "".join(out), nested


def _ps_assigned(word):
    """What follows the first `=` outside brackets in the bare `word`
    (`$b=New-Object` gives `New-Object`), or None when it holds none."""
    depth = 0
    for index, char in enumerate(word):
        if char == "[":
            depth += 1
        elif char == "]":
            depth = max(0, depth - 1)
        elif char == "=" and depth == 0:
            return word[index + 1:]
    return None


def _ps_words_listed(words, hashed):
    """True when the command `words` (`(bare, text)` pairs of a masked text)
    opens with an expression, a listed keyword or a safe cmdlet."""
    if not words:
        return True
    bare, text = words[0]
    rest = words[1:]
    if not bare:
        return _ps_operands_listed(rest, hashed)  # a group: `(...)`, `$(...)`
    if text in _PS_ASSIGNS:
        return _ps_words_listed(rest, hashed)
    low = text.lower()
    if low in _PS_KEYWORDS_READ:
        # `foreach` with no parenthesis after it is `ForEach-Object`.
        return not any(is_bare for is_bare, _text in rest) and (
            bool(rest) or low == "else")
    entry = hashed and re.match(r"[A-Za-z_]\w*=", text)
    if text[:1] in "$[" or entry:
        value = _ps_assigned(text)
        if value is None:
            return _ps_operands_listed(rest, hashed)
        return _ps_words_listed(([(True, value)] if value else []) + rest,
                                hashed)
    if _PS_OPENER.fullmatch(text):
        return _ps_operands_listed(rest, hashed)
    if low not in _PS_SAFE_COMMANDS:
        return False  # a command word the list does not hold
    if low in _PS_BLOCK_ONLY:
        return not rest
    if low == "new-object":
        return len(rest) == 2 and all(is_bare for is_bare, _text in rest) \
            and bool(_PS_NEW_ARRAY.fullmatch(rest[0][1])) and rest[1][1].isdigit()
    return True


def _ps_operands_listed(words, hashed):
    """True when the `words` after an expression's first are operands and
    operators, up to an assignment: what follows that is judged as a command
    (`$x = Get-Date`, `$a, $b = bash -c $c`)."""
    for index, (bare, text) in enumerate(words):
        if not bare:
            continue
        if text in _PS_ASSIGNS:
            return _ps_words_listed(words[index + 1:], hashed)
        if text[:1] in "$[" and _ps_assigned(text) is not None:
            return _ps_words_listed(words[index:], hashed)
        if not _PS_OPERAND.fullmatch(text) and not (
                index == 0 and text == "in"):
            return False  # a name where only an operand can stand
    return True


def _ps_commands_listed(text, depth=0):
    """True when every command of the PowerShell `text`, at any depth, is an
    expression, a listed keyword or a safe cmdlet (see ROUND 4 above)."""
    masked = _ps_mask(text) if depth < _PS_DEPTH else None
    if masked is None:
        return False
    masked, nested = masked
    if any(found.group(1).lower() not in _PS_SCOPES
           for found in _PS_QUALIFIED.finditer(masked)):
        return False  # `$alias:h`, `$function:h`, `$variable:x`
    if not _ps_env_only_read(masked):
        return False  # `$env:PATH = ...`, `foreach ($env:PSModulePath in ...)`
    flat = re.sub(r"[\"'^]", "", text)
    if ">" in masked or (_PS_WRITES.search(flat)
                         and _PS_NAMES_A_CMDLET.search(flat)):
        return False  # a file written beside a cmdlet, or by a redirection
    if _PS_PROVIDER.search(flat):
        return False  # a provider path, quoted or not: `Get-Item 'alias:h'`
    if _PS_BLOCK_TAKER.search(masked):
        return False  # `ForEach-Object` with no script block after it
    if any(not _PS_BODY.search(masked, 0, found.start())
           for found in re.finditer(r"\{", masked)):
        return False  # a script block that is a value, not a body
    for found in _PS_TYPE_OPENS.finditer(masked):
        kind = _PS_TYPE.match(masked, found.start())
        if kind is None or not (_PS_CASTS.fullmatch(kind.group()) or any(
                types.fullmatch(kind.group())
                for types, _members in _PS_STATIC_MEMBERS)):
            return False  # a type literal the lists do not hold, an attribute
    for found in _PS_AFTER_EQUALS.finditer(masked):
        if found.group(1) is None and found.group(2).lower() not in (
                _PS_SAFE_COMMANDS | _PS_KEYWORDS_READ):
            return False  # `=`, or `in`, and then a name that is no safe cmdlet
    if not _ps_segments_listed(masked, "@{" in masked):
        return False
    return _ps_lexed_listed(masked, "@{" in masked, depth) and all(
        _ps_commands_listed(one, depth + 1) for one in nested)


def _ps_env_only_read(masked):
    """True when no statement of `masked` can assign an environment variable:
    after `$env:NAME` its statement holds no `=`, `++` or `--`, none stands
    before it, it is not a `foreach` variable, and no parenthesis or block is
    assigned to."""
    if not _PS_ENV.search(masked):
        return True
    if _PS_GROUP_SET.search(masked):
        return False  # `($env:PATH) = ...`
    for segment in _PS_SEGMENT.split(masked):
        found = _PS_ENV.search(segment)
        if found is None:
            continue
        if _PS_ENV_SET.search(segment, found.end()) or re.search(
                r"\+\+|--", segment[:found.start()]):
            return False  # `$env:X = 1`, `$a, $env:X = 1, 2`, `++$env:X`
        if re.match(r"\s+in\b", segment[found.end():]) \
                and not segment[:found.start()].strip():
            return False  # `foreach ($env:X in ...)`
    return True


def _ps_segments_listed(masked, hashed):
    """The lexer-free reading of `_ps_commands_listed`: True when the first
    word after every `;`, newline, brace, parenthesis and pipe of `masked`
    is an operand, an operator, a member (`.AddDays`), a listed keyword, a
    hashtable key or a safe cmdlet."""
    start, closed = 0, ""
    for found in list(_PS_SEGMENT.finditer(masked)) + [None]:
        end = len(masked) if found is None else found.start()
        words = masked[start:end].split()
        word = words[0] if words else ""
        start = end + 1
        after, closed = closed, "" if found is None else found.group()
        if not word or word[0] in "$[@,!+-" or word[0].isdigit():
            continue
        if after in (")", "}") and (word[0] in "]=:?<>*/%" or (
                word[0] == "." and word[1:2].isalpha())):
            continue  # what follows a group: `(Get-Date).AddDays`, `(1) * 2`
        if word.lower() in _PS_SAFE_COMMANDS | _PS_KEYWORDS_READ:
            continue
        if hashed and re.match(r"[A-Za-z_]\w*=", word):
            continue  # a hashtable key; what follows its `=` is read above
        return False
    return True


def _ps_lexed_listed(masked, hashed, depth):
    """`_ps_commands_listed` for a text that holds no quote."""
    if depth >= _PS_DEPTH:
        return False
    cmds, subs = crew_dispatch._gate_helpers()[5](masked)  # pylint: disable=protected-access
    for cmd in cmds:
        if getattr(cmd, "called", False):
            return False  # `&`, `.`
        words = [(type(word).__name__ == "_Bare", str(word))
                 for word in cmd.words]
        if words and not words[0][0] and 0 not in getattr(cmd, "opens", ()):
            return False  # a first word this reader cannot take apart
        if not _ps_words_listed(words, hashed):
            return False
    return all(_ps_lexed_listed(sub, hashed, depth + 1) for sub in subs)


def _ps_line_runs_nothing(top):
    """True when the PowerShell line `top` passes the whitelist above."""
    flat = re.sub(r"[\"'`^]", "", top)
    if _PS_RUNS_SOMETHING.search(top) or _PS_RUNS_SOMETHING.search(flat):
        return False
    if _PS_DYNAMIC_MEMBER.search(top):
        return False  # a member named at run time
    if _PS_PROGRAM_FILE.search(flat):
        return False  # a script or program file
    if any(word.lower() in _PS_RUNNERS for word in _PS_WORD.findall(flat)):
        return False
    for found in _PS_STATIC.finditer(top):
        if found.group(1) is None:
            return False  # `$t::Start(...)`: the type is held in a value
        if not _ps_static_listed(found.group(1), found.group(2) or ""):
            return False  # a type, or a member, the list does not hold
    if not all(name.lower() in _PS_INERT_METHODS
               for name in _PS_METHOD_CALL.findall(flat)):
        return False
    return _ps_commands_listed(top)


# CLDDEV-365. The usual test for administrator rights,
#
#   ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]
#       ::GetCurrent()).IsInRole('Administrators')
#
# opens with a cast (the hole), calls a method off the inert list and quotes
# its role, which `_ps_mask` refuses inside a string's `$(...)`. None of the
# three rules is loosened: this ONE expression, its types, members and role
# all literal, is read as the number `1`, and only on a line that then passes
# the whole whitelist. It asks Windows a question and runs no program. Taking
# it out removes one pair of quotes with nothing but the role between them,
# so the text on both sides reads as it did.
_PS_ADMIN_CHECK = re.compile(
    r"\([ \t]*\[(?:System\.)?Security\.Principal\.WindowsPrincipal\][ \t]*"
    r"\[(?:System\.)?Security\.Principal\.WindowsIdentity\]::GetCurrent\(\)"
    r"[ \t]*\)\.IsInRole\([ \t]*"
    r"(?:'Administrators?'|\"Administrators?\"|"
    r"\[(?:System\.)?Security\.Principal\.WindowsBuiltInRole\]::Administrator)"
    r"[ \t]*\)", re.IGNORECASE)
_PS_NOT = re.compile(r"(?<![\w$.-])-not\Z", re.IGNORECASE)


def _ps_admin_check_out(command):
    """`command` with each administrator check as the number `1`, or
    `command` itself when one does not stand alone as an expression, or the
    rest of the line is not on the whitelist."""
    out, at = [], 0
    for found in _PS_ADMIN_CHECK.finditer(command):
        before = command[:found.start()].rstrip(" \t")
        if before and before[-1] not in "(=;{\n" and not _PS_NOT.search(before):
            return command  # `$x.Create(...)`, `& (...)`, an argument
        if command[found.end():found.end() + 1] not in tuple(" \t\n;)}") + ("",):
            return command  # a word or a member behind it
        out += [command[at:found.start()], "1"]
        at = found.end()
    if not out:
        return command
    text = "".join(out) + command[at:]
    return text if _ps_line_runs_nothing(text) else command


def _ps_list_from_command(statement):
    """True for a list assigned from a command (`$a, $b = bash -c $c`,
    `[string]$a, ${b} = cmd /c $c`): a comma outside every bracket and quote
    before the first `=`, and a bare word after it."""
    depth, quote, comma = 0, "", False
    for index, char in enumerate(statement):
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and char == ",":
            comma = True
        elif depth == 0 and char == "=":
            return comma and re.match(r"\s*[^\s$(\[@'\"{\d]",
                                      statement[index + 1:]) is not None
    return False


def _ps_statements(top, text):
    """The text of each PowerShell statement of `top` that opens with `text`:
    from the word to the next `;` or newline outside every quote, bracket and
    here-string. `None` when `text` is not found, or is found anywhere but
    at the start of an expression, so the caller does not judge it."""
    found, at = [], top.find(text)
    if at == -1:
        return None
    while at != -1:
        tail = top[at + len(text):at + len(text) + 1]
        if (text[-1].isalnum() or text[-1] == "_") and (
                tail.isalnum() or tail == "_"):
            at = top.find(text, at + 1)  # inside a longer word
            continue
        before = top[:at].rstrip(" \t")
        if before and before[-1] not in ";\n{}()=,]":
            # Not the first word of an expression: `& $x`, `. $x`, `| $x`,
            # an argument of a command. Whatever it is, it is not judged here.
            return None
        depth, i, quote = 0, at, ""
        while i < len(top):
            char = top[i]
            if quote:
                if quote in ("@'", '@"'):
                    if top.startswith("\n" + quote[1] + "@", i):
                        quote, i = "", i + 2
                elif char == "`" and quote == '"':
                    i += 1
                elif char == quote[0] and top[i + 1:i + 2] == quote[0]:
                    i += 1  # '' inside '...' and "" inside "..."
                elif char == quote[0]:
                    quote = ""
            elif char == "@" and top[i + 1:i + 2] in ("'", '"') \
                    and top[i + 2:i + 3] in ("\n", "\r"):
                quote, i = "@" + top[i + 1], i + 1
            elif char in "'\"":
                quote = char
            elif char in "([{":
                depth += 1
            elif char in ")]}":
                depth = max(0, depth - 1)
            elif char in ";\n" and depth == 0:
                break
            i += 1
        found.append(top[at:i])
        at = top.find(text, at + len(text))
    return found or None


def _ps_expression_word(word, top):
    """True when `word`, the first of a PowerShell statement, opens an
    expression that runs nothing (see `_PS_EXPRESSION_START`): every
    statement of the line that opens with it names no gh and holds no
    launcher, call operator or code held in a value. The caller holds the
    whole line to `_ps_line_runs_nothing` first."""
    text =getattr(word, "raw", "") or str(word)
    hashed = re.match(r"^[A-Za-z_]\w*=", text) and "@{" in top
    if not (hashed or _PS_EXPRESSION_START.match(text)):
        return False
    texts =_ps_statements(top, text) or []
    if any(_ps_list_from_command(one) for one in texts):
        return False  # `$a, $b = bash -c $c` runs bash
    return bool(texts) and not any(
        _GH_TOKEN.search(re.sub(r"[\"'`^]", "", one)) for one in texts)


# A bash command word that is one variable (`"$p" tool.py`, `$P -v`) cannot
# be gh when the command binds THAT variable to a program that is not gh.
# Two review rounds showed that a list of the ways bash can rebind a name
# is never complete (`printf -v`, `"export"`, `$_`, IFS, a multi-word value,
# a quoted wrapper...), so the credit is a WHITELIST GRAMMAR that fails
# closed: it is given only when the WHOLE command text, every statement of
# it, reads in the grammar below. One character or word outside it and the
# reader's answer stands (could not tell, as before this rule).
#
#   text       := statement { (";" | newline) statement }
#   statement  := empty | assignment | invocation | loop
#   assignment := NAME "=" program            exactly one word, nothing else
#   invocation := safe { argument } | bound { plain }
#   safe       := one of _G_SAFE, bare        `echo`, `cd`, `cat`...
#   bound      := "$NAME" or $NAME            NAME bound earlier in the text
#   plain      := an argument that is no option, or is one of _G_OPTIONS
#                 (`-V`, `-v`, `--version`, `-h`, `--help`) written out
#   loop       := "for" NAME "in" program {program} (";"|newline)
#                 "do" invocation { (";"|newline) invocation } (";"|newline)
#                 "done"
#   program    := a bare or single-quoted literal path whose last part is
#                 python, python3, python3.12, py, php, php8, node or nodejs
#                 (`.exe` allowed): _G_VALUE and _G_PROGRAM
#   argument   := any run of: bare characters (_G_BARE), '...', "..." holding
#                 no backtick, backslash or `$` but `$NAME` and `$?`, $NAME, $?
#
# NAME is `[A-Za-z_][A-Za-z0-9_]*`, never a name bash or a program gives a
# meaning of its own (`_`, IFS, PATH, PWD, LINES, BASH_ENV...: `_g_special`),
# and is bound ONCE in the whole text (one assignment, or one loop header).
# Outside quotes the alphabet is letters, digits and `_ . / : @ % + , = -`
# plus `$ ' "` as above, blanks, `;` and newline: so no backslash, comment,
# glob, brace, tilde, redirection, pipe, `&`, `&&`, `||`, group, subshell,
# substitution, `${...}`, here-document, `$'...'`, array or `+=`, and no
# command word but the listed ones: no keyword (`if`, `while`, `{`, `!`,
# `time`), no builtin that can bind a name (`export`, `declare`, `read`,
# `printf`, `eval`, `.`, `trap`...) and no program that runs its arguments
# (`env`, `nice`, `sudo`, `xargs`...), however it is quoted. No control
# character but tab and newline, anywhere.
#
# A bound program is an INTERPRETER, and an interpreter handed code runs it:
# `p=python; $p -c 'import os; os.system("g"+"h wor"+"kflow run ...")'` sent
# a production dispatch to a stub gh in real bash (fifth review round). So an
# argument of a bound command that reads as an option gets no credit: one
# that starts with `-` once its quotes and its `$NAME` are taken away (`-c`,
# `-Bc`, `"-c"`, `''-c`, `$z-c`, `--eval=...`, `-r`, `-e`, `-m`, `-`, `--`),
# in any position, unless the word is exactly one of `_G_OPTIONS`. That is a
# whitelist too: a list of code options misses `php -d auto_prepend_file=`,
# `node --env-file`, `node --run`, `python -W` and the next one.
#
# WHAT THE CREDIT GUARANTEES: a text in the grammar starts only the `_G_SAFE`
# commands and the listed interpreters, and starts no interpreter with an
# option that hands it code, a module, a preload or its standard input as a
# script. It does NOT say what a script FILE the interpreter is given does
# (`$p tool.py`), nor what an argument that is a variable holds (`$p $a`):
# as for a literal `python tool.py`, which this reader never looked into.
#
# The corpus and the real-bash oracle that hold this are
# tests/promote_bound_grammar_corpus.py and tests/test_promote_bound_grammar.py.
_G_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_G_BARE = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                    "0123456789_./:@%+,=-")
_G_SAFE = frozenset(("echo", "true", "false", ":", "cd", "pwd", "ls", "cat",
                     "head", "tail", "grep", "wc", "sleep", "date"))
# The options a bound interpreter may be given: each prints a version or a
# help text, or (`python -v`) names what is imported, in every listed one.
_G_OPTIONS = frozenset(("-V", "-v", "--version", "-h", "--help"))
_G_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_G_EXPANSION = re.compile(r"\$(?:(" + _G_NAME + r")|\?)")
_G_DOUBLE = re.compile(r"(?:[^\"$`\\]|\$(?:" + _G_NAME + r"|\?))*")
_G_ASSIGNS = re.compile(r"(" + _G_NAME + r")(\+?)=(.*)", re.DOTALL)
_G_VALUE = re.compile(r"(?:[A-Za-z]:/)?[A-Za-z0-9_./+-]+")
_G_PROGRAM = re.compile(r"(?:python(?:[0-9]+(?:\.[0-9]+)*)?|py|"
                        r"php(?:[0-9]+(?:\.[0-9]+)*)?|node|nodejs)(?:\.exe)?")
# Names bash sets, reads or changes by itself, and names a program started
# from the text reads: never credited as a command variable.
_G_SPECIAL = frozenset((
    "_", "IFS", "PATH", "ENV", "PWD", "OLDPWD", "CDPATH", "HOME", "SHELL",
    "SHELLOPTS", "GLOBIGNORE", "EXECIGNORE", "POSIXLY_CORRECT",
    "POSIX_PEDANTIC", "PROMPT_COMMAND", "PS0", "PS1", "PS2", "PS3", "PS4",
    "RANDOM", "SRANDOM", "SECONDS", "LINENO", "LINES", "COLUMNS", "REPLY",
    "MAPFILE", "COPROC", "OPTARG", "OPTIND", "OPTERR", "PIPESTATUS",
    "FUNCNAME", "FUNCNEST", "GROUPS", "DIRSTACK", "EUID", "UID", "PPID",
    "HOSTNAME", "HOSTTYPE", "MACHTYPE", "OSTYPE", "EPOCHSECONDS",
    "EPOCHREALTIME", "TMOUT", "TMPDIR", "TIMEFORMAT", "INPUTRC", "IGNOREEOF",
    "FCEDIT", "FIGNORE", "EMACS", "INSIDE_EMACS", "MAIL", "MAILCHECK",
    "MAILPATH", "HOSTFILE", "CHILD_MAX", "LANG", "LANGUAGE", "TERM", "TZ",
    "HISTCHARS", "AUTO_RESUME", "PHPRC", "NODE_OPTIONS", "NODE_PATH"))
_G_SPECIAL_STARTS = ("BASH", "COMP_", "COMPREPLY", "HIST", "LC_", "READLINE_",
                     "LD_", "DYLD_", "GIT_", "PYTHON_", "PYTHONP", "PYTHONS",
                     "PYTHONH", "PYTHONI", "PHP_", "NPM_", "MSYS", "CYGWIN")


def _g_special(name):
    """True for a name the grammar never binds: one with a meaning of its
    own, in any letter case."""
    upper = name.upper()
    return upper in _G_SPECIAL or upper.startswith(_G_SPECIAL_STARTS)


def _g_program(value):
    """True when the literal `value` is a path whose last part is one of the
    listed interpreters."""
    if not _G_VALUE.fullmatch(value) or value.startswith("-"):
        return False
    return bool(_G_PROGRAM.fullmatch(value.rsplit("/", 1)[-1].lower()))


def _g_statements(text):
    """`text` as a list of statements, each a list of words, each word a tuple
    of `(kind, text)` pieces (`bare`, `single`, `double`, `variable`), or None
    when `text` holds a character or a quote the grammar does not have."""
    if _G_CONTROL.search(text):
        return None
    statements, words, word, i = [], [], [], 0
    while i < len(text):
        char = text[i]
        if char in " \t;\n":
            if word:
                words.append(tuple(word))
                word = []
            if char in ";\n":
                statements.append(words)
                words = []
            i += 1
        elif char in "'\"":
            end = text.find(char, i + 1)
            if end == -1:
                return None  # a quote left open
            if char == '"' and not _G_DOUBLE.fullmatch(text[i + 1:end]):
                return None  # a substitution, a backslash, `${...}`
            word.append(("single" if char == "'" else "double",
                         text[i + 1:end]))
            i = end + 1
        elif char == "$":
            found = _G_EXPANSION.match(text, i)
            if found is None:
                return None  # `$(`, `${`, `$'`, `$1`, `$@`...
            word.append(("variable", found.group(1) or "?"))
            i = found.end()
        elif char in _G_BARE:
            end = i
            while end < len(text) and text[end] in _G_BARE:
                end += 1
            word.append(("bare", text[i:end]))
            i = end
        else:
            return None  # outside the alphabet
    if word:
        words.append(tuple(word))
    statements.append(words)
    return statements


def _g_literal(word):
    """The text of a word that is one bare or one single-quoted piece."""
    return word[0][1] if len(word) == 1 and word[0][0] in ("bare", "single") \
        else None


def _g_variable(word):
    """The NAME of a command word that is exactly `$NAME` or `"$NAME"`."""
    if len(word) != 1:
        return None
    kind, text = word[0]
    if kind == "variable" and text != "?":
        return text
    if kind == "double" and re.fullmatch(r"\$" + _G_NAME, text):
        return text[1:]
    return None


def _g_option(word):
    """True when an argument of a bound command reads as an option the
    grammar does not list: with its quotes and its `$NAME` taken away it
    starts with `-`, and it is not one of `_G_OPTIONS` written out."""
    flat, written = "", True
    for kind, text in word:
        if kind == "variable":
            written = False
        elif kind == "double":
            written = written and "$" not in text
            flat += _G_EXPANSION.sub("", text)
        else:
            flat += text
    return flat.startswith("-") and not (written and flat in _G_OPTIONS)


def _g_assignment(words):
    """The NAME a statement binds to a program, or None when it is not
    exactly one `NAME=program` word."""
    if len(words) != 1 or words[0][0][0] != "bare":
        return None
    found = _G_ASSIGNS.fullmatch(words[0][0][1])
    if found is None or found.group(2):
        return None  # not an assignment, or `+=`
    name, value = found.group(1), found.group(3)
    if len(words[0]) == 2 and not value and words[0][1][0] == "single":
        value = words[0][1][1]  # NAME='program'
    elif len(words[0]) != 1:
        return None  # NAME=a"b", NAME=$x, NAME=a'b'c
    if _g_special(name) or not _g_program(value):
        return None
    return name


def _g_loop(words):
    """The NAME a `for NAME in program...` header binds, or None."""
    if len(words) < 4 or words[2] != (("bare", "in"),):
        return None
    name = words[1][0][1] if len(words[1]) == 1 and words[1][0][0] == "bare" \
        else ""
    if not re.fullmatch(_G_NAME, name) or _g_special(name):
        return None
    if not all(_g_program(_g_literal(value) or "") for value in words[3:]):
        return None
    return name


def _bound_grammar(text):
    """True when the whole of `text` reads in the grammar above and at least
    one command word is a bound variable: the text then starts only the
    `_G_SAFE` commands and the listed interpreters, and hands no interpreter
    an option that carries code. What a script file it names does is not
    read."""
    statements = _g_statements(text)
    if statements is None:
        return False
    bound, used, loop = set(), False, ""
    for words in statements:
        if loop == "do" and words:
            if words[0] != (("bare", "do"),):
                return False
            words, loop = words[1:], "body"
        if not words:
            continue
        if loop == "body" and words == [(("bare", "done"),)]:
            loop = ""
            continue
        name = _g_variable(words[0])
        if name is not None:
            if name not in bound:
                return False  # unbound, or bound only later in the text
            if any(_g_option(word) for word in words[1:]):
                return False  # `-c`, `-r`, `-e`, `-m`, `-`: code to run
            used = True
        elif _g_literal(words[0]) in _G_SAFE and words[0][0][0] == "bare":
            continue
        elif loop:
            return False  # a loop body holds invocations only
        elif words[0] == (("bare", "for"),):
            name = _g_loop(words)
            if name is None or name in bound:
                return False
            bound.add(name)
            loop = "do"
        else:
            name = _g_assignment(words)
            if name is None or name in bound:
                return False  # no statement of the grammar, or a second binding
            bound.add(name)
    return used and not loop


_BASH_WORD = re.compile(r"""(?:[^\s'"]|'[^']*'|"[^"]*")+""")


def _has_comment(text):
    """True when bash would read a `#` comment in `text`, or `text` holds a
    quote form this reader does not follow (`$'...'`): a comment may hold an
    apostrophe, and quotes read past it go wrong."""
    quote, i = "", 0
    while i < len(text):
        char = text[i]
        if quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            i += 1
        elif quote == '"':
            quote = "" if char == '"' else quote
        elif char in "'\"":
            if i and text[i - 1] == "$":
                return True  # `$'...'` has escapes of its own
            quote = char
        elif char == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            return True
        i += 1
    return False


def _mask_single_quotes(text):
    """`text` with the inside of every single-quoted string blanked, reading
    quotes as bash does: a `'` inside double quotes, or after a backslash, is
    text and opens nothing."""
    out, quote, i = [], "", 0
    while i < len(text):
        char = text[i]
        if quote == "'":
            if char == "'":
                quote = ""
                out.append(char)
            else:
                out.append(" ")
        else:
            out.append(char)
            if char == "\\" and i + 1 < len(text):
                i += 1
                out.append(text[i])
            elif quote == '"':
                quote = "" if char == '"' else quote
            elif char in "'\"":
                quote = char
        i += 1
    return "".join(out)


# The command `_could_send_a_dispatch` is reading, and its shell. The reader
# hands `_cannot_dispatch` the text of a nested part as `top` (the inside of a
# parenthesis, of a script block); the two whitelists are about the WHOLE
# command, so it is kept here for the length of one read.
_WHOLE = {"text": None, "shell": None, "plain": False}


def _cannot_dispatch(argv, top, shell):
    """True when a command whose first word is made at run time cannot send a
    dispatch, by one of the shapes above."""
    whole = top if _WHOLE["text"] is None else _WHOLE["text"]
    words = [_shape(w) for w in argv]
    if all(_ASSIGNMENT.match(w) for w in words):
        return True
    plain = _WHOLE["plain"]  # the rest of a line that held a declared deploy
    # PowerShell reserves `<`: it is no input redirection there.
    if shell == "powershell" and not plain and not re.search(
            r"\bworkflow\b|dispatches", re.sub(r"[\"'\\`^]", "", top),
            re.IGNORECASE) and _ps_line_runs_nothing(whole) \
            and _ps_expression_word(argv[0], top):
        return True
    args = words[1:]
    flat = re.sub(r"[\"'\\`^]", "", top)
    if re.search(r"\bworkflow\b|dispatches|<", flat, re.IGNORECASE):
        return False  # the line says it, or feeds a program its input
    if _PIPE_INTO_VARIABLE.search(top):
        return False  # a shell held in a variable would read the pipe
    whole_is_bash = _WHOLE["shell"] in (None, "bash") and not plain
    if shell == "bash" and words[0] == _HOLE and _bound_grammar(whole) \
            and whole_is_bash \
            and not _names_a_dispatch(args, shell, code_flags=False):
        return True  # bound to programs that are not gh, given no code
    if _names_a_dispatch(args, shell):
        return False
    # `& $x\run.exe` in PowerShell keeps the command word as written.
    path = _PS_VARIABLE.sub(_HOLE, words[0]).replace("\\", "/")
    directory, _slash, base = path.rpartition("/")
    named = re.sub(r"\.(exe|cmd|bat|ps1)$", "", base.lower())
    if _HOLE in directory and base and _HOLE not in base:
        if named in _NOT_A_PROGRAM:
            return False  # `$D/env -S "$CMD"`: it runs what follows
        if base.lower().endswith(_SCRIPT_ENDS) and "=" not in base \
                and " " not in base:
            return True  # as `./run.sh` is: a script crew does not read
    return _gh_rejects(args) or (
        len(args) == 1 and args[0] != _HOLE and not args[0].startswith("-")
        and args[0].lower().endswith(_SCRIPT_ENDS))


def _read_only_api(argv):
    """True when gh's `argv` is a `gh api` GET whose variable parts cannot
    make it send anything."""
    positionals, options, _help = crew_dispatch._gh_words(argv[1:])  # pylint: disable=protected-access
    if len(positionals) != 2 or positionals[0] != "api":
        return False
    endpoint = _shape(positionals[1])
    if endpoint.startswith(_HOLE) or "/" not in endpoint:
        return False
    # PowerShell passes a bare `a,-XPOST` as two arguments, and bash expands
    # `{a,-XPOST}` into two.
    if "," in endpoint or any("," in w.raw for w in argv
                              if isinstance(w, _Word)):
        return False
    for name, value in options:
        if name not in _API_READ_OPTS:
            return False
        if value is None:
            continue
        shaped = _shape(value)
        if shaped and not shaped.replace(_HOLE, ""):
            return False  # a whole variable: it may split into more flags
        if _HOLE in shaped and "{" in shaped and "," in shaped:
            return False  # bash expands `{.x,-XPOST}` into two words
        if _HOLE in shaped and shaped[:1] in ("*", "?", "["):
            return False  # a glob: a file named `-XPOST` becomes a flag
        if name in ("-X", "--method") and shaped.upper() not in ("GET", "HEAD"):
            return False
    return True


class _Narrow(crew_dispatch._DispatchTool):  # pylint: disable=protected-access
    """The dispatch reader's trigger, minus the shapes that cannot send."""

    @staticmethod
    def hole(argv, top, shell="bash"):
        found = crew_dispatch._DispatchTool.hole(argv, top, shell)  # pylint: disable=protected-access
        if found is None or _cannot_dispatch(argv, top, shell):
            return None
        return found

    def direct(self, argv, fed, depth):
        found = super().direct(argv, fed, depth)
        if found and not fed and not self.fed and not argv[0].startswith("=") \
                and _read_only_api(argv):
            return None
        return found

    @staticmethod
    def symbolic(argv, words, text):
        out = crew_dispatch._DispatchTool.symbolic(argv, words, text)  # pylint: disable=protected-access
        for index in range(1, len(out)):
            if out[index] == _HOLE:
                out[index] = _Word(_HOLE)
                out[index].raw = str(words[index])
        return out


# A bash line the reader refuses only for a word that is not a plain literal
# (`echo "exit=$?"`, `grep -B1 "Active account: true"`) is read again after
# two changes that cannot alter what it runs:
#
# - a double-quoted string holding nothing the shell expands (no `$`,
#   backtick, backslash or `'`) becomes the same string in single quotes;
# - a statement of an inert command (`echo`, `printf`, `sleep`, `[ ... ]` ...)
#   whose words hold no more than a plain `$NAME`, `${NAME}` or `$?` becomes
#   `true`: those commands run nothing, whatever the variable holds.
#
# The line is left alone (the reader's answer stands) when it holds anything
# that could redefine a command or run text: a substitution, a backslash, a
# here-document, a group, a function, an alias, `eval`, `source`, `exec`, a
# trap, a redirection on an inert statement.
_INERT = frozenset((
    "echo", "printf", "true", ":", "sleep", "date", "pwd", "test", "[", "[[",
    "false", "wait", "cd", "ls", "mkdir", "touch", "stat", "basename",
    "dirname", "wc", "cat", "head", "tail", "cut", "sort", "uniq", "tr",
    "grep", "egrep", "fgrep", "jq", "column", "nl", "rev"))
_TIDY_REFUSES = re.compile(
    r"`|\$\(|\\|<<|[(){}]|(?:^|[\s;&|])(?:alias|function|eval|source|exec|"
    r"trap|hash|enable|builtin|command|coproc|shopt|unalias)(?=[\s;&|]|$)|"
    r"(?:^|[\s;&|])\.(?=\s)")
_PLAIN_EXPANSION = re.compile(r"\$(?:\{\w+\}|\w+|[?#$!@*0-9-])")


def _tidy_split(text):
    """`text` as `[(statement, separator)]`, split at `;`, newline, `&&`,
    `||`, `|` and `&` outside quotes, or None when a quote is left open."""
    out, quote, start, i = [], "", 0, 0
    while i < len(text):
        char = text[i]
        if quote:
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in ";\n&|":
            sep = text[i:i + 2] if text[i:i + 2] in ("&&", "||") else char
            out.append((text[start:i], sep))
            i += len(sep)
            start = i
            continue
        i += 1
    if quote:
        return None
    out.append((text[start:], ""))
    return out


def _tidy_quotes(statement):
    """`statement` with each double-quoted string that holds nothing the
    shell expands written in single quotes."""
    out, i = [], 0
    while i < len(statement):
        char = statement[i]
        if char == "'":
            end = statement.find("'", i + 1)
            end = len(statement) - 1 if end == -1 else end
            out.append(statement[i:end + 1])
            i = end + 1
        elif char == '"':
            end = statement.find('"', i + 1)
            inner = statement[i + 1:end] if end != -1 else None
            if inner is not None and not re.search(r"[$`\\'!]", inner):
                out.append("'" + inner + "'")
            else:
                out.append(statement[i:end + 1] if end != -1 else statement[i:])
            i = len(statement) if end == -1 else end + 1
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _inert(statement):
    """True when `statement` is one of `_INERT` whose words hold only plain
    variables and no redirection: it runs nothing."""
    words = _BASH_WORD.findall(statement)
    if not words or words[0] not in _INERT:
        return False
    if re.search(r"[<>]", _mask_single_quotes(statement)):
        return False
    if any(w.startswith("--compress-program") for w in words):
        return False
    return "$" not in _PLAIN_EXPANSION.sub("", re.sub(r"'[^']*'", "", statement))


def _tidy(command):
    """`command` with inert statements as `true`, a pipe into an inert
    statement as `;`, and plain double-quoted strings single-quoted, or None
    when it holds a construct that could change what a statement runs."""
    if _has_comment(command) or _TIDY_REFUSES.search(
            _mask_single_quotes(command)):
        return None  # a comment may hold an apostrophe that opens a 'quote'
    pieces = _tidy_split(command)
    if pieces is None:
        return None
    inert = [_inert(statement) for statement, _sep in pieces]
    out = []
    for index, (statement, sep) in enumerate(pieces):
        if sep == "|" and index + 1 < len(pieces):
            if not inert[index + 1]:
                return None  # a pipe into a command crew does not read
            sep = ";"  # what feeds an inert filter is read on its own
        # A statement naming gh keeps its quotes as written: a dispatch is
        # read exactly as before.
        quoted = statement if _GH_TOKEN.search(statement) \
            else _tidy_quotes(statement)
        out.append((" true " if inert[index] else quoted) + sep)
    return "".join(out)


def _could_send_a_dispatch(command, shell, plain=False):
    """The reader's trigger over `command` with `_Narrow`: False only when
    nothing on the line could send a dispatch. `plain`: without the
    expression rule and the bound-command grammar."""
    # pylint: disable=protected-access
    helpers = crew_dispatch._gate_helpers()
    if shell == "powershell" and not plain:
        command = _ps_admin_check_out(command)
    _WHOLE.update(text=command, shell=shell, plain=plain)
    try:
        if shell == "powershell":
            found = crew_guards.ps_trigger(helpers[3](command)[0], helpers, 0,
                                           _Narrow())
        else:
            found = crew_guards._bash_trigger(command, command, helpers, 0,
                                              None, _Narrow())
    finally:
        _WHOLE.update(text=None, shell=None, plain=False)
    return found is not None


# CLDDEV-366. At a few places in a PowerShell text crew's reader cannot be sure
# that a string or a comment ends where PowerShell ends it. `_ps_restarts` gives
# the text that follows each one, and `_decide` reads each of those beside the
# whole command. A place where the two agree after all costs one more reading.
# The readings only ADD: every record and every refusal of the ordinary reading
# stands. Checked against PowerShell's own parser, on random texts too.
_PS_RISKY = re.compile(r"['\"`]|<#")
_PS_BRACED = re.compile(r"\$\{((?:`.|[^`}])*)\}", re.DOTALL)
_PS_IN_WORD_AT = re.compile(r"(?:(?<=[^\s(,;{|&])|(?<=`.))@(?=['\"][ \t]*\n)")
_PS_ASSIGNED_AT = re.compile(
    r"(?:^|[\n;{(|])[ \t]*(?:\[[\w.]+\][ \t]*)?\$[\w:.]+[ \t]*\+?=\Z")
# Together the restarts of one command hold at most this many characters: a
# reading takes time, and a gate that runs out of it has not judged.
_PS_RESTART_CHARS = 2000000
_PS_NAMED = re.compile(r"pwsh|powershell", re.IGNORECASE)


def _ps_restarts(command):
    """The texts to read beside the PowerShell `command`: what follows each
    place where PowerShell may be outside a string or comment that crew's
    reader is still inside (see above)."""
    text = crew_dispatch._gate_helpers()[3](command)[0]  # pylint: disable=protected-access
    found = []

    def line_end(at):
        end = text.find("\n", at)
        return len(text) if end == -1 else end

    for token in _PS_VERBATIM.finditer(text):
        end = line_end(token.end())
        found += [text[token.end() + stop.end():] for stop in
                  re.finditer(r"\||&&", text[token.end():end])]
        found.append(text[end:])
    for token in re.finditer(r"#", text):
        at, end = token.start(), line_end(token.start())
        if text[at - 1:at] == "<" and at > 1 and not text[at - 2].isspace():
            found.append(text[at + 1:])
        glued = at and not text[at - 1].isspace() or "`" in text[:at]
        if glued and _PS_RISKY.search(text, at, end):
            found.append(text[end:])
    for token in _PS_BRACED.finditer(text):
        if re.search(r"[^\w:]", token.group(1)):
            # Outside a string, and inside a double-quoted one.
            found += [text[token.end():], '"' + text[token.end():]]
    for token in re.finditer(r"\$\(", text):
        depth, end = 1, token.end()
        while end < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[end], 0)
            end += 1
        inner = text[token.end():end]
        if inner.count("'") % 2 or inner.count('"') % 2:
            found += [text[end:], '"' + text[end:]]
    for token in re.finditer(r"\$\$\(", text):
        found.append('"' + text[token.end():])
    for token in _PS_IN_WORD_AT.finditer(text):
        if not _PS_ASSIGNED_AT.search(text[:token.start()]):
            found.append(text[token.end():])
    if re.search(r'@"[ \t]*\n', text) and "$(" in text:
        found += [text[token.end():] for token in re.finditer(r'\n"@', text)]
    # A text that goes on at a line end starts with the newline. A `#` that
    # starts any other one stood inside a word: no comment there.
    return [one for one in dict.fromkeys(
        "x" + one if one.startswith("#") else one for one in found) if one.strip()]


def _joined(records, more):
    """`records`, then what `more` adds to them."""
    return list(dict.fromkeys([*records, *more]))


def _decide(command, shell, maps, plain=False):
    """`_decide_text` over `command`, and for PowerShell (a bash line that
    names it may hand it a script) over each of its `_ps_restarts` too: the
    records of all of them, or the first Block."""
    records = _decide_text(command, shell, maps, plain)
    restarts = _ps_restarts(command) if shell == "powershell" \
        or _PS_NAMED.search(command) else []
    if sum(map(len, restarts)) > _PS_RESTART_CHARS:
        raise Block("the gate could not tell whether this command deploys: its "
                    "quotes and comments can be read in too many ways. Run it "
                    "in smaller parts")
    ordinary = records
    for text in restarts:
        try:
            records = _joined(records, _decide_text(text, "powershell", maps, plain))
        except Block as why:
            why.records = ordinary  # the retry in `decide` keeps them
            raise
    return records


def _decide_text(command, shell, maps, plain=False):
    if not _could_send_a_dispatch(command, shell, plain):
        return []
    kind, why, scopes = crew_dispatch.dispatch_read(command, shell)
    if kind == "none" or (kind == "read" and not scopes):
        return []
    if kind == "unsure" and shell == "bash" and not plain \
            and "is not a plain literal" in why:
        tidy = _tidy(command)
        if tidy is not None and tidy != command:
            again = crew_dispatch.dispatch_read(tidy, shell)
            if again[0] != "unsure":
                kind, why, scopes = again
    if kind == "none" or (kind == "read" and not scopes):
        return []
    if kind == "unsure":
        raise Block(f"the gate could not tell whether this command deploys: "
                    f"it sends a workflow dispatch crew cannot read ({why}). "
                    "Spell it with plain literal words, as a declared deploy is")
    for label, envs in maps:
        hits = match(scopes, envs, label)
        if hits:
            return [f"env\t{env}" for env in hits]
    return []


def _git_allowed(command):
    """`crew_gitallow.promote_exempt` for promote-gate.ps1 (crew 1.3.125): the
    PowerShell flavour's one python call answers it too, so the switch costs
    no extra process start. False whenever it cannot be told."""
    try:
        import crew_gitallow  # pylint: disable=import-outside-toplevel
        return crew_gitallow.promote_exempt(command, "powershell", os.getcwd())
    except Exception:  # pylint: disable=broad-except  # noqa: BLE001
        return False


def as_read(command):
    """`(text, plain)`: the command as `decide` reads it, every CR dropped,
    and whether it must be read without the narrowings. A CR that is not
    part of a CRLF ends a line for PowerShell and is dropped here, so the
    text read (`$v.Trim().\\x`) is not the text run (`$v.Trim()`, then
    `.\\x`): no whitelist may vouch for it."""
    text = command.replace("\r", "").rstrip("\n")
    return text, "\r" in command.rstrip("\r\n").replace("\r\n", "\n")


def main(argv):
    shell = "bash"
    if len(argv) > 2 and argv[1] == "--shell" and argv[2] in ("bash", "powershell"):
        shell, argv = argv[2], argv[:1] + argv[3:]
    command = argv[1] if len(argv) > 1 else ""
    if command == "-":
        # Windows PowerShell can put one byte order mark in front of what it
        # pipes. Any other is the command's own, which promote-gate.ps1 refuses.
        command = sys.stdin.read().removeprefix("\ufeff")
        if command.startswith("\ufeff"):
            print("block\tthe gate could not tell which environment this deploys: the command "
                  "starts with a byte order mark")
            return 0
    # guards.git.allow reads the command as it arrived, minus only its final line
    # terminator: a CR inside it (`git status\rgh workflow run prod`) is refused
    # there, never stripped into one word (PR #769 review round 9).
    as_sent = command[:-2] if command.endswith("\r\n") else command.rstrip("\n")
    command, plain = as_read(command)
    if shell == "powershell" and command.strip() and _git_allowed(as_sent):
        # promote-gate.ps1 exits 0 on this record, before any other is read.
        print("allow\tguards.git.allow")
        return 0
    try:
        records = decide(command, shell, plain) if command.strip() else []
    except Block as why:
        text = str(why)
        if "could not tell" not in text:
            text = f"the gate could not tell which environment this deploys: {text}"
        records = ["block\t" + " ".join(text.split())]
    if records:
        print("\n".join(records))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
