"""crew_owner_rules.py: the crew-managed owner-rules block in CLAUDE.md and the
review-evidence README `/crew:upgrade` installs.

Idempotence and "never touch text outside the markers" are asserted on bytes,
not on a re-parse, so a line-ending or BOM change counts as a change.
"""
import json
import os
import stat
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_owner_rules as owr

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SCRIPT = os.path.join(os.path.dirname(HERE), "hooks", "scripts", "crew_owner_rules.py")
KEYS = os.path.join(os.path.dirname(HERE), "docs", "configuration", "keys.json")


def _claude(root):
    return root / "CLAUDE.md"


def _blocks(text):
    return text.count(owr.BEGIN), text.count(owr.END)


# --------------------------------------------------------------------------
# the block itself


def test_block_states_the_five_owner_rules():
    text = owr.render_block("\n")
    for needle in ("fresh agent", "AskUserQuestion", "blocking on the owner", "blocking the work",
                   "waiting", "(Recommended)", "standing approval", "close its Jira item",
                   "worktree", "Jira comment", "docs/tickets/", "reviewed sha", "disposition",
                   "scratch file"):
        assert needle in text, needle
    assert [line[:3] for line in text.splitlines() if line[:1].isdigit()] == [
        "1. ", "2. ", "3. ", "4. ", "5. "]


def test_rule_3_names_config_keys_that_exist():
    """A renamed or removed key must fail here, not leave the block pointing nowhere."""
    with open(KEYS, encoding="utf-8") as handle:
        known = {row["key"] for row in json.load(handle)["keys"]}
    assert owr.CLI_APPROVAL_KEY in known
    text = owr.render_block("\n")
    assert f"`{owr.CLI_APPROVAL_KEY}" in text
    assert f"`{owr.RUN_APPROVAL_KEY}" in text
    assert "verify_trust.py approve" in text


def test_block_starts_and_ends_with_its_markers():
    lines = owr.render_block("\n").splitlines()
    assert lines[0].startswith(owr.BEGIN) and lines[-1] == owr.END


# --------------------------------------------------------------------------
# apply_block: pure text in, text out


def test_missing_file_gets_just_the_block():
    assert owr.apply_block(None) == owr.render_block("\n")


def test_append_keeps_every_existing_byte():
    before = "# Repo\n\nHand rules.\n"
    after = owr.apply_block(before)
    assert after.startswith(before)
    assert after == before + "\n" + owr.render_block("\n")


def test_append_to_a_file_without_a_final_newline():
    after = owr.apply_block("# Repo")
    assert after.startswith("# Repo\n\n" + owr.BEGIN)


def test_apply_is_idempotent():
    once = owr.apply_block("# Repo\n")
    assert owr.apply_block(once) == once


def test_stale_block_is_replaced_in_place_and_outside_text_kept():
    head = "# Repo\n\nAbove.\n\n"
    tail = "\n## After\nBelow, untouched.\n"
    stale = owr.BEGIN + " v0 -->\nold rule a human edited\n" + owr.END + "\n"
    after = owr.apply_block(head + stale + tail)
    assert after == head + owr.render_block("\n") + tail
    assert _blocks(after) == (1, 1)


def test_crlf_file_stays_crlf():
    before = "# Repo\r\n\r\nRules.\r\n"
    after = owr.apply_block(before)
    assert after.startswith(before)
    assert "\n" not in after.replace("\r\n", "")
    assert owr.apply_block(after) == after


def test_marker_quoted_mid_line_is_not_a_marker():
    before = f"Docs mention `{owr.BEGIN}` inline.\n"
    after = owr.apply_block(before)
    assert after.startswith(before)
    assert after.count("\n" + owr.BEGIN) == 1


@pytest.mark.parametrize("text, why", [
    (owr.BEGIN + " -->\n" + owr.END + "\n" + owr.BEGIN + " -->\n" + owr.END + "\n", "2 begin"),
    (owr.END + "\n" + owr.BEGIN + " -->\n", "above"),
    ("x\n" + owr.BEGIN + " v1 -->\nno end\n", "0 end"),
    ("x\n" + owr.END + "\n", "0 begin"),
])
def test_malformed_block_is_unknown_not_repaired(text, why):
    with pytest.raises(owr.Unknown) as err:
        owr.apply_block(text)
    assert why in str(err.value)


# --------------------------------------------------------------------------
# run(): files on disk


def test_run_creates_claude_md_and_readme(tmp_path):
    problems, written = owr.run(str(tmp_path))
    assert problems == []
    assert written == ["CLAUDE.md", owr.README_REL]
    assert _claude(tmp_path).read_text(encoding="utf-8") == owr.render_block("\n")
    assert owr.README_MARKER in (tmp_path / owr.README_REL).read_text(encoding="utf-8")


def test_second_run_writes_nothing_and_changes_no_byte(tmp_path):
    _claude(tmp_path).write_bytes(b"\xef\xbb\xbf# Repo\r\n\r\nMine.\r\n")
    owr.run(str(tmp_path))
    first = _claude(tmp_path).read_bytes()
    readme = (tmp_path / owr.README_REL).read_bytes()
    problems, written = owr.run(str(tmp_path))
    assert (problems, written) == ([], [])
    assert _claude(tmp_path).read_bytes() == first
    assert (tmp_path / owr.README_REL).read_bytes() == readme
    assert first.startswith(b"\xef\xbb\xbf# Repo\r\n\r\nMine.\r\n")


def test_check_reports_drift_and_writes_nothing(tmp_path):
    _claude(tmp_path).write_text("# Repo\n", encoding="utf-8")
    problems, written = owr.run(str(tmp_path), check=True)
    assert written == []
    assert problems == ["missing: CLAUDE.md owner-rules block", "missing: " + owr.README_REL]
    assert _claude(tmp_path).read_text(encoding="utf-8") == "# Repo\n"
    assert not (tmp_path / owr.README_REL).exists()


def test_check_reports_stale_block(tmp_path):
    _claude(tmp_path).write_text(owr.BEGIN + " v0 -->\nold\n" + owr.END + "\n", encoding="utf-8")
    problems, _ = owr.run(str(tmp_path), check=True)
    assert "stale: CLAUDE.md owner-rules block" in problems


def test_malformed_claude_md_writes_nothing_at_all(tmp_path):
    """Codex r1: UNKNOWN must not still write the README."""
    bad = "x\n" + owr.BEGIN + "\nno end\n"
    _claude(tmp_path).write_text(bad, encoding="utf-8")
    problems, written = owr.run(str(tmp_path))
    assert _claude(tmp_path).read_text(encoding="utf-8") == bad
    assert written == []
    assert not (tmp_path / owr.README_REL).exists()
    assert any(p.startswith("unknown: CLAUDE.md") for p in problems)


@pytest.mark.parametrize("line", [
    "<!-- crew-owner-rules:beginning -->",
    "<!-- crew-owner-rules:begin",
    "<!-- crew-owner-rules:end",
    "<!-- crew-owner-rules:ended -->",
])
def test_near_miss_marker_is_unknown(line):
    """Codex r1: a misspelt or truncated marker must not claim hand text."""
    with pytest.raises(owr.Unknown):
        owr.apply_block("# Repo\n" + line + "\nhand text\n" + owr.END + "\n")


def test_unicode_line_separator_is_not_a_line_break():
    """Codex r1/r2: U+2028 inside a line is text, so a quoted end marker after it
    is not a marker. Spelled with chr() so no editor or diff viewer can turn it
    into a plain character; str.splitlines here makes this test raise Unknown."""
    sep = chr(0x2028)
    assert sep in owr.split_lines("a" + sep + "b\n")[0]
    before = "Prose" + sep + owr.END + " quoted.\n"
    after = owr.apply_block(before)
    assert after.startswith(before)


FENCED_EXAMPLE = ("# Repo\n\n```markdown\n" + owr.BEGIN + " v1 -->\nexample text\n" + owr.END
                  + "\n```\n")


def test_markers_inside_a_fence_are_example_text():
    """Codex r2: a quoted example block is never the installed block."""
    after = owr.apply_block(FENCED_EXAMPLE)
    assert after.startswith(FENCED_EXAMPLE)
    assert after[len(FENCED_EXAMPLE):] == "\n" + owr.render_block("\n")
    assert owr.apply_block(after) == after


def test_near_miss_inside_a_fence_is_not_unknown():
    text = "~~~\n<!-- crew-owner-rules:beginning -->\n~~~\n"
    assert owr.apply_block(text).startswith(text)


@pytest.mark.parametrize("text", ["# Repo\n```\nopen fence\n", "# Repo\n````\n```\nstill open\n"])
def test_append_into_an_unclosed_fence_is_unknown(text):
    """Codex r2: the block must not land inside a code block."""
    with pytest.raises(owr.Unknown) as err:
        owr.apply_block(text)
    assert "unclosed code fence" in str(err.value)


def test_readme_near_miss_header_is_hand_written(tmp_path):
    """Codex r2: `generated-example` is not the generated header."""
    path = tmp_path / owr.README_REL
    path.parent.mkdir(parents=True)
    mine = "<!-- crew-owner-rules:generated-example -->\nmine\n"
    path.write_text(mine, encoding="utf-8")
    problems, _ = owr.run(str(tmp_path))
    assert path.read_text(encoding="utf-8") == mine
    assert "hand-written, left alone: " + owr.README_REL in problems


def test_unreadable_readme_is_unknown_not_missing(tmp_path):
    """Codex r1: a directory at the README path is not 'missing'."""
    (tmp_path / owr.README_REL).mkdir(parents=True)
    problems, written = owr.run(str(tmp_path), check=True)
    assert any(p.startswith("unknown: " + owr.README_REL) for p in problems), problems
    problems, written = owr.run(str(tmp_path))
    assert written == [] and not _claude(tmp_path).exists()


def test_marker_word_mid_first_line_keeps_readme_hand_written(tmp_path):
    """Codex r1: mentioning the marker is not carrying it."""
    path = tmp_path / owr.README_REL
    path.parent.mkdir(parents=True)
    path.write_text(f"# About {owr.README_MARKER}\nmine\n", encoding="utf-8")
    owr.run(str(tmp_path))
    assert path.read_text(encoding="utf-8") == f"# About {owr.README_MARKER}\nmine\n"


def test_file_changed_after_read_is_not_overwritten(tmp_path, monkeypatch):
    """Codex r1: an editor's save between read and replace must survive."""
    _claude(tmp_path).write_text("# Repo\n", encoding="utf-8")
    real = owr._plan_claude_md  # pylint: disable=protected-access

    def plan_then_edit(root):
        result = real(root)
        _claude(tmp_path).write_text("# Repo\nsaved meanwhile\n", encoding="utf-8")
        return result

    monkeypatch.setattr(owr, "_plan_claude_md", plan_then_edit)
    problems, written = owr.run(str(tmp_path))
    assert _claude(tmp_path).read_text(encoding="utf-8") == "# Repo\nsaved meanwhile\n"
    assert "CLAUDE.md" not in written
    assert any("changed while this ran" in p for p in problems)


@pytest.mark.parametrize("existing", [None, b"# Repo\r\n\r\nMine.\r\n"])
def test_failed_second_write_rolls_back_the_first(tmp_path, monkeypatch, existing):
    """Codex r1/r2: the README replace failing leaves no temp file, and CLAUDE.md
    is put back exactly (removed when this run created it), so exit 4 means
    nothing changed."""
    if existing is not None:
        _claude(tmp_path).write_bytes(existing)
    real = os.replace
    calls = []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise PermissionError("denied")
        return real(src, dst)

    monkeypatch.setattr(owr.os, "replace", flaky)
    problems, written = owr.run(str(tmp_path))
    assert written == []
    assert any(p.startswith("unknown: " + owr.README_REL) for p in problems)
    assert "rolled back: CLAUDE.md" in problems
    leftovers = [n for n in os.listdir(tmp_path / "docs" / "tickets" / "reviews")
                 if n.endswith(".tmp")]
    assert leftovers == []
    if existing is None:
        assert not _claude(tmp_path).exists()
    else:
        assert _claude(tmp_path).read_bytes() == existing


def test_directory_creation_failure_is_unknown_and_rolled_back(tmp_path, monkeypatch, capsys):
    """Codex r2: a makedirs error is reported, never a traceback."""
    real = os.makedirs

    def refuse(path, *args, **kwargs):
        if os.path.basename(os.path.normpath(path)) == "reviews":
            raise PermissionError("denied")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(owr.os, "makedirs", refuse)
    assert owr.main(["apply", "--root", str(tmp_path)]) == owr.EXIT_UNKNOWN
    out = capsys.readouterr().out
    assert "unknown: " + owr.README_REL in out and "rolled back: CLAUDE.md" in out
    assert not _claude(tmp_path).exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_existing_file_keeps_its_mode(tmp_path):
    _claude(tmp_path).write_text("# Repo\n", encoding="utf-8")
    os.chmod(_claude(tmp_path), 0o600)
    owr.run(str(tmp_path))
    assert stat.S_IMODE(os.stat(_claude(tmp_path)).st_mode) == 0o600


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs mkfifo")
def test_fifo_is_refused_without_blocking(tmp_path):
    os.mkfifo(_claude(tmp_path))
    problems, _ = owr.run(str(tmp_path), check=True)
    assert any("not a regular file" in p for p in problems), problems


def test_symlinked_claude_md_is_refused(tmp_path):
    target = tmp_path / "real.md"
    target.write_text("# Repo\n", encoding="utf-8")
    try:
        os.symlink(target, _claude(tmp_path))
    except (OSError, NotImplementedError):
        pytest.skip("cannot create a symlink here")
    problems, written = owr.run(str(tmp_path))
    assert written == [] and target.read_text(encoding="utf-8") == "# Repo\n"
    assert any("symlink" in p for p in problems)


def test_hand_written_readme_is_never_overwritten(tmp_path):
    path = tmp_path / owr.README_REL
    path.parent.mkdir(parents=True)
    path.write_text("our own index\n", encoding="utf-8")
    problems, written = owr.run(str(tmp_path))
    assert path.read_text(encoding="utf-8") == "our own index\n"
    assert owr.README_REL not in written
    assert problems == ["hand-written, left alone: " + owr.README_REL]
    # ... and a hand-written file is not drift for --check
    assert owr.main(["check", "--root", str(tmp_path)]) == 0


def test_crlf_checkout_of_the_readme_is_current(tmp_path):
    """core.autocrlf=true checks the README out with CRLF; that is not drift."""
    path = tmp_path / owr.README_REL
    path.parent.mkdir(parents=True)
    path.write_bytes(owr.render_readme().replace("\n", "\r\n").encode("utf-8"))
    problems, written = owr.run(str(tmp_path), check=True)
    assert owr.README_REL not in " ".join(problems + written)


def test_stale_generated_readme_is_refreshed(tmp_path):
    path = tmp_path / owr.README_REL
    path.parent.mkdir(parents=True)
    path.write_text(f"<!-- {owr.README_MARKER} v0 - written by /crew:upgrade (old) -->\nold\n",
                    encoding="utf-8")
    _, written = owr.run(str(tmp_path))
    assert owr.README_REL in written
    assert path.read_text(encoding="utf-8") == owr.render_readme()


# --------------------------------------------------------------------------
# CLI


def test_cli_exit_codes(tmp_path):
    def call(*args):
        return subprocess.run([sys.executable, SCRIPT, *args, "--root", str(tmp_path)],
                              capture_output=True, text=True, check=False)
    assert call("check").returncode == 1
    done = call("apply")
    assert done.returncode == 0 and "wrote CLAUDE.md" in done.stdout
    again = call("apply")
    assert again.returncode == 0 and "up to date" in again.stdout
    assert call("check").returncode == 0
    _claude(tmp_path).write_text(owr.BEGIN + "\n", encoding="utf-8")
    assert call("apply").returncode == owr.EXIT_UNKNOWN


# --------------------------------------------------------------------------
# this repo carries what it ships


def test_this_repo_claude_md_carries_the_current_block():
    """crew applies its own upgrade: a changed block must be re-applied here
    (`python3 plugin/crew/hooks/scripts/crew_owner_rules.py apply --root .`)."""
    problems, _ = owr.run(REPO, check=True)
    assert problems == [], problems
