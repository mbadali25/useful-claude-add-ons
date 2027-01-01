#!/usr/bin/env python3
"""crew_hook.py <Event> [--harness codex]: the one dispatcher behind crew's hooks (L-0727).

hooks.json registers one launcher per event per shell (crew-hook.sh,
crew-hook.ps1). Each runs this file, which picks the event's hook scripts
from `TABLE`, runs them concurrently with the payload it read from stdin, and
merges their results into the single result Claude Code sees. It ports no hook
logic: every script is still the program that decides.

`TABLE` is the one contract for hooks.json, crew_instructions.py (which renders
both registrations from it), crew-hook.sh's no-python list and the tests.

Result merge (`merge`, pure, spec U2):
  * exit 2 from any child -> exit 2, stderr of each blocking child in order;
  * PreToolUse permissionDecision: deny > ask > allow > absent, winners' reasons joined;
  * `decision: "block"` and `continue: false` from any child win, reasons kept;
  * additionalContext and systemMessage are concatenated in registration order;
  * a child's plain stdout is folded into additionalContext when another child
    emitted JSON, and passed through as plain text otherwise;
  * suppressOutput only when every child set it;
  * stdout that starts with `{` and does not parse is plain text, never dropped.

Fail closed (B8): in an ARMED repo (`armed`), a guard row that times out, a
missing script, or an exception here is exit 2 with a named reason, on the
events where a child may block (PreToolUse, UserPromptSubmit, Stop). An
unarmed repo gets exit 0 for every such fault, as the scripts do today.
"""
import functools
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import namedtuple

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

MAX_STDIN = 8 * 1024 * 1024
DEADLINE_MARGIN = 5       # seconds the launcher keeps back from the registration timeout
EVENT_SLACK = 10          # registration timeout = the largest row's timeout + this
DRAIN = 2.0               # seconds to wait for pipes after a child's own exit
POST_KILL = 3.0
RETRY_FLOOR = 2.0         # seconds a timed-out guard's one retry must be able to have
TASKKILL_BOUND = 2        # seconds _kill_tree gives taskkill on Windows (its subprocess timeout)
RETRY_MARGIN = 0.5
# The rows whose one timed-out attempt may be repeated: stateless judges whose only side effect
# is an appended guard.log row (cloud-guard also a said-once marker that only silences a notice).
# Anything else (approval-hook, promote-gate, verify-gate, completion-audit) is never retried.
RETRY_SAFE = frozenset({"role-write-guard.sh", "cloud-guard.sh", "env-guard.sh", "scope-guard.sh"})


# The direct route (crew 1.3.60 on Windows; every system since CLDDEV-338).
# On Git Bash every process start is an MSYS fork (0.1-0.5 s, seconds under
# load), and a Bash tool call used to cost about thirty of them: each `.sh` row started a Git Bash, whose wrapper
# started `$(crew_py_strict)` and then python and git. These wrappers are only launchers - the decision is the
# Python file - so `dispatch` starts that file with its own interpreter, with the environment the
# wrapper would have given it. A direct run is believed ONLY when it exits with a code the wrapper would have
# passed through unchanged; any other exit, a failed launch or a missing file runs the original `.sh` wrapper, so
# the wrapper's fail-closed handling, `armed` logic and `scope.mode off` proof stay where they are. The promotion gate
# at its own time limit, its `--as-wrapper`, and the role guard are answered here instead (`no_wrapper_after`): a
# wrapper started after them has too little time left to answer. A timeout is
# never rerun through the wrapper (the retry rule below already covers it). `CREW_HOOK_DIRECT=0` takes the old route
# for every row, on every system. A row that is not here (verify-gate.sh) always runs its wrapper.
#   module   the Python file that holds the decision
#   args     argv between the module and the row's extra args
#   accept   exit codes the wrapper passes through as they are
#   env      what the wrapper sets for the child
# CLDDEV-335 adds the two session hooks that decide nothing, so neither is rerun once its python has started (a
# second notify run could send the ping twice; a second platform-sync finds its once-per-session claim taken and
# hides the failure). platform-sync.sh `exec`s python, so every exit is its own (ANY_EXIT); notify.sh ends `exit 0`
# whatever python said (ENDS_ZERO). Only a launch that failed goes to their wrappers.
# CLDDEV-335 also adds the two handoff hooks. Their wrappers believe the module only on exit 0 and otherwise take
# their own shell route, so anything else goes to the wrapper, which tries the module again and then that route.
# A module that died after claiming a PreCompact leaves the claim unmarked, so the second run takes it over after
# event_claim's grace. `flags` are the interpreter flags: OWN_FLAGS unless the row says otherwise.
# context-watch.sh (CLDDEV-335) believes its module on exit 0 and 2; exit 1 is the module's own "the wrapper has to
# run". Its exit 2 asks for a handoff and blocks a fresh Stop once. It never blocks a continuing one (`_continuing`):
# there a direct exit 2 goes to the wrapper, and an exit 2 from the wrapper is a note.
# CLDDEV-417: crew starts its Python files the same way everywhere, whatever PYTHON* variables the caller has.
# `-E` ignores them, `-s` the user's own site folder, and `-X utf8` says what PYTHONUTF8 would have. Not `-I`: that also
# drops the script's own folder, where most of these modules find their neighbours. crew-hook.sh, crew-hook.ps1 and the
# generated Codex command pass the same flags to this file.
OWN_FLAGS = ("-E", "-s", "-X", "utf8")
Direct = namedtuple("Direct", "module args accept env flags", defaults=(OWN_FLAGS,))
_ISOLATED = ("-I", "-X", "utf8")
ANY_EXIT = range(-(1 << 32), 1 << 32)
ENDS_ZERO = frozenset({"notify.sh"})
_UTF8 = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
_NO_BYTECODE = "PYTHONDONTWRITEBYTECODE"  # the one variable kept: it only says what is written
# The rules of a verify map are commands the owner approved, and one may need the caller's PYTHONPATH.
CALLERS_PYTHON = frozenset({"verify-gate.sh"})


def python_env(script, env):
    """`env` for a row's process and everything that process starts. Flags do not reach a child's own children and a
    wrapper may pass none, so every PYTHON* name but `_NO_BYTECODE` goes, in any letter case (Windows ignores it), and
    the three crew wants are set, never kept: a bad PYTHONUTF8 ends Python at its start."""
    if script in CALLERS_PYTHON:
        return env
    kept = {name: value for name, value in env.items()
            if not name.upper().startswith("PYTHON") or name.upper() == _NO_BYTECODE}
    return dict(kept, **_UTF8, PYTHONNOUSERSITE="1")


DIRECT = {
    "scope-guard.sh": Direct("scope_guard.py", (), (0, 2), _UTF8),
    "cloud-guard.sh": Direct("cloud_guard.py", (), (0,), dict(_UTF8, CREW_CLOUD_GUARD_FLAVOUR="bash")),
    "env-guard.sh": Direct("env_guard.py", (), (0,), dict(_UTF8, CREW_ENV_GUARD_FLAVOUR="bash")),
    "role-write-guard.sh": Direct("role_write_guard.py", (), (0, 2), _UTF8),
    "approval-hook.sh": Direct("approval_hook.py", (), (0, 2), _UTF8),
    "promote-gate.sh": Direct("_promote_gate.py", (), (0, 2), {"PYTHONIOENCODING": "utf-8"}),
    "crew-context.sh": Direct("crew_context.py", ("--flavour", "sh"), (0,), {}),
    # The Stop completion audit (crew 1.3.99): Git Bash's 15-20 forks cost 40-50 s on a loaded Windows host for a
    # decision python reaches in 0.2-0.6 s. The wrapper's blocked-once marker is kept by `_audit_marker_clear`.
    "completion-audit.sh": Direct("completion_audit.py", (), (0, 2), _UTF8),
    "platform-sync.sh": Direct("crew_platform.py", (), ANY_EXIT, {}),
    "notify.sh": Direct("crew_notify.py", ("entry",), ANY_EXIT, {}),
    "handoff-read.sh": Direct("crew_handoff_read.py", (), (0,), {}, _ISOLATED),
    "handoff-write.sh": Direct("crew_handoff_write.py", (), (0,), {}, _ISOLATED),
    "context-watch.sh": Direct("crew_context_watch.py", ("entry",), (0, 2), {}, _ISOLATED),
}
GIT_PROBE_SECONDS = 5
SELF_LIMIT_EXIT = 124     # crew_selflimit.EXIT_CODE: the module ended itself, no decision
# The dispatcher starts every hook's Python file with its own interpreter, so an older one ends here with the exit code
# crew-hook.sh reads as "this interpreter failed, look for a better python3": `main` returns it before it has read a
# byte of stdin, so the payload is still whole for the next one. After that check `main` returns only 0 or 2.
OLDEST_PYTHON = (3, 8)
TOO_OLD = 1


def _retry_reserve(windows):
    """Seconds the dispatch deadline must still have, beyond the retry's own run, for a second
    timeout to clean up: run_child after a timeout spends up to taskkill (Windows) + the
    waiter join (POST_KILL) + the reader join (POST_KILL), plus a margin."""
    return (TASKKILL_BOUND if windows else 0) + 2 * POST_KILL + RETRY_MARGIN


def _excerpt(data, limit=160):
    """First non-empty line of a child's stderr, trimmed, for a line that must stay one line."""
    for line in (data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data or "").splitlines():
        if line.strip():
            return line.strip()[:limit]
    return ""
BLOCKING_EVENTS = ("PreToolUse", "UserPromptSubmit", "Stop")
VAULT_MATCHER = "mcp__.*(obsidian|vault|basic[-_]memory).*"
RESTRICTED_ROLES = ("explorer", "researcher", "reviewer", "security", "pm")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
GLOBAL_CONFIG = os.path.join(".claude", "crew", "config.json")


# One logical hook. `codex` is None when the row is not registered for Codex, else
# the Codex matcher ("" = every payload). `twin` is a PowerShell-native script that
# would judge a `PowerShell` tool call on Windows if it existed; no row names one.
Row = namedtuple("Row", "event matcher script extra timeout guard twin codex")


def _row(event, matcher, script, timeout, guard=False, extra=(), twin="", codex=None):
    return Row(event, matcher, script, tuple(extra), timeout, guard, twin, codex)


# One row per logical hook, in hooks.json's registration order at the base SHA.
TABLE = (
    _row("SessionStart", "", "handoff-read.sh", 15),
    _row("SessionStart", "", "platform-sync.sh", 20),
    _row("SessionStart", "", "crew-context.sh", 20, codex=""),
    _row("UserPromptSubmit", "", "crew-context.sh", 15, codex=""),
    _row("UserPromptSubmit", "", "approval-hook.sh", 30, guard=True),
    _row("PreToolUse", "Bash|PowerShell", "promote-gate.sh", 20, guard=True),
    _row("PreToolUse", "Write|Edit", "role-write-guard.sh", 10, guard=True),
    _row("PreToolUse", "Bash|PowerShell", "cloud-guard.sh", 15, guard=True),
    _row("PreToolUse", "Bash|PowerShell", "env-guard.sh", 15, guard=True),
    _row("PreToolUse", "Write|Edit|MultiEdit|NotebookEdit|Bash|PowerShell", "scope-guard.sh", 15, guard=True),
    _row("PostToolUse", "Read|Edit|Write|MultiEdit", "crew-context.sh", 10, codex="apply_patch|Edit|Write"),
    _row("PostToolUse", VAULT_MATCHER, "crew-context.sh", 10, codex=VAULT_MATCHER),
    _row("SubagentStart", "", "crew-context.sh", 15, codex=""),
    _row("PreCompact", "", "handoff-write.sh", 30),
    _row("Notification", "", "notify.sh", 15, extra=("hook",)),
    _row("Stop", "", "verify-gate.sh", 600, guard=True),
    _row("Stop", "", "context-watch.sh", 20),
    _row("Stop", "", "completion-audit.sh", 60, guard=True),
)

# The registered matcher per event: the union of its rows' tool names. A
# test asserts it is exactly that union, so a row cannot be added without it.
REGISTERED_MATCHER = {
    "SessionStart": "",
    "UserPromptSubmit": "",
    "PreToolUse": "Bash|PowerShell|Write|Edit|MultiEdit|NotebookEdit",
    "PostToolUse": "Read|Edit|Write|MultiEdit|" + VAULT_MATCHER,
    "SubagentStart": "",
    "PreCompact": "",
    "Notification": "",
    "Stop": "",
}
EVENTS = tuple(REGISTERED_MATCHER)

_PLAIN = re.compile(r"[A-Za-z0-9_|]+\Z")


def event_timeout(event):
    """The registration timeout (seconds): the event's largest row plus slack."""
    return max(row.timeout for row in TABLE if row.event == event) + EVENT_SLACK


def matches(matcher, tool):
    """Claude Code's matcher rule: empty matches all; letters/digits/_/| is an
    exact list; anything else is a regex that must match the whole name. An
    unreadable tool name matches every matcher (cannot tell: run the row)."""
    if not matcher or tool is None:
        return True
    if _PLAIN.match(matcher):
        return tool in matcher.split("|")
    return re.fullmatch(matcher, tool) is not None


def tool_name(payload):
    name = payload.get("tool_name") if isinstance(payload, dict) else None
    return name if isinstance(name, str) else None


def select(event, harness, payload, windows=False, exists=os.path.isfile, scripts=SCRIPTS):
    """[(row, argv)] for one payload, pure. `payload` is the parsed JSON, or
    None when it did not parse (every row of the event then runs). argv is
    `[script, *extra]`, relative to the scripts directory; the interpreter and
    path are added by the runner. Identical (script, argv) pairs run once."""
    tool = tool_name(payload)
    chosen, seen = [], set()
    for row in TABLE:
        if row.event != event:
            continue
        if harness == "codex":
            if row.codex is None or not matches(row.codex, tool):
                continue
            argv = [row.script, "--harness", "codex"]
        else:
            argv = [row.script, *row.extra]
            twin_ok = bool(row.twin) and windows and tool == "PowerShell" and exists(os.path.join(scripts, row.twin))
            if twin_ok:
                argv = [row.twin]
            elif not matches(row.matcher, tool):
                continue
        key = tuple(argv)
        if key in seen:
            continue
        seen.add(key)
        chosen.append((row, argv))
    return chosen


# --------------------------------------------------------------------------
# merge

_RANK = {"deny": 3, "ask": 2, "allow": 1}


def _json_object(text):
    stripped = (text or "").strip()
    if not stripped.startswith("{"):
        return None
    try:
        obj = json.loads(stripped)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _join(values):
    seen = []
    for value in values:
        if isinstance(value, str) and value and value not in seen:
            seen.append(value)
    return "\n".join(seen)


def merge(event, results):
    """One result from several children's. `results` are dicts with `exit`,
    `stdout`, `stderr` (text) in registration order; returns the same keys, `exit`
    being 2 or 0 and nothing else: a child that exited otherwise never decided, and
    `_settle` has already turned that into a fault or a note before it gets here."""
    blockers = [r for r in results if r.get("exit") == 2]
    if blockers:
        return {"exit": 2, "stdout": "",
                "stderr": "".join(_ensure_newline(r.get("stderr", "")) for r in blockers)}
    stderr = "".join(_ensure_newline(r.get("stderr", "")) for r in results if r.get("stderr"))
    live = [r for r in results if r.get("stdout", "").strip()]
    code = 0
    parsed = [(r, _json_object(r["stdout"])) for r in live]
    if len(live) == 1:
        return {"exit": code, "stdout": live[0]["stdout"], "stderr": stderr}
    if not any(obj is not None for _, obj in parsed):
        return {"exit": code, "stderr": stderr,
                "stdout": "\n".join(r["stdout"].rstrip("\n") for r in live) + ("\n" if live else "")}
    return {"exit": code, "stderr": stderr, "stdout": _merge_json(event, parsed)}


def _ensure_newline(text):
    return text if not text or text.endswith("\n") else text + "\n"


def _merge_json(event, parsed):
    top, hso = {}, {}
    decisions, reasons, contexts, messages = [], [], [], []
    block_reasons, stop_reasons, plain = [], [], []
    blocked = stopped = False
    suppress = []
    for result, obj in parsed:
        if obj is None:
            plain.append(result["stdout"].strip())
            continue
        suppress.append(obj.get("suppressOutput") is True)
        for key, value in obj.items():
            if key == "hookSpecificOutput" and isinstance(value, dict):
                _merge_hso(value, hso, decisions, reasons, contexts)
            elif key == "systemMessage":
                messages.append(value)
            elif key == "decision" and value == "block":
                blocked = True
                block_reasons.append(obj.get("reason"))
            elif key == "continue" and value is False:
                stopped = True
                stop_reasons.append(obj.get("stopReason"))
            elif key in ("reason", "stopReason", "suppressOutput"):
                continue
            else:
                top.setdefault(key, value)
    for key in ("decision", "reason", "continue", "stopReason"):
        top.pop(key, None)
    if blocked:
        top["decision"] = "block"
        if _join(block_reasons):
            top["reason"] = _join(block_reasons)
    if stopped:
        top["continue"] = False
        if _join(stop_reasons):
            top["stopReason"] = _join(stop_reasons)
    if plain:
        contexts.extend(plain)
    if decisions:
        best = max(_RANK.get(d, 0) for d in decisions)
        winners = [i for i, d in enumerate(decisions) if _RANK.get(d, 0) == best]
        hso["permissionDecision"] = decisions[winners[0]]
        joined = _join(reasons[i] for i in winners)
        if joined:
            hso["permissionDecisionReason"] = joined
    if _join(contexts):
        hso["additionalContext"] = _join(contexts)
    if hso:
        hso = {"hookEventName": hso.pop("hookEventName", event), **hso}
        top["hookSpecificOutput"] = hso
    if _join(messages):
        top["systemMessage"] = _join(messages)
    if suppress and all(suppress) and len(suppress) == len(parsed):
        top["suppressOutput"] = True
    return json.dumps(top, ensure_ascii=False) + "\n"


def _merge_hso(value, hso, decisions, reasons, contexts):
    for key, item in value.items():
        if key == "permissionDecision" and isinstance(item, str):
            decisions.append(item)
            reasons.append(value.get("permissionDecisionReason"))
        elif key == "permissionDecisionReason":
            continue
        elif key == "additionalContext":
            contexts.append(item)
        else:
            hso.setdefault(key, item)


# --------------------------------------------------------------------------
# armed (spec U8)

def armed(root, home=None):
    """True when crew governs this repo, or when that cannot be told. False only
    when both the repo config (own or the main checkout's) and the machine-global
    config are positively absent. Any error is armed."""
    try:
        if not root:
            return True
        import crew_common  # pylint: disable=import-outside-toplevel
        crew_dir, source, _ = crew_common.repo_config_dir(root)
        if source == crew_common.SOURCE_UNKNOWN:
            return True
        if any(os.path.lexists(os.path.join(crew_dir, name)) for name in crew_common.CONFIG_NAMES):
            return True
        home = home if home is not None else os.path.expanduser("~")
        return os.path.lexists(os.path.join(home, GLOBAL_CONFIG))
    except Exception:  # noqa: BLE001  pylint: disable=broad-exception-caught
        return True


# --------------------------------------------------------------------------
# running children

def now_ms():
    return int(time.time() * 1000)


def _windows():
    return os.name == "nt"


def _kill_tree(proc):
    if proc.poll() is not None:
        return
    if _windows():
        taskkill = os.path.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           timeout=2, check=False)  # bounded well inside the 5 s the deadline keeps back
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def _pump(stream, sink):
    """Collect `stream` chunk by chunk, so what arrived before a held-open pipe
    stopped the read is still there when the drain bound ends."""
    try:
        while True:
            block = stream.read1(65536)
            if not block:
                return
            sink.append(block)
    except (OSError, ValueError):
        pass


def _command_line(argv, windows=None):
    """Python quotes only for a space or tab. Git Bash reads an unquoted
    apostrophe, bracket or brace itself, so quote every Windows .sh argument."""
    if windows is None:
        windows = _windows()
    if not windows or len(argv) < 2 or not argv[1].endswith(".sh"):
        return argv
    quoted = []
    for arg in argv:
        if '"' in arg:
            raise ValueError('double quote in Git Bash argument')
        trailing = len(arg) - len(arg.rstrip("\\"))
        quoted.append('"' + arg + "\\" * trailing + '"')
    return " ".join(quoted)


def run_child(argv, raw, timeout, env, cwd=None):
    """Run one child with `raw` on stdin, killed with its tree at `timeout`
    seconds. Returns {exit, stdout, stderr, timed_out, error, pid}; stdout and
    stderr are bytes. Pipes are drained for DRAIN seconds after the child
    exits, so a background grandchild holding one cannot hold this up."""
    flags = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)} if _windows() \
        else {"start_new_session": True}
    try:
        proc = subprocess.Popen(  # pylint: disable=consider-using-with
            _command_line(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, cwd=cwd, **flags)
    except (OSError, ValueError) as exc:
        return {"exit": None, "stdout": b"", "stderr": b"", "timed_out": False, "pid": 0,
                "error": f"could not start {argv[0]}: {exc}"}
    out, err = [], []
    readers = [threading.Thread(target=_pump, args=(proc.stdout, out), daemon=True),
               threading.Thread(target=_pump, args=(proc.stderr, err), daemon=True)]

    def feed():
        try:
            proc.stdin.write(raw)
        except (OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass

    writer = threading.Thread(target=feed, daemon=True)
    for thread in readers + [writer]:
        thread.start()
    # Popen.wait(timeout) polls with sleeps that grow to 50 ms, which would add up to that
    # much to every hook; a blocking wait in a thread, joined with the timeout, does not.
    waiter = threading.Thread(target=proc.wait, daemon=True)
    waiter.start()
    waiter.join(max(timeout, 0.001))
    timed_out = waiter.is_alive()
    if timed_out:
        _kill_tree(proc)
        waiter.join(POST_KILL)
    bound = time.monotonic() + (POST_KILL if timed_out else DRAIN)
    for thread in readers:
        thread.join(max(bound - time.monotonic(), 0.01))
    return {"exit": None if timed_out else proc.returncode,
            "stdout": b"".join(out), "stderr": b"".join(err),
            "timed_out": timed_out, "error": "", "pid": proc.pid}


def read_stdin(stream, deadline_ms):
    """All of stdin as bytes, at most MAX_STDIN, within the deadline. Returns
    (bytes, problem); a stdin that never closes is a problem, not a hang."""
    chunks, state = [], {"over": False}

    def pump():
        total = 0
        try:
            while True:
                block = stream.read(65536)
                if not block:
                    return
                total += len(block)
                if total > MAX_STDIN:
                    state["over"] = True
                    return
                chunks.append(block)
        except (OSError, ValueError):
            return

    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    thread.join(max((deadline_ms - now_ms()) / 1000.0, 0.001))
    if thread.is_alive():
        return b"".join(chunks), "stdin did not close before the deadline"
    if state["over"]:
        return b"".join(chunks), f"stdin is larger than {MAX_STDIN} bytes"
    return b"".join(chunks), ""


def parse_payload(raw):
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _text(data):
    return data.decode("utf-8", errors="replace") if isinstance(data, bytes) else (data or "")


_SKIP = "skip"


# approval_hook._PLAIN_RE's start: the only place the bare word `approve` is a request. approval_hook reads the
# first non-blank line of the prompt, so `\s*` (newlines included) is the whole anchor.
_APPROVE_AT_START = re.compile(r"\s*(?:please\s+)?approve", re.IGNORECASE)
_COMMAND_NAMES = (b"crew:allow-run", b"crew:confirm-config", b"crew:approve")


def _approval_wanted(raw):
    """approval-hook.sh's own pre-filter: python is wanted only when the hook could act on the prompt.

    The three command names are looked for anywhere in the payload (`crew:allow-run`, `crew:confirm-config`,
    `crew:approve`: the hook also refuses a payload that names one and is not JSON). The bare word `approve`
    counts only at the START of the prompt, where `approval_hook._PLAIN_RE` reads it (crew 1.3.215, CLDDEV-136):
    matched anywhere, a task-notification whose summary said "approved" started python, and under load a process
    start took longer than the dispatch deadline. A payload with no prompt text to anchor on keeps the old
    unanchored word test. tests/test_ups_notification_failopen.py holds this to a superset of what
    approval_hook acts on."""
    if any(name in raw for name in _COMMAND_NAMES):
        return True
    payload = parse_payload(raw)
    prompt = payload.get("prompt") if payload is not None else None
    if isinstance(prompt, str):
        return _APPROVE_AT_START.match(prompt) is not None
    return re.search(rb"approve", raw, re.IGNORECASE) is not None


# A harness task-notification, and only that, passes a FAULT in UserPromptSubmit (CLDDEV-136). Claude Code sends
# its own `<task-notification>` messages through this hook; a guard that times out or crashes on one used to fail
# the whole prompt closed, and the harness showed the hook error in place of the notification. The payload has no
# field that says who wrote the prompt, so the test is the shape, and it is deliberately strict:
#   - a UserPromptSubmit payload that is one JSON object with a string `prompt`;
#   - the prompt is wholly ONE notification: it starts with the open tag at its first character, ends with the
#     close tag (trailing whitespace aside), holds exactly one of each, and a `<task-id>` element inside;
#   - nothing inside names an approval command or carries a `<command-` tag.
# This never relaxes a guard's DECISION (exit 2) and never applies to another event. It is not a defence against
# forgery: a user can type this text. What it gives away is nothing -- approval_hook reads a prompt that starts
# with `<task-notification>` as no approval at all (every branch of `approval_hook.parse` and `_command_args`
# needs the prompt to start with `/crew:...`, `<command-`, or an `approve` line) -- and a prompt that fails any
# line above stays fail-closed.
NOTIFICATION_PASS = "a harness task-notification passes on a fault, so nothing is blocked"
# The rows (by script) whose FAULT a notification may ride, named one by one like RETRY_SAFE: a row is here only after
# someone has read it and shown it can do nothing with a prompt that is wholly a notification. approval-hook.sh is the
# only one (it reads such a prompt as no approval in every branch). A UserPromptSubmit guard added later is NOT here, so
# it fails closed on a notification too until it is added by name. tests/test_ups_notification_failopen.py pins the set.
NOTIFICATION_SAFE = frozenset({"approval-hook.sh"})
_NOTIFICATION_OPEN = "<task-notification>"
_NOTIFICATION_CLOSE = "</task-notification>"
_COMMANDISH = re.compile(r"crew:(?:approve|confirm-config|allow-run)|</?command-", re.IGNORECASE)


def is_task_notification(payload):
    """True when `payload` (parse_payload's dict, or None) is a genuine harness task-notification."""
    if not isinstance(payload, dict) or payload.get("hook_event_name") != "UserPromptSubmit":
        return False
    prompt = payload.get("prompt")
    if not isinstance(prompt, str):
        return False
    body = prompt.rstrip()
    if not (body.startswith(_NOTIFICATION_OPEN) and body.endswith(_NOTIFICATION_CLOSE)):
        return False
    if body.count(_NOTIFICATION_OPEN) != 1 or body.count(_NOTIFICATION_CLOSE) != 1:
        return False
    inner = body[len(_NOTIFICATION_OPEN):len(body) - len(_NOTIFICATION_CLOSE)]
    return "<task-id>" in inner and _COMMANDISH.search(inner) is None


# The language the python promote gate is told, by the tool that was used (CLDDEV-334): the gate never guesses it
# from the command or the OS. promote-gate.sh ends a Bash payload with a newline (its here-string); a PowerShell
# payload goes as it came.
_GATE_LANGUAGE = {"Bash": ((), b"\n"), "PowerShell": (("--language", "powershell"), b"")}
_AS_WRAPPER = ("--as-wrapper",)
_MAP = ".crew/verify.json"
Passed = namedtuple("Passed", "note")  # a plan: nothing is run, the call passes, and `note` says what was not checked


def _promote_plan(tool, env):
    """promote-gate.sh's own routing, for a Bash or PowerShell call: (cwd, extra env, stdin suffix, gate args)
    when the python gate decides, _SKIP when the wrapper would exit 0 before python (no map in the checkout and
    none at HEAD), a `Passed` when git could not tell whether one is at HEAD, None when the wrapper has to judge
    (a payload that names neither tool, a git that did not answer in time).

    A regular map goes to the gate, in the project folder. Any other (a link, a folder, a FIFO, one that is
    deleted but committed) goes to the gate's `--as-wrapper` for a Bash call, which makes the wrapper's own checks:
    it enters CLAUDE_PROJECT_DIR itself, so it is started where the dispatcher is and never in the project folder,
    where a relative CLAUDE_PROJECT_DIR could not be entered a second time and would pass. A PowerShell call goes to
    `--language powershell`, which reads such a map itself. A project folder that cannot be entered is a pass:
    `--as-wrapper` says so for Bash; for PowerShell it is left to the wrapper, because the PowerShell gate would
    judge the folder it was started in."""
    if tool not in _GATE_LANGUAGE:
        return None
    args, suffix = _GATE_LANGUAGE[tool]
    project = env.get("CLAUDE_PROJECT_DIR") or "."
    gate_env = {"CREW_GATE_START": str(int(time.time())), "CREW_HEAD_MAP": "", "CREW_MAP_DIRTY": ""}
    as_wrapper = (None, gate_env, b"", _AS_WRAPPER)
    if not os.path.isdir(project):
        return as_wrapper if tool == "Bash" else None
    if tool == "PowerShell" and env.get("CLAUDE_PROJECT_DIR"):
        # the PowerShell gate enters it again, from inside it: a relative one would name a folder further down
        gate_env["CLAUDE_PROJECT_DIR"] = os.path.abspath(project)
    here = (project, gate_env, suffix, args)
    shape = os.path.join(project, ".crew", "verify.json")
    if os.path.isfile(shape) and not os.path.islink(shape):
        return here
    if not os.path.exists(shape):  # none, or a link to nothing
        found = _map_at_head(project, env)
        if found is not True:
            return found
    return as_wrapper if tool == "Bash" else here


def _map_at_head(project, env):
    """For a checkout with no map: True when HEAD holds one, _SKIP when it holds none, None when git is missing or
    did not answer in time (the wrapper judges, as it always did), and a `Passed` when git answered with an error.
    An error is "none" only where that is shown: no `.git` here or above, or a branch with no commit yet.

    An error passes, with a note, armed or not. Refusing would stop every shell call in a checkout git cannot read
    (a linked worktree whose main checkout is gone, a repository another account owns), the repair included."""
    try:
        import crew_common  # pylint: disable=import-outside-toplevel
        tool, end = crew_common.require_tool("git"), time.monotonic() + GIT_PROBE_SECONDS

        def ask(*args):
            return subprocess.run([tool, *args], cwd=project, capture_output=True, stdin=subprocess.DEVNULL,
                                  check=False, timeout=max(end - time.monotonic(), 0.01))
        listed = ask("ls-tree", "HEAD", "--", _MAP)
        if listed.returncode == 0:
            return True if listed.stdout.strip() else _SKIP
        if not env.get("GIT_DIR") and not _in_checkout(project):
            return _SKIP
        ref = ask("symbolic-ref", "-q", "HEAD")
        name = ref.stdout.decode("utf-8", "surrogateescape").strip()
        if ref.returncode == 0 and name and ask("show-ref", "--verify", "-q", name).returncode == 1:
            return _SKIP
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return Passed(f"crew-hook: promote-gate: there is no {_MAP} here, and git could not tell whether one is committed "
                  f"(git exit {listed.returncode}), so whether this command deploys was NOT checked.")


def _in_checkout(project):
    here = os.path.realpath(project)
    while not os.path.lexists(os.path.join(here, ".git")):
        parent = os.path.dirname(here)
        if parent == here:
            return False
        here = parent
    return True


def _gate_refusal(res, why):
    """A promotion gate that gave no decision and has no wrapper left to ask, armed or not. crew cannot tell
    whether the call deploys, and a fault would let it through where the repo is not armed."""
    said = _ensure_newline(_text(res["stderr"]))
    line = (f"PROMOTION BLOCKED: the promote gate (_promote_gate.py) {why}, so crew cannot tell whether this command "
            "deploys. This is not a pass. Any reason it gave is above.\n")
    return dict(res, exit=2, stdout=b"", stderr=(said + line).encode("utf-8"), timed_out=False, error="")


# role-write-guard.sh's own fallback for a judge that gave no decision, so no wrapper (and no second judge that may
# end the same way after the deadline) has to be started for it. Its bash pattern reads the raw text and takes the
# first match, in any letter case. A role with bytes that are not UTF-8 is one the pattern does not match.
_AGENT_TYPE = re.compile(rb'"agent_type"[ \t\n\v\f\r]*:[ \t\n\v\f\r]*"([^"]*)"', re.IGNORECASE)
_RESTRICTED_RE = re.compile("|".join(RESTRICTED_ROLES), re.IGNORECASE)


def _role_fallback(raw, res, executable):
    """What the wrapper answers when role_write_guard.py ended with neither 0 nor 2: exit 2 for a restricted role
    and for one it cannot read, exit 0 with a note for any other and for none."""
    why = f"could not launch the python interpreter ({executable}) to judge this write (exit {res['exit']})"
    head = raw.split(b"\x00", 1)[0]  # the wrapper reads up to the first NUL
    found, role, readable = _AGENT_TYPE.search(head), "", True
    if found:
        try:
            role = found.group(1).decode("utf-8")
        except UnicodeDecodeError:
            readable = False
    else:
        readable = b'"agent_type"' not in head.lower()
    if role[:5].lower() == "crew:":
        role = role[5:]
    if not readable:
        code, line = 2, (f"role-write-guard: {why}; the hook payload names an agent_type this fallback could not read "
                         "a value out of - install python so guards.roleWrites can be evaluated, or the write is "
                         "blocked.")
    elif _RESTRICTED_RE.fullmatch(role):
        code, line = 2, (f"role-write-guard: {why} - python is unavailable, so guards.roleWrites (off/report/"
                         f"allowances) cannot be evaluated for restricted role '{role}' - install python, or the "
                         "write is blocked.")
    else:
        code, line = 0, f"role-write-guard: {why}; allowing it unjudged (role '{role}' is not restricted)."
    said = _ensure_newline(_text(res["stderr"]))
    return dict(res, exit=code, stdout=b"", stderr=(said + line + "\n").encode("utf-8"))


def _opens(path):
    try:
        with open(path, "rb"):
            return True
    except OSError:
        return False


Plan = namedtuple("Plan", "command env cwd stdin accept last_word", defaults=(False,))


def direct_plan(argv, payload, raw, env, scripts, executable=None, windows=True):
    """How to run one `.sh` row without its wrapper: None (use the wrapper), `_SKIP` (the wrapper would have
    exited 0 without python), a `Passed` (nothing runs, and a note says what was not checked) or a `Plan`.
    `last_word` is True where no wrapper may judge after a run that started and gave no decision. `windows` is the
    system `dispatch` runs the rows for. Pure but for promote-gate's git probe and context-watch's look at its
    module."""
    spec = DIRECT.get(argv[0])
    executable = sys.executable if executable is None else executable
    if spec is None or not executable:
        return None
    module = os.path.join(scripts, spec.module)
    if not os.path.isfile(module):
        return None
    cwd, extra, stdin, args, accept, last_word = None, {}, raw, spec.args, spec.accept, False
    # python is handed what the wrapper hands it: `INPUT=$(cat)` drops NULs, and `read -d ''` stops at the first
    if argv[0] in ("completion-audit.sh", "approval-hook.sh"):
        stdin = raw.replace(b"\x00", b"")
    if argv[0] == "role-write-guard.sh":
        stdin = raw.split(b"\x00", 1)[0]
    if argv[0] == "approval-hook.sh" and not _approval_wanted(stdin):
        return _SKIP
    if argv[0] == "completion-audit.sh" and _STOP_ACTIVE.search(_flat(raw)):
        return _SKIP  # a continuation is never audited or blocked again; `work` ends the blocked-once count
    if argv[0] == "completion-audit.sh":
        # Where the wrapper's marker cannot be named, no wrapper judges after the audit: its blocked-once count would
        # not be the one a verdict here clears. A crash is then a fault, which blocks an armed Stop once.
        last_word = _audit_scope_unknown(env)
    if argv[0] == "promote-gate.sh":
        got = _promote_plan(tool_name(payload), env)
        if got in (None, _SKIP) or isinstance(got, Passed):
            return got
        cwd, extra, suffix, args = got
        stdin = raw + suffix
        last_word = args == _AS_WRAPPER  # it has made the wrapper's own checks already
    if argv[0] == "platform-sync.sh" and windows and not env.get("MSYSTEM"):
        return None  # crew_platform reads MSYSTEM, which Git Bash sets for the wrapper's python
    if argv[0] == "context-watch.sh":
        if not _opens(module):
            return None  # python exits 2 on a script it cannot open, which would read as a block on every fresh Stop
        if _continuing(raw):
            accept = (0,)
    if argv[0] == "notify.sh" and env.get("CLAUDE_PROJECT_DIR"):
        cwd = env["CLAUDE_PROJECT_DIR"]  # notify.sh's `cd`; a directory it cannot enter is its own exit 0
        if not os.path.isdir(cwd):
            return None
    no_bytecode = ("-B",) if env.get(_NO_BYTECODE) else ()  # `-E` and `-I` ignore the variable
    command = [executable, *spec.flags, *no_bytecode, module, *args, *argv[1:]]
    return Plan(command, dict(env, **dict(spec.env, **extra)), cwd, stdin, accept, last_word)


# completion-audit.sh's own bookkeeping, reproduced so the direct route and the wrapper agree on one marker file.
# `_STOP_ACTIVE` is the wrapper's grep (run after it deletes CR and LF); `_SESSION_ID` its sed, whose greedy `.*`
# takes the LAST session_id in the payload.
_WS = rb"[ \t\n\v\f\r]*"
_STOP_ACTIVE = re.compile(rb'"stop_hook_active"' + _WS + rb":" + _WS + rb"true")
_SESSION_ID = re.compile(rb'.*"session_id"' + _WS + rb":" + _WS + rb'"([A-Za-z0-9._-]{1,128})"')


def _flat(raw):
    """`tr -d '\\r\\n'` on what bash's `INPUT=$(cat)` kept: the payload on one line, as the wrapper's greps and sed
    see it. Command substitution drops NUL bytes, so they go first: `stop_hook_ac<NUL>tive` is the key
    `stop_hook_active` to the wrapper."""
    return raw.replace(b"\x00", b"").replace(b"\r", b"").replace(b"\n", b"")


def _continuing(raw):
    """True for a Stop that Claude Code is already continuing, in any JSON spacing."""
    return _STOP_ACTIVE.search(_flat(raw)) is not None


# verify-gate.sh's own continuation test (verify-gate.sh:730-735), byte for byte: its `read -r -d ''` keeps the
# bytes before the first NUL, and its `case` exits 0 only on these two literal spellings. Deliberately NOT
# `_STOP_ACTIVE`: that is completion-audit.sh's wider rule (any whitespace, NULs dropped), and on a payload only the
# wide rule matches verify-gate.sh still runs its checks and can block (B-124).
_GATE_CONTINUATION = (b'"stop_hook_active": true', b'"stop_hook_active":true')


def _gate_continuation(raw):
    """True when verify-gate.sh would read this Stop as a continuation and exit 0 before any check."""
    head = raw.split(b"\x00", 1)[0]
    return any(spelling in head for spelling in _GATE_CONTINUATION)


# B-124: a Stop whose strict Git Bash probe said `unknown` (it exists but did not answer: a busy host) blocks at
# most this many fresh Stops per session and project; after that it is let through with a visible UNKNOWN notice.
# A constant on purpose: no config key, no env override (an env var that stands a guard down is the L-0850 class).
UNKNOWN_STOP_BLOCKS = 2
_COUNT_TEXT = re.compile(rb"[0-9]{1,6}")  # the whole count file: str(count), no sign, space, newline or underscore


def _stop_unknown_path(raw, root, state_dir=None):
    """The count file for this session and project: `<temp>/crew-stop-unknown.<sid>-<cksum(project)>`. The
    project is `dispatch`'s own `root` (CLAUDE_PROJECT_DIR, else the hook's cwd), normalised so two spellings of
    one directory share a count. ValueError when the project cannot be named (empty, or a path that does not
    encode): never hashed as "", so two projects never quietly share one count."""
    found = _SESSION_ID.match(_flat(raw))
    sid = found.group(1).decode("ascii") if found else "nosession"
    if not root:
        raise ValueError("the project cannot be named")
    key = os.path.normcase(os.path.abspath(root)).encode("utf-8")  # UnicodeEncodeError is a ValueError
    try:
        base = tempfile.gettempdir() if state_dir is None else state_dir
    except OSError as exc:  # no usable temp directory: the count cannot be named
        raise ValueError(f"no usable temp directory: {exc}") from exc
    return os.path.join(base, f"crew-stop-unknown.{sid}-{_posix_cksum(key)}")


def _stop_unknown_read(path):
    """The blocks already counted: 0 when there is no file, None when it could not be told (unreadable, or not
    exactly what `_stop_unknown_write` writes: 1-6 ASCII digits and nothing else). None is never read as exhausted."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(8)
    except (FileNotFoundError, NotADirectoryError):
        return 0
    except OSError:
        return None
    if not _COUNT_TEXT.fullmatch(data):
        return None
    return int(data)


def _stop_unknown_write(path, count):
    """Write the count through a temp file and `os.replace` (never open the target "w"). False on failure."""
    tmp = f"{path}.{os.getpid()}.tmp"
    text = str(count)
    try:
        with open(tmp, "w", encoding="ascii") as handle:
            handle.write(text)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def _stop_unknown_clear(raw, root, state_dir=None):
    """A Stop whose probe answered starts the next overload at block 1 again. A count that cannot be removed (a
    locked file) is overwritten with 0 instead, so a stale exhausted count never outlives a recovery. Errors past
    that change nothing: this Stop's own verdict does not depend on the reset."""
    try:
        path = _stop_unknown_path(raw, root, state_dir)
    except ValueError:
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        _stop_unknown_write(path, 0)


def _posix_cksum(data):
    """POSIX `cksum` of `data` (CRC-32/0x04C11DB7, MSB first, the length folded in), as the wrapper's
    `printf | cksum | cut -d' ' -f1` gives it."""
    crc = 0
    tail = bytearray()
    size = len(data)
    while size:
        tail.append(size & 0xFF)
        size >>= 8
    for byte in bytes(data) + bytes(tail):
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7 if crc & 0x80000000 else crc << 1) & 0xFFFFFFFF
    return ~crc & 0xFFFFFFFF


POSIX_TMP = "CREW_HOOK_POSIX_TMP"


def _audit_tmp(env):
    """The directory the wrapper's `${TMPDIR:-/tmp}` names, as this process can open it, or "" when that cannot
    be told. TMPDIR set: that directory (one that does not exist is "": the wrapper fails open there, "no marker
    could be written", where a python fallback to the system temp directory would block). TMPDIR unset or empty
    is the ordinary case (MEASURED: a non-login Git Bash, which is what runs the Stop hook, has no TMPDIR), and
    there the wrapper names `/tmp`. Python cannot derive that directory: Git Bash mounts `/tmp` from a mount
    table its running processes share, fixed by whichever started first (MEASURED: it stayed at one directory
    while TMP and TEMP were pointed at two others, and on CI it was another test's TEMP), so
    tempfile.gettempdir() is a different answer. Only bash can say, and crew-hook.sh does: it starts this
    process with CREW_HOOK_POSIX_TMP=/tmp, which the MSYS runtime rewrites to the Windows directory on the way
    into a native python, and which stays `/tmp` on POSIX. The launcher's bash is this process's parent and
    outlives it, so a wrapper started from here shares its table. A value that is missing (another launcher), not
    absolute, or still drive-less on Windows (conversion switched off by MSYS_NO_PATHCONV or
    MSYS2_ENV_CONV_EXCL) is "", and so is one that is not a directory. An unknown is not the safe-looking
    value: a clear in the wrong directory would leave the wrapper's marker, and the next wrapper failure would
    read it as "already blocked" and fail open. Not distinguished: a wrapper run by a second MSYS install whose
    `/tmp` differs from the launcher's."""
    tmp = env.get("TMPDIR") or ""
    if tmp:
        return tmp if os.path.isdir(tmp) else ""
    tmp = env.get(POSIX_TMP) or ""
    if not os.path.isabs(tmp) or (os.name == "nt" and not os.path.splitdrive(tmp)[0]):
        return ""
    return tmp if os.path.isdir(tmp) else ""


def _audit_scope_unknown(env):
    """True when the wrapper's marker cannot be named from `env` alone, so the direct route must not guess it (the
    audit then runs without the marker, and without the wrapper behind it):
    the wrapper hashes `${CLAUDE_PROJECT_DIR:-$PWD}` (a POSIX path python cannot reproduce from os.getcwd()), and
    its temp directory is one only `_audit_tmp` can name."""
    if not env.get("CLAUDE_PROJECT_DIR"):
        return True
    return not _audit_tmp(env)


def _audit_marker(raw, env):
    """The path completion-audit.sh's `_marker` names: one per session and project in the temp directory.
    Only called where `_audit_scope_unknown` is False, so CLAUDE_PROJECT_DIR is set. The project is hashed as
    its UTF-8 bytes, which is what bash holds (the wrapper itself is the oracle in the tests, with a non-ASCII
    path too); a path python cannot encode (a lone surrogate) raises ValueError, so nothing is cleared."""
    found = _SESSION_ID.match(_flat(raw))
    sid = found.group(1).decode("ascii") if found else "nosession"
    project = env.get("CLAUDE_PROJECT_DIR") or ""
    tmp = _audit_tmp(env)
    if not tmp:
        raise ValueError("the wrapper's temp directory cannot be told")  # never a path relative to the cwd
    return os.path.join(tmp, f"crew-completion-audit.{sid}-{_posix_cksum(project.encode('utf-8'))}")


def _audit_marker_clear(raw, env):
    """`rm -f "$(_marker)" 2>/dev/null`: a refusal to delete changes nothing, as in the wrapper. A marker that cannot
    be named is left alone: an empty project would name a file nobody wrote."""
    if _audit_scope_unknown(env):
        return
    try:
        os.remove(_audit_marker(raw, env))
    except (OSError, ValueError):
        pass


def _argv_for(argv, scripts, bash, pwsh):
    """(command, flavour) for a selected argv: the twin through PowerShell, a
    `.sh` through bash (or the caller's resolved Git Bash)."""
    path = os.path.join(scripts, argv[0])
    if argv[0].endswith(".ps1"):
        if not pwsh:
            return None, "powershell"  # never a bare name: CreateProcess searches the repo first
        return [pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path, *argv[1:]], "powershell"
    if bash and bash != "bash":
        return [bash, path.replace("\\", "/"), *argv[1:]], "bash"
    return ["bash", path, *argv[1:]], "bash"


TRACE_SUFFIX = ".crew-trace"
_TRACE_LOCK = threading.Lock()  # children finish on their own threads; one line must not tear another


def _append_trace(path, line):
    """Append one line to a trace file. Only a path ending in `.crew-trace` is honoured and
    a symlink is refused only where the platform has `O_NOFOLLOW` (POSIX; on Windows the flag is
    absent, 0 is substituted, and only the suffix rule applies), so the variable cannot point the
    dispatcher at a file something else reads (security pass)."""
    if not path or not path.endswith(TRACE_SUFFIX):
        return
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        with _TRACE_LOCK:
            fd = os.open(path, flags, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as handle:
                handle.write(line)
    except OSError:
        pass


def _trace(path, event, argv, pid):
    """Append `event argv pid` to the file CREW_HOOK_TRACE_FILE names, for the suites."""
    _append_trace(path, f"{event} {' '.join(argv)} {pid}\n")


def _timing(path, event, argv, res):
    """Append `event argv pid attempts=N start_ms=S end_ms=E ms=D outcome` to the file
    CREW_HOOK_TIMING_FILE names (opt-in, the same `.crew-trace` and no-symlink rules as
    _trace): the per-child timing that tells a slow guard from a wedged one. When a retry
    replaced the first attempt, `first_said=` keeps that attempt's first stderr line and the
    outcome stays the LAST word of the line."""
    if "start_ms" not in res:
        return
    outcome = "timeout" if res.get("timed_out") else f"exit={res.get('exit')}"
    first = f" first_said={json.dumps(res['first_said'])}" if res.get("first_said") else ""
    if res.get("fell_back"):
        first += f" fell_back={json.dumps(res['fell_back'])}"
    _append_trace(path, f"{event} {' '.join(argv)} {res.get('pid', 0)} attempts={res.get('attempts', 1)} "
                        f"start_ms={res['start_ms']} end_ms={res['end_ms']} "
                        f"ms={res['end_ms'] - res['start_ms']}{first} {outcome}\n")


def dispatch(event, harness, raw, deadline_ms, env, root, windows=None, resolve_bash=None,
             resolve_pwsh=None, scripts=SCRIPTS, armed_fn=None, direct=None, stop_state=None):
    """Run the event's rows; returns (exit, stdout bytes, stderr bytes). `deadline_ms` is
    the epoch deadline the launcher handed over; it is turned into a monotonic one here, so
    a clock that steps cannot stretch or shrink any bound after this point. `direct` (default:
    on unless CREW_HOOK_DIRECT=0) lets every row in `DIRECT` run its Python file without the shell
    wrapper, on every system; see the comment at `DIRECT`. `stop_state` (default: the
    system temp directory) is where an armed Stop with an `unknown` Git Bash keeps its
    per-session block count (B-124, `_settle_stop_unknown`)."""
    mono_end = time.monotonic() + (deadline_ms - now_ms()) / 1000.0
    windows = _windows() if windows is None else windows
    payload = parse_payload(raw)
    direct = env.get("CREW_HOOK_DIRECT") != "0" if direct is None else direct
    chosen = select(event, harness, payload, windows=windows, scripts=scripts)
    if not chosen:
        return 0, b"", b""
    armed_fn = armed_fn or armed
    bash, pwsh, bash_problem = "bash", None, ""
    bash_state = {"lock": threading.Lock(), "done": False}

    def get_bash():
        """(path or None, problem): Git Bash resolved once, on first need. A row the direct route
        runs never asks."""
        with bash_state["lock"]:
            if not bash_state["done"]:
                resolver = resolve_bash
                if resolver is None:
                    import crew_shell  # pylint: disable=import-outside-toplevel
                    resolver = functools.partial(crew_shell.resolve_gitbash, lkg=crew_shell.LastKnownGood())
                path, reason = resolver(strict=True)
                bash_state["value"] = (path, reason if path is None else "")
                bash_state["done"] = True
            return bash_state["value"]

    needs_bash, warning = False, None
    if windows:
        # A row with no direct route always needs Git Bash, so it is resolved up front and a missing one
        # refuses the event as before. A row that has one asks only if its direct run is not believed.
        needs_bash = any(argv[0].endswith(".sh") and not (direct and argv[0] in DIRECT) for _, argv in chosen)
        if needs_bash or event in WARN_WITHOUT_BASH:
            path, reason = get_bash()
            if path is None:
                bash, bash_problem = None, reason
            else:
                bash = path
        if any(argv[0].endswith(".ps1") for _, argv in chosen):
            if resolve_pwsh is None:
                import crew_shell  # pylint: disable=import-outside-toplevel
                resolve_pwsh = crew_shell.resolve_pwsh
            pwsh = resolve_pwsh()[0]
    stop_unknown = None
    if bash is None:
        # B-124: an armed Stop whose Git Bash could not be told runs what it can and reports the rest as
        # unchecked; `_settle_stop_unknown` bounds the blocks. absent/broken, and every other event, refuse as before.
        if event == "Stop" and getattr(bash_problem, "kind", "absent") == "unknown" and armed_fn(root):
            stop_unknown = {"problem": bash_problem, "raw": raw, "state": stop_state}
        elif not needs_bash and event in WARN_WITHOUT_BASH:
            warning = _no_bash(event, bash_problem, root, armed_fn)  # every row can still run directly
        else:
            return _no_bash(event, bash_problem, root, armed_fn)
    elif windows and event == "Stop" and bash != "bash":
        _stop_unknown_clear(raw, root, stop_state)  # the probe answered: the next overload starts at block 1
    trace = env.get("CREW_HOOK_TRACE_FILE", "")
    timing = env.get("CREW_HOOK_TIMING_FILE", "")
    results = [None] * len(chosen)
    threads = []

    def attempt(row, command, child_env, stdin, cwd, own):
        """One run of `command` with the row's single bounded retry (RETRY_SAFE only). `CREW_GUARD_END`
        tells the child when it is killed: its own start is part of that time (CLDDEV-314)."""
        def ends(seconds):
            return dict(python_env(row.script, child_env), CREW_GUARD_END=str(now_ms() + int(seconds * 1000)))

        res = run_child(command, stdin, own, ends(own), cwd=cwd)
        res["attempts"] = 1
        if res["timed_out"] and row.guard:
            # One bounded retry, only for the rows in RETRY_SAFE (the PreToolUse judges). What
            # a repeat can do there: cloud/env/scope-guard and role_write_guard append a
            # guard.log row per run, so a retried call can leave a duplicate row, and cloud-guard
            # may have written its said-once marker, so the repeat stays silent about it. The
            # decision is never changed by either. Every other guard row keeps its single
            # attempt: approval-hook records an approval, completion-audit's `_block_once`
            # writes a marker and then exits 2 (a kill between the two makes a repeat delete the
            # marker and exit 0), and promote-gate / verify-gate run longer than a retry could.
            # The retry also needs the dispatch deadline to leave room for the cleanup of a
            # second timeout (see _retry_reserve), so a retried guard cannot outlive the deadline.
            if row.script not in RETRY_SAFE:
                res["no_retry"] = "this row is not retry-safe"
            else:
                retry_for = min(float(row.timeout),
                                mono_end - time.monotonic() - _retry_reserve(windows))
                if retry_for >= RETRY_FLOOR:
                    first = res
                    res = run_child(command, stdin, retry_for, ends(retry_for), cwd=cwd)
                    res["attempts"] = 2
                    res["first_said"] = _excerpt(first["stderr"])
                else:
                    res["no_retry"] = "no room before the dispatch deadline"
        return res

    def run_wrapper(row, argv, own):
        use_bash = bash
        if windows and bash in ("bash", None):  # not resolved up front, or resolved as could-not-tell (B-124)
            use_bash, problem = get_bash()
            if use_bash is None:
                # never spawned; on the B-124 Stop path the row is reported as unchecked, not as a fault -- except
                # the completion audit: the bound covers only the bash-only rows, so an audit that reached no
                # verdict (direct route off, or its direct run failed) stays a fault and blocks an armed Stop
                audit = stop_unknown is not None and argv[0] == "completion-audit.sh"
                return {"exit": None, "stdout": b"", "stderr": b"", "timed_out": False, "pid": 0,
                        "error": (f"{argv[0]} reached no verdict and its Git Bash fallback could not run: "
                                  if audit else "") + _no_bash_message(problem),
                        "unchecked": stop_unknown is not None and not audit}
        command, flavour = _argv_for(argv, scripts, use_bash, pwsh)
        if command is None:
            return {"exit": None, "stdout": b"", "stderr": b"", "timed_out": False, "pid": 0,
                    "error": f"no PowerShell was found to run {argv[0]}"}
        res = attempt(row, command, dict(env, CREW_HOOK_FLAVOUR=flavour), raw, None, own)
        if argv[0] == "context-watch.sh" and res["exit"] == 2 and not res["timed_out"] and _continuing(raw):
            # the wrapper knows two spellings of `stop_hook_active`; with others and no usable python it asks again
            res["exit"] = 0
            res["stderr"] = res["stderr"] + (b"crew-hook: context-watch.sh exited 2, which does not block a "
                                             b"continuing Stop.\n")
        return res

    def no_wrapper_after(argv, plan, res):
        """The answer for a direct run that ended by itself where its wrapper must not judge after it, else None. The
        gate and the role guard stop themselves (124) with next to no time left, so a wrapper started then is
        killed at the deadline, which is a fault, and a fault passes in a repo that is not armed."""
        if res["exit"] in plan.accept:
            return None
        if argv[0] == "role-write-guard.sh":
            return _role_fallback(raw, res, plan.command[0])
        if argv[0] == "promote-gate.sh" and (plan.last_word or res["exit"] == SELF_LIMIT_EXIT):
            return _gate_refusal(res, "reached its own time limit (exit 124)" if res["exit"] == SELF_LIMIT_EXIT
                                 else f"failed to run (exit {res['exit']})")
        return res if plan.last_word else None

    def work(index, row, argv):
        remaining = mono_end - time.monotonic()
        own = min(float(row.timeout), remaining)
        script = os.path.join(scripts, argv[0])
        if not os.path.isfile(script):
            results[index] = {"exit": None, "stdout": b"", "stderr": b"", "timed_out": False, "pid": 0,
                              "error": f"{argv[0]} is missing at {script}"}
            return
        if own <= 0:
            results[index] = {"exit": None, "stdout": b"", "stderr": b"", "timed_out": True, "pid": 0,
                              "error": "", "attempts": 0, "no_retry": "the dispatch deadline had passed"}
            return
        started = now_ms()
        plan = (direct_plan(argv, payload, raw, env, scripts, windows=windows)
                if direct and argv[0] in DIRECT else None)
        if plan == _SKIP:
            res = {"exit": 0, "stdout": b"", "stderr": b"", "timed_out": False, "error": "", "pid": 0,
                   "attempts": 1}
            if argv[0] == "completion-audit.sh":
                _audit_marker_clear(raw, env)
        elif isinstance(plan, Passed):
            # stderr for the log, systemMessage for the user: Claude Code does not show stderr on exit 0
            res = {"exit": 0, "stdout": (json.dumps({"systemMessage": plan.note}) + "\n").encode("utf-8"),
                   "stderr": (plan.note + "\n").encode("utf-8"), "timed_out": False, "error": "", "pid": 0,
                   "attempts": 1}
        elif plan is not None:
            res = attempt(row, plan.command, dict(plan.env, CREW_HOOK_FLAVOUR="bash"), plan.stdin, plan.cwd, own)
            answer = None if res["timed_out"] or res["error"] else no_wrapper_after(argv, plan, res)
            if answer is not None:
                res = answer
            elif not res["timed_out"] and (res["error"] or res["exit"] not in plan.accept):
                # not a decision the wrapper would have passed through: the wrapper judges, as it always did
                said, ended = res["error"] or f"exit {res['exit']}", not res["error"]
                own = min(float(row.timeout), mono_end - time.monotonic())
                if own <= 0:
                    res = {"exit": None, "stdout": b"", "stderr": b"", "timed_out": True, "pid": 0, "error": "",
                           "attempts": 0, "no_retry": "the dispatch deadline had passed"}
                else:
                    res = run_wrapper(row, argv, own)
                if ended and argv[0] == "promote-gate.sh" and res["exit"] not in (0, 2):
                    problem = f" ({res['error']})" if res["error"] else ""
                    res = _gate_refusal(res, f"ended with {said}, and its wrapper gave no answer either{problem}")
                res["fell_back"] = said
            elif argv[0] == "completion-audit.sh" and not res["timed_out"]:
                _audit_marker_clear(raw, env)  # python reached a verdict: the next failure to run starts afresh
            elif argv[0] in ENDS_ZERO and not res["timed_out"]:
                res["exit"] = 0
        else:
            res = run_wrapper(row, argv, own)
        res["start_ms"], res["end_ms"] = started, now_ms()
        results[index] = res
        _trace(trace, event, argv, res["pid"])
        _timing(timing, event, argv, res)

    for index, (row, argv) in enumerate(chosen):
        thread = threading.Thread(target=work, args=(index, row, argv), daemon=True)
        threads.append(thread)
        thread.start()
    for thread in threads:
        thread.join()
    outcome = _settle(event, chosen, results, root, armed_fn, stop_unknown,
                      notification=event == "UserPromptSubmit" and is_task_notification(payload))
    return outcome if warning is None else _with_warning(event, outcome, warning)


def _no_bash_message(problem):
    # The wording follows what was actually established (a resolver that returns a bare str
    # means "absent"): a Git Bash that exists but did not answer is a busy host, not a missing
    # Git, and must never say "Install Git for Windows". Fail closed in every case.
    kind = getattr(problem, "kind", "absent")
    if kind == "absent":
        message = ("crew hooks need Git for Windows (a strictly resolved Git Bash), and none was found: "
                   f"{problem}. Install Git for Windows.")
    elif kind == "unknown":
        message = (f"crew hooks could not tell whether Git Bash works (could not tell, not 'missing'): {problem}. "
                   "This is not a missing-Git error: wait a few seconds and retry the same call. Nothing was "
                   "judged, so this call is blocked rather than let through unchecked.")
    else:
        message = (f"crew hooks found Git Bash but it failed its self-test: {problem}. "
                   "Repair or reinstall Git for Windows.")
    return message


# Their rows all have a direct route, yet they still ask for Git Bash on Windows: a host without it is warned
# (a systemMessage at SessionStart, a stderr note before a compaction) while the rows run (CLDDEV-335).
WARN_WITHOUT_BASH = ("SessionStart", "PreCompact")


def _with_warning(event, outcome, warning):
    """`outcome` (what the rows said) with `_no_bash`'s warning merged in; the rows' exit code stands."""
    code, out, err = outcome
    said = [{"exit": 0, "stdout": data.decode("utf-8", "replace"), "stderr": ""} for data in (out, warning[1])]
    return code, merge(event, said)["stdout"].encode("utf-8"), err + warning[2]


def _no_bash(event, problem, root, armed_fn):
    message = _no_bash_message(problem)
    if event in BLOCKING_EVENTS and armed_fn(root):
        return 2, b"", (message + "\n").encode("utf-8")
    if event == "SessionStart":
        return 0, (json.dumps({"systemMessage": message}) + "\n").encode("utf-8"), b""
    return 0, b"", (message + "\n").encode("utf-8")


UNKNOWN_TIMEOUT = "crew-hook: UNKNOWN (guard timeout, not a policy deny)"
UNKNOWN_RESOURCE = "crew-hook: UNKNOWN (resource exhaustion, not a policy deny)"
UNKNOWN_PYTHON = "crew-hook: UNKNOWN (no usable python, not a policy deny)"
# Anchored to the diagnostic forms a failed fork or allocation really prints, one per line: a
# prefix of `word: ` labels (`bash: `, `env-guard: `), then the message, or an exception line. Text
# that merely QUOTES these words (a path such as C:\work\MemoryError-tests\guard.py in a traceback,
# a quoted command naming EAGAIN, a sentence mentioning errno 11) starts with none of them.
_LBL = r"(?:[\w.\-]+:[ \t]+)*"
_RESOURCE_RE = re.compile(
    r"^[ \t]*(?:\d+[ \t]+\[main\][ \t]+\S+[ \t]+\d+[ \t]+)?" + _LBL
    + r"(?:fork:[ \t]+(?:retry:[ \t]+)?(?:Resource temporarily unavailable|failed|cannot)\b"
    r"|dofork:[ \t]+child\b[^\n]*\berrno 11\b"
    r"|fork failed\b"
    r"|(?:can(?:'|no)t|unable to|could not|failed to)[ \t]+fork\b"
    r"|(?:\[Errno 12\][ \t]+)?Cannot allocate memory\b)"
    r"|^[ \t]*(?:\w*Error:[ \t]+)?\[Errno 11\][ \t]+Resource temporarily unavailable\b"
    r"|^could not start\b[^\n]*\[Errno 11\]"
    r"|^[ \t]*OSError:[ \t]+\[Errno 11\]"
    r"|^[ \t]*MemoryError\b"
    r"|^[ \t]*\w*Error:[ \t]+EAGAIN\b",
    re.IGNORECASE | re.MULTILINE)
# The guards' own fixed no-python refusals (each is the literal first words of the `echo ... >&2;
# exit 2` in the .sh named beside it; a test pins every one to its script). A refusal is the whole
# of that guard's stderr, so only a stderr that is exactly ONE line starting with one of these is
# relabelled: a real deny that merely quotes the words (a path such as notes/no usable python.md in
# scope-guard's `refused {tool} on {path}`) neither starts with them nor is a single such line.
NO_PYTHON_REFUSALS = (
    "SCOPE GUARD: no usable python - cannot judge",                        # scope-guard.sh
    "cloud-guard: no usable python, and",                                  # cloud-guard.sh
    "env-guard: no usable python, and",                                    # env-guard.sh
    "COMPLETION AUDIT: no usable python - the tree was not audited",       # completion-audit.sh
    "crew: /crew:approve was NOT recorded -- no usable python",            # approval-hook.sh
    "crew: /crew:confirm-config was NOT recorded -- no usable python",     # approval-hook.sh
    "crew: /crew:allow-run gave NO receipt -- no usable python",           # approval-hook.sh
    "PROMOTION BLOCKED: no usable python",                                 # promote-gate.sh
    "role-write-guard: no usable python found",                            # role-write-guard.sh
)


def _is_no_python_refusal(stderr):
    lines = stderr.strip().splitlines()
    return len(lines) == 1 and lines[0].startswith(NO_PYTHON_REFUSALS)


def _unknown_label(res):
    """The label naming WHY a guard did not decide, or "" when it is none of the known causes.
    It reads stderr in every branch that has no decision (error, timeout, undecided exit), because
    an undecided child never reaches the timeout branch. A label never changes the verdict: the
    caller still fails closed. Resource exhaustion is looked for first, since a guard that could
    not fork also tends to time out."""
    said = _text(res["stderr"])
    if _RESOURCE_RE.search(said) or _RESOURCE_RE.search(res["error"] or ""):
        return UNKNOWN_RESOURCE
    if res["timed_out"]:
        return UNKNOWN_TIMEOUT
    return ""


def _settle(event, chosen, results, root, armed_fn, stop_unknown=None, notification=False):
    """Turn the children's raw results into merge input, applying B8. `notification` (a genuine harness
    task-notification on UserPromptSubmit, `is_task_notification`) turns a guard's FAULT into a note: it is the
    one fail-open, and a guard's decision (exit 2) is not a fault, so it still blocks."""
    merge_in, notes, faults, heard, unchecked = [], [], [], [], []
    for (row, argv), res in zip(chosen, results):
        name = " ".join(argv)
        if stop_unknown is not None and res.get("unchecked"):
            unchecked.append((name, row.guard))  # never ran: Git Bash could not be told (B-124)
            continue
        undecided = not res["error"] and not res["timed_out"] and res["exit"] not in (0, 2)
        if res["error"] or res["timed_out"] or undecided:
            attempts = res.get("attempts", 1)
            why = f"; no retry: {res['no_retry']}" if res.get("no_retry") else ""
            first = f"; attempt 1 said: {res['first_said']!r}" if res.get("first_said") else ""
            reason = res["error"] or (f"{name} timed out (attempts={attempts}{why}{first}; its limit is "
                                      f"{row.timeout}s, or the dispatch deadline) and was killed")
            if undecided:
                reason = f"{name} exited {res['exit']} without a decision"
            label = _unknown_label(res)
            said = _text(res["stderr"])
            if said:
                heard.append(said if said.endswith("\n") else said + "\n")
            if row.guard and event in BLOCKING_EVENTS:
                if notification and row.script in NOTIFICATION_SAFE:
                    notes.append((f"{label}\n" if label else "") + f"crew-hook: {reason}; {NOTIFICATION_PASS}.\n")
                else:
                    faults.append((label, f"crew-hook: {reason}"))
            else:
                notes.append((f"{label}\n" if label else "") + f"crew-hook: {reason}\n")
            continue
        stderr = _text(res["stderr"])
        if res["exit"] == 2 and _is_no_python_refusal(stderr):
            # a guard's own "no usable python" refusal still blocks, but it is not a policy deny
            stderr = UNKNOWN_PYTHON + "\n" + stderr
        merge_in.append({"exit": res["exit"], "stdout": _text(res["stdout"]), "stderr": stderr})
    if unchecked:
        return _settle_stop_unknown(event, merge_in, notes, faults, heard, unchecked, root, armed_fn, stop_unknown)
    if faults and armed_fn(root):
        text = "".join((f"{label}\n" if label else "") + f"{line}; failing closed (armed repo).\n"
                       for label, line in faults)
        # a child that did block still gets to say why
        return 2, b"", (merge(event, merge_in)["stderr"] + "".join(heard) + text).encode("utf-8")
    why_not = "the repo is not armed, so this is not a block.\n"
    notes.extend((f"{label}\n" if label else "") + f"{line}; {why_not}" for label, line in faults)
    merged = merge(event, merge_in)
    stderr = merged["stderr"] + "".join(heard) + "".join(notes)
    return merged["exit"], merged["stdout"].encode("utf-8"), stderr.encode("utf-8")


UNKNOWN_STOP = "crew-hook: UNKNOWN (Git Bash could not be told, not a pass)"


def _stop_unknown_log(root, decision, rows):
    """One guard.log row per B-124 outcome. `_log_guard` never creates `.crew/` and never raises; the wrap is so
    that not even an import failure changes a verdict."""
    try:
        import crew_config  # pylint: disable=import-outside-toplevel
        crew_config._log_guard(root, (str(int(time.time())), "crew-hook", "Stop", "gitbash-unknown",  # pylint: disable=protected-access
                                      decision, ",".join(rows)))
    except Exception:  # noqa: BLE001, S110  pylint: disable=broad-exception-caught
        pass  # deliberate: a guard.log failure never changes a verdict (see the docstring)


def _stop_unknown_verdict(raw, root, state_dir, rows):
    """(block, why, decision) for a Stop whose guard rows could not run because Git Bash could not be told.
    A continuation verify-gate.sh itself would exit on is let through; a fresh Stop blocks up to
    UNKNOWN_STOP_BLOCKS times per session and project, then is let through. A count that cannot be told or
    cannot be written always blocks (an unknown is never read as exhausted). `rows` are the unchecked rows:
    what context-watch would have done is named only when it is one of them."""
    watch = "context-watch.sh" in rows
    no_clear = " (context-watch's auto-clear was skipped)" if watch else ""
    skipped = "verify-gate's checks" + (" and context-watch's handoff request" if watch else "")
    if _gate_continuation(raw):
        return False, ("this is a stop_hook_active continuation turn, on which those checks would not have blocked"
                       + no_clear), "allowed-unchecked:continuation"
    try:
        path = _stop_unknown_path(raw, root, state_dir)
    except ValueError:
        return True, "The Stop-block count could not be told (the project cannot be named), so it was not counted.", \
            "blocked count-unknown"
    count = _stop_unknown_read(path)
    if count is None:
        return True, "The Stop-block count for this session could not be read, so this Stop is blocked.", \
            "blocked count-unknown"
    if count >= UNKNOWN_STOP_BLOCKS:
        return False, (f"the {UNKNOWN_STOP_BLOCKS}-block bound for this session was reached ({skipped} were "
                       "skipped)"), "allowed-unchecked:bound"
    count += 1
    if not _stop_unknown_write(path, count):
        return True, "This Stop block could not be counted (the count file could not be written).", \
            "blocked uncounted"
    return True, (f"Stop block {count} of {UNKNOWN_STOP_BLOCKS} this session; after {UNKNOWN_STOP_BLOCKS} the Stop "
                  "is let through with an UNKNOWN notice."), f"blocked {count}/{UNKNOWN_STOP_BLOCKS}"


def _settle_stop_unknown(event, merge_in, notes, faults, heard, unchecked, root, armed_fn, stop):
    """B-124 D7: the rows that ran are judged as usual; the rows that could not run (Git Bash could not be told)
    are named. A real block or a fault in a row that ran still blocks, with the UNKNOWN notice added. Otherwise an
    unchecked guard applies the continuation rule and the per-session bound; an unchecked non-guard is a note."""
    rows = [name for name, _ in unchecked]
    problem = stop["problem"]
    notice = f"{UNKNOWN_STOP}: Stop checks {', '.join(rows)} did not run: {problem}."
    merged = merge(event, merge_in)
    if merged["exit"] == 2 or (faults and armed_fn(root)):
        text = "".join((f"{label}\n" if label else "") + f"{line}; failing closed (armed repo).\n"
                       for label, line in faults)
        _stop_unknown_log(root, "blocked-by-checks", rows)
        return 2, b"", (merged["stderr"] + "".join(heard) + text + notice + "\n").encode("utf-8")
    if not any(guard for _, guard in unchecked):
        stderr = merged["stderr"] + "".join(heard) + "".join(notes) + notice + "\n"
        return merged["exit"], merged["stdout"].encode("utf-8"), stderr.encode("utf-8")  # non-guard unchecked: note
    block, why, decision = _stop_unknown_verdict(stop["raw"], root, stop["state"], rows)
    _stop_unknown_log(root, decision, rows)
    if block:
        # the rows that ran were judged; name the ones that did not, instead of the generic "nothing was judged"
        message = (f"{notice} crew hooks could not tell whether Git Bash works (could not tell, not 'missing'), so "
                   f"those checks are owed: this Stop is blocked. {why}\n")
        return 2, b"", (merged["stderr"] + "".join(heard) + "".join(notes) + message).encode("utf-8")
    line = f"{notice} Let through because {why}."
    merge_in = merge_in + [{"exit": 0, "stdout": json.dumps({"systemMessage": line}) + "\n", "stderr": line + "\n"}]
    merged = merge(event, merge_in)
    stderr = merged["stderr"] + "".join(heard) + "".join(notes)
    return 0, merged["stdout"].encode("utf-8"), stderr.encode("utf-8")


def parse_args(argv):
    event, harness, rest = None, "claude", list(argv)
    while rest:
        item = rest.pop(0)
        if item == "--harness":
            harness = rest.pop(0) if rest else "claude"
        elif event is None:
            event = item
    return event, harness


def main(argv=None, stdin=None, stdout=None, stderr=None, env=None):
    if sys.version_info < OLDEST_PYTHON:
        return TOO_OLD
    env = dict(os.environ) if env is None else env
    stdin = stdin if stdin is not None else sys.stdin.buffer
    stdout = stdout if stdout is not None else sys.stdout.buffer
    stderr = stderr if stderr is not None else sys.stderr.buffer
    event, harness = parse_args(sys.argv[1:] if argv is None else argv)
    root = env.get("CLAUDE_PROJECT_DIR") or ""
    code, out, err = 0, b"", b""
    notification = False
    try:
        root = root or os.getcwd()
        if event not in EVENTS:
            return 0
        try:
            deadline = int(env["CREW_HOOK_DEADLINE"])
        except (KeyError, ValueError):
            deadline = now_ms() + (event_timeout(event) - DEADLINE_MARGIN) * 1000
        raw, problem = read_stdin(stdin, deadline)
        if problem:
            code, err = _fault(event, root, f"crew-hook: {problem}")
        else:
            notification = event == "UserPromptSubmit" and is_task_notification(parse_payload(raw))
            code, out, err = dispatch(event, harness, raw, deadline, env, root)
    except Exception as exc:  # noqa: BLE001  pylint: disable=broad-exception-caught
        code, err = _fault(event, root, f"crew-hook: dispatcher error {type(exc).__name__}: {exc}", notification)
    for stream, data in ((stdout, out), (stderr, err)):
        if data:
            try:
                stream.write(data)
                stream.flush()
            except (OSError, ValueError):
                pass  # the reader is gone; the exit code is all that is left to give
    return code


def _fault(event, root, message, notification=False):
    # no row is known here (the dispatcher itself failed): the pass holds only if EVERY guard of the event may take it
    if notification and all(row.script in NOTIFICATION_SAFE for row in TABLE if row.event == event and row.guard):
        return 0, f"{message}; {NOTIFICATION_PASS}.\n".encode("utf-8")
    if event in BLOCKING_EVENTS and armed(root):
        return 2, f"{message}; failing closed (armed repo).\n".encode("utf-8")
    return 0, f"{message}; the repo is not armed, or this event cannot block, so nothing is blocked.\n".encode("utf-8")


if __name__ == "__main__":
    sys.exit(main())
