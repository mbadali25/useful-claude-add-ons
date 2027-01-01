# crew 1.0 - configuration reference

This document has two parts. The first is short and hand-written: how crew's two
config files combine, how to see what is in force, and the common setups. The
second is generated from the code and lists every key.

## How the two files combine

crew reads two JSON files:

- `~/.claude/crew/config.json` - the **machine-global** file. Your personal
  defaults for every repo on this machine: providers and models, notifications,
  auto-clear, the guards, how far autopilot may go.
- `.crew/config.json` - the **repo** file. Facts about one checkout: the
  tracker, the board, scope enforcement, production declarations.

The repo file wins over the machine file, which wins over crew's defaults. Five
exceptions, each named in the Layer column below:

- A **repo-only** key in the machine file takes effect nowhere. It is pruned on
  read and refused on write.
- A **ratcheted** key (`install.policy`, each guard `guards.profile` and
  `guards.overrides` expand to, `change.requireForProduction`,
  `environments.prodUnattended`) resolves to the narrower of the two values, so
  a cloned repo cannot widen what your machine allows.
- A **machine-armed** key (`resume.auto`, `context.autoClear.enabled`,
  `dev.codex.fastMode`) can be turned on only in the machine file. A repo can
  only switch it off.
- A **personal** key (the five `autopilot.*` keys) resolves per key to the
  stricter of the layers that set it; a layer that says nothing imposes
  nothing. A machine value is your default for every repo, which a repo may
  narrow and never widen.
- The **tier map** (`tiers`) belongs to the machine file: a repo entry can only
  make a target stricter, and a target the machine does not list is `unknown`
  (see "Tier map" below).

A `null` in the repo file over a machine value inherits the machine value. The
`/crew:init` template writes every key except the personal ones, so it does not
shadow your machine defaults for those; a repo `/crew:init` set up before that
still spells `autopilot.mode: "off"`, which holds a machine `plan` down until
you remove it (`--explain --all` names it as a `shadow:`).

## Machine load and new work

Run `python hooks/scripts/crew_load.py status` from the crew plugin directory
with `--root` pointing to the checkout. The machine file
`~/.claude/crew/config.json` accepts a `load` object with `mode` set to `enforce`.
The default `warn` reports what would wait and continues. `off` skips sampling.
Only the machine sets mode and thresholds. A repo can lower a
`load.caps.<tier>.<kind>` value. A null repo cap inherits the machine limit.

The worst signal wins. CPU use reaches busy at 60% and overloaded at 85%.
Linux uses one-minute load per logical CPU and respects cgroup v2 limits.
Free memory below 25% is busy and below 10% is overloaded. Windows commit
use reaches busy at 75% and overloaded at 90%. A missing reading means at
least busy. If all fail, unknown uses busy caps. Samples last 15 seconds.
Higher load takes effect on the next reading. Recovery takes two better
readings at least 60 seconds apart.

In `enforce`, a new wave defaults to `maxLanes` when idle, two lanes
when busy and zero when overloaded. Retry a zero-lane start later. Once
any lane starts, put held tickets in a new set. Running lanes continue.
After cheap checks, gate-runner shares two suite slots when idle, one
when busy and zero when overloaded across checkouts under the same home.
After five minutes (or a shorter `--heavy-timeout`), waiting steps become
`COULD-NOT-TELL`. Limits for agents, landers and watchers are reported only.

## Seeing what is in force

- `/crew:config --show` prints every machine-settable key, its value and the
  layer it came from, and names any key that takes effect nowhere.
- `/crew:config` with no argument is a menu that writes either file through the
  validated path. It shows a dry run first, refuses unknown keys and
  out-of-range values, and marks a widening with `!`.
- From a shell:
  `python3 plugin/crew/hooks/scripts/crew_config.py --explain` is the same
  table, `--explain --all` adds every repo-only key and names each shadowing
  repo value, and `--models` is the per-role provider table.

## Backups and rebuilding a lost config

Every write a crew script makes to either file first copies the old bytes to
`~/.claude/crew/backups/` (the newest 20 per file kept) and is refused when
that copy fails; a hand edit is not backed up. `crew_config.py --backups`
lists the machine file's (add `--repo` for the repo file's) and
`--restore <stamp> --apply` puts one back. Your non-default values are kept in
`~/.claude/crew/profile.json` (and in your vault when `memory.vaultPath` is
set), so `--rebuild --repo` or `--rebuild --global` regenerates a lost or
corrupt file from the template plus that profile, as a dry run until
`--apply`. A global rebuild ignores the profile's `verifyTrust` values.
It keeps the current machine file's block or uses an empty owner list if
the block is unavailable. A global restore accepts a backup only if it
omits `verifyTrust` or its block matches the current file.

## Common setups

- **Personal defaults once, for every repo.** Put providers, models,
  `notify.*`, the guards and the `autopilot.*` keys in
  `~/.claude/crew/config.json`. Leave repo files to repo facts.
- **Self-approval under autopilot.** Set `autopilot.mode: "plan"` and choose
  `autopilot.approval` (`human`, `self` or `risk`) in either file, and set
  `scope.allowCliApproval: true` in the repo file, which is the only file
  that key is read from. Review acceptance and production deploys still stop
  for you.
- **Notifications.** In the machine file, set `notify.provider` and the name
  of the environment variable holding the token in `notify.tokenEnv`. The
  secret stays in your environment, never in the file. `tokenEnv` is
  machine-only: a repo file's value is ignored with a notice.

The key list is `plugin/crew/CONFIG.md`, which ships with the plugin; the
reasoning behind the keys is in `docs/crew/config-rationale.md`.

## The human-only opt-out (`humanOnly`)

`humanOnly.approve` and `humanOnly.promoteMarker` are the owner's opt-out of
two human-only rules: `/crew:approve`, and the production promote marker
`.crew/.approved-<env>-<sha>`. `null` and `true` mean human-only. A `false`
takes effect only when all of these hold (`crew_humanonly.resolve`):

- it is in the machine file, or in a repo `.crew/config.json` that git does
  not track (a tracked or committed repo file can never opt out; "could not
  tell" counts as tracked);
- neither layer says `true` (a `true` anywhere vetoes, the stricter wins);
- it was written by a double confirmation: `crew_confirm_config.py propose`
  records the change and prints an id with two lines the agent relays to you
  word for word (the change, and the exact command; crew 1.3.70), and the
  owner types
  `/crew:confirm-config <change_id>` twice, in two prompts, within 15 minutes.
  `crew_config.py --set` and `/crew:config` refuse a `false` (and a repo
  `null` or removal, which drops a veto); a `false` written by hand reads as
  human-only.

**What is live (crew 1.3.33).** The prompt hook (`approval_hook.py`) now
records `/crew:confirm-config <change_id>` from a prompt you typed, so a
double confirmation can complete, and `humanOnly.approve: false` takes effect
through ONE decision point, `crew_ticket.cli_approval_allowed`: with an opt-out
in force a `cli`-recorded approval receipt counts as if `scope.allowCliApproval`
were `true`, for the scope guard, the Stop audit and every autopilot reader at
once. It does NOT let the session run `crew_ticket.py approve` (the scope guard
still refuses that text); the session's route is `crew_autopilot.py approve`,
which still needs `autopilot.approval` `self` or `risk` and `autopilot.mode`
`plan` or `backlog`. Anything unclear - the module missing, the resolver
raising or answering anything but exactly `humanOnly: false` - reads as
human-only.

**Finding the change id (crew 1.3.69).** Type `/crew:confirm-config` with no
id (or with an id that is wrong, expired or already used) and the hook refuses
it, records nothing, and lists the proposals in this machine's store
(`~/.claude/crew/confirm-config/`): each pending one's id, key, current value
-> `false`, layer and file, age, time left and confirmations so far, then up
to five from the last day that can no longer be confirmed. With none pending
it says so, and why one may be missing: none was made, it expired, it was
already applied, cancelled or refused, or it was proposed under another home
directory (WSL rather than Windows has its own store). The store is per
machine and home directory, not per repository, so a proposal made in one repo
or worktree is listed from any other. The listing never confirms: even with
exactly one pending proposal a bare `/crew:confirm-config` records nothing,
because "the only pending one" is a choice whoever ran `propose` makes, and the
id you type is what binds the change. A store crew cannot read is reported as
"could not tell", never as none pending.

**Still human-only (crew 1.3.33).** No hook reads `humanOnly.promoteMarker`:
the promote marker is human-only by instruction alone, and no hook checks who
created it. `crew_confirm_config.py resolve` shows what each key would
resolve to.

**Who can write the receipts.** The double confirmation is recorded only by
the prompt hook, from your own prompt. The scope guard (when `scope.mode` is
not `off`) refuses every Write/Edit under `~/.claude/crew/confirm-config/` and
every shell command that names that store beside a writing word. That is a
textual tripwire, not a sandbox: a session that sets out to forge a receipt
(`python -c`, an encoded command, a variable holding the path) still can, and
`scope.mode: off` has no tripwire at all. Treat `humanOnly` opt-outs as
meaningful only with `scope.mode` `block`.

## Git commands (`guards.git.allow`, crew 1.3.153)

The owner's switch that stops crew's command guards from blocking or asking on
git commands, destructive ones included. Off by default (`null`, or `"off"`).

| Value | What passes |
|---|---|
| `null` / `"off"` | nothing changes: every guard judges git as before |
| `"all"` | a line made only of plain git commands |
| `["commit", "push", ...]` | such a line whose every git command's subcommand is listed; every other line keeps today's checks |

A listed subcommand passes with every option it takes: listing `push` also lets
`git push --force` and `git push origin +main` through, because the force-push
rule is a finding on the `push` subcommand. To keep force pushes stopped, leave
`push` out of the list. The cloud guard reads git's abbreviated long options (`--force-with-leas`, `--mirr`) as the force pushes they are, and `--mirror`, `--delete`/`-d` and `--prune` as force pushes too, and a refspec with a leading `:` (`git push origin :topic`, which deletes the remote branch) the same way, with the switch on or off. The cloud guard skips the global options that take a value (`-C`, `-c`, `--git-dir`, `--work-tree`, `--namespace`, `--exec-path`, `--config-env`, `--super-prefix`, `--attr-source`) when it finds the subcommand, the same set the switch reads. `--force-if-includes` alone is not one (git 2.56 leaves a non-fast-forward push rejected without a lease; with `--force-with-lease` the lease is the finding), and an option's value is not read as a refspec: `git push -o +ticket=1 origin main` forces nothing (`-o` and `--push-option` take the next word, `-ofoo` carries it attached; `-fo x` is still `-f`; in an attached value such as `-ofoo` only the letters before the `o` are flags, so `-ofoo` is no `-f` while `-fofoo` is). A digit is a short flag too (`-4` and `-6` are the IPv4/IPv6 options), so `-4f`, `-f4`, `-6f`, `-46f` and `-u4f` are force pushes: the finding was missed before, with the switch off as well as on, and only real force pushes are newly reported (`-4`, `-46`, `-u4` and `-4u` are not). Residual: a force that git reads from configuration the guard does not read (`git -c remote.origin.mirror=true push origin`, `git -c remote.origin.push=+HEAD:refs/heads/main push origin`) gives no force finding; `guards.git.allow` still never exempts such a line, because any `-c` is held, and no cheap read of git's config for this exists.

What it loosens, and nothing else: the cloud guard's `guards.forcePush` rule
(`git push --force`, `+ref`) and the promote gate, so a commit message or
that merely mentions a declared deploy no longer trips it. A declared
deploy that is itself a git command (`git push prod main`) stays gated: that
is a deploy, not a git block. A declared deploy that computes its ref with a read-only value (`-f ref=$(git rev-parse HEAD)`, also `--short[=N]` or `--abbrev-ref`, as the last part of a word) is not read as hiding git, so the switch still works in that repo; any other substitution, a backtick, a redirection, a second line or a code-running git option in a declared deploy still exempts nothing there. `gh` is not git: `gh pr merge --admin`
(`guards.adminMerge`), workflow dispatches and `gh api` calls are untouched.

**The line is ONE plain git command, fail-closed (crew 1.3.153).** A command
line is exempt only when it is a single simple command: exactly `git` - not a
path (`/usr/bin/git`, `./git`, `git.exe`), not preceded by `command`, an
assignment, `cd` or a function, alias or `shopt` that redefines git - followed
by plain literal words, read by ONE reader that both the cloud guard and the
promote gate use. Nothing else is read at all:

- NO separator: `;`, `&`, `&&`, `||`, `|`, or a second line. A newline counts
  only inside a quoted word (a multi-line commit message).
- NO redirection of any kind (`>`, `>>`, `<`, `2>&1`, `&>`, `{v}>`), no
  heredoc, no here-string, no line continuation, no comment, no subshell
  `( )`, group `{ }` or command with only a redirection.
- bash words: unquoted letters, digits and `_ - . / : = + , @ % ^`, a `~`
  that is not at the start (`HEAD~3`), git's `@{...}` (`@{u}`, `HEAD@{1}`) with
  no `,` or `..` inside; whole `'...'` runs; `"..."` runs with no `$` or
  backtick; a backslash escaping one character.
- PowerShell words: unquoted letters, digits and `_ - . / : = + \ ^ % ~ @` (no
  leading `~`, `@` only inside a word); a whole `'...'` or `"..."` word (a
  double-quoted one holding no `$`); a backtick only before one of
  `- . / : = _ +` (never before a letter or digit, `` `u{2d} `` is a `-`, and
  never before `*`, `?` or `[`, which PowerShell still expands as a wildcard
  for a native command's arguments); an unquoted first word.

Anything else is "cannot tell", and cannot tell is never exempt: the guards
judge that line exactly as they did before the switch. That includes `$` in
any form (`"$OPT"`, `${X:-...}`, `$'...'`, `$"..."`, `$env:X`, `$(...)`), a
backtick substitution, a glob (`*`, `?`, `[`), a brace expansion, a leading
`~`, a PowerShell `(expr)`, `@(...)`, `@splat`, `{ }` or `[type]`, `--%`, a
`%NAME%` (or two `%` in a line with text between them, even across words), a curly quote, and every chain such as `git add -A && git commit -m
x`. Six review rounds each found a new shape of redirect, heredoc,
continuation or expansion for a reader that tried to follow them (a command
made only of redirects such as `> $((_))`, a heredoc delimiter ending in a
backslash, a continuation splitting `2>&1`, a backtick before `*`); the reader
now follows none of them, so a form nobody has thought of yet is judged, not
exempt. The convenience cost is that a chain, a redirect or a heredoc commit
message is judged as before (run the commands as separate calls, and pass a
message with `-m '...'`). A differential test
(`tests/test_git_allow_differential.py`) runs every line of a generated
corpus that the allowlist accepts under real bash and PowerShell 7 with a
shim `git` that logs its argv, and fails when git is handed anything other
than the argv crew read.

Never exempt even when every word is plain: a git command that hands git
config or a command of its own - a global `-c` (an alias `!cmd`,
`core.sshCommand`, `core.pager`), `--config-env` or `--exec-path`; an option or
subcommand that runs a command it is given (`rebase --exec`/`-x`,
`submodule foreach`, `bisect run`, `push`/`send-pack --receive-pack`/`--exec`,
`fetch-pack --upload-pack`/`--exec`, `fetch`/`pull`/`clone`/`ls-remote
--upload-pack`, `clone -u`/`-c`/`--template`, `init`/`init-db --template`, `grep -O`,
`difftool --extcmd`, `filter-branch`, `instaweb`, `for-each-repo`,
`web--browse`, `merge-index` (it runs the program it is handed, once per unmerged path), `send-email --*-cmd`, `daemon --access-hook`), in any abbreviation git accepts (`--exe`,
`--receive=...`); an option that launches a helper program (`--paginate` and a leading `-p`, `--ext-diff`,
`--textconv`, `--help`, `--open-files-in-pager`), `git help`, `git difftool`, `git mergetool`,
`git bisect visualize`/`view` (gitk), `git maintenance start`/`stop` (the scheduler program)
and `git credential` and `git cat-file --filters` (each runs a configured program), a remote-helper URL wherever it sits (`ext::<command>`, `fd::3`, `foo::bar`, which runs `git-remote-foo` from PATH; also after `--` and behind `--opt=`), a URL of any scheme but `file`, `git`, `ssh`, `git+ssh`, `ssh+git`, `http` and `https` (`zzz://host/x` runs `git-remote-zzz` from PATH), and `merge`/`pull`/`rebase` `-s`/`--strategy` and `cherry-pick`/`revert --strategy`
(git runs `git-merge-<strategy>` from PATH; `-X`/`--strategy-option` only passes a string and is not held);
and a `git config` that is not plainly a read (`--get*`,
`-l`/`--list`, `get`, `list`, or one key alone, with only read options): a
write may set `alias.*` or a program-valued key (`core.sshCommand`,
`core.pager`, `core.editor`, `core.fsmonitor`, `core.hooksPath`,
`diff.external`, `credential.helper`, `sequence.editor`, `gpg.program`, ...)
that a later git command on the same line runs. A git command aimed at another
repository (`git -C <dir>`) passes only when that repository's own file does
not veto it either, and a git command with no `-C` runs in the directory the hook
reports as its cwd (the promote gate: the project directory), so that repository's
file is read too: a veto there, or a cwd that is not a git work tree crew can read,
reads as off; one whose repository crew cannot tell (`--git-dir`,
`--work-tree`, or a `-C ..` that follows a link, which git and Windows read
differently) is judged as before. A subcommand is matched exactly as written:
`git STATUS` is not `status`. A word after `git` that is not one of git's own built-ins
(`git zzz`, `git svn`, `git p4`, `git gui`, `git citool`, an alias such as `git co`) is held too:
git runs an alias, or a `git-<word>` program it finds on PATH. A built-in this version of crew
does not list is only held, never let through. A `deploy` in `.crew/verify.json` that is not a
command or a list of commands (or an environment that is not an object) makes the promote gate
exempt nothing, the same map the gate itself refuses to read. A map or config that repeats a key, or holds two keys that differ only by case, is refused rather than read last-wins (`.crew/verify.json` for the promote exemption and the dispatch reader, the config files for `guards.git.allow`, the `cloud`/`environments` blocks and the saved-plan summary): the promote exemption then exempts nothing and the config reads as off. The value of a value-taking global option is not an option (`git -C -p status` runs in a directory named `-p`, `git -C -c status` in one named `-c`), and a `~` inside a `-C` value (`foo~bar`, `PROGRA~1`) is a name. An unquoted word that starts with `~` expands and exempts nothing; a QUOTED one (`git -C '~repo' status`) is a literal directory name and is read as one. A push option's value (`git push -o --receive-pack=x origin main`, `-o ext::echo`, `--push-option <v>`, `-ofoo`) is a string the remote reads, not an option or a URL, so it is not held. A declared deploy that reads as git only once its backslashes, quotes or backticks are dropped (`g\it push prod main`) exempts nothing: crew does not compare the two spellings, it fails closed. That holds whether or not the raw text already matches `git` (round 15: `"git" push prod main`, `$'git' push prod main`, `${x}it push prod main`, `$(echo git) push prod main` and `g$@it push prod main` all exempt nothing), and a declared deploy whose command word (past `NAME=value` words and `sudo`/`env`-style wrappers) holds a `$` or backtick exempts nothing either; a plain declared `git push prod main` exempts what it does not contain, as before. When the hook's own environment sets `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_OBJECT_DIRECTORY`, `GIT_INDEX_FILE` or `GIT_NAMESPACE` to a non-empty value, a plain `git` the hook runs would act on the repository those name, not the working directory's, so crew cannot tell whose veto applies and reads `guards.git.allow` as off for that line (an env prefix on the line itself was already refused). A built-in that only newer gits have (`backfill`, `diff-pairs`, `format-rev`, `history`, `last-modified`, `replay`, `repo`, `survey`, `url-parse`) is held unless the installed git lists it in `git --list-cmds=builtins` (an older git runs a `git-<name>` from PATH instead); `git submodule` is a script in git's own exec directory, which git searches before PATH, so it is not held.

Accepted residuals: a literal `git` is read as the git program, so a shell function named `git`
that the shell inherited or exported (`export -f git`) would run instead of it, and crew cannot see
that from the command line (verified: with `git() { echo hijacked; }` exported, `git status` in a
child bash prints `hijacked`).

What stays exempt, for example: `git commit -m "fix: x"`, `git push
--force-with-lease origin topic`, `git push -f origin topic`, `git rebase -i
HEAD~3`, `git -C <path> status`, `git log --format=%H`, `git log @{u}..HEAD`
and `git config user.name`. What no longer is: `git commit -m "$(...)"` (a
substitution), a line with anything but one git command on it (`git push -f &&
rm x`, `git add -A && git commit`, `FOO=1 git push`, `git status 2>&1`, `git
commit -F - <<'EOF' ... EOF`), `/usr/bin/git ...`, and `git config <key>
<value>`.

Who can turn it on: the machine file only, and only through the double
confirmation. `crew_confirm_config.py propose --layer machine --key
guards.git.allow --value '"all"'` (or `'["commit","push"]'`) records the change
and prints an id; you type `/crew:confirm-config <change_id>` twice, in two
prompts, within 15 minutes. A value counts only while the newest settled
receipt for that file is a whole double confirmation (two confirmations from
two distinct prompts you typed, inside the proposal's window, for that file)
of exactly that value, AND the machine file is still the file that
confirmation left: the same bytes, size, modification time and change time
(the metadata-change time: POSIX `ctime`, NTFS ChangeTime on Windows). crew's own
config writer (`crew_config.py --set`, `/crew:config`, a confirmed `humanOnly`
change) carries the receipt over when it changes another key. Any other change
to the machine file turns the switch off until you confirm it again: a hand
edit, an agent's Edit, a restore from backup, even setting `"off"` by hand and
then the same `"all"` back, or putting a copy of the confirmed file back with
`cp -p` (bytes and modification time restored; the change time still moves).
One gap, on Windows only: a copy made AND put back with a Windows file copy
(`Copy-Item`, Explorer, `shutil.copy2`) carries the change time over with the
bytes, so crew cannot tell it from the confirmed file. `crew_config.py --set` and `/crew:config` refuse
every value but `"off"` and null, and a crew write back to `"off"` revokes the
receipt. A repo file can never turn it on; a repo `"off"`, a malformed repo
value, or a repo `.crew/config.json` crew cannot read or parse (a link that
does not resolve, or a `.crew` that is a file, included) vetoes it.
Anything crew cannot read - a value outside the table, a store it cannot read,
a line it cannot read whole - is off.

What a receipt cannot prove: the store (`~/.claude/crew/confirm-config/`) is
plain files. It is protected from an agent's writes ONLY while `scope.mode` is
on: then the scope guard refuses a Write/Edit into it, and a shell command
naming it beside a writing word. With `scope.mode` off nothing stops an agent
writing a receipt, and even with it on a process that runs arbitrary code as
you can write a whole, well-formed record. And `"all"` does not stop what git
runs from its own persistent configuration: hooks (`.git/hooks/`,
`core.hooksPath`), aliases (`alias.*` set in a config file earlier, by an
earlier command line), and `core.sshCommand`, `core.pager`, `core.editor`,
filters and the like all run under `"all"` exactly as they would with crew
absent. That includes the editor git opens for `commit`, `rebase -i`, `tag -a`,
`notes edit` and `replace --edit` (from `core.editor`, `GIT_EDITOR` or `$EDITOR`):
those subcommands are not held, so a program set in config or the environment
runs when they do (inferred from git's documented behaviour, not measured here). crew reads only the command line, never git's config files or hooks.

`python3 hooks/scripts/crew_gitallow.py --root .` prints what is in force.
Each pass is logged to `.crew/guard.log` with the policy `gitAllow:<value>`.

## The owner-typed run approval (`approvals.run`, crew 1.3.161)

A few commands are the owner's alone. Until crew 1.3.161 the only way to run
one was a person at a terminal. With this route on, an agent can ASK and only
the owner can answer: the refused command becomes a request, you type
`/crew:allow-run <id>` in your own prompt, and the agent re-runs the exact
command once with ` --receipt <id>`. First class, and the only one in this
version: `verify-trust` (`verify_trust.py approve`, and `revoke`,
`allow-owner`, `disallow-owner` when you open them).

**The keys are read from the machine file only, and are off by default.**
`crew_runapproval.settings` reads `~/.claude/crew/config.json` and nothing
else: a repo file cannot turn the route on, a file with a duplicate key or a
value of the wrong type is off, and a home directory inside the project is not
the machine's. This version is the harness half only: the keys are not in the
key registry, and the `/crew:allow-run` command file is not shipped yet (both
are the next change, which may not ride with a harness change). So today you
set the keys by hand in that file, `/crew:config` does not list them, a crew
tool that lists unknown keys may name them (not checked for every tool), and
whether Claude Code passes a slash command that has no command file to the
prompt hook was not measured: treat the route as not usable from a prompt
until the command file lands.

| Key | Default | Values | What it does |
|---|---|---|---|
| `approvals.run.classes` | `[]` (off) | list holding `"verify-trust"` | Which command classes may use the route. Empty or absent: no request is recorded, `/crew:allow-run` gives no receipt, `--receipt` spends nothing, and every refusal reads as before. A name this version does not know is ignored. |
| `approvals.run.ttlSeconds` | `900` | integer 60 to 3600 | How long a receipt lasts after you type the id. One use whatever the value. Out of range reads as 900. |
| `approvals.run.verbs.verifyTrust` | `["approve"]` | subset of `approve`, `revoke`, `allow-owner`, `disallow-owner` | Which trust verbs may be requested. `allow-owner` trusts every repo of an owner, so it is not in the default. An unknown verb in the list reads as the default. |

**What a receipt is bound to.** The exact command text (its sha256), the
class, what the command does (the verb, the real `--root` or the owner, each
`--under`), the worktree the session stands in, and the session that raised
the request. For `approve` it also pins the digest of what the gate would run
(the `.crew/verify.json` bytes): read when the request is raised, when you
type the id and when the receipt is spent, so a map edited after you were
asked ends the approval. A request waits 15 minutes; an unanswered one is a
"no". A receipt is spent by its first use, matching or not, and a retry needs
a new answer. Each request, receipt and use writes one line to
`~/.claude/crew/run-approvals/audit.log`.

**Only the plain form can be requested.** One line, every word a plain
literal, this plugin's own script:
`python3 <plugin>/hooks/scripts/verify_trust.py approve [--root DIR]` (and
the other verbs with their own arguments). A command with a quote, a variable,
a substitution, a redirect, a pipe, `&&`, `;`, `--yes`, a line break anywhere
(its end included), or a copy of the script is refused as before and gets no
request id.

**The id is the one you type.** `/crew:allow-run` with no id, a mistyped id or
two ids gives no receipt and lists the requests waiting in this session; even
with exactly one waiting it never picks it, because a request is recorded on
an agent's command. It is answered only in the session whose command was
refused, so a prompt submitted in another session (a plain child
`claude -p "/crew:allow-run <id>"` started by the agent) gets nothing. A
child that resumes this session is NOT another session: measured on Claude
Code 2.1.326 (Windows), the prompt hook of `claude -p --resume <sid>`, prompt
as an argument or on stdin, is handed `<sid>` itself, also while another
process was mid-turn on the same session. The session binding does not stop
that child; only the guard's refusals below stand in front of it.

**What stops a session answering for you, and what does not.** Only while
a class is on: with `approvals.run.classes` empty or absent (the default) the
scope guard judges none of this and refuses nothing new, because no receipt
is honoured then. With a class on, in every `scope.mode`, `off` included, it
refuses a Write/Edit under `~/.claude/crew/run-approvals/`, a shell command
that names that store and is not a plain read, a command carrying
`/crew:allow-run` with an id or a variable after it, code run beside
`crew_runapproval`, a command naming the prompt hook or the hook launcher,
and one starting Claude on an existing session (`--resume`, `-r`,
`--continue`, `-c`, `--session-id`, `--fork-session`, or arguments held in a
variable). `verify_trust.py --receipt` spends the receipt itself, so getting
past the guard alone changes nothing.

**Globs and variables beside the store (class on only).** The store's name
need not be spelled for a shell to reach it, so the guard also refuses a
command that is not a plain read and holds a word a shell could expand to the
store: a glob (`*`, `?`, `[...]`, a brace list) or an unexpanded variable or
substitution standing where the name goes, together with one thing that puts
it at the store. That is four or more of the name's own characters (`run-*`,
`run-appro[v]als`, `run-approva?s`, `${d}-approvals`), a store child after it
(`$X/receipts/a.json`), `.claude/crew` before it (`~/.claude/crew/*`, or a
relative glob run from that directory), or `.claude/crew` named anywhere else
in the command. Unknown is read as the store; only closed, plain shapes are
excused (a test, lint or `git` command on a hook, a commit message, `rm -rf run-*`
under a repo or `/tmp`, `cp $SRC ~/.claude/crew/x.bak`, `claude -p x > $OUT`).
Past those, a variable, redirect, `cd`, `~/` or `sed` beside another command
refuses. A glob or variable nowhere near the store (`cp $SRC $DST`) is
untouched. If the store check fails while a class is on, the call is refused
in every `scope.mode`; only a plain read still passes.

These are tripwires against drift, not a sandbox: the store and the hook
payload are a file and a process of the same OS user, so a session that sets
out to forge a receipt by a route the guard cannot read (a whole path held in
a variable set by an earlier command, an encoded or concatenated string, a
script file it wrote, Claude resumed through a launcher the guard does not
know, keys typed into your own terminal) is not stopped here. Nor is a
receipt file written by hand while the class was off: it must name the
session, the worktree and the command, and it lasts an hour at most, but its
writer picks the hour. So delete `~/.claude/crew/run-approvals/` just before
you turn a class on (keep `audit.log` if you want the history). Not measured:
a resume against an interactive (not `-p`) session, and a receipt minted end
to end by a resumed child. Keep the class off on a machine where that matters
more than the convenience.

## Tier map (`tiers`, R-05)

One answer to "which tier is this target in: `dev`, `qa`, `prod` or
`unknown`?". **Report-only until R-01**: crew computes and shows the answer,
and nothing acts on it yet. Read it with `/crew:config --show` (the `tiers` row,
one line per target) or `python3 plugin/crew/hooks/scripts/crew_tiers.py
explain <kind>:<name>` (`list` for every target, `--json` for either;
`list --json` names an unreadable layer on stderr).

**The machine file owns the map; a repo can only narrow it.** Strictness runs
`dev` < `qa` < `prod` < `unknown`. The tier in force is the stricter of the
machine value and the repo value. A target the machine file does not list has
machine value `unknown`, so a repo entry cannot lift it out of `unknown`, and
a repo that says nothing imposes nothing. A repo entry that asks for less than
the machine (or names a target the machine does not list) is shown as ignored.

**Targets** are `<kind>:<name>`, kind one of `workspace`, `workflow`,
`database`, `account`, `host`. The kind is read ignoring case, ASCII letters
only (a look-alike letter makes the key an invalid entry). The name is
matched exactly: `workflow:deploy.yml` does not match a listed
`workflow:Deploy.yml` (that target is `unknown`, noted `case-mismatch`), so a
case slip always lands on the strictest value. Two keys in one map that differ
only by case (or repeat exactly) are case twins, and every target in that group
is `unknown`. There are no globs: `workflow:*` names only a target called `*`.
An entry is `{"tier": "dev" | "qa" | "prod"}`; `unknown` is a result, never a
setting. `application` and `accounts` are accepted and not read until R-A1.

The machine file, `~/.claude/crew/config.json`:

```json
{"tiers": {"workflow:deploy.yml": {"tier": "dev"},
           "host:api.example.com": {"tier": "qa"}}}
```

The repo file, `.crew/config.json`:

```json
{"tiers": {"workflow:deploy.yml": {"tier": "prod"},
           "host:api.example.com": {"tier": "dev"}}}
```

Here `workflow:deploy.yml` is `prod` (`narrowed-by-repo`) and
`host:api.example.com` stays `qa` (`listed`; the repo's `dev` is ignored).

**Reasons**, checked in this order: `machine-unreadable` and `repo-unreadable`
(a file that exists and is not a JSON object, holds `NaN` or `Infinity`, or
whose `tiers` is present and not an object, `null` included; a worktree whose
`.crew/` git cannot resolve is `repo-unreadable`: every target is `unknown`),
`conflicting` (case twins, two keys folding to `tiers`, or twins of `tier` in
an entry), `invalid` (a bad machine entry), `repo-invalid-entry` (a bad repo
entry: `unknown` even over a machine `dev`), `unlisted`, then
`narrowed-by-repo` or `listed`. An absent file, or one with no `tiers` key, is
not a problem: no machine file means every target is `unlisted`.

**Writing it.** `tiers` is written whole, because a target name may hold `.`:
`python3 plugin/crew/hooks/scripts/crew_config.py --set
'tiers={"workflow:deploy.yml":{"tier":"qa"}}' [--repo] --apply`. A path under
it (`--set tiers.<target>...`) is refused, so is a value that is not an object
(`null` included), so is a value that repeats a key, and `--unset tiers`
removes the map. An upgrade adds `tiers: {}` to a file that has none. A file
whose `tiers` repeats a key exactly (the key itself, a target, or a field of
an entry) is not rewritten by any crew writer, upgrade or platform-sync: a
rewrite would keep one value and erase the conflict. Fix it by hand.

**Consumers read `crew_tiers` only.** The merged config (`resolve_config`)
carries the machine map alone, never the repo's, so it is a lower bound and
never wider than the machine; it is a display surface. Anything that decides
by tier (R-01, R-35, R-A1, R-36) calls `crew_tiers.resolve`.

## Reference (generated)

Generated from the code by `python3 docs/guides/crew/src/config_reference.py --write`. Do not edit by hand:
`python3 scripts/check-marketplace.py` fails when this file is stale.

**129 keys**: 90 settable in the machine-global file, 39 repo-only.

Each row gives:

- **Layer**: which file may set the key.
- **Default**: what `default_config()` returns. Where the machine default differs, both are shown.
- **Values**: the values crew accepts, read from the same tuple the validator reads. "not validated" means crew checks nothing and names the file that reads the key.
- **Since**: the first crew version whose template declared the key. Keys in the first template (crew 0.11.0) read "0.11.0 or earlier".

### Layers

- **repo**: only `.crew/config.json` may set it; the global file's value is pruned on read and refused on write.
- **both**: either file may set it; the repo value wins over the machine one.
- **both, ratchet**: either file may set it, and the NARROWER of the two wins (`crew_guards.RATCHETED_KEYS`). A repo can tighten what the machine allows, never loosen it.
- **both, widening warned**: either file may set it and the repo wins, but a write that widens it is flagged (`crew_config._RATCHETED`).
- **both, stricter wins**: a personal key (`crew_guards.PERSONAL_KEYS`): either file may set it, and where both do the STRICTER value wins; a layer that is silent (absent or `null`) imposes nothing, so a machine value is your default for every repo and a repo may only narrow it.
- **machine-arms**: only the global file can turn it on (exactly `true`); a repo may only veto it with `false` (`crew_config.REPO_VETO_ONLY`).
- **machine-only**: read from the global file alone; a repo's own value is never consulted.
- **human-only opt-out**: a `humanOnly` key (`crew_humanonly`): `false` opts out only from the machine file or an untracked repo file, only after the owner types `/crew:confirm-config <change_id>` twice, and a `true` in either layer vetoes it. Not acted on by any hook yet (see the section below).

### Top-level keys

| Setting | Default and values | Summary |
|---|---|---|
| `schema`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `8`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_state.py` (expects integer) | Config schema version; `/crew:migrate` upgrades an older one. |
| `mode`<br>Layer: both, ratchet<br>Since: 1.3.277 | Default: `null` (repo), `"guided"` (machine)<br>Values: `guided` \| `directive` | Operating mode. `guided` (default) asks the person at each step; `directive` lets crew plan and decide routine questions itself. Only the machine file may set `directive`, and switching to it is a protected widening; a repo, ticket or `--guided` run may only set `guided`. Unknown or unreadable reads as `guided`. Nothing reads it before R-D4. |
| `tracker`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `"files"`<br>Values: `files` \| `obsidian` \| `jira` \| `sdp` | Where tickets live; `crew_tracker.resolve` answers `could not tell` when two configs disagree. |
| `verifyGate`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `true`<br>Values: not validated - read by `plugin/crew/hooks/scripts/verify-gate.sh` (expects boolean) | Run the Stop verify gate. |
| `tiers`<br>Layer: both, ratchet<br>Since: 1.3.190 | Default: `{}`<br>Values: object of `<kind>:<name>` to {tier} (checked in `plugin/crew/hooks/scripts/crew_tiers.py`) | Machine-owned tier per target (`<kind>:<name>` -> `{"tier": "dev"\|"qa"\|"prod"}`); dev < qa < prod < unknown, an unlisted target is `unknown`, and a repo entry may only narrow. Written whole (`--set tiers=<map>`). Read through `crew_tiers` only, never the merged value; report-only until R-01. |

### `qa`

| Setting | Default and values | Summary |
|---|---|---|
| `qa.provider`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `"auto"`<br>Values: `auto` \| `claude` \| `codex` \| `copilot` \| `kimi` | Who reviews: `auto` walks `qa.order`; a named provider is used as-is. |
| `qa.order`<br>Layer: both<br>Since: 0.14.6 | Default: `["codex", "kimi", "copilot", "claude"]`<br>Values: list of: `claude` \| `codex` \| `copilot` \| `kimi` | The reviewers `auto` tries, in order. A list is one leaf, replaced wholesale. |
| `qa.fallback`<br>Layer: both<br>Since: 0.16.6 | Default: `"claude-sonnet-5-6"`<br>Values: not validated - read by `plugin/crew/commands/review.md` (expects model id) | Model a gone pin falls back to, on its family's provider (L-0712). |
| `qa.codex.model`<br>Layer: both<br>Since: 0.14.6 | Default: `"gpt-6.2-sol"`<br>Values: not validated - read by `plugin/crew/commands/review.md` (expects string or null) | Codex model for review; defaults to `gpt-6.2-sol` (1.3.166), null passes no flag. |
| `qa.codex.reasoningEffort`<br>Layer: both<br>Since: 0.14.6 | Default: `null`<br>Values: `none` \| `minimal` \| `low` \| `medium` \| `high` \| `xhigh` \| `max` (listed in `plugin/crew/commands/review.md`; not validated) | Codex reasoning effort for review; null passes no flag. |
| `qa.copilot.model`<br>Layer: both<br>Since: 0.14.6 | Default: `null`<br>Values: not validated - read by `plugin/crew/commands/review.md` (expects string or null) | Copilot model for review; null uses the CLI default. |
| `qa.kimi.model`<br>Layer: both<br>Since: 1.0.39 | Default: `null`<br>Values: not validated - read by `plugin/crew/commands/review.md` (expects string or null) | Kimi Code model id for review (`k3`, `kimi-for-coding`, ...); null uses the CLI's own default. Review only; crew's Kimi agents read the `dev` keys. |
| `qa.roles`<br>Layer: both<br>Since: 0.16.6 | Default: `{}`<br>Values: object of role pins; each pin's provider is checked (checked in `plugin/crew/hooks/scripts/crew_config.py`) | Per-role reviewer pins, `qa.roles.<role>.provider` / `.model`; a pin beats the provider block for that role. |

### `dev`

| Setting | Default and values | Summary |
|---|---|---|
| `dev.provider`<br>Layer: both<br>Since: 0.14.6 | Default: `"claude"`<br>Values: `claude` \| `codex` \| `copilot` \| `kimi` | Who implements. |
| `dev.fallback`<br>Layer: both<br>Since: 0.16.6 | Default: `"claude-sonnet-5-6"`<br>Values: not validated - read by `plugin/crew/skills/crew-providers/SKILL.md` (expects model id) | Model a gone dev pin falls back to, on its family's provider. |
| `dev.codex.model`<br>Layer: both<br>Since: 0.14.6 | Default: `"gpt-6.2-sol"`<br>Values: not validated - read by `plugin/crew/skills/crew-providers/SKILL.md` (expects string or null) | Codex model for implementation; defaults to `gpt-6.2-sol` (CLDDEV-117). With `null` and no role model, crew skips the launch (`model-missing`). |
| `dev.codex.reasoningEffort`<br>Layer: both<br>Since: 0.14.6 | Default: `null`<br>Values: `none` \| `minimal` \| `low` \| `medium` \| `high` \| `xhigh` \| `max` (listed in `plugin/crew/commands/review.md`; not validated) | Codex reasoning effort for implementation. |
| `dev.codex.fastMode`<br>Layer: machine-arms<br>Since: 2.0.319 | Default: `null`<br>Values: `null` \| `true` \| `false` (checked in `plugin/crew/hooks/scripts/crew_codex_dev.py`) | Codex fast mode for developer builds (faster, uses more of the Codex allowance). Only the machine file can turn it on (exactly `true`); a repo `false` turns it off. |
| `dev.copilot.model`<br>Layer: both<br>Since: 0.14.6 | Default: `null`<br>Values: not validated - read by `plugin/crew/skills/crew-providers/SKILL.md` (expects string or null) | Copilot model for implementation. |
| `dev.kimi.model`<br>Layer: both<br>Since: 1.0.39 | Default: `null`<br>Values: not validated - read by `plugin/crew/skills/crew-providers/SKILL.md` (expects string or null) | Kimi Code model id for implementation and crew's Kimi agents; null uses the CLI's own default, except `security`, which requests `k3.1-pro`. |
| `dev.roles`<br>Layer: both<br>Since: 0.16.6 | Default: `{}`<br>Values: object of role pins; each pin's provider is checked (checked in `plugin/crew/hooks/scripts/crew_config.py`) | Per-role dev pins, as `qa.roles`. |

### `secondOpinion`

| Setting | Default and values | Summary |
|---|---|---|
| `secondOpinion.provider`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `"none"`<br>Values: not validated - read by `plugin/crew/commands/plan.md` (expects string) | Second-opinion provider for plans; `none` is off. |
| `secondOpinion.mode`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `"cli"`<br>Values: not validated - read by `plugin/crew/skills/crew-providers/SKILL.md` (expects string) | How the second opinion is reached. |
| `secondOpinion.model`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/skills/crew-providers/SKILL.md` (expects string or null) | Second-opinion model. |

### `jira`

| Setting | Default and values | Summary |
|---|---|---|
| `jira.project`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/commands/jira-sync.md` (expects string or null) | Jira project key. No consumer found (docs/crew/config-rationale.md). |
| `jira.cloudId`<br>Layer: repo<br>Since: 0.19.10 | Default: `null`<br>Values: not validated - read by `plugin/crew/commands/jira-sync.md` (expects string or null) | Jira cloud id, cached by `/crew:jira-sync`; read by nothing. |

### `obsidian`

| Setting | Default and values | Summary |
|---|---|---|
| `obsidian.vaultPath`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_tracker.py` (expects path or null) | Vault holding the board; falls back to `memory.vaultPath` and must hold `.obsidian/`. |
| `obsidian.boardDir`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_tracker.py` (expects path or null) | Board folder inside the vault (relative, no `..`). |

### `memory`

| Setting | Default and values | Summary |
|---|---|---|
| `memory.mode`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `"repo"`<br>Values: not validated - read by `plugin/crew/skills/crew-memory/SKILL.md` (expects string) | Where memory lives (`repo`, or a vault). |
| `memory.vaultPath`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_recall.py` (expects path or null) | The Obsidian vault used for memory. |

### `context`

| Setting | Default and values | Summary |
|---|---|---|
| `context.enabled`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `true`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_context_watch.py` (expects boolean) | Run the context watcher. |
| `context.warnAt`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `0.4`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_context_watch.py` (expects number) | Fraction of the budget at which the watcher warns, wraps up and auto-clears; default 0.4 since 1.2.40 (was 0.5), an explicit value is kept. |
| `context.reserveTokens`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `0`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_context_watch.py` (expects integer or null) | Tokens held back from the budget; `null` means off. |
| `context.autoClear.enabled`<br>Layer: machine-arms<br>Since: 0.19.10 | Default: `null`<br>Values: `null` \| `true` \| `false` (checked in `plugin/crew/hooks/scripts/crew_autocycle.py`) | Auto-clear after a wrap-up. Only the machine file can arm it (exactly `true`); a repo `false` vetoes it. |
| `context.autoClear.method`<br>Layer: both<br>Since: 0.19.10 | Default: `"auto"`<br>Values: `auto` \| `none` \| `notify` \| `tmux` \| `xdotool` \| `wtype`; per OS: linux: auto, none, notify, tmux, xdotool, wtype; macos: auto, none, notify, tmux; windows: auto, none, notify; windows-bash: auto, none, notify, tmux | How `/clear` is typed. `auto` picks per platform; a method this OS lacks stands auto-clear down. |
| `context.autoClear.delaySeconds`<br>Layer: both<br>Since: 0.19.10 | Default: `3`<br>Values: number (coerced in `plugin/crew/hooks/scripts/crew_autocycle.py`) | Delay before typing; an unusable value warns and reads as 3. |
| `context.autoClear.minHandoffLines`<br>Layer: both<br>Since: 0.19.10 | Default: `5`<br>Values: number (coerced in `plugin/crew/hooks/scripts/crew_autocycle.py`) | Shortest handoff that may be cleared after; a non-number reads as 5. |
| `context.autoClear.onlyRepos`<br>Layer: machine-only<br>Since: 1.0.25 | Default: `null`<br>Values: list of absolute repo paths, or null (coerced in `plugin/crew/hooks/scripts/crew_autocycle.py`) | Narrowing only, machine file only: null narrows nothing, a list arms only those repos, `[]` or a non-list arms nothing. |
| `context.autoClear.onlySessions`<br>Layer: machine-only<br>Since: 1.0.25 | Default: `null`<br>Values: list of session ids, or null (coerced in `plugin/crew/hooks/scripts/crew_autocycle.py`) | As `onlyRepos`, for session ids; with both set, both must match. |
| `context.autoClear.wrapUp`<br>Layer: machine-arms<br>Since: 1.0.334 | Default: `null`<br>Values: `null` \| `true` \| `false` (checked in `plugin/crew/hooks/scripts/crew_autocycle.py`) | Auto wrap-up before auto-clear (T-0017): the warning becomes the wrap-up procedure and the clear waits for its results. Only the machine file arms it (exactly `true`), only where `enabled` is armed; a repo `false` vetoes it. |

### `resume`

| Setting | Default and values | Summary |
|---|---|---|
| `resume.auto`<br>Layer: machine-arms<br>Since: 1.0.40 | Default: `null`<br>Values: `null` \| `true` \| `false` (checked in `plugin/crew/hooks/scripts/crew_resume.py`) | Auto-resume after `/clear` or a manual `/compact`. Only the machine file can arm it (exactly `true`); a repo `false` vetoes it. |

### `humanOnly`

| Setting | Default and values | Summary |
|---|---|---|
| `humanOnly.approve`<br>Layer: human-only opt-out<br>Since: 1.3.9 | Default: `null`<br>Values: `null` \| `true` \| `false` (checked in `plugin/crew/hooks/scripts/crew_humanonly.py`) | The owner's opt-out of `/crew:approve` being human-only. null or `true` keeps it human-only; `false` opts out only from the machine file or an untracked repo file, only after `/crew:confirm-config` twice, and a `true` in either layer vetoes. crew 1.3.27: with an opt-out in force a cli-recorded approval counts (`crew_ticket.cli_approval_allowed`). |
| `humanOnly.promoteMarker`<br>Layer: human-only opt-out<br>Since: 1.3.9 | Default: `null`<br>Values: `null` \| `true` \| `false` (checked in `plugin/crew/hooks/scripts/crew_humanonly.py`) | The same opt-out for the production promote marker `.crew/.approved-<env>-<sha>`, under the same rules. crew 1.3.9: no hook acts on it yet, and no hook today checks who created the marker. |

### `worktrees`

| Setting | Default and values | Summary |
|---|---|---|
| `worktrees.root`<br>Layer: both<br>Since: 1.3.19 | Default: `null`<br>Values: absolute path or null (coerced in `plugin/crew/hooks/scripts/crew_worktrees.py`) | The base directory for this repo's git worktrees, OUTSIDE the repo: they go in `<root>/<repo>-<digest>/<name>`. null is `~/.claude/crew/worktrees`; `~` is expanded, a relative path or one inside the repo is refused (never replaced by the default). It places the worktrees crew places (`/crew:emergency`, `crew_worktrees.py path`) and, once the owner registers the opt-in `WorktreeCreate` hook, the ones Claude Code creates; without the hook Claude Code keeps using `.claude/worktrees/`. |

### `promote`

| Setting | Default and values | Summary |
|---|---|---|
| `promote.deadlineSeconds`<br>Layer: both<br>Since: 1.3.41 | Default: `null`<br>Values: number of seconds, or null (coerced in `plugin/crew/hooks/scripts/_promote_gate.py`) | How many seconds the promote gate (`_promote_gate.py`) may run, counted from the moment its shell began, before it gives up and blocks (a hook that times out is not a block, so the gate stops itself first). null derives it from the guard's hook timeout less a 4 s margin: 16 s of the 20 s row. A number above the timeout less 2 s (18 s of 20) is clamped to that, so the setting can never let the gate outlive its hook; zero, a negative, a string or a boolean reads as null. The hook timeout is the guard's row in the dispatcher's table, not a setting. |

### `verify`

| Setting | Default and values | Summary |
|---|---|---|
| `verify.stopBudgetSeconds`<br>Layer: repo<br>Since: 1.3.158 | Default: `60`<br>Values: whole number of seconds, 1 to 540, or null (coerced in `plugin/crew/hooks/scripts/verify-gate.sh`) | How many seconds the Stop row of the verify gate (`verify-gate.sh`) may spend running rules, cheapest first, before it defers the rest to CI and names them. Default 60, which is what the gate used before the key was settable. A write must be a whole number from 1 to 540 (the Stop hook's timeout less the gate's 60 s margin); anything else is refused, never stored as a value the gate would quietly replace with 60. null removes the setting. Repo file only: what a rule costs is a fact about the checkout. `--all` and `--ci` ignore it. A hand-edited string, boolean or negative reads as 60, never as no limit (a number the writer would refuse, such as 0 or 1e9, is still taken as written). |

### `reaper`

| Setting | Default and values | Summary |
|---|---|---|
| `reaper.enabled`<br>Layer: both<br>Since: 1.3.50 | Default: `false`<br>Values: boolean (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | Whether scheduled and session-start passes of the orphan reaper (`crew_reaper.py --scheduled`) do anything. false by default; a manual `crew_reaper.py` run always works and is a dry run unless given `--apply`. Read from the machine file only: a repo value is ignored, because the reaper ends processes on this machine. |
| `reaper.dryRun`<br>Layer: both<br>Since: 1.3.50 | Default: `true`<br>Values: boolean (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | When true (the default) a scheduled or session-start pass only logs what it would end to `~/.claude/crew/reaper.log`; set false to let it end processes. Only a scheduled pass reads it; a manual run ends processes only with `--apply`. |
| `reaper.spinCpuPct`<br>Layer: both<br>Since: 1.3.50 | Default: `50`<br>Values: percent of one core (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | An orphan is SPINNING when it used at least this percentage of one core over the reaper's short sample (5 s) and is older than `spinMinAgeMin`. A number above 0; anything else reads as 50. |
| `reaper.spinMinAgeMin`<br>Layer: both<br>Since: 1.3.50 | Default: `15`<br>Values: number of minutes (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | Minutes an orphan must be running before the spinning rule (and the self-matching `until pgrep -f` watcher rule) may end it. A number above 0; anything else reads as 15. |
| `reaper.blockedMinAgeHours`<br>Layer: both<br>Since: 1.3.50 | Default: `2`<br>Values: number of hours (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | Hours an orphan using under 1% of a core must be running before it counts as BLOCKED and may be ended. A number above 0; anything else reads as 2. |
| `reaper.protectedRegex`<br>Layer: both<br>Since: 1.3.50 | Default: `null`<br>Values: regular expression, or null (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | A regular expression; a process whose image name or command line matches is never ended, it REPLACES the built-in list (claude, node, MCP servers, ai-connect, psmux/tmux, tailscale, language servers, obsidian, perplexity, vscode, wsl/docker/vm, Defender, ssh). null keeps the built-in list; an invalid expression reads as null. |
| `reaper.intervalMin`<br>Layer: both<br>Since: 1.3.50 | Default: `10`<br>Values: whole number of minutes (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | Minutes between runs of the scheduled task `crew_reaper.py --install-task` creates, and the least gap between two session-start passes. A whole number from 1; anything else reads as 10. The task is never installed by default. |
| `reaper.onSessionStart`<br>Layer: both<br>Since: 1.3.50 | Default: `false`<br>Values: boolean (coerced in `plugin/crew/hooks/scripts/crew_reaper.py`) | When true and `reaper.enabled` is true, the SessionStart context hook starts one detached reaper pass (at most one per `intervalMin`) and does not wait for it. false by default. |

### `emergency`

| Setting | Default and values | Summary |
|---|---|---|
| `emergency.standDown`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `true`<br>Values: not validated - read by `plugin/crew/hooks/scripts/_common.sh` (expects boolean) | Whether a declared incident may stand gates down; `false` forbids it. |
| `emergency.maxTtlMinutes`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `480`<br>Values: integer (coerced in `plugin/crew/hooks/scripts/crew_incident.py`) | Longest incident lifetime; never below `ttlMinutes`. |

### `relay`

| Setting | Default and values | Summary |
|---|---|---|
| `relay.transport`<br>Layer: both<br>Since: 1.3.272 | Default: `"auto"`<br>Values: `auto` \| `ai-connect` \| `internal` | Outbound session relay. `auto` tries AI Connect first and falls back once to internal messaging only on a definite failure to send. Invalid values read as `auto`. |

### `notify`

| Setting | Default and values | Summary |
|---|---|---|
| `notify.provider`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: telegram, teams, none or null; any other value sends nothing (coerced in `plugin/crew/hooks/scripts/crew_notify.py`) | Where notifications go: `telegram`, `teams` or `none` (off). A repo null inherits the machine provider; a repo `none` opts this repo out. |
| `notify.tokenEnv`<br>Layer: machine-only<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_notify.py` (expects string or null) | Name of the environment variable holding the Telegram bot token; null may be filled from the notify skill's `bot_token_env`. Honoured from the machine file only. |
| `notify.chatId`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_notify.py` (expects string or null) | Telegram chat id; null may be filled from the notify skill's `chat_id`, and the skill's example value counts as unset. |
| `notify.events`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `["blocker", "deploy", "question"]`<br>Values: list of event names; an unknown name is dropped with a notice (coerced in `plugin/crew/hooks/scripts/crew_notify.py`) | Events that notify: `deploy`, `question`, and `blocker` (T-0060's four blocker reasons). The pre-1.0 names `gate`, `waiting`, `phase`, `review` and `done` are mapped with a notice. A list is one leaf. |

### `platform`

| Setting | Default and values | Summary |
|---|---|---|
| `platform.os`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_platform.py` (expects string or null) | Detected OS, stamped by platform-sync. |
| `platform.wsl`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_platform.py` (expects boolean or null) | Detected WSL, stamped by platform-sync. |
| `platform.shell`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_platform.py` (expects string or null) | Detected shell, stamped by platform-sync. |
| `platform.windowsHostIp`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `null`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_platform.py` (expects string or null) | Windows host IP seen from WSL. |

### `pm`

| Setting | Default and values | Summary |
|---|---|---|
| `pm.authority`<br>Layer: both, widening warned<br>Since: 0.11.0 or earlier | Default: `"report-only"`<br>Values: `report-only` \| `act` \| `autonomous` | How much the PM may do unasked. A widening is warned about; the two layers combine by precedence. |
| `pm.maxDispatches`<br>Layer: both<br>Since: 0.11.0 or earlier | Default: `3`<br>Values: integer (coerced in `plugin/crew/hooks/scripts/crew_state.py`) | Roles the PM may dispatch in one pass. |

### `graph`

| Setting | Default and values | Summary |
|---|---|---|
| `graph.out`<br>Layer: repo<br>Since: 0.11.0 or earlier | Default: `"graphify-out"`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_state.py` (expects path) | Where the code graph is written. |

### `install`

| Setting | Default and values | Summary |
|---|---|---|
| `install.policy`<br>Layer: both, ratchet<br>Since: 0.19.18 | Default: `"manual"`<br>Values: `manual` \| `ask` \| `auto` (ratchet: narrower layer wins; listed narrowest first) | Whether crew may install a missing prerequisite. |

### `guards`

| Setting | Default and values | Summary |
|---|---|---|
| `guards.profile`<br>Layer: both, ratchet<br>Since: 1.2.62 | Default: `"off"`<br>Values: `off` \| `standard` \| `strict` | One word for the twelve guards: `off` (today's defaults), `standard` or `strict`. Expands per layer; each guard's ratchet then runs on the expanded values. |
| `guards.overrides`<br>Layer: both, ratchet<br>Since: 1.2.62 | Default: `{}`<br>Values: object of guard name to tier (checked in `plugin/crew/hooks/scripts/crew_guards.py`) | `guards.overrides.<guard>`: one guard's tier, replacing the profile's value for it. Each entry is checked against that guard's own tiers; a bad one reads as the floor. |
| `guards.git.allow`<br>Layer: both<br>Since: 1.3.125 | Default: `null`<br>Values: null, `"off"`, `"all"` or a list of git subcommand names (coerced in `plugin/crew/hooks/scripts/crew_gitallow.py`) | The owner's switch that stops crew's command guards blocking or asking on git commands: `"all"` lets a line of only plain git commands past the force-push rule and the promote gate (unless a declared deploy is itself a git command); a list of subcommands (`["commit", "push"]`) lets only those through, with every option they take (listing `push` lets `push --force` through). null or `"off"` changes nothing. Machine file only, and only after `/crew:confirm-config` twice (`crew_confirm_config.py propose --key guards.git.allow --value ...`); a value written any other way, or any later change to the machine file outside crew's config writer, reads as off, and a repo `"off"` or unreadable repo file vetoes it. FAIL-CLOSED ALLOWLIST: a line is exempt only when it is ONE command, exactly `git` with plain literal words (no `$`, backtick, glob, brace, leading `~`, parenthesis, PowerShell expression or `%NAME%`; no separator, redirection, heredoc, continuation or comment, so a chain is judged as before); a git command carrying `-c`, a command to run (`rebase --exec`, `push --receive-pack`, `submodule foreach`, ...) or a `git config` write is never exempt. |

### `production`

| Setting | Default and values | Summary |
|---|---|---|
| `production.databases`<br>Layer: repo<br>Since: 0.19.30 | Default: `[]`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_config.py` (expects list of globs) | Globs naming production databases. |
| `production.hosts`<br>Layer: repo<br>Since: 0.19.30 | Default: `[]`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_config.py` (expects list of globs) | Globs naming production hosts. |
| `production.hours`<br>Layer: machine-only<br>Since: 1.3.271 | Default: `null`<br>Values: null or object with IANA timezone and nonempty ranges of days (mon to sun), start and end (HH:MM) (coerced in `plugin/crew/hooks/scripts/crew_prodwindow.py`) | Protected business hours. Machine file only. Report-only until R-45 wires it. |
| `production.windows`<br>Layer: machine-only<br>Since: 1.3.271 | Default: `[]`<br>Values: list of objects with unique id, offset-aware ISO start and end, and confirmed (by, offset-aware at, sha256 digest of canonical id/start/end JSON) (coerced in `plugin/crew/hooks/scripts/crew_prodwindow.py`) | Owner-confirmed change windows. Machine file only. Protected. Report-only until R-45 wires it. |

### `cloud`

| Setting | Default and values | Summary |
|---|---|---|
| `cloud.awsProfiles`<br>Layer: repo<br>Since: 1.0.25 | Default: `[]`<br>Values: not validated - read by `plugin/crew/hooks/scripts/cloud_guard.py` (expects list of names) | AWS profiles this repo may use. |
| `cloud.awsRegions`<br>Layer: repo<br>Since: 1.0.25 | Default: `[]`<br>Values: not validated - read by `plugin/crew/hooks/scripts/cloud_guard.py` (expects list of names) | AWS regions this repo may use. |
| `cloud.azureSubscriptions`<br>Layer: repo<br>Since: 1.0.25 | Default: `[]`<br>Values: not validated - read by `plugin/crew/hooks/scripts/cloud_guard.py` (expects list of names) | Azure subscriptions this repo may use. |

### `environments`

| Setting | Default and values | Summary |
|---|---|---|
| `environments.nonProd`<br>Layer: repo<br>Since: 1.0.37 | Default: `[]`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_config.py` (expects list of globs) | Terraform targets that are not production and may run unattended. |
| `environments.prodUnattended`<br>Layer: both, ratchet<br>Since: 1.0.37 | Default: `false`<br>Values: `false` \| `true` (ratchet: narrower layer wins; listed narrowest first) | Whether production terraform may run unattended; `true` only when both layers say so. |
| `environments.workflows`<br>Layer: repo<br>Since: 1.1.16 | Default: `{}`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_config.py` (expects object of glob to string) | Deploy workflow globs, each mapped to its environment or `input:<name>`. |
| `environments.preProduction`<br>Layer: repo<br>Since: 1.3.20 | Default: `{}`<br>Values: not validated - read by `plugin/crew/hooks/scripts/crew_preprod.py` (expects object of exact name to {reason, targets}) | Environments labelled production that are not live yet: exact name -> `reason` (+ optional exact `targets`); judged non-production by the cloud guard, with an audit line. |

### `change`

| Setting | Default and values | Summary |
|---|---|---|
| `change.requireForProduction`<br>Layer: both, ratchet<br>Since: 0.19.31 | Default: `false`<br>Values: `true` \| `false` (ratchet: narrower layer wins; listed narrowest first) | Require an approved change request before `/crew:promote production`: a repo may turn it on, never off. |

### `git`

| Setting | Default and values | Summary |
|---|---|---|
| `git.forbiddenTrailers`<br>Layer: both<br>Since: 1.0.328 | Default: `[]`<br>Values: list of trailer tokens (letters, digits and `-`, no `:`) (checked in `plugin/crew/hooks/scripts/crew_trailers.py`) | Commit trailer tokens the owner forbids, reported by `/crew:done`. The two layers combine by union, so a repo can add a token and never remove the machine owner's; a value that is not a list of tokens makes the list unknown, never empty (docs/crew/config-rationale.md). |

### `scope`

| Setting | Default and values | Summary |
|---|---|---|
| `scope.mode`<br>Layer: repo<br>Since: 1.0.25 | Default: `"off"`<br>Values: `off` \| `report` \| `block` \| `auto` | Whether the scope guard enforces a ticket's Touch list; a value outside these fails closed to `block`. |
| `scope.allowCliApproval`<br>Layer: repo<br>Since: 1.0.25 | Default: `false`<br>Values: `false` \| `true` (checked in `plugin/crew/hooks/scripts/crew_ticket.py`) | Whether a CLI-written approval receipt counts; only exactly `true` allows it. `autopilot.approval: self` or `risk` needs it, and `autopilot.mode: plan` or `backlog`, to approve anything. A hand edit by the owner in the repo's `.crew/config.json` (`"scope": {"allowCliApproval": true}`); `crew_config.py --set` refuses it. |

### `load`

| Setting | Default and values | Summary |
|---|---|---|
| `load.caps.idle.agents`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `20` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum agents at idle load. A repo can only lower it. Reported only. |
| `load.caps.idle.lanes`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null`<br>Values: nonnegative integer or null (maxLanes) (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum lanes at idle load. A repo can only lower it. Applies to new work in enforce mode. |
| `load.caps.idle.suites`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `2` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum suites at idle load. A repo can only lower it. Applies to new work in enforce mode. |
| `load.caps.idle.landers`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `1` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum landers at idle load. A repo can only lower it. Reported only. |
| `load.caps.idle.watchers`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `4` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum watchers at idle load. A repo can only lower it. Reported only. |
| `load.caps.busy.agents`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `8` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum agents at busy load. A repo can only lower it. Reported only. |
| `load.caps.busy.lanes`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `2` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum lanes at busy load. A repo can only lower it. Applies to new work in enforce mode. |
| `load.caps.busy.suites`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `1` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum suites at busy load. A repo can only lower it. Applies to new work in enforce mode. |
| `load.caps.busy.landers`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `1` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum landers at busy load. A repo can only lower it. Reported only. |
| `load.caps.busy.watchers`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `2` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum watchers at busy load. A repo can only lower it. Reported only. |
| `load.caps.overloaded.agents`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `3` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum agents at overloaded load. A repo can only lower it. Reported only. |
| `load.caps.overloaded.lanes`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `0` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum lanes at overloaded load. A repo can only lower it. Applies to new work in enforce mode. |
| `load.caps.overloaded.suites`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `0` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum suites at overloaded load. A repo can only lower it. Applies to new work in enforce mode. |
| `load.caps.overloaded.landers`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `0` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum landers at overloaded load. A repo can only lower it. Reported only. |
| `load.caps.overloaded.watchers`<br>Layer: both, ratchet<br>Since: 1.3.337 | Default: `null` (repo), `1` (machine)<br>Values: nonnegative integer (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Maximum watchers at overloaded load. A repo can only lower it. Reported only. |
| `load.mode`<br>Layer: machine-only<br>Since: 1.3.337 | Default: `"warn"`<br>Values: `off` \| `warn` \| `enforce` | Report limits with warn, apply wave and suite limits with enforce, or disable sampling with off. |
| `load.busyCpuPct`<br>Layer: machine-only<br>Since: 1.3.337 | Default: `60`<br>Values: percentage from 0 to 100 (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | CPU use reaches this percentage for busy load. |
| `load.overloadedCpuPct`<br>Layer: machine-only<br>Since: 1.3.337 | Default: `85`<br>Values: percentage from 0 to 100 (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | CPU use reaches this percentage for overloaded load. |
| `load.busyFreeMemPct`<br>Layer: machine-only<br>Since: 1.3.337 | Default: `25`<br>Values: percentage from 0 to 100 (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Free memory falls below this percentage for busy load. |
| `load.overloadedFreeMemPct`<br>Layer: machine-only<br>Since: 1.3.337 | Default: `10`<br>Values: percentage from 0 to 100 (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Free memory falls below this percentage for overloaded load. |

### `autopilot`

| Setting | Default and values | Summary |
|---|---|---|
| `autopilot.mode`<br>Layer: both, stricter wins<br>Since: 1.0.41 | Default: `"off"`<br>Values: `off` \| `plan` \| `backlog` (checked in `plugin/crew/hooks/scripts/crew_autopilot.py`); personal: listed strictest first, the stricter wins | Only the exact strings `plan` (one ticket per run) and `backlog` (L-0541: a goal's tickets in dependency order, inside the caps) arm `/crew:autopilot`; anything else reads as off, with a warning. |
| `autopilot.maxPhases`<br>Layer: both, stricter wins<br>Since: 1.0.41 | Default: `12`<br>Values: positive integer (checked in `plugin/crew/hooks/scripts/crew_autopilot.py`); personal: the smaller wins | Phases one run may take; anything but a positive integer reads as 12, with a warning. |
| `autopilot.deploy`<br>Layer: both, stricter wins<br>Since: 1.0.42 | Default: `"none"`<br>Values: `none` \| `nonprod` \| `all`; personal: listed strictest first, the stricter wins | Where a deploy may run without asking; anything else reads as `none`. |
| `autopilot.approval`<br>Layer: both, stricter wins<br>Since: 1.0.42 | Default: `"risk"`<br>Values: `human` \| `risk` \| `self`; personal: listed strictest first, the stricter wins | Who approves a ticket under autopilot; anything else reads as `human`. `risk` and `self` also need `autopilot.mode: plan` (or `backlog`) and `scope.allowCliApproval: true` (a hand edit of the repo's `.crew/config.json`); a refused `approve` lists each unmet one, with its value as written, the file that holds it and, under `risk`, the spec risk that blocks. |
| `autopilot.questions`<br>Layer: both, stricter wins<br>Since: 1.0.42 | Default: `"risk"`<br>Values: `human` \| `risk` \| `self`; personal: listed strictest first, the stricter wins | Who answers a ticket's open questions under autopilot; anything else reads as `human`. |
| `autopilot.maxAutoReplans`<br>Layer: repo<br>Since: 1.0.339 | Default: `0`<br>Values: non-negative integer (checked in `plugin/crew/hooks/scripts/crew_autopilot.py`) | Successor plans autopilot may start by rejecting an out-of-rounds BLOCK review itself; 0 is off, and anything but a non-negative integer reads as 0, and above 5 as 5, with a warning. |
| `autopilot.ship`<br>Layer: repo<br>Since: 1.0.349 | Default: `"merge"`<br>Values: `pr` \| `merge` | After `/crew:done`: `pr` pushes and opens the PR; `merge` also merges it (a merge commit) once the required checks allow. Anything else reads as `pr`, with a warning. |
| `autopilot.sleep.schedule`<br>Layer: repo<br>Since: 1.0.332 | Default: `null`<br>Values: HH:MM-HH:MM or null (checked in `plugin/crew/hooks/scripts/crew_sleep.py`) | A nightly window, `HH:MM-HH:MM` in machine local time (may cross midnight); inside it the two sleep overrides apply. Anything else is could not tell: only a stricter override applies. |
| `autopilot.sleep.approval`<br>Layer: repo<br>Since: 1.0.332 | Default: `null`<br>Values: `null` \| `human` \| `self` \| `risk` (checked in `plugin/crew/hooks/scripts/crew_sleep.py`) | `autopilot.approval` inside the sleep window; null keeps the day value; anything else counts as human, the strictest, with a warning. |
| `autopilot.sleep.questions`<br>Layer: repo<br>Since: 1.0.332 | Default: `null`<br>Values: `null` \| `human` \| `self` \| `risk` (checked in `plugin/crew/hooks/scripts/crew_sleep.py`) | `autopilot.questions` inside the sleep window; null keeps the day value; anything else counts as human, the strictest, with a warning. |
| `autopilot.sleep.deploy`<br>Layer: repo<br>Since: 1.1.21 | Default: `null`<br>Values: `null` \| `nonprod` \| `none` (checked in `plugin/crew/hooks/scripts/crew_sleep.py`) | `autopilot.deploy` inside the sleep window (L-0654): null keeps the day value, `nonprod` or `none` replaces it; anything else, `all` included, is refused with a warning. Asleep, an effective `all` reads as `nonprod`: production never runs unattended asleep. |
| `autopilot.maxTicketsPerRun`<br>Layer: repo<br>Since: 1.1.21 | Default: `3`<br>Values: positive integer (checked in `plugin/crew/hooks/scripts/crew_autopilot_backlog.py`) | Tickets one goal run (one session) may start; the next one stops the run. Anything but a positive integer reads as 3, with a warning. |
| `autopilot.maxTokensPerSession`<br>Layer: repo<br>Since: 1.1.21 | Default: `2000000`<br>Values: positive integer (checked in `plugin/crew/hooks/scripts/crew_autopilot_backlog.py`) | Input plus output tokens one goal session may spend, each assistant message counted once, before the run stops; a transcript that cannot be read stops too. Anything but a positive integer reads as 2000000, with a warning. |
| `autopilot.maxLanes`<br>Layer: repo<br>Since: 1.1.6 | Default: `null`<br>Values: positive integer or null (checked in `plugin/crew/hooks/scripts/crew_wave.py`) | Lanes one `/crew:autopilot wave` runs at once; null is the resolved `pm.maxDispatches`, a larger value is capped to it and anything but a positive integer reads as it, each with a warning. |
| `autopilot.reviewPolicy`<br>Layer: repo<br>Since: 1.1.6 | Default: `"stop"`<br>Values: `stop` \| `clean-only` \| `fix-and-rereview` | What autopilot does with a review verdict. A wave lane: `stop` ends at the first verdict, `clean-only` takes a CLEAN round on to the done checks, `fix-and-rereview` fixes within the ledger's rounds. A single-ticket run (T-0067): only `fix-and-rereview` acts, fixing a non-final FINDINGS round's BLOCK and FIX lines itself (the `fix` phase) and re-reviewing. Anything else reads as `stop`, with a warning; no setting accepts a review. |

### `tickets`

| Setting | Default and values | Summary |
|---|---|---|
| `tickets.baseBranch`<br>Layer: repo<br>Since: 1.0.158 | Default: `null`<br>Values: branch name or null (checked in `plugin/crew/hooks/scripts/scope_base.py`) | The branch ticket branches are cut from; null tries origin/HEAD's target, then origin/main, then main. A value that is not a branch name, or names no commit, makes the scope base could not tell. |

### `route`

| Setting | Default and values | Summary |
|---|---|---|
| `route.enabled`<br>Layer: both<br>Since: 1.0.42 | Default: `false`<br>Values: `false` \| `true` (checked in `plugin/crew/hooks/scripts/crew_route.py`) | Route plain-text prompts to `/crew:` commands; only the JSON value `true` arms it. |

### `unattendedCloud`

| Setting | Default and values | Summary |
|---|---|---|
| `unattendedCloud.aws.readOnly.profile`<br>Layer: machine-only<br>Since: 1.1.10 | Default: `null`<br>Values: profile name, or null (coerced in `plugin/crew/hooks/scripts/crew_unattended.py`) | The AWS profile an unattended run exports credentials from (`aws configure export-credentials`); it must yield temporary credentials. Machine file only. |
| `unattendedCloud.aws.readOnly.identity`<br>Layer: machine-only<br>Since: 1.1.10 | Default: `null`<br>Values: ARN prefix ending in `/`, or null (coerced in `plugin/crew/hooks/scripts/crew_unattended.py`) | The assumed-role ARN prefix STS must report for that profile, ending in `/`; null refuses every launch. Machine file only. |
| `unattendedCloud.aws.readOnly.region`<br>Layer: machine-only<br>Since: 1.1.10 | Default: `null`<br>Values: region, or null (coerced in `plugin/crew/hooks/scripts/crew_unattended.py`) | The AWS region the unattended run gets; null is `us-east-1`. Machine file only. |
| `unattendedCloud.aws.nonProd`<br>Layer: machine-only<br>Since: 1.1.10 | Default: `{}`<br>Values: object: environment name -> {profile, identity, region?} (checked in `plugin/crew/hooks/scripts/crew_unattended.py`) | Environment name -> `{profile, identity, region?}` (region optional, default `us-east-1`) for `launch --environment NAME`; usable only where the repo's `environments.nonProd` agrees. Machine file only. |

### `verifyTrust`

| Setting | Default and values | Summary |
|---|---|---|
| `verifyTrust.autoOwners`<br>Layer: machine-only<br>Since: 1.3.279 | Default: `[]`<br>Values: list of objects with owner (host/owner), optional under (list of paths) and optional branch (default main) (coerced in `plugin/crew/hooks/scripts/crew_config.py`) | Owners whose repos the verify gate trusts when the verify map matches main. Machine file only, hand-edited. Read by nothing until CLDDEV-33. |

## Coming (not in code yet)

Keys from approved tickets that have not landed. Each moves into the table above when its ticket lands, because it is then in the code; a test fails until it does (`test_no_coming_key_is_in_code`).

### T-0030

| Setting | Default and values | Summary |
|---|---|---|
| `coord.ttlMinutes`<br>Change: new key<br>Layer: set when T-0030 lands | Default: 30 | Lifetime of a cross-session coordination claim (1-10080). |
| `coord.channel`<br>Change: new key<br>Layer: set when T-0030 lands | Default: set when T-0030 lands | Where sessions coordinate. |

### T-0050

| Setting | Default and values | Summary |
|---|---|---|
| `scope.allowCliApproval`<br>Change: changes layer<br>Layer: both, stricter wins | Default: false | Becomes settable in the global file, the stricter layer winning, once its reader (`crew_ticket.cli_approval_allowed`) reads the global layer in a harness-only follow-up to T-0050. |
