# Bitbucket Cloud REST API 2.0 — endpoint reference

Base URL: `https://api.bitbucket.org/2.0`
All paths below are relative to the base. `{ws}` = workspace slug, `{repo}` = repo slug.
Pagination: responses with lists have `values[]`, `next`, `pagelen` (often 10 by default; `?pagelen=100`
where the endpoint allows it). `size` is the total, when present.
Official docs: https://developer.atlassian.com/cloud/bitbucket/rest/

## Identity / sanity check
- `GET user` — current authenticated user (good auth smoke test); scope `read:user:bitbucket`
- `GET user/workspaces` — workspaces visible to the token, in `values[].workspace`; scope
  `read:workspace:bitbucket`. The old cross-workspace lists `GET workspaces` and `GET repositories`
  are gone and answer 404 (tested 2027-01-01). `GET workspaces/{ws}` still works
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-workspaces/)).
- `GET repositories/{ws}` — list repos in a workspace (`?q=name~%22foo%22` to filter)

## Repositories
- `GET  repositories/{ws}/{repo}` — repo details
- `GET  repositories/{ws}/{repo}/refs/branches` — list branches
- `POST repositories/{ws}/{repo}/refs/branches` — create branch:
  ```json
  {"name": "feature/x", "target": {"hash": "<commit-or-branch-head-hash>"}}
  ```
- `DELETE repositories/{ws}/{repo}/refs/branches/{name}` — delete branch (confirm with user first)
- `GET repositories/{ws}/{repo}/commits/{branch}` — commit history
- `GET repositories/{ws}/{repo}/src/{commit}/{path}` — file contents at a ref

## Pull requests
- `GET  repositories/{ws}/{repo}/pullrequests?state=OPEN` — states: OPEN, MERGED, DECLINED, SUPERSEDED;
  repeat `state=` for several
- `GET  repositories/{ws}/{repo}/pullrequests/{id}` — PR details (URL in `links.html.href`)
- `POST repositories/{ws}/{repo}/pullrequests` — create:
  ```json
  {
    "title": "Title",
    "description": "Markdown body",
    "source": {"branch": {"name": "feature/x"}},
    "destination": {"branch": {"name": "main"}},
    "close_source_branch": true,
    "reviewers": [{"uuid": "{user-uuid}"}]
  }
  ```
- `PUT  repositories/{ws}/{repo}/pullrequests/{id}` — update. Atlassian's text names
  branches and description, and "Only open pull requests can be mutated"
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pullrequests/#api-repositories-workspace-repo-slug-pullrequests-pull-request-id-put)).
  To add reviewers, read-modify-write: `GET .../pullrequests/{id}` first (the
  `reviewers` list is only on the PR's own `self` URL, not on the list endpoint),
  then PUT the existing title with the existing reviewers plus the new one:
  ```json
  {"title": "<existing title>",
   "reviewers": [{"uuid": "{existing-uuid}"}, {"uuid": "{new-uuid}"}]}
  ```
  Atlassian does not state whether `reviewers` replaces or merges, or whether
  `title` is required, so send both, and the full list. Reported 2026-09-28,
  not reproduced here: a PUT of `{"title": ..., "reviewers": [{"uuid": ...}]}`
  returned HTTP 200 with the description preserved.
- `GET  repositories/{ws}/{repo}/pullrequests/{id}/diff` — raw diff (not JSON). Answers 302, which `bb.sh` does not
  follow: it prints nothing and exits 0. Use the `curl -sSL` form in SKILL.md
- `POST repositories/{ws}/{repo}/pullrequests/{id}/approve` — approve
- `DELETE repositories/{ws}/{repo}/pullrequests/{id}/approve` — revoke approval
- `POST repositories/{ws}/{repo}/pullrequests/{id}/merge` — merge (**confirm with user first**):
  ```json
  {"merge_strategy": "merge_commit", "close_source_branch": true}
  ```
  Strategies: `merge_commit`, `squash`, `fast_forward`, `squash_fast_forward`,
  `rebase_fast_forward`, `rebase_merge`. A branch's `merge_strategies`
  (`GET .../refs/branches/{name}`) lists those it allows. HTTP 202 means accepted, not merged:
  re-read the PR's `state` ([API description](https://developer.atlassian.com/cloud/bitbucket/swagger.v3.json)).
- `POST repositories/{ws}/{repo}/pullrequests/{id}/decline` — decline (**confirm first**)

### Default reviewers

There is no CODEOWNERS equivalent and `gh pr create --reviewer` has no twin:
Bitbucket adds a repo's default reviewers to every new PR.

- `GET repositories/{ws}/{repo}/default-reviewers` — the repo-level list
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pullrequests/#api-repositories-workspace-repo-slug-default-reviewers-get)).
- `GET repositories/{ws}/{repo}/effective-default-reviewers` — "both default
  reviewers defined at the repository level as well as those inherited from its
  project"
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pullrequests/#api-repositories-workspace-repo-slug-effective-default-reviewers-get)).
  HTTP 200 with an empty `values` means none are configured — not an error.
- `GET|PUT|DELETE repositories/{ws}/{repo}/default-reviewers/{target_username}` —
  one user. GET: "A 404 indicates that that specified user is not a default
  reviewer." PUT: "This method is idempotent."
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pullrequests/#api-repositories-workspace-repo-slug-default-reviewers-target-username-put)).
- Project level: `GET workspaces/{ws}/projects/{project_key}/default-reviewers`
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-projects/#api-workspaces-workspace-projects-project-key-default-reviewers-get))
  and `GET|PUT|DELETE workspaces/{ws}/projects/{project_key}/default-reviewers/{selected_user}`
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-projects/#api-workspaces-workspace-projects-project-key-default-reviewers-selected-user-put)).
- Scopes (API token / OAuth), as each endpoint's page lists them: reads
  `read:pullrequest:bitbucket` (OAuth `pullrequest`; `project:admin` for the
  project-level reads); repo-level PUT and DELETE `admin:repository:bitbucket`
  (`repository:admin`)
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pullrequests/#api-repositories-workspace-repo-slug-default-reviewers-target-username-delete));
  project-level PUT and DELETE `admin:project:bitbucket` (`project:admin`)
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-projects/#api-workspaces-workspace-projects-project-key-default-reviewers-selected-user-delete)).
- Reviewer uuids: `values[].user.uuid` from `effective-default-reviewers`, the
  project-level list and `GET workspaces/{ws}/members`
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-workspaces/#api-workspaces-workspace-members-get)),
  each of which wraps the account in `user`; the repo-level `default-reviewers`
  list alone answers with the accounts themselves, `values[].uuid`.

## PR comments
- `GET  repositories/{ws}/{repo}/pullrequests/{id}/comments`
- `POST repositories/{ws}/{repo}/pullrequests/{id}/comments` — general comment:
  ```json
  {"content": {"raw": "Markdown text"}}
  ```
  Inline comment (attach to a file/line in the diff):
  ```json
  {"content": {"raw": "text"}, "inline": {"path": "src/app.py", "to": 42}}
  ```
- Reply: add `"parent": {"id": <comment-id>}` to the POST body.

## Pipelines
- `GET repositories/{ws}/{repo}/pipelines?sort=-created_on&pagelen=10` — recent runs.
  Status lives in `state.name` (PENDING/IN_PROGRESS/COMPLETED); when completed,
  `state.result.name` (SUCCESSFUL/FAILED/ERROR/STOPPED/EXPIRED); while in progress,
  `state.stage.name` (RUNNING/PAUSED).
- `GET repositories/{ws}/{repo}/pipelines/{uuid}` — single run
- `GET repositories/{ws}/{repo}/pipelines/{uuid}/steps` — steps in a run
- `GET repositories/{ws}/{repo}/pipelines/{pipeline-uuid}/steps/{step-uuid}/log` — step log (plain text). `bb.sh`
  gets HTTP 406 here because it asks for JSON, and the log redirects: use `curl -sSL` (SKILL.md)
- `POST repositories/{ws}/{repo}/pipelines` — trigger a run on a branch:
  ```json
  {"target": {"type": "pipeline_ref_target", "ref_type": "branch", "ref_name": "main"}}
  ```

## Pipeline and deployment variables
- `GET repositories/{ws}/{repo}/pipelines_config/variables/` — repository variables
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-pipelines-config-variables-get)).
- `GET repositories/{ws}/{repo}/deployments_config/environments/{environment_uuid}/variables/` —
  one deployment environment's variables
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-deployments-config-environments-environment-uuid-variables-get)).
- **Write the trailing slash on both GETs.** Reported 2026-09-28, not
  reproduced here: without it the API answered HTTP 200 with `"values": []`
  while variables existed, and with it they listed. Atlassian documents both
  paths without the slash
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-pipelines-config-variables-get)),
  so an empty list from the slash-less path is "could not tell"; the
  trailing-slash call or the Pipelines settings page confirms. Checked
  2027-01-01 on four repositories and three environments: both forms gave the same list.
- **Add `?pagelen=100`.** The default page holds 10 variables, so one on page 2
  reads as absent
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/intro/#pagination)).
- `GET repositories/{ws}/{repo}/environments` — environment uuids
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-deployments/#api-repositories-workspace-repo-slug-environments-get)).
- `POST` on either variables path — create
  ([repository](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-pipelines-config-variables-post),
  [deployment](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-deployments-config-environments-environment-uuid-variables-post)):
  ```json
  {"key": "NAME", "value": "text", "secured": true}
  ```
  Atlassian's schema: `key` "The unique name of the variable."; `value` "If the
  variable is secured, this will be empty."; `secured` "The value will never be
  exposed in the logs or the REST API." A secured variable is listed without a
  `value` key — that is not the slash symptom above.
- `PUT|DELETE repositories/{ws}/{repo}/pipelines_config/variables/{variable_uuid}`
  (GET too)
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-pipelines-config-variables-variable-uuid-put))
  and `PUT|DELETE .../deployments_config/environments/{environment_uuid}/variables/{variable_uuid}`
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-deployments-config-environments-environment-uuid-variables-variable-uuid-put)).
- Scopes (API token / OAuth), as each endpoint's page lists them: reads
  `read:pipeline:bitbucket` (`pipeline`); variable writes
  `admin:pipeline:bitbucket` (`pipeline:variable`)
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/rest/api-group-pipelines/#api-repositories-workspace-repo-slug-pipelines-config-variables-post)).
- Creating, changing or deleting an environment needs `admin:pipeline:bitbucket` with an
  API token, `repository:admin` with an access token or OAuth. Without it: HTTP 410 in
  brownouts from 17 January 2027, refused for good from 29 January
  ([Atlassian](https://developer.atlassian.com/cloud/bitbucket/changelog/)).

## Commit statuses (build badges on commits)
- `GET  repositories/{ws}/{repo}/commit/{hash}/statuses`
- `POST repositories/{ws}/{repo}/commit/{hash}/statuses/build`:
  ```json
  {"state": "SUCCESSFUL", "key": "my-check", "url": "https://ci.example.com/run/1"}
  ```
  States: SUCCESSFUL, FAILED, INPROGRESS, STOPPED

## Branch restrictions (the merge gate, and why a push got 403)

One resource holds every branch protection *and* every merge check the repo
settings UI shows:

- `GET  repositories/{ws}/{repo}/branch-restrictions` — all of them. Accepts
  `?kind=` to filter and `?pagelen=100`; the response is
  `{pagelen, values, page, size}` where `size` is the total across **all** pages.
- `POST repositories/{ws}/{repo}/branch-restrictions` — create one
- `GET|PUT|DELETE repositories/{ws}/{repo}/branch-restrictions/{id}` — one object

**Scope requirement:** `admin:repository:bitbucket` for an API token
(`repository:admin` for OAuth and access tokens), for reads as well as writes. There is
no read-only scope for this resource, so a token that can list PRs will still
403 here.

### ON means the object exists; OFF means it does not

There is no falsey PUT. A check is enabled because a restriction object of that
`kind` exists, and disabled by `DELETE`ing it. `PUT` only changes `value` on the
four kinds that carry an integer. One `kind` per POST, so N checks is N POSTs.
Two glob restrictions cannot share the same `kind` + `pattern`.

### The `kind` values

From the `kind` enum in [Atlassian's API description](https://developer.atlassian.com/cloud/bitbucket/swagger.v3.json)
(checked 2027-01-01). The POST endpoint's text lists two fewer and says "include", so
treat the list as non-exhaustive — code that switches on `kind` needs a branch
for one it does not recognise.

`push`, `force`, `delete`, `restrict_merges`, `require_tasks_to_be_completed`,
`require_approvals_to_merge`, `require_default_reviewer_approvals_to_merge`,
`require_no_changes_requested`, `require_passing_builds_to_merge`,
`require_commits_behind`, `reset_pullrequest_approvals_on_change`,
`smart_reset_pullrequest_approvals`,
`reset_pullrequest_changes_requested_on_change`,
`require_all_dependencies_merged`, `enforce_merge_checks`,
`allow_auto_merge_when_builds_pass`, `require_all_comments_resolved`,
`require_review_group_approvals_to_merge`.

Four take an integer `value`: `require_approvals_to_merge`,
`require_default_reviewer_approvals_to_merge`,
`require_passing_builds_to_merge`, `require_commits_behind`. Every other kind is
presence-only — sending a `value` is meaningless.

**Premium-only:** `reset_pullrequest_approvals_on_change`,
`smart_reset_pullrequest_approvals`, `enforce_merge_checks`. Below Premium the
API refuses the write; it does not block the rest of the run. Treat "could not
apply because of the plan" as its own outcome — reporting it as applied or as a
generic failure both lose the distinction the operator needs.

**The last two are in the enum but not in the POST text.**
`require_all_comments_resolved` is the "no unresolved comments" check, which had
no `kind` before; its ticket, BCLOUD-22614, still reads unresolved. Neither kind
was seen live or written in testing. No documented field names the group for
`require_review_group_approvals_to_merge`, so `merge_gate.sh` leaves it in place.

### Two scoping schemes — both must be read

A restriction is scoped one of two ways, and a tool that only understands the
first will report a gate as down while half of it is still up:

```json
{"kind": "require_approvals_to_merge", "value": 1,
 "branch_match_kind": "glob", "pattern": "main"}
```
```json
{"kind": "enforce_merge_checks",
 "branch_match_kind": "branching_model", "branch_type": "production"}
```

`branch_type` is one of `production`, `development`, `bugfix`, `release`,
`feature`, `hotfix`. Which concrete branches a type covers depends on the repo's
branching model, not on the branch's name — so a `production`-scoped object can
govern `main` with no glob pattern matching it anywhere in the response. **Never
filter the export.** Resolve the main branch with
`GET repositories/{ws}/{repo}` → `.mainbranch.name`.

### scripts/merge_gate.sh

Wraps the above for the common operations. Calls `bb.sh` for transport.

```bash
scripts/merge_gate.sh export  <ws> <repo> <outfile>
scripts/merge_gate.sh disable <ws> <repo> [--branch NAME] [--export-to FILE]
                                          [--branch-type LIST|none] [--dry-run]
scripts/merge_gate.sh enable  <ws> <repo> [--branch NAME] [--from-export FILE]
```

- `export` is unfiltered: every kind, both scope schemes, pagination followed.
- `disable` exports first, re-reads the file and checks its restriction count
  against the API's `size` before issuing a single DELETE. It removes branch
  restrictions of the merge-gate kinds it manages that cover the target branch —
  not "every merge check" (see the review-group kind above). It
  leaves `push`/`force`/`delete` alone: those are write protection, not merge
  checks.
- `disable` **refuses to run** when a `branching_model`-scoped object's coverage
  cannot be determined, rather than guessing. Resolve it with `--branch-type
  production,development` (the types that cover your target branch) or
  `--branch-type none`.
- `disable` also exits with code 3 and deletes nothing if it cannot read an
  object's `id`, `kind` or scope.
- `enable` applies a preset by default: `require_approvals_to_merge` 1,
  `require_tasks_to_be_completed`, `require_passing_builds_to_merge` 1,
  `enforce_merge_checks`. Everything else is left absent.
- `enable` checks the live list before its first write, and writes nothing if the
  list is unsafe to use. It exits with code 1 when the count differs from the
  API's `size`, or a paged list has no `size`. It exits with code 3 when any live
  object has an unreadable `id`, `kind` or scope, or no integer `value` on a kind
  that carries one.
- `enable --from-export FILE` restores by POSTing **fresh** objects built from
  `kind` + `value` + scope. Ids are not stable across delete/recreate, so the
  recorded ones are never reused.
- Each setting reports `applied`, `already-present`,
  `not-available-on-this-plan`, or `failed`, and all four survive into the
  summary line.

**Merge settings are per restriction pattern, not per repo.** A repo whose gate
lives on `release/*` is untouched by a run that defaults to the main branch —
pass `--branch`.

## Gotchas
- PR `id` is an integer; pipeline, step, environment and variable uuids are wrapped in
  braces. **URL-encode the braces (`%7B...%7D`).** curl strips literal ones, even in
  quotes, and the API answers 400 (tested 2027-01-01).
- `?q=` query filters use BBQL, e.g. `q=state="OPEN" AND source.branch.name="feature/x"`
  — URL-encode it, quotes included: raw `"` answers 400.
- User identifiers are UUIDs (`{...}`), not usernames, in most write payloads.
- Rate limits: 1,000 requests an hour for repository data; workspace, project and repository
  access tokens can get up to 10,000 on Standard or Premium with 100+ paid users. Back off on
  429 ([Atlassian](https://support.atlassian.com/bitbucket-cloud/docs/api-request-limits/)).
- `*_config/variables` GETs: use the trailing slash; `values: []` without it
  proves nothing (see "Pipeline and deployment variables").
- Repository, project and workspace access tokens have no Cloud REST endpoint
  (the `access-tokens` create endpoint is Data Center's): create them in the UI;
  a repository token is shown once.
  Never ask for the creation or rotation page to be pasted (SKILL.md, Safety
  rails).
