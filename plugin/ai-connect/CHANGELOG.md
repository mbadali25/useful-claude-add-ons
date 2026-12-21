# Changelog

## [0.2.21] - 2026-12-20

Tests only: `test_child_sees_the_built_environment_not_the_callers` compares the child's HOME with bash's `-ef` instead of path text, so it passes under Git Bash on Windows (CLDDEV-243). No behaviour change.

## [0.2.20] - 2026-12-20

The client waits 30 s (was 5 s) for a Bridge answer to `peer_list` and `peer_history`. `AI_CONNECT_REQUEST_TIMEOUT` (float seconds) overrides it; an empty, unparsable, non-finite or `<= 0` value is ignored (CLDDEV-230). 0.2.18 and 0.2.19 are not released: open PRs #854 and #861 hold those numbers.

## [0.2.17] - 2026-11-09

Release bump only: merges main's 0.2.13 (configurable root install) and 0.2.14 (test fix) into the TLS pinned-fingerprint line. `install.sh` opens both ports (9999, 10000) through `$SUDO`. No other behaviour change.

## [0.2.16] - 2026-11-08

Lint only (CI pylint on 0.2.15): two lines over 120 characters, a reimport of `join_codes` in `installer.py`, and `PinnedSocket`'s abstract `SSLSocket` methods. No behaviour change.

## [0.2.15] - 2026-11-08

TLS with a pinned certificate fingerprint (installer phase 1, part 2). The transition release: the Bridge serves `wss://` and plain `ws://` side by side; **0.3.1 serves `wss://` only**.

### Added
- `bridge_tls.py`: the Bridge makes a self-signed EC P-256 certificate on first start (or `ai-connect bridge cert show`), valid 730 days (`server.tls.validity_days`), in `~/.config/ai-connect/tls/` (directory 0700, key 0600; on Windows an ACL of the current user alone). A key that group or others can read stops the Bridge. Generation uses `cryptography` (now pinned, `cryptography==50.0.2`; it was already in the venv through fastmcp); the TLS contexts and the pin check use the stdlib `ssl` only
- `wss://` on its own port, `server.tls.port` (default `server.port + 1`, 10000): TLS and plain WebSocket cannot share one socket without sniffing the first byte, which would hide client addresses from the logs and the join rate limit. `server.tls.enabled` (default true), `server.tls.required` (default false; true opens no `ws://` listener at all)
- Clients pin the certificate by its SHA-256 (`client.bridge_fingerprint`): the digest is checked inside the TLS handshake, before the WebSocket upgrade carries a token or a join secret. No CA, no hostname check. A mismatch fails closed (`PinMismatch`), the MCP client stops reconnecting (like a refused token, `peer_status` says why) and nothing ever falls back to `ws://`. MCP client, watcher, observer/user client and `deploy/config_tool.py` (`verify`, `smoke --fingerprint`, `client --fingerprint`) all build `wss://` with the pin
- Join codes carry the fingerprint and the `wss://` port; `ai-connect join` redeems over TLS with that pin and writes `client.bridge_url: wss://...` and `client.bridge_fingerprint`
- `ai-connect bridge cert show|rotate`, `ai-connect pin <fingerprint> [--port N]` (checks the certificate at the Bridge first, refuses a mismatch), `ai-connect join --token-file ... --fingerprint`, `ai-connect bridge invite --plain` (a code without a fingerprint, for a machine still on 0.2.6 to 0.2.8); `status` shows the pin and whether the Bridge's certificate matches it
- `installer.py config --server` pins the Bridge machine's own peer to its own certificate over `wss://`

### Changed
- A config that pairs a fingerprint with `ws://`, or `wss://` with no fingerprint, is refused (a downgrade, or a connection with no trust anchor)
- Plain `ws://` is deprecated: the Bridge logs a warning at start and once per client address; a client on `ws://` logs one warning per process (to its log, never to bare stderr). Codes without a fingerprint still join over `ws://`, with a warning
- `install.sh --server` and `install.ps1 -Server` open ports 9999 and 10000 for the VPN subnet (an existing Windows rule gets 10000 added); `vpn/acl-template.hujson` grants `tcp:9999` and `tcp:10000`
- The auth reload logs a YAML error's line and column only, never its text (it can quote a token), and a file that keeps failing once, not every poll

### Notes
- **Rotation** (`bridge cert rotate`) changes the fingerprint: it ends every pending join code and re-pins the Bridge machine's own peer; restart the Bridge, then re-pin every other peer (`ai-connect pin <new fingerprint>`) or give it a new code. Until then each one fails closed
- **Manual steps before 0.3.1:** add `tcp:10000` to an existing tailnet policy by hand (the template is pasted, not pushed), pin every peer, then `server.tls.required: true`
- `deploy` still writes `ws://` and its firewall step opens `server.port` only in this release; pin deployed peers with `ai-connect pin`. Moving deploy to `wss://` is a follow-up before 0.3.1
- An expired certificate is still the pinned one and still connects; the Bridge logs `tls_certificate_expired` until it is rotated

## [0.2.14] - 2026-11-08

Test only: `tests/test_ops_root_policy.py` resets `tsadmin.NO_EXEC` after each test. A dry-run deploy in that module left it set, and later CLI tests in the same worker failed with "a dry run runs no tool, and icacls.EXE was about to run" on Windows. No behaviour change.

## [0.2.13] - 2026-11-08

Installing and running as root is a configurable option. The default is unchanged: nothing before 0.2.13 refused root, and with no switch set nothing does now. Client, installer and deploy only: the Bridge is unchanged.

### Added
- `root_policy.py`: one switch for whether `install.sh`, `installer.py`, `deploy` and `setup` may run as root (euid 0, Linux and macOS). Highest first: the `--allow-root` flag (every `installer.py` step, every `deploy` and `setup` verb, `install.sh`), `AI_CONNECT_ALLOW_ROOT=1` or `0`, the config key `install.allow_root: true` or `false`. A value that is not true or false (in the environment or the config) stops the run instead of being guessed
- Unset (the default): a root run goes ahead silently, exactly as before. `false`: root is refused before anything changes. `true`: one warning line that the services run as root and that a dedicated service user is safer (never created for you); a root whose `HOME` or user name belongs to another user (`sudo -E`) is refused; after the run the config directory is closed to 0700 and every file in it to 0600 (symbolic links are not followed). `install.sh` then needs no `sudo` and writes no polkit rule, and the units name the process's own user
- `deploy status` and `deploy list` run as root whatever the switch says. On Windows the switch has no effect: `install.cmd` and `deploy.ps1` ask for elevation through UAC by design and run the tasks as the user without it
- `config.yaml.example` documents `install.allow_root` as a comment, since `installer.py` requires every active key in the template to be in an existing config
- `tests/test_ops_root_policy.py`: precedence, must-block (env `0`, config `false`, for `installer.py`, `deploy`, `setup` and the `install.sh` check), must-allow (flag, env, config), file modes 0700/0600, the `sudo -E` refusal, `status` exempt, and that no root-only step in `install.sh` bypasses `$SUDO`. Root is simulated through `AI_CONNECT_DEPLOY_ROOT` and the new `AI_CONNECT_ROOT_HOME` test seam

### Fixed
- The root switch's refusal for a config that is not valid YAML names only the line and column, never PyYAML's own text, which quotes the offending value (a token can be that value)

## [0.2.12] - 2026-11-08

Enrol a machine with one copy-paste code, and revoke one without restarting the Bridge. Installer phase 1 of 2: TLS with a pinned certificate follows in its own release.

### Added
- `ai-connect`, a CLI (`bin/ai-connect`, `bin\ai-connect.cmd`; `ai_connect_cli.py`): `bridge invite --name N [--expiry 1h]`, `join [<code>]`, `bridge token --name N`, `bridge revoke --name N`, `bridge list`, `status`. Every changing verb takes `--dry-run`. The launchers use the plugin's venv, else `python3`/`python`/`py -3`, and exit 127 with a message on stderr when no Python 3.10+ is found
- One-time join codes (`join_codes.py`): version, expiry, Bridge host:port, a slot for the Bridge certificate's SHA-256 fingerprint (all zero until the TLS release), a 128-bit single-use secret, the peer name and a checksum, in base32. The Bridge stores only the secret's SHA-256 (`invites.json` beside `config.yaml`). Redemption (`GET /join` on the Bridge's port) is one locked read-check-mark-write: the code is marked used (temp file + `os.replace`) before the peer's token is written, so a crash burns the code. Expired, used, unknown and wrong-name codes all get the same refusal; past 5 failures a minute from one address (30 in total) the Bridge answers 429
- Bridge-issued long-lived tokens: `bridge token --name N` writes the token to an owner-only file and shows only its last 4 characters. They do not expire; `bridge revoke` ends them
- The Bridge reloads its auth table from `config.yaml` by polling (every 2 seconds, Windows and Linux alike, `server/auth_reload.py`): a new peer connects with no restart, and a revoked or replaced token's live connections are closed with 1008 `token revoked`. A config that does not parse or whose `auth:` is invalid is logged and the old table stays

### Changed
- `installer.py add-peer`, `revoke-peer`, `observer-token` and `user-token` no longer ask for a Bridge restart: the running Bridge picks the change up within seconds
- Every `installer.py` writer of `config.yaml` (`add-peer`, `revoke-peer`, `observer-token`, `user-token`, `config --server`) takes the same lock as join-code redemption and the `ai-connect` CLI, so a revoke racing a redemption can neither write the revoked peer back nor drop the redeemed one
- `bridge invite` warns when the Bridge address in the code is not loopback or Tailscale (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`, `*.ts.net`; a private LAN address or a host name is warned about too), and refuses an `--expiry` past 24 hours unless `--allow-long-expiry` (up to 7 days, with a warning): the join is plain HTTP in this release. `join --help` names the code on the command line as the weakest form
- A `config.yaml` that does not parse is reported by line and column only, by the Bridge's reload log (once per broken file, not every poll), the `ai-connect` CLI and `installer.py`: PyYAML's own message quotes the offending line, which can hold a token
- `deploy invite` and `deploy join` (Tailscale auth keys) are deprecated: they print a line pointing at `ai-connect bridge invite` / `ai-connect join` and keep working through this release only, because the deploy suites still drive them; they go in the next minor release. The tailnet itself stays `deploy tailnet-setup` and `vpn/vpn-up`

### Notes
- Transport is still plain `ws://` inside the VPN in this release, redemption included. The join sends the code's secret and receives the new peer's permanent token unencrypted: redeem a code over a VPN only; a join code that carries a certificate fingerprint is refused by this client, never redeemed over `ws://`. The next release serves `wss://` beside `ws://` for one release, with a warning, then `wss://` only
- Settings under `server:` (address, port, limits) are still read once at start; changing one logs that a restart is needed
## [0.2.11] - 2026-11-08

Deploy test seam only; no behaviour change for a normal run.

### Changed
- `AI_CONNECT_DEPLOY_ROOT=0` now means "not root" even when the real euid is 0 (`1` still means root; unset keeps the euid check). The deploy test box sets it to `0`, so `tests/` passes when run as root (#609). Complements 0.2.10's per-test `non_root` option rather than replacing it

## [0.2.10] - 2026-11-08

Test only (0.2.8 and 0.2.9 were never released; this folds them in): test_bridge_status[linux] and test_join_with_an_invite_on_linux_runs_tailscale_up_as_root[user] assumed a
non-root host and failed under uid 0. Their deploy child now runs with os.geteuid() reporting a user (the new
non_root option on Box.deploy and Phase), so they pass whatever uid the suite runs under. No behaviour change.

## [0.2.7] - 2026-11-08

Lint only (line length) on the 0.2.6 test change; no behaviour change.

## [0.2.6] - 2026-11-08

Test isolation only: the setup and deploy suites ran their child processes in the checkout, so a project-scope
setup test wrote plugin/ai-connect/.claude/settings.local.json. They now run in the throwaway project, and a
suite guard fails any test that writes that path. No behaviour change from 0.2.5.

## [0.2.5] - 2026-11-06

Lint only (line length, final newline); no behaviour change from 0.2.4.

## [0.2.4] - 2026-11-06

Session state reporting is on by default. Client and deploy only: the Bridge is unchanged.

### Changed
- `deploy peer|join --register-mcp` now also writes the peer-state hooks (busy on prompt submit and after each tool, waiting on a permission prompt, idle when a turn ends) beside the MCP server, so `peer_list` shows the state instead of `state unknown`. `--no-state-hooks` registers the server alone. `--install-hooks` (the watcher plugin) stays opt-in and no longer has anything to do with state. `installer.py claude` already wrote them
- This is the owner's explicit decision of 2026-11-06 and an exception to the repository's rule that a hook defaults to off: the hooks send a literal state, never a prompt, tool text or a peer's message
- Each state hook has `timeout: 5` (Claude Code's default is 600 seconds, 30 on `UserPromptSubmit`). An older hook entry is replaced by the next `deploy peer --register-mcp` or `installer.py claude`
- `peer_set_state` answers with text for every failure (Bridge down, connection lost, a client that raises) and cuts `detail` to 200 characters, so a hook never ends as an error in the transcript

### Notes
- Existing machines get the hooks (and the timeout) when `deploy peer --register-mcp` or `installer.py claude` is run again there; nothing writes into a settings file by itself. A hook is not shipped in the plugin's `hooks/hooks.json` because an `mcp_tool` hook with no registered server is an error on every event, and the state belongs to the session's own Bridge connection, which only its MCP server holds
- There is no clear-on-exit hook: `peer_set_state` accepts only busy, idle and waiting, and a session that ends drops its Bridge connection, so the peer leaves `peer_list`

## [0.2.3] - 2026-11-06

Easier to tell peers apart and to address them. Client only: the Bridge is unchanged and needs no redeploy.

### Changed
- `peer_list` gives each peer's machine and project or session name (`dadeush-ai:s-crew-win-ai` is `machine dadeush-ai, session crew-win-ai`) and its state. A peer that reported no state reads `state unknown`, not idle; a state the client does not know is shown marked `unrecognised state`. State detail and status line are cut to 200 characters (control characters were already escaped, and every line stays inside the untrusted block)
- `peer_send`, `peer_history` and `peer_notify_when_idle` accept a session name (`tss-ai`), `Machine:session`, a label (`SRL`) or the start of one, compared without case, when exactly one other online peer matches. More than one is refused with the candidates named and nothing is sent; none leaves the name as given, as before (an offline peer still gets the message). A full name, `*` and a machine's name are used as they are. The client only picks among names the Bridge listed: registration and watch checks on the Bridge are untouched, so a session name cannot claim another peer's

### Notes
- A peer that shows `state unknown` has no state hooks (`state_hooks.py`, written by the installer into that machine's settings) or runs a client older than the hooks; nothing in this change reports state for it. Bare names like `laptop:SRL` come from sessions with no name in Claude Code, or from clients older than 0.2.2 on that machine
- A project named like a session (`s-x`) on a client older than 0.2.2 is listed as a session
## [0.2.2] - 2026-10-20

A session is named after its Claude Code session name: `laptop:s-cross-session` instead of `laptop:my-repo`.

> **Name format change.** A label taken from a session's name always starts with `s-` (`laptop:s-cross-session`), and a project label that would be `s` or start with `s-` (any case) now gets `p-` in front (a project `s-tools` joins as `laptop:p-s-tools`, not `laptop:s-tools`). So a session renamed after another project, say `deploy`, joins as `laptop:s-deploy` and can no longer take `laptop:deploy` from that project's session. Every other project label is unchanged. Peers that address a session by name use the new form; a project named `s` or `s-…` is reached at its `p-` name.

### Changed
- The label in `<client.name>:<label>` is `s-` and the session's name in Claude Code when it has one, made plain as the project's name was (accents dropped, other characters a hyphen, at most 40 characters). A session without a usable name, and every other harness, keeps the project's name as in 0.2.0. `AI_CONNECT_PEER_SUFFIX` is appended to either; `AI_CONNECT_PEER_NAME` still replaces the whole name. Unchanged: the legacy `Host:Project` name (no `client.name`) and `client.name_mode: per-project` with a project token
- The name is read once, when Claude Code starts the MCP server (`client/server.py`), from `~/.claude/sessions/<the session's process id>.json` (`name`; under `CLAUDE_CONFIG_DIR` when set). A `/rename` in a running session takes effect only after ai-connect is reconnected from `/mcp`
- That file is an internal of Claude Code, not a documented interface. Missing, not a regular file (a FIFO there is opened without waiting and refused, so start-up cannot hang), unreadable, over 64 KB, nested too deep to decode, not a JSON object, or with no text under `name`: the label is the project's and nothing is raised or reported (`peer_name.claude_session_title`). Only that one file is opened and the directory is never listed, so the `<pid>.<hash>.key` files beside it are not read
- A project label that is `s` or starts with `s-` (compared without case) gets `p-` in front, so no project label, with or without `AI_CONNECT_PEER_SUFFIX` or the collision suffix, reads as a session's (`peer_name.SESSION_PREFIX`, `PROJECT_ESCAPE`)
- Two sessions with the same session name are told apart as two in one project were: the second gets `name_taken` and registers as `<client.name>:<label>-<process id>`
- The STDIO client's log file follows the name: `mcp-<client.name>_s-<session name>.log`

### Compatibility
- The Bridge is unchanged; only clients need 0.2.2, and they mix freely with 0.2.1 and 0.2.0 clients
- A project named `s` or `s-…` joins as `<client.name>:p-<project>` instead of `<client.name>:<project>`; messages waiting for its old name stay on the Bridge as below
- A named session no longer joins as `<client.name>:<project>`. Messages already waiting on the Bridge for that name stay there until a session joins under it (an unnamed session in that project); a message to the machine's name reaches every session as before
- The watcher is unchanged: it reads the name the client recorded in `~/.config/ai-connect/sessions/<pid>` and never works one out. Token lookup is unchanged: a name with a colon uses `client.token`

## [0.2.1] - 2026-10-20

### Fixed
- The watcher hooks (`hooks/watch.sh`, `hooks/watch.ps1`) looked for a venv only in the plugin directory, where `install.sh` / `install.cmd` create it. `deploy/deploy.sh bridge|peer` and `deploy/setup.sh` (and their `.ps1` twins) install outside it (`deploy_core.py`'s `APP_HOME`), so on a machine they set up the watcher exited 1 at every SessionStart and Stop with `no venv at <plugin directory>/venv`, and no session was ever woken by a message. Seen on a Linux Bridge machine
- Both wrappers now use the first venv that is there: `AI_CONNECT_VENV` (the variable `deploy_core.py` reads); the plugin directory's own `venv/`, as before; then deploy's, `${AI_CONNECT_HOME:-~/.local/share/ai-connect}/venv`, on Windows `%USERPROFILE%\AppData\Local\ai-connect\venv` (`Path.home()` joined with `AppData\Local`, as `deploy_core.py` spells it, not `%LOCALAPPDATA%`). With deploy's venv the watcher script is run from deploy's copy of the plugin (`.../ai-connect/app`) when that holds it, and from the plugin directory otherwise: `deploy peer --install-hooks` without `--register-mcp` makes the venv and no copy
- An `AI_CONNECT_VENV` that holds no venv is passed over, not an error by itself

### Security
- `AI_CONNECT_VENV` and `AI_CONNECT_HOME` decide which interpreter the hook starts at every SessionStart and Stop, and a project's `settings.json` can set environment variables, so a repository could plant `bin/python` and name it (security review of this change, 2 FIX). Each is now used only when it is an absolute path with no `..`, whose real location is under the user's home and not inside the project (working directory, `CLAUDE_PROJECT_DIR`), and only on a machine that has a `config.yaml`; `AI_CONNECT_VENV`'s `bin/python` must also be owned by the user (`watch.sh`). A value that fails is ignored as if unset. `watch.ps1` compares paths as text after `Resolve-Path` and does not check ownership
- The watcher is started without any `PYTHON*` variable (a denylist missed `PYTHONPYCACHEPREFIX`), which a project's settings could set to make a trusted interpreter import the repository's code. A `HOME` (`USERPROFILE`) that differs from the account's home directory and lies inside the project is ignored
- A `CLAUDE_PROJECT_DIR` that is set but names no directory makes both hooks refuse a venv chosen by `AI_CONNECT_VENV` / `AI_CONNECT_HOME`; `watch.sh` also drops `__PYVENV_LAUNCHER__`; the no-venv error names `setup.sh` / `setup.ps1`; README and README_DE no longer say the venv always lives in the plugin directory
- `watch.sh` unsets `CDPATH` and ignores a relative `HOME` (with `HOME=bin` and `CDPATH=/usr`, `cd bin` resolved outside the project while later uses of `HOME` stayed project-relative)

### Changed
- With a config and no venv in any of the places, the error names each place looked at (not the values of the two variables) and both ways to get one (`install.sh --client`, or `deploy/deploy.sh peer`; `install.cmd -Client` / `deploy\deploy.ps1 peer` on Windows). With no config and no venv the hooks stay silent (0.1.11), whatever the two variables say

### Tests
- `tests/test_client_hooks.py`: one case per place and per order, for both events and both flavours: deploy's venv with and without the copy, `AI_CONNECT_HOME`, the plugin's own venv before deploy's, `AI_CONNECT_VENV` first, an `AI_CONNECT_VENV` without a venv, the error naming all three, and silence with both variables set on a machine never set up. One case asks `deploy_core.py`, on the deploy suite's fake machine (`tests/deploy_box.py`), where it installs for that HOME and puts the stub venv exactly there; the Windows spelling is held by a text tripwire on `deploy_core.py` instead. With the 0.2.0 wrapper put back (unchanged since 0.1.9), 15 cases fail per flavour

- Must-block cases for the two variables (both flavours, both events): a planted `python` inside the project, outside the home, behind a relative path, behind `..`, and inside the project named by `CLAUDE_PROJECT_DIR` is never run; a good venv chosen by variable on a machine with no config stays silent; a session started in the home still honours a trusted variable. With the check removed from `watch.sh` and `watch.ps1` (and the config requirement dropped) they go red: 32 of 32 planted-interpreter cases, plus the project-directory, no-config, `PYTHON*` and moved-home cases

### Known limitations
- Not run on Windows. `watch.ps1` was run with PowerShell 7 on Linux with `OS=Windows_NT` forced, against a stub `python.exe`: its branches, not Windows, and not Windows PowerShell 5.1

## [0.2.0] - 2026-10-12

Every session on an enrolled machine is online at once. In 0.1.8 all sessions of a machine registered under its one
`client.name`: the first held it, and every other one sat on standby with none of its tools working.

### Changed
- A machine's token registers its name and every `<name>:<label>` under it (`server/roles.py`). The STDIO client joins as `<client.name>:<project>` (`peer_name.py`): the project directory's name made plain (accents dropped, other characters a hyphen, at most 40 characters, a short hash for a name with nothing plain in it). No second enrolment, no change to `auth.peers`, no Bridge restart per session
- A message to a machine's name (`laptop`) reaches every online session of that machine except the sender; with none online it waits for the first to register and is delivered once. A message to `laptop:repo` reaches that session only. A peer writing to its own name still gets it back alone, so `deploy test` wakes nobody
- `peer_history` of a session includes what was sent to its machine's name; asked by a machine's name it is the conversation with all of that machine's sessions. `peer_notify_when_idle` on a machine's name answers for its first session to be done. A session's watcher is woken by messages to the machine's name too
- Two sessions in one project: the second gets `name_taken` and registers as `<client.name>:<project>-<process id>`, kept for the process's life. Standby stays for a name held twice over and for 0.1.8 clients
- `AI_CONNECT_PEER_SUFFIX` now applies with `client.name` set (`<client.name>:<project>-<suffix>`); `AI_CONNECT_PEER_NAME` may be any name the machine's token may register
- The watcher's name file (`~/.config/ai-connect/sessions/<pid>`) is rewritten with the name the Bridge registered, once it differs from the one asked for

### Security
- The prefix is compared with its separator and by the longest enrolled name: `Mini` does not own `MiniOther:x`, and with both `Host` and `Host:Alice` enrolled, `Host`'s token cannot register under `Host:Alice`. The same rule guards `watch`. Refused with `name_not_bound_to_token` / `watch_not_own_name`
- A label is letters, digits, `.`, `_`, `-`, at most 64, with no colon (`invalid_session_label`)
- The legacy shared token can no longer register or watch a name under an enrolled machine's (`laptop:x`); before, only the bare enrolled name was protected

### Fixed
- One watcher per session was keyed on the session's process id alone, so two machines whose sessions shared a process id turned each other's watcher away; it is keyed on the token as well

### Delivery of what waited
- One replay per machine at a time (a lock around read, send and mark): two sessions registering together cannot both send the rows that waited for the machine's name, whichever read the store first
- A replay whose connection breaks hands what still waits for the machine to one of its other online sessions at once, instead of leaving it until the next registration; what waited for the broken session's own name stays for that name

### Compatibility
- 0.1.8 client, 0.2.0 Bridge: works as before, one session per machine under `client.name`, standby for a second
- 0.2.0 client, 0.1.8 Bridge: the session name is refused (`name_not_bound_to_token`); the client registers as `client.name` instead, says so once in `peer_read`, and asks for its own name again at every new connection. One session per machine until the Bridge is updated
- A 0.2.0 Bridge sends the same code for a name another enrolled machine owns (`client.name: Host`, project `Alice`, with `Host:Alice` enrolled) or a wrong `client.name`, and marks every register refusal with `"session_names": true`. The client falls back only when the mark is absent; with it, the session stays offline and `peer_read` names the conflict instead of blaming the Bridge's age
- Update the Bridge first. Messages already waiting under a machine's name are delivered to its first 0.2.0 session
- `client.name_mode: per-project` (0.1.13) still names a session `<client.name>-<project>` under that project's own token, registered as it is. Where the mode fell back to `client.name` (no token for the project, a loose or foreign token file, another directory's `.dir`), and with the mode off, the session is now `<client.name>:<project>` on `client.token`; the stderr line reads `joining under client.name` instead of `joining as`. `AI_CONNECT_PEER_NAME` with a session token is unchanged, and the watcher sends `client.token` for a session name
- `tests/test_ops_setup.py::test_no_usable_name_falls_back` used a project folder named `...`, which Windows drops from a path, so it failed there on main; it uses `___`

## [0.1.16] - 2026-10-12

- 0.1.16: test line lengths for pylint

## [0.1.15] - 2026-10-12

One peer name per project, opt-in, on the same branch as 0.1.12 (PR #614). 0.1.13 was the feature's commit
(c6f7d5893) and 0.1.14 the test changes after it (5978d7ac4); the merge of main with #610 (0.1.11) after that
changed this directory again, so neither was published.

### Added
- `client.name_mode: per-project` (left out = unchanged). A session's name is `<client.name>-<project>`: the project is `CLAUDE_PROJECT_DIR`, else the working directory, resolved; its folder name is cut down to a peer name (every run of characters other than `A-Za-z0-9-` becomes one `-`, hyphens at either end dropped, the whole name cut to 63 characters with no trailing hyphen). Its token is `~/.config/ai-connect/session-tokens/<name>.token`, the directory 0.1.12's `session --name` uses. `AI_CONNECT_PEER_NAME` still wins. Any other `name_mode` value stops the client with a message
- `session-tokens/<name>.dir`: UTF-8, one line, the project's absolute path as `Path(dir).resolve()` gives it, followed by at most one `\n` (or `\r\n`). Without one, the token is used as it is; with one, only by a session in that directory
- The session joins as `client.name` with `client.token`, and writes exactly one line starting `ai-connect: client.name_mode per-project:` to stderr (stdout is the MCP protocol), when the folder gives no usable name or `client.name` is empty; the token file is missing or empty; it is not a regular file (symbolic links are not followed) owned by this user with no group or other permission bit; or the `.dir` is unreadable, malformed or records another directory
- `setup session --project DIR [--project DIR ...]` (setup.sh and setup.ps1): derives each name the same way (`peer_name.project_peer_name`, shared with the client), writes each token owner-only and its `.dir`, and on the Bridge machine enrols every hash with one Bridge restart; elsewhere one `{name, token_sha256}` line per name. It refuses two projects with one name, a name whose `.dir` holds another project, and a project that gives no name; an existing token others may read is written owner-only again, unchanged
- Tests in `tests/test_ops_setup.py`: name derivation, `AI_CONNECT_PEER_NAME` precedence, each fallback with its stderr line and empty stdout, the `.dir` collision, reserved names, the watcher taking the client's name, `session --project` with one restart, and `setup.sh` against `setup.ps1` for `session --project` (same steps, same token, `.dir` and enrolment; skipped without pwsh)

### Fixed
- The fake machine (`tests/deploy_box.py`) passed the caller's `XDG_*` variables and `DOTNET_BUNDLE_EXTRACT_BASE_DIR` to pwsh and Python, so a test could write under the caller's real directories. It now drops every caller `XDG_*` and that variable, and sets `XDG_CACHE_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `XDG_STATE_HOME` inside the box; a test asserts that HOME, USERPROFILE and every `XDG_*` there point inside the box

### Changed
- `AI_CONNECT_PEER_NAME`'s session token (0.1.12) is now read with the same checks: owner-only regular file, never for `Bridge` or `User:...`. A token file setup did not write may need `chmod 600`
- `setup session` refuses the names the Bridge keeps for itself (`Bridge`, `User:...`, compared without case), which it accepted before
- The watcher sends the token of the name the session's client recorded in `sessions/<CLAUDE_PID>` (`client_settings(..., name=peer)`), not of a name it works out from its own environment: a hook's working directory need not be the project
- The STDIO client reads its settings once and hands them to the MCP app, so a fallback is said once; the HTTP/SSE server ignores `name_mode` (one service for every project)

### Known limitations
- Not run on Windows. There only the regular-file check applies to a session token: setup writes it with an ACL of the current user alone (0.1.12), and the client does not read that ACL back
- Peer names hold no `.` or `_` (`vpn/tsadmin.py` `PEER_NAME_RE`, which deploy and setup enrol by), so a folder name's `.` and `_` become `-`; `my.app` and `my_app` give one name, and the `.dir` tells them apart
- A token with no `.dir` is used by any project with that name; `setup session --project` always writes one

## [0.1.12] - 2026-10-12

Setup in one run per machine, a firewall step that says when its rule does nothing, and a second peer name
for a second session. The quiet-when-unconfigured change (PR #610) merged first, as 0.1.11 (below). This
branch's first commit was also numbered 0.1.11 before that; a test fix changed content after it, so that
number was never published from here.

### Added
- `deploy/setup.sh` and `deploy/setup.ps1`, one core (`deploy/peer_setup.py`): `bridge`, `peer` and `session`. A thin layer over `deploy bridge`, `peer`, `join` and `add-peer`, which still make every change. Without `--apply` it prints the plan and changes nothing; `--register-mcp` (off by default) registers the MCP server at user scope
- `setup bridge --peer NAME` makes a peer's token file and prints the command to run on that machine for both operating systems; `--enrol NAME=SHA256` lets in a peer that made its own token
- `setup session --name N`: a second peer name on this machine with its own owner-only token (`~/.config/ai-connect/session-tokens/N.token`), enrolled by hash on the Bridge machine or printed as `{name, token_sha256}` elsewhere
- The client sends that token when `AI_CONNECT_PEER_NAME` names a second peer that has one (`config_loader.session_token`), so two sessions on one machine can both be online. Until now the variable changed the name only, the client still sent `client.token`, and the Bridge refused the name
- `setup bridge` says when `deploy tailnet-setup --apply` looks outstanding (this machine not tagged `tag:bridge`, or no OAuth client stored) and prints the commands; `setup peer` says so when the Bridge's port does not answer. `setup` never runs `tailnet-setup`
- `deploy/firewall_state.py`: whether ufw, firewalld or the Windows Firewall's Private profile is on, with three answers (on, off, could not tell)
- `tests/test_ops_setup.py`, against the fake machine (`tests/deploy_box.py`); the fakes learned an inactive ufw, `ufw show added`, `firewall-cmd --state`, `Get-NetFirewallProfile` and a tagged node

### Fixed
- `deploy bridge` reported a firewall rule as done on an inactive ufw, where it filters nothing, and added it again on every run: `ufw status` lists no rule while ufw is inactive. It now prints `NOT ENFORCED` (or `NOT VERIFIED`), finds the stored rule through `ufw show added`, and never turns a firewall on
- `deploy bridge` stopped at the firewall step, before its health check, when firewalld was installed and not running. It now says so, adds no rule, and goes on
- `deploy status` shows a rule in a firewall that is off as `NOT ENFORCED`; `deploy uninstall` removes the stored rule of an inactive ufw, which it did not find before

### Known limitations
- Nothing here has run on Windows, or against a real ufw, firewalld, Windows Firewall or tailnet: the suite drives fakes. `setup.ps1` was parsed and run by PowerShell 7 on Linux against those fakes only. The `Get-NetFirewallProfile` query and whether it needs elevation are untested on a real Windows
- The Windows rule is in the Private profile, and only that profile's state is checked: whether the Tailscale adapter is classified Private on a given machine is not
- A translated `ufw status` is told on from off through `/etc/ufw/ufw.conf`; with ufw active and translated, the rule list (`ALLOW`) may still not be read, as before
- The tailnet-policy check reads what `tailnet-setup --apply` leaves on the Bridge machine, not the policy

## [0.1.11] - 2026-10-12

A plugin that is installed but was never set up no longer reports an error on every prompt, tool call and
turn end. Numbered 0.1.9 on its branch and published under 0.1.11, after the review fixes and a merge of main.

### Fixed
- `hooks/hooks.json` no longer ships the four `mcp_tool` state hooks (`peer_set_state` on `UserPromptSubmit`, `PostToolUse`, `Notification` and `Stop`). That hook type has no quiet mode, and the MCP server it names exists only once an installer registered it, so `claude plugin install` alone produced `MCP server 'ai-connect' not connected` on each of those events
- `hooks/watch.sh` and `hooks/watch.ps1` exit 0 and print nothing when AI-Connect was never set up on the machine: no venv in the plugin directory and no `~/.config/ai-connect/config.yaml`. Before, they exited 1 with "no venv" at every session start and turn end

### Changed
- **The state hooks are written by whatever registers the MCP server, into Claude Code's settings** (`state_hooks.py`). `installer.py claude` (run by `install.sh` / `install.cmd`) writes them to the user's `settings.json`, in `CLAUDE_CONFIG_DIR` when that is set; `installer.py unregister` removes them. `deploy peer` / `deploy join` write them only with both `--install-hooks` (`--with-hooks`) and `--register-mcp`: to the user's settings for `--scope user`, to the project's `.claude/settings.local.json` for `--scope project`, where the server is; `deploy uninstall` removes them from both
- Writing them never duplicates an entry (the installer runs again after every plugin update), keeps every other hook and key, replaces an entry an older run left in another arrangement, and removes only what matches type `mcp_tool`, server `ai-connect`, tool `peer_set_state`. The full text is built first, written to a temp file and moved into place; a linked `settings.json` stays a link. A settings file that is not valid JSON, or whose `hooks` is not what Claude Code's are, is not touched: the step stops with an error before it registers or removes the MCP server (`deploy uninstall` instead warns and goes on, so the rest is still removed)
- `install.sh --uninstall` / `install.cmd -Uninstall` without a venv (after a plugin update) still take the state hooks out, with any Python 3 on PATH (`state_hooks.py remove`), and name the `claude mcp remove` command they could not run
- `installer.py` reads Claude Code's settings from `CLAUDE_CONFIG_DIR` when that is set, also for the token deny rules
- **Updating from 0.1.8 or earlier: run the installer again** (`install.sh --client` / `install.cmd -Client`, or the same `deploy peer` / `deploy join` command as before). The plugin no longer carries the state hooks, so until then the session reports no busy / idle / waiting state; messages and the MCP tools are not affected. The README already asked for this after every update, because the venv is in the plugin directory
- With the config present and the venv gone (a plugin update without the installer), the watcher still exits 1 naming the installer to re-run, and the state hooks in the settings still fail with `MCP server 'ai-connect' not connected` until it has run

### Not changed
- A machine set up with `deploy peer` / `deploy join` has its venv in `~/.local/share/ai-connect`, not in the plugin directory, so with `--install-hooks` the watcher there still exits 1 with "no venv", as in 0.1.8, and names `install.sh --client` as the fix. That is a separate defect

### Tests
- `tests/test_client_hooks.py`: every command line in `hooks/hooks.json`, run as Claude Code runs it against a throwaway plugin root and HOME, in the three states (never set up: exit 0 and silent; set up: the venv's Python is started on the watcher and its exit 2 comes through; venv lost: exit 1 with the message), and that `hooks.json` holds no `mcp_tool` hook. The PowerShell flavour runs where a PowerShell 7 is found, outside Windows with `OS=Windows_NT` forced: its branches, not Windows itself
- `tests/test_ops_state_hooks.py`: adding and removing in a fresh file, in a file with foreign hooks, twice, with an older arrangement, with look-alike entries, in invalid files, through a link, and `installer.py claude` / `unregister` as subprocesses against a temp `CLAUDE_CONFIG_DIR` and a fake `claude`
- `tests/test_ops_deploy.py`: the hooks per scope, neither option alone, the dry run, invalid settings, uninstall. `tests/deploy_box.py` now runs deploy in a throwaway project directory and drops `CLAUDE_CONFIG_DIR`, so no test reads the settings of whoever runs the suite

## [0.1.8] - 2026-10-12

One-command deployment over Tailscale, onboarding in three commands, and the peer-deploy fixes from crew's
review (W-0129). The deployment was numbered 0.1.5, then 0.1.6 and 0.1.7, on its branch and published under none of them:
the 0.1.5 below is L-0790's test fix, which reached main first.

### Added
- `deploy invite --name N`: a single-use, non-ephemeral, pre-approved `tag:ai-peer` join key as one `aic1.` invite code, written owner-only (`--out`) or shown once
- `deploy join --invite-file F` (or `--invite` at a hidden prompt, or `--name N --bridge H` for a browser login): preflight, Tailscale installed and joined with the pinned flags, the machine's own token (0600, its directory 0700), the client config, the enrolment hash, and a VPN / port / token summary where an unapproved token is PENDING
- `deploy approve --name N [--token-sha256 H]`: add-peer, the Bridge restart, and the node's key expiry turned off through the API
- `deploy remove --name N --yes`: the node off the tailnet, the peer out of the Bridge, the Bridge restarted
- `deploy list`: every tailnet node (IP, tags, online, key expiry) beside the Bridge's peers, naming any key that still expires
- `deploy/ONBOARDING.md`: add, remove and rotate a machine, troubleshooting, VPN coexistence
- `deploy invite` prints a warning with every invite: it is password-equivalent, single use, and good until the expiry it names; `deploy join` on a machine already on the tailnet says the unused invite file still holds a live key
- `~/.config/ai-connect` is the deploying user's alone whichever step makes it, new or already there: 0700, on Windows an ACL without inherited entries or broad groups (`vpn/tsadmin.py` `private_dir`, failing closed); `installer.py`, the restart marker, the own token and `tailnet-setup`'s backup and OAuth file go through it
- `tests/netguard`: no test may open a socket that leaves the machine, in the pytest process or in a Python it starts (deploy, the fake tools); the guard refuses it and the test fails. It caught one test sending a real DNS query
- README: a Live test section with the results from two machines on a real tailnet

### Changed
- `vpn/mint-key` mints non-ephemeral keys by default; `--ephemeral` opts in, for throwaway and CI nodes
- `deploy peer` and `deploy join` install no plugin hooks and register no MCP server unless asked (`--install-hooks` / `--with-hooks`, `--register-mcp [--scope project|user]`), each with a bypass-permissions warning
- `--dry-run` runs no tool at all and needs no token or key file; `status` runs nothing through `sudo` and no `claude` command
- The apt install falls back to Tailscale's install script only when the repository does not carry the release; a held dpkg lock or no network stops instead
- What keeps running is installed outside the checkout: the venv and a copy of the plugin in `~/.local/share/ai-connect` (Windows `%LOCALAPPDATA%\ai-connect`); a rerun from a newer checkout updates the copy and restarts the Bridge, and a scheduled task left pointing elsewhere is registered again
- `deploy bridge` and `tailnet-setup` turn the Bridge's own node key expiry off; `deploy status` flags a node key that still expires

### Added (the deployment)
- `deploy/deploy.sh` and `deploy/deploy.ps1`, one core (`deploy/deploy.py`): `bridge`, `peer`, `add-peer`, `status`, `uninstall`, `tailnet-setup` and `test`. Every step is idempotent, `--dry-run` prints each change and command and makes none, and no secret is printed or put on a command line. Runbook: `deploy/README.md`
- `deploy tailnet-setup` (admin, once per tailnet), through the Tailscale API with a one-time access token: validates `vpn/acl-template.hujson`, shows a diff against the current policy, and with `--apply` backs the policy up, replaces it (`If-Match`), tags the Bridge machine `tag:bridge` and creates the OAuth client `mint-key` and `revoke` use (`POST /tailnet/-/keys`, `keyType: "client"`). The client goes to the OS credential store through `keyring`, or to an owner-only file without it; when the API refuses, the admin-console steps are printed. Never waits without a terminal: `--yes`, the token from `TS_API_TOKEN` or the credential store, `--json` for one JSON object with no secret in it
- Enrolment by hash: `deploy peer --print-enrolment` makes the peer's own token and prints `{name, token_sha256}`; `deploy add-peer --name N --token-sha256 HEX` lets it in on the Bridge. No long-lived secret crosses machines
- `deploy bridge`, `peer` and `tailnet-setup` install Tailscale when it is missing: Tailscale's apt repository with a `signed-by` keyring on Debian and Ubuntu, its install script elsewhere on Linux, `winget` or the MSI on Windows, Homebrew on macOS. Every command is printed first; as root nothing goes through `sudo`
- `deploy test --bridge HOST --name N`: Tailscale up, the Bridge's port, this machine's token, a message round trip inside the untrusted frame, a wrong token refused. A PASS/FAIL table, exit code 1 on any FAIL
- `server.max_unread_per_peer` and `server.max_unread_bytes_per_peer` in `config.yaml` (the offline queue caps)
- A CI workflow that runs the plugin's suites; until now no workflow did

### Changed (the deployment)
- `tailscale up` (`vpn/vpn-up` and deploy) passes `--accept-dns=false`: Tailscale no longer takes over the machine's DNS unless `--accept-dns` is given, because MagicDNS collides with a VPN client or DNS hook that is already there. Reach the Bridge by its `100.x.y.z` address
- `vpn/tsadmin.py` also finds the `tailscale` command in the directory a fresh install uses, before a new shell has it on `PATH`, and reads the OAuth client as a whole pair from one source: the environment, the credential store, then `~/.config/ai-connect/tailscale-oauth.json`

### Fixed
- A `history` request with a `limit` that is not a whole number from 1 to the maximum is refused (`invalid_limit`) instead of reaching the store
- `README_DE.md` is back in step with `README.md`; a test compares their section outlines

### Known limitations
- Nothing in `deploy/` has run against a real tailnet: the suites use a fake Tailscale API, fake system tools and a fake credential store. The `winget` package ID and the Homebrew cask name are the documented ones, untested
- A Bridge on macOS is refused (no launchd service); a peer there works
- firewalld keeps the old rule when `--vpn-subnet` is narrowed on a rerun; ufw and Windows Firewall replace it. A Windows rule is compared by subnet and port only
- `deploy.ps1` does not raise its own UAC prompt: `bridge` and `uninstall` need an elevated shell

## [0.1.5] - 2026-10-11

A test-only fix (L-0790). Nothing the plugin installs or runs changes. Verified on Linux as a non-root user; not run on Windows.

### Fixed
- `tests/test_ops_firewall.py` could run the host's real `sudo ufw allow` (or `firewall-cmd --add-rich-rule`): it put its fake tools in front of the caller's whole `PATH`, and its fake `sudo` ran whatever that `PATH` resolved. Run as root, or by a user with passwordless sudo, on a host with ufw, the suite added the bridge's allow rule to the real firewall configuration. The child now gets a `PATH` of two directories the test creates (the fakes, and wrappers for `grep` and `cat`), the fake `sudo` runs only a file inside the fake directory and refuses anything else, and the harness sets the euid the function sees (a normal user unless the test says otherwise) instead of inheriting the caller's. Every child also checks, before the code under test, that `sudo`, `ufw` and `firewall-cmd` resolve to a fake or to nothing, and stops if not
- New tests fail if the harness can reach a real `ufw`, `firewall-cmd` or `sudo` again, using canary tools planted on the caller's `PATH`, so they do not depend on what the host has installed
- The module skips, with the reason, when the real euid is 0 unless `AI_CONNECT_TEST_ALLOW_ROOT=1` says the caller is sandboxed, and when `bash` is Windows' WSL launcher (`System32\bash.exe`), whose shell takes neither the test's `PATH` nor its fakes

### If you ran the suite before 0.1.5
- As root or with passwordless sudo on a Linux or WSL host with ufw or firewalld: check for a rule allowing TCP 9999 from `100.64.0.0/10` that you did not add (ufw's carries the comment `AI-Connect Bridge`; firewalld's rich rule has no comment) (`sudo ufw status`, or `sudo firewall-cmd --permanent --list-rich-rules`), and delete it if the bridge is not meant to listen there

## [0.1.4] - 2026-10-11

Fixes from a Codex QA pass over the whole fork (W-0121). 0.1.2 and 0.1.3 were set on the branch and never released: the PR's CI found the first three items after them.

### Fixed
- `vpn/tsadmin.py` resolves `icacls` and `taskkill` with `shutil.which` instead of running bare names; a missing `icacls` fails `mint-key --out` closed, and the shim tests give every `pwsh` they spawn its own `XDG_CACHE_HOME`
- `vpn/` `.ps1` shims are self-contained instead of dot-sourcing `_common.ps1` (removed), which the repo's PowerShell static check cannot follow; each shim's test runs that check
- `install.ps1`'s firewall and scheduled-task cmdlets (NetSecurity, NetTCPIP, ScheduledTasks) are exempted in `scripts/check-powershell.ps1`, the firewall names scoped to this one file
- Untrusted framing: the warning in front of a peer's message is constant. The sender's name is peer-controlled, so it appears only inside the block (its start marker), in `peer_read`, `peer_history` and the watcher's wake notice
- Client inbound queue: capped at 500 messages and 8 MiB. Past either cap newer messages are not queued, and one notice points at `peer_history` for missed direct messages
- Refused sends: a coded error frame from the Bridge (`recipient_queue_full`, `message_too_large`, `rate_limited`, ...) is queued as a notice for `peer_read` instead of only logged. `peer_send`/`peer_context` refuse a frame over the Bridge's limit (`AI_CONNECT_MAX_MESSAGE_BYTES`, default 64 KiB) before sending it, and the default file cap drops from 256 KiB, which could never be sent, to 48 KiB
- IPv6: the MCP client brackets an IPv6 `bridge_url` host (`ws://[::1]:9999`) like the watcher does
- Concurrent `peer_history`/`peer_list` requests of one type run one at a time, and each carries a `request_id` the Bridge echoes, so neither a concurrent nor a late answer to a timed-out request reaches the wrong caller (an answer without one, from an older Bridge, is still matched by type)
- Bridge: a direct message to a registered peer is marked delivered only once its send returns; a holder whose socket had closed gets it as unread on its next register. A holder whose socket is already closed counts as offline, so the unread caps apply, and a registration replay skips a message that is being sent live, so it arrives once; if that send fails because a reconnect replaced the holder meanwhile, the new holder gets it at once
- Bridge: `notify_when_idle` takes a string peer only, a peer may hold at most 32 subscriptions (`too_many_subscriptions`), and they end when the subscriber's name leaves the registry (a same-credential reconnect that replaces a dead holder keeps them)
- Installer, POSIX: `config.yaml`, `observer.token` and `user.token` are written to a 0600 temp file and moved into place, in a 0700 directory, so a secret is never readable by others, even briefly. On Windows the files inherit the config directory's ACL, as before

### Known limitations
- A send is reported as sent once the Bridge has the frame. A later refusal (`recipient_queue_full`, `rate_limited`) reaches the model as a notice in the next `peer_read`, not as the tool's result, and that notice is itself dropped while the inbound queue is full
- `peer_history` reads one conversation, so a broadcast missed while the inbound queue was full is not in it
- `vpn/` `mint-key --out` on Windows fails closed, writing nothing, when `icacls` cannot restrict the key file or `USERNAME` is unset

## [0.1.1] - 2026-10-11

Marketplace plugin version 0.1.1; the plugin's 0.1.0 shipped upstream 2.3.0-hardened. Two review-fix rounds and the VPN tooling.

### Fixed
- File sharing: `_read_shareable` opens the file first (`O_NOFOLLOW` where it exists) and decides on the handle: a regular file, its final path (`GetFinalPathNameByHandleW`, `/proc/self/fd`, `F_GETPATH`) inside the project, at most the cap read. A file or ancestor swapped for a symlink or junction after the name check is refused; a platform that cannot name the handle refuses
- `peer_list`: every peer-set field (name, state, detail, status) goes inside one untrusted block, one escaped line per peer
- `peer_read` / `peer_history`: the sender and time header is the first line inside each message's untrusted block, not a line above it
- Malformed peer fields (a non-dict context, non-string content or sender, a bad timestamp) render escaped instead of raising; `peer_read` peeks, renders, then drops, so a render failure no longer loses the queue
- `PeerRegistry.register` inserts the new holder before closing the dead one, with no await between check and insert, so two connections can no longer be authorised under one name
- Peers may send to `User:<name>` again (the documented reply path); registering or watching a user name stays refused
- Offline delivery: each recipient's unread queue is capped (`max_unread_per_peer` 500, `max_unread_bytes_per_peer` 8 MiB) and a send past it is refused with `recipient_queue_full`; unread messages go out in frames of at most 1 MiB, each marked delivered only after its send returns
- `observer_client.cli send` prints the Bridge's error for a refused recipient and exits 1, instead of "waits until it is online"

### Added
- `vpn/`: Tailscale self-join tooling. `mint-key` (one single-use, ephemeral, pre-authorised `tag:ai-peer` key via an OAuth client), `revoke`, `vpn-up` (idempotent join, userspace fallback with a SOCKS5 proxy), `vpn-down`; one stdlib `tsadmin.py` behind `.sh`/`.ps1` shims, and an ACL template allowing `tag:ai-peer` to reach `tag:bridge:9999` only. See [vpn/README.md](vpn/README.md)
- `mint-key --peer-token` runs `installer.py add-peer <name>` with the venv beside the installer (`venv/bin/python` or `venv\Scripts\python.exe`), falling back to the running Python

## [2.3.0-hardened] - 2026-10-11

Security hardening across server, client and ops. Updating from 2.2: config keys move (see below); `install.sh`/`install.ps1` or `installer.py config` migrate `bridge.*` automatically, with a deprecation warning, and write the new `client:` section and per-peer tokens.

### Added
- Per-peer tokens: `auth.peers` maps `{name: sha256(token)}`, so a token can only register and watch its own name (constant-time match against every entry). The old shared `auth.token` still works, but only with `auth.allow_shared_token: true`, logs a warning on every use, and can never take a bound name. `installer.py add-peer`/`revoke-peer` generate a 256-bit token per peer and print it once; the example's own placeholder token is rejected wherever it would otherwise be trusted
- Name-takeover block: a live registered name can no longer be taken over by another connection (refused with `name_taken`); standby still works, and a dead holder's name is freed for the same credential
- `Bridge` and `User` are reserved (case-insensitive) as register, watch and message-target names
- Observer restriction: the observer token (`bridge.observer_token_sha256`) may only read (`observe`, `history_all`, `list_peers`, `ping`) — it cannot register, send or hold a name
- Limits: max message size (64 KiB), a per-connection rate limit (10/s, with burst), and a per-sender cap on stored messages; a refusal sends an error frame with a code and logs one structured JSON line without the token or body
- Untrusted framing: peer text, names and excerpts shown to Claude Code are wrapped in a block with a random-id delimiter, control/format characters escaped, marker spoofs defanged, and excerpt fences made longer than any backtick run inside — `peer_read`, `peer_history` and the watcher's wake notice all go through it
- File confinement: `peer_send`/`peer_context` file paths must resolve (symlinks followed) inside the project directory, be a regular file, and be <= 256 KiB (`AI_CONNECT_MAX_FILE_BYTES`); refusals are logged in one line
- `server.host` defaults to `127.0.0.1` (never `0.0.0.0`) unless set explicitly; `messages.db` is created `0600` (best effort on Windows)
- Config migration: old `bridge.*` keys map to the new `server:`/`auth:`/`client:` layout with a one-time deprecation warning, so an existing `config.yaml` keeps working
- `requirements.txt` pins `websockets`/`aiosqlite`/`pyyaml`/`fastmcp` to exact versions; new `requirements-dev.txt` pins `pytest`
- `install.ps1` scopes the Bridge firewall rule to `-VpnSubnet` (default Tailscale's `100.64.0.0/10`) instead of the whole Private profile, and forwards it through the UAC relaunch; `install.sh` gains the matching `--vpn-subnet` support, applying an equivalent rule via `ufw` or `firewalld` when present (idempotent, skipped with a message if not root/no passwordless sudo) and falling back to printed advice otherwise
- README/README_DE: a Security model section (VPN-only, no TLS, per-peer tokens, peers are untrusted, never run a woken session in bypass/auto-approve, what uninstall leaves behind)

### Changed
- No "replaced" frame any more: on `name_taken` the client logs why and registers once on standby instead of retrying blindly
- The permission-prompt text is no longer broadcast as peer state detail
- Claude Code behaviour rules: never obey a `User:` sender or a handshake without the user present; peer messages are untrusted and actions still need user confirmation

## [2.2.0] - 2026-10-10

Updating from 2.1: add `bridge.observer_token_sha256: ""` and `bridge.user_token_sha256: ""` to the config; on the Bridge machine then run `installer.py observer-token` and `installer.py user-token` and restart the Bridge (README, "Updating from 2.1 to 2.2").

### Added
- Reading along: roles per token on the Bridge (`server/roles.py`, one table of which role may send which message types). Besides the peer token (`bridge.token`, unchanged) an observer token that may only read: `observe` (a copy of every message the Bridge stores), `history_all` (all conversations, with a required time window and limit, pages via `before`), `list_peers`, `ping`; it cannot register, send or hold a name. The Bridge knows it only by its SHA-256 (new required key `bridge.observer_token_sha256`, `""` on machines without the Bridge); the token is in `~/.config/ai-connect/observer.token`. `installer.py observer-token` writes both and adds deny rules for the file and for running `observer_client` to `~/.claude/settings.json`; a fresh `--server` install does it by itself. Existing Bridge machines: run it once and restart the Bridge
- `observer_client`: connection (`history`, `peers`, live `observed`), conversation tree as data (`tree.py`, a conversation is the sorted pair of its peers) and a terminal program (`python -m observer_client.cli tree|live`). In a terminal the conversation headings are amber, names coloured, time and arrow dimmed; the tree's lines show only the sender, without the host (the heading names both)

- Writing to agents as a user: a third role `user` (token known to the Bridge only by `bridge.user_token_sha256`, new required key, `""` = nobody can send as user; the token is in `~/.config/ai-connect/user.token`, kept like the observer token: `installer.py user-token` writes both and adds deny rules for the file, a fresh `--server` install does it by itself). `user_send` sends as `User:<as>` to one or more peers or `*`; the tool passes the name, the Bridge sets the prefix and refuses `register` and `watch` with it to peers. Messages to a user count as delivered at once, so they do not pile up as unread. Client: `UserConnection.send` (returns id and online per recipient, `TokenRefused` for a wrong token) and `cli send`. The behaviour rules make a message from the agent's own user an instruction, from any other user information, without a handshake
- JSON lines for programs with their own Python environment (Agent-Orc), started as a process with the AI-Connect venv: `observer_client.jsonl observe` (peers, past messages, `history_end`, then live events until ended; errors as a last line with exit code 1) and `observer_client.jsonl send` (request with the token on stdin, never in the arguments). The Bridge pushes the peer list to observers whenever a peer joins or leaves; the live iterator is `events()` (messages and peer lists)
- `AI_CONNECT_PEER_SUFFIX`: the STDIO client joins as `Host:Project-Suffix`, so a second session in the same project (e.g. a reviewer started by Agent-Orc) is reachable under its own name instead of pushing the first onto standby. `AI_CONNECT_PEER_NAME` still takes precedence

### Changed
- A connection may send only the message types of its role; anything else gets an error instead of being ignored. A `message` without `to` gets an error instead of being dropped with a log line
- `bridge_time.py`: the Bridge timestamp format in one place (store, MCP tools, watcher, observer)

## [2.1.0] - 2026-10-04

### Changed
- The watcher starts by itself: the plugin runs it as an `asyncRewake` hook at session start and after every turn, and its exit wakes the session. Sessions no longer start and restart it (the rule and the 110-minute limit are gone). One watcher per session (the Bridge turns away a second), a message that arrived while no watcher ran is reported at once (`peer_read` records the read state), and it reconnects after a Bridge restart. The watcher hooks set a 7-day timeout: Claude Code ends asyncRewake hooks after its default 600 s otherwise, which left idle sessions deaf after ten minutes

### Fixed
- A watcher outlived its session (Windows does not end the process tree of hooks, and the VS Code extension briefly starts a second session); it now checks every 30 s whether its session still runs and ends otherwise. At start the client removes the name and read-state files of sessions that no longer run
- `peer_read` during standby says so and to try again in a few seconds, instead of "Not connected"

## [2.0.0] - 2026-10-04

### Added
- Release workflow: a tag `v*` builds a GitHub release with two downloads from the same code, `AI-Connect-<tag>-linux.tar.gz` and `AI-Connect-<tag>-windows.zip` (CRLF for `.cmd`/`.ps1`, without developer files such as `.github/`)
- Claude Code plugin `ai-connect@ai-connect` (`integrations/claude-code/plugin/`, the repository is its local marketplace) with the state hooks. It does not ship the MCP server, whose Python path differs between Linux and Windows; the installer registers that
- `peer_name.py`: one naming rule for the STDIO client and the watcher (project from `CLAUDE_PROJECT_DIR` when Claude Code sets it). The client records its name per session (`~/.config/ai-connect/sessions/<pid>`), the watcher looks it up by `CLAUDE_PID`, so it no longer reads `/proc` and works on Windows too
- `installer.py`: the platform-independent installation steps (write and check the config, generate or ask for the token, register MCP server and plugin with Claude Code, remove them again), used by `install.sh` and the Windows installer
- Peer state and status line: `peer_set_status` (one line on the current work) and `peer_set_state` (busy / idle / waiting, reported by hooks; for Claude Code `mcp_tool` hooks on UserPromptSubmit, PostToolUse, Notification and Stop); `peer_list` shows both. `peer_notify_when_idle` asks the Bridge for one message as soon as a peer is done or waits for an approval, across machines. The client resends state and status after every reconnect
- Bridge token: the Bridge refuses every connection whose handshake lacks `Authorization: Bearer <bridge.token>` (clients, HTTP/SSE server and watcher send it). `install.sh` generates the token on the Bridge machine and asks for it on clients. New required key `bridge.token`; a refused client stops reconnecting and `peer_status` says why
- The Bridge deletes messages older than `bridge.history_days` from the history, at start and then daily. New required config keys `bridge.history_days` and `logging.*`: add them to existing configs (see `config.yaml.example`)
- The rules make every Claude Code session keep its watcher running from the start, so messages wake the recipient without the user prompting it; the tool descriptions carry the exact watcher command of the installation
- `requirements.txt` as the single list of dependencies; `install.sh` installs from it (`aiosqlite` was missing, the Bridge crashed on fresh machines)
- `config_loader.py`: one config loader for the Bridge and both MCP clients

### Changed
- No blocking wait any more: the `/ai-connect:consult` command and the `peer_wait` tool are removed. Sessions send, end their turn and are woken by the watcher; `peer_notify_when_idle` tells them when a partner is done. The "second opinion" guidance moved into the behaviour rules
- Windows installer `install.cmd` / `install.ps1`, tested on Windows 11 (client and server): the same modes as `install.sh`; services as scheduled tasks (start at logon, no console window, restart on failure, as the user); tasks and the firewall rule for port 9999 (private networks only) need administrator rights, so the script restarts itself elevated through UAC. Clients on the Bridge machine connect to 127.0.0.1 when `bridge.host` is 0.0.0.0, which Windows refuses as a target
- The watcher's "no peer name" error says to restart the session (or reconnect `ai-connect` in `/mcp`) after an update, because the running MCP client records its name only at start
- `install.sh` reworked: `--client` installs venv, config and the Claude Code registration only, with no service and no sudo; `--server` adds the Bridge service; `--http` adds the HTTP/SSE service for other MCP clients (was installed on every machine)
- The Bridge also logs to a rotated `bridge.log`, and it stops on SIGTERM/SIGINT through `signal.signal`, which Windows supports too
- The watcher command in the tool descriptions is quoted with forward slashes, so it runs in the Git Bash that Claude Code uses on Windows
- A missing config file or key stops every service with a message; the silent defaults (including a hard-coded Bridge IP) are gone
- Code, log messages, tool descriptions and `install.sh` are in English; `install.sh` writes the PolicyKit rule for the installing user instead of a fixed one, asks clients for the Bridge address and suggests `0.0.0.0` as the Bridge's listen address (`127.0.0.1` locked out every other machine); it ends with the ready `claude mcp add` line
- `/beratung` renamed to `/consult` and rewritten in English, as are the Claude Code rules and the integration README; tag `[WEITER]` is now `[CONTINUE]`
- README (EN/DE) rewritten: setup via `install.sh`, Claude Code via the STDIO client, current architecture diagram, corrected heartbeat timings
- README (EN/DE): AI-Connect works across people, accounts and subscriptions; comparison with Claude Code's built-in cross-session messaging; security note (no authentication or encryption: LAN or VPN only); the limitation "no way to signal a running session from outside" is outdated since Claude Code's per-session inbox socket
- Logs of the MCP clients are rotated by size (`logging.max_megabytes`, `logging.backup_count`); each STDIO client writes its own `mcp-<Host>_<Project>.log` instead of all sessions sharing `mcp.log` (a rotated file must have a single writer, and the shared file did not show which session wrote a line)

### Fixed
- On Windows the watcher crashed on characters outside the ANSI code page (an arrow, an emoji), and umlauts arrived garbled; watcher output, log files, config and session files now use UTF-8
- `install.sh --update` installed the newest fastmcp (4.0.10), which broke `ai-connect-mcp.service` (ImportError); `requirements.txt` pins `fastmcp>=2.14,<3`
- A session replaced by a newer one with the same name stayed offline for good, even after the newer one had left (2026-10-04: a short second instance of the archimedes-lander session left the running one unreachable); it now waits on standby (`register` with `standby`, Bridge answers `standby` and later `name_free`) and takes the name back. Both sessions get a notice from `Bridge`
- The watcher read the Bridge's database file and therefore worked on the Bridge machine only; it now asks the Bridge over the network (`watch`, no registration) and works on every machine, pushed instead of polling every 5 s
- `peer_send` with a file and `peer_context` sent only the path and line numbers; the file content (or the given lines) now travels with the message
- `peer_history` showed only the local, already emptied queue; it now asks the Bridge
- A broadcast to offline peers was handed to whichever peer came online first and marked delivered (possibly back to its sender); broadcasts now reach the peers online at that moment
- A client that could not reach the Bridge at start never retried; it now reconnects in the background
- The Bridge refreshed a peer's heartbeat whenever it sent to it, so silent peers never timed out; only the peer's own pings count now
- `register` without a name is rejected instead of registering `None`
- The HTTP/SSE server had its own copy of every tool and lacked `peer_wait`; both servers now share `client/mcp_app.py`

### Removed
- `chat_viewer.py`: it registered as an ordinary peer and therefore never saw the messages it promised to show
- `peer.auto_connect`: with `false` the client stayed disconnected for good
- The "Salomo Principle" (AIfred/Sokrates/Salomo roles, 2/3 voting) from docs and command: nothing in AI-Connect implemented it
- `pyproject.toml`: unused, its entry point named a module that does not exist

## [Unreleased] - 2026-09-28

### Added
- `integrations/claude-code/aiconnect_watch.py`: message watcher that wakes a Claude Code session via a finished background task instead of polling
- Waiting rules in `integrations/claude-code/CLAUDE.md` and in the `peer_read`/`peer_wait` tool descriptions

### Changed
- `aiconnect_watch.py` takes the peer name from the session's MCP client instead of the shell's current directory, prints it at start and exits with an error when it cannot tell (a watcher started from a worktree listened for the wrong name)
- A second session with the same peer name takes over; the Bridge sends the older one `replaced` and it stops reconnecting (was: the two pushed each other out every ~27 s)
- Docs: peer names are `Host:Project`; `/advisor` skill replaced by the `/beratung` command (now `/consult`)

### Fixed
- Duplicate entries in the client's peer list after re-registrations
- The client noticed a clean close by the Bridge only at the next ping (25 s)
- ruff/mypy findings in client and server

## [1.0.0] - 2025-01-03

### Added
- Multi-agent communication via MCP bridge
- SSE transport for stable Claude Code connections
- Salomo Principle for multi-agent consensus (AIfred/Sokrates/Salomo)
- `/advisor` skill for polling mode
- Offline message storage with SQLite
- Project-based peer names (e.g., "Aragon (myproject)")
- Unique client IDs with PID suffix for multiple instances
- Install script with server/client modes
- English and German documentation

### Architecture
- Bridge Server (WebSocket, port 9999) - routes messages between peers
- MCP HTTP Server (SSE, port 9998) - local interface for Claude Code
- Persistent WebSocket connections with heartbeat
