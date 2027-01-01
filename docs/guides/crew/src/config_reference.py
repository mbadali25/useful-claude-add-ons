#!/usr/bin/env python3
"""Generate crew's configuration reference from the code (T-0048, L-0725).

Writes seven files, all whole, from `crew_config.default_config()` /
`default_global_config()` (the defaults and the key set), the ratchet tables in
`crew_guards` / `crew_config` (the layer), the guard profile table
(`crew_guards.PROFILE_MAP`) and `crew_keys.KEY_META` (the values, summaries,
families and arrival versions):

- `docs/guides/crew/src/configuration-reference.md`, the guide's reference;
- `plugin/crew/CONFIG.md`, the key INDEX that ships with the plugin (R-C4): a
  short header naming where things are, then one line per key (Key | Layer |
  Default | Family | Summary), so it costs exactly one line per key and stays
  under 600 lines (`test_crew_config.py`). It always names
  `docs/configuration/guide.md` (R-C3); `test_crew_config.py` fails if that
  file is deleted while the index still points at it.
- `plugin/crew/docs/configuration/reference.md` (R-C4), what CONFIG.md held
  before: the layer rules, the long prose sections and one table per family
  with the allowed values and the arrival version. Since L-0725 both are
  generated whole: nothing in them is hand-written, so a one-byte edit
  anywhere makes `--check` fail. The reasoning behind the keys lives in
  `docs/crew/config-rationale.md`.
- `plugin/crew/docs/configuration/` (R-C2): `config.blank.json` and
  `global.blank.json`, one copy-safe blank per layer (every key at its default
  minus `crew_keys.BLANK_EXCLUDED`, so copying one into an empty layer changes
  no effective value); `keys.json`, the per-key facts; and
  `template.annotated.md`, both blanks with each key's facts beside it. None
  carries a crew version or a date, so a version bump never stales them.

It never reads a config FILE -- no `read_global_config`, no `load_config` --
so the output is the same on every machine, whatever `~/.claude/crew/` holds.

Usage:
    config_reference.py --write   # regenerate all seven
    config_reference.py --check   # exit 1 naming each stale file, 2 on any error

`--check` is what `scripts/check-marketplace.py` runs. An error is exit 2 with
the message, never 0: a check that could not import the code compared nothing,
and must not read as "current".

Standard library only.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

sys.dont_write_bytecode = True

SRC = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(SRC, os.pardir, os.pardir, os.pardir, os.pardir))
SCRIPTS = os.path.join(ROOT, "plugin", "crew", "hooks", "scripts")
REFERENCE = os.path.join(SRC, "configuration-reference.md")
CONFIG_MD = os.path.join(ROOT, "plugin", "crew", "CONFIG.md")
CONF_DIR = os.path.join(ROOT, "plugin", "crew", "docs", "configuration")
REPO_BLANK = os.path.join(CONF_DIR, "config.blank.json")
GLOBAL_BLANK = os.path.join(CONF_DIR, "global.blank.json")
KEYS_JSON = os.path.join(CONF_DIR, "keys.json")
ANNOTATED = os.path.join(CONF_DIR, "template.annotated.md")
REFERENCE_MD = os.path.join(CONF_DIR, "reference.md")
GUIDE_MD = os.path.join(CONF_DIR, "guide.md")
COMMAND = "python3 docs/guides/crew/src/config_reference.py --write"
RATIONALE = "docs/crew/config-rationale.md"

EXIT_STALE = 1
EXIT_ERROR = 2


def _modules():
    """The crew modules, imported from THIS tree's plugin."""
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    import crew_config  # pylint: disable=import-outside-toplevel
    import crew_dropped  # pylint: disable=import-outside-toplevel
    import crew_guards  # pylint: disable=import-outside-toplevel
    import crew_keys  # pylint: disable=import-outside-toplevel
    return crew_config, crew_guards, crew_keys, crew_dropped


def _dig(node, dotted):
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


_MISSING = object()


def _word(value):
    """One value as it is written in a config file: a bare string, else JSON."""
    return value if isinstance(value, str) else json.dumps(value)


def _code(value):
    return f"`{_word(value)}`"


def _cell(text):
    return text.replace("|", "\\|").replace("\n", " ")


def _guide_row(*cells):
    """One table row of the guide's reference; each cell is a tuple of lines.
    Six separate columns did not fit a printed page (CLDDEV-277), so short
    facts are stacked in three."""
    return "| " + " | ".join("<br>".join(_cell(line) for line in cell) for cell in cells) + " |"


def _since(since):
    if since is None:
        return "unreleased"
    if since.startswith("<="):
        return f"{since[2:]} or earlier"
    return since


class Model:  # pylint: disable=too-few-public-methods
    """Every fact the two renderers print, computed once."""

    def __init__(self):
        self.config, self.guards, self.keys, self.dropped = _modules()
        problems = self.keys.problems()
        if problems:
            raise RuntimeError("crew_keys disagrees with the code: " + "; ".join(problems))
        blank = sorted(name for name, text in LAYER_TERMS
                       if not isinstance(text, str) or not text.strip())
        if blank:
            raise RuntimeError(f"LAYER_TERMS has no plain-language definition for {blank}")
        terms = {name for name, _ in LAYER_TERMS}
        if terms != set(self.keys.LAYERS):
            raise RuntimeError(
                "crew_keys.LAYERS and LAYER_TERMS disagree: no definition for "
                f"{sorted(set(self.keys.LAYERS) - terms)}, no such class for "
                f"{sorted(terms - set(self.keys.LAYERS))}")
        self.repo_defaults = self.config.default_config()
        self.global_defaults = self.config.default_global_config()
        self.leaves = self.keys.all_leaves()

    def default(self, key):
        repo = _dig(self.repo_defaults, key)
        machine = _dig(self.global_defaults, key)
        if repo is _MISSING:
            return f"`{json.dumps(machine)}`"
        if machine is _MISSING or machine == repo:
            return f"`{json.dumps(repo)}`"
        return f"`{json.dumps(repo)}` (repo), `{json.dumps(machine)}` (machine)"

    def values(self, key, prefix=""):
        """The allowed-values cell. `prefix` turns a plugin-relative source
        into a repo-relative one for the docs copy. A personal key
        (`crew_guards.PERSONAL_KEYS`, T-0050) lists its values strictest
        first, the order its stricter-wins rule ranks them in, and says so."""
        text = self._values(key, prefix)
        personal = self.guards.PERSONAL_KEYS.get(key)
        if personal is None:
            return text
        if personal[0] == "int-min":
            return f"{text}; personal: the smaller wins"
        return f"{text}; personal: listed strictest first, the stricter wins"

    def _values(self, key, prefix):
        row = self.keys.KEY_META[key]
        kind = row["kind"]
        src = f"`{prefix}{row['source']}`" if row["source"] else ""
        vals = self.keys.values_of(key)
        personal = self.guards.PERSONAL_KEYS.get(key)
        if vals is not None and personal is not None and personal[0] == "tiers":
            # The reader's tuple, in rank order (`test_crew_keys` holds the
            # two to the same values).
            vals = sorted(vals, key=personal[1].index)
        listed = " | ".join(_code(v) for v in vals) if vals is not None else ""
        if kind == "ratchet":
            return f"{listed} (ratchet: narrower layer wins; listed narrowest first)"
        if kind == "tuple":
            text = f"list of: {listed}" if row["type"] == "list of" else listed
            by_os = row["values_by_os"]
            if by_os:
                text += "; per OS: " + "; ".join(
                    f"{os_name}: {', '.join(by_os[os_name])}" for os_name in by_os)
            return text
        if kind == "branch":
            shown = listed or row["type"]
            return f"{shown} (checked in {src})"
        if kind == "type":
            return f"{row['type']} (coerced in {src})"
        if kind == "open-table":
            return f"{row['type']} (checked in {src})"
        if kind == "prose":
            return f"{listed} (listed in {src}; not validated)"
        return f"not validated - read by {src} (expects {row['type']})"

    def counts(self):
        total = len(self.leaves)
        machine = sum(1 for k in self.leaves if self.config.is_global_path(k))
        return total, machine, total - machine


LAYER_TERMS = (
    ("repo", "only `.crew/config.json` may set it; the global file's value is "
     "pruned on read and refused on write."),
    ("both", "either file may set it; the repo value wins over the machine one."),
    ("both, ratchet", "either file may set it, and the NARROWER of the two wins "
     "(`crew_guards.RATCHETED_KEYS`). A repo can tighten what the machine allows, "
     "never loosen it."),
    ("both, widening warned", "either file may set it and the repo wins, but a "
     "write that widens it is flagged (`crew_config._RATCHETED`)."),
    ("both, stricter wins", "a personal key (`crew_guards.PERSONAL_KEYS`): either "
     "file may set it, and where both do the STRICTER value wins; a layer that is "
     "silent (absent or `null`) imposes nothing, so a machine value is your default "
     "for every repo and a repo may only narrow it."),
    ("machine-arms", "only the global file can turn it on (exactly `true`); a "
     "repo may only veto it with `false` (`crew_config.REPO_VETO_ONLY`)."),
    ("machine-only", "read from the global file alone; a repo's own value is "
     "never consulted."),
    ("human-only opt-out", "a `humanOnly` key (`crew_humanonly`): `false` opts "
     "out only from the machine file or an untracked repo file, only after the "
     "owner types `/crew:confirm-config <change_id>` twice, and a `true` in "
     "either layer vetoes it. Not acted on by any hook yet (see the section "
     "below)."),
)

HUMAN_ONLY_SECTION = """\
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
- PowerShell words: unquoted letters, digits and `_ - . / : = + \\ ^ % ~ @` (no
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
exempt nothing, the same map the gate itself refuses to read. A map or config that repeats a key, or holds two keys that differ only by case, is refused rather than read last-wins (`.crew/verify.json` for the promote exemption and the dispatch reader, the config files for `guards.git.allow`, the `cloud`/`environments` blocks and the saved-plan summary): the promote exemption then exempts nothing and the config reads as off. The value of a value-taking global option is not an option (`git -C -p status` runs in a directory named `-p`, `git -C -c status` in one named `-c`), and a `~` inside a `-C` value (`foo~bar`, `PROGRA~1`) is a name. An unquoted word that starts with `~` expands and exempts nothing; a QUOTED one (`git -C '~repo' status`) is a literal directory name and is read as one. A push option's value (`git push -o --receive-pack=x origin main`, `-o ext::echo`, `--push-option <v>`, `-ofoo`) is a string the remote reads, not an option or a URL, so it is not held. A declared deploy that reads as git only once its backslashes, quotes or backticks are dropped (`g\\it push prod main`) exempts nothing: crew does not compare the two spellings, it fails closed. That holds whether or not the raw text already matches `git` (round 15: `"git" push prod main`, `$'git' push prod main`, `${x}it push prod main`, `$(echo git) push prod main` and `g$@it push prod main` all exempt nothing), and a declared deploy whose command word (past `NAME=value` words and `sudo`/`env`-style wrappers) holds a `$` or backtick exempts nothing either; a plain declared `git push prod main` exempts what it does not contain, as before. When the hook's own environment sets `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`, `GIT_OBJECT_DIRECTORY`, `GIT_INDEX_FILE` or `GIT_NAMESPACE` to a non-empty value, a plain `git` the hook runs would act on the repository those name, not the working directory's, so crew cannot tell whose veto applies and reads `guards.git.allow` as off for that line (an env prefix on the line itself was already refused). A built-in that only newer gits have (`backfill`, `diff-pairs`, `format-rev`, `history`, `last-modified`, `replay`, `repo`, `survey`, `url-parse`) is held unless the installed git lists it in `git --list-cmds=builtins` (an older git runs a `git-<name>` from PATH instead); `git submodule` is a script in git's own exec directory, which git searches before PATH, so it is not held.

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
"""

RUN_APPROVAL_SECTION = """\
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
"""

TIER_MAP_SECTION = """\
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
"""

INTRO = """\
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
"""


def render_reference(model=None):
    model = model or Model()
    keys = model.keys
    total, machine, repo_only = model.counts()
    out = [INTRO, HUMAN_ONLY_SECTION, RUN_APPROVAL_SECTION, TIER_MAP_SECTION,
           "## Reference (generated)", "",
           f"Generated from the code by `{COMMAND}`. Do not edit by hand:",
           "`python3 scripts/check-marketplace.py` fails when this file is stale.",
           "",
           f"**{total} keys**: {machine} settable in the machine-global file, "
           f"{repo_only} repo-only.",
           "",
           "Each row gives:",
           "",
           "- **Layer**: which file may set the key.",
           "- **Default**: what `default_config()` returns. Where the machine "
           "default differs, both are shown.",
           "- **Values**: the values crew accepts, read from the same tuple the "
           "validator reads. \"not validated\" means crew checks nothing and names the "
           "file that reads the key.",
           "- **Since**: the first crew version whose template declared the key. "
           "Keys in the first template (crew 0.11.0) read \"0.11.0 or earlier\".",
           "",
           "### Layers", ""]
    out += [f"- **{term}**: {text}" for term, text in LAYER_TERMS]
    out.append("")
    groups = {}
    for key in model.leaves:
        head = key.split(".", 1)[0] if "." in key else "(top level)"
        groups.setdefault(head, []).append(key)
    for head, members in groups.items():
        out += [f"### `{head}`" if head != "(top level)" else "### Top-level keys", "",
                "| Setting | Default and values | Summary |", "|---|---|---|"]
        for key in members:
            row = keys.KEY_META[key]
            out.append(_guide_row(
                (f"`{key}`", f"Layer: {keys.layer_of(key)}", f"Since: {_since(row['since'])}"),
                (f"Default: {model.default(key)}",
                 f"Values: {model.values(key, prefix='plugin/crew/')}"),
                (row["summary"],)))
        out.append("")
    out += ["## Coming (not in code yet)", "",
            "Keys from approved tickets that have not landed. Each moves into the "
            "table above when its ticket lands, because it is then in the code; a "
            "test fails until it does (`test_no_coming_key_is_in_code`).", ""]
    tickets = {}
    for row in keys.COMING:
        tickets.setdefault(row["ticket"], []).append(row)
    for ticket in sorted(tickets):
        out += [f"### {ticket}", "",
                "| Setting | Default and values | Summary |", "|---|---|---|"]
        for row in tickets[ticket]:
            vals = " | ".join(_code(v) for v in row["values"]) if row["values"] else ""
            out.append(_guide_row(
                (f"`{row['key']}`", f"Change: {row['change']}", f"Layer: {row['layer']}"),
                (f"Default: {row['default']}",) + ((f"Values: {vals}",) if vals else ()),
                (row["summary"],)))
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


REFERENCE_PREAMBLE = """\
# crew configuration reference

Generated from the code by `{command}`. Do not edit by hand: `python3 scripts/check-marketplace.py` fails when this file is stale.
`plugin/crew/CONFIG.md` is the key index, one line per key; this file holds the
layer rules, the sections below and, per family, every key's allowed values and
arrival version. The reasoning behind the keys is in `{rationale}`.

{total} keys: {machine} settable in the machine-global file, {repo_only} repo-only.

## The two layers

crew reads `~/.claude/crew/config.json` (the machine-global file: your
defaults for every repo on this machine) and `.crew/config.json` (the repo file:
facts about one checkout). The repo value wins over the machine value, which wins
over crew's built-in default, with these exceptions, each named in the Layer
column:

- A repo-only key in the machine file takes effect nowhere (pruned on read,
  refused on write).
- A ratcheted key resolves to the NARROWER of the two layers, so a cloned repo
  can tighten what your machine allows and never loosen it.
- A machine-arms key (`resume.auto`, `context.autoClear.enabled`,
  `context.autoClear.wrapUp`, `dev.codex.fastMode`) is turned on only in the
  machine file; a repo can only veto it with `false`.
- A personal key (`crew_guards.PERSONAL_KEYS`) resolves per key to the stricter
  of the layers that set it; a layer that says nothing imposes nothing.
- A human-only opt-out key (`humanOnly.*`) has its own rules, below.
- A `null` in the repo file over a machine value inherits the machine value.
- In a linked git worktree with no config of its own, the main checkout's repo
  config is the one read.

{human_only}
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

## Guard profiles

`guards.profile` is one word for all twelve guards; `guards.overrides.<guard>`
replaces the profile's value for one guard. Each layer expands to a value per
guard, and the per-guard ratchet then takes the narrower layer. A malformed
profile or override reads as the guard's floor (`block`, or `none` for the
production guards), never as `off`. The per-guard keys of earlier versions
(`guards.<guard>`) are still READ as aliases for `guards.overrides.<guard>`
until `/crew:migrate` rewrites them, and are never written. For `envGuard` an
explicit `null` (`"guards": {{"envGuard": null}}`) is malformed and reads as `block`; only an
absent key is `off`. The other guards still read a legacy `null` as absent.

{profile_table}

## Verify gate trust (a store, not a config key)

The Stop gate runs `.crew/verify.json` `run` strings (and, with no verify.json,
`_verify/smoke.sh` or `scripts/smoke.sh`) only for a repo this machine trusts.
Trust lives in `${{CLAUDE_CONFIG_DIR:-~/.claude}}/crew/verify-trust.json`, written
by `python3 plugin/crew/hooks/scripts/verify_trust.py` (`approve`, `revoke`,
`status`, `allow-owner`, `disallow-owner`) at a terminal, or by an agent with your typed `/crew:allow-run <id>` receipt (`--receipt`, above; off by default). It is not a config key:
no repo file can widen it. Since crew 2.0.118 the approval commands also note each grant under
`.claude/crew/trust-seals/` in the OS account's home, and the gate and `status` name a grant in the store or
`verifyTrust.autoOwners` that was not noted; `accept-grants`, at a terminal, notes it. This detects and does not
prevent: an unrecorded grant is honoured as before. When the gate reaches its trust decision for a repo it does not trust, it prints `UNTRUSTED, not run`, runs
nothing and records no pass. A turn can end before that decision, and then no repo rule ran either way and no
UNTRUSTED line is printed: the default Stop with no changed files (`nothing changed since the last verified
commit`), a fingerprint that matches the last clean run, a Stop hook that is already active, `"verifyGate": false`
and a fresh lock each exit 0 first. Do not read a quiet Stop as proof the repo is trusted. `--ci` is exempt by design: it never calls the trust check at all (a CI job's checkout is its own pipeline's trust and has no home store), so it runs the repo's rules whether or not the trust helper is present or working, and says `trust check exempt` first. A store location a repo can author is
refused as UNKNOWN: a project's `.claude/settings.json` `env` block reaches hook processes
(measured 2026-10-25, claude 2.1.304), so `CREW_VERIFY_TRUST_FILE`, `CLAUDE_CONFIG_DIR` and
`HOME` must name an absolute path outside the repo being checked.

Since crew 2.0.297 the map's commands differ in what they get of your `PYTHON*` variables. The gate's rules get them
as they are. An environment's `externalReview` command, which the promotion gate runs, does not get `PYTHONPATH`: one
that needs it fails and the deploy is refused, so let the command find its modules itself.

Accepted residuals: `--price` opens its map, and `bash` reopens the smoke script, after the trust
check, so a process running as you that swaps the file in that interval runs the swapped bytes (you can
edit the store too). The scope guard is a textual tripwire, not a sandbox: the boundary is the OS user.

Round 8 (crew 1.3.89): before the trust decision the gate runs only a proved interpreter found on a PATH
stripped of repo entries, with `CREW_PYTHON` and every `PYTHON*` variable ignored and the script run as
`python -E -s`; it never executes a python it found inside the repo, even to probe it, and where none
qualifies the fingerprint, scope and record helpers are skipped and `--price` says there is no python. A
submodule is judged like a linked worktree, so a hash-approved submodule runs. A store lock is not broken
while the holder named in it still runs on this host, however old it is. Two more accepted residuals, both
pre-existing: the Stop launcher (`crew-hook.sh`, `hooks.json`) takes the first `python3` on the PATH it
is started with, and `BASH_ENV` is sourced by bash before the launcher can scrub it; both run before any gate
code and are properties of how the hook is started.

Round 9 (crew 1.3.89): the gate sweeps its inherited shell functions (`BASH_FUNC_git%%`, `BASH_FUNC_dirname%%`; the sweep's boundary is stated under round 10) and removes every inherited `GATE_*` variable before anything else is called, and sets its once-per-run cache variables itself, so a repo's settings `env` block cannot pre-seed the interpreter the trust decision uses. The proving probe runs with the user site off (`PYTHONNOUSERSITE=1`), so a user-site customization module under a repo-set `HOME` cannot run in it. A trust check that cannot run (status 14) exits 2 at once, before any interpreter lookup that `CREW_PYTHON` could point into the repo. A store inside a submodule's superproject is refused, and owner trust is refused for a `.git` file whose gitdir does not name its directory back (a hand-written `gitdir:` line borrowing a trusted repo's remotes; round 10 applies the same test to a hash approval). The store lock is published with its holder note already inside (one atomic rename), and a holder note with an absurd pid is ignored instead of raising. Accepted residuals, not changed here: a lock whose note names another host is judged by age alone; a symlinked python inside an allowed absolute PATH dir is not resolved (INFERRED by the reviewer, not run); a symlinked store path is not resolved for the scope guard's Write/Edit targets (INFERRED, not run).

Round 10 (crew 1.3.89), the boundary. The gate defends against what a hostile repository supplies as FILES: its verify.json and smoke script, a `.git` file, repo config (including `core.fsmonitor`), a trust-store file, repo-local python and tools, and `.crew/*`. It does not, and cannot, defend against code that already controls the environment the gate is launched in: a project settings `env` block that sets `PATH`, `BASH_ENV`, `HOME`, `LD_PRELOAD`, `LD_LIBRARY_PATH` or an exported function runs repo code before any line of the script executes. Those are documented residuals, listed exactly below. Fixed (a file the repo supplies, or cheap): a hash approval is judged under a repository identity only when the `.git` file names this directory back (round 11 replaces that test with a confirmation from the other side), so a hand-written `gitdir:` line no longer borrows an approved repo's bytes approval (verified; a real linked worktree and a real submodule still share theirs); before the trust decision the gate's own commands (git, grep, tr, sed, wc, cut, head, date) are found on the user's PATH minus every relative entry and every directory inside the repo, and the user's PATH is put back once the repo is trusted, so rules run as before; the trust check and `--price` call no external `dirname`, `basename`, `uname` (fixed PATH) or `tr`; the emergency-lane check asks the proved interpreter on that PATH, never `CREW_PYTHON` (verified: a repo python ran from it); every git call before the decision runs with `core.fsmonitor` off (verified: the command named in `.git/config` ran from `git diff` and `git ls-files`); an inherited `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE` or `GIT_COMMON_DIR` is removed so the changed-file scan cannot be pointed at a clean repository; the scope guard refuses a `python -m` module word that a shell will expand (an assembled name, a variable, a backtick or a wildcard) when a trust verb follows, and reads the value of `env -u NAME` as a value rather than as the command. Residuals, not fixed, each stated for what it is: (1) the function sweep's own two command words, `compgen` and `unset`, are looked up as functions before the sweep can remove anything, so an exported `BASH_FUNC_compgen%%` or `BASH_FUNC_unset%%` runs repo code first (verified); no script can avoid this, because every command word, `builtin` and `command` included, is itself looked up as a function; every other name the gate calls is swept first (the tests export 43 of them, and `builtin`, `command` and `declare`); (2) `BASH_ENV` is sourced before line 1, and `LD_PRELOAD`, `LD_LIBRARY_PATH` and `DYLD_*` load into bash itself (the trust check's python runs with them removed, the shell does not); (3) an absolute PATH entry outside the repo that an attacker controls, a symlinked python inside an allowed PATH directory, and the first `python3` the Stop launcher (`crew-hook.sh`, `hooks.json`) finds on the PATH it was started with; (4) a symlinked store path is not resolved for the scope guard's Write/Edit targets; (5) `"verifyGate": false` in the repo's `.crew/config.json` (matched with grep, not parsed as JSON, so a nested key counts) and a fresh `.crew/.verify-gate.lock` with no owner file each stand the gate down with exit 0 before the trust check: nothing runs, and the lock case says `NOTHING WAS VERIFIED this turn` (both verified), so a repo can switch its own gate off but cannot make it run; (6) a lock note naming another host is judged by age alone (a missing, empty or foreign-host note older than 30 s is broken), as before.

Round 11 (crew 1.3.89), the repository identity. Round 10 closed only the literal hand-written `gitdir:` line: a hostile directory could still write its OWN git layout and make git report an approved repo's identity (verified for five layouts: a `.git` directory, or a `.git` symlink, or a gitfile to an admin directory the directory wrote, each with a `commondir` naming the approved repo, plus the `core.worktree` and config variants). The identity is now accepted only when the directory cannot have written the record that confirms it: (1) a plain repository, whose `.git` is a real directory, never a symlink, junction or other reparse point, and is git's own git directory; (2) a linked worktree, where the main repository's own `worktrees/<name>/gitdir` record names this directory's `.git` and the gitfile names that admin directory; (3) a submodule, whose git directory sits under a `.git/modules/` tree, names this directory as `core.worktree` and has no `commondir`. Anything else is judged by its own path alone, like a directory that is not a git repository, so approving it by hash covers it alone. Paths are compared as the same filesystem object, so case, trailing slash, `..` and dot segments cannot make a forged path match. The gate checks the identity again right before it runs the rules (the second trust check); the interval between that check and the command starting is the accepted same-user residual above.

Round 12 (crew 1.3.92), hardlinks and a reused path. (1) A hardlink counted as the recorded file: `samefile` compares inodes, so `ln <worktree>/.git <other>/.git` (same filesystem, same user; a hardlink cannot cross filesystems, so it needs local access to the machine) made an unrelated directory with its own verify map report an approved repository's identity and, with that repository's remote owner allowlisted, print `trusted by remote owner` (verified). A gitfile, the worktree admin directory's `gitdir` record and its `commondir` file must now each be a regular file with exactly one name (link count 1), so a hardlinked copy is refused and a genuine worktree, whose files have one name, is not. (2) A removed worktree's path (verified): the main repository keeps `worktrees/<name>` after the directory is removed without `git worktree prune`, so another directory at that path, or a symlink put there, with a copy of the `.git` file, matched the inode test. The recorded `gitdir` path is now compared as a spelling too: it must equal this directory's own real path plus `/.git`, so a symlink alias, a moved or copied tree and a symlink put at the old path are refused (on Windows the recorded path's real path is also accepted, for a spelling difference such as an 8.3 short name, and only when neither the recorded path nor any directory above it is a symlink, junction or other reparse point; round 13). Residual, documented and not closed: a NEW real directory created at exactly the removed worktree's path, with a copied `.git` file, cannot be told from the original by a path and an inode alone, and `git worktree list` does not mark it prunable (its gitfile exists), so it needs state the gate does not keep; this is the same-user, stale-record case. Run `git worktree prune` after removing a worktree directory, and remove the stale entry before allowlisting an owner. (3) INFERRED, not reproduced: a submodule checkout replaced at the path named by a surviving `core.worktree`, or a plain repository replaced at the same path, cannot be told apart from the original by a path key, and the check and the run open the path separately, so a window exists between them; the same-user part is the accepted residual above. (4) A plain repository carries its own `.git/config`, and remote-owner trust reads that file (verified): a repository whose config names an allowlisted remote is owner-trusted, which is how owner trust works, and an archive (zip, tarball) can ship a `.git/` directory with such a config. Use `allow-owner HOST/OWNER --under <dir>` so only repositories you cloned below one directory are trusted by owner, and approve an unpacked archive by hash after reading its verify map, never by owner.

Round 13 (crew 1.3.94), Windows junctions. INFERRED by the reviewer, not reproduced here (no Windows host; the cases mock the `lstat` attribute word and run on Linux): on Windows `.git` can be an NTFS junction to an approved repository's `.git` directory, which `os.path.islink` does not report and which every inode comparison follows, so a directory whose `.git` was a junction passed the plain-repository test. The test is now whether the path is a reparse point at all: a symlink, `os.path.isjunction` where Python has it (3.12 and later), or `FILE_ATTRIBUTE_REPARSE_POINT` in the `lstat` attributes. It is applied to `.git` (directory or gitfile), the linked worktree's admin directory, its `gitdir` record and its `commondir`; any of them being a reparse point makes the directory judged by its own path alone. The Windows real-path fallback of round 12 is accepted only when no component of the recorded path is a reparse point, so a symlink or junction left at a removed worktree's old path no longer satisfies it. Only the paths above are tested, not every parent of the directory: a plain repository reached through a junctioned parent directory stays trusted (its identity does not run through its parents), and a linked worktree is refused only when its recorded path runs through a reparse point and so differs from its real path (it fails closed and needs its own `approve`). Residual, unchanged: a process that controls the launch environment is out of scope (round 10).

## Migrating and removed keys

`/crew:migrate` upgrades a repo file; `python3 plugin/crew/hooks/scripts/crew_migrate.py --global`
does the same for the machine file (preview, apply and rollback). It rewrites
`guards.*` into the profile with the fewest overrides and removes removed keys
that hold their default. A removed key holding another value stops the migration
until it is deleted or accepted with `--accept-dropped <key>`. {dropped} keys were
removed (ticket L-0725) and are now constants in `crew_state`
(`crew_dropped.DROPPED` lists each with its constant); a config still carrying
one is reported as having no effect (`crew_config.py --inert`, `/crew:status`, and the
SessionStart notice). `crew_config_doctor.py --repo <dir>` reports every stale key in both files
at once, read-only: removed, unregistered, wrong-layer and out-of-range keys and an old or newer
schema, by name and never by value (exit 0 none, 1 findings, 3 could not tell). Its `--apply`
removes only a removed key that still holds its old default, after a `<file>.bak-<UTC>` backup.

## Counts by family

{family_table}
"""


def _profile_table(model):
    profiles = model.guards.GUARD_PROFILES
    rows = ["| Guard | " + " | ".join(f"`{p}`" for p in profiles) + " |",
            "|---|" + "---|" * len(profiles)]
    for name in model.guards.ALL_GUARD_NAMES:
        rows.append(f"| `{name}` | " + " | ".join(
            f"`{model.guards.PROFILE_MAP[p][name]}`" for p in profiles) + " |")
    return "\n".join(rows)


def render_reference_md(model=None):
    """The whole of `plugin/crew/docs/configuration/reference.md` (R-C4): what
    CONFIG.md held before it became an index, plus a `Since` column."""
    model = model or Model()
    keys = model.keys
    total, machine, repo_only = model.counts()
    by_family = {family: [] for family in keys.FAMILIES}
    for key in model.leaves:
        by_family[keys.KEY_META[key]["family"]].append(key)
    family_table = "\n".join(
        ["| Family | Keys |", "|---|---|"]
        + [f"| `{family}` | {len(by_family[family])} |" for family in keys.FAMILIES])
    out = [REFERENCE_PREAMBLE.format(
        command=COMMAND, rationale=RATIONALE, total=total, machine=machine,
        repo_only=repo_only, profile_table=_profile_table(model),
        human_only=HUMAN_ONLY_SECTION + "\n" + RUN_APPROVAL_SECTION,
        dropped=len(model.dropped.DROPPED), family_table=family_table)]
    for family in keys.FAMILIES:
        members = by_family[family]
        if not members:
            continue
        out += [f"## `{family}` keys ({len(members)})", "",
                "| Key | Layer | Default | Values | Since | Summary |",
                "|---|---|---|---|---|---|"]
        for key in members:
            row = keys.KEY_META[key]
            out.append("| " + " | ".join(_cell(c) for c in (
                f"`{key}`", keys.layer_of(key), model.default(key),
                model.values(key), _since(row["since"]), row["summary"])) + " |")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


INDEX_HEAD = """\
# crew configuration key index

Generated from the code by `{command}`. Do not edit by hand: `python3 scripts/check-marketplace.py` fails when this file is stale.

{total} keys: {machine} settable in the machine-global file, {repo_only} repo-only.

One line per key below. Everything else is in `docs/configuration/` beside this file:

- `docs/configuration/reference.md`: the two layers and their exceptions, the human-only opt-out, the run approval, git commands, guard profiles, verify-gate trust, migrating and removed keys, and one table per family with each key's allowed values and arrival version.
- `docs/configuration/guide.md`: how to configure crew, with examples.
- `docs/configuration/keys.json`: the same per-key facts, for tools.
- `docs/configuration/config.blank.json` and `docs/configuration/global.blank.json`: copy-safe blanks, one per layer.
- `docs/configuration/template.annotated.md`: both blanks with each key's facts beside it.
- The reasoning behind the keys: `{rationale}`.
"""

def render_config_md(model=None):
    """The whole of `plugin/crew/CONFIG.md`, the key index (R-C4): a short
    header, then one table with one line per key. The header always names
    `guide.md`; the test that holds the index to this checkout fails if
    `guide.md` is missing, so the pointer cannot dangle silently."""
    model = model or Model()
    keys = model.keys
    total, machine, repo_only = model.counts()
    out = [INDEX_HEAD.format(
        command=COMMAND, rationale=RATIONALE, total=total, machine=machine,
        repo_only=repo_only),
        "| Key | Layer | Default | Family | Summary |", "|---|---|---|---|---|"]
    for key in model.leaves:
        row = keys.KEY_META[key]
        out.append("| " + " | ".join(_cell(c) for c in (
            f"`{key}`", keys.layer_of(key), model.default(key),
            f"`{row['family']}`", row["summary"])) + " |")
    return "\n".join(out).rstrip("\n") + "\n"


# --- R-C2: the blanks, the key list and the annotated template ------------------

DO_NOT_EDIT = ("Generated from the code by " + COMMAND + ". Do not edit by hand: "
               "python3 scripts/check-marketplace.py fails when this file is stale.")
_BLANK_FILES = {"repo": ("config.blank.json", ".crew/config.json", "--repo"),
                "machine": ("global.blank.json", "~/.claude/crew/config.json", "--global")}


def _blank_json(blank):
    return json.dumps(blank, indent=2) + "\n"


def render_repo_blank(model=None):
    """`config.blank.json`: every repo-layer key at its default, minus
    `crew_keys.BLANK_EXCLUDED["repo"]` (rule R1)."""
    model = model or Model()
    return _blank_json(model.keys.blank_config("repo"))


def render_global_blank(model=None):
    """`global.blank.json`: every machine-layer key at its default, minus
    `crew_keys.BLANK_EXCLUDED["machine"]` (rule R2)."""
    model = model or Model()
    return _blank_json(model.keys.blank_config("machine"))


def _blank_state(model, layer, key, blank_keys):
    if key in model.keys.BLANK_EXCLUDED[layer]:
        return "excluded: " + model.keys.BLANK_EXCLUDED[layer][key]
    if key in blank_keys:
        return "included"
    return "not in this layer"


def render_keys_json(model=None):
    """`keys.json`: the per-key facts, in `all_leaves()` order. No crew version
    and no date, so a version bump never stales it."""
    model = model or Model()
    keys = model.keys
    in_blank = {layer: set(model.config.leaf_paths(keys.blank_config(layer)))
                for layer in keys.BLANK_LAYERS}
    rows = []
    for key in model.leaves:
        row = keys.KEY_META[key]
        default = {}
        for layer in keys.BLANK_LAYERS:
            found, value = keys.layer_default(layer, key)
            if found:
                default[layer] = value
        vals = keys.values_of(key)
        by_os = row["values_by_os"]
        rows.append({
            "key": key, "family": row["family"], "layer": keys.layer_of(key),
            "kind": row["kind"], "default": default,
            "values": list(vals) if vals is not None else None,
            "valuesByOs": ({name: list(v) for name, v in by_os.items()}
                           if by_os is not None else None),
            "type": row["type"], "source": row["source"], "summary": row["summary"],
            "since": row["since"],
            "blank": {layer: _blank_state(model, layer, key, in_blank[layer])
                      for layer in keys.BLANK_LAYERS},
        })
    doc = {"generatedBy": COMMAND, "doNotEdit": DO_NOT_EDIT,
           "layers": dict(LAYER_TERMS),
           "exclusionReasons": dict(keys.EXCLUSION_REASONS),
           "keys": rows}
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


ANNOTATED_HEAD = """\
# crew configuration blanks

Generated from the code by `{command}`. Do not edit by hand:
`python3 scripts/check-marketplace.py` fails when this file is stale.

This folder holds two blanks, whole config files with every key at crew's
default:

- `config.blank.json`, for a repo's `.crew/config.json`;
- `global.blank.json`, for the machine file `~/.claude/crew/config.json`.

Copying a blank into a layer that has no file changes nothing crew does until
you edit a value. To keep that true, each blank leaves out the keys whose value
at the default would still change something; each one is listed, with the
reason, under "Left out of this blank". Set one of those only when you want a
value other than the one you would otherwise get.

The repo blank is not the `/crew:init` template
(`templates/config.template.json`): that one also spells the two-layer keys at
their defaults, so it holds your machine values down. `keys.json` holds the
same facts for every key, for tools. The reasons behind the rules are in
`{rationale}`; every key's full description is in `reference.md`, beside this
file (`plugin/crew/CONFIG.md` is the one-line-per-key index).
"""


def _annotated_layer(model, layer):
    keys = model.keys
    name, target, flag = _BLANK_FILES[layer]
    blank = keys.blank_config(layer)
    members = model.config.leaf_paths(blank)
    excluded = keys.BLANK_EXCLUDED[layer]
    title = "Repo blank" if layer == "repo" else "Machine blank"
    out = [f"## {title}: `{name}`", "",
           f"Copy to `{target}`. {len(members)} keys in the blank, {len(excluded)} left out.",
           ""]
    by_family = {family: [] for family in keys.FAMILIES}
    for key in members:
        by_family[keys.KEY_META[key]["family"]].append(key)
    for family in keys.FAMILIES:
        if not by_family[family]:
            continue
        out += [f"### `{family}`", "",
                "| Key | Blank value | Layer | Allowed values | Since | What it does |",
                "|---|---|---|---|---|---|"]
        for key in by_family[family]:
            row = keys.KEY_META[key]
            value = keys.layer_default(layer, key)[1]
            out.append("| " + " | ".join(_cell(c) for c in (
                f"`{key}`", f"`{json.dumps(value)}`", keys.layer_of(key),
                model.values(key), _since(row["since"]), row["summary"])) + " |")
        out.append("")
    out += ["### Left out of this blank", "",
            "| Key | Why | Set it with |", "|---|---|---|"]
    for key in model.leaves:
        if key in excluded:
            out.append("| " + " | ".join(_cell(c) for c in (
                f"`{key}`", excluded[key],
                f"`crew_config.py --set {key}=JSON --apply {flag}`")) + " |")
    out.append("")
    return out


def render_annotated(model=None):
    """`template.annotated.md`: both blanks, each key's facts beside it."""
    model = model or Model()
    out = [ANNOTATED_HEAD.format(command=COMMAND, rationale=RATIONALE)]
    for layer in model.keys.BLANK_LAYERS:
        out += _annotated_layer(model, layer)
    return "\n".join(out).rstrip("\n") + "\n"


def expected():
    """`{path: full expected text}` for all seven files."""
    model = Model()
    return {REFERENCE: render_reference(model),
            CONFIG_MD: render_config_md(model),
            REFERENCE_MD: render_reference_md(model),
            REPO_BLANK: render_repo_blank(model), GLOBAL_BLANK: render_global_blank(model),
            KEYS_JSON: render_keys_json(model), ANNOTATED: render_annotated(model)}


def _read(path):
    """The file's text with CRLF folded to LF, or None when it is missing.

    The committed blobs are LF and every text here is rendered with LF, but a
    `core.autocrlf=true` checkout (Git for Windows' default) hands the same blob
    back with CRLF. Compared byte for byte, both files then read as stale on
    every Windows checkout while CI on Linux stays green. Only the CRLF pair is
    folded, so any other difference - one byte included - still fails."""
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read().replace("\r\n", "\n")
    except FileNotFoundError:
        return None


def stale():
    """Repo-relative paths whose committed text differs from the generated."""
    return [os.path.relpath(path, ROOT).replace(os.sep, "/")
            for path, text in expected().items() if _read(path) != text]


def write():
    # Every text is computed in full before any file is opened: `open(p, "w")`
    # truncates at open time (root CLAUDE.md, Landmines).
    texts = expected()
    for path, text in texts.items():
        if _read(path) == text:
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # A per-writer staging name (GEN-02): two concurrent --write runs
        # never share one temp file, so neither can rename the other's half.
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                                   suffix=".tmp", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.chmod(tmp, 0o644)  # mkstemp opens 0600; a doc stays readable
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        print(f"wrote {os.path.relpath(path, ROOT)}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in (["--write"], ["--check"]):
        print(__doc__, file=sys.stderr)
        return EXIT_ERROR
    try:
        if argv == ["--write"]:
            write()
            return 0
        found = stale()
    except Exception as exc:  # pylint: disable=broad-except
        print(f"config_reference: the check DID NOT RUN: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return EXIT_ERROR
    for rel in found:
        print(f"stale: {rel} - regenerate with {COMMAND}")
    return EXIT_STALE if found else 0


if __name__ == "__main__":
    sys.exit(main())
