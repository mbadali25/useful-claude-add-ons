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
  and a repo file cannot carry the keys.
"""
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import approval_hook
import crew_config
import crew_help
import crew_keys
import crew_runapproval as ra
import crew_state

COMMAND_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "commands", "allow-run.md")
REQUEST_ID = "ar-0123456789ab"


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


@pytest.mark.parametrize("prompt, why", [
    ("/crew:allow-run", "no id"),
    (f"/crew:allow-run {REQUEST_ID} {REQUEST_ID}", "two ids"),
    (f"/crew:allow-run {REQUEST_ID}\nplease", "two lines"),
])
def test_the_forms_the_file_says_mint_nothing_are_refused_by_the_parser(prompt, why):
    found, args = approval_hook._command_args(prompt, ra.COMMAND)  # pylint: disable=protected-access

    assert found, why
    assert args.startswith("error:") or len(args.split()) != 1 or not ra.valid_id(args), why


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


def test_the_default_machine_file_reads_as_off(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude" / "crew").mkdir(parents=True)
    cfg = {"approvals": crew_config.default_global_config()["approvals"]}
    (home / ".claude" / "crew" / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)

    settings = ra.settings(str(tmp_path / "repo"))

    assert settings["classes"] == frozenset()
    assert settings["ttl"] == ra.DEFAULT_TTL
    assert settings["verbs"] == ra.DEFAULT_TRUST_VERBS


def test_a_repo_copy_of_the_keys_is_dropped_before_it_resolves():
    repo = {"approvals": {"run": {"classes": ["verify-trust"]}}, "route": {"enabled": True}}

    kept = crew_config._without_machine_only(repo)  # pylint: disable=protected-access

    assert "approvals" not in kept
    assert kept["route"] == {"enabled": True}
