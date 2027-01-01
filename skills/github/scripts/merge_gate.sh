#!/usr/bin/env bash
# merge_gate.sh - export, remove and restore the branch protection that makes up
# a GitHub repository's merge gate.
#
# Usage:
#   merge_gate.sh status  <owner> <repo> [--branch NAME]
#   merge_gate.sh export  <owner> <repo> <outfile> [--branch NAME]
#   merge_gate.sh disable <owner> <repo> [--branch NAME] [--export-to FILE]
#                                        [--allow-inherited] [--dry-run]
#   merge_gate.sh enable  <owner> <repo> --from-export FILE
#
# GitHub gates a branch through TWO independent surfaces, and a repo may carry
# both at once:
#   classic   GET|PUT|DELETE repos/{o}/{r}/branches/{b}/protection
#   rulesets  GET|POST       repos/{o}/{r}/rulesets
#             GET|DELETE     repos/{o}/{r}/rulesets/{id}
# Every read here covers both. Neither surface is ever assumed empty because the
# other answered: "could not read" is its own outcome and stops the run.
#
# There is no preset. `enable` restores from an export or does nothing at all -
# a bare re-enable would silently drop whatever the export held.
#
# export and disable (including --dry-run) refuse an existing destination
# before any request. Keep the original backup and retry with a new path.
# Publishing requires link and a filesystem supporting hard links. A file
# that appears during the reads blocks publication and every DELETE.
#
# Transport is the `gh` CLI, which owns auth. Set GH_CMD to point at something
# else (the test suite points it at a fixture stub, so no credentials and no
# network are involved). Auth is deliberately NOT re-checked here - `gh` does it.
#
# Requires: jq, gh. Needs admin on the repository for every call below; there is
# no read-only scope for branch protection.
set -uo pipefail

API_BASE="${GITHUB_API_BASE:-https://api.github.com}"

# Exit codes: 1 API/IO failure, 2 usage, 3 undetermined (nothing deleted),
# 4 one or more writes failed.
E_FAIL=1
E_USAGE=2
E_UNDETERMINED=3
E_WRITE=4

GH="${GH_CMD:-gh}"

# A cap on how many 'next' links a paginated read will follow. An endless Link
# chain must not turn one export into an unbounded loop against a rate-limited
# API. Overridable only so the test suite can hit the cap without generating
# thousands of fixture pages - no supported reason to change it otherwise.
MAX_PAGES="${MERGE_GATE_MAX_PAGES:-1000}"

usage() {
  sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
  exit "$E_USAGE"
}

die() { printf 'ERROR: %s\n' "$*" >&2; exit "$E_FAIL"; }

command -v jq >/dev/null 2>&1 || die "jq is required but not on PATH."

WORK="$(mktemp -d)" || die "could not create a temp directory."
trap 'rm -rf "$WORK"' EXIT

# Every `read` loop below strips a trailing CR, and it is load-bearing: jq's
# Windows build writes CRLF. `$(...)` hides that - bash strips the whole
# trailing newline - but `read` does not, so a loop fed by jq gets values with
# a trailing CR. That turns `refs/heads/main` into something no pattern matches
# and `11` into the path segment `11<CR>`, and both failures present as scope
# logic being wrong rather than as line endings.

# ---------------------------------------------------------------- transport --

GH_STATUS=""
GH_BODY=""
GH_LINK=""
GH_ERR=""

parse_response() { # <file holding `gh api -i` output> -> GH_STATUS, GH_BODY, GH_LINK
  local file="$1" line stripped state="head" body="" status="" link=""
  local status_line='^HTTP/[0-9]+(\.[0-9]+)?[[:space:]]+([0-9]{3})([[:space:]]|$)'
  while IFS= read -r line || [ -n "$line" ]; do
    stripped="${line%$'\r'}"
    # A redirect chain prints header block, blank, header block, blank, body.
    # Re-entering the header state is only legal while nothing but whitespace
    # has been collected as body, so an `HTTP/...` line inside a JSON payload
    # cannot be mistaken for a new response.
    if [ "$state" = "body" ] && [ -z "${body//[$' \t\n\r']/}" ]; then
      case "$stripped" in HTTP/[0-9]*) state="head"; link="" ;; esac
    fi
    if [ "$state" = "head" ]; then
      case "$stripped" in
        HTTP/[0-9]*)
          status=""
          if [[ $stripped =~ $status_line ]]; then status="${BASH_REMATCH[2]}"; fi ;;
        [Ll][Ii][Nn][Kk]:*)
          link="$link,${stripped#*:}" ;;
      esac
      [ -n "$stripped" ] || state="body"
      continue
    fi
    body="$body$line"$'\n'
  done < "$file"
  GH_STATUS="$status"
  GH_LINK="$link"
  GH_BODY="$body"
}

gh_call() { # METHOD path [json-body] -> GH_STATUS, GH_BODY, GH_LINK; rc 0 on 2xx
  local method="$1" path="$2" body="${3:-}" rc=0
  local out="$WORK/gh.out" err="$WORK/gh.err"
  : > "$out"; : > "$err"
  # `gh api -i` is what makes the status code readable. Without it a 404 meaning
  # "not protected" and a 404 meaning "you cannot see this repo" are the same
  # non-zero exit, and the second would be read as the first.
  if [ -n "$body" ]; then
    printf '%s' "$body" | "$GH" api -i -X "$method" \
      -H "Accept: application/vnd.github+json" \
      -H "X-GitHub-Api-Version: 2022-11-28" \
      --input - "$path" >"$out" 2>"$err" || rc=$?
  else
    "$GH" api -i -X "$method" \
      -H "Accept: application/vnd.github+json" \
      -H "X-GitHub-Api-Version: 2022-11-28" \
      "$path" >"$out" 2>"$err" || rc=$?
  fi
  GH_ERR="$(cat "$err")"
  parse_response "$out"
  GH_STATUS="${GH_STATUS:-unknown}"
  [ "$rc" -eq 0 ] || return 1
  case "$GH_STATUS" in 2[0-9][0-9]) return 0 ;; *) return 1 ;; esac
}

api_error_text() { # one-line, verbatim-as-possible account of the last failure
  local msg
  msg="$(printf '%s' "$GH_BODY" | jq -r '.message // empty' 2>/dev/null)" || msg=""
  if [ -z "${msg// /}" ]; then
    msg="$(printf '%s' "$GH_BODY" | tr '\n' ' ' | cut -c1-300)"
  fi
  [ -n "${msg// /}" ] || msg="$(printf '%s' "$GH_ERR" | tr '\n' ' ' | cut -c1-300)"
  [ -n "${msg// /}" ] || msg="(no message)"
  printf 'HTTP %s: %s' "$GH_STATUS" "$msg"
}

next_link() { # -> the Link header's rel="next" URL, or empty
  printf '%s' "$GH_LINK" | tr ',' '\n' \
    | sed -n 's|.*<\([^>]*\)>[[:space:]]*;[[:space:]]*rel="next".*|\1|p'
}

# ------------------------------------------------------------------- reads --

DEFAULT_BRANCH=""

# A scalar used as a path, label or lookup key must survive a shell read intact.
read_field() { # <object> <field>
  printf '%s' "$1" | jq -er --arg field "$2" '
    .[$field] |
    if $field == "id" then numbers | select(. > 0 and . == floor)
    else strings | select(length > 0 and (test("[[:cntrl:]]") | not))
    end'
}

resolve_default_branch() { # <owner> <repo>
  local why=""
  if gh_call GET "repos/$1/$2"; then
    DEFAULT_BRANCH="$(printf '%s' "$GH_BODY" | jq -ers '
      select(length == 1) | .[0].default_branch | strings |
      select(length > 0 and (test("[[:cntrl:]]") | not))')" \
      || why="the repo response has no readable .default_branch"
  else
    why="$(api_error_text)"
  fi
  if [ -n "$why" ]; then
    die "could not resolve the default branch ($why). Even if you pass --branch explicitly, ~DEFAULT_BRANCH needs this read."
  fi
  [ -n "$BRANCH" ] || BRANCH="$DEFAULT_BRANCH"
}

# Keep the GET shapes and the fields used to build the PUT in step.
TOGGLES='def toggles: ["required_linear_history", "allow_force_pushes", "allow_deletions",
  "block_creations", "required_conversation_resolution", "lock_branch", "allow_fork_syncing"];'

# The variables in the single-quoted definitions belong to jq.
# shellcheck disable=SC2016
CLASSIC_VALIDATOR="$TOGGLES"'
  def check(ok; $field): if ok then . else error("invalid or missing \($field)") end;
  def integer: type == "number" and . == floor;
  def nonempty: type == "string" and length > 0;
  def toggle: type == "object" and (.enabled | type == "boolean");
  def actors($key):
    def members($id): type == "array" and all(.[]; type == "object" and (.[$id] | nonempty));
    if .[$key] == null then . else
      check(.[$key] | type == "object"; $key) |
      check(.[$key].users | members("login"); "\($key).users[].login") |
      check(.[$key].teams | members("slug"); "\($key).teams[].slug") |
      check(.[$key] | (has("apps") | not) or (.apps | members("slug")); "\($key).apps[].slug")
    end;
  def validate_classic:
    check(type == "object"; "protection object") |
    check(.enforce_admins | toggle; "enforce_admins.enabled (expected boolean)") |
    reduce toggles[] as $k (.; check(.[$k] == null or (.[$k] | toggle); "\($k).enabled")) |
    if .required_status_checks != null then
      .required_status_checks |= (
        check(type == "object"; "required_status_checks") |
        check(.strict | type == "boolean"; "required_status_checks.strict") |
        check(.checks != null or .contexts != null; "required_status_checks.checks or contexts") |
        check(.checks == null or (.checks | type == "array" and all(.[];
          type == "object" and (.context | nonempty) and (.app_id == null or (.app_id | integer))));
          "required_status_checks.checks (context or app_id)") |
        check(.contexts == null or (.contexts | type == "array" and all(.[]; type == "string"));
          "required_status_checks.contexts"))
    else . end |
    if .required_pull_request_reviews != null then
      .required_pull_request_reviews |= (
        check(type == "object"; "required_pull_request_reviews") |
        check(.dismiss_stale_reviews | type == "boolean"; "dismiss_stale_reviews") |
        check(.require_code_owner_reviews | type == "boolean"; "require_code_owner_reviews") |
        check(.required_approving_review_count | integer and . >= 0; "required_approving_review_count") |
        check((has("require_last_push_approval") | not) or (.require_last_push_approval | type == "boolean");
          "require_last_push_approval") |
        actors("dismissal_restrictions") | actors("bypass_pull_request_allowances"))
    else . end |
    actors("restrictions");'

# classic: one of present | absent | unreadable, and never inferred.
CLASSIC_STATE=""
CLASSIC_WHY=""

read_classic() { # <owner> <repo> <branch> -> $WORK/classic.json, CLASSIC_STATE
  local owner="$1" repo="$2" branch="$3" protection
  printf 'null' > "$WORK/classic.json"
  printf 'null' > "$WORK/signatures.json"
  if gh_call GET "repos/$owner/$repo/branches/$branch/protection"; then
    protection="$(printf '%s' "$GH_BODY" | jq -ces "$CLASSIC_VALIDATOR"'
      check(length == 1; "one JSON protection document") | .[0] | validate_classic' 2>"$WORK/classic.err")" || {
      CLASSIC_STATE="unreadable"
      CLASSIC_WHY="the 200 response to the classic protection read is not a recognisable protection document: $(<"$WORK/classic.err")"
      return
    }
    printf '%s\n' "$protection" > "$WORK/classic.json" || die "could not record classic protection."
    CLASSIC_STATE="present"
    CLASSIC_WHY="classic branch protection is configured on '$branch'"
    return
  fi
  # This is the whole reason the status code is parsed. `cli/cli`'s trunk IS
  # protected, and reading it without admin answers 404 "Not Found" - the same
  # status as an unprotected branch, with a different message. Only the exact
  # "Branch not protected" body means there is nothing there.
  if [ "$GH_STATUS" = "404" ] && printf '%s' "$GH_BODY" |
       jq -es 'length == 1 and .[0].message == "Branch not protected"' >/dev/null 2>&1; then
    CLASSIC_STATE="absent"
    CLASSIC_WHY="the API answered 404 'Branch not protected'"
    return
  fi
  CLASSIC_STATE="unreadable"
  CLASSIC_WHY="$(api_error_text)"
}

SIG_STATE=""
SIG_DETAIL=""

read_signatures() { # <owner> <repo>; only meaningful when classic is present
  # "Require signed commits" is not part of the protection document - it has its
  # own endpoint, DELETE .../protection takes it down with everything else, and
  # PUT .../protection does not put it back. A failed read here is recorded as
  # unreadable rather than as `false`, which would restore a weaker gate than
  # the one that was removed while reporting a clean run.
  if gh_call GET "repos/$1/$2/branches/$3/protection/required_signatures"; then
    if SIG_DETAIL="$(printf '%s' "$GH_BODY" | jq -ers '
        select(length == 1) | .[0].enabled | booleans | tostring' 2>/dev/null)"; then
      SIG_STATE="read"
      printf '{"state":"read","enabled":%s,"detail":""}' "$SIG_DETAIL" > "$WORK/signatures.json" \
        || die "could not record required_signatures."
      return
    fi
    SIG_DETAIL="required_signatures must contain a boolean .enabled"
  else
    SIG_DETAIL="$(api_error_text)"
  fi
  SIG_STATE="unreadable"
  jq -nc --arg d "$SIG_DETAIL" '{state: "unreadable", enabled: null, detail: $d}' \
    > "$WORK/signatures.json" || die "could not record unreadable signatures."
}

# rulesets: read | unreadable. A ruleset whose detail could not be fetched is
# recorded by id rather than dropped.
RULESETS_STATE=""
RULESETS_WHY=""
RULESETS_DECLARED=0
RULESETS_UNREAD=0

read_ruleset_list() { # <first URL> -> ruleset-list.json, RULESETS_DECLARED
  local url="$1" pages=0 next
  RULESETS_WHY="could not prepare the ruleset list"
  : > "$WORK/pages-seen.txt" || return 1
  : > "$WORK/list.jsonl" || return 1
  RULESETS_DECLARED=0

  while : ; do
    pages=$((pages + 1))
    if [ "$pages" -gt "$MAX_PAGES" ]; then
      RULESETS_WHY="pagination exceeded $MAX_PAGES page(s) - refusing to follow 'next' further."
      return 1
    fi
    if grep -qxF -- "$url" "$WORK/pages-seen.txt" 2>/dev/null; then
      RULESETS_WHY="pagination looped: $url was already fetched - the API's Link 'next' is cyclic."
      return 1
    elif [ "$?" -ne 1 ]; then
      RULESETS_WHY="could not check the pagination history"
      return 1
    fi
    printf '%s\n' "$url" >> "$WORK/pages-seen.txt" || return 1
    if ! gh_call GET "$url"; then
      RULESETS_WHY="GET $url failed - $(api_error_text)"
      return 1
    fi
    if ! printf '%s' "$GH_BODY" | jq -ces '
        select(length == 1) | .[0] | arrays |
        select(all(.[]; .id | type == "number" and . > 0 and . == floor))' \
        >> "$WORK/list.jsonl" 2>/dev/null; then
      RULESETS_WHY="GET $url must return one JSON array with a positive integer id on every row"
      return 1
    fi
    case "$GH_LINK" in *'rel="next"'*) ;; *) break ;; esac
    if ! next="$(next_link)" || [ -z "$next" ]; then
      RULESETS_WHY="pagination 'next' has no readable URL"
      return 1
    fi
    case "$next" in
      "$API_BASE"/?*) url="${next#"$API_BASE"/}" ;;
      *)
        RULESETS_WHY="pagination 'next' is not under $API_BASE: $next"
        return 1 ;;
    esac
  done
  if ! jq -es --argjson pages "$pages" 'select(length == $pages) | add' \
       "$WORK/list.jsonl" > "$WORK/ruleset-list.json" ||
     ! RULESETS_DECLARED="$(jq -e 'arrays | length' "$WORK/ruleset-list.json")"; then
    RULESETS_WHY="could not assemble or count the paginated ruleset list"
    return 1
  fi
}

read_rulesets() { # <owner> <repo>
  local owner="$1" repo="$2" id detail why listed=0
  RULESETS_STATE="unreadable"
  RULESETS_WHY="could not prepare the ruleset list"
  : > "$WORK/detail.jsonl" || die "$RULESETS_WHY"
  : > "$WORK/unreadable.jsonl" || die "$RULESETS_WHY"
  read_ruleset_list "repos/$owner/$repo/rulesets?includes_parents=true&per_page=100" || return

  # The list endpoint returns NO `rules` and NO `conditions` - verified against
  # repos/facebook/react/rulesets, whose rows carry only id/name/target/
  # enforcement/source. An export built from the list alone looks complete and
  # restores nothing, so every ruleset is fetched by id.
  RULESETS_WHY="could not list the ruleset ids"
  jq -r '.[].id' "$WORK/ruleset-list.json" > "$WORK/ids" || return
  while IFS= read -r id; do
    id="${id%$'\r'}"
    [ -n "$id" ] || return 1
    listed=$((listed + 1))
    if gh_call GET "repos/$owner/$repo/rulesets/$id"; then
      if detail="$(printf '%s' "$GH_BODY" | jq -ces --argjson id "$id" '
          if length != 1 or (.[0] | type) != "object" then error("expected one JSON object")
          else .[0] |
            if .id != $id then error("missing id or mismatch with requested id")
            elif (.name | type != "string" or length == 0 or test("[[:cntrl:]]")) then error("invalid .name")
            elif (.rules | type) != "array" then error("missing or invalid .rules array")
            else . end
          end' 2>"$WORK/detail.err")"; then
        printf '%s\n' "$detail" >> "$WORK/detail.jsonl" || die "could not record ruleset $id."
        continue
      fi
      why="could not verify one JSON object for ruleset $id: $(<"$WORK/detail.err")"
    else
      why="$(api_error_text)"
    fi
    jq -c --argjson i "$id" --arg s "$GH_STATUS" --arg d "$why" '
      {id: $i, name: (first(.[] | select(.id == $i) | .name) // ""), http_status: $s, detail: $d}' \
      "$WORK/ruleset-list.json" >> "$WORK/unreadable.jsonl" || die "could not record unreadable ruleset $id."
    RULESETS_UNREAD=$((RULESETS_UNREAD + 1))
    RULESETS_WHY="ruleset $id: $why"
  done < "$WORK/ids"

  if [ "$listed" != "$RULESETS_DECLARED" ]; then
    RULESETS_WHY="read $listed ruleset ids, expected $RULESETS_DECLARED"
    return 1
  fi
  if [ "$RULESETS_UNREAD" -gt 0 ]; then
    RULESETS_WHY="$RULESETS_UNREAD ruleset(s) could not be read. $RULESETS_WHY"
    return 1
  fi
  RULESETS_STATE="read"
  RULESETS_WHY="$RULESETS_DECLARED ruleset(s) read in full"
}

read_all() { # <owner> <repo> <branch>
  SIG_STATE=""
  read_classic "$1" "$2" "$3"
  [ "$CLASSIC_STATE" = "present" ] && read_signatures "$1" "$2" "$3"
  read_rulesets "$1" "$2"
}

any_surface_unreadable() {
  [ "$CLASSIC_STATE" = "unreadable" ] && return 0
  [ "$RULESETS_STATE" = "unreadable" ] && return 0
  [ "$SIG_STATE" = "unreadable" ] && return 0
  return 1
}

# ------------------------------------------------------------------ export --

build_export_doc() { # the whole document, as text, before anything is opened
  jq -n \
    --arg owner "$OWNER" --arg repo "$REPO" --arg branch "$BRANCH" \
    --arg base "$API_BASE" \
    --arg default_branch "$DEFAULT_BRANCH" \
    --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    --arg cstate "$CLASSIC_STATE" --arg cwhy "$CLASSIC_WHY" \
    --arg rstate "$RULESETS_STATE" --arg rwhy "$RULESETS_WHY" \
    --argjson declared "${RULESETS_DECLARED:-0}" \
    --slurpfile classic "$WORK/classic.json" \
    --slurpfile signatures "$WORK/signatures.json" \
    --slurpfile rulesets "$WORK/detail.jsonl" \
    --slurpfile unreadable "$WORK/unreadable.jsonl" \
    '{tool: "merge_gate.sh", format: 1, exported_at: $ts,
      host: $base, owner: $owner, repository: $repo,
      branch: $branch, default_branch: (if $default_branch == "" then null else $default_branch end),
      note: "Both gate surfaces. classic.state and rulesets.state are present/absent/read/unreadable - an unreadable surface is NOT an empty one, and enable refuses to restore from an export that holds one.",
      classic: {state: $cstate, detail: $cwhy,
                protection: $classic[0],
                required_signatures: $signatures[0]},
      rulesets: {state: $rstate, detail: $rwhy,
                 declared: $declared,
                 count: ($rulesets | length),
                 values: $rulesets,
                 unreadable: $unreadable}}'
}

require_new_destination() {
  if [ -e "$1" ] || [ -L "$1" ]; then
    die "destination '$1' already exists - keep that file and choose another --export-to path (for export, change the outfile argument)."
  fi
}

write_validated_export() ( # <destination>
  local dest="$1" doc tmp read_count unread_count
  # Compute the full text first. A write whose argument expression raises must
  # never have truncated the destination already.
  doc="$(build_export_doc)" || { echo "ERROR: could not build the export document - nothing written." >&2; return 1; }
  [ -n "$doc" ] || { echo "ERROR: the export document came out empty - nothing written." >&2; return 1; }
  # Stage on the destination filesystem. A private directory lets the file
  # itself keep the usual umask-derived permissions. Clean only our staging
  # path, never the destination, even after a short write.
  parent="$(dirname -- "$dest")" || return 1
  stage="$(mktemp -d -- "$parent/.merge-gate.XXXXXXXX")" || return 1
  trap 'rm -f -- "$stage/export.json"; rmdir -- "$stage"' EXIT
  tmp="$stage/export.json"
  printf '%s\n' "$doc" > "$tmp" || { echo "ERROR: could not write the temporary export." >&2; return 1; }
  # Re-read what actually landed on disk, not what we think we wrote.
  if ! read_count="$(jq -e '.rulesets.values | arrays | length' "$tmp")" ||
     ! unread_count="$(jq -e '.rulesets.unreadable | arrays | length' "$tmp")"; then
    echo "ERROR: could not count the exported rulesets." >&2
    return 1
  fi
  if [ "$((read_count + unread_count))" != "${RULESETS_DECLARED:-0}" ]; then
    echo "ERROR: the export accounts for $((read_count + unread_count)) ruleset(s) but the API listed ${RULESETS_DECLARED:-0}." >&2
    echo "       Refusing to continue: nothing was written and nothing was deleted." >&2
    return 1
  fi
  if ! jq -e --arg state "$CLASSIC_STATE" '.classic.state == $state and $state != ""' "$tmp" >/dev/null; then
    echo "ERROR: the export records no classic state - nothing written." >&2
    return 1
  fi
  if [ "$CLASSIC_STATE" = "present" ] &&
     ! jq -e '.classic.protection | objects | length > 0' "$tmp" >/dev/null; then
    echo "ERROR: the export says classic protection is present but holds no protection object." >&2
    echo "       Refusing to continue: nothing was written and nothing was deleted." >&2
    return 1
  fi
  # link creates exactly this name atomically or fails if anything won
  # the race, including a directory or a dangling symlink.
  if ! link -- "$tmp" "$dest"; then
    require_new_destination "$dest"
    die "could not create the export at '$dest' with a hard link."
  fi
  return 0
)

# Return the single validated document. Both commands check the file on disk.
validate_export() {
  jq -ces "$CLASSIC_VALIDATOR"'
    def clean: type == "string" and (test("[[:cntrl:]]") | not);
    def refs: type == "array" and all(.[]; clean);
    def validate_ruleset:
      check(type == "object"; "ruleset object") |
      check(.name | clean and nonempty; ".name") |
      check(.source_type == "Repository" or .source_type == "Organization" or .source_type == "Enterprise"; ".source_type") |
      check(.target == "branch" or .target == "tag" or .target == "push" or
        (.target == "repository" and .source_type != "Repository"); ".target") |
      check(.enforcement == "active" or .enforcement == "disabled" or .enforcement == "evaluate"; ".enforcement") |
      check(.rules | type == "array"; ".rules") |
      reduce (.rules | keys[]) as $i (.;
        check(.rules[$i] | type == "object" and (.type | nonempty); ".rules[\($i)].type") |
        check(.rules[$i] | (has("parameters") | not) or (.parameters | type == "object"); ".rules[\($i)].parameters")) |
      if .bypass_actors != null then
        check(.bypass_actors | type == "array"; ".bypass_actors") |
        reduce (.bypass_actors | keys[]) as $i (.;
          check(.bypass_actors[$i] | type == "object" and (.actor_type | nonempty); ".bypass_actors[\($i)].actor_type") |
          check(.bypass_actors[$i] | .actor_id == null or (.actor_id | integer); ".bypass_actors[\($i)].actor_id") |
          check(.bypass_actors[$i] | (has("bypass_mode") | not) or (.bypass_mode | nonempty); ".bypass_actors[\($i)].bypass_mode"))
      else . end |
      check(.conditions == null or (.conditions | type == "object"); ".conditions") |
      if .conditions | has("ref_name") then
        check(.conditions.ref_name | type == "object"; ".conditions.ref_name") |
        check(.conditions.ref_name.include | refs; ".conditions.ref_name.include") |
        check(.conditions.ref_name | (has("exclude") | not) or (.exclude | refs); ".conditions.ref_name.exclude")
      else
        check(.source_type != "Repository" or .target != "branch" or .enforcement != "active";
          ".conditions.ref_name.include for active branch ruleset")
      end;
    if length != 1 or (.[0] | type) != "object" then error("expected one JSON object")
    else .[0] end |
    if (.classic | type) != "object" or (.rulesets | type) != "object" or
       (.rulesets | has("values") | not) then
      error("has no .classic and .rulesets.values - refusing to silently restore nothing")
    elif .classic.state == "unreadable" or .rulesets.state == "unreadable" or
         .classic.required_signatures.state == "unreadable" then
      error("records a gate surface it could not read. Restoring from it would put back a partial gate and report success. \(.classic.detail) \(.rulesets.detail) \(.classic.required_signatures.detail)")
    elif .classic.state != "present" and .classic.state != "absent" then error("invalid .classic.state")
    elif .rulesets.state != "read" then error("invalid .rulesets.state")
    elif (.rulesets.values | type) != "array" then error("expected .rulesets.values array")
    elif (.rulesets | has("unreadable") and .unreadable != []) then error("expected empty .rulesets.unreadable array")
    elif (.rulesets | has("declared") and .declared != (.values | length)) then error(".rulesets.declared differs from values length")
    elif .classic.state == "present" and (.classic.required_signatures |
         .state != "read" or (.enabled | type) != "boolean")
      then error("expected read .classic.required_signatures with boolean enabled")
    else . end |
    check(.branch | clean and nonempty; ".branch") |
    if .classic.state == "present" then
      .classic.protection |= (try validate_classic catch error(".classic.protection: \(.)"))
    else . end |
    reduce (.rulesets.values | keys[]) as $i (.;
      .rulesets.values[$i] |= (
        (if type == "object" and (.name | clean and nonempty) then " (\(.name))" else "" end) as $label |
        try validate_ruleset catch error(".rulesets.values[\($i)]\($label): \(.)")))' "$1"
}

# ------------------------------------------------------- scope resolution --

COVER=""      # yes | no | undetermined | inherited
COVER_WHY=""

ref_matches() { # <ruleset> <include|exclude> <branch> -> yes|no|undetermined
  printf '%s' "$1" | jq -er --arg key "$2" --arg branch "$3" --arg default "$DEFAULT_BRANCH" '
    def pattern($many):
      # Only a whole **/ segment can consume zero or more directories.
      [scan("(?<=/)\\*\\*/|\\*+|[^*]") |
        if . == "**/" then "(?:[^/]+/)*"
        elif . == "*" then "[^/]*"
        elif startswith("**") then $many
        elif . == "?" then "[^/]"
        elif . as $c | ".^$+()|" | contains($c) then "\\" + .
        else . end] | "\\A" + join("") + "\\z";
    def match_ref:
      ("refs/heads/" + $branch) as $ref |
      if . == "~ALL" then true
      elif . == "~DEFAULT_BRANCH" then $branch == $default
      elif startswith("refs/tags/") then false
      elif (startswith("refs/heads/") | not) or test("[[\\]\\\\{}]") then null
      elif (test("[*?]") | not) then . == $ref
      else
        pattern("[^/]*") as $narrow | pattern(".*") as $wide |
        ($ref | test($narrow)) as $hit |
        if $hit == ($ref | test($wide)) then $hit else null end
      end;
    .conditions.ref_name | objects |
    if $key == "exclude" and (has($key) | not) then [] else .[$key] end |
    arrays | select(all(.[]; type == "string" and (test("[[:cntrl:]]") | not))) |
    map(match_ref) |
    if index(true) != null then "yes"
    elif index(null) != null then "undetermined"
    else "no" end'
}

# Read even the display fields before deciding. The id and label also go
# into the tab-separated delete plan and must never collapse into one column.
RULESET_ID=""
RULESET_LABEL=""
classify_ruleset() { # <ruleset json> <branch>
  local obj="$1" branch="$2" name target enforcement source_type include exclude
  COVER="undetermined"
  RULESET_LABEL="?"
  RULESET_ID="$(read_field "$obj" id)" || { COVER_WHY="could not read id"; return; }
  name="$(read_field "$obj" name)" || { COVER_WHY="could not read name"; return; }
  target="$(read_field "$obj" target)" || { COVER_WHY="could not read target"; return; }
  enforcement="$(read_field "$obj" enforcement)" || { COVER_WHY="could not read enforcement"; return; }
  source_type="$(read_field "$obj" source_type)" || { COVER_WHY="could not read source_type"; return; }
  RULESET_LABEL="$name [$target/$enforcement/$source_type]"

  case "$target" in
    branch) : ;;
    tag|push|repository) COVER="no"; COVER_WHY="target '$target' is not a branch gate"; return ;;
    *) COVER_WHY="unrecognised target '$target'"; return ;;
  esac
  case "$enforcement" in
    disabled) COVER="no"; COVER_WHY="enforcement is already 'disabled'"; return ;;
    evaluate) COVER="no"; COVER_WHY="enforcement 'evaluate' reports but does not block a merge"; return ;;
    active) : ;;
    *) COVER="undetermined"; COVER_WHY="unrecognised enforcement '$enforcement'"; return ;;
  esac
  include="$(ref_matches "$obj" include "$branch")" \
    || { COVER_WHY="unknown branch scope: expected conditions.ref_name.include as an array of strings"; return; }
  exclude="$(ref_matches "$obj" exclude "$branch")" \
    || { COVER_WHY="could not read conditions.ref_name.exclude as an array of strings"; return; }
  if [ "$exclude" = "undetermined" ]; then
    COVER="undetermined"
    COVER_WHY="an entry in conditions.ref_name.exclude is not a form this script can evaluate"
    return
  fi
  if [ "$exclude" = "yes" ]; then
    COVER="no"; COVER_WHY="conditions.ref_name.exclude matches '$branch'"; return
  fi

  case "$include" in
    no) COVER="no"; COVER_WHY="conditions.ref_name.include does not match '$branch'"; return ;;
    undetermined)
      COVER="undetermined"
      COVER_WHY="an entry in conditions.ref_name.include is not a form this script can evaluate"
      return ;;
  esac

  if [ "$source_type" != "Repository" ]; then
    COVER="inherited"
    COVER_WHY="source_type '$source_type' - this ruleset is owned above the repository and cannot be removed through the repo endpoint"
    return
  fi
  COVER="yes"; COVER_WHY="conditions.ref_name.include matches '$branch'"
}

# ------------------------------------------------------------------ status --

print_state() { # <branch>
  local branch="$1" obj listed=0 undetermined=0
  printf 'target branch: %s\n' "$branch"
  printf 'default branch: %s\n' "$DEFAULT_BRANCH"
  if [ "$CLASSIC_STATE" = present ] &&
     ! jq -e 'objects | length > 0' "$WORK/classic.json" >/dev/null; then
    CLASSIC_STATE=unreadable
    CLASSIC_WHY="could not read a non-empty classic protection object"
  fi
  printf '\nclassic branch protection: %s\n' "$CLASSIC_STATE"
  printf '  %s\n' "$CLASSIC_WHY"
  if [ -n "$SIG_STATE" ]; then
    printf '  required signed commits: %s (%s)\n' "$SIG_STATE" "$SIG_DETAIL"
  fi
  printf '\nrulesets: %s\n' "$RULESETS_STATE"
  printf '  %s\n' "$RULESETS_WHY"
  while IFS= read -r obj; do
    obj="${obj%$'\r'}"
    classify_ruleset "$obj" "$branch"
    printf '  %-12s id=%-10s %-52s %s\n' "$COVER" "$RULESET_ID" "$RULESET_LABEL" "$COVER_WHY"
    listed=$((listed + 1))
    if [ "$COVER" = undetermined ]; then undetermined=$((undetermined + 1)); fi
  done < "$WORK/detail.jsonl"
  while IFS= read -r obj; do
    obj="${obj%$'\r'}"
    printf '%s' "$obj" | jq -er '"  UNREADABLE   id=\(.id) \(.detail)"' || {
      echo "ERROR: could not list unreadable rulesets." >&2
      return 1
    }
    listed=$((listed + 1))
  done < "$WORK/unreadable.jsonl"
  if [ "$listed" != "$RULESETS_DECLARED" ]; then
    echo "ERROR: listed $listed rulesets, expected $RULESETS_DECLARED." >&2
    return 1
  fi
  if [ "$undetermined" -gt 0 ]; then
    echo "ERROR: $undetermined ruleset(s) have undetermined scope." >&2
    return 1
  fi
}

cmd_status() {
  [ "$#" -ge 2 ] || usage
  OWNER="$1"; REPO="$2"; shift 2
  BRANCH=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --branch) BRANCH="${2:?--branch needs a value}"; shift 2 ;;
      *) printf 'unknown option: %s\n' "$1" >&2; usage ;;
    esac
  done
  resolve_default_branch "$OWNER" "$REPO"
  read_all "$OWNER" "$REPO" "$BRANCH"
  print_state "$BRANCH" || exit "$E_UNDETERMINED"
  if any_surface_unreadable; then
    printf '\nAt least one gate surface could not be read. That is not "nothing configured".\n' >&2
    exit "$E_UNDETERMINED"
  fi
}

cmd_export() {
  [ "$#" -ge 3 ] || usage
  OWNER="$1"; REPO="$2"; local out="$3"; shift 3
  BRANCH=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --branch) BRANCH="${2:?--branch needs a value}"; shift 2 ;;
      *) printf 'unknown option: %s\n' "$1" >&2; usage ;;
    esac
  done
  require_new_destination "$out"
  resolve_default_branch "$OWNER" "$REPO"
  read_all "$OWNER" "$REPO" "$BRANCH"
  write_validated_export "$out" || exit "$E_FAIL"
  printf 'export: %s/%s branch %s written to %s\n' "$OWNER" "$REPO" "$BRANCH" "$out"
  printf '        classic: %s | rulesets: %s (%s read, %s unreadable)\n' \
    "$CLASSIC_STATE" "$RULESETS_STATE" \
    "$((RULESETS_DECLARED - RULESETS_UNREAD))" "$RULESETS_UNREAD"
  if any_surface_unreadable; then
    printf '\nWARNING: the export records a surface it could not read. enable --from-export\n' >&2
    printf '         will refuse it rather than restore a partial picture.\n' >&2
    exit "$E_UNDETERMINED"
  fi
}

# ----------------------------------------------------------------- disable --

plan_error() {
  printf 'ERROR: %s. Nothing was deleted.\n' "$1" >&2
  exit "$E_UNDETERMINED"
}

cmd_disable() {
  [ "$#" -ge 2 ] || usage
  OWNER="$1"; REPO="$2"; shift 2
  BRANCH=""
  local export_to="" dry_run=0 allow_inherited=0
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --branch) BRANCH="${2:?--branch needs a value}"; shift 2 ;;
      --export-to) export_to="${2:?--export-to needs a value}"; shift 2 ;;
      --allow-inherited) allow_inherited=1; shift ;;
      --dry-run) dry_run=1; shift ;;
      *) printf 'unknown option: %s\n' "$1" >&2; usage ;;
    esac
  done
  [ -n "$export_to" ] || export_to="merge-gate-${OWNER}-${REPO}-$(date -u +%Y%m%dT%H%M%SZ).json"
  require_new_destination "$export_to"

  # --dry-run runs NOTHING, the export included. It cannot enumerate live
  # objects, so it prints the call sequence instead of a per-object plan. That
  # is a deliberate divergence from the Bitbucket twin, whose --dry-run exports
  # first; do not "fix" it back.
  if [ "$dry_run" -eq 1 ]; then
    printf 'dry run: no request was sent and no file was written.\n\n'
    # No apostrophe in a ${x:-word} default: inside "${...}" bash still opens a
    # quote context on one, and the rest of the file parses as a string.
    printf 'would target: %s/%s branch %s\n' "$OWNER" "$REPO" "${BRANCH:-<the default branch>}"
    printf 'would write the export to: %s\n\n' "$export_to"
    printf 'would call, in order:\n'
    [ -n "$BRANCH" ] || printf '  GET    repos/%s/%s                                    (resolve .default_branch)\n' "$OWNER" "$REPO"
    printf '  GET    repos/%s/%s/branches/%s/protection\n' "$OWNER" "$REPO" "${BRANCH:-<branch>}"
    printf '  GET    repos/%s/%s/branches/%s/protection/required_signatures  (only when classic protection exists)\n' "$OWNER" "$REPO" "${BRANCH:-<branch>}"
    printf '  GET    repos/%s/%s/rulesets?includes_parents=true&per_page=100\n' "$OWNER" "$REPO"
    printf '  GET    repos/%s/%s/rulesets/{id}                      (once per listed ruleset)\n' "$OWNER" "$REPO"
    printf '  -- write the export, re-read it from disk, verify the counts --\n'
    printf '  DELETE repos/%s/%s/branches/%s/protection             (only when it exists)\n' "$OWNER" "$REPO" "${BRANCH:-<branch>}"
    printf '  DELETE repos/%s/%s/rulesets/{id}                      (once per covering repo-level ruleset)\n' "$OWNER" "$REPO"
    printf '\nNothing above ran. Re-run without --dry-run to see the per-object plan.\n'
    return 0
  fi

  resolve_default_branch "$OWNER" "$REPO"

  read_all "$OWNER" "$REPO" "$BRANCH"
  printf 'target branch: %s\n' "$BRANCH"
  write_validated_export "$export_to" || exit "$E_FAIL"
  printf 'backup: the gate state was exported and re-verified at %s\n\n' "$export_to"

  local blocked=0
  if [ "$CLASSIC_STATE" = "unreadable" ]; then
    printf '  UNREADABLE   classic branch protection - %s\n' "$CLASSIC_WHY"
    blocked=$((blocked + 1))
  fi
  if [ "$RULESETS_STATE" = "unreadable" ]; then
    printf '  UNREADABLE   rulesets - %s\n' "$RULESETS_WHY"
    blocked=$((blocked + 1))
  fi
  if [ "$SIG_STATE" = "unreadable" ]; then
    printf '  UNREADABLE   required signed commits - %s\n' "$SIG_DETAIL"
    blocked=$((blocked + 1))
  fi

  if [ "$blocked" -gt 0 ]; then
    printf '\nERROR: %s gate surface(s) above could not be read, so what is on this branch\n' "$blocked" >&2
    printf '       is not known. Nothing was deleted. An unreadable surface is not an\n' >&2
    printf '       empty one - fix the access (admin on %s/%s is required for both) and\n' "$OWNER" "$REPO" >&2
    printf '       re-run. The export at %s records exactly what could and could not be read.\n' "$export_to" >&2
    exit "$E_UNDETERMINED"
  fi

  # Plan the whole thing before deleting anything.
  : > "$WORK/plan.delete" || plan_error "could not create the delete plan"
  local skipped=0 undetermined=0 inherited=0 to_delete=0 obj id label plan_lines
  printf 'plan:\n'
  if [ "$CLASSIC_STATE" = "present" ]; then
    printf '  delete       %-63s %s\n' "classic branch protection" "$CLASSIC_WHY"
    printf 'classic\t-\tclassic branch protection\n' >> "$WORK/plan.delete" || plan_error "could not plan the classic delete"
    to_delete=$((to_delete + 1))
  elif [ "$CLASSIC_STATE" = "absent" ]; then
    printf '  skip         %-63s %s\n' "classic branch protection" "$CLASSIC_WHY"
    skipped=$((skipped + 1))
  fi
  while IFS= read -r obj; do
    obj="${obj%$'\r'}"
    [ -n "$obj" ] || continue
    classify_ruleset "$obj" "$BRANCH"
    id="$RULESET_ID"
    label="$RULESET_LABEL"
    case "$COVER" in
      yes)
        printf '  delete       id=%-10s %-52s %s\n' "$id" "$label" "$COVER_WHY"
        printf 'ruleset\t%s\t%s\n' "$id" "$label" >> "$WORK/plan.delete" \
          || plan_error "could not plan the delete for ruleset $id"
        to_delete=$((to_delete + 1)) ;;
      no)
        printf '  skip         id=%-10s %-52s %s\n' "$id" "$label" "$COVER_WHY"
        skipped=$((skipped + 1)) ;;
      inherited)
        printf '  INHERITED    id=%-10s %-52s %s\n' "$id" "$label" "$COVER_WHY"
        inherited=$((inherited + 1)) ;;
      *)
        printf '  UNDETERMINED id=%-10s %-52s %s\n' "$id" "$label" "$COVER_WHY"
        undetermined=$((undetermined + 1)) ;;
    esac
  done < "$WORK/detail.jsonl"

  [ "$((to_delete + skipped + inherited + undetermined))" = "$((1 + RULESETS_DECLARED))" ] \
    || plan_error "the plan does not account for the classic entry and every listed ruleset"
  plan_lines="$(jq -eRs 'indices("\n") | length' < "$WORK/plan.delete")" \
    || plan_error "could not count lines in plan.delete"
  [ "$plan_lines" = "$to_delete" ] || plan_error "plan.delete has $plan_lines lines for $to_delete deletes"

  if [ "$undetermined" -gt 0 ]; then
    printf '\nERROR: %s ruleset(s) above could not be resolved against branch %s.\n' "$undetermined" "$BRANCH" >&2
    printf '       Nothing was deleted. With unreadable fields or conditions, this script\n' >&2
    printf '       will not guess whether they gate this branch.\n' >&2
    exit "$E_UNDETERMINED"
  fi
  if [ "$inherited" -gt 0 ] && [ "$allow_inherited" -eq 0 ]; then
    printf '\nERROR: %s ruleset(s) above gate %s but are owned by the organization or\n' "$inherited" "$BRANCH" >&2
    printf '       enterprise, not this repository. DELETE on the repo endpoint cannot\n' >&2
    printf '       remove them, so disabling everything else would still leave the merge\n' >&2
    printf '       gate partly on while reporting success. Nothing was deleted.\n' >&2
    printf '       Turn them off where they are defined, or re-run with --allow-inherited\n' >&2
    printf '       to remove what this repo does own and accept that the rest stays.\n' >&2
    exit "$E_UNDETERMINED"
  fi

  validate_export "$export_to" >/dev/null || plan_error "the export cannot be restored"

  printf '\n'
  local deleted=0 failed=0 kind
  : > "$WORK/landed.txt"
  while IFS=$'\t' read -r kind id label; do
    [ -n "$kind" ] || continue
    local path
    if [ "$kind" = "classic" ]; then
      path="repos/$OWNER/$REPO/branches/$BRANCH/protection"
    else
      path="repos/$OWNER/$REPO/rulesets/$id"
    fi
    if gh_call DELETE "$path"; then
      printf '  deleted  %-10s %s\n' "${id#-}" "$label"
      printf '%s\t%s\t%s\n' "$kind" "$id" "$label" >> "$WORK/landed.txt"
      deleted=$((deleted + 1))
    else
      printf '  FAILED   %-10s %s - %s\n' "${id#-}" "$label" "$(api_error_text)" >&2
      failed=$((failed + 1))
    fi
  done < "$WORK/plan.delete"
  if [ "$((deleted + failed))" != "$to_delete" ]; then
    echo "ERROR: attempted $((deleted + failed)) of $to_delete planned deletes." >&2
    exit "$E_WRITE"
  fi

  printf '\ndisable: removed %s of %s planned object(s) gating %s in %s/%s.\n' \
    "$deleted" "$to_delete" "$BRANCH" "$OWNER" "$REPO"
  printf '         Skipped %s; inherited-and-left %s; failed %s.\n' "$skipped" "$inherited" "$failed"
  if [ "$failed" -gt 0 ]; then
    printf '         What actually landed:\n' >&2
    if [ -s "$WORK/landed.txt" ]; then
      while IFS=$'\t' read -r kind id label; do
        printf '           deleted %s %s (%s)\n' "$kind" "${id#-}" "$label" >&2
      done < "$WORK/landed.txt"
    else
      printf '           nothing - every planned delete failed.\n' >&2
    fi
  fi
  printf '         Restore with: %s enable %s %s --from-export %s\n' "$(basename "$0")" "$OWNER" "$REPO" "$export_to"
  if [ "$inherited" -gt 0 ] && [ "$allow_inherited" -eq 1 ]; then
    # --allow-inherited turns a refusal into a success, so the exit code alone now
    # says "done" on a branch that is still gated. A caller that checks only the
    # status - which is what an automated gate does - would read this as the gate
    # being off. The summary line above is on stdout; say it on stderr too, so a
    # run that logs only stderr still carries the caveat.
    printf 'WARNING: %s inherited ruleset(s) still gate %s in %s/%s. They are owned by\n' \
      "$inherited" "$BRANCH" "$OWNER" "$REPO" >&2
    printf '         the organization or enterprise and were left standing because\n' >&2
    printf '         --allow-inherited was passed. This run exited successfully; the\n' >&2
    printf '         merge gate is NOT fully off. Turn them off where they are defined.\n' >&2
  fi
  [ "$failed" -eq 0 ] || exit "$E_WRITE"
}

# ------------------------------------------------------------------ enable --

protection_put_body() { # <classic protection object as GET returned it>
  # The GET and PUT shapes are NOT the same document. GET returns actors as
  # objects and carries url/contexts_url keys PUT rejects; PUT wants logins and
  # slugs, and all four top-level keys present even when null. Round-tripping
  # the GET body answers 422.
  printf '%s' "$1" | jq -ce "$TOGGLES"'
    def actors:
      if . == null then null else
        {users: [.users[].login], teams: [.teams[].slug]}
        + (if has("apps") then {apps: [.apps[].slug]} else {} end)
      end;
    def opt($k): if has($k) then {($k): .[$k]} else {} end;
    def actor_list($k): if .[$k] == null then {} else {($k): (.[$k] | actors)} end;
    {
      required_status_checks: (.required_status_checks |
        if . == null then null
        elif .checks != null then {strict, checks: [.checks[] | {context} + opt("app_id")]}
        else {strict, contexts} end),
      enforce_admins: .enforce_admins.enabled,
      required_pull_request_reviews: (.required_pull_request_reviews |
        if . == null then null else
          {dismiss_stale_reviews, require_code_owner_reviews, required_approving_review_count}
          + opt("require_last_push_approval")
          + actor_list("dismissal_restrictions") + actor_list("bypass_pull_request_allowances")
        end),
      restrictions: (.restrictions | actors)
    }
    + (to_entries | map(select(.key as $k | (toggles | index($k)) != null and .value != null)
        | .value = .value.enabled) | from_entries)'
}

ruleset_post_body() { # <ruleset detail as GET returned it>
  # id, node_id, source, source_type, created_at, updated_at, _links and
  # current_user_can_bypass are server-owned. A restore POSTs a fresh object;
  # the id is not stable across delete/recreate and is never sent back.
  printf '%s' "$1" | jq -ce '
    {name, target, enforcement, rules}
    + (if .conditions == null then {} else {conditions} end)
    + (if .bypass_actors == null then {}
       else {bypass_actors: [.bypass_actors[] | {actor_type}
         + (if has("actor_id") then {actor_id} else {} end)
         + (if has("bypass_mode") then {bypass_mode} else {} end)]} end)'
}

cmd_enable() {
  [ "$#" -ge 2 ] || usage
  OWNER="$1"; REPO="$2"; shift 2
  local from_export=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --from-export) from_export="${2:?--from-export needs a value}"; shift 2 ;;
      --branch) printf 'enable takes no --branch: every exported object carries its own scope.\n' >&2; usage ;;
      *) printf 'unknown option: %s\n' "$1" >&2; usage ;;
    esac
  done

  # There is no preset. A bare re-enable would invent a gate rather than put
  # back the one that was removed, and would silently drop everything the
  # export held - which is the whole reason this script exists.
  if [ -z "$from_export" ]; then
    printf 'ERROR: enable requires --from-export FILE.\n' >&2
    printf '       This script has no preset and will not invent a merge gate: the only\n' >&2
    printf '       restore is the export that disable wrote. Nothing was changed.\n' >&2
    exit "$E_USAGE"
  fi

  # Work only from the single document that passed preflight.
  local snapshot="$WORK/restore.json"
  [ -f "$from_export" ] || die "no such export file: $from_export. Nothing was changed."
  validate_export "$from_export" > "$snapshot" || die "invalid export $from_export. Nothing was changed."

  local cstate exp_owner exp_repo exp_branch expected sigs
  if ! cstate="$(jq -er '.classic.state' "$snapshot")" ||
     ! exp_owner="$(jq -er '.owner // "" | strings' "$snapshot")" ||
     ! exp_repo="$(jq -er '.repository // "" | strings' "$snapshot")" ||
     ! exp_branch="$(jq -er '.branch | strings | select(length > 0 and (test("[[:cntrl:]]") | not))' "$snapshot")" ||
     ! expected="$(jq -e '.rulesets.values | length' "$snapshot")" ||
     ! sigs="$(jq -er '.classic.required_signatures.enabled | tostring' "$snapshot")"; then
    die "could not read export metadata, .branch or required_signatures. Nothing was changed."
  fi
  if [ -n "$exp_owner" ] && [ -n "$exp_repo" ] && { [ "$exp_owner" != "$OWNER" ] || [ "$exp_repo" != "$REPO" ]; }; then
    printf 'WARNING: %s was exported from %s/%s, not the target %s/%s - proceeding anyway.\n' \
      "$from_export" "$exp_owner" "$exp_repo" "$OWNER" "$REPO" >&2
  fi
  local -a entries
  local listed=0 i obj
  jq -c '.rulesets.values[]' "$snapshot" > "$WORK/desired.jsonl" \
    || die "could not list exported rulesets. Nothing was changed."
  while IFS= read -r obj; do
    entries[listed]="${obj%$'\r'}"
    listed=$((listed + 1))
  done < "$WORK/desired.jsonl"
  [ "$listed" = "$expected" ] || die "listed $listed of $expected exported rulesets. Nothing was changed."

  # A duplicate may be on any page. Validate inherited rows too before
  # selecting the repository-owned names for the lookup.
  read_ruleset_list "repos/$OWNER/$REPO/rulesets?per_page=100" \
    || die "could not list the repository's current rulesets - $RULESETS_WHY. Nothing was changed."
  if ! jq -r '
      def text: type == "string" and (test("[[:cntrl:]]") | not);
      .[] | if (.name | text) and (.source_type | text) then
        select(.source_type == "Repository") | .name
      else error("invalid live name or source_type") end' "$WORK/ruleset-list.json" \
      | tr -d '\r' > "$WORK/existing-names.txt"; then
    die "could not read name and source_type for current rulesets. Nothing was changed."
  fi

  printf 'restoring %s/%s branch %s from %s\n' "$OWNER" "$REPO" "$exp_branch" "$from_export"
  printf '  classic: %s | rulesets: %s recorded\n\n' "$cstate" "$expected"

  local applied=0 failed=0 nothing=0 body
  : > "$WORK/landed.txt"

  if [ "$cstate" = "present" ]; then
    local protection
    if ! protection="$(jq -ce '.classic.protection' "$snapshot")" ||
       ! body="$(protection_put_body "$protection")" || [ -z "$body" ]; then
      printf '  %-16s classic branch protection - could not build a PUT body\n' "failed" >&2
      failed=$((failed + 1))
    elif gh_call PUT "repos/$OWNER/$REPO/branches/$exp_branch/protection" "$body"; then
      printf '  %-16s classic branch protection on %s\n' "applied" "$exp_branch"
      printf 'classic protection on %s\n' "$exp_branch" >> "$WORK/landed.txt"
      applied=$((applied + 1))
      if [ "$sigs" = "true" ]; then
        if gh_call POST "repos/$OWNER/$REPO/branches/$exp_branch/protection/required_signatures"; then
          printf '  %-16s required signed commits\n' "applied"
          printf 'required signed commits on %s\n' "$exp_branch" >> "$WORK/landed.txt"
          applied=$((applied + 1))
        else
          printf '  %-16s required signed commits - %s\n' "failed" "$(api_error_text)" >&2
          failed=$((failed + 1))
        fi
      fi
    else
      printf '  %-16s classic branch protection - %s\n' "failed" "$(api_error_text)" >&2
      failed=$((failed + 1))
    fi
  else
    printf '  %-16s classic branch protection - the export recorded none, so none is created\n' "nothing-to-do"
    nothing=$((nothing + 1))
  fi

  local name source_type new_id
  for ((i = 0; i < listed; i++)); do
    obj="${entries[i]}"
    if ! name="$(read_field "$obj" name)" || ! source_type="$(read_field "$obj" source_type)"; then
      printf '  %-16s could not read name or source_type for ruleset %s\n' "failed" "$i" >&2
      failed=$((failed + 1)); continue
    fi
    if [ "$source_type" != "Repository" ]; then
      printf '  %-16s ruleset %s - owned above this repository; it was never removed here\n' "nothing-to-do" "$name"
      nothing=$((nothing + 1)); continue
    fi
    if grep -xF -- "$name" "$WORK/existing-names.txt" >/dev/null; then
      printf '  %-16s ruleset %s - a repo-level ruleset of that name is already there\n' "already-present" "$name"
      nothing=$((nothing + 1)); continue
    elif [ "$?" -ne 1 ]; then
      printf '  %-16s ruleset %s - could not look up the live name\n' "failed" "$name" >&2
      failed=$((failed + 1)); continue
    fi
    if ! body="$(ruleset_post_body "$obj")" || [ -z "$body" ]; then
      printf '  %-16s ruleset %s - could not build a POST body\n' "failed" "$name" >&2
      failed=$((failed + 1)); continue
    fi
    if gh_call POST "repos/$OWNER/$REPO/rulesets" "$body"; then
      if ! new_id="$(printf '%s' "$GH_BODY" | jq -er '.id // "?"')"; then
        printf '  %-16s ruleset %s was created but its POST response could not be read\n' "failed" "$name" >&2
        new_id="?"
        failed=$((failed + 1))
      fi
      printf '  %-16s ruleset %s (new id %s)\n' "applied" "$name" "$new_id"
      printf 'ruleset %s\n' "$name" >> "$WORK/landed.txt"
      applied=$((applied + 1))
    else
      printf '  %-16s ruleset %s - %s\n' "failed" "$name" "$(api_error_text)" >&2
      failed=$((failed + 1))
    fi
  done

  printf '\nenable: applied %s, nothing-to-do %s, failed %s\n' "$applied" "$nothing" "$failed"
  printf '        Ruleset ids are not stable across delete/recreate - every restored\n'
  printf '        ruleset is a fresh object, so anything that referenced the old id\n'
  printf '        (a required check, an audit query) has to be re-pointed.\n'
  if [ "$failed" -gt 0 ]; then
    printf '        What actually landed:\n' >&2
    if [ -s "$WORK/landed.txt" ]; then
      sed 's/^/          /' "$WORK/landed.txt" >&2
    else
      printf '          nothing - every restore failed.\n' >&2
    fi
  fi
  [ "$failed" -eq 0 ] || exit "$E_WRITE"
}

# -------------------------------------------------------------------- main --

OWNER=""; REPO=""; BRANCH=""

[ "$#" -ge 1 ] || usage
SUB="$1"; shift
case "$SUB" in
  status)  cmd_status "$@" ;;
  export)  cmd_export "$@" ;;
  disable) cmd_disable "$@" ;;
  enable)  cmd_enable "$@" ;;
  -h|--help|help) usage ;;
  *) printf 'unknown subcommand: %s\n' "$SUB" >&2; usage ;;
esac
