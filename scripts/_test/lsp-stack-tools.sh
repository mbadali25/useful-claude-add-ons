#!/usr/bin/env bash
# Regression suite for T11's LSP-plugin and stack-tool install steps, in BOTH halves
# of the matched pair: install_lsp_binary/install_csharp_ls_binary/install_pyright_binary/
# typescript_lsp_tsserver_state/install_typescript_lsp_binary/install_angular_language_server/
# install_css_language_server/install_bash_language_server/install_powershell_lsp_plugin/install_pses/
# install_terraform_ls/install_sqls/install_tflint/install_ruff/install_sqlfluff/install_shellcheck/
# install_psscriptanalyzer in scripts/install-prerequisites.sh, and their
# Install-LspBinary/Get-TypeScriptLspTsserverState/Install-TypeScriptLsp/CssLanguageServer/BashLanguageServer/PowerShellLspPlugin/Pses/TerraformLs/Sqls/tflint/ruff/sqlfluff/ShellCheck/PSScriptAnalyzer
# equivalents in scripts/install-prerequisites.ps1. Also lsp_plugin_conflict /
# Get-LspPluginConflict, the rule that keeps two plugins from serving one file
# extension, and the two shipped copies of pses-launch.ps1 being one file.
#
# Idempotency is the point (CLAUDE.md: "both install scripts are idempotent - a new
# step needs a detection branch reporting 'already installed'"), so every function
# below gets at least one already-installed case and one absent case. Neither
# script is run as a whole - only the specific functions are lifted out (by awk,
# the same technique scripts/_test/uv-install.sh uses) and exercised with every
# tool they call stubbed in a throwaway PATH, so nothing here installs anything
# for real.
#
# Needs: bash, coreutils. pwsh is optional - without it the .ps1 cases SKIP loudly
# rather than passing for a reason that isn't real.
#     ./scripts/_test/lsp-stack-tools.sh
# Exit status is 0 when every case passes, 1 otherwise.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$REPO/scripts/install-prerequisites.sh"
PS1SCRIPT="$REPO/scripts/install-prerequisites.ps1"
# Resolved from the AMBIENT PATH, before any case below restricts PATH to a stub
# directory - the last .sh case to run stubs a fake 'pwsh' of its own, and by the
# time the .ps1 half runs, 'command -v pwsh' against a restricted PATH would find
# that stub instead of the real interpreter.
REAL_PWSH="${PWSH:-}"
if [ -z "$REAL_PWSH" ]; then
  REAL_PWSH="$(command -v pwsh 2>/dev/null || true)"
  [ -n "$REAL_PWSH" ] || REAL_PWSH="C:/Program Files/PowerShell/7/pwsh.exe"
fi
PASS=0
FAIL=0
red()   { printf '\033[31m%s\033[0m\n' "$1"; }
green() { printf '\033[32m%s\033[0m\n' "$1"; }

check() {
  # $1 label, $2 expected, $3 actual
  if [ "$2" = "$3" ]; then
    green "  PASS  $1"; PASS=$((PASS+1))
  else
    red "  FAIL  $1"; red "        wanted: $2"; red "        got:    $3"; FAIL=$((FAIL+1))
  fi
}

TMP="$(mktemp -d)" && [ -n "$TMP" ] && [ -d "$TMP" ] || {
  echo "FATAL: mktemp -d failed to produce a directory - refusing to run" >&2
  exit 2
}
trap 'rm -rf "$TMP"' EXIT
# pwsh's startup profile goes in this run's own dir, never the shared
# ~/.cache/powershell one that concurrent pwsh race on (L-0557). pwsh creates it.
export XDG_CACHE_HOME="$TMP/xdg-cache"
# Same TMPDIR pin as uv-install.sh, for the same reason: every case below does
# 'rm -rf "$STUBS"' style cleanup, and TMPDIR is caller-controlled.
_tmpdir="${TMPDIR:-/tmp}"
while [ "$_tmpdir" != "/" ] && [ "${_tmpdir: -1}" = "/" ]; do _tmpdir="${_tmpdir%/}"; done
case "$TMP" in
  "$_tmpdir"/*) ;;
  *)
    echo "FATAL: \$TMP ($TMP) is not under \${TMPDIR:-/tmp} ($_tmpdir) - refusing to run" >&2
    exit 2
    ;;
esac

# --- Lift the real functions out of install-prerequisites.sh -----------------
# Same helpers uv-install.sh lifts (step/ok/warn/skip/run_step/as_root/have), the
# real ensure_uv chain (ruff/sqlfluff route through it, same as graphify), and
# this task's own new block.
eval "$(awk '/^step\(\)/,/^have\(\) \{/' "$SCRIPT")"
eval "$(awk '/^# --- uv, under PEP 668/,/^# --- JSON helper/' "$SCRIPT" | sed '$d')"
# is_selected is a stand-in for the real menu-selection function: the extracted
# range below still carries its own 'if is_selected ...; then ... fi' gates
# (harmless at the top level, never exercised - every case here calls the
# functions directly), and without a stub for it eval fails loudly on both.
is_selected() { return 1; }
eval "$(awk '/^# --- 22\. LSP plugins/,/^# --- Summary/' "$SCRIPT" | sed '$d')"
# The extension-conflict rule lives beside install_group, outside step 22, because
# the repo-plugins row asks it too. Lifted up to (not including) install_group.
eval "$(awk '/^is_windows_shell\(\) \{/,/^install_group\(\) \{/' "$SCRIPT" | sed '$d')"
# It asks the shared core first. With no script file there is none, so the script's own
# rule runs here; installer-state.py covers the shared one.
SCRIPT_FILE=""
eval "$(awk '/^# --- Shared Python core/,/^# --- Detection: marketplaces/' "$SCRIPT" | sed '$d')"
eval "$(awk '/^# --- Detection: what to do with a wanted plugin/,/^# --- Detection: MCP servers/' "$SCRIPT" | sed '$d')"
# What 'claude plugin list' would report, as a space-separated list of bare names,
# and a recorder in place of the real install_plugin: no case here runs claude.
FAKE_INSTALLED=""
plugin_version() { case " $FAKE_INSTALLED " in *" $1 "*) printf '0.1.0'; return 0 ;; esac; return 1; }
PLUGIN_CALLS=""
install_plugin() { PLUGIN_CALLS="$PLUGIN_CALLS$1 "; return 0; }

FAILED_STEPS=()
COUNT_INSTALLED=0
COUNT_UPDATED=0
COUNT_SKIPPED=0

# A curated real-tool copy, built ONCE while PATH is still the ambient one - never
# npm/dotnet/uv/brew/apt-get/pwsh/tflint/shellcheck/ruff/sqlfluff or any other tool
# a function under test might actually reach for, only the handful of coreutils
# the harness itself and the stub scripts need at runtime (mkdir/chmod to build a
# stub, dirname/id/grep because the real functions or their sh stubs call them).
# Every case's PATH is this directory plus a fresh, otherwise-empty stub dir - NOT
# the host's /usr/bin or /bin - so a case testing "tool absent" can never silently
# resolve the real one and install something for real. This is exactly the
# mistake this suite tripped over while it was being written: an early draft
# fell back to "$STUBS:/usr/bin:/bin", and the "no npm" cases found the host's
# real npm and ran real 'npm install -g' commands before this was caught.
# mv/mktemp/unzip/sha256sum/ls are what install_pses and its cases run; curl and
# wget are deliberately NOT copied, so its download can only ever be a stub.
# uname is not copied either: without it is_windows_shell answers "not Windows",
# and the Windows cases stub one.
# Named by its full path for the same reason as pwsh: no case's PATH holds it.
REAL_CYGPATH="$(command -v cygpath 2>/dev/null || true)"
REALTOOLS="$TMP/realtools"
mkdir -p "$REALTOOLS"
for _t in mkdir chmod dirname id grep cat touch cp rm stat mv mktemp unzip sha256sum ls; do
  _src="$(command -v "$_t" 2>/dev/null)" || { echo "no '$_t' on this machine: the cases that need it will fail" >&2; continue; }
  # Native Windows: a wrapper, not a copy. A copied MSYS tool does not find its
  # msys-*.dll files, and with those copied beside it mkdir still made no
  # directory on a windows-latest runner (CLDDEV-331).
  if [ -n "$REAL_CYGPATH" ]; then
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$_src" > "$REALTOOLS/$_t"
    chmod +x "$REALTOOLS/$_t"
  else
    cp "$_src" "$REALTOOLS/$_t"
  fi
done
# A tool that does not work here fails every case below, and none says why.
_why="$(PATH="$REALTOOLS" "$REALTOOLS/mkdir" -p "$TMP/probe" 2>&1)"; _t=$?
if [ ! -d "$TMP/probe" ]; then
  echo "$REALTOOLS/mkdir made no directory (exit $_t): ${_why:-no message}" >&2
  exit 1
fi
unset _t _src _why

STUBS=""
newstubs() {
  # mktemp, not $RANDOM: a repeated number would reuse an earlier case's stubs.
  STUBS="$("$REALTOOLS/mktemp" -d "$TMP/stubs-XXXXXX")" || exit 2
  export PATH="$STUBS:$REALTOOLS"
}
stub() {
  # $1 name, $2.. body lines - a real new file in $STUBS, never a symlink (same
  # rationale as uv-install.sh's stub(): a stub PATH entry must never resolve back
  # onto a real host tool through a link).
  local name="$1"; shift
  printf '#!/bin/sh\n%s\n' "$*" > "$STUBS/$name"
  "$REALTOOLS/chmod" +x "$STUBS/$name"
}
# HOME under $TMP too: ensure_uv's uv_home_is_safe reads it, and nothing here
# should touch the real one.
export HOME="$TMP/home"
mkdir -p "$HOME"
UV_ENSURED=""

# --- Fixtures for the PSES cases, built while PATH is still the ambient one ---
LAUNCHER_A="$REPO/plugin/pwsh-lsp/scripts/pses-launch.ps1"
LAUNCHER_B="$REPO/plugin/powershell-lsp/scripts/pses-launch.ps1"
if [ -f "$LAUNCHER_A" ] && [ -f "$LAUNCHER_B" ] && cmp -s "$LAUNCHER_A" "$LAUNCHER_B"; then
  LAUNCHERS_SAME=yes
else
  LAUNCHERS_SAME=no
fi
# A stand-in for the PSES release zip: the same top-level layout, a few bytes.
# Built with whichever Python resolves (Git Bash ships none - then the cases
# that need it SKIP loudly instead of passing for a reason that is not real).
FIXTURE_ZIP="$TMP/fixture-pses.zip"
FIXTURE_SHA=""
_py=""
for _c in python3 python py; do
  if command -v "$_c" >/dev/null 2>&1 && "$_c" -c 'import zipfile' >/dev/null 2>&1; then _py="$_c"; break; fi
done
if [ -n "$_py" ]; then
  "$_py" -c 'import sys, zipfile
z = zipfile.ZipFile(sys.argv[1], "w")
z.writestr("PowerShellEditorServices/Start-EditorServices.ps1", "# fixture\n")
z.writestr("PSScriptAnalyzer/placeholder.txt", "fixture\n")
z.close()' "$FIXTURE_ZIP"
  FIXTURE_SHA="$(sha256sum "$FIXTURE_ZIP" 2>/dev/null)"; FIXTURE_SHA="${FIXTURE_SHA%% *}"
fi
unset _py _c

# Every PSES case installs into this one directory, and remove_under_tmp is the
# ONLY thing in the new cases that deletes. It refuses anything that is not
# strictly inside this run's own temp root. That is not belt and braces: an
# earlier draft of these cases cleaned up with 'rm -rf "$HOME/.local"', and
# when that text was once executed outside the suite - HOME being the real one
# - it removed a real ~/.local. A destructive helper must carry its own proof of
# where it is, not inherit it from a variable set 600 lines earlier.
PSES_TARGET="$TMP/home/.local/share/powershell-editor-services"
remove_under_tmp() {
  local target="${1:-}"
  if [ -z "${TMP:-}" ] || [ ! -d "$TMP" ]; then
    echo "FATAL: remove_under_tmp called with no temp root - refusing" >&2
    exit 2
  fi
  case "$target" in
    *"/../"*|*"/.."|*"/./"*)
      echo "FATAL: remove_under_tmp '$target' is not a plain path - refusing" >&2
      exit 2 ;;
    "$TMP"/?*) ;;
    *)
      echo "FATAL: remove_under_tmp '$target' is not under \$TMP ($TMP) - refusing" >&2
      exit 2 ;;
  esac
  rm -rf -- "$target"
}
pses_reset() { remove_under_tmp "$PSES_TARGET"; }

echo "=== install_lsp_binary (the shared helper) ==="
newstubs
stub ngserver 'exit 0'
COUNT_INSTALLED=0; COUNT_SKIPPED=0
out="$(install_lsp_binary "Angular language server (ngserver)" "ngserver" true 2>&1)"; rc=$?
check "already-installed: exits 0"         0 "$rc"
check "already-installed: says SKIP"       yes "$(case "$out" in *SKIP*) echo yes;; *) echo no;; esac)"
check "already-installed: does not count as installed" 0 "$COUNT_INSTALLED"

newstubs
COUNT_INSTALLED=0
install_lsp_binary "Angular language server (ngserver)" "ngserver" true >/dev/null 2>&1; rc=$?
check "absent, install succeeds but leaves nothing on PATH: exits 1" 1 "$rc"

newstubs
stub ngserver 'exit 0'
# ngserver already present, so the install command (a guaranteed failure) is never
# reached - this is the "already installed" branch, not a false pass on the "the
# install command failed" branch.
COUNT_INSTALLED=0
install_lsp_binary "Angular language server (ngserver)" "ngserver" false >/dev/null 2>&1; rc=$?
check "already-installed short-circuits before the install command" 0 "$rc"

newstubs
# The install command itself "succeeds" (exit 0) and creates the probe binary,
# simulating a real 'npm install -g @angular/language-server'.
cat > "$STUBS/fake-installer" <<'EOF'
#!/bin/sh
printf '#!/bin/sh\nexit 0\n' > "$FAKE_PROBE_TARGET"
chmod +x "$FAKE_PROBE_TARGET"
EOF
chmod +x "$STUBS/fake-installer"
export FAKE_PROBE_TARGET="$STUBS/ngserver"
COUNT_INSTALLED=0
install_lsp_binary "Angular language server (ngserver)" "ngserver" fake-installer >/dev/null 2>&1; rc=$?
check "absent, install produces the binary: exits 0"          0 "$rc"
check "absent, install produces the binary: counted installed" 1 "$COUNT_INSTALLED"
unset FAKE_PROBE_TARGET

echo "=== install_csharp_ls_binary / install_pyright_binary / install_typescript_lsp_binary / install_angular_language_server ==="
newstubs
out="$(install_csharp_ls_binary 2>&1)"; rc=$?
check "csharp-ls: no dotnet on PATH -> warns and fails" 1 "$rc"
check "csharp-ls: names dotnet"                          yes "$(case "$out" in *dotnet*) echo yes;; *) echo no;; esac)"

newstubs
stub dotnet 'exit 0'
stub csharp-ls 'exit 0'
COUNT_SKIPPED=0
install_csharp_ls_binary >/dev/null 2>&1; rc=$?
check "csharp-ls: already installed -> exits 0"     0 "$rc"
check "csharp-ls: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
out="$(install_pyright_binary 2>&1)"; rc=$?
check "pyright-langserver: no npm -> warns and fails" 1 "$rc"
check "pyright-langserver: names npm"                  yes "$(case "$out" in *npm*) echo yes;; *) echo no;; esac)"

newstubs
stub npm 'exit 0'
stub pyright-langserver 'exit 0'
COUNT_SKIPPED=0
install_pyright_binary >/dev/null 2>&1; rc=$?
check "pyright-langserver: already installed -> exits 0"     0 "$rc"
check "pyright-langserver: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
out="$(install_typescript_lsp_binary 2>&1)"; rc=$?
check "typescript-language-server: no npm -> warns and fails" 1 "$rc"

newstubs
stub npm 'exit 0'
stub typescript-language-server 'exit 0'
COUNT_SKIPPED=0
install_typescript_lsp_binary >/dev/null 2>&1; rc=$?
check "typescript-language-server: already installed -> exits 0"     0 "$rc"
check "typescript-language-server: already installed -> counted skip" 1 "$COUNT_SKIPPED"

echo "=== typescript-language-server: the TypeScript it falls back to must ship lib/tsserver.js ==="
# A fake npm that behaves like the registry did on 2026-10-12, when this was found:
# a bare 'typescript' resolves to 7, which has lib/tsc.js and NO lib/tsserver.js;
# 'typescript@6' has both. 'npm root -g' answers $FAKE_NPM_ROOT, 'npm config get
# prefix' a directory this user can write (so npm_install_global never reaches for
# sudo), and every 'install' is appended to $FAKE_NPM_LOG. Reintroduce the unpinned
# 'npm_install_global typescript-language-server typescript' in
# install_typescript_lsp_binary and the "fresh machine" cases below go red.
fakenpm() {
  local base
  base="$("$REALTOOLS/mktemp" -d "$TMP/npmroot-XXXXXX")" || exit 2
  export FAKE_NPM_ROOT="$base/lib/node_modules"
  export FAKE_NPM_LOG="$FAKE_NPM_ROOT/../install.log"
  export FAKE_NPM_BIN="$STUBS"
  mkdir -p "$FAKE_NPM_ROOT"
  : > "$FAKE_NPM_LOG"
  cat > "$STUBS/npm" <<'NPMEOF'
#!/bin/sh
case "$1 $2" in
  "root -g") echo "$FAKE_NPM_ROOT"; exit 0 ;;
  "config get") dirname "$FAKE_NPM_ROOT"; exit 0 ;;
  "install -g") ;;
  *) exit 0 ;;
esac
shift 2
echo "$*" >> "$FAKE_NPM_LOG"
for pkg in "$@"; do
  case "$pkg" in
    typescript-language-server)
      mkdir -p "$FAKE_NPM_ROOT/typescript-language-server/lib"
      printf '#!/bin/sh\nexit 0\n' > "$FAKE_NPM_BIN/typescript-language-server"
      chmod +x "$FAKE_NPM_BIN/typescript-language-server" ;;
    typescript@6)
      rm -rf "$FAKE_NPM_ROOT/typescript"
      mkdir -p "$FAKE_NPM_ROOT/typescript/lib"
      touch "$FAKE_NPM_ROOT/typescript/lib/tsc.js" "$FAKE_NPM_ROOT/typescript/lib/tsserver.js" ;;
    typescript)
      rm -rf "$FAKE_NPM_ROOT/typescript"
      mkdir -p "$FAKE_NPM_ROOT/typescript/lib"
      touch "$FAKE_NPM_ROOT/typescript/lib/tsc.js" ;;
  esac
done
exit 0
NPMEOF
  chmod +x "$STUBS/npm"
}
# has_text TEXT NEEDLE: a substring test on any text. Not named 'has': the .ps1 half
# below defines its own one-argument has() (a whole-line match on $out), and a
# shared name meant whichever came last answered both - so the .ps1 typescript
# cases asked the wrong question and reported themselves skipped.
has_text() { case "$1" in *"$2"*) echo yes;; *) echo no;; esac; }

newstubs; fakenpm
check "tsserver state: server not under npm's global root -> unknown" unknown "$(typescript_lsp_tsserver_state)"
mkdir -p "$FAKE_NPM_ROOT/typescript-language-server"
check "tsserver state: no typescript at all -> absent" absent "$(typescript_lsp_tsserver_state)"
mkdir -p "$FAKE_NPM_ROOT/typescript/lib"; touch "$FAKE_NPM_ROOT/typescript/lib/tsc.js"
check "tsserver state: global typescript with tsc.js only (7) -> no-tsserver" no-tsserver "$(typescript_lsp_tsserver_state)"
touch "$FAKE_NPM_ROOT/typescript/lib/tsserver.js"
check "tsserver state: global typescript with lib/tsserver.js -> ok" ok "$(typescript_lsp_tsserver_state)"
# Node resolves the server's own node_modules before the global root, so a nested
# copy without a tsserver shadows a good global one - and the reverse.
mkdir -p "$FAKE_NPM_ROOT/typescript-language-server/node_modules/typescript/lib"
check "tsserver state: nested copy without tsserver shadows a good global -> no-tsserver" no-tsserver "$(typescript_lsp_tsserver_state)"
touch "$FAKE_NPM_ROOT/typescript-language-server/node_modules/typescript/lib/tsserver.js"
rm -f "$FAKE_NPM_ROOT/typescript/lib/tsserver.js"
check "tsserver state: nested copy with tsserver beats a global 7 -> ok" ok "$(typescript_lsp_tsserver_state)"
newstubs
check "tsserver state: no npm -> unknown, not ok" unknown "$(typescript_lsp_tsserver_state)"

# The reported machine: binary on PATH, global typescript 7. The old check said
# "already installed". It must fail, say why, name the fix - and install nothing,
# because replacing a global typescript changes that user's 'tsc'.
newstubs; fakenpm
stub typescript-language-server 'exit 0'
mkdir -p "$FAKE_NPM_ROOT/typescript-language-server" "$FAKE_NPM_ROOT/typescript/lib"
touch "$FAKE_NPM_ROOT/typescript/lib/tsc.js"
COUNT_SKIPPED=0; COUNT_INSTALLED=0
out="$(install_typescript_lsp_binary 2>&1)"; rc=$?
check "on PATH + global typescript 7: fails, not 'already installed'" 1 "$rc"
check "on PATH + global typescript 7: no SKIP line"                    no  "$(has_text "$out" SKIP)"
check "on PATH + global typescript 7: names lib/tsserver.js"           yes "$(has_text "$out" lib/tsserver.js)"
check "on PATH + global typescript 7: names the fix"                   yes "$(has_text "$out" 'npm install -g typescript@6')"
check "on PATH + global typescript 7: installs nothing (tsc untouched)" "" "$(cat "$FAKE_NPM_LOG")"

# Binary on PATH, no typescript anywhere: nothing to replace, so it is repaired.
newstubs; fakenpm
stub typescript-language-server 'exit 0'
mkdir -p "$FAKE_NPM_ROOT/typescript-language-server"
COUNT_SKIPPED=0; COUNT_INSTALLED=0
install_typescript_lsp_binary >/dev/null 2>&1; rc=$?
check "on PATH + no typescript: exits 0"                    0 "$rc"
check "on PATH + no typescript: installs typescript@6 only" "typescript@6" "$(cat "$FAKE_NPM_LOG")"
check "on PATH + no typescript: counted installed, not skipped" "1/0" "$COUNT_INSTALLED/$COUNT_SKIPPED"
check "on PATH + no typescript: tsserver.js now present"    ok "$(typescript_lsp_tsserver_state)"
COUNT_SKIPPED=0; COUNT_INSTALLED=0
install_typescript_lsp_binary >/dev/null 2>&1; rc=$?
check "re-run after the repair: counted skip, nothing installed" "0/1/0" "$rc/$COUNT_SKIPPED/$COUNT_INSTALLED"

# Fresh machine: the server AND a typescript it can run. This is the sabotage
# target - an unpinned 'typescript' here leaves no lib/tsserver.js behind.
newstubs; fakenpm
COUNT_SKIPPED=0; COUNT_INSTALLED=0
install_typescript_lsp_binary >/dev/null 2>&1; rc=$?
check "fresh machine: exits 0"                               0 "$rc"
check "fresh machine: what it leaves behind has lib/tsserver.js" ok "$(typescript_lsp_tsserver_state)"
check "fresh machine: never installs an unpinned typescript" no "$(grep -Eq '(^| )typescript( |$)' "$FAKE_NPM_LOG" && echo yes || echo no)"
check "fresh machine: counted once"                          1 "$COUNT_INSTALLED"

# Fresh server, but a good global typescript is already there: leave it alone.
newstubs; fakenpm
mkdir -p "$FAKE_NPM_ROOT/typescript/lib"; touch "$FAKE_NPM_ROOT/typescript/lib/tsserver.js"
install_typescript_lsp_binary >/dev/null 2>&1; rc=$?
check "fresh server + usable global typescript: exits 0, typescript not reinstalled" "0 typescript-language-server" "$rc $(cat "$FAKE_NPM_LOG")"

# Present, but installed some other way (not under npm's global root): unknown is
# reported as unknown, and nothing is installed over it.
newstubs; fakenpm
stub typescript-language-server 'exit 0'
COUNT_SKIPPED=0
out="$(install_typescript_lsp_binary 2>&1)"; rc=$?
check "on PATH, not under npm's root: exits 0"            0 "$rc"
check "on PATH, not under npm's root: says it could not check" yes "$(has_text "$out" 'could not check')"
check "on PATH, not under npm's root: installs nothing"   "" "$(cat "$FAKE_NPM_LOG")"
unset FAKE_NPM_ROOT FAKE_NPM_LOG FAKE_NPM_BIN

newstubs
out="$(install_angular_language_server 2>&1)"; rc=$?
check "ngserver: no npm -> warns and fails" 1 "$rc"

newstubs
stub npm 'exit 0'
stub ngserver 'exit 0'
COUNT_SKIPPED=0
install_angular_language_server >/dev/null 2>&1; rc=$?
check "ngserver: already installed -> exits 0"     0 "$rc"
check "ngserver: already installed -> counted skip" 1 "$COUNT_SKIPPED"

echo "=== install_css_language_server ==="
newstubs
stub vscode-css-language-server 'exit 0'
COUNT_SKIPPED=0; COUNT_INSTALLED=0
install_css_language_server >/dev/null 2>&1; rc=$?
check "css: already installed, no npm -> exits 0"       0 "$rc"
check "css: already installed -> counted skip"          1 "$COUNT_SKIPPED"
check "css: already installed -> not counted installed" 0 "$COUNT_INSTALLED"

newstubs
COUNT_INSTALLED=0
out="$(install_css_language_server 2>&1)"; rc=$?
check "css: no npm -> warns and fails"             1 "$rc"
check "css: no npm -> names npm"                   yes "$(case "$out" in *"npm not found"*) echo yes;; *) echo no;; esac)"
check "css: no npm -> does not count as installed" 0 "$COUNT_INSTALLED"

newstubs
# The stub records its argv and only produces the binary for the right package:
# an npm that installed something for any argument would pass a typo in the name,
# and the package name (vscode-langservers-extracted) is not the command name.
# 'npm config get prefix' is npm_install_global asking where it would write: it is
# answered with this writable stub directory, so the install never goes through
# as_root, and it is not logged as an install.
NPM_ARGS="$TMP/css-npm-args"
: > "$NPM_ARGS"
export NPM_ARGS_FILE="$NPM_ARGS" CSS_STUB_DIR="$STUBS"
cat > "$STUBS/npm" <<'EOF'
#!/bin/sh
if [ "$1" = "config" ]; then echo "$CSS_STUB_DIR"; exit 0; fi
echo "$@" >> "$NPM_ARGS_FILE"
if [ "$1" = "install" ] && [ "$2" = "-g" ] && [ "$3" = "vscode-langservers-extracted" ]; then
  printf '#!/bin/sh\nexit 0\n' > "$CSS_STUB_DIR/vscode-css-language-server"
  chmod +x "$CSS_STUB_DIR/vscode-css-language-server"
fi
exit 0
EOF
chmod +x "$STUBS/npm"
COUNT_INSTALLED=0
install_css_language_server >/dev/null 2>&1; rc=$?
check "css: npm present, installs -> exits 0"           0 "$rc"
check "css: npm present, installs -> counted installed" 1 "$COUNT_INSTALLED"
check "css: npm asked for vscode-langservers-extracted" "install -g vscode-langservers-extracted" "$(cat "$NPM_ARGS")"
unset NPM_ARGS_FILE CSS_STUB_DIR

newstubs
# npm "succeeds" and leaves nothing on PATH: must not be reported as installed.
# Every npm stub from here on answers 'config get prefix' with its own (writable)
# directory, so npm_install_global runs the stub itself rather than as_root.
# shellcheck disable=SC2016  # $1/$0 belong to the stub script, expanded when it runs
stub npm 'if [ "$1" = "config" ]; then dirname "$0"; fi; exit 0'
COUNT_INSTALLED=0
install_css_language_server >/dev/null 2>&1; rc=$?
check "css: npm exits 0 but no binary -> fails"       1 "$rc"
check "css: npm exits 0 but no binary -> not counted" 0 "$COUNT_INSTALLED"

newstubs
# shellcheck disable=SC2016  # $1/$0 belong to the stub script, expanded when it runs
stub npm 'if [ "$1" = "config" ]; then dirname "$0"; exit 0; fi; exit 1'
COUNT_INSTALLED=0
install_css_language_server >/dev/null 2>&1; rc=$?
check "css: npm install fails -> exits 1"     1 "$rc"
check "css: npm install fails -> not counted" 0 "$COUNT_INSTALLED"

echo "=== install_bash_language_server ==="
newstubs
stub bash-language-server 'exit 0'
COUNT_SKIPPED=0; COUNT_INSTALLED=0
install_bash_language_server >/dev/null 2>&1; rc=$?
check "bash-ls: already installed, no npm -> exits 0"       0 "$rc"
check "bash-ls: already installed -> counted skip"          1 "$COUNT_SKIPPED"
check "bash-ls: already installed -> not counted installed" 0 "$COUNT_INSTALLED"

newstubs
COUNT_INSTALLED=0
out="$(install_bash_language_server 2>&1)"; rc=$?
check "bash-ls: no npm -> warns and fails" 1 "$rc"
check "bash-ls: no npm -> names npm"       yes "$(case "$out" in *"npm not found"*) echo yes;; *) echo no;; esac)"

newstubs
# Node 18: npm would only warn (EBADENGINE) and install a server that cannot
# start. The npm stub records any call, and there must be none.
NPM_ARGS="$TMP/bash-npm-args-old-node"
: > "$NPM_ARGS"
export NPM_ARGS_FILE="$NPM_ARGS"
stub node 'echo v18.20.4'
stub npm 'echo "$@" >> "$NPM_ARGS_FILE"; exit 0'
out="$(install_bash_language_server 2>&1)"; rc=$?
check "bash-ls: Node 18 -> fails"            1   "$rc"
check "bash-ls: Node 18 -> names Node.js 20" yes "$(case "$out" in *"Node.js 20 or newer"*) echo yes;; *) echo no;; esac)"
check "bash-ls: Node 18 -> npm never ran"    ""  "$(cat "$NPM_ARGS")"

newstubs
# The stub records its argv and only produces the binary for the right package.
NPM_ARGS="$TMP/bash-npm-args"
: > "$NPM_ARGS"
export NPM_ARGS_FILE="$NPM_ARGS" BASH_STUB_DIR="$STUBS"
stub node 'echo v22.22.1'
stub npm 'if [ "$1" = "config" ]; then dirname "$0"; exit 0; fi; echo "$@" >> "$NPM_ARGS_FILE"; if [ "$1" = "install" ] && [ "$2" = "-g" ] && [ "$3" = "bash-language-server" ]; then printf "#!/bin/sh\nexit 0\n" > "$BASH_STUB_DIR/bash-language-server"; chmod +x "$BASH_STUB_DIR/bash-language-server"; fi; exit 0'
COUNT_INSTALLED=0
install_bash_language_server >/dev/null 2>&1; rc=$?
check "bash-ls: npm present, installs -> exits 0"           0 "$rc"
check "bash-ls: npm present, installs -> counted installed" 1 "$COUNT_INSTALLED"
check "bash-ls: npm asked for bash-language-server"         "install -g bash-language-server" "$(cat "$NPM_ARGS")"
unset NPM_ARGS_FILE BASH_STUB_DIR

newstubs
# No node on PATH at all: the version is unknown, and unknown is left to npm
# rather than treated as too old.
export BASH_STUB_DIR="$STUBS"
stub npm 'if [ "$1" = "config" ]; then dirname "$0"; exit 0; fi; printf "#!/bin/sh\nexit 0\n" > "$BASH_STUB_DIR/bash-language-server"; chmod +x "$BASH_STUB_DIR/bash-language-server"; exit 0'
install_bash_language_server >/dev/null 2>&1; rc=$?
check "bash-ls: node version unreadable -> not refused" 0 "$rc"
unset BASH_STUB_DIR

newstubs
# shellcheck disable=SC2016  # $1/$0 belong to the stub script, expanded when it runs
stub npm 'if [ "$1" = "config" ]; then dirname "$0"; fi; exit 0'
COUNT_INSTALLED=0
install_bash_language_server >/dev/null 2>&1; rc=$?
check "bash-ls: npm exits 0 but no binary -> fails"       1 "$rc"
check "bash-ls: npm exits 0 but no binary -> not counted" 0 "$COUNT_INSTALLED"

echo "=== lsp_plugin_conflict (one language server per file extension) ==="
blocked() { lsp_plugin_conflict "$1" >/dev/null 2>&1 && echo yes || echo no; }
newstubs
FAKE_INSTALLED=""
check "an unrelated plugin is never blocked"                  no  "$(blocked crew)"
# Python is not this rule's business: the official pyright-lsp is installed as
# before, whatever else is on the machine.
check "pyright-lsp is never blocked"                          no  "$(blocked pyright-lsp)"
FAKE_INSTALLED="powershell-lsp"
check "powershell-lsp: already installed itself -> never blocked" no "$(blocked powershell-lsp)"
FAKE_INSTALLED=""
check "pwsh-lsp: no pwsh on PATH -> blocked"                  yes "$(blocked pwsh-lsp)"
check "powershell-lsp: not Windows -> blocked"                yes "$(blocked powershell-lsp)"
newstubs
stub pwsh 'exit 0'
check "pwsh-lsp: pwsh on PATH -> allowed"                     no  "$(blocked pwsh-lsp)"
FAKE_INSTALLED="powershell-lsp"
check "pwsh-lsp: powershell-lsp installed -> blocked"         yes "$(blocked pwsh-lsp)"
FAKE_INSTALLED=""
newstubs
stub uname 'echo MINGW64_NT-10.0-19045'
check "powershell-lsp: Windows, no pwsh -> allowed"            no  "$(blocked powershell-lsp)"
FAKE_INSTALLED="pwsh-lsp"
check "powershell-lsp: Windows, pwsh-lsp installed -> blocked" yes "$(blocked powershell-lsp)"
FAKE_INSTALLED=""
stub pwsh 'exit 0'
check "powershell-lsp: Windows WITH pwsh -> blocked"           yes "$(blocked powershell-lsp)"
# With both PowerShell plugins asked for on one machine, exactly one goes in,
# whichever order they are asked in. This is the repo-plugins row, where both
# are ticked by default. PATH still holds the MINGW uname and the pwsh stub.
for _order in "powershell-lsp pwsh-lsp" "pwsh-lsp powershell-lsp"; do
  PLUGIN_CALLS=""; FAKE_INSTALLED=""
  for _p in $_order; do install_plugin_unless_conflict "$_p@useful-claude-add-ons" >/dev/null 2>&1; done
  check "Windows with pwsh, asked '$_order' -> only pwsh-lsp" "pwsh-lsp@useful-claude-add-ons " "$PLUGIN_CALLS"
done
newstubs
stub uname 'echo MINGW64_NT-10.0-19045'
for _order in "powershell-lsp pwsh-lsp" "pwsh-lsp powershell-lsp"; do
  PLUGIN_CALLS=""; FAKE_INSTALLED=""
  for _p in $_order; do install_plugin_unless_conflict "$_p@useful-claude-add-ons" >/dev/null 2>&1; done
  check "Windows without pwsh, asked '$_order' -> only powershell-lsp" "powershell-lsp@useful-claude-add-ons " "$PLUGIN_CALLS"
done
newstubs
stub pwsh 'exit 0'
for _order in "powershell-lsp pwsh-lsp" "pwsh-lsp powershell-lsp"; do
  PLUGIN_CALLS=""; FAKE_INSTALLED=""
  for _p in $_order; do install_plugin_unless_conflict "$_p@useful-claude-add-ons" >/dev/null 2>&1; done
  check "Linux with pwsh, asked '$_order' -> only pwsh-lsp" "pwsh-lsp@useful-claude-add-ons " "$PLUGIN_CALLS"
done
newstubs
for _order in "powershell-lsp pwsh-lsp" "pwsh-lsp powershell-lsp"; do
  PLUGIN_CALLS=""; FAKE_INSTALLED=""
  for _p in $_order; do install_plugin_unless_conflict "$_p@useful-claude-add-ons" >/dev/null 2>&1; done
  check "Linux without pwsh, asked '$_order' -> neither" "" "$PLUGIN_CALLS"
done
unset _order _p
newstubs
FAKE_INSTALLED=""
out="$(install_plugin_unless_conflict "powershell-lsp@useful-claude-add-ons" 2>&1)"; rc=$?
PLUGIN_CALLS=""
install_plugin_unless_conflict "powershell-lsp@useful-claude-add-ons" >/dev/null 2>&1
check "blocked install is not a failed step"         0   "$rc"
check "blocked install says it is not installing"    yes "$(case "$out" in *"not installing 'powershell-lsp@useful-claude-add-ons'"*) echo yes;; *) echo no;; esac)"
check "blocked install never reaches install_plugin" ""  "$PLUGIN_CALLS"
PLUGIN_CALLS=""
install_plugin_unless_conflict "crew@useful-claude-add-ons" >/dev/null 2>&1
check "unblocked install reaches install_plugin" "crew@useful-claude-add-ons " "$PLUGIN_CALLS"

echo "=== install_powershell_lsp_plugin (one per machine) ==="
newstubs
PLUGIN_CALLS=""; FAKE_INSTALLED=""
out="$(install_powershell_lsp_plugin 2>&1)"; rc=$?
check "no pwsh, not Windows -> fails"      1   "$rc"
check "no pwsh, not Windows -> names pwsh" yes "$(case "$out" in *"pwsh (PowerShell 7) not found"*) echo yes;; *) echo no;; esac)"
newstubs
stub pwsh 'exit 0'
PLUGIN_CALLS=""
install_powershell_lsp_plugin >/dev/null 2>&1; rc=$?
check "pwsh present -> exits 0"           0 "$rc"
check "pwsh present -> installs pwsh-lsp" "pwsh-lsp@useful-claude-add-ons " "$PLUGIN_CALLS"
newstubs
stub uname 'echo MINGW64_NT-10.0-19045'
PLUGIN_CALLS=""
install_powershell_lsp_plugin >/dev/null 2>&1; rc=$?
check "Windows, no pwsh -> installs powershell-lsp" "powershell-lsp@useful-claude-add-ons " "$PLUGIN_CALLS"

echo "=== install_pses (pinned release zip, sha256-verified) ==="
check "the two shipped pses-launch.ps1 copies are byte-identical" yes "$LAUNCHERS_SAME"
check "PSES_SHA256 is a full sha256"  yes "$(case "$PSES_SHA256" in *[!0-9a-f]*) echo no;; *) [ "${#PSES_SHA256}" -eq 64 ] && echo yes || echo no;; esac)"
check "PSES_VERSION is a release tag" yes "$(case "$PSES_VERSION" in v[0-9]*.[0-9]*.[0-9]*) echo yes;; *) echo no;; esac)"
REAL_PSES_SHA256="$PSES_SHA256"
unset PSES_BUNDLE_PATH LOCALAPPDATA
newstubs
check "pses_dir: Linux default is under ~/.local/share" "$PSES_TARGET" "$(pses_dir)"
export PSES_BUNDLE_PATH="$TMP/elsewhere"
check "pses_dir: PSES_BUNDLE_PATH wins" "$TMP/elsewhere" "$(pses_dir)"
unset PSES_BUNDLE_PATH
stub uname 'echo MINGW64_NT-10.0-19045'
export LOCALAPPDATA='C:\Users\someone\AppData\Local'
check "pses_dir: Windows default is under LOCALAPPDATA" "C:/Users/someone/AppData/Local/powershell-editor-services" "$(pses_dir)"
unset LOCALAPPDATA
check "pses_dir: Windows without LOCALAPPDATA falls back to the home rule" "$PSES_TARGET" "$(pses_dir)"
# The launcher has to name the same two default directories the installers do.
check "the launcher and both installers name one directory" yes "$(grep -q "'powershell-editor-services'" "$LAUNCHER_A" && grep -q 'LOCALAPPDATA' "$LAUNCHER_A" && grep -q "'powershell-editor-services'" "$PS1SCRIPT" && grep -q '/powershell-editor-services' "$SCRIPT" && echo yes || echo no)"

pses_leftovers() {
  local n=0 f
  for f in "$TMP/home/.local/share"/.pses-install.*; do [ -e "$f" ] && n=$((n+1)); done
  printf '%d' "$n"
}
# A curl that "downloads" the fixture and records the URL it was asked for.
PSES_URLS="$TMP/pses-urls"
: > "$PSES_URLS"
export PSES_URL_FILE="$PSES_URLS" PSES_FIXTURE="$FIXTURE_ZIP"
pses_curl_stub() {
  stub curl 'out=""; url=""; while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift ;; -*) ;; *) url="$1" ;; esac; shift; done; echo "$url" >> "$PSES_URL_FILE"; cp "$PSES_FIXTURE" "$out"'
}

newstubs; pses_reset
mkdir -p "$PSES_TARGET/PowerShellEditorServices"
: > "$PSES_TARGET/PowerShellEditorServices/Start-EditorServices.ps1"
out="$(install_pses 2>&1)"; rc=$?
COUNT_SKIPPED=0; COUNT_INSTALLED=0
install_pses >/dev/null 2>&1
check "pses: already installed -> exits 0"               0   "$rc"
check "pses: already installed -> says so"               yes "$(case "$out" in *"already installed"*) echo yes;; *) echo no;; esac)"
check "pses: already installed -> counted skip"          1   "$COUNT_SKIPPED"
check "pses: already installed -> not counted installed" 0   "$COUNT_INSTALLED"

newstubs; pses_reset
pses_curl_stub
out="$(install_pses 2>&1)"; rc=$?
check "pses: no pwsh, not Windows -> fails"      1   "$rc"
check "pses: no pwsh, not Windows -> names pwsh" yes "$(case "$out" in *"pwsh not found"*) echo yes;; *) echo no;; esac)"
check "pses: no pwsh -> nothing written"         no  "$([ -e "$PSES_TARGET" ] && echo yes || echo no)"
check "pses: no pwsh -> nothing downloaded"      ""  "$(cat "$PSES_URLS")"

newstubs; pses_reset
stub pwsh 'exit 0'
out="$(install_pses 2>&1)"; rc=$?
check "pses: no curl or wget -> fails"             1   "$rc"
check "pses: no curl or wget -> names them"        yes "$(case "$out" in *"neither curl nor wget"*) echo yes;; *) echo no;; esac)"
check "pses: no curl or wget -> no directory left" no  "$([ -e "$PSES_TARGET" ] && echo yes || echo no)"
check "pses: no curl or wget -> no temp dir left"  0   "$(pses_leftovers)"

newstubs; pses_reset
stub pwsh 'exit 0'
stub curl 'exit 22'
out="$(install_pses 2>&1)"; rc=$?
check "pses: download fails -> fails"             1  "$rc"
check "pses: download fails -> no directory left" no "$([ -e "$PSES_TARGET" ] && echo yes || echo no)"
check "pses: download fails -> no temp dir left"  0  "$(pses_leftovers)"

newstubs; pses_reset
stub pwsh 'exit 0'
mkdir -p "$PSES_TARGET"; : > "$PSES_TARGET/mine.txt"
pses_curl_stub
out="$(install_pses 2>&1)"; rc=$?
check "pses: directory exists without PSES -> fails"           1   "$rc"
check "pses: directory exists without PSES -> says so"         yes "$(case "$out" in *"not overwriting"*) echo yes;; *) echo no;; esac)"
check "pses: directory exists without PSES -> not overwritten" yes "$([ -f "$PSES_TARGET/mine.txt" ] && echo yes || echo no)"

if [ -z "$FIXTURE_SHA" ]; then
  echo "SKIPPED: no python to build a fixture zip - install_pses's sha256-mismatch and install cases went unverified in this run."
else
  newstubs; pses_reset
  stub pwsh 'exit 0'
  pses_curl_stub
  : > "$PSES_URLS"
  # The real pin against an archive that is not the pinned one: what a tampered
  # or replaced download looks like. Must refuse and leave nothing behind.
  PSES_SHA256="$REAL_PSES_SHA256"
  out="$(install_pses 2>&1)"; rc=$?
  COUNT_INSTALLED=0
  install_pses >/dev/null 2>&1
  check "pses: sha256 mismatch -> fails"                 1   "$rc"
  check "pses: sha256 mismatch -> says MISMATCH"         yes "$(case "$out" in *"sha256 MISMATCH"*) echo yes;; *) echo no;; esac)"
  check "pses: sha256 mismatch -> names both digests"    yes "$(case "$out" in *"$REAL_PSES_SHA256"*"$FIXTURE_SHA"*) echo yes;; *) echo no;; esac)"
  check "pses: sha256 mismatch -> nothing installed"     no  "$([ -e "$PSES_TARGET" ] && echo yes || echo no)"
  check "pses: sha256 mismatch -> no temp dir left"      0   "$(pses_leftovers)"
  check "pses: sha256 mismatch -> not counted installed" 0   "$COUNT_INSTALLED"
  check "pses: downloads the pinned release asset"       "https://github.com/PowerShell/PowerShellEditorServices/releases/download/$PSES_VERSION/PowerShellEditorServices.zip" "$(IFS= read -r _l < "$PSES_URLS"; printf '%s' "${_l:-}")"

  newstubs; pses_reset
  stub pwsh 'exit 0'
  pses_curl_stub
  # No digest tool at all: "could not tell" is a refusal, never a match. The
  # digest would match if it could be computed - that is the point of the case.
  mv "$REALTOOLS/sha256sum" "$REALTOOLS/sha256sum.off"
  PSES_SHA256="$FIXTURE_SHA"
  out="$(install_pses 2>&1)"; rc=$?
  mv "$REALTOOLS/sha256sum.off" "$REALTOOLS/sha256sum"
  check "pses: no digest tool -> fails"              1   "$rc"
  check "pses: no digest tool -> says cannot verify" yes "$(case "$out" in *"cannot verify"*) echo yes;; *) echo no;; esac)"
  check "pses: no digest tool -> nothing installed"  no  "$([ -e "$PSES_TARGET" ] && echo yes || echo no)"

  newstubs; pses_reset
  stub pwsh 'exit 0'
  pses_curl_stub
  PSES_SHA256="$FIXTURE_SHA"
  COUNT_INSTALLED=0
  install_pses >/dev/null 2>&1; rc=$?
  check "pses: digest matches -> exits 0"           0   "$rc"
  check "pses: digest matches -> counted installed" 1   "$COUNT_INSTALLED"
  check "pses: digest matches -> start script where the launcher looks" yes "$([ -f "$PSES_TARGET/PowerShellEditorServices/Start-EditorServices.ps1" ] && echo yes || echo no)"
  check "pses: digest matches -> bundled modules beside it" yes "$([ -d "$PSES_TARGET/PSScriptAnalyzer" ] && echo yes || echo no)"
  check "pses: digest matches -> no temp dir left"  0   "$(pses_leftovers)"
  # Second run with the pin put back to one that would now MISMATCH: detection
  # comes first, so nothing is downloaded and nothing fails.
  PSES_SHA256="$REAL_PSES_SHA256"
  : > "$PSES_URLS"
  COUNT_SKIPPED=0
  install_pses >/dev/null 2>&1; rc=$?
  check "pses: second run -> already installed" "0 1" "$rc $COUNT_SKIPPED"
  check "pses: second run -> no download"       ""    "$(cat "$PSES_URLS")"

  # CLDDEV-336: the comparison ignores case (a pin may be pasted in capitals), and
  # does so without ${var,,}, which bash 3.2 cannot run.
  newstubs; pses_reset
  stub pwsh 'exit 0'
  pses_curl_stub
  upper="$FIXTURE_SHA"
  for pair in aA bB cC dD eE fF; do upper="${upper//${pair:0:1}/${pair:1:1}}"; done
  PSES_SHA256="$upper"
  install_pses >/dev/null 2>&1; rc=$?
  check "pses: an upper-case pin still matches" 0 "$rc"
fi
PSES_SHA256="$REAL_PSES_SHA256"
pses_reset
unset PSES_URL_FILE PSES_FIXTURE

echo "=== remove_under_tmp (the guard on this suite's own cleanup) ==="
# Each refusal runs in a subshell, because refusing is 'exit 2'.
mkdir -p "$TMP/guard-victim"
( remove_under_tmp "$TMP/guard-victim/../guard-victim" ) >/dev/null 2>&1; rc=$?
check "a path with .. is refused"                2   "$rc"
# A path that does not exist, so that even a sabotaged guard removes nothing.
( remove_under_tmp "/nonexistent-outside-the-temp-root/x" ) >/dev/null 2>&1; rc=$?
check "a path outside the temp root is refused"  2   "$rc"
( remove_under_tmp "$TMP" ) >/dev/null 2>&1; rc=$?
check "the temp root itself is refused"          2   "$rc"
( remove_under_tmp "" ) >/dev/null 2>&1; rc=$?
check "an empty path is refused"                 2   "$rc"
# TMP is emptied inside a child bash, not a ( ) group, so the parent's own TMP
# is visibly untouched rather than "modified in a subshell".
"$BASH" -c "$(declare -f remove_under_tmp); TMP=''; remove_under_tmp /nonexistent-guard-victim" >/dev/null 2>&1; rc=$?
check "an empty temp root is refused"            2   "$rc"
check "none of the refusals removed anything"    yes "$([ -d "$TMP/guard-victim" ] && echo yes || echo no)"
( remove_under_tmp "$TMP/guard-victim" ) >/dev/null 2>&1; rc=$?
check "a path under the temp root is removed"    "0 no" "$rc $([ -e "$TMP/guard-victim" ] && echo yes || echo no)"

echo "=== install_terraform_ls ==="
newstubs
stub terraform-ls 'exit 0'
COUNT_SKIPPED=0
install_terraform_ls >/dev/null 2>&1; rc=$?
check "terraform-ls: already installed -> exits 0"     0 "$rc"
check "terraform-ls: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
COUNT_INSTALLED=0
out="$(install_terraform_ls 2>&1)"; rc=$?
check "terraform-ls: no brew -> warns and fails"            1 "$rc"
check "terraform-ls: no brew -> names the release site"     yes "$(case "$out" in *releases.hashicorp.com/terraform-ls*) echo yes;; *) echo no;; esac)"
check "terraform-ls: no brew -> tells the user to verify it" yes "$(case "$out" in *SHA256SUMS*) echo yes;; *) echo no;; esac)"

newstubs
# The stub records its argv so the case can assert WHICH formula was asked for,
# and only produces the binary for that one - a brew that installed something
# for any argument would pass a typo in the tap name.
BREW_ARGS="$TMP/brew-args"
: > "$BREW_ARGS"
export BREW_ARGS_FILE="$BREW_ARGS"
cat > "$STUBS/brew" <<'EOF'
#!/bin/sh
echo "$@" >> "$BREW_ARGS_FILE"
if [ "$1" = "install" ] && [ "$2" = "hashicorp/tap/terraform-ls" ]; then
  printf '#!/bin/sh\nexit 0\n' > "$(dirname "$0")/terraform-ls"
  chmod +x "$(dirname "$0")/terraform-ls"
fi
exit 0
EOF
chmod +x "$STUBS/brew"
COUNT_INSTALLED=0
install_terraform_ls >/dev/null 2>&1; rc=$?
check "terraform-ls: brew present, installs -> exits 0"       0 "$rc"
check "terraform-ls: brew present, installs -> counted"       1 "$COUNT_INSTALLED"
check "terraform-ls: brew asked for HashiCorp's own tap"      "install hashicorp/tap/terraform-ls" "$(cat "$BREW_ARGS")"
unset BREW_ARGS_FILE

newstubs
# brew "succeeds" and leaves nothing on PATH: must not be reported as installed.
stub brew 'exit 0'
COUNT_INSTALLED=0
install_terraform_ls >/dev/null 2>&1; rc=$?
check "terraform-ls: brew exits 0 but no binary -> fails"        1 "$rc"
check "terraform-ls: brew exits 0 but no binary -> not counted"  0 "$COUNT_INSTALLED"

echo "=== install_sqls ==="
newstubs
stub sqls 'exit 0'
COUNT_SKIPPED=0
install_sqls >/dev/null 2>&1; rc=$?
check "sqls: already installed -> exits 0"     0 "$rc"
check "sqls: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
COUNT_INSTALLED=0
out="$(install_sqls 2>&1)"; rc=$?
check "sqls: no go -> warns and fails"              1 "$rc"
check "sqls: no go -> names the release page"       yes "$(case "$out" in *github.com/sqls-server/sqls/releases*) echo yes;; *) echo no;; esac)"
check "sqls: no go -> tells the user to verify it"  yes "$(case "$out" in *SHA-256*) echo yes;; *) echo no;; esac)"
check "sqls: no go -> does not count as installed"  0 "$COUNT_INSTALLED"

newstubs
# A fake go: 'go env' answers with a GOBIN under $TMP, 'go install' records the
# module argument and drops the binary there. The case then asserts the module
# was version-pinned - an unpinned '@latest' is exactly what this step refuses.
GOBIN_DIR="$("$REALTOOLS/mktemp" -d "$TMP/gobin-XXXXXX")" || exit 2
GO_ARGS="$TMP/go-args"
: > "$GO_ARGS"
export GO_ARGS_FILE="$GO_ARGS" FAKE_GOBIN="$GOBIN_DIR"
cat > "$STUBS/go" <<'EOF'
#!/bin/sh
case "$1" in
  env) [ "$2" = "GOBIN" ] && echo "$FAKE_GOBIN" ;;
  install)
    echo "$2" >> "$GO_ARGS_FILE"
    printf '#!/bin/sh\nexit 0\n' > "$FAKE_GOBIN/sqls"
    chmod +x "$FAKE_GOBIN/sqls"
    ;;
esac
exit 0
EOF
chmod +x "$STUBS/go"
COUNT_INSTALLED=0
out="$(install_sqls 2>&1)"; rc=$?
check "sqls: go present -> installs, exits 0"   0 "$rc"
check "sqls: go install is version-pinned"      "github.com/sqls-server/sqls@$SQLS_VERSION" "$(cat "$GO_ARGS")"
check "sqls: the pin is a release tag, not @latest" yes "$(case "$SQLS_VERSION" in v[0-9]*.[0-9]*.[0-9]*) echo yes;; *) echo no;; esac)"
check "sqls: says no database connection is configured" yes "$(case "$out" in *"no database connection"*) echo yes;; *) echo no;; esac)"
# The count is read outside the subshell above, so run it once more un-captured
# against a fresh GOBIN to see the counter move.
newstubs
GOBIN_DIR="$("$REALTOOLS/mktemp" -d "$TMP/gobin-XXXXXX")" || exit 2
export FAKE_GOBIN="$GOBIN_DIR"
cat > "$STUBS/go" <<'EOF'
#!/bin/sh
case "$1" in
  env) [ "$2" = "GOBIN" ] && echo "$FAKE_GOBIN" ;;
  install) printf '#!/bin/sh\nexit 0\n' > "$FAKE_GOBIN/sqls"; chmod +x "$FAKE_GOBIN/sqls" ;;
esac
exit 0
EOF
chmod +x "$STUBS/go"
COUNT_INSTALLED=0
install_sqls >/dev/null 2>&1; rc=$?
check "sqls: go present -> counted installed" 1 "$COUNT_INSTALLED"

newstubs
# go install fails: nothing is counted and the step fails.
stub go 'case "$1" in env) echo /nonexistent-gobin ;; install) exit 1 ;; esac'
COUNT_INSTALLED=0
install_sqls >/dev/null 2>&1; rc=$?
check "sqls: go install fails -> exits 1"      1 "$rc"
check "sqls: go install fails -> not counted"  0 "$COUNT_INSTALLED"
unset GO_ARGS_FILE FAKE_GOBIN

echo "=== install_tflint ==="
newstubs
stub tflint 'exit 0'
COUNT_SKIPPED=0
install_tflint >/dev/null 2>&1; rc=$?
check "tflint: already installed -> exits 0"     0 "$rc"
check "tflint: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
out="$(install_tflint 2>&1)"; rc=$?
check "tflint: no brew -> warns and fails" 1 "$rc"
check "tflint: names the manual install URL" yes "$(case "$out" in *terraform-linters/tflint*) echo yes;; *) echo no;; esac)"

newstubs
cat > "$STUBS/brew" <<'EOF'
#!/bin/sh
printf '#!/bin/sh\nexit 0\n' > "$(dirname "$0")/tflint"
chmod +x "$(dirname "$0")/tflint"
EOF
chmod +x "$STUBS/brew"
COUNT_INSTALLED=0
install_tflint >/dev/null 2>&1; rc=$?
check "tflint: brew present, installs -> exits 0"     0 "$rc"
check "tflint: brew present, installs -> counted"     1 "$COUNT_INSTALLED"

echo "=== install_ruff / install_sqlfluff (via ensure_uv, same chain graphify uses) ==="
newstubs
stub ruff 'exit 0'
COUNT_SKIPPED=0; UV_ENSURED=""
install_ruff >/dev/null 2>&1; rc=$?
check "ruff: already installed -> exits 0"     0 "$rc"
check "ruff: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
# $0 inside a PATH-resolved script is the bare command name, not its path - so the
# stub cannot find its own directory via 'dirname "$0"' and instead writes into a
# location named by an env var the test sets, the same technique the LSP-binary
# 'fake-installer' stub above uses.
export STUB_UV_TARGET_DIR="$STUBS"
stub uv 'if [ "$1" = "tool" ] && [ "$2" = "install" ]; then printf "#!/bin/sh\nexit 0\n" > "$STUB_UV_TARGET_DIR/$3"; chmod +x "$STUB_UV_TARGET_DIR/$3"; fi; exit 0'
COUNT_INSTALLED=0; UV_ENSURED=""
install_ruff >/dev/null 2>&1; rc=$?
check "ruff: absent, uv present -> installs, exits 0" 0 "$rc"
check "ruff: absent, uv present -> counted installed" 1 "$COUNT_INSTALLED"

newstubs
# Only uvx on PATH, never uv: ensure_uv is satisfied by either, but
# 'uv tool install ruff' needs uv specifically - the fix under test.
stub uvx 'exit 0'
COUNT_INSTALLED=0; UV_ENSURED=""
out="$(install_ruff 2>&1)"; rc=$?
check "ruff: uvx-only -> fails (needs uv, not uvx)" 1 "$rc"
check "ruff: uvx-only -> names uv"                  yes "$(case "$out" in *"uv still not found"*) echo yes;; *) echo no;; esac)"
check "ruff: uvx-only -> does not count as installed" 0 "$COUNT_INSTALLED"

newstubs
stub sqlfluff 'exit 0'
COUNT_SKIPPED=0; UV_ENSURED=""
install_sqlfluff >/dev/null 2>&1; rc=$?
check "sqlfluff: already installed -> exits 0"     0 "$rc"
check "sqlfluff: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
export STUB_UV_TARGET_DIR="$STUBS"
stub uv 'if [ "$1" = "tool" ] && [ "$2" = "install" ]; then printf "#!/bin/sh\nexit 0\n" > "$STUB_UV_TARGET_DIR/$3"; chmod +x "$STUB_UV_TARGET_DIR/$3"; fi; exit 0'
COUNT_INSTALLED=0; UV_ENSURED=""
install_sqlfluff >/dev/null 2>&1; rc=$?
check "sqlfluff: absent, uv present -> installs, exits 0" 0 "$rc"
check "sqlfluff: absent, uv present -> counted installed" 1 "$COUNT_INSTALLED"
unset STUB_UV_TARGET_DIR

newstubs
stub uvx 'exit 0'
COUNT_INSTALLED=0; UV_ENSURED=""
out="$(install_sqlfluff 2>&1)"; rc=$?
check "sqlfluff: uvx-only -> fails (needs uv, not uvx)" 1 "$rc"
check "sqlfluff: uvx-only -> names uv"                  yes "$(case "$out" in *"uv still not found"*) echo yes;; *) echo no;; esac)"
check "sqlfluff: uvx-only -> does not count as installed" 0 "$COUNT_INSTALLED"

echo "=== install_shellcheck ==="
newstubs
stub shellcheck 'exit 0'
COUNT_SKIPPED=0
install_shellcheck >/dev/null 2>&1; rc=$?
check "shellcheck: already installed -> exits 0"     0 "$rc"
check "shellcheck: already installed -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
out="$(install_shellcheck 2>&1)"; rc=$?
check "shellcheck: no package manager -> warns and fails" 1 "$rc"

newstubs
# as_root shells out to the REAL 'id -u' (copied into REALTOOLS), so this case
# passed only when the suite itself happened to run as root - stub id/sudo so
# it deterministically exercises the "not root, but sudo works" path instead of
# depending on whoever runs the suite.
stub id 'echo 1000'
stub sudo 'exec "$@"'
stub apt-get 'if [ "$1" = "install" ]; then printf "#!/bin/sh\nexit 0\n" > "$(dirname "$0")/shellcheck"; chmod +x "$(dirname "$0")/shellcheck"; fi; exit 0'
COUNT_INSTALLED=0
install_shellcheck >/dev/null 2>&1; rc=$?
check "shellcheck: apt-get present -> installs, exits 0" 0 "$rc"
check "shellcheck: apt-get present -> counted installed" 1 "$COUNT_INSTALLED"

newstubs
# Regression for the pacman fix: never 'pacman -Sy <pkg>' (a partial upgrade) -
# assert '--needed' is passed and '-Sy' never is.
stub id 'echo 1000'
stub sudo 'exec "$@"'
PACMAN_ARGS="$TMP/pacman-args"
: > "$PACMAN_ARGS"
export PACMAN_ARGS_FILE="$PACMAN_ARGS"
cat > "$STUBS/pacman" <<'EOF'
#!/bin/sh
echo "$@" >> "$PACMAN_ARGS_FILE"
if [ "$1" = "-S" ]; then
  printf '#!/bin/sh\nexit 0\n' > "$(dirname "$0")/shellcheck"
  chmod +x "$(dirname "$0")/shellcheck"
fi
exit 0
EOF
chmod +x "$STUBS/pacman"
COUNT_INSTALLED=0
install_shellcheck >/dev/null 2>&1; rc=$?
check "shellcheck: pacman present -> installs, exits 0"        0  "$rc"
check "shellcheck: pacman present -> counted installed"        1  "$COUNT_INSTALLED"
check "shellcheck: pacman never runs a bare -Sy (partial upgrade)" no "$(case "$(cat "$PACMAN_ARGS")" in *-Sy*) echo yes;; *) echo no;; esac)"
check "shellcheck: pacman uses --needed"                        yes "$(case "$(cat "$PACMAN_ARGS")" in *--needed*) echo yes;; *) echo no;; esac)"
unset PACMAN_ARGS_FILE

newstubs
stub id 'echo 1000'
stub sudo 'exec "$@"'
stub pacman 'exit 1'
out="$(install_shellcheck 2>&1)"; rc=$?
check "shellcheck: pacman failure -> exits 1" 1 "$rc"
check "shellcheck: pacman failure names 'pacman -Syu' guidance" yes "$(case "$out" in *"pacman -Syu"*) echo yes;; *) echo no;; esac)"

echo "=== install_psscriptanalyzer (pwsh, if present) ==="
newstubs
out="$(install_psscriptanalyzer 2>&1)"; rc=$?
check "PSScriptAnalyzer: no pwsh -> warns and fails" 1 "$rc"
check "PSScriptAnalyzer: names pwsh"                  yes "$(case "$out" in *pwsh*) echo yes;; *) echo no;; esac)"

newstubs
stub pwsh 'case "$*" in *Get-Module*) echo PSScriptAnalyzer ;; esac; exit 0'
COUNT_SKIPPED=0
install_psscriptanalyzer >/dev/null 2>&1; rc=$?
check "PSScriptAnalyzer: pwsh present, module already there -> exits 0"      0 "$rc"
check "PSScriptAnalyzer: pwsh present, module already there -> counted skip" 1 "$COUNT_SKIPPED"

newstubs
MARK="$TMP/psa-installed"
cat > "$STUBS/pwsh" <<EOF
#!/bin/sh
case "\$*" in
  *Get-Module*) [ -f "$MARK" ] && echo PSScriptAnalyzer ;;
  *Install-Module*) touch "$MARK" ;;
esac
exit 0
EOF
chmod +x "$STUBS/pwsh"
COUNT_INSTALLED=0
install_psscriptanalyzer >/dev/null 2>&1; rc=$?
check "PSScriptAnalyzer: pwsh present, module absent -> installs, exits 0" 0 "$rc"
check "PSScriptAnalyzer: pwsh present, module absent -> counted installed" 1 "$COUNT_INSTALLED"

# --- The .ps1 half -------------------------------------------------------------
echo "=== .ps1: Install-LspBinary + stack-tools detection branches ==="
PWSH="$REAL_PWSH"
if [ ! -x "$PWSH" ]; then
  echo "SKIPPED: pwsh not found - install-prerequisites.ps1's half of this suite went unverified in this run."
else
  if [ -n "$REAL_CYGPATH" ]; then
    win() { "$REAL_CYGPATH" -m "$1"; }
  else
    win() { printf '%s\n' "$1"; }
  fi
  PSHARNESS="$TMP/harness.ps1"
  cat > "$PSHARNESS" <<'PS1EOF'
$ErrorActionPreference = 'Stop'
$src = Get-Content -Raw -Path $env:PS1SCRIPT
function Get-Block([string]$StartPattern, [string]$EndPattern) {
    $lines = $src -split "`n"
    $out = @(); $on = $false
    foreach ($l in $lines) {
        if ($l -match $StartPattern) { $on = $true }
        if ($on) { $out += $l }
        if ($on -and $l -match $EndPattern) { break }
    }
    return ($out -join "`n")
}
# Lift Write-Step/Write-Ok/Write-Warn2/Write-Skip, the uv chain (ruff/sqlfluff
# route through it, same as graphify) and this task's own new functions - never
# the whole script, which would run the picker.
Invoke-Expression (Get-Block '^function Write-Step' '^function Write-Skip')
# Sync-SessionEnvironment is FUNCTION-MOCKED, not lifted: the real one replays
# Machine/User scope onto $env:PATH, which erases the synthetic PATH every case
# below builds - the exact way a just-installed probe went missing before this
# was a stub. Real refresh behaviour is exercised by the .sh half via 'source'.
function Sync-SessionEnvironment { }
$script:Summary = @{ Installed = 0; Updated = 0; Skipped = 0 }
Invoke-Expression (Get-Block '^function Install-LspBinary' '^\}')
$script:TypeScriptLspSpec = 'typescript@6'
Invoke-Expression (Get-Block '^function Get-TypeScriptLspTsserverState' '^\}')
Invoke-Expression (Get-Block '^function Install-TypeScriptLsp' '^\}')
Invoke-Expression (Get-Block '^function Install-CssLanguageServer' '^\}')
Invoke-Expression (Get-Block '^function Install-BashLanguageServer' '^\}')
Invoke-Expression (Get-Block '^function Install-PowerShellLspPlugin' '^\}')
Invoke-Expression (Get-Block '^\$script:PsesVersion' '^\$script:PsesVersion')
Invoke-Expression (Get-Block '^\$script:PsesSha256' '^\$script:PsesSha256')
Invoke-Expression (Get-Block '^function Get-PsesDirectory' '^\}')
Invoke-Expression (Get-Block '^function Install-Pses \{' '^\}')
Invoke-Expression (Get-Block '^function Get-LspPluginConflict' '^\}')
# Only a file named install-prerequisites.ps1 has a shared core, so this one has none.
Invoke-Expression (Get-Block '^function Find-SharedCore' '^\}')
Invoke-Expression (Get-Block '^function Get-SharedPluginVerdict' '^\}')
Invoke-Expression (Get-Block '^function Install-ClaudePluginUnlessConflict' '^\}')
# FUNCTION-MOCKED, not lifted, for the same reason Sync-SessionEnvironment is:
# the real ones run 'claude', read the host OS and download from GitHub.
$script:FakeInstalled = @{}
function Get-ClaudePlugins { return $script:FakeInstalled }
$script:PluginCalls = @()
function Install-ClaudePlugin { param([string]$Spec) $script:PluginCalls += $Spec }
$script:FakeWindows = $false
function Test-IsWindowsHost { return $script:FakeWindows }
$script:ArchiveUrls = @()
$script:ArchiveFails = $false
function Get-PsesArchive { param([string]$Url, [string]$OutFile)
    $script:ArchiveUrls += $Url
    if ($script:ArchiveFails) { throw 'simulated network failure' }
    Copy-Item -LiteralPath $env:PSES_FIXTURE -Destination $OutFile
}
Invoke-Expression (Get-Block '^function Install-TerraformLs' '^\}')
# The pin is lifted from the script, not restated here, so the case below reads
# the value the real step would use.
Invoke-Expression (Get-Block '^\$script:SqlsVersion' '^\$script:SqlsVersion')
Invoke-Expression (Get-Block '^function Install-Sqls \{' '^\}')
$script:UvEnsured = $null
Invoke-Expression (Get-Block '^function Install-Uv \{' '^\}')
Invoke-Expression (Get-Block '^function Get-UvCommand' '^\}')
Invoke-Expression (Get-Block '^function Install-UvOnce' '^\}')
Invoke-Expression (Get-Block '^function Install-Tflint' '^\}')
Invoke-Expression (Get-Block '^function Install-Ruff' '^\}')
Invoke-Expression (Get-Block '^function Install-Sqlfluff' '^\}')
Invoke-Expression (Get-Block '^function Install-Shellcheck' '^\}')
Invoke-Expression (Get-Block '^function Install-PSScriptAnalyzer' '^\}')

# Extensionless chmod+x files are real, invokable files on Linux/macOS pwsh
# (this suite's usual host) but Get-Command cannot resolve them by bare name on
# native Windows, which resolves through $env:PATHEXT instead - branch on the
# platform the harness itself is running on rather than assume either shape.
function Get-ProbePath { param([string]$Dir, [string]$Name)
    if ($IsWindows) { Join-Path $Dir "$Name.cmd" } else { Join-Path $Dir $Name }
}
function Write-ProbeStub { param([string]$Path)
    if ($IsWindows) {
        # Never an extensionless file: running one opens the 'Pick an app' dialog
        # on native Windows and the harness then waits on it for ever.
        if ($Path -notlike '*.cmd') { $Path = "$Path.cmd" }
        Set-Content -Path $Path -Value "@echo off`r`nexit /b 0`r`n" -NoNewline
    } else {
        Set-Content -Path $Path -Value "#!/bin/sh`nexit 0`n" -NoNewline
        & chmod +x $Path
    }
}
# A stub with a /bin/sh body. On native Windows the body goes in NAME.sh and a
# NAME.cmd runs it with the bash this suite runs under, so the same stub logic is
# exercised on both platforms.
function Write-ScriptStub { param([string]$Path, [string]$Body)
    if ($IsWindows) {
        Set-Content -Path "$Path.sh" -Value $Body -NoNewline
        Set-Content -Path "$Path.cmd" -Value "@`"$env:HARNESS_BASH`" `"%~dp0$(Split-Path -Leaf $Path).sh`" %*`r`n" -NoNewline
    } else {
        Set-Content -Path $Path -Value $Body -NoNewline
        & chmod +x $Path
    }
}

$results = @()
# Windows uses ';' and .cmd/.exe extension resolution; Linux pwsh (this box) uses
# ':' and a plain +x file. PathSeparator and a real executable script - rather
# than a hardcoded '.cmd' - keep this harness meaningful on both.
$sep = [System.IO.Path]::PathSeparator
$basePath = $env:PATH
if ($IsWindows) {
    # pwsh puts its own directory on PATH at start-up, and there a real pwsh.exe
    # would answer for the PSScriptAnalyzer stub and install for real. Only the
    # curated copies stay, and nothing runs if a real installer still resolves.
    $basePath = $env:REALTOOLS_DIR
    $env:PATH = $basePath
    foreach ($real in 'npm', 'node', 'claude', 'winget', 'choco', 'go', 'uv', 'uvx', 'pwsh.exe', 'powershell.exe') {
        if (Get-Command $real -CommandType Application -ErrorAction SilentlyContinue) {
            throw "harness: a real '$real' resolves on the curated PATH - refusing to run"
        }
    }
}

# Case 1: already installed -> Write-Skip, no install attempted.
$stub = Join-Path $env:TESTTMP 'stub1'; New-Item -ItemType Directory -Path $stub -Force | Out-Null
$probe1 = Get-ProbePath $stub 'ngserver'
Write-ProbeStub $probe1
$env:PATH = "$stub$sep$basePath"
$script:Summary.Installed = 0
Install-LspBinary -Label 'Angular language server' -Probe 'ngserver' -Install { $global:LASTEXITCODE = 1 }
$results += "already-installed:installed=$($script:Summary.Installed)"

# Case 2: absent, install script "succeeds" by creating the probe. A FRESH stub
# dir on a PATH rebuilt from $basePath - not appended to case 1's $env:PATH -
# because case 1's probe would otherwise still be findable and this case would
# skip for the wrong reason.
$stub2 = Join-Path $env:TESTTMP 'stub2'; New-Item -ItemType Directory -Path $stub2 -Force | Out-Null
$env:PATH = "$stub2$sep$basePath"
$script:Summary.Installed = 0
$probeFile = Get-ProbePath $stub2 'ngserver'
# $Install is invoked directly ('& $Install'), never through Invoke-Command/a job,
# so it is a plain closure over this scope - '$using:' is for remoting and is not
# what makes $probeFile visible here.
Install-LspBinary -Label 'Angular language server' -Probe 'ngserver' -Install {
    Write-ProbeStub $probeFile
    $global:LASTEXITCODE = 0
}
$results += "absent-then-installed:installed=$($script:Summary.Installed)"

# --- CSS language server ---------------------------------------------------
# These cases run on the curated coreutils copy, not $basePath: a machine that
# uses the plugin has a real npm and a real vscode-css-language-server on its
# ambient PATH, and "no npm" would then find one and install for real.
# Already installed and no npm anywhere: must skip, not throw for the missing npm.
$stubC1 = Join-Path $env:TESTTMP 'css-installed'; New-Item -ItemType Directory -Path $stubC1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubC1 'vscode-css-language-server')
$env:PATH = "$stubC1$sep$env:REALTOOLS_DIR"
$script:Summary.Installed = 0
$threw = $false
try { Install-CssLanguageServer } catch { $threw = $true }
$results += "css-already-installed:installed=$($script:Summary.Installed),threw=$threw"

$stubC2 = Join-Path $env:TESTTMP 'css-none'; New-Item -ItemType Directory -Path $stubC2 -Force | Out-Null
$env:PATH = "$stubC2$sep$env:REALTOOLS_DIR"
$threw = $false
try { Install-CssLanguageServer } catch { $threw = ($_.Exception.Message -match 'npm not found') }
$results += "css-no-npm-throws:$threw"

# npm only produces the binary when asked for the right package, and records
# what it was asked for - the package name is not the command name.
$stubC3 = Join-Path $env:TESTTMP 'css-npm'; New-Item -ItemType Directory -Path $stubC3 -Force | Out-Null
$cssOut = Get-ProbePath $stubC3 'vscode-css-language-server'
$cssArgs = Join-Path $env:TESTTMP 'css-npm-args-ps1'
$npmCss = (@'
#!/bin/sh
echo "$@" > "ARGS_OUT"
if [ "$1" = "install" ] && [ "$2" = "-g" ] && [ "$3" = "vscode-langservers-extracted" ]; then
  printf '#!/bin/sh\nexit 0\n' > "CSS_OUT"
  chmod +x "CSS_OUT"
fi
exit 0
'@).Replace('CSS_OUT', $cssOut).Replace('ARGS_OUT', $cssArgs)
$npmCssPath = Join-Path $stubC3 'npm'
Write-ScriptStub $npmCssPath $npmCss
$env:PATH = "$stubC3$sep$env:REALTOOLS_DIR"
$script:Summary.Installed = 0
# Caught, so a wrong package name fails these two cases and not the whole harness.
try { Install-CssLanguageServer } catch { $results += "css-npm-install-threw:$($_.Exception.Message)" }
$results += "css-npm-installs:installed=$($script:Summary.Installed)"
$asked = if (Test-Path $cssArgs) { (Get-Content -Raw $cssArgs).Trim() } else { '<npm never ran>' }
$results += "css-npm-args:$asked"

# npm "succeeds" and leaves nothing on PATH: must throw, not count.
$stubC4 = Join-Path $env:TESTTMP 'css-npm-noop'; New-Item -ItemType Directory -Path $stubC4 -Force | Out-Null
Write-ProbeStub (Join-Path $stubC4 'npm')
$env:PATH = "$stubC4$sep$env:REALTOOLS_DIR"
$script:Summary.Installed = 0
$threw = $false
try { Install-CssLanguageServer } catch { $threw = ($_.Exception.Message -match 'not resolvable') }
$results += "css-npm-unverified-throws:$threw,installed=$($script:Summary.Installed)"
$env:PATH = $basePath

# --- bash-language-server ----------------------------------------------------
$stubB1 = Join-Path $env:TESTTMP 'bashls-installed'; New-Item -ItemType Directory -Path $stubB1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubB1 'bash-language-server')
$env:PATH = "$stubB1$sep$env:REALTOOLS_DIR"
$script:Summary.Installed = 0
$threw = $false
try { Install-BashLanguageServer } catch { $threw = $true }
$results += "bashls-already-installed:installed=$($script:Summary.Installed),threw=$threw"

$stubB2 = Join-Path $env:TESTTMP 'bashls-none'; New-Item -ItemType Directory -Path $stubB2 -Force | Out-Null
$env:PATH = "$stubB2$sep$env:REALTOOLS_DIR"
$threw = $false
try { Install-BashLanguageServer } catch { $threw = ($_.Exception.Message -match 'npm not found') }
$results += "bashls-no-npm-throws:$threw"

# npm only produces the binary when asked for the right package, and records
# what it was asked for.
$stubB3 = Join-Path $env:TESTTMP 'bashls-npm'; New-Item -ItemType Directory -Path $stubB3 -Force | Out-Null
$bashOut = Get-ProbePath $stubB3 'bash-language-server'
$bashArgs = Join-Path $env:TESTTMP 'bashls-npm-args-ps1'
Write-ScriptStub (Join-Path $stubB3 'node') "#!/bin/sh`necho v22.22.1`n"
Write-ScriptStub (Join-Path $stubB3 'npm') ((@'
#!/bin/sh
echo "$@" > "ARGS_OUT"
if [ "$1" = "install" ] && [ "$2" = "-g" ] && [ "$3" = "bash-language-server" ]; then
  printf '#!/bin/sh\nexit 0\n' > "BASH_OUT"
  chmod +x "BASH_OUT"
fi
exit 0
'@).Replace('BASH_OUT', $bashOut).Replace('ARGS_OUT', $bashArgs))
$env:PATH = "$stubB3$sep$env:REALTOOLS_DIR"
$script:Summary.Installed = 0
try { Install-BashLanguageServer } catch { $results += "bashls-npm-install-threw:$($_.Exception.Message)" }
$results += "bashls-npm-installs:installed=$($script:Summary.Installed)"
$asked = if (Test-Path $bashArgs) { (Get-Content -Raw $bashArgs).Trim() } else { '<npm never ran>' }
$results += "bashls-npm-args:$asked"

# Node 18: must refuse before npm runs.
$stubB4 = Join-Path $env:TESTTMP 'bashls-old-node'; New-Item -ItemType Directory -Path $stubB4 -Force | Out-Null
$oldNodeMark = Join-Path $env:TESTTMP 'bashls-old-node-npm-ran'
Write-ScriptStub (Join-Path $stubB4 'node') "#!/bin/sh`necho v18.20.4`n"
Write-ScriptStub (Join-Path $stubB4 'npm') "#!/bin/sh`necho ran > `"$oldNodeMark`"`nexit 0`n"
$env:PATH = "$stubB4$sep$env:REALTOOLS_DIR"
$threw = $false
try { Install-BashLanguageServer } catch { $threw = ($_.Exception.Message -match 'Node\.js 20 or newer') }
$results += "bashls-old-node-throws:$threw,npm-ran=$(Test-Path $oldNodeMark)"

# --- Get-LspPluginConflict: one language server per file extension ----------
$noPwsh = Join-Path $env:TESTTMP 'conflict-no-pwsh'; New-Item -ItemType Directory -Path $noPwsh -Force | Out-Null
$withPwsh = Join-Path $env:TESTTMP 'conflict-pwsh'; New-Item -ItemType Directory -Path $withPwsh -Force | Out-Null
Write-ProbeStub (Get-ProbePath $withPwsh 'pwsh')
function Test-Blocked { param([string]$Name) return [bool](Get-LspPluginConflict $Name) }
$env:PATH = "$noPwsh$sep$env:REALTOOLS_DIR"
$script:FakeWindows = $false; $script:FakeInstalled = @{}
$results += "conflict-unrelated:$(Test-Blocked 'crew')"
$results += "conflict-pyright-untouched:$(Test-Blocked 'pyright-lsp')"
$results += "conflict-pwsh-no-pwsh:$(Test-Blocked 'pwsh-lsp')"
$results += "conflict-powershell-not-windows:$(Test-Blocked 'powershell-lsp')"
$script:FakeInstalled = @{ 'powershell-lsp' = @{ Version = '0.1.0' } }
$results += "conflict-powershell-already-there:$(Test-Blocked 'powershell-lsp')"
$script:FakeWindows = $true; $script:FakeInstalled = @{}
$results += "conflict-powershell-windows-no-pwsh:$(Test-Blocked 'powershell-lsp')"
$script:FakeInstalled = @{ 'pwsh-lsp' = @{ Version = '0.1.0' } }
$results += "conflict-powershell-pwshlsp-installed:$(Test-Blocked 'powershell-lsp')"
$env:PATH = "$withPwsh$sep$env:REALTOOLS_DIR"
$script:FakeInstalled = @{}
$results += "conflict-powershell-windows-with-pwsh:$(Test-Blocked 'powershell-lsp')"
$results += "conflict-pwsh-with-pwsh:$(Test-Blocked 'pwsh-lsp')"
$script:FakeInstalled = @{ 'powershell-lsp' = @{ Version = '0.1.0' } }
$results += "conflict-pwsh-powershelllsp-installed:$(Test-Blocked 'pwsh-lsp')"
# Both asked for on one machine, in both orders: exactly one goes in (or none,
# where the machine can run neither).
foreach ($case in @(
    @{ Label = 'win-pwsh';     Windows = $true;  Path = $withPwsh },
    @{ Label = 'win-nopwsh';   Windows = $true;  Path = $noPwsh },
    @{ Label = 'linux-pwsh';   Windows = $false; Path = $withPwsh },
    @{ Label = 'linux-nopwsh'; Windows = $false; Path = $noPwsh })) {
    foreach ($order in @(@('powershell-lsp', 'pwsh-lsp'), @('pwsh-lsp', 'powershell-lsp'))) {
        $env:PATH = "$($case.Path)$sep$env:REALTOOLS_DIR"
        $script:FakeWindows = $case.Windows; $script:FakeInstalled = @{}; $script:PluginCalls = @()
        foreach ($n in $order) { Install-ClaudePluginUnlessConflict "$n@useful-claude-add-ons" 6>$null }
        $results += "both-$($case.Label)-$($order[0])-first:[$($script:PluginCalls -join ',')]"
    }
}
# A blocked install is a warning, not a throw, and never reaches the installer.
$script:FakeWindows = $false; $script:FakeInstalled = @{}; $script:PluginCalls = @()
$threw = $false
try { Install-ClaudePluginUnlessConflict 'powershell-lsp@useful-claude-add-ons' 6>$null } catch { $threw = $true }
$results += "blocked-install:threw=$threw,calls=$($script:PluginCalls.Count)"
# Install-PowerShellLspPlugin picks by what the machine can run.
$script:FakeInstalled = @{}
$env:PATH = "$withPwsh$sep$env:REALTOOLS_DIR"; $script:FakeWindows = $true; $script:PluginCalls = @()
Install-PowerShellLspPlugin
$results += "pick-pwsh:[$($script:PluginCalls -join ',')]"
$env:PATH = "$noPwsh$sep$env:REALTOOLS_DIR"; $script:FakeWindows = $true; $script:PluginCalls = @()
Install-PowerShellLspPlugin
$results += "pick-windows-51:[$($script:PluginCalls -join ',')]"
$script:FakeWindows = $false; $script:PluginCalls = @(); $threw = $false
try { Install-PowerShellLspPlugin } catch { $threw = ($_.Exception.Message -match 'pwsh \(PowerShell 7\) not found') }
$results += "pick-neither-throws:$threw,calls=$($script:PluginCalls.Count)"

# --- Install-Pses -----------------------------------------------------------
$results += "pses-pin:[$($script:PsesVersion) $($script:PsesSha256)]"
$realPin = $script:PsesSha256
# The directory rule, on both platforms' conditions. $env:OS is what the launcher
# itself reads, so it is set here rather than mocked.
# The .sh side writes '/', and Join-Path writes '\' on native Windows: the same
# directory, so the separator alone is normalised there and nowhere else.
function Get-PsesDirectoryText {
    $text = Get-PsesDirectory
    if ($IsWindows) { $text = $text.Replace('\', '/') }
    return $text
}
$savedOs = $env:OS; $savedLocal = $env:LOCALAPPDATA
$env:PSES_BUNDLE_PATH = $null; $env:OS = $null; $env:LOCALAPPDATA = $null
$results += "pses-dir-unix:[$(Get-PsesDirectoryText)]"
$env:OS = 'Windows_NT'; $env:LOCALAPPDATA = Join-Path $env:TESTTMP 'AppData-Local'
$results += "pses-dir-windows:[$(Get-PsesDirectoryText)]"
$env:LOCALAPPDATA = $null
$results += "pses-dir-windows-no-localappdata:[$(Get-PsesDirectoryText)]"
$env:PSES_BUNDLE_PATH = Join-Path $env:TESTTMP 'override'
$results += "pses-dir-override:[$(Get-PsesDirectoryText)]"
$env:OS = $savedOs; $env:LOCALAPPDATA = $savedLocal

# Every case below installs into this one directory, and Remove-UnderTestTmp is
# the only thing in these cases that deletes. It refuses anything that is not
# strictly inside this run's own temp root.
$psesDir = Join-Path $env:TESTTMP 'pses-ps1-target'
$env:PSES_BUNDLE_PATH = $psesDir
function Remove-UnderTestTmp { param([string]$Path)
    $root = $env:TESTTMP
    if (-not $root -or -not (Test-Path -LiteralPath $root -PathType Container)) { throw 'Remove-UnderTestTmp: no temp root - refusing' }
    $rootFull = [System.IO.Path]::GetFullPath($root).TrimEnd('/', '\')
    if (-not $Path) { throw 'Remove-UnderTestTmp: empty path - refusing' }
    $full = [System.IO.Path]::GetFullPath($Path)
    $prefix = $rootFull + [System.IO.Path]::DirectorySeparatorChar
    if (-not $full.StartsWith($prefix, [System.StringComparison]::Ordinal) -or $full.Length -le $prefix.Length) {
        throw "Remove-UnderTestTmp: '$Path' is not under the temp root ($rootFull) - refusing"
    }
    if (Test-Path -LiteralPath $full) { Remove-Item -LiteralPath $full -Recurse -Force }
}
function Reset-Pses { Remove-UnderTestTmp $psesDir }
function Get-PsesLeftovers { return @(Get-ChildItem -Force -LiteralPath $env:TESTTMP | Where-Object { $_.Name -like '.pses-install.*' }).Count }
$guard = @()
foreach ($bad in @('', $env:TESTTMP, '/nonexistent-outside-the-temp-root/x', (Join-Path $env:TESTTMP '../nonexistent-outside-the-temp-root'))) {
    $refused = $false
    try { Remove-UnderTestTmp $bad } catch { $refused = $true }
    $guard += $refused
}
$results += "pses-cleanup-guard:[$($guard -join ',')]"

# No host at all: not Windows, no pwsh.
Reset-Pses
$env:PATH = "$noPwsh$sep$env:REALTOOLS_DIR"; $script:FakeWindows = $false; $script:ArchiveUrls = @()
$threw = $false
try { Install-Pses } catch { $threw = ($_.Exception.Message -match 'pwsh not found') }
$results += "pses-no-host-throws:$threw,downloads=$($script:ArchiveUrls.Count)"

$env:PATH = "$withPwsh$sep$env:REALTOOLS_DIR"
if ($env:PSES_FIXTURE_SHA) {
    # The real pin against an archive that is not the pinned one.
    Reset-Pses
    $script:Summary.Installed = 0; $script:ArchiveUrls = @(); $threw = $false
    try { Install-Pses } catch { $threw = ($_.Exception.Message -match 'sha256 MISMATCH' -and $_.Exception.Message -match $env:PSES_FIXTURE_SHA) }
    $results += "pses-mismatch-throws:$threw,installed=$($script:Summary.Installed),dir=$(Test-Path $psesDir),leftovers=$(Get-PsesLeftovers)"
    $results += "pses-url:[$($script:ArchiveUrls -join ',')]"

    Reset-Pses
    $script:ArchiveFails = $true; $threw = $false
    try { Install-Pses } catch { $threw = ($_.Exception.Message -match 'downloading .* failed') }
    $script:ArchiveFails = $false
    $results += "pses-download-fails-throws:$threw,dir=$(Test-Path $psesDir),leftovers=$(Get-PsesLeftovers)"

    # An upper-case pin must still match: Get-FileHash returns upper case.
    Reset-Pses
    $script:PsesSha256 = $env:PSES_FIXTURE_SHA.ToUpperInvariant()
    $script:Summary.Installed = 0
    try { Install-Pses } catch { $results += "pses-install-threw:$($_.Exception.Message)" }
    $startThere = Test-Path (Join-Path (Join-Path $psesDir 'PowerShellEditorServices') 'Start-EditorServices.ps1')
    $results += "pses-installs:installed=$($script:Summary.Installed),start=$startThere,modules=$(Test-Path (Join-Path $psesDir 'PSScriptAnalyzer')),leftovers=$(Get-PsesLeftovers)"
    # Second run, with a pin that would now mismatch and a download that would
    # fail: neither is reached, because detection comes first.
    $script:PsesSha256 = $realPin; $script:ArchiveFails = $true; $script:ArchiveUrls = @()
    $script:Summary.Installed = 0; $script:Summary.Skipped = 0; $threw = $false
    try { Install-Pses } catch { $threw = $true }
    $script:ArchiveFails = $false
    $results += "pses-already-installed:installed=$($script:Summary.Installed),skipped=$($script:Summary.Skipped),threw=$threw,downloads=$($script:ArchiveUrls.Count)"
} else {
    $results += "pses-fixture-missing"
}
$script:PsesSha256 = $realPin
# A directory that exists and is not PSES is the user's: refuse, do not replace.
Reset-Pses
New-Item -ItemType Directory -Path $psesDir -Force | Out-Null
Set-Content -Path (Join-Path $psesDir 'mine.txt') -Value 'mine'
$threw = $false
try { Install-Pses } catch { $threw = ($_.Exception.Message -match 'not overwriting') }
$results += "pses-foreign-dir-throws:$threw,kept=$(Test-Path (Join-Path $psesDir 'mine.txt'))"
Reset-Pses
$env:PSES_BUNDLE_PATH = $null
$env:PATH = $basePath

# --- terraform-ls ----------------------------------------------------------
$stubL1 = Join-Path $env:TESTTMP 'tfls-installed'; New-Item -ItemType Directory -Path $stubL1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubL1 'terraform-ls')
$env:PATH = "$stubL1$sep$basePath"
$script:Summary.Installed = 0
Install-TerraformLs
$results += "tfls-already-installed:installed=$($script:Summary.Installed)"

$stubL2 = Join-Path $env:TESTTMP 'tfls-none'; New-Item -ItemType Directory -Path $stubL2 -Force | Out-Null
$env:PATH = "$stubL2$sep$basePath"
$threw = $false
try { Install-TerraformLs } catch { $threw = ($_.Exception.Message -match 'releases\.hashicorp\.com/terraform-ls' -and $_.Exception.Message -match 'SHA256SUMS') }
$results += "tfls-no-winget-throws:$threw"

# winget only produces the binary when asked for HashiCorp's package id, and
# records what it was asked for - a typo in the id must not pass.
$stubL3 = Join-Path $env:TESTTMP 'tfls-winget'; New-Item -ItemType Directory -Path $stubL3 -Force | Out-Null
$tflsOut = Get-ProbePath $stubL3 'terraform-ls'
$tflsArgs = Join-Path $env:TESTTMP 'tfls-winget-args'
$wingetTfls = (@'
#!/bin/sh
echo "$@" > "ARGS_OUT"
case " $* " in
  *" Hashicorp.TerraformLanguageServer "*)
    printf '#!/bin/sh\nexit 0\n' > "TFLS_OUT"
    chmod +x "TFLS_OUT"
    ;;
esac
exit 0
'@).Replace('TFLS_OUT', $tflsOut).Replace('ARGS_OUT', $tflsArgs)
$wingetTflsPath = Join-Path $stubL3 'winget'
Write-ScriptStub $wingetTflsPath $wingetTfls
$env:PATH = "$stubL3$sep$basePath"
$script:Summary.Installed = 0
Install-TerraformLs
$results += "tfls-winget-installs:installed=$($script:Summary.Installed)"

# winget "succeeds" and leaves nothing on PATH: must throw, not count.
$stubL4 = Join-Path $env:TESTTMP 'tfls-winget-noop'; New-Item -ItemType Directory -Path $stubL4 -Force | Out-Null
Write-ProbeStub (Join-Path $stubL4 'winget')
$env:PATH = "$stubL4$sep$basePath"
$threw = $false
try { Install-TerraformLs } catch { $threw = ($_.Exception.Message -match 'not resolvable') }
$results += "tfls-winget-unverified-throws:$threw"

# --- sqls --------------------------------------------------------------------
$stubG1 = Join-Path $env:TESTTMP 'sqls-installed'; New-Item -ItemType Directory -Path $stubG1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubG1 'sqls')
$env:PATH = "$stubG1$sep$basePath"
$script:Summary.Installed = 0
Install-Sqls
$results += "sqls-already-installed:installed=$($script:Summary.Installed)"

$stubG2 = Join-Path $env:TESTTMP 'sqls-none'; New-Item -ItemType Directory -Path $stubG2 -Force | Out-Null
$env:PATH = "$stubG2$sep$basePath"
$threw = $false
try { Install-Sqls } catch { $threw = ($_.Exception.Message -match 'sqls-server/sqls/releases' -and $_.Exception.Message -match 'SHA-256') }
$results += "sqls-no-go-throws:$threw"

# A fake go: 'go env GOBIN' names a directory under TESTTMP, 'go install' records
# the module argument and drops the binary there.
$stubG3 = Join-Path $env:TESTTMP 'sqls-go'; New-Item -ItemType Directory -Path $stubG3 -Force | Out-Null
$gobinDir = Join-Path $env:TESTTMP 'sqls-gobin'; New-Item -ItemType Directory -Path $gobinDir -Force | Out-Null
$sqlsOut = Get-ProbePath $gobinDir 'sqls'
$goArgs = Join-Path $env:TESTTMP 'sqls-go-args'
$goScript = (@'
#!/bin/sh
case "$1" in
  env) [ "$2" = "GOBIN" ] && echo "GOBIN_DIR" ;;
  install)
    echo "$2" > "ARGS_OUT"
    printf '#!/bin/sh\nexit 0\n' > "SQLS_OUT"
    chmod +x "SQLS_OUT"
    ;;
esac
exit 0
'@).Replace('GOBIN_DIR', $gobinDir).Replace('SQLS_OUT', $sqlsOut).Replace('ARGS_OUT', $goArgs)
$goPath = Join-Path $stubG3 'go'
Write-ScriptStub $goPath $goScript
$env:PATH = "$stubG3$sep$basePath"
$script:Summary.Installed = 0
Install-Sqls
$results += "sqls-go-installs:installed=$($script:Summary.Installed)"
$asked = if (Test-Path $goArgs) { (Get-Content -Raw $goArgs).Trim() } else { '<go install never ran>' }
$results += "sqls-go-module:$asked"
$results += "sqls-pin:$($script:SqlsVersion)"

# --- tflint --------------------------------------------------------------
$stubT1 = Join-Path $env:TESTTMP 'tflint-installed'; New-Item -ItemType Directory -Path $stubT1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubT1 'tflint')
$env:PATH = "$stubT1$sep$basePath"
$script:Summary.Installed = 0
Install-Tflint
$results += "tflint-already-installed:installed=$($script:Summary.Installed)"

$stubT2 = Join-Path $env:TESTTMP 'tflint-none'; New-Item -ItemType Directory -Path $stubT2 -Force | Out-Null
$env:PATH = "$stubT2$sep$basePath"
$threw = $false
try { Install-Tflint } catch { $threw = ($_.Exception.Message -match 'Chocolatey or winget') }
$results += "tflint-no-manager-throws:$threw"

$stubT3 = Join-Path $env:TESTTMP 'tflint-winget'; New-Item -ItemType Directory -Path $stubT3 -Force | Out-Null
$tflintOut = Get-ProbePath $stubT3 'tflint'
$wingetScript = (@'
#!/bin/sh
printf '#!/bin/sh\nexit 0\n' > "TFLINT_OUT"
chmod +x "TFLINT_OUT"
exit 0
'@).Replace('TFLINT_OUT', $tflintOut)
$wingetPath = Join-Path $stubT3 'winget'
Write-ScriptStub $wingetPath $wingetScript
$env:PATH = "$stubT3$sep$basePath"
$script:Summary.Installed = 0
Install-Tflint
$results += "tflint-winget-installs:installed=$($script:Summary.Installed)"

# --- ruff / sqlfluff (via the shared uv chain) ----------------------------
$stubR1 = Join-Path $env:TESTTMP 'ruff-installed'; New-Item -ItemType Directory -Path $stubR1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubR1 'ruff')
$env:PATH = "$stubR1$sep$basePath"
$script:Summary.Installed = 0
Install-Ruff
$results += "ruff-already-installed:installed=$($script:Summary.Installed)"

$stubR2 = Join-Path $env:TESTTMP 'ruff-uv'; New-Item -ItemType Directory -Path $stubR2 -Force | Out-Null
$ruffOut = Get-ProbePath $stubR2 'ruff'
$uvScript = (@'
#!/bin/sh
if [ "$1" = "tool" ] && [ "$2" = "install" ]; then
  printf '#!/bin/sh\nexit 0\n' > "RUFF_OUT"
  chmod +x "RUFF_OUT"
fi
exit 0
'@).Replace('RUFF_OUT', $ruffOut)
$uvPath = Join-Path $stubR2 'uv'
Write-ScriptStub $uvPath $uvScript
$env:PATH = "$stubR2$sep$basePath"
$script:Summary.Installed = 0
$script:UvEnsured = $null
Install-Ruff
$results += "ruff-uv-installs:installed=$($script:Summary.Installed)"

# Only uvx on PATH, never uv itself: ensure_uv/Install-Uv is satisfied by
# either, but 'uv tool install ruff' needs uv specifically - this is the
# fix under test, not a restatement of the case above.
$stubR3 = Join-Path $env:TESTTMP 'ruff-uvx-only'; New-Item -ItemType Directory -Path $stubR3 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubR3 'uvx')
$env:PATH = "$stubR3$sep$basePath"
$script:UvEnsured = $null
$threw = $false
try { Install-Ruff } catch { $threw = ($_.Exception.Message -match 'uv still not found') }
$results += "ruff-uvx-only-throws:$threw"

$stubQ1 = Join-Path $env:TESTTMP 'sqlfluff-installed'; New-Item -ItemType Directory -Path $stubQ1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubQ1 'sqlfluff')
$env:PATH = "$stubQ1$sep$basePath"
$script:Summary.Installed = 0
Install-Sqlfluff
$results += "sqlfluff-already-installed:installed=$($script:Summary.Installed)"

$stubQ2 = Join-Path $env:TESTTMP 'sqlfluff-uv'; New-Item -ItemType Directory -Path $stubQ2 -Force | Out-Null
$sqlfluffOut = Get-ProbePath $stubQ2 'sqlfluff'
$uvScript2 = (@'
#!/bin/sh
if [ "$1" = "tool" ] && [ "$2" = "install" ]; then
  printf '#!/bin/sh\nexit 0\n' > "SQLFLUFF_OUT"
  chmod +x "SQLFLUFF_OUT"
fi
exit 0
'@).Replace('SQLFLUFF_OUT', $sqlfluffOut)
$uvPath2 = Join-Path $stubQ2 'uv'
Write-ScriptStub $uvPath2 $uvScript2
$env:PATH = "$stubQ2$sep$basePath"
$script:Summary.Installed = 0
$script:UvEnsured = $null
Install-Sqlfluff
$results += "sqlfluff-uv-installs:installed=$($script:Summary.Installed)"

# --- shellcheck ------------------------------------------------------------
$stubS1 = Join-Path $env:TESTTMP 'shellcheck-installed'; New-Item -ItemType Directory -Path $stubS1 -Force | Out-Null
Write-ProbeStub (Get-ProbePath $stubS1 'shellcheck')
$env:PATH = "$stubS1$sep$basePath"
$script:Summary.Installed = 0
Install-Shellcheck
$results += "shellcheck-already-installed:installed=$($script:Summary.Installed)"

$stubS2 = Join-Path $env:TESTTMP 'shellcheck-none'; New-Item -ItemType Directory -Path $stubS2 -Force | Out-Null
$env:PATH = "$stubS2$sep$basePath"
$threw = $false
try { Install-Shellcheck } catch { $threw = ($_.Exception.Message -match 'Chocolatey or winget') }
$results += "shellcheck-no-manager-throws:$threw"

# winget "succeeds" (exit 0) but never produces the binary - the regression
# case for the missing post-install verification this task fixed.
$stubS3 = Join-Path $env:TESTTMP 'shellcheck-winget-noop'; New-Item -ItemType Directory -Path $stubS3 -Force | Out-Null
Write-ProbeStub (Join-Path $stubS3 'winget')
$env:PATH = "$stubS3$sep$basePath"
$threw = $false
try { Install-Shellcheck } catch { $threw = ($_.Exception.Message -match 'not resolvable') }
$results += "shellcheck-winget-unverified-throws:$threw"

$stubS4 = Join-Path $env:TESTTMP 'shellcheck-winget'; New-Item -ItemType Directory -Path $stubS4 -Force | Out-Null
$shellcheckOut = Get-ProbePath $stubS4 'shellcheck'
$wingetScript2 = (@'
#!/bin/sh
printf '#!/bin/sh\nexit 0\n' > "SHELLCHECK_OUT"
chmod +x "SHELLCHECK_OUT"
exit 0
'@).Replace('SHELLCHECK_OUT', $shellcheckOut)
$wingetPath2 = Join-Path $stubS4 'winget'
Write-ScriptStub $wingetPath2 $wingetScript2
$env:PATH = "$stubS4$sep$basePath"
$script:Summary.Installed = 0
Install-Shellcheck
$results += "shellcheck-winget-installs:installed=$($script:Summary.Installed)"

# --- typescript-language-server: the TypeScript it falls back to ---------------
# Same fake npm as the .sh half: a bare 'typescript' is 7 (lib/tsc.js only),
# 'typescript@6' ships lib/tsserver.js.
function New-FakeNpm { param([string]$Name)
    $dir = Join-Path $env:TESTTMP $Name; New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $root = Join-Path $dir 'lib/node_modules'; New-Item -ItemType Directory -Path $root -Force | Out-Null
    $log = Join-Path $dir 'install.log'; Set-Content -Path $log -Value '' -NoNewline
    $npm = (@'
#!/bin/sh
case "$1 $2" in
  "root -g") echo "NPMROOT"; exit 0 ;;
  "install -g") ;;
  *) exit 0 ;;
esac
shift 2
echo "$*" >> "NPMLOG"
for pkg in "$@"; do
  case "$pkg" in
    typescript-language-server)
      mkdir -p "NPMROOT/typescript-language-server/lib"
      printf '#!/bin/sh\nexit 0\n' > "TLS_OUT"
      chmod +x "TLS_OUT" ;;
    typescript@6)
      rm -rf "NPMROOT/typescript"; mkdir -p "NPMROOT/typescript/lib"
      touch "NPMROOT/typescript/lib/tsc.js" "NPMROOT/typescript/lib/tsserver.js" ;;
    typescript)
      rm -rf "NPMROOT/typescript"; mkdir -p "NPMROOT/typescript/lib"
      touch "NPMROOT/typescript/lib/tsc.js" ;;
  esac
done
exit 0
'@).Replace('NPMROOT', $root).Replace('NPMLOG', $log).Replace('TLS_OUT', (Get-ProbePath $dir 'typescript-language-server'))
    Write-ScriptStub (Join-Path $dir 'npm') $npm
    $env:PATH = "$dir$sep$basePath"
    return @{ Dir = $dir; Root = $root; Log = $log }
}
function New-Dir { param([string]$Path) New-Item -ItemType Directory -Path $Path -Force | Out-Null }

# The reported machine: on PATH, global typescript 7 -> throws, installs nothing.
$f = New-FakeNpm 'ts-broken'
Write-ProbeStub (Get-ProbePath $f.Dir 'typescript-language-server')
New-Dir (Join-Path $f.Root 'typescript-language-server'); New-Dir (Join-Path $f.Root 'typescript/lib')
Set-Content -Path (Join-Path $f.Root 'typescript/lib/tsc.js') -Value ''
$results += "ts-state-no-tsserver:$(Get-TypeScriptLspTsserverState)"
$script:Summary.Skipped = 0
$threw = $false
try { Install-TypeScriptLsp } catch { $threw = ($_.Exception.Message -match 'npm install -g typescript@6') }
$results += "ts-broken-throws:$threw skipped=$($script:Summary.Skipped) log=[$(Get-Content -Raw $f.Log)]"

# On PATH, no typescript at all -> repaired with typescript@6.
$f = New-FakeNpm 'ts-absent'
Write-ProbeStub (Get-ProbePath $f.Dir 'typescript-language-server')
New-Dir (Join-Path $f.Root 'typescript-language-server')
$results += "ts-state-absent:$(Get-TypeScriptLspTsserverState)"
$script:Summary.Installed = 0
Install-TypeScriptLsp
$results += "ts-absent-repaired:installed=$($script:Summary.Installed) state=$(Get-TypeScriptLspTsserverState) log=[$("$(Get-Content -Raw $f.Log)".Trim())]"
$script:Summary.Skipped = 0
Install-TypeScriptLsp
$results += "ts-rerun:skipped=$($script:Summary.Skipped)"

# Fresh machine -> server plus a typescript that ships lib/tsserver.js.
$f = New-FakeNpm 'ts-fresh'
$script:Summary.Installed = 0
# Caught, so that a regression here fails this case rather than the whole harness.
try { Install-TypeScriptLsp } catch { $results += "ts-fresh-threw:$($_.Exception.Message)" }
$unpinned = [bool]("$(Get-Content -Raw $f.Log)" -match '(?m)(^| )typescript( |$)')
$results += "ts-fresh:installed=$($script:Summary.Installed) state=$(Get-TypeScriptLspTsserverState) unpinned=$unpinned"

# On PATH but not under npm's global root -> unknown, said so, nothing installed.
$f = New-FakeNpm 'ts-unknown'
Write-ProbeStub (Get-ProbePath $f.Dir 'typescript-language-server')
$script:Summary.Skipped = 0
Install-TypeScriptLsp
$results += "ts-unknown:state=$(Get-TypeScriptLspTsserverState) skipped=$($script:Summary.Skipped) log=[$(Get-Content -Raw $f.Log)]"
$env:PATH = $basePath

# --- PSScriptAnalyzer --------------------------------------------------------
$stubP1 = Join-Path $env:TESTTMP 'psa-none'; New-Item -ItemType Directory -Path $stubP1 -Force | Out-Null
$env:PATH = "$stubP1$sep$basePath"
$threw = $false
try { Install-PSScriptAnalyzer } catch { $threw = ($_.Exception.Message -match 'powershell.exe') }
$results += "psa-no-hosts-throws:$threw"

$stubP2 = Join-Path $env:TESTTMP 'psa-host'; New-Item -ItemType Directory -Path $stubP2 -Force | Out-Null
$markerPath = Join-Path $env:TESTTMP 'psa-installed-marker'
$psaScript = (@'
#!/bin/sh
case "$*" in
  *Get-Module*) [ -f "MARKER" ] && echo yes ;;
  *Install-Module*) touch "MARKER" ;;
esac
exit 0
'@).Replace('MARKER', $markerPath)
$psaHostPath = Join-Path $stubP2 'pwsh.exe'
Write-ScriptStub $psaHostPath $psaScript
$env:PATH = "$stubP2$sep$basePath"
$script:Summary.Installed = 0
Install-PSScriptAnalyzer
$results += "psa-one-host-installs:installed=$($script:Summary.Installed)"

$results -join "`n"
PS1EOF
  export PS1SCRIPT="$(win "$PS1SCRIPT")"
  export TESTTMP="$(win "$TMP")"
  export REALTOOLS_DIR="$(win "$REALTOOLS")"
  HARNESS_BASH="$(win "$BASH")"; HARNESS_BASH="${HARNESS_BASH%.exe}.exe"; export HARNESS_BASH
  PSES_FIXTURE="$(win "$FIXTURE_ZIP")"
  export PSES_FIXTURE PSES_FIXTURE_SHA="$FIXTURE_SHA"
  # On native Windows pwsh takes $HOME from USERPROFILE, so that is repointed too.
  out="$(USERPROFILE="$(win "$HOME")" "$PWSH" -NoProfile -File "$(win "$PSHARNESS")" 2>&1)"
  check ".ps1 Install-LspBinary: already-installed counts nothing"   "yes" "$(case "$out" in *"already-installed:installed=0"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-LspBinary: absent-then-installed counts one"   "yes" "$(case "$out" in *"absent-then-installed:installed=1"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-CssLanguageServer: already installed, no npm -> skips" "yes" "$(case "$out" in *"css-already-installed:installed=0,threw=False"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-CssLanguageServer: no npm throws, names npm"   "yes" "$(case "$out" in *"css-no-npm-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-CssLanguageServer: npm present installs"       "yes" "$(case "$out" in *"css-npm-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-CssLanguageServer: npm asked for vscode-langservers-extracted" "yes" "$(case "$out" in *"css-npm-args:install -g vscode-langservers-extracted"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-CssLanguageServer: npm success w/o binary throws" "yes" "$(case "$out" in *"css-npm-unverified-throws:True,installed=0"*) echo yes;; *) echo no;; esac)"
  # has: the harness prints one result per line, so a whole line is matched -
  # 'x:True' must not be satisfied by 'x:True,extra' or by a longer label.
  has() { case $'\n'"$out"$'\n' in *$'\n'"$1"$'\n'*) echo yes;; *) echo no;; esac; }
  PKG="@useful-claude-add-ons"
  check ".ps1 Install-BashLanguageServer: already installed, no npm -> skips" "yes" "$(has "bashls-already-installed:installed=0,threw=False")"
  check ".ps1 Install-BashLanguageServer: no npm throws, names npm"   "yes" "$(has "bashls-no-npm-throws:True")"
  check ".ps1 Install-BashLanguageServer: npm present installs"       "yes" "$(has "bashls-npm-installs:installed=1")"
  check ".ps1 Install-BashLanguageServer: npm asked for bash-language-server" "yes" "$(has "bashls-npm-args:install -g bash-language-server")"
  check ".ps1 Install-BashLanguageServer: Node 18 refuses before npm runs" "yes" "$(has "bashls-old-node-throws:True,npm-ran=False")"
  check ".ps1 conflict: an unrelated plugin is never blocked"         "yes" "$(has "conflict-unrelated:False")"
  check ".ps1 conflict: pyright-lsp is never blocked"                 "yes" "$(has "conflict-pyright-untouched:False")"
  check ".ps1 conflict: powershell-lsp already installed is never blocked" "yes" "$(has "conflict-powershell-already-there:False")"
  check ".ps1 conflict: pwsh-lsp blocked without pwsh"                "yes" "$(has "conflict-pwsh-no-pwsh:True")"
  check ".ps1 conflict: pwsh-lsp allowed with pwsh"                   "yes" "$(has "conflict-pwsh-with-pwsh:False")"
  check ".ps1 conflict: pwsh-lsp blocked by powershell-lsp"           "yes" "$(has "conflict-pwsh-powershelllsp-installed:True")"
  check ".ps1 conflict: powershell-lsp blocked off Windows"           "yes" "$(has "conflict-powershell-not-windows:True")"
  check ".ps1 conflict: powershell-lsp allowed on Windows without pwsh" "yes" "$(has "conflict-powershell-windows-no-pwsh:False")"
  check ".ps1 conflict: powershell-lsp blocked on Windows with pwsh"  "yes" "$(has "conflict-powershell-windows-with-pwsh:True")"
  check ".ps1 conflict: powershell-lsp blocked by pwsh-lsp"           "yes" "$(has "conflict-powershell-pwshlsp-installed:True")"
  for _first in powershell-lsp pwsh-lsp; do
    check ".ps1 both asked, Windows with pwsh, $_first first -> only pwsh-lsp" "yes" "$(has "both-win-pwsh-$_first-first:[pwsh-lsp$PKG]")"
    check ".ps1 both asked, Windows without pwsh, $_first first -> only powershell-lsp" "yes" "$(has "both-win-nopwsh-$_first-first:[powershell-lsp$PKG]")"
    check ".ps1 both asked, Linux with pwsh, $_first first -> only pwsh-lsp" "yes" "$(has "both-linux-pwsh-$_first-first:[pwsh-lsp$PKG]")"
    check ".ps1 both asked, Linux without pwsh, $_first first -> neither" "yes" "$(has "both-linux-nopwsh-$_first-first:[]")"
  done
  unset _first
  check ".ps1 blocked install warns, does not throw, installs nothing" "yes" "$(has "blocked-install:threw=False,calls=0")"
  check ".ps1 Install-PowerShellLspPlugin: pwsh present -> pwsh-lsp"  "yes" "$(has "pick-pwsh:[pwsh-lsp$PKG]")"
  check ".ps1 Install-PowerShellLspPlugin: Windows 5.1 only -> powershell-lsp" "yes" "$(has "pick-windows-51:[powershell-lsp$PKG]")"
  check ".ps1 Install-PowerShellLspPlugin: neither -> throws, installs nothing" "yes" "$(has "pick-neither-throws:True,calls=0")"
  # One pin and one directory rule, in both scripts.
  check ".ps1 Install-Pses: version and sha256 equal the .sh's pin"   "yes" "$(has "pses-pin:[$PSES_VERSION $REAL_PSES_SHA256]")"
  check ".ps1 Get-PsesDirectory: Linux default equals the .sh's"      "yes" "$(has "pses-dir-unix:[$(win "$PSES_TARGET")]")"
  check ".ps1 Get-PsesDirectory: Windows default is under LOCALAPPDATA" "yes" "$(has "pses-dir-windows:[$(win "$TMP")/AppData-Local/powershell-editor-services]")"
  check ".ps1 Get-PsesDirectory: Windows without LOCALAPPDATA falls back" "yes" "$(has "pses-dir-windows-no-localappdata:[$(win "$PSES_TARGET")]")"
  check ".ps1 Get-PsesDirectory: PSES_BUNDLE_PATH wins"               "yes" "$(has "pses-dir-override:[$(win "$TMP")/override]")"
  check ".ps1 cleanup guard refuses empty, the root, outside and .. paths" "yes" "$(has "pses-cleanup-guard:[True,True,True,True]")"
  check ".ps1 Install-Pses: no PowerShell host -> throws, downloads nothing" "yes" "$(has "pses-no-host-throws:True,downloads=0")"
  check ".ps1 Install-Pses: foreign directory -> refuses, keeps it"   "yes" "$(has "pses-foreign-dir-throws:True,kept=True")"
  if [ -z "$FIXTURE_SHA" ]; then
    echo "SKIPPED: no python to build a fixture zip - Install-Pses's sha256-mismatch and install cases went unverified in this run."
  else
    check ".ps1 Install-Pses: sha256 mismatch refuses, leaves nothing"  "yes" "$(has "pses-mismatch-throws:True,installed=0,dir=False,leftovers=0")"
    check ".ps1 Install-Pses: downloads the pinned release asset"       "yes" "$(has "pses-url:[https://github.com/PowerShell/PowerShellEditorServices/releases/download/$PSES_VERSION/PowerShellEditorServices.zip]")"
    check ".ps1 Install-Pses: download failure throws, leaves nothing"  "yes" "$(has "pses-download-fails-throws:True,dir=False,leftovers=0")"
    check ".ps1 Install-Pses: digest matches -> installed where the launcher looks" "yes" "$(has "pses-installs:installed=1,start=True,modules=True,leftovers=0")"
    check ".ps1 Install-Pses: second run -> already installed, no download" "yes" "$(has "pses-already-installed:installed=0,skipped=1,threw=False,downloads=0")"
  fi
  unset PKG
  check ".ps1 Install-TerraformLs: already-installed counts nothing" "yes" "$(case "$out" in *"tfls-already-installed:installed=0"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-TerraformLs: no winget throws, names the manual route" "yes" "$(case "$out" in *"tfls-no-winget-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-TerraformLs: winget installs HashiCorp's package id" "yes" "$(case "$out" in *"tfls-winget-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-TerraformLs: winget success w/o binary throws" "yes" "$(case "$out" in *"tfls-winget-unverified-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Sqls: already-installed counts nothing"        "yes" "$(case "$out" in *"sqls-already-installed:installed=0"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Sqls: no go throws, names the manual route"    "yes" "$(case "$out" in *"sqls-no-go-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Sqls: go present installs"                     "yes" "$(case "$out" in *"sqls-go-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  # The .ps1 pin and the .sh pin are one decision: the module go was asked for
  # must be the .sh's SQLS_VERSION, so the two scripts cannot drift apart.
  check ".ps1 Install-Sqls: go install is pinned to the .sh's version" "yes" "$(case "$out" in *"sqls-go-module:github.com/sqls-server/sqls@$SQLS_VERSION"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Sqls: \$script:SqlsVersion equals SQLS_VERSION" "yes" "$(case "$out" in *"sqls-pin:$SQLS_VERSION"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Tflint: already-installed counts nothing"      "yes" "$(case "$out" in *"tflint-already-installed:installed=0"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Tflint: no manager throws"                     "yes" "$(case "$out" in *"tflint-no-manager-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Tflint: winget installs and verifies"          "yes" "$(case "$out" in *"tflint-winget-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Ruff: already-installed counts nothing"        "yes" "$(case "$out" in *"ruff-already-installed:installed=0"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Ruff: uv present installs"                     "yes" "$(case "$out" in *"ruff-uv-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Ruff: uvx-only throws (needs uv, not uvx)"     "yes" "$(case "$out" in *"ruff-uvx-only-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Sqlfluff: already-installed counts nothing"    "yes" "$(case "$out" in *"sqlfluff-already-installed:installed=0"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Sqlfluff: uv present installs"                 "yes" "$(case "$out" in *"sqlfluff-uv-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Shellcheck: already-installed counts nothing"  "yes" "$(case "$out" in *"shellcheck-already-installed:installed=0"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Shellcheck: no manager throws"                 "yes" "$(case "$out" in *"shellcheck-no-manager-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Shellcheck: winget success w/o binary throws"  "yes" "$(case "$out" in *"shellcheck-winget-unverified-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-Shellcheck: winget installs and verifies"      "yes" "$(case "$out" in *"shellcheck-winget-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  check ".ps1 tsserver state: global typescript 7 -> no-tsserver"      "yes" "$(has_text "$out" "ts-state-no-tsserver:no-tsserver")"
  check ".ps1 Install-TypeScriptLsp: on PATH + typescript 7 throws, no skip, installs nothing" "yes" "$(has_text "$out" "ts-broken-throws:True skipped=0 log=[]")"
  check ".ps1 tsserver state: no typescript -> absent"                 "yes" "$(has_text "$out" "ts-state-absent:absent")"
  check ".ps1 Install-TypeScriptLsp: on PATH + no typescript installs typescript@6" "yes" "$(has_text "$out" "ts-absent-repaired:installed=1 state=ok log=[typescript@6]")"
  check ".ps1 Install-TypeScriptLsp: re-run after repair skips"        "yes" "$(has_text "$out" "ts-rerun:skipped=1")"
  check ".ps1 Install-TypeScriptLsp: fresh machine leaves lib/tsserver.js, never unpinned" "yes" "$(has_text "$out" "ts-fresh:installed=1 state=ok unpinned=False")"
  check ".ps1 Install-TypeScriptLsp: not under npm's root -> unknown, skip, installs nothing" "yes" "$(has_text "$out" "ts-unknown:state=unknown skipped=1 log=[]")"
  check ".ps1 Install-PSScriptAnalyzer: no hosts throws"             "yes" "$(case "$out" in *"psa-no-hosts-throws:True"*) echo yes;; *) echo no;; esac)"
  check ".ps1 Install-PSScriptAnalyzer: one host installs"           "yes" "$(case "$out" in *"psa-one-host-installs:installed=1"*) echo yes;; *) echo no;; esac)"
  unset PS1SCRIPT TESTTMP REALTOOLS_DIR HARNESS_BASH PSES_FIXTURE PSES_FIXTURE_SHA
fi

echo
if [ "$FAIL" -eq 0 ]; then green "$PASS passed, 0 failed"; exit 0; fi
red "$PASS passed, $FAIL FAILED"
exit 1
