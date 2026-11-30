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
| Claude BLOCK 1 / Codex FIX 1 | Open. Must be fixed before merge. |
| Codex FIX 2, Claude FIX 2 | Open. Fix in this PR (they are regressions). |
| Codex FIX 3 | Open. Fix in this PR, or have the owner accept it (it causes false positives only, which is not a safety issue). |
| Codex FIX 4 | Open. The owner may accept it as a residual false positive. |
| Claude FIX 3 (CI) | Open. Must be fixed for CI to go green. |
| Claude NIT 4 | Optional. |
| Gaps that already existed | Follow-up ticket; not in this PR's scope. |

Review budget: 1 of 3 rounds used. The ledger round was not accepted; the owner decides.
