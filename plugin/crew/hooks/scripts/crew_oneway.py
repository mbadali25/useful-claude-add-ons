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
`worktree-owner-unseen`.

Review 5 of R-34c (a reading of those rules; BLOCK) showed that the paragraph
above claimed more than the code did. What follows answers it and HAS NOT
BEEN REVIEWED either; it does not cover every unclear case, and the blind
spots that remain are listed further down.

- Quotes are tracked from a quoted `#` token itself, so `echo "x #1"` closes
  its quote. The words such a `#` hides are not arguments (a hidden `-help`
  clears nothing) but are looked through: a `git` among them is judged in a
  repository crew cannot see (`env "A=x #1" git branch -D y`).
- A separator behind a live escape (`a\\;b`, `\\&`, `\\|`, a PowerShell
  backtick) cuts like a quoted one; a backslash-newline is a continuation,
  not a cut. A `#` after an escaped space is no comment. A text holding
  bash's `$'` or a PowerShell curly quote has quoting crew cannot follow:
  every segment of it is read as cut and as starting inside a quote. A
  curly quote is also read as the straight one.
- git's globals are read for expansions whether or not a subcommand is
  read (`git -C $ARGS` is `git-sub-unseen`), in the raw pass a glob too.
  Behind a global that may expand a delete of another's branch or worktree
  is still a hit; anything else is `git-repo-unseen` (a delete, or a
  reading that may be one) or `git-sub-unseen`, never clear.
- In the raw pass the head is doubted, and every word from the segment's
  start that may be git (`_may_be_git`: also `x=$(git`, a backtick) judged
  in a repository crew cannot see, when a word that may expand stands
  anywhere in the segment (`A=$B git ...`, `echo $(git ...)`, a PowerShell
  `$x = git ...` or `foreach ($b in $l) { git ... }`), when the command
  name itself may expand (`$GIT`, `$(which git)`, `gi?`: it is also read
  as if it were git), and when a redirection target is a process
  substitution or holds a command substitution (`<(git ...)`). A command
  that is no delete stays clear through all of it. At most `DOUBT_HEADS` such words are
  judged from one place; past that the answer is could-not-tell. A command
  substitution inside double quotes whose words hold no quote or escape is
  read as its own quoting context (`"$(git status --porcelain)"` is clear).
- Syntax the raw pass strips is kept as "may expand": a bash brace
  expansion (`{a,b}`, `{1..3}`; `@{u}` is none), and in PowerShell a comma,
  a bracketed argument and a leading Unicode dash.
- A `GIT_CONFIG*` assignment before git, `-c include.path=` and
  `-c includeIf.<cond>.path=`, and a `-c` key that may expand, make a
  subcommand that is no delete `git-sub-unseen`, as an inline alias does.
- `git branch -t<value>`: the letters of `-t`'s attached value are no
  options. `git update-ref <ref> <40 or 64 zeros>` (or an empty new value)
  is could-not-tell for a ref that is no tag: git's page states that a zero
  new value deletes only for `--stdin`'s `update`, so the argv form is
  neither clear nor a hit.
- An own branch delete is clear only when its place has a root (the
  coordinator's reading of the owner's rule on unclear paths, not an owner
  choice); where paths have drives, a path without one is not rooted.
- `git -C "" ...` (L-0949 item 4; the owner's choice "Flag other
  branches"): in a command the plain pass reads whole, a delete of
  another's branch is a hit; an own branch, a worktree remove and the raw
  pass stay `git-repo-unseen` or `git-sub-unseen`. Nothing becomes clear.
- A quote left open carries across lines, so an apostrophe in a here
  document's body can make a later `git push origin "main"` could-not-tell
  (an over-report).

The owner's decisions of 2026-12-01 on the two BLOCKs those fixes left open.
The code for them HAS NOT BEEN REVIEWED.

- "Could-not-tell": a command whose NAME may expand is never clear,
  whatever follows it (`command-name-unseen`, no operation; the raw pass
  only, the plain pass's words are literals): the name's last path
  component holds `$`, a backtick or `%`, or a glob character, or is a
  PowerShell splat or stripped expanding syntax (`$CMD`, `"$@"`,
  `"$PYTHON" -m pytest`, `$(which python) x.py`, `gi? status`, `& $tool`,
  `exec "$@"`, `env $CMD`). A delete reading of the same rank keeps its
  own rule and operation (`$TOOL branch -D x` is still `git-repo-unseen`).
  What this fix adds to the decision's wording, each the fix agent's
  reading and not an owner choice:
  - in bash a bare word whose directory expands is such a name too
    (`$VENV/bin/python`: bash may split it); as one whole quoted token
    with a spelled last component it is not (`"$VENV/bin/python"`).
    PowerShell splits no variable, so there the last component decides;
  - a bash command substitution or process substitution whose command
    name may expand counts wherever it stands (`x=$($CMD)`, `echo $("$@")`,
    `diff <($CMD) y`, `> "$($CMD)"`); `$((` is arithmetic;
  - the words inside an assignment's command substitution are that
    command's arguments, not a command name (`x=$(dirname "$0")` is
    clear); a word after it that may expand may be a command's name
    (`A=$(echo hi) $CMD`; a later assignment and its own substitution are
    stepped over, at most `NAME_WALK` of them), and where the assignment's
    quoting is unclear every word after it that may expand counts
    (`x='$(a' $CMD`). The substitution ends at the first word, redirection
    operator or target that holds a `)` or a backtick;
  - with no head before a quoted `#`, or only an assignment's
    substitution before it, a hidden word that may expand is a name crew
    cannot read (`env "A=x #1" $TOOL status`; review 6 widened this to
    any head, see B-2 below);
  - in PowerShell a variable being assigned to is no command name (`$out
    = git status`, `$n += 1`), and `.` runs the command the next word
    names (`. $tool x`).
  Over-reports this brings (pinned by `d1_over` in the test): a PowerShell
  statement that starts with a variable and is no assignment (`if
  ($LASTEXITCODE -ne 0) { ... }`, `$x.Method()`), a bash array literal
  (`arr=("$a" "$b")`), a command after an assignment's substitution whose
  argument expands (`x=$(a b) echo $y`).
- "Flag only name/..": a `..` that follows a named path segment is
  resolved by spelling only, and the name may be a symlink, so a place
  that holds one never reads as own: an own branch delete there is
  `branch-own-outside`, a worktree path equal to an own worktree through
  it is `worktree-owner-unseen` (`git -C /w/link/../r34 ...`, `git -C
  sub/.. ...`, `git worktree remove /w/link/../r34`). It is read in each
  `-C` value and the worktree path, across them in order (`-C sub -C ..`,
  `-C ../r35` then `worktree remove ../r34`), and in the caller's `cwd`
  (which is to be a real path). A leading `..` climbs from a directory
  crew was given and is read as before (`git -C ../r35 ...`, `git
  worktree remove ../r34`). No hit is weakened: another's branch, and a
  path that by spelling is not an own worktree, stay hits.

Review 6 of R-34c (a reading of the two fixes above; BLOCK) showed that
the "Could-not-tell" paragraph claimed more than the code did: four shapes
with a command name that may expand still read clear, one of them a `git`
spelled inside a PowerShell expression. The owner's rule and decisions of
2026-12-01 on it follow; the code for them HAS NOT BEEN REVIEWED. The
rule: a command whose name crew cannot see must not read clear. It is
still `command-name-unseen`, no operation, the raw pass only; a delete
reading of the same rank keeps its own rule and operation.

- "Fix all four" (review 6, B-1 to B-4):
  - B-1, a head in doubt: any word from the segment's start that may
    expand may be the name when a word the raw pass may have misread
    stands at or before the head (`A="x y" $G branch -D x` reads `y` as
    the head), the segment starts inside a quote it then closes
    (`x="$(a; b)" $CMD`), or a target whose command runs on into the next
    words was lifted at or before the head (`> $(f a) env $CMD`). An
    argument inside an assignment's substitution is not in doubt for that
    assignment's quotes (`x="$(dirname "$0")"`), and a word whose only
    `$` opens `$'...'` expands nothing.
  - B-2, the words a quoted `#` hid: any of them that may expand keeps
    the segment from clear, whatever stood before the `#` (`echo "x #1"
    $($G branch -D y)`, a backtick or `<(` before `$G`, `echo a\\ #b $($G
    ...)`). The class of a quoted `#` (`git commit -m "fix #123" && git
    push origin "main"`) stays clear only where nothing hidden can expand.
  - B-3, PowerShell's call operator: after `&` a first word that starts
    with a bracket is an expression whose value is the command (`&
    (Get-Command git) branch -D x`, `& ("gi" + "t") ...`); a `git`
    spelled inside it is judged in a repository crew cannot see. `(git
    status)` and `& git status` are read as before.
  - B-4, a substitution's own prefixes: inside `$(...)`, backticks and
    the process substitutions `<(...)` and `>(...)` (review 7, N7-2: the
    second was read the same way but not named here) the name is looked
    for past head prefixes, assignments and
    the `--` after a prefix (`echo $(env $G ...)`, `$(A=1 $G ...)`, `cat
    <(env $G ...)`), and the readings below apply there too. The walk
    ends with the word that closes the substitution; a word that opens
    more than `NAME_WALK` of them is one crew cannot read.
  - F-1: PowerShell's `.` is read after an assignment's operator too
    (`$x = . $tool x`, `$x = .$tool x`), and glued to an expression
    (`.(Get-Command git)`); nothing else after the operator is a name.
    F-2: the words a `.` or `source` steps over are walked in a loop, at
    most `NAME_WALK`. F-3: `coproc` is a head prefix (`coproc git branch
    -D x` is judged); the word after it may be the coprocess's name, so
    the later words are looked through (`coproc NAME { $CMD; }`). A state
    word that was could-not-tell under the unknown head `coproc` stays so.
- "Flag all of them now": a name that may expand is could-not-tell
  - behind a prefix's own option (`sudo -u u "$@"`, `env -i $CMD`, `time
    -p $CMD`, `exec -a n $CMD`), behind a wrapper (`WRAPPER_HEADS`: `nohup
    "$@"`, `xargs $CMD`, `eval "$CMD"`, `Invoke-Expression $cmd`) and in
    a string given to a shell (`bash -c "$CMD"`). crew reads none of
    their options, so there any word after the head that may expand
    counts; `command -v NAME` runs nothing;
  - in a `case` branch, after a pattern's `)` (`a) $CMD`, `(a) $CMD`,
    `a)$CMD`), and in a function body (`f() { "$@"; }`, `function f`);
  - after a `)` that closes what its piece did not open: the raw pass
    cuts at a separator inside a substitution (`x=$(a; b) $CMD`).
  This overlaps R-34d (wrappers) in one direction only. Read here: a
  command NAME THAT MAY EXPAND behind a listed wrapper, a prefix's option
  or a shell's `-c`. Still R-34d's, and still clear: a SPELLED command
  behind any of them (`nohup git branch -D x`, `sudo -u u git ...`,
  `bash -c "git ..."`), which of a wrapper's words is the command, a
  wrapper not in `WRAPPER_HEADS`, and state set by an earlier `cd` or
  `export`. Once R-34d reads those options, the over-reports below on a
  spelled command with an argument that expands should go.
- "Flag . and source": in bash `.` and `source` run the file the next
  word names, so that word is read as a command name is (`. $FILE`,
  `source "$FILE"`; `source "$DIR/env.sh"` and `. ./env.sh` spell their
  last component and stay clear).
- Over-reports these bring (pinned by `b1_over`, `b2_class`, `w_over`
  and `c_over` in the test): a hidden word that is an argument (`echo "x
  #1" $CMD`, `git commit -m "fix #1: $MSG"`); a spelled command behind a
  wrapper or a prefix's option, or behind a quoted space or a cut inside
  a quote, with an argument that expands (`time -p make $T`, `sudo -u $U
  make`, `A="x y" make $T`, `echo "a; b" $X`); an argument after a `)`
  the piece did not open (`echo $(a | b) $x`); `& (git status)`.
- Left as they were: the over-reports `$EDITOR $FILE` and `GIT_CONFIG_*=...
  git status`, the relative `cwd` reading, `git update-ref`'s zero-id form.

Review 7 of R-34c (a reading of the fixes above; BLOCK) showed three more
shapes that read clear, one of them a delete of another's branch with
`git` spelled. The owner's decisions of 2026-12-01 on it follow; the code
for them HAS NOT BEEN REVIEWED. PowerShell and bash behaviour named here
was measured (pwsh 7.7, bash 5.3) unless marked otherwise.

- R7-1: in PowerShell a `.` that is a command's first word calls the next
  word, as `&` does: it is a head prefix there (`. git branch -D x` and
  `. 'git' branch -D x` are hits, `. terraform state rm x` too). Only the
  first word: `. . git` runs nothing. In bash `.` reads a file and is no
  prefix. What `.` had as the head stays (`_dot_kept`): a state word after
  it is `tfstate-head-unseen` (`. cat terraform.tfstate`), and the word
  after it is read as a command name (a bash assignment is no PowerShell
  prefix: `. x=$(a b`); an expanding name after it is read as git last.
- R7-2: in PowerShell a `.` word after a `{` or `(` starts a command
  (`try { . $tool x }`, `ForEach-Object { .$tool $_ }`, `( . $tool )`);
  its name is read as a `.`'s is. `Copy-Item . $dest` stays clear.
- R7-3: in bash a `$((` whose `(` after the `$(` closes on a `)` with no
  second `)` after it is a command substitution holding a subshell
  (`$((cmd) )`, `$((a)+(b))`); one left open is read so too (bash fails
  on it; whether a later text would close it crew cannot tell). The text is read
  as written and with each such `$((` written `$( (`, and the findings of
  both kept (`_arith_substituted`, `_raw_findings`). `$(($N + 1))` stays
  arithmetic.
- Could-not-tell (each a command name crew cannot read):
  - the command find's `-exec`, `-execdir`, `-ok` or `-okdir` names in the
    next word, its prefixes stepped over (`find . -exec $CMD {} +`, `find
    . -exec env $CMD {} +`); `find "$dir" -exec rm {} +` stays clear;
  - `WRAPPER_HEADS` gains `Start-Job`, `sajb`, `Start-ThreadJob` (they run
    their block on this machine, as `Invoke-Command` does), `winpty`, `wsl`
    and `ssh`: any later word that may expand counts (`ssh host $CMD`);
  - `git bisect run`, `git rebase --exec` / `-x`, `git submodule foreach`,
    `docker run` and `docker exec`: any word at or after the one that
    starts the command that may expand counts (crew reads none of their
    options);
  - pwsh's short forms: any prefix of `-Command` or `-EncodedCommand`
    (`-e`, `-com`, `-co`) gives pwsh its command as a string, for `pwsh`
    and `powershell` only (`bash -e` is errexit);
  - an interpreter given a script whose name may expand, read as `. $FILE`
    reads its file: `python`, `python3`, `py`, `sh`, `bash`, `zsh`, `dash`,
    `ksh`, `pwsh` and `powershell`. Their options are stepped over (those
    that take a value, with it), and the first positional is the script
    (`python $SCRIPT`, `bash -o pipefail $FILE`, `pwsh -ep Bypass $F`,
    `pwsh -File $F`); an option or value that may expand counts too
    (`python -W $W x.py`). The fix agent's reading, not an owner choice:
    `python -c "$CODE"` and `python -m $MOD` count as well (code or a module
    crew cannot see, as `bash -c "$CMD"` already does).
  Inside a bash substitution these are read too (`echo $(python $S)`).
  The words after the head are read at most `NAME_WALK`; past them any
  later word that may expand counts.
- NITs: the `too-many-lines` disable says the split is owed and TODO.md
  logs it (N7-1); the B-4 bullet names `>(...)` (N7-2).
- Over-reports these bring: an argument that expands behind `ssh`,
  `docker run|exec` or git's runners (`ssh $HOST uptime`, `docker run -e
  A=$B img`, `git bisect run ./t.sh $ARG`), and a word after the window
  that may expand (`find` with over `NAME_WALK` words). A PowerShell
  `x=1` word is read as an assignment as in bash (as before), so `. x=1
  git branch -D y` is a hit although PowerShell runs a command named `x=1`.
- Left as they were (undecided): the relative `cwd` reading, the argv
  zero-id form, the landing version.

Review 8 of R-34c (a reading of the fixes above; BLOCK) showed one verdict
that had moved toward clear (R8-1) and decisions built narrower than the
owner stated them. The owner's three decisions of 2026-12-01 on it, and
the fixes for R8-1 to R8-12, follow; the code for them HAS NOT BEEN
REVIEWED. Shell behaviour named here was measured (pwsh 7.7) unless marked.

- Decision 1, R8-3: `env`, `sudo`, `command`, `time` and `exec` are head
  prefixes by their NAME, as every other head is matched (`_head_name`): a
  path, another case or `.exe` (`/usr/bin/env git branch -D x`, `sudo.exe`,
  `ENV`). The shell keywords stay as spelled. The reading such a word had
  as an unknown head is made too and kept where it is worse or names an
  operation (`_kept_reading`: `/usr/bin/env cat terraform.tfstate` stays
  `tfstate-head-unseen`), so nothing moves toward clear.
- Decision 1, R8-11, and R8-1: a terraform head is judged by its table,
  and its segment is also asked what any other head is asked in the raw
  pass (`_tf_doubted`): where the head is in doubt, each word that may be
  git is judged in a repository crew cannot see (`terraform version $(git
  branch -D x)`); the fix agent's reading, not an owner choice: the other
  commands the segment may start are read for a name that may expand
  (`x=$(a; terraform version) $CMD`). Behind PowerShell's `.` the doubt
  the unknown head `.` had is kept (`_dot_doubted`; R8-1: `echo "a; .
  terraform version" $X` had moved to clear).
- Decision 2, R8-2: in PowerShell every head and wrapper the rules above
  list is read past an assignment (`$job = Start-Job -ScriptBlock $sb`,
  `$out = python $script`, `$r = ssh host $cmd`, `$x = pwsh -enc $B`, `$x
  = find . -exec $c {} +`, git's runners, docker), a chain and a `.` after
  the operator too (`_ps_command`). The fix agent's reading, not an owner
  choice: the command assigned from is judged as a command (`$x =
  terraform state rm y` and `$x = git branch -D feature-x` are hits;
  `_ps_assigned_reading`). A quoted value is a string and a value that
  may expand is a value: neither is read as a command (`$x = $y`, `$c =
  'git ...'` stay as they were).
- Decision 3, R8-7: PowerShell's `.` starts a command in every block and
  expression, and that command is JUDGED, not only read for its name: `try
  { . git branch -D feature-x } catch { }` is a hit (it was a pinned blind
  spot), as are `do { . git ... }`, `$(. git ...)`, `@(...)`, a cast
  (`[void](. git ...)`), and `return . git ...` / `throw . git ...`. The
  words from the one after the `.` to the end of its block are one more
  reading of the segment (`_dot_reading`); an own branch stays clear.
- R8-4: git's runner options are matched as git's parser takes them
  (`crew_gitallow._option_hit`): `--exe`, `--exec=<cmd>`, `-x<cmd>`, `-ix`.
- R8-5: a shell's bundle that holds `o` takes the next word as its value
  (`bash -euo pipefail $FILE`, `-oe`, `+o`).
- R8-6: pwsh takes `/Name` and `--name` for `-Name` (`pwsh /Command`,
  `--command`, `/enc`, `/File`); a `/` word that holds a dot or another
  separator is a path.
- R8-8: inside a bash substitution the word after find's `-exec` is read
  as a head is (`$(find . -exec sh -c "$CMD" {} +)`, `-exec bash $F`).
- R8-9: python under a versioned name (`python3.12`, `python2`, `pypy3`,
  `pythonw`) and the shells `ash`, `mksh`, `ksh93`, `rbash`, `fish`, `csh`,
  `tcsh` are interpreters as the listed ones are.
- R8-10: a trigger word (`-exec`, `run`, `--exec`, `foreach`) is compared
  as the shell joins it too (`-ex"ec"`, `\\-exec`, `r"un"`).
- R8-12: a bundle that holds `c` gives a shell its command (`bash -cx`).
- A terraform head found only through a word the raw pass may have misread
  (`` `env terraform x `` in PowerShell, `e"n"v terraform x`) or a prefix
  read by its name keeps the reading the head as written had, an unknown
  one (`_judge_info`): the round's differential found that reading dropped,
  six texts moved to clear, and this keeps it. The same differential found
  `pwsh --exec $out` clear: `--exec` was read as `-exec` (a string flag to
  the `-...c` pattern) in one place and as spelled in the other, so each
  left the word after it to the other; it is read as `-exec` in both now
  (`_string_flag`). `pwsh --exec x $out` is could-not-tell as `pwsh -exec x
  $out` already was.
- Over-reports these bring: `TIME git ...` and the like (an upper-case
  spelling is the prefix only where the file system folds case); a
  terraform command with a word that holds `git` beside a word that may
  expand (`terraform init -from-module=git::https://x $Y` is
  `git-sub-unseen`); inside a substitution, any word that may expand after
  an interpreter or runner that follows `-exec` (`$(find . -exec bash
  script.sh $A {} +)`); a pwsh argument spelled `/word` or `--word` before
  one that may expand; a quoted word that joins to a trigger (`git bisect
  "run" $X` is what git runs too). Disclosed, and as it was before review
  8: inside a substitution a quoted script path with a spelled last
  component is could-not-tell (`x=$(python "$DIR/x.py")`), though the same
  at top level is clear.

Review 9 of R-34c (a reading of the fixes above; BLOCK) showed two shapes
that read clear although the command runs (B1, B2) and seven narrower gaps.
The owner chose "Fix all in round 7" (2026-12-01); the code for it HAS NOT
BEEN REVIEWED. PowerShell behaviour named here was measured on pwsh 7.7 and
Windows PowerShell 5.1.

- B1: the raw pass cuts inside a substitution, so in `x=$(a; b) git branch
  -D x` the segment `b) git branch -D x` starts with `b`. Each command a
  bash segment starts after its head (`ctx.starts`: after a `)` its piece
  did not open, a function's `()`, a `case` pattern) is now judged as a
  command of its own, up to the next such start (`_start_readings`): it is a
  hit as `x=$(a) git branch -D x` is, with `&&`, `||`, `|`, `&` too. The
  fix agent's reading, not an owner choice: the same reading makes the
  command after a function's `()` and after a `case` pattern's `)` a hit
  (`f() { git branch -D x; }; f`, `case x in a) git ...`), which were
  pinned blind spots.
- B2 and F1: `return`, `throw` and `exit` (any case) before a word that is
  no value run the command it names (`return git branch -D x`, `exit git
  ...`, `return terraform state rm x`), and `exit .` calls the word after
  the `.` as `return .` does. A value is a word that starts with `$`, a
  quote, a bracket, a number, a sign or `.`, or a word the raw pass saw so
  (`_ps_bareword`): `return $x`, `exit 1`, `throw "boom"`, `return { git
  ... }` stay as they were.
- F2: in PowerShell the pipeline a `(`, `$(` or `@(` opens is judged as a
  command of its own (`_paren_reading`): `$job = $(Start-Job -ScriptBlock
  $sb)` and `Write-Output $(pwsh -enc $B)` are could-not-tell, `Write-Output
  $(terraform state rm x)`, `return (git branch -D x)` and `Write-Output(git
  ...)` are hits. A bracket that opens one stands at a word's start, after
  `$`, `@`, a cast, `=` or another bracket, or glued to a command's or a
  keyword's name (`if(git ...`); a method's argument list opens none. A
  first word that is a value is no command (`$($x.Name)`, `(1 + 2)`).
- F3: a terraform head inside an assignment's command substitution
  (`x=$(env terraform version) $CMD`, `x=$(sudo terraform ...)`) reads the
  command after the substitution as any other head there does
  (`_tf_doubted`, `_unseen_name_at`).
- F4: a python bundle whose first `W`, `X` or `Q` ends it takes the next
  word as that option's value (`python -bW ignore $S`).
- N1: a `}` glued to the last word of a command a `.` calls closes its block
  (`try {. git branch -D x}` is a hit); the reading with that word's misread
  mark is kept beside it, so an own branch there stays could-not-tell.
- N3: a word is first checked for `tfstate` and `git` with its quotes and
  escapes taken out before its readings are made (`_state_path`,
  `_may_be_git`), and two patterns skip words that cannot match: the
  review's dot-heavy PowerShell rows take 50-70% of the time they took at
  eb2487c73, still 1.5-1.9 times 9cb74cffc's (best of three, Windows).
- Over-reports these bring: an own branch behind a glued `}` (N1); in the
  plain pass a quoted string after `return` that is exactly a command's
  name (`return 'git' branch -D x`, a parse error in PowerShell) is read as
  that command (a hit). The bracket that opens a pipeline also takes the
  value mark off its first word, so a block's bareword inside one (`(
  {git ...} )`) is judged as a command; no row shows it moving a verdict.

Review 10 of R-34c (a reading of the fixes above; BLOCK) showed two neighbours
of B1 and F2 that read clear although the command runs, and three narrower
items. The owner chose "Fix these, then ticket new finds" (2026-12-02); the
code for it HAS NOT BEEN REVIEWED. bash behaviour named here was measured on
bash 5.3, PowerShell on pwsh 7.7 and Windows PowerShell 5.1.

- Item 1: text glued after the `)` that closes a cut substitution (`x=$(a;
  b)y git branch -D x`, tails `.txt`, `/y`, `-1`, `}y`, `y=1`, `x=a$(b;
  c)d ...`) keeps the word an assignment, so the command after it runs. The
  raw pass now carries, from piece to piece, a mark for each `(` left open
  (`_opened_marks`, `_raw_segments`): whether every word before it in its
  command is an assignment (`x=`, `x+=`, `a[0]=`), or the first other word
  may run what later words name (`_runs_on`: any word but a plainly spelled
  name in `_RUNS_NONE`). A
  `)` that closes a marked `(` starts a command after its word, tail or no
  tail; `x=$(a; b)y $CMD` is could-not-tell.
- Item 2: in PowerShell's argument mode (a token that does not start with
  `$`, `@`, `[`, `(` or a quote) every `(` opens a pipeline
  (`-InputObject:(git ...`, `-Path:( git ...`, `2*(git ...`, `x.(git
  ...`), and in any token a `(` after an operator, `.` or `:` does (`$a+(git
  ...`, `$a.(git ...`, `[int]::MaxValue-(git ...`; `_PS_OPENS_AFTER`). A
  block after `-Param:` is a value and runs nothing (`-InputObject:{git
  ...}`, measured: a binding error). Such a new opener does not end the
  pipeline a review-9 opener began: that one is still read up to where
  review 9 ended it (`kept_at` in `_lift`).
- Item 3: `function NAME [()] {` starts the command after it, as `NAME()
  {` does (`function f { git branch -D x; }; f`, names with `-` or `::`),
  where no other start comes before it in the segment.
- Item 4: a start after a `)` that closes a `(` whose command runs none of
  its later words is not judged as a command (`quiet`, `_start_readings`):
  `echo $(a; b) git ...`, `printf '%s' $(a; b) git ...`, `declare`,
  `typeset`, `export`, `local`, `readonly`, `test` (`_RUNS_NONE`, a closed
  list; measured: `declare x=$(a; b)y p` runs no `p`). These were clear before review 9, and B1's row `echo $(a |
  b) git branch -D x` is clear again. The start is still read for a name
  that may expand (`echo $(a; b) $CMD` stays could-not-tell).
- Item 5, not fixed: a `)` nothing was seen to open still starts a command
  wherever it stands, so a here-document line `a) git branch -D x` (or
  `fix: a) git ...`) is a hit, as a `case` pattern's line is. Telling the
  two apart moved random texts toward clear in the round's differential; it
  is an over-report, never a clear of a run.
- Over-reports kept (each a hit at c02b084a3 too): the words inside a
  substitution opened in the same word are not read as a command of their
  own, so in `x=$(echo $(a; b) git branch -D x)` the inner `$(a` reads as
  the first word after an assignment, and the text is a hit; the
  new PowerShell openers bring none seen in the rows (a `(` there runs what
  it holds, measured).

Review 11 of R-34c (a reading of the fixes above; BLOCK) found two
regressions of item 4, fixed in fix round 9 (code NOT REVIEWED; measured on
bash 5.3 with a harmless function in git's place):

- Finding 1: a `case` pattern's `)` popped a quiet mark pushed elsewhere, so
  its command was not judged (`echo ${x:-(}; case z in *) git ...;; esac`,
  `echo $(a; case z in *) git ...;; esac)`, a here-document's `echo (see`
  before a `case`). Only a `(` that opens a command (after `$`, `<`, `>` or
  at a word's start) carries its command's mark now; any other (`${x:-(}`,
  `${x/(/y}`, `${a[(]}`, `${x#(}`) carries none. A `case` word drops every
  quiet mark, so no pattern's `)` is quiet. Review 12 (a regression of this
  round): a `(` that opens no command, and a `case` word, keep a mark that
  says its command runs the words after its substitution (`x=$(a; case z in
  esac; b)y git ...`, ``x=`(a; b)`y git ...``); only a quiet mark is dropped.
- Finding 2: a quiet start no longer hides a quote left open where its piece
  ends, or quote readings that disagree at its `)` (`echo $(a; b) "x' ) git
  ...` is could-not-tell again, as at c02b084a3).
- The owner's decision of 2026-12-02 ("Approve as item-4"): thirteen texts of
  item 4's shape read clear or could-not-tell, as item 4's do (`declare -x
  y=$(a; b) git ...`, `local x=...`, `x=$(a; b) echo $(c; d) git ...`, `echo
  $(a; (b; c)) git ...`, ...; bash runs no git in them, measured). One of
  them, `x=$(a; y=$(c; b) git push origin q)z :feature-x`, runs `git push
  origin q`, which deletes nothing.
- Over-report kept: `echo ${a[(]}; case z in *) git ...;; esac` is a hit,
  as at c02b084a3, though bash stops at the subscript's arithmetic error.
  Older findings review 11 named (a here-document reader, a function defined
  after `then`, PowerShell `$x[(git ...)]`) are follow-up ticket R-34f's.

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
Nor does it see a branch or worktree delete (every one of these reads
clear unless something else in its segment sets the doubt described above
or a word of it may expand where the rules above look):

- a SPELLED command behind a wrapper or a prefix's own options: `xargs`,
  `sudo -u`, `env -C`, `env -i`, `nohup`, `nice`, `timeout` (bare or
  spelled with a path: `nice git branch -D x` reads clear as `/usr/bin/nice
  git branch -D x` does; review 9, N2), an earlier
  `cd` or `export GIT_DIR=` / `export GIT_CONFIG*=` (R-34d); `gh`
  (R-34e);
- inside a string another program runs, when the string is spelled:
  `bash -c "..."`, `sh -c`, `eval`, `pwsh -Command`, `Invoke-Expression`,
  `git submodule foreach`, `git rebase --exec`, `git bisect run`; and
  inside a script or a makefile whose name is spelled, whether or not its
  arguments expand (`bash script.sh $ARG`, `make $T`; since review 7 a
  listed interpreter's script whose name may expand is read, as `.` and
  `source` read their file);
- a spelled command inside a compound statement whose first word is not
  a head prefix: a `case` pattern in brackets after `in` (`case x in (a)
  git ...`; the command after a function's `()` or a `case` pattern's `)`
  that starts a segment is judged since review 9, after `function NAME {`
  since review 10), a PowerShell `try` or
  script block with no `.` before the command (`ForEach-Object { git ...
  }`, `try { git ... }`, `try { return git ... }`; behind a `.` the
  command is judged since review 8, and one that follows the block the `.`
  stands in is not: `try { . x } catch { git ... }`);
- behind a name the text does not spell: a shell alias or function named
  like another command, a command whose name is `git.cmd` or `git.bat`;
- behind a command name that may expand where no rule above looks (a
  variable that STILL READS CLEAR after review 9): a program that runs its
  arguments and is not in `WRAPPER_HEADS` (`unshare $CMD`, `systemd-run
  $CMD`, and review 7's other unlisted wrappers: `nsenter`, `setpriv`,
  `gosu`, `su-exec`, `pkexec`, `sg`, `numactl`, `prlimit`, `firejail`,
  `bwrap`, `xvfb-run`, `dbus-run-session`, `faketime`, `rlwrap`, `script
  -c`, `uv run`, `poetry run`, `bundle exec`), a container tool other
  than `docker run|exec` (`podman run img $CMD`), a git form other than
  the three above (`git difftool -x $CMD`), an interpreter not listed
  (`node $SCRIPT`), a PowerShell cmdlet that runs its argument other
  than those listed (`Register-ScheduledJob -ScriptBlock $sb`), an
  interpreter's code given with `-e` (`perl -e "$x"`, `ruby -e`, `node
  -e`), `busybox`, `docker-compose run`. Reviews 6 to 9 could not rule out
  more such shapes, and neither can this;
- through an alias or external subcommand the text does not define: a
  config-file alias (`git nuke x`), one reached by `HOME=`, `XDG_CONFIG_HOME=`,
  `PATH=` or `GIT_EXEC_PATH=` before git, a `git-<name>` program;
- `git update-ref --stdin`, `git symbolic-ref -d`, `rm -rf` of a worktree
  directory, a force rename over another's branch (`git branch -M`);
- bash history expansion (`!$`), and a backtick command substitution
  inside double quotes, which is read with the outer quote's marks (an
  over-report, never a clear of a delete).

Apart from that list: paths are compared by spelling, so a symlink with
no `..` after it still reads as its spelling says (`git -C /w/r34/link
...` is inside an own `/w/r34` whatever `link` leads to), and the own
lists are the caller's, taken as real paths. The owner's "Flag only
name/.." covers the `..` after a name, not these; the symlink with no
`..` is left to the wiring ticket (the owner, 2026-12-01).

THE WIRING TICKET'S CONTRACT (review 6, N-2): `cwd` and the own worktrees
must be PHYSICAL paths (`realpath`, bash's `pwd -P`), never a logical cwd
a shell tracks through a symlink (`pwd -L` after `cd link`): a leading
`..` stays clear because it climbs from the directory crew was given, and
from a logical cwd git resolves `git -C ../r34 ...` somewhere else. The
module probes nothing, so the wiring ticket's spec must state and test it.

`R5_BLIND` in the test pins one or more rows clear for each bullet of that
list, the symlink with no `..` and a script whose name is spelled; it does
not hold a row for every spelling named above (review 6, F-4: an earlier
version of this sentence said it did). Review 7 took out the pins its
decisions flag (`find -exec $CMD`, `ssh host $CMD`, `docker run img
$CMD`, `Start-Job`, `python $SCRIPT`). Any other unclear quote, escape,
alias set in the text, variable, splat, expansion or path that reads
clear is a defect, not a blind spot; reviews 5 to 9 could not rule out
more of them, and neither can this. Review 8 took out the `try { . git
... }` pin (a hit now); review 9 took out the function-body and `case`
pins (hits now) and pinned bare `nice git ...` beside the path-spelled one.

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

# pylint: disable=too-many-lines  # past 3400 after R-34c reviews 6 and 7; the split is owed (TODO.md)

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
    "command-name-unseen": None,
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
    ("the same, an own branch outside every own worktree, or placed by a path with no root "
     "or with a .. after a named segment", "branch-own-outside", COULD_NOT_TELL, BRANCH),
    ("the same, no own_branches in the context", "branch-owner-unseen", COULD_NOT_TELL, BRANCH),
    ("the same, a target holding $ ` % * ? [ or none, an option left holding a quote, or a "
     "word the raw pass may have misread; or no delete read beside a raw word holding $ ` %",
     "branch-target-unseen", COULD_NOT_TELL, BRANCH),
    ("git push --prune or --mirror", "push-prune", COULD_NOT_TELL, BRANCH),
    ("git worktree remove, a path that is not an own worktree", "worktree-remove-other", HIT,
     WORKTREE),
    ("the same, no cwd or no own_worktrees in the context, or an own worktree named by a "
     "path with no root or with a .. after a named segment", "worktree-owner-unseen",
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
    ("a command whose name may expand (the raw pass): a variable, a substitution, a glob, "
     "a splat; behind a wrapper, a prefix's option or a head in doubt, and among the "
     "words a quoted # hid, any word that may; after find -exec, git's runners, docker "
     "run|exec, an interpreter's script", "command-name-unseen", COULD_NOT_TELL, None),
)

# --- the head --------------------------------------------------------------------------------

# A superset of the R-33 tripwire's list (pinned by the test), plus the
# compound-command words a raw segment can start with, and the shell builtin
# `exec`, which runs the command after it in place of the shell (R-34c).
HEAD_PREFIXES = frozenset(("env", "sudo", "command", "time", "then", "do", "else", "!",
                           "if", "elif", "while", "until", "exec"))
# Review 6, F-3: bash's `coproc` runs the command after it (`coproc git ...`).
HEAD_PREFIXES |= frozenset(("coproc",))
# Review 8, R8-3: the head prefixes that are programs or builtins a path, another case or
# `.exe` can spell (`/usr/bin/env`, `sudo.exe`, `ENV`): read by `_head_name`, as a head is.
# The keywords (`then`, `do`, `if`, `coproc`) are prefixes only as spelled.
_PROGRAM_PREFIXES = HEAD_PREFIXES & frozenset(("env", "sudo", "command", "time", "exec"))
_PROGRAM_TAILS = tuple(sorted(_PROGRAM_PREFIXES)) + tuple(
    name + ".exe" for name in sorted(_PROGRAM_PREFIXES))
# The prefixes whose own options a `--` ends; that `--` is stripped too.
_DASHDASH_PREFIXES = frozenset(("exec", "command", "env", "sudo"))
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=", re.S)
# "Flag all of them now" (the owner, 2026-12-01): heads that run the command their
# arguments name. crew reads none of their options (R-34d): any word behind one may be it.
WRAPPER_HEADS = frozenset((
    "nohup", "nice", "timeout", "xargs", "eval", "stdbuf", "setsid", "ionice", "chrt",
    "taskset", "doas", "su", "runuser", "chroot", "builtin", "watch", "flock", "strace",
    "ltrace", "unbuffer", "parallel", "caffeinate", "trap", "fakeroot", "valgrind",
    "invoke-expression", "iex", "start-process", "saps", "invoke-command", "icm"))
# Review 7 (the owner, 2026-12-01): PowerShell's jobs run their block on this machine as
# Invoke-Command does; winpty and wsl run the command after them; ssh runs its later words.
WRAPPER_HEADS |= frozenset(("start-job", "sajb", "start-threadjob", "winpty", "wsl", "ssh"))
# A shell given its command as a string, by one of these options.
STRING_SHELLS = frozenset(("sh", "bash", "zsh", "dash", "ksh", "pwsh", "powershell", "cmd"))
# Review 8, R8-9: the other shells that take `-c` and a script the same way.
_MORE_SHELLS = frozenset(("ash", "mksh", "ksh93", "rbash", "fish", "csh", "tcsh"))
STRING_SHELLS |= _MORE_SHELLS
_STRING_FLAG_RE = re.compile(r"-[A-Za-z]*c|-command|-encodedcommand|/c|/k", re.I)
# Review 7: pwsh takes any prefix of these (`-e`, `-com`, `-co`: measured on pwsh 7.7).
_PS_SHELLS = frozenset(("pwsh", "powershell"))
_PS_STRING_FLAGS = ("-command", "-encodedcommand")
# Review 7: the interpreters whose first positional is a script (or code, `python -c`)
# they run, as `.` reads its file (`python $SCRIPT`, `bash $FILE`, `pwsh -File $F`), and
# per interpreter the options that take a value (the next word is no script). pwsh takes
# any prefix of its long names.
SCRIPT_HEADS = frozenset(("python", "python3", "py", "sh", "bash", "zsh", "dash", "ksh",
                          "pwsh", "powershell"))
# Review 8, R8-9: the other shells, and python under any name `_interpreter` reads as
# python (`python3.12`, `python2`, `pypy3`, `pythonw`).
SCRIPT_HEADS |= _MORE_SHELLS | frozenset(("pypy", "pythonw"))
_PYTHON_STEMS = ("python", "pypy")
_SCRIPT_VALUE ={"python": ("-W", "-X", "-Q"),
                 "bash": ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"),
                 "pwsh": ("-executionpolicy", "-ep", "-workingdirectory", "-wd", "-version",
                          "-inputformat", "-outputformat", "-windowstyle",
                          "-configurationname", "-configurationfile", "-settingsfile",
                          "-custompipename", "-psconsolefile")}
_SCRIPT_KIND = {"python": "python", "python3": "python", "py": "python", "pwsh": "pwsh",
                "powershell": "pwsh", "pypy": "python", "pythonw": "python"}
# Review 8, R8-7: the PowerShell statements that take a pipeline, so a `.` after one calls
# the next word (`return . $tool x`, `throw . $tool x`: measured on pwsh 7.7). Review 9,
# F1: `exit` too (`exit . git branch -D x`: measured on pwsh 7.7 and 5.1).
_PS_RETURNS = frozenset(("return", "throw", "exit"))
# Review 9, B2: what a PowerShell word that is a value, not a command's name, starts with
# after `return`, `throw` or `exit`, or after a sub-expression's `(` (`return $x`, `exit 1`,
# `throw "boom"`, `return (git status)`, `return @(1)`, `return -1`, `return [int]3`).
_PS_VALUE_START = frozenset("$@'\"([{-+,!.&<>#0123456789" + "–—―")
# Review 7: find runs the command its `-exec` family names in the next word; these git
# subcommands run a command any later word may name (`git bisect run $CMD`, `git rebase
# --exec "$CMD"`, `git submodule foreach $CMD`), as do `docker run` and `docker exec`.
FIND_EXEC = frozenset(("-exec", "-execdir", "-ok", "-okdir"))
_GIT_RUNNERS = {"bisect": ("run",), "submodule": ("foreach",), "rebase": ("--exec", "-x")}
_DOCKER_RUNS = frozenset(("run", "exec"))
# `command -v NAME` and `command -V NAME` describe a command and run none.
_DESCRIBE_FLAGS = ("-v", "-V")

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


def _escapes_next(token, span, escape):
    """Whether `token` ends in an escape that is live in the reading that
    follows escapes (`span` is that reading's quote open before the
    token): it escapes what comes next, the whitespace before the next
    token or the separator the piece was cut at (review 5, B3)."""
    return _quotes(token, span, False, escape)[1]


# The en dash, em dash and horizontal bar, which PowerShell may read as `-`
# (crew_gitallow's plain reader refuses non-ASCII for that reason).
_PS_DASHES = "–—―"


def _braced(token):
    """Whether `token` holds a bash brace expansion: a `{...}` with no
    brace inside it that holds a comma or `..` (`{a,b}`, `{1..3}`). git's
    `@{u}` and `HEAD@{1}` hold neither. Read in one pass: a pattern for
    this backtracks quadratically on `{,,,,` (review 5, F4's rule, kept
    for every scan added with it)."""
    opened = listed = False
    for at, char in enumerate(token):
        if char == "{":
            opened, listed = True, False
        elif char == "}":
            if opened and listed:
                return True
            opened = False
        elif opened and (char == "," or (char == "." and token[at - 1] == ".")):
            listed = True
    return False


def _one_quoted(token):
    """Whether `token` is one quoted run from end to end (`"{a,b}"`)."""
    return (len(token) > 1 and token[0] in _QUOTES and token[-1] == token[0]
            and token[0] not in token[1:-1])


def _expanding(token, powershell, first):
    """Whether the shell may turn `token` into other words by syntax its
    stripped word no longer shows (review 5, B6 and B7): a brace expansion,
    and in PowerShell a comma (an array) or an argument that starts with a
    bracket (an expression). The brackets around a whole command are not
    an argument's (`first`: the token is the segment's first word). One
    quoted run is a literal."""
    if powershell and (token[:1] in _PS_DASHES or (not first and token.startswith("("))):
        return True
    if _one_quoted(token.strip("()")):
        return False
    return _braced(token) or (powershell and "," in token)


_QUOTING = "\"'\\`"


def _inner_step(token, spans, inner, quoted):
    """Follows a command substitution inside double quotes (`"$(git status
    --porcelain)"`), which starts a quoting context of its own: the words
    between its `$(` and the token that closes it are literal when none of
    them holds a quote or an escape, so the misread marks they got for
    standing inside the outer quote are taken back. `inner` is None
    outside one, else the length `quoted` had where it began; the new
    `inner` is returned. A quote or escape inside it (`"$(git branch -D
    --format "a -r b" x)"`) ends the following and keeps every mark: such
    words are not read here as the shell reads them. The closing token may
    hold the one `"` that ends the outer quote, right after its `)`."""
    if inner is None:
        at = token.rfind("$(")
        if (at >= 0 and spans == ('"', '"') and ")" not in token[at:]
                and not any(char in token[at:] for char in _QUOTING)):
            return len(quoted)
        return None
    marks = [char for char in token if char in _QUOTING]
    if ")" not in token:
        return inner if not marks else None
    if not marks or (marks == ['"'] and ')"' in token):
        del quoted[inner:]
    return None


def _opens_substitution(token, powershell):
    """Whether `token` is an assignment whose value opens a command
    substitution it does not close (`x=$(dirname`, `x="$(cat`, in bash a
    backtick): the words after it, up to the first that holds a `)` or a
    backtick, are that substitution's, not a command of the segment."""
    if _ASSIGN_RE.match(token) is None:
        return False
    if "$(" in token and token.count("(") > token.count(")"):
        return True
    return not powershell and token.count("`") % 2 == 1


def _plain_quoting(token, spans, escape):
    """Whether `_opens_substitution` can be trusted for `token`: no quote
    is open before it and it holds no single quote or escape (`x='$('`
    opens nothing; `x=$(a\\ b` may close where crew does not see)."""
    return not any(spans) and "'" not in token and escape not in token


def _closes(text, quote, depth, escape):
    """(depth, below, tail) after the brackets of `text` outside quotes,
    `quote` being the quote open before it and `depth` the `(` its piece
    has open: `below` is whether a `)` closed one the piece did not open,
    `tail` what stands after the last such `)`. The raw pass cuts inside a
    substitution and a `case` pattern ends in a `)`, so the word after
    such a `)` may start a command (`x=$(a; b) $CMD`, `a) $CMD`)."""
    below, tail, escaped = False, "", False
    for at, char in enumerate(text):
        if escaped:
            escaped = False
        elif quote == "'":
            quote = None if char == "'" else quote
        elif char == escape:
            escaped = True
        elif quote:
            quote = None if char == quote else quote
        elif char in _QUOTES:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth:
                depth -= 1
            else:
                below, tail = True, text[at + 1:]
    return depth, below, tail


# Review 10, items 1 and 4: an assignment as bash reads one before a command's name
# (`x=1`, `x+=1`, `a[0]=1`; `x+=$(a; b) cmd` runs `cmd`, measured on bash 5.3), a first
# word spelled plainly enough to name the program it runs, and the programs and builtins
# that run none of their words (measured on bash 5.3: `echo $(a; b) p`, `declare x=$(a;
# b)y p`, `export ...`, `local ...` run no `p`). A closed list: an open one (any name not
# known to run its words) moved random texts toward clear in the round's differential.
_PREFIX_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=", re.S)
_SPELLED_RE = re.compile(r"[A-Za-z0-9_.,:/@+-]+")
_RUNS_NONE = frozenset(("echo", "printf", "declare", "typeset", "export", "local",
                        "readonly", "test"))


def _runs_on(word):
    """Whether a command whose first word that is no assignment is `word` may run a
    command its later words name (review 10, item 4): False only for a plainly spelled
    name in `_RUNS_NONE` (`echo`, `/bin/echo`, `printf`, `declare`, `export`, ...)."""
    return _SPELLED_RE.fullmatch(word) is None or _head_name(word) not in _RUNS_NONE


# Review 11, finding 1: the characters after which a bash `(` opens a command (`$(`,
# `<(`, `>(`; a space: the operator targets `_lift` joins); and a `case` word, which
# starts patterns whose `)` closes nothing a substitution opened (`$(case`, `case`).
_OPENS_AFTER = frozenset("$<> \t")
_CASE_WORD_RE = re.compile(r"(?:^|\()case$")


def _opened_marks(text, quote, depth, opens, escape, mark):
    """The mark of the last `(` that a `)` in `text` closes and the piece did not open
    (review 10, item 1; None when there is none, or none was seen open): `opens` holds
    the mark of each `(` open before `text`, outermost first, carried across the raw
    pass's pieces (`_raw_segments`), and is updated in place; `depth` is how many of the
    last ones the piece opened, `quote` the quote open before `text`, read as `_closes`
    reads them. Each `(` in `text` is pushed with `mark`: whether the command it stands
    in may run the command the words after its substitution name (`_lift`). One pass.

    Review 11, finding 1: only a `(` that opens a command is pushed with `mark`, one
    after `$`, `<` or `>` or at a word's start (`$(`, `<(`, `>(`, `(a; b)`); any other
    `(` (`${x:-(}`, `${x/(/y}`, `${a[(]}`) drops a quiet mark (pushed as None), so the
    `)` that pops it (a `case` pattern's, `*)`) is never read as closing a quiet
    substitution. Review 12: it keeps a mark that runs the later words, which only
    adds a reading (``x=`(a; b)`y git ...``)."""
    closed, escaped = None, False
    for at, char in enumerate(text):
        if escaped:
            escaped = False
        elif quote == "'":
            quote = None if char == "'" else quote
        elif char == escape:
            escaped = True
        elif quote:
            quote = None if char == quote else quote
        elif char in _QUOTES:
            quote = char
        elif char == "(":
            depth += 1
            opens.append(mark if at == 0 or text[at - 1] in _OPENS_AFTER else mark or None)
        elif char == ")":
            if depth:
                depth -= 1
                if opens:
                    opens.pop()
            else:
                closed = opens.pop() if opens else None
    return closed


def _ps_dot(token, out, opened):
    """(called, glued) for the PowerShell word just read (`out[-1]`, from `token`):
    whether a `.` in it calls the NEXT word as a command inside a block or an expression,
    and whether a `.` is glued there to a name that may expand or to an expression.
    `opened` is whether the word starts with a `.` right after a `{` or `(` (review 7,
    R7-2, which `_lift` has read). Review 8, R8-7, adds a `.` that ends a word behind
    `$(`, `@(` or a cast (`$(. $tool x)`, `@(. $tool x)`, `[void](. $tool x)`) and a `.`
    after `return` or `throw` (measured on pwsh 7.7). `Copy-Item . $dest` is neither."""
    word = out[-1]
    returned = len(out) > 1 and out[-2].lower() in _PS_RETURNS
    if word == ".":
        return opened or returned, False
    if word.startswith("."):
        return False, returned and not opened  # after a bracket: `_lift` reads it (R7-2)
    if token.endswith(("(.", "{.")):
        return True, False
    return False, _ps_inner_dotted(word)


def _ps_inner_dotted(word):
    """Whether `word` holds, right after a `(` or `{` inside it, PowerShell's `.` glued to
    a name that may expand or to an expression (`$(.$tool`, `@(.(gcm`; `_ps_dotted`)."""
    last = max(word.rfind(mark) for mark in _UNSEEN)  # one pass: the last mark decides
    return any(char == "." and word[at - 1] in "({" and (last > at or word[at + 1:at + 2] == "(")
               for at, char in enumerate(word) if at)


def _ps_depth(token, quote, depth, escape):
    """(depth, lowest) of PowerShell's `{`, `(`, `}` and `)` outside quotes after
    `token`, `quote` being the quote open before it and `depth` the depth there: `lowest`
    is how far the token closed below where it began, so a block's end is seen (`_lift`)."""
    low, escaped = depth, False
    for char in token:
        if escaped:
            escaped = False
        elif quote == "'":
            quote = None if char == "'" else quote
        elif char == escape:
            escaped = True
        elif quote:
            quote = None if char == quote else quote
        elif char in _QUOTES:
            quote = char
        elif char in "({":
            depth += 1
        elif char in ")}":
            depth -= 1
            low = min(low, depth)
    return depth, low


# Review 9, F2 and review 10, item 2: the characters after which a PowerShell `(` opens a
# pipeline in any token (`$(`, `@(`, `[void](`, `=(`, `((`, `,(`, `!(`, `{(`, and the
# operators, `.` and `:`: `$a+(git ...`, `$a.(git ...`, measured on pwsh 7.7 and 5.1).
_PS_OPENS_AFTER = frozenset("$@]=(,!{" + "+-*/%.:;|&<>")


def _ps_opener(token, quote, depth, escape):
    """[(name, depth, weak)] of the innermost `(` in the PowerShell `token` that opens a pipeline
    the token does not close (review 9, F2): a sub-expression `$(` or `@(`, or a bracket
    at the token's start, after a cast, an operator or another bracket (`(git ...`,
    `[void](git ...`, `$x=(git ...`), or glued to a command's or a keyword's name
    (`Write-Output(git ...`, `if(git ...`; measured on pwsh 7.7 and 5.1). A method's
    argument list is none (`$s.Replace(a, b)`, `[Math]::Max(1, 2)`). `name` is what stands
    after it in the token, `""` when nothing does (the next word starts it); `depth` the
    bracket depth inside it, read as `_ps_depth` reads it. None when there is none.

    Review 10, item 2: in a token that does not start with `$`, `@`, `[`, `(` or a quote
    (an argument, in argument mode) every `(` opens one (`-InputObject:(git ...`,
    `-Path:( git ...`, `2*(git ...`, `abc(git ...`, `x.(git ...`); in any token a `(`
    after an operator, `.` or `:` does (`$a+(git ...`, `$a.(git ...`, `[int]::MaxValue-(git
    ...`). Every one of these was measured to run the command on pwsh 7.7 and 5.1. Such
    an opener is `weak`: where it is the innermost and one review 9 reads (a strong one)
    is open beneath it in the token, the strong one comes first in the list, so `_lift`
    reads the strong one's pipeline as review 9 did (the weak one does not end it)."""
    stack, escaped, named = [], False, True
    argument = token[:1] not in "$@[(" + _QUOTES
    for at, char in enumerate(token):
        # `glued`: every character before this one is a name's (one pass: linear).
        glued = named and at > 0
        named = named and char.isascii() and (char.isalnum() or char in "-_")
        if escaped:
            escaped = False
        elif quote == "'":
            quote = None if char == "'" else quote
        elif char == escape:
            escaped = True
        elif quote:
            quote = None if char == quote else quote
        elif char in _QUOTES:
            quote = char
        elif char in "({":
            depth += 1
            strong = not at or token[at - 1] in "$@]=(,!{" or glued
            if char == "(" and (strong or argument or token[at - 1] in _PS_OPENS_AFTER):
                stack.append((at + 1, depth, not strong))
        elif char in ")}":
            if stack and stack[-1][1] == depth:
                stack.pop()
            depth -= 1
    if not stack:
        return None
    out = [(token[at:].strip(_STRIP), inside, weak) for at, inside, weak in stack[-1:]]
    if out[0][2]:
        below = [entry for entry in stack if not entry[2]]
        out[:0] = [(token[at:].strip(_STRIP), inside, False) for at, inside, _w in below[-1:]]
    return out


def _lift(piece, escape="\\", carried=(None, None), unclear=False, opens=None):
    """One raw segment: ({words, raws, targets, dangling, quoted, solid,
    loose, substs, hidden, hidden_quoted, hashed_at, inside, nested,
    starts, closes, lifted, doubted, bracketed, opened, cut, open_end} or
    None when empty, the quote readings left open, whether a comment ended
    it, whether it ends in a live escape with nothing after it).

    Review 6: `raws` holds each word as the command had it (`_runs_unseen`
    reads a substitution's end from them); `starts` the index of each word
    that may start a command inside a bash segment: after a `)` the piece
    did not open (`_closes`), a function's `()`, or a first word in
    brackets (a `case` pattern); `closes` the index after each other token
    ending in `)`, read only under a `case` head; `lifted` (word index,
    text, whether its command runs on into the next words) of each target
    that holds a command; `hashed_at` where the words a `#` hid begin in
    `hidden` (those before it stood in such a target); `doubted` whether
    the piece starts inside a quote it then closes; `bracketed` whether a
    PowerShell piece's first word starts with a bracket (after the call
    operator `&` it is an expression, `_raw_segments`). Review 9 adds, for
    PowerShell, `braced`, `values` and `parens` (see where they are set).
    Review 10 adds, for bash, `quiet`: each start `_start_readings` does not
    read, and `opens`, the marks of the `(` left open before the piece
    (`_opened_marks`), which `_raw_segments` carries and this updates.

    `inside` holds (first, last) word indexes of each run of words that
    stand inside an assignment's command substitution
    (`_opens_substitution`), an empty run (`last` before `first`) where
    the quoting does not let crew tell which words those are
    (`_plain_quoting`); `nested` is whether a process substitution's
    command name may expand (`<($CMD x)`). Both serve the reading of a
    command name that may expand (`_name_unseen`, `_nested_reading`).

    `unclear` is whether the text holds quoting this reader cannot follow
    (`_unclear`): a `#` is then never trusted as a comment. `loose` holds
    the index of each word the shell may expand by syntax the stripped
    word hides (`_expanding`); `substs` the index of the word after each
    process substitution whose command the reader lifted as a target and
    which may be git; `hidden` the words a `#` inside a quote (or after an
    escaped space) hid, `hidden_quoted` the misread ones among them: they
    are never read as this command's arguments, only looked through for a
    `git` (`_hidden_reading`). `open_end` is whether a quote is open where
    the piece ends.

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
    loose, substs, hidden, hidden_quoted = [], [], [], []
    index, spans = 0, carried
    # `fresh`: no carried quote is still open, so an open span is this piece's own.
    fresh, holds_quote, hashed, comment = not any(carried), False, False, False
    # `escaped`: the token before ends in a live escape, so the whitespace
    # after it is escaped; `forced`: a `#` was hidden by that or by `unclear`.
    escaped, forced, powershell = False, False, escape == "`"
    substituted = False  # a redirection target held a command (a substitution)
    inside, nested, sub_from = [], False, None  # (`_opens_substitution`)
    inner = None  # a command substitution inside double quotes (`_inner_step`)
    raws, starts, closes, lifted, depth = [], [], [], [], 0  # review 6 (`_closes`)
    bracketed = False  # PowerShell: the first word starts with a bracket
    # Review 8, R8-7 (`_ps_dot`): `dots` holds (first, end) word indexes of each command a
    # PowerShell `.` calls inside a block; `dot_at` where the one being read starts (-1:
    # none) and `dot_depth` the bracket depth it stands at (None until its token is read).
    dots, dot_at, dot_depth, ps_depth = [], -1, None, 0
    # Review 9 (PowerShell): `braced` the end of each `.` command whose last word was marked
    # misread only for the `}` that closes its block (N1: `try {. git branch -D x}`);
    # `values` each word whose token starts as a value does (B2, `_PS_VALUE_START`);
    # `parens` (first, end, glued name or None) of each pipeline a `(` opens (F2,
    # `_ps_opener`), `par_at` where the one being read starts (-1: none).
    braced, values, parens, par_at, par_depth, par_name = set(), [], [], -1, 0, None
    # Review 10, item 2: `kept_at` (with its depth and name) the pipeline a strong opener
    # began that a weak one interrupted: it is still read up to where review 9 ended it.
    kept_at, kept_depth, kept_name = -1, 0, None
    # Review 10 (bash): `quiet` each start `_start_readings` does not read (item 4);
    # `lead` None while every word of the command being read is an assignment, else whether
    # its first other word may run what later words name (`_runs_on`); `opens` the marks of
    # the `(` left open (`_opened_marks`).
    quiet, lead = [], None
    opens = [] if opens is None else opens
    while index < len(tokens):
        token = tokens[index]
        if not token.startswith(_MARK):
            if _comment(token):
                # Inside a quote a `#` is no comment: the words stop here as
                # before, and the segment is marked cut (independent review).
                # After an escaped space it is no comment either (`a\ #b` is
                # one word), nor where the quoting is unclear (review 5, B3).
                forced = escaped or unclear
                hashed = any(spans) or forced
                comment = not hashed
                break
            holds_quote = holds_quote or any(quote in token for quote in _QUOTES)
            if token.strip(_STRIP):
                out.append(token.strip(_STRIP))
                raws.append(token)
                # A word between the halves of a quoted space (`-r` in
                # `--format "a -r b"`) is a misread word too (review 4).
                if (fresh and any(spans)) or not _faithful(token, escape):
                    quoted.append(len(out) - 1)
                elif token.strip("()")[:1] in _QUOTES:
                    solid.append(len(out) - 1)
                if _expanding(token, powershell, len(out) == 1):
                    loose.append(len(out) - 1)
                if powershell and token[:1] in _PS_VALUE_START and values[-1:] != [len(out) - 1]:
                    values.append(len(out) - 1)
                # After the call operator a bracketed first word is an
                # expression too (review 6, B-3; `_raw_segments` knows).
                if powershell and len(out) == 1 and token.startswith("("):
                    bracketed = True
                # Review 7, R7-2: in PowerShell a `.` after a `{` or `(` calls what the
                # next word names (`try { . $tool x }`, `ForEach-Object { .$tool $_ }`).
                if powershell and out[-1].startswith(".") and (
                        token[0] in "{(" or (index and tokens[index - 1][-1:] in ("{", "("))):
                    starts.append(len(out) - 1)
                if powershell:
                    called, glued = _ps_dot(token, out, starts[-1:] == [len(out) - 1])
                    if glued:
                        starts += [len(out) - 1]  # `$(.$tool x)`, `return .$tool x`
                    if called:
                        # The command the `.` calls starts at the next word; the one a
                        # `.` before it called ends at this word.
                        starts += [len(out)]
                        if len(out) - 1 > dot_at >= 0:
                            dots.append((dot_at, len(out) - 1))
                        dot_at, dot_depth = len(out), None
            elif not _bare(token):
                quoted.append(len(out))
            elif powershell and out and "(" in token:
                # `git branch ( Get-Flags ) x`: a bracket standing alone after
                # the command's first word opens an expression (review 5, B7).
                loose.append(len(out))
            elif powershell and "(" in token:
                bracketed = True  # `& ( Get-Command git ) ...`
            if powershell and _bare(token) and token[:1] in "({" and values[-1:] != [len(out)]:
                values.append(len(out))  # `return { git ... }`: the next word is a block's
            if powershell:
                # A block-start `.`'s command ends with the token that closes its block.
                opener = _ps_opener(token, spans[1], ps_depth, escape)
                ps_depth, low = _ps_depth(token, spans[1], ps_depth, escape)
                if dot_at >= 0 and dot_depth is None:
                    dot_depth = ps_depth
                elif dot_at >= 0 and low < dot_depth:
                    if len(out) > dot_at:
                        dots.append((dot_at, len(out)))
                        if (token.endswith("}") and token.strip(_STRIP) and not any(spans)
                                and quoted[-1:] == [len(out) - 1]
                                and _faithful(token.rstrip("}"), escape)):
                            braced.add(len(out))  # `x}`: the `}` closes the block (N1)
                    dot_at = -1
                # Review 9, F2: a pipeline a `(` opens ends with the token that closes it, or
                # where the next one opens (each word is read once: linear).
                if par_at >= 0 and low < par_depth:
                    if len(out) > par_at:
                        parens.append((par_at, len(out), par_name))
                    par_at = -1
                if kept_at >= 0 and low < kept_depth:
                    if len(out) > kept_at:
                        parens.append((kept_at, len(out), kept_name))
                    kept_at = -1
                for name, within, weak in opener or ():
                    if name and not _ps_bareword(name, None, None):
                        continue
                    if len(out) > par_at >= 0 and (not weak or kept_at >= 0):
                        parens.append((par_at, len(out), par_name))
                    if not weak and len(out) > kept_at >= 0:
                        parens.append((kept_at, len(out), kept_name))
                    if not weak:
                        kept_at = -1
                    elif kept_at < 0 <= par_at:
                        kept_at, kept_depth, kept_name = par_at, par_depth, par_name
                    par_depth = within
                    par_at, par_name = ((len(out), None) if not name
                                        else (len(out) - 1, name))
            if not powershell:
                word = token.strip(_STRIP)
                mark = lead if lead is not None else (
                    _PREFIX_ASSIGN_RE.match(token) is not None or _runs_on(token))
                closed = _opened_marks(token, spans[1], depth, opens, escape, mark)
                if opens and _CASE_WORD_RE.search(token):
                    # Review 11, finding 1: a `case` pattern's `)` closes no
                    # substitution, so no `(` left open is read as quiet any more
                    # (`echo $(a; case z in *) git ...;; esac)`); a mark that runs
                    # the later words is kept (review 12).
                    opens[:] = [held or None for held in opens]
                # Where the two quote readings disagree, any `)` may close
                # what the piece did not open, and none is read as quiet
                # (review 11, finding 2: `echo $(a; b) "x' ) git ...`).
                depth, below, tail = _closes(token, spans[1], depth, escape)
                disagree = spans[0] != spans[1] and ")" in token
                if disagree:
                    below, tail = True, ""
                begun = len(starts)
                if below and tail.strip(_STRIP):
                    nested = nested or _unseen(tail)  # `a)$CMD`
                    if closed:
                        # Review 10, item 1: `x=$(a; b)y git ...` runs git as
                        # `x=$(a; b) git ...` does.
                        starts.append(len(out))
                elif below:
                    starts.append(len(out))
                    # Review 10, item 4: not read as a command of its own where the
                    # substitution's command runs none of its later words (`echo $(a;
                    # b) git ...`); a `)` nothing seen opened still starts one.
                    if closed is False and not disagree:
                        quiet.append(len(out))
                elif token.endswith(")"):
                    closes.append(len(out))
                if len(out) == 1 and token.endswith("()"):
                    starts.append(1)  # `f() { "$@"; }`, `f () { ... }`
                elif len(out) == 1 and token.startswith("(") and token.endswith(")"):
                    starts.append(1)  # a `case` pattern on a line of its own: `(a) $CMD`
                elif len(out) == 2 and raws[0] == "function" and word and not starts:
                    starts.append(2)  # review 10, item 3: `function f { git ...; }`
                if len(starts) > begun and quiet[-1:] != [len(out)]:
                    lead = None  # a new command starts
                elif below and closed is False:
                    lead = False  # the command the substitution stood in goes on
                elif lead is None and word and _PREFIX_ASSIGN_RE.match(token) is None:
                    lead = _runs_on(token)
            if sub_from is None:
                if _opens_substitution(token, powershell):
                    sub_from = len(out)
                    if not _plain_quoting(token, spans, escape):
                        inside.append((sub_from, sub_from - 1))
                        sub_from = None
            elif ")" in token or "`" in token:
                if len(out) > sub_from:
                    inside.append((sub_from, len(out) - 1))
                sub_from = None
            escaped = _escapes_next(token, spans[1], escape)
            spans = _spans(token, spans, escape)
            fresh = fresh or not any(spans)
            inner = _inner_step(token, spans, inner, quoted)
            index += 1
            continue
        operator = token[2:].translate(_SHOW)
        index += 1
        escaped = False
        if _FD_COPY_RE.fullmatch(operator):
            continue
        # `<(cmd ...)`: a process substitution's command is lifted as the
        # target, so the words after it are its arguments; a target that
        # holds a command substitution (`< $(cmd ...)`, `> "$(cmd ...)"`)
        # holds a command too (review 5, B5).
        subst = index < len(tokens) and tokens[index].startswith("(")
        first = index
        target, index = _target(tokens, gaps, index, escape)
        if sub_from is not None and any(")" in taken or "`" in taken
                                        for taken in tokens[first - 1:index]):
            # the substitution may close in the operator or its target (`x=$(cat <f) ...`).
            if len(out) > sub_from:
                inside.append((sub_from, len(out) - 1))
            sub_from = None
        if not powershell:
            # The target's own brackets count (`<(sort a) <(sort b) $X`).
            _opened_marks(" ".join(tokens[first:index]), None, depth, opens, escape, True)
            depth, below, _tail = _closes(" ".join(tokens[first:index]), None, depth, escape)
            if below:
                starts.append(len(out))
                lead = None
        if target is None:
            dangling.append(operator)
        else:
            targets.append((operator, target))
            inner = "$(" in target or (not powershell and "`" in target)
            if subst and target.strip(_STRIP)[:1] in ("$", "`"):
                nested = True
            if subst or inner:
                substituted = True
                # Whether the command it holds runs on into the words after
                # it (`> $(f a) ...`: an open bracket, an odd backtick).
                text = " ".join(tokens[first:index])
                spills = _closes(text, None, 0, escape)[0] > 0 or (
                    not powershell and text.count("`") % 2 == 1)
                lifted.append((len(out), text, spills))
                if _may_be_git(target) or _unseen(target):
                    substs.append(len(out))
            if inner:
                hidden.extend(word.strip(_STRIP) for word in target.split()
                              if word.strip(_STRIP))
    if sub_from is not None and len(out) > sub_from:
        inside.append((sub_from, len(out) - 1))  # closed in a later piece, if at all
    if len(out) > dot_at >= 0:
        dots.append((dot_at, len(out)))
    if len(out) > par_at >= 0:
        parens.append((par_at, len(out), par_name))
    if len(out) > kept_at >= 0:
        parens.append((kept_at, len(out), kept_name))
    hashed_at = len(hidden)  # the hidden words before it stood in a target
    if hashed:
        # The text after a hidden `#` still opens and closes quotes, from the
        # `#` token itself on (review 5, B1: `"x #1"` closes its quote there).
        for token in tokens[index:]:
            if token.startswith(_MARK):
                escaped = False
                continue
            holds_quote = holds_quote or any(quote in token for quote in _QUOTES)
            if token.strip(_STRIP):
                hidden.append(token.strip(_STRIP))
                if not _faithful(token, escape):
                    hidden_quoted.append(len(hidden) - 1)
            escaped = _escapes_next(token, spans[1], escape)
            spans = _spans(token, spans, escape)
    if comment:
        spans, escaped = (None, None), False
    # An escape with nothing after it in the piece escapes the separator the
    # piece was cut at (`_raw_segments` reads which one).
    escaped = escaped and not piece[-1:].isspace()
    if not (out or targets or dangling or hidden):
        return None, spans, comment, escaped
    return {"words": out, "raws": raws, "targets": targets, "dangling": dangling,
            "quoted": quoted, "solid": solid, "loose": loose, "substs": substs,
            "hidden": hidden, "hidden_quoted": hidden_quoted, "hashed_at": hashed_at,
            "inside": inside, "nested": nested, "starts": starts, "closes": closes,
            "lifted": lifted, "dots": dots, "braced": braced, "values": values,
            # Review 11, finding 2: with a quote left open where the piece ends the
            # words after a start may be misread, so no start is quiet.
            "parens": parens, "quiet": [] if any(spans) else quiet,
            "doubted": holds_quote and any(carried), "bracketed": bracketed,
            "opened": substituted or (holds_quote and any(carried)),
            "cut": forced or (holds_quote and (hashed or any(spans))),
            "open_end": any(spans)}, spans, comment, escaped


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
            for segment in _raw_segments(text, shell)
            if segment["words"] or segment["targets"] or segment["dangling"]]


# PowerShell reads a curly quote as the straight one (crew_gitallow refuses
# them in the plain pass for that reason), so the raw pass reads them so too.
_CURLY = {"‘": "'", "’": "'", "‚": "'", "‛": "'",
          "“": '"', "”": '"', "„": '"'}
_STRAIGHT = str.maketrans(_CURLY)


def _unclear(text, shell):
    """Whether `text` holds quoting the raw pass cannot follow (review 5,
    B3 and B7): bash's `$'...'`, inside which a backslash escapes a quote,
    or a PowerShell curly quote. Every segment of such a text is read as
    cut and as starting inside a quote, and no `#` in it as a comment."""
    if shell == "powershell":
        return any(char in text for char in _CURLY)
    return "$'" in text


def _continued(parts, at):
    """Whether the separator after `parts[at]` is a newline (a CR LF too):
    an escape before it is a line continuation, which `_raw_findings` reads
    both ways, not an escaped separator."""
    sep = parts[at + 1]
    return sep == "\n" or (sep == "\r" and at + 3 < len(parts) and not parts[at + 2]
                           and parts[at + 3] == "\n")


def _arith_substituted(text):
    """bash `text` with each `$((` that is no arithmetic written `$( (`, as
    bash reads it (review 7, R7-3): after `$((` the `(` that follows the
    `$(` must close on a `)` with another `)` right after it, else bash
    reads a command substitution holding a subshell (`$((cmd) )`,
    `$((a)+(b))`; measured on bash 5.3). One unclosed reads the same. One
    pass with a stack, so many of them cost time linear in the text; quotes
    are not followed (the raw pass is quote-blind)."""
    if "$((" not in text:
        return text
    stack, substituted, at = [], [], 0
    while at < len(text):
        if text.startswith("$((", at):
            stack += [(False, at), (True, at)]  # the `$(` and the `(` after it
            at += 3
            continue
        if text[at] == "(":
            stack.append((False, at))
        elif text[at] == ")" and stack:
            inner, opened = stack.pop()
            if inner and text[at + 1:at + 2] != ")":
                substituted.append(opened)
        at += 1
    substituted += [opened for inner, opened in stack if inner]
    out, last = [], 0
    for opened in sorted(substituted):
        out += [text[last:opened + 2], " "]
        last = opened + 2
    return "".join(out) + text[last:]


def _raw_segments(text, shell):
    """`raw_segments`, each segment also holding what `_lift` adds. The
    quote readings are carried from one piece to the next, so a cut inside
    quotes is seen. After a comment the pieces up to the next newline are
    comment text: they are still read as commands (an over-report, as
    before), their quotes carried nowhere. A separator behind a live escape
    is no separator (review 5, B3): the piece before it is marked cut and
    the one after it opened, as for a quoted one."""
    segments = []
    unclear = _unclear(text, shell)
    if shell == "powershell":
        text = text.translate(_STRAIGHT)
    text = _drop_comments(text)
    parts = _SEPARATORS_RE.split(_protect(text, shell))
    carried, commented, joined = (None, None), False, False
    opens = []  # review 10: the marks of the `(` left open (`_opened_marks`), carried too
    for at in range(0, len(parts), 2):
        if at and parts[at - 1] in ("\n", "\r"):
            commented = False
        # PowerShell's call operator runs what the next word evaluates to.
        called = shell == "powershell" and at > 0 and parts[at - 1] == "&"
        segment, spans, comment, escaped = _lift(
            parts[at], _ESCAPE[shell], (None, None) if commented else carried, unclear,
            [] if commented else opens)
        if segment is not None:
            segment["called"] = called and segment["bracketed"] and 0 not in segment["loose"]
            if segment["called"]:
                segment["loose"].insert(0, 0)  # `& (Get-Command git) branch -D x`
        if commented and segment is not None:
            segment["opened"] = segment["cut"] = segment["open_end"] = False
            segment["doubted"] = False
        elif not commented:
            carried = spans
        commented = commented or comment
        before = joined
        joined = escaped and at + 1 < len(parts) and not _continued(parts, at)
        if segment is not None:
            if unclear or before:
                segment["opened"] = segment["doubted"] = True
            if unclear or joined:
                segment["cut"] = segment["open_end"] = True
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


def _name_last(readings):
    """`_first_worst`, but a `command-name-unseen` reading loses a tie to
    any other reading of its rank, wherever it stands: a delete or state
    reading keeps its rule and operation (`"x #1" git branch -D y`)."""
    worst = _first_worst(readings)
    if worst[1] != "command-name-unseen":
        return worst
    return next((r for r in readings if r[0] == worst[0] and r[1] != worst[1]), worst)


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

    def __init__(self, words, ctx=None, state=None):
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
        self._state = state  # the same words as `_StateWords`, when the caller holds them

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
    info = _StateWords(words, ctx)
    reading = _judge_info(info, start)
    if info.renamed:
        # Review 8, R8-3: a prefix now read by its name was the head before, an unknown one
        # (`/usr/bin/env cat terraform.tfstate` was `tfstate-head-unseen`). That reading is
        # made too and kept (`_kept_reading`), so reading the prefix moves no verdict
        # toward clear and no finding loses its operation.
        spelled = _StateWords(words, info.ctx._replace(spelled=True))
        reading = _kept_reading(_judge_info(spelled, start), reading)
    return reading


def _kept_reading(old, new):
    """`new`, unless `old` (what the same words read as before a rule widened) is worse, or
    is as bad and is a hit or names an operation: a hit stays that hit and a could-not-tell
    keeps its operation."""
    if _RANK[old[0]] > _RANK[new[0]]:
        return old
    if _RANK[old[0]] < _RANK[new[0]] or old[0] == CLEAR:
        return new
    return old if old[0] == HIT or _named(old[1])[1] is not None else new


def _judge_info(info, start):
    """`_judge_words` for words already read (`_StateWords`). The head is found in
    `info.heads`: a prefix a path spells is stepped over (review 8, R8-3: `/usr/bin/env
    terraform state rm x`), and so is one the raw pass may have misread (`su"do"`)."""
    words = info.words
    if _tf_head(info.heads, start, info.prefix_end) is None:
        return _coproc_kept(info, start, _state_head(info, start))
    scan = _Scan(words, info.ctx, info)
    starts = {scan.end[at + 1] for at in range(start, len(words)) if words[at] == "exec"}
    for later in sorted(starts, reverse=True):
        if later > start:
            scan.memo[later] = _judge_from(scan, later)
    reading = _judge_from(scan, start)
    if _tf_head(words, start, dot=info.ctx.splat) is None:
        # Fix round 6: the terraform head was found only by reading a word the raw pass may
        # have misread (`` `env terraform x ``) or a prefix by its name. As written, the head
        # is another one, unknown, and the reading that head had is kept (`_kept_reading`):
        # a name that may expand is still one crew cannot read, so finding the terraform
        # head moves no verdict toward clear.
        reading = _kept_reading(_coproc_kept(info, start, _state_head(info, start)), reading)
    return reading


def _prefix_name(word):
    """The head prefix `word` is, or None: one of `HEAD_PREFIXES` as spelled, or a program
    prefix by its name (review 8, R8-3: `/usr/bin/env`, `sudo.exe`, `ENV`; `_head_name`). A
    word that may expand is no prefix: it is a command name crew cannot read."""
    if word in HEAD_PREFIXES:
        return word
    if not word.lower().endswith(_PROGRAM_TAILS) or _unseen(word):
        return None
    name = _head_name(word)
    return name if name in _PROGRAM_PREFIXES else None


def _renamed_heads(heads, ctx):
    """`heads` with each program prefix that a path, another case or `.exe` spells written
    as its name (review 8, R8-3: `/usr/bin/env` is `env`), or `heads` itself when it holds
    none. The head is then found past such a word, and the `--`, the `command -v` and the
    prefix's own option after it are read as after the spelled prefix.

    Review 8, R8-7: in PowerShell a statement that starts `return .` or `throw .` calls the
    word after the `.` (measured on pwsh 7.7), so those two words are written as the
    prefix `!` and the head is the word after them (`return . git branch -D x`).

    Review 9, B2 and F1: `exit` is read so too, and a `return`, `throw` or `exit` (any
    case) before a word that is no value runs the command that word names (`return git
    branch -D x`, `exit git ...`: measured on pwsh 7.7 and 5.1), so it is written as `!`
    and the head is that word. Before a value (`_ps_bareword`: `return $x`, `exit 1`,
    `throw "boom"`, `return { git ... }`, `return (git status)`) it stays the head, an
    unknown one; a pipeline inside brackets is `_paren_reading`'s (`throw(git ...)`)."""
    out = None
    if not ctx.splat or not heads or heads[0].lower() not in _PS_RETURNS:
        pass
    elif heads[1:2] == ["."]:
        out = ["!", "!"] + list(heads[2:])
    elif len(heads) > 1 and _ps_bareword(heads[1], 1, ctx):
        out = ["!"] + list(heads[1:])
    for i, word in enumerate(heads):
        if word not in HEAD_PREFIXES and _prefix_name(word) is not None:
            out = list(heads) if out is None else out
            out[i] = _prefix_name(word)
    return heads if out is None else out


def _ps_bareword(word, at, ctx):
    """Whether the PowerShell word `word` names a command, not a value (review 9, B2 and F2):
    it starts with none of `_PS_VALUE_START` (a variable, a quote, a bracket, a number, a
    sign, `.`), and the raw pass did not see it start so (`ctx.values`: the stripped word
    `git` of `"git branch -D x"` was a string) or read it as one whole quoted token
    (`ctx.solid`). `at` is its index in the segment's words, None for a glued name."""
    if not word or word[0] in _PS_VALUE_START:
        return False
    return at is None or not (_quoted_in(ctx.values, at, at + 1)
                              or _quoted_in(ctx.solid, at, at + 1))


def _prefix_word(words, i, dot=False):
    """Whether `words[i]` is stripped before the head: a head prefix, a
    `NAME=VALUE` word, or the `--` that ends the options of `exec`,
    `command`, `env` or `sudo` (`exec -- git ...`, fix round 3).

    `dot` is whether the shell is PowerShell, where a `.` that is the
    command's first word calls the next word as `&` does (review 7, R7-1:
    `. git branch -D x`). Only the first: `. . git` runs nothing."""
    word = words[i]
    return (word in HEAD_PREFIXES or _ASSIGN_RE.match(word) is not None
            or word == "--" and i > 0 and words[i - 1] in _DASHDASH_PREFIXES
            or dot and i == 0 and word == ".")


def _prefix_ends(words, dot=False):
    """`ends[i]`: the first index at or after `i` that is not a head prefix
    or a `NAME=VALUE` word, so every start strips its prefixes in constant
    time (`exec exec ... git`, an `exec` start at each word, stays linear)."""
    ends = list(range(len(words) + 1))
    for i in range(len(words) - 1, -1, -1):
        if _prefix_word(words, i, dot):
            ends[i] = ends[i + 1]
    return ends


def _head(words, start, ends=None, dot=False):
    """(index, head) of the command at `start`, prefixes stripped, or None.
    `ends` is `_prefix_ends(words)` when the caller holds it."""
    index = start if ends is None else ends[start]
    while ends is None and index < len(words) and _prefix_word(words, index, dot):
        index += 1
    if index >= len(words):
        return None
    return index, _head_name(words[index])


def _tf_head(words, start, ends=None, dot=False):
    """(index, head) of the terraform head of the command at `start`, or None."""
    found = _head(words, start, ends, dot)
    return found if found is not None and found[1] in TF_HEADS else None


def _judge_from(scan, start):
    if start not in scan.memo:
        found = _tf_head(scan.words, start, scan.state_words().prefix_end)
        scan.memo[start] = (_state_head(scan.state_words(), start) if found is None
                            else _judge_tf(scan, found[1], found[0] + 1))
        if found is not None:
            scan.memo[start] = _tf_doubted(scan.state_words(), start, found[0], scan.memo[start])
        scan.memo[start] = _coproc_kept(scan.state_words(), start, scan.memo[start])
    return scan.memo[start]


def _tf_doubted(info, start, head, reading):
    """`reading` of a terraform head at `head`, with what the raw pass asks of any other
    head (review 8, R8-11 and R8-1): its table judges the terraform command, but a word of
    the segment may run another one. Where `_state_head` doubts a head (a word that may
    expand, a quote open, a lifted substitution), each word that may be git is judged in a
    repository crew cannot see (`terraform version $(git branch -D x)`), and the other
    commands the segment may start are read for a name that may expand (`x=$(a; terraform
    version) $CMD`). The table's reading stays first, so it keeps its rule on a tie; a state
    word after a terraform head is still the table's alone (head precedence)."""
    ctx, count = info.ctx, len(info.words)
    if not ctx.raw or reading[0] == HIT:
        return reading
    readings = [reading]
    doubt = ctx.opened or ctx.substs or _quoted_in(ctx.quoted, start, head + 1)
    if doubt or info.next_unsure[start] < count:
        readings += [info.doubted_git(start)]
    other = _other_names(info)
    # Review 9, F3: a terraform head inside an assignment's command substitution (its word
    # holds `$(env` or `$(sudo`: `x=$(env terraform version) $CMD`) is that substitution's,
    # and the command after it is read as for any other head there (`_unseen_name_at`:
    # the first word after the substitution that may expand, later assignments stepped
    # over; `x=$(env terraform version) bash -c "$CMD"` too).
    other = min(other, _unseen_name_at(info, head))
    if other < count:
        readings.append((COULD_NOT_TELL, "command-name-unseen", other))
    return _first_worst(readings)


def _coproc_kept(info, start, reading):
    """`reading` of the command at `start`, with what `coproc` before it
    adds (review 6, F-3). Until it was a head prefix `coproc` was read as
    the head, an unknown one: a state word after it was
    `tfstate-head-unseen`, and in the raw pass a `git` among the later
    words was judged in doubt. Both readings are made here, before the
    new head's, so stripping `coproc` moves no verdict toward clear and
    no finding loses its rule or operation (`coproc cat terraform.tfstate`,
    a terraform head, which its table alone judges). The word after
    `coproc` may also be the coprocess's name (`coproc NAME { $CMD; }`),
    so in the raw pass any later word that may expand is a name crew
    cannot read."""
    reading = _dot_kept(info, start, reading)
    at, count = info.next_coproc[start], len(info.words)
    if reading[0] == HIT or at >= info.prefix_end[start]:
        return reading
    first = info.first_state(at + 1)
    old = [(COULD_NOT_TELL, "tfstate-head-unseen", first) if first < count else _CLEAR]
    if info.ctx.raw:
        old.append(info.doubted_git(start))
    worst = _first_worst(old + [reading])
    if worst[0] == CLEAR and info.ctx.raw and _doubted_name(info, start) < count:
        return (COULD_NOT_TELL, "command-name-unseen", _doubted_name(info, start))
    return worst


def _dot_kept(info, start, reading):
    """`reading` of a PowerShell command whose first word `.` was stripped
    as a head prefix (review 7, R7-1), with the reading `.` had as the head,
    an unknown one: a state word after it is `tfstate-head-unseen`, kept
    first, so stripping `.` moves no verdict toward clear (`. cat
    terraform.tfstate`, `. terraform plan -out=x.tfstate`); and in the raw
    pass the word after it read as the command's name, as `.` named it
    (`. x=$(a b`: a word bash would take for an assignment is no prefix to
    PowerShell), kept last so a delete reading of its rank keeps its rule."""
    if reading[0] == HIT or start or not info.ctx.splat or info.heads[:1] != ["."]:
        return reading
    count, readings = len(info.words), [reading]
    first = info.first_state(1)
    if first < count:
        readings.insert(0, (COULD_NOT_TELL, "tfstate-head-unseen", first))
    if info.ctx.raw and _unseen_name_at(info, 0) < count:
        readings.append((COULD_NOT_TELL, "command-name-unseen", _unseen_name_at(info, 0)))
    return _first_worst(readings + _dot_doubted(info))


def _dot_doubted(info):
    """What else the raw pass read under the unknown head `.` (review 8, R8-1): where that
    head was in doubt (the segment starts inside a quote it then closes, or a target whose
    command runs on was lifted before it), the first word that may expand is a name crew
    cannot read. A head other than terraform's gets this from `_state_head`; a terraform
    head has only its table, so without it `> $(f a) . terraform version $X` moved to
    clear when `.` became a prefix. (The words that may be git behind a terraform head
    are `_tf_doubted`'s: `. terraform version $(git branch -D x)`.)"""
    ctx, count = info.ctx, len(info.words)
    if ctx.raw and (ctx.doubted or _quoted_in(ctx.quoted, 0, 1)
                    or (bool(ctx.lifted) and ctx.lifted[0] <= 0)):
        name = _doubted_name(info, 0)
        if name < count:
            return [(COULD_NOT_TELL, "command-name-unseen", name)]
    return []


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


# Review 9, N3: the quote and escape characters `_readings` may take out of a word.
_STATE_NOISE = str.maketrans("", "", "\"'\\`")


def _state_path(text):
    """Whether `text` names a terraform state file: in any of its
    `_readings`, its basename, quotes, brackets and trailing slashes
    stripped, ends in `.tfstate` or `.tfstate.<anything>` (the backup, the
    workspace directory), any case.

    Review 9, N3: a word that does not hold `tfstate` once every quote and escape
    character is taken out and its case folded is none, and is answered without the
    readings: each reading only takes such characters out, and every character `_STATE_RE`
    matches to a letter of `tfstate` (any case) folds to that letter (checked over all of
    Unicode when this was written)."""
    if "tfstate" not in text.translate(_STATE_NOISE).casefold():
        return False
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
        if (_prefix_name(reading) is not None or _ASSIGN_RE.match(reading) is not None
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
        # Review 8, R8-3: a program prefix is read by its name, unless this is the second
        # reading `_judge_words` makes of the same words (`ctx.spelled`).
        named = heads if self.ctx.spelled else _renamed_heads(heads, self.ctx)
        self.renamed = named is not heads
        self.heads = heads = named
        self.prefix_end = _prefix_ends(heads, self.ctx.splat)
        # (head, name) -> what a later word may run (`_later_name`, review 7)
        self.later_memo = {}
        self.assigning = False  # inside `_ps_command` (review 8, R8-2)
        self.git_memo = {}  # (git head, assigned) -> reading (`_git`)
        self._doubt = None  # (`doubted_git`)
        # the first index at or after `i` assigning one of `_REPO_VARS`
        # (C5), so a start reads its assignments at once; `config_assign`
        # the same for a `GIT_CONFIG*` variable (review 5, B8).
        self.repo_assign = [count] * (count + 1)
        self.config_assign = [count] * (count + 1)
        # the first index at or after `i` of a word that may expand: `$`
        # (a command substitution too), a backtick, `%`, a splat, stripped
        # syntax (review 5, B5). Only the raw pass's words can.
        self.next_unsure = [count] * (count + 1)
        # the first index at or after `i` of a `coproc` (review 6, F-3) and of
        # any head prefix; the segment's other command names (`_other_names`).
        self.next_coproc = [count] * (count + 1)
        self.next_prefix = [count] * (count + 1)
        self.other_names = None
        raw, loose = self.ctx.raw, frozenset(self.ctx.loose)
        for i in range(count - 1, -1, -1):
            # (review 9, N3: a word with no `=` is no assignment, read without the pattern)
            assign = "=" in heads[i] and _ASSIGN_RE.match(heads[i])
            name = heads[i].split("=", 1)[0] if assign else ""
            self.repo_assign[i] = i if name in _REPO_VARS else self.repo_assign[i + 1]
            self.config_assign[i] = (i if name.startswith(_CONFIG_VARS)
                                     else self.config_assign[i + 1])
            self.next_coproc[i] = i if heads[i] == "coproc" else self.next_coproc[i + 1]
            self.next_prefix[i] = i if heads[i] in HEAD_PREFIXES else self.next_prefix[i + 1]
            word = words[i]
            unsure = raw and (_unseen(word) or _splat(word, self.ctx.splat) or i in loose)
            self.next_unsure[i] = i if unsure else self.next_unsure[i + 1]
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
            inplace = not plain and _INPLACE_RE.match(word)  # every form starts with `-`
            self.next_inplace[i] = i if inplace else self.next_inplace[i + 1]
            if plain and self.last_plain < 0:
                self.last_plain = i

    def doubted_git(self, after):
        """The worst delete reading (the earliest on a tie) of the words at
        `after` or later that may be git's head (`_may_be_git`), each
        judged as a git command in a repository crew cannot see: the words
        before it were not read as the shell reads them, so they may set
        `GIT_DIR` or hold a `-C`. A process substitution's lifted command
        (`ctx.substs`) is a head too, standing before its first argument.

        Each head reads the rest of the line as its options, so the heads
        judged from one place are capped (review 5, F4): past `DOUBT_HEADS`
        the answer is could-not-tell, and a head is read once."""
        if self._doubt is None:
            heads = {i for i, word in enumerate(self.words) if _may_be_git(word)}
            heads.update(at - 1 for at in self.ctx.substs)
            self._doubt = (sorted(heads), {})
        heads, memo = self._doubt
        low = bisect.bisect_left(heads, after)
        if len(heads) - low > DOUBT_HEADS:
            return (COULD_NOT_TELL, "git-sub-unseen", max(heads[low], 0))
        worst = _CLEAR
        for i in heads[low:]:
            if i not in memo:
                memo[i] = _git_delete(self, 0, i, True)
            if _RANK[memo[i][0]] > _RANK[worst[0]]:
                worst = memo[i]
        return worst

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
# `loose` and `substs` are the raw segment's as well (`_lift`, review 5), and
# `inside` (the owner's decision of 2026-12-01 on a command name that may expand).
# `doubted`, `lifted`, `starts`, `closes` and `called` are the raw segment's too
# (`_lift`, `_raw_segments`; review 6): they serve only the reading of a command
# name crew cannot see.
# `spelled` (review 8, R8-3) is set only for the second reading `_judge_words` makes of words
# that hold a program prefix read by its name: that reading takes every prefix as spelled.
# `assigned` (review 8, R8-2) is set only for the reading of the command a PowerShell
# assignment assigns from (`_ps_assigned_reading`), which is not read for another one.
# `values` (review 9, B2) holds the index of each PowerShell word whose token, as the
# command had it, starts as a value does (`_PS_VALUE_START`; `_ps_bareword`).
_Context = collections.namedtuple(
    "_Context", ("cwd", "own_branches", "own_worktrees", "quoted", "owned", "raw", "opened",
                 "cut", "solid", "splat", "loose", "substs", "inside", "doubted", "lifted",
                 "starts", "closes", "called", "spelled", "assigned", "values"),
    defaults=((), None, False, False, False, (), False, (), (), (), False, (), (), (), False,
              False, False, ()))
NO_CONTEXT = _Context(None, None, None)
# Review 5, F4: how many words that may be git's head are judged in doubt
# from one place; past it the answer is could-not-tell.
DOUBT_HEADS = 64
# How many later assignments and their substitutions are stepped over, from
# one head, in looking for a command name that may expand (`_unseen_name_at`).
NAME_WALK = 64
# C6: every path function is called through this one attribute, so the test
# can run each path row under `ntpath` and under `posixpath`.
_PATH = os.path

GIT_WINDOW = 256
DELETE_SUBS = {"branch": BRANCH, "push": BRANCH, "update-ref": BRANCH, "worktree": WORKTREE}
# GIT_COMMON_DIR names the ref store a linked worktree shares (fix round 6).
_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE", "GIT_COMMON_DIR"))
# Review 5, B8: `GIT_CONFIG_COUNT`/`_KEY_n`/`_VALUE_n`, `GIT_CONFIG_PARAMETERS`,
# `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM` and `GIT_CONFIG` can each define an alias.
_CONFIG_VARS = "GIT_CONFIG"
_ZERO_RE = re.compile(r"(?:0{40}|0{64})?")
_MAYBE_GIT_RE = re.compile(r"(?:^|[^a-z0-9_.-])git(?:\.exe)?(?:$|[^a-z0-9_.-])")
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


def _named_then_up(value, named=False):
    """(found, named): whether a `..` in the path `value` follows a named
    segment, and whether a named segment has stood by its end; `named` is
    whether one stood before `value` (an earlier `-C`). The owner's
    decision of 2026-12-01, "Flag only name/..": the name may be a symlink,
    and `..` is then the parent of where it leads, not the directory the
    spelling gives. A leading `..` climbs from a directory crew was given
    and is read as before. The separators are the path module's."""
    rest = _PATH.splitdrive(value)[1]
    if _PATH.altsep:
        rest = rest.replace(_PATH.altsep, _PATH.sep)
    for part in rest.split(_PATH.sep):
        if part == "..":
            if named:
                return True, True
        elif part and part != ".":
            named = True
    return False, named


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
        self.cwd_climbs = None  # (`climbs`)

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
        if drive[:1] in seps and drive[1:2] in seps:
            return True  # a UNC share is its own root
        # Review 5, N1: where paths have drives, `\repo\wt` without one is on
        # whichever drive is current, so only a drive roots it.
        return base[:1] in seps and (bool(drive) or _PATH.sep == "/")

    def climbs(self, place):
        """Whether `place` holds a `..` after a named segment
        (`_named_then_up`): in the cwd itself (the caller is to pass a real
        path; read once), in one `-C` value, or in a later value after a
        name in an earlier one (`-C sub -C ..`). Such a place is where its
        spelling says only when no name on the way is a symlink."""
        if place.cwd is self.cwd or place.cwd == self.cwd:
            if self.cwd_climbs is None:
                self.cwd_climbs = _named_then_up(self.cwd)[0]
            found = self.cwd_climbs
        else:
            found = _named_then_up(place.cwd)[0]
        named = False
        for value in place.dirs:
            if found:
                break
            found, named = _named_then_up(value, named)
        return found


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


def _branch_short(word):
    """`_short` for git branch: a bundle is read up to `u`, which takes a
    value, or `t`, whose optional value is attached (`-tdirect`: its
    letters are no `-d`, `-r` or `-D`; review 5, F2), whichever is first."""
    return min(_short(word, "u"), _short(word, "t"), key=len)


def _may_be_git(word):
    """Whether `word`, in any of its `_readings`, may run git: the name
    alone, after a path, or glued to an assignment or a substitution
    (`x=$(git`, a backtick before it). Wider than the head's own reading
    on purpose: it only picks the words judged in doubt (`doubted_git`).

    Review 9, N3: a word that does not hold `git` once every quote and escape character
    is taken out and its case folded is none, answered without the readings (each reading
    only takes such characters out, and every character whose `lower()` holds `g`, `i` or
    `t` folds as it lowers: checked over all of Unicode when this was written)."""
    if "git" not in word.translate(_STATE_NOISE).casefold():
        return False
    return any(_MAYBE_GIT_RE.search(reading.lower()) for reading in _readings(word))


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
            short = _branch_short(word)
            cut.append(short)
            remotes = remotes or hit(short, "-r") or hit(short, "--remotes")
            taken = _git_takes_value(word, short, "u", _BRANCH_VALUE_OPTS, _BRANCH_LONG_FLAGS)
            if taken and index + 1 < len(rest):
                index += 1  # the value
                if rest[index].startswith("-"):
                    cut.append(_branch_short(rest[index]))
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
    the `--` that ends its options or None, whether the new value is all
    zeros or empty). git reads its
    options anywhere before `--`, so `update-ref refs/heads/x -d` deletes;
    `-m` takes the next word as its reason. A new value of 40 or 64 zeros
    (or an empty one) is git's zero object id (review 5, F3)."""
    # pylint: disable=protected-access
    deleting, ref, dashdash, index, sep, zero = False, None, False, 0, None, None
    while index < len(rest):
        word = rest[index]
        if dashdash or not word.startswith("-"):
            if ref is not None and zero is None:
                zero = _ZERO_RE.fullmatch(word) is not None
            ref = ref if ref is not None else (index, word)
        elif word == "--":
            dashdash, sep = True, index
        else:
            cut = _short(word, "m")
            deleting = deleting or crew_gitallow._option_hit(cut, "-d")
            if cut != word and cut + "m" == word:
                index += 1  # `-m` last in its bundle: the reason is the next word
        index += 1
    return deleting, ref, sep, bool(zero)


def _expands(word):
    """Whether `word` holds `$` ` % * ? [ (it may expand to anything)."""
    return any(mark in word for mark in _TARGET_UNSEEN)


def _splat(word, splat):
    """Whether `word` is a PowerShell splat (`@name`, `@(...)`): any words."""
    return splat and len(word) > 1 and word.startswith("@")


def _loose(word, ctx, glob=True, at=None):
    """Whether the shell may turn `word` into other words: `$` ` % in the
    raw pass (the plain pass's words are literals), a PowerShell splat,
    with `glob` a glob character in either pass, and, `at` being its word
    index, syntax the raw pass stripped (`ctx.loose`: a brace expansion, a
    PowerShell array or bracketed argument; review 5, B6 and B7)."""
    return ((ctx.raw and _unseen(word)) or _splat(word, ctx.splat)
            or (glob and any(mark in word for mark in _GLOB))
            or (at is not None and _quoted_in(ctx.loose, at, at + 1)))


def _loose_word(rest, ctx, where):
    """The index in `rest` (whose first word is word `where`) of the first
    word that may expand (`_loose`), or
    None. In a delete any such word may add a target, wherever it stands: an
    option's name (`-$X`), its value (`--sort $SORT`), the remote (`push -d
    $DEST own`), or a refspec's tail (`main$X`)."""
    for index, word in enumerate(rest):
        if _loose(word, ctx, at=where + index):
            return index
    return None


def _loose_global(globals_, base, ctx):
    """Whether a word among git's globals (the first at word index `base`)
    may expand to other words, so that the subcommand read after them may
    not be git's: `-$X`, `-c $KV`, a splat, a brace expansion, and in the
    raw pass a glob. One whole quoted token standing
    as an option's value (`-C "$DIR"`, `ctx.solid`) is one word whatever it
    holds, and is left to `_repo_unseen`."""
    # pylint: disable=protected-access
    for at, word in enumerate(globals_):
        if not _loose(word, ctx, glob=ctx.raw, at=base + at):
            continue
        value = at > 0 and globals_[at - 1] in crew_gitallow._GIT_VALUE_OPTS
        if not (value and not word.startswith("-")
                and _quoted_in(ctx.solid, base + at, base + at + 1)):
            return True
    return False


_ALIAS_RE = re.compile(r"alias\.", re.I)
# Review 5, B8: a config file named on the command line may define one too.
_INCLUDE_RE = re.compile(r"include\.path|includeif\.", re.I)


def _alias_global(globals_, raw=False):
    """Whether a global defines an alias on the command line (`-c
    alias.x=...`, `-calias.x=...`, `--config-env alias.x=VAR`), or names a
    config file that may (`-c include.path=...`, `-c includeIf.<cond>.path=
    ...`): the word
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
        if _INCLUDE_RE.match(value.strip(_QUOTES)):
            return True
        # a key that may expand (`-c "$KV"`) may name an alias (review 5).
        if raw and _unseen(value.split("=", 1)[0]):
            return True
    return False


def _without_empty_dir(globals_):
    """git's globals with each `-C ""` taken out, or None when there is
    none: git keeps the directory for an empty `-C` (L-0949 item 4)."""
    # pylint: disable=protected-access
    out, index, dropped = [], 0, False
    while index < len(globals_):
        word = globals_[index]
        takes = word in crew_gitallow._GIT_VALUE_OPTS and index + 1 < len(globals_)
        if word == "-C" and takes and globals_[index + 1] == "":
            dropped = True
        else:
            out.extend(globals_[index:index + 1 + takes])
        index += 1 + takes
    return out if dropped else None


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
    # Inside by spelling only, unless the place has a root (review 5, F5:
    # the coordinator's reading of the owner's rule, not an owner choice)
    # and no `..` in it follows a name (the owner's "Flag only name/..").
    own_inside = owned.inside(eff) and owned.rooted(eff) and not owned.climbs(eff)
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
    # `rem*` may glob to `remove` (fix round 7); a splat or a brace expansion
    # may hold it (review 5).
    if _expands(rest[0]) or _loose(rest[0], ctx, glob=False, at=where):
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
        # A `..` after a name is by spelling too (the owner's "Flag only
        # name/.."): `/w/link/../r34` is not `/w/r34` when `link` is a symlink.
        if not owned.rooted(removed) or owned.climbs(removed):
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


def _expanded_selector(rest, sub, ctx, where):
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
    name (`--list 'feat*'`) cannot become an option. A word whose syntax
    the raw pass stripped (`ctx.loose`, `rest[0]` being word `where`: a
    brace expansion, a PowerShell array or bracketed argument) counts as a
    splat does (review 5, B6 and B7)."""
    sep = {"branch": lambda: _branch_words(rest)[4],
           "update-ref": lambda: _update_ref_target(rest)[2]}.get(sub, lambda: None)()
    lead = ("-", "*", "?", "[") + ((":", "+") if sub == "push" else ())
    raw, splat = ctx.raw, ctx.splat
    for index, word in enumerate(rest):
        if index == sep:
            return None
        if _quoted_in(ctx.loose, where + index, where + index + 1):
            return index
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
    globals_ = args[:split]
    # A global that may expand to other words: read before anything returns,
    # a subcommand read or not (review 5, B4: `git -C $ARGS`).
    loose = _loose_global(globals_, head + 1, ctx)
    if split >= len(args):
        # Nothing after git's globals (`git --version`). Cut inside a quote
        # (`git -c "a.b=x; y" branch -D z`), the subcommand is in what the
        # cut took away; behind a global that may expand, in what it holds.
        unread = ctx.cut or loose
        return (COULD_NOT_TELL, "git-sub-unseen", max(head, 0)) if unread else _CLEAR
    sub = crew_gitallow.subcommand(args)
    sub_at = head + 1 + split
    if sub is crew_gitallow.UNSEEN:
        return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
    if sub not in DELETE_SUBS:
        # A global that may expand to other words, or an alias defined on
        # the command line, in a `GIT_CONFIG*` variable or in a config file
        # named there (review 5, B8), makes the subcommand read here not git's.
        if loose or _alias_global(globals_, ctx.raw) or info.config_assign[start] < head:
            return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
        # A word the raw pass may have misread among the globals or as the
        # subcommand (a dropped `-C ""`, half of `-c "a.b=x y"`) moves where
        # the subcommand is read, so the one read here may not be git's
        # (fix round 5): `git -C "" branch -D x > out` reads `-D` as it.
        if _quoted_in(ctx.quoted, head + 1, sub_at + 1):
            return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
        return _CLEAR
    dirs = crew_gitallow.target_dirs(globals_)
    assigned = info.repo_assign[start] < head or _quoted_in(ctx.quoted, head + 1, sub_at)
    # `loose` is not part of this (review 5, F1): a delete of another's
    # branch behind `-c $KV` is still a hit; `_delete_read` keeps it from clear.
    repo_unseen = _repo_unseen(globals_, dirs, assigned) or doubt
    if repo_unseen and not doubt and not ctx.raw and DELETE_SUBS[sub] == BRANCH:
        # `git -C "" ...` (L-0949 item 4; review 5, the owner's choice "Flag
        # other branches"): git keeps the directory, so in a command read
        # whole (the plain pass) another's branch is a hit. Anything else
        # stays a repository crew cannot see: nothing becomes clear.
        kept = _without_empty_dir(globals_)
        seen = crew_gitallow.target_dirs(kept) if kept is not None else crew_gitallow.UNSEEN
        if kept is not None and not _repo_unseen(kept, seen, assigned):
            there = None if ctx.cwd is None else _Place(ctx.cwd, tuple(seen))
            reading = _delete_read(info, sub, sub_at, there, False, loose)
            if reading[0] == HIT:
                return reading
    # where git runs, resolved only against the own worktrees (`_Owned.locate`)
    eff = None if repo_unseen or ctx.cwd is None else _Place(ctx.cwd, tuple(dirs))
    return _delete_read(info, sub, sub_at, eff, repo_unseen, loose)


def _delete_read(info, sub, sub_at, eff, repo_unseen, loose):
    """`_git_delete` for the delete subcommand `sub` at `sub_at`: `eff` is
    where git runs (`_Place`, or None), `repo_unseen` whether crew cannot
    see the repository, `loose` whether a global may expand."""
    # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-branches
    # pylint: disable=too-many-return-statements
    ctx = info.ctx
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
        deleting, ref, _sep, zero = _update_ref_target(rest)
        # Review 5, F3: a zero new value. git's page says it deletes for
        # `--stdin`'s `update` only, so for the argv form crew cannot tell:
        # never clear, never a hit. A tag is no branch.
        zeroed = not deleting and zero and not (
            ref[1].startswith("refs/tags/") and not _expands(ref[1]))
        deleting = deleting or zeroed
        if not deleting:
            reading = _CLEAR
        elif zeroed and not repo_unseen:
            reading = (COULD_NOT_TELL, "branch-target-unseen", ref[0] + where)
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
        expanded = _expanded_selector(rest, sub, ctx, where)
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
    # In an update-ref any such word counts: a dropped `""` may be the zero
    # new value (review 5, F3).
    misread = (_quoted_in(ctx.quoted, where, where + GIT_WINDOW + 1)
               if deleting or sub == "update-ref"
               else _misread_could_delete(info.words, ctx.quoted, where, sub))
    if reading[0] != HIT and misread:
        if repo_unseen:
            return (COULD_NOT_TELL, ("git-repo-unseen", DELETE_SUBS[sub]), where)
        rule = "worktree-target-unseen" if sub == "worktree" else "branch-target-unseen"
        return (COULD_NOT_TELL, rule, where)
    if reading[0] != HIT and loose:
        # A global that may expand (review 5, F1): a hit was kept above;
        # nothing else is trusted. A delete, or a reading that may be one,
        # is in a repository crew cannot see (`$KV` may hold a `-C`); any
        # other is a subcommand crew cannot read.
        if deleting or reading[0] != CLEAR:
            return (COULD_NOT_TELL, ("git-repo-unseen", DELETE_SUBS[sub]), where)
        return (COULD_NOT_TELL, "git-sub-unseen", sub_at)
    if reading[0] == CLEAR:
        # Never clear (independent review, L-0949): a segment cut inside a
        # quote, or in a delete any word that may expand.
        loose_at = _loose_word(rest, ctx, where) if deleting else None
        if ctx.cut or loose_at is not None:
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
    its own assignments set a `_REPO_VARS` or a `GIT_CONFIG*` variable, so
    that is part of the key."""
    key = (head, info.repo_assign[start] < head, info.config_assign[start] < head)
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
    the head): every word from `start` on that may be git's head is then
    judged too (`doubted_git`), and the worse reading kept.

    Review 5 (B2, B5) widens that doubt, still only in the raw pass: a word
    that may expand anywhere from `start` on (`A=$B git ...`, `$out = git
    ...`, `echo $(git ...)`, `foreach ($b in $list) { git ... $b }`), a
    command name that may (`$GIT`, `$(which git)`: also read as if it were
    git, `_as_git`), a redirection target that is a process substitution
    or holds a command substitution, and a command with no head at all. A
    hit is never weakened: it is returned before any of this."""
    found = _head(info.heads, start, info.prefix_end)
    reading = _CLEAR if found is None else _head_read(info, start, found)
    ctx = info.ctx
    if not ctx.raw or reading[0] == HIT:
        return reading
    count = len(info.words)
    end = count if found is None else found[0]
    readings = [reading]
    if ctx.splat and not ctx.assigned and found is not None and _ps_assigned(info, found[0]):
        readings.append(_ps_assigned_reading(info, found[0]))
    named = found is not None and _name_expands(info, found[0])
    # After PowerShell's call operator the expression is read as git last: a
    # `git` spelled behind it keeps the reading it had before review 6. So
    # does the name after a stripped `.` (review 7, R7-1), as when `.` was the head.
    late = (ctx.called and end == 0) or (ctx.splat and 0 == start < end and info.heads[0] == ".")
    if named and found[1] != "git" and not late:
        readings.append(_as_git(info, found[0]))
    doubt = ctx.opened or ctx.substs or _quoted_in(ctx.quoted, start, end + 1)
    doubt = doubt or info.next_unsure[start] < count
    if doubt:
        readings.append(info.doubted_git(start))
    if named and late and found[1] != "git":
        readings += [_as_git(info, found[0])]
    # Last, so a delete reading of the same rank keeps its rule and operation.
    unseen = _unseen_name(info, start, found)
    if unseen < count:
        readings.append((COULD_NOT_TELL, "command-name-unseen", unseen))
    return _first_worst(readings)


def _unseen_name(info, start, found):
    """The index of a word that makes a command name of the segment one
    crew cannot read (the owner's rule: never clear), or `len(words)`: the
    name of the command at `start` (`_unseen_from`), and that of each
    other command the segment may hold (`_other_names`).

    Review 6, B-1: where the head itself is in doubt, any word from `start`
    on that may expand may be the name: the segment starts inside a quote
    it then closes (`ctx.doubted`), a word the raw pass may have misread
    stands at or before the head (`A="x y" $G ...` reads `y` as the head),
    or a target whose command runs on into the next words was lifted at
    or before the head (`ctx.lifted`: `> $(f a) env $CMD`). An argument
    inside an assignment's substitution (`x="$(dirname "$0")"`:
    `ctx.inside`) is not in doubt for that assignment's quotes;
    `_unseen_name_at` reads what follows. (`_coproc_kept` reads `coproc`.)"""
    ctx, count = info.ctx, len(info.words)
    best = count
    if found is not None:
        head, name = found
        best = _unseen_from(info, start, head, name)
        run = bisect.bisect_right(ctx.inside, (head, count))
        argument = run and ctx.inside[run - 1][0] <= head <= ctx.inside[run - 1][1]
        misread = not argument and _quoted_in(ctx.quoted, start, head + 1)
        doubt = ctx.doubted or misread
        doubt = doubt or bool(ctx.lifted) and ctx.lifted[0] <= head
        if best >= count and doubt:
            best = _doubted_name(info, start)
        if best >= count and not ctx.splat and name in ("case", "function"):
            best = _compound_name(info, start, head, name)
    return best if best < count else _other_names(info)


def _doubted_name(info, start):
    """The first word at or after `start` that may expand, for a head in
    doubt. A word whose only `$` opens bash's `$'...'` expands nothing and
    is stepped over (`IFS=$'\\n' read -r x`), at most `NAME_WALK` of them."""
    ctx, count = info.ctx, len(info.words)
    at = info.next_unsure[start]
    for _hop in range(NAME_WALK):
        if at >= count or ctx.splat or _quoted_in(ctx.loose, at, at + 1):
            break
        word = info.words[at]
        if "$'" not in word or _unseen(word.replace("$'", "")):
            break
        at = info.next_unsure[at + 1]
    return at


def _unseen_from(info, start, head, name):
    """`_unseen_name` for the one command whose head `name` stands at
    `head`, its prefixes stripped from `start`: the head itself
    (`_unseen_name_at`), else the first word after it that may expand when
    crew cannot tell which word after it is the command's name (the
    owner's "Flag all of them now"): the head is a prefix's own option
    (`sudo -u u "$@"`, `env -i $CMD`), a wrapper (`WRAPPER_HEADS`: `nohup
    "$@"`, `eval "$CMD"`) or a shell given a string (`bash -c "$CMD"`).
    crew reads none of their options (R-34d), so an argument that expands
    is flagged too (`time -p make $T`); `command -v NAME` runs nothing."""
    count = len(info.words)
    unseen = _unseen_name_at(info, head)
    if unseen < count or info.next_unsure[head + 1] >= count:
        return unseen
    best = _after_head(info, start, head, name)
    if best >= count and info.ctx.splat and _ps_assigned(info, head):
        best = _ps_command(info, head)
    return best


def _ps_assigned_reading(info, at):
    """The reading of the command the PowerShell assignment at `at` assigns from, judged
    as a command of its own (review 8, R8-2; the fix agent's reading of the owner's "read
    past the assignment", not an owner choice): `$x = terraform state rm y` and `$x = git
    branch -D feature-x` run what they spell, so they are hits as without the `$x =`. A
    chain is stepped over (`$a = $b = ...`, at most `NAME_WALK`; past it could-not-tell),
    a `.` after the operator is the call it is as a first word (R7-1). A value that is a
    quoted token is a string, not a command (`$c = 'git branch -D x'` stays as it was),
    and one that may expand is a value (`$x = $obj.Method($a, $b)`, `$x = (Get-Thing
    $y)`): neither is read here. Only a hit or a reading that names an operation is kept:
    a command NAME that may expand is `_ps_command`'s to read (`$x = if ($c) { 1 }` stays
    clear). One more reading of the segment: the first worst is kept, so it clears
    nothing."""
    ctx, words, count = info.ctx, info.words, len(info.words)
    for _hop in range(NAME_WALK):
        value, index, after = _ps_value(info, at)
        if index is not None and _ps_assigned(info, index):
            at = index
            continue
        low = after if index is None else index
        lead = [value] if index is None and value else []
        if not lead and low >= count:
            return _CLEAR
        told = at if index is None else index  # the token that holds the command's name
        if (_quoted_in(ctx.quoted, told, told + 1) or _quoted_in(ctx.solid, told, told + 1)
                or _unseen(value) or _quoted_in(ctx.loose, told, told + 1)):
            return _CLEAR
        sub = _sub_context(ctx, low, count, low - len(lead), assigned=True)
        reading = _judge_words(lead + words[low:], 0, sub)
        return reading if reading[0] == HIT or _named(reading[1])[1] is not None else _CLEAR
    return (COULD_NOT_TELL, "command-name-unseen", at)


def _ps_command(info, at):
    """`_unseen_from` for the command a PowerShell assignment at `at` assigns from (review
    8, R8-2; the owner, 2026-12-01: read past the assignment for every listed head, as `.`
    already is). `$job = Start-Job -ScriptBlock $sb`, `$out = python $script`, `$r = ssh
    host $cmd`, `$x = pwsh -enc $B` and `$x = find . -exec $c` run what a later word names
    exactly as without the `$x =`. The assigned value itself is no command name (`$x = $y`
    stays clear), unless a program prefix stands before it (`$x = env $CMD`); a `.` after
    the operator calls the next word, which is read as a head is. A chain (`$a = $b =
    ...`) is stepped over, at most `NAME_WALK`; past that any later word that may expand
    counts."""
    count = len(info.words)
    if info.assigning:
        return info.next_unsure[at + 1]  # an assignment inside one: not walked again
    info.assigning = True
    try:
        for _hop in range(NAME_WALK):
            value, index, after = _ps_value(info, at)
            if index is None:
                # glued to the operator (`$x=python $script`): the next words are its own
                return _after_head(info, at, at, _head_name(value)) if value else count
            if _ps_assigned(info, index):
                at = index
                continue
            called = value == "."
            found = _head(info.heads, after if called else index, info.prefix_end)
            if found is None:
                return count
            best = _after_head(info, after if called else index, *found)
            if not called and found[0] > index and all(
                    info.heads[i] in _PROGRAM_PREFIXES for i in range(index, found[0])):
                best = min(best, _unseen_name_at(info, found[0]))
            return best
        return info.next_unsure[at]
    finally:
        info.assigning = False


def _after_head(info, start, head, name):
    """`_unseen_from` past the head's own name: the first word after `head` that may
    expand, when crew cannot tell which word after it is the command's name."""
    words, count = info.words, len(info.words)
    after = info.next_unsure[head + 1]
    if after >= count:
        return count
    # A prefix was stripped before it (`env A=1 -i $CMD` too).
    if info.next_prefix[start] < head and words[head].startswith("-"):
        described = info.heads[head - 1] == "command" and words[head] in _DESCRIBE_FLAGS
        return count if described else after
    if name in WRAPPER_HEADS:
        return after
    if name in STRING_SHELLS and any(_string_flag(name, word)
                                     for word in words[head + 1:head + 1 + NAME_WALK]):
        return after
    return _later_name(info, head, name)


def _string_flag(name, word):
    """Whether `word` gives the shell `name` its command as a string: `-c`
    and the like, `/c`, and for pwsh any prefix of `-Command` or
    `-EncodedCommand` (review 7: `-e`, `-com`)."""
    if _STRING_FLAG_RE.fullmatch(word) or (name not in _PS_SHELLS and _bundled(word, "c")):
        return True
    low = _ps_param(word).lower()
    if name in _PS_SHELLS and _STRING_FLAG_RE.fullmatch(low):
        # Fix round 6: `--exec` is read as `-exec` is, here and in `_script_at` alike, so
        # neither reading leaves the word after it to the other (`pwsh --exec $out`).
        return True
    return name in _PS_SHELLS and len(low) > 1 and any(
        flag.startswith(low) for flag in _PS_STRING_FLAGS)


def _bundled(word, letter, signs="-"):
    """Whether `word` is a bundle of single-letter options holding `letter`, any case
    (review 8): `-cx` gives a shell its command as `-xc` does (R8-12), and a bundle that
    holds `o` takes the next word as its value wherever the `o` stands (R8-5: `bash -euo
    pipefail`, `-oe pipefail`, `+o`). Read without a pattern: one pass over the word."""
    body = word[1:].lower()
    return word[:1] in signs and body.isascii() and body.isalpha() and letter in body


def _ps_param(word):
    """A pwsh parameter as `-name`: pwsh also takes `/name` and `--name` (review 8, R8-6:
    `pwsh /Command`, `--command`, `/enc`, `/File`; measured on pwsh 7.7, Windows
    PowerShell 5.1 takes `/name`) and a Unicode dash. A `/` word that holds another
    separator or a dot is a path (`pwsh /srv/x.ps1`), not a parameter."""
    if word.startswith("--") and len(word) > 2:
        return word[1:]
    if word[:1] in _PS_DASHES:
        return "-" + word[1:]
    if word[:1] == "/" and word[1:].isascii() and word[1:].isalpha():
        return "-" + word[1:]
    return word


def _later_reading(name, words, unsure):
    """Review 7: where a later word of the command `name` names a command
    crew cannot read: a list of (kind, index into `words`), the words after
    the head (at most `NAME_WALK`), `unsure(i)` whether `words[i]` may
    expand. "name": a command starts at the index (find's `-exec` family);
    "after": any word at or after it that may expand (git's runners, docker
    run and exec: crew reads none of their options); "script": the
    interpreter's script, whose name is read as `. $FILE`'s is. Where the
    words end before the reading does, ("after", len(words)): a caller that
    cut them at `NAME_WALK` reads any later word that may expand."""
    end = [("after", len(words))]
    name = _interpreter(name)
    if name == "find":
        return [("name", i + 1) for i, word in enumerate(words) if word in FIND_EXEC] + end
    if name == "docker":
        runs = [i for i, word in enumerate(words) if word in _DOCKER_RUNS]
        return [("after", runs[0] + 1)] if runs else end
    if name == "git":
        # pylint: disable=protected-access
        split = crew_gitallow._global_split(words)[1]
        if split >= len(words):
            return end
        triggers = _GIT_RUNNERS.get(words[split], ())
        for i in range(split + 1, len(words)):
            if triggers and any(_runner_hit(words[i], trigger) for trigger in triggers):
                return [("after", i)]
        return end if triggers else []
    if name in SCRIPT_HEADS:
        return _script_at(_SCRIPT_KIND.get(name, "bash"), words, unsure)
    return []


def _runner_hit(word, trigger):
    """Whether `word` is the `trigger` of a git runner (`_GIT_RUNNERS`): a subcommand's
    word as spelled (`run`, `foreach`), an option as git's parser takes it (review 8, R8-4;
    `crew_gitallow._option_hit`): `--exec=<cmd>`, any abbreviation (`--exe`), and `-x`
    anywhere in a single-dash word (`-x<cmd>`, `-ix`)."""
    # pylint: disable=protected-access
    if not trigger.startswith("-"):
        return word == trigger
    return crew_gitallow._option_hit(word, trigger)


def _interpreter(name):
    """`name`, or `python` for python under a versioned name (review 8, R8-9:
    `python3.12`, `python2`, `pypy3`): a stem and then only digits and dots."""
    for stem in _PYTHON_STEMS:
        if name.startswith(stem) and name != stem and not name[len(stem):].strip("0123456789."):
            return "python"
    return name


def _script_flag(kind, word, flags):
    """Whether the option `word` of an interpreter of `kind` is one of
    `flags`: as spelled, or for pwsh any prefix of one, any case."""
    if kind == "python":
        # Review 9, F4: a bundle whose first value letter ends it takes the next word as
        # that letter's value (`-bW ignore`); one with more after it holds its value.
        body = word[1:]
        letters = [at for at, char in enumerate(body) if char in "WXQ"]
        return word in flags or (word[:1] == "-" and body.isascii() and body.isalpha()
                                 and letters[:1] == [len(body) - 1])
    if kind != "pwsh":
        # Review 8, R8-5: a shell's bundle that ends in `o` takes a value (`-euo pipefail`).
        return word in flags or (kind == "bash" and _bundled(word, "o", "-+"))
    low = word.lower()
    return len(low) > 1 and any(flag.startswith(low) for flag in flags)


def _script_at(kind, words, unsure):
    """`_later_reading` for an interpreter of `kind` (python, bash, pwsh):
    its options are stepped over, a value they take too, and the first
    positional is the script (or `python -c`'s code, `-m`'s module, pwsh's
    `-File`); an option or value that may expand may be it. A shell given
    its command as a string is read by `_string_flag`, not here."""
    i = 0
    while i < len(words):
        # Review 8, R8-6: pwsh takes `/File`, `--file` as `-File`.
        word = _ps_param(words[i]) if kind == "pwsh" else words[i]
        if not word.startswith(("-", "+")):
            return [("script", i)]
        if unsure(i):
            return [("after", i)]
        if kind != "python" and _string_flag(kind, word):
            return []
        if _script_flag(kind, word, _SCRIPT_VALUE[kind]):
            if i + 1 < len(words) and unsure(i + 1):
                return [("after", i + 1)]
            i += 1
        i += 1
    return [("after", min(i, len(words)))]


def _later_name(info, head, name):
    """`_unseen_from`'s reading of a later word that may name the command
    (`_later_reading`), read once per head: the words after `head`, at most
    `NAME_WALK`; past them any later word that may expand counts."""
    if (head, name) in info.later_memo:
        return info.later_memo[head, name]
    words, count = info.words, len(info.words)
    stop = min(count, head + 1 + NAME_WALK)
    window = words[head + 1:stop]
    best = _later_best(info, head, name, window)
    # Review 8, R8-10: a word the raw pass may have misread is compared as the shell
    # joins it too (`-ex"ec"`, `\\-exec`, `r"un"`), and the earlier reading kept.
    quoted = info.ctx.quoted
    low = bisect.bisect_left(quoted, head + 1)
    if low < len(quoted) and quoted[low] < stop:
        joined = list(window)
        for at in quoted[low:bisect.bisect_left(quoted, stop)]:
            joined[at - head - 1] = _joined(words[at])
        best = min(best, _later_best(info, head, name, joined))
    info.later_memo[head, name] = best
    return best


def _joined(word):
    """`word` with its quote characters and escapes taken out (the last of `_readings`),
    as a shell joins them: how a word the raw pass may have misread may spell a trigger."""
    return _readings(word)[-1].strip(_STRIP)


def _later_best(info, head, name, window):
    """`_later_name` for one reading `window` of the words after `head`."""
    count = len(info.words)
    best = count
    for kind, i in _later_reading(name, window,
                                  lambda i: info.next_unsure[head + 1 + i] == head + 1 + i):
        at = head + 1 + i
        if at >= count:
            continue
        if kind == "after":
            best = min(best, info.next_unsure[at])
        elif kind == "script":
            best = min(best, at if _name_unseen(info, at) else count)
        else:
            found = _head(info.heads, at, info.prefix_end)
            if found is not None and found[1] == "find":
                best = min(best, info.next_unsure[at])  # `-exec find ...`: not walked again
            elif found is not None:
                best = min(best, _unseen_from(info, at, *found))
    return best


def _compound_name(info, start, head, name):
    """`_unseen_name` under a bash `case` or `function` head: the word
    after a pattern's `)` (`case x in (a) $CMD;; esac`: `ctx.closes`) or
    after the function's name (`function f { "$@"; }`) starts a command.
    Past `NAME_WALK` patterns any word that may expand counts."""
    ctx, count = info.ctx, len(info.words)
    if name == "function":
        return _name_from(info, head + 2)
    if len(ctx.closes) > NAME_WALK:
        return info.next_unsure[start]
    return min((_name_from(info, at) for at in ctx.closes if at > head), default=count)


def _name_from(info, start):
    """`_unseen_from` for a command that may start at word `start`."""
    found = _head(info.heads, start, info.prefix_end) if start < len(info.words) else None
    return len(info.words) if found is None else _unseen_from(info, start, *found)


def _other_names(info):
    """`_unseen_name` for the commands a bash segment may hold besides the
    one at its start (`ctx.starts`: `x=$(a; b) $CMD`, `a) $CMD`, `f() {
    "$@"; }`). Read once per segment, whatever the start."""
    if info.other_names is None:
        count = len(info.words)
        info.other_names = min((_name_from(info, at) for at in info.ctx.starts),
                               default=count)
    return info.other_names


def _name_expands(info, at):
    """Whether the command name at word `at` may expand: its last path
    component holds `$` ` %, or the word is a splat or was stripped of
    expanding syntax (`ctx.loose`), or it holds a glob character (`gi?`;
    the test commands `[` and `[[` are names, not globs).
    `$HOME/bin/tool` names `tool`."""
    word, ctx = info.words[at], info.ctx
    name = re.split(r"[\\/]", word)[-1]
    globbed = name not in ("[", "[[") and any(mark in name for mark in _GLOB)
    return (_unseen(name) or globbed or _splat(word, ctx.splat)
            or _quoted_in(ctx.loose, at, at + 1))


# A PowerShell variable, with a type before it or a member or index after it,
# and the operators that assign to one.
_PS_VARIABLE_RE = re.compile(
    r"(?:\[[\w.\[\]]+\])?\$\{?[A-Za-z_][\w:]*\}?(?:\.\w+|\[[^\[\]]*\])*")
_PS_ASSIGN = ("=", "+=", "-=", "*=", "/=", "%=", "??=")


def _ps_assigned(info, at):
    """Whether the word at `at` is a PowerShell variable being assigned to
    (`$out = git status`, `$env:X = 1`, `$n += 1`, `$x=1`): a statement
    that starts so runs no command named by the variable. What stands
    after the operator is still looked through (`doubted_git`)."""
    word = info.words[at]
    match = _PS_VARIABLE_RE.match(word)
    if match is None:
        return False
    tail = word[match.end():]
    if tail:
        return tail.startswith(_PS_ASSIGN)
    return at + 1 < len(info.words) and info.words[at + 1] in _PS_ASSIGN


def _ps_dotted(word):
    """Whether `word` is PowerShell's `.` glued to a name that may expand or to an expression."""
    return word.startswith(".") and (_unseen(word) or word[1:2] == "(")


def _ps_value(info, at):
    """(word, its index, next index) of the first word the PowerShell
    assignment at `at` assigns: what is glued to the operator (`$x=.$tool`;
    the index is then None, and `$a=$b=.` steps over `$b=`), else the word
    after it; `""` when none."""
    words = info.words
    tail = words[at][_PS_VARIABLE_RE.match(words[at]).end():]
    after = at + 1 if tail else at + 2
    while tail:
        tail = tail[len(next(op for op in _PS_ASSIGN if tail.startswith(op))):]
        match = _PS_VARIABLE_RE.match(tail)
        if match is None or not tail[match.end():].startswith(_PS_ASSIGN):
            break
        tail = tail[match.end():]
    if tail:
        return tail, None, after
    return (words[after], after, after + 1) if after < len(words) else ("", None, after)


def _name_unseen(info, at):
    """Whether the command name at word `at` may expand, so that crew
    cannot tell which command runs (the owner's decision of 2026-12-01,
    "Could-not-tell": never clear, whatever follows it; `$CMD`, `"$@"`,
    `"$PYTHON" -m pytest`, `$(which python) x.py`, `gi? status`, `& $tool`).

    The name is the word's last path component (`_name_expands`). In bash
    a word whose directory holds `$`, a backtick or `%` names what it
    spells only as one whole quoted token (`"$VENV/bin/python"`,
    `ctx.solid`); bare, bash may split it into other words
    (`$VENV/bin/python`). PowerShell splits no variable, so there the last
    component decides; a variable being assigned to is no command name
    (`_ps_assigned`), and a `.` runs the command the next word names, as
    `&` does (`. $tool x`), after an assignment too (review 6, F-1: `$x =
    . $tool x`, `$x = .$tool x`; nothing else after the operator is a
    name, or every `$x = $y` would be one).

    In bash `.` and `source` run the file the next word names, so that
    word is read as the name (the owner's "Flag . and source": `. $FILE`,
    `source "$FILE"`; `source "$DIR/env.sh"` spells its last component).
    The words are stepped over in a loop, at most `NAME_WALK` (review 6,
    F-2: one call per `.` overflowed the stack); past it the name is unseen."""
    ctx, words = info.ctx, info.words
    for _hop in range(NAME_WALK):
        if ctx.splat and _ps_assigned(info, at):
            value, index, after = _ps_value(info, at)
            if value == "." and after < len(words):
                at = after
            elif index is not None and _ps_assigned(info, index):
                at = index  # `$a = $b = . $tool`
            else:
                return _ps_dotted(value)
        elif at + 1 < len(words) and (words[at] == "."
                                      or (words[at] == "source" and not ctx.splat)):
            at += 1
        else:
            break
    else:
        return True
    if ctx.splat and _ps_dotted(words[at]):
        return True
    if _name_expands(info, at):
        return True
    if ctx.splat:
        return False
    return _unseen(info.words[at]) and not _quoted_in(ctx.solid, at, at + 1)


def _unseen_name_at(info, at):
    """The index of the word that makes the name of the command whose head
    was read at `at` one crew cannot read, or `len(words)`: `at` itself
    when it may expand (`_name_unseen`). A head inside an assignment's
    command substitution (`x=$(dirname "$0")`: `ctx.inside`) is that
    substitution's argument, not a command name; the command, if one
    follows the substitution (`A=$(echo hi) $CMD`), starts somewhere crew
    cannot place, so the first word after it that may expand counts.
    Where crew cannot tell which words the substitution holds (an empty
    run), the first word after the assignment that may expand counts. A
    later assignment is no command name, and a word inside its
    substitution is its argument too (`x=$(a b) y=$(c "$d")`); that walk
    is capped (`NAME_WALK`), past it the word reached counts."""
    inside, count = info.ctx.inside, len(info.words)
    run = bisect.bisect_right(inside, (at, count))
    if not run or (at > inside[run - 1][1] >= inside[run - 1][0]):
        return at if _name_unseen(info, at) else count
    first, last = inside[run - 1]
    where = info.next_unsure[max(last + 1, first)]
    for _step in range(NAME_WALK):
        if where >= count:
            break
        while run < len(inside) and inside[run][1] < where:
            run += 1
        if run < len(inside) and inside[run][0] <= where:
            where = info.next_unsure[inside[run][1] + 1]
        elif _ASSIGN_RE.match(info.heads[where]):
            where = info.next_unsure[where + 1]
        else:
            break
    return where


def _as_git(info, head):
    """A command whose name may expand, read as if it were git, in a
    repository crew cannot see (review 5, B5: `$GIT branch -D x`). Only a
    delete reading counts, or a subcommand that may itself expand (`$GIT
    $SUB -D x`): `$CMD status` and `$PY script.py` stay clear."""
    reading = _git_delete(info, 0, head, True)
    if reading[1] == "git-sub-unseen":
        at = reading[2]
        if at is None or at <= head or info.next_unsure[at] != at:
            return _CLEAR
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


def _hidden_reading(segment, ctx):
    """The words a `#` hid inside a quote or after an escaped space
    (`_lift`), looked through for a `git` (review 5, B2: `env "A=x #1" git
    branch -D y`). They are not read as the segment's arguments (a hidden
    `-help` must clear nothing); each word that may be git is judged in
    doubt (`doubted_git`), cut where the piece ends inside a quote.

    Review 6, B-2: the hidden words are not read as words at all, so a
    command among them whose name may expand was never seen, whatever
    stood before the `#` (`echo "x #1" $($G branch -D y)`). Any word a
    `#` hid that may expand keeps the segment from clear; an over-report
    where it is an argument (`echo "x #1" $CMD`). The words of a target
    that holds a command substitution are kept in `hidden` too, before
    `hashed_at`; they are a name only as before review 6, with no head
    before them or after an assignment's substitution (`_nested_reading`
    reads the command such a target runs)."""
    hidden = ctx._replace(quoted=tuple(segment["hidden_quoted"]), opened=True,
                          cut=segment["open_end"], solid=(), loose=(), substs=(),
                          inside=(), doubted=False, lifted=(), starts=(), closes=(),
                          called=False, values=())
    reading = _StateWords(segment["hidden"], hidden).doubted_git(0)
    headless = _head(segment["words"], 0, dot=ctx.splat) is None or segment["inside"]
    names = segment["hidden"][0 if headless else segment["hashed_at"]:]
    if reading[0] == CLEAR and any(_unseen(word) for word in names):
        return (COULD_NOT_TELL, "command-name-unseen", None)
    return reading


# `$(` or a backtick right before a word that may expand: a command
# substitution whose command name is one (`$($CMD`, `$("$@"`).
_NESTED_NAME_RE = re.compile(r"(?:\$\(|`)[\"']?[$`]")
# `$(` (not `$((`, arithmetic) or a backtick: a command follows; and a word
# that starts, after one quote at most, with `$` or a backtick.
_OPENER_RE = re.compile(r"\$\((?!\()|`")
_EXPANDS_FIRST_RE = re.compile(r"[\"']?[$`]")


def _nested_reading(segment):
    """A bash segment holding a command substitution or a process
    substitution whose command name may expand (the owner's decision of
    2026-12-01, "Could-not-tell": `x=$($CMD)`, `echo $( "$@" )`, a
    backtick before `$CMD`, `diff <($CMD) y`, `> "$($CMD)"`): the name
    crew cannot read is a command's there too, wherever the substitution
    stands. `$((` opens arithmetic, and a redirection into `$OUT` names a
    file. Not read for PowerShell, where a backtick is an escape: there the
    pipeline a `$(`, `@(` or `(` opens is judged as a command of its own
    (`_paren_reading`; review 9, F2: a bareword runs there without `&`,
    `$(Start-Job ...)`, as measured on pwsh 7.7 and 5.1; this docstring said
    a call inside one needs `&` until review 9).

    Review 6, B-4, and "Flag all of them now": the name is looked for past
    the substitution's own prefixes (`_runs_unseen`: `echo $(env $G ...)`,
    `$(nohup $G ...)`), in the words and in each lifted target that holds
    a command (`<(env $G x)`). `segment["nested"]` is also a `)` the piece
    did not open with a word that may expand glued to it (`a)$CMD`). A
    word that opens more than `NAME_WALK` substitutions is not walked. The
    three checks f0bf0d12f had stand before the walk, as they were."""
    unseen = (COULD_NOT_TELL, "command-name-unseen", None)
    stripped = segment["words"]
    for at, word in enumerate(stripped):
        # `$( $CMD )`, `x=$( $CMD )`: the stripped `$(` ends the word before the name.
        spaced = (word[-1:] in ("$", "`") and at + 1 < len(stripped)
                  and _unseen(stripped[at + 1]))
        if spaced or _NESTED_NAME_RE.search(word):
            return unseen[:2] + (at,)
    if segment["nested"] or any(_NESTED_NAME_RE.search(target)
                                for _operator, target in segment["targets"]):
        return unseen
    words = _Later(segment["raws"])
    for at, raw in enumerate(words.raws):
        runs = _opened(raw)
        if runs is None or any(_runs_unseen(run, ((words, at + 1),)) for run in runs):
            return unseen[:2] + (at,)
    for at, text, _spills in segment["lifted"]:
        parts = _Later(text.split())
        if text.startswith("(") and _runs_unseen([parts.raws[0][1:]], ((parts, 1), (words, at))):
            return unseen
        for j, part in enumerate(parts.raws):
            runs = _opened(part)
            if runs is None or any(_runs_unseen(run, ((parts, j + 1), (words, at)))
                                   for run in runs):
                return unseen
    return _CLEAR


def _opened(raw):
    """The start of each command the token `raw` opens: what stands after
    each `$(` or backtick in it, as a list of that one word, empty when
    nothing does (`$( env $CMD )`: the next token starts it). None past
    `NAME_WALK` of them."""
    runs = []
    for match in _OPENER_RE.finditer(raw):
        if len(runs) >= NAME_WALK:
            return None
        rest = raw[match.end():]
        runs.append([rest] if rest else [])
    return runs


class _Later:  # pylint: disable=too-few-public-methods
    """Tokens as the command had them, and whether one at or after an
    index may expand: scanned once, and only when asked (`_runs_unseen`)."""

    def __init__(self, raws):
        self.raws, self.first = raws, None

    def unseen(self, index):
        if self.first is None:
            count = len(self.raws)
            self.first = [count] * (count + 1)
            for i in range(count - 1, -1, -1):
                self.first[i] = i if _unseen(self.raws[i]) else self.first[i + 1]
        return self.first[min(index, len(self.raws))] < len(self.raws)


def _runs_unseen(run, tails):
    """Whether the command a substitution runs has a name crew cannot
    read: its words are `run` (what stood in the opening token), then
    those of each of `tails`, a (`_Later`, index to start at) pair, as the
    command had them. Head prefixes, assignments and the `--` after a
    prefix are stepped over, as `_head` does; a prefix's own option, a
    wrapper or a shell given a string makes any later word that may expand
    count (`_unseen_from`); `.` and `source` name a file. The walk ends at
    the word that closes the substitution (more `)` than `(`, or a
    backtick); past `NAME_WALK` words any later word that may expand counts."""
    # pylint: disable=too-many-return-statements
    def raw_at(j):
        if j < len(run):
            return run[j]
        j -= len(run)
        for later, start in tails:
            size = max(len(later.raws) - start, 0)
            if j < size:
                return later.raws[start + j]
            j -= size
        return None

    def expands_after(j):
        if any(_unseen(word) for word in run[j + 1:]):
            return True
        j = max(j + 1 - len(run), 0)
        for later, start in tails:
            size = max(len(later.raws) - start, 0)
            if j < size and later.unseen(start + j):
                return True
            j = max(j - size, 0)
        return False

    return _run_head(raw_at, expands_after, 0)


def _run_head(raw_at, expands_after, first, nested=False):
    """`_runs_unseen` for the command that starts at word `first` of a substitution,
    `raw_at(j)` its words as the command had them and `expands_after(j)` whether one
    after `j` may expand. `nested`: the command is one a later word of another names
    (review 8, R8-8: the word after find's `-exec`), so a head that names one in turn
    is not walked again: any later word that may expand counts."""
    # pylint: disable=too-many-return-statements,too-many-branches
    before, prefixed = None, False
    for j in range(first, first + NAME_WALK):
        raw = raw_at(j)
        if raw is None:
            return False
        if _EXPANDS_FIRST_RE.match(raw):
            return True
        word = raw.strip(_STRIP + "`")
        last = raw.count(")") > raw.count("(") or "`" in raw
        if not word and not last:
            continue  # a bracket or a quote standing alone
        if (word in HEAD_PREFIXES or _ASSIGN_RE.match(word)
                or (word == "--" and before in _DASHDASH_PREFIXES)):
            if last:
                return False
            before, prefixed = word, prefixed or word in HEAD_PREFIXES
            continue
        if prefixed and word.startswith("-"):
            described = before == "command" and word in _DESCRIBE_FLAGS
            return not described and expands_after(j)
        name = _head_name(word)
        if name in _PROGRAM_PREFIXES and word not in HEAD_PREFIXES and not _unseen(word):
            # Review 8, R8-3: a program prefix spelled with a path (`$(/usr/bin/env $CMD)`).
            if not last:
                before, prefixed = name, True
                continue
            return False
        if name in WRAPPER_HEADS:
            return expands_after(j)
        if name in STRING_SHELLS and any(
                _string_flag(name, (raw_at(k) or "").strip(_STRIP))
                for k in range(j + 1, j + 1 + NAME_WALK)):
            return expands_after(j)
        if word in (".", "source") and not last:
            follows = raw_at(j + 1)
            return follows is not None and _unseen(follows)
        if not last and _interpreter(name) in _LATER_HEADS:
            if nested:
                return expands_after(j)
            return _later_unseen(name, j, raw_at, expands_after)
        return _unseen(word)
    return expands_after(first + NAME_WALK - 1)


# The heads `_later_reading` reads (review 7).
_LATER_HEADS = frozenset(("find", "docker", "git")) | SCRIPT_HEADS


def _later_unseen(name, j, raw_at, expands_after):
    """`_runs_unseen` for a head `name` at `j` whose later word may name the
    command (`_later_reading`): the words after it up to the one that closes
    the substitution, at most `NAME_WALK`; past them any later word that
    may expand counts. Inside a substitution a word that starts a command
    (find's `-exec`) is read as `_runs_unseen` reads a head: it may expand,
    or it is a head prefix or a wrapper with a later word that may."""
    later = []
    for k in range(j + 1, j + 1 + NAME_WALK):
        raw = raw_at(k)
        if raw is None:
            break
        later.append(raw.strip(_STRIP + "`"))
        if raw.count(")") > raw.count("(") or "`" in raw:
            break
    else:
        later.append(None)  # cut at `NAME_WALK`
    cut = later[-1:] == [None]
    words = later[:-1] if cut else later

    def unseen_from(i):
        return any(_unseen(word) for word in words[i:]) or (
            cut and expands_after(j + len(words)))

    # Review 8, R8-10: a word that holds a quote or an escape is compared as the shell
    # joins it too (`$(find . -ex"ec" $CMD)`); both readings are made.
    readings = [words]
    if any(char in word for word in words for char in _QUOTING):
        readings.append([_joined(word) for word in words])
    for reading in readings:
        for kind, i in _later_reading(name, reading, lambda i: _unseen(words[i])):
            if i >= len(words):
                if cut and expands_after(j + len(words)):
                    return True
            elif kind == "after" or (kind == "name" and _head_name(words[i]) in (
                    HEAD_PREFIXES | WRAPPER_HEADS)):
                if unseen_from(i):
                    return True
            elif _unseen(words[i]):
                return True
            elif kind == "name" and _run_head(raw_at, expands_after, j + 1 + i, True):
                # Review 8, R8-8: the word after `-exec` is read as a head is: a shell
                # given a string, an interpreter's script, a runner (`-exec sh -c "$CMD"`).
                return True
    return False


def _within(indexes, low, high, shift):
    """The sorted `indexes` that lie in [`low`, `high`), each moved down by `shift`."""
    return tuple(at - shift for at in indexes[bisect.bisect_left(indexes, low):
                                              bisect.bisect_left(indexes, high)])


def _sub_context(ctx, low, high, shift, **more):
    """`ctx` for the words [`low`, `high`) of its segment read as a command of their
    own, each index moved down by `shift`: the raw pass's marks for those words. The
    segment's own doubts (`opened`, `cut`, `doubted`) stay as they are."""
    runs = ctx.inside[bisect.bisect_left(ctx.inside, (low,)):
                      bisect.bisect_left(ctx.inside, (high,))]
    inside = tuple((first - shift, min(last, high - 1) - shift) for first, last in runs)
    return ctx._replace(quoted=_within(ctx.quoted, low, high, shift),
                        solid=_within(ctx.solid, low, high, shift),
                        loose=_within(ctx.loose, low, high, shift),
                        substs=_within(ctx.substs, low, high, shift),
                        lifted=_within(ctx.lifted, low, high, shift),
                        values=_within(ctx.values, low, high, shift),
                        inside=inside, starts=(), closes=(), called=False, **more)


def _dot_reading(words, ctx, low, high, braced=False):
    """The reading of the command a PowerShell `.` calls inside a block or an expression
    (review 8, R8-7; the owner, 2026-12-01: `.` starts a command in every PowerShell
    block, so `try { . git branch -D x }` is a hit): its words, `words[low:high]` (from
    the word after the `.` to the one that closes the block or stands before the next
    such `.`; `_lift`), are judged as a command a leading `.` calls (R7-1), with the
    segment's marks for those words. It is one more reading of the segment: the first
    worst is kept, so it clears nothing. Each such command is read once and they do not
    overlap, so many of them stay linear.

    Review 9, N1: `braced` is whether the command's last word was marked misread only for
    the `}` glued to it, which closes the block (`try {. git branch -D x}`; a brace the
    shell keeps is bash's, `_faithful`). This reading is made without that mark, beside
    the one with it (`_raw_pass`): `x` is the branch's name, measured on pwsh 7.7."""
    if braced:
        sub = _sub_context(ctx, low, high, low - 1)
        sub = sub._replace(quoted=tuple(at for at in sub.quoted if at != high - low))
        return _judge_words(["."] + words[low:high], 0, sub)
    return _judge_words(["."] + words[low:high], 0, _sub_context(ctx, low, high, low - 1))


def _paren_reading(words, ctx, low, high, name):
    """The reading of the pipeline a PowerShell `(`, `$(` or `@(` opens (review 9, F2;
    `_ps_opener`): `$job = $(Start-Job -ScriptBlock $sb)`, `Write-Output $(pwsh -enc $B)`
    and `Write-Output (terraform state rm x)` run what they spell (measured on pwsh 7.7
    and 5.1). Its words are `words[low:high]`, the first written as `name` when the name
    was glued to the bracket (`$(Start-Job`), judged as a command of their own with the
    segment's marks for them. A first word that is a value is no command (`$($x.Name)`,
    `("a" + $b)`, `(1)`). One more reading of the segment: the first worst is kept, so
    it clears nothing. The pipelines do not overlap (`_lift` ends one where the next
    opens), so many of them stay linear."""
    if name is not None:
        return _judge_words([name] + words[low + 1:high], 0,
                            _sub_context(ctx, low + 1, high, low))
    if low >= high:
        return _CLEAR
    # The bracket standing alone before the first word marked it as an expression's and
    # a value's (`_lift`'s `loose` and `values`): here it is the pipeline's command name.
    sub = _sub_context(ctx, low, high, low)
    sub = sub._replace(loose=sub.loose[1:] if sub.loose[:1] == (0,) else sub.loose,
                       values=sub.values[1:] if sub.values[:1] == (0,) else sub.values)
    if not _ps_bareword(words[low], 0, sub):
        return _CLEAR
    return _judge_words(words[low:high], 0, sub)


def _start_readings(words, ctx, quiet=()):
    """The reading of each command a bash segment may start after its head (review 9, B1;
    `ctx.starts`: after a `)` the piece did not open, a function's `()`, a `case`
    pattern): the raw pass cuts inside a substitution, so in `x=$(a; b) git branch -D x`
    the segment `b) git branch -D x` holds `git branch -D x` as a command of its own,
    which runs as `x=$(a) git branch -D x` does. Each is judged over its words, up to the
    next such start, with the segment's marks for them: one more reading each, so it
    clears nothing, and the commands do not overlap, so many of them stay linear. Not
    read for PowerShell, whose starts are its `.` calls' (`_dot_reading`).

    Review 10, item 4: `quiet` holds the starts not read (`_lift`): after a `)` that
    closes a substitution whose command runs no later word (`echo $(a; b) git ...`,
    `printf`, `declare`, `export`, `local`, `test`). A `)` nothing was seen to open still
    starts one (a `case` pattern, or a here-document's `fix: a) git ...`, an over-report
    kept: item 5). Each quiet start is still a start for `_other_names`, so a name that
    may expand there stays could-not-tell. A start recorded twice is read unless both
    are quiet. Review 11: no start is quiet after a `(` that opens no command
    (`${x:-(}`), a `case` word, a quote left open where the piece ends, or quote
    readings that disagree at its `)` (`_opened_marks`, `_lift`)."""
    if ctx.splat:
        return []
    count = len(words)
    unread = collections.Counter(quiet)
    starts = sorted({at for at, many in collections.Counter(ctx.starts).items()
                     if at < count and many > unread[at]})
    return [_judge_words(words[low:high], 0, _sub_context(ctx, low, high, low))
            for low, high in zip(starts, starts[1:] + [count])]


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
                              solid=tuple(segment["solid"]), loose=tuple(segment["loose"]),
                              substs=tuple(segment["substs"]),
                              inside=tuple(segment["inside"]), doubted=segment["doubted"],
                              lifted=tuple(at for at, _text, spills in segment["lifted"]
                                           if spills),
                              starts=tuple(segment["starts"]),
                              closes=tuple(segment["closes"]), called=segment["called"],
                              values=tuple(segment["values"]))
        readings = [_judge_words(segment["words"], 0, quoted)]
        if segment["hidden"]:
            readings.append(_hidden_reading(segment, quoted))
        # A lifted target is part of the segment too (B3): in
        # `cat < terraform.tfstate > $OUT` the state word is the input's.
        held = any(_state_kind(word) for word in segment["words"]) or any(
            _state_path(target) for _op, target in segment["targets"])
        readings += [_write_reading(op, target, held) for op, target in segment["targets"]]
        if shell == "bash":
            readings.append(_nested_reading(segment))
        readings += _start_readings(segment["words"], quoted, segment["quiet"])
        readings += [_dot_reading(segment["words"], quoted, low, high)
                     for low, high in segment["dots"]]
        readings += [_dot_reading(segment["words"], quoted, low, high, True)
                     for low, high in segment["dots"] if high in segment["braced"]]
        readings += [_paren_reading(segment["words"], quoted, low, high, name)
                     for low, high, name in segment["parens"]]
        verdict, rule, word = _name_last(readings)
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
    quotes, which the shell keeps: neither reading is trusted alone.

    Review 7, R7-3: a bash text holding a `$((` that is no arithmetic is
    read the same way again with each such `$((` written `$( (`
    (`_arith_substituted`), its findings kept beside the others: a delete
    reading of the text as written (the `$((` one word) keeps its rule and
    operation."""
    pattern, joiner = _CONTINUATION[shell]
    texts = [command] if pattern.search(command) is None else [
        command, pattern.sub(joiner, command)]
    if shell == "bash":
        for text in [_arith_substituted(text) for text in texts]:
            if text not in texts:
                texts.append(text)
    if len(texts) == 1:
        return _raw_pass(command, shell, ctx)
    seen, keys = [], []
    found = _raw_pass(command, shell, ctx, seen)
    joined = _raw_pass(texts[1], shell, ctx, keys)
    kept = list(seen)  # the key of each finding in `out`
    # Matched one for one: two equal segments are two deletes (review 4).
    seen = collections.Counter(seen)
    out = list(found)
    for finding, key in zip(joined, keys):
        if seen[key]:
            seen[key] -= 1
        else:
            out.append(finding)
            kept.append(key)
    for text in texts[2:]:
        later = []
        have = collections.Counter(kept)
        for finding, key in zip(_raw_pass(text, shell, ctx, later), later):
            if have[key]:
                have[key] -= 1
            else:
                out.append(finding)
                kept.append(key)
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
