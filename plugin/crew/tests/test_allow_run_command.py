"""CLDDEV-171: the `/crew:allow-run` command file and the `approvals.run.*` keys.

crew 1.3.161 shipped the hook half (`approval_hook.py`, `crew_runapproval.py`)
and deferred the command file and the key-registry rows. This suite holds the
non-harness half to the harness half, so neither can drift from the other.

- the command file exists, is registered in `crew_help.GROUPS`, is typed by the
  owner only (`disable-model-invocation`), and its `argument-hint` and body
  name the syntax the real parser takes;
- the prompt shapes the file documents are the ones `approval_hook` really
  parses (driven through `_command_args` and `crew_runapproval.valid_id`);
- the registry rows and the machine-layer defaults equal what
  `crew_runapproval.settings` falls back to, the route stays OFF by default,
  and a repo file cannot carry the keys;
- the keys are a hand edit (owner decision 2026-12-01): `/crew:config` and
  `crew_config.py --set` / `--unset` refuse them at both layers, and a value
  the owner wrote by hand never blocks a write of another key;
- no whole-file writer writes, re-arms or widens them (review 2): `--set` or
  `--unset` of the parent `approvals` is refused, `--save-profile` never
  captures them, `--rebuild` and `--restore` carry the current file's block
  over unchanged, and `crew_migrate --global` leaves it alone.
"""
import json
import os
import pathlib
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import approval_hook
import crew_backup
import crew_config
import crew_confirm_config
import crew_fixtures
import crew_gitallow
import crew_help
import crew_humanonly
import crew_keys
import crew_migrate
import crew_mode
import crew_runapproval as ra
import crew_state
import scope_guard
from scope_fixtures import SCRIPTS, make_repo, prompt

COMMAND_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "commands", "allow-run.md")
REQUEST_ID = "ar-0123456789ab"
SESSION = "sess-1"  # scope_fixtures.prompt's default session
TRUST_COMMAND = ("python3 " + os.path.join(SCRIPTS, "verify_trust.py").replace("\\", "/")
                 + " approve --root .")
ONE_ID = "it needs exactly one request id"
RERUN = "re-run it exactly as:"


def _text():
    with open(COMMAND_FILE, encoding="utf-8") as handle:
        return handle.read()


def _frontmatter():
    text = _text()
    assert text.startswith("---\n")
    head = text.split("\n---\n", 1)[0].splitlines()[1:]
    return dict(line.split(": ", 1) for line in head)


def test_the_command_file_exists_and_is_owner_typed_only():
    meta = _frontmatter()

    assert meta["disable-model-invocation"] == "true"
    assert meta["argument-hint"] == "<request_id>"
    assert meta["allowed-tools"] == "Read"
    assert meta["description"].strip()


def test_the_command_is_grouped_so_help_lists_it():
    members = [name for _group, names in crew_help.GROUPS for name in names]

    assert members.count("allow-run") == 1


def test_the_hook_command_name_is_the_files_name():
    assert ra.COMMAND == approval_hook.ALLOW_RUN_COMMAND == "crew:allow-run"
    assert f"/{ra.COMMAND} $1" in _text()


@pytest.mark.parametrize("prompt", [
    f"/crew:allow-run {REQUEST_ID}",
    f"  /crew:allow-run   {REQUEST_ID}  ",
    f"<command-name>/crew:allow-run</command-name>\n<command-args>{REQUEST_ID}</command-args>",
])
def test_the_typed_form_reaches_the_real_parser_as_one_valid_id(prompt):
    found, args = approval_hook._command_args(prompt, ra.COMMAND)  # pylint: disable=protected-access

    assert (found, args) == (True, REQUEST_ID)
    assert ra.valid_id(args)


def _store_names(kind):
    folder = pathlib.Path(os.path.expanduser("~")) / ".claude" / "crew" / "run-approvals" / kind
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def _request(root):
    """One pending request, raised the way a refused agent command raises it:
    the real `scope_guard` refusing a model-run trust command."""
    code = scope_guard.decide({"tool_name": "Bash", "cwd": str(root), "session_id": SESSION,
                               "tool_input": {"command": TRUST_COMMAND}})
    assert code == 2
    pending = _store_names("requests")
    assert len(pending) == 1, pending
    return pending[0][:-len(".json")]


@pytest.fixture(name="route_on")
def _route_on(tmp_path, monkeypatch):
    """A repo the process stands in, with the route ON in the (isolated) machine
    file, so a refusal below is the command's shape and not the route being off."""
    root = make_repo(tmp_path, mode="off")
    (root / ".crew" / "verify.json").write_text('{"rules": []}\n', encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.delenv("CREW_TEST_TRUST_ALL", raising=False)
    machine = pathlib.Path(os.path.expanduser("~")) / ".claude" / "crew" / "config.json"
    machine.parent.mkdir(parents=True, exist_ok=True)
    machine.write_text(json.dumps({"approvals": {"run": {"classes": ["verify-trust"]}}}),
                       encoding="utf-8")
    return root


@pytest.mark.parametrize("args, why", [
    ("", "no id"),
    (f"{REQUEST_ID} {REQUEST_ID}", "two ids"),
    ("ar-NOT-AN-ID", "a malformed id"),
])
def test_the_forms_the_file_says_mint_nothing_are_refused_by_the_hook(route_on, capsys,
                                                                       args, why):
    """Through `approval_hook.handle`, the hook the harness runs: exit 2, no
    receipt, and the refusal is the one-id check's own text (the store's id
    check would also refuse, so the exit code alone cannot see that check
    go)."""
    capsys.readouterr()
    code = approval_hook.handle(prompt(route_on, f"/crew:allow-run {args}".rstrip()))
    err = capsys.readouterr().err

    assert code == 2, why
    assert _store_names("receipts") == [], why
    assert "gave NO receipt" in err and ONE_ID in err, (why, err)


def test_a_bare_command_with_exactly_one_request_waiting_mints_nothing(route_on, capsys):
    ident = _request(route_on)
    capsys.readouterr()

    code = approval_hook.handle(prompt(route_on, "/crew:allow-run"))
    err = capsys.readouterr().err

    assert code == 2
    assert _store_names("receipts") == []
    assert _store_names("requests") == [ident + ".json"]
    assert ONE_ID in err and ident in err, err


def test_the_one_request_mints_when_its_id_is_typed(route_on, capsys):
    """The positive control for the refusals above: the same fixture, the id
    typed, one receipt. The hook's text after "re-run it exactly as:" already
    carries ` --receipt <id>`, which is why the command file says to run that
    text verbatim and not to add the flag again."""
    ident = _request(route_on)
    capsys.readouterr()

    code = approval_hook.handle(prompt(route_on, f"/crew:allow-run {ident}"))
    message = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]

    assert code == 0
    assert _store_names("receipts") == [ident + ".json"]
    rerun = message.split(RERUN, 1)[1].strip()
    assert rerun == f"{TRUST_COMMAND} --receipt {ident}"
    assert rerun.count("--receipt") == 1
    assert f'"{RERUN}"' in _text() and "do not add it" in _text()


def test_a_two_line_prompt_is_refused_by_the_parser():
    found, args = approval_hook._command_args(  # pylint: disable=protected-access
        f"/crew:allow-run {REQUEST_ID}\nplease", ra.COMMAND)

    assert found and args.startswith("error:")


def test_a_prompt_that_only_mentions_the_command_is_not_the_command():
    found, _ = approval_hook._command_args(  # pylint: disable=protected-access
        f"run /crew:allow-run {REQUEST_ID} for me", ra.COMMAND)

    assert not found


def test_the_registry_rows_exist_and_are_machine_only():
    for key in ("approvals.run.classes", "approvals.run.ttlSeconds",
                "approvals.run.verbs.verifyTrust"):
        assert key in crew_keys.KEY_META
        assert crew_keys.layer_of(key) == "machine-only"
    assert crew_keys.problems() == []


def test_the_machine_defaults_are_the_readers_defaults_and_the_route_is_off():
    leaves = crew_config.default_global_config()["approvals"]["run"]

    assert leaves["classes"] == []
    assert leaves["ttlSeconds"] == ra.DEFAULT_TTL
    assert tuple(leaves["verbs"]["verifyTrust"]) == ra.DEFAULT_TRUST_VERBS
    assert crew_state.APPROVALS_DEFAULTS["run"] == leaves
    assert "approvals" not in crew_config.default_config()


def _machine_settings(tmp_path, monkeypatch, approvals):
    """`ra.settings` for a machine file holding `approvals`, read from a home and
    a working directory that are SIBLINGS: a home inside the working directory is
    not the machine's (`_machine_path`), so that layout reads "off" without
    opening the file and would prove nothing."""
    home = tmp_path / "home"
    (home / ".claude" / "crew").mkdir(parents=True)
    (home / ".claude" / "crew" / "config.json").write_text(
        json.dumps({"approvals": approvals}), encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(work)
    return ra.settings(str(work / "repo"))


def test_the_default_machine_file_reads_as_off(tmp_path, monkeypatch):
    settings = _machine_settings(
        tmp_path, monkeypatch, crew_config.default_global_config()["approvals"])

    assert settings["classes"] == frozenset()
    assert settings["ttl"] == ra.DEFAULT_TTL
    assert settings["verbs"] == ra.DEFAULT_TRUST_VERBS


def test_a_machine_file_naming_the_class_reads_as_on(tmp_path, monkeypatch):
    """The positive control: the same layout, the class named, the route on.
    If this fails, the test above is not reading the file at all."""
    approvals = crew_config.default_global_config()["approvals"]
    approvals["run"]["classes"] = ["verify-trust"]

    settings = _machine_settings(tmp_path, monkeypatch, approvals)

    assert settings["classes"] == frozenset({"verify-trust"})


def test_a_repo_copy_of_the_keys_is_dropped_before_it_resolves():
    repo = {"approvals": {"run": {"classes": ["verify-trust"]}}, "route": {"enabled": True}}

    kept = crew_config._without_machine_only(repo)  # pylint: disable=protected-access

    assert "approvals" not in kept
    assert kept["route"] == {"enabled": True}


RUN_KEYS = (("approvals.run.classes", '["verify-trust"]'),
            ("approvals.run.ttlSeconds", "600"),
            ("approvals.run.verbs.verifyTrust", '["allow-owner"]'))


@pytest.fixture(name="layers")
def _layers(tmp_path):
    """`(repo root, machine file)`: a schema-current repo file and an empty
    machine file, both scratch."""
    root = crew_fixtures.make_repo(
        tmp_path, config={"schema": crew_state.SCHEMA_CURRENT}, git=False)
    machine = tmp_path / "machine-config.json"
    machine.write_text("{}\n", encoding="utf-8")
    return root, machine


@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("key, value", RUN_KEYS, ids=[k for k, _ in RUN_KEYS])
def test_set_of_a_run_key_is_refused_with_the_hand_edit_hint(layers, capsys, layer, key,
                                                              value):
    root, machine = layers
    repo_file = root / ".crew" / "config.json"
    before = (machine.read_bytes(), repo_file.read_bytes())
    argv = ["--root", str(root), "--global-path", str(machine), "--set", f"{key}={value}",
            "--apply"] + (["--repo"] if layer == "repo" else [])

    code = crew_config.main(argv)
    err = capsys.readouterr().err

    assert code == 2
    assert f"refused at the {layer} layer: {key} - " in err, err
    assert "hand edit" in err or "by hand" in err, err
    assert "~/.claude/crew/config.json" in err, err
    assert (machine.read_bytes(), repo_file.read_bytes()) == before


def test_the_refusal_does_not_list_the_run_keys_as_allowed(layers, capsys):
    root, machine = layers

    assert crew_config.main(["--root", str(root), "--global-path", str(machine),
                             "--set", "approvals.run.ttlSeconds=600"]) == 2
    allowed = capsys.readouterr().err.split("(allowed:", 1)[1]

    assert "approvals.run" not in allowed
    assert "notify.chatId" in allowed


@pytest.mark.parametrize("layer", ["machine", "repo"])
def test_a_block_write_of_approvals_is_refused_too(layers, capsys, layer):
    root, machine = layers
    argv = ["--root", str(root), "--global-path", str(machine),
            "--set", 'approvals={"run": {"classes": ["verify-trust"]}}', "--apply"]

    assert crew_config.main(argv + (["--repo"] if layer == "repo" else [])) == 2
    assert "approvals.run.classes - " in capsys.readouterr().err


def test_unset_of_a_run_key_is_refused_at_the_machine_layer(layers, capsys):
    root, machine = layers
    machine.write_text(json.dumps({"approvals": {"run": {"classes": ["verify-trust"]}}}),
                       encoding="utf-8")
    before = machine.read_bytes()

    code = crew_config.main(["--root", str(root), "--global-path", str(machine),
                             "--unset", "approvals.run.classes", "--apply"])

    assert (code, machine.read_bytes()) == (2, before)
    assert "hand edit" in capsys.readouterr().err


def test_a_hand_written_run_key_does_not_lock_the_machine_file(layers, capsys):
    """The hand edit is CONTENT the owner wrote: unlike a consent key, it is not
    a pre-existing problem that refuses every later write of another key."""
    root, machine = layers
    machine.write_text(json.dumps({"approvals": {"run": {"classes": ["verify-trust"],
                                                         "ttlSeconds": 600}}}),
                       encoding="utf-8")

    code = crew_config.main(["--root", str(root), "--global-path", str(machine),
                             "--set", 'notify.chatId="1"', "--apply"])
    capsys.readouterr()
    written = json.loads(machine.read_text(encoding="utf-8"))

    assert code == 0
    assert written["notify"]["chatId"] == "1"
    assert written["approvals"]["run"] == {"classes": ["verify-trust"], "ttlSeconds": 600}


def test_the_reader_still_reads_a_hand_written_value(tmp_path, monkeypatch):
    """Refusing the WRITE leaves the reader alone: what the owner wrote by hand
    turns the route on."""
    settings = _machine_settings(tmp_path, monkeypatch,
                                 {"run": {"classes": ["verify-trust"], "ttlSeconds": 600}})

    assert (settings["classes"], settings["ttl"]) == (frozenset({"verify-trust"}), 600)


def test_a_repo_file_value_is_still_dropped_on_read(tmp_path, monkeypatch):
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(tmp_path / "none.json"))
    root = crew_fixtures.make_repo(tmp_path, config={
        "schema": crew_state.SCHEMA_CURRENT,
        "approvals": {"run": {"classes": ["verify-trust"]}}}, git=False)

    resolved = crew_config.resolve_config(str(root))

    assert "approvals" not in resolved


# --- review 2: no whole-file writer writes, re-arms or widens the hand edit ---
# `--set` of a PARENT of the keys, `--save-profile`, `--rebuild` and `--restore`
# each could. Each case below goes red when its carry-over or refusal is
# deleted (red runs in the round-3 report).

ARMED = {"run": {"classes": ["verify-trust"], "ttlSeconds": 600,
                 "verbs": {"verifyTrust": ["approve"]}}}
WIDER = {"approvals.run.classes": ["verify-trust"],
         "approvals.run.verbs.verifyTrust": ["approve", "allow-owner"]}


def _cli(root, machine, *args):
    return crew_config.main(["--root", str(root), "--global-path", str(machine), *args])


def _machine_json(machine):
    return json.loads(machine.read_text(encoding="utf-8"))


def _write_machine(machine, approvals=None, **rest):
    body = dict(rest)
    if approvals is not None:
        body["approvals"] = approvals
    machine.write_text(json.dumps(body), encoding="utf-8")


def _profile_values(machine):
    profile = json.loads((machine.parent / "profile.json").read_text(encoding="utf-8"))
    return (profile.get("global") or {}).get("values") or {}


def _forge_profile(machine, values):
    """A profile whose global section holds `values`, as a session could write
    it (profile.json is not a guarded file)."""
    (machine.parent / "profile.json").write_text(json.dumps({
        "schema": crew_config.PROFILE_SCHEMA, "saved_at": "2026-12-01T00:00:00Z",
        "global": {"saved_at": "2026-12-01T00:00:00Z", "values": values},
        "repos": {}}), encoding="utf-8")


@pytest.mark.parametrize("layer", ["machine", "repo"])
@pytest.mark.parametrize("value", ["null", "{}", '"x"', '["x"]', "1"])
def test_set_of_the_parent_block_is_refused(layers, capsys, layer, value):
    """`approvals=<null|{}|scalar|list>` would replace or wipe the whole block."""
    root, machine = layers
    _write_machine(machine, ARMED)
    repo_file = root / ".crew" / "config.json"
    before = (machine.read_bytes(), repo_file.read_bytes())

    code = _cli(root, machine, "--set", f"approvals={value}", "--apply",
                *(["--repo"] if layer == "repo" else []))
    err = capsys.readouterr().err

    assert code == 2
    assert f"refused at the {layer} layer: approvals - " in err, err
    assert "by hand" in err or "hand edit" in err, err
    assert (machine.read_bytes(), repo_file.read_bytes()) == before


@pytest.mark.parametrize("layer", ["machine", "repo"])
def test_unset_of_the_parent_block_is_refused(layers, capsys, layer):
    root, machine = layers
    _write_machine(machine, ARMED)
    before = machine.read_bytes()

    code = _cli(root, machine, "--unset", "approvals", "--apply",
                *(["--repo"] if layer == "repo" else []))
    err = capsys.readouterr().err

    assert (code, machine.read_bytes()) == (2, before)
    assert "by hand" in err or "hand edit" in err, err


@pytest.mark.parametrize("how", [("--save-profile", "--apply"),
                                 ("--set", 'notify.chatId="1"', "--apply")],
                         ids=["save-profile", "set-refreshes-the-profile"])
def test_the_profile_never_captures_the_hand_edit(layers, capsys, how):
    root, machine = layers
    _write_machine(machine, ARMED, notify={"chatId": "0"})

    assert _cli(root, machine, *how) == 0
    capsys.readouterr()
    values = _profile_values(machine)

    assert values, "the profile captured nothing, so this case shows nothing"
    assert not [k for k in values if k == "approvals" or k.startswith("approvals.")], values


@pytest.mark.parametrize("profile", [True, False], ids=["profile", "no-profile"])
def test_rebuild_carries_the_current_block_over_unchanged(layers, capsys, profile):
    root, machine = layers
    _write_machine(machine, ARMED)
    _forge_profile(machine, {"notify.chatId": "1", **WIDER})

    code = _cli(root, machine, "--rebuild", "--global", "--apply",
                *([] if profile else ["--no-profile"]))
    capsys.readouterr()

    assert code == 0
    assert _machine_json(machine)["approvals"] == ARMED


@pytest.mark.parametrize("profile", [
    {"approvals.run.classes": ["verify-trust"]},
    {"approvals": {"run": {"classes": ["verify-trust"]}}},
    {"approvals": "x"},
    None], ids=["profile-leaf", "profile-parent", "profile-parent-scalar", "no-profile"])
def test_rebuild_does_not_re_arm_a_block_the_owner_removed(layers, capsys, profile):
    """The owner turned the route off by deleting the block by hand; a rebuild
    from a profile (captured earlier or forged) or from the template alone
    writes no `approvals` back."""
    root, machine = layers
    _write_machine(machine, None, notify={"chatId": "0"})
    if profile is not None:
        _forge_profile(machine, profile)

    code = _cli(root, machine, "--rebuild", "--global", "--apply",
                *([] if profile is not None else ["--no-profile"]))
    capsys.readouterr()

    assert code == 0
    assert "approvals" not in _machine_json(machine)


def test_rebuild_does_not_widen_the_verbs(layers, capsys):
    root, machine = layers
    _write_machine(machine, ARMED)
    _forge_profile(machine, WIDER)

    assert _cli(root, machine, "--rebuild", "--global", "--apply") == 0
    out = capsys.readouterr().out

    assert _machine_json(machine)["approvals"]["run"]["verbs"] == {"verifyTrust": ["approve"]}
    # The profile's values are skipped by name, not only overwritten by the
    # carry-over, and the owner is told which.
    assert ("ignored from the profile (a hand edit; no crew writer sets it): "
            "approvals.run.classes, approvals.run.verbs.verifyTrust") in out, out


def _stamp(machine, approvals):
    """A backup of the machine file holding `approvals` (None: no block)."""
    _write_machine(machine, approvals, notify={"chatId": "stamped"})
    return crew_backup.backup(str(machine))


@pytest.mark.parametrize("stamped, current", [
    (ARMED, None),
    ({"run": {"classes": ["verify-trust"],
              "verbs": {"verifyTrust": ["approve", "allow-owner"]}}}, ARMED),
    (None, ARMED)], ids=["re-arm", "widen", "keep-current"])
def test_restore_keeps_the_current_block_not_the_stamps(layers, capsys, stamped, current):
    root, machine = layers
    stamp = _stamp(machine, stamped)
    _write_machine(machine, current, notify={"chatId": "now"})

    code = _cli(root, machine, "--restore", stamp, "--global", "--apply")
    capsys.readouterr()
    restored = _machine_json(machine)

    assert code == 0
    assert restored["notify"]["chatId"] == "stamped"  # the restore did happen
    assert restored.get("approvals") == current


def test_restore_writes_the_stamped_bytes_when_the_block_already_matches(layers, capsys):
    root, machine = layers
    stamp = _stamp(machine, ARMED)
    stamped_bytes = machine.read_bytes()
    _write_machine(machine, ARMED, notify={"chatId": "now"})

    assert _cli(root, machine, "--restore", stamp, "--global", "--apply") == 0
    capsys.readouterr()

    assert machine.read_bytes() == stamped_bytes


@pytest.mark.parametrize("approvals", [None, ARMED], ids=["absent", "armed"])
def test_migrate_global_rewrites_the_machine_file_but_not_the_block(tmp_path, monkeypatch,
                                                                    capsys, approvals):
    """`crew_migrate --global --apply` (which runs `crew_upgrade.upgrade_global`)
    rewrites a legacy machine file and leaves `approvals` exactly as it was."""
    machine = tmp_path / "home" / ".claude" / "crew" / "config.json"
    machine.parent.mkdir(parents=True)
    _write_machine(machine, approvals, guards={crew_state.ALL_GUARD_NAMES[0]: "off"})
    monkeypatch.setattr(crew_state, "GLOBAL_CONFIG_PATH", str(machine))

    code = crew_migrate.main(["--global", "--apply"])
    capsys.readouterr()
    after = _machine_json(machine)

    assert code == 0
    assert after["guards"]["profile"] == "off"  # the rewrite did happen
    assert after.get("approvals") == approvals


# --- review 3: a file that repeats a key reads OFF; no crew writer turns it ON ---
# `crew_runapproval.settings` reads a machine file that repeats ANY key as off,
# but a last-wins parse of it still holds the block. Each writer below either
# refuses such a file or carries no block out of it.

DUP_ARMED = ('{"notify": {"chatId": "1"}, "notify": {"chatId": "1"}, '
             '"approvals": {"run": {"classes": ["verify-trust"], '
             '"verbs": {"verifyTrust": ["approve"]}}}}')
DUP_ONLY = '{"notify": {"chatId": "1"}, "notify": {"chatId": "2"}}'


def _reader_off(machine_bytes, tmp_path, monkeypatch):
    """`ra.settings` on these exact bytes, as the machine file."""
    home = tmp_path / "reader-home"
    (home / ".claude" / "crew").mkdir(parents=True, exist_ok=True)
    (home / ".claude" / "crew" / "config.json").write_bytes(machine_bytes)
    work = tmp_path / "reader-work"
    work.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(work)
    return ra.settings(str(work / "repo"))["classes"] == frozenset()


def test_the_reader_reads_a_file_that_repeats_a_key_as_off(tmp_path, monkeypatch):
    """The premise of every case below, and its positive control."""
    assert _reader_off(DUP_ARMED.encode(), tmp_path, monkeypatch)
    assert not _reader_off(json.dumps({"approvals": ARMED}).encode(), tmp_path, monkeypatch)


@pytest.mark.parametrize("profile", [True, False], ids=["profile", "no-profile"])
def test_rebuild_carries_nothing_from_a_file_that_repeats_a_key(layers, capsys, profile):
    root, machine = layers
    machine.write_text(DUP_ARMED, encoding="utf-8")
    _forge_profile(machine, {"notify.chatId": "1"})

    code = _cli(root, machine, "--rebuild", "--global", "--apply",
                *([] if profile else ["--no-profile"]))
    out = capsys.readouterr().out

    assert code == 0
    assert "approvals" not in _machine_json(machine)
    assert "approvals.run: NOT carried over: the current file repeats a key" in out, out


@pytest.mark.parametrize("stamped", [ARMED, None], ids=["stamp-armed", "stamp-without"])
def test_restore_carries_nothing_from_a_file_that_repeats_a_key(layers, capsys, stamped):
    """`stamp-armed`: the stamp's block equals the current file's last-wins
    block, which would write the stamped bytes (armed, clean) as they are.
    `stamp-without`: the current file's block would be carried into them."""
    root, machine = layers
    stamp = _stamp(machine, stamped)
    machine.write_text(DUP_ARMED, encoding="utf-8")

    code = _cli(root, machine, "--restore", stamp, "--global", "--apply")
    capsys.readouterr()
    restored = _machine_json(machine)

    assert code == 0
    assert restored["notify"]["chatId"] == "stamped"  # the restore did happen
    assert "approvals" not in restored


@pytest.mark.parametrize("text", [DUP_ARMED, DUP_ONLY], ids=["with-approvals", "without"])
def test_set_refuses_a_machine_file_that_repeats_a_key(layers, capsys, text):
    root, machine = layers
    machine.write_text(text, encoding="utf-8")
    before = machine.read_bytes()

    code = _cli(root, machine, "--set", 'notify.chatId="3"', "--apply")
    err = capsys.readouterr().err

    assert (code, machine.read_bytes()) == (2, before)
    assert "duplicate key 'notify'" in err, err
    assert "fix the duplicate by hand" in err, err


def test_the_repeated_key_refusal_holds_under_the_lock_too(layers, monkeypatch):
    """A file that gained a repeated key after the plan read it (the plan's
    snapshot stood in for here by a last-wins read) is refused by the write
    itself, on the bytes it reads under the lock."""
    _root, machine = layers
    machine.write_text(DUP_ARMED, encoding="utf-8")
    before = machine.read_bytes()

    def _last_wins(path=None):
        raw = pathlib.Path(path).read_bytes()
        return json.loads(raw), raw, crew_config.crew_config_files.digest(raw)
    monkeypatch.setattr(crew_config, "global_snapshot", _last_wins)

    with pytest.raises(crew_config.GlobalWriteRefused, match="fix the duplicate by hand"):
        crew_config.write_global_config({"notify.chatId": "3"}, str(machine))
    assert machine.read_bytes() == before


def test_migrate_global_refuses_a_file_that_repeats_a_key(tmp_path, monkeypatch, capsys):
    machine = tmp_path / "home" / ".claude" / "crew" / "config.json"
    machine.parent.mkdir(parents=True)
    guard = crew_state.ALL_GUARD_NAMES[0]
    machine.write_text(DUP_ARMED[:-1] + f', "guards": {{"{guard}": "off"}}}}', encoding="utf-8")
    before = machine.read_bytes()
    monkeypatch.setattr(crew_state, "GLOBAL_CONFIG_PATH", str(machine))

    code = crew_migrate.main(["--global", "--apply"])
    err = capsys.readouterr()

    assert code == 1
    assert machine.read_bytes() == before
    assert "duplicate key 'notify'" in err.out + err.err, err


@pytest.mark.parametrize("content", [
    {"graph": {"obsidian": {}}}, {"graph": {"obsidian": None}}, {"graph": {}},
    {"graph": "x"}, {"graph": None}, {"approvals": {}}, {"approvals": "x"}],
    ids=["obsidian-empty", "obsidian-null", "graph-empty", "graph-scalar", "graph-null",
         "approvals-empty", "approvals-scalar"])
def test_content_at_a_consent_parent_does_not_lock_the_machine_file(layers, capsys, content):
    """Only a value AT or UNDER a refused key is a pre-existing problem; an
    owner who deleted `confirmed` (the old remedy) can still write."""
    root, machine = layers
    machine.write_text(json.dumps(content), encoding="utf-8")

    code = _cli(root, machine, "--set", 'notify.chatId="1"', "--apply")
    err = capsys.readouterr().err

    assert code == 0, err
    assert _machine_json(machine)["notify"]["chatId"] == "1"


@pytest.mark.parametrize("args, key, reason", [
    (["--repo", "--unset", "context"], "context", "not a settable leaf of .crew/config.json"),
    (["--repo", "--unset", "scope"], "scope", "not a settable leaf of .crew/config.json"),
    (["--global", "--unset", "graph"], "graph", "not settable in the machine-global config"),
    (["--global", "--unset", "approvals"], "approvals", "it holds approvals.run, "),
    (["--repo", "--unset", "approvals"], "approvals", "it holds approvals.run, ")],
    ids=["repo-context", "repo-scope", "machine-graph", "machine-approvals", "repo-approvals"])
def test_a_parent_refusal_names_the_key_asked_for(layers, capsys, args, key, reason):
    """A parent of a refused key keeps its own reason (as before CLDDEV-171),
    except a parent of the hand edit, which says it holds it."""
    root, machine = layers

    assert _cli(root, machine, *args) == 2
    err = capsys.readouterr().err

    assert f"layer: {key} - {reason}" in err, err


@pytest.mark.parametrize("layer", ["machine", "repo"])
def test_restore_refuses_to_rewrite_a_stamp_that_repeats_a_key(layers, capsys, layer):
    """The stamp's block differs from the current file's, so the restore
    would re-serialise it, keeping one value of the repeated tier target."""
    root, machine = layers
    path = machine if layer == "machine" else root / ".crew" / "config.json"
    schema = '' if layer == "machine" else f'"schema": {crew_state.SCHEMA_CURRENT}, '
    path.write_text('{' + schema + '"tiers": {"host:a": "report", "host:a": "allow"}, '
                    '"approvals": {"run": {"classes": ["verify-trust"]}}}', encoding="utf-8")
    stamp = crew_backup.backup(str(path))
    path.write_text('{' + schema.rstrip(", ") + '}' if schema else "{}", encoding="utf-8")
    before = path.read_bytes()

    code = _cli(root, machine, "--restore", stamp, "--global" if layer == "machine" else "--repo",
                "--apply")
    err = capsys.readouterr().err

    assert (code, path.read_bytes()) == (2, before)
    assert "duplicate key 'host:a'" in err, err


# --- review 4: /crew:confirm-config, and a file that changed after the plan ---


@pytest.mark.parametrize("which", ["humanonly", "gitallow"])
def test_a_confirmed_write_refuses_a_machine_file_that_repeats_a_key(layers, tmp_path,
                                                                     monkeypatch, which):
    """`apply_confirmed_optout` is the writer `/crew:confirm-config` applies
    with. It is called here with the digest of the file as it is, as a
    proposal would bind it, so its OWN under-lock check is what refuses."""
    _root, machine = layers
    machine.write_text(DUP_ARMED, encoding="utf-8")
    before = machine.read_bytes()
    _parsed, digest = crew_config.crew_config_files.read_tolerant(str(machine))
    dotted, value = ((crew_humanonly.PATHS[0], False) if which == "humanonly"
                     else (crew_gitallow.KEY, "all"))

    with pytest.raises(crew_config.GlobalWriteRefused, match="fix the duplicate by hand"):
        crew_config.apply_confirmed_optout("machine", dotted, str(machine), digest,
                                           global_path=str(machine), value=value)
    assert machine.read_bytes() == before
    assert _reader_off(before, tmp_path, monkeypatch)


def test_a_confirmed_write_still_writes_a_clean_machine_file(layers):
    """The positive control of the case above: same writer, no repeated key."""
    _root, machine = layers
    machine.write_text(json.dumps({"notify": {"chatId": "1"}}), encoding="utf-8")
    _parsed, digest = crew_config.crew_config_files.read_tolerant(str(machine))
    key = crew_humanonly.PATHS[0]

    crew_config.apply_confirmed_optout("machine", key, str(machine), digest,
                                       global_path=str(machine))

    assert crew_config._dig(_machine_json(machine), tuple(key.split("."))) is False  # pylint: disable=protected-access


def test_a_confirm_config_proposal_refuses_a_machine_file_that_repeats_a_key(layers):
    """Defence in depth: the proposal is refused before it is ever recorded."""
    _root, machine = layers
    machine.write_text(DUP_ARMED, encoding="utf-8")

    with pytest.raises(crew_confirm_config.Refused, match="duplicate key 'notify'"):
        crew_confirm_config.propose("machine", crew_humanonly.PATHS[0],
                                    global_path=str(machine))


@pytest.mark.parametrize("race", [True, False], ids=["owner-saved-between", "control"])
@pytest.mark.parametrize("mode", ["rebuild", "restore"])
def test_rebuild_and_restore_refuse_a_file_that_changed_after_the_plan(layers, capsys,
                                                                       monkeypatch, mode,
                                                                       race):
    """The plan reads the file outside the lock and carries its armed
    `approvals.run` block. The owner's hand edit turning the route off lands
    after the plan, before the lock (stood in for by wrapping `machine_lock`):
    the write must refuse, not put the block back. The control has no save in
    between and writes the armed file, so the case above is not vacuous."""
    root, machine = layers
    armed = {"approvals": {"run": {"classes": ["verify-trust"]}}, "notify": {"chatId": "1"}}
    off = json.dumps({"notify": {"chatId": "1"}})
    machine.write_text(json.dumps(armed), encoding="utf-8")
    stamp = crew_backup.backup(str(machine)) if mode == "restore" else None
    real_lock = crew_config.crew_config_files.machine_lock

    def _owner_saves_first(path, wait=None):
        if race:
            machine.write_text(off, encoding="utf-8")
        return real_lock(path, wait)
    monkeypatch.setattr(crew_config.crew_config_files, "machine_lock", _owner_saves_first)
    args = (["--rebuild", "--global", "--no-profile", "--apply"] if mode == "rebuild"
            else ["--restore", stamp, "--global", "--apply"])

    code = _cli(root, machine, *args)
    err = capsys.readouterr().err

    if race:
        assert code == 2, err
        assert machine.read_text(encoding="utf-8") == off
        assert "changed after the plan read it" in err, err
        assert "nothing written" in err, err
    else:
        assert code == 0, err
        assert _machine_json(machine)["approvals"] == armed["approvals"]


def test_repeated_key_names_only_the_readers_own_error():
    """Another `ValueError` json raises (the int-digit limit) is not a repeated
    key: such bytes do not parse, and `repeated_key` leaves those to `_parse`."""
    files = crew_config.crew_config_files
    if not hasattr(sys, "get_int_max_str_digits"):
        pytest.skip("no int-digit limit before Python 3.11")
    huge = b'{"n": ' + b"9" * (sys.get_int_max_str_digits() + 10) + b'}'
    with pytest.raises(ValueError):
        json.loads(huge)

    assert files.repeated_key(huge) is None
    assert files.repeated_key(b'{"a": 1, "a": 2}') == "duplicate key 'a'"
    assert files.repeated_key(b'{"a": {"b": 1, "b": 2}}') == "duplicate key 'b'"


def test_the_hand_edit_hint_never_asks_for_a_second_approvals_key(layers, capsys):
    root, machine = layers
    machine.write_text(json.dumps({"approvals": {"other": 1}}), encoding="utf-8")

    assert _cli(root, machine, "--set", 'approvals.run.classes=["verify-trust"]') == 2
    err = capsys.readouterr().err

    assert "edit approvals.run.classes in place" in err, err
    assert 'never add a second "approvals" key' in err, err
    assert 'set "approvals": {' not in err, err


@pytest.mark.parametrize("duplicate", [False, True])
def test_ensure_machine_mode_preserves_run_approval(layers, monkeypatch, duplicate):
    _, machine = layers
    monkeypatch.setattr(crew_config, "GLOBAL_CONFIG_PATH", str(machine))
    armed = {"approvals": {"run": {"classes": ["verify-trust"]}}}
    raw = (DUP_ARMED if duplicate else json.dumps(armed)).encode("utf-8")
    machine.write_bytes(raw)
    digest = crew_config.crew_config_files.digest(raw)
    code = crew_mode.main(["ensure-machine", "--apply", "--expect", digest])
    if duplicate:
        assert code == 2
        assert machine.read_bytes() == raw
    else:
        assert code == 0
        assert _machine_json(machine) == dict(armed, mode="guided")
