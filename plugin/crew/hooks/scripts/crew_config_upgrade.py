"""Once per version and layer, after platform-sync's SessionStart claim."""
import contextlib
import datetime
import json
import os
from pathlib import Path
import re
import stat
import time

import crew_config
import crew_config_doctor as doctor
import crew_config_fix as fix
import crew_migrate

_MARKER = "config-doctor-version"
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_MANUAL = "run crew_config_doctor.py --apply by hand (the switch may then need confirming)"


def _seen(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError("invalid marker file")
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8", errors="strict"))
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ValueError("invalid marker")
    return version


def _save(path, version, status):
    record = {"version": version, "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "status": status}
    crew_migrate.atomic_write(str(path), (json.dumps(record) + "\n").encode("ascii"), 0o600)


@contextlib.contextmanager
def _claim(marker):
    lock = marker.with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = lock.open("xb")
    except FileExistsError as exc:
        existing = lock.lstat()
        if not stat.S_ISREG(existing.st_mode):
            raise ValueError("invalid lock file") from exc
        if time.time() - existing.st_mtime <= 120:
            yield False
            return
        lock.unlink()
        try:
            handle = lock.open("xb")
        except FileExistsError:
            yield False
            return
    with handle:
        identity = os.fstat(handle.fileno())
    try:
        yield True
    finally:
        with contextlib.suppress(OSError):
            if os.path.samestat(identity, lock.lstat()):
                lock.unlink()


def _summary(item):
    status = item["status"]
    layer = item["layer"]
    parts = []
    if status in fix.COULD_NOT:
        parts.append("could not check, will retry next session"
                     + (": " + item["why"] if status == fix.BUSY else ""))
    elif status == fix.WROTE:
        keys = ", ".join(item["removed"])
        parts.append(f"fixed: {len(item['removed'])} removed ({keys}) backup {item['backup']}")
        if not item["reportFile"]:
            parts.append("could not save backup report")
    elif status in fix.SKIPPED:
        parts.append("skipped: " + item["why"])
    else:
        parts.append(status)
    held = set(item.get("held", []))
    if held:
        parts.append("held: " + ", ".join(sorted(held)))
    reported = {key for group in ("needsOwner", "protectedKept", "otherKept", "keptUnknown")
                for key in item[group]}
    if reported:
        parts.append("reported: " + ", ".join(sorted(reported)))
    if layer == "machine" and status in (*fix.COULD_NOT, fix.HELD):
        parts.append(_MANUAL)
    return doctor._shown(layer + ": " + " | ".join(parts))  # pylint: disable=protected-access


def _check(root):
    repo = Path(root) / ".crew"
    if not repo.is_dir():
        return []
    version = doctor.diagnose(None, None)["crew"]
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        return ["crew config check: could not tell the crew version"]
    machine = Path(crew_config.GLOBAL_CONFIG_PATH).parent
    if (repo.resolve() == machine.resolve() or repo.is_symlink()
            or getattr(os.path, "isjunction", lambda _: False)(repo)):
        raise ValueError("ambiguous marker directory")
    markers = {"repo": repo / _MARKER, "machine": machine / _MARKER}
    with contextlib.ExitStack() as stack:
        due = {}
        for layer, path in markers.items():
            if _seen(path) == version:
                continue
            if not stack.enter_context(_claim(path)):
                return []
            old = _seen(path)
            if old != version:
                due[layer] = old or "unseen"
        if not due:
            return []
        report = fix.run(root, apply=True, auto=True, layers_due=tuple(due),
                         expected_version=version)
        previous = ", ".join(dict.fromkeys(due.values()))
        lines = [f"crew {previous} -> {version}: config check"]
        for item in report["layers"]:
            line = _summary(item)
            if item["status"] not in fix.COULD_NOT:
                try:
                    _save(markers[item["layer"]], version, item["status"])
                except Exception:  # pylint: disable=broad-except
                    line += " | marker not saved, will be shown again"
            lines.append(line)
        return lines


def on_session_start(root):
    """Keep failures local to the notice. Exception messages can contain values."""
    try:
        return _check(root)
    except Exception as exc:  # pylint: disable=broad-except
        return [f"crew config check: could not run ({type(exc).__name__}) - "
                f"will retry next session. {_MANUAL}"]
