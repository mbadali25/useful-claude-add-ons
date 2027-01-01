"""The file-tool half of the scope guard's trust rule: Write, Edit, MultiEdit and NotebookEdit (CLDDEV-419).

`refusal` answers for one call of a file tool. `scope_guard.trust_refusal` asks it before the scope mode is
read, and passes its own `globals()` as `guard`, as it does for `scope_moves`.

A file is compared by its name and by its identity (device and file number), so a second name of a protected
file is judged as that file is. An ordinary file has one name and costs one `stat`. A target the system cannot
`stat` is refused, unless nothing is there. Where a file system gives no identity, the name decides.
"""
import errno
import os
import re

import role_write_guard
import scope_data
import verify_trust

_EDITORS = ("Write", "Edit", "MultiEdit")
_STORE = "it writes the verify trust store, which only a person at a terminal may change"
_RECORD = "it writes an approval record of the verify gate, which only crew's own commands may change"
_LINKED = ("the file is a second name of a protected file (the machine config, the verify trust store, an approval "
           "record or a settings file), so writing it changes that file; edit a separate copy instead")
_UNCHECKED = "its path could not be checked against the verify gate's trust files"
_NOTHING_THERE = (FileNotFoundError, NotADirectoryError)
_INVALID_NAME = 123  # Windows: no file can have this name
_stat = os.stat
_listed = os.listdir


def machine_edit_changes(tool, payload, path, settings=False):
    """Replay literal edits. Unknown before/after or ambiguous matches refuse."""
    try:
        raw = verify_trust.read_regular(path)
    except FileNotFoundError:
        raw = b"{}"
    except (verify_trust.TrustError, OSError):
        return True
    try:
        text = raw.decode("utf-8", "strict")
        before = verify_trust.parse_machine_config(text)
        if tool == "Write":
            text = payload.get("content")
        else:
            edits = [payload] if tool == "Edit" else payload.get("edits")
            if not isinstance(edits, list) or not edits:
                return True
            for edit in edits:
                if not isinstance(edit, dict) or (tool == "MultiEdit" and edit.get("file_path")):
                    return True
                old, new = edit.get("old_string"), edit.get("new_string")
                if not isinstance(old, str) or not old or not isinstance(new, str):
                    return True
                if old not in text or (text.count(old) != 1 and edit.get("replace_all") is not True):
                    return True
                text = text.replace(old, new)
        if not isinstance(text, str):
            return True
        after = verify_trust.parse_machine_config(text)
        if settings:
            env = after.get("env", {})
            return not isinstance(env, dict) or any(key.upper() in scope_data.TRUST_ENV for key in env)
        return "verifyTrust" in before or "verifyTrust" in after or "autoOwners" in after
    except (ValueError, RecursionError):
        return True


def _store_path():
    try:
        return os.path.abspath(verify_trust.store_path())
    except verify_trust.TrustError:
        # A store location a repo can author (relative, from settings env) is
        # UNKNOWN to the trust check; the guard still refuses the store's names.
        return None


def _names_store(path, store, guard):
    name = os.path.basename(path)
    return (name.lower() in (guard["TRUST_STORE_NAME"], guard["TRUST_STORE_NAME"] + ".lock")
            or guard["_short_store"](name)
            or bool(store) and os.path.normcase(path) in (os.path.normcase(store), os.path.normcase(store) + ".lock"))


def _named_config(tool, payload, candidate, guard):
    """Why an edit of the machine config or a settings file, by its own name, is refused, or None."""
    resolved = os.path.realpath(candidate)
    names = [os.path.normpath(p).replace("\\", "/").lower() for p in (candidate, resolved)]
    if (any(re.search(r"(?:^|/)\.claude/settings[^/]*\.json$", p) for p in names)
            and machine_edit_changes(tool, payload, candidate, settings=True)):
        return guard["_SETTINGS_REFUSAL"]
    if ((any(p.endswith("/crew/config.json") for p in names)
         or os.path.normcase(resolved) == guard["_resolved_machine_config"]())
            and machine_edit_changes(tool, payload, candidate)):
        return guard["_AUTO_REFUSAL"]
    return None


def same_file(one, other):
    """`os.path.samestat`, where a file number of 0 means the file system gave none: then the device decides."""
    return one.st_dev == other.st_dev and (one.st_ino == other.st_ino or 0 in (one.st_ino, other.st_ino))


def _record_folder():
    try:
        return verify_trust.record_dir()
    except verify_trust.TrustError:
        return None


def _names_record(path, folder):
    """True when `path` is directly inside the records folder, there or not."""
    parent = os.path.dirname(path)
    if parent.casefold() in (os.path.abspath(folder).casefold(), os.path.realpath(folder).casefold()):
        return True
    try:
        one = _stat(parent)
        return one.st_ino != 0 and os.path.samestat(one, _stat(folder))
    except OSError:
        return False  # one of the two is not there, and the names differ


def _settings_files(cwd, config):
    """(path, whether it must be readable) of each settings file whose variables reach the verify gate."""
    folders = [os.path.join(os.path.abspath(cwd), ".claude")]
    if config:
        folders.append(os.path.dirname(os.path.dirname(config)))
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        folders.append(os.path.join(cwd, os.environ["CLAUDE_CONFIG_DIR"]))
    found = [(folder, True) for folder in folders]
    above = os.path.abspath(cwd)
    while os.path.dirname(above) != above:
        above = os.path.dirname(above)
        found.append((os.path.join(above, ".claude"), False))
    return [(os.path.join(folder, name), needed) for folder, needed in found
            for name in ("settings.json", "settings.local.json")]


def _protected(tool, cwd, store, records):
    """(path, whether it must be readable, how an edit is judged) of each protected file. The last is None where
    every write is refused, else the `settings` argument of `machine_edit_changes`."""
    found = [(store, True, None)] if store else []
    if records:
        try:
            found += [(os.path.join(records, name), True, None) for name in _listed(records)]
        except _NOTHING_THERE:
            pass
    if tool in _EDITORS:
        config = verify_trust.optional_machine_config_path()
        if config:
            found.append((config, True, False))
        found += [(path, needed, True) for path, needed in _settings_files(cwd, config)]
    return found


def _linked(data, candidate, store, records):
    """Why a write of `candidate` is refused for the file it is, whatever its name, or None."""
    tool = data.get("tool_name")
    try:
        target = _stat(candidate)
    except _NOTHING_THERE:
        return None
    except OSError as exc:
        no_such_name = getattr(exc, "winerror", None) == _INVALID_NAME or exc.errno == errno.ENAMETOOLONG
        return None if no_such_name else _UNCHECKED
    if target.st_nlink < 2:
        return None
    try:
        protected = _protected(tool, data.get("cwd") or os.getcwd(), store, records)
    except OSError:
        return _UNCHECKED
    for path, needed, settings in protected:
        try:
            same = same_file(target, _stat(path))
        except _NOTHING_THERE:
            continue
        except OSError:
            if needed:
                return _UNCHECKED
            continue
        if same and (settings is None or machine_edit_changes(tool, data.get("tool_input"), candidate, settings)):
            return _LINKED
    return None


def refusal(data, guard):
    """Why this file-tool call is refused for the verify trust files, or None."""
    tool, payload = data.get("tool_name"), data.get("tool_input")
    store, records = _store_path(), _record_folder()
    for target in guard["targets"](data):
        absolute = os.path.abspath(target)
        real = role_write_guard._resolve_real_target(absolute)  # pylint: disable=protected-access
        candidate = os.path.join(data.get("cwd") or os.getcwd(), target)
        if tool in _EDITORS:
            reason = _named_config(tool, payload, candidate, guard)
            if reason:
                return reason
        paths = dict.fromkeys((absolute, real, os.path.abspath(candidate), os.path.realpath(candidate)))
        if any(_names_store(path, store, guard) for path in paths):
            return _STORE
        if records and any(_names_record(path, records) for path in paths):
            return _RECORD
        reason = _linked(data, candidate, store, records)
        if reason:
            return reason
    return None
