#!/usr/bin/env bash
# Suite for scripts/pwsh_isolated.py (T-0506): every pwsh the repo's own gate
# scripts start gets a private, throwaway XDG_CACHE_HOME.
#
# Builds everything under mktemp. A stub named pwsh records its arguments and
# environment to a file and exits with the status a case chooses; it is run
# through PWSH=..., so the real ~/.cache is never read or written. One case
# uses a real pwsh where one is installed and says SKIPPED otherwise.
#     bash scripts/_test/pwsh-isolated.sh
# Exit status is 0 when every case passes, 1 otherwise.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LAUNCHER="$REPO/scripts/pwsh_isolated.py"
PASS=0
FAIL=0
SKIP=0
ok()   { printf '  PASS  %s\n' "$1"; PASS=$((PASS+1)); }
bad()  { printf '  FAIL  %s\n        %s\n' "$1" "$2"; FAIL=$((FAIL+1)); }
skip() { printf '  SKIPPED: %s\n' "$1"; SKIP=$((SKIP+1)); }

# No temp directory means no suite: an empty TMP would put the stub at /bin/pwsh.
TMP="$(mktemp -d)" && [ -n "$TMP" ] && [ -d "$TMP" ] || {
  echo "pwsh-isolated: FAIL - mktemp -d failed, nothing was run" >&2; exit 1; }
trap 'rm -rf "$TMP"' EXIT

# Git Bash may have python or py but no python3 (CLAUDE.md "Landmines").
PY=()
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1; then PY=("$c"); break; fi
done
if [ ${#PY[@]} = 0 ] && command -v py >/dev/null 2>&1; then PY=(py -3); fi
# The launcher is Python, so without an interpreter there is nothing to test.
[ ${#PY[@]} != 0 ] || { echo "pwsh-isolated: FAIL - no python here, nothing was run" >&2; exit 1; }
# By full path: one case below empties PATH.
PY[0]=$(command -v "${PY[0]}")
# Git Bash hands a native program a `C:/...` path; keep one spelling on both sides.
WIN=0
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) WIN=1 ;; esac
# L-0557's guard: anything this suite starts that is named pwsh runs on a
# cache under TMP, never the shared one, even before the launcher assigns its own.
export XDG_CACHE_HOME="$TMP/ambient-cache"
AMBIENT="$XDG_CACHE_HOME"

REC="$TMP/record"
STUB="$TMP/bin/pwsh"
mkdir -p "$TMP/bin"
cat >"$STUB" <<'STUBEOF'
#!/usr/bin/env bash
{
  printf 'cache=%s\n' "$XDG_CACHE_HOME"
  if [ -d "$(dirname "$XDG_CACHE_HOME")" ]; then echo "parent=exists"; else echo "parent=missing"; fi
  printf 'argc=%s\n' "$#"
  for a in "$@"; do printf 'arg=%s\n' "$a"; done
  printf 'pid=%s\n' "$$"
} >"$STUB_REC"
case "${STUB_MODE:-}" in
  sleep) sleep 30 ;;
  cat) cat >/dev/null ;;
esac
exit "${STUB_STATUS:-0}"
STUBEOF
chmod +x "$STUB"

launch() {  # runs the launcher on the stub; sets ERR and RC
  rm -f "$REC"
  STUB_REC="$REC" PWSH="$STUB" "${PY[@]}" "$LAUNCHER" "$@" >"$TMP/out" 2>"$TMP/err"
  RC=$?
  ERR=$(cat "$TMP/err")
}
field() { sed -n "s/^$1=//p" "$REC" | head -1; }

echo "pwsh_isolated.py"

# the_stub_sees_a_private_cache
launch -NoProfile
cache=$(field cache)
if [ -n "$cache" ] && [ "$cache" != "$AMBIENT" ] && [ "$cache" != "$HOME/.cache" ] \
   && [ "$(field parent)" = exists ]; then
  ok the_stub_sees_a_private_cache
else
  bad the_stub_sees_a_private_cache "cache='$cache' parent=$(field parent) ambient='$AMBIENT'"
fi

# two_runs_get_two_caches
launch -NoProfile; first=$(field cache)
launch -NoProfile; second=$(field cache)
if [ -n "$first" ] && [ "$first" != "$second" ]; then ok two_runs_get_two_caches
else bad two_runs_get_two_caches "first='$first' second='$second'"; fi

# the_cache_is_removed_afterwards
gone=1
for st in 0 1; do
  STUB_STATUS=$st launch -NoProfile
  d=$(dirname "$(field cache)")
  [ -e "$d" ] && gone=0
done
if [ $gone = 1 ]; then ok the_cache_is_removed_afterwards
else bad the_cache_is_removed_afterwards "a private cache directory outlived its run"; fi

# arguments_arrive_unchanged
launch -NoProfile -File "a b.ps1" -Path "c d"
args=$(sed -n 's/^arg=//p' "$REC" | paste -sd '|' -)
if [ "$(field argc)" = 5 ] && [ "$args" = "-NoProfile|-File|a b.ps1|-Path|c d" ]; then
  ok arguments_arrive_unchanged
else bad arguments_arrive_unchanged "argc=$(field argc) args=$args"; fi

# unicode_arguments_arrive_unchanged
launch -NoProfile -File "d\u00e9j\u00e0 vu.ps1" -Path "\u65e5\u672c \u00df"
printf -v uni1 '%b' 'd\xc3\xa9j\xc3\xa0 vu.ps1'
printf -v uni2 '%b' '\xe6\x97\xa5\xe6\x9c\xac \xc3\x9f'
launch -NoProfile -File "$uni1" -Path "$uni2"
args=$(sed -n 's/^arg=//p' "$REC" | paste -sd '|' -)
if [ "$(field argc)" = 5 ] && [ "$args" = "-NoProfile|-File|$uni1|-Path|$uni2" ]; then
  ok unicode_arguments_arrive_unchanged
else bad unicode_arguments_arrive_unchanged "argc=$(field argc) args=$args"; fi

# status_is_forwarded
fwd=""
for st in 0 1 3; do
  STUB_STATUS=$st launch -NoProfile
  case "$ERR" in *"TOOL BROKEN"*) fwd="$fwd broken@$st" ;; esac
  [ "$RC" = "$st" ] || fwd="$fwd $st->$RC"
done
if [ -z "$fwd" ]; then ok status_is_forwarded; else bad status_is_forwarded "$fwd"; fi

# a_signal_death_is_labelled_and_still_fails
sig=""
for st in 134 139; do
  STUB_STATUS=$st launch -NoProfile
  n=$(printf '%s\n' "$ERR" | grep -c '^TOOL BROKEN: pwsh.*'"$st")
  [ "$RC" = "$st" ] && [ "$n" = 1 ] || sig="$sig $st:rc=$RC,lines=$n"
done
if [ -z "$sig" ]; then ok a_signal_death_is_labelled_and_still_fails
else bad a_signal_death_is_labelled_and_still_fails "$sig"; fi

# missing_pwsh_is_77_and_starts_nothing
rm -f "$REC"
STUB_REC="$REC" PWSH="$TMP/no-such-pwsh" "${PY[@]}" "$LAUNCHER" -NoProfile >/dev/null 2>"$TMP/err"; rc1=$?
err1=$(cat "$TMP/err")
# The install paths are emptied too: a Windows host with pwsh there would find it.
STUB_REC="$REC" PWSH="" PATH="$TMP/empty" "${PY[@]}" -c '
import sys
sys.path.insert(0, sys.argv[1])
import pwsh_isolated
pwsh_isolated.INSTALL_PATHS = ()
sys.exit(pwsh_isolated.main(["-NoProfile"]))
' "$REPO/scripts" >/dev/null 2>"$TMP/err"; rc2=$?
err2=$(cat "$TMP/err")
# A PWSH path that exists but is not executable is missing too, not a failed run (126).
# Windows has no execute bit (a `#!` file counts as executable), so there the
# not-runnable file is one that is neither a script nor a program.
if [ $WIN = 1 ]; then echo "not a program" >"$TMP/pwsh-not-executable"
else cp "$STUB" "$TMP/pwsh-not-executable"; chmod -x "$TMP/pwsh-not-executable"; fi
STUB_REC="$REC" PWSH="$TMP/pwsh-not-executable" "${PY[@]}" "$LAUNCHER" -NoProfile >/dev/null 2>"$TMP/err"; rc3=$?
err3=$(cat "$TMP/err")
if [ $rc1 = 77 ] && [ $rc2 = 77 ] && [ $rc3 = 77 ] && [[ "$err1" == *"TOOL MISSING: pwsh"* ]] \
   && [[ "$err2" == *"TOOL MISSING: pwsh"* ]] && [[ "$err3" == *"TOOL MISSING: pwsh"* ]] \
   && [ ! -e "$REC" ]; then
  ok missing_pwsh_is_77_and_starts_nothing
else bad missing_pwsh_is_77_and_starts_nothing "rc=$rc1/$rc2/$rc3 record=$( [ -e "$REC" ] && echo written)"; fi

# no_cache_dir_means_no_run
: >"$TMP/a-file"
# Git Bash does not hand a Windows program a TMPDIR that runs through a file
# (it keeps the old one), so there the unusable path is one that does not exist.
nodir="$TMP/a-file/sub"
[ $WIN = 1 ] && nodir="$TMP/no-such-dir/sub"
rm -f "$REC"
STUB_REC="$REC" PWSH="$STUB" TMPDIR="$nodir" "${PY[@]}" "$LAUNCHER" -NoProfile >/dev/null 2>"$TMP/err"; rc=$?
if [ $rc = 1 ] && grep -q '^TOOL BROKEN:' "$TMP/err" && [ ! -e "$REC" ]; then
  ok no_cache_dir_means_no_run
else bad no_cache_dir_means_no_run "rc=$rc err=$(cat "$TMP/err")"; fi

# a_timeout_ends_the_child
if command -v timeout >/dev/null 2>&1; then
  rm -f "$REC"
  start=$(date +%s)
  STUB_MODE=sleep STUB_REC="$REC" PWSH="$STUB" timeout 2 "${PY[@]}" "$LAUNCHER" -NoProfile >/dev/null 2>"$TMP/err"; rc=$?
  took=$(( $(date +%s) - start ))
  sleep 1
  pid=$(field pid); d=$(dirname "$(field cache)")
  alive=no; [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && alive=yes
  if [ $rc = 124 ] && [ $took -lt 10 ] && [ $alive = no ] && [ ! -e "$d" ] \
     && grep -q '^TOOL BROKEN: pwsh' "$TMP/err"; then
    ok a_timeout_ends_the_child
  else
    bad a_timeout_ends_the_child "rc=$rc took=${took}s child_alive=$alive cache_left=$( [ -e "$d" ] && echo yes || echo no) err=$(cat "$TMP/err")"
    [ $alive = yes ] && kill "$pid" 2>/dev/null
  fi
else
  skip "a_timeout_ends_the_child - no timeout(1) here"
fi

# a_timeout_ends_a_native_child: the same with a program that is not a shell
# script (python stands in for pwsh.exe). On Windows `timeout` ends the launcher
# without a signal, and the watcher has to end the child and remove the cache.
if command -v timeout >/dev/null 2>&1; then
  rm -f "$TMP/native"
  cat >"$TMP/native.py" <<'PY'
import os, sys, time
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    handle.write(os.environ["XDG_CACHE_HOME"])
beat = sys.argv[1] + ".beat"
for _ in range(120):
    with open(beat, "a", encoding="utf-8") as handle:
        handle.write(".")
    time.sleep(0.25)
PY
  native=$("${PY[@]}" -c 'import sys; print(sys.executable)')
  PWSH="$native" timeout 3 "${PY[@]}" "$LAUNCHER" "$TMP/native.py" "$TMP/native" >/dev/null 2>"$TMP/err"; rc=$?
  sleep 2
  d=$(dirname "$(cat "$TMP/native" 2>/dev/null || echo "$TMP/never/x")")
  beats1=$(wc -c <"$TMP/native.beat" 2>/dev/null || echo 0)
  sleep 1
  beats2=$(wc -c <"$TMP/native.beat" 2>/dev/null || echo 0)
  if [ $rc = 124 ] && [ -s "$TMP/native" ] && [ "$beats1" = "$beats2" ] && [ ! -e "$d" ] \
     && grep -q '^TOOL BROKEN: pwsh' "$TMP/err"; then
    ok a_timeout_ends_a_native_child
  else
    bad a_timeout_ends_a_native_child "rc=$rc beats=$beats1/$beats2 cache_left=$( [ -e "$d" ] && echo yes || echo no) err=$(cat "$TMP/err")"
  fi
else
  skip "a_timeout_ends_a_native_child - no timeout(1) here"
fi

# an_interrupt_ends_the_child: INT to the launcher, started with INT at its
# default as a terminal's Ctrl-C would find it, ends the sleeping stub.
# L-0730: the driver sets that default itself. Popen's restore_signals does
# not cover INT, and verify-gate.sh starts every rule as an async list, which
# a shell without job control starts with INT and QUIT ignored; a
# non-interactive sh cannot trap a signal ignored on entry, so without the
# reset the launcher never sees the INT (12 self-hosted verify-gate runs,
# "launcher=hung child_alive=yes"). A caught handler becomes SIG_DFL across
# exec, which preexec_fn would also do but Windows python refuses.
interrupt_case() {  # $1 = case name; extra args run the driver under them
  local name=$1; shift
  rm -f "$REC"
  rc=$(STUB_MODE=sleep STUB_REC="$REC" PWSH="$STUB" "$@" "${PY[@]}" - "$LAUNCHER" "$REC" <<'PY'
import os, signal, subprocess, sys, time
launcher, rec = sys.argv[1], sys.argv[2]
signal.signal(signal.SIGINT, signal.default_int_handler)
windows = os.name == "nt"
proc = subprocess.Popen([sys.executable, launcher, "-NoProfile"], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, restore_signals=True,
                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0)
for _ in range(100):
    if os.path.exists(rec) and "pid=" in open(rec).read():
        break
    time.sleep(0.1)
proc.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGINT)
try:
    print(proc.wait(timeout=10))
except subprocess.TimeoutExpired:
    proc.kill()
    print("hung")
PY
)
  sleep 1
  pid=$(field pid); d=$(dirname "$(field cache)")
  alive=no; [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && alive=yes
  # A driver that died before launching prints no status and records no pid:
  # that is a failure in its own right, not left to dirname "" being ".".
  rc=${rc:-none}
  if [ -n "$pid" ] && [ "$rc" != hung ] && [ "$rc" != none ] && [ $alive = no ] && [ ! -e "$d" ]; then
    ok "$name"
  else
    bad "$name" "launcher=$rc child_alive=$alive"
    [ $alive = yes ] && kill "$pid" 2>/dev/null
  fi
}
# Runs the driver with INT ignored, the state verify-gate.sh hands a rule,
# whichever state this suite itself was started in.
int_ignored() { ( trap '' INT; "$@" ); }
interrupt_case an_interrupt_ends_the_child
interrupt_case an_interrupt_ends_the_child_when_int_was_ignored int_ignored

# stdin_is_not_consumed
n=0
while read -r _line; do
  STUB_MODE="cat" launch -NoProfile
  n=$((n+1))
done <<'LINES'
one
two
three
LINES
if [ $n = 3 ]; then ok stdin_is_not_consumed; else bad stdin_is_not_consumed "iterated $n times"; fi

# no_gate_site_launches_pwsh_directly (static)
# shellcheck disable=SC2016  # a literal "$PWSH" is the pattern
direct=$(grep -nE '^[^#]*"\$PWSH"[[:space:]]+-' "$REPO/_verify/smoke.sh" "$REPO/_verify/run-all.sh" || true)
rules=$("${PY[@]}" - "$REPO/.crew/verify.json" <<'PY'
import json, re, sys
doc = json.load(open(sys.argv[1], encoding="utf-8"))
bad, ps1 = [], None
for rule in doc.get("rules", []):
    for cmd in rule.get("run", []):
        # A command that starts pwsh names it as a word (pwsh, pwsh.exe, .../7/pwsh);
        # pwsh_isolated.py and test_pwsh_cache_isolation.py only contain the letters.
        if re.search(r"\bpwsh(\.exe)?\b(?![-_.])", cmd) and "scripts/pwsh_isolated.py" not in cmd:
            bad.append(cmd[:80])
    if "**/*.ps1" in rule.get("paths", []):
        ps1 = rule.get("run")
want = ["python3 scripts/pwsh_isolated.py -NoProfile -File ./scripts/check-powershell.ps1"]
if ps1 != want:
    bad.append(f"ps1 rule run is {ps1!r}")
print("\n".join(bad))
PY
)
py_rc=$?
if [ $py_rc != 0 ]; then
  bad no_gate_site_launches_pwsh_directly "the verify.json scan did not run (python: ${PY[*]:-none found}, exit $py_rc)"
elif [ -z "$direct" ] && [ -z "$rules" ]; then ok no_gate_site_launches_pwsh_directly
else bad no_gate_site_launches_pwsh_directly "direct: ${direct:-none}; rules: ${rules:-none}"; fi

# real_pwsh_sees_the_private_cache
# The launcher's own candidates, so a Git Bash with pwsh only at a Windows
# install path still runs this case (CLAUDE.md: pwsh is not on its PATH).
real=$(command -v pwsh 2>/dev/null || command -v pwsh.exe 2>/dev/null || true)
if [ -z "$real" ]; then
  for c in "/c/Program Files/PowerShell/7/pwsh" "/c/Program Files/PowerShell/7/pwsh.exe" \
           "/mnt/c/Program Files/PowerShell/7/pwsh.exe" "/mnt/c/Program Files/PowerShell/7/pwsh"; do
    if [ -x "$c" ]; then real=$c; break; fi
  done
fi
if [ -n "$real" ]; then
  out=$(PWSH="$real" "${PY[@]}" "$LAUNCHER" -NoProfile -Command 'Write-Output $env:XDG_CACHE_HOME' 2>&1); rc=$?
  path=$(printf '%s\n' "$out" | tail -1)
  if [ $rc = 0 ] && [ -n "$path" ] && [ "$path" != "$AMBIENT" ] && [ ! -e "$(dirname "$path")" ]; then
    ok real_pwsh_sees_the_private_cache
  else bad real_pwsh_sees_the_private_cache "rc=$rc out=$out"; fi
else
  skip "real_pwsh_sees_the_private_cache - pwsh not found"
fi

echo
echo "pwsh-isolated: $PASS passed, $FAIL failed, $SKIP skipped"
[ $FAIL = 0 ]
