"""The folders that hold the verify gate's trust files, judged from a command's text (CLDDEV-397).

`refusal` answers for a command that every other rule allowed: it is refused when it removes, moves or
empties such a folder (the user-level `.claude` folder, and each folder above it). It only adds refusals.
It reads words once, left to right, with string tests and patterns that cannot backtrack. It runs nothing.
"""
import fnmatch
import os
import re
import time

import scope_data
import verify_trust

_SECONDS = 4.0
_DEPTH = 3
_PATH_CHARS = 4096
_PARTS = 64
_NAME_CHARS = 255
_VALUES = 16

_REASON = ("it removes, moves or empties a folder that holds the verify gate's trust files; only a person at a "
           "terminal may do that")
_LATE = ("the trust check ran out of time reading what this command removes or moves, and a command it cannot "
         "judge is refused; split it into smaller commands")

_TOKEN = (r"""(?P<single>'[^']*(?:'|\Z))|(?P<double>"[^"ESC]*(?:ESC[\s\S][^"ESC]*)*(?:"|ESC?\Z))|(?P<joined>ESC\r?\n)"""
          r"""|(?P<escaped>ESC[\s\S]?)|(?P<comment>(?<![^\s;&|()])#[^\n]*)"""
          r"""|(?P<redirect>(?:(?<![0-9])[0-9]+)?&?>>?&?[0-9-]?|<+)|(?P<sep>[;&|()\n])|(?P<blank>[ \t\r]+)"""
          r"""|(?P<plain>[^'"ESC;&|()<>\s#0-9]+|[\s\S])""")
_BASH_TOKEN_RE = re.compile(_TOKEN.replace("ESC", r"\\"))
_PS_TOKEN_RE = re.compile(_TOKEN.replace("ESC", "`"))

_LEADING = frozenset((
    "do", "then", "else", "elif", "if", "while", "until", "time", "!", "{", "}", "sudo", "doas", "env", "command",
    "exec", "nohup", "nice", "ionice", "timeout", "stdbuf", "setsid", "busybox", "winpty", "builtin", "export",
    "local", "declare", "readonly", "&", "."))
_WRAPPERS = frozenset(("sudo", "doas", "env", "nice", "ionice", "timeout", "stdbuf", "xargs", "parallel"))
_REMOVE = frozenset(("rm", "rmdir", "rd", "del", "erase", "ri", "remove-item", "unlink", "shred", "truncate"))
_TRASH = frozenset(("trash", "trash-put"))
_MOVE = frozenset(("mv", "move", "move-item", "mi", "ren", "rename", "rni", "rename-item"))
_SHELLS = frozenset(("sh", "bash", "zsh", "dash", "ksh"))
_PS_SHELLS = frozenset(("pwsh", "powershell"))
_CHANGE = frozenset(("cd", "pushd", "popd", "chdir", "sl", "set-location", "push-location", "pop-location"))
_LISTERS = frozenset(("ls", "dir", "gci", "get-childitem", "get-item", "gi", "find"))
_KNOWN = (_REMOVE | _TRASH | _MOVE | _SHELLS | _PS_SHELLS | _CHANGE | _LISTERS
          | {"find", "rsync", "robocopy", "tar", "cmd", "eval", "awk", "gawk", "mawk", "nawk", "xargs"})
# A command without one of these, as a word once quotes and escapes are dropped, is not read at all.
_HINT_RE = re.compile(r"(?<![\w-])(?:rm|rmdir|rd|mv|move|mi|ren|rni|rename|ri|del|erase|find|rsync|robocopy|shred|"
                      r"trash|trash-put|truncate|unlink|remove-item|move-item|rename-item)(?![\w-])")
_METHOD_HINTS = ("--remove-files", "io.directory", ".delete(", ".moveto(")
_HIDING = str.maketrans("", "", "\"'\\`^")

# Parameters of the PowerShell commands read here whose next word is their value.
_PS_VALUED = ("-path", "-literalpath", "-destination", "-filter", "-include", "-exclude", "-erroraction", "-ea",
              "-warningaction", "-errorvariable", "-newname", "-credential", "-stream", "-depth")

_VARIABLE_RE = re.compile(r"\$(?:\{((?:[Ee][Nn][Vv]:)?\w+)\}|((?:[Ee][Nn][Vv]:)?\w+))|%(\w+)%")
_JOIN_RE = re.compile(r"""\(\s*Join-Path\s+(?:-Path\s+)?([^\s()]+)\s+(?:-ChildPath\s+)?([^\s()]+)\s*\)""", re.I)
_PROFILE_RE = re.compile(r"""\[(?:System\.)?Environment\]::GetFolderPath\(\s*['"]UserProfile['"]\s*\)""", re.I)
_DOTNET_RE = re.compile(r"""\[(?:System\.)?IO\.Directory\]::(?:Delete|Move)\(\s*([^,()\n]+)""", re.I)
_METHOD_RE = re.compile(r"""\(\s*(?:Get-Item|gi)\s+([^()\s][^()\n]*)\)\s*\.(?:Delete|MoveTo)\(""", re.I)
_DRIVE_RE = re.compile(r"/(?:mnt/|cygdrive/)?([a-z])(?=/|\Z)")
# The head of a PowerShell assignment, and the pieces of what it assigns. Each is matched at one place.
_CAST_RE = re.compile(r"\[[\w.]+(?:\[[\w.,]*\])?\]")
_TARGET_RE = re.compile(r"\$\{?[\w:.?\[\]]*\}?,?")
_OPERATOR_RE = re.compile(r"(?:\+|-|\*|/|%|\?\?)?=")
_PIECE_RE = re.compile(r"""'[^']*'?|"[^"]*"?|\+|[^'"+]+""")


class _Late(Exception):
    pass


class _Found(Exception):
    pass


def _norm(path, folder):
    """`path` as a tuple of lower-case names from the root, or None where it cannot be placed."""
    if len(path) > _PATH_CHARS:
        return None
    path = path.replace("\\", "/").lower()
    if path.startswith("//?/"):
        path = path[4:]
    if os.name == "nt":
        hit = _DRIVE_RE.match(path)
        if hit:
            path = hit[1] + ":/" + path[hit.end():]
    if path.startswith("/"):
        parts = []
    elif path[1:2] == ":":
        parts, path = [path[:2]], path[2:]
    elif folder is None:
        return None
    else:
        parts = list(folder)
    for name in path.split("/"):
        if os.name == "nt" and name not in (".", ".."):
            name = name.rstrip(". ")
        if name in ("", "."):
            continue
        if name == "..":
            if parts and not parts[-1].endswith(":"):
                parts.pop()
        elif len(parts) > _PARTS:
            return None
        else:
            parts.append(name)
    return tuple(parts)


def _name_matches(pattern, name, dots):
    """Whether one name of a path, which may hold wildcards, may be `name`. `dots`: a leading wildcard
    also takes a name that begins with a dot."""
    if pattern == name:
        return True
    if len(pattern) > _NAME_CHARS:
        return False
    if re.fullmatch(r"claude~[0-9]+", pattern):
        return name == "." + "claude"
    if "*" not in pattern and "?" not in pattern and "[" not in pattern:
        return False
    if name.startswith(".") and not dots and not pattern.startswith("."):
        return False
    while "**" in pattern:
        pattern = pattern.replace("**", "*")
    if pattern.count("*") > 6:
        pattern = "*"
    return fnmatch.fnmatchcase(name, pattern)


class _Protected:
    """The trust files and every folder above them."""

    def __init__(self):
        paths = []
        try:
            paths.append(verify_trust.store_path())
        except verify_trust.TrustError:
            paths.append(os.path.join(os.path.expanduser("~"), "." + "claude", "cr" + "ew", "verify-trust.json"))
        machine = verify_trust.optional_machine_config_path()
        if machine:
            paths.append(machine)
        self.home = _norm(os.path.expanduser("~"), ()) or ()
        files, folders = {}, {}
        for path in paths:
            for one in (path, os.path.realpath(path)):
                parts = _norm(os.path.abspath(one), ())
                if not parts:
                    continue
                files[parts] = None
                if parts[-1] == "verify-trust.json":
                    files[(*parts[:-1], "verify-trust.json.lock")] = None
                for count in range(len(parts)):
                    folders[parts[:count]] = None
        self.files, self.folders = tuple(files), tuple(folders)

    @staticmethod
    def may_be(parts, items, dots):
        """The members of `items` that the path `parts` may name."""
        return [item for item in items
                if len(item) == len(parts) and all(map(_name_matches, parts, item, (dots,) * len(parts)))]


class _Reader:
    def __init__(self, protected, end, dots):
        self.protected, self.end, self.dots = protected, end, dots
        # `extra` holds what a PowerShell line may also give a name. It is only ever added to, and read
        # beside `values`, never in place of it.
        self.values, self.extra = {}, {}

    def check(self):
        if time.monotonic() > self.end:
            raise _Late

    # words

    def _expand(self, text, folder):
        """What `text` may stand for once the variables that are known are put in."""
        found = self._filled(text, folder, self.values)
        if not self.extra:
            return found
        merged = dict(self.values)
        for name, more in self.extra.items():
            merged[name] = tuple(dict.fromkeys((*more, *merged.get(name, ()))))
        return tuple(dict.fromkeys((*found, *self._filled(text, folder, merged))))

    def _filled(self, text, folder, values):
        home = "/".join(("", *self.protected.home)) if not (
            self.protected.home and self.protected.home[0].endswith(":")) else "/".join(self.protected.home)
        here = None if folder is None else (
            "/".join(folder) if folder and folder[0].endswith(":") else "/".join(("", *folder)))
        results, at = [""], 0
        for hit in _VARIABLE_RE.finditer(text):
            self.check()
            name = (hit[1] or hit[2] or hit[3]).lower().removeprefix("env:")
            if name in ("home", "userprofile", "homepath"):
                found = (home,)
            elif name == "homedrive":
                found = ("",)
            elif name == "pwd" and here is not None:
                found = (here or "/",)
            else:
                found = values.get(name) if not hit[3] else None
            found = found or (hit[0],)
            piece = text[at:hit.start()]
            results = [one + piece + value for one in results for value in found][:_VALUES]
            at = hit.end()
            if len(results[0]) > _PATH_CHARS:
                return ()
        return tuple(one + text[at:] for one in results)

    def paths(self, word, folder, powershell):
        """The paths, each a tuple of names, that the word `(value, raw)` may name."""
        value, raw = word
        if len(value) > _PATH_CHARS:
            return []
        texts = (value,) if raw.startswith("'") else self._expand(value, folder)
        found = []
        for text in texts:
            if text == "~" or text.startswith(("~/", "~\\")):
                text = "/".join(self.protected.home) + text[1:]
                if not (self.protected.home and self.protected.home[0].endswith(":")):
                    text = "/" + text
            elif raw.startswith("~+"):
                continue
            spellings = [text]
            if "{" in text and not powershell:
                spellings = _braces(text)
            for spelled in spellings:
                self.check()
                parts = _norm(spelled, folder)
                if parts is not None:
                    found.append(parts)
        return found

    def takes(self, parts, recursive, keep=None):
        """True when removing or moving `parts` takes a trust file with it. `keep`: a test of a name
        that the command's own filters leave in place."""
        files = self.protected.may_be(parts, self.protected.files, self.dots)
        folders = self.protected.may_be(parts, self.protected.folders, self.dots) if recursive else []
        if keep is None:
            return bool(files or folders)
        last = parts[-1] if parts else ""
        if "*" in last or "?" in last:
            return any(not keep(item[-1:]) for item in files + folders if item)
        return bool(files) or any(not keep(item[len(folder):]) for folder in folders
                                  for item in self.protected.files if item[:len(folder)] == folder)

    # commands

    def judge(self, text, powershell, folder, depth=0):
        """Raises `_Found` when `text`, run from `folder`, removes or moves a protected folder."""
        if powershell:
            text = _PROFILE_RE.sub("$HOME", text)
            text = _JOIN_RE.sub(lambda hit: _joined(hit[1], hit[2]), text)
            for pattern in (_DOTNET_RE, _METHOD_RE):
                for hit in pattern.finditer(text):
                    self.check()
                    for words, _ in self._commands("x " + hit[1].strip(), True):
                        for word in words[1:2]:
                            self._refuse_each(word, folder, True, True)
        folders, listed = [], []
        for words, separator in self._commands(text, powershell):
            self.check()
            if words:
                folder = self._command(words, powershell, folder, depth, listed)
            if separator == "(":
                folders.append(folder)
            elif separator == ")" and folders:
                before = folders.pop()
                folder = folder if powershell else before
            elif separator in (";", "\n", "&"):
                listed.clear()

    def _commands(self, text, powershell):
        """`(words, separator)` for each simple command of `text`; a word is `(value, raw)`."""
        words, value, raw, skip = [], [], [], False
        for hit in (_PS_TOKEN_RE if powershell else _BASH_TOKEN_RE).finditer(text):
            kind, token = hit.lastgroup, hit[0]
            if kind == "joined":
                continue
            if kind in ("single", "double", "escaped", "plain"):
                raw.append(token)
                if kind in ("single", "double"):
                    token = token[1:-1] if len(token) > 1 and token[-1] == token[0] else token[1:]
                elif kind == "escaped":
                    token = token[1:]
                value.append(token)
                continue
            self.check()
            if raw:
                if not skip:
                    words.append(("".join(value), "".join(raw)))
                value, raw, skip = [], [], False
            if kind == "redirect":
                skip = not token[-1].isdigit() and token[-1] != "-"
            elif kind == "sep":
                yield words, token
                words, skip = [], False
        if raw and not skip:
            words.append(("".join(value), "".join(raw)))
        yield words, "\n"

    def _program(self, words, powershell, assigned):
        """`(name, at)` of what a simple command runs; assignments before it are noted. In PowerShell the
        command an assignment takes its value from is run, so it is read: `words[at]` loses the head, and
        `assigned` gets `(head, names, words)` to be noted once the command has been judged."""
        wrapper, at = False, 0
        while at < len(words):
            self.check()
            value, raw = words[at]
            if powershell and raw.lstrip("{")[:1] in ("$", "["):
                following = words[at + 1][0] if at + 1 < len(words) else ""
                plain = raw.startswith("$") and ("=" in value or following.startswith("="))
                head, names = words[at:at + _VALUES] if plain else [], []
                start = self._unassign(words, at, names)
                if start is not None:
                    at = start
                    assigned.append((head, names, words[at:at + _VALUES]))
                    # A string, a variable, a type or a list is a value, not a command.
                    if at >= len(words) or words[at][1][:1] in ("'", '"', "$", "[", "@"):
                        break
                    value, raw = words[at]
            name = re.split(r"[\\/]", value)[-1].lower().removesuffix(".exe") if value != "." else "."
            following = words[at + 1][0] if at + 1 < len(words) else ""
            if powershell and raw.startswith("$") and ("=" in value or following.startswith("=")):
                if not assigned:
                    assigned.append((words[at:at + _VALUES], [], []))
                break
            if not powershell and scope_data.ASSIGNMENT_RE.match(value):
                key, _, given = value.partition("=")
                self._set(key.rstrip("+"), (given, raw.partition("=")[2]))
            elif name in _LEADING or name.startswith("{") and len(name) == 1:
                wrapper = wrapper or name in _WRAPPERS
            elif not wrapper or name in _KNOWN:
                return name.lstrip("{"), at
            at += 1
        return "", len(words)

    def _unassign(self, words, at, names):
        """Step over each `[type]$name =` head from `words[at]`. Gives the index of what is assigned, with
        that word cut to it, or None where there is no assignment. `names` gets those that take the value
        as it is: not `+=` and the like."""
        found, pos = False, None
        while at < len(words):
            self.check()
            value, raw = words[at]
            if pos is None:
                pos = len(value) - len(value.lstrip("{"))
            following = words[at + 1][0] if at + 1 < len(words) else ""
            end = pos
            while cast := _CAST_RE.match(value, end):
                end = cast.end()
            if end > pos and end == len(value) and following[:1] in ("$", "["):
                at, pos = at + 1, None
                continue
            target = _TARGET_RE.match(value, end)
            if not target:
                break
            end = target.end()
            operator = _OPERATOR_RE.match(value, end)
            if not operator:
                if end < len(value):
                    break
                if target[0].endswith(",") and following[:1] == "$":
                    at, pos = at + 1, None
                    continue
                operator = _OPERATOR_RE.match(following)
                if not operator:
                    break
                at, value, end = at + 1, following, 0
                raw = words[at][1]
            if raw[:operator.end()] != value[:operator.end()]:
                break
            found = True
            if operator[0] == "=":
                names.append(target[0])
            pos = operator.end()
            if pos == len(value):
                at, pos = at + 1, None
        if not found:
            return None
        if pos and at < len(words):
            words[at] = (words[at][0][pos:], words[at][1][pos:])
        return at

    def _set(self, name, word, folder=None):
        if len(word[0]) > _PATH_CHARS or len(self.values) > 64:
            return
        self.values[name.lower()] = self._stands_for(word, folder, lambda one, at: self._filled(one, at, self.values))

    @staticmethod
    def _stands_for(word, folder, expand):
        value, raw = word
        if raw.startswith("'"):
            return (value,)
        if value == "~" or value.startswith(("~/", "~\\")):
            value = "$HOME" + value[1:]
        return tuple(expand(value, folder))

    def _note(self, head, names, given):
        """Note one assignment line. `head`: the words of a plain `$name = value`, which sets the name.
        `names` and `given`: every name the line may set and its value, which are only added."""
        rest = _split(given)
        word = _value_of(given, rest, _added(given))
        found = ()
        if word and len(word[0]) <= _PATH_CHARS:
            found = self._stands_for(word, None, self._expand)
        if head:
            self._assign_ps(head)
        for name in names[-_VALUES:]:
            name = name.rstrip(",").lstrip("$").strip("{}").lower()
            if head and self.values.get(name) == found:
                continue  # the plain reading already holds it, and a later one may replace it
            if found and name != "null" and (name in self.extra or len(self.extra) <= 64):
                self.extra[name] = tuple(dict.fromkeys((*self.extra.get(name, ()), *found)))[:_VALUES]

    def _assign_ps(self, words):
        name, equals, given = " ".join(value for value, _ in words[:_VALUES]).partition("=")
        if not equals:
            return
        rest = [word for word in re.split(r"[ \t]+", given.strip()) if word]
        added = None
        if len(rest) > 1 and rest[1] == "+":  # a joined string is not its first part
            added = "".join(word for word in rest if word != "+")
        word = _value_of(words, rest, added)
        if word:
            self._set(name.strip().lstrip("$").lower(), word)

    def _refuse_each(self, word, folder, powershell, recursive, keep=None):
        value, raw = word
        pieces = [word]
        if powershell and "," in value and raw[:1] not in ("'", '"'):
            pieces = [(piece, piece) for piece in value.split(",") if piece]
        for piece in pieces:
            for parts in self.paths(piece, folder, powershell):
                if self.takes(parts, recursive, keep):
                    raise _Found

    def _command(self, words, powershell, folder, depth, listed):
        """Judge one simple command and give the folder that the next one runs from."""
        if words[0][0].lower() == "for" and len(words) > 3 and words[2][0] == "in":
            found = []
            for word in words[3:3 + _VALUES]:
                found += ["/".join(("", *parts)) if not (parts and parts[0].endswith(":")) else "/".join(parts)
                          for parts in self.paths(word, folder, powershell)]
            self.values[words[1][0].lower()] = tuple(found[:_VALUES])
            return folder
        assigned, kept = [], dict(self.values) if powershell else None
        after = self._run(words, powershell, folder, depth, listed, assigned)
        if not assigned:
            return after
        # An assignment line moves no folder, and what it runs replaces no value.
        self.values = kept
        for one in assigned:  # after the command, which read the values from before
            self._note(*one)
        return folder

    def _run(self, words, powershell, folder, depth, listed, assigned):
        original = list(words) if powershell else words
        name, at = self._program(words, powershell, assigned)
        args = words[at + 1:]
        if name in _CHANGE:
            return self._moved(name, args, folder, powershell)
        if name in ("xargs", "parallel"):
            inner = next((index for index, (value, _) in enumerate(args)
                          if re.split(r"[\\/]", value)[-1] in _REMOVE | _MOVE | _TRASH), None)
            if inner is not None:
                recursive = args[inner][0].endswith(tuple(_MOVE)) or _recursive(args[inner + 1:], False)
                self._from_list(listed, recursive)
            return folder
        if listed and powershell:  # what an earlier stage listed, so this is read before this one lists
            self._piped(original, listed)
        if name in _LISTERS or any(value.lower() in ("where-object", "?") for value, _ in original[:1]):
            self._list(name, original, args, folder, powershell, listed)
        if name in _REMOVE | _TRASH:
            self._remove(name, args, folder, powershell)
        elif name in _MOVE:
            self._move(args, folder, powershell)
        elif name == "find":
            self._find(args, folder, powershell)
        elif name in ("rsync", "robocopy", "tar"):
            self._sync(name, args, folder, powershell)
        elif depth < _DEPTH:
            self._nested(name, args, folder, powershell, depth)
        return folder

    def _moved(self, name, args, folder, powershell):
        if name in ("popd", "pop-location"):
            return None
        plain = [word for word in args if word[0][:1] != "-" and word[0].lower() != "/d"]
        if not plain:
            return None if args else self.protected.home
        found = self.paths(plain[0], folder, powershell)
        return found[0] if found else None

    def _nested(self, name, args, folder, powershell, depth):
        inner, shell = None, powershell
        if name in _SHELLS or name in _PS_SHELLS:
            shell = name in _PS_SHELLS
            for index, (value, _) in enumerate(args):
                if re.fullmatch(r"-[a-z]{0,8}c|-com[a-z]{0,8}", value, re.I):
                    rest = args[index + 1:]
                    inner = rest[0][0] if len(rest) == 1 or not shell else " ".join(raw for _, raw in rest)
                    break
        elif name == "eval" or name in ("iex", "invoke-expression"):
            inner = " ".join(value for value, _ in args)
        elif name == "cmd":
            at = next((index for index, (value, _) in enumerate(args)
                       if value.lower().lstrip("/") in ("c", "k")), None)
            if at is not None:
                rest = args[at + 1:]
                inner = rest[0][0] if len(rest) == 1 else " ".join(raw for _, raw in rest)
                # cmd keeps a backslash as it is, which the PowerShell reading does too.
                shell = True
        elif name in ("awk", "gawk", "mawk", "nawk"):
            self._awk(args, folder, depth)
        if inner:
            self.judge(inner, shell, folder, depth + 1)

    def _awk(self, args, folder, depth):
        """Each text that an awk program hands to `system` as one literal string."""
        for value, _ in args:
            at = value.find("system(")
            while at >= 0:
                self.check()
                start = at + len("system(")
                if value[start:start + 1] == '"':
                    end = value.find('"', start + 1)
                    if end > 0:
                        self.judge(value[start + 1:end], False, folder, depth + 1)
                at = value.find("system(", start)

    def _remove(self, name, args, folder, powershell):
        operands, recursive, filters, excludes, ended = [], name in _TRASH, [], [], False
        valued = None
        for value, raw in args:
            self.check()
            low = value.lower()
            if valued:
                if valued in ("-filter", "-include"):
                    filters += low.split(",")
                elif valued == "-exclude":
                    excludes += low.split(",")
                elif valued in ("-path", "-literalpath"):
                    operands.append((value, raw))
                valued = None
            elif not ended and value == "--":
                ended = True
            elif not ended and value[:1] == "-" and len(value) > 1:
                flag, _, given = low.partition(":")
                recursive = recursive or _recursive([(value, raw)], powershell)
                if powershell:
                    full = next((one for one in _PS_VALUED if len(flag) > 2 and one.startswith(flag)), None)
                    if full and not given:
                        valued = full
            elif re.fullmatch(r"/[a-z?](?::.*)?", low) and name in ("rd", "rmdir", "del", "erase"):
                recursive = recursive or low == "/s"
            else:
                operands.append((value, raw))
        keep = None
        if filters or excludes:
            keep = _keeper(filters, excludes)
        for word in operands:
            self._refuse_each(word, folder, powershell, recursive, keep)

    def _move(self, args, folder, powershell):
        operands, named, into, valued = [], [], False, None
        for value, raw in args:
            low = value.lower()
            if valued:
                if valued in ("-path", "-literalpath"):
                    named.append((value, raw))
                valued = None
            elif value[:1] == "-" and len(value) > 1:
                if powershell:
                    flag = low.partition(":")[0]
                    valued = next((one for one in _PS_VALUED if len(flag) > 2 and one.startswith(flag)), None)
                    into = into or valued == "-destination"
                elif low.startswith("--target-directory") or re.fullmatch(r"-[a-z]{0,6}t", low):
                    into = True
                    valued = None if "=" in value else "-destination"
            elif not re.fullmatch(r"/-?[a-z]", low):
                operands.append((value, raw))
        if named:
            sources = named
        elif into or len(operands) < 2:
            sources = operands
        else:
            sources = operands[:1] if powershell else operands[:-1]
        for word in sources:
            self._refuse_each(word, folder, powershell, True)

    def _sync(self, name, args, folder, powershell):
        values = [value.lower() for value, _ in args]
        plain = [word for word in args if word[0][:1] != "-"]
        if name == "tar":
            if "--remove-files" in values:
                for word in plain:
                    self._refuse_each(word, folder, powershell, True)
            return
        if name == "robocopy":
            plain = [word for word in args if not re.fullmatch(r"/[A-Za-z]+(?::.*)?", word[0])]
            spared = values[values.index("/xd") + 1:] if "/xd" in values else []
            keep = _keeper([], spared) if spared else None
            if "/mir" in values or "/purge" in values:
                for word in plain[1:2]:
                    self._refuse_each(word, folder, powershell, True, keep)
            if "/move" in values or "/mov" in values:
                for word in plain[:1]:
                    self._refuse_each(word, folder, powershell, "/move" in values)
            return
        spared = []
        for index, value in enumerate(values):
            if value == "--exclude":
                spared += values[index + 1:index + 2]
            elif value.startswith("--exclude="):
                spared.append(value[10:])
        spared = {one.strip("/") for one in spared}
        plain =[word for word in plain if word[0].lower().strip("/") not in spared]
        if any(value.startswith("--delete") or value == "--del" for value in values) and len(plain) > 1:
            keep = _keeper([], sorted(spared)) if spared else None
            self._refuse_each(plain[-1], folder, powershell, True, keep)
        if "--remove-source-files" in values:
            for word in plain[:-1]:
                self._refuse_each(word, folder, powershell, True)

    def _find(self, args, folder, powershell):
        """Raises `_Found` when a `find` with `args` removes or moves a trust file or a folder above one."""
        at = 0
        while at < len(args) and re.fullmatch(r"-[HLP]|-O[0-9]?|-D", args[at][0]):
            at += 2 if args[at][0] == "-D" else 1
        starts = []
        while at < len(args) and not args[at][0].startswith(("-", "(", "!")):
            starts.append(args[at])
            at += 1
        expression = [value for value, _ in args[at:]]
        removes, trees, run = "-delete" in expression, False, None
        for value in expression:
            self.check()
            if run is None:
                run = [] if value in ("-exec", "-execdir", "-ok", "-okdir") else None
            elif value in (";", "+"):
                program = next((re.split(r"[\\/]", one)[-1] for one in run
                                if re.split(r"[\\/]", one)[-1] in _REMOVE | _MOVE | _TRASH), None)
                if program and run and re.split(r"[\\/]", run[0])[-1] not in ("echo", "printf", "grep"):
                    removes = True
                    trees = trees or program in _MOVE | _TRASH or _recursive([(one, one) for one in run], False)
                run = None
            else:
                run.append(value)
        if removes and self._reaches(starts or [(".", ".")], expression, folder, powershell, trees):
            raise _Found

    def _reaches(self, starts, expression, folder, powershell, trees):
        """Whether a `find` from `starts` takes a trust file, or with `trees` a folder above one."""
        simple = not {"-o", "-or", "!", "-not", "(", ","} & set(expression)
        options = {}
        for flag, value in zip(expression, expression[1:]):
            options.setdefault(flag, []).append(value)
        kinds = set(options.get("-type", []) + options.get("-xtype", []))
        if simple and ("-empty" in expression or kinds == {"l"}):
            return False
        names = [one.lower() for one in options.get("-name", []) + options.get("-iname", [])]
        paths = [one.lower() for flag in ("-path", "-ipath", "-wholename") for one in options.get(flag, [])]
        low = max((int(one) for one in options.get("-mindepth", []) if one.isdigit() and len(one) < 6), default=0)
        high = min((int(one) for one in options.get("-maxdepth", []) if one.isdigit() and len(one) < 6),
                   default=_PARTS)
        items = [(item, True) for item in self.protected.files]
        if trees:
            items += [(item, False) for item in self.protected.folders]
        for word in starts:
            for start in self.paths(word, folder, powershell):
                for item, is_file in items:
                    self.check()
                    depth = len(item) - len(start)
                    if depth < 0 or not self.protected.may_be(start, (item[:len(start)],), self.dots):
                        continue
                    if simple:
                        if not low <= depth <= high:
                            continue
                        if kinds == {"f"} and not is_file or kinds == {"d"} and (is_file or not trees):
                            continue
                        name = item[-1] if item else ""
                        if any(len(one) <= _NAME_CHARS and not fnmatch.fnmatchcase(name, one) for one in names):
                            continue
                        shown = "/".join((word[0].rstrip("/").lower(), *item[len(start):]))
                        if any(len(one) <= _NAME_CHARS and one.count("*") <= 6
                               and not fnmatch.fnmatchcase(shown, one) for one in paths):
                            continue
                    return True
        return False

    # pipelines

    def _list(self, name, words, args, folder, powershell, listed):
        """Note what a listing names, for a later command of the same pipeline that removes what it reads."""
        if name == "find":
            expression = [value for value, _ in args]
            starts = []
            for word in args:
                if word[0].startswith(("-", "(", "!")):
                    break
                starts.append(word)
            if self._reaches(starts or [(".", ".")], expression, folder, powershell, True):
                listed.append((True, False))
            return
        if name not in _LISTERS:
            text = " ".join(value.lower() for value, _ in words)
            if ".name" in text or ".extension" in text:
                listed.clear()
            return
        flags = [value.lower() for value, _ in args if value[:1] == "-"]
        if powershell:
            if any(one.startswith(("-filt", "-inc", "-exc", "-na")) for one in flags):
                return
            deep = any(one.startswith("-r") or one.startswith("-s") for one in flags)
            files = any(one.startswith("-file") for one in flags)
        else:
            deep = any("r" in one[1:] for one in flags if not one.startswith("--"))
            files = False
        if files and not deep:
            return
        operands = [word for word in args if word[0][:1] != "-"] or [(".", ".")]
        for word in operands:
            value, raw = word
            own = name in ("gi", "get-item") or not powershell and any("d" in one for one in flags)
            if not own and not value.rstrip("/\\").endswith("*"):
                word = (value.rstrip("/\\") + "/*", raw)
            for parts in self.paths(word, folder, powershell):
                if self.takes(parts, True):
                    listed.append((True, files))

    def _from_list(self, listed, recursive):
        if any(recursive or files for _, files in listed):
            raise _Found

    def _piped(self, words, listed):
        """A PowerShell command that removes or moves what the pipeline gives it."""
        low = [value.lower().lstrip("{") for value, _ in words]  # a lone `{` is left empty
        self._stage(words, low, listed, False)
        self._stage(words, _bare_words(words), listed, True)

    def _stage(self, words, low, listed, heads):
        """One reading `low` of a stage. `heads`: `$name =` may come before its command."""
        at = next((index for index, one in enumerate(low) if one in _REMOVE | _MOVE), None)
        # Only the stage's own command, past `% {`: a word it is given (`Select-String mv`) removes nothing.
        if at is None or not all(
                one in ("", "%", "foreach-object", "foreach", "&") or one[:1] == "-"
                or heads and (_OPERATOR_RE.fullmatch(one)
                              or _TARGET_RE.fullmatch(one) and _OPERATOR_RE.match(low[index + 1]))
                for index, one in enumerate(low[:at])):
            return
        rest =[one for one in low[at + 1:] if one[:1] != "-" and one not in ("{", "}")]
        if low[at] in _MOVE:
            raise _Found
        if all(one.startswith("$_") or one in ("silentlycontinue", "stop", "ignore") for one in rest):
            self._from_list(listed, _recursive(words[at + 1:], True))


def _head_end(value):
    """Where a word goes on after the `{`, type casts and `$name=` heads it begins with."""
    pos = len(value) - len(value.lstrip("{"))
    while True:
        end = pos
        while cast := _CAST_RE.match(value, end):
            end = cast.end()
        target = _TARGET_RE.match(value, end)
        operator = target and _OPERATOR_RE.match(value, target.end())
        if not operator:
            return end
        pos = operator.end()


def _bare_words(words):
    """Each word in lower case without its heads; a quoted value is no command."""
    found, value_next = [], False
    for value, raw in words:
        pos = _head_end(value)
        quoted = (pos or value_next) and raw[pos:pos + 1] in ("'", '"')
        found.append("\0" if quoted else value[pos:].lower())
        value_next = bool(pos and pos == len(value) or _OPERATOR_RE.fullmatch(value))
    return found


def _split(words):
    text = " ".join(value for value, _ in words).strip()
    return [word for word in re.split(r"[ \t]+", text) if word]


def _value_of(words, rest, added):
    """The `(value, raw)` that `rest`, the words after an `=`, give; `added`: their sum, if they are one."""
    if not rest:
        return None
    if rest[0].lower() == "join-path":
        plain = [word for word in rest[1:] if word[:1] != "-"]
        if len(plain) < 2:
            return None
        rest = [plain[0].rstrip("\\/") + "/" + plain[1]]
    elif added is not None:
        rest = [added]
    single =any(raw.startswith("'") and value == rest[0] for value, raw in words)
    return rest[0], "'" if single and "$" in rest[0] else rest[0]


def _added(words):
    """The one string that `a + "b" + $null` gives, or None where `words` do not begin with such a sum."""
    parts, plus, open_plus = [""], False, False
    for index, (_, raw) in enumerate(words):
        pieces = _PIECE_RE.findall(raw)
        if index and not (open_plus or pieces[:1] == ["+"]):
            break
        for piece in pieces:
            open_plus = piece == "+"
            if open_plus:
                plus = True
                parts.append("")
            elif piece[:1] in ("'", '"'):
                parts[-1] += piece[1:-1] if len(piece) > 1 and piece[-1] == piece[0] else piece[1:]
            else:
                parts[-1] += piece.replace("`", "")
    if not plus or not parts[0]:
        return None
    return "".join(part for part in parts if part.lower() != "$null")


def _recursive(args, powershell):
    for value, _ in args:
        low = value.lower().partition(":")[0].rstrip("}")  # `-Recurse}` closes a block
        if not low.startswith("-"):
            continue
        if low in ("--recursive", "-rf", "-fr") or len(low) > 1 and "-recurse".startswith(low):
            return True
        letters = low[1:]
        if not powershell and letters.isascii() and letters.isalpha() and "r" in letters:
            return True
    return False


def _keeper(filters, excludes):
    """A test of the names that lead to an item: True when `-Filter`/`-Include`/`--exclude` leave it."""
    spared = [one.strip("/\"'") for one in excludes[:64] if len(one) <= _NAME_CHARS]
    wanted = [one.strip("\"'") for one in filters[:64] if len(one) <= _NAME_CHARS]

    def keep(names):
        if any(fnmatch.fnmatchcase(name, one) for name in names for one in spared):
            return True
        return bool(wanted) and not any(fnmatch.fnmatchcase(names[-1], one) for one in wanted)
    return keep


def _braces(text):
    """The words a brace list gives; a long one reads as a wildcard."""
    begin = text.find("{")
    end = text.find("}", begin + 1)
    if begin < 0 or end < 0:
        return [text]
    inner = text[begin + 1:end]
    if "{" in inner or "," not in inner or text.count("{") > 3 or inner.count(",") > 32:
        return [text[:begin] + "*" + text[end + 1:]]
    return [one for piece in inner.split(",") for one in _braces(text[:begin] + piece + text[end + 1:])]


def _joined(first, second):
    return f'"{first.strip(chr(34) + chr(39)).rstrip(chr(92) + "/")}/{second.strip(chr(34) + chr(39))}"'


def refusal(data, guard):
    """Why a payload is refused for what it does to a folder that holds the trust files, or None. `guard`
    holds scope_guard.py's own names. Past the time limit, or on any error, it is refused."""
    command = data["tool_input"]["command"]
    try:
        plain = command.translate(_HIDING).lower()
        if not (_HINT_RE.search(plain) or any(hint in plain for hint in _METHOD_HINTS)):
            return None
        powershell = data["tool_name"] != "Bash"
        reader = _Reader(_Protected(), time.monotonic() + _SECONDS, powershell or "dotglob" in plain)
        cwd = str(data.get("cwd") or os.getcwd())
        if "<<" in command:
            command = guard["_strip_heredocs"](command, data["tool_name"], "prose")
        reader.judge(command, powershell, _norm(cwd, None))
    except _Found:
        return _REASON
    except _Late:
        return _LATE
    except Exception as exc:  # pylint: disable=broad-except
        return (f"the trust check could not read what this command removes or moves ({type(exc).__name__}), and a "
                "command it cannot judge is refused; run that command by itself")
    return None
