#!/usr/bin/env bash
# Dry-run checks for scripts/merge_gate.sh.
#
# No network, no credentials, no real config: merge_gate.sh resolves its
# transport through BB_CMD, so every test before the transport section points that at
# _test/stub_bb.sh and feeds it canned responses.
#
# The transport section is the exception and is deliberate: it runs the real bb.sh,
# because a fixture stub can never show whether the shipped file is invocable at
# all. It strips BITBUCKET_EMAIL and BITBUCKET_API_TOKEN from bb.sh's
# environment, so bb.sh stops at its own auth guard before curl. Still no
# network and still no credential read - see that section's own comment.
#
# What is under test is the part that cannot be checked by reading the code:
# which objects the scope resolver decides cover a branch under BOTH
# branch_match_kind schemes, that a failed export validation deletes nothing,
# that a restore never reuses a recorded id, and that a plan-limited write is
# reported as its own state instead of collapsing into "applied" or "failed".
#
# The last section, after the transport one, runs no script at all: it greps
# the skill's docs and the two catalog rows (T-0503's documentation invariants).
#
# Creates nothing outside its own mktemp -d.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
GATE="$HERE/../merge_gate.sh"
STUB="$HERE/stub_bb.sh"
PASS=0
FAIL=0

pass() { PASS=$((PASS + 1)); printf '  PASS  %s\n' "$1"; }
fail() { FAIL=$((FAIL + 1)); printf '  FAIL  %s\n' "$1"; }

command -v jq >/dev/null 2>&1 || { echo "FAIL: jq is not on PATH - cannot run these checks" >&2; exit 1; }
[ -f "$GATE" ] || { echo "FAIL: cannot find merge_gate.sh at $GATE" >&2; exit 1; }

TMP="$(mktemp -d)" || exit 1
trap 'rm -rf "$TMP"' EXIT

CASE=0
CASE_DIR=""
OUT=""
ERR=""
RC=0
LOG=""

# A mixed collection: both scope schemes, a write-protection kind, a kind that
# is not in the documented enum at all, and patterns that do and do not match.
RESTRICTIONS='{"pagelen":100,"page":1,"size":7,"values":[
  {"id":101,"kind":"require_approvals_to_merge","value":2,"branch_match_kind":"glob","pattern":"main"},
  {"id":102,"kind":"require_passing_builds_to_merge","value":1,"branch_match_kind":"glob","pattern":"*"},
  {"id":103,"kind":"require_tasks_to_be_completed","branch_match_kind":"glob","pattern":"release/*"},
  {"id":104,"kind":"enforce_merge_checks","branch_match_kind":"branching_model","branch_type":"production"},
  {"id":105,"kind":"push","branch_match_kind":"glob","pattern":"main"},
  {"id":106,"kind":"some_kind_added_after_this_script","branch_match_kind":"glob","pattern":"main"},
  {"id":107,"kind":"require_commits_behind","value":3,"branch_match_kind":"branching_model","branch_type":"development"}
]}'

new_case() {
  CASE=$((CASE + 1))
  CASE_DIR="$TMP/case$CASE"
  mkdir -p "$CASE_DIR/stub"
  LOG="$CASE_DIR/calls.log"
  : > "$LOG"
}

run_gate() {
  RC=0
  STUB_DIR="$CASE_DIR/stub" STUB_LOG="$LOG" BB_CMD="$STUB" \
    bash "$GATE" "$@" >"$CASE_DIR/out" 2>"$CASE_DIR/err" || RC=$?
  OUT="$(cat "$CASE_DIR/out")"
  ERR="$(cat "$CASE_DIR/err")"
}

calls_of() {
  local n
  n="$(grep -c "^$1$(printf '\t')" "$LOG" 2>/dev/null)" || n=0
  printf '%s' "$n"
}

want_count() {
  if [ "$2" = "$3" ]; then pass "$1 ($2)"; else fail "$1: got '$2', expected '$3'"; fi
}

want_nonzero_rc() {
  if [ "$RC" -ne 0 ]; then pass "$1 (rc=$RC)"; else fail "$1: exited 0"; fi
}

want_contains() {
  case "$2" in *"$3"*) pass "$1" ;; *) fail "$1: output does not contain '$3'" ;; esac
}

want_missing() {
  case "$2" in *"$3"*) fail "$1: output unexpectedly contains '$3'" ;; *) pass "$1" ;; esac
}

echo "== scope: a branching_model object is never resolved by guessing =="
new_case
printf '%s' "$RESTRICTIONS" > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_count "exits 3 when a scope is undetermined" "$RC" "3"
want_count "no DELETE was issued" "$(calls_of DELETE)" "0"
want_contains "names the undetermined production object" "$OUT" "UNDETERMINED id=104"
want_contains "names the undetermined development object" "$OUT" "UNDETERMINED id=107"
want_contains "tells the user how to resolve it" "$ERR" "--branch-type"
if [ -f "$CASE_DIR/backup.json" ] && [ "$(jq '.values | length' "$CASE_DIR/backup.json" 2>/dev/null)" = "7" ]; then
  pass "the export is still written and complete before the refusal"
else
  fail "the export should be complete even when the plan is refused"
fi

echo "== scope: --branch-type none decides every branching_model object =="
new_case
printf '%s' "$RESTRICTIONS" > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --branch-type none --export-to "$CASE_DIR/backup.json"
want_count "exits 0" "$RC" "0"
want_count "deletes only the two covering merge-gate globs" "$(calls_of DELETE)" "2"
want_contains "deleted id=101 (glob 'main')" "$(cat "$LOG")" "branch-restrictions/101"
want_contains "deleted id=102 (glob '*' matches main)" "$(cat "$LOG")" "branch-restrictions/102"
want_missing "did not delete id=103 (release/* does not match main)" "$(cat "$LOG")" "branch-restrictions/103"
want_missing "did not delete id=105 (push is write protection, not a merge check)" "$(cat "$LOG")" "branch-restrictions/105"
want_missing "did not delete id=106 (kind outside the documented enum)" "$(cat "$LOG")" "branch-restrictions/106"
want_contains "prints a reason for the skipped write-protection kind" "$OUT" "branch write protection"
want_contains "prints a reason for the unknown kind" "$OUT" "not exhaustive"
want_contains "scopes its claim to the kinds it manages" "$OUT" "merge-gate kinds this script"

echo "== kinds: comments-resolved is managed, review-group approvals are left alone =="
new_case
printf '%s' '{"pagelen":100,"page":1,"size":2,"values":[
  {"id":151,"kind":"require_all_comments_resolved","branch_match_kind":"glob","pattern":"main"},
  {"id":152,"kind":"require_review_group_approvals_to_merge","branch_match_kind":"glob","pattern":"main"}]}' \
  > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_count "exits 0" "$RC" "0"
want_count "one DELETE" "$(calls_of DELETE)" "1"
want_contains "deleted id=151 (require_all_comments_resolved)" "$(cat "$LOG")" "branch-restrictions/151"
want_missing "did not delete id=152 (its restore is unproven)" "$(cat "$LOG")" "branch-restrictions/152"
want_contains "the skipped review-group kind is named" "$OUT" "require_review_group_approvals_to_merge"
new_case
printf '%s' '{"pagelen":100,"page":1,"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --branch main
want_missing "the preset no longer claims the comments check has no API kind" "$OUT" "no API kind"

echo "== scope: a declared branch type is deleted under the other scheme =="
new_case
printf '%s' "$RESTRICTIONS" > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --branch-type production,release --export-to "$CASE_DIR/backup.json"
want_count "exits 0" "$RC" "0"
want_count "deletes the branching_model object too" "$(calls_of DELETE)" "3"
want_contains "deleted id=104 (branch_type production)" "$(cat "$LOG")" "branch-restrictions/104"
want_missing "did not delete id=107 (development was not declared)" "$(cat "$LOG")" "branch-restrictions/107"

echo "== export validation: a short export blocks every delete =="
new_case
printf '%s' '{"pagelen":100,"page":1,"size":7,"values":[
  {"id":201,"kind":"require_approvals_to_merge","value":1,"branch_match_kind":"glob","pattern":"main"},
  {"id":202,"kind":"require_tasks_to_be_completed","branch_match_kind":"glob","pattern":"main"}]}' \
  > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_nonzero_rc "exits non-zero on a short export"
want_count "no DELETE was issued" "$(calls_of DELETE)" "0"
want_contains "says nothing was deleted" "$ERR" "nothing was deleted"
if [ -f "$CASE_DIR/backup.json" ]; then
  fail "the unvalidated export must not be moved into place"
else
  pass "the destination file was never created"
fi

echo "== export validation: pagination with no size cannot be verified =="
new_case
printf '%s' '{"pagelen":1,"page":1,"values":[{"id":301,"kind":"push","branch_match_kind":"glob","pattern":"main"}],
  "next":"https://api.bitbucket.org/2.0/repositories/ws/repo/branch-restrictions?page=2"}' \
  > "$CASE_DIR/stub/1.body"
printf '%s' '{"pagelen":1,"page":2,"values":[{"id":302,"kind":"force","branch_match_kind":"glob","pattern":"main"}]}' \
  > "$CASE_DIR/stub/2.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_nonzero_rc "exits non-zero when completeness cannot be checked"
want_count "no DELETE was issued" "$(calls_of DELETE)" "0"

echo "== export: follows pagination and keeps every kind and scope =="
new_case
printf '%s' '{"pagelen":2,"page":1,"size":3,"values":[
  {"id":401,"kind":"require_approvals_to_merge","value":1,"branch_match_kind":"glob","pattern":"main"},
  {"id":402,"kind":"enforce_merge_checks","branch_match_kind":"branching_model","branch_type":"production"}],
  "next":"https://api.bitbucket.org/2.0/repositories/ws/repo/branch-restrictions?page=2"}' \
  > "$CASE_DIR/stub/1.body"
printf '%s' '{"pagelen":2,"page":2,"size":3,"values":[
  {"id":403,"kind":"push","branch_match_kind":"glob","pattern":"main"}]}' \
  > "$CASE_DIR/stub/2.body"
run_gate export ws repo "$CASE_DIR/all.json"
want_count "exits 0" "$RC" "0"
want_count "second page was requested" "$(calls_of GET)" "2"
want_count "every object landed in the file" "$(jq '.values | length' "$CASE_DIR/all.json" 2>/dev/null)" "3"
want_contains "kept the branching_model scope" "$(cat "$CASE_DIR/all.json" 2>/dev/null)" '"branch_type": "production"'
want_contains "kept the write-protection kind an unfiltered export must carry" "$(cat "$CASE_DIR/all.json" 2>/dev/null)" '"push"'

echo "== restore: POSTs fresh objects and never reuses a recorded id =="
new_case
cat > "$CASE_DIR/export.json" <<'JSON'
{"tool":"merge_gate.sh","format":1,"workspace":"ws","repository":"repo","count":2,
 "values":[
  {"id":999001,"kind":"require_approvals_to_merge","value":2,"branch_match_kind":"glob","pattern":"main"},
  {"id":999002,"kind":"enforce_merge_checks","branch_match_kind":"branching_model","branch_type":"production"}]}
JSON
printf '%s' '{"pagelen":100,"page":1,"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_count "exits 0" "$RC" "0"
want_count "one POST per object" "$(calls_of POST)" "2"
want_count "no PUT by recorded id" "$(calls_of PUT)" "0"
want_missing "no recorded id reaches the wire" "$(cat "$LOG")" "999001"
want_contains "rebuilt the glob scope" "$(cat "$LOG")" '"branch_match_kind":"glob","pattern":"main"'
want_contains "rebuilt the branching_model scope" "$(cat "$LOG")" '"branch_type":"production"'
want_contains "carried the integer value" "$(cat "$LOG")" '"value":2'

echo "== premium: a plan-limited write is its own state =="
new_case
printf '%s' '{"pagelen":100,"page":1,"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
# Calls 2-5 are the four preset POSTs; the last one is enforce_merge_checks.
printf '%s' '{"error":{"message":"This feature requires a Premium plan."}}' > "$CASE_DIR/stub/5.body"
echo 400 > "$CASE_DIR/stub/5.status"
run_gate enable ws repo --branch main
want_count "a plan limitation does not fail the run" "$RC" "0"
want_contains "reports the third state" "$OUT" "not-available-on-this-plan"
want_contains "the state survives into the summary" "$OUT" "not-available-on-this-plan 1"
want_contains "three applied" "$OUT" "applied 3"
want_contains "zero failed" "$OUT" "failed 0"
want_contains "quotes what the API said" "$OUT" "requires a Premium plan"
want_contains "names the premium-only kinds" "$OUT" "enforce_merge_checks"

echo "== an unclassifiable error is failed, not quietly a plan limit =="
new_case
printf '%s' '{"pagelen":100,"page":1,"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
printf '%s' '{"error":{"message":"branchrestriction already exists"}}' > "$CASE_DIR/stub/2.body"
echo 400 > "$CASE_DIR/stub/2.status"
run_gate enable ws repo --branch main
want_nonzero_rc "exits non-zero when a write failed"
want_contains "counted as failed" "$OUT" "failed 1"
want_contains "not counted as a plan limitation" "$OUT" "not-available-on-this-plan 0"

echo "== enable is idempotent: existing objects are reported, not re-POSTed =="
new_case
printf '%s' '{"pagelen":100,"page":1,"size":4,"values":[
  {"id":501,"kind":"require_approvals_to_merge","value":1,"branch_match_kind":"glob","pattern":"main"},
  {"id":502,"kind":"require_tasks_to_be_completed","branch_match_kind":"glob","pattern":"main"},
  {"id":503,"kind":"require_passing_builds_to_merge","value":1,"branch_match_kind":"glob","pattern":"main"},
  {"id":504,"kind":"enforce_merge_checks","branch_match_kind":"glob","pattern":"main"}]}' \
  > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --branch main
want_count "exits 0" "$RC" "0"
want_count "no POST" "$(calls_of POST)" "0"
want_contains "all four already present" "$OUT" "already-present 4"

echo "== a wrong value is corrected with PUT, not reported as applied-as-is =="
new_case
printf '%s' '{"pagelen":100,"page":1,"size":1,"values":[
  {"id":601,"kind":"require_approvals_to_merge","value":5,"branch_match_kind":"glob","pattern":"main"}]}' \
  > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --branch main
want_count "exits 0" "$RC" "0"
want_count "one PUT for the value change" "$(calls_of PUT)" "1"
want_contains "PUT carries only a value" "$(cat "$LOG")" '{"value":1}'
want_contains "PUT targets the live id" "$(cat "$LOG")" "branch-restrictions/601"
want_contains "says what the value was" "$OUT" "(was 5)"

echo "== an incomplete export entry fails instead of restoring something else =="
new_case
cat > "$CASE_DIR/export.json" <<'JSON'
{"tool":"merge_gate.sh","format":1,"count":3,
 "values":[
  {"id":801,"kind":"require_approvals_to_merge","value":1,"branch_match_kind":"glob"},
  {"id":802,"kind":"require_passing_builds_to_merge","branch_match_kind":"glob","pattern":"main"},
  {"id":803,"kind":"enforce_merge_checks","branch_match_kind":"branching_model"}]}
JSON
printf '%s' '{"pagelen":100,"page":1,"size":1,"values":[
  {"id":804,"kind":"require_approvals_to_merge","value":9,"pattern":"release"}]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_nonzero_rc "exits non-zero when an entry cannot be restored"
want_count "all three are failed" "$(printf '%s' "$OUT" | grep -c 'failed 3')" "1"
want_count "nothing was POSTed" "$(calls_of POST)" "0"
want_count "nothing was PUT" "$(calls_of PUT)" "0"
want_contains "a glob entry with no pattern is failed" "$ERR" "glob scope with no pattern"
want_contains "a branching_model entry with no branch_type is failed" "$ERR" "no branch_type"
want_contains "a value kind with no value is failed" "$ERR" "nothing to restore it to"
want_missing "the release restriction was not adopted as already-present" "$OUT" "already-present 1"

echo "== main-branch resolution when --branch is omitted =="
new_case
printf '%s' '{"name":"repo","mainbranch":{"name":"trunk"}}' > "$CASE_DIR/stub/1.body"
printf '%s' '{"pagelen":100,"page":1,"size":1,"values":[
  {"id":701,"kind":"require_tasks_to_be_completed","branch_match_kind":"glob","pattern":"trunk"}]}' \
  > "$CASE_DIR/stub/2.body"
run_gate disable ws repo --branch-type none --export-to "$CASE_DIR/backup.json"
want_count "exits 0" "$RC" "0"
want_contains "resolved the main branch from the repo" "$OUT" "target branch: trunk"
want_count "deleted the object covering it" "$(calls_of DELETE)" "1"

echo "== restore: users and groups survive the export-to-restore round trip =="
new_case
cat > "$CASE_DIR/export.json" <<'JSON'
{"tool":"merge_gate.sh","format":1,"workspace":"ws","repository":"repo","count":1,
 "values":[
  {"id":901,"kind":"restrict_merges","branch_match_kind":"glob","pattern":"main",
   "users":[{"uuid":"{user-1}","display_name":"Ann"}],
   "groups":[{"slug":"leads","name":"Leads"}]}]}
JSON
printf '%s' '{"pagelen":100,"page":1,"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_count "exits 0" "$RC" "0"
want_count "one POST for the restriction" "$(calls_of POST)" "1"
want_contains "carried the users array" "$(cat "$LOG")" '"uuid":"{user-1}"'
want_contains "carried the groups array" "$(cat "$LOG")" '"slug":"leads"'

echo "== restore: an export with no .values key fails instead of restoring nothing =="
new_case
printf '%s' '{}' > "$CASE_DIR/export.json"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_nonzero_rc "exits non-zero on a values-less export"
want_count "no POST was issued" "$(calls_of POST)" "0"
want_contains "names the missing .values array" "$ERR" "no top-level .values array"

echo "== restore: a foreign export warns but still restores =="
new_case
cat > "$CASE_DIR/export.json" <<'JSON'
{"tool":"merge_gate.sh","format":1,"workspace":"other-ws","repository":"other-repo","count":0,
 "values":[]}
JSON
printf '%s' '{"pagelen":100,"page":1,"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_count "exits 0 - a cross-repo export is a warning, not a failure" "$RC" "0"
want_contains "warns about the mismatched origin" "$ERR" "WARNING"
want_contains "names where the export came from" "$ERR" "other-ws/other-repo"
want_contains "names the intended target" "$ERR" "not the target ws/repo"

echo "== pagination: a self-referencing 'next' does not loop forever =="
new_case
printf '%s' '{"pagelen":100,"page":1,"size":1,"values":[
  {"id":901,"kind":"push","branch_match_kind":"glob","pattern":"main"}],
  "next":"https://api.bitbucket.org/2.0/repositories/ws/repo/branch-restrictions?pagelen=100"}' \
  > "$CASE_DIR/stub/1.body"
# Every unstubbed call falls back to this same cyclic body, so a run without
# loop detection keeps re-fetching the identical URL rather than stopping
# after one repeat.
cp "$CASE_DIR/stub/1.body" "$CASE_DIR/stub/GET.body"
run_gate export ws repo "$CASE_DIR/out.json"
want_nonzero_rc "exits non-zero on a cyclic 'next'"
want_count "only the first page was fetched before the cycle was caught" "$(calls_of GET)" "1"
want_contains "names the loop as the cause" "$ERR" "looped"
want_contains "names the repeated URL" "$ERR" "branch-restrictions?pagelen=100"

echo "== pagination: a long non-cyclic 'next' chain is capped, not followed forever =="
new_case
i=1
while [ "$i" -le 6 ]; do
  next=$((i + 1))
  printf '{"pagelen":1,"page":%d,"values":[{"id":%d,"kind":"push","branch_match_kind":"glob","pattern":"main"}],"next":"https://api.bitbucket.org/2.0/repositories/ws/repo/branch-restrictions?pagelen=1&page=%d"}' \
    "$i" "$i" "$next" > "$CASE_DIR/stub/$i.body"
  i=$((i + 1))
done
# The cap is overridden low so the test does not need thousands of pages.
RC=0
STUB_DIR="$CASE_DIR/stub" STUB_LOG="$LOG" BB_CMD="$STUB" MERGE_GATE_MAX_PAGES=5 \
  bash "$GATE" export ws repo "$CASE_DIR/out.json" >"$CASE_DIR/out" 2>"$CASE_DIR/err" || RC=$?
OUT="$(cat "$CASE_DIR/out")"
ERR="$(cat "$CASE_DIR/err")"
want_nonzero_rc "exits non-zero once the page cap is exceeded"
want_count "stopped after MAX_PAGES fetches, not before and not after" "$(calls_of GET)" "5"
want_contains "names the page cap as the cause" "$ERR" "exceeded 5 page"

# Keep the suspect object between two matches: even a late refusal must
# leave both of the good restrictions in place.
APPROVAL='{"id":101,"kind":"require_approvals_to_merge","value":2,"branch_match_kind":"glob","pattern":"main"}'
PRODUCTION='{"id":104,"kind":"enforce_merge_checks","branch_match_kind":"branching_model","branch_type":"production"}'
PUSH='{"id":105,"kind":"push","branch_match_kind":"glob","pattern":"main"}'
COMMENTS='{"id":151,"kind":"require_all_comments_resolved","branch_match_kind":"glob","pattern":"main"}'

three_restrictions() {
  printf '{"size":3,"values":[%s,%s,%s]}' "$APPROVAL" "$1" "$COMMENTS" > "$CASE_DIR/stub/1.body"
}

want_refusal() { # rc, diagnostic, methods that must never reach the stub
  local method diagnostic
  want_count "exits $1" "$RC" "$1"
  diagnostic="$OUT"$'\n'"$ERR"
  if [ "$1" = 3 ]; then
    # A normal plan line includes id= and may also mention a kind.
    # Require the field in the refusal itself, apart from the row label.
    diagnostic="$(grep -F UNDETERMINED <<< "$diagnostic" | sed 's/id=[^[:space:]]*//g')"
  fi
  if grep -iwF -- "$2" <<< "$diagnostic" >/dev/null; then
    pass "names the cause ($2)"
  else
    fail "no diagnostic naming '$2'"
  fi
  shift 2
  for method in "$@"; do
    want_count "no $method was issued" "$(calls_of "$method")" "0"
  done
}

refuse_object() { # description, object, field, optional disable arguments
  echo "== disable: $1 =="
  new_case
  three_restrictions "$2"
  local field="$3"
  shift 3
  run_gate disable ws repo --branch main "$@" --export-to "$CASE_DIR/backup.json"
  want_refusal 3 "$field" DELETE
}

refuse_object "missing kind" '{"id":104,"branch_match_kind":"branching_model","branch_type":"production"}' kind
refuse_object "null kind" '{"id":104,"kind":null,"branch_match_kind":"branching_model","branch_type":"production"}' kind
refuse_object "empty kind" '{"id":104,"kind":"","branch_match_kind":"branching_model","branch_type":"production"}' kind
refuse_object "missing id on a delete candidate" \
  '{"kind":"enforce_merge_checks","branch_match_kind":"branching_model","branch_type":"production"}' id --branch-type production
refuse_object "missing id on write protection" '{"kind":"push","branch_match_kind":"glob","pattern":"main"}' id
refuse_object "missing branch_type even with --branch-type none" \
  '{"id":104,"kind":"enforce_merge_checks","branch_match_kind":"branching_model"}' branch_type --branch-type none

for action in disable enable; do
  for cause in "HTTP 500" "mainbranch"; do
    echo "== $action: main branch lookup failed ($cause) =="
    new_case
    if [ "$cause" = "HTTP 500" ]; then
      echo 500 > "$CASE_DIR/stub/1.status"
    else
      printf '%s' '{"name":"repo"}' > "$CASE_DIR/stub/1.body"
    fi
    # A swallowed lookup failure lets '*' match the empty branch.
    printf '%s' '{"size":1,"values":[{"id":102,"kind":"require_passing_builds_to_merge",
      "value":1,"branch_match_kind":"glob","pattern":"*"}]}' > "$CASE_DIR/stub/2.body"
    if [ "$action" = disable ]; then
      run_gate disable ws repo --export-to "$CASE_DIR/backup.json"
      want_refusal 1 "$cause" DELETE
    else
      run_gate enable ws repo
      want_refusal 1 "$cause" POST PUT
    fi
  done
done

echo "== fetch: an empty HTTP 200 body is not an empty collection =="
new_case
: > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_refusal 1 "empty" DELETE

echo "== fetch: a page without values =="
new_case
printf '%s' '{"page":1,"size":0}' > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_refusal 1 "values" DELETE

echo "== scope: a comma alone declares no usable branch type =="
new_case
three_restrictions "$PRODUCTION"
run_gate disable ws repo --branch main --branch-type , --export-to "$CASE_DIR/backup.json"
want_refusal 2 "--branch-type" DELETE

echo "== enable: empty live list despite reported size =="
new_case
printf '%s' '{"size":4,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --branch main
want_refusal 1 "holds 0 restriction(s) but the API reported 4" POST PUT

for source in preset export; do
  echo "== enable: short live list with $source =="
  new_case
  printf '{"size":2,"values":[%s]}' "$APPROVAL" > "$CASE_DIR/stub/1.body"
  if [ "$source" = preset ]; then
    run_gate enable ws repo --branch main
  else
    printf '{"count":1,"values":[%s]}' "$COMMENTS" > "$CASE_DIR/export.json"
    run_gate enable ws repo --from-export "$CASE_DIR/export.json"
  fi
  want_refusal 1 "holds 1 restriction(s) but the API reported 2" POST PUT
done

echo "== enable: pagination without size =="
new_case
printf '{"values":[%s],"next":"https://api.bitbucket.org/2.0/page2"}' "$PUSH" > "$CASE_DIR/stub/1.body"
printf '{"values":[%s]}' "$COMMENTS" > "$CASE_DIR/stub/2.body"
run_gate enable ws repo --branch main
want_refusal 1 size POST PUT

refuse_live() { # description, object, field
  echo "== enable: $1 =="
  new_case
  printf '{"size":1,"values":[%s]}' "$2" > "$CASE_DIR/stub/1.body"
  run_gate enable ws repo --branch main
  want_refusal 3 "$3" POST PUT
  want_contains "reported on stderr" "$ERR" "UNDETERMINED"
}

refuse_live "missing kind" '{"id":1,"pattern":"main","value":1}' kind
refuse_live "missing pattern" '{"id":1,"kind":"require_approvals_to_merge","value":1}' pattern
refuse_live "null element" null id
refuse_live "missing value" '{"id":1,"kind":"require_approvals_to_merge","pattern":"main"}' value
refuse_live "missing branch type" '{"id":1,"kind":"push","branch_match_kind":"branching_model"}' branch_type
refuse_live "unknown scope" '{"id":1,"kind":"push","branch_match_kind":"other","pattern":"main"}' branch_match_kind
refuse_live "missing id" '{"kind":"push","pattern":"main"}' id
refuse_live "empty kind" '{"id":1,"kind":"","pattern":"main"}' kind
for bad_value in null 1.5 '"1"'; do
  refuse_live "invalid value $bad_value" \
    '{"id":1,"kind":"require_approvals_to_merge","pattern":"main","value":'"$bad_value"'}' value
done

echo "== enable: unrelated unreadable restrictions after matches block even a PUT =="
new_case
printf '{"size":4,"values":[%s,{"id":2,"kind":"require_tasks_to_be_completed","pattern":"main"},
  {"id":3,"kind":"push","pattern":false},{"id":4,"kind":"other","branch_type":42,"pattern":"release"}]}' \
  "$APPROVAL" > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --branch main
want_refusal 3 pattern POST PUT
want_contains "also reports invalid branch_type" "$ERR" "branch_type"
want_count "both unreadable rows" "$(grep -c UNDETERMINED <<< "$ERR")" 2

echo "== enable: readable write protection, unknown kind and branching model =="
new_case
printf '{"size":3,"values":[%s,{"id":2,"kind":"other","pattern":"main"},%s]}' \
  "$PUSH" "$PRODUCTION" > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --branch main
want_count "exits 0" "$RC" 0
want_count "all four POSTed" "$(calls_of POST)" 4
want_count "no PUT" "$(calls_of PUT)" 0

echo "== enable: empty branch_match_kind is a glob =="
new_case
printf '%s' '{"size":1,"values":[{"id":1,"kind":"enforce_merge_checks","branch_match_kind":"","pattern":"main"}]}' \
  > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --branch main
want_count "exits 0" "$RC" 0
want_contains "one already present" "$OUT" "already-present 1"
want_count "only three POSTed" "$(calls_of POST)" 3
want_count "no PUT" "$(calls_of PUT)" 0

echo "== restore: a live match with a different value but no id =="
new_case
printf '{"count":1,"values":[%s]}' "$APPROVAL" > "$CASE_DIR/export.json"
printf '%s' '{"size":1,"values":[
  {"kind":"require_approvals_to_merge","value":5,"branch_match_kind":"glob","pattern":"main"}]}' \
  > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_refusal 3 "id" POST PUT

echo "== restore: .values must be an array even when its contents look valid =="
new_case
printf '{"count":1,"values":{"one":%s}}' "$COMMENTS" > "$CASE_DIR/export.json"
printf '%s' '{"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_refusal 1 ".values" POST PUT

echo "== disable: an empty collection is valid =="
new_case
printf '%s' '{"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_count "exits 0" "$RC" "0"
want_count "no DELETE was issued" "$(calls_of DELETE)" "0"
want_contains "reports removed 0" "$OUT" "removed 0"

echo "== disable: a single page needs no size =="
new_case
printf '{"values":[%s]}' "$COMMENTS" > "$CASE_DIR/stub/1.body"
run_gate disable ws repo --branch main --export-to "$CASE_DIR/backup.json"
want_count "exits 0" "$RC" "0"
want_count "one DELETE" "$(calls_of DELETE)" "1"
want_contains "deleted the matching glob" "$(cat "$LOG")" "branch-restrictions/151"

echo "== restore: comments-resolved keeps its scope and drops its old id =="
new_case
printf '{"count":1,"values":[%s]}' "$COMMENTS" > "$CASE_DIR/export.json"
printf '%s' '{"size":0,"values":[]}' > "$CASE_DIR/stub/1.body"
run_gate enable ws repo --from-export "$CASE_DIR/export.json"
want_count "exits 0" "$RC" "0"
want_count "one POST" "$(calls_of POST)" "1"
want_count "no PUT" "$(calls_of PUT)" "0"
want_contains "restored comments-resolved" "$(cat "$LOG")" '"kind":"require_all_comments_resolved"'
want_contains "restored its glob scope" "$(cat "$LOG")" '"branch_match_kind":"glob","pattern":"main"'
want_missing "no recorded id on the POST" "$(cat "$LOG")" '"id"'

echo "== failed jq reads: sweep every call made on the clean path =="
# Count one byte per invocation, without consuming jq's stdin. Each run
# has its own counter and a marker proving that the selected call failed.
jq_path="$(type -P jq)" || exit 1
case "$jq_path" in /*) ;; *) jq_path="$PWD/$jq_path" ;; esac
mkdir "$TMP/shim" || exit 1
cat > "$TMP/shim/jq" <<'SHIM'
#!/usr/bin/env bash
set -u
printf . >> "$JQ_COUNTER" || exit 1
calls="$(<"$JQ_COUNTER")"
if [ "${#calls}" -eq "$JQ_FAIL_AT" ]; then
  : > "$JQ_COUNTER.failed"
  exit 5
fi
exec "$REAL_JQ" "$@"
SHIM
chmod +x "$TMP/shim/jq" || exit 1

run_sweep_case() { # fixture, failing call (0 for a clean run)
  new_case
  local args=(disable ws repo --branch main --export-to "$CASE_DIR/backup.json")
  case "$1" in
    determinable) three_restrictions "$PUSH" ;;
    undetermined) three_restrictions "$PRODUCTION" ;;
    restore)
      # Tasks are already present, approvals need a PUT, only comments
      # are absent. Neither live kind may ever be POSTed.
      printf '%s' '{"size":2,"values":[
        {"id":601,"kind":"require_tasks_to_be_completed","branch_match_kind":"glob","pattern":"main"},
        {"id":602,"kind":"require_approvals_to_merge","value":5,"branch_match_kind":"glob","pattern":"main"}]}' \
        > "$CASE_DIR/stub/1.body"
      printf '{"workspace":"ws","repository":"repo","count":3,"values":[
        {"id":600,"kind":"require_tasks_to_be_completed","branch_match_kind":"glob","pattern":"main"},%s,%s]}' \
        "$APPROVAL" "$COMMENTS" > "$CASE_DIR/export.json"
      args=(enable ws repo --from-export "$CASE_DIR/export.json") ;;
  esac
  PATH="$TMP/shim:$PATH" REAL_JQ="$jq_path" JQ_COUNTER="$CASE_DIR/jq.calls" JQ_FAIL_AT="$2" \
    run_gate "${args[@]}"
}

# Compare the whole set, independent of delete order.
deleted_ids() {
  awk -F '\t' '$1 == "DELETE" {print $2}' "$LOG" |
    sed 's|^repositories/ws/repo/branch-restrictions/||' | sort | paste -sd, -
}

only_comments_posted() {
  awk -F '\t' '$1 == "POST" {print $3}' "$LOG" |
    jq -se 'all(.[]; .kind == "require_all_comments_resolved" and
      .branch_match_kind == "glob" and .pattern == "main")' >/dev/null
}

sweep_jq() {
  local fixture="$1" calls="" n bad=""
  run_sweep_case "$fixture" 0
  case "$fixture" in
    determinable)
      want_count "clean disable exits 0" "$RC" "0"
      want_count "clean disable deletes exactly 101 and 151" "$(deleted_ids)" "101,151" ;;
    undetermined)
      want_count "clean undetermined plan exits 3" "$RC" "3"
      want_count "clean undetermined plan issues no DELETE" "$(calls_of DELETE)" "0"
      want_contains "production is undetermined" "$OUT" "UNDETERMINED id=104" ;;
    restore)
      want_count "clean restore exits 0" "$RC" "0"
      want_contains "one entry already present" "$OUT" "already-present 1"
      want_count "clean restore issues one PUT" "$(calls_of PUT)" "1"
      want_contains "PUT updates the live approvals restriction" "$(cat "$LOG")" "branch-restrictions/602"
      want_count "clean restore issues one POST" "$(calls_of POST)" "1"
      if only_comments_posted; then pass "only comments were POSTed"; else fail "wrong POST on clean restore"; fi ;;
  esac
  if [ -f "$CASE_DIR/jq.calls" ]; then calls="$(<"$CASE_DIR/jq.calls")"; fi
  if [ "${#calls}" -eq 0 ]; then
    fail "$fixture: jq shim counted no calls"
    return
  fi
  for ((n = 1; n <= ${#calls}; n++)); do
    run_sweep_case "$fixture" "$n"
    if [ ! -f "$CASE_DIR/jq.calls.failed" ] || [ "$RC" -eq 0 ]; then
      bad+=" $n"
    elif [ "$fixture" = restore ]; then
      only_comments_posted || bad+=" $n"
    elif [ "$(calls_of DELETE)" != 0 ]; then
      bad+=" $n"
    fi
  done
  if [ -z "$bad" ]; then
    pass "$fixture: safe on all ${#calls} jq failures"
  else
    fail "$fixture: unsafe or missed jq failures at calls$bad (of ${#calls})"
  fi
}

sweep_jq determinable
sweep_jq undetermined
sweep_jq restore

echo "== transport: the shipped bb.sh is invocable the way it is actually invoked =="
# Everything above stubs the transport with a 755 fixture, so none of it can see
# a defect in the real bb.sh. It was shipped 100644 and exec'd as a program at
# both SKILL.md's documented smoke test and merge_gate.sh's default transport,
# so every POSIX clone got "Permission denied" / rc 126 - for the whole life of
# the file, invisibly, because the fixture stub stood in for it.
#
# bb.sh IS run below, unlike everywhere else in this file. Both credential
# variables are stripped from its environment, so it stops at its own auth guard
# (bb.sh:12-16) before curl is ever reached: no network, no credential read.
BB_REAL="$HERE/../bb.sh"
BB_DIR="$(cd "$(dirname "$BB_REAL")" && pwd)"
NOCRED="env -u BITBUCKET_EMAIL -u BITBUCKET_API_TOKEN"
GUARD_TEXT="set BITBUCKET_EMAIL and BITBUCKET_API_TOKEN"

# 1. The committed mode. Asserted against the git index, not the filesystem: a
#    sandbox or a mount that reports every file rwxrwxrwx makes an `-x` test
#    vacuous while the index - which is what a clone gets - still says 644. An
#    index that cannot be read is its own failure, never a silent pass.
#    Same defect and same check as crew 0.19.80's find-polluter.sh
#    (plugin/crew/tests/test_debugging_method.py:352-375, CHANGELOG.md:637-639).
new_case
INDEX_MODE="$(git -C "$BB_DIR" ls-files -s -- bb.sh 2>/dev/null | awk '{print $1}')"
if [ -z "$INDEX_MODE" ]; then
  fail "could not read bb.sh's mode from the git index - the committed mode is unverified, not assumed fine"
elif [ "$INDEX_MODE" = "100755" ]; then
  pass "bb.sh is committed executable (100755)"
else
  fail "bb.sh is tracked at mode $INDEX_MODE, not 100755. Fix with \`git update-index --chmod=+x skills/bitbucket/scripts/bb.sh\` - a worktree chmod alone does not change what a fresh clone gets, only the index bit does"
fi

# 2. bb.sh runs as a bash program and reaches its own auth guard. Asserts the
#    guard's text, not just a non-126 exit code: a script that died for some
#    other reason would also exit non-126.
new_case
RC=0
$NOCRED bash "$BB_REAL" GET user >"$CASE_DIR/out" 2>"$CASE_DIR/err" || RC=$?
OUT="$(cat "$CASE_DIR/out")"; ERR="$(cat "$CASE_DIR/err")"
want_count "bash scripts/bb.sh reaches the auth guard, not a shell error" "$RC" "1"
want_contains "the auth guard is what stopped it" "$ERR" "$GUARD_TEXT"
want_missing "not a permission failure" "$ERR" "Permission denied"

# 3. merge_gate.sh's default transport - BB_CMD unset, so $HERE/bb.sh, the real
#    file - gets far enough to be stopped by bb.sh's auth guard rather than by
#    the shell refusing to exec it. This is the call path at merge_gate.sh:105.
new_case
RC=0
$NOCRED bash "$GATE" export ws repo "$CASE_DIR/out.json" \
  >"$CASE_DIR/out" 2>"$CASE_DIR/err" || RC=$?
OUT="$(cat "$CASE_DIR/out")"; ERR="$(cat "$CASE_DIR/err")"
want_nonzero_rc "the default transport still fails without credentials"
want_missing "the default transport is not blocked by the executable bit" "$ERR" "Permission denied"
want_contains "it failed on bb.sh's auth guard instead" "$ERR" "$GUARD_TEXT"

echo "== documentation invariants (T-0503) =="
# The aws-ops report of 2026-09-28 (items 18-20) named three API behaviours the
# skill's docs were silent on: variables GETs read back without the trailing
# slash, repository access tokens being UI-only on Cloud, and reviewers on a
# Bitbucket PR. These cases keep those entries, the trailing slash itself, and
# the two catalog rows from drifting apart. No network: they read only files in
# this repo. Each pattern was checked RED on the docs before the entries existed,
# so none of them passes on the docs' silence.
SKILL_DIR="$HERE/../.."
SKILL_MD="$SKILL_DIR/SKILL.md"
API_MD="$SKILL_DIR/references/api.md"
ROOT_README="$HERE/../../../../README.md"
SKILLS_README="$HERE/../../../README.md"

# section FILE HEADING-PREFIX: the lines from the heading that starts with
# HEADING-PREFIX up to the next heading of the same or a higher level. A pattern checked against the
# whole file passes when the phrase moves to an unrelated section (review round
# 1, FIX), so each invariant reads only the section it belongs to. A missing
# section prints nothing, and every check below fails on an empty section.
section() {
  awk -v h="$2" '
    BEGIN { lvl = match(h, /^#+/) ? RLENGTH : 0 }
    /^#+ / {
      match($0, /^#+/)
      if (on && RLENGTH <= lvl) on = 0
      if (index($0, h) == 1) on = 1
    }
    on { print }
  ' "$1"
}
# in_section NAME FILE HEADING FIXED-STRING: PASS only when the section exists
# and carries the string.
in_section() {
  _sec="$(section "$2" "$3")"
  if [ -n "$_sec" ] && printf '%s\n' "$_sec" | grep -qF -- "$4"; then
    pass "$1"
  else
    fail "$1"
  fi
}
VARS_H='## Pipeline and deployment variables'
TOKENS_H='## Repository access tokens'
TASKS_H='## Common tasks'
API_REV_H='### Default reviewers'
API_VARS_H='## Pipeline and deployment variables'

in_section "SKILL.md: variables GET is written with the trailing slash" \
  "$SKILL_MD" "$VARS_H" 'pipelines_config/variables/'
in_section "SKILL.md: an empty values list from the slash-less path is could-not-tell" \
  "$SKILL_MD" "$VARS_H" 'could not tell'
in_section "SKILL.md: default reviewers are named" \
  "$SKILL_MD" "$TASKS_H" 'effective-default-reviewers'
in_section "SKILL.md: the access-token create endpoint is placed on Data Center" \
  "$SKILL_MD" "$TOKENS_H" 'Data Center'
# effective-default-reviewers and workspace members answer with
# `values[].user.uuid` (swagger.v3.json: paginated_default_reviewer_and_type,
# paginated_workspace_memberships); only the repo-level list is `values[].uuid`
# (paginated_accounts). Review round 1, FIX: the docs sent readers to
# `values[].uuid` on effective-default-reviewers, which holds no uuid.
in_section "SKILL.md: reviewer uuids are read from values[].user.uuid" \
  "$SKILL_MD" "$TASKS_H" 'values[].user.uuid'
in_section "api.md: reviewer uuids are read from values[].user.uuid" \
  "$API_MD" "$API_REV_H" 'values[].user.uuid'
if grep -qF -- '`values[].uuid` from `effective-default-reviewers`' "$SKILL_MD" "$API_MD"; then
  fail "no doc reads a uuid from values[].uuid on effective-default-reviewers"
else
  pass "no doc reads a uuid from values[].uuid on effective-default-reviewers"
fi
# swagger.v3.json: the project-level PUT and DELETE both need
# admin:project:bitbucket / project:admin (review round 1, FIX).
in_section "api.md: project-level PUT and DELETE both carry their scope" \
  "$API_MD" "$API_REV_H" 'project-level PUT and DELETE `admin:project:bitbucket`'
in_section "api.md: both variables paths carry the trailing slash" \
  "$API_MD" "$API_VARS_H" 'pipelines_config/variables/'
in_section "api.md: the deployment variables path carries the trailing slash" \
  "$API_MD" "$API_VARS_H" 'deployments_config/environments/{environment_uuid}/variables/'
in_section "api.md: default-reviewer endpoints are listed" \
  "$API_MD" "$API_REV_H" 'default-reviewers/{target_username}'
in_section "api.md: effective default reviewers are listed" \
  "$API_MD" "$API_REV_H" 'effective-default-reviewers'
# uncited_bullets FILE HEADING: the first line of every `- ` bullet in that
# section that carries no developer.atlassian.com link anywhere in the bullet.
# Every API statement cites its Atlassian page (spec acceptance; review round
# 1, FIX). Prints "NO SECTION" when the heading is absent, so a renamed
# heading fails instead of reading as "no uncited bullet".
uncited_bullets() {
  section "$1" "$2" | awk '
    function flush() { if (inb && b !~ /developer\.atlassian\.com/) print first; inb = 0; b = "" }
    NR == 1 { seen = 1 }
    /^#+ / { flush(); next }
    /^- / { flush(); inb = 1; first = $0; b = $0; next }
    /^[^ ]/ { flush(); next }
    inb { b = b " " $0 }
    END { flush(); if (!seen) print "NO SECTION" }
  '
}
for H in "$API_REV_H" "$API_VARS_H"; do
  UNCITED="$(uncited_bullets "$API_MD" "$H")"
  if [ -z "$UNCITED" ]; then
    pass "api.md: every bullet under '$H' cites its Atlassian page"
  else
    fail "api.md: every bullet under '$H' cites its Atlassian page: $UNCITED"
  fi
done
# token_scan DIR: "found", "absent" or "could not tell". grep -r exits 2 on a
# read error, and that is not proof of absence (review round 1, FIX: the old
# `if grep ...; else pass` read exit 2 as "no token").
# A token-shaped literal: Atlassian API tokens start ATATT, and the placeholder
# SKILL.md uses (ATATT...) is far shorter than 20 characters after the prefix.
token_scan() {
  _rc=0
  grep -rEq 'ATATT[A-Za-z0-9_-]{20,}|ATCTT[A-Za-z0-9_-]{20,}' "$1" 2>/dev/null || _rc=$?
  case "$_rc" in
    0) echo found ;;
    1) echo absent ;;
    *) echo "could not tell (grep exit $_rc)" ;;
  esac
}
SCAN="$(token_scan "$SKILL_DIR")"
if [ "$SCAN" = absent ]; then
  pass "no token-shaped value anywhere under skills/bitbucket/"
else
  fail "no token-shaped value anywhere under skills/bitbucket/: $SCAN"
fi
SCAN="$(token_scan "$TMP/no-such-dir")"
case "$SCAN" in
  "could not tell"*) pass "an unreadable tree is could-not-tell, never absent" ;;
  *) fail "an unreadable tree is could-not-tell, never absent: got '$SCAN'" ;;
esac
# The two catalogs differ only in the link target; an empty row on either side
# is a failure, not a match.
ROW_ROOT="$(grep -F '[`bitbucket`](skills/bitbucket)' "$ROOT_README" | sed 's#](skills/bitbucket)#](bitbucket)#')"
ROW_SKILLS="$(grep -F '[`bitbucket`](bitbucket)' "$SKILLS_README")"
if [ -n "$ROW_ROOT" ] && [ "$ROW_ROOT" = "$ROW_SKILLS" ]; then
  pass "README.md and skills/README.md carry the same bitbucket row"
else
  fail "README.md and skills/README.md carry the same bitbucket row"
fi

printf '\n%s passed, %s failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ] || exit 1
