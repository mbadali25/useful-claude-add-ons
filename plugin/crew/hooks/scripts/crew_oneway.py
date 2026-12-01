"""The one-way lane's command-text tripwire, REPORT-ONLY (R-34a, R-34b, R-34c).

    python3 crew_oneway.py judge [--shell bash|powershell] [--cwd DIR]
        [--own-branch NAME]... [--own-worktree DIR]... -- "<command>"
    python3 crew_oneway.py payload          (a PreToolUse JSON payload on stdin)
    python3 crew_oneway.py shapes

The revision-3 plan's one-way list (4.3) names operations only the owner may
approve. This module recognises three of them in the text of a command a
model runs, or in a file tool's payload, and nothing else:

- `hand-edit-terraform-state`: `terraform`, `tofu` or `terragrunt` running
  `state <write>` (anything but `list`, `show`, `pull`, `identities`),
  `import`, `taint`, `untaint`, `force-unlock` or `refresh` (R-34a); and any
  command or file tool that writes a terraform state file directly (R-34b).

A *state word* is a word whose basename (quotes, brackets and trailing
slashes stripped) ends in `.tfstate` or `.tfstate.<anything>`, any case:
`terraform.tfstate.backup` and the workspace directory `terraform.tfstate.d`
count. The word is also read with its quote characters taken out
(`terra"form.tf"state`) and with its escapes taken out too
(`terraform.tfstat\\e`); any reading counts. In `-x=v` the value `v` is
read, and the word is an *option value*; after the command's first `--` the
whole word is read (`-name.tfstate.bak=notes.txt` is a state word there).
A state file is written by:

- a redirection whose operator holds `>` into a state word, whatever the
  head (`tfstate-redirect`; a target's quotes are joined as the shell joins
  them); an unexpanded write target (`$`, backtick, `%`) in a segment that
  holds a state word, a lifted input target included, is `could-not-tell`;
- a state word after a writing head: the remove, move, write and in-place
  heads, the last positional of a copy head, `aws s3 rm|mv|cp`, `gsutil
  rm|cp`, `az storage blob upload|delete`, and `git rm|mv|checkout|restore`
  after git's global options. A read head (`cat`, `jq`, `ls`, ...) or a git
  read (`status`, `diff`, `add`, `commit`, ...) is clear; any other head
  with a state word after it is `could-not-tell`. Every word after the
  command's first `--` is a positional, never an option. A terraform head is
  judged by its own table only (head precedence);
- `Write`, `Edit`, `MultiEdit` or `NotebookEdit` naming a state file, its
  paths read as `scope_guard.targets` reads them; with no readable path the
  payload is `could-not-tell`.

- `delete-others-branch` (R-34c): `git branch` with `-d`/`-D`/`--delete`
  (not `-r`/`--remotes`), `git push` with `--delete`/`-d` anywhere after
  `push` or a `:ref` / `+:ref` refspec, `git push --prune|--mirror`
  (`push-prune`, could-not-tell), and `git update-ref -d refs/heads/<name>`
  (a `refs/tags/` ref is clear; any other ref, `HEAD` included, is
  could-not-tell: git follows a symbolic ref to a branch the command does
  not name);
- `delete-others-worktree` (R-34c): `git worktree remove <path>`.

Stricter reading added after the independent review of R-34c (its BLOCK and
follow-up L-0949; these rules have not been reviewed themselves). In a
delete, a word that may expand is could-not-tell wherever it stands: `$`, a
backtick or `%` in the raw pass, a glob character, a PowerShell splat
(`@name`); so `push -d $DEST own`, `branch -D --sort $SORT own` and
`branch -D -$X own` are. Among git's globals such a word makes the
subcommand unreadable (`git-sub-unseen`, or `git-repo-unseen` beside a
delete) unless it is one whole quoted token standing as an option's value
(`-C "$DIR"`), which is one word whatever it holds. A `-c alias.<x>=...`
or `--config-env alias.<x>=...` global makes a subcommand that is no
delete `git-sub-unseen`. The raw pass keeps two quote readings, one blind
to escapes and one following them, trusts a word only when neither has a
quote open, and carries both across its cuts: a segment cut at a
separator, or stopped by a `#`, inside a quote it opened is never clear
when its git subcommand is a delete one or is not reached; and when a
segment starts inside a quote, or a misread word stands at or before its
head, every later word that may be `git` is judged too, in a repository
crew cannot see (`env "A=b c" git branch -D own`). A worktree path equal
to an own worktree is clear only when it has a root; a relative one is
`worktree-owner-unseen`. Left as they were: a relative cwd still places an
own branch delete inside a relative own worktree, and `git -C "" ...` is
still reported as a repository crew cannot see (L-0949 item 4).

"Others" is read from the caller's context, `{cwd, own_branches,
own_worktrees}`; the module probes nothing. A target not in `own_branches`
is a hit wherever the command runs; an own name is clear only when the
command's directory (`cwd`, then each `-C`) is inside an own worktree, else
could-not-tell. A worktree path is resolved against that directory and is
clear only when it equals an own worktree. No own list, no `cwd` where one
is needed, an expanded or globbed target, an option (or the worktree
subcommand) the raw pass left holding a quote, a word after the subcommand
the raw pass may have misread (an empty `""` it dropped, half of a quoted
space, a word holding an escape), or a repository crew cannot
see (`--git-dir`, `--work-tree`, `--namespace`, a `-C` holding `$` ` % * ?
[ or a leading `~`, a leading `GIT_DIR=`/`GIT_WORK_TREE=`/`GIT_NAMESPACE=`/
`GIT_COMMON_DIR=`, a global the raw pass may have misread such as
`--git-"dir"=x`) is could-not-tell, never clear. A word the raw pass may
have misread keeps a command that is no delete clear only when no reading of
it could be an option, a `:ref` refspec or the worktree subcommand
(`git branch --list --format "a b" > out` is clear). In the raw pass a
word holding `$` ` % keeps a branch, push or update-ref read as no delete
from clear (`git branch $FLAGS x`, `git push origin $B`); an expanded or
globbed `refs/tags/` or update-ref target and a globbed worktree
subcommand (`rem*`) are could-not-tell. A bash
backslash-newline (a PowerShell backtick-newline) is read both as the text
has it and joined, the findings of both kept (`GIT_\\<newline>DIR=x`). A matching
refspec (`:`, `+:`) deletes nothing. A UNC share's root (`-C //srv/share`)
resets the directory; POSIX's `//` is a root apart from `/`. The own lists
are indexed once per judgement and a `-C` is resolved on from the cwd's
components, walked once, so many deletes against long own lists or a long
cwd stay linear. A `git push` positional is the repository even beside
`--repo` (git reads it so). A `git branch` operand is a branch name as
spelled (`refs/heads/x` is not `x` there); push and update-ref read refs. A
value-taking `git branch` option takes the next word whatever it is
(`--sort -r` is no `--remotes`, `--sort -- -D x` deletes `x`, and in
`-D --sort refname x` only `x` is an operand). A `git` whose subcommand crew
cannot read, or the raw pass may have misread, is
could-not-tell with no operation (`git-sub-unseen`); a delete subcommand
running past `GIT_WINDOW` words with no hit is could-not-tell
(`git-window-exceeded`). Paths are compared lexically (`normpath`,
`normcase`), never on the filesystem. Later tickets add wrappers and gh
(R-34d, R-34e); the entry points and the result shape are already final.

REPORT-ONLY: nothing in the plugin imports this module, and a test fails if
anything does. It emits the operation name as a string and never imports the
policy table; the test binds the name to its one-way row there. A verdict
refuses nothing until a later ticket wires it.

Verdicts are `hit`, `clear` and `could-not-tell`; any `hit` wins, then any
`could-not-tell`, else `clear`: an unknown never collapses into the
safe-looking value. A finding names its rule, its operation and where it stood
(pass, command, word index) -- never a word of the command.

Reading a command:

1. plain: when `crew_gitallow.plain_commands` reads the text as simple
   commands with literal words, those words are judged and the answer is
   authoritative (`git commit -m "fix terraform state rm docs"` is clear);
2. raw: every chain, redirection and expansion. Quote-blind on purpose.
   Redirection operators are protected first (`2>&1`, `>&2`, `&>`, `&>>`,
   `>|`, `<<`, `<<-`, `<<<`, `>`, `>>`, `<`; for powershell also the
   all-streams `*>&1`, `*>`, `*>>`), then the text is cut at `&&`
   `||` `;` `|` `&` and newline, split on whitespace and stripped of quotes
   and brackets. Each redirection is lifted out of its segment before the head
   is read: an fd copy is dropped, any other operator takes the next word as
   its target. An fd copy ends where its word ends: in `>&2list` the shell's
   target is the file `2list`, so that is read as `>&` with the target
   `2list`, never as `>&2` and a word `list`. A quoted empty word is a
   target (`<<< ""`). A target is the one place quotes are followed: it
   runs to the token where every quote it opens is closed (`<<< "a b"`,
   `<<< a" b"`), an escaped quote closes nothing (`<<< "a\\" b"`; the
   escape is `\\` in bash and a backtick in powershell) and an escaped space
   joins the next token. An operator inside the quotes is put back as it
   stood (`>"a>b"` records `a>b`), and the whitespace between a target's
   tokens is kept as the command had it. The words stop at a comment, a `#`
   that starts an unquoted word: `terraform state rm x # -help` is a hit.
   Before any of this, while every character so far is on an allow-list
   (ASCII letters, digits, space, tab, newline, `-_./:=,;&|`), a `#` at the
   start or after a space, tab or newline comments out the rest of its line,
   so `echo ok # x; terraform state rm x` is clear (F2). Past the first other
   character a comment stops only its own segment, an over-report (a hit)
   such as `echo "$(date)" # x; terraform state rm x`. An operator
   with no target, or with a quoted one the segment never closes, makes the
   segment `could-not-tell` (`redirect-target-unseen`) unless its words are
   a hit, which wins: the shell writes somewhere the reader cannot see. A
   segment gives at most one finding. Leading digits are an fd number only at the
   start of a word (`list2>&1` keeps the word `list2`).

Each segment then has its leading `NAME=VALUE` words and `HEAD_PREFIXES`
stripped (with the `--` after `exec`, `command`, `env` or `sudo`), and its
head (basename, lower-cased, `.exe` dropped) is read. A
terraform head is judged by the terraform table; text after any other head
never matches it (head precedence), and is read only for state words.
Global options are skipped with `skip_options`, which also
returns every place an unknown option may have swallowed a table subcommand
or terragrunt's `exec`; every such reading is judged and the worst kept, the
earliest on a tie. terragrunt's `run`, `run-all` and `exec` are unwrapped; what
`exec` runs is judged as a new command. A command's words are read once, so
judging it takes time linear in its length; a git head reads only a window
of the words after it, grown while its global options fill it, and is read
once however many starts strip their prefixes down to it.

It is a tripwire, not a boundary (plan 4.0, layer 1). It does not see
terraform behind `bash -c`, `make`, a script, `xargs`, `sudo -u <user>` or a
substitution, terragrunt's `stack run` and `graph`, a state file written by
a script or a substitution or under an unexpanded name (`rm $F`), a copy into a directory
(`cp terraform.tfstate backup/`), or a state word only in git's globals.
Nor does it see a branch or worktree delete behind `xargs`, `sudo -u`,
`env -C`, an earlier `cd` or `export GIT_DIR=` (R-34d), `gh` (R-34e),
`git update-ref --stdin`, `rm -rf` of a worktree directory, an alias
defined in a config file (`git nuke x`), or a quoted separator in front of
a head that is not git's and no `git` word after it in the same segment.

Exit codes: 0 for every judgement (report-only) and for `shapes`, 2 for a
usage error.
"""
import argparse
import bisect
import collections
import json
import os
import re
import sys

import crew_gitallow
import crew_guards

REPORT_ONLY = True

HIT = "hit"
CLEAR = "clear"
COULD_NOT_TELL = "could-not-tell"
NOT_A_COMMAND = "not-a-command"

TF_STATE = "hand-edit-terraform-state"
BRANCH = "delete-others-branch"
WORKTREE = "delete-others-worktree"
OPERATIONS_EMITTED = (TF_STATE, BRANCH, WORKTREE)

# The operation each R-34c rule names (C2); every other rule names TF_STATE.
# A rule shared by both deletes is carried as a (rule, operation) pair.
RULE_OPERATION = {
    "branch-delete-other": BRANCH, "branch-own-outside": BRANCH,
    "branch-owner-unseen": BRANCH, "branch-target-unseen": BRANCH, "push-prune": BRANCH,
    "worktree-remove-other": WORKTREE, "worktree-owner-unseen": WORKTREE,
    "worktree-target-unseen": WORKTREE,
    "git-sub-unseen": None,
}

# --- the terraform table ---------------------------------------------------------------------

TF_HEADS = frozenset(("terraform", "tofu", "terragrunt"))
STATE_READ = frozenset(("list", "show", "pull", "identities"))
TABLE_HITS = {
    "import": "tf-import", "taint": "tf-taint",
    "untaint": "tf-untaint",
    "force-unlock": "tf-force-unlock",
    "refresh": "tf-refresh",
}
# The words whose loss to an unknown option's value changes the verdict.
TABLE_SUBS = frozenset(("state",)) | frozenset(TABLE_HITS)
UNWRAP_WORDS = frozenset(("run", "run-all", "exec"))
SWALLOWABLE_UNWRAPS = frozenset(("exec",))
AMBIGUOUS_SUBS = TABLE_SUBS | SWALLOWABLE_UNWRAPS
HELP_WORDS = frozenset(("-help", "--help", "-h"))
_UNSEEN = ("$", "`", "%")

# (shape, rule, verdict) of the terraform rows; `SHAPES` adds each row's operation.
_TF_SHAPES = (
    ("-help/--help/-h after the subcommand", "-", CLEAR),
    ("state <sub>, sub not in " + ", ".join(sorted(STATE_READ)), "tf-state-write", HIT),
    ("state with no sub, or a sub holding $ ` %", "tf-state-unseen", COULD_NOT_TELL),
) + tuple((sub, rule, HIT) for sub, rule in TABLE_HITS.items()) + (
    ("subcommand missing, or holding $ ` %", "tf-sub-unseen", COULD_NOT_TELL),
    ("terragrunt exec [opts] cmd with options and no --", "tg-exec-unseen", COULD_NOT_TELL),
    ("redirection operator with no target", "redirect-target-unseen", COULD_NOT_TELL),
    ("redirection (> >> >| &> *> ...) into a state word", "tfstate-redirect", HIT),
    ("redirection into $ ` % while the segment holds a state word", "tfstate-redirect-unseen",
     COULD_NOT_TELL),
    ("rm rmdir unlink shred truncate del erase remove-item ri, a state word", "tfstate-remove",
     HIT),
    ("mv move move-item ren, a state word", "tfstate-move", HIT),
    ("cp copy copy-item install rsync, a state word as the last positional",
     "tfstate-overwrite", HIT),
    ("sed or perl with -i (or a bundle holding i, --in-place), a state word",
     "tfstate-inplace", HIT),
    ("tee set-content add-content out-file sc, a state word", "tfstate-write", HIT),
    ("aws s3 rm|mv, aws s3 cp or gsutil cp into a state word, gsutil rm, "
     "az storage blob upload|delete", "tfstate-remote", HIT),
    ("a read head (cat jq ls ...) or git read, a state word only as an option value",
     "tfstate-option-value", COULD_NOT_TELL),
    ("any other head, a state word after it", "tfstate-head-unseen", COULD_NOT_TELL),
    ("git rm, a state word after the subcommand", "tfstate-git-remove", HIT),
    ("git mv, a state word after the subcommand", "tfstate-git-move", HIT),
    ("git checkout|restore, a state word after the subcommand", "tfstate-git-overwrite", HIT),
    ("git, another subcommand or none, a state word after it", "tfstate-git-unseen",
     COULD_NOT_TELL),
    ("Write Edit MultiEdit NotebookEdit naming a state file", "tfstate-file-tool", HIT),
    ("Write Edit MultiEdit NotebookEdit with no readable path", "file-tool-path-unseen",
     COULD_NOT_TELL),
)

# (shape, rule, verdict, operation) for `shapes`.
SHAPES = tuple(row + (TF_STATE,) for row in _TF_SHAPES) + (
    ("git branch -d/-D/--delete, push --delete/-d or :ref, update-ref -d refs/heads/x: "
     "a target not in own_branches", "branch-delete-other", HIT, BRANCH),
    ("the same, an own branch outside every own worktree", "branch-own-outside",
     COULD_NOT_TELL, BRANCH),
    ("the same, no own_branches in the context", "branch-owner-unseen", COULD_NOT_TELL, BRANCH),
    ("the same, a target holding $ ` % * ? [ or none, an option left holding a quote, or a "
     "word the raw pass may have misread; or no delete read beside a raw word holding $ ` %",
     "branch-target-unseen", COULD_NOT_TELL, BRANCH),
    ("git push --prune or --mirror", "push-prune", COULD_NOT_TELL, BRANCH),
    ("git worktree remove, a path that is not an own worktree", "worktree-remove-other", HIT,
     WORKTREE),
    ("the same, no cwd or no own_worktrees in the context", "worktree-owner-unseen",
     COULD_NOT_TELL, WORKTREE),
    ("the same, a path holding $ ` % * ? [, a leading ~, or none, a subcommand holding "
     "$ ` % * ? [, a subcommand or option left holding a quote, or a word the raw pass may "
     "have misread", "worktree-target-unseen",
     COULD_NOT_TELL, WORKTREE),
    ("a branch delete in a repository crew cannot see", "git-repo-unseen", COULD_NOT_TELL,
     BRANCH),
    ("a worktree remove in a repository crew cannot see", "git-repo-unseen", COULD_NOT_TELL,
     WORKTREE),
    ("git branch|push|update-ref past the word window, no hit", "git-window-exceeded",
     COULD_NOT_TELL, BRANCH),
    ("git worktree past the word window, no hit", "git-window-exceeded", COULD_NOT_TELL,
     WORKTREE),
    ("git with a subcommand crew cannot read", "git-sub-unseen", COULD_NOT_TELL, None),
)

# --- the head --------------------------------------------------------------------------------

# A superset of the R-33 tripwire's list (pinned by the test), plus the
# compound-command words a raw segment can start with, and the shell builtin
# `exec`, which runs the command after it in place of the shell (R-34c).
HEAD_PREFIXES = frozenset(("env", "sudo", "command", "time", "then", "do", "else", "!",
                           "if", "elif", "while", "until", "exec"))
# The prefixes whose own options a `--` ends; that `--` is stripped too.
_DASHDASH_PREFIXES = frozenset(("exec", "command", "env", "sudo"))
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=", re.S)

# --- state-file writes (R-34b) ---------------------------------------------------------------

_STATE_RE = re.compile(r"\.tfstate(?:\..*)?$", re.I | re.S)
REMOVE_HEADS = frozenset(("rm", "rmdir", "unlink", "shred", "truncate", "del", "erase",
                          "remove-item", "ri"))
MOVE_HEADS = frozenset(("mv", "move", "move-item", "ren"))
COPY_HEADS = frozenset(("cp", "copy", "copy-item", "install", "rsync"))
INPLACE_HEADS = frozenset(("sed", "perl"))
WRITE_HEADS = frozenset(("tee", "set-content", "add-content", "out-file", "sc"))
READ_HEADS = frozenset(("cat", "type", "less", "more", "head", "tail", "jq", "grep", "rg",
                        "get-content", "gc", "ls", "dir", "stat", "file", "wc", "sha256sum",
                        "echo", "printf", "write-output", "write-host"))
GIT_READ_SUBS = frozenset(("status", "log", "diff", "show", "ls-files", "add", "blame"))
GIT_WRITE_SUBS = {"rm": "tfstate-git-remove", "mv": "tfstate-git-move",
                  "checkout": "tfstate-git-overwrite", "restore": "tfstate-git-overwrite"}
_INPLACE_RE = re.compile(r"^(?:-[A-Za-z]*i.*|--in-place(?:=.*)?)$", re.S)
FILE_TOOLS = frozenset(("Write", "Edit", "MultiEdit", "NotebookEdit"))

# --- the raw reader --------------------------------------------------------------------------

# Longest first: fd copies, &> and &>>, >|, here-documents and here-strings,
# > and >>, <. Leading digits are an fd number only at the start of a word:
# in `list2>&1` the shell's word is `list2` and the operator is `>&1`.
# PowerShell also names every stream `*` (`*>&1`, `*>`, `*>>`); in bash a
# `*` there is a glob word, so only the powershell reader takes it.
# An fd copy's operand is a whole word: `>&2list` writes the file `2list`, so
# `>&2` matches only where the word ends (closing quotes may stand between).
# Anywhere else a `>&` glued to its word takes that word as its target.
_FD = r"(?:(?<![^\s;&|(){}])[0-9]+)?"
_GLUED = r"[<>]&(?=[^\s;&|()<>])"
_WORD_END = r"(?=[\"']*(?:$|[\s;&|()<>`]))"
_PS_FD = r"(?:(?<![^\s;&|(){}])(?:[0-9]+|\*))?"


def _redirect_re(fd):
    return re.compile(fd + r"[<>]&(?:[0-9]+|-)" + _WORD_END + "|" + fd + _GLUED + r"|&>>?|" + fd + r">\||" + fd
                      + r"<<[<-]?|" + fd + r">>?|" + fd + r"<")


_REDIRECT_RE = {"bash": _redirect_re(_FD), "powershell": _redirect_re(_PS_FD)}
_FD_COPY_RE = re.compile(r"(?:[0-9]*|\*)[<>]&(?:[0-9]+|-)")
_SEPARATORS_RE = re.compile(r"(&&|\|\||[;|&\n\r])")
_STRIP = "\"'(){}"
_QUOTES = "\"'"
_MARK = "\x01"
_ESCAPE = {"bash": "\\", "powershell": "`"}
_HIDE = str.maketrans({"&": "\x02", "|": "\x03"})
_SHOW = str.maketrans({"\x02": "&", "\x03": "|"})
# The marker characters in the command itself are replaced first, so no word
# of the command can pass for a lifted operator.
_UNMARK = str.maketrans({_MARK: "�", "\x02": "�", "\x03": "�"})


def _protect(text, shell="bash"):
    """`text` with each redirection operator turned into a word of its own
    that no separator cuts: the marker, a digit, the operator. The digit
    says where the operator was glued to its neighbour (1 left, 2 right, 3
    both), so a quoted target can put it back as it stood."""
    text = text.translate(_UNMARK)

    def mark(match):
        glue = (match.start() > 0 and not text[match.start() - 1].isspace()) + 2 * (
            match.end() < len(text) and not text[match.end()].isspace())
        return f" {_MARK}{glue}{match.group(0).translate(_HIDE)} "
    return _REDIRECT_RE[shell].sub(mark, text)


def _comment(token):
    """Whether the unquoted `token` starts a comment: a `#` that starts a
    word, in bash and in PowerShell."""
    return token.lstrip("()").startswith("#")


def _quotes(text, quote, skip, escape):
    """(quote, skip) after `text`: the quote left open (or None) and
    whether the last character escapes the next one. Nothing is escaped
    inside single quotes."""
    for char in text:
        if skip:
            skip = False
        elif quote == "'":
            quote = None if char == "'" else quote
        elif char == escape:
            skip = True
        elif quote:
            quote = None if char == quote else quote
        elif char in _QUOTES:
            quote = char
    return quote, skip


def _tokens(piece):
    """(tokens, gaps) of one raw segment: `gaps[i]` is the whitespace the
    command had before `tokens[i]`, the one space `_protect` pads a lifted
    operator with on each side taken off (F1). Every token is kept, one that
    is only brackets too, so a quoted target keeps a literal `(`; `_lift`
    drops such a token as a word and `_target` skips it before a target."""
    tokens, gaps, after_mark = [], [], False
    for match in re.finditer(r"(\s*)(\S+)", piece):
        gap, token = match.groups()
        mark = token.startswith(_MARK)
        gaps.append(gap[after_mark:len(gap) - mark])
        tokens.append(token)
        after_mark = mark
    return tokens, gaps


def _bare(token):
    """Whether `token` is only brackets (no quote): not a word."""
    return not token.strip(_STRIP) and not any(quote in token for quote in _QUOTES)


def _target(tokens, gaps, index, escape="\\"):
    """(target, next index) of the operator that stands before `index`;
    the target is None when the reader cannot see one.

    A quoted empty word is a target (`<<< ""`), so the word after it is not.
    The target runs to the token where every quote it opens is closed
    (`<<< "a b"`, `<<< a" b"`); an escaped quote closes nothing and an
    escaped space joins the next token. An operator lifted from inside the
    quotes is put back as it stood, and the whitespace between the target's
    tokens is the command's own (`gaps`). When nothing in the segment closes
    the quote, the rest of the segment is the unseen target. Tokens that
    are only brackets before the target are not it."""
    while index < len(tokens) and _bare(tokens[index]):
        index += 1
    if index >= len(tokens) or tokens[index].startswith(_MARK) or _comment(tokens[index]):
        return None, index
    parts, quote, skip = [], None, False
    while True:
        text, right = tokens[index], False
        if text.startswith(_MARK):
            text, right = text[2:].translate(_SHOW), text[1] in "23"
        piece = text if not parts else gaps[index] + text
        parts.append(piece)
        quote, skip = _quotes(piece, quote, skip, escape)
        glued = right
        index += 1
        if quote is None and not skip and not glued:
            break
        if index == len(tokens):
            if quote:
                return None, index
            break
        if quote is None and tokens[index].startswith(_MARK) and tokens[index][1] in "02":
            break  # the escaped space ends the word; the operator stands alone
    return "".join(parts).strip(_STRIP), index


def _faithful(token, escape):
    """Whether the raw pass reads the word `token` as the shell does: no
    escape, and no quote or one pair of the same quote around a body that
    holds none. `""` (an empty word, dropped), `/w/r34"` (half of a quoted
    space) and `--git-"dir"=x` are not. Only a bracket outside the quotes
    is syntax: `'(own)'` and `'C:/w/r34)'` keep theirs, so the raw pass,
    which strips them, misreads such a word (fix round 3), and a brace the
    shell keeps (`own}`) too."""
    body = token.strip("()")
    if escape in body:
        return False
    if not any(quote in body for quote in _QUOTES):
        return body == token.strip(_STRIP)
    return (len(body) > 2 and body[0] == body[-1] and body[0] in _QUOTES
            and not any(quote in body[1:-1] for quote in _QUOTES)
            and token.strip(_STRIP) == body[1:-1])


def _quote_span(token, span):
    """The quote left open after `token`, given the one open before it
    (`span`, None for none): a quote opens a span its own kind closes.
    Escapes are not read here, so this reading closes a span at an escaped
    quote (`"a \\" -r b"`) and opens one at an escaped quote outside any.
    `_spans` keeps it beside the reading that follows escapes (`_quotes`),
    and a word is trusted only when neither has a span open."""
    for char in token:
        if span is None and char in _QUOTES:
            span = char
        elif char == span:
            span = None
    return span


def _spans(token, spans, escape):
    """Both quote readings after `token`: (`_quote_span`, `_quotes`). An
    escape at the end of a token escapes the whitespace, not the next
    token's first character."""
    return _quote_span(token, spans[0]), _quotes(token, spans[1], False, escape)[0]


def _lift(piece, escape="\\", carried=(None, None)):
    """One raw segment: ({words, targets, dangling, quoted, solid, opened,
    cut} or None when empty, the quote readings left open, whether a
    comment ended it).

    `carried` is the quote readings (`_spans`) open where the piece starts:
    the raw pass cuts at a separator whether or not it is quoted, so a
    quote can be open across the cut. `opened` is whether the piece starts
    inside a quote it then closes (the words after the close belong to the
    command before the cut); `cut` whether it ends, or reaches a `#`, with
    a quote open that it opened or re-opened itself (the words after the
    cut belong to this command). A piece with no quote character at all
    lies wholly inside or outside the quotes and sets neither. `solid`
    holds the index of each word that is one whole quoted token: whatever
    it holds, it is one word to the shell.

    A token that is only brackets is dropped. A token that is only quotes is
    an empty word: dropped as a word, kept as an operator's target. The
    words stop at a comment (`# -help` is not an argument). `quoted` holds
    the index of each word the raw pass may have misread (`_faithful`); a
    dropped empty word is recorded at the index of the word after it."""
    tokens, gaps = _tokens(piece)
    out, targets, dangling, quoted, solid = [], [], [], [], []
    index, spans = 0, carried
    # `fresh`: no carried quote is still open, so an open span is this piece's own.
    fresh, holds_quote, hashed, comment = not any(carried), False, False, False
    while index < len(tokens):
        token = tokens[index]
        if not token.startswith(_MARK):
            if _comment(token):
                # Inside a quote a `#` is no comment: the words stop here as
                # before, and the segment is marked cut (independent review).
                hashed = any(spans)
                comment = not hashed
                break
            holds_quote = holds_quote or any(quote in token for quote in _QUOTES)
            if token.strip(_STRIP):
                out.append(token.strip(_STRIP))
                # A word between the halves of a quoted space (`-r` in
                # `--format "a -r b"`) is a misread word too (review 4).
                if (fresh and any(spans)) or not _faithful(token, escape):
                    quoted.append(len(out) - 1)
                elif token.strip("()")[:1] in _QUOTES:
                    solid.append(len(out) - 1)
            elif not _bare(token):
                quoted.append(len(out))
            spans = _spans(token, spans, escape)
            fresh = fresh or not any(spans)
            index += 1
            continue
        operator = token[2:].translate(_SHOW)
        index += 1
        if _FD_COPY_RE.fullmatch(operator):
            continue
        target, index = _target(tokens, gaps, index, escape)
        if target is None:
            dangling.append(operator)
        else:
            targets.append((operator, target))
    if hashed:  # the text after a quoted `#` still opens and closes quotes
        for token in tokens[index + 1:]:
            if not token.startswith(_MARK):
                holds_quote = holds_quote or any(quote in token for quote in _QUOTES)
                spans = _spans(token, spans, escape)
    if comment:
        spans = (None, None)
    if not (out or targets or dangling):
        return None, spans, comment
    return {"words": out, "targets": targets, "dangling": dangling, "quoted": quoted,
            "solid": solid, "opened": holds_quote and any(carried),
            "cut": holds_quote and (hashed or any(spans))}, spans, comment


# F2: the characters a command may hold before a `#` for that `#` to end its
# line. An allow-list, not a deny-list: no quote, escape, `$`, bracket,
# operator character or unusual whitespace, so the reader and either shell
# cannot disagree about whether the `#` is quoted or starts a word.
_COMMENT_SAFE = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                          " \t\n-_./:=,;&|")
_COMMENT_START = " \t\n"
_LINE_END_RE = re.compile(r"[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def _drop_comments(text):
    """`text` with each line comment taken out while every character before
    it is in `_COMMENT_SAFE` (F2): a `#` at the start of the text or after a
    space, tab or newline runs to the line's end, so in `echo ok # x; T` the
    `T` is comment too. The first character outside the set stops this, and
    the rest is read as before (a comment stops only its own segment). A
    comment ends at the first character any reader may take as a line end,
    so less is dropped, never more."""
    out, start, index = [], 0, 0
    while index < len(text):
        char = text[index]
        if char == "#" and (index == 0 or text[index - 1] in _COMMENT_START):
            end = _LINE_END_RE.search(text, index)
            end = end.start() if end else len(text)
            out.append(text[start:index])
            start = index = end
            continue
        if char not in _COMMENT_SAFE:
            break
        index += 1
    out.append(text[start:])
    return "".join(out)


def raw_segments(text, shell="bash"):
    """The raw pass's segments of `text`, redirections lifted: a list of
    {words, targets: [(operator, target)], dangling: [operator]}."""
    return [{key: segment[key] for key in ("words", "targets", "dangling")}
            for segment in _raw_segments(text, shell)]


def _raw_segments(text, shell):
    """`raw_segments`, each segment also holding `quoted`, `solid`,
    `opened` and `cut` (`_lift`). The quote readings are carried from one
    piece to the next, so a cut inside quotes is seen. After a comment the
    pieces up to the next newline are comment text: they are still read as
    commands (an over-report, as before), their quotes carried nowhere."""
    segments = []
    text = _drop_comments(text)
    parts = _SEPARATORS_RE.split(_protect(text, shell))
    carried, commented = (None, None), False
    for at in range(0, len(parts), 2):
        if at and parts[at - 1] in ("\n", "\r"):
            commented = False
        segment, spans, comment = _lift(parts[at], _ESCAPE[shell],
                                        (None, None) if commented else carried)
        if commented and segment is not None:
            segment["opened"] = segment["cut"] = False
        elif not commented:
            carried = spans
        commented = commented or comment
        if segment is not None:
            segments.append(segment)
    return segments


# --- judging one command ---------------------------------------------------------------------

_RANK = {CLEAR: 0, COULD_NOT_TELL: 1, HIT: 2}
_CLEAR = (CLEAR, None, None)


def _first_worst(readings):
    """The first reading with the worst verdict (A14)."""
    kept = readings[0]
    for reading in readings[1:]:
        if _RANK[reading[0]] > _RANK[kept[0]]:
            kept = reading
    return kept


def _head_name(word):
    head = re.split(r"[\\/]", word)[-1].lower()
    return head[:-4] if head.endswith(".exe") else head


def _unseen(word):
    return any(mark in word for mark in _UNSEEN)


def _takes_value(args, index):
    """Whether the option at `index` takes the next word as its value, read
    exactly as `crew_guards.tf_skip_options` reads one step (pinned by the
    test on every index of every row it holds)."""
    # pylint: disable=protected-access
    name, sep, _value = args[index].lstrip("-").partition("=")
    nxt = args[index + 1] if index + 1 < len(args) else None
    return not sep and nxt is not None and name not in crew_guards._TF_GLOBAL_FLAG_OPTS and (
        name in crew_guards._TF_GLOBAL_VALUE_OPTS or nxt not in crew_guards._TF_OPS
        and not nxt.startswith("-") and crew_guards._HOLE not in nxt)


def _may_swallow(args, j):
    """Whether the word at `j` is an unknown option whose next word would
    change the verdict (`AMBIGUOUS_SUBS`, or a word crew cannot read)."""
    # pylint: disable=protected-access
    word = args[j]
    if not word.startswith("-") or word == "--" or "=" in word:
        return False
    name = word.lstrip("-")
    if name in crew_guards._TF_GLOBAL_VALUE_OPTS or name in crew_guards._TF_GLOBAL_FLAG_OPTS:
        return False
    return args[j + 1] in AMBIGUOUS_SUBS or _unseen(args[j + 1])


class _Scan:  # pylint: disable=too-few-public-methods
    """One command's words, read once so judging it is linear in its length.

    `end[i]` is where the global options from `i` stop (`tf_skip_options`);
    `swallowed` is every index an unknown option may have taken as its value
    (sorted); `help_from[i]` and `dashdash[i]` say whether a help word, and
    how many `--`, stand at `i` or later. `memo` holds each start judged;
    `ctx` is the caller's context (`_Context`)."""

    def __init__(self, words, ctx=None):
        count = len(words)
        self.words = words
        self.ctx = ctx if ctx is not None else NO_CONTEXT
        self.end = list(range(count + 1))
        self.help_from = [False] * (count + 1)
        self.dashdash = [0] * (count + 1)
        for i in range(count - 1, -1, -1):
            word = words[i]
            self.help_from[i] = self.help_from[i + 1] or word in HELP_WORDS
            self.dashdash[i] = self.dashdash[i + 1] + (word == "--")
            if word == "--":
                self.end[i] = i + 1
            elif word.startswith("-"):
                self.end[i] = self.end[i + (2 if _takes_value(words, i) else 1)]
        self.swallowed = [j + 1 for j in range(count - 1) if _may_swallow(words, j)]
        self.memo = {}
        self._state = None

    def state_words(self):
        """The same words read for state words (`_StateWords`), once."""
        if self._state is None:
            self._state = _StateWords(self.words, self.ctx)
        return self._state


def skip_options(args, index, scan=None):
    """(end, alternates): `end` is the first word from `index` that is not a
    global option or its value, as crew_guards reads it; `alternates` is each
    index an unknown option took as its value although it is a word that would
    change the verdict (`AMBIGUOUS_SUBS`, or one holding `$`, a backtick or
    `%`). Crew cannot know whether that option
    takes a value, so both readings are judged. `scan` is `args` already read
    (`_Scan`), so a long command costs one read, not one per call."""
    scan = scan if scan is not None else _Scan(args)
    end = scan.end[index]
    alternates = scan.swallowed[bisect.bisect_left(scan.swallowed, index + 1):
                                bisect.bisect_left(scan.swallowed, end)]
    return end, alternates


def _table(scan, at):
    """(verdict, rule, word index) of the subcommand at `at`."""
    words = scan.words
    if at >= len(words):
        return (COULD_NOT_TELL, "tf-sub-unseen", None)
    if scan.help_from[at + 1]:
        return _CLEAR
    sub = words[at]
    if _unseen(sub):
        return (COULD_NOT_TELL, "tf-sub-unseen", at)
    if sub == "state":
        if at + 1 >= len(words) or _unseen(words[at + 1]):
            return (COULD_NOT_TELL, "tf-state-unseen", at)
        if words[at + 1] in STATE_READ:
            return _CLEAR
        return (HIT, "tf-state-write", at + 1)
    if sub in TABLE_HITS:
        return (HIT, TABLE_HITS[sub], at)
    return _CLEAR


def _unwrap(scan, at):
    """terragrunt's `exec`, `run` or `run-all` at `at`."""
    if scan.words[at] == "exec":
        end = scan.end[at + 1]
        readings = []
        if end > at + 1 and scan.dashdash[at + 1] == scan.dashdash[end]:
            readings.append((COULD_NOT_TELL, "tg-exec-unseen", at))
        readings.append(_judge_from(scan, end))
        return _first_worst(readings)
    end, alternates = skip_options(scan.words, at + 1, scan)
    return _first_worst([_table(scan, start) for start in sorted([end] + alternates)])


def _reading(scan, head, at):
    if head == "terragrunt" and at < len(scan.words) and scan.words[at] in UNWRAP_WORDS:
        return _unwrap(scan, at)
    return _table(scan, at)


def _judge_tf(scan, head, index):
    end, alternates = skip_options(scan.words, index, scan)
    readings = {end: _reading(scan, head, end)}
    for at in alternates:
        readings[at] = _reading(scan, head, at)
    return _first_worst([readings[at] for at in sorted(readings)])


def _judge_words(words, start=0, ctx=None):
    """(verdict, rule, word index) of the command that starts at `start`,
    `ctx` the caller's context (`_Context`, R-34c).

    Head precedence first: a command whose head is not terraform's is clear
    before anything after it is read. An `exec` unwrap judges the command
    after it from a later index, so each such index is judged first, latest
    first, and remembered: a chain of any length (`terragrunt exec -- `
    repeated) then needs no deep recursion. The words are read once
    (`_Scan`), so a long command costs time linear in its length."""
    if _tf_head(words, start) is None:
        return _state_head(_StateWords(words, ctx), start)
    scan = _Scan(words, ctx)
    starts = {scan.end[at + 1] for at in range(start, len(words)) if words[at] == "exec"}
    for later in sorted(starts, reverse=True):
        if later > start:
            scan.memo[later] = _judge_from(scan, later)
    return _judge_from(scan, start)


def _prefix_word(words, i):
    """Whether `words[i]` is stripped before the head: a head prefix, a
    `NAME=VALUE` word, or the `--` that ends the options of `exec`,
    `command`, `env` or `sudo` (`exec -- git ...`, fix round 3)."""
    word = words[i]
    return (word in HEAD_PREFIXES or _ASSIGN_RE.match(word) is not None
            or word == "--" and i > 0 and words[i - 1] in _DASHDASH_PREFIXES)


def _prefix_ends(words):
    """`ends[i]`: the first index at or after `i` that is not a head prefix
    or a `NAME=VALUE` word, so every start strips its prefixes in constant
    time (`exec exec ... git`, an `exec` start at each word, stays linear)."""
    ends = list(range(len(words) + 1))
    for i in range(len(words) - 1, -1, -1):
        if _prefix_word(words, i):
            ends[i] = ends[i + 1]
    return ends


def _head(words, start, ends=None):
    """(index, head) of the command at `start`, prefixes stripped, or None.
    `ends` is `_prefix_ends(words)` when the caller holds it."""
    index = start if ends is None else ends[start]
    while index < len(words) and _prefix_word(words, index):
        index += 1
    if index >= len(words):
        return None
    return index, _head_name(words[index])


def _tf_head(words, start, ends=None):
    """(index, head) of the terraform head of the command at `start`, or None."""
    found = _head(words, start, ends)
    return found if found is not None and found[1] in TF_HEADS else None


def _judge_from(scan, start):
    if start not in scan.memo:
        found = _tf_head(scan.words, start, scan.state_words().prefix_end)
        scan.memo[start] = (_state_head(scan.state_words(), start) if found is None
                            else _judge_tf(scan, found[1], found[0] + 1))
    return scan.memo[start]


# --- state-file writes under any other head (R-34b) ------------------------------------------

def _readings(text):
    """`text` as written, with its quote characters taken out (the shell
    joins `terra"form.tf"state`), and with that and each escape (`\\` or a
    backtick) taken out too (bash writes `terraform.tfstat\\e` as
    `terraform.tfstate`). Any reading that names a state file counts: the
    shell is not known here, so the reader errs toward the state file."""
    joined = text.replace('"', "").replace("'", "")
    return (text, joined, re.sub(r"[\\`](.)", r"\1", joined, flags=re.S))


def _state_base(text):
    base = text.strip(_STRIP).rstrip("/\\")
    return bool(_STATE_RE.search(re.split(r"[\\/]", base)[-1]))


def _state_path(text):
    """Whether `text` names a terraform state file: in any of its
    `_readings`, its basename, quotes, brackets and trailing slashes
    stripped, ends in `.tfstate` or `.tfstate.<anything>` (the backup, the
    workspace directory), any case."""
    return any(_state_base(reading) for reading in _readings(text))


def _state_kind(word):
    """"word" when `word` is a state word, "option" when it is one only as
    an option (`-x=<state>`, or a word that starts with `-`), else None.
    After the command's first `--` the whole word is read instead
    (`_StateWords.whole`)."""
    if word.startswith("-") and "=" in word:
        return "option" if _state_path(word.partition("=")[2]) else None
    if not _state_path(word):
        return None
    return "option" if word.startswith("-") else "word"


def _head_reading(word):
    """`word`, which the raw pass may have misread (`_faithful`), as the
    head is looked for: its first reading (`_readings`: as written, quotes
    joined, escapes taken out) that is a head prefix, a `NAME=VALUE` word or
    git, else as written. bash hands `env` the word `GIT_"DIR"=/o/.git` as
    `GIT_DIR=/o/.git` and runs `su"do"` as `sudo`, so read as written the
    git command behind it would never be judged (fix round 4)."""
    for reading in _readings(word):
        if (reading in HEAD_PREFIXES or _ASSIGN_RE.match(reading) is not None
                or _head_name(reading) == "git"):
            return reading
    return word


class _StateWords:  # pylint: disable=too-few-public-methods
    """One command's words read once for state words, so every start judged
    in it costs constant time past the head (`_Scan`'s linear rule).

    `kind[i]` is `_state_kind`; `whole[i]` whether the whole word, read as
    a positional, names a state file; `next_state[i]` / `next_word[i]` /
    `next_whole[i]` are the first index at or after `i` holding a state
    word of any kind / a positional one / a whole-word one (`len(words)`
    when none); `next_plain[i]` the first word there not starting with
    `-`; `next_dashdash[i]` the first `--`; `next_inplace[i]` the first
    in-place option; `last_plain` the last word not starting with `-` (-1
    when none).

    These read each word alone. Every word after the command's first `--`
    is a positional (B5), whatever it starts with, so it is read whole:
    `-name.tfstate.bak=notes.txt` there is a state word, not an option
    value. That `--` depends on where the command starts, so the methods
    below take the head."""

    def __init__(self, words, ctx=None):
        count = len(words)
        self.words = words
        self.ctx = ctx if ctx is not None else NO_CONTEXT
        # `heads` is `words` as the head is found in them: a word the raw
        # pass may have misread is read with its quotes joined where that
        # makes it a prefix, an assignment or git (`_head_reading`).
        heads = words
        if self.ctx.quoted:
            heads = list(words)
            for i in self.ctx.quoted:
                if i < count:
                    heads[i] = _head_reading(words[i])
        self.heads = heads
        self.prefix_end = _prefix_ends(heads)
        self.git_memo = {}  # (git head, assigned) -> reading (`_git`)
        self._doubt = None  # (`doubted_git`)
        # the first index at or after `i` assigning one of `_REPO_VARS`
        # (C5), so a start reads its assignments at once.
        self.repo_assign = [count] * (count + 1)
        for i in range(count - 1, -1, -1):
            sets_repo = (_ASSIGN_RE.match(heads[i]) is not None
                         and heads[i].split("=", 1)[0] in _REPO_VARS)
            self.repo_assign[i] = i if sets_repo else self.repo_assign[i + 1]
        self.kind =[_state_kind(word) for word in words]
        self.whole = [_state_path(word) for word in words]
        self.next_state = [count] * (count + 1)
        self.next_whole = [count] * (count + 1)
        self.next_word = [count] * (count + 1)
        self.next_plain = [count] * (count + 1)
        self.next_dashdash = [count] * (count + 1)
        self.next_inplace = [count] * (count + 1)
        self.last_plain = -1
        for i in range(count - 1, -1, -1):
            word, kind = words[i], self.kind[i]
            plain = not word.startswith("-")
            self.next_state[i] = i if kind else self.next_state[i + 1]
            self.next_whole[i] = i if self.whole[i] else self.next_whole[i + 1]
            self.next_word[i] = i if kind == "word" else self.next_word[i + 1]
            self.next_plain[i] = i if plain else self.next_plain[i + 1]
            self.next_dashdash[i] = i if word == "--" else self.next_dashdash[i + 1]
            self.next_inplace[i] = i if _INPLACE_RE.match(word) else self.next_inplace[i + 1]
            if plain and self.last_plain < 0:
                self.last_plain = i

    def doubted_git(self, after):
        """The worst delete reading (the earliest on a tie) of the words at
        `after` or later that may be git's head, in any of their
        `_readings`, each judged as a git command in a repository crew
        cannot see: the words before it were not read as the shell reads
        them, so they may set `GIT_DIR` or hold a `-C`. Read once."""
        if self._doubt is None:
            heads = [i for i, word in enumerate(self.words)
                     if any(_head_name(reading) == "git" for reading in _readings(word))]
            worst, kept = _CLEAR, []
            for i in reversed(heads):
                reading = _git_delete(self, i, i, True)
                if _RANK[reading[0]] >= _RANK[worst[0]]:
                    worst = reading
                kept.append(worst)
            self._doubt = (heads, kept[::-1])
        heads, kept = self._doubt
        at = bisect.bisect_left(heads, after)
        return kept[at] if at < len(heads) else _CLEAR

    def positional_state(self, after):
        """Whether a state word stands at `after` or later as a positional:
        a word not starting with `-`, or any state word after the first
        `--` at or after `after` (B5)."""
        return (self.next_word[after] < len(self.words)
                or self.first_after_dashdash(after) < len(self.words))

    def first_after_dashdash(self, after):
        """The first whole-word state word after the first `--` at or after
        `after` (`len(words)` when none)."""
        count = len(self.words)
        return self.next_whole[min(self.next_dashdash[after] + 1, count)]

    def first_state(self, after):
        """The first state word at or after `after`, read as an option
        before the first `--` and whole after it (`len(words)` when none)."""
        return min(self.next_state[after], self.first_after_dashdash(after))

    def inplace(self, after):
        """Whether an in-place option stands at `after` or later, before
        the first `--` (after it, `-i` is an operand)."""
        return self.next_inplace[after] < self.next_dashdash[after]

    def plain(self, index, dashdash):
        """The first positional at `index` or later, `dashdash` being the
        command's first `--` (`len(words)` when none)."""
        if index > dashdash:
            return index
        return min(self.next_plain[index], dashdash + 1, len(self.words))


def _last_positional(info, head):
    """The index of the last positional word after `head`, or None: the last
    word when a `--` stands before it, else the last word not starting with
    `-`."""
    count = len(info.words)
    if info.next_dashdash[head + 1] < count - 1:
        return count - 1
    return info.last_plain if info.last_plain > head else None


def _destination(info, head, rule):
    """A copy writes its last positional: a hit when that is a state word."""
    last = _last_positional(info, head)
    if last is not None and (info.kind[last] or (
            info.whole[last] and info.next_dashdash[head + 1] < last)):
        return (HIT, rule, last)
    return _CLEAR


def _positional(info, index, nth):
    """The `nth` word not starting with `-` from `index` (0 is the first),
    or None."""
    count = len(info.words)
    dashdash = info.next_dashdash[min(index, count)]
    index = info.plain(min(index, count), dashdash)
    for _ in range(nth):
        if index >= count:
            return None
        index = info.plain(index + 1, dashdash)
    return info.words[index] if index < count else None


def _remote(info, head, name):
    """aws, gsutil and az: (verdict, rule, index), or None for any other
    subcommand (could-not-tell, as for any other head)."""
    first = _positional(info, head + 1, 0)
    if name == "aws" and first == "s3":
        sub = _positional(info, head + 1, 1)
        if sub in ("rm", "mv"):
            return (HIT, "tfstate-remote", info.first_state(head + 1))
        if sub == "cp":
            return _destination(info, head, "tfstate-remote")
    if name == "gsutil" and first == "rm":
        return (HIT, "tfstate-remote", info.first_state(head + 1))
    if name == "gsutil" and first == "cp":
        return _destination(info, head, "tfstate-remote")
    if name == "az" and first == "storage" and _positional(info, head + 1, 1) == "blob" and (
            _positional(info, head + 1, 2) in ("upload", "delete")):
        return (HIT, "tfstate-remote", info.first_state(head + 1))
    return None


def _git_args(info, head):
    """(args, index of the subcommand) of the git command whose head is at
    `head`. git's globals are a prefix, so a window of the words after the
    head is read, grown only while the globals fill it: each start costs
    the length of its globals, not of the rest of the command."""
    # pylint: disable=protected-access
    size = 8
    while True:
        args = info.words[head + 1:head + 1 + size]
        split = crew_gitallow._global_split(args)[1]
        if split < len(args) or head + 1 + size >= len(info.words):
            return args, split
        size *= 4


def _git_state(info, head):
    """git: only state words after the subcommand are read (git's globals
    are not, B6)."""
    args, split = _git_args(info, head)
    sub = crew_gitallow.subcommand(args)
    after = min(head + 1 + split + 1, len(info.words))
    git_first = info.first_state(after)
    if git_first >= len(info.words):
        return _CLEAR
    if sub in GIT_READ_SUBS:
        if info.positional_state(after):
            return _CLEAR
        return (COULD_NOT_TELL, "tfstate-option-value", git_first)
    if sub == "commit":
        return _CLEAR
    if sub in GIT_WRITE_SUBS:
        return (HIT, GIT_WRITE_SUBS[sub], git_first)
    return (COULD_NOT_TELL, "tfstate-git-unseen", git_first)


# --- branch and worktree deletes (R-34c) -----------------------------------------------------

# C1: the caller's context, read once in `judge`. None is "not given" (an
# unknown), never "empty"; an empty own list is a known empty list. `quoted`
# is not the caller's: the raw pass sets it per segment to the sorted
# indexes of the words it may have misread (`_lift`), and `raw` to True:
# only there can a word hold an expansion (the plain pass's are literals).
# `opened`, `cut` and `solid` are the raw segment's too (`_lift`); `splat` is
# whether the shell is PowerShell, where `@name` expands to any words.
_Context = collections.namedtuple(
    "_Context", ("cwd", "own_branches", "own_worktrees", "quoted", "owned", "raw", "opened",
                 "cut", "solid", "splat"), defaults=((), None, False, False, False, (), False))
NO_CONTEXT = _Context(None, None, None)
# C6: every path function is called through this one attribute, so the test
# can run each path row under `ntpath` and under `posixpath`.
_PATH = os.path

GIT_WINDOW = 256
DELETE_SUBS = {"branch": BRANCH, "push": BRANCH, "update-ref": BRANCH, "worktree": WORKTREE}
# GIT_COMMON_DIR names the ref store a linked worktree shares (fix round 6).
_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE", "GIT_COMMON_DIR"))
_GLOB = ("*", "?", "[")
_TARGET_UNSEEN = _UNSEEN + _GLOB
# C10: push options that take the next word when written without `=`. git
# also takes any unambiguous prefix of a long option (`--receiv`), so a
# prefix is read against git push's other long options too.
_PUSH_VALUE_OPTS = frozenset(("-o", "--push-option", "--receive-pack", "--exec", "--repo",
                              "--recurse-submodules"))
_PUSH_LONG_FLAGS = ("--all", "--branches", "--mirror", "--delete", "--tags", "--dry-run",
                    "--porcelain", "--force", "--force-with-lease", "--force-if-includes",
                    "--thin", "--set-upstream", "--progress", "--prune", "--verify",
                    "--follow-tags", "--signed", "--atomic", "--ipv4", "--ipv6", "--quiet",
                    "--verbose", "--no-")
# git branch options that take the next word when written without `=`
# (`--sort -r` sorts by `-r`, it is not `--remotes`), read the same way.
_BRANCH_VALUE_OPTS = frozenset(("-u", "--set-upstream-to", "--sort", "--format", "--points-at",
                                "--contains", "--no-contains", "--merged", "--no-merged"))
_BRANCH_LONG_FLAGS = ("--delete", "--create-reflog", "--force", "--move", "--copy", "--color",
                      "--verbose", "--quiet", "--abbrev", "--track", "--unset-upstream",
                      "--edit-description", "--list", "--show-current", "--remotes", "--all",
                      "--ignore-case", "--omit-empty", "--column", "--recurse-submodules",
                      "--no-")


def _own_list(value):
    """A tuple of the own names or paths, or None when `value` is not a
    list of strings (absent, C1)."""
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(value)
    return None


def _read_context(context):
    """`context` as a `_Context` (C1): anything malformed counts as absent."""
    if not isinstance(context, dict):
        return NO_CONTEXT
    cwd = context.get("cwd")
    branches = _own_list(context.get("own_branches"))
    worktrees = _own_list(context.get("own_worktrees"))
    cwd = cwd if isinstance(cwd, str) and cwd else None
    return _Context(cwd, branches, worktrees, owned=_Owned(branches, worktrees, cwd))


def _norm(path):
    return _PATH.normcase(_PATH.normpath(path))


def _parts(path):
    """A normalised path (`_norm`) as its anchor (drive and leading
    separators: `/` and POSIX's `//` stay two roots, fix round 7; a UNC
    share is its root with or without the separator) then its components."""
    drive, rest = _PATH.splitdrive(path)
    body = rest.lstrip(_PATH.sep)
    lead = rest[:len(rest) - len(body)]
    if drive[:1] == _PATH.sep:
        lead = _PATH.sep
    return [drive + lead] + [part for part in body.split(_PATH.sep) if part and part != "."]


def _walk(node, parts, hit=False):
    """(node, hit): the trie node `parts` lead to from `node` (None once
    they leave it) and whether an own worktree ended on the way. A `..`
    (only ever leading a normalised relative path) climbs out of every
    worktree ended before it: own `.` does not hold `../..` (review 4)."""
    for part in parts:
        if part == "..":
            hit = False
        node = node[0].get(part) if node is not None else None
        if node is None:
            return None, hit
        hit = hit or node[1]
    return node, hit


# Where git runs (C6), kept unresolved: `cwd` then the `-C` values `dirs`.
_Place = collections.namedtuple("_Place", ("cwd", "dirs"))


class _Owned:  # pylint: disable=too-few-public-methods
    """The own lists indexed once per judgement (fix round 6): each delete
    then looks its target up in time linear in its own words, not in the
    lists' length or the cwd's, so commands, lists and a long cwd growing
    together stay linear (fix round 7: a `_Place` relative to the cwd walks
    on from the cwd's components, walked once). `branches` is a set of the
    own names; `trie` the own worktrees by component (`_parts`), each node
    `[children, ends here]`; `base` the nodes the cwd walks through."""

    def __init__(self, branches, worktrees, cwd=None):
        self.branches = frozenset(branches) if branches is not None else None
        self.trie = [{}, False]
        for entry in worktrees or ():
            node = self.trie
            for part in _parts(_norm(entry)):
                node = node[0].setdefault(part, [{}, False])
            node[1] = True
        self.cwd, self.split, self.base = cwd, None, None

    def _walked(self):
        """(anchor, [(node, hit)], climbs) of the cwd: its anchor, the walk
        after none, then each, of its parts, walked once, and how many `..`
        lead its components (a relative cwd's)."""
        if self.base is None:
            parts = _parts(_norm(self.cwd))
            node, hit, walked = self.trie, False, [(self.trie, False)]
            for part in parts:
                node, hit = _walk(node, [part], hit)
                walked.append((node, hit))
            climbs = 0
            while climbs + 1 < len(parts) and parts[climbs + 1] == "..":
                climbs += 1
            self.base = (parts[0], walked, climbs)
        return self.base

    def locate(self, place):
        """(node, hit) of where `place` resolves to (`_walk`)."""
        mine = place.cwd is self.cwd or place.cwd == self.cwd
        if mine and self.split is None:
            self.split = _PATH.splitdrive(self.cwd)
        drive, base, tail, moved = _stack(place.cwd, place.dirs, self.split if mine else None)
        if not moved and mine:
            rel = _parts(_norm(_PATH.sep.join(tail))) if tail else [""]
            up = 1
            while up < len(rel) and rel[up] == "..":
                up += 1
            anchor, walked, climbs = self._walked()
            depth = len(walked) - 2  # the cwd's components, its anchor not counted
            # `..` never climbs past an anchor; out of a relative cwd it
            # would, and into a relative cwd's own leading `..` (`../home`
            # then `../..`) the walk is no longer the cwd's (review 4): both
            # are resolved as a string below.
            if not rel[0] and (anchor or up - 1 <= depth - climbs):
                node, hit = walked[1 + max(0, depth - (up - 1))]
                return _walk(node, rel[up:], hit)
        path = _PATH.normpath(_PATH.join(drive + base, _PATH.sep.join(tail)) if tail
                              else drive + base)
        return _walk(self.trie, _parts(_norm(path)))

    def inside(self, place):
        """C7: whether `place` is an own worktree or below one, by whole
        path components. An unknown `place` is never inside."""
        return place is not None and self.locate(place)[1]

    def exact(self, place):
        """Whether `place` is an own worktree itself."""
        node = self.locate(place)[0]
        return node is not None and node[1]

    def rooted(self, place):
        """Whether `place` resolves to a path with a root (a leading
        separator, or a UNC share): only such a path names one directory.
        A relative one equals an own worktree only by its spelling."""
        mine = place.cwd is self.cwd or place.cwd == self.cwd
        if mine and self.split is None:
            self.split = _PATH.splitdrive(self.cwd)
        drive, base, _tail, _moved = _stack(place.cwd, place.dirs, self.split if mine else None)
        seps = (_PATH.sep, _PATH.altsep or _PATH.sep)
        return base[:1] in seps or (drive[:1] in seps and drive[1:2] in seps)


def _owned(ctx):
    """`ctx`'s index of its own lists (`_Owned`), built here when the
    context was not read by `_read_context`."""
    return ctx.owned if ctx.owned is not None else _Owned(ctx.own_branches, ctx.own_worktrees,
                                                          ctx.cwd)


def _inside(eff, own_worktrees):
    """C7 for one list (`_Owned.inside`): whether the path `eff` is an own
    worktree or below one, by whole path components."""
    return eff is not None and _Owned(None, own_worktrees).inside(_Place(eff, ()))


def _short(word, stop):
    """A single-dash bundle read only up to its first value-taking letter
    `stop` (C9): `-ostuffd` is `-` for push, `-uorigin/dev` is `-` for
    branch. Any other word comes back whole."""
    if not word.startswith("-") or word.startswith("--") or stop not in word[1:]:
        return word
    return word[:1 + word[1:].index(stop)]


def _quoted_in(quoted, low, high):
    """Whether a word the raw pass may have misread stands at an index in
    [`low`, `high`) (`quoted` sorted, `_Context.quoted`)."""
    at = bisect.bisect_left(quoted, low)
    return at < len(quoted) and quoted[at] < high


def _repo_unseen(globals_, dirs, assigned):
    """C5: whether crew cannot tell which repository git acts on;
    `assigned` is whether the segment's leading words set a `_REPO_VARS`,
    or a global the raw pass may have misread stands (`--git-"dir"=x`)."""
    if dirs is crew_gitallow.UNSEEN or assigned:
        return True
    if any(word.split("=", 1)[0] == "--namespace" for word in globals_):
        return True
    return any(value.startswith("~") or any(mark in value for mark in _TARGET_UNSEEN)
               for value in dirs)


def _effective(cwd, dirs):
    """C6: the directory git runs in, `cwd` then each `-C`; None when no
    `cwd` is known."""
    if cwd is None:
        return None
    drive, base, tail, _moved = _stack(cwd, dirs)
    return _PATH.normpath(_PATH.join(drive + base, _PATH.sep.join(tail)) if tail
                          else drive + base)


def _stack(cwd, dirs, split=None):
    """(drive, base, tail, moved) of `cwd` then each `-C` (`_effective`):
    `moved` is whether a value reset the path or its drive, so that `tail`
    is relative to `cwd` itself only when it is False (`_Owned.locate`).
    `split` is `cwd` already split into its drive and the rest."""
    # Linear in the stack (fix rounds 3 and 4): normalising after each `-C`,
    # or one `join` of them all, re-copies the growing path, quadratic in a
    # stack of `-C x`. So the path is held as its drive, the path of the
    # last value that reset it, and the relative values since, joined with
    # the separator once at the end. A value that may reset the path or its
    # drive (a leading slash, a colon) is joined onto a short stand-in for
    # the path, `anchor`, which no value can hold: the join keeps it when
    # the value is relative after all (`a:b` on POSIX, `C:x` on drive C),
    # and the value's own part is then one more relative value.
    drive, base = split if split is not None else _PATH.splitdrive(cwd)
    tail, moved = [], False
    for value in dirs:
        if not value:  # an empty `-C ""` stays where it is
            continue
        if not (value.startswith(("/", "\\")) or ":" in value):
            tail.append(value)
            continue
        own = _PATH.splitdrive(value)[0]
        unc = len(own) > 1 and own[0] in "/\\" and own[1] in "/\\"
        if own and (unc or len(own) != len(drive) or own.lower() != drive.lower()):
            # another drive, or a UNC share: a share has no current
            # directory of its own, so `//server/share` is its root, never
            # where the path already was on it (fix round 6); `D:` alone
            # stays relative on drive D.
            drive, base, tail = own, value[len(own):] or (_PATH.sep if unc else ""), []
            moved = True
            continue
        anchor = _PATH.sep + "m" * (len(value) + 1)
        rest = _PATH.splitdrive(_PATH.join(own + anchor, value))[1]
        drive = own or drive
        if not rest.startswith(anchor):
            base, tail, moved = rest, [], True
        elif rest[len(anchor) + 1:]:
            tail.append(rest[len(anchor) + 1:])
    return drive, base, tail, moved


def _positionals(rest):
    """The indexes in `rest` of words that are not options: every word after
    the first `--`, and before it each word not starting with `-`."""
    out, dashdash = [], False
    for index, word in enumerate(rest):
        if dashdash:
            out.append(index)
        elif word == "--":
            dashdash = True
        elif not word.startswith("-"):
            out.append(index)
    return out


def _git_takes_value(word, cut, letter, value_opts, long_flags):
    """Whether option `word` (`cut`: its bundle read up to the value-taking
    short `letter`) takes the next word: `-<letter>` last in its bundle
    (`-fo x`; `-ofoo` holds its own value), or a long value option or an
    unambiguous prefix of one."""
    if cut != word:
        return cut + letter == word
    if word in value_opts:
        return True
    if not word.startswith("--") or "=" in word or len(word) < 3:
        return False
    if any(flag.startswith(word) for flag in long_flags):
        return False
    return any(opt.startswith(word) for opt in value_opts)


def _push_takes_value(word, cut):
    """git push (C10): `-o` and `_PUSH_VALUE_OPTS` take the next word."""
    return _git_takes_value(word, cut, "o", _PUSH_VALUE_OPTS, _PUSH_LONG_FLAGS)


def _branch_words(rest):
    """git branch, read in one pass: (cut, values, operands, remotes, sep). A
    value-taking option takes the next word whatever it is, so the value is
    never an operand, a `--` separator or `-r` (`--sort -- -D x` deletes
    `x`; `-D --sort refname x` deletes only `x`; `--sort -r` is no
    `--remotes`). `cut` is every option word, bundles read up to `u`, an
    option-shaped value too: a delete option read there can only
    over-report. `values` holds the indexes in `cut` of those values, which
    are never a `--no-delete`. `operands` are indexes in `rest`; `sep` is
    the index of the `--` git reads as the end of the options, or None."""
    # pylint: disable=protected-access
    hit = crew_gitallow._option_hit
    cut, values, operands, remotes, dashdash, index = [], set(), [], False, False, 0
    sep = None
    while index < len(rest):
        word = rest[index]
        if dashdash or not word.startswith("-"):
            operands.append(index)
        elif word == "--":
            dashdash, sep = True, index
        else:
            short = _short(word, "u")
            cut.append(short)
            remotes = remotes or hit(short, "-r") or hit(short, "--remotes")
            taken = _git_takes_value(word, short, "u", _BRANCH_VALUE_OPTS, _BRANCH_LONG_FLAGS)
            if taken and index + 1 < len(rest):
                index += 1  # the value
                if rest[index].startswith("-"):
                    cut.append(_short(rest[index], "u"))
                    values.add(len(cut) - 1)
        index += 1
    return cut, values, operands, remotes, sep


def _no_delete(word):
    """Whether `word` is `--no-delete` or a prefix git takes for it."""
    name = word.split("=", 1)[0]
    return len(name) > len("--no-") and "--no-delete".startswith(name)


def _branch_targets(rest):
    """git branch: the delete targets as (index, name), or None when this is
    not a branch delete (no delete option, or `-r`/`--remotes`). git keeps
    `-d`/`--delete` and `-D` as two bits of one flag, read in order:
    `--no-delete` clears the first, so `-d --no-delete --list x` lists and
    `-D --no-delete x` still deletes (fix round 3)."""
    # pylint: disable=protected-access
    hit = crew_gitallow._option_hit
    cut, values, operands, remotes, _sep = _branch_words(rest)
    deleting = 0
    for at, word in enumerate(cut):
        if at not in values and _no_delete(word):
            deleting &= 2
        else:
            deleting |= (hit(word, "-d") or hit(word, "--delete")) | 2 * hit(word, "-D")
    if not deleting:
        return None
    if remotes:
        return None
    return [(index, rest[index]) for index in operands]


def _negates(word, name):
    """Whether `word` is `--no-<name>` or a prefix git takes for it."""
    given = word.split("=", 1)[0]
    return len(given) > len("--no-") and ("--no-" + name).startswith(given)


def _push_targets(rest, raw=False):
    """git push (C10): (targets as (index, refspec target), deleting, pruning).
    `deleting` is whether `--delete`/`-d` stands after `push` with no
    `--no-delete` after it, `pruning` whether `--prune` or `--mirror` does
    with no `--no-prune`/`--no-mirror` after it (git's booleans: the last
    one holds; review 4). A refspec that may expand to a `:ref` (led by
    `$` ` % in the raw pass, or by a glob) is a target as it stands, so a
    delete it may add is unseen, never cleared beside a read one (review 4:
    `push origin :own $SPEC`)."""
    # pylint: disable=protected-access
    hit = crew_gitallow._option_hit
    positional, deleting, dashdash, index = [], False, False, 0
    prune = mirror = False
    while index < len(rest):
        word = rest[index]
        if dashdash or not word.startswith("-"):
            positional.append(index)
        elif word == "--":
            dashdash = True
        else:
            cut = _short(word, "o")
            if _no_delete(word):
                deleting = False  # the last of `--delete`, `--no-delete` holds (review 4)
            else:
                deleting = deleting or hit(cut, "-d") or hit(cut, "--delete")
            prune = not _negates(word, "prune") and (prune or hit(word, "--prune"))
            mirror = not _negates(word, "mirror") and (mirror or hit(word, "--mirror"))
            if _push_takes_value(word, cut):
                index += 1  # its value is the next word
        index += 1
    lead = ("*", "?", "[") + (_UNSEEN if raw else ())
    targets = []
    for at in positional[1:]:  # the first positional is the remote
        spec = rest[at]
        if deleting:
            targets.append((at, spec.lstrip("+").rpartition(":")[2]))
        elif spec in (":", "+:"):
            continue  # the matching refspec pushes, it deletes nothing (fix round 6)
        elif spec.startswith((":", "+:")):
            targets.append((at, spec.partition(":")[2]))
        elif spec.lstrip("+").startswith(lead):
            targets.append((at, spec))
    return targets, deleting, prune or mirror


def _update_ref_target(rest):
    """git update-ref (C11): (deleting, (index, ref) or None, the index of
    the `--` that ends its options or None). git reads its
    options anywhere before `--`, so `update-ref refs/heads/x -d` deletes;
    `-m` takes the next word as its reason."""
    # pylint: disable=protected-access
    deleting, ref, dashdash, index, sep = False, None, False, 0, None
    while index < len(rest):
        word = rest[index]
        if dashdash or not word.startswith("-"):
            ref = ref if ref is not None else (index, word)
        elif word == "--":
            dashdash, sep = True, index
        else:
            cut = _short(word, "m")
            deleting = deleting or crew_gitallow._option_hit(cut, "-d")
            if cut != word and cut + "m" == word:
                index += 1  # `-m` last in its bundle: the reason is the next word
        index += 1
    return deleting, ref, sep


def _expands(word):
    """Whether `word` holds `$` ` % * ? [ (it may expand to anything)."""
    return any(mark in word for mark in _TARGET_UNSEEN)


def _splat(word, splat):
    """Whether `word` is a PowerShell splat (`@name`, `@(...)`): any words."""
    return splat and len(word) > 1 and word.startswith("@")


def _loose(word, ctx, glob=True):
    """Whether the shell may turn `word` into other words: `$` ` % in the
    raw pass (the plain pass's words are literals), a PowerShell splat, and
    with `glob` a glob character in either pass."""
    return ((ctx.raw and _unseen(word)) or _splat(word, ctx.splat)
            or (glob and any(mark in word for mark in _GLOB)))


def _loose_word(rest, ctx):
    """The index in `rest` of the first word that may expand (`_loose`), or
    None. In a delete any such word may add a target, wherever it stands: an
    option's name (`-$X`), its value (`--sort $SORT`), the remote (`push -d
    $DEST own`), or a refspec's tail (`main$X`)."""
    for index, word in enumerate(rest):
        if _loose(word, ctx):
            return index
    return None


def _loose_global(globals_, base, ctx):
    """Whether a word among git's globals (the first at word index `base`)
    may expand to other words, so that the subcommand read after them may
    not be git's: `-$X`, `-c $KV`, a splat. One whole quoted token standing
    as an option's value (`-C "$DIR"`, `ctx.solid`) is one word whatever it
    holds, and is left to `_repo_unseen`. A glob is too (`target_dirs`)."""
    # pylint: disable=protected-access
    for at, word in enumerate(globals_):
        if not _loose(word, ctx, glob=False):
            continue
        value = at > 0 and globals_[at - 1] in crew_gitallow._GIT_VALUE_OPTS
        if not (value and not word.startswith("-")
                and _quoted_in(ctx.solid, base + at, base + at + 1)):
            return True
    return False


_ALIAS_RE = re.compile(r"alias\.", re.I)


def _alias_global(globals_):
    """Whether a global defines an alias on the command line (`-c
    alias.x=...`, `-calias.x=...`, `--config-env alias.x=VAR`): the word
    read as the subcommand may then run anything. git never lets an alias
    replace a builtin, so a delete subcommand is still read as itself."""
    for at, word in enumerate(globals_):
        if word in ("-c", "--config-env"):
            value = globals_[at + 1] if at + 1 < len(globals_) else ""
        elif word.startswith("--config-env="):
            value = word.split("=", 1)[1]
        elif word.startswith("-c") and not word.startswith("--"):
            value = word[2:]
        else:
            continue
        if _ALIAS_RE.match(value.strip(_QUOTES)):
            return True
    return False


def _branch_verdict(name, owned, offset, own_inside):
    """C8: one branch target (`refs/heads/` stripped already); `owned` the
    context's index (`_Owned`)."""
    if _expands(name):
        return (COULD_NOT_TELL, "branch-target-unseen", offset)
    if owned.branches is None:
        return (COULD_NOT_TELL, "branch-owner-unseen", offset)
    if name not in owned.branches:
        return (HIT, "branch-delete-other", offset)
    if own_inside:
        return _CLEAR
    return (COULD_NOT_TELL, "branch-own-outside", offset)


def _branch_delete(targets, where, eff, ctx, repo_unseen, refs=True):
    """C8 over every target of a branch delete; `targets` None is no delete,
    [] a delete with no readable target. Any hit wins. `refs` is whether a
    target is a ref (push, update-ref: `refs/tags/` skipped, `refs/heads/`
    stripped); a `git branch` operand is a branch name, spelled as it stands."""
    if targets is None:
        return _CLEAR
    if repo_unseen:
        return (COULD_NOT_TELL, ("git-repo-unseen", BRANCH), where)
    named = []
    for index, target in targets:
        if not refs:
            named.append((where + index, target))
            continue
        if target.startswith("refs/tags/") and not _expands(target):
            continue  # `refs/tags/$X` may split into a branch (fix round 7)
        name = target[len("refs/heads/"):] if target.startswith("refs/heads/") else target
        named.append((where + index, name))
    if not targets:
        named = [(where, None)]
    if not named:
        return _CLEAR
    readings = []
    owned = _owned(ctx)
    own_inside = owned.inside(eff)
    for offset, name in named:
        if not name or _quoted_in(ctx.quoted, offset, offset + 1):
            # a target the raw pass may have misread is never a hit: bash
            # passes `o"wn"` as `own` (fix round 5).
            reading = (COULD_NOT_TELL, "branch-target-unseen", offset)
        else:
            reading = _branch_verdict(name, owned, offset, own_inside)
        if reading[0] == HIT or ctx.own_branches is None:
            return reading  # with no own list no target can be a hit
        readings.append(reading)
    return _first_worst(readings)


def _worktree_remove(rest, where, eff, ctx, repo_unseen):
    """C12: `git worktree remove [-f|--force]... <path>`."""
    if not rest:
        return _CLEAR
    if _expands(rest[0]):  # `rem*` may glob to `remove` (fix round 7)
        return (COULD_NOT_TELL, "worktree-target-unseen", where)
    if rest[0] != "remove":
        return _CLEAR
    if repo_unseen:
        return (COULD_NOT_TELL, ("git-repo-unseen", WORKTREE), where)
    found = _positionals(rest[1:])
    if not found:
        return (COULD_NOT_TELL, "worktree-target-unseen", where)
    at = where + 1 + found[0]
    path = rest[1 + found[0]]
    if (not path or any(mark in path for mark in _TARGET_UNSEEN) or path.startswith("~")
            or _quoted_in(ctx.quoted, at, at + 1)):
        return (COULD_NOT_TELL, "worktree-target-unseen", at)
    if eff is None or ctx.own_worktrees is None:
        return (COULD_NOT_TELL, "worktree-owner-unseen", at)
    removed = _Place(eff.cwd, eff.dirs + (path,))
    owned = _owned(ctx)
    if owned.exact(removed):
        # Equal by spelling only, unless the path has a root (independent
        # review): a relative `repo/wt` is whichever `repo` the cwd is in.
        if not owned.rooted(removed):
            return (COULD_NOT_TELL, "worktree-owner-unseen", at)
        return _CLEAR
    return (HIT, "worktree-remove-other", at)


def _misread_could_delete(words, quoted, where, sub):
    """Whether a word after the subcommand at `where` that the raw pass may
    have misread could turn a command read as no delete into one (fix
    round 6). For `worktree` that is the word read as its subcommand; for
    the others a word that, in any of its `_readings`, starts with `-`
    (an option: `--del"ete"`, `\\-D`, a `-r` that is half of a quoted
    value), `:` or `+` (a `:ref` refspec pushed past a dropped `""`), or
    holds `$` ` % * ? [ (it may expand to anything). Half of a quoted
    value (`--format "a b"`) is none of these. For `push` any such word
    also counts while a refspec-shaped word (`:`, `+`) stands after the
    subcommand: a dropped `""` moves which word is the remote
    (`push -o "" origin :x` reads `:x` as the remote)."""
    if sub == "worktree":
        return _quoted_in(quoted, where, where + 1)
    low = bisect.bisect_left(quoted, where)
    high = bisect.bisect_left(quoted, where + GIT_WINDOW + 1)
    if low == high:
        return False
    if sub == "push" and any(reading.startswith((":", "+")) for word in
                             words[where:where + GIT_WINDOW] for reading in _readings(word)):
        return True
    for at in quoted[low:high]:
        if at >= len(words):
            continue  # a dropped `""` at the end: no word for it to change
        word = words[at]
        if any(mark in word for mark in _TARGET_UNSEEN) or any(
                reading.startswith(("-", ":", "+")) for reading in _readings(word)):
            return True
    return False


def _expanded_selector(rest, sub, raw, splat=False):
    """In a branch, push or update-ref read as no delete, the index in
    `rest` of the first word holding `$` ` % that could expand to what
    makes it one (fix round 7): an option (`git branch $FLAGS x`), or for
    push a `:ref` refspec too, so any word (`git push origin $B`); before
    the `--` that ends the options for branch and update-ref, which read
    only operands after it (review 4: not a `--` taken as a value, as in
    `git branch --sort -- $FLAGS x`). None when there is no such word. In either pass a glob that
    could match an option (`--[d]elete`, `-?`), or for push a `:ref`, also
    counts (review 4): bash expands it against the files in the cwd, and
    the plain pass cannot tell it from a quoted literal; a glob led by a
    name (`--list 'feat*'`) cannot become an option."""
    sep = {"branch": lambda: _branch_words(rest)[4],
           "update-ref": lambda: _update_ref_target(rest)[2]}.get(sub, lambda: None)()
    lead = ("-", "*", "?", "[") + ((":", "+") if sub == "push" else ())
    for index, word in enumerate(rest):
        if index == sep:
            return None
        if (raw and _unseen(word)) or _splat(word, splat) or (word.startswith(lead) and any(
                mark in word for mark in ("*", "?", "["))):
            return index
    return None


def _git_delete(info, start, head, doubt=False):
    """(verdict, rule, word index) of the branch and worktree deletes of the
    git command whose head is at `head` (C4-C14); `start` is where its
    segment's leading assignments begin. `doubt` is whether the words
    before `head` may have been misread (`_StateWords.doubted_git`): the
    repository is then one crew cannot see."""
    args, split = _git_args(info, head)
    ctx = info.ctx
    if split >= len(args):
        # Nothing after git's globals (`git --version`). Cut inside a quote
        # (`git -c "a.b=x; y" branch -D z`), the subcommand is in what the
        # cut took away.
        return (COULD_NOT_TELL, "git-sub-unseen", head) if ctx.cut else _CLEAR
    sub = crew_gitallow.subcommand(args)
    sub_at = head + 1 + split
    if sub is crew_gitallow.UNSEEN:
        return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
    loose = _loose_global(args[:split], head + 1, ctx)
    if sub not in DELETE_SUBS:
        # A global that may expand to other words, or an alias defined on
        # the command line, makes the subcommand read here not git's.
        if loose or _alias_global(args[:split]):
            return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
        # A word the raw pass may have misread among the globals or as the
        # subcommand (a dropped `-C ""`, half of `-c "a.b=x y"`) moves where
        # the subcommand is read, so the one read here may not be git's
        # (fix round 5): `git -C "" branch -D x > out` reads `-D` as it.
        if _quoted_in(ctx.quoted, head + 1, sub_at + 1):
            return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
        return _CLEAR
    globals_ = args[:split]
    dirs = crew_gitallow.target_dirs(globals_)
    repo_unseen = _repo_unseen(globals_, dirs, info.repo_assign[start] < head
                               or _quoted_in(ctx.quoted, head + 1, sub_at))
    repo_unseen = repo_unseen or doubt or loose
    # where git runs, resolved only against the own worktrees (`_Owned.locate`)
    eff = None if repo_unseen or ctx.cwd is None else _Place(ctx.cwd, tuple(dirs))
    where = sub_at + 1
    rest = info.words[where:where + GIT_WINDOW]
    if sub == "worktree":
        deleting = bool(rest) and rest[0] == "remove"
        reading = _worktree_remove(rest, where, eff, ctx, repo_unseen)
    elif sub == "branch":
        targets = _branch_targets(rest)
        deleting = targets is not None
        reading = _branch_delete(targets, where, eff, ctx, repo_unseen, refs=False)
    elif sub == "push":
        targets, deleting, pruning = _push_targets(rest, ctx.raw)
        reading = _branch_delete(targets if deleting or targets else None, where, eff, ctx,
                                 repo_unseen)
        deleting = bool(deleting or targets or pruning)
        if pruning and repo_unseen:
            reading = (COULD_NOT_TELL, ("git-repo-unseen", BRANCH), where)
        elif pruning:
            reading = _first_worst([reading, (COULD_NOT_TELL, "push-prune", sub_at)])
    else:
        deleting, ref, _sep = _update_ref_target(rest)
        if not deleting:
            reading = _CLEAR
        elif repo_unseen:
            reading = (COULD_NOT_TELL, ("git-repo-unseen", BRANCH), where)
        elif ref is None or _expands(ref[1]):  # `refs/h*/x` too (fix round 7)
            reading = (COULD_NOT_TELL, "branch-target-unseen", where)
        elif ref[1].startswith("refs/heads/"):
            reading = _branch_delete([ref], where, eff, ctx, repo_unseen)
        elif ref[1].startswith("refs/tags/"):
            reading = _CLEAR
        else:
            # L-0949: `HEAD`, or any other ref, may be a symbolic ref git
            # follows to a branch crew cannot read from the command.
            reading = (COULD_NOT_TELL, "branch-target-unseen", where + ref[0])
    if not deleting and sub != "worktree":
        expanded = _expanded_selector(rest, sub, ctx.raw, ctx.splat)
        if expanded is not None and repo_unseen:
            reading = (COULD_NOT_TELL, ("git-repo-unseen", BRANCH), where)
        elif expanded is not None:
            reading = (COULD_NOT_TELL, "branch-target-unseen", where + expanded)
    if reading[0] != HIT and len(info.words) > where + GIT_WINDOW:
        return (COULD_NOT_TELL, ("git-window-exceeded", DELETE_SUBS[sub]), sub_at)
    # A word after the subcommand that the raw pass may have misread (`_lift`:
    # `--del"ete"`, `re"move"`, a dropped `""`, half of a quoted space)
    # cannot clear: its meaning cannot be read from its spelling. The
    # repository crew cannot see is named first (C5). In a command read as
    # no delete only a word that could make it one counts (fix round 6).
    misread = (_quoted_in(ctx.quoted, where, where + GIT_WINDOW + 1) if deleting
               else _misread_could_delete(info.words, ctx.quoted, where, sub))
    if reading[0] != HIT and misread:
        if repo_unseen:
            return (COULD_NOT_TELL, ("git-repo-unseen", DELETE_SUBS[sub]), where)
        rule = "worktree-target-unseen" if sub == "worktree" else "branch-target-unseen"
        return (COULD_NOT_TELL, rule, where)
    if reading[0] == CLEAR:
        # Never clear (independent review, L-0949): a segment cut inside a
        # quote, a global that may expand, or in a delete any word that may.
        if loose and not deleting:
            return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
        loose_at = _loose_word(rest, ctx) if deleting else None
        if loose or ctx.cut or loose_at is not None:
            rule = "worktree-target-unseen" if sub == "worktree" else "branch-target-unseen"
            return (COULD_NOT_TELL, rule, where + (loose_at or 0))
    return reading


def _git(info, start, head):
    """C3: the delete reading first, then the R-34b state reading, the first
    worst kept. A subcommand crew cannot read is `git-sub-unseen` with no
    operation (C13), even beside a state word.

    Kept per git head (C14): many starts can strip their prefixes to the same
    head (`exec exec ... git -c a=b ... branch`), and reading its globals at
    each would be quadratic. A start changes the reading only through whether
    its own assignments set a `_REPO_VARS`, so that is part of the key."""
    key = (head, info.repo_assign[start] < head)
    if key not in info.git_memo:
        deleted, stated = _git_delete(info, start, head), _git_state(info, head)
        info.git_memo[key] = _first_worst([deleted, stated])
    return info.git_memo[key]


def _state_head(info, start):
    """(verdict, rule, word index) of a command at `start` whose head is not
    terraform's: clear unless a state word stands after the head.

    In the raw pass the head itself is in doubt when the segment starts
    inside a quote (`opened`) or a word the raw pass may have misread
    stands at or before it (`env "A=b c" git branch -D own` reads `c` as
    the head): every later word that may be git's head is then judged too
    (`doubted_git`), and the worse reading kept."""
    found = _head(info.heads, start, info.prefix_end)
    if found is None:
        return _CLEAR
    reading = _head_read(info, start, found)
    ctx = info.ctx
    if reading[0] != HIT and ctx.raw and (
            ctx.opened or _quoted_in(ctx.quoted, start, found[0] + 1)):
        reading = _first_worst([reading, info.doubted_git(found[0] + 1)])
    return reading


def _head_read(info, start, found):
    """`_state_head` for the head `found` (`_head`)."""
    index, head = found
    if head == "git":
        return _git(info, start, index)
    first = info.first_state(index + 1)
    if first >= len(info.words):
        return _CLEAR
    if head in REMOVE_HEADS:
        return (HIT, "tfstate-remove", first)
    if head in MOVE_HEADS:
        return (HIT, "tfstate-move", first)
    if head in COPY_HEADS:
        return _destination(info, index, "tfstate-overwrite")
    if head in INPLACE_HEADS and info.inplace(index + 1):
        return (HIT, "tfstate-inplace", first)
    if head in WRITE_HEADS:
        return (HIT, "tfstate-write", first)
    if head in ("aws", "gsutil", "az"):
        remote = _remote(info, index, head)
        if remote is not None:
            return remote
    if head in READ_HEADS:
        if info.positional_state(index + 1):
            return _CLEAR
        return (COULD_NOT_TELL, "tfstate-option-value", first)
    return (COULD_NOT_TELL, "tfstate-head-unseen", first)


def _write_reading(operator, target, held):
    """A lifted redirection: a write when its operator holds `>` (fd copies
    are already dropped). The state-word test runs before the expansion
    test, so `> "$D/terraform.tfstate"` is a hit (B3). The target is read
    in each of its `_readings` (quotes joined, escapes taken out)."""
    if ">" not in operator:
        return _CLEAR
    if _state_path(target):
        return (HIT, "tfstate-redirect", None)
    if held and _unseen(target):
        return (COULD_NOT_TELL, "tfstate-redirect-unseen", None)
    return _CLEAR


# --- the two passes --------------------------------------------------------------------------

def _finding(verdict, rule, operation, **where):
    out = {"verdict": verdict, "rule": rule, "operation": operation}
    out.update(where)
    return out


def _named(rule):
    """(rule, operation) of a reading's rule (C2): a pair as it stands, else
    the operation `RULE_OPERATION` names, `TF_STATE` when it names none."""
    if isinstance(rule, tuple):
        return rule
    return rule, RULE_OPERATION.get(rule, TF_STATE)


def _judged(words, out, where, ctx):
    verdict, rule, word = _judge_words(words, 0, ctx)
    if verdict != CLEAR:
        rule, operation = _named(rule)
        out.append(_finding(verdict, rule, operation, word=word, **where))


def _plain_pass(commands, ctx):
    out = []
    for number, words in enumerate(commands):
        _judged(words, out, {"pass": "plain", "command": number}, ctx)
    return out


def _raw_pass(text, shell, ctx=NO_CONTEXT, keys=None):
    """One finding per segment (A14): the head's reading and each write
    target's (B3) are combined, the first worst kept. A dangling operator
    makes the segment could-not-tell unless that reading is a hit, which
    wins (A7). `keys`, when a list, gets each finding's verdict, rule,
    operation and segment words, so two readings of one text can tell the
    same segment's finding from another's (`_raw_findings`)."""
    out = []
    for number, segment in enumerate(_raw_segments(text, shell)):
        where = {"pass": "raw", "command": number}
        quoted = ctx._replace(quoted=tuple(segment["quoted"]), raw=True,
                              opened=segment["opened"], cut=segment["cut"],
                              solid=tuple(segment["solid"]))
        readings = [_judge_words(segment["words"], 0, quoted)]
        # A lifted target is part of the segment too (B3): in
        # `cat < terraform.tfstate > $OUT` the state word is the input's.
        held = any(_state_kind(word) for word in segment["words"]) or any(
            _state_path(target) for _op, target in segment["targets"])
        readings += [_write_reading(op, target, held) for op, target in segment["targets"]]
        verdict, rule, word = _first_worst(readings)
        if segment["dangling"] and verdict != HIT:
            verdict, rule, word = COULD_NOT_TELL, "redirect-target-unseen", None
        if verdict != CLEAR:
            rule, operation = _named(rule)
            out.append(_finding(verdict, rule, operation, word=word, **where))
            if keys is not None:
                keys.append((verdict, rule, operation, tuple(segment["words"])))
    return out


# A line continuation: bash drops a backslash-newline (`GIT_\<nl>DIR=x` is
# `GIT_DIR=x`), PowerShell reads a backtick-newline as a space.
_CONTINUATION = {"bash": (re.compile(r"\\\r?\n"), ""), "powershell": (re.compile(r"`\r?\n"), " ")}


def _raw_findings(command, shell, ctx):
    """The raw pass; with a line continuation in `command`, it is read both
    as written and joined (fix round 6), and every finding of either kept,
    the joined reading's after the written one's unless the written one
    already holds it: the same verdict, rule and operation from a segment
    of the same words, each written one holding one joined one (fix round
    7: keeping only the worse reading dropped `git branch \\<newline>-D x`
    behind an equal hit elsewhere; review 4: matching on the verdict, rule
    and operation alone, or on the words without counting, dropped a
    second branch delete behind the first). The raw pass is quote-blind,
    so it cannot tell a continuation from a backslash-newline inside single
    quotes, which the shell keeps: neither reading is trusted alone."""
    pattern, joiner = _CONTINUATION[shell]
    if pattern.search(command) is None:
        return _raw_pass(command, shell, ctx)
    seen, keys = [], []
    found = _raw_pass(command, shell, ctx, seen)
    joined = _raw_pass(pattern.sub(joiner, command), shell, ctx, keys)
    # Matched one for one: two equal segments are two deletes (review 4).
    seen = collections.Counter(seen)
    out = list(found)
    for finding, key in zip(joined, keys):
        if seen[key]:
            seen[key] -= 1
        else:
            out.append(finding)
    return out


def _findings(command, shell, ctx=NO_CONTEXT):
    ctx = ctx._replace(splat=shell == "powershell")
    commands = crew_gitallow.plain_commands(command, shell)
    if commands is None:
        return _raw_findings(command, shell, ctx)
    return _plain_pass(commands, ctx)


# --- the entry points ------------------------------------------------------------------------

def _overall(findings):
    verdicts = {f["verdict"] for f in findings}
    if HIT in verdicts:
        return HIT
    if COULD_NOT_TELL in verdicts:
        return COULD_NOT_TELL
    return CLEAR


def _result(findings):
    return {"verdict": _overall(findings), "report_only": True,
            "operations": sorted({f["operation"] for f in findings
                                  if f["verdict"] != CLEAR and f["operation"]}),
            "findings": findings}


def judge(command, shell="bash", context=None):
    """Judge one command text as `shell` (`bash` or `powershell`).
    `context` is `{cwd, own_branches, own_worktrees}` (R-34c), read once
    (`_read_context`); a missing or malformed part is unknown, so a branch
    or worktree delete it would decide is could-not-tell. No terraform row
    depends on it. Returns {verdict, report_only, operations, findings}."""
    ctx = _read_context(context)
    if not isinstance(command, str) or shell not in ("bash", "powershell"):
        return _result([_finding(COULD_NOT_TELL, "unreadable-input", None,
                                 **{"pass": None, "command": None, "word": None})])
    return _result(_findings(command, shell, ctx))


_SHELLS = {"Bash": "bash", "PowerShell": "powershell"}


def _tool_paths(tool_input):
    """Every path a file tool's input names, read as `scope_guard.targets`
    reads them (pinned by the test), except that an `edits` that is not a
    list is ignored and an unhashable value is skipped, never raised on."""
    if not isinstance(tool_input, dict):
        return []
    edits = tool_input.get("edits")
    found = [tool_input.get(key) for key in ("file_path", "notebook_path")] + (
        [edit.get("file_path") for edit in edits if isinstance(edit, dict)]
        if isinstance(edits, list) else [])
    return list(dict.fromkeys(path for path in found if isinstance(path, str) and path))


def _file_tool(payload):
    """`Write`, `Edit`, `MultiEdit`, `NotebookEdit`: a hit when any path is
    a state file, could-not-tell when there is no path. No path is ever put
    in the result."""
    paths = _tool_paths(payload.get("tool_input"))
    where = {"pass": "file-tool", "command": None, "word": None}
    if not paths:
        return _result([_finding(COULD_NOT_TELL, "file-tool-path-unseen", TF_STATE, **where)])
    if any(_state_path(path) for path in paths):
        return _result([_finding(HIT, "tfstate-file-tool", TF_STATE, **where)])
    return _result([])


def judge_payload(payload, context=None):
    """Judge a PreToolUse-shaped payload. A file tool is judged on its paths
    (`_file_tool`); a tool other than those and Bash or PowerShell is
    `not-a-command`; a command payload without a command string is
    `could-not-tell` (`unreadable-input`)."""
    payload = payload if isinstance(payload, dict) else {}
    tool = payload.get("tool_name")
    if isinstance(tool, str) and tool in FILE_TOOLS:
        return _file_tool(payload)
    shell = _SHELLS.get(tool) if isinstance(tool, str) else None
    if shell is None:
        return {"verdict": NOT_A_COMMAND, "report_only": True, "operations": [],
                "findings": []}
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return judge(command, shell, context)


def _main(argv):
    parser = argparse.ArgumentParser(prog="crew_oneway.py",
                                     description=__doc__.split("\n\n", maxsplit=1)[0])
    sub = parser.add_subparsers(dest="action", required=True)
    one = sub.add_parser("judge")
    one.add_argument("--shell", choices=("bash", "powershell"), default="bash")
    one.add_argument("--cwd")
    one.add_argument("--own-branch", action="append", dest="own_branches")
    one.add_argument("--own-worktree", action="append", dest="own_worktrees")
    one.add_argument("command", nargs="+")
    sub.add_parser("payload")
    sub.add_parser("shapes")
    args = parser.parse_args(argv)
    if args.action == "judge":
        context = {key: getattr(args, key) for key in ("cwd", "own_branches", "own_worktrees")
                   if getattr(args, key) is not None}
        print(json.dumps(judge(" ".join(args.command), args.shell, context or None), indent=2))
    elif args.action == "payload":
        try:
            # parse_int: an integer too long for this Python's int() is
            # still JSON, and no field the judgement reads is a number.
            payload = json.loads(sys.stdin.read(), parse_int=float)
        except ValueError:
            print("crew_oneway.py payload: stdin is not JSON", file=sys.stderr)
            return 2
        except RecursionError:
            # JSON nested too deep for this Python to read: no verdict is
            # known, and report-only still exits 0.
            payload = {"tool_name": "Bash"}
        print(json.dumps(judge_payload(payload), indent=2))
    else:
        for shape, rule, verdict, operation in SHAPES:
            print(f"{shape}\t{rule}\t{verdict}\t{operation or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
