"""Reads for scope_guard.py which part of a Bash command is only data (CLDDEV-253).

The guard's trust rules judge a command by its text, so a search for the auto-owner key read as
the change it mentions.
What is only data is found here, and nothing is run:

* `without_reads`: a command that only reads and prints, without what it reads.
* `only_compiles`: a wildcard's files are compiled by `py_compile`, not run.
* `blank_message_literals`: the command without its literal commit and PR messages.
* `reaches`: whether bash surely gets to a place in the command outside comments, quotes and
  here-document bodies, so that a here-document opener there is one (CLDDEV-248).
* `root_received` and `script_pairs`: a `/` that no copy takes, and a wildcard word that
  names no script.

A command is read only when all of it is plain: literal words, separators, `2>/dev/null`,
and variables it has itself set to one plain word (or `$HOME`). Anything else (a substitution,
redirect, subshell, brace, comment, `!`, an unquoted backslash, `&>`, `|&`, a newline inside quotes, an
inherited or special variable such as `$BASH_EXECUTION_STRING`, which holds the command's own
text) gives no reading, and the guard then judges the whole command as before. So does any
program not listed here: every list is an allowlist, and what is not on it is not data.
"""
import re

TEXT_ONLY_LIMIT = 50_000  # characters of a command read here or by the text-only rule
ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
GIT_TEXT_SUBCOMMANDS = frozenset({"log", "show", "diff", "status", "ls-files", "rev-parse",
                                   "blame"})
_QUIET_REDIRECT = r"(?:[12]?>&[12]|(?:&|[12])?>>?[ \t]*/dev/null)(?=[ \t\n;&|]|$)"
# The whole name or nothing: `$ab` read as `$a` and `b` too makes a failed match exponential.
_VAR = r"\$(?:[A-Za-z]\w*(?!\w)|\{[A-Za-z]\w*\})"
_PLAIN_TOKEN_RE = re.compile(
    rf"""(?P<skip>[ \t]+|{_QUIET_REDIRECT})"""
    r"""|(?P<sep>&&|\|\||;(?![;&])|\|(?!&)|&(?!>)|\n)"""
    rf"""|(?P<word>(?:(?:[\w./:=,+@%~^*?-]|'[^'\n]*'|{_VAR}"""
    rf"""|"(?:[^"\\$`!\n]|\\[^\n]|{_VAR}|\$(?=["|) \\]))*")+|[\]\[])(?=[ \t\n;&|<>]|$))""",
    re.ASCII)
_QUOTED_PIECE_RE = re.compile(r"'([^']*)'|\"((?:[^\"\\]|\\.)*)\"")
_LEAD_WORDS = frozenset({"do", "then", "else", "elif", "if", "while", "until"})
# A name a session makes up. PATH, IFS, BASH_*, GIT_*, LD_* and the like change what a later word
# runs or hold the command's text, and so do zsh's lowercase `path` and its other special names.
_OWN_NAME_RE = re.compile(
    r"(?!(?:(?:|f|cd|man|mail|module_)path|fignore|histchars|argv|options|[gs]?aliases|functions|commands"
    r"|builtins|history\w*|dis_\w+|nameddirs|userdirs|dirstack|(?:pipe)?status)$)[a-z]\w*|[A-Z][A-Z0-9]?",
    re.ASCII)
_USED_NAME_RE = re.compile(r"\$\{?(\w+)")
# A value that stays one word, wherever its variable stands, and is never an option.
_OWN_VALUE_RE = re.compile(r"[\w./~$][\w./:@%+,=~${}-]*", re.ASCII)


class _Stage:  # pylint: disable=too-few-public-methods
    """One command of a plain pipeline: its raw words, its span, the separators around it."""

    def __init__(self, before="\n"):
        self.lead, self.words, self.start, self.end = [], [], None, None
        self.before, self.after = before, "\n"

    def add(self, token):
        if not self.words and token.group() in _LEAD_WORDS:
            self.lead.append(token.group())
            return
        self.words.append(token.group())
        self.start = token.start() if self.start is None else self.start
        self.end = token.end()

    def empty(self):
        return not (self.lead or self.words)


def _unquoted(raw):
    """A plain word's value, its variables left as written."""
    return _QUOTED_PIECE_RE.sub(
        lambda hit: hit[1] if hit[1] is not None else re.sub(r"\\([$`\"\\])", r"\1", hit[2]), raw)


def _split_plain(command):
    """`command` as a list of pipelines of `_Stage`, or None when any of it is not plain."""
    pipelines, stage, last, pos = [[]], _Stage(), "\n", 0
    while pos < len(command):
        token = _PLAIN_TOKEN_RE.match(command, pos)
        if not token:
            return None
        pos = token.end()
        if token["word"]:
            stage.add(token)
        elif token["sep"]:
            if stage.empty() and token.group() != "\n":
                return None
            if stage.empty():  # a blank line, or the newline after `|`, `&&` or `||`
                continue
            last = stage.after = token.group()
            pipelines[-1].append(stage)
            stage = _Stage(last)
            if last != "|":
                pipelines.append([])
    if stage.empty() and last in ("|", "&&", "||"):
        return None
    if not stage.empty():
        pipelines[-1].append(stage)
    return [pipeline for pipeline in pipelines if pipeline]


def _stage_assigns(stage):
    return bool(stage.words) and all(ASSIGNMENT_RE.match(word) for word in stage.words)


def _set_names(stage, depth):
    """The names `stage` sets, or None when it may not set one: the name is no session's own,
    the value may be an option or several words, or the stage may be skipped or run in a shell
    of its own (after `&&` or `||`, in a pipe, in the background, inside a branch or loop)."""
    if stage.words[:1] == ["for"]:
        pairs = [(stage.words[1], word) for word in stage.words[3:]] if stage.words[2:3] == ["in"] else []
    elif _stage_assigns(stage):
        pairs = [word.split("=", 1) for word in stage.words]
    else:
        return set()
    if not pairs or depth or stage.before in ("&&", "||", "|") or stage.after in ("|", "&"):
        return None
    if not all(_OWN_NAME_RE.fullmatch(name) and _OWN_VALUE_RE.fullmatch(_unquoted(value))
               for name, value in pairs):
        return None
    return {name for name, _ in pairs}


def _names_are_own(stages):
    """True when every name the command sets is its own, and every variable it uses is HOME or
    one it has surely set earlier. A variable inside single quotes is text."""
    own, loop, depth = {"HOME"}, set(), 0
    for stage in stages:
        depth += sum(word in ("if", "while", "until") for word in stage.lead)
        names = _set_names(stage, depth)
        if names is None:
            return False
        for word in stage.words:
            shown = _QUOTED_PIECE_RE.sub(lambda hit: hit[0] if hit[1] is None else "", word)
            if not own.issuperset(_USED_NAME_RE.findall(shown)):
                return False
        own |= names
        if stage.words[:1] == ["for"]:
            loop, depth = names, 1
        elif stage.words[:1] in (["done"], ["fi"]):
            depth -= 1
            if not depth:  # the loop may have run in a pipe's own shell
                own, loop = own - loop, set()
    return True


def _plain_pipelines(command):
    """`_split_plain` where each name is the command's own (`_names_are_own`), else None."""
    pipelines = _split_plain(command) if len(command) <= TEXT_ONLY_LIMIT else None
    if pipelines is None or not _names_are_own([stage for pipeline in pipelines for stage in pipeline]):
        return None
    return pipelines


def _literal_words(args, unsafe="$*?"):
    """No word can become an option, or another option: quoted or not, a variable or wildcard
    comes after literal text, and never in a word that starts with `-`."""
    return not any(arg[:1] and arg[:1] in unsafe or arg[:1] == "-" and re.search(r"[$*?]", arg)
                   for arg in args)


def _one_literal(arg):
    """`arg` is one operand and stays one: a wildcard may match several names, and what
    follows the first would take the place of the next word."""
    return _literal_words([arg]) and arg[:1] != "-" and not re.search(r"[*?]", arg)


def _outside_quotes(raw):
    """`_unquoted`, with a wildcard or `$` that quotes keep literal shown as `x`."""
    return _unquoted(_QUOTED_PIECE_RE.sub(
        lambda hit: re.sub(r"[$*?]", "x", hit[0]) if hit[1] is not None
        else re.sub(r"\\\$|[*?]", "x", hit[0]), raw))


def _options(flags, valued="", names=""):
    """Matches one permitted option word: a cluster of `flags`, ended or not by one of the
    `valued` letters and its value, or by a whole number; or one of `names` in full, with or
    without `=value`. An abbreviated name, or a letter not listed, is not permitted."""
    value = rf"(?:[{valued}].*)?" if valued else ""
    return re.compile(rf"-(?:[{flags}]*{value}|[{flags}]*[0-9]+)|--(?:(?:{names.replace(' ', '|')})(?:=.*)?)?")


_GIT_DIFF_OPTIONS = _options(
    "pswbacmtrRWqizgEFPn", "LSGUMCl",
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
    "ls-tree": _options("rdtlz", "", "name-only name-status long full-name full-tree abbrev object-only"),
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
_GREP_OPTIONS = _options(
    "abchHilLnoqrRsvwxEFGPT", "eABCmdDf",
    "include exclude exclude-dir exclude-from color colour count ignore-case line-number files-with-matches "
    "files-without-match extended-regexp fixed-strings basic-regexp perl-regexp word-regexp line-regexp "
    "invert-match only-matching quiet silent no-messages no-filename with-filename recursive "
    "dereference-recursive regexp file max-count context after-context before-context byte-offset text")
_FILE_OPTIONS = _options(
    "aAbBcdfFghHiklLmnNqrRsStuUvwxX", "cdfs",
    "lines bytes chars words quiet verbose number all almost-all human-readable recursive directory reverse "
    "color sort time time-style full-time format printf delimiter fields characters output-delimiter "
    "only-delimited complement dereference")
_GH_OPTIONS = _options(
    "c", "qRLslAaBHS",
    "json jq repo state limit search label author assignee base head comments name-only patch draft "
    "required color")


def _permitted(options, args, unsafe="$*?"):
    """Every word is a literal operand, or an option `options` lists. Checked word by word, so
    an option's value that looks like another option must be a listed one too."""
    return _literal_words(args, unsafe) and all(arg[:1] != "-" or options.fullmatch(arg) for arg in args)


def _git_reads(args):
    while len(args) > 1 and args[0] == "-C":
        if not _one_literal(args[1]):
            return False
        args = args[2:]
    options = _GIT_OPTIONS.get(args[0]) if args else None
    return bool(options) and _permitted(options, args[1:])


# Commands that only read and print, whatever file they are given. Not `find`, `awk`, `xargs`, `jq`
# or `tee`; `test` only for one file question, since other operands are evaluated. The permitted
# options are listed for all but `echo`: a profile may put a program with a pager or a filter
# behind any of these names.
_READING_COMMANDS = {
    "echo": lambda args: True,
    **dict.fromkeys(("grep", "egrep", "fgrep"), lambda args: _permitted(_GREP_OPTIONS, args, "*?")),
    **dict.fromkeys(("cat", "head", "tail", "wc", "ls", "stat", "cut"),
                    lambda args: _permitted(_FILE_OPTIONS, args, "*?")),
    "rg": lambda args: _permitted(_RG_OPTIONS, args),
    "git": _git_reads,
    "gh": lambda args: args[:1] in (["pr"], ["issue"]) and args[1:2] in (
        ["view"], ["list"], ["diff"], ["checks"]) and _permitted(_GH_OPTIONS, args[2:]),
    "sort": lambda args: all(re.fullmatch(r"-[bdfghnrsuV]+", arg) for arg in args),
    "uniq": lambda args: all(re.fullmatch(r"-[cdiu]+", arg) for arg in args),
    "sed": lambda args: (args[:1] == ["-n"] and bool(re.fullmatch(r"\d+(?:,\d+)?p", "".join(args[1:2])))
                         and _literal_words(args) and not any(arg.startswith("-") for arg in args[2:])),
    "test": lambda args: len(args) == 2 and args[0] in ("-d", "-e", "-f", "-s") and _one_literal(args[1]),
    "[": lambda args: (len(args) == 3 and args[0] in ("-d", "-e", "-f", "-s") and args[2] == "]"
                       and _one_literal(args[1])),
}


# A bare variable, which the shell splits into words, may hold an option these must not be
# given. Another operand of `test` may run a substitution.
_OPTIONS_MATTER = frozenset({"git", "gh", "rg", "sed", "test", "["})


def _stage_reads(stage):
    check = _READING_COMMANDS.get(stage.words[0]) if stage.words else None
    strict = bool(check) and stage.words[0] in _OPTIONS_MATTER
    if not check or strict and any("$" in _QUOTED_PIECE_RE.sub("", word) for word in stage.words):
        return False
    # A wildcard git is handed in quotes is a pathspec or a pattern, never more words. A
    # variable in double quotes still shows as `$`.
    shown = _unquoted if strict and stage.words[0] != "git" else _outside_quotes
    return check([shown(word) for word in stage.words[1:]])


def _stage_runs_nothing(stage):
    """True for a `cd`, an assignment or a loop's own words."""
    return _stage_assigns(stage) or stage.words[:1] in ([], ["cd"], ["for"], ["done"], ["fi"])


def without_reads(command):
    """`command` without its pipelines that only read and print, for the machine-config check:
    a search pattern that spells the auto-owner key is not a change to it. Beside any other
    program the command stays whole, since that program may be given a reader's words."""
    out, pos = [], 0
    for pipeline in _plain_pipelines(command) or ():
        if all(_stage_reads(stage) for stage in pipeline):
            out.append(command[pos:pipeline[0].start])
            pos = pipeline[-1].end
        elif not all(_stage_runs_nothing(stage) for stage in pipeline):
            return command
    kept = "".join(out) + command[pos:]
    return kept if kept.strip(" \t\n;&|") else ""


_PYTHON_WORD_RE = re.compile(r"(?:python(?:3(?:\.[0-9]+)?)?|py|pypy3?)(?:\.exe)?")


def _stage_compiles(stage):
    words = stage.words
    return bool(_PYTHON_WORD_RE.fullmatch("".join(words[:1]))) and words[1:3] == ["-m", "py_compile"]


def only_compiles(command):
    """True when `command` is `python -m py_compile FILES`, which runs none of its operands,
    and otherwise only reads or assigns. Any other program, a `cd` or an export may choose
    which `py_compile` or which `python` runs."""
    pipelines = _plain_pipelines(command) if "py_compile" in command else None
    stages = [stage for pipeline in pipelines or () for stage in pipeline]
    return any(map(_stage_compiles, stages)) and all(
        _stage_compiles(stage) or _stage_reads(stage) or _stage_assigns(stage) for stage in stages)


# The Bash words `reaches` can follow. Each alternative starts differently and none can end
# early, so a failed match costs one pass. What is missing is unreadable on purpose: a backtick,
# `((`, `$[`, `<(`, `=(` and an extended glob, a comment, `<` or `case` inside `$(..)`, `[[` with
# parentheses, and a here-document whose delimiter is not one plain word.
_SH_ARITH = r"""\$\(\([^()'"`\\<#$\n]*\)\)"""
_SH_PARAM = r"""\$\{[#!]?\w[^{}'"`\\<$\n]*\}"""
_SH_VAR = r"""\$(?:[\w?!@*#$-]|(?![\w?!@*#$({\[\\'-]))"""
_SH_CALL = (r"""\$\((?!\()(?![^\n]*\bcase\b)(?:[^()'"`\\<#$\n]|'[^'\n]*'"""
            rf"""|"(?:[^"\\`$\n]|{_SH_VAR}|{_SH_PARAM})*"|{_SH_VAR}|{_SH_PARAM})*\)""")
_SH_DOUBLE = rf""""(?:[^"\\`$]|\\[\s\S]|\$(?=')|{_SH_VAR}|{_SH_PARAM}|{_SH_ARITH}|{_SH_CALL})*\""""
_SH_TOKEN_RE = re.compile(
    r"""(?P<note>\#)"""
    r"""|(?P<open>[^\\'"`$#<>(\[\n]+|\n|<<<|<(?![<(])|>(?!\()|(?<![?*+@!=])\((?!\())"""
    r"""|<<(?P<dash>-?)[ \t]*(?P<word>[A-Za-z_][A-Za-z0-9_]*)(?=[ \t\n;&|<>]|$)"""
    r"""|\\[^\n]|(?<=[ \t])\\\n(?=[^\#\[(<\\])"""
    r"""|'[^']*'|\$'(?:[^'\\]|\\[\s\S])*'"""
    rf"""|{_SH_DOUBLE}|{_SH_ARITH}|{_SH_PARAM}|{_SH_CALL}|{_SH_VAR}"""
    r"""|(?<!\w)\[(?!\[)|(?<=\w)\[[^\[\]'"`\\<#$()\s]*\]"""
    rf"""|(?<!\w)\[\[(?=[ \t])(?:[^'"`\\<#()\[\]$\n]|{_SH_DOUBLE}|{_SH_VAR}|{_SH_PARAM})*\]\]""")


def reaches(command, pos, stop, fresh):
    """True when bash, reading `command` from `pos`, surely gets to `stop` outside every
    comment, quote, substitution and here-document body (CLDDEV-248). `fresh` says that a word
    may start at `pos`, where a `#` starts a comment. False for all it cannot follow."""
    pending = []
    while pos < stop:
        token = _SH_TOKEN_RE.match(command, pos)
        if not token:
            return False
        pos = token.end()
        if token["note"] and fresh:
            pos = command.find("\n", pos)
            if pos < 0:
                return False
        elif token["word"]:
            pending.append(token)
        elif token.group() == "\n" and pending:
            start = pos
            for here in pending:
                tabs = "\t*" if here["dash"] else ""
                end = re.compile(rf"^{tabs}{here['word']}$", re.MULTILINE).search(command, start)
                # Bash joins a continued line of an unquoted body before it looks for the end.
                if not end or "\\\n" in command[start:end.start()]:
                    return False
                start, pos = end.end() + 1, end.end()
            pending = []
        fresh = bool(token["open"]) and token.group()[-1] in " \t\n;&|()<>"
    return pos == stop and not pending


_STAGE_BREAK_RE = re.compile(r"(?<![\\<>])(?:&&|\|\||[;&|])")


def stage_before(command, stop):
    """The text before `stop` of the one command that a here-document opener at `stop` feeds.
    A line that ends in a backslash goes on, so its program may stand lines above. An escaped
    separator, `>|` and `>&` separate nothing (CLDDEV-248)."""
    start = command.rfind("\n", 0, stop)
    while start > 0 and command[start - 1] == "\\":
        start = command.rfind("\n", 0, start)
    return _STAGE_BREAK_RE.split(command[start + 1:stop])[-1]


def stage_head(raw):
    """`stage_before`'s text to compare, or "" when a line continues inside it: bash keeps a
    backslash and its newline in single quotes, so the joined text may be another name."""
    head = re.sub(r"\A(?:[ \t]|\\\n)+", "", raw).strip()
    return "" if "\\\n" in head else head


def raw_and_joined(rest):
    """`rest` as given and, below it, with its continued lines joined, so that a search finds a
    name that a continuation splits."""
    joined = rest.replace("\\\n", "")
    return rest if joined == rest else f"{rest}\n{joined}"


# Literal commit, tag, pull request and issue messages are data too.
MESSAGE_HEAD = re.compile(
    r"(?:git[ \t]+commit|git[ \t]+tag|gh[ \t]+(?:pr[ \t]+(?:create|edit|comment)"
    r"|issue[ \t]+(?:create|comment)))(?=[ \t])")
_BODY_OPTIONS = {"-b", "--body"}
_MESSAGE_WORD = re.compile(
    r"""[ \t]*(?:([;&|\n])|('[^']*'|"[^"$`\\]*"|[\w./:@=,+%-]+)(?=[ \t;&|\n]|$))""")


# A lone `/` as a copy destination (crew 1.3.309). A line that ends an open list or
# argument list goes on to the next one; redirects and quoted text hold no command break.
_OPEN_LINE_RE = re.compile(r"[,(\[][ \t\r]*\n")
_REDIRECT_AMP_RE = re.compile(r"\d*>&\d+|&>")
_QUOTED_TEXT_RE = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")
_COMMAND_BREAK_RE = re.compile(r"[;&|\r\n]")
# Where a later `/` can be the value of a transfer's parameter: a function, a
# `param` block, a positional parameter or a loop.
_BOUND_LATER_RE = re.compile(r"\bfunction\b|\bparam\s*\(|\w\s*\(\)\s*\{|\$\{?[0-9@*]|\$args\b|"
                             r"\bfor\s+\$?\w+\s+in\b|\bforeach\b", re.I)


# `13 / 18`, `tmp_path / name`: a `/` between an operand and a plain word. In a command it
# would be a source, since the destination follows it.
_INFIX_AFTER_RE = re.compile(r"[ \t]+(?:[A-Za-z_]|`\w|\d+(?![\d>]))")
_PREVIOUS_WORD_RE = re.compile(r"(\S+)[ \t]+\Z")
# Where the word after a `/` is not the destination, or `/` is a value handed on.
_SLASH_PASSED_RE = re.compile(r"\b(?:robocopy|xcopy)\b|\bfor\b[^\n]*\bin\b|\bset[ \t]+--", re.I)
_FUNCTION_NAME_RE = re.compile(r"\bfunction[ \t]+([\w:-]+)|([\w:-]+)[ \t]*\(\)\s*\{", re.I)


def _infix_slash(text, at, functions):
    """True when the lone `/` at `at` is division or a path join in prose or code."""
    if not _INFIX_AFTER_RE.match(text, at + 1):
        return False
    line = text[text.rfind("\n", 0, at) + 1:at]
    previous = _PREVIOUS_WORD_RE.search(line)
    if not previous or previous[1].startswith("-") or _SLASH_PASSED_RE.search(line):
        return False
    return not functions.intersection(re.findall(r"[\w:-]+", line.lower()))


def root_received(text, transfers, words, dynamic=False):
    """True when some command of `text` that `transfers` matches can take a lone `/` of
    `words` (`(word, offset)` pairs): it stands after the copy in that command, or the copy
    takes a parameter a later `/` can fill. A `/` on another line of prose or code (a
    here-document holds many) is no transfer's destination, and neither is one that
    `_infix_slash` reads as division. With `dynamic`, a destination is a variable, so any
    other `/` can fill it."""
    functions = {name.lower() for pair in _FUNCTION_NAME_RE.findall(text) for name in pair if name}
    roots = [at for word, at in words if word == "/" and not _infix_slash(text, at, functions)]
    if dynamic or not roots:
        return bool(roots)
    masked = text
    for pattern, fill in ((_REDIRECT_AMP_RE, " "), (_QUOTED_TEXT_RE, "q"), (_OPEN_LINE_RE, " ")):
        masked = pattern.sub(lambda hit, fill=fill: fill * len(hit.group()), masked)
    bound = bool(_BOUND_LATER_RE.search(text))
    start = 0
    for end in [hit.start() for hit in _COMMAND_BREAK_RE.finditer(masked)] + [len(text)]:
        transfer = transfers.search(text, start, end)
        if transfer and (bound and "$" in text[start:end]
                         or any(transfer.end() <= at < end for at in roots)):
            return True
        start = end + 1
    return False


# Words that hold `*`, `?` or `[` and can name no script (crew 1.3.309). Each is judged
# narrowly, so the neighbouring words are still read.
# `[A.Type]::Member`: a file it matched would have `::` in its name.
_TYPE_ACCESS_RE = re.compile(r"(?:\[[A-Za-z_][\w.]*\])+::(?=[A-Za-z_])")
# PowerShell `('  '*$depth),`: a repeated string in a format list.
# The quote-deleted reading leaves only the blanks the string held.
_PS_REPEAT_RE = re.compile(r"""\(\s*(?:'[^'\n$`]*'|"[^"\n$`]*")?\s*\*\s*\$\w+\s*\),""")
# The value of a `grep`/`rsync` filter option.
_FILTER_OPTION_RE = re.compile(r"--(?:include|exclude|include-dir|exclude-dir)=")
# The operand of a PowerShell filter.
_PS_FILTERS = frozenset({"-filter", "-include", "-exclude", "-like", "-notlike"})
# The end of markdown bold, `Auth.**`: letters only, so never `verify_trust.**`.
_BOLD_END_RE = re.compile(r"(?:\*\*)?[A-Za-z-]+[.:]\*\*")
_BOLD_START_RE = re.compile(r"\*\*[A-Za-z0-9]")


def without_repeats(segment, tool):
    """`segment` without PowerShell's repeated-string format items."""
    return _PS_REPEAT_RE.sub("(),", segment) if tool == "PowerShell" else segment


def script_pairs(pairs, may_name_python, is_runner):
    """`enumerate(zip(pairs, pairs[1:]))` for the wildcard-script rule: without the words
    that are a filter or markdown bold, and with `[A.Type]::` taken off the first of each."""
    words = [word for word, _ in pairs]
    for position, ((before, raw), after) in enumerate(zip(pairs, pairs[1:])):
        if _FILTER_OPTION_RE.match(before):
            continue
        if position and words[position - 1].lower() in _PS_FILTERS and not may_name_python(before):
            continue
        if (_BOLD_END_RE.fullmatch(before)
                and any(_BOLD_START_RE.match(word) for word in words[:position + 1])
                and not any(is_runner(word) for word in words[:position])):
            continue
        yield position, ((_TYPE_ACCESS_RE.sub("", before), raw), after)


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
