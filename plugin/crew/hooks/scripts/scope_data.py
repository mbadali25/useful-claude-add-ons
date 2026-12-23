"""Reads for scope_guard.py which part of a Bash command is only data (CLDDEV-253).

The guard's trust rules judge a command by its text, so a search for the auto-owner key read as
the change it mentions.
What is only data is found here, and nothing is run:

* `without_reads`: a command that only reads and prints, without what it reads.
* `only_compiles`: a wildcard's files are compiled by `py_compile`, not run.
* `blank_message_literals`: the command without its literal commit and PR messages.
* `slashed_trust_name`, `calls_wildcard`: two shapes the guard refuses (CLDDEV-294).
* `joined_writes`: a writing program's text with its split string literals joined (CLDDEV-254).
* `built_refusal`: a writing program builds a trust name from pieces (CLDDEV-314).
* `parsed_text_refusal`: text PowerShell's parser read from a file is run (CLDDEV-306, CLDDEV-312).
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


# CLDDEV-306: PowerShell's parser returns a tree that holds the text of the file it read. Read
# in one pass over the tokens below, each once; no token pattern looks behind or ahead of itself.
_PARSE_CALL_RE = re.compile(r"::\s*[\"']?Parse(?:File|Input)\b", re.IGNORECASE)
_POWERSHELL_RE = re.compile(r"\b(?:pwsh|powershell)\b", re.IGNORECASE)
# Beside a parse these run text or a script block wherever they stand.
_RUNS_TEXT_RE = re.compile(
    r"(?<![\w./\\-])(?:iex|invoke-expression)\b(?!-)|\b(?:GetScriptBlock|NewScriptBlock|InvokeScript|AddScript)\b"
    r"|\bscriptblock\]\s*::\s*Create\b|\bProcess\]\s*::\s*Start\b", re.IGNORECASE)
_PARSED_TOKEN_RE = re.compile(
    r"(?P<skip>[^\S\r\n]+|\d?>&\d|\{\})|(?P<end>\|\||&&|[;\r\n])|(?P<pipe>\|)|(?P<amp>&)"
    r"|\$\{(?P<braced>[^{}\r\n]{1,128})\}|(?P<open>\$?[({])|(?P<close>[)}])"
    r"|(?P<call>::[^\S\r\n]*[\"']?Parse(?:File|Input)\b[\"']?)"
    r"|[$@](?P<var>(?:\w+:)?\w+)"
    r"|(?P<word>(?:[^\s;&|(){}$@:]|:(?!:))+|[$@:])", re.IGNORECASE)
_PARSED_RUNNER_RE = re.compile(
    r"(?:python[\w.-]*|py|pypy[\w.-]*|(?:ba|z|da|k|a)?sh|uvx?|pipx|node|perl|ruby|cmd|wsl|eval|source|"
    r"invoke-command|icm|start-process|saps|start|invoke-item|ii)(?:\.exe)?", re.IGNORECASE)
_HOST_RE = re.compile(r"(?:pwsh|powershell)(?:\.exe)?", re.IGNORECASE)
_KEEPS_COMMAND = frozenset({"if", "then", "elif", "else", "while", "until", "do", "!", "return", "export",
                            "local", "declare", "readonly", "try", "finally"})
_RUN_WRAPPERS = frozenset({"sudo", "env", "time", "timeout", "nohup", "command", "nice", "exec", "xargs"})
_NAMES_VARIABLE = frozenset({"-ov", "-outvariable", "-variable", "-pv", "-pipelinevariable", "set-variable",
                             "sv", "new-variable", "nv", "for"})
_NOT_A_NAME = frozenset({"null", "true", "false", "_", "psitem", "input"})
_ITEM = ("_", "psitem", "input")
_SETS_RE = re.compile(r"[\w.:\[\]'\"+*/%?,-]*=(?!=)")
_SHELL_SETS_RE = re.compile(r"([A-Za-z_]\w*)\+?=(?!=)")


class _Command:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """What is known of the command being read at one bracket level."""

    def __init__(self, above=0, host=False):
        self.above = above      # commands around this level that run what they are given
        self.host = host        # Bash only: inside the code of `pwsh -c '...'`
        self.quote = None       # the quote that ends that code
        self.any = False        # parsed text anywhere at this level
        self.code = False       # parsed text anywhere in that code
        self.carry = False      # parsed text is piped into this command
        self.piped = False      # something is
        self.restart()

    def restart(self):
        self.start, self.called, self.wrapped = True, False, False
        self.runs = self.options = self.expands = self.blocks = self.reads = False
        self.holds = False      # parsed text in this command
        self.left = []          # variables that a `=` would set


class _ParsedText:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """One pass over a command for `parsed_text_refusal`."""

    def __init__(self, tool):
        self.bash = tool == "Bash"
        self.levels = [_Command()]
        self.names, self.shell_names = set(), set()  # variables that may hold parsed text
        self.sets = []          # (level, name, is a shell's) set by a command not yet ended
        self.word = ""          # the word before this token
        self.line = None        # the state a newline ended, for a pipe that follows it

    def runs(self, text):
        for token in _PARSED_TOKEN_RE.finditer(text):
            kind = token.lastgroup
            if kind == "skip":
                continue
            value = token.group(kind)
            now = self.levels[-1]
            line, self.line = self.line, None
            if kind == "end":
                self._end(value, now, line)
            elif kind == "pipe":
                self._pipe(now, line)
            elif kind == "amp":
                if not now.start:
                    self._end(value, now, None)
                now.called = True
            elif kind == "close":
                self._close()
            elif getattr(self, "_" + kind)(value, now):
                return True
            if kind != "end" or self.word != "|":
                self.word = value if kind in ("word", "pipe") else ""
        return False

    def _end(self, value, now, line):
        if value in "\r\n" and (self.word == "|" or line):
            self.line = line
            return
        self.word = ""
        if value in "\r\n":
            self.line = (now.holds or now.carry,)
        while self.sets and self.sets[-1][0] >= len(self.levels):
            self.sets.pop()
        now.carry = now.piped = False
        now.restart()

    @staticmethod
    def _pipe(now, line):
        now.carry = now.carry or now.holds or bool(line and line[0])
        now.piped = True
        now.restart()

    def _close(self):
        if len(self.levels) == 1:
            return
        done = self.levels.pop()
        while self.sets and self.sets[-1][0] > len(self.levels):
            self.sets.pop()
        now = self.levels[-1]
        now.holds, now.any, now.code = now.holds or done.any, now.any or done.any, now.code or done.any

    def _open(self, value, now):
        if now.options:  # `pwsh -c (...)` is given a value, `pwsh -c {...}` and Bash's are code
            now.runs, now.options = not self.bash and value != "{", False
        if now.called and value != "{" or now.expands and value == "$(":
            now.runs = True
        for name in now.left:  # `$list.Add(...)`
            self._set(name, now)
        now.left = []
        above = now.above + (now.runs and not (now.blocks and value == "{"))
        if now.carry and value == "{":
            self.names.update(_ITEM)
        elif now.piped and value == "{":
            self.names.difference_update(_ITEM)
        now.start = now.called = False
        self.levels.append(_Command(above, now.host))
        return False

    def _set(self, name, now):
        self.sets.append((len(self.levels), name, self.bash and not now.host))

    def _parsed(self, now):
        """Parsed text stands here: True when this command, or one around it, runs it."""
        for _, name, shell in self.sets:
            (self.shell_names if shell else self.names).add(name)
        self.sets.clear()
        now.holds = now.any = now.code = True
        given = now.runs or now.options
        now.start = now.called = now.options = False
        return bool(given or now.above)

    def _call(self, _value, now):
        return self._parsed(now)

    def _var(self, value, now):
        name = value.rsplit(":", 1)[-1].lower()
        if self.word.lower().endswith("[ref]"):
            if len(self.levels) > 1 and self.levels[-2].any:
                self.names.update({name} - _NOT_A_NAME)
            return False
        if now.start and (now.called or self.bash and not now.host):
            now.runs = True
            if now.carry:
                return True
        elif (now.start or now.left) and name not in _NOT_A_NAME:
            now.left.append(name)
        shell = self.bash and name in self.shell_names
        if shell or name in self.names and (now.host or not self.bash):
            if self._parsed(now) or now.expands or shell and now.host:
                return True
        now.start = now.called = False
        return False

    _braced = _var

    def _word(self, value, now):
        if now.quote and now.quote in value.replace("\\" + now.quote, ""):
            now.host, now.quote, now.holds = False, None, now.code
        if self.word.lower() in _NAMES_VARIABLE and not value.startswith("-"):
            self._names(value, now)
        if now.reads:
            self._names(value, now)
        bare = value.replace('"', "").replace("'", "")
        low = bare.lower()
        if now.left:
            sets = _SETS_RE.match(value)
            if sets or low == "in":
                for name in now.left:
                    self._set(name, now)
                now.left, now.start = [], True
                return self._starts(value[sets.end():], now) if sets else False
            if not re.match(r"[.\[,:\]]", value):
                now.left = []
            return False
        if self.bash and _HOST_RE.fullmatch(re.split(r"[/\\]", bare)[-1]):
            now.start, now.runs = True, False  # `bash -c "pwsh ..."`, `xargs pwsh ...`
        if now.options:
            return self._option(value, now)
        if low == "." and now.start:
            now.called = True
            return False
        return self._starts(value, now) if now.start else False

    def _names(self, value, now):
        name = re.sub(r"[^\w]", "", value).lower()
        if name:
            self._set(name, now)
            if now.carry or now.holds:
                (self.shell_names if self.sets[-1][2] else self.names).add(name)

    def _option(self, value, now):
        """A word after `pwsh`: its options, up to the quote that opens its code."""
        if value[0] not in "'\"":
            now.options = not (self.bash and value[0] == "[")
            return False
        now.options, now.start, now.runs = False, True, False
        now.expands = not self.bash and value[0] == '"'
        if self.bash and value.count(value[0]) == 1:
            now.quote, now.code = value[0], False
        elif self.bash:
            now.host = False
        return self._starts(value[1:], now, code=True)

    def _starts(self, value, now, code=False):  # pylint: disable=too-many-return-statements
        """A word where a command may start: True when it runs what is piped into it."""
        bare = value.replace('"', "").replace("'", "")
        low = bare.lower()
        shell = self.bash and not now.host
        sets = _SHELL_SETS_RE.match(value) if shell else None
        if sets:
            self._set(sets[1].lower(), now)
            now.start = sets.end() == len(value.rstrip("'\""))
            return False
        if not bare or low in _KEEPS_COMMAND or bare[0] in "-[" or bare.isdigit():
            return False
        if low in _RUN_WRAPPERS:
            now.wrapped = True
            return low == "xargs" and now.carry
        if value[0] in "'\"" and not (shell or code or now.called or now.wrapped):
            now.start = False  # a string is a value
            return False
        base = re.split(r"[/\\]", bare)[-1]
        if _HOST_RE.fullmatch(base):
            now.start, now.options, now.runs, now.blocks = False, True, not self.bash, True
            now.host = self.bash
            return now.carry
        now.runs = bool(_PARSED_RUNNER_RE.fullmatch(base)) or base != bare
        now.blocks = low in ("icm", "invoke-command")
        now.reads = low == "read"
        now.start = now.wrapped and not now.runs
        return now.runs and now.carry


def _plain_parsed_refusal(text, tool):
    """Why a reading for `tool` is refused, or None: it may run text that PowerShell's parser read
    (`[...Parser]::ParseFile($f, ...)`, `ParseInput`): given or piped to a runner, held in a
    variable first, or made a script block (CLDDEV-306). A parse whose result is only counted,
    listed or printed is not one. Not followed: text written to a file that is run later, a
    function's output, and a member name built at run time."""
    text = text.replace("`", "")
    if not _PARSE_CALL_RE.search(text):
        return None
    joined = text.replace('"', "").replace("'", "")
    if tool == "Bash" and not _POWERSHELL_RE.search(joined):
        return None
    if _RUNS_TEXT_RE.search(joined) or _ParsedText(tool).runs(text):
        return "it runs text PowerShell's parser read, which the guard cannot see; run the file by its path"
    return None


# CLDDEV-312: a second rule for the spellings, holders and runners the one above does not follow. It is
# asked only about a command that rule allows and shares no state with it, so whatever it gets wrong
# it cannot allow what was refused. Keep it that way: extend `_FurtherText`, not `_ParsedText`.
_FURTHER_RUNNER_RE = re.compile(
    r"(?:(?:c|tc|fi|mk|pdk|x|xon|elvi)sh|nu|bunx?|deno|nodejs|npx|npm|pnpm|pnpx|yarn|tsx|ts-node|perl[\d.]+|"
    r"ruby[\d.]+|php[\w.-]*|lua[\w.-]*|rscript|julia|osascript|tclsh[\d.]*|expect|busybox|ssh|plink|docker|"
    r"podman|nerdctl|kubectl|oc|parallel|at|batch|cscript|wscript|mshta|start-job|sajb|start-threadjob|add-type)"
    r"(?:\.(?:exe|cmd|bat|com))?|[\w-]+\.(?:cmd|bat|com)", re.IGNORECASE)
_HOST_CHANNEL_RE = re.compile(r"\b(pwsh|powershell)-(?:preview|lts)\b", re.IGNORECASE)
_FURTHER_NAMES_VARIABLE = frozenset({"set", "-name", "-v"})
_READS_VARIABLE = frozenset({"get-variable", "gv", "-name"})
_VARIABLE_DRIVE_RE = re.compile(r"[\"']?(?:.*\\)?variable:[/\\]?(\w+)[\"']?", re.IGNORECASE)
_READS_INPUT = {"read": "reply", "mapfile": "mapfile", "readarray": "mapfile"}  # and the name each sets by default
# What a function or a called block is given, and the methods that hand each item to a block.
_GIVEN = frozenset({"args", "input", "_", "psitem", "psboundparameters"})
_EACH_RE = re.compile(r"(?:.*\.)?(?:foreach|where)", re.IGNORECASE)
_INVOKE_RE = re.compile(r"(?:.*\.)?(?:dynamic)?invoke(?:returnasis|withcontext)?", re.IGNORECASE)
# What makes a script block or expands text. `[scriptblock]$b` types a parameter, and a string cannot
# be cast to one.
_FURTHER_RUNS_TEXT_RE = re.compile(r"\bExpandString\b|\bscriptblock\](?!\s*\$\w)", re.IGNORECASE)
# What the `function:` drive is given is a function's body: by its variable, or by a command or
# provider call that writes an item. Naming the drive, or listing it, gives it nothing.
_FUNCTION_VARIABLE_RE = re.compile(r"\$\{?function:", re.IGNORECASE)
_FUNCTION_DRIVE_RE = re.compile(r"\bfunction:", re.IGNORECASE)
_WRITES_ITEM_RE = re.compile(
    r"\b(?:(?:set|new|copy|move|rename|add)-(?:item|content)|si|ni|sc|ac|cpi?|copy|mi|mv|move|rni|ren|InvokeProvider)\b"
    r"|\b(?:cd|chdir|sl|pushd|(?:set|push)-location)\s+(?:-(?:literal)?path\s+)?[\w.\\]*function:", re.IGNORECASE)


class _FurtherCommand(_Command):  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """`_Command`, and what `_FurtherText` keeps beside it."""

    def __init__(self, above=0, host=False):
        self.ran = False        # a runner stands at this level or in it
        self.given = False      # so does what a function or a called block is given
        self.function = None    # the function whose body this level is
        super().__init__(above, host)

    def restart(self):
        super().restart()
        self.switch = False     # `switch`, which hands its value to its blocks as `$_`
        self.calls = False      # `& {`: the operands after the block are its `$args`
        self.defines = None     # the function this command defines
        self.param = False      # a block's `param`, whose brackets a command may follow on the same line
        self.further = False    # a runner of CLDDEV-312 stands in this command
        self.test = False       # Bash's `[`, whose substitution is compared, not run


class _FurtherText(_ParsedText):  # pylint: disable=too-few-public-methods
    """One pass over a command for `_further_refusal`."""

    def __init__(self, tool):
        super().__init__(tool)
        self.levels = [_FurtherCommand()]
        self.functions = set()  # functions that may run what they are given

    def _end(self, value, now, line):
        defines = now.defines if value in "\r\n" else None
        super()._end(value, now, line)
        now.defines = defines or now.defines    # its `{` may stand on the next line

    def _close(self):
        if len(self.levels) == 1:
            return
        # pylint: disable=attribute-defined-outside-init
        done = self.levels[-1]
        super()._close()
        now = self.levels[-1]
        now.ran, now.given = now.ran or done.ran or done.runs, now.given or done.given
        if done.function and done.ran and done.given:
            self.functions.add(done.function)
        if now.calls and done.ran and done.given:
            now.runs = True
        if now.param:
            now.start, now.param = True, False
        if now.switch and done.any:
            self.names.update(_ITEM)

    def _open(self, value, now):
        now.ran = now.ran or now.runs or now.options
        now.calls = value == "{" and now.called
        shell = self.bash and not now.host
        # Bash runs what a substitution prints when it stands as the command: not `x=$(...)`.
        if value == "$(" and shell and now.start and not now.test and self.word.strip("\"'")[-1:] != "=":
            now.runs = True
        super()._open(value, now)
        if now.holds and _EACH_RE.fullmatch(self.word.strip("\"'")):
            self.names.update(_ITEM)
        inner = self.levels[-1] = _FurtherCommand(self.levels[-1].above, now.host)
        if value == "{":
            inner.function, inner.given = now.defines, bool(now.defines) and now.given
        elif now.defines:       # `function f($x) {`: a parameter is what it is given
            now.given = inner.given = True
        if shell and value in "({":  # `| (sh)`, `| { sh; }`, `| tee >(sh)`
            inner.carry = now.carry or now.holds and self.word.endswith(">")
        return False

    def _var(self, value, now):
        now.given = now.given or value.rsplit(":", 1)[-1].lower() in _GIVEN
        if super()._var(value, now):
            return True
        now.ran = now.ran or now.runs or now.options
        inner = re.match(r"[!#]?(\w*)", value)[1].lower()  # Bash's `${a[0]}`, `${!a}`, `${a:-b}`
        return (self.bash and not now.host and inner in self.shell_names and not self.word.lower().endswith("[ref]")
                and self._parsed(now))

    _braced = _var

    def _word(self, value, now):
        before = self.word.lower()
        drive = _VARIABLE_DRIVE_RE.fullmatch(value)
        if before in _FURTHER_NAMES_VARIABLE and not value.startswith("-"):
            self._names(value, now)
        elif drive:
            self._names(drive[1], now)
        if drive or before in _READS_VARIABLE:  # `Get-Variable a -ValueOnly`, `Get-Content variable:a`
            name = (drive[1] if drive else re.sub(r"[^\w]", "", value)).lower()
            start, called = now.start, now.called
            if name in self.names and (now.host or not self.bash) and (self._parsed(now) or now.expands):
                return True
            now.start, now.called = start, called  # the word may be the command as well
        bare = value.replace('"', "").replace("'", "")
        low = bare.lower()
        now.param = low == "param" and not now.piped and (now.start or now.options)
        now.given = now.given or low == "param"
        if before in ("function", "filter") and low:
            now.defines = low.rsplit(":", 1)[-1]  # `function script:f`
        if _INVOKE_RE.fullmatch(bare) and "." in bare:
            now.runs = now.further = True
        return super()._word(value, now)

    def _starts(self, value, now, code=False):
        literal = value[:1] in ("'", '"') and not (self.bash and not now.host or code or now.called or now.wrapped)
        ran = super()._starts(value, now, code)
        bare = value.replace('"', "").replace("'", "")
        low = bare.lower()
        now.test = now.test or bare in ("[", "[[")
        if literal:
            return ran
        now.further = (now.further and not code or bool(_FURTHER_RUNNER_RE.fullmatch(re.split(r"[/\\]", bare)[-1]))
                       or low.rsplit(":", 1)[-1] in self.functions)
        now.runs = now.runs or now.further
        now.ran = now.ran or now.runs or now.options
        now.blocks = now.blocks or low in ("start-job", "sajb", "start-threadjob")
        now.switch = low == "switch"
        if low in _READS_INPUT:
            now.reads = True
            self._names(_READS_INPUT[low], now)
        return ran or now.further and now.carry


# Other spellings of a parse. `::ParseFile` is written for each in a further reading.
_JOINED_LITERAL_RE = re.compile(r"""["']\s*\+\s*["']""")
_QUOTED_PARSE_RE = re.compile(r"""\\?["']{1,4}(Parse(?:File|Input))\\?["']{1,4}""", re.IGNORECASE)
# The parser's type, or a method that is found by a name: beside one, a quoted name may be a call.
_CALLS_BY_NAME_RE = re.compile(
    r"\bParser\b|::\s*[($]|\.\s*(?:GetMethods?|GetMembers?|GetRuntimeMethods?|InvokeMember)\b", re.IGNORECASE)
_AFTER_COLONS_RE = re.compile(r"::\s+")
_VARIABLE_PROVIDER_RE = re.compile(r"\bvariable::", re.IGNORECASE)
_COMMENT_START_RE = re.compile(r"<#|(?:(?<=[\s;|&(){}:])|\A)#")
_STRINGS_AND_COMMENTS = {
    "": _COMMENT_START_RE,
    **{quotes: re.compile(rf"[{quotes}]|{_COMMENT_START_RE.pattern}") for quotes in ("'", '"', "'\"")}}


def _without_comments(text, quotes):
    """`text` with a blank for each PowerShell or Bash comment that no string holds. `quotes` are the
    marks that open a string: which do is not known for code that Bash was given in quotes. A
    comment or string without its end is left as written."""
    out, pos, start = [], 0, 0
    marks = _STRINGS_AND_COMMENTS[quotes]
    unclosed = set()
    while True:
        mark = marks.search(text, pos)
        if not mark:
            return "".join(out) + text[start:]
        opener, pos = mark.group(), mark.end()
        closer = {"<#": "#>", "#": "\n"}.get(opener, opener)
        if opener in unclosed:
            continue
        end = text.find(closer, pos)
        if end < 0 and opener != "#":
            unclosed.add(opener)
            continue
        end = len(text) if end < 0 else end
        if opener in "<#":  # both comments; a line comment leaves its newline
            out.append(text[start:mark.start()] + " ")
            start = end + 2 if opener == "<#" else end
        pos = end + (0 if opener == "#" else len(closer))


def _called_by_name(text):
    """`text` with each other spelling of a parse, and of the variable drive, written as the plain one."""
    text = _AFTER_COLONS_RE.sub("::", _JOINED_LITERAL_RE.sub("", text))
    text = _VARIABLE_PROVIDER_RE.sub("variable:", text)
    return _QUOTED_PARSE_RE.sub(r"::\1", text) if _CALLS_BY_NAME_RE.search(text) else text


_ESCAPED_WORD_RE = re.compile(r"(?<![\w./:\\-])[\w./-]*(?:\\[\w./-]+)+")


def _without_escape(match):
    """Bash drops the backslash of `p\\wsh`. In `C:\\x\\py.exe`, given in quotes, it separates."""
    word = match.group().replace("\\", "")
    base = _HOST_CHANNEL_RE.sub(r"\1", word.split("/")[-1])
    program = any(names.fullmatch(base) for names in (_HOST_RE, _PARSED_RUNNER_RE, _FURTHER_RUNNER_RE))
    return word if program else match.group()


def _backticks_as_calls(text, quoted):
    """Bash: each pair of backticks as `$(` and `)`. With `quoted`, not one in single quotes."""
    count = 0

    def bracket(match):
        nonlocal count
        if match.group() != "`":
            return match.group()
        count += 1
        return "$(" if count % 2 else ")"

    return re.sub(r"'[^']*'|`" if quoted else "`", bracket, text)


def _parse_readings(text, tool):
    """The readings of a command that `_further_refusal` judges, the plain one first. One that
    refuses is enough."""
    plain = [text.replace("`", "")]
    if tool == "Bash":
        joined = text.replace("\\\n", "").replace("$'", "'").replace('$"', '"')
        joined = _ESCAPED_WORD_RE.sub(_without_escape, joined)
        plain += [reading.replace("`", "") for reading in (
            joined, _backticks_as_calls(joined, False), _backticks_as_calls(joined, True))]
    else:  # a backtick at the end of a line continues it
        plain.append(re.sub(r"`\r?\n", " ", text).replace("`", ""))
    plain = list(dict.fromkeys(plain + [_HOST_CHANNEL_RE.sub(r"\1", reading) for reading in plain]))
    commented = [_without_comments(reading, quotes) for reading in plain if "#" in reading
                 for quotes in _STRINGS_AND_COMMENTS]
    every = list(dict.fromkeys(plain + commented))
    return dict.fromkeys(every + [_called_by_name(reading) for reading in every])


def _gives_a_function_its_body(joined):
    return bool(_FUNCTION_VARIABLE_RE.search(joined)
                or _FUNCTION_DRIVE_RE.search(joined) and _WRITES_ITEM_RE.search(joined))


def _further_refusal(text, tool):
    """`_plain_parsed_refusal` for what that does not follow (CLDDEV-312): the call by another
    spelling, a comment before the runner, text handed on by `Set-Variable`, `switch`, `.ForEach`, a
    block or a function, more runners, Bash's escapes, backticks and `mapfile`."""
    for reading in _parse_readings(text, tool):
        joined = reading.replace('"', "").replace("'", "")
        if not _PARSE_CALL_RE.search(reading) or tool == "Bash" and not _POWERSHELL_RE.search(joined):
            continue
        if (_RUNS_TEXT_RE.search(joined) or _FURTHER_RUNS_TEXT_RE.search(joined)
                or _gives_a_function_its_body(joined) or _FurtherText(tool).runs(reading)):
            return "it runs text PowerShell's parser read, which the guard cannot see; run the file by its path"
    return None


def parsed_text_refusal(text, tool):
    """Why a reading for `tool` is refused, or None: it may run text that PowerShell's parser read.
    The verdict of `_plain_parsed_refusal` stands; `_further_refusal` can only add to it. Not
    followed: text written to a file that is run later, a function's output, a member name built at
    run time other than by joining literals, and a runner this file does not list."""
    return _plain_parsed_refusal(text, tool) or _further_refusal(text, tool)


# CLDDEV-314: a name that a program builds from pieces: joined past a comment, from variables, by `join`,
# a path's parts, a format or character codes; in Python, node or PowerShell. Like CLDDEV-312's, it is
# a second rule: asked only about a command every other trust rule allows, with state of its own, so
# whatever it gets wrong it cannot allow what was refused. Not followed: a function's arguments, a
# slice, a decoder such as base64, a file that is read, `getattr`, and a writer not listed here.
AUTO_REFUSAL = ("it changes verifyTrust.autoOwners, the verify gate's trust root; "
                "only the owner hand-edits it")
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
# The time of the pass has one bound: it runs only for a command `may_build` names, and the hook judges
# each of those in a process that it kills, and a kill refuses (`scope_guard._judge_in_child`). So this
# looks for bare words, with no pattern that could itself be slow, past any mark that parts a word.
_NO_MARKS = str.maketrans("", "", "'\"`\\")
_CALLED_WRITERS = ("write", "open", "replace", "rename", "link", "remove", "truncate", "rmdir", "copy", "move",
                   "rmtree", "touch", ".rm", "rmsync", ".cp", "cpsync", "system", "run", "call", "output", "exec",
                   "spawn")
_POWERSHELL_WRITERS = ("-content", "out-file", "tee-object", "streamwriter", "-item", "file]")
_POWERSHELL_SHORT_RE = re.compile(
    r"\b(?:sc|ac|cpi|cp|copy|mi|mv|move|ri|rm|del|erase|ren|rni|ni|tee)\b|>[ \t]*[\"'`\\($]", re.IGNORECASE)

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


def may_build(command, tool):
    """Whether one of the programs in `command` could build a string and write a file: asked of the
    command as written, in time linear in its length. False skips the pass."""
    joined = command.replace("\r\n", "\n").replace("\\\n", "").replace("`\n", "")
    bare = joined.translate(_NO_MARKS).lower()
    if "(" in bare and any(word in bare for word in _CALLED_WRITERS):
        return True
    return (tool == "PowerShell" or "pwsh" in bare or "powershell" in bare) and (
        any(word in bare for word in _POWERSHELL_WRITERS)
        or any(map(_POWERSHELL_SHORT_RE.search, (command, joined, bare))))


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

        return self._kept(_Text(_SLOT_RE.sub(fill, template.value), True))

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


def built_writes(command, tool, spent):
    """The strings that the programs in `command` build, when one of them writes a file; else none."""
    powershell, node = tool == "PowerShell", bool(_NODE_RE.search(command))
    quotings = [False, True] if powershell or _POWERSHELL_RE.search(command) else [False]
    folds = [_Fold(text, quoting, node, spent).run()
             for text in _programs(command, powershell) for quoting in quotings]
    built = dict.fromkeys(value for fold in folds for value in fold.built)
    if not built or not (any(fold.writes for fold in folds) or _writes_by_name(command, len(quotings) > 1)):
        return ()
    return tuple(built)


def built_refusal(written, readings, tool, names_config):
    """Why the command `written`, given as its `readings`, is refused for a trust key, config or store
    that one of its programs builds the name of, or None. `names_config` is the guard's test of one
    text; it asks the disk about each word, so each name is judged once. Nothing here, `readings`
    included, is worked out unless `may_build` says so of what is `written`."""
    if not may_build(written, tool):
        return None
    spent = [0]
    try:
        built = dict.fromkeys(value for reading in dict.fromkeys(readings)
                              for value in built_writes(reading, tool, spent) if _TRUST_NAME_RE.search(value))
    except _TooMuch:
        return WORK_REFUSAL
    if any("verify-trust.json" in value.lower() for value in built):
        return STORE_REFUSAL
    # Each on its own: a directory in one name and a file in another are no path.
    return AUTO_REFUSAL if any(map(names_config, built)) else None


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
