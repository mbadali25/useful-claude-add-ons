"""The auto-clear sender: types `/clear` (or, with --resume, T-0006's resume
prompt) into the terminal that owns this session (CLDDEV-335, ported from
auto-clear.sh).

It does not clear the conversation: a hook cannot reset its parent's state. It
drives the terminal the way a human would -- except method `notify`, which
types nothing and prints a systemMessage saying it is safe to run the command.

By hand (CLDDEV-338), with auto-clear.sh's own options:

    crew_auto_clear.py --session ID [--root DIR]     apply the conditions, then send
    crew_auto_clear.py --dry-run --force             print the plan, send nothing
    crew_auto_clear.py --resume --session ID --source clear|compact [--dry-run]

crew_context.py (to resume), `crew_context_watch.py entry` and auto-clear.sh pass six values instead, `root
session source resume dry_run force`, from the repo, with the bash to use in CREW_AC_BASH. With no python
auto-clear.sh does nothing: nothing checked never clears.

Every condition lives in crew_autocycle.py, and every one is a refusal: the
MACHINE opted in (context.autoClear.enabled in ~/.claude/crew/config.json; a
repo may switch it off, never on); this session asked for a wrap-up and the
reading behind it was trustworthy; the handoff was written after that request
and is real; an armed wrap-up's results are on disk; the session is bound to
its own process and the target is proven from that process. Every refusal is
written to .crew/.autoclear.log, because a Stop hook's stderr is invisible on
exit 0.

`--force` skips the handoff conditions AND the wrap-up check. It is for testing
by hand: no hook passes it and no config key turns it on.

The keystrokes are sent by a detached bash script, after a delay: this runs
from a Stop hook, and the prompt does not exist until the turn has ended.

Standard library only; its callers start it with `-I -X utf8`, so it puts its
own directory on sys.path.
"""

import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crew_common  # noqa: E402  pylint: disable=wrong-import-position

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
LOG = ".crew/.autoclear.log"
_NO_PLAN = "refusing - could not read the plan from crew_autocycle.py"


def _bytes(text):
    """What a print() of `text` put on the pipe: what cannot be encoded is
    escaped, never dropped and never a traceback."""
    return text.encode("utf-8", "backslashreplace")


def emit(text, stream=None):
    """`text` with LF line ends on every platform."""
    stream = stream or sys.stdout
    stream.flush()
    stream.buffer.write(_bytes(text))
    stream.buffer.flush()


def note(message):
    """One line to the log and to stderr; the log is the one anybody reads.
    The `.crew/` gate in main() runs before this, so it creates no directory."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        with open(LOG, "ab") as handle:
            handle.write(_bytes(f"{stamp}\t{message}\n"))
    except OSError:
        pass  # stderr below still says it
    emit(f"autoclear: {message}\n", sys.stderr)


def system_message(text):
    emit(json.dumps({"systemMessage": text}) + "\n")


def read_plan(name, *args):
    """crew_autocycle's `plan` or `resume_plan` as one-line strings, or None
    when the module could not be read at all -- "could not tell"."""
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            import crew_autocycle  # pylint: disable=import-outside-toplevel
            try:
                result = getattr(crew_autocycle, name)(*args)
            except Exception as exc:  # pylint: disable=broad-except
                # A `plan` that raised has always been logged as "could not read
                # the plan": the shell dropped its refusal's empty last fields.
                if name != "resume_plan":
                    return None
                result = {"status": "refuse", "reason": f"internal error: {exc.__class__.__name__}"}
        fields = ("status", "reason", "method", "target", "label", "command", "delay", "key",
                  "timeout", "marker", "decision")
        plan = {field: " ".join(str(result.get(field, "")).splitlines()) for field in fields}
        for field in ("reason", "label", "command", "decision"):
            plan[field] = _bytes(plan[field]).decode("utf-8")
    except Exception:  # pylint: disable=broad-except
        return None
    return plan


def claim(path):
    """Create `path`, False when it is already there or cannot be made: one
    sender wins the claim."""
    try:
        with open(path, "xb"):
            pass
    except OSError:
        return False
    return True


def _posix(path):
    """`path` as the generated bash script spells it."""
    return path.replace("\\", "/") if os.name == "nt" else path


def write_sender(body):
    """A new sender script holding `body(its own path)`, or None."""
    try:
        handle, path = tempfile.mkstemp(prefix="tmp.", dir=os.environ.get("TMPDIR") or None)
        with os.fdopen(handle, "wb") as out:
            out.write(body(_posix(os.path.abspath(path))).encode("utf-8", "surrogateescape"))
    except (OSError, ValueError):
        return None
    return path


def spawn(path):
    """Start the sender detached: its own session, none of the hook's pipes
    (the hook's reader must see EOF now, not after the delay). False when it
    could not be started."""
    env = dict(os.environ)
    bash = env.pop("CREW_AC_BASH", "") or "bash"
    if os.name == "nt":
        # Git Bash re-parses the arguments a native process hands it (an
        # apostrophe or a brace in a path is eaten), so the path travels in the
        # environment and the command line stays this one fixed text.
        env["CAC_SENDER"] = _posix(path)
        env.pop("PWD", None)
        # Imported here: it imports crew_autocycle, and at the top a broken one
        # would end this script before it could say it could not tell.
        import crew_handoff_read  # pylint: disable=import-outside-toplevel
        cmd = [crew_handoff_read._native(bash), "-c", 'exec "$BASH" "$CAC_SENDER"']  # pylint: disable=protected-access
    else:
        cmd = [crew_common.resolve_tool("bash") or bash, path]
    sys.stdout.flush()
    try:
        subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,  # pylint: disable=consider-using-with
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(path)
        return False
    return True


# --- Resume mode (T-0013) ----------------------------------------------------

_PROBE = r"""note() { printf '%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "auto-resume: $1" >> "$LOG" 2>/dev/null; }
probe() { tmux capture-pane -p -e -t "$PANE" 2>/dev/null | "$PY" "$AC" probe 2>/dev/null | tr -d '\r'; }
"""

# The ready gate. The spike (Claude Code 2.1.282) measured the input ready by
# 0.134 s, but on /compact it looks empty while SessionStart hooks still run,
# so ready also means no `esc to interrupt`. A non-empty line is a human
# typing: refuse at once. Anything else waits, up to TIMEOUT, then refuses.
# The inhibit is checked after the probe, immediately before the keystroke, so
# the suite exercises every gate above. Text and Enter half a second apart:
# arriving in one read, a text over ~60 characters plus its Enter is taken as a
# paste and the Enter becomes a newline (T-0013 spike; 0.3 s measured enough).
_SENDER = r"""deadline=$(( $(date +%s) + TIMEOUT ))
state=$(probe)
while [ "$state" != "ready" ]; do
  if [ "$state" = "nonempty" ]; then
    note "refusing - the input line of $PANE is not empty, so nothing was typed - run $TEXT yourself"
    exit 0
  fi
  if [ "$(date +%s)" -ge "$deadline" ]; then
    note "refusing - the input line of $PANE did not become ready within ${TIMEOUT}s (last probe: ${state:-no answer}), so nothing was typed - run $TEXT yourself"
    exit 0
  fi
  sleep 0.25
  state=$(probe)
done
if [ -n "${CREW_AUTOCLEAR_INHIBIT:-}" ]; then
  note "would have typed '$TEXT' into $PANE, but CREW_AUTOCLEAR_INHIBIT is set"
  exit 0
fi
tmux send-keys -t "$PANE" -l "$TEXT"
sleep 0.5
tmux send-keys -t "$PANE" Enter
sleep 1
case "$(probe)" in
  ready|busy) note "typed '$TEXT' into $PANE" ;;
  *) note "typed '$TEXT' into $PANE but could not confirm it was submitted - check the input line and press Enter if it was not" ;;
esac
"""


def resume_script(own, root, plan):
    """The tmux sender: delay -> ready probe -> inhibit -> send-keys."""
    values = (("LOG", f"{root}/{LOG}"), ("PY", _posix(sys.executable)),
              ("AC", _posix(os.path.join(SCRIPTS, "crew_autocycle.py"))), ("PANE", plan["target"]),
              ("TEXT", plan["command"]), ("TIMEOUT", plan["timeout"]))
    assigned = "; ".join(f"{name}={shlex.quote(value)}" for name, value in values)
    return (f"#!/usr/bin/env bash\ntrap {shlex.quote('rm -f -- ' + shlex.quote(own))} EXIT\n"
            f"{assigned}\n{_PROBE}sleep {shlex.quote(plan['delay'])}\n{_SENDER}")


def record_run(root, decision):
    """"ok", or why crew_resume.py did not record the run."""
    try:
        done = subprocess.run([sys.executable, os.path.join(SCRIPTS, "crew_resume.py"), "record", "--root", root,
                               "--decision-json", "-"], input=_bytes(decision), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=False)
        answer = json.loads(done.stdout.replace(b"\r", b"").decode("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):
        answer = {}
    if isinstance(answer, dict) and answer.get("ok") is True:
        return "ok"
    return str(isinstance(answer, dict) and answer.get("reason") or "no answer")


def resume(root, session, source, dry_run):
    """Order: plan -> claim the per-handoff marker LAST (after every refusal)
    -> record the run (a run the loop guard cannot see is never typed) ->
    detached sender. Consent is `resume.auto`, not autoClear.enabled. The
    context hook reads the one `autoresume:` line printed here."""
    def say(text):
        emit(f"autoresume: {text}\n")

    def refuse(reason):
        note(f"refusing - auto-resume: {reason}")
        say(f"refused - {reason}")

    plan = read_plan("resume_plan", os.path.abspath(root), session, source)
    if plan is None:
        return refuse("could not read the resume plan from crew_autocycle.py")
    status, method, command = plan["status"], plan["method"], plan["command"]
    # Off is silent, as for /clear.
    if status == "off":
        return None
    if status != "send":
        return refuse(plan["reason"])
    if dry_run:
        if method == "notify":
            return say(f"would send\n  method: notify\n  command: {command}\n  delay: n/a (notify types nothing)")
        return say(f"would send\n  method: {method}\n  target: {plan['label']}\n  command: {command}\n"
                   f"  delay: {plan['delay']}s\n  ready timeout: {plan['timeout']}s")
    # notify types nothing, so it neither claims the handoff nor records a run.
    if method == "notify":
        note(f"auto-resume: method notify - run {command} yourself (nothing typed)")
        return say(f"notify - run {command} yourself")
    if method != "tmux":
        return refuse(f"method {method} cannot type a resume")
    marker = plan["marker"]
    with contextlib.suppress(OSError):
        os.makedirs(os.path.dirname(marker), exist_ok=True)
    if not claim(marker):
        return refuse(f"this handoff was already typed once (marker {os.path.basename(marker)} exists)")
    recorded = record_run(root, plan["decision"])
    if recorded != "ok":
        return refuse(f"could not record the run ({recorded}) - nothing typed")
    sender = write_sender(lambda own: resume_script(own, root, plan))
    if sender is None:
        return refuse("could not create the sender script")
    if not spawn(sender):
        return refuse("could not start the sender - nothing typed")
    note(f"auto-resume: sent - method tmux, target {plan['label']}, command '{command}' after {plan['delay']}s "
         f"and the ready probe (up to {plan['timeout']}s)")
    return say(f"typing {command} in {plan['delay']}s (method tmux)")


# --- The /clear path ----------------------------------------------------------

def clear_script(own, method, target, command, delay):
    """The sender. It unlinks itself FIRST (T-0065): bash keeps an open script
    readable after unlink on POSIX, so a sender killed in its sleep leaves
    nothing in TMPDIR; the last line is the fallback where it cannot."""
    own_q, target_q, command_q = shlex.quote(own), shlex.quote(target), shlex.quote(command)
    lines = ["#!/usr/bin/env bash\n", f"rm -f -- {own_q}\n", f"sleep {delay}\n",
             f'[ -n "${{CREW_AUTOCLEAR_INHIBIT:-}}" ] && {{ rm -f -- {own_q}; exit 0; }}\n']
    if method == "tmux":
        # -l sends the string literally, so a command containing ; or " is safe.
        lines += [f"tmux send-keys -t {target_q} -l {command_q}\n", f"tmux send-keys -t {target_q} Enter\n"]
    elif method == "xdotool":
        # The window id already resolved, never a fresh title search; re-checked
        # after activation so nothing is typed into whatever is in front.
        lines += [f"xdotool windowactivate --sync {target_q}\n",
                  f'[ "$(xdotool getactivewindow)" = {target_q} ] || exit 0\n',
                  f"xdotool type --clearmodifiers --delay 20 -- {command_q}\n",
                  "xdotool key --clearmodifiers Return\n"]
    lines.append(f"rm -f -- {own_q}\n")
    return "".join(lines)


def clear(root, session, dry_run, force):
    plan = read_plan("plan", os.path.abspath(root), session, force)
    if plan is None:
        note(_NO_PLAN)
        return
    status, reason, method = plan["status"], plan["reason"], plan["method"]
    target, label, command, delay = plan["target"], plan["label"], plan["command"], plan["delay"]
    # Off is silent: a machine that has not opted in gets no log file either.
    if status == "off":
        return
    if status != "send":
        note(f"refusing - {reason}")
        # T-0017: a wrap-up refusal is also SHOWN, so an armed session says why.
        if reason.startswith("wrap-up: "):
            system_message("crew wrap-up: not clearing - " + reason[len("wrap-up: "):])
        return
    if dry_run:
        # `notify` types nothing, so it has no delay to report. Decided by the
        # method, never the number: delaySeconds 0 is a real (instant) wait.
        delay_line = f"delay: {delay}s"
        if method == "notify":
            delay_line = "delay: n/a (notify sends no keystroke)"
        if method == "notify-headless":
            # T-0016: the notice travels in the plan's reason field.
            emit(f"autoclear: would send\n  method: notify-headless\n  command: {command}\n"
                 f"  delay: n/a (nothing is typed)\n  message: {reason}\n")
            return
        # `notify` identifies no window: no empty `target: ` line for it.
        target_line = ""
        if label:
            target_line = f"  target: {label}\n"
        emit(f"autoclear: would send\n  method: {method}\n{target_line}  command: {command}\n  {delay_line}\n")
        return
    # The one-per-session attempt is claimed HERE, after every refusal has had
    # its say, so correcting the config mid-session retries.
    if not force and not claim(f".crew/.autoclear-sent-{plan['key']}"):
        return
    # notify and notify-headless type nothing: printed synchronously, and never
    # claiming the session was cleared or compacted.
    if method == "notify-headless":
        system_message(reason)
        note(f"sent - method notify-headless: {reason}")
        return
    if method == "notify":
        system_message(f"crew: handoff written and verified for this session - it is safe to run {command} now "
                       "(auto-clear will not type it for you).")
        note(f"sent - method notify, command '{command}'")
        return
    # A test suite must never drive the real keyboard. `spawn` goes one step
    # further: the sender is started and stops after its sleep.
    inhibit = os.environ.get("CREW_AUTOCLEAR_INHIBIT", "")
    if inhibit and inhibit != "spawn":
        note("would have sent, but CREW_AUTOCLEAR_INHIBIT is set")
        return
    sender = write_sender(lambda own: clear_script(own, method, target, command, delay))
    if sender is None:
        note("refusing - could not create the sender script")
        return
    if not spawn(sender):
        note("refusing - could not start the sender script")
        return
    note(f"sent - method {method}, target {label}, command '{command}' in {delay}s")


def options(argv):
    """The six values from the options a person types, or None after saying which argument is unknown.
    Changes to the root, as auto-clear.sh does; a root it cannot enter is an empty tuple."""
    flags = {"--resume": "0", "--dry-run": "0", "--force": "0"}
    values = {"--session": "", "--source": "", "--root": os.environ.get("CLAUDE_PROJECT_DIR") or "."}
    rest = list(argv)
    while rest:
        name = rest.pop(0)
        if name in flags:
            flags[name] = "1"
        elif name in values:
            values[name] = (rest.pop(0) if rest else "") or ("." if name == "--root" else "")
        else:
            emit(f"auto-clear: unknown argument '{name}'\n", sys.stderr)
            return None
    try:
        os.chdir(values["--root"])
    except OSError:
        return ()
    if os.name == "nt" and os.environ.get("TMUX") and not os.environ.get("CREW_AC_BASH"):
        # Never a bare `bash`, which can be WSL's here. Unresolved only stops a send that needs it.
        import crew_shell  # pylint: disable=import-outside-toplevel
        found = crew_shell.resolve_gitbash(strict=True, lkg=crew_shell.LastKnownGood())[0]
        os.environ["CREW_AC_BASH"] = found or "crew-no-git-bash"
    return (_posix(os.getcwd()), values["--session"], values["--source"], *flags.values())


def main(argv):
    if not argv or argv[0].startswith("--"):
        argv = options(argv)
        if not argv:
            return 2 if argv is None else 0
    root, session, source, resuming, dry_run, force = argv
    # Gated on the `.crew/` DIRECTORY, not on a config.json (owner decision,
    # crew 1.0 F4): autoClear is a machine-global switch and must work in any
    # crew repo. With no `.crew/` this stays silent and creates nothing.
    if not os.path.isdir(".crew"):
        return 0
    try:
        if resuming == "1":
            resume(root, session, source, dry_run == "1")
        else:
            clear(root, session, dry_run == "1", force == "1")
    except Exception as exc:  # pylint: disable=broad-except
        note(f"refusing - could not tell (internal error: {exc.__class__.__name__})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
