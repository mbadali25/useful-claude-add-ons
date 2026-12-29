#!/usr/bin/env python3
"""What an awk program given on a command line is told to run (CLDDEV-393).

`awk_executes(words, stdin)` answers `(commands, opaque)`: the shell texts of
its `system(...)` calls and of its pipes to and from a command, and why
something it runs cannot be read, or None. A part of a command made while awk
runs is written as `$awk_value`, so the caller judges it as that command typed
with a variable in that place.

Every pass is over the tokens once; reading the expressions shares one token
budget, so the work stays in proportion to the program. A budget may also carry
a `deadline`: every loop here asks it, and a reading that runs past it is
refused.
"""
import re
import time

from crew_guards import _awk_literal_end, _awk_program, _verb_on_line

UNKNOWN = "${awk_value}"
# The most distinct commands judged one by one.
_MAX_COMMANDS = 96
_MAX_DEPTH = 4
_TOKEN_RE = re.compile(
    r"(?P<name>[A-Za-z_][A-Za-z_0-9]*)|(?P<num>[0-9][0-9.]*(?:[eE][+-]?[0-9]+)?)"
    r"|(?P<p>\|\||\|&|&&|\+\+|--|==|!=|<=|>=|!~|>>|\+=|-=|\*=|/=|%=|\^=|[^ \t\r])")
_CONTINUES = frozenset((",", "|", "|&", "&&", "||", "{", "(", "?", ":", "\n"))
_REGEX_AFTER = frozenset("(,{};!~&|=<>?:[\n")
_HEADS = frozenset(("if", "while", "for", "switch"))
_LEFT_STOP = frozenset((";", "\n", "{", "}", "&&", "||", ",", "=", "?", ":", "do", "else", "return", "["))
_END_STOP = frozenset((";", "\n", "{", "}"))
_OPEN = frozenset(("(", "["))
_CLOSE = frozenset((")", "]"))
# Used only on a program crew cannot split into tokens.
_RISK_RE = re.compile(r"\bsystem\s*\(|\|&?\s*getline\b|@[A-Za-z_]")
_RISK_PIPE_RE = re.compile(r"(?<!\|)\|(?!\|)\s*[\"A-Za-z_]")
# A longer command is past what the guard judges, so it is not looked into here.
_MAX_COMMAND = 16_384
# The characters one line's expressions may spell out between them.
MAX_SPELLED = 400_000
# The programs whose standard input is what they run, or the statements they send.
_SHELL = r"(?:[^\s;&|()`]*/)?(?:sh|bash|dash|zsh|ksh|pwsh|powershell)"
# The three patterns below are matched at the start of a command (`_heads`),
# and no part of one can trade characters with its neighbour.
_BARE_SHELL_RE = re.compile(r"[ \t]*(?:(?:env|sudo|nohup|exec|command)[ \t]+)*" + _SHELL
                            + r"(?:[ \t]+-[A-Za-bd-z]*)*[ \t]*(?=\Z|[;&|<>\n])")
_SQL_HEAD_RE = re.compile(r"[ \t]*(?:[^\s;&|]*/)?(?:psql|mysql|mariadb|sqlcmd|sqlite3)(?=\s|\Z)")
_HERE_END = "__awk_prints__"
# `[:alpha:]`, `[.-.]` and `[=a=]` inside a bracket expression.
_CLASS_RE = re.compile(r"\[([:.=])[^\n\[\]]{0,32}?\1\]")
# A whole program that is one shell variable or substitution.
_LONE_RE = re.compile(r"\s*(?:\$\{?[A-Za-z_][A-Za-z_0-9]*\}?|\$\(.*\)|`[^`]*`)\s*\Z", re.DOTALL)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\n": ""}
_ESCAPE_RE = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|[0-7]{1,3}|.)", re.DOTALL)
_FORMAT_RE = re.compile(r"%(?:%|[-+ #0-9.*]*[A-Za-z])")
_ASSIGN_RE = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)=(.*)\Z", re.DOTALL)
# What may stand before a command's first word, and that word.
_BLANKS_RE = re.compile(r"[ \t({]*")
_WORD_RE = re.compile(r"[^\s;&|<>()`]*")
# A program that runs one of its arguments, when that argument is what is made.
_RUNNERS_RE = re.compile(r"(?:[^\s;&|]*/)?"
                         r"(?:sh|bash|dash|zsh|ksh|eval|xargs|sudo|env|timeout|nohup|nice|source|\.)"
                         r"(?:[ \t]+(?:-[^ \t]*|[A-Za-z_][A-Za-z_0-9]*=[^ \t]*|[0-9][^ \t]*))*"
                         r"[ \t]+[\"']?[^ \t\"';&|]*\$\{awk_value\}")
# Where a command may end, and what stops a separator being one.
_SPLIT_RE = re.compile(r"\$\(|[;&|\n`]")
_QUOTED_RE = re.compile(r"\\.|[;&|\n'\"#]", re.DOTALL)
# A line naming one of these may run its quoted text, and these spellings
# change what a quote means, so quotes hide nothing on such a line.
_UNQUOTABLE_RE = re.compile(r"(?<![\w.-])(?:sh|bash|dash|zsh|ksh|eval|ssh|su|trap|watch|pwsh|powershell)(?![\w.-])"
                            r"|\$\(|`|<<|\$'")


def _quoted_heads(text, budget):
    """Where the commands of `text` start, a separator inside quotes or a
    comment starting none; None when a quote is left open."""
    heads, quote, pos = [0], "", 0
    while True:
        _tick(budget)
        found = _QUOTED_RE.search(text, pos)
        if found is None:
            return None if quote else heads
        token, pos = found.group(0), found.end()
        if quote == "'":
            quote = "" if token[-1] == "'" else quote
        elif quote:
            quote = "" if token == quote else quote
        elif token in ("'", '"'):
            quote = token
        elif token == "#":
            if found.start() == 0 or text[found.start() - 1] in " \t;&|\n":
                end = text.find("\n", pos)
                pos = len(text) if end == -1 else end
        elif token[0] != "\\":
            heads.append(pos)


def _heads(text, budget):
    heads = None if _UNQUOTABLE_RE.search(text) else _quoted_heads(text, budget)
    if heads is None:
        heads = [0]
        for found in _SPLIT_RE.finditer(text):
            _tick(budget)
            heads.append(found.end())
    return heads


def _made_head(text, heads, budget):
    """True when the program a command of `text` runs is made while awk runs."""
    if UNKNOWN not in text:
        return False
    if _RUNNERS_RE.match(text, _BLANKS_RE.match(text).end()):
        return True
    for head in heads:
        _tick(budget)
        if UNKNOWN in _WORD_RE.match(text, _BLANKS_RE.match(text, head).end()).group(0):
            return True
    return False


def _bare_shell(text, heads, budget):
    for head in heads:
        _tick(budget)
        if _BARE_SHELL_RE.match(text, head):
            return True
    return False


class _Stop(Exception):
    """The program asks for more reading than crew does."""


class _Late(_Stop):
    """The time the line has for reading awk is up."""


_clock = time.monotonic
LATE = "more program than crew reads in the time crew allows"


def awk_late(deadline):
    return deadline is not None and _clock() >= deadline


def _tick(budget):
    if awk_late(budget.get("deadline")):
        raise _Late()


def _unescape(found):
    code = found.group(1)
    if code[0] == "x" and len(code) > 1:
        return chr(int(code[1:], 16))
    if code[0] in "01234567":
        return chr(int(code, 8))
    return _ESCAPES.get(code, code)


def _literal_end(program, pos, budget):
    """The index after the regex constant opening at `pos`, or None. A `/`
    inside a bracket expression is part of it: an awk that ended the constant
    there would reject the program for its open bracket and run nothing."""
    bracket, pos, size = False, pos + 1, len(program)
    while pos < size:
        _tick(budget)
        char = program[pos]
        if char == "\n":
            return None
        if char == "\\":
            if program[pos + 1:pos + 2] in ("", "\n"):
                return None
            pos += 2
            continue
        if bracket:
            named = _CLASS_RE.match(program, pos)
            if named:
                pos = named.end()
                continue
            bracket = char != "]"
        elif char == "/":
            return pos + 1
        elif char == "[":
            bracket = True
            pos += program[pos + 1:pos + 2] == "^"
            pos += program[pos + 1:pos + 2] == "]"  # `[]a]`: a literal `]`
        pos += 1
    return None


def _tokens(program, budget):
    """`program` as `(kind, text)` pairs, or None when it is not read."""
    out, pos, size = [], 0, len(program)
    # For each open `(`, whether it heads an `if`, `while`, `for` or `switch`.
    parens, after_head = [], False
    while pos < size:
        _tick(budget)
        char = program[pos]
        if char in " \t\r":
            pos += 1
        elif char == "\\":
            step = 2 if program[pos + 1:pos + 2] == "\n" else \
                3 if program[pos + 1:pos + 3] == "\r\n" else 0
            if not step:
                return None
            pos += step
        elif char == "#":
            end = program.find("\n", pos)
            pos = size if end == -1 else end
        elif char == '"' or char == "/" and _regex_here(out, after_head):
            end = _awk_literal_end(program, pos) if char == '"' else _literal_end(program, pos, budget)
            if end is None:
                return None
            body = program[pos + 1:end - 1]
            out.append(("str", _ESCAPE_RE.sub(_unescape, body)) if char == '"' else ("re", ""))
            pos, after_head = end, False
        else:
            found = _TOKEN_RE.match(program, pos)
            if found is None:  # a newline
                if out and out[-1][1] not in _CONTINUES:
                    out.append(("p", "\n"))
                    after_head = False
                pos += 1
                continue
            after_head = False
            if found.group(0) == "(":
                parens.append(bool(out) and out[-1][0] == "name" and out[-1][1] in _HEADS)
            elif found.group(0) == ")" and parens:
                after_head = parens.pop()
            out.append((found.lastgroup, found.group(0)))
            pos = found.end()
    return out


def _regex_here(out, after_head):
    if not out or after_head:
        return True
    kind, text = out[-1]
    if kind == "p":
        return text[-1] in _REGEX_AFTER
    return kind == "name" and text in ("print", "printf", "return", "else", "do")


def _word(token):
    """The text of a punctuation or name token; "" for a string or number, so
    a string holding `;` ends nothing."""
    return token[1] if token[0] in ("p", "name") else ""


class _Program:
    def __init__(self, tokens, operands, budget):
        self.toks = tokens
        self.left = 4 * len(tokens) + 400
        self.budget = budget  # `spelled`: what is left for the whole line
        self.commands = {}
        self.opaque = None
        self.values = operands  # name -> texts given on the command line
        self.assigns, self.appends, self.inputs = {}, {}, set()
        self.match = {}
        self.memo = {}
        self.seen = set()
        self.ran = set()  # (variable, fed) whose values are already judged

    def refuse(self, why):
        self.opaque = self.opaque or why

    def tick(self):
        _tick(self.budget)

    def spend(self, count):
        self.tick()
        self.left -= count
        if self.left < 0:
            raise _Stop()

    def spell(self, text):
        self.tick()
        self.budget["spelled"] -= len(text)
        if self.budget["spelled"] < 0:
            raise _Stop()
        return text

    def index(self):
        """Matching parentheses, and where each variable gets a value."""
        stack = []
        toks = self.toks
        params = False
        for at, token in enumerate(toks):
            self.tick()
            text = _word(token)
            if text in _OPEN:
                stack.append(at)
            elif text in _CLOSE and stack:
                opened = stack.pop()
                self.match[opened], self.match[at] = at, opened
                if params:
                    params = False
            elif text in ("function", "func"):
                params = True
            if token[0] != "name":
                continue
            following = _word(toks[at + 1]) if at + 1 < len(toks) else ""
            before = _word(toks[at - 1]) if at else ""
            if params or before == "getline":
                self.inputs.add(text)
            if following == "=":
                if at + 2 < len(toks) and toks[at + 2] == ("name", text):
                    self.appends.setdefault(text, []).append(at + 3)
                else:
                    self.assigns.setdefault(text, []).append(at + 2)
            elif following == "+=":
                self.inputs.add(text)

    def end_of(self, at, stops):
        """The index ending the expression that starts at `at`."""
        size = len(self.toks)
        while at < size:
            self.spend(1)  # each step, so no way out is free
            text = _word(self.toks[at])
            if text in _OPEN:
                at = self.match[at] + 1 if at in self.match else size
                continue
            if text in _CLOSE or text in stops:
                break
            at += 1
        return at

    def text_of(self, start, end, depth):
        """The command text of tokens `start:end`, read as a concatenation."""
        toks, out, at = self.toks, [], start
        self.spend(1)
        while at < end:
            kind, text = toks[at]
            following = _word(toks[at + 1]) if at + 1 < end else ""
            self.spend(1)
            if kind in ("str", "num"):
                out.append(self.spell(text))
            elif text == "(" and at in self.match and depth < _MAX_DEPTH:
                out.append(self.text_of(at + 1, self.match[at], depth + 1))
                at = self.match[at]
            elif text == "$":
                out.append(UNKNOWN)
                at += 1
                if following == "(" and at in self.match:
                    at = self.match[at]
            elif kind == "name" and following == "(" and at + 1 in self.match:
                close = self.match[at + 1]
                if text == "sprintf" and at + 2 < close and toks[at + 2][0] == "str":
                    out.append(self.spell(_FORMAT_RE.sub(lambda f: "%" if f.group(0) == "%%" else UNKNOWN,
                                                         self.spell(toks[at + 2][1]))))
                else:
                    out.append(UNKNOWN)
                at = close
            elif kind == "name" and following != "[":
                found = self.resolve(text, depth)
                out.append(self.spell(found[0] if len(found) == 1 else UNKNOWN))
            else:
                out.append(UNKNOWN)
                break
            at += 1
        return "".join(out)

    def resolve(self, name, depth=0):
        """The texts variable `name` may hold, `UNKNOWN` among them when it
        may hold one crew cannot read."""
        if name in self.memo:
            return self.memo[name]
        self.memo[name] = [UNKNOWN]  # while it is being read
        found = dict.fromkeys(self.values.get(name, ()))
        if depth < _MAX_DEPTH:
            for start in self.assigns.get(name, ()):
                found[self.text_of(start, self.end_of(start, _END_STOP | {","}), depth + 1)] = None
            tails = "".join(self.text_of(start, self.end_of(start, _END_STOP | {","}), depth + 1)
                            for start in self.appends.get(name, ()))
            if tails:
                found = dict.fromkeys([self.spell(base + tails) for base in found or [""]])
        if name in self.inputs or not found:
            found[UNKNOWN] = None
        self.memo[name] = list(found)
        return self.memo[name]

    def run(self, start, end, fed=False):
        """Tokens `start:end` are handed to the shell; `fed` when awk writes to it."""
        if end == start + 1 and self.toks[start][0] == "name":
            name = self.toks[start][1]
            if (name, fed) in self.ran:
                return
            self.ran.add((name, fed))
            texts = self.resolve(name)
        else:
            texts = [self.text_of(start, end, 0)]
        for text in texts:
            self.tick()
            if len(self.commands) > _MAX_COMMANDS:
                break
            if (text, fed) in self.seen:
                continue
            self.seen.add((text, fed))
            if len(text) > _MAX_COMMAND:
                self.commands[text] = None
                continue
            heads = _heads(text, self.budget)
            if _made_head(text, heads, self.budget):
                self.refuse("it runs a command made while it reads its input")
            elif _bare_shell(text, heads, self.budget):
                self.refuse("it hands a shell text to run")
            elif fed and _SQL_HEAD_RE.match(text):
                printed = " ".join(value for kind, value in self.toks if kind == "str")
                self.commands[self.spell(f"{text.strip()} <<'{_HERE_END}'\n{printed}\n{_HERE_END}")] = None
            elif text.strip():
                self.commands[text.lstrip()] = None
        if len(self.commands) > _MAX_COMMANDS:
            self.commands = {}
            self.refuse("more commands than crew judges one by one")
            raise _Stop()

    def walk(self):
        toks, size = self.toks, len(self.toks)
        starts, at = [0], 0
        for here, token in enumerate(toks):
            self.tick()
            text = _word(token)
            following = _word(toks[here + 1]) if here + 1 < size else ""
            if text == "system" and following == "(" and here + 1 in self.match:
                self.run(here + 2, self.match[here + 1])
            elif text == "@" and token[0] == "p":
                self.refuse("it loads code or calls a function named while it runs")
            elif text in ("|", "|&"):
                if following == "getline":
                    self.run(starts[-1], here)
                elif here >= at:
                    at = self.end_of(here + 1, _END_STOP)
                    self.run(here + 1, at, fed=True)
            if text == "(":
                starts.append(here + 1)
            elif text == ")" and len(starts) > 1:
                starts.pop()
                opened = self.match.get(here, 0)
                if opened and _word(toks[opened - 1]) in _HEADS:
                    starts[-1] = here + 1
            elif text in _LEFT_STOP:
                starts[-1] = here + 1


def _operands(words, budget):
    """`name -> [value]` for `-v name=value` and `name=value` operands."""
    values = {}
    for index, word in enumerate(words):
        _tick(budget)
        if word.startswith("--assign="):
            word = word[len("--assign="):]
        elif word.startswith("-v") and len(word) > 2:
            word = word[2:]
        elif index and words[index - 1] in ("-v", "--assign"):
            pass
        elif word.startswith("-"):
            continue
        found = _ASSIGN_RE.match(word)
        if found:
            values.setdefault(found.group(1), []).append(found.group(2))
    return values


def may_run(words):
    """False when nothing in awk's `words` can start a command, so the usual
    field printing, sums and filters are not read at all."""
    for word in words:
        if "system" in word or "@" in word or "|" in word.replace("||", "") or _LONE_RE.match(word):
            return True
    return "-" in words or any(word in ("-f-", "--file=-", "-f/dev/stdin") for word in words)


def awk_executes(words, stdin=None, budget=None):
    """`(commands, opaque)` for awk's argument `words` (quotes removed).
    `budget` is shared by every awk of one line."""
    budget = {"spelled": MAX_SPELLED} if budget is None else budget
    try:
        return _executes(words, stdin, budget)
    except _Late:
        return [], LATE


def _executes(words, stdin, budget):
    _tick(budget)
    codes, hidden = _awk_program(words)
    programs = [code for _index, code in codes]
    if hidden and stdin:
        # The program is standard input.
        if any(w in ("-f-", "--file=-", "-f/dev/stdin") for w in words) or \
                any(a in ("-f", "--file") and b in ("-", "/dev/stdin") for a, b in zip(words, words[1:])):
            programs.append(stdin)
    if not programs:
        return [], None
    program = "\n".join(programs)
    if _LONE_RE.match(program):
        named = _verb_on_line(" ".join(words))
        return [], None if named is None else "the whole program is made while the line runs"
    tokens = _tokens(program, budget)
    if tokens is None:
        risky = _RISK_RE.search(program) or "print" in program and _RISK_PIPE_RE.search(program)
        return [], "a program crew cannot read that may start a command" if risky else None
    reading = _Program(tokens, _operands(words, budget), budget)
    try:
        reading.index()
        reading.walk()
    except _Late:
        raise
    except _Stop:
        reading.refuse("more program than crew reads")
    return list(reading.commands), reading.opaque
