"""The further reading of scope_guard.py's trust rules (CLDDEV-321): the command as its shell spells it, and
programs that write or that run another. It asks whether a path with a wildcard, a brace list, an escape or an
`xargs` marker may be the machine config.

It is asked last, only about a command that every other rule allowed, scope_data.Budget's included, and what it
finds can only refuse. So nothing here may be moved into those rules' own code: what a new reading of a word
gains in one command it loses in another, and there the older one still has to stand. Hence the copies here of
some of scope_data.py's functions, each with what this reading needs changed.
"""
import itertools
import os
import re
import time

import scope_data
from scope_data import (  # pylint: disable=protected-access
    _ANY_VARIABLE_RE, _CLAUDE_RE, _CONFIG_TAIL, _ELSEWHERE, _ELSEWHERE_RE, _FILLS_NO_FOLDER, _HOME_VARIABLE_RE,
    _MAX_FOLDER, _MOVES_TO, _ONLY_READS, _PLAIN_PATH_RE, _SECOND_IS_WRITTEN, _UNKNOWN, _UNPACKS, _WORKING,
    _WORKING_RE, _Names, _Spent, _extracts, _may_enter_config, _path_parts, _sets, _shown_unknown, _stage_words,
    _whole_paths, _without_quotes, without_git_names, without_reads)

_SOME = "\2"  # in a path: what a wildcard matches, which holds no `/`
_OPEN, _OR, _CLOSE = "\3", "\4", "\5"  # a brace list
_NOT_A_LIST = str.maketrans("\6\x0e", "{}")  # braces that are no list, while the lists are looked for
_LIST_LIMIT = 64  # paths one word's lists may stand for; past it a list is any value
_REMOVES = frozenset({"rm", "unlink", "shred", "remove-item", "ri", "del", "erase", "rename-item", "rni", "ren"})
_NAMED_IS_WRITTEN = _REMOVES | {
    "tee", "truncate", "touch", "set-content", "add-content", "out-file", "tee-object", "new-item", "sc", "ac",
    "ni", "sponge", "patch", "ex", "ed", "clear-content", "clc", "export-clixml", "export-csv"}
_LAST_IS_WRITTEN = frozenset({"cp", "mv", "install", "ln", "rsync", "scp", "copy", "move", "ditto", "xcopy"})
_BEFORE_WRITTEN = {"dd": "of", "curl": "-[A-Za-z]*o|--output", "wget": "-[A-Za-z]*O|--output-document",
                   "sort": "-[A-Za-z]*o|--output",
                   **dict.fromkeys(("iwr", "irm", "invoke-webrequest", "invoke-restmethod"), "(?i:-outf[a-z]*):?")}
_IN_PLACE = frozenset({"sed", "gsed", "perl", "ruby"})
# Programs that run the one named after them. So may one not known, and what follows `$null =`.
_RUNS_ANOTHER = frozenset({
    "sudo", "doas", "env", "timeout", "nice", "ionice", "stdbuf", "setsid", "nohup", "time", "command", "builtin",
    "exec", "eval", "xargs", "parallel", "busybox", "toybox", "winpty", "cmd", "sh", "bash", "dash", "zsh", "ksh",
    "null"})
_WRITERS = _NAMED_IS_WRITTEN | _LAST_IS_WRITTEN | _SECOND_IS_WRITTEN | _IN_PLACE | _UNPACKS | {*_BEFORE_WRITTEN}
# What only the shell's own spelling of a command shows: a wildcard, a list, a string in `$'..'` or curly
# quotes, a marker, or shell text in quotes. Also a dot that ends a name, which Windows drops.
_SPELLS_RE = re.compile(
    r"[*?\[{\u2018-\u201e]|[@+!]\(|\$'|\b(?:xargs|parallel)\b|\b(?:sh|bash|dash|zsh|ksh|eval|pwsh|powershell)\b"
    r"|(?:\.claude|crew|config\.json)\.+(?![\w.-])", re.IGNORECASE)
# What a command must hold for any spelling of it to be refused: a separator or an escape that may give one,
# a folder's name, a change of folder, or a shell that reads `\"` in another way.
_NEEDED_RE = re.compile(
    r"[/\\\u2018-\u201e]|crew|claude|cd|sl|chdir|pushd|(?:set|push)-location|pwsh|powershell", re.IGNORECASE)
_MOVES_RE = re.compile("|".join(sorted(_MOVES_TO)), re.IGNORECASE)
_EXTENDED_RE = re.compile(r"[@?+*!]\([^()\s]*\)")
_BRACES_RE = re.compile(r"(\$?)\{([^{}\s;&|<>()]*)\}")
_FEEDS_RE = re.compile(r"(?<![\w.-])(?:xargs|parallel)(?![\w-])")
_MARKER_RE = re.compile(r"(?<!\S)(?:-[A-Za-z0-9]*[IJ][ \t]*|--replace=|-i)([^\s;&|]+)")
_ANSI_PIECE_RE = re.compile(
    r"\\(?:x\{[0-9a-fA-F]*\}?|x[0-9a-fA-F]{1,2}|u[0-9a-fA-F]{1,4}|U[0-9a-fA-F]{1,8}|[0-7]{1,3}|.)|.", re.DOTALL)
_ANSI_REST_RE = re.compile(r"(?:\\.|[^'\\])*\\?", re.DOTALL)


class Added(scope_data.Budget):
    """`scope_data.Budget` for this reading, in what is left of the `first` one's time. `guard` holds
    scope_guard.py's own names, for its readings of a shell: that file runs as the main program, so
    importing it here would load it twice."""

    def __init__(self, first, guard):
        super().__init__()
        self.first, self.guard = first, guard

    def refusal(self, command, tool, as_written, reason):
        """`reason` when a path in `command`, which `first` allowed, may be the machine config as this
        reading has it, or None. Out of time, or on any error, it is refused too."""
        self.end = self.end or self.first.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        try:
            powershell = tool != "Bash"
            if not _may_spell_config(command, powershell):
                return None
            named = re.search(r"[$%`]", command) or _sets(command, "HOME|USERPROFILE")
            spells = _SPELLS_RE.search(command)
            if not named and not spells:
                return None
            if tool == "Bash" and as_written:
                command = without_git_names(without_reads(command))
            if named and _may_name_config(command, powershell, self):
                return reason
            for text, by_powershell in self._spelled(command, powershell) if spells else ():
                # PowerShell reads `~/a,b` as two paths, but hands a native program the one name.
                for marked in dict.fromkeys(
                        _marked(text, by_powershell, self, split) for split in (False, by_powershell)):
                    if _may_name_config(marked, by_powershell, self, True):
                        return reason
            return None
        except _Spent:
            return ("the trust check ran out of time reading this command's words, and a command it cannot "
                    "judge is refused; write the paths out or split it into smaller commands")
        except Exception as exc:  # pylint: disable=broad-except
            return (f"the trust check could not read this command's words ({type(exc).__name__}), and a "
                    "command it cannot judge is refused; write the paths out")

    def _spelled(self, command, powershell):
        """`spelled` with the guard's readings of a shell."""
        guard, work = self.guard, self.guard["_Budget"](self.guard["_SCAN_BUDGET"])

        def read(text, by_powershell):
            if by_powershell:
                return guard["_ps_reading"](text, work)
            return guard["_bash_reading"](text, work, False, ANSI, ANSI.char)

        return spelled(command, self, powershell, read, lambda text: guard["_RESHELL_RE"].search(text) and (
            False, powershell or bool(guard["scope_built"].POWERSHELL_RE.search(text))))


class ANSI:  # pylint: disable=too-few-public-methods
    """How bash decodes `$'..'`, for `_bash_reading`: also `\\x{..}`, and a NUL, which ends the string's text."""

    @staticmethod
    def match(text, index):
        """The piece at `index`: one character or escape, or from a NUL to the string's end."""
        piece = _ANSI_PIECE_RE.match(text, index)
        return _ANSI_REST_RE.match(text, index) if _ansi_char(piece.group()) == "\0" else piece

    @staticmethod
    def char(piece):
        """What the piece stands for: nothing for one that a NUL starts."""
        return _ansi_char(_ANSI_PIECE_RE.match(piece).group()).replace("\0", "")


def _ansi_char(piece):
    """The character one `$'..'` piece stands for (an unknown escape is itself)."""
    if len(piece) < 2:
        return piece
    if piece[1:3] == "x{":  # bash keeps the low byte, and none is a NUL
        return chr(int(piece[3:].rstrip("}")[-2:] or "0", 16))
    body = piece[1:]
    if body[0] in "xuU" and len(body) > 1:
        return chr(int(body[1:], 16)) if int(body[1:], 16) <= 0x10FFFF else "?"
    if body.isdigit() and body[0] in "01234567":
        return chr(int(body, 8) & 0xFF)
    return {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
            "e": "\x1b"}.get(body, body)


def _may_spell_config(command, powershell):
    """False when no spelling of `command`, and no value of its variables, can name the machine config, so
    that reading it once more is only time: most often a large JSON body in quotes. In Bash
    `\\"` is a quote and no separator."""
    command = command if powershell else command.replace('\\"', "")
    return bool(_NEEDED_RE.search(re.sub(r"[\"'`$]", "", command)))


def without_extended_globs(text, budget):
    """Bash text with each `@(a|b)` as `*`: a group's parentheses would end the word."""
    shown = None
    while shown != text:
        budget.check()
        shown, text = text, _EXTENDED_RE.sub("*", text)
    return text


def spelled_text(chars, between, wildcards_in_quotes):
    """The text of a command as its shell spells it. `chars` are `(character, is syntax)`, None for a
    word's end, where `between` gives the separators. A character that is only text there, but that
    would end a word or be a wildcard in the readings below, is shown as `_`."""
    out, inside = [], []  # `inside`: the closers of the `$(` and `${` that are open
    for at, one in enumerate(chars):
        if one is None:
            out.append(between(at))
            continue
        char, syntax = one
        after = chars[at + 1][0] if chars[at + 1:at + 2] and chars[at + 1] else ""
        before = chars[at - 1][0] if at and chars[at - 1] else ""
        if char in "({" and before == "$":
            inside.append(")" if char == "(" else "}")
        elif inside and char == inside[-1]:
            inside.pop()
        elif char == "(" and inside[-1:] == [")"]:
            inside.append(")")
        elif char == "#" and not before or char + after == "{}" or before + char == "{}":
            pass  # a comment, and the usual marker of `xargs` and `find`
        elif not syntax and (char in " \t\r\n;&|<>(){},=#\"'" or char in "*?[]" and not wildcards_in_quotes):
            char = "_"
        out.append(char)
    return "".join(out)


def spelled(command, limit, powershell, read, shells):
    """`command` as its shell spells it, and the text it hands to a shell in quotes likewise, however
    deep: `(text, for PowerShell)` pairs for `Added`, which as `limit` bounds the time. Quotes, escapes
    and `$'..'` are read, so a path is one word and only what the shell expands is a wildcard or a
    list. `read` is the guard's reading of a text, and `shells` which ones read a text again."""
    seen, level = {command}, [(command, powershell)]
    while level:
        deeper = []
        for source, by_powershell in level:
            limit.check()
            text = source if by_powershell else without_extended_globs(source, limit)
            reading = read(text, by_powershell)
            kept = [one for one in zip(reading.chars, reading.origins, reading.literal) if one[0]]
            gaps = _gaps(text, [*(origin for _, origin, _ in kept), len(text)])
            chars = [None if char == " " and not literal else (char, not literal) for char, _, literal in kept]
            yield gaps(-1) + spelled_text(chars, gaps, by_powershell), by_powershell
            again = reading.text()
            if again not in seen:
                seen.add(again)
                deeper += [(again, shell) for shell in dict.fromkeys(shells(again) or ())]
        level = deeper


def _gaps(text, origins):
    """The separators of `text` between the character at a place and the next (-1: before the first)."""
    return lambda at: re.sub(r"[^\s;&|<>()]", "", text[origins[at] if at >= 0 else 0:origins[at + 1]])


def _marked(text, powershell, budget, split=False):
    """A spelled text with its wildcards, brace lists and `xargs` markers shown as such. A comma in a
    path is part of its name, unless `split`."""
    def segment(hit):
        part = hit[0]
        first, last = part.find("["), part.rfind("]")
        part = part[:first] + _SOME + part[last + 1:] if 0 <= first < last else part
        return re.sub(r"[*?]", _SOME, part)

    def group(hit):
        if hit[1]:
            return "${_}"
        body = hit[2]
        steps = re.fullmatch(r"(-?[0-9]{1,9}|[A-Za-z])\.\.(-?[0-9]{1,9}|[A-Za-z])(?:\.\.-?[0-9]+)?", body)
        if steps and steps[1].isalpha() and steps[2].isalpha():
            low, high = sorted(map(ord, steps.groups()[:2]))
            body = ",".join(map(chr, range(low, high + 1)))
        elif ".." in body and "," not in body:
            return "${_}"
        return _OPEN + body.replace(",", _OR) + _CLOSE if "," in body else f"\6{body}\x0e"

    if not powershell:
        shown = None
        while shown != text:
            budget.check()
            shown, text = text, _BRACES_RE.sub(group, text)
        text = text.translate(_NOT_A_LIST)
    in_a_name = "=" if split else "[,=]"
    text = _PLAIN_PATH_RE.sub(lambda hit: re.sub(in_a_name, "_", hit[0]), re.sub(r"[^\s/]+", segment, text))
    feeds = _FEEDS_RE.search(text)
    if feeds:
        head, rest = text[:feeds.end()], text[feeds.end():]
        for marker in dict.fromkeys(("{}", *_MARKER_RE.findall(rest))):
            budget.check()
            rest = rest.replace(marker, "${_}")
        text = head + rest
    return text


def _each_of(word, budget):
    """The paths that a word's brace lists stand for."""
    if _OPEN not in word:
        return (word,)
    found, level = {}, {word: None}
    while level:
        budget.check()
        if len(found) + len(level) > _LIST_LIMIT:
            return (re.sub(rf"{_OPEN}.*{_CLOSE}", _UNKNOWN, word),)
        inner = {}
        for one in level:
            hit = re.search(rf"{_OPEN}([^{_OPEN}{_CLOSE}]*){_CLOSE}", one)
            if hit:
                inner.update((one[:hit.start()] + part + one[hit.end():], None) for part in hit[1].split(_OR))
            else:
                found[one] = None
        level = inner
    return [*found]


def _may_be(parts, target):
    """True when the path `parts` is `target` for some value of its unknown pieces. A folder that is
    not known at all may be empty, or fold away, so the `/` before it counts as part of it."""
    target = "/" + target
    shown = re.sub(rf"/({_UNKNOWN}+)(?=/)", r"\1", "/" + "/".join(parts))
    if _SOME in shown:
        return _may_match(shown, target)
    pieces = shown.split(_UNKNOWN)
    if len(pieces) == 1:
        return pieces[0] == target
    if not target.startswith(pieces[0]):
        return False
    pos = len(pieces[0])
    for piece in pieces[1:-1]:
        pos = target.find(piece, pos)
        if pos < 0:
            return False
        pos += len(piece)
    return target.endswith(pieces[-1]) and len(target) - len(pieces[-1]) >= pos


def _may_match(shown, target):
    """`_may_be` for a path with a wildcard: one step for each character, however many wildcards."""
    places = {0}  # how much of `target` the characters so far may be
    for char in shown:
        if char == _UNKNOWN:
            places = set(range(min(places), len(target) + 1))
        elif char == _SOME:
            places = {to for at in places for to in range(at, (target + "/").index("/", at) + 1)}
        else:
            places = {at + 1 for at in places if target[at:at + 1] == char}
        if not places:
            return False
    return len(target) in places


def _may_be_config(word, written, fills, names, home):
    """True when `word`, a path that holds an unknown value, may be the machine config: under a
    literal `.claude/` in any use, or as a folder there that is `written` or that the program
    `fills`; elsewhere only where it is `written` and the command names what is missing."""
    word = re.sub(rf"\A-[A-Za-z]+:?(?=[~/{_UNKNOWN}])", "", word)
    if os.name == "nt" and re.match(r"/[A-Za-z]/", word):
        word = word[1] + ":" + word[2:]
    if word.lower().startswith(home + "/"):
        word = "~" + word[len(home):]
    parts = _path_parts(re.sub(r"[*?]|\[[^\[\]/]*\]", _UNKNOWN, word))
    # Windows drops the dots that end a name, and `name::$DATA` is the file `name`. Elsewhere they are
    # part of it, so the path is judged both ways.
    bare = [part if part in (".", "..") else re.sub(r"(?<=\w\w):.*\Z|\.+\Z", "", part) for part in parts]
    return any(_parts_may_be_config(one, _UNKNOWN in word, written, fills, names, home)
               for one in ((parts,) if bare == parts else (parts, bare)))


def _parts_may_be_config(parts, guessed, written, fills, names, home):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """`_may_be_config` for the folders and file of one reading of a path."""
    for place, part in enumerate(parts):
        if _CLAUDE_RE.fullmatch(part):
            below = parts[place + 1:]
            if fills and _may_be(below, "crew"):
                return True
            return (len(below) > 1 or written or fills) and _may_be(below, _CONFIG_TAIL)
    if not parts:  # `/..`
        return False
    if parts[0] == "~" and len(parts) > 1 and (names.folder or not guessed):
        # What a wildcard or a list matches under home needs no other name to be the config's.
        if fills and any(_may_be(parts, f"~/{folder}") for folder in (".claude", ".claude/crew")):
            return True
        if written and not guessed:
            return _may_be(parts, f"~/.claude/{_CONFIG_TAIL}")
    # `$D/c$F` shows a file name that fits; `$F` and `$D/m$F` do not, so there the command must name it.
    shown = parts[-1].strip(_UNKNOWN) != "" and _may_be(parts[-1:], "config.json")
    if not written or not (names.folder if shown else names.file):
        return False
    return any(_may_be(parts, f"{start}/.claude/{_CONFIG_TAIL}") for start in ("~", home))


def unknown_config(path):
    """True when `path`, which a program built with a `$name` where it knew no value, may be the machine
    config: under a literal `.claude`, with something of `crew/config.json` in it (CLDDEV-321)."""
    parts = _path_parts(_ANY_VARIABLE_RE.sub(_UNKNOWN, re.sub(r"[\"'`]", "", path).replace("\\", "/")))
    at = next((place for place, part in enumerate(parts) if _CLAUDE_RE.fullmatch(part)), len(parts))
    below = parts[at + 1:]
    return any(_UNKNOWN in part for part in below) and _may_be(below, _CONFIG_TAIL)


def _programs_in(command, powershell, budget, spelled):
    """`command` and the text inside each of its substitutions, every variable shown as unknown.
    Then all of it with each quoted path as one word, where the command names `.claude`. In a
    `spelled` one it is one word already."""
    text = command.replace(_UNKNOWN, " ")
    if powershell:  # a constant there, which drops what is written to it
        text = re.sub(r"\$(?:null\b|\{null\})", "/dev/null", text, flags=re.IGNORECASE)
    text = _WORKING_RE.sub(_WORKING, _ELSEWHERE_RE.sub(_UNKNOWN if ".." in text else _ELSEWHERE, text))
    home_set = _sets(command, "HOME|USERPROFILE")
    known = text if home_set else _HOME_VARIABLE_RE.sub("~", text)
    if _WORKING in text and _may_enter_config(_without_quotes(known, powershell)):
        known = known.replace(_WORKING, _UNKNOWN)
    found = _shown_unknown(known, powershell, home_set, budget)
    if not spelled and _CLAUDE_RE.search(re.sub(r"[\"'\\`]", "", command)):
        for part in _whole_paths(known, powershell, budget):
            found += _shown_unknown(part, powershell, home_set, budget)
    return dict.fromkeys(found)


def _program(word):
    return word.rsplit("/", 1)[-1].lower().removesuffix(".exe")


def _run_by_another(program, words):
    """The program and words of a stage whose first program runs another (`timeout 5 cp a b`), or whose
    redirect comes first: from the first word that is a writer's name, or else a reader's. None for
    any other stage. Which words are a prefix's options and their values is not worked out."""
    if program and program[0] != "-" and program not in _RUNS_ANOTHER and not re.search(
            rf"[{_UNKNOWN}{_SOME}]", program):
        return None
    called = [(_program(word), at) for at, (word, target) in enumerate(words) if not target]
    for listed in (_WRITERS, _ONLY_READS):
        for name, at in called:
            if name in listed:
                return name, [*words[at:], *(word for word in words[:at] if word[1])]
    return None


class _Operands:  # pylint: disable=too-few-public-methods
    """What one stage does with its operands. Its options are read once for all of them, so that a
    word costs the same however many there are."""

    def __init__(self, program, words):
        self.program, self.words = program, words
        options = [word.lower() for word, _ in words if word[:1] == "-"]
        plain = [at for at, (word, target) in enumerate(words) if at and not target and word[:1] != "-"]
        # A comment is no operand, but a `#` may also have stood in quotes.
        noted = next((at for at in plain if words[at][0][0] == "#"), len(words))
        self.first = plain[0] if plain else 0
        self.last = max((at for at in plain if at < noted), default=0)
        self.named_first = any(
            re.match(r"-?([a-z]*)", option)[1][-1:] == "t" or option == "--target-directory" for option in options)
        self.destination = any(option.startswith("-d") for option in options)
        self.in_place = any(re.match("-[a-z0-9]*i|--in-place", option) for option in options)
        self.unpacks = program in _UNPACKS and (program not in ("tar", "bsdtar") or any(map(_extracts, words[1:])))

    def writes(self, place):
        """True when the program writes its operand at `place`."""
        if self.program in _NAMED_IS_WRITTEN:
            return True
        if self.program in _LAST_IS_WRITTEN:
            return place >= self.last or self.named_first
        if self.program in _SECOND_IS_WRITTEN:
            return place > self.first or self.destination
        if self.program in _BEFORE_WRITTEN:
            option = _BEFORE_WRITTEN[self.program]
            return bool(re.fullmatch(option, self.words[place - 1][0])
                        or re.match(rf"(?:{option})[~/{_UNKNOWN}]", self.words[place][0]))
        return self.program in _IN_PLACE and self.in_place

    def fills(self, place):
        """True when the program may put a file in the folder at `place`."""
        if self.program in _FILLS_NO_FOLDER - _REMOVES:
            return False
        # A switch (`xcopy a b /Y`) looks like the last operand, so any `.claude` path of `xcopy` counts too.
        if self.program in _LAST_IS_WRITTEN | _SECOND_IS_WRITTEN | _REMOVES and (
                self.program != "xcopy" or self.writes(place)):
            return self.writes(place)
        # After a `cd`, any value could be a folder.
        return self.unpacks if self.program in _UNPACKS else bool(_CLAUDE_RE.search(self.words[place][0]))


def _stage_may_write(stage, folders, names, budget, spelled=False):
    """True when a word of one stage may be the machine config and is not only read. A path with nothing
    unknown is for the guard's other rules, unless only this `spelled` text shows it."""
    words = [*stage.words, (".", False)] if stage.unpacks else stage.words
    for place, (word, target) in enumerate(words):
        here = place == len(stage.words)  # the working folder, which an archive is unpacked in
        option = word[:1] == "-" and not re.match(rf"-[A-Za-z]+:?[~/{_UNKNOWN}]", word)
        written = target or not here and place > 0 and not option and stage.writes(place)
        fills = here or not target and place > 0 and stage.fills(place)
        rooted = re.match(r"[/~]|[A-Za-z]:|-", word)
        for folder in ("",) if rooted else ("", *folders):
            budget.check()
            for path in _each_of(f"{folder}/{word}" if folder else word, budget):
                budget.check()
                marked = _UNKNOWN in path or _SOME in path
                # A program not known is not taken to fill a folder that is written out.
                if (spelled or marked) and _may_be_config(
                        path, written, fills and (marked or stage.program in _WRITERS), names, budget.home):
                    return True
    return False


def _folders(texts, budget):
    """The folders the command moves to that may hold the config. They count for the whole command:
    a function, a loop or a subshell may run its parts in another order."""
    found = {}
    for text in texts:
        folder = ""
        for stage in re.split(r"[;&|\n(){}]", text):
            budget.check()
            program, words = _stage_words(stage) if _MOVES_RE.search(stage) else ("", ())
            if program not in _MOVES_TO:
                continue
            to = next((word for word, _ in words[1:] if word[:1] != "-"), "~")
            folder = to if re.match(r"[/~]|[a-z]:", to, re.IGNORECASE) else f"{folder}/{to}".lstrip("/")
            if len(folder) > _MAX_FOLDER:
                raise _Spent
            if re.match(r"~/?\Z", folder) or re.search(
                    rf"[{_UNKNOWN}{_SOME}{_OPEN}]", folder) or _CLAUDE_RE.search(folder):
                found[folder] = True
    return tuple(found)


def _may_name_config(command, powershell, budget, spelled=False):
    """True when a path in `command` that holds an unknown value may be the machine config. In a
    `spelled` text the program that a prefix runs decides what is only read."""
    names, reading = _Names(command), not _sets(command, "PATH")
    texts = [re.sub(r"&>>?|(?<!\S)[0-9]+>>?&?|>>|>\||>&", ">", text)
             for text in _programs_in(command, powershell, budget, spelled)]
    folders, under_home = _folders(texts, budget), budget.home.split(":")[-1]
    for pipeline in dict.fromkeys(itertools.chain.from_iterable(re.split(r"[;&\n(){}]", text) for text in texts)):
        budget.check()
        # With no folder and no name to go by, only a path under home or one with a list may be the config. This
        # skips most of a large JSON body, which `first` has already read.
        if not (folders or names.folder or "~" in pipeline or _OPEN in pipeline or under_home in pipeline.lower()):
            continue
        stages = [_stage_words(stage) for stage in pipeline.split("|")]
        run = [_run_by_another(*stage) for stage in stages]
        if spelled:
            stages = [inner or stage for inner, stage in zip(run, stages)]
        reads = reading and all(program in _ONLY_READS for program, _ in stages)
        for program, words in stages if spelled else [*stages, *filter(None, run)]:
            words = [word for word in words if word[1]] if reads else words
            if words and program not in _MOVES_TO and _stage_may_write(
                    _Operands(program, words), folders, names, budget, spelled):
                return True
    return False
