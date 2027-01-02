"""Gate parity mutations for the sabotage runner, numbered by the fault they plant."""
import os

from sabotage_tooling import CHECKER, VERIFY_JSON

_TESTS = os.path.dirname(os.path.abspath(__file__))
_RUNNER = os.path.join(_TESTS, "verify_gate_parity.py")
_OUTPUT = os.path.join(os.path.dirname(_TESTS), "hooks", "scripts", "verify_gate_output.py")
_RECEIPT = os.path.join(os.path.dirname(_TESTS), "hooks", "scripts", "ci_receipt.py")
_PARITY = "tests/test_verify_gate_parity.py::"
_OUTPUT_TEST = "tests/test_verify_gate_port_output.py::"
_CHECKER_SUITE = ("tests/test_review_contracts.py::"
                  "test_tooling_alone_checker_passes_its_must_block_must_allow_suite")

GATE_PORT_MUTATIONS = (
    (
        "26. two unreadable observations compare equal", _RUNNER,
        "    if any(v is not None and not _known(name, v) for v in (sh, py)):",
        "    if isinstance(sh, UNREADABLE) and isinstance(py, UNREADABLE):\n"
        "        return Result(EQUAL)\n"
        "    if any(v is not None and not _known(name, v) for v in (sh, py)):",
        _PARITY + "test_unreadable_never_equal[plain-unreadable]",
    ),
    (
        "27. an empty case inventory passes", _RUNNER,
        "if not active or sorted(active) != sorted(expected) or",
        "if (active and sorted(active) != sorted(expected)) or",
        _PARITY + "test_run_requires_exact_inventory[empty]",
    ),
    (
        "28. undeclared absence on both sides compares equal", _RUNNER,
        "COULD_NOT_TELL if sh == py == ABSENT and not absent else EQUAL",
        "EQUAL",
        _PARITY + "test_read_and_absent[undeclared-absence]",
    ),
    (
        "29. the price normaliser accepts any number of seconds", _RUNNER,
        "not _positive(price) or not math.isfinite(elapsed) or price > math.ceil(elapsed)",
        "type(price) not in (int, float) or not math.isfinite(elapsed)",
        _PARITY + "test_price_seconds_bounded_by_own_elapsed_time[above]",
    ),
    (
        "30. the fixture sentinel is never checked", _RUNNER,
        "_read(side.sentinel) == READ(marker) and current and", "current and",
        _PARITY + "test_validate_requires_original_sentinel",
    ),
    (
        "31. a timeout silently skips the case", _RUNNER,
        "        except (OSError, ValueError, subprocess.SubprocessError) as exc:",
        "        except TimeoutError:\n"
        "            continue\n"
        "        except (OSError, ValueError, subprocess.SubprocessError) as exc:",
        _PARITY + "test_timeout_marks_every_field_unknown",
    ),
    (
        "32. NOT_COMPARED needs no list entry", _RUNNER,
        "    _require(None not in (sh, py) or",
        "    if entry is None and None in (sh, py):\n"
        "        return Result(NOT_COMPARED)\n"
        "    _require(None not in (sh, py) or",
        _PARITY + "test_not_compared_requires_entry_and_true_claim",
    ),
    (
        "35. the receipt omits one optional gate module", _RECEIPT,
        '_HOOKS + "verify_gate_output.py",', "",
        _PARITY + "test_every_gate_module_is_in_optional_receipt",
    ),
    (
        "36. the second side's expected exit code is ignored", _RUNNER,
        "if run.code != case.exits[i]:", "if i == 0 and run.code != case.exits[i]:",
        _PARITY + "test_wrong_absolute_exit_even_when_comparison_agrees[right]",
    ),
    (
        "37. a missing stderr witness is ignored", _RUNNER,
        "return mode and mode.encode() in run.stderr", "return bool(mode)",
        _PARITY + "test_missing_witness_prevents_comparison[one]",
    ),
    (
        "38. the start command need not match the declared interpreter", _RUNNER,
        " or side.command[0] != interpreter\n"
        '            or not side.command[-1].endswith(".sh" if bash else ".py")', "",
        _PARITY + "test_wrong_start_command",
    ),
    (
        "39. fewer cases than listed pass", _RUNNER,
        "sorted(active) != sorted(expected)", "not set(active) <= set(expected)",
        _PARITY + "test_run_requires_exact_inventory[short]",
    ),
    (
        "40. a field without a plant is accepted", _RUNNER,
        "set(fields) == set(FIELDS)", "set(fields) <= set(FIELDS)",
        _PARITY + "test_plants_cover_exactly_the_fields",
    ),
    (
        "41. a stated difference is accepted after the sides agree", _RUNNER,
        '        _require(sh != py, "out of date entry")',
        "        if sh == py:\n"
        "            return Result(DIFFERS_AS_STATED)",
        _PARITY + "test_equal_now_invalidates_entry[shell]",
    ),
    (
        "42. Python can miss its stated value", _RUNNER,
        "if v != getattr(entry, k)", 'if k == "sh" and v != getattr(entry, k)',
        _PARITY + "test_stated_values_are_absolute[python-off]",
    ),
    (
        "43. equal bytes of an unknown shape compare equal", _RUNNER,
        "        return Result(COULD_NOT_TELL)\n    if entry:",
        "        return Result(EQUAL if isinstance(sh, READ) and sh == py else COULD_NOT_TELL)\n    if entry:",
        _PARITY + "test_unknown_shape_even_with_equal_bytes[F10-{]",
    ),
    (
        "51. a stated entry can name a nonexistent case", _RUNNER,
        "by_name.get(e.case)",
        "by_name.get(e.case, next(iter(by_name.values()), None) if e.kind == DIFFERS_AS_STATED else None)",
        _PARITY + "test_invalid_table_refused_before_start[unknown-case]",
    ),
    (
        "52. a goes-on verdict suffices without the rule witness file", _RUNNER,
        "isinstance(witness, READ) and re.search(_VERDICT, run.stderr, re.M)",
        "re.search(_VERDICT, run.stderr, re.M)",
        _PARITY + "test_goes_on_needs_rule_file_and_verdict[file]",
    ),
    (
        "55. pricing passes without the rule zero trace", _RUNNER,
        'run.trace != b"rule0\\n"', 'run.trace not in (None, b"rule0\\n")',
        _PARITY + "test_pricing_needs_trace_and_map_change[trace]",
    ),
    (
        "56. NOT_COMPARED accepts confirmed Python absence", _RUNNER,
        '_require(None in (sh, py), "out of date exemption")',
        '_require(None in (sh, py) or py == ABSENT, "out of date exemption")',
        _PARITY + "test_not_compared_invalid_when_python_has_value[absent]",
    ),
    (
        "58. index entries are ignored", _RUNNER,
        "return version, tuple(entries), extensions", "return version, (), extensions",
        _PARITY + "test_index_entries",
    ),
    (
        "59. index flags are dropped", _RUNNER,
        "entries.append((mode, oid, flags, extended,", "entries.append((mode, oid,",
        _PARITY + "test_index_flags[assume]",
    ),
    (
        "60. regular file contents are ignored", _RUNNER,
        'extra = normalise("F2", READ(path.read_bytes()), root=side.root)', 'extra = b""',
        _PARITY + "test_other_paths[rewrite]",
    ),
    (
        "61. git directory contents are skipped", _RUNNER,
        "in _walk(side.root):", 'in _walk(side.root, skip={side.repo / ".git"}):',
        _PARITY + "test_other_paths[.git/config]",
    ),
    (
        "62. unknown index extensions are accepted", _RUNNER,
        '_require(tag in (b"TREE",', '_require(True or tag in (b"TREE",',
        _PARITY + "test_invalid_index[extension]",
    ),
    (
        "63. exclusions are missing from the report", _RUNNER,
        "lines.extend(EXCLUSIONS)", "lines.extend(())",
        _PARITY + "test_report_exclusions[False]",
    ),
    (
        "64. case kinds are missing from the report", _RUNNER,
        'lines.append(f"case {case.name}: {left} against {right}"', 'lines.append(f"case {case.name}"',
        _PARITY + "test_report_kinds",
    ),
    (
        "65. equal values override declared absence", _RUNNER,
        "    if absent:", "    if absent and sh != py:",
        _PARITY + "test_declared_absence[both]",
    ),
    (
        "66. the elapsed limit is ignored", _RUNNER,
        "limit is None or int(m[1]) > limit", "limit is None",
        _PARITY + "test_elapsed_limit[budget]",
    ),
    (
        "67. the pair runs outside the MSYS pin", _RUNNER,
        "with msys_tmp_pinned(resolve_bash(), probe):", "if True:",
        "tests/test_msys_tmp_pin.py::test_every_crew_test_that_overrides_tmp_does_it_inside_the_pin",
    ),
    (
        "68. Linux orphans are not looked for", _RUNNER,
        "adopted = _adopted(ignore) if ignore is not None else ()", "adopted = ()",
        _PARITY + "test_real_survivor[session]",
    ),
    (
        "69. neither side checks its own changes", _RUNNER,
        "breaches.extend(_breaches(case, i, _moved(baseline[i], current)))", "pass",
        _PARITY + "test_same_damage[rewrite]",
    ),
    (
        "70. only the first side checks its own changes", _RUNNER,
        "breaches.extend(_breaches(case, i, _moved(baseline[i], current)))",
        "if i == 0:\n            breaches.extend(_breaches(case, i, _moved(baseline[i], current)))",
        _PARITY + "test_trust[store-overwrite-second]",
    ),
    (
        "71. the trust store is skipped", _RUNNER,
        "for name in _RECORDER}", 'for name in _RECORDER | {"trust"}}',
        _PARITY + "test_trust[store-overwrite-first]",
    ),
    (
        "72. the account folder is skipped", _RUNNER,
        "for name in _RECORDER}", 'for name in _RECORDER | {"account"}}',
        _PARITY + "test_trust[record-overwrite-first]",
    ),
    (
        "73. missing declared writes are accepted", _RUNNER,
        'if moves.get(path) in (None, "touched"):', 'if moves.get(path) == "touched":',
        _PARITY + "test_writes[neither]",
    ),
    (
        "74. writes may name state files", _RUNNER,
        'and name.partition("/")[0].casefold() != "state"', "",
        _PARITY + "test_invalid_writes[store-writes]",
    ),
    (
        "75. times and file ids are ignored", _RUNNER,
        "elif before[name][1] != after[name][1]:", "elif False:",
        _PARITY + "test_undone[rewrite]",
    ),
    (
        "76. breaches never fail the report", _RUNNER,
        'not counts["failed"] and not breaches', 'not counts["failed"]',
        _PARITY + "test_same_damage[rewrite]",
    ),
    (
        "77. the second run can write to the first side", _RUNNER,
        "fresh = _own(sides[other])", "fresh = _own(sides[other]) if i == 0 else baseline[other]",
        _PARITY + "test_other_side[x-created-1]",
    ),
    (
        "78. a private copy may still consult the real account", _RUNNER,
        "        _isolated(side)", "        pass",
        _PARITY + "test_isolation[unreplaced]",
    ),
    (
        "79. absolute link targets are compared literally", _RUNNER,
        'normalise("F2", READ(os.fsencode(target_name)), root=side.root)', "READ(os.fsencode(target_name))",
        _PARITY + "test_absolute_link",
    ),
    (
        "80. only the main git index is parsed", _RUNNER,
        'path.name == "index" and (folder == git', 'path.name == "index" and folder == git and (folder == git',
        _PARITY + "test_index_refresh[linked-allowed]",
    ),
    (
        "81. silence needs no control", _RUNNER,
        'if witness.startswith("silent:") and', 'if False and witness.startswith("silent:") and',
        _PARITY + "test_silent[missing]",
    ),
    (
        "82. the writer closes stdin immediately after sending", _RUNNER,
        "# Keep the writer open until the gate exits.", "os.close(dst)",
        _PARITY + "test_stdin[held]",
    ),
    (
        "84. only the first price is checked", _RUNNER,
        "for price in prices:", "for price in prices[:1]:",
        _PARITY + "test_forced_prices[above]",
    ),
    (
        "85. breaches are dropped when a field cannot be read", _RUNNER,
        "    breaches = tuple(b for group in changes.values() for b in group)",
        "    for name, group in changes.items():\n"
        "        if any(results[name, key].kind == COULD_NOT_TELL for key in FIELDS):\n"
        "            group.clear()\n"
        "    breaches = tuple(b for group in changes.values() for b in group)",
        _PARITY + "test_breaches_survive_unknown[field]",
    ),
    (
        "86. the private copy's cache counts across sides", _RUNNER,
        "if path.is_relative_to(side.root / _PRIVATE_CACHE):", "if False:",
        _PARITY + "test_private_cache[cache]",
    ),
    (
        "87. the paths a case may touch are not printed", _RUNNER,
        "for i, paths in enumerate(case.touches):", "for i, paths in ():",
        _PARITY + "test_report_touches",
    ),
    (
        "16. a nested session id is taken", _OUTPUT,
        'return bare.count("{") - bare.count("}") == 1', 'return bare.count("{") - bare.count("}") >= 1',
        _OUTPUT_TEST + "test_nested_session",
    ),
    (
        "17. one of two session ids is picked", _OUTPUT,
        "if not key or next(keys, None):", "if not key:",
        _OUTPUT_TEST + "test_two_sessions",
    ),
    (
        "18. an unknown notice goes to the log", _OUTPUT,
        "self._record(is_info(data),", "self._record(True,",
        _OUTPUT_TEST + "test_unknown_notice",
    ),
    (
        "19. unknown is counted as passed", _OUTPUT,
        'if word == "pass":', 'if word in ("pass", "unknown"):',
        _OUTPUT_TEST + "test_unknown_is_failed",
    ),
    (
        "20. a missing counter reads as zero", _OUTPUT,
        "if not _natural(getattr(self, name)):",
        "if getattr(self, name) is None:\n                setattr(self, name, 0)\n"
        "            if not _natural(getattr(self, name)):",
        _OUTPUT_TEST + "test_missing_counter[None-skipped]",
    ),
    (
        "21. a skipped rule is counted as passed", _OUTPUT,
        'if word == "pass":', 'if word in ("pass", "skip77"):',
        _OUTPUT_TEST + "test_skipped_is_not_passed",
    ),
    (
        "22. unchanged though the log failed", _OUTPUT,
        "if detail == LOG and _matches(state):", "if _matches(state):",
        _OUTPUT_TEST + "test_unchanged_needs_the_log",
    ),
    (
        "23. unchanged across sessions", _OUTPUT,
        "stream.read(len(state) + 1) == state", r'stream.read().partition(b"\t")[2] == state.partition(b"\t")[2]',
        _OUTPUT_TEST + "test_unchanged_needs_the_session",
    ),
    (
        "24. a backed-off run replaces the log", _OUTPUT,
        "bool(full) and not self.backed_off and self.may_log", "bool(full) and self.may_log",
        _OUTPUT_TEST + "test_backed_off_keeps_the_log",
    ),
    (
        "46. rule output that looks like a notice goes to the log", _OUTPUT,
        "self._record(False, _bytes(data))", "self._record(is_info(_bytes(data)), _bytes(data))",
        _OUTPUT_TEST + "test_rule_output_is_never_a_notice",
    ),
    (
        "47. an unknown status word is counted nowhere", _OUTPUT,
        "self.failed += 1", 'self.failed += int(word in ("fail", "unknown"))',
        _OUTPUT_TEST + "test_unknown_word_is_failed[0-odd]",
    ),
    (
        "48. unknown extras still give unchanged", _OUTPUT,
        "if counts.digest is None:\n                state = b\"\"",
        "if counts.digest is None:\n                return _Plan(result, [counts.unchanged(plain)])",
        _OUTPUT_TEST + "test_unknown_extras_are_never_unchanged",
    ),
    (
        "49. an unknown total prints no hint", _OUTPUT,
        "if result.code or counts.total or counts.digest is None:", "if result.code or counts.total:",
        _OUTPUT_TEST + "test_unknown_total_gives_the_hint",
    ),
    (
        "53. nesting is measured only at the first text", _OUTPUT,
        " or not _top_level(text[:key.start()])", "",
        _OUTPUT_TEST + "test_nesting_at_the_taken_key",
    ),
    (
        "54. the blocked line is printed for 143", _OUTPUT,
        "if result.code == 2 and not plan.blocked:", "if result.code in (2, 143) and not plan.blocked:",
        _OUTPUT_TEST + "test_no_blocked_line_for_143",
    ),
    (
        "88. the repeat state is written before the text", _OUTPUT,
        "        self._emit(plan)\n        if plan.state is not None:",
        "        if plan.state:\n            _save(STATE, plan.state)\n        self._emit(plan)\n"
        "        if plan.state is not None:",
        _OUTPUT_TEST + "test_first_write_sees_the_old_state",
    ),
    (
        "89. text counts as shown before the writer returned", _OUTPUT,
        "            self.write(2, plan.pieces[index])\n            plan.shown = max(plan.shown, index + 1)",
        "            plan.shown = index + 1\n            self.write(2, plan.pieces[index])",
        _OUTPUT_TEST + "test_flush_inside_the_writer[retry-False-0]",
    ),
)

if os.path.isfile(CHECKER) and os.path.isfile(VERIFY_JSON):
    GATE_PORT_MUTATIONS += (
        (
            "33. HARNESS drops the gate module pattern", CHECKER,
            '    "plugin/crew/hooks/scripts/verify_gate*.py",\n', "",
            _CHECKER_SUITE,
        ),
        (
            "34. HARNESS drops the receipt module", CHECKER,
            '    "plugin/crew/hooks/scripts/ci_receipt.py",\n', "",
            _CHECKER_SUITE,
        ),
        (
            "45. gate-runner drops the gate module pattern", VERIFY_JSON,
            '"plugin/crew/hooks/scripts/verify_match.py", "plugin/crew/hooks/scripts/verify_gate*.py"],',
            '"plugin/crew/hooks/scripts/verify_match.py"],',
            _PARITY + "test_every_shell_gate_rule_selects_python_gate",
        ),
    )
