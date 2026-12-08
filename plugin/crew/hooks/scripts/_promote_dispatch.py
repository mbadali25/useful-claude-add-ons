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


def _names_a_dispatch(args, shell):
    """True when an argument of a run-time command word is part of how a
    dispatch is spelled, or could make the word a shell running a string."""
    positionals = crew_dispatch._gh_words(args)[0]  # pylint: disable=protected-access
    if positionals and positionals[0] in ("run", "api", "workflow"):
        return True
    # `$SHELL -c ...`, `"$D/rbash" -lc ...`, `& $ps -Command ...`.
    code = re.compile(r"-[A-Za-z]*c[A-Za-z]*|-(com|enc)\w*",
                      re.IGNORECASE if shell == "powershell" else 0)
    if any(code.fullmatch(arg) for arg in args):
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


def _cannot_dispatch(argv, top, shell):
    """True when a command whose first word is made at run time cannot send a
    dispatch, by one of the shapes above."""
    words = [_shape(w) for w in argv]
    if all(_ASSIGNMENT.match(w) for w in words):
        return True
    args = words[1:]
    flat = re.sub(r"[\"'\\`^]", "", top)
    if re.search(r"\bworkflow\b|dispatches|<", flat, re.IGNORECASE):
        return False  # the line says it, or feeds a program its input
    if _PIPE_INTO_VARIABLE.search(top):
        return False  # a shell held in a variable would read the pipe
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


# POWERSHELL EXPRESSIONS (crew 1.3.230). `$c=$c -replace 'a','b'`,
# `$_.Name -match 'x'` and `$c=$c.Substring(0,9)` run no command: PowerShell
# runs a variable's value only behind `&` or `.`. The lexer joins an
# unspaced assignment into the first word, so these reached `hole` as command
# words made at run time and a read-only listing was refused. `ps_expression`
# below says "expression" only for the shapes it names, only without `&`/`.`
# (crew_guards asks it nothing otherwise), and only on a line where
# `_ps_inert_line` holds.
_PS_OPERATOR = re.compile(
    r"-(?:[ic]?(?:match|notmatch|replace|split|like|notlike|eq|ne|gt|ge|lt|le|"
    r"contains|notcontains|in|notin)|join|f|and|or|xor|band|bor|is|isnot|as)",
    re.IGNORECASE)
# Methods that run no code of their argument's choosing. EVERY call on the
# line must be one of these: `Start`, `Invoke`, `InvokeScript`, `Create` and
# any name made at run time keep the line with the reader.
_PS_PURE_METHODS = frozenset((
    "substring", "trim", "trimstart", "trimend", "split", "tostring",
    "toupper", "tolower", "indexof", "startswith", "endswith", "contains",
    "containskey", "addseconds", "addminutes", "addhours", "adddays",
    "round", "min", "max", "getcurrent", "isinrole",
    "getenvironmentvariable"))
# `.name(` or `::name(`; the name may be empty (`.('Sta'+'rt')(`), quoted or a
# variable, none of which is in the set above.
_PS_CALL = re.compile(r"(?:\.|::)\s*([^\s().;|,=\[\]]*)(?:\[[^\]]*\])?\(")
# `$x=`, `$a[$k]+=`, and a hashtable entry's `Name=`, written without spaces.
_PS_ATTACHED = re.compile(
    r"(?:\$[\w:]+(?:\[[^\]]*\]|\.\w+)*(?:\+|-|\*|/|\?\?)?|\w+)=(.*)", re.DOTALL)
# What an expression starts with: a variable, a type, or `0,[Math]::Min`.
_PS_OPERAND = re.compile(r"(?:\d+,)?(?:\$[\w:?$^]|\[[A-Za-z])[^=&;|{}]*")


def _ps_code(text):
    """`text` with single-quoted contents emptied, or None when the quoting is
    one this does not follow: outside quotes a comment, `<` or a here-string;
    anywhere `--%`, `${...}` or a typographic quote; `$(` inside double
    quotes; or an unclosed quote."""
    if re.search(r"[\u2018-\u201f]|--%|\$\{", text):
        return None
    out, quote, start, index = [], "", 0, 0
    while index < len(text):
        char = text[index]
        if char == "`" and quote != "'":
            if not quote:
                out.append(text[index + 1:index + 2])
            index += 2
            continue
        if not quote:
            if char in "#<":
                return None  # a comment, or input redirection
            if char == "@" and text[index + 1:index + 2] in ("'", '"'):
                return None  # a here-string
            if char in "'\"":
                quote, start = char, index
            out.append(char)
        elif char == quote:
            if quote == '"':
                inner = text[start + 1:index]
                if "$(" in inner:
                    return None
                out.append(inner)
            out.append(char)
            quote = ""
        index += 1
    return None if quote else "".join(out)


# Words that run a string or a program: a line holding one keeps the reader.
_PS_RUNNERS = re.compile(
    r"(?<![\w-])(?:iex|icm|saps|sajb|Invoke-Expression|Invoke-Command|"
    r"Start-Process|Start-Job|Start-ThreadJob)(?![\w-])", re.IGNORECASE)


def _ps_inert_line(text):
    """True when `text` says no dispatch, names no command that runs a string
    or a program, and every method it calls is pure."""
    code = _ps_code(text)
    if code is None or _PS_RUNNERS.search(code) or re.search(r"\bworkflow\b|dispatches",
                                 re.sub(r"[\"'`^]", "", text), re.IGNORECASE):
        return False
    return all(name.lower() in _PS_PURE_METHODS
               for name in _PS_CALL.findall(code))


def _ps_statement_is_expression(words):
    """True when an uncalled PowerShell statement of `words` is one of: an
    assignment of a value or of a `Get-` cmdlet's output, an operator
    expression, or a pure method call."""
    head, rest, assigned = str(words[0]), list(words[1:]), False
    attached = _PS_ATTACHED.fullmatch(head)
    if attached:
        head, assigned = attached.group(1), True
        if not head:
            if not rest:
                return False
            if type(rest[0]).__name__ != "_Bare":
                return True  # `$d=(Get-Date).AddMinutes(9)`: a value
            head, rest = str(rest[0]), rest[1:]
        if re.fullmatch(r"Get-[A-Za-z]+", head):
            return True  # `$p=Get-Process -Id $x`: it only reads
    if not _PS_OPERAND.fullmatch(head):
        return False
    if not rest:
        return assigned
    if type(rest[0]).__name__ == "_Bare":
        return bool(_PS_OPERATOR.fullmatch(str(rest[0])))
    method = re.search(r"(?:\.|::)(\w+)$", head)
    return bool(method) and method.group(1).lower() in _PS_PURE_METHODS


class _Narrow(crew_dispatch._DispatchTool):  # pylint: disable=protected-access
    """The dispatch reader's trigger, minus the shapes that cannot send."""

    @staticmethod
    def ps_expression(words, top):
        return _ps_statement_is_expression(words) and _ps_inert_line(top)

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


def _could_send_a_dispatch(command, shell):
    """The reader's trigger over `command` with `_Narrow`: False only when
    nothing on the line could send a dispatch."""
    # pylint: disable=protected-access
    helpers = crew_dispatch._gate_helpers()
    if shell == "powershell":
        found = crew_guards.ps_trigger(helpers[3](command)[0], helpers, 0,
                                       _Narrow())
    else:
        found = crew_guards._bash_trigger(command, command, helpers, 0, None,
                                          _Narrow())
    return found is not None


def _decide(command, shell, maps):
    if not _could_send_a_dispatch(command, shell):
        return []
    kind, why, scopes = crew_dispatch.dispatch_read(command, shell)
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
