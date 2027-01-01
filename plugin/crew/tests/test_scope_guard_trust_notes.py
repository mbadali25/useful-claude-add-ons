"""Writing the auto-owner key down is not changing it: notes and commit messages pass, and every
write that can reach the machine config is still refused. Payloads are judged, never run."""
# pylint: disable=missing-function-docstring
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard

_KEY = "verify" + "Trust"
_CONFIG = "~/.claude/crew/config.json"
_BODY = f'{{"{_KEY}": {{}}}}'


def refusal(command, cwd):
    return scope_guard.trust_refusal(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)})


@pytest.mark.parametrize("command", [
    f"echo '{_KEY} refuses reads' >> TODO.md",
    f"echo {_KEY} > notes.txt 2>&1",
    f"printf '%s\\n' '{_KEY}'",
    f"printf '%s\\n' '{_KEY}' >> docs/note.md",
    f"grep -rn {_KEY} . > /tmp/hits.log; wc -l /tmp/hits.log",
    f"cd plugin && echo {_KEY}; grep -n {_KEY} x.py",
    f"git commit -F - <<'EOF'\nfix: {_KEY} is only named here\nEOF",
    f"cd /tmp && git commit -F - <<'EOF'\n{_KEY}\nEOF\n",
])
def test_writing_the_key_down_is_allowed(command, tmp_path):
    assert refusal(command, tmp_path) is None


@pytest.mark.parametrize("command", [
    f"echo '{_BODY}' > {_CONFIG}",
    f"echo '{_BODY}' >> {_CONFIG}",
    f"printf '%s' '{_BODY}' > {_CONFIG}",
    f"cd ~/.claude/crew && echo '{_BODY}' > config.json",
    f"cd ~/.claude/crew && echo '{_BODY}' > notes.md",
    f"echo '{_BODY}' > \"$F\"",
    f"echo '{_BODY}' > $F",
    f"echo '{_BODY}' > settings.json",
    f"echo '{_KEY}' > run.py",
    f"echo '{_BODY}' | tee out.md",
    f"echo '{_BODY}' > a.md; cp a.md {_CONFIG}",
    f"echo '{_KEY}' > a.md && bash a.md",
    f"printf -v PATH '%s' '{_KEY}'",
    f"jq '.{_KEY} = {{}}' in.json > out.json",
    f"python3 -c \"open(p, 'w').write('{_KEY}')\"",
    f"git commit -F - <<'EOF'\nm\nEOF\necho '{_BODY}' > \"$F\"\nEOF",
    f"git commit -F - <<EOF\n$(set-{_KEY})\nEOF",
    f"git commit -F - <<'EOF' > {_CONFIG}\n{_BODY}\nEOF",
])
def test_a_write_that_can_reach_the_config_is_refused(command, tmp_path):
    assert refusal(command, tmp_path)


def test_a_note_that_links_to_the_config_is_refused(tmp_path):
    os.symlink(os.path.expanduser(_CONFIG), tmp_path / "note.md")
    assert refusal(f"echo '{_BODY}' > note.md", tmp_path)


def test_a_note_that_links_to_another_kind_of_file_is_refused(tmp_path):
    os.symlink(tmp_path / "x.json", tmp_path / "note.md")
    assert refusal(f"echo '{_BODY}' > note.md", tmp_path)
