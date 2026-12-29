"""CLDDEV-377: AWS operations that destroy under another word than delete,
terminate or purge, and the AWS PowerShell remove cmdlets.

The must-block and must-allow rows, the identity rows, and the check that each
mutation in `cloud_ops_mutations.py` still names one place in the guard. Python
driver only: the wrappers are `test_cloud_guard.py`'s subject. Nothing here runs
aws or PowerShell -- the guard only reads the command text.
"""
# pylint: disable=protected-access
import json
import os
import sys

import pytest

import test_cloud_guard as base

import cloud_ops_mutations

sys.path.insert(0, base._SCRIPTS)
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position

CMDLETS = (
    "Remove-S3Object", "Remove-S3Bucket", "Remove-EC2Instance", "Remove-EC2Volume",
    "Remove-EC2Snapshot", "Remove-EC2Address", "Unregister-EC2Image",
    "Remove-ECRImageBatch", "Remove-ECRRepository", "Request-KMSKeyDeletion",
    "Remove-RDSDBInstance", "Remove-RDSDBCluster", "Remove-DDBTable",
    "Remove-CFNStack", "Remove-LMFunction", "Remove-SECSecret")
OPERATIONS = (
    ("ecr", "batch-delete-image"), ("kms", "schedule-key-deletion"),
    ("ec2", "deregister-image"), ("ec2", "release-address"),
    ("ec2", "release-hosts"))
TOOLS = ("Bash", "PowerShell")


def _cases():
    block, allow = [], []
    for name in CMDLETS:
        ps = "PowerShell"
        block += [(ps, f"{name} -Force"), (ps, f"& '{name}' -Force"),
                  (ps, f"{name} -?; {name} -Force"),
                  (ps, f"{name} -WhatIf; {name} -Force"),
                  (ps, f"{name} -WhatIf:$false")]
        allow += [(ps, f"'{name}' | Set-Clipboard"), (ps, f"$h = @{{ '{name}' = 1 }}"),
                  (ps, f"switch ($c) {{ '{name}' {{ 1 }} }}"), (ps, f'"{name}" | Set-Clipboard'),
                  (ps, f"$a = @('{name}', 'x')"), (ps, f"$x = '{name}'"),
                  (ps, f"{name} -?"), (ps, f"{name} -Force -WhatIf")]
    for tool in TOOLS:
        for service, verb in OPERATIONS:
            real = f"aws {service} {verb}"
            block += [(tool, f"{real} --x y"), (tool, f"{real} help; {real} --x y"),
                      (tool, f"{real} --x help --no-cli-pager"),
                      (tool, f"{real} --generate-cli-skeleton; {real} --x y")]
            allow += [(tool, f"{real} help"), (tool, f"{real} help --no-cli-pager"),
                      (tool, f"{real} help --region us-east-1"),
                      (tool, f"{real} --generate-cli-skeleton")]
        block.append((tool, "aws --region eu-west-1 ec2 release-address --allocation-id a"))
        allow += [(tool, command) for command in (
            "aws ecr describe-images --repository-name r", "aws ecr batch-get-image --repository-name r",
            "aws kms describe-key --key-id k", "aws kms cancel-key-deletion --key-id k",
            "aws ec2 describe-addresses",
            "aws elbv2 deregister-targets --target-group-arn a --targets Id=i",
            "aws ec2 deregister-image --image-id ami-1 --dry-run")]
    block += [("Bash", "cat ids | xargs -n1 aws ec2 deregister-image --image-id"),
              ("Bash", "aws ec2 deregister-image --image-id help")]
    # Each of these hands `-WhatIf` or `-?` over as a value, or is not one, and removes.
    block += [("PowerShell", command) for command in (
        "Remove-S3Object -Key: -WhatIf", "Remove-S3Object -Key a, -WhatIf",
        "Remove-S3Object -- -WhatIf", "Remove-S3Object --% -WhatIf",
        "Remove-S3Object \u2013- -WhatIf", "Remove-S3Object -Key '-WhatIf'",
        "Remove-S3Object -Key (Get-Key -WhatIf)", "Remove-S3Object -WhatIf:$false -WhatIf",
        "Remove-S3Object -Key: -?", "Remove-S3Object -Key '-?'", "Remove-S3Object -- -?",
        "$r=&'Remove-S3Object' -Force", "Write-Output (& 'Remove-S3Object' -Force)",
        "if ($t) { & 'Remove-S3Object' -Force }", "Remove`-S3Object -Force",
        "'x' | Remove-S3Object -Force", "Get-S3Object -BucketName b | Remove-S3Object -Force")]
    # A valued parameter straight before `-WhatIf` is an error: nothing runs.
    allow += [("PowerShell", command) for command in (
        "Remove-S3Object -BucketName b -Key -WhatIf",
        "Remove-S3Bucket -BucketName b -DeleteBucketContent -WhatIf",
        "Remove-ECRRepository -RepositoryName r -IgnoreExistingImages -WhatIf",
        "Remove-RDSDBInstance -DBInstanceIdentifier d -SkipFinalSnapshot $true -WhatIf",
        "Remove-RDSDBInstance -DBInstanceIdentifier d -SkipFinalSnapshot -WhatIf",
        "Request-KMSKeyDeletion -Force -?", "Get-Help Remove-EC2Instance",
        "Select-String -Path x.ps1 -Pattern Remove-S3Object", "Get-S3Object -BucketName b",
        "Remove-S3TempFolder -Path x")]
    allow.append(("Bash", "grep -rn schedule-key-deletion scripts/"))
    return block, allow


# Every unambiguous spelling PowerShell 7 binds to -WhatIf (`-wi` is its alias);
# `-w` is ambiguous and stays held.
WHATIFS = ("-wi", "-wh", "-wha", "-what", "-whati", "-whatif", "-WI", "-What")


def _whatif_cases():
    ps, block, allow = "PowerShell", [], []
    call = "Remove-S3Object -BucketName b"
    for flag in WHATIFS:
        allow += [(ps, f"{call} {flag}"), (ps, f"{call} {flag}:$true"),
                  (ps, f"{call} {flag}: $true"), (ps, f"{call} {flag}:$TRUE -Force")]
        block += [(ps, f"{call} {flag}:$false"), (ps, f"{call} {flag}: $false"),
                  (ps, f"{call} {flag}:$x"), (ps, f"{call} {flag}; {call}"),
                  (ps, f"{call} -Key: {flag}"), (ps, f"{call} -Key a, {flag}"),
                  (ps, f"{call} -- {flag}"), (ps, f"{call} -Key '{flag}'"),
                  (ps, f"{call} {flag}:$false -WhatIf"), (ps, f"{call} -WhatIf {flag}:$false")]
        # A value that only ends in a colon or comma, quoted or not, is a value.
        allow += [(ps, f"{call} -Key {value} {flag}") for value in (
            "'logs:'", '"logs:"', "logs:", "'-Key:'", "'a,'", '"a,"', "a`,", "a,''")]
        allow += [(ps, f"{call} {flag} --"), (ps, f"{call} {flag} --%")]
        # A comma outside quotes continues the list, and `-Name:` takes a value.
        block += [(ps, f"{call} -Key {value} {flag}") for value in (
            "'a',", '"a",', "(1),", "a ,", "'a','b',")]
        block += [(ps, f"{call} \u2013Key: {flag}"), (ps, f"{call} --% {flag}")]
    allow += [(ps, f"{name} -wi") for name in CMDLETS]
    block += [(ps, f"{call} -w"), (ps, f"{call} -whatever"), (ps, f"{call} -Wait")]
    return block, allow


# The CLI takes its global flags out from anywhere, so any of them may stand
# between the operation and `help`. A valued one takes the next word with it.
GLOBAL_SWITCHES = ("--no-cli-pager", "--no-paginate", "--no-verify-ssl", "--no-sign-request",
                   "--no-cli-auto-prompt", "--cli-auto-prompt", "--debug")
GLOBAL_VALUED = ("--region", "--profile", "--output", "--endpoint-url", "--query", "--color",
                 "--ca-bundle", "--cli-read-timeout", "--cli-connect-timeout",
                 "--cli-binary-format", "--cli-error-format")


def _help_cases():
    block, allow = [], []
    real = "aws ec2 deregister-image"
    flags = list(GLOBAL_SWITCHES)
    for flag in GLOBAL_VALUED:
        flags += [f"{flag} v", f"{flag}=v"]
        block += [("Bash", f"{real} {flag} help"), ("Bash", f"{real} --image-id i {flag} v help")]
    for flag in flags:
        allow += [("Bash", f"{real} {flag} help"), ("Bash", f"{real} help {flag}"),
                  ("Bash", f"{real} {flag} help --no-cli-pager")]
        block += [("Bash", f"{real} {flag} help; {real} --image-id i")]
    for service, verb in OPERATIONS:
        for tool in TOOLS:
            allow.append((tool, f"aws {service} {verb} --no-cli-pager --region us-east-1 help"))
            block.append((tool, f"aws {service} {verb} --no-cli-pager --x help"))
    block += [("Bash", f"{real} {tail}") for tail in (
        "--image-id help", "--no-cli-pager --image-id help", "--image-id i help", "help help",
        "help --image-id i", "--no-cli-pager", "--force help", "--debug i help")]
    return block, allow


# `xargs` running a script, or the input itself, is a line crew cannot read. A
# finding for an added operation inside it must not stand in for that refusal,
# whatever `cloudDestructive` says.
def _fed_cases():
    calls = [f"aws --profile dev {service} {verb} --x" for service, verb in OPERATIONS]
    wrapped = [f"cat ids | xargs -I {{}} {shell} -c '{call} {{}}'"
               for call in calls for shell in ("sh", "bash")]
    wrapped += [f"cat ids | xargs -I aws {call} aws" for call in calls]
    wrapped += [f"cat ids | xargs -I {{}} pwsh -c '{name} {{}}'" for name in CMDLETS]
    wrapped += [f"cat ids | xargs -I % sh -c '{call} %'" for call in calls]
    wrapped += [f"parallel bash -c '{call} {{}}' ::: a b" for call in calls]
    return wrapped


FED = _fed_cases()


@pytest.mark.parametrize("policy", ("block", "ask", "allow"))
@pytest.mark.parametrize("command", FED)
def test_an_unreadable_fed_line_stays_refused(tmp_path, command, policy):
    config = {"guards": {"cloudGuard": "block", "cloudDestructive": policy},
              "cloud": {"awsProfiles": ["dev"]}}
    base._identity("python", tmp_path, ("", "Bash", command, config, base.PERMISSIVE_GLOBAL,
                                        {}, "deny", "cloudGuard"))


# The same operations handed their arguments by `xargs` directly: readable, so
# the policy decides, and `block` refuses each.
FED_PLAIN = [f"cat ids | xargs -n1 aws {service} {verb} --x" for service, verb in OPERATIONS]
FED_PLAIN += [f"cat ids | xargs -I {{}} aws {service} {verb} --x {{}}" for service, verb in OPERATIONS]
FED_PLAIN += [f"cat ids | xargs -I {{}} aws {{}} {verb} --x" for _service, verb in OPERATIONS]


@pytest.mark.parametrize("command", FED_PLAIN)
def test_an_added_operation_fed_by_xargs_is_refused_under_block(tmp_path, command):
    base._block("python", tmp_path, ("", "Bash", command, "cloudDestructive"))


def _flag_cases():
    block, allow = [], []
    for tool in TOOLS:
        for service, verb in OPERATIONS:
            real = f"aws {service} {verb}"
            allow += [(tool, f"{real} --help"), (tool, f"{real} --x y --help"),
                      (tool, f"{real} --help --x y")]
            block += [(tool, f"{real} --x=--help"), (tool, f"{real} --help; {real} --x y")]
    return block, allow


BLOCK, ALLOW = _cases()
for _more in (_whatif_cases(), _help_cases(), _flag_cases()):
    BLOCK += _more[0]
    ALLOW += _more[1]


def _identity_cases():
    cases = [("cmdlet-unknown", "PowerShell", "Remove-S3Object -BucketName b -Key k",
              base.PINNED, "ask")]
    for policy in ("allow", "ask"):
        regions = {"guards": {"cloudGuard": "block", "cloudDestructive": policy},
                   "cloud": {"awsRegions": ["eu-*"]}}
        for service, verb in OPERATIONS:
            cases.append((f"region-{policy}-{verb}", "Bash",
                          f"aws --profile p --region us-east-1 {service} {verb} --x y",
                          regions, "deny"))
        cases.append((f"region-{policy}-xargs", "Bash",
                      "cat ids | xargs -n1 aws --profile p --region us-east-1 "
                      "ec2 deregister-image --image-id", regions, "deny"))
    return cases


IDENTITY = _identity_cases()


@pytest.mark.parametrize("tool,command", BLOCK)
def test_must_block(tmp_path, tool, command):
    base._block("python", tmp_path, ("", tool, command, "cloudDestructive"))


@pytest.mark.parametrize("tool,command", ALLOW)
def test_must_allow(tmp_path, tool, command):
    base._allow("python", tmp_path, ("", tool, command))


@pytest.mark.parametrize("name,tool,command,config,want", IDENTITY,
                         ids=[case[0] for case in IDENTITY])
def test_an_added_operation_is_never_judged_more_leniently(tmp_path, name, tool, command,
                                                          config, want):
    base._identity("python", tmp_path, (name, tool, command, config, base.PERMISSIVE_GLOBAL,
                                        {}, want, "cloudIdentity"))


# A question about an added operation must not stop the second read, which
# finds the refusal that stands behind a PowerShell comment.
BEHIND = "Write-Output ${b}#; git push --force origin main"


@pytest.mark.parametrize("policy", ("ask", "allow"))
@pytest.mark.parametrize("first", ("aws ec2 deregister-image --image-id ami-1",
                                   "Remove-S3Object -BucketName b -Key k"))
def test_an_added_question_does_not_skip_the_second_read(tmp_path, first, policy):
    config = {"guards": {"cloudGuard": "block", "cloudDestructive": policy}}
    base._identity("python", tmp_path, ("", "PowerShell", f"{first}\n{BEHIND}", config,
                                        base.PERMISSIVE_GLOBAL, {}, "deny", "forcePush"))


def _corpus():
    rows = set(BLOCK) | set(ALLOW) | {("Bash", command) for command in FED + FED_PLAIN}
    for table in (base.MUST_BLOCK, base.MUST_ALLOW, base.IDENTITY):
        rows |= {(row[1], row[2]) for row in table}
    for first in ("aws ec2 deregister-image --image-id a", "Remove-S3Object -Key k"):
        for other in (BEHIND, "git push --force origin main", "terraform destroy",
                      "aws s3 rb s3://b --force", "Write-Output (1)#'\ngit push -f\n# '"):
            rows |= {("PowerShell", f"{first}\n{other}"), ("Bash", f"{first}; {other}"),
                     ("PowerShell", f"{other}\n{first}")}
    return sorted(rows)


@pytest.mark.parametrize("policy", ("block", "ask", "allow"))
def test_no_command_is_judged_more_leniently_than_without_the_additions(tmp_path, monkeypatch,
                                                                       policy):
    guard = cloud_guard
    for name in [n for n in os.environ if n.startswith(("AWS_", "AZURE_", "CREW_")) or n == "CI"]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(guard.crew_config, "GLOBAL_CONFIG_PATH", str(tmp_path / "none.json"))
    repos = []
    for name, cloud in (("open", {}), ("pinned", {"awsProfiles": ["dev"], "awsRegions": ["eu-*"]})):
        (tmp_path / name / ".crew").mkdir(parents=True)
        (tmp_path / name / ".crew" / "config.json").write_text(json.dumps(
            {"guards": {"cloudGuard": "block", "cloudDestructive": policy,
                        "terraformApply": policy, "sqlDestructive": policy},
             "cloud": cloud}), encoding="utf-8")
        repos.append(str(tmp_path / name))
    modes = (("block", "default"), ("block", "bypassPermissions"), ("report", "default"))
    weaker = []
    for tool, command in _corpus():
        for root in repos:
            for mode, permission in modes:
                data = {"cwd": root, "permission_mode": permission}
                got = guard.evaluate(root, tool, command, data, mode)
                if not guard._ADDED["seen"]:
                    continue  # nothing added was read: this is the only verdict there is
                monkeypatch.setitem(guard._ADDED, "on", False)
                without = guard._evaluate_read(root, tool, command, data, mode)
                monkeypatch.setitem(guard._ADDED, "on", True)
                if guard._strictness(got) < guard._strictness(without):
                    weaker.append((tool, command, mode, permission))
    assert not weaker, weaker[:5]


def test_every_mutation_names_one_place_in_the_guard():
    with open(os.path.join(base._SCRIPTS, "cloud_guard.py"), encoding="utf-8") as handle:
        source = handle.read()
    for label, _target, find, _replace, _test in cloud_ops_mutations.CLOUD_OPS_MUTATIONS:
        assert source.count(find) == 1, label
