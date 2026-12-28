"""CLDDEV-367: the further reading may not refuse PowerShell that was let through
without it. Every tracked `.ps1` of this repository is judged, as text only,
against the ordinary reading alone (`cloud_guard.scan`, which is the whole
judgement made before the further reading)."""
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "hooks", "scripts"))
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position
# pylint: disable=protected-access

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))


def _tracked_scripts():
    out = subprocess.run(["git", "-C", ROOT, "ls-files", "*.ps1"], capture_output=True,
                         text=True, check=True).stdout
    return out.split()


SCRIPTS = _tracked_scripts()
# Ordinary comments, however often they stand.
REPROS = {
    "a comment with an apostrophe in a subexpression": "$a = $(\n  # it's here\n  1)\n",
    "an apostrophe in a comment after a brace": "if ($a) { 1 }# don't\n",
}


def _verdicts(text):
    """`(with the further reading, without it)`: the further reading is made
    whatever the ordinary one found, and with no budget."""
    seen = []
    cloud_guard._EXTRA["seen"] = seen
    try:
        ordinary = cloud_guard.scan("powershell", text, ctx={})
    finally:
        cloud_guard._EXTRA["seen"] = None
    again = cloud_guard._read_again(lambda: cloud_guard.scan("powershell", text, ctx={}),
                                    text, seen, time.monotonic()) or []
    return [{(f.rule, f.what) for f in found if f.destructive} for found in ([*ordinary, *again], ordinary)]


def test_the_repository_has_scripts_to_judge():
    assert len(SCRIPTS) >= 30


@pytest.mark.parametrize("path", SCRIPTS)
def test_a_tracked_script_gets_no_new_refusal(path):
    with open(os.path.join(ROOT, path), encoding="utf-8-sig", errors="replace") as fh:
        text = fh.read()
    with_it, without = _verdicts(text)
    assert with_it <= without, sorted(with_it - without)


@pytest.mark.parametrize("times", [1, 30, 300])
@pytest.mark.parametrize("name", REPROS)
def test_ordinary_comments_are_allowed_however_many(name, times):
    assert _verdicts(REPROS[name] * times) == [set(), set()]
