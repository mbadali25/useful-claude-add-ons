"""Reads for scope_guard.py which part of a Bash command is only data (CLDDEV-253).

The guard's trust rules judge a command by its text, so a search for the auto-owner key read as
the change it mentions.
What is only data is found here, and nothing is run:

* `without_reads`: a command that only reads and prints, without what it reads.
* `only_compiles`: a wildcard's files are compiled by `py_compile`, not run.
* `blank_message_literals`: the command without its literal commit and PR messages.
* `slashed_trust_name`, `calls_wildcard`: two shapes the guard refuses (CLDDEV-294).
* `joined_writes`: a writing program's text with its split string literals joined (CLDDEV-254).
* `reaches`: whether bash surely gets to a place in the command outside comments, quotes and
  here-document bodies, so that a here-document opener there is one (CLDDEV-248).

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


# The environment variables that move the verify trust store or the machine config.
TRUST_ENV = {"CLAUDE_CONFIG_DIR", "HOME", "USERPROFILE", "CREW_VERIFY_TRUST_FILE"}
# CLDDEV-294: such a name after a `/`, as `sed -i 's/x/NAME/'` writes it. In lower case `/home`
# is mostly a directory, so there it counts only as the replacement of an `s`, `y` or `tr`, or
# in a perl `q/.../`. `home/settings` is a path (`/mnt/s/users/home/settings.json`).
_SLASHED_NAME_RE = re.compile(
    "/(?:" + "|".join(rf"(?i:{name})" for name in sorted(TRUST_ENV - {"HOME"})) + r"|HOME)\b")
_REPLACED_HOME_RE = re.compile(
    r"(?:(?<![A-Za-z])|(?<=[IM])|(?<=-e)|(?<=-[pn]e))"
    r"(?:(?:s|y|tr)/[^/]*|q[qw]?)/[^/]*?(?<![$\w])home\b(?!/settings)", re.IGNORECASE)
_ESCAPE_RE = re.compile(r"\\(.)", re.DOTALL)
# One whole command that only prints the lines holding a name.
_PRINTS_LINES_RE = re.compile(r"sed -n (['\"])/\w+/p\1 [\w./~][\w./~-]*")


def _escaped(match):
    char = match.group(1)
    return " " if char in "nrt" else char if char.isalnum() else "|"


def slashed_trust_name(text, written):
    """True when `text`, one reading of the command `written`, may write a `TRUST_ENV` name
    that follows a `/`."""
    if isinstance(written, str) and _PRINTS_LINES_RE.fullmatch(written):
        return False
    # An escaped slash is no delimiter: without this it would end the pattern early.
    return any(_SLASHED_NAME_RE.search(reading) or _REPLACED_HOME_RE.search(reading)
               for reading in (text, _ESCAPE_RE.sub(_escaped, text)))


# CLDDEV-254: the gap between two string literals that Python joins, with or without a `+`. Only
# one run of blanks can stand on each side of the `+`, so a failed match costs one pass. A prefix
# straight after a quote needs text on both sides: alone, `'rb'` is a string, not a gap.
_LITERAL_GAP_RE = re.compile(
    r"""\\?["'](?:[\s)\\]*\+[\s(\\]*[rbuf]{0,2}|[\s)\\]+[rbuf]{0,2}|(?<=\w["'])[rbuf]{1,2}(?=["']\w)|)\\?["']""",
    re.IGNORECASE)
# A Python program that writes a file: a write call that is not on a standard stream, a mode that
# writes, or a file moved into place.
_PROGRAM_WRITES_RE = re.compile(
    r"""(?<!stdout)(?<!stderr)(?<!buffer)\.write(?:lines|_text|_bytes)?\s*\("""
    r"""|[,=(]\s*\\?["'](?:[wax][bt+]*|[rbt]+\+[bt]*)\\?["']"""
    r"""|\bos\.(?:open|replace|rename|link|symlink)\b|\bshutil\.(?:copy\w*|move)\b""")


def joined_writes(command):
    """The further readings of a `command` whose program writes a file: its neighbouring string
    literals joined (`'ver' + 'ify'` is `'verify'`), and that with no quote or backslash left.
    Empty when nothing is joined or nothing is written. They can only add a refusal."""
    joined = _LITERAL_GAP_RE.sub("", command)
    if joined == command or not _PROGRAM_WRITES_RE.search(joined):
        return ()
    return joined, re.sub(r"[\"'\\]", "", joined)


# PowerShell: the word after `&`, or after a dot that sources, is the command. A dot sources only
# where a command starts (`Get-ChildItem . *.py` names a directory). The opener, the blanks and
# the word are matched one after the other: in one pattern two runs of blanks stood side by side,
# and a long run was split between them in every way (review 2).
_CALL_RE = re.compile(
    r"""(?:\A|[\n;|&({}=]|\b(?:return|throw|exit)\b)[^\S\n]*\.(?=[\s"'(])|&""")
_BLANKS_RE = re.compile(r"[\s(]*")
_CALLED_WORD_RE = re.compile(r"""\"([^"\n]*)"|'([^'\n]*)'|([^\s"';&|()]+)""")
_COMMAND_END_RE = re.compile(r"[\n;&|]")
# An index (`$tools[$name]`) is no wildcard. It ends at the next bracket of either kind, or a run
# of unclosed ones would be read again from each.
_INDEX_RE = re.compile(r"\$\w+\[[^\[\]]*\]")
_GLOB_RE = re.compile(r"[*?\[]")
_CALLED_WORD_LIMIT = 512  # a longer wildcard word is not read: could not tell, so it may be a script


def calls_wildcard(text, may_name_python):
    """True when a PowerShell reading calls or sources a wildcard path that may be a Python
    script and a variable follows it anywhere in that command, past an option or a bracket
    (`if (. /t/v*.py -or $ids[$p.ProcessId]) {`, CLDDEV-294)."""
    end, last = -1, -1
    for call in _CALL_RE.finditer(text):
        match = _CALLED_WORD_RE.match(text, _BLANKS_RE.match(text, call.end()).end())
        if not match:
            continue
        start, stop = match.span(match.lastindex)
        if stop > end:
            close = _COMMAND_END_RE.search(text, stop)
            end = close.start() if close else len(text)
            last = max(text.rfind("$", stop, end), text.rfind("`", stop, end))
        if last < stop or not _GLOB_RE.search(text, start, stop):
            continue
        if stop - start > _CALLED_WORD_LIMIT:
            return True
        path = _INDEX_RE.sub("", text[start:stop])
        if _GLOB_RE.search(path) and may_name_python(path):
            return True
    return False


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
