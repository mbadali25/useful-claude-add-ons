"""crew_owner_rules.py: the crew-managed owner-rules block in CLAUDE.md and the
review-evidence README `/crew:upgrade` installs.

Idempotence and "never touch text outside the markers" are asserted on bytes,
not on a re-parse, so a line-ending or BOM change counts as a change.
"""
import json
import os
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
    (owr.BEGIN + "\n" + owr.END + "\n" + owr.BEGIN + "\n" + owr.END + "\n", "2 begin"),
    (owr.END + "\n" + owr.BEGIN + "\n", "above"),
    ("x\n" + owr.BEGIN + "\nno end\n", "0 end"),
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


def test_malformed_claude_md_is_left_alone_and_reported(tmp_path):
    bad = "x\n" + owr.BEGIN + "\nno end\n"
    _claude(tmp_path).write_text(bad, encoding="utf-8")
    problems, written = owr.run(str(tmp_path))
    assert _claude(tmp_path).read_text(encoding="utf-8") == bad
    assert "CLAUDE.md" not in written
    assert any(p.startswith("unknown: CLAUDE.md") for p in problems)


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
    path.write_text(f"<!-- {owr.README_MARKER} v0 -->\nold\n", encoding="utf-8")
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
