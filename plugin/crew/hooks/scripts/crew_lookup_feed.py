"""CLDDEV-395: one more reading for the cloud guard.

`fed_lookup` follows what a `command -v` prints through the compound commands
around it. It only ever adds a refusal. The cloud guard asks it after the
lexer has judged every command, on a Bash line where the command-word reading
found nothing; the lexer may have found something of its own.
"""
import crew_guards

# pylint: disable=protected-access

_PIPES = ("|", "|&")
_OPENERS = {"{": "}", "if": "fi", "for": "done", "while": "done",
            "until": "done", "select": "done", "case": "esac"}
_CLOSERS = frozenset(_OPENERS.values())
# Words that may stand before a command, or before the command a shell is.
_LEADS = frozenset(("then", "do", "else", "elif", "!", "time", "-p", "coproc"))
_SHELL_LEADS = _LEADS | frozenset(("{", "sudo", "env", "nohup", "exec",
                                   "command"))


def _asks_interpreter(words):
    """The interpreter a `command -v`/`-V` in `words` looks up, or None."""
    if not words or crew_guards._dequote(words[0]) != "command":
        return None
    at = 1
    while at < len(words) and crew_guards._LOOKUP_OPTS_RE.match(words[at]):
        at += 1
    if at == 1:
        return None
    for word in words[at:]:
        name = crew_guards._head_name(crew_guards._dequote(word))
        if crew_guards._interp_family(name) is not None:
            return name
    return None


def _to_nowhere(meta):
    """True when the command's standard output leaves the pipe."""
    return any(r["fd"] in ("", "1") and (r["op"] or "").lstrip("&").startswith(">")
               and not (r["op"] == ">&" and r["target"] == "1")
               for r in meta["redirs"])


def _reads_commands(words):
    """True for a shell that takes its commands from standard input."""
    at = 0
    while at < len(words) and (words[at] in _SHELL_LEADS
                               or crew_guards._FALLBACK_ASSIGN_RE.match(words[at])):
        at += 1
    if at == len(words):
        return False
    head = crew_guards._head_name(crew_guards._dequote(words[at]))
    if head not in crew_guards._GATE_SHELLS:
        return False
    for word in words[at + 1:]:
        if not word.startswith("-"):
            return "-s" in words[at + 1:]  # a script file, unless `-s`
        if not word.startswith("--") and "c" in word:
            return False
    return True


class _Splitter(crew_guards._CommandSplitter):
    """The splitter, with each substitution's commands kept as a list of
    their own: what they print goes into a word, not down the outer pipe. It
    reads with a closer only for a substitution."""

    def __init__(self, text):
        super().__init__(text)
        self.lines = []  # (commands, metas), one per substitution

    def _read(self, closer):
        start = len(self.commands)
        super()._read(closer)
        if closer is not None:
            self.lines.append((self.commands[start:], self.metas[start:]))
            del self.commands[start:], self.metas[start:]


class _Walk:
    """The commands of one line in order, with the groups open around each."""

    def __init__(self):
        self.groups = []      # [closer, name looked up, function name]
        self.open = {}        # closer -> how many are open
        self.levels = []      # [subshell nest, name looked up]
        self.functions = {}   # function name -> the interpreter it looks up
        self.pipes = {}       # subshell nest -> what its pipeline carries

    def push(self, closer, function=None):
        self.groups.append([closer, None, function])
        self.open[closer] = self.open.get(closer, 0) + 1

    def close(self, closer):
        """What the group `closer` ends prints; a function's body prints
        nothing where it is defined."""
        found = None
        while self.open.get(closer):
            top, name, function = self.groups.pop()
            self.open[top] -= 1
            found = found or name
            if function is not None:
                if found:
                    self.functions[function] = found
                found = None
            elif self.groups and found:
                self.groups[-1][1] = self.groups[-1][1] or found
            if top == closer:
                break
        return found

    def note(self, name, nest):
        """`name` was printed here: every group around it prints it too."""
        if self.groups:
            self.groups[-1][1] = self.groups[-1][1] or name
        if not self.levels or self.levels[-1][0] < nest:
            self.levels.append([nest, name])

    def leave(self, nest):
        """What the subshells that ended before this command printed."""
        found = None
        while self.levels and self.levels[-1][0] > nest:
            found = self.levels.pop()[1] or found
        if found and nest > 1 and (not self.levels or self.levels[-1][0] < nest):
            self.levels.append([nest, found])
        return found


def _function_name(words, meta, following):
    """The name this command starts defining, and how many words that took."""
    if words[0] == "function" and len(words) > 1:
        return crew_guards._dequote(words[1]), 2
    if len(words) == 1 and meta["after"] == "(" and following[:1] == ["{"]:
        return crew_guards._dequote(words[0]), 1
    return None, 0


def _walk(commands, metas):
    """The interpreter whose looked-up path a shell reads, or None."""
    walk, pending = _Walk(), None
    for index, (words, meta) in enumerate(zip(commands, metas)):
        piped, nest = meta["before"] in _PIPES, meta["nest"]
        # A subshell that just closed hands on what it printed.
        if meta["before"] == "(":
            walk.leave(nest - 1)  # a new subshell: the last one is done
        left = walk.leave(nest)
        if not piped:
            walk.pipes.pop(nest, None)
        elif left:
            walk.pipes[nest] = left
        if nest in walk.pipes and _reads_commands(words):
            return walk.pipes[nest]
        following = commands[index + 1] if index + 1 < len(commands) else []
        function, at = _function_name(words, meta, following)
        if function is not None:
            pending = function
        closed = False
        while at < len(words):
            word = words[at]
            if word in _CLOSERS and walk.open.get(word) \
                    and (word == "esac" or not (walk.groups[-1][0] == "esac"
                                                and meta["after"] == ")")):
                found = walk.close(word)
                if found:
                    walk.pipes.setdefault(nest, found)
                closed = True
                break
            if word in _OPENERS:
                walk.push(_OPENERS[word], pending)
                pending = None
                at = len(words) if word in ("case", "for", "select") else at + 1
            elif word in _LEADS:
                at += 1
            else:
                break
        if closed or at >= len(words):
            continue
        rest = words[at:] if at else words
        name = _asks_interpreter(rest) \
            or walk.functions.get(crew_guards._dequote(rest[0]))
        if name is not None and not _to_nowhere(meta):
            walk.note(name, nest)
            walk.pipes[nest] = name
    return None


def fed_lookup(text):
    """The interpreter whose `command -v` output a shell reads on a line that
    also uses a variable or computes a value, or None. A line the splitter
    cannot read gives None, which leaves the other readings' answer."""
    if "command" not in text or "|" not in text \
            or not ("$" in text or "`" in text):
        return None
    splitter = _Splitter(text)
    try:
        splitter.split()
    except (crew_guards._Unsure, RecursionError):
        return None
    for commands, metas in splitter.lines + [(splitter.commands, splitter.metas)]:
        found = _walk(commands, metas)
        if found is not None:
            return found
    return None
