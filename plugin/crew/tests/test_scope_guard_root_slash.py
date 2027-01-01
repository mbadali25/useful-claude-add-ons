"""`cp a.json "$S"/`: the `/` after the quote is the root folder whenever `S` is empty, so a copy there stays refused,
even where the command seems to give `S` a folder first. Each case is a way the name is empty after all, or holds
something else. A rule that reads the assignment must refuse all of them. Commands are judged and never run."""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
import scope_spelled

AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home of this test's own, so `/` is above the machine config on every machine. Only the first readings
    judge here: the added one would hide a hole in them."""
    home = tmp_path / "account"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(home / ".claude" / "crew" / "config.json"))
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)
    monkeypatch.chdir(tmp_path)


def refusal(command):
    return scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": command}})


@pytest.mark.parametrize("before", [
    pytest.param("", id="never-set"),
    pytest.param("S=; ", id="set-to-nothing"),
    # A comment is not an assignment.
    pytest.param("cd #; S=/g/out;\n", id="assignment-in-a-comment-after-cd"),
    pytest.param("W=/g #; S=/g/out;\n", id="assignment-in-a-comment-after-a-value"),
    pytest.param("# S=/g/out\n", id="assignment-in-a-comment-line"),
    # The assignment may not run, or not in this shell.
    pytest.param("cd /g/none && S=/g/out; ", id="only-if-cd-works"),
    pytest.param("(S=/g/out); ", id="subshell"),
    pytest.param("S=/g/out | cat; ", id="pipe"),
    pytest.param("S=/g/out & ", id="background"),
    pytest.param("S=/g/out ", id="for-one-program"),
    # The name is changed again, however the word that does it is written.
    pytest.param("S=/g/out; S=; ", id="emptied"),
    pytest.param("S=/g/out; unset S; ", id="unset"),
    pytest.param('S=/g/out; uns""et S; ', id="unset-split-by-quotes"),
    pytest.param("S=/g/out; uns\\et S; ", id="unset-split-by-a-backslash"),
    pytest.param("S=/g/out; U=unset; $U S; ", id="unset-in-a-variable"),
    pytest.param("S=/g/out; U=uns; ${U}et ?; ", id="unset-built-and-the-name-from-a-wildcard"),
    pytest.param("S=/g/out; X=${S:+}; S=$X; ", id="from-an-expansion"),
    pytest.param('S=/g/out; ev""al "$X"; ', id="eval-split-by-quotes"),
    pytest.param("S=/g/out; . ./x.sh; ", id="sourced-file"),
    pytest.param("S=/g/out; f() { S=; }; f; ", id="function"),
    # Not refused for what it does: the guard cannot tell it from the lines above, so it stays refused.
    pytest.param("S=/g/out; ", id="set-to-a-folder"),
])
@pytest.mark.parametrize("name", ['"$S"/', '"${S}"/'])
def test_a_slash_after_a_name_stays_the_root_folder(before, name):
    assert refusal(f"{before}cp -r home {name}") == AUTO


def test_a_folder_written_out_is_allowed():
    assert refusal("cp a.json /g/out/") is None
