"""Finds the `<<` in bash text that is an arithmetic shift, not a here-document (CLDDEV-299).

Bash reads `((x=1<<2))`, `for ((i=1<<2;...`, `$[1<<2]`, `a[1<<2]=5` and `a=([1<<2]=5)` as arithmetic
and runs the lines that follow. The guards' readers took each `<<` there for a here-document, so
the lines up to a matching end line, or to the end of the command, were read as data.

`shifts_as_words(text)` is `text` with each such `<<` replaced by underscores of the same length. A
guard judges that copy AS WELL AS the text as written and refuses on either, so this can only add a
refusal. It therefore errs toward calling a `<<` a shift (`((cat <<E) )`, which bash runs as a
subshell, and `echo a[1<<E]`, a real here-document, both count), and where a here-document is real
its body is skipped, so data stays data.

A `[` after a name opens a subscript, and one that never closes would hide comments and quotes from
there on (`echo a[`), so text with a `[` is also read with no subscripts and both sets count.

At most two passes over the text; nothing is run, and nothing from crew is imported.
"""
import re

# Each alternative of the delimiter starts with a different character, so no input is retried.
_DELIMITER_RE = re.compile(r"""<<(-?)[ \t]*((?:\\[\s\S]|'[^']*'|"[^"]*"|[^\s;&|<>()'"\\])+)""")
_ANSI_C_RE = re.compile(r"\$'(?:[^'\\]|\\[\s\S])*'?")
_CONTINUATIONS_RE = re.compile(r"(?:\\\r?\n)*")
_PLAIN_RE = re.compile(r"[\w./:,@%+~^*?!=-]+")
_SHIFT_RE = re.compile(r"<<+")
_WORD_START = " \t\n;&|()<>"
# Here-documents nested in each other's substitutions deeper than this are not followed: every
# `<<` in there counts as a shift.
_MAX_NEST = 16

# What the reader is inside of. `_CODE` kinds hold commands; the others hold text bash expands.
_ROOT, _PAREN, _ARRAY, _TICK, _DOUBLE, _BODY, _BRACE, _ARITH, _BRACKET = range(9)
_CODE = frozenset((_ROOT, _PAREN, _ARRAY, _TICK))
# What opens another level inside, and what closes one; the first `}` closes a `${`.
_COUNTED = {_ARITH: ("(", ")"), _BRACKET: ("[", "]"), _BRACE: ("", "}")}


class _Lines:
    """Where a line with given content next starts, by lookup: a search per
    here-document would be quadratic in a text of openers with no end line.

    One index serves a whole pass, the bodies nested in it included, and it holds no object per line
    that the garbage collector tracks. An index per body did, and each full collection it set off
    also walked everything else the process held. `start` may only grow from one `find` to the next.
    """

    def __init__(self, text):
        self.text, self.lines, self.starts, self.tables = text, None, [], {}

    def _table(self, tabs):
        """`(first, later)`: the first line with each content, and each line's next one alike."""
        if self.lines is None:
            self.lines, at = self.text.split("\n"), 0
            for line in self.lines:
                self.starts.append(at)
                at += len(line) + 1
        if tabs not in self.tables:
            first, later = {}, [-1] * len(self.lines)
            for number in range(len(self.lines) - 1, -1, -1):
                shown = self.lines[number].rstrip("\r")
                shown = shown.lstrip("\t") if tabs else shown
                later[number] = first.get(shown, -1)
                first[shown] = number
            self.tables[tabs] = first, later
        return self.tables[tabs]

    def find(self, delimiter, tabs, start, limit):
        """`(start, end)` of the first line that is `delimiter` at or after `start` and before
        `limit`, or None. What follows the last newline before `limit` is an empty line."""
        first, later = self._table(tabs)
        number = first.get(delimiter, -1)
        while number >= 0 and self.starts[number] < start:
            number = later[number]
        if delimiter in first:
            first[delimiter] = number
        if number >= 0 and self.starts[number] < limit:
            return self.starts[number], self.starts[number] + len(self.lines[number])
        return (limit, limit) if not delimiter and self.text[limit - 1:limit] == "\n" else None


class _Reader:
    def __init__(self, text, base, shifts, nest, subscripts, lines):
        self.text, self.base, self.shifts, self.nest = text, base, shifts, nest
        self.subscripts, self.lines = subscripts, lines
        self.stack = [[_BODY if nest else _ROOT, 0]]
        self.pos, self.prev, self.pending = 0, "", []
        self.tick = 0  # where the open backtick is in `stack`; only one can be open

    def _enter(self, kind, width, depth=1):
        self.stack.append([kind, depth])
        self.pos += width
        self.prev = "("

    def _leave(self, char):
        if len(self.stack) > 1:
            self.stack.pop()
        self.pos += 1
        self.prev = char

    def read(self):
        text, size = self.text, len(self.text)
        while self.pos < size:
            char, kind = text[self.pos], self.stack[-1][0]
            plain = _PLAIN_RE.match(text, self.pos)
            if plain:
                self.pos, self.prev = plain.end(), text[plain.end() - 1]
            elif char == "\\":
                joined = _CONTINUATIONS_RE.match(text, self.pos).end()
                self.prev = self.prev if joined > self.pos else char
                self.pos = max(joined, self.pos + (2 if joined == self.pos else 0))
            elif char == "`":
                self._tick()
            elif char == "$":
                self._dollar(kind)
            elif char == '"' and kind == _DOUBLE:
                self._leave(char)
            elif kind in (_DOUBLE, _BODY):
                self.pos += 1
            elif char == '"':
                self._enter(_DOUBLE, 1)
            elif char == "'":
                self._single(kind)
            elif kind in _COUNTED:
                self._counted(char, kind)
            else:
                self._code(char, kind)

    def _tick(self):
        """A backtick closes the substitution it opened, whatever was left open in between."""
        if self.tick:
            del self.stack[self.tick + 1:]
            self.tick = 0
            self._leave("`")
        else:
            self.tick = len(self.stack)
            self._enter(_TICK, 1)

    def _single(self, kind):
        if kind == _BRACE and self.stack[-2][0] in (_DOUBLE, _BODY):
            self.pos += 1  # `"${x:-it's}"`: only a character there
            return
        end = self.text.find("'", self.pos + 1)
        self.pos = len(self.text) if end < 0 else end + 1
        self.prev = "'"

    def _opens_arithmetic(self, at):
        """The width of `((` at `at`, a continuation between the two included, or 0."""
        if self.text[at:at + 1] != "(":
            return 0
        second = _CONTINUATIONS_RE.match(self.text, at + 1).end()
        return second + 1 - at if self.text[second:second + 1] == "(" else 0

    def _dollar(self, kind):
        at = _CONTINUATIONS_RE.match(self.text, self.pos + 1).end()
        lead, char = at - self.pos, self.text[at:at + 1]
        width = self._opens_arithmetic(at)
        if width:
            self._enter(_ARITH, lead + width, 2)
        elif char == "(":
            self._enter(_PAREN, lead + 1)
        elif char == "{":
            self._enter(_BRACE, lead + 1)
        elif char == "[":
            self._enter(_BRACKET, lead + 1)
        elif char == "'" and lead == 1 and kind not in (_DOUBLE, _BODY):
            self.pos = _ANSI_C_RE.match(self.text, self.pos).end()
            self.prev = "'"
        else:
            self.pos, self.prev = at, "$"

    def _shift(self):
        """Record the `<<` at `pos` as a shift; one `<` alone is a comparison or a redirect."""
        run = _SHIFT_RE.match(self.text, self.pos)
        if run:
            self.shifts.append((self.base + run.start(), self.base + run.end()))
        self.pos = run.end() if run else self.pos + 1
        self.prev = "<"

    def _counted(self, char, kind):
        opener, closer = _COUNTED[kind]
        if char == "<":
            self._shift()
            return
        if char == closer:
            self.stack[-1][1] -= 1
            if not self.stack[-1][1]:
                self._leave(char)
                return
        elif char == opener:
            self.stack[-1][1] += 1
        self.pos += 1
        self.prev = char

    def _code(self, char, kind):
        text = self.text
        at_word_start = not self.prev or self.prev in _WORD_START
        if char == "#" and at_word_start:
            end = text.find("\n", self.pos)
            self.pos = len(text) if end < 0 else end
        elif char == "(":
            width = self._opens_arithmetic(self.pos)
            if width:
                self._enter(_ARITH, width, 2)
            else:
                self._enter(_ARRAY if self.prev == "=" else _PAREN, 1)
        elif char == ")" and kind in (_PAREN, _ARRAY):
            self._leave(char)
        elif char == "[" and self.subscripts and (self.prev.replace("_", "a").isalnum()
                                                  or kind == _ARRAY and at_word_start):
            self._enter(_BRACKET, 1)
        elif char == "\n":
            self.pos += 1
            self.prev = char
            self._bodies()
        elif text.startswith("<<", self.pos):
            self._here_document()
        else:
            self.pos += 1
            self.prev = char

    def _here_document(self):
        self.prev = "<"
        if self.text.startswith("<<<", self.pos):
            self.pos += 3
            return
        opener = _DELIMITER_RE.match(self.text, self.pos)
        if opener is None:
            self.pos += 2
            return
        raw = opener.group(2)
        word = re.sub(r"\\([\s\S])|['\"]", lambda m: (m.group(1) or "").strip("\n"), raw)
        self.pending.append((word, bool(opener.group(1)), any(c in raw for c in "'\"\\")))
        self.pos, self.prev = opener.end(), raw[-1]

    def _bodies(self):
        """Step over the here-document bodies that start here. One with no end line is not
        stepped over, so what follows is still read."""
        pending, self.pending = self.pending, []
        for word, tabs, quoted in pending:
            line = self.lines.find(word, tabs, self.base + self.pos, self.base + len(self.text))
            if line is None:
                return
            start, end = line[0] - self.base, line[1] - self.base
            if not quoted:
                _mark(self.text[self.pos:start], self.base + self.pos, self.shifts,
                      self.nest + 1, self.subscripts, self.lines)
            self.pos = min(end + 1, len(self.text))


def _mark(text, base, shifts, nest, subscripts, lines):
    if "<<" not in text:
        return
    if nest > _MAX_NEST:
        shifts.extend((base + m.start(), base + m.end()) for m in _SHIFT_RE.finditer(text))
        return
    _Reader(text, base, shifts, nest, subscripts, lines).read()


def shifts_as_words(text):
    """`text` with every arithmetic `<<` as underscores; `text` itself when it has none."""
    if "<<" not in text or not ("(" in text or "[" in text):
        return text
    shifts = []
    _mark(text, 0, shifts, 0, True, _Lines(text))
    if "[" in text:
        _mark(text, 0, shifts, 0, False, _Lines(text))
    out, at = [], 0
    for start, end in sorted(set(shifts)):
        start = max(start, at)  # the two readings can start one run of `<` at different places
        out += (text[at:start], "_" * (end - start))
        at = max(at, end)
    return "".join(out) + text[at:] if shifts else text
