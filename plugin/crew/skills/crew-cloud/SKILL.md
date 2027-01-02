---
name: crew-cloud
description: Configure the official AWS and Azure MCP servers safely for a repo. Use when the user says set up AWS MCP, add the Azure MCP server, connect to my cloud account, look up AWS docs or pricing, or asks how to give the crew read access to cloud resources.
---

# Cloud MCP servers

Both clouds ship official MCP servers. Both authenticate as **you**, with your
existing credentials — which is the part that deserves care before the part
about which package to install.

---

## Read the risk first

An MCP server that reaches your account does so with whatever your credential
chain grants. If your default AWS profile is an admin role, so is the agent's.
There is no "read-only mode" flag that saves you; the constraint has to come from
the credential.

Three rules, and `crew-setup` should enforce them by asking:

1. **A dedicated profile, scoped read-only**, pointed at a non-production account
   wherever possible. Not your daily driver profile.
2. **Never `AWS_PROFILE=production`** or a subscription with write scope, in any
   repo where an agent runs unattended.
3. **Start with the documentation and pricing servers**, which touch no account
   at all, and only add account-reaching servers when a task actually needs one.

crew's cloud guard (below) can refuse destructive `aws`/`az` commands and
commands run as the wrong identity, but a guard on the shell does not cover an
MCP tool call. The credential is the real boundary. A cloud credential in the
agent's environment is also one `env` away from its context and transcript:
`guards.envGuard` (off by default; README "Environment guard") refuses the
commands that print it, and a sealed, per-command credential keeps it out of
the environment in the first place.

---

## The cloud guard and identity pinning

`hooks/scripts/cloud_guard.py`, a PreToolUse hook on the Bash **and** PowerShell
tools. **It ships off.** Turn it on per machine or per repo:

```json
{ "guards": { "cloudGuard": "report" } }
```

`report` logs to `.crew/guard.log` what it *would* have refused, shows you the
same as a message, and refuses nothing — it answers with **no** permission
decision, so your normal prompts run exactly as they would without it (it never
answers `allow`). Run it for a few days first. `block` enforces. A repo can
never turn off a machine-global `block` (the `guards` ratchet).

What each recognised command gets is the existing per-rule key, `block` by
default: `guards.cloudDestructive` for `aws … delete-*/terminate-*/purge-*`,
`aws s3 rm|rb`, `aws s3 sync --delete`, `az … delete|purge` and `Remove-Az*`,
plus `aws … batch-delete-*`, `aws ec2 deregister-image`/`release-address`/
`release-hosts`, `aws kms schedule-key-deletion` and the AWS PowerShell cmdlets
listed in `docs/crew/reference/11-configuration-reference.md`;
`guards.sqlDestructive` for `DROP`/`TRUNCATE` sent to `psql`, `mysql`, `sqlcmd`,
`sqlite3` or `Invoke-Sqlcmd`; `guards.terraformApply` for `terraform`/`tofu`
`apply`/`destroy`; `guards.forcePush` and `guards.adminMerge` for git and gh.
In PowerShell an assigned (`$x = ...`) or dot-sourced cloud or database call is
judged too.
`ask` prompts; `allow` lets it through and logs it — except that since crew
1.0.42 a terraform destroy (or an apply of a plan crew cannot read) asks even
under `allow`, and `environments.*` lets non-production applies run unattended
under `ask` (README "Cloud guard", docs/crew/config-rationale.md).

`guards.deployWorkflow` (T-0009) judges `gh workflow run <wf>` and its REST
twin, `gh api -X POST repos/<o>/<r>/actions/workflows/<wf>/dispatches`, when
`<wf>` matches a key of the repo-only `environments.workflows` map
(`{"deploy.yml": "input:environment", "deploy-prod.yml": "production"}`). A
workflow matching no key is not judged. Under `ask` in both layers a nonProd
environment runs unattended; production does only with
`environments.prodUnattended` true in both layers. `allow` covers nonProd only:
production without `prodUnattended`, and an environment crew cannot identify
(no input, conflicting values, two workflow arguments, no workflow named),
still ask and are refused unattended. Not seen: an unlisted spelling of the
workflow (display name, numeric id), the workflow YAML, `gh run rerun`,
`gh alias`, `curl`.

DISPATCH GRAMMAR. A dispatch line is judged only when every word is a plain
literal or one whole single-quoted word, joined only by `;` `&&` `||` `&`,
newlines, `>`/`>>`/`&>`/`&>>` to a plain word and `2>&1`; anything else — a
pipe, any `<`, `$`, double quotes, a glob, a nested or `xargs`-fed dispatch, a
copy or alias of `gh`, a command word made at run time whose arguments could
follow part of a dispatch (`$X $Y run x`, `$C`, `xargs -I CMD CMD workflow
run x`, `Start-Process $x`, an alias to a run-time value), gh reading stdin or
a file (`--json`, `--input`, `-F k=@f`), a PowerShell launcher or alias
holding gh, `workflow` or a run-time word with any parameter that is not a
full, value-taking name (a switch, `-Fi`, `-Args`), and a malformed
`environments` block in either layer — is could-not-tell; gh and `workflow`
count only in one command, so `alias g=gh; echo workflow` is not judged. A
could-not-tell line is asked when attended, refused unattended, and approved
one exact command at a time by the marker the refusal names. Write
`-f` fields and single quotes instead (README "The dispatch grammar"); a
literal `--help` is not judged.

Not destructive, so not refused: `aws … --dry-run` / `--dryrun`, `Remove-Az*
-WhatIf`, and `terraform apply -help`. For the added AWS operations also `help`
after the operation (global flags may stand beside it) and
`--help` or `--generate-cli-skeleton`; for the added AWS cmdlets `-?`, `-WhatIf` (shortened
spellings and `:$true` included, `:$false` is not) and the name written as a
quoted string. SQL is read in the client's own dialect —
PostgreSQL for `psql` (a backslash is a plain character except in `E'…'`),
MySQL for `mysql`/`mariadb` (`#` comments, `\'` escapes, `/*! … */` runs),
T-SQL for `sqlcmd`/`Invoke-Sqlcmd` — so a correct literal is not misread as a
statement.

Refused whatever the policy, as `[cloudGuard]`, because crew could not read
them: a command nested more than six shells or substitutions deep, and hook
input that is not a readable Bash/PowerShell call. PowerShell text the
guard would let through is judged once more with comments blanked and doubtful
quoting made plain, which only adds refusals and asks, within a time and work budget
(CLDDEV-367). A destructive-capable tool
(`terraform`, `aws`, `az`, a SQL client, `git push`) run through `xargs` or
`parallel`, whose arguments come from stdin, is judged under that tool's own
rule as if it were destructive — `echo destroy | xargs terraform` is a
`terraformApply` refusal. A pipe is followed through every stage:
`echo 'DROP TABLE t;' | tee q | psql` is a `sqlDestructive` refusal.

### Pin the identity this repo may act as

In the repo's `.crew/config.json` (repo-only — a machine-global `cloud` block is
ignored, like `production`):

```json
{ "cloud": {
    "awsProfiles": ["acme-dev", "acme-sandbox-*"],
    "awsRegions": ["eu-west-1"],
    "azureSubscriptions": ["00000000-0000-0000-0000-000000000000", "Acme Dev"] } }
```

**AWS.** Every `aws` command's profile is read from `--profile`, then the
environment it inherits (`AWS_PROFILE=… aws`, `env AWS_PROFILE=…`, an earlier
`export`, `$env:AWS_PROFILE = …` in PowerShell, then the session's own), then
`AWS_DEFAULT_PROFILE`; the region from `--region`, `AWS_REGION`,
`AWS_DEFAULT_REGION`. A profile or region outside the pins is **denied**.
Static `AWS_ACCESS_KEY_ID` keys override any profile, so with those set the
account is **unknown**.

**Azure.** The subscription is read from `--subscription`, then
`AZURE_SUBSCRIPTION_ID`, then the az CLI's own default in
`~/.azure/azureProfile.json` (or `$AZURE_CONFIG_DIR`), matched by id or name.
The hook never runs `az account show` — it can hang on a token refresh.
`Remove-Az*` cmdlets act as Az PowerShell's saved context, which the guard does
not read, so their identity is always **unknown**.

**Unknown is never allowed unattended.** An identity the guard cannot name —
nothing set, static keys, an Az PowerShell context, or any *destructive* command
in a repo that pinned nothing — **asks** when someone is there to answer and is
**denied** when not (`CREW_UNATTENDED=1`, `CI`, or a `bypassPermissions` /
`dontAsk` session). The denial names a one-shot approval file,
`.crew/.approved-guard-cloudIdentity-<hash>`, good for 15 minutes and for that
one command.

**Read-only calls follow the same rule once anything is pinned.** With any of
the three lists non-empty, an `aws s3 ls` or `az group list` whose identity the
guard cannot name is unknown too — asked when attended, denied when not. Only a
repo that pins **nothing at all** lets a read-only call with an unnamed identity
through, because there is nothing to check it against and refusing would make
arming the guard refuse every `aws s3 ls` in CI. That pass is reported, once per
repo: a message and a `cloudIdentity unpinned allow` row in `.crew/guard.log`,
then silence until you delete `.crew/.cloud-guard-unpinned-noted`.

A `cloud` block that is not an object of glob lists (`"cloud": null`, a string
where a list belongs) is an invalid config layer, not "nothing pinned": an armed
guard — `report` included — escalates to `block`, and every cloud identity is
unknown.

### What pinning does in the verify gate

Separately, the Stop gate unsets `AWS_PROFILE`, `AWS_DEFAULT_PROFILE`,
`AWS_REGION`, `AWS_DEFAULT_REGION`, `AZURE_SUBSCRIPTION_ID`,
`ARM_SUBSCRIPTION_ID`, `TF_WORKSPACE`, `TF_VAR_environment`, `ENV` and
`KUBECONFIG` for every check it runs, unless that rule declares them in
`.crew/verify.json` — so a check never inherits the account your shell happened
to be pointed at.

### What it cannot see

A command named through a variable (`$TF apply`), a script file
(`bash deploy.sh`, `psql -f x.sql`), SQL built at runtime, a splatted
hashtable, Terraform's own provider credentials, and anything an MCP server
does. It is a tripwire in front of scoped credentials, not a substitute.

### What the guard does not catch

The terraform rule is for an agent's accidental or direct command, not
deliberate evasion. It catches `terraform`, `terragrunt` and `tofu` written
directly — bare or path-qualified, behind `env`, `sudo`, `timeout`, `xargs`,
`aws-vault exec`, `unbuffer` and the other listed wrappers, inside `bash -c` and `eval`, with options such
as `-chdir=` or `--working-dir infra` before the subcommand, and PowerShell's
`&`, `.`, `terraform.exe` and `Start-Process`. A PowerShell tool command that
only lists processes and filters them by name (`Get-Process | Where-Object {
$_.ProcessName -match 'terraform|tofu' }`, with plain `Select-Object` and
`Format-*` stages) is allowed. It does not try to catch a
program renamed by alias, function, symlink or copy, `env -S` escapes, BusyBox
applets, git `!` aliases, an interpreter (`python -c`, `node -e`), a script
file, an unlisted wrapper (`strace`, `systemd-run`) or a container's
entrypoint. No command-line guard can, because unattended work must run
interpreters and scripts. Code it does find on a command line is never passed as
"only prints" by guesswork: PHP code is refused unless it is a `php -r` on a short proven list, so put other code in a file
and run that. Quoted words are read the way the shell reads them, and the stricter reading counts. The real boundary is the credentials an unattended run holds: start unattended cloud work with `crew_unattended.py launch --
claude ...`, which hands the session short-lived credentials for an
owner-named read-only identity and seals the machine's credential stores, or
refuses. The full list is in the plugin README, "What the guard does not
catch", and the launcher in "Unattended runs: sealed cloud credentials".

---

## AWS

AWS publishes a suite under `awslabs/mcp`, installed per-server with `uvx`.
Requires `uv` from Astral.

**No-account servers — start here:**

```bash
claude mcp add aws-docs uvx awslabs.aws-documentation-mcp-server@latest
claude mcp add aws-pricing uvx awslabs.aws-pricing-mcp-server@latest
```

Documentation and pricing lookups, no credentials involved. Genuinely useful for
the `researcher` role and for planning, and risk-free.

**Account-reaching servers — deliberate choice:**

```bash
claude mcp add aws-api uvx awslabs.aws-api-mcp-server@latest
claude mcp add aws-iac uvx awslabs.aws-iac-mcp-server@latest
```

These use the standard AWS credential chain — environment variables or
`~/.aws/credentials` — so scope the profile before you add them, not after.

There is also a single consolidated **AWS MCP Server** (generally available,
combining documentation, authenticated API access, and sandboxed script
execution) and managed remote servers such as AWS Knowledge MCP that need no
local infrastructure. Check the current AWS MCP Server User Guide for the
install line rather than trusting a snippet from here — this area has moved
repeatedly, including a rename of the package.

AWS has also introduced an **Agent Toolkit for AWS** positioned as the successor
to the Labs MCP servers, with IAM condition keys that distinguish agent actions
from human ones plus CloudTrail visibility. If you are wiring agents into a real
AWS account rather than experimenting, that attribution capability is worth more
than any convenience the older servers offer — check whether it fits before
committing to the Labs suite.

---

## Azure

One server covers 40+ services:

```bash
claude mcp add azure-mcp -- npx -y @azure/mcp@latest server start
```

Or install globally for faster startup: `npm install -g @azure/mcp@latest`.
Needs Node.js 20 LTS or later on `PATH`.

**Authenticate to Azure before starting the server** — it uses your Azure
identity via Entra ID, so `az login` (or an equivalent credential) must already
be in place. Starting it unauthenticated produces confusing tool failures rather
than a clear error.

Note the config-key difference if you write it by hand: Claude Code and most
clients use `mcpServers`, while Visual Studio and VS Code use `servers`. Copying
a snippet across clients is a common silent failure.

For Azure DevOps work items, that is a separate server from the Azure one.

---

## Scope it per repo, not globally

Put these in the repo's `.mcp.json`, in the repos that actually deploy to that
cloud. A terraform repo needs the IaC server; the AngularJS front end does not.

Claude Code defers MCP tool definitions once they grow past roughly ten percent
of the context window, so the standing token cost is smaller than it used to be.
The reason to scope anyway is blast radius and prompt clarity: fewer tools
available means fewer wrong tools chosen, and tool-selection accuracy degrades
noticeably once a session has dozens of options.

---

## Verifying

After adding, run `/mcp` and confirm the server connected and authenticated. Then
make one real read call — list a bucket, list a resource group — before relying
on it. A server that is present but unauthenticated fails at the moment you need
it, usually mid-task.

Record which servers this repo uses in its `CLAUDE.md`, one line, so the next
person knows why `.mcp.json` looks like that.
