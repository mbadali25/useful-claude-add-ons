"""The CLDDEV-417 mutations: how crew starts its Python files. Same tuple shape as `sabotage.py`'s MUTATIONS --
(label, target, find, replace, test) -- and appended to it there. Run `sabotage.py`, not this file.

Each puts back one way for a start to differ from the others: a flag dropped, the row's environment passed on as it
came, or the caller's own settings kept. The starts under a row are held by the sweep and by a test that runs them by
hand, since the cleared environment hides them from a run through the dispatcher.
"""
import os

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "scripts")
HOOK = os.path.join(SCRIPTS, "crew_hook.py")
SH = os.path.join(SCRIPTS, "crew-hook.sh")
PS1 = os.path.join(SCRIPTS, "crew-hook.ps1")
CI = os.path.join(SCRIPTS, "crew_instructions.py")
GATE = os.path.join(SCRIPTS, "verify-gate.sh")
_T = "tests/test_crew_hook_launch.py::"
_G = "tests/test_crew_hook_launch_gate.py::test_the_record_helper_starts_alone_and_a_rule_keeps_its_environment"
_EVENT = _T + "test_an_event_starts_its_files_alone[PreToolUse-bash-plain-True-runs0-{}]"
_ENV = _T + "test_the_environment_of_a_row_holds_only_what_crew_sets"
_HAND = _T + "test_a_wrapper_started_by_hand_starts_its_file_and_that_files_child_alone[{}]"
_BYTECODE = _T + "test_the_no_bytecode_setting_is_kept[no-bytecode-{}]"
_FLAGS = "-E -s -X utf8 ${PYTHONDONTWRITEBYTECODE:+-B} "
_LAUNCH = f'CREW_HOOK_POSIX_TMP=/tmp "$1" {_FLAGS}"$DIR/crew_hook.py"'
_CHILD = '[sys.executable, "-E", "-s", "-X", "utf8", *(["-B"] if sys.dont_write_bytecode else []),'


def _launcher(label, flags, test):
    return (f"python launch: crew-hook.sh {label}", SH, _LAUNCH, _LAUNCH.replace(_FLAGS, flags), test)


def _gate(call, before, after, case):
    """One of the gate's eight record calls without its flags."""
    find = f'{before}"$PY" {_FLAGS}"$FP_DIR/verify_record.py" {after}'
    return (f"python launch: the gate's {call} call has no flags", GATE, find, find.replace(_FLAGS, ""),
            f"{_G}[{case}]")


def _wrapper(name, module, case):
    find = f'"$PY" {_FLAGS}"$DIR/{module}.py"'
    return (f"python launch: {name} has no flags", os.path.join(SCRIPTS, name), find, find.replace(_FLAGS, ""),
            _HAND.format(case))


WINDOWS_ENTRIES = (
    ("python launch: crew-hook.ps1 has no flags", PS1, "$crewArgs = '-E -s -X utf8 '\n", "$crewArgs = ''\n",
     _T + "test_the_powershell_launcher_passes_the_same_flags[PreToolUse-bash-plain]"),
    ("python launch: the generated Codex command has no flags", CI,
     "{_ps_quote(python)} {' '.join(crew_hook.OWN_FLAGS)} ", "{_ps_quote(python)} ",
     _T + "test_the_generated_codex_command_starts_alone[plain]"),
)
PYTHON_LAUNCH_MUTATIONS = WINDOWS_ENTRIES + (
    _launcher("has no flags", "", _EVENT.format("direct")),
    _launcher("loses -E", _FLAGS.replace("-E ", ""), _EVENT.format("direct")),
    _launcher("loses -s", _FLAGS.replace("-s ", ""), _T + "test_the_users_own_site_folder_is_not_read"),
    _launcher("loses -X utf8", _FLAGS.replace("-X utf8 ", ""),
              _T + "test_every_python_start_in_the_harness_shell_files_has_the_flags[crew-hook.sh-1]"),
    _launcher("loses -B", _FLAGS.replace("${PYTHONDONTWRITEBYTECODE:+-B} ", ""),
              _BYTECODE.format("PreToolUse-bash-plain")),
    ("python launch: scope-guard.sh uses -I, which drops the folder of crew's own modules",
     os.path.join(SCRIPTS, "scope-guard.sh"), f'"$PY" {_FLAGS}"$DIR/scope_guard.py"',
     f'"$PY" {_FLAGS.replace("-E -s", "-I")}"$DIR/scope_guard.py"',
     _T + "test_an_awkward_but_ordinary_setup_judges_as_before[wrapper]"),
    ("python launch: a direct row has no flags unless it names some", HOOK,
     "defaults=(OWN_FLAGS,))\n", "defaults=((),))\n", _T + "test_every_direct_row_has_the_flags"),
    ("python launch: a direct row loses -B", HOOK,
     '    no_bytecode = ("-B",) if env.get(_NO_BYTECODE) else ()', "    no_bytecode = ()",
     _BYTECODE.format("PreCompact-manual")),
    ("python launch: a row gets the caller's environment as it came", HOOK,
     "            return dict(python_env(row.script, child_env), ", "            return dict(child_env, ",
     _EVENT.format("wrapper")),
    ("python launch: the verify gate's rules lose the caller's settings", HOOK,
     'CALLERS_PYTHON = frozenset({"verify-gate.sh"})\n', "CALLERS_PYTHON = frozenset()\n", _ENV),
    ("python launch: a row reads the user's own site folder", HOOK,
     '    return dict(kept, **_UTF8, PYTHONNOUSERSITE="1")\n', "    return dict(kept, **_UTF8)\n", _ENV),
    ("python launch: a name in small letters is passed on", HOOK,
     '            if not name.upper().startswith("PYTHON") or', '            if not name.startswith("PYTHON") or',
     _ENV),
    ("python launch: the caller's PYTHONUTF8 is kept, not set", HOOK,
     '    return dict(kept, **_UTF8, PYTHONNOUSERSITE="1")\n',
     '    return dict(kept, **dict(_UTF8, PYTHONUTF8=env.get("PYTHONUTF8", "1")), PYTHONNOUSERSITE="1")\n', _ENV),
    ("python launch: the scope guard's child judge has no flags", os.path.join(SCRIPTS, "scope_guard.py"),
     _CHILD, "[sys.executable,", _HAND.format("judge")),
    ("python launch: the scope guard's further reading has no flags", os.path.join(SCRIPTS, "scope_built.py"),
     _CHILD, "[sys.executable,", _HAND.format("fold")),
    _wrapper("scope-guard.sh", "scope_guard", "judge"),
    _wrapper("approval-hook.sh", "approval_hook", "approval"),
    _wrapper("completion-audit.sh", "completion_audit", "audit"),
    _gate("inflight-settle", "  ", "inflight-settle", "stop-killed-run"),
    _gate("first tree-snapshot", "TREE_PRE=$(", "tree-snapshot --stable", "ci"),
    _gate("first coverage snapshot", "COVER_SNAP0=$(", "tree-snapshot", "all-coverage"),
    _gate("second coverage snapshot", "COVER_SNAP1=$(", "tree-snapshot", "all-coverage"),
    _gate("progress", "| ", "progress", "ci"),
    _gate("last tree-snapshot", "TREE_POST=$(", "tree-snapshot --stable", "ci"),
    _gate("passes-save", "| ", "passes-save", "ci"),
    _gate("passes-clear", "    ", "passes-clear", "ci-moved-tree"),
)
