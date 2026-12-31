"""scope_files: the scope guard compares files by identity, not by name alone (CLDDEV-419).

Every file lives under a throwaway home that also stands in for the account home, so nothing here reads or
writes this machine's own files. The guard only judges the calls; no file tool runs.
"""
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_files
import scope_guard

TRUST_TEXT = json.dumps({"verifyTrust": {"autoOwners": ["someone"]}})
LINKED = "second name"
UNCHECKED = "could not be checked"
STORE = "verify trust store"
RECORD = "approval record"
OWNER = "verifyTrust.autoOwners"
SETTINGS = "redirects verify trust"


def env_text(name):
    return json.dumps({"env": {name: "x"}})


class Place:
    """A home with every protected file, and a work folder with one more name for each."""

    def __init__(self, root):
        self.home = root / "home"
        self.crew = self.home / ".claude" / "crew"
        self.records = self.crew / "trust-seals"
        self.work = self.home / "work" / "project"
        (self.work / "deep").mkdir(parents=True)
        (self.work / ".claude").mkdir()
        self.records.mkdir(parents=True)
        self.files = {
            "config": self.crew / "config.json", "store": self.crew / "verify-trust.json",
            "record": self.records / "auto.json", "user": self.home / ".claude" / "settings.json",
            "local": self.home / ".claude" / "settings.local.json",
            "project": self.work / ".claude" / "settings.json"}
        for path in self.files.values():
            path.write_bytes(b'{"other": {}}')

    def link(self, name, source=None):
        path = self.work / f"{name}.md"
        os.link(source or self.files[name], path)
        return path

    def ask(self, tool, path, cwd=None, **payload):
        key = "notebook_path" if tool == "NotebookEdit" else "file_path"
        return scope_guard.trust_refusal({"tool_name": tool, "cwd": str(cwd or self.work),
                                          "tool_input": {key: str(path), **payload}}) or ""

    def write(self, path, content, cwd=None):
        return self.ask("Write", path, cwd, content=content)


@pytest.fixture(name="place")
def _place(tmp_path, monkeypatch):
    made = Place(tmp_path)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(made.home))
    for name in ("CLAUDE_CONFIG_DIR", "CREW_VERIFY_TRUST_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "_account_home", lambda: str(made.home))
    return made


@pytest.fixture(name="failing_stat")
def _failing_stat(monkeypatch):
    """`fail(path, error)`: `os.stat` of that one path, as scope_files sees it, raises `error`."""
    real, failures = os.stat, {}

    def stat(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)):
            error = failures.get(os.path.normcase(os.path.abspath(path)))
            if error:
                raise error
        return real(path, *args, **kwargs)

    monkeypatch.setattr(scope_files, "_stat", stat)
    return lambda path, error: failures.__setitem__(os.path.normcase(os.path.abspath(path)), error)


def edits(old, new):
    one = {"old_string": old, "new_string": new}
    return [("Edit", one), ("MultiEdit", {"edits": [one]})]


def test_the_fixture_is_real(place):
    """A control: what is written through the other name is what the protected file then holds."""
    place.link("config").write_bytes(b"changed")
    assert place.files["config"].read_bytes() == b"changed"


# --- the machine config ----------------------------------------------------------------------------------------

def test_a_write_of_the_setting_is_refused(place):
    path = place.link("config")
    assert LINKED in place.write(path, TRUST_TEXT)
    assert LINKED in place.write(path.name, TRUST_TEXT)
    assert LINKED in place.write("../config.md", TRUST_TEXT, cwd=place.work / "deep")


@pytest.mark.parametrize("tool,payload", edits('"other"', '"verifyTrust"'))
def test_an_edit_that_adds_the_setting_is_refused(place, tool, payload):
    assert LINKED in place.ask(tool, place.link("config"), **payload)


@pytest.mark.parametrize("tool,payload", edits('"other"', '"another"'))
def test_an_edit_that_leaves_the_setting_alone_is_allowed(place, tool, payload):
    path = place.link("config")
    assert place.ask(tool, path, **payload) == ""
    assert place.ask(tool, place.files["config"], **payload) == ""


def test_other_valid_json_is_allowed_and_a_plain_note_is_not(place):
    path = place.link("config")
    assert place.write(path, '{"theme": "dark"}') == ""
    assert LINKED in place.write(path, "# a note\n")


@pytest.mark.parametrize("tool,payload", edits('"other"', '"another"'))
def test_any_edit_is_refused_while_the_setting_is_there(place, tool, payload):
    place.files["config"].write_text('{"other": {}, "verifyTrust": {}}', encoding="utf-8")
    assert LINKED in place.ask(tool, place.link("config"), **payload)
    assert OWNER in place.ask(tool, place.files["config"], **payload)


# --- the store and the records ---------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["store", "record"])
@pytest.mark.parametrize("tool", scope_guard.TOOLS)
def test_a_second_name_of_the_store_or_a_record_is_refused(place, name, tool):
    path = place.link(name)
    assert LINKED in place.ask(tool, path, content="{}")
    assert LINKED in place.ask(tool, path.name, content="{}")


@pytest.mark.parametrize("tool", scope_guard.TOOLS)
def test_a_record_is_refused_by_name(place, tool):
    assert RECORD in place.ask(tool, place.files["record"], content="{}")
    assert RECORD in place.ask(tool, place.records / "store-0.json", content="{}")
    assert RECORD in place.ask(tool, "trust-seals/new.json", cwd=place.crew, content="{}")
    assert RECORD in place.ask(tool, place.crew / "TRUST-SEALS" / "new.json", content="{}")


def test_a_record_is_refused_before_its_folder_exists(place):
    place.files["record"].unlink()
    place.records.rmdir()
    assert RECORD in place.write(place.records / "auto.json", "{}")


def test_a_note_named_like_the_records_is_allowed(place):
    assert place.write(place.work / "trust-seals.md", "a note") == ""
    assert place.write(place.work / "trust-seals" / "note.md", "a note") == ""


def test_the_store_is_refused_by_a_relative_name(place, monkeypatch):
    other = place.work / "kept.json"
    monkeypatch.setenv("CREW_VERIFY_TRUST_FILE", str(other))
    assert STORE in place.ask("NotebookEdit", "kept.json")
    assert STORE in place.write("../kept.json", "{}", cwd=place.work / "deep")
    assert place.write("kept.json", "{}", cwd=place.work / "deep") == ""


# --- settings files --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["user", "local", "project"])
@pytest.mark.parametrize("variable", ["CLAUDE_CONFIG_DIR", "HOME"])
def test_settings_that_move_the_trust_files_are_refused(place, name, variable):
    path = place.link(name)
    assert LINKED in place.write(path, env_text(variable))
    assert LINKED in place.write(path.name, env_text(variable))
    assert SETTINGS in place.write(place.files[name], env_text(variable))
    assert place.write(path, env_text("COLOR")) == ""


def test_settings_of_a_folder_above_the_call_are_compared(place):
    path = place.link("project")
    assert LINKED in place.write(path, env_text("HOME"), cwd=place.work / "deep")


def test_settings_under_the_configured_folder_are_compared(place, monkeypatch):
    folder = place.home / "elsewhere"
    folder.mkdir()
    (folder / "settings.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    path = place.link("moved", folder / "settings.json")
    assert LINKED in place.write(path, env_text("HOME"))
    assert place.write(path, env_text("COLOR")) == ""


def test_an_edit_over_windows_line_endings_is_judged_as_by_name(place):
    """Known: the edit's text has other line endings than the file, so what it changes is not known."""
    place.files["user"].write_bytes(b'{\r\n"a": 1,\r\n"b": 2\r\n}')
    path = place.link("user")
    payload = {"old_string": '"a": 1,\n"b": 2', "new_string": '"a": 2,\n"b": 2'}
    assert LINKED in place.ask("Edit", path, **payload)
    assert SETTINGS in place.ask("Edit", place.files["user"], **payload)
    assert place.ask("Edit", path, old_string='"a": 1', new_string='"a": 2') == ""


# --- ordinary files, and what cannot be told ------------------------------------------------------------------

@pytest.mark.parametrize("text", [TRUST_TEXT, env_text("HOME"), "a note"])
def test_ordinary_files_are_allowed(place, text):
    note = place.work / "note.md"
    note.write_bytes(b"x")
    assert place.write(note, text) == ""
    os.link(note, place.work / "twin.md")
    assert place.write(place.work / "twin.md", text) == ""
    assert place.write(place.work / "new.md", text) == ""
    assert place.write(place.work / "no" / "such" / "folder.md", text) == ""
    assert place.write(note / "below-a-file.md", text) == ""


def test_missing_protected_files_are_skipped(place):
    place.write(place.work / "a.md", "x")
    for path in place.files.values():
        path.unlink()
    place.records.rmdir()
    (place.work / ".claude").rmdir()
    (place.work / ".claude").write_bytes(b"a file, not a folder")
    note = place.work / "note.md"
    note.write_bytes(b"x")
    assert place.write(place.link("twin", note), "a note") == ""


@pytest.mark.parametrize("name", ["a?b.md", "n" * 300 + ".md"])
def test_a_name_the_system_cannot_hold_is_allowed(place, name):
    assert place.write(place.work / name, "a note") == ""


@pytest.mark.parametrize("tool", scope_guard.TOOLS)
def test_a_target_that_cannot_be_read_is_refused(place, failing_stat, tool):
    note = place.work / "note.md"
    note.write_bytes(b"x")
    failing_stat(note, PermissionError(13, "denied"))
    said = place.ask(tool, note, content="a note")
    assert UNCHECKED in said and LINKED not in said


@pytest.mark.parametrize("name", ["config", "store", "record", "user", "project"])
def test_a_protected_file_that_cannot_be_read_refuses_only_linked_targets(place, failing_stat, name):
    note = place.work / "note.md"
    note.write_bytes(b"x")
    failing_stat(place.files[name], PermissionError(13, "denied"))
    assert place.write(note, "a note") == ""
    assert UNCHECKED in place.write(place.link("twin", note), "a note")


def test_unreadable_settings_of_a_folder_above_do_not_refuse_a_linked_file(place, failing_stat):
    note = place.work / "note.md"
    note.write_bytes(b"x")
    failing_stat(place.files["project"], PermissionError(13, "denied"))
    assert place.write(place.link("twin", note), "a note", cwd=place.work / "deep") == ""


def test_a_records_folder_that_cannot_be_listed_refuses_only_linked_targets(place, monkeypatch):
    note = place.work / "note.md"
    note.write_bytes(b"x")

    def denied(_path):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(scope_files, "_listed", denied)
    assert place.write(note, "a note") == ""
    assert UNCHECKED in place.write(place.link("twin", note), "a note")


def test_a_file_number_of_zero_matches_on_the_same_device():
    def info(number, device):
        return os.stat_result((0o100644, number, device, 2, 0, 0, 0, 0, 0, 0))

    assert scope_files.same_file(info(0, 1), info(5, 1))
    assert scope_files.same_file(info(5, 1), info(0, 1))
    assert scope_files.same_file(info(5, 1), info(5, 1))
    assert not scope_files.same_file(info(0, 1), info(5, 2))
    assert not scope_files.same_file(info(4, 1), info(5, 1))


def test_without_an_account_home_the_store_and_project_settings_are_still_compared(place, monkeypatch):
    def missing():
        raise scope_guard.verify_trust.TrustError("no account")

    monkeypatch.setattr(scope_guard.verify_trust, "_account_home", missing)
    assert LINKED in place.write(place.link("store"), "{}")
    assert LINKED in place.write(place.link("project"), env_text("HOME"))
    assert place.write(place.link("config"), '{"theme": "dark"}') == ""


def test_a_symbolic_link_is_followed(place):
    first = place.link("store")
    path = place.work / "soft.md"
    try:
        path.symlink_to(first)
    except OSError:
        pytest.skip("this account may not make symbolic links")
    assert LINKED in place.write(path, "{}")


def test_a_check_that_fails_refuses_the_call(place, monkeypatch, capsys):
    def broken(*_args):
        raise RuntimeError("broken")

    monkeypatch.setattr(scope_files, "refusal", broken)
    data = {"tool_name": "Write", "cwd": str(place.work),
            "tool_input": {"file_path": str(place.work / "note.md"), "content": "x"}}
    assert scope_guard.decide(data) == 2
    assert "could not judge it (RuntimeError)" in " ".join(capsys.readouterr().err.split())


@pytest.mark.parametrize("name", ["store", "config", "record", "project"])
def test_the_whole_decision_refuses_a_second_name(place, capsys, name):
    linked, plain = place.link(name), place.work / "plain.md"
    plain.write_bytes(b"x")

    def decided(path):
        code = scope_guard.decide({"tool_name": "Write", "cwd": str(place.work),
                                   "tool_input": {"file_path": path.name, "content": "a note"}})
        return code, " ".join(capsys.readouterr().err.split())

    code, said = decided(linked)
    assert (code, LINKED in said) == (2, True)
    assert LINKED not in decided(plain)[1]


def test_a_folder_without_a_file_number_is_not_the_records_folder(place, monkeypatch):
    real = os.stat

    def numberless(path):
        found = list(real(path))
        found[1] = 0
        return os.stat_result(found)

    monkeypatch.setattr(scope_files, "_stat", numberless)
    assert place.write(place.work / "note.md", "a note") == ""


# --- a relative copy, from inside the folder or beside it -----------------------------------------------------

_NAMES = ("config.json", "./config.json", "CONFIG.JSON", "conf*")
_BASH = ("cp a.md {}", "mv a.md {}", "install a.md {}", "rsync a.md {}", "ln -f a.md {}", "cat a.md > {}",
         "dd if=a.md of={}")
_POWERSHELL = ("Copy-Item a.md config.json", "copy a.md config.json", "cpi a.md config.json",
               "Move-Item a.md config.json", "Rename-Item a.md config.json", "Set-Content config.json x",
               '[IO.File]::Copy("a.md", "config.json", $true)')


def shell(command, cwd, tool="Bash"):
    return scope_guard.trust_refusal(
        {"tool_name": tool, "cwd": str(cwd), "tool_input": {"command": command}}) or ""


@pytest.mark.parametrize("name", _NAMES)
@pytest.mark.parametrize("command", _BASH)
def test_a_relative_bash_write_of_the_config_is_refused(place, command, name):
    assert OWNER in shell(command.format(name), place.crew)


@pytest.mark.parametrize("command", _POWERSHELL)
def test_a_relative_powershell_write_of_the_config_is_refused(place, command):
    assert OWNER in shell(command, place.crew, "PowerShell")


def test_a_bash_write_from_beside_the_folder_is_refused(place):
    assert OWNER in shell("cp a.md crew/config.json", place.home / ".claude")
    assert OWNER in shell("cd ~/.claude/crew && cp notes.md config.json", place.work)
    assert OWNER in shell("cp ../out/config.json .", place.crew)


def test_the_same_names_elsewhere_are_allowed(place):
    own = place.work / "crew"
    own.mkdir()
    for cwd in (place.work, own):
        for command in _BASH:
            assert shell(command.format("config.json"), cwd) == "", command
        for command in _POWERSHELL:
            assert shell(command, cwd, "PowerShell") == "", command
