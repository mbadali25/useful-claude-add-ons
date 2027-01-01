#!/usr/bin/env bash
# merge_gate.sh - export, remove and re-create the branch restrictions that make
# up a Bitbucket Cloud repo's merge gate.
#
# Usage:
#   merge_gate.sh export  <ws> <repo> <outfile>
#   merge_gate.sh disable <ws> <repo> [--branch NAME] [--export-to FILE]
#                                     [--branch-type LIST|none] [--dry-run]
#   merge_gate.sh enable  <ws> <repo> [--branch NAME] [--from-export FILE]
#
# Everything is one REST resource:
#   GET|POST        repositories/{ws}/{repo}/branch-restrictions
#   GET|PUT|DELETE  repositories/{ws}/{repo}/branch-restrictions/{id}
# A check is ON because an object exists and OFF because it does not. There is no
# falsey PUT: PUT only changes `value` on the four kinds that carry an integer.
#
# Transport is scripts/bb.sh, which owns auth and curl. Set BB_CMD to point at
# something else (the test suite points it at a fixture stub, so no credentials
# and no network are involved). Auth is deliberately NOT re-checked here - bb.sh
# already does it.
#
# The default transport is run as `bash <path>` rather than exec'd. bb.sh is a
# file this repo ships, and a shipped file's executable bit is not something to
# depend on: it was committed 100644 and every POSIX clone failed here with
# "Permission denied" (126). A caller-supplied BB_CMD is exec'd as given - it is
# whatever the caller chose and may not be a bash script at all.
#
# Requires: jq. Needs the `repository:admin` scope for reads as well as writes;
# there is no read-only scope for branch restrictions.
set -uo pipefail

API_BASE="https://api.bitbucket.org/2.0"
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -n "${BB_CMD:-}" ]; then
  BB=("$BB_CMD")
else
  BB=(bash "$HERE/bb.sh")
fi

# Exit codes: 1 API/IO failure, 2 usage, 3 undetermined (nothing deleted by
# disable or written by enable), 4 one or more entries failed.
E_FAIL=1
E_USAGE=2
E_UNDETERMINED=3
E_WRITE=4

# The kinds this script treats as the merge gate. `push`, `force` and `delete`
# are branch write protection, not merge checks, and are deliberately excluded:
# `disable` must not quietly open a protected branch to direct pushes.
KINDS_MERGE_GATE="
restrict_merges
require_tasks_to_be_completed
require_approvals_to_merge
require_default_reviewer_approvals_to_merge
require_no_changes_requested
require_passing_builds_to_merge
require_commits_behind
reset_pullrequest_approvals_on_change
smart_reset_pullrequest_approvals
reset_pullrequest_changes_requested_on_change
require_all_dependencies_merged
require_all_comments_resolved
enforce_merge_checks
allow_auto_merge_when_builds_pass
"
# `require_review_group_approvals_to_merge` is left out on purpose: Atlassian's
# schema lists the kind but documents no field naming the review group, so this
# script cannot show that an export restores it. `disable` skips it and says so.
KINDS_WRITE_PROTECTION="push force delete"
# Atlassian documents these three as Premium-only. The script does not rely on
# this list to decide anything - it reports what the API answered - but names
# them when a write comes back as a plan limitation.
KINDS_PREMIUM_ONLY="reset_pullrequest_approvals_on_change smart_reset_pullrequest_approvals enforce_merge_checks"
# Kinds whose object carries an integer `value`. All others are presence-only.
KINDS_WITH_VALUE="require_approvals_to_merge require_default_reviewer_approvals_to_merge require_passing_builds_to_merge require_commits_behind"

# The preset `enable` applies when no --from-export is given. Everything not
# listed here is left absent, which is how a check is OFF.
PRESET='[
  {"kind":"require_approvals_to_merge","value":1},
  {"kind":"require_tasks_to_be_completed"},
  {"kind":"require_passing_builds_to_merge","value":1},
  {"kind":"enforce_merge_checks"}
]'

usage() {
  sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
  exit "$E_USAGE"
}

die() { printf 'ERROR: %s\n' "$*" >&2; exit "$E_FAIL"; }

command -v jq >/dev/null 2>&1 || die "jq is required but not on PATH."

WORK="$(mktemp -d)" || die "could not create a temp directory."
trap 'rm -rf "$WORK"' EXIT

in_list() { # $1 needle, $2 whitespace-separated haystack
  local item
  for item in $2; do [ "$item" = "$1" ] && return 0; done
  return 1
}

# ---------------------------------------------------------------- transport --

BB_STATUS=""
BB_BODY=""
BB_ERR=""

bb_call() { # METHOD path [json-body] -> BB_STATUS, BB_BODY, BB_ERR; rc 0 on 2xx
  local method="$1" path="$2" body="${3:-}" rc=0
  local err="$WORK/bb.err"
  : > "$err"
  # Assignment and status are split on purpose: `local x=$(...)` returns local's
  # status, not the command's, and would swallow every failure here.
  if [ -n "$body" ]; then
    BB_BODY="$("${BB[@]}" "$method" "$path" "$body" 2>"$err")" || rc=$?
  else
    BB_BODY="$("${BB[@]}" "$method" "$path" 2>"$err")" || rc=$?
  fi
  BB_ERR="$(cat "$err")"
  # bb.sh writes `HTTP <code>` plus free-text hints to stderr; anchor the parse.
  BB_STATUS="$(sed -n 's/^HTTP \([0-9][0-9]*\).*/\1/p' "$err" | tail -n 1)"
  if [ -z "$BB_STATUS" ]; then
    if [ "$rc" -eq 0 ]; then BB_STATUS="200"; else BB_STATUS="unknown"; fi
  fi
  return "$rc"
}

api_error_text() { # one-line, verbatim-as-possible account of the last failure
  local msg
  msg="$(printf '%s' "$BB_BODY" | jq -r '.error.message // empty' 2>/dev/null)"
  local detail
  detail="$(printf '%s' "$BB_BODY" | jq -r '.error.detail // empty' 2>/dev/null)"
  [ -n "$detail" ] && msg="$msg | $detail"
  if [ -z "${msg// /}" ] || [ "$msg" = " | " ]; then
    msg="$(printf '%s' "$BB_BODY" | tr '\n' ' ' | cut -c1-300)"
  fi
  [ -n "${msg// /}" ] || msg="$(printf '%s' "$BB_ERR" | tr '\n' ' ')"
  printf 'HTTP %s: %s' "$BB_STATUS" "$msg"
}

plan_limited() { # $1 status, $2 body -> 0 when the API said "not on your plan"
  [ "$1" = "402" ] && return 0
  printf '%s' "$2" | grep -qiE \
    'premium|upgrade (your|to a)|not available (on|for|in) (your|this)|paid plan|plan does not (include|support)|requires an? [a-z]+ plan' \
    && return 0
  return 1
}

# ------------------------------------------------------------------- reads --

DECLARED_SIZE=""   # `size` from the first page: the total across all pages
HAD_NEXT=0
# A cap on how many 'next' links fetch_restrictions will follow. The API is
# trusted for shape but not for termination: a cyclic or merely endless
# 'next' chain must not turn one export into an unbounded loop against a
# rate-limited API. Overridable only so the test suite can hit the cap
# without generating thousands of fixture pages - no supported reason to
# change it otherwise.
MAX_PAGES="${MERGE_GATE_MAX_PAGES:-1000}"

fetch_restrictions() { # <ws> <repo> -> $WORK/values.json (a JSON array)
  local ws="$1" repo="$2"
  local path="repositories/$ws/$repo/branch-restrictions?pagelen=100"
  local first=1 next pages=0 seen_rc
  : > "$WORK/pages.jsonl" || die "could not start the page list."
  : > "$WORK/pages-seen.txt" || die "could not start the pagination log."
  HAD_NEXT=0
  while : ; do
    pages=$((pages + 1))
    if [ "$pages" -gt "$MAX_PAGES" ]; then
      die "pagination exceeded $MAX_PAGES page(s) fetching $path - refusing to follow 'next' further."
    fi
    seen_rc=0
    grep -qxF "$path" "$WORK/pages-seen.txt" || seen_rc=$?
    if [ "$seen_rc" -eq 0 ]; then
      die "pagination looped: $path was already fetched - the API's 'next' link is cyclic."
    elif [ "$seen_rc" -ne 1 ]; then
      die "could not check the pagination log."
    fi
    printf '%s\n' "$path" >> "$WORK/pages-seen.txt" || die "could not record the page."
    bb_call GET "$path" || die "GET $path failed - $(api_error_text)"
    printf '%s' "$BB_BODY" | jq -ces 'select(length == 1) | .[0] | select(.values | type == "array")' \
      >> "$WORK/pages.jsonl" || die "GET $path returned an empty or invalid page, or no .values array."
    if [ "$first" -eq 1 ]; then
      DECLARED_SIZE="$(printf '%s' "$BB_BODY" | jq -er '
        if has("size") then .size | numbers | select(. >= 0 and . == floor) else "" end')" \
        || die "could not read size from GET $path."
      first=0
    fi
    next="$(printf '%s' "$BB_BODY" | jq -er 'if .next == null then "" else .next | strings end')" \
      || die "could not read next from GET $path."
    [ -n "$next" ] || break
    case "$next" in
      "$API_BASE"/*) path="${next#"$API_BASE"/}" ;;
      *) die "pagination 'next' is not under $API_BASE: $next" ;;
    esac
    HAD_NEXT=1
  done
  jq -es --argjson pages "$pages" 'select(length == $pages) | [.[] | .values[]]' \
    "$WORK/pages.jsonl" > "$WORK/values.json" \
    || die "could not assemble the paginated response."
}

expected_count() { # what the export must hold for it to be complete
  if [ -n "$DECLARED_SIZE" ]; then
    printf '%s' "$DECLARED_SIZE"
    return 0
  fi
  # No `size`. With no `next` either, the single page is the whole collection.
  # With a `next`, we have nothing to check a multi-page export against, and an
  # unverifiable export is a failed export.
  if [ "$HAD_NEXT" -eq 1 ]; then
    return 1
  fi
  jq -e 'arrays | length' "$WORK/values.json"
}

resolve_branch() { # <ws> <repo> -> the repo's main branch name
  bb_call GET "repositories/$1/$2" || die "GET repositories/$1/$2 failed - $(api_error_text)"
  local name
  name="$(printf '%s' "$BB_BODY" | jq -er '.mainbranch.name | strings')" \
    || die "could not read .mainbranch.name - pass --branch explicitly."
  [ -n "$name" ] || die "the repo has no .mainbranch.name - pass --branch explicitly."
  printf '%s' "$name"
}

# Optional fields may be null. Emit an explicit empty string for those so
# jq -e still distinguishes them from a failed read or no input at all.
read_field() { # <object> <field>
  printf '%s' "$1" | jq -er --arg field "$2" '
    .[$field] |
    if $field == "id" then numbers | select(. >= 0 and . == floor)
    elif . == null then ""
    elif $field == "value" then numbers | select(. == floor)
    else strings | select(test("[[:cntrl:]]") | not)
    end'
}

# ------------------------------------------------------------------ export --

build_export_doc() { # the whole document, as text, before anything is opened
  local ts
  ts="$(date -u +%Y-%m-%dT%H:%M:%SZ)" || return 1
  jq -n \
    --arg ws "$WS" --arg repo "$REPO" \
    --arg ts "$ts" \
    --arg size "${DECLARED_SIZE:-}" \
    --slurpfile v "$WORK/values.json" \
    '{tool: "merge_gate.sh", format: 1, exported_at: $ts,
      workspace: $ws, repository: $repo,
      endpoint: "branch-restrictions",
      note: "Unfiltered: every kind, both branch_match_kind schemes. Ids are recorded for reference only; a restore POSTs fresh objects.",
      api_size: (if $size == "" then null else ($size|tonumber) end),
      count: ($v[0] | length),
      values: $v[0]}'
}

write_validated_export() { # <destination> <expected count>
  local dest="$1" expected="$2" doc tmp actual
  # Compute the full text first. A write whose argument expression raises must
  # never have truncated the destination already.
  doc="$(build_export_doc)" || { echo "ERROR: could not build the export document - nothing written." >&2; return 1; }
  [ -n "$doc" ] || { echo "ERROR: the export document came out empty - nothing written." >&2; return 1; }
  tmp="$WORK/export.json"
  printf '%s\n' "$doc" > "$tmp" || { echo "ERROR: could not write the temporary export." >&2; return 1; }
  # Re-read what actually landed on disk, not what we think we wrote.
  jq -e . "$tmp" >/dev/null 2>&1 || { echo "ERROR: the export did not re-read as JSON." >&2; return 1; }
  actual="$(jq -e '.values | arrays | length' "$tmp")" \
    || { echo "ERROR: could not count the exported restrictions." >&2; return 1; }
  if [ "$actual" != "$expected" ]; then
    echo "ERROR: the export holds $actual restriction(s) but the API reported $expected." >&2
    echo "       Refusing to continue: nothing was written and nothing was deleted." >&2
    return 1
  fi
  mv "$tmp" "$dest" || { echo "ERROR: could not move the export into place at $dest" >&2; return 1; }
  return 0
}

cmd_export() {
  [ "$#" -eq 3 ] || usage
  WS="$1"; REPO="$2"; local out="$3"
  fetch_restrictions "$WS" "$REPO"
  local expected
  expected="$(expected_count)" || die "the API paginated but reported no 'size', so the export cannot be verified complete."
  write_validated_export "$out" "$expected" || exit "$E_FAIL"
  printf 'export: %s restriction(s) from %s/%s written to %s\n' "$expected" "$WS" "$REPO" "$out"
  printf '        unfiltered - every kind, both glob and branching_model scopes.\n'
}

# ------------------------------------------------------- scope resolution --

COVER=""      # yes | no | undetermined
COVER_WHY=""

classify_scope() { # <branch_match_kind> <pattern> <branch_type> <branch>
  local bmk="$1" pattern="$2" btype="$3" branch="$4"
  if [ "$bmk" = "glob" ] || { [ -z "$bmk" ] && [ -n "$pattern" ]; }; then
    if [ -z "$pattern" ]; then
      COVER="undetermined"; COVER_WHY="glob scope with no pattern"
      return
    fi
    # Unquoted right-hand side on purpose: this is pattern matching, not a
    # string compare. Bash's `*` also crosses `/`, so the judgement is on the
    # permissive side - every object judged covering is printed before it goes.
    # shellcheck disable=SC2053
    if [[ $branch == $pattern ]]; then
      COVER="yes"; COVER_WHY="glob pattern '$pattern' matches '$branch'"
    else
      COVER="no"; COVER_WHY="glob pattern '$pattern' does not match '$branch'"
    fi
    return
  fi
  if [ "$bmk" = "branching_model" ]; then
    if [ -z "$BRANCH_TYPES_DECLARED" ]; then
      COVER="undetermined"
      COVER_WHY="branching_model scope (branch_type '$btype'): whether it governs '$branch' depends on this repo's branching model, which this script does not read - re-run with --branch-type"
      return
    fi
    if in_list "$btype" "$BRANCH_TYPES"; then
      COVER="yes"; COVER_WHY="branch_type '$btype' declared as covering '$branch' by --branch-type"
    else
      COVER="no"; COVER_WHY="branch_type '$btype' not listed in --branch-type"
    fi
    return
  fi
  COVER="undetermined"; COVER_WHY="unrecognised branch_match_kind '$bmk'"
}

scope_label() { # <branch_match_kind> <pattern> <branch_type>
  if [ "$1" = "branching_model" ]; then
    printf "branching_model:%s" "$3"
  else
    printf "glob:'%s'" "$2"
  fi
}

# ----------------------------------------------------------------- disable --

read_live_fields() { # sets the caller's id, kind, pattern, bmk, btype and reason
  local obj="$1"
  reason=""
  id="$(read_field "$obj" id)" || reason="missing or invalid id"
  kind="$(read_field "$obj" kind)" || reason="could not read kind"
  pattern="$(read_field "$obj" pattern)" || reason="could not read pattern"
  bmk="$(read_field "$obj" branch_match_kind)" || reason="could not read branch_match_kind"
  btype="$(read_field "$obj" branch_type)" || reason="could not read branch_type"
  if [ -z "$id" ]; then
    reason="missing or invalid id"
  elif [ -z "$kind" ]; then
    reason="missing or invalid kind"
  elif [ "$bmk" = "branching_model" ] && [ -z "$btype" ]; then
    reason="branching_model scope with no branch_type"
  fi
}

cmd_disable() {
  [ "$#" -ge 2 ] || usage
  WS="$1"; REPO="$2"; shift 2
  local branch="" export_to="" dry_run=0
  BRANCH_TYPES=""; BRANCH_TYPES_DECLARED=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --branch) branch="${2:?--branch needs a value}"; shift 2 ;;
      --export-to) export_to="${2:?--export-to needs a value}"; shift 2 ;;
      --branch-type)
        BRANCH_TYPES_DECLARED=1
        BRANCH_TYPES="$(printf '%s' "${2:-}" | tr ',' ' ')" || die "could not read --branch-type."
        if [ -z "${BRANCH_TYPES//[[:space:]]/}" ]; then
          echo "ERROR: --branch-type needs a list of branch types or none." >&2
          exit "$E_USAGE"
        fi
        [ "$BRANCH_TYPES" = "none" ] && BRANCH_TYPES=""
        shift 2 ;;
      --dry-run) dry_run=1; shift ;;
      *) printf 'unknown option: %s\n' "$1" >&2; usage ;;
    esac
  done

  [ -n "$branch" ] || branch="$(resolve_branch "$WS" "$REPO")" || exit "$E_FAIL"
  [ -n "$export_to" ] || export_to="branch-restrictions-${WS}-${REPO}-$(date -u +%Y%m%dT%H%M%SZ).json" \
    || die "could not generate the backup filename."

  fetch_restrictions "$WS" "$REPO"
  local expected
  expected="$(expected_count)" || die "the API paginated but reported no 'size', so the export cannot be verified complete - nothing deleted."
  printf 'target branch: %s\n' "$branch"
  write_validated_export "$export_to" "$expected" || exit "$E_FAIL"
  printf 'backup: %s restriction(s) exported and re-verified at %s\n\n' "$expected" "$export_to"

  # Plan the whole thing before deleting anything.
  jq -c '.[]' "$WORK/values.json" > "$WORK/objects.jsonl" \
    || { echo "ERROR: could not list restrictions. Nothing was deleted." >&2; exit "$E_UNDETERMINED"; }
  : > "$WORK/plan.delete" || die "could not create the delete plan."
  local undetermined=0 unreadable=0 skipped=0 to_delete=0 obj id kind pattern bmk btype reason scope
  printf 'plan:\n'
  while IFS= read -r obj; do
    [ -n "$obj" ] || continue
    read_live_fields "$obj"
    if [ -n "$reason" ]; then
      printf "  UNDETERMINED id=%-8s %-40s %s\n" "${id:-?}" "${kind:-?}" "$reason"
      unreadable=$((unreadable + 1)); continue
    fi
    scope="$(scope_label "$bmk" "$pattern" "$btype")"

    if in_list "$kind" "$KINDS_WRITE_PROTECTION"; then
      printf "  skip   id=%-8s %-46s %-28s kind '%s' is branch write protection, not a merge check\n" \
        "$id" "$kind" "$scope" "$kind"
      skipped=$((skipped + 1)); continue
    fi
    if ! in_list "$kind" "$KINDS_MERGE_GATE"; then
      printf "  skip   id=%-8s %-46s %-28s kind '%s' is not in this script's merge-gate list (the API's kind enum is not exhaustive) - left in place\n" \
        "$id" "$kind" "$scope" "$kind"
      skipped=$((skipped + 1)); continue
    fi

    classify_scope "$bmk" "$pattern" "$btype" "$branch"
    case "$COVER" in
      yes)
        printf "  delete id=%-8s %-46s %-28s %s\n" "$id" "$kind" "$scope" "$COVER_WHY"
        printf '%s\t%s\t%s\n' "$id" "$kind" "$scope" >> "$WORK/plan.delete" \
          || die "could not write the delete plan. Nothing was deleted."
        to_delete=$((to_delete + 1)) ;;
      no)
        printf "  skip   id=%-8s %-46s %-28s %s\n" "$id" "$kind" "$scope" "$COVER_WHY"
        skipped=$((skipped + 1)) ;;
      *)
        printf "  UNDETERMINED id=%-8s %-40s %-28s %s\n" "$id" "$kind" "$scope" "$COVER_WHY"
        if [ "$bmk" = "branching_model" ]; then
          undetermined=$((undetermined + 1))
        else
          unreadable=$((unreadable + 1))
        fi ;;
    esac
  done < "$WORK/objects.jsonl"

  local plan_lines
  if ! plan_lines="$(jq -Rs 'indices("\n") | length' < "$WORK/plan.delete")" ||
     [ "$plan_lines" != "$to_delete" ] ||
     [ "$((to_delete + skipped + undetermined + unreadable))" != "$expected" ]; then
    echo "ERROR: the plan does not account for every restriction. Nothing was deleted." >&2
    exit "$E_UNDETERMINED"
  fi
  if [ "$unreadable" -gt 0 ]; then
    printf '\nERROR: could not read the id, kind or scope of %s restriction(s). Nothing was deleted.\n' "$unreadable" >&2
  fi
  if [ "$undetermined" -gt 0 ]; then
    printf '\nERROR: %s restriction(s) above could not be resolved against branch %s.\n' "$undetermined" "$branch" >&2
    printf '       Nothing was deleted. Re-run with --branch-type listing the branch types\n' >&2
    printf '       that cover this branch in your branching model, or --branch-type none if\n' >&2
    printf '       none of them do. Your branching model is visible in repo Settings.\n' >&2
    printf '       The export is at %s.\n' "$export_to" >&2
  fi
  [ "$((undetermined + unreadable))" -eq 0 ] || exit "$E_UNDETERMINED"

  if [ "$dry_run" -eq 1 ]; then
    printf '\ndry run: would delete %s restriction(s), skip %s. Nothing was deleted.\n' "$to_delete" "$skipped"
    return 0
  fi

  printf '\n'
  local deleted=0 failed=0
  while IFS=$'\t' read -r id kind scope; do
    [ -n "$id" ] || continue
    if bb_call DELETE "repositories/$WS/$REPO/branch-restrictions/$id"; then
      printf '  deleted id=%-8s %-46s %s\n' "$id" "$kind" "$scope"
      deleted=$((deleted + 1))
    else
      printf '  FAILED  id=%-8s %-46s %s - %s\n' "$id" "$kind" "$scope" "$(api_error_text)" >&2
      failed=$((failed + 1))
    fi
  done < "$WORK/plan.delete"
  [ "$((deleted + failed))" -eq "$to_delete" ] || die "could not read the whole delete plan."

  printf '\ndisable: removed %s branch restriction(s) of the merge-gate kinds this script\n' "$deleted"
  printf '         manages, covering branch %s in %s/%s. Skipped %s; failed %s.\n' "$branch" "$WS" "$REPO" "$skipped" "$failed"
  printf '         Restore with: %s enable %s %s --from-export %s\n' "$(basename "$0")" "$WS" "$REPO" "$export_to"
  [ "$failed" -eq 0 ] || exit "$E_WRITE"
}

# ------------------------------------------------------------------ enable --

validate_live_list() {
  local expected actual checked=0 unreadable=0 obj id kind pattern bmk btype reason value
  if ! expected="$(expected_count)"; then
    if [ "$HAD_NEXT" -eq 1 ]; then
      die "the API paginated but reported no 'size' - nothing was written."
    fi
    die "could not count the live restrictions - nothing was written."
  fi
  actual="$(jq -e 'arrays | length' "$WORK/values.json")" \
    || die "could not count the live restrictions - nothing was written."
  [ "$actual" = "$expected" ] \
    || die "the live list holds $actual restriction(s) but the API reported $expected - nothing was written."

  jq -c '.[]' "$WORK/values.json" > "$WORK/objects.jsonl" \
    || die "could not list live restrictions - nothing was written."
  while IFS= read -r obj; do
    [ -n "$obj" ] || continue
    checked=$((checked + 1))
    read_live_fields "$obj"
    if [ -z "$reason" ]; then
      case "$bmk" in
        glob|"") [ -n "$pattern" ] || reason="glob scope with no pattern" ;;
        branching_model) ;;
        *) reason="unrecognised branch_match_kind '$bmk'" ;;
      esac
    fi
    if [ -z "$reason" ] && in_list "$kind" "$KINDS_WITH_VALUE"; then
      if ! value="$(read_field "$obj" value)" || [ -z "$value" ]; then
        reason="missing or invalid integer value"
      fi
    fi
    if [ -n "$reason" ]; then
      printf "  UNDETERMINED id=%-8s %-40s %s\n" "${id:-?}" "${kind:-?}" "$reason" >&2
      unreadable=$((unreadable + 1))
    fi
  done < "$WORK/objects.jsonl"
  if [ "$checked" != "$expected" ] || [ "$unreadable" -gt 0 ]; then
    echo "ERROR: checked $checked of $expected live restriction(s), $unreadable unreadable. Nothing was written." >&2
    exit "$E_UNDETERMINED"
  fi
}

find_existing() { # <desired obj> -> the matching live object, or JSON null
  jq -c --argjson d "$1" '
    def match_kind: if .branch_match_kind == null or .branch_match_kind == "" then "glob" else .branch_match_kind end;
    arrays | map(select(
      .kind == $d.kind
      and (match_kind == ($d | match_kind))
      and (if match_kind == "branching_model"
           then (.branch_type // null) == ($d.branch_type // null)
           else (.pattern // null) == ($d.pattern // null) end)
    )) | .[0]' "$WORK/values.json"
}

post_body() { # <desired obj> -> the POST payload, built from scratch, never an id
  printf '%s' "$1" | jq -c '
    {kind: .kind}
    + (if .value == null then {} else {value: .value} end)
    + (if (.branch_match_kind // "glob") == "branching_model"
       then {branch_match_kind: "branching_model", branch_type: .branch_type}
       else {branch_match_kind: "glob", pattern: .pattern} end)
    + (if .users == null then {} else {users: .users} end)
    + (if .groups == null then {} else {groups: .groups} end)'
}

cmd_enable() {
  [ "$#" -ge 2 ] || usage
  WS="$1"; REPO="$2"; shift 2
  local branch="" from_export=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --branch) branch="${2:?--branch needs a value}"; shift 2 ;;
      --from-export) from_export="${2:?--from-export needs a value}"; shift 2 ;;
      *) printf 'unknown option: %s\n' "$1" >&2; usage ;;
    esac
  done

  # Build the desired set.
  local desired="$WORK/desired.json" desired_count
  if [ -n "$from_export" ]; then
    [ -f "$from_export" ] || die "no such export file: $from_export"
    jq -e . "$from_export" >/dev/null 2>&1 || die "$from_export is not valid JSON."
    # A missing .values key is a malformed/foreign export, not an empty one. An
    # unknown must never collapse into the safe-looking "0 restored, rc 0".
    jq -se 'length == 1 and (.[0].values | type == "array")' "$from_export" >/dev/null 2>&1 \
      || die "$from_export has no top-level .values array - refusing to silently restore nothing."
    local exp_ws exp_repo
    exp_ws="$(jq -er 'if .workspace == null then "" else .workspace | strings end' "$from_export")" \
      || die "could not read workspace from $from_export."
    exp_repo="$(jq -er 'if .repository == null then "" else .repository | strings end' "$from_export")" \
      || die "could not read repository from $from_export."
    if [ -n "$exp_ws" ] && [ -n "$exp_repo" ] && { [ "$exp_ws" != "$WS" ] || [ "$exp_repo" != "$REPO" ]; }; then
      printf 'WARNING: %s was exported from %s/%s, not the target %s/%s - proceeding anyway.\n' \
        "$from_export" "$exp_ws" "$exp_repo" "$WS" "$REPO" >&2
    fi
    # Ids are not stable across delete/recreate, so they are dropped here rather
    # than trusted: a restore POSTs fresh objects. users/groups are carried
    # through as-is - they cannot be reconstructed from kind/scope alone.
    jq -c '[.values[] | if type == "object" then
      {kind, value, branch_match_kind, pattern, branch_type, users, groups} else null end]' \
      "$from_export" > "$desired" || die "could not read .values[] from $from_export"
    if [ -n "$branch" ]; then
      printf 'note: --branch is ignored with --from-export - each exported object carries its own scope.\n'
    fi
    desired_count="$(jq -e '.values | length' "$from_export")" \
      || die "could not count .values in $from_export."
    printf 'restoring %s object(s) from %s\n\n' "$desired_count" "$from_export"
  else
    [ -n "$branch" ] || branch="$(resolve_branch "$WS" "$REPO")" || exit "$E_FAIL"
    printf '%s' "$PRESET" | jq -c --arg b "$branch" \
      '[.[] | {kind, value: (.value // null), branch_match_kind: "glob", pattern: $b, branch_type: null}]' \
      > "$desired" || die "could not build the preset."
    desired_count="$(jq -e 'length' "$desired")" || die "could not count the preset entries."
    printf 'applying the preset to glob %s in %s/%s\n\n' "'$branch'" "$WS" "$REPO"
  fi

  # Read the entire list before writing. A process substitution hides jq's
  # status, and read alone cannot distinguish a short read from EOF.
  jq -c '.[]' "$desired" > "$WORK/desired.jsonl" || die "could not list the desired entries."
  local -a entries
  local listed=0 i obj
  while IFS= read -r obj; do
    [ -n "$obj" ] || die "empty entry in the desired list."
    entries[listed]="$obj"
    listed=$((listed + 1))
  done < "$WORK/desired.jsonl"
  [ "$listed" = "$desired_count" ] || die "read $listed desired entries, expected $desired_count."

  # What is already there, so a re-run does not POST duplicates.
  fetch_restrictions "$WS" "$REPO"
  validate_live_list

  local applied=0 present=0 noplan=0 failed=0 kind value existing body
  local label scope bmk pat btype live_value live_id
  for ((i = 0; i < listed; i++)); do
    obj="${entries[i]}"
    if ! kind="$(read_field "$obj" kind)" ||
       ! value="$(read_field "$obj" value)" ||
       ! bmk="$(read_field "$obj" branch_match_kind)" ||
       ! pat="$(read_field "$obj" pattern)" ||
       ! btype="$(read_field "$obj" branch_type)"; then
      printf '  %-28s could not read kind, value or scope of desired entry %s\n' "failed" "$((i + 1))" >&2
      failed=$((failed + 1)); continue
    fi
    bmk="${bmk:-glob}"
    scope="$(scope_label "$bmk" "$pat" "$btype")"
    label="$kind$([ -n "$value" ] && printf ' (value %s)' "$value") on $scope"

    if [ -z "$kind" ]; then
      printf '  %-28s %s\n' "failed" "an entry in the desired set has no kind" >&2
      failed=$((failed + 1)); continue
    fi
    # An incomplete desired object must not be matched against a live one or
    # POSTed as-is. A null pattern would match any other null-pattern object and
    # a null value would silently leave whatever integer is already set.
    if [ "$bmk" = "branching_model" ]; then
      if [ -z "$btype" ]; then
        printf '  %-28s %s - branching_model scope with no branch_type\n' "failed" "$label" >&2
        failed=$((failed + 1)); continue
      fi
    elif [ -z "$pat" ]; then
      printf '  %-28s %s - glob scope with no pattern\n' "failed" "$label" >&2
      failed=$((failed + 1)); continue
    fi
    if in_list "$kind" "$KINDS_WITH_VALUE" && [ -z "$value" ]; then
      printf '  %-28s %s - this kind carries an integer value and the desired set has none, so there is nothing to restore it to\n' \
        "failed" "$label" >&2
      failed=$((failed + 1)); continue
    fi

    if ! existing="$(find_existing "$obj")" || [ -z "$existing" ]; then
      printf '  %-28s %s - could not look up the live restriction\n' "failed" "$label" >&2
      failed=$((failed + 1)); continue
    fi
    if [ "$existing" != "null" ]; then
      if ! live_id="$(read_field "$existing" id)" || [ -z "$live_id" ] ||
         ! live_value="$(read_field "$existing" value)"; then
        printf '  %-28s %s - could not read live id or value\n' "failed" "$label" >&2
        failed=$((failed + 1)); continue
      fi
      if in_list "$kind" "$KINDS_WITH_VALUE" && [ -n "$value" ] && [ "$live_value" != "$value" ]; then
        # The one sanctioned use of PUT: change `value` on an existing object.
        if bb_call PUT "repositories/$WS/$REPO/branch-restrictions/$live_id" "{\"value\":$value}"; then
          printf '  %-28s %s (was %s)\n' "applied" "$label" "${live_value:-unset}"
          applied=$((applied + 1))
        elif plan_limited "$BB_STATUS" "$BB_BODY"; then
          printf '  %-28s %s - %s\n' "not-available-on-this-plan" "$label" "$(api_error_text)"
          noplan=$((noplan + 1))
        else
          printf '  %-28s %s - %s\n' "failed" "$label" "$(api_error_text)" >&2
          failed=$((failed + 1))
        fi
        continue
      fi
      printf '  %-28s %s\n' "already-present" "$label"
      present=$((present + 1))
      continue
    fi

    if ! body="$(post_body "$obj")" || [ -z "$body" ]; then
      printf '  %-28s %s - could not build a POST body\n' "failed" "$label" >&2
      failed=$((failed + 1)); continue
    fi
    if bb_call POST "repositories/$WS/$REPO/branch-restrictions" "$body"; then
      printf '  %-28s %s\n' "applied" "$label"
      applied=$((applied + 1))
    elif plan_limited "$BB_STATUS" "$BB_BODY"; then
      printf '  %-28s %s - %s\n' "not-available-on-this-plan" "$label" "$(api_error_text)"
      noplan=$((noplan + 1))
    else
      printf '  %-28s %s - %s\n' "failed" "$label" "$(api_error_text)" >&2
      failed=$((failed + 1))
    fi
  done

  printf '\nenable: applied %s, already-present %s, not-available-on-this-plan %s, failed %s\n' \
    "$applied" "$present" "$noplan" "$failed"
  if [ "$noplan" -gt 0 ]; then
    printf '        not-available-on-this-plan means the API refused the write as a plan\n'
    printf '        limitation, not that the setting is on. Premium-only kinds: %s\n' "$KINDS_PREMIUM_ONLY"
  fi
  if [ -z "$from_export" ]; then
    printf '        Preset only creates the four kinds listed in references/api.md; every\n'
    printf '        other check stays as it was, require_all_comments_resolved included.\n'
  fi
  [ "$failed" -eq 0 ] || exit "$E_WRITE"
}

# -------------------------------------------------------------------- main --

WS=""; REPO=""
BRANCH_TYPES=""; BRANCH_TYPES_DECLARED=""

[ "$#" -ge 1 ] || usage
SUB="$1"; shift
case "$SUB" in
  export)  cmd_export "$@" ;;
  disable) cmd_disable "$@" ;;
  enable)  cmd_enable "$@" ;;
  -h|--help|help) usage ;;
  *) printf 'unknown subcommand: %s\n' "$SUB" >&2; usage ;;
esac
