"""The last reading of scope_guard.py's trust rules (CLDDEV-324): a copy or an unpack whose folder the
other rules cannot follow. `cd -P`, `cd --`, `cd >x` and `cd $E` with nothing in `E` all end at home, and
`$SYSTEMDRIVE/Users` is a folder above it, so what is copied or unpacked there may hold the machine config.

It is asked last, only about a command that every other rule allowed, and what it finds can only refuse.
Nothing here may be moved into those rules' own code, for the reason scope_spelled.py gives.

JUDGEMENT: a program is judged by the folders it may fill, not by each word it is given, and a plain file
copy (`cp a b`) fills none. A change of folder counts for all that comes after it: a later one may fail,
or stand in a subshell. A name that the command itself sets stands for the values it is given (`_Values`),
since `D=$(mktemp -d); tar -xC "$D"` is ordinary; every other name may be anything, or empty.
"""
import itertools
import os
import re
import time

import scope_data
from scope_data import (  # pylint: disable=protected-access
    _ELSEWHERE, _MAX_FOLDER, _MOVES_TO, _SECOND_IS_WRITTEN, _UNKNOWN, _WORKING, _WORKING_RE, _HOME_VARIABLE_RE,
    _Spent, _extracts, _path_parts, _sets, _stage_words, _without_quotes)
from scope_spelled import (  # pylint: disable=protected-access
    _LAST_IS_WRITTEN, _SOME, _may_be, _program, _programs_in)

_MOVES = _MOVES_TO | {"popd", "pop-location"}
_BY_DEFAULT_HOME = frozenset({"cd", "pushd", "chdir", "sl", "set-location"})
_COPIES = _LAST_IS_WRITTEN | _SECOND_IS_WRITTEN | {"robocopy"}
_UNPACKS = frozenset({
    "tar", "bsdtar", "unzip", "7z", "7za", "7zz", "7zr", "unrar", "unar", "cpio", "pax", "jar", "expand-archive"})
# Nothing is judged without one of these names, in any spelling that only quotes and escapes hide.
_FILLS_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(sorted(map(re.escape, _COPIES | _UNPACKS))) + r")(?:\.exe)?(?![\w-])", re.IGNORECASE)
_MAY_LEAVE_RE = re.compile(
    r"[$`%]|(?<![\w-])(?:" + "|".join(sorted(map(re.escape, _MOVES))) + r")(?![\w-])", re.IGNORECASE)
# The word after which an unpacker names its folder, and that word with the folder in it.
_FOLDER_AFTER = {
    **dict.fromkeys(("tar", "bsdtar"), (r"-[A-Za-z]*C|--d[a-z]*|--cd", r"-[A-Za-z]*?C(?=.)")),
    "cpio": (r"-[A-Za-z]*D|--d[a-z]*", r"-[A-Za-z]*?D(?=.)"),
    "unzip": (r"-[A-Za-z]*d", r"-[A-Za-z]*?d(?=.)"),
    **dict.fromkeys(("7z", "7za", "7zz", "7zr"), (r"(?!)", r"-o(?=.)")),
    "unar": (r"-o|-output-directory", r"(?!)"),
    "expand-archive": (r"(?i:-d[a-z]*):?", r"(?i:-d[a-z]*):(?=.)")}
_ONLY_LISTS = {
    "unzip": r"-q*[lvtpcZz]1?", **dict.fromkeys(("7z", "7za", "7zz", "7zr"), r"l|t|a|h|i|u|d"),
    "unrar": r"l[tb]*|v[tb]*|t|p", "jar": r"-?[cu][a-zA-Z0-9]*|-?t[a-z]*|--(?:create|list|update)"}
# What may run a part of the command after one that is written later.
_REORDERS_RE = re.compile(r"\b(?:for|while|until|select|function|trap|foreach)\b|(?<![\w-])[\w-]+[ \t]*\([ \t]*\)")
_REDIRECT_RE = re.compile(r"(?<![0-9])[0-9]*&?>>?[&|]?(?:[0-9-](?![\w.]))?")
_SAFE_COPY_OPTION_RE = re.compile(r"-[bfinpuvT]+")
_PS_RECURSES_RE = re.compile(r"-r[a-z]*(?::.*)?", re.IGNORECASE)
_LEADS = frozenset({"sudo", "doas", "env", "timeout", "nice", "ionice", "stdbuf", "setsid", "nohup", "time", "command",
                    "builtin", "exec", "eval", "xargs", "parallel", "busybox", "toybox", "winpty", "cmd"})
_FIRST_NAME = 0xE000  # a name that the command sets is shown as one character from here on
_NAME_LIMIT, _VALUE_LIMIT, _DEPTH_LIMIT = 256, 32, 6  # past one, a value is not known
_NAMES_RE = re.compile(f"[{chr(_FIRST_NAME)}-{chr(_FIRST_NAME + _NAME_LIMIT - 1)}]")
_USE_RE = re.compile(r"\$(?:(\w+)|\{(\w+)\})")
_USED_LATER_RE = re.compile(r"\$\{?(\w+)")
_NEW_FOLDER_RE = re.compile(r"\$\([ \t]*mktemp(?![^()]*\.\.)[ \t]+(?:-[a-z]+[ \t]+)*-[a-z]*d[^()]*\)")
_WINDOWS_NAME_RE = re.compile(r"\$\([ \t]*cygpath[ \t]+(?:-[aluwm]+[ \t]+)*([^\s()]+|\"[^\"()]*\")[ \t]*\)")
_VALUE = r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|\$\((?:[^()]|\([^()]*\))*\)|`[^`]*`|\\.|[^\s;&|()<>"'`\\])*"""
_SET_RE = re.compile(rf"(?<![\w$./{{?&%:-])([A-Za-z_]\w*)(\+?)=({_VALUE})")
_SET_OR_QUOTED_RE = re.compile(rf""""(?:[^"\\]|\\.)*"|'[^']*'|{_SET_RE.pattern}""")  # in quotes nothing is set
_PS_SET_RE = re.compile(
    r"""\$([A-Za-z_]\w*)[ \t]*(=)[ \t]*("(?:[^"`]|`.)*"|'[^']*'|[^\s;|"'(]+)[ \t]*(?=[;\r\n]|\Z)""")
_PS_CHANGES_RE = re.compile(r"\$(?:\w+:)?([A-Za-z_]\w*)[ \t]*(?:[-+*/%?]*=(?!=)|,|\+\+|--)|\$([A-Za-z_]\w*)[ \t]+in\b")
_SETTER_RE = re.compile(
    r"(?<![\w-])(?:read|unset|declare|typeset|local|export|readonly|printf[ \t]+-v|mapfile|readarray|getopts|wait|for"
    r"|select)\b"
    r"|\A[ \t({]*(?:eval|source|\.)[ \t]()"
    r"|(?i:\b(?:set|new|clear|remove)-variable\b|(?<![\w-])(?:sv|nv|iex)[ \t])()")


def _set_elsewhere(command):
    """The names that `command` may set without a `=` (`read x`, `for x in`), or None where a part of it
    may set one that is not written there (`read $x`, `eval`)."""
    names = set()
    for part in re.split(r"[;&|\n]", command):
        hit = _SETTER_RE.search(part)
        if hit and (hit.lastindex or re.match(r"[ \t]+(?:-\w+[ \t]+)*[\"']?[$`]", part[hit.end():])):
            return None
        if hit:
            names.update(re.findall(r"(?<![\w$./{-])[A-Za-z_]\w*(?![\w=./-])", part[hit.end():]))
    return names


_PAIRS = ((r"\(", r"\)"), (r"\{", r"\}"), (r"\bif\b", r"\bfi\b"), (r"\bcase\b", r"\besac\b"),
          (r"\b(?:for|while|until|select)\b", r"\bdone\b"))


class _Values:  # pylint: disable=too-few-public-methods
    """The names a command sets, each with the values it may have: UNKNOWN for one that is not read
    here, and empty where the command may use it unset."""

    def __init__(self, command, powershell, budget):
        self.names, self.values, self.reordered = {}, [], bool(_REORDERS_RE.search(command))
        elsewhere = _set_elsewhere(command)
        if elsewhere is None:
            return
        found, unset = {}, set()
        for hit in (_PS_SET_RE if powershell else _SET_OR_QUOTED_RE).finditer(command):
            if not hit[1]:  # another shell reads what single quotes hold, and has the name only if exported
                unset.update(_USED_LATER_RE.findall(hit[0][1:-1]) if hit[0][0] == "'" else ())
                continue
            name = hit[1].lower() if powershell else hit[1]
            found.setdefault(name, []).append(hit)
        for name in itertools.islice(found, _NAME_LIMIT):
            if name.upper() not in ("HOME", "USERPROFILE"):
                self.names[name] = chr(_FIRST_NAME + len(self.names))
        unset.update(self.names if re.search(r"<<-?[ \t]*[\"'\\]", command) else re.findall(r"\\\$\{?(\w+)", command))
        home_set = _sets(command, "HOME|USERPROFILE")
        changed = [(one or other).lower() for one, other in _PS_CHANGES_RE.findall(command)] if powershell else ()
        for name in self.names:
            budget.check()
            hits = found[name]
            values = {self._value(hit[3], powershell, home_set) for hit in hits}
            if powershell:
                known = changed.count(name) == len(hits)
            else:
                known = name not in elsewhere and not any(hit[2] for hit in hits) and not re.search(
                    rf"\$\{{{name}:?=", command)
                if name in unset or not _surely_set(command, hits[0]):
                    values.add("")
            self.values.append(tuple(values) if known else (_UNKNOWN,))

    def _value(self, raw, powershell, home_set):
        text = _without_quotes(self.shown(_WORKING_RE.sub(_WORKING, raw), powershell), powershell)
        text = re.sub(r"\$\((?:[^()]|\([^()]*\))*\)|`[^`]*`", _UNKNOWN, text)
        text = text if home_set else _HOME_VARIABLE_RE.sub("~", text)
        text = scope_data._ANY_VARIABLE_RE.sub(_UNKNOWN, text)  # pylint: disable=protected-access
        return _UNKNOWN if re.search(r"[\s$]", text) or home_set and text[:1] == "~" else text

    def shown(self, command, powershell):
        """`command` with each use of these names as its one character, and a path that `cygpath` or
        `mktemp` prints as that path."""
        if powershell:
            command = re.sub(r"(?i)\$LASTEXITCODE\b", "0", command)
        command = _WINDOWS_NAME_RE.sub(r"\1", _NEW_FOLDER_RE.sub(_ELSEWHERE, command))
        def one(hit):
            name = hit[1] or hit[2]
            return self.names.get(name.lower() if powershell else name, hit[0])
        return _USE_RE.sub(one, _NAMES_RE.sub(_UNKNOWN, command))

    def each(self, word):
        """What `word` may stand for."""
        level = (word,)
        for _ in range(_DEPTH_LIMIT):
            hits = [_NAMES_RE.search(one) for one in level]
            if not any(hits):
                return level
            level = tuple(dict.fromkeys(itertools.chain.from_iterable(
                [one.replace(hit[0], value) for value in self.values[ord(hit[0]) - _FIRST_NAME]] if hit else (one,)
                for one, hit in zip(level, hits))))
            if len(level) > _VALUE_LIMIT or any(len(one) > _MAX_FOLDER for one in level):
                break
        return (_NAMES_RE.sub(_UNKNOWN, word),)


def _surely_set(command, hit):
    """True when the assignment `hit` runs, in the command's own shell, before anything after it."""
    before = _SET_OR_QUOTED_RE.sub("", command[:hit.start()]).rstrip(" \t")
    after = command[hit.end():]
    if re.match(r"[ \t]+(?!#)[^\s;&|]", after) and not re.match(
            rf"(?:[ \t]+{_SET_RE.pattern})+[ \t]*(?:[;&|\n#]|\Z)", after):
        return False  # `D=x cd $D` sets it for that one command
    if re.match(r"[ \t]*(?:&(?!&)|\|(?!\|))", after) or any(
            len(re.findall(opens, before)) != len(re.findall(closes, before)) for opens, closes in _PAIRS):
        return False  # in a shell of its own, or in a branch, a loop or a function
    if before.endswith("&&"):
        return not re.search(r"[;\n]|\|\||(?<![&>])&(?![&>])", after)
    return not before or before[-1] in ";\n"


def refusal(readings, data, first, guard):
    """Why a payload whose `readings` every other rule allowed is refused, or None. `first` is the budget
    those rules began, and `guard` scope_guard.py's own names (it runs as the main program)."""
    moved, tool, command = Moved(first, guard), data["tool_name"], data["tool_input"]["command"]
    return next(filter(None, (guard["_trust_reading_refusal"](reading, command, tool, data.get("cwd"), moved)
                              for reading in readings)), None)


class Moved(scope_data.Budget):
    """`scope_data.Budget` for this reading, in what is left of the `first` one's time."""

    def __init__(self, first, guard):
        super().__init__()
        self.first, self.guard = first, guard

    def refusal(self, command, tool, as_written, reason):
        """`reason` when a copy or an unpack in `command` may fill the machine config's folder, or one
        above it, that no other rule could follow, or None. Out of time, or on any error, it is refused."""
        self.end = self.end or self.first.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        try:
            powershell = tool != "Bash"
            bare = re.sub(r"[\"'\\]", "", command)
            if not (_FILLS_RE.search(bare) or _FILLS_RE.search(command)) or not _MAY_LEAVE_RE.search(bare):
                return None
            if not powershell and as_written:
                command = scope_data.without_reads(command)
            above = _above_config(self.home, self.guard["_resolved_machine_config"]())
            # `c\d` is `cd` in Bash, and in PowerShell a path.
            for text in dict.fromkeys((command, command if powershell else re.sub(r"\\(?=[A-Za-z])", "", command))):
                values = _Values(text, powershell, self)
                if any(_may_fill(shown, powershell, above, values, self)
                       for shown in _programs_in(values.shown(text, powershell), powershell, self, False)):
                    return reason
            return None
        except _Spent:
            return ("the trust check ran out of time reading this command's folders, and a command it cannot "
                    "judge is refused; write the paths out or split it into smaller commands")
        except Exception as exc:  # pylint: disable=broad-except
            return (f"the trust check could not read this command's folders ({type(exc).__name__}), and a "
                    "command it cannot judge is refused; write the paths out")


def _above_config(home, machine):
    """The folders that hold the machine config, from the root down, as `_path_parts` joins them."""
    found = {}
    for folder in (f"{home}/.claude/crew", os.path.dirname(machine or "").replace("\\", "/").lower()):
        parts = _path_parts(folder) if folder else ()
        found.update(dict.fromkeys("/".join(parts[:count]) for count in range(1, len(parts) + 1)))
    return tuple(found)


def _is_above(path, above, home):
    """True when `path`, which holds something unknown or is under `~`, may be one of `above`."""
    path = re.sub(r"[*?]|\[[^\[\]/]*\]", _SOME, path)
    if os.name == "nt" and re.match(r"/[A-Za-z](?:/|\Z)", path):
        path = path[1] + ":" + path[2:]
    if re.match(rf"~(?:[/{_UNKNOWN}]|\Z)", path):
        path = home + path[1:]
    steps = path.split("/")  # an unknown folder may be `a/..`, so two steps up from it may lead anywhere
    lost = max((at for at, step in enumerate(steps) if _UNKNOWN in step and steps[at + 1:at + 3] == ["..", ".."]),
               default=None)
    parts = _path_parts(path if lost is None else "/".join([_UNKNOWN, *steps[lost + 3:]]))
    return any(_may_be(parts, folder) for folder in above)


def _moves_to(program, words, folder):
    """The folder a change of folder leads to, or None where only the working folder tells. A form that
    names none is home, and one that the other rules do not follow (`-`, `+1`, `~me`) is any folder."""
    if program in ("popd", "pop-location"):
        return _UNKNOWN
    plain, odd, ended = [], False, False
    for word, target in words[1:]:
        if target or word in ("&", "2", "1"):  # what a redirect leaves, which the other rules take for the folder
            odd = True
        elif word == "--" and not ended:
            ended = True
        elif word == "-" or re.fullmatch(r"[+-][0-9]+", word):
            return _UNKNOWN
        elif word[:1] == "-" and not ended:
            odd = odd or word.lower() not in ("-p", "-l", "-path", "-literalpath")
        else:
            plain.append(word)
    if not plain:
        return "~" if program in _BY_DEFAULT_HOME else None
    to = plain[0]
    if not to.strip(_UNKNOWN) or re.match(r"~[^/]", to):
        return _UNKNOWN
    if re.match(rf"[/~{_UNKNOWN}]|[A-Za-z]:", to):
        return to
    if folder is not None:
        return f"{folder}/{to}"
    return _UNKNOWN + "/" + to if odd and to.startswith("..") else None


def _copy_fills(program, words, powershell):
    """The words that a copy or a move may take for the folder it fills."""
    options = [word for word, target in words[1:] if not target and word[:1] == "-"]
    plain = [word for word, target in words[1:] if not target and word[:1] != "-"]
    if program in _SECOND_IS_WRITTEN or powershell and program in ("cp", "copy", "mv", "move"):
        named = [words[at + 1][0] for at, (word, _) in enumerate(words[:-1]) if re.fullmatch(r"(?i)-d[a-z]*:?", word)]
        named += [word.partition(":")[2] for word in options if re.match(r"(?i)-d[a-z]*:.", word)]
        filled = named or plain[1:2]
        plain_copy = program in ("cp", "copy", "copy-item", "cpi", "ci") and not any(
            map(_PS_RECURSES_RE.fullmatch, options))
    elif program == "robocopy":
        filled, plain_copy = plain[1:2], False
    else:
        into = any(re.match(r"-[A-Za-z]*t|--t", option) for option in options)
        filled = plain + [word for option in options for word in re.findall(r"-[A-Za-z]*?t(.+)", option)] \
            if into else plain[-1:] if len(plain) > 1 else []
        plain_copy = program == "cp" and all(map(_SAFE_COPY_OPTION_RE.fullmatch, options))
    if program in ("scp", "rsync"):  # `host:folder`
        filled = [word for word in filled if not re.match(rf"[^/]{{2,}}:|{_UNKNOWN}:", word)]
    # One file is no folder's content, unless it may be the config itself.
    if plain_copy and not any(base.strip(_UNKNOWN) and _may_be([base.lower()], "config.json") for base in (
            re.sub(r"[*?]", _SOME, word.rstrip("/").rsplit("/", 1)[-1]) for word in plain)):
        return []
    return filled


def _unpack_fills(program, words):
    """The words that an unpacker may take for the folder it fills: the working one where it names none."""
    given = [word for word, target in words[1:] if not target]
    if program in ("tar", "bsdtar"):
        unpacks = any(_extracts((word, False)) for word in given)
    elif program in ("cpio", "pax"):
        unpacks = any(re.match(r"-[A-Za-z]*i|--e" if program == "cpio" else r"-[A-Za-z]*r", word) for word in given)
    else:
        unpacks = not any(re.fullmatch(_ONLY_LISTS.get(program, r"(?!)"), word)
                          for word in (given if program == "unzip" else given[:1]))
    if not unpacks:
        return []
    after, attached = _FOLDER_AFTER.get(program, (r"(?!)", r"(?!)"))
    filled = [given[at + 1] for at, word in enumerate(given[:-1]) if re.fullmatch(after, word)]
    filled += [word[hit.end():] for word in given for hit in [re.match(attached, word)] if hit]
    if program in ("tar", "bsdtar") and given and re.match(r"[A-Za-z]*C", given[0]):  # `tar xfC a.tar folder`
        filled += given[1:]
    plain = [word for word in given if word[:1] != "-"]
    if program == "expand-archive" and not filled:
        filled = plain[1:2]
    return filled + plain[1:] if program == "unrar" else filled or ["."]


def _stage_fills(program, words, powershell):
    """The folders that one stage may fill, as it names them."""
    if program in _LEADS or not program or _UNKNOWN in program:  # `timeout 5 cp -r a b`
        at = next((at for at, (word, target) in enumerate(words)
                   if not target and _program(word) in _COPIES | _UNPACKS), None)
        if at is None:
            return []
        program, words = _program(words[at][0]), words[at:]
    if program in _UNPACKS:
        return _unpack_fills(program, words)
    return _copy_fills(program, words, powershell) if program in _COPIES else []


def _may_fill(text, powershell, above, values, budget):
    """True when a stage of `text` may fill a folder that holds the machine config, and only a change
    of folder or a value that the other rules do not know leads there."""
    text = _REDIRECT_RE.sub(lambda hit: " " if hit[0][-1] not in ">|&" else " > ", text)
    folders, before, fills = {}, (None,), []  # `before`: the folders the last change may have led to
    for stage in re.split(r"[;&|\n(){}]", text):
        budget.check()
        program, words = _stage_words(stage)
        if program in _MOVES:
            before = _after_move(program, words, before, values)
            folders.update((folder, True) for folder in before if folder is not None and (
                _UNKNOWN in folder or _is_above(folder, above, budget.home)))
            continue
        for name in values.each(program) if _NAMES_RE.search(program) else (program,):
            for named in dict.fromkeys(_stage_fills(name, words, powershell)):
                # A function or a loop may copy after a change of folder that is written later.
                fills.append((named, folders if values.reordered else tuple(folders)))
    for named, starts in fills:
        for word in filter(None, values.each(named)):  # an empty one is no folder
            rooted = re.match(rf"[/~{_UNKNOWN}]|[A-Za-z]:", word)
            for start in ("",) if rooted else starts:
                budget.check()
                path = f"{start}/{word}" if start else word
                if (start or path != named or _UNKNOWN in word) and _is_above(path, above, budget.home):
                    return True
    return False


def _after_move(program, words, before, values):
    """The folders that a change of folder may lead to from one of `before`."""
    after = tuple(dict.fromkeys(
        _moves_to(program, [(one, target) for one, (_, target) in zip(given, words)], folder)
        for given in _each_reading(words, values) for folder in before))
    if any(len(folder or "") > _MAX_FOLDER for folder in after):
        raise _Spent
    return after if len(after) <= _VALUE_LIMIT else (_UNKNOWN,)


def _each_reading(words, values):
    """The words of a change of folder, once for each value of the first that holds a name."""
    given = [word for word, _ in words]
    at = next((at for at, word in enumerate(given) if _NAMES_RE.search(word)), None)
    if at is None:
        return (given,)
    rest = [_NAMES_RE.sub(_UNKNOWN, word) for word in given[at + 1:]]
    return [[*given[:at], one or _UNKNOWN, *rest] for one in values.each(given[at])]
