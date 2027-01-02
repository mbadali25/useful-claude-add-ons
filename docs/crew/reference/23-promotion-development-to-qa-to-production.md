<!-- Moved verbatim from plugin/crew/README.md (23. Promotion: development to qa to production) by L-0726; the README keeps an index entry. -->

## 23. Promotion: development to qa to production

A merge is not a deploy, a deploy is not a working application, and a green pipeline says only that the pipeline is green. Section 8 gates a *working tree*; this gates a *running environment*.

```
/crew:promote qa
/crew:promote production --dry-run
/crew:promote --status
```

### Five gates, in order, stopping at the first failure

| # | Gate | Answers |
|---|---|---|
| 1 | Pre-deploy | Is the source environment green, and is this the artifact it proved? |
| 2 | Deploy | Did the deployment mechanism report success? |
| 3 | Smoke | Does the deployed thing respond at all, in this environment? |
| 4 | Regression | Does everything that worked yesterday still work? |
| 5 | Verify | Are the environment's own signals clean — error logs, alarms, queues? |

Gate 2 is the weakest evidence in the list and the one most often mistaken for the whole set. A successful deploy proves bytes moved. Gates 3 to 5 are what prove the application works.

Smoke and regression are deliberately separate. Smoke passing tells you the deploy landed; it says nothing about the module three directories over that just broke. A promotion that only smoke-tests has skipped the gate that catches regressions, which is the gate that catches the expensive ones.

### Declared, not remembered

The sequence lives in the `environments` block of `.crew/verify.json`, beside the path rules:

```json
"environments": {
  "qa": {
    "requires":     ["development"],
    "deploy":       ["./scripts/deploy.sh qa"],
    "smoke":        ["./_verify/smoke.sh --env qa"],
    "regression":   ["python3 _verify/run-all.py --env qa", "npx playwright test --grep @flow"],
    "verify":       ["./_verify/check-logs.sh qa --since 10m"],
    "soakMinutes":  10,
    "rollback":       "none",
    "rollbackReason": "qa is rebuilt from the latest development deploy; there is nothing to roll back to",
    "promotesTo":   "production"
  },
  "production": {
    "requires":     ["qa"],
    "deploy":       ["./scripts/deploy.sh prod"],
    "smoke":        ["./_verify/smoke.sh --env prod"],
    "regression":   ["python3 _verify/run-all.py --env prod --read-only"],
    "verify":       ["./_verify/check-logs.sh prod --since 15m", "./_verify/check-alarms.sh prod"],
    "soakMinutes":  15,
    "rollback":     "docs/runbooks/rollback.md",
    "requireHuman": true
  }
}
```

`/crew:init` Phase 8 builds this by asking, per environment, what actually deploys it and what actually proves it worked. It fills in only what exists. A block with `deploy` and `smoke` and nothing else is honest; one with five aspirational commands nobody has run is worse than an empty file, because it reads as coverage.

**A GitHub Actions deploy** (first slice only) is described by a `github` entry in the environment: the workflow filename, a branch-name `ref` (checked as a name only: a bare tag name is not detected), fixed `inputs`, and optionally `shaInput`, `correlationInput`, `deployJob`, `watchMinutes` and `identifySeconds`. `deploy` must list each entry's canonical prefix (`gh workflow run <workflow> --ref <ref> -f k=v ...`). `python3 hooks/scripts/crew_ghdeploy.py check --root . --env <name>` validates the entry, refuses any value outside `[A-Za-z0-9._/@:+-]` by name, refuses a map either promote gate refuses, and prints the literal dispatch for HEAD with `gated-as:` - every environment the gates apply to it (the union rule of L-1503: a command matching several environments carries all their requirements); it writes nothing and runs no `gh`. HEAD may be a 40- or a 64-character commit id (SHA-1 or SHA-256, since 2.0.332, CLDDEV-280), and the promote gate takes either length as the sha input since 2.0.339; before that it refused every declared deploy in a SHA-256 repository whose map was committed. `crew_ghdeploy.py prepare` (L-0644) runs before the dispatch: it refuses (exit 2, nothing written) on an entry problem, an unmapped workflow, a class T-0009's classifier cannot name or that does not match the environment's, an unreadable actor, a sha not on the remote, a branch tip that is not HEAD (no `shaInput`) or an unreadable run list; otherwise it snapshots the actor's existing runs into `.crew/.ghdeploy/<env>-<N>.json` and prints the dispatch, which the session runs as its own Bash call. It never dispatches. `crew_ghdeploy.py identify` (L-0645) then names the one new run (not in the snapshot, `workflow_dispatch`, on the ref, created no earlier than `t0` minus 30 seconds, and titled with the correlation id when one was sent), polling for up to `identifySeconds`; two candidates, none, or anything unreadable is could-not-tell (exit 3) and names no run. `crew_ghdeploy.py watch` (L-0646) follows that run in slices of at most 570 seconds (exit 75: call again) and answers pass (exit 0), fail (1) or unknown (3) from `gh run view` - the conclusion, the `deployJob` job and, with no `shaInput`, the head sha - never from the watch's exit code; it never cancels a run. `crew_ghdeploy.py record` (L-0647) writes the outcome into `.work/PROMOTIONS.md`: a detail line with no pipe and, on anything but pass, the previous good sha, a cleaned failed-step log excerpt and a `not-run` row that never satisfies `requires`. `/crew:promote` gate 2 runs the five steps for a `github` environment (prepare, dispatch, identify, watch, record); the sequence and its exit codes are in `skills/crew-verification/github-deploy.md`. The key table is in the crew-verification skill, section 4.

### The promotion record

Every promotion appends a row to `.work/PROMOTIONS.md`, failures included:

```
| when (UTC) | env | sha | smoke | regression | verify | by |
|---|---|---|---|---|---|---|
| 2026-08-23T14:02Z | qa | a1b2c3d4e5f60718293a4b5c6d7e8f9012345678 | pass | pass | pass | mbadali |
```

The sha is written **in full** (40 characters, or 64 in a SHA-256 repository). Since L-0703 `requires`
counts a row only when its sha cell is the deploying commit's full sha (case
ignored): a short row such as `a1b2c3d` never counts, even for the right
commit, and the block names it. A 7-character match admitted a PASS row for a
different commit that shares the prefix. Breaking change: re-record an old
short row (re-run the promotion, or rewrite the row with the full sha after
checking it).

`requires` reads this file. It is also the only honest answer to "is production running what qa signed off on" — compare the shas, not the branch names. A promotions log with no failures in it is a log nobody is writing to.

### What a hook enforces, and what it cannot

`promote-gate.sh` fires on `PreToolUse` and refuses any command that contains the declared text of a
`deploy` entry (L-0689: verbatim, with arguments after it, or wrapped; a fragment such as `git
rev-parse HEAD` is no deploy - a breaking change for a map whose real runs are SHORTER than the
declared text: declare the shortest text every real run contains. A "DEPLOY NOT RECORDED" for a sha
no deploy ran at, left by an older crew, is this bug) unless, for the sha at HEAD of **the tree the deploy
runs from** (the Bash call's `cwd`, moved by a leading `cd <dir> &&` and named
by any `git -C <dir>`; it must be a worktree of the same repository, and any
literal sha in the command must be its HEAD):

- every environment in `requires` has an **all-pass** row in `.work/PROMOTIONS.md`
- `rollback` is set: a runbook that exists and carries `last verified: YYYY-MM-DD` inside 90 days, or the literal `"none"` plus a `rollbackReason` - an absent key blocks the deploy
- `requireHuman` has an approval marker at `.crew/.approved-<env>-<sha>`
- that tree is clean - you cannot deploy a sha plus uncommitted changes
- **review evidence** (L-0703): an accepted review receipt covers the sha -
  a ticket's review ledger (`<git-common-dir>/crew/review/`) whose receipt
  stands on its latest round, whose reviewed head has **the same tree** as
  the commit being deployed, and which `review_ledger.check_receipt`, run in
  the deploying tree, confirms. `requireHuman` does not waive it: a human's
  yes is a deploy go/no-go, not a code review. The only opt-out is
  `"requireReview": false` plus a non-empty `reviewReason` string and a
  `reviewWaiverSha` equal to the promotion's train base (the merge-base of the
  promoted sha with the base branch, or its first parent when it is on the base
  branch; SRL-3312; later commits on the same base inherit the waiver) on the
  environment; any other `requireReview` value blocks. Breaking change: a map
  that deploys unreviewed builds (a development environment fed from feature
  branches, say) must opt out explicitly.
- **which map** (L-0768): every requirement above - and a `github` entry's
  `shaInput` - is read from the `.crew/verify.json` **committed in the sha
  being deployed** (`git -C <tree> ls-tree <sha>`), what a checkout of that sha
  reads. A waiver committed on the branch a worktree deploys is honoured; the
  main checkout's waiver or uncommitted edit does not decide a worktree deploy,
  and its dirty map no longer blocks one. A matched environment the deployed
  map does not declare blocks. A sha carrying no map falls back to the project
  dir's map, which must then be clean. Which command is a deploy is still
  matched against the project dir's map; PROMOTIONS.md, approval markers and
  the in-flight marker stay in the project dir.

What the review evidence proves is narrow, on purpose. It proves the
deployed commit's tracked tree is byte-identical to a tree a reviewer was
shown under a receipt crew considers standing - not (a) that paths the review
bundle left out were reviewed (paths identical to merged main, and the
excluded `.work/`, `graphify-out/`, `.crew/metrics.md`), (b) that ignored
build output a deploy script ships was reviewed, or (c) who wrote the ledger:
it is local JSON, protected only by the scope guard's refusal to write under
`<git-common-dir>/crew/`, not authenticated. A merge commit whose tree differs
from the reviewed head (main moved, or a version bump landed after the review)
is NOT covered: deploy the reviewed head, or review the merged tree.

The review search is bounded: one 16s deadline for the whole gate, under the
20s hook timeout, after which it is killed and the deploy blocks as
could-not-tell. Without a python that works the gate lets through only the exact
commands that install one, which its refusals name (CLDDEV-338). Run by the hooks, it
is not started then: the launcher refuses every Bash and PowerShell call where a map is
committed. Run by hand it does not stand down for anything else: with `jq` it
blocks any command that and a string in the map contain one another, and
without `jq` it blocks every command while a map exists.

Both flavours (`.sh` and `.ps1`) choose the environment by one rule, on the
working map and, when that is dirty, the committed map alike (L-1503):

- the command loses every CR and its trailing newlines; a command that is then
  empty or only whitespace deploys nothing and passes
- a declared command matches when the command contains it - a plain
  substring test, ignoring case (on Windows `./Deploy.ps1` and `./deploy.ps1`
  are one file). `*`, `?` and `[...]` are literal text, never wildcards. A
  fragment of a declared command (`git push` of `git push prod main`) is no
  deploy (L-0689)
- every key the gates read - `environments`, `deploy`, `requires`,
  `rollback`, `rollbackReason`, `requireHuman` - is read ignoring case
  (`"RequireHuman": true` requires a human); a map with a key repeated in one
  object - exactly, or differing only by case (`deploy` and `Deploy`) - is
  refused and the command blocks
- a `deploy` that is not a command or a list of commands - `null` included -
  or a `requireHuman` that is a list or an object refuses the map and the
  command blocks; `"deploy": []` and `[""]` declare nothing
- an environment name that is empty, holds a control character (a newline, a
  tab) or holds a comma refuses the map; `-`, `_` and `.` are fine. Two
  environment names that Windows treats as the same name when it ignores case
  refuse it too, including a few Greek letter pairs other systems keep apart
  (CLDDEV-334). **Fix:** rename one of the two
- the map must be strict JSON in both: a comment or a single-quoted or
  unquoted key refuses it. One difference is left: PowerShell reads a
  trailing comma that the bash flavour refuses
- if more than one environment matches, the strictest union of their
  requirements applies: every matched environment's `requires`, `rollback`
  and `requireHuman` must hold. They are named together - `staging,prod` - in
  the block message and in `.crew/.deploy-in-flight`, so the promotions row
  that clears the Stop check names `staging,prod` too. So `./deploy.sh
  --prod`, which contains both `./deploy.sh` and `./deploy.sh --prod`, needs
  every requirement of both environments.
  That combined row is not a row for `staging` or for `prod`: after such a
  deploy, an environment that `requires` one of them still needs an
  unambiguous deploy record for it first - deploy with a command that matches
  only that environment, and record that (L-1505 is to write one row per
  matched environment instead)
- if the comparison itself fails, the command blocks rather than skipping
  that environment

**A workflow dispatch of a declared deploy is that deploy, in either spelling
(T-0062, the Bash tool).** When a declared `deploy` is a GitHub workflow
dispatch, `promote-gate.sh` reads the command, whatever containment matched,
with T-0009's dispatch reader (`crew_dispatch.dispatch_read`, through
`_promote_dispatch.py`; no second parser). `gh workflow run deploy.yml -f
ref=<sha> -f environment=production` (inputs reordered) and `gh api -X POST
repos/<o>/<r>/actions/workflows/deploy.yml/dispatches -f ref=main -f
'inputs[environment]=production'` both reach the environment whose declared
dispatch names `deploy.yml` and whose declared literal inputs all appear with
the same value; extra inputs are allowed, except `environment` (L-0948): it
selects the environment, so a command that gives it where a declared dispatch
does not list it fits only the environment of that name (case ignored). A
`-f environment=development` dispatch is therefore never read as the production
deploy whose declaration omits `environment`; with no environment of that name
declared it is could-not-tell and blocks, naming the environment it selected.
A declared input whose value is a `$(...)` or backtick substitution is not
compared. Known limit: the containment match is unchanged, so a production
declared without `environment` still matches as a substring of a command that
extends it. What follows depends on the dispatch reader: when no environment of
the selected name is declared it blocks as could-not-tell and the gate stops
there, so production's own checks do not run; when the selected environment is
declared, production's checks are applied beside it. Declare
`-f environment=<name>` for every environment to avoid both. Workflow names compare as
file names, a leading `.github/workflows/` dropped. Blocked:

- a declared workflow whose inputs fit no environment, or more than one
- **could not tell**, naming why: a dispatch-shaped line the reader refuses (a
  variable, a substitution, double quotes, a pipe, `--json`, `--input`,
  `-F k=@file`, a nested shell, an alias of `gh`), a command input it cannot
  name, an input given two values, a workflow named by id or display name,
  and a declared dispatch the reader itself cannot read. The spelling that
  passes is plain literal words, as the declared deploy is written

A variable line is skipped only when nothing on it could send a dispatch (crew
1.3.206): a lone assignment (`x=$(date)`); a command word held in a variable
with a flag `gh workflow run` and `gh api` do not have (`$PHP -l f.php`) or
with one script file as its only argument (`$PY tool.py`); a script file under
a variable directory (`"$S/run.sh"`), neither when an argument spells part of a
dispatch or is a `-c`-like flag, or the line says `workflow` or `dispatches`,
redirects input with `<`, or pipes into a variable; a `gh api` GET of a variable path with a literal start and no
other variable word. Everything else is read as before, so `gh $SUB run $W`,
`gh workflo${x} run $W`, `gh api repos/o/r/$P $FLAGS` and `$CMD` are still
could-not-tell. A whole variable as a `gh api` option value (`-H "$H"`) is
still refused, quoted or not.
**Known limit:** not refused: a wrapper held in a variable (`$S -n $CMD`), a
variable holding gh up to a flag that takes the next word as its value, and an
unquoted variable in a `gh api` read path or option value that splits into flags
(`gh api repos/o/r/$P` with `P` holding ` -X POST`).

More lines that cannot send a dispatch are not refused any more (unbumped lane, no ticket yet). The refusal had been firing on 249 ordinary lines in the owner's transcripts, because any word the reader could not read anywhere on a line that could be a dispatch made the whole line could-not-tell. PowerShell: a statement that opens with an expression (`[Environment]::GetEnvironmentVariable(...)`, `$x = ...`, `$p.Prop`, `(...)`, `@{...}`, a string or a number) runs nothing by its first word, so that word is not a command word made at run time. That holds only on a line that passes a whitelist (`_ps_line_runs_nothing`), which fails closed: the line names no gh in that statement and holds no `&`, dot-source, launcher, scriptblock or `Invoke-` word anywhere, quoted or backtick-escaped or not; every `::` follows one of a short list of .NET types, never a variable or a parenthesis (`$t::Start(...)`); every `.Name(` call is one of a short list of inert methods (`ToString`, `Substring`, `AddDays`, `Read`, `Trim`, `Split` ...), so `$w.Create($c)` and `$sh.Open($g)` stay could-not-tell; no member is named at run time (`$x.$m($c)`); no word names a shell, a wrapper or an interpreter (`[void](cmd /c $c)`), and no script or program file is named; and never when the line says `workflow` or `dispatches`. A variable list assigned from a command (`$a, $b = bash -c $c`, `[string]$a, ${b} = cmd /c $c`) stays could-not-tell. Since the fourth review round that whitelist also holds every COMMAND WORD of the line, because an expression statement can define what a literal command word elsewhere on the line runs (`$alias:h=('g'+'h'); h ('wor'+'kflow') run ...`, `[IO.File]::WriteAllText($n,...); .\x`; each sent a production dispatch to a stub gh in real pwsh 7). The text must be plain: ASCII, no backtick, no `#`, no `${...}`, every quote at a word boundary and none doubled, a here-string only as `@'` newline ... newline `'@` holding no quote. It names no `$alias:`, `$function:` or `$variable:` drive, no `alias:`, `function:`, `variable:` or `env:` path, and assigns no `$env:NAME`. Every type literal, cast or static, is on the lists, and a static member is cleared by name (`[Environment]::GetEnvironmentVariable`, not `SetEnvironmentVariable`). And every command PowerShell would run, at any depth (a parenthesis, `$(...)` in a string, a script block, a hashtable value, after `=` or `in`), opens with an expression, with `foreach`, `if`, `elseif` or `else`, or with one of a short list of cmdlets that read and print (`Get-Date`, `Get-Content`, `Get-Item`, `Get-ItemProperty`, `Get-ChildItem`, `Get-WinEvent`, `Get-Process`, `Test-Path`, `Join-Path`, `Write-Output`, `Write-Host`, `Select-Object`, `Sort-Object`, `Measure-Object`, `Format-Table`, `Out-String`, `ConvertTo-Json`, `New-Object byte[] N`, and `ForEach-Object` or `Where-Object` directly before a script block). That is read twice, with the PowerShell lexer and without it, and both readings must agree. A script block is only a body (of `foreach`, `if`, `else`, `ForEach-Object`, `Where-Object`), never a value (`$f = { ... }`, `@{e={ ... }}`, `.ForEach{ ... }`), because a block held in a value can be handed to the engine's command-lookup hooks. `$env:NAME` is only read, a file is written (`[IO.File]::WriteAllText`, `AppendAllText` ...) only by a line that holds no cmdlet at all, and never by `>`: PowerShell loads a module by itself the first time a cmdlet of that name is called, so a module written to, or `PSModulePath` pointed at, the right place makes `Get-Date` run it (seen in real pwsh 7). A line that passes runs those cmdlets and nothing else, so a file or a definition its expressions make has no command word to reach. Bash: a command word that is one variable (`"$p" tools/check.py`, `$P -v`) is not refused when the WHOLE command reads in a small whitelist grammar (`_bound_grammar`); a list of the ways bash can rebind a name was tried twice and missed `printf -v`, a quoted `"export"`, `$_`, `IFS`, a value of several words and a quoted wrapper, so nothing outside the grammar is credited. The grammar: statements separated by `;` or a newline; each statement is `NAME=program`, or a safe command (`echo`, `true`, `false`, `:`, `cd`, `pwd`, `ls`, `cat`, `head`, `tail`, `grep`, `wc`, `sleep`, `date`) or a bound `$NAME` / `"$NAME"` followed by arguments none of which is an option other than `-V`, `-v`, `--version`, `-h` or `--help`, or `for NAME in program ...; do <those invocations>; done`. A `program` is a bare or single-quoted literal path whose last part is `python`, `python3`, `python3.12`, `py`, `php`, `node` or `nodejs` (`.exe` allowed). A name is bound once in the whole command, before its use, and is never a name bash or a program gives a meaning of its own (`_`, `IFS`, `PATH`, `PWD`, `LINES`, `BASH_ENV`, `PYTHONPATH` ...). An argument is made of bare words (letters, digits and `_ . / : @ % + , = -`), single-quoted strings, double-quoted strings holding no backtick, backslash or `$` other than `$NAME` and `$?`, and `$NAME` or `$?`. One character or word outside that anywhere in the command, and the reader's answer stands: a pipe, `&&`, `||`, `&`, a redirection, a comment, a backslash, a substitution, `${...}`, `$'...'`, a glob, a brace, a tilde, a here-document, `+=`, an array, a keyword (`if`, `while`, `{`, `!`, `time`), `export`, `declare`, `read`, `printf`, `eval`, `.`, `trap`, `env`, `nice`, `sudo`, any other program, and a quoted or escaped command word. A bound program is an interpreter, and an interpreter handed code runs it: `p=python; $p -c 'import os; os.system("g"+"h wor"+"kflow run ...")'` sent a production dispatch to a stub gh in real bash (fifth review round). So an argument of a bound command that reads as an option, one that starts with `-` once its quotes and its `$NAME` are taken away (`-c`, `-Bc`, `"-c"`, `''-c`, `$z-c`, `-r`, `-e`, `-m`, `--eval=...`, `-`, `--`), in any position, gets no credit unless the word is exactly `-V`, `-v`, `--version`, `-h` or `--help`. That list is a whitelist too, because a list of code options misses `php -d auto_prepend_file=`, `node --env-file` and `node --run`. The credit says that the command starts only the safe commands and the listed interpreters, and starts no interpreter with an option that hands it code, a module, a preload or its standard input as a script; it does not say what a script file the interpreter is given does (`$p tool.py`), nor what an argument that is a variable holds (`$p $a`), as for a literal `python tool.py`. The `"$p" -c '...'` and `$P -r '...'` lines among the 249 are therefore could-not-tell again, as on main (the count was not measured again). `plugin/crew/tests/test_promote_bound_grammar.py` holds the rule with a corpus of those spellings and runs every line the gate does not block in real bash beside a stub gh: none may run it, or hand it two `environment` values. The PowerShell whitelist is held the same way (`tests/promote_bound_grammar_corpus.py`): the three lines above, generated alias, function and written-file variants, a command off the list in every position PowerShell runs one, and quotings the two could read differently are each refused, and every line the whitelist passes is run in real pwsh 7 beside stub programs: none may run one. One dispatch gives `environment` once. `gh workflow run deploy.yml -f environment=development -f environment=production` holds the dev deploy's text, so only dev's checks ran while gh was handed two values. Two `environment` inputs in one dispatch now block, in any flag spelling or letter case and even when the values are equal; a declared deploy is not stripped for the second reading while the rest of the line still spells an `environment` field; and that second reading uses none of these narrowings, so the rest of a line that held a declared deploy is read as it was before this change (`P=bin/php; $P -v; <a declared deploy>` is could-not-tell again, as on main). A CR that is not part of a CRLF makes the whole line be read without them too: PowerShell ends a line there and the gate drops the character. Could-not-tell again as a result, though harmless: a bound interpreter given any other option (`"$p" -c '...'`, `$P -r '...'`, `$p -u tool.py`, `$p tool.py --flag`), `$P -v | head -1`, `cd /repo && P=bin/php; ...`, `$P ... 2>&1`, `${P}`, a loop entry such as `"$LOCALAPPDATA/Programs/Python/python.exe"`, a second variable that is not an interpreter (`F=tool.py`), a bound `ruby` or `perl`, and a command off the safe list beside the variable (`git status`). A line with a `#` comment is not tidied, because an apostrophe in a comment would open a quote that swallows the lines after it. Bash: a literal dispatch of a workflow no deploy declares is read even when an inert statement beside it holds a plain variable (`gh workflow run site.yaml ...; echo "exit=$?"; gh auth status | grep -B1 "Active"`): `echo`, `printf`, `[ ... ]`, `cd`, filters such as `grep`, `head` and `jq` run nothing, so each becomes `true` and a double-quoted string with nothing to expand is read as single-quoted. A declared dispatch in such a line is still that deploy and gets its environment's checks. Still could-not-tell: a variable in the workflow, subcommand or input position, a command variable the line does not bind, a substitution or alias, a nested shell, a pipe into a command crew does not read, a call operator on a variable. **Known limit:** a PowerShell line that holds a variable statement beside a literal dispatch (`gh workflow run x.yml; $r = ...`) is still refused, and so is one whose expression statement stands beside a command off the cmdlet list (`git status`, `az ...`, an alias such as `%`, `select` or `gc`) or that holds a backtick, a `#`, a character outside ASCII, `${x}`, a doubled quote, `$env:X = ...`, `2>&1`, `try`, `switch`, `function`, `ForEach-Object` with no script block, a script block as a value (`Sort-Object { ... }`, `@{e={ ... }}`), `>` or a file write beside a cmdlet, and so are `gh api` reads of a variable path with a gh flag crew does not list (`--allow-escape-sequences`), a variable bound inside an `if`/`else`, and `"$DIR/bin/php"`. Not closed by this change, and no different from before it: a line the dispatch reader gives up on that names no dispatch (`eval $q $a`, a function or an array assignment, `cmd /c $c`, `iex $c`) runs, as it did. Also open before this change and not closed by it, each allowed on main too: a variable-held interpreter given code by an option the reader itself does not look at (`N=node; $N -e '...'`, `p=python; $p -m ...`, `$p -c'...'` glued to its code, `$P -d auto_prepend_file=...`: the grammar refuses each and the reader lets it run, as before), an alias bound to a literal or with blanks round the `=` (`$alias:h='gh'; h workflow run ...`, `$alias:h = (...)`, `Set-Alias h (...)` beside a string subexpression), `iex ('g'+'h wor'+...)`, `cmd /c (...)`, a file written by a cmdlet and then run (`Set-Content x.cmd '@gh workflow run ...'; .\x`), a second `environment` that is not on the line (`<the dev deploy> -f "$E"`), commands the reader does not read as a deploy (`gh release create`, `git push --tags`, `gh run rerun`, `gh api -X POST repos/o/r/dispatches`), and decision time that grows with the square of the command's words (800 words). 

A PowerShell line that checks whether the user is an administrator (CLDDEV-365), `([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(...)` with a literal `Administrators` or `Administrator` role, is not refused either, on a line that otherwise passes that PowerShell whitelist. `Get-TimeZone` and `whoami` are on the whitelist too. Beside any command off it, the line is read as before.

PowerShell text whose quoting is in doubt is read again (CLDDEV-366): crew reads a PowerShell command with a reader of its own, and in a few places it cannot be sure that a string or a comment ends where PowerShell ends it. The gate now also reads the text that follows each such place (`_ps_restarts` in `_promote_dispatch.py`), for the PowerShell tool and for a script a Bash line hands to PowerShell. The extra readings only add: whatever the ordinary reading finds or refuses stands. When a dispatch it cannot read shows up in one of them, or there is too much text to read again, the answer is could-not-tell, which blocks. An ordinary command with an odd quote after such a place still runs; if one is refused, run it in smaller parts. No config key.

A dispatch of a workflow file no declared deploy names, `--help`, a GET and
every command in a repo that declares no dispatch deploy pass untouched. The
committed map's dispatches are matched too while the map is dirty, and an
open incident turns each block into a skip row. A `requires` environment is judged by its NEWEST row for the sha in `.work/PROMOTIONS.md` (L-0665): a later failure revokes an earlier pass, a later pass clears an earlier failure. For an environment with a `github` entry
whose `shaInput` is set, both flavours also require that input once, as the
full lowercase HEAD of the judged tree (L-0648). The PowerShell tool is read the
same way (L-0664), python found by the shared `Resolve-CrewPython` probe; with
no python, a command naming `gh` with `workflow` or `dispatches` blocks when a
declared deploy names them too. Not seen: `curl`, a script file, `gh run
rerun`, a `gh alias` set by an earlier command, and symbolic refs (`--ref
<branch>`, `inputs[ref]=<branch>`), as T-0505 decided; a literal sha anywhere
in the command must still be the tree's HEAD.

So a clean worktree deploys while the main checkout is dirty, and a clean main
checkout cannot wave a dirty or wrong-sha worktree through. `.crew/verify.json`,
`.work/PROMOTIONS.md`, the approval markers and `.crew/.deploy-in-flight` are
read from the session's project directory on purpose - they are gitignored
per-checkout state that a fresh worktree lacks and a throwaway one could forge -
so an uncommitted change to the project's `.crew/verify.json` (edit, deletion,
untracked, or hidden by skip-worktree - compared with HEAD's copy) blocks too.
The directory the command runs in must also be clean. A command that changes
directory after it starts (`env -C` and `make -C` included), names two trees,
uses `--git-dir`, or puts `git` in a form the gate cannot read with certainty is
refused rather than guessed at (T-0505). When the gate blocks,
`/crew:promote` fixes the precondition it names; it never hands the owner the
command to run past the hook.

**Limitation: this enforcement lives in the session, not the repo.** All three
gates - `guard.sh`, `verify-gate.sh`, `promote-gate.sh` - are hooks that run
only inside a Claude Code session with the crew plugin active. A fresh
session that does not have the plugin installed - a teammate who skipped
setup, a different machine, any tool other than Claude Code - gets none of
these guarantees, even though `.crew/verify.json`, `.crew/STATUS.md`, and
this README are all still sitting in the repo looking fully configured.
Nothing here is durable across that boundary except the plugin being active.

`verify-gate.sh` then refuses to end a turn that deployed and recorded nothing.

What no hook can enforce: that `smoke`, `regression` and `verify` actually ran,
against the right environment, after the soak. A hook fires before a command and
after a turn; it cannot watch the middle. The row you append is a claim - which
is exactly why it must record failures too.

Two setup consequences. First, `.gitignore` must ignore `.crew/*` and `.work/`,
which is what keeps the approval marker out of the tree — an approval marker git
tracks dirties the tree, and the gate then blocks on the file the operator was
told to create. `.crew/.approved-*` is listed explicitly as documentation of
which file that is; measured with `git check-ignore`, deleting that line changes
nothing, because `.crew/*` already covers it and none of the negations re-admits
it. Its position relative to the un-ignore list is likewise not load-bearing.
(This paragraph previously said both were, and that the *gate* writes the marker.
The operator creates it; the file the gate writes is `.crew/.deploy-in-flight`.)
Write `.crew/*`, never `.crew/` — a trailing slash makes git refuse
to descend into the directory, and nothing can be re-included from a directory
git never entered, so `!.crew/codemap/`, `!.crew/endpoints.json` and
`!.crew/verify.json` all silently do nothing. Second, the rollback runbook needs
a literal `last verified: YYYY-MM-DD` line, because that is what the hook greps
for.

### Rules with no override

- **The sha must match across environments.** A rebuild between qa and production is a different artifact, and qa proved nothing about it.
- **`verify` runs after the soak.** Errors surface on the first real traffic, which arrives after the deploy finishes, not during it.
- **Every gated environment declares a rollback plan, or says why it does not need one.** A verified runbook inside 90 days, or `rollback: "none"` plus a `rollbackReason` - an absent key blocks the deploy. Production without a verified runbook is the one case with no override.
- **A failed gate is a stop.** Roll back or fix forward, then run the whole sequence again from gate 1. Never resume mid-sequence.

### Starting from nothing

Most legacy repos have a deploy script and no post-deploy proof at all. Build it in payoff order, not all at once: `smoke` for the environment you deploy to most; then `verify`, where even `grep -c ERROR` over the last ten minutes beats nothing because it turns "looks fine" into a number; then `regression` last, being the most expensive to build and the least useful until the first two are trustworthy.
