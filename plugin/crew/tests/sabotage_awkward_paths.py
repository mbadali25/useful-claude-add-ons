"""CLDDEV-418 mutations for sabotage.py.

M2 uses the unarmed Stop control (M3). The launcher source check and the
Linux launcher tests cover the pwd fallback (M8). M7's trust call covers
the project spelling (M9), with the plain approval as its control.
"""
import os

from sabotage_python_launch import GATE, HOOK, SCRIPTS, SH

_T = "tests/test_awkward_paths.py::test_"
_G = "tests/test_verify_gate_awkward_paths.py::test_"
_SOURCE = _T + "native_paths_in_source"
_EDIT = _G + "stop_rechecks_edited_file"
_DIR = 'DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && { pwd -W 2>/dev/null || pwd; })"'
_START = "_command_line(argv)"


def _wrapper(name, case):
    return ("awkward paths: plain pwd in " + name, os.path.join(SCRIPTS, name), _DIR,
            _DIR.replace("{ pwd -W 2>/dev/null || pwd; }", "pwd"), _T + f"wrapper_by_hand[{case}]")


def _project(call):
    return ("awkward paths: PWD for " + call, GATE, call + ' "$GATE_PROJECT_DIR"', call + ' "$PWD"', _EDIT)


def _unconverted(name, test):
    return ("awkward paths: unchanged " + name, GATE, '_crew_native_path_into ' + name + ' "$' + name + '"',
            ":", test)


WINDOWS_ENTRIES = (
    ("awkward paths: plain pwd in the launcher", SH, 'DIR="$(cd "${_src%/*}" && { pwd -W 2>/dev/null || pwd; })"',
     'DIR="$(cd "${_src%/*}" && pwd)"', _T + "writes_from_apostrophe_folder[False-wrapper]"),
    ("awkward paths: start with an argument list", HOOK, _START, "argv", _T + "stop_runs_rule[False-False]"),
    _wrapper("approval-hook.sh", "approval"),
    _wrapper("completion-audit.sh", "audit"),
    ("awkward paths: scope guard uses DIR directly", os.path.join(SCRIPTS, "scope-guard.sh"),
     '"$GUARD_PY"', '"$DIR/scope_guard.py"', _T + "wrapper_by_hand[scope]"),
    _project("check --expect-target --root"),
    _project('verify_fingerprint.py"'),
    _project('scope_report.py"'),
    _unconverted("CHANGED_FILE", _G + "gate_temp_paths[False-one]"),
    _unconverted("PROGRESS_EXTRAS", _G + "gate_temp_paths[False-one]"),
    _unconverted("EXTRAS_FILE", _G + "gate_temp_paths[False-one]"),
    _unconverted("CREW_REPO_CONFIG", _G + "inherited_budget[it's]"),
    ("awkward paths: price path on the caller's PATH", GATE,
     'PATH="${GATE_SAFE_PATH:-/usr/bin:/bin}" _crew_native_path_into PRICE_TARGET',
     "_crew_native_path_into PRICE_TARGET", _G + "price_path_uses_safe_tools[missing]"),
)

AWKWARD_PATH_MUTATIONS = WINDOWS_ENTRIES + (
    ("awkward paths: quote only for spaces", HOOK, _START, "subprocess.list2cmdline(argv)",
     _T + "start_error_names_program"),
    ("awkward paths: plain pwd for bare launcher name", SH, 'DIR="$(pwd -W 2>/dev/null || pwd)"',
     'DIR="$(pwd)"', _SOURCE + "[crew-hook]"),
) + tuple(
    ("awkward paths: plain pwd for " + name, GATE, name + '="$GATE_SCRIPT_DIR"',
     name + '="$(cd "$_crew_srcdir" && pwd)"', _SOURCE + "[verify-gate]")
    for name in ("PRICE_DIR", "REPORT_DIR", "FP_DIR", "SCOPE_DIR")
)
