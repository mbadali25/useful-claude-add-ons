<!-- Moved verbatim from plugin/crew/README.md (25. Command and agent reference) when the README reached its 800-line ceiling; the README keeps a pointer. -->

# Codex and Kimi developers and agents

### Codex dev run (since CLDDEV-198)

`/crew:implement` launches a `codex` developer with `hooks/scripts/crew_codex_dev.py`, not prose: a
`workspace-write` sandbox rooted at the ticket's linked worktree, network off, an allow-listed environment, a
timeout and process-tree reaping, the Stop gate held off the worktree for the run (its own lock), and a refusal to run in the main checkout or on a protected or detached branch.
The flag check accepts only the options crew builds. It cannot enforce write limits.
Codex edits and leaves the commit to the dispatcher. Crew hashes ignored files up to 64 MiB each.
Larger files with matching size and modification time appear as `ignored-unchecked:`. The dispatcher
inspects or deletes every `ignored-changed:` and `ignored-unchecked:` file before running anything there,
reviews every `changed:` file (`git diff` misses untracked files) and commits. The first line gives `CODEX DEV OK` (0),
`UNAVAILABLE: <state>` (3, could-not-tell: the CLI or model is missing or the run failed; never a silent fall
back to Claude), `REFUSED` (4) or a moved ref or changed main checkout (8). QA independence is unchanged: the
dispatch is recorded as codex, a `gpt` family, which bars a `gpt` reviewer. Codex's sandbox is the real
control; the exit-8 checks after the run are a best-effort tripwire, not a complete one. Since CLDDEV-200 the run
needs an active ticket with a `## Touch` list (else `REFUSED`), and a changed file outside it is exit 8. Since
CLDDEV-421 `dev.codex.fastMode: true` in the machine file asks Codex for its fast mode on these builds (faster, more
usage); a repo file can only turn it off, and the result's `speed:` line says what was asked for. Details
and known limits: `skills/crew-providers/alternative-providers.md`, "Codex dev run".

### Agents on Kimi (since L-0777)

Claude Code's subagent `model` field takes Claude models only (`sonnet`, `opus`, `haiku`, `fable`, a full
Claude id or `inherit`), and `ANTHROPIC_BASE_URL` moves a whole session, never one agent. So `explorer`,
`researcher` and `security` are **thin dispatchers**: each one's first and only dispatch step is one Bash
call that pipes the caller's task into `hooks/scripts/crew_kimi_agent.py --role <name>`, and it relays what
that prints. The model in the README's [Agents table](../../../plugin/crew/README.md#agents) is the dispatcher's and the Claude fallback's.

**Routing is a pin, off by default.** `dev.roles.explorer`, `dev.roles.researcher` and `dev.roles.security`
(`qa.roles.review` for `reviewer`, once L-0778 lands) decide it. Only a pin that resolves to `kimi` dispatches;
a fresh install pins nothing, so every role stays on Claude and the script answers `not-routed`. Set one
with `/crew:model dev.roles.explorer '{"provider": "kimi", "model": "k3"}'`.

**The first line is the contract.** `KIMI OK: <role> ran on kimi <alias>` (exit 0; `security` adds the requested model) is followed by Kimi's
answer, secrets redacted, and the dispatcher relays it verbatim. `KIMI UNAVAILABLE: <state> - <reason>`
(exit 3: `not-routed`, `barred`, `author-unknown`, the probe's `not-installed` / `not-authenticated` /
`rate-limited` / `unknown`, `timed-out`, `failed`, `too-large` over a 64,000-character task, `withheld`,
`unverified-version`, `escaped`, `model-unconfirmed` for `security`) means nothing
Kimi ran changed the tree; the dispatcher does the task itself and opens with `ran on claude (kimi:
<state>)`. `KIMI CHANGED THE TREE: <paths>` or `KIMI TREE UNKNOWN: <reason>` (exit 8) means the tree is not,
or may not be, what the caller handed over: the dispatcher stops and reports, and never falls back over it.
A line starting `crew-kimi-agent:` (exit 2: no task, an unreadable crew config layer or a pin of the wrong
type, an `--authors` or `--diff-base` value it cannot use, a role file without its marker) stops the dispatcher too: a broken config could be hiding the pin or the author that should
have barred the run. Every contract line is one line; a newline in a reason or a path is folded to ` / `.

**The diff goes to Moonshot.** A Kimi run sends the task, the diff bundle and whatever files Kimi reads to Moonshot's service. Pin it only on code you may send there. **Kimi works in a temporary copy, not the repository** (CLDDEV-403, `kimi_box.py`): tracked and unignored files as they are on disk, less credential files by name, paths your `.claude/secrets-denylist` or `Read(...)` deny rules cover, secret-shaped content, links, binary files and Kimi's own project files, with a rule that refuses reads outside the copy and a short list of environment variables. A task holding any of that, or a diff touching a file that does, is `withheld` and nothing is sent; a Kimi Code version crew has not checked (2.11.1 on Windows is) is `unverified-version`, and so is a `kimi`, `git` or `node` that is not in an absolute `PATH` folder outside the repository `--root` names and the one the role is started in; a run that asked for anything else is `escaped`. The lists know the shapes they know. `/crew:review`'s Kimi round works the same way: what stops it before launch is skipped to the next provider with no round spent, and a run that asked for anything else is INCOMPLETE (`docs/crew/review.md`, step 2e).

**`security` checks which model was requested (CLDDEV-392).** The stream names no model, so the script reads the run's Kimi session log (`<kimi home>/sessions/*/session_<id>/agents/main/wire.jsonl`) and prints
`KIMI OK: security ran on kimi <alias> (requested model <model>)`. A missing or unreadable log, or a requested alias or model other than the configured one (or none), is `KIMI UNAVAILABLE: model-unconfirmed`, and the review runs on Claude,
as it does on any Kimi error. **The log records what the client requested, not what the server used (Kimi Code 2.11.1), so a server-side substitution cannot be detected.** `explorer`, `researcher` and `/crew:review`'s Kimi round do not make this check.

**The security review's model is `k3.1-pro` unless you set one.** `/crew:model dev.roles.security
'{"provider": "kimi"}'` opts in and runs it; add `"model"` to choose another (`k3.2-flash` is the cheaper
suggestion). `dev.kimi.model`, when set, also wins. The id has to match a `model` in your Kimi `config.toml`
(`kimi provider list` shows what is configured), otherwise the probe answers `unknown` and Claude reviews.
Other roles keep Kimi Code's `default_model`.

**Read-only is two controls, not a flag.** `kimi -p` forces permission mode `auto`. As in `/crew:review`
step 2e, and with the same code: a per-role Kimi agent file allowing only reads (explorer, security,
reviewer `Read`; researcher `Read, WebSearch`; no search over files) and disallowing `Write`, `Edit`
and `Bash`, an empty `--skills-dir`, and the working tree fingerprinted before the probe, after it and after
the run, with anything the call left running stopped first and a 2-second settle (`SETTLE_S`) before the
last fingerprint on every exit after the probe (a failed probe included), so a process that left Kimi's process group and writes within it is caught. A write outside
the repository is caught by neither, and a detached process that writes after the settle is not caught
either; `/crew:review`'s own Kimi round shares that limit (L-0785). No role gets Bash on Kimi.

**The family guard covers `security` now.** `crew_state.REVIEWING_DEV_ROLES` puts `security` under
`resolve_role`'s family guard, so a Kimi security pin on a diff Kimi wrote answers `KIMI UNAVAILABLE:
barred`, and `/crew:model` shows the row barred. The author set is `--authors` united with the dispatch
record or config (`author_families`); none known, or a dispatch record whose family cannot be told, is
`author-unknown`, never "no conflict". `--authors` names are normalised the way the guard compares them
(`Kimi`, `kimi-k3` and `k3` are all `kimi`), and a name outside `claude`, `gpt`, `kimi` and `gemini` is exit 2. A role that is not
pinned to Kimi answers `not-routed` before any author check. The security dispatcher passes only the
families its caller names, and hands Kimi the change with `--diff-base '<base>'`: the bundle `/crew:review`
builds (committed, staged, unstaged and untracked), appended to the task. The base may hold only letters,
digits and `/ . _ -`: the dispatcher refuses any other base before the shell sees it (and runs on Claude),
and the script refuses it again before git does. **Once your
developer runs on Kimi, `security` and the reviewer are the same family as the author**: cross-family
review of that work needs Codex or Claude. The Claude fallback is not guarded, and says so.

**Limits.** The dispatchers' Bash is confined to the one command by instruction, not enforcement (plugin
agents ignore `hooks` and `permissionMode`). The task travels in a quoted heredoc whose delimiter the
dispatcher makes up fresh for each call, so a line of the task cannot end it. Kimi has no MCP servers configured, so explorer's localgpu
search and researcher's Context7 exist only on the Claude path. Kimi cannot run `git diff`, so the
security dispatcher feeds the diff in on stdin.

`opus` and `sonnet` here are tiers, not pinned versions. Agent frontmatter asks for a tier and gets whatever the session's strongest model at that tier is; there is no way to pin a point release from a plugin.
