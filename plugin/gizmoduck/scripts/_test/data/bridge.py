"""Test only: run one method of bootstrap.py for bridge.sh or bridge.ps1.

    bridge.py bash|powershell METHOD [ARGUMENT...]

An argument naming an install_* or probe_* method is passed as that method. What the caller
reads back goes to the file $BRIDGE_STATE.
"""
import contextlib
import importlib.util
import io
import json
import os
import shlex
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
SPEC = importlib.util.spec_from_file_location("bootstrap", os.path.join(ROOT, "bootstrap.py"))
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)

TEXTS = ("bin_dir", "opt_dir", "apt_lists_dir", "stage_dir", "zap_root", "tool_home")
FLAGS = ("user_mode", "dry_run")
LISTS = ("priv", "failed", "skipped")


def call(target, method, args):
    """(exit status, returned text, whether it ended the run, the failure's message)."""
    args = [getattr(target, arg) if arg.startswith(("install_", "probe_")) else arg
            for arg in args]
    try:
        value = getattr(target, method)(*args)
    except bootstrap.Failure as error:
        return error.status, "", False, str(error)
    except SystemExit as stop:
        return stop.code, "", True, ""
    if isinstance(value, bool):
        return int(not value), str(value), False, ""
    if isinstance(value, int):
        return value, "", False, ""
    return 0, value or "", False, ""


def bash(method, args):
    given = {name: os.environ.pop("BRIDGE_IN_" + name.upper())
             for name in TEXTS + FLAGS + LISTS}
    # The notice about ignored overrides belongs to the start, not to every call.
    with contextlib.redirect_stderr(io.StringIO() if method else sys.stderr):
        target = bootstrap.Posix()
    status, text, ended = 0, "", False
    if method:
        for name in TEXTS:
            setattr(target, name, given[name])
        for name in FLAGS:
            setattr(target, name, given[name] == "1")
        for name in LISTS:
            setattr(target, name, [part for part in given[name].split("\n") if part])
        status, text, ended, _ = call(target, method, args)
        if text:
            print(text, flush=True)
    lines = [f"{name.upper()}={shlex.quote(getattr(target, name))}" for name in TEXTS]
    lines += [f"{name.upper()}={int(getattr(target, name))}" for name in FLAGS]
    lines += [f"{name.upper()}=({' '.join(map(shlex.quote, getattr(target, name)))})"
              for name in LISTS]
    lines.append("BRIDGE_EXIT=" + ("1" if ended else ""))
    return status, "\n".join(lines) + "\n"


def powershell(method, args):
    def fetch(url, path=None, timeout=0):
        del path, timeout
        with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as log:
            log.write(f"irm {url}\n")
        if os.environ["STUB_CURL_MODE"] == "ok":
            return json.dumps({"tag_name": "v9.9.9"})
        raise OSError("HTTP Error 403: Forbidden")

    bootstrap.fetch = fetch
    os.environ.setdefault("LOCALAPPDATA", os.environ["HOME"])
    target = bootstrap.Windows()
    target.tools = os.environ.get("BRIDGE_TOOLS") or target.tools
    status, text, _, message = call(target, method, args)
    return int(bool(message)) if text else status, json.dumps(
        {"value": text, "error": message, "path": os.environ["PATH"]})


if __name__ == "__main__":
    code, state = {"bash": bash, "powershell": powershell}[sys.argv[1]](sys.argv[2], sys.argv[3:])
    with open(os.environ["BRIDGE_STATE"], "w", encoding="utf-8", newline="\n") as handle:
        handle.write(state)
    sys.exit(code)
