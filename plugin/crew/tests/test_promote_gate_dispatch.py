"""promote-gate.sh treats a workflow dispatch of a declared deploy workflow as
that deploy, in either spelling (T-0062).

Before this, a command was a deploy only when it and a declared `deploy`
string contained one another. The same workflow dispatch spelled `gh api -X
POST repos/<o>/<r>/actions/workflows/<wf>/dispatches -f
'inputs[environment]=...'` -- or `gh workflow run <wf>` with its inputs
reordered -- matched nothing and exited 0 with no check at all. Now, when
containment matches nothing and the map declares a dispatch deploy, the
command is read with T-0009's dispatch reader (`crew_dispatch.dispatch_read`)
through `_promote_dispatch.py`.

L-0664 runs every case on promote-gate.ps1 too (the PowerShell tool), which
calls the same helper with `--shell powershell`: the same exit code for the
same command, in PowerShell syntax where it differs. Its cases are `slow`
like every .ps1 case (test_promote_gate_effective_tree.py) and skip where
PowerShell 7 does not resolve; they never fail for that.

This is a guard that can BLOCK, so the suite carries both directions (repo
CLAUDE.md, "Adding a hook"); `promote_tree_mutations.py` holds the mutations
that must turn named cases here red. Every repository is built under
`tmp_path` and `CLAUDE_PROJECT_DIR` points at it.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
from _train_base import TRAIN_BASE
import test_promote_gate_effective_tree as tree
from test_promote_gate_effective_tree import _git, run_gate

# L-0703: review evidence is opted out here; test_promote_gate_review.py owns
# the review rule.
_NO_REVIEW = {"requireReview": False, "reviewReason": "fixture",
              "reviewWaiverSha": TRAIN_BASE}



@pytest.fixture(name="flavour", params=tree.FLAVOURS)
def _flavour(request):
    return request.param

DEV = "gh workflow run deploy.yml -f environment=development -f ref=$(git rev-parse HEAD)"
PROD = "gh workflow run deploy.yml -f environment=production -f ref=$(git rev-parse HEAD)"
MAP = {"environments": {
    "dev": {"deploy": DEV, "rollback": "none", "rollbackReason": "fixture", **_NO_REVIEW},
    "prod": {"deploy": PROD, "requires": ["dev"], "requireHuman": True,
             "rollback": "none", "rollbackReason": "fixture", **_NO_REVIEW},
}}
REST = ("gh api -X POST repos/o/r/actions/workflows/deploy.yml/dispatches "
        "-f ref=main -f 'inputs[environment]={env}'")
CNT = "could not tell"
_ACCENTED = "production-Jos\u00e9"


def _write_map(repo, doc, commit=True):
    (repo.main / ".crew" / "verify.json").write_text(
        json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    if commit:
        _git(repo.main, "add", "-A")
        _git(repo.main, "commit", "-q", "-m", "dispatch map")
        repo.main_sha = _git(repo.main, "rev-parse", "--short", "HEAD")
        repo.main_full = _git(repo.main, "rev-parse", "HEAD")


@pytest.fixture(name="repo")
def _repo(tmp_path):
    made = tree.Repo(tmp_path)
    _write_map(made, MAP)
    return made


def gate(repo, command, flavour):
    return run_gate(flavour, repo, command)


def _approve(repo, env):
    (repo.main / ".crew" / f".approved-{env}-{repo.main_sha}").write_text(
        "", encoding="utf-8")


# --- must-block -------------------------------------------------------------

def test_the_rest_spelling_of_a_prod_deploy_is_gated(flavour, repo):
    """The direction's bypass: the REST spelling, no dev PASS row, no
    marker. It used to match nothing and exit 0."""
    code, err = gate(repo, REST.format(env="production"), flavour)
    assert code == 2, err
    assert "PROMOTION BLOCKED (prod" in err
    assert "'dev' has no all-pass row" in err
    assert repo.in_flight() is None


def test_the_rest_spelling_from_a_dirty_tree_blocks_as_dirty(flavour, repo):
    repo.dirty_main()
    code, err = gate(repo, REST.format(env="development"), flavour)
    assert code == 2, err
    assert "dirty" in err and "(dev" in err


def test_reordered_inputs_still_reach_the_environment(flavour, repo):
    """Containment misses `-f ref=<sha>` before `-f environment=...`."""
    code, err = gate(repo, "gh workflow run deploy.yml "
                     f"-f ref={repo.main_full} -f environment=production", flavour)
    assert code == 2, err
    assert "PROMOTION BLOCKED (prod" in err


def test_a_quoted_ref_input_that_is_not_head_blocks(flavour, repo):
    """U5: `_promote_tree.py` reads the sha inside `'inputs[ref]=<sha>'`."""
    code, err = gate(repo, REST.format(env="development")
                     + f" -f 'inputs[ref]={repo.wt_full}'", flavour)
    assert code == 2, err
    assert f"names commit '{repo.wt_full}'" in err


@pytest.mark.parametrize("command", [
    "gh workflow run deploy.yml -f environment=$E",
    'gh workflow run deploy.yml -f "environment=production"',
    "gh workflow run deploy.yml -f environment=production --json",
    "gh workflow run deploy.yml --input body.json",
    "gh api -X POST repos/o/r/actions/workflows/deploy.yml/dispatches "
    "-F 'inputs[environment]=@f'",
    "echo gh workflow run deploy.yml -f environment=production | bash",
    "gh workflow run 12345",
    "gh workflow run 'Deploy'",
    "gh api repos/o/r/actions/workflows/$WF/dispatches -f x=y",
])
def test_a_dispatch_the_gate_cannot_read_is_could_not_tell(flavour, repo, command):
    """Each blocks before any precondition: the tree is dirty on purpose,
    and the reason is never "dirty". On PowerShell the nested-shell case is
    spelled `Invoke-Expression '...'`: T-0009's PowerShell reading does not
    follow text piped into `bash` (a reader gap, reported, not this file's)."""
    if flavour != "sh" and command.endswith("| bash"):
        command = "Invoke-Expression 'gh workflow run deploy.yml -f environment=production'"
    repo.dirty_main()
    code, err = gate(repo, command, flavour)
    assert code == 2, err
    assert CNT in err
    assert "dirty" not in err and "all-pass row" not in err
    assert repo.in_flight() is None


def test_a_declared_workflow_fitting_no_environment_blocks(flavour, repo):
    code, err = gate(repo, "gh workflow run deploy.yml -f environment=staging", flavour)
    assert code == 2, err
    assert "fits no declared environment" in err


def test_a_declared_workflow_fitting_two_environments_blocks(flavour, repo):
    doc = json.loads(json.dumps(MAP))
    # L-0948: a bare dispatch (no `environment` input) no longer fits a command
    # that selects another environment, so the second environment must declare
    # the same selector to be ambiguous with prod.
    doc["environments"]["qa"] = {"deploy": "gh workflow run deploy.yml "
                                           "-f environment=production",
                                 "rollback": "none", "rollbackReason": "fixture", **_NO_REVIEW}
    _write_map(repo, doc)
    code, err = gate(repo, REST.format(env="production"), flavour)
    assert code == 2, err
    assert "more than one declared environment (prod, qa)" in err


def test_a_dispatch_deploy_removed_from_the_working_map_still_matches(flavour, repo):
    """The committed map's declared dispatches are matched too, so an
    uncommitted edit cannot make the REST line match nothing."""
    doc = json.loads(json.dumps(MAP))
    doc["environments"]["dev"]["deploy"] = "./deploy-dev.sh"
    _write_map(repo, doc, commit=False)
    code, err = gate(repo, REST.format(env="development"), flavour)
    assert code == 2, err
    assert "uncommitted changes" in err and "(dev" in err


def test_a_working_map_without_environments_still_reads_the_committed_dispatches(
        flavour, repo):
    """L-0664 r1: an uncommitted edit dropping `environments` must not let the
    REST spelling of a committed dispatch deploy through."""
    _write_map(repo, {"note": "environments removed"}, commit=False)
    code, err = gate(repo, REST.format(env="development"), flavour)
    assert code == 2, err
    assert "uncommitted changes" in err and "(dev" in err
    assert repo.in_flight() is None


def test_the_helper_failing_blocks(flavour, repo, tmp_path, monkeypatch):
    """A helper that crashes is never "not a deploy"."""
    scripts = tmp_path / "scripts-copy"
    shutil.copytree(tree._SH.parent, scripts)  # pylint: disable=protected-access
    (scripts / "_promote_dispatch.py").write_text(
        "raise SystemExit('boom')\n", encoding="utf-8")
    monkeypatch.setattr(tree, "_SH", scripts / "promote-gate.sh")
    monkeypatch.setattr(tree, "_PS1", scripts / "promote-gate.ps1")
    code, err = gate(repo, REST.format(env="development"), flavour)
    assert code == 2, err
    assert "This is not a pass" in err
    assert repo.in_flight() is None


@pytest.mark.parametrize("lead", ["script", "declared-dispatch"])
def test_a_contained_deploy_does_not_hide_a_second_dispatch(flavour, tmp_path, lead):
    """Group review r2 (BLOCK): containment matched the dev deploy, so the
    dispatch reader never ran and a production dispatch in the same command
    was gated as dev only. Now both are gated: the prod preconditions block
    it. `declared-dispatch` leads with a declared deploy the reader cannot
    read (`$(git rev-parse HEAD)`), which is read again without it."""
    made = tree.Repo(tmp_path)
    dev = "./deploy-dev.sh" if lead == "script" else DEV
    doc = json.loads(json.dumps(MAP))
    doc["environments"]["dev"]["deploy"] = dev
    _write_map(made, doc)
    made.promotions(("dev", made.main_sha))
    sep = " && " if flavour == "sh" else "; "
    code, err = gate(made, dev + sep + REST.format(env="production"), flavour)
    assert code == 2, err
    assert "PROMOTION BLOCKED (dev,prod" in err, err
    assert made.in_flight() is None
    _approve(made, "prod")
    code, err = gate(made, dev + sep + REST.format(env="production"), flavour)
    assert code == 0, err
    assert made.in_flight() == f"dev,prod {made.main_sha}"


# --- must-allow -------------------------------------------------------------

def test_the_rest_spelling_of_a_dev_deploy_runs(flavour, repo):
    code, err = gate(repo, REST.format(env="development"), flavour)
    assert code == 0, err
    assert repo.in_flight() == f"dev {repo.main_sha}"


def test_the_rest_spelling_of_prod_runs_with_its_preconditions_met(flavour, repo):
    repo.promotions(("dev", repo.main_sha))
    _approve(repo, "prod")
    code, err = gate(repo, REST.format(env="production"), flavour)
    assert code == 0, err
    assert repo.in_flight() == f"prod {repo.main_sha}"


@pytest.mark.parametrize("command", [
    "gh workflow run ci.yml",
    "gh api repos/o/r/actions/workflows/ci.yml/dispatches -f ref=main",
    "gh api repos/o/r/actions/workflows/deploy.yml/runs",
    "gh workflow run deploy.yml --help",
    'gh pr create --title "$T"',
    "echo done",
])
def test_a_command_that_is_no_declared_dispatch_passes_untouched(flavour, repo, command):
    code, err = gate(repo, command, flavour)
    assert code == 0, err
    assert err == ""
    assert repo.in_flight() is None


def test_a_map_with_no_dispatch_deploy_sees_no_new_refusal(flavour, tmp_path):
    """U4's limit: repos that declare no dispatch deploy see no change."""
    repo = tree.Repo(tmp_path)
    code, err = gate(repo, "gh workflow run x.yml -f a=$B", flavour)
    assert code == 0, err
    assert repo.in_flight() is None


def test_an_open_incident_records_the_block_and_exits_0(flavour, repo):
    (repo.main / ".crew" / "incident.json").write_text(
        json.dumps({"expiresAtEpoch": 4102444800}), encoding="utf-8")
    code, err = gate(repo, "gh workflow run deploy.yml -f environment=$E", flavour)
    assert code == 0, err
    log = (repo.main / ".crew" / "incident-skips.log").read_text(encoding="utf-8")
    assert "workflow dispatch" in log and CNT in log


# --- L-0664: promote-gate.ps1 with no python ----------------------------------

_PS1_ONLY = pytest.mark.skipif(tree._PWSH is None,  # pylint: disable=protected-access
                               reason="no PowerShell 7 on this machine")


def _gate_without_python(repo, command, tmp_path, monkeypatch):
    """promote-gate.ps1 with a PATH that holds git and nothing else, so no
    python resolves."""
    bare = tmp_path / "bare-bin"
    bare.mkdir()
    os.symlink(shutil.which("git"), bare / "git")
    monkeypatch.setenv("PATH", str(bare))
    return run_gate("ps1", repo, command)


@_PS1_ONLY
def test_ps1_without_python_blocks_a_dispatch_the_map_declares(repo, tmp_path, monkeypatch):
    """must-block: the REST spelling of a declared dispatch deploy, no
    python to read it: exit 2, and it says this is not a pass."""
    code, err = _gate_without_python(repo, REST.format(env="production"), tmp_path,
                                     monkeypatch)
    assert code == 2, err
    assert "python could not be found" in err and "This is not a pass" in err
    assert repo.in_flight() is None


@_PS1_ONLY
def test_ps1_without_python_blocks_a_dispatch_beside_a_contained_deploy(tmp_path, monkeypatch):
    """Group review r2: with no python, a dispatch after a declared deploy
    containment matched still blocks; only the declared text is set aside."""
    made = tree.Repo(tmp_path / "r")
    doc = json.loads(json.dumps(MAP))
    doc["environments"]["dev"]["deploy"] = "./deploy-dev.sh"
    _write_map(made, doc)
    code, err = _gate_without_python(made, "./deploy-dev.sh; " + REST.format(env="production"),
                                     tmp_path, monkeypatch)
    assert code == 2, err
    assert "python could not be found" in err, err


@_PS1_ONLY
@pytest.mark.parametrize("command", ["Write-Output done", "gh pr list"])
def test_ps1_without_python_lets_other_commands_through(repo, tmp_path, monkeypatch, command):
    """must-allow: with no python, a command that names no dispatch passes."""
    code, err = _gate_without_python(repo, command, tmp_path, monkeypatch)
    assert code == 0, err
    assert repo.in_flight() is None


@_PS1_ONLY
def test_ps1_without_python_and_no_dispatch_deploy_declared_passes(tmp_path, monkeypatch):
    """must-allow: a map that declares no dispatch sees no new refusal, even
    for a dispatch-looking command."""
    repo = tree.Repo(tmp_path / "r")
    code, err = _gate_without_python(repo, "gh workflow run x.yml", tmp_path, monkeypatch)
    assert code == 0, err


# --- L-0948: `environment` selects the environment, it is never an extra ------

SITE = "gh workflow run manual-website-deploy.yaml -f website=thdmarketplace.com"
ONLY_PROD = {"environments": {
    "production": {"deploy": SITE, "requireHuman": True, "rollback": "none",
                   "rollbackReason": "fixture", **_NO_REVIEW}}}


@pytest.mark.parametrize("command", [
    SITE + " -f environment=development",
    "gh workflow run manual-website-deploy.yaml -f environment=development "
    "-f website=thdmarketplace.com",
    "gh workflow run manual-website-deploy.yaml --field "
    "website=thdmarketplace.com --field environment=qa",
])
def test_a_dev_or_qa_dispatch_is_never_read_as_the_prod_that_omits_environment(
        flavour, tmp_path, command):
    """must-block: production declares no `environment` input, so
    `environment=development` used to fit it (extra inputs allowed) and the
    gate demanded production's rows. It is could-not-tell now, naming the
    environment the command selected."""
    made = tree.Repo(tmp_path)
    _write_map(made, ONLY_PROD)
    code, err = gate(made, command, flavour)
    assert code == 2, err
    assert CNT in err and "selects environment" in err
    # no production precondition is demanded for it (the header may still carry
    # containment's substring hit; the reason is the could-not-tell above)
    assert "requires explicit human approval" not in err
    assert "all-pass row" not in err


def test_the_prod_dispatch_naming_its_own_environment_still_reaches_prod(
        flavour, tmp_path):
    """must-allow-through-to-the-checks: `environment=production` fits the
    production whose declaration omits the input, so prod's preconditions run."""
    made = tree.Repo(tmp_path)
    _write_map(made, ONLY_PROD)
    code, err = gate(made, SITE + " -f environment=production", flavour)
    assert code == 2, err
    assert "PROMOTION BLOCKED (production" in err


def test_a_dev_dispatch_runs_once_dev_declares_its_own_environment(
        flavour, tmp_path):
    """must-allow: with development declared the workaround shape, the dev
    dispatch is development and runs."""
    doc = json.loads(json.dumps(ONLY_PROD))
    # every environment declares its selector, production included: a declared
    # production WITHOUT it is a substring of the dev command, so the
    # containment match would add production beside development (not changed
    # here; see the L-0948 PR body).
    doc["environments"]["production"]["deploy"] = SITE + " -f environment=production"
    doc["environments"]["development"] = {
        "deploy": SITE + " -f environment=development", "rollback": "none",
        "rollbackReason": "fixture", **_NO_REVIEW}
    made = tree.Repo(tmp_path)
    _write_map(made, doc)
    code, err = gate(made, SITE + " -f environment=development", flavour)
    assert code == 0, err


# --- lines that cannot send a dispatch (the false blocks) --------------------


def _spelled(flavour, sh, ps1):
    return sh if flavour == "sh" else ps1


@pytest.mark.parametrize("sh,ps1", [
    ("x=$(date); echo $x", "$x = Get-Date; Write-Output $x"),
    ('"$PHP" -l file.php', "& $php -l file.php"),
    ("$PY -m pytest -q tests", "& $py -m pytest -q tests"),
    ("$PY tool.py", "& $py tool.py"),
    ('"$S/run.sh"', '& "$d\\tool.ps1"'),
    ("gh api repos/o/r/$P --jq '{a,b}'", "gh api repos/o/r/$p --jq '{a,b}'"),
    ("gh api repos/o/r/commits/$SHA", "gh api repos/o/r/commits/$sha"),
    ("gh api repos/o/r/commits/$SHA --jq .sha",
     "gh api repos/o/r/commits/$sha --jq .sha"),
    ('gh api -X GET "repos/o/r/pulls/$N" -H "Accept: x"',
     'gh api -X GET "repos/o/r/pulls/$n" -H "Accept: x"'),
    ('a=$(gh api repos/o/r/commits/$S --jq .sha); [ "$a" = "$S" ] && '
     "echo SAME || echo DIFFER",
     "$a = gh api repos/o/r/commits/$s --jq .sha; "
     "if ($a -eq $s) { 'SAME' } else { 'DIFFER' }"),
    ('a=$(sha256sum a); b=$(sha256sum b); [ "$a" = "$b" ] && echo SAME || '
     "echo DIFFER",
     "$h = (Get-FileHash a).Hash; if ($h -eq $w) { 'SAME' } else { 'DIFFER' }"),
])
def test_a_variable_line_that_cannot_send_a_dispatch_runs(flavour, repo, sh, ps1):
    """must-allow: ordinary lines holding a variable. The tree is dirty on
    purpose: nothing about the line is gated at all."""
    repo.dirty_main()
    code, err = gate(repo, _spelled(flavour, sh, ps1), flavour)
    assert code == 0, err
    assert err == ""
    assert repo.in_flight() is None


@pytest.mark.parametrize("sh,ps1", [
    # command words, subcommands and arguments held in variables
    ("$CMD", "& $cmd $args"),
    ("gh pr list; $CMD", "gh pr list; & $cmd $args"),
    ("$G ${a}flow run $W", "& $g ${a}flow run $w"),
    ("$G run $W", '& $g "workflow" run $w'),
    ("gh $SUB run $W -f environment=production",
     "gh $sub run $w -f environment=production"),
    ("gh $SUB run deploy.yml -f environment=production",
     "gh $sub run deploy.yml -f environment=production"),
    ("gh workflo${x} run $W", "gh workflo${x} run $w"),
    ('gh work""flow run $W', "gh work`flow run $w"),
    ("gh workflow run $W", "gh workflow run $w"),
    # a run-time command word with a flag gh lacks, but an argument that
    # spells part of a dispatch
    ("$G -v deploy.yml", "& $cmd -v $args deploy.yml"),
    ("$G -v -f environment=production", "Start-Process $x -ArgumentList $y"),
    ('$SHELL -c "$CMD"', "& $cmd $args"),
    ("$G -f environment=production", "& $cmd $args"),
    ("$PY $SCRIPT", "& $php $file"),
    ('"$D/gh" $ARGS', '& "$d\\gh.exe" $sub run x'),
    ('"$D/ssh" -v "$CMD"', "& $cmd $args"),
    ('"$DIR/rbash" -c "$TEXT; :"', '& "$d\\rbash.exe" -c "$text; :"'),
    ('"$DIR/rbash" "$TEXT"', '& "$d\\rbash" $text'),
    ("$SHELL -c 'gh $SUB run x'", "& $ps -Command 'gh $sub run x'"),
    ("$SHELL -l <<< 'gh x'", "& $cmd $args"),
    ('echo "workflow run x" | $SHELL -l', "& $cmd $args"),
    ('"$DIR/rbash" -s < "$FILE"', "& $cmd $args"),
    ('cat "$FILE" | "$DIR/rbash" -s', "$text | & $cmd $args"),
    ("gh api repos/o/r/commits/$SHA --jq *",
     "gh api repos/o/r/commits/$sha --jq @q"),
    ("gh api repos/o/r/commits/$SHA --jq {.sha,-i}",
     "gh api repos/o/r/commits/$sha --jq $q,-i"),
    ("gh api repos/o/r/$P --jq $Q", "gh api repos/o/r/$p --jq .$q,-XPOST"),
    # gh api that could write
    ("gh api repos/o/r/{a,-XPOST}", "gh api repos/o/r/$p,-XPOST"),
    ("gh api -X POST repos/o/r/$P", "gh api -X POST repos/o/r/$p"),
    ("gh api -XPOST repos/o/r/$P", "gh api -XPOST repos/o/r/$p"),
    ("gh api -iXPOST repos/o/r/$P", "gh api -iXPOST repos/o/r/$p"),
    ("gh api repos/o/r/$P -X $M", "gh api repos/o/r/$p -X $m"),
    ("gh api repos/o/r/$P -f ref=main", "gh api repos/o/r/$p -f ref=main"),
    ("gh api repos/o/r/$P -fref=main", "gh api repos/o/r/$p -fref=main"),
    ("gh api repos/o/r/$P --input body.json",
     "gh api repos/o/r/$p --input body.json"),
    ("gh api repos/o/r/$P $FLAGS", "gh api repos/o/r/$p @flags"),
    ('gh api repos/o/r/$P "$FLAG"', "gh api repos/o/r/$p $flags"),
    ("gh api repos/o/r/$P -H $H", "gh api repos/o/r/$p -H $h"),
    ("gh api $EP", "gh api $ep"),
    ("gh api repos/o/r/$P -XPOST", "gh api repos/o/r/$p,-XPOST"),
])
def test_a_line_that_could_send_a_dispatch_is_still_could_not_tell(
        flavour, repo, sh, ps1):
    """must-block: a disguised dispatch stays refused."""
    repo.dirty_main()
    code, err = gate(repo, _spelled(flavour, sh, ps1), flavour)
    assert code == 2, err
    assert CNT in err
    assert repo.in_flight() is None


@pytest.mark.parametrize("sh,ps1", [
    ("$S -n $CMD", "& $s -n $cmd"),
])
def test_known_limit_a_wrapper_held_in_a_variable_is_not_refused(
        flavour, repo, sh, ps1):
    """KNOWN LIMIT, pinned so it cannot change unnoticed: `-n` is no flag of
    gh's dispatch commands, so a variable that is a wrapper taking `-n` runs
    unread. It was refused before."""
    code, err = gate(repo, _spelled(flavour, sh, ps1), flavour)
    assert code == 0, err
    assert repo.in_flight() is None


def test_a_declared_workflow_id_does_not_block_every_command(flavour, tmp_path):
    """A map naming its workflow by id changes neither direction."""
    doc = json.loads(json.dumps(MAP))
    doc["environments"] = {"dev": dict(doc["environments"]["dev"],
                                       deploy="gh workflow run 12345")}
    made = tree.Repo(tmp_path)
    _write_map(made, doc)
    code, err = gate(made, "echo done", flavour)
    assert code == 0, err
    assert err == ""
    code, err = gate(made, _spelled(flavour, "$CMD", "& $cmd $args"), flavour)
    assert code == 2, err
    assert CNT in err


# --- CLDDEV-343: a leading byte order mark is not part of the command -------
#
# promote-gate.ps1 pipes the command to the helper, and Windows PowerShell can
# put U+FEFF in front of the text it pipes. The helper is run here on raw
# bytes, so every platform covers the rule; one Windows case at the end runs
# the real gate.

_TAIL = "workflow run deploy.yml -f ref=main -f environment=production"
_MARKED_DEPLOYS = [
    pytest.param(text, id=name) for name, text in (
        ("plain", f"gh {_TAIL}"),
        ("call-double-quoted", f'& "gh" {_TAIL}'),
        ("call-single-quoted", f"& 'gh' {_TAIL}"),
        ("start-process", f"Start-Process gh -ArgumentList '{_TAIL}'"),
        ("saps", f"saps gh -ArgumentList '{_TAIL}'"),
        ("start", f"start gh -ArgumentList '{_TAIL}'"),
        ("set-alias", f"Set-Alias g gh; g {_TAIL}"),
        ("sal", f"sal g gh; g {_TAIL}"),
        ("new-alias", f"New-Alias g gh; g {_TAIL}"),
        ("invoke-expression",
         "Invoke-Expression 'gh workflow run deploy.yml -f environment=production'"),
    )]
_MARKED_OTHERS = [
    pytest.param(text, id=name) for name, text in (
        ("undeclared-workflow", "gh workflow run lint.yml"),
        ("api-read", "gh api repos/o/r/commits/$sha --jq .sha"),
        ("git-status", "git status"),
        ("get-date", "Get-Date"),
        ("variable-program", "& $php -l file.php"),
    )]


@pytest.fixture(name="marked_repo", scope="module")
def _marked_repo(tmp_path_factory):
    """One committed map for every helper case below; none of them writes."""
    made = tree.Repo(tmp_path_factory.mktemp("marked"))
    _write_map(made, MAP)
    return made


def _helper(repo, command, marks):
    """What `_promote_dispatch.py` prints for `command` behind `marks` marks,
    fed as promote-gate.ps1 feeds it: UTF-8 bytes on stdin."""
    helper = tree._SCRIPTS / "_promote_dispatch.py"  # pylint: disable=protected-access
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(repo.main), PYTHONIOENCODING="utf-8",
               CREW_HEAD_MAP=json.dumps(MAP), CREW_MAP_DIRTY="")
    proc = subprocess.run([sys.executable, str(helper), "--shell", "powershell", "-"],
                          input=("\ufeff" * marks + command + "\r\n").encode("utf-8"),
                          capture_output=True, check=False, env=env, cwd=str(repo.main),
                          timeout=60)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.decode("utf-8").replace("\r", "")


@pytest.mark.parametrize("marks", [0, 1])
@pytest.mark.parametrize("command", _MARKED_DEPLOYS)
def test_a_leading_byte_order_mark_does_not_hide_a_deploy(marked_repo, command, marks):
    """must-block: prod is named, or the line is refused as unreadable, and
    the answer is the one the unmarked command gets."""
    out = _helper(marked_repo, command, marks)
    assert out == "env\tprod\n" or out.startswith("block\t"), out
    assert out == _helper(marked_repo, command, 0)


@pytest.mark.parametrize("marks", [0, 1])
def test_a_marked_plain_deploy_names_its_environment(marked_repo, marks):
    """must-block: read, not merely refused as unreadable."""
    assert _helper(marked_repo, f"gh {_TAIL}", marks) == "env\tprod\n"


@pytest.mark.parametrize("marks", [0, 1])
@pytest.mark.parametrize("command", _MARKED_OTHERS)
def test_a_leading_byte_order_mark_does_not_block_an_ordinary_line(
        marked_repo, command, marks):
    """must-allow: no record at all."""
    assert _helper(marked_repo, command, marks) == ""


@pytest.mark.parametrize("marks", [2, 3])
@pytest.mark.parametrize("command", _MARKED_DEPLOYS + _MARKED_OTHERS)
def test_a_mark_the_pipe_did_not_add_is_refused(marked_repo, command, marks):
    """must-block: the pipe adds one. A second is the command's own."""
    out = _helper(marked_repo, command, marks)
    assert out.startswith("block\t") and "byte order mark" in out, out


_OWN_MARK = [pytest.param(text, id=name) for name, text in (
    ("deploy", f"gh {_TAIL}"), ("undeclared-workflow", "gh workflow run lint.yml"),
    ("git-status", "git status"), ("get-date", "Get-Date"))]


def _says_mark(err):
    # 5.1 wraps its error text at the console width.
    return "byteordermark" in "".join(err.split())


@pytest.mark.parametrize("command", _OWN_MARK)
@pytest.mark.parametrize("ps", tree.FLAVOURS[1:])
def test_a_command_that_starts_with_a_mark_is_refused(repo, ps, command):
    """must-block, whatever follows: promote-gate.ps1 refuses before a pipe
    can make the command's own mark look like the pipe's."""
    code, err = gate(repo, "\ufeff" + command, ps)
    assert code == 2 and _says_mark(err), err
    assert repo.in_flight() is None


@pytest.mark.parametrize("command", _OWN_MARK)
def test_the_python_gate_refuses_a_marked_powershell_command(marked_repo, command):
    """must-block: `_promote_gate.py --language powershell` answers the same."""
    argv = [sys.executable,
            str(tree._SCRIPTS / "_promote_gate.py"),  # pylint: disable=protected-access
            "--language", "powershell"]
    for text, want in (("\ufeff" + command, 2), ("Get-Date", 0)):
        payload = {"tool_name": "PowerShell", "tool_input": {"command": text}}
        proc = subprocess.run(argv, input=json.dumps(payload), capture_output=True, text=True,
                              check=False, cwd=str(marked_repo.main), timeout=60,
                              env=dict(os.environ, CLAUDE_PROJECT_DIR=str(marked_repo.main),
                                       OS="Windows_NT"))
        assert proc.returncode == want, proc.stderr
        assert _says_mark(proc.stderr) is (want == 2), proc.stderr


def test_a_byte_order_mark_inside_the_line_is_left_alone(marked_repo):
    """Only the start is stripped: elsewhere the character is part of a word,
    as PowerShell reads it."""
    inside = "gh workflow run deploy.yml -f ref=main -f environment=\ufeffproduction"
    assert _helper(marked_repo, inside, 0) != "env\tprod\n"


_WINPS = crew_fixtures.resolve_windows_powershell()
# Run by a child that owns a private console, so no shared one changes.
_UTF8_CONSOLE = (
    "import ctypes, subprocess, sys; k = ctypes.windll.kernel32; "
    "assert k.SetConsoleCP(65001) and k.SetConsoleOutputCP(65001); "
    "sys.exit(subprocess.run(sys.argv[1:], check=False).returncode)")


@pytest.mark.slow
@pytest.mark.skipif(_WINPS is None, reason="needs Windows PowerShell 5.1")
@pytest.mark.parametrize("command,want", [
    pytest.param(f"& 'gh' {_TAIL}", 2, id="deploy"),
    pytest.param("gh workflow run lint.yml", 0, id="undeclared-workflow"),
    pytest.param("\ufeffgh workflow run lint.yml", 2, id="own-mark"),
])
def test_windows_powershell_on_a_utf8_console_reads_the_command(repo, command, want):
    """The real gate under Windows PowerShell 5.1, which crew_hook.py falls
    back to without PowerShell 7. `crew_fixtures.resolve_pwsh` leaves 5.1 out
    on purpose, so this case asks for it by name."""
    payload = {"tool_name": "PowerShell", "tool_input": {"command": command}}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(repo.main), OS="Windows_NT")
    # PowerShell 7's module path would shadow 5.1's own modules.
    env.pop("PSModulePath", None)
    proc = subprocess.run(
        [sys.executable, "-c", _UTF8_CONSOLE, _WINPS, "-NoProfile", "-NonInteractive",
         "-ExecutionPolicy", "Bypass", "-File",
         str(tree._PS1)],  # pylint: disable=protected-access
        input=json.dumps(payload).encode("utf-8"), capture_output=True, check=False,
        env=env, cwd=str(repo.main), timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    err = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == want, err
    if want:
        # 5.1 wraps its error text at the console width.
        assert "PROMOTION BLOCKED" in " ".join(err.split()), err


_WIN_CONSOLE = pytest.mark.skipif(os.name != "nt", reason="needs a Windows console")
_UTF8_CASES = [
    pytest.param(f"& 'gh' {_TAIL}", 2, "PROMOTION BLOCKED (prod", id="deploy"),
    pytest.param("gh workflow run lint.yml", 0, "", id="undeclared-workflow"),
    pytest.param("\ufeffgh workflow run lint.yml", 2, "byte order mark", id="own-mark"),
    pytest.param(f"./deploy.sh {_ACCENTED}", 2, "PROMOTION BLOCKED (accented",
                 id="non-ascii-deploy"),
]
_ROUTES = [
    "gate",
    "dispatcher",
    pytest.param("wrapper", marks=[pytest.mark.slow, pytest.mark.skipif(
        tree._BASH is None, reason="no MSYS bash")]),  # pylint: disable=protected-access
]


def _route_argv(route):
    """`gate` is the Python gate itself, `dispatcher` the live path, `wrapper`
    promote-gate.sh, which hands a Windows PowerShell call on."""
    scripts = tree._SCRIPTS  # pylint: disable=protected-access
    if route == "gate":
        return crew_fixtures.python_gate_argv(scripts)
    if route == "dispatcher":
        return [sys.executable, str(scripts / "crew_hook.py"), "PreToolUse"]
    return [tree._BASH, tree._SH.as_posix()]  # pylint: disable=protected-access


@_WIN_CONSOLE
@pytest.mark.parametrize("command,want,says", _UTF8_CASES)
@pytest.mark.parametrize("route", _ROUTES)
def test_the_python_route_on_a_utf8_console_reads_the_command(tmp_path, route, command,
                                                              want, says):
    """The Python successors of the Windows PowerShell 5.1 console cases above
    (CLDDEV-334). The payload carries its non-ASCII characters as UTF-8 bytes,
    not JSON escapes, so a wrong decoding changes what the gate reads."""
    repo = tree.Repo(tmp_path)
    doc = json.loads(json.dumps(MAP))
    doc["environments"]["accented"] = dict(doc["environments"]["prod"],
                                           deploy=f"./deploy.sh {_ACCENTED}")
    _write_map(repo, doc)
    payload = {"tool_name": "PowerShell", "tool_input": {"command": command}}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(repo.main), OS="Windows_NT")
    for name in ("CREW_HOOK_DIRECT", "PYTHONUTF8", "PYTHONIOENCODING"):
        env.pop(name, None)
    proc = subprocess.run(
        [sys.executable, "-c", _UTF8_CONSOLE, *_route_argv(route)],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"), capture_output=True,
        check=False, env=env, cwd=str(repo.main), timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    err = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == want, err
    # PowerShell wraps its error text at the console width.
    assert "".join(says.split()) in "".join(err.split()), err
    assert repo.in_flight() is None
