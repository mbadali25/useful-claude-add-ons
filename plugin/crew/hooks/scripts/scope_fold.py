"""The further reading of scope_guard.py's trust rules: a name that a program builds from pieces
(CLDDEV-314): joined past a comment, from variables, by `join`, a path's parts, a format or character
codes, in Python, node or PowerShell.

Run by scope_built.py as a process of its own, only about a command that every rule of scope_guard.py
allowed, so whatever it gets wrong it cannot allow what was refused, and it can be stopped. Exit 0 allows,
2 refuses with the reason on stderr; anything else is no decision, which scope_built.py refuses.

Not followed: a function's arguments, a slice, a decoder such as base64, a file that is read, `getattr`,
and a writer not listed here. scope_built.may_build says which commands are asked about at all.
"""
import functools
import json
import os
import re
import sys

import scope_built
import scope_guard
import scope_spelled

STORE_REFUSAL = "it writes the verify trust store, which only a person at a terminal may change"
WORK_REFUSAL = ("the trust check ran out of its work limit on the names this command builds, and a command it "
                "cannot judge is refused; split it into smaller commands")
_OS_WRITERS = r"(?:open|replace|renames?|link|symlink|remove|unlink|truncate|rmdir|removedirs|copy\w*|move|rmtree)"
_BUILT_WRITES_RE = re.compile(
    r"(?<!stdout)(?<!stderr)(?<!buffer)\.write(?:lines|_text|_bytes)?\s*\("
    rf"|\b(?:os|shutil)\.{_OS_WRITERS}\b"
    r"|\.(?:rename|touch|unlink|rmdir|truncate|symlink_to|hardlink_to)\s*\("
    rf"|\bfrom\s+(?:os|shutil)\s+import\s+(?:\*|\(?[^;()]{{0,400}}?\b{_OS_WRITERS}\b)"
    r"|\b(?:(?:writeFile|appendFile|copyFile)(?:Sync)?|createWriteStream"
    r"|(?:rename|unlink|truncate|rm|symlink|link|cp)Sync"
    r"|fs\.(?:promises\.)?(?:rename|unlink|truncate|rm|symlink|link|cp))\s*\(")
_OS_ALIAS_RE = re.compile(r"\bimport\s+(?:os|shutil)\s+as\s+(\w+)")
_ALIAS_CALL_RE = re.compile(rf"\b(\w+)\.{_OS_WRITERS}\s*\(")
_POWERSHELL_WRITES_RE = re.compile(
    r"\b(?:(?:Set|Add|Clear)-Content|Out-File|Tee-Object|StreamWriter"
    r"|(?:Copy|Move|Remove|Rename|New|Set)-Item(?:Property)?)\b"
    r"|\bFile\]\s*::\s*(?!Read|Exists|Get|OpenRead|OpenText)\w"
    r"|(?:^|[;|{(&])[ \t]*(?:sc|ac|cpi|cp|copy|mi|mv|move|ri|rm|del|erase|ren|rni|ni|tee)[ \t]"
    r"|(?<![-=<>*&\d])>{1,2}[ \t]*(?!\$null)[\"'($]", re.IGNORECASE | re.MULTILINE)
# What a program hands to a shell or another program, when that changes a file.
_WRITING_COMMAND_RE = re.compile(
    r"(?:^|[\s;&|(/\\])(?:cp|mv|rm|ln|dd|tee|install|rsync|truncate|touch|unlink|sed|copy|move|del|erase|ren|xcopy"
    r"|robocopy|(?:set|add|clear)-content|(?:copy|move|remove|rename|new)-item|out-file)(?:\.exe)?(?=\s|$)|>",
    re.IGNORECASE)
_SPAWNS = frozenset({"system", "popen", "run", "call", "check_call", "check_output", "getoutput", "getstatusoutput",
                     "exec", "execsync", "execfile", "execfilesync", "spawn", "spawnsync", "execv", "execvp", "execl",
                     "execlp", "spawnv", "spawnvp", "spawnl", "spawnlp"})
_WRITE_MODE_RE = re.compile(r"[wax][bt+]*|[rbt]+\+[bt]*")
_NODE_RE = re.compile(r"\b(?:node|nodejs|deno|bun|tsx)\b")
# Calls that give back the text they are given, for what is asked here.
_GIVES_BACK = frozenset({"decode", "encode", "strip", "trim", "expanduser", "expandvars", "normpath", "abspath",
                         "realpath", "fspath", "str", "string", "tostring", "resolve", "absolute", "as_posix"})
_PATH_CLASSES = frozenset({"path", "purepath", "posixpath", "windowspath", "pureposixpath", "purewindowspath"})
_PIECE_LIMIT = 512      # characters kept of one built text: a longer one is noted and its end kept
_PIECES_LIMIT = 256     # entries kept of one list
_BUILT_LIMIT = 4_000_000    # characters built for all readings of one command, a bound on memory
_TRUST_NAME_RE = re.compile(r"verifytrust|config\.json|verify-trust\.json", re.IGNORECASE)

_FOLD_TOKEN_RE = re.compile(
    r"(?P<blank>\s+|[\\`]\r?\n)|(?P<char>\[char\]\s*(?:0x[0-9a-f]+|\d+))|(?P<cast>\[(?:char|byte)\[\]\])"
    r"|(?P<number>(?:0x[0-9a-f]+|\d+)(?![\w.]))|(?P<paths>Join-Path(?![\w-]))"
    r"|(?P<param>(?<=\s)-(?!join\b|f\b)[a-z]{2,}(?![\w-]))"
    r"|(?P<prefix>[rbuf]{1,2}(?=[\"']))"
    r"|(?P<name>\$?[^\W\d]\w*(?:(?:\?\.|\.|::)\w+)*|(?:\.|::)[^\W\d]\w*(?:\.\w+)*)"
    r"|(?P<op>-(?:join|f)(?![\w-])|\\.|[-+:*/%|&=!<>]?=>?|->|.)", re.IGNORECASE | re.DOTALL)
_TEXT_RES = {
    False: {"'": re.compile(r"'((?:[^'\\\n]|\\.)*)'", re.DOTALL), '"': re.compile(r'"((?:[^"\\\n]|\\.)*)"', re.DOTALL)},
    True: {"'": re.compile(r"'((?:[^'\n]|'')*)'"), '"': re.compile(r'"((?:[^"`\n]|`.|"")*)"', re.DOTALL)}}
_TEMPLATE_RE = re.compile(r"`((?:[^`\\]|\\.)*)`", re.DOTALL)
_TEXT_ESCAPE_RE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u\{?([0-9a-fA-F]{4})\}?|([\\'\"`])|\r?\n)")
_USED_IN_TEXT_RE = re.compile(r"\$?\{(\w+)\}|\$(\w+)")
_SLOT_RE = re.compile(r"%s|\{(\d{0,3})\}")
_PROGRAM_OPTION_RE = re.compile(r"(?<!\S)-{1,2}(?:[a-z]*[cep]|eval|print|command)[ \t]+(?=[^\s;&|])", re.IGNORECASE)
_PROGRAM_WORD_RE = {
    False: re.compile(r"""(?:'[^']*'|"(?:[^"\\]|\\.)*"|\\.|[^\s'"\\;&|<>()])+""", re.DOTALL),
    True: re.compile(r"""(?:'(?:[^']|'')*'|"(?:[^"`\\]|[`\\].|"")*"|[^\s'";&|<>()])+""", re.DOTALL)}
_PROGRAM_PIECE_RE = {
    False: re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(.)""", re.DOTALL),
    True: re.compile(r"""'((?:[^']|'')*)'|"((?:[^"`\\]|[`\\].|"")*)"|(?!)(.)""", re.DOTALL)}


class _TooMuch(Exception):
    """More was built than `_BUILT_LIMIT`."""


class _Text:  # pylint: disable=too-few-public-methods
    """A string as far as it is known. `built`: it stands nowhere in the command as written."""

    def __init__(self, value, built=False):
        self.value, self.built = value, built


def _shown(value):
    return value.value if isinstance(value, _Text) else "$_"


def _number_of(digits):
    return int(digits, 16) if digits[:2].lower() == "0x" else int(digits[:9])


def _character(code):
    """The character of `code`, or `?` for one that no file name holds."""
    return chr(code) if 0 < code < 0xD800 or 0xDFFF < code < 0x110000 else "?"


class _FoldLevel:  # pylint: disable=too-few-public-methods
    """What is read of one bracket: values, `("name", x)` and `("op", x)`. An unknown value is None."""

    def __init__(self, opener="", callee=None, receiver=None):
        self.opener, self.callee, self.receiver = opener, callee, receiver
        self.items, self.target, self.grows = [], None, False
        self.paths = self.chars = False

    def ends(self):
        """A newline or `;` here ends a statement."""
        return self.opener in ("", "{")


class _Fold:
    """One pass over a program that evaluates its strings. `built` holds each string it builds and
    `writes` says that a call it understood writes a file."""

    slots = _SLOT_RE

    def __init__(self, text, powershell, node, spent):
        self.text, self.powershell, self.node = text, powershell, node
        self.spent = spent      # `[characters built]`, shared by every pass over one command
        self.levels, self.known = [_FoldLevel()], {}
        self.built, self.writes = {}, False
        self.started = set()    # the texts given to a call that starts a program, each read once
        self.unclosed = set()   # openers whose end is nowhere in the rest of the text
        self.raw = False

    def run(self):
        pos, before = 0, None
        while pos < len(self.text):
            token = _FOLD_TOKEN_RE.match(self.text, pos)
            kind, value = token.lastgroup, token.group()
            end = self._quoted_or_comment(value, pos) if kind == "op" else None
            if end is None:
                end = token.end()
                getattr(self, "_" + kind)(value, end, before)
            if kind != "prefix":
                self.raw = False
            before, pos = kind, end
        while len(self.levels) > 1:
            self._close()
        self._statement()
        return self

    # Reading the tokens.

    def _quoted_or_comment(self, mark, pos):
        """The end of the string or comment that starts at `pos`, a string added; None for neither."""
        text = self.text
        if mark in "'\"" or mark == "`" and self.node:
            triple = mark * 3
            if mark != "`" and text.startswith(triple, pos) and triple not in self.unclosed:
                end = text.find(triple, pos + 3)
                if end >= 0:
                    self._add_text(text[pos + 3:end], mark)
                    return end + 3
                self.unclosed.add(triple)
            if mark == "`" and mark in self.unclosed:
                return None
            found = (_TEMPLATE_RE if mark == "`" else _TEXT_RES[self.powershell][mark]).match(text, pos)
            if found:
                self._add_text(found[1], mark)
                return found.end()
            self.unclosed.update("`" if mark == "`" else "")
            return None
        closer = None
        if mark == "#" and (pos == 0 or not re.match(r"[\w$#]", text[pos - 1])):
            closer = "#>" if pos and text[pos - 1] == "<" and self.powershell else "\n"
        elif mark == "/" and self.node and text[pos + 1:pos + 2] in ("/", "*") and text[pos - 1:pos] != ":":
            closer = "\n" if text[pos + 1] == "/" else "*/"
        if closer is None or closer in self.unclosed:
            return None
        end = text.find(closer, pos + 1)
        if end < 0 and closer != "\n":
            self.unclosed.add(closer)
            return None
        if closer == "#>" and self.levels[-1].items[-1:] == [("op", "<")]:
            self.levels[-1].items.pop()
        return len(text) if end < 0 else end + (0 if closer == "\n" else len(closer))

    def _add_text(self, value, mark):
        raw, built = value, False
        if self.powershell:
            value = value.replace(mark * 2, mark)
        elif not self.raw:
            value = _TEXT_ESCAPE_RE.sub(
                lambda hit: _character(int(hit[1] or hit[2], 16)) if hit[1] or hit[2] else hit[3] or "", value)
            built = value != raw and bool(re.search(r"\\[xu]", raw))
        self.levels[-1].items.append(self._kept(_Text(value, built)))

    def _blank(self, value, end, _before):
        level = self.levels[-1]
        if "\n" in value and value[0] not in "\\`" and level.ends() and level.items:
            last = level.items[-1]
            if not (isinstance(last, tuple) and last[0] == "op") and self.text[end:end + 1] not in ("+", "."):
                self._statement()

    def _prefix(self, value, _end, _before):
        self.raw = "r" in value.lower()

    def _char(self, value, _end, _before):
        self.levels[-1].items.append(self._from_codes([_number_of(value.split("]")[1].strip())]))

    def _cast(self, _value, _end, _before):
        self.levels[-1].items.append(("name", "chars"))

    def _number(self, value, _end, _before):
        self.levels[-1].items.append(_number_of(value))

    def _paths(self, _value, _end, _before):
        self.levels[-1].paths = True

    def _param(self, value, _end, _before):
        if not self.levels[-1].paths:
            self.levels[-1].items.append(("op", value))

    def _name(self, value, _end, _before):
        self.levels[-1].items.append(("name", value.replace("?.", ".").replace("::", ".").replace("$", "")))

    def _op(self, value, _end, before):
        level = self.levels[-1]
        if value in "([{":
            self._open(value, level, before)
        elif value in ")]}":
            if len(self.levels) > 1:
                self._close()
            else:
                self._statement()
        elif value == ";" and level.ends():
            self._statement()
        elif value in ("=", "+=", ":=") and level.ends():
            self._assign(value, level)
        elif value != "@":
            level.items.append(("op", {"=": ",", ":": ","}.get(value, value.lower())))

    def _open(self, value, level, before):
        callee = receiver = None
        last = level.items[-1] if level.items and before in ("name", "cast") else None
        if value == "(" and last:
            callee = level.items.pop()[1]
            if callee[0] == "." and level.items and not _is_op(level.items[-1]):
                receiver = self._resolved(level.items.pop())
            elif "." in callee:
                receiver = self.known.get(callee.rpartition(".")[0])
        elif value == "[" and before != "blank" and level.items and not _is_op(level.items[-1]):
            self._note(self._resolved(level.items.pop()))
            callee = "["    # a subscript, not a list
        self.levels.append(_FoldLevel(value, callee, receiver))

    def _close(self):
        level = self.levels[-1]
        if level.ends():
            self._statement()
            self.levels.pop()
            self.levels[-1].items.append(None)
            return
        value, several = self._settled(level)
        self.levels.pop()
        if level.callee == "[":
            self._note(value)
            value = None
        elif level.opener == "[":
            value = value if several else [value]
        elif level.callee:
            value = self._called(level, value if several else [value])
        self.levels[-1].items.append(value)

    def _assign(self, value, level):
        items = level.items
        if level.target and len(items) > 1 and items[-2] == ("op", ","):    # `const a = 'x', b = 'y'`
            name = items.pop()
            items.pop()
            self._statement()
            items = level.items = [name]
        annotated = len(items) > 2 and items[-2] == ("op", ",") and _is_name(items[-3])     # `a: str = 'x'`
        target = items[-3] if annotated else items[-1] if items else None
        if not _is_name(target):    # `$c.($a + $b) = 1`
            self._statement()
        level.items = []
        level.target, level.grows = (target[1], value == "+=") if _is_name(target) else (None, False)

    def _statement(self):
        level = self.levels[-1]
        value, several = self._settled(level)
        if level.target:
            if level.grows:
                value = self._combined(self.known.get(level.target), "+", value)
            if value is None:
                self.known.pop(level.target, None)
            else:
                self.known[level.target] = value[:_PIECES_LIMIT] if several else value
        self._note(value)
        level.items, level.target, level.grows, level.paths, level.chars = [], None, False, False, False

    # Evaluating what was read.

    def _note(self, value):
        for one in value if isinstance(value, list) else (value,):
            if isinstance(one, _Text) and one.built:
                self.built[one.value] = None

    def _kept(self, text):
        self.spent[0] += len(text.value)
        if self.spent[0] > _BUILT_LIMIT:
            raise _TooMuch
        if len(text.value) > _PIECE_LIMIT:
            self._note(text)
            text = _Text(text.value[-_PIECE_LIMIT:], text.built)
        return text

    def _from_codes(self, codes):
        return self._kept(_Text("".join(map(_character, codes)), True))

    def _resolved(self, item):
        """The value of one item: a name's, or a text with the variables it holds."""
        if isinstance(item, tuple):
            return self.known.get(item[1])
        if isinstance(item, _Text) and ("{" in item.value or "$" in item.value):
            value = _USED_IN_TEXT_RE.sub(self._used, item.value)
            if value != item.value:
                return self._kept(_Text(value, True))
        return item

    def _used(self, hit):
        value = self.known.get(hit[1] or hit[2])
        return value.value if isinstance(value, _Text) else hit[0]

    def _settled(self, level):
        """`(value, several)` of a level's items: a list when commas part them. `-join` and `-f` take
        the whole list on each side."""
        parts, ops = [[[]]], []
        for item in level.items:
            if item == ("op", ","):
                parts[-1].append([])
            elif item in (("op", "-join"), ("op", "-f")):
                ops.append(item[1])
                parts.append([[]])
            else:
                parts[-1][-1].append(item)
        value, several = self._listed(parts[0], level.paths)
        for operator, part in zip(ops, parts[1:]):
            right, _ = self._listed(part, level.paths)
            several = False
            if operator == "-f":
                value = self._formatted(value, right)
            elif value is None:
                value = self._joined(_Text(""), right)
            else:
                value = self._joined(right, value)
        if level.chars and isinstance(value, list) and value and all(isinstance(one, int) for one in value):
            value = [self._from_codes([one]) for one in value[:_PIECES_LIMIT]]
        return value, several

    def _listed(self, part, paths):
        values = [self._folded(items, paths) for items in part]
        if len(values) > 1 and not part[-1]:
            values.pop()    # after a last comma
        return (values, True) if len(part) > 1 else (values[0], False)

    def _folded(self, items, paths):
        value, operator, first = None, None, True
        for item in items:
            if _is_op(item):
                operator = item[1]
                continue
            right = self._resolved(item)
            value = right if first else self._combined(value, operator or ("/" if paths else None), right)
            first, operator = False, None
        return value

    def _combined(self, left, operator, right):
        """`left operator right`; no operator is Python's joining of two literals side by side."""
        texts = isinstance(left, _Text), isinstance(right, _Text)
        if operator == "/" and any(texts):
            return self._kept(_Text(f"{_shown(left)}/{_shown(right)}", True))
        if operator == "%" and texts[0]:
            return self._formatted(left, right)
        if all(texts) and operator in (None, "+"):
            return self._kept(_Text(left.value + right.value, True))
        if any(texts) and operator == "+" and not isinstance(left, list):
            return self._kept(_Text(_shown(left) + _shown(right), left.built if texts[0] else right.built))
        if operator == "+" and isinstance(left, list) and isinstance(right, list):
            return (left + right)[:_PIECES_LIMIT]
        self._note(left)
        return right

    def _joined(self, separator, pieces):
        if not isinstance(separator, _Text) or not isinstance(pieces, list):
            self._note(pieces)
            return pieces if isinstance(pieces, _Text) else None
        return self._kept(_Text(separator.value.join(map(_shown, pieces[:_PIECES_LIMIT])), True))

    def _formatted(self, template, given):
        if not isinstance(template, _Text):
            self._note(given)
            return given if isinstance(given, _Text) else None
        given = given if isinstance(given, list) else [given]
        count = -1

        def fill(slot):
            nonlocal count
            count += 1
            index = int(slot[1]) if slot[1] else count
            return _shown(given[index]) if index < len(given) else slot[0]

        return self._kept(_Text(self.slots.sub(fill, template.value), True))

    def _called(self, level, given):  # pylint: disable=too-many-return-statements
        """The value of a call, as far as it is known; notes what is given to one that is not."""
        base, _, method = level.callee.rpartition(".")
        method, receiver = method.lower(), level.receiver
        first = given[0]
        self._effects(base or level.callee[0] == ".", method, given)
        if method == "join":
            if isinstance(receiver, list):
                return self._joined(first or _Text(","), receiver)
            if isinstance(receiver, _Text):
                return self._joined(receiver, first if isinstance(first, list) else given)
            if len(given) > 1:  # text is joined from one list, a path from its parts
                return self._joined(_Text("/"), given)
        if method == "combine" or method in _PATH_CLASSES:
            return self._joined(_Text("/"), given) if len(given) > 1 else first
        if method == "joinpath":
            return self._joined(_Text("/"), [receiver, *given])
        if method == "format" and isinstance(receiver, _Text):
            return self._formatted(receiver, given)
        if method == "concat" and isinstance(receiver, _Text):
            return self._joined(_Text(""), [receiver, *given])
        codes = first if isinstance(first, list) else given
        if all(isinstance(code, int) for code in codes) and codes:
            if method in ("chr", "fromcharcode", "fromcodepoint", "bytes", "bytearray"):
                return self._from_codes(codes)
            if method == "chars":
                return [self._from_codes([code]) for code in codes[:_PIECES_LIMIT]]
        if method == "chr":     # `chr(n) for n in [...]`
            self.levels[-1].chars = True
        elif method == "map" and level.items[:1] == [("name", "chr")] and isinstance(given[-1], list) and all(
                isinstance(code, int) for code in given[-1]):
            return [self._from_codes([code]) for code in given[-1][:_PIECES_LIMIT]]
        elif method in _GIVES_BACK:
            return receiver if isinstance(receiver, (_Text, list)) else first
        self._note(receiver)
        for one in _distinct(given):
            self._note(one)
        return None

    def _effects(self, on_something, method, given):
        """Set `writes` when this call writes a file."""
        if method == "open":
            modes = given if on_something else given[1:]
            self.writes |= any(isinstance(mode, _Text) and bool(_WRITE_MODE_RE.fullmatch(mode.value)) for mode in modes)
        elif method == "replace":   # a path's takes one argument, a text's takes two
            self.writes |= bool(on_something) and len(given) == 1
        elif method in _SPAWNS:
            texts = {one.value for entry in _distinct(given) for one in (entry if isinstance(entry, list) else (entry,))
                     if isinstance(one, _Text)} - self.started
            self.started |= texts
            self.writes |= any(map(_WRITING_COMMAND_RE.search, texts))


def _distinct(values):
    """`values`, each object once: a call may be given one long list many times."""
    return {id(value): value for value in values}.values()


def _is_op(item):
    return isinstance(item, tuple) and item[0] == "op"


def _is_name(item):
    return isinstance(item, tuple) and item[0] == "name"


def _programs(command, powershell):
    """`command` and each program handed to an interpreter in an option (`-c '...'`), its shell quotes
    read, and one handed on inside that."""
    found, level = {command: None}, [command]
    for _ in range(3):
        inner = {}
        for text in level:
            pos = 0
            while option := _PROGRAM_OPTION_RE.search(text, pos):
                word = _PROGRAM_WORD_RE[powershell].match(text, option.end())
                pos = word.end() if word else option.end()
                if word and re.search(r"['\"]", word.group()):
                    inner[_PROGRAM_PIECE_RE[powershell].sub(_unwrapped, word.group())] = None
        level = [text for text in inner if text not in found]
        found.update(inner)
    return found


def _unwrapped(piece):
    if piece[1] is not None:
        return piece[1].replace("''", "'")  # PowerShell's; Bash's quotes hold none
    return re.sub(r"[\\`]([\"\\$`])", r"\1", piece[2]) if piece[2] is not None else piece[3]


def _writes_by_name(command, powershell):
    if _BUILT_WRITES_RE.search(command) or powershell and _POWERSHELL_WRITES_RE.search(command):
        return True
    aliases = set(_OS_ALIAS_RE.findall(command))
    return bool(aliases) and any(call[1] in aliases for call in _ALIAS_CALL_RE.finditer(command))


def built_writes(command, tool, spent, reader=_Fold):
    """The strings that the programs in `command` build, when one of them writes a file; else none."""
    powershell, node = tool == "PowerShell", bool(_NODE_RE.search(command))
    quotings = [False, True] if powershell or scope_built.POWERSHELL_RE.search(command) else [False]
    folds = [reader(text, quoting, node, spent).run()
             for text in _programs(command, powershell) for quoting in quotings]
    built = dict.fromkeys(value for fold in folds for value in fold.built)
    if not built or not (any(fold.writes for fold in folds) or _writes_by_name(command, len(quotings) > 1)):
        return ()
    return tuple(built)


def built_refusal(readings, tool, names_config):
    """Why a command, given as its `readings`, is refused for a trust key, config or store that one of
    its programs builds the name of, or None. `names_config` is the guard's test of one text; it asks
    the disk about each word, so each name is judged once."""
    spent = [0]
    try:
        built = dict.fromkeys(value for reading in dict.fromkeys(readings)
                              for value in built_writes(reading, tool, spent) if _TRUST_NAME_RE.search(value))
    except _TooMuch:
        return WORK_REFUSAL
    if any("verify-trust.json" in value.lower() for value in built):
        return STORE_REFUSAL
    # Each on its own: a directory in one name and a file in another are no path.
    return scope_guard._AUTO_REFUSAL if any(map(names_config, built)) else None  # pylint: disable=protected-access


# CLDDEV-321: what more of PowerShell is read. It is a second pass, after `built_refusal` allowed the command and
# with a work limit of its own, so it can only refuse: a value it reads in another way is still read in the first.
_FURTHER_WRITES_RE = re.compile(r"\bExport-(?:Csv|Clixml)\b|\s-OutF[a-z]{0,3}\b", re.IGNORECASE)
_FURTHER_SLOT_RE = re.compile(r"%s|\{(\d{0,3})(?:,-?\d{1,4})?(?::[^{}]{0,40})?\}")
_PARENT_RE = re.compile(r"-(?:literal)?pa(?:th?)?", re.IGNORECASE)


class _Further(_Fold):
    """`_Fold` with a bare word of `Join-Path` as text, its `-Path` before its other part, `[string]::Concat`
    and `::Format`, and a format's width and form."""

    slots = _FURTHER_SLOT_RE

    def __init__(self, text, powershell, node, spent):
        super().__init__(text, powershell, node, spent)
        self.writes = powershell and bool(_FURTHER_WRITES_RE.search(text))
        self.parents = {}   # level -> where `Join-Path`'s `-Path` stands, when its other part is given first

    def _param(self, value, end, before):
        level = self.levels[-1]
        if level.paths and _PARENT_RE.fullmatch(value):
            self.parents[level] = len(level.items)
        super()._param(value, end, before)

    def _name(self, value, end, before):
        start = end - len(value)
        member = value[0] in ".:" and self.text[max(start - 1, 0):start] in tuple(")]}'\"")    # `(..).Name`
        if self.levels[-1].paths and self.powershell and value[0] != "$" and not member:
            self.levels[-1].items.append(self._kept(_Text(value)))
        else:
            super()._name(value, end, before)

    def _open(self, value, level, before):
        # A bare word that became text is no callee.
        text = before == "name" and not (level.items and _is_name(level.items[-1]))
        super()._open(value, level, None if text else before)

    def _settled(self, level):
        parent = self.parents.pop(level, 0)
        level.items = level.items[parent:] + level.items[:parent]
        return super()._settled(level)

    def _called(self, level, given):
        method = level.callee.rpartition(".")[2].lower()
        if self.powershell and not isinstance(level.receiver, _Text):
            if method == "concat":
                return self._joined(_Text(""), given)
            if method == "format" and isinstance(given[0], _Text):
                return self._formatted(given[0], given[1:])
        return super()._called(level, given)


def further_refusal(readings, tool, names_config):
    """`built_refusal` by `_Further`, for a command that it allowed. A name with an unknown value in it, which
    may be the machine config's, is refused too."""
    spent = [0]
    try:
        built = dict.fromkeys(value for reading in dict.fromkeys(readings)
                              for value in built_writes(reading, tool, spent, _Further))
    except _TooMuch:
        return WORK_REFUSAL
    if any("verify-trust.json" in value.lower() for value in built):
        return STORE_REFUSAL
    if any(map(scope_spelled.unknown_config, built)) or any(
            map(names_config, filter(_TRUST_NAME_RE.search, built))):
        return scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access
    return None


def refusal(data):
    """`built_refusal` for a tool payload, its command read as `scope_guard.trust_refusal` reads it."""
    # pylint: disable=protected-access
    tool, cwd = data["tool_name"], data.get("cwd")
    command = scope_guard._strip_heredocs(data["tool_input"]["command"], tool, "prose")
    readings = [scope_guard._without_message_arguments(reading, tool) for reading in scope_guard._joined(command)]
    real = functools.lru_cache(maxsize=None)(os.path.realpath)  # for this one decision

    def names_config(text):
        return scope_guard._machine_config_named(text, cwd, True, real=real)

    return built_refusal(readings, tool, names_config) or further_refusal(readings, tool, names_config)


def main():
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    reason = refusal(data)
    if reason:
        return scope_built.deny(data["tool_name"], reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
