"""CLDDEV-367: a comment changes no verdict the guard lets through or asks about.

Every allow and ask row of the cloud guard's tables is judged again with a
comment after it, once with the further reading and once without it
(`crew_psreread.plain` answering None). The decision, the reason and the
guard.log rows must be the same. Text is judged, never run."""
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "hooks", "scripts"))
# pylint: disable=wrong-import-position,protected-access
import cloud_guard  # noqa: E402
import crew_psreread  # noqa: E402
import test_cloud_guard as tcg  # noqa: E402
import test_cloud_guard_deploy as tcgd  # noqa: E402
import test_cloud_guard_environments as tce  # noqa: E402

COMMENTS = ["  # apply the reviewed plan", "  # it's reviewed"]


def _rows():
    """`(id, tool, command, opts)`; `opts` None is `test_cloud_guard`'s armed repo."""
    rows = {("tcg-" + name, tool, command): None for name, tool, command in tcg.MUST_ALLOW}
    for module in (tce, tcgd):
        for table, value in sorted(vars(module).items()):
            if not (("ALLOW" in table or "ASK" in table) and "BLOCK" not in table and isinstance(value, list)):
                continue
            for case in value:
                if isinstance(case, tuple) and len(case) == 4 and case[1] in ("Bash", "PowerShell") \
                        and isinstance(case[3], dict):
                    rows[(f"{table}-{case[0]}", case[1], case[2])] = case[3]
    return [(*key, opts) for key, opts in rows.items()]


ROWS = _rows()
# The saved, clean plan applied under `allow`, as PowerShell.
APPLY = tce._normalise([("apply-with-a-comment", "PowerShell", f"terraform apply {tce.PLAN}",
                         {"log": "allow", **tce.ALLOW_POLICY})])[0]


def _judge(tmp_path, monkeypatch, row, tool, command, attended, approved=False):
    _id, _tool, _command, opts = row
    home = tmp_path / "case"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir()
    if opts is None:
        repo = tcg._fixture(home, tcg.ARMED)
    else:
        repo = tce._build(home, opts)
        for marked in opts.get("markers", ()):
            path = tce.crew_config.guard_marker(str(repo), "terraformApply", marked)
            with open(path, "w", encoding="utf-8"):
                pass
    if approved:  # the operator's one-use yes to the line as it stands
        with open(tce.crew_config.guard_marker(str(repo), "terraformApply", command), "w", encoding="utf-8"):
            pass
    env = tcg._clean_env(home, {} if attended else dict(tce.UNATTENDED))
    with monkeypatch.context() as patch:
        for name in list(os.environ):
            patch.delenv(name)
        for name, value in env.items():
            patch.setenv(name, value)
        patch.chdir(home)
        # Read once at import; the hook's own process would see the case's home.
        for module in (tce.crew_config, tce.crew_state):
            patch.setattr(module, "GLOBAL_CONFIG_PATH", str(home / "home" / ".claude" / "crew" / "config.json"))
        data = {} if opts and opts.get("no_cwd") else {"cwd": str(repo)}
        result = cloud_guard.evaluate(str(repo), tool, command, data)
    return result["decision"], result["reason"], [row[:3] for row in result["rows"]]


def _both(tmp_path, monkeypatch, row, tool, command, attended, approved=False):
    with_it = _judge(tmp_path, monkeypatch, row, tool, command, attended, approved)
    with monkeypatch.context() as patch:
        patch.setattr(crew_psreread, "plain", lambda _text: None)
        without = _judge(tmp_path, monkeypatch, row, tool, command, attended, approved)
    return with_it, without


def test_the_tables_are_found():
    assert len(ROWS) > 200, len(ROWS)


@pytest.mark.parametrize("comment", COMMENTS)
@pytest.mark.parametrize("row", ROWS, ids=[f"{r[0]}-{i}" for i, r in enumerate(ROWS)])
def test_a_comment_changes_no_allow_or_ask(tmp_path, monkeypatch, row, comment):
    command = row[2] + comment
    for tool in dict.fromkeys((row[1], "PowerShell")):
        for attended, approved in ((False, False), (True, False), (False, True)):
            with_it, without = _both(tmp_path, monkeypatch, row, tool, command, attended, approved)
            if without[0] != "deny":
                assert with_it == without, (tool, attended, approved)


@pytest.mark.parametrize("comment", COMMENTS)
def test_a_saved_clean_plan_with_a_comment_is_allowed_once_approved(tmp_path, monkeypatch, comment):
    command = APPLY[2] + comment
    assert _both(tmp_path, monkeypatch, APPLY, "PowerShell", command, True)[0][0] == "ask"
    with_it, _without = _both(tmp_path, monkeypatch, APPLY, "PowerShell", command, True, True)
    assert with_it[0] == "allow", with_it
