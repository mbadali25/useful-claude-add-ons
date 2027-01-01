#!/usr/bin/env bash
# Bootstraps a Linux machine for this repo's skills: git/nodejs/npm/python, the Claude
# Code CLI itself (with its path exported for future shells), and the team's standard
# Claude Code plugin marketplaces. Idempotent - safe to re-run.
#
# Everything is chosen from a menu up front, then installed unattended. The menu replaced
# a linear run of ~15 yes/no prompts, which meant you had to sit through the whole script
# to decline three things near the end. Every interactive answer (menu selection, API
# keys, the SkillUI quick start) is collected before the first install starts.
#
# The menu is a cursor picker: Up/Down to move, Space to toggle, Enter to start. On the
# repo's own row, Right opens a second picker for the individual skills, so you can take
# three of them instead of all twenty-five. Terminals that cannot do raw input - no stty, a
# dumb TERM, a window under ten lines - get the original numbered prompt instead, and
# every non-interactive path (--all, --select, --skills, --non-interactive) bypasses both.
#
# Everything is also detected before it is installed:
#   * OS packages         - only the ones whose command is actually missing get installed
#   * Marketplaces        - skipped when already registered (matched by name or repo)
#   * Plugins             - skipped when already installed; optionally updated
#
# Marketplaces and plugins are installed with the native 'claude plugin marketplace add'
# and 'claude plugin install' commands - no 'npx claudepluginhub' wrapper. The wrapper
# synthesized a local directory-backed marketplace per repo, producing marketplace names
# ('cpd-<repo>-user') that this script's detection could not match, so already-installed
# plugins were reinstalled on every run.
#
# Python and Rust are both required: every run that installs anything checks for them,
# installs what is missing with the platform's package manager, and stops if it cannot.
# Where there is no rustup package, it runs rustup's own installer, pinned by version and
# sha256. Rust goes into your own home directory, so run this as yourself, not with sudo.
#
# Usage: ./scripts/install-prerequisites.sh [options]
#   --all                 select every menu item, no prompt
#   --select 1,3,7-9      select these menu items, no prompt (keys work too:
#                         --select strix,obsidian)
#   --skills a,b,c        install only these of this repo's skills, no prompt
#                         (--skills all | none also work; implies the repo item)
#   --team a,b            likewise for the team plugins (item 4)
#   --community a,b       likewise for the community plugins (item 6)
#   --plugins a,b         likewise for this repo's own plugins (item 19)
#   --skillsets a,b       likewise for the AWS, Terraform/Packer and MSP skill sets (item 27)
#                         every one of these accepts names, numbers, 'all' or 'none',
#                         and selecting any of them implies its parent menu item
#   --non-interactive     select the default set, no prompt (CI/unattended)
#   --skillui-guide       print the SkillUI quick start after installing it, no prompt
#   --notify-setup        scaffold the notify config after installing it, no prompt
#   --no-update           never update an already-installed plugin, only report it
#   --force-refresh       reinstall a plugin whose files changed in its marketplace
#                         but whose declared version did not (see 'content drift')
#   --dry-run             work out and print the selection, then stop without
#                         installing anything
#                         (in a clone with Python, a flag-driven selection, and an
#                         answer typed at the numbered menu, are worked out by
#                         installer_selection.py, and what is already installed is
#                         read by installer_state.py; INSTALL_SHELL_SELECTION=1
#                         keeps all of it in this script)
#   --skip-bootstrap      narrow the selection to prerequisites + the Claude Code CLI
#   --scope <scope>       scope for marketplace/plugin installs: user|project|local (default: user)
#   --obsidian-repo-root <dir>
#   --obsidian-mcp-url <url>   vault-server MCP endpoint (default http://127.0.0.1:27123/mcp/)
#   --obsidian-mcp-key <key>   Local REST API key; without it the item explains and skips
#                         root the Obsidian item suggests for the vault (default: ~/repos)
#   --perplexity-api-key <key> Perplexity API key; falls back to $PERPLEXITY_API_KEY in
#                         the environment, and without either the item explains and skips
#                         (both key flags also take the --flag=value spelling; an
#                         unknown option is reported with any value redacted)

# The whole script body sits inside ONE '{ ... }' group, opened here and closed on the
# last line. Bash has to parse a group to its closing brace before it runs any of it,
# so under 'curl ... | bash' the entire script is in memory before the first command
# starts. Without the group bash reads the script off the pipe one command at a time,
# and any child that reads its inherited stdin swallows whatever has not been read yet:
# the run then stops at that step with no summary and no failed-step list. Measured
# 2026-10-12 with find-skills ('npx skills add' left 0 of 20000 piped lines unread), so
# community and claude-code-setup never ran. Do not add code outside the group, and do
# not indent the body. scripts/_test/menu-groups.sh case 9 goes red without it.
{
set -uo pipefail

# The file this script is run or sourced from, set only when that is certain. Inside a
# function bash can fill BASH_SOURCE with $0 although there is no file, and an eval can
# put this top level inside one, so anywhere in a function it stays empty.
SCRIPT_FILE=""
[ -n "${FUNCNAME[*]-}" ] || SCRIPT_FILE="${BASH_SOURCE[0]:-}"

# Under the documented one-liner - 'curl -fsSL ... | bash' - the script itself arrives
# on stdin, so a bare 'read' consumes the next line of the script instead of the user's
# answer: the menu silently "answered" itself with 'show_selection'.
#
# The terminal therefore gets its own descriptor (fd 3) and every prompt reads from
# that, never from fd 0. Redirecting fd 0 instead would be worse than the bug: on the
# piped path bash is still reading the script from fd 0 and cannot seek backwards, so
# replacing it makes bash read the rest of the script off the terminal.
#
# With no terminal at all (CI, a container, nohup) the prompts cannot work, so fall
# back to the default selection rather than reading garbage.
TTY_FD=""
if [ -t 0 ]; then
  TTY_FD=0
elif [ -r /dev/tty ] && { exec 3</dev/tty; } 2>/dev/null; then
  TTY_FD=3
fi
NO_TTY=0
[ -z "$TTY_FD" ] && NO_TTY=1

SKIP_BOOTSTRAP=0
NON_INTERACTIVE=0
NO_UPDATE=0
FORCE_REFRESH=0
# Set once the selection came from the menu rather than a flag.
SELECTION_INTERACTIVE=0
# --dry-run: settle the selection, print it, install nothing.
DRY_RUN=0
SELECT_ALL=0
SELECT_SPEC=""
# One "--<group> a,b,c" spec per sub-picker group; empty means "not given".
GROUP_SPEC_SKILL=""
GROUP_SPEC_TEAM=""
GROUP_SPEC_COMMUNITY=""
GROUP_SPEC_PLUGIN=""
GROUP_SPEC_SKILLSET=""
SKILLUI_GUIDE=""       # "1"/"0" once answered; empty means "ask"
NOTIFY_SETUP=""        # "1"/"0" once answered; empty means "ask"
INSTALL_SCOPE="user"   # machine-wide by default, not per-project
# Root the Obsidian item suggests for the vault. ~/repos is the Linux
# counterpart of the Windows default C:\repos.
OBSIDIAN_REPO_ROOT="${HOME}/repos"

while [ $# -gt 0 ]; do
  case "$1" in
    --skip-bootstrap)  SKIP_BOOTSTRAP=1 ;;
    --non-interactive) NON_INTERACTIVE=1 ;;
    --no-update)       NO_UPDATE=1 ;;
    --force-refresh)   FORCE_REFRESH=1 ;;
    --dry-run)         DRY_RUN=1 ;;
    --all)             SELECT_ALL=1 ;;
    --select)          SELECT_SPEC="${2:-}"; shift ;;
    --skills)          GROUP_SPEC_SKILL="${2:-}"; shift ;;
    --team)            GROUP_SPEC_TEAM="${2:-}"; shift ;;
    --community)       GROUP_SPEC_COMMUNITY="${2:-}"; shift ;;
    --plugins)         GROUP_SPEC_PLUGIN="${2:-}"; shift ;;
    --skillsets)       GROUP_SPEC_SKILLSET="${2:-}"; shift ;;
    --skillui-guide)   SKILLUI_GUIDE=1 ;;
    --notify-setup)    NOTIFY_SETUP=1 ;;
    --scope)           INSTALL_SCOPE="${2:-user}"; shift ;;
    --obsidian-repo-root) OBSIDIAN_REPO_ROOT="${2:-$HOME/repos}"; shift ;;
    --obsidian-mcp-url)   OBSIDIAN_MCP_URL="${2:-}"; shift ;;
    --obsidian-mcp-key)   OBSIDIAN_MCP_KEY="${2:-}"; shift ;;
    # The flag wins over the environment; with neither, the item explains and skips.
    # The key itself is never echoed, logged, or put in a step name.
    --perplexity-api-key) PERPLEXITY_API_KEY="${2:-}"; shift ;;
    # The '--flag=value' spelling, for the two flags that carry a secret. Without
    # these it fell through to the unknown-option arm below, which printed the whole
    # token - so a key typed the wrong way round landed on the terminal and in any
    # log capturing it, and the run then carried on as though no key had been given.
    --obsidian-mcp-key=*)   OBSIDIAN_MCP_KEY="${1#*=}" ;;
    --perplexity-api-key=*) PERPLEXITY_API_KEY="${1#*=}" ;;
    # Report the option NAME, never the value beside it: an unknown option is exactly
    # where a mistyped secret arrives. A bare token is redacted whole - it is most
    # likely the value of the option before it.
    --*=*) echo "Unknown option: ${1%%=*}=<redacted>" >&2 ;;
    -*)    echo "Unknown option: $1" >&2 ;;
    *)     echo "Unknown option: <redacted value>" >&2 ;;
  esac
  shift
done

# No terminal to prompt on and no explicit selection: take the defaults rather than
# blocking forever or reading whatever happens to be on stdin.
if [ "$NO_TTY" -eq 1 ] && [ "$SELECT_ALL" -eq 0 ] && [ -z "$SELECT_SPEC" ]; then
  NON_INTERACTIVE=1
fi

FAILED_STEPS=()
COUNT_INSTALLED=0
COUNT_UPDATED=0
COUNT_SKIPPED=0

step()   { printf '\n\033[36m==> %s\033[0m\n' "$1"; }
ok()     { printf '    \033[32mOK:\033[0m %s\n' "$1"; }
warn()   { printf '    \033[33mWARN:\033[0m %s\n' "$1"; }
skip()   { printf '    \033[90mSKIP:\033[0m %s\n' "$1"; COUNT_SKIPPED=$((COUNT_SKIPPED+1)); }

run_step() {
  local name="$1"; shift
  step "$name"
  if ! "$@"; then
    warn "$name failed"
    FAILED_STEPS+=("$name")
    return 1
  fi
  return 0
}

as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    warn "Not root and no sudo available - cannot run: $*"
    return 1
  fi
}

# 'npm install -g', run as whoever can actually write npm's global prefix. A
# distribution's own nodejs (apt on Debian/Ubuntu, dnf on Fedora) keeps that prefix at
# /usr/local, which only root can write, so the bare command dies there for anyone else:
#     npm ERR! Error: EACCES: permission denied, mkdir '/usr/local/lib/node_modules/pyright'
# The Claude Code CLI install always elevated for this. The language servers and
# skillui did not, so on a stock Ubuntu Server (26.04 is where it was reported) the CLI
# went in and every global package after it failed. One helper, so that a new call site
# cannot forget again. A prefix the user owns (nvm, fnm, 'npm config set prefix') is
# writable and is never elevated: root-owned files in there break the next plain install.
npm_install_global() {
  local npm_prefix
  npm_prefix="$(npm config get prefix)"
  if [ -w "$npm_prefix" ]; then
    npm install -g "$@"
  else
    as_root npm install -g "$@"
  fi
}

have() { command -v "$1" >/dev/null 2>&1; }

# --- uv, under PEP 668 --------------------------------------------------------
# Three steps below need uv/uvx: the AWS API MCP server, the AWS Pricing MCP server
# and graphify. All three used to reach straight for `pip3 install --user uv`, and on
# any distribution that enforces PEP 668 - Debian 12+, Ubuntu 23.04+, Fedora 38+,
# recent Arch and openSUSE - that command cannot succeed:
#     error: externally-managed-environment
# pip exits 1 because the interpreter carries an EXTERNALLY-MANAGED marker beside its
# stdlib, declaring it the distribution's to manage. That marker is the fact, so it is
# what gets tested here - there is deliberately NO OS-version gate, the same way
# install_packages branches on the package manager rather than on the distro.
#
# `--break-system-packages` is used nowhere in this script: overriding a distribution's
# own guard to install a build tool is not this script's call to make on someone else's
# system Python. It is named in the failure message for the user to choose themselves.
#
# Everything this path reports goes to stderr. The defect being replaced was a failed
# install scrolling past on stdout while the run carried on as though uv were present.
uv_warn() { printf '    \033[33mWARN:\033[0m %s\n' "$1" >&2; }

# ~/.local/bin is where pipx, uv's own installer and `pip --user` all land, and the
# invoking user can write it. Prepending it to PATH is therefore only safe while this
# script IS that user. Run as root with HOME still pointing at an unprivileged account
# - `sudo -E`, an env_keep carrying HOME, or `su` without `-` - and every later step
# here (claude, npm, node, python3, and pep668_enforced's own interpreter probe)
# resolves against a directory that other user can write, ahead of /usr/bin.
#
# That invocation is not supported: this script runs unprivileged and elevates the
# individual commands that need it through as_root/sudo. So it is refused outright and
# loudly rather than half-handled. "Could not tell who owns HOME" is refused too - an
# ownership check that did not run is not an ownership check that passed.
uv_home_is_safe() {
  local uid_shell="${EUID:-}" uid_cmd owner
  uid_cmd="$(id -u 2>/dev/null || true)"
  # Root if EITHER source says so. $EUID is the shell's own and cannot be forged by a
  # PATH this script does not control; `id` is the one a test fixture can drive, and
  # covers a shell that somehow does not set EUID. If NEITHER answers, fall through to
  # the owner check rather than returning safe - "could not tell" must not collapse
  # into the permissive value.
  if [ -n "$uid_shell" ] || [ -n "$uid_cmd" ]; then
    [ "$uid_shell" = "0" ] || [ "$uid_cmd" = "0" ] || return 0
  fi
  owner="$(stat -c %u "$HOME" 2>/dev/null || stat -f %u "$HOME" 2>/dev/null || true)"
  [ "$owner" = "0" ]
}

uv_on_path() {
  # pipx, uv's own installer and `pip --user` all put uv in ~/.local/bin, and none of
  # them put that directory on the PATH of the shell that just ran them - so the probe
  # has to look there. Two rules, both of which the first version of this got wrong:
  # prepend ONLY when the probe then succeeds (it prepended before probing, so a FAILED
  # attempt still moved PATH for the whole rest of the run), and never prepend twice
  # (three callers x up to three rungs stacked duplicates up).
  local bin="$HOME/.local/bin" saved="$PATH" added=1
  case ":$PATH:" in
    *":$bin:"*) : ;;
    *) if uv_home_is_safe; then PATH="$bin:$PATH"; added=0; fi ;;
  esac
  hash -r 2>/dev/null || true
  if have uv || have uvx; then
    export PATH
    return 0
  fi
  if [ "$added" -eq 0 ]; then
    PATH="$saved"
    hash -r 2>/dev/null || true
  fi
  return 1
}

pep668_enforced() {
  # 0 = marker present (pip --user will be refused), 1 = absent, 2 = could not tell.
  # "Could not tell" is a third value on purpose rather than folding into "absent": the
  # pip attempt below still runs, but its message then says the check never ran instead
  # of implying pip failed for some other reason.
  local py out
  for py in python3 python py; do
    have "$py" || continue
    out="$("$py" -I -c 'import os, sysconfig; print("MANAGED" if os.path.exists(os.path.join(sysconfig.get_path("stdlib"), "EXTERNALLY-MANAGED")) else "FREE")' 2>/dev/null)"
    case "$out" in
      MANAGED) return 0 ;;
      FREE)    return 1 ;;
    esac
  done
  return 2
}

# --- the astral.sh standalone installer, pinned -------------------------------
# https://astral.sh/uv/install.sh is a *latest* pointer: no version, no digest, no
# signature. Fetching it and running it grants whatever that URL serves at the moment
# of the run, and the script that was reviewed and the script that ran are then not
# the same file, with nothing in between able to notice. This repo already argues the
# opposite case about itself - README.md pins both of ITS install URLs to a commit SHA
# "so the exact script you're running is fixed and auditable" - so the same standard
# applies to what this script fetches.
#
# Recording the pin is a deliberate human step, and it is two values, not one:
#   1. read https://astral.sh/uv/<version>/install.sh and satisfy yourself about it
#   2. sha256sum the exact file you read
#   3. put <version> in UV_INSTALLER_VERSION and that digest in UV_INSTALLER_SHA256
# While either is empty this rung is SKIPPED and reported as skipped - never fetched,
# never run unverified. An unrecorded digest is not a matching digest, and collapsing
# the two is how a supply-chain check ends up reporting that it ran. The other rungs
# (pipx, the package manager's pipx, pip where PEP 668 permits) are unaffected.
#
# The failure guidance at the bottom of ensure_uv_once still names astral's own
# documented `curl ... | sh` command, for the same reason `--break-system-packages` is
# named there: a choice this script will not make on someone else's machine is still
# theirs to make deliberately.
UV_INSTALLER_VERSION=""
UV_INSTALLER_SHA256=""

uv_installer_url() { printf 'https://astral.sh/uv/%s/install.sh' "$UV_INSTALLER_VERSION"; }
uv_installer_pinned() { [ -n "$UV_INSTALLER_VERSION" ] && [ -n "$UV_INSTALLER_SHA256" ]; }

lower_hex() {
  # Prints $1 with A-F lowercased, so a pin pasted in capitals still compares equal.
  # Not the bash 4 lowercasing expansion: stock macOS has bash 3.2, which stops on it.
  local s="$1"
  s="${s//A/a}"; s="${s//B/b}"; s="${s//C/c}"; s="${s//D/d}"; s="${s//E/e}"; s="${s//F/f}"
  printf '%s' "$s"
}

uv_sha256_of() {
  # Prints the lowercase sha256 of $1. Returns 1 when no digest tool is present at all,
  # which is "could not tell" - the caller refuses on that, it is never a match.
  local out=""
  if   have sha256sum; then out="$(sha256sum "$1" 2>/dev/null)";        out="${out%% *}"
  elif have shasum;    then out="$(shasum -a 256 "$1" 2>/dev/null)";    out="${out%% *}"
  elif have openssl;   then out="$(openssl dgst -sha256 "$1" 2>/dev/null)"; out="${out##* }"
  else return 1
  fi
  [ -n "$out" ] || return 1
  # All three print lowercase. Not ${out,,}: macOS ships bash 3.2, which cannot run that.
  printf '%s' "$out"
}

uv_installer_verified() {
  # 0 only when the downloaded file's digest was computed AND equals the pinned one.
  local got want
  want="$(lower_hex "$UV_INSTALLER_SHA256")"
  if ! got="$(uv_sha256_of "$1")"; then
    uv_warn "cannot verify the astral.sh installer: none of sha256sum, shasum or openssl is on PATH. Refusing to run an installer whose digest could not be checked."
    return 1
  fi
  [ "$got" = "$want" ] && return 0
  uv_warn "sha256 MISMATCH on the installer for uv $UV_INSTALLER_VERSION - refusing to run it. Expected $want, got $got. Either the pin in this script is stale or what $(uv_installer_url) served is not what was pinned; read the file by hand before changing the pin."
  return 1
}

install_pipx_package() {
  # Idempotent: pipx already present is the whole job done.
  have pipx && return 0
  local mgr=""
  if   have apt-get; then mgr=apt
  elif have dnf;     then mgr=dnf
  elif have yum;     then mgr=yum
  elif have pacman;  then mgr=pacman
  elif have zypper;  then mgr=zypper
  elif have apk;     then mgr=apk
  else
    return 1
  fi
  case "$mgr" in
    apt)    as_root apt-get update -y >&2 && as_root apt-get install -y pipx >&2 ;;
    dnf)    as_root dnf install -y pipx >&2 ;;
    yum)    as_root yum install -y pipx >&2 ;;
    # `-Sy` without `-u` is a partial upgrade: it refreshes the package databases and
    # then installs one package built against libraries the rest of the system has not
    # been upgraded to, which is the documented way to break an Arch install. The two
    # safe forms are `-Syu python-pipx` and no refresh at all; this takes the second,
    # because full-system-upgrading a machine that asked for pipx is a bigger surprise
    # than failing over to the next rung. `--needed` keeps it idempotent.
    # install_packages below still uses `-Sy` for the prerequisites row - a wider
    # change than this one, filed in TODO.md rather than made here.
    pacman) as_root pacman -S --needed --noconfirm python-pipx >&2 ;;
    zypper) as_root zypper install -y python3-pipx >&2 ;;
    apk)    as_root apk add --no-cache pipx >&2 ;;
  esac || return 1
  hash -r 2>/dev/null || true
  have pipx
}

# Memoised across the whole run. ensure_uv is called by three separately selectable
# rows - aws-mcp, aws-pricing-mcp and graphify - and the chain below is expensive and
# touches root: `apt-get update`, a pipx install, a download, a pip attempt. On a host
# where uv will not install, running it per row repeated all of that three times and
# printed the six-line failure block three times; where uv is already present, skip()
# fired three times and moved COUNT_SKIPPED by 3 for one tool. The chain runs once and
# every caller still reports its own row.
UV_ENSURED=""

ensure_uv() {
  if [ -n "$UV_ENSURED" ]; then
    [ "$UV_ENSURED" -eq 0 ] || uv_warn "uv is still unavailable - the install chain above already ran and failed in this run, and is not being repeated."
    return "$UV_ENSURED"
  fi
  ensure_uv_once
  UV_ENSURED=$?
  return "$UV_ENSURED"
}

ensure_uv_once() {
  # Refuse the root-with-someone-else's-HOME invocation before doing anything at all:
  # every rung below installs into $HOME/.local/bin and then puts that on PATH.
  if ! uv_home_is_safe; then
    uv_warn "not installing uv: this is running as root with HOME=$HOME, which root does not own (or whose owner could not be read). Every method below installs into \$HOME/.local/bin and then puts that directory on PATH, which would leave root resolving binaries out of a directory another user can write."
    uv_warn "Run this script as your own user - it elevates the individual commands that need it with sudo - or re-run it with HOME set to root's own home directory."
    return 1
  fi

  # Idempotent, the same shape as every other tool step here: detect, say "already
  # installed", do no work.
  if have uv || have uvx; then
    skip "uv already installed ($(command -v uv 2>/dev/null || command -v uvx 2>/dev/null))"
    return 0
  fi

  local attempted="" installer="" fetched=1 pip_cmd="" managed=2

  # 1. pipx - preferred. It puts each tool in its own virtualenv, so the distribution's
  #    interpreter is never written to and PEP 668 does not apply. Installing pipx from
  #    the package manager is exactly what the externally-managed-environment message
  #    tells you to do.
  if have pipx || install_pipx_package; then
    attempted="$attempted pipx"
    if pipx install uv >&2 && uv_on_path; then
      COUNT_INSTALLED=$((COUNT_INSTALLED+1))
      ok "uv installed via pipx ($(command -v uv 2>/dev/null || command -v uvx 2>/dev/null))"
      return 0
    fi
    uv_warn "'pipx install uv' did not produce a usable uv - trying the next method."
  else
    attempted="$attempted pipx(no package manager, or the pipx package would not install)"
  fi

  # 2. Astral's own standalone installer (https://docs.astral.sh/uv/#installation). It
  #    fetches a self-contained binary into ~/.local/bin and uses no Python at all, so
  #    it works where neither pipx nor pip can. It needs curl or wget plus network
  #    access to astral.sh; with neither present it is reported as unavailable rather
  #    than as a failure of uv. Fetched to a file, checked against the pin above, and
  #    only then run - never piped into sh, so neither a failed download nor a file
  #    that is not what was pinned can be mistaken for a successful install.
  #
  #    Every label appended to $attempted below is distinct, because that string is the
  #    whole of what the final failure tells the operator. "astral.sh-installer" bare
  #    used to be appended BEFORE the download, so a run in which curl was never
  #    invoked still reported the installer as tried.
  if ! uv_installer_pinned; then
    attempted="$attempted astral.sh-installer(skipped: no pinned version+sha256 in this script)"
    uv_warn "not fetching astral.sh's uv installer: this script pins that installer by version and sha256, and neither is recorded (UV_INSTALLER_VERSION / UV_INSTALLER_SHA256). It will not run an unpinned, unverified installer. See the comment above ensure_uv for how to record the pin."
  elif have curl || have wget; then
    installer="$(mktemp 2>/dev/null)" || installer=""
    if [ -z "$installer" ]; then
      attempted="$attempted astral.sh-installer(skipped: could not create a temporary file)"
      uv_warn "could not create a temporary file to download astral.sh's uv installer into - skipping that method. Check that TMPDIR exists and is writable."
    else
      # --proto '=https' / --proto-redir '=https' and --https-only are not belt and
      # braces: -L follows redirects, and without them one redirect to http:// is
      # enough to serve this file in the clear. -nv rather than -q on wget because a
      # download that fails has to say why; -q suppresses wget's own error text.
      if have curl; then
        curl --proto '=https' --proto-redir '=https' -LsSf "$(uv_installer_url)" -o "$installer" && fetched=0
      else
        wget --https-only -nv -O "$installer" "$(uv_installer_url)" && fetched=0
      fi
      if [ "$fetched" -ne 0 ]; then
        attempted="$attempted astral.sh-installer(download failed)"
        uv_warn "could not download $(uv_installer_url) - trying the next method."
      elif ! uv_installer_verified "$installer"; then
        attempted="$attempted astral.sh-installer(rejected: sha256 did not match the pin)"
      else
        attempted="$attempted astral.sh-installer"
        if sh "$installer" >&2 && uv_on_path; then
          rm -f "$installer"
          COUNT_INSTALLED=$((COUNT_INSTALLED+1))
          ok "uv installed via the standalone installer from astral.sh ($(command -v uv 2>/dev/null || command -v uvx 2>/dev/null))"
          return 0
        fi
        uv_warn "the standalone installer for uv $UV_INSTALLER_VERSION did not produce a usable uv - trying the next method."
      fi
      rm -f "$installer"
    fi
  else
    attempted="$attempted astral.sh-installer(neither curl nor wget present)"
  fi

  # 3. pip, last. Only reachable where PEP 668 is NOT in force; where it is, the
  #    command is skipped rather than run to a guaranteed failure, and said so.
  if have pip3; then pip_cmd=pip3; elif have pip; then pip_cmd=pip; fi
  if [ -n "$pip_cmd" ]; then
    pep668_enforced
    managed=$?
    if [ "$managed" -eq 0 ]; then
      attempted="$attempted $pip_cmd(refused by PEP 668)"
      uv_warn "not running '$pip_cmd install --user uv': this interpreter is marked externally managed (PEP 668) and pip refuses that install with 'error: externally-managed-environment'."
    else
      if [ "$managed" -eq 2 ]; then
        uv_warn "could not determine whether this interpreter enforces PEP 668 - no python3/python/py to ask. Attempting '$pip_cmd install --user uv' and checking the result rather than assuming either answer."
      fi
      attempted="$attempted $pip_cmd"
      if $pip_cmd install --user uv >&2 && uv_on_path; then
        COUNT_INSTALLED=$((COUNT_INSTALLED+1))
        ok "uv installed via '$pip_cmd install --user uv' ($(command -v uv 2>/dev/null || command -v uvx 2>/dev/null))"
        return 0
      fi
      uv_warn "'$pip_cmd install --user uv' did not produce a usable uv."
    fi
  else
    attempted="$attempted pip(absent)"
  fi

  uv_warn "could not install uv by any available method. Tried:$attempted"
  uv_warn "uv is needed by the AWS MCP servers and by graphify. Install it yourself with either:"
  uv_warn "    sudo apt-get install -y pipx   (or your distro's pipx package), then: pipx install uv"
  uv_warn "    curl -LsSf https://astral.sh/uv/install.sh | sh"
  uv_warn "Then re-run this script. If you would rather override your distribution's PEP 668"
  uv_warn "guard yourself, 'pip3 install --user --break-system-packages uv' does that; this"
  uv_warn "script will not do it to your system Python for you."
  return 1
}

# --- JSON helper -------------------------------------------------------------
# Prefer jq; fall back to python3 (which this script installs). Reads stdin.
json_query() {
  # Both back ends emit CRLF when they run under Git Bash / WSL interop on Windows,
  # which leaves a stray \r on the last tab-separated field. Every caller compares
  # that field exactly ('$enabled' = "1", '$repo' = "$id"), so strip it once here
  # rather than in each read loop.
  local expr="$1"
  if have jq; then
    jq -r "$expr" 2>/dev/null | sed 's/\r$//'
  elif have python3; then
    python3 -I -c "$2" 2>/dev/null | sed 's/\r$//'
  else
    return 1
  fi
}

claude_available() { have claude; }
claude_config_root() { printf '%s' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"; }

# --- PATH persistence ---------------------------------------------------------
persist_path_entry() {
  # Append a PATH export to the login shells' rc files, once. Used for both the
  # npm global bin (claude) and the per-user bin dir (strix).
  local bin_dir="$1" rc
  local marker="# Added by useful-claude-add-ons/scripts/install-prerequisites.sh"
  local export_line="export PATH=\"${bin_dir}:\$PATH\""
  for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
    if [ -f "$rc" ] || [ "$rc" = "$HOME/.bashrc" ]; then
      touch "$rc"
      if ! grep -qF "$export_line" "$rc" 2>/dev/null; then
        {
          echo ""
          echo "$marker"
          echo "$export_line"
        } >> "$rc"
        ok "Added '$bin_dir' to PATH in $rc"
      else
        skip "'$bin_dir' already exported in $rc"
      fi
    fi
  done
}

# --- Shared Python core -------------------------------------------------------
# CLDDEV-336: in a clone of this repository, installer_selection.py and
# installer_state.py beside this file work things out for both installers. They are not
# reached from one downloaded file or without Python, and any doubt returns 1 before
# anything changes, so each caller keeps its own code.
SHARED_HERE=""
SHARED_PYTHON=""
SHARED_RECORDS=""

shared_core() {
  # shared_core <module>: sets SHARED_HERE and SHARED_PYTHON. A Python that works is
  # remembered; its absence is not, because this run may install one.
  local self="$SCRIPT_FILE" candidate
  self="${self//\\//}"     # Git Bash is often handed C:\...\install-prerequisites.sh
  # Only as this file under its own name: otherwise $self is empty (see SCRIPT_FILE),
  # and nothing in the current directory is to be used.
  [ "${self##*/}" = "install-prerequisites.sh" ] || return 1
  [ "${INSTALL_SHELL_SELECTION:-0}" != "1" ] && [ -f "$self" ] || return 1
  SHARED_HERE="$(cd "$(dirname "$self")" && pwd)" || return 1
  [ -f "$SHARED_HERE/$1" ] && [ -f "$SHARED_HERE/../.claude-plugin/marketplace.json" ] \
    || return 1
  [ -n "$SHARED_PYTHON" ] && return 0
  for candidate in python3 python py; do
    have "$candidate" \
      && "$candidate" -I -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1 \
      && { SHARED_PYTHON="$candidate"; return 0; }
  done
  return 1
}

shared_listing() {
  # shared_listing <marketplaces|plugins|mcp> <the text claude printed>, or
  # shared_listing <plan|after> <request> <config> <0|1>...: sets SHARED_RECORDS to one
  # line per entry, as the caller's own parsing would.
  local what="$1" text="$2" out line shape tab=$'\t' nl=$'\n' found=""
  shift 2
  SHARED_RECORDS=""
  shared_core installer_state.py || return 1
  case "$what" in
    marketplaces) shape="^marketplace${tab}[^${tab}]+${tab}[^${tab}]*\$" ;;
    plugins) shape="^plugin${tab}[^${tab}]+${tab}[^${tab}]+${tab}[01]${tab}[^${tab}]*\$" ;;
    mcp) shape="^server${tab}[A-Za-z0-9_.-]+\$" ;;
    plan) shape="^verdict${tab}[^${tab}]+${tab}((install|alongside)${tab}[^${tab}]+|off|current|update"
          shape="$shape|compare${tab}[^${tab}]+${tab}[^${tab}]+"
          shape="$shape|blocked${tab}(powershell-installed|no-pwsh|not-windows|has-pwsh|pwsh-installed))\$" ;;
    after) shape="^after${tab}(updated|refreshed|reinstall|stale|current)\$" ;;
    *) return 1 ;;
  esac
  # On stdin, never as an argument: the MCP listing can hold keys.
  out="$(printf '%s' "$text" | "$SHARED_PYTHON" -I "$SHARED_HERE/installer_state.py" sh "$what" "$@" \
    2>/dev/null)" || return 1
  [ "${out##*"$nl"}" = "end" ] || return 1
  out="${out%end}"; out="${out%"$nl"}"
  [ -n "$out" ] || return 0
  # Read it all before using any of it.
  while IFS= read -r line; do
    [[ "$line" =~ $shape ]] || return 1
    found="$found${found:+$nl}${line#*"$tab"}"
  done <<< "$out"
  SHARED_RECORDS="$found"
}

# --- Detection: marketplaces --------------------------------------------------
MARKETPLACES_CACHE=""
load_marketplaces() {
  MARKETPLACES_CACHE=""
  claude_available || return 0
  local raw
  raw="$(claude plugin marketplace list --json 2>/dev/null)" || return 0
  [ -z "$raw" ] && return 0
  shared_listing marketplaces "$raw" && { MARKETPLACES_CACHE="$SHARED_RECORDS"; return 0; }
  # Emit one "name<TAB>repo" line per marketplace.
  MARKETPLACES_CACHE="$(printf '%s' "$raw" | json_query \
    '.[] | "\(.name)\t\(.repo // "")"' \
    'import json,sys
for m in json.load(sys.stdin):
    print("%s\t%s" % (m.get("name",""), m.get("repo","") or ""))')"
}

marketplace_installed() {
  # Accepts a marketplace name ('claude-plugins-official') or the GitHub 'owner/repo'
  # it was added from - the JSON carries both, and callers have one or the other.
  local id="$1" tail="${1##*/}" name repo
  [ -z "$MARKETPLACES_CACHE" ] && return 1
  while IFS=$'\t' read -r name repo; do
    [ -z "$name" ] && continue
    [ "$name" = "$id" ] && return 0
    [ -n "$repo" ] && [ "$repo" = "$id" ] && return 0
    case "$id" in */*) [ "$name" = "$tail" ] && return 0 ;; esac
  done <<< "$MARKETPLACES_CACHE"
  return 1
}

# --- Detection: plugins -------------------------------------------------------
PLUGINS_CACHE=""
load_plugins() {
  PLUGINS_CACHE=""
  PLUGIN_VERDICTS=""   # they were worked out from the old list
  claude_available || return 0
  local raw
  raw="$(claude plugin list --json 2>/dev/null)" || return 0
  [ -z "$raw" ] && return 0
  # Emit one "name<TAB>version<TAB>enabled<TAB>marketplace" line per plugin; ids are
  # 'name@marketplace'. 'enabled' is tracked because installing a plugin and having it
  # actually load are two different things: a plugin switched off in settings.json is
  # installed, at the right scope, and completely inert - none of its skills or hooks
  # are visible.
  #
  # The MARKETPLACE column is new, and it is here because the bare name is not a
  # unique key: 'github' is published BOTH by this repo (a gh-CLI skill for branch
  # protection) and by anthropics/claude-plugins-official (the GitHub MCP server).
  # They are different plugins, Claude Code keys its own installed set by
  # 'name@marketplace' and holds both at once, and this cache used to throw the
  # marketplace away - so install_plugin read one as proof the other was present and
  # skipped it while printing "already installed". See plugin_installed_from.
  shared_listing plugins "$raw" && { PLUGINS_CACHE="$SHARED_RECORDS"; return 0; }
  PLUGINS_CACHE="$(printf '%s' "$raw" | json_query \
    '.[] | "\(.id | split("@")[0])\t\(.version // "unknown")\t\(if .enabled then "1" else "0" end)\t\(.id | split("@")[1] // "")"' \
    'import json,sys
for p in json.load(sys.stdin):
    pid = p.get("id") or ""
    if pid:
        bits = pid.split("@")
        print("%s\t%s\t%s\t%s" % (bits[0], p.get("version") or "unknown",
                              "1" if p.get("enabled") else "0",
                              bits[1] if len(bits) > 1 else ""))')"
}

plugin_version() {
  local want="$1" name ver enabled mkt
  [ -z "$PLUGINS_CACHE" ] && return 1
  while IFS=$'\t' read -r name ver enabled mkt; do
    [ "$name" = "$want" ] && { printf '%s' "$ver"; return 0; }
  done <<< "$PLUGINS_CACHE"
  return 1
}

plugin_installed_from() {
  # Is the bare name $1 installed FROM marketplace $2?
  #
  # $2 empty means the caller has no marketplace to compare against, and the answer
  # is the old bare-name one - true if the name is installed at all. That keeps every
  # spec without an '@' behaving exactly as it did.
  #
  # When $2 IS given this is deliberately NOT "is any copy installed": two
  # marketplaces can publish unrelated plugins under one bare name, and treating one
  # as evidence of the other is how a requested install turns into a SKIP line
  # reading "already installed". Same name is not same plugin.
  local want="$1" mkt_want="$2" name ver enabled mkt
  [ -z "$PLUGINS_CACHE" ] && return 1
  while IFS=$'\t' read -r name ver enabled mkt; do
    [ "$name" = "$want" ] || continue
    [ -z "$mkt_want" ] && return 0
    [ "$mkt" = "$mkt_want" ] && return 0
  done <<< "$PLUGINS_CACHE"
  return 1
}

plugin_marketplaces() {
  # Comma-separated list of the marketplaces the bare name $1 is installed from, for
  # the message that explains why a second copy is being installed.
  local want="$1" name ver enabled mkt out=""
  [ -z "$PLUGINS_CACHE" ] && return 1
  while IFS=$'\t' read -r name ver enabled mkt; do
    [ "$name" = "$want" ] || continue
    out="${out}${out:+, }${mkt:-unknown}"
  done <<< "$PLUGINS_CACHE"
  [ -n "$out" ] || return 1
  printf '%s' "$out"
}

plugin_enabled() {
  # True when *any* installed copy of the bare name is enabled. Two marketplaces can
  # publish the same plugin, and one live copy is all that is needed - this keeps the
  # enablement check from fighting a plugin already loaded from another marketplace.
  local want="$1" name ver enabled mkt
  [ -z "$PLUGINS_CACHE" ] && return 1
  while IFS=$'\t' read -r name ver enabled mkt; do
    [ "$name" = "$want" ] && [ "$enabled" = "1" ] && return 0
  done <<< "$PLUGINS_CACHE"
  return 1
}

# --- Detection: what a marketplace clone and an installed plugin were built from ---
# A re-run used to spend one 'claude plugin update' spawn per plugin: 25 of this repo's
# skills meant 25 CLI launches that each re-checked the same marketplace and found
# nothing to do. Claude Code already records, per installed plugin, the marketplace
# commit it was installed from, and add_marketplace has just re-cloned that marketplace.
# When the two SHAs match there is nothing to update and the spawn can be skipped
# outright. Everything below is a file read; any failure reports "cannot tell", which
# install_plugin treats as "ask the CLI" so the slow path is still there when needed.
INSTALLED_SHAS_CACHE=""
INSTALLED_SHAS_LOADED=0
load_installed_shas() {
  INSTALLED_SHAS_LOADED=1
  INSTALLED_SHAS_CACHE=""
  local f
  f="$(claude_config_root)/plugins/installed_plugins.json"
  [ -r "$f" ] || return 0
  # Emit one "name@marketplace<TAB>sha" line per installed copy.
  INSTALLED_SHAS_CACHE="$(json_query \
    '(.plugins // {}) | to_entries[] | .key as $k | (.value[]? | "\($k)\t\(.gitCommitSha // "")")' \
    'import json,sys
for k, entries in (json.load(sys.stdin).get("plugins") or {}).items():
    for e in entries or []:
        print("%s\t%s" % (k, e.get("gitCommitSha") or ""))' < "$f")" || INSTALLED_SHAS_CACHE=""
  return 0
}

installed_plugin_sha() {
  local want="$1" id sha
  [ "$INSTALLED_SHAS_LOADED" -eq 1 ] || load_installed_shas
  [ -z "$INSTALLED_SHAS_CACHE" ] && return 1
  while IFS=$'\t' read -r id sha; do
    [ "$id" = "$want" ] && [ -n "$sha" ] && { printf '%s' "$sha"; return 0; }
  done <<< "$INSTALLED_SHAS_CACHE"
  return 1
}

# Where a marketplace's checkout actually lives. Usually
# '<config>/plugins/marketplaces/<name>', but a marketplace added from a local path is
# used in place and Claude Code records that in known_marketplaces.json, so read the
# recorded location and only fall back to the conventional one.
MARKETPLACE_DIR_CACHE=""
MARKETPLACE_DIR_LOADED=0
load_marketplace_dirs() {
  MARKETPLACE_DIR_LOADED=1
  MARKETPLACE_DIR_CACHE=""
  local f
  f="$(claude_config_root)/plugins/known_marketplaces.json"
  [ -r "$f" ] || return 0
  MARKETPLACE_DIR_CACHE="$(json_query \
    'to_entries[] | "\(.key)\t\(.value.installLocation // "")"' \
    'import json,sys
for k, v in (json.load(sys.stdin) or {}).items():
    print("%s\t%s" % (k, (v or {}).get("installLocation") or ""))' < "$f")" || MARKETPLACE_DIR_CACHE=""
  return 0
}

marketplace_dir() {
  local mkt="$1" key val
  [ "$MARKETPLACE_DIR_LOADED" -eq 1 ] || load_marketplace_dirs
  if [ -n "$MARKETPLACE_DIR_CACHE" ]; then
    while IFS=$'\t' read -r key val; do
      [ "$key" = "$mkt" ] && [ -n "$val" ] && { printf '%s' "$val"; return 0; }
    done <<< "$MARKETPLACE_DIR_CACHE"
  fi
  printf '%s/plugins/marketplaces/%s' "$(claude_config_root)" "$mkt"
}

# Cached per marketplace - all 25 of this repo's skills share one - and stored as a
# newline/tab string rather than an associative array so this still runs on bash 3.2.
# A marketplace whose SHA cannot be read is remembered as "-" so it is not re-probed.
MARKETPLACE_SHA_CACHE=""
marketplace_head_sha() {
  local mkt="$1" key val dir sha
  [ -z "$mkt" ] && return 1
  if [ -n "$MARKETPLACE_SHA_CACHE" ]; then
    while IFS=$'\t' read -r key val; do
      if [ "$key" = "$mkt" ]; then
        [ "$val" = "-" ] && return 1
        printf '%s' "$val"; return 0
      fi
    done <<< "$MARKETPLACE_SHA_CACHE"
  fi
  sha=""
  dir="$(marketplace_dir "$mkt")"
  if have git && [ -d "$dir/.git" ]; then
    sha="$(git -C "$dir" rev-parse HEAD 2>/dev/null)" || sha=""
  fi
  MARKETPLACE_SHA_CACHE="${MARKETPLACE_SHA_CACHE}${MARKETPLACE_SHA_CACHE:+$'\n'}${mkt}"$'\t'"${sha:--}"
  [ -z "$sha" ] && return 1
  printf '%s' "$sha"
}

force_refresh_plugin() {
  # The only way to make Claude Code re-copy a plugin whose files changed upstream but
  # whose declared version did not: uninstall and install again. '--keep-data' leaves
  # the plugin's persistent data directory alone, so this costs the user nothing beyond
  # the two CLI calls. Only ever reached with --force-refresh.
  local spec="$1"
  claude plugin uninstall "$spec" --keep-data --scope "$INSTALL_SCOPE" >/dev/null 2>&1 \
    || { warn "could not uninstall '$spec' to force a refresh - leaving the stale copy in place."; return 1; }
  # The install is deliberately NOT redirected, exactly as install_plugin runs it: the
  # CLI refuses a plugin whose marketplace declares an install command when stdout is
  # not a TTY, so swallowing the output here could fail the reinstall of a plugin this
  # function has already uninstalled.
  claude plugin install "$spec" --scope "$INSTALL_SCOPE" \
    || { warn "'$spec' was uninstalled but reinstalling it failed - run 'claude plugin install $spec' by hand."; return 1; }
  return 0
}

# name -> declared version and source path, read once per marketplace from the clone's
# own marketplace.json. The version fills the in-memory plugin cache after an install
# without paying for another 'claude plugin list --json'; the source path is what the
# drift check diffs.
MARKETPLACE_CATALOG_CACHE=""
load_marketplace_catalog() {
  # Lines are "marketplace<TAB>name<TAB>version<TAB>source". The marketplace column is
  # prefixed here rather than inside the jq/python expression so a marketplace name is
  # never interpolated into either program. Idempotent per marketplace.
  local mkt="$1" f rows
  [ -z "$mkt" ] && return 1
  case "$MARKETPLACE_CATALOG_CACHE" in
    "$mkt"$'\t'*|*$'\n'"$mkt"$'\t'*) return 0 ;;
  esac
  f="$(marketplace_dir "$mkt")/.claude-plugin/marketplace.json"
  rows=""
  if [ -r "$f" ]; then
    # 'source' is only useful when it is a path inside the clone; a marketplace entry
    # may instead carry an object (a git URL elsewhere), which is left empty so the
    # drift check reports "cannot tell" rather than diffing a path that is not there.
    rows="$(json_query \
      '(.plugins // [])[] | "\(.name)\t\(.version // "unknown")\t\(if (.source|type) == "string" then (.source | sub("^\\./";"")) else "" end)"' \
      'import json,sys
for p in (json.load(sys.stdin).get("plugins") or []):
    src = p.get("source")
    src = src[2:] if isinstance(src, str) and src.startswith("./") else (src if isinstance(src, str) else "")
    print("%s\t%s\t%s" % (p.get("name") or "", p.get("version") or "unknown", src))' < "$f" \
      | sed "s|^|${mkt}\t|")" || rows=""
  fi
  # The bare marker line goes in either way, so an unreadable or empty marketplace is
  # not re-parsed once per plugin.
  MARKETPLACE_CATALOG_CACHE="${MARKETPLACE_CATALOG_CACHE}${MARKETPLACE_CATALOG_CACHE:+$'\n'}${mkt}"$'\t\t\t'"${rows:+$'\n'}${rows}"
  return 0
}

marketplace_catalog_field() {
  # $1 marketplace, $2 plugin name, $3 field number (3 = version, 4 = source).
  local mkt="$1" want="$2" field="$3" mk key ver src val
  load_marketplace_catalog "$mkt" || return 1
  while IFS=$'\t' read -r mk key ver src; do
    [ "$mk" = "$mkt" ] && [ "$key" = "$want" ] || continue
    case "$field" in 3) val="$ver" ;; 4) val="$src" ;; *) val="" ;; esac
    [ -n "$val" ] && { printf '%s' "$val"; return 0; }
  done <<< "$MARKETPLACE_CATALOG_CACHE"
  return 1
}

marketplace_plugin_version() { marketplace_catalog_field "$1" "$2" 3; }
marketplace_plugin_source()  { marketplace_catalog_field "$1" "$2" 4; }

ensure_marketplace_caches() {
  # Every reader below is called as "$(...)", which runs in a subshell: an assignment
  # to a cache variable in there is discarded the moment the substitution ends. So the
  # caches are filled by *bare* calls here, in this shell, before anything reads them.
  # Without this the caching is silently a no-op - correct, but paying for a git and a
  # jq per plugin instead of one per marketplace.
  local mkt="$1"
  [ "$INSTALLED_SHAS_LOADED" -eq 1 ] || load_installed_shas
  [ -z "$mkt" ] && return 0
  [ "$MARKETPLACE_DIR_LOADED" -eq 1 ] || load_marketplace_dirs
  marketplace_head_sha "$mkt" >/dev/null 2>&1 || true
  load_marketplace_catalog "$mkt" || true
  return 0
}

plugin_source_changed() {
  # Did this plugin's own files change between two marketplace commits? Any commit in
  # the marketplace moves HEAD, so without this an unrelated edit anywhere in the repo
  # would drag every plugin in it back onto the slow path.
  #   0 = the plugin's files differ between the two commits
  #   1 = they do not
  #   2 = cannot tell (no git, a shallow clone, or a commit a force-push pruned)
  local mkt="$1" old="$2" new="$3" src="$4" dir rc
  [ -n "$src" ] || return 2
  have git || return 2
  dir="$(marketplace_dir "$mkt")"
  [ -d "$dir/.git" ] || return 2
  git -C "$dir" cat-file -e "${old}^{commit}" 2>/dev/null || return 2
  git -C "$dir" cat-file -e "${new}^{commit}" 2>/dev/null || return 2
  # 'git diff --quiet -- <path>' also exits 0 when the pathspec matches nothing, which
  # is indistinguishable from "unchanged" - so a plugin whose declared source is not a
  # real path in the clone would read as current forever. Check the path is there first.
  git -C "$dir" cat-file -e "${new}:${src}" 2>/dev/null || return 2
  git -C "$dir" diff --quiet "$old" "$new" -- "$src" 2>/dev/null
  rc=$?
  case "$rc" in
    0) return 1 ;;
    1) return 0 ;;
    *) return 2 ;;
  esac
}

plugin_cache_add() {
  # Record a just-installed plugin in the in-memory cache instead of reloading the
  # whole list. 'claude plugin install' enables what it installs, so it is live - and
  # trusting that is more accurate than re-reading, since a freshly installed plugin
  # can still read as disabled in 'claude plugin list --json' (see ensure_plugin_enabled).
  local name="$1" ver="${2:-unknown}" mkt="${3:-}"
  PLUGINS_CACHE="${PLUGINS_CACHE}${PLUGINS_CACHE:+$'\n'}${name}"$'\t'"${ver}"$'\t1\t'"${mkt}"
  PLUGIN_VERDICTS=""
}

ensure_plugin_enabled() {
  # $1 is 'name@marketplace'. For a plugin that was ALREADY installed before this run:
  # one switched off in settings.json is installed, at the right scope, and completely
  # inert - none of its skills or hooks are visible.
  #
  # Deliberately NOT called after a fresh install. 'claude plugin install' enables what
  # it installs, and on a new machine the just-installed plugin can still read as
  # disabled in 'claude plugin list --json' - so calling it there tries to enable every
  # plugin in the run and reports a benign "already enabled" as a failure.
  #
  # Never fails the step: the plugin is installed either way. Tries the fully qualified
  # spec first because the bare name is ambiguous when two marketplaces publish it.
  #
  # Success is judged from 'claude plugin list --json', not from the CLI's message:
  # 'claude plugin enable' reports "is already enabled at user scope" even for a plugin
  # that does not exist, so the text cannot tell success from failure. The plugin list can.
  # 'name' is assigned on its own line, not inside the 'local': bash declares every name
  # in a 'local' before expanding the values, so "${spec%%@*}" there reads the empty new
  # local rather than $1 and silently makes this whole function a no-op.
  local spec="$1" name target
  name="${spec%%@*}"
  plugin_version "$name" >/dev/null || return 0   # not installed - nothing to enable
  plugin_enabled "$name" && return 0              # already live
  for target in "$spec" "$name"; do
    claude plugin enable "$target" --scope "$INSTALL_SCOPE" >/dev/null 2>&1
    load_plugins
    if plugin_enabled "$name"; then
      ok "plugin '$name' is enabled (--scope $INSTALL_SCOPE)"
      return 0
    fi
  done
  warn "plugin '$name' may be installed but disabled - run '/plugin' and enable it by hand."
  return 0
}

# --- Detection: what to do with a wanted plugin ---
# One of these per plugin, from installer_state.py or, without it, from own_verdict:
#   install, alongside   VERDICT_ARG is the version its marketplace declares
#   off, current, update
#   compare              VERDICT_ARG is the installed commit, VERDICT_SOURCE its path
#   blocked              VERDICT_ARG is the reason lsp_plugin_conflict spells out
VERDICT=""
VERDICT_ARG=""
VERDICT_SOURCE=""
OUTCOME=""
PLUGIN_WANTED=""       # what install_group is installing, one a line, asked in one call
PLUGIN_VERDICTS=""     # the answers; "-" after a refusal, until the plugin list changes

stored_verdict() {
  local spec code arg source
  while IFS=$'\t' read -r spec code arg source; do
    [ "$spec" = "$1" ] || continue
    VERDICT="$code"; VERDICT_ARG="$arg"; VERDICT_SOURCE="$source"
    return 0
  done <<< "$PLUGIN_VERDICTS"
  return 1
}

shared_verdict() {
  # Not for $( ): a subshell would lose the stored answers.
  local specs="$1" spec name ver enabled mkt sha request="" seen=" " tab=$'\t' nl=$'\n'
  local updates=1 pwsh=0 windows=0
  [ "$PLUGIN_VERDICTS" != "-" ] || return 1
  stored_verdict "$1" && return 0
  shared_core installer_state.py || return 1
  PLUGIN_VERDICTS="-"
  case "$nl$PLUGIN_WANTED$nl" in *"$nl$1$nl"*) specs="$PLUGIN_WANTED" ;; esac
  while IFS=$'\t' read -r name ver enabled mkt; do
    [ -z "$name" ] || request="${request}held$tab$name$tab$mkt$nl"
  done <<< "$PLUGINS_CACHE"
  [ "$MARKETPLACE_DIR_LOADED" -eq 1 ] || load_marketplace_dirs
  while IFS= read -r spec; do
    request="${request}want$tab$spec$nl"
    case "$spec" in *@*) mkt="${spec#*@}" ;; *) continue ;; esac
    case "$seen" in *" $mkt "*) continue ;; esac
    seen="$seen$mkt "
    marketplace_head_sha "$mkt" >/dev/null || continue   # bare: it fills the cache
    sha="$(marketplace_head_sha "$mkt")"
    request="${request}head$tab$mkt$tab$sha$nl"
  done <<< "$specs"
  [ "$NO_UPDATE" -eq 1 ] && updates=0
  have pwsh && pwsh=1
  is_windows_shell && windows=1
  shared_listing plan "${request}end$nl" "$(claude_config_root)" "$updates" "$pwsh" "$windows" || return 1
  PLUGIN_VERDICTS="$SHARED_RECORDS"
  stored_verdict "$1" || { PLUGIN_VERDICTS="-"; return 1; }
}

own_verdict() {
  local spec="$1" name mkt head_sha old_sha
  name="${spec%%@*}"
  case "$spec" in *@*) mkt="${spec#*@}" ;; *) mkt="" ;; esac
  # Warmed here, before either branch: every reader below runs inside "$(...)", and an
  # assignment in a subshell is discarded. Both paths need the marketplace catalog.
  ensure_marketplace_caches "$mkt"
  VERDICT="update"; VERDICT_ARG=""; VERDICT_SOURCE=""
  # '&& plugin_installed_from' is the whole of the same-bare-name fix. Without it a
  # spec naming one marketplace was satisfied by a plugin installed from a different
  # one - so adding 'github@claude-plugins-official' to a machine that already has
  # this repo's own 'github' skill printed "plugin 'github' already installed" and
  # installed nothing. Nothing downstream could catch that: the SKIP line is the
  # success path.
  if [ -n "$mkt" ] && plugin_version "$name" >/dev/null && ! plugin_installed_from "$name" "$mkt"; then
    VERDICT="alongside"
  elif ! plugin_version "$name" >/dev/null; then
    VERDICT="install"
  elif [ "$NO_UPDATE" -eq 1 ]; then
    VERDICT="off"
  elif [ -n "$mkt" ]; then
    # Claude Code records the marketplace commit each installed copy came from, and
    # add_marketplace has just re-cloned that marketplace. Comparing the two SHAs
    # answers "is there anything to update?" from two file reads instead of a CLI
    # launch - the whole reason a re-run of the 25-skill item finishes in seconds
    # rather than minutes. Anything unreadable leaves both empty, and the slow path
    # runs exactly as it always did.
    head_sha="$(marketplace_head_sha "$mkt")" || head_sha=""
    old_sha="$(installed_plugin_sha "$spec")" || old_sha=""
    if [ -n "$head_sha" ] && [ -n "$old_sha" ]; then
      if [ "$head_sha" = "$old_sha" ]; then
        VERDICT="current"
      else
        VERDICT="compare"; VERDICT_ARG="$old_sha"
        VERDICT_SOURCE="$(marketplace_plugin_source "$mkt" "$name" || printf '')"
      fi
    fi
  fi
  case "$VERDICT" in
    install|alongside) VERDICT_ARG="$(marketplace_plugin_version "$mkt" "$name" || printf 'unknown')" ;;
  esac
}

# What 'claude plugin update' did: updated, refreshed, reinstall, stale or current.
# Both take: spec, version before, version after, plugin_source_changed's answer, and
# the marketplace's commit.
shared_outcome() {
  local changed=0 tab=$'\t' nl=$'\n' request
  [ "$4" -eq 0 ] && changed=1
  request="spec$tab$1${nl}before$tab$2${nl}after$tab$3${nl}changed$tab$changed$nl"
  [ -z "$5" ] || request="${request}head$tab$5$nl"
  shared_listing after "${request}end$nl" "$(claude_config_root)" "$FORCE_REFRESH" || return 1
  case "$SHARED_RECORDS" in
    updated|current) ;;
    refreshed|reinstall|stale) INSTALLED_SHAS_LOADED=0 ;;   # read again, as own_outcome does
    *) return 1 ;;   # no answer, or more than one
  esac
  OUTCOME="$SHARED_RECORDS"
}

own_outcome() {
  if [ "$3" != "$2" ]; then OUTCOME="updated"; return 0; fi
  if [ "$4" -ne 0 ]; then OUTCOME="current"; return 0; fi
  load_installed_shas   # bare, not in $( ): see ensure_marketplace_caches
  if [ "$(installed_plugin_sha "$1" || printf '')" = "$5" ]; then OUTCOME="refreshed"
  elif [ "$FORCE_REFRESH" -eq 1 ]; then OUTCOME="reinstall"
  else OUTCOME="stale"; fi
}

# --- Detection: MCP servers ---------------------------------------------------
MCP_CACHE=""
load_mcp_servers() {
  # 'claude mcp list' prints one 'name: command args' line per server. There is no
  # --json flag for it, so the name is taken off the front of each line.
  MCP_CACHE=""
  claude_available || return 0
  local raw
  raw="$(claude mcp list 2>/dev/null)"
  shared_listing mcp "$raw" && { MCP_CACHE="$SHARED_RECORDS"; return 0; }
  MCP_CACHE="$(printf '%s\n' "$raw" | sed -n 's/^[[:space:]]*\([A-Za-z0-9_.-][A-Za-z0-9_.-]*\)[[:space:]]*:.*/\1/p')"
  return 0
}

mcp_server_registered() {
  local want="$1" name
  [ -z "$MCP_CACHE" ] && return 1
  while read -r name; do
    [ "$name" = "$want" ] && return 0
  done <<< "$MCP_CACHE"
  return 1
}

# Everything this path reports goes to stderr, for the same reason uv_warn does: the
# failure it describes is invisible at the point it is made and surfaces much later,
# inside a session, as a server that will not start.
mcp_warn() { printf '    \033[33mWARN:\033[0m %s\n' "$1" >&2; }

mcp_launcher_resolves() {
  # `claude mcp add <name> -- <cmd> <args...>` WRITES CONFIG AND NEVER INVOKES <cmd>.
  # So without this check every registration below printed "added MCP server 'x'"
  # whether or not <cmd> exists, and the run reported success for a server that can
  # never start. Nothing in this script reads Connected/Failed back out of
  # `claude mcp list` - load_mcp_servers takes the NAME off each line and nothing
  # else - so the installer had no second chance to notice. This repo's named
  # recurring bug: an unknown collapsing into the safe-looking value.
  #
  # Only the launcher is checked, never the package behind it: `npx -y @scope/pkg`
  # resolves its package at first launch and asking here would mean a network call.
  # "npx is absent" is knowable now; "the package publishes" is not.
  local name="$1" cmd="$2"
  [ -n "$cmd" ] || return 0
  have "$cmd" && return 0
  mcp_warn "not registering MCP server '$name': its launch command '$cmd' does not resolve on PATH in this shell. 'claude mcp add' records a command without running it, so registering now would report success for a server that cannot start. Install '$cmd' (the prerequisites item installs Node.js, which provides npx) and re-run."
  return 1
}

add_mcp_server() {
  # add_mcp_server <name> <env-spec> <command...>
  # <env-spec> is "KEY=value" or "-" for none. Detect-then-act, same contract as
  # add_marketplace. The command goes after '--' so claude does not parse it.
  local name="$1" env_spec="$2"; shift 2
  if ! have claude; then
    warn "claude not found on PATH in this shell - run 'source ~/.bashrc' and re-run this script."
    return 1
  fi
  # Deliberately BEFORE the already-registered skip, not after it. A registration
  # made blind on an earlier run is exactly as broken as one made blind now, and
  # skipping it would print "already registered" over a server that cannot start -
  # the same false reassurance in the idempotent path.
  mcp_launcher_resolves "$name" "$1" || return 1
  if mcp_server_registered "$name"; then
    skip "MCP server '$name' already registered"
    return 0
  fi
  # MCP_SCOPE_OVERRIDE lets a caller that must land at a fixed scope regardless
  # of the global --scope/INSTALL_SCOPE default (add_or_refresh_mcp_server,
  # below) reuse this one 'claude mcp add' call site instead of duplicating
  # it - empty means "use the global default", exactly today's behaviour.
  local scope="${MCP_SCOPE_OVERRIDE:-$INSTALL_SCOPE}"
  if [ "$env_spec" = "-" ]; then
    claude mcp add --scope "$scope" "$name" -- "$@" || return 1
  else
    claude mcp add --scope "$scope" "$name" --env "$env_spec" -- "$@" || return 1
  fi
  load_mcp_servers
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "added MCP server '$name'"
}

add_mcp_http_server() {
  # add_mcp_http_server <name> <url> [<header> ...]
  # For a server that is ALREADY listening over HTTP: there is no command to
  # launch, claude takes the endpoint as a positional argument, and each header
  # is passed whole ("Authorization: Bearer x"). Same detect-then-act contract.
  #
  # There is deliberately NO mcp_launcher_resolves call here, and that is not an
  # oversight: these rows register a URL, so there is no executable whose absence
  # could be detected. The equivalent check would be fetching the endpoint, which
  # would make this installer's success depend on the network being up at install
  # time for a server whose whole point is that it is reached later.
  local name="$1" url="$2"; shift 2
  if ! have claude; then
    warn "claude not found on PATH in this shell - run 'source ~/.bashrc' and re-run this script."
    return 1
  fi
  if mcp_server_registered "$name"; then
    skip "MCP server '$name' already registered"
    return 0
  fi
  local -a args=(mcp add --scope "$INSTALL_SCOPE" --transport http "$name" "$url")
  local h
  for h in "$@"; do args+=(--header "$h"); done
  claude "${args[@]}" || return 1
  load_mcp_servers
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "added MCP server '$name'"
}

# Full 'cmd arg arg...' string 'claude mcp get <name>' reports for an already-
# registered server, or nothing with return 2 when it cannot be read or
# parsed. 'claude mcp list' (load_mcp_servers) only gives the name off the
# front of each line - this is the only way to compare an existing
# registration's command/args against the exact form a row requires. Return 2
# rather than treating a read failure as either a match or a mismatch: an
# unknown here must stay its own value, not collapse into whichever looks
# safe.
mcp_registration_command() {
  local name="$1" out cmd args
  have claude || return 2
  out="$(claude mcp get "$name" 2>/dev/null)" || return 2
  cmd="$(printf '%s\n' "$out" | sed -n 's/^[[:space:]]*Command:[[:space:]]*//p' | sed -n '1p')"
  [ -n "$cmd" ] || return 2
  args="$(printf '%s\n' "$out" | sed -n 's/^[[:space:]]*Args:[[:space:]]*//p' | sed -n '1p')"
  printf '%s %s' "$cmd" "$args"
  return 0
}

# add_or_refresh_mcp_server <scope> <name> <command...>
# Same detect-then-act contract as add_mcp_server, but for a row that must
# land at a fixed scope regardless of the global --scope/INSTALL_SCOPE
# default, and that must notice when an earlier run (or a hand-added
# registration) left different command/args behind rather than trusting the
# registered name alone - add_mcp_server's plain 'already registered' skip
# treats any registration under the name as current, which is exactly wrong
# once the required flags change. The actual 'claude mcp add' still happens
# inside add_mcp_server itself (via MCP_SCOPE_OVERRIDE below) rather than
# here, so this is not a second call site for it.
add_or_refresh_mcp_server() {
  local scope="$1" name="$2"; shift 2
  if ! have claude; then
    warn "claude not found on PATH in this shell - run 'source ~/.bashrc' and re-run this script."
    return 1
  fi
  mcp_launcher_resolves "$name" "$1" || return 1
  local required="$*"
  if mcp_server_registered "$name"; then
    local current rc
    current="$(mcp_registration_command "$name")"; rc=$?
    if [ "$rc" -eq 2 ]; then
      skip "MCP server '$name' already registered (could not read its command/args back from 'claude mcp get' to compare against the required form)"
      return 0
    fi
    if [ "$current" = "$required" ]; then
      skip "MCP server '$name' already registered with the required form"
      return 0
    fi
    if [ "$NON_INTERACTIVE" -eq 1 ] || [ "$SELECT_ALL" -eq 1 ] || [ -n "$SELECT_SPEC" ]; then
      warn "MCP server '$name' is registered as '$current', not the required '$required' - outdated registration left; run with --select web-testing interactively to be asked to migrate it."
      return 0
    fi
    printf '\n\033[33m  MCP server '\''%s'\'' is already registered as:\033[0m\n' "$name" >&2
    printf '\033[90m    %s\033[0m\n' "$current" >&2
    printf '\033[33m  This row requires:\033[0m\n' >&2
    printf '\033[90m    %s\033[0m\n' "$required" >&2
    local answer
    read -r -p "  Remove and re-register '$name' with the required form? [y/N] " answer <&"$TTY_FD"
    case "${answer:-N}" in
      [Yy]*) claude mcp remove "$name" >/dev/null 2>&1; load_mcp_servers ;;
      *) skip "leaving the existing registration for '$name' as it is"; return 0 ;;
    esac
  fi
  MCP_SCOPE_OVERRIDE="$scope" add_mcp_server "$name" "-" "$@"
}

# --- Detection: user-level skills --------------------------------------------
# Some things (the 'skills' CLI, task-observer) install as plain user-level skills
# rather than as Claude Code plugins, so they never appear in 'claude plugin list' -
# detection for those is a filesystem check against the user-level skills directory.
claude_skills_dir() { printf '%s/skills' "$(claude_config_root)"; }
user_skill_installed() { [ -f "$(claude_skills_dir)/$1/SKILL.md" ]; }

# --- Install wrappers (detect, then act) -------------------------------------
add_marketplace() {
  local source="$1" name="${2:-}" probe
  probe="${name:-$source}"
  if marketplace_installed "$probe"; then
    skip "marketplace '$probe' already registered"
    if [ "$NO_UPDATE" -eq 0 ] && [ -n "$name" ]; then
      claude plugin marketplace update "$name" >/dev/null 2>&1 \
        && ok "refreshed marketplace metadata for '$name'"
    fi
    return 0
  fi
  claude plugin marketplace add "$source" --scope "$INSTALL_SCOPE" || return 1
  load_marketplaces
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "added marketplace '$source'"
}

install_plugin() {
  # $1 is 'name@marketplace'. Detection is on the bare name, so a plugin already
  # installed from a *different* marketplace counts as present and is not duplicated.
  local spec="$1" name mkt before after target version head_sha="" drift=2
  name="${spec%%@*}"
  case "$spec" in *@*) mkt="${spec#*@}" ;; *) mkt="" ;; esac
  if ! shared_verdict "$spec" || [ "$VERDICT" = "blocked" ]; then own_verdict "$spec"; fi
  version="$VERDICT_ARG"
  before="$(plugin_version "$name")" || before=""
  if [ "$VERDICT" = "compare" ]; then
    # The marketplace has moved, but that says nothing about *this* plugin: one
    # commit anywhere in the repo moves HEAD for every plugin it publishes. Ask git
    # whether this plugin's own files changed before paying for the CLI.
    head_sha="$(marketplace_head_sha "$mkt")" || head_sha=""
    plugin_source_changed "$mkt" "$VERDICT_ARG" "$head_sha" "$VERDICT_SOURCE"
    drift=$?
    if [ "$drift" -eq 1 ]; then VERDICT="current"; else VERDICT="update"; fi
  fi
  if [ "$VERDICT" = "alongside" ]; then
    warn "plugin '$name' is installed from $(plugin_marketplaces "$name"), not from '$mkt' - two marketplaces publish different plugins under this one bare name. Installing '$spec' alongside it."
  elif [ "$VERDICT" = "off" ]; then
    skip "plugin '$name' already installed (version $before)"
    ensure_plugin_enabled "$spec"
    return 0
  elif [ "$VERDICT" = "current" ]; then
    skip "plugin '$name' already current (version $before)"
    ensure_plugin_enabled "$spec"
    return 0
  elif [ "$VERDICT" = "update" ]; then
    # The fully qualified 'name@marketplace' is what 'claude plugin update' wants: a
    # bare name is rejected with 'Plugin "<name>" not found', which made every update
    # in a re-run fail and print a warning that read like a real problem.
    target="${mkt:+$spec}"
    target="${target:-$name}"
    # A failed update is not fatal: the plugin is installed and usable, and
    # 'claude plugin update' legitimately fails when its marketplace has moved on.
    claude plugin update "$target" >/dev/null 2>&1     || warn "'claude plugin update $target' failed - keeping the installed version."
    load_plugins
    after="$(plugin_version "$name" || echo "$before")"
    shared_outcome "$spec" "$before" "$after" "$drift" "$head_sha" \
      || own_outcome "$spec" "$before" "$after" "$drift" "$head_sha"
    if [ "$OUTCOME" = "updated" ]; then
      COUNT_UPDATED=$((COUNT_UPDATED+1))
      ok "plugin '$name' updated $before -> $after"
      ensure_plugin_enabled "$spec"
      return 0
    fi
    # Content drift: this plugin's files changed upstream and the update did not take.
    # 'claude plugin update' decides by declared version, so a marketplace that edits a
    # plugin without bumping its version leaves every installed copy silently stale -
    # the CLI cheerfully reports "already at the latest version" and copies nothing.
    # Say so plainly rather than reporting it as current.
    if [ "$OUTCOME" = "refreshed" ]; then
      COUNT_UPDATED=$((COUNT_UPDATED+1))
      ok "plugin '$name' refreshed (version $after, marketplace moved to ${head_sha:0:7})"
    elif [ "$OUTCOME" = "reinstall" ]; then
      # force_refresh_plugin uninstalls before installing, so a failure here can leave
      # the plugin *gone*, not merely stale. It says which half failed; this fails the
      # step so the run does not end with "All steps completed".
      force_refresh_plugin "$spec" || return 1
      load_plugins
      load_installed_shas
      COUNT_UPDATED=$((COUNT_UPDATED+1))
      ok "plugin '$name' reinstalled to pick up changed files (version $after, unbumped)"
      return 0
    elif [ "$OUTCOME" = "stale" ]; then
      warn "plugin '$name' changed in its marketplace but still declares version $after, so 'claude plugin update' copied nothing - the installed copy is stale. Ask the marketplace to bump the version, or re-run with --force-refresh to reinstall it."
    else
      skip "plugin '$name' already current (version $after)"
    fi
    ensure_plugin_enabled "$spec"
    return 0
  fi
  claude plugin install "$spec" --scope "$INSTALL_SCOPE" || return 1
  # Add the new plugin to the in-memory cache rather than reloading the whole list:
  # a fresh run installs 25+ plugins, and 'claude plugin list --json' after each one
  # was a second CLI spawn per plugin that nothing in this run reads differently.
  plugin_cache_add "$name" "$version" "$mkt"
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "installed plugin '$spec'"
  # No ensure_plugin_enabled here: 'claude plugin install' already enabled it. See the
  # comment on that function for why calling it on this path breaks a fresh machine.
}

# --- Install catalog and menu -------------------------------------------------
# Three parallel indexed arrays rather than one associative array: bash hashes have
# no defined iteration order, and the menu numbers have to be stable between runs.
# MENU_DEFAULT is what [D] (and --non-interactive) picks, chosen to match the prompt
# defaults this script used before it had a menu.
MENU_KEYS=(
  "prereqs" "cli" "own-skills" "team" "find-skills" "community"
  "claude-code-setup" "task-observer"
  "aws-mcp" "azure-mcp" "web-testing" "obsidian-mcp"
  "supabase" "context7" "skillui" "strix" "obsidian"
  "repo-plugins" "graphify" "ms-mcp"
  "aws-docs-mcp" "aws-pricing-mcp" "ms-learn-mcp" "perplexity-mcp"
  "lsp-plugins" "stack-tools" "skill-sets"
)
MENU_DEFAULT=(1 1 1 1 1 1 1 1 0 0 1 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 1)
MENU_NAME=(
  "Prerequisites: git, nodejs, npm, python3, pip3 (needs root or sudo)"
  "Claude Code CLI (@anthropic-ai/claude-code) + PATH export + update check"
  "This repo's marketplace + its skills"
  "Team plugins: superpowers, frontend-design, excalidraw-generator, github"
  "find-skills skill (vercel-labs/skills)"
  "Community marketplaces + plugins (adhd-output-style, azure-tools, voltagent, taste-skill, ...)"
  "claude-code-setup plugin (anthropics/claude-plugins-official)"
  "task-observer skill (rebelytics/one-skill-to-rule-them-all)"
  "MCP server: AWS (awslabs.aws-api-mcp-server)"
  "MCP server: Azure (@azure/mcp)"
  "Web testing: Playwright (@playwright/test + axe-core) + MCP + Test Agents - project-local, needs Node >= 20.19"
  "MCP server: Obsidian vault server (Local REST API over an SSH tunnel)"
  "Supabase plugin (supabase@claude-plugins-official)"
  "Context7 up-to-date library docs (npx ctx7 setup)"
  "SkillUI (npm) + Playwright/Chromium - extract a design system from a URL"
  "Strix AI pentesting CLI (needs Docker + an LLM API key)"
  "Obsidian desktop + claude-obsidian + obsidian-skills plugins"
  "This repo's plugins: angular-lsp, bash-lsp, crew, css-lsp, gizmoduck, localgpu, obsidian-vault, powershell-lsp, pwsh-lsp, rule-of-two, sql-lsp, terraform-lsp (agents, hooks)"
  "graphify code graph (uv tool install graphifyy; per-repo, not global)"
  "Microsoft MCP servers (mcp-servers/): Graph, Intune, Office 365 user/admin - needs az login or tenant credentials"
  "MCP server: AWS Knowledge (docs + API refs, hosted by AWS, no credentials)"
  "MCP server: AWS Pricing (Price List API - needs AWS creds with pricing:*)"
  "MCP server: Microsoft Learn (Azure, SharePoint and Power Automate docs, no credentials)"
  "MCP server: Perplexity (web-grounded search for the web-research skill - needs an API key)"
  "LSP plugins: csharp, pyright, typescript (claude-plugins-official) + angular, bash, css, powershell, sql, terraform (this repo), with their language servers"
  "Stack tooling: tflint, ruff, sqlfluff (uv), shellcheck, PSScriptAnalyzer (Windows PowerShell 5.1 and 7; pwsh only on non-Windows)"
  "Skill sets: AWS (5 plugins), Terraform + Packer (HashiCorp), Fortinet + Cisco Meraki (Servosity)"
)

SELECTED=""
is_selected()     { case " $SELECTED " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
selection_add()   { is_selected "$1" || SELECTED="$SELECTED $1"; }
selection_drop()  { SELECTED=" $(printf '%s' " $SELECTED " | sed "s/ $1 / /g") "; }

default_keys() {
  local i out=""
  for i in "${!MENU_KEYS[@]}"; do
    [ "${MENU_DEFAULT[$i]}" -eq 1 ] && out="$out ${MENU_KEYS[$i]}"
  done
  printf '%s' "$out"
}

all_keys() { printf '%s' " ${MENU_KEYS[*]}"; }

expand_selection_spec() {
  # '1,3,7-9' -> the matching catalog keys. Item keys are accepted too, so
  # --select strix,obsidian works without counting rows in the menu.
  local spec="$1" token n lo hi i found out=""
  spec="${spec//,/ }"
  for token in $spec; do
    if [[ "$token" =~ ^([0-9]+)-([0-9]+)$ ]]; then
      lo="${BASH_REMATCH[1]}"; hi="${BASH_REMATCH[2]}"
      for (( n=lo; n<=hi; n++ )); do
        if [ "$n" -ge 1 ] && [ "$n" -le "${#MENU_KEYS[@]}" ]; then
          out="$out ${MENU_KEYS[$((n-1))]}"
        fi
      done
    elif [[ "$token" =~ ^[0-9]+$ ]]; then
      n="$token"
      if [ "$n" -ge 1 ] && [ "$n" -le "${#MENU_KEYS[@]}" ]; then
        out="$out ${MENU_KEYS[$((n-1))]}"
      else
        # stderr, not stdout: this function's stdout is captured with $( ) as the
        # selection itself, so a warning printed there would vanish into SELECTED.
        warn "ignoring out-of-range menu number '$token'" >&2
      fi
    else
      found=0
      for i in "${!MENU_KEYS[@]}"; do
        if [ "${MENU_KEYS[$i]}" = "$token" ]; then out="$out $token"; found=1; break; fi
      done
      [ "$found" -eq 0 ] && warn "ignoring unknown menu item '$token'" >&2
    fi
  done
  printf '%s' "$out"
}

# --- This repo's individual skills --------------------------------------------
# Keep in sync with .claude-plugin/marketplace.json. Everything is on by default:
# picking a subset is the exception, and a fresh machine wants the lot.
SKILL_KEYS=(
  "aws-opensearch"
  "bitbucket"
  "checkpoint-email"
  "cisco-meraki"
  "cloudflare"
  "config-tuneup"
  "doc-builder"
  "drata"
  "exchange-mailbox-cleanup"
  "exchange-mailbox-restore"
  "github"
  "i-have-adhd"
  "infra-work-ticketing"
  "intune-graph"
  "jira-manager"
  "knowbe4-admin"
  "mailgun"
  "mermaid-svg-bitbucket"
  "notify"
  "obsidian-canvas"
  "obsidian-vault-server"
  "power-automate-api"
  "repo-docs"
  "report-builder"
  "session-defaults"
  "shipstation"
  "solomon-doc-builder"
  "solomon-sop-maker"
  "sophos-central"
  "terraform-docs-readme"
  "visio-diagrams"
  "wazuh-onprem"
  "web-research"
  "web-testing-playwright"
  "windows-ssm"
  "work-log-reporter"
)
SKILL_NAME=(
  "aws-opensearch          - AWS OpenSearch: health, shards, reindex, ISM, snapshots"
  "bitbucket               - Bitbucket Cloud: git auth, PRs, pipelines, REST API"
  "checkpoint-email        - Check Point Email Security: phishing triage, quarantine"
  "cisco-meraki            - Meraki Dashboard API: inventory, events, config changes"
  "cloudflare              - Cloudflare v4: DNS, WAF, cache, Workers, Zero Trust"
  "config-tuneup           - Audit a slow Claude Code setup: dupes, hooks, context"
  "doc-builder             - Reports + SOPs -> DOCX/PDF via Word or LibreOffice, brand pack sets the style"
  "drata                   - Drata: controls, monitors, evidence, audit prep"
  "exchange-mailbox-cleanup - M365 offboarding walkthrough: hold, preserve, delete, export"
  "exchange-mailbox-restore - M365 restore walkthrough: triage, then one of five paths"
  "github                  - GitHub branch protection and rulesets: export, restore"
  "i-have-adhd             - ADHD-friendly output: next action first, numbered steps"
  "infra-work-ticketing    - ServiceDesk Plus / Jira: open tickets, log work notes"
  "intune-graph            - Intune via Graph: devices, compliance, app deployment"
  "jira-manager            - Jira Cloud REST API: JQL, create, transition, worklog"
  "knowbe4-admin           - KnowBe4 KSAT: SCIM sync diagnosis, reporting, writes"
  "mailgun                 - Mailgun API: send, receive, events, stats, domain config"
  "mermaid-svg-bitbucket   - Pre-render Mermaid to SVG so Bitbucket displays it"
  "notify                  - Ping your phone or inbox: Telegram bot (two-way) or email"
  "obsidian-canvas         - Obsidian .canvas files as JSON: maps, boards, diagrams"
  "obsidian-vault-server   - Self-hosted Obsidian on Ubuntu: Sync, REST/MCP endpoint"
  "power-automate-api      - Power Automate flows via API: definitions, auth errors"
  "repo-docs               - Whole doc set: CLAUDE.md, READMEs, architecture, handoff"
  "report-builder          - Deprecated - use doc-builder"
  "session-defaults        - Claude Code config: settings.json, permissions, hooks"
  "shipstation             - ShipStation V2/V1/ShipEngine: labels, rates, orders"
  "solomon-doc-builder     - Brand pack only: Solomon house style for doc-builder"
  "solomon-sop-maker       - Deprecated - use doc-builder + solomon-doc-builder"
  "sophos-central          - Sophos Central: isolate endpoints, triage alerts, XDR"
  "terraform-docs-readme   - Regenerate a Terraform module README with terraform-docs"
  "visio-diagrams          - Native .vsdx diagrams from a spec, or via Visio COM"
  "wazuh-onprem            - Self-hosted Wazuh: server, indexer, dashboards, ossec.conf"
  "web-research            - Live-web research via Perplexity MCP: search, ask, research"
  "web-testing-playwright  - Real-browser testing: screenshots, console, form flows"
  "windows-ssm             - Linux tools on Windows, and SSM output/payload limits"
  "work-log-reporter       - Session work log + emailed PDF report over SMTP"
)
SKILL_SPEC=()
for _i in "${!SKILL_KEYS[@]}"; do
  SKILL_SPEC+=("${SKILL_KEYS[$_i]}@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons")
done
SKILL_STATE=()
for _i in "${!SKILL_KEYS[@]}"; do SKILL_STATE+=(1); done
unset _i

# --- This repo's own plugins --------------------------------------------------
# Keep in sync with .claude-plugin/marketplace.json and plugin/README.md. Unlike the
# skills, these are off by default and have no sub-picker: a plugin can register hooks,
# and a hook runs whether or not Claude agrees with it, so it is opted into explicitly.
# Parallel arrays for the same reason SKILL_KEYS uses them - stable order.
PLUGIN_KEYS=(
  "angular-lsp"
  "bash-lsp"
  "crew"
  "css-lsp"
  "gizmoduck"
  "localgpu"
  "obsidian-vault"
  "powershell-lsp"
  "pwsh-lsp"
  "rule-of-two"
  "sql-lsp"
  "terraform-lsp"
)
PLUGIN_NAME=(
  "angular-lsp             - Angular template language server (ngserver). LSP only, no hooks"
  "bash-lsp                - Bash language server (bash-language-server). LSP only, no hooks"
  "crew                    - Virtual dev team: 5 agents, 39 commands, safety hooks"
  "css-lsp                 - CSS/SCSS/Less language server (vscode-langservers-extracted). No hooks"
  "gizmoduck               - Nuclei scans: diff, triaged reports, SDP tickets. No hooks"
  "localgpu                - Local models via Ollama: index, search, ask. MCP, no hooks"
  "obsidian-vault          - Multi-vault memory: gardener/reflector agents, bridge+guard hooks"
  "powershell-lsp          - PowerShell LSP in Windows PowerShell 5.1. Windows only; not with pwsh-lsp"
  "pwsh-lsp                - PowerShell LSP (Editor Services) in PowerShell 7. Not with powershell-lsp"
  "rule-of-two              - Two-family adversarial review of agents, skills, plugins. No hooks"
  "sql-lsp                 - SQL language server (sqls); no DB connection shipped. No hooks"
  "terraform-lsp           - Terraform language server (terraform-ls). LSP only, no hooks"
)
PLUGIN_SPEC=(
  "angular-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "bash-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "crew@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "css-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "gizmoduck@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "localgpu@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "obsidian-vault@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "powershell-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "pwsh-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "rule-of-two@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "sql-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
  "terraform-lsp@useful-claude-add-ons|mbadali25/useful-claude-add-ons|useful-claude-add-ons"
)
PLUGIN_STATE=()
for _i in "${!PLUGIN_KEYS[@]}"; do PLUGIN_STATE+=(1); done
unset _i

# --- Team plugins (menu item 4) -----------------------------------------------
# <PREFIX>_SPEC entries are "plugin@marketplace|marketplace-source|marketplace-name":
# unlike the skills, these come from three different marketplaces, and only the ones
# behind a ticked plugin need registering.
# 'github' here is ANTHROPIC'S GitHub plugin (the official GitHub MCP server:
# issues, pull requests, reviews), NOT this repo's own 'github' skill. This repo's
# one is already installed by the own-skills row above - it is in SKILL_KEYS, and
# SKILL_SPEC builds 'github@useful-claude-add-ons' for it - so adding that here would
# be a second registration of something already installed, which is a no-op that
# reads like a fix. The two are different things with the same bare name:
# claude-plugins-official's is an MCP server for the GitHub API, and this repo's is a
# skill for branch protection and rulesets over the gh CLI. install_plugin detects on
# the BARE NAME, so a machine that has one will skip the other - see the landmine
# below.
TEAM_KEYS=("superpowers" "frontend-design" "excalidraw-generator" "github")
TEAM_NAME=(
  "superpowers             - Workflow skills: brainstorm, plans, TDD, code review"
  "frontend-design         - Anthropic's frontend design skill"
  "excalidraw-generator    - Excalidraw diagrams from a description"
  "github                  - Anthropic's GitHub MCP server: issues, PRs, reviews"
)
TEAM_SPEC=(
  "superpowers@claude-plugins-official|anthropics/claude-plugins-official|claude-plugins-official"
  "frontend-design@claude-plugins-official|anthropics/claude-plugins-official|claude-plugins-official"
  "excalidraw-generator@excalidraw-generator|lexiaoyao20/excalidraw-generator|excalidraw-generator"
  "github@claude-plugins-official|anthropics/claude-plugins-official|claude-plugins-official"
)
TEAM_STATE=()
for _i in "${!TEAM_KEYS[@]}"; do TEAM_STATE+=(1); done
unset _i

# --- Community plugins (menu item 6) ------------------------------------------
# The LOCAL NAME of anthropics/claude-plugins-community is 'claude-community', not
# 'claude-plugins-community'. That is what the repo publishes itself as in its own
# .claude-plugin/marketplace.json, it is the key under
# ~/.claude/plugins/known_marketplaces.json, and it is what 'plugin@marketplace' has
# to match. Writing the repo name in the last field instead would make
# marketplace_installed look for a name that never exists, so the row would re-add
# the marketplace on EVERY run while reporting success - the same class of silent
# re-do the fcakyon/claude-settings note above exists to prevent.
#
# taste-skill and ui-ux-pro-max are unaudited third-party plugins, pinned to the tags
# that were reviewed (marketplace add accepts owner/repo#ref, verified against a
# throwaway config dir): Leonxlnx/taste-skill v2.1.4 = 6010f91a9935f1c167dfc500fb1a475681892e6b,
# nextlevelbuilder/ui-ux-pro-max-skill v2.15.0 = a38d04c3d5c298c851dbe5e6ee1965ee3de42cb5.
# A tag can move and (on the CLI this was written against) a full SHA is not accepted as a
# ref - CLI 2.1.325 does accept one, see the skill-sets note below - so both rows are OPT-IN
# (unticked by default, see COMMUNITY_OPT_IN). Bump the tags deliberately after a fresh
# review (reviewed 2026-10-23). The marketplace
# probe matches on the last field (the local name), which is why the '#ref' in the
# source field does not break idempotence.
COMMUNITY_KEYS=(
  "adhd-output-style" "azure-tools" "anthropic-office-skills" "agent-browser" "ppt-master"
  "voltagent-infra" "voltagent-qa-sec" "eli5" "taste-skill" "ui-ux-pro-max"
)
COMMUNITY_NAME=(
  "adhd-output-style       - ADHD-friendly output style"
  "azure-tools             - Azure CLI/portal helpers"
  "anthropic-office-skills - Anthropic's docx/pptx/xlsx/pdf skills"
  "agent-browser           - vercel-labs browser agent"
  "ppt-master              - PowerPoint deck generation"
  "voltagent-infra         - VoltAgent DevOps/cloud subagents: k8s, Terraform, AWS/Azure, SRE"
  "voltagent-qa-sec        - VoltAgent testing/security subagents: review, pentest, QA"
  "eli5                    - Explain any topic like I'm 5: big visuals, few words"
  "taste-skill             - art-direction skill for frontend design"
  "ui-ux-pro-max           - UI/UX styles, palettes, fonts and stacks"
)
COMMUNITY_SPEC=(
  "adhd-output-style@claude-settings|fcakyon/claude-codex-settings|claude-settings"
  "azure-tools@claude-settings|fcakyon/claude-codex-settings|claude-settings"
  "anthropic-office-skills@claude-settings|fcakyon/claude-codex-settings|claude-settings"
  "agent-browser@agent-browser|vercel-labs/agent-browser|agent-browser"
  "ppt-master@ppt-master|hugohe3/ppt-master|ppt-master"
  "voltagent-infra@voltagent-subagents|VoltAgent/awesome-claude-code-subagents|voltagent-subagents"
  "voltagent-qa-sec@voltagent-subagents|VoltAgent/awesome-claude-code-subagents|voltagent-subagents"
  "eli5@claude-community|anthropics/claude-plugins-community|claude-community"
  "taste-skill@taste-skill|Leonxlnx/taste-skill#v2.1.4|taste-skill"
  "ui-ux-pro-max@ui-ux-pro-max-skill|nextlevelbuilder/ui-ux-pro-max-skill#v2.15.0|ui-ux-pro-max-skill"
)
# Opt-in rows start UNTICKED (and [D]/reset leaves them unticked): a tag can be moved
# upstream and the SHA form of '#ref' is not accepted by 'marketplace add' (verified:
# "Remote branch <sha> not found"), so default-on would install movable, unaudited
# third-party code. --community taste-skill,ui-ux-pro-max (or ticking them) still works.
COMMUNITY_OPT_IN=("taste-skill" "ui-ux-pro-max")
community_opt_in() {
  local k
  for k in "${COMMUNITY_OPT_IN[@]}"; do [ "$k" = "$1" ] && return 0; done
  return 1
}
COMMUNITY_STATE=()
for _i in "${!COMMUNITY_KEYS[@]}"; do
  if community_opt_in "${COMMUNITY_KEYS[$_i]}"; then COMMUNITY_STATE+=(0); else COMMUNITY_STATE+=(1); fi
done
unset _i

# --- Skill sets (menu item 27) -------------------------------------------------
# Third-party marketplaces, each a different publisher. Owner request 2026-11-14. The
# last field of every spec is the name in that repo's own .claude-plugin/marketplace.json
# and must be EXACT or the marketplace is re-added on every run (see the community
# note above); each was read from the repo, not guessed:
#   zxkane/aws-skills          -> 'aws-skills'  (plugins aws-common, aws-iac, aws-cost-ops,
#                                 serverless-eda, aws-agentic-ai)
#   hashicorp/agent-skills     -> 'hashicorp'   (plugins terraform, packer)
#   Servosity/msp-skills       -> 'msp-skills'  (111 plugins; ONLY fortinet and
#                                 cisco-meraki are listed here)
# Every source is pinned with '#<full commit SHA>'. 'claude plugin marketplace add'
# 2.1.325 accepts a full SHA there and checks that commit out (verified 2026-11-14 in a
# throwaway CLAUDE_CONFIG_DIR: known_marketplaces.json recorded the SHA as the ref and the
# clone's HEAD was that commit, and 'marketplace update' keeps it). An older CLI may
# refuse it ("Remote branch <sha> not found", see the community note above); that fails
# the marketplace step loudly, it never falls back to an unpinned add. Tags were not
# usable: zxkane/aws-skills publishes none, hashicorp's only tag (v1.0.0) predates the
# terraform/packer plugin layout, and Servosity's tags are per-plugin (zoom-phone-v*).
# SHAs reviewed 2026-11-14 as the repos' HEAD; bump them deliberately after a fresh review.
# aws-cost-ops and aws-agentic-ai declare MCP servers that start with an unpinned
# 'uvx <awslabs package>@latest' when Claude Code loads the plugin.
# Servosity's install.sh / install.ps1 (the fortinet-cli / cisco-meraki-cli binary
# installers) are NEVER run here: the skills install without them.
SKILLSET_KEYS=(
  "aws-common" "aws-iac" "aws-cost-ops" "serverless-eda" "aws-agentic-ai"
  "terraform" "packer" "fortinet" "cisco-meraki"
)
SKILLSET_NAME=(
  "aws-common              - AWS shared skills (zxkane/aws-skills)"
  "aws-iac                 - AWS infrastructure as code: CDK, CloudFormation"
  "aws-cost-ops            - AWS cost and operations (starts unpinned uvx @latest MCP servers)"
  "serverless-eda          - AWS serverless and event-driven architecture"
  "aws-agentic-ai          - AWS agentic AI (starts an unpinned uvx @latest MCP server)"
  "terraform               - HashiCorp Terraform skills (hashicorp/agent-skills)"
  "packer                  - HashiCorp Packer skills (hashicorp/agent-skills)"
  "fortinet                - Fortinet skill (Servosity/msp-skills, commit-pinned)"
  "cisco-meraki            - Cisco Meraki skill (Servosity/msp-skills, commit-pinned)"
)
SKILLSET_SPEC=(
  "aws-common@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills"
  "aws-iac@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills"
  "aws-cost-ops@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills"
  "serverless-eda@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills"
  "aws-agentic-ai@aws-skills|zxkane/aws-skills#68530c6f296ccd2f5e99c79782f3e0fbf962c51a|aws-skills"
  "terraform@hashicorp|hashicorp/agent-skills#5e30fa5c867ba6777c37e4206babfd08049c396f|hashicorp"
  "packer@hashicorp|hashicorp/agent-skills#5e30fa5c867ba6777c37e4206babfd08049c396f|hashicorp"
  "fortinet@msp-skills|Servosity/msp-skills#cc3f873bde09ffa06cd2a7e8e70f46cde1f95e11|msp-skills"
  "cisco-meraki@msp-skills|Servosity/msp-skills#cc3f873bde09ffa06cd2a7e8e70f46cde1f95e11|msp-skills"
)
SKILLSET_STATE=()
for _i in "${!SKILLSET_KEYS[@]}"; do SKILLSET_STATE+=(1); done
unset _i

# --- Generic sub-picker groups ------------------------------------------------
# Every menu row that installs more than one thing gets a sub-picker on -> , exactly
# like the repo's own skills row always had. A group is the parallel arrays
# <PREFIX>_KEYS / _NAME / _STATE (and _SPEC where the entries span marketplaces).
# Parallel arrays plus eval indirection rather than associative arrays or namerefs,
# because this has to keep running on bash 3.2.
GROUP_MENU_KEYS=("own-skills" "team"   "community"   "repo-plugins" "skill-sets")
GROUP_PREFIXES=( "SKILL"      "TEAM"   "COMMUNITY"   "PLUGIN"       "SKILLSET")
GROUP_FLAGS=(    "--skills"   "--team" "--community" "--plugins"    "--skillsets")
GROUP_NOUN=(     "skills"     "team plugins" "community plugins" "plugins" "skill sets")
# Singular, for "ignoring unknown <thing> 'x'" warnings.
GROUP_NOUN1=(    "skill"      "team plugin"  "community plugin"  "plugin" "skill set")
# printf template for the menu row: selected, total.
GROUP_LABEL=(
  "This repo's marketplace + %s of %s skills  >"
  "Team plugins: %s of %s (superpowers, frontend-design, excalidraw, github)  >"
  "Community marketplaces + %s of %s plugins  >"
  "This repo's plugins: %s of %s (angular-lsp, bash-lsp, crew, css-lsp, gizmoduck, localgpu, obsidian-vault, powershell-lsp, pwsh-lsp, rule-of-two, sql-lsp, terraform-lsp)  >"
  "Skill sets: %s of %s (AWS, Terraform + Packer, Fortinet + Cisco Meraki; MSP skills pinned to a commit)  >"
)
GROUP_TITLE=(
  "Pick individual skills from this repo"
  "Pick team plugins"
  "Pick community plugins"
  "Pick plugins from this repo"
  "Pick skill sets"
)

group_index_for() {
  # menu key -> index into the GROUP_* arrays, or failure when the row has no group.
  local key="$1" i
  for i in "${!GROUP_MENU_KEYS[@]}"; do
    [ "${GROUP_MENU_KEYS[$i]}" = "$key" ] && { printf '%s' "$i"; return 0; }
  done
  return 1
}
group_prefix_for() {
  local idx
  idx="$(group_index_for "$1")" || return 1
  printf '%s' "${GROUP_PREFIXES[$idx]}"
}

# Indirection helpers. '$1' is always the prefix; nothing else is ever eval'd, and the
# prefixes are literals from GROUP_PREFIXES, never user input.
group_count()  { eval "printf '%s' \"\${#${1}_KEYS[@]}\""; }
group_key()    { eval "printf '%s' \"\${${1}_KEYS[$2]}\""; }
group_name()   { eval "printf '%s' \"\${${1}_NAME[$2]}\""; }
group_state()  { eval "printf '%s' \"\${${1}_STATE[$2]}\""; }
group_spec()   { eval "printf '%s' \"\${${1}_SPEC[$2]:-}\""; }
group_set()    { eval "${1}_STATE[$2]=$3"; }

group_set_all() {
  local prefix="$1" value="$2" i n
  n="$(group_count "$prefix")"
  for (( i=0; i<n; i++ )); do group_set "$prefix" "$i" "$value"; done
}

group_selected_count() {
  local prefix="$1" i n c=0
  n="$(group_count "$prefix")"
  for (( i=0; i<n; i++ )); do [ "$(group_state "$prefix" "$i")" -eq 1 ] && c=$((c+1)); done
  printf '%d' "$c"
}

group_entry_selected() {
  # $1 prefix, $2 entry key. Only true when the parent menu row is selected too - an
  # entry ticked in a sub-picker whose parent is off installs nothing.
  local prefix="$1" want="$2" idx i n
  for idx in "${!GROUP_PREFIXES[@]}"; do
    if [ "${GROUP_PREFIXES[$idx]}" = "$prefix" ]; then
      is_selected "${GROUP_MENU_KEYS[$idx]}" || return 1
      break
    fi
  done
  n="$(group_count "$prefix")"
  for (( i=0; i<n; i++ )); do
    if [ "$(group_key "$prefix" "$i")" = "$want" ]; then
      [ "$(group_state "$prefix" "$i")" -eq 1 ] && return 0
      return 1
    fi
  done
  return 1
}

expand_group_spec() {
  # $1 prefix, $2 spec: 'cloudflare,drata' | '1,4-6' | 'all' | 'none'.
  local prefix="$1" spec="$2" token n lo hi i total found noun
  total="$(group_count "$prefix")"
  noun="$(group_noun_for "$prefix" single)"
  case "$spec" in
    [Aa][Ll][Ll])     group_set_all "$prefix" 1; return 0 ;;
    [Nn][Oo][Nn][Ee]) group_set_all "$prefix" 0; return 0 ;;
  esac
  group_set_all "$prefix" 0
  spec="${spec//,/ }"
  for token in $spec; do
    if [[ "$token" =~ ^([0-9]+)-([0-9]+)$ ]]; then
      lo="${BASH_REMATCH[1]}"; hi="${BASH_REMATCH[2]}"
      # Rejected rather than silently reinterpreted: bash's for-loop selects nothing
      # from '3-1' while PowerShell's '..' counts down and selects three, so the same
      # command line would mean different things on the two platforms.
      if [ "$lo" -gt "$hi" ]; then
        warn "ignoring reversed $noun range '$token' - write it low-to-high"
      else
        for (( n=lo; n<=hi; n++ )); do
          [ "$n" -ge 1 ] && [ "$n" -le "$total" ] && group_set "$prefix" "$((n-1))" 1
        done
      fi
    elif [[ "$token" =~ ^[0-9]+$ ]]; then
      n="$token"
      if [ "$n" -ge 1 ] && [ "$n" -le "$total" ]; then
        group_set "$prefix" "$((n-1))" 1
      else
        warn "ignoring out-of-range $noun number '$token'"
      fi
    else
      found=0
      for (( i=0; i<total; i++ )); do
        # Match the catalog key, or the label the picker actually shows, which is the
        # only name the user ever sees. Every current catalog leads its label with the
        # key, but a group whose label differs still has to answer to what is on screen.
        if [ "$(group_key "$prefix" "$i")" = "$token" ] \
        || [ "$(group_display_name "$prefix" "$i")" = "$token" ]; then
          group_set "$prefix" "$i" 1; found=1; break
        fi
      done
      [ "$found" -eq 0 ] && warn "ignoring unknown $noun '$token'"
    fi
  done
}

group_display_name() {
  # The first word of the catalog label - what the picker shows in its left column.
  local name
  name="$(group_name "$1" "$2")"
  printf '%s' "${name%%[[:space:]]*}"
}

group_noun_for() {
  # $2 is 'plural' (default) or 'single'.
  local prefix="$1" form="${2:-plural}" i
  for i in "${!GROUP_PREFIXES[@]}"; do
    if [ "${GROUP_PREFIXES[$i]}" = "$prefix" ]; then
      case "$form" in
        single) printf '%s' "${GROUP_NOUN1[$i]}" ;;
        *)      printf '%s' "${GROUP_NOUN[$i]}" ;;
      esac
      return 0
    fi
  done
  printf 'item'
}

is_windows_shell() {
  # Git Bash, MSYS and Cygwin: bash syntax, on Windows.
  case "$(uname -s 2>/dev/null)" in MINGW*|MSYS*|CYGWIN*) return 0 ;; esac
  return 1
}

lsp_plugin_conflict() {
  # Claude Code starts ONE language server per file extension: the first plugin
  # registered wins and the other gets a warning. Two of this repo's plugins
  # serve the same extensions, so installing both is never right:
  #   pwsh-lsp        .ps1 .psm1 .psd1 PowerShell 7 (pwsh), any OS
  #   powershell-lsp  the same three   Windows PowerShell 5.1, Windows only
  # $1 is a bare plugin name, $2 the reason where shared_verdict has given one. Prints
  # why it must not be installed on this machine and returns 0; returns 1 (and prints
  # nothing) when it may be. A plugin that is ALREADY installed is never blocked - the
  # choice was made, and blocking it here would only stop its updates.
  # Every install path asks this: install_group (the repo-plugins row, where
  # both are ticked by default) and the lsp-plugins row. That is what picks one
  # PowerShell plugin per machine: pwsh-lsp where pwsh resolves, powershell-lsp on
  # Windows where it does not.
  local name="$1" reason="${2:-}"
  if [ -z "$reason" ]; then
    plugin_version "$name" >/dev/null 2>&1 && return 1
    case "$name" in
      pwsh-lsp)
        if plugin_version "powershell-lsp" >/dev/null 2>&1; then reason="powershell-installed"
        elif ! have pwsh; then reason="no-pwsh"; fi ;;
      powershell-lsp)
        if ! is_windows_shell; then reason="not-windows"
        elif have pwsh; then reason="has-pwsh"
        elif plugin_version "pwsh-lsp" >/dev/null 2>&1; then reason="pwsh-installed"; fi ;;
    esac
  fi
  case "$reason" in
    powershell-installed)
      printf '%s' "powershell-lsp is already installed and serves .ps1/.psm1/.psd1; Claude Code runs one server per extension. To switch to PowerShell 7, run 'claude plugin uninstall powershell-lsp@useful-claude-add-ons' and re-run." ;;
    no-pwsh)
      printf '%s' "pwsh (PowerShell 7) is not on PATH, and this plugin starts it. Install PowerShell 7 (https://aka.ms/powershell) and re-run." ;;
    not-windows)
      printf '%s' "it hosts the server in Windows PowerShell 5.1 (powershell.exe), which exists on Windows only. pwsh-lsp is the one for this machine." ;;
    has-pwsh)
      printf '%s' "PowerShell 7 (pwsh) is on PATH, so pwsh-lsp is the one for this machine; the two serve the same extensions and must not both be installed." ;;
    pwsh-installed)
      printf '%s' "pwsh-lsp is already installed and serves .ps1/.psm1/.psd1; Claude Code runs one server per extension." ;;
    *) return 1 ;;
  esac
}

install_plugin_unless_conflict() {
  # $1 is 'name@marketplace'. Not installing a plugin whose extensions another
  # plugin already serves is the correct outcome, not a failed step.
  local spec="$1" reason=""
  if ! shared_verdict "$spec"; then
    reason="$(lsp_plugin_conflict "${spec%%@*}")"
  elif [ "$VERDICT" = "blocked" ]; then
    reason="$(lsp_plugin_conflict "${spec%%@*}" "$VERDICT_ARG")"
  fi
  if [ -n "$reason" ]; then
    warn "not installing '$spec': $reason"
    return 0
  fi
  install_plugin "$spec"
}

install_group() {
  # Install a group's ticked entries. Every sub-picker group goes through here, so the
  # catalog really is the single source it claims to be: the menu label, the picker,
  # the --<group> flag and this loop all read the same <PREFIX>_SPEC.
  #
  # Marketplaces are registered once each, before any plugin. Registering per plugin
  # meant three 'claude plugin marketplace update' runs against claude-settings on the
  # community row alone - and a marketplace refresh re-clones the repo.
  #
  # $2, if given, is a marketplace the caller has already registered.
  local prefix="$1" seen=" ${2:-} " i n spec plugin source mkt rc
  PLUGIN_WANTED=""; PLUGIN_VERDICTS=""
  n="$(group_count "$prefix")"
  for (( i=0; i<n; i++ )); do
    [ "$(group_state "$prefix" "$i")" -eq 1 ] || continue
    spec="$(group_spec "$prefix" "$i")"
    [ -n "$spec" ] || continue
    PLUGIN_WANTED="$PLUGIN_WANTED${PLUGIN_WANTED:+$'\n'}${spec%%|*}"
    spec="${spec#*|}"
    source="${spec%%|*}"; mkt="${spec#*|}"
    case "$seen" in
      *" $mkt "*) continue ;;
    esac
    seen="$seen$mkt "
    run_step "Marketplace: $source" add_marketplace "$source" "$mkt"
  done
  for (( i=0; i<n; i++ )); do
    [ "$(group_state "$prefix" "$i")" -eq 1 ] || continue
    spec="$(group_spec "$prefix" "$i")"
    [ -n "$spec" ] || continue
    plugin="${spec%%|*}"
    run_step "Plugin: $plugin" install_plugin_unless_conflict "$plugin"
  done
  rc=$?
  PLUGIN_WANTED=""; PLUGIN_VERDICTS=""   # a later step may change what these rest on
  return "$rc"
}


skills_selected_count() { group_selected_count SKILL; }

skills_set_all() { group_set_all SKILL "$1"; }

expand_skills_spec() { expand_group_spec SKILL "$1"; }

menu_label() {
  # A grouped row carries a live count, because "its 25 skills" stops being true the
  # moment someone opens the sub-picker and unticks one.
  local i="$1" idx prefix
  if idx="$(group_index_for "${MENU_KEYS[$i]}")"; then
    prefix="${GROUP_PREFIXES[$idx]}"
    # shellcheck disable=SC2059 # the template is ours, from GROUP_LABEL.
    printf "${GROUP_LABEL[$idx]}" \
      "$(group_selected_count "$prefix")" "$(group_count "$prefix")"
  else
    printf '%s' "${MENU_NAME[$i]}"
  fi
}

# --- Cursor picker -------------------------------------------------------------
# Up/Down move, Space toggles, Enter starts, Right opens a sub-picker. Operates on
# three parallel globals rather than bash 4.3 namerefs, so it still runs on older
# bash: callers fill PICK_LABEL/PICK_STATE/PICK_SUB and read PICK_STATE back.
PICK_LABEL=()
PICK_STATE=()
PICK_SUB=()
PICK_DEFAULT=()
PICK_TITLE=""
PICK_HINT=""
PICK_CURSOR=0
PICK_TOP=0
PICK_DRAWN=0
PICK_ACTION=""
PICK_STTY_SAVED=""
PICKER_FAILED=0

term_lines() {
  local n="${LINES:-}"
  [ -z "$n" ] && have tput && n="$(tput lines 2>/dev/null)"
  [ -z "$n" ] && n="$(stty size <&"$TTY_FD" 2>/dev/null | cut -d' ' -f1)"
  case "$n" in ''|*[!0-9]*) n=0 ;; esac
  printf '%d' "$n"
}

term_cols() {
  local n="${COLUMNS:-}"
  [ -z "$n" ] && have tput && n="$(tput cols 2>/dev/null)"
  [ -z "$n" ] && n="$(stty size <&"$TTY_FD" 2>/dev/null | cut -d' ' -f2)"
  case "$n" in ''|*[!0-9]*) n=80 ;; esac
  [ "$n" -lt 40 ] && n=40
  printf '%d' "$n"
}

picker_supported() {
  # Every one of these is a real terminal this script has to survive: a pipe with no
  # tty, a container without stty, TERM=dumb in a CI log, a 6-line tmux pane.
  [ "$NO_TTY" -eq 0 ] || return 1
  have stty || return 1
  case "${TERM:-}" in ""|dumb) return 1 ;; esac
  stty -g <&"$TTY_FD" >/dev/null 2>&1 || return 1
  [ "$(term_lines)" -ge 10 ] || return 1
  return 0
}

picker_raw_off() {
  [ -n "$PICK_STTY_SAVED" ] && stty "$PICK_STTY_SAVED" <&"$TTY_FD" 2>/dev/null
  PICK_STTY_SAVED=""
  printf '\033[?25h'
  trap - INT TERM EXIT
}

picker_raw_on() {
  PICK_STTY_SAVED="$(stty -g <&"$TTY_FD" 2>/dev/null)" || return 1
  # Without the trap, Ctrl-C in the menu leaves the terminal with echo off and the
  # cursor hidden, which reads as "the installer broke my shell".
  trap 'picker_raw_off; exit 130' INT TERM
  trap 'picker_raw_off' EXIT
  stty -echo -icanon min 1 time 0 <&"$TTY_FD" 2>/dev/null || { picker_raw_off; return 1; }
  printf '\033[?25l'
  return 0
}

picker_key() {
  local k rest wait=0.1
  IFS= read -rsn1 -u "$TTY_FD" k 2>/dev/null || { printf 'cancel'; return; }
  case "$k" in
    '')  printf 'enter'; return ;;
    ' ') printf 'space'; return ;;
  esac
  if [ "$k" = $'\033' ]; then
    # A lone Escape and the start of a CSI arrow sequence are the same first byte;
    # the short timeout is what tells them apart. bash 3.2 (stock macOS) takes whole
    # seconds only and fails on 0.1, which read as Escape: there a lone Escape waits 1s.
    [ "${BASH_VERSINFO[0]}" -ge 4 ] || wait=1
    rest=""
    IFS= read -rsn2 -t "$wait" -u "$TTY_FD" rest 2>/dev/null
    case "$rest" in
      '[A') printf 'up' ;;
      '[B') printf 'down' ;;
      '[C') printf 'right' ;;
      '[D') printf 'left' ;;
      '')   printf 'cancel' ;;
      *)    printf 'ignore' ;;
    esac
    return
  fi
  case "$k" in
    k|K) printf 'up' ;;
    j|J) printf 'down' ;;
    l|L) printf 'right' ;;
    h|H) printf 'left' ;;
    a|A) printf 'all' ;;
    n|N) printf 'clear' ;;
    d|D) printf 'defaults' ;;
    q|Q) printf 'cancel' ;;
    *)   printf 'ignore' ;;
  esac
}

picker_erase() {
  [ "$PICK_DRAWN" -gt 0 ] && printf '\033[%dA\033[J' "$PICK_DRAWN"
  PICK_DRAWN=0
}

pick_fit() {
  # Clip a line to the window width. Every line the picker prints goes through this:
  # one wrapped line makes the cursor-up count wrong and the next redraw smears over
  # whatever was above the menu.
  local text="$1" width="$2"
  if [ "${#text}" -gt "$width" ]; then
    printf '%s…' "${text:0:$((width-1))}"
  else
    printf '%s' "$text"
  fi
}

picker_draw() {
  local total=${#PICK_LABEL[@]} i mark cursor label avail cols width shown=0
  cols="$(term_cols)"
  width=$((cols - 9))
  # 2 title lines + 1 scroll line + 2 hint lines, plus a line of slack so a full
  # window never scrolls: scrolling would invalidate the cursor-up redraw below.
  avail=$(( $(term_lines) - 6 ))
  [ "$avail" -lt 3 ] && avail=3
  [ "$avail" -gt "$total" ] && avail=$total

  [ "$PICK_CURSOR" -lt "$PICK_TOP" ] && PICK_TOP="$PICK_CURSOR"
  [ "$PICK_CURSOR" -ge $((PICK_TOP + avail)) ] && PICK_TOP=$((PICK_CURSOR - avail + 1))
  [ "$PICK_TOP" -lt 0 ] && PICK_TOP=0
  [ $((PICK_TOP + avail)) -gt "$total" ] && PICK_TOP=$((total - avail))
  [ "$PICK_TOP" -lt 0 ] && PICK_TOP=0

  picker_erase
  local title
  title="$(pick_fit "$PICK_TITLE" "$width")"
  printf '\033[36m  %s\033[0m\n' "$title"
  # Sized from the fitted title, not the raw one - a clipped title with an
  # unclipped underline is exactly the wrap this function exists to prevent.
  printf '\033[36m  %s\033[0m\n' "$(printf '%*s' "${#title}" '' | tr ' ' '-')"
  for (( i=PICK_TOP; i<PICK_TOP+avail; i++ )); do
    mark=" "; cursor="  "
    [ "${PICK_STATE[$i]}" -eq 1 ] && mark="x"
    [ "$i" -eq "$PICK_CURSOR" ] && cursor="\033[36m>\033[0m "
    label="$(pick_fit "${PICK_LABEL[$i]}" "$width")"
    if [ "$i" -eq "$PICK_CURSOR" ]; then
      printf '  %b[%s] \033[1m%s\033[0m\n' "$cursor" "$mark" "$label"
    else
      printf '  %b[%s] %s\n' "$cursor" "$mark" "$label"
    fi
    shown=$((shown+1))
  done
  if [ "$total" -gt "$avail" ]; then
    printf '\033[90m  showing %d-%d of %d\033[0m\n' \
      "$((PICK_TOP+1))" "$((PICK_TOP+avail))" "$total"
  else
    printf '\n'
  fi
  local keys="↑↓ move   Space toggle   Enter start   A all   N none   D defaults   Q cancel"
  [ "$cols" -lt 84 ] && keys="↑↓ move  Space pick  Enter go  A/N/D  Q quit"
  printf '\033[90m  %s\033[0m\n' "$(pick_fit "$keys" "$width")"
  printf '\033[90m  %s\033[0m\n' "$(pick_fit "$PICK_HINT" "$width")"
  # 2 title lines + the rows + the scroll line + 2 hint lines. This number is what
  # the next redraw walks back up, so it has to match the printfs above exactly.
  PICK_DRAWN=$((2 + shown + 3))
}

picker_run() {
  # 0 = the user finished with it (PICK_ACTION says how), 2 = no usable terminal.
  local key i
  if ! picker_raw_on; then
    PICKER_FAILED=1
    return 2
  fi
  PICK_DRAWN=0
  PICK_ACTION=""
  while :; do
    picker_draw
    key="$(picker_key)"
    case "$key" in
      up)    [ "$PICK_CURSOR" -gt 0 ] && PICK_CURSOR=$((PICK_CURSOR-1)) ;;
      down)  [ "$PICK_CURSOR" -lt $(( ${#PICK_LABEL[@]} - 1 )) ] && PICK_CURSOR=$((PICK_CURSOR+1)) ;;
      space) PICK_STATE[$PICK_CURSOR]=$(( 1 - PICK_STATE[PICK_CURSOR] )) ;;
      all)   for i in "${!PICK_STATE[@]}"; do PICK_STATE[$i]=1; done ;;
      clear) for i in "${!PICK_STATE[@]}"; do PICK_STATE[$i]=0; done ;;
      defaults)
             for i in "${!PICK_STATE[@]}"; do PICK_STATE[$i]="${PICK_DEFAULT[$i]:-0}"; done ;;
      right)
             if [ "${PICK_SUB[$PICK_CURSOR]}" -eq 1 ]; then
               PICK_ACTION="submenu"; picker_erase; picker_raw_off; return 0
             fi ;;
      left)  PICK_ACTION="back"; picker_erase; picker_raw_off; return 0 ;;
      enter) PICK_ACTION="confirm"; picker_erase; picker_raw_off; return 0 ;;
      cancel) PICK_ACTION="cancel"; picker_erase; picker_raw_off; return 0 ;;
    esac
  done
}

pick_group_interactive() {
  # $1 is the index into the GROUP_* arrays. Restores the previous ticks on Q, so
  # backing out of a sub-picker cannot silently rewrite a selection.
  local idx="$1" prefix i n saved=()
  prefix="${GROUP_PREFIXES[$idx]}"
  n="$(group_count "$prefix")"
  PICK_LABEL=(); PICK_STATE=(); PICK_SUB=(); PICK_DEFAULT=()
  for (( i=0; i<n; i++ )); do
    PICK_LABEL+=("$(group_name "$prefix" "$i")")
    PICK_STATE+=("$(group_state "$prefix" "$i")")
    PICK_SUB+=(0)
    if [ "$prefix" = "COMMUNITY" ] && community_opt_in "$(group_key "$prefix" "$i")"; then
      PICK_DEFAULT+=(0)
    else
      PICK_DEFAULT+=(1)
    fi
    saved+=("$(group_state "$prefix" "$i")")
  done
  PICK_CURSOR=0; PICK_TOP=0
  PICK_TITLE="${GROUP_TITLE[$idx]}"
  PICK_HINT="Enter or ← to go back to the main menu   Q to discard these changes"
  if ! picker_run; then
    return 1
  fi
  if [ "$PICK_ACTION" = "cancel" ]; then
    for (( i=0; i<n; i++ )); do group_set "$prefix" "$i" "${saved[$i]}"; done
    return 0
  fi
  for (( i=0; i<n; i++ )); do group_set "$prefix" "$i" "${PICK_STATE[$i]}"; done
  return 0
}

pick_menu_interactive() {
  local i sub_idx parent_row menu_row=0
  while :; do
    PICK_LABEL=(); PICK_STATE=(); PICK_SUB=(); PICK_DEFAULT=()
    for i in "${!MENU_KEYS[@]}"; do
      PICK_LABEL+=("$(menu_label "$i")")
      PICK_DEFAULT+=("${MENU_DEFAULT[$i]}")
      if [ -n "${MENU_STATE[$i]:-}" ]; then
        PICK_STATE+=("${MENU_STATE[$i]}")
      else
        PICK_STATE+=("${MENU_DEFAULT[$i]}")
      fi
      if group_index_for "${MENU_KEYS[$i]}" >/dev/null; then PICK_SUB+=(1); else PICK_SUB+=(0); fi
    done
    PICK_TITLE="Select what to install"
    PICK_HINT="→ on a row marked > picks the individual items inside it"
    PICK_CURSOR="${menu_row:-0}"; PICK_TOP=0
    picker_run || return 1
    menu_row="$PICK_CURSOR"
    for i in "${!MENU_KEYS[@]}"; do MENU_STATE[$i]="${PICK_STATE[$i]}"; done
    case "$PICK_ACTION" in
      submenu)
        # Remember which main-menu row we descended from: pick_group_interactive runs
        # the same picker, so it overwrites PICK_CURSOR with the sub-picker's own row.
        parent_row="$PICK_CURSOR"
        sub_idx="$(group_index_for "${MENU_KEYS[$parent_row]}")" || continue
        pick_group_interactive "$sub_idx" || return 1
        # Opening a sub-picker is a statement of intent: tick the parent row so a
        # careful sub-selection is not silently thrown away by an unticked parent.
        [ "$(group_selected_count "${GROUP_PREFIXES[$sub_idx]}")" -gt 0 ] \
          && MENU_STATE[$parent_row]=1
        ;;
      cancel)
        SELECTED=""
        printf '\033[33m  Cancelled - nothing selected.\033[0m\n'
        return 0
        ;;
      *)
        SELECTED=""
        for i in "${!MENU_KEYS[@]}"; do
          [ "${MENU_STATE[$i]}" -eq 1 ] && selection_add "${MENU_KEYS[$i]}"
        done
        return 0
        ;;
    esac
  done
}

MENU_STATE=()
for _i in "${!MENU_KEYS[@]}"; do MENU_STATE+=("${MENU_DEFAULT[$_i]}"); done
unset _i

show_menu() {
  local i mark
  printf '\n\033[36m  Select what to install\033[0m\n'
  printf '\033[36m  ----------------------\033[0m\n'
  for i in "${!MENU_KEYS[@]}"; do
    mark=" "
    [ "${MENU_DEFAULT[$i]}" -eq 1 ] && mark="x"
    printf '  %2d  [%s]  %s\n' "$((i+1))" "$mark" "$(menu_label "$i")"
  done
  printf '\n\033[90m  [x] marks the default set.\033[0m\n'
  printf '\033[90m  A = all   D = defaults   N = none   or numbers like 1,3,7-9\033[0m\n'
  printf '\033[90m  Rows marked > hold several items; pick inside them with the arrow\033[0m\n'
  printf '\033[90m  keys, or non-interactively with --skills / --team / --community /\033[0m\n'
  printf '\033[90m  --plugins (names, numbers, all, none)\033[0m\n'
}

# CLDDEV-336: where shared_core allows it, installer_selection.py settles a flag-driven
# selection and, given it as $1, the answer typed at the numbered menu. Any doubt returns
# 1 before anything changes, so the code below stays.
shared_selection() {
  local plan tag name bits gi i n prefix
  local specs="" spec args=() differs='(^|[^0-9])0[0-9]|[0-9]{10}'
  local typed="$SELECT_SPEC" prefixes=("${GROUP_PREFIXES[@]}")
  # A typed answer says nothing about the groups: their ticks are already in this shell.
  if [ $# -gt 0 ]; then args+=("--answer=$1"); typed="$1"; prefixes=()
  elif [ "$SELECT_ALL" -eq 1 ]; then args+=(--all)
  elif [ -n "$SELECT_SPEC" ]; then args+=("--select=$SELECT_SPEC")
  elif [ "$NON_INTERACTIVE" -eq 1 ]; then args+=(--non-interactive)
  else return 1
  fi
  [ "$SKIP_BOOTSTRAP" -eq 1 ] && args+=(--skip-bootstrap)
  # Counted, not "${!prefixes[@]}": bash before 4.4 calls an empty array unset under 'set -u'.
  for (( gi=0; gi<${#prefixes[@]}; gi++ )); do
    eval "spec=\"\${GROUP_SPEC_${prefixes[$gi]}}\""
    [ -n "$spec" ] || continue
    args+=("--group=${GROUP_MENU_KEYS[$gi]}=$spec")
    specs="$specs $spec"
  done
  # A leading zero or a very long number is read differently here and in Python.
  [[ "$typed $specs" =~ $differs ]] && return 1
  # Anything else (quotes, '*') reaches the two differently, so it stays here.
  ( LC_ALL=C; case "$typed$specs" in *[!A-Za-z0-9\ ,._-]*) exit 1 ;; esac ) || return 1
  shared_core installer_selection.py || return 1
  plan="$("$SHARED_PYTHON" -I "$SHARED_HERE/installer_selection.py" \
    "$SHARED_HERE/install-prerequisites.sh" --plan "${args[@]}" </dev/null 2>/dev/null)" || return 1
  plan="${plan//$'\r'/}"
  [ "${plan##*$'\n'}" = "end" ] || return 1
  # Read it all before applying any of it: each record must fit this script's catalogue.
  while IFS=$'\t' read -r tag name bits; do
    case "$tag" in
      out|err|end) ;;
      row) case " ${MENU_KEYS[*]} " in *" $name "*) ;; *) return 1 ;; esac ;;
      pick)
        prefix=""
        for gi in "${!GROUP_MENU_KEYS[@]}"; do
          [ "${GROUP_MENU_KEYS[$gi]}" = "$name" ] && prefix="${GROUP_PREFIXES[$gi]}"
        done
        [ -n "$prefix" ] && [ "${#bits}" -eq "$(group_count "$prefix")" ] || return 1
        case "$bits" in *[!01]*) return 1 ;; esac ;;
      *) return 1 ;;
    esac
  done <<< "$plan"
  SELECTED=""
  while IFS=$'\t' read -r tag name bits; do
    case "$tag" in
      out)
        case "$name" in
          "    WARN: "*) warn "${name#    WARN: }" ;;
          *) printf '\033[90m%s\033[0m\n' "$name" ;;
        esac ;;
      err) warn "${name#    WARN: }" >&2 ;;
      row) selection_add "$name" ;;
      pick)
        for gi in "${!GROUP_MENU_KEYS[@]}"; do
          [ "${GROUP_MENU_KEYS[$gi]}" = "$name" ] || continue
          prefix="${GROUP_PREFIXES[$gi]}"
          n="${#bits}"
          for (( i=0; i<n; i++ )); do group_set "$prefix" "$i" "${bits:i:1}"; done
        done ;;
    esac
  done <<< "$plan"
}

select_install_items() {
  local answer="" gi prefix spec
  shared_selection && return 0
  # A --<group> spec is a non-interactive answer in its own right: it settles that
  # group's list before anything is drawn, so it composes with --all and
  # --non-interactive.
  for gi in "${!GROUP_PREFIXES[@]}"; do
    prefix="${GROUP_PREFIXES[$gi]}"
    eval "spec=\"\${GROUP_SPEC_${prefix}}\""
    [ -n "$spec" ] || continue
    expand_group_spec "$prefix" "$spec"
    printf '\033[90m%s from %s "%s" (%d of %d).\033[0m\n' \
      "${GROUP_NOUN[$gi]}" "${GROUP_FLAGS[$gi]}" "$spec" \
      "$(group_selected_count "$prefix")" "$(group_count "$prefix")"
  done

  if [ "$SELECT_ALL" -eq 1 ]; then
    SELECTED="$(all_keys)"
    printf '\033[90mSelecting every item (--all).\033[0m\n'
  elif [ -n "$SELECT_SPEC" ]; then
    SELECTED="$(expand_selection_spec "$SELECT_SPEC")"
    printf '\033[90mSelecting from --select "%s".\033[0m\n' "$SELECT_SPEC"
  elif [ "$NON_INTERACTIVE" -eq 1 ]; then
    SELECTED="$(default_keys)"
    printf '\033[90mSelecting the default set (--non-interactive).\033[0m\n'
  elif picker_supported && pick_menu_interactive; then
    SELECTION_INTERACTIVE=1
  else
    # Reached either because the terminal never supported raw input, or because it
    # stopped part-way through. The second case is why this is a fall-through and not
    # an else on picker_supported alone: a picker that dies mid-draw must land on the
    # numbered prompt, not on an empty selection that looks like the user chose none.
    [ "$PICKER_FAILED" -eq 1 ] && warn "the cursor menu could not run here - falling back to the numbered menu."
    SELECTION_INTERACTIVE=1
    show_menu
    read -r -p "  Select [D] " answer <&"$TTY_FD"
    answer="${answer:-D}"
    shared_selection "$answer" && return 0
    case "$answer" in
      [Aa]|[Aa][Ll][Ll])           SELECTED="$(all_keys)" ;;
      [Dd]|[Dd][Ee][Ff][Aa][Uu][Ll][Tt]|[Dd][Ee][Ff][Aa][Uu][Ll][Tt][Ss]) SELECTED="$(default_keys)" ;;
      [Nn]|[Nn][Oo][Nn][Ee])       SELECTED="" ;;
      *)                           SELECTED="$(expand_selection_spec "$answer")" ;;
    esac
  fi

  # A --<group> spec is also a statement that you want that row: naming plugins inside
  # a row that is off by default (--plugins crew) would otherwise print a tidy summary
  # and install nothing. Only when something in the group is actually ticked, so
  # '--plugins none' still means none - and never after the menu, where unticking the
  # row (or pressing Q) is a decision this must not quietly reverse.
  for gi in "${!GROUP_PREFIXES[@]}"; do
    [ "$SELECTION_INTERACTIVE" -eq 1 ] && break
    prefix="${GROUP_PREFIXES[$gi]}"
    eval "spec=\"\${GROUP_SPEC_${prefix}}\""
    [ -n "$spec" ] || continue
    [ "$(group_selected_count "$prefix")" -gt 0 ] || continue
    is_selected "${GROUP_MENU_KEYS[$gi]}" || {
      selection_add "${GROUP_MENU_KEYS[$gi]}"
      printf '\033[90mAlso selecting "%s" - %s names items inside it.\033[0m\n' \
        "${GROUP_MENU_KEYS[$gi]}" "${GROUP_FLAGS[$gi]}"
    }
  done

  if [ "$SKIP_BOOTSTRAP" -eq 1 ]; then
    # --skip-bootstrap predates the menu, where it meant "prerequisites and the CLI
    # only". Keep that meaning by intersecting the selection rather than replacing it.
    local i
    for i in "${!MENU_KEYS[@]}"; do
      case "${MENU_KEYS[$i]}" in
        prereqs|cli) ;;
        *) selection_drop "${MENU_KEYS[$i]}" ;;
      esac
    done
    printf '\033[90mNarrowed to prerequisites + CLI (--skip-bootstrap).\033[0m\n'
  fi
}

selection_count() {
  local i n=0
  for i in "${!MENU_KEYS[@]}"; do
    is_selected "${MENU_KEYS[$i]}" && n=$((n+1))
  done
  printf '%d' "$n"
}

show_selection() {
  local i n
  n="$(selection_count)"
  echo ""
  if [ "$n" -eq 0 ]; then
    printf '\033[33m  Nothing selected.\033[0m\n'
    return 0
  fi
  printf '\033[36m  Will install (%d item(s)):\033[0m\n' "$n"
  for i in "${!MENU_KEYS[@]}"; do
    is_selected "${MENU_KEYS[$i]}" && printf '    - %s\n' "$(menu_label "$i")"
  done
  # Spell out any sub-selection: a row that says "3 of 25" is not enough to review.
  local gi prefix picked total j
  for gi in "${!GROUP_MENU_KEYS[@]}"; do
    is_selected "${GROUP_MENU_KEYS[$gi]}" || continue
    prefix="${GROUP_PREFIXES[$gi]}"
    picked="$(group_selected_count "$prefix")"
    total="$(group_count "$prefix")"
    if [ "$picked" -eq 0 ]; then
      # Only this repo's own row registers its marketplace regardless; for the others
      # registration follows a ticked plugin, so an empty group installs and registers
      # nothing at all.
      if [ "${GROUP_MENU_KEYS[$gi]}" = "own-skills" ]; then
        warn "no ${GROUP_NOUN[$gi]} selected - the marketplace will be registered but nothing installed from it. Re-run with ${GROUP_FLAGS[$gi]} all to get them."
      else
        warn "no ${GROUP_NOUN[$gi]} selected - this item will install nothing and register no marketplace. Re-run with ${GROUP_FLAGS[$gi]} all to get them."
      fi
    elif [ "$picked" -lt "$total" ]; then
      printf '\033[36m      %s:\033[0m\n' "${GROUP_NOUN[$gi]}"
      for (( j=0; j<total; j++ )); do
        [ "$(group_state "$prefix" "$j")" -eq 1 ] && printf '        - %s\n' "$(group_key "$prefix" "$j")"
      done
    fi
  done
}

select_skillui_guide() {
  # Asked up front with the menu, like every other interactive answer, so the install
  # run itself stays unattended. The guide is printed at the end of the SkillUI step.
  local answer
  is_selected "skillui" || { printf '0'; return 0; }
  [ -n "$SKILLUI_GUIDE" ] && { printf '%s' "$SKILLUI_GUIDE"; return 0; }
  if [ "$NON_INTERACTIVE" -eq 1 ] || [ "$SELECT_ALL" -eq 1 ] || [ -n "$SELECT_SPEC" ]; then
    printf '1'; return 0
  fi
  printf '\n\033[36m  SkillUI extracts a design system from any URL into a folder\033[0m\n' >&2
  printf '\033[90m  Claude Code can build against. It ships a short quick start.\033[0m\n' >&2
  read -r -p "  Print the SkillUI quick start after installing? [Y/n] " answer <&"$TTY_FD"
  case "${answer:-Y}" in [Nn]*) printf '0' ;; *) printf '1' ;; esac
}

# --- notify skill setup -------------------------------------------------------
skill_selected() {
  # 'notify' is a sub-picker entry, not a top-level menu key, so is_selected() would
  # always say no. group_entry_selected looks it up in the skill catalog and only
  # counts it when this repo's marketplace row is itself ticked.
  group_entry_selected SKILL "$1"
}

notify_prereqs() {
  # Printed whether or not they opt into the config scaffold - a headless run should
  # still see what it owes. Callers inside $( ) must redirect this to stderr.
  printf '    Prerequisites:\n'
  printf '      1. Python 3.8+ on PATH. No pip packages - the scripts are stdlib only.\n'
  printf '      2. A Telegram bot: message @BotFather, send /newbot, keep the token.\n'
  printf '      3. Message your new bot once (it cannot open a chat with you first),\n'
  printf '         then run scripts/telegram_get_chat_id.py to read your chat_id.\n'
  printf '      4. export TELEGRAM_BOT_TOKEN=... in your shell - the config file only\n'
  printf '         names the env var, it never stores the token.\n'
  printf '      5. A config at ~/.config/notify/config.json (global) or ./.notify.json\n'
  printf '         (per project), holding telegram.chat_id.\n'
  printf '      6. Outbound HTTPS to api.telegram.org, and the bot in polling mode -\n'
  printf '         a webhook on the bot makes getUpdates return 409. One poller per bot.\n'
  printf '    Optional:\n'
  printf '      - topics mode (one thread per job): a forum supergroup with Topics on,\n'
  printf '        the bot an admin with Manage Topics, and notifyd.py kept running.\n'
  printf '        Bare free-text answers there also need Group Privacy off in BotFather;\n'
  printf '        button taps and reply-to work either way.\n'
  printf '      - email: backend smtp needs SMTP_USER/SMTP_PASS (an app password for\n'
  printf '        Gmail/M365); backend connector needs an M365 or Gmail MCP connector\n'
  printf '        and only works while a Claude session is driving.\n'
  printf '    Walkthroughs: references/get-bot-token.md, references/windows.md.\n'
}

select_notify_setup() {
  # Asked up front with the menu, like every other interactive answer. The prereq list
  # goes to stderr so only the 0/1 lands in the caller's command substitution.
  local answer
  skill_selected "notify" || { printf '0'; return 0; }
  printf '\n\033[36m  The notify skill pings your phone or inbox about a job - Telegram\033[0m\n' >&2
  printf '\033[90m  (two-way, so it can ask you a question and wait) or email.\033[0m\n' >&2
  notify_prereqs >&2
  if [ -n "$NOTIFY_SETUP" ]; then printf '%s' "$NOTIFY_SETUP"; return 0; fi
  if [ "$NON_INTERACTIVE" -eq 1 ] || [ "$SELECT_ALL" -eq 1 ] || [ -n "$SELECT_SPEC" ]; then
    printf '0'; return 0
  fi
  read -r -p "  Scaffold ~/.config/notify/config.json now? [y/N] " answer <&"$TTY_FD"
  case "${answer:-N}" in [Yy]*) printf '1' ;; *) printf '0' ;; esac
}

setup_notify() {
  # Deliberately writes no secrets: the config names TELEGRAM_BOT_TOKEN, the user
  # exports it. An existing config is never overwritten.
  local dir="$HOME/.config/notify" target="$dir/config.json" src="" py=""
  for py in python3 python; do have "$py" && break; py=""; done
  if [ -z "$py" ]; then
    warn "python3 is not on PATH - notify's scripts need it. Install it and re-run."
  else
    ok "python found at $(command -v "$py")"
  fi

  if [ -f "$target" ]; then
    skip "notify config already exists at $target - left as it is"
  else
    src="$(find "$(claude_config_root)/plugins" -path '*/notify/assets/config.example.json' -print -quit 2>/dev/null || true)"
    mkdir -p "$dir" || return 1
    if [ -n "$src" ] && [ -f "$src" ]; then
      cp "$src" "$target" || return 1
    else
      # Same key set as the skill's assets/config.example.json, but in 'dm' mode with a
      # placeholder chat_id: 'topics' would need a forum supergroup nobody has yet.
      cat > "$target" <<'JSON' || return 1
{
  "default_channel": "telegram",
  "telegram": { "bot_token_env": "TELEGRAM_BOT_TOKEN", "chat_id": "REPLACE_ME", "mode": "dm" },
  "dispatcher": { "enabled": false, "spool_dir": "~/.local/state/notify/spool", "close_topic_on_complete": true },
  "email": {
    "backend": "smtp", "to": "me@example.com", "from": "claude-jobs@example.com",
    "smtp": { "provider": "gmail", "username_env": "SMTP_USER", "password_env": "SMTP_PASS" }
  },
  "events": { "complete": true, "error": true, "question": true, "info": true },
  "reply": { "enabled": true, "timeout_seconds": 3600 }
}
JSON
    fi
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "wrote a starter config to $target"
  fi

  printf '\n\033[36m    Finish notify setup\033[0m\n'
  printf '    1. @BotFather -> /newbot -> copy the token, then:\n'
  printf '         export TELEGRAM_BOT_TOKEN="123456789:AAE..."\n'
  printf '    2. Message your bot once, then run telegram_get_chat_id.py and put the\n'
  printf '       printed chat_id into telegram.chat_id in %s\n' "$target"
  printf '    3. Test it:  python notify.py -e info -m "hello" --dry-run\n'
  printf '    Or let Claude do the whole thing for you: run /notify-setup in a session.\n'
  return 0
}

# --- Selection ----------------------------------------------------------------
select_install_items
show_selection

if [ "$(selection_count)" -eq 0 ]; then
  printf '\n\033[33mNothing to do.\033[0m\n'
  exit 0
fi

if [ "$DRY_RUN" -eq 1 ]; then
  printf '\n\033[33m--dry-run: stopping here. Nothing was installed.\033[0m\n'
  exit 0
fi

# 'sudo bash install-prerequisites.sh' looks like the obvious way to satisfy "needs root
# or sudo" on the first menu row, and it is the one way to get nothing: sudo points HOME
# at root's, so every marketplace, plugin, skill and uv tool below lands in /root and
# the account that typed the command finds Claude Code empty, after a run that reported
# success. 'sudo -E' used to be the workaround; sudo-rs (Ubuntu 25.10+) ignores it:
#     sudo: preserving the entire environment is not supported, '-E' is ignored
# Said before the first install and again in the summary, because between the two sit
# several thousand lines of package-manager output. A warning, not a refusal: installing
# for root on purpose is legitimate, and only the person at the keyboard knows which.
sudo_home_warning() {
  [ "$(id -u 2>/dev/null || true)" = "0" ] || return 0
  [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ] || return 0
  warn "running as root through sudo: plugins, marketplaces, skills and per-user tools are being installed for root (HOME=$HOME), NOT for '$SUDO_USER'. To install them for '$SUDO_USER', run this script as that user without sudo - it elevates the individual commands that need it."
}
sudo_home_warning

SKILLUI_GUIDE="$(select_skillui_guide)"
NOTIFY_SETUP="$(select_notify_setup)"

# --- 1. OS packages: only what's actually missing ----------------------------
install_packages() {
  local mgr="" missing=()
  if   have apt-get; then mgr=apt
  elif have dnf;     then mgr=dnf
  elif have yum;     then mgr=yum
  elif have pacman;  then mgr=pacman
  elif have zypper;  then mgr=zypper
  elif have apk;     then mgr=apk
  else
    warn "No supported package manager found (apt-get/dnf/yum/pacman/zypper/apk). Install git, nodejs, npm, and python manually."
    return 1
  fi

  # component:probe -> package name per manager
  local -a components=(git node npm python3 pip3)
  local comp pkg
  for comp in "${components[@]}"; do
    if have "$comp"; then
      skip "$comp already present ($(command -v "$comp"))"
      continue
    fi
    case "$comp:$mgr" in
      git:*)            pkg=git ;;
      node:pacman)      pkg=nodejs ;;
      node:*)           pkg=nodejs ;;
      npm:*)            pkg=npm ;;
      python3:pacman)   pkg=python ;;
      python3:apk)      pkg=python3 ;;
      python3:*)        pkg=python3 ;;
      pip3:pacman)      pkg=python-pip ;;
      pip3:apk)         pkg=py3-pip ;;
      pip3:*)           pkg=python3-pip ;;
      *)                pkg="$comp" ;;
    esac
    missing+=("$pkg")
  done

  if [ ${#missing[@]} -eq 0 ]; then
    ok "all base packages already installed - nothing to do"
    return 0
  fi

  step "Installing missing packages: ${missing[*]}"
  case "$mgr" in
    apt)    as_root apt-get update -y && as_root apt-get install -y "${missing[@]}" ;;
    dnf)    as_root dnf install -y "${missing[@]}" ;;
    yum)    as_root yum install -y "${missing[@]}" ;;
    pacman) as_root pacman -Sy --noconfirm "${missing[@]}" ;;
    zypper) as_root zypper install -y "${missing[@]}" ;;
    apk)    as_root apk add --no-cache "${missing[@]}" ;;
  esac
  local rc=$?
  [ $rc -eq 0 ] && COUNT_INSTALLED=$((COUNT_INSTALLED+${#missing[@]}))
  return $rc
}
if is_selected "prereqs"; then
  run_step "Install git, nodejs, npm, python (missing only)" install_packages
fi

# --- 1b. Python and Rust, both required --------------------------------------
# Not a menu row: every run that installs anything needs both, so this runs whatever was
# selected, and the run stops here when either cannot be provided. What is already there
# is only reported. Everything comes from the platform's package manager, or for Rust
# from rustup's own installer, pinned below (rustup then fetches the toolchain itself,
# checked against its own manifest); no download is piped into a shell. The .ps1 has the
# same steps in the same order with the same wording.
REQUIRED_PYTHON="3.8"
REQUIRED_RUST="1.85"      # the first release that builds edition 2024
RUST_TOOLCHAIN="1.101.0"  # the channel in rust-toolchain.toml, in rust/crew-hook or plugin/crew/hooks/native/crew-hook
# rustup's installer, for when the package manager has no rustup. To move the pin: take
# the version from https://static.rust-lang.org/rustup/release-stable.toml, download
# rustup/archive/<version>/<target>/rustup-init for every target here and in the .ps1,
# and record the sha256 of each file. Both scripts pin the same version.
RUSTUP_VERSION="1.29.4"
RUSTUP_SHA256="
x86_64-unknown-linux-gnu dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13
aarch64-unknown-linux-gnu 62688ed6e38d7331725d3d7d6029811188350be85d74f07f6edf22929a8a9125
x86_64-unknown-linux-musl a397e77f0ad7c5238e11a33ac1b3dfe93afe226fe58eea5193b137046c9e1fce
aarch64-unknown-linux-musl d1a89ace81f633bc00a712e34a95fb4131609ac7f1f1719657742709b18116c7
x86_64-apple-darwin f97e49b1b02ec47930267463c8f1167971e1cef8b664ef98eabb891cdd420d40
aarch64-apple-darwin 217d1f3386b158fa54c14e234bf59b060abfb955d511e2603e94ace0467796f8
"
LINKER_NOTE=""

required_manager() {
  local mgr
  for mgr in apt-get dnf yum pacman zypper apk brew; do
    have "$mgr" && { printf '%s' "$mgr"; return 0; }
  done
  return 1
}

required_install() {
  # $1 the manager, the rest are packages. </dev/null: under 'curl | bash' stdin is the
  # rest of this script.
  local mgr="$1"; shift
  step "Installing with $mgr: $*"
  case "$mgr" in
    # A repository that fails to refresh is not fatal: the package may still be there.
    apt-get) as_root apt-get update -y </dev/null || warn "apt-get update failed - trying the install anyway."
             as_root apt-get install -y "$@" </dev/null ;;
    dnf)     as_root dnf install -y "$@" </dev/null ;;
    yum)     as_root yum install -y "$@" </dev/null ;;
    # No '-Sy': that is a partial upgrade (see install_pipx_package).
    pacman)  as_root pacman -S --needed --noconfirm "$@" </dev/null ;;
    zypper)  as_root zypper install -y "$@" </dev/null ;;
    apk)     as_root apk add --no-cache "$@" </dev/null ;;
    brew)    brew install "$@" </dev/null ;;
  esac
}

version_at_least() {
  # $1 a version, $2 a MAJOR.MINOR. Anything that is not a version is not new enough.
  local major minor rest="${1#*.}"
  major="${1%%.*}"; minor="${rest%%.*}"
  case "$1" in *.*) ;; *) return 1 ;; esac
  case "$major$minor" in ''|*[!0-9]*) return 1 ;; esac
  [ "$major" -gt "${2%%.*}" ] && return 0
  [ "$major" -eq "${2%%.*}" ] && [ "$minor" -ge "${2#*.}" ]
}

working_python() {
  # Runs each candidate: a name on PATH is not proof that it starts or is new enough.
  local p ver old=""
  for p in python3 python py; do
    have "$p" || continue
    ver="$("$p" -I -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' </dev/null 2>/dev/null)" || continue
    ver="${ver%$'\r'}"
    [[ "$ver" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
    version_at_least "$ver" "$REQUIRED_PYTHON" && { printf '%s %s' "$p" "$ver"; return 0; }
    [ -n "$old" ] || old="$p $ver"
  done
  printf '%s' "$old"
  return 1
}

python_failure() {
  if [ -z "$1" ]; then
    warn "$2 Get Python from https://www.python.org/downloads/."
    return
  fi
  warn "$1 is older than Python $REQUIRED_PYTHON. This script does not replace it."
  warn "On RHEL, Rocky or Alma 8, run 'dnf install python3.12'. On openSUSE Leap 15, run 'zypper install python311'. Otherwise get Python from https://www.python.org/downloads/."
  warn "Make the new Python available as python3 ahead of the old one on PATH (for example, symlink it as ~/.local/bin/python3 with ~/.local/bin first on PATH) and re-run."
}

ensure_python() {
  local found mgr pkg=python3
  if found="$(working_python)"; then skip "Python already installed ($found)"; return 0; fi
  if ! mgr="$(required_manager)"; then
    python_failure "$found" "no supported package manager found - install Python $REQUIRED_PYTHON or later yourself."
    return 1
  fi
  [ "$mgr" = pacman ] && pkg=python
  required_install "$mgr" "$pkg"
  hash -r 2>/dev/null || true
  if ! found="$(working_python)"; then
    python_failure "$found" "no Python $REQUIRED_PYTHON or later runs after trying to install it with $mgr."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "Python installed ($found)"
}

RUST_BIN=""     # the directory rust_on_path had to add
RUST_FOUND=""
rust_on_path() {
  # Puts a Rust that is not on this shell's PATH there; 1 when it found none. A rustup
  # goes ahead of a distribution's own Rust, which may be too old. Homebrew keeps rustup
  # apart. Root never gets a directory another user can write (see uv_home_is_safe).
  local dir
  if have rustup || ! uv_home_is_safe; then return 1; fi
  for dir in "${CARGO_HOME:-$HOME/.cargo}/bin" "$(have brew && brew --prefix rustup 2>/dev/null)/bin"; do
    if [ -x "$dir/rustup" ] || { [ -x "$dir/cargo" ] && ! have cargo && ! have rustc; }; then
      RUST_BIN="$dir"; export PATH="$dir:$PATH"
      hash -r 2>/dev/null || true
      return 0
    fi
  done
  return 1
}

rust_version() {
  # Both have to run: rustup's proxies are on PATH even when no toolchain is installed.
  local out
  cargo --version </dev/null >/dev/null 2>&1 || return 1
  out="$(rustc --version </dev/null 2>/dev/null)" || return 1
  out="${out#rustc }"
  printf '%s' "${out%% *}"
}

rust_usable() {
  if RUST_FOUND="$(rust_version)" && version_at_least "$RUST_FOUND" "$REQUIRED_RUST"; then return 0; fi
  # An older default is the user's choice; the toolchain this repo pins is enough.
  if have rustup && rustup run "$RUST_TOOLCHAIN" cargo --version </dev/null >/dev/null 2>&1; then
    RUST_FOUND="$RUST_TOOLCHAIN, a rustup toolchain that is not the default"
    return 0
  fi
  return 1
}

rust_ready() {
  # What is on PATH comes first; looking further is only for when that is not enough.
  hash -r 2>/dev/null || true
  rust_usable && return 0
  rust_on_path && rust_usable
}

rustup_target() {
  # The pinned build for this machine; 1 when there is none.
  local cpu libc
  case "$(uname -m)" in
    x86_64|amd64)  cpu=x86_64 ;;
    aarch64|arm64) cpu=aarch64 ;;
    *) return 1 ;;
  esac
  case "$(uname -s)" in
    Darwin) printf '%s-apple-darwin' "$cpu" ;;
    Linux)  libc="$(ldd --version </dev/null 2>&1)"  # musl's prints this and exits 1
            case "$libc" in
              *musl*) printf '%s-unknown-linux-musl' "$cpu" ;;
              *)      printf '%s-unknown-linux-gnu' "$cpu" ;;
            esac ;;
    *) return 1 ;;
  esac
}

run_rustup_init() {
  "$1" -y --no-modify-path --profile minimal --default-toolchain "$RUST_TOOLCHAIN" </dev/null
}

download_rustup() {
  # rustup's own installer: fetched to a file, checked against the pin, and only then run.
  local target url want got dir rc=1
  if ! target="$(rustup_target)"; then
    warn "no pinned rustup installer for this machine ($(uname -s) $(uname -m))."
    return 1
  fi
  url="https://static.rust-lang.org/rustup/archive/$RUSTUP_VERSION/$target/rustup-init"
  want="${RUSTUP_SHA256#*"$target "}"
  want="${want%%[!0-9a-f]*}"
  if ! have curl && ! have wget; then
    warn "cannot download rustup's installer: neither curl nor wget is on PATH."
    return 1
  fi
  if ! dir="$(mktemp -d)"; then
    warn "could not create a temporary directory to download rustup's installer into."
    return 1
  fi
  step "Downloading rustup's installer: $url"
  # The file has to be called rustup-init: it decides what to be from its own name.
  if have curl; then
    curl --proto '=https' --proto-redir '=https' -LsSf "$url" -o "$dir/rustup-init" </dev/null && rc=0
  else
    wget --https-only -nv -O "$dir/rustup-init" "$url" </dev/null && rc=0
  fi
  if [ "$rc" -ne 0 ]; then
    warn "could not download $url."
  elif ! got="$(uv_sha256_of "$dir/rustup-init")"; then
    rc=1
    warn "cannot verify rustup's installer: its sha256 could not be computed. Refusing to run it."
  elif [ "$got" != "$want" ]; then
    rc=1
    warn "sha256 MISMATCH on rustup's installer $RUSTUP_VERSION - refusing to run it. Expected $want, got $got. Either the pin in this script is stale or what $url served is not what was pinned."
  else
    chmod +x "$dir/rustup-init" && run_rustup_init "$dir/rustup-init"
    rc=$?
  fi
  rm -rf "$dir"
  return "$rc"
}

ensure_rust() {
  local mgr=""
  if rust_ready; then skip "Rust already installed ($RUST_FOUND)"; return 0; fi
  if ! uv_home_is_safe; then
    warn "not installing Rust: this is running as root with HOME=$HOME, which root does not own. Rust is installed in the home directory. Run this script as your own user, without sudo."
    return 1
  fi
  if ! have rustup; then
    # Installing rustup beside another Rust makes some package managers remove that one.
    if have rustc || have cargo; then
      warn "a Rust that rustup does not manage is installed (version: ${RUST_FOUND:-could not tell}) and is not a working $REQUIRED_RUST or later. This script does not replace it: update it, remove it, or install rustup beside it from https://rustup.rs, and re-run."
      return 1
    fi
    if ! mgr="$(required_manager)"; then
      warn "no supported package manager found."
    elif required_install "$mgr" rustup; then
      hash -r 2>/dev/null || true
      # Fedora and Alpine package the installer, not rustup itself.
      if ! have rustup && have rustup-init; then run_rustup_init rustup-init; fi
    else
      # RHEL and openSUSE Leap have no rustup package, but do have a cargo.
      case "$mgr" in dnf|yum|zypper) required_install "$mgr" cargo ;; esac
    fi
    # Debian 12 and Ubuntu 22.04 have neither.
    if ! rust_ready && ! have rustup; then download_rustup; fi
  fi
  if ! rust_ready && have rustup; then
    rustup toolchain install "$RUST_TOOLCHAIN" --profile minimal </dev/null
    # Only where there is no default that runs: an existing default is left alone.
    rust_version >/dev/null || rustup default "$RUST_TOOLCHAIN" </dev/null
  fi
  if ! rust_ready; then
    warn "no Rust $REQUIRED_RUST or later runs after trying to install it${mgr:+ with $mgr} and with rustup's own installer. Install it yourself from https://rustup.rs."
    return 1
  fi
  [ -z "$RUST_BIN" ] || persist_path_entry "$RUST_BIN"
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "Rust installed ($RUST_FOUND)"
}

linker_ready() {
  # macOS always has a /usr/bin/cc: a placeholder that only opens an install dialog until
  # the command line tools are there. Asking xcode-select does not open it.
  have cc || return 1
  [ "$(uname -s)" != Darwin ] || xcode-select -p </dev/null >/dev/null 2>&1
}

ensure_linker() {
  # Never stops the run: Rust is there, only building with it is not possible yet.
  local mgr
  if linker_ready; then skip "C linker already installed ($(command -v cc))"; return 0; fi
  if mgr="$(required_manager)" && [ "$mgr" != brew ]; then
    case "$mgr" in
      apt-get) required_install "$mgr" gcc libc6-dev ;;
      apk)     required_install "$mgr" gcc musl-dev ;;
      *)       required_install "$mgr" gcc ;;
    esac
    hash -r 2>/dev/null || true
    if linker_ready; then
      COUNT_INSTALLED=$((COUNT_INSTALLED+1))
      ok "C linker installed ($(command -v cc))"
      return 0
    fi
  fi
  LINKER_NOTE="Rust cannot build anything yet: no working C linker ('cc') was found. Install your platform's C compiler (gcc, or 'xcode-select --install' on macOS)."
  warn "$LINKER_NOTE"
}

# The calls. scripts/_test/installer-requirements.py runs this whole section.
MISSING_REQUIRED=()
run_step "Required: Python $REQUIRED_PYTHON or later" ensure_python || MISSING_REQUIRED+=("Python")
run_step "Required: Rust $REQUIRED_RUST or later" ensure_rust || MISSING_REQUIRED+=("Rust")
if [ ${#MISSING_REQUIRED[@]} -gt 0 ]; then
  printf '\n\033[31mStopping: Python and Rust are both required. Missing: %s. Nothing after this step was installed. Install what is missing and re-run.\033[0m\n' \
    "${MISSING_REQUIRED[*]}" >&2
  exit 1
fi
run_step "Required: a C linker for Rust" ensure_linker

# --- 2. Claude Code CLI ------------------------------------------------------
claude_local_version() {
  # 'claude --version' prints '2.1.226 (Claude Code)', and anything wrapping it (a
  # proxy, a shell function) can print a banner first - take the last line and its
  # leading semver rather than the whole string.
  claude --version 2>/dev/null | tail -n 1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n 1
}

version_lt() {
  # True when $1 is strictly older than $2. 'sort -V' does the comparison so a
  # prerelease or a two-component version does not have to be special-cased.
  [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n 1)" = "$1" ]
}

claude_from_npm() {
  # Claude Code also ships a native installer. Reading the version tells us nothing
  # about which one put it there, and 'npm install -g' onto a native install lays a
  # second copy down beside the first. Only npm-owned installs get updated here.
  have npm || return 1
  npm ls -g --depth=0 @anthropic-ai/claude-code >/dev/null 2>&1
}

update_claude_cli() {
  # Runs when claude is already present. Never returns non-zero: a failed *update*
  # leaves an installed, working CLI behind, same reasoning as install_plugin.
  local local_ver latest
  local_ver="$(claude_local_version)"
  if [ -z "$local_ver" ]; then
    warn "could not read the installed Claude Code version - skipping the update check."
    return 0
  fi
  if [ "$NO_UPDATE" -eq 1 ]; then
    skip "Claude Code $local_ver installed (--no-update set, not checking for a newer one)"
    return 0
  fi
  if ! have npm; then
    warn "npm not found on PATH - cannot check whether Claude Code $local_ver is current."
    return 0
  fi
  latest="$(npm view @anthropic-ai/claude-code version 2>/dev/null | tr -d '[:space:]')"
  if [ -z "$latest" ]; then
    warn "could not reach the npm registry - skipping the Claude Code update check."
    return 0
  fi
  if ! version_lt "$local_ver" "$latest"; then
    # Equal, or local is *ahead* - a prerelease, or a dist-tag that has moved back.
    # Installing @latest there would be a downgrade.
    skip "Claude Code $local_ver is up to date (npm latest: $latest)"
    return 0
  fi
  if ! claude_from_npm; then
    warn "Claude Code $local_ver -> $latest available, but this install did not come from npm ($(command -v claude)) - update it the way you installed it."
    return 0
  fi
  step "Claude Code $local_ver -> $latest available"
  npm_install_global @anthropic-ai/claude-code@latest || { warn "the Claude Code update failed - keeping $local_ver."; return 0; }
  COUNT_UPDATED=$((COUNT_UPDATED+1))
  ok "Claude Code updated $local_ver -> $(claude_local_version)"
}

install_claude_cli() {
  if ! have npm; then
    warn "npm not found on PATH - cannot install Claude Code CLI."
    return 1
  fi
  if have claude; then
    update_claude_cli
    return 0
  fi
  npm_install_global @anthropic-ai/claude-code
  local rc=$?
  [ $rc -eq 0 ] && COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  return $rc
}

export_claude_path() {
  local npm_prefix bin_dir
  npm_prefix="$(npm config get prefix)"
  bin_dir="${npm_prefix}/bin"
  export PATH="${bin_dir}:${PATH}"
  persist_path_entry "$bin_dir"

  if have claude; then
    ok "claude resolved at $(command -v claude)"
  else
    warn "claude not found on PATH in this shell - run 'source ~/.bashrc' (or open a new shell)."
  fi
}

if is_selected "cli"; then
  run_step "Install Claude Code CLI" install_claude_cli
  run_step "Export Claude Code CLI path" export_claude_path
fi

# Everything from here to the MCP servers needs the claude CLI on PATH.
CLAUDE_ITEMS="own-skills team find-skills community claude-code-setup supabase repo-plugins skill-sets"
NEEDS_CLAUDE=0
for key in $CLAUDE_ITEMS; do
  is_selected "$key" && NEEDS_CLAUDE=1
done

if [ "$NEEDS_CLAUDE" -eq 1 ] && ! claude_available; then
  step "Skipping marketplace/plugin items"
  warn "claude is not on PATH in this shell - run 'source ~/.bashrc' and re-run to install them."
  for key in $CLAUDE_ITEMS; do selection_drop "$key"; done
fi

load_marketplaces
load_plugins

# --- Skill-level Python dependencies -----------------------------------------
# `claude plugin install` copies a skill's files and nothing else. So a skill whose
# scripts import third-party packages - doc-builder needs python-docx, PyMuPDF,
# Pillow, numpy and (on Windows) pywin32 - installed "successfully" and then failed
# on the first document with ModuleNotFoundError. Neither this script nor its
# PowerShell half had ever run a skill's requirements.txt or its preflight: grep for
# either name returned zero hits outside comments, on every OS.
#
# What this does, and what it deliberately does NOT do. It RUNS each selected skill's
# own scripts/preflight.py in that script's REPORT-ONLY mode - no --install, and
# stdin closed so its confirm() prompt cannot fire - then reprints what is missing on
# STDERR with the exact command to fix it. It installs nothing, for two reasons that
# are separate and both sufficient:
#
#   1. PEP 668. On Debian 12+, Ubuntu 23.04+, Fedora 38+ and friends the interpreter
#      carries an EXTERNALLY-MANAGED marker and `pip install --user` exits 1. This
#      script already refuses to pass --break-system-packages for uv (see the long
#      comment above ensure_uv); overriding a distribution's own guard to install a
#      document library is no more this script's call to make than it was there.
#   2. `preflight.py --venv` WOULD succeed under PEP 668, and is still the wrong
#      thing here: it installs into <skill>/.venv and prints "run the scripts with
#      this interpreter". Nothing makes that happen - the skill names the venv as an
#      option, not as its default - so the packages would be installed, unused, and
#      the skill would still fail while this step reported success. That is this
#      repo's named recurring bug, an unknown collapsing into the safe-looking value,
#      and it is exactly why this step reports instead of installing.
#
# It never fails the run. A dependency the operator has to choose how to install is
# not a failure of the skill install, and burying the report in a failed step would
# make it harder to read, not easier.
# Same stream and same shape as mcp_warn, and separate from it only so a reader
# grepping for one is not shown the other's call sites.
preflight_warn() { printf '    \033[33mWARN:\033[0m %s\n' "$1" >&2; }

resolve_python() {
  # python3, then python, then py. Git Bash on Windows ships without python3, and
  # the caller WARNS on a failure here rather than carrying on with an empty string -
  # a silently absent interpreter is how a check ends up reporting that it ran.
  local p
  for p in python3 python py; do
    have "$p" && { printf '%s' "$p"; return 0; }
  done
  return 1
}

skill_preflight_path() {
  # The INSTALLED copy, wherever `claude plugin install` put it - the cache path
  # carries the version ("<mkt>/<skill>/1.2.1/scripts/preflight.py") and is not worth
  # reconstructing, so it is searched for, the same way setup_notify searches for
  # notify's config.example.json. The cache is preferred over the marketplace clone
  # because the cache is the copy Claude actually runs.
  local skill="$1" root hit
  root="$(claude_config_root)/plugins"
  for hit in "$root/cache" "$root"; do
    [ -d "$hit" ] || continue
    hit="$(find "$hit" -name preflight.py -path "*/$skill/*" -print -quit 2>/dev/null || true)"
    [ -n "$hit" ] && { printf '%s' "$hit"; return 0; }
  done
  return 1
}

run_skill_preflights() {
  local py="" i key pf rc n=0 out
  out="$(mktemp 2>/dev/null)" || out=""
  if [ -z "$out" ]; then
    preflight_warn "could not create a temporary file - skipping the skill dependency preflights. Check that TMPDIR exists and is writable."
    return 0
  fi
  for (( i=0; i<${#SKILL_KEYS[@]}; i++ )); do
    [ "${SKILL_STATE[$i]}" -eq 1 ] || continue
    key="${SKILL_KEYS[$i]}"
    pf="$(skill_preflight_path "$key")" || continue
    n=$((n+1))
    if [ -z "$py" ]; then
      py="$(resolve_python)" || {
        preflight_warn "none of python3, python or py is on PATH, so '$key' and every other skill's Python dependencies are UNCHECKED - not absent, unchecked. Install Python 3 and re-run this script, or run '$pf' by hand."
        rm -f "$out"
        return 0
      }
    fi
    # </dev/null is load-bearing: preflight.py offers to install what is missing and
    # its confirm() reads stdin. With no tty it returns false, but under `curl | bash`
    # fd 0 is the rest of THIS SCRIPT, and the prompt would eat the next line of it.
    "$py" "$pf" </dev/null >"$out" 2>&1
    rc=$?
    case "$rc" in
      0)
        # The "already installed" branch. Idempotent by construction: this step reads
        # the machine and writes nothing, so a second run says the same thing.
        skip "$key: Python dependencies already satisfied"
        ;;
      3)
        # preflight.py's own exit code for "packages are missing and I did not
        # install them". Its report goes to stderr with the skill named, because the
        # alternative - a line on stdout in the middle of a 34-skill install - is the
        # silence this step exists to end.
        preflight_warn "$key: Python dependencies are MISSING. This script does not install them; see reason 1 and 2 in the comment above run_skill_preflights."
        sed -n 's/^  MISSING */        missing: /p' "$out" >&2
        # Option (a) has no PowerShell counterpart and the .ps1 half's list starts at
        # (b) for that reason - there is no distribution package manager there to
        # name. The other two options are worded identically in both halves.
        preflight_warn "$key: fix it with ONE of - (a) your distribution's own packages, e.g. 'sudo apt install python3-docx python3-numpy python3-pil python3-fitz'; (b) a virtual environment the skill owns: '$py \"$pf\" --venv', then run its scripts with the interpreter it names; or (c) '$py -m pip install --user -r \"$(dirname "$(dirname "$pf")")/requirements.txt\"', which fails on a PEP 668 host unless you add --break-system-packages, which this script will not do for you."
        ;;
      *)
        preflight_warn "$key: its preflight exited $rc, so its Python dependencies are UNCHECKED - not absent, unchecked. Its last lines were:"
        tail -n 5 "$out" | sed 's/^/        /' >&2
        ;;
    esac
  done
  rm -f "$out"
  [ "$n" -gt 0 ] || skip "no selected skill ships a scripts/preflight.py - nothing to check"
  return 0
}

# --- 3. This repo's own marketplace and skills -------------------------------
if is_selected "own-skills"; then
  # Registered up front rather than left to install_group, so ticking zero skills still
  # leaves the marketplace available to browse with /plugin - which is what the warning
  # below promises. install_group is told about it so it is not added twice.
  run_step "Add this repo as a Claude Code marketplace" \
    add_marketplace "mbadali25/useful-claude-add-ons" "useful-claude-add-ons"

  # The catalog itself lives in SKILL_KEYS next to the menu; only the ticked ones get
  # installed, so --skills and the sub-picker both land here.
  if [ "$(skills_selected_count)" -eq 0 ]; then
    warn "no skills selected from this repo - marketplace registered, nothing installed. Re-run with --skills all to get them."
  fi
  install_group SKILL "useful-claude-add-ons"

  # notify is the one skill with machine-level setup (a config file and a bot token),
  # so it gets a post-install step when the user asked for it up front.
  if [ "$NOTIFY_SETUP" = "1" ] && skill_selected "notify"; then
    run_step "Set up the notify skill" setup_notify
  fi

  # After the install, never before: a preflight reads the copy that landed.
  run_step "Check skill Python dependencies (report only - installs nothing)" \
    run_skill_preflights
fi

# --- 4. Team marketplaces and plugins ----------------------------------------
# The catalog is TEAM_KEYS/TEAM_SPEC next to the menu, so -> on the row (or --team)
# narrows it. Each entry names its own marketplace: superpowers comes from
# anthropics/claude-plugins-official rather than obra's own marketplace, because
# install_plugin detects on the bare name - a machine that already had superpowers
# from the official marketplace would otherwise end up with an orphaned
# 'superpowers-marketplace' registration plus a second, disabled copy. Only the
# marketplaces behind a ticked plugin get registered, and add_marketplace is a no-op
# when one is already present.
if is_selected "team"; then
  if [ "$(group_selected_count TEAM)" -eq 0 ]; then
    warn "no team plugins selected - nothing installed for this item, and no marketplace registered."
  fi
  install_group TEAM
fi

# --- 5. find-skills ----------------------------------------------------------
install_find_skills() {
  local dir present=0
  dir="$(claude_skills_dir)/find-skills"
  user_skill_installed "find-skills" && present=1
  if [ "$present" -eq 1 ] && [ "$NO_UPDATE" -eq 1 ]; then
    skip "find-skills already installed at $dir (--no-update set)"
    return 0
  fi
  # '--global --yes' go to the skills CLI (the '-y' before 'skills' is npx's own). Without
  # --global it installs into ./.claude/skills of whatever directory the script was run
  # from, exits 0, and the check below fails everywhere but $HOME; without --yes it
  # prompts. --global follows CLAUDE_CONFIG_DIR, the same root claude_skills_dir uses.
  # </dev/null because it reads stdin, which on the piped path is this script.
  npx -y skills add vercel-labs/skills --skill find-skills --agent claude-code --global --yes </dev/null || return 1
  if ! user_skill_installed "find-skills"; then
    warn "the installer finished but '$dir/SKILL.md' was not created - see the output above."
    return 1
  fi
  if [ "$present" -eq 1 ]; then
    ok "find-skills re-installed (now current)"
  else
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "installed find-skills to $dir"
  fi
}
if is_selected "find-skills"; then
  run_step "Skill: find-skills (vercel-labs/skills)" install_find_skills
fi

# --- 6. Community marketplaces and plugins -----------------------------------
# The catalog is COMMUNITY_KEYS/COMMUNITY_SPEC next to the menu, so -> on the row (or
# --community) narrows it. Source repo -> marketplace name is *not* mechanical:
# fcakyon/claude-codex-settings publishes itself as 'claude-settings'. The middle
# field of each spec is the source, the last is the "name" in that repo's own
# .claude-plugin/marketplace.json, which is what 'plugin@marketplace' has to match.
if is_selected "community"; then
  if [ "$(group_selected_count COMMUNITY)" -eq 0 ]; then
    warn "no community plugins selected - nothing installed for this item, and no marketplace registered."
  fi
  install_group COMMUNITY
fi

# --- 7. claude-code-setup ----------------------------------------------------
# Ships inside anthropics/claude-plugins-official, which the community item also
# registers - add_marketplace is a no-op when it is already there, so this item works
# whether or not item 6 was selected.
if is_selected "claude-code-setup"; then
  run_step "Marketplace: anthropics/claude-plugins-official" \
    add_marketplace "anthropics/claude-plugins-official" "claude-plugins-official"
  run_step "Plugin: claude-code-setup@claude-plugins-official" \
    install_plugin "claude-code-setup@claude-plugins-official"
fi

# --- 8. task-observer --------------------------------------------------------
install_task_observer() {
  # This repo publishes no marketplace.json, so there is nothing for
  # 'claude plugin install' to consume - it is a plain skill directory. SKILL.md and
  # references/ are the whole skill; the README, USER-GUIDE and two 1.5 MB PNGs in the
  # repo are not part of it and are deliberately not copied.
  local dest tmp present=0
  dest="$(claude_skills_dir)/task-observer"
  user_skill_installed "task-observer" && present=1
  if [ "$present" -eq 1 ] && [ "$NO_UPDATE" -eq 1 ]; then
    skip "task-observer already installed at $dest (--no-update set)"
    return 0
  fi
  if ! have git; then
    warn "git not found on PATH - select the prerequisites item (or install git) and re-run."
    return 1
  fi
  tmp="$(mktemp -d)" || return 1
  if ! git clone --depth 1 --quiet https://github.com/rebelytics/one-skill-to-rule-them-all.git "$tmp"; then
    rm -rf "$tmp"
    return 1
  fi
  if [ ! -f "$tmp/SKILL.md" ]; then
    warn "clone succeeded but SKILL.md was not found in $tmp - the upstream layout may have changed."
    rm -rf "$tmp"
    return 1
  fi
  mkdir -p "$dest" || { rm -rf "$tmp"; return 1; }
  cp -f "$tmp/SKILL.md" "$dest/"
  rm -rf "$dest/references"
  cp -R "$tmp/references" "$dest/"
  rm -rf "$tmp"
  if [ "$present" -eq 1 ]; then
    ok "task-observer re-installed (now current) at $dest"
  else
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "installed task-observer to $dest"
  fi
}
if is_selected "task-observer"; then
  run_step "Skill: task-observer (rebelytics/one-skill-to-rule-them-all)" install_task_observer
fi

# --- 9-12. Optional MCP servers ----------------------------------------------
# Warm the cache before the first add_mcp_server call so duplicate detection works.
load_mcp_servers

install_aws_mcp() {
  # Was an unchecked `pip3 install --user uv` whose failure this function ignored:
  # `claude mcp add` records a command without running it, so the run continued and
  # registered a server whose uvx does not exist. ensure_uv reports its own failure
  # on stderr; the caller's only job is to stop.
  ensure_uv || {
    uv_warn "not registering aws-api - 'uvx awslabs.aws-api-mcp-server@latest' needs uv."
    return 1
  }
  if ! have claude; then
    warn "claude not found on PATH in this shell - run 'source ~/.bashrc' and re-run this script."
    return 1
  fi
  add_mcp_server "aws-api" "-" uvx awslabs.aws-api-mcp-server@latest || return 1
  ok "Make sure AWS credentials are configured (aws configure)."
}
if is_selected "aws-mcp"; then
  run_step "Install AWS MCP server" install_aws_mcp
fi

install_azure_mcp() {
  if ! have claude; then
    warn "claude not found on PATH in this shell - run 'source ~/.bashrc' and re-run this script."
    return 1
  fi
  add_mcp_server "azure" "-" npx -y @azure/mcp@latest server start || return 1
  ok "Make sure you have run 'az login' before using it."
}
if is_selected "azure-mcp"; then
  run_step "Install Azure MCP server" install_azure_mcp
fi

# The two hosted documentation endpoints are HTTP, not launched commands, so they
# go through add_mcp_http_server and need neither uv nor a credential. That is the
# whole reason they are separate rows from `aws-mcp`: the AWS API server reads a
# real account and the Knowledge server reads published documentation, and a
# machine that is not allowed the first can still have the second.
install_aws_docs_mcp() {
  add_mcp_http_server "aws-knowledge" "https://knowledge-mcp.global.api.aws/mcp" || return 1
  ok "AWS Knowledge is public and rate-limited; no AWS account or credentials are used."
}
if is_selected "aws-docs-mcp"; then
  run_step "Register the AWS Knowledge MCP endpoint" install_aws_docs_mcp
fi

# Pricing is the one of the three that DOES need credentials: the Price List API
# is an AWS API call, not a document fetch, and it needs `pricing:*`. The calls
# themselves are free of charge, which is worth saying because "pricing API" reads
# like something that bills.
install_aws_pricing_mcp() {
  # The install must be CHECKED, not merely attempted. `claude mcp add` records a
  # command without running it, so an install that failed followed by an
  # unconditional add registers a server whose executable is absent -- and the
  # failure then surfaces later, inside a session, as an MCP server that will not
  # start, with nothing pointing back at this step. ensure_uv checks its own result
  # and only returns 0 once uv or uvx actually resolves on PATH; `aws-mcp` above now
  # goes through the same function.
  ensure_uv || {
    uv_warn "not registering aws-pricing - 'uvx awslabs.aws-pricing-mcp-server@latest' needs uv."
    return 1
  }
  add_mcp_server "aws-pricing" "-" uvx awslabs.aws-pricing-mcp-server@latest || return 1
  ok "Needs AWS credentials whose role allows pricing:*. The Price List calls are free."
}
if is_selected "aws-pricing-mcp"; then
  run_step "Install AWS Pricing MCP server" install_aws_pricing_mcp
fi

# One endpoint for three of this repo's domains: learn.microsoft.com carries the
# Azure, SharePoint and Power Automate / Power Platform documentation, so the
# `intune-graph`, `power-automate-api` and SharePoint skills all resolve against
# the same server rather than three.
install_ms_learn_mcp() {
  add_mcp_http_server "microsoft-learn" "https://learn.microsoft.com/api/mcp" || return 1
  ok "Covers Azure, SharePoint and Power Automate docs plus code samples. No credentials."
}
if is_selected "ms-learn-mcp"; then
  run_step "Register the Microsoft Learn MCP endpoint" install_ms_learn_mcp
fi

# Folds the old separate 'playwright-mcp' and 'playwright-cli' rows into one:
# a modern Playwright setup is the test runner, the browsers, both MCP servers and
# the Test Agents together, not three things a user ticks separately. Default ON
# (see MENU_DEFAULT), so '--non-interactive' now installs this row unless the user
# excludes it with '--select' naming other keys.
install_web_testing() {
  if ! have node; then
    warn "node not found on PATH - select the prerequisites item (or install Node.js >= 20.19) and re-run '--select web-testing'."
    return 1
  fi
  # Told, not fixed: this script does not install or upgrade Node for any row.
  local node_ver major minor
  node_ver="$(node -v 2>/dev/null | sed 's/^v//')"
  major="${node_ver%%.*}"; minor="${node_ver#*.}"; minor="${minor%%.*}"
  if [ -z "$major" ] || [ "$major" -lt 20 ] || { [ "$major" -eq 20 ] && [ "$minor" -lt 19 ]; }; then
    warn "node $node_ver found, but Playwright 1.63 needs Node >= 20.19 (or >= 22.12). Install a newer Node yourself and re-run '--select web-testing'."
    return 1
  fi
  if ! have npm; then
    warn "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run '--select web-testing'."
    return 1
  fi

  # @playwright/test and @axe-core/playwright are project devDependencies, not
  # global tools: the pinned version travels with the repo's package.json and has
  # to match what CI runs. This installer does not run 'npm init' for you.
  if [ ! -f package.json ]; then
    warn "no package.json in $(pwd) - Playwright installs as a project devDependency, not globally. cd into the project's root (or run 'npm init -y' first) and re-run '--select web-testing'."
    return 1
  fi
  # Skip the reinstall entirely when both pinned versions are already exact -
  # without this a rerun against an already-installed project ran 'npm install'
  # again every time, so two runs looked identical to one that only checked.
  if node -e "
    var d=(require('./package.json').devDependencies||{});
    process.exit(d['@playwright/test']==='1.63.0' && d['@axe-core/playwright']==='4.13.0' ? 0 : 1);
  " 2>/dev/null; then
    skip "@playwright/test@1.63.0 and @axe-core/playwright@4.13.0 already pinned in package.json"
  else
    if node -e "process.exit((require('./package.json').devDependencies||{})['@playwright/test'] ? 0 : 1)" 2>/dev/null; then
      ok "@playwright/test already a devDependency here - reinstalling the pinned versions to pick up updates"
    fi
    npm install -D "@playwright/test@1.63.0" "@axe-core/playwright@4.13.0" || return 1
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "@playwright/test@1.63.0 and @axe-core/playwright@4.13.0 added as devDependencies"
  fi

  # 'install --dry-run' prints each browser's cache directory without touching
  # the network, whether or not it is already there - its own text never says
  # "already installed" (checked against 1.63.0 directly), so the directory on
  # disk is what detects it, not the dry-run output's wording.
  local chromium_loc=""
  chromium_loc="$(npx --no-install playwright install --dry-run chromium 2>/dev/null | sed -n 's/^[[:space:]]*Install location:[[:space:]]*//p' | sed -n '1p')"
  if [ -n "$chromium_loc" ] && [ -d "$chromium_loc" ]; then
    skip "Chromium already installed at $chromium_loc"
  else
    # '--with-deps' shells out to apt/sudo for system packages, which either
    # prompts for a password or fails outright without one - wrong in both
    # directions under '--non-interactive'. 'sudo -n' itself never prompts
    # (that is what -n means), so probing it is safe unconditionally rather
    # than branching on NON_INTERACTIVE.
    if [ "$(id -u)" -eq 0 ] || sudo -n true 2>/dev/null; then
      if ! npx playwright install --with-deps chromium; then
        warn "'npx playwright install --with-deps chromium' failed - browsers or system deps may be missing; see https://playwright.dev/docs/browsers"
        return 1
      fi
    else
      if ! npx playwright install chromium; then
        warn "'npx playwright install chromium' failed - see https://playwright.dev/docs/browsers"
        return 1
      fi
      warn "installed Chromium without its system dependencies - '--with-deps' needs root or passwordless sudo, and neither is available in this shell. Run 'sudo npx playwright install-deps chromium' by hand to install them."
    fi
    ok "Chromium installed for Playwright"
  fi

  if [ -f ".claude/agents/playwright-test-planner.md" ]; then
    skip "Playwright Test Agents already scaffolded (.claude/agents/playwright-test-planner.md exists)"
  else
    # Report OK only when every requested loop actually succeeded - a run where
    # one loop failed and the other did not used to print a warning for the
    # failed one and then an unconditional OK right after it, so the OK read as
    # "scaffolding worked" over a partial failure.
    local -a failed_loops=()
    npx playwright init-agents --loop=claude || failed_loops+=("claude")
    npx playwright init-agents --loop=codex || failed_loops+=("codex")
    if [ "${#failed_loops[@]}" -eq 0 ]; then
      ok "Playwright Test Agents scaffolded (planner/generator/healer; claude + codex loops)"
    else
      warn "Playwright Test Agents scaffolding failed for: ${failed_loops[*]} - run 'npx playwright init-agents --loop=<name>' by hand for each."
    fi
  fi

  # Registered at project scope regardless of the global --scope/INSTALL_SCOPE
  # default - stack-web's SKILL.md documents this row's wiring as a per-project
  # .mcp.json, not a machine-wide registration - and migrated rather than
  # trusted on name alone: add_mcp_server's plain 'already registered' skip
  # would leave an old registration (missing --isolated --headless --caps
  # testing, or a stale package) in place forever.
  add_or_refresh_mcp_server "project" "playwright" npx @playwright/mcp@latest --isolated --headless --caps testing || return 1
  add_or_refresh_mcp_server "project" "chrome-devtools" npx chrome-devtools-mcp@latest || return 1
  ok "Playwright downloads its browsers on first use if skipped above; 'npx playwright install' does it ahead of time."

  if have docker; then
    ok "Docker found - visual baselines can be captured in mcr.microsoft.com/playwright:v1.63.0-noble, the only image guaranteed to match CI's rendering."
  else
    warn "Docker not found - this is a warning, not a blocker: everything else in this row still works. Visual regression baselines (toHaveScreenshot) must be generated inside mcr.microsoft.com/playwright:v1.63.0-noble or they will not match CI's font hinting and subpixel rendering."
  fi
}
if is_selected "web-testing"; then
  run_step "Install web testing (Playwright test runner, browsers, MCP servers, Test Agents)" install_web_testing
fi

install_obsidian_mcp() {
  # Not a launched command: the endpoint is the obsidian-local-rest-api plugin
  # already running inside the vault-server container. It listens on the SERVER's
  # loopback, so the URL is a local port forwarded by SSH. The API key is
  # per-deployment and cannot be baked in.
  if [ -z "${OBSIDIAN_MCP_KEY:-}" ]; then
    skip "Obsidian MCP: no --obsidian-mcp-key given"
    printf '        Get the key from the vault server:
'
    printf '          sudo ./obsidian-vault-server.sh apikey
'
    printf '        Open the tunnel, then re-run with the key:
'
    printf '          ssh -N -L 27123:127.0.0.1:27123 <user>@<server>
'
    printf '          ./install-prerequisites.sh --select obsidian-mcp --obsidian-mcp-key <key>
'
    printf '        See the obsidian-vault-server skill for the whole setup.
'
    return 0
  fi
  add_mcp_http_server "obsidian-server" "${OBSIDIAN_MCP_URL:-http://127.0.0.1:27123/mcp/}"     "Authorization: Bearer ${OBSIDIAN_MCP_KEY}" || return 1
  ok "Requires an SSH tunnel: ssh -N -L 27123:127.0.0.1:27123 <user>@<server>"
}
if is_selected "obsidian-mcp"; then
  run_step "Register the Obsidian vault server MCP endpoint" install_obsidian_mcp
fi

install_perplexity_mcp() {
  # The key is per-account and metered, so it cannot be baked in: it comes from
  # --perplexity-api-key, or from PERPLEXITY_API_KEY in the environment. A
  # whitespace-only value counts as absent - registering with an empty key gives a
  # server that looks installed and can never authenticate.
  case "${PERPLEXITY_API_KEY:-}" in
    *[![:space:]]*) ;;
    *)
      skip "Perplexity MCP: no --perplexity-api-key given and PERPLEXITY_API_KEY is not set"
      printf '        Create a key under your Perplexity account settings (API):\n'
      printf '          https://docs.perplexity.ai/getting-started/quickstart\n'
      printf '        Then re-run with the key:\n'
      printf '          ./install-prerequisites.sh --select perplexity-mcp --perplexity-api-key <key>\n'
      printf '        This is the server the web-research skill calls.\n'
      return 0
      ;;
  esac
  add_mcp_server "perplexity" "PERPLEXITY_API_KEY=${PERPLEXITY_API_KEY}" \
    npx -y @perplexity-ai/mcp-server || return 1
  ok "Backs the web-research skill. Restart the session, then 'claude mcp list' shows it as Connected."
}
if is_selected "perplexity-mcp"; then
  run_step "Register the Perplexity MCP server" install_perplexity_mcp
fi


# --- 13. Supabase -------------------------------------------------------------
# Ships inside anthropics/claude-plugins-official, the same marketplace items 6 and 7
# register - add_marketplace is a no-op when it is already there, so this item stands
# on its own. install_plugin does the "already installed?" check.
if is_selected "supabase"; then
  run_step "Marketplace: anthropics/claude-plugins-official" \
    add_marketplace "anthropics/claude-plugins-official" "claude-plugins-official"
  run_step "Plugin: supabase@claude-plugins-official" \
    install_plugin "supabase@claude-plugins-official"
fi

# --- 14. Context7 -------------------------------------------------------------
install_context7() {
  # 'ctx7 setup' writes the Context7 MCP/skill config for whichever agents it finds.
  # It is interactive, so it gets the terminal explicitly: under 'curl | bash' fd 0 is
  # still the script and the wizard would eat the next line of it.
  if ! have npx; then
    warn "npx not found on PATH - select the prerequisites item (or install Node.js) and re-run."
    return 1
  fi
  if [ "$NO_TTY" -eq 1 ]; then
    warn "no terminal available for 'ctx7 setup' - run 'npx ctx7 setup' by hand once this finishes."
    return 0
  fi
  npx -y ctx7@latest setup <&"$TTY_FD" || return 1
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "Context7 configured. Free tier works without a key; higher limits: https://context7.com"
}
if is_selected "context7"; then
  run_step "Configure Context7 (npx ctx7 setup)" install_context7
fi

# --- 16. SkillUI --------------------------------------------------------------
skillui_quick_start() {
  printf '\n\033[36m    SkillUI quick start\033[0m  https://github.com/amaancoderx/npxskillui\n'
  printf '    1. Extract a design system from any URL:\n'
  printf '         skillui --url https://notion.so\n'
  printf '    2. Open the output folder in Claude Code:\n'
  printf '         cd notion-design && claude\n'
  printf '    3. Ask for what you want built:\n'
  printf '         "Build me a landing page that matches this design system"\n'
  printf '    Claude reads the generated CLAUDE.md and SKILL.md on its own - no wiring up.\n'
  printf '    Modes: --ultra (full extraction)   --dir <path>   --repo <url>\n'
}

install_skillui() {
  # Three parts: the CLI, Playwright itself, and the Chromium build Playwright drives.
  # Playwright goes in globally rather than into the current directory - this script
  # can be run from anywhere, and 'npm install playwright' would leave a node_modules
  # tree wherever that happened to be.
  if ! have npm; then
    warn "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
    return 1
  fi
  if have skillui && [ "$NO_UPDATE" -eq 1 ]; then
    skip "skillui already installed ($(command -v skillui); --no-update set)"
  else
    npm_install_global skillui || return 1
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "skillui installed"
  fi
  npm_install_global playwright || warn "'npm install -g playwright' failed - skillui needs it to capture screenshots."
  # Downloads the browser binary itself; skipping it leaves skillui able to start and
  # unable to render anything.
  npx -y playwright install chromium || warn "'npx playwright install chromium' failed - run it by hand before using skillui."
  if ! have skillui; then
    warn "skillui installed but is not resolvable in this shell - run 'source ~/.bashrc' and try again."
    return 1
  fi
  ok "skillui ready at $(command -v skillui)"
  [ "$SKILLUI_GUIDE" = "1" ] && skillui_quick_start
  return 0
}
if is_selected "skillui"; then
  run_step "Install SkillUI (+ Playwright and Chromium)" install_skillui
fi

# --- 17. Strix ----------------------------------------------------------------
strix_next_steps() {
  printf '\n\033[33m    Strix needs two more things before its first scan:\033[0m\n'
  printf '    1. Docker running - the first scan pulls the sandbox image.\n'
  printf '    2. An LLM API key, exported in your shell profile:\n'
  printf '         export STRIX_LLM="openai/gpt-5.4"     # or another supported provider\n'
  printf '         export LLM_API_KEY="your-api-key"\n'
  printf '    Then: strix --target ./app-directory        Results: strix_runs/<run-name>\n'
  printf '    Providers and options: https://docs.strix.ai\n'
}

install_strix() {
  # Upstream ships a shell installer rather than an npm/pip package, so this is the
  # documented path (https://github.com/usestrix/strix). Nothing here configures it -
  # Strix cannot run without Docker and an LLM key, which strix_next_steps spells out.
  if have strix; then
    if [ "$NO_UPDATE" -eq 1 ]; then
      skip "strix already installed ($(command -v strix); --no-update set)"
      strix_next_steps
      return 0
    fi
    ok "strix already installed - running the installer again to pick up updates"
  fi
  if ! have curl; then
    warn "curl not found on PATH - install curl, or follow https://docs.strix.ai by hand."
    return 1
  fi
  curl -sSL https://strix.ai/install | bash || return 1
  # Upstream does not document where the binary lands. ~/.local/bin is the usual answer
  # for this kind of installer, so try it for *this* shell only - guessing wrong there
  # costs nothing, whereas writing the guess into ~/.bashrc would be permanent.
  [ -d "$HOME/.local/bin" ] && export PATH="$HOME/.local/bin:$PATH"
  if ! have strix; then
    warn "the Strix installer finished but 'strix' is not resolvable in this shell - open a new shell and try 'strix --help'; the installer prints where it put the binary."
  else
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "strix installed at $(command -v strix)"
  fi
  strix_next_steps
}
if is_selected "strix"; then
  run_step "Install Strix AI pentesting CLI" install_strix
fi

# --- 18. Obsidian + claude-obsidian -------------------------------------------
obsidian_next_steps() {
  echo ""
  printf '\033[33m    Obsidian is installed, but the vault is a separate step:\033[0m\n'
  printf '      claude-obsidian-setup/setup-claude-obsidian.sh --apply --repo-root %s\n' "$OBSIDIAN_REPO_ROOT"
  echo "    That creates and verifies the vault. Run it without --apply first to preview."
  echo "    Details: claude-obsidian-setup/README.md"
}

install_obsidian() {
  # Obsidian ships no npm/pip package. Upstream publishes to Flathub and Snap,
  # plus raw AppImage/.deb; distro repos generally do not carry it at all.
  if have obsidian || flatpak info md.obsidian.Obsidian >/dev/null 2>&1 || [ -d /snap/obsidian ]; then
    skip "Obsidian already installed"
  elif have flatpak; then
    flatpak install -y flathub md.obsidian.Obsidian || return 1
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "Obsidian installed via flatpak"
  elif have snap; then
    as_root snap install obsidian --classic || return 1
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "Obsidian installed via snap"
  else
    warn "no flatpak or snap found - install Obsidian from https://obsidian.md (AppImage or .deb), then re-run."
  fi

  if claude_available; then
    # The vault engine, and Obsidian's own upstream syntax skills (Markdown,
    # Bases, JSON Canvas, the Obsidian CLI, Defuddle).
    add_marketplace "AgriciDaniel/claude-obsidian"
    install_plugin  "claude-obsidian@agricidaniel-claude-obsidian"
    add_marketplace "kepano/obsidian-skills"
    install_plugin  "obsidian@obsidian-skills"
  else
    warn "'claude' is not on PATH yet - re-run with item 2 selected, or open a new shell and re-run this item."
  fi

  obsidian_next_steps
}
if is_selected "obsidian"; then
  run_step "Install Obsidian desktop + claude-obsidian and obsidian-skills plugins" install_obsidian
fi

# --- 19. This repo's own plugins ----------------------------------------------
# Same marketplace as item 3, so add_marketplace is a no-op when item 3 already ran -
# this item stands on its own. install_plugin does the "already installed?" check.
# crew vendors its own narrowly-triggered find-skills copy (Task 12 narrowed its
# description so it stops competing with crew's other skills). A *global* find-skills
# install (menu item 5, or a prior 'npx skills add') is a second, separate copy with the
# old broad trigger, and the two can both fire on the same prompt. Detect and explain it;
# never delete it - it is the user's own global Claude Code config, not this repo's.
check_global_find_skills_collision() {
  local dir
  dir="$(claude_skills_dir)/find-skills"
  user_skill_installed "find-skills" || return 0
  warn "global find-skills skill found at $dir"
  echo "      This is vercel-labs/skills' find-skills (installed by menu item 5, or by"
  echo "      'npx skills add vercel-labs/skills --skill find-skills' directly) - a"
  echo "      separate, global copy from the one crew vendors internally. Two active"
  echo "      copies can both trigger on the same prompt."
  echo "      This script will not remove it for you. To remove the global copy yourself:"
  echo "        rm -rf \"$dir\""
}

crew_next_steps() {
  echo ""
  step "crew: next steps"
  echo "  Unlike a skill, crew registers hooks that run on their own:"
  echo "    - PreToolUse on Bash/PowerShell blocks terraform apply/destroy, destructive"
  echo "      DDL, force push, hard reset, and commands that would print a secret."
  echo "    - Stop runs the checks your changed paths map to and fails the turn on red."
  echo "  Set it up per repository before relying on either:"
  echo "    cd <your repo> && claude"
  echo "    /crew:init         # guided, resumable setup"
  echo "    /crew:onboard      # build the code map"
  echo "    /crew:verify       # build the change-to-check map the Stop gate needs"
  echo "  Full guide: https://github.com/mbadali25/useful-claude-add-ons/blob/main/plugin/crew/README.md"
}
if is_selected "repo-plugins"; then
  run_step "Add this repo as a Claude Code marketplace"     add_marketplace "mbadali25/useful-claude-add-ons" "useful-claude-add-ons"

  # The catalog lives in PLUGIN_KEYS next to the menu; -> on the row (or --plugins)
  # narrows it, the same as every other multi-item row.
  install_group PLUGIN "useful-claude-add-ons"

  # Only worth printing when crew is actually one of the ones installed.
  if group_entry_selected PLUGIN "crew"; then
    check_global_find_skills_collision
    crew_next_steps
  fi
fi

# --- 20. graphify -------------------------------------------------------------
# graphifyy on PyPI (double-y) provides two executables: 'graphify' and
# 'graphify-mcp'. Other 'graphify*' packages on PyPI are unaffiliated - installing the
# wrong one fails silently, so the double-y package is named explicitly below and in
# every message this step prints.
graphify_next_steps() {
  echo ""
  step "graphify: next steps"
  echo "  Build the code graph for a repo (--code-only is required whenever the repo"
  echo "  has any docs in it - without it graphify errors instead of skipping them):"
  echo "    cd <your repo> && graphify . --no-viz --code-only"
  echo "  graphify-mcp is installed alongside it if you want to wire it up as an MCP server."
}

install_graphify() {
  if have graphify; then
    skip "graphify already installed ($(command -v graphify))"
  else
    ensure_uv || {
      uv_warn "not installing graphify - 'uv tool install graphifyy' needs uv."
      return 1
    }
    # graphify needs `uv` itself, not just `uvx`: ensure_uv is satisfied by either.
    if ! have uv; then
      uv_warn "uv still not found after attempting to install it - install it manually (https://docs.astral.sh/uv) and re-run."
      return 1
    fi
    uv tool install graphifyy || return 1
    export PATH="$HOME/.local/bin:$PATH"
    if ! have graphify; then
      warn "graphify (from graphifyy) installed but not resolvable in this shell - uv tool installs land in ~/.local/bin; run 'source ~/.bashrc' and re-run."
      return 1
    fi
    COUNT_INSTALLED=$((COUNT_INSTALLED+1))
    ok "graphify installed at $(command -v graphify) (graphify-mcp alongside it)"
  fi

  # Registered per-repo, never globally: a global graphify registration is the same
  # broad-global-skill collision Task 12 fixed by narrowing find-skills, above.
  if graphify install --project; then
    ok "registered graphify for this repo (--project)"
  else
    warn "'graphify install --project' failed - run it by hand from inside the target repo."
  fi
  graphify_next_steps
}
if is_selected "graphify"; then
  run_step "Install graphify (uv tool install graphifyy; registers --project)" install_graphify
fi

# --- 21. Microsoft MCP servers (mcp-servers/) ---------------------------------
# Published to npm under @badali404 (2026-08-28), so like the item-9-12 MCP servers
# this registers the npx form - no clone, no build, no global install; npx resolves
# and caches the package on the server's first launch. The admin servers now
# authenticate through a chain (secret -> az CLI -> device code, see
# mcp-servers/README.md's "Admin auth chain, in detail"), so a real Azure AD app
# registration is no longer required to register them here - a signed-in
# 'az login' session is sufficient, checked below via 'az account show'.
#
# Registration is bare ('-- <command>', no --env): claude mcp add --env persists the
# value into ~/.claude.json, and this repo's rule is secrets from env only, never
# written anywhere by this script. So MS_ADMIN_*/MS_USER_* (when used) still have to
# be exported wherever the 'claude' process itself gets launched (shell profile,
# service manager, etc.) - this step just prints that. Developing against a local
# clone instead: mcp-servers/README.md keeps the 'npm install -g' workspace-link
# option documented.
install_ms_mcp() {
  local have_admin_secret=0 have_admin_cli=0 have_admin=0 have_user=0
  if [ -n "${MS_ADMIN_TENANT_ID:-}" ] && [ -n "${MS_ADMIN_CLIENT_ID:-}" ] && [ -n "${MS_ADMIN_CLIENT_SECRET:-}" ]; then
    have_admin_secret=1
  fi
  # 'az account show' reads the CLI's own cached session; it fails fast (no
  # network call) when 'az' is missing or nobody has run 'az login'. Sufficient
  # on its own to register the admin servers now that they fall back to it.
  if have az && az account show >/dev/null 2>&1; then
    have_admin_cli=1
  fi
  if [ "$have_admin_secret" -eq 1 ] || [ "$have_admin_cli" -eq 1 ]; then
    have_admin=1
  fi
  [ -n "${MS_USER_CLIENT_ID:-}" ] && have_user=1

  if [ "$have_admin" -eq 0 ] && [ "$have_user" -eq 0 ]; then
    skip "Microsoft MCP servers: no MS_ADMIN_* creds, no 'az login' session, and no MS_USER_CLIENT_ID"
    printf '        mcp-msgraph/mcp-intune/mcp-o365-admin now also work with just an existing\n'
    printf '        Azure CLI session - no app registration needed. Either:\n'
    printf '          az login                                                                   # then re-run this item\n'
    printf '        or:\n'
    printf '          export MS_ADMIN_TENANT_ID=... MS_ADMIN_CLIENT_ID=... MS_ADMIN_CLIENT_SECRET=...  # msgraph/intune/o365-admin\n'
    printf '        mcp-o365-user always needs its own app registration:\n'
    printf '          export MS_USER_CLIENT_ID=...                                                     # o365-user (device code)\n'
    printf '          ./install-prerequisites.sh --select ms-mcp\n'
    return 0
  fi
  if ! have claude; then
    warn "claude not found on PATH in this shell - run 'source ~/.bashrc' and re-run this script."
    return 1
  fi
  if ! have node; then
    warn "node not found on PATH - install Node.js first (item 1), then re-run."
    return 1
  fi
  # MCP_MS_ALLOW_WRITES is not a secret (it is a boolean gate, not a credential),
  # so unlike MS_ADMIN_*/MS_USER_* it is fine to bake into the registration via
  # 'claude mcp add --env' rather than requiring it in the launching shell too -
  # scoped to just these servers, same as any other -e KEY=value here. Detected
  # the same way everything else in this step is: present and '1' in the shell
  # running the installer means "yes, enable it." A write tool still separately
  # requires 'confirm: true' per call no matter how this flag got set.
  local env_spec="-"
  if [ "${MCP_MS_ALLOW_WRITES:-}" = "1" ]; then
    env_spec="MCP_MS_ALLOW_WRITES=1"
  fi
  # Published on npm under @badali404 since 2026-08-28, so registration is the
  # npx form and needs no clone, no build, and no global install. npx resolves
  # and caches the package on the server's first launch.
  # Counted rather than `|| return 1`, so one server failing still lets the other
  # three be attempted AND still fails the step. Before this the four calls were bare:
  # each returned non-zero into nothing, the trailing guidance printed, and run_step
  # recorded the row as successful.
  local mcp_failures=0
  if [ "$have_admin" -eq 1 ]; then
    add_mcp_server "mcp-msgraph" "$env_spec" npx -y "@badali404/mcp-msgraph@latest" || mcp_failures=$((mcp_failures+1))
    add_mcp_server "mcp-intune" "$env_spec" npx -y "@badali404/mcp-intune@latest" || mcp_failures=$((mcp_failures+1))
    add_mcp_server "mcp-o365-admin" "$env_spec" npx -y "@badali404/mcp-o365-admin@latest" || mcp_failures=$((mcp_failures+1))
    if [ "$have_admin_secret" -eq 0 ]; then
      printf '        Registered via the Azure CLI fallback (no MS_ADMIN_* set) - each server will\n'
      printf '        authenticate as whoever is signed in with "az login" wherever it actually runs.\n'
    fi
  else
    skip "mcp-msgraph/mcp-intune/mcp-o365-admin: no MS_ADMIN_* credentials and no 'az login' session"
  fi
  if [ "$have_user" -eq 1 ]; then
    add_mcp_server "mcp-o365-user" "$env_spec" npx -y "@badali404/mcp-o365-user@latest" || mcp_failures=$((mcp_failures+1))
  else
    skip "mcp-o365-user: no MS_USER_CLIENT_ID given"
  fi
  if [ "$env_spec" = "-" ]; then
    printf '        Every server registered read-only. To enable write/destructive tools:\n'
    printf '          export MCP_MS_ALLOW_WRITES=1 && ./scripts/install-prerequisites.sh --select ms-mcp\n'
    printf '        or per-server by hand: claude mcp remove <name> && claude mcp add <name> -e MCP_MS_ALLOW_WRITES=1 -- npx -y @badali404/<pkg>@latest\n'
  else
    printf '        Registered with MCP_MS_ALLOW_WRITES=1 baked in - write/destructive tools are\n'
    printf '        enabled on every server registered by this run. Each call still separately\n'
    printf '        requires confirm: true; the flag alone never lets a tool write.\n'
  fi
  ok "Registered via 'npx -y @badali404/<pkg>@latest' - no secrets were written to ~/.claude.json. If not relying on 'az login', export MS_ADMIN_TENANT_ID/MS_ADMIN_CLIENT_ID/MS_ADMIN_CLIENT_SECRET and/or MS_USER_CLIENT_ID (+ optional MS_USER_TENANT_ID) in the shell/profile that launches 'claude' itself, or the servers relying on them will fail to authenticate. Verify auth with 'npx -y @badali404/mcp-msgraph@latest doctor' (same pattern per server) - it reports which auth chain link actually authenticated and whether writes are enabled."
  [ "$mcp_failures" -eq 0 ] || return 1
}
if is_selected "ms-mcp"; then
  run_step "Register Microsoft MCP servers (mcp-servers/)" install_ms_mcp
fi

# --- 22. LSP plugins (C#, Python, TypeScript) + Angular language server ------
# Anthropic's official language-server plugins register an LSP client entry each,
# but Claude Code's native LSP support only starts whatever binary the plugin's
# 'command' names - it does not vendor the language server itself. This step
# installs both halves: the plugin (via 'claude plugin install', same as every
# other plugin row here) and the binary Claude Code will actually launch. There
# is no official Angular plugin to install - checked directly against
# anthropics/claude-plugins-official's own marketplace.json on 2026-09-23, which
# lists csharp-lsp/pyright-lsp/typescript-lsp (and eleven other languages) but no
# 'angular' entry - so Angular's language server goes in as a plain npm package
# instead, the same way skillui's Playwright/Chromium install is above.
#
# Six more plugins come from THIS repo's marketplace rather than Anthropic's:
# angular-lsp (the Angular gap above, closed here), bash-lsp, css-lsp,
# terraform-lsp, sql-lsp, and ONE of pwsh-lsp / powershell-lsp.
# css-lsp's server is the npm package vscode-langservers-extracted and
# bash-lsp's is bash-language-server, installed the same way as the other npm
# servers here. Python stays on the official pyright-lsp.
#
# PowerShell is one plugin per machine, because Claude Code runs one server per
# file extension and both plugins serve .ps1/.psm1/.psd1: pwsh-lsp where
# 'pwsh' resolves, powershell-lsp on Windows where only 5.1 exists
# (lsp_plugin_conflict, next to install_group). This script
# does NOT install PowerShell 7 itself - like install_psscriptanalyzer in step
# 23 it stops and says so. Both plugins start PowerShell Editor Services, which
# is not on the PowerShell Gallery or in any package manager here: install_pses
# downloads ONE release zip, pinned by version and sha256 (PSES_VERSION /
# PSES_SHA256, the digest GitHub publishes for that asset), refuses anything
# that does not match, and unzips it into the directory both plugins' launcher
# reads (pses_dir - keep it equal to scripts/pses-launch.ps1's default).
# Each registers an LSP server and nothing else, and none of them installs its
# language server either. Two of those servers have no package this step will
# fetch unverified, following install_tflint's precedent in step 23:
#   terraform-ls - Homebrew (hashicorp/tap) or winget (Hashicorp.TerraformLanguageServer,
#                  present in microsoft/winget-pkgs on 2026-10-12). No Chocolatey
#                  package exists. Otherwise: stop and name the manual route.
#   sqls         - not in Homebrew core, Chocolatey or winget on 2026-10-12. With Go
#                  on PATH it is a version-pinned 'go install', which Go verifies
#                  against its checksum database. Otherwise: stop and name the
#                  manual route.
# Neither of those two functions downloads a release archive itself: that would
# be this script choosing and trusting a binary on the user's behalf with no
# pinned checksum. install_pses does download one, and pins it.
# SQLS_VERSION is the one place the sqls pin lives; bumping it is a reviewed edit.
install_lsp_binary() {
  # $1 label (for messages), $2 the command Claude Code will actually run, the
  # rest is the install command's own argv - run directly, never eval'd.
  local label="$1" probe="$2"; shift 2
  if have "$probe"; then
    skip "$label already installed ($(command -v "$probe"))"
    return 0
  fi
  step "Installing $label"
  if ! "$@"; then
    warn "$label install command failed - install it by hand, then re-run."
    return 1
  fi
  if ! have "$probe"; then
    warn "$label installed but '$probe' is not resolvable in this shell - open a new shell (or 'source ~/.bashrc') and re-run."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "$label installed at $(command -v "$probe")"
}
install_csharp_ls_binary() {
  # Detect the binary BEFORE requiring its prerequisite: a csharp-ls already on
  # PATH (installed by some other means, or dotnet removed after the fact) must
  # not be reported as a failure just because dotnet is absent now.
  if have csharp-ls; then
    skip "csharp-ls already installed ($(command -v csharp-ls))"
    return 0
  fi
  if ! have dotnet; then
    warn "dotnet not found on PATH - csharp-ls (a dotnet tool) needs the .NET SDK; install it (https://dotnet.microsoft.com) and re-run."
    return 1
  fi
  # 'dotnet tool install --global' writes into $HOME/.dotnet/tools and never adds
  # that directory to PATH itself - export it for this session before the shared
  # helper's post-install probe runs, or a successful install always reports
  # "not resolvable".
  export PATH="$HOME/.dotnet/tools:$PATH"
  install_lsp_binary "csharp-ls" "csharp-ls" dotnet tool install --global csharp-ls || return 1
  warn "csharp-ls is on PATH for this session only - add \$HOME/.dotnet/tools to your shell profile (e.g. ~/.bashrc: export PATH=\"\$HOME/.dotnet/tools:\$PATH\") to keep it there in new shells."
}
install_pyright_binary() {
  if have pyright-langserver; then
    skip "pyright-langserver already installed ($(command -v pyright-langserver))"
    return 0
  fi
  if ! have npm; then
    warn "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run. ('pip install pyright' also works if Python is on PATH instead.)"
    return 1
  fi
  install_lsp_binary "pyright-langserver" "pyright-langserver" npm_install_global pyright
}
# typescript-language-server is a front end for tsserver and ships no TypeScript of its
# own (its package.json declares no dependencies), so outside a project that has a local
# 'typescript' it falls back to whatever Node resolves from its own install directory:
# a 'typescript' nested inside it, else the global one beside it. What it needs from
# that package is lib/tsserver.js - and that file is the invariant here, not a version
# number. TypeScript 7 (the native compiler) ships lib/tsc.js alone, so the unpinned
# 'npm install -g typescript' this step used to run started producing a server that
# answers every 'initialize' with:
#     Could not find a valid TypeScript installation. Please ensure that the
#     "typescript" dependency is installed in the workspace or that a valid
#     `tsserver.path` is specified. Exiting.
# ngserver dies on the same global package for the same reason when it is told to
# probe npm's global root: it wants lib/tsserverlibrary.js, minimum version 5.0.
#
# Measured against the registry on 2026-10-12 by unpacking each tarball: 5.9.3, 6.0.2
# and 6.0.3 carry lib/tsserver.js and lib/tsserverlibrary.js, 7.0.2 carries neither,
# and @angular/language-server 22.2.2 itself depends on exactly 6.0.3. So the spec
# below is the 6.x line - the newest that still ships a tsserver. Move it only to a
# release that has been unpacked and seen to contain lib/tsserver.js. The spec is
# deliberately a bare major rather than '<7': a '<' reaches cmd.exe through npm.cmd
# on the Windows half of this pair, and the two halves install the same text.
TYPESCRIPT_LSP_SPEC="typescript@6"
typescript_lsp_tsserver_state() {
  # What would the typescript-language-server under npm's global root fall back to?
  # Prints one of:
  #   ok           a typescript with lib/tsserver.js
  #   no-tsserver  a typescript WITHOUT it (7 or later) - the broken combination
  #   absent       no typescript at all
  #   unknown      could not tell: no npm, or the server is not under npm's global
  #                root (pnpm, volta, a distribution package). Never folded into
  #                'ok' or 'no-tsserver' - the caller says so and leaves it alone.
  # A copy nested inside the server's own directory wins over the global one, in
  # Node's resolution order, so it is the one judged when it exists.
  local root tls
  root="$(npm root -g 2>/dev/null)" || root=""
  tls="$root/typescript-language-server"
  if [ -z "$root" ] || [ ! -d "$tls" ]; then
    echo unknown
  elif [ -d "$tls/node_modules/typescript" ]; then
    if [ -f "$tls/node_modules/typescript/lib/tsserver.js" ]; then echo ok; else echo no-tsserver; fi
  elif [ -f "$root/typescript/lib/tsserver.js" ]; then
    echo ok
  elif [ -d "$root/typescript" ]; then
    echo no-tsserver
  else
    echo absent
  fi
}
install_typescript_lsp_binary() {
  local state="" had_server=0
  if have typescript-language-server; then
    had_server=1
    state="$(typescript_lsp_tsserver_state)"
    # The binary being on PATH is not "already installed": with a typescript that has
    # no tsserver it starts and then refuses every request. Only 'ok' and 'unknown'
    # stop here; the other two states fall through to be repaired or reported.
    case "$state" in
      ok)
        skip "typescript-language-server already installed ($(command -v typescript-language-server))"
        return 0
        ;;
      unknown)
        skip "typescript-language-server already installed ($(command -v typescript-language-server))"
        warn "could not check which TypeScript it falls back to (it is not under npm's global root, or npm is missing) - it needs one that ships lib/tsserver.js, i.e. $TYPESCRIPT_LSP_SPEC, not 7 or later."
        return 0
        ;;
    esac
  fi
  if ! have npm; then
    warn "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
    return 1
  fi
  if [ "$had_server" -eq 0 ]; then
    install_lsp_binary "typescript-language-server" "typescript-language-server" npm_install_global typescript-language-server || return 1
    state="$(typescript_lsp_tsserver_state)"
  fi
  case "$state" in
    ok) return 0 ;;
    absent)
      # Nothing global to replace, so nobody's 'tsc' changes under them.
      if ! npm_install_global "$TYPESCRIPT_LSP_SPEC"; then
        warn "'npm install -g $TYPESCRIPT_LSP_SPEC' failed - typescript-language-server has no TypeScript to run. Install it by hand, then re-run."
        return 1
      fi
      state="$(typescript_lsp_tsserver_state)"
      if [ "$state" != "ok" ]; then
        warn "$TYPESCRIPT_LSP_SPEC installed but lib/tsserver.js is still not where typescript-language-server looks (state: $state)."
        return 1
      fi
      [ "$had_server" -eq 1 ] && COUNT_INSTALLED=$((COUNT_INSTALLED+1))
      ok "$TYPESCRIPT_LSP_SPEC installed for typescript-language-server (it ships lib/tsserver.js)"
      ;;
    no-tsserver)
      # A global typescript is already there and it is 7 or later. Whether this
      # script's own earlier unpinned install put it there or its owner wants the
      # native 'tsc' cannot be told apart from here, and replacing it changes what
      # every global 'tsc' call on this machine compiles with - so it is reported,
      # with the one command that fixes it, and never done silently. The step fails
      # on purpose: "already installed" is the wrong thing to say about a server
      # that cannot start.
      warn "typescript-language-server cannot start: the global 'typescript' has no lib/tsserver.js (TypeScript 7 and later ship only the native compiler)."
      warn "Not replacing it for you - that would change your global 'tsc'. To fix it: npm install -g $TYPESCRIPT_LSP_SPEC (with sudo if npm's global prefix is root-owned), then re-run. A project with its own local typescript 5 or 6 is unaffected either way."
      return 1
      ;;
    *)
      warn "typescript-language-server installed, but could not check which TypeScript it falls back to - it needs one that ships lib/tsserver.js ($TYPESCRIPT_LSP_SPEC)."
      ;;
  esac
}
install_angular_language_server() {
  if have ngserver; then
    skip "Angular language server (ngserver) already installed ($(command -v ngserver))"
    return 0
  fi
  if ! have npm; then
    warn "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
    return 1
  fi
  install_lsp_binary "Angular language server (ngserver)" "ngserver" npm_install_global @angular/language-server
}
install_css_language_server() {
  if have vscode-css-language-server; then
    skip "CSS language server (vscode-css-language-server) already installed ($(command -v vscode-css-language-server))"
    return 0
  fi
  if ! have npm; then
    warn "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
    return 1
  fi
  install_lsp_binary "CSS language server (vscode-css-language-server)" "vscode-css-language-server" npm_install_global vscode-langservers-extracted
}
install_bash_language_server() {
  if have bash-language-server; then
    skip "bash-language-server already installed ($(command -v bash-language-server))"
    return 0
  fi
  if ! have npm; then
    warn "npm not found on PATH - select the prerequisites item (or install Node.js) and re-run."
    return 1
  fi
  # bash-language-server 5.x declares engines.node >= 20. npm only warns about
  # that and installs anyway, leaving a server that dies on start-up. A version
  # that cannot be read is left to npm rather than guessed at.
  local node_major
  node_major="$(node -v 2>/dev/null)"; node_major="${node_major#v}"; node_major="${node_major%%.*}"
  case "$node_major" in
    ''|*[!0-9]*) ;;
    *)
      if [ "$node_major" -lt 20 ]; then
        warn "node $(node -v 2>/dev/null) found, but bash-language-server needs Node.js 20 or newer. Install a newer Node yourself and re-run."
        return 1
      fi ;;
  esac
  install_lsp_binary "bash-language-server" "bash-language-server" npm_install_global bash-language-server
}
install_powershell_lsp_plugin() {
  # Exactly one of the two, chosen by what this machine can run. The conflict
  # check still applies: a machine that already has the other one keeps it.
  if have pwsh; then
    install_plugin_unless_conflict "pwsh-lsp@useful-claude-add-ons"
  elif is_windows_shell; then
    install_plugin_unless_conflict "powershell-lsp@useful-claude-add-ons"
  else
    warn "pwsh (PowerShell 7) not found on PATH - pwsh-lsp starts it, and powershell-lsp is for Windows PowerShell 5.1 only. Install PowerShell 7 (https://aka.ms/powershell; on Ubuntu 'sudo snap install powershell --classic') and re-run. This script does not install it."
    return 1
  fi
}
PSES_VERSION="v4.7.0"
PSES_SHA256="5084f0326cc88539e9d880b08f6c52ce5be4672bb8ecee8921e35f8895a6b9d7"
pses_url() { printf 'https://github.com/PowerShell/PowerShellEditorServices/releases/download/%s/PowerShellEditorServices.zip' "$PSES_VERSION"; }
pses_dir() {
  # The one directory both plugins' launcher (scripts/pses-launch.ps1) reads.
  # Same three rules, same order: PSES_BUNDLE_PATH when set; on Windows
  # %LOCALAPPDATA%\powershell-editor-services, the per-user data directory
  # there; otherwise ~/.local/share/powershell-editor-services. Under Git Bash
  # LOCALAPPDATA is a Windows path, so it is converted for the tools here.
  local base
  if [ -n "${PSES_BUNDLE_PATH:-}" ]; then
    printf '%s' "$PSES_BUNDLE_PATH"
  elif is_windows_shell && [ -n "${LOCALAPPDATA:-}" ]; then
    if have cygpath; then base="$(cygpath -u "$LOCALAPPDATA")"; else base="${LOCALAPPDATA//\\//}"; fi
    printf '%s/powershell-editor-services' "$base"
  else
    printf '%s' "$HOME/.local/share/powershell-editor-services"
  fi
}
pses_fetch() {
  # $1 url, $2 output file. 2 means "no downloader at all", which the caller
  # reports differently from a download that was tried and failed.
  if   have curl; then curl -fsSL -o "$2" "$1"
  elif have wget; then wget -q -O "$2" "$1"
  else return 2
  fi
}
install_pses() {
  local dir start parent tmp zip got want rc
  want="$(lower_hex "$PSES_SHA256")"
  dir="$(pses_dir)"
  start="$dir/PowerShellEditorServices/Start-EditorServices.ps1"
  if [ -f "$start" ]; then
    skip "PowerShell Editor Services already installed ($dir)"
    return 0
  fi
  if ! have pwsh && ! is_windows_shell; then
    warn "not installing PowerShell Editor Services: no PowerShell on this machine to host it (pwsh not found on PATH). Install PowerShell 7 (https://aka.ms/powershell) and re-run."
    return 1
  fi
  if [ -e "$dir" ]; then
    warn "'$dir' exists but holds no PowerShellEditorServices/Start-EditorServices.ps1 - not overwriting it. Move it aside and re-run."
    return 1
  fi
  if ! have unzip; then
    warn "unzip not found on PATH - PowerShell Editor Services ships as a zip. Install unzip and re-run."
    return 1
  fi
  parent="$(dirname "$dir")"
  mkdir -p "$parent" || return 1
  # Unpacked beside the destination, then renamed into place: a download or
  # unzip that dies half-way never leaves a directory the check above would
  # later report as "already installed".
  tmp="$(mktemp -d "$parent/.pses-install.XXXXXX")" || return 1
  zip="$tmp/PowerShellEditorServices.zip"
  pses_fetch "$(pses_url)" "$zip"; rc=$?
  if [ "$rc" -ne 0 ]; then
    if [ "$rc" -eq 2 ]; then
      warn "neither curl nor wget found on PATH - cannot download PowerShell Editor Services. Install one and re-run."
    else
      warn "downloading $(pses_url) failed."
    fi
    rm -rf "$tmp"
    return 1
  fi
  if ! got="$(uv_sha256_of "$zip")"; then
    warn "cannot verify PowerShell Editor Services $PSES_VERSION: none of sha256sum, shasum or openssl is on PATH. Refusing to install an archive whose digest could not be checked."
    rm -rf "$tmp"
    return 1
  fi
  if [ "$got" != "$want" ]; then
    warn "sha256 MISMATCH on PowerShell Editor Services $PSES_VERSION - refusing to install it. Expected $want, got $got. Either the pin in this script is stale or what $(pses_url) served is not what was pinned."
    rm -rf "$tmp"
    return 1
  fi
  if ! mkdir "$tmp/bundle" || ! unzip -q "$zip" -d "$tmp/bundle"; then
    warn "unzipping PowerShell Editor Services failed."
    rm -rf "$tmp"
    return 1
  fi
  if [ ! -f "$tmp/bundle/PowerShellEditorServices/Start-EditorServices.ps1" ]; then
    warn "the PowerShell Editor Services archive holds no PowerShellEditorServices/Start-EditorServices.ps1 - not installing it."
    rm -rf "$tmp"
    return 1
  fi
  if ! mv "$tmp/bundle" "$dir"; then
    warn "could not move PowerShell Editor Services into '$dir'."
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "PowerShell Editor Services $PSES_VERSION installed at $dir (sha256 verified)"
}
install_terraform_ls() {
  if have terraform-ls; then
    skip "terraform-ls already installed ($(command -v terraform-ls))"
    return 0
  fi
  if have brew; then
    brew install hashicorp/tap/terraform-ls || return 1
  else
    warn "terraform-ls has no unpinned auto-install path here (no brew on PATH) - download a release from https://releases.hashicorp.com/terraform-ls/ (verify it against the SHA256SUMS file published beside it, and put the binary on PATH), then re-run."
    return 1
  fi
  if ! have terraform-ls; then
    warn "terraform-ls installed but not resolvable in this shell - open a new shell and try again."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "terraform-ls installed at $(command -v terraform-ls)"
}
SQLS_VERSION="v0.2.48"
install_sqls() {
  if have sqls; then
    skip "sqls already installed ($(command -v sqls))"
    return 0
  fi
  if ! have go; then
    warn "sqls has no unpinned auto-install path here (no go on PATH) - install Go and re-run, or download a release from https://github.com/sqls-server/sqls/releases (verify its SHA-256 against the digest GitHub shows for that asset, and put the binary on PATH), then re-run."
    return 1
  fi
  # 'go install' writes into GOBIN, or GOPATH/bin when GOBIN is unset, and adds
  # neither to PATH - export it for this session before the shared helper's
  # post-install probe runs, the same reason install_csharp_ls_binary does.
  local gobin
  gobin="$(go env GOBIN 2>/dev/null)"
  [ -n "$gobin" ] || gobin="$(go env GOPATH 2>/dev/null)/bin"
  export PATH="$gobin:$PATH"
  install_lsp_binary "sqls" "sqls" go install "github.com/sqls-server/sqls@${SQLS_VERSION}" || return 1
  warn "sqls is on PATH for this session only - add $gobin to your shell profile to keep it there in new shells."
  warn "sqls ships with no database connection, and this script configures none. Schema-aware completion needs your own ~/.config/sqls/config.yml - see plugin/sql-lsp/README.md before pointing it at any database."
}
if is_selected "lsp-plugins"; then
  run_step "Marketplace: anthropics/claude-plugins-official" \
    add_marketplace "anthropics/claude-plugins-official" "claude-plugins-official"
  run_step "Plugin: csharp-lsp@claude-plugins-official" install_plugin "csharp-lsp@claude-plugins-official"
  run_step "csharp-ls (dotnet tool)" install_csharp_ls_binary
  run_step "Plugin: pyright-lsp@claude-plugins-official" install_plugin "pyright-lsp@claude-plugins-official"
  run_step "pyright-langserver (npm)" install_pyright_binary
  run_step "Plugin: typescript-lsp@claude-plugins-official" install_plugin "typescript-lsp@claude-plugins-official"
  run_step "typescript-language-server (npm)" install_typescript_lsp_binary
  run_step "Marketplace: mbadali25/useful-claude-add-ons" \
    add_marketplace "mbadali25/useful-claude-add-ons" "useful-claude-add-ons"
  run_step "Plugin: angular-lsp@useful-claude-add-ons" install_plugin "angular-lsp@useful-claude-add-ons"
  run_step "Angular language server (npm)" install_angular_language_server
  run_step "Plugin: bash-lsp@useful-claude-add-ons" install_plugin "bash-lsp@useful-claude-add-ons"
  run_step "bash-language-server (npm)" install_bash_language_server
  run_step "Plugin: css-lsp@useful-claude-add-ons" install_plugin "css-lsp@useful-claude-add-ons"
  run_step "CSS language server (npm)" install_css_language_server
  run_step "Plugin: pwsh-lsp or powershell-lsp (one per machine)" install_powershell_lsp_plugin
  run_step "PowerShell Editor Services (pinned release zip)" install_pses
  run_step "Plugin: terraform-lsp@useful-claude-add-ons" install_plugin "terraform-lsp@useful-claude-add-ons"
  run_step "terraform-ls (HashiCorp)" install_terraform_ls
  run_step "Plugin: sql-lsp@useful-claude-add-ons" install_plugin "sql-lsp@useful-claude-add-ons"
  run_step "sqls (pinned go install)" install_sqls
fi

# --- 23. Stack tooling: tflint, ruff, sqlfluff, shellcheck, PSScriptAnalyzer --
# The lint/format tools the stack-* skills write into verify.json's rules, per
# docs/review/04-redesign.md - installed here, never inside a skill, so a missing
# tool is a bounded warning at install time rather than a silent UNVERIFIED result
# the first time a ticket touches that stack. dotnet format, eslint and prettier
# are deliberately NOT here: dotnet/node are prerequisites this script already
# tells the user to install by hand rather than installing itself, and
# eslint/prettier are project-local (npm devDependencies), not a global tool this
# script would own.
install_tflint() {
  if have tflint; then
    skip "tflint already installed ($(command -v tflint))"
    return 0
  fi
  if have brew; then
    brew install terraform-linters/tap/tflint || return 1
  else
    warn "tflint has no unpinned auto-install path here (no brew on PATH) - install from https://github.com/terraform-linters/tflint#installation (download the release archive, verify it, and put the binary on PATH), then re-run."
    return 1
  fi
  if ! have tflint; then
    warn "tflint installed but not resolvable in this shell - open a new shell and try again."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "tflint installed at $(command -v tflint)"
}
install_ruff() {
  if have ruff; then
    skip "ruff already installed ($(command -v ruff))"
    return 0
  fi
  ensure_uv || {
    uv_warn "not installing ruff - 'uv tool install ruff' needs uv."
    return 1
  }
  # ruff needs `uv` itself, not just `uvx`: ensure_uv is satisfied by either.
  if ! have uv; then
    uv_warn "uv still not found after attempting to install it - install it manually (https://docs.astral.sh/uv) and re-run."
    return 1
  fi
  uv tool install ruff || return 1
  export PATH="$HOME/.local/bin:$PATH"
  if ! have ruff; then
    warn "ruff installed but not resolvable in this shell - uv tool installs land in ~/.local/bin; run 'source ~/.bashrc' and re-run."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "ruff installed at $(command -v ruff)"
}
install_sqlfluff() {
  if have sqlfluff; then
    skip "sqlfluff already installed ($(command -v sqlfluff))"
    return 0
  fi
  ensure_uv || {
    uv_warn "not installing sqlfluff - 'uv tool install sqlfluff' needs uv."
    return 1
  }
  # sqlfluff needs `uv` itself, not just `uvx`: ensure_uv is satisfied by either.
  if ! have uv; then
    uv_warn "uv still not found after attempting to install it - install it manually (https://docs.astral.sh/uv) and re-run."
    return 1
  fi
  uv tool install sqlfluff || return 1
  export PATH="$HOME/.local/bin:$PATH"
  if ! have sqlfluff; then
    warn "sqlfluff installed but not resolvable in this shell - uv tool installs land in ~/.local/bin; run 'source ~/.bashrc' and re-run."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "sqlfluff installed at $(command -v sqlfluff)"
}
install_shellcheck() {
  if have shellcheck; then
    skip "shellcheck already installed ($(command -v shellcheck))"
    return 0
  fi
  local mgr=""
  if   have apt-get; then mgr=apt
  elif have dnf;     then mgr=dnf
  elif have yum;     then mgr=yum
  elif have pacman;  then mgr=pacman
  elif have zypper;  then mgr=zypper
  elif have apk;     then mgr=apk
  elif have brew;    then mgr=brew
  else
    warn "No supported package manager found (apt-get/dnf/yum/pacman/zypper/apk/brew) - install shellcheck manually (https://github.com/koalaman/shellcheck#installing) and re-run."
    return 1
  fi
  case "$mgr" in
    apt)    as_root apt-get update -y && as_root apt-get install -y shellcheck ;;
    dnf)    as_root dnf install -y shellcheck ;;
    yum)    as_root yum install -y shellcheck ;;
    # Never `pacman -Sy <pkg>`: syncing the database for a single package is a
    # partial upgrade (Arch guidance: sync and upgrade together, or not at all).
    # `-S --needed` installs against whatever database is already there.
    pacman) as_root pacman -S --needed --noconfirm shellcheck ;;
    zypper) as_root zypper install -y shellcheck ;;
    apk)    as_root apk add --no-cache shellcheck ;;
    brew)   brew install shellcheck ;;
  esac
  local rc=$?
  if [ "$rc" -ne 0 ]; then
    if [ "$mgr" = "pacman" ]; then
      warn "shellcheck install via pacman failed (exit $rc). This script never runs 'pacman -Sy <pkg>' (a partial upgrade) - if the local package database is stale or does not have shellcheck, run 'sudo pacman -Syu' to fully refresh it, then re-run this script."
    else
      warn "shellcheck install via $mgr failed (exit $rc)."
    fi
    return 1
  fi
  if ! have shellcheck; then
    warn "shellcheck installed but not resolvable in this shell - open a new shell and try again."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "shellcheck installed at $(command -v shellcheck)"
}
install_psscriptanalyzer() {
  # PSScriptAnalyzer is a PowerShell module, not a shell tool - it needs a
  # PowerShell host to install into. pwsh (PowerShell 7) runs cross-platform;
  # Windows PowerShell 5.1 does not exist on this side of the matched pair, so
  # there is only one rung here, unlike the .ps1 side which covers both.
  if ! have pwsh; then
    warn "pwsh (PowerShell 7) not found on PATH - PSScriptAnalyzer needs a PowerShell host to install into. Install PowerShell (https://aka.ms/powershell) and re-run, or run the .ps1 script on Windows, which covers both 5.1 and 7."
    return 1
  fi
  if pwsh -NoProfile -Command "Get-Module -ListAvailable -Name PSScriptAnalyzer" 2>/dev/null | grep -q PSScriptAnalyzer; then
    skip "PSScriptAnalyzer already installed for pwsh"
    return 0
  fi
  pwsh -NoProfile -Command "Install-Module -Name PSScriptAnalyzer -Scope CurrentUser -Force -ErrorAction Stop" || return 1
  if ! pwsh -NoProfile -Command "Get-Module -ListAvailable -Name PSScriptAnalyzer" 2>/dev/null | grep -q PSScriptAnalyzer; then
    warn "Install-Module reported success but PSScriptAnalyzer is not resolvable under pwsh - check the pwsh output above."
    return 1
  fi
  COUNT_INSTALLED=$((COUNT_INSTALLED+1))
  ok "PSScriptAnalyzer installed for pwsh (PowerShell 7)"
}
if is_selected "stack-tools"; then
  run_step "tflint (Terraform linter)" install_tflint
  run_step "ruff (uv tool install ruff)" install_ruff
  run_step "sqlfluff (uv tool install sqlfluff)" install_sqlfluff
  run_step "shellcheck" install_shellcheck
  run_step "PSScriptAnalyzer (pwsh, if present)" install_psscriptanalyzer
fi

# --- 27. Skill sets: AWS, Terraform + Packer, Fortinet + Cisco Meraki ----------
# The catalog is SKILLSET_KEYS/SKILLSET_SPEC next to the menu, so -> on the row (or
# --skillsets) narrows it. Each source is pinned to a commit; see the note there.
if is_selected "skill-sets"; then
  if [ "$(group_selected_count SKILLSET)" -eq 0 ]; then
    warn "no skill sets selected - nothing installed for this item, and no marketplace registered."
  fi
  install_group SKILLSET
  if group_entry_selected SKILLSET fortinet || group_entry_selected SKILLSET cisco-meraki; then
    # Printed, never acted on: the skill and the binary are separate installs.
    warn "fortinet / cisco-meraki: only the skills were installed. Their fortinet-cli / cisco-meraki-cli binaries are a separate install this script never runs (it is Servosity's install.sh, a download-and-run installer from a third party). Read the script first, run it with DRY_RUN=1, and only then install it yourself."
  fi
  if group_entry_selected SKILLSET aws-cost-ops || group_entry_selected SKILLSET aws-agentic-ai; then
    warn "aws-cost-ops / aws-agentic-ai declare MCP servers started with an unpinned 'uvx <package>@latest' when Claude Code loads the plugin (needs uv). Untick them in the Skill sets sub-picker (or leave them out of --skillsets) if that is not wanted."
  fi
fi

# --- Summary -----------------------------------------------------------------
echo ""
printf '\033[36mInstalled: %d   Updated: %d   Already present: %d\033[0m\n' \
  "$COUNT_INSTALLED" "$COUNT_UPDATED" "$COUNT_SKIPPED"
if [ ${#FAILED_STEPS[@]} -eq 0 ]; then
  printf '\033[32mAll steps completed. Run "source ~/.bashrc" or open a new shell to pick up PATH changes.\033[0m\n'
else
  printf '\033[33mCompleted with %d failed step(s):\033[0m\n' "${#FAILED_STEPS[@]}"
  for s in "${FAILED_STEPS[@]}"; do echo "  - $s"; done
  printf '\033[33mRe-run this script after resolving the above; earlier successful steps are safe to repeat.\033[0m\n'
fi
[ -z "$LINKER_NOTE" ] || warn "$LINKER_NOTE"
sudo_home_warning
# Closes the group opened above 'set -uo pipefail'. Nothing may follow this line.
}
