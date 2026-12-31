#!/usr/bin/env python3
"""The one Python entry behind vault-hook.sh (CLDDEV-360).

    python3 -I -X utf8 vault_hook.py session-start|post-tool-use|session-end|pre-compact

Answers with exit codes of its own, because the ordinary ones prove nothing: a
Windows Store stub can exit 0 without running this file, and Python exits 2 when
it cannot open it. 90 is "finished, nothing to block", 91 is "finished, the
guard found a violation". Anything else means the hook did not run to its end,
and vault-hook.sh never blocks on that.

92 is "not a Python this plugin supports". It is given before the hook input is
read, so the next Python still gets that input. Nothing above that check may use
syntax an old Python 3 cannot parse, so there are no f-strings in this file.
"""
# pylint: disable=consider-using-f-string
import json
import os
import sys
import traceback

DONE, VIOLATION, UNSUPPORTED = 90, 91, 92

# The launcher passes an absolute path. -I keeps the script's folder and the
# user's project off sys.path, so the folder is added here.
sys.path.insert(0, os.path.dirname(__file__) or os.curdir)


def post_tool_use():
    import vault_guard  # pylint: disable=import-outside-toplevel
    return VIOLATION if vault_guard.run() == 2 else DONE


def session_start():
    import bridge_status  # pylint: disable=import-outside-toplevel
    bridge_status.run()
    return DONE


def session_end():
    import vault_capture  # pylint: disable=import-outside-toplevel
    vault_capture.main("session-end")
    return DONE


def pre_compact():
    import vault_capture  # pylint: disable=import-outside-toplevel
    vault_capture.main("pre-compact")
    return DONE


# event: (what runs it, what did not happen when that fails)
EVENTS = {
    "session-start": (session_start, "bridge status did not run"),
    "post-tool-use": (post_tool_use,
                      "this write was NOT checked against the vault contract"),
    "session-end": (session_end, "this session was not captured"),
    "pre-compact": (pre_compact, "this session was not captured"),
}


def main(argv):
    if sys.version_info < (3, 8) or sys.implementation.name not in ("cpython", "pypy"):
        return UNSUPPORTED
    event = argv[1] if len(argv) > 1 else ""
    if event not in EVENTS:
        sys.stderr.write("obsidian-vault vault_hook.py: unknown event %r - nothing ran\n" % event)
        return DONE
    action, missed = EVENTS[event]
    try:
        status = action()
        sys.stdout.flush()
        return status
    except (Exception, SystemExit) as exc:  # pylint: disable=broad-exception-caught
        traceback.print_exc()
        message = "obsidian-vault vault_hook.py: %s (%s: %s)." % (missed, type(exc).__name__, exc)
        sys.stderr.write(message + "\n")
        if event == "post-tool-use":
            # The error stream of a hook that exits 0 reaches nobody.
            print(json.dumps({"systemMessage": message}), flush=True)
        return DONE


if __name__ == "__main__":
    sys.exit(main(sys.argv))
