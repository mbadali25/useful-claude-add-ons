"""CLDDEV-403 mutations (the isolated copy a Kimi role works in), in `sabotage.py`'s tuple shape.

UNWIRED, as `arith_shift_mutations.py` is: `sabotage*.py` is in the review harness (`HARNESS` in
`scripts/check-tooling-pr.py`) and `kimi_box.py` is not, so registering this family there is a
harness-only follow-up. Until then run it with `sabotage.py`'s own machinery:

    cd plugin/crew/tests && python3 -c "import sabotage, kimi_box_mutations as m; \
        sabotage.MUTATIONS = m.KIMI_BOX_MUTATIONS; raise SystemExit(sabotage.main())"

Each entry names the case that has to go red.
"""
import os

_S = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
BOX = os.path.join(_S, "kimi_box.py")
AGENT = os.path.join(_S, "crew_kimi_agent.py")
PROBE = os.path.join(_S, "kimi_probe.py")
_T = "tests/test_kimi_box.py::"
_ROLE = _T + "test_the_role_runs_in_the_copy_and_nowhere_else"
_DENIED = _T + "test_a_denied_name_is_left_out_even_when_tracked"
_RULE = _T + "test_the_rule_denies_reads_outside_the_box"
_WITHHELD = _T + "test_a_secret_in_the_task_or_the_diff_launches_nothing"
_VERSION = _T + "test_an_unverified_version_launches_nothing"
_ESCAPED = _T + "test_an_answer_from_a_run_that_reached_out_is_not_relayed"

KIMI_BOX_MUTATIONS = (
    ("kimi box: Kimi starts in the repository", AGENT,
     "                cmd, workdir, args.timeout, started=started,\n",
     "                cmd, root, args.timeout, started=started,\n", _ROLE),
    ("kimi box: the name list is not used", BOX,
     "    for pattern in DENIED_NAMES:\n", "    for pattern in ():\n", _DENIED + "[.env]"),
    ("kimi box: names are compared with case", BOX,
     "[part.casefold().rstrip(\". \") or part for part", "[part.rstrip(\". \") or part for part",
     _DENIED + "[.ENV]"),
    ("kimi box: a linked directory is followed", BOX,
     "                or not _same(os.path.realpath(path), path))\n", "                )\n",
     _T + "test_a_file_reached_through_a_linked_directory_is_left_out"),
    ("kimi box: content is not scanned", BOX,
     "        rule = secret_rule(data.decode(\"utf-8\", errors=\"replace\"), self.values)\n",
     "        rule = None\n", _T + "test_secret_shaped_content_is_left_out_by_rule_name_only"),
    ("kimi box: Kimi project files are copied", BOX,
     "        if _project_file(rel):\n", "        if False:\n",
     _T + "test_only_crews_own_kimi_project_files_are_in_the_copy"),
    ("kimi box: an unreadable file is skipped", BOX,
     "    except (OSError, ValueError) as exc:\n        raise Refused(f\"the copy",
     "    except (OSError, ValueError) as exc:\n        return tree, scratch\n"
     "        raise Refused(f\"the copy", _T + "test_an_unreadable_file_is_refused"),
    ("kimi box: a failed git call is an empty repository", BOX,
     "    if done.returncode != 0:\n", "    if False:\n",
     _T + "test_a_git_failure_is_refused"),
    ("kimi box: the rule is not written", BOX,
     "        _write(os.path.join(tree, OWN, RULES), rules)\n", "", _RULE),
    ("kimi box: the rule loses its negation", BOX, "[\"Read(!{%s})\"", "[\"Read({%s})\"", _RULE),
    ("kimi box: the workspace is not trusted", AGENT,
     "**{kimi_box.TRUST: \"1\"}", "**{}", _ROLE),
    ("kimi box: any version is used", BOX,
     "    if (said, sys.platform) not in VERIFIED:\n", "    if False:\n", _VERSION),
    ("kimi box: the version answer is ignored", AGENT,
     "    if why:\n        probed = {", "    if False:\n        probed = {", _VERSION),
    ("kimi box: the prompt check is ignored", AGENT,
     "    if why:\n        return unavailable(\"withheld\", why)\n", "", _WITHHELD),
    ("kimi box: the change's files are not checked", AGENT,
     "        if change and not why:\n", "        if False:\n",
     _T + "test_a_change_that_is_withheld_or_cannot_be_told_launches_nothing"),
    ("kimi box: only the new side of a change is scanned", BOX,
     "                 for side in (\"old\", \"new\")\n",
     "                 for side in (\"new\",)\n",
     _T + "test_a_change_is_judged_by_the_file_as_it_was_too"),
    ("kimi box: a ticket file in the bundle is not scanned", BOX,
     "            blobs += sides\n", "",
     _T + "test_a_committed_ticket_file_in_the_bundle_is_judged_too"),
    ("kimi box: a file git does not hold is passed over", BOX,
     "        if None in blobs:\n",
     "        blobs = [b for b in blobs if b is not None]\n        if False:\n",
     _T + "test_a_change_git_cannot_show_is_refused"),
    ("kimi box: short names are compared as written", BOX,
     "    if any(_SHORT_NAME.fullmatch(part) for part in parts):\n", "    if False:\n",
     _DENIED + "[PRODUC~1.TFV]"),
    ("kimi box: backup suffixes are not taken off", BOX,
     "    return _denied(parts) or _denied([_without_backup(part) for part in parts])\n",
     "    return _denied(parts)\n", _DENIED + "[prod.tfvars~]"),
    ("kimi box: a hard link is copied", BOX,
     "                or stat.S_ISREG(info.st_mode) and info.st_nlink > 1\n", "",
     _T + "test_a_hard_link_is_left_out"),
    ("kimi box: the settings shapes are not used", BOX,
     "for name, pattern in _SHARED) + _SETTINGS\n", "for name, pattern in _SHARED)\n",
     _T + "test_a_credential_in_a_settings_file_is_left_out"),
    ("kimi box: a line's end is the text's end", BOX,
     "    return re.compile(text, re.MULTILINE)\n", "    return re.compile(text)\n",
     _T + "test_a_credential_in_a_settings_file_is_left_out"),
    ("kimi box: the repository's own deny rules are not used", BOX,
     "        denied |= hits\n", "",
     _T + "test_the_repositorys_own_deny_rules_are_kept"),
    ("kimi box: unreadable deny rules are no rules", BOX,
     "    if unknown:\n        raise Refused(", "    if False:\n        raise Refused(",
     _T + "test_deny_rules_that_cannot_be_read_or_applied_are_refused"),
    ("kimi box: a NUL byte in a change is passed over", BOX,
     "        if b\"\\0\" in data:  # whatever", "        if False:  # whatever",
     _T + "test_a_change_holding_a_nul_byte_is_withheld"),
    ("kimi box: quoted passwords are not looked for", BOX,
     "        r\"(?i)(?:\" + _PASS", "        r\"(?i)(?!)(?:\" + _PASS",
     _T + "test_a_credential_in_a_settings_file_is_left_out"),
    ("kimi box: a filtered file is copied", BOX,
     "        if rel in self.filtered:\n", "        if False:\n",
     _T + "test_a_file_git_keeps_in_another_form_is_left_out"),
    ("kimi box: a filtered file in a change is sent", BOX,
     "        if _filtered(root, paths):\n", "        if False:\n",
     _T + "test_a_change_to_a_file_git_keeps_in_another_form_is_withheld"),
    ("kimi box: full-path rules are not placed", BOX,
     "    placed = [_placed(rule, root) for rule in full]\n", "    placed = []\n",
     _T + "test_a_full_path_rule_is_kept_in_every_form"),
    ("kimi box: a rule from above the repository is ignored", BOX,
     "            raise Refused(\"a Read deny rule reaches", "            return None\n"
     "            raise Refused(\"a Read deny rule reaches",
     _T + "test_a_rule_that_may_reach_into_the_repository_is_refused"),
    ("kimi box: an answer without the canary is believed", BOX,
     "        if _CANARY not in hits:\n", "        if False:\n",
     _T + "test_deny_rules_that_cannot_be_read_or_applied_are_refused"),
    ("kimi box: no variable counts as secret", BOX,
     "crew_never.ENV_VALUE_MIN and env_guard.is_secret_name(name))\n",
     "crew_never.ENV_VALUE_MIN and False)\n",
     _T + "test_the_secret_named_variables_are_the_callers_own"),
    ("kimi box: a copy left behind is not named", AGENT,
     "    kept = f\"; {left}\" if left else \"\"\n", "    kept = \"\"\n",
     _T + "test_a_copy_left_behind_is_named"),
    ("kimi box: the prompt's text is not scanned", BOX,
     "    rule = secret_rule(prompt, secret_values() if values is None else values)\n",
     "    rule = None\n", _WITHHELD),
    ("kimi box: the change's paths are not checked", BOX,
     "    for rel in paths:\n        pattern =", "    for rel in ():\n        pattern =", _WITHHELD),
    ("kimi box: the audit's answer is ignored", AGENT,
     "    if escaped:\n", "    if False:\n", _ESCAPED),
    ("kimi box: the audit allows any path", BOX,
     "        return os.path.commonpath([real, top]) != top\n", "        return False\n",
     _ESCAPED),
    ("kimi box: a refused copy still launches", AGENT,
     "        if not refused:\n", "        if refused or not refused:\n",
     _T + "test_a_copy_that_cannot_be_made_launches_nothing"),
    ("kimi box: a role gets Grep back", AGENT,
     "    \"explorer\": (\"Read\",),\n", "    \"explorer\": (\"Read\", \"Grep\"),\n",
     "tests/test_crew_kimi_agent.py::test_no_role_may_use_a_shell_or_write_on_kimi"),
    ("kimi box: the child is given the whole environment", PROBE,
     "             if _child_may_have(k, v)}\n", "             }\n",
     _T + "test_a_child_is_given_named_variables_only"),
)
