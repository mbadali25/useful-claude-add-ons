"""CLDDEV-136: a harness task-notification must reach the session intact.

The UserPromptSubmit hook runs on every prompt, and Claude Code also routes its own
`<task-notification>` messages through it. Two defects garbled those messages:

1. The pre-filter that decides whether `approval-hook.sh` needs python looked for the word
   `approve` ANYWHERE in the payload. A notification whose summary says "approved" or
   "approval" therefore started python, and under load a process start takes 8-15 s against
   a 25 s dispatch deadline.
2. When that guard then timed out, the dispatcher failed closed (exit 2) and the harness
   showed its error in place of the notification.

The fix, and what this file pins (each group has its own sabotage row in `sabotage_crew_hook.py`):

- The word is anchored to where the approval hook can act on it: the start of the prompt
  (`approval_hook._PLAIN_RE`), with the three command names still matched anywhere.
- A FAULT (timeout, crash, no decision) in `UserPromptSubmit` is let through for a genuine
  notification only: `crew_hook.is_task_notification`. Never a guard's decision (exit 2),
  never another event, never a prompt that is not wholly one notification.

MUST-ALLOW cases and MUST-BLOCK cases sit side by side, and every look-alike is a must-block.
"""
import io
import json
import os
import stat
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import approval_hook
import crew_fixtures
import crew_hook
import crew_hook_harness as h

SCRIPTS = h.SCRIPTS
WRAPPER = os.path.join(SCRIPTS, "approval-hook.sh")
BASH = crew_fixtures.resolve_bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="no working bash - approval-hook.sh was NOT run")

NOTE = ("<task-notification>\n<task-id>bq1</task-id>\n<status>completed</status>\n"
        "<summary>Background command \"approve the release\" completed (exit code 0)</summary>\n"
        "</task-notification>")
# Genuine shapes: the word "approve" in every position the pre-filter used to trip on.
GENUINE = {
    "plain": NOTE,
    "trailing-newline": NOTE + "\n",
    "approved-in-summary": NOTE.replace("approve the release", "Approved by the reviewer"),
    "approval-in-summary": NOTE.replace("approve the release", "approval gate passed"),
    "uppercase": NOTE.replace("approve the release", "APPROVE"),
    "task-id-only": "<task-notification><task-id>b1</task-id> done</task-notification>",
}
# Look-alikes: none is a genuine notification, so none may ride the fail-open.
LOOKALIKES = {
    "slash-command": "/crew:approve T-1",
    "plain-text-approval": "approve T-1",
    "please-approve": "please approve T-1 and T-2",
    "hello": "hello",
    "text-after": NOTE + "\n/crew:approve T-1",
    "text-after-plain": NOTE + "\napprove T-1",
    "text-before": "/crew:approve T-1\n" + NOTE,
    "text-before-plain": "please look at this\n" + NOTE,
    "leading-space": " " + NOTE,
    "leading-newline": "\n" + NOTE,
    "command-inside": NOTE.replace("approve the release", "/crew:approve T-1"),
    "command-name-inside": NOTE.replace("approve the release", "crew:approve"),
    "confirm-inside": NOTE.replace("approve the release", "/crew:confirm-config cc-0123abcd"),
    "allow-run-inside": NOTE.replace("approve the release", "/crew:allow-run ar-0123456789ab"),
    "command-tag-inside": NOTE.replace("approve the release",
                                       "<command-name>/crew:approve</command-name><command-args>T-1</command-args>"),
    "two-notifications": NOTE + "\n" + NOTE,
    "nested": "<task-notification>" + NOTE + "</task-notification>",
    "unclosed": NOTE[:-len("</task-notification>")],
    "unopened": NOTE[len("<task-notification>"):],
    "no-task-id": "<task-notification>done</task-notification>",
    "empty": "",
    "case-differs": NOTE.replace("task-notification", "TASK-NOTIFICATION"),
}


def payload(text, event="UserPromptSubmit", **extra):
    body = {"session_id": "s-1", "cwd": "/nowhere", "hook_event_name": event, "prompt": text,
            "prompt_id": "p-1"}
    body.update(extra)
    return json.dumps(body).encode("utf-8")


# --- the predicate ----------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(GENUINE))
def test_a_genuine_notification_is_recognised(name):
    assert crew_hook.is_task_notification(crew_hook.parse_payload(payload(GENUINE[name]))) is True


@pytest.mark.parametrize("name", sorted(LOOKALIKES))
def test_a_look_alike_is_not_a_notification(name):
    assert crew_hook.is_task_notification(crew_hook.parse_payload(payload(LOOKALIKES[name]))) is False


@pytest.mark.parametrize("data", [
    b"", b"[]", b'"x"', b"{}", NOTE.encode(),
    json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": 5}).encode(),
    json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": [NOTE]}).encode(),
    json.dumps({"hook_event_name": "UserPromptSubmit", "message": NOTE}).encode(),
    json.dumps({"prompt": NOTE}).encode(),
    json.dumps({"hook_event_name": "PreToolUse", "prompt": NOTE}).encode(),
    json.dumps({"hook_event_name": "Stop", "prompt": NOTE}).encode(),
    # the notification text in another field, the prompt something else
    json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "/crew:approve T-1", "message": NOTE}).encode(),
], ids=["empty", "list", "string", "empty-object", "not-json", "prompt-int", "prompt-list", "other-field",
        "no-event", "other-event", "stop-event", "notification-elsewhere"])
def test_a_payload_that_is_not_one_user_prompt_submit_notification_is_not_recognised(data):
    assert crew_hook.is_task_notification(crew_hook.parse_payload(data)) is False


# --- the dispatcher: a FAULT in UserPromptSubmit ------------------------------------------------

HANG = "import sys, time\nsys.stdin.buffer.read()\ntime.sleep(60)\n"
CRASH = "import sys\nsys.stdin.buffer.read()\nsys.exit(1)\n"
BLOCK = "import sys\nsys.stdin.buffer.read()\nsys.stderr.write('crew: no\\n')\nsys.exit(2)\n"


def _scripts(tmp_path, approval):
    """Fake UserPromptSubmit rows: the context row passes, the approval row is `approval`."""
    scripts = h.fake_guards(tmp_path, {})
    for name, source in (("approval-hook.sh", approval), ("crew-context.sh", h.PASS_GUARD)):
        with open(os.path.join(scripts, name), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(source)
    return scripts


def _dispatch(monkeypatch, tmp_path, approval, data, armed=True, event="UserPromptSubmit"):
    scripts = _scripts(tmp_path, approval)
    return h.dispatch_fake(monkeypatch, scripts, armed=armed, window_s=15.0, row_timeout=1, event=event,
                           payload=data)


@pytest.mark.parametrize("name", sorted(GENUINE))
@pytest.mark.parametrize("fault", ["hang", "crash"])
def test_a_fault_does_not_garble_a_genuine_notification(name, fault, tmp_path, monkeypatch):
    code, _, err = _dispatch(monkeypatch, tmp_path, HANG if fault == "hang" else CRASH, payload(GENUINE[name]))

    assert code == 0, err
    assert "failing closed" not in err
    assert "task-notification" in err  # the pass is said, not silent


@pytest.mark.parametrize("name", sorted(LOOKALIKES))
@pytest.mark.parametrize("fault", ["hang", "crash"])
def test_a_fault_on_a_look_alike_still_fails_closed(name, fault, tmp_path, monkeypatch):
    code, _, err = _dispatch(monkeypatch, tmp_path, HANG if fault == "hang" else CRASH, payload(LOOKALIKES[name]))

    assert code == 2, err
    assert "failing closed (armed repo)" in err


@pytest.mark.parametrize("text", ["hello", "/crew:approve T-1", "approve T-1", "does the reviewer approve this?"])
def test_a_fault_on_a_real_user_prompt_still_fails_closed(text, tmp_path, monkeypatch):
    code, _, err = _dispatch(monkeypatch, tmp_path, HANG, payload(text))

    assert (code, "failing closed (armed repo)" in err) == (2, True)


def test_a_guards_decision_is_never_a_fault_so_a_notification_is_still_blocked_by_it(tmp_path, monkeypatch):
    code, _, err = _dispatch(monkeypatch, tmp_path, BLOCK, payload(NOTE))

    assert (code, "crew: no" in err) == (2, True)


def test_a_notification_that_is_not_handed_a_fault_is_passed_through_untouched(tmp_path, monkeypatch):
    code, out, err = _dispatch(monkeypatch, tmp_path, h.PASS_GUARD, payload(NOTE))

    assert (code, out, err) == (0, "", "")


@pytest.mark.parametrize("event,rows", [("PreToolUse", {"env-guard.sh": HANG})])
def test_another_event_carrying_notification_text_is_never_let_through(event, rows, tmp_path, monkeypatch):
    """Only `UserPromptSubmit` has the pass: the same text on a PreToolUse payload still fails closed."""
    scripts = h.fake_guards(tmp_path, rows)
    data = payload(NOTE, event=event, tool_name="Bash", tool_input={"command": "ls"})

    code, _, err = h.dispatch_fake(monkeypatch, scripts, window_s=15.0, row_timeout=1, event="PreToolUse",
                                   payload=data)

    assert (code, "failing closed (armed repo)" in err) == (2, True)


def test_a_payload_that_is_not_json_is_never_let_through(tmp_path, monkeypatch):
    code, _, err = _dispatch(monkeypatch, tmp_path, HANG, NOTE.encode("utf-8"))

    assert (code, "failing closed (armed repo)" in err) == (2, True)


def test_an_unarmed_repo_is_unchanged_and_says_it_is_not_armed(tmp_path, monkeypatch):
    code, _, err = _dispatch(monkeypatch, tmp_path, HANG, payload("/crew:approve T-1"), armed=False)

    assert (code, "the repo is not armed, so this is not a block" in err) == (0, True)


# --- the fail-open is an allowlist of rows, not a property of the event (review 1, F3) ----------------

def test_the_rows_a_notification_may_ride_are_exactly_the_approval_hook():
    assert crew_hook.NOTIFICATION_SAFE == frozenset({"approval-hook.sh"})


def test_every_user_prompt_submit_guard_is_either_listed_or_deliberately_left_out():
    """A guard added to UserPromptSubmit later fails closed on a notification until someone lists it by name."""
    deliberately_left_out = frozenset()
    guards = {row.script for row in crew_hook.TABLE if row.event == "UserPromptSubmit" and row.guard}

    assert guards, "no UserPromptSubmit guard row: the test below would prove nothing"
    assert guards <= crew_hook.NOTIFICATION_SAFE | deliberately_left_out


@pytest.mark.parametrize("fault", ["hang", "crash"])
def test_a_row_that_is_not_listed_fails_closed_on_a_notification(fault, tmp_path, monkeypatch):
    monkeypatch.setattr(crew_hook, "NOTIFICATION_SAFE", frozenset())

    code, _, err = _dispatch(monkeypatch, tmp_path, HANG if fault == "hang" else CRASH, payload(NOTE))

    assert (code, "failing closed (armed repo)" in err) == (2, True)


def test_a_dispatcher_crash_fails_closed_on_a_notification_when_a_guard_of_the_event_is_not_listed(monkeypatch):
    monkeypatch.setattr(crew_hook, "NOTIFICATION_SAFE", frozenset())

    code, err = _main(monkeypatch, payload(NOTE))

    assert (code, "failing closed (armed repo)" in err) == (2, True)


# --- the dispatcher's own failure (main) ---------------------------------------------------------

def _main(monkeypatch, data, deadline_s=20):
    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated crash in dispatch")
    monkeypatch.setattr(crew_hook, "dispatch", boom)
    monkeypatch.setattr(crew_hook, "armed", lambda _root: True)
    out, err = io.BytesIO(), io.BytesIO()
    code = crew_hook.main(["UserPromptSubmit"], stdin=io.BytesIO(data), stdout=out, stderr=err,
                          env={"CLAUDE_PROJECT_DIR": "/nowhere",
                               "CREW_HOOK_DEADLINE": str(crew_hook.now_ms() + deadline_s * 1000)})
    return code, err.getvalue().decode("utf-8", "replace")


def test_a_dispatcher_crash_does_not_garble_a_genuine_notification(monkeypatch):
    code, err = _main(monkeypatch, payload(NOTE))

    assert code == 0, err
    assert "dispatcher error RuntimeError" in err


@pytest.mark.parametrize("name", ["slash-command", "text-after", "command-inside", "two-notifications",
                                  "leading-space"])
def test_a_dispatcher_crash_on_a_look_alike_still_fails_closed(name, monkeypatch):
    code, err = _main(monkeypatch, payload(LOOKALIKES[name]))

    assert (code, "failing closed (armed repo)" in err) == (2, True)


def test_a_dispatcher_crash_on_a_non_json_notification_still_fails_closed(monkeypatch):
    code, _ = _main(monkeypatch, NOTE.encode("utf-8"))

    assert code == 2


# --- the pre-filter is anchored -----------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(GENUINE))
def test_the_prefilter_does_not_ask_python_about_a_notification(name):
    assert crew_hook._approval_wanted(payload(GENUINE[name])) is False  # pylint: disable=protected-access


@pytest.mark.parametrize("text", [
    "approve T-1", "Approve T-1", "APPROVE T-1 through T-3", "please approve T-1", "  approve T-1",
    "\napprove T-1", "\n\n please   approve T-1", "/crew:approve T-1", "/crew:approve --confirm",
    "/crew:confirm-config cc-0123abcd", "/crew:allow-run ar-0123456789ab",
    "<command-name>/crew:approve</command-name><command-args>T-1</command-args>",
    "approve", "approve it",
])
def test_the_prefilter_still_asks_python_about_everything_the_hook_can_act_on(text):
    assert crew_hook._approval_wanted(payload(text)) is True  # pylint: disable=protected-access


@pytest.mark.parametrize("text", [
    "hello", "does the reviewer approve this?", "I approve of T-1", "yes", "please fix this",
    "the plan was approved", "Please review, then approve T-1", "reapprove T-1", "disapprove T-1",
])
def test_the_prefilter_skips_a_sentence_that_merely_uses_the_word(text):
    assert crew_hook._approval_wanted(payload(text)) is False  # pylint: disable=protected-access


@pytest.mark.parametrize("data", [NOTE.encode(), b"approve T-1", b'["approve"]', b'{"prompt": 5, "x": "approve"}',
                                  b'{"x": "approve"}'])
def test_a_payload_with_no_prompt_text_to_anchor_on_keeps_the_old_unanchored_test(data):
    assert crew_hook._approval_wanted(data) is True  # pylint: disable=protected-access


CORPUS = [text for text in (list(GENUINE.values()) + list(LOOKALIKES.values()) + [
    "hello", "does the reviewer approve this?", "I approve of T-1", "Approved.", "yes", "approve T-1",
    "please approve T-1", "approve T-1 and T-2", "approve T-1 through T-3", "approve", "approve it",
    "/crew:approve T-1", "/crew:approve T-1 T-2", "/crew:approve --confirm", "/crew:approve\nT-1",
    "<command-name>/crew:approve</command-name><command-args>T-1</command-args>",
    "<command-message>x</command-message>\n<command-name>/crew:confirm-config</command-name>"
    "<command-args>cc-0123abcd</command-args>",
    "/crew:confirm-config cc-0123abcd", "/crew:allow-run ar-0123456789ab", "x\napprove T-1", "\napprove T-1",
    " approve T-1", " approve T-1", "café approve T-1", "tab\tapprove T-1", "\tapprove T-1",
    "\"approve T-1\"", "He said: approve T-1", "Please approve", "please\napprove T-1",
    # F1 (review 1): Python's `\s` spaces between `please` and `approve`, raw UTF-8 on the wire
    "please approve T-1", "please　approve T-1", "please approve T-1", "please approve T-1",
    " please approve T-1", "please   approve T-1", "please\u0085approve T-1",
    "please approve T-1"]) if text]


def _acts(text):
    """True when approval_hook would do anything but pass this prompt untouched."""
    if approval_hook.parse(text).kind != approval_hook.NONE:
        return True
    return any(approval_hook._command_args(text, name)[0]  # pylint: disable=protected-access
               for name in (approval_hook.ALLOW_RUN_COMMAND, approval_hook.CONFIRM_COMMAND))


@pytest.mark.parametrize("text", CORPUS, ids=range(len(CORPUS)))
def test_the_prefilter_never_skips_a_prompt_the_approval_hook_acts_on(text):
    """No guard weakened: anything the hook can act on is wanted. (The reverse need not hold.)"""
    if _acts(text):
        assert crew_hook._approval_wanted(payload(text)) is True  # pylint: disable=protected-access


# --- approval-hook.sh: the shell pre-filter, with python replaced by a spy ----------------------

def _spy_env(tmp_path, sleep=0):
    """A PATH whose only python records every real run (not the resolver's `-I -c pass` probe)."""
    folder = tmp_path / "spy"
    folder.mkdir()
    log = tmp_path / "python-ran.log"
    spy = folder / "python3"
    with open(spy, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("#!/bin/sh\n"
                     f"[ \"$1 $2\" = '-I -c' ] && {{ echo '{spy.as_posix()}'; exit 0; }}\n"
                     f"echo \"$*\" >> '{log.as_posix()}'\n"
                     f"sleep {sleep}\nexit 0\n")
    os.chmod(spy, os.stat(spy).st_mode | stat.S_IEXEC)
    root = tmp_path / "repo"
    root.mkdir(exist_ok=True)
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), PATH=f"{folder.as_posix()}{os.pathsep}{os.environ['PATH']}")
    env.pop("CREW_PYTHON", None)
    return env, log


def _wrapper(tmp_path, data, sleep=0, timeout=60):
    env, log = _spy_env(tmp_path, sleep)
    done = subprocess.run([BASH, WRAPPER], input=data, capture_output=True, env=env, timeout=timeout, check=False)
    return done.returncode, done.stderr.decode("utf-8", "replace"), log.exists() and log.read_text().strip() != ""


@needs_bash
@pytest.mark.parametrize("name", sorted(GENUINE))
def test_the_wrapper_never_starts_python_for_a_notification(name, tmp_path):
    code, err, started = _wrapper(tmp_path, payload(GENUINE[name]))

    assert (code, err, started) == (0, "", False)


@needs_bash
@pytest.mark.parametrize("text", ["approve T-1", "Approve T-1", "please approve T-1", "  approve T-1",
                                  "\napprove T-1", "/crew:approve T-1", "/crew:confirm-config cc-0123abcd",
                                  "/crew:allow-run ar-0123456789ab", " approve T-1"])
def test_the_wrapper_still_starts_python_for_what_the_hook_acts_on(text, tmp_path):
    _, _, started = _wrapper(tmp_path, payload(text))

    assert started is True


def payload_raw(text):
    """The same payload with the characters as raw UTF-8 (not `\\uXXXX`), the way a harness may write it."""
    return json.dumps({"session_id": "s-1", "cwd": "/nowhere", "hook_event_name": "UserPromptSubmit",
                       "prompt": text, "prompt_id": "p-1"}, ensure_ascii=False).encode("utf-8")


@needs_bash
@pytest.mark.parametrize("ensure_ascii", [True, False], ids=["escaped", "raw-utf8"])
@pytest.mark.parametrize("text", CORPUS, ids=range(len(CORPUS)))
def test_the_wrapper_asks_python_whenever_the_dispatchers_prefilter_does(text, ensure_ascii, tmp_path):
    """The shell test is a superset of the python one: it may start python for more, never for less.
    Held for both ways of writing the JSON: `\\u00a0` escapes and the raw UTF-8 bytes."""
    data = payload(text) if ensure_ascii else payload_raw(text)
    if crew_hook._approval_wanted(data):  # pylint: disable=protected-access
        _, _, started = _wrapper(tmp_path, data)
        assert started is True


@needs_bash
@pytest.mark.parametrize("ensure_ascii", [True, False])
def test_the_wrapper_reads_a_payload_however_the_json_was_written(ensure_ascii, tmp_path):
    data = json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "\napprove T-1"},
                      ensure_ascii=ensure_ascii, indent=2).encode("utf-8")

    _, _, started = _wrapper(tmp_path, data)

    assert started is True


@needs_bash
def test_simulated_load_a_notification_is_delivered_intact_while_a_process_start_would_take_minutes(tmp_path):
    """Under load every python start costs 8-15 s. Here it costs 120 s, and the call has 60: a
    notification (the word `approve` in its summary) must never wait for it."""
    code, err, started = _wrapper(tmp_path, payload(NOTE), sleep=120, timeout=60)

    assert (code, err, started) == (0, "", False)
