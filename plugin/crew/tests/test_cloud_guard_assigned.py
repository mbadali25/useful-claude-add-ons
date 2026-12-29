"""CLDDEV-387: the cloud guard judges a PowerShell call that is assigned to a
variable or dot-sourced, and reads past the value of `aws --cli-error-format`.

Python driver only: the wrappers are `test_cloud_guard.py`'s subject. Nothing
here runs aws, az, psql, gh or PowerShell -- the guard only reads command text.
"""
# pylint: disable=protected-access
import os
import sys

import pytest

import test_cloud_guard as base

import cloud_assign_mutations

sys.path.insert(0, base._SCRIPTS)
import cloud_guard  # noqa: E402  pylint: disable=wrong-import-position

PS = "PowerShell"
FORMS = (
    "$x = {}", "$x={}", "$x ={}", "$x= {}", "$env:X = {}", "$x += {}", "[string]$x = {}",
    "[string] $x = {}", "$a = $b = {}", "$a=$b={}", "$script:x = {}", "$null = {}", "$x = & {}",
    "$x = . {}", ". {}", "if ($t) {{ $x = {} }}", "$y = ($x = {})", "Get-Date; $x = {} | Out-String",
)
CALLS = (
    ("cloudDestructive", "aws ec2 terminate-instances --instance-ids i-1"),
    ("cloudDestructive", "az group delete -n rg"),
    ("cloudDestructive", "Remove-AzResourceGroup -Name rg"),
    ("cloudDestructive", "Remove-S3Object -BucketName b -Key k"),
    ("sqlDestructive", "psql -c 'DROP TABLE t'"),
    ("adminMerge", "gh pr merge 1 --admin"),
)
BLOCK = [(form.format(call), rule) for rule, call in CALLS for form in FORMS]
BLOCK += [(command, "cloudDestructive") for command in (
    "$x = aws.exe ec2 terminate-instances --instance-ids i-1",
    "$x = & 'aws' ec2 terminate-instances --instance-ids i-1",
    ". 'az' group delete -n rg",
    "$id = 'i-1'; $x = aws ec2 terminate-instances --instance-ids $id",
    "$x = aws ec2 terminate-instances --instance-ids i-1 --dry-run --no-dry-run",
    "$x = Remove-AzResourceGroup -Name rg -WhatIf:$false",
    "$x = Remove-AzResourceGroup -Name '-WhatIf'",
    "$x = az group delete -n rg -- --help",
    "aws --cli-error-format json ec2 terminate-instances --instance-ids i-1",
    "aws ec2 --cli-error-format json terminate-instances --instance-ids i-1",
    "$x = aws --cli-error-format json s3 rb s3://b --force",
)]
BASH_BLOCK = [
    "aws --cli-error-format json ec2 terminate-instances --instance-ids i-1",
    "aws ec2 --cli-error-format json terminate-instances --instance-ids i-1",
    "aws --cli-error-format enhanced s3 rm s3://b/k",
    "aws --cli-error-format json ec2 release-address --allocation-id a",
]

# Help, a dry run and -WhatIf of each shape; read-only calls; quoted and
# commented text; ordinary dot-sourcing; and shapes left as `main` judges them.
ALLOW = [form.format(call) for form in ("$x = {}", "$x={}", ". {}") for call in (
    "aws ec2 describe-instances",
    "aws s3 ls",
    "aws ec2 terminate-instances help",
    "aws ec2 terminate-instances --help",
    "aws ec2 terminate-instances --generate-cli-skeleton",
    "aws ec2 terminate-instances --instance-ids i-1 --dry-run",
    "aws s3 rm s3://b/k --dryrun",
    "az group list",
    "az group delete --help",
    "az group delete -h",
    "Get-AzResourceGroup",
    "Remove-AzResourceGroup -Name rg -WhatIf",
    "Remove-AzResourceGroup -Name rg -wi",
    "Remove-AzResourceGroup -?",
    "Remove-S3Object -BucketName b -Key k -WhatIf",
    "Get-S3Object -BucketName b",
    "psql -c 'SELECT 1'",
    "gh pr merge --help",
    "gh pr list",
)]
ALLOW += [
    "$x = 'aws ec2 terminate-instances --instance-ids i-1'",
    "$x = \"az group delete -n rg\"",
    "$x='aws ec2 terminate-instances'",
    "$x = 'aws' + ' ec2 terminate-instances'",
    "$x = 'Remove-AzResourceGroup'",
    "$x = \"Remove-S3Object\"",
    "$x = 'Remove-AzResourceGroup' -replace 'Remove', 'Get'",
    "'$x = aws ec2 terminate-instances'",
    "Write-Output '. az group delete -n rg'",
    "# $x = aws ec2 terminate-instances --instance-ids i-1",
    "<# . az group delete -n rg #> Get-Date",
    "$x = 1 # $y = Remove-AzResourceGroup -Name rg",
    "$x = @'\naz group delete -n rg\n'@",
    "$x = @{ aws = 'ec2 terminate-instances' }",
    "$aws = 'terminate-instances'",
    "$x = Get-Content .\\delete-list.txt",
    "$x = $y",
    "$x = 5",
    ". .\\build.ps1",
    ". .\\aws.ps1 -Action delete-stack",
    ". $PROFILE",
    ". 'C:\\tools\\az.ps1' group delete",
    ". ./scripts/helpers.ps1; $x = Get-Thing",
    ".\\aws-cleanup.ps1",
    "$x = aws --cli-error-format json ec2 describe-instances",
    "aws --cli-error-format json ec2 terminate-instances help",
    "aws --cli-error-format json ec2 terminate-instances --instance-ids i-1 --dry-run",
    "aws --cli-error-format json s3 ls",
]
BASH_ALLOW = [
    "x=$(aws ec2 describe-instances)",
    "aws --cli-error-format json ec2 describe-instances",
    "aws --cli-error-format json ec2 deregister-image help",
    "aws --cli-error-format json ec2 terminate-instances help",
    "aws --cli-error-format json ec2 terminate-instances --help",
    "echo 'aws --cli-error-format json ec2 terminate-instances'",
]


@pytest.mark.parametrize("command,rule", BLOCK)
def test_must_block(tmp_path, command, rule):
    base._block("python", tmp_path, ("", PS, command, rule))


@pytest.mark.parametrize("command", BASH_BLOCK)
def test_must_block_in_bash(tmp_path, command):
    base._block("python", tmp_path, ("", "Bash", command, "cloudDestructive"))


@pytest.mark.parametrize("command", ALLOW)
def test_must_allow(tmp_path, command):
    base._allow("python", tmp_path, ("", PS, command))


@pytest.mark.parametrize("command", BASH_ALLOW)
def test_must_allow_in_bash(tmp_path, command):
    base._allow("python", tmp_path, ("", "Bash", command))


# A question about an assigned call must not stop the second read, which finds
# the refusal that stands behind a PowerShell comment.
BEHIND = "Write-Output ${b}#; git push --force origin main"


def test_an_added_question_does_not_skip_the_second_read(tmp_path):
    config = {"guards": {"cloudGuard": "block", "cloudDestructive": "ask"}}
    command = f"$x = aws ec2 terminate-instances --instance-ids i-1\n{BEHIND}"
    base._identity("python", tmp_path, ("", PS, command, config, base.PERMISSIVE_GLOBAL, {},
                                        "deny", "forcePush"))


# An assigned read-only call adds no finding, so a pinned identity judges the
# line exactly as it did before.
def test_an_assigned_read_adds_no_identity_finding():
    for command in ("$x = aws s3 ls", "$x = az group list", ". az group list",
                    "$r = psql -c 'SELECT 1'"):
        assert cloud_guard.scan("powershell", command) == [], command


def test_every_mutation_names_one_place_in_the_guard():
    with open(os.path.join(base._SCRIPTS, "cloud_guard.py"), encoding="utf-8") as handle:
        source = handle.read()
    for label, _target, find, _replace, _test in cloud_assign_mutations.CLOUD_ASSIGN_MUTATIONS:
        assert source.count(find) == 1, label
