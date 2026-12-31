"""PreToolUse environment-dump guard for the Bash and PowerShell tools (L-0772).

Refuses a command whose OWN TEXT prints the whole process environment, or a
credential-named variable, into the agent's context -- `env`, `printenv`, bare
`set`, `export -p`, `declare -p`, `cat /proc/self/environ`, `ps eww`,
`python -c 'print(os.environ)'`, `Get-ChildItem env:`,
`[Environment]::GetEnvironmentVariables()`, `cmd /c set`, `echo "$API_TOKEN"`,
and the same inside `bash -c`, `eval`, `$( )`, pipelines, loops and the usual
wrappers. A refusal names a fixed label -- `env-dump:<form>`,
`secret-read:<form>` or `could-not-tell:<why>` -- and never a value, a
variable's name or the command text. The same holds for the row it writes to
`.crew/guard.log`.

OFF BY DEFAULT. `guards.envGuard` is `off` unless a config layer says
otherwise (`crew_guards.ENV_GUARD_NAMES`); at `off` this script reads that one
key and exits. `report` logs what `block` would refuse and refuses nothing.
CLAUDE.md's rule for a hook that can block.

COULD NOT TELL never allows in `block` mode: text the reader cannot parse,
nesting deeper than `MAX_DEPTH`, a program name or `eval`/`-c`/
`Invoke-Expression` code that is not fully literal, an indirect expansion,
malformed hook input, an unreadable config, an internal error.

DIRECT USE ONLY. The guard judges the text it is handed: a script the command
runs, an alias or function defined outside the command, `source` of a file,
and a binary renamed out of sight are not seen (README, "Environment guard").
Like any denylist it cannot be complete; keeping credentials out of the
agent's environment is the stronger control (L-0776).

This module imports nothing from crew at the top level, so `crew_guards` can
import it lazily for its production read check without an import cycle. The
config readers are imported inside `resolve_mode`.

Decisions travel as PreToolUse JSON on stdout with exit 0 (`deny`, or nothing).
"""

import collections.abc
import fnmatch
import json
import os
import re
import sys
import time

RULE = "envGuard"
MAX_DEPTH = 8
# Python recursion bound for the readers themselves, far above MAX_DEPTH: a
# deeper text is could-not-tell, never a RecursionError.
_PARSE_NEST_LIMIT = 40

# Set by whatever starts this for the call it makes: `bash` from the hook
# dispatcher (crew_hook.DIRECT) and env-guard.sh, `powershell` from
# env-guard.ps1. Unset (the module run by hand) judges every call.
FLAVOUR_VAR = "CREW_ENV_GUARD_FLAVOUR"
_PS1_TWIN = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "env-guard.ps1")

GUARD_LOG = os.path.join(".crew", "guard.log")


class Unparsed(Exception):
    """The reader could not read the text; `args[0]` is a fixed reason."""


# --- credential names ---------------------------------------------------------

_SECRET_NAME_RE = re.compile(
    r"TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|API_?KEY|ACCESS_KEY|"
    r"PRIVATE_KEY|_KEY$|AUTH|COOKIE|SESSION|DSN|CONNECTION_STRING|"
    r"DATABASE_URL|WEBHOOK|SIGNING|_PAT$", re.IGNORECASE)
_SECRET_EXEMPT = frozenset(("SSH_AUTH_SOCK", "XAUTHORITY", "GPG_AGENT_INFO",
                            "DBUS_SESSION_BUS_ADDRESS"))
_SECRET_EXEMPT_PREFIXES = ("GIT_AUTHOR_", "GIT_COMMITTER_", "XDG_SESSION_")


def is_secret_name(name):
    """True when `name` looks like it holds a credential. A fixed pattern,
    case-insensitive; a few known non-secret families are exempt."""
    if not name:
        return False
    if name.lower().startswith("env:"):
        name = name[4:]
    upper = name.upper()
    if upper in _SECRET_EXEMPT or upper.startswith(_SECRET_EXEMPT_PREFIXES):
        return False
    return bool(_SECRET_NAME_RE.search(upper))


# --- /proc/<pid>/environ --------------------------------------------------------

_PROC_RE = re.compile(r"/proc/[^/\s]*/(?:task/[^/\s]*/)?([^/\s]*)$")


_DOT_SEGMENT_RE = re.compile(r"/\.(?=/|$)")
_UP_SEGMENT_RE = re.compile(r"/[^/]+/\.\.(?=/|$)")


def _normal_path(text):
    """`text` with `//`, `/./` and `seg/..` folded, as the kernel reads them
    (`/proc/self//environ`, `/proc/1/../self/environ`)."""
    text = re.sub(r"/{2,}", "/", text)
    text = _DOT_SEGMENT_RE.sub("", text)
    while True:
        folded = _UP_SEGMENT_RE.sub("", text, count=1)
        if folded == text:
            return text
        text = folded


def _is_environ_path(glob_text):
    """`glob_text` names a `/proc/<pid>/environ` (or a task's), with the last
    segment matched as a glob so `env*`, `e?viron` and `*` count."""
    if not glob_text or "/proc" not in glob_text:
        return False
    glob_text = _normal_path(glob_text)
    if "/proc/" not in glob_text:
        return False
    at = glob_text.find("/proc/")
    while at != -1:
        match = _PROC_RE.match(glob_text[at:])
        if match and fnmatch.fnmatchcase("environ", match.group(1) or ""):
            return True
        at = glob_text.find("/proc/", at + 1)
    return False


# --- interpreter code -----------------------------------------------------------

_Q = r"""['"]([^'"]+)['"]"""
_LANG_RULES = {
    "python": (
        (re.compile(r"\bos\s*\.\s*environb?\b(?!\s*(?:\[|\.\s*get\s*\())"),
         re.compile(r"\bdict\s*\(\s*os\s*\.\s*environ")),
        (re.compile(r"\bos\s*\.\s*environb?\s*(?:\[\s*|\.\s*get\s*\(\s*)" + _Q),
         re.compile(r"\bos\s*\.\s*getenvb?\s*\(\s*" + _Q)),
    ),
    "node": (
        (re.compile(r"\bprocess\s*\.\s*env\b(?!\s*(?:\.\s*[A-Za-z_$]|\[))"),
         re.compile(r"\bBun\s*\.\s*env\b(?!\s*(?:\.\s*[A-Za-z_$]|\[))"),
         re.compile(r"\bDeno\s*\.\s*env\s*\.\s*toObject\s*\(")),
        (re.compile(r"\b(?:process|Bun)\s*\.\s*env\s*\.\s*([A-Za-z_$][\w$]*)"),
         re.compile(r"\b(?:process|Bun)\s*\.\s*env\s*\[\s*" + _Q),
         re.compile(r"\bDeno\s*\.\s*env\s*\.\s*get\s*\(\s*" + _Q)),
    ),
    "perl": (
        (re.compile(r"%ENV\b"),),
        (re.compile(r"\$ENV\s*\{\s*['\"]?(\w+)"),),
    ),
    "ruby": (
        (re.compile(r"(?<![\w$:.])ENV\b(?!\s*(?:\[|\.\s*fetch\s*\())"),),
        (re.compile(r"(?<![\w$:.])ENV\s*\[\s*" + _Q),
         re.compile(r"(?<![\w$:.])ENV\s*\.\s*fetch\s*\(\s*" + _Q)),
    ),
    "php": (
        (re.compile(r"\bgetenv\s*\(\s*\)"),
         re.compile(r"\$_ENV\b(?!\s*\[)"),
         re.compile(r"\$_SERVER\b(?!\s*\[)")),
        (re.compile(r"\bgetenv\s*\(\s*" + _Q),
         re.compile(r"\$_(?:ENV|SERVER)\s*\[\s*" + _Q)),
    ),
    "awk": (
        (re.compile(r"\bENVIRON\b(?!\s*\[)"),),
        (re.compile(r"\bENVIRON\s*\[\s*\"([^\"]+)\""),),
    ),
    "jq": (
        (re.compile(r"\$ENV\b(?!\s*\.\s*[A-Za-z_])"),
         re.compile(r"(?<![\w$.])env\b(?!\s*\.\s*[A-Za-z_])")),
        (re.compile(r"\$?(?<![\w.])(?:ENV|env)\s*\.\s*([A-Za-z_]\w*)"),),
    ),
}


# A single-name read whose name is not a string literal (`os.environ[name]`,
# `process.env[k]`, `$ENV{$k}`): the name may be a credential's, so it is
# could-not-tell rather than a use.
_NONLITERAL_READS = {
    "python": re.compile(r"\bos\s*\.\s*(?:environb?\s*(?:\[|\.\s*get\s*\()"
                         r"|getenvb?\s*\()\s*(?![\s'\"\])])"),
    "node": re.compile(r"\b(?:process|Bun)\s*\.\s*env\s*\[\s*(?![\s'\"`\]])"
                       r"|\bDeno\s*\.\s*env\s*\.\s*get\s*\(\s*(?![\s'\"`)])"),
    "perl": re.compile(r"\$ENV\s*\{\s*(?=[$@&(])"),
    "ruby": re.compile(r"(?<![\w$:.])ENV\s*(?:\[|\.\s*fetch\s*\()\s*(?![\s'\"\])])"),
    "php": re.compile(r"\bgetenv\s*\(\s*(?![\s'\")])|\$_(?:ENV|SERVER)\s*\[\s*(?![\s'\"\]])"),
    "awk": re.compile(r"\bENVIRON\s*\[\s*(?![\s\"\]])"),
    "jq": re.compile(r"(?:\$ENV|(?<![\w$.])env)\s*\[\s*(?![\s\"\]])"),
}


def _scan_code(code, lang, ctx):
    """Inline interpreter code: a whole-environment read, or a credential
    name read. `lang` "any" applies every language's rules (a program named
    by a variable)."""
    langs = tuple(_LANG_RULES) if lang == "any" else (lang,)
    for name in langs:
        dumps, reads = _LANG_RULES[name]
        if any(rule.search(code) for rule in dumps):
            ctx.add(f"env-dump:{name}")
        if _NONLITERAL_READS[name].search(code):
            ctx.add(f"could-not-tell:code-name:{name}")
        for rule in reads:
            for match in rule.finditer(code):
                if ctx.secret(match.group(match.lastindex or 1)):
                    ctx.add(f"secret-read:{name}")


# --- words ------------------------------------------------------------------------


class Word:
    """One shell word: a list of parts.

    ("lit", text)    literal text, quotes removed
    ("var", name)    a parameter expansion (`$NAME`, `${NAME...}`, `$env:NAME`)
    ("sub", nested)  a command substitution / subexpression; `nested` is the
                     reader's parse of it, judged by the caller
    ("indirect",)    `${!name}`
    ("arith",)       `$(( ))`
    """

    __slots__ = ("parts", "quoted", "raw", "groups", "source")

    def __init__(self, parts=None, quoted=False, raw=""):
        self.parts = parts if parts is not None else []
        self.quoted = quoted
        self.raw = raw
        self.groups = []  # PowerShell: (opener, start, end) in `raw`
        self.source = None  # PowerShell: (text read, where `raw` starts)

    @classmethod
    def lit(cls, text):
        return cls([("lit", text)])

    @property
    def literal(self):
        """The word's text when every part is literal, else None."""
        if all(part[0] == "lit" for part in self.parts):
            return "".join(part[1] for part in self.parts)
        return None

    @property
    def glob(self):
        """The text with every non-literal part as `*`."""
        return "".join(part[1] if part[0] == "lit" else "*"
                       for part in self.parts)

    @property
    def dollar(self):
        """The text with variables written back as `${NAME}` (for a command
        line another shell will parse, e.g. ssh's remote command)."""
        out = []
        for part in self.parts:
            if part[0] == "lit":
                out.append(part[1])
            elif part[0] == "var":
                out.append("${" + part[1] + (part[2] if len(part) > 2 else "")
                           + "}")
            else:
                out.append("__SUB__")
        return "".join(out)

    @property
    def vars(self):
        return [part[1] for part in self.parts if part[0] == "var"]

    @property
    def simple_var(self):
        """The name when the word is exactly one variable, else None."""
        parts = [p for p in self.parts if not (p[0] == "lit" and p[1] == "")]
        if len(parts) == 1 and parts[0][0] == "var":
            return parts[0][1]
        return None

    def nested(self):
        return [part[1] for part in self.parts if part[0] == "sub"]

    def has(self, kind):
        return any(part[0] == kind for part in self.parts)


class _Cmd:
    __slots__ = ("words", "redirects", "heredocs")

    def __init__(self):
        self.words = []
        self.redirects = []   # (op, Word)
        self.heredocs = []    # (body text, delimiter was quoted)

    def empty(self):
        return not (self.words or self.redirects or self.heredocs)


# --- the bash reader -----------------------------------------------------------------

_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SPECIAL_PARAM = "@*#?$!-0123456789"
_REDIRECT_RE = re.compile(r"(\d*)(<<<|<<-|<<|<>|<&|>&|>>|>\||&>>|&>|<|>)")
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
_ANSI_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b",
                 "e": "\x1b", "E": "\x1b", "f": "\f", "v": "\v", "\\": "\\",
                 "'": "'", '"': '"', "?": "?"}


def _arith_has_no_command(text):
    """`(( ))` and `$(( ))` are skipped unread, so a command substitution
    inside one (`(( $(env >&2; echo 1) ))`) is could-not-tell."""
    if "$(" in text[1:] or "`" in text:
        raise Unparsed("arith-substitution")


# What moves or hides a parenthesis inside `((`.
_ARITH_TOKEN_RE = re.compile(
    r"""[()}]|\\[\s\S]|'[^']*'|"(?:[^"\\]|\\[\s\S])*"|\$[{'\[]|['"]|(?<![^\s;&|()<>])#""")
# A quote with no partner, two forms bash reads by rules of their own, and
# a `#` that starts a word: a comment once the text is a subshell.
_ARITH_UNREAD = frozenset(("'", '"', "$'", "$[", "#"))


class _BashReader:
    """A quote-aware reader for the bash a hook is handed. It does not run
    anything and does not expand anything; it records what is literal.

    With `subshells`, a `((` or `$((` that does not close as arithmetic is
    read as the subshell bash runs (`$((env); echo)`), and a `)` ends a
    substitution only when nothing opened inside it is still open
    (`$( (true); env)`). Without, both are read as before CLDDEV-305.

    With `exact`, a `${ }` ends where bash ends it (`_exact_braces`). With
    `posix`, the text is for a shell that may have no `(( ))` command: dash
    runs `((env))` as a subshell in a subshell (CLDDEV-311).

    With `dash`, the shell may have no `&>` and no `$'...'`: `: &>q env` is
    `:` in the background and then `env`. With `apos`, a `'` inside a
    double-quoted `${ }` is a character, as in every shell here but a bash
    that is not in posix mode (CLDDEV-316)."""

    def __init__(self, text, subshells=False, exact=False, posix=False,
                 dash=False, apos=False):
        self.subshells = subshells
        self.exact = exact
        self.posix = posix
        self.dash = dash
        self.apos = apos
        # Where the reader stands: "" for plain text, '"' inside double
        # quotes, "<<" in a here-document body. Kept for `_exact_braces`.
        self.within = ""
        self.scanned = 0  # characters `_arith_end` has read
        self.s = text
        self.i = 0
        self.n = len(text)
        self.pending = []  # (cmd, delimiter, strip_tabs)
        self.nest = 0

    def _peek(self, k=0):
        j = self.i + k
        return self.s[j] if j < self.n else ""

    def parse(self, stop=None):
        """A list of `_Cmd`, to the end of the text or to `stop` (`)`)."""
        self.nest += 1
        if self.nest > _PARSE_NEST_LIMIT:
            raise Unparsed("nesting")
        outer, self.within = self.within, ""
        cmds = []
        cur = _Cmd()
        inside = []  # each `(` and `case` still open, with `subshells`

        def finish():
            nonlocal cur
            if not cur.empty():
                cmds.append(cur)
                if self.subshells:
                    _track_case(cur.words, inside)
            cur = _Cmd()

        while True:
            if self.i >= self.n:
                if stop:
                    raise Unparsed("unterminated-substitution")
                if self.pending:
                    raise Unparsed("unterminated-heredoc")
                break
            c = self.s[self.i]
            if stop == ")" and c == ")":
                finish()  # an `esac` before the `)` closes its `case`
                if not inside:
                    self.i += 1
                    break
            if c in " \t\r":
                self.i += 1
                continue
            if c == "\\" and self._peek(1) == "\n":
                self.i += 2
                continue
            if c == "\n":
                finish()
                self.i += 1
                self._read_heredocs()
                continue
            if c == "#":
                while self.i < self.n and self.s[self.i] != "\n":
                    self.i += 1
                continue
            if c == "(" and self._peek(1) == "(" and not cur.words \
                    and self._skip_arith_command():
                continue
            if c in "<>" and self._peek(1) == "(":
                cur.words.append(self._word(stop))
                continue
            if self._at_redirect(c):
                self._redirect(cur, stop)
                continue
            if c in ";&|()":
                finish()
                if self.subshells and c == "(":
                    inside.append(c)
                elif c == ")" and inside and inside[-1] == "(":
                    inside.pop()
                self.i += 1
                while self.i < self.n and self.s[self.i] in ";&|" and \
                        self.s[self.i - 1] == self.s[self.i]:
                    self.i += 1
                if self.i < self.n and self.s[self.i - 1] == "|" and \
                        self.s[self.i] == "&":
                    self.i += 1
                continue
            cur.words.append(self._word(stop))
        finish()
        self.nest -= 1
        self.within = outer
        return cmds

    def _at_redirect(self, c):
        """Whether the reader stands on a redirect operator: `<`, `>`, `&>`,
        or a file-descriptor number followed by one (`2>`)."""
        if c in "<>":
            return True
        if c == "&" and self._peek(1) == ">":
            return not self.dash
        return c.isdigit() and bool(_REDIRECT_RE.match(self.s, self.i)) \
            and self._digits_then_redirect()

    def _digits_then_redirect(self):
        j = self.i
        while j < self.n and self.s[j].isdigit():
            j += 1
        return j < self.n and self.s[j] in "<>" and not (
            j + 1 < self.n and self.s[j + 1] == "(")

    def _arith_end(self, at):
        """Where the arithmetic whose second `(` is at `at` ends, or None when
        it is a subshell: bash takes `((` for arithmetic only when that `(`
        closes straight onto the outer `)`. None too when a quote, an escape
        or a `${ }` holds a parenthesis, or a word starts with `#`, so a
        miscount is read as commands and never skipped."""
        depth = braces = 0
        end, last = None, self.n
        for match in _ARITH_TOKEN_RE.finditer(self.s, at):
            token = match.group(0)
            if token in "()" and not braces:
                depth += 1 if token == "(" else -1
                if not depth:
                    last = match.end()
                    end = last + 1 if self.s.startswith(")", last) else None
                    break
            elif token == "${":
                braces += 1
            elif token == "}":
                braces = max(0, braces - 1)
            elif token in _ARITH_UNREAD or "(" in token or ")" in token:
                last = self.n if token in ("'", '"') else match.end()
                break
        # Subshells nested in each other are scanned once per level. A budget
        # keeps that linear; no real command nests this deep.
        self.scanned += last - at
        if self.scanned > _PARSE_NEST_LIMIT * self.n:
            raise Unparsed("nesting")
        return end

    def _skip_arith_command(self):
        """Step over a `(( ))` command; False when it is a subshell."""
        if self.posix:
            return False
        if self.subshells:
            end = self._arith_end(self.i + 1)
            if end is None:
                return False
            _arith_has_no_command(self.s[self.i:end])
            self.i = end
            return True
        start = self.i
        depth = 0
        while self.i < self.n:
            c = self.s[self.i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    self.i += 1
                    _arith_has_no_command(self.s[start:self.i])
                    return True
            self.i += 1
        raise Unparsed("unterminated-arithmetic")

    def _redirect(self, cur, stop):
        match = _REDIRECT_RE.match(self.s, self.i)
        if self.s[self.i] == "&":
            op = "&>>" if self.s.startswith("&>>", self.i) else "&>"
            self.i += len(op)
        else:
            op = match.group(2)
            self.i = match.end()
        while self.i < self.n and self.s[self.i] in " \t":
            self.i += 1
        if self.i >= self.n or self.s[self.i] in "\n;&|()<>":
            raise Unparsed("redirect-without-target")
        target = self._word(stop)
        if op in ("<<", "<<-"):
            delim = target.literal if target.literal is not None else target.glob
            self.pending.append((cur, delim, op == "<<-", target.quoted))
        else:
            cur.redirects.append((op, target))

    def _read_heredocs(self):
        while self.pending:
            cmd, delim, strip_tabs, quoted = self.pending.pop(0)
            body = []
            while True:
                if self.i >= self.n:
                    raise Unparsed("unterminated-heredoc")
                end = self.s.find("\n", self.i)
                line = self.s[self.i:] if end == -1 else self.s[self.i:end]
                self.i = self.n if end == -1 else end + 1
                check = line.lstrip("\t") if strip_tabs else line
                if check.rstrip("\r") == delim:
                    break
                body.append(line)
            cmd.heredocs.append(("\n".join(body), quoted))

    def _word(self, stop):
        word = Word()
        start = self.i
        lit = []

        def flush():
            if lit:
                word.parts.append(("lit", "".join(lit)))
                lit.clear()

        while self.i < self.n:
            c = self.s[self.i]
            if c in " \t\r\n;&|()":
                break
            if c in "<>":
                if self._peek(1) == "(":
                    flush()
                    self.i += 2
                    word.parts.append(("sub", self.parse(stop=")")))
                    continue
                break
            if c == "'":
                end = self.s.find("'", self.i + 1)
                if end == -1:
                    raise Unparsed("unbalanced-quote")
                lit.append(self.s[self.i + 1:end])
                word.quoted = True
                self.i = end + 1
                continue
            if c == "$" and self._peek(1) == "'" and not self.dash:
                lit.append(self._ansi_c())
                word.quoted = True
                continue
            if c == "$" and self._peek(1) == '"':
                self.i += 1
                continue
            if c == '"':
                flush()
                word.quoted = True
                self.i += 1
                self._dq(word, lit, flush)
                continue
            if c == "\\":
                if self.i + 1 >= self.n:
                    self.i += 1
                    continue
                nxt = self.s[self.i + 1]
                word.quoted = True
                if nxt != "\n":
                    lit.append(nxt)
                self.i += 2
                continue
            if c == "$":
                flush()
                self._dollar(word, lit)
                continue
            if c == "`":
                flush()
                word.parts.append(("sub", self._backtick()))
                continue
            lit.append(c)
            self.i += 1
        flush()
        word.raw = self.s[start:self.i]
        if not word.parts:
            word.parts.append(("lit", ""))
        return word

    def _ansi_c(self):
        self.i += 2
        out = []
        while True:
            if self.i >= self.n:
                raise Unparsed("unbalanced-quote")
            c = self.s[self.i]
            if c == "'":
                self.i += 1
                return "".join(out)
            if c == "\\" and self.i + 1 < self.n:
                nxt = self.s[self.i + 1]
                if nxt in _ANSI_ESCAPES:
                    out.append(_ANSI_ESCAPES[nxt])
                    self.i += 2
                    continue
                if nxt == "x" and self.s.startswith("{", self.i + 2):
                    # `\x{HH...}`: `$'\x{65}nv'` is `env` (bash 5.3).
                    match = re.match(r"\{([0-9A-Fa-f]+)\}", self.s[self.i + 2:])
                    if not match or int(match.group(1), 16) > 0x10FFFF:
                        raise Unparsed("bad-escape")
                    out.append(chr(int(match.group(1), 16)))
                    self.i += 2 + len(match.group(0))
                    continue
                if nxt == "x":
                    match = re.match(r"[0-9A-Fa-f]{1,2}", self.s[self.i + 2:])
                    if match:
                        out.append(chr(int(match.group(0), 16)))
                        self.i += 2 + len(match.group(0))
                        continue
                if nxt in "uU":
                    # `\uHHHH`, `\UHHHHHHHH`: `$'\u0065nv'` is `env`.
                    width = 4 if nxt == "u" else 8
                    match = re.match(r"[0-9A-Fa-f]{1,%d}" % width,
                                     self.s[self.i + 2:])
                    if match:
                        code = int(match.group(0), 16)
                        if code > 0x10FFFF:
                            raise Unparsed("bad-escape")
                        out.append(chr(code))
                        self.i += 2 + len(match.group(0))
                        continue
                if nxt == "c" and self.i + 2 < self.n:
                    # `\cX`: the control character, as bash makes it.
                    out.append(chr(ord(self.s[self.i + 2]) & 0x1F))
                    self.i += 3
                    continue
                if nxt in "01234567":
                    match = re.match(r"[0-7]{1,3}", self.s[self.i + 1:])
                    out.append(chr(int(match.group(0), 8)))
                    self.i += 1 + len(match.group(0))
                    continue
                out.append(c + nxt)
                self.i += 2
                continue
            out.append(c)
            self.i += 1

    def expansions(self):
        """The whole text as a `Word`, read as bash expands a here-document
        body or the inside of a `${ }`: a `"` is only a character, and the
        text of each substitution is untouched, quotes included."""
        if self.nest > _PARSE_NEST_LIMIT:
            raise Unparsed("nesting")
        word, lit = Word(), []

        def flush():
            if lit:
                word.parts.append(("lit", "".join(lit)))
                lit.clear()

        self._dq(word, lit, flush, quoted=False)
        flush()
        return word

    def _dq(self, word, lit, flush, quoted=True):
        """Inside double quotes, after the opening `"`; to the end of the
        text when not `quoted`."""
        outer, self.within = self.within, '"' if quoted else "<<"
        while True:
            if self.i >= self.n:
                if not quoted:
                    self.within = outer
                    return
                raise Unparsed("unbalanced-quote")
            c = self.s[self.i]
            if c == '"' and quoted:
                self.i += 1
                self.within = outer
                return
            if c == "\\" and self.i + 1 < self.n:
                nxt = self.s[self.i + 1]
                if nxt in '$`"\\':
                    lit.append(nxt)
                elif nxt != "\n":
                    lit.append(c + nxt)
                self.i += 2
                continue
            if c == "$":
                flush()
                self._dollar(word, lit)
                continue
            if c == "`":
                flush()
                word.parts.append(("sub", self._backtick()))
                continue
            lit.append(c)
            self.i += 1

    def _dollar(self, word, lit):
        nxt = self._peek(1)
        end = None
        if self.subshells and nxt == "(" and self._peek(2) == "(":
            end = self._arith_end(self.i + 2)
        if end is not None:
            _arith_has_no_command(self.s[self.i:end])
            self.i = end
            word.parts.append(("arith",))
            return
        if nxt == "(" and self._peek(2) == "(" and not self.subshells:
            start = self.i
            self.i += 3
            depth = 2
            while self.i < self.n and depth:
                if self.s[self.i] == "(":
                    depth += 1
                elif self.s[self.i] == ")":
                    depth -= 1
                self.i += 1
            if depth:
                raise Unparsed("unterminated-arithmetic")
            _arith_has_no_command(self.s[start:self.i])
            word.parts.append(("arith",))
            return
        if nxt == "(":
            self.i += 2
            word.parts.append(("sub", self.parse(stop=")")))
            return
        if nxt == "{" and self.exact:
            self._exact_braces(word)
            return
        if nxt == "{":
            self.i += 2
            content = self._braced()
            if content.startswith("!") and len(content) > 1:
                word.parts.append(("indirect",))
                return
            body = content[1:] if content.startswith("#") and len(content) > 1 \
                else content
            match = _NAME_RE.match(body)
            if match:
                name, rest = match.group(0), body[match.end():]
            elif body[:1] and body[0] in _SPECIAL_PARAM:
                name, rest = body[0], body[1:]
            else:
                raise Unparsed("bad-substitution")
            # The text after the name (`:-env`, `/a/b`, `:0:4`) rides along
            # as part[2]: in command position it can BE the program.
            word.parts.append(("var", name, rest) if rest else ("var", name))
            if rest and ("$" in rest or "`" in rest):
                if self.subshells:
                    inner = _BashReader(rest, True)
                    inner.nest = self.nest + 1
                    sub = inner.expansions()
                else:
                    inner = _BashReader('"' + rest.replace('"', '\\"') + '"')
                    inner.nest = self.nest
                    sub = inner._word(None)
                word.parts.extend(p for p in sub.parts if p[0] != "lit")
            return
        match = _NAME_RE.match(self.s, self.i + 1)
        if match:
            word.parts.append(("var", match.group(0)))
            self.i = match.end()
            return
        if nxt and nxt in _SPECIAL_PARAM:
            word.parts.append(("var", nxt))
            self.i += 2
            return
        lit.append("$")
        self.i += 1

    def _exact_braces(self, word):
        """A `${ }`, ended where bash ends it: only a `${` nests, a plain `{`
        does not (`${x:-{}`), and a `}` in quotes or in a substitution closes
        nothing. Each substitution is read once, in place."""
        self.nest += 1
        if self.nest > _PARSE_NEST_LIMIT:
            raise Unparsed("nesting")
        self.i += 2
        if self._peek() == "!" and self._peek(1) not in ("}", ""):
            word.parts.append(("indirect",))
            self.i += 1
        elif self._peek() == "#" and self._peek(1) not in ("}", ""):
            self.i += 1
        match = _NAME_RE.match(self.s, self.i)
        if match:
            name = match.group(0)
        elif self._peek() and self._peek() in _SPECIAL_PARAM:
            name = self._peek()
        else:
            raise Unparsed("bad-substitution")
        self.i += len(name)
        start = self.i
        # Inside double quotes bash still pairs a `'`. In posix mode, in dash
        # and in a here-document it is a character, except after an operator
        # that takes a pattern (`${x#'}'}`).
        quotes = not self.within or self._peek() in tuple("#%/^,") or (
            self.within == '"' and not (self.posix or self.apos))
        inner = Word()
        while self._peek() != "}":
            if self.i >= self.n:
                raise Unparsed("unterminated-substitution")
            self._exact_piece(inner, quotes)
        rest = self.s[start:self.i]
        self.i += 1
        self.nest -= 1
        word.parts.append(("var", name, rest) if rest else ("var", name))
        word.parts.extend(part for part in inner.parts if part[0] != "lit")

    def _exact_piece(self, inner, quotes):
        """Step over one character, quote or expansion inside a `${ }`."""
        c, nxt = self._peek(), self._peek(1)
        if c == "\\":
            self.i += 2
        elif c == "$" and nxt == "'" and quotes and not self.dash:
            self._ansi_c()
        elif c == "'" and quotes:
            end = self.s.find("'", self.i + 1)
            if end == -1:
                raise Unparsed("unbalanced-quote")
            self.i = end + 1
        elif c == '"':
            self.i += 1
            self._dq(inner, [], lambda: None)
        elif c == "$":
            self._dollar(inner, [])
        elif c == "`":
            inner.parts.append(("sub", self._backtick()))
        elif c in "<>" and nxt == "(" and not self.within:
            self.i += 2
            inner.parts.append(("sub", self.parse(stop=")")))
        else:
            self.i += 1

    def _braced(self):
        """After `${`: the content up to the matching `}`."""
        start = self.i
        depth = 1
        while self.i < self.n:
            c = self.s[self.i]
            if c == "\\":
                self.i += 2
                continue
            if c == "'":
                end = self.s.find("'", self.i + 1)
                if end == -1:
                    raise Unparsed("unbalanced-quote")
                self.i = end + 1
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    content = self.s[start:self.i]
                    self.i += 1
                    return content
            self.i += 1
        raise Unparsed("unterminated-substitution")

    def _backtick(self):
        self.i += 1
        out = []
        while True:
            if self.i >= self.n:
                raise Unparsed("unterminated-substitution")
            c = self.s[self.i]
            if c == "`":
                self.i += 1
                break
            if c == "\\" and self.i + 1 < self.n and self.s[self.i + 1] in "`$\\":
                out.append(self.s[self.i + 1])
                self.i += 2
                continue
            out.append(c)
            self.i += 1
        inner = _BashReader("".join(out), self.subshells, self.exact, self.posix,
                            self.dash, self.apos)
        inner.nest = self.nest
        return inner.parse()


def _track_case(words, inside):
    """Note in `inside` the `case` or `esac` a finished command starts with:
    the `)` of a pattern (`case a in a) env;; esac`) closes nothing."""
    for word in words:
        if word.quoted:
            return
        if word.literal == "case":
            inside.append("case")
            return
        if word.literal == "esac":
            if inside and inside[-1] == "case":
                inside.pop()
        elif word.literal not in _RESERVED and word.literal != "time":
            return


# --- the PowerShell reader -----------------------------------------------------------

_PS_VAR_RE = re.compile(r"(?:[A-Za-z_][\w]*:)?[A-Za-z_?][\w]*|[$?^_]")


class _Cut(list):
    """What stands before a statement's first such `&`. Main judges it with
    the rest of the statement; here only what is inside its groups is."""


def _ps_calls(word):
    """An `&` after `word` is the call operator: a command is expected."""
    return word.raw.endswith("=") or (word.literal or "").lower() == "return"


class _PsReader:
    """A quote-aware reader for PowerShell: statements of pipeline elements of
    words. `code` collects the text outside single-quoted strings and
    comments, for the member-access rules. With `amp_ends`, an `&` after a
    command ends the statement (CLDDEV-379). With `glued`, a `#` or `<#`
    written against a `}` or `)` starts a comment (CLDDEV-380)."""

    def __init__(self, text, amp_ends=False, glued=False):
        self.amp_ends = amp_ends
        self.glued = glued
        self.s = text
        self.i = 0
        self.n = len(text)
        self.code = []
        self.nest = 0

    def _peek(self, k=0):
        j = self.i + k
        return self.s[j] if j < self.n else ""

    def _amp_splits(self, cur):
        """This reading ends the statement at the `&` here: it follows the
        words `cur` and is not the call operator, `>&` or `&=`."""
        if not (self.amp_ends and cur) or _ps_calls(cur[-1]):
            return False
        return self.s[self.i - 1] != ">" and self._peek(1) != "="

    def _glued_comment(self, start):
        """With `glued`: a comment starts here, against a closing bracket."""
        if not (self.glued and self.i > start and self.s[self.i - 1] in "})"):
            return False
        return self.s[self.i] == "#" or self.s.startswith("<#", self.i)

    def parse(self, stop=None, one=False):
        """A list of statements; a statement is a list of elements; an
        element is a list of `Word`. With `one`, only the statement that
        starts here is read, up to its separator or an unopened bracket."""
        self.nest += 1
        if self.nest > _PARSE_NEST_LIMIT:
            raise Unparsed("nesting")
        stmts, elems, cur = [], [], []
        split = False  # an `&` has already ended a part of this statement

        def end_elem():
            nonlocal cur
            if cur:
                elems.append(cur)
            cur = []

        def end_stmt(cut=False):
            nonlocal elems, split
            end_elem()
            if elems:
                stmts.append(_Cut(elems) if cut else elems)
            elems, split = [], False

        while True:
            if self.i >= self.n:
                if stop:
                    raise Unparsed("unterminated-substitution")
                break
            c = self.s[self.i]
            if stop and c == stop:
                self.i += 1
                self.code.append(c)
                break
            if one and (c in "\n;)}" or self.s[self.i:self.i + 2] in ("&&", "||")):
                break
            if c in ")}":
                raise Unparsed("unbalanced-bracket")
            if c in " \t\r":
                self.i += 1
                self.code.append(" ")
                continue
            if c == "`" and self._peek(1) == "\n":
                self.i += 2
                continue
            if c in "\n;":
                end_stmt()
                self.i += 1
                self.code.append("\n")
                continue
            if c == "<" and self._peek(1) == "#":
                end = self.s.find("#>", self.i + 2)
                if end == -1:
                    raise Unparsed("unterminated-comment")
                self.i = end + 2
                continue
            if c == "#":
                while self.i < self.n and self.s[self.i] != "\n":
                    self.i += 1
                continue
            if c in "&|" and self._peek(1) == c:
                end_stmt()
                self.i += 2
                continue
            if c == "|":
                end_elem()
                self.i += 1
                self.code.append("|")
                continue
            if c == "&" and self._amp_splits(cur):
                end_stmt(cut=not split)
                split = True
                self.i += 1
                self.code.append("\n")
                continue
            if c == "&":
                cur.append(Word.lit("&"))
                self.i += 1
                self.code.append("&")
                continue
            cur.append(self._word(stop))
        end_stmt()
        self.nest -= 1
        return stmts

    def _word(self, stop):
        word = Word()
        start = self.i
        lit = []

        def flush():
            if lit:
                word.parts.append(("lit", "".join(lit)))
                lit.clear()

        while self.i < self.n:
            c = self.s[self.i]
            if c in " \t\r\n;|" or (stop and c == stop) or c in ")}":
                break
            if c in "<#" and self._glued_comment(start):
                break
            if c == "&" and (self._peek(1) == "&" or (
                    self.amp_ends and self.i > start
                    and self.s[self.i - 1] not in ">=")):
                break
            if c == "`":
                if self.i + 1 < self.n:
                    lit.append(self.s[self.i + 1])
                    self.code.append(self.s[self.i:self.i + 2])
                self.i += 2
                word.quoted = True
                continue
            if c == "@" and self._peek(1) in "'\"" and self._here_start():
                flush()
                self._here_string(word, lit, flush)
                continue
            if c == "'":
                lit.append(self._sq())
                word.quoted = True
                continue
            if c == '"':
                flush()
                word.quoted = True
                self.i += 1
                self.code.append('"')
                self._dq(word, lit, flush, '"')
                continue
            if c == "$":
                flush()
                self._dollar(word, lit)
                continue
            if c in "(" or (c in "@$" and self._peek(1) == "("):
                flush()
                opened = self.i
                self.i += 2 if c in "@$" else 1
                self.code.append("(")
                word.parts.append(("sub", self.parse(stop=")")))
                if c == "(":
                    word.groups.append((c, opened - start, self.i - start))
                continue
            if c == "{" or (c == "@" and self._peek(1) == "{"):
                flush()
                opened = self.i
                self.i += 2 if c == "@" else 1
                self.code.append("{")
                word.parts.append(("sub", self.parse(stop="}")))
                if c == "{":
                    word.groups.append((c, opened - start, self.i - start))
                continue
            lit.append(c)
            self.code.append(c)
            self.i += 1
        flush()
        word.raw = self.s[start:self.i]
        word.source = (self.s, start)
        if not word.parts:
            word.parts.append(("lit", ""))
        return word

    def _here_start(self):
        j = self.i + 2
        while j < self.n and self.s[j] in " \t":
            j += 1
        return j < self.n and self.s[j] in "\r\n"

    def _here_string(self, word, lit, flush):
        quote = self.s[self.i + 1]
        nl = self.s.find("\n", self.i)
        close = re.compile(r"\n[ \t]*" + re.escape(quote) + "@")
        match = close.search(self.s, nl)
        if not match:
            raise Unparsed("unterminated-here-string")
        body = self.s[nl + 1:match.start()]
        self.i = match.end()
        if quote == "'":
            lit.append(body)
            self.code.append("''")
            return
        inner = _PsReader('"' + body.replace('"', '`"') + '"', self.amp_ends)
        inner.nest = self.nest
        sub = inner._word(None)
        word.parts.extend(sub.parts)
        self.code.extend(inner.code)

    def _sq(self):
        out = []
        self.i += 1
        while True:
            if self.i >= self.n:
                raise Unparsed("unbalanced-quote")
            c = self.s[self.i]
            if c == "'":
                if self._peek(1) == "'":
                    out.append("'")
                    self.i += 2
                    continue
                self.i += 1
                self.code.append("''")
                return "".join(out)
            out.append(c)
            self.i += 1

    def _dq(self, word, lit, flush, quote):
        while True:
            if self.i >= self.n:
                raise Unparsed("unbalanced-quote")
            c = self.s[self.i]
            if c == quote:
                if self._peek(1) == quote:
                    lit.append(quote)
                    self.i += 2
                    continue
                self.i += 1
                self.code.append(quote)
                return
            if c == "`" and self.i + 1 < self.n:
                lit.append(self.s[self.i + 1])
                self.i += 2
                continue
            if c == "$":
                flush()
                self._dollar(word, lit)
                continue
            lit.append(c)
            self.code.append(c)
            self.i += 1

    def _dollar(self, word, lit):
        nxt = self._peek(1)
        if nxt == "(":
            self.i += 2
            self.code.append("$(")
            word.parts.append(("sub", self.parse(stop=")")))
            return
        if nxt == "{":
            end = self.s.find("}", self.i + 2)
            if end == -1:
                raise Unparsed("unterminated-substitution")
            name = self.s[self.i + 2:end]
            self.code.append(self.s[self.i:end + 1])
            self.i = end + 1
            word.parts.append(("var", name))
            return
        match = _PS_VAR_RE.match(self.s, self.i + 1)
        if match:
            self.code.append(self.s[self.i:match.end()])
            word.parts.append(("var", match.group(0)))
            self.i = match.end()
            return
        lit.append("$")
        self.code.append("$")
        self.i += 1


# --- judging ---------------------------------------------------------------------------


class _Layer(collections.abc.MutableSet):
    """A set over another set, which it never changes."""

    def __init__(self, base):
        self.base, self.added, self.removed = base, set(), set()

    def __contains__(self, item):
        return item in self.added or (item not in self.removed
                                      and item in self.base)

    def __iter__(self):
        yield from self.added
        for item in self.base:
            if item not in self.removed and item not in self.added:
                yield item

    def __len__(self):
        return sum(1 for _ in self)

    def add(self, value):
        self.added.add(value)
        self.removed.discard(value)

    def discard(self, value):
        self.added.discard(value)
        self.removed.add(value)


class _Ctx:
    """What one judgement found, and the names the command assigned."""

    def __init__(self, subshells=False, exact=False, posix=False, extra=""):
        self.subshells = subshells  # how every `_BashReader` in it reads
        self.exact = exact
        self.posix = posix  # `exact`, and the text is for sh, dash or ash
        self.extra = extra  # "", or the CLDDEV-316 reading this is
        self.dash = False
        self.amp_ends = None  # how the PowerShell text being read takes `&`
        self.added_reading = False  # a judgement main does not make
        self.as_main = False  # judge as main does, with no checks added
        self.apos = extra == "posix"
        self.other_shell = False  # text was handed to a shell but bash
        self.names_posix = False  # a word that may turn on bash's posix mode
        self.found = []
        self.assigned = {}  # name -> literal value, or None (not literal)
        self.tainted = set()  # names assigned from a credential's value

    def reader(self, text):
        return _BashReader(text, self.subshells, self.exact, self.posix,
                           self.dash, self.apos)

    def again(self):
        """A `_Ctx` that reads as this one does now and knows the same names,
        but has found nothing."""
        ctx = _Ctx(self.subshells, self.exact, self.posix, self.extra)
        ctx.dash, ctx.apos = self.dash, self.apos
        ctx.amp_ends = self.amp_ends
        ctx.added_reading, ctx.as_main = self.added_reading, self.as_main
        ctx.assigned, ctx.tainted = dict(self.assigned), set(self.tainted)
        return ctx

    def aside(self):
        """A `_Ctx` for a judgement main does not make: it knows the names this
        one knows, and what it assigns stays in it (CLDDEV-379). Unlike
        `again` it copies none of them, so it can be made for every `return`."""
        other = _Ctx(subshells=self.subshells, exact=self.exact,
                     posix=self.posix, extra=self.extra)
        other.dash, other.apos = self.dash, self.apos
        other.amp_ends, other.as_main = self.amp_ends, self.as_main
        other.added_reading = True
        other.assigned = collections.ChainMap({}, self.assigned)
        other.tainted = _Layer(self.tainted)
        return other

    def hear(self, other, nesting=False):
        """Take what `other` found, and nothing it assigned. That it found the
        text nested too deep is taken only with `nesting`: otherwise main's
        verdict stands."""
        for label in other.found:
            if nesting or label != "could-not-tell:nesting":
                self.add(label)
        self.other_shell |= other.other_shell
        self.names_posix |= other.names_posix

    def secret(self, name):
        """`name` is credential-named, or was assigned from one in this
        command (`T="$API_TOKEN"; echo "$T"`, `env T="$API_TOKEN" printenv T`)."""
        return is_secret_name(name) or name in self.tainted

    def add(self, label):
        if label not in self.found:
            self.found.append(label)


def _deeper(depth, ctx):
    if depth + 1 > MAX_DEPTH:
        ctx.add("could-not-tell:nesting")
        return False
    return True


def _bash_text(text, depth, ctx):
    """Judge bash `text` at nesting `depth`, and again with each arithmetic
    `<<` as a word: the reader takes one for a here-document and would read
    the lines after it as data (CLDDEV-299). What the second reading assigns
    stays in it, so it can add a label and never settle a name."""
    _bash_reading(text, depth, ctx)
    import crew_arith  # pylint: disable=import-outside-toplevel
    plain = crew_arith.shifts_as_words(text)
    if plain != text:
        again = ctx.again()
        _bash_reading(plain, depth, again)
        for label in again.found:
            ctx.add(label)
        ctx.tainted |= again.tainted
        ctx.other_shell |= again.other_shell
        ctx.names_posix |= again.names_posix


def _other_shell_text(text, depth, ctx, shell=""):
    """Judge `text` handed to another shell, `shell` when the command names
    it. Unless that shell is known to have the `(( ))` command, the exact
    reading takes a `((` for the two subshells dash and ash run
    (CLDDEV-311). The CLDDEV-316 readings also drop what the shell may lack."""
    outer = ctx.posix, ctx.dash, ctx.apos
    ctx.posix = ctx.exact and shell not in _ARITH_SHELLS
    if ctx.extra:
        ctx.dash = shell not in _AMP_SHELLS
        ctx.apos = ctx.extra == "posix" or shell != "bash"
    if shell != "bash":
        ctx.other_shell = True
    _bash_text(text, depth, ctx)
    ctx.posix, ctx.dash, ctx.apos = outer


def _bash_reading(text, depth, ctx):
    try:
        cmds = ctx.reader(text).parse()
    except Unparsed as exc:
        ctx.add(f"could-not-tell:{exc.args[0]}")
        return
    except RecursionError:
        ctx.add("could-not-tell:nesting")
        return
    _bash_cmds(cmds, depth, ctx)


def _bash_cmds(cmds, depth, ctx):
    for cmd in cmds:
        _bash_cmd(cmd, depth, ctx)


def _nested_parts(words, depth, ctx, shell="bash"):
    for word in words:
        if word.has("indirect"):
            ctx.add("could-not-tell:indirect-expansion")
        for nested in word.nested():
            if not _deeper(depth, ctx):
                continue
            if shell == "bash":
                _bash_cmds(nested, depth + 1, ctx)
            else:
                _ps_stmts(nested, depth + 1, ctx)


def _note_posix(words, ctx):
    """Note a word that may turn on bash's posix mode: `--posix`, `-posix`,
    `-o posix`, `SHELLOPTS=posix`, `POSIXLY_CORRECT=1`."""
    if not ctx.names_posix:
        ctx.names_posix = any("posix" in w.glob.lower() or
                              "posix" in w.raw.lower() for w in words)


def _bash_cmd(cmd, depth, ctx):
    _note_posix(cmd.words, ctx)
    _nested_parts(cmd.words + [w for _, w in cmd.redirects], depth, ctx)
    for op, target in cmd.redirects:
        if op in ("<", "<>") and _is_environ_path(target.glob):
            ctx.add("env-dump:proc-environ")
    for body, quoted in cmd.heredocs:
        # An unquoted heredoc's substitutions run in the outer shell.
        if not quoted and ("$(" in body or "`" in body):
            try:
                if ctx.subshells:
                    word = ctx.reader(body).expansions()
                else:
                    word = _BashReader('"' + body.replace("\\", "\\\\")
                                       .replace('"', '\\"') + '"')._word(None)
                _nested_parts([word], depth, ctx)
            except Unparsed as exc:
                # The older reading escapes the quotes inside a substitution,
                # so it fails on ordinary text (`$(echo "it's")`).
                if ctx.subshells:
                    ctx.add(f"could-not-tell:{exc.args[0]}")
    _argv(cmd.words, cmd, depth, ctx)


def _is_glob_word(text):
    """`text` holds a glob or a brace expansion: `*`, `?`, a `[...]`, or a
    `{a,b}` / `{a..b}`. Plain scans, not one regular expression: a regex
    over a word of repeated `[` was quadratic."""
    if "*" in text or "?" in text:
        return True
    at = text.find("[")
    if at != -1 and "]" in text[at + 1:]:
        return True
    at = text.find("{")
    if at != -1:
        end = text.find("}", at + 1)
        inner = text[at + 1:] if end == -1 else text[at + 1:text.rfind("}")]
        return end != -1 and ("," in inner or ".." in inner)
    return False


_RESERVED = frozenset(("!", "{", "}", "do", "then", "else", "elif", "if",
                       "while", "until", "done", "fi", "esac", "in", "[[", "]]",
                       "coproc"))
_SHELLS = frozenset(("bash", "sh", "zsh", "dash", "ksh", "mksh", "ash",
                     "busybox-sh"))
# The shells with a `(( ))` command. `sh` is dash or ash on many systems, and
# a shell named by a variable is not known.
_ARITH_SHELLS = frozenset(("bash", "zsh", "ksh", "mksh"))
# The shells with `&>` and `$'...'`. dash 0.5.12 has neither, and one
# of the shells installed as ksh (loksh) has neither.
_AMP_SHELLS = frozenset(("bash", "zsh", "mksh"))
# A program that is all its applets: `busybox env`, `busybox64.exe sh -c`.
_BUSYBOX_RE = re.compile(r"^(?:busybox|toybox)"
                         r"(?:64u?|32|[.-]static|-[a-z0-9_]*[0-9][a-z0-9_]*)?$")
_PY_RE = re.compile(r"^(?:python[0-9.]*|pypy[0-9.]*|py)$")
# Options that take the next word, per interpreter: without them the word
# after `-W`, `-r`, `-I` reads as the script and the `-c`/`-e` code after it
# is never scanned (`node -r dotenv/config -e ...`).
_PY_WITH_ARG = ("-W", "-X", "-Q")
_NODE_WITH_ARG = ("-r", "--require", "--import", "--loader",
                  "--experimental-loader", "-C", "--conditions", "--input-type",
                  "--env-file", "--title")
_PRINTERS = frozenset(("echo", "printf", "print"))
_GREPS = frozenset(("grep", "egrep", "fgrep", "zgrep", "rg", "ag"))


def _head_name(text):
    name = text.replace("\\", "/").rsplit("/", 1)[-1]
    lower = name.lower()
    if lower.endswith(".exe"):
        name = name[:-4]
    return name


def _record_assignment(word, ctx):
    raw = word.literal if word.literal is not None else word.glob
    name = re.match(r"[A-Za-z_][A-Za-z0-9_]*", raw).group(0)
    eq = raw.index("=")
    value = word.literal[eq + 1:] if word.literal is not None else None
    ctx.assigned[name] = value
    if any(ctx.secret(var) for var in word.vars):
        ctx.tainted.add(name)
    elif not raw[:eq].endswith("+"):
        ctx.tainted.discard(name)  # `T+=x` appends: T keeps what it held


def _is_assignment(word):
    first = word.parts[0] if word.parts else None
    return bool(first and first[0] == "lit" and _ASSIGN_RE.match(first[1]))


def _lits(words):
    """Every word's literal text, or None when any is not literal."""
    out = []
    for word in words:
        if word.literal is None:
            return None
        out.append(word.literal)
    return out


def _option_width(text, with_arg):
    """How many words the option word `text` spans: 2 when it takes the
    next word as its value, else 1. A short cluster is read letter by letter
    (`sudo -iu USER`, `ssh -tp 22`): the first letter that takes a value
    takes the rest of the word, or the next word when it ends the cluster."""
    if text in with_arg:
        return 2
    if text.startswith("--") or len(text) <= 2:
        return 1
    for index in range(1, len(text)):
        if "-" + text[index] in with_arg:
            return 2 if index == len(text) - 1 else 1
    return 1


def _skip_options(words, with_arg, start=1, stop_at_operand=True):
    """Index of the first operand after options; options in `with_arg` take
    the next word."""
    i = start
    while i < len(words):
        text = words[i].literal
        if text is None:
            return i
        if text == "--":
            return i + 1
        if not text.startswith("-") or text == "-":
            return i
        i += _option_width(text, with_arg)
    return i


def _stdin_bodies(cmd):
    """Herestring and heredoc bodies fed to this command: (text or None)."""
    if cmd is None:
        return []
    out = [w.literal for op, w in cmd.redirects if op == "<<<"]
    out.extend(body for body, _ in cmd.heredocs)
    return out


def _argv(words, cmd, depth, ctx, shell="bash"):
    """Judge one simple command's words."""
    # Assignments and reserved words, in whatever order they lead the
    # command (`do T=$X cmd`, `T=1 if ...`).
    while words and (_is_assignment(words[0])
                     or words[0].literal in _RESERVED):
        if _is_assignment(words[0]):
            _record_assignment(words[0], ctx)
        words = words[1:]
    if not words:
        return
    head = words[0]
    if head.literal in ("for", "select"):
        if len(words) > 1 and words[1].literal:
            ctx.assigned[words[1].literal] = None
        return
    if head.literal == "case":
        return
    if head.literal == "function":
        _argv(words[2:], cmd, depth, ctx, shell)
        return
    if head.literal == "time":
        _argv(words[2:] if len(words) > 1 and words[1].literal == "-p"
              else words[1:], cmd, depth, ctx, shell)
        return
    if head.literal is None:
        _program_from_variable(words, cmd, depth, ctx)
        return
    if _is_glob_word(head.literal):
        # `/usr/bin/en?`, `/usr/bin/e*v`, `{/usr/bin/env,}`: the shell may
        # expand the name to a program this guard would refuse.
        ctx.add("could-not-tell:program-glob")
        return
    name = _head_name(head.literal)
    lower = name.lower()
    handler = _HANDLERS.get(name) or _HANDLERS.get(lower)
    if handler is None and _PY_RE.match(lower):
        handler = _interp("python", ("-c",), cluster="c", with_arg=_PY_WITH_ARG)
    if handler is None and _BUSYBOX_RE.match(lower):
        handler = _h_busybox
    if handler is not None:
        if handler(words, cmd, depth, ctx) is not False:
            return
    _operands_check(name, words, ctx)


def _program_from_variable(words, cmd, depth, ctx):
    head = words[0]
    var = head.simple_var
    if any(part[0] == "var" and len(part) > 2 for part in head.parts):
        # `${UNSET:-env}`, `${X/a/env}`: the expansion can supply its own
        # program name, so the session's value is no answer.
        ctx.add("could-not-tell:program-expansion")
        return
    if var is None:
        ctx.add("could-not-tell:program")
        return
    if var in ctx.assigned:
        value = ctx.assigned[var]
        if value is None or not value.strip():
            ctx.add("could-not-tell:program")
            return
        _argv([Word.lit(value)] + words[1:], cmd, depth, ctx)
        return
    # From the session's environment: the program is not judged, inline code
    # handed to it is.
    if var.upper() in ("SHELL", "BASH", "SH"):
        _shell(words, cmd, depth, ctx)
        return
    flags = ("-c", "-e", "-E", "-r", "--eval", "-p", "--print")
    for i, word in enumerate(words[1:-1], start=1):
        if word.literal in flags:
            code = words[i + 1].literal
            if code is None:
                ctx.add("could-not-tell:code")
            else:
                _scan_code(code, "any", ctx)
    _operands_check(var, words, ctx)


def _operands_check(name, words, ctx):
    """A `/proc/<pid>/environ` operand of a program that is not mention-only."""
    mention = set()
    lower = name.lower()
    if lower in _PRINTERS or lower in ("write-output", "write-host"):
        return
    if lower == "git" and len(words) > 1:
        sub = words[1].literal
        if sub == "commit":
            for i, word in enumerate(words):
                text = word.literal or ""
                if text in ("-m", "--message") and i + 1 < len(words):
                    mention.add(i + 1)
                elif text.startswith("-m") or text.startswith("--message="):
                    mention.add(i)
        elif sub == "grep":
            mention |= _grep_pattern(words, 2)
    elif lower in _GREPS:
        mention |= _grep_pattern(words, 1)
    for i, word in enumerate(words[1:], start=1):
        if i in mention:
            continue
        if _is_environ_path(word.glob):
            ctx.add("env-dump:proc-environ")
        elif word.literal is None and _may_be_environ_path(word.glob):
            ctx.add("could-not-tell:environ-path")


def _may_be_environ_path(glob_text):
    """A non-literal path whose last segment could be `environ` and has
    literal text of its own (`$d/environ`, `"$P"/env*`), not a bare `$f`."""
    if "/" not in glob_text:
        return False
    last = glob_text.rsplit("/", 1)[-1]
    return bool(last.strip("*?")) and fnmatch.fnmatchcase("environ", last)


def _grep_pattern(words, start):
    """Indexes of grep's pattern operand(s)."""
    out = set()
    explicit = False
    for i in range(start, len(words)):
        text = words[i].literal or ""
        if text in ("-e", "--regexp") and i + 1 < len(words):
            out.add(i + 1)
            explicit = True
        elif text.startswith("--regexp="):
            out.add(i)
            explicit = True
        elif text in ("-f", "--file"):
            explicit = True
    if explicit:
        return out
    with_arg = {"-A", "-B", "-C", "-m", "--max-count", "-d", "-D", "-t",
                "--type", "-g", "--glob", "--include", "--exclude"}
    i = _skip_options(words, with_arg, start)
    if i < len(words):
        out.add(i)
    return out


# --- handlers ------------------------------------------------------------------------


def _h_env(words, cmd, depth, ctx):
    i = 1
    ignore = False
    assigned = []
    while i < len(words):
        word = words[i]
        text = word.literal
        if _is_assignment(word):
            _record_assignment(word, ctx)
            assigned.append(word)
            i += 1
            continue
        if text is None:
            break
        if text in ("--help", "--version"):
            return True
        if text in ("-i", "--ignore-environment", "-"):
            ignore = True
            i += 1
        elif text in ("-u", "--unset", "-C", "--chdir"):
            i += 2
        elif text.startswith(("--unset=", "--chdir=")):
            i += 1
        elif text in ("-S", "--split-string") or text.startswith(
                "--split-string=") or (text.startswith("-S") and len(text) > 2):
            if text.startswith("--split-string="):
                code = text.split("=", 1)[1]
            elif len(text) > 2 and not text.startswith("--"):
                code = text[2:]
            else:
                code = words[i + 1].literal if i + 1 < len(words) else None
            if code is None:
                ctx.add("could-not-tell:code")
            elif _deeper(depth, ctx):
                _bash_text(code, depth + 1, ctx)
            return True
        elif text == "--":
            i += 1
            break
        elif text.startswith("-") and len(text) > 1:
            if not text.startswith("--") and "i" in text.split("u")[0]:
                ignore = True
            i += 1
        else:
            break
    while i < len(words) and _is_assignment(words[i]):
        _record_assignment(words[i], ctx)
        assigned.append(words[i])
        i += 1
    rest = words[i:]
    if not rest:
        if not ignore:
            ctx.add("env-dump:env")
        # `env -i T="$GITHUB_TOKEN"` prints what it was handed.
        elif any(ctx.secret(name) for word in assigned
                 for name in word.vars):
            ctx.add("secret-read:env")
        return True
    _argv(rest, cmd, depth, ctx)
    return True


def _h_printenv(words, cmd, depth, ctx):
    del cmd, depth
    if any(w.literal in ("--help", "--version") for w in words[1:]):
        return True
    operands = [w for w in words[1:] if not (w.literal or "x").startswith("-")]
    if not operands:
        ctx.add("env-dump:printenv")
    for word in operands:
        if word.literal is None:
            ctx.add("could-not-tell:printenv-name")
        elif ctx.secret(word.literal):
            ctx.add("secret-read:printenv")
    return True


def _h_set(words, cmd, depth, ctx):
    del cmd, depth
    if len(words) == 1:
        ctx.add("env-dump:set")
    return True


def _declare_like(form, words, ctx, functions_ok=True):
    opts, operands = [], []
    for word in words[1:]:
        text = word.literal
        if text is not None and text[:1] in "-+" and len(text) > 1 \
                and not operands:
            opts.append(text)
        else:
            operands.append(word)
    letters = "".join(o[1:] for o in opts)
    if not operands:
        if functions_ok and ("f" in letters or "F" in letters):
            return True
        ctx.add(f"env-dump:{form}")
        return True
    for word in operands:
        if _is_assignment(word):
            _record_assignment(word, ctx)
            continue
        if "p" in letters:
            if word.literal is None:
                ctx.add("could-not-tell:declare-name")
            elif ctx.secret(word.literal):
                ctx.add(f"secret-read:{form}")
    return True


def _h_declare(words, cmd, depth, ctx):
    del cmd, depth
    return _declare_like(_head_name(words[0].literal), words, ctx)


def _h_export(words, cmd, depth, ctx):
    del cmd, depth
    return _declare_like("export", words, ctx)


def _h_readonly(words, cmd, depth, ctx):
    del cmd, depth
    return _declare_like("readonly", words, ctx)


def _h_local(words, cmd, depth, ctx):
    del cmd, depth
    for word in words[1:]:
        if _is_assignment(word):
            _record_assignment(word, ctx)
    return True


def _h_systemctl(words, cmd, depth, ctx):
    del cmd, depth
    if any(w.literal == "show-environment" for w in words[1:]):
        ctx.add("env-dump:systemctl")
    return False


def _h_tmux(words, cmd, depth, ctx):
    del cmd, depth
    for i, word in enumerate(words):
        if word.literal in ("show-environment", "showenv"):
            j = _skip_options(words, {"-t"}, i + 1)
            names = words[j:]
            if not names:
                ctx.add("env-dump:tmux")
            for name in names:
                if name.literal is None or is_secret_name(name.literal):
                    ctx.add("secret-read:tmux")
            return True
    return False


_PS_WITH_ARG = set("-o -O -p -u -U -g -G -t -C -q --format --pid --sort "
                   "--ppid --user --group --tty".split())


def _h_ps(words, cmd, depth, ctx):
    del cmd, depth
    i = 1
    while i < len(words):
        text = words[i].literal
        if text is None:
            i += 1
            continue
        if text.startswith("-"):
            if text in _PS_WITH_ARG or (len(text) > 1 and not text.startswith(
                    "--") and text[-1] in "oOpuUgGtCq"):
                i += 2
                continue
            i += 1
            continue
        if text.isalpha():
            if "e" in text:
                ctx.add("env-dump:ps")
                return True
            if any(ch in text for ch in "oOpUtk"):
                i += 2
                continue
        i += 1
    return False


def _h_printer(words, cmd, depth, ctx):
    del cmd, depth
    if _head_name(words[0].literal) == "printf" and any(
            (w.literal or "").startswith("-v") for w in words[1:2]):
        return True
    for word in words[1:]:
        if any(ctx.secret(v) for v in word.vars):
            ctx.add(f"secret-read:{_head_name(words[0].literal)}")
    return True


def _h_eval(words, cmd, depth, ctx):
    del cmd
    if len(words) > 1 and words[1].literal == "--":
        words = words[1:]
    texts = _lits(words[1:])
    if texts is None:
        ctx.add("could-not-tell:eval")
        return True
    if _deeper(depth, ctx):
        _bash_text(" ".join(texts), depth + 1, ctx)
    return True


def _h_alias(words, cmd, depth, ctx):
    del cmd
    for word in words[1:]:
        text = word.literal
        if text is None:
            ctx.add("could-not-tell:alias")
            continue
        if "=" in text and _deeper(depth, ctx):
            _bash_text(text.split("=", 1)[1], depth + 1, ctx)
    return True


_MISSING = object()
_STDIN_FILES = frozenset(("/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"))


def _script_is_a_stream(word):
    """The script operand is not a file this reader could ever be shown:
    a process substitution (`bash <(echo env)`) or stdin by name."""
    if word.has("sub"):
        return True
    return word.literal is not None \
        and _normal_path(word.literal) in _STDIN_FILES


def _h_source(words, cmd, depth, ctx):
    del cmd, depth
    i = 2 if len(words) > 1 and words[1].literal == "--" else 1
    if len(words) > i and _script_is_a_stream(words[i]):
        ctx.add("could-not-tell:stdin-code")
    return True


def _h_trap(words, cmd, depth, ctx):
    """`trap CODE SIGNAL...`: the code runs later, in this shell."""
    del cmd
    i = _skip_options(words, ())
    if i >= len(words) - 1:
        return True
    # Variables are written back as `${NAME}` (`trap "rm -f $tmp" EXIT`):
    # the shell that runs the trap expands them, as ssh's remote one does.
    if words[i].has("sub") or words[i].simple_var is not None:
        ctx.add("could-not-tell:code")  # `trap "$X" EXIT`, as `eval "$X"`
        return True
    code = words[i].dollar
    if code not in ("", "-") and _deeper(depth, ctx):
        _bash_text(code, depth + 1, ctx)
    return True


def _h_busybox(words, cmd, depth, ctx):
    """`busybox APPLET ARGS`. Its shell is ash whatever the applet is called.
    Not final: the operands are checked for busybox itself as well."""
    rest = words[1:]
    if rest and rest[0].literal in _ARITH_SHELLS:
        rest = [Word.lit("sh")] + rest[1:]
    _argv(rest, cmd, depth, ctx)
    return False


def _code_word(word, depth, ctx):
    """Judge a word that a program hands to a shell this text does not name.
    A variable in it is written back, as for `trap`."""
    if word.has("sub") or word.simple_var is not None:
        ctx.add("could-not-tell:code")
    elif _deeper(depth, ctx):
        _other_shell_text(word.dollar, depth + 1, ctx)


def _h_flock(words, cmd, depth, ctx):
    """`flock FILE COMMAND...` and `flock FILE -c CODE`."""
    rest = words[_skip_options(words, _FLOCK_WITH_ARG) + 1:]
    if rest and rest[0].literal in ("-c", "--command"):
        for word in rest[1:2]:
            _code_word(word, depth, ctx)
    else:
        _argv(rest, cmd, depth, ctx)
    return False


_FLOCK_WITH_ARG = ("-w", "--wait", "--timeout", "-E", "--conflict-exit-code")
_SCRIPT_WITH_ARG = "EIOBTmo"


def _h_script(words, cmd, depth, ctx):
    """`script -c CODE [FILE]`, the option anywhere and in any spelling; with
    no code, the text on its standard input is what its shell runs."""
    found = False
    for i, word in enumerate(words[1:], start=1):
        text = word.dollar
        code = None
        name, equals, value = text.partition("=")
        if len(name) > 3 and "--command".startswith(name):
            code = Word.lit(value) if equals else None
        elif text.startswith("-") and not text.startswith("--"):
            at = next((k for k, c in enumerate(text) if c == "c"
                       or c in _SCRIPT_WITH_ARG), None)
            if at is None or text[at] != "c":
                continue
            code = Word.lit(text[at + 1:]) if text[at + 1:] else None
        else:
            continue
        found = True
        if code is None:
            for following in words[i + 1:i + 2]:
                _code_word(following, depth, ctx)
        elif word.has("sub"):
            ctx.add("could-not-tell:code")
        elif _deeper(depth, ctx):
            _other_shell_text(code.literal, depth + 1, ctx)
    if not found and _stdin_bodies(cmd):
        _shell_stdin(cmd, depth, ctx)
    return False


def _h_su(words, cmd, depth, ctx):
    """`su [user] -c CODE`: the code runs in the target user's shell."""
    del cmd
    for i, word in enumerate(words[1:], start=1):
        text = word.literal
        if text is None:
            if word.glob.startswith("--command="):
                ctx.add("could-not-tell:code")
            continue
        code = _MISSING
        if text in ("-c", "--command") or (
                text.startswith("-") and not text.startswith("--")
                and text.endswith("c") and len(text) > 2):
            # `-c CODE`, and a cluster ending in it (`su -lc CODE`).
            code = words[i + 1].literal if i + 1 < len(words) else None
        elif text.startswith("--command="):
            code = text.split("=", 1)[1]
        if code is None:
            ctx.add("could-not-tell:code")
        elif code is not _MISSING and _deeper(depth, ctx):
            _other_shell_text(code, depth + 1, ctx)
    return True


def _shell_stdin(cmd, depth, ctx, shell=""):
    """Judge what a shell reads from its standard input."""
    bodies = _stdin_bodies(cmd)
    for body in bodies:
        if body is None:
            ctx.add("could-not-tell:code")
        elif _deeper(depth, ctx):
            _other_shell_text(body, depth + 1, ctx, shell)
    if not bodies:
        # A shell with no script, no `-c` and no body this reader was
        # handed runs whatever its stdin carries: `echo env | bash`,
        # `bash < f`, and the same shell nested in `bash -c bash`, a
        # `( )` group or a loop, where no pipe is in sight.
        ctx.add("could-not-tell:stdin-code")


def _shell(words, cmd, depth, ctx):
    shell = _head_name(words[0].literal or "").lower()
    i = 1
    code_mode = from_stdin = False
    operand = None
    while i < len(words):
        text = words[i].literal
        if text is None:
            operand = i
            break
        if text == "--":
            operand = i + 1 if i + 1 < len(words) else None
            break
        if text in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
            continue
        if text == "-":
            # `bash -`: the script is stdin, and the rest are its arguments.
            break
        if text.startswith("-") and len(text) > 1 and not text.startswith("--"):
            if "s" in text[1:] and "c" not in text[1:]:
                # `bash -s [args]`: the script is stdin, unless a `-c`
                # follows. `bash -posix -c CODE` looks the same here.
                from_stdin = True
                if code_mode:
                    break  # `-c -s ls`: could-not-tell, as it always was
                i += 1
                continue
            if "c" in text[1:]:
                code_mode = True
                # `bash -c'env'` is one word, `-cenv`: bash reads the letters
                # after `c` as more options, but they are scanned as code too,
                # so a cluster cannot carry a dump past this reader.
                attached = text[1:].split("c", 1)[1]
                if attached and _deeper(depth, ctx):
                    _other_shell_text(attached, depth + 1, ctx, shell)
            i += 1
            if text[-1] in "oO" and i < len(words) \
                    and not _script_is_a_stream(words[i]) \
                    and not (words[i].literal or "").startswith(("-", "+")):
                # `bash -eo pipefail -c CODE`: the name is no script. After
                # a `c` it is judged as well, as it was before CLDDEV-316.
                name = words[i].literal
                if code_mode and name is None:
                    ctx.add("could-not-tell:code")
                elif code_mode and _deeper(depth, ctx):
                    _other_shell_text(name, depth + 1, ctx, shell)
                i += 1
            continue
        if text.startswith("--"):
            i += 1
            continue
        if text.startswith("+") and len(text) > 1:
            i += 1  # `bash +x -c CODE`: an option turned off
            continue
        operand = i
        break
    if code_mode:
        if operand is None or operand >= len(words):
            # `xargs bash -c`: the code is appended by whoever runs this.
            ctx.add("could-not-tell:code")
            return True
        code = words[operand].literal
        if code is None:
            ctx.add("could-not-tell:code")
        elif _deeper(depth, ctx):
            _other_shell_text(code, depth + 1, ctx, shell)
        if not from_stdin:
            return True
    if operand is None or from_stdin:
        _shell_stdin(cmd, depth, ctx, shell)
    elif operand < len(words) and _script_is_a_stream(words[operand]):
        bodies = _stdin_bodies(cmd) if not words[operand].has("sub") else []
        for body in bodies:
            if body is None:
                ctx.add("could-not-tell:code")
            elif _deeper(depth, ctx):
                _other_shell_text(body, depth + 1, ctx, shell)
        if not bodies:
            ctx.add("could-not-tell:stdin-code")
    return True


def _h_shell(words, cmd, depth, ctx):
    return _shell(words, cmd, depth, ctx)


def _interp(lang, flags, cluster="", program_operand=False, with_arg=(),
            subcommand=None):
    """A handler for an interpreter: inline code after one of `flags` (or a
    single-dash cluster ending in a letter of `cluster`), the first operand
    when `program_operand` (awk, jq), and stdin bodies when no script."""
    with_arg = set(with_arg)
    letters = cluster or "".join(f[1] for f in flags
                                 if len(f) == 2 and f[0] == "-")

    def handler(words, cmd, depth, ctx):
        del depth
        codes = []
        i = 1
        operand = None
        explicit_file = False
        while i < len(words):
            word = words[i]
            text = word.literal
            if text is None:
                if program_operand and operand is None:
                    codes.append(None)
                    operand = i
                i += 1
                continue
            if subcommand and text == subcommand and operand is None:
                if i + 1 < len(words):
                    codes.append(words[i + 1].literal)
                operand = i
                break
            matched = False
            for flag in flags:
                if text == flag:
                    nxt = words[i + 1].literal if i + 1 < len(words) else ""
                    if nxt is not None and _is_code_flag(nxt, flags, letters):
                        # `node -p -e CODE`: `-p` here only says "print";
                        # the next flag carries the code.
                        i += 1
                    else:
                        codes.append(nxt)
                        i += 2
                    matched = True
                    break
                if flag.startswith("--") and text.startswith(flag + "="):
                    codes.append(text[len(flag) + 1:])
                    i += 1
                    matched = True
                    break
            if matched:
                continue
            at = _code_letter_at(text, letters)
            if at is not None:
                # `-cCODE`, `-eCODE`, `-neCODE`: the code is the rest of the
                # word; `-Bc CODE`, `-le CODE`, `-pe CODE`: it is the next
                # word. A run of code letters (`-pe`, `-peCODE`) is read
                # every way it could split: the rest after each letter of the
                # run is scanned, and the next word too when the run ends the
                # word. The next word is scanned but not skipped, so a word
                # misread as a cluster cannot hide the real code flag after it.
                end = at
                while end < len(text) and text[end] in letters:
                    if end - at >= _CODE_RUN_LIMIT:
                        # No real cluster is this long; reading every split
                        # of a huge one is quadratic (a hook timeout).
                        ctx.add("could-not-tell:code-cluster")
                        break
                    codes.append(text[end + 1:])
                    end += 1
                if end == len(text) and i + 1 < len(words):
                    codes.append(words[i + 1].literal)
                i += 1
                continue
            if text in ("-f", "--from-file"):
                explicit_file = True
                i += 2
                continue
            if text in with_arg:
                i += 3 if text in ("--arg", "--argjson", "--slurpfile",
                                   "--rawfile") else 2
                continue
            if text.startswith("-") and text != "-":
                i += 1
                continue
            if operand is None:
                operand = i
                if program_operand and not explicit_file and not codes:
                    codes.append(text)
            # Not a stop: a word read as the script may be the value of an
            # option this table does not list (`node --disable-warning X -p
            # CODE`), so any code flag after it is still read.
            i += 1
        if not codes and (operand is None or words[operand].literal == "-"):
            codes.extend(_stdin_bodies(cmd))
            if not codes and not program_operand:
                # `echo 'print(os.environ)' | python3`, `python3 < f`: the
                # code is whatever stdin carries, wherever the pipe is.
                ctx.add("could-not-tell:stdin-code")
        elif not program_operand and operand is not None \
                and _script_is_a_stream(words[operand]):
            ctx.add("could-not-tell:stdin-code")
        for code in codes:
            if code is None:
                ctx.add("could-not-tell:code")
            else:
                _scan_code(code, lang, ctx)
        _operands_check(_head_name(words[0].literal), words, ctx)
        return True

    return handler


_CODE_RUN_LIMIT = 6


def _is_code_flag(text, flags, letters):
    """`text` is itself a code flag (`-e`, `--eval`, `--eval=...`, `-pe`),
    so it cannot be the code another flag was waiting for."""
    if text in flags:
        return True
    if any(flag.startswith("--") and text.startswith(flag + "=")
           for flag in flags):
        return True
    return text.startswith("-") and text != "-" \
        and _code_letter_at(text, letters) is not None


def _code_letter_at(text, letters):
    """The index of the first code-flag letter in a single-dash option word
    (`-c`, `-Bc`, `-cCODE`, `-neCODE`), or None."""
    if not letters or not text.startswith("-") or text.startswith("--") \
            or len(text) < 2:
        return None
    for index, char in enumerate(text[1:], start=1):
        if char in letters:
            return index
    return None


def _h_cmd(words, cmd, depth, ctx):
    del cmd, depth
    for i, word in enumerate(words[1:], start=1):
        text = (word.literal or "").lower()
        # `//c` is how Git Bash spells `/c` (MSYS rewrites a lone `/c` into
        # a path), so both reach cmd.exe as the same switch.
        if text in ("/c", "/k", "/r", "//c", "//k", "//r"):
            rest = _lits(words[i + 1:])
            if rest is None:
                ctx.add("could-not-tell:code")
            else:
                _cmd_text(" ".join(rest), ctx)
            return True
    return False


def _cmd_text(text, ctx):
    """A cmd.exe command line: `set` listing, `echo %SECRET%`."""
    for part in re.split(r"&&|\|\||&|\|", text.strip().strip('"')):
        part = part.strip().lstrip("@").strip().strip('"').strip()
        match = re.match(r"(\S+)\s*(.*)$", part, re.S)
        if not match:
            continue
        verb, rest = match.group(1).lower(), match.group(2)
        if verb == "set" and "=" not in rest and not rest.lower().startswith(
                ("/a", "/p")):
            ctx.add("env-dump:cmd-set")
        elif verb == "echo" or verb.startswith("echo."):
            for name in re.findall(r"%([^%\s]+)%", rest):
                if is_secret_name(name.split(":", 1)[0]):
                    ctx.add("secret-read:cmd-echo")


_PS_OPTION_RE = re.compile(r"^-[A-Za-z]+$")


def _ps_option(word):
    """A pwsh/powershell option word, lowercased, or None for anything
    else."""
    text = word.literal
    if text is None or not _PS_OPTION_RE.match(text):
        return None
    return text.lower()


def _ps_is(option, full, shortest):
    """`option` abbreviates `full` (PowerShell takes any unambiguous
    prefix), down to `shortest`."""
    return len(option) >= len(shortest) and full.startswith(option)


def _h_pwsh(words, cmd, depth, ctx):
    # Every option word is read before any positional one: an option's
    # value (`-ExecutionPolicy Bypass`, `-Version 5.1`) is not where the
    # options end, so `-Command` or `-EncodedCommand` after it still counts.
    for i, word in enumerate(words[1:], start=1):
        option = _ps_option(word)
        if option is None:
            continue
        if option in ("-e", "-ec") or _ps_is(option, "-encodedcommand", "-en"):
            ctx.add("could-not-tell:encoded-command")
            return True
        if _ps_is(option, "-command", "-c") or option in ("-commandwithargs",
                                                          "-cwa"):
            rest = words[i + 1:]
            if len(rest) == 1 and rest[0].literal == "-":
                _pwsh_stdin(cmd, depth, ctx)
            else:
                _pwsh_code(rest, depth, ctx)
            return True
        if _ps_is(option, "-file", "-f"):
            if i + 1 < len(words) and words[i + 1].literal == "-":
                _pwsh_stdin(cmd, depth, ctx)
            return True
    operands = [i for i, word in enumerate(words[1:], start=1)
                if word.literal is None or _ps_option(word) is None]
    if not operands:
        # No command, no file: the code is whatever stdin carries.
        _pwsh_stdin(cmd, depth, ctx)
        return True
    if words[operands[0]].literal == "-":
        _pwsh_stdin(cmd, depth, ctx)  # `powershell -`: commands from stdin
        return True
    if _head_name(words[0].literal or "").lower() != "powershell":
        return True  # pwsh 7: the first positional is a script file
    # Windows PowerShell 5.1 reads its first positional argument as
    # `-Command`. Which word that is depends on which options take a value,
    # so the command is read from every word it could start at.
    if len(operands) > _PS_POSITIONAL_LIMIT:
        ctx.add("could-not-tell:code")
        return True
    for i in operands:
        _pwsh_code(words[i:], depth, ctx)
    return True


_PS_POSITIONAL_LIMIT = 12


def _pwsh_stdin(cmd, depth, ctx):
    bodies = _stdin_bodies(cmd)
    for body in bodies:
        if body is None:
            ctx.add("could-not-tell:code")
        elif _deeper(depth, ctx):
            _ps_text(body, depth + 1, ctx)
    if not bodies:
        ctx.add("could-not-tell:stdin-code")


def _pwsh_code(words, depth, ctx):
    rest = _lits(words)
    if rest is None:
        ctx.add("could-not-tell:code")
    elif _deeper(depth, ctx):
        _ps_text(" ".join(rest), depth + 1, ctx)


def _h_ssh(words, cmd, depth, ctx):
    del cmd
    with_arg = set("-b -c -D -E -e -F -I -i -J -L -l -m -O -o -p -Q -R -S -W "
                   "-w -B -P".split())
    i = _skip_options(words, with_arg)
    rest = words[i + 1:]
    if not rest:
        return True
    if _deeper(depth, ctx):
        _other_shell_text(" ".join(w.dollar for w in rest), depth + 1, ctx)
    return True


def _h_container(words, cmd, depth, ctx):
    if len(words) < 2 or words[1].literal != "exec":
        return False
    with_arg = set("-e --env -u --user -w --workdir --env-file --detach-keys "
                   "-c --container".split())
    i = _skip_options(words, with_arg, 2)
    _argv(words[i + 1:], cmd, depth, ctx)
    return True


def _h_kubectl(words, cmd, depth, ctx):
    if not any(w.literal == "exec" for w in words[1:]):
        return False
    for i, word in enumerate(words):
        if word.literal == "--":
            _argv(words[i + 1:], cmd, depth, ctx)
            return True
    return True


def _h_wsl(words, cmd, depth, ctx):
    i = 1
    exec_mode = False
    while i < len(words):
        text = words[i].literal
        if text in ("-d", "--distribution", "-u", "--user", "--cd"):
            i += 2
            continue
        if text in ("-e", "--exec"):
            exec_mode = True
            i += 1
            break
        if text == "--":
            i += 1
            break
        if text and text.startswith("-"):
            i += 1
            continue
        break
    rest = words[i:]
    if not rest:
        return True
    if exec_mode:
        _argv(rest, cmd, depth, ctx)
    elif _deeper(depth, ctx):
        _other_shell_text(" ".join(w.dollar for w in rest), depth + 1, ctx)
    return True


def _h_find(words, cmd, depth, ctx):
    i = 1
    found = False
    while i < len(words):
        if words[i].literal in ("-exec", "-execdir", "-ok", "-okdir"):
            found = True
            j = i + 1
            while j < len(words) and words[j].literal not in (";", "+"):
                j += 1
            _argv(words[i + 1:j], cmd, depth, ctx)
            i = j + 1
            continue
        i += 1
    if not found:
        return False
    return True


def _wrapper(with_arg=(), positional=0, lookup=()):
    """A wrapper that runs the rest of its words as a command."""
    with_arg = set(with_arg)

    def handler(words, cmd, depth, ctx):
        i = 1
        while i < len(words):
            text = words[i].literal
            if text is None:
                break
            if text in lookup:
                return True
            if text == "--":
                i += 1
                break
            if text.startswith("-") and len(text) > 1:
                i += _option_width(text, with_arg)
                continue
            break
        while i < len(words) and _is_assignment(words[i]):
            _record_assignment(words[i], ctx)
            i += 1
        i += positional
        _argv(words[i:], cmd, depth, ctx)
        return True

    return handler


# Every sudo option that takes a value (sudo(8)), so none of them can hand its
# value over as the program (`sudo -T 5 env`).
_SUDO_WITH_ARG = ("-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U", "-D", "-R",
                  "-T", "--user", "--group", "--close-from", "--host",
                  "--prompt", "--role", "--type", "--other-user", "--chdir",
                  "--chroot", "--command-timeout")


def _sudo_shell(text):
    """The option word `text` asks sudo for a shell: `-s`, `-i`, a cluster
    with either (`-ns`, `-iu USER`), `--shell`, `--login`."""
    if text.startswith("--"):
        return len(text) > 3 and ("--shell".startswith(text)
                                  or "--login".startswith(text))
    for letter in text[1:]:
        if letter in "si":
            return True
        if "-" + letter in _SUDO_WITH_ARG:
            return False
    return False


def _h_sudo(words, cmd, depth, ctx):
    """`sudo COMMAND`. With `-s` or `-i` and no command a shell reads its
    standard input. A command that is one word is judged as shell text too:
    current sudo escapes it, and nothing useful is refused by not trusting
    that."""
    _wrapper(_SUDO_WITH_ARG)(words, cmd, depth, ctx)
    end = _skip_options(words, _SUDO_WITH_ARG)
    i, shell = 1, False
    while i < end:
        text = words[i].literal
        shell = shell or _sudo_shell(text)
        i += _option_width(text, _SUDO_WITH_ARG)
    if not shell:
        return True
    while end < len(words) and _is_assignment(words[end]):
        end += 1
    if end >= len(words):
        _shell_stdin(cmd, depth, ctx)
    elif end == len(words) - 1 and _deeper(depth, ctx):
        _other_shell_text(words[end].dollar, depth + 1, ctx)
    return True


def _h_watch(words, cmd, depth, ctx):
    i = 1
    exec_mode = False
    while i < len(words):
        text = words[i].literal
        if text in ("-n", "--interval", "-q", "--equexit"):
            i += 2
            continue
        if text in ("-x", "--exec"):
            exec_mode = True
            i += 1
            continue
        if text and text.startswith("-"):
            i += 1
            continue
        break
    rest = words[i:]
    if not rest:
        return True
    if exec_mode:
        _argv(rest, cmd, depth, ctx)
        return True
    texts = _lits(rest)
    if texts is None:
        ctx.add("could-not-tell:code")
    elif _deeper(depth, ctx):
        _other_shell_text(" ".join(texts), depth + 1, ctx)
    return True


_HANDLERS = {
    "env": _h_env,
    "printenv": _h_printenv,
    "set": _h_set,
    "export": _h_export,
    "declare": _h_declare,
    "typeset": _h_declare,
    "readonly": _h_readonly,
    "local": _h_local,
    "systemctl": _h_systemctl,
    "tmux": _h_tmux,
    "ps": _h_ps,
    "echo": _h_printer,
    "printf": _h_printer,
    "print": _h_printer,
    "eval": _h_eval,
    "trap": _h_trap,
    "su": _h_su,
    "alias": _h_alias,
    "source": _h_source,
    ".": _h_source,
    "cmd": _h_cmd,
    "pwsh": _h_pwsh,
    "powershell": _h_pwsh,
    "ssh": _h_ssh,
    "docker": _h_container,
    "podman": _h_container,
    "kubectl": _h_kubectl,
    "wsl": _h_wsl,
    "find": _h_find,
    "watch": _h_watch,
    "sudo": _h_sudo,
    "flock": _h_flock,
    "script": _h_script,
    "doas": _wrapper(("-u", "-C")),
    "command": _wrapper(lookup=("-v", "-V")),
    "builtin": _wrapper(),
    "exec": _wrapper(("-a",)),
    "nohup": _wrapper(),
    "nice": _wrapper(("-n", "--adjustment")),
    "timeout": _wrapper(("-s", "--signal", "-k", "--kill-after"), positional=1),
    "stdbuf": _wrapper(("-i", "-o", "-e")),
    "setsid": _wrapper(),
    "xargs": _wrapper(("-I", "-n", "-P", "-d", "-E", "-L", "-s", "-a",
                       "--max-args", "--max-procs", "--delimiter",
                       "--arg-file", "--max-lines", "--max-chars")),
    "node": _interp("node", ("-e", "--eval", "-p", "--print"),
                    with_arg=_NODE_WITH_ARG),
    "bun": _interp("node", ("-e", "--eval", "-p", "--print"),
                   with_arg=_NODE_WITH_ARG),
    "deno": _interp("node", ("--eval",), subcommand="eval"),
    "perl": _interp("perl", ("-e", "-E"), cluster="eE",
                    with_arg=("-I", "-M", "-m")),
    "ruby": _interp("ruby", ("-e",), cluster="e",
                    with_arg=("-I", "-r", "-C", "-E", "-F")),
    "php": _interp("php", ("-r",), with_arg=("-d", "-c", "-z")),
    "awk": _interp("awk", (), program_operand=True, with_arg=("-F", "-v")),
    "gawk": _interp("awk", (), program_operand=True, with_arg=("-F", "-v")),
    "mawk": _interp("awk", (), program_operand=True, with_arg=("-F", "-v")),
    "nawk": _interp("awk", (), program_operand=True, with_arg=("-F", "-v")),
    "jq": _interp("jq", (), program_operand=True,
                  with_arg=("--arg", "--argjson", "--slurpfile", "--rawfile",
                            "--indent", "-L")),
}
for _shell_name in _SHELLS:
    _HANDLERS[_shell_name] = _h_shell


# --- PowerShell judging ---------------------------------------------------------------

_PS_DRIVE_RE = re.compile(
    r"^(?:Microsoft\.PowerShell\.Core\\)?(?:(?P<env>env:|Environment::)|"
    r"(?P<var>variable:))[\\/]?(?P<rest>.*)$", re.IGNORECASE)
_PS_WRITE_CMDLETS = frozenset((
    "set-item", "si", "new-item", "ni", "remove-item", "ri", "rm", "del",
    "erase", "rd", "rmdir", "clear-item", "cli", "rename-item", "rni", "ren",
    "set-variable", "sv", "new-variable", "nv", "remove-variable", "rv",
    "clear-variable", "clv"))
_PS_READ_CMDLETS = frozenset((
    "get-item", "gi", "get-childitem", "gci", "dir", "ls", "get-content", "gc",
    "cat", "type", "get-itemproperty", "gp", "get-itempropertyvalue", "gpv"))
_PS_PRINTERS = frozenset((
    "write-output", "echo", "write", "write-host", "write-information",
    "out-host", "out-string", "out-default"))
_PS_GETENVS_RE = re.compile(
    r"\[\s*(?:System\s*\.\s*)?Environment\s*\]\s*::\s*GetEnvironmentVariables\b",
    re.IGNORECASE)
_PS_GETENV_RE = re.compile(
    r"\[\s*(?:System\s*\.\s*)?Environment\s*\]\s*::\s*GetEnvironmentVariable\s*"
    r"\(\s*['\"]([^'\"]+)['\"]", re.IGNORECASE)
# `GetEnvironmentVariable($n)`: a name that is not a string literal may be a
# credential's, so printing it is could-not-tell.
_PS_GETENV_NONLITERAL_RE = re.compile(
    r"\[\s*(?:System\s*\.\s*)?Environment\s*\]\s*::\s*GetEnvironmentVariable\s*"
    r"\(\s*(?![\s'\")])", re.IGNORECASE)
_PS_STARTINFO_RE = re.compile(r"\.\s*StartInfo\s*\.\s*Environment(?:Variables)?\b",
                              re.IGNORECASE)
_PS_ASSIGN_OPS = frozenset(("=", "+=", "-=", "*=", "/=", "%=", "??="))


def _ps_text(text, depth, ctx):
    """Judge PowerShell `text` at nesting `depth`, and, when that finds
    nothing, again with each `&` after a command as the end of a statement.
    The second reading is made `aside`, so it can only add a label.
    Text nested in either is read the one way its outer text is, so the work
    does not double at each level."""
    if ctx.amp_ends is not None:
        _ps_reading(text, depth, ctx)
        return
    ctx.amp_ends = False
    _ps_reading(text, depth, ctx)
    if "&" in text and not ctx.found and not ctx.as_main:
        aside = ctx.aside()
        aside.amp_ends = True
        _ps_reading(text, depth, aside)
        ctx.hear(aside)
    ctx.amp_ends = None


def _ps_reading(text, depth, ctx):
    reader = _PsReader(text, ctx.amp_ends)
    try:
        stmts = reader.parse()
    except Unparsed as exc:
        ctx.add(f"could-not-tell:{exc.args[0]}")
        return
    except RecursionError:
        ctx.add("could-not-tell:nesting")
        return
    code = "".join(reader.code)
    if _PS_GETENVS_RE.search(code):
        ctx.add("env-dump:GetEnvironmentVariables")
    if _PS_STARTINFO_RE.search(code):
        ctx.add("env-dump:StartInfo")
    _ps_stmts(stmts, depth, ctx)


def _ps_stmts(stmts, depth, ctx):
    for elems in stmts:
        for index, words in enumerate(elems):
            if isinstance(elems, _Cut):
                _nested_parts(words, depth, ctx, shell="powershell")
                continue
            _ps_elem(words, index == 0, depth, ctx, alone=len(elems) == 1)


# A whole control statement, as `_ps_shape` writes it, keywords in any case
# (PowerShell's own rule). Only a keyword's letters are matched as ASCII:
# a function's name may hold any letter.
_PS_NAME = r"[\w.:\-]+"
_PS_CONTROL_RE = re.compile(
    r"(?ai:if|elseif) \( \{(?: (?ai:elseif) \( \{)*(?: (?ai:else) \{)?"
    r"|(?ai:else) \{|(?ai:while) \( \{|(?ai:do) \{ (?ai:while|until) \("
    r"|(?ai:param) \(|(?ai:function) " + _PS_NAME + r"(?: \()? \{")
# A keyword that takes a block, or goes on with one, where a statement starts.
_PS_BLOCK_RE = re.compile(
    r"((?ai:elseif|else|if|while|until|do|foreach|for|switch|try|catch|finally"
    r"|trap|filter|function|param))(?![\w.:\\/\-])")
# What may stand before such a keyword: a loop label, or `$name =`.
_PS_LEAD_RE = re.compile(
    r"\s*(?::\w+\s+)?"
    r"(?:(?:\[[^=$]*\]\s*)?\$(?:\{[^}]*\}|[\w:?]+)(?:\.\w+|\[[^\]]*\])*"
    r"\s*(?:,\s*(?=\$)|(?:\?\?|[+\-*/%])?=\s*))*"
    r"(?::\w+\s+)?")
_PS_EQUALS_RE = re.compile(r"\s*=")
_PS_SPACE_RE = re.compile(r"\s*")
_PS_KEYWORDS = frozenset((
    "if", "elseif", "else", "while", "do", "param", "function"))
# A keyword with the group it takes, as `_ps_shape` writes it.
_PS_OPENS_RE = re.compile(
    r"(?:(?:if|elseif|while|param) \(|(?:else|do) \{|function " + _PS_NAME +
    r"(?: \()? \{)", re.IGNORECASE)
# A control keyword written against a group or alone.
_PS_MORE_RE = re.compile(r"(?:elseif|else|while|until|if|do|param)(?![^({])",
                         re.IGNORECASE)


def _ps_shape(words):
    """`words` as a line of tokens: `(` or `{` for each group, the text
    between groups as it stands, and `?` for text that is not a bare name."""
    out = []
    for word in words:
        at = 0
        for opener, start, end in word.groups + [(None, len(word.raw), 0)]:
            text = word.raw[at:start]
            if text:
                out.append(text if re.fullmatch(_PS_NAME, text) else "?")
            if opener:
                out.append(opener)
            at = end
    return " ".join(out)


def _ps_is_control(words):
    """`words` are one control statement, read to its end."""
    return bool(_PS_CONTROL_RE.fullmatch(_ps_shape(words)))


def _ps_after(word, at):
    """Where the groups and keywords from `at` on end in `word.raw`."""
    groups = {start: end for _, start, end in word.groups}
    while at < len(word.raw):
        if at in groups:
            at = groups[at]
            continue
        match = _PS_MORE_RE.match(word.raw, at)
        if not match:
            break
        at = match.end()
    return at


def _ps_leftover(words):
    """What follows the statements that a keyword, in any case, starts: the
    words after their keywords, names and groups. Empty when `words` start
    with no keyword, or when nothing follows. `if = 1` in a hashtable is a
    key, not a statement. One pass, however long the chain."""
    head = words[0]
    if head.quoted or (head.literal or "").lower() not in _PS_KEYWORDS \
            or not _PS_OPENS_RE.match(_ps_shape(words)):
        return []  # not a statement this can read: main's verdict stands
    named = False
    for index, word in enumerate(words):
        start = 0
        if named:  # a function's name, up to any group written against it
            start = word.groups[0][1] if word.groups else len(word.raw)
            named = False
        end = _ps_after(word, start)
        if word.raw and end == len(word.raw):
            continue
        if not word.quoted and (word.literal or "").lower() == "function":
            named = True
            continue
        if not end:
            return words[index:]
        try:
            tail = _PsReader(word.raw[end:]).parse()
        except Unparsed:
            return []  # main's verdict stands
        return (tail[0][0] if tail else []) + words[index + 1:]
    return []


def _ps_block_at(text, at):
    """The keyword of a block statement that starts at `at`, or None."""
    here = _PS_LEAD_RE.match(text, at).end()
    keyword = _PS_BLOCK_RE.match(text, here)
    if not keyword or _PS_EQUALS_RE.match(text, keyword.end()):
        return None  # `for = 1` in a hashtable is a key, not a statement
    return keyword


def _ps_after_blocks(words, amp_ends):
    """What follows, on the same line, the block statements that `words` start
    with. A block ends at its closing brace, so what comes after it is a
    further command. Empty when `words` start with no such statement, or
    nothing follows. One pass, however many blocks.

    The reader takes a comment written against a `}` or `)` for part of the
    word, and so loses its end. A statement that has one is read again, from
    where it starts, with comments there read as comments."""
    # A call (`&`) or dot-sourcing (`.`) names a command, not a block
    # statement. The reader's `&` word has no text and no place in the source.
    if words[0].literal in ("&", ".") or not _ps_block_at(
            " ".join(w.raw for w in words), 0):
        return []
    if any(mark in w.raw for w in words for mark in ("}<#", ")<#", "}#", ")#")):
        text, start = words[0].source
        reader = _PsReader(text, amp_ends, glued=True)
        reader.i = start
        try:
            stmts = reader.parse(one=True)
        except Unparsed as exc:
            if exc.args[0] == "unterminated-comment":
                return []  # not a script PowerShell runs
            raise
        if not stmts:
            return []
        words = stmts[0][0]
    groups, base = [], 0
    for word in words:
        groups.extend((base + start, opener, base + end)
                      for opener, start, end in word.groups)
        base += len(word.raw) + 1
    text = " ".join(w.raw for w in words)
    done, at, group = None, 0, 0
    while True:
        keyword = _ps_block_at(text, at)
        if not keyword:
            break
        opener = "(" if keyword.group(1).lower() in (
            "param", "while", "until") else "{"
        while group < len(groups) and (groups[group][0] < keyword.end()
                                       or groups[group][1] != opener):
            group += 1
        if group == len(groups):
            break
        at = groups[group][2]
        if opener == "(" and keyword.group(1).lower() != "param":
            # `while (...)` of a loop takes a body; that of `do` does not.
            body = _PS_SPACE_RE.match(text, at).end()
            if group + 1 < len(groups) and groups[group + 1][:2] == (body, "{"):
                at = groups[group + 1][2]
        done = at
    if done is None or done >= len(text):
        return []
    tail = _PsReader(text[done:], glued=True).parse()
    return tail[0][0] if tail else []


def _ps_hear_tail(words, depth, ctx, alone):
    """Judge what follows the blocks `words` start with. It is judged
    `aside`, so it can only add a label."""
    aside = ctx.aside()
    try:
        rest = _ps_after_blocks(words, ctx.amp_ends)
    except Unparsed as exc:
        ctx.add(f"could-not-tell:{exc.args[0]}")
        return
    if rest:
        _ps_command(rest, True, depth, aside, alone)
        ctx.hear(aside, nesting=True)


def _ps_return(words, depth, ctx, alone):
    """What `return` hands back gets the verdict main gives it on its own.
    A chain of `return` is stepped over, not recursed into, and no group is
    judged again."""
    at = 0
    while at < len(words) and (words[at].literal or "").lower() == "return":
        at += 1
    words = words[at:]
    if not words:
        return
    head = words[0]
    if head.raw.startswith("{"):
        return  # a script block is a value; its inside is judged already
    if head.raw.startswith((",", "!", "-", "+")):
        # A value main's reading takes for a program: only what it holds.
        if any(_ps_word_secrets(w) for w in words):
            ctx.add("secret-read:env-var")
        return
    aside = ctx.aside()
    aside.as_main, aside.amp_ends = True, False
    aside.added_reading = False
    _ps_command(words, True, depth, aside, alone)
    ctx.hear(aside, nesting=True)


def _ps_word_secrets(word):
    names = [v for v in word.vars if v.lower().startswith("env:")]
    names.extend(_PS_GETENV_RE.findall(word.raw))
    return any(is_secret_name(n) for n in names)


def _ps_elem(words, first, depth, ctx, alone=False):
    _nested_parts(words, depth, ctx, shell="powershell")
    _ps_command(words, first, depth, ctx, alone)


def _ps_command(words, first, depth, ctx, alone=False):
    """Judge the words of an element whose groups are already judged."""
    _note_posix(words, ctx)
    assigned = False
    if len(words) > 1 and words[1].literal in _PS_ASSIGN_OPS and \
            words[0].raw.startswith("$"):
        words = words[2:]
        assigned = True
    elif words and re.match(r"^\$[\w:{}]+\s*[+\-*/%?]?=", words[0].raw):
        if first and not ctx.as_main:
            _ps_hear_tail(words, depth, ctx, alone)
        return
    if not words:
        return
    if alone and _ps_is_control(words):
        return  # `_nested_parts` has judged what is inside every group
    # A group that an `&` was split off from: its inside is judged already.
    if ctx.added_reading and words[0].raw.startswith("{"):
        return
    if not ctx.as_main:
        rest = _ps_leftover(words)
        if rest:
            aside = ctx.aside()
            _ps_command(rest, True, depth, aside, alone)
            ctx.hear(aside)
        elif first:
            # Not both: `rest` above is judged by this function, tail and all,
            # and two readings at each nesting level would double the work.
            _ps_hear_tail(words, depth, ctx, alone)
        if len(words) > 1 and (words[0].literal or "").lower() == "return":
            _ps_return(words, depth, ctx, alone)
    shape = _ps_shape(words).lower()
    if shape.startswith("function ") and "{" in shape and \
            not _PS_CONTROL_RE.fullmatch(shape):
        # The words after `function NAME` are not judged below.
        ctx.add("could-not-tell:program")
        return
    head = words[0]
    raw = head.raw
    if raw.startswith(("$", "[", "(", '"', "'", "@")) or raw[:1].isdigit():
        if first and not assigned and any(_ps_word_secrets(w) for w in words):
            ctx.add("secret-read:env-var")
        elif first and not assigned and any(
                _PS_GETENV_NONLITERAL_RE.search(w.raw) for w in words):
            ctx.add("could-not-tell:env-name")
        return
    if head.literal in ("&", "."):
        rest = words[1:]
        if not rest:
            return
        target = rest[0]
        if target.has("sub") and target.literal is None and \
                not target.vars and len(target.parts) == 1:
            return
        if target.literal is None:
            ctx.add("could-not-tell:program")
            return
        words = rest
        head = target
    if head.literal is None:
        ctx.add("could-not-tell:program")
        return
    name = _head_name(head.literal)
    lower = name.lower()
    if lower not in _PS_WRITE_CMDLETS:
        for word in words[1:]:
            text = word.literal if word.literal is not None else word.glob
            if text.startswith("-") and ":" in text:
                text = text.split(":", 1)[1]
            match = _PS_DRIVE_RE.match(text)
            if not match:
                continue
            rest = match.group("rest")
            if match.group("var"):
                if rest == "" or any(ch in rest for ch in "*?["):
                    ctx.add("env-dump:variable-drive")
                continue
            if rest == "" or any(ch in rest for ch in "*?["):
                ctx.add("env-dump:env-drive")
            elif lower in _PS_READ_CMDLETS and is_secret_name(rest):
                ctx.add("secret-read:env-drive")
    if lower in ("get-variable", "gv"):
        operands = [w for w in words[1:]
                    if not (w.literal or "").startswith("-")]
        if not operands or any("*" in w.glob for w in operands):
            ctx.add("env-dump:Get-Variable")
        return
    if lower in ("invoke-expression", "iex"):
        rest = words[1:]
        if rest and rest[0].literal and rest[0].literal.lower() == "-command":
            rest = rest[1:]
        texts = _lits(rest)
        if texts is None or not rest:
            ctx.add("could-not-tell:iex")
        elif _deeper(depth, ctx):
            _ps_text(" ".join(texts), depth + 1, ctx)
        return
    if lower in _PS_PRINTERS:
        if any(_ps_word_secrets(w) for w in words[1:]):
            ctx.add("secret-read:env-var")
        return
    if lower in ("set", "export", "declare", "typeset", "readonly", "local",
                 "print", "printf"):
        # PowerShell aliases (`set` is Set-Variable) or not commands at all
        # here; the bash rules for these words do not apply.
        _operands_check(name, words, ctx)
        return
    _argv(words, None, depth, ctx, shell="powershell")


# --- the entry points --------------------------------------------------------------------


def findings(text, shell="bash"):
    """Every label the guard finds in `text`, read as `shell` (`bash` or
    `powershell`). Empty means nothing to refuse. Never raises for any
    input: an internal error is could-not-tell.

    Text that can hold a substitution (written, or as an escape such as
    `\\x28`) is judged twice: with each `((` bash runs as a subshell read as
    one (CLDDEV-305), and as before that. Either reading refuses, so the newer
    can only add a refusal. The choice is made once here, not per nested text:
    two readings at every level would be exponential in the nesting. Text the
    newer reading finds nested too deep is refused already, and the older one
    has no such limit on `${ }`, so it is not made.

    Text that can also hold a `${ }` or a `((` is judged once more, exactly
    (CLDDEV-311): a `${ }` ends where bash ends it, and a `((` handed to sh,
    dash or ash is two subshells. That reading has a `_Ctx` of its own and
    leaves the others as they were, so it too can only add a refusal.

    Only text all of these allow is judged again (CLDDEV-316): once as a shell
    that lacks what bash adds would read it, when it hands text to a shell
    that may not be bash, and once as bash's posix mode reads it, when it
    names that mode."""
    found = {}
    other_shell = names_posix = False
    readings = [(False, False)]
    if any(c in text for c in "(`\\"):
        readings = [(True, False), (False, False)]
    if len(readings) > 1 or "{" in text:
        readings.append((True, True))
    for subshells, exact in readings:
        if "could-not-tell:nesting" in found:
            break
        ctx = _judge(text, shell, _Ctx(subshells, exact))
        other_shell |= ctx.other_shell
        names_posix |= ctx.names_posix
        found.update(dict.fromkeys(ctx.found))
    for extra, wanted in (("dash", other_shell), ("posix", names_posix)):
        if wanted and not found:
            ctx = _judge(text, shell, _Ctx(True, True, extra=extra))
            found.update(dict.fromkeys(ctx.found))
    return list(found)


def _judge(text, shell, ctx):
    """One reading of the whole `text`, into `ctx`."""
    try:
        if shell == "powershell":
            _ps_text(text, 0, ctx)
        else:
            _bash_text(text, 0, ctx)
    except Exception as exc:  # noqa: BLE001  pylint: disable=broad-except
        ctx.add(f"could-not-tell:internal-error:{type(exc).__name__}")
    return ctx


def resolve_mode(root):
    """`(mode, note)`: `off`, `report` or `block`. A config layer that exists
    and cannot be read forces `block` -- `cloudGuard`'s rule."""
    import crew_common  # pylint: disable=import-outside-toplevel
    import crew_config  # pylint: disable=import-outside-toplevel
    mode = crew_config.resolve_guard(root, RULE)["effective"]
    repo_path = crew_common.repo_config_file(root, "config.json")
    states = (crew_config.layer_state(repo_path),
              crew_config.layer_state(crew_config.GLOBAL_CONFIG_PATH))
    if "corrupt" in states:
        return "block", "a config layer could not be read; failing closed"
    return mode, ""


def _layer_text_armed(text):
    """Whether one config file's text may arm the guard. Off is PROVED only
    when it is valid JSON, an object, whose `guards` is absent or an object,
    and every one of `profile`, `overrides.envGuard` and `envGuard` is absent
    or exactly the string "off". Anything else -- a profile that arms the
    guard (`standard`, `strict`), a value this cannot read, a null where a
    value belongs, a body that does not parse -- is armed. Conservative on
    purpose: a strict repo has no `envGuard` key at all, and must not read
    as unarmed because that key is missing."""
    if len(text) > 262144 or "\x00" in text:
        return True
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        return True
    if not isinstance(parsed, dict):
        return True
    if "guards" not in parsed:
        return False
    block = parsed["guards"]
    if not isinstance(block, dict):
        return True
    for key in ("profile", "envGuard"):
        if key in block and block[key] != "off":
            return True
    if "overrides" in block:
        overrides = block["overrides"]
        if not isinstance(overrides, dict):
            return True
        if "envGuard" in overrides and overrides["envGuard"] != "off":
            return True
    return False


def _crude_armed(root):
    """Whether a config file arms the guard, read without crew's readers --
    for when those readers themselves failed. A layer is armed unless its
    `profile`, `guards.overrides.envGuard` and legacy `envGuard` are each
    absent or exactly "off" (`_layer_text_armed`), so a value this cannot
    parse fails closed and a strict repo (no `envGuard` key) is never judged
    unarmed. The twin of env-guard.sh's `_env_guard_armed`: the repo file is
    the resolved one (a lane with no config of its own reads the main
    checkout's), and a resolver that fails or cannot tell which file is in
    force counts as armed -- an absent own file is no proof of off."""
    try:
        import crew_common  # pylint: disable=import-outside-toplevel
        crew_dir, source, _ = crew_common.repo_config_dir(root)
    except Exception:  # noqa: BLE001  pylint: disable=broad-except
        return True
    if source == crew_common.SOURCE_UNKNOWN:
        return True
    home = os.path.expanduser("~")
    for path in (os.path.join(crew_dir, "config.json"),
                 os.path.join(home, ".claude", "crew", "config.json")):
        if not os.path.lexists(path):
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, ValueError):
            return True
        if _layer_text_armed(text):
            return True
    return False


def _log(root, row):
    """One row to `.crew/guard.log`. Never raises, never creates `.crew/`.
    Rows carry the rule, mode, decision and label -- never the command."""
    try:
        path = os.path.join(root, GUARD_LOG)
        if not os.path.isdir(os.path.dirname(path)):
            return
        flat = ["-" if not f else str(f).replace("\t", " ").replace(
            "\r", " ").replace("\n", " ") for f in row]
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write("\t".join(flat) + "\n")
    except OSError:
        pass


def _emit_deny(reason):
    sys.stdout.write(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}) + "\n")


def _read_input():
    """`(data, command, problem)`. `data` None means not ours to judge."""
    try:
        raw = sys.stdin.buffer.read()
        if raw[:3] == b"\xef\xbb\xbf":
            raw = raw[3:]
        if not raw.strip():
            return {}, None, "malformed-input"
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return {}, None, "malformed-input"
    if not isinstance(data, dict):
        return {}, None, "malformed-input"
    tool = data.get("tool_name")
    if not isinstance(tool, str) or not tool:
        return {}, None, "malformed-input"
    if tool not in ("Bash", "PowerShell"):
        return None, None, ""
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) \
        else None
    if not isinstance(command, str):
        return data, None, "malformed-input"
    if not command.strip():
        return None, None, ""
    return data, command, ""


def stands_down(tool_name, environ=None):
    """True when the OTHER flavour judges this call. By the TOOL, never the
    OS: `bash` judges every Bash call and a PowerShell call unless the .ps1
    twin will run (Windows, twin present); `powershell` judges PowerShell
    calls only. `cloud_guard.stands_down`'s rule."""
    environ = os.environ if environ is None else environ
    flavour = environ.get(FLAVOUR_VAR, "")
    if flavour == "powershell":
        return tool_name == "Bash"
    if flavour == "bash":
        return tool_name == "PowerShell" \
            and environ.get("OS") == "Windows_NT" \
            and os.path.isfile(_PS1_TWIN)
    return False


def _reason(labels):
    head = labels[0]
    kind = head.split(":", 1)[0]
    if kind == "could-not-tell":
        why = ("it could not read this command well enough to tell whether it "
               "prints the environment")
    elif kind == "secret-read":
        why = "this command would print a credential-named variable"
    else:
        why = "this command would print the process environment"
    return (f"crew env guard: refused ({', '.join(labels)}): {why} into the "
            "agent's context, where credentials end up in the transcript. "
            "Read the one non-secret variable you need by name, or use the "
            "credential without printing it. guards.envGuard decides this "
            "(plugin/crew/README.md, \"Environment guard\").")


def main():
    data, command, problem = _read_input()
    if data is None:
        return 0
    if not problem and stands_down(data.get("tool_name")):
        return 0
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or "."
    root = root if isinstance(root, str) else "."
    try:
        mode, note = resolve_mode(root)
    except Exception as exc:  # noqa: BLE001  pylint: disable=broad-except
        if not _crude_armed(root):
            sys.stderr.write(f"env-guard: could not read guards.envGuard "
                             f"({type(exc).__name__}); no config arms it, "
                             "so this command is not judged.\n")
            return 0
        mode, note = "block", "the config could not be read; failing closed"
    if mode == "off":
        return 0
    now = str(int(time.time()))
    if problem:
        labels = [f"could-not-tell:{problem}"]
    else:
        shell = "powershell" if data.get("tool_name") == "PowerShell" \
            else "bash"
        labels = findings(command, shell)
    if not labels:
        return 0
    decision = "deny" if mode == "block" else "report:deny"
    for label in labels:
        _log(root, (now, RULE, mode, decision, label, "-"))
    if mode == "block":
        reason = _reason(labels)
        if note:
            reason += f" ({note})"
        _emit_deny(reason)
    return 0


if __name__ == "__main__":
    # only as a script: an in-process caller (a test) must not get an exit timer
    import crew_selflimit  # pylint: disable=import-outside-toplevel
    crew_selflimit.arm(13, "env_guard")
    sys.exit(main())
