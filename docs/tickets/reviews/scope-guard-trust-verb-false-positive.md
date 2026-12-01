# Review record: scope-guard trust-verb false positive (PR #818, crew 1.3.208)

- **Ticket:** none. There is no Jira key for this fix. The crew ledger id used for the review is `scope-guard-trust-verb-false-positive`.
- **PR:** https://github.com/mbadali25/useful-claude-add-ons/pull/818, branch `fix/scope-guard-trust-verb-false-positive`
- **Reviewed SHA:** `84f3f58993b04207c3fa584daa30f6d7f620f0f3`. Base (merge-base with `origin/main`): `7725446a0c8c8b6c7cb1a3461517b9e08028cb31`. Bundle `7f1ff74f1705`, 16 files, tree clean.
- **Author:** `claude (config)`, meaning READ FROM CONFIG - no dispatch recorded.
- **Review date:** 2026-11-30
- **Overall verdict:** FINDINGS, NOT ready to merge. One BLOCK: the change lets through commands the old guard blocked, which is a security regression in a trust guard. CI is also red.

## Process

- `review_run.py --prepare`: `ELIGIBLE=codex kimi`, `VERIFY_MAP=read`, `SPECIALISTS=0` (the verification map was read and no rule matched, so no specialist was required).
- Verify gate: `VERIFY GATE: UNTRUSTED, not run - nothing was verified`. The gate asks for `verify_trust.py approve`, which only a person at a terminal may run. The reviewer did not run it, so the Codex round ran with `--allow-unverified` (`gate=UNVERIFIED`; this is recorded in review.json).
- Kimi did not run, because Codex answered (the probe returned `PROBE=ok`).

## Verdict per model

| Model | Role | Verdict |
|---|---|---|
| Codex `gpt-6.2-sol` (family gpt, independent) | crew review round 1 of 3 | FINDINGS: 0 BLOCK, 4 FIX, 0 NIT |
| Claude Opus 5.5 (same family as the author, so not independent) | adversarial old-vs-new comparison, in-process | FINDINGS: 1 BLOCK, 2 FIX, 1 NIT |

## Findings

Codex `gpt-6.2-sol` (verbatim):

1. FIX `plugin/crew/hooks/scripts/scope_guard.py:636`: "The filename exemption also applies when Python is explicitly executing the file. Python accepts script files with any extension." Repro: `python3 verify-trust.html $V`. The old guard refuses it; the new guard returns None. **Verified** in-process.
2. FIX `scope_guard.py:618`: "A dot inside a glob character class is mistaken for an extension separator." Repro: `python3 v*.p[!.] $V`. The old guard refuses it; the new guard allows it. **Verified.**
3. FIX `scope_guard.py:776`: "A PowerShell backtick escape is treated as Bash command substitution, newly blocking harmless commands." Repro (PowerShell): ``Write-Output *.py `hello` ``. The old guard allows it; the new guard blocks it. **Verified.**
4. FIX `scope_guard.py:624`: "The filename exemption stops at whitespace inside a quoted path." Repro: `cp "verify-trust guide.html" "$dst"` is still refused. **Verified.**

Claude Opus 5.5:

1. **BLOCK** `scope_guard.py:623-628,636` (`_names_another_file`). This is the same root cause as Codex finding 1, raised to BLOCK because it lets through attacks the old guard blocked. If a copy of the trust script is given any non-`.py` literal extension and its verb is a variable, the command is now allowed. Python runs a file whatever its extension. Each of these commands was blocked before this change and is allowed after it (**verified**, `trust_refusal` called in-process; none was run):
   - `python3 /tmp/verify_trust.txt $V`
   - `V=approve; python3 /tmp/verify-trust.bak $V`
   - `python3 ~/verify_trust.copy "$V"`
   - `cp .../verify_trust.py /tmp/verify_trust.txt; python3 /tmp/verify_trust.txt $V`
   - PowerShell: `& python /tmp/verify_trust.txt $v`, `& $py /tmp/verify-trust.bak $env:V`, `Invoke-Expression "python /tmp/verify_trust.txt $v"`, `iex "python verify_trust.txt $v"`

   The exemption should apply only when no interpreter in the segment takes that word as its script.
2. FIX `scope_guard.py:607-620` (`_may_name_python`). Only the last path part's extension is checked, so these commands are now allowed (blocked before, **verified**):
   - `python3 /tmp/v*.pyc $V` and `python3 /tmp/v*.pyz $V` (Python runs `.pyc` files and zipapps)
   - `python3 /tmp/.py/v* $V` and `python3 /tmp/x.pyd/v*t $V`
3. FIX `plugin/crew/README.md:402`. CI `check (3.12)` fails on the inline-code PowerShell example, because the link checker reads `[string](...)` as a link. Error, verbatim: `plugin/crew/README.md: relative link target does not resolve: $n.fields.parent.key`.
4. NIT `scope_guard.py:638`: `span =re.split(` is missing a space after `=`.

Gaps that already existed before this PR (both versions allow these; not regressions; for a follow-up): `python3 /tmp/v*.txt $V`, `python3 /tmp/v* $V`, `python3 - $V < /tmp/verify_trust.txt`, `cat /tmp/verify_trust.bak | python3 - $V`, `python (Get-ChildItem verify_t*.txt) $v`, and a PowerShell here-string holding the path, followed by `& python $s $v`.

## Claims checked

- **The 3 gaps the PR says it closes are real** (allowed by the old guard, blocked by the new; verified): a backtick verb (``python3 verify_t*.py `echo approve` ``), `.[p]y` (`python3 verify_t*.[p]y $V`), and `.$E` / `.${E}` (`python3 hooks/scripts/v*.$E $V`).
- **The intended false positives now pass** (verified): the Jira format loop, `ls docs/verify-trust-explained.html $X`, and `Copy-Item *.ps1 $dest`.
- **The sabotage controls go red** (verified in-process on scratch copies of the guard). With each of the two new mutations applied, the guard flips from BLOCK to allow on its target case, `glob-bracket-extension` and `name-backup-copy-variable`. The pytest run through `sabotage.py` was not repeated (inferred to match).
- **Tests:** `python -m pytest -q plugin/crew/tests/test_scope_guard_trust.py` gave `119 passed, 116 deselected`.

## CI at review time (`gh pr checks 818`)

`check (3.12)` **fail**, with the README link error quoted above. The Windows matrix, `crew-shell-matrix`, `test (3.12)`, `test (windows-latest)` and `check` were still pending. Everything else passed.

## Dispositions

| Finding | Disposition |
|---|---|
The reviewer left every finding open. The statuses below are the author's, after fix rounds 1 and 2. **The round 2 fixes have not been reviewed.**

| Finding | Status |
|---|---|
| Claude BLOCK 1 / Codex FIX 1 | Round 1 fixed the examples, but the independent review found more routes (BLOCK 1 below). Reworked in round 2. Stays open until it is independently reviewed. |
| Codex FIX 2, Claude FIX 2 | Examples fixed in round 1. Round 2 restores main's `.p` check. Not reviewed since. |
| Codex FIX 3 | Fixed in round 1 and kept in round 2. Not reviewed since. |
| Codex FIX 4 | Fixed in round 1 and kept in round 2, for a name held in one pair of quotes. Not reviewed since. |
| Claude FIX 3 (CI) | README example reworded in round 1. The link checker and CI have not been run on this head. |
| Claude NIT 4 | That line was replaced in round 1. |
| Gaps that already existed | Follow-up ticket; not in this PR's scope. |

Review budget: 1 of 3 rounds used. The ledger round was not accepted; the owner decides.

## Fix round 1 and the independent review

Round 1 is `273e081e6`, merged with main in `64a6288cf`. `689cec3eb` updated the mutation inventory. An independent review of `689cec3eb` (reading only, no ledger entry) gave a **BLOCK**:

1. **BLOCK:** the file-command exemption could be reached in ways main refuses: text in front of the command, misread wrapper options, a carriage return, unchecked options, and one command list for both shells.
2. **BLOCK:** four of the exemption's checks had no test that failed without them.
3. **FIX:** only the first word was checked for a variable, so a runner or tracer in front allowed wildcard forms main refuses.
4. **FIX:** ordinary copies and an echo with Markdown were newly refused.
5. **NIT:** the README and CHANGELOG overstated the exemption's safety, and this record was out of date.

A test-harness run on `689cec3eb` printed 720 passed and 12 skipped. It is **NOT A RESULT**: it used its own script instead of the lane's command, its two deselected tests were never confirmed to match, and it may have started provider or GitHub help commands. Sabotage and the old-versus-new comparison were not run on that head.

## Fix round 2 (2026-11-30, not reviewed)

| Finding | Change | Status |
|---|---|---|
| BLOCK 1 | `_plain_file_command` replaces the exemption helper. It judges the command as written, never a joined reading, against its own shell's list. An unknown tool gets no exemption. Each option is justified beside `_FILE_COMMAND_OPTIONS`. | Fixed, not reviewed |
| BLOCK 2 | See the next table. | Tests and mutations added. **The mutations have not been run.** |
| FIX 3 | `_wildcard_script_refusal` uses main's `.p` check. Only three exact property shapes are excepted. | Fixed, not reviewed |
| FIX 4 | The added extension checks count only where `_segment_runs` is true. | Fixed, not reviewed |
| NIT 5 | README, CHANGELOG, code map and this record updated. | Done, not reviewed |

| Old exemption check | What does its job now | Control (test id) |
|---|---|---|
| `_segment_runs` | the literal first word, on the shell's list | `command-list` |
| `_EMBEDDED_RUN_RE` | `_operand` must read every word | `word-reader-substitution`; the mutation uses `file-command-then-run` |
| `_FILE_COMMANDS` | `_FILE_COMMAND_OPTIONS`, one list per shell | `ps-given-a-bash-command` |
| the final `.py` check | `_names_another_file` | `extension-pyc`, `bare-name`, `name-in-a-directory` |

`_segment_runs` still decides where the added wildcard checks count. `ps-backtick-escape` is its control.

**Tests.** Before the fix, `test_scope_guard_trust_shapes.py` gave 67 failed and 48 passed. Two of those failures only showed that new code did not exist yet. Another, a variable inside an option, was a mistake in the test: main allows that order too. That case was corrected. A line-continuation case first labelled a control turned out to be a route. It showed that the exemption must be judged on the command as written. Ten cases, the corrected one included, were added or changed during the fix and never ran on the reviewed head, so they are labelled as draft cases and do not show what it allowed. After the fix, that file gave 124 passed and `test_scope_guard_readonly.py` gave 1241 passed. `test_scope_guard_trust.py` was **NOT RUN**: its helper starts the guard as a hook process, which this round did not allow. Its longest allowed PowerShell example was checked by reading only.

**Compared with main.**
- **Allowed, refused on main:** the listed file commands, and the three property shapes. An `Add-*` function can do anything with the property value it is given. Main already allows the same call with a plain variable.
- **Refused, allowed on main:** some wildcard forms before a variable or substitution, only where the guard can tell that something runs.

**What is left.** An alias, function or PATH entry that already exists can change what a listed name runs. Variables and wildcards in an allowed command are not expanded. Any listed Bash program may be given an option through one of them, so none is listed that has an option which runs a program. The guard checks text. It is not a sandbox.

**Not run:** the exact lane harness, sabotage, the comparison (its list of intended changes must be corrected first), another independent review, and CI. The PR is not ready to merge.
