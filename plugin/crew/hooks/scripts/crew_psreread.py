"""CLDDEV-367: a copy of PowerShell text with its comments blanked, for the
one further judgement `cloud_guard.evaluate` makes of a command it would let
through.

`cloud_guard._lex_ps` does not always end a string or a comment where
PowerShell ends it. `plain` walks the text once, the way PowerShell reads it,
and returns a copy of the same length in which comments are blank and every
quote or `#` that PowerShell takes as an ordinary character can no longer be
taken for anything else. It asks `tick` at every step, which may raise to end
the walk. No copy is made of a text `wanted` turns down.
"""
import re

# The longest text copied. Typed commands are far shorter (the longest ordinary
# command in the guard suites is under 1500 characters).
LIMIT = 4_096
# The most `(` in a text that is copied: reading many of them, one inside
# another, costs far more than their length.
GROUPS = 64
# The longest unfinished word that is looked back over.
_WORD_CHARS = 200
# The only blanks `_lex_ps` takes as ending a word; PowerShell takes more.
_BLANK = " \t\n"
# What ends a word, so that a `#` after it starts a comment.
_ENDS = ";|&{}(),"
# After one of these a statement starts, so a word there names a command or a value.
_OPENS = "\n;={(|&"
_BRACED = re.compile(r"\$\{(?:`.|[^`}])*\}", re.DOTALL)
# `${name}`, parentheses in the name included: `${env:ProgramFiles(x86)}`.
_PLAIN_NAME = re.compile(r"\$\{(?:[\w:. \-]|\([\w:. \-]*\))+\}")
# `$x =` before a here-string that is glued to the `=`.
_ASSIGNED = re.compile(
    r"(?:^|[\n;{(|])[ \t]*(?:\[[\w.]+\][ \t]*)?\$[\w:.]+[ \t]*\+?=\Z")
# Enough for `_ASSIGNED` to see one assignment, and a bound on what it reads.
_ASSIGNED_CHARS = 200
_MEMBER = re.compile(r"\$[\w:]+(?:\.\w+|\[[^\]\n]{0,80}\])+")
_VALUE = re.compile(r"\$[\w:]+|\d+")
_LABEL = re.compile(r":[^\W\d]\w{0,200}['\"]")


class _Walk:
    """One reading of `text`; `out` is the copy being made."""

    def __init__(self, text, tick):
        self.text, self.out = text, list(text)
        self.tick = tick
        self.at = 0
        # "code", '"' for a string, or "here" for a `@"` here-string.
        self.stack = [["code", []]]
        self.word = None  # where the unfinished word starts
        self.quoted = False  # the word is so far one quoted string
        self.heres = 0  # the `@"` here-strings that are open
        self.unbraced = False  # a `${` found no end: no later one does
        self.open = False  # something never ends: PowerShell runs none of it

    def fill(self, start, stop, char="x"):
        self.out[start:stop] = char * (min(stop, len(self.text)) - start)

    def part(self, at):
        """The character at `at` goes on the word, or starts one."""
        if self.word is None:
            self.word, self.quoted = at, False
        else:
            self.quoted = False

    def end(self):
        self.word, self.quoted = None, False

    def run(self):
        while self.at < len(self.text):
            self.tick()
            kind = self.stack[-1][0]
            if kind == "code":
                self.code()
            else:
                self.string(kind)
        return "".join(self.out)

    def braced(self):
        """`${...}` at `at`: a name that is not plain, or one a `#` follows,
        is made into a plain variable."""
        found = None if self.unbraced else _BRACED.match(self.text, self.at)
        if found is None:
            self.unbraced = self.open = True
            return False
        stop = found.end()
        if not _PLAIN_NAME.fullmatch(found.group(0)) or self.text.startswith(("#", "<#"), stop):
            self.fill(self.at + 1, stop)
        self.at = stop
        return True

    def string(self, kind):
        text, at = self.text, self.at
        here = kind == "here"
        if here and text.startswith('\n"@', at):
            self.stack.pop()
            self.heres -= 1
            self.at = at + 3
        elif kind == "nested" and text.startswith('\n"@', at):
            self.fill(at + 2, at + 3)
            self.stack.pop()
            self.at = at + 3
        elif text[at] == "`" and at + 1 < len(text):
            self.at = at + 2
        elif text.startswith("$$(", at):
            self.fill(at, at + 2)
            self.at = at + 2
        elif text.startswith("$(", at):
            self.stack.append(["code", []])
            self.end()
            self.at = at + 2
        elif text.startswith("${", at) and self.braced():
            pass
        elif text[at] == '"' and kind == "nested":
            self.fill(at, at + 1)
            self.at = at + 1
        elif text[at] == '"' and kind == '"':
            if text[at + 1:at + 2] == '"':
                self.at = at + 2
            else:
                self.stack.pop()
                self.at = at + 1
        else:
            self.at = at + 1

    def comment_here(self):
        """Is the `#` at `at` the start of a comment?"""
        if self.word is None or self.quoted:
            return True
        if self.at - self.word > _WORD_CHARS:
            return False
        word = self.text[self.word:self.at]
        if _MEMBER.fullmatch(word):
            return True
        if not _VALUE.fullmatch(word):
            return False
        before = self.text[max(0, self.word - _ASSIGNED_CHARS):self.word].rstrip(" \t")
        return not before or before[-1] in _OPENS

    def starts_statement(self, at):
        """No command stands before `at`, so nothing there is its argument."""
        before = self.text[max(0, at - _ASSIGNED_CHARS):at].rstrip(" \t")
        return not before or before[-1] in _OPENS

    def open_group(self, at):
        """The `(` at `at`. A `$(` glued to a word leaves that word going after
        its `)`; `=$(` that starts a statement takes quotes as they stand."""
        word = self.word
        if word is None or not self.text.startswith("$", at - 1) or word >= at - 1:
            self.stack[-1][1].append(None)
            return
        self.stack[-1][1].append(word)
        if self.text[word:at + 1] == "=$(" and self.starts_statement(word):
            depth, stop = 1, at + 1
            while stop < len(self.text) and depth:
                depth += {"(": 1, ")": -1}.get(self.text[stop], 0)
                if self.text[stop] in "'\"`":
                    self.out[stop] = "x"
                stop += 1
            self.open = self.open or bool(depth)
            self.stack[-1][1].pop()
            self.word, self.at = None, stop

    def code(self):
        text, at = self.text, self.at
        c = text[at]
        frame = self.stack[-1]
        if c.isspace():
            if c not in _BLANK:
                self.out[at] = " "
            self.end()
            self.at = at + 1
        elif c == "`":
            self.backtick()
        elif c == "#":
            if self.comment_here():
                stop = text.find("\n", at)
                stop = len(text) if stop == -1 else stop
                self.fill(at, stop, " ")
                self.at = stop
            else:
                self.part(at)
                self.at = at + 1
        elif text.startswith("<#", at):
            if self.word is None or self.quoted or self.comment_here():
                stop = text.find("#>", at + 2)
                self.open = self.open or stop == -1
                stop = len(text) if stop == -1 else stop + 2
                self.fill(at, stop, " ")
                self.end()
                self.at = stop
            else:
                self.fill(at, at + 1)
                self.at = at + 1
        elif text.startswith("$$", at):
            if text.startswith("(", at + 2):
                self.fill(at, at + 2)
            self.part(at)
            self.at = at + 2
        elif text.startswith("${", at) and self.braced():
            self.part(at)
        elif c == "@" and text[at + 1:at + 2] in ("'", '"'):
            self.here_string()
        elif c == ":" and self.word is None:
            self.label()
        elif c == "'":
            start = self.word is None
            stop = at + 1
            while stop < len(text):
                if text[stop] == "'":
                    if text[stop + 1:stop + 2] != "'":
                        break
                    stop += 1
                stop += 1
            self.open = self.open or stop >= len(text)
            self.part(at)
            self.quoted = start
            self.at = stop + 1
        elif c == '"':
            start = self.word is None
            self.part(at)
            self.quoted = start
            self.stack.append(['"', 0])
            word, quoted = self.word, self.quoted
            self.at = at + 1
            self.until_closed(word, quoted)
        elif c in _ENDS:
            if c == "(":
                self.open_group(at)
                if self.at != at:
                    return  # `=$( )` was read whole
            elif c == ")":
                if frame[1]:
                    outer = frame[1].pop()
                    self.end()
                    if outer is not None:
                        self.word = outer
                    self.at = at + 1
                    return
                if len(self.stack) > 1:
                    self.stack.pop()
                    self.part(at)
            self.end()
            self.at = at + 1
        else:
            self.part(at)
            self.at = at + 1

    def until_closed(self, word, quoted):
        """Read the string just opened, its subexpressions included, and give
        back the word it belongs to."""
        depth = len(self.stack) - 1
        while self.at < len(self.text) and len(self.stack) > depth:
            self.tick()
            kind = self.stack[-1][0]
            if kind == "code":
                self.code()
            else:
                self.string(kind)
        self.word, self.quoted = word, quoted

    def backtick(self):
        text, at = self.text, self.at
        following = text[at + 1:at + 2]
        if (self.word is not None and text[self.word] == "-"
                and at - self.word <= _WORD_CHARS and ":" not in text[self.word:at]):
            self.fill(at, at + 1)  # a parameter's name: it escapes nothing
            self.at = at + 1
            return
        if following == "\n":
            self.end()
            self.at = at + 2
            return
        self.part(at)
        self.at = at + 2

    def label(self):
        """A label, `:name`, takes a quote glued to it as it stands. Any other
        word that starts with a colon is an ordinary word."""
        text, at = self.text, self.at
        self.part(at)
        found = _LABEL.match(text, at)
        if found is None:
            self.at = at + 1
            return
        at = found.end() - 1
        while at < len(text) and not text[at].isspace() and text[at] not in ";|&{}()":
            if text[at] in "'\"`":
                self.out[at] = "x"
            at += 1
        self.at = at

    def here_string(self):
        text, at = self.text, self.at
        quote = text[at + 1]
        eol = text.find("\n", at + 2)
        opens = eol != -1 and not text[at + 2:eol].strip()
        if self.word is not None and not _ASSIGNED.search(text[max(0, at - _ASSIGNED_CHARS):at]):
            self.fill(at, at + 1)  # inside a word: no here-string there
            self.part(at)
            self.at = at + 1
        elif not opens:
            self.part(at)
            self.at = at + 1
        elif quote == "'":
            stop = text.find("\n'@", eol)
            self.open = self.open or stop == -1
            self.end()
            self.at = len(text) if stop == -1 else stop + 3
        elif self.heres:
            # The reader ends the outer one at the first `"@`: make this one an
            # ordinary string.
            self.fill(at, at + 1)
            self.stack.append(["nested", 0])
            self.end()
            self.at = eol
        else:
            self.heres += 1
            self.stack.append(["here", 0])
            self.end()
            self.at = eol


def wanted(text):
    """May `text` be copied? Not where it is long, where it opens many groups,
    nor where it holds the stop-parsing token."""
    return len(text) <= LIMIT and text.count("(") <= GROUPS and "--%" not in text


def plain(text, tick=lambda: None):
    """The copy of `text` to judge beside it, or None where there is none to make."""
    if not wanted(text):
        return None
    walk = _Walk(text, tick)
    out = walk.run()
    # A string, comment or group that never ends is a parse error: nothing runs.
    left_open = walk.open or len(walk.stack) > 1 or walk.stack[0][1]
    return None if left_open or out == text else out
