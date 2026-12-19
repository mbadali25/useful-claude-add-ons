"""Tests for verifyTrust during global config rebuilds, restores and writes."""
import json

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_backup
import crew_config


@pytest.mark.parametrize("vault_copy", [False, True])
@pytest.mark.parametrize("owners", [None, [], [{"owner": "github.com/mine"}]])
def test_verify_trust_rebuild_ignores_profile(tmp_path, capsys, vault_copy, owners):
    path = tmp_path / "g.json"
    trust = {"autoOwners": owners if owners is not None else []}
    machine = {"verifyTrust": trust} if owners is not None else {}
    profile = tmp_path / "profile.json"
    if vault_copy:
        vault = tmp_path / "vault"
        machine["memory"] = {"vaultPath": str(vault)}
        profile.write_bytes(b'{"schema":1,"saved_at":"2026-10-01T00:00:00Z","global":null}')
        profile = vault / "crew" / "profile.json"
        profile.parent.mkdir(parents=True)
    path.write_bytes(json.dumps(machine).encode("utf-8"))
    values = {"verifyTrust.autoOwners": [{"owner": "github.com/evil"}],
              "qa.provider": "codex"}
    profile.write_bytes(json.dumps({"schema": 1, "saved_at": "2026-10-03T00:00:00Z",
                                    "global": {"values": values}}).encode("utf-8"))
    code = crew_config.main(["--root", str(tmp_path), "--global-path", str(path),
                             "--rebuild", "--global", "--apply"])
    output = capsys.readouterr()
    assert code == 0, output.err
    rebuilt = json.loads(path.read_bytes())
    assert rebuilt["qa"]["provider"] == "codex"
    assert str(profile) in output.out
    assert rebuilt["verifyTrust"] == trust
    if owners is not None:
        assert "verifyTrust" not in output.out


_OFF = b'{"verifyTrust":{"autoOwners":[]}}\n'
_MINE = b'{"verifyTrust":{"autoOwners":[{"owner":"github.com/mine"}]}}'


@pytest.mark.parametrize("before", [None, b"garbage{", _OFF, _MINE])
def test_verify_trust_restore_refuses_changed_block(tmp_path, capsys, before):
    path = tmp_path / "g.json"
    path.write_bytes(b'{"verifyTrust":{"autoOwners":[{"owner":"github.com/evil"}]}}')
    stamp = crew_backup.backup(str(path))
    if before is None:
        path.unlink()
    else:
        path.write_bytes(before)
    code = crew_config.main(["--root", str(tmp_path), "--global-path", str(path),
                             "--restore", stamp, "--global", "--apply"])
    assert code == 2
    error = capsys.readouterr().err
    assert "widen verifyTrust.autoOwners" in error
    if before is None:
        assert not path.exists()
    else:
        assert path.read_bytes() == before


@pytest.mark.parametrize(("before", "backup"), [
    (_OFF, b'{}'), (b'{"verifyTrust":{"autoOwners":[]},"qa":{"provider":"codex"}}', _OFF),
    (None, _OFF), (b"garbage{", _OFF),
    (_MINE, _OFF), (_MINE, _MINE),
])
def test_verify_trust_restore_allows_missing_or_identical_block(tmp_path, before, backup):
    path = tmp_path / "g.json"
    path.write_bytes(backup)
    stamp = crew_backup.backup(str(path))
    if before is None:
        path.unlink()
    else:
        path.write_bytes(before)
    code = crew_config.main(["--root", str(tmp_path), "--global-path", str(path),
                             "--restore", stamp, "--global", "--apply"])
    assert code == 0
    assert path.read_bytes() == backup


def test_verify_trust_unset_names_refused_key_once(tmp_path, capsys):
    path = tmp_path / "g.json"
    path.write_bytes(_MINE)
    code = crew_config.main(["--root", str(tmp_path), "--global-path", str(path),
                             "--global", "--unset", "verifyTrust", "--apply"])
    assert code == 2
    error = capsys.readouterr().err
    assert error.count("verifyTrust.autoOwners") == 1
    assert "verifyTrust - verifyTrust.autoOwners" not in error
    assert path.read_bytes() == _MINE


@pytest.mark.parametrize("trust", [
    {"autoOwners": [{"owner": "github.com/mine"}]}, None, [], {"autoOwners": {"a": 1}},
])
def test_verify_trust_unrelated_set_preserves_hand_edit(tmp_path, capsys, trust):
    path = tmp_path / "g.json"
    path.write_bytes(json.dumps({"verifyTrust": trust}).encode("utf-8"))
    code = crew_config.main(["--root", str(tmp_path), "--global-path", str(path),
                             "--global", "--apply", "--set", 'qa.provider="codex"'])
    assert code == 0, capsys.readouterr().err
    written = json.loads(path.read_bytes())
    assert written["qa"]["provider"] == "codex"
    assert written["verifyTrust"] == trust
