"""The context watcher's Stop work: measure the window, claim the wrap-up marker,
ask for the handoff and hand over to auto-clear (CLDDEV-335, ported from
context-watch.sh).

context-watch.sh is the registered hook. It keeps the route for a host with no
python, and runs this with the payload on stdin, the repo root as its directory
and `session stop_active config bash`, as its own matches read them. `entry`,
which the hook dispatcher runs itself, does the wrapper's own steps in Python
and exits 0 or 2, or 1 when the wrapper has to run instead.

The exit status is the answer, and the shell turns it into the hook's own:
0 allow, 42 block, 43 the config's "context" value is not an object (the shell
names the file). Anything else means this did not run through, which the shell
says. Messages go to stderr; only auto-clear.sh writes to stdout.
Standard library only; the shell starts it with `-I -X utf8`, so it puts its
own directory on sys.path.
"""

import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crew_autocycle  # noqa: E402  pylint: disable=wrong-import-position
import crew_handoff_read  # noqa: E402  pylint: disable=wrong-import-position

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ALLOW, BLOCK, MALFORMED = 0, 42, 43
# The handoff path is fixed (crew_state.CONTEXT_HANDOFF_PATH).
HANDOFF = ".work/HANDOFF.md"
# Git Bash re-parses the arguments a native process hands it (an apostrophe or a
# brace in a path is eaten), so the paths and the session travel in the
# environment and the command line stays this one fixed text.
_SEND = 'exec "$BASH" "$CW_SENDER" --root "$PWD" --session "$CW_SESSION"'
_NO_CONFIG_READ = ("crew context-watch: python resolved but produced no config read (an unexpected interpreter "
                   "failure, not a malformed config) - context warnings are OFF this turn")


def scan(path, warn_at, reserve):
    """(used, source, budget, over, pct, trusted, why) from the transcript.

    The last assistant turn's message.usage is the real window occupancy (input
    + cache_read + cache_creation); sidechain lines are skipped; a size estimate
    is the fallback; the budget comes from a model table, corrected upward by
    the observed peak; the threshold is the LATER of warnAt*budget and
    budget-reserve (warnAt <= 0 stays "fire now"); `trusted` is true only for a
    measured reading of this window."""
    windows = (
        ("[1m]", 1_000_000),
        ("fable", 1_000_000),
        ("opus-5", 1_000_000),
        ("sonnet-5", 1_000_000),
        ("haiku", 200_000),
        ("opus", 200_000),
        ("sonnet", 200_000),
    )
    tiers = (200_000, 500_000, 1_000_000, 2_000_000)
    sidechain = re.compile(r'"isSidechain"\s*:\s*true')
    boundary = re.compile(r'"compact_boundary"|"isCompactSummary"\s*:\s*true')
    last, model, peak, main_bytes = None, "", 0, 0
    last_at, boundary_at, lineno = -1, -1, 0
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                if sidechain.search(line):
                    continue
                lineno += 1
                main_bytes += len(line.encode("utf-8")) + 1
                if boundary.search(line):
                    boundary_at = lineno
                if '"usage"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                msg = rec.get("message") or {}
                usage = msg.get("usage")
                if not isinstance(usage, dict) or "cache_read_input_tokens" not in usage:
                    continue
                last, last_at = usage, lineno
                if msg.get("model") and not msg["model"].startswith("<"):
                    model = msg["model"]
                peak = max(peak, usage.get("input_tokens", 0)
                           + usage.get("cache_read_input_tokens", 0)
                           + usage.get("cache_creation_input_tokens", 0))
    except OSError:
        pass
    if last:
        used = (last.get("input_tokens", 0)
                + last.get("cache_read_input_tokens", 0)
                + last.get("cache_creation_input_tokens", 0))
        source = "exact"
    else:
        used, source = int(main_bytes / 4 * 0.75), "estimated"
    low = model.lower()
    known = any(key in low for key, _ in windows)
    budget = next((w for key, w in windows if key in low), 200_000)
    if peak > budget:
        budget = next((t for t in tiers if t > peak * 1.05), peak * 2)
    if warn_at <= 0:
        threshold = 0
    else:
        threshold = budget * warn_at
        if reserve > 0:
            threshold = max(threshold, budget - reserve)
    threshold = int(threshold)
    over = 1 if budget > 0 and used >= threshold else 0
    pct = int(used / budget * 100) if budget > 0 else 0
    if source != "exact":
        why = "estimated-from-transcript-size"
    elif not known:
        why = "unknown-window"
    elif boundary_at > last_at:
        why = "stale-reading-before-compaction"
    elif used <= 0 or used > budget:
        why = "implausible-reading"
    else:
        why = "measured"
    trusted = 1 if why == "measured" else 0
    return used, source, budget, over, pct, trusted, why


def say(text):
    """One LF-ended line on stderr, on every platform."""
    if isinstance(text, str):
        text = text.encode("utf-8", "replace")
    sys.stderr.flush()
    sys.stderr.buffer.write(text + b"\n")
    sys.stderr.buffer.flush()


def log_trouble(message):
    """This hook's own record that auto-clear looked unhealthy. Never raises:
    when the log cannot be written, the line goes to stderr, never stdout."""
    message = re.sub(rb"[\n\r\t]", b" ", message.replace(b"\0", b""))
    try:
        os.makedirs(".crew", exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()).encode("ascii")
        with open(".crew/.autoclear.log", "ab") as handle:
            handle.write(stamp + b"\t" + message + b"\n")
    except OSError:
        say(b"context-watch: " + message)


def run_auto_clear(bash, session_id):
    """auto-clear.sh writes its stdout (the `notify` JSON) straight to this
    hook's; only its stderr is captured."""
    cmd = [crew_handoff_read._native(bash), "-c", _SEND]  # pylint: disable=protected-access
    os.environ["CW_SENDER"] = os.path.join(SCRIPTS, "auto-clear.sh").replace("\\", "/")
    os.environ["CW_SESSION"] = session_id
    if os.name == "nt":
        os.environ.pop("PWD", None)  # inherited as G:/x; bash then spells it /g/x, as the shell did
    sys.stdout.flush()
    try:
        done = subprocess.run(cmd, stdout=None, stderr=subprocess.PIPE, check=False)
        status, err = done.returncode, done.stderr.rstrip(b"\n")
    except OSError as error:
        status, err = 127, str(error).encode("utf-8", "replace")
    if status < 0:
        status = 128 - status  # the shell's spelling of death by a signal
    if status != 0 or err:
        message = f"auto-clear exited {status}".encode("ascii")
        log_trouble(message + (b" - stderr: " + err if err else b""))


def autocycle(*args):
    """What crew_autocycle.py prints, b"" when it cannot run."""
    try:
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "crew_autocycle.py"), *args],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=False)
    except OSError:
        return b""
    return done.stdout.replace(b"\r", b"").rstrip(b"\n")


def claim(path, data):
    """Create `path` with `data`, False when it is already there or cannot be
    made: one Stop wins the claim. A file whose data could not be written is
    removed, or it would read as a claim somebody won."""
    try:
        handle = open(path, "xb")  # pylint: disable=consider-using-with
    except OSError:
        return False
    try:
        with handle:
            handle.write(data)
    except OSError:
        crew_handoff_read.remove(path)
        return False
    return True


def ask(path, text):
    """Say `text`, for which this Stop holds the claim `path`, and block. A
    request that could not be said gives the claim back, so the next run asks
    (CLDDEV-338). Work out `text` before the claim: a killed run gives nothing
    back."""
    try:
        say(text)
    except BaseException:
        crew_handoff_read.remove(path)
        raise
    return BLOCK


def read_payload(raw):
    """(transcript, session, stop_hook_active) as text, None when the payload
    cannot be read."""
    try:
        payload = json.loads(raw.decode("utf-8", "surrogateescape"))
        if not isinstance(payload, dict):
            return None
    except (ValueError, RecursionError):
        return None

    def field(name):
        return str(payload.get(name, "")).replace("\r", " ").replace("\n", " ").replace("\0", "")

    session = "".join(ch if ord(ch) < 128 else "?" for ch in field("session_id"))
    return field("transcript_path"), session, field("stop_hook_active")


def read_context(path):
    """The config's "context" block: {} when the file cannot be read, None when
    the value is not an object."""
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except Exception:  # pylint: disable=broad-except
        raw = {}
    block = raw.get("context", {}) if isinstance(raw, dict) else {}
    return block if isinstance(block, dict) else None


def marker_record(session_id, used, budget, source, trusted, why):
    """What the wrap-up marker holds. A count that is not a whole number leaves
    it empty, so auto-clear trusts nothing in it."""
    try:
        record = {"session_id": session_id, "requested_at": time.time(), "used": int(str(used)),
                  "budget": int(str(budget)), "source": source, "trusted": trusted == 1, "why": why}
    except ValueError:
        return b"\n"
    return json.dumps(record).encode("ascii") + b"\n"


def main(argv, send=None):
    session_id, stop_active, config, bash = argv
    sys.stderr.reconfigure(newline="\n")  # the shell's line ends, on Windows too
    # Asked of the OS, not passed in: nothing can re-parse it on the way.
    root = os.getcwd()
    if os.name == "nt":
        root = root.replace("\\", "/")
    stop_active = stop_active == "1"
    transcript, parsed_stop = "", ""
    if not stop_active:
        payload = read_payload(sys.stdin.buffer.read())
        if payload is None:
            return ALLOW
        transcript, parsed_session, parsed_stop = payload
        # The properly-parsed id wins over the shell's match, when there is one.
        session_id = parsed_session or session_id
    key = crew_autocycle.session_key(session_id)
    marker = f".crew/.handoff-requested-{key}"
    sent = f".crew/.autoclear-sent-{key}"
    escalated = f".crew/.wrapup-escalated-{key}"
    # The forced continuation: the one turn the handoff has just been written
    # on. Hand over to auto-clear, ask for nothing.
    if stop_active:
        if os.path.isfile(marker):
            (send or run_auto_clear)(bash, session_id)
        return ALLOW
    if parsed_stop in ("True", "true"):
        return ALLOW
    if not os.path.isfile(transcript):
        # A path only Git Bash can open: it was found there and cannot be read here.
        native = crew_handoff_read._native(transcript)  # pylint: disable=protected-access
        if native != transcript and os.path.isfile(native):
            say(_NO_CONFIG_READ)
        return ALLOW
    block = read_context(config)
    if block is None:
        return MALFORMED
    try:
        try:
            reserve = max(0, int(block.get("reserveTokens", 0) or 0))
        except (TypeError, ValueError):
            reserve = 100_000
    except OverflowError:
        say(_NO_CONFIG_READ)
        return ALLOW
    enabled = str(block.get("enabled", True)).lower()
    # The shell split "warnAt enabled reserve" on blanks and read the second
    # field off the first line, so a padded "false " is still off.
    words = f'{block.get("warnAt", 0.4)} {enabled} {reserve}'.replace("\r", "").split("\n")[0]
    if enabled == "false" or re.findall(r"[^ \t]+", words)[1:2] == ["false"]:
        return ALLOW
    try:
        used, source, budget, over, pct, trusted, why = scan(
            transcript, float(str(block.get("warnAt", 0.4))), reserve)
    except Exception:  # pylint: disable=broad-except
        return ALLOW  # no reading: stand down

    if os.path.isfile(marker):
        # A measured reading back under the threshold means the window shrank
        # since the wrap-up: re-arm. An estimate must not.
        if over == 0 and source == "exact":
            for name in (marker, sent, escalated):
                crew_handoff_read.remove(name)
            return ALLOW
        # T-0017: an armed wrap-up whose results are not on disk is fed back to
        # the model once, and not after the clear was already sent.
        if (not os.path.isfile(sent)
                and autocycle("wrapup-armed", "--root", root, "--session", session_id) == b"on"):
            reason = autocycle("wrapup-check", "--root", root)
            if reason != b"ok" and claim(escalated, b""):
                return ask(escalated, b"crew wrap-up incomplete: "
                           + (reason or b"the wrap-up check gave no answer")
                           + b". Fix exactly that, run /crew:handoff --wrap-up again, end the turn.")
        # Already asked about. Never block twice for one crossing.
        (send or run_auto_clear)(bash, session_id)
        return ALLOW
    if over == 0:
        return ALLOW
    # T-0017: armed, the warning IS the wrap-up procedure.
    message = autocycle("wrapup-message", "--root", root, "--session", session_id, "--pct", str(pct))
    # The once-per-crossing gate, claimed atomically, with only the request left to say.
    if not claim(marker, marker_record(session_id, used, budget, source, trusted, why)):
        return ALLOW
    return ask(marker, message or (
        f"You are at roughly {pct}% of the context budget. Reach a stopping point\n"
        f"now: finish or safely abandon the change in flight, write {HANDOFF} per the\n"
        "crew-context skill, update the ticket, then tell the user the session is\n"
        "ready to clear. Do not start new work."))


def _send_direct(_bash, session_id):
    """`run_auto_clear` with no auto-clear.sh: what that script passes to the
    sender, and what it logs when the sender does not run through."""
    env = dict(os.environ)
    root = os.getcwd()
    if os.name == "nt":
        import crew_shell  # pylint: disable=import-outside-toplevel
        root = root.replace("\\", "/")
        # Never a bare `bash`, which can be WSL's here. Unresolved only stops a send that needs it.
        found = crew_shell.resolve_gitbash(strict=True, lkg=crew_shell.LastKnownGood())[0]
        env["CREW_AC_BASH"] = found or "crew-no-git-bash"
    # root session source resume dry_run force
    cmd = [sys.executable, "-I", "-X", "utf8", os.path.join(SCRIPTS, "crew_auto_clear.py"),
           root, session_id, "", "0", "0", "0"]
    sys.stdout.flush()
    try:
        done = subprocess.run(cmd, env=env, stdout=None, stderr=subprocess.PIPE, check=False)
        status, err = done.returncode, done.stderr
    except OSError as error:
        status, err = 127, str(error).encode("utf-8", "replace") + b"\n"
    if status != 0:
        why = b"could not read the plan from crew_autocycle.py"
        try:
            with open(".crew/.autoclear.log", "ab") as handle:
                handle.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()).encode("ascii")
                             + b"\trefusing - " + why + b"\n")
        except OSError:
            pass
        err += b"autoclear: refusing - " + why + b"\n"
    err = err.rstrip(b"\n")
    if err:
        log_trouble(b"auto-clear exited 0 - stderr: " + err)


def entry():
    """context-watch.sh's own steps, for a caller with no shell. The status is
    the hook's (0 or 2); anything else means the wrapper has to run."""
    import io  # pylint: disable=import-outside-toplevel
    import crew_common  # pylint: disable=import-outside-toplevel
    raw = sys.stdin.buffer.read().split(b"\0", 1)[0]  # the shell's `read` stops at a NUL
    text = raw.decode("utf-8", "surrogateescape")
    active = '"stop_hook_active": true' in text or '"stop_hook_active":true' in text

    def matched(name):
        found = re.search(rf'"{name}"\s*:\s*"([^"]*)"', text)
        return found.group(1) if found else ""

    try:
        target = matched("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or "."
        os.chdir(crew_handoff_read._native(target))  # pylint: disable=protected-access
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1  # the wrapper's shell may be able to open it
    if not os.path.isdir(".crew"):
        return ALLOW
    # The wrapper's shell has tools this PATH may lack: what cannot be told here is not an allow.
    if crew_common.resolve_tool("git") is None:
        return 1
    config, source = "", ""
    if not active:
        transcript = (read_payload(raw) or ("",))[0]
        if os.name == "nt" and transcript.startswith("/") and crew_common.resolve_tool("cygpath") is None:
            return 1
        crew_dir, source, _ = crew_common.repo_config_dir(".")
        if source == crew_common.SOURCE_UNKNOWN:
            return 1
        config = os.path.join(crew_dir, "config.json")
        if not os.path.isfile(config):
            return ALLOW
    sys.stdin = io.TextIOWrapper(io.BytesIO(raw))
    status = main([matched("session_id"), "1" if active else "0", config, None], send=_send_direct)
    if status == MALFORMED:
        if source != crew_common.SOURCE_OWN:
            return 1  # the wrapper names an inherited file in Git Bash's spelling
        say("crew context-watch: .crew/config.json's \"context\" value is malformed (not an object, e.g. null) - "
            "context warnings are OFF until it is fixed")
        return ALLOW
    return 2 if status == BLOCK else status


if __name__ == "__main__":
    try:
        STATUS = entry() if sys.argv[1:] == ["entry"] else main(sys.argv[1:])
    except Exception:  # pylint: disable=broad-except
        STATUS = 1
    raise SystemExit(STATUS)
