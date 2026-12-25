"""The crew 1.0 T1 review-fix mutations, appended to `sabotage.py`'s
MUTATIONS. Kept apart only because `sabotage.py` sits at `.pylintrc`'s
max-module-lines; the runner, its restore guarantees and its reporting are
all `sabotage.py`'s. Run that file, not this one.
"""
import os

CREW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REVIEW_DOC = os.path.join(CREW, "commands", "review.md")
REVIEW_VERDICT = os.path.join(CREW, "hooks", "scripts", "review_verdict.py")
REVIEW_LEDGER = os.path.join(CREW, "hooks", "scripts", "review_ledger.py")
REVIEW_RUN = os.path.join(CREW, "hooks", "scripts", "review_run.py")
REVIEW_PATCH = os.path.join(CREW, "hooks", "scripts", "review_patch.py")
REVIEW_PROMPT = os.path.join(CREW, "hooks", "scripts", "review_prompt.py")
MERGED_MAIN = os.path.join(CREW, "hooks", "scripts", "merged_main.py")
REVIEW_GATE = os.path.join(CREW, "hooks", "scripts", "review_gate.py")
REVIEW_METRICS = os.path.join(CREW, "hooks", "scripts", "review_metrics.py")
REVIEW_LIMIT = os.path.join(CREW, "hooks", "scripts", "review_limit.py")
CREW_TICKET = os.path.join(CREW, "hooks", "scripts", "crew_ticket.py")
REVIEW_DELTA = os.path.join(CREW, "hooks", "scripts", "review_delta.py")
CREW_AUTOPILOT = os.path.join(CREW, "hooks", "scripts", "crew_autopilot.py")
CREW_STATE = os.path.join(CREW, "hooks", "scripts", "crew_state.py")
CREW_STATUS = os.path.join(CREW, "hooks", "scripts", "crew_status.py")
SCOPE_BASE = os.path.join(CREW, "hooks", "scripts", "scope_base.py")
_PIN = "tests/test_review_delta_pinned.py::"
_SB = "tests/test_scope_base.py::"
_D = "tests/test_review_delta.py::"
_AP = "tests/test_crew_autopilot.py::"
_PT = "tests/test_provider_table.py::"
_SF = "tests/test_review_run_same_family.py::"
_RL = "tests/test_review_ledger.py::"
_RS = "tests/test_review_status.py::"
REVIEW_STATUS = os.path.join(CREW, "hooks", "scripts", "review_status.py")

_SP = "tests/test_review_prepare.py::"
REVIEW_FIX_MUTATIONS = (
    # The T1 review-fix round. Each was also run by hand against the tracked
    # file, restored from a scratch copy with `cp` and confirmed with `diff`.
    (
        # The exclude pathspec back on `git add`: exit 1 in every repo that
        # gitignores `.work/`, this one included -- no bundle can be built.
        "the bundle stages with a .work exclude pathspec again",
        REVIEW_PATCH,
        '        _run(root, ["add", "-A", "--", "."], env=env)\n',
        '        _run(root, ["add", "-A", "--", "."] + _EXCLUDE_SPEC, env=env)\n',
        ("tests/test_review_patch.py::"
         "test_gitignored_work_dir_still_builds_a_bundle"),
    ),
    (
        # The patch diff reads .work again: entries already in the copied
        # index, or committed at the base, reach the bundle and its hash.
        "the bundle diff no longer excludes .work",
        REVIEW_PATCH,
        '        patch = _run_raw(root, ["diff"] + _DIFF_FLAGS + [tree, working_tree] + only)\n',
        '        patch = _run_raw(root, ["diff"] + _DIFF_FLAGS + [tree, working_tree])\n',
        ("tests/test_review_patch.py::"
         "test_work_entries_already_in_the_index_stay_out_of_the_bundle"),
    ),
    # T-0092 (crew 1.0.54): generated graphify-out/ leaves the bundle. Each
    # was run by hand against the tracked file, restored with `git checkout`.
    (
        # The diffs read graphify-out/ again: a reviewer is handed ~120 parts
        # of generated JSON and the Claude fallback comes back INCOMPLETE.
        "the bundle diff no longer excludes graphify-out",
        REVIEW_PATCH,
        '_EXCLUDE_SPEC = [":(exclude).work", ":(exclude)graphify-out"] + '
        'crew_ticket.bookkeeping_excludes()\n',
        '_EXCLUDE_SPEC = [":(exclude).work"] + crew_ticket.bookkeeping_excludes()\n',
        ("tests/test_review_patch.py::"
         "test_generated_graph_dir_is_excluded_and_says_so"),
    ),
    (
        # The manifest stops naming graphify-out/: a reviewer reads a bundle
        # with the graph left out and nothing records that it was.
        "the manifest stops saying graphify-out is excluded",
        REVIEW_PATCH,
        'EXCLUDED = (".work/", "graphify-out/") + crew_ticket.CREW_BOOKKEEPING_PATHS\n',
        'EXCLUDED = (".work/",) + crew_ticket.CREW_BOOKKEEPING_PATHS\n',
        ("tests/test_review_patch.py::"
         "test_generated_graph_dir_is_excluded_and_says_so"),
    ),
    # T-0068: crew's own bookkeeping (crew_ticket.CREW_BOOKKEEPING_PATHS)
    # leaves the bundle, so the gate's record, a metrics row or the scope
    # base written after acceptance never stales the receipt (TSS-510).
    (
        "bookkeeping enters the bundle",
        REVIEW_PATCH,
        '_EXCLUDE_SPEC = [":(exclude).work", ":(exclude)graphify-out"] + '
        'crew_ticket.bookkeeping_excludes()\n',
        '_EXCLUDE_SPEC = [":(exclude).work", ":(exclude)graphify-out"]\n',
        ("tests/test_review_patch.py::"
         "test_bookkeeping_never_enters_the_bundle"),
    ),
    (
        "bookkeeping written after acceptance stales the receipt",
        REVIEW_PATCH,
        '_EXCLUDE_SPEC = [":(exclude).work", ":(exclude)graphify-out"] + '
        'crew_ticket.bookkeeping_excludes()\n',
        '_EXCLUDE_SPEC = [":(exclude).work", ":(exclude)graphify-out"]\n',
        ("tests/test_review_ledger.py::"
         "test_bookkeeping_written_after_acceptance_keeps_the_receipt"),
    ),
    (
        "the bundle exclusion is not root-anchored",
        REVIEW_PATCH,
        '_EXCLUDE_SPEC = [":(exclude).work", ":(exclude)graphify-out"] + '
        'crew_ticket.bookkeeping_excludes()\n',
        '_EXCLUDE_SPEC = [":(exclude).work", ":(exclude)graphify-out"] + '
        '[s.replace("top,glob)", "glob)**/") for s in crew_ticket.bookkeeping_excludes()]\n',
        ("tests/test_review_patch.py::"
         "test_a_crew_content_path_still_enters_the_bundle"),
    ),
    # Review of 514ca132, FIX 3: a PR that commits a file crew READS as a
    # trust input must reach the reviewer; only ticket-flow bookkeeping is
    # left out of the bundle.
    (
        "a committed incident file leaves the bundle",
        CREW_TICKET,
        '    ".crew/metrics.jsonl",                # crew_metrics.py:139 (`/crew:done` step 2)\n',
        '    ".crew/metrics.jsonl",                # crew_metrics.py:139 (`/crew:done` step 2)\n'
        '    ".crew/incident.json",\n',
        ("tests/test_review_patch.py::"
         "test_a_committed_crew_trust_input_is_in_the_bundle[.crew/incident.json]"),
    ),
    (
        "a committed tfplan summary leaves the bundle",
        CREW_TICKET,
        '    ".crew/metrics.jsonl",                # crew_metrics.py:139 (`/crew:done` step 2)\n',
        '    ".crew/metrics.jsonl",                # crew_metrics.py:139 (`/crew:done` step 2)\n'
        '    ".crew/tfplan/**",\n',
        ("tests/test_review_patch.py::"
         "test_a_committed_crew_trust_input_is_in_the_bundle[.crew/tfplan/x.json]"),
    ),
    (
        "a committed handoff leaves the bundle",
        CREW_TICKET,
        '    ".crew/metrics.jsonl",                # crew_metrics.py:139 (`/crew:done` step 2)\n',
        '    ".crew/metrics.jsonl",                # crew_metrics.py:139 (`/crew:done` step 2)\n'
        '    ".crew/handoffs/**",\n',
        ("tests/test_review_patch.py::"
         "test_a_committed_crew_trust_input_is_in_the_bundle[.crew/handoffs/x.md]"),
    ),
    (
        # Round-2 review of 1292b863: guard.log goes back to judged state, so
        # a scope refusal written after the bundle stales the receipt.
        "a guard.log row stales the bundle",
        CREW_TICKET,
        '    ".crew/guard.log",                    # scope_guard.py:126, crew_guards.py:346\n',
        "",
        ("tests/test_review_patch.py::"
         "test_a_guard_log_row_never_enters_the_bundle"),
    ),
    (
        "the manifest stops naming the bookkeeping exclusions",
        REVIEW_PATCH,
        'EXCLUDED = (".work/", "graphify-out/") + crew_ticket.CREW_BOOKKEEPING_PATHS\n',
        'EXCLUDED = (".work/", "graphify-out/")\n',
        ("tests/test_review_patch.py::"
         "test_bookkeeping_never_enters_the_bundle"),
    ),
    (
        # The prompt stops naming the excluded paths: a reviewer can report
        # CLEAN on a bundle without knowing anything was left out of it.
        "the review prompt stops naming the excluded paths",
        REVIEW_PROMPT,
        ('    if isinstance(excluded, list) and all(isinstance(p, str) and p.strip() for p in excluded):\n'
         '        out.append("  excluded (never in the bundle): "\n'
         '                   + (", ".join(excluded) if excluded else "none"))\n'
         '    else:\n'
         '        out.append("  excluded: not recorded by this manifest (unknown)")\n'),
        "    pass\n",
        ("tests/test_review_prompt.py::"
         "test_build_names_the_excluded_paths"),
    ),
    (
        # T-0099: an empty exclusion list collapses into the unknown line, so a
        # manifest that says "nothing was left out" reads as one that cannot say.
        "an empty exclusion list prints as unknown",
        REVIEW_PROMPT,
        "    if isinstance(excluded, list) and all(isinstance(p, str) and p.strip() for p in excluded):\n",
        "    if excluded and isinstance(excluded, list) and all(isinstance(p, str) and p.strip() for p in excluded):\n",
        ("tests/test_review_prompt.py::"
         "test_an_empty_exclusion_list_is_not_reported_as_unknown"),
    ),
    (
        # T-0099 rounds 1-2: a blank entry passes as a path, so `[""]` or
        # `[" "]` prints a blank known list instead of the unknown line.
        "a blank exclusion entry reads as a known list",
        REVIEW_PROMPT,
        "    if isinstance(excluded, list) and all(isinstance(p, str) and p.strip() for p in excluded):\n",
        "    if isinstance(excluded, list) and all(isinstance(p, str) for p in excluded):\n",
        ("tests/test_review_prompt.py::"
         "test_a_malformed_exclusion_value_reads_as_unknown"),
    ),
    (
        # An older round's result lands after a later round was reserved.
        "the ledger records a result for a round that is not the latest",
        REVIEW_LEDGER,
        "        if row is not rounds[-1]:\n",
        "        if False:\n",
        ("tests/test_review_ledger.py::"
         "test_record_an_older_round_while_a_later_one_is_reserved_is_refused"),
    ),
    (
        # A result moves the ledger off NEEDS_REPLAN.
        "the ledger lets a result change NEEDS_REPLAN",
        REVIEW_LEDGER,
        "        if data.get(\"state\") == NEEDS_REPLAN:\n"
        "            raise LedgerError(f\"{ticket} is {NEEDS_REPLAN}; no review result",
        "        if False:\n"
        "            raise LedgerError(f\"{ticket} is {NEEDS_REPLAN}; no review result",
        ("tests/test_review_ledger.py::"
         "test_record_after_needs_replan_is_refused_even_for_the_latest_round"),
    ),
    (
        # A Claude result completes a Codex reservation.
        "the ledger records a result from an unreserved reviewer",
        REVIEW_LEDGER,
        "        if recording != reserved_for:\n",
        "        if False:\n",
        ("tests/test_review_ledger.py::"
         "test_claude_result_cannot_complete_a_codex_reservation"),
    ),
    (
        # Parts are never checked: an emptied part still reads CLEAN and the
        # receipt binds the untouched tree hash.
        "the review round no longer checks the bundle parts",
        REVIEW_RUN,
        "    extra_reasons = list(extra_reasons) + list(tree_reasons) + bundle_problems(manifest)\n",
        "    extra_reasons = list(extra_reasons) + list(tree_reasons)\n",
        ("tests/test_review_receipt.py::"
         "test_truncated_bundle_parts_are_incomplete_and_mint_no_receipt"),
    ),
    (
        # Unreadable Codex event lines are skipped again.
        "an unparseable Codex event line is ignored",
        REVIEW_VERDICT,
        "            if error is None:\n"
        "                error = f\"unparseable Codex event line",
        "            if False:\n"
        "                error = f\"unparseable Codex event line",
        ("tests/test_review_verdict.py::"
         "test_codex_final_message_an_unparseable_event_line_is_an_error"),
    ),
    (
        # The pre-fix finding regex: empty fields read as a finding.
        "a finding with empty fields is FINDINGS again",
        REVIEW_VERDICT,
        "_FINDING = re.compile(rf\"^(BLOCK|FIX|NIT)\\|{_FIELD}\\|{_FIELD}\\|.*\\S.*$\")\n",
        "_FINDING = re.compile(r\"^(BLOCK|FIX|NIT)\\|[^|]+\\|.+$\")\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_finding_with_an_empty_or_missing_field_is_incomplete"),
    ),
    (
        # Code fences tolerated again.
        "a code fence in reviewer output is skipped",
        REVIEW_VERDICT,
        "        if not line:\n            continue\n        if line == CLEAN:\n",
        "        if not line or line.startswith(\"```\"):\n            continue\n"
        "        if line == CLEAN:\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_code_fence_is_incomplete"),
    ),
    (
        # The bundle base back to the default-branch merge-base.
        "--prepare bundles from the merge-base instead of the ticket start",
        REVIEW_RUN,
        '    code, out = _run_tool("scope_base.py", "--root", root_arg, "--base", ticket)\n',
        '    code, out = _run_tool("scope_base.py", "--root", root_arg, "--base", "HEAD")\n',
        ("tests/test_review_base.py::"
         "test_review_base_comes_from_scope_base_first"),
    ),
    (
        # Codex round-2 BLOCK, the whole pre-fix acceptance restored: the
        # latest COMPLETED round is accepted, whatever the state.
        "--accept takes an older round and leaves NEEDS_REPLAN",
        REVIEW_LEDGER,
        "        if data.get(\"state\") == NEEDS_REPLAN:\n"
        "            raise LedgerError(f\"{ticket} is {NEEDS_REPLAN}; no acceptance changes that \"\n"
        "                              \"state, only an approved successor plan continues\")\n"
        "        rounds = data.get(\"rounds\", [])\n"
        "        if not rounds:\n"
        "            raise LedgerError(\"no review round to accept\")\n"
        "        row = rounds[-1]\n"
        "        if row.get(\"status\") != \"completed\":\n",
        "        rounds = [r for r in data.get(\"rounds\", []) if r.get(\"status\") == "
        "\"completed\"]\n"
        "        row = rounds[-1]\n"
        "        if False:\n",
        ("tests/test_review_receipt.py::"
         "test_accept_an_older_round_after_needs_replan_is_refused"),
    ),
    (
        # Only the NEEDS_REPLAN refusal gone: round 2's FINDINGS is the most
        # recent completed round, so nothing else stops it.
        "--accept ignores NEEDS_REPLAN",
        REVIEW_LEDGER,
        "        if data.get(\"state\") == NEEDS_REPLAN:\n"
        "            raise LedgerError(f\"{ticket} is {NEEDS_REPLAN}; no acceptance",
        "        if False:\n"
        "            raise LedgerError(f\"{ticket} is {NEEDS_REPLAN}; no acceptance",
        ("tests/test_review_receipt.py::"
         "test_accept_the_latest_findings_round_once_it_is_needs_replan_is_refused"),
    ),
    (
        # Only the most-recent rule gone: round 1 accepted under a reserved
        # round 2, with the state still IN_REVIEW.
        "--accept takes the latest completed round, not the latest round",
        REVIEW_LEDGER,
        "        row = rounds[-1]\n        if row.get(\"status\") != \"completed\":\n",
        "        row = [r for r in rounds if r.get(\"status\") == \"completed\"][-1]\n"
        "        if False:\n",
        ("tests/test_review_receipt.py::"
         "test_accept_an_older_round_while_a_later_one_is_reserved_is_refused"),
    ),
    (
        # Codex round-2 BLOCK, the pre-fix result restored: a manifest with
        # no parts reports no problems. (Disabling the guard alone stays
        # green -- the whole-bundle hash then catches it -- so the mutation
        # returns the empty list the pre-fix loop did.)
        "a manifest with no parts is checked by nothing",
        REVIEW_RUN,
        "        return [\"the manifest lists no bundle parts",
        "        return [] and [\"the manifest lists no bundle parts",
        ("tests/test_review_receipt.py::"
         "test_empty_parts_manifest_is_incomplete_and_mints_no_receipt"),
    ),
    (
        # A dropped part with bundle_sha256 rewritten to match what is left.
        "the part byte total is not compared with patch_bytes",
        REVIEW_RUN,
        "    if not problems and total != manifest.get(\"patch_bytes\"):\n",
        "    if False:\n",
        ("tests/test_review_receipt.py::"
         "test_dropped_part_with_a_rewritten_bundle_hash_is_incomplete"),
    ),
    (
        # 0.20.18: the 1a16af5f rule back -- the final round's FINDINGS set
        # NEEDS_REPLAN on record, so the owner can never accept them.
        "final-round FINDINGS set NEEDS_REPLAN again",
        REVIEW_LEDGER,
        "        else:\n            data[\"state\"] = REVIEWED\n",
        "        elif number >= BUDGET:\n            data[\"state\"] = NEEDS_REPLAN\n"
        "        else:\n            data[\"state\"] = REVIEWED\n",
        ("tests/test_review_receipt.py::"
         "test_accept_the_final_rounds_findings_writes_a_receipt"),
    ),
    (
        # --accept a second time on the same round rewrites who and when.
        "--accept takes the same round twice",
        REVIEW_LEDGER,
        "        if receipt.get(\"round\") == row[\"round\"]:\n",
        "        if False:\n",
        ("tests/test_review_receipt.py::"
         "test_accept_the_same_round_twice_is_refused"),
    ),
    (
        # --reject moves an ACCEPTED or NEEDS_REPLAN ticket.
        "--reject changes an ACCEPTED or NEEDS_REPLAN ticket",
        REVIEW_LEDGER,
        "        if data.get(\"state\") in (NEEDS_REPLAN, ACCEPTED):\n",
        "        if False:\n",
        ("tests/test_review_receipt.py::"
         "test_reject_is_refused_and_changes_nothing"),
    ),
    (
        # T2 fix round: every refused reservation after NEEDS_REPLAN writes
        # another `refused` entry again.
        "a reservation after NEEDS_REPLAN writes the ledger",
        REVIEW_LEDGER,
        "        if data.get(\"state\") == NEEDS_REPLAN:\n            return None, exhausted\n",
        "",
        ("tests/test_review_ledger.py::"
         "test_reserve_after_needs_replan_is_refused_without_writing"),
    ),
    (
        # An older round's receipt outlives a later round's verdict.
        "--check-receipt ignores rounds after the receipt's",
        REVIEW_LEDGER,
        "    if not isinstance(latest, dict) or latest.get(\"round\") != receipt.get(\"round\"):\n",
        "    if False:\n",
        ("tests/test_review_receipt.py::"
         "test_check_receipt_fails_when_a_later_round_exists"),
    ),
    (
        # A receipt stands on a NEEDS_REPLAN ticket.
        "--check-receipt ignores NEEDS_REPLAN",
        REVIEW_LEDGER,
        "        return False, f\"{ticket} is {NEEDS_REPLAN}; no receipt stands\"\n",
        "        pass\n",
        ("tests/test_review_receipt.py::"
         "test_check_receipt_fails_once_needs_replan_even_on_the_latest_clean_round"),
    ),
    (
        # The latest round's verdict is not read (L-0510: through receipt_stands).
        "--check-receipt does not read the latest round's verdict",
        REVIEW_LEDGER,
        "    if not receipt_stands(receipt, latest, root, ticket):\n",
        "    if False:\n",
        ("tests/test_review_receipt.py::"
         "test_check_receipt_fails_when_the_latest_round_is_not_clean_or_accepted"),
    ),
    (
        # `launch`'s timeout-cleanup killpgs an already-exited leader again:
        # the `proc.poll() is None` gate removed, so the bare-pid signal
        # fires whether or not that pid could have been recycled.
        "review_run.launch killpgs an already-exited leader again",
        REVIEW_RUN,
        "        escaped = False\n"
        "        if proc.poll() is None:\n",
        "        escaped = False\n"
        "        if True:\n",
        ("tests/test_review_run_launch.py::"
         "test_killpg_is_skipped_once_the_leader_has_already_exited"),
    ),
    (
        # The follow-up `communicate()` after a kill loses its bound again:
        # a descendant that escaped the kill can block it indefinitely.
        "review_run.launch's post-kill communicate() loses its timeout bound",
        REVIEW_RUN,
        "            stdout, stderr = proc.communicate(timeout=POST_KILL_TIMEOUT)\n",
        "            stdout, stderr = proc.communicate()\n",
        ("tests/test_review_run_launch.py::"
         "test_post_kill_communicate_is_bounded_and_keeps_the_partial_output"),
    ),
    (
        # 1.0.21: the discard-and-close-the-pipes shape this ticket removed,
        # restored -- a second TimeoutExpired throws away whatever partial
        # output CPython's own exception already carried instead of decoding
        # and keeping it.
        "review_run.launch discards partial output on a second timeout again",
        REVIEW_RUN,
        "        except subprocess.TimeoutExpired as exc:\n"
        "            escaped = True\n"
        "            stdout = _decode_partial(exc.output)\n"
        "            stderr = _decode_partial(exc.stderr)\n",
        "        except subprocess.TimeoutExpired:\n"
        "            escaped = True\n"
        "            stdout, stderr = \"\", \"\"\n",
        ("tests/test_review_run_launch.py::"
         "test_post_kill_communicate_is_bounded_and_keeps_the_partial_output"),
    ),
    # T-0079: a READ line counts for a part when it is the part's path as
    # listed, or its bare file name -- and for nothing else. Each rule below
    # has its own proof.
    (
        # Exact comparison against the listed path gone: only bare names count,
        # so a reviewer echoing the listed path is INCOMPLETE (T-0009 round 4).
        "the READ parser compares bare names only again",
        REVIEW_VERDICT,
        "    if token == listed:\n        return True\n",
        "    if False:\n        return True\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_full_path_read_counts_for_its_listed_part"),
    ),
    (
        # A file name alone is not an identity: part-002 of another bundle
        # would cover this bundle's part-002.
        "any READ token is reduced to its basename",
        REVIEW_VERDICT,
        "    return \"/\" not in token and token == posixpath.basename(listed)\n",
        "    return posixpath.basename(token) == posixpath.basename(listed)\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_same_basename_in_another_directory_counts_for_nothing"),
    ),
    (
        # The loosest rule: any READ line at all covers every part, so a path
        # outside the bundle stands in for a part nobody claimed to read.
        "any READ line counts for any part",
        REVIEW_VERDICT,
        "    return \"/\" not in token and token == posixpath.basename(listed)\n",
        "    return True\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_read_of_a_path_outside_the_bundle_counts_for_nothing"),
    ),
    (
        # A Windows reviewer writing C:/... for a listed C:\... is INCOMPLETE.
        "READ paths are no longer separator-normalised",
        REVIEW_VERDICT,
        "    return posixpath.normpath(path.strip().replace(\"\\\\\", \"/\"))\n",
        "    return posixpath.normpath(path.strip())\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_differently_spelled_listed_path_counts"),
    ),
    (
        # A listed path under a directory with a space cannot be acknowledged.
        "a READ path containing a space is unparseable again",
        REVIEW_VERDICT,
        "_READ = re.compile(r\"^READ\\|(.*\\S.*)$\")\n",
        "_READ = re.compile(r\"^READ\\|(\\S+)$\")\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_listed_path_with_a_space_counts"),
    ),
    (
        # The parser handed bare names while the prompt lists full paths.
        "review_run expects bare part names again",
        REVIEW_RUN,
        "    parts = [p.get(\"path\") or p[\"name\"] for p in manifest.get(\"parts\") or []]\n",
        "    parts = [p[\"name\"] for p in manifest.get(\"parts\") or []]\n",
        ("tests/test_webtest_guard.py::"
         "test_review_reads_written_as_the_listed_paths_are_clean"),
    ),
    (
        # The overflow file's READ must match the full path the prompt printed.
        "review_run expects the webtest overflow file by bare name again",
        REVIEW_RUN,
        "        parts.append(os.path.join(args.scratch, review_prompt.WEBTEST_FINDINGS_FILE))\n",
        "        parts.append(review_prompt.WEBTEST_FINDINGS_FILE)\n",
        ("tests/test_webtest_guard.py::"
         "test_review_the_overflow_file_needs_its_own_read"),
    ),
    (
        # The prompt asking for a form the parser does not state is the defect.
        "the bundle prompt asks for READ|<its file name> again",
        REVIEW_PROMPT,
        "           f\"{review_verdict.READ_FORM} on its own line. A READ line for a path in any\",\n",
        "           \"READ|<its file name> on its own line. A READ line for a path in any\",\n",
        ("tests/test_review_prompt.py::"
         "test_build_states_the_read_form_the_parser_accepts"),
    ),
    (
        # The webtest overflow line asking for the bare name again. The bundle
        # block states READ_FORM too, so the test reads the overflow line alone.
        "the webtest overflow line asks for a bare READ name again",
        REVIEW_PROMPT,
        "                   f\"and output {review_verdict.READ_FORM} for that file on its own line. \"\n",
        "                   f\"and output READ|{WEBTEST_FINDINGS_FILE} on its own line. \"\n",
        ("tests/test_webtest_guard.py::"
         "test_review_prompt_hands_over_every_row_through_a_file_past_the_inline_limit"),
    ),
    (
        # splitlines() also breaks at U+2028 and the C0 separators, cutting a
        # verdict line in two (T-0079 amendment).
        "the verdict parser splits reviewer output with splitlines again",
        REVIEW_VERDICT,
        '    for raw in (text or "").split("\\n"):\n',
        '    for raw in (text or "").splitlines():\n',
        ("tests/test_review_verdict.py::"
         "test_parse_a_verdict_line_holding_a_unicode_line_break_is_one_line"),
    ),
    (
        # A raw U+2028 inside a Codex event's JSON cut it mid-object and scored
        # T-0072 round 4 INCOMPLETE.
        "the Codex event reader splits with splitlines again",
        REVIEW_VERDICT,
        '    for line in (jsonl or "").split("\\n"):\n',
        '    for line in (jsonl or "").splitlines():\n',
        ("tests/test_review_verdict.py::"
         "test_codex_final_message_an_event_holding_a_unicode_line_break_parses_intact"),
    ),
    # T-0100: paths identical to merged main leave the bundle, and the reviewer
    # and the receipt check are told. Each run by hand against the tracked
    # file, restored with `git checkout`.
    (
        "the bundle diffs from the ticket start instead of the synthetic base",
        REVIEW_PATCH,
        '        patch = _run_raw(root, ["diff"] + _DIFF_FLAGS + [tree, working_tree] + only)\n',
        '        patch = _run_raw(root, ["diff"] + _DIFF_FLAGS + [base_sha, working_tree] + only)\n',
        "tests/test_review_patch.py::test_merged_main_paths_leave_the_bundle",
    ),
    (
        "the manifest entries read the ticket start instead of the synthetic base",
        REVIEW_PATCH,
        "        entries = _entries(root, tree, working_tree)\n",
        "        entries = _entries(root, base_sha, working_tree)\n",
        "tests/test_review_patch.py::test_merged_main_paths_leave_the_bundle",
    ),
    (
        "the reviewer is not told what merged main left out",
        REVIEW_PROMPT,
        '    out.append(_merged_main_line(manifest.get("merged_main")))\n',
        "",
        "tests/test_review_prompt.py::test_build_names_the_merged_main_line[could-not-tell]",
    ),
    (
        "a stale receipt hides a could-not-tell merge of main",
        REVIEW_LEDGER,
        '            return False, f"{stale}; delta gate: {why}{_merged_note(merged, stale=True)}"\n',
        '            return False, f"{stale}; delta gate: {why}"\n',
        "tests/test_review_receipt.py::test_check_receipt_stale_message_says_could_not_tell",
    ),
    # T-0100 review round 1: every merged-main bundle and receipt check gets a
    # mutation. Each run by hand in the foreground against the tracked file,
    # restored with `git checkout --`; output in .work/tickets/T-0100/sabotage-r1.txt.
    (
        "a path main also changed is diffed from the start",
        REVIEW_PATCH,
        '    against = sorted((by_main[p] for p in kept if p in by_main), key=lambda e: e["path"])\n',
        "    against = []\n",
        "tests/test_review_patch.py::test_a_ticket_edit_on_top_of_merged_mains_edit_stays_in_the_bundle",
    ),
    (
        "main's changes are read from the start instead of the fork",
        REVIEW_PATCH,
        '                _parse_raw(_run_raw(root, raw + [fork, merged["commit"]] + only))}\n',
        '                _parse_raw(_run_raw(root, raw + [base_sha, merged["commit"]] + only))}\n',
        "tests/test_review_patch.py::"
        "test_a_start_after_the_fork_diffs_only_mains_paths_from_the_merged_commit",
    ),
    (
        "the reviewer is not told which paths are diffed from merged main",
        REVIEW_PROMPT,
        '                   f"lines there are context: {\', \'.join(against)}" if against else "")\n',
        '                   f"lines there are context: {\', \'.join(against)}" if False else "")\n',
        "tests/test_review_prompt.py::test_build_names_the_merged_main_line"
        "[applies-diffed-from-merged]",
    ),
    (
        "a detached HEAD bundles as though a merge applied",
        MERGED_MAIN,
        '    if not branch:\n        return {"ref": ref, "commit": None,',
        '    if False:\n        return {"ref": ref, "commit": None,',
        "tests/test_review_patch.py::test_could_not_tell_bundles_everything_and_says_so",
    ),
    (
        "the summary line reads could-not-tell as none",
        REVIEW_PATCH,
        '    return " merged-main=could-not-tell" if merged["commit"] is None else " merged-main=none"\n',
        '    return " merged-main=none"\n',
        "tests/test_review_patch.py::test_could_not_tell_bundles_everything_and_says_so",
    ),
    (
        "nothing-to-review after a merge says the base matches",
        REVIEW_PATCH,
        '    if code == EXIT_NOTHING_TO_REVIEW and merged["dropped"]:\n',
        "    if False:\n",
        "tests/test_review_patch.py::test_everything_merged_and_nothing_else_is_nothing_to_review",
    ),
    (
        "the bundle never leaves out what merged main already holds",
        REVIEW_PATCH,
        '    if not merged["applies"]:\n        return base_tree, merged, [], []\n',
        '    if True:\n        return base_tree, merged, [], []\n',
        "tests/test_review_receipt.py::"
        "test_check_receipt_survives_a_merge_of_main_that_touches_no_reviewed_path",
    ),
    (
        "a stale receipt does not name the merged commit",
        REVIEW_LEDGER,
        '        return (f"; merged main: {merged[\'commit\'][:12]} ({count} path(s) identical to it "\n'
        '                f"left out){fork}")\n',
        '        return ""\n',
        "tests/test_review_receipt.py::"
        "test_check_receipt_is_stale_when_a_merge_of_main_changes_a_reviewed_path",
    ),
    # T-0100 successor (review round 2): a failed fork lookup is could-not-tell in
    # every line derived from it -- manifest, stderr, prompt, receipt note.
    (
        "a failed fork lookup leaves no fork_reason in the manifest",
        REVIEW_PATCH,
        '    if not fork:\n        # The more-inclusive bundle stays',
        '    if False:\n        # The more-inclusive bundle stays',
        "tests/test_review_patch.py::test_a_failed_fork_lookup_is_could_not_tell",
    ),
    (
        "review-patch's stderr prints a count when the fork lookup failed",
        REVIEW_PATCH,
        '        against = ("could-not-tell" if merged.get("fork", "") is None\n',
        '        against = ("could-not-tell" if False\n',
        "tests/test_review_patch.py::test_a_failed_fork_lookup_is_could_not_tell",
    ),
    (
        "the reviewer is not told the fork lookup failed",
        REVIEW_PROMPT,
        '                + _fork_clause(merged))\n',
        '                + "")\n',
        "tests/test_review_prompt.py::test_build_names_the_merged_main_line"
        "[applies-fork-could-not-tell]",
    ),
    (
        "the receipt note is silent on a failed fork lookup",
        REVIEW_LEDGER,
        '    fork = "; fork: could not tell" if merged.get("fork", "") is None else ""\n',
        '    fork = ""\n',
        "tests/test_review_receipt.py::"
        "test_check_receipt_says_could_not_tell_when_the_fork_lookup_fails",
    ),
    # crew 1.0.65: gate first, and no second round on an unchanged CLEAN
    # bundle. Each was run by hand against the tracked file and confirmed RED.
    (
        # The preflight is skipped: a round is spent on a tree the gate has
        # not passed, which is the whole cost this exists to avoid.
        "review_run reserves a round without asking the gate",
        REVIEW_RUN,
        "    short = preflight(args)\n    if short is not None:\n        return short\n",
        "    short = None\n",
        ("tests/test_review_gate.py::"
         "test_an_unverified_tree_is_refused_with_exit_unverified_and_no_round_spent"),
    ),
    (
        # L-0528: the refusal's code collides with the probe's limited code
        # again, so a caller that does not know the mode cannot tell "the
        # gate has not passed" from "Codex hit a usage limit".
        "review_run's unverified exit collides with the probe's limited exit again",
        REVIEW_RUN,
        "EXIT_UNVERIFIED = 9\n",
        "EXIT_UNVERIFIED = 5\n",
        "tests/test_review_run_launch.py::test_review_run_exit_codes_are_distinct",
    ),
    (
        # L-0514: a reviewer that broke the contract is relaunched; the retry can paper over it.
        'a reviewer-class INCOMPLETE is retried',
        REVIEW_RUN,
        '    if failure != review_verdict.TOOL:\n',
        '    if failure not in (review_verdict.TOOL, review_verdict.REVIEWER):\n',
        "tests/test_review_refund.py::test_no_retry_for_reviewer_class",
    ),
    (
        # L-0514: a retry past REFUND_LIMIT spends a budget round nobody chose to spend.
        'a round whose refund was refused is retried',
        REVIEW_RUN,
        '    if row.get("refunded") is not True:\n',
        '    if False:\n',
        "tests/test_review_refund.py::test_no_retry_when_refund_refused",
    ),
    (
        # L-0514: a usage limit is relaunched into the same limit instead of the Claude reviewer.
        'a usage-limited round is retried',
        REVIEW_RUN,
        '    if limit:\n        return "a usage limit',
        '    if False:\n        return "a usage limit',
        "tests/test_review_refund.py::test_no_retry_on_usage_limit",
    ),
    (
        # L-0514: a timeout is relaunched, doubling a --timeout wait.
        'a timed-out round is retried',
        REVIEW_RUN,
        '    if timed_out:\n        return (f"round {number} timed out',
        '    if False:\n        return (f"round {number} timed out',
        "tests/test_review_refund.py::test_no_retry_on_timeout",
    ),
    (
        # L-0514: tool failures relaunch until the refunds run out.
        'the retry limit is not checked',
        REVIEW_RUN,
        '    if retries >= RETRY_LIMIT:\n',
        '    if False:\n',
        "tests/test_review_refund.py::test_retry_limit_is_one_per_invocation",
    ),
    (
        # L-0514: a tree the gate no longer accepts is reviewed again.
        'preflight is not asked again before the retry',
        REVIEW_RUN,
        '    if preflight(args) is not None:\n',
        '    if False:\n',
        "tests/test_review_refund.py::test_no_retry_when_the_gate_changed",
    ),
    (
        # Group review of #540: a self-check gone stale during the backoff.
        'the standards self-check is not asked again before the retry',
        REVIEW_RUN,
        '    if gated and standards_gate(args) is not None:\n',
        '    if False:\n',
        "tests/test_review_refund.py::test_no_retry_when_the_self_check_went_stale",
    ),
    (
        # L-0514 review: a source edit during the backoff is not seen.
        "the retry does not rebuild the bundle from the tree",
        REVIEW_RUN,
        "    if fresh != manifest.get(\"bundle_sha256\"):\n",
        "    if False:\n",
        "tests/test_review_refund.py::test_no_retry_when_a_source_file_changed",
    ),
    (
        # L-0514: a bundle that moved since the failed round is relaunched.
        'the bundle is not re-hashed before the retry',
        REVIEW_RUN,
        '    if problems:\n        return f"the tree changed',
        '    if False:\n        return f"the tree changed',
        "tests/test_review_refund.py::test_no_retry_when_tree_changed",
    ),
    (
        # "Could not tell" reviews as though it were "passed".
        "an UNKNOWN gate state is let through to a review",
        REVIEW_RUN,
        "    if state in (review_gate.UNVERIFIED, review_gate.UNKNOWN):\n        if args.allow_unverified:\n",
        "    if state in (review_gate.UNVERIFIED,):\n        if args.allow_unverified:\n",
        ("tests/test_review_gate.py::"
         "test_an_unknown_gate_state_is_refused_like_an_unverified_one"),
    ),
    (
        # An unreadable repository collapses into VERIFIED.
        "gate_state reads an unreadable repository as VERIFIED",
        REVIEW_GATE,
        "        return UNKNOWN, str(exc)\n",
        "        return VERIFIED, str(exc)\n",
        "tests/test_review_gate.py::test_git_failing_is_unknown_not_verified",
    ),
    (
        # The digest is never compared: any edit after a pass still reads
        # as verified.
        "gate_state stops comparing the fingerprint",
        REVIEW_GATE,
        "    if current != recorded:\n",
        "    if False:\n",
        "tests/test_review_gate.py::test_any_change_after_the_pass_is_unverified[content]",
    ),
    (
        # A new untracked file is invisible to the changed set, so it is
        # neither hashed nor noticed.
        "gate_state's changed set drops untracked files",
        REVIEW_GATE,
        ('    text = _git(root, "diff", "--name-only", "HEAD") + "\\n" + \\\n'
         '        _git(root, "ls-files", "--others", "--exclude-standard")\n'),
        '    text = _git(root, "diff", "--name-only", "HEAD")\n',
        "tests/test_review_gate.py::test_any_change_after_the_pass_is_unverified[new-untracked]",
    ),
    (
        # Commits after the last pass are waved through.
        "gate_state stops checking the marker against HEAD",
        REVIEW_GATE,
        "        if marker != head:\n",
        "        if False:\n",
        "tests/test_review_gate.py::test_a_marker_behind_head_is_unverified",
    ),
    (
        # Must-allow: the gate's own marker counts as a change, so a clean
        # tree the gate just passed is refused forever.
        "gate_state counts the gate's own markers as material",
        REVIEW_GATE,
        "        if not verify_fingerprint._material(changed):  # pylint: disable=protected-access\n",
        "        if not changed:\n",
        "tests/test_review_gate.py::test_a_marker_at_head_with_only_the_gates_own_file_differing_is_verified",
    ),
    (
        # A person's acceptance of one round's FINDINGS stands in for a
        # clean review of the tree.
        "an owner-accepted receipt short-circuits a review",
        REVIEW_RUN,
        '    clean = ok and (data.get("receipt") or {}).get("kind") == "clean"\n',
        "    clean = ok\n",
        "tests/test_review_gate.py::test_owner_accepted_findings_do_not_short_circuit",
    ),
    # L-0510: the auto-accept guard. Each was run by hand against the tracked
    # file, seen red, and restored with `git checkout --`.
    (
        # A final round with a BLOCK is auto-accepted.
        "auto-accept stops refusing a BLOCK count",
        REVIEW_LEDGER,
        '    if counts["BLOCK"] != 0:\n',
        "    if False:\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[block-1-count-only]",
    ),
    (
        # An INCOMPLETE round -- the reviewer never finished reading -- is
        # auto-accepted.
        "auto-accept stops refusing a non-FINDINGS verdict",
        REVIEW_LEDGER,
        '    if row.get("verdict") != "FINDINGS":\n        failure = ',
        "    if False:\n        failure = ",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[incomplete-reviewer]",
    ),
    (
        # Round 1 of 2 is auto-accepted: the lane never fixes and reruns.
        "auto-accept stops requiring the final round",
        REVIEW_LEDGER,
        "    if _charged(data) < _allowance(data):\n",
        "    if False:\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[first-round-of-three]",
    ),
    (
        # An open healer skip is auto-accepted.
        "auto-accept stops reading the webtest state",
        REVIEW_LEDGER,
        "    if not ((type(webtest) is int and webtest == 0) or webtest == WEBTEST_NA):",
        "    if False:",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[webtest-open-1]",
    ),
    (
        # A membership test: `False in (0, WEBTEST_NA)` is true, so a webtest
        # state of `false` passes as 0.
        "auto-accept's webtest check lets a bool through",
        REVIEW_LEDGER,
        "    if not ((type(webtest) is int and webtest == 0) or webtest == WEBTEST_NA):",
        "    if webtest not in (0, WEBTEST_NA):",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[webtest-open-false]",
    ),
    (
        # Finding lines that disagree with the counts are taken as read.
        "auto-accept stops checking lines against counts",
        REVIEW_LEDGER,
        ('    if not findings or (fixes, len(findings) - fixes) != (counts["FIX"], '
         'counts["NIT"]):\n'),
        "    if False:\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[findings-disagree]",
    ),
    # L-0510 fix round. Each was run by hand against the tracked file, seen
    # red, and restored with `git checkout --`.
    (
        # Only the total is compared: one NIT line under counts FIX=1, NIT=0
        # is auto-accepted.
        "auto-accept compares only the total of FIX and NIT lines",
        REVIEW_LEDGER,
        ('    if not findings or (fixes, len(findings) - fixes) != (counts["FIX"], '
         'counts["NIT"]):\n'),
        '    if not findings or len(findings) != counts["FIX"] + counts["NIT"]:\n',
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[findings-fix-count-nit-line]",
    ),
    (
        # A line that is neither FIX| nor NIT| is taken as a finding.
        "auto-accept stops refusing a line of no known severity",
        REVIEW_LEDGER,
        "    if other:\n",
        "    if False:\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[findings-unknown-severity]",
    ),
    (
        # A receipt of an unknown kind reads as "not applicable".
        "--check-follow-up passes a receipt of an unknown kind",
        REVIEW_LEDGER,
        '        return False, (f"the receipt\'s kind is',
        '        return True, (f"the receipt\'s kind is',
        ("tests/test_review_auto_accept.py::"
         "test_check_follow_up_unknown_kind_is_could_not_tell[garbage]"),
    ),
    (
        # A CLEAN round stands under a receipt of any kind.
        "receipt_stands stops reading a CLEAN receipt's kind",
        REVIEW_LEDGER,
        '        return receipt.get("kind") == "clean"\n',
        "        return True\n",
        ("tests/test_review_auto_accept.py::"
         "test_check_receipt_refuses_a_clean_round_with_an_unknown_kind"),
    ),
    (
        # A follow-up that is not UTF-8 crashes with a traceback.
        "--check-follow-up stops catching a decode error",
        REVIEW_LEDGER,
        "    except UnicodeDecodeError as exc:\n",
        "    except KeyError as exc:\n",
        "tests/test_review_auto_accept.py::test_check_follow_up_refuses_by_name[not-utf8]",
    ),
    (
        # The follow-up's lines are stripped: an indented copy passes.
        "--check-follow-up strips the follow-up's lines",
        REVIEW_LEDGER,
        '                line[:-1] if line.endswith("\\r") else line for line in fh.read().split("\\n"))\n',
        '                line.strip() for line in fh.read().split("\\n"))\n',
        "tests/test_review_auto_accept.py::test_check_follow_up_refuses_by_name[indented-line]",
    ),
    (
        # A line the receipt carries twice is satisfied by one copy.
        "--check-follow-up stops counting duplicate lines",
        REVIEW_LEDGER,
        "    missing = list((collections.Counter(lines) - have).elements())\n",
        "    missing = [line for line in lines if line not in have]\n",
        "tests/test_review_auto_accept.py::test_check_follow_up_counts_duplicate_lines[one-copy]",
    ),
    (
        # The owner path forges the auto receipt's string.
        "--accept stops reserving the auto: prefix",
        REVIEW_LEDGER,
        "    if _is_auto_name(by):\n",
        "    if False:\n",
        "tests/test_review_auto_accept.py::test_owner_accept_refuses_the_auto_prefix",
    ),
    (
        # An auto receipt keeps standing after its row is edited to a BLOCK.
        "receipt_stands stops re-checking the auto row",
        REVIEW_LEDGER,
        "            and _auto_row_problem(latest) is None\n",
        "            and True\n",
        "tests/test_review_auto_accept.py::test_check_receipt_requires_the_auto_rows_guard[row-block-1]",
    ),
    (
        # The lines the follow-up must quote are never recorded.
        "finish stops recording the finding lines",
        REVIEW_RUN,
        '        "findings": result["findings"], "webtest_open"',
        '        "webtest_open"',
        "tests/test_review_auto_accept.py::test_finish_records_findings_and_webtest_state",
    ),
    # L-0510, owner decision 2026-10-01 #3: the family rule. Run by hand
    # against the tracked file, seen red, restored with `git checkout --`.
    (
        # The family check is removed: a Claude-fallback (same-family) round
        # auto-accepts.
        "auto-accept stops checking the reviewer's family",
        REVIEW_LEDGER,
        "    problem = _family_problem(row)\n    if problem:\n        return problem\n",
        "",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[same-family-claude]",
    ),
    (
        # Review round 3 FIX 2: the receipt's provider and family are never
        # compared with the row's, so a receipt naming claude still stands.
        "auto receipt stops naming the row's reviewer",
        REVIEW_LEDGER,
        "            and _receipt_names_the_reviewer(receipt, latest)\n",
        "",
        "tests/test_review_auto_accept.py::test_check_receipt_requires_the_auto_rows_guard"
        "[receipt-family-claude]",
    ),
    # Review round 4 (owner decision 2026-10-01 #5). Each run by hand against
    # the tracked file, seen red, restored with `git checkout --`.
    (
        # A FIX prefix hides a BLOCK-form line after an embedded newline.
        "auto-accept stops refusing a finding with a line break",
        REVIEW_LEDGER,
        "    if broken:\n",
        "    if False:  # pylint: disable=using-constant-test\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[finding-embedded-newline]",
    ),
    (
        # splitlines() back: U+2028 inside a quoted finding splits the line.
        "the follow-up check splits on U+2028 again",
        REVIEW_LEDGER,
        '                line[:-1] if line.endswith("\\r") else line for line in fh.read().split("\\n"))\n',
        '                line[:-1] if line.endswith("\\r") else line for line in fh.read().splitlines())\n',
        "tests/test_review_auto_accept.py::test_check_follow_up_keeps_a_u2028_finding_on_one_line",
    ),
    # Owner decision 2026-10-01 #6: recovered verdicts never auto-accept. Run
    # by hand against the tracked file, seen red, restored.
    (
        # A row recorded before L-0576 reads as 0 stray lines, so an unread
        # count passes as "not recovered". L-0897: aimed at the row-key-gone case;
        # the old target (`ignored-lines-missing`) never lacked the key on the row
        # and review.json's own check said the same words, so it stayed green.
        "auto-accept defaults a missing ignored_lines to 0",
        REVIEW_LEDGER,
        '    ignored = row.get("ignored_lines")\n',
        '    ignored = row.get("ignored_lines", 0)\n',
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[ignored-lines-row-key-gone]",
    ),
    (
        # Review round 5 BLOCK: review.json's count is not checked for shape,
        # so an empty list (or any falsy value) reads as 0 stray lines.
        "auto-accept reads any falsy review.json ignored_lines as 0",
        REVIEW_LEDGER,
        "    if not _is_count(count):\n",
        "    if count and not _is_count(count):\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses[review-json-ignored-list]",
    ),
    # win-repo-2 at 75bd0aea: a cp1252 console. Each run by hand, seen red.
    (
        # The ledger CLI prints finding lines in the console's code page again.
        "the ledger CLI stops writing UTF-8",
        REVIEW_LEDGER,
        "def main(argv):\n    utf8_stdio()\n",
        "def main(argv):\n",
        "tests/test_review_auto_accept.py::"
        "test_auto_accept_prints_a_non_cp1252_finding_on_a_cp1252_console",
    ),
    (
        "review_run stops switching its streams to UTF-8",
        REVIEW_RUN,
        "    review_ledger.utf8_stdio()\n",
        "",
        "tests/test_review_auto_accept.py::test_review_run_main_switches_its_streams_to_utf8_first",
    ),
    (
        "crew_autopilot stops switching its streams to UTF-8",
        os.path.join(CREW, "hooks", "scripts", "crew_autopilot.py"),
        "    review_ledger.utf8_stdio()\n",
        "",
        "tests/test_review_auto_accept.py::test_autopilot_main_switches_its_streams_to_utf8_first",
    ),
    # Review round 6 (owner decision 2026-10-02 #10). Each run by hand, seen red.
    (
        # BLOCK 1: the auto receipt stops re-checking the review.json it read.
        "receipt_stands stops re-checking review.json",
        REVIEW_LEDGER,
        "            and _receipt_binds_review_json(receipt, latest, root, ticket))\n",
        "            and True)\n",
        "tests/test_review_auto_accept.py::"
        "test_auto_receipt_does_not_stand_once_review_json_moves[recovered]",
    ),
    (
        # BLOCK 1 neighbour: the count is compared but the bytes are not.
        "receipt_stands compares review.json's count but not its hash",
        REVIEW_LEDGER,
        "    return problem is None and now == digest\n",
        "    return problem is None\n",
        "tests/test_review_auto_accept.py::"
        "test_auto_receipt_does_not_stand_once_review_json_moves[reformatted]",
    ),
    (
        # BLOCK 2: json keeps the last of two duplicate keys again.
        "review.json is parsed with duplicate keys allowed",
        REVIEW_LEDGER,
        "        review = json.loads(raw.decode(\"utf-8\"), object_pairs_hook=_refuse_duplicate_keys)\n",
        "        review = json.loads(raw.decode(\"utf-8\"))\n",
        "tests/test_review_auto_accept.py::"
        "test_auto_accept_refuses_duplicate_keys_in_review_json[top-level]",
    ),
    (
        # BLOCK 2 neighbour: review.json is followed through a link.
        "review.json is read through a link",
        REVIEW_LEDGER,
        "        if os.path.islink(path):\n            return None, None, (f\"{path} is a link;",
        "        if False:\n            return None, None, (f\"{path} is a link;",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses_a_symlinked_review_json",
    ),
    (
        # Neighbour: a review.json written for another bundle is taken as the witness.
        "review.json's bundle is not compared with the round's",
        REVIEW_LEDGER,
        "    if review.get(\"bundle_sha256\") != row.get(\"bundle_sha256\"):\n",
        "    if False:\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses_a_review_json_for_another_bundle",
    ),
    (
        # Neighbour found before round 7: `True == 1` lets a bool round in
        # review.json pass as round 1.
        "review.json's round is compared without its type",
        REVIEW_LEDGER,
        "isinstance(got, bool) or got != row.get(\"round\"):\n",
        "got != row.get(\"round\"):\n",
        "tests/test_review_auto_accept.py::test_auto_accept_refuses_a_bool_round_in_review_json",
    ),
    (
        # FIX 5: the step-3 auto-accept command splits on a spaced plugin path.
        "review.md's step-3 closure command leaves the plugin root unquoted",
        REVIEW_DOC,
        '`python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_tracker.py" create',
        '`python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_tracker.py create',
        "tests/test_review_auto_accept.py::test_step3_closure_commands_quote_the_plugin_root",
    ),
    (
        # FIX 4: universal newlines fold a bare CR into a line break again.
        "direction.md is read with universal newlines",
        REVIEW_LEDGER,
        '        with open(path, encoding="utf-8", newline="") as fh:\n',
        '        with open(path, encoding="utf-8") as fh:\n',
        "tests/test_review_auto_accept.py::"
        "test_check_follow_up_splits_direction_md_on_newline_only[bare-cr]",
    ),
    # L-0576: harmless stray lines beside findings are recovered; CLEAN stays
    # exact and anything that might be a contract line stays INCOMPLETE.
    (
        # The pre-L-0576 strictness: any stray line burns the round.
        "a stray prose line beside findings is INCOMPLETE again",
        REVIEW_VERDICT,
        "        if (findings and not reasons\n",
        "        if (False and findings and not reasons\n",
        ("tests/test_review_verdict.py::"
         "test_parse_harmless_stray_lines_beside_findings_are_recovered"),
    ),
    (
        # Recovery reaches CLEAN: a CLEAN wrapped in prose or a fence passes.
        "stray lines beside a CLEAN are recovered",
        REVIEW_VERDICT,
        "        if (findings and not reasons\n",
        "        if ((findings or clean_lines) and not reasons\n",
        ("tests/test_review_verdict.py::"
         "test_parse_clean_with_any_stray_line_is_incomplete"),
    ),
    (
        # A decorated or malformed finding is ignored as prose: a BLOCK the
        # parser could not read is dropped while the round reads FINDINGS.
        "contract-like stray lines are recovered as prose",
        REVIEW_VERDICT,
        "                and not any(contract_like(line) for line in unparseable)):\n",
        "                and True):\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_contract_like_stray_line_is_incomplete"),
    ),
    (
        # Markdown decoration hides the keyword: `- FIX|...` reads as prose.
        "contract-like check stops stripping markdown decoration",
        REVIEW_VERDICT,
        '    bare = "" if _FENCE.match(line) else _DECORATION.sub("", line)\n',
        '    bare = "" if _FENCE.match(line) else line\n',
        ("tests/test_review_verdict.py::"
         "test_parse_a_contract_like_stray_line_is_incomplete"),
    ),
    (
        # A reviewer that admits in prose it fell short is ignored as prose.
        "a stray line admitting a shortfall is recovered as prose",
        REVIEW_VERDICT,
        "_ON_LINE = (re.compile(r\"\\|.*\\|.*\\|\"),) + tuple(\n"
        "    re.compile(p, re.IGNORECASE) for p in _SHORTFALL)\n",
        "_ON_LINE = (re.compile(r\"\\|.*\\|.*\\|\"),)\n",
        ("tests/test_review_verdict.py::"
         "test_parse_a_contract_like_stray_line_is_incomplete"),
    ),
    (
        # A lower-case keyword reads as prose: `block a.py:1 ...` is ignored.
        "contract keywords are matched in capitals only",
        REVIEW_VERDICT,
        '_ON_BARE = (re.compile(rf"^(?:{_KEYWORD})\\b", re.IGNORECASE),)\n',
        '_ON_BARE = (re.compile(rf"^(?:{_KEYWORD})\\b"),)\n',
        ("tests/test_review_verdict.py::"
         "test_parse_a_contract_like_stray_line_is_incomplete"),
    ),
    (
        # finish's own tree/stream reasons are added after the parse again,
        # so a stray line is recovered on a round they make INCOMPLETE.
        "finish adds its outside reasons after recovery",
        REVIEW_RUN,
        "                                  prior_reasons=extra_reasons)\n",
        "                                  prior_reasons=())\n",
        "tests/test_review_refund.py::test_finish_recovers_nothing_when_the_bundle_changed",
    ),
    (
        # The ledger forgets that a round was recovered.
        "the ledger row drops the ignored-line count",
        REVIEW_LEDGER,
        '            "ignored_lines": _ignored_count(review.get("ignored_lines")),\n',
        '            "ignored_lines": 0,\n',
        "tests/test_review_refund.py::test_ledger_row_counts_the_ignored_lines",
    ),
    (
        # Recovery runs despite a missing READ, a bad exit or a timeout, so
        # the stray-line reason disappears from an INCOMPLETE round.
        "recovery ignores the round's other reasons",
        REVIEW_VERDICT,
        "        if (findings and not reasons\n",
        "        if (findings\n",
        ("tests/test_review_verdict.py::"
         "test_parse_recovery_never_masks_another_reason"),
    ),
    (
        # The ignored lines vanish from review.json.
        "review.json drops the ignored lines",
        REVIEW_RUN,
        '        "ignored_lines": len(result["ignored"]), "ignored_text": result["ignored"],\n',
        '        "ignored_lines": 0, "ignored_text": [],\n',
        "tests/test_review_refund.py::test_finish_reports_ignored_lines",
    ),
    (
        # The ignored lines are never named on a `review:` line.
        "review_run stops printing the ignored lines",
        REVIEW_RUN,
        '    if result["ignored"]:\n        print(f"review: {result[\'verdict\']} kept; ',
        '    if False:\n        print(f"review: {result[\'verdict\']} kept; ',
        "tests/test_review_refund.py::test_finish_reports_ignored_lines",
    ),
    (
        # Review round 1 FIX: a fence's info string (```FIX) read as a
        # keyword, so a fenced, well-formed finding burned the round.
        "a code fence's info string is read as a contract keyword",
        REVIEW_VERDICT,
        '    bare = "" if _FENCE.match(line) else _DECORATION.sub("", line)\n',
        '    bare = _DECORATION.sub("", line)\n',
        ("tests/test_review_verdict.py::"
         "test_parse_harmless_stray_lines_beside_findings_are_recovered"),
    ),
    (
        # Review round 1 FIX: ignored lines stored stripped, not as written.
        "ignored lines are stored stripped",
        REVIEW_VERDICT,
        '        unparseable.append(raw[:-1] if raw.endswith("\\r") else raw)\n',
        "        unparseable.append(line)\n",
        "tests/test_review_verdict.py::test_parse_ignored_lines_are_kept_verbatim",
    ),
    (
        # Review round 2 FIX: a fence with a space before its info string
        # ("``` FIX") was not a fence, so its info word read as a keyword.
        "a fence with a space before its info string is not a fence",
        REVIEW_VERDICT,
        '_FENCE = re.compile(r"^(?:`{3,}|~{3,})[ \\t]*[\\w.+#-]*$")\n',
        '_FENCE = re.compile(r"^(?:`{3,}|~{3,})[\\w.+#-]*$")\n',
        ("tests/test_review_verdict.py::"
         "test_parse_harmless_stray_lines_beside_findings_are_recovered"),
    ),
    (
        # L-0510 lane: an unknown ignored-line count read as 0 ("none").
        "the ledger records an unknown ignored-line count as 0",
        REVIEW_LEDGER,
        "        return value\n    return None\n",
        "        return value\n    return 0\n",
        ("tests/test_review_refund.py::"
         "test_ledger_row_records_an_unknown_ignored_count_as_null_never_0"),
    ),
    (
        # L-0578: the metrics row goes back to depending on prose step 6,
        # which lanes skipped for 118 of 162 rounds.
        "a recorded round writes no metrics row",
        REVIEW_RUN,
        "    metrics_line = review_metrics.record(args.root, args.ticket, number, review,\n",
        '    metrics_line = "review: no row"; _unused = (\n',
        "tests/test_review_metrics.py::test_codex_findings_round_appends_one_scored_row",
    ),
    (
        # L-0578: the row the round writes changes the bundle, so a CLEAN
        # receipt in a repo that does not gitignore .crew/ stops checking.
        # Since T-0068 the exclusion is crew_ticket.CREW_BOOKKEEPING_PATHS's
        # entry, so the mutation drops that entry.
        "the metrics row is reviewed as part of the bundle",
        CREW_TICKET,
        '    ".crew/metrics.md",                   # review_metrics.py, commands/review.md step 6\n',
        "",
        "tests/test_review_patch.py::"
        "test_metrics_row_stays_out_of_the_bundle_and_the_rest_of_crew_stays_in",
    ),
    (
        # L-0578 review r1 BLOCK: a symlinked .crew directory is followed and
        # the row lands in a file outside the checkout.
        "the metrics writer follows a symlinked .crew directory",
        REVIEW_METRICS,
        "    if is_link_or_junction(parent):\n"
        "        raise NotARegularFile(f\"{parent} is a link or junction; not following it\")\n"
        "    try:\n",
        "    if False:\n"
        "        raise NotARegularFile(f\"{parent} is a link or junction; not following it\")\n"
        "    try:\n",
        "tests/test_review_metrics.py::test_a_junction_parent_is_refused",
    ),
    (
        # L-0578 review r2 BLOCK: the open follows a .crew symlink swapped in
        # after the pre-check (check-then-open race).
        "the metrics open follows the .crew directory",
        REVIEW_METRICS,
        "    if nofollow and directory and os.open in os.supports_dir_fd:\n",
        "    if False:\n",
        "tests/test_review_metrics.py::"
        "test_the_open_itself_refuses_a_crew_symlink_swapped_in_after_the_check",
    ),
    (
        # L-0578 review r2 FIX: a marker naming another provider passes for a
        # Codex limit.
        "a limit marker of any provider claims a codex limit",
        REVIEW_METRICS,
        '    if not isinstance(previous, int) or isinstance(previous, bool) or provider != "codex" \\\n',
        "    if not isinstance(previous, int) or isinstance(previous, bool) \\\n",
        "tests/test_review_metrics.py::test_a_malformed_limit_marker_is_unreadable_not_a_limit",
    ),
    (
        # L-0578 review r2 FIX: a malformed config reads as config provenance.
        "an unreadable config is reported as config provenance",
        REVIEW_METRICS,
        '    if source == "config" and config_unreadable(root):\n',
        "    if False:\n",
        "tests/test_review_metrics.py::test_a_malformed_config_is_not_reported_as_config_provenance",
    ),
    (
        # L-0578 review r2 FIX: the row takes a reservation record for
        # another round.
        "a reservation token for another round is used",
        REVIEW_METRICS,
        "                or kept.get(\"round\") != number or isinstance(kept.get(\"round\"), bool):\n",
        "                or isinstance(kept.get(\"round\"), bool):\n",
        "tests/test_review_metrics.py::test_a_reservation_record_for_another_round_is_not_used",
    ),
    # --- H1 harness bundle (T-0098, T-0109, T-0101) -------------------------
    # T-0098: --correct-acceptance. Each red on its named test through this
    # runner's own main(), with MUTATIONS filtered to the entry.
    (
        # (a) An auto-accepted receipt's fixed accepter is "corrected", so
        # receipt_stands stops standing it.
        "a correction takes an auto-accepted receipt",
        REVIEW_LEDGER,
        '        if not isinstance(receipt, dict) or receipt.get("kind") != "owner-accepted":\n',
        '        if not isinstance(receipt, dict) or receipt.get("kind") not in '
        '("owner-accepted", AUTO_KIND):\n',
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # (b) A correction writes an `auto:` name without auto_accept's guard.
        "a correction takes an auto: name",
        REVIEW_LEDGER,
        "    if _is_auto_name(new):\n",
        "    if False:\n",
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # (c) The history row overwrites the list instead of appending.
        "a correction overwrites the correction history",
        REVIEW_LEDGER,
        '        data["acceptance_corrections"] = history + [row]\n',
        '        data["acceptance_corrections"] = [row]\n',
        ("tests/test_review_correct_acceptance.py::"
         "test_second_correction_appends_and_keeps_the_first_row"),
    ),
    (
        # (d) The correction refreshes accepted_at as well as the name.
        "a correction refreshes accepted_at",
        REVIEW_LEDGER,
        '        receipt["accepted_by"] = new\n',
        '        receipt["accepted_by"] = new\n        receipt["accepted_at"] = _now()\n',
        ("tests/test_review_correct_acceptance.py::"
         "test_correction_changes_only_the_name_and_the_history"),
    ),
    (
        # (e) A malformed history is extended instead of refused.
        "a correction extends a malformed correction history",
        REVIEW_LEDGER,
        "        if not _is_dict_list(history):\n"
        "            raise LedgerError(f\"{ticket}'s `acceptance_corrections` is not a list of \"\n",
        "        if False:\n"
        "            raise LedgerError(f\"{ticket}'s `acceptance_corrections` is not a list of \"\n",
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # (f) --reason may carry a line break into the ledger and the status.
        "a correction reason may carry a line break",
        REVIEW_LEDGER,
        '    why = _one_line_arg(reason, "--reason")\n',
        '    why = (reason.strip() if isinstance(reason, str) and reason.strip()\n'
        '           else _one_line_arg(reason, "--reason"))\n',
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    # T-0109: --reject --by <who> --supersede-accepted.
    (
        # (a) Plain --reject voids an accepted receipt.
        "plain --reject supersedes an ACCEPTED ticket without the flag",
        REVIEW_LEDGER,
        "        if supersede_accepted:\n",
        "        if supersede_accepted or data.get(\"state\") == ACCEPTED:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # (b) An unattended `auto:` name supersedes an acceptance.
        "--supersede-accepted takes an auto: name",
        REVIEW_LEDGER,
        "    if supersede_accepted and _is_auto_name(by):\n",
        "    if False:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # (c) The flag acts on a REVIEWED ticket, recording a supersession
        # that never happened.
        "--supersede-accepted takes a REVIEWED ticket",
        REVIEW_LEDGER,
        "    if data.get(\"state\") != ACCEPTED:\n",
        "    if data.get(\"state\") not in (ACCEPTED, REVIEWED):\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # (d) A receipt of a kind nobody knows is superseded as if read.
        "--supersede-accepted takes any receipt kind",
        REVIEW_LEDGER,
        "    if not isinstance(receipt, dict) or receipt.get(\"kind\") not in SUPERSEDABLE:\n",
        "    if not isinstance(receipt, dict):\n",
        ("tests/test_review_reject_accepted.py::"
         "test_an_unknown_receipt_kind_is_named_as_unknown"),
    ),
    (
        # (e) A receipt for an older round than the latest is superseded.
        "--supersede-accepted drops the latest-round check",
        REVIEW_LEDGER,
        "    if (not isinstance(latest, dict) or latest.get(\"status\") != \"completed\"\n"
        "            or latest.get(\"round\") != number):\n",
        "    if False:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # (f) The replaced receipt is lost instead of kept.
        "--supersede-accepted does not keep the old receipt",
        REVIEW_LEDGER,
        "    data[\"superseded\"] = history + [{\"receipt\": receipt, \"by\": by, \"at\": at}]\n",
        "    data[\"superseded\"] = history\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_moves_an_owner_accepted_ticket_to_needs_replan"),
    ),
    (
        # (g) A second supersession overwrites the first row.
        "--supersede-accepted replaces the superseded history",
        REVIEW_LEDGER,
        "    data[\"superseded\"] = history + [{\"receipt\": receipt, \"by\": by, \"at\": at}]\n",
        "    data[\"superseded\"] = [{\"receipt\": receipt, \"by\": by, \"at\": at}]\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_survives_a_successor_and_appends"),
    ),
    (
        # (h) The receipt stays in place under NEEDS_REPLAN.
        "--supersede-accepted leaves the receipt in place",
        REVIEW_LEDGER,
        "    data[\"rejected\"] = {\"by\": by, \"at\": at, \"round\": number, "
        "\"superseded\": receipt[\"kind\"]}\n    data[\"receipt\"] = None\n",
        "    data[\"rejected\"] = {\"by\": by, \"at\": at, \"round\": number, "
        "\"superseded\": receipt[\"kind\"]}\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_moves_an_owner_accepted_ticket_to_needs_replan"),
    ),
    # T-0101: the override line in the receipts block.
    (
        # (a) The line is no longer printed on a tree the gate does not accept.
        "the receipts block drops the recorded-override line",
        REVIEW_PROMPT,
        "                out.append(OVERRIDE_LINE)\n",
        "",
        "tests/test_review_prompt.py::test_an_unverified_tree_names_the_recorded_override",
    ),
    (
        # (b) The line is printed on every tree, accepted ones included.
        "the receipts block prints the override line on an accepted gate",
        REVIEW_PROMPT,
        '    out = ["== Test receipts (verify gate) =="]\n',
        '    out = ["== Test receipts (verify gate) ==", OVERRIDE_LINE]\n',
        "tests/test_review_prompt.py::test_an_accepted_gate_never_carries_the_override_line",
    ),
    # Review of 24cb235c (#418): FIX1, FIX2, N1, N2, N3.
    (
        # FIX2: a receipt round of `true` passes as round 1 (True == 1).
        "--supersede-accepted takes a bool receipt round",
        REVIEW_LEDGER,
        "    if not isinstance(number, int) or isinstance(number, bool):\n",
        "    if not isinstance(number, int):\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # FIX2: a latest row round of 1.0 or true passes as round 1.
        "--supersede-accepted drops the latest round's type check",
        REVIEW_LEDGER,
        "    if not isinstance(latest_round, int) or isinstance(latest_round, bool):\n",
        "    if False:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # FIX1: --supersede-accepted's --by skips the one-line / UTF-8 check,
        # so a lone surrogate is written and the success line then crashes.
        "--reject writes a --by it cannot print",
        REVIEW_LEDGER,
        '    by = _one_line_arg(by, "--by", "--reject")\n',
        '    if not isinstance(by, str) or not by.strip():\n'
        '        raise LedgerError("--reject needs --by <who is rejecting>")\n',
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # FIX1: plain --accept writes a --by it cannot print or that spans lines.
        "--accept writes a --by it cannot print",
        REVIEW_LEDGER,
        '    by = _one_line_arg(by, "--by", "--accept")\n',
        '    if not isinstance(by, str) or not by.strip():\n'
        '        raise LedgerError("--accept needs --by <who is accepting>")\n',
        ("tests/test_review_reject_accepted.py::"
         "test_plain_reject_and_accept_refuse_a_name_they_cannot_write"),
    ),
    (
        # N1: a fullwidth or zero-width lookalike passes the reserved prefix.
        "the auto: prefix test stops folding lookalikes",
        REVIEW_LEDGER,
        '    folded = unicodedata.normalize("NFKC", name).casefold()\n',
        "    folded = name.lower()\n",
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # N2: only \n and \r count as line breaks again.
        "a one-line argument may carry a Unicode line break",
        REVIEW_LEDGER,
        "    if any(ch in _LINE_BREAKS for ch in value):\n",
        '    if "\\n" in value or "\\r" in value:\n',
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # N3: argparse prefix matching lets `--super` reach the flag.
        "review_ledger.py accepts abbreviated flags",
        REVIEW_LEDGER,
        "    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], "
        "allow_abbrev=False)\n",
        "    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])\n",
        ("tests/test_review_correct_acceptance.py::"
         "test_an_abbreviated_flag_is_a_usage_error"),
    ),
    (
        # Review of 1b9ce429, FIX2: a receipt the round's verdict cannot carry
        # is superseded as if it were readable.
        "--supersede-accepted takes a receipt the verdict cannot carry",
        REVIEW_LEDGER,
        '    if receipt.get("kind") not in wanted:\n',
        "    if False:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # FIX2: a receipt naming no bundle is superseded.
        "--supersede-accepted takes a receipt with no bundle",
        REVIEW_LEDGER,
        '    if not isinstance(receipt.get("bundle_sha256"), str) or not _SHA256_RE.fullmatch(\n'
        '            receipt["bundle_sha256"]):\n',
        "    if False:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # Review of 4357247c, FIX1: a receipt bound to another bundle or base
        # is superseded as if it were the round's.
        "--supersede-accepted takes a receipt bound to another bundle",
        REVIEW_LEDGER,
        '    if (receipt["bundle_sha256"] != latest.get("bundle_sha256") or not isinstance(base, str)\n'
        '            or not base or base != latest.get("base")):\n',
        "    if False:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # Review of 55135844, FIX2: a receipt missing what its kind records
        # is superseded as if it were readable.
        "--supersede-accepted takes a receipt lacking what its kind records",
        REVIEW_LEDGER,
        "    if unreadable:\n",
        "    if False:\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # Review of 55135844, FIX1: a correction rewrites a receipt bound to
        # another bundle or base.
        "--correct-acceptance takes a receipt bound to another bundle",
        REVIEW_LEDGER,
        '        if (receipt.get("bundle_sha256") != latest.get("bundle_sha256")\n',
        "        if (False\n",
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # Review of b077446e: an auto receipt whose findings are not the round's.
        "--supersede-accepted takes an auto receipt with another round's findings",
        REVIEW_LEDGER,
        '            and receipt["findings"] == latest.get("findings")  # review of b077446e\n',
        "            and True\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # Review of dc538c79, FIX1: a correction takes a receipt naming no bundle.
        "--correct-acceptance takes a receipt naming no bundle",
        REVIEW_LEDGER,
        "        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):\n",
        "        if False:\n",
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # Review of dc538c79, FIX2: an auto receipt with no witness count.
        "--supersede-accepted takes an auto receipt with no witness count",
        REVIEW_LEDGER,
        "            and type(ignored) is int and ignored == 0"
        "  # pylint: disable=unidiomatic-typecheck\n",
        "            and True\n",
        ("tests/test_review_reject_accepted.py::"
         "test_supersede_is_refused_and_changes_nothing"),
    ),
    (
        # Review of 1b9ce429, FIX1: --correct-acceptance on a ticket that is
        # no longer ACCEPTED.
        "--correct-acceptance ignores the state",
        REVIEW_LEDGER,
        "        if current != ACCEPTED:\n",
        "        if False:\n",
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # FIX1: --correct-acceptance on a receipt for an older round.
        "--correct-acceptance takes a receipt for an older round",
        REVIEW_LEDGER,
        '                or latest.get("verdict") != "FINDINGS" or latest.get("round") != number\n',
        '                or latest.get("verdict") != "FINDINGS"\n',
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # Review of 1b9ce429, FIX3: --status shows a null history as empty.
        "--status shows a malformed history as empty",
        REVIEW_LEDGER,
        '            "superseded": data.get("superseded", []),\n',
        '            "superseded": data.get("superseded") or [],\n',
        ("tests/test_review_reject_accepted.py::"
         "test_status_shows_a_malformed_history_as_it_is"),
    ),
    (
        # Review of 7351594b: a float latest round passes as the receipt's.
        "--correct-acceptance takes a float latest round",
        REVIEW_LEDGER,
        '                or type(latest.get("round")) is not int):'
        '  # pylint: disable=unidiomatic-typecheck\n',
        '                or False):\n',
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    (
        # Review of 7351594b: an old accepter it cannot print is corrected.
        "--correct-acceptance takes an old accepter it cannot print",
        REVIEW_LEDGER,
        '            _one_line_arg(was, "accepted_by")\n',
        "            pass\n",
        "tests/test_review_correct_acceptance.py::test_correction_refused",
    ),
    # L-0522: the delta gate. Each mutation removes ONE check on a fixture
    # where that check is the only one that can stale the receipt, so the
    # mutant answers an unsafe KEEP (exit 0) and the named test goes red.
    ("delta gate: identity ignores the old blob id", REVIEW_DELTA,
     '    return (entry["status"], src, entry["old_mode"], entry["new_mode"], entry["old_id"],\n',
     '    return (entry["status"], src, entry["old_mode"], entry["new_mode"], None,\n',
     _D + "test_merge_resolved_to_the_reviewed_bytes_over_mains_edit_is_stale"),
    ("delta gate: identity ignores the new blob id", REVIEW_DELTA,
     '            entry["new_id"])\n',
     '            None)\n',
     _D + "test_ticket_file_edited_after_review_committed_is_stale"),
    ("delta gate: a dirty review is not caught", REVIEW_DELTA,
     '    if rebuilt != receipt.get("bundle_sha256"):\n',
     '    if False:\n',
     _D + "test_dirty_review_whose_edit_was_discarded_is_stale"),
    ("delta gate: step 2 rebuilds the reviewed bundle as a plain diff again (pre-T-0100)",
     REVIEW_DELTA,
     "        tree = review_patch._ticket_base_tree(root, base, head_tree, tmp_dir,  "
     "# pylint: disable=protected-access\n"
     "                                              head=head, merged=merged)[0]\n",
     "        tree = _tree(root, base)\n",
     _D + "test_receipt_on_a_merged_main_bundle_survives_a_bump_and_anchor_refresh"),
    ("delta gate: a rewritten history is not caught", REVIEW_DELTA,
     '    if not _is_ancestor(root, head, "HEAD"):\n',
     '    if False:\n',
     _D + "test_review_head_missing_or_not_an_ancestor_is_stale"),
    ("delta gate: a path only in the current delta is skipped", REVIEW_DELTA,
     '        if er is None or ec is None:\n',
     '        if er is None and ec is not None:\n            continue\n        if ec is None:\n',
     _D + "test_new_non_exempt_file_after_review_is_stale"),
    ("delta gate: a path only in the reviewed delta is skipped", REVIEW_DELTA,
     '        if er is None or ec is None:\n',
     '        if ec is None:\n            continue\n        if er is None:\n',
     _D + "test_reviewed_change_reverted_is_stale"),
    ("delta gate: version normalised at any depth", REVIEW_DELTA,
     '            locations = [("version",)]\n',
     '            locations = [k for k in _json_spans(new_raw) if k[-1:] == ("version",)]\n',
     _D + "test_nested_version_key_change_is_stale"),
    ("delta gate: marketplace versions not bound to the bumped plugin", REVIEW_DELTA,
     '        if entry["name"] in bumped:\n'
     '            if entry.get("version") != bumped[entry["name"]]:\n'
     '                raise ValueError(f"marketplace {entry[\'name\']} version is not its plugin.json\'s")\n'
     '            locations.append(("plugins", i, "version"))\n',
     '        locations.append(("plugins", i, "version"))\n',
     _D + "test_marketplace_other_plugin_version_change_is_stale"),
    ("delta gate: the code-map glob widened to a prefix", REVIEW_DELTA,
     '    "codemap": (".crew/codemap/**/*.md",),\n',
     '    "codemap": (".crew/codemap*/**/*.md",),\n',
     _D + "test_look_alike_dir_with_an_anchor_only_change_is_stale"),
    ("delta gate: the code-map glob loses its file type", REVIEW_DELTA,
     '    "codemap": (".crew/codemap/**/*.md",),\n',
     '    "codemap": (".crew/codemap/**",),\n',
     _D + "test_non_md_file_under_codemap_with_anchor_only_change_is_stale"),
    ("delta gate: the matcher folds case like fnmatch", REVIEW_DELTA,
     "fnmatch.fnmatchcase(names[j], pat[i])",
     "fnmatch.fnmatch(names[j], pat[i])",
     _D + "test_matcher_is_case_sensitive"),
    ("delta gate: a code map is normalised whole, not by its anchor", REVIEW_DELTA,
     '        return _replace_spans(text, [found[0].span(1)]) if len(found) == 1 else None\n',
     '        return "" if len(found) == 1 else None\n',
     _D + "test_code_map_body_edited_after_review_is_stale"),
    ("delta gate: a rules file skips its source-map check", REVIEW_DELTA,
     '        if judged.get(source) is not True or _exempt_class(source or "") != "codemap":\n',
     '        if False:\n',
     _D + "test_rules_whose_source_map_changed_beyond_its_anchor_is_stale"),
    ("delta gate: an exempt path keeps no status, mode or binary rule", REVIEW_DELTA,
     '    return (entry["status"] in _EXEMPT_STATUS and entry["old_mode"] in _EXEMPT_OLD_MODES\n',
     '    return True or (entry["status"] in _EXEMPT_STATUS and entry["old_mode"] in _EXEMPT_OLD_MODES\n',
     _D + "test_exempt_path_deleted_is_stale"),
    ("check E: no range is diffed", REVIEW_DELTA,
     '        for a, b, label in ranges:\n',
     '        for a, b, label in ():\n',
     _D + "test_excluded_file_added_before_review_is_stale"),
    ("check E: every graphify-out/ path is excepted", REVIEW_DELTA,
     '        if (path in EXCLUDED_EXCEPTIONS and entry["status"] == "M" and not entry["binary"]\n',
     '        if (path.startswith("graphify-out/") and entry["status"] == "M" and not entry["binary"]\n',
     _D + "test_non_excepted_graph_file_present_before_review_modified_after_is_stale"),
    ("delta gate: skip-worktree and assume-unchanged pass", REVIEW_DELTA,
     '        if rec and (rec[0] == "S" or rec[0].islower()):\n',
     '        if False:\n',
     _D + "test_skip_worktree_edit_is_stale"),
    ("delta gate: a gitlink passes", REVIEW_DELTA,
     '            if rec.startswith(review_patch.SUBMODULE_MODE + " "):\n',
     '            if False:\n',
     _D + "test_reviewed_gitlink_unchanged_since_is_still_stale"),
    ("delta gate: no train entry falls back to the default ref", REVIEW_DELTA,
     '    if where != "ok":\n        raise Stale(',
     '    if where != "ok":\n        return "main"\n        raise Stale(',
     _D + "test_no_train_state_is_stale"),
    ("delta gate: an exception reads as kept", REVIEW_DELTA,
     '        return False, f"{COULD_NOT_TELL}: {exc}", None\n',
     '        return True, "kept", {"head": "0" * 40, "base": "0" * 40, "ref": "?", '
     '"identical": [], "anchor_only": [], "exempt": []}\n',
     _D + "test_git_failing_inside_the_gate_reads_could_not_tell"),
    ("delta gate: several merge bases accepted", REVIEW_DELTA,
     '    if len(merge_bases) != 1:\n',
     '    if not merge_bases:\n',
     _D + "test_criss_cross_merge_bases_are_stale"),
    ("preflight: a delta-kept receipt short-circuits before the gate", REVIEW_RUN,
     '    if clean and message.startswith("receipt kept by delta gate"):\n',
     '    if False:\n',
     _D + "test_preflight_delta_kept_on_an_unverified_tree_does_not_short_circuit"),
    ("check_receipt: check E skipped", REVIEW_LEDGER,
     '    if not ok_e:\n        return False, f"receipt is stale: {why_e}"\n',
     '',
     _D + "test_excluded_only_change_stales_the_fast_path"),
    ("delta gate: a diagram header normalised whole", REVIEW_DELTA,
     '        return _replace_spans(text, [found[0].span(1)])\n',
     '        return _replace_spans(text, [(start, end if end >= 0 else len(text))])\n',
     _D + "test_diagram_generated_from_date_change_is_stale"),
    ("delta gate: a diagram header form not checked", REVIEW_DELTA,
     '        if not any(form.fullmatch(line) for form in _DIAGRAM_HEADER_FORMS):\n'
     '            return None\n',
     '',
     _D + "test_diagram_invalid_header_form_is_stale"),
    ("delta gate: the working state judged, the clean check skipped", REVIEW_DELTA,
     '    tree, problem = _clean_head_tree(root)\n',
     '    tree, problem = working_tree(root), None\n',
     _D + "test_committed_edit_restored_only_in_the_working_tree_is_stale"),
    ("delta gate: git status not checked", REVIEW_DELTA,
     '    if first:\n',
     '    if False:\n',
     _D + "test_untracked_file_after_a_catch_up_is_stale"),
    ("autopilot: a refresh beyond an anchor routes to review", CREW_AUTOPILOT,
     '    if not ok and review_ledger.review_delta.ANCHORED_BEYOND in message:\n',
     '    if False:\n',
     _AP + "test_autopilot_refresh_beyond_anchor_stops_for_a_human"),
    ("autopilot: the beyond-anchor guard only with rounds left", CREW_AUTOPILOT,
     '    if not ok and review_ledger.review_delta.ANCHORED_BEYOND in message:\n',
     '    if not ok and review_ledger.review_delta.ANCHORED_BEYOND in message '
     'and ledger.get("rounds_left", 0) >= 1:\n',
     _AP + "test_autopilot_refresh_beyond_anchor_with_zero_rounds_left_names_the_refresh"),
    ("check E: the before-review range dropped", REVIEW_DELTA,
     '        ranges = ((_tree(root, base), head_tree, _FIRST_RANGE),\n'
     '                  (head_tree,',
     '        ranges = ((head_tree,',
     _D + "test_excluded_file_added_before_review_is_stale"),
    ("check E: binary never detected", REVIEW_PATCH,
     '        entry["binary"] = rows[entry["path"]] == ("-", "-")\n',
     '        entry["binary"] = False\n',
     _D + "test_binary_graph_file_change_is_stale"),
    # L-0739: committed .work/ text changes in the reviewed range are in the
    # bundle; check E fails only on what the bundle could not show. Each run by
    # hand against the tracked file, restored with `git checkout`.
    ("L-0739: check E refuses every committed .work change again (the old exclusion)", REVIEW_DELTA,
     '            problem, shown = _excluded_problem(root, a, b, label, shown=label == _FIRST_RANGE)\n',
     '            problem, shown = _excluded_problem(root, a, b, label, shown=False)\n',
     _D + "test_committed_work_text_change_reviewed_in_the_bundle_is_current"),
    ("L-0739: the old exclusion, seen by promote-gate", REVIEW_DELTA,
     '            problem, shown = _excluded_problem(root, a, b, label, shown=label == _FIRST_RANGE)\n',
     '            problem, shown = _excluded_problem(root, a, b, label, shown=False)\n',
     "tests/test_promote_gate_review.py::"
     "test_a_committed_work_text_change_in_the_reviewed_range_is_admitted"),
    ("L-0739: the before-review range dropped, an old-builder receipt", REVIEW_DELTA,
     '        ranges = ((_tree(root, base), head_tree, _FIRST_RANGE),\n'
     '                  (head_tree,',
     '        ranges = ((head_tree,',
     _D + "test_committed_work_change_under_an_old_builder_receipt_is_stale"),
    ("L-0739: check E never proves the receipt's bundle carried the change", REVIEW_DELTA,
     '        if carried and not _bundle_carried(root, receipt, base, head):\n',
     '        if False:\n',
     _D + "test_committed_work_change_under_an_old_builder_receipt_is_stale"),
    ("L-0739: the bundle stops appending the committed excluded-path section", REVIEW_PATCH,
     '        patch += section\n',
     '        patch += b""\n',
     "tests/test_review_patch.py::test_committed_work_text_change_is_appended_to_the_bundle"),
    ("L-0739: the bundle includes a force-added path the repo ignores", REVIEW_PATCH,
     '    skip = ignored(root, [e["path"] for e in candidates])\n',
     '    skip = set()\n',
     "tests/test_review_patch.py::test_a_range_with_nothing_includable_builds_the_old_bytes"),
    ("L-0739: check E takes a force-added path the repo ignores as carried", REVIEW_DELTA,
     '        ignored = review_patch.ignored(root, [e["path"] for e in entries\n',
     '        ignored = set() and review_patch.ignored(root, [e["path"] for e in entries\n',
     _D + "test_excluded_file_added_before_review_is_stale"),
    ("L-0739: a binary or non-100644 .work file is included", REVIEW_PATCH,
     '    if modes != {_TEXT_MODE}:\n',
     '    if False:\n',
     _D + "test_binary_executable_or_symlink_work_file_in_range_is_stale"),
    ("delta gate: manifests compared as parsed values", REVIEW_DELTA,
     '    return _strip_spans(raw, spans)\n',
     '    return json.loads(_strip_spans(raw, spans))\n',
     _D + "test_manifest_bool_to_int_is_stale"),
    ("delta gate: a pinned base_sha ignored", REVIEW_DELTA,
     '    R = base_sha or _resolve(root, ref)  # pylint: disable=invalid-name\n',
     '    R = _resolve(root, ref)  # pylint: disable=invalid-name\n',
     _D + "test_check_receipt_judges_the_passed_base_sha"),
    # L-0712: no silent same-family review. The first four are the feature
    # half's hand mutations (PR #578), registered here; the rest are the
    # harness half's. Each was run alone against the tracked file and went red.
    ("L-0712: a gone pin's fallback dispatches to claude again", CREW_STATE,
     '        out.update({"provider": provider, "model": model, "family": fam,\n',
     '        out.update({"provider": "claude", "model": model, "family": fam,\n',
     _PT + "test_a_gone_pin_never_names_claude_on_claude_work"),
    ("L-0712: the fallback walk keeps an author-family candidate", CREW_STATE,
     '        if fam in authors:\n            if via == "fallback":\n',
     '        if False:\n            if via == "fallback":\n',
     _PT + "test_a_gone_pin_on_claude_work_falls_back_to_kimi_never_claude"),
    ("L-0712: an empty walk runs the same-family fallback unasked", CREW_STATE,
     '    if same_family_ok and owner is not None:\n',
     '    if owner is not None:\n',
     _PT + "test_no_cross_family_provider_answering_is_incomplete_not_claude"),
    ("L-0712: the status share ignores a claude model family", CREW_STATUS,
     '    if provider == author or (isinstance(fam, str) and fam.strip().lower() == author):\n',
     '    if provider == author:\n',
     "tests/test_status.py::"
     "test_status_reads_a_claude_model_family_as_same_family_whatever_the_provider"),
    ("L-0712: review_run's family guard removed", REVIEW_RUN,
     '    if refusal:\n        _err(refusal)\n        return EXIT_USAGE\n',
     '    if False:\n        _err(refusal)\n        return EXIT_USAGE\n',
     _SF + "test_an_author_family_reviewer_is_refused_with_no_round_spent"),
    ("L-0712: an empty --authors reads as no author family", REVIEW_RUN,
     '    if authors and not unknown_source and fam is not None and fam not in authors:\n',
     '    if not unknown_source and fam is not None and fam not in authors:\n',
     _SF + "test_an_empty_authors_is_could_not_tell_and_refused"),
    ("L-0712: a no-reviewer outcome is written as a round", REVIEW_LEDGER,
     '        unreviewed = data.setdefault("unreviewed", [])\n',
     '        unreviewed = data.setdefault("rounds", [])\n',
     _RL + "test_no_reviewer_on_a_fresh_ticket_leaves_both_rounds"),
    ("L-0712: a same-family reservation is not labelled", REVIEW_LEDGER,
     '        if same_family is not None:\n            row.update(',
     '        if False:\n            row.update(',
     _SF + "test_an_explicit_same_family_choice_runs_and_is_labelled"),
    ("L-0712: a same-family CLEAN receipt drops the label", REVIEW_LEDGER,
     '            if row.get("same_family") is True:\n',
     '            if False:\n',
     _RL + "test_a_clean_same_family_round_receipt_says_same_family"),
    ("L-0712: a same-family label does not bar auto-accept", REVIEW_LEDGER,
     '    if row.get("same_family", False) is not False:\n',
     '    if False:\n',
     _RL + "test_a_same_family_labelled_row_is_never_auto_accepted"),
    ("L-0712: an unknown author source reads as proven", REVIEW_RUN,
     '    unknown_source = getattr(args, "author_source", None) == "unknown"\n',
     '    unknown_source = False\n',
     _SF + "test_an_unknown_author_source_is_could_not_tell_and_refused"),
    ("L-0712: --probe skips the family guard", REVIEW_RUN,
     '            refusal, _ = family_guard(args)\n            if refusal:\n',
     '            refusal, _ = family_guard(args)\n            if False:\n',
     _SF + "test_the_probe_asks_the_family_guard_before_calling_codex"),
    ("L-0712: --resolve-run resolves the fallback with no probe", REVIEW_RUN,
     # R-10 re-anchor: the probed provider is `probed` (codex by default), not a literal.
     'available=lambda p, m: p != probed if whole else (p, m or None) != gone)',
     'available=None)',
     _SF + "test_resolve_run_dispatches_the_resolved_fallback"),
    ("L-0712: /crew:status drops the no-reviewer count", CREW_STATUS,
     '    return f", {len(unreviewed)} with no reviewer (INCOMPLETE, refunded)"\n',
     '    return ""\n',
     _SF + "test_status_shows_a_no_reviewer_outcome_on_the_ticket_line"),
    ("L-0712: a null no-reviewer record reads as none", CREW_STATUS,
     '    if unreviewed == []:\n',
     '    if unreviewed is None or unreviewed == []:\n',
     _SF + "test_status_never_counts_a_malformed_no_reviewer_record_as_refunded"),
    ("L-0712: a Claude reservation with no --authors goes through unlabelled", REVIEW_RUN,
     '        if fam in (None, "claude") and reason is None:\n',
     '        if False:  # pylint: disable=using-constant-test\n',
     _SF + "test_a_claude_reservation_with_no_authors_is_refused_with_no_round_spent"),
    ("L-0712: --round beside --reserve-only exempts a reservation from the guard", REVIEW_RUN,
     '        if fam in (None, "claude") and reason is None:\n',
     '        if getattr(args, "round", None) is None and fam in (None, "claude") and reason is None:\n',
     _SF + "test_every_claude_reservation_with_no_authors_is_refused"),
    ("L-0712: review_ledger.py --reserve skips the family guard", REVIEW_LEDGER,
     '            if refusal:\n                print("ROUND=")\n',
     '            if False:  # pylint: disable=using-constant-test\n                print("ROUND=")\n',
     _SF + "test_the_ledger_cli_reservation_asks_the_same_family_guard"),
    ("L-0712: review_ledger.py --reserve drops the same-family label", REVIEW_LEDGER,
     '            ok, number, message = reserve(root, args.ticket, args.provider, args.model,\n'
     '                                          same_family=label)\n',
     '            ok, number, message = reserve(root, args.ticket, args.provider, args.model,\n'
     '                                          same_family=None)\n',
     _SF + "test_the_ledger_cli_reserves_a_cross_family_or_labelled_round"),
    ("L-0712: a no-reviewer outcome never spends a Codex limit marker", REVIEW_LIMIT,
     '    if consumed_by_no_reviewer(mark, ledger.get("unreviewed")):\n        return None\n',
     '',
     "tests/test_review_limit.py::test_a_no_reviewer_outcome_after_a_limit_spends_the_marker"),
    ("L-0712: an older no-reviewer outcome spends a newer limit marker", REVIEW_LIMIT,
     'or when >= at:\n',
     'or when < at:\n',
     "tests/test_review_limit.py::test_a_no_reviewer_outcome_before_the_limit_leaves_the_marker"),
    ("L-0712: review_ledger.py --reserve loads a second review_ledger module", REVIEW_LEDGER,
     '            sys.modules.setdefault("review_ledger", sys.modules[__name__])\n',
     '',
     _SF + "test_a_bad_same_family_reason_on_the_ledger_cli_is_a_handled_refusal"),
    ("L-0712: the metrics row ignores the same-family label", REVIEW_METRICS,
     '                              same_family=review.get("same_family") is True),\n',
     '                              same_family=False),\n',
     _SF + "test_a_same_family_round_is_named_so_in_the_metrics_row"),
    ("L-0712: --resolve-run reads a Codex limit as one model gone", REVIEW_RUN,
     'whole = status in (5, 7)',
     'whole = False',
     _SF + "test_resolve_run_dispatches_the_resolved_fallback"),
    ("L-0712: --resolve-run falls back on any probe exit", REVIEW_RUN,
     '    if status in (5, 6, 7):\n        import crew_config',
     '    if status in (1, 2, 5, 6, 7):\n        import crew_config',
     _SF + "test_resolve_run_names_no_fallback_unless_the_probe_said_unavailable"),
    ("L-0712: --resolve-run never hands the fallback model to the runner", REVIEW_RUN,
     '    elif fallback.startswith("codex "):\n'
     '        provider, model = "codex", fallback[len("codex "):]\n',
     '',
     _SF + "test_resolve_run_dispatches_the_resolved_fallback"),
    ("L-0712: --resolve-run launches Codex for a Kimi fallback", REVIEW_RUN,
     'provider, model = "kimi", fallback[len("kimi "):]',
     'provider, model = "codex", fallback[len("kimi "):]',
     _SF + "test_resolve_run_launches_the_resolved_provider"),
    ("L-0712: --resolve-run launches Codex after a probe error", REVIEW_RUN,
     '    provider = model = ""\n',
     '    provider, model = "codex", qa_model\n',
     _SF + "test_resolve_run_launches_the_resolved_provider"),
    ("L-0712: the launch next: line ignores the resolved model", REVIEW_RUN,
     '    context.models = dict(models, **({provider: model} if provider else {}))',
     '    context.models = models',
     _SF + "test_resolve_run_launches_the_resolved_provider"),
    ("L-0712: an owner-accepted same-family receipt drops the label", REVIEW_LEDGER,
     '        if row.get("same_family") is True:\n            data["receipt"]["same_family"] = True\n'
     '        data["state"] = ACCEPTED\n',
     '        data["state"] = ACCEPTED\n',
     _SF + "test_an_owner_accepted_same_family_round_keeps_the_label"),
    ("L-0712: /crew:status counts a malformed no-reviewer record", CREW_STATUS,
     '            isinstance(e, dict) and e.get("verdict") == "INCOMPLETE"\n'
     '            and e.get("refunded") is True for e in unreviewed):\n',
     '            isinstance(e, (dict, str)) for e in unreviewed):\n',
     _SF + "test_status_never_counts_a_malformed_no_reviewer_record_as_refunded"),
    # L-0780 (scope A): a missing or unexpected status is could-not-tell, never "nothing to gate".
    # Every `old` below must occur exactly once in review_status.py; test_review_status.py
    # (test_every_review_status_sabotage_anchor_occurs_exactly_once) turns the gate red if not.
    ("L-0780: a non-object status row is skipped instead of refused", REVIEW_STATUS,
     '    if not all(isinstance(item, dict) for item in statuses):\n'
     '        return UNKNOWN, f"a status of {sha[:12]} is not an object: could not tell"\n'
     '    rows = [item for item in statuses if item.get("context") == CONTEXT]\n',
     '    rows = [item for item in statuses if isinstance(item, dict)\n'
     '            and item.get("context") == CONTEXT]\n',
     _RS + "test_verdict_a_non_object_status_row_is_could_not_tell"),
    ("L-0780: no status on the head reads as allow", REVIEW_STATUS,
     '        return UNKNOWN, (f"no {CONTEXT} status on {sha[:12]}: this head has no published "\n',
     '        return ALLOW, (f"no {CONTEXT} status on {sha[:12]}: this head has no published "\n',
     _RS + "test_verdict_no_crew_review_row_is_could_not_tell"),
    ("L-0780: the status reply is not compared with the head asked about", REVIEW_STATUS,
     '    if reply.get("sha") != sha:\n',
     '    if False:\n',
     _RS + "test_verdict_a_reply_that_is_not_the_expected_shape_is_could_not_tell"),
    ("L-0780: a truncated statuses list is trusted", REVIEW_STATUS,
     '    if type(total) is not int or total != len(statuses):  # pylint: disable=unidiomatic-typecheck\n',
     '    if False:\n',
     _RS + "test_verdict_a_reply_that_is_not_the_expected_shape_is_could_not_tell"),
    ("L-0780: two crew/review rows are accepted", REVIEW_STATUS,
     '    if len(rows) != 1:\n',
     '    if False:\n',
     _RS + "test_verdict_two_crew_review_rows_is_could_not_tell"),
    ("L-0780: a failure status stops blocking", REVIEW_STATUS,
     '    if state in ("failure", "error"):\n',
     '    if False:\n',
     _RS + "test_verdict_failure_and_error_block"),
    ("L-0780: a pending status reads as allow", REVIEW_STATUS,
     '    if state != "success":\n',
     '    if state not in ("success", "pending"):\n',
     _RS + "test_verdict_non_final_or_unknown_state_is_could_not_tell"),
    ("L-0780: a success with open BLOCKs allows", REVIEW_STATUS,
     '    if match.group(1) != "0":\n',
     '    if False:\n',
     _RS + "test_verdict_success_with_open_blocks_blocks"),
    ("L-0780: the description is matched by prefix, not in full", REVIEW_STATUS,
     '    match = SCHEMA.fullmatch(description) if isinstance(description, str) else None\n',
     '    match = SCHEMA.match(description) if isinstance(description, str) else None\n',
     _RS + "test_verdict_success_with_a_description_off_schema_is_could_not_tell"),
    ("L-0780: a failed status lookup reads as allow", REVIEW_STATUS,
     '        return UNKNOWN, f"could not read the status of {sha[:12]}: {_one_line(err or out, 200)}"\n',
     '        return ALLOW, f"could not read the status of {sha[:12]}: {_one_line(err or out, 200)}"\n',
     _RS + "test_check_gh_failures_are_could_not_tell"),
    ("L-0780: --head is matched by prefix, not in full", REVIEW_STATUS,
     '    if head is not None and not (isinstance(head, str) and _SHA_RE.fullmatch(head)):\n',
     '    if head is not None and not (isinstance(head, str) and _SHA_RE.match(head)):\n',
     _RS + "test_cli_hostile_head_is_rejected_before_any_output"),
    ("L-0780: --pr and --head together, or neither, are accepted", REVIEW_STATUS,
     '    if (pr is None) == (head is None):\n',
     '    if False:\n',
     _RS + "test_cli_needs_exactly_one_of_pr_and_head"),
    ("L-0780: an API description keeps its newlines and odd characters", REVIEW_STATUS,
     '    return re.sub(r"[^\\x20-\\x7e]+", " ", str(text)).strip()[:limit]\n',
     '    return str(text)[:limit]\n',
     _RS + "test_check_output_is_one_line_whatever_the_api_description_holds"),
    ("L-0780: any host name containing github.com is taken as GitHub", REVIEW_STATUS,
     r'_SLUG_RE = re.compile(r"(?:git@|ssh://git@|https://(?:[^@/\s]+@)?)github\.com[:/]+"' + "\n",
     r'_SLUG_RE = re.compile(r".*github\.com[:/]+"' + "\n",
     _RS + "test_repo_slug_accepts_only_github_com"),
    ("L-0780: a duplicate JSON key resolves to its last value", REVIEW_STATUS,
     '        return json.loads(text, object_pairs_hook=_no_duplicate_keys,\n'
     '                          parse_constant=_no_constant), True\n',
     '        return json.loads(text), True\n',
     _RS + "test_check_a_duplicate_key_or_nan_cannot_hide_a_failure"),
    ("L-0780: invalid UTF-8 from gh is repaired instead of refused", REVIEW_STATUS,
     '        out = b"".join(out_chunks).decode("utf-8")\n',
     '        out = b"".join(out_chunks).decode("utf-8", errors="replace")\n',
     _RS + "test_check_invalid_utf8_beside_a_valid_success_is_could_not_tell"),
    ("L-0780: the gh output size is not capped", REVIEW_STATUS,
     '            if total > limit:\n',
     '            if False:\n',
     _RS + "test_check_output_over_the_cap_is_could_not_tell"),
    ("L-0780: gh found through a relative PATH entry is run by that relative path", REVIEW_STATUS,
     '    exe = os.path.abspath(found)\n',
     '    exe = found\n',
     _RS + "test_check_finds_gh_through_a_relative_path_entry"),
    ("L-0780: the provider and family in the description may be any non-space text", REVIEW_STATUS,
     '(?:clean|owner-accepted|auto-accepted) [!-~]+/[!-~]+ ',
     r'(?:clean|owner-accepted|auto-accepted) \S+/\S+ ',
     _RS + "test_verdict_success_with_a_description_off_schema_is_could_not_tell"),
    ("L-0780: check_receipt drops the could-not-tell wording for a missing ledger", REVIEW_LEDGER,
     '                       f"tell whether head {_head_note(root)} was reviewed: a review ledger "\n',
     '                       f"tell whether head {_head_note(root)} was REVIEWED: a review ledger "\n',
     "tests/test_review_receipt.py::"
     "test_check_receipt_without_a_ledger_says_could_not_tell_and_names_head"),
    # --- L-0770: the pinned merged-main rebuild and scope_base --base ------
    ("L-0770: _ticket_base_tree ignores a pinned merged commit", REVIEW_PATCH,
     '    if merged is None:\n        merged = merged_main.resolve(root, base_sha, head)\n',
     '    merged = merged_main.resolve(root, base_sha, head)\n',
     _PIN + "test_a_pinned_rebuild_after_landing_is_the_reviewed_bundle[caught-up]"),
    ("L-0770: reviewed_bundle drops its merged pin", REVIEW_DELTA,
     '                                              head=head, merged=merged)[0]\n',
     '                                              head=head)[0]\n',
     _PIN + "test_a_pinned_rebuild_after_landing_is_the_reviewed_bundle[caught-up]"),
    ("L-0770: a pin at or before the start still drops", MERGED_MAIN,
     '    if older:\n        return {"ref": ref, "commit": full, "applies": False,\n',
     '    if False:\n        return {"ref": ref, "commit": full, "applies": False,\n',
     _PIN + "test_a_pin_before_the_start_drops_nothing"),
    ("L-0770: a pin that names no commit is used anyway", MERGED_MAIN,
     '    if not full:\n        return {"ref": ref, "commit": None, "applies": False,\n',
     '    if False:\n        return {"ref": ref, "commit": None, "applies": False,\n',
     _PIN + "test_a_pin_that_names_no_commit_is_could_not_tell[0000000000000000000000000000000000000000]"),
    ("L-0770: scope_base --base hands back HEAD on the base branch again", SCOPE_BASE,
     '        if empty:\n            sys.stderr.write(f"scope-base: {empty}\\n")\n',
     '        if False:\n            sys.stderr.write(f"scope-base: {empty}\\n")\n',
     _SB + "test_cli_base_on_the_default_branch_with_no_record_is_could_not_tell"),
    ("L-0770: scope_base --base refuses a ticket branch at its fork point", SCOPE_BASE,
     '    if branch and _branch_name(branch, remotes, local=True) != '
     '_branch_name(ref, remotes):\n        return None\n',
     '',
     _SB + "test_cli_base_on_a_ticket_branch_at_its_fork_point_is_still_head"),
    ("L-0770: scope_base reads refs/heads/<base> as another branch", SCOPE_BASE,
     '    ref = ref.removeprefix("refs/heads/")\n    if local:\n        return ref\n'
     '    ref = ref.removeprefix("refs/remotes/")\n',
     '',
     _SB + "test_cli_base_on_the_configured_base_branch_in_any_spelling_is_could_not_tell[main]"),
    ("L-0770: scope_base reads another remote's base branch as a ticket branch", SCOPE_BASE,
     '    for remote in remotes:\n        if ref.startswith(remote + "/"):\n',
     '    for remote in ():\n        if ref.startswith(remote + "/"):\n',
     _SB + "test_cli_base_on_a_base_branch_of_another_remote_is_could_not_tell"),
    ("L-0770: scope_base reads a failed remote listing as not the base-branch case", SCOPE_BASE,
     '    if remotes is None:\n',
     '    if False:\n',
     _SB + "test_cli_base_reads_a_failed_remote_listing_as_could_not_tell"),
    ("L-0770: scope_base refuses a start recorded at the current HEAD", SCOPE_BASE,
     '    if source != "merge-base":\n        return None\n',
     '',
     _SB + "test_cli_base_on_the_default_branch_with_a_record_at_head_is_the_record"),
    ("L-0770: scope_base reads a failed probe as not the base-branch case", SCOPE_BASE,
     '    if not head or problem or not ref:\n',
     '    if not head or problem or not ref:\n        return None\n',
     _SB + "test_cli_base_reads_a_failed_probe_as_could_not_tell"),
    ("L-0770: pinned reads a failed ancestry probe as an applied pin", MERGED_MAIN,
     '    if older is None:\n        return {"ref": ref, "commit": None, "applies": False,\n',
     '    if False:\n        return {"ref": ref, "commit": None, "applies": False,\n',
     _PIN + "test_a_pin_whose_ancestry_git_cannot_answer_is_could_not_tell"),
    ("L-0770: pinned accepts a commit from unrelated history", MERGED_MAIN,
     '    if not crew_common.git_out(root, "merge-base", full, str(base_sha)):\n',
     '    if False:\n',
     _PIN + "test_a_pin_from_unrelated_history_is_could_not_tell"),
    ("L-0770: scope_base strips the remote from HEAD's local branch name", SCOPE_BASE,
     '    if local:\n        return ref\n',
     '',
     _SB + "test_cli_base_on_a_ticket_branch_named_like_the_remote_base_is_still_head"),
    ("L-0770: pinned lets a NUL name raise out of git_out", MERGED_MAIN,
     '    except ValueError:\n        full = None\n',
     '    except ImportError:\n        full = None\n',
     _PIN + "test_a_pin_that_names_no_commit_is_could_not_tell[\\x00]"),
    ("L-0726: --prepare reads an unreadable dispatch record as no record", REVIEW_RUN,
     '        except OSError as exc:\n            return None, f"{path}: {exc.__class__.__name__}"\n'
     '        if os.path.isdir(path):',
     '        except OSError as exc:\n            return 0, None\n        if os.path.isdir(path):',
     _SP + "test_prepare_unknown_is_not_empty"),
    ("L-0726: --prepare reads an unreadable INDEX as no active ticket", REVIEW_RUN,
     '    except OSError as exc:\n        return None, f"{path}: {exc.__class__.__name__}"\n    text = raw.decode(',
     '    except OSError as exc:\n        return None, "none"\n    text = raw.decode(',
     _SP + "test_prepare_unknown_is_not_empty"),
    ("L-0726: --prepare ignores an unreadable review ledger", REVIEW_RUN,
     '    if ledger.get("state") == review_ledger.UNKNOWN:',
     '    if False:',
     _SP + "test_prepare_unknown_is_not_empty"),
    ("L-0726: --prepare reads an unreadable verify map as absent", REVIEW_RUN,
     '    except (OSError, ValueError) as exc:\n        return "unknown", {}, f"{path}: {exc.__class__.__name__}"',
     '    except (OSError, ValueError) as exc:\n        return "absent", {}, None',
     _SP + "test_prepare_unknown_is_not_empty"),
    ("L-0726: --prepare judges staleness against HEAD, not the resolved base", REVIEW_RUN,
     'code, stamped = _git(root, "log", "-1", "--format=%ct", base)',
     'code, stamped = _git(root, "log", "-1", "--format=%ct", "HEAD")',
     _SP + "test_prepare_staleness_uses_resolved_base"),
    ("L-0726: --prepare reserves a round", REVIEW_RUN,
     '    _out(f"ROUNDS_LEFT={ledger.get(\'rounds_left\')}")',
     '    review_ledger.reserve(root, ticket, "codex", "")\n    _out(f"ROUNDS_LEFT={ledger.get(\'rounds_left\')}")',
     _SP + "test_prepare_reserves_nothing"),
    ("L-0726: --prepare matches specialists against no file", REVIEW_RUN,
     '        hits = [f for f in changed if any(_gate_matches(f, p) for p in paths)]',
     '        hits = []',
     _SP + "test_prepare_specialists_and_gaps"),
    ("L-0726: the landmine cap is dropped from the prompt", REVIEW_PROMPT,
     '    if total > LANDMINE_CAP:',
     '    if False:',
     _SP + "test_prepare_matches_pre_cut_goldens"),
    ("L-0726: the merge-train exit loses its next: action", REVIEW_RUN,
     '    EXIT_TRAIN: "wait for the merge train:',
     '    EXIT_TRAIN + 1000: "wait for the merge train:',
     _SP + "test_every_exit_path_prints_one_next_line_by_reason"),
    ("L-0726: the eligible providers come back in reverse order", REVIEW_RUN,
     '    return [p for p in ok if p in PROVIDERS]',
     '    return [p for p in reversed(ok) if p in PROVIDERS]',
     _SP + "test_prepare_eligible_order_matches_models"),
    ("L-0726: --prepare ignores a pinned qa.provider and walks qa.order", REVIEW_RUN,
     '        return [self.pinned] if self.pinned else list(self.eligible)',
     '        return list(self.eligible)',
     _SP + "test_prepare_follows_a_pinned_provider_not_qa_order"),
    ("L-0726: a models row with a truthy non-boolean eligible is eligible", REVIEW_RUN,
     'if isinstance(c, dict) and c.get("eligible") is True and isinstance(c.get("provider"), str)]',
     'if isinstance(c, dict) and c.get("eligible") and isinstance(c.get("provider"), str)]',
     _SP + "test_a_models_row_that_is_not_well_formed_is_not_eligible_and_not_a_crash"),
    ("L-0726: a verify rule that is not an object is skipped as no specialist", REVIEW_RUN,
     '        if not isinstance(rule, dict):\n'
     '            return "unknown", {}, f"{path}: rule {number} is not an object"\n',
     '        if not isinstance(rule, dict):\n            continue\n',
     _SP + "test_prepare_a_verify_rule_that_is_not_an_object_is_could_not_tell"),
    ("L-0726: a dispatch file that is not a regular file still supplies a timestamp", REVIEW_RUN,
     '            if os.path.isfile(path):\n                review_checks.read_regular(path, os.path.dirname(path))\n',
     '',
     _SP + "test_prepare_a_dispatch_record_that_cannot_be_read_as_a_regular_file_is_could_not_tell"),
    ("L-0726: an unlistable codemap reads as no landmines", REVIEW_PROMPT,
     '    try:\n        names = sorted(os.listdir(folder))\n    except FileNotFoundError:\n        names = []\n',
     '    try:\n        names = sorted(os.listdir(folder))\n    except OSError:\n        names = []\n',
     _SP + "test_prepare_a_codemap_that_cannot_be_listed_is_could_not_tell_not_no_landmines"),
    ("L-0726: a scope_base answer with a failing exit is trusted as the base", REVIEW_RUN,
     '    if base and code != 0:\n',
     '    if False:\n',
     _SP + "test_a_failed_scope_base_with_an_answer_is_not_a_base"),
    ("L-0726: a descendant holding a child's pipe holds the wait open", REVIEW_RUN,
     '        proc.communicate(timeout=POST_KILL_TIMEOUT)\n',
     '        proc.communicate()\n',
     _SP + "test_a_descendant_holding_the_pipe_open_cannot_hold_the_wait_open"),
    ("L-0836: a failed kill leaves the wait on the child unbounded", REVIEW_RUN,
     '            pass\n    try:\n        proc.communicate(timeout=POST_KILL_TIMEOUT)\n',
     '            pass\n    try:\n        proc.wait()\n',
     _SP + "test_a_child_that_survives_the_kill_cannot_hold_the_wait_open"),
)

# R-10: the provider registry, one probe per attempt, and a limit that confers no
# authority (tests/test_review_providers.py). Each row is a way the refactor could
# double-probe, let a probe answer stand in for the family guard, or read a limit as
# a same-family licence.
REVIEW_PROVIDERS = os.path.join(CREW, "hooks", "scripts", "review_providers.py")
_RP = "tests/test_review_providers.py::"
_PROBE_GUARD = ('            refusal, _ = family_guard(args)\n            if refusal:\n'
                '                _err(refusal)\n                return EXIT_USAGE\n'
                '            if row.probe == review_providers.IN_LAUNCH:\n')
R10_MUTATIONS = (
    ("R-10 S1: --probe --provider kimi calls the Kimi probe", REVIEW_RUN,
     '            if row.probe == review_providers.IN_LAUNCH:\n'
     '                _out(f"PROBE={PROBE_DEFERRED}")\n',
     '            if row.probe == review_providers.IN_LAUNCH:\n'
     '                kimi_probe.probe(args.model or None)\n'
     '                _out(f"PROBE={PROBE_DEFERRED}")\n',
     _RP + "test_t6_a_kimi_attempt_defers_the_probe_to_its_own_launch"),
    ("R-10 S2: the codex run path probes again before it launches", REVIEW_RUN,
     '    row = review_providers.ROWS[args.provider]\n'
     '    cmd = command_for(args.provider, exe, args.root, prompt, args.model, args.effort)\n',
     '    row = review_providers.ROWS[args.provider]\n'
     '    probe(args)\n'
     '    cmd = command_for(args.provider, exe, args.root, prompt, args.model, args.effort)\n',
     _RP + "test_t4_a_codex_attempt_probes_once_and_reviews_once"),
    ("R-10 S3: --resolve-run grants same-family on a limit", REVIEW_RUN,
     '            config, "qa", "review", author=(args.authors or "").split(),\n',
     '            config, "qa", "review", author=(args.authors or "").split(),\n'
     '            same_family_ok=status == 5,\n',
     _RP + "test_mb2_mb3_a_limited_or_failed_codex_never_resolves_to_the_author_family"),
    ("R-10 S4: the family guard stands down while a limit is recorded", REVIEW_RUN,
     '    authors = {a.strip().lower() for a in args.authors.replace(",", " ").split() '
     'if a.strip()}\n',
     '    if review_limit.recorded(args.root, args.ticket):\n        return None, None\n'
     '    authors = {a.strip().lower() for a in args.authors.replace(",", " ").split() '
     'if a.strip()}\n',
     _RP + "test_mb1_a_codex_limit_does_not_let_a_claude_round_reserve"),
    ("R-10 S5: the probe reads any provider's limit marker as its own", REVIEW_RUN,
     '    if mark and (mark.get("provider") or "codex") == row.name:\n',
     '    if mark:\n',
     _RP + "test_ma6_an_old_marker_is_codexs_and_never_copilots"),
    ("R-10 S5: a codex marker answers a copilot probe", REVIEW_RUN,
     '    if mark and (mark.get("provider") or "codex") == row.name:\n',
     '    if mark:\n',
     _RP + "test_ma6_a_codex_marker_never_answers_for_copilot"),
    ("R-10 S6: any Copilot failure reads as limited", REVIEW_PROVIDERS,
     '             _copilot_command, _raw_final, _no_limit),\n',
     '             _copilot_command, _raw_final, lambda error, stderr: error or stderr or "x"),\n',
     _RP + "test_t8_a_failing_copilot_probe_is_never_limited"),
    ("R-10 S7: --probe skips the family guard (codex)", REVIEW_RUN,
     '            refusal, _ = family_guard(args)\n            if refusal:\n',
     '            refusal, _ = family_guard(args)\n            if False:\n',
     _RP + "test_mb4_a_barred_codex_probe_makes_no_call_whatever_the_marker"),
    ("R-10 S7: --probe skips the family guard (kimi)", REVIEW_RUN,
     '            refusal, _ = family_guard(args)\n            if refusal:\n',
     '            refusal, _ = family_guard(args)\n            if False:\n',
     _RP + "test_mb6_a_refused_kimi_probe_says_kimi_and_never_deferred"),
    ("R-10 S8: kimi's deferred answer comes before the family guard", REVIEW_RUN,
     _PROBE_GUARD,
     '            if row.probe == review_providers.IN_LAUNCH:\n'
     '                _out(f"PROBE={PROBE_DEFERRED}")\n                return EXIT_CLEAN\n'
     + _PROBE_GUARD,
     _RP + "test_mb6_a_refused_kimi_probe_says_kimi_and_never_deferred"),
    ("R-10 S8: kimi's deferred answer before the guard drops its warning", REVIEW_RUN,
     _PROBE_GUARD,
     '            if row.probe == review_providers.IN_LAUNCH:\n'
     '                _out(f"PROBE={PROBE_DEFERRED}")\n'
     '                _out("PROBE_DETAIL=kimi probes inside its own launch, before any '
     'round is reserved")\n                return EXIT_CLEAN\n'
     + _PROBE_GUARD,
     _RP + "test_ma7_an_allowed_kimi_probe_answers_deferred_with_no_call[b-no-authors]"),
    ("R-10 S9: the retry stops keeping the events file (registry)", REVIEW_RUN,
     'RETRY_KEPT = ("out.txt", "stderr.txt") + review_providers.EVENTS_FILES\n',
     'RETRY_KEPT = ("out.txt", "stderr.txt")\n',
     _RP + "test_registry_keeps_the_public_tuples_and_every_row_is_whole"),
    ("R-10 S9: the retry stops keeping the events file (round)", REVIEW_RUN,
     'RETRY_KEPT = ("out.txt", "stderr.txt") + review_providers.EVENTS_FILES\n',
     'RETRY_KEPT = ("out.txt", "stderr.txt")\n',
     _RP + "test_t5_a_retried_codex_round_never_probes_and_keeps_its_events"),
    ("R-10 S10: --probe refuses every in-launch provider (over-tight)", REVIEW_RUN,
     '            if row.needs_model and not args.model:\n',
     '            if row.probe == review_providers.IN_LAUNCH:\n                return EXIT_USAGE\n'
     '            if row.needs_model and not args.model:\n',
     _RP + "test_ma7_an_allowed_kimi_probe_answers_deferred_with_no_call"),
    ("R-10 S11: a refused probe's next: says Codex whatever was probed", REVIEW_RUN,
     '            return (f"{shown} was refused by the family guard or a usage error, '
     'nothing was "\n',
     '            return ("Codex was refused by the family guard or a usage error, '
     'nothing was "\n',
     _RP + "test_mb6_a_refused_kimi_probe_says_kimi_and_never_deferred"),
)
REVIEW_FIX_MUTATIONS += R10_MUTATIONS

# CLDDEV-280: object ids are 40 characters in a SHA-1 repository, 64 in a SHA-256 one.
_WIDE = 're.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")'
_REVIEW_CHECKS = os.path.join(CREW, "hooks", "scripts", "review_checks.py")
_FULL_ID_TEST = "test_an_id_that_is_not_40_or_64_lower_case_hex_is_not_a_full_sha"
_LENGTHS_TEST = "test_anchor_lengths_accepted_by_the_delta_gate"
CLDDEV_280_MUTATIONS = (
    ("CLDDEV-280: a delta review takes 40-character ids only", REVIEW_DELTA,
     "_FULL_SHA = " + _WIDE, '_FULL_SHA = re.compile(r"[0-9a-f]{40}")',
     _D + "test_sha256_added_changed_and_deleted_files_keep_the_receipt"),
    ("CLDDEV-280: a full id may be any length from 40 to 64", REVIEW_DELTA,
     "_FULL_SHA = " + _WIDE, '_FULL_SHA = re.compile(r"[0-9a-f]{40,64}")',
     _D + _FULL_ID_TEST),
    ("CLDDEV-280: a full id may carry a trailing newline", REVIEW_DELTA,
     "not _FULL_SHA.fullmatch(sha)", "not _FULL_SHA.match(sha)",
     _D + _FULL_ID_TEST),
    ("CLDDEV-280: an anchor takes 40 characters at most", REVIEW_DELTA,
     '_ANCHOR_ID = r"(?:[0-9a-f]{64}|[0-9a-f]{7,40})"', '_ANCHOR_ID = r"[0-9a-f]{7,40}"',
     _D + _LENGTHS_TEST),
    ("CLDDEV-280: an anchor may be any length from 7 to 64", REVIEW_DELTA,
     '_ANCHOR_ID = r"(?:[0-9a-f]{64}|[0-9a-f]{7,40})"', '_ANCHOR_ID = r"[0-9a-f]{7,64}"',
     _D + _LENGTHS_TEST),
    ("CLDDEV-280: the 64-zero null id is read as a blob", REVIEW_PATCH,
     '    return object_id in ("0" * 40, "0" * 64)\n', '    return object_id == "0" * 40\n',
     _D + "test_sha256_added_map_re_anchored_at_the_full_id_keeps_the_receipt"),
    ("CLDDEV-280: the 64-zero null id is a base for the linters", REVIEW_PATCH,
     '    return object_id in ("0" * 40, "0" * 64)\n', '    return object_id == "0" * 40\n',
     "tests/test_review_checks.py::test_a_null_old_id_means_the_file_has_no_base"),
    ("CLDDEV-280: the linters no longer check for the null id", _REVIEW_CHECKS,
     ' and old and not review_patch.is_null_id(old) \\\n', ' and old \\\n',
     "tests/test_review_checks.py::test_a_null_old_id_means_the_file_has_no_base"),
    ("CLDDEV-280: a path absent at HEAD always gets the 40-zero null id", REVIEW_DELTA,
     '        return "000000", "0" * len(tree)', '        return "000000", "0" * 40',
     _D + "test_sha256_reviewed_deletion_main_also_made_keeps_the_receipt"),
    ("CLDDEV-280: --head takes 40-character ids only", REVIEW_STATUS,
     "_SHA_RE = " + _WIDE, '_SHA_RE = re.compile(r"[0-9a-f]{40}")',
     _RS + "test_a_64_character_head_reaches_the_status_lookup"),
    ("CLDDEV-280: --head may be any length from 40 to 64", REVIEW_STATUS,
     "_SHA_RE = " + _WIDE, '_SHA_RE = re.compile(r"[0-9a-f]{40,64}")',
     _RS + "test_cli_hostile_head_is_rejected_before_any_output"),
)
REVIEW_FIX_MUTATIONS += CLDDEV_280_MUTATIONS
