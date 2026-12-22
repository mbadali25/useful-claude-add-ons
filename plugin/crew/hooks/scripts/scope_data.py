"""Reads for scope_guard.py which part of a Bash command is only data (CLDDEV-253).

The guard's trust rules judge a command by its text, so a search for the auto-owner key, a
folder listed beside a copy, or a note that is only saved read as the change they mention.
What is only data is found here, and nothing is run:

* `without_reads`: the command without the pipelines that only read and print.
* `without_saved_data`: a command that only saves text, without that text.
* `ONE_FILE_RE`, `syntax_check_index`: a wildcard's files are checked, not run.
* `blank_message_literals`: the command without its literal commit and PR messages.

A command is read only when all of it is plain: literal words, `$NAME`, separators and
simple redirects. Anything else (a substitution, subshell, brace, comment, `$_`, `!`, an
unquoted backslash, `&>`, `|&`, a newline inside quotes, a builtin that changes what a later
word runs) gives no reading, and the guard then judges the whole command as before. Every
list here is an allowlist: what is not on it is not data.
"""
import re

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


def _options(flags, valued="", names=""):
    """Matches one permitted option word: a cluster of `flags`, ended or not by one of the
    `valued` letters and its value; a whole number; or one of `names` in full, with or
    without `=value`. An abbreviated name, or a letter not listed, is not permitted."""
    value = rf"(?:[{valued}].*)?" if valued else ""
    return re.compile(rf"-(?:[{flags}]*{value}|[0-9]+)|--(?:(?:{names.replace(' ', '|')})(?:=.*)?)?")


_GIT_DIFF_OPTIONS = _options(
    "pswbacmtrRWqizgEFP", "nLSGUMCl",
    "oneline stat shortstat numstat name-only name-status all graph decorate no-decorate no-merges merges "
    "first-parent reverse follow patch no-patch cached staged summary no-color word-diff ignore-all-space "
    "ignore-space-change no-ext-diff no-textconv abbrev-commit exit-code quiet check raw no-renames "
    "topo-order date-order full-index merge-base format pretty date since until after before author "
    "committer grep max-count skip diff-filter unified abbrev color branches tags remotes")
_GIT_OPTIONS = {
    "log": _GIT_DIFF_OPTIONS, "show": _GIT_DIFF_OPTIONS, "diff": _GIT_DIFF_OPTIONS,
    "grep": _options("nilLchHvwEFGPoqWpazIr", "eABCm",
                     "count line-number ignore-case files-with-matches files-without-match name-only "
                     "word-regexp extended-regexp fixed-strings perl-regexp only-matching cached untracked "
                     "heading break column show-function and or not all-match color max-depth max-count "
                     "context after-context before-context quiet text"),
    "status": _options("sbz", "u", "short branch porcelain ignored untracked-files long"),
    "ls-files": _options("cdmosuztv", "x", "cached deleted modified others stage unmerged exclude-standard "
                         "error-unmatch ignored full-name directory exclude"),
    "rev-parse": _options("q", "", "short verify quiet abbrev-ref show-toplevel git-dir git-common-dir "
                          "absolute-git-dir is-inside-work-tree show-prefix show-cdup symbolic-full-name"),
    "blame": _options("wseptlcnfb", "LMC", "porcelain line-porcelain date abbrev show-name show-number "
                      "show-email root"),
}
_RG_OPTIONS = _options(
    "niSslcwxvFoNHuUaPqpI0", "egtTmABCMrjd",
    "files hidden no-ignore line-number no-line-number heading no-heading count count-matches "
    "files-with-matches files-without-match fixed-strings ignore-case smart-case case-sensitive multiline "
    "pcre2 only-matching no-filename with-filename word-regexp line-regexp invert-match stats json column "
    "vimgrep trim sort type type-not glob iglob max-count context after-context before-context color "
    "max-columns max-depth replace regexp quiet text")
_GH_OPTIONS = _options(
    "c", "qRLslAaBHS",
    "json jq repo state limit search label author assignee base head comments name-only patch draft "
    "required color")


def _permitted(options, args):
    """Every word is a literal operand, or an option `options` lists. Checked word by word, so
    an option's value that looks like another option must be a listed one too."""
    return _literal_words(args) and all(arg[:1] != "-" or options.fullmatch(arg) for arg in args)


def _git_reads(args):
    while len(args) > 1 and args[0] == "-C":
        args = args[2:]
    options = _GIT_OPTIONS.get(args[0]) if args else None
    return bool(options) and _permitted(options, args[1:])


# Commands that only read and print, whatever file they are given. Not `find`, `awk`, `xargs`, `jq`
# or `tee`; `test` only for one file question, since other operands are evaluated. Where some
# option writes a file or runs a program, the permitted options are listed. None does in the
# first line's commands, so those take any.
_READING_COMMANDS = {
    **dict.fromkeys(("grep", "egrep", "fgrep", "cat", "head", "tail", "wc", "ls", "stat", "cut",
                     "echo"), lambda args: True),
    "rg": lambda args: _permitted(_RG_OPTIONS, args),
    "git": _git_reads,
    "gh": lambda args: args[:1] in (["pr"], ["issue"]) and args[1:2] in (
        ["view"], ["list"], ["diff"], ["checks"]) and _permitted(_GH_OPTIONS, args[2:]),
    "sort": lambda args: all(re.fullmatch(r"-[bdfghnrsuV]+", arg) for arg in args),
    "uniq": lambda args: all(re.fullmatch(r"-[cdiu]+", arg) for arg in args),
    "sed": lambda args: (args[:1] == ["-n"] and bool(re.fullmatch(r"\d+(?:,\d+)?p", "".join(args[1:2])))
                         and _literal_words(args) and not any(arg.startswith("-") for arg in args[2:])),
    "test": lambda args: len(args) == 2 and args[0] in ("-d", "-e", "-f", "-s"),
    "[": lambda args: len(args) == 3 and args[0] in ("-d", "-e", "-f", "-s") and args[2] == "]",
}


# A bare variable, which the shell splits into words, may hold an option these must not be
# given. Another operand of `test` may run a substitution.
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


def _stage_assigns(stage):
    return bool(stage.words) and not stage.redirects and all(
        ASSIGNMENT_RE.match(word) for word in stage.words)


def _stage_runs_nothing(stage):
    """True for a `cd`, an assignment or a loop's own words."""
    return _stage_assigns(stage) or (
        not stage.redirects and stage.words[:1] in ([], ["cd"], ["for"], ["done"], ["fi"]))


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


_SAVED_NAME_RE = re.compile(r"[\w-][\w.-]*\.(\w+)", re.ASCII)
_PYTHON_WORD_RE = re.compile(r"(?:python(?:3(?:\.[0-9]+)?)?|py|pypy3?)(?:\.exe)?")


def _saves_text(dest):
    """True for a file a here-document may fill with text: a literal last name with a prose
    extension that is no crew config and no Claude settings file. Never a program."""
    parts = dest.lower().split("/")
    name = _SAVED_NAME_RE.fullmatch(parts[-1])
    if not name or re.search(r"[*?\\]", dest) or {".git", "hooks"}.intersection(parts):
        return False
    if re.fullmatch(r"(?:config|settings.*)\.json", parts[-1]):
        return False
    return name[1] in PROSE_EXTENSIONS


def _without_heredoc_bodies(command):
    """`command` with each quoted here-document turned into a `< @here:N@` redirect, and how
    many there are; or None when one does not end."""
    out, count, pos = [], 0, 0
    while opened := HEREDOC_OPEN_RE.search(command, pos):
        dash, delimiter = opened[1], opened[3]
        end = re.compile(r"^" + ("\t*" if dash else "") + re.escape(delimiter) + r"$", re.M).search(
            command, opened.end())
        if not end:
            return None
        out += [command[pos:opened.start()], f" < @here:{count}@ ", opened[4], "\n"]
        count, pos = count + 1, end.end()
    return "".join(out) + command[pos:], count


def _saves_here(stage, number):
    """True when `stage` is `cat > FILE` or `cat >> FILE` of here-document `number`, for text."""
    sources = [raw for op, raw in stage.redirects if op == "<"]
    dests = [_unquoted(raw) for op, raw in stage.redirects if op != "<"]
    return (not stage.lead and stage.words == ["cat"] and sources == [f"@here:{number}@"]
            and len(dests) == 1 and _saves_text(dests[0]))


def without_saved_data(command):
    """`command` without its here-document bodies when all it does is save text, else None:
    each body goes through `cat` to a prose file, and every other command is a reader or an
    assignment. Nothing on the line can then run, copy or send the file, by any name."""
    parts = _without_heredoc_bodies(command) if (
        "<<" in command and "@here:" not in command and len(command) <= TEXT_ONLY_LIMIT) else None
    pipelines = _plain_pipelines(parts[0]) if parts and parts[1] else None
    if pipelines is None:
        return None
    saved = 0
    for pipeline in pipelines:
        if len(pipeline) == 1 and _saves_here(pipeline[0], saved):
            saved += 1
        elif not all(_stage_reads(stage) or _stage_assigns(stage) for stage in pipeline):
            return None
    return parts[0] if saved == parts[1] else None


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
