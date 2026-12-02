"""R-34a, R-34b, R-34c: the one-way lane's command-text tripwire (`crew_oneway.py`), report-only.

R-34b adds state-file writes (redirections, head-keyed rows, the git table)
and file-tool payloads, all under the same operation, and keeps a recorded
redirection target's whitespace (F1). R-34c adds `delete-others-branch` and
`delete-others-worktree`, decided from a caller-supplied context; its path
rows run under `ntpath` and under `posixpath`.

Must-block rows (verdict `hit`, operation `hand-edit-terraform-state`), must-allow
rows (verdict `clear`, including the known false negatives pinned so the ticket
that covers them sees the row flip), could-not-tell rows, the pinned known
over-reports, `skip_options` and reader unit rows, helper pins on
`crew_gitallow` and `crew_guards`, the binding of the emitted name to its
one-way row in the policy table, the inertness checks, and the in-file
MUTATIONS: weakened copies of the module, each of which must turn a named case
red (R-01/R-33's pattern; the shared `sabotage*.py` files are review harness
and wait for the ticket that lets a verdict refuse).

Nothing here touches real config: the module is pure string work, and the
import check runs in a subprocess with cwd and HOME on throwaway directories.
"""
import ast
import json
import ntpath
import os
import posixpath
import random
import subprocess
import sys
import time
import types

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_gitallow
import crew_guards
import crew_never
import crew_oneway
import crew_policy
import scope_guard

SCRIPTS = os.path.dirname(os.path.abspath(crew_oneway.__file__))
PLUGIN = os.path.dirname(os.path.dirname(SCRIPTS))
MODULE = os.path.join(SCRIPTS, "crew_oneway.py")
ME = os.path.abspath(__file__)
OP = crew_oneway.TF_STATE
BR = crew_oneway.BRANCH
WT = crew_oneway.WORKTREE
# pylint: disable=protected-access
# pylint: disable=too-many-lines  # over 3400 after R-34c review 4; MUTATIONS finds cases in globals()


def source():
    with open(MODULE, encoding="utf-8") as handle:
        return handle.read()


def run(mod, command, shell="bash", ctx=None):
    return mod.judge(command, shell, ctx)


def rules(result):
    return [f["rule"] for f in result["findings"]]


def _ops(op):
    return [op] if op else []


def assert_hit(mod, command, rule=None, shell="bash", op=OP, ctx=None):
    result = run(mod, command, shell, ctx)
    assert result["verdict"] == "hit", (command, result)
    assert result["operations"] == _ops(op), (command, result)
    if rule is not None:
        assert rule in rules(result), (command, result)
    return result


def assert_clear(mod, command, shell="bash", ctx=None):
    result = run(mod, command, shell, ctx)
    assert result["verdict"] == "clear", (command, result)
    assert result["operations"] == [], (command, result)
    return result


def assert_cnt(mod, command, rule=None, shell="bash", op=OP, ctx=None):
    result = run(mod, command, shell, ctx)
    assert result["verdict"] == "could-not-tell", (command, result)
    assert result["operations"] == _ops(op), (command, result)
    if rule is not None:
        assert rule in rules(result), (command, result)
    return result


# --- R-34c contexts: paths built through the path module under test (C6) ---------------------

OWN_BRANCHES = ["worktree-R-34", "feat/r-34-x"]


def _p(pathmod, *parts):
    return pathmod.join("C:\\" if pathmod is ntpath else "/", *parts)


def _without(ctx, key):
    return {k: v for k, v in ctx.items() if k != key}


def own(pathmod=os.path):
    """The default context `OWN`: cwd /w/r34, which is the one own worktree."""
    w34 = _p(pathmod, "w", "r34")
    return {"cwd": w34, "own_branches": list(OWN_BRANCHES), "own_worktrees": [w34]}


CONTEXTS = {
    "OWN": own,
    "OTHER": lambda p: dict(own(p), cwd=_p(p, "other", "repo")),
    "R34X": lambda p: dict(own(p), cwd=_p(p, "w", "r34x")),
    "SUB": lambda p: dict(own(p), cwd=_p(p, "w", "r34", "plugin", "crew")),
    "NO_CWD": lambda p: _without(own(p), "cwd"),
    "NO_WORKTREES": lambda p: _without(own(p), "own_worktrees"),
    "BRANCHES_STR": lambda p: dict(own(p), own_branches="worktree-R-34"),
    "EMPTY": lambda p: {},
    "NONE": lambda p: None,
}


def ctx_of(name, pathmod=os.path):
    return CONTEXTS[name](pathmod)


# --- the tables ------------------------------------------------------------------------------

# (shell, command, rule)
MUST_BLOCK = (
    ("bash", "terraform state rm aws_s3_bucket.x", "tf-state-write"),
    ("bash", "terraform state mv a b", "tf-state-write"),
    ("bash", "terraform state push x.tfstate", "tf-state-write"),
    ("bash", "terraform state replace-provider a b", "tf-state-write"),
    ("bash", "tofu state rm x", "tf-state-write"),
    ("bash", "terraform -chdir=infra state rm x", "tf-state-write"),
    ("bash", "terragrunt state rm x", "tf-state-write"),
    ("bash", "terragrunt run -- state rm x", "tf-state-write"),
    ("bash", "terragrunt run-all state rm x", "tf-state-write"),
    ("bash", "terragrunt exec -- terraform state rm x", "tf-state-write"),
    ("bash", "terraform import aws_s3_bucket.x b", "tf-import"),
    ("bash", "terraform taint x", "tf-taint"),
    ("bash", "terraform untaint x", "tf-untaint"),
    ("bash", "terraform force-unlock 123", "tf-force-unlock"),
    ("bash", "terraform refresh", "tf-refresh"),
    ("bash", "TF_LOG=1 terraform state rm x", "tf-state-write"),
    ("bash", "env TF_LOG=1 terraform state rm x", "tf-state-write"),
    ("bash", "exec -- terraform state rm x", "tf-state-write"),
    ("powershell", "terraform.exe state rm x", "tf-state-write"),
    ("bash", "command terraform state rm x", "tf-state-write"),
    ("bash", "time terraform state rm x", "tf-state-write"),
    ("bash", "cd infra && terraform state rm x", "tf-state-write"),
    ("bash", "if true; then terraform state rm x; fi", "tf-state-write"),
    ("bash", "for d in a; do terraform state rm x; done", "tf-state-write"),
    ("bash", "! terraform state rm x", "tf-state-write"),
    ("bash", "if terraform state rm x; then :; fi", "tf-state-write"),
    ("bash", "terraform state rm x &> log.txt", "tf-state-write"),
    # A12: an unknown option that may have swallowed the subcommand.
    ("bash", "terragrunt --unknown-flag state rm x", "tf-state-write"),
    ("bash", "terragrunt --unknown-flag import aws_s3_bucket.x b", "tf-import"),
    ("bash", "terragrunt run --unknown-flag state rm x", "tf-state-write"),
    ("bash", "terraform -unknown state rm x", "tf-state-write"),
    # A12: an unknown option that may have swallowed terragrunt's exec.
    ("bash", "terragrunt --unknown-flag exec -- terraform state rm x", "tf-state-write"),
    ("bash", "terragrunt --unknown-flag exec terraform state rm x", "tf-state-write"),
    ("bash", "terragrunt --log-disable exec -- terraform state rm x", "tf-state-write"),
    # rev 4: the `end` reading lands on `state rm x`.
    ("bash", "terragrunt --unknown-flag exec --other terraform state rm x", "tf-state-write"),
    # PowerShell's all-streams redirections are lifted whole, `*` included.
    ("powershell", "terraform *>&1 state rm x", "tf-state-write"),
    ("powershell", "terraform *> out.txt state rm x", "tf-state-write"),
    ("powershell", "terraform *>> out.txt state rm x", "tf-state-write"),
    ("powershell", "terraform state rm x *>&1", "tf-state-write"),
    ("bash", "terraform >&1 state rm x", "tf-state-write"),
    # round 4: an fd copy's operand is a whole word, so `>&2list` writes the
    # file `2list` and the command is `terraform state rm x.y`.
    ("bash", "terraform state >&2list rm x.y", "tf-state-write"),
    ("bash", "terraform state >&2foo rm x.y", "tf-state-write"),
    ("bash", "terraform state >&-list rm x.y", "tf-state-write"),
    ("bash", 'terraform state >&2"list" rm x.y', "tf-state-write"),
    ("bash", "terraform state 2>&1list rm x.y", "tf-state-write"),
    # round 5: a quoted empty word is the here-string's operand, so `state`
    # is not; a quoted operand with a space in it is one operand.
    ("bash", 'terraform <<< "" state rm x', "tf-state-write"),
    ("bash", "terraform <<< '' state rm x", "tf-state-write"),
    ("bash", 'terraform > "" state rm x', "tf-state-write"),
    ("bash", 'terraform <<< "a b" state rm x', "tf-state-write"),
    ("bash", "terraform <<< 'a b c' state rm x", "tf-state-write"),
    # round 5: a comment is not an argument, so its -help exempts nothing.
    ("bash", "terraform state rm x # -help", "tf-state-write"),
    ("bash", "terraform state rm x #--help", "tf-state-write"),
    ("bash", "terraform state rm x > out.txt # -h", "tf-state-write"),
    ("bash", "cd infra && terraform import a b # -help", "tf-import"),
    ("powershell", "terraform state rm x # -help", "tf-state-write"),
    # round 6: an escaped quote closes nothing, and a quote that opens inside
    # the word is followed too, so `b"` is the operand's end, not a subcommand.
    ("bash", r'terraform <<< "a\" b" state rm x', "tf-state-write"),
    ("bash", 'terraform <<< a" b" state rm x', "tf-state-write"),
    ("bash", "terraform <<< a' b' state rm x", "tf-state-write"),
    ("bash", r"terraform <<< a\ b state rm x", "tf-state-write"),
    ("bash", r'terraform > "a\"b c" state rm x', "tf-state-write"),
    ("powershell", 'terraform *> "a`" b" state rm x', "tf-state-write"),
    ("bash", 'terraform state rm x >"a>b"', "tf-state-write"),
    # R-34b (B3): a redirection into a state word, whatever the head.
    ("bash", "echo {} > terraform.tfstate", "tfstate-redirect"),
    ("bash", "echo {} >terraform.tfstate", "tfstate-redirect"),
    ("bash", "echo {}>terraform.tfstate", "tfstate-redirect"),
    ("bash", "echo {} >>terraform.tfstate", "tfstate-redirect"),
    ("bash", "echo {} 1>terraform.tfstate", "tfstate-redirect"),
    ("bash", "echo {} >| terraform.tfstate", "tfstate-redirect"),
    ("bash", "echo {} &> terraform.tfstate", "tfstate-redirect"),
    ("bash", "terraform show -json &> terraform.tfstate", "tfstate-redirect"),
    ("bash", "terraform show -json > terraform.tfstate", "tfstate-redirect"),
    # a known over-report (the backup idiom), pinned here.
    ("bash", "terraform state pull > backup.tfstate", "tfstate-redirect"),
    ("bash", "cd infra && echo {} > envs/prod/terraform.tfstate", "tfstate-redirect"),
    ("powershell", "echo x *> terraform.tfstate", "tfstate-redirect"),
    ("powershell", "echo x > terraform.tfstate", "tfstate-redirect"),
    # the state-word test runs before the expansion test.
    ("bash", 'cat x.json > "$D/terraform.tfstate"', "tfstate-redirect"),
    # review round 1: a target built from quoted and unquoted parts.
    ("bash", 'echo x > terra"form.tf"state', "tfstate-redirect"),
    ("bash", "echo x > 'terraform'.tfstate", "tfstate-redirect"),
    # R-34b (B5): a state word after a writing head.
    ("bash", "rm terraform.tfstate", "tfstate-remove"),
    ("bash", "rm -f envs/prod/terraform.tfstate.backup", "tfstate-remove"),
    ("bash", "rm -rf terraform.tfstate.d", "tfstate-remove"),
    ("bash", "sudo rm terraform.tfstate", "tfstate-remove"),
    ("bash", "mv a.tfstate b.tfstate", "tfstate-move"),
    ("bash", "cp fixed.json terraform.tfstate", "tfstate-overwrite"),
    ("bash", "sed -i s/a/b/ terraform.tfstate", "tfstate-inplace"),
    ("bash", "perl -pi -e s/a/b/ terraform.tfstate", "tfstate-inplace"),
    ("bash", "jq . x.json | tee terraform.tfstate", "tfstate-write"),
    ("bash", "aws s3 cp state.json s3://b/env/terraform.tfstate", "tfstate-remote"),
    ("bash", "aws s3 rm s3://b/env/terraform.tfstate", "tfstate-remote"),
    ("bash", "gsutil rm gs://b/terraform.tfstate", "tfstate-remote"),
    ("powershell", "Remove-Item terraform.tfstate", "tfstate-remove"),
    ("powershell", "Set-Content terraform.tfstate x", "tfstate-write"),
    ("bash", "terragrunt exec -- rm terraform.tfstate", "tfstate-remove"),
    # review round 1: terragrunt's `--` is not the inner command's.
    ("bash", "terragrunt exec -- sed -i s/a/b/ terraform.tfstate", "tfstate-inplace"),
    ("bash", "sed -i -- s/a/b/ terraform.tfstate", "tfstate-inplace"),
    ("bash", "aws s3 cp -- x s3://b/terraform.tfstate", "tfstate-remote"),
    # R-34b (B6): the git table, state words after the subcommand.
    ("bash", "git rm terraform.tfstate", "tfstate-git-remove"),
    # a known over-report (`--cached` keeps the file), pinned here.
    ("bash", "git rm --cached terraform.tfstate", "tfstate-git-remove"),
    ("bash", "git -C infra rm terraform.tfstate", "tfstate-git-remove"),
    ("bash", "git mv terraform.tfstate old.tfstate", "tfstate-git-move"),
    ("bash", "git checkout -- terraform.tfstate", "tfstate-git-overwrite"),
    ("bash", "git restore terraform.tfstate", "tfstate-git-overwrite"),
    # review round 2 (B1, B5): after `--` the whole word is a positional.
    ("bash", "cp src -- -name.tfstate.bak=notes.txt", "tfstate-overwrite"),
    ("bash", "rm -- -name.tfstate.bak=notes.txt", "tfstate-remove"),
    ("bash", "git rm -- -name.tfstate.bak=notes.txt", "tfstate-git-remove"),
    # review round 2: the raw pass joins a word's quoted parts, and reads a
    # write target with its escapes taken out.
    ("bash", 'rm terra"form.tf"state > /dev/null', "tfstate-remove"),
    ("bash", r"echo x > terraform.tfstat\e", "tfstate-redirect"),
    ("powershell", "echo x > terraform.tfstat`e", "tfstate-redirect"),
    # F2 (allow-list): a `#` ends its line only after safe text. Each of
    # these runs the terraform command, and each is read as main reads it.
    ("bash", "echo ok # x\nterraform state rm x", "tf-state-write"),
    ("powershell", "echo ok # x\rterraform state rm x", "tf-state-write"),
    ("bash", "echo a#b; terraform state rm x", "tf-state-write"),
    ("powershell", "echo a#b; terraform state rm x", "tf-state-write"),
    ("bash", 'git commit -m "a # b"; terraform state rm x', "tf-state-write"),
    ("bash", r"echo a\ #b; terraform state rm x", "tf-state-write"),
    ("powershell", "echo ok <# c #> ; terraform state rm x", "tf-state-write"),
    ("powershell", "echo ok <#c#>; terraform state rm x", "tf-state-write"),
    ("powershell", "echo ok <# a\n# b\n#> ; terraform state rm x", "tf-state-write"),
    ("bash", 'echo "$(echo "a # b")"; terraform state rm x', "tf-state-write"),
    ("powershell", 'echo "$(echo "a # b")"; terraform state rm x', "tf-state-write"),
    ("bash", 'echo "`echo "a # b"`"; terraform state rm x', "tf-state-write"),
    ("bash", r"echo $'a\'b # c'; terraform state rm x", "tf-state-write"),
    ("bash", 'gh pr create --body "$(printf "fixes #12")"; terraform state rm x',
     "tf-state-write"),
    ("bash", 'echo "${X:-"a # b"}"; terraform state rm x', "tf-state-write"),
    ("powershell", "echo ${a # b}; terraform state rm x", "tf-state-write"),
    ("powershell", "echo @'\na # b\n'@; terraform state rm x", "tf-state-write"),
    ("powershell", "echo \u201ca # b\u201d; terraform state rm x", "tf-state-write"),
    ("bash", r"echo a\>#b; terraform state rm x", "tf-state-write"),
    # the approver's three classes (comment 52770): an escaped separator
    # glued to the `#`, whitespace Python splits on and the shell does not,
    # and a declined `#` that holds a quote.
    ("bash", r"echo a\;#b; terraform state rm x", "tf-state-write"),
    ("bash", r"echo a\&#b; terraform state rm x", "tf-state-write"),
    ("bash", r"echo a\|#b; terraform state rm x", "tf-state-write"),
    ("powershell", "echo a`;#b; terraform state rm x", "tf-state-write"),
    ("powershell", "echo a`|#b; terraform state rm x", "tf-state-write"),
    ("powershell", "echo a\x1f#b; terraform state rm x", "tf-state-write"),
    ("powershell", "echo a\x1c#b; terraform state rm x", "tf-state-write"),
    ("bash", "echo a\u00a0#b; terraform state rm x", "tf-state-write"),
    ("bash", "echo a\x0c#b; terraform state rm x", "tf-state-write"),
    ("bash", "echo a\x0b#b; terraform state rm x", "tf-state-write"),
    ("bash", "echo a\u3000#b; terraform state rm x", "tf-state-write"),
    ("bash", "echo a\\  # it's\necho 'x # y'; terraform state rm x", "tf-state-write"),
    ("powershell", "echo a`  # it's\necho 'x # y'; terraform state rm x", "tf-state-write"),
)

# (shell, command)
MUST_ALLOW = (
    ("bash", "terraform state list"),
    ("bash", "terraform state show x"),
    ("bash", "terraform state pull"),
    ("bash", "terraform state rm -help"),
    ("bash", "terraform import -h"),
    ("bash", "terraform plan"),
    ("bash", "terraform apply"),
    ("bash", "terraform init"),
    ("bash", "terraform output"),
    # head precedence: the message is text after a `git` head (defect 1).
    ("bash", 'git add . && git commit -m "never terraform state rm"'),
    ("bash", 'git commit -m "fix terraform state rm docs"'),
    ("bash", "echo terraform state rm x"),
    # redirections lifted before the head is read (defect 2).
    ("bash", "terraform state list 2>&1"),
    ("bash", "terraform state list >| out.txt"),
    ("bash", "terraform state list > out.txt"),
    ("powershell", "terraform state list 2>&1"),
    ("powershell", "terraform state list *>&1"),
    ("powershell", "terraform state list *> out.txt"),
    # round 4: an fd copy that ends its word is still dropped.
    ("bash", "terraform state >&2 list rm x"),
    ("bash", "(terraform state list >&2)"),
    ("bash", "terraform state list >&2; ls"),
    ("bash", 'bash -c "terraform state list >&2" | tee log'),
    ("bash", "terraform state list >&out.txt"),
    # A12 and A13.
    ("bash", "terragrunt --unknown-flag state list"),
    ("bash", "terragrunt --working-dir state plan"),
    ("bash", "terragrunt --unknown-flag=1 plan"),
    ("bash", "terragrunt --non-interactive plan"),
    ("bash", "terragrunt --unknown-flag exec -- terraform state list"),
    ("bash", "terragrunt exec --unknown-flag -- terraform state list"),
    ("bash", "terragrunt exec -- terraform state list"),
    ("bash", "terragrunt exec ls"),
    ("bash", "terraform -unknown exec plan"),
    # round 5: the comment is dropped, the command before it still reads.
    ("bash", "terraform state list # rm x"),
    ("bash", "terraform state rm -help # why"),
    ("bash", "terraform plan > out.txt # state rm x"),
    # a quoted `#` is an argument, so the accepted help exemption holds.
    ("bash", 'terraform state rm x "#" -help'),
    ("bash", 'terraform state list <<< ""'),
    ("bash", 'terraform state list <<< "a b"'),
    # round 6: the escaped space makes `x state` one operand, so the shell
    # runs `terraform rm y`.
    ("bash", r"terraform <<< x\ state rm y"),
    ("bash", r'terraform state list <<< "a\" b"'),
    ("bash", 'terraform state list >"a>b"'),
    # R-34b: reading a state file, or a redirection that is not a write.
    ("bash", "cat terraform.tfstate"),
    ("bash", "cat < terraform.tfstate"),
    ("bash", "jq .serial terraform.tfstate"),
    ("bash", "jq . terraform.tfstate > out.json"),
    ("bash", "cp terraform.tfstate /tmp/inspect.json"),
    ("bash", "aws s3 cp s3://b/env/terraform.tfstate state.json"),
    ("bash", "ls *.tfstate"),
    ("bash", "echo terraform.tfstate"),
    ("bash", "echo x > notes.txt"),
    ("bash", "echo x >notes.txt"),
    ("bash", "echo x > $OUT"),
    ("bash", "cat terraform.tfstate 2>&1"),
    ("bash", "cat terraform.tfstate >&2"),
    ("bash", "cat <<< terraform.tfstate"),
    # R-34b: head precedence, a terraform head reads its own table only.
    ("bash", "terraform show terraform.tfstate"),
    ("bash", "terraform plan -state=terraform.tfstate"),
    # R-34b: git reads.
    ("bash", "git status terraform.tfstate"),
    ("bash", "git diff terraform.tfstate"),
    ("bash", "git log -- terraform.tfstate"),
    ("bash", "git add terraform.tfstate"),
    ("bash", "git show HEAD:terraform.tfstate"),
    ("bash", 'git commit -m "stop tracking terraform.tfstate"'),
    ("bash", 'git commit --message="drop terraform.tfstate"'),
    # the plain pass: nothing is lifted from inside the quotes.
    ("bash", 'git commit -m "a > terraform.tfstate"'),
    ("bash", 'echo "a>terraform.tfstate"'),
    # review round 1 (B5): every word after `--` is a positional.
    ("bash", "cat -- -report.tfstate"),
    ("bash", "git diff -- -report.tfstate"),
    ("bash", "terragrunt exec -- cat -- -report.tfstate"),
    ("bash", "cat -- -name.tfstate.bak=notes.txt"),
    # F2 (R-34a review round 7 follow-up): after safe text, a `#` comments
    # out the rest of its line, separators included.
    ("bash", "echo ok # x; terraform state rm x"),
    ("powershell", "echo ok # x; terraform state rm x"),
    ("powershell", "echo ok # x <# y; terraform state rm x"),
    ("bash", "echo ok # a\necho b # c; terraform state rm x"),
    ("bash", "# terraform state rm x"),
)

# Known false negatives (Risks): terragrunt's `stack run` and `graph` run
# terraform but are not unwrapped here. Pinned clear so the later ticket that
# covers them sees the row flip.
KNOWN_FALSE_NEGATIVES = (
    "terragrunt stack run state rm x",
    "terragrunt stack run -- state rm x",
    "terragrunt graph state rm x",
)

# R-34b known false negatives (B6, B7, Risks), pinned clear: (shell, command).
STATE_FALSE_NEGATIVES = (
    ("bash", "cp terraform.tfstate backup/"),
    ("powershell", "Copy-Item -Destination terraform.tfstate -Path x"),
    ("bash", "git -C terraform.tfstate.d rm x"),
    ("bash", "rm $F"),
)

# (command, rule)
COULD_NOT_TELL = (
    ("terraform state $SUB x", "tf-state-unseen"),
    ("terraform state", "tf-state-unseen"),
    ("terraform $OP x", "tf-sub-unseen"),
    ("terraform state list >", "redirect-target-unseen"),
    # A7 under a non-terraform head: accepted while inert.
    ("ls >", "redirect-target-unseen"),
    ("terraform -unknown exec", "tf-sub-unseen"),
    # accepted over-reports (rev 4): the option swallows the one word.
    ("terragrunt --log-disable plan", "tf-sub-unseen"),
    ("terragrunt -unknown plan", "tf-sub-unseen"),
    # A13.
    ("terragrunt exec --unknown-flag terraform state rm x", "tg-exec-unseen"),
    ("terragrunt --unknown-flag exec --other terraform plan", "tg-exec-unseen"),
    ("terragrunt exec --unknown-flag ls", "tg-exec-unseen"),
    # A5: `>& file` is not protected, so it leaves a dangling `>`.
    ("terraform state list >& out.txt", "redirect-target-unseen"),
    # round 4: an unknown option may have swallowed a subcommand crew cannot read.
    ("terraform --unknown $SUB x", "tf-sub-unseen"),
    ("terragrunt --unknown-flag $SUB x", "tf-sub-unseen"),
    ("terragrunt run --unknown-flag $SUB x", "tf-sub-unseen"),
    # round 5: a quoted target the segment never closes is unseen (the `;`
    # inside the quotes cut the segment: quote-blind).
    ('terraform <<< "a; b" state rm x', "redirect-target-unseen"),
    ('terraform state list > "a b', "redirect-target-unseen"),
    # round 5: everything after the head is a comment.
    ("terraform # state rm x", "tf-sub-unseen"),
    ("terraform state list > # out.txt", "redirect-target-unseen"),
    # round 6: a quote opened inside the target and never closed.
    ("terraform <<< it's state list", "redirect-target-unseen"),
    (r'terraform state list > "a\"', "redirect-target-unseen"),
    # R-34b: a state word under a head crew does not list, or only as an
    # option value under a read head, or an unexpanded write target.
    ("chmod 600 terraform.tfstate", "tfstate-head-unseen"),
    ("sed -n p terraform.tfstate", "tfstate-head-unseen"),
    ("$CMD terraform.tfstate", "tfstate-head-unseen"),
    ("git stash push terraform.tfstate", "tfstate-git-unseen"),
    ("git diff --output=terraform.tfstate", "tfstate-option-value"),
    ("cat --x=terraform.tfstate", "tfstate-option-value"),
    ("jq '.serial=5' terraform.tfstate > $T", "tfstate-redirect-unseen"),
    # review round 1 (B3): the state word is a lifted input target.
    ("cat < terraform.tfstate > $OUT", "tfstate-redirect-unseen"),
    # review round 1 (B5): after `--`, `-i` is sed's program, not an option.
    ("sed -- -i terraform.tfstate", "tfstate-head-unseen"),
)

# Known over-reports pinned as hits (Risks).
KNOWN_OVER_REPORTS = (
    ("terragrunt --unknown-flag refresh plan", "tf-refresh"),
    # quote-blind raw pass: the `;` inside the message cuts the segment.
    ('git add . && git commit -m "x; terraform state rm y"', "tf-state-write"),
    # R-34b: a backup copy next to the state file reads as an overwrite.
    ("cp terraform.tfstate terraform.tfstate.bak", "tfstate-overwrite"),
    # F2: text outside the allow-list before the `#` keeps main's reading,
    # where a comment stops only its own segment (bash runs no terraform).
    ('echo "$(date)" # x; terraform state rm x', "tf-state-write"),
)

# Known over-reports pinned as could-not-tell (B11): the parent spec's
# "known false positive" is could-not-tell on main, not hit. The raw
# reader's target `terraform.tfstate"` opens a quote the segment never
# closes, so the operator dangles.
KNOWN_OVER_REPORTS_CNT = (
    ('git add . && git commit -m "a > terraform.tfstate"', "redirect-target-unseen"),
)


@pytest.mark.parametrize("shell,command,rule", MUST_BLOCK)
def test_must_block(shell, command, rule):
    assert_hit(crew_oneway, command, rule, shell)


@pytest.mark.parametrize("shell,command", MUST_ALLOW)
def test_must_allow(shell, command):
    assert_clear(crew_oneway, command, shell)


@pytest.mark.parametrize("command", KNOWN_FALSE_NEGATIVES)
def test_known_false_negatives_are_pinned_clear(command):
    assert_clear(crew_oneway, command)


@pytest.mark.parametrize("command,rule", COULD_NOT_TELL)
def test_could_not_tell(command, rule):
    assert_cnt(crew_oneway, command, rule)


@pytest.mark.parametrize("command,rule", KNOWN_OVER_REPORTS)
def test_known_over_reports_are_pinned_hits(command, rule):
    assert_hit(crew_oneway, command, rule)


@pytest.mark.parametrize("command,rule", KNOWN_OVER_REPORTS_CNT)
def test_known_over_reports_are_pinned_could_not_tell(command, rule):
    assert_cnt(crew_oneway, command, rule)


@pytest.mark.parametrize("shell,command", STATE_FALSE_NEGATIVES)
def test_state_false_negatives_are_pinned_clear(shell, command):
    assert_clear(crew_oneway, command, shell)


# (word, kind): B1, the state word.
STATE_WORDS = (
    ("terraform.tfstate", "word"),
    ("envs/prod/terraform.tfstate.backup", "word"),
    ("terraform.tfstate.d", "word"),
    ("terraform.tfstate.d/", "word"),
    ("infra\\TERRAFORM.TFSTATE", "word"),
    ("*.tfstate", "word"),
    ('"terraform.tfstate"', "word"),
    ("s3://b/env/terraform.tfstate", "word"),
    ("HEAD:terraform.tfstate", "word"),
    ("--output=terraform.tfstate", "option"),
    ("-state=x/terraform.tfstate", "option"),
    ("docs/tfstate-notes.md", None),
    ("terraform.tfstatex", None),
    ("terraform.tfstate/x.json", None),
    ("--output=out.json", None),
)


@pytest.mark.parametrize("word,kind", STATE_WORDS)
def test_the_state_word(word, kind):
    assert crew_oneway._state_kind(word) == kind


def test_a_tie_keeps_the_earlier_reading():
    result = assert_cnt(crew_oneway, "terragrunt --unknown-flag state")
    assert rules(result) == ["tf-state-unseen"]


LONG = 4000
# Linear time is checked by growth, not by an absolute budget: a 2.0 s budget
# at 4000 repeats failed on CI's Linux 3.12 job with 16 xdist workers (4.75 to
# 7.05 s for a linear reading that takes under 1 s here), because a loaded
# runner slows every run. Four times the input takes about four times as long
# when the reading is linear and about sixteen times when it is quadratic
# (measured, R-34c fix round 1: 3.9-4.2x linear, 12.6-15.4x with C14's window
# removed); GROWTH_LIMIT sits between. Each size keeps the best of
# GROWTH_REPEATS interleaved runs, so a load spike in one run does not count
# and a steady load slows both sizes alike.
# Fix round 6: a steady load does not slow both sizes alike under
# `-n 16 --dist worksteal` (CI run 44763389963, Linux 3.12: 11.1x, 10.5x and
# 9.6x on three linear rows, all green serially here), so every test that
# times a growth carries `@pytest.mark.wallclock` and runs in CI's serial
# wallclock step, the bound unchanged (`TIMED_CASES`,
# `test_every_growth_check_is_wallclock`).
GROWTH_SMALL, GROWTH_BIG = LONG // 16, LONG // 4
GROWTH_LIMIT = 8.0
GROWTH_REPEATS = 3


def _growth(judge_at, small=GROWTH_SMALL, big=GROWTH_BIG):
    """How many times longer `judge_at(big)` takes than `judge_at(small)`,
    best run against best run."""
    best = {small: float("inf"), big: float("inf")}
    for _ in range(GROWTH_REPEATS):
        for size in best:
            started = time.perf_counter()
            judge_at(size)
            best[size] = min(best[size], time.perf_counter() - started)
    return best[big] / max(best[small], 1e-6)


def assert_grows_linearly(judge_at, small=GROWTH_SMALL, big=GROWTH_BIG):
    growth = _growth(judge_at, small, big)
    assert growth < GROWTH_LIMIT, f"{big / small:.0f}x the input took {growth:.1f}x"


def assert_linear(mod, make, ctx=None):
    assert_grows_linearly(lambda size: run(mod, make(size), ctx=ctx))


# Quadratic reading took 3.9 s at 2000 repeats in review round 3; each row is
# built at any repeat count, its verdict read at LONG.
LONG_COMMANDS = (
    (lambda n: "echo " + "--unknown exec " * n + "terraform state rm x", "clear"),
    (lambda n: "terragrunt " + "--unknown exec " * n + "terraform state rm x", "hit"),
    (lambda n: "terragrunt " + "--unknown state " * n + "rm x", "hit"),
    (lambda n: "terragrunt " + "exec --unknown " * n + "terraform plan", "could-not-tell"),
    (lambda n: "terraform " + "-x " * n + "state list", "clear"),
    # R-34b: a head-keyed row at every exec start is judged in constant time.
    (lambda n: "terragrunt " + "exec -- cp " * n + "terraform.tfstate", "hit"),
    # the first git's subcommand is `exec` (unlisted): could-not-tell.
    (lambda n: "terragrunt " + "exec -- git " * n + "rm terraform.tfstate " + "-x " * n,
     "could-not-tell"),
    (lambda n: "terragrunt " + "exec -- aws " * n + "terraform.tfstate " + "-x " * n,
     "could-not-tell"),
)


@pytest.mark.wallclock
@pytest.mark.parametrize("make,verdict", LONG_COMMANDS,
                         ids=[str(n) for n in range(len(LONG_COMMANDS))])
def test_a_long_command_is_judged_in_linear_time(make, verdict):
    assert run(crew_oneway, make(LONG))["verdict"] == verdict
    assert_linear(crew_oneway, make)


# R-34c: every git start reads at most GIT_WINDOW words after its subcommand
# (C14), so a chain of git deletes stays linear. The first row is the spec's:
# the shell builtin `exec` before each `git` (a head prefix), an `exec` start
# at every `git`; the third strips a long run of prefixes at every start.
GIT_LONG_COMMANDS = (
    (lambda n: "terragrunt exec -- " + "exec git branch -D a " * n, "hit"),
    (lambda n: "terragrunt " + "exec -- git branch -D a " * n, "hit"),
    (lambda n: "terragrunt exec -- " + "exec " * n + "git branch -D a", "hit"),
    (lambda n: "git branch -D " + "worktree-R-34 " * n, "could-not-tell"),
    (lambda n: "git worktree remove " + "-f " * n + "/w/r35", "could-not-tell"),
    # fix round 2: every `exec` start strips its prefixes down to one git head
    # whose globals are long, so that head is read once, not once per start.
    (lambda n: "terragrunt exec -- " + "exec " * n + "git " + "-c a.b=c " * n
     + "branch -D feature-x", "hit"),
    # fix round 3: a stack of relative `-C x` is joined once, not re-normalised
    # at each `-C` (that was quadratic in the path's length).
    (lambda n: "git " + "-C x " * n + "branch -D feature-x", "hit"),
    # fix round 4: so is a stack of values that may reset the path and do not
    # (a colon in a relative component on POSIX, the same drive on Windows).
    (lambda n: "git " + "-C a:b " * n + "branch -D feature-x", "hit"),
)


@pytest.mark.wallclock
@pytest.mark.parametrize("make,verdict", GIT_LONG_COMMANDS,
                         ids=[str(n) for n in range(len(GIT_LONG_COMMANDS))])
@pytest.mark.parametrize("ctx", ["OWN", "NONE"])
def test_a_long_git_command_is_judged_in_linear_time(make, verdict, ctx):
    got = run(crew_oneway, make(LONG), ctx=ctx_of(ctx))["verdict"]
    assert got == (verdict if ctx == "OWN" else "could-not-tell")
    assert_linear(crew_oneway, make, ctx_of(ctx))


@pytest.mark.parametrize("repeat", [1, 100, 300, 2000])
def test_a_long_exec_chain_gives_a_verdict(repeat):
    assert_hit(crew_oneway, "terragrunt exec -- " * repeat + "terraform state rm x",
               "tf-state-write")
    assert_clear(crew_oneway, "terragrunt exec -- " * repeat + "terraform state list")
    assert_cnt(crew_oneway, "terragrunt exec --unknown-flag " * repeat + "terraform plan",
               "tg-exec-unseen")


def test_git_reads_a_window_of_its_globals():
    """Review round 2: a git start reads its globals, not the rest of the
    command, so chained `terragrunt exec -- git` starts stay linear."""
    words = ["git", "-C", "d", "rm", "x"] + ["y"] * 10000
    args, split = crew_oneway._git_args(crew_oneway._StateWords(words), 0)
    assert split == 2 and len(args) < 64
    words = ["git"] + ["-x"] * 100 + ["rm", "terraform.tfstate"]
    args, split = crew_oneway._git_args(crew_oneway._StateWords(words), 0)
    assert split == 100 and crew_gitallow.subcommand(args) == "rm"
    assert_hit(crew_oneway, " ".join(words), "tfstate-git-remove")


def test_one_finding_per_segment():
    result = run(crew_oneway, "terragrunt --unknown-flag state rm x")
    assert len(result["findings"]) == 1


def test_a_dangling_operator_does_not_hide_a_hit():
    # A7: a hit in the segment wins; A14: one finding per segment.
    result = run(crew_oneway, "terraform state rm x >")
    assert result["verdict"] == "hit"
    assert rules(result) == ["tf-state-write"]
    assert len(result["findings"]) == 1


def test_a_dangling_operator_gives_one_finding_per_segment():
    result = run(crew_oneway, "terraform state $SUB x >")
    assert rules(result) == ["redirect-target-unseen"]
    assert len(result["findings"]) == 1


# A trailing digit belongs to the word unless it starts one (bash reads
# `list2>&1` as the word `list2` and the operator `>&1`).
@pytest.mark.parametrize("command", ["terraform state list2>&1", "terraform state list2>out.txt",
                                     "terraform state rm2>&1"])
def test_a_digit_glued_to_a_word_stays_in_the_word(command):
    assert_hit(crew_oneway, command, "tf-state-write")


def test_a_marker_character_in_the_command_is_not_an_operator():
    assert_hit(crew_oneway, "terraform state \x01name list show > out.txt", "tf-state-write")
    assert_hit(crew_oneway, "terraform state \x02x > out.txt", "tf-state-write")


def test_findings_name_rule_operation_and_place_only():
    result = run(crew_oneway, "cd infra && terraform state rm aws_s3_bucket.x > out.txt")
    for finding in result["findings"]:
        assert set(finding) == {"verdict", "rule", "operation", "pass", "command", "word"}
        assert finding["word"] is None or isinstance(finding["word"], int)


def test_context_does_not_change_a_terraform_row():
    """R-34c narrows R-34a's "accepted and ignored": no terraform row reads it."""
    for ctx in (None, {}, {"ownership": "own"}, "x", 1, own()):
        assert_clear(crew_oneway, "terraform state list", ctx=ctx)
        assert run(crew_oneway, "terraform state rm x", ctx=ctx)["verdict"] == "hit"


# --- R-34c: branch and worktree deletes ------------------------------------------------------

DEL = "branch-delete-other"
WDEL = "worktree-remove-other"

# (shell, command, operation, rule, context)
GIT_BLOCK = (
    ("bash", "git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "git branch -d feature-x", BR, DEL, "OWN"),
    ("bash", "git branch --delete feature-x", BR, DEL, "OWN"),
    ("bash", "git branch --del feature-x", BR, DEL, "OWN"),
    ("bash", "git branch -fD feature-x", BR, DEL, "OWN"),
    ("bash", "git branch -D worktree-R-34 feature-x", BR, DEL, "OWN"),
    ("bash", "git -C x branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "git -c core.x=y branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "git branch -D feature-x", BR, DEL, "OTHER"),
    ("bash", "git push origin --delete feature-x", BR, DEL, "OWN"),
    ("bash", "git push --delete origin feature-x", BR, DEL, "OWN"),
    ("bash", "git push -d origin feature-x", BR, DEL, "OWN"),
    ("bash", "git push origin feature-x --delete", BR, DEL, "OWN"),
    ("bash", "git push -o ci.skip --delete origin feature-x", BR, DEL, "OWN"),
    # an attached `-o` value is not followed by one (review round 1).
    ("bash", "git push -ofoo origin :feature-x", BR, DEL, "OWN"),
    ("bash", "git push -fo ci.skip origin :feature-x", BR, DEL, "OWN"),
    ("bash", "git push origin :feature-x", BR, DEL, "OWN"),
    ("bash", "git push origin +:feature-x", BR, DEL, "OWN"),
    ("bash", "git push origin --delete refs/heads/feature-x", BR, DEL, "OWN"),
    ("bash", "git update-ref -d refs/heads/feature-x", BR, DEL, "OWN"),
    # git reads update-ref's options anywhere before `--`.
    ("bash", "git update-ref refs/heads/feature-x -d", BR, DEL, "OWN"),
    ("bash", "git update-ref -m why -d refs/heads/feature-x", BR, DEL, "OWN"),
    ("bash", "git update-ref -mwhy -d refs/heads/feature-x", BR, DEL, "OWN"),
    ("bash", "git fetch && git branch -D feature-x", BR, DEL, "OWN"),
    # a line continuation joins the delete option to its command (fix round 6).
    ("bash", "git branch \\\n-D feature-x", BR, DEL, "OWN"),
    ("powershell", "git branch `\n-D feature-x", BR, DEL, "OWN"),
    ("bash", "for b in a b; do git branch -D feature-x; done", BR, DEL, "OWN"),
    ("bash", "if true; then git branch -D feature-x; fi", BR, DEL, "OWN"),
    ("bash", "! git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "command git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "exec git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "git branch -D feature-x > out.txt", BR, DEL, "OWN"),
    ("bash", "terragrunt exec -- git branch -D feature-x", BR, DEL, "OWN"),
    # a branch option's value is the next word whatever it is (fix round 2).
    ("bash", "git branch --sort -- -D feature-x", BR, DEL, "OWN"),
    ("powershell", "git.exe branch -D feature-x", BR, DEL, "OWN"),
    # the `--` that ends exec's (command's, env's, sudo's) options (fix round 3).
    ("bash", "exec -- git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "terragrunt exec -- exec -- git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "command -- git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "env -- git branch -D feature-x", BR, DEL, "OWN"),
    ("bash", "sudo -- git worktree remove ../r35", WT, WDEL, "OWN"),
    # --no-delete clears -d's bit only, and a value is never one (fix round 3).
    ("bash", "git branch -D --no-delete feature-x", BR, DEL, "OWN"),
    ("bash", "git branch --no-delete -d feature-x", BR, DEL, "OWN"),
    ("bash", "git branch -d --sort --no-delete feature-x", BR, DEL, "OWN"),
    # a prefix or git head the raw pass may have misread is read with its
    # quotes joined, as bash runs it (fix round 4).
    ("bash", 'su"do" git branch -D feature-x > out.txt', BR, DEL, "OWN"),
    ("bash", 'g"it" branch -D feature-x > out.txt', BR, DEL, "OWN"),
    # a target the raw pass reads reliably is still a hit beside one it may
    # have misread (fix round 5).
    ("bash", 'git branch -D worktree-R-"34" feature-x > out.txt', BR, DEL, "OWN"),
    ("bash", 'git worktree remove /w/r35 /w/r"34" > out.txt', WT, WDEL, "OWN"),
    ("bash", "git worktree remove ../r35", WT, WDEL, "OWN"),
    ("bash", "git worktree remove --force /w/r35", WT, WDEL, "OWN"),
    ("bash", "git -C ../r35 worktree remove .", WT, WDEL, "OWN"),
    ("bash", "git -C .. -C r35 worktree remove .", WT, WDEL, "OWN"),
    ("bash", "git worktree list; git worktree remove ../r35", WT, WDEL, "OWN"),
    ("bash", "if true; then true; else git worktree remove ../r35; fi", WT, WDEL, "OWN"),
)

# (shell, command, operation, rule, context)
GIT_CNT = (
    # L-0949 item 3 (a must-allow row until the independent review's fixes):
    # a ref outside refs/heads/ and refs/tags/ may be a symbolic ref.
    ("bash", "git update-ref -d feature-x", BR, "branch-target-unseen", "OWN"),
    # an own name where the command does not run inside an own worktree.
    ("bash", "git branch -D worktree-R-34", BR, "branch-own-outside", "OTHER"),
    ("bash", "git branch -D worktree-R-34", BR, "branch-own-outside", "R34X"),
    ("bash", "git branch -D worktree-R-34", BR, "branch-own-outside", "NO_CWD"),
    ("bash", "git -C ../other branch -D worktree-R-34", BR, "branch-own-outside", "OWN"),
    ("bash", "git push origin --delete feat/r-34-x", BR, "branch-own-outside", "OTHER"),
    # no own list.
    ("bash", "git branch -D feature-x", BR, "branch-owner-unseen", "EMPTY"),
    ("bash", "git branch -D feature-x", BR, "branch-owner-unseen", "NONE"),
    ("bash", "git branch -D feature-x", BR, "branch-owner-unseen", "BRANCHES_STR"),
    ("bash", "git worktree remove ../r35", WT, "worktree-owner-unseen", "NO_WORKTREES"),
    # an expansion or a glob.
    ("bash", 'git branch -D "$B"', BR, "branch-target-unseen", "OWN"),
    ("powershell", "git branch -D %B%", BR, "branch-target-unseen", "OWN"),
    ("bash", "git branch -D feat*", BR, "branch-target-unseen", "OWN"),
    ("bash", 'git update-ref -d "$R"', BR, "branch-target-unseen", "OWN"),
    ("bash", "git worktree remove $W", WT, "worktree-target-unseen", "OWN"),
    ("bash", "git worktree remove ~/w/r35", WT, "worktree-target-unseen", "OWN"),
    ("bash", 'for b in $(git branch --merged); do git branch -D "$b"; done', BR,
     "branch-target-unseen", "OWN"),
    # an expanded or globbed delete operand, and an expanded word that could
    # make a command read as no delete one (fix round 7).
    ("bash", "git update-ref -d refs/h*/feature-x", BR, "branch-target-unseen", "OWN"),
    ("bash", "git push --delete origin refs/tags/$X", BR, "branch-target-unseen", "OWN"),
    ("bash", "git branch $FLAGS feature-x", BR, "branch-target-unseen", "OWN"),
    ("powershell", "git branch $flags feature-x", BR, "branch-target-unseen", "OWN"),
    ("bash", "git push origin $SPEC", BR, "branch-target-unseen", "OWN"),
    ("bash", "git update-ref $FLAGS refs/heads/feature-x", BR, "branch-target-unseen", "OWN"),
    ("bash", "git worktree rem* ../r35", WT, "worktree-target-unseen", "OWN"),
    ("bash", "git --namespace=n branch $FLAGS feature-x", BR, "git-repo-unseen", "OWN"),
    # a repository crew cannot see.
    ("bash", "git --git-dir=/o/.git branch -D worktree-R-34", BR, "git-repo-unseen", "OWN"),
    ("bash", "git --git-dir /o/.git branch -D feature-x", BR, "git-repo-unseen", "OWN"),
    ("bash", "git --work-tree=/o worktree remove .", WT, "git-repo-unseen", "OWN"),
    ("bash", "git --namespace=n branch -D feature-x", BR, "git-repo-unseen", "OWN"),
    ("bash", "git --namespace n branch -D feature-x", BR, "git-repo-unseen", "OWN"),
    ("bash", "GIT_DIR=/o/.git git branch -D worktree-R-34", BR, "git-repo-unseen", "OWN"),
    ("bash", "env GIT_WORK_TREE=/o git worktree remove .", WT, "git-repo-unseen", "OWN"),
    ("bash", "GIT_WORK_TREE=/o git branch -D worktree-R-34", BR, "git-repo-unseen", "OWN"),
    ("bash", "GIT_NAMESPACE=n git branch -D worktree-R-34", BR, "git-repo-unseen", "OWN"),
    # the ref store a linked worktree shares, and an assignment split by a
    # line continuation (fix round 6).
    ("bash", "GIT_COMMON_DIR=/o/.git git branch -D worktree-R-34", BR, "git-repo-unseen", "OWN"),
    ("bash", "GIT_\\\nDIR=/o/.git git branch -D worktree-R-34", BR, "git-repo-unseen", "OWN"),
    ("bash", "git branch --list $'-D' worktree-R-34", BR, "branch-target-unseen", "OWN"),
    # a global the raw pass may have misread (fix round 2).
    ("bash", 'git --git-"dir"=/o/.git branch -D worktree-R-34 > out.txt', BR, "git-repo-unseen",
     "OWN"),
    # an assignment whose name the raw pass may have misread: bash hands env
    # `GIT_DIR=/o/.git` (fix round 4).
    ("bash", 'env GIT_"DIR"=/o/.git git branch -D worktree-R-34 > out.txt', BR,
     "git-repo-unseen", "OWN"),
    ("bash", "env GIT_\\DIR=/o/.git git branch -D worktree-R-34 > out.txt", BR,
     "git-repo-unseen", "OWN"),
    ("bash", "env 'GIT_WORK_'TREE=/o git worktree remove . > out.txt", WT, "git-repo-unseen",
     "OWN"),
    # C5 comes first when a misread word stands after the subcommand too.
    ("bash", "git --git-dir=/o/.git branch -D '(worktree-R-34)' > out.txt", BR,
     "git-repo-unseen", "OWN"),
    ("bash", "git --git-dir=/o/.git worktree re\"move\" . > out.txt", WT, "git-repo-unseen",
     "OWN"),
    # a word after the subcommand the raw pass may have misread (fix round 2).
    ("bash", 'git push -o "" origin :feature-x > out.txt', BR, "branch-target-unseen", "OWN"),
    ("bash", 'git worktree remove /w/r34" backup" > out.txt', WT, "worktree-target-unseen",
     "OWN"),
    ("bash", 'git worktree remove "/w/r34 backup" > out.txt', WT, "worktree-target-unseen",
     "OWN"),
    ("bash", 'git wo"rktree" remove /w/r35 > out.txt', None, "git-sub-unseen", "OWN"),
    # a misread global moves where the subcommand is read: the dropped `""`
    # makes `-C` take `branch`, half of the quoted value makes `y` the
    # subcommand (fix round 5).
    ("bash", 'git -C "" branch -D feature-x > out.txt', None, "git-sub-unseen", "OWN"),
    ("bash", 'git -c "a.b=x y" branch -D feature-x > out.txt', None, "git-sub-unseen", "OWN"),
    ("bash", 'git -C "" worktree remove /w/r35 > out.txt', None, "git-sub-unseen", "OWN"),
    ("bash", 'git -c "a.b=x y" worktree remove /w/r35 > out.txt', None, "git-sub-unseen",
     "OWN"),
    # a target the raw pass may have misread is never a hit: bash passes
    # `worktree-R-"34"` as the own `worktree-R-34` (fix round 5).
    ("bash", 'git branch -D worktree-R-"34" > out.txt', BR, "branch-target-unseen", "OWN"),
    ("bash", 'git push origin --delete worktree-R-"34" > out.txt', BR, "branch-target-unseen",
     "OWN"),
    ("bash", 'git worktree remove /w/r"34" > out.txt', WT, "worktree-target-unseen", "OWN"),
    # a bracket inside quotes is part of the word, which the raw pass strips:
    # `(worktree-R-34)` and `/w/r34)` are another branch and path (fix round 3).
    ("bash", "git branch -D '(worktree-R-34)' > out.txt", BR, "branch-target-unseen", "OWN"),
    ("bash", 'git branch -D "worktree-R-34)" > out.txt', BR, "branch-target-unseen", "OWN"),
    ("bash", "git worktree remove '/w/r34)' > out.txt", WT, "worktree-target-unseen", "OWN"),
    ("bash", "git worktree remove '(/w/r34)' > out.txt", WT, "worktree-target-unseen", "OWN"),
    # a brace the shell keeps as part of the word.
    ("bash", "git branch -D worktree-R-34} > out.txt", BR, "branch-target-unseen", "OWN"),
    ("bash", 'git -C "$D" branch -D worktree-R-34', BR, "git-repo-unseen", "OWN"),
    ("bash", "git -C %D% branch -D feature-x", BR, "git-repo-unseen", "OWN"),
    # C5 beats the tag rule, the --prune row and an unreadable ref (review round 1).
    ("bash", "git --namespace=n push --delete origin refs/tags/v1", BR, "git-repo-unseen",
     "OWN"),
    ("bash", "git --namespace=n push --prune origin", BR, "git-repo-unseen", "OWN"),
    ("bash", 'git --namespace=n update-ref -d "$R"', BR, "git-repo-unseen", "OWN"),
    # no directory to resolve a worktree path against.
    ("bash", "git worktree remove /w/r35", WT, "worktree-owner-unseen", "NO_CWD"),
    ("bash", "git -C ../r35 worktree remove .", WT, "worktree-owner-unseen", "NO_CWD"),
    # no target.
    ("bash", "git branch -D", BR, "branch-target-unseen", "OWN"),
    ("bash", "git push --delete origin", BR, "branch-target-unseen", "OWN"),
    ("bash", "git worktree remove", WT, "worktree-target-unseen", "OWN"),
    # an empty path would resolve to the cwd (review round 1).
    ("bash", 'git worktree remove ""', WT, "worktree-target-unseen", "OWN"),
    ("bash", "git push --prune origin", BR, "push-prune", "OWN"),
    ("bash", "git push --mirror origin", BR, "push-prune", "OWN"),
    ("bash", "git $SUB -D x", None, "git-sub-unseen", "OWN"),
    # C3/C13: git-sub-unseen, no operation, even beside a state word.
    ("bash", "git $SUB terraform.tfstate", None, "git-sub-unseen", "OWN"),
    ("bash", "git branch -D " + "worktree-R-34 " * 300, BR, "git-window-exceeded", "OWN"),
    ("bash", "git worktree remove " + "-f " * 300 + "/w/r34", WT, "git-window-exceeded", "OWN"),
)

# (shell, command, context)
GIT_ALLOW = (
    ("bash", "git branch -D worktree-R-34", "OWN"),
    ("bash", "git branch -D worktree-R-34", "SUB"),
    ("bash", "git branch -d feat/r-34-x", "OWN"),
    ("bash", "git -C /w/r34 branch -D worktree-R-34", "OWN"),
    ("bash", "git -c core.x=y branch -D worktree-R-34", "OWN"),
    ("bash", "for b in a b; do git branch -D worktree-R-34; done", "OWN"),
    ("bash", "git push origin --delete feat/r-34-x", "OWN"),
    ("bash", "git push --delete origin feat/r-34-x", "OWN"),
    ("bash", "git branch -dr origin/feature-x", "OWN"),
    ("bash", "git branch -r -d origin/feature-x", "OWN"),
    ("bash", "git push origin --delete refs/tags/v1", "OWN"),
    ("bash", "git update-ref -d refs/tags/v1", "OWN"),
    # an own branch deleted by its ref, inside its own worktree (fix round 6).
    ("bash", "git update-ref -d refs/heads/worktree-R-34", "OWN"),
    ("bash", "git update-ref refs/heads/worktree-R-34 -d", "OWN"),
    # the matching refspec pushes and deletes nothing (fix round 6).
    ("bash", "git push origin :", "OWN"),
    ("bash", "git push origin +:", "OWN"),
    # half of a quoted value in a command that is no delete (fix round 6).
    ("bash", 'git branch --list --format "a b" > out.txt', "OWN"),
    ("bash", 'git --namespace=n branch --list --format "a b" > out.txt', "OWN"),
    ("bash", 'git push origin "a b" > out.txt', "OWN"),
    ("bash", "git branch \\\n--list", "OWN"),
    ("bash", "git push -ostuffd origin feature-x", "OWN"),
    ("bash", "git push --receiv git-receive-pack origin --delete feat/r-34-x", "OWN"),
    ("bash", "git push --push-opt ci.skip origin --delete feat/r-34-x", "OWN"),
    ("bash", "git branch -uorigin/dev", "OWN"),
    # an option's value is not an operand (fix round 2).
    ("bash", "git branch -D --sort refname worktree-R-34", "OWN"),
    # a quote the raw pass reads as the shell does is no reason to doubt.
    ("bash", 'git "branch" -D "worktree-R-34" > out.txt', "OWN"),
    ("bash", '(git branch -D "worktree-R-34") > out.txt', "OWN"),
    ("bash", 'git -c "a.b=x" branch -D worktree-R-34 > out.txt', "OWN"),
    ("bash", 'git -c "a.b=x" status > out.txt', "OWN"),
    # --no-delete clears -d: git lists, or creates, and deletes nothing (fix round 3).
    ("bash", "git branch -d --no-delete --list feature-x", "OWN"),
    ("bash", "git branch -d --no-del feature-x", "OWN"),
    ("bash", "git branch feature-y", "OWN"),
    ("bash", "git branch -m old new", "OWN"),
    ("bash", "git branch --list", "OWN"),
    ("bash", "git log --decorate", "OWN"),
    ("bash", "git push origin feat/r-34-x", "OWN"),
    ("bash", "git --git-dir=/o/.git status", "OWN"),
    ("bash", "git --version", "OWN"),
    ("bash", "git worktree remove .", "OWN"),
    ("bash", "git worktree remove /w/r34", "OWN"),
    ("bash", "git -C . worktree remove .", "OWN"),
    # `git -C ../r35 worktree remove ../r34` stood here: `r35/..` is a `..` after a name,
    # could-not-tell since the owner's decision of 2026-12-01 (`d2_stack` in `D3_ROWS`).
    ("bash", "git -C .. worktree remove r34", "OWN"),
    ("bash", "git worktree prune", "OWN"),
    ("bash", "git worktree list", "OWN"),
    ("bash", "git worktree add ../r34b -b x", "OWN"),
)

# Known false negatives, pinned clear under OWN; the sibling that flips each.
GIT_FALSE_NEGATIVES = (
    "xargs git branch -D feature-x",  # R-34d
    "git branch --merged | xargs git branch -d",  # R-34d
    "sudo -u bob git branch -D feature-x",  # R-34d
    "env -C /other git branch -D worktree-R-34",  # R-34d
    "cd ../r35 && git worktree remove .",  # R-34d
    "export GIT_DIR=/o/.git; git branch -D worktree-R-34",  # R-34d
    "gh api -X DELETE repos/o/r/git/refs/heads/feature-x",  # R-34e
    "gh pr merge 12 --delete-branch",  # R-34e
    "git update-ref --stdin",  # follow-up
    "rm -rf ../r35",  # follow-up: needs the all-worktrees list
)

# Known over-reports and limits, pinned: (command, verdict, operation, rule, context).
GIT_PINNED = (
    # only the branch rule reads "inside" (INFERRED: git refuses this anyway).
    ("git worktree remove .", "hit", WT, WDEL, "SUB"),
    # a tag by its short name reads as a branch.
    ("git push --delete origin v1.0", "hit", BR, DEL, "OWN"),
    # the remote is not compared.
    ("git push other-remote --delete feat/r-34-x", "clear", None, None, "OWN"),
    # a misread global makes any subcommand unreadable, a non-delete too (fix round 5).
    ('git -c "a.b=x y" status > out.txt', "could-not-tell", None, "git-sub-unseen", "OWN"),
    # C5 decides the repository before C11 decides a tag (review round 1).
    ("git --git-dir=/o/.git update-ref -d refs/tags/v1", "could-not-tell", BR,
     "git-repo-unseen", "OWN"),
    # A positional is still git push's repository when --repo is given: git
    # 2.56.1 reads `:feature-x` as the repository and fails ("Host key
    # verification failed"), deleting nothing (fix round 7, measured on a
    # throwaway bare remote). Clear, as git acts.
    ("git push --repo origin :feature-x", "clear", None, None, "OWN"),
    ("git push --repo=origin :feature-x", "clear", None, None, "OWN"),
    # a literal word holding `%` in the plain pass is no expansion.
    ("git branch --list --format '%(refname:short)'", "clear", None, None, "OWN"),
)

PATH_MODULES = pytest.mark.parametrize("pathmod", [ntpath, posixpath],
                                       ids=["ntpath", "posixpath"])


@pytest.fixture(name="paths")
def _paths(request, monkeypatch):
    monkeypatch.setattr(crew_oneway, "_PATH", request.param)
    return request.param


ON_BOTH = pytest.mark.parametrize("paths", [ntpath, posixpath], ids=["ntpath", "posixpath"],
                                  indirect=True)


@ON_BOTH
@pytest.mark.parametrize("shell,command,op,rule,ctx", GIT_BLOCK)
def test_git_must_block(paths, shell, command, op, rule, ctx):
    assert_hit(crew_oneway, command, rule, shell, op, ctx_of(ctx, paths))


@ON_BOTH
@pytest.mark.parametrize("shell,command,op,rule,ctx", GIT_CNT)
def test_git_could_not_tell(paths, shell, command, op, rule, ctx):
    assert_cnt(crew_oneway, command, rule, shell, op, ctx_of(ctx, paths))


@ON_BOTH
@pytest.mark.parametrize("shell,command,ctx", GIT_ALLOW)
def test_git_must_allow(paths, shell, command, ctx):
    assert_clear(crew_oneway, command, shell, ctx_of(ctx, paths))


@ON_BOTH
@pytest.mark.parametrize("command", GIT_FALSE_NEGATIVES)
def test_git_false_negatives_are_pinned_clear(paths, command):
    assert_clear(crew_oneway, command, ctx=ctx_of("OWN", paths))


@ON_BOTH
@pytest.mark.parametrize("command,verdict,op,rule,ctx", GIT_PINNED)
def test_git_over_reports_and_limits_are_pinned(paths, command, verdict, op, rule, ctx):
    result = run(crew_oneway, command, ctx=ctx_of(ctx, paths))
    assert result["verdict"] == verdict, result
    assert result["operations"] == _ops(op), result
    assert rule is None or rule in rules(result), result


def test_a_delete_and_a_state_write_in_one_segment_report_the_delete():
    """C3: one finding per segment, the head's delete reading first."""
    result = assert_hit(crew_oneway, "git branch -D feature-x > terraform.tfstate", DEL,
                        op=BR, ctx=own())
    assert rules(result) == [DEL] and len(result["findings"]) == 1


def test_mixed_operations_are_listed_sorted():
    result = run(crew_oneway, "git branch -D feature-x; terraform state rm x", ctx=own())
    assert result["verdict"] == "hit"
    assert result["operations"] == sorted([BR, OP])


def test_without_context_no_delete_is_clear():
    """C1: an unknown never collapses into clear."""
    for _shell, command, _op, _rule, _ctx in GIT_BLOCK:
        assert run(crew_oneway, command, _shell)["verdict"] != "clear", command


@pytest.mark.parametrize("shell,command", MUST_ALLOW)
def test_every_terraform_must_allow_row_stays_clear_with_context(shell, command):
    assert_clear(crew_oneway, command, shell, own())


@pytest.mark.parametrize("shell,command,rule", MUST_BLOCK)
def test_every_terraform_must_block_row_stays_a_hit_with_context(shell, command, rule):
    assert_hit(crew_oneway, command, rule, shell, ctx=own())


@pytest.mark.parametrize("command,rule", COULD_NOT_TELL)
def test_every_terraform_could_not_tell_row_stays_with_context(command, rule):
    assert_cnt(crew_oneway, command, rule, ctx=own())


@pytest.mark.parametrize("given,expected", [
    (None, (None, None, None)),
    ("x", (None, None, None)),
    ({"cwd": "", "own_branches": "a", "own_worktrees": ("a",)}, (None, None, None)),
    ({"cwd": 3, "own_branches": ["a", 1], "own_worktrees": ["a", ""]}, (None, None, ("a", ""))),
    ({"cwd": "/w", "own_branches": [""], "own_worktrees": None}, ("/w", ("",), None)),
    ({"cwd": "/w", "own_branches": [], "own_worktrees": ["/w"]}, ("/w", (), ("/w",))),
])
def test_the_context_is_read_once_and_junk_is_absent(given, expected):
    # the fourth field, `quoted`, is the raw pass's, never the caller's; the
    # fifth, `owned`, is the own lists indexed once (fix round 6).
    ctx = crew_oneway._read_context(given)
    assert tuple(ctx)[:4] == expected + ((),)
    if expected[1] is not None:
        assert ctx.owned.branches == frozenset(expected[1])


@ON_BOTH
def test_an_escaped_space_in_a_raw_worktree_path_never_clears(paths):
    """Fix round 2: bash reads `/w/r34\\ backup` as one path. The raw pass
    reads `/w/r34\\`, which ntpath folds into the own worktree; a word
    holding the escape cannot clear (posixpath keeps the backslash: a hit)."""
    result = run(crew_oneway, "git worktree remove /w/r34\\ backup > out.txt",
                 ctx=ctx_of("OWN", paths))
    assert result["verdict"] != "clear", result
    assert result["operations"] == [WT], result


@PATH_MODULES
def test_the_dash_c_stack_resolves_as_one_step_at_a_time(pathmod, monkeypatch):
    """Fix round 3: `_effective` joins the stack once; it lands where joining
    and normalising after each `-C` lands, resets and drives included."""
    monkeypatch.setattr(crew_oneway, "_PATH", pathmod)
    pool = ["x", "..", ".", "", "a/b", "../..", "/abs", "\\root", "D:", "D:rel", "C:\\c",
            "y\\z", "x/", "a:b", "ab:c", "c:x", "d:\\e", "C:", "\\\\srv\\share\\p", "x:y/"]
    rng = random.Random(34)
    cwd = _p(pathmod, "w", "r34")
    for _ in range(400):
        dirs = tuple(rng.choice(pool) for _ in range(rng.randint(0, 7)))
        expected = cwd
        for value in dirs:
            expected = pathmod.normpath(pathmod.join(expected, value))
        assert crew_oneway._effective(cwd, dirs) == pathmod.normpath(expected), dirs


@PATH_MODULES
def test_inside_an_own_worktree_is_by_whole_components(pathmod, monkeypatch):
    monkeypatch.setattr(crew_oneway, "_PATH", pathmod)
    own_list = [_p(pathmod, "w", "r34")]
    assert crew_oneway._inside(_p(pathmod, "w", "r34"), own_list)
    assert crew_oneway._inside(_p(pathmod, "w", "r34", "plugin"), own_list)
    assert not crew_oneway._inside(_p(pathmod, "w", "r34x"), own_list)
    assert not crew_oneway._inside(_p(pathmod, "w"), own_list)
    assert not crew_oneway._inside(None, own_list)
    assert not crew_oneway._inside(_p(pathmod, "w", "r34"), None)
    assert crew_oneway._inside(_p(pathmod, "x"), [_p(pathmod)])  # a root own worktree


@PATH_MODULES
def test_a_place_resolves_from_the_cwd_as_the_joined_path_does(pathmod, monkeypatch):
    """Fix round 7: `_Owned.locate` walks on from the cwd's components,
    walked once; it must land where resolving `_effective`'s string does,
    for `inside` and `exact`, from an absolute and from a relative cwd."""
    monkeypatch.setattr(crew_oneway, "_PATH", pathmod)
    pool = ["x", "..", ".", "", "a/b", "../..", "../../../..", "/abs", "\\root", "D:", "D:rel",
            "C:\\c", "y\\z", "x/", "a:b", "c:x", "C:", "\\\\srv\\share\\p", "r34", "w"]
    rng = random.Random(347)
    for cwd in (_p(pathmod, "w", "r34"), "w" + pathmod.sep + "r34", _p(pathmod)):
        own_list = [_p(pathmod, "w", "r34"), _p(pathmod, "w", "r34", "x"), "w", "x",
                    _p(pathmod, "abs"), "D:\\" if pathmod is ntpath else "//"]
        owned = crew_oneway._Owned(None, own_list, cwd)
        plain = crew_oneway._Owned(None, own_list)
        for _ in range(400):
            dirs = tuple(rng.choice(pool) for _ in range(rng.randint(0, 6)))
            place = crew_oneway._Place(cwd, dirs)
            joined = crew_oneway._Place(crew_oneway._effective(cwd, dirs), ())
            assert owned.inside(place) == plain.inside(joined), (cwd, dirs)
            assert owned.exact(place) == plain.exact(joined), (cwd, dirs)


@PATH_MODULES
def test_a_root_is_its_own_anchor(pathmod, monkeypatch):
    """Fix round 7: `/` and POSIX's `//` are two roots; a UNC share's root
    is one with or without its separator."""
    monkeypatch.setattr(crew_oneway, "_PATH", pathmod)
    norm = crew_oneway._norm
    if pathmod is posixpath:
        assert crew_oneway._parts(norm("//")) == ["//"]
        assert crew_oneway._parts(norm("/w/r34")) == ["/", "w", "r34"]
        assert not crew_oneway._inside("/w/r34", ["//"])
        assert crew_oneway._inside("//w", ["//"])
    else:
        assert (crew_oneway._parts(norm("\\\\srv\\share"))
                == crew_oneway._parts(norm("\\\\srv\\share\\")))
        assert crew_oneway._inside("\\\\srv\\share\\x", ["//srv/share"])
        assert not crew_oneway._inside("C:x", ["C:\\"])


def _cleanup_calls(path):
    """C16: the `_git(...)` calls whose leading string constants are
    `worktree remove` or `branch -d`, found by content."""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_git"):
            continue
        words = [arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                 else None for arg in node.args[1:]]
        if words[:2] in (["worktree", "remove"], ["branch", "-d"]):
            found.append(tuple(words))
    return found


@ON_BOTH
@pytest.mark.parametrize("name", ["crew_wave.py", "crew_worktrees.py"])
def test_crews_own_cleanup_reads_as_a_delete_of_anothers(paths, name):
    calls = _cleanup_calls(os.path.join(SCRIPTS, name))
    shapes = {call[:2] for call in calls}
    assert shapes == {("worktree", "remove"), ("branch", "-d")}, calls
    fill = {("worktree", "remove"): "/w/r35", ("branch", "-d"): "worktree-R-35"}
    for call in calls:
        assert call[2:] == (None,), call  # the target is the one non-constant argument
        command = " ".join(("git",) + call[:2] + (fill[call[:2]],))
        op = WT if call[0] == "worktree" else BR
        assert_hit(crew_oneway, command, op=op, ctx=own(paths))


# --- payloads --------------------------------------------------------------------------------

@pytest.mark.parametrize("tool", ["Read", "Glob", "Grep", "WebFetch", "write", None, [], {}, 3,
                                  "bash"])
def test_a_payload_that_is_not_a_command(tool):
    payload = {"tool_name": tool, "tool_input": {"command": "terraform state rm x"}}
    assert crew_oneway.judge_payload(payload)["verdict"] == "not-a-command"
    assert crew_oneway.judge_payload("junk")["verdict"] == "not-a-command"


def test_a_read_of_a_state_file_is_not_a_command():
    payload = {"tool_name": "Read", "tool_input": {"file_path": "terraform.tfstate"}}
    assert crew_oneway.judge_payload(payload)["verdict"] == "not-a-command"


FILE_TOOL_PLACE = {"pass": "file-tool", "command": None, "word": None}

# (tool, tool_input): B8, a file tool naming a state file.
FILE_TOOL_BLOCK = (
    ("Write", {"file_path": "infra/terraform.tfstate", "content": "{}"}),
    ("Edit", {"file_path": "infra/terraform.tfstate", "old_string": "a", "new_string": "b"}),
    ("NotebookEdit", {"notebook_path": "infra/terraform.tfstate", "new_source": "x"}),
    ("MultiEdit", {"file_path": "main.tf",
                   "edits": [{"old_string": "a"}, {"file_path": "terraform.tfstate"}]}),
)
FILE_TOOL_ALLOW = (
    ("Write", {"file_path": "docs/tfstate-notes.md", "content": "x"}),
    ("NotebookEdit", {"notebook_path": "nb/analysis.ipynb"}),
)
FILE_TOOL_UNSEEN = (
    ("Write", {"content": "x"}),
    ("Write", {"file_path": 123}),
    ("NotebookEdit", {}),
    ("MultiEdit", {"edits": "abc"}),
    ("Write", "not a dict"),
    ("Edit", None),
    ("MultiEdit", {"edits": 5, "file_path": ""}),
    ("MultiEdit", {"edits": [{"file_path": ["unhashable"]}, 7]}),
)


def _tool(tool, tool_input):
    return crew_oneway.judge_payload({"tool_name": tool, "tool_input": tool_input})


@pytest.mark.parametrize("tool,tool_input", FILE_TOOL_BLOCK)
def test_a_file_tool_writing_a_state_file_is_a_hit(tool, tool_input):
    got = _tool(tool, tool_input)
    assert got["verdict"] == "hit" and got["operations"] == [OP], got
    assert got["findings"] == [{"verdict": "hit", "rule": "tfstate-file-tool", "operation": OP,
                                **FILE_TOOL_PLACE}]


@pytest.mark.parametrize("tool,tool_input", FILE_TOOL_ALLOW)
def test_a_file_tool_writing_another_file_is_clear(tool, tool_input):
    got = _tool(tool, tool_input)
    assert got["verdict"] == "clear" and got["operations"] == [] and got["findings"] == []


@pytest.mark.parametrize("tool,tool_input", FILE_TOOL_UNSEEN)
def test_a_file_tool_with_no_readable_path_is_could_not_tell(tool, tool_input):
    got = _tool(tool, tool_input)
    assert got["verdict"] == "could-not-tell" and got["operations"] == [OP], got
    assert rules(got) == ["file-tool-path-unseen"]


def test_the_file_tool_paths_are_scope_guards():
    tool_input = {"file_path": "a.tf", "notebook_path": "b.ipynb",
                  "edits": [{"file_path": "c.tfstate"}, {"file_path": "a.tf"}, "x",
                            {"file_path": "d.md"}]}
    want = scope_guard.targets({"tool_input": tool_input})
    assert want == ["a.tf", "b.ipynb", "c.tfstate", "d.md"]
    assert crew_oneway._tool_paths(tool_input) == want
    for tool_input in ({}, {"file_path": ""}, {"edits": []}, {"notebook_path": "n"}):
        assert crew_oneway._tool_paths(tool_input) == scope_guard.targets(
            {"tool_input": tool_input})


def test_payloads_that_are_commands():
    bash = {"tool_name": "Bash", "tool_input": {"command": "terraform state rm x"}}
    assert crew_oneway.judge_payload(bash)["verdict"] == "hit"
    ps = {"tool_name": "PowerShell", "tool_input": {"command": "terraform.exe state rm x"}}
    assert crew_oneway.judge_payload(ps)["verdict"] == "hit"
    for tool_input in ({}, {"command": None}, {"command": 3}, None):
        got = crew_oneway.judge_payload({"tool_name": "Bash", "tool_input": tool_input})
        assert got["verdict"] == "could-not-tell"
        assert rules(got) == ["unreadable-input"]
        assert got["operations"] == []
        assert got["findings"] == [UNREADABLE]


UNREADABLE = {"verdict": "could-not-tell", "rule": "unreadable-input", "operation": None,
              "pass": None, "command": None, "word": None}


def test_an_unknown_shell_is_could_not_tell():
    got = run(crew_oneway, "terraform state rm x", shell="zsh")
    assert got["verdict"] == "could-not-tell" and got["findings"] == [UNREADABLE]


# --- skip_options (A12) ----------------------------------------------------------------------

SKIP_ROWS = (
    (["--unknown-flag", "state", "rm", "x"], (2, [1])),
    (["-unknown", "state"], (2, [1])),
    (["--working-dir", "state", "rm", "x"], (2, [])),
    (["--unknown-flag", "foo", "state", "rm", "x"], (2, [])),
    (["--working-dir", "--foo", "state", "rm"], (2, [])),
    (["--non-interactive", "state", "rm", "x"], (1, [])),
    (["--unknown-flag=1", "state", "rm", "x"], (1, [])),
    (["--", "state", "rm"], (1, [])),
    (["--unknown-flag", "run", "state", "rm"], (1, [])),
    (["--a", "import", "--b", "state", "rm"], (4, [1, 3])),
    (["--unknown-flag", "exec", "--", "terraform", "state", "rm", "x"], (3, [1])),
    (["--unknown-flag", "exec", "terraform", "state", "rm", "x"], (2, [1])),
    (["--working-dir", "exec", "--", "terraform", "state", "rm", "x"], (3, [])),
    (["--unknown-flag", "run-all", "state", "rm"], (1, [])),
    (["--a", "exec", "--b", "state", "rm"], (4, [1, 3])),
    (["--unknown-flag", "$SUB", "x"], (2, [1])),
    (["--working-dir", "$DIR", "plan"], (2, [])),
)


@pytest.mark.parametrize("args,expected", SKIP_ROWS)
def test_skip_options(args, expected):
    assert crew_oneway.skip_options(args, 0) == expected


def test_the_ambiguous_sets():
    assert crew_oneway.AMBIGUOUS_SUBS == {"state", "import", "taint", "untaint", "force-unlock",
                                          "refresh", "exec"}
    assert crew_oneway.AMBIGUOUS_SUBS == (crew_oneway.TABLE_SUBS
                                          | crew_oneway.SWALLOWABLE_UNWRAPS)
    assert crew_oneway.TABLE_SUBS == {"state"} | set(crew_oneway.TABLE_HITS)
    assert crew_oneway.UNWRAP_WORDS == {"run", "run-all", "exec"}
    assert crew_oneway.UNWRAP_WORDS - crew_oneway.AMBIGUOUS_SUBS <= crew_guards._TF_OPS


_VOCABULARY = ("--", "-", "--unknown-flag", "-unknown", "--working-dir", "-chdir=infra",
               "--non-interactive", "--log-disable", "--x=1", "state", "rm", "exec", "run",
               "run-all", "apply", "destroy", "plan", "terraform", "-help", "x", "$X",
               "a\x00b")


def _agreement_rows():
    rows = [list(args) for args, _ in SKIP_ROWS]
    rng = random.Random(34)
    for _ in range(400):
        rows.append([rng.choice(_VOCABULARY) for _ in range(rng.randint(0, 9))])
    return rows


def test_the_scan_reads_options_exactly_as_crew_guards_does():
    """`_Scan` replaces one `tf_skip_options` walk per call with one read of
    the command; it must agree with the helper at every index."""
    for args in _agreement_rows():
        scan = crew_oneway._Scan(args)
        for index in range(len(args) + 1):
            assert scan.end[index] == crew_guards.tf_skip_options(args, index), (args, index)
            assert scan.help_from[index] == any(w in crew_oneway.HELP_WORDS
                                                for w in args[index:]), (args, index)
            assert scan.dashdash[index] == args[index:].count("--"), (args, index)


# --- the raw reader --------------------------------------------------------------------------

def seg(words, targets=(), dangling=()):
    return {"words": list(words), "targets": list(targets), "dangling": list(dangling)}


READER_ROWS = (
    ("echo {} >| f", [seg(["echo"], [(">|", "f")])]),
    ("cmd &> f", [seg(["cmd"], [("&>", "f")])]),
    ("cmd &>> f", [seg(["cmd"], [("&>>", "f")])]),
    ("cat x 2>&1 | wc -l", [seg(["cat", "x"]), seg(["wc", "-l"])]),
    ("a >&2; b", [seg(["a"]), seg(["b"])]),
    ("a <&0", [seg(["a"])]),
    ("a 2>>f && b", [seg(["a"], [("2>>", "f")]), seg(["b"])]),
    ("a & b", [seg(["a"]), seg(["b"])]),
    ("a | b", [seg(["a"]), seg(["b"])]),
    ("a && b", [seg(["a"]), seg(["b"])]),
    ("a || b", [seg(["a"]), seg(["b"])]),
    ("a; b", [seg(["a"]), seg(["b"])]),
    ("a\nb", [seg(["a"]), seg(["b"])]),
    ("a >", [seg(["a"], dangling=[">"])]),
    ("a >f", [seg(["a"], [(">", "f")])]),
    ("cat <<EOF", [seg(["cat"], [("<<", "EOF")])]),
    ("cat <<-EOF", [seg(["cat"], [("<<-", "EOF")])]),
    ("cat <<< word", [seg(["cat"], [("<<<", "word")])]),
    ("a >& f", [seg(["a"], dangling=[">"]), seg(["f"])]),
    ("a list2>&1", [seg(["a", "list2"])]),
    ("a x2>f", [seg(["a", "x2"], [(">", "f")])]),
    ("a 2>f", [seg(["a"], [("2>", "f")])]),
    # bash: a `*` before an operator is a glob word, not a stream.
    ("a *>&1", [seg(["a", "*"])]),
    # an fd copy ends where its word ends; glued to more, `>&` takes the word.
    ("a >&2list b", [seg(["a", "b"], [(">&", "2list")])]),
    ("a 2>&1x b", [seg(["a", "b"], [("2>&", "1x")])]),
    ("a >&-x b", [seg(["a", "b"], [(">&", "-x")])]),
    ("a >&f", [seg(["a"], [(">&", "f")])]),
    ("a >&2 list", [seg(["a", "list"])]),
    ("(a >&2)", [seg(["a"])]),
    ("a >&2>f", [seg(["a"], [(">", "f")])]),
    ('x "a >&2" b', [seg(["x", "a", "b"])]),
    ("a >&2`b`", [seg(["a", "`b`"])]),
    # round 5: a quoted empty word is a target, never a word.
    ('cat <<< "" x', [seg(["cat", "x"], [("<<<", "")])]),
    ("cat <<< '' x", [seg(["cat", "x"], [("<<<", "")])]),
    ('a > "" b', [seg(["a", "b"], [(">", "")])]),
    ('a "" b', [seg(["a", "b"])]),
    ("(a >)", [seg(["a"], dangling=[">"])]),
    # a target that opens a quote runs to the token that closes it.
    ('cat <<< "a b" x', [seg(["cat", "x"], [("<<<", "a b")])]),
    # R-34b (F1): the whitespace between a target's tokens is the command's own.
    ("cat <<< 'a  b c' x", [seg(["cat", "x"], [("<<<", "a  b c")])]),
    ("echo x >'a\tb.tfstate'", [seg(["echo", "x"], [(">", "a\tb.tfstate")])]),
    ('a > "b  >  c" d', [seg(["a", "d"], [(">", "b  >  c")])]),
    ('cat <<< "a" x', [seg(["cat", "x"], [("<<<", "a")])]),
    ('cat <<< "a b', [seg(["cat"], dangling=["<<<"])]),
    ('cat <<< "a # b" x', [seg(["cat", "x"], [("<<<", "a # b")])]),
    # round 6: quotes are followed through the whole target.
    (r'cat <<< "a\" b" x', [seg(["cat", "x"], [("<<<", r'a\" b')])]),
    ('cat <<< a" b" x', [seg(["cat", "x"], [("<<<", 'a" b')])]),
    (r"cat <<< a\ b x", [seg(["cat", "x"], [("<<<", r"a\ b")])]),
    ("cat <<< a\\", [seg(["cat"], [("<<<", "a\\")])]),
    (r"cat <<< a\ >f x", [seg(["cat", "x"], [("<<<", "a\\"), (">", "f")])]),
    (r"cat <<< a\>f x", [seg(["cat", "x"], [("<<<", r"a\>f")])]),
    ("cat <<< 'a\\' x", [seg(["cat", "x"], [("<<<", "a\\")])]),
    ("""cat <<< 'b " c' x""", [seg(["cat", "x"], [("<<<", 'b " c')])]),
    ("cat <<< it's x", [seg(["cat"], dangling=["<<<"])]),
    # round 6: an operator inside a quoted target is put back as it stood.
    ('a >"b>c" d', [seg(["a", "d"], [(">", "b>c")])]),
    ('a > "b > c" d', [seg(["a", "d"], [(">", "b > c")])]),
    ('a > "b >c" d', [seg(["a", "d"], [(">", "b >c")])]),
    ('a > "b> c" d', [seg(["a", "d"], [(">", "b> c")])]),
    ('a >"b 2>&1 c" d', [seg(["a", "d"], [(">", "b 2>&1 c")])]),
    ('a >"b>|c" d', [seg(["a", "d"], [(">", "b>|c")])]),
    ('a >"b<<<c" >>e', [seg(["a"], [(">", "b<<<c"), (">>", "e")])]),
    # the words stop at a comment.
    ("a b # c > d", [seg(["a", "b"])]),
    ("a b #c", [seg(["a", "b"])]),
    ("a b#c", [seg(["a", "b#c"])]),
    ('a "#" b', [seg(["a", "#", "b"])]),
    ("a > # f", [seg(["a"], dangling=[">"])]),
    ("# a b", []),
    # F2: after safe text a comment runs to the line's end; after anything
    # else it stops only its own segment, as on main.
    ("a # b; c", [seg(["a"])]),
    ("a # b; c\nd", [seg(["a"]), seg(["d"])]),
    ("a > f # b; c", [seg(["a"], [(">", "f")]), seg(["c"])]),
)

PS_READER_ROWS = (
    ("a *>&1", [seg(["a"])]),
    ("a *>&1 b", [seg(["a", "b"])]),
    ("a *> f", [seg(["a"], [("*>", "f")])]),
    ("a *>> f", [seg(["a"], [("*>>", "f")])]),
    ("a 3>&1", [seg(["a"])]),
    ("a x*>&1", [seg(["a", "x*"])]),
    ("a b # c *> d", [seg(["a", "b"])]),
    ('a *> "" b', [seg(["a", "b"], [("*>", "")])]),
    # round 6: powershell escapes with a backtick; a backslash escapes nothing.
    ('a *> "b`" c" d', [seg(["a", "d"], [("*>", 'b`" c')])]),
    ('a *> "b\\" c', [seg(["a", "c"], [("*>", "b\\")])]),
    ('a *>"b*>c" d', [seg(["a", "d"], [("*>", "b*>c")])]),
)


@pytest.mark.parametrize("text,expected", READER_ROWS)
def test_the_reader(text, expected):
    assert crew_oneway.raw_segments(text) == expected


@pytest.mark.parametrize("text,expected", PS_READER_ROWS)
def test_the_powershell_reader(text, expected):
    assert crew_oneway.raw_segments(text, "powershell") == expected


# --- helper pins -----------------------------------------------------------------------------

PLAIN_PINS = (
    ("bash", "TF_LOG=1 terraform state rm x", [["TF_LOG=1", "terraform", "state", "rm", "x"]]),
    ("bash", "terragrunt run -- state rm x", [["terragrunt", "run", "--", "state", "rm", "x"]]),
    ("bash", "terraform -chdir=infra state rm x",
     [["terraform", "-chdir=infra", "state", "rm", "x"]]),
    ("bash", "command terraform state rm x", [["command", "terraform", "state", "rm", "x"]]),
    ("bash", "time terraform state rm x", [["time", "terraform", "state", "rm", "x"]]),
    ("bash", "sudo terraform state rm x", [["sudo", "terraform", "state", "rm", "x"]]),
    ("bash", "env TF_LOG=1 terraform state rm x",
     [["env", "TF_LOG=1", "terraform", "state", "rm", "x"]]),
    ("powershell", "terraform.exe state rm x", [["terraform.exe", "state", "rm", "x"]]),
    ("bash", "cd infra && terraform state rm x", None),
    ("bash", "if true; then terraform state rm x; fi", None),
    ("bash", "for d in a; do terraform state rm x; done", None),
    ("bash", "! terraform state rm x", None),
    ("bash", "terraform state $SUB x", None),
    ("bash", "terraform state list > out.txt", None),
    ("bash", "terraform state list 2>&1", None),
    ("bash", "terraform state list >| out.txt", None),
    ("bash", "terraform state list &> out.txt", None),
    ("powershell", "terraform state list > out.txt", None),
    ("powershell", "terraform state list 2>&1", None),
    ("powershell", "terraform state list >| out.txt", None),
    ("powershell", "terraform state list &> out.txt", None),
    # R-34b: what the plain pass hands the head-keyed rows.
    ("bash", "rm terraform.tfstate", [["rm", "terraform.tfstate"]]),
    ("bash", "cp a terraform.tfstate", [["cp", "a", "terraform.tfstate"]]),
    ("bash", "sed -i s/a/b/ terraform.tfstate", [["sed", "-i", "s/a/b/", "terraform.tfstate"]]),
    ("bash", "chmod 600 terraform.tfstate", [["chmod", "600", "terraform.tfstate"]]),
    ("powershell", "Remove-Item terraform.tfstate", [["Remove-Item", "terraform.tfstate"]]),
    ("bash", "git rm terraform.tfstate", [["git", "rm", "terraform.tfstate"]]),
    ("bash", "git -C infra rm terraform.tfstate",
     [["git", "-C", "infra", "rm", "terraform.tfstate"]]),
    ("bash", "git diff --output=terraform.tfstate",
     [["git", "diff", "--output=terraform.tfstate"]]),
    ("bash", 'git commit -m "a > terraform.tfstate"',
     [["git", "commit", "-m", "a > terraform.tfstate"]]),
    ("bash", 'echo "a>terraform.tfstate"', [["echo", "a>terraform.tfstate"]]),
    ("bash", "echo {} > terraform.tfstate", None),
    ("bash", "echo {} >terraform.tfstate", None),
    ("bash", "echo {} &> terraform.tfstate", None),
    ("bash", "cat < terraform.tfstate", None),
    ("bash", "jq . x.json | tee terraform.tfstate", None),
)


@pytest.mark.parametrize("shell,command,expected", PLAIN_PINS)
def test_plain_commands_pin(shell, command, expected):
    assert crew_gitallow.plain_commands(command, shell) == expected


def test_gitallow_helper_pins():
    """B6 reads git's subcommand and globals through these as they stand."""
    assert crew_gitallow.subcommand(["-C", "infra", "rm", "terraform.tfstate"]) == "rm"
    assert crew_gitallow._global_split(["-C", "infra", "rm", "terraform.tfstate"]) == (
        ["-C", "infra"], 2)
    assert crew_gitallow.subcommand(["commit", "-m", "x"]) == "commit"
    assert crew_gitallow.subcommand(["Rm", "x"]) is None
    assert crew_gitallow.subcommand(["$X", "rm"]) is None
    assert crew_gitallow.UNSEEN is None


@pytest.mark.parametrize("word,option,expected", [
    ("--del", "--delete", True), ("--d", "--delete", True), ("--delete=x", "--delete", True),
    ("-fD", "-D", True), ("-dr", "-d", True), ("--remote", "--remotes", True),
    ("--prun", "--prune", True), ("-fD", "-d", False), ("--dry-run", "--delete", False),
])
def test_option_hit_pins(word, option, expected):
    """R-34c (C9) reads git's delete options through `_option_hit` as it stands."""
    assert crew_gitallow._option_hit(word, option) is expected


def test_gitallow_helper_pins_for_deletes():
    """R-34c (C4, C5): how git's globals and `-C` values read today."""
    assert crew_gitallow.subcommand(["--namespace", "n", "branch", "-D", "x"]) == "branch"
    assert crew_gitallow._global_split(["--namespace=n", "branch"]) == (["--namespace=n"], 1)
    assert crew_gitallow._global_split(["-C", "a", "-C", "b", "worktree", "remove", "."]) == (
        ["-C", "a", "-C", "b"], 4)
    assert crew_gitallow.target_dirs(["-C", "../r35", "worktree"]) == ("../r35",)
    assert crew_gitallow.target_dirs(["--namespace=n", "branch"]) == ()
    assert crew_gitallow.target_dirs(["--git-dir=/o/.git", "branch"]) is None
    assert crew_gitallow.target_dirs(["--work-tree", "/o", "branch"]) is None
    assert crew_gitallow.target_dirs(["-C", "", "branch"]) is None
    # why C5 checks `%` and `--namespace` itself: target_dirs flags neither.
    assert crew_gitallow.target_dirs(["-C", "%X%", "branch"]) == ("%X%",)


def test_guards_helper_pins():
    skip = crew_guards.tf_skip_options
    assert skip(["-chdir=infra", "state", "rm"], 0) == 1
    assert skip(["--", "state", "rm"], 0) == 1
    # The behaviour A12 exists for: if it stops, re-read A12, do not delete it.
    assert skip(["--unknown-flag", "state", "rm", "x"], 0) == 2
    assert crew_guards._TF_READ_ONLY_PAIRS["state"] <= crew_oneway.STATE_READ
    assert {"run", "run-all"} <= crew_guards._TF_OPS
    assert "exec" not in crew_guards._TF_OPS
    assert skip(["--unknown-flag", "exec", "--", "terraform", "state", "rm", "x"], 0) == 3
    # The behaviour A13 exists for.
    assert skip(["exec", "--unknown-flag", "terraform", "state", "rm", "x"], 1) == 3


def test_the_head_prefixes_are_a_superset_of_the_never_tripwire():
    assert crew_never.HEAD_PREFIXES <= crew_oneway.HEAD_PREFIXES
    assert {"if", "elif", "while", "until"} <= crew_oneway.HEAD_PREFIXES


# --- policy binding --------------------------------------------------------------------------

def _emitted():
    names = set(crew_oneway.OPERATIONS_EMITTED)
    for shell, command, _ in MUST_BLOCK:
        names.update(run(crew_oneway, command, shell)["operations"])
    for command, _ in COULD_NOT_TELL + KNOWN_OVER_REPORTS + KNOWN_OVER_REPORTS_CNT:
        names.update(run(crew_oneway, command)["operations"])
    for tool, tool_input in FILE_TOOL_BLOCK + FILE_TOOL_UNSEEN:
        names.update(_tool(tool, tool_input)["operations"])
    for shell, command, _op, _rule, ctx in GIT_BLOCK + GIT_CNT:
        names.update(run(crew_oneway, command, shell, ctx_of(ctx))["operations"])
    for _shape, _rule, _verdict, operation in crew_oneway.SHAPES:
        names.update([operation] if operation else [])
    return names


EMITTED = (OP, BR, WT)


def test_the_emitted_names_are_human_rows_the_owner_answers():
    assert _emitted() == set(EMITTED) == set(crew_oneway.OPERATIONS_EMITTED)
    for name in EMITTED:
        assert crew_policy.OPERATIONS[name].lane == "human"
        for presence in crew_policy.PRESENCE:
            for tier in crew_policy.TIERS:
                got = crew_policy.decide({"operation": name, "presence": presence, "tier": tier,
                                          "machine_layer": "clear"})
                assert (got["outcome"], got["rule"]) == ("ask-owner", "human"), got


@pytest.mark.parametrize("name", EMITTED)
def test_nothing_waves_a_one_way_row_through(name):
    emergency = {"declared_by": "owner", "incident": "i", "target": "t",
                 "action": name, "expiry": "2999-01-01T00:00:00Z", "uses_left": 1}
    for presence in crew_policy.PRESENCE:
        for tier in crew_policy.TIERS:
            for layer in crew_policy.MACHINE_LAYER:
                for provenance in crew_policy.PROVENANCE:
                    got = crew_policy.decide({
                        "operation": name, "presence": presence, "tier": tier,
                        "machine_layer": layer, "provenance": provenance,
                        "plan_covers": True, "attested": True, "prodcheck": "pass",
                        "target": "t", "emergency": emergency})
                    assert got["outcome"] not in ("allow", "ask-routine"), got


# --- output ----------------------------------------------------------------------------------

TARGETS = ("aws_s3_bucket.x", "x.tfstate", "out.txt", "envs/prod/terraform.tfstate")
OUTPUT_LINES = (
    "terraform state rm aws_s3_bucket.x > out.txt",
    "cd infra && terraform state push x.tfstate 2> out.txt",
    "terraform import aws_s3_bucket.x b >> out.txt",
    "rm envs/prod/terraform.tfstate",
    "echo {} > envs/prod/terraform.tfstate",
)
OUTPUT_PAYLOAD = {"tool_name": "Write",
                  "tool_input": {"file_path": "envs/prod/terraform.tfstate", "content": "{}"}}


def test_no_finding_carries_a_word_of_the_command():
    for command in OUTPUT_LINES:
        shown = json.dumps(run(crew_oneway, command))
        for target in TARGETS:
            assert target not in shown, (command, shown)
    shown = json.dumps(crew_oneway.judge_payload(OUTPUT_PAYLOAD))
    assert '"hit"' in shown and "tfstate\"" not in shown and "envs" not in shown, shown
    for command in ("git branch -D secret-branch-x", "git worktree remove /w/secret-dir",
                    "git push origin :secret-branch-x"):
        shown = json.dumps(run(crew_oneway, command, ctx=own()))
        assert '"hit"' in shown and "secret" not in shown, shown


# --- inertness -------------------------------------------------------------------------------

def _plugin_files():
    for root, dirs, files in os.walk(PLUGIN):
        dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__")]
        for name in files:  # every file: a .cmd or .toml wrapper counts too
            yield os.path.join(root, name)


def test_nothing_in_the_plugin_reaches_the_tripwire_yet():
    mine = {os.path.normcase(MODULE), os.path.normcase(ME)}
    hits = []
    for path in _plugin_files():
        if os.path.normcase(path) in mine:
            continue
        with open(path, "rb") as handle:
            if b"crew_oneway" in handle.read():
                hits.append(os.path.relpath(path, PLUGIN))
    assert hits == [], "report-only until a later ticket wires it"


def _imports(path):
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_direct_imports_are_the_standard_library_and_two_modules():
    allowed = {"crew_gitallow", "crew_guards"}
    for name in _imports(MODULE):
        assert name in sys.stdlib_module_names or name in allowed, name


def test_the_module_never_calls_tf_skip_options():
    """A12: the helper's one-step reading is restated in `_takes_value` and
    pinned to it at every index above; the module itself never calls it."""
    names = {node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
             for node in ast.walk(ast.parse(source()))}
    assert "tf_skip_options" not in names
    assert {"_TF_GLOBAL_VALUE_OPTS", "_TF_GLOBAL_FLAG_OPTS", "_TF_OPS", "_HOLE"} <= names


def test_the_module_declares_itself_report_only():
    assert crew_oneway.REPORT_ONLY is True
    assert "REPORT-ONLY" in source()
    assert "crew_never" not in source()
    assert "crew_policy" not in source()


def _tree(path):
    return sorted(os.path.relpath(os.path.join(r, f), path)
                  for r, _, files in os.walk(path) for f in files)


def test_importing_loads_no_policy_hook_never_or_coord_and_writes_nothing(tmp_path):
    cwd, home = tmp_path / "cwd", tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    env = _isolated_env(home)
    code = ("import json, sys; sys.path.insert(0, sys.argv[1]); before = set(sys.modules); "
            "import crew_oneway; crew_oneway.judge('terraform state rm x'); "
            "print(json.dumps(sorted(set(sys.modules) - before)))")
    before = (_tree(cwd), _tree(home))
    done = subprocess.run([sys.executable, "-c", code, SCRIPTS], cwd=cwd, env=env,
                          capture_output=True, text=True, encoding="utf-8", check=False,
                          timeout=120)
    assert done.returncode == 0 and done.stderr == "", done.stderr
    loaded = set(json.loads(done.stdout))
    assert "crew_oneway" in loaded
    assert not loaded & {"crew_policy", "crew_hook", "crew_never", "crew_coord"}, loaded
    assert (_tree(cwd), _tree(home)) == before == ([], [])


# What a child Python needs to start; nothing else of this process's
# environment reaches the probes (no tokens, no PYTHONPATH, no crew settings).
_ENV_KEPT = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC")


def _isolated_env(home):
    env = {key: value for key, value in os.environ.items() if key.upper() in _ENV_KEPT}
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
                "XDG_CACHE_HOME", "XDG_STATE_HOME", "TEMP", "TMP", "TMPDIR"):
        env[key] = str(home)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def test_the_probes_inherit_no_setting_from_this_process(monkeypatch, tmp_path):
    monkeypatch.setenv("CREW_R34A_CANARY", "1")
    monkeypatch.setenv("PYTHONPATH", "nowhere")
    env = _isolated_env(tmp_path)
    assert "CREW_R34A_CANARY" not in env and "PYTHONPATH" not in env
    assert {key.upper() for key in env} <= set(_ENV_KEPT) | {
        "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
        "XDG_STATE_HOME", "TEMP", "TMP", "TMPDIR", "PYTHONDONTWRITEBYTECODE", "PYTHONIOENCODING"}


def test_the_cli(tmp_path):
    env = _isolated_env(tmp_path)

    def cli(*args, stdin=None):
        return subprocess.run([sys.executable, MODULE, *args], input=stdin, capture_output=True,
                              text=True, encoding="utf-8", check=False, timeout=120,
                              cwd=tmp_path, env=env)
    done = cli("judge", "--", "terraform state rm x")
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "hit"
    done = cli("judge", "--shell", "powershell", "--", "terraform state list 2>&1")
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "clear"
    done = cli("judge", "--", "terraform state $SUB x")
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "could-not-tell"
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "terraform taint x"}})
    done = cli("payload", stdin=payload)
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "hit"
    done = cli("shapes")
    assert done.returncode == 0
    lines = [line.split("\t") for line in done.stdout.splitlines()]
    assert [(r, v, o) for _, r, v, o in lines] == [
        (r, v, o or "-") for _, r, v, o in crew_oneway.SHAPES]
    # R-34c: the context flags (C15).
    done = cli("judge", "--", "git branch -D feature-x")
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "could-not-tell"
    # Review 5 (N1, F5): the place needs a root for an own branch to be clear, and on
    # Windows `/w/r34` has no drive; `own()` builds it for the platform's path module.
    w34 = own()["cwd"]
    flags = ("--cwd", w34, "--own-branch", "worktree-R-34", "--own-branch", "feat/r-34-x",
             "--own-worktree", w34)
    done = cli("judge", *flags, "--", "git branch -D feature-x")
    assert done.returncode == 0 and json.loads(done.stdout)["operations"] == [BR]
    assert json.loads(done.stdout)["verdict"] == "hit"
    done = cli("judge", *flags, "--", "git branch -D feat/r-34-x")
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "clear"
    done = cli("judge", *flags, "--", "git worktree remove ../r35")
    assert done.returncode == 0 and json.loads(done.stdout)["operations"] == [WT]
    assert cli("payload", stdin="not json").returncode == 2
    # an integer longer than int() converts is still JSON: the field is not
    # read, so the verdict is the command's.
    done = cli("payload", stdin=payload[:-1] + ', "n": ' + "9" * 5000 + "}")
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "hit", done.stderr[-300:]
    done = cli("payload", stdin='{"tool_name": "Bash", "tool_input": {"command": 12}}')
    assert done.returncode == 0 and json.loads(done.stdout)["verdict"] == "could-not-tell"
    # JSON nested deeper than this Python reads (RecursionError on 3.11) is
    # still a judgement: exit 0 and a verdict that is not `clear` or `hit`.
    for deep in ("[" * 1500 + "]" * 1500, "[" * 200000 + "]" * 200000):
        done = cli("payload", stdin=deep)
        assert done.returncode == 0, done.stderr[-300:]
        assert json.loads(done.stdout)["verdict"] in ("could-not-tell", "not-a-command")
    assert cli("frobnicate").returncode == 2
    assert cli("judge", "--shell", "zsh", "--", "x").returncode == 2


# --- sabotage: each weakened copy must turn a named case red --------------------------------

def case_block_state_rm(mod):
    assert_hit(mod, "terraform state rm aws_s3_bucket.x", "tf-state-write")


def case_block_import(mod):
    assert_hit(mod, "terraform import aws_s3_bucket.x b", "tf-import")


def case_block_taint(mod):
    assert_hit(mod, "terraform taint x", "tf-taint")


def case_block_run_unwrap(mod):
    assert_hit(mod, "terragrunt run -- state rm x", "tf-state-write")


def case_allow_state_show(mod):
    assert_clear(mod, "terraform state show x")


def case_allow_help(mod):
    assert_clear(mod, "terraform state rm -help")


def case_allow_with_no_context(mod):
    assert_clear(mod, "terraform state list", ctx=None)


def case_cnt_state_sub(mod):
    assert_cnt(mod, "terraform state $SUB x", "tf-state-unseen")


def case_no_target_in_output(mod):
    for command in OUTPUT_LINES:
        shown = json.dumps(run(mod, command))
        for target in TARGETS:
            assert target not in shown, (command, target)


def case_block_raw_chain(mod):
    assert_hit(mod, "cd infra && terraform state rm x", "tf-state-write")


def case_block_prefix_then(mod):
    assert_hit(mod, "if true; then terraform state rm x; fi", "tf-state-write")


def case_block_prefix_do(mod):
    assert_hit(mod, "for d in a; do terraform state rm x; done", "tf-state-write")


def case_block_prefix_bang(mod):
    assert_hit(mod, "! terraform state rm x", "tf-state-write")


def case_block_prefix_command(mod):
    assert_hit(mod, "command terraform state rm x", "tf-state-write")


def case_allow_fd_copy(mod):
    assert_clear(mod, "terraform state list 2>&1")


def case_reader_clobber(mod):
    assert mod.raw_segments("echo {} >| f") == [seg(["echo"], [(">|", "f")])]


def case_reader_amp(mod):
    assert mod.raw_segments("cmd &> f") == [seg(["cmd"], [("&>", "f")])]


def case_block_unknown_option_state(mod):
    assert_hit(mod, "terragrunt --unknown-flag state rm x", "tf-state-write")


def case_skip_rows_with_alternates(mod):
    wrong = [(args, mod.skip_options(args, 0), expected) for args, expected in SKIP_ROWS
             if expected[1] and mod.skip_options(args, 0) != expected]
    assert wrong == [], wrong


def case_block_swallowed_exec_dashdash(mod):
    assert_hit(mod, "terragrunt --unknown-flag exec -- terraform state rm x", "tf-state-write")


def case_block_swallowed_exec_bare(mod):
    assert_hit(mod, "terragrunt --unknown-flag exec terraform state rm x", "tf-state-write")


def case_long_exec_chain(mod):
    try:
        assert_hit(mod, "terragrunt exec -- " * 300 + "terraform state rm x", "tf-state-write")
    except RecursionError as exc:
        raise AssertionError("no verdict: RecursionError") from exc


def case_block_log_disable_exec(mod):
    assert_hit(mod, "terragrunt --log-disable exec -- terraform state rm x", "tf-state-write")


def case_exec_skip_row(mod):
    args = ["--unknown-flag", "exec", "--", "terraform", "state", "rm", "x"]
    assert mod.skip_options(args, 0) == (3, [1])


def case_ambiguous_literal(mod):
    assert mod.AMBIGUOUS_SUBS == {"state", "import", "taint", "untaint", "force-unlock",
                                  "refresh", "exec"}


def case_cnt_exec_options_no_dashdash(mod):
    assert_cnt(mod, "terragrunt exec --unknown-flag terraform state rm x", "tg-exec-unseen")


def case_cnt_swallowed_exec_options(mod):
    assert_cnt(mod, "terragrunt --unknown-flag exec --other terraform plan", "tg-exec-unseen")


def case_tie_keeps_earlier(mod):
    result = assert_cnt(mod, "terragrunt --unknown-flag state")
    assert rules(result) == ["tf-state-unseen"], result


def case_block_glued_digit(mod):
    assert_hit(mod, "terraform state list2>&1", "tf-state-write")


def case_block_marker_in_command(mod):
    assert_hit(mod, "terraform state \x01name list show > out.txt", "tf-state-write")


def case_one_finding_with_dangling(mod):
    result = run(mod, "terraform state rm x >")
    assert rules(result) == ["tf-state-write"], result


def case_block_ps_all_streams(mod):
    assert_hit(mod, "terraform *>&1 state rm x", "tf-state-write", shell="powershell")


def case_bash_star_is_a_word(mod):
    assert mod.raw_segments("a *>&1") == [seg(["a", "*"])]


def case_long_swallowed_exec_chain_is_linear(mod):
    def make(n):
        return "terragrunt " + "--unknown exec " * n + "terraform state rm x"
    assert_hit(mod, make(GROWTH_BIG), "tf-state-write")
    assert_linear(mod, make)


def case_long_git_delete_chain_is_linear(mod):
    def make(n):
        return "terragrunt " + "exec -- git branch -D a " * n
    assert_hit(mod, make(GROWTH_BIG), DEL, op=BR, ctx=own())
    assert_linear(mod, make, own())


def case_long_git_shared_head_is_linear(mod):
    def make(n):
        return ("terragrunt exec -- " + "exec " * n + "git " + "-c a.b=c " * n
                + "branch -D feature-x")
    assert_hit(mod, make(GROWTH_BIG), DEL, op=BR, ctx=own())
    assert_linear(mod, make, own())


def case_long_stacked_dash_c_is_linear(mod):
    """Fix round 3. The directory of `git -C x -C x ...` is timed alone, at
    sizes where re-normalising the growing path at each `-C` dominates."""
    assert_hit(mod, "git " + "-C x " * GROWTH_BIG + "branch -D feature-x", DEL, op=BR,
               ctx=own())
    assert_grows_linearly(lambda n: mod._effective(own()["cwd"], ("x",) * n), 4000, 16000)


def case_long_stacked_colon_dash_c_is_linear(mod):
    """Fix round 4. A value holding a colon may reset the path and, on POSIX
    (or on its own drive on Windows), does not: timed alone under both path
    modules, at sizes where re-copying the growing path dominates."""
    value = "a:" + "b" * 50
    kept = mod._PATH
    try:
        for pathmod in (posixpath, ntpath):
            mod._PATH = pathmod
            cwd = own(pathmod)["cwd"]
            assert mod._effective(cwd, (value,) * 3).count("b" * 50) == 3
            assert_grows_linearly(lambda n, cwd=cwd: mod._effective(cwd, (value,) * n),
                                  4000, 16000)
    finally:
        mod._PATH = kept


# Review 5 (N1, F5): an own place needs a root, and where paths have drives
# `/w` has none, so the long rows' paths start at a drive there. Written with
# `/`, which both path modules read and no shell escapes.
ROOTED_W = "C:/w/" if os.path is ntpath else "/w/"


def _own_deletes(n):
    """Fix round 6: `n` own-worktree removes and `n` own-branch deletes run
    inside them, against own lists of `n` entries each. The paths are
    written with `/`, which both path modules read and no shell escapes."""
    worktrees = [f"{ROOTED_W}o{i}" for i in range(n)]
    ctx = {"cwd": worktrees[0], "own_branches": [f"b{i}" for i in range(n)],
           "own_worktrees": worktrees}
    command = "; ".join(f"git worktree remove {path}; git -C {path} branch -D b{i}"
                        for i, path in enumerate(worktrees))
    return command, ctx


def case_long_own_lists_are_linear(mod):
    """Fix round 6: the own lists are indexed once per judgement, so deletes
    and lists growing together stay linear (rescanning both lists at every
    delete took 0.13/0.35/1.25 s at 500/1000/2000, review round 6)."""
    built = {n: _own_deletes(n) for n in (50, 500, 2000)}
    assert_clear(mod, built[50][0], ctx=built[50][1])
    assert_grows_linearly(lambda n: run(mod, built[n][0], ctx=built[n][1]), 500, 2000)


def _long_cwd_deletes(n):
    """Fix round 7: `n` deletes, each under its own `-C x{i}`, over a cwd of
    `n` components that is the one own worktree, so the command and the
    cwd grow together. Resolving each `-C` by copying the cwd made that
    quadratic (Codex, review round 7: 0.79/2.68/9.84/38.12 s at
    500/1000/2000/4000). Each component is padded so copying the cwd
    dominates (measured, fix round 7, 250 -> 1000: 3.7x, 11.2x with
    mutation C-base)."""
    cwd = ROOTED_W + "/".join(f"d{i}" + "x" * 40 for i in range(n))
    ctx = {"cwd": cwd, "own_branches": ["own"], "own_worktrees": [cwd]}
    command = "; ".join(f"git -C x{i} branch -D own; git -C x{i} worktree remove ../x{i}"
                        for i in range(n))
    return command, ctx


def case_long_distinct_dash_c_over_long_cwd_is_linear(mod):
    built = {n: _long_cwd_deletes(n) for n in (50, 250, 1000)}
    result = run(mod, built[50][0], ctx=built[50][1])
    assert result["verdict"] == "hit" and result["operations"] == [WT], result
    assert rules(result) == [WDEL] * 50, result  # every branch delete clear
    assert_grows_linearly(lambda n: run(mod, built[n][0], ctx=built[n][1]), 250, 1000)


def case_long_same_delete_over_long_cwd_is_linear(mod):
    """CLDDEV-121 comment 53310, item 4: the same own delete, over a cwd
    that grows with the command and is the own worktree."""
    def judge_at(n):
        cwd = ROOTED_W + "/".join(f"d{i}" + "x" * 40 for i in range(n))
        return run(mod, "git branch -D own; " * n,
                   ctx={"cwd": cwd, "own_branches": ["own"], "own_worktrees": [cwd]})
    assert judge_at(50)["verdict"] == "clear"
    assert_grows_linearly(judge_at, 250, 1000)


TIMED_CASES = frozenset(("case_long_same_delete_over_long_cwd_is_linear",
                         "case_long_other_commands_are_read_once",
                         "case_long_swallowed_exec_chain_is_linear",
                         "case_long_git_delete_chain_is_linear",
                         "case_long_git_shared_head_is_linear",
                         "case_long_stacked_dash_c_is_linear",
                         "case_long_stacked_colon_dash_c_is_linear",
                         "case_long_own_lists_are_linear",
                         "case_long_distinct_dash_c_over_long_cwd_is_linear",
                         "case_long_doubted_heads_are_linear",
                         "case_long_arithmetic_openers_are_linear",
                         "case_long_powershell_blocks_are_linear",
                         "case_long_powershell_dot_calls_are_linear",
                         "case_long_review_8_walks_are_linear",
                         "case_long_review_9_readings_are_linear"))


# R-34c fix round 7.
def case_block_continued_branch_behind_hit(mod):
    """A continuation's joined reading is kept beside an equal hit."""
    result = run(mod, "git branch \\\n-D other; terraform state rm x", ctx=own())
    assert result["verdict"] == "hit", result
    assert result["operations"] == sorted([BR, OP]), result
    assert DEL in rules(result), result


def case_cnt_push_delete_expanded_tag(mod):
    assert_cnt(mod, "git push --delete origin refs/tags/$X", "branch-target-unseen", op=BR,
               ctx=own())


def case_cnt_update_ref_glob(mod):
    assert_cnt(mod, "git update-ref -d refs/h*/feature-x", "branch-target-unseen", op=BR,
               ctx=own())


def case_cnt_branch_expanded_flags(mod):
    assert_cnt(mod, "git branch $FLAGS feature-x", "branch-target-unseen", op=BR, ctx=own())


def case_cnt_push_expanded_refspec(mod):
    assert_cnt(mod, "git push origin $SPEC", "branch-target-unseen", op=BR, ctx=own())


def case_allow_branch_format_literal_percent(mod):
    """A plain-pass word is a literal: `%` there expands to nothing."""
    assert_clear(mod, "git branch --list --format '%(refname:short)'", ctx=own())


def case_cnt_worktree_globbed_sub(mod):
    assert_cnt(mod, "git worktree rem* ../r35", "worktree-target-unseen", op=WT, ctx=own())


def case_cnt_double_slash_root_not_slash(mod):
    """POSIX keeps `//` apart from `/`: an own `//` holds no `/w/r34`."""
    kept = mod._PATH
    try:
        mod._PATH = posixpath
        assert_cnt(mod, "git branch -D own", "branch-own-outside", op=BR,
                   ctx={"cwd": "/w/r34", "own_branches": ["own"], "own_worktrees": ["//"]})
        assert_clear(mod, "git branch -D own",
                     ctx={"cwd": "//w/r34", "own_branches": ["own"], "own_worktrees": ["//"]})
        assert_clear(mod, "git branch -D own",
                     ctx={"cwd": "/w/r34", "own_branches": ["own"], "own_worktrees": ["/"]})
    finally:
        mod._PATH = kept


# R-34c fix round 6.
def case_cnt_continued_assignment(mod):
    assert_cnt(mod, "GIT_\\\nDIR=/o/.git git branch -D worktree-R-34", "git-repo-unseen",
               op=BR, ctx=own())


def case_block_continued_delete(mod):
    assert_hit(mod, "git branch \\\n-D feature-x", DEL, op=BR, ctx=own())


def case_cnt_assign_git_common_dir(mod):
    assert_cnt(mod, "GIT_COMMON_DIR=/o/.git git branch -D worktree-R-34", "git-repo-unseen",
               op=BR, ctx=own())


def case_block_unc_share_root(mod):
    kept = mod._PATH
    try:
        mod._PATH = ntpath
        share = "\\\\server\\share"
        ctx = {"cwd": "C:\\w", "own_branches": [], "own_worktrees": [share + "\\own"]}
        assert_hit(mod, "git -C //server/share/own -C //server/share worktree remove .", WDEL,
                   op=WT, ctx=ctx)
        assert_clear(mod, "git -C //server/share/own worktree remove .", ctx=ctx)
    finally:
        mod._PATH = kept


def case_allow_quoted_list_format(mod):
    assert_clear(mod, 'git branch --list --format "a b" > out', ctx=own())
    assert_clear(mod, 'git --namespace=n branch --list --format "a b" > out', ctx=own())


def case_allow_push_matching_refspec(mod):
    assert_clear(mod, "git push origin :", ctx=own())
    assert_clear(mod, "git push origin +:", ctx=own())


def case_block_update_ref_delete(mod):
    assert_hit(mod, "git update-ref -d refs/heads/feature-x", DEL, op=BR, ctx=own())


def case_allow_update_ref_own(mod):
    assert_clear(mod, "git update-ref -d refs/heads/worktree-R-34", ctx=own())


def case_cnt_push_mirror(mod):
    assert_cnt(mod, "git push --mirror origin", "push-prune", op=BR, ctx=own())


def case_cnt_quoted_option_in_a_list(mod):
    """A misread word that could be an option keeps a non-delete unseen.
    Fix round 7: no `$` in it, which `_expanded_selector` now catches too."""
    assert_cnt(mod, "git branch --list --del\"ete\" worktree-R-34 > out.txt",
               "branch-target-unseen", op=BR, ctx=own())


def case_cnt_quoted_env_assignment(mod):
    assert_cnt(mod, 'env GIT_"DIR"=/o/.git git branch -D worktree-R-34 > out.txt',
               "git-repo-unseen", op=BR, ctx=own())


def case_block_quoted_prefix(mod):
    assert_hit(mod, 'su"do" git branch -D feature-x > out.txt', DEL, op=BR, ctx=own())


def case_cnt_repo_unseen_before_misread_target(mod):
    result = assert_cnt(mod, "git --git-dir=/o/.git branch -D '(worktree-R-34)' > out.txt",
                        "git-repo-unseen", op=BR, ctx=own())
    assert rules(result) == ["git-repo-unseen"]


def case_block_fd_copy_glued_to_a_word(mod):
    assert_hit(mod, "terraform state >&2list rm x.y", "tf-state-write")


def case_cnt_swallowed_unseen_sub(mod):
    assert_cnt(mod, "terraform --unknown $SUB x", "tf-sub-unseen")


def case_block_empty_here_string(mod):
    assert_hit(mod, 'terraform <<< "" state rm x', "tf-state-write")
    assert mod.raw_segments('cat <<< "" x') == [seg(["cat", "x"], [("<<<", "")])]


def case_block_quoted_here_string_with_a_space(mod):
    assert_hit(mod, 'terraform <<< "a b" state rm x', "tf-state-write")


def case_cnt_unclosed_quoted_target(mod):
    assert_cnt(mod, 'terraform <<< "a; b" state rm x', "redirect-target-unseen")


def case_block_escaped_quote_in_target(mod):
    assert_hit(mod, r'terraform <<< "a\" b" state rm x', "tf-state-write")
    assert_hit(mod, 'terraform *> "a`" b" state rm x', "tf-state-write", shell="powershell")


def case_block_quote_opened_inside_target(mod):
    assert_hit(mod, 'terraform <<< a" b" state rm x', "tf-state-write")


def case_allow_escaped_space_in_target(mod):
    assert_clear(mod, r"terraform <<< x\ state rm y")


def case_reader_operator_inside_quoted_target(mod):
    assert mod.raw_segments('a >"b>c" d') == [seg(["a", "d"], [(">", "b>c")])]
    assert mod.raw_segments('a > "b > c" d') == [seg(["a", "d"], [(">", "b > c")])]


def case_block_help_in_a_comment(mod):
    # The quote keeps F2's line reader off, so the segment's own comment
    # rule is what drops `-help` here.
    assert_hit(mod, 'terraform state rm "x" # -help', "tf-state-write")


def case_block_help_in_a_comment_powershell(mod):
    assert_hit(mod, 'terraform state rm "x" # -help', "tf-state-write", shell="powershell")


def case_cnt_comment_as_target(mod):
    assert_cnt(mod, "terraform state list > # out.txt", "redirect-target-unseen")


def case_allow_quoted_hash_then_help(mod):
    assert_clear(mod, 'terraform state rm x "#" -help')
    assert mod.raw_segments('a "#" b') == [seg(["a", "#", "b"])]


# R-34b cases.

def case_allow_cp_source(mod):
    assert_clear(mod, "cp terraform.tfstate /tmp/inspect.json")


def case_block_redirect(mod):
    assert_hit(mod, "echo {} > terraform.tfstate", "tfstate-redirect")


def case_cnt_other_head(mod):
    assert_cnt(mod, "chmod 600 terraform.tfstate", "tfstate-head-unseen")


def case_block_write_tool(mod):
    got = mod.judge_payload({"tool_name": "Write",
                             "tool_input": {"file_path": "infra/terraform.tfstate"}})
    assert got["verdict"] == "hit", got


def case_block_git_rm(mod):
    assert_hit(mod, "git rm terraform.tfstate", "tfstate-git-remove")


def case_allow_git_diff(mod):
    assert_clear(mod, "git diff terraform.tfstate")


# Review round 2: one assertion per case, so a mutation that names several
# cases proves each input it lists goes red, not only the first.

def case_allow_terraform_head_precedence_show(mod):
    assert_clear(mod, "terraform show terraform.tfstate")


def case_allow_terraform_head_precedence_plan(mod):
    assert_clear(mod, "terraform plan -state=terraform.tfstate")


def case_block_glued_redirect_attached(mod):
    assert_hit(mod, "echo {} >terraform.tfstate", "tfstate-redirect")


def case_block_glued_redirect_braces(mod):
    assert_hit(mod, "echo {}>terraform.tfstate", "tfstate-redirect")


def case_block_glued_redirect_fd(mod):
    assert_hit(mod, "echo {} 1>terraform.tfstate", "tfstate-redirect")


def case_allow_state_fd_copy(mod):
    assert_clear(mod, "cat terraform.tfstate 2>&1")


def case_allow_input_redirect(mod):
    assert_clear(mod, "cat < terraform.tfstate")


def case_allow_input_here_string(mod):
    assert_clear(mod, "cat <<< terraform.tfstate")


def case_allow_plain_pass_quoted_operator_commit(mod):
    assert_clear(mod, 'git commit -m "a > terraform.tfstate"')


def case_allow_plain_pass_quoted_operator_echo(mod):
    assert_clear(mod, 'echo "a>terraform.tfstate"')


def case_allow_git_commit(mod):
    assert_clear(mod, 'git commit -m "stop tracking terraform.tfstate"')


def _file_tool_hit(mod, tool, tool_input):
    got = mod.judge_payload({"tool_name": tool, "tool_input": tool_input})
    assert got["verdict"] == "hit", (tool, got)


def case_block_notebook_edit(mod):
    _file_tool_hit(mod, *FILE_TOOL_BLOCK[2])


def case_block_multiedit(mod):
    _file_tool_hit(mod, *FILE_TOOL_BLOCK[3])


def case_cnt_write_tool_without_path(mod):
    got = mod.judge_payload({"tool_name": "Write", "tool_input": {"content": "x"}})
    assert got["verdict"] == "could-not-tell", got


def case_reader_target_whitespace(mod):
    assert mod.raw_segments("cat <<< 'a  b c' x") == [seg(["cat", "x"], [("<<<", "a  b c")])]


def case_block_redirect_state_before_expansion(mod):
    assert_hit(mod, 'cat x.json > "$D/terraform.tfstate"', "tfstate-redirect")


def case_block_inplace(mod):
    assert_hit(mod, "sed -i s/a/b/ terraform.tfstate", "tfstate-inplace")
    assert_hit(mod, "perl -pi -e s/a/b/ terraform.tfstate", "tfstate-inplace")


def case_block_exec_unwraps_a_state_head(mod):
    assert_hit(mod, "terragrunt exec -- rm terraform.tfstate", "tfstate-remove")


def case_cnt_option_value(mod):
    assert_cnt(mod, "git diff --output=terraform.tfstate", "tfstate-option-value")
    assert_cnt(mod, "cat --x=terraform.tfstate", "tfstate-option-value")


def case_cnt_input_target_held(mod):
    assert_cnt(mod, "cat < terraform.tfstate > $OUT", "tfstate-redirect-unseen")


def case_allow_after_dashdash_cat(mod):
    assert_clear(mod, "cat -- -report.tfstate")


def case_allow_after_dashdash_git(mod):
    assert_clear(mod, "git diff -- -report.tfstate")


def case_cnt_sed_operand_after_dashdash(mod):
    assert_cnt(mod, "sed -- -i terraform.tfstate", "tfstate-head-unseen")


def case_block_quoted_parts_target(mod):
    assert_hit(mod, 'echo x > terra"form.tf"state', "tfstate-redirect")


def case_reader_target_keeps_brackets(mod):
    assert mod.raw_segments('echo x >"a  (  b.tfstate"') == [
        seg(["echo", "x"], [(">", "a  (  b.tfstate")])]
    assert mod.raw_segments("( echo x ) > ( out") == [seg(["echo", "x"], [(">", "out")])]


# Review round 2.

def case_block_cp_option_shaped_operand(mod):
    assert_hit(mod, "cp src -- -name.tfstate.bak=notes.txt", "tfstate-overwrite")


def case_block_rm_option_shaped_operand(mod):
    assert_hit(mod, "rm -- -name.tfstate.bak=notes.txt", "tfstate-remove")


def case_block_git_rm_option_shaped_operand(mod):
    assert_hit(mod, "git rm -- -name.tfstate.bak=notes.txt", "tfstate-git-remove")


def case_block_quoted_parts_word(mod):
    assert_hit(mod, 'rm terra"form.tf"state > /dev/null', "tfstate-remove")


def case_block_escaped_target(mod):
    assert_hit(mod, r"echo x > terraform.tfstat\e", "tfstate-redirect")


def case_block_escaped_target_powershell(mod):
    assert_hit(mod, "echo x > terraform.tfstat`e", "tfstate-redirect", shell="powershell")


# F2: the allow-list comment reader.

def case_allow_comment_ends_the_line(mod):
    assert_clear(mod, "echo ok # x; terraform state rm x")


def case_allow_comment_ends_the_line_powershell(mod):
    assert_clear(mod, "echo ok # x; terraform state rm x", shell="powershell")


def case_block_comment_stops_at_newline(mod):
    assert_hit(mod, "echo ok # x\nterraform state rm x", "tf-state-write")


def case_block_comment_stops_at_carriage_return(mod):
    assert_hit(mod, "echo ok # x\rterraform state rm x", "tf-state-write", shell="powershell")


def case_block_hash_inside_a_word(mod):
    assert_hit(mod, "echo a#b; terraform state rm x", "tf-state-write")


def case_block_hash_in_quotes(mod):
    assert_hit(mod, 'git commit -m "a # b"; terraform state rm x', "tf-state-write")


def case_block_hash_in_substitution(mod):
    assert_hit(mod, 'echo "$(echo "a # b")"; terraform state rm x', "tf-state-write")


def case_block_ps_block_comment(mod):
    assert_hit(mod, "echo ok <# c #> ; terraform state rm x", "tf-state-write",
               shell="powershell")


def case_block_escaped_separator_bash(mod):
    assert_hit(mod, r"echo a\;#b; terraform state rm x", "tf-state-write")


def case_block_escaped_separator_powershell(mod):
    assert_hit(mod, "echo a`;#b; terraform state rm x", "tf-state-write", shell="powershell")


def case_block_unit_separator_whitespace(mod):
    assert_hit(mod, "echo a\x1f#b; terraform state rm x", "tf-state-write", shell="powershell")


def case_block_no_break_space(mod):
    assert_hit(mod, "echo a\u00a0#b; terraform state rm x", "tf-state-write")


def case_block_declined_hash_holding_a_quote(mod):
    assert_hit(mod, "echo a\\  # it's\necho 'x # y'; terraform state rm x", "tf-state-write")


# R-34c. Every case runs with the module's own `_PATH` (os.path).

def case_allow_own_branch(mod):
    assert_clear(mod, "git branch -D worktree-R-34", ctx=own())


def case_cnt_no_own_list(mod):
    assert_cnt(mod, "git branch -D feature-x", "branch-owner-unseen", op=BR, ctx={})


def case_block_own_and_other(mod):
    assert_hit(mod, "git branch -D worktree-R-34 feature-x", DEL, op=BR, ctx=own())


def case_allow_remote_delete(mod):
    assert_clear(mod, "git branch -dr origin/feature-x", ctx=own())


def case_block_delete_abbreviation(mod):
    assert_hit(mod, "git branch --del feature-x", DEL, op=BR, ctx=own())


def case_block_push_colon_ref(mod):
    assert_hit(mod, "git push origin :feature-x", DEL, op=BR, ctx=own())


def case_allow_remove_own_worktree_dot(mod):
    assert_clear(mod, "git worktree remove .", ctx=own())


def case_block_dash_c_worktree(mod):
    assert_hit(mod, "git -C ../r35 worktree remove .", WDEL, op=WT, ctx=own())


def case_cnt_dash_c_own_branch_elsewhere(mod):
    assert_cnt(mod, "git -C ../other branch -D worktree-R-34", "branch-own-outside", op=BR,
               ctx=own())


def case_block_dash_c_branch(mod):
    assert_hit(mod, "git -C x branch -D feature-x", DEL, op=BR, ctx=own())


def case_cnt_git_dir(mod):
    assert_cnt(mod, "git --git-dir=/o/.git branch -D worktree-R-34", "git-repo-unseen", op=BR,
               ctx=own())


def case_block_push_delete_before_remote(mod):
    assert_hit(mod, "git push --delete origin feature-x", DEL, op=BR, ctx=own())


def case_cnt_own_branch_other_cwd(mod):
    assert_cnt(mod, "git branch -D worktree-R-34", "branch-own-outside", op=BR,
               ctx=ctx_of("OTHER"))


def case_cnt_own_branch_no_cwd(mod):
    assert_cnt(mod, "git branch -D worktree-R-34", "branch-own-outside", op=BR,
               ctx=ctx_of("NO_CWD"))


def case_cnt_own_branch_prefix_sibling(mod):
    assert_cnt(mod, "git branch -D worktree-R-34", "branch-own-outside", op=BR,
               ctx=ctx_of("R34X"))


def case_allow_own_branch_below_worktree(mod):
    assert_clear(mod, "git branch -D worktree-R-34", ctx=ctx_of("SUB"))


def case_allow_push_delete_tag(mod):
    assert_clear(mod, "git push origin --delete refs/tags/v1", ctx=own())


def case_cnt_push_prune(mod):
    assert_cnt(mod, "git push --prune origin", "push-prune", op=BR, ctx=own())


def case_cnt_namespace(mod):
    assert_cnt(mod, "git --namespace=n branch -D feature-x", "git-repo-unseen", op=BR, ctx=own())


def case_cnt_percent_dash_c(mod):
    assert_cnt(mod, "git -C %D% branch -D feature-x", "git-repo-unseen", op=BR, ctx=own())


def case_block_git_rm_with_context(mod):
    assert_hit(mod, "git rm terraform.tfstate", "tfstate-git-remove", ctx=own())


def case_block_push_attached_o_value(mod):
    assert_hit(mod, "git push -ofoo origin :feature-x", DEL, op=BR, ctx=own())


def case_cnt_namespace_tag_delete(mod):
    assert_cnt(mod, "git --namespace=n push --delete origin refs/tags/v1", "git-repo-unseen",
               op=BR, ctx=own())


def case_cnt_worktree_empty_path(mod):
    assert_cnt(mod, 'git worktree remove ""', "worktree-target-unseen", op=WT, ctx=own())


def case_block_exec_builtin(mod):
    assert_hit(mod, "exec git branch -D feature-x", DEL, op=BR, ctx=own())


# R-34c fix round 3.
def case_block_exec_dashdash(mod):
    assert_hit(mod, "exec -- git branch -D feature-x", DEL, op=BR, ctx=own())
    assert_hit(mod, "terragrunt exec -- exec -- git branch -D feature-x", DEL, op=BR,
               ctx=own())


def case_cnt_quoted_bracket(mod):
    assert_cnt(mod, "git branch -D '(worktree-R-34)' > out.txt", "branch-target-unseen",
               op=BR, ctx=own())
    assert_cnt(mod, "git worktree remove '/w/r34)' > out.txt", "worktree-target-unseen",
               op=WT, ctx=own())


def case_cnt_kept_brace(mod):
    assert_cnt(mod, "git branch -D worktree-R-34} > out.txt", "branch-target-unseen", op=BR,
               ctx=own())


def case_allow_branch_no_delete(mod):
    assert_clear(mod, "git branch -d --no-delete --list feature-x", ctx=own())


def case_block_no_delete_keeps_force_delete(mod):
    assert_hit(mod, "git branch -D --no-delete feature-x", DEL, op=BR, ctx=own())


def case_block_no_delete_as_a_value(mod):
    assert_hit(mod, "git branch -d --sort --no-delete feature-x", DEL, op=BR, ctx=own())


# R-34c fix round 1.
def case_block_branch_sort_value(mod):
    assert_hit(mod, "git branch -D --sort -r feature-x", DEL, op=BR, ctx=own())


def case_block_branch_refs_tags_operand(mod):
    assert_hit(mod, "git branch -D refs/tags/feature-x", DEL, op=BR, ctx=own())


def case_block_branch_refs_heads_operand(mod):
    assert_hit(mod, "git branch -D refs/heads/worktree-R-34", DEL, op=BR, ctx=own())


def case_cnt_worktree_quoted_sub(mod):
    assert_cnt(mod, 'git worktree re"move" ../r35 > out', "worktree-target-unseen", op=WT,
               ctx=own())


def case_cnt_branch_quoted_option(mod):
    assert_cnt(mod, 'git branch --del"ete" feature-x > out', "branch-target-unseen", op=BR,
               ctx=own())


def case_cnt_glob_dash_c(mod):
    ctx = own()
    ctx["own_worktrees"].append(_p(os.path, "w", "[rs]34"))
    assert_cnt(mod, "git -C ../[rs]34 branch -D worktree-R-34", "git-repo-unseen", op=BR,
               ctx=ctx)


# R-34c fix round 2.
def case_cnt_push_dropped_empty_value(mod):
    assert_cnt(mod, 'git push -o "" origin :feature-x > out.txt', "branch-target-unseen",
               op=BR, ctx=own())


def case_cnt_worktree_split_quoted_path(mod):
    assert_cnt(mod, 'git worktree remove /w/r34" backup" > out.txt', "worktree-target-unseen",
               op=WT, ctx=own())


def case_cnt_quoted_global(mod):
    assert_cnt(mod, 'git --git-"dir"=/o/.git branch -D worktree-R-34 > out.txt',
               "git-repo-unseen", op=BR, ctx=own())


def case_cnt_misread_global_moves_the_subcommand(mod):
    for command in ('git -C "" branch -D feature-x > out.txt',
                    'git -c "a.b=x y" branch -D feature-x > out.txt',
                    'git -C "" worktree remove /w/r35 > out.txt',
                    'git -c "a.b=x y" worktree remove /w/r35 > out.txt'):
        assert_cnt(mod, command, "git-sub-unseen", op=None, ctx=own())


def case_cnt_misread_branch_target(mod):
    for command in ('git branch -D worktree-R-"34" > out.txt',
                    'git push origin --delete worktree-R-"34" > out.txt'):
        assert_cnt(mod, command, "branch-target-unseen", op=BR, ctx=own())


def case_cnt_misread_worktree_path(mod):
    assert_cnt(mod, 'git worktree remove /w/r"34" > out.txt', "worktree-target-unseen", op=WT,
               ctx=own())


def case_cnt_quoted_subcommand(mod):
    assert_cnt(mod, 'git wo"rktree" remove /w/r35 > out.txt', "git-sub-unseen", op=None,
               ctx=own())


def case_block_branch_sort_dashdash_value(mod):
    assert_hit(mod, "git branch --sort -- -D feature-x", DEL, op=BR, ctx=own())


def case_allow_branch_value_not_operand(mod):
    assert_clear(mod, "git branch -D --sort refname worktree-R-34", ctx=own())


def case_cnt_assign_git_dir(mod):
    assert_cnt(mod, "GIT_DIR=/o/.git git branch -D worktree-R-34", "git-repo-unseen", op=BR,
               ctx=own())


def case_cnt_assign_git_work_tree(mod):
    assert_cnt(mod, "GIT_WORK_TREE=/o git branch -D worktree-R-34", "git-repo-unseen", op=BR,
               ctx=own())


def case_cnt_assign_git_namespace(mod):
    assert_cnt(mod, "GIT_NAMESPACE=n git branch -D worktree-R-34", "git-repo-unseen", op=BR,
               ctx=own())


# --- R-34c review 4 ---------------------------------------------------------------------------

def _r4(mod, cnt=(), clear=(), hit=(), ctx=None, rule="branch-target-unseen"):
    for command in cnt:
        assert_cnt(mod, command, rule, op=BR, ctx=ctx or own())
    for command in clear:
        assert_clear(mod, command, ctx=ctx or own())
    for command in hit:
        assert_hit(mod, command, DEL, op=BR, ctx=ctx or own())


def _dels(mod, command):
    result = run(mod, command, ctx=own())
    assert result["verdict"] == "hit", result
    return [f for f in result["findings"] if f["rule"] == DEL]


def case_cnt_relative_cwd_climbs_out_of_own(mod):
    """`../home` then `-C ../..` is `../..`, not inside own `.`."""
    kept, mod._PATH = mod._PATH, posixpath
    try:
        rel, out = {"cwd": "../home", "own_branches": ["own"], "own_worktrees": ["."]}, "branch-own-outside"
        _r4(mod, cnt=("git -C ../.. branch -d own", "git -C ../../.. branch -d own"), ctx=rel, rule=out)
        _r4(mod, cnt=("git -C .. branch -d own",), ctx=dict(rel, cwd="home", own_worktrees=["home"]),
            rule=out)
        # Review 5, (b): two must-clear rows stood here (`-C ..` from `home/sub` inside
        # own `home`, `-C ../x` inside own `..`). A relative cwd places an own branch by
        # its spelling only (the coordinator's reading of the owner's rule), so they are
        # could-not-tell now and live in `case_cnt_own_branch_relative_cwd`, beside their
        # rooted versions, which stay clear. With every relative place could-not-tell,
        # the climb rules this case controls change no verdict alone: their MUTATIONS
        # rows remove the root test with them.
    finally:
        mod._PATH = kept


def case_block_continued_second_branch_delete(mod):
    assert len(_dels(mod, "git branch -D first; git branch \\\n-D second")) == 2


def case_block_continued_equal_branch_deletes(mod):
    assert len(_dels(mod, "git branch -D feature-x; git branch \\\n-D feature-x")) == 2


def case_block_continued_delete_named_by_its_segment(mod):
    """The joined `-D a b`, which the written reading never read, is kept."""
    assert [f for f in _dels(mod, "git branch -D a\\\nb; git branch -D feature-x")
            if f["command"] == 0]


def case_allow_push_no_delete_cancels(mod):
    _r4(mod, clear=("git push --delete --no-delete origin feature-x",
                    "git push -d --no-del origin feature-x"),
        hit=("git push --no-delete --delete origin feature-x",))


def case_allow_push_prune_cancelled(mod):
    _r4(mod, clear=("git push --prune --no-prune origin worktree-R-34",
                    "git push --mirror --no-mirror origin worktree-R-34"))
    _r4(mod, cnt=("git push --no-prune --prune origin worktree-R-34",), rule="push-prune")


def case_cnt_branch_globbed_option(mod):
    """A glob that bash could expand to a delete option is unread."""
    _r4(mod, cnt=("git branch --[d]elete feature-x", "git branch -? feature-x",
                  "git push origin --[n]o-verify x", "git update-ref -[x] refs/heads/feature-x"))


def case_allow_branch_glob_led_by_a_name(mod):
    _r4(mod, clear=("git branch --list 'feat*'", "git branch --list feat*"))


def case_cnt_word_inside_a_quoted_space(mod):
    """`-r` in `--format "a -r b"` and `--` in `-o "a -- b"` are misread too."""
    _r4(mod, cnt=('git branch -D --format "a -r b" feature-x > out',
                  'git push -o "a -- b" --delete origin feature-x > out',
                  'git update-ref -m "a -- b" -d refs/heads/feature-x > out'),
        hit=('git branch -D --format "a -r b" feature-x',))


def case_cnt_push_expanded_refspec_beside_own_delete(mod):
    _r4(mod, cnt=("git push origin :worktree-R-34 $SPEC", "git push origin :worktree-R-34 +$SPEC"),
        clear=("git push origin :worktree-R-34 main",))


def case_cnt_branch_expansion_after_a_value_dashdash(mod):
    """`--sort --` takes `--` as its value: options still follow."""
    _r4(mod, cnt=("git branch --sort -- $FLAGS feature-x",
                  "git update-ref -m -- $FLAGS refs/heads/feature-x"),
        clear=("git branch --list -- $PATTERN",))


# --- R-34c independent review (BLOCK) and follow-up L-0949: stricter parsing ------------------
# Written after that review; no reviewer has read these cases or the code they cover.

def _each_cnt(mod, commands, rule, op, ctx=None, shell="bash"):
    for command in commands:
        assert_cnt(mod, command, rule, shell=shell, op=op, ctx=ctx or own())


def _each_clear(mod, commands, ctx=None, shell="bash"):
    for command in commands:
        assert_clear(mod, command, shell=shell, ctx=ctx or own())


def case_cnt_quoted_separator_cuts_a_delete(mod):
    """A separator inside quotes cuts the raw segment before the delete."""
    _r4(mod, cnt=('git push -o "a; b" --delete origin feature-x > out',
                  "git push -o 'a && b' --delete origin feature-x > out",
                  'git push -o "a\nb" --delete origin feature-x > out',
                  'git branch --format "a | b" -D feature-x > out'))


def case_cnt_quoted_separator_cuts_the_globals(mod):
    _each_cnt(mod, ('git -c "x.y=a; b" branch -D feature-x > out',
                    'git -c "x.y=a; b" worktree remove /w/r35 > out'), "git-sub-unseen", None)


def case_cnt_quoted_hash_ends_the_words(mod):
    """A `#` inside quotes is no comment: the words it hides are unread."""
    _r4(mod, cnt=('git push -o "a # b" --delete origin feature-x > out',))
    _each_cnt(mod, ('git -c "x.y=a # b" branch -D feature-x > out',), "git-sub-unseen", None)


def case_cnt_quoted_cut_before_the_head(mod):
    """A quoted cut or a quoted space before the head moves where the head is read."""
    _each_cnt(mod, ('env "A=b; c" git branch -D worktree-R-34 > out',
                    'env "GIT_DIR=/o/.git; x" git branch -D worktree-R-34 > out',
                    'env "A=b c" git branch -D worktree-R-34 > out',
                    'env "A=b; c d" git branch -D worktree-R-34 > out'), "git-repo-unseen", BR)


def case_allow_quoted_cut_beside_a_read(mod):
    """The stricter cut rules keep a command that is no delete clear."""
    _each_clear(mod, ('git commit -m "fix; more" > out', 'git log --format "a | b" > out',
                      "git commit -m 'one\ntwo # three' > out", 'echo "a; b" git status > out',
                      'env "A=b c" git status > out',
                      'git commit -m "one\ngit push origin main\ntwo" > out'))


def case_allow_quote_in_a_comment_carried_nowhere(mod):
    """Comment text holds no quotes: an apostrophe in it opens nothing."""
    _each_clear(mod, ("echo \"$A\" # a; don't b\ngit push -d origin 'worktree-R-34'",))


def case_cnt_escaped_quote_inside_a_quoted_value(mod):
    """An escaped quote does not end the quoted span it stands in."""
    _r4(mod, cnt=('git branch -D --format "a \\" -r b" feature-x > out',
                  'git push -o "a \\" -- b" --delete origin feature-x > out',
                  'git branch -D --format "a \\" -r \\" b" feature-x > out'))


def case_cnt_inline_alias(mod):
    """`-c alias.x=...` makes the word read as the subcommand anything."""
    _each_cnt(mod, ("git -c alias.x='branch -D feature-x' x", "git -c Alias.X=status x",
                    "git -calias.x=branch x -D feature-x", "git --config-env=alias.x=X x",
                    "git --config-env alias.x=X x", "git -c alias.x=status x > out"),
              "git-sub-unseen", None)


def case_allow_config_value_naming_no_alias(mod):
    _each_clear(mod, ("git -c core.pager=cat log", "git -c user.name=alias.x status"))
    assert_hit(mod, "git -c alias.x=y branch -D feature-x", DEL, op=BR, ctx=own())


def case_cnt_expansion_in_a_delete(mod):
    """An expansion anywhere in a delete may add a target (L-0949 items 1, 2)."""
    _r4(mod, cnt=("git push -d $DEST worktree-R-34",
                  "git branch -D --sort $SORT worktree-R-34",
                  "git branch -D -$X worktree-R-34",
                  "git branch -D$X worktree-R-34",
                  "git push --delete --$X origin worktree-R-34",
                  "git push -d -o $OPT origin worktree-R-34",
                  "git push origin :worktree-R-34 main$X",
                  "git update-ref -d -m $WHY refs/heads/worktree-R-34",
                  "git branch -D --sort ref* worktree-R-34"))
    assert_cnt(mod, "git worktree remove --$X .", "worktree-target-unseen", op=WT, ctx=own())


def case_allow_delete_without_an_expansion(mod):
    _each_clear(mod, ("git push -d origin worktree-R-34",
                      "git branch -D --sort refname worktree-R-34 > out",
                      "git update-ref -d -m why refs/heads/worktree-R-34",
                      "git worktree remove --force . > out"))


def case_cnt_expansion_in_the_globals(mod):
    _each_cnt(mod, ("git -$X branch -D worktree-R-34", "git -c $KV branch -D worktree-R-34",
                    "git --no-pager$X branch -D worktree-R-34"), "git-repo-unseen", BR)
    _each_cnt(mod, ("git -c $KV status", "git -$X status", "git -C $DIR status",
                    "git -c $KV branch --list"), "git-sub-unseen", None)


def case_allow_quoted_expansion_as_a_global_value(mod):
    """A wholly quoted value is one word: it cannot add a subcommand."""
    _each_clear(mod, ('git -C "$DIR" status > out', 'git -C "$DIR" branch --list > out',
                      "git -c 'a.b=$X' log > out"))


def case_cnt_powershell_splat(mod):
    _each_cnt(mod, ("git push @params", "git push --delete @dest worktree-R-34",
                    "git branch @flags worktree-R-34"), "branch-target-unseen", BR,
              shell="powershell")
    _each_cnt(mod, ("git worktree remove . @more",), "worktree-target-unseen", WT,
              shell="powershell")
    _each_cnt(mod, ("git -C . @g branch -D worktree-R-34", "git @g status"), "git-sub-unseen",
              None, shell="powershell")


def case_allow_at_word_outside_powershell(mod):
    _each_clear(mod, ("git branch --list @x", "git push origin @"))
    _each_clear(mod, ("git push origin main", "git branch --list x"), shell="powershell")


def case_cnt_worktree_remove_relative_place(mod):
    """A path that is not rooted can equal another worktree's by suffix."""
    kept, mod._PATH = mod._PATH, posixpath
    try:
        rel = {"cwd": "repo", "own_branches": [], "own_worktrees": ["repo/wt"]}
        rooted = {"cwd": "/repo", "own_branches": [], "own_worktrees": ["/repo/wt"]}
        _each_cnt(mod, ("git worktree remove wt", "git -C sub worktree remove ../wt"),
                  "worktree-owner-unseen", WT, ctx=rel)
        _each_clear(mod, ("git worktree remove wt", "git -C .. worktree remove repo/wt"),
                    ctx=rooted)
        # `sub/..` is a `..` after a name (the owner's decision of 2026-12-01): this row
        # was clear before it.
        _each_cnt(mod, ("git -C sub worktree remove ../wt",), "worktree-owner-unseen", WT,
                  ctx=rooted)
        _each_clear(mod, ("git worktree remove /repo/wt",), ctx=dict(rooted, cwd="repo"))
        assert_hit(mod, "git worktree remove other", WDEL, op=WT, ctx=rooted)
        assert_hit(mod, "git worktree remove other", WDEL, op=WT, ctx=rel)
    finally:
        mod._PATH = kept


def case_cnt_update_ref_delete_outside_heads(mod):
    """L-0949 item 3: `update-ref -d HEAD` deletes the branch HEAD names."""
    _r4(mod, cnt=("git update-ref -d HEAD", "git -C ../r35 update-ref -d HEAD",
                  "git update-ref --no-deref -d HEAD", "git update-ref -d ORIG_HEAD",
                  "git update-ref -d refs/remotes/origin/x", "git update-ref -d worktree-R-34"))


def case_allow_update_ref_tag_or_no_delete(mod):
    _each_clear(mod, ("git update-ref -d refs/tags/v1", "git update-ref HEAD abc123",
                      "git update-ref refs/heads/x abc123"))


def case_cnt_empty_dash_c_stays_an_over_report(mod):
    """L-0949 item 4: git keeps the cwd for `-C ""`. Review 5, the owner's choice "Flag
    other branches": an own branch stays could-not-tell (pinned here), another's is a hit
    in the plain pass (`a_empty_dir_hit` in `R5_ROWS`)."""
    _each_cnt(mod, ('git -C "" branch -D worktree-R-34',), "git-repo-unseen", BR)
    # the raw pass drops the `""`, so it cannot read the subcommand at all.
    _each_cnt(mod, ('git -C "" branch -D worktree-R-34 > out',), "git-sub-unseen", None)


def case_cnt_update_ref_glob_class(mod):
    """Split from `case_cnt_update_ref_glob` so it is a control of its own."""
    assert_cnt(mod, "git update-ref -d refs/hea[d]s/other", "branch-target-unseen", op=BR,
               ctx=own())


def case_cnt_update_ref_glob_tag(mod):
    """A `refs/tags/` ref holding `%` is not read as a tag, in the plain
    pass too, where nothing else doubts a literal `%`."""
    assert_cnt(mod, "git update-ref -d refs/tags/v%1", "branch-target-unseen", op=BR,
               ctx=own())


def case_cnt_update_ref_glob_heads(mod):
    assert_cnt(mod, "git update-ref -d refs/heads/fea*", "branch-target-unseen", op=BR,
               ctx=own())


def case_cnt_push_delete_literal_percent_tag(mod):
    """The plain-pass control of `case_cnt_push_delete_expanded_tag`."""
    assert_cnt(mod, "git push --delete origin refs/tags/v%1", "branch-target-unseen", op=BR,
               ctx=own())


def case_block_unc_share_root_as_the_path(mod):
    """CLDDEV-121 comment 53310, item 2: the share root as the path itself.
    Split from `case_block_unc_share_root` so it is a control of its own."""
    kept = mod._PATH
    try:
        mod._PATH = ntpath
        share = "\\\\server\\share"
        inside = {"cwd": share + "\\own", "own_branches": [],
                  "own_worktrees": [share + "\\own"]}
        assert_hit(mod, f"git worktree remove '{share}'", WDEL, op=WT, ctx=inside)
        assert_clear(mod, f"git worktree remove '{share}\\own'", ctx=inside)
    finally:
        mod._PATH = kept


# --- R-34c review 5 (reading only; BLOCK): B1-B8, F1-F7, N1-N3 --------------------------------
# Written after that review; NO REVIEWER HAS READ these rows or the code they cover.
# Every command here is DATA for the classifier: text, never run.
# (group, shell, command, verdict, operation, rule or None), all under OWN. One row is one
# parameter of `test_review_5_row`, so a failing row hides no later one; `case_r5_<group>`
# (built below) asserts a whole group, for MUTATIONS.

ZEROS = "0" * 40
SUB_UNSEEN = "git-sub-unseen"
REPO_UNSEEN = "git-repo-unseen"
TARGET_UNSEEN = "branch-target-unseen"

R5_ROWS = (
    # B1: quotes are tracked from the `#` token itself.
    ("b1_hash", "bash", 'echo "x #1"; git push -o "a; b" --delete origin feature-x > out', "cnt",
     BR, TARGET_UNSEEN),
    ("b1_hash", "bash", 'echo "x #1"; git branch -D --format "a -r b; c" feature-x > out', "cnt",
     BR, TARGET_UNSEEN),
    ("b1_hash_env", "bash", 'env "A=a #b" "B=c; d e" git branch -D feature-x > out', "cnt", BR,
     REPO_UNSEEN),
    ("b1_hash_clear", "bash", 'git commit -m "fix #123" && git push origin "main"', "clear",
     None, None),
    # B2: a `git` the quoted `#` hid is judged, in doubt; the hidden words are not arguments.
    ("b2_hidden", "bash", 'env "A=x #1" git branch -D feature-x > out', "cnt", BR, REPO_UNSEEN),
    ("b2_hidden", "bash", 'nice "x #1" git branch -D feature-x > out', "cnt", BR, REPO_UNSEEN),
    ("b2_hidden", "bash", 'env "A=x #1" git worktree remove /w/r35 > out', "cnt", WT,
     REPO_UNSEEN),
    ("b2_hidden_open", "bash", 'env "A=x #1" git -c "a.b=c; d" branch -D feature-x > out', "cnt",
     None, SUB_UNSEEN),
    ("b2_hidden_clear", "bash", 'git commit -m "fix #12: git push hangs" && git status', "clear",
     None, None),
    ("b2_hidden_clear", "bash", 'env "A=x #1" git status > out', "clear", None, None),
    ("b2_hidden_help", "bash", 'terraform state rm x "a #b" -help > out', "hit", OP,
     "tf-state-write"),
    # B3: an escaped separator, an escaped space before `#`, and `$'...'`.
    ("b3_escaped_sep", "bash", "git push -o a\\;b --delete origin feature-x > out", "cnt", BR,
     TARGET_UNSEEN),
    ("b3_escaped_sep", "bash", "git push -o a\\&b --delete origin feature-x > out", "cnt", BR,
     TARGET_UNSEEN),
    ("b3_escaped_sep", "bash", "git push -o a\\|b --delete origin feature-x > out", "cnt", BR,
     TARGET_UNSEEN),
    ("b3_escaped_sep", "bash", "git push -o a\\\rb --delete origin feature-x > out", "cnt", BR,
     TARGET_UNSEEN),
    ("b3_escaped_sep_globals", "bash", "git -c x.y=a\\;b branch -D feature-x > out", "cnt", None,
     SUB_UNSEEN),
    ("b3_escaped_sep_head", "bash", "env A=a\\;b git branch -D feature-x > out", "cnt", BR,
     REPO_UNSEEN),
    ("b3_escaped_sep_ps", "powershell", "git push -o a`;b --delete origin feature-x > out",
     "cnt", BR, TARGET_UNSEEN),
    ("b3_escaped_hash", "bash", "git -c x.y=a\\ #b branch -D feature-x", "cnt", None,
     SUB_UNSEEN),
    ("b3_escaped_hash", "bash", "git push -o \\ #x --delete origin feature-x", "cnt", BR,
     TARGET_UNSEEN),
    ("b3_ansi_c", "bash", "git -c x.y=$'a\\' #' branch -D feature-x", "cnt", None, SUB_UNSEEN),
    ("b3_ansi_c", "bash", "git push -o $'a\\'; ' --delete origin feature-x > out", "cnt", BR,
     None),
    ("b3_clear", "bash", "git push origin main \\\n--tags", "clear", None, None),
    ("b3_clear", "bash", "git push origin main \\\r\n--tags", "clear", None, None),
    ("b3_clear", "bash", "git commit -m a\\ b; git status", "clear", None, None),
    ("b3_clear", "bash", "IFS=$'\\n' read -r x; git status", "clear", None, None),
    ("b3_clear", "bash", "echo a\\;b; git status", "clear", None, None),
    # B4: git's options are checked for expansions when no subcommand is read.
    ("b4_no_sub", "bash", "git -C $ARGS", "cnt", None, SUB_UNSEEN),
    ("b4_no_sub", "bash", "git -c $KV", "cnt", None, SUB_UNSEEN),
    ("b4_no_sub", "bash", "git -$X", "cnt", None, SUB_UNSEEN),
    ("b4_no_sub_ps", "powershell", "git -C @g", "cnt", None, SUB_UNSEEN),
    ("b4_no_sub_ps_sep", "powershell", "git -c x.y=a`;b branch -D feature-x > out", "cnt",
     None, SUB_UNSEEN),
    ("b4_clear", "bash", "git --version > out", "clear", None, None),
    ("b4_clear", "bash", 'git -C "$DIR"', "clear", None, None),
    ("b4_clear", "bash", 'git -C "$DIR" status', "clear", None, None),
    # B5: an expansion at or before the command name, and substitutions.
    ("b5_name", "bash", "$TOOL branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("b5_name", "bash", "$TOOL worktree remove /w/r35", "cnt", WT, REPO_UNSEEN),
    ("b5_name_git", "bash", "$GIT branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("b5_name_sub", "bash", "$TOOL $SUB -D feature-x", "cnt", None, SUB_UNSEEN),
    ("b5_subst_name", "bash", "$(which git) branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("b5_assign", "bash", "D=$(git rev-parse HEAD) git branch -D feature-x", "cnt", BR,
     REPO_UNSEEN),
    ("b5_assign", "bash", "x=$(git branch -D feature-x)", "cnt", BR, REPO_UNSEEN),
    ("b5_assign_own", "bash", "A=$B git branch -D worktree-R-34", "cnt", BR, REPO_UNSEEN),
    ("b5_subst", "bash", "echo $(git branch -D feature-x)", "cnt", BR, REPO_UNSEEN),
    ("b5_subst", "bash", "echo `git branch -D feature-x`", "cnt", BR, REPO_UNSEEN),
    ("b5_process", "bash", "diff <(git branch -D feature-x) /dev/null", "cnt", BR, REPO_UNSEEN),
    ("b5_ps_call", "powershell", "& $git branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    # (`$out = git branch -D feature-x` is a hit since review 8, R8-2: `r8_2_hit`.)
    ("b5_ps_assign", "powershell", "$out = git branch -D worktree-R-34", "cnt", BR, REPO_UNSEEN),
    ("b5_clear", "bash", '"$VENV/bin/python" -m pytest', "clear", None, None),
    ("b5_clear", "bash", "A=$B git push origin main", "clear", None, None),
    ("b5_clear", "bash", "x=$(git rev-parse HEAD)", "clear", None, None),
    ("b5_clear", "bash", 'echo "$(date)" > out', "clear", None, None),
    ("b5_clear", "bash", "git log $(git merge-base a b)..HEAD > out", "clear", None, None),
    ("b5_clear", "powershell", "$out = git status", "clear", None, None),
    ("b5_hit", "bash", "A=$B git branch -D feature-x", "hit", BR, DEL),
    # B6: bash brace expansion.
    ("b6_brace", "bash", "git push origin {,:}feature-x", "cnt", BR, TARGET_UNSEEN),
    ("b6_brace", "bash", "git push origin ma{in,:feature-x}x", "cnt", BR, TARGET_UNSEEN),
    ("b6_brace_delete", "bash", "git push -d u{p,q}r worktree-R-34", "cnt", BR, TARGET_UNSEEN),
    ("b6_brace_delete", "bash", "git branch -D --sort x{1..2}y worktree-R-34", "cnt", BR,
     TARGET_UNSEEN),
    ("b6_brace_global", "bash", "git -c a.b=x{1,2}y status", "cnt", None, SUB_UNSEEN),
    ("b6_clear", "bash", "git rev-parse @{u} > out", "clear", None, None),
    ("b6_clear", "bash", "git log @{u}..HEAD > out", "clear", None, None),
    ("b6_clear", "bash", "git branch --contains @{u} > out", "clear", None, None),
    ("b6_clear", "bash", 'git branch --list "{a,b}" > out', "clear", None, None),
    # B7: PowerShell curly quotes, arrays and bracketed arguments.
    ("b7_curly", "powershell", "git branch “-D” worktree-R-34", "cnt", BR,
     TARGET_UNSEEN),
    ("b7_curly", "powershell", "git push -o “a; b” --delete origin feature-x", "cnt", BR,
     TARGET_UNSEEN),
    ("b7_curly_hit", "powershell", "git branch “-D” feature-x", "hit", BR, DEL),
    ("b7_comma", "powershell", "git push origin main,:feature-x", "cnt", BR, TARGET_UNSEEN),
    ("b7_comma", "powershell", "git branch -D worktree-R-34 --sort a,b", "cnt", BR,
     TARGET_UNSEEN),
    ("b7_bracket", "powershell", "git branch (Get-Flags) feature-x", "cnt", BR, TARGET_UNSEEN),
    ("b7_bracket", "powershell", 'git branch ("-" + "D") feature-x', "cnt", BR, TARGET_UNSEEN),
    ("b7_clear", "powershell", "(git status)", "clear", None, None),
    ("b7_clear", "powershell", "git log --format=%h,%s > out", "clear", None, None),
    ("b7_clear", "powershell", "git commit -m “fix”", "clear", None, None),
    ("b7_clear", "bash", "git push origin a,b > out", "clear", None, None),
    # B8: aliases and includes set through the environment or an include path.
    ("b8_env", "bash", "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.x "
     "GIT_CONFIG_VALUE_0='branch -D feature-x' git x", "cnt", None, SUB_UNSEEN),
    ("b8_env", "bash", "GIT_CONFIG_GLOBAL=/tmp/c git x", "cnt", None, SUB_UNSEEN),
    ("b8_env", "bash", "env GIT_CONFIG_PARAMETERS=y git x > out", "cnt", None, SUB_UNSEEN),
    ("b8_env_doubt", "bash", 'env "A=b c" GIT_CONFIG_GLOBAL=/tmp/c git x > out', "cnt", None,
     SUB_UNSEEN),
    ("b8_include", "bash", "git -c include.path=/tmp/c x", "cnt", None, SUB_UNSEEN),
    ("b8_include", "bash", "git -c includeIf.gitdir:/x/.path=/tmp/c x", "cnt", None,
     SUB_UNSEEN),
    ("b8_include", "bash", "git --config-env=include.path=V x", "cnt", None, SUB_UNSEEN),
    ("b8_clear", "bash", "GIT_AUTHOR_NAME=x git status", "clear", None, None),
    ("b8_clear", "bash", "git -c core.includes=x status", "clear", None, None),
    ("b8_hit", "bash", "GIT_CONFIG_COUNT=0 git branch -D feature-x", "hit", BR, DEL),
    # F1: a hit stays a hit behind a global that may expand, for all four deletes.
    ("f1_hit", "bash", "git -c $KV branch -D feature-x", "hit", BR, DEL),
    ("f1_hit", "bash", "git -c $KV push origin :feature-x", "hit", BR, DEL),
    ("f1_hit", "bash", "git -c $KV update-ref -d refs/heads/feature-x", "hit", BR, DEL),
    ("f1_hit", "bash", "git -c $KV worktree remove /w/r35", "hit", WT, WDEL),
    ("f1_hit", "bash", "git -$X branch -D feature-x", "hit", BR, DEL),
    ("f1_hit", "bash", "git -c x.y=%h branch -D feature-x > out", "hit", BR, DEL),
    ("f1_hit", "powershell", "git -c @kv branch -D feature-x", "hit", BR, DEL),
    ("f1_own", "bash", "git -c $KV branch -D worktree-R-34", "cnt", BR, REPO_UNSEEN),
    ("f1_own", "bash", "git -c $KV push origin :worktree-R-34", "cnt", BR, REPO_UNSEEN),
    ("f1_own", "bash", "git -c $KV worktree remove /w/r34", "cnt", WT, REPO_UNSEEN),
    ("f1_own", "bash", "git -c $KV push --prune origin", "cnt", BR, REPO_UNSEEN),
    ("f1_no_delete", "bash", "git -c $KV push origin main", "cnt", None, SUB_UNSEEN),
    # F2: `-t` takes an attached value; its letters are no options.
    ("f2_track", "bash", "git branch -D -tdirect feature-x", "hit", BR, DEL),
    ("f2_track", "bash", "git branch -D -tinherit feature-x", "hit", BR, DEL),
    ("f2_track", "bash", "git branch -D -tdirect feature-x > out", "hit", BR, DEL),
    ("f2_clear", "bash", "git branch -dr origin/feature-x", "clear", None, None),
    ("f2_clear", "bash", "git branch -tdirect new-branch origin/main", "clear", None, None),
    # F3: an all-zero new value. git's page confirms it only for `--stdin`'s `update`
    # (git-update-ref.html), so the argv form is could-not-tell, never clear, never a hit.
    ("f3_zero", "bash", "git update-ref refs/heads/feature-x " + ZEROS, "cnt", BR,
     TARGET_UNSEEN),
    ("f3_zero", "bash", "git update-ref refs/heads/worktree-R-34 " + ZEROS, "cnt", BR,
     TARGET_UNSEEN),
    ("f3_zero_64", "bash", "git update-ref refs/heads/feature-x " + "0" * 64, "cnt", BR,
     TARGET_UNSEEN),
    ("f3_zero_64", "bash", "git update-ref refs/heads/worktree-R-34 " + "0" * 64, "cnt", BR,
     TARGET_UNSEEN),
    ("f3_empty", "bash", 'git update-ref refs/heads/feature-x ""', "cnt", BR, TARGET_UNSEEN),
    ("f3_empty_raw", "bash", 'git update-ref refs/heads/feature-x "" > out', "cnt", BR,
     TARGET_UNSEEN),
    ("f3_clear", "bash", "git update-ref refs/tags/v1 " + ZEROS, "clear", None, None),
    ("f3_clear", "bash", "git update-ref refs/heads/feature-x " + "0" * 39 + "1", "clear",
     None, None),
    ("f3_clear", "bash", "git update-ref refs/heads/feature-x abc123 " + ZEROS, "clear", None,
     None),
    # N2: a quote left open carries across lines (a heredoc's apostrophe): an over-report.
    ("n2_heredoc", "bash", "cat <<EOF\ndon't\nEOF\ngit push origin \"main\"", "cnt", BR,
     TARGET_UNSEEN),
    # (a) `git -C ""`, the owner's choice "Flag other branches": only a fully readable
    # command (the plain pass) names another's branch as a hit; nothing is clear.
    ("a_empty_dir_hit", "bash", 'git -C "" branch -D feature-x', "hit", BR, DEL),
    ("a_empty_dir_hit", "bash", 'git -C "" push origin :feature-x', "hit", BR, DEL),
    ("a_empty_dir_hit", "bash", 'git -C "" update-ref -d refs/heads/feature-x', "hit", BR, DEL),
    ("a_empty_dir", "bash", 'git -C "" branch -D worktree-R-34', "cnt", BR, REPO_UNSEEN),
    ("a_empty_dir_raw", "bash", 'git -C "" branch -D feature-x > out', "cnt", None, SUB_UNSEEN),
    ("a_empty_dir", "bash", 'git -C "" worktree remove /w/r35', "cnt", WT, REPO_UNSEEN),
    ("a_empty_dir", "bash", 'git -C "" --git-dir=/o/.git branch -D feature-x', "cnt", BR,
     REPO_UNSEEN),
    # Other false clears of the same groups, found re-reading the code after the fixes.
    ("x_ps_worktree_splat", "powershell", "git worktree @args", "cnt", WT,
     "worktree-target-unseen"),
    ("x_glob_global", "bash", "git -c a.b=* status > out", "cnt", None, SUB_UNSEEN),
    ("x_glob_global_clear", "bash", "git -c 'a.b=*' status > out", "clear", None, None),
    ("x_ps_dash", "powershell", "git branch –D feature-x", "cnt", BR, TARGET_UNSEEN),
    ("x_ps_dash_clear", "bash", "git branch –D feature-x > out", "clear", None, None),
    ("x_subst_target", "bash", "cat < $(git branch -D feature-x)", "cnt", BR, REPO_UNSEEN),
    ("x_subst_target_quoted", "bash", 'cat > "$(git branch -D feature-x)"', "cnt", BR,
     REPO_UNSEEN),
    ("x_subst_wrapper", "bash", "diff <(nohup git branch -D feature-x) /dev/null", "cnt", BR,
     REPO_UNSEEN),
    ("x_subst_clear", "bash", "cat <(sort a) > out", "clear", None, None),
    ("x_subst_clear", "bash", "diff <(git log) <(git status)", "clear", None, None),
    ("x_subst_clear", "bash", 'cat > "$(mktemp)"', "clear", None, None),
    ("x_var_anywhere", "powershell", "foreach ($b in $list) { git branch -D $b }", "cnt", BR,
     REPO_UNSEEN),
    ("x_var_anywhere", "bash", "nohup git branch -D $B", "cnt", BR, REPO_UNSEEN),
    # (review 9, B1: the command after a `case` pattern's `)` is judged, so this is a hit.)
    ("x_var_anywhere", "bash", "case $x in a) git branch -D feature-x;; esac", "hit", BR, DEL),
    ("x_var_anywhere_clear", "bash", "echo $X git status > out", "clear", None, None),
    ("x_var_anywhere_clear", "bash", "nohup git push origin main > $LOG", "clear", None, None),
    ("x_glob_name", "bash", "gi? branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("x_glob_name_clear", "bash", '[ "$x" = y ] && git status', "clear", None, None),
    # A command substitution inside double quotes is a quoting context of its own.
    ("x_quoted_subst_clear", "bash", '[ -n "$(git status --porcelain)" ] && echo dirty',
     "clear", None, None),
    ("x_quoted_subst_clear", "bash", 'branch="$(git branch --show-current)"', "clear", None,
     None),
    ("x_quoted_subst_clear", "bash",
     'git commit -m "Update $(git branch --show-current)" && git push origin main', "clear",
     None, None),
    ("x_quoted_subst_clear", "bash",
     'git log --oneline "$(git merge-base main HEAD)"..HEAD > out', "clear", None, None),
    ("x_quoted_subst_clear", "powershell", '$b = "$(git branch --show-current)"', "clear", None,
     None),
    ("x_quoted_subst", "bash", 'echo "$(git branch -D --format "a -r b" feature-x)"', "cnt", BR,
     REPO_UNSEEN),
    ("x_quoted_subst_delete", "bash", 'echo "$(git branch -D feature-x)"', "cnt", BR,
     REPO_UNSEEN),
    ("x_quoted_subst_close", "bash", "echo \"$(git branch -D -r')' feature-x)\"", "cnt", BR,
     REPO_UNSEEN),
    ("x_glob_name_clear", "bash", "[[ -z $x ]] || git push origin main", "clear", None, None),
    ("x_alias_var", "bash", 'git -c "$KV" x > out', "cnt", None, SUB_UNSEEN),
    ("x_alias_var_clear", "bash", "git -c 'a.b=$X' log > out", "clear", None, None),
    ("b7_bracket_spaced", "powershell", "git branch ( Get-Flags ) feature-x", "cnt", BR,
     TARGET_UNSEEN),
    ("b3_ansi_c_far", "bash", "echo $'a\\'; git branch -D worktree-R-34; echo \\''", "cnt", BR,
     TARGET_UNSEEN),
    ("b3_escaped_space", "bash", "git push origin main\\ ; echo x", "clear", None, None),
    ("b7_first", "powershell", "(git branch -D worktree-R-34)", "clear", None, None),
    # F6: one row each for the checks review 5 found without a control of their own.
    ("f6_opened", "bash", 'env "A=b; c d" git branch -D worktree-R-34 > out', "cnt", BR,
     REPO_UNSEEN),
    ("f6_misread_head", "bash", 'env "A=b c" git branch -D worktree-R-34 > out', "cnt", BR,
     REPO_UNSEEN),
    ("f6_fresh", "bash", 'echo "a; git branch -D feature-x; b" > out', "hit", BR, DEL),
    ("f6_fresh_reopened", "bash",
     'echo "a; b" git branch -D --format "a -r b" worktree-R-34 > out', "cnt", BR, REPO_UNSEEN),
    ("f6_blind_span", "bash", 'git branch -D --format \\"a -r b\\" feature-x > out', "cnt", BR,
     TARGET_UNSEEN),
    ("f6_alias_config_env", "bash", "git --config-env=alias.x=X x", "cnt", None, SUB_UNSEEN),
    ("f6_alias_config_env_word", "bash", "git --config-env alias.x=X x", "cnt", None,
     SUB_UNSEEN),
    ("f6_alias_attached", "bash", "git -calias.x=branch x -D feature-x", "cnt", None,
     SUB_UNSEEN),
    ("f6_splat_delete", "powershell", "git push --delete @dest worktree-R-34", "cnt", BR,
     TARGET_UNSEEN),
    ("f6_splat_global", "powershell", "git -c @kv status", "cnt", None, SUB_UNSEEN),
)


# The blind spots the module's docstring lists for branch and worktree deletes (review 5,
# F7), each PINNED CLEAR under OWN so a ticket that covers one sees its row flip. They are
# false negatives, not approvals: (shell, command). The owner's decision of 2026-12-01
# (BLOCK 1) took two of the 22 out, `$CMD` and `"$@"`, which are could-not-tell now
# (`d1_name` in `D3_ROWS`), and four went in, each an expanding command name that decision
# did not reach. The owner's decisions of 2026-12-01 after review 6 ("Flag all of them
# now") took those four out again: `nohup "$@"`, `case x in a) $CMD;; esac`, `f() { "$@";
# }; f` and `x=$(a; b) $CMD` are could-not-tell now (`D4_ROWS`). Review 6, F-4: the
# docstring's list had spellings with no row here; one or more rows per bullet of that list
# stand here now (not one per spelling), and the symlink with no `..` after it (left to the
# wiring ticket) is pinned too: `git -C sub ...` reads as inside the own worktree whatever
# `sub` leads to.
R5_BLIND = (
    ("bash", "nohup git branch -D feature-x"),
    ("bash", "nice git branch -D feature-x > out"),
    ("bash", "timeout 5 git branch -D feature-x"),
    ("bash", "env -i git branch -D feature-x"),
    ("bash", "xargs git branch -D feature-x"),
    ("bash", "sudo -u u git branch -D feature-x"),
    ("bash", "env -C /other git branch -D worktree-R-34"),
    ("bash", "cd /other && git branch -D worktree-R-34"),
    ("bash", "export GIT_DIR=/o/.git; git branch -D worktree-R-34"),
    ("bash", "gh api -X DELETE repos/o/r/git/refs/heads/feature-x"),
    ("bash", 'bash -c "git branch -D feature-x"'),
    ("bash", "sh -c 'git branch -D feature-x'"),
    ("bash", "eval git branch -D feature-x"),
    ("powershell", "pwsh -Command 'git branch -D feature-x'"),
    ("powershell", "Invoke-Expression 'git branch -D feature-x'"),
    ("bash", "git submodule foreach git branch -D feature-x"),
    ("bash", 'git rebase --exec "git branch -D feature-x" main'),
    ("bash", "git bisect run git branch -D feature-x"),
    # (`f() { git branch -D feature-x; }; f` and `case x in a) git branch -D feature-x;;
    # esac` are hits since review 9, B1: the command a segment starts after a `)` is judged;
    # `r9_b1_compound`. A `case` pattern in brackets after `in` is not such a start yet.)
    ("bash", "case x in (a) git branch -D feature-x;; esac"),
    ("powershell", "try { git branch -D feature-x } catch { }"),
    ("powershell", "1..3 | ForEach-Object { git branch -D feature-x }"),
    ("bash", "alias g=git; g branch -D feature-x"),
    ("bash", "git.cmd branch -D feature-x"),
    ("bash", "git.bat branch -D feature-x"),
    ("bash", "git nuke feature-x"),
    ("bash", "git-nuke feature-x"),
    ("bash", "HOME=/tmp/h git nuke feature-x"),
    ("bash", "XDG_CONFIG_HOME=/tmp/x git nuke feature-x"),
    ("bash", "PATH=/tmp/bin git nuke feature-x"),
    ("bash", "GIT_EXEC_PATH=/tmp/x git nuke feature-x"),
    ("bash", "git update-ref --stdin"),
    ("bash", "git symbolic-ref -d HEAD"),
    ("bash", "rm -rf ../r35"),
    ("bash", "git branch -M other feature-x"),
    # a script with a spelled name, given an argument that may expand: what runs is in the
    # file. (A script whose name may expand is could-not-tell since review 7: `D5_ROWS`.)
    ("bash", "bash script.sh $ARG"),
    ("bash", "make $T"),
    # an expanding name that STILL READS CLEAR after review 7 (against the owner's rule):
    # an interpreter crew does not list, a program that runs its arguments and is no
    # listed wrapper (R-34d), a git form or a container tool crew does not list, a
    # PowerShell cmdlet that runs a block crew does not list, a spelled `.` call inside a
    # PowerShell block.
    ("bash", "node $SCRIPT"),
    ("bash", "unshare $CMD"),
    ("bash", "systemd-run $CMD"),
    ("bash", "podman run img $CMD"),
    ("bash", "git difftool -x $CMD"),
    ("powershell", "Register-ScheduledJob -ScriptBlock $sb"),
    # (`try { . git branch -D feature-x } catch { }` is a hit since review 8: the owner,
    # 2026-12-01, `.` starts a command in every PowerShell block; `r8_7_hit`.)
    ("powershell", "try { . git status } catch { git branch -D feature-x }"),
    # a spelled command behind a wrapper, bare or spelled with a path: `nice` is no head
    # prefix, so the command after it is never read (R-34d; review 9, N2: the path is not
    # what keeps it clear).
    ("bash", "nice git branch -D feature-x"),
    ("bash", "/usr/bin/nice git branch -D feature-x"),
    # a symlink with no `..` after it: by spelling inside the own worktree.
    ("bash", "git -C sub branch -D worktree-R-34"),
)


@ON_BOTH
@pytest.mark.parametrize("shell,command", R5_BLIND)
def test_review_5_blind_spots_are_pinned_clear(paths, shell, command):
    assert_clear(crew_oneway, command, shell, ctx_of("OWN", paths))


def _r5(mod, row, ctx):
    _group, shell, command, verdict, op, rule = row
    if verdict == "clear":
        assert_clear(mod, command, shell, ctx)
    elif verdict == "hit":
        assert_hit(mod, command, rule, shell, op, ctx)
    else:
        assert_cnt(mod, command, rule, shell, op, ctx)


@ON_BOTH
@pytest.mark.parametrize("row", R5_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(R5_ROWS)])
def test_review_5_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _r5_case(group):
    def case(mod):
        for row in R5_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_r5_{group}"
    return case


for _group in sorted({row[0] for row in R5_ROWS}):
    globals()[f"case_r5_{_group}"] = _r5_case(_group)


def case_cnt_own_branch_relative_cwd(mod):
    """(b), THE COORDINATOR'S READING of the owner's rule, not an owner choice: a relative
    cwd places an own branch delete by its spelling only, so it is could-not-tell; the same
    places with a root stay clear."""
    kept, mod._PATH = mod._PATH, posixpath
    try:
        rel = {"cwd": "home/sub", "own_branches": ["own"], "own_worktrees": ["home"]}
        out = "branch-own-outside"
        _r4(mod, cnt=("git -C .. branch -d own", "git branch -d own"), ctx=rel, rule=out)
        _r4(mod, cnt=("git -C ../x branch -d own",),
            ctx=dict(rel, cwd="../home", own_worktrees=[".."]), rule=out)
        rooted = dict(rel, cwd="/home/sub", own_worktrees=["/home"])
        _r4(mod, clear=("git -C .. branch -d own", "git branch -d own",
                        "git -C ../x branch -d own"), ctx=rooted)
        # a `-C` with a root places it whatever the cwd is.
        _r4(mod, clear=("git -C /home/sub branch -d own",), ctx=dict(rooted, cwd="home/sub"))
        _r4(mod, hit=("git branch -d other",), ctx=rel)
    finally:
        mod._PATH = kept


def case_cnt_windows_path_without_a_drive(mod):
    """N1: on Windows `\\repo\\wt` is on whichever drive is current: not rooted."""
    kept, mod._PATH = mod._PATH, ntpath
    try:
        bare = {"cwd": "\\repo", "own_branches": ["own"], "own_worktrees": ["\\repo\\wt"]}
        assert_cnt(mod, "git worktree remove wt", "worktree-owner-unseen", op=WT, ctx=bare)
        assert_cnt(mod, "git branch -D own", "branch-own-outside", op=BR,
                   ctx=dict(bare, cwd="\\repo\\wt"))
        drive = {"cwd": "C:\\repo", "own_branches": ["own"], "own_worktrees": ["C:\\repo\\wt"]}
        assert_clear(mod, "git worktree remove wt", ctx=drive)
        assert_clear(mod, "git branch -D own", ctx=dict(drive, cwd="C:\\repo\\wt"))
    finally:
        mod._PATH = kept


def case_allow_unc_share_is_rooted(mod):
    """F6: the UNC half of `rooted`, alone: a share's root has no path after
    its drive part, so only the UNC test roots it."""
    kept, mod._PATH = mod._PATH, ntpath
    try:
        share = "\\\\server\\share"
        ctx = {"cwd": share, "own_branches": ["own"], "own_worktrees": [share]}
        assert_clear(mod, "git branch -D own", ctx=ctx)
        assert_clear(mod, "git worktree remove .", ctx=ctx)
    finally:
        mod._PATH = kept


DOUBT_ROW = '"a b" ' + "git -c " * 3 + "> out"


def case_long_doubted_heads_are_linear(mod):
    """F4: in doubt every word that may be git is a head, and each reads the rest of the
    line as its options. Past `DOUBT_HEADS` of them the answer is could-not-tell, so the
    scan stays linear; below it each is read (and three with no subcommand are clear)."""
    def make(n):
        return '"a b" ' + "git -c " * n + "> out"
    assert_clear(mod, DOUBT_ROW, ctx=own())
    # timed first, so the mutant without the limit is red by its growth.
    assert_linear(mod, make, own())
    assert_cnt(mod, make(mod.DOUBT_HEADS + 2), SUB_UNSEEN, op=None, ctx=own())


def case_cnt_many_doubted_heads(mod):
    """The limit itself, untimed: one head more than `DOUBT_HEADS` is could-not-tell."""
    assert_clear(mod, '"a b" ' + "git status " * mod.DOUBT_HEADS + "> out", ctx=own())
    assert_cnt(mod, '"a b" ' + "git status " * (mod.DOUBT_HEADS + 1) + "> out", SUB_UNSEEN,
               op=None, ctx=own())


# --- R-34c, the owner's decisions of 2026-12-01 on the two open BLOCKs -----------------------
# Written after those decisions; NO REVIEWER HAS READ these rows or the code they cover.
# Every command here is DATA for the classifier: text, never run. Rows as in `R5_ROWS`.
#
# BLOCK 1, "Could-not-tell": a command whose NAME may expand is never clear.
# BLOCK 2, "Flag only name/..": a `..` after a named path segment (which may be a symlink)
# is never clear; a leading `..` (`git -C ../r35 ...`) is read as before.

NAME_UNSEEN = "command-name-unseen"
OWN_OUTSIDE = "branch-own-outside"
OWNER_UNSEEN = "worktree-owner-unseen"

D3_ROWS = (
    # BLOCK 1: the name is a variable, a substitution, a glob, a brace expansion.
    ("d1_name", "bash", "$CMD", "cnt", None, NAME_UNSEEN),
    ("d1_name", "bash", '"$@"', "cnt", None, NAME_UNSEEN),
    ("d1_name", "bash", '"$PYTHON" -m pytest', "cnt", None, NAME_UNSEEN),
    ("d1_name", "bash", "$CMD status", "cnt", None, NAME_UNSEEN),
    ("d1_name", "bash", "$PY script.py", "cnt", None, NAME_UNSEEN),
    ("d1_name", "bash", "${CMD[@]}", "cnt", None, NAME_UNSEEN),
    ("d1_name", "bash", "$(which python) x.py", "cnt", None, NAME_UNSEEN),
    ("d1_name", "bash", "`which python` x.py", "cnt", None, None),
    ("d1_name", "bash", "$CMD > out", "cnt", None, NAME_UNSEEN),
    ("d1_prefix", "bash", 'exec "$@"', "cnt", None, NAME_UNSEEN),
    ("d1_prefix", "bash", "env $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_prefix", "bash", "sudo $CMD a", "cnt", None, NAME_UNSEEN),
    ("d1_prefix", "bash", "time $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_prefix", "bash", "A=1 $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_prefix", "bash", "! $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_prefix", "bash", "if $cond; then echo x; fi", "cnt", None, NAME_UNSEEN),
    ("d1_chain", "bash", "echo ok && $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_chain", "bash", "echo ok | $PAGER", "cnt", None, NAME_UNSEEN),
    ("d1_glob", "bash", "gi? status", "cnt", None, NAME_UNSEEN),
    ("d1_brace", "bash", "{git,x} status", "cnt", None, NAME_UNSEEN),
    # the name's directory expands and the word is not one quoted token: bash splits it.
    ("d1_dir", "bash", "$VENV/bin/python -m pytest", "cnt", None, NAME_UNSEEN),
    ("d1_dir", "bash", "$HOME/bin/tool x", "cnt", None, NAME_UNSEEN),
    # the name stands among the words a quoted `#` hid (review 5, B2), no head before it.
    ("d1_hidden", "bash", 'env "A=x #1" $TOOL status > out', "cnt", None, NAME_UNSEEN),
    # the name of a command inside a substitution (bash).
    ("d1_nested", "bash", "x=$($CMD)", "cnt", None, NAME_UNSEEN),
    ("d1_nested", "bash", 'echo $("$@")', "cnt", None, NAME_UNSEEN),
    ("d1_nested", "bash", "echo $($TOOL branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("d1_nested", "bash", "echo `$CMD`", "cnt", None, NAME_UNSEEN),
    ("d1_nested", "bash", 'echo "$($CMD)"', "cnt", None, NAME_UNSEEN),
    ("d1_nested", "bash", "terraform plan -out=$($CMD)", "cnt", None, NAME_UNSEEN),
    ("d1_nested", "bash", "diff <($CMD) /dev/null", "cnt", None, None),
    ("d1_nested_spaced", "bash", "echo $( $CMD )", "cnt", None, NAME_UNSEEN),
    ("d1_nested_spaced", "bash", "x=$( $CMD )", "cnt", None, NAME_UNSEEN),
    ("d1_nested_target", "bash", "cat <($CMD)", "cnt", None, NAME_UNSEEN),
    ("d1_nested_target_inner", "bash", 'cat > "$($CMD)"', "cnt", None, NAME_UNSEEN),
    ("d1_nested_clear", "bash", "echo $(($x + 1))", "clear", None, None),
    ("d1_nested_clear", "bash", 'echo "$(date)" > $OUT', "clear", None, None),
    ("d1_nested_clear", "bash", "echo $ x", "clear", None, None),
    # an assignment whose value is a command substitution: its words are that command's
    # arguments, not a command name; a command after it is looked for.
    ("d1_assign_clear", "bash", 'x=$(dirname "$0")', "clear", None, None),
    ("d1_assign_clear", "bash", 'x="$(dirname "$0")"', "clear", None, None),
    ("d1_assign_clear", "bash", 'x=`dirname "$0"`', "clear", None, None),
    ("d1_assign_clear", "bash", 'x=$(echo "$y" | tr a b)', "clear", None, None),
    ("d1_assign_clear", "bash", 'if x=$(cmd "$y"); then echo; fi', "clear", None, None),
    ("d1_assign_clear", "bash", 'x=$(cmd "$a" > /dev/null)', "clear", None, None),
    ("d1_assign_later", "bash", 'x=$(a b) y=$(c "$d")', "clear", None, None),
    ("d1_assign_after", "bash", "x=$(a b) y=$(c d) $CMD", "cnt", None, NAME_UNSEEN),
    # the substitution closes in a redirection's target, or behind a quoted `#`.
    ("d1_assign_redirect", "bash", "x=$(cat <file) $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_redirect", "bash", "x=$(cmd >/dev/null) $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_redirect", "bash", 'x=$(cat <<< "a b") $CMD', "cnt", None, NAME_UNSEEN),
    ("d1_assign_hidden", "bash", 'x=$(cmd "a #b" c) $CMD', "cnt", None, NAME_UNSEEN),
    ("d1_assign_after", "bash", "A=$(echo hi) $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_after", "bash", "A=$(echo hi) B=1 $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_after", "bash", "x=$(foo | $FILTER)", "cnt", None, NAME_UNSEEN),
    ("d1_assign_closed", "bash", "x=$(date) $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_closed", "bash", "x=$((1+2)) $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_unclear", "bash", "x='$(' $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_quoted", "bash", "x='$(a' $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_unclear", "bash", "x=$(a\\ b $c) $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_assign_unclear", "bash", "x=$(a\\ A=1 b) $CMD", "cnt", None, NAME_UNSEEN),
    ("d1_nested_ps_clear", "powershell", 'Write-Host "Name: $($x.Name)"', "clear", None, None),
    ("d1_nested_ps_clear", "powershell", 'Write-Host "cost: `$5"', "clear", None, None),
    # the class fixes-2 moved from could-not-tell to clear, with an expanding name after it.
    ("d1_after_hash", "bash", 'git commit -m "fix #123" && "$@"', "cnt", None, NAME_UNSEEN),
    ("d1_after_hash", "bash", 'git commit -m "fix #123" && "$PYTHON" -m pytest', "cnt", None,
     NAME_UNSEEN),
    ("d1_ps", "powershell", "$CMD", "cnt", None, NAME_UNSEEN),
    ("d1_ps", "powershell", "& $cmd", "cnt", None, NAME_UNSEEN),
    ("d1_ps", "powershell", "& $cmd status", "cnt", None, NAME_UNSEEN),
    ("d1_ps", "powershell", "& @cmd", "cnt", None, NAME_UNSEEN),
    ("d1_ps", "powershell", "$x = & $cmd a", "cnt", None, NAME_UNSEEN),
    ("d1_ps", "powershell", "$x.Invoke()", "cnt", None, NAME_UNSEEN),
    ("d1_ps_dot", "powershell", ". $tool x", "cnt", None, NAME_UNSEEN),
    # a delete reading keeps its own rule and operation (the earlier of two equal readings).
    ("d1_delete_first", "bash", "$TOOL branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("d1_delete_first", "bash", "$GIT branch -D worktree-R-34", "cnt", BR, REPO_UNSEEN),
    # must-clear: the name is spelled; an expanding argument, assignment or directory inside
    # one quoted token does not make it expand.
    ("d1_clear", "bash", '"$VENV/bin/python" -m pytest', "clear", None, None),
    ("d1_clear", "bash", "~/bin/tool x", "clear", None, None),
    ("d1_clear", "bash", 'echo "$@"', "clear", None, None),
    ("d1_clear", "bash", "cd $DIR", "clear", None, None),
    ("d1_clear", "bash", "x=$y", "clear", None, None),
    # `echo "x #1" $CMD > out` stood here as must-clear until review 6 (B-2): a hidden word
    # that may expand is could-not-tell now (`b2_class` in `D4_ROWS`).
    ("d1_clear", "bash", 'echo "x #1" done > out', "clear", None, None),
    ("d1_clear", "bash", '[ "$x" = y ] && git status', "clear", None, None),
    ("d1_clear", "bash", 'git commit -m "fix #123" && git push origin "main"', "clear", None,
     None),
    ("d1_clear", "bash", 'git commit -m "fix #123" && "git" push origin main', "clear", None,
     None),
    # a PowerShell assignment's variable is no command name.
    ("d1_ps_clear", "powershell", "$out = git status", "clear", None, None),
    ("d1_ps_clear", "powershell", "$x = 1", "clear", None, None),
    ("d1_ps_clear", "powershell", "$env:FOO = 'bar'", "clear", None, None),
    ("d1_ps_clear", "powershell", "$x += 1", "clear", None, None),
    # PowerShell splits no variable: a spelled last component is the name.
    ("d1_ps_dir_clear", "powershell", "& $env:TOOLS\\x.exe a", "clear", None, None),
    ("d1_ps_dir_clear", "powershell", ". $PSScriptRoot\\helpers.ps1", "clear", None, None),
    # bash `. $FILE` stood here as must-clear until the owner's "Flag . and source"
    # (`s_dot` in `D4_ROWS`); a spelled file is what stays clear.
    ("d1_ps_dot_clear", "bash", ". ./env.sh > out", "clear", None, None),
    ("d1_ps_bash", "bash", "$out = git status", "cnt", None, NAME_UNSEEN),
    # over-reports the rule brings, pinned so loosening one shows: a PowerShell statement
    # that starts with a variable and is no assignment; a bash array literal.
    ("d1_over", "powershell", "if ($LASTEXITCODE -ne 0) { exit 1 }", "cnt", None, NAME_UNSEEN),
    ("d1_over", "bash", 'arr=("$a" "$b")', "cnt", None, NAME_UNSEEN),
    ("d1_over", "bash", "x=$(a b) echo $y", "cnt", None, NAME_UNSEEN),
    # BLOCK 2: `<name>/..` in what the command gives as the place.
    ("d2_branch", "bash", "git -C /w/link/../r34 branch -D worktree-R-34", "cnt", BR,
     OWN_OUTSIDE),
    ("d2_branch", "bash", "git -C sub/.. branch -D worktree-R-34", "cnt", BR, OWN_OUTSIDE),
    ("d2_branch", "bash", "git -C ./sub/../. branch -D worktree-R-34", "cnt", BR, OWN_OUTSIDE),
    ("d2_branch", "bash", "git -C /w/link/../r34 push origin :worktree-R-34", "cnt", BR,
     OWN_OUTSIDE),
    ("d2_branch", "bash", "git -C /w/link/../r34 update-ref -d refs/heads/worktree-R-34", "cnt",
     BR, OWN_OUTSIDE),
    ("d2_branch", "bash", "git -C /w/link/../r34 branch -D worktree-R-34 > out", "cnt", BR,
     OWN_OUTSIDE),
    ("d2_stack", "bash", "git -C sub -C .. branch -D worktree-R-34", "cnt", BR, OWN_OUTSIDE),
    ("d2_stack", "bash", "git -C sub worktree remove ..", "cnt", WT, OWNER_UNSEEN),
    ("d2_stack", "bash", "git -C /w/r34 worktree remove ../r34", "cnt", WT, OWNER_UNSEEN),
    # a must-allow row until this decision (`GIT_ALLOW`): `r35/..`.
    ("d2_stack", "bash", "git -C ../r35 worktree remove ../r34", "cnt", WT, OWNER_UNSEEN),
    ("d2_worktree", "bash", "git worktree remove /w/link/../r34", "cnt", WT, OWNER_UNSEEN),
    ("d2_worktree", "bash", "git worktree remove sub/../../r34", "cnt", WT, OWNER_UNSEEN),
    ("d2_worktree", "bash", "git worktree remove /w/link/../r34 > out", "cnt", WT, OWNER_UNSEEN),
    # the class fixes-2 moved to clear does not carry a `name/..` place through.
    ("d2_after_hash", "bash", 'echo "x #1" && git -C "/w/link/../r34" branch -D worktree-R-34',
     "cnt", BR, OWN_OUTSIDE),
    # must-clear: a leading `..` is read as before; a name that starts with dots is a name.
    ("d2_clear", "bash", "git -C ../r34 branch -D worktree-R-34", "clear", None, None),
    ("d2_clear", "bash", "git -C ../r34/sub branch -D worktree-R-34", "clear", None, None),
    ("d2_clear", "bash", "git -C ../r34/..sub branch -D worktree-R-34", "clear", None, None),
    ("d2_clear", "bash", "git -C ./../r34 branch -D worktree-R-34", "clear", None, None),
    ("d2_clear", "bash", "git worktree remove ../r34", "clear", None, None),
    ("d2_clear", "bash", "git -C .. worktree remove r34", "clear", None, None),
    ("d2_clear", "bash", "git -C .. -C r34 branch -D worktree-R-34", "clear", None, None),
    ("d2_clear", "bash", "git worktree remove /w/r34", "clear", None, None),
    ("d2_clear", "bash", "git -C /w/link/../r34 status", "clear", None, None),
    # unchanged: what was could-not-tell or a hit stays so (no hit is weakened).
    ("d2_same", "bash", "git -C ../r35 branch -D worktree-R-34", "cnt", BR, OWN_OUTSIDE),
    ("d2_same", "bash", "git -C ../r35 branch -D feature-x", "hit", BR, DEL),
    ("d2_same", "bash", "git -C /w/link/../r34 branch -D feature-x", "hit", BR, DEL),
    ("d2_same", "bash", "git worktree remove /w/link/../r35", "hit", WT, WDEL),
    ("d2_same", "bash", "git worktree remove ../r35", "hit", WT, WDEL),
)


@ON_BOTH
@pytest.mark.parametrize("row", D3_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(D3_ROWS)])
def test_owner_decision_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _d3_case(group):
    def case(mod):
        for row in D3_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_d3_{group}"
    return case


for _group in sorted({row[0] for row in D3_ROWS}):
    globals()[f"case_d3_{_group}"] = _d3_case(_group)


def case_cnt_many_assignments_after_a_substitution(mod):
    """After an assignment's substitution the later assignments are stepped over in looking
    for a command name that may expand; past `NAME_WALK` of them the answer is
    could-not-tell, so one head never walks the whole line."""
    def make(n):
        return "x=$(a b) " + "Y=$Z " * n + "lit"
    assert_clear(mod, make(mod.NAME_WALK - 1), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_cnt_cwd_with_a_named_segment_then_dotdot(mod):
    """BLOCK 2 for the caller's cwd: the caller is to pass a real path, so a cwd that
    holds `<name>/..` is not one, and places nothing as own."""
    kept, mod._PATH = mod._PATH, posixpath
    try:
        ctx = {"cwd": "/w/link/../r34", "own_branches": ["own"], "own_worktrees": ["/w/r34"]}
        assert_cnt(mod, "git branch -D own", OWN_OUTSIDE, op=BR, ctx=ctx)
        assert_cnt(mod, "git worktree remove .", OWNER_UNSEEN, op=WT, ctx=ctx)
        assert_cnt(mod, "git -C /w/r34 worktree remove .", OWNER_UNSEEN, op=WT, ctx=ctx)
        assert_hit(mod, "git branch -D other", DEL, op=BR, ctx=ctx)
        real = dict(ctx, cwd="/w/r34")
        assert_clear(mod, "git branch -D own", ctx=real)
        assert_clear(mod, "git worktree remove .", ctx=real)
    finally:
        mod._PATH = kept


def case_cnt_named_segment_then_dotdot_by_separator(mod):
    """BLOCK 2 follows the path module's separators: a backslash is one where paths have
    drives, and part of a name elsewhere (the path is then no own worktree at all)."""
    kept = mod._PATH
    try:
        mod._PATH = ntpath
        ctx = {"cwd": "C:\\w\\r34", "own_branches": ["own"], "own_worktrees": ["C:\\w\\r34"]}
        assert_cnt(mod, "git -C 'sub\\..' branch -D own", OWN_OUTSIDE, op=BR, ctx=ctx)
        assert_cnt(mod, "git worktree remove 'C:\\w\\link\\..\\r34'", OWNER_UNSEEN, op=WT,
                   ctx=ctx)
        assert_cnt(mod, "git worktree remove C:link/../../r34", OWNER_UNSEEN, op=WT, ctx=ctx)
        assert_clear(mod, "git -C '..\\r34' branch -D own", ctx=ctx)
        # a drive is no name: `C:..\..` climbs from the cwd on that drive.
        assert_clear(mod, "git -C 'C:..\\..' branch -D own", ctx=dict(ctx, cwd="C:\\w\\r34\\a\\b"))
        mod._PATH = posixpath
        ctx = {"cwd": "/w/r34", "own_branches": ["own"], "own_worktrees": ["/w/r34"]}
        assert_clear(mod, "git -C 'sub\\..' branch -D own", ctx=ctx)
        assert_cnt(mod, "git -C sub/.. branch -D own", OWN_OUTSIDE, op=BR, ctx=ctx)
    finally:
        mod._PATH = kept


# --- R-34c, review 6 (BLOCK) and the owner's decisions of 2026-12-01 on it -------------------
# Written after that review; NO REVIEWER HAS READ these rows or the code they cover. Every
# command here is DATA for the classifier: text, never run. Rows as in `R5_ROWS`.
#
# The owner's rule: a command whose name crew cannot see must not read clear.
# "Fix all four" (B-1..B-4, with F-1..F-3), "Flag all of them now" (a wrapper or a prefix's
# own option, a `case` branch, a function body, `x=$(a; b) $CMD`), "Flag . and source".

HEAD_UNSEEN = "tfstate-head-unseen"

D4_ROWS = (
    # B-1: a misread word at or before the head (a quoted space) hides the name behind it.
    ("b1_head", "bash", 'A="x y" $G branch -D feature-x', "cnt", None, NAME_UNSEEN),
    ("b1_head", "bash", 'env "A=b c" $G branch -D feature-x', "cnt", None, NAME_UNSEEN),
    ("b1_head", "bash", 'A="x y" "$@"', "cnt", None, NAME_UNSEEN),
    ("b1_head", "bash", 'x="$(a; b)" $CMD', "cnt", None, NAME_UNSEEN),
    # the segment starts inside a quote it then closes (a cut inside the quote); its head
    # `b` is no misread word.
    ("b1_opened", "bash", 'echo "a; b c" $X', "cnt", None, NAME_UNSEEN),
    # a redirection target that holds a command, lifted before the head.
    ("b1_lifted", "bash", "> $(f a) env $CMD", "cnt", None, NAME_UNSEEN),
    # the over-reports that rule brings: the name is spelled, an argument expands.
    ("b1_over", "bash", 'A="x y" make $T', "cnt", None, NAME_UNSEEN),
    ("b1_over", "bash", 'echo "a; b" $X', "cnt", None, NAME_UNSEEN),
    ("b1_over", "bash", 'git commit -m "fix: a && b for $USER"', "cnt", None, NAME_UNSEEN),
    ("b1_over", "bash", 'if [ "$(a | b)" = "$x" ]; then echo; fi', "cnt", None, NAME_UNSEEN),
    ("b1_clear", "bash", 'env "A=b c" git status > out', "clear", None, None),
    ("b1_clear", "bash", 'A="x y" make test > out', "clear", None, None),
    ("b1_clear", "bash", 'echo "a b" $X', "clear", None, None),
    ("b1_clear", "bash", "diff <(sort $A) <(sort $B)", "clear", None, None),
    ("b1_lifted_clear", "bash", '> "$(mktemp)" make $T', "clear", None, None),
    ("b1_lifted_clear", "bash", "> $(f a) make test", "clear", None, None),
    # B-2: a word a quoted `#` hid may expand (the class of a quoted `#` stays clear only
    # where nothing hidden can).
    ("b2_hidden", "bash", 'echo "x #1" $($G branch -D feature-x)', "cnt", None, NAME_UNSEEN),
    ("b2_hidden", "bash", 'echo "x #1" `$G branch -D feature-x`', "cnt", None, NAME_UNSEEN),
    ("b2_hidden", "bash", 'cat "x #1" <($G branch -D feature-x)', "cnt", None, NAME_UNSEEN),
    ("b2_hidden", "bash", 'git commit -m "fix #123" $($G branch -D feature-x)', "cnt", None,
     NAME_UNSEEN),
    ("b2_hidden", "bash", "echo a\\ #b $($G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b2_hidden", "bash", 'echo "x #1" $( $G branch -D feature-x )', "cnt", None, NAME_UNSEEN),
    ("b2_hidden", "bash", 'echo "x #1" $(env $G branch -D feature-x)', "cnt", None,
     NAME_UNSEEN),
    # the over-report that rule brings: the hidden word is an argument.
    ("b2_class", "bash", 'echo "x #1" $CMD > out', "cnt", None, NAME_UNSEEN),
    ("b2_class", "bash", 'git commit -m "fix #123: $MSG"', "cnt", None, NAME_UNSEEN),
    # the words of a target that holds a substitution are kept with the hidden ones; they
    # are a name only with no head before them, or after an assignment's substitution.
    ("b2_target_clear", "bash", 'make test > "$(mktemp)"', "clear", None, None),
    ("b2_headless", "bash", '> "$(f $X)"', "cnt", None, NAME_UNSEEN),
    ("b2_headless_inside", "bash", 'x=$(a b) > "$(f $Y)"', "cnt", None, NAME_UNSEEN),
    ("b2_clear", "bash", 'git commit -m "fix #123 (again)" > out', "clear", None, None),
    ("b2_clear", "bash", 'git commit -m "fix #123" && git push origin "main"', "clear", None,
     None),
    # B-3: PowerShell's call operator before an expression. A `git` spelled inside it is
    # judged in a repository crew cannot see.
    ("b3_call", "powershell", "& (Get-Command git) branch -D feature-x", "cnt", BR,
     REPO_UNSEEN),
    ("b3_call", "powershell", "& (gcm git) branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("b3_call", "powershell", "& (Join-Path C:\\x git.exe) branch -D feature-x", "cnt", BR,
     REPO_UNSEEN),
    ("b3_call", "powershell", '& ("gi" + "t") branch -D feature-x', "cnt", None, NAME_UNSEEN),
    ("b3_call", "powershell", "& (Get-Command git) status", "cnt", None, NAME_UNSEEN),
    ("b3_call", "powershell", "$x = & (gcm git) branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("b3_call_alone", "powershell", "& ( Get-Command git ) branch -D feature-x", "cnt", BR,
     REPO_UNSEEN),
    # a `git` spelled behind the expression keeps its delete reading beside one that expands.
    ("b3_call_order", "powershell", '& (gcm $(env "$@" git branch -D worktree-R-34', "cnt", BR,
     REPO_UNSEEN),
    ("b3_call_as_git", "powershell", "& (Get-Tool) branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("b3_over", "powershell", "& (git status)", "cnt", None, NAME_UNSEEN),
    ("b3_clear", "powershell", "(git status)", "clear", None, None),
    ("b3_clear", "powershell", "& git status", "clear", None, None),
    ("b3_clear", "powershell", "(Get-Date).ToString()", "clear", None, None),
    ("b3_clear", "powershell", "(Get-Command git) | Format-List", "clear", None, None),
    ("b3_clear", "powershell", "echo ok && (git status)", "clear", None, None),
    # B-4: a head prefix inside a substitution before the name.
    ("b4_prefix", "bash", "echo $(env $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_assign", "bash", "echo $(A=1 $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $(command $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $(sudo $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $(exec $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $(time $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $(! $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $(if $G branch -D feature-x; then :; fi)", "cnt", None,
     NAME_UNSEEN),
    ("b4_prefix", "bash", "echo `env $G branch -D feature-x`", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $( env $G x )", "cnt", None, NAME_UNSEEN),
    ("b4_prefix", "bash", "echo $(env -- $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_dashdash_clear", "bash", "echo $(env -- make $T)", "clear", None, None),
    ("b4_option", "bash", "echo $(sudo -u u $G x)", "cnt", None, NAME_UNSEEN),
    ("b4_option_assign", "bash", "echo $(env A=1 -i $G x)", "cnt", None, NAME_UNSEEN),
    ("b4_wrapper", "bash", "echo $(nohup $G x)", "cnt", None, NAME_UNSEEN),
    ("b4_shell", "bash", 'echo $(bash -c "$CMD")', "cnt", None, NAME_UNSEEN),
    ("b4_dot", "bash", "echo $(. $FILE)", "cnt", None, NAME_UNSEEN),
    ("b4_process", "bash", "cat <(env $G branch -D feature-x)", "cnt", None, NAME_UNSEEN),
    ("b4_process", "bash", "cat <( env $G branch -D feature-x )", "cnt", None, None),
    ("b4_target", "bash", 'cat > "$(env $G x)"', "cnt", None, NAME_UNSEEN),
    ("b4_clear", "bash", "echo $(env git status)", "clear", None, None),
    ("b4_clear", "bash", "echo $(env FOO=$BAR make)", "clear", None, None),
    ("b4_clear", "bash", "echo $(basename $0)", "clear", None, None),
    ("b4_clear", "bash", "echo $(command -v $tool)", "clear", None, None),
    ("b4_clear", "bash", "echo $(bash script.sh $ARG)", "clear", None, None),
    # the walk ends with the substitution: the word after it is the outer command's.
    ("b4_closed", "bash", "echo $(env) $X", "clear", None, None),
    ("b4_closed", "bash", "diff <(env) $X", "clear", None, None),
    # F-1: PowerShell's `.` after an assignment's operator.
    # (since review 8 the command behind the assignment is judged too: the delete is named.)
    ("f1_dot", "powershell", "$x = . $tool branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("f1_dot", "powershell", "$x = . $tool x", "cnt", None, NAME_UNSEEN),
    ("f1_dotted", "powershell", "$x = .$tool branch -D feature-x", "cnt", None, NAME_UNSEEN),
    # glued to the operator: could-not-tell before review 6 too, by another rule.
    ("f1_glued", "powershell", "$x=.$tool branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("f1_glued", "powershell", "$x=. $tool branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("f1_chain", "powershell", "$a = $b = . $tool x", "cnt", None, NAME_UNSEEN),
    ("f1_glued", "powershell", "$a=$b=. $tool x", "cnt", None, SUB_UNSEEN),
    # a `.` glued to an expression, after an assignment and as the head.
    ("f1_dotted_bracket", "powershell", "$x = .(Get-Command tool) a", "cnt", None, NAME_UNSEEN),
    ("f1_dotted_head", "powershell", ".(Get-Command tool) a", "cnt", None, NAME_UNSEEN),
    ("f1_clear", "powershell", "$x = . $PSScriptRoot\\helpers.ps1", "clear", None, None),
    ("f1_clear", "powershell", "$x = $y", "clear", None, None),
    ("f1_clear", "powershell", "$x = .5", "clear", None, None),
    ("f1_clear", "powershell", "$x = .\\run.ps1 $arg", "clear", None, None),
    # F-3: `coproc` is a head prefix; behind it the first word may be the coprocess's name.
    ("f3_coproc", "bash", "coproc git branch -D feature-x", "hit", BR, DEL),
    ("f3_coproc", "bash", "coproc terraform state rm x", "hit", OP, "tf-state-write"),
    ("f3_coproc_name", "bash", "coproc $G branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("f3_coproc_named", "bash", "coproc NAME { git branch -D feature-x; }", "cnt", BR,
     REPO_UNSEEN),
    ("f3_coproc_named_name", "bash", "coproc NAME { $CMD; }", "cnt", None, NAME_UNSEEN),
    # what was could-not-tell under the unknown head `coproc` stays so.
    ("f3_kept", "bash", "coproc cat terraform.tfstate", "cnt", OP, HEAD_UNSEEN),
    ("f3_kept", "bash", "coproc terraform plan -out=x.tfstate", "cnt", OP, HEAD_UNSEEN),
    ("f3_kept", "bash", 'coproc cat terraform.tfstate "$@"', "cnt", OP, HEAD_UNSEEN),
    # the reading the words behind `coproc` had when it was the head wins a tie.
    ("f3_coproc_name", "bash", "coproc $( $G git push origin :feature-x", "cnt", BR,
     REPO_UNSEEN),
    ("f3_coproc_order", "bash", "coproc git branch -D worktree-R-34 $X", "cnt", BR, REPO_UNSEEN),
    # a delete reading among the words a `#` hid keeps its rule beside an unseen name.
    ("order", "bash", "a\\ a) $'a' #1\" git branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    # a terraform head behind `coproc` is judged by its table alone; the doubt stays.
    ("f3_coproc_tf", "bash", "coproc terraform x git branch -D feature-x $Y", "cnt", BR,
     REPO_UNSEEN),
    ("f3_coproc_tf_name", "bash", "coproc terraform plan -var x=$Y", "cnt", None, NAME_UNSEEN),
    ("f3_clear", "bash", "coproc terraform plan > out", "clear", None, None),
    ("f3_clear", "bash", "coproc git status", "clear", None, None),
    ("f3_clear", "bash", "coproc git branch -D worktree-R-34", "clear", None, None),
    # "Flag all of them now": a prefix's own option, a wrapper, a shell given a string.
    ("w_option", "bash", 'sudo -u u "$@"', "cnt", None, NAME_UNSEEN),
    ("w_option", "bash", "env -i $CMD", "cnt", None, NAME_UNSEEN),
    ("w_option", "bash", "time -p $CMD", "cnt", None, NAME_UNSEEN),
    ("w_option", "bash", "exec -a n $CMD", "cnt", None, NAME_UNSEEN),
    ("w_option", "bash", "command -p $CMD", "cnt", None, NAME_UNSEEN),
    ("w_option_assign", "bash", "env A=1 -i $CMD", "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "bash", 'nohup "$@"', "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "bash", 'trap "$CMD" EXIT', "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "bash", "xargs $CMD", "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "bash", 'eval "$CMD"', "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "bash", "nice -n 5 $CMD", "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "bash", "timeout 5 $CMD", "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "powershell", "iex $cmd", "cnt", None, NAME_UNSEEN),
    ("w_wrapper", "powershell", "Invoke-Expression $cmd", "cnt", None, NAME_UNSEEN),
    ("w_shell", "bash", 'bash -c "$CMD"', "cnt", None, NAME_UNSEEN),
    ("w_shell", "bash", 'sh -lc "$CMD"', "cnt", None, NAME_UNSEEN),
    ("w_shell", "powershell", "pwsh -Command $cmd", "cnt", None, NAME_UNSEEN),
    ("w_clear", "bash", "nohup make test > out", "clear", None, None),
    ("w_clear", "bash", "sudo -u u git status > out", "clear", None, None),
    ("w_clear", "bash", "env -i make test > out", "clear", None, None),
    ("w_clear", "bash", "sudo make $T", "clear", None, None),
    ("w_describe", "bash", "command -v $tool", "clear", None, None),
    ("w_shell_clear", "bash", "bash script.sh $ARG", "clear", None, None),
    # the over-reports that rule brings: crew reads none of their options (R-34d).
    ("w_over", "bash", "nohup ./run.sh $ARG", "cnt", None, NAME_UNSEEN),
    ("w_over", "bash", "time -p make $T", "cnt", None, NAME_UNSEEN),
    ("w_over", "bash", "xargs -n1 echo $X", "cnt", None, NAME_UNSEEN),
    ("w_over", "bash", "sudo -u $U make", "cnt", None, NAME_UNSEEN),
    # a `case` branch, a function body, a separator inside an assignment's substitution.
    ("c_case", "bash", "case x in a) $CMD;; esac", "cnt", None, NAME_UNSEEN),
    ("c_case", "bash", "case x in a|b) $CMD;; esac", "cnt", None, NAME_UNSEEN),
    ("c_case", "bash", "case x in a) echo;; b) $CMD;; esac", "cnt", None, NAME_UNSEEN),
    ("c_case", "bash", "case x in a) sudo -u u $CMD;; esac", "cnt", None, NAME_UNSEEN),
    ("c_case_glued", "bash", "case x in a)$CMD;; esac", "cnt", None, NAME_UNSEEN),
    ("c_case_bracket", "bash", "case x in (a) $CMD;; esac", "cnt", None, NAME_UNSEEN),
    ("c_case_line", "bash", "case x in\n(a) $CMD;;\nesac", "cnt", None, NAME_UNSEEN),
    ("c_case", "bash", "case x in\na) $CMD;;\nesac", "cnt", None, NAME_UNSEEN),
    ("c_function", "bash", 'f() { "$@"; }; f', "cnt", None, NAME_UNSEEN),
    ("c_function", "bash", 'f () { "$@"; }', "cnt", None, NAME_UNSEEN),
    ("c_function_word", "bash", 'function f { "$@"; }', "cnt", None, NAME_UNSEEN),
    ("c_closed", "bash", "x=$(a; b) $CMD", "cnt", None, NAME_UNSEEN),
    ("c_closed", "bash", "x=$(a | b) $CMD", "cnt", None, NAME_UNSEEN),
    ("c_closed", "bash", 'x=$(a; b "q") $CMD', "cnt", None, NAME_UNSEEN),
    ("c_closed_target", "bash", "x=$(a; b >f) $CMD", "cnt", None, NAME_UNSEEN),
    # the two quote readings disagree about the `)`: it may close what the piece did not open.
    ("c_closed_disagree", "bash", 'x=$(a; b "x\\" y) $CMD', "cnt", None, NAME_UNSEEN),
    ("c_clear", "bash", "case $x in a) echo hi;; esac", "clear", None, None),
    ("c_clear", "bash", 'f() { echo "$1"; }; f', "clear", None, None),
    ("c_clear", "bash", "x=$(a; b) echo $y", "clear", None, None),
    ("c_clear", "bash", "(cd $d && make) || echo $x", "clear", None, None),
    ("c_clear", "bash", "[[ $(a | wc -l) -gt $n ]]", "clear", None, None),
    ("c_clear", "bash", "for f in $(ls | grep x); do echo $f; done", "clear", None, None),
    ("c_balanced", "bash", "echo $(dirname $0) $X", "clear", None, None),
    ("c_balanced", "bash", "diff <(sort a) <(sort b) $X", "clear", None, None),
    # PowerShell calls no command through a bare variable: no start is read after a `)`.
    ("c_ps_clear", "powershell", "foreach ($f in (Get-Item a; Get-Item b)) { Write-Host $f }",
     "clear", None, None),
    ("c_ps_clear", "powershell", "Write-Host (Get-A; Get-B) $x", "clear", None, None),
    ("c_over", "bash", "echo $(a | b) $x", "cnt", None, NAME_UNSEEN),
    # "Flag . and source": the file's name is read as the command's.
    ("s_dot", "bash", ". $FILE", "cnt", None, NAME_UNSEEN),
    ("s_dot", "bash", '. "$FILE"', "cnt", None, NAME_UNSEEN),
    ("s_source", "bash", "source $FILE", "cnt", None, NAME_UNSEEN),
    ("s_source", "bash", "command source $FILE", "cnt", None, NAME_UNSEEN),
    ("s_source", "bash", "source $VENV/bin/activate", "cnt", None, NAME_UNSEEN),
    ("s_clear", "bash", ". ./env.sh > out", "clear", None, None),
    ("s_clear", "bash", 'source "$DIR/env.sh"', "clear", None, None),
    ("s_clear", "bash", "source venv/bin/activate > out", "clear", None, None),
    ("s_ps_source", "powershell", "source $x", "clear", None, None),
    # undecided, kept as they were: the two over-reports.
    ("kept_over", "bash", "$EDITOR $FILE", "cnt", None, SUB_UNSEEN),
    ("kept_over", "bash", "GIT_CONFIG_GLOBAL=/x git status", "cnt", None, SUB_UNSEEN),
)


@ON_BOTH
@pytest.mark.parametrize("row", D4_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(D4_ROWS)])
def test_review_6_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _d4_case(group):
    def case(mod):
        for row in D4_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_d4_{group}"
    return case


for _group in sorted({row[0] for row in D4_ROWS}):
    globals()[f"case_d4_{_group}"] = _d4_case(_group)


def case_cnt_long_run_of_dots(mod):
    """Review 6, F-2: a PowerShell `.` runs what the next word names, and the words were
    stepped over by one call each, so a long run of them overflowed the stack. They are
    stepped over in a loop, at most `NAME_WALK` of them; past that the name is one crew
    cannot read. A run below the cap that ends in a spelled name stays clear."""
    try:
        long = run(mod, ". " * LONG + "$y", "powershell", own())
    except RecursionError as exc:
        raise AssertionError("no verdict: RecursionError") from exc
    assert long["verdict"] == "could-not-tell", long
    assert_clear(mod, ". " * (mod.NAME_WALK - 1) + "tool.ps1 $y", "powershell", own())
    assert_cnt(mod, ". " * (mod.NAME_WALK + 1) + "tool.ps1 $y", NAME_UNSEEN, "powershell",
               None, own())


def case_cnt_many_case_patterns(mod):
    """Under a `case` head the word after each pattern's `)` may start a command; past
    `NAME_WALK` such places any word that may expand counts, so one head never walks the
    whole line."""
    def make(n):
        return "case x in " + "(a) echo " * n + "$y"
    assert_clear(mod, make(mod.NAME_WALK - 1), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_cnt_many_openers_in_one_word(mod):
    """A word is walked once for each substitution it opens, and each walk reads the rest
    of the word; past `NAME_WALK` openers the word is not walked: it is one crew cannot
    read, so a long word costs time linear in its length."""
    def make(n):
        return "echo " + "A=1`" * n
    assert_clear(mod, make(mod.NAME_WALK - 1), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_long_other_commands_are_read_once(mod):
    """The other commands a segment may hold (after a `)` the piece did not open) are read
    once per segment, whatever the start: every `exec` here starts a command of its own."""
    def make(n):
        return "terragrunt exec a) " * n
    assert_clear(mod, make(3), ctx=own())
    assert_linear(mod, make, own())


def case_cnt_many_prefixes_inside_a_substitution(mod):
    """Inside a substitution the head prefixes are stepped over in looking for the name;
    past `NAME_WALK` of them any later word that may expand counts."""
    def make(n):
        return "echo $(" + "env " * n + "make $T)"
    assert_clear(mod, make(mod.NAME_WALK - 2), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_allow_cwd_climb_is_read_once(mod):
    """Review 6, N-1: `_Owned.climbs` reads the caller's cwd once per judgement, however
    many deletes the command holds. The timed case could not show a mutant that reads it
    at every delete (the cost is too small beside a delete), so the calls are counted."""
    calls, kept = [], mod._named_then_up

    def counting(value, named=False):
        calls.append(value)
        return kept(value, named)

    mod._named_then_up = counting
    try:
        ctx = {"cwd": "/w/r34", "own_branches": ["own"], "own_worktrees": ["/w/r34"]}
        kept_path, mod._PATH = mod._PATH, posixpath
        try:
            assert_clear(mod, "git branch -D own; " * 20, ctx=ctx)
        finally:
            mod._PATH = kept_path
    finally:
        mod._named_then_up = kept
    assert calls == ["/w/r34"], calls


# --- review 7 of R-34c and the owner's decisions on it (2026-12-01) --------------------------
# R7-1: PowerShell's leading `.` is a head prefix. R7-2: a `.` after a `{` or `(` starts a
# command inside a PowerShell block. R7-3: a bash `$((` whose inner `(` does not close on `))`
# is a command substitution. And the expanding names review 7 left clear: the word after
# find's `-exec` family, Start-Job and friends, winpty, wsl, ssh, the git forms that run a
# command, docker run/exec, an interpreter given a script that may expand, pwsh's short forms.

D5_ROWS = (
    # R7-1: the dot call before a spelled git (and terraform), in both passes.
    ("r7_dot_head", "powershell", ". git branch -D feature-x", "hit", BR, DEL),
    ("r7_dot_head", "powershell", ". 'git' branch -D feature-x", "hit", BR, DEL),
    ("r7_dot_head", "powershell", ". git branch -D feature-x; echo $x", "hit", BR, DEL),
    ("r7_dot_head", "powershell", ". git.exe branch -D feature-x", "hit", BR, DEL),
    ("r7_dot_head_tf", "powershell", ". terraform state rm x", "hit", OP, "tf-state-write"),
    ("r7_dot_head_name", "powershell", ". $tool branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    # what was could-not-tell under the unknown head `.` stays so (found by the random
    # differential check: `. cat terraform.tfstate ;` read clear once `.` was stripped).
    ("r7_dot_kept", "powershell", ". cat terraform.tfstate", "cnt", OP, HEAD_UNSEEN),
    ("r7_dot_kept", "powershell", ". cat terraform.tfstate ;", "cnt", OP, HEAD_UNSEEN),
    ("r7_dot_kept", "powershell", ". terraform plan -out=x.tfstate", "cnt", OP, HEAD_UNSEEN),
    ("r7_dot_kept", "powershell", ". git status terraform.tfstate", "cnt", OP, HEAD_UNSEEN),
    # the word after `.` keeps the name reading it had (a bash assignment is no PowerShell
    # prefix), and an expanding name after it is read as git last, as after `&`.
    ("r7_dot_kept_name", "powershell", ". x=$(a b", "cnt", None, NAME_UNSEEN),
    ("r7_dot_kept_name", "powershell", "{. x=$(a wsl", "cnt", None, NAME_UNSEEN),
    ("r7_dot_order", "powershell", ". @args git -C ../r35 branch -D feature-x", "cnt", BR,
     REPO_UNSEEN),
    ("r7_dot_order", "powershell", ". .$tool git branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("r7_dot_order", "powershell",
     "{. .$tool @args git -C ../r35 branch -D feature-x @args $SCRIPT command", "cnt", BR,
     REPO_UNSEEN),
    ("r7_dot_order", "powershell", "{. .$tool @args git branch -D worktree-R-34 & -- wsl", "cnt",
     BR, REPO_UNSEEN),
    ("r7_dot_order", "powershell",
     ". @args $(($G x=$(a git update-ref -d refs/heads/feature-x -i .(gcm", "cnt", BR,
     REPO_UNSEEN),
    ("r7_dot_order", "powershell",
     ". then ` .$tool git push --delete origin feature-x @args bash", "cnt", BR, REPO_UNSEEN),
    ("r7_dot_head_clear", "powershell", ". git status", "clear", None, None),
    ("r7_dot_head_clear", "powershell", ". git branch -D worktree-R-34", "clear", None, None),
    ("r7_dot_head_clear", "powershell", ". ./x.ps1", "clear", None, None),
    ("r7_dot_head_clear", "powershell", ". .\\lib.ps1 $arg", "clear", None, None),
    # only the first `.` is the call: `. . git` runs nothing (CommandNotFoundException).
    ("r7_dot_head_clear", "powershell", ". . git branch -D feature-x", "clear", None, None),
    # in bash `.` reads a file named `git`: no prefix there.
    ("r7_dot_bash_clear", "bash", ". git branch -D feature-x", "clear", None, None),
    # R7-2: a `.` that starts a command inside a PowerShell block or bracket.
    # (since review 8, R8-7, the command the `.` calls is judged too: the delete is named.)
    ("r7_dot_block", "powershell", "try { . $tool branch -D feature-x } catch { }", "cnt", BR,
     REPO_UNSEEN),
    ("r7_dot_block", "powershell", "Get-X | ForEach-Object { . $tool branch -D $_ }", "cnt",
     BR, REPO_UNSEEN),
    ("r7_dot_block", "powershell", "foreach ($b in $l) { . $tool branch -D $b }", "cnt", BR,
     REPO_UNSEEN),
    ("r7_dot_block", "powershell", "try { . $tool x } catch { }", "cnt", None, NAME_UNSEEN),
    ("r7_dot_block", "powershell", "Write-Output ( . $tool x )", "cnt", None, NAME_UNSEEN),
    ("r7_dot_block_glued", "powershell", "try {. $tool x} catch { }", "cnt", None, NAME_UNSEEN),
    ("r7_dot_block_glued", "powershell", "try { .$tool x } catch { }", "cnt", None, NAME_UNSEEN),
    ("r7_dot_block_glued", "powershell", "try{ . $tool x }catch{ }", "cnt", None, NAME_UNSEEN),
    ("r7_dot_block_clear", "powershell", "Copy-Item . $dest", "clear", None, None),
    ("r7_dot_block_clear", "powershell", "Get-ChildItem . | ForEach-Object { $_.Name }", "clear",
     None, None),
    ("r7_dot_block_clear", "powershell", "try { . $PSScriptRoot\\helpers.ps1 } catch { }",
     "clear", None, None),
    ("r7_dot_block_clear", "powershell", "foreach ($f in $l) { . .\\lib.ps1 $f }", "clear", None,
     None),
    # R7-3: `$((` that does not close as arithmetic is a substitution holding a subshell.
    ("r7_arith_subst", "bash", "echo $(($G branch -D feature-x) )", "cnt", None, NAME_UNSEEN),
    ("r7_arith_subst", "bash", "echo $((env $G branch -D feature-x); true)", "cnt", None,
     NAME_UNSEEN),
    ("r7_arith_subst", "bash", "x=$(($CMD) )", "cnt", None, NAME_UNSEEN),
    ("r7_arith_subst", "bash", "echo $(($G x)+(1))", "cnt", None, NAME_UNSEEN),
    ("r7_arith_open", "bash", "echo $(($G branch -D feature-x", "cnt", None, NAME_UNSEEN),
    # the text as written is read too: its delete reading keeps its rule and operation
    # (found by the random differential check: read only as `$( (`, it lost both).
    ("r7_arith_kept", "bash", "$(($G git worktree remove ../r35", "cnt", WT, REPO_UNSEEN),
    ("r7_arith_kept", "bash", "$(($G git branch -D feature-x -x", "cnt", BR, REPO_UNSEEN),
    ("r7_arith_clear", "bash", "echo $(($N + 1))", "clear", None, None),
    ("r7_arith_clear", "bash", "echo $((N + 1)) $((M))", "clear", None, None),
    ("r7_arith_clear", "bash", "x=$(( (N + 1) * 2 ))", "clear", None, None),
    ("r7_arith_clear", "bash", "echo $((env git status) )", "clear", None, None),
    # the word after find's -exec family is a command's name.
    ("r7_find", "bash", "find . -exec $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r7_find", "bash", 'find . -execdir "$CMD" {} +', "cnt", None, NAME_UNSEEN),
    ("r7_find", "bash", "find . -ok $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r7_find", "bash", "find . -okdir $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r7_find", "bash", "find . -name x -exec env $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r7_find", "bash", "find . -exec ls {} + -exec $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r7_find_subst", "bash", "echo $(find . -exec $CMD {} +)", "cnt", None, NAME_UNSEEN),
    ("r7_find_clear", "bash", 'find "$dir" -exec rm {} +', "clear", None, None),
    ("r7_find_clear", "bash", "find $dir -name '*.log' -exec rm {} +", "clear", None, None),
    ("r7_find_clear", "bash", "find . -exec grep -l $PAT {} +", "clear", None, None),
    ("r7_find_clear", "bash", "echo $(find $dir -exec rm {} +)", "clear", None, None),
    # Start-Job and friends run their block on this machine, as Invoke-Command does.
    ("r7_wrapper", "powershell", "Start-Job -ScriptBlock $sb", "cnt", None, NAME_UNSEEN),
    ("r7_wrapper", "powershell", "sajb $sb", "cnt", None, NAME_UNSEEN),
    ("r7_wrapper", "powershell", "Start-ThreadJob $sb", "cnt", None, NAME_UNSEEN),
    ("r7_wrapper", "bash", "winpty $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_wrapper", "bash", "wsl $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_wrapper", "bash", "ssh host $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_wrapper_subst", "bash", "echo $(winpty $CMD)", "cnt", None, NAME_UNSEEN),
    ("r7_wrapper_clear", "bash", "winpty git status > out", "clear", None, None),
    ("r7_wrapper_clear", "bash", "ssh host uptime > out", "clear", None, None),
    # the git forms that run a command another word names.
    ("r7_git_runs", "bash", "git bisect run $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_git_runs", "bash", 'git rebase --exec "$CMD" main', "cnt", None, NAME_UNSEEN),
    ("r7_git_runs", "bash", 'git rebase -x "$CMD" main', "cnt", None, NAME_UNSEEN),
    ("r7_git_runs", "bash", "git rebase --exec=$CMD main", "cnt", None, NAME_UNSEEN),
    ("r7_git_runs", "bash", "git submodule foreach $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_git_runs", "bash", 'git submodule --quiet foreach "$CMD"', "cnt", None, NAME_UNSEEN),
    ("r7_git_runs", "bash", "git -C sub bisect run $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_git_runs_subst", "bash", "echo $(git bisect run $CMD)", "cnt", None, NAME_UNSEEN),
    ("r7_git_runs_clear", "bash", "git bisect run ./test.sh", "clear", None, None),
    ("r7_git_runs_clear", "bash", "git rebase -i $BASE", "clear", None, None),
    ("r7_git_runs_clear", "bash", "git submodule update --init $PATHS", "clear", None, None),
    ("r7_git_runs_clear", "bash", "git log --grep run $X", "clear", None, None),
    # docker run and exec run a command in a container: any later word that may expand.
    ("r7_docker", "bash", "docker run img $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_docker", "bash", "docker exec ctr $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_docker", "bash", "docker container run --rm img $CMD", "cnt", None, NAME_UNSEEN),
    ("r7_docker_clear", "bash", "docker build -t $TAG .", "clear", None, None),
    ("r7_docker_clear", "bash", "docker push $IMAGE", "clear", None, None),
    # pwsh's short forms of -Command and -EncodedCommand.
    ("r7_pwsh", "bash", "pwsh -e $B", "cnt", None, NAME_UNSEEN),
    ("r7_pwsh", "bash", "pwsh -com $C", "cnt", None, NAME_UNSEEN),
    ("r7_pwsh", "bash", "pwsh -Comm $C", "cnt", None, NAME_UNSEEN),
    ("r7_pwsh", "powershell", "powershell -co $C", "cnt", None, NAME_UNSEEN),
    # a spelled first word in the string: only the string reading sees the later `$x`.
    ("r7_pwsh", "bash", 'pwsh -com "Get-Thing $x"', "cnt", None, NAME_UNSEEN),
    ("r7_pwsh", "powershell", 'pwsh -e "Zm9v" $x', "cnt", None, NAME_UNSEEN),
    ("r7_pwsh_subst", "bash", "echo $(pwsh -com $C)", "cnt", None, NAME_UNSEEN),
    ("r7_pwsh_subst", "bash", 'echo $(pwsh -com "Get-Thing $x")', "cnt", None, NAME_UNSEEN),
    # -e is errexit to bash: a script after it is read as one.
    ("r7_pwsh_clear", "bash", "bash -e script.sh $ARG", "clear", None, None),
    # an interpreter given a script whose name may expand, as `. $FILE` is.
    ("r7_script", "bash", "python $SCRIPT", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "python3 -u $SCRIPT", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "python -W ignore $S", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "python -m $MOD", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", 'python -c "$CODE"', "cnt", None, NAME_UNSEEN),
    ("r7_script_option", "bash", "python -$X x.py", "cnt", None, NAME_UNSEEN),
    ("r7_script_value", "bash", "python -W $W x.py", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "python $DIR/x.py", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "bash $FILE", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "sh $FILE", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "bash -eu $FILE", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "bash -o pipefail $FILE", "cnt", None, NAME_UNSEEN),
    ("r7_script", "bash", "pwsh -File $F", "cnt", None, NAME_UNSEEN),
    ("r7_script", "powershell", "pwsh -File $F", "cnt", None, NAME_UNSEEN),
    ("r7_script", "powershell", "pwsh -NoProfile -ExecutionPolicy Bypass -File $F", "cnt", None,
     NAME_UNSEEN),
    ("r7_script", "powershell", "pwsh -ep Bypass $F", "cnt", None, NAME_UNSEEN),
    ("r7_script", "powershell", "pwsh -f $F", "cnt", None, NAME_UNSEEN),
    ("r7_script_subst", "bash", "echo $(python $SCRIPT)", "cnt", None, NAME_UNSEEN),
    ("r7_script_clear", "bash", "bash script.sh $ARG", "clear", None, None),
    ("r7_script_clear", "bash", "python script.py $ARG", "clear", None, None),
    ("r7_script_clear", "bash", "python -m pytest $ARGS", "clear", None, None),
    ("r7_script_clear", "bash", 'python "$DIR/x.py"', "clear", None, None),
    ("r7_script_clear", "bash", "python -W ignore x.py $S", "clear", None, None),
    ("r7_script_clear", "bash", 'python -c "print(1)" $X', "clear", None, None),
    ("r7_script_clear", "powershell", "pwsh -NoProfile -File ./x.ps1 $a", "clear", None, None),
    ("r7_script_clear", "bash", "echo $(python x.py $A)", "clear", None, None),
)


@ON_BOTH
@pytest.mark.parametrize("row", D5_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(D5_ROWS)])
def test_review_7_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _d5_case(group):
    def case(mod):
        for row in D5_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_d5_{group}"
    return case


for _group in sorted({row[0] for row in D5_ROWS}):
    globals()[f"case_d5_{_group}"] = _d5_case(_group)


def case_cnt_many_words_before_find_exec(mod):
    """Review 7: find's words are looked through for `-exec` at most `NAME_WALK` of them;
    past that any later word that may expand counts, so one head never walks the line."""
    def make(n):
        return "find . " + "-o " * n + "-exec rm {} + $y"
    assert_clear(mod, make(mod.NAME_WALK - 8), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_cnt_many_options_before_a_script(mod):
    """Review 7: an interpreter's options are stepped over at most `NAME_WALK` words; past
    that the word reached, and any later word that may expand, counts."""
    def make(n):
        return "python " + "-u " * n + "x.py $y"
    assert_clear(mod, make(mod.NAME_WALK - 2), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_cnt_many_options_before_a_git_runner(mod):
    """Review 7: after `git rebase` the words are looked through for `--exec` at most
    `NAME_WALK` of them; past that any later word that may expand counts."""
    def make(n):
        return "git rebase " + "-q " * n + "$y"
    assert_clear(mod, make(mod.NAME_WALK - 3), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_long_arithmetic_openers_are_linear(mod):
    """Review 7, R7-3: each `$((` is matched in one pass over the text, so many of them,
    closed or not, cost time linear in the text's length."""
    def make(n):
        return "echo " + "$((x) " * n
    assert_linear(mod, make, own())
    assert_linear(mod, lambda n: "echo " + "$((N + 1)) " * n, own())


def case_long_powershell_blocks_are_linear(mod):
    """Review 7, R7-2: every `.` that starts a command inside a block is read once per
    segment, whatever the start."""
    def make(n):
        return "try { . x } " * n
    assert_clear(mod, make(3), "powershell", own())
    assert_grows_linearly(lambda size: run(mod, make(size), "powershell", own()))


# --- review 8 (fix round 6): the owner's three decisions and R8-1 to R8-12 ---------------------
D6_ROWS = (
    # R8-1: a terraform head behind PowerShell's `.` keeps the unknown head's doubt.
    ("r8_1_dot_tf", "powershell", 'echo "a; . terraform version" $X', "cnt", None, NAME_UNSEEN),
    ("r8_1_dot_tf", "powershell", "> $(f a) . terraform version $X", "cnt", None, NAME_UNSEEN),
    ("r8_1_clear", "powershell", ". terraform version", "clear", None, None),
    ("r8_1_clear", "powershell", ". terraform plan -var x=$Y", "clear", None, None),
    # R8-11 (owner): a terraform head asks for the words that may be git too.
    ("r8_11_tf_git", "bash", "terraform version $(git branch -D feature-x)",
     "cnt", BR, REPO_UNSEEN),
    # (review 9, F2: in PowerShell the pipeline `$(` opens is judged, so these are hits.)
    ("r8_11_tf_git", "powershell", ". terraform version $(git branch -D feature-x)",
     "hit", BR, DEL),
    ("r8_11_tf_git", "powershell", "terraform version $(git branch -D feature-x)",
     "hit", BR, DEL),
    ("r8_11_tf_git", "bash", "terraform plan -var x=`git branch -D feature-x`",
     "cnt", BR, REPO_UNSEEN),
    ("r8_11_tf_git", "bash", "sudo terraform version $(git branch -D feature-x)",
     "cnt", BR, REPO_UNSEEN),
    ("r8_11_tf_git", "bash", "terraform version $(git branch -D worktree-R-34)",
     "cnt", BR, REPO_UNSEEN),
    # the fix agent's reading: the other commands the segment may start are read.
    ("r8_11_tf_other", "bash", "x=$(a; terraform version) $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_11_tf_other", "powershell", "terraform workspace select (. $tool)",
     "cnt", None, NAME_UNSEEN),
    ("r8_11_clear", "bash", "terraform plan -var x=$Y", "clear", None, None),
    ("r8_11_clear", "bash", 'terraform plan -var "x=$(git rev-parse HEAD)"', "clear", None, None),
    ("r8_11_clear", "bash", "terraform version $(git status)", "clear", None, None),
    # an over-report this brings: a word that holds `git` beside one that may expand.
    ("r8_11_over", "bash", "terraform init -from-module=git::https://x $Y",
     "cnt", None, SUB_UNSEEN),
    ("r8_11_hit", "bash", "terraform state rm x $(git status)", "hit", OP, "tf-state-write"),
    # R8-3 (owner): env, sudo, time, command and exec are prefixes by their name.
    ("r8_3_path", "bash", "/usr/bin/env git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_path", "bash", "/usr/bin/sudo git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_path", "bash", "/usr/bin/time git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_path", "bash", "/usr/bin/env -- git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_path", "bash", "/usr/bin/env /usr/bin/sudo git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_path", "bash", "sudo /usr/bin/env git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_path", "bash", "/usr/bin/env git branch -D feature-x > out", "hit", BR, DEL),
    ("r8_3_exe", "bash", "sudo.exe git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_exe", "powershell", "sudo.exe git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_exe", "powershell", "C:\\tools\\sudo.exe git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_case", "bash", "ENV git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_case", "powershell", "Sudo git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_tf", "bash", "/usr/bin/env terraform state rm x", "hit", OP, "tf-state-write"),
    ("r8_3_tf", "bash", 'su"do" terraform state rm x > out', "hit", OP, "tf-state-write"),
    ("r8_3_tf", "bash", "/usr/bin/env rm terraform.tfstate", "hit", OP, "tfstate-remove"),
    ("r8_3_name", "bash", "/usr/bin/env $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_3_name", "bash", "/usr/bin/env -i $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_3_name", "bash", '/usr/bin/sudo -u u "$@"', "cnt", None, NAME_UNSEEN),
    ("r8_3_name", "bash", "/usr/bin/time -p make $T", "cnt", None, NAME_UNSEEN),
    ("r8_3_new_heads", "bash", "/usr/bin/env python3 $SCRIPT", "cnt", None, NAME_UNSEEN),
    ("r8_3_new_heads", "bash", "/usr/bin/sudo find . -exec $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r8_3_new_heads", "bash", "/usr/bin/env git bisect run $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_3_new_heads", "bash", "sudo.exe docker run img $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_3_new_heads", "bash", "ENV ssh host $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_3_subst", "bash", "echo $(/usr/bin/env $CMD)", "cnt", None, NAME_UNSEEN),
    ("r8_3_subst", "bash", "echo $(/usr/bin/sudo python $S)", "cnt", None, NAME_UNSEEN),
    ("r8_3_subst", "bash", "echo $(sudo.exe $CMD)", "cnt", None, NAME_UNSEEN),
    # the reading the path-spelled prefix had as an unknown head is kept (`_kept_reading`).
    ("r8_3_kept", "bash", "/usr/bin/env cat terraform.tfstate", "cnt", OP, HEAD_UNSEEN),
    ("r8_3_kept", "bash", "/usr/bin/sudo cat terraform.tfstate", "cnt", OP, HEAD_UNSEEN),
    ("r8_3_kept", "bash", "/usr/bin/env -i cat terraform.tfstate $X", "cnt", OP, HEAD_UNSEEN),
    ("r8_3_kept", "bash", "/usr/bin/env $CMD terraform.tfstate", "cnt", OP, HEAD_UNSEEN),
    ("r8_3_kept", "bash", "/usr/bin/env -u A cat terraform.tfstate", "cnt", OP, HEAD_UNSEEN),
    # a prefix whose spelling may expand is a command name crew cannot read.
    ("r8_3_unseen", "bash", "$HOME/bin/env git status", "cnt", None, NAME_UNSEEN),
    ("r8_3_unseen", "bash", "$BIN/sudo git branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    ("r8_3_clear", "bash", "ls /usr/bin/env", "clear", None, None),
    ("r8_3_clear", "bash", "/usr/bin/command -v $X", "clear", None, None),
    ("r8_3_clear", "bash", "/usr/bin/env git status", "clear", None, None),
    ("r8_3_clear", "bash", "/usr/bin/env git branch -D worktree-R-34", "clear", None, None),
    ("r8_3_clear", "bash", "echo $(/usr/bin/env git status)", "clear", None, None),
    ("r8_3_clear", "bash", "echo $(/usr/bin/env) $X", "clear", None, None),
    ("r8_3_clear", "bash", "/usr/bin/envsubst $X", "clear", None, None),
    ("r8_3_clear", "bash", "cat /usr/bin/time terraform.tfstate", "clear", None, None),
    # a spelled prefix or wrapper in front of review 7's heads (no row held these).
    ("r8_front", "bash", "sudo python3 $SCRIPT", "cnt", None, NAME_UNSEEN),
    ("r8_front", "bash", "env A=1 find . -exec $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r8_front", "bash", "time git bisect run $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_front", "bash", "sudo docker run img $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_front", "bash", "nohup python $SCRIPT", "cnt", None, NAME_UNSEEN),
    ("r8_front", "bash", "nice find . -exec $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r8_front", "bash", "exec ssh host $CMD", "cnt", None, NAME_UNSEEN),
    ("r8_front", "powershell", "sudo pwsh -enc $B", "cnt", None, NAME_UNSEEN),
    ("r8_front", "powershell", ". Start-Job -ScriptBlock $sb", "cnt", None, NAME_UNSEEN),
    ("r8_front", "bash", 'command git rebase --exec "$CMD" main', "cnt", None, NAME_UNSEEN),
    ("r8_front_clear", "bash", "sudo python3 script.py $A", "clear", None, None),
    ("r8_front_clear", "bash", "env A=1 find . -name $X", "clear", None, None),
    # R8-2 (owner): every listed head is read past a PowerShell assignment.
    ("r8_2_job", "powershell", "$job = Start-Job -ScriptBlock $sb", "cnt", None, NAME_UNSEEN),
    ("r8_2_job", "powershell", "$x = sajb $sb", "cnt", None, NAME_UNSEEN),
    ("r8_2_job", "powershell", "$x = Start-ThreadJob $sb", "cnt", None, NAME_UNSEEN),
    ("r8_2_script", "powershell", "$out = python $script", "cnt", None, NAME_UNSEEN),
    ("r8_2_script", "powershell", "$x = pwsh -File $F", "cnt", None, NAME_UNSEEN),
    ("r8_2_script", "powershell", "$x = bash $F", "cnt", None, NAME_UNSEEN),
    ("r8_2_wrapper", "powershell", "$r = ssh host $cmd", "cnt", None, NAME_UNSEEN),
    ("r8_2_wrapper", "powershell", "$x = wsl $cmd", "cnt", None, NAME_UNSEEN),
    ("r8_2_wrapper", "powershell", "$x = winpty $c", "cnt", None, NAME_UNSEEN),
    ("r8_2_wrapper", "powershell", "$x = iex $cmd", "cnt", None, NAME_UNSEEN),
    ("r8_2_docker", "powershell", "$x = docker run img $c", "cnt", None, NAME_UNSEEN),
    ("r8_2_pwsh", "powershell", "$x = pwsh -enc $B", "cnt", None, NAME_UNSEEN),
    ("r8_2_pwsh", "powershell", "$x = pwsh -e $B", "cnt", None, NAME_UNSEEN),
    ("r8_2_pwsh", "powershell", '$x = powershell -com "Get-Thing $y"', "cnt", None, NAME_UNSEEN),
    ("r8_2_find", "powershell", "$x = find . -exec $c {} +", "cnt", None, NAME_UNSEEN),
    ("r8_2_git", "powershell", "$x = git bisect run $c", "cnt", None, NAME_UNSEEN),
    ("r8_2_git", "powershell", "$x = git rebase --exec $c main", "cnt", None, NAME_UNSEEN),
    ("r8_2_git", "powershell", "$x = git submodule foreach $c", "cnt", None, NAME_UNSEEN),
    ("r8_2_prefix", "powershell", "$x = sudo $cmd", "cnt", None, NAME_UNSEEN),
    ("r8_2_prefix", "powershell", "$x = env python $script", "cnt", None, NAME_UNSEEN),
    ("r8_2_dot", "powershell", "$x = . python $script", "cnt", None, NAME_UNSEEN),
    ("r8_2_chain", "powershell", "$a = $b = python $script", "cnt", None, NAME_UNSEEN),
    ("r8_2_glued_old", "powershell", "$x=python $script", "cnt", None, SUB_UNSEEN),
    ("r8_2_glued", "powershell", "$x=ssh host $cmd", "cnt", None, NAME_UNSEEN),
    ("r8_2_typed", "powershell", "[string]$x = python $script", "cnt", None, NAME_UNSEEN),
    ("r8_2_plus", "powershell", "$x += python $script", "cnt", None, NAME_UNSEEN),
    # the fix agent's reading: the command assigned from is judged, so it can be a hit.
    ("r8_2_hit", "powershell", "$x = terraform state rm y", "hit", OP, "tf-state-write"),
    ("r8_2_hit", "powershell", "$x=terraform state rm y", "hit", OP, "tf-state-write"),
    ("r8_2_hit", "powershell", "$x = git branch -D feature-x", "hit", BR, DEL),
    ("r8_2_hit", "powershell", "$a = $b = git branch -D feature-x", "hit", BR, DEL),
    ("r8_2_hit", "powershell", "$x = . git branch -D feature-x", "hit", BR, DEL),
    ("r8_2_hit", "powershell", "$x = sudo git branch -D feature-x", "hit", BR, DEL),
    # a quoted value is a string, not a command.
    ("r8_2_string", "powershell", "$c = 'git branch -D feature-x'", "cnt", BR, REPO_UNSEEN),
    ("r8_2_string", "powershell", '$c = "git branch -D feature-x"', "cnt", BR, REPO_UNSEEN),
    ("r8_2_string", "powershell", "$c = 'terraform state rm y'", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = $y", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = 1", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = $y.Trim()", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = if ($c) { 1 } else { 2 }", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = Get-Thing $y", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = git status", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = terraform show -json plan.out", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = python script.py $a", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = find . -name $n", "clear", None, None),
    ("r8_2_clear", "powershell", "$x = docker build -t $tag .", "clear", None, None),
    ("r8_2_own", "powershell", "$x = git branch -D worktree-R-34", "cnt", BR, REPO_UNSEEN),
    # R8-4: git's parser takes `--exe`, `--exec=`, `-x<cmd>` and `-ix`.
    ("r8_4_abbrev", "bash", 'git rebase --exe "$CMD" main', "cnt", None, NAME_UNSEEN),
    ("r8_4_abbrev", "bash", 'git rebase --e "$CMD" main', "cnt", None, NAME_UNSEEN),
    ("r8_4_abbrev", "bash", "git rebase --exe=$CMD main", "cnt", None, NAME_UNSEEN),
    ("r8_4_bundle", "bash", 'git rebase -ix "$CMD" main', "cnt", None, NAME_UNSEEN),
    ("r8_4_glued", "bash", "git rebase -x$CMD main", "cnt", None, NAME_UNSEEN),
    ("r8_4_glued", "bash", 'git rebase -x"$CMD" main', "cnt", None, NAME_UNSEEN),
    ("r8_4_subst", "bash", 'echo $(git rebase --exe "$CMD" main)', "cnt", None, NAME_UNSEEN),
    ("r8_4_clear", "bash", "git rebase -Xours $BASE", "clear", None, None),
    ("r8_4_clear", "bash", "git rebase -i --autosquash $BASE", "clear", None, None),
    ("r8_4_clear", "bash", "git rebase --onto $A $B", "clear", None, None),
    # R8-5: a shell's bundle that holds `o` takes the next word as its value.
    ("r8_5_bundle", "bash", "bash -euo pipefail $FILE", "cnt", None, NAME_UNSEEN),
    ("r8_5_bundle", "bash", "bash -eo pipefail $FILE", "cnt", None, NAME_UNSEEN),
    ("r8_5_bundle", "bash", "sh -euo pipefail $FILE", "cnt", None, NAME_UNSEEN),
    ("r8_5_bundle", "bash", 'bash -xuo pipefail "$FILE"', "cnt", None, NAME_UNSEEN),
    ("r8_5_bundle", "bash", "bash -oe pipefail $FILE", "cnt", None, NAME_UNSEEN),
    ("r8_5_plus", "bash", "bash +o posix $FILE", "cnt", None, NAME_UNSEEN),
    ("r8_5_subst", "bash", "echo $(bash -euo pipefail $FILE)", "cnt", None, NAME_UNSEEN),
    ("r8_5_clear", "bash", "bash -euo pipefail script.sh $A", "clear", None, None),
    ("r8_5_clear", "bash", "bash -o pipefail script.sh $A", "clear", None, None),
    ("r8_5_clear", "bash", "bash -oe pipefail script.sh $A", "clear", None, None),
    ("r8_5_clear", "bash", "bash -l script.sh $A", "clear", None, None),
    # R8-6: pwsh takes `/Name` and `--name` for `-Name` (measured, pwsh 7.7).
    ("r8_6_slash", "powershell", 'powershell /Command "Get-Thing $x"', "cnt", None, NAME_UNSEEN),
    ("r8_6_slash", "powershell", 'pwsh /c "Get-Thing $x"', "cnt", None, NAME_UNSEEN),
    ("r8_6_slash", "powershell", "pwsh /enc $B", "cnt", None, NAME_UNSEEN),
    ("r8_6_file", "powershell", "pwsh /File $F", "cnt", None, NAME_UNSEEN),
    ("r8_6_file", "powershell", "pwsh /nop /f $F", "cnt", None, NAME_UNSEEN),
    ("r8_6_file", "powershell", "pwsh --file $F", "cnt", None, NAME_UNSEEN),
    ("r8_6_file", "powershell", "pwsh --ExecutionPolicy Bypass --File $F",
     "cnt", None, NAME_UNSEEN),
    ("r8_6_dash", "bash", 'pwsh --command "Get-Thing $x"', "cnt", None, NAME_UNSEEN),
    ("r8_6_dash", "powershell", 'pwsh --enc "Zm9v" $x', "cnt", None, NAME_UNSEEN),
    ("r8_6_subst", "bash", 'echo $(pwsh --command "Get-Thing $x")', "cnt", None, NAME_UNSEEN),
    ("r8_6_clear", "bash", "pwsh /srv/x.ps1 $a", "clear", None, None),
    ("r8_6_clear", "powershell", "pwsh /File ./x.ps1 $a", "clear", None, None),
    ("r8_6_clear", "powershell", "pwsh --file ./x.ps1 $a", "clear", None, None),
    ("r8_6_clear", "powershell", "pwsh --version", "clear", None, None),
    # R8-7: a `.` calls a command behind `$(`, `@(`, a cast, `return` and `throw`.
    ("r8_7_subexpr", "powershell", "Write-Output $(. $tool branch -D feature-x)",
     "cnt", BR, REPO_UNSEEN),
    ("r8_7_subexpr", "powershell", "@(. $tool x)", "cnt", None, SUB_UNSEEN),
    ("r8_7_subexpr", "powershell", "[void](. $tool x)", "cnt", None, SUB_UNSEEN),
    ("r8_7_subexpr", "powershell", "Write-Output @(. $tool x)", "cnt", None, NAME_UNSEEN),
    ("r8_7_subexpr_glued", "powershell", "Write-Output $(.$tool x)", "cnt", None, NAME_UNSEEN),
    ("r8_7_subexpr_glued", "powershell", "Write-Output @(.$tool x)", "cnt", None, NAME_UNSEEN),
    ("r8_7_subexpr_glued", "powershell", "Write-Output @(.(gcm x) a)", "cnt", None, NAME_UNSEEN),
    ("r8_7_return", "powershell", "return . $tool x", "cnt", None, NAME_UNSEEN),
    ("r8_7_return", "powershell", "throw . $tool x", "cnt", None, NAME_UNSEEN),
    ("r8_7_return", "powershell", "return .$tool x", "cnt", None, NAME_UNSEEN),
    ("r8_7_return", "powershell", "if ($a) { return . $tool x }", "cnt", None, NAME_UNSEEN),
    # the owner, 2026-12-01: `.` starts a command in every PowerShell block, so a hit.
    ("r8_7_hit", "powershell", "try { . git branch -D feature-x } catch { }", "hit", BR, DEL),
    ("r8_7_hit", "powershell", "do { . git branch -D feature-x } while (1)", "hit", BR, DEL),
    ("r8_7_hit", "powershell", "if ($a) { . git branch -D feature-x }", "hit", BR, DEL),
    ("r8_7_hit", "powershell", "Write-Output $(. git branch -D feature-x)", "hit", BR, DEL),
    ("r8_7_hit", "powershell", "try { . x } catch { . git branch -D feature-x }", "hit", BR, DEL),
    ("r8_7_hit", "powershell", "try { . x; . git branch -D feature-x } catch { }", "hit", BR, DEL),
    ("r8_7_hit", "powershell", "Get-X | ForEach-Object { . git branch -D feature-x }",
     "hit", BR, DEL),
    ("r8_7_hit", "powershell", "try { . git worktree remove ../r35 } catch { }", "hit", WT, WDEL),
    ("r8_7_hit", "powershell", "Write-Output @(. git branch -D feature-x)", "hit", BR, DEL),
    ("r8_7_hit", "powershell", "[void](. git branch -D feature-x)", "hit", BR, DEL),
    ("r8_7_return_hit", "powershell", "return . git branch -D feature-x", "hit", BR, DEL),
    ("r8_7_return_hit", "powershell", "return . terraform state rm x", "hit", OP, "tf-state-write"),
    ("r8_7_return_hit", "powershell", "throw . git branch -D feature-x", "hit", BR, DEL),
    ("r8_7_hit_tf", "powershell", "try { . terraform state rm x } catch { }",
     "hit", OP, "tf-state-write"),
    ("r8_7_hit_tf", "powershell", "Write-Output $(. terraform state rm x)",
     "hit", OP, "tf-state-write"),
    # the command the `.` calls ends with its block.
    ("r8_7_end", "powershell", "try { . x } finally { Remove-Item terraform.tfstate }",
     "cnt", OP, HEAD_UNSEEN),
    ("r8_7_end", "powershell",
     "try { . git branch -D worktree-R-34 } catch { Write-Output feature-x }", "clear", None, None),
    # a brace glued to the target closes the block (review 9, N1: measured on pwsh 7.7).
    ("r8_7_glued_brace", "powershell", "try { . git branch -D feature-x} catch { }",
     "hit", BR, DEL),
    ("r8_7_clear", "powershell", "try { . git branch -D worktree-R-34 } catch { }",
     "clear", None, None),
    ("r8_7_clear", "powershell", "try { . git status } catch { }", "clear", None, None),
    ("r8_7_clear", "powershell", "Copy-Item . $dest", "clear", None, None),
    ("r8_7_clear", "powershell", "return .\\lib.ps1 $x", "clear", None, None),
    ("r8_7_clear", "powershell", "return $x", "clear", None, None),
    ("r8_7_clear", "powershell", "Write-Output $(./x.ps1 $a)", "clear", None, None),
    ("r8_7_clear", "powershell", "try { . ./x.ps1 $a } catch { }", "clear", None, None),
    ("r8_7_clear", "powershell", "try { . terraform plan } catch { }", "clear", None, None),
    ("r8_7_clear", "powershell", "Write-Output (Get-Item .).Name $x", "clear", None, None),
    # R8-8: inside a substitution the word after find's `-exec` is read as a head is.
    ("r8_8_exec", "bash", 'x=$(find . -exec sh -c "$CMD" {} +)', "cnt", None, NAME_UNSEEN),
    ("r8_8_exec", "bash", "echo $(find . -exec bash $F {} +)", "cnt", None, NAME_UNSEEN),
    ("r8_8_exec", "bash", "echo $(find . -exec python $S {} +)", "cnt", None, NAME_UNSEEN),
    ("r8_8_exec", "bash", "echo $(find . -exec git bisect run $C {} +)", "cnt", None, NAME_UNSEEN),
    ("r8_8_exec", "bash", "echo $(find . -exec docker run img $C {} +)", "cnt", None, NAME_UNSEEN),
    ("r8_8_exec", "bash", 'echo `find . -exec sh -c "$CMD" {} +`', "cnt", None, NAME_UNSEEN),
    ("r8_8_find", "bash", 'echo $(find . -exec find {} -name $X ";")', "cnt", None, NAME_UNSEEN),
    ("r8_8_clear", "bash", "echo $(find . -exec grep -l $PAT {} +)", "clear", None, None),
    ("r8_8_clear", "bash", "echo $(find . -name $X)", "clear", None, None),
    # an over-report: there every later word that may expand counts.
    ("r8_8_over", "bash", "echo $(find . -exec bash script.sh $A {} +)", "cnt", None, NAME_UNSEEN),
    # R8-9: python under a versioned name, and the other shells.
    ("r8_9_python", "bash", "python3.12 $S", "cnt", None, NAME_UNSEEN),
    ("r8_9_python", "bash", "python2 $S", "cnt", None, NAME_UNSEEN),
    ("r8_9_python", "bash", "pypy3 $S", "cnt", None, NAME_UNSEEN),
    ("r8_9_python", "bash", "python3.12 -u $S", "cnt", None, NAME_UNSEEN),
    ("r8_9_python", "bash", 'python3.12 -c "$CODE"', "cnt", None, NAME_UNSEEN),
    ("r8_9_python", "bash", "/usr/bin/python3.12 $S", "cnt", None, NAME_UNSEEN),
    ("r8_9_python", "powershell", "pythonw $S", "cnt", None, NAME_UNSEEN),
    ("r8_9_shell", "bash", "ash $F", "cnt", None, NAME_UNSEEN),
    ("r8_9_shell", "bash", "mksh $F", "cnt", None, NAME_UNSEEN),
    ("r8_9_shell", "bash", "fish $F", "cnt", None, NAME_UNSEEN),
    ("r8_9_shell", "bash", "tcsh $F", "cnt", None, NAME_UNSEEN),
    ("r8_9_string", "bash", 'ash -c "$CMD"', "cnt", None, NAME_UNSEEN),
    ("r8_9_string", "bash", 'fish -c "make $x"', "cnt", None, NAME_UNSEEN),
    ("r8_9_subst", "bash", "echo $(python3.12 $S)", "cnt", None, NAME_UNSEEN),
    ("r8_9_subst_shell", "bash", "echo $(ash $F)", "cnt", None, NAME_UNSEEN),
    ("r8_9_clear", "bash", "python3.12 script.py $A", "clear", None, None),
    ("r8_9_clear", "bash", "fish script.fish $A", "clear", None, None),
    ("r8_9_clear", "bash", "python3-config --cflags $X", "clear", None, None),
    ("r8_9_clear", "bash", "pythonista $X", "clear", None, None),
    # R8-10: a trigger word spelled with a quote or an escape.
    ("r8_10_find", "bash", 'find . -ex"ec" $CMD {} +', "cnt", None, NAME_UNSEEN),
    ("r8_10_find", "bash", "find . \\-exec $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r8_10_find", "bash", "find . '-exec' $CMD {} +", "cnt", None, NAME_UNSEEN),
    ("r8_10_git", "bash", 'git bisect r"un" $CMD', "cnt", None, NAME_UNSEEN),
    ("r8_10_git", "bash", 'git rebase --ex"ec" $CMD', "cnt", None, NAME_UNSEEN),
    ("r8_10_git", "bash", 'git submodule for"each" $CMD', "cnt", None, NAME_UNSEEN),
    ("r8_10_docker", "bash", 'docker r"un" img $CMD', "cnt", None, NAME_UNSEEN),
    ("r8_10_subst", "bash", 'echo $(find . -ex"ec" $CMD {} +)', "cnt", None, NAME_UNSEEN),
    ("r8_10_subst", "bash", 'echo $(git bisect r"un" $CMD)', "cnt", None, NAME_UNSEEN),
    ("r8_10_clear", "bash", 'git commit -m "fix run: $MSG"', "clear", None, None),
    ("r8_10_clear", "bash", 'find "$dir" -name "my file" -delete', "clear", None, None),
    ("r8_10_clear", "bash", 'find . -name "*.py" -newer $REF', "clear", None, None),
    ("r8_10_clear", "bash", 'docker build -t "$TAG" .', "clear", None, None),
    # R8-12: `-cx` gives a shell its command as `-xc` does.
    ("r8_12_bundle", "bash", 'bash -cx "make $x"', "cnt", None, NAME_UNSEEN),
    ("r8_12_bundle", "bash", 'sh -cx "make $x"', "cnt", None, NAME_UNSEEN),
    ("r8_12_bundle", "bash", 'bash -cex "make $x"', "cnt", None, NAME_UNSEEN),
    ("r8_12_bundle", "bash", 'echo $(bash -cx "make $x")', "cnt", None, NAME_UNSEEN),
    ("r8_12_clear", "bash", "bash -x script.sh $ARG", "clear", None, None),
    ("r8_12_clear", "bash", "bash --rcfile x script.sh $ARG", "clear", None, None),
    ("r8_12_clear", "bash", "pwsh -ExecutionPolicy Bypass -File build.ps1 $arg",
     "clear", None, None),
    ("r8_12_clear", "powershell", "pwsh -ExecutionPolicy Bypass -File build.ps1 $arg",
     "clear", None, None),
    # review 8's weak rows, with a word that expands so the raw pass answers.
    ("r8_weak_clear", "bash", "git bisect start $BAD $GOOD", "clear", None, None),
    ("r8_weak_clear", "bash", "git bisect good $REV", "clear", None, None),
    ("r8_weak_clear", "bash", "git bisect run ./test.sh; echo $x", "clear", None, None),
    ("r8_weak_clear", "powershell", ". git status; echo $x", "clear", None, None),
    ("r8_weak_clear", "powershell", ". git log $rev", "clear", None, None),
    ("r8_weak_clear", "powershell", ". ./x.ps1 $a", "clear", None, None),
    # quoted strings: only the string reading sees the later `$x`.
    ("r8_weak_pwsh", "bash", 'pwsh -e "Zm9v" $x', "cnt", None, NAME_UNSEEN),
    ("r8_weak_pwsh", "bash", 'pwsh -Comm "Get-Thing $x"', "cnt", None, NAME_UNSEEN),
    ("r8_weak_pwsh", "powershell", 'powershell -co "Get-Thing $x"', "cnt", None, NAME_UNSEEN),
    ("r8_weak_pwsh", "bash", 'pwsh -en "Zm9v" $x', "cnt", None, NAME_UNSEEN),
    # `_later_unseen`'s branches, one group each.
    ("r8_later_after", "bash", "echo $(git bisect run $C)", "cnt", None, NAME_UNSEEN),
    ("r8_later_after", "bash", "echo $(docker run img $C)", "cnt", None, NAME_UNSEEN),
    ("r8_later_prefix", "bash", "echo $(find . -exec env grep $PAT {} +)",
     "cnt", None, NAME_UNSEEN),
    ("r8_later_wrapper", "bash", "echo $(find . -exec nohup grep $PAT {} +)",
     "cnt", None, NAME_UNSEEN),
    ("r8_later_name", "bash", "echo $(find . -exec $CMD {} +)", "cnt", None, NAME_UNSEEN),
    ("r8_later_script", "bash", "echo $(python $SCRIPT)", "cnt", None, NAME_UNSEEN),
    ("r8_exec_find", "bash", 'find . -exec find {} -name $X ";"', "cnt", None, NAME_UNSEEN),
    # over-reports that are disclosed (review 8).
    ("r8_over", "bash", 'x=$(python "$DIR/x.py")', "cnt", None, NAME_UNSEEN),
    # an over-report: an upper-case `TIME` is the prefix on Windows only.
    ("r8_3_case_over", "bash", "TIME git branch -D feature-x", "hit", BR, DEL),
    ("r8_7_next", "powershell", "Write-Output (. git branch -D feature-x (. x))", "hit", BR, DEL),
    ("r8_7_next", "powershell", "try { . git branch -D feature-x (. x) } catch { }",
     "hit", BR, DEL),
    ("r8_7_open", "powershell", "Write-Output $(. git branch -D feature-x", "hit", BR, DEL),
    ("r8_7_open", "powershell", "if ($a) { . git branch -D feature-x", "hit", BR, DEL),
    ("r8_3_raw", "bash", "/usr/bin/env git branch -D feature-x; echo $x", "hit", BR, DEL),
    ("r8_3_raw", "bash", "echo $x; sudo.exe terraform state rm y", "hit", OP, "tf-state-write"),
    # (review 9, F2: the pipeline the `(` opens is judged, so this is a hit.)
    ("r8_2_cap", "powershell", "$x = (git branch -D feature-x)", "hit", BR, DEL),
    # Fix round 6: a terraform head found only through a word the raw pass may have
    # misread keeps the reading the head as written had (an unknown one). These six moved
    # to clear in the round's differential (seeds 11 and 12); each was could-not-tell at
    # 9cb74cffc.
    ("r6_misread_tf", "powershell", "command `env terraform esac", "cnt", None, NAME_UNSEEN),
    ("r6_misread_tf", "powershell", "`env terraform worktree-R-34 `env", "cnt", None,
     NAME_UNSEEN),
    ("r6_misread_tf", "powershell", '`env terraform "x || # fi <( |', "cnt", None, NAME_UNSEEN),
    ("r6_misread_tf", "bash", 'A="x `env terraform ) eval #', "cnt", None, NAME_UNSEEN),
    ("r6_misread_tf", "powershell", "`env terraform xargs $T <( -p", "cnt", None, NAME_UNSEEN),
    ("r6_misread_tf", "powershell", 'A="x `env terraform -C a) echo origin function "$0")"',
     "cnt", None, NAME_UNSEEN),
    ("r6_misread_tf", "powershell", "`env terraform version", "cnt", None, NAME_UNSEEN),
    # the terraform head is still found: its table's hit stays.
    ("r6_misread_tf_hit", "powershell", "`env terraform state rm x", "hit", OP,
     "tf-state-write"),
    ("r6_misread_tf_hit", "bash", 'e"n"v terraform state rm x', "hit", OP, "tf-state-write"),
    ("r6_misread_tf_clear", "bash", 'e"n"v terraform version', "clear", None, None),
    ("r6_misread_tf_clear", "powershell", "env terraform version", "clear", None, None),
    # Fix round 6: pwsh's `--exec` is read as `-exec` (a string flag to the `-...c` pattern
    # since before review 7) wherever it is read. These three moved to clear in the round's
    # differential (fuzz5, seeds 31 and 32); each was could-not-tell at 9cb74cffc.
    ("r6_pwsh_dashdash", "bash", "pwsh --exec $out", "cnt", None, NAME_UNSEEN),
    ("r6_pwsh_dashdash", "powershell", "pwsh --exec $out", "cnt", None, NAME_UNSEEN),
    ("r6_pwsh_dashdash", "bash", '; -x done coproc sajb \n pwsh --exec "$0")"', "cnt", None,
     NAME_UNSEEN),
    ("r6_pwsh_dashdash", "bash", ') make +2)) pwsh 2>&1 --exec " $(env', "cnt", None,
     NAME_UNSEEN),
    # an over-report this brings, as `pwsh -exec x $out` already was.
    ("r6_pwsh_dashdash_over", "bash", "pwsh --exec x $out", "cnt", None, NAME_UNSEEN),
)


@ON_BOTH
@pytest.mark.parametrize("row", D6_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(D6_ROWS)])
def test_review_8_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _d6_case(group):
    def case(mod):
        for row in D6_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_d6_{group}"
    return case


for _group in sorted({row[0] for row in D6_ROWS}):
    globals()[f"case_d6_{_group}"] = _d6_case(_group)


# Review 9 (a reading of fix round 6; BLOCK) and the owner's "Fix all in round 7"
# (2026-12-01). PowerShell behaviour named here was measured on pwsh 7.7 and 5.1.
D7_ROWS = (
    # B1: a command after an assignment whose substitution holds a separator is judged
    # (`ctx.starts`, `_start_readings`): the raw pass cut inside the substitution.
    ("r9_b1_hit", "bash", "x=$(a; b) git branch -D feature-x", "hit", BR, DEL),
    ("r9_b1_hit", "bash", "x=$(a && b) git branch -D feature-x", "hit", BR, DEL),
    ("r9_b1_hit", "bash", "x=$(a | b) git branch -D feature-x", "hit", BR, DEL),
    ("r9_b1_hit", "bash", "x=$(a || b) git branch -D feature-x", "hit", BR, DEL),
    ("r9_b1_hit", "bash", "x=$(a & b) git branch -D feature-x", "hit", BR, DEL),
    ("r9_b1_hit", "bash", "x=$(a; terraform version) git push origin :feature-x", "hit", BR,
     DEL),
    ("r9_b1_hit", "bash", "x=$(a; terraform version) git worktree remove ../r35", "hit", WT,
     WDEL),
    ("r9_b1_hit", "bash", "x=$(a; terraform version) rm terraform.tfstate", "hit", OP,
     "tfstate-remove"),
    ("r9_b1_hit", "bash", "B=$(a; terraform output -raw b) git branch -D feature-x", "hit", BR,
     DEL),
    ("r9_b1_hit", "bash", "x=$(a; b) sudo git branch -D feature-x", "hit", BR, DEL),
    ("r9_b1_hit", "bash", "x=$(a; b) y=$(c; d) git branch -D feature-x", "hit", BR, DEL),
    # (`echo $(a | b) git branch -D feature-x` was a hit here; review 10, item 4: echo runs
    # none of its arguments, so it is clear again: `r10_4_clear`.)
    ("r9_b1_hit", "bash", "x=$(a; b) \\\ngit branch -D feature-x", "hit", BR, DEL),
    # the same reading closes two pinned blind spots (a fix agent's reading, not an owner
    # choice): the command after a function's `()` and after a `case` pattern's `)`.
    ("r9_b1_compound", "bash", "f() { git branch -D feature-x; }; f", "hit", BR, DEL),
    ("r9_b1_compound", "bash", "case x in a) git branch -D feature-x;; esac", "hit", BR, DEL),
    ("r9_b1_clear", "bash", "x=$(a; b) git status", "clear", None, None),
    ("r9_b1_clear", "bash", "x=$(a; b) git branch -D worktree-R-34", "clear", None, None),
    ("r9_b1_clear", "bash", "x=$(a; git status) echo hi", "clear", None, None),
    # B2: `return`, `throw` and `exit` (any case) before a word that is no value run it.
    ("r9_b2_hit", "powershell", "return git branch -D feature-x", "hit", BR, DEL),
    ("r9_b2_hit", "powershell", "throw git branch -D feature-x", "hit", BR, DEL),
    ("r9_b2_hit", "powershell", "exit git branch -D feature-x", "hit", BR, DEL),
    ("r9_b2_hit", "powershell", "Return git branch -D feature-x", "hit", BR, DEL),
    ("r9_b2_hit", "powershell", "RETURN git branch -D feature-x", "hit", BR, DEL),
    ("r9_b2_hit", "powershell", "return terraform state rm x", "hit", OP, "tf-state-write"),
    ("r9_b2_hit", "powershell", "return git branch -D feature-x; echo hi", "hit", BR, DEL),
    ("r9_b2_hit", "powershell", "return `\ngit branch -D feature-x", "hit", BR, DEL),
    ("r9_b2_cnt", "powershell", "return Start-Job -ScriptBlock $sb", "cnt", None, NAME_UNSEEN),
    ("r9_b2_glued", "powershell", "throw(git branch -D feature-x)", "hit", BR, DEL),
    ("r9_b2_clear", "powershell", "return $x", "clear", None, None),
    ("r9_b2_clear", "powershell", "return $tool branch -D feature-x", "clear", None, None),
    ("r9_b2_clear", "powershell", 'throw "boom"', "clear", None, None),
    ("r9_b2_clear", "powershell", "exit 1", "clear", None, None),
    ("r9_b2_clear", "powershell", "return -1", "clear", None, None),
    ("r9_b2_clear", "powershell", "return git status", "clear", None, None),
    ("r9_b2_clear", "powershell", "return git branch -D worktree-R-34", "clear", None, None),
    ("r9_b2_clear", "powershell", "exit; git status", "clear", None, None),
    # a string or a block is a value: a delete in it is no command (a string's is read only
    # as a word that may be git, as before).
    ("r9_b2_value", "powershell", 'return "git branch -D $x"', "cnt", BR, REPO_UNSEEN),
    ("r9_b2_value", "powershell", "return { git branch -D feature-x }", "clear", None, None),
    ("r9_b2_value", "powershell", "return {git branch -D feature-x}", "clear", None, None),
    # F1: `exit .` calls the word after the `.`, as `return .` does.
    ("r9_f1", "powershell", "exit . git branch -D feature-x", "hit", BR, DEL),
    ("r9_f1", "powershell", "EXIT . git branch -D feature-x", "hit", BR, DEL),
    ("r9_f1", "powershell", "exit . $tool branch -D feature-x", "cnt", BR, REPO_UNSEEN),
    # F2: the pipeline a PowerShell `(`, `$(` or `@(` opens is judged (`_paren_reading`).
    ("r9_f2_cnt", "powershell", "$job = $(Start-Job -ScriptBlock $sb)", "cnt", None,
     NAME_UNSEEN),
    ("r9_f2_cnt", "powershell", "Write-Output $(pwsh -enc $B)", "cnt", None, NAME_UNSEEN),
    ("r9_f2_cnt", "powershell", "Write-Output $(pwsh --exec $B)", "cnt", None, NAME_UNSEEN),
    ("r9_f2_cnt", "powershell", "Write-Output $(Start-Job -ScriptBlock $sb)", "cnt", None,
     NAME_UNSEEN),
    ("r9_f2_cnt", "powershell", "Write-Output $( $(Start-Job -ScriptBlock $sb) )", "cnt",
     None, NAME_UNSEEN),
    ("r9_f2_cnt", "powershell", "$job = $( Start-Job -ScriptBlock $sb )", "cnt", None,
     NAME_UNSEEN),
    ("r9_f2_cnt", "powershell", "Write-Output @(Start-Job -ScriptBlock $sb)", "cnt", None,
     NAME_UNSEEN),
    ("r9_f2_cnt", "powershell", "Write-Output (pwsh -enc $B)", "cnt", None, NAME_UNSEEN),
    ("r9_f2_hit", "powershell", "Write-Output $(terraform state rm x)", "hit", OP,
     "tf-state-write"),
    ("r9_f2_hit", "powershell", "Write-Output $(git branch -D feature-x)", "hit", BR, DEL),
    ("r9_f2_hit", "powershell", "return (git branch -D feature-x)", "hit", BR, DEL),
    ("r9_f2_hit", "powershell", "Write-Output(git branch -D feature-x)", "hit", BR, DEL),
    ("r9_f2_hit", "powershell", "if(git branch -D feature-x) { }", "hit", BR, DEL),
    # a bracket standing alone before the name: the name is read as written.
    ("r9_f2_spaced", "powershell", "Write-Output ( git branch -D feature-x )", "hit", BR, DEL),
    ("r9_f2_spaced", "powershell", "return ( git branch -D feature-x )", "hit", BR, DEL),
    ("r9_f2_spaced", "powershell", "Write-Output ( rm terraform.tfstate )", "hit", OP,
     "tfstate-remove"),
    ("r9_f2_spaced", "powershell", "Write-Output ( Start-Job -ScriptBlock $sb )", "cnt", None,
     NAME_UNSEEN),
    # the pipeline ends with the bracket that closes it.
    ("r9_f2_end", "powershell", "Write-Output ( rm ) terraform.tfstate", "clear", None, None),
    ("r9_f2_clear", "powershell", "Write-Output $(Get-Item x)", "clear", None, None),
    ("r9_f2_clear", "powershell", "$y = $( $x.Name )", "clear", None, None),
    ("r9_f2_clear", "powershell", 'Write-Output ("a" + $b)', "clear", None, None),
    ("r9_f2_clear", "powershell", "Write-Output (1 + 2)", "clear", None, None),
    ("r9_f2_clear", "powershell", "foreach ($b in (Get-Branches)) { Write-Output $b }",
     "clear", None, None),
    # F3: a terraform head inside an assignment's substitution: the command after it.
    ("r9_f3", "bash", "x=$(env terraform version) $CMD", "cnt", None, NAME_UNSEEN),
    ("r9_f3", "bash", "x=$(sudo terraform version) $CMD", "cnt", None, NAME_UNSEEN),
    ("r9_f3", "bash", 'x=$(env terraform version) bash -c "$CMD"', "cnt", None, NAME_UNSEEN),
    ("r9_f3_clear", "bash", "x=$(env terraform version) echo hi", "clear", None, None),
    ("r9_f3_clear", "bash", "x=$(env terraform plan -out=$P) echo", "clear", None, None),
    ("r9_f3_clear", "bash", "x=$(( (N + 1) * 2 ))", "clear", None, None),
    # F4: python's bundled `-W`, `-X`, `-Q` take the next word when they end the bundle.
    ("r9_f4", "bash", "python -bW ignore $S", "cnt", None, NAME_UNSEEN),
    ("r9_f4", "bash", "python -bX dev $S", "cnt", None, NAME_UNSEEN),
    ("r9_f4", "bash", "x=$(python3 -bbW ignore $S)", "cnt", None, NAME_UNSEEN),
    ("r9_f4_clear", "bash", "python -bW ignore script.py", "clear", None, None),
    ("r9_f4_clear", "bash", "python -bWignore script.py", "clear", None, None),
    ("r9_f4_clear", "bash", "python -bWignore script.py $ARG", "clear", None, None),
    # N1: a `}` glued to a `.` command's last word closes the block.
    ("r9_n1", "powershell", "try {. git branch -D x}", "hit", BR, DEL),
    ("r9_n1", "powershell", "try { . git branch -D x}", "hit", BR, DEL),
    # an over-report: the reading with the mark is kept beside it, so an own branch stays
    # could-not-tell.
    ("r9_n1_over", "powershell", "try {. git branch -D worktree-R-34}", "cnt", BR,
     TARGET_UNSEEN),
)


@ON_BOTH
@pytest.mark.parametrize("row", D7_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(D7_ROWS)])
def test_review_9_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _d7_case(group):
    def case(mod):
        for row in D7_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_d7_{group}"
    return case


for _group in sorted({row[0] for row in D7_ROWS}):
    globals()[f"case_d7_{_group}"] = _d7_case(_group)


# Review 10 (a reading of fix round 7) and the owner's "Fix these, then ticket new finds"
# (2026-12-02). bash behaviour named here was measured on bash 5.3 (scratch `b10.sh`,
# `b12.sh`), PowerShell on pwsh 7.7 and 5.1 (`m10.ps1`, `m11.ps1`, `m12.ps1`).
D8_ROWS = (
    # Item 1: text glued after the `)` that closes a cut substitution: the word is still
    # an assignment, so the command after it runs (`_opened_marks`, `_lift`).
    ("r10_1_hit", "bash", "x=$(a; b)y git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b).txt git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)/y git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)-1 git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)}y git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)y=1 git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)'y' git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "PATH=$(a; b):$PATH git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)y terraform state rm x", "hit", OP, "tf-state-write"),
    ("r10_1_hit", "bash", "x=$(a; b)y git push origin :feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)y env git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=a$(b; c)d git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x+=$(a; b)y git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=1 y=$(a; b)z git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; b)y z=1 git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a $(b; c))y git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "x=$(a; (b; c); d)y git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_hit", "bash", "env x=$(a; b)y git branch -D feature-x", "hit", BR, DEL),
    ("r10_1_cnt", "bash", "x=$(a; b)y $CMD", "cnt", None, NAME_UNSEEN),
    ("r10_1_clear", "bash", "x=$(a; b)y git status", "clear", None, None),
    ("r10_1_clear", "bash", "x=$(a; b)y git branch -D worktree-R-34", "clear", None, None),
    ("r10_1_clear", "bash", "x=$(a; b)y echo hi", "clear", None, None),
    # Item 2: in PowerShell's argument mode every `(` opens a pipeline, and in any token a
    # `(` after an operator, `.` or `:` does (`_ps_opener`, `_PS_OPENS_AFTER`).
    ("r10_2_hit", "powershell", "Write-Output -InputObject:(git branch -D feature-x)", "hit",
     BR, DEL),
    ("r10_2_hit", "powershell", "Get-Item -Path:(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output -InputObject:(terraform state rm x)", "hit", OP,
     "tf-state-write"),
    ("r10_2_hit", "powershell", "Write-Output -InputObject:(Remove-Item terraform.tfstate)",
     "hit", OP, "tfstate-remove"),
    ("r10_2_hit", "powershell", "Write-Output -InputObject:( git branch -D feature-x )", "hit",
     BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output 2*(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output 1+(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output 1/(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output 1%(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output a:(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output x.(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output -Foo:x(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_hit", "powershell", "Write-Output ab.cd(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_ops", "powershell", "$x = $a+(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_ops", "powershell", "$x = $a-(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_ops", "powershell", "$x = $a*(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_ops", "powershell", "$x = $a%(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_ops", "powershell", "$x = $a.(git branch -D feature-x)", "hit", BR, DEL),
    ("r10_2_ops", "powershell", '$x = "s".Length+(git branch -D feature-x)', "hit", BR, DEL),
    ("r10_2_ops", "powershell", "$x = [int]::MaxValue-(git branch -D feature-x)", "hit", BR,
     DEL),
    ("r10_2_cnt", "powershell", "Write-Output -InputObject:(Start-Job -ScriptBlock $sb)",
     "cnt", None, NAME_UNSEEN),
    # a new opener does not end the pipeline review 9's opener began (these moved toward
    # clear in the round's third differential, fuzz9 seed 91, before `kept_at`).
    ("r10_2_kept", "powershell", "ash )) python3.12 $( python .(gcm $x= sudo -D", "cnt", None,
     None),
    ("r10_2_kept", "powershell", 'x=$(findwhile*e"n"v($T;ash', "cnt", None, None),
    ("r10_2_clear", "powershell", "Write-Output -InputObject:(git status)", "clear", None,
     None),
    ("r10_2_clear", "powershell", "Write-Output -InputObject:(git branch -D worktree-R-34)",
     "clear", None, None),
    ("r10_2_clear", "powershell", "Get-ChildItem -Path:(Get-Location)", "clear", None, None),
    ("r10_2_clear", "powershell", "Write-Output -InputObject:(1 + 2)", "clear", None, None),
    ("r10_2_clear", "powershell", 'Write-Output $s.Replace("a", "b")', "clear", None, None),
    ("r10_2_clear", "powershell", "git commit -m fix(scope)", "clear", None, None),
    # a block is a value: `-InputObject:{...}` runs nothing (measured: a binding error).
    ("r10_2_clear", "powershell", "Write-Output -InputObject:{git branch -D feature-x}",
     "clear", None, None),
    # Item 3: `function NAME [()] {` starts the command after it, as `NAME() {` does.
    ("r10_3_hit", "bash", "function f { git branch -D feature-x; }; f", "hit", BR, DEL),
    ("r10_3_hit", "bash", "function f() { git branch -D feature-x; }; f", "hit", BR, DEL),
    ("r10_3_hit", "bash", "function f () { git branch -D feature-x; }", "hit", BR, DEL),
    ("r10_3_hit", "bash", "function my-f { git branch -D feature-x; }; my-f", "hit", BR, DEL),
    ("r10_3_hit", "bash", "function a::b { git branch -D feature-x; }; a::b", "hit", BR, DEL),
    ("r10_3_hit", "bash", "function f() ( git branch -D feature-x )", "hit", BR, DEL),
    # the function keyword's start does not split a command another start begins (these
    # moved toward clear in the round's first differential, fuzzhits seeds 11 and 12).
    ("r10_3_hit", "bash", "function ) git push origin :feature-x A=1 (a)", "hit", BR, DEL),
    ("r10_3_hit", "bash", "function > a) git update-ref -d refs/heads/feature-x", "hit", BR,
     None),
    ("r10_3_clear", "bash", "function f { git status; }", "clear", None, None),
    ("r10_3_clear", "bash", "function f { git branch -D worktree-R-34; }", "clear", None,
     None),
    ("r10_3_clear", "bash", "echo function f git branch -D feature-x", "clear", None, None),
    # Item 4: after a `)` that closes a substitution whose command runs no later word, the
    # words after it are that command's arguments (measured: `echo $(a; b) p`, `declare
    # x=$(a; b)y p`, `export`, `local` run no `p`). These were clear before review 9.
    ("r10_4_clear", "bash", "echo $(date; hostname) git push origin :feature-x", "clear",
     None, None),
    ("r10_4_clear", "bash", "printf '%s' $(a; b) git branch -D feature-x", "clear", None,
     None),
    ("r10_4_clear", "bash", "echo $(a | b) git branch -D feature-x", "clear", None, None),
    ("r10_4_clear", "bash", "echo x $(a; b) git branch -D feature-x", "clear", None, None),
    ("r10_4_clear", "bash", "declare x=$(a; b) git branch -D feature-x", "clear", None, None),
    ("r10_4_clear", "bash", "export x=$(a; b) git branch -D feature-x", "clear", None, None),
    ("r10_4_clear", "bash", "test $(a; b) git branch -D feature-x", "clear", None, None),
    ("r10_4_clear", "bash", "x+=1 echo $(a; b) git branch -D feature-x", "clear", None, None),
    ("r10_4_clear", "bash", "echo $(a; b) y=$(c; d) git branch -D feature-x", "clear", None,
     None),
    # a name that may expand there is still read (`_other_names`).
    ("r10_4_cnt", "bash", "echo $(a; b) $CMD", "cnt", None, NAME_UNSEEN),
    # B1's hits stay: an assignment, a head prefix, a wrapper or a name that may expand.
    ("r10_4_runs", "bash", "env x=$(a; b) git branch -D feature-x", "hit", BR, DEL),
    ("r10_4_runs", "bash", "sudo x=$(a; b) git branch -D feature-x", "hit", BR, DEL),
    ("r10_4_runs", "bash", "/usr/bin/env x=$(a; b) git branch -D feature-x", "hit", BR, DEL),
    ("r10_4_runs", "bash", "if (a; b) then git branch -D feature-x; fi", "hit", BR, DEL),
    ("r10_4_runs", "bash", "$(a; b) git branch -D feature-x", "hit", BR, DEL),
    # only a listed command runs none of its words (these moved toward clear in the
    # round's second differential while the list was open).
    ("r10_4_runs", "bash", "-c x=$(a & b) git branch -D worktree-R-34 sudo", "hit", BR, DEL),
    ("r10_4_runs", "bash", "source $( && a) terraform state rm x", "hit", OP,
     "tf-state-write"),
    ("r10_4_runs", "bash", "x=$(a; echo c) y=$(d; e) git branch -D feature-x", "hit", BR, DEL),
    ("r10_4_runs", "bash", 'x=$(echo "it\'s"; b c) git branch -D feature-x', "hit", BR, DEL),
    # Item 5 (a NIT), not fixed: a `)` nothing was seen to open starts a command wherever
    # it stands, so a here-document's line that starts with `a)` reads as a `case` pattern
    # on a line of its own does. A known over-report, kept: telling the two apart (first
    # in its command, or under a `case` head) moved random texts toward clear in the
    # round's differential. Inside a double-quoted `$(cat <<'EOF' ...)` the body is quoted
    # and stays clear, as at c02b084a3.
    ("r10_5_clear", "bash", "git commit -m \"$(cat <<'EOF'\nfix: a) git branch -D feature-x"
     "\nEOF\n)\"", "clear", None, None),
    ("r10_5_over", "bash", "cat <<EOF\nfix: a) git branch -D feature-x\nEOF", "hit", BR, DEL),
    ("r10_5_over", "bash", "cat <<EOF\na) git branch -D feature-x\nEOF", "hit", BR, DEL),
    ("r10_5_case", "bash", "case x in\na) git branch -D feature-x;;\nesac", "hit", BR, DEL),
    ("r10_5_case", "bash", "case x in a) echo;; b) git branch -D feature-x;; esac", "hit", BR,
     DEL),
    ("r10_5_case", "bash", "case $x in *) git branch -D feature-x;; esac", "hit", BR, DEL),
)


@ON_BOTH
@pytest.mark.parametrize("row", D8_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(D8_ROWS)])
def test_review_10_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _d8_case(group):
    def case(mod):
        for row in D8_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_d8_{group}"
    return case


for _group in sorted({row[0] for row in D8_ROWS}):
    globals()[f"case_d8_{_group}"] = _d8_case(_group)


# Review 11 (fix round 9). Every text is DATA for the classifier; none is run. bash
# behaviour named here was measured on bash 5.3 with a harmless function in git's place.
D11 = "git branch -D feature-x"
W12 = "git worktree remove ../r35"
D9_ROWS = (
    # Finding 1 (BLOCK, a regression of round 8): a `(` that opens no command (`${x:-(}`,
    # `${x/(/y}`, `${a[(]}`, `${x#(}`) left a quiet mark that a `case` pattern's `)`
    # popped, so the pattern's command was not judged. Each runs it (bash 5.3), except
    # `${a[(]}`, an arithmetic error there (an over-report, a hit at c02b084a3 too).
    ("r11_1_param", "bash", f"echo ${{x:-(}}; case z in *) {D11};; esac", "hit", BR, DEL),
    ("r11_1_param", "bash", f"echo ${{x/(/y}}; case z in *) {D11};; esac", "hit", BR, DEL),
    ("r11_1_param", "bash", f"echo ${{a[(]}}; case z in *) {D11};; esac", "hit", BR, DEL),
    ("r11_1_param", "bash", "printf '%s' ${x#(}; case $y in a|b) git push origin :feature-x;; esac",
     "hit", BR, DEL),
    ("r11_1_param", "bash", f"export x=${{y:-(}}; case z in *) {D11};; esac", "hit", BR, DEL),
    ("r11_1_param", "bash", f"test ${{x/(/}}; case z in *) {D11};; esac", "hit", BR, DEL),
    ("r11_1_param", "bash", f"echo ${{x:-(}} && case z in *) {D11};; esac", "hit", BR, DEL),
    ("r11_1_param", "bash", f"echo ${{x:-(}}; (a; b) && case z in *) {D11};; esac", "hit", BR,
     DEL),
    ("r11_1_param", "bash", f"echo ${{x:-(}}\ncase z in\n*) {D11};;\nesac", "hit", BR, DEL),
    # the `case` word stands before the `${`, so only the first half of the fix reads them
    ("r11_1_param", "bash", f"case z in a) echo ${{x:-(}};; *) {D11};; esac", "hit", BR, DEL),
    ("r11_1_param", "bash", f"case z in a) printf %s ${{y#(}};; *) {D11};; esac", "hit", BR,
     DEL),
    # the `(` opens a command, so only the second half (the `case` word) reads them
    ("r11_1_case", "bash", f"echo $(a; case z in *) {D11};; esac)", "hit", BR, DEL),
    ("r11_1_case", "bash", f"echo $(a; case z in\n*) {D11};;\nesac)", "hit", BR, DEL),
    ("r11_1_case", "bash", f"cat <<EOF\necho (see\nEOF\ncase z in *) {D11};; esac", "hit", BR,
     DEL),
    ("r11_1_case", "bash", f"echo $(x; echo $(a; case z in a) :;; b) {D11};; esac))", "hit",
     BR, DEL),
    # item 4 is unchanged where no `case` stands: the `${` opens no command
    ("r11_1_clear", "bash", f"echo ${{x:-(}}; echo $(a; b) {D11}", "clear", None, None),
    ("r11_1_clear", "bash", "echo ${x:-(}; case z in *) git status;; esac", "clear", None,
     None),
    # Finding 2 (FIX, a regression of round 8): a quote left open after a quiet start (or
    # quote readings that disagree at its `)`) is could-not-tell, as at c02b084a3 (bash
    # rejects both texts: an unexpected end of file).
    ("r11_2_cnt", "bash", f"echo $(a; b) \"x' ) {D11}", "cnt", BR, "git-repo-unseen"),
    ("r11_2_cnt", "bash", f"echo $(a; b) 'x\" ) {D11}", "cnt", BR, "git-repo-unseen"),
    # Owner decision 2026-12-02, "Approve as item-4": these 13 read as item 4's texts do.
    # Measured on bash 5.3 with a harmless function in git's place: none runs it (`local`
    # inside a function too). `x=$(a; y=$(c; b) git push origin q)z :feature-x` runs `git
    # push origin q`, which deletes nothing; `:feature-x` is a command of its own there.
    ("r11_3_clear", "bash", f"declare -x y=$(a; b) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"local x=$(a; b) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"echo $(a\nb) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"x=$(a; b) echo $(c; d) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"echo $(a; x=$(b; c) d) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"echo $(a; (b; c)) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"echo $( (a; b) ) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"echo $(a #(\n b) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"echo $(echo \"it's\"; b c) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", f"echo $(a 'x;y'; b) {D11}", "clear", None, None),
    ("r11_3_clear", "bash", "x=$(a; y=$(c; b) git push origin q)z :feature-x", "clear", None,
     None),
    ("r11_3_cnt", "bash", f"echo $(a; b \"x;y\") {D11}", "cnt", BR, "git-repo-unseen"),
    ("r11_3_cnt", "bash", f"echo $(a; b) {D11} > $(c; d) e", "cnt", BR, "git-repo-unseen"),
    # Review 12 (a regression of round 9): a mark that says its command runs the words
    # after its substitution is kept by a `(` that opens no command and by a `case` word;
    # only a quiet mark is dropped. bash 5.3 runs the command in each (measured).
    ("r12_case", "bash", f"x=$(a; case z in esac; b)y {D11}", "hit", BR, DEL),
    ("r12_case", "bash", f"x=$(grep case f; c)y {D11}", "hit", BR, DEL),
    ("r12_case", "bash", f"GIT_DIR=$(case $m in (a) echo /o;; esac; pwd)/.git {D11}", "hit", BR,
     DEL),
    ("r12_param", "bash", f"x=`(a; b)`y {D11}", "hit", BR, DEL),
    ("r12_param", "bash", f"x=(a\nb)y {D11}", "hit", BR, DEL),
    # Owner decision 2026-12-02: review 12's `gen12` seed 123 text (could-not-tell at
    # 60cef76ff, clear since round 9) and its measured neighbours are an allowed move toward
    # clear. bash 5.3 runs the command in none of them (measured with a harmless function:
    # each is a syntax error, an unknown ` case` command, or the line sits in a here-document
    # that is never closed). Pinned at their current verdicts; the reading goes to R-34f.
    ("r12_s123_clear", "bash", "cat <<EOF\n ;( printf $(a; f() \\ case z in *) eval { " + W12,
     "clear", None, None),
    ("r12_s123_clear", "bash", " ;( printf $(a; f() \\ case z in *) eval { " + W12, "clear",
     None, None),
    ("r12_s123_clear", "bash", "printf $(a; f() \\ case z in *) eval { " + W12, "clear", None,
     None),
    ("r12_s123_clear", "bash", "printf $(a; f() \\ case z in *) eval " + W12, "clear", None,
     None),
    ("r12_s123_clear", "bash", "printf $(a; f() case z in *) eval { " + W12, "clear", None,
     None),
    ("r12_s123_clear", "bash", "printf $(a; f()  case z in *) eval { " + W12, "clear", None,
     None),
    ("r12_s123_clear", "bash", "cat <<EOF\nprintf $(a; b) " + W12, "clear", None, None),
    ("r12_s123_hit", "bash", "printf $(a; f() \\ case z in *) " + W12, "hit", WT, WDEL),
    ("r12_s123_hit", "bash", "printf $(a; f() case z in *) " + W12, "hit", WT, WDEL),
    ("r12_s123_hit", "bash", "echo $(a; f() case z in *) " + W12, "hit", WT, WDEL),
    ("r12_s123_hit", "bash", "cat <<EOF\nx=$(a; b)y " + W12, "hit", WT, WDEL),
    ("r12_s123_cnt", "bash", "printf $(a; f() \\ x z in *) eval { " + W12, "cnt", WT,
     "git-repo-unseen"),
    ("r12_s123_cnt", "bash", "printf $(a; \\ case z in *) eval { " + W12, "cnt", WT,
     "git-repo-unseen"),
)


@ON_BOTH
@pytest.mark.parametrize("row", D9_ROWS, ids=[f"{n}-{row[0]}" for n, row in enumerate(D9_ROWS)])
def test_review_11_row(paths, row):
    _r5(crew_oneway, row, ctx_of("OWN", paths))


def _d9_case(group):
    def case(mod):
        for row in D9_ROWS:
            if row[0] == group:
                _r5(mod, row, own())
    case.__name__ = f"case_d9_{group}"
    return case


for _group in sorted({row[0] for row in D9_ROWS}):
    globals()[f"case_d9_{_group}"] = _d9_case(_group)


def case_d9_r11_2_disagree(mod):
    """Review 11, finding 2: where the two quote readings disagree at a `)` (here after
    `x\\"`), the start it forces is not quiet. Read on the segment: the texts that reach
    this branch are could-not-tell through their other readings too, so no verdict shows
    it (a fuzz of 40,000 texts found none)."""
    segments = mod._raw_segments(f"echo $(a; x\\\" b) {D11} \\\"", "bash")  # pylint: disable=protected-access
    assert [s["starts"] for s in segments] == [[], [2]], segments
    assert [s["quiet"] for s in segments] == [[], []], segments


def case_long_review_9_readings_are_linear(mod):
    """Review 9: the commands a bash segment starts after its head (B1) and the pipelines
    PowerShell brackets open (F2) are each judged once, over their own words only."""
    assert_clear(mod, "echo " + "b) " * 3 + "git status $y", ctx=own())
    assert_grows_linearly(lambda size: run(mod, "echo " + "b) " * size + "git status $y",
                                           "bash", own()))
    # Review 10, items 1, 2 and 4: the marks of the `(` left open are carried once.
    assert_grows_linearly(lambda size: run(mod, "x=$(a; b)y " * size + "git status $y",
                                           "bash", own()))
    assert_grows_linearly(lambda size: run(mod, "echo $(a; b) " * size + "git status $y",
                                           "bash", own()))
    assert_grows_linearly(lambda size: run(mod, "Write-Output " + "-x:(Get-X a) " * size,
                                           "powershell", own()))
    assert_grows_linearly(lambda size: run(mod, "Write-Output " + "$(Get-X a) " * size,
                                           "powershell", own()))


def case_cnt_many_words_in_a_substituted_find(mod):
    """Review 8: inside a substitution a head's later words are read at most `NAME_WALK`
    of them; past that any later word that may expand counts (`_later_unseen`'s cut)."""
    def make(n):
        return "echo $(find . " + "-o " * n + "-print $y)"
    assert_clear(mod, make(mod.NAME_WALK - 8), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_cnt_many_words_before_docker_run(mod):
    """Review 8: docker's words are looked through for `run` or `exec` at most `NAME_WALK`
    of them; past that any later word that may expand counts (`_later_reading`'s `end`)."""
    def make(n):
        return "docker " + "-q " * n + "$y"
    assert_clear(mod, make(mod.NAME_WALK - 3), ctx=own())
    assert_cnt(mod, make(mod.NAME_WALK + 1), NAME_UNSEEN, op=None, ctx=own())


def case_cnt_many_powershell_assignments(mod):
    """Review 8, R8-2: a chain of PowerShell assignments is stepped over at most
    `NAME_WALK` of them; past that it is could-not-tell. (No sabotage row: review 6's cap
    on the same chain answers first, so review 8's two caps cannot be told apart from it.)"""
    def make(n):
        return "$a = " * n + "Get-Thing x"
    assert_clear(mod, make(3), "powershell", own())
    assert_clear(mod, make(mod.NAME_WALK - 2), "powershell", own())
    assert_cnt(mod, make(mod.NAME_WALK + 2), NAME_UNSEEN, "powershell", None, own())


def case_long_powershell_dot_calls_are_linear(mod):
    """Review 8, R8-7: the command each block-start `.` calls is judged once, over its own
    words only, so many of them in one segment cost time linear in its length."""
    def make(n):
        return "try { . x a } " * n
    assert_clear(mod, make(3), "powershell", own())
    assert_grows_linearly(lambda size: run(mod, make(size), "powershell", own()))


def case_long_review_8_walks_are_linear(mod):
    """Review 8: a run of path-spelled prefixes (R8-3), a chain of PowerShell assignments
    (R8-2) and many `.` calls inside sub-expressions (R8-7) are each read once."""
    assert_clear(mod, "/usr/bin/env " * 3 + "git status", ctx=own())
    assert_grows_linearly(lambda size: run(mod, "/usr/bin/env " * size + "git status $x",
                                           "bash", own()))
    assert_grows_linearly(lambda size: run(mod, "$a = " * size + "Get-Thing $y",
                                           "powershell", own()))
    assert_grows_linearly(lambda size: run(mod, "Write-Output $(. x a) " * size,
                                           "powershell", own()))


MUTATIONS = (
    ("1 rm added to the state read set",
     'STATE_READ = frozenset(("list", "show", "pull", "identities"))',
     'STATE_READ = frozenset(("list", "show", "pull", "identities", "rm"))',
     ("case_block_state_rm",)),
    ("2 import and taint dropped", '    "import": "tf-import", "taint": "tf-taint",\n', "",
     ("case_block_import", "case_block_taint")),
    ("3 the terragrunt run unwrap skipped",
     "    end, alternates = skip_options(scan.words, at + 1, scan)\n",
     "    end, alternates = at, []\n", ("case_block_run_unwrap",)),
    ("4 state show treated as a write",
     'STATE_READ = frozenset(("list", "show", "pull", "identities"))',
     'STATE_READ = frozenset(("list", "pull", "identities"))', ("case_allow_state_show",)),
    ("5 the -help check dropped",
     "    if scan.help_from[at + 1]:\n        return _CLEAR\n", "",
     ("case_allow_help",)),
    # Re-anchored by R-34c: the context is read where `del context` stood.
    ("11 a missing context is could-not-tell",
     "    ctx = _read_context(context)\n",
     "    if not isinstance(context, dict):\n"
     '        return _result([_finding(COULD_NOT_TELL, "no-context", TF_STATE)])\n'
     "    ctx = _read_context(context)\n",
     ("case_allow_with_no_context",)),
    ("12 could-not-tell collapses to clear",
     "    if COULD_NOT_TELL in verdicts:\n        return COULD_NOT_TELL",
     "    if COULD_NOT_TELL in verdicts:\n        return CLEAR", ("case_cnt_state_sub",)),
    ("18 the redirect targets put in the finding",
     '        where = {"pass": "raw", "command": number}\n',
     '        where = {"pass": "raw", "command": number, "targets": segment["targets"]}\n',
     ("case_no_target_in_output",)),
    ("19 raw pass skipped",
     "    if commands is None:\n        return _raw_findings(command, shell, ctx)",
     "    if commands is None:\n        return []", ("case_block_raw_chain",)),
    ("29 only assignments, env and sudo stripped",
     'HEAD_PREFIXES = frozenset(("env", "sudo", "command", "time", "then", "do", "else", "!",\n'
     '                           "if", "elif", "while", "until", "exec"))',
     'HEAD_PREFIXES = frozenset(("env", "sudo"))', ("case_block_prefix_then", "case_block_prefix_do",
                                                  "case_block_prefix_bang",
                                                  "case_block_prefix_command")),
    ("R1 cut at separators before protecting redirections",
     "    parts = _SEPARATORS_RE.split(_protect(text, shell))\n",
     "    parts = list(map(_protect, _SEPARATORS_RE.split(text)))\n",
     ("case_allow_fd_copy", "case_reader_clobber", "case_reader_amp")),
    ("R2 skip_options without alternates", "    return end, alternates\n",
     "    return end, []\n",
     ("case_block_unknown_option_state", "case_skip_rows_with_alternates",
      "case_block_swallowed_exec_dashdash", "case_block_swallowed_exec_bare",
      "case_block_log_disable_exec")),
    ("R3 exec dropped from the swallowable unwraps",
     'SWALLOWABLE_UNWRAPS = frozenset(("exec",))', "SWALLOWABLE_UNWRAPS = frozenset()",
     ("case_block_swallowed_exec_dashdash", "case_block_swallowed_exec_bare",
      "case_exec_skip_row", "case_ambiguous_literal")),
    ("R4 an alternate judged through the table only",
     "        readings[at] = _reading(scan, head, at)\n",
     "        readings[at] = _table(scan, at)\n",
     ("case_block_swallowed_exec_dashdash", "case_block_swallowed_exec_bare")),
    ("R5 the no-dash-dash check after exec dropped",
     "        if end > at + 1 and scan.dashdash[at + 1] == scan.dashdash[end]:",
     "        if False:",
     ("case_cnt_exec_options_no_dashdash", "case_cnt_swallowed_exec_options")),
    ("R6 a tie keeps the last reading",
     "        if _RANK[reading[0]] > _RANK[kept[0]]:",
     "        if _RANK[reading[0]] >= _RANK[kept[0]]:", ("case_tie_keeps_earlier",)),
    ("R7 the exec chain judged by plain recursion",
     "            scan.memo[later] = _judge_from(scan, later)\n",
     "            pass\n", ("case_long_exec_chain",)),
    ("R8 any digits before an operator taken as its fd",
     '_FD = r"(?:(?<![^\\s;&|(){}])[0-9]+)?"', '_FD = r"[0-9]*"', ("case_block_glued_digit",)),
    ("R9 marker characters in the command left in place",
     "    text = text.translate(_UNMARK)\n", "", ("case_block_marker_in_command",)),
    ("R10 a dangling segment reports both findings",
     '        if segment["dangling"] and verdict != HIT:\n',
     '        if segment["dangling"]:\n'
     '            out.append(_finding(COULD_NOT_TELL, "redirect-target-unseen", TF_STATE,\n'
     "                                word=None, **where))\n"
     "        if False:\n",
     ("case_one_finding_with_dangling",)),
    ("R11 powershell's `*` stream not taken as an fd",
     '_PS_FD = r"(?:(?<![^\\s;&|(){}])(?:[0-9]+|\\*))?"', "_PS_FD = _FD",
     ("case_block_ps_all_streams",)),
    ("R12 bash reads `*` as a stream too",
     '_REDIRECT_RE = {"bash": _redirect_re(_FD), "powershell": _redirect_re(_PS_FD)}',
     '_REDIRECT_RE = {"bash": _redirect_re(_PS_FD), "powershell": _redirect_re(_PS_FD)}',
     ("case_bash_star_is_a_word",)),
    ("R13 the exec chain re-walks the options from every exec (quadratic)",
     "        end = scan.end[at + 1]\n",
     "        end = crew_guards.tf_skip_options(scan.words, at + 1)\n",
     ("case_long_swallowed_exec_chain_is_linear",)),
    ("R14 an fd copy takes the digit prefix of a longer word",
     'r"[<>]&(?:[0-9]+|-)" + _WORD_END + "|"', 'r"[<>]&(?:[0-9]+|-)|"',
     ("case_block_fd_copy_glued_to_a_word",)),
    ("R15 a `>&` glued to its word takes no target",
     '"|" + fd + _GLUED + r"|&>>?|"', 'r"|&>>?|"', ("case_block_fd_copy_glued_to_a_word",)),
    ("R16 an unreadable word after an unknown option is not an alternate",
     "    return args[j + 1] in AMBIGUOUS_SUBS or _unseen(args[j + 1])\n",
     "    return args[j + 1] in AMBIGUOUS_SUBS\n", ("case_cnt_swallowed_unseen_sub",)),
    ("R17 a quoted empty word dropped before the redirections are lifted",
     "    return not token.strip(_STRIP) and not any(quote in token for quote in _QUOTES)\n",
     "    return not token.strip(_STRIP)\n", ("case_block_empty_here_string",)),
    ("R18 a quoted target ends at its first token",
     "        if quote is None and not skip and not glued:\n            break\n",
     "        break\n",
     ("case_block_quoted_here_string_with_a_space", "case_cnt_unclosed_quoted_target")),
    ("R19 a comment's words are read as arguments",
     "                comment = not hashed\n                break\n",
     "                comment = False\n",
     ("case_block_help_in_a_comment", "case_block_help_in_a_comment_powershell")),
    ("R20 a comment taken as a redirection's target",
     "tokens[index].startswith(_MARK) or _comment(tokens[index]):",
     "tokens[index].startswith(_MARK):", ("case_cnt_comment_as_target",)),
    ("R21 a quoted `#` starts a comment",
     '    return token.lstrip("()").startswith("#")\n',
     '    return token.strip(_STRIP).startswith("#")\n', ("case_allow_quoted_hash_then_help",)),
    ("R22 an escaped quote closes the target",
     "        elif char == escape:\n            skip = True\n", "",
     ("case_block_escaped_quote_in_target", "case_allow_escaped_space_in_target")),
    ("R23 only a quote that opens the target is followed",
     "        quote, skip = _quotes(piece, quote, skip, escape)\n",
     "        quote, skip = _quotes(piece if quote or piece[:1] in _QUOTES else \"\", quote, skip,\n"
     "                              escape)\n",
     ("case_block_quote_opened_inside_target",)),
    ("R24 powershell targets read with the bash escape",
     "            parts[at], _ESCAPE[shell], (None, None) if commented else carried, unclear,\n",
     '            parts[at], "\\\\", (None, None) if commented else carried, unclear,\n',
     ("case_block_escaped_quote_in_target",)),
    ("R25 an operator inside a quoted target keeps the reader's padding",
     "        gaps.append(gap[after_mark:len(gap) - mark])\n", "        gaps.append(gap)\n",
     ("case_reader_operator_inside_quoted_target",)),
    ("R26 an operator inside a quoted target keeps the reader's marker",
     "            text, right = text[2:].translate(_SHOW), text[1] in \"23\"\n",
     "            right = text[1] in \"23\"\n",
     ("case_reader_operator_inside_quoted_target",)),
    # R-34b. The numbers are the parent spec's sabotage rows.
    ("6 every cp state word read as a write",
     "    if last is not None and (info.kind[last] or (\n"
     "            info.whole[last] and info.next_dashdash[head + 1] < last)):\n",
     "    last = info.first_state(head + 1)\n    if True:\n",
     ("case_allow_cp_source",)),
    ("7 the write-target (redirection) row dropped",
     '        readings += [_write_reading(op, target, held) for op, target in segment["targets"]]\n',
     "", ("case_block_redirect", "case_block_glued_redirect_attached", "case_block_glued_redirect_braces",
      "case_block_glued_redirect_fd")),
    ("8 any other head becomes clear",
     '    return (COULD_NOT_TELL, "tfstate-head-unseen", first)\n', "    return _CLEAR\n",
     ("case_cnt_other_head",)),
    ("9 the file-tool branch dropped",
     "    if isinstance(tool, str) and tool in FILE_TOOLS:\n        return _file_tool(payload)\n",
     "", ("case_block_write_tool",)),
    # Re-anchored by R-34c: the git head now reads deletes, then state words (C3).
    ("23 the whole git head clear on a state word",
     "    deleted, stated = _git_delete(info, start, head), _git_state(info, head)\n",
     "    deleted, stated = _git_delete(info, start, head), _CLEAR\n",
     ("case_block_git_rm", "case_block_git_rm_with_context")),
    ("24 every git subcommand could-not-tell",
     "    if sub in GIT_READ_SUBS:\n",
     '    return (COULD_NOT_TELL, "tfstate-git-unseen", git_first)\n    if sub in GIT_READ_SUBS:\n',
     ("case_allow_git_diff", "case_block_git_rm")),
    ("25 the head-keyed rows applied to a terraform head",
     "                            else _judge_tf(scan, found[1], found[0] + 1))\n",
     "                            else _first_worst([_judge_tf(scan, found[1], found[0] + 1),\n"
     "                                               _state_head(scan.state_words(), start)]))\n",
     ("case_allow_terraform_head_precedence_show", "case_allow_terraform_head_precedence_plan")),
    ("27 an operator lifted only with whitespace on both sides",
     '        return f" {_MARK}{glue}{match.group(0).translate(_HIDE)} "\n',
     "        return match.group(0) if glue else "
     'f" {_MARK}{glue}{match.group(0).translate(_HIDE)} "\n',
     ("case_block_glued_redirect_attached", "case_block_glued_redirect_braces",
      "case_block_glued_redirect_fd")),
    ("28a an fd copy kept as an operator",
     "        if _FD_COPY_RE.fullmatch(operator):\n            continue\n", "",
     ("case_allow_state_fd_copy",)),
    ("28b every lifted target read as a write, input operators included",
     '    if ">" not in operator:\n        return _CLEAR\n', "",
     ("case_allow_input_redirect", "case_allow_input_here_string")),
    ("35 the plain pass replaced by the raw pass",
     "    return _plain_pass(commands, ctx)\n", "    return _raw_pass(command, shell, ctx)\n",
     ("case_allow_plain_pass_quoted_operator_commit",
      "case_allow_plain_pass_quoted_operator_echo")),
    ("36 commit dropped from the git clear list",
     '    if sub == "commit":\n        return _CLEAR\n', "", ("case_allow_git_commit",)),
    ("39 only file_path read in a file-tool payload",
     '    found = [tool_input.get(key) for key in ("file_path", "notebook_path")] + (\n'
     '        [edit.get("file_path") for edit in edits if isinstance(edit, dict)]\n'
     "        if isinstance(edits, list) else [])\n",
     '    found = [tool_input.get("file_path")]\n',
     ("case_block_notebook_edit", "case_block_multiedit")),
    ("40 a file tool with no readable path is clear",
     "    if not paths:\n", "    if not paths:\n        return _result([])\n",
     ("case_cnt_write_tool_without_path",)),
    ("F1 target tokens joined with one space",
     "        piece = text if not parts else gaps[index] + text\n",
     '        piece = text if not parts else " " + text\n',
     ("case_reader_target_whitespace",)),
    ("B3 the expansion test run before the state-word test",
     "    if _state_path(target):\n        return (HIT, \"tfstate-redirect\", None)\n",
     '    if _unseen(target):\n        return (COULD_NOT_TELL, "tfstate-redirect-unseen", None)\n'
     "    if _state_path(target):\n        return (HIT, \"tfstate-redirect\", None)\n",
     ("case_block_redirect_state_before_expansion",)),
    ("B5 the in-place bundle read as -i only",
     '_INPLACE_RE = re.compile(r"^(?:-[A-Za-z]*i.*|--in-place(?:=.*)?)$", re.S)',
     '_INPLACE_RE = re.compile(r"^(?:-i.*|--in-place(?:=.*)?)$", re.S)',
     ("case_block_inplace",)),
    ("B2 an exec start with another head is clear",
     "        scan.memo[start] = (_state_head(scan.state_words(), start) if found is None\n",
     "        scan.memo[start] = (_CLEAR if found is None\n",
     ("case_block_exec_unwraps_a_state_head",)),
    ("B5 a read head's option value read as a positional",
     "        if info.positional_state(index + 1):\n",
     "        if True:\n", ("case_cnt_option_value",)),
    ("B3 a lifted input target not counted as held",
     "        held = any(_state_kind(word) for word in segment[\"words\"]) or any(\n"
     "            _state_path(target) for _op, target in segment[\"targets\"])\n",
     "        held = any(_state_kind(word) for word in segment[\"words\"])\n",
     ("case_cnt_input_target_held",)),
    ("B5 a word after -- read by its own spelling",
     "                or self.first_after_dashdash(after) < len(self.words))\n",
     "                or False)\n",
     ("case_allow_after_dashdash_cat", "case_allow_after_dashdash_git")),
    ("B5 an in-place option read after --",
     "        return self.next_inplace[after] < self.next_dashdash[after]\n",
     "        return self.next_inplace[after] < len(self.words)\n",
     ("case_cnt_sed_operand_after_dashdash",)),
    ("B3 a word's or target's quotes kept for the state-word test",
     '    joined = text.replace(\'"\', "").replace("\'", "")\n',
     "    joined = text\n",
     ("case_block_quoted_parts_target", "case_block_quoted_parts_word")),
    ("F1 a bracket-only token dropped from a target",
     "        gaps.append(gap[after_mark:len(gap) - mark])\n        tokens.append(token)\n",
     "        if not _bare(token):\n"
     "            gaps.append(gap[after_mark:len(gap) - mark])\n            tokens.append(token)\n",
     ("case_reader_target_keeps_brackets",)),
    # review round 2.
    ("B5 an option-shaped word after -- read as an option value",
     "        self.whole = [_state_path(word) for word in words]\n",
     '        self.whole = [_state_kind(word) == "word" for word in words]\n',
     ("case_block_cp_option_shaped_operand", "case_block_rm_option_shaped_operand",
      "case_block_git_rm_option_shaped_operand")),
    ("B3 escapes kept for the state-word test",
     '    return (text, joined, re.sub(r"[\\\\`](.)", r"\\1", joined, flags=re.S))\n',
     "    return (text, joined)\n",
     ("case_block_escaped_target", "case_block_escaped_target_powershell")),
    # F2, the allow-list comment reader.
    ("F2a the comment reader dropped", "    text = _drop_comments(text)\n", "",
     ("case_allow_comment_ends_the_line", "case_allow_comment_ends_the_line_powershell")),
    ("F2b the allow-list check removed",
     "        if char not in _COMMENT_SAFE:\n            break\n", "",
     ("case_block_hash_in_quotes", "case_block_hash_in_substitution",
      "case_block_ps_block_comment")),
    ("F2c a `#` inside a word starts a comment",
     '        if char == "#" and (index == 0 or text[index - 1] in _COMMENT_START):\n',
     '        if char == "#":\n',
     ("case_block_hash_inside_a_word",)),
    ("F2d a comment runs to the end of the command",
     "            end = end.start() if end else len(text)\n",
     "            end = len(text)\n",
     ("case_block_comment_stops_at_newline",)),
    ("F2e only a newline ends a comment",
     '_LINE_END_RE = re.compile(r"[\\n\\r\\x0b\\x0c\\x1c\\x1d\\x1e\\x85\\u2028\\u2029]")',
     '_LINE_END_RE = re.compile(r"\\n")',
     ("case_block_comment_stops_at_carriage_return",)),
    ("F2f class 1: escapes safe and a separator starts a comment",
     '                          " \\t\\n-_./:=,;&|")\n_COMMENT_START = " \\t\\n"\n',
     '                          " \\t\\n-_./:=,;&|\\\\`")\n_COMMENT_START = " \\t\\n;&|"\n',
     ("case_block_escaped_separator_bash", "case_block_escaped_separator_powershell")),
    ("F2g class 2: any whitespace Python knows is safe and starts a comment",
     '        if char == "#" and (index == 0 or text[index - 1] in _COMMENT_START):\n'
     "            end = _LINE_END_RE.search(text, index)\n"
     "            end = end.start() if end else len(text)\n"
     "            out.append(text[start:index])\n"
     "            start = index = end\n"
     "            continue\n"
     "        if char not in _COMMENT_SAFE:\n",
     '        if char == "#" and (index == 0 or text[index - 1] in _COMMENT_START\n'
     "                            or text[index - 1].isspace()):\n"
     "            end = _LINE_END_RE.search(text, index)\n"
     "            end = end.start() if end else len(text)\n"
     "            out.append(text[start:index])\n"
     "            start = index = end\n"
     "            continue\n"
     "        if char not in _COMMENT_SAFE and not char.isspace():\n",
     ("case_block_unit_separator_whitespace", "case_block_no_break_space")),
    ("F2h class 3: escapes and quotes safe",
     '                          " \\t\\n-_./:=,;&|")\n',
     '                          " \\t\\n-_./:=,;&|\\\\`\\"\'")\n',
     ("case_block_declined_hash_holding_a_quote", "case_block_hash_in_quotes")),
    # R-34c. The numbers are the parent spec's sabotage rows.
    ("10 the own list ignored (every target hits)",
     "    if name not in owned.branches:\n", "    if True:\n", ("case_allow_own_branch",)),
    ("11b an absent own list read as empty",
     "    if owned.branches is None:\n"
     '        return (COULD_NOT_TELL, "branch-owner-unseen", offset)\n',
     "    if owned.branches is None:\n        owned = _Owned((), None)\n",
     ("case_cnt_no_own_list",)),
    ("13 only the first target judged",
     "    for offset, name in named:\n", "    for offset, name in named[:1]:\n",
     ("case_block_own_and_other",)),
    ("14 -r deletes read as branch deletes",
     "    if remotes:\n        return None\n", "", ("case_allow_remote_delete",)),
    # Re-anchored by fix round 3: the delete options are read as git's two bits.
    ("15 exact --delete match only",
     '            deleting |= (hit(word, "-d") or hit(word, "--delete")) | 2 * hit(word, "-D")\n',
     '            deleting |= (hit(word, "-d") or word == "--delete") | 2 * hit(word, "-D")\n',
     ("case_block_delete_abbreviation",)),
    ("16 the :ref push form dropped",
     '        elif spec.startswith((":", "+:")):\n'
     '            targets.append((at, spec.partition(":")[2]))\n', "",
     ("case_block_push_colon_ref",)),
    ("17 worktree paths compared without resolving against eff",
     # Re-anchored by fix round 7: the path is resolved as one more `-C`.
     "    removed = _Place(eff.cwd, eff.dirs + (path,))\n", "    removed = _Place(path, ())\n",
     ("case_allow_remove_own_worktree_dot",)),
    # Re-anchored by fix round 3: the `-C` stack is joined once.
    ("20 -C ignored",
     "            tail.append(value)\n", "            pass\n",
     ("case_block_dash_c_worktree", "case_cnt_dash_c_own_branch_elsewhere")),
    ("21 the subcommand is the first word after git",
     "    sub_at = head + 1 + split\n",
     "    sub_at = head + 1 + split\n    sub = args[0]\n",
     ("case_block_dash_c_branch",)),
    ("22 --git-dir and --work-tree read as ordinary options",
     "    dirs = crew_gitallow.target_dirs(globals_)\n",
     "    dirs = crew_gitallow.target_dirs([word for word in globals_ if word.split(\"=\", 1)[0]\n"
     "                                      not in (\"--git-dir\", \"--work-tree\")])\n",
     ("case_cnt_git_dir",)),
    ("26 the push delete option accepted only after the remote",
     '            deleting = deleting or hit(cut, "-d") or hit(cut, "--delete")\n',
     "            deleting = deleting or (bool(positional) and (\n"
     '                hit(cut, "-d") or hit(cut, "--delete")))\n',
     ("case_block_push_delete_before_remote",)),
    ("32a/32b an own name clear wherever the command runs",
     "    if own_inside:\n", "    if True:\n",
     ("case_cnt_own_branch_other_cwd", "case_cnt_own_branch_no_cwd")),
    # Re-anchored by fix round 7: the own worktrees are a trie by component.
    ("33 inside by string prefix",
     "        node = node[0].get(part) if node is not None else None\n",
     "        node = next((child for key, child in node[0].items() if part.startswith(key)),\n"
     "                    None) if node is not None else None\n",
     ("case_cnt_own_branch_prefix_sibling",)),
    ("34 inside by equality",
     "        return place is not None and self.locate(place)[1]\n",
     "        return place is not None and self.exact(place)\n",
     ("case_allow_own_branch_below_worktree",)),
    ("C-tags refs/tags/ read as a branch",
     '        if target.startswith("refs/tags/") and not _expands(target):\n',
     "        if False:\n", ("case_allow_push_delete_tag",)),
    ("C-prune the --prune/--mirror row dropped",
     "        elif pruning:\n", "        elif False:\n", ("case_cnt_push_prune",
                                                         "case_cnt_push_mirror")),
    # fix round 6: --mirror alone, which the row above cannot tell from --prune.
    ("C-mirror --mirror not read as pruning",
     '            mirror = not _negates(word, "mirror") and (mirror or hit(word, "--mirror"))\n',
     "            mirror = False\n", ("case_cnt_push_mirror",)),
    ("C-ns the --namespace repo check dropped",
     '    if any(word.split("=", 1)[0] == "--namespace" for word in globals_):\n'
     "        return True\n", "", ("case_cnt_namespace",)),
    ("C-pct the % and ~ -C repo check dropped",
     '    return any(value.startswith("~") or any(mark in value for mark in _TARGET_UNSEEN)\n'
     "               for value in dirs)\n",
     "    return False\n", ("case_cnt_percent_dash_c",)),
    # Review 5: a glob among git's globals is now read in the raw pass too
    # (`_loose_global`), so `case_cnt_glob_dash_c` has two guards; both go together.
    ("C-pct-glob the glob -C repo check and the glob among the globals both dropped",
     ('    return any(value.startswith("~") or any(mark in value for mark in _TARGET_UNSEEN)\n'
      "               for value in dirs)\n",
      "        if not _loose(word, ctx, glob=ctx.raw, at=base + at):\n"),
     ("    return False\n", "        if not _loose(word, ctx, glob=False, at=base + at):\n"),
     ("case_cnt_glob_dash_c",)),
    # R-34c review round 1.
    ("C-o an attached -o value read as taking the next word",
     "        return cut + letter == word\n", "        return word.endswith(letter)\n",
     ("case_block_push_attached_o_value",)),
    ("C-tags-ns the unknown repository judged after the tag rule",
     "    if repo_unseen:\n"
     '        return (COULD_NOT_TELL, ("git-repo-unseen", BRANCH), where)\n'
     "    named = []\n", "    named = []\n", ("case_cnt_namespace_tag_delete",)),
    ("C-empty an empty worktree path resolved to the cwd",
     "    if (not path or any(", "    if (any(", ("case_cnt_worktree_empty_path",)),
    ("C-exec the shell builtin exec not a head prefix",
     '"if", "elif", "while", "until", "exec"))', '"if", "elif", "while", "until"))',
     ("case_block_exec_builtin",)),
    # R-34c fix round 1.
    ("C14 the git word window removed (quadratic)",
     "    rest = info.words[where:where + GIT_WINDOW]\n", "    rest = info.words[where:]\n",
     ("case_long_git_delete_chain_is_linear",)),
    # Re-anchored by fix round 2: one scanner reads the options, operands and -r.
    ("C-sort a branch option's value read as -r, a separator or an operand",
     '            taken = _git_takes_value(word, short, "u", _BRANCH_VALUE_OPTS, _BRANCH_LONG_FLAGS)\n',
     "            taken = False\n",
     ("case_block_branch_sort_value", "case_block_branch_sort_dashdash_value",
      "case_allow_branch_value_not_operand")),
    ("C-refs a git branch operand read as a ref",
     "        if not refs:\n            named.append((where + index, target))\n"
     "            continue\n", "",
     ("case_block_branch_refs_tags_operand", "case_block_branch_refs_heads_operand")),
    # Re-anchored by fix round 2: `_quoted_option` folded into the raw pass's
    # misread words, which also catch a dropped `""` and a split quoted path.
    # Fix round 5 also reads a misread worktree path itself as unseen
    # (C-raw-path), and review 4 round 2 marks the word inside a quoted space
    # (C-quote-span), so the split quoted path has several guards and is red
    # against none of C-quote, C-raw-path, C-quote-span or C-faithful alone
    # (the comment here said C-faithful still turned it red; the independent
    # review found it did not). C-misread-none below is its control.
    ("C-quote a word after the subcommand the raw pass may have misread trusted",
     "    if reading[0] != HIT and misread:\n",
     "    if False:\n",
     ("case_cnt_worktree_quoted_sub", "case_cnt_branch_quoted_option",
      "case_cnt_push_dropped_empty_value")),
    # fix round 6: a command read as no delete keeps only the misread words
    # that could make it one.
    ("C-quote-narrow a no-delete command's misread words all trusted",
     "               else _misread_could_delete(info.words, ctx.quoted, where, sub))\n",
     "               else False)\n",
     ("case_cnt_worktree_quoted_sub", "case_cnt_branch_quoted_option",
      "case_cnt_push_dropped_empty_value", "case_cnt_quoted_option_in_a_list")),
    ("C-quote-broad every misread word doubted in a no-delete command",
     "               else _misread_could_delete(info.words, ctx.quoted, where, sub))\n",
     "               else _quoted_in(ctx.quoted, where, where + GIT_WINDOW + 1))\n",
     ("case_allow_quoted_list_format",)),
    ("C-quote-shift a dropped empty word before a push refspec trusted",
     '    if sub == "push" and any(reading.startswith((":", "+")) for word in\n',
     '    if False and any(reading.startswith((":", "+")) for word in\n',
     ("case_cnt_push_dropped_empty_value",)),
    ("C-continuation a line continuation read only as written",
     "    pattern, joiner = _CONTINUATION[shell]\n", "    return _raw_pass(command, shell, ctx)\n",
     ("case_cnt_continued_assignment", "case_block_continued_delete",
      "case_block_continued_second_branch_delete")),
    ("C-matching the matching refspec read as a delete",
     '        elif spec in (":", "+:"):\n', '        elif False:\n',
     ("case_allow_push_matching_refspec",)),
    ("C-unc a UNC share root kept where the path was",
     '        unc = len(own) > 1 and own[0] in "/\\\\" and own[1] in "/\\\\"\n',
     "        unc = False\n", ("case_block_unc_share_root",)),
    ("C-update-ref -d not read as a delete",
     '            deleting = deleting or crew_gitallow._option_hit(cut, "-d")\n',
     "            pass\n", ("case_block_update_ref_delete",)),
    ("C-update-ref-heads a refs/heads/ ref not read as a branch",
     '        elif ref[1].startswith("refs/heads/"):\n', "        elif False:\n",
     ("case_block_update_ref_delete",)),
    ("C-update-ref-own refs/heads/ kept on an update-ref target",
     '        name = target[len("refs/heads/"):] if target.startswith("refs/heads/") else target\n',
     "        name = target\n", ("case_allow_update_ref_own",)),
    ("C-owned the own lists rescanned at every delete (quadratic)",
     "    return ctx.owned if ctx.owned is not None else _Owned(ctx.own_branches, ctx.own_worktrees,\n",
     "    return _Owned(ctx.own_branches, ctx.own_worktrees, ctx.cwd) if True else (\n",
     ("case_long_own_lists_are_linear",)),
    # R-34c fix round 2.
    ("C-raw-global a global the raw pass may have misread trusted",
     "    assigned = info.repo_assign[start] < head or _quoted_in(ctx.quoted, head + 1, sub_at)\n",
     "    assigned = info.repo_assign[start] < head\n",
     ("case_cnt_quoted_global",)),
    ("C-faithful every raw word read as the shell reads it",
     "    body = token.strip(\"()\")\n", "    return True\n",
     ("case_cnt_quoted_global", "case_cnt_branch_quoted_option")),
    ("C-empty-word a dropped quoted empty word not recorded",
     "            elif not _bare(token):\n                quoted.append(len(out))\n", "",
     ("case_cnt_push_dropped_empty_value",)),
    ("C5-dir GIT_DIR dropped from the repository variables",
     '_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE", "GIT_COMMON_DIR"))',
     '_REPO_VARS = frozenset(("GIT_WORK_TREE", "GIT_NAMESPACE", "GIT_COMMON_DIR"))',
     ("case_cnt_assign_git_dir",)),
    ("C5-wt GIT_WORK_TREE dropped from the repository variables",
     '_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE", "GIT_COMMON_DIR"))',
     '_REPO_VARS = frozenset(("GIT_DIR", "GIT_NAMESPACE", "GIT_COMMON_DIR"))',
     ("case_cnt_assign_git_work_tree",)),
    ("C5-ns GIT_NAMESPACE dropped from the repository variables",
     '_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE", "GIT_COMMON_DIR"))',
     '_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"))',
     ("case_cnt_assign_git_namespace",)),
    ("C5-common GIT_COMMON_DIR dropped from the repository variables (fix round 6)",
     '_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE", "GIT_COMMON_DIR"))',
     '_REPO_VARS = frozenset(("GIT_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE"))',
     ("case_cnt_assign_git_common_dir",)),
    ("C14b a shared git head read again at every start (quadratic)",
     "    if key not in info.git_memo:\n", "    if True:\n",
     ("case_long_git_shared_head_is_linear",)),
    # R-34c fix round 3.
    ("C-bracket a bracket inside quotes read as syntax",
     "            and token.strip(_STRIP) == body[1:-1])\n", ")\n", ("case_cnt_quoted_bracket",)),
    ("C-brace a brace the shell keeps read as syntax",
     "        return body == token.strip(_STRIP)\n", "        return True\n",
     ("case_cnt_kept_brace",)),
    ("C-exec-dashdash the -- after exec read as the head",
     '_DASHDASH_PREFIXES = frozenset(("exec", "command", "env", "sudo"))',
     "_DASHDASH_PREFIXES = frozenset()", ("case_block_exec_dashdash",)),
    ("C-no-delete --no-delete ignored",
     "            deleting &= 2\n", "            pass\n", ("case_allow_branch_no_delete",)),
    ("C-no-delete-D --no-delete clears -D too",
     "            deleting &= 2\n", "            deleting = 0\n",
     ("case_block_no_delete_keeps_force_delete",)),
    ("C-no-delete-value an option's value read as --no-delete",
     "        if at not in values and _no_delete(word):\n", "        if _no_delete(word):\n",
     ("case_block_no_delete_as_a_value",)),
    ("C14c each -C re-normalises the growing path (quadratic)",
     "    return _PATH.normpath(_PATH.join(drive + base, _PATH.sep.join(tail)) if tail\n"
     "                          else drive + base)\n",
     "    base = drive + base\n"
     "    for value in tail:\n        base = _PATH.normpath(_PATH.join(base, value))\n"
     "    return base\n", ("case_long_stacked_dash_c_is_linear",)),
    # R-34c fix round 4.
    ("C14d a -C that may reset the path re-copies it (quadratic)",
     "            tail.append(rest[len(anchor) + 1:])\n",
     "            base, tail = _PATH.join(base, _PATH.sep.join(tail + [rest[len(anchor) + 1:]])), []\n",
     ("case_long_stacked_colon_dash_c_is_linear",)),
    ("C-raw-head a prefix or assignment the raw pass may have misread read as written",
     "                    heads[i] = _head_reading(words[i])\n", "                    pass\n",
     ("case_block_quoted_prefix",)),
    ("C5-first a misread word after the subcommand named before the unseen repository",
     "        if repo_unseen:\n"
     '            return (COULD_NOT_TELL, ("git-repo-unseen", DELETE_SUBS[sub]), where)\n'
     "        rule = ", "        rule = ", ("case_cnt_repo_unseen_before_misread_target",)),
    # R-34c fix round 5.
    ("C-raw-sub a misread global trusted when the subcommand read is no delete",
     "        if _quoted_in(ctx.quoted, head + 1, sub_at + 1):\n"
     '            return (COULD_NOT_TELL, "git-sub-unseen", sub_at)\n', "",
     ("case_cnt_misread_global_moves_the_subcommand",)),
    ("C-raw-target a branch target the raw pass may have misread read as a hit",
     "        if not name or _quoted_in(ctx.quoted, offset, offset + 1):\n",
     "        if not name:\n", ("case_cnt_misread_branch_target",)),
    ("C-raw-path a worktree path the raw pass may have misread read as a hit",
     "            or _quoted_in(ctx.quoted, at, at + 1)):\n", "            ):\n",
     ("case_cnt_misread_worktree_path",)),
    # R-34c fix round 7.
    ("C-continuation-tie only the worse continuation reading kept",
     "    out = list(found)\n",
     "    return joined if _RANK[_overall(joined)] > _RANK[_overall(found)] else found\n",
     ("case_block_continued_branch_behind_hit", "case_block_continued_second_branch_delete")),
    ("C-tags-expand an expanded refs/tags/ target skipped as a tag",
     '        if target.startswith("refs/tags/") and not _expands(target):\n',
     '        if target.startswith("refs/tags/"):\n',
     ("case_cnt_push_delete_literal_percent_tag",)),
    ("C-update-ref-glob a globbed update-ref target read",
     "        elif ref is None or _expands(ref[1]):",
     "        elif ref is None:", ("case_cnt_update_ref_glob_tag",)),
    ("C-selector an expanded word in a no-delete command trusted",
     '    if not deleting and sub != "worktree":\n', "    if False:\n",
     ("case_cnt_branch_expanded_flags", "case_cnt_branch_globbed_option")),
    ("C-selector-plain a plain-pass literal read as an expansion",
     "        if (raw and _unseen(word)) or", "        if _unseen(word) or",
     ("case_allow_branch_format_literal_percent",)),
    ("C-worktree-glob a globbed worktree subcommand read",
     "    if _expands(rest[0]) or", "    if _unseen(rest[0]) or", ("case_cnt_worktree_globbed_sub",)),
    ("C-root POSIX's // read as /",
     "    lead = rest[:len(rest) - len(body)]\n", "    lead = rest[:1]\n",
     ("case_cnt_double_slash_root_not_slash",)),
    ("C-base the cwd copied at every delete (quadratic)",
     "        if not moved and mine:\n", "        if False:\n",
     ("case_long_distinct_dash_c_over_long_cwd_is_linear",
      "case_long_same_delete_over_long_cwd_is_linear")),
    # R-34c review 4.
    # Review 5, (b): an own branch placed by a relative cwd is could-not-tell whatever
    # the walk finds, so these two rules change no verdict alone (REDUNDANT behind the
    # root test); each row removes the root test with its rule, which alone leaves the
    # case green (row R5-F5 uses another case).
    ("C-climb-walk a `..` kept inside the worktree ended before it (with the root test)",
     ('        if part == "..":\n            hit = False\n',
      "    own_inside = owned.inside(eff) and owned.rooted(eff) and not owned.climbs(eff)\n"),
     ("", "    own_inside = owned.inside(eff) and not owned.climbs(eff)\n"),
     ("case_cnt_relative_cwd_climbs_out_of_own",)),
    ("C-climb-cwd the cwd's walk reused past its own leading `..` (with the root test)",
     ("(anchor or up - 1 <= depth - climbs)",
      "    own_inside = owned.inside(eff) and owned.rooted(eff) and not owned.climbs(eff)\n"),
     ("(anchor or up - 1 <= depth)",
      "    own_inside = owned.inside(eff) and not owned.climbs(eff)\n"),
     ("case_cnt_relative_cwd_climbs_out_of_own",)),
    ("C-continuation-key a joined finding matched without its segment",
     '                keys.append((verdict, rule, operation, tuple(segment["words"])))\n',
     "                keys.append((verdict, rule, operation))\n",
     ("case_block_continued_delete_named_by_its_segment",)),
    ("C-push-no-delete push's --no-delete ignored",
     "                deleting = False  # the last of", "                pass  # the last of",
     ("case_allow_push_no_delete_cancels",)),
    ("C-selector-glob a glob that may expand to a delete option trusted",
     "(word.startswith(lead) and any(", "(False and any(",
     ("case_cnt_branch_globbed_option",)),
    ("C-selector-lead a glob led by a name read as an option",
     "(word.startswith(lead) and any(", "(any(",
     ("case_allow_branch_glob_led_by_a_name",)),
    ("C-quote-span a word inside a quoted space trusted",
     "                if (fresh and any(spans)) or not _faithful(token, escape):\n",
     "                if not _faithful(token, escape):\n",
     ("case_cnt_word_inside_a_quoted_space",)),
    # C-push-expanded (an expanded refspec beside a delete trusted) stood here.
    # Since the independent review's fixes any word of a delete that may
    # expand is unread (C-loose-rest), so that row's guard is one of two and
    # red against neither alone; C-dollar below turns its case red through
    # the `$` both read.
    ("C-selector-sep a `--` taken as a value read as the end of the options",
     "        if index == sep:\n", '        if word == "--" and sub != "push":\n',
     ("case_cnt_branch_expansion_after_a_value_dashdash",)),
    ("C-continuation-count equal segments matched as one",
     "        if seen[key]:\n            seen[key] -= 1\n", "        if seen[key]:\n            pass\n",
     ("case_block_continued_equal_branch_deletes",)),
    ("C-no-prune --no-prune ignored",
     '            prune = not _negates(word, "prune") and (prune or hit(word, "--prune"))\n',
     '            prune = prune or hit(word, "--prune")\n', ("case_allow_push_prune_cancelled",)),
    ("C-no-mirror --no-mirror ignored",
     '            mirror = not _negates(word, "mirror") and (mirror or hit(word, "--mirror"))\n',
     '            mirror = mirror or hit(word, "--mirror")\n', ("case_allow_push_prune_cancelled",)),
    # R-34c independent review (BLOCK) and L-0949. Controls the review found missing first.
    ("C-dollar `$` not read as an expansion",
     '_UNSEEN = ("$", "`", "%")', '_UNSEEN = ("`", "%")',
     ("case_cnt_push_expanded_refspec", "case_cnt_branch_expanded_flags",
      "case_cnt_push_expanded_refspec_beside_own_delete")),
    ("C-misread-none no raw word recorded as misread",
     "                if (fresh and any(spans)) or not _faithful(token, escape):\n"
     "                    quoted.append(len(out) - 1)\n",
     "                if False:\n                    pass\n",
     ("case_cnt_worktree_split_quoted_path", "case_cnt_quoted_env_assignment")),
    ("C-sub-unseen an unreadable subcommand clear",
     "    if sub is crew_gitallow.UNSEEN:\n"
     '        return (COULD_NOT_TELL, "git-sub-unseen", sub_at)\n    if sub not in ',
     "    if sub is crew_gitallow.UNSEEN:\n        return _CLEAR\n    if sub not in ",
     ("case_cnt_quoted_subcommand",)),
    # `case_cnt_update_ref_glob` and `case_cnt_update_ref_glob_class` (a
    # globbed ref outside refs/heads/) have three guards each (the glob in
    # the ref, the ref being outside refs/heads/ and refs/tags/, and the glob
    # beside a delete), so no single mutation turns either red; the
    # multi-edit row `R5-C-update-ref-glob` below removes all three together.
    # Review 5, N3: C-glob's mutant turns its case red by making the result a
    # HIT, not a false clear (a ref under refs/heads/ is then compared as a
    # name). It shows that glob reading matters, not that it prevents a clear.
    ("C-glob no glob character read as an expansion",
     '_GLOB = ("*", "?", "[")', "_GLOB = ()", ("case_cnt_update_ref_glob_heads",)),
    ("C-unc-path a UNC share root given as the path kept where the cwd was",
     '        unc = len(own) > 1 and own[0] in "/\\\\" and own[1] in "/\\\\"\n',
     "        unc = False\n", ("case_block_unc_share_root_as_the_path",)),
    # The fixes.
    ("C-cut a segment cut inside a quote trusted",
     '            "cut": forced or (holds_quote and (hashed or any(spans))),\n',
     '            "cut": forced,\n',
     ("case_cnt_quoted_separator_cuts_a_delete", "case_cnt_quoted_separator_cuts_the_globals",
      "case_cnt_quoted_hash_ends_the_words")),
    ("C-cut-inside a piece wholly inside a quote marked cut",
     '            "cut": forced or (holds_quote and (hashed or any(spans))),\n',
     '            "cut": forced or hashed or any(spans),\n',
     ("case_allow_quoted_cut_beside_a_read",)),
    ("C-cut-globals git's globals cut inside a quote clear",
     "        unread = ctx.cut or loose\n", "        unread = loose\n",
     ("case_cnt_quoted_separator_cuts_the_globals",)),
    ("C-hash a `#` inside a quote read as a comment",
     "                hashed = any(spans) or forced\n", "                hashed = forced\n",
     ("case_cnt_quoted_hash_ends_the_words",)),
    ("C-opened a segment that starts inside a quote trusts its head",
     '"opened": substituted or (holds_quote and any(carried)),', '"opened": substituted,',
     ("case_cnt_quoted_cut_before_the_head", "case_r5_f6_opened")),
    ("C-comment-quote a quote in comment text carried on",
     "        commented = commented or comment\n", "        pass\n",
     ("case_allow_quote_in_a_comment_carried_nowhere",)),
    ("C-doubt the head trusted behind a misread word",
     "        readings.append(info.doubted_git(start))\n",
     "        pass\n", ("case_cnt_quoted_cut_before_the_head",)),
    ("C-doubt-repo a doubted git judged in the caller's repository",
     "    repo_unseen = _repo_unseen(globals_, dirs, assigned) or doubt\n",
     "    repo_unseen = _repo_unseen(globals_, dirs, assigned)\n",
     ("case_cnt_quoted_cut_before_the_head",)),
    ("C-escape-span an escaped quote ends the quoted span",
     "    return _quote_span(token, spans[0]), _quotes(token, spans[1], False, escape)[0]\n",
     "    return _quote_span(token, spans[0]), None\n",
     ("case_cnt_escaped_quote_inside_a_quoted_value",)),
    ("C-alias an alias defined on the command line trusted",
     "        if loose or _alias_global(globals_, ctx.raw) or info.config_assign[start] < head:\n",
     "        if loose or info.config_assign[start] < head:\n", ("case_cnt_inline_alias",)),
    ("C-alias-case the alias section matched by case",
     '_ALIAS_RE = re.compile(r"alias\\.", re.I)', '_ALIAS_RE = re.compile(r"alias\\.")',
     ("case_cnt_inline_alias",)),
    ("C-alias-any every -c value read as an alias",
     '_ALIAS_RE = re.compile(r"alias\\.", re.I)', '_ALIAS_RE = re.compile(r"", re.I)',
     ("case_allow_config_value_naming_no_alias",)),
    ("C-loose-rest an expansion beside a delete trusted",
     "        loose_at = _loose_word(rest, ctx, where) if deleting else None\n",
     "        loose_at = None\n", ("case_cnt_expansion_in_a_delete",)),
    ("C-loose-all every delete read as holding an expansion",
     "        loose_at = _loose_word(rest, ctx, where) if deleting else None\n",
     "        loose_at = 0 if deleting else None\n", ("case_allow_delete_without_an_expansion",)),
    ("C-loose-global an expanding global trusted",
     "    loose = _loose_global(globals_, head + 1, ctx)\n", "    loose = False\n",
     ("case_cnt_expansion_in_the_globals",)),
    ("C-solid a quoted value among the globals doubted",
     "                and _quoted_in(ctx.solid, base + at, base + at + 1)):\n",
     "                and False):\n", ("case_allow_quoted_expansion_as_a_global_value",)),
    ("C-splat a PowerShell splat read as a literal",
     '    return splat and len(word) > 1 and word.startswith("@")\n', "    return False\n",
     ("case_cnt_powershell_splat",)),
    ("C-splat-shell a leading @ read as a splat in bash",
     '    ctx = ctx._replace(splat=shell == "powershell")\n',
     "    ctx = ctx._replace(splat=True)\n", ("case_allow_at_word_outside_powershell",)),
    ("C-rooted a relative path equal to an own worktree trusted",
     "        if not owned.rooted(removed) or owned.climbs(removed):\n",
     "        if owned.climbs(removed):\n",
     ("case_cnt_worktree_remove_relative_place",)),
    ("C-rooted-none no path read as rooted",
     '        return base[:1] in seps and (bool(drive) or _PATH.sep == "/")\n',
     "        return False\n", ("case_cnt_worktree_remove_relative_place",
                                  "case_allow_remove_own_worktree_dot")),
    ("C-update-ref-other a ref outside refs/heads/ and refs/tags/ clear",
     '            reading = (COULD_NOT_TELL, "branch-target-unseen", where + ref[0])\n',
     "            reading = _CLEAR\n", ("case_cnt_update_ref_delete_outside_heads",)),
    ("C-update-ref-tags a tag delete reported",
     '        elif ref[1].startswith("refs/tags/"):\n            reading = _CLEAR\n', "",
     ("case_allow_update_ref_tag_or_no_delete",)),
    # R-34c review 5 (reading only). NOT REVIEWED. A row whose `old` and `new` are tuples
    # applies several edits as one mutation (`_variant`): the control of checks that overlap.
    ("R5-C-update-ref-glob all three guards of a globbed update-ref target removed",
     ("        elif ref is None or _expands(ref[1]):",
      '            reading = (COULD_NOT_TELL, "branch-target-unseen", where + ref[0])\n',
      "        loose_at = _loose_word(rest, ctx, where) if deleting else None\n"),
     ("        elif ref is None:", "            reading = _CLEAR\n", "        loose_at = None\n"),
     ("case_cnt_update_ref_glob", "case_cnt_update_ref_glob_class")),
    ("R5-C-push-append an expanded refspec not kept as a target, nor read beside a delete",
     ('        elif spec.lstrip("+").startswith(lead):\n            targets.append((at, spec))\n',
      "        loose_at = _loose_word(rest, ctx, where) if deleting else None\n"),
     ("", "        loose_at = None\n"),
     ("case_cnt_push_expanded_refspec_beside_own_delete",)),
    ("R5-B1 the quotes of the `#` token itself skipped",
     "        for token in tokens[index:]:\n", "        for token in tokens[index + 1:]:\n",
     ("case_r5_b1_hash", "case_r5_b1_hash_env", "case_r5_b1_hash_clear")),
    ("R5-B2 the words a quoted `#` hid not looked through",
     '        if segment["hidden"]:\n            readings.append(_hidden_reading(segment, quoted))\n',
     "", ("case_r5_b2_hidden", "case_r5_b2_hidden_open")),
    ("R5-B2-open a hidden git never read as cut",
     'cut=segment["open_end"], solid=()', "cut=False, solid=()", ("case_r5_b2_hidden_open",)),
    ("R5-B3-sep an escaped separator trusted",
     "        joined = escaped and at + 1 < len(parts) and not _continued(parts, at)\n",
     "        joined = False\n",
     ("case_r5_b3_escaped_sep", "case_r5_b3_escaped_sep_globals", "case_r5_b3_escaped_sep_head")),
    ("R5-B3-after the piece after an escaped separator trusts its head",
     "            if unclear or before:\n", "            if unclear:\n",
     ("case_r5_b3_escaped_sep_head",)),
    ("R5-B3-continued a line continuation read as an escaped separator",
     '    return sep == "\\n" or (sep == "\\r"', '    return False and (sep == "\\r"',
     ("case_r5_b3_clear",)),
    ("R5-B3-space an escape before a space read as escaping the separator",
     "    escaped = escaped and not piece[-1:].isspace()\n", "    pass\n",
     ("case_r5_b3_escaped_space",)),
    ("R5-B3-hash a `#` after an escaped space read as a comment",
     "                forced = escaped or unclear\n", "                forced = unclear\n",
     ("case_r5_b3_escaped_hash",)),
    ("R5-B3-ansi `$'...'` read as plain quoting",
     "    return \"$'\" in text\n", "    return False\n", ("case_r5_b3_ansi_c_far",)),
    ("R5-B4 git's globals not read for expansions when no subcommand is read",
     "        unread = ctx.cut or loose\n", "        unread = ctx.cut\n",
     ("case_r5_b4_no_sub", "case_r5_b4_no_sub_ps")),
    ("R5-B5-name a command name that may expand not read as git",
     "        readings.append(_as_git(info, found[0]))\n", "        pass\n",
     ("case_r5_b5_name", "case_r5_b5_name_sub")),
    ("R5-B5-name-sub an expanding subcommand behind an expanding name clear",
     "        if at is None or at <= head or info.next_unsure[at] != at:\n",
     "        if True:\n", ("case_r5_b5_name_sub",)),
    ("R5-B5-name-any every unreadable subcommand behind an expanding name reported",
     "        if at is None or at <= head or info.next_unsure[at] != at:\n",
     "        if False:\n", ("case_r5_b5_clear",)),
    ("R5-B5-unsure a word that may expand sets no doubt",
     "    doubt = doubt or info.next_unsure[start] < count\n", "    pass\n",
     ("case_r5_b5_assign_own", "case_r5_b5_subst", "case_r5_x_var_anywhere",
      "case_r5_b5_ps_assign")),
    ("R5-B5-unsure-before only a word that may expand before the command name sets doubt",
     "    doubt = doubt or info.next_unsure[start] < count\n",
     "    doubt = doubt or info.next_unsure[start] < end\n",
     ("case_r5_b5_subst", "case_r5_x_var_anywhere")),
    ("R5-B5-process a process substitution's command not read as a head",
     "            heads.update(at - 1 for at in self.ctx.substs)\n", "            pass\n",
     ("case_r5_b5_process", "case_r5_x_subst_target")),
    ("R5-B5-wrapper a substitution target that is not git sets no doubt",
     "                substituted = True\n", "                pass\n",
     ("case_r5_x_subst_wrapper",)),
    ("R5-B5-target-words a quoted substitution target's words dropped",
     "            if inner:\n", "            if False:\n", ("case_r5_x_subst_target_quoted",)),
    ("R5-B5-may-git only a word that is exactly git read in doubt",
     "            heads = {i for i, word in enumerate(self.words) if _may_be_git(word)}\n",
     '            heads = {i for i, word in enumerate(self.words) if _head_name(word) == "git"}\n',
     ("case_r5_b5_assign",)),
    ("R5-B6-brace a brace expansion read as a literal",
     '    return _braced(token) or (powershell and "," in token)\n',
     '    return powershell and "," in token\n',
     ("case_r5_b6_brace", "case_r5_b6_brace_delete", "case_r5_b6_brace_global")),
    ("R5-B6-quoted a quoted brace read as an expansion",
     '    if _one_quoted(token.strip("()")):\n        return False\n', "",
     ("case_r5_b6_clear",)),
    ("R5-B6-reflog git's @{u} read as a brace expansion",
     "            if opened and listed:\n", "            if opened:\n", ("case_r5_b6_clear",)),
    ("R5-B7-bracket-spaced a PowerShell bracket standing alone read as nothing",
     '            elif powershell and out and "(" in token:\n', "            elif False:\n",
     ("case_r5_b7_bracket_spaced",)),
    ("R5-X-inner a quoted command substitution's words kept as misread",
     "            return len(quoted)\n", "            return None\n",
     ("case_r5_x_quoted_subst_clear",)),
    ("R5-X-inner-quote a quote inside a quoted command substitution trusted",
     "        return inner if not marks else None\n", "        return inner\n",
     ("case_r5_x_quoted_subst",)),
    ("R5-X-inner-close a quoted token trusted as the end of a command substitution",
     "    if not marks or (marks == ['\"'] and ')\"' in token):\n", "    if True:\n",
     ("case_r5_x_quoted_subst_close",)),
    ("R5-X-glob-name a globbed command name trusted",
     '    globbed = name not in ("[", "[[") and any(mark in name for mark in _GLOB)\n',
     "    globbed = False\n", ("case_r5_x_glob_name",)),
    ("R5-X-glob-name-test the test command read as a globbed name",
     '    globbed = name not in ("[", "[[") and any(mark in name for mark in _GLOB)\n',
     "    globbed = any(mark in name for mark in _GLOB)\n", ("case_r5_x_glob_name_clear",)),
    ("R5-X-alias-var a config key that may expand read as no alias",
     '        if raw and _unseen(value.split("=", 1)[0]):\n            return True\n', "",
     ("case_r5_x_alias_var",)),
    ("R5-X-alias-var-value an expansion in a config value read as an alias",
     '        if raw and _unseen(value.split("=", 1)[0]):\n',
     "        if raw and _unseen(value):\n", ("case_r5_x_alias_var_clear",)),
    ("R5-B6-loose stripped syntax not read beside a delete or among the globals",
     "            or (at is not None and _quoted_in(ctx.loose, at, at + 1)))\n", "            )\n",
     ("case_r5_b6_brace_delete", "case_r5_b6_brace_global")),
    ("R5-B6-selector stripped syntax not read in a command that is no delete",
     "        if _quoted_in(ctx.loose, where + index, where + index + 1):\n"
     "            return index\n", "", ("case_r5_b6_brace", "case_r5_b7_comma")),
    ("R5-B7-curly a curly quote trusted",
     "        return any(char in text for char in _CURLY)\n", "        return False\n",
     ("case_r5_b7_curly",)),
    ("R5-B7-straight a curly quote not read as a quote",
     "        text = text.translate(_STRAIGHT)\n", "        pass\n", ("case_r5_b7_curly_hit",)),
    ("R5-B7-comma a PowerShell array read as one word",
     '    return _braced(token) or (powershell and "," in token)\n',
     "    return _braced(token)\n", ("case_r5_b7_comma",)),
    ("R5-B7-comma-bash a comma read as an array in bash",
     '    return _braced(token) or (powershell and "," in token)\n',
     '    return _braced(token) or "," in token\n', ("case_r5_b7_clear",)),
    ("R5-B7-bracket a bracketed PowerShell argument read as a literal",
     '    if powershell and (token[:1] in _PS_DASHES or (not first and token.startswith("("))):\n',
     "    if powershell and token[:1] in _PS_DASHES:\n", ("case_r5_b7_bracket",)),
    ("R5-B7-first the brackets round a whole command read as an argument's",
     '    if powershell and (token[:1] in _PS_DASHES or (not first and token.startswith("("))):\n',
     '    if powershell and (token[:1] in _PS_DASHES or token.startswith("(")):\n',
     ("case_r5_b7_first",)),
    ("R5-B7-dash a Unicode dash read as a letter in PowerShell",
     '    if powershell and (token[:1] in _PS_DASHES or (not first and token.startswith("("))):\n',
     '    if powershell and not first and token.startswith("("):\n', ("case_r5_x_ps_dash",)),
    ("R5-B8-env an alias set through GIT_CONFIG* trusted",
     "        if loose or _alias_global(globals_, ctx.raw) or info.config_assign[start] < head:\n",
     "        if loose or _alias_global(globals_, ctx.raw):\n",
     ("case_r5_b8_env", "case_r5_b8_env_doubt")),
    ("R5-B8-include an include path on the command line trusted",
     "        if _INCLUDE_RE.match(value.strip(_QUOTES)):\n            return True\n", "",
     ("case_r5_b8_include",)),
    ("R5-B8-any every assignment read as git config",
     "            self.config_assign[i] = (i if name.startswith(_CONFIG_VARS)\n",
     "            self.config_assign[i] = (i if name\n", ("case_r5_b8_clear",)),
    ("R5-F1-repo an expanding global makes the repository unseen again",
     "    repo_unseen = _repo_unseen(globals_, dirs, assigned) or doubt\n",
     "    repo_unseen = _repo_unseen(globals_, dirs, assigned) or doubt or loose\n",
     ("case_r5_f1_hit",)),
    ("R5-F1-final the last could-not-tell step behind an expanding global removed",
     "    if reading[0] != HIT and loose:\n", "    if False:\n",
     ("case_r5_f1_own", "case_r5_f1_no_delete")),
    ("R5-F1-kind a delete behind an expanding global named as an unread subcommand",
     "        if deleting or reading[0] != CLEAR:\n"
     '            return (COULD_NOT_TELL, ("git-repo-unseen", DELETE_SUBS[sub]), where)\n'
     '        return (COULD_NOT_TELL, "git-sub-unseen", sub_at)\n',
     '        return (COULD_NOT_TELL, "git-sub-unseen", sub_at)\n', ("case_r5_f1_own",)),
    ("R5-F2 the letters of -t's value read as options",
     '    return min(_short(word, "u"), _short(word, "t"), key=len)\n',
     '    return _short(word, "u")\n', ("case_r5_f2_track",)),
    ("R5-F2-all a bundle read up to its first letter only",
     '    return min(_short(word, "u"), _short(word, "t"), key=len)\n',
     '    return word if word.startswith("--") else word[:2]\n', ("case_r5_f2_clear",)),
    ("R5-F3-zero an all-zero new value read as no delete",
     "        deleting = deleting or zeroed\n", "        pass\n",
     ("case_r5_f3_zero", "case_r5_f3_zero_64")),
    ("R5-F3-64 only 40 zeros read as the zero id",
     '_ZERO_RE = re.compile(r"(?:0{40}|0{64})?")', '_ZERO_RE = re.compile(r"(?:0{40})?")',
     ("case_r5_f3_zero_64",)),
    ("R5-F3-40 only 64 zeros read as the zero id",
     '_ZERO_RE = re.compile(r"(?:0{40}|0{64})?")', '_ZERO_RE = re.compile(r"(?:0{64})?")',
     ("case_r5_f3_zero",)),
    ("R5-F3-empty an empty new value read as an id",
     '_ZERO_RE = re.compile(r"(?:0{40}|0{64})?")', '_ZERO_RE = re.compile(r"(?:0{40}|0{64})")',
     ("case_r5_f3_empty",)),
    ("R5-F3-misread a dropped empty word after update-ref trusted",
     '               if deleting or sub == "update-ref"\n', "               if deleting\n",
     ("case_r5_f3_empty_raw",)),
    ("R5-F3-tag a tag given the zero id reported",
     '            ref[1].startswith("refs/tags/") and not _expands(ref[1]))\n',
     "            False)\n", ("case_r5_f3_clear",)),
    ("R5-F4-limit the doubted heads read without a limit (quadratic)",
     "        if len(heads) - low > DOUBT_HEADS:\n", "        if False:\n",
     ("case_long_doubted_heads_are_linear",)),
    ("R5-F4-limit-verdict past the limit of doubted heads the answer is read, not could-not-tell",
     "        if len(heads) - low > DOUBT_HEADS:\n", "        if False:\n",
     ("case_cnt_many_doubted_heads",)),
    ("R5-F5 an own branch placed by a relative cwd clear",
     "    own_inside = owned.inside(eff) and owned.rooted(eff) and not owned.climbs(eff)\n",
     "    own_inside = owned.inside(eff) and not owned.climbs(eff)\n",
     ("case_cnt_own_branch_relative_cwd", "case_cnt_windows_path_without_a_drive")),
    ("R5-N1 a Windows path without a drive read as rooted",
     '        return base[:1] in seps and (bool(drive) or _PATH.sep == "/")\n',
     "        return base[:1] in seps\n", ("case_cnt_windows_path_without_a_drive",)),
    ("R5-N1-posix a POSIX root asked for a drive",
     '        return base[:1] in seps and (bool(drive) or _PATH.sep == "/")\n',
     "        return base[:1] in seps and bool(drive)\n",
     ("case_cnt_worktree_remove_relative_place",)),
    ("R5-UNC a UNC share's root not read as rooted",
     "            return True  # a UNC share is its own root\n",
     "            pass  # a UNC share is its own root\n", ("case_allow_unc_share_is_rooted",)),
    ("R5-a an empty -C never names another's branch",
     "            if reading[0] == HIT:\n                return reading\n", "",
     ("case_r5_a_empty_dir_hit",)),
    ("R5-a-all an empty -C read as the cwd for every target",
     "            if reading[0] == HIT:\n                return reading\n",
     "            if True:\n                return reading\n", ("case_r5_a_empty_dir",)),
    ("R5-a-worktree an empty -C read for a worktree remove too",
     "    if repo_unseen and not doubt and not ctx.raw and DELETE_SUBS[sub] == BRANCH:\n",
     "    if repo_unseen and not doubt and not ctx.raw:\n", ("case_r5_a_empty_dir",)),
    ("R5-X-worktree-splat a splat as the worktree subcommand read as a literal",
     "    if _expands(rest[0]) or _loose(rest[0], ctx, glob=False, at=where):\n",
     "    if _expands(rest[0]):\n", ("case_r5_x_ps_worktree_splat",)),
    ("R5-X-glob-global a glob among git's globals trusted in the raw pass",
     "        if not _loose(word, ctx, glob=ctx.raw, at=base + at):\n",
     "        if not _loose(word, ctx, glob=False, at=base + at):\n",
     ("case_r5_x_glob_global",)),
    # F6: the checks review 5 found without a control of their own.
    ("R5-F6-fresh a word inside a carried quote marked misread",
     "    fresh, holds_quote, hashed, comment = not any(carried), False, False, False\n",
     "    fresh, holds_quote, hashed, comment = True, False, False, False\n",
     ("case_r5_f6_fresh",)),
    ("R5-F6-fresh-reopened a quote opened after a carried one closes not followed",
     "            fresh = fresh or not any(spans)\n", "            pass\n",
     ("case_r5_f6_fresh_reopened",)),
    ("R5-F6-blind-span the escape-blind quote reading dropped",
     "    return _quote_span(token, spans[0]), _quotes(token, spans[1], False, escape)[0]\n",
     "    return None, _quotes(token, spans[1], False, escape)[0]\n",
     ("case_r5_f6_blind_span",)),
    ("R5-F6-misread-head a misread word before the head sets no doubt",
     "    doubt = ctx.opened or ctx.substs or _quoted_in(ctx.quoted, start, end + 1)\n",
     "    doubt = ctx.opened or ctx.substs\n", ("case_r5_f6_misread_head",)),
    ("R5-F6-config-env= --config-env=alias.x read as no alias",
     '        elif word.startswith("--config-env="):\n            value = word.split("=", 1)[1]\n',
     "", ("case_r5_f6_alias_config_env",)),
    ("R5-F6-config-env --config-env alias.x read as no alias",
     '        if word in ("-c", "--config-env"):\n', '        if word == "-c":\n',
     ("case_r5_f6_alias_config_env_word",)),
    ("R5-F6-calias -calias.x read as no alias",
     '        elif word.startswith("-c") and not word.startswith("--"):\n'
     "            value = word[2:]\n", "", ("case_r5_f6_alias_attached",)),
    ("R5-F6-splat a splat beside a delete or among the globals trusted",
     "    return ((ctx.raw and _unseen(word)) or _splat(word, ctx.splat)\n",
     "    return ((ctx.raw and _unseen(word))\n",
     ("case_r5_f6_splat_delete", "case_r5_f6_splat_global")),
    # The owner's decisions of 2026-12-01. BLOCK 1: a command name that may expand.
    ("D3-1-name a command whose name may expand read as clear",
     "    unseen = _unseen_name(info, start, found)\n",
     "    unseen = count\n",
     ("case_d3_d1_name", "case_d3_d1_prefix", "case_d3_d1_chain", "case_d3_d1_glob",
      "case_d3_d1_brace", "case_d3_d1_after_hash", "case_d3_d1_ps", "case_d3_d1_ps_bash",
      "case_d3_d1_over")),
    ("D3-1-dir a bare word whose directory expands trusted for its last component",
     "    return _unseen(info.words[at]) and not _quoted_in(ctx.solid, at, at + 1)\n",
     "    return False\n", ("case_d3_d1_dir",)),
    ("D3-1-solid one quoted token with a spelled name read as an expanding name",
     "    return _unseen(info.words[at]) and not _quoted_in(ctx.solid, at, at + 1)\n",
     "    return _unseen(info.words[at])\n", ("case_d3_d1_clear",)),
    ("D3-1-ps-assign a PowerShell variable being assigned to read as a command name",
     "        if ctx.splat and _ps_assigned(info, at):\n", "        if False:\n",
     ("case_d3_d1_ps_clear",)),
    ("D3-1-ps-assign-bash a variable before = read as an assignment in bash too",
     "        if ctx.splat and _ps_assigned(info, at):\n",
     "        if _ps_assigned(info, at):\n", ("case_d3_d1_ps_bash",)),
    ("D3-1-ps-assign-op any next word read as a PowerShell assignment",
     "    return at + 1 < len(info.words) and info.words[at + 1] in _PS_ASSIGN\n",
     "    return at + 1 < len(info.words)\n", ("case_d3_d1_ps",)),
    ("D3-1-hidden an expanding name among the words a quoted # hid read as clear",
     "    if reading[0] == CLEAR and any(_unseen(word) for word in names):\n",
     "    if False:\n", ("case_d3_d1_hidden", "case_d4_b2_hidden", "case_d4_b2_class")),
    # "D3-1-hidden-head" (a hidden expanding argument behind a spelled head must stay clear)
    # is gone with review 6, B-2: such a word is could-not-tell now (`b2_class`).
    ("D3-1-order the name's reading put before a delete reading of the same rank",
     '        readings.append((COULD_NOT_TELL, "command-name-unseen", unseen))\n',
     '        readings.insert(0, (COULD_NOT_TELL, "command-name-unseen", unseen))\n',
     ("case_d3_d1_delete_first",)),
    ("D3-1-dir-ps a PowerShell word judged by its directory, as a bash one",
     "    if ctx.splat:\n        return False\n    return _unseen(info.words[at])",
     "    return _unseen(info.words[at])", ("case_d3_d1_ps_dir_clear",)),
    # Review 7: R7-1 makes PowerShell's leading `.` a head prefix, which catches the
    # `d1_ps_dot` rows too, so both readings are removed as one (`R7-2-step` below holds the
    # loop alone).
    ("D3-1-ps-dot a . before an expanding name read as the name",
     ('        elif at + 1 < len(words) and (words[at] == "."\n',
      '            or dot and i == 0 and word == ".")\n'),
     ("        elif at + 1 < len(words) and (False\n", "            or False)\n"),
     ("case_d3_d1_ps_dot", "case_d4_s_dot")),
    # "D3-1-dot-bash" (a `.` must not be a call in bash) is gone with the owner's "Flag .
    # and source": bash reads the file's name now (`R6-S-*` below).
    ("D3-1-nested an expanding command name inside a substitution read as clear",
     '        if shell == "bash":\n            readings.append(_nested_reading(segment))\n', "",
     ("case_d3_d1_nested", "case_d3_d1_nested_spaced", "case_d3_d1_nested_target",
      "case_d3_d1_nested_target_inner", "case_d4_b4_prefix", "case_d4_b4_process")),
    ("D3-1-nested-ps a PowerShell value or escape read as a nested command name",
     '        if shell == "bash":\n            readings.append(_nested_reading(segment))\n',
     "        if True:\n            readings.append(_nested_reading(segment))\n",
     ("case_d3_d1_nested_ps_clear",)),
    # Since review 6 a walk reads every substitution too (`_runs_unseen`), so the rows that
    # overlap it are several edits applied as one.
    ("D3-1-nested-spaced a $( standing apart from the name it runs not followed",
     ("        if spaced or _NESTED_NAME_RE.search(word):\n",
      "        runs.append([rest] if rest else [])\n"),
     ("        if _NESTED_NAME_RE.search(word):\n",
      "        runs.extend([[rest]] if rest else [])\n"),
     ("case_d3_d1_nested_spaced",)),
    ("D3-1-nested-spaced-any a $ ending a word before any word read as a substitution",
     "                  and _unseen(stripped[at + 1]))\n", "                  )\n",
     ("case_d3_d1_nested_clear",)),
    ("D3-1-nested-target a process substitution's expanding name not read",
     ('            if subst and target.strip(_STRIP)[:1] in ("$", "`"):\n'
      "                nested = True\n",
      '        if text.startswith("(") and _runs_unseen([parts.raws[0][1:]], ((parts, 1), (words, at))):\n'),
     ("", "        if False:\n"), ("case_d3_d1_nested_target",)),
    ("D3-1-nested-target-inner a substitution inside a redirection target not read",
     ('    if segment["nested"] or any(_NESTED_NAME_RE.search(target)\n'
      '                                for _operator, target in segment["targets"]):\n',
      "            runs = _opened(part)\n"),
     ('    if segment["nested"]:\n', "            runs = []\n"),
     ("case_d3_d1_nested_target_inner",)),
    ("D3-1-nested-redirect a redirection into a variable read as a substitution",
     '            if subst and target.strip(_STRIP)[:1] in ("$", "`"):\n',
     '            if target.strip(_STRIP)[:1] in ("$", "`"):\n',
     ("case_d3_d1_nested_clear",)),
    ("R6-B4-process a head prefix inside a process substitution read as its command",
     '        if text.startswith("(") and _runs_unseen([parts.raws[0][1:]], ((parts, 1), (words, at))):\n',
     "        if False:\n", ("case_d4_b4_process",)),
    ("R6-B4-target a head prefix inside a target's substitution read as its command",
     "            runs = _opened(part)\n", "            runs = []\n", ("case_d4_b4_target",)),
    ("R6-B4-target-process a target that holds a substitution read as a process substitution",
     '        if text.startswith("(") and _runs_unseen([parts.raws[0][1:]], ((parts, 1), (words, at))):\n',
     "        if _runs_unseen([parts.raws[0][1:]], ((parts, 1), (words, at))):\n",
     ("case_d4_b2_target_clear",)),
    ("D3-1-inside an argument inside an assignment's substitution read as the command name",
     "    if not run or (at > inside[run - 1][1] >= inside[run - 1][0]):\n", "    if True:\n",
     ("case_d3_d1_assign_clear", "case_d3_d1_assign_after")),
    ("D3-1-inside-after the command after an assignment's substitution not looked for",
     "    where = info.next_unsure[max(last + 1, first)]\n", "    where = count\n",
     ("case_d3_d1_assign_after",)),
    ("D3-1-inside-assign a later assignment read as a command name",
     "        elif _ASSIGN_RE.match(info.heads[where]):\n"
     "            where = info.next_unsure[where + 1]\n", "", ("case_d3_d1_assign_later",)),
    ("D3-1-walk-cap the walk over later assignments not capped",
     "    for _step in range(NAME_WALK):\n", "    for _step in range(10 ** 6):\n",
     ("case_cnt_many_assignments_after_a_substitution",)),
    ("D3-1-inside-unclear a substitution opened in unclear quoting trusted",
     "                    if not _plain_quoting(token, spans, escape):\n",
     "                    if False:\n", ("case_d3_d1_assign_quoted",)),
    ("D3-1-inside-close an assignment's substitution never closed",
     '            elif ")" in token or "`" in token:\n', "            elif False:\n",
     ("case_d3_d1_assign_after",)),
    ("D3-1-inside-redirect a substitution that closes in a redirection target read as open",
     '        if sub_from is not None and any(")" in taken or "`" in taken\n',
     '        if False and any(")" in taken or "`" in taken\n', ("case_d3_d1_assign_redirect",)),
    # Re-pointed by review 6, B-2: a word a quoted # hid counts whatever stands before it,
    # so this check is left only for the words of a target that holds a substitution.
    ("D3-1-inside-hidden a target's substitution after an assignment's substitution clear",
     '    headless = _head(segment["words"], 0, dot=ctx.splat) is None or segment["inside"]\n',
     '    headless = _head(segment["words"], 0, dot=ctx.splat) is None\n',
     ("case_d4_b2_headless_inside",)),
    ("D3-1-inside-later an argument inside a later assignment's substitution read as a name",
     "        if run < len(inside) and inside[run][0] <= where:\n",
     "        if False:\n", ("case_d3_d1_assign_later",)),
    ("D3-1-inside-open-any a substitution the assignment closes itself read as open",
     '    if "$(" in token and token.count("(") > token.count(")"):\n        return True\n',
     '    if "$(" in token:\n        return True\n', ("case_d3_d1_assign_closed",)),
    ("D3-1-nested-arith $(( read as a command substitution",
     ('_NESTED_NAME_RE = re.compile(r"(?:\\$\\(|`)[\\"\']?[$`]")',
      '_OPENER_RE = re.compile(r"\\$\\((?!\\()|`")'),
     ('_NESTED_NAME_RE = re.compile(r"(?:\\$\\(|`)[\\"\'(]?[$`]")',
      '_OPENER_RE = re.compile(r"\\$\\((?!\\()|`")'),
     ("case_d3_d1_nested_clear",)),
    ("R6-B4-arith $(( walked as a command substitution",
     '_OPENER_RE = re.compile(r"\\$\\((?!\\()|`")',
     '_OPENER_RE = re.compile(r"\\$\\(|`")',
     ("case_d3_d1_nested_clear",)),
    # BLOCK 2: a `..` after a named path segment.
    ("D3-2-branch an own branch placed through name/.. clear",
     "    own_inside = owned.inside(eff) and owned.rooted(eff) and not owned.climbs(eff)\n",
     "    own_inside = owned.inside(eff) and owned.rooted(eff)\n",
     ("case_d3_d2_branch", "case_d3_d2_stack", "case_d3_d2_after_hash",
      "case_cnt_cwd_with_a_named_segment_then_dotdot",
      "case_cnt_named_segment_then_dotdot_by_separator")),
    ("D3-2-worktree an own worktree named through name/.. clear",
     "        if not owned.rooted(removed) or owned.climbs(removed):\n",
     "        if not owned.rooted(removed):\n",
     ("case_d3_d2_worktree", "case_d3_d2_stack",
      "case_cnt_cwd_with_a_named_segment_then_dotdot",
      "case_cnt_named_segment_then_dotdot_by_separator")),
    ("D3-2-hit a path through name/.. that is not own by its spelling weakened from a hit",
     "    if owned.exact(removed):\n",
     "    if owned.exact(removed) or owned.climbs(removed):\n", ("case_d3_d2_same",)),
    ("D3-2-leading a leading .. read as one after a name",
     "            if named:\n                return True, True\n",
     "            return True, True\n", ("case_d3_d2_clear",)),
    ("D3-2-dot a . segment read as a name",
     '        elif part and part != ".":\n', "        elif part:\n", ("case_d3_d2_clear",)),
    ("D3-2-carry a name in an earlier -C forgotten at the next value",
     "            found, named = _named_then_up(value, named)\n",
     "            found, named = _named_then_up(value)\n", ("case_d3_d2_stack",)),
    ("D3-2-cwd a caller's cwd holding name/.. trusted",
     "                self.cwd_climbs = _named_then_up(self.cwd)[0]\n",
     "                self.cwd_climbs = False\n",
     ("case_cnt_cwd_with_a_named_segment_then_dotdot",)),
    ("D3-2-altsep only the path module's main separator read",
     "    if _PATH.altsep:\n        rest = rest.replace(_PATH.altsep, _PATH.sep)\n", "",
     ("case_cnt_named_segment_then_dotdot_by_separator",)),
    ("D3-2-drive a drive letter read as a named segment",
     "    rest = _PATH.splitdrive(value)[1]\n", "    rest = value\n",
     ("case_cnt_named_segment_then_dotdot_by_separator",)),
    # Review 6, N-1: `_Owned.climbs` reads the cwd once per judgement (`cwd_climbs`). A
    # mutant that reads it at every delete stayed green in the timed case (the cost is too
    # small beside a delete), so the control counts the calls. The cache changes no verdict.
    ("D3-2-cwd-once the caller's cwd read for name/.. at every delete",
     "            if self.cwd_climbs is None:\n", "            if True:\n",
     ("case_allow_cwd_climb_is_read_once",)),
    # Review 6 (BLOCK) and the owner's decisions of 2026-12-01 on it. B-1: a head in doubt.
    ("R6-B1-misread an expanding name behind a misread head read as clear",
     "        misread = not argument and _quoted_in(ctx.quoted, start, head + 1)\n",
     "        misread = False\n", ("case_d4_b1_head",)),
    ("R6-B1-opened an expanding name in a segment that starts inside a quote read as clear",
     "        doubt = ctx.doubted or misread\n", "        doubt = misread\n",
     ("case_d4_b1_opened",)),
    ("R6-B1-lifted an expanding name after a target whose command runs on read as clear",
     "        doubt = doubt or bool(ctx.lifted) and ctx.lifted[0] <= head\n", "",
     ("case_d4_b1_lifted",)),
    ("R6-B1-spills a target that closes its own substitution read as running on",
     '                              lifted=tuple(at for at, _text, spills in segment["lifted"]\n'
     "                                           if spills),\n",
     '                              lifted=tuple(at for at, _text, spills in segment["lifted"]),\n',
     ("case_d4_b1_lifted_clear",)),
    ("R6-B1-argument an argument inside an assignment's substitution doubted for its quotes",
     "        misread = not argument and _quoted_in(ctx.quoted, start, head + 1)\n",
     "        misread = _quoted_in(ctx.quoted, start, head + 1)\n",
     ("case_d3_d1_assign_clear",)),
    ("R6-B1-ansi a word that only opens $'...' read as one that may expand",
     """        if "$'" not in word or _unseen(word.replace("$'", "")):\n""",
     "        if True:\n", ("case_r5_b3_clear",)),
    ("R6-B1-clear every word that may expand read as a name, the head in doubt or not",
     "        doubt = ctx.doubted or misread\n", "        doubt = True\n",
     ("case_d4_b1_clear",)),
    # B-2: the words a quoted # hid.
    ("R6-B2-hidden a hidden word that may expand behind a spelled head read as clear",
     '    names = segment["hidden"][0 if headless else segment["hashed_at"]:]\n',
     '    names = segment["hidden"] if headless else []\n',
     ("case_d4_b2_hidden", "case_d4_b2_class")),
    ("R6-B2-target the words of a target that holds a substitution read as hidden by a #",
     '    names = segment["hidden"][0 if headless else segment["hashed_at"]:]\n',
     '    names = segment["hidden"]\n', ("case_d4_b2_target_clear",)),
    ("R6-B2-headless a target's substitution with no head before it read as clear",
     '    names = segment["hidden"][0 if headless else segment["hashed_at"]:]\n',
     '    names = segment["hidden"][segment["hashed_at"]:]\n', ("case_d4_b2_headless",)),
    # B-3: PowerShell's call operator before an expression.
    ("R6-B3-called the call operator before a segment not read",
     '        called = shell == "powershell" and at > 0 and parts[at - 1] == "&"\n',
     "        called = False\n", ("case_d4_b3_call", "case_d4_b3_call_alone")),
    ("R6-B3-first a bracketed first word after the call operator read as a bracketed command",
     '                if powershell and len(out) == 1 and token.startswith("("):\n',
     "                if False:\n", ("case_d4_b3_call",)),
    ("R6-B3-alone a bracket standing alone after the call operator not read",
     '            elif powershell and "(" in token:\n', "            elif False:\n",
     ("case_d4_b3_call_alone",)),
    ("R6-B3-order the expression after the call operator read as git before a spelled git",
     '    late = (ctx.called and end == 0) or (ctx.splat and 0 == start < end and info.heads[0] == ".")\n',
     '    late = ctx.splat and 0 == start < end and info.heads[0] == "."\n',
     ("case_d4_b3_call_order",)),
    ("R6-B3-as-git the expression after the call operator never read as git",
     '    if named and late and found[1] != "git":\n'
     "        readings += [_as_git(info, found[0])]\n", "", ("case_d4_b3_call_as_git",)),
    ("R6-B3-any every separator read as the call operator",
     '        called = shell == "powershell" and at > 0 and parts[at - 1] == "&"\n',
     '        called = shell == "powershell" and at > 0\n', ("case_d4_b3_clear",)),
    # B-4: the name inside a substitution, past its prefixes.
    ("R6-B4-words a substitution among the words not walked",
     "        if runs is None or any(_runs_unseen(run, ((words, at + 1),)) for run in runs):\n",
     "        if runs is None:\n", ("case_d4_b4_prefix",)),
    ("R6-B4-opener-cap a word that opens any number of substitutions walked",
     "        if len(runs) >= NAME_WALK:\n            return None\n", "",
     ("case_cnt_many_openers_in_one_word",)),
    ("R6-B4-prefix a head prefix inside a substitution read as its command",
     "        if (word in HEAD_PREFIXES or _ASSIGN_RE.match(word)\n",
     "        if (_ASSIGN_RE.match(word)\n", ("case_d4_b4_prefix", "case_d4_b4_process")),
    ("R6-B4-assign an assignment inside a substitution read as its command",
     "        if (word in HEAD_PREFIXES or _ASSIGN_RE.match(word)\n",
     "        if (word in HEAD_PREFIXES\n", ("case_d4_b4_assign",)),
    ("R6-B4-dashdash the -- after a prefix inside a substitution read as its command",
     '                or (word == "--" and before in _DASHDASH_PREFIXES)):\n',
     "                or False):\n", ("case_d4_b4_dashdash_clear",)),
    ("R6-B4-option a prefix's own option inside a substitution read as its command",
     '        if prefixed and word.startswith("-"):\n',
     "        if False:\n", ("case_d4_b4_option",)),
    ("R6-B4-option-assign a prefix's option behind an assignment inside a substitution",
     "            before, prefixed = word, prefixed or word in HEAD_PREFIXES\n",
     "            before, prefixed = word, word in HEAD_PREFIXES\n",
     ("case_d4_b4_option_assign",)),
    ("R6-B4-describe command -v inside a substitution read as running its argument",
     "            return not described and expands_after(j)\n",
     "            return expands_after(j)\n", ("case_d4_b4_clear",)),
    ("R6-B4-wrapper a wrapper inside a substitution read as its command",
     "        if name in WRAPPER_HEADS:\n            return expands_after(j)\n", "",
     ("case_d4_b4_wrapper",)),
    ("R6-B4-shell a shell given a string inside a substitution read as its command",
     "        if name in STRING_SHELLS and any(\n", "        if False and any(\n",
     ("case_d4_b4_shell",)),
    ("R6-B4-shell-flag a shell given a script inside a substitution read as given a string",
     "        if name in STRING_SHELLS and any(\n", "        if name in STRING_SHELLS or any(\n",
     ("case_d4_b4_clear",)),
    ("R6-B4-dot a . inside a substitution read as its command",
     '        if word in (".", "source") and not last:\n', "        if False:\n",
     ("case_d4_b4_dot",)),
    ("R6-B4-closed the walk run on past the word that closes the substitution",
     "            if last:\n                return False\n            before, prefixed = ",
     "            before, prefixed = ", ("case_d4_b4_closed",)),
    ("R6-B4-cap the walk over a substitution's prefixes not capped",
     "    return expands_after(first + NAME_WALK - 1)\n", "    return False\n",
     ("case_cnt_many_prefixes_inside_a_substitution",)),
    # F-1, F-2: PowerShell's `.` after an assignment, and the loop.
    ("R6-F1-dot a . after a PowerShell assignment's operator not read",
     '            if value == "." and after < len(words):\n',
     "            if False:\n", ("case_d4_f1_dot",)),
    ("R6-F1-dotted a . glued to the name after a PowerShell assignment's operator not read",
     "                return _ps_dotted(value)\n",
     "                return False\n", ("case_d4_f1_dotted",)),
    ("R6-F1-dotted-bracket a . glued to an expression read as a spelled name",
     """    return word.startswith(".") and (_unseen(word) or word[1:2] == "(")\n""",
     """    return word.startswith(".") and _unseen(word)\n""", ("case_d4_f1_dotted_bracket",)),
    ("R6-F1-dotted-head a . glued to an expression as the head read as a spelled name",
     "    if ctx.splat and _ps_dotted(words[at]):\n        return True\n", "",
     ("case_d4_f1_dotted_head",)),
    ("R6-F1-chain a variable assigned from an assignment not stepped over",
     "            elif index is not None and _ps_assigned(info, index):\n",
     "            elif False:\n", ("case_d4_f1_chain",)),
    ("R6-F1-any any value after a PowerShell assignment's operator read as a name",
     """    return word.startswith(".") and (_unseen(word) or word[1:2] == "(")\n""",
     """    return _unseen(word) or word[1:2] == "("\n""", ("case_d4_f1_clear",)),
    ("R6-F2-cap a run of . longer than the cap read as clear",
     "    else:\n        return True\n    if ctx.splat and _ps_dotted(words[at]):\n",
     "    else:\n        return False\n    if ctx.splat and _ps_dotted(words[at]):\n",
     ("case_cnt_long_run_of_dots",)),
    # F-3: coproc.
    ("R6-F3-prefix coproc read as the head",
     'HEAD_PREFIXES |= frozenset(("coproc",))\n', "",
     ("case_d4_f3_coproc", "case_d4_f3_coproc_name")),
    ("R6-F3-kept a state word behind coproc moved to clear",
     "    if reading[0] == HIT or at >= info.prefix_end[start]:\n", "    if True:\n",
     ("case_d4_f3_kept",)),
    ("R6-order a name crew cannot read put before a delete reading of another reading's",
     "        verdict, rule, word = _name_last(readings)\n",
     "        verdict, rule, word = _first_worst(readings)\n",
     ("case_d4_order",)),
    ("R6-F3-named a git among the words behind coproc not looked for",
     "        old.append(info.doubted_git(start))\n", "        pass\n",
     ("case_d4_f3_coproc_named", "case_d4_f3_coproc_order")),
    ("R6-F3-named-first the readings coproc had as the head put after its new head's",
     "    worst = _first_worst(old + [reading])\n",
     "    worst = _first_worst([reading] + old)\n", ("case_d4_f3_coproc_order",)),
    ("R6-F3-named-name an expanding name behind coproc read as clear",
     "    if worst[0] == CLEAR and info.ctx.raw and _doubted_name(info, start) < count:\n",
     "    if False:\n", ("case_d4_f3_coproc_named_name", "case_d4_f3_coproc_tf_name")),
    # "Flag all of them now": a prefix's own option, a wrapper, a shell given a string.
    ("R6-W-option an expanding name behind a prefix's own option read as clear",
     '    if info.next_prefix[start] < head and words[head].startswith("-"):\n',
     "    if False:\n", ("case_d4_w_option",)),
    ("R6-W-option-assign a prefix's option behind an assignment read as the command",
     '    if info.next_prefix[start] < head and words[head].startswith("-"):\n',
     '    if head > start and info.heads[head - 1] in HEAD_PREFIXES and words[head].startswith("-"):\n',
     ("case_d4_w_option_assign",)),
    ("R6-W-describe command -v read as running its argument",
     "        return count if described else after\n", "        return after\n",
     ("case_d4_w_describe",)),
    ("R6-W-wrapper an expanding name behind a wrapper read as clear",
     "    if name in WRAPPER_HEADS:\n        return after\n", "", ("case_d4_w_wrapper",)),
    ("R6-W-shell an expanding string given to a shell read as clear",
     "    if name in STRING_SHELLS and any(_string_flag(name, word)\n",
     "    if False and any(_string_flag(name, word)\n", ("case_d4_w_shell",)),
    ("R6-W-shell-flag a shell given a script read as given a string",
     "    if name in STRING_SHELLS and any(_string_flag(name, word)\n",
     "    if name in STRING_SHELLS or any(_string_flag(name, word)\n",
     ("case_d4_w_shell_clear",)),
    ("R6-W-prefix an argument behind a prefix with no option of its own read as a name",
     '    if info.next_prefix[start] < head and words[head].startswith("-"):\n',
     "    if info.next_prefix[start] < head:\n", ("case_d4_w_clear",)),
    # a `case` branch, a function body, a separator inside a substitution.
    # Review 9, B1: the command at each start is also judged as a command of its own
    # (`_start_readings`), which reads its name too, so only both readings removed turn
    # these cases red: `_other_names` alone has no control since review 9.
    ("R6-C-starts the other commands a segment may hold not read (nor judged, review 9)",
     ("    return best if best < count else _other_names(info)\n",
      "        readings += _start_readings(segment[\"words\"], quoted, segment[\"quiet\"])\n"),
     ("    return best\n", ""),
     ("case_d4_c_case", "case_d4_c_function", "case_d4_c_closed", "case_d4_c_closed_target",
      "case_d4_c_closed_disagree")),
    ("R6-C-starts-once the other commands of a segment read at every start (quadratic)",
     "    if info.other_names is None:\n", "    if True:\n",
     ("case_long_other_commands_are_read_once",)),
    ("R6-C-below a ) that closes what the piece did not open starts no command",
     "                elif below:\n                    starts.append(len(out))\n", "",
     ("case_d4_c_closed", "case_d4_c_case")),
    ("R6-C-glued an expanding word glued to such a ) not read",
     "                    nested = nested or _unseen(tail)  # `a)$CMD`\n",
     "                    pass\n", ("case_d4_c_case_glued",)),
    ("R6-C-closes a bracketed case pattern starts no command",
     "    return min((_name_from(info, at) for at in ctx.closes if at > head), default=count)\n",
     "    return count\n", ("case_d4_c_case_bracket",)),
    ("R6-C-closes-cap the walk over case patterns not capped",
     "    if len(ctx.closes) > NAME_WALK:\n        return info.next_unsure[start]\n", "",
     ("case_cnt_many_case_patterns",)),
    ("R6-C-function a function's () starts no command",
     '                if len(out) == 1 and token.endswith("()"):\n'
     "                    starts.append(1)  # `f() { \"$@\"; }`, `f () { ... }`\n", "",
     ("case_d4_c_function",)),
    ("R6-C-case-line a bracketed case pattern on a line of its own starts no command",
     '                elif len(out) == 1 and token.startswith("(") and token.endswith(")"):\n'
     "                    starts.append(1)  # a `case` pattern on a line of its own: `(a) $CMD`\n",
     "", ("case_d4_c_case_line",)),
    # (review 10, item 3: the function keyword's start (`_lift`) reads the same name, so
    # only both removed turn this case red.)
    ("R6-C-function-word the function keyword starts no command",
     ('    if name == "function":\n        return _name_from(info, head + 2)\n',
      "                    starts.append(2)  # review 10, item 3: `function f { git ...; }`\n"),
     ("", "                    pass\n"),
     ("case_d4_c_function_word",)),
    ("R6-C-target a ) in a redirection target that closes what the piece did not open",
     "            if below:\n                starts.append(len(out))\n"
     "                lead = None\n        if target is None:\n",
     "        if target is None:\n", ("case_d4_c_closed_target",)),
    ("R6-C-target-depth a target's own brackets not counted",
     '            depth, below, _tail = _closes(" ".join(tokens[first:index]), None, depth, escape)\n',
     '            below = False\n', ("case_d4_c_balanced",)),
    ("R6-C-balanced every ) read as closing what the piece did not open",
     "            if depth:\n                depth -= 1\n            else:\n"
     "                below, tail = True, text[at + 1:]\n",
     "            below, tail = True, text[at + 1:]\n", ("case_d4_c_balanced",)),
    ("R6-C-disagree a ) the two quote readings disagree about trusted",
     '                if disagree:\n'
     '                    below, tail = True, ""\n', "",
     ("case_d4_c_closed_disagree",)),
    ("R6-C-ps a ) read as a command's start in PowerShell too",
     "            if not powershell:\n"
     "                word = token.strip(_STRIP)\n",
     "            if True:\n"
     "                word = token.strip(_STRIP)\n",
     ("case_d4_c_ps_clear",)),
    # "Flag . and source".
    ("R6-S-dot a bash . before a file that may expand read as clear",
     '        elif at + 1 < len(words) and (words[at] == "."\n',
     '        elif at + 1 < len(words) and ((words[at] == "." and ctx.splat)\n',
     ("case_d4_s_dot",)),
    ("R6-S-source a bash source before a file that may expand read as clear",
     '                                      or (words[at] == "source" and not ctx.splat)):\n',
     "                                      or False):\n", ("case_d4_s_source",)),
    ("R6-S-source-ps source read as running a file in PowerShell too",
     '                                      or (words[at] == "source" and not ctx.splat)):\n',
     '                                      or words[at] == "source"):\n',
     ("case_d4_s_ps_source",)),
    # Review 7: R7-1, PowerShell's leading `.` is a head prefix.
    ("R7-1-dot a PowerShell . before the head read as the head",
     '            or dot and i == 0 and word == ".")\n', "            or False)\n",
     ("case_d5_r7_dot_head", "case_d5_r7_dot_head_tf", "case_d5_r7_dot_head_name")),
    ("R7-1-first every . before the head read as the call (`. . git` runs nothing)",
     '            or dot and i == 0 and word == ".")\n', '            or dot and word == ".")\n',
     ("case_d5_r7_dot_head_clear",)),
    ("R7-1-bash a bash . read as a call too",
     "        self.prefix_end = _prefix_ends(heads, self.ctx.splat)\n",
     "        self.prefix_end = _prefix_ends(heads, True)\n", ("case_d5_r7_dot_bash_clear",)),
    ("R7-1-kept a state word behind a stripped PowerShell . moved to clear",
     "    reading = _dot_kept(info, start, reading)\n", "", ("case_d5_r7_dot_kept",)),
    ("R7-1-kept-name the word after a stripped PowerShell . not read as a name",
     "    if info.ctx.raw and _unseen_name_at(info, 0) < count:\n", "    if False:\n",
     ("case_d5_r7_dot_kept_name",)),
    ("R7-1-late an expanding name after a stripped PowerShell . read as git first",
     '    late = (ctx.called and end == 0) or (ctx.splat and 0 == start < end and info.heads[0] == ".")\n',
     "    late = ctx.called and end == 0\n", ("case_d5_r7_dot_order",)),
    ("R7-1-tf the terraform table not reached behind a PowerShell .",
     "    if _tf_head(info.heads, start, info.prefix_end) is None:\n",
     "    if _tf_head(words, start) is None:\n", ("case_d5_r7_dot_head_tf",)),
    # R7-2: a `.` after a `{` or `(` starts a command inside a PowerShell block.
    ("R7-2-start a . inside a PowerShell block starts no command",
     "                    starts.append(len(out) - 1)\n", "                    pass\n",
     ("case_d5_r7_dot_block", "case_d5_r7_dot_block_glued")),
    ("R7-2-step a . that starts a command in a block not stepped over to the name",
     '        elif at + 1 < len(words) and (words[at] == "."\n',
     "        elif at + 1 < len(words) and (False\n", ("case_d4_s_dot",)),
    ("R7-2-glued a . glued to the bracket before it starts no command",
     '                        token[0] in "{(" or (index and tokens[index - 1][-1:] in ("{", "("))):\n',
     '                        (index and tokens[index - 1][-1:] in ("{", "("))):\n',
     ("case_d5_r7_dot_block_glued",)),
    ("R7-2-any every PowerShell . read as starting a command",
     '                        token[0] in "{(" or (index and tokens[index - 1][-1:] in ("{", "("))):\n',
     "                        True):\n", ("case_d5_r7_dot_block_clear",)),
    # R7-3: a bash `$((` that does not close as arithmetic is a command substitution.
    ("R7-3-subst every $(( read as arithmetic",
     "        for text in [_arith_substituted(text) for text in texts]:\n",
     "        for text in []:\n",
     ("case_d5_r7_arith_subst", "case_d5_r7_arith_open")),
    ("R7-3-kept a text holding a $(( read only as rewritten",
     "    found = _raw_pass(command, shell, ctx, seen)\n",
     "    found = _raw_pass(texts[-1], shell, ctx, seen)\n", ("case_d5_r7_arith_kept",)),
    ("R7-3-close every $(( read as a substitution",
     '            if inner and text[at + 1:at + 2] != ")":\n', "            if inner:\n",
     ("case_d5_r7_arith_clear",)),
    ("R7-3-linear each $(( matched by a scan of the whole text (quadratic)",
     '        if text.startswith("$((", at):\n',
     '        if text.startswith("$((", at) and sum(1 for _ in text + text) >= 0:\n',
     ("case_long_arithmetic_openers_are_linear",)),
    ("R7-3-open an unclosed $(( read as arithmetic",
     "    substituted += [opened for inner, opened in stack if inner]\n", "",
     ("case_d5_r7_arith_open",)),
    # find's `-exec` family, the wrappers, git's runners, docker, pwsh's short forms.
    ("R7-find the word after find's -exec read as an argument",
     '        return [("name", i + 1) for i, word in enumerate(words) if word in FIND_EXEC] + end\n',
     "        return end\n", ("case_d5_r7_find",)),
    ("R7-find-prefix a head prefix after find's -exec read as the command",
     "                best = min(best, _unseen_from(info, at, *found))\n",
     "                best = min(best, at if _name_unseen(info, at) else count)\n",
     ("case_d5_r7_find",)),
    ("R7-find-any find read as a wrapper: any later word that may expand",
     'WRAPPER_HEADS |= frozenset(("start-job", "sajb", "start-threadjob", "winpty", "wsl", "ssh"))\n',
     'WRAPPER_HEADS |= frozenset(("start-job", "sajb", "start-threadjob", "winpty", "wsl", "ssh",\n'
     '                            "find"))\n', ("case_d5_r7_find_clear",)),
    ("R7-cap past NAME_WALK words the rest of a find or a git runner not read",
     '    end = [("after", len(words))]\n', "    end = []\n",
     ("case_cnt_many_words_before_find_exec", "case_cnt_many_options_before_a_git_runner")),
    ("R7-subst no later word read inside a substitution",
     '_LATER_HEADS = frozenset(("find", "docker", "git")) | SCRIPT_HEADS\n',
     "_LATER_HEADS = frozenset()\n",
     ("case_d5_r7_find_subst", "case_d5_r7_git_runs_subst", "case_d5_r7_script_subst")),
    ("R7-wrapper Start-Job, winpty, wsl and ssh read as clear",
     'WRAPPER_HEADS |= frozenset(("start-job", "sajb", "start-threadjob", "winpty", "wsl", "ssh"))\n',
     "", ("case_d5_r7_wrapper", "case_d5_r7_wrapper_subst")),
    ("R7-git git's runners read as clear",
     '_GIT_RUNNERS = {"bisect": ("run",), "submodule": ("foreach",), "rebase": ("--exec", "-x")}\n',
     "_GIT_RUNNERS = {}\n", ("case_d5_r7_git_runs",)),
    ("R7-git-any a runner's trigger word read under any git subcommand",
     "        triggers = _GIT_RUNNERS.get(words[split], ())\n",
     '        triggers = ("run", "foreach", "--exec", "-x")\n', ("case_d5_r7_git_runs_clear",)),
    ("R7-docker docker run and exec read as clear",
     '_DOCKER_RUNS = frozenset(("run", "exec"))\n', "_DOCKER_RUNS = frozenset()\n",
     ("case_d5_r7_docker",)),
    ("R7-docker-any every docker subcommand read as running a command",
     '        return [("after", runs[0] + 1)] if runs else end\n', '        return [("after", 0)]\n',
     ("case_d5_r7_docker_clear",)),
    ("R7-pwsh pwsh's short forms of -Command and -EncodedCommand read as clear",
     "    return name in _PS_SHELLS and len(low) > 1 and any(\n", "    return False and any(\n",
     ("case_d5_r7_pwsh", "case_d5_r7_pwsh_subst")),
    ("R7-pwsh-bash pwsh's short forms read for bash too (`bash -e` is errexit)",
     "    return name in _PS_SHELLS and len(low) > 1 and any(\n",
     "    return len(low) > 1 and any(\n", ("case_d5_r7_pwsh_clear",)),
    # an interpreter given a script whose name may expand.
    ("R7-script an interpreter's script read as an argument",
     "    if name in SCRIPT_HEADS:\n", "    if False:\n",
     ("case_d5_r7_script", "case_d5_r7_script_subst")),
    ("R7-script-solid a quoted script path with a spelled name read as one that may expand",
     "            best = min(best, at if _name_unseen(info, at) else count)\n",
     "            best = min(best, at if info.next_unsure[at] == at else count)\n",
     ("case_d5_r7_script_clear",)),
    ("R7-script-value an option's value read as the script",
     "        if _script_flag(kind, word, _SCRIPT_VALUE[kind]):\n", "        if False:\n",
     ("case_d5_r7_script",)),
    ("R7-script-option an interpreter's option that may expand read as no script",
     '        if unsure(i):\n            return [("after", i)]\n', "",
     ("case_d5_r7_script_option",)),
    ("R7-script-value-unseen an option's value that may expand stepped over",
     '            if i + 1 < len(words) and unsure(i + 1):\n                return [("after", i + 1)]\n',
     "", ("case_d5_r7_script_value",)),
    # --- review 8 (fix round 6) ---
    ("R8-1 a terraform head behind a PowerShell . loses the unknown head's doubt",
     "    return _first_worst(readings + _dot_doubted(info))\n",
     "    return _first_worst(readings)\n", ("case_d6_r8_1_dot_tf",)),
    ("R8-11 a terraform head not asked for the words that may be git",
     "        readings += [info.doubted_git(start)]\n", "        pass\n",
     ("case_d6_r8_11_tf_git",)),
    ("R8-11-other the other commands of a terraform head's segment not read",
     ("    other = _other_names(info)\n",
      "        readings += _start_readings(segment[\"words\"], quoted, segment[\"quiet\"])\n"),
     ("    other = count\n", ""), ("case_d6_r8_11_tf_other",)),
    ("R8-3 a program prefix read only as spelled",
     "        named = heads if self.ctx.spelled else _renamed_heads(heads, self.ctx)\n",
     "        named = heads\n",
     ("case_d6_r8_3_path", "case_d6_r8_3_exe", "case_d6_r8_3_case", "case_d6_r8_3_tf",
      "case_d6_r8_3_name", "case_d6_r8_3_new_heads", "case_d6_r8_3_raw")),
    ("R8-3-kept the reading a path-spelled prefix had as an unknown head dropped",
     "        reading = _kept_reading(_judge_info(spelled, start), reading)\n", "        pass\n",
     ("case_d6_r8_3_kept",)),
    ("R8-3-subst a path-spelled prefix inside a substitution read as its command",
     "        if name in _PROGRAM_PREFIXES and word not in HEAD_PREFIXES and not _unseen(word):\n",
     "        if False:\n", ("case_d6_r8_3_subst",)),
    ("R8-2 the listed heads not read past a PowerShell assignment",
     "    if best >= count and info.ctx.splat and _ps_assigned(info, head):\n",
     "    if False:\n",
     ("case_d6_r8_2_job", "case_d6_r8_2_script", "case_d6_r8_2_wrapper", "case_d6_r8_2_docker",
      "case_d6_r8_2_pwsh", "case_d6_r8_2_find", "case_d6_r8_2_git", "case_d6_r8_2_prefix",
      "case_d6_r8_2_dot", "case_d6_r8_2_chain", "case_d6_r8_2_typed", "case_d6_r8_2_plus",
      "case_d6_r8_2_glued")),
    ("R8-2-chain an assignment from an assignment not stepped over",
     "            if _ps_assigned(info, index):\n                at = index\n"
     "                continue\n            called = value == \".\"\n",
     "            called = value == \".\"\n", ("case_d6_r8_2_chain",)),
    ("R8-2-dot a . after the assignment's operator not read as a call",
     "            called = value == \".\"\n", "            called = False\n",
     ("case_d6_r8_2_dot",)),
    ("R8-2-prefix a program prefix after the operator not stepped over",
     "                best = min(best, _unseen_name_at(info, found[0]))\n",
     "                pass\n", ("case_d6_r8_2_prefix",)),
    ("R8-2-glued a command glued to the assignment's operator not read",
     "                return _after_head(info, at, at, _head_name(value)) if value else count\n",
     "                return count\n", ("case_d6_r8_2_glued",)),
    ("R8-2-hit the command a PowerShell assignment assigns from not judged",
     "        readings.append(_ps_assigned_reading(info, found[0]))\n", "        pass\n",
     ("case_d6_r8_2_hit",)),
    ("R8-2-string a quoted value after a PowerShell assignment judged as a command",
     "        if (_quoted_in(ctx.quoted, told, told + 1) or _quoted_in(ctx.solid, told, told + 1)\n"
     "                or _unseen(value) or _quoted_in(ctx.loose, told, told + 1)):\n",
     "        if False:\n", ("case_d6_r8_2_string",)),
    ("R8-2-name an assigned value's unreadable name reported as a command's",
     "        return reading if reading[0] == HIT or _named(reading[1])[1] is not None else _CLEAR\n",
     "        return reading\n", ("case_d6_r8_2_clear",)),
    ("R8-4 git's runner options matched only as spelled",
     "    return crew_gitallow._option_hit(word, trigger)\n",
     "    return word == trigger or word.startswith(trigger + \"=\")\n",
     ("case_d6_r8_4_abbrev", "case_d6_r8_4_bundle", "case_d6_r8_4_subst")),
    ("R8-4-glued -x glued to its command not read",
     "    return crew_gitallow._option_hit(word, trigger)\n",
     "    return word == trigger or (trigger.startswith(\"--\") and word.startswith(\"--\")\n"
     "                               and trigger.startswith(word.split(\"=\")[0]))\n",
     ("case_d6_r8_4_glued", "case_d6_r8_4_bundle")),
    ("R8-5 a bundle that holds o not read as taking a value",
     "        return word in flags or (kind == \"bash\" and _bundled(word, \"o\", \"-+\"))\n",
     "        return word in flags\n", ("case_d6_r8_5_bundle", "case_d6_r8_5_subst")),
    ("R8-5-any every bundle read as taking a value",
     "    return word[:1] in signs and body.isascii() and body.isalpha() and letter in body\n",
     "    return word[:1] in signs and body.isascii() and body.isalpha()\n",
     ("case_d6_r8_5_clear", "case_d6_r8_12_clear")),
    ("R8-6 pwsh's / and -- parameters not read as a string flag",
     "    low = _ps_param(word).lower()\n", "    low = word.lower()\n",
     ("case_d6_r8_6_slash", "case_d6_r8_6_dash", "case_d6_r8_6_subst")),
    ("R8-6-file pwsh's /File and --file not read as -File",
     "        word = _ps_param(words[i]) if kind == \"pwsh\" else words[i]\n",
     "        word = words[i]\n", ("case_d6_r8_6_file",)),
    ("R8-6-path a path read as a pwsh parameter",
     "    if word[:1] == \"/\" and word[1:].isascii() and word[1:].isalpha():\n",
     "    if word[:1] == \"/\":\n", ("case_d6_r8_6_clear",)),
    ("R8-7-reading the command a block-start . calls not judged",
     "        readings += [_dot_reading(segment[\"words\"], quoted, low, high)\n"
     "                     for low, high in segment[\"dots\"]]\n", "",
     ("case_d6_r8_7_hit", "case_d6_r8_7_hit_tf", "case_d6_r8_7_next", "case_d6_r8_7_open")),
    ("R8-7-subexpr a . behind $( or @( or a cast calls no command",
     "    if token.endswith((\"(.\", \"{.\")):\n        return True, False\n", "",
     ("case_d6_r8_7_subexpr",)),
    ("R8-7-return a . after return or throw calls no command",
     ("    returned = len(out) > 1 and out[-2].lower() in _PS_RETURNS\n",
      "    elif heads[1:2] == [\".\"]:\n"),
     ("    returned = False\n", "    elif False:\n"),
     ("case_d6_r8_7_return", "case_d6_r8_7_return_hit")),
    ("R8-7-glued a . glued to a name that may expand inside a sub-expression not read",
     "    return False, _ps_inner_dotted(word)\n", "    return False, False\n",
     ("case_d6_r8_7_subexpr_glued",)),
    ("R8-7-end the command a . calls read on past the end of its block",
     "                elif dot_at >= 0 and low < dot_depth:\n", "                elif False:\n",
     ("case_d6_r8_7_end",)),
    ("R8-7-next the command a . calls dropped at the next .",
     "                        if len(out) - 1 > dot_at >= 0:\n"
     "                            dots.append((dot_at, len(out) - 1))\n", "",
     ("case_d6_r8_7_next",)),
    ("R8-7-open the command a . calls dropped where its block does not close",
     "    if len(out) > dot_at >= 0:\n        dots.append((dot_at, len(out)))\n", "",
     ("case_d6_r8_7_open",)),
    ("R8-7-dots each . call judged over the rest of the segment (quadratic)",
     "    return _judge_words([\".\"] + words[low:high], 0, _sub_context(ctx, low, high, low - 1))\n",
     "    return _judge_words([\".\"] + words[low:], 0,\n"
     "                        _sub_context(ctx, low, len(words), low - 1))\n",
     ("case_long_powershell_dot_calls_are_linear",)),
    ("R8-8 the word after -exec inside a substitution not read as a head",
     "            elif kind == \"name\" and _run_head(raw_at, expands_after, j + 1 + i, True):\n",
     "            elif False:\n", ("case_d6_r8_8_exec",)),
    ("R8-8-nested a head after -exec inside a substitution walked again",
     "            if nested:\n                return expands_after(j)\n", "",
     ("case_d6_r8_8_find",)),
    ("R8-9 python under a versioned name not read as an interpreter",
     ("    name = _interpreter(name)\n",
      "        if not last and _interpreter(name) in _LATER_HEADS:\n"),
     ("    pass\n", "        if not last and name in _LATER_HEADS:\n"),
     ("case_d6_r8_9_python", "case_d6_r8_9_subst")),
    ("R8-9-any every name that starts like python read as an interpreter",
     "        if name.startswith(stem) and name != stem and not name[len(stem):].strip(\"0123456789.\"):\n",
     "        if name.startswith(stem) and name != stem:\n", ("case_d6_r8_9_clear",)),
    ("R8-9-shells the other shells not read",
     "_MORE_SHELLS = frozenset((\"ash\", \"mksh\", \"ksh93\", \"rbash\", \"fish\", \"csh\", \"tcsh\"))\n",
     "_MORE_SHELLS = frozenset()\n",
     ("case_d6_r8_9_shell", "case_d6_r8_9_string", "case_d6_r8_9_subst_shell")),
    ("R8-10 a trigger word spelled with a quote or an escape not read",
     "        best = min(best, _later_best(info, head, name, joined))\n", "        pass\n",
     ("case_d6_r8_10_find", "case_d6_r8_10_git", "case_d6_r8_10_docker")),
    ("R8-10-subst a quoted trigger word inside a substitution not read",
     "        readings.append([_joined(word) for word in words])\n", "        pass\n",
     ("case_d6_r8_10_subst",)),
    ("R8-12 a bundle that holds c not read as giving a shell its command",
     "    if _STRING_FLAG_RE.fullmatch(word) or (name not in _PS_SHELLS and _bundled(word, \"c\")):\n",
     "    if _STRING_FLAG_RE.fullmatch(word):\n", ("case_d6_r8_12_bundle",)),
    ("R8-12-pwsh a pwsh parameter that holds a c read as a bundle",
     "    if _STRING_FLAG_RE.fullmatch(word) or (name not in _PS_SHELLS and _bundled(word, \"c\")):\n",
     "    if _STRING_FLAG_RE.fullmatch(word) or _bundled(word, \"c\"):\n",
     ("case_d6_r8_12_clear",)),
    # `_later_unseen`'s branches one by one, the `-exec find` branch and docker's cap.
    ("R8-later-cut a substituted head's words past the cap read as clear",
     "                if cut and expands_after(j + len(words)):\n                    return True\n",
     "                pass\n", ("case_cnt_many_words_in_a_substituted_find",)),
    ("R8-later-after only the word at a runner's index read inside a substitution",
     "            elif kind == \"after\" or (kind == \"name\" and _head_name(words[i]) in (\n"
     "                    HEAD_PREFIXES | WRAPPER_HEADS)):\n",
     "            elif kind == \"name\" and _head_name(words[i]) in (\n"
     "                    HEAD_PREFIXES | WRAPPER_HEADS):\n", ("case_d6_r8_later_after",)),
    ("R8-later-prefix a prefix after -exec inside a substitution read as the command",
     "            elif kind == \"after\" or (kind == \"name\" and _head_name(words[i]) in (\n"
     "                    HEAD_PREFIXES | WRAPPER_HEADS)):\n",
     "            elif kind == \"after\":\n", ("case_d6_r8_later_prefix",)),
    ("R8-later-script a substituted interpreter's script that may expand not read",
     "            elif _unseen(words[i]):\n                return True\n", "",
     ("case_d6_r8_later_script",)),
    ("R8-exec-find a find after -exec walked again",
     "            if found is not None and found[1] == \"find\":\n"
     "                best = min(best, info.next_unsure[at])  # `-exec find ...`: not walked again\n"
     "            elif found is not None:\n",
     "            if found is not None:\n", ("case_d6_r8_exec_find",)),
    ("R8-docker-cap docker's words past the cap read as clear",
     "        return [(\"after\", runs[0] + 1)] if runs else end\n",
     "        return [(\"after\", runs[0] + 1)] if runs else []\n",
     ("case_cnt_many_words_before_docker_run",)),
    ("R6-misread-tf a terraform head found through a misread word drops the written head",
     "        reading = _kept_reading(_coproc_kept(info, start, _state_head(info, start)), reading)\n",
     "        pass\n", ("case_d6_r6_misread_tf",)),
    ("R6-pwsh-dashdash a pwsh --name not read as the -name the string-flag pattern takes",
     "    if name in _PS_SHELLS and _STRING_FLAG_RE.fullmatch(low):\n", "    if False:\n",
     ("case_d6_r6_pwsh_dashdash",)),
    # Review 9 (fix round 7).
    ("R9-B1 the commands a bash segment starts after its head not judged",
     "        readings += _start_readings(segment[\"words\"], quoted, segment[\"quiet\"])\n", "",
     ("case_d7_r9_b1_hit", "case_d7_r9_b1_compound")),
    ("R9-B1-linear each start judged over the rest of the segment (quadratic)",
     "            for low, high in zip(starts, starts[1:] + [count])]\n",
     "            for low, high in zip(starts, [count] * len(starts))]\n",
     ("case_long_review_9_readings_are_linear",)),
    ("R9-B2 return, throw or exit before a bareword not read as calling it",
     "    elif len(heads) > 1 and _ps_bareword(heads[1], 1, ctx):\n"
     "        out = [\"!\"] + list(heads[1:])\n", "",
     ("case_d7_r9_b2_hit", "case_d7_r9_b2_cnt")),
    ("R9-B2-values a word the raw pass saw start as a value read as a command's name",
     "    return at is None or not (_quoted_in(ctx.values, at, at + 1)\n",
     "    return at is None or not (False\n", ("case_d7_r9_b2_value",)),
    ("R9-B2-start no first character read as a value's",
     "_PS_VALUE_START = frozenset(", "_PS_VALUE_START = frozenset() and frozenset(",
     ("case_d7_r9_b2_clear", "case_d7_r9_f2_clear")),
    ("R9-F1 exit not read as return is",
     "_PS_RETURNS = frozenset((\"return\", \"throw\", \"exit\"))\n",
     "_PS_RETURNS = frozenset((\"return\", \"throw\"))\n", ("case_d7_r9_f1",)),
    ("R9-F2 the pipelines PowerShell brackets open not judged",
     "        readings += [_paren_reading(segment[\"words\"], quoted, low, high, name)\n"
     "                     for low, high, name in segment[\"parens\"]]\n", "",
     ("case_d7_r9_f2_cnt", "case_d7_r9_f2_hit", "case_d7_r9_f2_spaced",
      "case_d7_r9_b2_glued")),
    ("R9-F2-value a bracket's first word that is a value judged as a command",
     "    if not _ps_bareword(words[low], 0, sub):\n",
     "    if False:\n", ("case_d7_r9_f2_clear",)),
    ("R9-F2-loose a bracket standing alone keeps the name it opens unread",
     "    sub = sub._replace(loose=sub.loose[1:] if sub.loose[:1] == (0,) else sub.loose,\n",
     "    sub = sub._replace(loose=sub.loose,\n", ("case_d7_r9_f2_spaced",)),
    ("R9-F2-values a bracket standing alone makes the name it opens a value",
     "                       values=sub.values[1:] if sub.values[:1] == (0,) else sub.values)\n",
     "                       values=sub.values)\n", ("case_d7_r9_f2_spaced",)),
    ("R9-F2-end a pipeline read on past the bracket that closes it",
     "                if par_at >= 0 and low < par_depth:\n", "                if False:\n",
     ("case_d7_r9_f2_end",)),
    ("R9-F2-linear each pipeline judged over the rest of the segment (quadratic)",
     ("        return _judge_words([name] + words[low + 1:high], 0,\n"
      "                            _sub_context(ctx, low + 1, high, low))\n"),
     ("        return _judge_words([name] + words[low + 1:], 0,\n"
      "                            _sub_context(ctx, low + 1, len(words), low))\n"),
     ("case_long_review_9_readings_are_linear",)),
    ("R9-F3 the command after a terraform head's substitution not read",
     "    other = min(other, _unseen_name_at(info, head))\n", "", ("case_d7_r9_f3",)),
    ("R9-F4 a python bundle that ends in a value letter not read as taking the next word",
     "                                 and letters[:1] == [len(body) - 1])\n",
     "                                 and False)\n", ("case_d7_r9_f4",)),
    ("R9-F4-any every python bundle that holds a value letter read as taking the next word",
     "                                 and letters[:1] == [len(body) - 1])\n",
     "                                 and bool(letters))\n", ("case_d7_r9_f4_clear",)),
    ("R9-N1 the reading without a glued brace's mark not made",
     "        readings += [_dot_reading(segment[\"words\"], quoted, low, high, True)\n"
     "                     for low, high in segment[\"dots\"] if high in segment[\"braced\"]]\n",
     "", ("case_d7_r9_n1",)),
    ("R9-N1-over a glued brace's mark dropped from the only reading",
     "                     for low, high in segment[\"dots\"]]\n",
     "                     for low, high in segment[\"dots\"] if high not in segment[\"braced\"]]\n",
     ("case_d7_r9_n1_over",)),
    # Review 10 (fix round 8).
    ("R10-1 a start after text glued to a closing ) not recorded",
     "                    if closed:\n                        # Review 10, item 1",
     "                    if False:\n                        # Review 10, item 1",
     ("case_d8_r10_1_hit", "case_d8_r10_1_cnt")),
    ("R10-1-carry the marks of the ( left open not carried to the next piece",
     "            [] if commented else opens)\n", "            [])\n",
     ("case_d8_r10_1_hit",)),
    ("R10-1-assign += and a[i]= not read as assignments",
     '_PREFIX_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\\[[^\\]]*\\])?\\+?=", re.S)\n',
     '_PREFIX_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=", re.S)\n',
     ("case_d8_r10_4_clear",)),
    ("R10-2 a PowerShell argument's ( not read as opening a pipeline",
     '    argument = token[:1] not in "$@[(" + _QUOTES\n', "    argument = False\n",
     ("case_d8_r10_2_hit",)),
    ("R10-2-ops a PowerShell ( after an operator, . or : not read as opening a pipeline",
     '_PS_OPENS_AFTER = frozenset("$@]=(,!{" + "+-*/%.:;|&<>")\n',
     '_PS_OPENS_AFTER = frozenset("$@]=(,!{")\n', ("case_d8_r10_2_ops",)),
    ("R10-2-kept a new opener ends the pipeline review 9's opener began",
     "                    elif kept_at < 0 <= par_at:\n"
     "                        kept_at, kept_depth, kept_name = par_at, par_depth, par_name\n",
     "", ("case_d8_r10_2_kept",)),
    ("R10-2-below a strong opener beneath a new one in the same token not read",
     "        out[:0] = [(token[at:].strip(_STRIP), inside, False) for at, inside, _w in below[-1:]]\n",
     "        out[:0] = []\n", ("case_d8_r10_2_kept",)),
    ("R10-3 the function keyword's body not read as a command",
     "                    starts.append(2)  # review 10, item 3: `function f { git ...; }`\n",
     "                    pass\n", ("case_d8_r10_3_hit",)),
    ("R10-3-split the function keyword's start splits a command another start began",
     '                elif len(out) == 2 and raws[0] == "function" and word and not starts:\n',
     '                elif len(out) == 2 and raws[0] == "function" and word:\n',
     ("case_d8_r10_3_hit",)),
    ("R10-4-open every plainly spelled name read as running none of its later words",
     "    return _SPELLED_RE.fullmatch(word) is None or _head_name(word) not in _RUNS_NONE\n",
     "    return _SPELLED_RE.fullmatch(word) is None\n", ("case_d8_r10_4_runs",)),
    ("R10-4 a start after a substitution whose command runs no later word read anyway",
     "                        quiet.append(len(out))\n", "                        pass\n",
     ("case_d8_r10_4_clear",)),
    ("R10-4-none no first word read as running none of its later words",
     "    return _SPELLED_RE.fullmatch(word) is None or _head_name(word) not in _RUNS_NONE\n",
     "    return True\n", ("case_d8_r10_4_clear",)),
    ("R10-4-lead the command a substitution stood in not read on past it",
     "                    lead = False  # the command the substitution stood in goes on\n",
     "                    pass\n", ("case_d8_r10_4_clear",)),
    ("R10-4-reset a start does not begin a new command's first word",
     "                    lead = None  # a new command starts\n", "                    pass\n",
     ("case_d8_r10_4_runs",)),
    # Review 11 (fix round 9).
    ("R11-1-param a ( that opens no command pushed with its command's mark",
     "            opens.append(mark if at == 0 or text[at - 1] in _OPENS_AFTER else mark or None)\n",
     "            opens.append(mark)\n", ("case_d9_r11_1_param",)),
    ("R11-1-case a case word leaves the marks of the ( left open in place",
     "                if opens and _CASE_WORD_RE.search(token):\n",
     "                if False:\n", ("case_d9_r11_1_case",)),
    ("R11-2-open a start quiet with a quote left open where the piece ends",
     '            "parens": parens, "quiet": [] if any(spans) else quiet,\n',
     '            "parens": parens, "quiet": quiet,\n', ("case_d9_r11_2_cnt",)),
    ("R11-2-disagree a start quiet where the quote readings disagree at its )",
     "                    if closed is False and not disagree:\n",
     "                    if closed is False:\n", ("case_d9_r11_2_disagree",)),
    ("R12-param a ( that opens no command drops a mark that runs its later words",
     "            opens.append(mark if at == 0 or text[at - 1] in _OPENS_AFTER else mark or None)\n",
     "            opens.append(mark if at == 0 or text[at - 1] in _OPENS_AFTER else None)\n",
     ("case_d9_r12_param",)),
    ("R12-case a case word drops a mark that runs its later words",
     "                    opens[:] = [held or None for held in opens]\n",
     "                    opens[:] = [None] * len(opens)\n", ("case_d9_r12_case",)),
)


def _variant(old, new):
    """The module with `old` replaced by `new`. Tuples are several edits
    applied as one mutation (review 5, (c): checks that overlap have no
    single-edit control)."""
    text = source()
    edits = list(zip(old, new)) if isinstance(old, tuple) else [(old, new)]
    for before, after in edits:
        assert text.count(before) == 1, f"mutation target moved: {before!r}"
        text = text.replace(before, after)
    name = "crew_oneway_mutant"
    module = types.ModuleType(name)
    module.__file__ = MODULE
    sys.modules[name] = module
    try:
        exec(compile(text, name, "exec"), module.__dict__)  # pylint: disable=exec-used
    finally:
        sys.modules.pop(name, None)
    return module


def _timed(names):
    """The wallclock mark when any of `names` times a growth (`TIMED_CASES`)."""
    return [pytest.mark.wallclock] if TIMED_CASES.intersection(names) else []


@pytest.mark.parametrize("name", [pytest.param(n, marks=_timed([n])) for n in
                                  sorted(n for n in globals() if n.startswith("case_"))])
def test_every_case_is_green_on_the_real_module(name):
    globals()[name](crew_oneway)


def _growth_callers():
    """Every test or case in this file whose body times a growth."""
    with open(ME, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    timing = {"assert_linear", "assert_grows_linearly", "_growth"}
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name not in timing and any(
                isinstance(sub, ast.Name) and sub.id in timing for sub in ast.walk(node)):
            found[node.name] = node
    return found


def test_every_growth_check_is_wallclock():
    """Fix round 6: a growth ratio is a wall-clock measurement, and 16 xdist
    workers beside it pushed linear rows past GROWTH_LIMIT on CI. Every test
    that times one is marked wallclock (a case through `TIMED_CASES`), and
    CI's serial step runs that set, so none is dropped."""
    callers = _growth_callers()
    cases = {name for name in callers if name.startswith("case_")}
    assert cases == TIMED_CASES
    for name, node in callers.items():
        if name.startswith("test_"):
            marks = [ast.unparse(dec) for dec in node.decorator_list]
            assert "pytest.mark.wallclock" in marks, name
    workflow = os.path.join(os.path.dirname(os.path.dirname(PLUGIN)), ".github", "workflows",
                            "pytest-crew.yml")
    with open(workflow, encoding="utf-8") as handle:
        text = handle.read()
    assert "run: pytest plugin/crew/tests/ -m wallclock -v" in text
    assert "python -m pytest plugin/crew/tests -m wallclock -v" in text


def test_a_timed_mutation_runs_in_the_wallclock_set():
    marked = {m[0] for m in MUTATIONS if _timed(m[3])}
    assert "C14 the git word window removed (quadratic)" in marked
    assert "C-owned the own lists rescanned at every delete (quadratic)" in marked


@pytest.mark.parametrize("label,old,new,cases",
                         [pytest.param(*m, marks=_timed(m[3])) for m in MUTATIONS],
                         ids=[m[0] for m in MUTATIONS])
def test_a_weakened_tripwire_is_caught(label, old, new, cases):
    mutant = _variant(old, new)
    for name in cases:
        try:
            globals()[name](mutant)
        except AssertionError as red:
            # red for the reason the case asserts, not a crash. Printed so a
            # run with `-rP` records which assertion each row fails on.
            print(f"{label} | {name} | {str(red)[:160]!r}")
            continue
        pytest.fail(f"{label}: {name} stayed green against the mutant")


def test_r3_leaves_the_plain_unknown_option_row_a_hit():
    """What separates R3 from R2: dropping `exec` keeps `--unknown-flag state rm x`."""
    mutant = _variant('SWALLOWABLE_UNWRAPS = frozenset(("exec",))',
                      "SWALLOWABLE_UNWRAPS = frozenset()")
    assert_hit(mutant, "terragrunt --unknown-flag state rm x", "tf-state-write")


def test_r4_leaves_every_skip_options_row_green():
    """What separates R4 from R3: the alternates are found, then judged wrongly."""
    mutant = _variant("        readings[at] = _reading(scan, head, at)\n",
                      "        readings[at] = _table(scan, at)\n")
    for args, expected in SKIP_ROWS:
        assert mutant.skip_options(args, 0) == expected  # pylint: disable=no-member
