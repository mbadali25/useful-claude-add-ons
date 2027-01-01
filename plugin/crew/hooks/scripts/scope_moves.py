"""The last reading of scope_guard.py's trust rules (CLDDEV-324): a copy or an unpack whose folder the
other rules cannot follow. `cd -P`, `cd --`, `cd >x` and `cd $E` with nothing in `E` all end at home, and
`$SYSTEMDRIVE/Users` is a folder above it, so what is copied or unpacked there may hold the machine config.

It is asked last, only about a command that every other rule allowed, and what it finds can only refuse.
Nothing here may be moved into those rules' own code, for the reason scope_spelled.py gives.

JUDGEMENT: a program is judged by the folders it may fill, not by each word it is given, and a plain file
copy (`cp a b`) fills none. A change of folder counts for all that comes after it: a later one may fail,
or stand in a subshell. A name that the command itself sets stands for the values it is given (`_Values`),
since `D=$(mktemp -d); tar -xC "$D"` is ordinary; every other name may be anything, or empty.

A command is read twice, and either reading may refuse: once as the other rules read it, with its quotes
dropped, since shell text may stand in them, and once as the shell splits it (`_marked`), where a comment
is dropped, and a separator that is quoted or escaped ends no word. In both, what a substitution runs is
read where it stands, in the folder of the command around it (`_inlined`).

It is a best-effort check of a command's text, not a sandbox: README.md lists what stays open.
"""
import fnmatch
import itertools
import math
import os
import posixpath
import re
import time

import scope_data
import scope_folder
import scope_spelled
from scope_data import (  # pylint: disable=protected-access
    _ELSEWHERE, _MAX_FOLDER, _MOVES_TO, _SECOND_IS_WRITTEN, _UNKNOWN, _WORKING, _HOME_VARIABLE_RE,
    _Spent, _extracts, _path_parts, _sets, _stage_words, _without_quotes)
from scope_spelled import (  # pylint: disable=protected-access
    _LAST_IS_WRITTEN, _REMOVES, _RUNS_ANOTHER, _SOME, _may_be, _program, _programs_in)

_MOVES = _MOVES_TO | {"popd", "pop-location"}
_BY_DEFAULT_HOME = frozenset({"cd", "pushd", "chdir", "sl", "set-location"})
_COPIES = _LAST_IS_WRITTEN | _SECOND_IS_WRITTEN | {"robocopy"}
_UNPACKS = frozenset({
    "tar", "bsdtar", "unzip", "7z", "7za", "7zz", "7zr", "unrar", "unar", "cpio", "pax", "jar", "expand-archive"})
# Nothing is judged without one of these names, in any spelling that only quotes and escapes hide.
_FILLS_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(sorted(map(re.escape, _COPIES | _UNPACKS))) + r")(?:\.exe)?(?![\w-])", re.IGNORECASE)
_MAY_LEAVE_RE = re.compile(
    r"[$`%]|::|~[^/\s]|(?<![\w-])(?:" + "|".join(sorted(map(re.escape, _MOVES))) + r")(?![\w-])", re.IGNORECASE)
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
_SAFE_COPY_OPTION_RE = re.compile(r"-[bfinpuvT]+|-[bfinpuv]*t.*|--target-directory(?:=.*)?")
# Steps joined by `&&` alone, in one shell: each runs only where the one before it worked.
_CHAIN_RE = re.compile(r"""(?!.*(?<!&)&(?!&))[^;|\n(){}'\"`$\\#]*""")
_PS_RECURSES_RE = re.compile(r"-r[a-z]*(?::.*)?", re.IGNORECASE)
# The options of a copy after which no value stands, so what follows one is an operand.
_NO_VALUE_RE = re.compile(r"-[abdhnpruvxz]*|--(?:recursive|archive|force|verbose|delete[a-z-]*)")
_PS_SWITCH_RE = re.compile(r"/[A-Za-z-]+(?::.*)?")  # `robocopy a b /E`
_RENAMES = frozenset({"mv", "move", "move-item", "mi"})
_LEADS = _RUNS_ANOTHER | {"find", "fd", "watch", "flock", "strace", "pwsh", "powershell", "start", "start-process"}
_FIRST_NAME = 0xE000  # a name that the command sets is shown as one character from here on
_NAME_LIMIT, _VALUE_LIMIT, _DEPTH_LIMIT = 256, 32, 6  # past one, a value is not known
_NAMES_RE = re.compile(f"[{chr(_FIRST_NAME)}-{chr(_FIRST_NAME + _NAME_LIMIT - 1)}]")
_USE_RE = re.compile(r"\$(?:(\w+)|\{(\w+)\})")
_SEPARATES = frozenset(" \t\r\n;&|<>(){},=#")
# Read whole by `_marked`: a braced name, and in PowerShell a property or a static member, whose value is not known.
_BRACED_RE = re.compile(r"\$\{[^{}]*\}")
_PS_MEMBER_RE = re.compile(rf"(?:\$(?:\w+:)?\w+|{_NAMES_RE.pattern})(?:\.\w+)+|\[[\w.]+\]::\w+")
_PS_AFTER_GROUP_RE = re.compile(r"(?:\.\w+|\[[^\[\]\s]*\])*")
_ANSI_RE = re.compile(r"'(?:[^'\\]|\\[\s\S])*'")
_JOINED_RE = re.compile(  # `(Join-Path a b)`, where both are plain words
    r"""\([ \t]*Join-Path[ \t]+(?:-Path[ \t]+)?("[^"]*"|'[^']*'|[^\s()"',-][^\s()"',]*)[ \t]+(?:-ChildPath[ \t]+)?"""
    r"""("[^"]*"|'[^']*'|[^\s()"',-][^\s()"',]*)[ \t]*\)""", re.IGNORECASE)
_GROUPS_RE = re.compile(r"[;&|\n()]|(?<![^\s;&|()])[{}](?![^\s;&|()<>])")  # `{ cd; }`, and not `a/{x,y}` or `{}`
_ACCOUNT_RE = re.compile(rf"\A~(?![/{_UNKNOWN}]|\Z)[^/]*")  # `~me` and `~-`
_WORD_RE = re.compile(r"[^\s;&|<>()]+")
# A quoted path with a space in it, no part of which can be home, an option or a hidden folder.
_SPACED_RE = re.compile(r"""(["'])((?:/|[A-Za-z]:[\\/])[\w./\\-]*(?: \w[\w./\\-]*)+)\1""")
# The working folder, in each way that a shell prints it, and what may leave it.
_HERE_RE = re.compile(
    r"\$\([ \t]*(?:pwd(?:[ \t]+-[LPW])?|git[ \t]+rev-parse[ \t]+--show-toplevel)[ \t]*\)|`pwd(?:[ \t]+-[LPW])?`"
    r"|\$PWD\b|\$\{PWD\}")
_PS_HERE_RE = re.compile(
    rf"(?:\$?\([ \t]*(?:pwd|gl|get-location)[ \t]*\)|{_HERE_RE.pattern})(?:\.(?:Provider)?Path\b)?", re.IGNORECASE)
_LEAVES_RE = re.compile(r"(?<![\w-])(?:" + "|".join(sorted(map(re.escape, _MOVES))) + r")(?![\w-])", re.IGNORECASE)
_IN, _OUT = "\ue1f0", "\ue1f1"  # around what a substitution runs, each as a stage of its own
_INLINE_RE = re.compile(r"\\?\$\(|\\?`|[();\n]|(?<!>)\||(?<![<>])&(?!>)|\bcase[ \t]+\S+[ \t]+in\b|\besac\b")
_PS_INLINE_RE = re.compile(r"\$\(|[();\n|]|(?<![<>])&(?!>)")
# A `,` or a `=` in the value of an option ends no word.
_OPTION_VALUE_RE = re.compile(r"(?<!\S)(-[^\s;&|<>()]+[ \t]+(?!-)[^\s=;&|<>()]+)=")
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
        self.budget, self.chained = budget, bool(_CHAIN_RE.fullmatch(command))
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
        left = _LEAVES_RE.search(command)
        left = left.start() if left else len(command)
        for name in self.names:
            budget.check()
            hits = found[name]
            values = {value for hit in hits for value in self._value(
                hit[3], powershell, home_set, hit.start() > left)}
            if powershell:
                known = changed.count(name) == len(hits)
            else:
                known = name not in elsewhere and not any(hit[2] for hit in hits) and not re.search(
                    rf"\$\{{{name}:?=", command)
                if name in unset or not _surely_set(command, hits[0]):
                    values.add("")
            self.values.append(tuple(values) if known else (_UNKNOWN,))

    def _value(self, raw, powershell, home_set, moved):
        spaced = _SPACED_RE.fullmatch(raw)
        if spaced and ".." not in raw and (powershell or "\\" not in raw):  # one word in quotes, and several without
            path = spaced[2].replace("\\", "/")
            return (path.replace(" ", _SOME), *path.split(" "))
        text = _without_quotes(self.shown(
            (_PS_HERE_RE if powershell else _HERE_RE).sub("." if moved else _WORKING, raw), powershell), powershell)
        text = re.sub(r"\$\((?:[^()]|\([^()]*\))*\)|`[^`]*`", _UNKNOWN, text)
        text = text if home_set else _HOME_VARIABLE_RE.sub("~", text)
        text = scope_data._ANY_VARIABLE_RE.sub(_UNKNOWN, text)  # pylint: disable=protected-access
        return (_UNKNOWN if re.search(r"[\s$]", text) or home_set and text[:1] == "~" else text,)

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
    reason = next(filter(None, (guard["_trust_reading_refusal"](reading, command, tool, data.get("cwd"), moved)
                                for reading in readings)), None)
    reason = reason or given_refusal(readings, data, first, guard) or listed_refusal(readings, data, first, guard)
    reason = reason or fetched_refusal(readings, data, first, guard)
    reason = reason or reach_refusal(data, first, guard)
    # Not on the text `reach_refusal` writes out: its own reading of the command is the one that counts.
    reason = reason or (None if data.get("derived") else scope_folder.refusal(data, guard))
    return reason or edit_refusal(readings, data, first, guard)


# What sed runs itself (CLDDEV-339): its `e` flag and `e` command hand the text it is editing to a shell.
_HIDES_RE = re.compile(r"[\\`]\r?\n|[\"'\\`^]")
_RUN_LIMIT = 200  # past it, the replacements of one command are not judged
_DELIMITER_RE = re.compile(r"s([!-/:-@\[\]^`{-~])")
_STARTS_RE = re.compile(r"(?:^|[^A-Za-z]|-[A-Za-z]*|[IM])s\Z")  # after an address or an option
_RUN_FLAG_RE = re.compile(r"[ \t]*[gpiImM0-9]*e[gpiImMe0-9]*(?=[\s;}#'\"\\w)&|<>`$]|\Z)")
_RUN_COMMAND_RE = re.compile(  # not the name in `type(e)`, `x.e` or `a[e]`
    r"(?:(?<![A-Za-z_-])(?<!\w[(\[.])|(?<=[^\w\s][IM])|(?<![\w-])-[A-Za-z]*e)e(?=[\s;}#'\"\\)&|<>`$]|\Z)")
# The `e` command with its own command written against it, and not a shell word that starts with `e`.
_GLUED_RE = re.compile(
    r"(?:\A|['\";{\n])[\d,$! \t]*(?:/[^/\n]*/[IM]*[! \t]*)?"
    r"e(?!(?:cho|xit|xport|val|xec|lse|lif|sac|nv|grep|xpr)\b)([A-Za-z./~$][^'\"\n]*[ \t][^'\"\n]*)")
# A letter, a digit, `_` or a blank as the delimiter: only at the start of a quoted script or of a command
# in it, or prose reads as one.
_WORDY_RE = re.compile(
    r"['\";{][\d,$! ]*s([A-Za-z0-9_ \t])(?:\\.|(?!\1)[^'\"\\])*\1((?:\\.|(?!\1)[^'\"\\])*)\1([gpiImMe0-9]*)"
    r"(?=['\";}\n]|[ \t]*w)")


def sed_refusal(data, first, guard):
    """Why a command that every other rule allowed is refused for what its sed would run, or None. Where
    sed may run the text it edits, every replacement is judged as a Bash command of its own, and so are all
    of them joined, since a later step runs what an earlier one wrote. Past the time limit, past
    `_RUN_LIMIT`, or on any error, it is refused."""
    command = data["tool_input"]["command"]
    try:
        if "sed" not in _HIDES_RE.sub("", command).lower():
            return None
        first.end = first.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        # In double quotes, and in none, the shell leaves sed one backslash of two.
        texts = [text for given in guard["_joined"](command) for text in (given, given.replace("\\\\", "\\"))]
        ran = {}
        for text in dict.fromkeys(one for text in texts for one in (text, re.sub(r"[\"']", "", text))):
            written, runs = _replacements(text, first)
            written = written if runs else []
            glued = _GLUED_RE.findall(text)
            moves = "\n".join(part[hit.start():] for part in re.split(r"[;&|\n()]", text)
                              for hit in [_LEAVES_RE.search(part)] if hit)
            for one in filter(str.strip, (*glued, *written, "".join(written), "".join(reversed(written)))):
                ran.update({one: None, f"{moves}\n{one}" if moves else one: None})
            if len(ran) > _RUN_LIMIT:
                return ("this command has more sed replacements than the trust check judges, and a command it "
                        "cannot judge is refused; split it into smaller commands")
        for one in ran:
            first.check()
            reason = guard["trust_refusal"]({**data, "tool_name": "Bash", "tool_input": {"command": one}}, first)
            if reason:
                return reason
        return None
    except _Spent:
        return ("the trust check ran out of time reading what sed would run, and a command it cannot judge is "
                "refused; split it into smaller commands")
    except Exception as exc:  # pylint: disable=broad-except
        return (f"the trust check could not read what sed would run ({type(exc).__name__}), and a command it "
                "cannot judge is refused; run that command by itself")


def _replacements(text, budget):
    """What each substitution that `text` may hold writes, whatever its delimiter, and whether sed may run it."""
    found, runs = [], bool(_RUN_COMMAND_RE.search(text))
    for hit in _WORDY_RE.finditer(text):
        found.append(_as_run(hit[2], hit[1]))
        runs = runs or "e" in hit[3]
    for delimiter in dict.fromkeys(_DELIMITER_RE.findall(text)):
        budget.check()
        cuts = [hit.start() for hit in re.finditer(rf"\\[\s\S]|{re.escape(delimiter)}", text) if hit[0] == delimiter]
        pieces = [text[start + 1:end] for start, end in zip((-1, *cuts), (*cuts, len(text)))]
        for at, piece in enumerate(pieces[:-3]):
            if piece[-1:] != "s" or not _STARTS_RE.search(piece):
                continue
            pattern = ""
            for end in range(at + 1, min(at + 9, len(pieces) - 2)):
                pattern += pieces[end]
                found.append(_as_run(pieces[end + 1], delimiter))
                runs = runs or bool(_RUN_FLAG_RE.match(pieces[end + 2]))
                if not re.search(r"\[[^\]]*\Z", pattern):  # a delimiter in brackets may not end the pattern
                    break
    return list(dict.fromkeys(found)), runs


def _as_run(piece, delimiter):
    """The replacement `piece` as sed writes it, with a value not known for the text it matched."""
    def one(hit):
        code = hit[1]
        if code == delimiter:
            return code
        if code is None or code.isdigit():
            return "${_M}"
        if len(code) > 1:
            return chr(int(code[1:], {"x": 16, "o": 8, "d": 10}[code[0]]) & 255)
        return {"n": "\n", "t": "\t", **dict.fromkeys("LUElu", "")}.get(code, code)

    return re.sub(
        rf"\\({re.escape(delimiter)}|x[0-9A-Fa-f]{{1,2}}|o[0-7]{{1,3}}|d[0-9]{{1,3}}|[\s\S])|&", one, piece)


# A pipeline into `xargs` or `parallel` (CLDDEV-340): it is read as the copy, the unpack or the removal that
# they run, and what the words before it add is judged by the rules above, in the place where it stands.
_GIVEN_RE = re.compile(r"(?<![\w.-])g?(?:xargs|parallel)(?:\.exe)?(?![\w-])", re.IGNORECASE)
_CUT_RE = re.compile(r"(\|\||&&|\|&?|(?<![<>])&(?!>)|[;\n()]|(?<![^\s;&|()])[{}](?![^\s;&|()<>]))")
_BLOCK_RE = re.compile(
    r"[ \t]*(?:(?:do|then|else|elif|!|time)[ \t]+)*"
    r"(?:(for|while|until|select|if|case)(?=\s)|(done|fi|esac)(?![\w-]))")
_CLOSED_BY = {
    **dict.fromkeys(("for", "while", "until", "select"), "done"), "if": "fi", "case": "esac", "(": ")", "{": "}"}
_HERE_STRING_RE = re.compile(r"<<<[ \t]*([^\s<>;&|()]+)")
_TARGET_RE = re.compile(r"(?:(?<![0-9])[0-9]+)?&?(?:>>?|<)[&|]?[ \t]*[^\s<>]+")
_MARKER_RE = re.compile(r"-[0oprtx]*(?:[IJ](.*)|i(.*))|--r[a-z]*(?:=(.*))?", re.DOTALL)
_VALUE_NEXT_RE = re.compile(r"-[0oprtx]*[adELnPRsS]|--(?:a|d|max-[apc]|pr)[a-z-]*")
_UNDOES_MARKER_RE = re.compile(r"-[0oprtx]*[nLl].*|--max-[al].*")
_SHELLS_RE = re.compile(r"(?:ba|da|z|k|a)?sh|eval|pwsh|powershell|cmd")
_FED, _PLACE = "\ue1f2", "\ue1f3"  # a word that is read from the pipe, and `{}`
_ALL_GIVEN = ("$@", "$*")
# What `printf`, `echo -e` or a PowerShell text writes for an escape: a hex, a Unicode or an octal code, or a letter.
_WRITES_RE = re.compile(
    r"[\\`]+(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|0?([0-7]{1,3})|[abcefnrtv])")
_PARALLEL_RE = re.compile(r"(?<![\w.-])parallel(?![\w-])", re.IGNORECASE)
_PARALLEL_MARKERS = (_PLACE, "{1}", "{2}", "{.}", "{/}", "{//}", "{/.}")
_QUOTED_RE = re.compile(r"\"[^\"]*\"|'[^']*'")
_MARKER_LIMIT = 16  # markers that one command may name
_GIVEN_LIMIT = 20_000  # characters that the pipelines of one reading may add


def given_refusal(readings, data, first, guard):
    """Why a command that every other rule allowed is refused for what `xargs` or `parallel` would run with
    the words it reads, or None. Past the time limit or `_GIVEN_LIMIT`, or on any error, it is refused."""
    try:
        if not _GIVEN_RE.search(_HIDES_RE.sub("", data["tool_input"]["command"])):
            return None
        first.end = first.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        tool, judged = data["tool_name"], {}
        for reading in readings:
            reading = guard["_without_message_arguments"](reading, tool)
            reading = re.sub(f"[{_FED}{_PLACE}]", "_", reading).replace("{}", _PLACE)
            reading = (_HERE_RE if tool == "Bash" else _PS_HERE_RE).sub(".", reading)
            texts = [(_as_split(reading, powershell, first), False) for powershell in (
                (False,) if tool == "Bash" else (False, True))]
            spaced = re.sub(r"[\"'\\]", " ", reading)
            if guard["_RESHELL_RE"].search(spaced) or _PARALLEL_RE.search(spaced):  # `parallel` runs a text too
                texts.append((re.sub(r"[\"']", "", reading), True))
            for text, bare in texts:
                steps = bare and any(re.search(r"[;&\n]", hit[0]) for hit in _QUOTED_RE.finditer(reading))
                shown = _Pipes(first, bare, steps).shown(text)
                if shown:
                    judged[shown.replace(_SOME, "_").replace(_PLACE, "{}")] = None
        return _judged_again(judged, data, first, guard)
    except _Spent:
        return ("the trust check ran out of time reading what this command pipes to xargs, and a command it "
                "cannot judge is refused; write the paths out or split it into smaller commands")
    except Exception as exc:  # pylint: disable=broad-except
        return (f"the trust check could not read what this command pipes to xargs ({type(exc).__name__}), and a "
                "command it cannot judge is refused; write the paths out")


def _judged_again(texts, data, first, guard):
    """Why one of `texts`, which show what a command does, is refused by the rules above, or None."""
    tool = data["tool_name"]
    # The rules read the whole text again, which may take as long as all that came before.
    latest = first.end - scope_data._READING_SECONDS / 2  # pylint: disable=protected-access
    for shown in texts:
        if time.monotonic() > latest:
            raise _Spent
        reason = guard["_machine_config_refusal"](shown, None, tool, data.get("cwd"))
        for rule in (first, scope_spelled.Added(first, guard), Moved(first, guard)):
            reason = reason or rule.refusal(shown, tool, False, guard["_AUTO_REFUSAL"])
        if reason:
            return reason
    return None


class _Pipes:  # pylint: disable=too-many-instance-attributes
    """One pass over a command's text, which keeps the words that each pipeline has shown so far. What a
    program prints is not worked out: every word before `xargs` in its pipeline may be one that it reads. A
    group, a loop or a branch counts whole, and what stands in one may read the pipe that leads to it.
    `bare` text has lost its quotes, so the text of an inner shell shows, and its `;` ends no command. With
    `steps`, a quoted text held more than one command, and `parallel` puts a word after the last of them."""

    def __init__(self, budget, bare, steps=False):
        self.budget, self.bare, self.steps = budget, bare, steps
        self.words, self.start = [], 0  # every word so far, and the first that this pipeline may read
        self.base = None  # the first word that every pipeline of this group may read, where a pipe leads to it
        self.joined = False  # the last separator was a pipe
        self.held = ""  # the start of a stage that a substitution interrupts
        self.frames, self.opened = [], dict.fromkeys(_CLOSED_BY.values(), 0)
        self.carried = ((), ())  # the markers that an inner shell's text may still hold, and their words
        self.appends = False  # what `parallel` runs may go on in a later stage, with a word after it
        self.size = 0

    def shown(self, text):
        """`text` with, after each stage that `xargs` runs, a command for each folder a word it reads may
        name, or None where that adds none."""
        pieces, out = _CUT_RE.split(text), []
        for at in range(0, len(pieces), 2):
            self.budget.check()
            token = pieces[at + 1] if at + 1 < len(pieces) else ""
            added = self._stage(pieces[at], token)
            out.append("\n".join([pieces[at], *added, ""]) if added else pieces[at])
            out.append(token)
            self._separate(token)
        return "".join(out) if self.size else None

    def _grow(self, size):
        """Asked before each command is made, so that none is made past the time or the size limit."""
        self.budget.check()
        self.size += size
        if self.size > _GIVEN_LIMIT:
            raise _Spent

    def _separate(self, token):
        if token in ("(", "{"):
            self._open(token)
        elif token in (")", "}"):
            self._close(token)
        elif token in ("|", "|&"):
            self.joined = True
        elif token and not (token in "\n&" and self.joined):  # `| & xargs` in PowerShell
            self.joined = False
            self.start = len(self.words) if self.base is None else self.base

    def _open(self, name):
        self.frames.append((_CLOSED_BY[name], self.start, self.base, self.joined, self.held, len(self.words)))
        self.opened[_CLOSED_BY[name]] += 1
        reads = self.joined or self.base is not None or self.held[-1:] == ">"
        self.start = self.start if reads else len(self.words)
        self.base, self.held, self.joined = self.start if reads else None, "", False

    def _close(self, name):
        if not self.opened[name] or name == ")" and self.frames[-1][0] == "esac":  # `a)` of a `case`
            return
        closed = None
        while closed != name:
            closed, self.start, self.base, self.joined, held, count = self.frames.pop()
            self.opened[closed] -= 1
        # `xargs $(which cp) -r` goes on after the substitution, with what it holds.
        inner = self.words[count:][-1:] if held[-1:] == "$" else []
        self.held = held and f"{held[:-1]} {inner[0] if inner else 'x'} "

    def _stage(self, piece, token):
        block = _BLOCK_RE.match(piece)
        if block and block[2]:
            self._close(block[2])
        elif block:
            self._open(block[1])
        piece, self.held = self.held + piece, ""
        if token == "(" and piece[-1:] in ("<", ">", "$"):
            self.held = piece
            self.words += _plain_words(piece) if piece[-1] == ">" else ()  # `echo a > >(xargs cp b)`
            return ()
        if not piece.strip():
            return ()
        runs = self._runs(piece)
        self.joined = False
        words = _plain_words(piece)
        self.words += words[1:] if words[:1] in (["echo"], ["printf"]) else words
        return runs

    def _runs(self, piece):
        """The commands that show what the stage `piece` does with each word that it may read."""
        named = _GIVEN_RE.search(re.sub(r"[\"'\\`]", "", piece))
        markers, given = self.carried
        if not named and not self.appends and not (self.joined and "$" in piece) and not any(
                marker in piece for marker in markers):
            return ()
        lead = scope_data._STAGE_LEAD_RE.match(piece)  # pylint: disable=protected-access
        text = _TARGET_RE.sub(" ", _HERE_STRING_RE.sub(" ", piece[lead.end():])).split("`")
        text[1::2] = [part.split()[-1] if part.strip() else "x" for part in text[1::2]]  # `which cp` gives cp
        words = re.sub(r"[\"'\\]", "", "".join(text)).split()
        at = next((at for at, word in enumerate(words) if _GIVEN_RE.fullmatch(word.rsplit("/", 1)[-1])), None)
        if at and _program(words[0]) not in _LEADS and words[0][0] not in "$-" and words[0] != ".":
            at = None  # the name only stands in a text (`echo 12 parallel workers`)
        if at is None and self.joined and words and words[0][0] == "$":
            at = 0  # a program held in a variable
        if at is None:
            fills = words and _program(words[0]) in _LEADS | _COPIES | _UNPACKS | _REMOVES
            # The word after `"$@"` may be the inner shell's own name (`sh -c '..' _`).
            runs = [_with_marker(words[:count], markers) for count in (
                len(words), len(words) - (markers == _ALL_GIVEN))] if fills else []
        else:
            given = self.words[self.start:]
            for one in _HERE_STRING_RE.findall(piece):
                given += _plain_words(one)
            runs, markers = _given_forms(words[at:])
            programs = [_program(word) for word in words[at:]] if self.bare else []
            if any(map(_PARALLEL_RE.fullmatch, programs)):
                self.carried, self.appends = ((*markers, *_PARALLEL_MARKERS), given), self.steps
            elif any(map(_SHELLS_RE.fullmatch, programs)):
                self.carried = (markers or _ALL_GIVEN, given)
        return list(dict.fromkeys(itertools.chain.from_iterable(_done_with(form, given, self._grow) for form in runs)))


def _written(hit):
    code = next((int(part, base) for part, base in zip(hit.groups(), (16, 16, 16, 8)) if part), 0)
    return chr(code) if 32 < code < 0x110000 else " "


def _plain_words(text):
    """The words of `text`, and those that it holds once its escapes are written."""
    decoded = _WRITES_RE.sub(_written, text)
    return _split_plain(text) + (_split_plain(decoded) if decoded != text else [])


def _split_plain(text):
    return re.sub(rf"[{_SOME},=<>#]", " ", re.sub(r"\$(?=[\"'])|[\"'`]", "", text)).split()


def _with_marker(words, markers):
    """`words` with FED for each marker, twice for a whole word, which an inner shell may split."""
    shown = []
    for word in words:
        whole = word in markers
        for marker in markers:
            word = word.replace(marker, _FED)
        shown += [word, word] if whole else [word]
    return shown


def _given_forms(words):
    """The forms of the command that the stage `words`, which starts with `xargs`, may run, with FED for what
    it reads, and the markers that it names: FED stands for the marker, or after the words, or either."""
    parallel, at, markers, undone = "parallel" in words[0].lower(), 1, (), False
    while at < len(words) and words[at][:1] == "-":
        hit = _MARKER_RE.fullmatch(words[at])
        if hit:
            named = hit[1] or hit[2] or hit[3]
            if hit[1] == "":
                at += 1
                named = words[at] if at < len(words) else ""
            markers, undone = (named or _PLACE,), False
        else:
            undone = undone or bool(_UNDOES_MARKER_RE.fullmatch(words[at]))
            at += bool(_VALUE_NEXT_RE.fullmatch(words[at]))
        at += 1
    rest = words[at:]
    if parallel:
        markers = (*markers, *dict.fromkeys(re.findall(
            rf"{_PLACE}|[{_SOME}{{][\w./#+-]{{1,8}}[{_SOME}}}]", " ".join(rest))))
        if len(markers) > _MARKER_LIMIT:
            raise _Spent
    elif rest and _program(rest[0]) not in _LEADS | _COPIES | _UNPACKS | _REMOVES and rest[0][0] not in "$-0123456789":
        return [], markers  # it runs a program that fills no folder (`xargs grep cp`)
    used = any(marker in word for marker in markers for word in rest)
    forms = [["xargs", *_with_marker(rest, markers)]] if used else []
    if not used or undone:
        forms.append(["xargs", *rest])
    return forms, markers


def _done_with(form, given, grow):
    """What the command `form` does with each word of `given`, as one command for each. `grow` is told the
    size of each before it is made."""
    words = [part for word in form for part in re.split("[,=]", word) if part]
    at = next((at for at, word in enumerate(words) if _program(word) in _COPIES | _UNPACKS | _REMOVES), None)
    if at is None:
        return
    words = own = words[at:]
    if _FED not in "".join(words):
        words = [*words, *([_FED] if len(words) > 1 else []), *given, _FED]
    for verb, folders in _changed(words, own):
        for folder in dict.fromkeys(folders):
            size, fed = len(verb) + len(folder), folder.count(_FED)
            for word in dict.fromkeys(given) if fed else ():
                if word[0] != "-" or folder != _FED:
                    grow(size + fed * len(word))
                    yield f"{verb} {folder.replace(_FED, word)}"
            if not fed and folder not in own and folder[:1] != "-":
                grow(size)
                yield f"{verb} {folder}"


def _changed(words, own):
    """The folders that the copy, the unpack or the removal `words` fills, and what it takes away, each with a
    plain command that does the same to one. Only a `-t` among its `own` words names the one folder it fills."""
    program, into = _program(words[0]), None
    for at, word in enumerate(own if program in ("cp", "mv", "ln", "install") else ()):
        hit = re.fullmatch(r"-[A-RT-Za-su-z]*t(.*)|--target-directory", word)
        if hit:
            into = hit[1] or "".join(own[at + 1:at + 2])
    pairs = [(word, False) for word in words]
    taken = []
    if program in _REMOVES:
        filled, taken = (), words[1:]
    elif program in _UNPACKS:
        filled = _unpack_fills(program, pairs)
    else:
        filled = [into] if into else _copy_fills(
            program, [*pairs[:1], ("-r", False), *pairs[1:]], False)
        taken = words[1:] if program in _RENAMES else []
    single = program == "cp" and all(_SAFE_COPY_OPTION_RE.fullmatch(word) for word in words if word[:1] == "-")
    return ("cp x" if single else "cp -r x", filled), ("rm -r", taken)


# Brace lists (CLDDEV-342): each folder that a word of a list may name is judged by the rules above, as a plain
# command beside the one that holds the list.
_VALUE_BRACES_RE = re.compile(r"\$\{[^{}]*\}")
_LIST_PART_RE = re.compile(r"\$\{[^{}]*\}|[{},]|[^{},$]+|\$")
_LIST_CUT_RE = re.compile(r",|\.\.")
_LETTERS_RE = re.compile(r"([A-Za-z])\.\.([A-Za-z])(?:\.\.-?[0-9]+)?")
_NUMBERS_RE = re.compile(r"(-?[0-9]+)\.\.(-?[0-9]+)(?:\.\.-?[0-9]+)?")
_NAMED_OUTPUT_RE = re.compile(r"\{\w+\}(?=[<>])")  # `{fd}>file`
_FROM_COMMAND_RE = re.compile(r"[<>]\(")
_ONE_VALUE_RE = re.compile(r"\$(?:(?!_M\b)\w+|\{(?!_M\b)\w+\})")  # `${_M}` stands for a list past the limit
_LISTED_LIMIT = 1024  # words that one word may give; past it, it is a value not known
# After any other program, the name of a copy, an unpack or a removal may be what it runs (`coproc cp`).
_RUNS_NONE = scope_data._ONLY_READS | {"git", "gh", "npm", "awk", "mkdir"}  # pylint: disable=protected-access
_QUOTED_TEXT_RE = re.compile(r"""\\[\s\S]|'([^']*)(?:'|\Z)|"((?:[^"\\]|\\[\s\S])*)(?:"|\\?\Z)""")


def listed_refusal(readings, data, first, guard):
    """Why a command that every other rule allowed is refused for a folder that a brace list names, or None.
    Past the time limit or `_GIVEN_LIMIT`, or on any error, it is refused."""
    try:
        command = _VALUE_BRACES_RE.sub("_", data["tool_input"]["command"])
        if not _LIST_CUT_RE.search(command.partition("{")[2]):
            return None
        first.end = first.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        judged, piped = {}, {}
        for reading in readings:
            reading = guard["_without_message_arguments"](reading, data["tool_name"])
            reading = _NEW_FOLDER_RE.sub(_ELSEWHERE, _HERE_RE.sub(".", reading))
            texts = [_as_split(reading, False, first)]
            spaced = re.sub(r"[\"'\\]", " ", reading)
            if _PARALLEL_RE.search(spaced) or guard["_RESHELL_RE"].search(spaced):
                # The words after a quoted text are not its own (`sh -c 'cp a b' c`), but it may hold quotes too.
                apart = _QUOTED_TEXT_RE.sub(lambda hit: f"\n{hit[1] or hit[2]}\n" if re.search(
                    r"\s", hit[1] or hit[2] or "") else hit[0], reading)
                texts += [re.sub(r"[\"']", "", one) for one in dict.fromkeys((reading, apart))]
            for text in texts:
                shown = _lists_shown(text, first)
                if shown:
                    judged[shown.replace(_SOME, "_")] = None
                if _GIVEN_RE.search(_HIDES_RE.sub("", text)):
                    piped[_WORD_RE.sub(lambda hit: " ".join(
                        _written_out(hit[0], first) or [hit[0]]), text).replace(_SOME, "_")] = None
        return _judged_again(judged, data, first, guard) or (
            given_refusal(piped, data, first, guard) if piped else None)
    except _Spent:
        return ("the trust check ran out of time reading this command's brace lists, and a command it cannot "
                "judge is refused; write the paths out or split it into smaller commands")
    except Exception as exc:  # pylint: disable=broad-except
        return (f"the trust check could not read this command's brace lists ({type(exc).__name__}), and a "
                "command it cannot judge is refused; write the paths out")


def _lists_shown(text, budget):
    """`text` with, after each stage that holds a list, a command for each folder that the list names for it
    to fill or to take away, or None where there is none."""
    text = _FROM_COMMAND_RE.sub("$(", _NAMED_OUTPUT_RE.sub("", text))
    text = _inlined(text, False, budget).replace(_IN, "(").replace(_OUT, ")")
    out, size, held = [], 0, bool(_FILLS_RE.search(re.sub(r"[\"'\\]", "", text)))
    for piece in _CUT_RE.split(text):
        budget.check()
        out.append(piece)
        added = dict.fromkeys(_listed_changes(piece, held, budget)) if "{" in piece and piece != "{" else ()
        if added:
            size += sum(map(len, added))
            if size > _GIVEN_LIMIT:
                raise _Spent
            out.append("\n".join(["", *added, ""]))
    return "".join(out) if size else None


def _listed_changes(stage, held, budget):  # pylint: disable=too-many-locals
    """The commands that show what `stage` does with each word that its lists give. Where the command names a
    copy (`held`), a program that is a variable may be one."""
    lead = scope_data._STAGE_LEAD_RE.match(stage)  # pylint: disable=protected-access
    raw = re.sub(r"[<>]", " ", _TARGET_RE.sub(" ", _HERE_STRING_RE.sub(" ", stage[lead.end():]))).split()
    noted = next((at for at, word in enumerate(raw) if word[0] == "#"), len(raw))
    words, lists, plain, ends = [], {}, 0, len(raw)
    for at, word in enumerate(raw):
        if at == noted:
            ends = len(words)
        given = _written_out(word, budget) if "{" in word else [word]
        given = ["${_M}"] if given is None else list(filter(None, (re.sub(r"[\"']", "", one) for one in given)))
        if given != [re.sub(r"[\"']", "", word)]:
            lists.update(dict.fromkeys(given, given))
        else:
            plain += word[:1] != "-"
        for one in given:
            words.extend(one.split("=", 1) if one[:2] == "--" else (one,))
    if not lists:
        return
    written = {*raw}
    for some in (words, words[:ends]) if noted < len(raw) else (words,):
        bare = [_program(word.replace("\\", "")) for word in some]
        at = next((at for at, name in enumerate(bare) if name in _COPIES | _UNPACKS | _REMOVES), None)
        if at is None and held and some and some[0][0] == "$":
            some = ["cp", "-r", *some[1:]]
        elif at is None or at and bare[0] in _RUNS_NONE:
            continue
        else:
            some = [bare[at], *some[at + 1:]]
        # `mv {"$a","$b"}` is shown as the move it is: the rules above know one that puts a file in place of another.
        source = _renamed(some[0], [(word, False) for word in some])
        for verb, folders in _changed(some, some):
            for folder in folders:
                # `cp -r a{,.b}` copies one onto the other; with an operand before it, each word may be filled.
                each = lists.get(folder, ()) if plain > 1 else ()
                for one in (*each, *((folder,) if folder in lists or folder not in written else ())):
                    if one[:1] != "-":
                        own = f"mv {source}" if source and verb[:2] == "cp" and _ONE_VALUE_RE.fullmatch(one) else verb
                        yield f"{own} {one}".replace("\\", "/")
                        yield f"{own} {one}".replace("\\", "")


def _written_out(word, budget):
    """The words that the brace lists in `word` give, as bash writes them out, or None past a limit. A brace
    that is not closed, or that holds no list, stands for itself."""
    frames, now = [], [""]
    for token in _LIST_PART_RE.findall(word):
        budget.check()
        if token == "{":
            frames.append((now, []))
            now = [""]
        elif frames and token == ",":
            frames[-1][1].append(now)
            now = [""]
        elif frames and token == "}":
            before, parts = frames.pop()
            now = _each_with(before, [*itertools.chain(*parts), *now] if parts else _run_of(now))
        else:
            now = _each_with(now, [token])
        if now is None:
            return None
    while frames:
        budget.check()
        before, parts = frames.pop()
        for part in (["{"], *([one + "," for one in part] for part in parts), now):
            before = before and _each_with(before, part)
        now = before
        if now is None:
            return None
    return now


def _each_with(starts, ends):
    """Each of `starts` with each of `ends` after it, or None where those are more than the limits."""
    if len(starts) * len(ends) > _LISTED_LIMIT or (
            len(starts) * sum(map(len, ends)) + len(ends) * sum(map(len, starts)) > 5 * _GIVEN_LIMIT):
        return None
    return [start + end for start in starts for end in ends]


def _run_of(inside):
    """What `{a..e}` or `{1..9}` gives, without its step, or the braces themselves around anything else."""
    text = re.sub(r"[\"']", "", inside[0]) if len(inside) == 1 else ""
    letters, numbers = _LETTERS_RE.fullmatch(text), _NUMBERS_RE.fullmatch(text)
    if letters:
        low, high = sorted(map(ord, letters.groups()))
        return list(map(chr, range(low, high + 1)))
    if not numbers:
        return ["{" + one + "}" for one in inside]
    if any(len(one) > 9 or re.match(r"-?0[0-9]", one) for one in numbers.groups()):
        return ["*"]
    low, high = sorted(map(int, numbers.groups()))
    return list(map(str, range(low, high + 1))) if high - low < _LISTED_LIMIT else ["*"]


# What is fetched (CLDDEV-353): a clone, a checkout, a download, or a program that is not known and is given the
# config's folder. Each is shown as a plain copy into the folder that it fills, which the rules above judge. What
# it takes, a branch, a repository or an address, is never asked about.
_GIT_VALUE_RE = re.compile(r"--git-dir|--namespace|--super-prefix|--config-env|--attr-source")
_CLONE_VALUES = (
    "template", "origin", "branch", "revision", "upload-pack", "reference", "reference-if-able", "separate-git-dir",
    "depth", "shallow-since", "shallow-exclude", "jobs", "filter", "config", "server-option", "bundle-uri",
    "ref-format", "upstream-remote-name", "name", "reason")
# The subcommands of git that put no file in a checkout and take none away. Any other may, an alias included.
_GIT_FILLS_NONE = frozenset({
    "", "add", "annotate", "archive", "blame", "branch", "bundle", "cat-file", "check-attr", "check-ignore",
    "check-ref-format", "cherry", "commit", "commit-graph", "commit-tree", "count-objects", "credential", "describe",
    "diff", "diff-files", "diff-index", "diff-tree", "difftool", "fetch", "for-each-ref", "format-patch", "fsck", "gc",
    "grep", "hash-object", "help", "init", "log", "ls-files", "ls-remote", "ls-tree", "maintenance", "merge-base",
    "merge-tree", "mktree", "name-rev", "notes", "prune", "push", "range-diff", "reflog", "remote", "repack",
    "rev-list", "rev-parse", "shortlog", "show", "show-branch", "show-ref", "status", "stripspace",
    "symbolic-ref", "tag", "update-index", "update-ref", "var", "verify-commit", "verify-pack", "verify-tag", "version",
    "whatchanged", "write-tree"})
_GH_CLONES, _GH_CHECKS_OUT = (("repo", "clone"), ("gist", "clone")), (("pr", "checkout"), ("co",), ("repo", "sync"))
_COPIES_REPOSITORY = {
    "hg": r"clone", "svn": r"checkout|co|export",
    **dict.fromkeys(("bzr", "brz"), r"branch|checkout|co|export"),
    "jj": r"clone", "fossil": r"open|clone", **dict.fromkeys(("degit", "tiged", "giget"), "")}
_COPIES_REMOTE = {
    "aws": r"sync|cp|mv", "gsutil": r"rsync|cp|mv", "gcloud": r"rsync|cp|mv",
    "rclone": r"sync|copy|copyto|move|moveto|bisync",
    "azcopy": r"copy|cp|sync|c|s", "s5cmd": r"sync|cp|mv", "s3cmd": r"sync|get", "mc": r"mirror|cp|mv"}
# The option after which a program names the folder for its files, and that option with the folder in it.
_DOWNLOADS = {
    "curl": (r"--output-dir", r"--output-dir="),
    "wget": (r"-[A-Za-z]*P|--directory-p[a-z]*", r"-[A-Za-z]*?P(?=.)|--directory-p[a-z]*="),
    "aria2c": (r"-d|--dir", r"-d(?=.)|--dir="),
    **dict.fromkeys(("start-bitstransfer",), (r"(?i:-des[a-z]*):?", r"(?i:-des[a-z]*):(?=.)")),
    **dict.fromkeys(("iwr", "irm", "invoke-webrequest", "invoke-restmethod"),
                    (r"(?i:-outf[a-z]*):?", r"(?i:-outf[a-z]*):(?=.)"))}
_GH_FOLDER = (r"-[A-Za-z]*D|--dir", r"-[A-Za-z]*?D(?=.)|--dir=")
_FETCHERS = frozenset({"git", "gh", *_COPIES_REPOSITORY, *_COPIES_REMOTE, *_DOWNLOADS})
_PYTHON_RE = re.compile(r"(?:python|pypy|py)[\d.]*")
_PATCHES = {"patch", "gpatch"}
_FETCHES_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(sorted(map(re.escape, _FETCHERS))) + r")(?:\.exe)?(?![\w-])"
    r"|(?<![\w-])g?patch(?:\.exe)?(?![\w-])|(?:zip|tar)file\b"
    r"|(?<![\w-])crew[/.]*(?=[\s;&|)}]|\Z)", re.IGNORECASE)
_FETCH_LEADS = _LEADS | {"npx", "bunx", "pnpx", "npm", "pnpm", "yarn", "bun", "uv", "uvx", "pipx"}
_QUOTED_RE = re.compile(r"\\.|'[^']*'?|\"[^\"\\]*(?:\\.[^\"\\]*)*\"?", re.DOTALL)
_LEADS_THERE_RE = re.compile(  # to the config's folder: its name, home, a wildcard, an escape or a change of folder
    r"~|home|users|userprofile|cl|cr|[*?\[\\]|\$'|(?<!\w)(?:cd|chdir|pushd|popd|sl)(?!\w)|location", re.IGNORECASE)
_SCRIPT_RUNNER_RE = re.compile(r"(?:python|pypy|py|node|deno|bun|ruby|perl|php|(?:ba|z|da|k)?sh|pwsh|powershell)[\d.]*")
_WORK_TREE_RE = re.compile(r"GIT_WORK_TREE[\"'}]*[ \t]*=[ \t]*([^\s;&|]+)")
_FROM_ROOT_RE = re.compile(rf"[/~\\$]|[A-Za-z]:|%USERPROFILE%|{_UNKNOWN}", re.IGNORECASE)
_MAY_NAME_RE = re.compile(rf"\A(?!-).*(?:[~/\\$]|crew|\.claude|{_UNKNOWN})", re.IGNORECASE)
_SHELL_LEAD_RE = re.compile(  # a shell that runs the text after it, which stands here without its quotes
    r"\A[ \t]*(?:&[ \t]*)?(?:(?:start-process|saps|start)[ \t]+(?:-\w+[ \t]+)*)?(?:\S*[/\\])?"
    r"(?:cmd(?:\.exe)?(?:[ \t]+(?:/+[a-z][\w:]*|-\w+))*?[ \t]+/+[ck]"
    r"|(?:pwsh|powershell)(?:\.exe)?(?:[ \t]+-\w+)*?[ \t]+-c[a-z]*)[ \t]+", re.IGNORECASE)
_POSIX_SHELL_RE = re.compile(r"(?<![\w.-])(?:(?:ba|z|da|k|a)?sh|wsl)(?:\.exe)?(?![\w.-])", re.IGNORECASE)
_OWN_FOLDER_RE = re.compile(r"(?:\A|[/\\])(?:crew|\.)[/\\.]*\Z", re.IGNORECASE)
_TEXT_RE = re.compile(rf"{_SOME}(?:[~/$]|[A-Za-z]:)")
_UNSET = "\3"  # a name that may be empty where it is used
_START_OPTION_RE = re.compile(r"-(?:a|f)[a-z]*", re.IGNORECASE)  # the program that is started, and its operands
_TREE, _HERE, _FILE = "tree", "here", "file"  # a new folder, a checkout that is there already, and one file
_FILLS_NONE = scope_data._FILLS_NO_FOLDER | _COPIES | _UNPACKS | _REMOVES | {  # pylint: disable=protected-access
    "cygpath", "wslpath", "eza", "exa", "lsd", "explorer", "?"}
_FD_RUNS_RE = re.compile(r"-[A-Za-z]*[xX].*|--exe.*")


FETCH_REFUSAL = (
    "it may put files in crew's machine config folder (~/.claude/crew), which only the owner fills; use another "
    "folder, or where the folder is a variable, a pattern or a list, write its whole path out")
_WORD_LIST = r"""(?:"[\w./:~@%+,${}-]+"|'[\w./:~@%+,-]+'|[\w./:~@%+,${}-]+)"""
_LOOP_RE = re.compile(
    r"""("(?:[^"\\]|\\[\s\S])*"|'[^']*'|\\[\s\S])|(?<![\w$./-])for[ \t]+([A-Za-z_]\w*)[ \t]+in"""
    rf"""[ \t]+({_WORD_LIST}(?:[ \t]+{_WORD_LIST})*)[ \t]*[;\n][ \t\n]*(?=do\b)""")
_SHELL_TEXT_RE = re.compile(
    r"""(?<![\w./-])(?:ba|z|da|k)?sh[ \t]+(?:-[a-z]+[ \t]+)*-[a-z]*c[ \t]+'([^']*)'(?=[ \t]*(?:[0-9]?>|[;&|\n)]|\Z))"""
    r"""|"(?:[^"\\]|\\[\s\S])*"|'[^']*'|\\[\s\S]""")
_PS_JOINED_VALUE_RE = re.compile(
    r"""(=[ \t]*)Join-Path[ \t]+(?:-Path[ \t]+)?("[^"`]*"|'[^'$]*'|[^\s()"',;|-][^\s()"',;|]*)[ \t]+"""
    r"""(?:-ChildPath[ \t]+)?("[^"`]*"|'[^'$]*'|[^\s()"',;|-][^\s()"',;|]*)(?=[ \t]*(?:[;\r\n]|\Z))""", re.IGNORECASE)
_DOC_RE = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2([^\n]*)\n")
_DOC_READER_RE = re.compile(  # their input is a message, or what they send
    r"(?:git(?:[ \t]+-C[ \t]+\S+)*[ \t]+(?:commit|tag|notes|merge|hash-object)"
    r"|gh[ \t]+(?:pr|issue|release|api|gist))\b")
_DOC_FILE_RE = re.compile(r"cat[ \t]*>>?[ \t]*([^\s;&|<>()]+)|cat|tee(?:[ \t]+-a)?[ \t]+([^\s;&|<>()]+)")
_DOC_INTO_RE = re.compile(r"[ \t]*>>?[ \t]*([^\s;&|<>()]+)[ \t]*")
_DOC_MESSAGE_RE = re.compile(
    r"""(?:(?<=-m )|(?<=-am )|(?<=--message )|(?<=--body )|(?<=--notes )|(?<=--message=)|(?<=--body=))"\$\([ \t]*"""
    r"""cat[ \t]+<<-?[ \t]*'(\w+)'[ \t]*\n(?:[^\n]*\n)*?[ \t]*\1[ \t]*\n[ \t]*\)\"""")
_MODE_STAGE_RE = re.compile(r"(?<![\w./-])chmod[ \t][^\n;&|]*")
_BEGINS_RE = re.compile(r"(?:^|[;&|\n({]|(?<!\S)(?:do|then|else))[ \t]*\Z")
_LOOPS_RE = re.compile(r"\bfor[ \t]+\w+[ \t]+in\b")
_SCRIPT_NAME_RE = re.compile(r"[^.]*|.*\.(?:ba|z|da|k)?sh")
_NAMES_CONFIG_RE = re.compile(r"\.claude|(?<![\w-])crew(?![\w.-])", re.IGNORECASE)


def _loops_set(command):
    """`command` with each loop over plain words as what sets its name to each: `n=a ; n=b ; do git clone o/r $n`."""
    def one(hit):
        if not hit[2] or re.search(r"(?<!\$)\{", hit[3]) or not _BEGINS_RE.search(
                command, max(0, hit.start() - 80), hit.start()):  # `for` may be an operand (`while x for n in a; do`)
            return hit[0]
        return "".join(f"{hit[2]}={word} ; " for word in hit[3].split())
    return _LOOP_RE.sub(one, command) if 0 < len(_LOOPS_RE.findall(command)) <= _VALUE_LIMIT else command


def _shell_texts_apart(command):
    """`command` with a text in single quotes that a shell runs as a group, where nothing outside it uses a name
    that it sets, or sets another that it uses."""
    def one(hit):
        text = hit[1]
        if not text or "<<" in text or "#" in text:
            return hit[0]
        sets = {found[1] for found in _SET_OR_QUOTED_RE.finditer(text) if found[1]}
        around = command[:hit.start()] + command[hit.end():]
        others = set(_USED_LATER_RE.findall(text)) - sets
        if any(name.isdigit() or re.search(rf"\b{name}\b", around) for name in others) or re.search(
                r"\$[*@]", text) or sets.intersection(_USED_LATER_RE.findall(around)):
            return hit[0]
        return f"( {text} )"
    texts = len(re.findall(r"sh[ \t]+-", command))
    return _SHELL_TEXT_RE.sub(one, command) if 0 < texts <= _VALUE_LIMIT else command


def _without_data(command, guard):
    """`command` without the text of each here-document that is a message or goes to a file, and each such text that
    is a script by its file's name or that the command may run. Whatever is not surely one stays."""
    ran = []
    if "<<" not in command or "\r" in command:
        return command, ran

    def message(hit):
        head = scope_data.stage_head(scope_data.stage_before(command, hit.start()))
        return '"x"' if _DOC_READER_RE.match(head) and scope_data.reaches(command, 0, hit.start(), True) else hit[0]
    if command.count('"$(') <= _VALUE_LIMIT:
        command = _DOC_MESSAGE_RE.sub(message, command)
    out, at = [], 0
    for _ in range(_VALUE_LIMIT):
        opened = _DOC_RE.search(command, at)
        if not opened:
            break
        tail, start = opened[4], opened.end()
        end = re.compile("^" + ("\t*" if opened[1] else "") + opened[3] + "$", re.MULTILINE).search(command, start)
        if tail[:1].strip(" \t;&|<>") or not end or not (
                scope_data.reaches(command, at, opened.start(), True)
                and scope_data.reaches(command, opened.start(4), start - 1, False)):
            break
        body, raw = command[start:end.start()], scope_data.stage_before(command, opened.start())
        rest = f"{command[:opened.start() - len(raw)]}\n{tail}\n{command[end.end():]}"
        where = _doc_file(scope_data.stage_head(raw), tail, rest)
        if where is None or not opened[2] and re.search(r"\$\(|`|\\\n", body):
            out.append(command[at:end.start()])
        else:
            out.append(command[at:start])
            base = where.strip("\"'").rsplit("/", 1)[-1]
            script = re.search(r"[$*?\[{]", base) or _SCRIPT_NAME_RE.fullmatch(base)
            if where and (script or guard["_prose_file_is_run"](
                    scope_data.raw_and_joined(_MODE_STAGE_RE.sub("", rest)), {where, where.strip("\"'"), base}, base)):
                ran.append(body)
        at = end.start()
    return "".join([*out, command[at:]]), ran


def _doc_file(head, tail, rest):
    """The file that a here-document for the stage `head` goes to, "" where it is a message, or None."""
    if _DOC_READER_RE.match(head):
        return ""
    found, first = _DOC_FILE_RE.fullmatch(head), re.split(r"&&|\|\||;", tail)[0]
    if not found or found[2] and "|" in rest:  # `tee` prints it too
        return None
    into = _DOC_INTO_RE.fullmatch(first)
    where = found[1] or found[2] or (into[1] if into else None)
    return where if where and "/dev/" not in where and (into or not re.search(r"[|<>()&]", first)) else None


def _without_bodies(command):
    """`command` without each quoted text that is too long for a path and holds no blank: an upload, not a command."""
    return command if len(command) <= _MAX_FOLDER else _QUOTED_RE.sub(
        lambda hit: hit[0] if len(hit[0]) <= _MAX_FOLDER or re.search(r"\s", hit[0]) else "''", command)


def _holds_home(folder, home):
    """True when `folder` is above the home folder."""
    parts, own = _path_parts(home), _path_parts(folder.replace("\\", "/"))
    return len(own) < len(parts) and parts[:len(own)] == own


def _may_fetch(command, cwd, home):
    """False where `command` names no program that fetches and no folder of the config's name, or where it makes no
    new folder and nothing in it, or in the folder that it runs in, may lead to the config."""
    named = {hit[0].lower().removesuffix(".exe") for one in (command, command.replace("\\", "/"))
             for hit in _FETCHES_RE.finditer(_HIDES_RE.sub("", one))}
    return bool(named) and (not named <= _DOWNLOADS.keys() or bool(_LEADS_THERE_RE.search(command))
                            or ".claude" in cwd.lower() or _path_parts(cwd.replace("\\", "/")) == _path_parts(home))


def _fetches_in(reading, powershell, first, guard, so_far):
    """What `_Fetched` finds in one `reading`, with what it found before."""
    inside, known, found = so_far
    values = _Values(reading, powershell, first)
    here = _PS_HERE_RE if powershell else _HERE_RE
    reading = here.sub(".", values.shown(reading, powershell))
    texts = [_as_split(reading, powershell, first)]
    if guard["_RESHELL_RE"].search(re.sub(r"[\"'\\]", " ", reading)):
        texts.append(re.sub(r"[\"']", "", reading))
    for text in texts:
        text = _inlined(text, powershell, first).replace(_IN, "(").replace(_OUT, ")")
        fetched = _Fetched(values, text, found, inside)
        fetched.known = known
        fetched.escapes = not powershell or bool(_POSIX_SHELL_RE.search(reading))
        fetched.read(())
        if _REORDERS_RE.search(text):  # a function may run after a change of folder that is written later
            fetched.read(tuple(fetched.seen))
    return found


def fetched_refusal(readings, data, first, guard):
    """Why a command that every other rule allowed is refused for a folder that it fetches into, or None. Past
    the time limit or `_RUN_LIMIT`, or on any error, it is refused."""
    try:
        cwd = data.get("cwd") or os.getcwd()
        if not _may_fetch(_without_bodies(data["tool_input"]["command"]), cwd, first.home):
            return None
        first.end = first.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        tool, found, inside = data["tool_name"], {}, not _holds_home(cwd, first.home)
        powershell = tool != "Bash"
        given, ran = "", []
        if not powershell:
            given, ran = _without_data(guard["_strip_heredocs"](data["tool_input"]["command"], tool, "prose"), guard)
            readings = dict.fromkeys(guard["_joined"](given))
        named = bool(_NAMES_CONFIG_RE.search(given))
        for reading, known in [*((reading, True) for reading in readings), *((body, named) for body in ran)]:
            reading = guard["_without_message_arguments"](_without_bodies(reading), tool)
            reading = _PS_JOINED_VALUE_RE.sub(_joined_value, reading) if powershell else _shell_texts_apart(reading)
            looped = reading if powershell else _loops_set(reading)
            try:
                found.update(_fetches_in(looped, powershell, first, guard, (inside, known, dict(found))))
            except _Spent:  # the words of its loops may lead to too many folders: then they are not known
                if looped == reading:
                    raise
                found.update(_fetches_in(reading, powershell, first, guard, (inside, known, dict(found))))
        reason = _judge_folders(found, data, first, guard)
        # Git Bash sees /c below / even when PowerShell started on another drive.
        if not reason and powershell and _POSIX_SHELL_RE.search(data["tool_input"]["command"]):
            return _judge_folders(found, dict(data, tool_name="Bash"), first, guard)
        return reason
    except _Spent:
        return ("the trust check ran out of time reading the folders that this command fetches into, and a command "
                "it cannot judge is refused; split it into smaller commands")
    except Exception as exc:  # pylint: disable=broad-except
        return (f"the trust check could not read the folders that this command fetches into ({type(exc).__name__}), "
                "and a command it cannot judge is refused; split it into smaller commands")


def _judge_folders(found, data, first, guard):
    """Judge each possible destination as a copy in the shell that sees it."""
    for shown in [shown for shown, sure in found.items() if not sure]:
        first.check()
        reason = guard["_machine_config_refusal"](shown, None, data["tool_name"], data.get("cwd"))
        if reason:
            return FETCH_REFUSAL
    reason = _judged_again([shown for shown, sure in found.items() if sure], data, first, guard)
    return FETCH_REFUSAL if reason == guard["_AUTO_REFUSAL"] else reason


def _joined_value(hit):
    return hit[1] + '"' + "/".join(one.strip("\"'") for one in hit.group(2, 3)) + '"'


class _Fetched:  # pylint: disable=too-few-public-methods
    """One pass over the stages of `text`. `found` gets each plain copy that shows what one of them does, with
    True where any folder that is not known counts as the config's: a new folder. A checkout changes the folder
    it is in, most often one that the command only knows as a variable, so there a name must tell."""

    def __init__(self, values, text, found, inside):
        self.values, self.text, self.found, self.inside = values, text, found, inside
        values.values = [tuple(one or _UNSET for one in each) for each in values.values]
        self.trees = _WORK_TREE_RE.findall(text)
        self.folders, self.seen, self.around = ("",), {}, []  # the changes of folder so far, as commands
        self.known = True  # is this the command, and not a script that it writes, which is given its folders later
        self.escapes = True  # may a backslash be an escape, or only a separator as in PowerShell
        self.words, self.reads = {}, False  # each word so far that may name a folder; does this stage read a pipe

    def read(self, folders):
        """Read every stage, where the command may be in one of `folders` already."""
        self.folders = ("", *folders)
        for piece in _CUT_RE.split(self.text):
            self.values.budget.check()
            if piece == "(":
                self.around.append(self.folders)
            elif piece == ")" and self.around:  # what a subshell left holds again, and may never have changed
                self.folders = self._limited((*self.around.pop(), *self.folders))
            elif piece in ("|", "|&"):
                self.reads = True
            elif piece.strip():
                self._stage(piece)
                self.reads = False

    def _stage(self, piece):
        lead = scope_data._STAGE_LEAD_RE.match(piece)  # pylint: disable=protected-access
        given, piece = [], _SHELL_LEAD_RE.sub("", piece[lead.end():])
        for word in _TARGET_RE.sub(" ", _HERE_STRING_RE.sub(" ", piece)).split():
            listed = [word] if "{" not in word else None if len(word) > _MAX_FOLDER else _written_out(
                word, self.values.budget)
            for one in [_UNKNOWN] if listed is None else listed:
                given.append(self.values.each(re.sub(r"[\"']", "", one)))
        moves = bool(given) and any(_called(one) in _MOVES for one in given[0] if one)
        given = [_where_set(each, moves) for each in given]
        after = self.folders
        every = math.prod(map(len, given)) if given else 0
        for count, words in enumerate(itertools.product(*given) if every <= _VALUE_LIMIT else (
                [each[min(count, len(each) - 1)] for each in given] for count in range(max(map(len, given))))):
            self.values.budget.check()
            words = [word for word in words if word]
            if words and _called(words[0]) in _MOVES:
                after = (*after, *self._moved(words)) if count else self._moved(words)
            elif words:
                self._fetch(words)
                self.words.update(dict.fromkeys(filter(_MAY_NAME_RE.search, words)))
        self.folders = self._limited(after)
        self.seen.update(dict.fromkeys(self.folders))

    @staticmethod
    def _limited(folders):
        folders = tuple(dict.fromkeys(folders))
        if len(folders) > _VALUE_LIMIT or any(len(one) > _MAX_FOLDER for one in folders):
            raise _Spent
        return folders

    def _moved(self, words):
        if len(words) > 2 and words[1].lower() == "/d":  # `cd /d x` of cmd
            words = [words[0], *words[2:]]
        to = next((word for word in words[1:] if word[0] != "-"), None)
        if _called(words[0]) in ("popd", "pop-location") or to is None and "-" in words[1:]:
            return (*self.seen, "")
        return self._into(to or "~", self.folders)

    @staticmethod
    def _into(to, folders):
        step = f"cd {_as_word(to)}\n"
        return (step,) if _FROM_ROOT_RE.match(to) else tuple(folder + step for folder in folders)

    def _fetch(self, words):
        """Note what the stage `words` fetches, also with each word before it that `xargs` may give it."""
        if _called(words[0]) in ("start-process", "saps", "start"):  # its operands may be one list, or one text
            at = next((at for at, word in enumerate(words[:-1]) if re.fullmatch(r"(?i:-wo[a-z]*):?", word)), None)
            if at is not None:  # the folder that it starts in
                around, self.folders = self.folders, self._into(words[at + 1], self.folders)
                self._fetch([*words[:at], *words[at + 2:]])
                self.folders = around
                return
            words = [part for word in words if not _START_OPTION_RE.fullmatch(word) for part in word.split(",") if part]
            if any(_SOME in word for word in words):
                self._note([part for word in words for part in word.split(_SOME) if part])
        given = tuple(self.words) if self.reads and any(
            _called(word) in ("xargs", "parallel") for word in words) else ()
        marker = next((word[2:] or after for word, after in zip(words, words[1:]) if word[:2] == "-I"), "") or "{}"
        for word in given:
            self.values.budget.check()
            for one in ([*words, word], [one.replace(marker, word) for one in words]):
                self._note(one)
        self._note([*words, *given])

    def _note(self, words):
        names = [_called(word) for word in words]
        starts = {0}
        if names[0] in _FETCH_LEADS or names[0][:1] in ("", "-", "$", "="):
            starts = {next((i for i, name in enumerate(names) if name in _FETCHERS), 0)}
            # Keep the old reading too: a wrapper may itself name a folder.
            if names[0] == "uv":
                starts.add(0)
            for i, name in enumerate(names):
                if name in _PATCHES or _PYTHON_RE.fullmatch(name):
                    starts.add(i)
                    break
        fills = (item for at in starts for item in _fills(names[at], words[at + 1:], self.trees))
        for folders, kind, named in fills:
            inside = self.folders
            for folder in folders:  # `git -C a -C b`
                inside = self._into(folder, inside)
            for start in ("",) if _FROM_ROOT_RE.match(named) else inside:
                if named == "." and kind == _HERE and not start and not self.inside:
                    continue  # a checkout around the home folder is not the config's
                # One path, not a change of folder and a copy: from home, `cd /srv/x && git pull` fills /srv/x alone.
                to = "/".join([*(line[3:].strip('"').rstrip("/") for line in start.splitlines()), named])
                to = re.sub(r"(?i)(?<=crew)(?:[/\\]+\.)+\Z", "", to)  # `crew/.` is not read as that folder
                shown = f"cp x {_as_word(to.rstrip('/') + '/config' + '.json')}\n" if kind == _FILE else (
                    f"cp -r x {_as_word(to)}\n")
                shown = shown.replace(_UNKNOWN, "${_M}")
                for one in (shown.replace("\\", "/"), *([shown.replace("\\", "")] if self.escapes else ())):
                    self.found[one] = self.found.get(one) or kind == _TREE and self.known
                if len(self.found) > _RUN_LIMIT:
                    raise _Spent


def _where_set(each, moves):
    """The values in `each` where a name that may be empty is not. A change of folder to one may lead anywhere."""
    if moves and len(each) > 1:
        return [one.replace(_UNSET, _UNKNOWN) for one in each]
    return [one for one in each if _UNSET not in one] or [one.replace(_UNSET, "") for one in each]


def _as_word(word):
    """`word` as a command holds it: in quotes where a quoted separator, most often a blank, stands in it."""
    return f'"{word.replace(_SOME, " ")}"' if _SOME in word else word


def _called(word):
    """The program that `word` names, without its folder, `.exe` or `@version`."""
    name = _program(word.replace("\\", "/"))
    return name if name in _FETCHERS | _MOVES else _program(word.replace("\\", "")).partition("@")[0]


def _operands(args, short="(?!)"):
    """The operands of `args`: no option, and no value of an option that `short` matches or `_CLONE_VALUES` names,
    also by its first letters, as git reads it."""
    plain, at = [], 0
    while at < len(args):
        word = args[at]
        if word[0] != "-":
            plain.append(word)
        elif re.fullmatch(short, word) or len(word) > 3 and any(
                name.startswith(word[2:]) for name in _CLONE_VALUES if word[:2] == "--"):
            at += 1
        at += 1
    return plain


def _after(args, options):
    """What `args` give for a folder: the word after an option, or the rest of one."""
    apart, attached = options
    return [args[at + 1] for at, word in enumerate(args[:-1]) if re.fullmatch(apart, word)] + [
        word[hit.end():] for word in args for hit in [re.match(attached, word)] if hit and hit.end() < len(word)]


def _new_folder(plain):
    """Where a repository goes: the operand after it, or a folder here by its own name."""
    if len(plain) != 1:
        return plain[1:]
    name = re.split(r"[/:\\]", re.sub(r"(?:/?\.git|\.bundle)?/*\Z", "", plain[0].rstrip("/")))[-1]
    return [f"./{name}"] if name else []


def _archive_args(args):
    """Skip interpreter options and the module name."""
    at = 0
    while at < len(args):
        word = args[at]
        at += 1
        if word == "--check-hash-based-pycs" or re.fullmatch(r"-[a-zA-Z]*[WX]", word):
            at += 1
        elif word == "--module" or re.fullmatch(r"-[a-zA-Z]*m(?:zipfile|tarfile)?", word):
            module = "" if word == "--module" else word.partition("m")[2]
            if not module and at < len(args):
                module = args[at]
                at += 1
            if module in ("zipfile", "tarfile"):
                return args[at:]
            return []
        elif not word.startswith("-") or word in ("-c", "--"):
            return []
    return []


def _archive_targets(args):
    """Folders after the archive given to Python's zipfile or tarfile."""
    extracting, plain = False, []
    words = iter(_archive_args(args))
    for word in words:
        option, equal, value = word.partition("=")
        if len(option) >= 3 and ("--filter".startswith(option) or "--metadata-encoding".startswith(option)):
            if not equal:
                next(words, None)
        elif short := re.match(r"-v*e", word):
            extracting = True
            if archive := word[short.end():]:
                plain.append(archive)
        elif option.startswith("--e") and "--extract".startswith(option):
            extracting = True
            if equal:
                plain.append(value)
        elif extracting and not word.startswith("-"):
            plain.append(word)
    return (plain[1:] or ["."]) if extracting else []


def _directories(args, minimum):
    """Both patch and git accept abbreviations of --directory."""
    for at, word in enumerate(args):
        option, equal, value = word.partition("=")
        if option.startswith(minimum) and "--directory".startswith(option):
            yield from [value] if equal else args[at + 1:at + 2]


def _patch_targets(args):
    """A d in a suffix or input file belongs to the preceding option."""
    yield from _directories(args, "--d")
    flags = re.compile(r"[bceEflNnRstTuvZ]+|[pF][0-9]+")
    for at, word in enumerate(args):
        if word.startswith("-"):
            pos = 1
            while hit := flags.match(word, pos):
                pos = hit.end()
            if word.startswith("d", pos):
                yield from [word[pos + 1:]] if pos + 1 < len(word) else args[at + 1:at + 2]


def _fills(program, args, trees):  # pylint: disable=too-many-return-statements
    """`(changes of folder, kind, folder)` for each folder that `program` may put a file in."""
    if program == "git":
        return _git_fills(args, trees)
    if _PYTHON_RE.fullmatch(program):
        return [((), _HERE, "./." if to == "." else to) for to in _archive_targets(args)]
    plain = _operands(args, "-u|-R")
    if program == "gh":
        for head in _GH_CLONES:
            if tuple(plain[:2]) == head:
                return [((), _TREE, to) for to in _new_folder(_operands(args, "-[a-z]*[bouecjR]")[2:])] + [
                    ((), _HERE, to) for to in trees]
        if any(tuple(plain[:len(head)]) == head for head in _GH_CHECKS_OUT):
            return [((), _HERE, to) for to in trees or ["."]]
        if plain[1:2] == ["download"]:
            return [((), _HERE if plain[0] == "run" else _FILE, to) for to in _after(args, _GH_FOLDER) or ["."]]
        return [((), _HERE, to) for to in _new_folder(plain[2:3])] if plain[:1] == ["repo"] and any(
            word.startswith("--clone") for word in args) else []
    if program in _DOWNLOADS:
        tree = program == "wget" and any(re.match(r"-[a-zA-Z]*[rmx]|--(?:rec|mir|force-d)", word) for word in args)
        here = _after(args, _DOWNLOADS[program]) or (plain[1:2] if program == "start-bitstransfer" else ["."])
        return [((), _HERE if tree else _FILE, to) for to in here]
    listed = _COPIES_REPOSITORY.get(program, _COPIES_REMOTE.get(program))
    if listed is not None:
        at = next((at for at, word in enumerate(plain) if re.fullmatch(listed, word)), None) if listed else -1
        if at is None:
            return []
        to = _new_folder(plain[at + 1:]) if program in _COPIES_REPOSITORY else plain[at + 2:]
        return [((), _HERE, one) for one in to if not re.match(r"[\w-]{2,}:", one)]
    # Any other program that is given the config's own folder may put a file there, but a script stays the reader's own
    # affair, as it was. A text for an inner shell is no
    # folder: its own commands are read apart.
    if program in ("fd", "fdfind") and not any(map(_FD_RUNS_RE.fullmatch, args)):
        return []
    found = [] if program in _FILLS_NONE or _SCRIPT_RUNNER_RE.fullmatch(program) else [
        ((), _FILE, word) for word in dict.fromkeys(
            part for word in args for part in (word, *re.split(r"[=,]|(?<=\w\w):", word)[1:]))
        if _OWN_FOLDER_RE.search(word) and not _TEXT_RE.search(word)]
    if program == "uv" and args[:1] == ["run"]:
        found.extend(((), _HERE, "./." if to == "." else to) for to in _archive_targets(args[1:]))
    if program in _PATCHES:
        targets = list(_patch_targets(args))
        # Plain . means a git checkout, which is allowed above home.
        found.extend(((), _HERE, "./." if to == "." else to) for to in targets or ["."])
    return found


def _git_fills(args, trees):
    """`_fills` for git: what `-C`, a work tree and the subcommand name."""
    at, folders, own = 0, [], []
    while at < len(args) and args[at][:1] == "-":
        word, value = args[at], args[at + 1] if at + 1 < len(args) else ""
        if word == "-C" and value:
            folders.append(value)
        elif word == "-c" and value.lower().startswith("core.worktree="):
            own.append(value.partition("=")[2])
        elif word == "--work-tree" and value:
            own.append(value)
        elif word.startswith("--work-tree="):
            own.append(word.partition("=")[2])
        at += 1 + (word in ("-C", "-c", "--work-tree") or bool(_GIT_VALUE_RE.fullmatch(word)))
        folders = [folder for folder in folders if folder]
    name, args = (args[at].lower(), args[at + 1:]) if at < len(args) else ("", [])
    plain = _operands(args, r"-[a-zA-Z]*[bouecjB]")
    kind, found = _HERE, [one for one in own or trees or ["."] if one]
    if name == "rm" and "--cached" in args:  # from the index alone
        found = []
    elif name == "clone":  # its files go to the work tree that is named, if one is
        return [(tuple(folders), kind, one) for kind, named in ((_TREE, _new_folder(plain)), (_HERE, own or trees))
                for one in named if one]
    elif name == "worktree":
        step = "".join(plain[:1])
        kind = _HERE if step == "remove" else _TREE  # git removes only a checkout that it made
        found = {"add": plain[1:2], "move": plain[2:3], "remove": plain[1:2]}.get(step, [])
    elif name == "submodule" and plain[:1] == ["add"]:
        kind, found = _TREE, _new_folder(plain[1:])
    elif name == "config":
        found = [after for word, after in zip(args, args[1:]) if word.lower() == "core.worktree"]
    elif name in _GIT_FILLS_NONE or name == "stash" and args[:1] in (["list"], ["show"]):
        found = []
    else:
        found += _after(args, (r"--prefix", r"--prefix="))
        found.extend(_directories(args, "--dir"))
        found += [word for word in plain if re.search(r"[/\\]|crew\Z", word)]
    return [(tuple(folders), kind, one) for one in found if one]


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
                named = (_PS_HERE_RE if powershell else _HERE_RE).sub(".", values.shown(text, powershell))
                for reading, marked in ((named, False), (_as_split(named, powershell, self), True)):
                    if any(_may_fill(shown, powershell, above, values, marked)
                           for shown in _programs_in(_inlined(reading, powershell, self), powershell, self, False)):
                        return reason
            return None
        except _Spent:
            return ("the trust check ran out of time reading this command's folders, and a command it cannot "
                    "judge is refused; write the paths out or split it into smaller commands")
        except Exception as exc:  # pylint: disable=broad-except
            return (f"the trust check could not read this command's folders ({type(exc).__name__}), and a "
                    "command it cannot judge is refused; write the paths out")


def _inlined(text, powershell, budget):
    """`text` with what each substitution runs moved to before the stage that it stands in, between IN
    and OUT, and a value not known in its place: `cd a && x=$(tar xf b)` unpacks in `a`."""
    frames, at = [["", [], [], []]], 0  # how it closes, its other open parentheses, its stages, its last one
    cases = not powershell and "esac" in text
    for hit in (_PS_INLINE_RE if powershell else _INLINE_RE).finditer(text):
        budget.check()
        frame, token = frames[-1], hit[0]
        frame[3].append(text[at:hit.start()])
        at = hit.end()
        if token[-2:] == "$(" or token[-1] == "`" and frame[0] != token:
            frames.append([")" if token[-1] == "(" else token, [], [], []])
            continue
        if frame[0] == token and not frame[1]:
            frames.pop()
            frames[-1][2].extend((f";{_IN}", frame[2], frame[3], f"{_OUT};"))
            frames[-1][3].append("${x}")
            continue
        if token == "(" or cases and token[:4] == "case":
            frame[1].append(token[0])
        elif frame[1] and frame[1][-1] == {")": "(", "esac": "c"}.get(token):  # `a)` of a `case` closes nothing
            frame[1].pop()
        frame[3].append(token)
        if token[-1] in "();\n|&":
            frame[2].extend(frame[3])
            frame[3] = []
    frames[-1][3].append(text[at:])
    out, todo = [], [part for frame in reversed(frames) for part in (frame[3], frame[2], ";")]
    while todo:
        part = todo.pop()
        if isinstance(part, str):
            out.append(part)
        else:
            todo.extend(reversed(part))
    return "".join(out)


def _as_split(text, powershell, budget):
    """`text` with `_marked`, or where its quotes do not pair (a here-document), each line that can be."""
    if powershell:
        text = _JOINED_RE.sub(r"\1/\2", text)
    whole = _marked(text, powershell)
    if whole is not None:
        return whole
    lines = []
    for line in text.split("\n"):
        budget.check()
        marked = _marked(line, powershell)
        lines.append(line if marked is None else marked)
    return "\n".join(lines)


def _marked(text, powershell):  # pylint: disable=too-many-branches,too-many-statements
    """`text` as its shell splits it: no comment, and SOME for each separator that a quote or an escape
    makes part of a word. In PowerShell a group that is an operand is a substitution. None where a quote
    or a parenthesis is not closed. Each character is read once."""
    out, frames, at, size = [], [""], 0, len(text)
    escape = "`" if powershell else "\\"
    last = ""  # the last character written that is no blank

    def hide(part):
        return "".join(_SOME if char in _SEPARATES else char for char in part)

    while at < size:
        char, frame, step = text[at], frames[-1], 1
        fresh = not out or out[-1][-1:] in ("", " ", "\t", "\r", "\n", ";", "&", "|", "(", ")")  # a word may begin
        braced = _BRACED_RE.match(text, at) if char == "$" else None
        if char == escape and at + 1 < size:
            step, after = 2, text[at + 1]
            if after == "\n":
                shown = " " if powershell else ""
            elif after == ";" and frame != '"' and fresh and text[at + 2:at + 3] in ("", " ", "\t", "\n"):
                shown = ";"  # what ends `find -exec`
            else:
                shown = _SOME if after in _SEPARATES or after in "\"'" else char + after
        elif braced:
            shown = braced[0]
            step = len(shown)
        elif text.startswith("${", at):
            shown, step = "$x", 2  # a value not known
        elif frame == '"':
            shown = char
            if char == '"' and powershell and text[at + 1:at + 2] == '"':
                shown, step = _SOME, 2
            elif char == '"':
                frames.pop()
            elif text.startswith("$(", at):
                frames.append(")")
                shown, step = "$(", 2
            elif char == "`":
                frames.append("`")
            elif char in _SEPARATES:
                shown = _SOME
        elif powershell and text[at:at + 3] in ("@'\n", '@"\n', "@'\r", '@"\r'):
            ends = text.find("\n" + text[at + 1] + "@", at + 2)
            if ends < 0:
                return None
            shown, step = hide(text[at + 2:ends]), ends + 3 - at
        elif powershell and text.startswith("<#", at):
            ends = text.find("#>", at + 2)
            if ends < 0:
                return None
            shown, step = " ", ends + 2 - at
        elif char == "#" and fresh:
            ends = text.find("\n", at)
            shown, step = "", (size if ends < 0 else ends) - at
        elif char == "'":
            if not powershell and at and text[at - 1] == "$":
                quoted = _ANSI_RE.match(text, at)
                ends = quoted.end() - 1 if quoted else -1
            else:
                ends = text.find("'", at + 1)
            if ends < 0:
                return None
            shown, step = text[at + 1:ends], ends + 1 - at
            shown = ";" if shown == ";" and fresh else f"'{hide(shown)}'"
        elif char == '"':
            shown = char
            if fresh and text.startswith('";"', at):
                shown, step = ";", 3
            else:
                frames.append('"')
        elif char == "`" and not powershell:
            shown = char
            if frame == "`":
                frames.pop()
            else:
                frames.append("`")
        elif char == "(":
            frames.append(")")
            shown = "$(" if powershell and last not in ("", ";", "&", "|", "(", "{", "}", "=", "$", "@", "\n") else "("
        elif char == ")":
            shown = char
            if frame == ")":
                frames.pop()
                if powershell:  # `(Split-Path $e).Parent`
                    step = _PS_AFTER_GROUP_RE.match(text, at + 1).end() - at
        else:
            member = _PS_MEMBER_RE.match(text, at) if powershell and not char.isalnum() else None
            shown, step = ("$x", len(member[0])) if member else (char, 1)
        out.append(shown)
        if shown.strip(" \t\r"):
            last = shown[-1]
        at += step
    return "".join(out) if len(frames) == 1 else None


def _each_spelling(word):
    """The words that a brace list in `word` gives (`a{b,c}` is `ab ac`), or UNKNOWN for a long one."""
    lists = word.count("{")
    if lists > 3 or len(word) > _MAX_FOLDER or word.count(",") > (64 if lists == 1 else 16):
        return [_UNKNOWN]
    begin = word.find("{")
    while begin >= 0:
        depth, cuts = 0, [begin]
        for at in range(begin, len(word)):
            if word[at] == "," and depth == 1:
                cuts.append(at)
            depth += {"{": 1, "}": -1}.get(word[at], 0)
            if not depth:
                break
        if not depth and len(cuts) > 1:
            return [word[:begin] + rest for one, two in zip(cuts, [*cuts[1:], at])
                    for rest in _each_spelling(word[one + 1:two] + word[at + 1:])]
        begin = word.find("{", begin + 1)
    return [word]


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
    # The root is above every folder. On Windows `above` starts at a drive, and Git Bash's `/` holds the drives.
    if _UNKNOWN not in path and posixpath.normpath(path) in ("/", "//"):
        return True
    if _UNKNOWN not in path:  # `/./c` is `/c` too; what leaves an unknown folder is read below
        path = scope_data.drive_path(path) or path
    elif os.name == "nt" and re.match(r"/[A-Za-z](?:/|\Z)", path):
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
        filled = named or plain[1:2] + [word for word in plain[2:] if not _PS_SWITCH_RE.fullmatch(word)]
        if not filled and plain and program != "xcopy":  # it goes to the working folder, under its own name
            filled = ["./" + plain[0].rstrip("/").rsplit("/", 1)[-1]]
        plain_copy = program in ("cp", "copy", "copy-item", "cpi", "ci") and not any(
            map(_PS_RECURSES_RE.fullmatch, options))
    elif program == "robocopy":
        filled, plain_copy = plain[1:2], False
    else:
        into = any(re.match(r"-[A-Za-z]*t|--t", option) for option in options)
        filled = plain + [word for option in options for word in re.findall(r"-[A-Za-z]*?t(.+)", option)] \
            if into else _last_operands(words)
        plain_copy = program == "cp" and all(map(_SAFE_COPY_OPTION_RE.fullmatch, options))
    if program in ("scp", "rsync"):  # `host:folder`
        filled = [word for word in filled if not re.match(rf"[^/]{{2,}}:|{_UNKNOWN}:", word)]
    # One file is no folder's content, unless it may be the config itself.
    if plain_copy and not any(re.search(r"\w", base) and _may_be([base.lower()], "config.json") for base in (
            re.sub(r"[*?]", _SOME, word.rstrip("/").rsplit("/", 1)[-1]) for word in plain)):
        return []
    return filled


def _last_operands(words):
    """The last operand of a copy, and each before it that may be the last, since what follows it may be
    the value of an option (`rsync a "$D" --exclude b`)."""
    given = [word for word, target in words[1:] if not target]
    plain = [at for at, word in enumerate(given) if word[:1] != "-"]
    found = []
    for at in reversed(plain[1:]):
        found.append(given[at])
        if given[at - 1][:1] != "-" or _NO_VALUE_RE.fullmatch(given[at - 1]):
            break
    return found


def _renamed(program, words):
    """What a move of one operand onto another names first, or None for any other stage."""
    if program not in _RENAMES or any(re.match(r"-[bfinuvT]*t|--t|-(?i:inc|exc|fil)", word) for word, _ in words[1:]):
        return None
    plain = [word for word, target in words[1:] if not target and word[:1] != "-"]
    return plain[0] if len(plain) == 2 else None


def _unpack_fills(program, words):
    """The words that an unpacker may take for the folder it fills: the working one where it names none."""
    given = [word for word, target in words[1:] if not target]
    if program in ("tar", "bsdtar"):
        unpacks = any(_extracts((word, False)) for word in given)
    elif program in ("cpio", "pax"):
        unpacks = any(re.match(r"-[A-Za-z]*[ip]|--e|--p" if program == "cpio" else r"-[A-Za-z]*r", word)
                      for word in given)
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
    if program == "unrar" or program in ("cpio", "pax") and plain:  # `cpio -pd folder`, `pax -rw a folder`
        filled += plain[1:] if program == "unrar" else plain[-1:]
    return filled or ["."]


def _stage_fills(program, words, powershell):
    """The folders that one stage may fill, as it names them."""
    if program in _LEADS or program[:1] in ("", "-") or _UNKNOWN in program:  # `timeout 5 cp -r a b`
        at = next((at for at, (word, target) in enumerate(words)
                   if not target and _program(word) in _COPIES | _UNPACKS), None)
        if at is None:
            return []
        program, words = _program(words[at][0]), words[at:]
    if program in _UNPACKS:
        return _unpack_fills(program, words)
    return _copy_fills(program, words, powershell) if program in _COPIES else []


def _may_fill(text, powershell, above, values, marked):
    """True when a stage of `text` may fill a folder that holds the machine config, and only a change
    of folder or a value that the other rules do not know leads there. `marked` text is from `_as_split`."""
    budget, by_shell = values.budget, marked and not powershell
    text = re.sub(f"[{_IN}{_OUT}]", r";\g<0>;", text)
    text = _REDIRECT_RE.sub(lambda hit: " " if hit[0][-1] not in ">|&" else " > ", text)
    folders, before, fills = {}, (None,), []  # `before`: the folders the last change may have led to
    around, renames = [], "mkdir" not in text  # what stands around a substitution, and holds again after it
    if by_shell:
        text = _WORD_RE.sub(lambda hit: " ".join(_each_spelling(hit[0])) if "{" in hit[0] else hit[0], text)
        text = _OPTION_VALUE_RE.sub(rf"\1{_SOME}", text.replace(",", _SOME))
    for stage in _GROUPS_RE.split(text) if by_shell else re.split(r"[;&|\n(){}]", text):
        budget.check()
        if stage.strip() == _IN:
            around.append((folders, before))
            folders = dict(folders)
            continue
        if stage.strip() == _OUT:
            # A quoted piece that is judged again by itself may hold this end without its start.
            folders, before = around.pop() if around else (folders, before)
            continue
        program, words = _stage_words(stage)
        noted = next((at for at, (word, target) in enumerate(words) if word[0] == "#" and not target), None)
        # A comment is no operand, but a `#` may also have stood in quotes.
        shorter = [words] if noted is None else [words, words[:noted]]
        if program in _MOVES:
            before = tuple(dict.fromkeys(
                folder for some in shorter for folder in _after_move(program, some, before, values)))
            if values.chained:
                folders.clear()
            folders.update((folder, True) for folder in before if folder is not None and (
                _UNKNOWN in folder or _is_above(folder, above, budget.home)))
            continue
        for name, some in itertools.product(
                map(_program, values.each(program)) if _NAMES_RE.search(program) else (program,), shorter):
            for named in dict.fromkeys(_stage_fills(name, some, powershell)):
                # A function or a loop may copy after a change of folder that is written later.
                fills.append((named, [folders, *(one for one, _ in around)] if values.reordered else [
                    tuple(folders)], _renamed(name, some) if renames else None))
    for named, starts, source in fills:
        starts = tuple(dict.fromkeys(itertools.chain.from_iterable(starts)))
        # `mv "$f.tmp" "$f"` puts one file in the place of another.
        file_for_file = source and not starts and all(
            _UNKNOWN in one.rsplit("/", 1)[-1] for one in values.each(source))
        for word in filter(None, values.each(named)):  # an empty one is no folder
            if file_for_file and word == _UNKNOWN:
                continue
            word = _ACCOUNT_RE.sub(_UNKNOWN, word)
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


# What `awk` and `find` do themselves (CLDDEV-397). Each is written out as the command it amounts to
# (`rm -rf`, `sed -i`, the command awk runs) and judged by the rules above, so this can only add refusals.
_SHELL_TOKEN = (r"""(?P<quoted>'[^']*(?:'|\Z)|"(?:ESC[\s\S]|[^"ESC])*(?:"|\Z))|(?P<joined>ESC\r?\n)"""
                r"""|(?P<escaped>ESC[\s\S]?)|(?P<comment>(?<![^\s;&|()])#[^\n]*)"""
                r"""|(?P<redirect>(?:(?<![0-9])[0-9]+)?&?>>?&?[0-9-]?|<+)|(?P<sep>[;&|()\n])|(?P<blank>[ \t\r]+)"""
                r"""|(?P<plain>[^'"ESC;&|()<>\s#0-9]+|[\s\S])""")
_BASH_TOKEN_RE = re.compile(_SHELL_TOKEN.replace("ESC", r"\\"))
_PS_TOKEN_RE = re.compile(_SHELL_TOKEN.replace("ESC", "`"))
_HIDING = str.maketrans("", "", "\"'\\`^")  # what may stand inside a name and hide it
_LEADING_WORDS = frozenset((
    "do", "then", "else", "elif", "if", "while", "until", "time", "!", "{", "}", "sudo", "env", "command", "exec",
    "nohup", "nice", "timeout", "stdbuf", "setsid", "busybox"))
_AWKS = frozenset(("awk", "gawk", "mawk", "nawk"))
_SHELL_NAMES = frozenset(("sh", "bash", "zsh", "dash", "ksh", "pwsh", "powershell"))
_CHANGES_FOLDER = frozenset(("cd", "pushd", "chdir", "sl", "set-location"))
_REMOVERS = frozenset(("rm", "mv", "shred", "truncate", "unlink", "tee", "dd", "chmod", "remove-item", "del"))
_EDITORS = frozenset(("sed", "perl"))  # they change what they are handed with `-i` only
_COPIERS = frozenset(("cp", "ln", "rsync", "install"))  # and these where it is the last word, the target
# What a `find` of the trust files would take. A folder counts only where the action removes a whole tree.
_PROTECTED_FILES = ("verify-trust.json", "verify-trust.json.lock", "config.json")
_PROTECTED_FOLDERS = ("crew", ".claude")
_TRUST_PIECE_RE = re.compile(r"verif|_trust|-trust|trust\.py", re.IGNORECASE)
_SIMPLE_VARIABLE_RE = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")
_AWK_SECONDS, _SHELL_DEPTH = 2.0, 3
_REACH_SECONDS = 4.0  # for reading one command, then it is refused
# The rules above read what is written out here, so it is kept small: past a limit, it is refused.
_LINE_LIMIT, _SHOWN_LIMIT, _FOLDER_LIMIT = 64, 16_384, 1024
_NAME_LIMIT = 255  # the longest a file name is
_TOO_MUCH = ("there is more in this command's awk and find than the trust check judges, and a command it "
             "cannot judge is refused; split it into smaller commands")
_UNREAD_AWK = ("awk builds a command it hands to a shell from pieces the guard cannot read, beside the trust "
               "script's or store's name; write the command out")


def _commands_of(text, powershell, budget):
    """The simple commands of `text`, each a list of `(value, as_written)` words. A redirect and the word it
    names are dropped, and so is a comment."""
    words, value, raw, skip = [], [], [], False
    for hit in (_PS_TOKEN_RE if powershell else _BASH_TOKEN_RE).finditer(text):
        budget.check()
        kind, token = hit.lastgroup, hit[0]
        if kind == "joined":
            continue
        if kind in ("quoted", "escaped", "plain"):
            raw.append(token)
            if kind == "quoted":
                token = token[1:-1] if len(token) > 1 and token[-1] == token[0] else token[1:]
            elif kind == "escaped":
                token = token[1:]
            value.append(token)
            continue
        if raw:
            if not skip:
                words.append(("".join(value), "".join(raw)))
            value, raw, skip = [], [], False
        if kind == "redirect":
            skip = not token[-1].isdigit() and token[-1] != "-"
        elif kind == "sep":
            if words:
                yield words
            words, skip = [], False
    if raw and not skip:
        words.append(("".join(value), "".join(raw)))
    if words:
        yield words


def _program_of(words):
    """`(name, at)` of the program a simple command runs, past assignments, keywords and wrappers."""
    wrapped = False
    for at, (value, _) in enumerate(words):
        name = re.split(r"[\\/]", value)[-1].lower().removesuffix(".exe")
        if scope_data.ASSIGNMENT_RE.match(value):
            continue
        if name in _LEADING_WORDS:
            wrapped = True
        elif not (wrapped and (value.startswith("-") or value[:1].isdigit())):
            return name, at
    return "", len(words)


def _from_folder(value, written, folder):
    """A start path of `find` as written, or joined to `folder` when it is relative to it."""
    if not folder or value[:1] in ("/", "~", "$", "\\", "%") or value[1:2] == ":":
        return written
    joined = folder if value in (".", "./") else f"{folder.rstrip('/')}/{value.removeprefix('./')}"
    return _quoted_path(joined)


def _quoted_path(path):
    return path if re.fullmatch(r"[\w./:~${}*?-]+", path) else '"' + path.replace('"', "") + '"'


def _name_filters(args):
    """The `-name` patterns that every match must meet, or () where `-o`, `!` or a group may get round one."""
    if any(value in ("-o", "-or", "!", "-not", "(", ",") for value, _ in args):
        return ()
    given = [args[at + 1][0] for at, (value, _) in enumerate(args[:-1]) if value in ("-name", "-iname")]
    # A pattern longer than a file name is not read as a filter: reading one takes time with its length squared.
    return [pattern.lower() for pattern in given if len(pattern) <= _NAME_LIMIT]


def _recursive_flag(word):
    """`--recursive`, or a group of short options with `r` among them. String tests: a pattern for this
    backtracks on a long word, past any time limit."""
    letters = word[1:]
    return word == "--recursive" or (word.startswith("-") and letters.isascii() and letters.isalpha()
                                     and "r" in letters.lower())


def _changes_what_it_is_given(run):
    """Whether the command `find -exec` runs, as words, changes the files it is handed. Only its program
    says so: a word it is given (`grep -c mv`) does not."""
    name, at = _program_of(run)
    given = [value for value, _ in run[at + 1:]]
    if name in _COPIERS:
        return given[-1:] == ["{}"]
    if name in _EDITORS:
        return any(re.match(r"-[a-zA-Z]*i|--in-place", word) for word in given)
    return name in _REMOVERS


def _exec_runs(expression, budget):
    """The words each `-exec` of `expression` runs, up to its `;` or `+`, each word read once."""
    run = None
    for value, written in expression:
        budget.check()
        if run is None:
            if value in ("-exec", "-execdir", "-ok", "-okdir"):
                run = []
        elif value in (";", "+"):
            yield run
            run = None
        else:
            run.append((value, written))
    if run:
        yield run


def _find_as(args, folder, budget):
    """The commands that show what a `find` with the words `args` changes."""
    at = 0
    while at < len(args) and re.fullmatch(r"-[HLP]|-O[0-9]?|-D.*", args[at][0]):
        at += 2 if args[at][0] == "-D" else 1
    starts = []
    while at < len(args) and not args[at][0].startswith(("-", "(", "!")):
        starts.append(args[at])
        at += 1
    expression, shown, removes, trees = args[at:], [], False, False
    for index, (value, _) in enumerate(expression):
        budget.check()
        following = expression[index + 1:index + 2]
        if value == "-delete":
            removes = True
        elif value in ("-fprint", "-fprint0", "-fprintf", "-fls") and following:
            shown.append(f"rm -f {following[0][1]}")
    for run in _exec_runs(expression, budget):
        if _changes_what_it_is_given(run):
            removes = True
            trees = trees or any(_recursive_flag(word) for word, _ in run)
    if not removes:
        return shown
    values = [value for value, _ in expression]
    if not trees and "-empty" in values and not {"-o", "-or"} & set(values):
        return shown  # an empty file or folder holds no grant
    protected = _PROTECTED_FILES + (_PROTECTED_FOLDERS if trees else ())
    for pattern in _name_filters(expression):
        budget.check()
        if not any(fnmatch.fnmatchcase(name, pattern) for name in protected):
            return shown
    for value, _ in expression:  # a filter that names the store, wherever `find` starts
        if "verify-t" in value.lower():
            shown.append("rm -f ~/.claude/crew/verify-trust.json")
            break
    paths, size = [], 0
    for value, written in starts or [(".", ".")]:
        budget.check()
        paths.append(_from_folder(value, written, folder))
        size += len(paths[-1])
        if size > _SHOWN_LIMIT:  # what is shown is refused past this, so no more is joined
            break
    return [*shown, "rm -rf " + " ".join(paths)]


def _inplace_words(words):
    """`words` of an awk without the options that load its in-place extension, and True when it had one."""
    out, found, skip = [], False, False
    for at, word in enumerate(words):
        following = words[at + 1] if at + 1 < len(words) else ""
        if skip:
            skip = False
        elif re.fullmatch(r"-[il]|--(?:inc|loa)[a-z]*", word) and re.split(r"[\\/]", following)[-1].startswith(
                "inplace"):
            found = skip = True
        elif re.match(r"(?:-[il]|--(?:inc|loa)[a-z]*=)(?:[^=]*[\\/])?inplace", word):
            found = True
        else:
            out.append(word)
            found = found or bool(re.search(r"@include\s+\"(?:[^\"]*[\\/])?inplace", word))
    return out, found


def _awk_as(args, budget):
    """`(commands, reason)` for an awk with the words `args`: what it rewrites and what it hands a shell."""
    # pylint: disable-next=import-outside-toplevel  # crew_guards is large, and most commands run no awk
    from crew_awk import LATE, MAX_SPELLED, awk_executes, may_run
    from crew_guards import _awk_program  # pylint: disable=import-outside-toplevel
    words, inplace = _inplace_words([value for value, _ in args])
    codes, _ = _awk_program(words)
    program_at = {index for index, _ in codes}
    shown = []
    if inplace:
        programs, kept = {words[index] for index in program_at}, set(words)
        files = [written for value, written in args
                 if value in kept and value not in programs and not value.startswith("-")
                 and not scope_data.ASSIGNMENT_RE.match(value) and not re.search(r"(?:^|/)inplace(?:\.awk)?$", value)]
        if files:
            shown.append("sed -i s/a/b/ " + " ".join(files))
    if not may_run(words):
        return shown, None
    budget.setdefault("spelled", MAX_SPELLED)
    budget.setdefault("deadline", time.monotonic() + _AWK_SECONDS)
    commands, opaque = awk_executes(words, None, budget)
    # What names the trust files: the program and the values it is given, not the files it reads.
    named = bool(_TRUST_PIECE_RE.search(" ".join(words[:max(program_at, default=len(words)) + 1])))
    if opaque == LATE:
        raise _Spent
    if opaque and named:
        return shown, _UNREAD_AWK
    return [*shown, *(one for one in commands if one and (named or "${awk_value}" not in one))], None


def _as_commands(text, powershell, data, budget, awk_budget, depth=0):
    """`(lines, reason)`: what the `awk` and `find` of `text` do, each in the folder the command moved to."""
    lines, moved, values = {}, False, {}
    folder = str(data.get("cwd") or "").replace("\\", "/")

    def known(word):
        budget.check()
        if len(word) > _FOLDER_LIMIT:  # no path is this long, and each name in it could grow it again
            return word
        return _SIMPLE_VARIABLE_RE.sub(lambda hit: values.get(hit[1], hit[0]), word)

    for words in _commands_of(text, powershell, budget):
        name, at = _program_of(words)
        for value, written in words[:at]:
            if scope_data.ASSIGNMENT_RE.match(value):
                key, _, given = written.partition("=")
                if len(given) <= _FOLDER_LIMIT:
                    values[key] = given.strip("\"'")
        args = [(known(value), known(written)) for value, written in words[at + 1:]]
        if name in _CHANGES_FOLDER and args:
            target = args[-1][0]
            absolute = target[:1] in ("/", "~", "$") or target[1:2] == ":"
            joined = target if absolute else f"{folder.rstrip('/')}/{target}"
            folder, moved = joined if len(joined) <= _FOLDER_LIMIT else target, True
            continue
        found, reason = [], None
        if name == "find":
            found = _find_as(args, folder, budget)
        elif name in _AWKS:
            found, reason = _awk_as(args, awk_budget)
        elif name in _SHELL_NAMES and depth < _SHELL_DEPTH:
            inner = next((args[index + 1][0] for index, (value, _) in enumerate(args[:-1])
                          if re.fullmatch(r"-[a-z]*c|-command", value, re.IGNORECASE)), None)
            if inner:
                found, reason = _as_commands(inner, name in ("pwsh", "powershell"), data, budget, awk_budget,
                                             depth + 1)
        if reason:
            return [], reason
        for line in found:  # `find` paths are already joined to the folder
            lines[line if name == "find" or not moved else f"cd {_quoted_path(folder)}\n{line}"] = None
        if len(lines) > _LINE_LIMIT:
            return [], _TOO_MUCH
    return list(lines), None


def _may_reach(command):
    """Whether `command` may name awk or find, however it is quoted or continued. String work only: every
    command is asked, a large one included."""
    plain = command.replace("\\\r\n", "").replace("\\\n", "").replace("`\r\n", "").replace("`\n", "")
    plain = plain.translate(_HIDING).lower()
    return "awk" in plain or "find" in plain


def reach_refusal(data, first, guard):
    """Why a command that every other rule allowed is refused for what its `awk` or `find` does, or None.
    Past the time limit, or on any error, it is refused."""
    command = data["tool_input"]["command"]
    try:
        if not _may_reach(command):
            return None
        first.end = first.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        own = scope_data.Budget()  # its own time: what the earlier passes took refuses nothing here
        own.end = time.monotonic() + _REACH_SECONDS
        tool = data["tool_name"]
        lines, reason = _as_commands(guard["_strip_heredocs"](command, tool, "prose"), tool != "Bash", data, own, {})
        own.check()
        if reason or not lines:
            return reason
        shown = "\n".join(lines)
        if len(shown) > _SHOWN_LIMIT:
            return _TOO_MUCH
        if shown == command:
            return None
        return guard["trust_refusal"]({**data, "tool_name": "Bash", "tool_input": {"command": shown},
                                       "derived": True}, first)
    except _Spent:
        return ("the trust check ran out of time reading what awk or find would change, and a command it cannot "
                "judge is refused; split it into smaller commands")
    except Exception as exc:  # pylint: disable=broad-except
        return (f"the trust check could not read what awk or find would change ({type(exc).__name__}), and a "
                "command it cannot judge is refused; run that command by itself")


# An in-place edit of a build or repository control file (CLDDEV-409): by `sed -i` or `perl -i`, or a file that sed
# writes itself. It is refused by the file's name, whatever the edit says; the Edit tool shows such a change.
EDIT_REFUSAL = "it edits a build or repository control file in place, which is refused"
_CONTROL_FOLDERS = frozenset((".git", ".husky", ".githooks", ".mvn", ".cargo"))
_CONTROL_TYPES = (
    "props", "targets", "tasks", "overridetasks", "sln", "slnx",
    "rsp", "nuspec", "mk", "cmake", "ninja", "gradle", "kts")
_PROJECT_TYPES = ("csproj", "vbproj", "fsproj", "vcxproj", "proj")
_CONTROL_FILES = (
    "nuget.config", "global.json", "makefile", "gnumakefile", "makefile.inc", "cmakelists.txt", "cmakepresets.json",
    "cmakeuserpresets.json", "package.json", ".npmrc", ".pnpmfile.cjs", ".yarnrc", ".yarnrc.yml", "binding.gyp",
    "pom.xml", "gradle.properties", "cargo.toml", "build.rs", ".git", ".gitconfig", ".gitattributes", ".gitmodules")
_CONTROL_RE = re.compile(
    r".*\.[^.]*proj(?:\.user)?|.*\.(?:" + "|".join(_CONTROL_TYPES) + r")|makefile\..+|"
    + "|".join(map(re.escape, _CONTROL_FILES)))
_BUILDS = frozenset((
    "dotnet", "msbuild", "nuget", "make", "gmake", "nmake", "cmake", "ninja", "npm", "npx", "pnpm", "yarn", "gradle",
    "gradlew", "mvn", "mvnw", "cargo"))
_PLACES = frozenset((
    "cp", "mv", "install", "ln", "rsync", "copy-item", "move-item", "rename-item", "copy", "cpi", "move",
    "mi", "ren", "rni"))
_PLACE_OPTION_RE = re.compile(r"(?:--target-directory|-t|(?i:-destination|-newname))(?:[=:](.*))?")
_SEDS = frozenset(("sed", "gsed"))
_HANDS_ON = frozenset(("find", "xargs", "gxargs", "parallel", "wsl", "doas"))
_NEST_LIMIT = 40
_TARGET_DIR = frozenset(("cp", "mv", "install", "ln"))
_KNOWN_PROGRAMS = _SEDS | _SHELL_NAMES | _PLACES | _BUILDS | {"perl", "eval", "find"}
_VALUE_MARK = "\ue1f4"  # in a word: a value that is not known
_INNER_RE = re.compile(r"\$\{_\ue1f5([0-9]+)\}")
_VALUE_MARK_RE = re.compile(r"\$\{[^{}]*\}|\$(?:\w+:)?\w+|\$[@*#?!$-]|[$`]")
_WILD_RE = re.compile(rf"[*?\[\]{_VALUE_MARK}]")
# The text outside double quotes, and in them, in pieces that hold at most one thing to act on.
_LIFT = (r"""(?P<escaped>ESC[\s\S]?)|(?P<ansi>\$'(?:[^'\\]|\\[\s\S])*'?)|(?P<single>'[^']*'?)|(?P<double>\$?")"""
         r"""|(?P<comment>(?<![^\s;&|()])#[^\n]*)|(?P<opens>[$<>@]?\()|(?P<closes>\))|(?P<tick>`)"""
         r"""|[^ESC$'"#<>@()`]+|[\s\S]""")
_LIFT_QUOTED = r"""(?P<escaped>ESC[\s\S]?)|(?P<double>")|(?P<opens>\$\()|(?P<tick>`)|[^ESC"$`]+|[\s\S]"""
_LIFT_BASH = re.compile(_LIFT.replace("ESC", r"\\")), re.compile(_LIFT_QUOTED.replace("ESC", r"\\"))
_LIFT_PS = re.compile(_LIFT.replace("ESC", "`")), re.compile(_LIFT_QUOTED.replace("ESC", "`"))
_ESCAPED_RE = re.compile(r"\\([\\\"$`])")


def _control_name(path):
    """Whether `path` as written names a project or control file, or something in a folder of such files."""
    parts = []
    for part in path.replace("\\", "/").lower().split("/"):
        part = part if part.strip() in (".", "..") else part.rstrip(". ")
        if part.strip() == "..":
            del parts[-1:]
        elif part.strip() not in ("", "."):
            parts.append(part)
    return bool(parts) and (not _CONTROL_FOLDERS.isdisjoint(parts[:-1]) or (
        len(parts[-1]) <= _NAME_LIMIT and bool(_CONTROL_RE.fullmatch(parts[-1]))))


def _lifted(text, powershell, budget):
    """`text` with a numbered value in place of each substitution, what each of those runs (with its own
    substitutions lifted), and whether a quote was left open."""
    outside, inside = _LIFT_PS if powershell else _LIFT_BASH
    inner, frames, out, quoted, at, still_open = [], [], [], False, 0, False
    while at < len(text):
        budget.check()
        hit = (inside if quoted else outside).match(text, at)
        kind, token, at = hit.lastgroup, hit[0], hit.end()
        ticked = bool(frames) and frames[-1][2] == "`"
        if kind == "double":
            quoted = not quoted
            out.append('"')
        elif kind == "ansi":  # no `$`, which would read as a variable
            out.append("'" + _WRITES_RE.sub(_written, token[2:]).strip("'").replace("'", "") + "'")
        elif kind == "opens" and token == "(" and not frames:
            out.append(token)  # a group: its commands stand in the text
        elif kind == "opens" or kind == "tick" and not ticked:
            if len(frames) >= _NEST_LIMIT:
                raise _Spent
            frames.append((out, quoted, token))
            out, quoted = [], False
        elif kind in ("closes", "tick") and frames and ticked == (kind == "tick"):
            ran = "".join(out)
            out, quoted, opened = frames.pop()
            if opened == "(":
                out.append(f"({ran})")
            else:
                inner.append(ran)
                out.append(f"${{_\ue1f5{len(inner) - 1}}}")
        else:
            still_open = still_open or kind == "single" and (len(token) < 2 or token[-1] != "'")
            out.append(token)
    while frames:  # not closed: what it holds may run all the same
        budget.check()
        inner.append("".join(out))
        out, _, _ = frames.pop()
        still_open = True
    return "".join(out), inner, still_open or quoted


def _past(script, at, end, budget, brackets=False):
    """The place after the next `end` in a sed script. With `brackets`, one in `[ ]` does not count."""
    while True:
        budget.check()
        if at >= len(script):
            raise ValueError("the script does not end")
        if script[at] == "\\":
            at += 2
        elif script[at] == end:
            return at + 1
        elif brackets and script[at] == "[":
            closed = script.find("]", at + 2 + (script[at + 1:at + 2] == "^"))
            if closed < 0:
                raise ValueError("the brackets do not end")
            at = closed + 1
        else:
            at += 1


def _sed_writes(script, budget):
    """The files that the commands of a sed script write: after `w`, `W` and the `w` flag of `s`."""
    names, at = [], 0
    while at < len(script):
        budget.check()
        command, at = script[at], at + 1
        if command == "/":
            at = _past(script, at, "/", budget, True)
        elif command == "\\":
            at = _past(script, at + 1, script[at:at + 1], budget, True)
        elif command in "sy":
            end = script[at:at + 1]
            at = _past(script, _past(script, at + 1, end, budget, command == "s"), end, budget)
            if command == "s":
                at = re.compile("[gpiImMe0-9]*").match(script, at).end()
        elif command in "aic":
            at = re.compile(r"(?:[^\\\n]|\\[\s\S])*").match(script, at).end()
        elif command in "wWrR#:btT":
            hit = re.compile(r"[^\n;]*" if command in ":btT" else r"[^\n]*").match(script, at)
            at = hit.end()
            if command in "wW":
                names.append(hit[0].strip())
    return names


def _sed_files(args, budget):
    """`(targets, scripts)` of a sed with the words `args`: what it edits in place and what its scripts write."""
    scripts, operands, place, by_option, skip = [], [], False, False, None
    options = True
    for word in args:
        budget.check()
        if skip is not None:
            if skip == "e":
                scripts.append(word)
            skip = None
        elif not options:
            operands.append(word)
        elif word == "--":
            options = False
        elif word.startswith("--"):
            name, given, value = word[2:].partition("=")
            place = place or bool(name) and "in-place".startswith(name)
            option = _sed_option(name)
            by_option = by_option or option in ("e", "f")
            if option == "e" and given:
                scripts.append(value)
            skip = option if option and not given else None
        elif len(word) > 1 and word[0] == "-":
            for index, letter in enumerate(word[1:], 2):
                budget.check()
                if letter in "iI":
                    place = True
                    break
                if letter in "efl":
                    by_option = by_option or letter != "l"
                    if index == len(word):
                        skip = letter
                    elif letter == "e":
                        scripts.append(word[index:])
                    break
        elif word:
            operands.append(word)
    if not by_option:
        scripts, operands = operands[:1], operands[1:]
    written = []
    for script in scripts:
        budget.check()
        try:
            written.extend(_sed_writes(script, budget))
        except ValueError:
            written.extend(re.findall(r"""[wW][ \t]+([^\s;}'"]+)""", script))
    written = [name for name in dict.fromkeys(written) if name not in ("", "/dev/stdout", "/dev/stderr")]
    return (operands if place else None), written


def _sed_option(name):
    """The short spelling of a long option that takes a value."""
    if name and ("expression".startswith(name) or "line-length".startswith(name)):
        return name[0]
    return "f" if len(name) >= 2 and "file".startswith(name) else ""


def _perl_files(args, budget):
    """What a perl with the words `args` edits in place, or None where it edits nothing."""
    place, by_option = False, False
    at = 0
    while at < len(args) and len(args[at]) > 1 and args[at][0] == "-" and args[at] != "--":
        budget.check()
        word, index, at = args[at], 1, at + 1
        while index < len(word):
            budget.check()
            letter, index = word[index], index + 1
            if letter in "0l":
                digits = r"(?:[xX][0-9A-Fa-f]*|[0-7]*)" if letter == "0" else "[0-7]*"
                index = re.compile(digits).match(word, index).end()
            elif letter in "eE":
                by_option, at = True, at + (index == len(word))
                break
            elif letter == "i":
                place = True
                break
            elif letter in "mMIFCDxVd":
                at += letter == "I" and index == len(word)
                break
    at += args[at:at + 1] == ["--"]
    return (args[at:] if by_option else args[at + 1:]) if place else None


def _name_kind(path):
    """`control` or `unread` for a path as written, or None for another file."""
    path = _VALUE_MARK_RE.sub(_VALUE_MARK, path).replace("\\", "/")
    parts = path.split("/")
    last = parts[-1] or "".join(parts[-2:-1])
    if re.search(r"~[0-9]", path) or ":" in re.sub(r"\A[a-zA-Z]:", "", path) or len(last) > _NAME_LIMIT:
        return "unread"
    if _control_name(path):
        return "control"
    last = last.lower()
    if not _WILD_RE.search(last):
        return None
    ending = _WILD_RE.split(last)[-1]
    if "." in ending and _control_name("x" + ending):
        return "control"
    pattern = last.replace(_VALUE_MARK, "*")
    literal = re.sub(r"\[[^\]]*\]|[*?]", "", pattern)
    kind = pattern.rpartition(".")[2] if "." in pattern else ""
    if _WILD_RE.search(kind) and re.sub(r"\[[^\]]*\]|[*?]", "", kind) and any(
            fnmatch.fnmatchcase(one, kind) for one in _CONTROL_TYPES + _PROJECT_TYPES):
        return "control"
    if any(fnmatch.fnmatchcase(one, pattern) for one in _CONTROL_FILES) and _VALUE_MARK not in last:
        return "control" if len(literal) > 2 and pattern[0] != "*" else "unread"
    return None if "." in ending else "unread"


class _Edits:
    """What the commands of one text edit in place, and what stands beside them."""

    def __init__(self, budget, cwd):
        self.budget, self.start, self.values = budget, cwd, {}
        self.previous = cwd
        self.edited, self.unread, self.control, self.beside, self.placed = False, None, None, None, None

    def reason(self):
        """Why the commands that were read are refused, or None."""
        named = self.control
        if named is None and self.unread is not None and self.beside is not None:
            named = self.unread
        if named is None and self.edited and self.placed is not None:
            named = self.placed
        if named is None:
            return None
        shown = "".join(one for one in _INNER_RE.sub("$(..)", named) if one.isprintable())
        shown = shown if len(shown) <= 80 else shown[:77] + "..."
        return (f"{EDIT_REFUSAL} ({shown or 'a file it does not name'}). "
                "Make the change with the Edit tool, where it is shown")

    def read(self, text, powershell, folders, depth=0):
        """Read the commands of `text`, which stands in one of `folders`."""
        if depth > _SHELL_DEPTH:
            raise _Spent
        text, inner, unsplit = _lifted(text, powershell, self.budget)
        pending = dict(enumerate(inner))
        self._stages(text, powershell, folders, depth, pending)
        while pending:
            self.budget.check()
            self._stages(pending.popitem()[1], powershell, folders, depth, pending, 1)
        if unsplit and self.edited:
            self.unread = self.unread or "text with an open quote"
            self._beside(re.sub(r"""["'`;&|()<>]""", " ", text).split())

    def _stages(self, text, powershell, folders, depth, pending, level=0):
        """Read a substitution in the folder of the command around it."""
        if level > _NEST_LIMIT:
            raise _Spent
        previous = self.previous
        for words in _commands_of(text, powershell, self.budget):
            self.budget.check()
            for _, written in words:
                self.budget.check()
                for index in _INNER_RE.findall(written):
                    self.budget.check()
                    if int(index) in pending:
                        self._stages(pending.pop(int(index)), powershell, folders, depth, pending, level + 1)
            folders = self._command(words, powershell, folders, depth)
        self.previous = previous

    def _known(self, word):
        if len(word) > _FOLDER_LIMIT or "$" not in word:
            return word
        return _SIMPLE_VARIABLE_RE.sub(lambda hit: self.values.get(hit[1], hit[0]), word)

    def _command(self, words, powershell, folders, depth):
        """Take in one simple command, and return the folders that the next one may stand in."""
        for value, written in words:
            self.budget.check()
            if not scope_data.ASSIGNMENT_RE.match(value):
                break
            key, _, given = value.partition("=")
            self.values[key] = given if len(given) <= _FOLDER_LIMIT else "$_"
        values = [value if powershell or '"' not in written else _ESCAPED_RE.sub(r"\1", value)
                  for value, written in words]
        name, at = _program_of(words)
        name = re.sub(r"\.(?:cmd|bat)\Z", "", name)
        if name in _CHANGES_FOLDER and at + 1 < len(words):
            return self._moved(values[-1], folders)
        if name not in _KNOWN_PROGRAMS:
            name, at = self._handed_on(values, name, at)
        if name == "find":
            self._find(values, at, powershell, folders, depth)
        else:
            self._run(name, at, values, powershell, folders, depth)
        return folders

    def _run(self, name, at, values, powershell, folders, depth):
        """Read a program and report whether it edits the names supplied by find."""
        args = values[at + 1:]
        self._beside(values)
        if name in _SEDS or name == "perl":
            return self._edit(name, args, values[:at], folders)
        if name in _BUILDS and not {"-v", "-V"} & set(values[:at]):
            self.beside = self.beside or name
        elif name in _PLACES:
            self._place(name, args, folders)
        elif name == "eval":
            self.read(" ".join(args), powershell, folders, depth + 1)
        elif name in _SHELL_NAMES:
            given = next((index for index, word in enumerate(args) if re.fullmatch(
                r"-[a-z]*c|-command", word, re.IGNORECASE)), None)
            if given is not None:
                shell = name in ("pwsh", "powershell")
                while not shell and given + 1 < len(args) and args[given + 1].startswith(("-", "+")):
                    self.budget.check()
                    given += 1
                self.read(" ".join(args[given + 1:] if shell else args[given + 1:given + 2]), shell, folders, depth + 1)
        return False

    def _handed_on(self, values, name, at):
        """The program given to a wrapper, or the move in git mv."""
        names = [re.split(r"[\\/]", value)[-1].lower().removesuffix(".exe") for value in values]
        if name == "git":
            index = at + 1
            while values[index:index + 1] == ["-C"]:
                self.budget.check()
                index += 2
            return ("mv", index) if values[index:index + 1] == ["mv"] else (name, at)
        if name in _HANDS_ON or not _LEADING_WORDS.isdisjoint(names[:at]):
            start = at + 1
        else:
            return name, at
        for index in range(start, len(names)):
            self.budget.check()
            if names[index] in _KNOWN_PROGRAMS:
                return names[index], index
        return name, at

    def _moved(self, target, folders):
        """The folders after a `cd` to `target`, which may not last, so the first one stays."""
        last, self.previous = self.previous, folders[-1]
        if target == "-":
            return tuple(dict.fromkeys((self.start, last)))
        target = self._known(target).replace("\\", "/")
        folder = target if re.match(r"[/~$]|[A-Za-z]:", target) else f"{folders[-1]}/{target}"
        folder = posixpath.normpath(folder)
        if len(folder) > _FOLDER_LIMIT:  # only what decides is kept
            folder = (".git/" if _control_name(folder) else "") + folder[-_FOLDER_LIMIT // 2:]
        return tuple(dict.fromkeys((self.start, folder)))

    def _kind(self, word, folders):
        """The kind of a target, in each folder and each way that it may be read."""
        kinds = set()
        for text in dict.fromkeys((word, self._known(word))):
            self.budget.check()
            text = re.sub(r"\$\{[^{}]*\}", _VALUE_MARK, text).replace("{}", _VALUE_MARK)
            spelled = _written_out(text, self.budget) if "{" in text else [text]
            for one in spelled if spelled is not None else ["$"]:
                self.budget.check()
                own = re.match(r"[/~$\\]|[A-Za-z]:", one)
                kinds.update(_name_kind(one if own else f"{folder}/{one}") for folder in folders)
        return "control" if "control" in kinds else "unread" if "unread" in kinds else None

    def _beside(self, values):
        """Note a project or control file that a word names."""
        if self.beside is not None:
            return
        for value in values:
            self.budget.check()
            for one in dict.fromkeys((value, value.partition("=")[2])):
                self.budget.check()
                if one and not re.search(r"\s", one) and _control_name(one):
                    self.beside = one
                    return

    def _find(self, values, at, powershell, folders, depth):
        """Read every action, sharing the starting paths and name tests."""
        start = at + 1
        while start < len(values) and re.fullmatch(r"-[HLP]|-O[0-9]?|-D.*", values[start]):
            self.budget.check()
            start += 2 if values[start] == "-D" else 1
        end = start
        while end < len(values) and not values[end].startswith(("-", "!", "(")):
            self.budget.check()
            end += 1
        roots = values[start:end]
        self._beside(values[:end])
        expression = values[end:]
        patterns = self._patterns(expression)
        supplied = False
        for run in _exec_runs(zip(expression, expression), self.budget):
            self.budget.check()
            action = ["find"]
            for value, _ in run:
                self.budget.check()
                action.append(value)
            name, index = self._handed_on(action, "find", 0)
            if self._run(name, index, action, powershell, folders, depth):
                supplied = True
        if supplied:
            # A -name matches only the basename. Check the directory component of every
            # join once per root, and its final component once per pattern.
            self._targets(roots, folders)
            for root in roots:
                self.budget.check()
                if self._kind(root + "/x", folders) == "control":
                    self._targets([root + "/" + (patterns[0] if patterns else "$_")], folders)
                    break
            self._targets(patterns or ["$_"], folders)

    def _patterns(self, expression):
        """Positive name tests and other words beside a find action."""
        patterns, beside, running = [], [], False
        for index, value in enumerate(expression):
            self.budget.check()
            if running:
                running = value not in (";", "+")
            elif value in ("-exec", "-execdir", "-ok", "-okdir"):
                running = True
            elif index and expression[index - 1] in ("-name", "-iname", "-path", "-ipath"):
                if index >= 2 and expression[index - 2] in ("!", "-not"):
                    continue
                if expression[index + 1:index + 2] == ["-prune"]:
                    continue
                beside.append(value)
                if expression[index - 1] in ("-name", "-iname"):
                    patterns.append(value)
            else:
                beside.append(value)
        self._beside(beside)
        return patterns

    def _edit(self, name, args, before, folders):
        """Take in a sed or a perl with the words `args`, where `before` runs it."""
        if name in _SEDS:
            files, written = _sed_files(args, self.budget)
        else:
            files, written = _perl_files(args, self.budget), []
        if files is None and not written:
            return False
        self.edited = True
        targets = [*(files or ()), *written]
        names = [re.split(r"[\\/]", value)[-1].lower() for value in before]
        supplied = files is not None and "find" in names and ("{}" in targets or not files)
        if supplied:
            targets = [target for target in targets if target != "{}"]
        elif files is not None and {"xargs", "gxargs", "parallel"} & set(names):
            targets.append("$_")  # what it reads from the pipe
        self._targets(targets, folders)
        return supplied

    def _targets(self, targets, folders):
        for target in targets:
            self.budget.check()
            kind = self._kind(target, folders)
            if kind == "control" and self.control is None:
                self.control = target
            elif kind == "unread" and self.unread is None:
                self.unread = target

    def _place(self, name, args, folders):
        """Take in a copy, a move or a link: the name that it gives, and for a link the one it has too."""
        plain, given, take = [], [], False
        for word in args:
            self.budget.check()
            hit = _PLACE_OPTION_RE.fullmatch(word)
            if name not in _TARGET_DIR and word.startswith("-t"):
                hit = None
            if take:
                given.append(word)
                take = False
            elif hit:
                take = hit[1] is None
                if not take:
                    given.append(hit[1])
            elif name in _TARGET_DIR and word.startswith("-t") and len(word) > 2:
                given.append(word[2:])
            elif word and not word.startswith("-"):
                plain.append(word)
        if name == "ln":
            given.extend(plain)
        elif name not in _TARGET_DIR and name != "rsync":
            given.extend(plain[1:])
        elif not given:
            given.extend(plain[-1:])
        for word in given:
            self.budget.check()
            if self.placed is None and word and "control" in (
                    self._kind(word, folders), self._kind(word.rstrip("/\\") + "/x", folders)):
                self.placed = word


def _edit_text(text, guard):
    """A quoted body printed by cat alone is data in either reading."""
    if "<<" in text:
        opened = guard["_HEREDOC_OPEN_RE"].search(text)
        if opened and text[:opened.start()].strip() == "cat" and not opened[4].strip():
            tabs = r"\t*" if opened[1] else ""
            end = re.compile("^" + tabs + opened[3] + "$", re.MULTILINE).search(text, opened.end())
            if end:
                return text[end.end():]
    return text


_BODY_OPEN = re.compile(r"""(?<!<)<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|\\?([^\s'"\\;&|<>()]+))""")


def _edit_readings(readings, budget):
    """Also read each text without its here-document bodies, but for those on a line that names a shell."""
    for text in readings:
        budget.check()
        yield text
        if "<<" not in text:
            continue
        lines = iter(text.split("\n"))
        kept = []
        for line in lines:
            budget.check()
            kept.append(line)
            runs = "<<" in line and not _SHELL_NAMES.isdisjoint(re.findall(r"\w+", line.lower()))
            for hit in _BODY_OPEN.finditer(line):
                budget.check()
                for body in lines:
                    budget.check()
                    end = body.rstrip("\r")
                    if (end.lstrip("\t") if hit[1] else end) == (hit[2] or hit[3] or hit[4]):
                        break
                    if runs:
                        kept.append(body)
                else:
                    break
        outside = "\n".join(kept)
        if outside != text:
            yield outside


def edit_refusal(readings, data, budget, guard):
    """Why a command that every other rule allowed is refused for an in-place edit, or None. Past the time limit,
    or on any error, it is refused."""
    try:
        plain = re.sub(r"[\\`]\r?\n", "", data["tool_input"]["command"]).translate(_HIDING).lower()
        if "sed" not in plain and "perl" not in plain:
            return None
        budget.end = budget.end or time.monotonic() + scope_data._READING_SECONDS  # pylint: disable=protected-access
        cwd = str(data.get("cwd") or ".").replace("\\", "/")
        # Only a spelling supplied by the command makes a name unread.
        cwd = re.sub(r"~(?=[0-9])|:", "_", cwd)
        for powershell in (False,) if data["tool_name"] == "Bash" else (True, False):
            for text in _edit_readings(readings, budget):
                budget.check()
                edits = _Edits(budget, cwd)
                edits.read(_edit_text(text, guard), powershell, (cwd,))
                budget.check()
                reason = edits.reason()
                if reason:
                    return reason
        return None
    except _Spent:
        return ("the trust check ran out of time reading what sed or perl would edit in place, and a command it cannot "
                "judge is refused; split it into smaller commands")
    except Exception as exc:  # pylint: disable=broad-except
        return (f"the trust check could not read the in-place edit by sed or perl ({type(exc).__name__}), and a "
                "command it cannot judge is refused; run that command by itself")
