"""Reads for scope_guard.py which part of a Bash command is only data (CLDDEV-253).

The guard's trust rules judge a command by its text, so a search for the auto-owner key, a
folder listed beside a copy, or a file saved and never run read as the change they mention.
What is only data is found here, and nothing is run:

* `without_reads`: the command without the pipelines that only read and print.
* `without_saved_data`: the command without here-document bodies that are only data.
* `ONE_FILE_RE`, `syntax_check_index`: a wildcard's files are checked, not run.
* `blank_message_literals`: the command without its literal commit and PR messages.

A command is read only when all of it is plain: literal words, `$NAME`, separators and
simple redirects. Anything else (a substitution, subshell, brace, comment, `$_`, `!`, an
unquoted backslash, `&>`, `|&`, a newline inside quotes, a builtin that changes what a later
word runs) gives no reading, and the guard then judges the whole command as before. Every
list here is an allowlist: what is not on it is not data.
"""
import ast
import builtins
import re
import warnings

TEXT_ONLY_LIMIT = 50_000  # characters of a command read here or by the text-only rule
ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_QUOTE_RE = re.compile(r"[\"'\\]")
GIT_TEXT_SUBCOMMANDS = frozenset({"log", "show", "diff", "status", "ls-files", "rev-parse",
                                   "blame"})
PROSE_EXTENSIONS = frozenset({"md", "txt", "json", "yml", "yaml", "log", "csv", "html",
                               "diff", "patch"})
HEREDOC_OPEN_RE = re.compile(r"<<(-?)[ \t]*(['\"])([A-Za-z_][A-Za-z0-9_]*)\2([^\n]*)\n")
_QUIET_REDIRECT = r"(?:[12]?>&[12]|(?:&|[12])?>>?[ \t]*/dev/null)(?=[ \t\n;&|]|$)"
QUIET_RE = re.compile(r"(?<!\S)" + _QUIET_REDIRECT)
# The whole name or nothing: `$ab` read as `$a` and `b` too makes a failed match exponential.
_VAR = r"\$(?:[A-Za-z]\w*(?!\w)|\{[A-Za-z]\w*\})"
_PLAIN_TOKEN_RE = re.compile(
    rf"""(?P<skip>[ \t]+|{_QUIET_REDIRECT})"""
    r"""|(?P<sep>&&|\|\||;(?![;&])|\|(?!&)|&(?!>)|\n)"""
    r"""|(?P<redirect>\d?(?:>>?|<)(?![<>&(|]))"""
    rf"""|(?P<word>(?:(?:[\w./:=,+@%~^*?-]|'[^'\n]*'|{_VAR}"""
    rf"""|"(?:[^"\\$`!\n]|\\[^\n]|{_VAR}|\$(?=["|) \\]))*")+|[\]\[])(?=[ \t\n;&|<>]|$))""",
    re.ASCII)
_QUOTED_PIECE_RE = re.compile(r"'([^']*)'|\"((?:[^\"\\]|\\.)*)\"")
_LEAD_WORDS = frozenset({"do", "then", "else", "elif", "if", "while", "until"})
_PLAIN_PROGRAM_RE = re.compile(r"[\w./:+~-]+", re.ASCII)
# A name a session makes up. PATH, IFS, GIT_*, LD_* and the like change what a later word runs,
# and so do zsh's lowercase `path` and its other tied or special names.
_OWN_NAME_RE = re.compile(
    r"(?!(?:(?:|f|cd|man|mail|module_)path|fignore|histchars|argv|options|aliases|functions|commands"
    r"|builtins)$)[a-z]\w*|[A-Z][A-Z0-9]?", re.ASCII)
# Builtins and keywords that change what a later word means, or run text.
_SHELL_STATE_WORDS = frozenset(
    ". alias bg bind break builtin caller case command compgen complete compopt continue coproc "
    "declare dirs disown enable esac eval exec exit export fc fg function getopts hash help history "
    "in jobs let local logout mapfile popd printf pushd read readarray readonly return select set "
    "shift shopt source suspend time times trap type typeset ulimit umask unalias unset".split())


class _Stage:  # pylint: disable=too-few-public-methods
    """One command of a plain pipeline: raw words, `(operator, raw target)` redirects, span."""

    def __init__(self):
        self.lead, self.words, self.redirects, self.start, self.end = [], [], [], None, None

    def add(self, token, operator):
        if operator:
            self.redirects.append((operator.strip("0123456789"), token.group()))
        elif not self.words and token.group() in _LEAD_WORDS:
            self.lead.append(token.group())
            return
        else:
            self.words.append(token.group())
        self.start = token.start() if self.start is None else self.start
        self.end = token.end()

    def empty(self):
        return not (self.lead or self.words or self.redirects)


def _unquoted(raw):
    """A plain word's value, its variables left as written."""
    return _QUOTED_PIECE_RE.sub(
        lambda hit: hit[1] if hit[1] is not None else re.sub(r"\\([$`\"\\])", r"\1", hit[2]), raw)


def _split_plain(command):
    """`command` as a list of pipelines of `_Stage`, or None when any of it is not plain."""
    pipelines, stage, last, operator, pos = [[]], _Stage(), "\n", "", 0
    while pos < len(command):
        token = _PLAIN_TOKEN_RE.match(command, pos)
        if not token:
            return None
        pos = token.end()
        if token["redirect"]:
            if operator:
                return None
            operator = token.group()
        elif token["word"]:
            stage.add(token, operator)
            operator = ""
        elif token["sep"]:
            if operator or stage.empty() and token.group() != "\n":
                return None
            if stage.empty():  # a blank line, or the newline after `|`, `&&` or `||`
                continue
            last = token.group()
            pipelines[-1].append(stage)
            stage = _Stage()
            if last != "|":
                pipelines.append([])
    if operator or stage.empty() and last in ("|", "&&", "||"):
        return None
    if not stage.empty():
        pipelines[-1].append(stage)
    return [pipeline for pipeline in pipelines if pipeline]


def _keeps_shell_state(stage, piped):
    """True when nothing in `stage` changes what the words of another command run."""
    words = list(stage.words)
    if not words:
        return not stage.redirects
    if words[0] in ("done", "fi"):  # a compound's output carries what its commands print
        return len(words) == 1 and not stage.redirects and not piped
    if words[0] == "for":
        return len(words) > 1 and bool(_OWN_NAME_RE.fullmatch(words[1])) and words[2:3] in ([], ["in"])
    while words and ASSIGNMENT_RE.match(words[0]):
        if not _OWN_NAME_RE.fullmatch(words.pop(0).partition("=")[0]):
            return False
    return not words or words[0] == "[" or bool(
        _PLAIN_PROGRAM_RE.fullmatch(words[0])) and words[0] not in _SHELL_STATE_WORDS


def _plain_pipelines(command):
    """`_split_plain` where no command changes what another one runs, else None."""
    if len(command) > TEXT_ONLY_LIMIT:
        return None
    pipelines = _split_plain(command)
    if pipelines is None or not all(_keeps_shell_state(stage, len(pipeline) > 1)
                                    for pipeline in pipelines for stage in pipeline):
        return None
    return pipelines


def _literal_words(args):
    """No word can become an option, or another option: quoted or not, a variable or wildcard
    comes after literal text, and never in a word that starts with `-`."""
    return not any(arg[:1] in ("$", "*", "?") or arg[:1] == "-" and re.search(r"[$*?]", arg)
                   for arg in args)


def _git_reads(args):
    while len(args) > 1 and args[0] == "-C":
        args = args[2:]
    return (bool(args) and args[0] in GIT_TEXT_SUBCOMMANDS | {"grep"} and _literal_words(args)
            and not any(re.match(r"--(?:o(?!neline$)|ext(?!ended-regexp$)|textc)|-[A-Za-z]*O", arg) for arg in args))


# Commands that only read and print, whatever file they are given. Not `find`, `awk`, `xargs`, `jq`
# or `tee`; `test` only for one file question, since other operands are evaluated.
_READING_COMMANDS = {
    **dict.fromkeys(("grep", "egrep", "fgrep", "cat", "head", "tail", "wc", "ls", "stat", "cut",
                     "echo"), lambda args: True),
    "rg": lambda args: (
        _literal_words(args) and not any(arg.startswith(("--pre", "--hostname-bin")) for arg in args)),
    "git": _git_reads,
    "gh": lambda args: _literal_words(args) and args[:1] in (["pr"], ["issue"]) and args[1:2] in (
        ["view"], ["list"], ["diff"], ["checks"]),
    "sort": lambda args: all(re.fullmatch(r"-[bdfghnrsuV]+", arg) for arg in args),
    "uniq": lambda args: all(re.fullmatch(r"-[cdiu]+", arg) for arg in args),
    "sed": lambda args: (args[:1] == ["-n"] and bool(re.fullmatch(r"\d+(?:,\d+)?p", "".join(args[1:2])))
                         and _literal_words(args) and not any(arg.startswith("-") for arg in args[2:])),
    "test": lambda args: len(args) == 2 and args[0] in ("-d", "-e", "-f", "-s"),
    "[": lambda args: len(args) == 3 and args[0] in ("-d", "-e", "-f", "-s") and args[2] == "]",
}


# Some option of these writes a file or runs a program, so a bare variable, which the shell
# splits into words, may hold one. Another operand of `test` may run a substitution.
_OPTIONS_MATTER = frozenset({"git", "gh", "rg", "sed", "test", "["})


def _stage_reads(stage):
    check = _READING_COMMANDS.get(stage.words[0]) if stage.words and not stage.redirects else None
    if not check or stage.words[0] in _OPTIONS_MATTER and any(
            "$" in _QUOTED_PIECE_RE.sub("", word) for word in stage.words if word != "$HOME"):
        return False
    return check([_unquoted(word) for word in stage.words[1:]])


AUTO_KEY_RE = re.compile("verifyTrust", re.IGNORECASE)


def names_key(text):
    """True when `text` spells the auto-owner key, joined over quotes or not."""
    return bool(AUTO_KEY_RE.search(_QUOTE_RE.sub("", text)))


def _stage_runs_nothing(stage):
    """True for a `cd`, an assignment or a loop's own words."""
    return not stage.redirects and (stage.words[:1] in ([], ["cd"], ["for"], ["done"], ["fi"]) or all(
        ASSIGNMENT_RE.match(word) for word in stage.words))


def without_reads(command):
    """`command` without the pipelines that only read and print, for the machine-config check:
    a search pattern that spells the auto-owner key is not a change to it, and a folder that
    is only listed is not where a copy beside it writes. A pipeline that feeds any other
    program stays whole, and so does a command that is not plain. The key counts as search
    text only when nothing but readers runs: beside a program that may build the config's
    path itself, its mention is the one sign of the change."""
    pipelines = _plain_pipelines(command)
    if pipelines is None:
        return command
    out, pos, runs = [], 0, False
    for pipeline in pipelines:
        if all(_stage_reads(stage) for stage in pipeline):
            out.append(command[pos:pipeline[0].start])
            pos = pipeline[-1].end
        else:
            runs = runs or not all(_stage_runs_nothing(stage) for stage in pipeline)
    if runs and names_key(command):
        return command
    kept = "".join(out) + command[pos:]
    return kept if kept.strip(" \t\n;&|") else ""


# What a saved scratch program may take from a module, and the builtins it may name. An
# allowlist: whatever is not here may write, start code or reach a module that does.
_READING_MODULES = {
    "json": {"load", "loads", "dumps", "JSONDecodeError"},
    "re": {"compile", "search", "match", "fullmatch", "finditer", "findall", "sub", "subn", "split",
           "escape", "I", "M", "S", "X", "A", "IGNORECASE", "MULTILINE", "DOTALL", "VERBOSE", "ASCII"},
    "sys": {"argv", "stdin", "stdout", "stderr", "exit", "version", "version_info", "platform"},
    "os": {"environ", "getcwd", "getenv", "listdir", "walk", "sep", "linesep", "name"},
    "os.path": {"join", "exists", "isfile", "isdir", "basename", "dirname", "splitext", "getsize",
                "abspath", "normpath", "realpath", "relpath", "expanduser"},
    "collections": {"Counter", "defaultdict", "OrderedDict", "deque"},
    "datetime": {"datetime", "date", "timedelta", "timezone"},
    "glob": {"glob", "iglob"},
    "itertools": {"chain", "groupby", "islice", "count", "product", "zip_longest"},
    "difflib": {"unified_diff"},
    "hashlib": {"sha256", "sha1", "md5"},
}
_READING_BUILTINS = frozenset(
    "print len range sorted enumerate zip min max sum any all map filter reversed iter next str int "
    "float bool bytes list dict set tuple frozenset repr ascii ord chr hex oct bin abs round divmod "
    "isinstance format slice Exception ValueError KeyError IndexError TypeError OSError IOError "
    "FileNotFoundError UnicodeDecodeError AttributeError StopIteration SystemExit "
    "KeyboardInterrupt ZeroDivisionError True False None __name__ __file__".split())
_WRITING_ATTRIBUTES = frozenset({"write", "writelines", "write_text", "write_bytes", "truncate"})
# Frame and traceback fields lead back to the builtins.
_INNER_ATTRIBUTE_RE = re.compile(r"_|(?:gi|cr|ag|tb|f)_")
_CODING_RE = re.compile(r"coding[:=]")


def _opens_to_read(call):
    """True for `open(x)`, `open(x, 'r')` and their encoding keywords, the mode spelled out."""
    modes = call.args[1:2] + [word.value for word in call.keywords if word.arg == "mode"]
    return (len(call.args) in (1, 2) and not isinstance(call.args[0], ast.Starred)
            and all(word.arg in ("mode", "encoding", "errors", "newline") for word in call.keywords)
            and all(isinstance(mode, ast.Constant) and mode.value in ("r", "rb", "rt") for mode in modes))


def _dotted(node):
    """`os` or `os.path` for a name or that one attribute, else None."""
    if isinstance(node, ast.Name):
        return node.id
    if (isinstance(node, ast.Attribute) and node.attr == "path"
            and isinstance(node.value, ast.Name) and node.value.id == "os"):
        return "os.path"
    return None


def _node_reads(node, cleared):
    """True when one syntax node of a scratch program cannot write or reach other code.
    `cleared` holds the ids of module names and `open` calls already judged by their parent."""
    if isinstance(node, ast.Import):
        return all(name.name in _READING_MODULES and not name.asname for name in node.names)
    if isinstance(node, ast.ImportFrom):
        allowed = _READING_MODULES.get(node.module, ()) if not node.level else ()
        return all(name.name in allowed for name in node.names)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
        cleared.add(id(node.func))
        return _opens_to_read(node)
    if isinstance(node, ast.Attribute):
        module = _dotted(node.value)
        if module in _READING_MODULES:
            cleared.add(id(node.value))
            return node.attr in _READING_MODULES[module] or (module == "os" and id(node) in cleared)
        return not _INNER_ATTRIBUTE_RE.match(node.attr) and node.attr not in _WRITING_ATTRIBUTES
    if isinstance(node, ast.Name) and id(node) not in cleared:
        return node.id in _READING_BUILTINS or not (
            node.id in _READING_MODULES or node.id.startswith("__") or hasattr(builtins, node.id))
    return not isinstance(node, ast.Match)


def _program_only_reads(body):
    """True when `body` parses as Python that can only read files and print. The text must
    mean to Python what it means here: no encoding line, no lone carriage return."""
    if re.search(r"[\r\0\f]", body) or any(_CODING_RE.search(line) for line in body.split("\n")[:2]):
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    cleared = set()
    return all(_node_reads(node, cleared) for node in ast.walk(tree))  # parents come first


_SAVED_LIMIT = 32  # here-documents: the rest of the command is read once for each
_SAVED_NAME_RE = re.compile(r"[\w-][\w.-]*\.(\w+)", re.ASCII)
_PYTHON_WORD_RE = re.compile(r"(?:python(?:3(?:\.[0-9]+)?)?|py|pypy3?)(?:\.exe)?")
_PYTHON_FLAGS = frozenset({"-I", "-B", "-u", "-E", "-s", "-S", "-IB", "-BI", "-3"})


def _saved_extension(dest):
    """The extension of a file a here-document or a scratch program may fill with data, or
    None: a literal last name that is no crew config, Claude settings or startup file."""
    parts = dest.lower().split("/")
    name = _SAVED_NAME_RE.fullmatch(parts[-1])
    if not name or re.search(r"[*?\\]", dest) or {".git", "hooks"}.intersection(parts):
        return None
    if re.fullmatch(r"(?:config|settings.*)\.json", parts[-1]):
        return None
    return name[1] if name[1] == "py" or name[1] in PROSE_EXTENSIONS else None


def _without_heredoc_bodies(command):
    """`command` with each quoted here-document turned into a `< @here:N@` redirect, and the
    bodies; or None when one does not end."""
    out, bodies, pos = [], [], 0
    while opened := HEREDOC_OPEN_RE.search(command, pos):
        dash, delimiter = opened[1], opened[3]
        end = re.compile(r"^" + ("\t*" if dash else "") + re.escape(delimiter) + r"$", re.M).search(
            command, opened.end())
        if not end:
            return None
        body = command[opened.end():end.start()]
        out += [command[pos:opened.start()], f" < @here:{len(bodies)}@ ", opened[4], "\n"]
        bodies.append(re.sub(r"(?m)^\t+", "", body) if dash else body)
        pos = end.end()
    return "".join(out) + command[pos:], bodies


def _saved_files(pipelines, bodies):
    """{destination: body} when every here-document is one whole `cat > FILE` command, else None."""
    saved, seen = {}, 0
    for pipeline in pipelines:
        for stage in pipeline:
            bodies_here = [_unquoted(raw) for op, raw in stage.redirects if op == "<"]
            if not any(name.startswith("@here:") for name in bodies_here):
                continue
            dests = [_unquoted(raw) for op, raw in stage.redirects if op != "<"]
            operators = {op for op, _ in stage.redirects}
            whole = len(pipeline) == 1 and not stage.lead and stage.words == ["cat"]
            if not whole or bodies_here != [f"@here:{seen}@"] or len(dests) != 1:
                return None
            if dests[0] in saved or not _saved_extension(dests[0]):
                return None
            # `>>` keeps what the program already held, which nothing here has read.
            if _saved_extension(dests[0]) == "py" and operators != {"<", ">"}:
                return None
            saved[dests[0]] = bodies[seen]
            seen += 1
    return saved if seen == len(bodies) else None


def _stage_leaves_program(stage, programs):
    """True for a stage that may stand beside a saved scratch program: a plain Python run of
    it that prints to the terminal or a prose file, a reader, `mkdir`, `git add` or
    `git status`, or an assignment."""
    words = [_unquoted(word) for word in stage.words]
    if stage.lead or not words:
        return False
    if any(raw.startswith("@here:") for _, raw in stage.redirects):  # judged by `_saved_files`
        return True
    if _PYTHON_WORD_RE.fullmatch(stage.words[0]):
        at = next((n for n, word in enumerate(words[1:], 1) if word not in _PYTHON_FLAGS), 0)
        return at > 0 and words[at] in programs and all(
            op != "<" and _saved_extension(_unquoted(raw)) not in (None, "py")
            for op, raw in stage.redirects)
    if stage.redirects:
        return False
    return (_stage_reads(stage) or stage.words[0] in ("mkdir", "cd")
            or words[0] == "git" and words[1:2] in (["add"], ["status"])
            or all(ASSIGNMENT_RE.match(word) for word in stage.words))


def without_saved_data(command, startup, file_is_run, is_runner):
    """`command` without its here-document bodies when every one of them is data, else None: a
    quoted body `cat` writes to a prose file nothing here runs or copies, or to a `.py` file
    that only reads (`_program_only_reads`) and that only Python runs, by the same name.
    `startup` names the files Python loads by itself; `file_is_run(rest, names, base)` and
    `is_runner(word)` are the guard's own."""
    parts = _without_heredoc_bodies(command) if (
        "<<" in command and "@here:" not in command and len(command) <= TEXT_ONLY_LIMIT) else None
    if not parts or not 0 < len(parts[1]) <= _SAVED_LIMIT:
        return None
    rest, bodies = parts
    pipelines = _plain_pipelines(rest)
    saved = _saved_files(pipelines, bodies) if pipelines is not None else None
    if saved is None or startup.intersection(dest.lower().rsplit("/", 1)[-1] for dest in saved):
        return None
    spans = [stage for pipeline in pipelines for stage in pipeline
             if any(raw.startswith("@here:") for _, raw in stage.redirects)]
    others, pos = [], 0
    for stage in spans:
        others.append(rest[pos:stage.start])
        pos = stage.end
    others = ("".join(others) + rest[pos:]).lower()
    programs = {dest for dest in saved if _saved_extension(dest) == "py"}
    if any(file_is_run(text, {dest.lower()}, dest.lower().rsplit("/", 1)[-1])
           for dest in saved if dest not in programs for text in (others, _QUOTE_RE.sub("", others))):
        return None
    if programs and not (all(_program_only_reads(saved[dest]) for dest in programs)
                         and all(_stage_leaves_program(stage, programs)
                                 for pipeline in pipelines for stage in pipeline)):
        return None
    # Beside prose, a program of any kind may build a path the guard cannot read.
    if not programs and any(is_runner(_unquoted(word)) for pipeline in pipelines
                            for stage in pipeline for word in stage.words):
        return None
    return rest


# A loop may also give one quoted word, and nothing after it, to a syntax check or to
# PowerShell's `-File`: a file on its own, never a script and its verb (CLDDEV-253).
ONE_FILE_RE = re.compile(
    r"[ \t]*(?:(?:do|then|else|if)[ \t]+)*(?:(?:ba|z|da|k)?sh[ \t]+-n"
    r"|python(?:3(?:\.[0-9]+)?)?[ \t]+-m[ \t]+py_compile"
    r"|(?i:(?:pwsh|powershell)(?:\.exe)?(?:[ \t]+-(?:NoProfile|NonInteractive|NoLogo))*[ \t]+-File))"
    r"[ \t]+\"\"[ \t]*")
_SHELL_NAME_RE = re.compile(r"(?:ba|z|da|k)?sh")


def syntax_check_index(tokens):
    """The index of the last word before the files of `bash -n FILES` or `python -m
    py_compile FILES`, which read every operand and run none, else None. The first file
    starts with literal text, so nothing before it turns `-n` off."""
    at = 1 if _SHELL_NAME_RE.fullmatch(tokens[0]) and tokens[1:2] == ["-n"] else (
        2 if _PYTHON_WORD_RE.fullmatch(tokens[0]) and tokens[1:3] == ["-m", "py_compile"] else None)
    return at if at and re.match(r"[\w./~]", "".join(tokens[at + 1:at + 2])) else None


# Literal commit, tag, pull request and issue messages are data too.
MESSAGE_HEAD = re.compile(
    r"(?:git[ \t]+commit|git[ \t]+tag|gh[ \t]+(?:pr[ \t]+(?:create|edit|comment)"
    r"|issue[ \t]+(?:create|comment)))(?=[ \t])")
_BODY_OPTIONS = {"-b", "--body"}
_MESSAGE_WORD = re.compile(
    r"""[ \t]*(?:([;&|\n])|('[^']*'|"[^"$`\\]*"|[\w./:@=,+%-]+)(?=[ \t;&|\n]|$))""")


def blank_message_literals(command):
    """Blank complete literal message values only. Stop at ambiguous shell syntax."""
    out = []
    start = pos = 0
    while pos < len(command):
        pos = re.compile(r"[ \t]*").match(command, pos).end()
        head = MESSAGE_HEAD.match(command, pos)
        options = set()
        if head:
            pos = head.end()
            name = head.group().split()
            if name[0] == "git":
                options = {"-m", "--message"} if name[1] == "commit" else {"-m"}
            else:
                options = _BODY_OPTIONS if name[1:] == ["pr", "comment"] else _BODY_OPTIONS | {"-t", "--title"}
        pending = False
        while True:
            token = _MESSAGE_WORD.match(command, pos)
            if not token:
                return "".join(out) + command[start:]
            pos = token.end()
            if token[1]:
                break
            word = token[2]
            if pending:
                if word[0] in "'\"":
                    out.append(command[start:token.start(2)] + "''")
                    start = pos
                pending = False
                continue
            if word == "--":
                options = set()
            pending = word in options
    return "".join(out) + command[start:]
