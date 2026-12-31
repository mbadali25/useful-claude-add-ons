#!/usr/bin/env bash
# Regression suite for three defects in BOTH halves of the matched pair
# (scripts/install-prerequisites.sh and scripts/install-prerequisites.ps1):
#
#   A. MCP registration reported success for servers that can never start.
#      `claude mcp add <name> -- <cmd> ...` WRITES CONFIG AND NEVER INVOKES <cmd>,
#      so six call sites (azure, playwright, perplexity and four mcp-* servers)
#      printed "added MCP server 'x'" whether or not npx/uvx resolved on PATH. The
#      failure then surfaced much later, inside a session, with nothing pointing
#      back at the step that caused it. Nothing in either script reads
#      Connected/Failed back out of `claude mcp list` - the name is taken off the
#      front of each line and nothing else - so there was no second chance.
#
#   B. Skill-level Python dependencies were never installed OR reported, on any OS.
#      `claude plugin install` copies a skill's files and nothing more, so
#      doc-builder's requirements.txt and its scripts/preflight.py had never been
#      run by either installer: grep for either name returned zero hits outside
#      comments. The fix REPORTS rather than installs, and these cases pin that
#      down in both directions - the report must reach stderr, and no install may
#      be attempted.
#
#   C. The community marketplace, eli5 and github. The trap is one string: the
#      resolved LOCAL NAME of anthropics/claude-plugins-community is
#      'claude-community'. Writing the repo name where the marketplace name goes
#      makes the idempotency probe look for a name that never exists, so the step
#      re-adds on every run while reporting success. And 'github' is published by
#      TWO marketplaces as two unrelated plugins, which the plugin cache used to
#      collapse onto the bare name - so installing one was read as proof of the
#      other.
#
# Needs: bash, coreutils, and jq or python3 for the end-to-end cases. pwsh is
# optional - without it the .ps1 parity cases SKIP loudly and say that half went
# unverified in that run.
#
# Installs NOTHING, registers no marketplace, adds no MCP server and touches no real
# config: every external command is a throwaway stub in a temp dir, CLAUDE_CONFIG_DIR
# points into that temp dir, and the end-to-end cases run the real script with a stub
# 'claude' that only records what it was asked to do.
#     ./scripts/_test/mcp-preflight-catalog.sh
# Exit status is 0 when every case passes, 1 when any FAILED, and 77 when
# nothing failed but case 24 (the .ps1 parity case) SKIPPED for a missing
# pwsh - a run that did not check everything it claims to, which 0 would
# not distinguish from a genuinely complete pass. The run prints its own
# totals; re-measure from that line rather than trusting a count written
# into a comment.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$REPO/scripts/install-prerequisites.sh"
PS1SCRIPT="$REPO/scripts/install-prerequisites.ps1"
PASS=0
FAIL=0
# Set to 1 when case 24 is skipped for a MISSING TOOL (pwsh absent) rather
# than for anything this suite found wrong. FAIL==0 with this set used to
# still exit 0 - "PASSED" - even though the .ps1 half was left BEHAVIOURALLY
# UNVERIFIED; see the exit logic at the bottom of this file.
TOOL_SKIPPED=0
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
# Trapped IMMEDIATELY, before the pin check below can also exit 2. A TMP that
# mktemp DID create but that then fails the pin would otherwise leak forever -
# nothing would ever rm -rf it, since the trap that does that wasn't set yet.
trap 'rm -rf "$TMP"' EXIT
# pwsh's startup profile goes in this run's own dir, never the shared
# ~/.cache/powershell one that concurrent pwsh race on (L-0557). pwsh creates it.
export XDG_CACHE_HOME="$TMP/xdg-cache"
# Every guard below that bounds a write to "$TMP"/* becomes a no-op check against
# the literal pattern '/*' if $TMP is ever empty - it would match ANY absolute
# path, including the filesystem root, and a case's 'rm -rf "$fx"' or 'chmod' could
# then land outside this suite entirely, as root if the suite runs as root. The
# check above already refuses that specific case.
# The pin below is a SEPARATE hazard, and not "mktemp can succeed somewhere
# unexpected" - mktemp always succeeds wherever TMPDIR points, precisely as
# documented. The real reason: this suite does 'rm -rf' under $TMP (this trap,
# and every mkfixture's own 'rm -rf "$fx"'), and TMPDIR is caller-controlled -
# it could validly name this repo's own working tree, a parent of it, or
# (running as root) the filesystem root, all of which mktemp would honour
# without complaint. None of that requires $TMP to be empty; a plain
# ordinary-looking TMPDIR is enough on its own. So $TMP is pinned under a
# known-safe root explicitly, rather than trusted to have landed somewhere a
# runaway 'rm -rf' or glob cannot reach the repo or /.
_tmpdir="${TMPDIR:-/tmp}"
while [ "$_tmpdir" != "/" ] && [ "${_tmpdir: -1}" = "/" ]; do _tmpdir="${_tmpdir%/}"; done
case "$TMP" in
  "$_tmpdir"/*) ;;
  *)
    echo "FATAL: \$TMP ($TMP) is not under \${TMPDIR:-/tmp} ($_tmpdir) - refusing to run" >&2
    exit 2
    ;;
esac

BASH_ABS="$(command -v bash)"

# The exact list of tools mkrealbin copies and mkfixture links to - ONE variable,
# used by both plus the host baseline below, so a tool added to one can never
# drift out of sync with the others.
REALBIN_TOOLS="mktemp rm find sed tail dirname cat mkdir chmod sh sort wc"

# The pristine identity of every HOST tool in $REALBIN_TOOLS, captured before
# mkrealbin or anything else touches PATH. The "HOST tools are untouched" check
# near the end of this file compares against this per-tool baseline - path,
# content hash, mode, owner, group and ctime - rather than re-running a
# stubbable command like '--help', and rather than content alone: a chmod
# (exactly the incident this baseline exists for - mkrealbin's own guard chmod
# followed a sabotaged symlink and touched /usr/bin/find's mode and ctime)
# changes mode and ctime without touching content, and a hash-only check
# cannot see that. Every name in $REALBIN_TOOLS is covered, not just mktemp.
HOST_BASELINE="$TMP/host-baseline"
: > "$HOST_BASELINE"
for _t in $REALBIN_TOOLS; do
  _p="$(command -v "$_t" 2>/dev/null)" || continue
  [ -n "$_p" ] || continue
  _p="$(readlink -f "$_p")"
  _h="$(sha256sum "$_p" 2>/dev/null | awk '{print $1}')"
  _s="$(stat -c '%a %u %g %Z' "$_p" 2>/dev/null)"
  printf '%s\t%s\t%s\t%s\n' "$_t" "$_p" "$_h" "$_s" >> "$HOST_BASELINE"
done
unset _t _p _h _s _tmpdir

# Re-measures every tool in the baseline and reports EXACTLY what changed - which
# tool and which field (content, mode, owner, group or ctime) - rather than a
# bare yes/no, so a FAIL names the incident instead of merely flagging one.
host_tools_intact() {
  local t p h s h2 s2 old_mode old_uid old_gid old_ctime new_mode new_uid new_gid new_ctime bad=""
  while IFS=$'\t' read -r t p h s; do
    if [ ! -e "$p" ]; then bad="$bad tool=$t field=missing($p)"; continue; fi
    h2="$(sha256sum "$p" 2>/dev/null | awk '{print $1}')"
    s2="$(stat -c '%a %u %g %Z' "$p" 2>/dev/null)"
    [ "$h2" = "$h" ] || bad="$bad tool=$t field=content"
    if [ "$s2" != "$s" ]; then
      set -- $s;  old_mode=$1 old_uid=$2 old_gid=$3 old_ctime=$4
      set -- $s2; new_mode=$1 new_uid=$2 new_gid=$3 new_ctime=$4
      [ "$old_mode"  = "$new_mode"  ] || bad="$bad tool=$t field=mode(was=$old_mode now=$new_mode)"
      [ "$old_uid"   = "$new_uid"   ] || bad="$bad tool=$t field=owner(was=$old_uid now=$new_uid)"
      [ "$old_gid"   = "$new_gid"   ] || bad="$bad tool=$t field=group(was=$old_gid now=$new_gid)"
      [ "$old_ctime" = "$new_ctime" ] || bad="$bad tool=$t field=ctime(was=$old_ctime now=$new_ctime)"
    fi
  done < "$HOST_BASELINE"
  if [ -z "$bad" ]; then echo yes; else echo "CHANGED:$bad"; fi
}

# --- the real tools a fixture may need, COPIED into $TMP first ----------------
# Fixtures must never hold a link to a HOST BINARY in the directory stub() writes
# into. On 2026-09-22 that shape cost this host its coreutils twice - once from a
# missing rm -f in a sibling harness, and once from someone removing that rm
# deliberately to sabotage-test it and running the whole suite. 116 hardlinks into
# one uutils multicall binary, overwritten by a three-line shell stub.
#
# So the hazard is removed rather than guarded: every fixture link points at a COPY
# inside $TMP, and a write-through can only ever reach that copy. One copy per
# distinct INODE, not per name - those names are hardlinks into one 11 MB binary
# here, and uutils dispatches on argv[0], so a hardlink inside $TMP keeps the name.
# Case 0 asserts the invariant rather than trusting this comment.
REALBIN="$TMP/realbin"
mkrealbin() {
  mkdir -p "$REALBIN"
  local t src key rep seen=""
  for t in $REALBIN_TOOLS; do
    src="$(command -v "$t" 2>/dev/null)" || continue
    [ -n "$src" ] || continue
    src="$(readlink -f "$src")"
    key="$(stat -c '%d:%i' "$src" 2>/dev/null || printf 'x%s' "$src")"
    rep=""
    case " $seen " in
      *" $key="*) rep="${seen##*"$key="}"; rep="${rep%% *}" ;;
    esac
    if [ -n "$rep" ] && [ -e "$REALBIN/$rep" ]; then
      ln "$REALBIN/$rep" "$REALBIN/$t" 2>/dev/null || cp "$src" "$REALBIN/$t"
    else
      cp "$src" "$REALBIN/$t"
      seen="$seen $key=$t"
    fi
    # Never chmod through a symlink: chmod follows one to its target, and a $REALBIN
    # entry that is a symlink (mkrealbin reverted to 'ln -s', or 'ln' above fell
    # through to something unexpected) would silently set +x on whatever it points
    # at - which could be a host binary. This is what actually happened in review:
    # the 'else' branch was sabotaged back to 'ln -s' and this chmod touched the
    # host's /usr/bin/find. Refuse outright rather than rely on case 0 to catch it
    # after the fact.
    case "$REALBIN/$t" in
      "$TMP"/*) ;;
      *) red "REFUSING to chmod outside \$TMP: $REALBIN/$t"; exit 2 ;;
    esac
    if [ -f "$REALBIN/$t" ] && [ ! -L "$REALBIN/$t" ]; then
      chmod +x "$REALBIN/$t"
    else
      red "REFUSING to chmod $REALBIN/$t: not a plain regular file (mkrealbin may be symlinking again)"
      exit 2
    fi
  done
}
mkrealbin

mkfixture() {
  local fx="$TMP/$1" t
  rm -rf "$fx"
  mkdir -p "$fx/bin" "$fx/home" "$fx/cfg"
  : > "$fx/calls"
  # Only the plumbing the functions under test call directly. Everything they PROBE
  # for - claude, npx, uvx, python3, python, py, pip - is absent unless a case stubs
  # it, so "the host happened to have it" can never make a case pass.
  # $REALBIN, never /usr/bin: see mkrealbin above. Nothing in a fixture may resolve
  # to a host binary, and case 0 asserts that as a standing invariant.
  for t in $REALBIN_TOOLS; do
    [ -e "$REALBIN/$t" ] && ln -s "$REALBIN/$t" "$fx/bin/$t"
  done
  printf '%s' "$fx"
}

stub() {
  # $1 fixture name, $2 tool, rest: body lines. Every stub records its own call.
  #
  # Two guards, and neither is tidiness. mkfixture symlinks $fx/bin entries to the
  # REALBIN COPIES (never to the host directly - see mkrealbin above); a case that
  # stubs one of those names would otherwise have its '>' redirect FOLLOW the symlink
  # and truncate the copy it names. Before that fix existed, those links pointed at
  # the host's own binaries directly: on this repo's reference host those names are
  # hardlinks into one uutils multicall binary, and a single unguarded redirect over
  # `mktemp` took out 114 coreutils at once. Measured, not theorised - it happened in
  # this repo on 2026-09-22.
  #   1. the target path must be inside $TMP, so nothing here can write to the host;
  #   2. rm -f FIRST, then confirm the name is gone, so the write lands on a new
  #      file and never through a link.
  # The interpreter is named ABSOLUTELY: a '#!/usr/bin/env bash' shebang resolves
  # bash through the CALLER's PATH, which these fixtures deliberately empty.
  local fx="$TMP/$1" name="$2"; shift 2
  local target="$fx/bin/$name"
  case "$target" in
    "$TMP"/*) ;;
    *) red "REFUSING to write a stub outside \$TMP: $target"; exit 2 ;;
  esac
  rm -f "$target"
  if [ -e "$target" ] || [ -L "$target" ]; then
    red "stub target still present after 'rm -f': $target"; exit 2
  fi
  {
    echo "#!$BASH_ABS"
    echo "printf '%s %s\\n' '$name' \"\$*\" >> '$fx/calls'"
    printf '%s\n' "$@"
  } > "$target"
  chmod +x "$target"
}

# The PATH for a fixture's PowerShell. Windows cannot start a stub that has no file extension:
# it opens an "Open with" dialog and the suite waits for good (CLDDEV-413). There the PATH is a
# directory of .cmd files instead, one per stubbed tool named, each running that same stub.
ps_path() {
  # $1 fixture name, rest: the tools it stubs
  local fx="$TMP/$1" t; shift
  if ! command -v cygpath >/dev/null 2>&1; then printf '%s' "$fx/bin"; return; fi
  mkdir -p "$fx/winbin"
  for t in "$@"; do
    printf '@"%s" "%s" %%*\r\n' "$(cygpath -w "$BASH_ABS")" "$(cygpath -w "$fx/bin/$t")" > "$fx/winbin/$t.cmd"
  done
  printf '%s' "$fx/winbin"
}

on_out() { grep -qF -e "$1" "$TMP/out" && echo yes || echo no; }
on_err() { grep -qF -e "$1" "$TMP/err" && echo yes || echo no; }
called() { grep -qF -e "$1" "$TMP/${FX}/calls" && echo yes || echo no; }

# --- load the layers under test out of the real script ------------------------
# Same idiom as menu-groups.sh and uv-install.sh: the suite tests the shipped code,
# never a copy of it.
COUNT_INSTALLED=0
COUNT_SKIPPED=0
COUNT_UPDATED=0
FAILED_STEPS=()
INSTALL_SCOPE="user"
eval "$(awk '/^step\(\)/,/^have\(\) \{/' "$SCRIPT")"
# No script file, as under the one-liner: the fixtures' PATH decides which tools exist,
# so the script's own reading runs here. installer-state.py covers the shared one.
SCRIPT_FILE=""
eval "$(awk '/^# --- Shared Python core/,/^# --- Detection: marketplaces/' "$SCRIPT" | sed '$d')"
eval "$(awk '/^# --- Detection: plugins/,/^# --- Detection: what a marketplace clone/' "$SCRIPT" | sed '$d')"
eval "$(awk '/^# --- Detection: MCP servers/,/^# --- Detection: user-level skills/' "$SCRIPT" | sed '$d')"
eval "$(awk '/^# --- Skill-level Python dependencies/,/^# --- 3\. This repo/' "$SCRIPT" | sed '$d')"
eval "$(awk '/^# --- This repo.s individual skills/,/^skills_selected_count\(\)/' "$SCRIPT" | sed '$d')"
claude_available() { have claude; }
claude_config_root() { printf '%s' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"; }

run_mcp() {
  # $1 fixture, rest: the add_mcp_server/add_mcp_http_server call. PATH and HOME are
  # the fixture's, so every command the function probes for is a stub or is absent.
  local fx="$TMP/$1"; shift
  ( export HOME="$fx/home" PATH="$fx/bin" CLAUDE_CONFIG_DIR="$fx/cfg"; "$@" ) \
    >"$TMP/out" 2>"$TMP/err"
  RC=$?
}

echo "0. no fixture can reach a host binary - the invariant, checked before anything runs"
# First, because it is the one that makes 2026-09-22's two incidents impossible
# rather than merely survivable. It asserts a PROPERTY OF THE HARNESS: nothing
# reachable from a fixture's bin dir may resolve outside $TMP. Without it, "stub()
# has an rm -f" is a fact about one function that someone will eventually edit, and
# the blast radius is the host's coreutils.
FX=invariant; mkfixture "$FX" >/dev/null
escapes=0; entries=0
for _e in "$TMP/$FX/bin"/*; do
  [ -e "$_e" ] || continue
  entries=$((entries+1))
  _r="$(readlink -f "$_e" 2>/dev/null || printf '')"
  case "$_r" in
    "$TMP"/*) ;;
    *) escapes=$((escapes+1)); red "        escapes: $_e -> ${_r:-<unresolvable>}" ;;
  esac
done
check "the fixture has entries to check"      yes "$([ "$entries" -gt 0 ] && echo yes || echo no)"
check "and NONE of them resolves outside \$TMP" 0  "$escapes"
check "the real tools were copied, not linked to /usr" yes \
  "$([ -f "$REALBIN/mktemp" ] && [ ! -L "$REALBIN/mktemp" ] && echo yes || echo no)"
check "and a copied multicall applet still runs" 0 \
  "$( "$REALBIN/mktemp" --help >/dev/null 2>&1; echo $? )"
check "every HOST tool mkrealbin copies is untouched" yes "$(host_tools_intact)"

echo "A. MCP registration verifies the launch command before it registers"

echo "1. a launcher that does not resolve is refused, loudly, and nothing is written"
FX=mcp-no-npx; mkfixture "$FX" >/dev/null
stub "$FX" claude 'exit 0'
MCP_CACHE=""
run_mcp "$FX" add_mcp_server "azure" "-" npx -y "@azure/mcp@latest"
check "returns non-zero"                    no  "$([ "$RC" -eq 0 ] && echo yes || echo no)"
check "names the command that is missing"   yes "$(on_err "'npx' does not resolve on PATH")"
check "says why registering anyway is wrong" yes "$(on_err 'records a command without running it')"
check "did NOT claim the server was added"  no  "$(on_out "added MCP server 'azure'")"
check "and never ran 'claude mcp add'"      no  "$(called 'mcp add')"

echo "2. the refusal is on STDERR, not stdout"
# The whole point of the fix is that this reaches an operator whose stdout is a log
# of 40 install steps. A WARN on stdout is the silence the defect already had.
check "nothing about it on stdout"          no  "$(on_out 'does not resolve on PATH')"
check "all of it on stderr"                 yes "$(on_err 'does not resolve on PATH')"

echo "3. a launcher that DOES resolve is registered"
FX=mcp-npx; mkfixture "$FX" >/dev/null
stub "$FX" claude 'exit 0'
stub "$FX" npx 'exit 0'
MCP_CACHE=""
run_mcp "$FX" add_mcp_server "azure" "-" npx -y "@azure/mcp@latest"
check "returns 0"                           0   "$RC"
check "reports the server as added"         yes "$(on_out "added MCP server 'azure'")"
check "ran 'claude mcp add'"                yes "$(called 'mcp add')"
check "with the command after '--'"         yes "$(called -- 'npx -y @azure/mcp@latest')"
check "nothing on stderr"                   no  "$(on_err 'WARN')"

echo "4. an ALREADY-REGISTERED server with a missing launcher is not called fine"
# The idempotent path is where this defect is most expensive: "already registered"
# reads as reassurance, and a server registered blind on an earlier run cannot start
# any more than one registered blind now.
FX=mcp-stale; mkfixture "$FX" >/dev/null
stub "$FX" claude 'exit 0'
MCP_CACHE="azure"
run_mcp "$FX" add_mcp_server "azure" "-" npx -y "@azure/mcp@latest"
check "returns non-zero"                    no  "$([ "$RC" -eq 0 ] && echo yes || echo no)"
check "does NOT print 'already registered'" no  "$(on_out 'already registered')"
check "warns on stderr instead"             yes "$(on_err "'npx' does not resolve")"

echo "5. and the idempotent skip still works when the launcher IS there"
FX=mcp-idem; mkfixture "$FX" >/dev/null
stub "$FX" claude 'exit 0'
stub "$FX" npx 'exit 0'
MCP_CACHE="azure"
run_mcp "$FX" add_mcp_server "azure" "-" npx -y "@azure/mcp@latest"
check "returns 0"                           0   "$RC"
check "reports 'already registered'"        yes "$(on_out "MCP server 'azure' already registered")"
check "and does not re-add it"              no  "$(called 'mcp add')"

echo "6. the HTTP form has no launcher to check and is left alone"
# These rows register a URL. There is no executable whose absence could be detected,
# and the equivalent check would make this installer's success depend on the network
# being up at install time.
FX=mcp-http; mkfixture "$FX" >/dev/null
stub "$FX" claude 'exit 0'
MCP_CACHE=""
run_mcp "$FX" add_mcp_http_server "aws-knowledge" "https://knowledge-mcp.global.api.aws/mcp"
check "returns 0 with no npx present"       0   "$RC"
check "registers the endpoint"              yes "$(on_out "added MCP server 'aws-knowledge'")"
check "as an http transport"                yes "$(called -- '--transport http')"

echo "7. every command-launched call site goes through the one check"
# Structural, and it is the sabotage anchor for cases 1-5: a future call site that
# reaches 'claude mcp add' without passing through add_mcp_server would reintroduce
# the defect for exactly one server, which no behavioural case above would notice.
body="$(awk '/^add_mcp_server\(\) \{/,/^\}/' "$SCRIPT")"
case "$body" in *mcp_launcher_resolves*) got=yes ;; *) got=no ;; esac
check "add_mcp_server calls mcp_launcher_resolves" yes "$got"
# Before the check, after the skip, would be wrong; case 4 asserts the behaviour and
# this asserts the ordering it depends on, so a reordering fails here too.
order_check="$(printf '%s' "$body" | grep -n 'mcp_launcher_resolves\|mcp_server_registered' | head -2 | tr '\n' ' ')"
case "$order_check" in *mcp_launcher_resolves*mcp_server_registered*) got=yes ;; *) got=no ;; esac
check "and calls it BEFORE the already-registered skip" yes "$got"
# Counted as INVOCATIONS - a line whose first word is `claude` - not as occurrences
# of the string, which also appears in seven comments and in the guidance this script
# prints for a by-hand registration. Grepping the bare string counts those too and
# makes the number meaningless as an invariant.
adds="$(grep -cE '^[[:space:]]*claude mcp add ' "$SCRIPT")"
check "only add_mcp_server invokes 'claude mcp add'" 2 "$adds"
# add_mcp_http_server builds its arguments in an array and invokes `claude "${args[@]}"`,
# so it is counted separately rather than folded into the number above.
httpadds="$(grep -cE '^[[:space:]]*claude "\$\{args\[@\]\}"' "$SCRIPT")"
check "and add_mcp_http_server is the only other caller" 1 "$httpadds"

echo "8. the four Microsoft servers are counted, not swallowed"
# They were bare calls: each returned non-zero into nothing, the trailing guidance
# printed, and run_step recorded the row as successful.
# A call may span two lines (perplexity's does, because its env-spec is long), so the
# backslash-continued form is joined before the check rather than counted as a call
# with no handler - which is what it looks like line by line.
bare="$(sed -e ':a' -e '/\\$/{N;s/\\\n//;ba' -e '}' "$SCRIPT" \
  | grep -E '^[[:space:]]*add_mcp_server ' | grep -vc '|| ')"
check "no add_mcp_server call ignores its result" 0 "$bare"
case "$(awk '/^install_ms_mcp\(\) \{/,/^\}/' "$SCRIPT")" in
  *'[ "$mcp_failures" -eq 0 ] || return 1'*) got=yes ;; *) got=no ;;
esac
check "install_ms_mcp fails the step when any server failed" yes "$got"

echo
echo "B. skill Python dependencies are reported, on every OS, and installed by nobody"

mkskill() {
  # A fake INSTALLED skill: $fx/cfg/plugins/cache/<mkt>/<skill>/<version>/... , which
  # is the shape 'claude plugin install' actually produces (the version is in the
  # path, which is why the script searches rather than reconstructing it).
  local fx="$TMP/$1" skill="$2" dir
  dir="$fx/cfg/plugins/cache/useful-claude-add-ons/$skill/9.9.9"
  mkdir -p "$dir/scripts"
  printf 'x\n' > "$dir/requirements.txt"
  printf 'x\n' > "$dir/scripts/preflight.py"
}

only_skill() {
  # Tick exactly one skill, so a case reads one preflight and not 36.
  local want="$1" i
  for (( i=0; i<${#SKILL_KEYS[@]}; i++ )); do
    if [ "${SKILL_KEYS[$i]}" = "$want" ]; then SKILL_STATE[$i]=1; else SKILL_STATE[$i]=0; fi
  done
}

run_preflights() {
  local fx="$TMP/$1"
  ( export HOME="$fx/home" PATH="$fx/bin" CLAUDE_CONFIG_DIR="$fx/cfg"; run_skill_preflights ) \
    >"$TMP/out" 2>"$TMP/err"
  RC=$?
}

only_skill doc-builder

echo "9. everything present is the 'already installed' branch"
FX=pf-ok; mkfixture "$FX" >/dev/null; mkskill "$FX" doc-builder
stub "$FX" python3 'exit 0'
run_preflights "$FX"
check "returns 0"                           0   "$RC"
check "reports it as already satisfied"     yes "$(on_out 'doc-builder: Python dependencies already satisfied')"
check "using the script's SKIP: prefix"     yes "$(on_out 'SKIP:')"
check "ran the skill's own preflight.py"    yes "$(called 'preflight.py')"

echo "10. missing packages are named on STDERR and the run is not failed"
FX=pf-missing; mkfixture "$FX" >/dev/null; mkskill "$FX" doc-builder
stub "$FX" python3 'printf "  MISSING python-docx  -> needed by build_sop\n"
printf "  MISSING numpy        -> needed by verify_borders\n"
exit 3'
run_preflights "$FX"
check "returns 0 - a missing dep is not an install failure" 0 "$RC"
check "says the dependencies are MISSING"   yes "$(on_err 'doc-builder: Python dependencies are MISSING')"
check "names python-docx"                   yes "$(on_err 'missing: python-docx')"
check "names numpy"                         yes "$(on_err 'missing: numpy')"
check "offers the distribution packages"    yes "$(on_err 'sudo apt install python3-docx')"
check "offers the venv the skill owns"      yes "$(on_err -- '--venv')"
check "offers pip --user, with its caveat"  yes "$(on_err -- '--break-system-packages')"
check "and none of it is on stdout"         no  "$(on_out 'MISSING')"

echo "11. it installs nothing - that is the whole design, not an accident"
# preflight.py --venv WOULD work under PEP 668 and is still wrong: it provisions an
# interpreter nothing tells Claude to use, so the packages would be installed, unused,
# and the skill would still fail while this step reported success.
check "no --install flag was passed"        no  "$(called -- '--install')"
check "no --venv was created"               no  "$(called -- 'preflight.py --venv')"
check "pip was never invoked"               no  "$(called 'pip ')"

echo "12. stdin is closed, so the preflight's prompt cannot eat the script"
# preflight.py offers to install what is missing and its confirm() reads stdin. Under
# 'curl | bash' fd 0 is the rest of THIS SCRIPT.
FX=pf-stdin; mkfixture "$FX" >/dev/null; mkskill "$FX" doc-builder
# The marker goes to a FILE, not to stdout: run_skill_preflights captures the
# preflight's own output into a temp file it then greps, so anything the stub prints
# is invisible to on_out/on_err by design.
stub "$FX" python3 'if IFS= read -r line; then printf "STDIN=%s\n" "$line" > '"'$TMP/$FX/stdin'"'; else printf "STDIN=EOF\n" > '"'$TMP/$FX/stdin'"'; fi
exit 3'
( export HOME="$TMP/$FX/home" PATH="$TMP/$FX/bin" CLAUDE_CONFIG_DIR="$TMP/$FX/cfg"
  printf 'THIS LINE MUST NOT BE EATEN\n' | run_skill_preflights ) >"$TMP/out" 2>"$TMP/err"
check "the preflight saw EOF immediately"   "STDIN=EOF" "$(cat "$TMP/$FX/stdin" 2>/dev/null)"
check "and not the caller's next line"      no  "$(grep -qF 'MUST NOT BE EATEN' "$TMP/$FX/stdin" 2>/dev/null && echo yes || echo no)"

echo "13. an unexpected exit code is UNCHECKED, never 'fine'"
# "Could not tell" has to survive as its own value. Collapsing it into the
# safe-looking one is this repo's named recurring bug.
FX=pf-broken; mkfixture "$FX" >/dev/null; mkskill "$FX" doc-builder
stub "$FX" python3 'printf "Traceback (most recent call last):\n" >&2
printf "ModuleNotFoundError: No module named %s\n" render_engine >&2
exit 1'
run_preflights "$FX"
check "returns 0"                           0   "$RC"
check "says UNCHECKED, not absent"          yes "$(on_err 'UNCHECKED - not absent, unchecked')"
check "names the exit code"                 yes "$(on_err 'preflight exited 1')"
check "and quotes what it printed"          yes "$(on_err 'ModuleNotFoundError')"
check "does not claim the deps are present" no  "$(on_out 'already satisfied')"

echo "13b. and so is preflight.py's OWN hard-failure code, 2"
# Not a duplicate of 13. The branch is a case default, and narrowing it to the one
# code a single case happens to use ('1)' instead of '*)') leaves every other status
# matching nothing and printing nothing - silence that reads exactly like success.
# Sabotaging 13 alone did not go red; this is the case that catches it. preflight.py
# returns 2 for "pip failed" and "could not create the venv".
FX=pf-rc2; mkfixture "$FX" >/dev/null; mkskill "$FX" doc-builder
stub "$FX" python3 'printf "FAILED: pip exited 1\n" >&2
exit 2'
run_preflights "$FX"
check "returns 0"                           0   "$RC"
check "says UNCHECKED, not absent"          yes "$(on_err 'UNCHECKED - not absent, unchecked')"
check "names the exit code"                 yes "$(on_err 'preflight exited 2')"
check "does not claim the deps are present" no  "$(on_out 'already satisfied')"
check "and says something at all"           yes "$(on_err 'doc-builder')"

echo "14. no Python at all is UNCHECKED too, and says which names it tried"
FX=pf-nopython; mkfixture "$FX" >/dev/null; mkskill "$FX" doc-builder
run_preflights "$FX"
check "returns 0"                           0   "$RC"
check "names python3, python and py"        yes "$(on_err 'none of python3, python or py is on PATH')"
check "says UNCHECKED, not absent"          yes "$(on_err 'UNCHECKED - not absent, unchecked')"
check "on stderr, not stdout"               no  "$(on_out 'none of python3')"

echo "15. idempotent: it reads the machine and writes nothing"
FX=pf-idem; mkfixture "$FX" >/dev/null; mkskill "$FX" doc-builder
stub "$FX" python3 'exit 0'
run_preflights "$FX"
first="$(cat "$TMP/out")"
before="$(find "$TMP/$FX/cfg" -type f | sort | tr '\n' ' ')"
run_preflights "$FX"
second="$(cat "$TMP/out")"
after="$(find "$TMP/$FX/cfg" -type f | sort | tr '\n' ' ')"
check "the second run says the same thing"  yes "$([ "$first" = "$second" ] && echo yes || echo no)"
check "and the skill tree is unchanged"     yes "$([ "$before" = "$after" ] && echo yes || echo no)"
check "no .venv was created"                no  "$(find "$TMP/$FX/cfg" -name '.venv' -print -quit | grep -q . && echo yes || echo no)"

echo "16. a skill with no preflight is not invented"
FX=pf-none; mkfixture "$FX" >/dev/null
stub "$FX" python3 'exit 0'
run_preflights "$FX"
check "returns 0"                           0   "$RC"
check "says there was nothing to check"     yes "$(on_out 'no selected skill ships a scripts/preflight.py')"
check "and python was never run"            no  "$(called 'preflight.py')"

echo
echo "C. the community marketplace, eli5 and github"

spec_for() {
  # $1 prefix, $2 key -> its <PREFIX>_SPEC entry, or the empty string.
  local prefix="$1" want="$2" i n
  n="$(group_count "$prefix")"
  for (( i=0; i<n; i++ )); do
    [ "$(group_key "$prefix" "$i")" = "$want" ] && { group_spec "$prefix" "$i"; return 0; }
  done
  return 1
}

echo "17. the community marketplace's LOCAL NAME is 'claude-community'"
# The trap this case exists for: add_marketplace probes by NAME, so the repo name in
# that field makes the probe look for something that never exists - the step re-adds
# the marketplace on every run while printing "added marketplace". Idempotence lost,
# silently, with a success message on top.
eli5="$(spec_for COMMUNITY eli5 || printf '')"
check "eli5 is in the community catalog"    yes "$([ -n "$eli5" ] && echo yes || echo no)"
check "its plugin@marketplace"              "eli5@claude-community"                  "${eli5%%|*}"
rest="${eli5#*|}"
check "its marketplace SOURCE is the repo"  "anthropics/claude-plugins-community"    "${rest%%|*}"
check "its marketplace NAME is the local one" "claude-community"                     "${rest#*|}"
check "the repo name is never used as a marketplace name" 0 \
  "$(grep -c '|claude-plugins-community$' "$SCRIPT")"

echo "17b. taste-skill and ui-ux-pro-max: pinned sources, local names the probe can find"
# The source field carries '#<tag>'; the probe matches the LAST field, so the pin must
# not leak into it or the row would re-add the marketplace on every run.
taste="$(spec_for COMMUNITY taste-skill || printf '')"
uipro="$(spec_for COMMUNITY ui-ux-pro-max || printf '')"
check "taste-skill is in the community catalog"   yes "$([ -n "$taste" ] && echo yes || echo no)"
check "ui-ux-pro-max is in the community catalog" yes "$([ -n "$uipro" ] && echo yes || echo no)"
check "taste-skill's plugin@marketplace"          "taste-skill@taste-skill"                "${taste%%|*}"
rest="${taste#*|}"
check "taste-skill's source is pinned to v2.1.4"  "Leonxlnx/taste-skill#v2.1.4"           "${rest%%|*}"
check "taste-skill's local name has no pin"       "taste-skill"                            "${rest#*|}"
check "ui-ux-pro-max's plugin@marketplace"        "ui-ux-pro-max@ui-ux-pro-max-skill"      "${uipro%%|*}"
rest="${uipro#*|}"
check "ui-ux-pro-max's source is pinned to v2.15.0" "nextlevelbuilder/ui-ux-pro-max-skill#v2.15.0" "${rest%%|*}"
check "ui-ux-pro-max's local name has no pin"     "ui-ux-pro-max-skill"                    "${rest#*|}"
check "every opt-in row is pinned to a tag (no pin, no row)" 0 \
  "$(for k in "${COMMUNITY_OPT_IN[@]}"; do s="$(spec_for COMMUNITY "$k")"; r="${s#*|}"; case "${r%%|*}" in *'#v'[0-9]*) ;; *) echo "$k";; esac; done | grep -c .)"
check "taste-skill starts unticked"   0 "$(group_state COMMUNITY "$(for i in "${!COMMUNITY_KEYS[@]}"; do [ "${COMMUNITY_KEYS[$i]}" = taste-skill ] && echo $i; done)")"
check "ui-ux-pro-max starts unticked" 0 "$(group_state COMMUNITY "$(for i in "${!COMMUNITY_KEYS[@]}"; do [ "${COMMUNITY_KEYS[$i]}" = ui-ux-pro-max ] && echo $i; done)")"
check "eli5 still starts ticked"      1 "$(group_state COMMUNITY "$(for i in "${!COMMUNITY_KEYS[@]}"; do [ "${COMMUNITY_KEYS[$i]}" = eli5 ] && echo $i; done)")"
check "they follow eli5 in the same order"        "eli5 taste-skill ui-ux-pro-max" \
  "$(printf '%s ' "${COMMUNITY_KEYS[@]}" | sed 's/.* \(eli5 taste-skill ui-ux-pro-max\) $/\1/')"

echo "18. github is ANTHROPIC'S plugin, and this repo's own github skill is untouched"
# The two readings of "github skills". Evidence for choosing this one: this repo's own
# 'github' is ALREADY installed by the own-skills row - it is in SKILL_KEYS and
# SKILL_SPEC builds 'github@useful-claude-add-ons' for it - so adding that would be a
# no-op that reads like a fix. anthropics/claude-plugins-official publishes a
# different plugin under the same bare name (the GitHub MCP server), and
# anthropics/claude-plugins-community publishes no 'github' at all.
gh="$(spec_for TEAM github || printf '')"
check "github is in the team catalog"       yes "$([ -n "$gh" ] && echo yes || echo no)"
check "from claude-plugins-official"        "github@claude-plugins-official"          "${gh%%|*}"
rest="${gh#*|}"
check "sourced from anthropics/"            "anthropics/claude-plugins-official"      "${rest%%|*}"
check "named claude-plugins-official"       "claude-plugins-official"                 "${rest#*|}"
present=no
for k in "${SKILL_KEYS[@]}"; do [ "$k" = "github" ] && present=yes; done
check "this repo's own github skill is still in SKILL_KEYS" yes "$present"
check "and is still sourced from this repo" yes \
  "$(spec_for SKILL github | grep -qF 'github@useful-claude-add-ons|' && echo yes || echo no)"

echo "19. the plugin cache no longer collapses two marketplaces onto one bare name"
# Without this, 'github@claude-plugins-official' on a machine that already has this
# repo's github printed "plugin 'github' already installed" and installed nothing -
# and the SKIP line IS the success path, so nothing downstream could catch it.
PLUGINS_CACHE="$(printf 'github\t1.0.0\t1\tuseful-claude-add-ons\nsuperpowers\t2.0.0\t1\tclaude-plugins-official')"
check "the installed copy is found by name"        "1.0.0" "$(plugin_version github)"
check "and from its own marketplace"               yes "$(plugin_installed_from github useful-claude-add-ons && echo yes || echo no)"
check "but NOT from the other one"                 no  "$(plugin_installed_from github claude-plugins-official && echo yes || echo no)"
check "an empty marketplace keeps the old answer"  yes "$(plugin_installed_from github '' && echo yes || echo no)"
check "a name nobody installed is still absent"    no  "$(plugin_installed_from eli5 claude-community && echo yes || echo no)"
check "the message can name where it came from"    "useful-claude-add-ons" "$(plugin_marketplaces github)"
PLUGINS_CACHE="$(printf 'github\t1.0.0\t1\tuseful-claude-add-ons\ngithub\t9.0.0\t1\tclaude-plugins-official')"
check "both copies are held at once"               yes "$(plugin_installed_from github claude-plugins-official && echo yes || echo no)"
check "and both are named"                         "useful-claude-add-ons, claude-plugins-official" "$(plugin_marketplaces github)"
case "$(awk '/^own_verdict\(\) \{/,/^\}/' "$SCRIPT")" in
  *'! plugin_installed_from "$name" "$mkt"'*) got=yes ;; *) got=no ;;
esac
check "own_verdict consults it"                    yes "$got"
case "$(awk '/^install_plugin\(\) \{/,/^\}/' "$SCRIPT")" in
  *'own_verdict "$spec"'*) got=yes ;; *) got=no ;;
esac
check "and install_plugin acts on own_verdict"     yes "$got"

echo "20. end to end: the eli5 row registers claude-community once, and only once"
# The real script, with a stub 'claude' that records what it was asked to do and a
# CLAUDE_CONFIG_DIR in the temp tree. Nothing is installed and no marketplace is added.
E2E="$TMP/e2e"; mkdir -p "$E2E/bin" "$E2E/cfg"
# The installers require Rust and would install it: these stand in for one that is there.
for tool in rustc cargo cc; do
  printf '#!%s\necho "%s 1.101.0"\n' "$BASH_ABS" "$tool" > "$E2E/bin/$tool"
  chmod +x "$E2E/bin/$tool"
done
rm -f "$E2E/bin/claude"
{
  echo "#!$BASH_ABS"
  echo 'printf "%s\n" "$*" >> '"'$E2E/calls'"
  echo 'case "$*" in'
  echo '  "plugin list --json") echo "[]" ;;'
  echo '  "plugin marketplace list --json") echo "[]" ;;'
  echo '  "mcp list") : ;;'
  echo 'esac'
  echo 'exit 0'
} > "$E2E/bin/claude"
chmod +x "$E2E/bin/claude"
: > "$E2E/calls"
CLAUDE_CONFIG_DIR="$E2E/cfg" PATH="$E2E/bin:$PATH" \
  bash "$SCRIPT" --select community --community eli5 >"$TMP/out" 2>"$TMP/err"
check "the marketplace step names the source"   yes "$(on_out 'Marketplace: anthropics/claude-plugins-community')"
check "the plugin step names the local name"    yes "$(on_out 'Plugin: eli5@claude-community')"
check "one 'marketplace add' call, not two"     1   "$(grep -c 'plugin marketplace add anthropics/claude-plugins-community' "$E2E/calls")"
check "the add names the SOURCE, not the local name" 0 \
  "$(grep -c 'plugin marketplace add claude-community' "$E2E/calls")"
check "and eli5 is installed from claude-community" 1 \
  "$(grep -c 'plugin install eli5@claude-community' "$E2E/calls")"

echo "20b. end to end: taste-skill and ui-ux-pro-max add their pinned sources once each"
: > "$E2E/calls"
CLAUDE_CONFIG_DIR="$E2E/cfg" PATH="$E2E/bin:$PATH" \
  bash "$SCRIPT" --select community --community taste-skill,ui-ux-pro-max >"$TMP/out" 2>"$TMP/err"
check "the taste-skill marketplace step names the pinned source" yes "$(on_out 'Marketplace: Leonxlnx/taste-skill#v2.1.4')"
check "the ui-ux-pro-max plugin step names the local name"       yes "$(on_out 'Plugin: ui-ux-pro-max@ui-ux-pro-max-skill')"
check "one pinned 'marketplace add' for taste-skill" 1 \
  "$(grep -c 'plugin marketplace add Leonxlnx/taste-skill#v2.1.4' "$E2E/calls")"
check "one pinned 'marketplace add' for ui-ux-pro-max" 1 \
  "$(grep -c 'plugin marketplace add nextlevelbuilder/ui-ux-pro-max-skill#v2.15.0' "$E2E/calls")"
check "taste-skill is installed from its local name" 1 \
  "$(grep -c 'plugin install taste-skill@taste-skill' "$E2E/calls")"
check "ui-ux-pro-max is installed from its local name" 1 \
  "$(grep -c 'plugin install ui-ux-pro-max@ui-ux-pro-max-skill' "$E2E/calls")"
check "nothing else was registered" 2 "$(grep -c 'plugin marketplace add' "$E2E/calls")"

echo "20c. a default community run installs neither opt-in row"
: > "$E2E/calls"
CLAUDE_CONFIG_DIR="$E2E/cfg" PATH="$E2E/bin:$PATH" \
  bash "$SCRIPT" --select community >"$TMP/out" 2>"$TMP/err"
check "no taste-skill call"      0 "$(grep -c 'taste-skill' "$E2E/calls")"
check "no ui-ux-pro-max call"    0 "$(grep -c 'ui-ux-pro-max' "$E2E/calls")"

echo "21. and a second run re-adds nothing"
# The marketplace probe reads 'claude plugin marketplace list --json'. Feeding it the
# registration the first run would have made is what makes idempotence observable
# without ever registering anything for real.
rm -f "$E2E/bin/claude"
{
  echo "#!$BASH_ABS"
  echo 'printf "%s\n" "$*" >> '"'$E2E/calls'"
  echo 'case "$*" in'
  echo '  "plugin list --json") echo "[{\"id\":\"eli5@claude-community\",\"version\":\"1.0.0\",\"enabled\":true}]" ;;'
  echo '  "plugin marketplace list --json") echo "[{\"name\":\"claude-community\",\"source\":\"github\",\"repo\":\"anthropics/claude-plugins-community\"}]" ;;'
  echo '  "mcp list") : ;;'
  echo 'esac'
  echo 'exit 0'
} > "$E2E/bin/claude"
chmod +x "$E2E/bin/claude"
: > "$E2E/calls"
CLAUDE_CONFIG_DIR="$E2E/cfg" PATH="$E2E/bin:$PATH" \
  bash "$SCRIPT" --select community --community eli5 >"$TMP/out" 2>"$TMP/err"
check "reports the marketplace as already registered" yes "$(on_out "marketplace 'claude-community' already registered")"
check "and adds it no second time"                    0   "$(grep -c 'plugin marketplace add' "$E2E/calls")"

echo
echo "D. both halves of the pair"

PWSH="${PWSH:-}"
if [ -z "$PWSH" ]; then
  # Absolute paths only: 'pwsh' is not on Git Bash's PATH, and a bare name fails as
  # "command not found", which reads as a FAILED CHECK rather than a missing tool.
  for c in /snap/bin/pwsh /usr/bin/pwsh /usr/local/bin/pwsh \
           /opt/microsoft/powershell/7/pwsh \
           "C:/Program Files/PowerShell/7/pwsh.exe"; do
    [ -x "$c" ] && { PWSH="$c"; break; }
  done
fi

echo "22. the .ps1 carries the same two catalog entries, character for character"
# check_group_parity in check-marketplace.py compares KEYS only; the Spec strings are
# read by nothing, so two halves can agree on keys and disagree on where a plugin
# comes from. That is the failure this case covers and the gate cannot.
ps_spec() {
  # $1 catalog name, $2 key -> the Spec string from the .ps1. Both awk variables are
  # built as plain shell locals first: the literal '$script:' and the single quotes
  # around a PowerShell key need no escaping that way, and getting that wrong is how
  # this returned the empty string for every key while the awk program was correct.
  local opener key
  opener="\$script:$1 = @("
  key="Key = '$2'"
  awk -v opener="$opener" -v key="$key" '
    index($0, opener) { inside = 1; next }
    inside && /^\)/ { inside = 0 }
    inside && index($0, key) {
      q = index($0, "Spec = ")
      if (q) {
        rest = substr($0, q + 8)
        e = index(rest, "\047")
        if (e) print substr(rest, 1, e - 1)
      }
    }
  ' "$PS1SCRIPT"
}
check "eli5's Spec matches the .sh"         "$eli5" "$(ps_spec CommunityCatalog eli5)"
check "github's Spec matches the .sh"       "$gh"   "$(ps_spec TeamCatalog github)"
check "the .ps1 leaves both rows unticked" 2 \
  "$(grep -cE "Key = '(taste-skill|ui-ux-pro-max)'; +Selected = [$]false" "$PS1SCRIPT")"
check "taste-skill's Spec matches the .sh"   "$taste" "$(ps_spec CommunityCatalog taste-skill)"
check "ui-ux-pro-max's Spec matches the .sh" "$uipro" "$(ps_spec CommunityCatalog ui-ux-pro-max)"
check "the .ps1 never uses the repo name as a marketplace name" 0 \
  "$(grep -c "|claude-plugins-community'" "$PS1SCRIPT")"

echo "23. the .ps1 carries the same two fixes"
# Structural on this side too: the behavioural cases above run bash. Running the
# PowerShell equivalents needs pwsh and is case 24.
case "$(awk '/^function Add-McpServer/,/^}/' "$PS1SCRIPT")" in
  *'Get-Command $launcher'*) got=yes ;; *) got=no ;;
esac
check "Add-McpServer checks the launcher"   yes "$got"
case "$(awk '/^function Add-McpServer/,/^}/' "$PS1SCRIPT")" in
  *Write-WarnErr*) got=yes ;; *) got=no ;;
esac
check "and warns on stderr, like the .sh"   yes "$got"
case "$(awk '/^function Get-OwnPluginVerdict/,/^}/' "$PS1SCRIPT")" in
  *'Marketplaces) -notcontains $wantMkt'*) got=yes ;; *) got=no ;;
esac
check "Get-OwnPluginVerdict is marketplace-aware" yes "$got"
case "$(awk '/^function Install-ClaudePlugin \{/,/^}/' "$PS1SCRIPT")" in
  *'Get-OwnPluginVerdict $Spec'*) got=yes ;; *) got=no ;;
esac
check "and Install-ClaudePlugin acts on it"     yes "$got"
check "Invoke-SkillPreflights exists"       1 "$(grep -c '^function Invoke-SkillPreflights' "$PS1SCRIPT")"
check "and is wired into the own-skills row" 1 "$(grep -c 'Invoke-SkillPreflights$' "$PS1SCRIPT")"
check "it passes no --install"              0 "$(awk '/^function Invoke-SkillPreflights/,/^}/' "$PS1SCRIPT" | grep -c -- '--install')"
check "and redirects stdin from a file"     yes \
  "$(awk '/^function Invoke-SkillPreflights/,/^}/' "$PS1SCRIPT" | grep -q -- '-RedirectStandardInput' && echo yes || echo no)"

if [ -z "$PWSH" ]; then
  printf '\033[90m%s\033[0m\n' "24. SKIPPED: no pwsh found at any of /snap/bin/pwsh, /usr/bin/pwsh,"
  printf '\033[90m%s\033[0m\n' "    /usr/local/bin/pwsh, /opt/microsoft/powershell/7/pwsh. That is a MISSING"
  printf '\033[90m%s\033[0m\n' "    TOOL, not a failed check - the .ps1 half is structurally checked by case"
  printf '\033[90m%s\033[0m\n' "    23 above and BEHAVIOURALLY UNVERIFIED in this run. Set"
  printf '\033[90m%s\033[0m\n' "    PWSH=/absolute/path/to/pwsh to run it."
  TOOL_SKIPPED=1
else
  echo "24. .ps1: Add-McpServer refuses a launcher that does not resolve"
  FX=ps-mcp; mkfixture "$FX" >/dev/null
  stub "$FX" claude 'exit 0'
  {
    awk '/^\$script:FailedSteps = @\(\)/,/^function Write-Skip/' "$PS1SCRIPT"
    awk '/^function Write-WarnErr/,/^}/' "$PS1SCRIPT"
    cat <<'SHIM'
$InstallScope = 'user'
function Test-ClaudeAvailable { return $true }
function Test-McpServerRegistered { param([string]$Name) return $false }
function Get-ClaudeMcpServers { param([switch]$Refresh) return @() }
SHIM
    awk '/^function Add-McpServer/,/^}/' "$PS1SCRIPT"
    cat <<'TAIL'
$err = ''
try { Add-McpServer -Name 'azure' -CommandArgs @('npx','-y','@azure/mcp@latest') } catch { $err = $_.Exception.Message }
"ERR=$err"
TAIL
  } > "$TMP/$FX/harness.ps1"
  ( env -u PSModulePath PATH="$(ps_path "$FX" claude)" HOME="$TMP/$FX/home" \
      "$PWSH" -NoProfile -NoLogo -File "$TMP/$FX/harness.ps1" ) >"$TMP/out" 2>"$TMP/err"
  check "it throws rather than registering"  no  "$(grep -q '^ERR=$' "$TMP/out" && echo yes || echo no)"
  check "the message names npx"              yes "$(on_out "'npx' is not on PATH")"
  check "the WARN is on stderr"              yes "$(on_err 'does not resolve on PATH')"
  check "and not on stdout"                  no  "$(on_out 'does not resolve on PATH')"
  check "it never claimed the server was added" no "$(on_out "added MCP server")"

  echo "25. .ps1: a launcher that resolves is registered"
  stub "$FX" npx 'exit 0'
  ( env -u PSModulePath PATH="$(ps_path "$FX" claude npx)" HOME="$TMP/$FX/home" \
      "$PWSH" -NoProfile -NoLogo -File "$TMP/$FX/harness.ps1" ) >"$TMP/out" 2>"$TMP/err"
  check "no error"                           yes "$(grep -q '^ERR=$' "$TMP/out" && echo yes || echo no)"
  check "reports the server as added"        yes "$(on_out "added MCP server 'azure'")"
  check "and ran 'claude mcp add'"           yes "$(called 'mcp add')"
fi

echo "26. stub() writes a NEW file, never through a symlink"
# The defect this case exists for, and it is this harness's own, not the install
# script's: mkfixture symlinks $fx/bin entries to the REALBIN copies (never to the
# host directly - see mkrealbin above), and a stub() that redirected straight onto
# that path would send the '>' THROUGH the link and truncate the copy it points at.
# Before mkrealbin copied rather than linked, those entries pointed at the host's
# own binaries directly: on this repo's reference host those names are hardlinks
# into one uutils multicall binary, so one unguarded redirect over `mktemp` took out
# 114 coreutils at once - twice, on 2026-09-22, in the sibling suite this harness was
# copied from. The fix there was 'rm -f' before the write;
# nothing in THIS file went red if it were removed, which is the shape that lets a
# fix silently rot. This case is the sibling of uv-install.sh's case 26.
#
# This case cannot damage anything, and that is true twice over rather than
# hoped for. Case 0 has already established that no fixture entry resolves
# outside $TMP, so even a run with stub()'s rm -f removed can only reach copies.
# On top of that, the symlink this case stubs over is re-pointed at a canary file
# INSIDE $TMP - never a real binary - and the containment is asserted immediately
# before the write, with the case refusing to run if it does not hold.
echo
FX=stub-symlink; mkfixture "$FX" >/dev/null
CANARY="$TMP/$FX/canary"
printf 'ORIGINAL CONTENT - MUST SURVIVE\n' > "$CANARY"

# (a) The shape is real, not hypothetical: mkfixture genuinely leaves SYMLINKS in
#     the directory stub() writes into, which is what makes a write-through
#     possible at all. Read-only. Case 0 already forbids the target being a host
#     binary, so what is asserted here is the link-ness, and that its target is a
#     copy inside $TMP.
check "mkfixture leaves a symlink in the stub directory" yes \
  "$([ -L "$TMP/$FX/bin/mktemp" ] && echo yes || echo no)"
prior_target="$(readlink -f "$TMP/$FX/bin/mktemp" 2>/dev/null || printf '')"
case "$prior_target" in
  "$TMP"/*) got=yes ;;
  *) got=no ;;
esac
check "and it points at a COPY inside \$TMP, not the host" yes "$got"

# (b) Now the containment: re-point one fixture bin entry at the canary. rm on a
#     symlink removes the link and never follows it, so this cannot touch the
#     source that link currently names.
rm -f "$TMP/$FX/bin/mktemp"
ln -s "$CANARY" "$TMP/$FX/bin/mktemp"
canary_target="$(readlink -f "$TMP/$FX/bin/mktemp" 2>/dev/null || printf '')"
case "$canary_target" in
  "$TMP"/*) ;;
  *)
    red "  ABORT  case 26 would write outside \$TMP ($canary_target) - not running it"
    FAIL=$((FAIL+1))
    canary_target=""
    ;;
esac
if [ -n "$canary_target" ]; then
  check "the link under test resolves inside \$TMP" yes \
    "$([ "$canary_target" = "$CANARY" ] && echo yes || echo no)"
  stub "$FX" mktemp 'exit 0'
  check "the symlink target is byte-for-byte untouched" \
    "ORIGINAL CONTENT - MUST SURVIVE" "$(cat "$CANARY")"
  check "the stub replaced the link with a real file"   no \
    "$([ -L "$TMP/$FX/bin/mktemp" ] && echo yes || echo no)"
  check "and the stub is executable and runs"           0 \
    "$( "$TMP/$FX/bin/mktemp" >/dev/null 2>&1; echo $? )"
  # The copy the link USED to name is still there and still works - stated as a
  # result rather than assumed, because "nothing else was damaged" is the claim
  # this whole case exists to be able to make.
  check "the copy it formerly named still runs"         0 \
    "$( "$prior_target" --help >/dev/null 2>&1; echo $? )"
  # And every HOST tool $REALBIN_TOOLS names is untouched - not just mktemp, and
  # not just its content. host_tools_intact() compares content hash, mode, owner,
  # group and ctime against the baseline taken at suite start, and names the tool
  # and the specific field on a mismatch. Content hash ALONE would miss a chmod
  # (mode/ctime change, content unchanged) - which is exactly what the incident
  # this case exists for was: mkrealbin's own guard chmod followed a sabotaged
  # symlink and set +x on /usr/bin/find, leaving its content untouched and its
  # mode unchanged too (it was already 755), so only ctime moved. A bare '--help'
  # re-run (the previous form of this check) cannot see that at all - a stub that
  # replaced the host binary and exited 0 would satisfy it just as well as the
  # real thing.
  check "every HOST tool mkrealbin copies is untouched" yes "$(host_tools_intact)"
fi

echo
if [ "$FAIL" -ne 0 ]; then
  red "$PASS passed, $FAIL FAILED"
  exit 1
fi
if [ "$TOOL_SKIPPED" -ne 0 ]; then
  # A missing pwsh must not read as PASS: exit 77 (this repo's SKIP
  # convention) says "this run did not check everything it claims to",
  # which 0 does not. See uv-install.sh's identical fix and CLAUDE.md's
  # note that render.sh does the same for a missing mmdc.
  green "$PASS passed, 0 failed (case 24 SKIPPED - pwsh absent)"
  exit 77
fi
green "$PASS passed, 0 failed"
exit 0
