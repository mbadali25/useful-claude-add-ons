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

Fix round 3 replaced the commands this section quoted with general descriptions (finding 7 of the third independent review): a record of guard gaps must not hand out working commands. The exact cases live in the test files, as must-block cases, and nowhere else. Whether to clean the earlier text out of git history or the PR is the owner's decision; nothing here did that.

Codex `gpt-6.2-sol` (paraphrased since fix round 3; the findings are unchanged):

1. FIX `plugin/crew/hooks/scripts/scope_guard.py:636`: the filename exemption also applied when an interpreter ran the file, and Python runs a script whatever its extension. The old guard refused such a command; the new one allowed it. **Verified** in-process.
2. FIX `scope_guard.py:618`: a dot inside a glob character class was read as the extension separator, so a pattern ending in a class allowed what the old guard refused. **Verified.**
3. FIX `scope_guard.py:776`: a PowerShell backtick escape was read as a Bash command substitution, newly refusing a harmless output command. **Verified.**
4. FIX `scope_guard.py:624`: the filename exemption stopped at a space inside a quoted path, so a copy of a quoted file name with a space was still refused. **Verified.**

Claude Opus 5.5:

1. **BLOCK** `scope_guard.py:623-628,636` (`_names_another_file`). The same root cause as Codex finding 1, raised to BLOCK because it let through what the old guard refused: a copy of the trust script under any non-Python literal extension, run by an interpreter (directly, after an assignment, after a copy step, or in PowerShell through the call operator or an expression cmdlet), with its verb in a variable. **Verified** with `trust_refusal` in-process; nothing was run. The exemption should apply only when no interpreter in the segment takes that word as its script.
2. FIX `scope_guard.py:607-620` (`_may_name_python`). Only the last path part's extension was checked, so wildcard paths ending in compiled or zipped Python extensions, or with a Python-named directory, were allowed (blocked before, **verified**).
3. FIX `plugin/crew/README.md:402`. CI `check (3.12)` failed on an inline-code PowerShell example, because the link checker read a cast followed by parentheses as a link.
4. NIT `scope_guard.py:638`: a missing space after `=`.

Gaps that already existed before this PR (both versions allow them; not regressions; for a follow-up): some wildcard script paths with no Python-like extension, a script fed on standard input from a copy, and a path computed by a PowerShell expression or held in a here-string before a call.

## Claims checked

- **The 3 gaps the PR says it closes are real** (allowed by the old guard, blocked by the new; verified): a backtick verb after a wildcard script, a bracket pattern extension, and a variable extension.
- **The intended false positives now pass** (verified): the Jira format loop, a listing of a file merely named after the trust script beside a variable, and a copy of PowerShell scripts by wildcard.
- **The sabotage controls go red** (verified in-process on scratch copies of the guard). With each of the two new mutations applied, the guard flips from BLOCK to allow on its target case, `glob-bracket-extension` and `name-backup-copy-variable`. The pytest run through `sabotage.py` was not repeated (inferred to match).
- **Tests:** `python -m pytest -q plugin/crew/tests/test_scope_guard_trust.py` gave `119 passed, 116 deselected`.

## CI at review time (`gh pr checks 818`)

`check (3.12)` **fail**, with the README link error described above. The Windows matrix, `crew-shell-matrix`, `test (3.12)`, `test (windows-latest)` and `check` were still pending. Everything else passed.

## Dispositions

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
| FIX 3 | `_wildcard_script_refusal` uses main's `.p` check. Three property shapes were excepted; the third review found two of them wider than claimed (fix round 3). | Superseded by fix round 3 |
| FIX 4 | The added extension checks count only where `_segment_runs` is true. The third review found that test too wide for assignments and text (fix round 3). | Superseded by fix round 3 |
| NIT 5 | README, CHANGELOG, code map and this record updated. | Done, not reviewed |

| Old exemption check | What does its job now | Control (test id) |
|---|---|---|
| `_segment_runs` | the literal first word, on the shell's list | `command-list` |
| `_EMBEDDED_RUN_RE` | `_operand` must read every word | `word-reader-substitution`; the mutation uses `file-command-then-run` |
| `_FILE_COMMANDS` | `_FILE_COMMAND_OPTIONS`, one list per shell | `ps-given-a-bash-command` |
| the final `.py` check | `_names_another_file` | `extension-pyc`, `bare-name`, `name-in-a-directory` |

`_segment_runs` still decides where the added wildcard checks count. `ps-backtick-escape` is its control.

**Tests.** Before the fix, `test_scope_guard_trust_shapes.py` gave 67 failed and 48 passed. Two of those failures only showed that new code did not exist yet. Another, a variable inside an option, was a mistake in the test: main allows that order too. That case was corrected. A line-continuation case first labelled a control turned out to be a route. It showed that the exemption must be judged on the command as written. Ten cases, the corrected one included, were added or changed during the fix and never ran on the reviewed head, so they are labelled as draft cases and do not show what it allowed. After the fix, that file gave 124 passed and `test_scope_guard_readonly.py` gave 1241 passed. `test_scope_guard_trust.py` was **NOT RUN**: its helper starts the guard as a hook process, which this round did not allow. Its longest allowed PowerShell example was checked by reading only.

**Compared with main** (as of round 2; round 3 below changes it).
- **Allowed, refused on main:** the listed file commands, and three property shapes.
- **Refused, allowed on main:** some wildcard forms before a variable or substitution, where the guard read that something runs. The third review found that reading too wide.

**What is left.** An alias, function or PATH entry that already exists can change what a listed name runs. Variables and wildcards in an allowed command are not expanded. Any listed Bash program may be given an option through one of them, so none is listed that has an option which runs a program. The guard checks text. It is not a sandbox.

**Not run:** the exact lane harness, sabotage, the comparison (its list of intended changes must be corrected first), another independent review, and CI. The PR is not ready to merge.

## Fix round 3 (2026-12-01, not reviewed)

The third independent review (reading only) gave a **BLOCK**: three BLOCKs, four FIXes and four NITs. The owner decided findings 2 and 3. Ways past the guard are described here in general terms only.

| Finding | Change | Status |
|---|---|---|
| 1 BLOCK: a wildcard copy operand could match the trust store | `_names_another_file` refuses the exemption when any operand's last part, literal or a `*`/`?` pattern, may match the store or its lock in any case (`_may_name_store`). Main's name check then applies. | Fixed, not reviewed |
| 2 BLOCK: the cast-property shape covered any `Add-*` command | Removed (owner: "Remove exception"). The field command is refused, as on main; its must-allow tests are now must-block. | Fixed, not reviewed |
| 3 BLOCK: Bash runs the bold "property" as code | The shape is PowerShell's alone (owner: "PowerShell only"). Both Bash must-allow cases are now must-block. | Fixed, not reviewed |
| 4 FIX: a pattern error could fail open on an older Python | Confirmed on Python 3.8.20: fnmatch raised on a reversed range and the trust check raised with it, which `off` and `report` modes allow. A reversed range, or any pattern fnmatch cannot read, now counts as possibly Python, and `decide` refuses in every mode when the trust check raises. | Fixed, not reviewed |
| 5 FIX: ordinary assignments and text were newly refused | `_segment_runs` judges a PowerShell assignment by what it assigns, treats a text-building method and a text command (`echo`, `Write-Output`) as text, and judges the command any substitution or block opens. Main's `.p` check is unchanged. | Fixed, not reviewed |
| 6 FIX: tests did not prove their names | Full-shape cases per shell, a Python-named property for each shape, and non-`.p` cases for each `_segment_runs` branch, each with a mutation. | Fixed, not reviewed |
| 7 FIX: this record published working commands | Replaced with general descriptions above. Cleaning git history or the PR is the owner's decision and was not done. | Fixed in this file; history untouched |
| NITs | README, CHANGELOG, this record, the shapes file header and the hook test docstring corrected; the broken table above repaired. | Done, not reviewed |

**Compared with main, after round 3.**
- **Allowed, refused on main:** the listed file commands naming a file that is neither Python nor the store, and the two PowerShell property shapes.
- **Refused, allowed on main:** a pattern or variable extension before a variable or substitution, where the guard reads that something runs, including inside a substitution in an `echo`.

**Mutations.** Fifteen were added, two were re-targeted from the removed shape to the kept ones, and one was re-anchored onto the new `try` in `decide`. The inventory went from 3607 to 3622.

**Runs (fix commit `8fb5303cb`, Windows, Python 3.14).**
- Before the fix, `test_scope_guard_trust_shapes.py` gave 30 failed and 139 passed: every failure a case labelled ROUTE or ADDED, every CONTROL passing. The three new hook cases failed too.
- After the fix: that file gave 169 passed. All eight `test_scope_guard*` guard files together (trust, shapes, readonly, guard, handoff, refresh-artifacts, spawns, wave) gave 1870 passed, 3 skipped and 1 failed. The failure was a Write-path handoff case under the sh flavour, with a refusal message other than the expected one. It passed on a rerun (14 passed), so it is recorded as intermittent, cause not established.
- Sabotage: every scope-guard row of `sabotage_trust.py` (56, the older rows included), through the committed `sabotage.py` functions, in a disposable clone of `8fb5303cb`: 56 of 56 went red, and the clone was clean afterwards.
- Python 3.8.20: the test setup cannot run there (it uses a `write_text` argument added in Python 3.10, which is older than this PR). A direct in-process check of seven cases on 3.8.20 matched the expected verdicts, and the guard at 341d7b196 raised on the reversed-range case there.

**Not run:** the exact lane harness, the old-versus-new comparison, CI, and another independent review. The PR is not ready to merge.

## Fix round 4 (2026-12-01, not reviewed)

The fourth independent review (reading only) gave a **FIX**: six FIX findings and four NITs. It found nothing wider than main beyond the owner's two shapes. It found that fix round 3 read "something runs" too narrowly: four kinds of command that 341d7b196 refused were allowed again, each with main's verdict. Ways past the guard are described here in general terms only.

| Finding | Change | Status |
|---|---|---|
| 1 FIX: a runner word split by quotes was not seen | `_runs_in_either_reading`: a segment runs when `_runs_by_segment` says so for the text as written or for the same text with its quotes deleted. | Fixed, not reviewed |
| 2 FIX: a text command piped to a shell "ran nothing" | `_command_kind` answers runs, text or nothing. A text segment (a text command, or a PowerShell string, value or text-building method) runs when a later segment of the same pipeline runs. A doubled pipe, a pipe with stderr and a newline after a pipe all read as a pipe. | Fixed, not reviewed |
| 3 FIX: a runner carried by a wrapper's option was skipped | `_wrapper_carries_command` reads every word in front of the command word: a runner name alone or as an option's value, and a variable or path as the split-string option's value. The value of `-u` is a variable's or user's name and is skipped. | Fixed, not reviewed |
| 4 FIX: a PowerShell string or variable in first position, and static calls | The string or value is text, so the pipeline rule covers it. `_PS_METHOD_RE` now reads a static call on a type held in a variable, and every such call is a run whatever its name. A static call on a literal type is unchanged; 341d7b196 allowed it too. | Fixed, not reviewed |
| 5 FIX: `_openers` restarted its quote state at every separator | `_openers` reads the whole reading once, carries quotes across separators and reads Bash's dollar-quoted string with its escape. A quote that never closes is not itself a run (an apostrophe in a comment is ordinary); the quote-deleted reading judges the same text with nothing hidden. | Fixed, not reviewed |
| 6 FIX: quadratic time on a line of many brackets | Each opened command is read from its first 32 words, with one lookup for a runner word past them; a command word past them counts as a run. `trust_refusal` judges each distinct reading once. A timed test holds it. | Half fixed (corrected in fix round 5): only for brackets that stand apart, one word each; see fix round 5 |
| NITs | A dot glued to its operand counts as a run in both shells. The uncovered branches have mutations. The Bash branch in `_opened_command_runs` was removed: the general rule already gave the same answer, so no mutation could fail on it. CHANGELOG wording corrected. The handoff test prints the exit code and stderr on failure. | Done, not reviewed |

`_segment_runs` and `_command_runs` no longer exist; `_runs_by_segment`, `_segment_kind` and `_command_kind` do their work.

**Compared with the earlier guards.** All 174 command cases in the shapes file were judged in-process by main (`7725446a0`), `341d7b196`, fix round 3 (`8d2af7e26`) and this round.
- Refused at `341d7b196` and allowed now: nine cases, all must-allow, none of which runs the wildcard word (assigned strings, a text-building method, a runner word inside a text command, a variable name after `-u`, and a string in front of a separate command).
- Refused on main and allowed now: the two PowerShell property shapes the owner kept, and the commands of the owner-approved narrow file-read and copy rule (a listed read or copy command naming a file that is neither Python nor the store). Corrected in fix round 5: this line first said "the two property shapes, nothing else", because the 174 cases left out the test lists that hold the file commands. Review 5 counted 20 such cases among the file's 196 literal cases; fix round 5 re-ran the comparison (below).
- Of the 32 must-block cases this round added, 12 were refused at `341d7b196` and allowed by fix round 3 (the regression), 13 were allowed by both, and 7 are controls that fix round 3 refused too. Main allows all 32.

**What this costs.** Reading the text with its quotes deleted exposes quoted text. A runner word inside brackets in quoted text, or in a string PowerShell assigns, is read as a run again, as `341d7b196` read it; a substitution inside single quotes is read as a run, which `341d7b196` did not do. A word that begins with `python` counts as a runner name wherever a runner is looked for, so a variable named that way after an option other than `-u` is read as one. None of these refuses anything unless the same segment also holds a wildcard word that may name a Python file, directly before a variable.

**What is left** (each allowed by main, `341d7b196`, fix round 3 and this round; measured in-process). The run answer reads text against a list of runner names. A command that runs its arguments or its input and is not on that list is not recognised: the builtin that evaluates a string, a wrapper that is not on the wrapper list in front of a variable command word, a command that is not a text command piped to a shell, and a static call on a literal type. Main's `.p` check does not depend on the run answer and still applies to all of them. Corrected in fix round 5: this list is not complete. Review 5 found more shapes, two of them refused at `341d7b196`; the full list is under fix round 5, "What is left".

**Mutations.** Twenty-nine were added and seven of fix round 3's were re-anchored onto the new functions. The inventory went from 3622 to 3651.

**Runs (fix commit `f463eac1c`, Windows, Python 3.14).**
- Before the fix, `test_scope_guard_trust_shapes.py` without the timed cases gave 35 failed and 202 passed. The Bash timed cases gave 4 failed and 1 passed: 14.0, 16.6 and 16.0 seconds for a 12,015-character line, and 138.9 seconds for a 36,015-character one.
- After the fix: that file gave 249 passed, the ten timed cases between 0.07 and 0.35 seconds each. A 160,000-character line of brackets took 4.3 seconds, and the time grew in step with the length. Corrected in fix round 5: that held only for brackets separated by spaces, the one form the timed test used. Brackets inside one long word still took the square of the word's length (review 5, finding 1).
- All eight `test_scope_guard*` guard files together, two workers: 1951 passed, 3 skipped, 0 failed. The intermittent handoff failure of fix round 3 did not recur, so its cause is still not established.
- Sabotage: every scope-guard row of `sabotage_trust.py` (85), through the committed `sabotage.py` functions, in a disposable clone of `f463eac1c`: 85 of 85 went red, and the clone was clean afterwards.

**Not run:** the exact lane harness, the full `sabotage.py`, Python 3.8, live shell behaviour, CI, and another independent review. No hook-driven case was added to `test_scope_guard_trust.py` for this round; the new cases are in-process. The PR is not ready to merge.

## Fix round 5 (2026-12-01, not reviewed)

The fifth independent review (reading, and in-process runs of four guards) gave a **FIX**. It found nothing wider than main apart from the exemptions the owner approved, and that a guard past its time limit fails closed. It found two things slower than main, three more run shapes that are allowed, and three wrong statements in this record and the CHANGELOG.

**Owner's decision, 2026-12-01.** This PR fixes findings 1 and 2 and corrects the documents. Findings 3 to 5 and the review's notes are not fixed here: each has main's verdict, and they go to a follow-up ticket (below). Ways past the guard are described here in general terms only.

| Finding | Change | Status |
|---|---|---|
| 1 FIX: brackets inside one word still cost the square of the word's length | `_segment_kind` reads at most `_OPENED_HEAD` (256) characters of a word after a bracket inside it. A longer rest is not read and counts as a run: could not tell. Each word of a segment is stripped once instead of once per bracket, and `_is_runner` remembers its answers, because every bracket asks about the same following words. | Fixed, not reviewed |
| 2 FIX: `_PS_METHOD_RE` tried a run of static members from every `::` | The variable's name takes each `::name` that follows it directly, and the member chain starts with a `.name` or an index, so every word has one reading. The pattern matches the same words: the old and new patterns agreed on 19,573,960 words (every word of up to 8 characters from an 8-character alphabet, and 400,000 random ones). | Fixed, not reviewed |
| 3 FIX: a backtick substitution as the command word | None. | Not fixed here; follow-up ticket |
| 4 FIX: text written to a file or a variable and run by a later command that is not piped to | None. | Not fixed here; follow-up ticket |
| 5 FIX: commands are split at a separator inside quotes or after an escape | None. | Not fixed here; follow-up ticket |
| Documents | Three statements corrected in place under fix round 4 above and in the CHANGELOG: the time claim, the comparison with main, and the "what is left" list. | Done, not reviewed |

**Time, in seconds, for the guard's decision** (in-process, one process per case, Windows, Python 3.14; main is `7725446a0`, fix round 4 is `789d3124f`). The hook's limit is 15 seconds, and a guard past it refuses.

| Command | main | fix round 4 | now |
|---|---|---|---|
| An upload of a 157,000-character JSON body in single quotes, Bash | 0.31 | 12.76 | 0.27 |
| The same body in double quotes, Bash | 0.31 | 14.10 | 0.28 |
| The same body in single quotes, PowerShell | 0.27 | 13.09 | 0.25 |
| An `echo` of one quoted 120,000-character word of calls | 0.24 | 29.53 | 0.13 |
| 40,000 parentheses glued into one word, before a wildcard word and a variable | 0.06 | 12.88 | 0.09 |
| A PowerShell variable and 5,000 static members (15,000 characters) | 0.04 | 3.15 | 0.02 |
| The same with 10,000 static members (30,000 characters) | 0.14 | 12.45 | 0.05 |
| 160,000 characters of words 256 long, each holding 128 brackets (the bounded reading's worst case) | 0.25 | 21.43 | 2.71 |

Review 5 measured 15.29 and 15.91 seconds for the two single-quoted uploads on fix round 4; the figures above are this round's own runs. Twelve more 60,000 to 160,000-character lines (glued parentheses, backticks, substitutions and braces, static members, words full of brackets, brackets standing apart) took 0.11 to 0.56 seconds now and 0.12 to 0.37 on main. The last row grows with the length of the line, not its square. It was the slowest input this round found, and it was not the worst case: review 6 found a slower shape, past the hook's limit (fix round 6 below, which also corrects the row's label).

**Compared with the earlier guards.** Five guards judged each case in-process: main, `341d7b196`, fix round 3 (`8d2af7e26`), fix round 4 (`789d3124f`) and this round. The cases: the 227 distinct commands in the shapes file (every list and parametrized case, built strings included), the 196 literal cases review 5 extracted from it, and the 85 cases review 5 wrote.
- Fix round 4 refused and this round allows: none. No case moved toward allow.
- Fix round 4 allowed and this round refuses: none among these cases. By design one kind does move that way: a word with a bracket more than 256 characters before its end now reads as a run (the fifth row of the table: allowed by fix round 4 given the time, refused now).
- Refused on main and allowed now: 19 of the 227 distinct commands. Two are the PowerShell property shapes the owner kept. Seventeen are commands of the owner-approved narrow file-read and copy rule: a listed read or copy command naming a file that is neither Python nor the store. Review 5 counted those as 20 of its 196 literal cases, because three commands appear in two test lists. Nothing else.
- Refused at `341d7b196` and allowed now: the same nine must-allow cases as in fix round 4.

**What this costs.** A word with a bracket more than 256 characters before its end is read as a run, in the text as written or with its quotes deleted. That refuses a command only when the same segment also holds a wildcard word that may name a Python file, directly before a variable. A large JSON body is such a word; the uploads in the table are allowed.

**What is left: known, not fixed in this PR, ticketed.** Each shape below runs, or may run, a file named by a wildcard word with no literal `.p` in it, with a variable where the verb goes. **Every one is allowed by main too**, so none is new in 1.3.208. The first, and some forms of the second, were refused by `341d7b196`, an earlier head of this branch; there fix rounds 3 to 5 refuse less than that head did and the same as main. The verdicts are review 5's, measured in-process; its 85 cases were re-run this round and gave the same answers as fix round 4. What a shell does with each shape is inferred: nothing was run in a shell. Main's `.p` check does not depend on the run answer, so a wildcard word holding a literal `.p` directly before a variable is still refused in these shapes (read from the code, not measured again this round). The fourth shape is the exception: there the variable is not directly after the wildcard word.
1. A backtick substitution as the command word, whose output names the interpreter (review 5, finding 3). The `$(...)` form of the same thing is refused.
2. Text that holds the run, written to a file or assigned to a PowerShell variable, and run by a later command of the same line that is not piped to (finding 4). Only a pipe links one segment's text to the next segment's run.
3. A separator inside quotes or after an escape (finding 5). The guard splits the command there, so the interpreter and the wildcard word land in different segments and neither runs alone. Allowed by all five guards.
4. A redirect, or an option terminator, between the wildcard word and the variable (review 5's note on adjacency). Both main's `.p` check and the added check look only at the word directly after the wildcard word. Allowed by all five guards, with a literal `.py` too.
5. A brace list that expands to a runner's name as the command word. Allowed by all five guards.
6. Text piped to an interpreter or scheduler that is not on the runner list. Allowed by all five guards.
7. The four shapes fix round 4 listed: the builtin that evaluates a string, an unlisted wrapper in front of a variable command word, a command that is not a text command piped to a shell, and a static call on a literal type. Allowed by all five guards.

The follow-up ticket is CLDDEV-157, "crew scope guard - close the remaining wildcard-named Python file, variable verb allow shapes". The owner split it out of this PR on 2026-12-01. (Until fix round 6 this paragraph said the ticket was drafted and had no id.) It starts after this PR lands. Also left, and not part of that ticket: a line of about 12,000 repeated trust names takes more than 20 seconds on main, `341d7b196` and now alike, and fails closed (review 5's note on main's own code).

**Mutations.** Four were added, one for each rule: the limit on what is read after a bracket, the "counts as a run" answer past that limit, the remembered runner answer, and the one-reading member pattern. `sabotage_trust.py` now holds 64 rows for 1.3.208. The inventory went from 3651 to 3655.

**Runs (fix commit `0326d29c3` and test commit `ccccad70e`, Windows, Python 3.14).**
- Before the fix (the guard at `789d3124f`, the final tests, each timed case in its own process): 18 of 30 failed. Glued brackets took 8.1 to 17.5 seconds, the JSON uploads 11.8 to 12.1, the quoted word of calls 28.1 to 30.1, the words full of brackets 5.0 to 5.4, and the static-member word 5.7 to 27.1. The twelve that passed were the ten older timed cases, one control, and the 15,000-character static-member word, which took 2.9 seconds on that run and 4.5 on an earlier one: that case alone does not hold the pattern, the 30,000-character one does.
- After the fix: 30 of 30 timed cases passed, each in its own process: under 0.5 seconds each, and 0.7 to 0.9 for the worst-case test. `test_scope_guard_trust_shapes.py` with `test_optin_inventory.py`, two workers: 289 passed.
- All eight `test_scope_guard*` guard files together, two workers: 1979 passed, 3 skipped, 0 failed. That run was on the tree of `0326d29c3`, before `ccccad70e` changed the sizes in two timed tests; the shapes file was run again after it (the 289 above).
- Sabotage: every scope-guard row of `sabotage_trust.py` (89), through the committed `sabotage.py` functions, in a disposable clone. On `0326d29c3`, 87 of 89 went red. The two that did not were faults in two timed tests, not in the guard. Fix round 4's row for the 32-word limit stayed green: this round made each word cheaper to read, so 6,000 brackets standing apart no longer took 3 seconds without that limit. This round's row for the 256-character limit timed out at 600 seconds: the test sized its word by the constant the mutation enlarges, and so built a word of a billion characters. Both tests were corrected in `ccccad70e`, which leaves the guard unchanged (16,000 brackets; the sizes written out). On that commit those two rows and the five other rows for the word and character limits and the member pattern were run again: 7 of 7 went red. The other 82 rows were not run again on `ccccad70e`. The clone was clean after each run.

**Not run:** the exact lane harness, the full `sabotage.py`, Python 3.8, live shell behaviour, CI, and another independent review. No hook-driven case was added for this round; the new cases are in-process, so the hook's 15-second limit itself was not exercised. The PR is not ready to merge.

## Fix round 6 (2026-12-02, not reviewed)

The sixth independent review (reading only: no test and no Python ran) gave a **FIX (small)**. It confirmed findings 1 and 2 of review 5 as fixed and that the 256-character limit cannot turn a refusal into an allow. It found a sabotage row that was red for the wrong reason, one input shape slower than the "worst case" above, and three document nits. Jira: this PR is CLDDEV-153; the follow-up ticket is CLDDEV-157.

| Finding | Change | Status |
|---|---|---|
| FIX 1: the row "a command a substitution opens is not read" replaced its anchor with `if not raws:`, a name fix round 5 removed, so the mutated guard raised `NameError` | The replacement is `if not words:`, the change the row describes. Every row of `sabotage_trust.py` was then scanned for the same fault (below). | Fixed, not reviewed |
| FIX 2: brackets glued into a few words all read the same following words, so one long word after them is read once for each bracket | `_OPENED_CHARS` (500,000): the openers of one reading read at most that many characters of words between them. Past it an opener is not read and its segment counts as a run: could not tell. A word that strips to nothing is not counted, because it is not read. | Fixed, not reviewed |
| NIT 1: the follow-up ticket had no id | CLDDEV-157 is cited in the CHANGELOG, the crew README and the paragraph above. | Done |
| NIT 2: "17 seconds at 30,000 characters" matched no measurement | The CHANGELOG now gives the three measured figures for fix round 4's guard: 12.45 seconds (fix round 5's run), 18.39 (review 5's) and 19.09 (this round's). | Done |
| NIT 3: review 6 said the committed documents had CRLF line ends before and after fix round 5 | Not confirmed, and nothing was changed for it. See "Line ends" below. | Checked |

**Why the limit is counted over the whole reading and not for each segment.** Review 6 suggested a memo for each (next word, head) pair, or a limit for each segment. Both were measured against fix round 5's guard first. Brackets with a head each (`(A=(A=`) read different words every time, so a memo does not help them: 6.65 seconds. The same shape spread over ten segments of one line took 14.63 seconds, and a limit for each segment would be spent again in each. So one count is kept for the reading (`_runs_by_segment` makes it, `_segment_kind` takes from it). 500,000 was chosen from the slowest word found, a PowerShell member chain: at 8,000,000 that word took 12.7 seconds, at 1,000,000 about 1.7, at 500,000 about 0.8 to 1.4.

**Time, in seconds, for the guard's decision** (in-process, one process per case, Windows, Python 3.14; main is `7725446a0`, fix round 5 is `3557d00c3`, now is `4e0993017`). Each line is about 158,000 characters. Fix round 5's column was timed before a restart of the machine and the other two after it, when main itself ran about twice as slowly, so compare a row's size, not its last digit.

| Command | main | fix round 5 | now |
|---|---|---|---|
| 31 words of 256 brackets, then a plain word of 150,000 characters, Bash | 0.26 | 22.58 | 0.31 |
| The same, PowerShell | 0.28 | 22.51 | 0.28 |
| The same, the long word a PowerShell variable | 0.29 | over 120 (stopped) | 0.46 |
| The same, the long word a PowerShell member chain | 0.44 to 0.69 | over 120 (stopped) | 1.30 to 1.36 |
| The same, the long word a PowerShell index chain | 0.50 | over 130 (stopped) | 0.86 |
| The first row with a wildcard word and a variable after it | 0.25 | 20.02, allowed | 0.27, refused |
| A head on each bracket (`(A=`), then the long word | 0.28 | 6.65 | 0.34 |
| The shape in ten segments, each long word 7,000 characters | 0.34 | 14.63 | 0.35 |
| `env -S` glued to a long value, after the bracket words | 0.25 | 25.80 | 0.29 |
| Words of 128 brackets and text (fix round 5's last row) | 0.48 | 2.71 | 0.39 |
| 80,000 brackets standing apart | 0.46 to 0.48 | 1.01 | 0.97 to 1.11 |
| Bracket words alone, in twenty segments | 0.39 to 0.42 | 2.08 | 2.34 to 2.40 |

The last row is the slowest line found this round, and this round does not change it: those words strip to nothing, so nothing is read and nothing is counted, and what is left is the fixed cost of each bracket. It grows with the length of the line. **It is the slowest found, not a proven limit**, and fix round 5's label "the bounded reading's worst case" was wrong in the same way. Every other line of the 48 timed took 0.03 to 1.36 seconds now and 0.03 to 0.87 on main. With the hook's limit at 15 seconds, rows 1 to 6 and 9 here were past it on fix round 5, where the hook refuses, and row 8 was within half a second of it.

**Compared with the earlier guards.** Six guards judged each case in-process: main, `341d7b196`, fix rounds 3, 4 and 5, and this round. The cases: the shapes file's 227 distinct commands (collected twice, from the list fix round 5 kept and from the file now; the two lists are the same), the 196 literal cases and 85 written cases of review 5, and 90 commands of review 6's shapes built for this round and sized so every guard reads them quickly: 825 rows.
- Fix round 5 refused and this round allows: none. Fix round 4 refused and this round allows: none. No guard raised.
- Fix round 5 allowed and this round refuses: 22, all among the 90 new commands. For each, the openers would read more than 500,000 characters without the limit, counted by the guard's own rule; none is unexplained. The sixth row of the table above moves the same way.
- Refused on main and allowed now: the same 19 of the 227 distinct commands as in fix round 5.
- Refused at `341d7b196` and allowed now: the same nine must-allow cases, and two of the 90 new commands, which fix rounds 3, 4 and 5 allow too.

**What this costs.** Once the openers of a command have read 500,000 characters of words, every later segment that holds an opener reads as a run, in the text as written or with its quotes deleted. That refuses a command only when such a segment also holds a wildcard word that may name a Python file, directly before a variable. A segment with no opener is read as before. The 157,000-character JSON uploads are still allowed.

**Mutations.** Three were added, one for each rule: the limit itself, the "counts as a run" answer past it, and the one count for all segments of a reading. The call-operator row's anchor follows the new `_segment_kind` call. `sabotage_trust.py` holds 67 rows for 1.3.208 and 207 in all. The inventory went from 3655 to 3658. The first full run of the rows found that this round's limit had emptied one of fix round 5's: the row that removes the remembered runner answer stayed green, because its timed test (words full of brackets) now stops at the limit and is fast without the memo. Review 6 had called that row weak, as one told by time alone. It now targets a test that counts: a word is worked out as a runner once, however many openers ask (`test_a_word_is_worked_out_as_a_runner_once_for_all_openers`, added in the round's third commit; the guard is unchanged there).

**The scan for stale rows.** Each of the 207 mutations was applied in memory: its anchor must be present, the mutated file must compile, and it must introduce no undefined name. Before this round's fix the scan named the `raws` row. It names two others, and both are false alarms, read by hand: each mutation returns before the line that uses the name. The scan is static. Whether each row is red on a failed assertion or on an error is told only by running it, and that run was made after this record was committed; its result is in the fix round's note, not here.

**Line ends.** Review 6 counted a carriage return on every line of the CHANGELOG, the crew README and the code map file, before and after fix round 5. A byte count of the same blobs (`789d3124f` and `3557d00c3`) and of the working copies finds none: all four documents this PR edits are LF only. The review's count came from `grep -c` with a carriage-return pattern inside a command substitution in Git Bash, which counts every line of any input there (two lines of plain text count as 2). This record never made a statement about line ends, so there was nothing to correct in it.

**Runs before this record was committed (code commit `4e0993017`, Windows, Python 3.14).**
- Before the fix: the rows of the table above, on fix round 5's guard.
- After the fix: 43 of 43 timed cases passed, each in its own process, on the tree that became `4e0993017`. The new ones took 0.07 to 0.32 seconds, and 0.96 for the member-chain word; the threshold is 3 seconds.
- ruff and pylint (10.00) on the three changed Python files: no finding. `optin_inventory.py --check`: current.

**Not run when this was written:** the eight `test_scope_guard*` files together, any sabotage row, and the repo checkers. They were run after the last commit of the round, as the owner asked, so their results are in the fix round's note and not in this record. **Not run at all:** the exact lane harness, the full `sabotage.py`, Python 3.8, live shell behaviour, CI, and another independent review. The new cases are in-process, so the hook's 15-second limit itself was not exercised. The PR is not ready to merge.
