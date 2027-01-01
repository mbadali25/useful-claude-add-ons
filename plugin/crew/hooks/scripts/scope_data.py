"""Reads for scope_guard.py which part of a Bash command is only data (CLDDEV-253).

The guard's trust rules judge a command by its text, so a search for the auto-owner key read as
the change it mentions.
What is only data is found here, and nothing is run:

* `without_reads`: a command that only reads and prints, without what it reads.
* `without_git_names`: a revision's path and a date format, not read as a config folder and a copy
  (CLDDEV-288).
* `without_shown_paths`: the first of those also beside programs such as `python`, under more conditions.
* `runs_no_script`: a wildcard's files are compiled by `py_compile` or only read, not run.
* `runs_only_tests`: every program prints, or is pytest given test files by name (CLDDEV-288).
* `blank_message_literals`: the command without its literal commit and PR messages, a last one given as a quoted
  here-document included.
* `slashed_trust_name`, `calls_wildcard`: two shapes the guard refuses (CLDDEV-294).
* `joined_writes`: a writing program's text with its split string literals joined (CLDDEV-254).
* `parsed_text_refusal`: text PowerShell's parser read from a file is run (CLDDEV-306, CLDDEV-312).
* `assigned_readings`, `Budget`: the command with its variables' values spelled out, judged within
  one limit of time and work (CLDDEV-319).
* `drive_path`, `without_cmd_switches`, `reads_msys_paths`: which words Git Bash reads as a drive (CLDDEV-328).
* `git_bash_transfer`: a copy or an unpack into the root that Git Bash shows (CLDDEV-414).
* `variable_destination`: a copy, a move or an unpack goes to a folder that a variable holds.
* `without_plain_notes`: the command without the text of its saved notes, when only plain commands stand beside
  them (ANEWINF-3331).
* `reaches`: whether bash surely gets to a place in the command outside comments, quotes and
  here-document bodies, so that a here-document opener there is one (CLDDEV-248).

A command is read only when all of it is plain: literal words, separators, `2>/dev/null`,
and variables it has itself set to one plain word (or `$HOME`). Anything else (a substitution,
redirect, subshell, brace, comment, `!`, an unquoted backslash, `&>`, `|&`, a newline inside quotes, an
inherited or special variable such as `$BASH_EXECUTION_STRING`, which holds the command's own
text) gives no reading, and the guard then judges the whole command as before. So does any
program not listed here: every list is an allowlist, and what is not on it is not data.
"""
import itertools
import ntpath
import os
import posixpath
import re
import socket
import sys
import time

TEXT_ONLY_LIMIT = 50_000  # characters of a command read here or by the text-only rule
ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# Every character the guard's `_openers` acts on; it passes over any other (CLDDEV-322).
OPENER_MARK_RE = re.compile(r"[\\`$({\"']")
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
_OPTIONS_MATTER = frozenset({"git", "gh", "rg", "sed", "test", "[", "sha256sum", "cmp", "diff"})

# CLDDEV-356: readers for `without_reads` alone, so reading the machine config is not changing
# it. None of them is added to what `runs_no_script` or `only_compiles` accept.
_SHA_OPTIONS = _options("btz", "", "binary text zero tag")
_CMP_OPTIONS = _options("sbl", "", "silent quiet verbose print-bytes")
# No `-l`, which pipes through `pr`, and no `--output`.
_DIFF_OPTIONS = _options("uqsrNwbBiyac", "U", "unified brief report-identical-files recursive")
# jq writes no file itself. Listed: how it prints and exits. Left out, among others: `-f` and `-L`,
# `--rawfile` and `--slurpfile`, `--args`, `-n`, `--` and a shortened long name.
_JQ_OPTION_RE = re.compile(
    r"-[creSMja]+|--(?:compact-output|raw-output|exit-status|sort-keys|monochrome-output|join-output|ascii-output)")
_JQ_LOADS_RE = re.compile(r"\b(?:import|include|modulemeta)\b")  # a filter that reads a module


def _jq_words_are_literal(words):
    """True when the shell hands jq these raw words as written: no `$` or backtick, quoted or not,
    and no unquoted wildcard or brace. One that expands may load a module or name more files."""
    return not any("$" in word or "`" in word or re.search(r"[*?\[{]", _QUOTED_PIECE_RE.sub("", word))
                   for word in words)


def _jq_reads(args):
    operands = [arg for arg in args if arg[:1] != "-"]  # the filter, and at most one file
    return (all(_JQ_OPTION_RE.fullmatch(arg) for arg in args if arg[:1] == "-")
            and 1 <= len(operands) <= 2 and not _JQ_LOADS_RE.search(operands[0]))


_CONFIG_READERS = {
    "jq": _jq_reads,
    "sha256sum": lambda args: _permitted(_SHA_OPTIONS, args, "*?"),
    "cmp": lambda args: _permitted(_CMP_OPTIONS, args, "*?"),
    "diff": lambda args: _permitted(_DIFF_OPTIONS, args, "*?"),
}


def _stage_reads(stage, extra=None):
    name = stage.words[0] if stage.words else None
    check = _READING_COMMANDS.get(name) or (extra or {}).get(name)
    strict = bool(check) and stage.words[0] in _OPTIONS_MATTER
    if not check or strict and any("$" in _QUOTED_PIECE_RE.sub("", word) for word in stage.words):
        return False
    if name == "jq" and not _jq_words_are_literal(stage.words[1:]):
        return False
    # A wildcard git is handed in quotes is a pathspec or a pattern, never more words. A
    # variable in double quotes still shows as `$`.
    shown = _unquoted if strict and stage.words[0] != "git" else _outside_quotes
    return check([shown(word) for word in stage.words[1:]])


def _stage_runs_nothing(stage):
    """True for a `cd`, an assignment or a loop's own words."""
    return _stage_assigns(stage) or stage.words[:1] in ([], ["cd"], ["for"], ["done"], ["fi"])


# -- CLDDEV-370: more shapes that only read, for the machine-config check alone ----------------
# A command that searches for the trust keys is not a change to them. Allow-lists only: a program, option
# or word not understood in full leaves the command judged as before. Nothing here widens `runs_no_script`
# or `only_compiles`. Bash words arrive raw, with their quotes (`_Stage`). An option is read as one only
# where it stands bare; a quoted word that starts with `-` is an option all the same, and is refused.
_SINGLE_RE = re.compile(r"'([^']*)'")
_QUOTED_RE = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"")

_COMMENT_LINE_RE = re.compile(r"(?m)^[ \t]*#[^\n]*")
# Only the program's FIRST `/`, at its start or after `~`, with no quote or comment before it, is
# surely a regex. A later `/` may close one, and reading from there would hide a real `|`.
# The blanks are read once: `[ \t]*!?[ \t]*` split a long run of them every way.
_AWK_REGEX_RE = re.compile(r"""\A((?:[^/"#]*~)?[ \t]*(?:![ \t]*)?)/(?:[^/\\\n"#]|\\[^\n"])*/""")
# A redirect, a pipe, a command, or a call by name (`@`). `>` as "greater than" is refused too.
_AWK_WRITES_RE = re.compile(r"[>@]|(?<!\|)\|(?!\|)|\b(?:system|getline)\b")

_RE_PART = r"(?:[^/\\\n]|\\[^\n])*"
_ADDRESS = rf"(?:[0-9]+|\$|/{_RE_PART}/)"
# Print or number lines, or substitute to stdout: no `w` or `e`, as a command or a flag.
_SED_RE = re.compile(
    rf"(?:(?:{_ADDRESS}(?:,(?:{_ADDRESS}|\+[0-9]+))?)?[p=]|s/{_RE_PART}/{_RE_PART}/[gpiI0-9]*)")

_FIND_FLAGS = frozenset("-empty -print -print0 -o -a -and -or -not -depth -xdev -true -false -L -H -P".split())
_FIND_VALUES = frozenset(("-name -iname -path -ipath -regex -iregex -type -maxdepth -mindepth -mtime -mmin "
                          "-newer -size -user -group").split())
_SORT_RE = re.compile(r"-(?:[bdfghnrsuVc]+|[bdfghnrsuVc]*k[0-9][0-9.,bdfghnrV]*|[bdfghnrsuVc]*t[^\n]?)")
_XARGS_PROGRAMS = frozenset(("grep", "egrep", "fgrep", "ls", "wc", "cat", "head", "tail"))  # none can write
_PREFIX_RE = re.compile(r"(?:LC_ALL|LC_CTYPE|LANG)=[\w.-]+")
# One word the shell hands on as one argument: all in one pair of quotes, or bare with no wildcard.
_WHOLE_RE = re.compile(r"""'[^'\n]*'|"[^$`"\\\n]*"|[\w./:=,+@%~^-]+""", re.ASCII)
# awk's two options that run and write nothing, the value attached or the next word.
_AWK_SEPARATOR_RE = re.compile(r"""-F(?:'[^'\n]*'|[\w.:,;=]*)""", re.ASCII)
_AWK_VALUE_RE = re.compile(r"""[A-Za-z_]\w*=(?:'[^'\n]*'|[\w./:,+-]*)|'[A-Za-z_]\w*=[^'\n]*'""", re.ASCII)


def _bare_variable(words):
    """True when a `$` stands outside single quotes in any word."""
    # Quotes are paired in order: a `'` inside double quotes opens nothing.
    return any("$" in _QUOTED_RE.sub(lambda hit: "" if hit[0][0] == "'" else hit[0], word) for word in words)


def _bare_value(word):
    return _QUOTED_RE.sub(lambda hit: hit[0][1:-1], word)


def _operands(words):
    """Every word is surely an operand: no option, and nothing the shell may turn into one."""
    return not _bare_variable(words) and not any(_bare_value(word)[:1] in ("-", "*", "?") for word in words)


def _no_bare_wildcard(words):
    return not any(re.search(r"[*?{\[]", _QUOTED_RE.sub("", word)) for word in words)


def _awk_program_at(args):
    """The index of awk's program, after `-F` and `-v` alone, or None."""
    index = 0
    while index < len(args) and args[index][:2] in ("-F", "-v"):
        option, attached = args[index][:2], args[index][2:]
        if option == "-F" and attached:
            good = _AWK_SEPARATOR_RE.fullmatch(args[index])
        else:
            value = attached or (args[index + 1] if index + 1 < len(args) else "")
            index += 0 if attached else 1
            good = (_AWK_VALUE_RE if option == "-v" else _WHOLE_RE).fullmatch(value)
        if not good:
            return None
        index += 1
    return index if index < len(args) else None


def _awk_reads(args):
    index = _awk_program_at(args)
    if _bare_variable(args) or index is None or not _SINGLE_RE.fullmatch(args[index]):
        return False
    program = args[index][1:-1]
    if program.startswith("-"):  # quoted or not, awk reads it as an option
        return False
    program = _AWK_REGEX_RE.sub(r"\1x", program)
    return not _AWK_WRITES_RE.search(program) and _operands(args[index + 1:])


def _sed_reads(args):
    index = 0
    while index < len(args) and args[index] in ("-n", "-E", "-r"):
        index += 1
    script = _SINGLE_RE.fullmatch(args[index]) if index < len(args) else None
    return bool(script) and bool(_SED_RE.fullmatch(script[1])) and _operands(args[index + 1:])


def _find_reads(args):
    words = iter(args)
    if _bare_variable(args):
        return False
    for word in words:
        value = _bare_value(word)
        if word[:1] in ("*", "?"):  # unquoted, it may match a file named like an action
            return False
        if value in _FIND_VALUES:
            if next(words, "")[:1] in ("*", "?"):
                return False
        elif value.startswith("-") and value not in _FIND_FLAGS:
            return False
    return True


def _sort_reads(args):
    return (not _bare_variable(args) and _no_bare_wildcard(args)
            and all(_SORT_RE.fullmatch(_bare_value(arg)) for arg in args))


def _column_reads(args):
    return all(re.fullmatch(r"-t|-s[^\n]?", _bare_value(arg)) for arg in args) and not _bare_variable(args) \
        and _no_bare_wildcard(args)


# git commands that only list, each with every word it may take after the subcommand. A word is matched as
# written, so a quoted, joined or unlisted one leaves the command judged as before. No operand: `git branch x`
# makes a branch. `fetch` is not here: it writes, and may run hooks and helpers.
_GIT_LISTS = {
    ("branch",): frozenset(("--show-current", "--list", "--all", "--remotes", "--no-color", "-a", "-r", "-v", "-vv")),
    ("remote",): frozenset(("-v", "--verbose")),
    ("worktree", "list"): frozenset(("--porcelain", "-v", "--verbose")),
}
_REV_RANGE_RE = re.compile(r"[A-Za-z0-9_][\w./~^]*", re.ASCII)
# A format with `%s` or `%%` alone. `%n` sets a variable, and zsh reads a number's argument as arithmetic, where a
# subscript runs a command even from single quotes: `%d` 'a[$(cmd)]'. The one escapes are `\n` and `\t`: any other
# may spell a `%` that a shell reads as a directive.
_PRINTF_FORMAT_RE = re.compile(r"'(?:[^'%\\-]|\\[nt]|%[s%])(?:[^'%\\]|\\[nt]|%[s%])*'")


def _git_lists(args):
    if len(args) > 2 and args[0] == "-C" and _WHOLE_RE.fullmatch(args[1]) and _operands(args[1:2]):
        args = args[2:]
    if args[:2] == ["rev-list", "--count"]:
        return len(args) > 2 and all(map(_REV_RANGE_RE.fullmatch, args[2:]))
    return any(tuple(args[:len(head)]) == head and words.issuperset(args[len(head):])
               for head, words in _GIT_LISTS.items())


def _printf_prints(args):
    """`printf FORMAT WORD...`: never `-v`, which sets a variable."""
    return bool(args) and bool(_PRINTF_FORMAT_RE.fullmatch(args[0])) and not _bare_variable(args)


_CONFIG_CHECKS = {
    "git": _git_lists, "printf": _printf_prints,
    "awk": _awk_reads, "sed": _sed_reads, "find": _find_reads, "sort": _sort_reads, "column": _column_reads,
    "nl": lambda args: all(re.fullmatch(r"-b[atn]", arg) for arg in args),
    "tr": lambda args: not _bare_variable(args),  # reads stdin, writes stdout, takes no file
    "true": lambda args: not args,
}


def _config_reads(words, listed):
    """True when the raw `words` of one command only read. `listed` judges a program of the
    plain reader list from its raw words; it is asked about what `xargs`, `timeout` or a
    locale setting stands in front of."""
    at, size = 0, len(words)  # an index, not a slice for each word passed
    while size - at > 1:
        if _PREFIX_RE.fullmatch(words[at]):
            at += 1
        elif words[at] == "timeout" and re.fullmatch("[0-9]+[smh]?", words[at + 1]):
            at += 2
        else:
            break
    wrapped, words = at > 0, words[at:]
    if words[:1] == ["xargs"]:
        at = 1
        while at < len(words) and words[at] in ("-0", "-r"):
            at += 1
        return at < len(words) and words[at] in _XARGS_PROGRAMS and listed(words[at:])
    check = _CONFIG_CHECKS.get(words[0]) if words else None
    if check and check(words[1:]):
        return True
    return wrapped and bool(words) and listed(words)


# -- PowerShell ------------------------------------------------------------------------------
# Only what is surely read here as PowerShell reads it: words, pipes, `;`, `&&` and newlines. A word is
# bare, or all in one pair of quotes that holds no other quote: no quoted and bare text side by side, no
# `$`, parenthesis, brace, redirect, `&`, `@`, backtick or carriage return (a new statement to PowerShell).
_PS_TOKEN_RE = re.compile(
    r"""(?P<gap>[ \t]+)|(?P<end>[;|\n]|&&)|(?P<word>(?:'[^'"\n]*'|"[^$`"'\n]*"|[\w./\\:~*?=,+^%!\[\]-]+)"""
    r"""(?=[ \t;|\n]|&&|\Z))""",
    re.ASCII)
# No alias that is a native program on some system (`sort`, `cat`, `ls`).
_PS_READERS = frozenset((
    "select-string", "sls", "get-content", "gc", "get-childitem", "gci", "get-item", "test-path",
    "select-object", "select", "measure-object", "measure", "sort-object", "group-object",
    "format-table", "format-list", "convertfrom-json", "out-string"))


def _ps_native_word(word):
    """PowerShell hands `git` or `rg` this word as it is read here. It splits an unquoted `a,b` and
    `-x:y`, drops an empty string, and may re-quote a value that ends in a backslash."""
    if word[:1] in ("'", '"'):
        return len(word) > 2 and word[-2] != "\\"
    return "," not in word and not (word.startswith("-") and ":" in word)


# CLDDEV-402: `robocopy /L` lists what it would copy and changes nothing. Each word must be one of these switches,
# unquoted, or a path or file name. The switches choose what is listed and how it is shown: none names a file
# (`/LOG:`, `/SAVE:`, `/JOB:`) or takes words after it (`/XD`). A path holds no `/` and starts with no blank or dash.
_ROBOCOPY = frozenset({"robocopy", "robocopy.exe"})
_ROBOCOPY_SWITCH_RE = re.compile(
    r"/(?:l|e|s|xj|xjd|xjf|xo|xn|xc|xx|bytes|fp|np|nc|ns|nfl|ndl|njh|njs|ts|x|v"
    r"|(?:r|w|mt|lev|min|max|minage|maxage):[0-9]+)", re.ASCII | re.IGNORECASE)
_ROBOCOPY_PATH_RE = re.compile(
    r"""[\w.*?\\][\w.*?\\:~-]*|(?P<quote>['"])[\w.*?\\][\w .*?\\:~()&,+=-]*(?<!\\)(?P=quote)""", re.ASCII)


def _robocopy_lists(words):
    paths = [word for word in words if not _ROBOCOPY_SWITCH_RE.fullmatch(word)]
    return "/l" in map(str.lower, words) and all(map(_ROBOCOPY_PATH_RE.fullmatch, paths))


def ps_only_reads(command):
    """True when every command of the PowerShell text `command` is a reading cmdlet, a `robocopy` that only
    lists, or a `git` or `rg` that the Bash reader list also accepts."""
    if len(command) > TEXT_ONLY_LIMIT or "--%" in command or not command.isascii():
        return False
    head = command[:200].split(None, 1)  # first: a long command that starts otherwise is not read again
    if not head or head[0].lower() not in _PS_READERS | _ROBOCOPY | {"git", "rg"}:
        return False
    stages, stage, pos = [], [], 0
    while pos < len(command):
        token = _PS_TOKEN_RE.match(command, pos)
        if not token:
            return False
        pos = token.end()
        if token["word"]:
            stage.append(token["word"])
        elif token["end"]:
            stages.append(stage)
            stage = []
    stages.append(stage)
    stages = [words for words in stages if words]
    for words in stages:
        name = words[0].lower()
        if name in _PS_READERS:
            continue
        if name in _ROBOCOPY and _robocopy_lists(words[1:]):
            continue
        if name not in ("git", "rg") or not all(map(_ps_native_word, words[1:])):
            return False
        if not _READING_COMMANDS[name]([_bare_value(word) for word in words[1:]]):
            return False
    return bool(stages)


def _listed(words):
    """True when the raw `words` of one command are a reader's, by `_READING_COMMANDS` or `_CONFIG_READERS`."""
    stage = _Stage()
    stage.words = words
    return _stage_reads(stage, _CONFIG_READERS)


def without_reads(command):
    """`command` without its pipelines that only read and print, for the machine-config check:
    a search pattern that spells the auto-owner key is not a change to it. Beside any other
    program the command stays whole, since that program may be given a reader's words.
    Whole-line comments are read past (CLDDEV-370): a quote may not cross a line here."""
    read = command if "\r" in command else _COMMENT_LINE_RE.sub("", command)
    pipelines = _plain_pipelines(read) or ()
    out, pos = [], 0
    for pipeline in pipelines:
        if all(_listed(s.words) or _config_reads(s.words, _listed) for s in pipeline):
            out.append(read[pos:pipeline[0].start])
            pos = pipeline[-1].end
        elif not all(_stage_runs_nothing(stage) for stage in pipeline):
            return command
    if not out:
        return command
    kept = "".join(out) + read[pos:]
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


def runs_no_script(command):
    """True when `command` is only readers (CLDDEV-288), or `only_compiles` holds. A `cd` may stand
    beside readers, since each is found by its name on PATH, which a plain command cannot set."""
    stages = [stage for pipeline in _plain_pipelines(command) or () for stage in pipeline]
    return only_compiles(command) or any(map(_stage_reads, stages)) and all(
        _stage_reads(stage) or _stage_runs_nothing(stage) for stage in stages)


# -- CLDDEV-288: a revision's path and a date format read as a config folder and a copy ------
# `git show origin/$b:plugin/crew/x` names a path in the repository, not a `crew` folder under
# `$b`; `%cI` in a git format is a date, not the command `ci`. Everything below is an allowlist:
# a word, option, variable or program it does not name leaves the command judged as it was.
_REVISION_PATH_RE = re.compile(
    r"""(\bgit[ \t]+show[ \t]+["']?[\w./-]*\$(?:\w+|\{\w+\})):(?=\w[\w.-]*/+crew/)""")
_COMMIT_DATE_RE = re.compile(r"(%c)[iI]\b")
# `git fetch origin ci/speed`: a branch, not the `ci` copy command. Only as a word of a git command that reads or
# fetches, and in no command that names the config's folders or a git command that fills a folder.
_CI_BRANCH_RE = re.compile(
    r"""((?:\A|[\n;|&(])[ \t]*(?:do[ \t]+)?git[ \t]+(?:diff|fetch|log|ls-tree|rev-parse)[ \t][^\n;|&()"'\\]*?"""
    r"(?<![\w.-])ci)/(?=[A-Za-z0-9])", re.ASCII)
_NO_CI_BRANCH_RE = re.compile(r"\.claude|crew|clone|checkout|submodule", re.I)
# `ci.yml` is a file, not the `ci` copy command (ANEWINF-3331). Not in a command that names the config's folders or a
# patch: there the stray `ci` may be all that refuses a write into them.
_CI_FILE_RE = re.compile(r"(?<![\w.-])(c)i(?=\.ya?ml(?![\w-]))", re.IGNORECASE)
_NO_CI_FILE_RE = re.compile(r"\.claude|crew|\b(?:apply|patch|am)\b", re.IGNORECASE)
# The one command that names it must be a reader: `python3 -m tarfile -e ci.yml ~` unpacks it.
_CI_READER_RE = re.compile(r"(?:\A|(?<=[\n;|&]))[ \t]*(?:cat|grep|head|ls|sed[ \t]+-n|tail|wc)[ \t][^\n;|&<>`()]*")
_PRINTED = "\1"  # stands in a word for what a substitution prints; `\0b` stands for `$b`
_VARIABLE = r"\$(?:(?P<name>[A-Za-z])(?!\w)|\{(?P<braced>[A-Za-z])\})"
_PART = r"(?P<part>\$\{[A-Za-z]:[0-9]+:[0-9]+\})"  # of a value: it may start with `-`, so only `echo` takes it
_PART_TEXT = "\r"  # stands in a word for such a part; no command that is read holds one
_INERT_TOKEN_RE = re.compile(
    rf"""(?P<quiet>(?<![^ \t\n;&|(]){_QUIET_REDIRECT})|(?P<end>&&|\|\||[;|\n])|(?P<gap>[ \t]+)"""
    rf"""|'(?P<single>[^']*)'|(?P<double>")|(?P<call>\$\((?!\())|(?P<close>\))|{_PART}|{_VARIABLE}"""
    r"""|(?P<text>[\w./:,=@%+^~-]+)""", re.ASCII)
_INERT_DOUBLE_RE = re.compile(
    rf"""(?P<close>")|(?P<call>\$\((?!\())|{_PART}|{_VARIABLE}|\\(?P<escaped>[^\r\n])|(?P<text>[^"\\$`]+)""", re.ASCII)
_INERT_DEPTH = 6
_PLAIN = r"[A-Za-z0-9_][\w./-]*"  # one word whatever is around it, never an option or a wildcard
_PLAIN_RE = re.compile(_PLAIN, re.ASCII)
_PLAIN_SET_RE = re.compile(rf"([A-Za-z])={_PLAIN}", re.ASCII)
# How a word that holds a variable may start: an empty variable must not leave an option behind.
_SAFE_START_RE = re.compile(r"[\w./]|\0[A-Za-z](?=[:/.]|\Z)", re.ASCII)
_FORMAT = r"(?:[^%]|%(?:[HhTtPpsSfbBdDn%]|[ac][nNeEldDrtiIsh]|x[0-9a-f]{2}))*"  # no `%G`: it runs gpg
_GIT_OPTION_RE = re.compile(
    r"-(?:q|r|[0-9]+)|--(?:quiet|short|verify|oneline|first-parent|no-merges|stat|shortstat|name-only|name-status)"
    rf"|--(?:format|pretty)={_FORMAT}", re.ASCII)
_GIT_OPERAND_RE = re.compile(r"(?:[\w./^~@-]|\0[A-Za-z])+", re.ASCII)
_GIT_BLOB_RE = re.compile(r"(?:[\w./-]|\0[A-Za-z])+:[\w./-]+", re.ASCII)
_GH_COMMANDS = ("api", "auth token", "pr checks", "pr list", "pr view", "run list")
_GH_OPTION_RE = re.compile(r"-R|--(?:branch|jq|json|limit|paginate|repo|state|user|workflow)")
_GH_TOKEN = f"GH_TOKEN={_PRINTED}"
_TOKEN_SET_RE = re.compile(r"""(?<![^\s;(])GH_TOKEN="\$\(gh auth token(?: --user [\w-]+)?\)"(?=[\s;&]|\Z)""", re.ASCII)
_EXPORTED = frozenset({_GH_TOKEN, "PYTHONDONTWRITEBYTECODE=1"})  # neither chooses what a later word runs
# `b=$(gh pr view 7 --json headRefName --jq .headRefName)`: git allows no blank in a branch name, so `$b` is one
# word. The repository is OWNER/NAME, never HOST/OWNER/NAME, whose server could answer anything.
_GH_REPO = r"(?: (?:-R|--repo) [\w.-]+/[\w.-]+)?"
_HEAD_NAME_RE = re.compile(
    r"""(?<![^\s;])([A-Za-z])=\$\((?:GH_TOKEN="\$\(gh auth token(?: --user [\w-]+)?\)" )?gh pr view """
    rf"(?:[0-9]+|\$([A-Za-z])){_GH_REPO} --json (headRefName|headRefOid){_GH_REPO} "
    r"(?:--jq|-q) (?:\.\3|'\.\3')\)(?=[ \t]*(?:[;\n]|&&|\Z))", re.ASCII)
_FILTER_OPTION_RE = re.compile(r"-[A-Za-z0-9][A-Za-z0-9,-]*", re.ASCII)


def without_ci_files(text):
    """`text` with the name of a `ci.yml` that a reader is given made unlike a copy command. Its length stays, so
    offsets hold."""
    if "ci.y" not in text.lower():  # a plain look first: a long text is not read by one more pattern
        return text
    if not _CI_FILE_RE.search(text) or _NO_CI_FILE_RE.search(re.sub(r"[\"'\\]", "", text)):
        return text
    return _CI_READER_RE.sub(lambda stage: _CI_FILE_RE.sub(r"\1_", stage[0]), text)


def _inert_words(command, pos=0, depth=0):
    """(simple commands, end) of the Bash text from `pos` to its end or, inside `$( )`, to the closing
    parenthesis; a command is a list of (word, has no quotes). (None, pos) when any of it is not on the list of
    what is read: an unquoted wildcard, brace or backslash, any other expansion, a redirect to a file, `&`."""
    commands, words, word, bare, quoted = [], [], None, True, False
    while pos < len(command):
        token = (_INERT_DOUBLE_RE if quoted else _INERT_TOKEN_RE).match(command, pos)
        if not token:
            return None, pos
        kind, pos = token.lastgroup, token.end()
        if kind == "double" or quoted and kind == "close":
            quoted, word, bare = not quoted, word or "", False
        elif kind == "call":
            inner, pos = _inert_words(command, pos, depth + 1) if depth < _INERT_DEPTH else (None, pos)
            if inner is None:
                return None, pos
            commands += inner
            word = (word or "") + _PRINTED
        elif kind == "part":
            word = (word or "") + _PART_TEXT
        elif kind in ("name", "braced"):
            word = (word or "") + "\0" + token[kind]
        elif kind in ("single", "escaped", "text"):
            word, bare = (word or "") + token[kind], bare and kind == "text"
        elif kind == "quiet" and words in ([], [("do", True)]):
            return None, pos  # after a redirect a keyword is a program
        else:  # a gap, a separator, a quiet redirect or the closing parenthesis ends the word
            if word is not None:
                words.append((word, bare))
            word, bare = None, True
            if kind in ("end", "close"):
                commands.append(words)
                words = []
            if kind == "close":
                return (commands, pos) if depth else (None, pos)
    commands.append(words if word is None else [*words, (word, bare)])
    if quoted or depth or any(_PART_TEXT in text for one in commands for text, _ in one
                              if (one[1:] if one[0] == ("do", True) else one)[:1] != [("echo", True)]):
        return None, pos
    return commands, pos


def _plain_variables(commands):
    """({variable: True when a substitution printed its values}, the other commands). A variable is set only to
    plain words, or by a loop over an unquoted substitution, whose values hold no blank. (None, []) for any
    other loop."""
    names, others = {}, []
    for words in commands:
        words = words[1:] if words[:1] == [("do", True)] else words
        texts = [word if bare else "" for word, bare in words]
        if texts[:1] == ["for"]:
            if not re.fullmatch("[A-Za-z]", "".join(texts[1:2])) or texts[2:3] != ["in"] or not all(
                    item == _PRINTED or _PLAIN_RE.fullmatch(item) for item in texts[3:]):
                return None, []
            names[texts[1]] = names.get(texts[1], False) or _PRINTED in texts
        elif texts and all(map(_PLAIN_SET_RE.fullmatch, texts)):
            for text in texts:
                names.setdefault(text[0], False)
        elif texts and texts != ["done"]:
            others.append(words)
    return names, others


def _inert_commands(command):
    """`_plain_variables` of all of `command`, or (None, []) when it is not read. A variable that holds a pull
    request's branch or commit (`_HEAD_NAME_RE`) counts as one a loop printed: one word, that may be anything."""
    if len(_TOKEN_SET_RE.findall(command)) != re.sub(r"[\"'\\]", "", command).count("GH_TOKEN="):
        return None, []  # with a quote in the name, that word is a program's name and not an assignment
    heads = _HEAD_NAME_RE.findall(command)
    commands, _ = _inert_words(_HEAD_NAME_RE.sub(r"\1=HEAD", command))
    names, others = _plain_variables(commands or [])
    if commands is None or names is None or any(number and names.get(number, True) for _, number, _ in heads):
        return None, []  # the number may be an option that asks for something else
    names.update({name: True for name, _, _ in heads if name in names})
    return names, others


def _git_inert(args, printed):
    """True for a git command that reads or fetches from origin, each option and operand on the list."""
    if args == ["worktree", "list"]:
        return True
    kind, rest = args[0] if args else "", args[1:]
    if kind == "show":
        return bool(rest) and all(map(_GIT_BLOB_RE.fullmatch, rest))
    options = [arg for arg in rest if arg.startswith("-")]
    operands = [arg for arg in rest if not arg.startswith("-")]
    if not all(map(_GIT_OPTION_RE.fullmatch, options)) or not all(map(_GIT_OPERAND_RE.fullmatch, operands)):
        return False
    if kind == "fetch":
        return operands[:1] == ["origin"] and not printed and set(options) <= {"-q", "--quiet"}
    if kind == "diff":  # a patch can run a program the repository's config names
        return bool({"--stat", "--shortstat", "--name-only", "--name-status"} & set(options))
    return kind in ("log", "ls-tree", "rev-parse")


def _is_inert(words, names):
    """True when a simple command can only print, fetch from origin or make a plainly named directory."""
    if words[0][0] == _GH_TOKEN and words[1:2] == [("gh", True)]:
        words = words[1:]
    (program, bare), args = words[0], [word for word, _ in words[1:]]
    if program == "export":
        return bare and len(args) == 1 and args[0] in _EXPORTED
    held = {name for arg in args for name in re.findall(r"\0(.)", arg)}
    if not bare or not held <= names.keys():
        return False
    if program == "echo":
        return True
    if program == "printf":  # `-v NAME` and `%n` set a variable
        return bool(args) and re.fullmatch(r"(?!-)(?:[^%\0\1]|%[sd%])*", args[0]) is not None
    if any(_PRINTED in arg or "\0" in arg and not _SAFE_START_RE.match(arg)
           or re.match(r"\0(.)", arg) and names[arg[1]] for arg in args):
        return False
    if program == "git":
        return _git_inert(args, any(names[name] for name in held))
    if program == "gh":
        return any(" ".join(args[:len(known.split())]) == known for known in _GH_COMMANDS) and all(
            _GH_OPTION_RE.fullmatch(arg) for arg in args if arg.startswith("-"))
    if program in ("cut", "grep", "head", "tail", "wc"):
        return all(_FILTER_OPTION_RE.fullmatch(arg) for arg in args if arg.startswith("-"))
    if program == "sed":
        return (args[:1] == ["-n"] and re.fullmatch(r"[0-9]+(?:,[0-9]+)?p", "".join(args[1:2])) is not None
                and not any(arg.startswith("-") for arg in args[2:]))
    if program == "date":
        return all(arg == "-u" or arg.startswith("+") for arg in args)
    if program == "mkdir":
        return bool(args) and all(re.fullmatch(r"[\w./][\w./-]*", arg, re.ASCII) for arg in args)
    return program == "cd" and len(args) == 1 and not args[0].startswith("-")


def without_git_names(command):
    """`command` with the git spellings above made unlike a folder and a copy, for the
    machine-config check, and only when every word of every command in it is proven inert. The rest
    of the text, `/$b` included, stays for that check to judge."""
    if "git" not in command or len(command) > TEXT_ONLY_LIMIT or re.search(r"[\0\1\r]", command) or not (
            _REVISION_PATH_RE.search(command) or _COMMIT_DATE_RE.search(command) or _CI_BRANCH_RE.search(command)):
        return command
    names, others = _inert_commands(command)
    if names is None or not all(_is_inert(words, names) for words in others):
        return command
    if not _NO_CI_BRANCH_RE.search(re.sub(r"[\"'\\]", "", command)):
        command = _CI_BRANCH_RE.sub(r"\1_", command)
    return _COMMIT_DATE_RE.sub(r"\1_", _REVISION_PATH_RE.sub(r"\1,", command))


# `python -m pytest tests/test_verify_trust*.py ... | tail -5` runs pytest, and each file it is given has a name
# that starts with `test_`, so no word of it is the trust script. Every other program must be inert, or it
# could cut the name out of a test file's and run that.
_ANY_NAME = "qANYq"  # stands for `*` in the last part of a test file's path
_TEST_NAME_RE = re.compile(r"(?<![^\s/])test_[\w*]*\.py(?![^\s;|&)])", re.ASCII)
_TEST_FILE_RE = re.compile(r"(?:(?:\0[A-Za-z]|(?:[A-Za-z]:)?)/)?(?:[\w.][\w.-]*/)*test_\w*\.py", re.ASCII)
_TEST_OPTION_RE = re.compile(r"-(?:[qvxsl]+|r[A-Za-z]+|n[0-9]+)|--(?:run-slow|color=no|tb=[a-z]+|maxfail=[0-9]+)")
_TEST_VALUE_RE = {"-p": re.compile(r"no:[a-z_]+"), "-n": re.compile(r"[0-9]+|auto"),
                  "-k": re.compile(r"[^\0\1]*"), "-m": re.compile(r"[^\0\1]*")}
_TAKES_NAMES = frozenset({"echo", "grep", "head", "tail", "wc"})
_DRIVE_SET_RE = re.compile(
    r"""(?<![^\s;&])([A-Za-z])=(?:"([A-Za-z]):(/[\w./-]+)"|([A-Za-z]):(/[\w./-]+))(?=[\s;&]|\Z)""", re.ASCII)
# Inside the quotes nothing that a second shell on the way would read differently.
_WSL_RE = re.compile(
    r"(?:MSYS_NO_PATHCONV=1 +)?wsl(?:\.exe)? +-d +[\w.-]+ +-- +bash +-l?c +'([^'\"\\$`!\n]*)'(?: +2>&1)?", re.ASCII)


def _runs_pytest(words, names):
    """True when a simple command is `python -m pytest`, each option and value on the list and each operand a file
    named `test_*.py`."""
    texts = [word for word, _ in words]
    if texts[:1] == ["PYTHONDONTWRITEBYTECODE=1"]:
        texts, words = texts[1:], words[1:]
    if texts[:1] == ["timeout"] and re.fullmatch("[0-9]+", "".join(texts[1:2])):
        texts, words = texts[2:], words[2:]
    if not texts or not words[0][1] or not _PYTHON_WORD_RE.fullmatch(texts[0]) or texts[1:3] != ["-m", "pytest"]:
        return False
    args, files = iter(texts[3:]), 0
    for arg in args:
        if arg in _TEST_VALUE_RE:
            if not _TEST_VALUE_RE[arg].fullmatch(next(args, "\0")):
                return False
        elif _TEST_FILE_RE.fullmatch(arg):
            if arg[0] == "\0" and names.get(arg[1], True):
                return False
            files += 1
        elif not _TEST_OPTION_RE.fullmatch(arg):
            return False
    return files > 0


def runs_only_tests(command):
    """True when every program in `command` is inert (`_is_inert`) or is pytest given test files, so nothing in it
    runs a script by a name the shell fills in."""
    if len(command) > TEXT_ONLY_LIMIT or _ANY_NAME in command or re.search(r"[\r\0\1]", command):
        return False
    inner = _WSL_RE.fullmatch(command.strip(" \t\n"))
    command = _TEST_NAME_RE.sub(lambda hit: hit[0].replace("*", _ANY_NAME), inner[1] if inner else command)
    # `G:/x` is no name of git's, so a drive is spelled as a folder before the words are read.
    command = _DRIVE_SET_RE.sub(lambda hit: f"{hit[1]}={hit[2] or hit[4]}{hit[3] or hit[5]}", command)
    names, others = _inert_commands(command)
    if names is None or command.count(_ANY_NAME) != sum(
            word.count(_ANY_NAME) for words in others for word, _ in words):
        return False  # a wildcard kept in a variable is filled in where the variable stands
    for words in others:
        if _runs_pytest(words, names):
            continue
        if not _is_inert(words, names) or words[0][0] not in _TAKES_NAMES and any(
                _ANY_NAME in word for word, _ in words):
            return False
    return True


# A git date format of placeholders and punctuation alone: the `ci` in `%ci` is no `Copy-Item`. Only where every
# command on the line reads or prints (`_only_prints`): beside any other program the stray `ci` may be all that stops
# a write into crew's folder (`tar`, `git init --template`, `wget -P`), and no list of such programs is complete. Not
# on a line that names that folder, a patch, or what `_NO_CI_BRANCH_RE` names, either.
_NO_DATE_MASK_RE = re.compile(r"\.claude|crew|clone|checkout|submodule|\b(?:apply|patch|am)\b", re.I)
# Linear: each word before the option starts at its own space and holds none, so there is one way to split them;
# a match starts only where a `git` word starts and no later word is `git`, so no two starts read the same words.
_DATE_FORMAT_RE = re.compile(
    r"""((?<![\w./=-])git(?: -C [\w./:-]+)? (?:log|show)"""
    r"""(?: (?!--(?:format|pretty)=|git(?![\w./=-]))[\w./=-]+)* --(?:format|pretty)=)"""
    r"""'((?:%[A-Za-z]{1,2}|[ :|,._-])+)'""", re.ASCII)


# Programs the lists of `without_reads` do not hold and that write no file, whatever their words. A line with one of
# them is not emptied there, so the format on it is what this mask is for.
_PRINT_ONLY = frozenset(("basename", "df", "dirname", "du", "pwd", "realpath", "uname", "whoami"))


def _only_prints(command):
    """True when every command of the Bash text `command` is on a list of programs that only read and print: those of
    `without_reads`, `_PRINT_ONLY`, and a `date` that shows the time and sets nothing."""
    read = command if "\r" in command else _COMMENT_LINE_RE.sub("", command)
    stages = [stage for pipeline in _plain_pipelines(read) or () for stage in pipeline]

    def prints(stage):
        words = stage.words
        if _listed(words) or _config_reads(words, _listed) or _stage_runs_nothing(stage):
            return True
        if words[:1] == ["date"]:
            return all(word == "-u" or _bare_value(word)[:1] == "+" for word in words[1:])
        return "".join(words[:1]) in _PRINT_ONLY

    return bool(stages) and all(map(prints, stages))


def without_date_formats(command):
    """The Bash `command` with the date placeholders of a quoted git format made unlike a copy."""
    if len(command) > TEXT_ONLY_LIMIT or not _COMMIT_DATE_RE.search(command) \
            or _NO_DATE_MASK_RE.search(re.sub(r"[\"'\\]", "", command)):
        return command
    def masked(hit):
        date = _COMMIT_DATE_RE.sub(r"\1_", hit[2])
        return f"{hit[1]}'{date}'"

    out = _DATE_FORMAT_RE.sub(masked, command)
    return out if out != command and _only_prints(command) else command


# The same operand beside a program that is not inert (`python`, `git worktree add`, `while read`), which may
# write anything. The guard judges that program as before; only the one operand is set aside, as the word
# that a real `git show` reads. So nothing may give the operand's text to another command (`$_`, a function,
# a trap, the shell's history), put another program behind `git`, or make the operand more than one word.
_SHOWN_RE = re.compile(
    r"""(\bgit[ \t]+show[ \t]+(?P<quote>"?)origin/\$(?:[A-Za-z]|\{[A-Za-z]\})):"""
    r"""(?=plugin/crew/[\w./-]+(?P=quote)[ \t]*(?:2>/dev/null[ \t]*)?(?:[|);\n]|&&|\Z))""", re.ASCII)
_SHOWN_WORD_RE = re.compile(r"[\w./-]*\0([A-Za-z]):[\w./-]+", re.ASCII)  # the whole word, nothing glued on
_BESIDE_SHOW = frozenset({"cat", "cd", "cut", "date", "echo", "gh", "git", "grep", "head", "ls", "py", "python",
                          "python3", "tail", "wc"})  # each a program, or a builtin that sets no variable but `$_`


# A `sed` with its script as sed gets it: in double quotes a word has lost its backslashes and may hold a variable.
# What stands before it is never a quote, so each match is also a `sed` of the text without quotes: the two are counted.
_SED_LITERAL_RE = re.compile(
    r"(?<![^ \t\n;|&(])sed[ \t]+-n[ \t]+(?:'[^'\\]*'|[0-9]+(?:,[0-9]+)?p)(?=[ \t\n;|)]|\Z)", re.ASCII)


def _sed_prints(args):
    """True for `sed -n 'SCRIPT' FILE...` whose script is one print or substitution to stdout (`_SED_RE`)."""
    return args[:1] == ["-n"] and bool(_SED_RE.fullmatch(re.sub(r";\Z", "", "".join(args[1:2])))) and not any(
        re.match("-", arg) or re.search("[\0\1]", arg) for arg in args[2:])


# CLDDEV-402: further programs beside the operand, each only with words that let it write and set nothing.
_BESIDE_SHOW_CHECKS = {
    "export": lambda args: [arg in _EXPORTED for arg in args] == [True],  # the token's own text is checked below
    "sed": _sed_prints,
    "sort": lambda args: all(re.fullmatch("-[bdfghnruV]+", arg) for arg in args),  # no operand: it reads the pipe
    "tr": lambda args: True,  # takes no file
    "uniq": lambda args: args in ([], ["-c"]),  # a second operand is a file it writes
}
_PIPE_STATUS_RE = re.compile(r"\$\{PIPESTATUS\[[0-9]\]\}")  # a number
# Read without quotes and backslashes: the config's folder, what may hold or replace a command's words, and a
# loop whose messages are piped on, since git's own message names the path.
_TAKES_TEXT_RE = re.compile(
    r"(?i:\.claude(?![\w-])|\bclaude~[0-9]|\b(?:pwsh|powershell|cmd)\b)|!|\(\)|\$\{?_\b"
    r"|\bdone(?:[ \t]*[12]?>[ \t]*/dev/null)*[ \t]*[12]?>&"
    r"|\b(?:PATH|IFS|alias|function|trap|eval|source|history|fc|BASH_\w+)\b")


def _show_variables(commands):
    """({variable: True when one `for` alone sets it}, the commands that set none), or (None, []). A `for`'s
    values hold no blank; a line that `read` takes and what `x=$(...)` prints may."""
    loose, rest = [], []
    for words in commands:
        words = words[1:] if words[:1] == [("do", True)] else words
        token = words[:1] == [(f"GH_TOKEN={_PRINTED}", False)] and words[1:2] == [("gh", True)]
        words = words[1:] if token else words
        texts = [text if bare else "" for text, bare in words]
        if texts[:2] == ["while", "read"]:
            names = texts[3:] if texts[2:3] == ["-r"] else texts[2:]
            if not names or not all(re.fullmatch("[A-Za-z]", name) for name in names):
                return None, []
            loose += names
        elif len(words) == 1 and re.fullmatch(f"[A-Za-z]={_PRINTED}", words[0][0]):
            loose.append(words[0][0][0])
        else:
            if all(map(_PLAIN_SET_RE.fullmatch, texts)):
                loose += [text[0] for text in texts]
            rest.append(words)
    names, others = _plain_variables(rest)
    if names is None:
        return None, []
    loops = [words[1][0] for words in rest if words[:1] == [("for", True)]]
    return {name: loops.count(name) == 1 and name not in loose for name in {*names, *loose}}, others


def without_shown_paths(command):
    """`command` with the operand of `git show "origin/$b:plugin/crew/..."` made unlike a folder, for the
    machine-config check, when every program beside it is listed and every variable is the command's own."""
    if "git" not in command or len(command) > TEXT_ONLY_LIMIT or re.search(r"[\r\0\1]", command):
        return command
    masked = _SHOWN_RE.sub(r"\1,", command)
    if masked == command or _TAKES_TEXT_RE.search(plain := re.sub(r"[\"'\\]", "", command)):
        return command
    before, after = (_inert_words(_PIPE_STATUS_RE.sub("0", text))[0] for text in (command, masked))
    names, others = _show_variables(before or [])
    if before is None or after is None or names is None or any(
            _PART_TEXT in text for words in before for text, _ in words):
        return command
    for (program, bare), *args in others:
        checked = _BESIDE_SHOW_CHECKS.get(program, lambda _args: False)([word for word, _ in args])
        if not bare or not checked and program not in _BESIDE_SHOW or not names.keys() >= set(
                re.findall(r"\0(.)", " ".join(word for word, _ in args))):
            return command
        if program == "export" and len(_TOKEN_SET_RE.findall(command)) != plain.count("GH_TOKEN="):
            return command  # some token is not what `gh auth token` prints
        if program == "sed" and len(_SED_LITERAL_RE.findall(command)) != len(re.findall(r"\bsed\b", plain)):
            return command  # some script is not read as sed reads it
    for old, new in zip(before, after):
        if old != new:  # the regex found it, but only a real `git show` may have it, not a string or `echo`
            old = old[1:] if old[:1] == [("do", True)] else old
            real = old[:2] == [("git", True), ("show", True)] and len(old) == 3
            shown = _SHOWN_WORD_RE.fullmatch(old[2][0]) if real else None
            if not shown or old[2][1] and not names[shown[1]]:
                return command
    return masked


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


# ANEWINF-3331: what may stand beside a saved note whose body the trust rules skip. An allowlist, and nothing on it
# starts another program: no `git` (aliases, pagers, hooks), no `gh`, no interpreter. A word is bare and plain, so the
# shell changes nothing in it: no quote, backslash, `$`, `~`, wildcard, brace, `=`, `#` or `!`.
_NOTE_WORD = r"[A-Za-z0-9_./:@,+-]+"
_BESIDE_NOTE_RE = re.compile(rf"[ \t]*(?:(cat|cd|echo|head|ls|mkdir|pwd|tail|wc)(?:[ \t]+{_NOTE_WORD})*)?[ \t]*")
_NOTE_HEAD_RE = re.compile(
    rf"[ \t]*cat[ \t]*(?:>>?[ \t]*(?P<to>{_NOTE_WORD})[ \t]*<<[ \t]*'(?P<end>[A-Za-z_][A-Za-z0-9_]*)'"
    rf"|<<[ \t]*'(?P<last_end>[A-Za-z_][A-Za-z0-9_]*)'[ \t]*>>?[ \t]*(?P<last_to>{_NOTE_WORD}))[ \t]*")
_NOTE_FILES = (".md", ".txt")


def without_plain_notes(command, tool, cwd=None):
    """`command` without the bodies of its saved notes, or all of it unless every other part is surely a plain
    command: `cat > FILE <<'WORD'` at the end of its line, FILE a `.md` or `.txt` that is no link to another kind of
    file, and beside it only `_BESIDE_NOTE_RE`, joined by `&&`, `;` or a new line. `cwd` is the folder of the call."""
    if tool != "Bash" or "<<" not in command or re.search(r"[\0\r]", command):  # bash drops a NUL, Git Bash a CR
        return command
    kept, end, moved = [], None, False
    for line in command.split("\n"):
        if end is not None:
            if line != end:
                continue
            end = None
            kept.append(line)
            continue
        kept.append(line)
        *parts, last = re.split(r"&&|;", line)
        head = _NOTE_HEAD_RE.fullmatch(last)
        for part in parts if head else (*parts, last):
            beside = _BESIDE_NOTE_RE.fullmatch(part)
            if not beside:
                return command
            moved = moved or beside[1] == "cd"
        if head:
            end, target = head["end"] or head["last_end"], head["to"] or head["last_to"]
            if moved and not os.path.isabs(target):
                return command
            real = os.path.realpath(os.path.join(cwd if isinstance(cwd, str) else os.getcwd(), target))
            if not (target.endswith(_NOTE_FILES) and real.endswith(_NOTE_FILES)):
                return command
    return command if end is not None else "\n".join(kept)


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


HOME_NAME = r"(?:HOME|(?:env:)?USERPROFILE)"
_UNRESOLVED = rf"\$(?!(?i:{HOME_NAME}|\{{{HOME_NAME}\}})/)[\w:{{}}]+"
_VARIABLE_DEST_RE = re.compile(
    r"""-(?:[A-Za-z]*[Cdt]|o|(?i:Destination(?:Path)?)|-directory|-target-directory)"""
    rf"""[ \t:=]*["']?{_UNRESOLVED}|"""
    # The last operand: options may follow it, and then the end of the command, however that is written.
    rf"""{_UNRESOLVED}(?:/\.claude)?(?:["'/]|(?<=/)\.(?![\w.]))*"""
    r"""(?:[ \t]+(?:/[\w:-]+|-[^\s$;&|)"'<>]*(?:[ \t]+["']?[\w.*][^\s$;&|)"'<>]*["']?)?))*"""
    r"""(?:[ \t]*(?=[;&|\r\n)`]|$)|[ \t]*(?:[0-9*]*|\{\w+\})[<>]|[ \t]+\#|[ \t]*(?<=[ \t"'])\}"""
    r"""|[ \t]+["'$/+]+(?=[ \t;&|\r\n)`]|$))|"""
    r"""(?<=[ \t])\$[\w:{}]+["'](?=[ \t])""")  # the quote closes the shell text that the copy stands in
_ENDS_RE = re.compile(r"[;&|\r\n)]")
_QUOTED_WORD_RE = re.compile(r"'[^'\r\n]*'|\"[^\"\r\n]*\"")
_INNER_RE = re.compile(r"[$<>]\((?:[^()]|\([^()]*\))*\)")


def variable_destination(text, transfer):
    """A copy, a move or an unpack, as `transfer` finds one, can take its folder from an earlier assignment.
    `text` is cut into commands as it stands, and again with each quoted word or substitution that holds no
    copy itself read as one word."""
    def one_word(hit):
        return hit[0] if transfer.search(hit[0]) else _ENDS_RE.sub(",", hit[0])

    # A copy in either cut is in the text with every separator read as a comma: without one, stop here.
    if not transfer.search(_ENDS_RE.sub(",", text)):
        return False
    whole = _INNER_RE.sub(one_word, _QUOTED_WORD_RE.sub(one_word, text))
    for command in dict.fromkeys(_ENDS_RE.split(text) + _ENDS_RE.split(whole)):
        found = transfer.search(command)
        if found and _VARIABLE_DEST_RE.search(command, found.end()):
            return True
    return False


_MSYS_DRIVE_RE = re.compile(r"(?:/proc/cygdrive)?/([A-Za-z])(?=/|\Z)")
_CMD_SWITCHES_RE = re.compile(r"(cmd(?:\.exe)?)((?:[ \t]+/[A-Za-z](?=\s|\Z))+)", re.IGNORECASE)
_RENAMES_CMD_RE = re.compile(r"\b(?:alias|hash|eval)\b|\bcmd=", re.IGNORECASE)
_POSIX_SHELL_RE = re.compile(r"(?<![\w.-])(?:ba|da|k|z)?sh(?:\.exe)?\b", re.IGNORECASE)


def drive_path(word, msys=True):
    """The Windows path of a word that Git Bash reads as one on a drive, or None. `/c` and `/c/` are both
    `c:/`, never the drive-relative `c:`. Without `msys`, only a letter with a slash after it is a drive."""
    if os.name != "nt" or word[:1] != "/" or word[:2] == "//":
        return None
    plain = posixpath.normpath(word)
    drive = _MSYS_DRIVE_RE.match(plain) if msys else None
    if drive:
        return f"{drive[1]}:{plain[drive.end():] or '/'}"
    return f"{word[1]}:{word[2:]}" if re.match(r"/[A-Za-z]/", word) else None


# CLDDEV-414: where a word leads in Git Bash on Windows. Its `/` holds the drives as `/c` and `/g`, so `..` leaves a
# drive, and `/proc` has more names for the same places. A place is the list of its parts from `/`; None is a place
# that cannot be told. Nothing is looked up on disk, and the list is never joined to a string: many `cd` stay cheap.
_PROC_ID_RE = re.compile(r"self|[0-9]+|\$\$|\$\{?\w+\}?")
_PWD_RE = re.compile(r"\$(?:PWD|\{PWD\})(?=/|\Z)")
_HOME_RE = re.compile(rf"(?:~|\$(?:{HOME_NAME}|\{{{HOME_NAME}\}})|%USERPROFILE%)(?=/|\Z)", re.IGNORECASE)
_CD_RE = re.compile(r"cd|pushd|chdir", re.IGNORECASE)
_CD_OPTION_RE = re.compile(r"-[A-Za-z@-]+")
_CD_ALONE_RE = re.compile(r"[ \t\r]*(?:[;&|\n)]|\Z)")
# `tar tf`, `tar -czf`, `unzip -l`: the first word says nothing is unpacked. `f` ends it, or what follows is a name.
_ONLY_LISTS_RE = re.compile(r"(?:(?i:bsd)?(?i:tar)[ \t]+-?[vzjJ]*[tcru][vzjJ]*f?|(?i:unzip)[ \t]+-[ltZ])(?=[ \t])")
# In PowerShell and cmd, where these are commands, `/` is the drive's root. Git Bash has none of them, unless the
# text itself gives the name a meaning.
_PS_TRANSFER_RE = re.compile(r"ci|cpi|mi|copy|move|copy-item|move-item", re.IGNORECASE)
_NAME_GIVEN_RE = re.compile(
    r"\bfunction\s+(?P<word>[\w-]+)|(?<![\w-])(?P<name>[\w-]+)\s*\(\s*\)|\b(?:alias|hash)\b", re.IGNORECASE)


def _windows_place(path):
    """The place of the Windows path `path`, or None when it is on no drive (a network folder)."""
    drive, tail = ntpath.splitdrive(ntpath.normpath(path))
    return [drive[0].lower(), *filter(None, tail.split("\\"))] if re.fullmatch("[A-Za-z]:", drive) else None


def _start_places(cwd):
    """Every place `cwd` may be: Git Bash calls the user's Temp `/tmp`, so `..` from there is `/`."""
    folder, places = ntpath.normcase(ntpath.normpath(cwd)), [_windows_place(cwd)]
    temps = [os.environ.get(name) for name in ("TMP", "TEMP")]
    temps.append(ntpath.join(os.environ.get("LOCALAPPDATA") or "", "Temp"))
    for temp in {ntpath.normcase(ntpath.normpath(temp)) for temp in temps if temp and ntpath.isabs(temp)}:
        if (folder + "\\").startswith(temp + "\\"):
            places.append(["tmp", *filter(None, folder[len(temp):].split("\\"))])
    return places


def _walk(place, steps, folder):
    """Change `place` by `steps`, following the links in `/proc` to `/` and to the running `folder`."""
    for step in steps:
        if step == "..":
            del place[-1:]
        elif step not in ("", "."):
            place.append(step)
            if place == ["proc", "cygdrive"]:  # it holds the drives, as `/` does
                place.clear()
            elif len(place) == 3 and place[0] == "proc" and _PROC_ID_RE.fullmatch(place[1]):
                if step == "root":
                    place.clear()
                elif step == "cwd" and folder is not None:
                    place[:] = folder
    return place


def _place(word, folder):
    """The place `word` names from the place `folder`, as a new list, or None."""
    if re.match(r"[A-Za-z]:(?:/|\Z)", word):
        return _windows_place(word + "/")
    if word[:2] == "//":
        return None
    if word[:1] == "/":
        return _walk([], word.split("/"), folder)
    start, at = folder, _PWD_RE.match(word)
    if not at and (at := _HOME_RE.match(word)):
        start = _windows_place(os.path.expanduser("~"))
    if start is None or not at and word[:1] in "~$%`":
        return None
    return _walk(list(start), word[at.end() if at else 0:].split("/"), folder)


def _holds(place, config):
    """Is `place` the config's own place `config` or above it? The root is above any config, also one that is on no
    drive and so has no place. Names in `/proc` keep their case; those on a drive do not."""
    if not place:
        return place is not None
    if place[0] == "proc":
        return len(place) == 1 or place[1] == "sys" or len(place) == 2 and bool(_PROC_ID_RE.fullmatch(place[1]))
    return config is not None and len(place) <= len(config) and all(
        ours.lower() == theirs.lower() for ours, theirs in zip(place, config))


def _first_transfer(text, transfer):
    """The first copy, move or unpack in `text` that Git Bash itself may run, or None."""
    given = None
    for found in transfer.finditer(text):
        name = found[0].lower()
        if not _PS_TRANSFER_RE.fullmatch(name) or text[max(0, found.start() - 1):found.start()] in ("$", "{", "/"):
            return found
        if given is None:  # once: a text may hold many of these words, and many an `alias`
            hits = list(_NAME_GIVEN_RE.finditer(text))
            given = {(hit["word"] or hit["name"] or "").lower() for hit in hits}
        if name in given or "" in given:  # after any `alias` or `hash` the name may be anything
            return found
    return None


def _git_bash_words(text, transfer, guard):
    """`(word, offset, escaped, operand, unpacks)` for each word: `escaped` when a backslash wrote one of its
    slashes, `operand` when it follows the transfer, `unpacks` when it is an unpack that names no folder."""
    flat = text.replace("\\", "/")
    unpacks = {at for at in guard["_implicit_extracts"](flat) if not _ONLY_LISTS_RE.match(flat, at)}
    for word, at in guard["_config_words"](flat, transfer):
        first = at if flat.startswith(word, at) else at + 1  # a quoted word is reported at its quote
        yield (word, first, "\\" in text[first:first + len(word)], at >= transfer.end(),
               at + word.rfind("/") + 1 in unpacks)


def _far_below(word, start, config):
    """No need to walk: from far below the config a relative `word` cannot reach a folder above it."""
    return start is not None and start[:2] != ["proc", "sys"] and word[:1] not in "/~$" and (
        len(start) - word.count("..") > len(config or ()) + 3)


def _transfers_above(words, start, config, dynamic, text):
    """Follow each `cd` from the place `start`: does a transfer reach a place at or above the place `config`?"""
    here, changing, moved = None if start is None else list(start), False, False
    for word, first, escaped, operand, unpacks in words:
        if moved and unpacks and _holds(here, config):
            return True
        if not changing and _CD_RE.fullmatch(word):
            changing = True
            if not _CD_ALONE_RE.match(text, first + len(word)):
                continue
            word, escaped = "~", False  # `cd` alone goes home
        if changing:
            if _CD_OPTION_RE.fullmatch(word) or escaped and not word.strip("/") and text[first + 1:first + 2] in "\r\n":
                continue
            changing, moved = False, True
            if escaped and word[:1] == "/":  # `cd \` is the root of the drive
                here = here and here[:1]
            elif re.match("[A-Za-z]:[^/]", word):  # `G:\work` once its backslash is gone: some folder on that drive
                here = [word[0].lower(), word[2:]]
            elif here is not None and word[:1] not in "/~$%`-" and word[1:2] != ":":
                _walk(here, word.split("/"), list(here) if "cwd" in word else None)  # in place: `here` may be long
            else:
                here = None if word == "-" else _place(word, here)
        elif not escaped and (operand or dynamic) and word[:1] != "-":
            # A `cd` may not last: in a group, after `||`, or when it fails. So the first folder counts as well.
            for place in (here, start) if moved else (start,):
                if not _far_below(word, place, config) and _holds(_place(word, place), config):
                    return True
    return False


def git_bash_transfer(text, cwd, dynamic, guard):
    """True when `text`, read as Git Bash on Windows reads it, copies, moves or unpacks into the machine config or a
    folder above it. `guard` is scope_guard's own names. This only adds to the guard's other reading, which takes `/`
    for the root of the working folder's drive: what that one refuses stays refused."""
    if os.name != "nt" or not guard["_transfer_in"](text):
        return False
    transfer = _first_transfer(text, guard["_TRANSFER"])
    if not transfer or guard["_MESSAGE_COMMAND"].match(text) and guard["_PLAIN_COMMAND_RE"].fullmatch(text):
        return False
    config = guard["_resolved_machine_config"]()
    # One plain file put into home fills no folder there: the other reading allows it as well.
    if not config or guard["_FILE_TO_HOME"].fullmatch(text.replace("\\", "/")):
        return False
    words, config = list(_git_bash_words(text, transfer, guard)), _windows_place(config)
    return any(_transfers_above(words, start, config, dynamic, text) for start in _start_places(cwd or os.getcwd()))


def without_cmd_switches(text):
    """The Bash command `text` with the switches right after a command `cmd` blanked: `cmd /c build.bat`
    names no drive. Only where all of it is plain (`_plain_pipelines`), so that `cmd` surely starts a
    command, and nothing in it may give `cmd` another meaning. `text` still has its quotes."""
    pipelines = _plain_pipelines(text) if os.name == "nt" and _CMD_SWITCHES_RE.search(text) else None
    stages = [stage for pipeline in pipelines or () for stage in pipeline if stage.words]
    if any(_RENAMES_CMD_RE.search(_unquoted(word)) for stage in stages for word in stage.words):
        return text
    for stage in stages:
        hit = _CMD_SWITCHES_RE.match(text, stage.start)
        if hit:
            text = text[:hit.start(2)] + " " * len(hit[2]) + text[hit.end():]
    return text


# `find a \( -name b \)`: bash hands `find` the words `(` and `)`, and no `\` is a folder's separator. They are
# dropped, so the line is judged as the same `find` without its groups. Only where EVERY word of the text is on the
# list below, so that no word is one the shell has still to work out, and no word begins a `-exec` or `-ok`. Anything
# else (a carriage return, `~`, `$x`, a brace list, a wildcard, two quoted pieces in one word) leaves it as it was.
# Each form begins differently or ends at a mandatory `/`, so the text is read once.
_FIND_WORD_RE = re.compile(
    r"""(?P<blank>[ \t]+)|(?P<cut>&&|\|\||[;|&\n])"""
    r"""|(?:(?P<group>\\[()])|(?P<word>2>&1|2>/dev/null|>/dev/null|[][{}!]|[\w./:=,+-]+"""
    r"""|'[ !"#-&(-z|~]*'"""
    r"""|"[ !#%-\[\]-_a-z|~]*\""""
    r"""|"\$[A-Za-z_]\w*(?:/(?:\$[A-Za-z_]\w*|[\w.-]*))+\"))(?=[ \t\n;|&]|\Z)""", re.ASCII)
_FIND_HEAD_RE = re.compile(r"[ \t]*(?:(?:do|then|else|\{|!)[ \t]+){0,4}(?:timeout[ \t]+[0-9]+[ \t]+)?find[ \t]")


def without_find_groups(command, written=None, as_written=None):
    """The Bash text `command` without the `\\(` and `\\)` words of a plain `find`. `as_written`, when given, must
    hold for `command` and `written`; it is asked only of a text that has a `\\(`."""
    if "\\(" not in command or as_written and not as_written(command, written):
        return command
    kept, done, at, head = [], 0, 0, _FIND_HEAD_RE.match(command)
    while at < len(command):
        hit = _FIND_WORD_RE.match(command, at)
        if not hit:
            return command
        at = hit.end()
        word = (hit["word"] or "").strip("\"'")
        if word.startswith(("-exec", "-ok")) or word in ("function", "alias"):
            return command
        if hit["cut"]:
            head = _FIND_HEAD_RE.match(command, at)
        elif hit["group"]:
            if not head:
                return command
            kept.append(command[done:hit.start()])
            done = at
    return "".join(kept) + command[done:]


# A word with `.p` and a bracket reads as a wildcard Python script. Two are none: the value of a PowerShell property
# (`$_.Properties[0].Value`) where the text holds nothing but the readers and words listed below, and the text in
# single quotes after `--query` of a program named `aws`, or held in a name set once to it. Text with a character
# outside ASCII is left as it was: PowerShell ends a string at a curly quote.
_MEMBER_RE = re.compile(
    r"(?<![^\s({,=;])\$[A-Za-z_]\w*(?:\.(?!py)[A-Za-z_]\w*|\[[0-9]{1,6}\]|\['[A-Za-z][\w-]*'\])+(?=[\s,;)}]|\Z)",
    re.ASCII | re.IGNORECASE)
_PS_DASH_FIRST_RE = re.compile(r"(?:\A|[;|{(\n=,])[^\S\n]*-|-(?:not|and|or|xor|Action)\b", re.IGNORECASE)
_PS_STRING_RE = re.compile(r"""'[^']*'|"[^$"`]*"|['"]""")
_PS_READS_RE = re.compile(
    r"""(?:[\s,;|{}()=]+|-[A-Za-z]+[ \t]+[A-Za-z][\w-]*(?![\w.(:\\/-])|-[A-Za-z]+(?![\w-])|[0-9]+(?![\w.])"""
    r"""|\$[A-Za-z_]\w*(?:\.[A-Za-z_]\w*(?![\w(])|\[[0-9]+\])*(?![\w.\[(:])"""
    r"""|(?:ForEach|Where)-Object(?=[ \t]*\{)"""
    r"""|(?:Get-(?:WinEvent|ChildItem|Item|Process|Service|CimInstance|AD(?:User|Group|Computer|Object))"""
    r"""|(?:Select|Sort|Group|Measure)-Object|Format-(?:Table|List)|Out-String|Write-Output)(?![\w.(:\\/-]))""",
    re.ASCII | re.IGNORECASE)
# The AWS relief reads the whole text as statements of this form and no other, one word at a time:
#   X=<plain value>      X=$(<aws call>)      <aws call>
# where X is one letter, and an `aws call` is `aws`, or a letter set once to the AWS CLI, then plain words, a single
# letter's `$X`, and `--query '<plain text>'`. So no statement can give the name `aws` to another program.
# No `.py` in a query, no `.p` that a bracket could end, and after a `]` only a dot or the end: `.[p]y` is a pattern.
_AWS_WORD_RE = re.compile(
    r"""(?P<blank>[ \t]+)|(?P<end>[;\n])|(?P<close>\))(?=[ \t]*(?:[;\n]|\Z))|(?P<open>[A-Za-z]=\$\()"""
    r"""|(?:(?P<set>(?P<to>[A-Za-z])=(?P<value>'[\w :/.=-]*'|"[\w :/.()=-]*"|[\w:/.=-]+))(?=[ \t;\n]|\Z)"""
    r"""|--query[ \t]+(?P<query>'(?![^'\n]*(?:\.p(?:y|[^a-z])|\][^.']))[\w.,: \[\]-]*')(?=[ \t;\n)]|\Z)"""
    r"""|(?P<word>2>&1|\$[A-Za-z]|"\$[A-Za-z]"|[\w./:=,-]+)(?=[ \t;\n)]|\Z))""", re.ASCII | re.IGNORECASE)
_AWS_CLI_RE = re.compile(
    r"""(["']?)(?:(?:/c|C:)/Program Files/Amazon/AWSCLIV2/)?aws(?:\.exe)?\1""", re.ASCII)


def _without_aws_queries(text):
    """`text` with each query of the AWS CLI as a plain word, when all of it has the form above; else as it was."""
    kept, done, at, names, clis = [], 0, 0, set(), set()
    opened, state = False, "start"  # in `$(`; at a statement's start, in an aws call, or after an assignment
    while at < len(text):
        hit = _AWS_WORD_RE.match(text, at)
        if not hit:
            return text
        at = hit.end()
        if hit["blank"]:
            continue
        if hit["end"] and not opened:
            state = "start"
        elif hit["close"] and opened and state == "call":
            opened, state = False, "set"
        elif hit["open"] and state == "start" and not opened and hit["open"][0] not in names:
            names.add(hit["open"][0])
            opened = True
        elif hit["set"] and state == "start" and not opened and hit["to"] not in names:
            names.add(hit["to"])
            if _AWS_CLI_RE.fullmatch(hit["value"]):
                clis.add(hit["to"])
            state = "set"
        elif hit["query"] and state == "call":
            kept.append(text[done:hit.start("query")] + "_")
            done = at
        elif hit["word"] and state == "call":
            continue
        elif hit["word"] and state == "start" and (
                hit["word"] in ("aws", "aws.exe") or hit["word"].strip('"')[:1] == "$"
                and hit["word"].strip('"')[1:] in clis):
            state = "call"
        else:
            return text
    return "".join(kept) + text[done:] if not opened else text


def _only_reads(text):
    """Is this PowerShell text made of the words listed above and plain strings? Read once, left to right."""
    at, text = 0, _PS_STRING_RE.sub(lambda hit: "0" if len(hit[0]) > 1 else hit[0], text)
    if _PS_DASH_FIRST_RE.search(text):  # a word after such a dash may be a command
        return False
    while at < len(text):
        hit = _PS_READS_RE.match(text, at)
        if not hit:
            return False
        at = hit.end()
    return True


def without_plain_members(text, tool):
    """`text` with each such property or query as a plain word. The caller has seen no runner's name in it."""
    if not text.isascii():
        return text
    if tool == "PowerShell" and (".p" in text or ".P" in text) and _only_reads(text):
        return _MEMBER_RE.sub("_", text)
    if tool == "Bash" and "--query" in text:
        return _without_aws_queries(text)
    return text


def reads_msys_paths(readings, tool):
    """False for PowerShell that names no POSIX shell in any reading: there `xcopy a b /c` ends in a switch."""
    return tool != "PowerShell" or any(map(_POSIX_SHELL_RE.search, readings))


# Literal commit, tag, pull request and issue messages are data too.
MESSAGE_HEAD = re.compile(
    r"(?:git[ \t]+commit|git[ \t]+tag|gh[ \t]+(?:pr[ \t]+(?:create|edit|comment)"
    r"|issue[ \t]+(?:create|comment)))(?=[ \t])")
_BODY_OPTIONS = {"-b", "--body"}
_MESSAGE_WORD = re.compile(
    r"""[ \t]*(?:([;&|\n])|('[^']*'|"[^"$`\\]*"|[\w./:@=,+%-]+)(?=[ \t;&|\n]|$))""")


# CLDDEV-402: `--body "$(cat <<'EOF' ... EOF)"` as the last word of the command. Nothing can take its text up after
# it, and the quoted word makes the body data. An older bash looks for the `)` by counting, so the body's parentheses
# stand in pairs that no quote, backslash or lone backtick can split: it then ends there or not at all.
_DOCUMENT_RE = re.compile(r"""(?<=[ \t])"\$\(cat <<'([A-Z]+)'\n""")
_DOCUMENT_END_RE = re.compile(r"""\n\)"(?:[ \t]+2>&1)?[ \t\n]*""")
_GROUP_TEXT = r"""[^()'"`\\\n]"""
_DOCUMENT_BODY_RE = re.compile(rf"(?:[^()\\\r]|\\(?![()\r])|\((?:{_GROUP_TEXT}|`{_GROUP_TEXT}*`)*\))*")
_TOKEN_BEFORE_GH_RE = re.compile(
    r"""(\A|&&[ \t]+|[;\n][ \t]*)GH_TOKEN="\$\(gh auth token(?: --user [\w-]+)?\)"[ \t]+(?=gh[ \t])""", re.ASCII)


def _blank_last_document(command):
    """`command` with the message document that ends it as `''` and no `GH_TOKEN` before `gh`, or None."""
    at = command.find('"$(cat <<')  # first a plain search: most commands hold no document
    opened = _DOCUMENT_RE.match(command, at) if at > 0 else None
    end = command.find(opened[1], opened.end()) if opened else -1
    if end < 0 or command[end - 1] != "\n" or not _DOCUMENT_END_RE.fullmatch(command, end + len(opened[1])) or not (
            _DOCUMENT_BODY_RE.fullmatch(command, opened.end(), end)):
        return None
    before = _TOKEN_BEFORE_GH_RE.sub(r"\1", command[:opened.start()])
    blank = _blank_words(before + f"'{_PRINTED}'")  # still there unless it is the value of a message option
    return None if _PRINTED in command or _PRINTED in blank else blank


def blank_message_literals(command):
    """Blank complete literal message values only. Stop at ambiguous shell syntax."""
    blank = _blank_last_document(command)
    return _blank_words(command) if blank is None else blank


def _blank_words(command):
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


# CLDDEV-319: a path held in shell variables. No variable's value is worked out: every variable and
# substitution is unknown, whatever the command sets it to, and a path that may be the machine config
# for some value is refused. So no assignment can make a path safe. This only adds a refusal.
_READING_SECONDS = 4.0  # for all readings of one command; the hook allows what it has not judged in 15 s
_MAX_FOLDER = 4096  # characters of a folder changed to, which every word may follow
_SCOPE = r"(?:(?:env|script|global|local|private|using):)?"
_UNKNOWN = "\1"  # in a path: a value not known
_CLAUDE_RE = re.compile(r"\.claude|claude~[0-9]+", re.IGNORECASE)
_CONFIG_TAIL = "crew/config.json"
# A fresh temporary folder is never the config's, but a `..` may leave it. The working one and its
# checkout are not either, unless the command moves to where they may be.
_ELSEWHERE_RE = re.compile(r"\$\(mktemp[ \t]+-d\)")
_WORKING_RE = re.compile(r"\$\((?:pwd|git[ \t]+rev-parse[ \t]+--show-toplevel)\)")
_ELSEWHERE, _WORKING = "/elsewhere", "/working-folder"
_MOVE_RE = re.compile(r"\b(?:cd|pushd|set-location|push-location|sl|chdir)\b([^;&|\n]*)", re.IGNORECASE)
_HOME_VARIABLE_RE = re.compile(
    r"\$(?:env:)?(?:HOME|USERPROFILE)\b|\$\{(?:env:)?(?:HOME|USERPROFILE)\}|%USERPROFILE%", re.IGNORECASE)
_ANY_VARIABLE_RE = re.compile(rf"\$\{{[^{{}}]*\}}|\${_SCOPE}\w+|\$[@*#?!$-]|%\w+%", re.IGNORECASE)
_PARENTHESES_RE = re.compile(r"(\$?)\(([^()]*)\)")
_BACKTICKS_RE = re.compile(r"`([^`]*)`")
_SUBSTITUTION_RE = re.compile(r"\$\(([^()]*)\)")
_ENDS_A_WORD_RE = re.compile(r"[\s;&|<>(){},=#\"']")  # not in quotes
_STRINGS = {False: re.compile(r"""\"(?:\\[\s\S]|[^"\\])*\"|'[^']*'|\\[\s;&|<>(){},=#"'\\]"""),
            True: re.compile(r"""\"(?:`[\s\S]|[^"`])*\"|'[^']*'|`[\s;&|<>(){},=#"'`]""")}  # PowerShell's
_ESCAPES = {False: re.compile(r"""\\([\s;&|<>(){},=#"'\\])"""), True: re.compile(r"`([\s\S])")}
_PLAIN_PATH_RE = re.compile(r"(?<![^\s<>;&|])[~/][^\s;&|<>(){}]*")
_STAGE_LEAD_RE = re.compile(
    r"(?:[ \t]*(?:do|then|else|elif|if|while|until|!|sudo|env|time|nohup|command|builtin|exec|eval|export"
    r"|(?:ba|da|z)?sh[ \t]+-[a-z]*c|[A-Za-z_]\w*\+?=[^\s<>]*)(?=[ \t]))*[ \t]*", re.ASCII)
_ONLY_READS = frozenset({
    "cat", "ls", "grep", "egrep", "fgrep", "rg", "head", "tail", "wc", "stat", "diff", "cmp", "echo", "printf",
    "test", "[", "[[", "jq", "cut", "cd", "pushd", "read", "get-content", "gc", "get-childitem", "gci", "dir",
    "get-item", "gi", "test-path", "write-output", "write-host", "set-location", "push-location", "sl", "chdir",
    "select-object", "select-string", "measure-object", "convertfrom-json"})
_MOVES_TO = frozenset({"cd", "pushd", "set-location", "push-location", "sl", "chdir"})
_NAMED_IS_WRITTEN = frozenset({"tee", "truncate", "touch", "set-content", "add-content", "out-file",
                               "tee-object", "new-item", "sc", "ac", "ni"})
_LAST_IS_WRITTEN = frozenset({"cp", "mv", "install", "ln", "rsync", "scp", "copy", "move", "ditto"})
_SECOND_IS_WRITTEN = frozenset({"copy-item", "move-item", "cpi", "ci", "mi"})
_BEFORE_WRITTEN = {"dd": "of", "curl": "-[A-Za-z]*o|--output", "wget": "-[A-Za-z]*O|--output-document"}
# Programs that put no file in a folder they are given, and those that fill the working one.
_FILLS_NO_FOLDER = _ONLY_READS | {
    "mkdir", "md", "rmdir", "rm", "del", "remove-item", "ri", "find", "du", "tree", "file", "sort", "uniq", "zip",
    "chmod", "chown", "basename", "dirname", "realpath", "readlink", "awk", "sed", "touch", "resolve-path",
    "sha256sum", "md5sum", "export", "for", "in", "case", "return", "exit", "set", "unset", "shift", ""}
_UNPACKS = frozenset({"tar", "bsdtar", "unzip", "7z", "7za", "7zz", "unrar", "unar", "cpio", "expand-archive"})


class _Spent(Exception):
    """The added reading is past its time limit."""


class Budget:
    """The time left for the added reading of one command, for all the forms it is read in."""

    def __init__(self):
        self.end = None
        self.home = _ENDS_A_WORD_RE.sub("_", os.path.expanduser("~").replace("\\", "/").lower())

    def check(self):
        """Called before every step whose number the command decides."""
        if time.monotonic() > self.end:
            raise _Spent

    def refusal(self, command, tool, as_written, reason):
        """`reason` when a path in `command` that holds a variable may be the machine config, or
        None. Out of time, or on any error, it is refused too."""
        self.end = self.end or time.monotonic() + _READING_SECONDS
        try:
            if not re.search(r"[$%`]", command) and not _sets(command, "HOME|USERPROFILE"):
                return None
            if tool == "Bash" and as_written:
                command = without_git_names(without_reads(command))
            return reason if _may_name_config(command, tool != "Bash", self) else None
        except _Spent:
            return ("the trust check ran out of time reading this command's variables, and a command it cannot "
                    "judge is refused; write the paths out or split it into smaller commands")
        except Exception as exc:  # pylint: disable=broad-except
            return (f"the trust check could not read this command's variables ({type(exc).__name__}), and a "
                    "command it cannot judge is refused; write the paths out")


def _sets(command, names):
    """True when `command` may give one of the environment's `names` (`A|B`) a value: anything but
    a use of the name."""
    return bool(re.search(
        rf"(?<![\w$./{{%:-])(?:{names})\b(?![/.-])|\$\{{!?(?:{names}):?=|(?i:(?<!\$)(?<!\$\{{)\benv:(?:{names})\b"
        rf"|\benv:(?:{names})\}}?[ \t]*\+?=|environmentvariable\([ \t]*(?:{names})\b)",
        re.sub(r"[\"'\\`]", "", command)))


def _path_parts(word):
    """The folders and file of a path, `.` and `..` folded. What a `..` leaves of an unknown folder
    is not known."""
    parts = []
    for part in word.lower().split("/"):
        if part == ".." and parts and parts[-1] not in ("..", "~"):
            if _UNKNOWN in parts[-1]:
                parts[-1] = _UNKNOWN
            else:
                parts.pop()
        elif part not in ("", ".") or not parts:
            parts.append(part)
    return parts


def _may_be(parts, target):
    """True when the path `parts` is `target` for some value of its unknown pieces. A folder that is
    not known at all may be empty, or fold away, so the `/` before it counts as part of it."""
    target = "/" + target
    pieces = re.sub(rf"/({_UNKNOWN}+)(?=/)", r"\1", "/" + "/".join(parts)).split(_UNKNOWN)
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


class _Names:  # pylint: disable=too-few-public-methods
    """What a command names, with its quotes and escapes removed: `.claude` or `crew`, and then
    also the config's file name."""

    def __init__(self, command):
        bare = re.sub(r"[\"'\\`]", "", command).lower()
        self.folder = "crew" in bare or ".claude" in bare
        self.file = self.folder and "config.json" in bare


def _may_be_config(word, written, fills, names, home):
    """True when `word`, a path that holds an unknown value, may be the machine config: under a
    literal `.claude/` in any use, or as a folder there that is `written` or that the program
    `fills`; elsewhere only where it is `written` and the command names what is missing."""
    word = re.sub(rf"\A-[A-Za-z]+(?=[~/{_UNKNOWN}])", "", word)
    if os.name == "nt" and re.match(r"/[A-Za-z]/", word):
        word = word[1] + ":" + word[2:]
    if word.lower().startswith(home + "/"):
        word = "~" + word[len(home):]
    parts = _path_parts(re.sub(r"[*?]|\[[^\[\]/]*\]", _UNKNOWN, word))
    for place, part in enumerate(parts):
        if _CLAUDE_RE.fullmatch(part):
            below = parts[place + 1:]
            return (len(below) > 1 or written or fills) and _may_be(below, _CONFIG_TAIL)
    # `$D/c$F` shows a file name that fits; `$F` and `$D/m$F` do not, so there the command must name it.
    shown = parts[-1].strip(_UNKNOWN) != "" and _may_be(parts[-1:], "config.json")
    if not written or not (names.folder if shown else names.file):
        return False
    return any(_may_be(parts, f"{start}/.claude/{_CONFIG_TAIL}") for start in ("~", home))


def _may_enter_config(text):
    """True when `text` moves to a folder under `.claude`, or to one not known while it names that,
    or tells git where its checkout is."""
    return bool(re.search(r"\bGIT_(?:DIR|WORK_TREE)\b", text)) or bool(_CLAUDE_RE.search(text)) and any(
        re.search(r"[$`]", hit[1]) or _CLAUDE_RE.search(hit[1]) for hit in _MOVE_RE.finditer(text))


def _one_word(text, powershell):
    """`text` with a `_` for each character that would end a word, had it not been quoted."""
    def kept(hit):
        inside = _ESCAPES[powershell].sub(
            lambda mark: {"\\": "/", "\n": ""}.get(mark[1], "_"), hit[0] if hit[0][:1] != "'" else hit[0][1:-1])
        return _ENDS_A_WORD_RE.sub("_", inside[1:-1] if inside[:1] == '"' else inside)

    return _PLAIN_PATH_RE.sub(lambda hit: re.sub("[,=]", "_", hit[0]), _STRINGS[powershell].sub(kept, text))


def _whole_paths(text, powershell, budget):
    """The command, its substitutions and the shell text it quotes, each quoted path as one word.
    Line by line too, since a quote in a comment or a here-document opens no string."""
    parts, shown = [], None
    while shown != text:
        budget.check()
        shown, text = text, _ANY_VARIABLE_RE.sub(_UNKNOWN, text)
        for inner in (_SUBSTITUTION_RE,) if powershell else (_SUBSTITUTION_RE, _BACKTICKS_RE):
            parts += inner.findall(text)
            text = inner.sub(_UNKNOWN, text)
    parts.append(text)
    parts += [_ESCAPES[powershell].sub(r"\1", quoted[1:-1]) for part in parts
              for quoted in _STRINGS[powershell].findall(part) if re.search("[\"']", quoted[1:-1])]
    for part in dict.fromkeys(parts):
        budget.check()
        yield _one_word(part, powershell)
        if "\n" in part:
            yield "\n".join(_one_word(line, powershell) for line in part.split("\n"))


def _programs_in(command, powershell, budget):
    """`command` and the text inside each of its substitutions, every variable shown as unknown.
    Then all of it with each quoted path as one word, where the command names `.claude`."""
    text = command.replace(_UNKNOWN, " ")
    if powershell:  # a constant there, which drops what is written to it
        text = re.sub(r"\$(?:null\b|\{null\})", "/dev/null", text, flags=re.IGNORECASE)
    text = _WORKING_RE.sub(_WORKING, _ELSEWHERE_RE.sub(_UNKNOWN if ".." in text else _ELSEWHERE, text))
    home_set = _sets(command, "HOME|USERPROFILE")
    known = text if home_set else _HOME_VARIABLE_RE.sub("~", text)
    if _WORKING in text and _may_enter_config(_without_quotes(known, powershell)):
        known = known.replace(_WORKING, _UNKNOWN)
    found = _shown_unknown(known, powershell, home_set, budget)
    if _CLAUDE_RE.search(re.sub(r"[\"'\\`]", "", command)):
        for part in _whole_paths(known, powershell, budget):
            found += _shown_unknown(part, powershell, home_set, budget)
    return dict.fromkeys(found)


def _without_quotes(text, powershell):
    return re.sub(r"[\"']", "", text.replace("`", "") if powershell else text).replace("\\", "/")


def _shown_unknown(text, powershell, home_set, budget):
    """`text` and what is inside each of its substitutions, without quotes, every variable unknown."""
    text = _without_quotes(text, powershell)
    if home_set:
        text = re.sub(r"(?<![^\s=:>])~(?=[\s/;&|)]|\Z)", _UNKNOWN, text)
    else:
        text = _HOME_VARIABLE_RE.sub("~", text)
    text = re.sub(r"(?<![^\s=:>])~(?:[+-][0-9]*|[0-9]+)(?=[\s/;&|)]|\Z)", _UNKNOWN, text)
    found = []

    def outer(hit):
        if hit.re is _PARENTHESES_RE and not hit[1]:
            return f";{hit[2]};"  # a group, whose text stays where it is
        found.append(hit[hit.re.groups])
        return _UNKNOWN

    shown = None
    while shown != text:
        budget.check()
        shown, text = text, _ANY_VARIABLE_RE.sub(_UNKNOWN, text)
        text = _BACKTICKS_RE.sub(outer, _PARENTHESES_RE.sub(outer, text))
    return [text.replace("$(", _UNKNOWN + " ("), *found]


def _stage_words(stage):
    """A pipeline stage's program, and its words, each with True after a `>`."""
    stage += " "
    words, after = [], ""
    for token in re.findall(r">|<|[^\s<>,=]+", stage[_STAGE_LEAD_RE.match(stage).end():]):
        if token not in "<>" and after != "<":
            words.append((token, after == ">"))
        after = token
    program = words[0][0].rsplit("/", 1)[-1].lower().removesuffix(".exe") if words and not words[0][1] else ""
    return program, words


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
        self.in_place = any(option.startswith(("-i", "--in-place")) for option in options)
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
        return self.program == "sed" and self.in_place

    def fills(self, place):
        """True when the program may put a file in the folder at `place`."""
        if self.program in _FILLS_NO_FOLDER:
            return False
        if self.program in _LAST_IS_WRITTEN or self.program in _SECOND_IS_WRITTEN:
            return self.writes(place)
        # After a `cd`, any value could be a folder.
        return self.unpacks if self.program in _UNPACKS else bool(_CLAUDE_RE.search(self.words[place][0]))


def _extracts(word):
    """True when a word of a `tar` command tells it to extract (`x`, `-xf`, `-xC~/a`)."""
    word = word[0]
    if word in ("--extract", "--get"):
        return True
    letters = re.match(r"-?([A-Za-z]*)", word)
    _, extract, after = letters[1].partition("x")
    return bool(extract) and (letters.end() == len(word) or "C" in after)


def _stage_may_write(stage, folders, names, budget):
    """True when a word of one stage may be the machine config and is not only read."""
    words = [*stage.words, (".", False)] if stage.unpacks else stage.words
    for place, (word, target) in enumerate(words):
        here = place == len(stage.words)  # the working folder, which an archive is unpacked in
        option = word[:1] == "-" and not re.match(rf"-[A-Za-z]+[~/{_UNKNOWN}]", word)
        written = target or not here and place > 0 and not option and stage.writes(place)
        fills = here or not target and place > 0 and stage.fills(place)
        rooted = re.match(r"[/~]|[A-Za-z]:|-", word)
        for folder in ("",) if rooted else ("", *folders):
            budget.check()
            path = f"{folder}/{word}" if folder else word
            if _UNKNOWN in path and _may_be_config(path, written, fills, names, budget.home):
                return True
    return False


def _folders(texts, budget):
    """The folders the command moves to that may hold the config. They count for the whole command:
    a function, a loop or a subshell may run its parts in another order."""
    found = {}
    for text in texts:
        budget.check()
        lowered = text.lower()
        if not any(name in lowered for name in _MOVES_TO):
            continue  # no stage's program can be one of them, and no other stage counts here
        folder = ""
        for stage in re.split(r"[;&|\n(){}]", text):
            budget.check()
            program, words = _stage_words(stage)
            if program not in _MOVES_TO:
                continue
            to = next((word for word, _ in words[1:] if word[:1] != "-"), "~")
            folder = to if re.match(r"[/~]|[a-z]:", to, re.IGNORECASE) else f"{folder}/{to}".lstrip("/")
            if len(folder) > _MAX_FOLDER:
                raise _Spent
            if re.match(r"~/?\Z", folder) or _UNKNOWN in folder or _CLAUDE_RE.search(folder):
                found[folder] = True
    return tuple(found)


def _may_name_config(command, powershell, budget):
    """True when a path in `command` that holds an unknown value may be the machine config."""
    names, reading = _Names(command), not _sets(command, "PATH")
    texts = [re.sub(r"&>>?|(?<!\S)[0-9]+>>?&?|>>|>\||>&", ">", text)
             for text in _programs_in(command, powershell, budget)]
    folders = _folders(texts, budget)
    # Only a path that holds an unknown value is judged, and it is a word or a folder and a word. So
    # a pipeline that holds none is not read, unless a folder does (CLDDEV-322).
    unknown_folder = any(_UNKNOWN in folder for folder in folders)
    for pipeline in dict.fromkeys(itertools.chain.from_iterable(re.split(r"[;&\n(){}]", text) for text in texts)):
        budget.check()
        if not unknown_folder and _UNKNOWN not in pipeline:
            continue
        stages = [_stage_words(stage) for stage in pipeline.split("|")]
        reads = reading and all(program in _ONLY_READS for program, _ in stages)
        for program, words in stages:
            words = [word for word in words if word[1]] if reads else words
            if words and program not in _MOVES_TO and _stage_may_write(
                    _Operands(program, words), folders, names, budget):
                return True
    return False


# CLDDEV-372: an edit target, and the folder of its call, is written as an ordinary path. Windows only.
WINDOWS = os.name == "nt" or sys.platform in ("cygwin", "msys")
SPELLING_REFUSAL = "is not spelled as an ordinary path"
_SPELLED_PREFIX_RE = re.compile(r"[\\/]{2,}[?.]{1,2}(?:[\\/]|\Z)|[\\/]\?\?(?:[\\/]|\Z)")
_SPELLED_SHARE_RE = re.compile(r"(?:[a-z]|admin)\$", re.IGNORECASE)


def _this_host(host):
    """True when a host name is this machine, by its text alone."""
    host = host.split("@")[0].strip(" .").lower()
    label = host.split(".")[0]
    names = {"localhost", os.environ.get("COMPUTERNAME", "").lower()}
    try:
        names.add(socket.gethostname().split(".")[0].lower())
    except OSError:
        pass
    return (label in names - {""} or host.startswith("127.")
            or host.endswith(".ipv6-literal.net") and re.sub(r"[-0]|s.*", "", label) == "1")


def _ordinary_spelling(path):
    if _SPELLED_PREFIX_RE.match(path) or ":" in re.sub(r"\A[A-Za-z]:", "", path):
        return False
    if not re.match(r"[\\/]{2}", path):
        return True
    host, *names = [part for part in re.split(r"[\\/]+", path) if part] or [""]
    return not (_this_host(host) or any(_SPELLED_SHARE_RE.fullmatch(name.strip(" .")) for name in names))


def spelling_refusal(paths, base):
    """Why an edit of `paths`, relative ones read from `base`, is refused for how a path is spelled, or
    None. Text only: nothing is opened or resolved."""
    for path in paths if WINDOWS else ():
        if not all(map(_ordinary_spelling, (re.sub(r"\A[\s\ufeff]+", "", path), ntpath.join(base, path)))):
            return f"{path} {SPELLING_REFUSAL}"
    return None


# -- text that is only written down, for the machine-config check's bare-key rule alone ---------
# A note or a message that names the key changes nothing. Allow-lists only. This lifts one rule,
# the one that refuses the key's bare spelling; every path rule still judges the command.
_NOTE_SUFFIXES = (".md", ".txt", ".log", ".out")
_NOTE_REDIRECT_RE = re.compile(
    r"""(?P<quoted>'[^'\n]*'|"(?:[^"\\\n]|\\.)*")|(?<![0-9&<>\\])>>?[ \t]*(?P<to>[\w./-]+)(?=[ \t\n;&|]|$)""")
# `git commit -F -` reading a here-document with a quoted delimiter that ends the command.
_COMMIT_DOCUMENT_RE = re.compile(
    r"[ \t]*(?:cd[ \t]+[\w./-]+[ \t]*&&[ \t]*)?git[ \t]+commit[ \t]+-F[ \t]*-[ \t]*<<[ \t]*"
    r"'(?P<end>[A-Z]+)'[ \t]*\n(?P<body>.*?)\n(?P=end)[ \t\n]*", re.S)


def _writes_note_stage(stage):
    words = stage.words
    if words[:1] == ["echo"] or words[:1] == ["cd"]:
        return True
    if words[:1] == ["printf"]:  # `-v` sets a variable, PATH included
        return len(words) > 1 and not _unquoted(words[1]).startswith("-")
    return _stage_reads(stage, _CONFIG_READERS)


def only_writes_text(command, cwd):
    """True when `command` only reads, prints, redirects into note files or hands git a literal
    commit message. "Could not tell" is False."""
    # Only a command that spells the key has a rule to lift, so no other command pays for this reading.
    if not isinstance(command, str) or "verifytrust" not in command.lower() or len(command) > TEXT_ONLY_LIMIT \
            or re.search(r"[\0\1\r]", command):
        return False
    document = _COMMIT_DOCUMENT_RE.fullmatch(command)
    if document:  # the first delimiter line ends the document: nothing may follow it
        return document["end"] not in document["body"].split("\n")
    targets = []

    def drop(hit):
        if hit["quoted"]:
            return hit[0]
        targets.append(hit["to"])
        return " "

    pipelines = _plain_pipelines(_NOTE_REDIRECT_RE.sub(drop, command))
    stages = [stage for pipeline in pipelines or () for stage in pipeline]
    if not stages or not all(map(_writes_note_stage, stages)):
        return False
    moved = any(stage.words[:1] == ["cd"] for stage in stages)
    for target in targets:
        if target == "/dev/null":
            continue
        if moved and not os.path.isabs(target):
            return False
        real = os.path.realpath(os.path.join(cwd or os.getcwd(), target))
        if not (target.endswith(_NOTE_SUFFIXES) and real.endswith(_NOTE_SUFFIXES)):
            return False
    return True
