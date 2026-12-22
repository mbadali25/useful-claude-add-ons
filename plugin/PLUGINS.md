# Plugin reference

What each plugin in [`plugin/`](.) actually contains, and — for the parts that execute on their own — what starts running the moment it is enabled. The one-line catalog is in [`README.md`](README.md); this is the detail behind it.

Read the **Hooks** section of any plugin before installing it. Commands and agents wait to be asked. Hooks do not.

---

## `ai-connect` — peer messaging between Claude Code sessions

| | |
|---|---|
| **Source** | [`ai-connect/`](ai-connect) |
| **Version** | 0.2.21<!-- claim: plugin-version:ai-connect --> |
| **Install** | `claude plugin install ai-connect@useful-claude-add-ons`, then the plugin directory's own `install.sh --client` / `install.cmd -Client` (or `--server` on the bridge machine). Over Tailscale, one run per machine instead: `deploy/setup.sh` / `deploy\setup.ps1` (`bridge`, `peer`, `session`; `session --project` for the opt-in one-name-per-project mode), which prints its plan and changes nothing until `--apply` |
| **Menu item** | 19, `repo-plugins` — **off by default**, like every plugin in that group |
| **Registers** | Hooks on 2 events: a watcher registered once, as `sh watch.sh`, which starts `watch.ps1` itself on Windows. **No agents, no commands, no skills.** The MCP server is registered by the plugin's installer (`claude mcp add -s user ai-connect`), not by the manifest, and the same installer writes four `mcp_tool` state hooks into your Claude Code settings |
| **Upstream** | [Peuqui/AI-Connect](https://github.com/Peuqui/AI-Connect) at `be1b7e093f69230f1bd9418dbbf4e7072fd73c55`, MIT. Attribution, the upstream licence and the list of changes are in [`ai-connect/NOTICE`](ai-connect/NOTICE) |
| **Upstream guide** | [`ai-connect/README.md`](ai-connect/README.md) |

Lets Claude Code sessions message each other across machines through one small self-hosted bridge. Three parts: the **bridge** (`server/`, a Python WebSocket server, run as a systemd unit or a Windows scheduled task by the installer on one machine), the **MCP client** (`client/server.py`, one STDIO process per session, joining as `Machine:Project` on the machine's one token, so every session on a machine is online at once), and the **hooks** below. There is no TLS of its own: run the bridge on a VPN address (Tailscale/WireGuard), which is what the installer's default loopback listener and VPN-scoped firewall rule are for.

This is a hardened fork. Against upstream it adds per-peer tokens stored as SHA-256 (a token can register and watch only its own name), refuses a takeover of a live name, makes the observer token read-only, caps message size, rate and stored messages, frames every piece of peer text Claude sees as untrusted data with a random-id delimiter, confines `peer_send` / `peer_context` file paths to the project, and pins every dependency exactly. `installer.py claude` here only registers the MCP server; upstream's local-marketplace install of the plugin is gone, because this marketplace installs it.

### Hooks — the part that runs without being asked

| Hook | Event | What it does |
|---|---|---|
| `watch.sh` / `watch.ps1` | `SessionStart`, `Stop` | `asyncRewake`, 7-day timeout. Runs `integrations/claude-code/aiconnect_watch.py` with the venv this machine was set up with (see "Where the venv lives" below), which waits on the bridge for a message to this session's peer name; on one it prints the message framed as untrusted data and exits 2, which wakes the session. One watcher per session (the bridge turns away a second, which exits 0) |

`hooks.json` registers only `watch.sh`, for every OS (a second `shell: "powershell"` entry exits 127 on a macOS or Linux machine without PowerShell, CLDDEV-172). When `$OS` is `Windows_NT` (Git Bash), `watch.sh` runs `watch.ps1` with `-File` and exits with its exit code, so the wake-up exit 2 comes through; `watch.ps1` stands down when it is not Windows. PowerShell is looked up at `/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe` first, so a `PATH` that a project's settings set does not choose it; the caller's `PATH` is the fallback only where that file is missing. With no PowerShell at all the hook says so on stderr and exits 0.

**Until the installer has run, the plugin is silent.** With no venv in any of the places below and no `~/.config/ai-connect/config.yaml`, the watcher exits 0 and prints nothing on either event. Once the installer has run and a plugin update then leaves the new directory without a venv (the config is still there, and deploy made no venv either), it exits 1 with a stderr line naming the places it looked and the installer to re-run. Nothing here blocks a tool call or a prompt: the only non-zero exit that changes behaviour is the watcher's 2, and that resumes an idle session rather than stopping one.

**The installer writes four more hooks into your settings, outside this plugin.** `installer.py claude` (run by `install.sh` / `install.cmd`) registers the MCP server and, next to it, these `mcp_tool` hooks in `~/.claude/settings.json` (`$CLAUDE_CONFIG_DIR/settings.json` when that is set); `deploy peer` / `deploy join` write them only with both `--install-hooks` and `--register-mcp`, into the user's settings for `--scope user` and the project's `.claude/settings.local.json` for `--scope project`. They are not in `hooks/hooks.json` because an `mcp_tool` hook has no quiet mode: where its server is not registered it is an error on every event, which is what 0.1.8 did on a machine that had only installed the plugin.

| Hook | Event | What it does |
|---|---|---|
| `mcp_tool` → `peer_set_state` | `UserPromptSubmit`, `PostToolUse` | Sets this session's state to `busy` on the bridge. Sends the state word only, never the prompt or tool text |
| `mcp_tool` → `peer_set_state` | `Notification` (`permission_prompt`) | Sets `waiting`. The permission-prompt text is deliberately not sent |
| `mcp_tool` → `peer_set_state` | `Stop` | Sets `idle`, so `peer_notify_when_idle` can tell another session this one finished |

Writing them is idempotent, keeps every other hook and key in the file, refuses a file that is not valid JSON without touching it, and goes through a temp file and a rename. `installer.py unregister` and `deploy uninstall` remove exactly these (type `mcp_tool`, server `ai-connect`, tool `peer_set_state`) and nothing else. With the venv lost to a plugin update they keep failing with `MCP server 'ai-connect' not connected` until the installer is re-run, alongside the watcher's own error. **Updating from 0.1.8 or earlier, re-run the installer once:** the plugin no longer carries these hooks, so until then the session reports no state.

**Never run a woken session in bypass or auto-approve mode.** A peer message resumes the session's turn; with confirmations off, whatever the message asks would run. The untrusted framing and the bundled behaviour rules (`integrations/claude-code/CLAUDE.md`, which you `@`-import into your own `CLAUDE.md`) tell the model to show peer requests to you and confirm before acting — that is a prompt, not an enforcement mechanism.

### Where the venv lives

The watcher hooks use the first venv that is there, in this order (`watch.sh` and `watch.ps1` alike):

1. `AI_CONNECT_VENV`, when it is set and holds a venv, and is trusted (below).
2. `venv/` in the plugin directory, next to `installer.py`, where `install.sh` / `install.cmd` create it.
3. Deploy's venv, outside the plugin directory, where `deploy/deploy.sh` / `deploy/setup.sh` and their `.ps1` twins create it: `~/.local/share/ai-connect/venv` on Linux and macOS, `%USERPROFILE%\AppData\Local\ai-connect\venv` on Windows, or `$AI_CONNECT_HOME/venv` when that variable is set and trusted (below). With this venv the watcher script is run from deploy's copy of the plugin beside it (`.../ai-connect/app`) when there is one, and from the plugin directory otherwise (`deploy peer --install-hooks` without `--register-mcp` makes the venv and no copy).

**The two variables are not trusted blindly.** They choose the interpreter the hook starts at every SessionStart and Stop, and a project's `settings.json` can set environment variables, so a repository could otherwise plant `bin/python` and name it. `AI_CONNECT_VENV` and `AI_CONNECT_HOME` are used only when the value is an absolute path with no `..`, whose real location is under the user's home and not inside the project (the hook's working directory, `CLAUDE_PROJECT_DIR`; a project directory that is the home or above it does not count), and, for `AI_CONNECT_VENV` on Linux and macOS, whose `bin/python` is owned by the user. A value that fails is ignored as if unset. Both also need `~/.config/ai-connect/config.yaml`: on a machine never set up the hook stays silent whatever they say. The exit-1 message names the places looked at, never the variables' values. `watch.ps1` compares paths as text after `Resolve-Path`, which does not follow links, and does not check ownership; neither flavour defends against someone who can already write under the user's home. The hook also drops every `PYTHON*` variable before it starts the interpreter (`PYTHONPATH`, `PYTHONPYCACHEPREFIX` and the like) (a project's settings can set them, and a trusted interpreter would import the repository's code), and a `HOME` (`USERPROFILE` on Windows) that is not the account's home directory and lies inside the project is ignored (`getent passwd`; on Windows `GetFolderPath`). `watch.sh` unsets `CDPATH` and `__PYVENV_LAUNCHER__` and ignores a relative `HOME`; with `CLAUDE_PROJECT_DIR` set to a path that does not exist, neither flavour uses a venv chosen by `AI_CONNECT_VENV` / `AI_CONNECT_HOME` (the project cannot be told, so nothing is trusted); it looks its tools up on a fixed `PATH` and restores the caller's before it starts the watcher; where the account home cannot be read, a `HOME` inside the project is ignored too. On Windows a replaced `USERPROFILE` is also set for the watcher. Not covered: a project's `HOME` that points outside the project, or a Linux or macOS machine where the account database cannot be read. To keep a venv outside the home, use the plugin directory's own (`install.sh`).

Up to 0.2.0 only the second place was looked at, so on a machine set up with deploy the watcher exited 1 on every event and no session was woken by a message.

The plugin cache directory changes with every version, so with `install.sh`'s layout, **after `claude plugin update ai-connect@useful-claude-add-ons`, re-run the installer** from the new directory; the MCP registration it writes points at the venv's interpreter by absolute path. Deploy's venv is outside that directory and survives an update.

### Testing

`plugin/ai-connect/tests/` — 181 cases across the server (tokens, roles, limits, registry, store), the client (config, tools, untrusted framing, file confinement), the watcher and its hook registration, the installer and the firewall step, plus an end-to-end bridge test. They need the plugin's own dependencies (`requirements.txt` + `requirements-dev.txt`); `.crew/verify.json` runs them when `fastmcp`, `websockets`, `aiosqlite`, `yaml` and `pytest` all import, and reports the rule as not run (exit 77) when they do not.

### Uninstall

```bash
"<plugin dir>/venv/bin/python" "<plugin dir>/installer.py" unregister   # Windows: venv\Scripts\python.exe
claude plugin uninstall ai-connect@useful-claude-add-ons
```

`install.sh --uninstall` / `install.cmd -Uninstall` also remove the bridge service. The config and tokens under `~/.config/ai-connect/` and the deny rules the installer added to `~/.claude/settings.json` are left in place.

---

## `angular-lsp` — Angular template language server

| | |
|---|---|
| **Source** | [`angular-lsp/`](angular-lsp) |
| **Version** | 0.1.0<!-- claim: plugin-version:angular-lsp --> |
| **Install** | `claude plugin install angular-lsp@useful-claude-add-ons`, plus `npm install -g @angular/language-server` |
| **Menu item** | `repo-plugins` — **off by default**, like every plugin in that group. The `lsp-plugins` row installs it together with the language server |
| **Registers** | 1 LSP server (`angular`, for `.html`). **No hooks, no commands, no agents, no skills** |
| **Guide** | [`angular-lsp/README.md`](angular-lsp/README.md) |

Starts the Angular team's own language server, `@angular/language-server`, for
Angular HTML templates. Anthropic's official marketplace has no Angular entry.

**It runs a launcher, not `ngserver` directly.** `ngserver --stdio` exits before
reading a request unless `--tsProbeLocations` and `--ngProbeLocations` name a
directory holding `typescript` and `@angular/language-service`. The server
bundles both, but a global npm package lives somewhere different on every
machine, so the path cannot be written into the config.
`scripts/ngserver-launch.js` finds the package at start-up (an
`ANGULAR_LANGUAGE_SERVER_DIR` override, then the `ngserver` shim on `PATH`, then
`npm root -g`) and passes the project directory followed by the bundled copies.

**Only `.html` is mapped.** Claude Code gives an extension to one server and
`typescript-lsp` owns `.ts`. Inline templates inside a component's `.ts` file
therefore get no Angular analysis; templates in their own `.html` files do. The
server also starts for `.html` files in projects with no Angular in them, where
it has nothing to say.

**Nothing runs unless a matching file is opened**, and nothing is written
outside the plugin directory. The language server itself is not installed by
the plugin. Uninstall with `claude plugin uninstall angular-lsp@useful-claude-add-ons`.

Not verified: Windows and macOS, and a Claude Code session against a real
Angular project. The README lists what was measured.

---

## `bash-lsp` — Bash language server

| | |
|---|---|
| **Source** | [`bash-lsp/`](bash-lsp) |
| **Version** | 0.1.0<!-- claim: plugin-version:bash-lsp --> |
| **Install** | `claude plugin install bash-lsp@useful-claude-add-ons`, plus `npm install -g bash-language-server` |
| **Menu item** | `repo-plugins` — **off by default**, like every plugin in that group. The `lsp-plugins` row installs it together with the language server |
| **Registers** | 1 LSP server (`bash`, for `.sh` and `.bash`). **No hooks, no commands, no agents, no skills** |
| **Guide** | [`bash-lsp/README.md`](bash-lsp/README.md) |

Starts `bash-language-server start`, from the npm package
[`bash-language-server`](https://www.npmjs.com/package/bash-language-server),
with `.sh` and `.bash` both sent as language `shellscript`. Anthropic's official
marketplace has no Bash entry.

**Diagnostics come from `shellcheck`.** The server runs it on each file when it
is on `PATH` and works without it, minus the lint findings. `.zsh` and `.ksh`
are deliberately not mapped: the server parses Bash, and `shellcheck` does not
support zsh. A script with no extension is not covered, because Claude Code
picks a server by extension only.

The package needs Node.js 20 or newer. The install scripts refuse on an older
one instead of installing a server that cannot start.

**Nothing runs unless a matching file is opened**, and nothing is written
outside the plugin directory. The language server itself is not installed by
the plugin. Uninstall with `claude plugin uninstall bash-lsp@useful-claude-add-ons`.

Not verified: any request beyond `initialize` and `shutdown`, Windows and macOS,
and a Claude Code session against a real script. The README lists what was
measured.

---

## `crew` — virtual dev team for multi-repo legacy work

| | |
|---|---|
| **Source** | [`crew/`](crew) |
| **Operating mode** | `/crew:init` offers to save `guided` when the machine has no `mode`. Only the machine owner may opt in to `directive`. The setting has no effect on decisions yet. |
| **Version** | 1.3.299<!-- claim: plugin-version:crew --> |
| **Install** | `claude plugin install crew@useful-claude-add-ons` |
| **Menu item** | 21, `repo-plugins` — **off by default**. Menu item 22, `graphify`, is a separate, also-off-by-default install of the `graphify` CLI this plugin's graph feature depends on — see **The code graph** below. |
| **Registers** | 4 agents plus the `session-relay` transport agent, 40 commands, 33 skills<!-- claim: plugin-skills:crew -->, 8 hook entries<!-- claim: plugin-hooks:crew --> (a bash launcher per event, running 14 scripts) across 8 events, and the `wave` workflow (`/crew:wave`, in `workflows/`) |
| **Upstream guide** | [`crew/README.md`](crew/README.md) — the entry point; its reference sections moved to `docs/crew/reference/` (see its "Moved sections" index) |

Built for the awkward case: several repositories, mixed stacks, legacy code, and almost no test coverage. The workflow is file-backed tickets, one implementation session, an independent reviewer, and deterministic gates that block on failure rather than offering an opinion.

Its central design claim is worth repeating, because it is the opposite of how most agent bundles are built: **a persona in a prompt adds no capability.** A role earns its place only if it buys an isolated context window, a restricted tool set, or genuinely independent eyes. Project management, business analysis, architecture, documentation, and training are files, commands, or you — there is nothing for an agent to isolate. Every custom subagent also loads your entire `CLAUDE.md` hierarchy at startup, so a 4,000-token `CLAUDE.md` across eight delegations is 32,000 tokens of overhead before any work happens.

### Hooks — the part that runs without being asked

Fourteen scripts across eight events, run by one dispatcher behind
8 hook entries<!-- claim: plugin-hooks:crew --> (a bash launcher per event). **These are why
menu item 21 is unticked by default.**

| Script | Event | What it does |
|---|---|---|
| `cloud-guard.sh` / `.ps1` | `PreToolUse` on the Bash / PowerShell tool | **Off by default** (`guards.cloudGuard`: `off`/`report`/`block`). Judges `terraform`/`tofu` apply/destroy, `aws` delete/terminate/`rm --recursive`, `az` delete/purge, SQL `DROP`/`TRUNCATE` and force push, and checks the effective AWS profile/region and Azure subscription against the pinned `cloud.*` values; an unknown identity is never allowed unattended, and it never emits an allow |
| `env-guard.sh` / `.ps1` | `PreToolUse` on the Bash / PowerShell tool | **Off by default** (`guards.envGuard`: `off`/`report`/`block`, L-0772). Refuses a command whose own text prints the whole process environment (`env`, `printenv`, bare `set`, `export -p`, `/proc/*/environ`, `ps eww`, `os.environ`, `Get-ChildItem env:`, `[Environment]::GetEnvironmentVariables()`, `cmd /c set`) or a credential-named variable (`echo "$GITHUB_TOKEN"`, `$env:API_KEY`) into the agent's context, through `bash -c`, `eval`, pipes and wrappers; a command it cannot read is refused as could-not-tell. Names a fixed label, never a value |
| `promote-gate.sh` / `.ps1` | `PreToolUse` on the Bash / PowerShell tool | Refuses a declared `deploy` command unless the `requires` environment has an all-pass row for this sha, the rollback runbook is verified inside 90 days, `requireHuman` is approved, and the tree is clean |
| `approval-hook.sh` / `.ps1` | `UserPromptSubmit` | Records a ticket's plan approval only when the prompt *you* typed is `/crew:approve <id>`: validates `spec.md` and `plan.md` and writes the receipt bound to both hashes, or blocks the prompt and says why. Any other prompt: no output, exit 0 |
| `scope-guard.sh` / `.ps1` | `PreToolUse` on Write/Edit/MultiEdit/NotebookEdit/Bash/PowerShell | **Off by default** (`scope.mode`: `off`/`report`/`block`/`auto`; `/crew:init` writes `auto` for a new repo). Refuses an edit with no current approval or outside the spec's Touch, and a shell command that runs `crew_ticket.py approve` or writes crew state — see "Scope and approval" |
| `completion-audit.sh` / `.ps1` | `Stop` | **Off by default**, same `scope.mode`. Diffs the whole tree against the ticket's start commit and blocks the stop once if any changed path is outside Touch, shell-made writes included |
| `handoff-read.sh` / `.ps1` | `SessionStart` | Resets its once-per-session markers; the prior handoff is printed by `crew-context`, not here |
| `platform-sync.sh` / `.ps1` | `SessionStart` | Detects this machine and repairs the `platform` block in `.crew/config.json` - machine-local (`.crew/*` is ignored; the un-ignore list is `codemap/`, `endpoints.json`, `verify.json`), so the block goes wrong in place rather than in transit: one checkout opened from Windows and from WSL, or WSL2's `windowsHostIp` after a reboot. **Writes config**, and is the only hook that does: the seven derived facts (`os`, `wsl`, `wslVersion`, `distro`, `shell`, `repoFilesystem`, `windowsHostIp`) and nothing a human chose. Also recreates `config.json` itself when `.crew/` exists but the file is missing or unreadable - backing up a malformed one to `config.json.broken` and to `~/.claude/crew/backups/` first, and writing the template (never the owner's profile; it names `/crew:config --rebuild --repo`) - and never when `.crew/` does not exist. Every write it makes is refused when that backup fails. Reports, without changing, a preference this OS cannot honour |
| `crew-context.sh` / `.ps1` | `SessionStart`, `UserPromptSubmit`, `PostToolUse` on Read/Edit/Write/MultiEdit and vault MCP tools, `SubagentStart` | **Always on since 1.0.0 (not configurable).** Injects branch/HEAD, code-map anchor state and the handoff at SessionStart, budgeted code-map slices and vault-labelled recall per turn, and is the only channel that reaches a dispatched subagent (`SubagentStart`). Never blocks. `handoff-read` never prints the handoff, so the two never inject it twice. With `route.enabled: true` (off by default, since 1.0.43) a whole-prompt lifecycle phrase such as `implement it` or `continue` adds one `crew route:` line naming the `/crew:` command and ticket, or asking which ticket; it never routes to `/crew:approve` |
| `verify-gate.sh` / `.ps1` | `Stop` | Runs the checks the changed paths map to that fit `verify.stopBudgetSeconds` (a rule over it alone is deferred to CI, never a block; a turn where 0 rules ran writes no verified marker), and since 1.3.0 defers by name a rule that would pass the hook deadline, saves timings and its log after each rule, diffs from `origin/<default>`, and reclaims a lock whose holder process is dead; **fails the turn** on red, on a changed path with no rule, or on a deploy that wrote no promotion row. Honours `stop_hook_active`, so a red check cannot pin the session. Stands down while an emergency lane is open, recording what did not run |
| `context-watch.sh` / `.ps1` | `Stop` | Reads actual window occupancy from the transcript's last `message.usage` record and asks for a handoff once per session, at the later of `context.warnAt` and `context.reserveTokens` of remaining headroom; always instructs a full wrap-up. On the following turn it invokes `auto-clear`, which is inert unless `context.autoClear.enabled` is `true` |
| `auto-clear.sh` / `.ps1` | called by `context-watch`, not registered | **Experimental, off by default.** Types `/clear` into the *terminal* once the handoff is written — it cannot clear the conversation, it drives the terminal the way a human would. `tmux` targets a pane by id; every other method must identify the session's own window and refuses otherwise. Refusals go to `.crew/.autoclear.log`, because a `Stop` hook's stderr is invisible on exit 0 |
| `handoff-write.sh` / `.ps1` | `PreCompact` | Snapshots the transcript and writes a skeleton handoff before compaction discards it |
| `notify.sh` / `.ps1` | `Notification`, and called directly by commands | One outbound line to Teams or Telegram. Never reads, never accepts instructions |

**This is what "the moment the plugin is enabled" means in practice: a `SessionStart` hook now fires on every session's `startup`, unconditionally, in a repository with `.crew/config.json` present.** `crew-context`, `platform-sync` and `handoff-read` all run before you type anything, so enabling the plugin changes what the very first turn of every session looks like, not just what later tool calls are allowed to do.

**crew 1.0 removed the PM agent, its `pm-brief` SessionStart brief and its `pm-pulse` Stop hook.** Nothing in crew dispatches work on its own any more: one interactive session owns a ticket, and the Stop hooks that remain (`verify-gate`, `completion-audit`, `context-watch`) block on a failed check, not on a changed project state.

Every event is registered once, as a bash launcher (crew 1.3.55; before that twice, once per flavour, with a `shell: powershell` entry that cost about 0.4 s of PowerShell start-up per hook and ran every guard a second time). `promote-gate.sh` / `promote-gate.ps1` additionally branch on `tool_name` at the `PreToolUse` matcher (and `cloud-guard` inside `cloud_guard.py`) — a `PowerShell` tool call goes to the `.ps1`, a `Bash` tool call is judged by the `.sh` — because that is which language the command is actually written in, not which OS is running. Branching on the OS instead would judge bash commands with PowerShell rules on Windows, which blocks the correct secret-capture form and misses the wrong one. The other hooks judge no command, so both flavours are simply wired to their event with no branch. `hooks/scripts/_common.sh` also ships a `crew_tool_dispatch` helper for judging a command from inside a single bash-registered script; it is unused here in favour of the explicit dual-matcher registration above, but stays available for a hook that wants that shape instead.

A hook cannot be argued out of blocking `terraform apply`; an agent can. That is the entire value, and also the reason a bootstrap run should not install one without the box being ticked.

Committed suites, all sabotage-tested: `hooks/scripts/_test/run-tests.sh` (the gates and the emergency lane), `setup-walkthrough.sh` (32 cases running every setup-phase script against a real mixed-stack scratch repo), `validate-prompts.py` (298 structural checks over the commands, agents and skills), and `tests/` under pytest (1404 cases, including both flavours of `context-watch` and of the two gates that stand down). All but the pytest suite's Windows-only cases run in CI. What none of them proves is whether the prompts produce good work — that needs a live session on a real ticket, which is what setup Phase 7 is for.

**Every hook is inert until the repository has `.crew/config.json`.** Installing the plugin arms nothing - `/crew:init` in a repo is what turns the gates on there. A gate firing in every repository you opened would be hostile, so this is deliberate; it does mean "installed it, nothing happened" is expected rather than broken.

**The `Stop` gate is additionally inert until you build its map.** `verify-gate.sh` reads `.crew/verify.json`; with no such file there is nothing to run. `/crew:verify` builds it. Set `verifyGate: false` in `.crew/config.json` to disable the gate without uninstalling.

**Windows — fixed in 0.2.0, corrected in 0.3.0.** In 0.2.0 `guard.sh` and `verify-gate.sh` exited 0 on MSYS/MINGW to "defer" to `.ps1` twins that nothing ever invoked, so on Windows the command guard blocked nothing and the `Stop` gate ran nothing — which reads as "the gate passed" rather than "the gate never ran". 0.3.0 registers **both flavours on every matcher-less event on purpose**, not because each one fires — `hooks.json` has no way to know in advance which shell a given machine actually has, so both are wired and one is expected to fail; `PreToolUse` is the exception, where `guard.sh`/`guard.ps1` and `promote-gate.sh`/`promote-gate.ps1` are registered on separate `Bash` and `PowerShell` matchers instead, so the branch is by *which tool Claude used*, not by OS. The PowerShell side carries `shell: powershell`, a field Claude Code documents and reads — it runs that entry via PowerShell without needing `CLAUDE_CODE_USE_POWERSHELL_TOOL`. What is not configurable is the *default* interpreter for a bare `command` string with no `shell` field: that goes to `sh -c` on macOS/Linux and to **Git Bash** on Windows (PowerShell only when Git Bash isn't installed) — so a `bash` resolved from some non-MSYS parent process is not necessarily what runs it. On Windows this is measured, not hypothetical: Git for Windows ships two `bash.exe` binaries, and `usr/bin/bash.exe` exits 127 running these scripts where `bin/bash.exe` runs them fine, so which one resolves first on `PATH` decides whether the `.sh` side works at all; on a machine where a non-MSYS parent process resolved `bash` to the WSL launcher, the `.sh` side exited 127 on every script while the `.ps1` twin exited 0. **One flavour failing is expected behavior, not a bug** — it is not evidence the hook itself didn't run. What is genuinely unverified is the opposite combination, real hook-runner behavior with **no `pwsh` on Linux**; that was never exercised, so treat it as unconfirmed rather than assumed fine. The remaining requirement on Windows is that Git Bash (or WSL) is on `PATH` for the `.sh` half to have any chance; without any bash at all, that half never fires, and the plugin does not pretend otherwise.

**Windows shell route (T-0040).** On native Windows, crew's long-running jobs (per-step tests and verify-map checks in `/crew:implement`, graphify builds) run through `crew_shell.py run`, which picks the shell from `shellRoute.mode` (`auto`, `wsl`, `powershell`, `gitbash`) and prints one `crew-shell:` line naming the route and why. `auto` uses WSL2 when it is usable and either the repo lives inside WSL or a measurement showed WSL faster; otherwise plain argv runs directly and bash syntax in Git Bash, never pwsh. `wsl` refuses with exit 3 rather than fall back, and a bash string never goes to pwsh. `/crew:status` gains a Windows-only `shell` line. No hook changed, and nothing changes on Linux, macOS or inside WSL.

**`python3` is no longer required.** The scripts resolve `python3`, then `python`, then `py`, and `guard.sh` prefers `jq` when it is present. With none of them available the affected hook says so on stderr and exits 0 rather than failing open in silence.

**Auto wrap-up** (always on) changes what happens around the handoff, not whether it happens:
- Auto wrap-up changes what `context-watch` tells the session to do at `warnAt` — reach a stopping point and write the handoff, instead of just asking for one. **The `/clear` itself stays manual regardless of this setting, because no hook can trigger one** — a hook runs as a child process and cannot reset its parent's conversation. Without stating that plainly, the feature reads as broken (why doesn't it actually clear?) rather than as what it is: bounded by a real constraint.
- Resuming needs no setting since 1.0.0: the context hook opens the next `SessionStart` after `/clear`, `/compact` or a resume already holding the last handoff, as `additionalContext`. The session opens **with the handoff in view**; it does not start working unattended. A human still gives the first turn.

### The code graph

`crew-graph` (below) wraps the third-party `graphify` CLI to build a code
graph at `graph.out` (default `graphify-out/graph.json`, configurable in
`.crew/config.json`), and `/crew:onboard --refresh` uses it to bring the code
map's graph facts forward. Neither is a hook — nothing here runs on its own — but both assume
`graphify` is on `PATH`, which is a **separate, off-by-default install**:
menu item 22 (`uv tool install graphifyy` — the PyPI package is `graphifyy`,
double-y; the CLI it installs is `graphify`). A keyless build needs both
`--no-viz` and `--code-only`: without `--code-only`, `graphify` errors on any
repository containing docs, rather than skipping them. Before any build,
`crew_graph_ignore.py --check` confirms graphify will read no
secrets-denylisted file: `.gitignore` does not stop graphify reading a tracked
file, so the root `.graphifyignore` must exclude every one, and `--write` adds
what is missing. `/crew:graph` is the one command for it (L-0667): `--status`
prints one read-only line (fresh or not, the tracked pair, the denylist, the
line a refresh runs), and `--refresh` runs that check, then the repo's
sanctioned build (`graphify update .` where `GRAPH_REPORT.md` is tracked,
else the code-only build), then proves the report's `## Summary` counts match
`graph.json`'s `nodes` and `links`; it never commits. Exporting the graph
into Obsidian is gated on `graph.obsidian.confirmed` being set explicitly by
the user in `.crew/config.json`; no crew command ever sets that flag itself.

### The emergency lane

`/crew:emergency` is a time-boxed, recorded decision to stop gating while
something is actually broken. `.crew/incident.json` is the whole mechanism:
while it exists and its `expiresAtEpoch` is in the future, `verify-gate` exits 0
without running the checks and `promote-gate` computes its preconditions,
records the ones that failed, and allows the deploy anyway. Everything skipped
goes to `.crew/incident-skips.log`, one row per gate and reason, and
`/crew:emergency end` turns that into `.work/INCIDENT-<id>.md` plus an archived
record under `.crew/incidents/`.

Three properties are worth stating, because they are what make this safe enough
to ship:

- **It expires on its own.** The gates compare an integer epoch; no command runs
  and no file is touched to re-gate. Forgetting to close an incident - the
  realistic failure, since nobody forgets to declare one during an outage -
  cannot leave a repository permanently ungated. The stand-down
  is 120 minutes (fixed, L-0725) and `extend` is capped at `emergency.maxTtlMinutes` (480),
  measured from *now* each time, so repeated extensions cannot drift.
- **There is no command guard to stand down.** `guard.sh` / `guard.ps1` was
  REMOVED in 0.19.52, so nothing inspects a Bash or PowerShell command at any
  time, incident or not. Force pushes, destructive Terraform verbs, history
  rewrites and secret reads are no longer refused by crew. What still stands
  down under an incident is the `verify` and `promote` gates, which is
  precisely when someone is
  tired enough to need that hook.
- **A repo can forbid it.** `emergency.standDown: false` in `.crew/config.json`
  keeps every gate gating; the incident is still declared, recorded, and named
  in the session brief. For a repository where skipping verification is not a
  decision anyone local gets to make.

Every session start says so while an incident is open, and keeps saying so
after it expires unclosed - `incidentActive` and `incidentUnclosed` are the two
highest-priority PM triggers, above `upgradeNeeded`, and the incident line sits
in the brief's quiet lines so no line cap can truncate it away.

Enforcement is session-local, like every other gate here: an incident stands
the hooks down for sessions in this repository on this machine. It does nothing
to CI or to branch protection.

### Commands — all 40 commands, explicit<!-- claim: plugin-commands:crew -->

<!-- claim: plugin-command-table:crew -->
| Command | Purpose |
|---|---|
| `/crew:approve <ticket-id>` | Approve a ticket's plan - only you can, by typing this, unless you opt `/crew:autopilot` into `autopilot.approval`; the prompt hook records the receipt |
| `/crew:autopilot [status\|run\|sleep\|wake\|focus] [ticket id\|off]` | Report a ticket's standing (`status`, read-only) or drive it through the lifecycle until a human is needed (`run`) - off until `autopilot.mode: plan`; accepting a review with a BLOCK always stops (with `autopilot.maxAutoReplans` at 1 or more, an out-of-rounds BLOCK round is rejected by `crew_autopilot.py auto-reject` and replanned instead, capped), and plan approval stops unless `autopilot.approval` lets `crew_autopilot.py approve` write the receipt (needs `scope.allowCliApproval: true`); its other writers are `sleep` and `wake`, which start or end sleep mode now (until L-1504 a manual sleep only tightens a day value) and write only `<git-common-dir>/crew/autopilot-sleep.json` (`sleep` needs `scope.allowCliApproval: true`); `focus <id>` / `focus off` set or drop an explicit lock on one ticket in `<git-common-dir>/crew/autopilot-focus.json` (an active ticket alone is not focus), refusing other tickets and stopping on a change outside Touch; `autopilot.deploy` (default `none`) says where a deploy may run unattended - production only with `environments.prodUnattended` true in both layers |
| `/crew:brainstorm <what needs doing>` | Brainstorm a request into an approved direction, before it becomes a spec |
| `/crew:change <new \| status <id> \| close <id> \| list>` | File, check and close a change request — SDP, Jira or local |
| `/crew:config [--show \| --models]` | Show where every crew setting comes from; with no argument, a menu that sets the machine or repo config and deletes the repo config with a backup |
| `/crew:config-setup` | Set up crew config from a menu - machine or repo layer, dry run then apply, or delete the repo config |
| `/crew:confirm-config <change_id>` | Confirm a sensitive config change (a `humanOnly` opt-out) - only you can, by typing it twice; the prompt hook records each confirmation (crew 1.3.33). Typed with no id, it records nothing and lists the pending proposals (crew 1.3.69) |
| `/crew:debug <the symptom, or a ticket id, e.g. "login 500s after deploy" or T-0042>` | Find the cause of a defect before anyone proposes a fix |
| `/crew:diagram <architecture \| data-flow <area> \| process <name> \| sequence <flow> \| refresh>` | Create or refresh diagrams from the actual code |
| `/crew:graph [--status \| --refresh \| --query "<question>"]` | The code graph - one-line status, the repo's sanctioned refresh with the pair check, and queries |
| `/crew:docs [--audit]` | Update the documents this change should touch — and only those |
| `/crew:done <ticket id>` | Close a ticket - needs an accepted review receipt, a verify gate settled for HEAD (every rule passed here, or the CI receipt VERIFIED), a passing completion audit, current artifacts |
| `/crew:emergency <what is broken> \| status \| extend [minutes] \| end` | Declare an incident - stand the gates down, spin up parallel investigation lanes, and record what was skipped |
| `/crew:fix <one sentence - what is wrong and where>` | The light path - every lifecycle phase present, each compressed to one step |
| `/crew:gate <disable \| enable \| status> <github \| bitbucket>` | Take a repository's merge gate down and put it back, from the export |
| `/crew:handoff [--clear]` | Write the handoff note for the next session |
| `/crew:help [command \| question \| commands \| ticket id]` | What to do next, and what any crew command is for - with no argument, where you are, the one command to type next and 2-3 related ones in at most 8 lines; read-only, it never runs what it names |
| `/crew:implement <ticket id>` | Implement an approved plan for a ticket, then tests, docs and review |
| `/crew:init [--status \| --phase N]` | Guided phased setup for this repo — resumable, one phase at a time |
| `/crew:jira-sync <ISSUE-KEY> [--push]` | Sync a ticket between Jira (via MCP) and the local cache |
| `/crew:migrate [--preview \| --apply \| --rollback <backup-dir>]` | One-time move of a 0.20 crew setup to the 1.0 layout - preview, backup, atomic apply, rollback; a pre-0.20 config is upgraded first, in the same run; `.crew/config.json` stays the config crew reads, and a repo `/crew:init` set up never needs it |<!-- claim: crew-config-file:config.json -->
| `/crew:model` | Show or change which model backs each crew role, and probe that it actually answers |
| `/crew:obsidian-sync <T-####> [--push]` | Sync a ticket between an Obsidian Kanban board and the local cache |
| `/crew:onboard [--refresh <subsystem>]` | Learn this codebase once and write a durable, verifiable code map |
| `/crew:plan <ticket id> [--approve]` | Turn an approved spec into a step-by-step plan, then get it approved |
| `/crew:promote <development \| qa \| production> [--dry-run \| --status]` | Promote a build to the next environment, with the full post-deploy proof |
| `/crew:reference [--api \| --features \| --integrations \| --audit \| <area>]` | Generate the API, feature and integrations reference from the code, with anchors |
| `/crew:review [ticket id]` | Independent QA review of the current diff (Codex, Copilot, or Claude - first that probes clean) |
| `/crew:runbook <name \| --from-ticket T-#### \| --audit \| --verify <name>>` | Write, update, or audit operational runbooks |
| `/crew:sdp-sync <REQUEST-ID> [--push]` | Sync a ticket between ServiceDesk Plus (via MCP) and the local cache |
| `/crew:spec <ticket id>` | Fill the ticket contract from an approved direction - Intent, Exclusions, Evidence, Unknowns, Touch, Acceptance checks |
| `/crew:split <ticket-id-or-ISSUE-KEY> [--dry-run]` | Split an oversized ticket into 2-5 children with evidence and one confirmation, through `crew_split.py`'s rulebook: files/Obsidian children are minted and the parent becomes `superseded`; Jira as before; SDP stops |
| `/crew:status [--memory \| --approvals \| --owner]` | Read-only crew status for this repo - config, roster, tickets, what waits on you (`--owner`), review budget, gate, codemap, handoff |
| `/crew:survey [area, e.g. "performance" or "the billing module"]` | Research the app for real gaps and propose options with tradeoffs |
| `/crew:ticket <what needs doing>` | Removed in crew 1.0 - use /crew:spec |
| `/crew:upgrade` | Removed - use /crew:migrate, which upgrades a pre-0.20 config itself |
| `/crew:verify [--refresh] [--price]` | Build or refresh the verification map from evidence |
| `/crew:webtest <ticket id> [--stage spec\|implement\|heal\|evidence]` | Drive Playwright's Test Agents inside the ticket lifecycle - a healer skip is a finding, never accepted |
| `/crew:worktrees [list \| root \| path <branch> \| remove <path> \| hook]` | Where worktrees go (`worktrees.root`, default `~/.claude/crew/worktrees`, outside the repo), a read-only survey of every worktree, and removal of one on your `--yes`; never forces, never moves; the opt-in `WorktreeCreate` hook that also redirects Claude Code's own is yours to register |
| `/crew:work <ticket id>` | Removed in crew 1.0 - use /crew:implement |

First run in a new repository: `/crew:init`, then `/crew:onboard`, then `/crew:verify`. A 0.20 repository runs `/crew:migrate --preview` first.

### Agents — one per `agents/*.md`

crew 1.0 ships four. The interactive session implements; these isolate context,
restrict tools, or supply independent eyes. Stack knowledge that used to be
specialist agents loads on demand as the `stack-*` skills, and nothing sizes
the crew up or down.

| Agent | Tools | Model | Tier | Role |
|---|---|---|---|---|
| `explorer` | read-only + Bash (the Kimi dispatch only) | `opus` | 0 | Maps code, returns summaries not contents |
| `reviewer` | read-only + Bash | `opus` | 0 | Hostile review; the last rung of `qa.order`. Renamed from `qa-reviewer` in 1.0 |
| `security` | read-only + Bash | `sonnet` | 1 | Exploitable defects in the diff |
| `researcher` | read-only + web + Bash (the Kimi dispatch only) | `sonnet` | 2 | External research only — docs, APIs, versions, vendor limits, standards, prior art. Every claim carries its source |

All four are read-only — a restricted tool set is one of the three things that
earns a role its place. `reviewer` runs on `opus` because it shares a model
family with the author when Codex and Copilot are both unavailable, and the
tier is the only compensation left. `explorer` also runs on `opus` (owner
decision, 2026-09-24): it maps unfamiliar code for every other role, and with
the `localgpu` semantic index disabled or unavailable it has only
Read/Grep/Glob, so a wrong map is inherited by everything built on it.

**On Kimi (since L-0777).** Claude Code's subagent `model` field takes Claude
models only, so `explorer`, `researcher` and `security` are thin dispatchers:
when `dev.roles.<agent>` pins `kimi`, one Bash call hands the task to
`hooks/scripts/crew_kimi_agent.py`, which runs the Kimi Code CLI read-only (a
per-role allowlist with no Bash, Write or Edit, and the working tree checked
before and after) and falls back to the Claude model above when Kimi cannot
run. Nothing ships pinned. `security` is family-guarded: a Kimi pin is barred
on Kimi-authored work.

### Bundled skills — 29

These are ordinary skills, scoped to `crew`'s own workflow. They work on every Claude surface, including chat, unlike the hooks and agents.

| Skill | What it covers |
|---|---|
| `crew-setup` | Platform detection **and toolchain resolution**, nine phased setup steps, provider wiring, and reconciling an existing repo `CLAUDE.md` against the template section by section |
| `crew-change` | The change-request template, the ten questions a change board requires, and how each field maps onto ServiceDesk Plus, Jira and a local file |
| `crew-verification` | The change-to-check map, the `_verify/` layout, secrets handling, browser-test policy, and the five promotion gates for development -> qa -> production |
| `crew-context` | Context exhaustion — warn near the limit, write handoffs, resume after a clear or compact |
| `crew-best-practices` | Community best practices for Claude Code, audited against crew — what crew already does, the three architectural rules it departs from and why (ADR 0003), and the five contradictions the source records about itself |
| `crew-docs` | Keeping `CHANGELOG.md`, `README.md`, `SECURITY.md`, `TODO.md` and ADRs current as work lands, plus the anchored API, feature and integrations reference under `docs/reference/` |
| `crew-lint` | Linters and formatters for PowerShell, PHP, Python, Terraform, and JavaScript, wired into the gate |
| `crew-terraform` | `terraform-docs` and `tflint` for a module — header block, `footer.md`, README injection |
| `crew-runbooks` | Writing, indexing, and maintaining operational runbooks |
| `crew-diagrams` | Architecture and data-flow diagrams, with a Visio path |
| `crew-house-style` | House style for a document handed to a human — palette, headings, capitalization, and PDF vs DOCX vs HTML vs plain markdown. Routes generation to `anthropic-office-skills`, `ppt-master` and `visio-diagrams`; falls back to markdown and says so when none is installed |
| `crew-providers` | Codex as reviewer, Gemini as design partner, and verifying either |
| `crew-memory` | Obsidian-backed memory; resolves native-memory vault pointers and saves a memory as one, note first; migrates a memory folder and restores a pointer (`crew_memory.py`) |
| `crew-notify` | Teams and Telegram payload discipline |
| `crew-cloud` | AWS and Azure MCP |
| `crew-graph` | Building and querying the `graphify` code graph, the reconcile shape `/crew:onboard --refresh` reads, and the Obsidian export consent gate |
| `find-skills` | Discovering and installing other skills |
| `crew-debugging` | Root cause before any fix — reproduce, check recent changes, gather evidence from the code map and verification map, one hypothesis tested minimally. Backs `/crew:debug` |
| `crew-brainstorm` | Turn a request into an approved direction before it becomes a spec — one question per message, options with the recommendation first. Backs `/crew:brainstorm`; adapted from `superpowers` (MIT, `NOTICE.md`) |
| `crew-plan` | Turn an approved spec into a step-by-step plan — files, tests and risk per step, no placeholders, self-reviewed against Touch. Backs `/crew:plan`; adapted from `superpowers` (MIT, `NOTICE.md`) |
| `crew-execute` | Execute an approved plan task by task — TDD per step, a ruling instead of a silent deviation. Backs `/crew:implement`; adapted from `superpowers` (MIT, `NOTICE.md`) |
| `crew-standards` | Build-time development standards mined from crew's own QA reviews, generic and per-language (Python and PowerShell so far; other stacks list candidates in their `stack-*` skill); the required pre-review self-check, the reviewer's checklist appendix and the findings-to-standards loop. The one source for code-level rules; the recurring-findings probes are derived from it. Backs `/crew:plan`, `/crew:implement`, `/crew:review` |
| `crew-qa-standards` | Harness (H1-H11), review-process (R1-R12), gate and environment (G1-G5, E1-E7) standards with a report-only audit and a generated QA-process doc; a functional (API, CLI, job, webhook) QA checklist; the able-to-fail rule and the benchmark questions; also the recurring-findings probe index, derived from `crew-standards` (each class names the standards it echoes; the standard wins on a conflict). Backs `/crew:init`, `/crew:migrate`, `/crew:implement` step 2 |
| `stack-angular` | Angular and AngularJS pitfalls, checks and `verify.json` wiring — change detection, RxJS, subscription leaks, injector hierarchy; no gated Angular set yet (set `NG` when earned), its Angular 2+ candidate standards |
| `stack-bash` | Bash pitfalls, checks and `verify.json` wiring — quoting, pipeline exit codes, Git Bash surprises |
| `stack-dotnet` | .NET pitfalls, checks and `verify.json` wiring — DI lifetimes, async, EF Core change tracking, a short .NET Framework 4.8 section; no gated .NET set yet, its candidate standards, conventions and test-framework defaults |
| `stack-node` | Server-side and CLI Node.js/TypeScript pitfalls, checks and `verify.json` wiring — child processes, `fetch` status handling, paging that says it stopped, unhandled rejections, module format, dates, big integers; no gated Node set yet, its candidate standards |
| `stack-php` | PHP 8 pitfalls, checks and `verify.json` wiring — loose comparison, array keys, bound SQL parameters, output escaping, `unserialize`, time zones, a `php -l` rule; no gated PHP set yet, its candidate standards |
| `stack-powershell` | Windows PowerShell 5.1 and PowerShell 7 pitfalls, checks and `verify.json` wiring — encoding defaults, TLS, module compatibility, hardening; the PWSH standards set's pointer and its candidates |
| `stack-python` | Python pitfalls, checks and `verify.json` wiring — mutable defaults, exception widening, async, text/bytes encoding; the PYTHON standards set's pointer and its candidates |
| `stack-sql` | SQL Server, MySQL and PostgreSQL pitfalls, checks and `verify.json` wiring — sargability, NULL semantics, per-engine locking; no gated SQL set yet, its candidate standards and their sources |
| `stack-terraform` | Terraform pitfalls, checks and `verify.json` wiring — state, plan replacements, `count`/`for_each` re-indexing, module interfaces; no gated Terraform set yet (set id `TF` when earned), its candidate standards and settled questions |
| `stack-web` | Playwright web UI testing pitfalls, checks and `verify.json` wiring — role/testid locators, web-first assertions, trace and visual-baseline discipline, accessibility via axe. Backs `/crew:webtest` |

### What it creates in a repository

Setup is nine resumable phases (`/crew:init`), and every artifact it writes is a file you can read and delete.

| Path | Written by | Holds |
|---|---|---|
| `.crew/config.json` | phase 1 | Provider, tracker, memory, context and notification settings |
| `.crew/verify.json` | phase 5 | Which checks a changed path requires, which specialist reviews it, and the promotion sequence per environment |
| `.crew/codemap/` | phase 4 | One note per subsystem, every claim anchored to `file:line` and a sha |
| `_verify/` | phase 3 | `smoke.sh`, `run-all.sh`, `cases/`, and a `README.md` recording what each check covers and when it last proved it could fail |
| `docs/reference/` | `/crew:reference` | Every endpoint, every headless capability and every outbound call (`integrations.md`, linted, judged by the refresh check), anchored |
| `.work/` | as work happens | Tickets, findings, the handoff note, and `PROMOTIONS.md` |
| `CLAUDE.md` | phase 1 | Created if absent; if present, missing sections are **appended, never overwritten** |

`.crew/*` and `.work/` must be gitignored (`.crew/*` with the glob, plus the named un-ignore list `!.crew/codemap/`, `!.crew/endpoints.json`, `!.crew/verify.json`) - the operator creates an approval marker under `.crew/` and the gate writes `.crew/.deploy-in-flight` there, and either one tracked dirties the tree and blocks the next deploy.

### Setup phase order

Source of truth: `crew-setup/phases.md`. Its numbers run 0-8, but its body does
not: the sections appear as 0, 1, 2, 3, 4, 5, 6, then **8** (Promotion gates),
then **7** (First real ticket), and the closing section is titled "After Phase
7". Two things in the file agree that First real ticket runs last — where the
section sits, and that closing heading, whose content ("repeat Phases 0-5 for
the next repo", "run `/crew:survey` now that there is a safety net worth acting
on") only makes sense from the end. Only the numbers disagree, and the phase
table is sorted by number rather than making a claim about order. So the
sequence below is **0-6, 8, 7** — the order the prose runs in, not the order
the numbers suggest.

```mermaid
flowchart TD
    P0["Phase 0 — Platform"] --> P1["Phase 1 — Config & structure"]
    P1 -->|"GATE: claude-md-audit.sh clean — no missing<br/>sections, no unfilled placeholders"| P2["Phase 2 — Providers & notifications"]
    P2 -->|"GATE: one real round trip per provider,<br/>test message actually delivered"| P3["Phase 3 — Smoke harness"]
    P3 -->|"GATE: harness green and not vacuous —<br/>do not proceed red"| P4["Phase 4 — Code map"]
    P4 --> P5["Phase 5 — Verification map"]
    P5 -->|"GATE: every pairing proven by breaking it,<br/>unmapped: fail, no MISSING tool"| P6{"Phase 6 — Browser tests"}
    P5 -.->|"no UI: skip Phase 6 as n/a —<br/>the Phase 5 gate still applies"| P8
    P6 -->|"GATE: passes with no agent attached"| P8["Phase 8 — Promotion gates"]
    P8 -->|"HOOK GATE armed from here on:<br/>promote-gate.sh 4 preconditions,<br/>verify-gate.sh promotion row"| P7["Phase 7 — First real ticket"]
    P7 --> After["After Phase 7:<br/>repeat 0-5 for the next repo,<br/>survey, runbook, scale"]

    STOP["Every arrow is also a stop:<br/>each phase reports and waits for a<br/>human go before the next one runs"]

    classDef hookgate stroke:#c0392b,stroke-width:3px;
    classDef provegate stroke:#d68910,stroke-width:2px;
    classDef note fill:#f7f7f7,stroke:#999999,stroke-dasharray: 3 3;
    class P8 hookgate;
    class P1,P2,P3,P5,P6 provegate;
    class STOP note;
```

**Skippable:** Phase 6 is the only phase that can be marked `n/a` outright, and
only when the repo has no UI. Two phases have optional *parts* without being
skippable themselves — Phase 2's notifications and Cloud MCP halves, and Phase
5's Terraform sub-step, which only applies when there are `.tf` files. Phase 3
can end `blocked`, which is not a skip: it stops the sequence rather than
letting it past.

**Gated.** One gate is mechanical and the rest are written, and the difference
is the point:

- **Phase 8 is enforced by hooks.** `promote-gate.sh` refuses any command
  matching a declared `deploy` entry unless all four preconditions hold for the
  sha at HEAD, and `verify-gate.sh` will not let a turn end after a deploy that
  wrote no `.work/PROMOTIONS.md` row.
- **Phases 1, 2, 3, 5 and 6 are stop-and-prove gates** — written into
  `phases.md`, not enforced by code, but each closed by a named artifact or a
  script's verdict rather than by judgement. Phase 1 is done when
  `claude-md-audit.sh` reports no missing sections and no remaining
  placeholders. Phase 2 is done on a real round trip per provider and a test
  message that arrived, explicitly not on something being found on `PATH`.
  Phase 3 says do not proceed to Phase 4 with a red or vacuous harness. Phase 5
  is done when every pairing has been proven by breaking the code and watching
  the mapped check go red, `"unmapped"` is `"fail"`, and `resolve-tools.sh`
  reports no MISSING tool. Phase 6 is done when `npx playwright test` passes
  **with no agent attached**.
- **Phase 0 needs a human acceptance** — any CRLF or filesystem problem is
  either fixed or explicitly accepted, and nothing is re-cloned without asking.
- **Every phase boundary is a gate**, which is the one that does not belong to
  any phase: setup runs one phase, then stops and reports, and does not chain
  into the next without being told to go.

Phase 4 is the one phase with no gate. Its done-when is satisfied by producing
the code map and **reporting** which areas are still unmapped, so it closes
with known gaps rather than refusing to close on them.

Phases 3 and 5 also arm the machinery the later phases are judged by, which is
the concrete reason they come first. With no `.crew/verify.json` yet,
`verify-gate.sh` falls back to running `_verify/smoke.sh` — Phase 3's artifact
(`plugin/crew/hooks/scripts/verify-gate.sh:122-130`). Once Phase 5 has written
the map, the same gate checks the rules a changed path requires and refuses to
end the turn on unmapped changes (`verify-gate.sh:189-190`).

**Why 8 precedes 7:** Phase 7 is the acceptance test of the assembled system,
so everything it is meant to shake down has to be armed before it runs. Its
output is the awkward-parts feedback, and that feedback is only worth having if
promotion is part of what was exercised. Phase 8 is also where `.gitignore`
grows to cover `.crew/` and `.work/` — the directories Phase 7's `/crew:implement`
immediately starts writing into, and an ungitignored marker there dirties the
tree and blocks the next deploy.

**None of it is durable outside a crew session.** `guard.sh`, `verify-gate.sh`
and `promote-gate.sh` are hooks that live in whichever Claude Code session has
the crew plugin active. A phase marked `done` records that the setup work
happened once; it says nothing about whether the session open right now has the
plugin enabled. A teammate who never installed crew gets none of these gates,
even with `CLAUDE.md`, `.crew/verify.json` and `.crew/STATUS.md` all sitting
there looking fully set up.

Per phase, what it produces and what going wrong looks like:

- **Phase 0 — Platform.** Produces a recorded `platform` block in
  `.crew/config.json` and every tool the repo needs resolved to a form that
  actually runs on this machine (native, or `wsl.exe -e <tool>`). Wrong looks
  like a rule calling `terraform validate` on a shell where terraform only
  exists in WSL — the gate reports "command not found" as a failed check
  instead of a missing tool, and someone loses an afternoon to a config bug
  that was never there. **Gated on a human:** any CRLF or filesystem problem is
  fixed or explicitly accepted, and nothing is re-cloned without asking first.
- **Phase 1 — Config and structure.** Produces `.crew/config.json` (reviewer,
  tracker, memory, `pm.authority`), the repo's `CLAUDE.md` (created, or
  appended to — never regenerated), and the context/handoff settings. **Gated
  by a script:** `claude-md-audit.sh` compares the repo's `CLAUDE.md` against
  the template section by section, and the phase does not close while it still
  reports a missing section or an unfilled placeholder. A placeholder is one of
  the template's own blanks, read from the template on each run; a metavariable
  in a command the repo documents (`git checkout -- <path>`) is not one. Wrong
  looks like a repo ending up crew-managed with no promotion discipline and
  no stop-and-ask list because missing `CLAUDE.md` sections were silently
  skipped, or `pm.authority` resolving to something other than what was just
  chosen because a machine-global file was already deciding it.
- **Phase 2 — Providers and notifications.** Produces a reviewer chain proven
  by one real round trip each (not just found on `PATH`), a design second
  opinion, and a notification channel that has actually delivered a test
  message. **Gated:** presence on `PATH` and a pasted webhook URL do not close
  this phase; a completed call and a message someone actually saw do. Wrong
  looks like an `events` list set to everything — a channel that pings
  constantly gets muted within a week, and a muted channel is worse than none
  because the team believes it is covered.
- **Phase 3 — Smoke harness.** Produces `_verify/` with a green `smoke.sh` in
  under 90 seconds, 5-9 real checks, and a `README.md` recording what each
  covers. **Gated:** does not proceed to Phase 4 with a red or vacuous
  harness — a gate that passes because it checks nothing is worse than no
  gate at all.
- **Phase 4 — Code map.** Produces `.crew/codemap/INDEX.md`, one note per
  subsystem, every claim anchored to a file path and a sha. Wrong looks like
  an anchor asserted without the file having actually been read, or an
  unmapped area folded quietly into "done" instead of reported as a gap.
- **Phase 5 — Verification map.** Produces `.crew/verify.json` mapping
  changed paths to checks with `"unmapped": "fail"`, plus linter and
  Terraform rules, with every pairing verified by breaking the code and
  confirming the mapped check goes red. **Gated:** not done until
  `resolve-tools.sh` reports no MISSING tool either — a rule naming a tool this
  shell cannot run is a check that fails on the turn someone needed it. Wrong
  looks like a pairing that stays green when broken — a coverage hole, and
  finding it is half the point of this phase — or a script in `_verify/` that
  no rule names, so it never runs.
- **Phase 6 — Browser tests (skippable).** Produces Playwright specs and
  visual baselines for the two or three flows where breakage is expensive,
  Chromium only unless there is evidence of a browser-specific bug, and with
  Playwright installed and confirmed by `npx playwright test --list` before any
  spec is written. Explicitly `n/a` when there is no UI; otherwise **gated** on
  `npx playwright test` passing **with no agent attached**. Wrong looks like
  chasing exhaustive coverage instead of the handful of flows that matter, or
  skipping it for a repo that does have a UI because it is the path of least
  resistance.
- **Phase 8 — Promotion gates.** Produces the `environments` block in
  `verify.json` (deploy, smoke, regression, rollback, soak per environment),
  `requireHuman: true` on production, and a rollback runbook with a fresh
  `last verified` date. **The one gate here that is enforced by code rather
  than written down:** from here on, `promote-gate.sh` refuses any command
  matching a declared
  `deploy` entry unless every precondition already holds, and `verify-gate.sh`
  will not let a turn end after a deploy that wrote no promotion row. Wrong
  looks like an `environments` block with five aspirational commands nobody
  has run — it reads as coverage while being worse than an empty file.
- **Phase 7 — First real ticket.** Produces one small, real change carried
  through `/crew:brainstorm` -> `/crew:spec` -> `/crew:plan` -> `/crew:implement` ->
  `/crew:review` -> `/crew:done` end to end, plus the awkward-parts feedback that gets fed back into the command
  prompts themselves. Wrong looks like picking something too large — which
  tests the code instead of the loop — or treating one clean run as proof the
  prompts are good rather than proof this one ticket went well.

The code map and the verification map come before the first real ticket
because work reviewed against nothing is unreviewed. Phase 4 gives the review
something to read the change against, Phase 5 gives it the rules a changed
path must satisfy, and only then is Phase 7's `/crew:review` doing anything a
turn later could not have done by eye. Run the ticket first and the loop still
completes — it just completes against an empty map, which looks exactly like
success.

### Testing

Four committed suites, all sabotage-tested - three under `plugin/crew/hooks/scripts/_test/` and the pytest suite under `plugin/crew/tests/`:

| Suite | Cases | Covers |
|---|---|---|
| `run-tests.sh` | 101 | Every gate: what the command guard blocks and allows, root-level glob matching, the stop-loop exit, all four promotion preconditions, and that `stop_hook_active` never blocks |
| `setup-walkthrough.sh` | 32 | Builds a mixed-stack scratch repo and runs every script phases 0-8 invoke |
| `validate-prompts.py` | 110 | Frontmatter, tool names, referenced agents and paths, read-only agents holding no write tools |
| `tests/` (pytest, one level up) | 324 | The Python behind the hooks: `crew_state`, `crew_context`, both flavours of `context-watch`, and the two gates that stand down. Run it — it is the suite that catches regressions the shell suite cannot see |

What none of them proves is whether the prompts produce good work. Every command and every agent is an instruction to a model; only a live session on a real ticket exercises those, which is what setup phase 7 is for.

### Optional integrations

All off unless configured: Codex as an independent reviewer, Gemini as a design partner, Jira or ServiceDesk Plus over MCP, an Obsidian Kanban board for tickets, Obsidian for memory, and Teams or Telegram for notifications. `crew` works with none of them. The Kanban tracker is the one integration with nothing to connect to — its precondition is a vault directory that exists, not a connector that authenticates.

### Uninstall

```bash
claude plugin uninstall crew@useful-claude-add-ons
```

The hooks go with it. To keep the plugin but stop the `Stop` gate, set `verifyGate: false` in the repository's `.crew/config.json`.

---

## `css-lsp` — CSS, SCSS and Less language server

| | |
|---|---|
| **Source** | [`css-lsp/`](css-lsp) |
| **Version** | 0.1.0<!-- claim: plugin-version:css-lsp --> |
| **Install** | `claude plugin install css-lsp@useful-claude-add-ons`, plus `npm install -g vscode-langservers-extracted` |
| **Menu item** | `repo-plugins` — **off by default**, like every plugin in that group. The `lsp-plugins` row installs it together with the language server |
| **Registers** | 1 LSP server (`css`, for `.css`, `.scss` and `.less`). **No hooks, no commands, no agents, no skills** |
| **Guide** | [`css-lsp/README.md`](css-lsp/README.md) |

Starts `vscode-css-language-server --stdio`, the CSS server from Visual Studio
Code as repackaged in the npm package
[`vscode-langservers-extracted`](https://www.npmjs.com/package/vscode-langservers-extracted),
with `.css` sent as language `css`, `.scss` as `scss` and `.less` as `less`.
Anthropic's official marketplace has no CSS entry.

**`--stdio` is required.** Run bare, the server throws
`Connection input stream is not set` and never reads a request. `.sass`, the
indented syntax, is deliberately not mapped: the server parses SCSS, not
indented Sass.

The npm package is a community repackaging rather than a Microsoft release, and
it also puts the HTML, JSON, Markdown and ESLint servers from the same source on
`PATH`. This plugin starts the CSS one only.

**Nothing runs unless a matching file is opened**, and nothing is written
outside the plugin directory. The language server itself is not installed by
the plugin. Uninstall with `claude plugin uninstall css-lsp@useful-claude-add-ons`.

Not verified: any request beyond `initialize` and `shutdown`, Windows and macOS,
and a Claude Code session against a real stylesheet. The README lists what was
measured.

---

## `gizmoduck` — Nuclei and a multi-tool scan routine, diffed and triaged into tickets

| | |
|---|---|
| **Source** | [`gizmoduck/`](gizmoduck) |
| **Version** | 0.5.11<!-- claim: plugin-version:gizmoduck --> |
| **Install** | `claude plugin install gizmoduck@useful-claude-add-ons` |
| **Registers** | 6 commands, 1 skill. **No agents, no hooks** — nothing runs unless you type a command |
| **Upstream guide** | [`gizmoduck/README.md`](gizmoduck/README.md) |

Runs [Nuclei](https://github.com/projectdiscovery/nuclei) against hosts and websites, or the whole scanner routine (checkov, trivy, dependency-check, semgrep, ZAP, testssl, nmap, nikto, and sqlmap only when confirmed by name) from one manifest, then does the part that usually gets skipped: diffs the run against a baseline so you see what is genuinely new, renders a triaged report, and turns Critical and High findings into ServiceDesk Plus tickets after one batch confirmation. Nuclei is MIT-licensed and self-hosted, so the whole loop runs locally — no export step, no API quota, no findings leaving the machine.

**Only scan assets you own or have written permission to test.** The bundled skill says so in its first paragraph and tells the session to confirm authorisation when a target does not look like the user's. That is a prompt, not an enforcement mechanism: nothing here can tell whose host an IP is, so the check is yours to actually make.

### Commands — 6

| Command | Does |
|---|---|
| `/gizmoduck:scan <target> [sev]` | Scan a URL, host, or a file of one target per line; summarise, report, then confirm the batch and open tickets for Critical and High |
| `/gizmoduck:report <findings.jsonl> [sev]` | Re-render a report from findings already captured — Markdown, HTML, or PDF — without paying for another scan |
| `/gizmoduck:tickets <findings.jsonl> [sev]` | Confirm the batch, then open or sync ServiceDesk Plus tickets from a findings file |
| `/gizmoduck:diff <old.jsonl> <new.jsonl> [sev]` | What is present in the new run and absent from the old, keyed on template plus location |
| `/gizmoduck:update` | Update the Nuclei engine and the community template set |
| `/gizmoduck:doctor` | Which half of the toolchain is missing — `nuclei`, templates, `python`, or the PDF renderer |

`scan` defaults to `--severity critical,high,medium` and reports at High and above; both are overridable per invocation. The severity floor for *tickets* is separate from the floor for the *report*, which is the point — Mediums belong in the document, not in somebody's queue.

### The CLI underneath

Everything is one Python file, `scripts/gizmoduck.py`, with `scan`, `routine`, `summary`, `report`, `tickets`, `diff`, `doctor`, and `update` subcommands. It is usable directly, which matters for scheduling: a cron job or a scheduled task can run the scan and the diff without a Claude session in the loop. `routine <manifest.yaml>` runs every scanner the manifest resolves and exits 4 when any cell did not run, so a scheduler can tell a partial run from a clean one without reading the report.

With `--scan-root <module-dir>` a routine run lands in `<module-dir>/docs/security-scans/<YYYY-MM-DD>/`: `findings.jsonl`, `run-manifest.json`, `report.md`, `report.html`, `report.pdf` when a renderer is present, and `scan-meta.json` (gizmoduck's own schema 1: version, timestamps, the authorization statement, targets, coverage counts and whether coverage was complete, finding counts). A directory that already holds a `scan-meta.json` is refused unless `--replace` is named, and `report --run-manifest` re-renders a routine run with its coverage table. That dated layout is separate from crew's endpoint ledger path, `docs/security-scans/<ep-id>.md`.

`tickets` does not call ServiceDesk Plus itself, and it is gated: without `--yes` it prints a preview of the candidate tickets (severity + subject, one per line), a digest over that exact batch, and the rerun command carrying it, then exits 3 with a `GIZMODUCK_CONFIRMATION_REQUIRED` marker, emitting no records at all. Only with `--yes <digest>` — the digest the preview just printed, passed after the batch has been shown to and approved by the user — does it emit one ticket payload per finding: subject prefixed `[Nuclei <template-id>]`, severity, CVSS, CVE, affected hosts, remediation. A `--yes` whose digest does not match what `tickets` recomputes right now — a different findings file, a different `--min-severity`, findings that changed in between — is refused with `GIZMODUCK_APPROVAL_MISMATCH` rather than silently creating whatever the current batch turns out to be. The session then opens or updates the approved records through the ServiceDesk Plus tools it already has. The template-id prefix is what makes the second run idempotent: a finding whose ticket is still open gets a note instead of a duplicate.

Those payloads are behind `--create`, and the flag withholds rather than warns. A plain `tickets` run returns `"mode": "preview"` with each finding's subject, severity and target count and **no description field at all** — there is no body to file, so a caller that skips the prose still cannot open a ticket from it. `--create` is what generates the bodies, and the command files that ship with the plugin only reach for it after the user has been shown the preview and answered. The `[Nuclei <id>]` de-dupe search is not that confirmation: it chooses between creating a request and noting an existing one, and both of those write.

Findings are deduplicated by template and location before anything is reported or ticketed, so one misconfiguration across forty hosts is one finding with forty affected targets rather than forty findings.

### What it needs installed

`bootstrap.sh` (WSL/Linux) and `bootstrap.ps1` (Windows) fetch the prebuilt Nuclei binary and the community templates. PDF output needs `wkhtmltopdf` — `bootstrap.sh` installs it; on Windows it is `winget install wkhtmltopdf`. Markdown and HTML reports work without it, and `report --format pdf` degrades to saying so rather than producing a truncated file.

Run `/gizmoduck:doctor` before assuming a scan failure is a scan failure. Most first-run problems are a missing template set or a `python` that is not on `PATH` under whichever shell the command landed in.

### Uninstall

```bash
claude plugin uninstall gizmoduck@useful-claude-add-ons
```

Nothing keeps running afterwards — there were no hooks. The Nuclei binary and templates that `bootstrap` installed are outside the plugin and stay where they are.

---

## `localgpu` — the GPU in this machine, as a sidecar

| | |
|---|---|
| **Source** | [`localgpu/`](localgpu) |
| **Version** | 0.1.21<!-- claim: plugin-version:localgpu --> |
| **Install** | `claude plugin install localgpu@useful-claude-add-ons` |
| **Registers** | 6 commands, 1 skill. **No agents, no hooks** — nothing runs unless you type a command. `/localgpu:setup` additionally writes one stdio MCP server into the repository's own `.mcp.json`, which you approve through `/mcp`. The bootstrap separately installs a `localgpu` console script into `$LOCALGPU_HOME/venv`, which Claude Code neither registers nor runs |
| **Upstream guide** | [`localgpu/README.md`](localgpu/README.md) |

Puts a local model behind a repository, in two halves that are installed together and used apart. The **MCP server** is the one that earns its keep: [Ollama](https://ollama.com) serves `nomic-embed-text` for embeddings and `qwen2.5-coder:7b-instruct-q4_K_M` for chat on `127.0.0.1:11434`; a Python MCP server chunks the tree, embeds it into a vector store under `$LOCALGPU_HOME/index/`, and exposes semantic search over it to the session you are already in. The **CLI** is the other half: `localgpu shell` launches a *separate* Claude Code session whose every token comes from the local model, through a proxy that translates the Anthropic Messages API into Ollama's `/api/chat`. No prompt, no file, and no embedding reaches a vendor either way, which is the reason to run it — code that is not permitted to leave the network still gets search by meaning and a fast first-pass answer.

**The local model is a triage tier, not a second opinion.** A 7B model at 4-bit quantization is several tiers below the model reading these commands, and every command that reaches for it says so: `/localgpu:ask` labels its output `qwen2.5-coder:7b (local)` rather than folding it into the session's own prose, refuses to answer when the retrieval came back thin, and always prints the `file:line` excerpts it was given. An unattributed 7B claim inheriting a frontier model's credibility is the failure mode the whole plugin is written around.

### Commands — 6

| Command | Does |
|---|---|
| `/localgpu:setup [--no-pull]` | Six detect-then-act steps: resolve `$LOCALGPU_HOME`, verify Ollama is installed *and* serving, pull the two models (~5 GB), run the bootstrap (venv, dependencies, the `localgpu` CLI), write the config, and register the MCP server. Asks before writing anything, then deliberately hands off rather than indexing — a first build is minutes of GPU time and belongs to a command the user chose to run |
| `/localgpu:doctor` | Seven checks — Ollama, model tags, venv, config provenance, index freshness, MCP registration, VRAM discipline — each `OK`/`WARN`/`FAIL`, reported whether or not they pass, ending in exactly one next step |
| `/localgpu:index [--full] [--root <path>]` | Build or refresh the index. Incremental by default and touching only files whose content hash changed; `--full` confirms first |
| `/localgpu:search <query> [--k N] [--glob <pattern>] [--root <path>]` | Semantic search — `file:line` plus a three-line excerpt. Calls the `search_code` MCP tool directly |
| `/localgpu:ask <question> [--k N] [--glob <pattern>]` | Retrieve with `search_code`, then put the question plus the excerpts to the chat model. Reports the answer, its sources, and the model that produced it |
| `/localgpu:crew` | Report-only: which `crew` roles a local 7B could take over and which it must not, ending in the one route that is supported — `localgpu shell`, a separate session. Writes nothing — not `.crew/config.json`, not an environment variable, not a shim on `PATH` |

`setup` will not install Ollama for you. It registers a background service and a GPU runtime, so the command stops and points at the installer rather than doing it silently.

### The MCP server

`mcp/server.py`, run by the venv's Python over stdio, backed by `config.py` (two config layers — repo `.localgpu/config.json` over machine `$LOCALGPU_HOME/config.json` over built-in defaults, nearest wins), `ollama.py` (the HTTP client), `indexer.py` (walk, chunk, embed) and `store.py` (the vector file). Three tools: `search_code(query, k=10, root=None, path_glob=None)` — the one the commands call — plus `index_status()` (what is indexed, how stale, and whether Ollama answers) and `index_refresh(root=None)`, which refuses rather than queues while another refresh is running.

Registration is per repository: `/localgpu:setup` renders `skills/localgpu/templates/mcp.json` into the repo's `.mcp.json`, expanding `{{LOCALGPU_PYTHON}}`, `{{LOCALGPU_PLUGIN_ROOT}}` and `{{LOCALGPU_HOME}}`. An unexpanded placeholder is a server that will not spawn and a Claude Code error that does not name the cause, so `/localgpu:doctor` checks for it explicitly — and separately checks whether the tools are actually callable in this session, since registering a server is not the same as having approved it through `/mcp`.

### The `localgpu` CLI, and the proxy underneath it

`pyproject.toml` installs one console script, `localgpu` (`cli/localgpu_cli.py`), into `$LOCALGPU_HOME/venv`. It is not a slash command and Claude Code never runs it; it is typed in a terminal, and it resolves only where that venv's `bin`/`Scripts` directory is on `PATH` or the full path is used. Two subcommands:

| Command | Does |
|---|---|
| `localgpu shell [--model M] [--port N] [--keep-alive D] [--verbose] [-- <claude args>]` | Starts the proxy on a loopback port (`--port 0`, a free one, by default) and launches a **separate** `claude` process against it. Trailing arguments pass straight through to `claude` |
| `localgpu proxy [--model M] [--host H] [--port 8817] [--keep-alive D]` | Runs the same proxy in the foreground, verbose, for debugging it or for pointing something other than Claude Code at the local model |

Both preflight against Ollama first — the configured `chat_model` has to be pulled — so a missing model fails before a session starts rather than three prompts into one. `shell` prints a banner naming the model, the proxy URL and the Ollama URL on every launch, because the catch is not enforceable: **everything** in that session is the 7B, including any `/crew:*` command run inside it. It is for exploring and drafting, not for gates.

The child process gets `ANTHROPIC_BASE_URL` and a placeholder `ANTHROPIC_API_KEY`, and it gets `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_PROFILE` **removed**. Either of those outranks the API key and would send the session back to the real API silently, which is the worst possible way to discover you were never on the local model. Your own session, and crew's config, are untouched — that separation is the whole design, and `/localgpu:crew` is where the alternatives are refused in writing.

`cli/anthropic_proxy.py` is the translation that makes the two ends meet, and it exists because they otherwise do not: `ANTHROPIC_BASE_URL` makes the client POST `/v1/messages` in the Anthropic Messages format, while Ollama's OpenAI-compatible surface is `/v1/chat/completions` with a different body — point one at the other and every request 404s. It serves the slice Claude Code actually calls: `POST /v1/messages` (streaming and not), `GET /v1/models`, and `GET /health` (also `/v1/health`). Anything else is a 404 in Anthropic's own error shape.

| Crosses intact | Does not cross, and says so rather than faking it |
|---|---|
| System prompts, multi-turn text, tool definitions, tool calls, tool results, stop sequences, `temperature`/`top_p`/`top_k`, `max_tokens` (as `num_predict`), and both reply modes — non-streaming JSON and Anthropic's SSE event order | **Images** — a 7B coder model has no vision, so an image block becomes a visible placeholder instead of vanishing. **Thinking blocks** — nothing is synthesised. **Prompt caching** — `cache_control` is accepted and ignored, and the usage numbers report zero cache hits. **Token counts** — Ollama's own prompt and eval counts are passed through; they are not Anthropic's tokenizer and will not match it |

One piece of it is not a nicety. `qwen2.5-coder:7b-instruct-q4_K_M` — the model this plugin ships with — answers a tools request by writing `{"name": ..., "arguments": {...}}` into `content` and leaving `tool_calls` empty. Claude Code reads that as prose: the tool never runs, `stop_reason` stays `end_turn`, and nothing errors. `recover_text_tool_calls` promotes it to a real `tool_use` block, under four conditions that all have a must-not-fire test — tools were actually offered, the whole message body is one JSON value, it is an object or a list of objects, and every name is one of the offered tools. Prose that merely discusses JSON fails the second and is left alone. Streaming holds back only text that might still resolve to a bare JSON call, so ordinary prose still streams token by token.

The CLI is installed **editable** on purpose (`pip install -e`, bootstrap step 3): `localgpu_cli.py` resolves its sibling `mcp/` directory from its own `__file__`, and a copied install puts that `__file__` in `site-packages`, where `mcp/` does not exist. That directory is deliberately not a package — the name would shadow the MCP SDK. A non-editable install is detected at import and exits with the fix rather than a bare `ImportError`.

### Hooks — none, deliberately

`localgpu` registers **no hooks**, so **nothing starts running the moment it is enabled**. Every part of it waits to be typed: no `PreToolUse` guard, no `Stop` gate, no `SessionStart` brief. There is no background indexer and no watcher — the index goes stale until someone runs `/localgpu:index`, which is a tradeoff the plugin makes on purpose rather than an omission. A hook here would mean GPU work firing on somebody else's schedule, and on an 8 GB card that is not free: it evicts whatever model was resident.

The heavy things this plugin depends on — Ollama, the virtualenv, and roughly 5 GB of model weights — are installed by `/localgpu:setup`, not by installing the plugin and not by the bootstrap scripts. Ticking `localgpu` in the install menu copies commands, a skill and Python source onto the machine and downloads nothing.

### VRAM is the constraint everything else bends around

Two models, one card. `bootstrap.sh` / `bootstrap.ps1` and every command that touches Ollama hold `OLLAMA_MAX_LOADED_MODELS=1` with a short `keep_alive`, because the failure mode when they co-reside is not an error — it is an index run getting an order of magnitude slower partway through, which reads as "big repo" rather than "misconfigured". `/localgpu:index` checks `/api/ps` before it starts, and `/localgpu:ask` says outright that interleaving an ask with a build is the one combination to avoid.

Changing `embed_model` invalidates the whole index: vectors from two embedding models are not comparable, and appending to a mixed index degrades every search without ever erroring. `manifest.json` records the model the vectors were built with, and a disagreement with the config is a `FAIL` and a forced `--full` rebuild, not a warning.

### Bundled skills — 1

| Skill | Covers |
|---|---|
| `localgpu` | The paths, the two config layers and their precedence, the model tags, the VRAM rules, and the `mcp.json` template the commands render. Every command reads it before acting |

### Testing

Two suites, both run by the venv's Python, neither needing Ollama, a GPU or a network.

| Suite | Covers |
|---|---|
| `mcp/_test/` | Config layering and precedence, the Ollama client, chunking and indexing, and the vector store |
| `cli/_test/` | 46 tests over the proxy: the wire format as pure functions in `test_proxy_translation.py` (system prompts, content blocks, the tool-call round trip, options, non-streaming replies, the SSE event sequence), and the same proxy on a real bound socket against a fake Ollama in `test_proxy_server.py` (routing, status codes, chunked SSE framing, and the text a user sees when Ollama is down or the model is not pulled) |

The proxy suite carries a sabotage log — four regressions reintroduced as real edits to `anthropic_proxy.py`, each confirmed red — and a warning worth reading before adding a file: `cli/_test` has no `conftest.py` on purpose. Both `_test` directories are outside any package, so pytest imports each `conftest.py` under the same top-level name and one silently wins, breaking every `mcp/_test` module that imports helpers from it — but only when both suites run in the same invocation, which is exactly what a full run is. The path setup is inlined in each test module instead.

There are no hooks, so there is no blocking-hook regression suite to sabotage-test. What no test proves is whether a 7B model's answers are any good; that is what the attribution rule in `/localgpu:ask`, and the banner on every `localgpu shell`, exist to keep visible.

### Uninstall

```bash
claude plugin uninstall localgpu@useful-claude-add-ons
```

Nothing keeps running afterwards — there were no hooks. Ollama, the models it pulled, `$LOCALGPU_HOME` (the venv, the config and the index), and the repository's `.mcp.json` entry are all outside the plugin and stay where they are; remove them by hand for no trace. The `localgpu` console script is the one loose end: it was installed editable against the plugin directory, so it stops working the moment that directory goes and wants `pip uninstall localgpu` in the venv rather than being left as a broken entry point.

---

## `obsidian-vault` — one or more Obsidian vaults as Claude Code memory

| | |
|---|---|
| **Source** | [`obsidian-vault/`](obsidian-vault) |
| **Version** | 0.5.5<!-- claim: plugin-version:obsidian-vault --> |
| **Install** | `claude plugin install obsidian-vault@useful-claude-add-ons` |
| **Registers** | 2 agents, 11 commands, 3 skills, 8 hook entries (3 scripts × `.sh`/`.ps1`) across 4 events |
| **Upstream guide** | [`obsidian-vault/README.md`](obsidian-vault/README.md) |

Makes one or more Obsidian vaults Claude Code's durable, token-efficient
memory: code choices, decisions, architecture, links between code, and
patterns - captured automatically at session end, gardened into concepts,
recalled cheaply, and mapped visually. No vault path is hardcoded; it resolves
from an env var, a config file, or Obsidian's own vault registry, in that
order. Named `obsidian-vault` rather than `obsidian` so it cannot collide with
a third-party plugin already named plainly `obsidian`.

**Multi-vault by design.** `~/.claude/obsidian/config.json` models named
vaults (`vaults: { memory: {...}, codegraphs: {...} }`), because a code-graph
export vault commonly runs into hundreds of thousands of notes on the same
machine as a hand-curated one - a different scale with a different set of
rules. Local REST API is per-vault, so this plugin registers one MCP server
per vault, never one server juggling two.

### Hooks — the part that runs without being asked

Three scripts across four events (`vault-capture` is registered twice, for
`SessionEnd` and `PreCompact`), each a `.sh`/`.ps1` pair delegating to one
shared Python module per script, so the two flavours cannot drift - 8 hook
entries.

| Script | Event | What it does |
|---|---|---|
| `bridge-status.sh`/`.ps1` | `SessionStart` | Probes **every configured vault's** Local REST API bridge (each on its own port) and states plainly whether each `mcp__obsidian-<name>__*` will work this session, with the specific fix for each failure mode (not running, wrong port enabled, rejected key). Never blocks - a `SessionStart` hook cannot, and "the bridge is down" is information, not a reason to refuse a turn. Claims the session once via a lock file so both interpreters firing (normal on Windows) does not print the context twice. |
| `vault-guard.sh`/`.ps1` | `PostToolUse` on `Edit`/`Write`/`MultiEdit` | Enforces the *default* vault's frontmatter contract, ASCII-only rule, and canvas well-formedness. **The frontmatter and ASCII rules ship OFF; the canvas shape check ships ON** in `~/.claude/obsidian/config.json` (`checkCanvas` defaults true - a `.canvas` that does not parse opens blank with no error, and checking costs nothing) - a fresh install must not reject prose against a different vault's house rules. `/obsidian-vault:init` turns a toggle on only when it finds the matching rule stated in the target vault's own `CLAUDE.md`. Can block (exit 2) with the specific violation and fix on stderr. A non-default vault (a generated code-graph vault, say) is never held to this contract. |
| `vault-capture.sh`/`.ps1` | `SessionEnd`, `PreCompact` | Appends one line (session id, cwd, transcript path) to the default vault's `inbox/pending-reflect.md` for the gardener to process later. Costs nothing, never raises - a capture miss must not break a session. |

**This is what "the moment the plugin is enabled" means in practice:**
`bridge-status` fires on every session start once at least one vault resolves,
and `vault-guard` fires on every edit to a file inside the default vault - but
with the frontmatter and ASCII rules off by default, a fresh install changes
nothing about the prose you can write until `/obsidian-vault:init` or you turn
a toggle on deliberately. A `.canvas` file is the exception: `checkCanvas`
defaults true, so a canvas that does not parse is rejected on a fresh install.

**`vault-guard` is the one hook that can block**, and ships a committed,
sabotage-tested regression suite: `obsidian-vault/hooks/scripts/_test/run-tests.sh`
(65 assertions, must-block and must-allow, including one proving the config
toggles actually gate the checks, and three holding the three defaults above to
a config that carries no `guard` key at all). Sabotage-tested means exactly that: the ASCII check
was disabled once during development to confirm the suite goes red rather than
staying green, per this repo's rule that a hook allowed to block needs proof
its suite can catch a real regression, not just that the suite exists.

### Commands — 11

| Command | Does |
|---|---|
| `/obsidian-vault:init [name] [path]` | Install/configure Obsidian, the REST bridge, and this plugin's config for one vault - see the `obsidian-setup` skill for the full steps |
| `/obsidian-vault:doctor` | Diagnose every configured vault's bridge by running `vault_ops.py diagnose`, plus a git-configured-but-not-a-git-repo default vault (Obsidian Git firing into the void on a timer), `CLAUDE.md` drift against what the filesystem actually shows, gardener staleness, and empty structural folders. Read-only, and its tool list enforces that rather than asserting it - the acting is `/obsidian-vault:repair` |
| `/obsidian-vault:repair` | The acting counterpart to `doctor`: reassign colliding ports, reload a vault so a `data.json` edit takes effect, and re-register its MCP server, for one vault or all. Shows the plan before applying and takes a yes per operation |
| `/obsidian-vault:install` | Enable the plugin set the vault's **profile** calls for - the Local REST API floor for any vault Claude must reach, plus `code-graph` for a generated vault or the fuller authored set for a human one - check the new vault's ports against every other vault's, then register its MCP server. Each plugin is confirmed on its own; a set is never enabled behind one yes |
| `/obsidian-vault:note <type> <title>` | Create a note that satisfies the memory contract on the first write, from the templates this plugin now ships - `memory`, `concept`, `decision`, `session`, `source`, `design` |
| `/obsidian-vault:optimize` | Reports per-plugin cost on a large vault (index size, what depends on it); every install or removal proposed and confirmed one at a time, never batched behind a single yes |
| `/obsidian-vault:canvas <topic>` | Builds/refreshes a `.canvas` from a topic's wikilink neighborhood - delegates to the `obsidian-canvas` skill for the JSON Canvas mechanics where that skill is installed |
| `/obsidian-vault:map <area>` | Builds/refreshes a Map-of-Content note, grouped by the vault's own taxonomy |
| `/obsidian-vault:graph [repo] [vault]` | Builds the code graph (`graphify . --no-viz --code-only`, both flags) and exports it (`graphify export obsidian`, a separate subcommand - `--obsidian` on the build command is silently ignored) into a dedicated, separately-configured codegraphs vault laid out `<org>/<repo>/`; a short stub note also lands in the default vault |
| `/obsidian-vault:garden` / `/obsidian-vault:reflect <topic>` | On-demand dispatch of the two agents below |

### Agents — 2

| Agent | Role |
|---|---|
| `obsidian-vault:gardener` | Distills queued sessions (`inbox/pending-reflect.md`) into concept/decision/daily notes with populated provenance. Never invents a locator, quote, date, hash, or confidence score - `authority: unknown` is a correct value, a guessed one is not. Writes corrections as visible passages, never silent overwrites. Touches git only if the vault already has it - never runs `git init` itself. |
| `obsidian-vault:reflector` | Read-only. Answers "what does the vault know about X" and explicitly surfaces contradictions between notes rather than smoothing them over. Never writes. |

Neither is scheduled by this plugin - see the `obsidian-scheduling` skill for
wiring one to Task Scheduler, cron, or a systemd user timer, including the
unattended-permissions tradeoff (`--dangerously-skip-permissions` is what
makes an unattended run possible at all) stated plainly rather than left in a
script comment.

### Bundled skills — 3

| Skill | For |
|---|---|
| `obsidian-setup` | The full per-OS install, per-vault Local REST API configuration, and per-vault MCP registration steps `/obsidian-vault:init` follows, plus the `enableInsecureServer`/HTTPS-port and "Obsidian looks up but isn't" troubleshooting that a wrong guess here silently breaks |
| `obsidian-memory-contract` | The six-key frontmatter contract, evidence rules, tag discipline, canvas-holds-no-facts rule, and the filesystem-over-MCP performance rule at scale (~50k+ notes) - and explicitly does not apply one vault's contract to another. Ships two portable profiles (`profiles/memory-vault.md`, `profiles/canvas-maps.md`) carrying those conventions without one vault's paths baked in; the vault's own `CLAUDE.md` still wins wherever either differs |
| `obsidian-scheduling` | Cross-platform reference for scheduling the gardener/reflector unattended - Task Scheduler, cron, systemd user timers |

### What it creates

`~/.claude/obsidian/config.json` - user-level, not per-repo: a vault is one
resource shared across every project's sessions, unlike crew's
`.crew/config.json`. Never commit this file to a project repo.

### Testing

`obsidian-vault/hooks/scripts/_test/run-tests.sh` covers `vault-guard.py` as
described above. What it does not prove: whether the commands and agents
produce good gardening or good canvases, or whether multi-vault resolution
behaves correctly against a second real vault (verified here only against the
single real vault on the machine that built it) - those need a live session
against a real second vault.

### Optional integrations

Obsidian itself and `graphify` are both installed by `/obsidian-vault:init`/
`/obsidian-vault:graph` only if missing, and only with confirmation for
anything that writes outside `~/.claude/`. The plugin works against an
already-set-up vault with none of its own install steps run.

### Related tooling this plugin does not absorb

`vault-automation/` (Windows-only capture/gardener scripts) has been retired
now that this plugin covers the same ground cross-platform; the root
`README.md` no longer documents it as a runnable quickstart.
`claude-obsidian-setup/` targets a different thing entirely - vault creation
for the third-party `claude-obsidian` plugin's own conventions - and was left
untouched. See `obsidian-vault/README.md`'s "Related" section for the full
accounting.

### Uninstall

```bash
claude plugin uninstall obsidian-vault@useful-claude-add-ons
```

The hooks go with it. `~/.claude/obsidian/config.json` is left in place;
delete it by hand for no trace.

---

## `powershell-lsp` — PowerShell language server in Windows PowerShell 5.1

| | |
|---|---|
| **Source** | [`powershell-lsp/`](powershell-lsp) |
| **Version** | 0.1.0<!-- claim: plugin-version:powershell-lsp --> |
| **Install** | `claude plugin install powershell-lsp@useful-claude-add-ons`, plus an unzipped PowerShell Editor Services release. **Windows only, and never together with `pwsh-lsp`** |
| **Menu item** | `repo-plugins` — **off by default**, like every plugin in that group. Ticked there, it is still installed only on Windows without `pwsh`. The `lsp-plugins` row picks between it and `pwsh-lsp` and installs Editor Services |
| **Registers** | 1 LSP server (`powershell`, for `.ps1`, `.psm1` and `.psd1`). **No hooks, no commands, no agents, no skills** |
| **Guide** | [`powershell-lsp/README.md`](powershell-lsp/README.md) |

Starts [PowerShell Editor Services](https://github.com/PowerShell/PowerShellEditorServices)
inside Windows PowerShell 5.1 (`powershell.exe`), for Windows machines that do
not have PowerShell 7. Upstream supports 5.1 on a best-effort basis; where
`pwsh` exists, `pwsh-lsp` is the one to install.

**It serves the same three extensions as `pwsh-lsp`, and Claude Code runs one
server per extension**, so the two must never both be installed. The install
scripts enforce that: `powershell-lsp` goes in only on Windows, only where
`pwsh` does not resolve, and only where `pwsh-lsp` is not already there.

**It starts its server process with `-ExecutionPolicy RemoteSigned`.** Windows
PowerShell's default policy on a client, `Restricted`, runs no script at all.
The flag covers that one process and changes no machine or user setting; a
policy set by Group Policy still wins. The README sets this out.

The launcher, `scripts/pses-launch.ps1`, is the same file `pwsh-lsp` ships. It
finds Editor Services under `PSES_BUNDLE_PATH` or
`%LOCALAPPDATA%\powershell-editor-services`, and writes nothing to stdout.

**Nothing runs unless a matching file is opened.** Editor Services is not
installed by the plugin. Uninstall with
`claude plugin uninstall powershell-lsp@useful-claude-add-ons`; the unzipped
release stays where it is until you delete it.

**Not verified: that it starts at all.** No Windows machine was available, so
this plugin has never been run. The README lists exactly what was and was not
measured.

---

## `pwsh-lsp` — PowerShell language server in PowerShell 7

| | |
|---|---|
| **Source** | [`pwsh-lsp/`](pwsh-lsp) |
| **Version** | 0.1.0<!-- claim: plugin-version:pwsh-lsp --> |
| **Install** | `claude plugin install pwsh-lsp@useful-claude-add-ons`, plus `pwsh` on `PATH` and an unzipped PowerShell Editor Services release. **Never together with `powershell-lsp`** |
| **Menu item** | `repo-plugins` — **off by default**, like every plugin in that group. Ticked there, it is installed only where `pwsh` resolves. The `lsp-plugins` row picks between it and `powershell-lsp` and installs Editor Services |
| **Registers** | 1 LSP server (`powershell`, for `.ps1`, `.psm1` and `.psd1`). **No hooks, no commands, no agents, no skills** |
| **Guide** | [`pwsh-lsp/README.md`](pwsh-lsp/README.md) |

Starts [PowerShell Editor Services](https://github.com/PowerShell/PowerShellEditorServices)
inside PowerShell 7 (`pwsh`), on Windows, Linux and macOS, with all three
extensions sent as language `powershell`. Anthropic's official marketplace has
no PowerShell entry.

**It serves the same three extensions as `powershell-lsp`, and Claude Code runs
one server per extension**, so the two must never both be installed. The install
scripts enforce that in both rows that can install them.

**It ships a launcher**, `scripts/pses-launch.ps1`, for three reasons. Editor
Services is an unzipped release, not a command, so its location is resolved at
start-up: `PSES_BUNDLE_PATH`, then `~/.local/share/powershell-editor-services`
(Linux, macOS) or `%LOCALAPPDATA%\powershell-editor-services` (Windows).
Started bare, Editor Services writes `PowerShellEditorServices.json` into the
current directory, which is the project; the launcher sends that file to the
temp directory and removes it on exit. And stdout is the LSP stream, so the
launcher writes nothing to it: a missing release is one line on stderr and
exit code 1.

**The install scripts download Editor Services, pinned.** One release zip,
v4.7.0, checked against a sha256 written in both scripts; a mismatch is refused
and nothing is unpacked. They do not install PowerShell 7 itself.

**Nothing runs unless a matching file is opened.** Neither `pwsh` nor Editor
Services is installed by the plugin. Uninstall with
`claude plugin uninstall pwsh-lsp@useful-claude-add-ons`; the unzipped release
stays where it is until you delete it.

Not verified: Windows and macOS, any request beyond `initialize` and
`shutdown`, and a Claude Code session against a real script. The README lists
what was measured.

---

## `rule-of-two` — two adversarial reviewers from different model families

| | |
|---|---|
| **Source** | [`rule-of-two/`](rule-of-two) |
| **Version** | 0.1.3<!-- claim: plugin-version:rule-of-two --> |
| **Install** | `claude plugin install rule-of-two@useful-claude-add-ons` |
| **Registers** | 1 agent, 2 commands, 0 skills, 0 hook entries |
| **Upstream guide** | [`rule-of-two/README.md`](rule-of-two/README.md) |

Two reviewers tear apart the same Claude Code agent, skill or plugin against
one shared rubric, and neither sees the other's findings: a Claude subagent on
Fable, and a Codex agent on `gpt-6-astra` driven through `codex exec`. They are
picked from different model families on purpose - a second opinion from the
same family shares the first one's blind spots, which is the failure mode this
plugin exists to avoid.

**Coverage is a reported outcome, not an assumption.** If Codex is missing,
unauthenticated, times out or its model is retired, the report's own title says
this is one review and not two. If the two model names cannot be resolved to
families, it says "could not tell" rather than claiming independence. The title
and the banner are both derived in code from a five-value coverage enum in
which `UNKNOWN` is a real value, and the word "independent" appears in the
report only under `TWO_CROSS_FAMILY`. A single-reviewer report never ships
under the Rule of Two name.

**No hooks.** Deliberate invocation only: `/rule-of-two:review <path>` runs the
review, `/rule-of-two:config` reports which two models are configured and what
their families resolve to.

**Standalone.** It carries its own two-model configuration and never reads
crew's. It can hand its findings to crew as work if crew happens to be
installed, but it does not require crew, read crew's config, or fail without
it.

### Scope

The first cut reviews Claude Code **artifacts** - agents, skills, commands and
plugins - against the repo's `Skill-Authoring-Standard.md` and the failure
shapes recorded in `CLAUDE.md`. It is not an architecture, plan, product-idea
or code-diff reviewer; for those, use crew's `architect-reviewer`, `planner` or
`code-reviewer`.

### Tests

`plugin/rule-of-two/scripts/_test/test_rule_of_two.py` asserts against the
**rendered report text** rather than the function that computes coverage, and
stubs the subprocess layer so no real `codex` is launched. `--sabotage` breaks
one guard at a time and asserts the suite goes red, then restores it: the
renderer banner, the title, the evidence gate, the family-alias matching, and
the verdict line.

### Uninstall

```bash
claude plugin uninstall rule-of-two@useful-claude-add-ons
```

Nothing outside the plugin directory is written, so there is nothing to clean
up.

---

## `sql-lsp` — SQL language server (sqls), with no connection shipped

| | |
|---|---|
| **Source** | [`sql-lsp/`](sql-lsp) |
| **Version** | 0.1.0<!-- claim: plugin-version:sql-lsp --> |
| **Install** | `claude plugin install sql-lsp@useful-claude-add-ons`, plus the `sqls` binary on `PATH` |
| **Menu item** | `repo-plugins` — **off by default**, like every plugin in that group. The `lsp-plugins` row installs it together with the language server when Go is present |
| **Registers** | 1 LSP server (`sqls`, for `.sql`). **No hooks, no commands, no agents, no skills** |
| **Guide** | [`sql-lsp/README.md`](sql-lsp/README.md) |

Starts [`sqls`](https://github.com/sqls-server/sqls) for `.sql` files.

**It ships no database connection, DSN, host or credential.** Without one,
`sqls` gives keyword completion and formatting and nothing schema-aware. It
does not publish diagnostics, document symbols or references in either mode, so
with no connection the gain for Claude Code is small. That is stated here so
nobody installs it expecting more.

**Connecting it is the user's decision.** Schema-aware completion, hover and
go-to-definition need a `sqls` config the user writes
(`~/.config/sqls/config.yml`); the README gives a placeholder-only example.
`sqls` opens a live connection with whatever account it is given and can
execute queries as that account, so the README says plainly to use a read-only
account, to keep the file out of every repository, and that pointing it at a
production database is a choice to make on purpose.

**Nothing runs unless a `.sql` file is opened**, and nothing is written outside
the plugin directory. Uninstall with
`claude plugin uninstall sql-lsp@useful-claude-add-ons`; a `sqls` config the
user created is theirs and is left alone.

Not verified: anything with a database connected, the `go install` route,
Windows and macOS. The README lists what was measured.

---

## `terraform-lsp` — Terraform language server (terraform-ls)

| | |
|---|---|
| **Source** | [`terraform-lsp/`](terraform-lsp) |
| **Version** | 0.1.0<!-- claim: plugin-version:terraform-lsp --> |
| **Install** | `claude plugin install terraform-lsp@useful-claude-add-ons`, plus the `terraform-ls` binary on `PATH` |
| **Menu item** | `repo-plugins` — **off by default**, like every plugin in that group. The `lsp-plugins` row installs it together with the language server where Homebrew or `winget` is present |
| **Registers** | 1 LSP server (`terraform`, for `.tf` and `.tfvars`). **No hooks, no commands, no agents, no skills** |
| **Guide** | [`terraform-lsp/README.md`](terraform-lsp/README.md) |

Starts HashiCorp's [`terraform-ls`](https://github.com/hashicorp/terraform-ls)
as `terraform-ls serve`, with `.tf` sent as language `terraform` and `.tfvars`
as `terraform-vars`, the IDs the server's own usage guide requires. `.tf.json`,
`.tfvars.json` and the `*.hcl` family are deliberately not mapped.

Provider-aware answers need the provider schemas, which the server reads from a
working directory where `terraform init` has run. The server never runs `init`,
`plan` or `apply`, and the plugin passes it no credentials.

**Nothing runs unless a matching file is opened**, and nothing is written
outside the plugin directory. The language server itself is not installed by
the plugin. Uninstall with
`claude plugin uninstall terraform-lsp@useful-claude-add-ons`.

Not verified: Windows and macOS, and a Claude Code session against a real
Terraform module. The README lists what was measured.
