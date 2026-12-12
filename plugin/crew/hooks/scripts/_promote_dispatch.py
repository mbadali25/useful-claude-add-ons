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
    """The gate must block, for the reason carried."""


class Selector(Block):
    """The command selects an `environment` no declared deploy of its
    workflow names (L-0948)."""


def fold(text):
    """promote-gate.sh's case fold for the map's keys."""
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


def without_declared(command, maps):
    """`command` with every declared deploy it contains (ignoring case, as
    the gates' containment match reads it) replaced by the word `true`."""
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
            command = command[:at] + "true" + command[at + len(text):]
            folded = fold(command)
            at = folded.find(needle, at + len("true"))
    return command


def decide(command, shell="bash"):
    """The records to print for `command`, read as `shell` would run it.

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
        return _decide(command, shell, maps)
    except Selector:
        # L-0948: the command's own `environment` contradicts the declared
        # deploy it contains; stripping that deploy would hide the selector.
        raise
    except Block:
        rest = without_declared(command, maps)
        if rest == command:
            raise
        return _decide(rest, shell, maps)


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
# nothing: a type is cleared by name, never by the shape of the brackets.
_PS_TYPES_RUN_NOTHING = re.compile(
    r"^\[\s*(?:system\.)?(?:environment|math|convert|string|int|int32|int64|"
    r"long|double|bool|boolean|byte|char|datetime|timespan|guid|version|uri|"
    r"regex|void|array|xml|hashtable|psobject|pscustomobject|ordered|"
    r"io\.(?:file|path|directory|driveinfo|fileinfo|directoryinfo)|"
    r"text\.[\w.]+|security\.principal\.[\w.]+|"
    r"xml\.(?:xmlreadersettings|xmlreader|xmldocument)|"
    r"management\.automation\.psserializer)\s*\]",
    re.IGNORECASE)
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
# - every `::` follows a type `_PS_TYPES_RUN_NOTHING` lists (never a variable
#   or a parenthesis: `$t::Start(...)`, `([type]$n)::Start(...)`);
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
_PS_STATIC = re.compile(r"(\[[^\[\]]*\])?\s*::")
_PS_DYNAMIC_MEMBER = re.compile(r"(?:(?<!\.)\.|::)\s*[\"'$(]")
_PS_WORD = re.compile(r"(?<![\w$.:-])[A-Za-z_][\w-]*(?![\w:-])")
_PS_RUNNERS = (_NOT_A_PROGRAM - frozenset((".", ":::", "::::"))) | frozenset((
    "python", "python3", "py", "node", "nodejs", "php", "ruby", "perl",
    "deno", "bun", "cscript", "wscript", "mshta", "rundll32", "regsvr32"))
_PS_PROGRAM_FILE = re.compile(
    r"\.(?:ps1|psm1|py|sh|js|mjs|ts|rb|pl|bat|cmd|vbs|wsf|hta|exe|com|lnk|msi)"
    r"(?!\w)", re.IGNORECASE)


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
        if not _PS_TYPES_RUN_NOTHING.fullmatch(found.group(1)):
            return False  # a type the list does not hold
    return all(name.lower() in _PS_INERT_METHODS
               for name in _PS_METHOD_CALL.findall(flat))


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


# A bash command word that is one variable (`"$p" -c '...'`, `$P -r '...'`)
# cannot be gh when the command binds THAT variable to a program that is not
# gh. Two review rounds showed that a list of the ways bash can rebind a name
# is never complete (`printf -v`, `"export"`, `$_`, IFS, a multi-word value,
# a quoted wrapper...), so the credit is a WHITELIST GRAMMAR that fails
# closed: it is given only when the WHOLE command text, every statement of
# it, reads in the grammar below. One character or word outside it and the
# reader's answer stands (could not tell, as before this rule).
#
#   text       := statement { (";" | newline) statement }
#   statement  := empty | assignment | invocation | loop
#   assignment := NAME "=" program            exactly one word, nothing else
#   invocation := command { argument }
#   command    := one of _G_SAFE, bare        `echo`, `cd`, `cat`...
#               | "$NAME" or $NAME            NAME bound earlier in the text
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
# character but tab and newline, anywhere. A text in the grammar runs only
# the `_G_SAFE` commands and the listed interpreters.
#
# The corpus and the real-bash oracle that hold this are
# tests/promote_bound_grammar_corpus.py and tests/test_promote_bound_grammar.py.
_G_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_G_BARE = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                    "0123456789_./:@%+,=-")
_G_SAFE = frozenset(("echo", "true", "false", ":", "cd", "pwd", "ls", "cat",
                     "head", "tail", "grep", "wc", "sleep", "date"))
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
    one command word is a bound variable: the text then runs only the
    `_G_SAFE` commands and the listed interpreters, never gh."""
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
_WHOLE = {"text": None, "shell": None}


def _cannot_dispatch(argv, top, shell):
    """True when a command whose first word is made at run time cannot send a
    dispatch, by one of the shapes above."""
    whole = top if _WHOLE["text"] is None else _WHOLE["text"]
    words = [_shape(w) for w in argv]
    if all(_ASSIGNMENT.match(w) for w in words):
        return True
    # PowerShell reserves `<`: it is no input redirection there.
    if shell == "powershell" and not re.search(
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
    if shell == "bash" and words[0] == _HOLE and _bound_grammar(whole) \
            and _WHOLE["shell"] in (None, "bash") \
            and not _names_a_dispatch(args, shell, code_flags=False):
        return True  # bound to programs that are not gh: `-c` is theirs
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


def _could_send_a_dispatch(command, shell):
    """The reader's trigger over `command` with `_Narrow`: False only when
    nothing on the line could send a dispatch."""
    # pylint: disable=protected-access
    helpers = crew_dispatch._gate_helpers()
    _WHOLE.update(text=command, shell=shell)
    try:
        if shell == "powershell":
            found = crew_guards.ps_trigger(helpers[3](command)[0], helpers, 0,
                                           _Narrow())
        else:
            found = crew_guards._bash_trigger(command, command, helpers, 0,
                                              None, _Narrow())
    finally:
        _WHOLE.update(text=None, shell=None)
    return found is not None


def _decide(command, shell, maps):
    if not _could_send_a_dispatch(command, shell):
        return []
    kind, why, scopes = crew_dispatch.dispatch_read(command, shell)
    if kind == "none" or (kind == "read" and not scopes):
        return []
    if kind == "unsure" and shell == "bash" and "is not a plain literal" in why:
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


def main(argv):
    shell = "bash"
    if len(argv) > 2 and argv[1] == "--shell" and argv[2] in ("bash", "powershell"):
        shell, argv = argv[2], argv[:1] + argv[3:]
    command = argv[1] if len(argv) > 1 else ""
    if command == "-":
        command = sys.stdin.read()
    # guards.git.allow reads the command as it arrived, minus only its final line
    # terminator: a CR inside it (`git status\rgh workflow run prod`) is refused
    # there, never stripped into one word (PR #769 review round 9).
    as_sent = command[:-2] if command.endswith("\r\n") else command.rstrip("\n")
    command = command.replace("\r", "").rstrip("\n")
    if shell == "powershell" and command.strip() and _git_allowed(as_sent):
        # promote-gate.ps1 exits 0 on this record, before any other is read.
        print("allow\tguards.git.allow")
        return 0
    try:
        records = decide(command, shell) if command.strip() else []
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
