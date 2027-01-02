"""A PowerShell process listing that names terraform in its filter runs nothing of that family.

Every command is judged as text and never run."""
import pytest

import cloud_guard
import context  # noqa: F401  pylint: disable=unused-import

LIST = "Get-Process | Where-Object { $_.ProcessName -match 'terraform|tofu' }"


def decision(root, command, tool="PowerShell"):
    return cloud_guard.evaluate(str(root), tool, command, {"cwd": str(root)}, "block")["decision"]


@pytest.mark.parametrize("command", [
    pytest.param(f"{LIST} | Select-Object Id, ProcessName, StartTime, Path | Format-List", id="as-hit"),
    pytest.param(LIST, id="filter-only"),
    pytest.param("gps | ? { $_.Name -like 'terraform*' } | select Id | ft", id="aliases"),
])
def test_listing_is_allowed(tmp_path, command):
    assert decision(tmp_path, command) == "allow"


@pytest.mark.parametrize("command", [
    pytest.param(f"{LIST}; terraform apply", id="apply-after"),
    pytest.param(f"{LIST}\nterraform apply", id="apply-on-the-next-line"),
    pytest.param(f"terraform apply; {LIST}", id="apply-before"),
    pytest.param(f"{LIST} | ForEach-Object {{ terraform apply }}", id="apply-per-process"),
    pytest.param(f"{LIST} | Select-Object @{{n='a';e={{terraform destroy}}}}", id="apply-in-a-property"),
    pytest.param("Get-Process | Where-Object { $_.ProcessName -match 'a' -or (terraform apply) }", id="in-filter"),
    pytest.param("Get-Process | Where-Object { $_.ProcessName -match \"$(terraform apply)\" }", id="expanded"),
    pytest.param("Get-Process | Where-Object { $_.ProcessName -match 'a' }; & 'terraform' apply -x 'b' }",
                 id="quote-closed-early"),
    pytest.param("Get-Process | Where-Object { $_.ProcessName -match 'a\u2019; terraform apply; \u2018' }",
                 id="typographic-quotes"),
    pytest.param("Get-Process | Where-Object { & $_.Path apply -auto-approve -match 'terraform' }", id="runs-the-path"),
    pytest.param(f"{LIST} # x\nterraform apply", id="comment-then-apply"),
    pytest.param(f"{LIST}\rterraform apply", id="bare-cr-then-apply"),
    pytest.param(f"{LIST} <# x #>; terraform destroy", id="block-comment-then-destroy"),
    pytest.param(f"@'\n{LIST}\n'@ | Invoke-Expression; terraform apply", id="here-string"),
    # Refused only because the allowance ends where the listing ends: the rest of the guard passes these once the
    # pattern covers them, so a wider pattern shows here.
    pytest.param(f"{LIST} | Stop-Process -Force", id="stops-the-processes"),
    pytest.param(f"{LIST} > terraform.tfstate", id="redirected-over-state"),
    pytest.param(f"{LIST} | Out-File x", id="written-to-a-file"),
    pytest.param(f"{LIST} | select Path | iex", id="path-run"),
])
def test_look_alike_is_still_refused(tmp_path, command):
    assert decision(tmp_path, command) != "allow"


@pytest.mark.parametrize("command", [
    pytest.param(f'pwsh -c "{LIST}"', id="bash-to-pwsh"),
    pytest.param("pwsh -c \"Get-Process | Where-Object { $_.Name -eq 'x' }; terraform apply\"", id="apply-inside"),
])
def test_the_allowance_is_powershell_tool_only(tmp_path, command):
    assert decision(tmp_path, command, "Bash") != "allow"


# A line that gives one of the listing's own names a new meaning is not the listing: the allowance matches the whole
# text only. Most of these name no terraform command beside the filter, so a pattern that skips a leading or trailing
# statement shows here.
NAMED = "gps | where { $_.Name -eq 'terraform' } | select Id"


@pytest.mark.parametrize("command", [
    pytest.param(f"function Get-Process {{ terraform apply }}; {LIST}", id="function-that-applies"),
    pytest.param(f"function Get-Process {{ .\\deploy.ps1 }}; {LIST}", id="function-get-process"),
    pytest.param(f"filter Get-Process {{ .\\deploy.ps1 }}; {LIST}", id="filter-get-process"),
    pytest.param(f"function global:gps {{ .\\deploy.ps1 }}\n{NAMED}", id="function-gps-line-above"),
    pytest.param(f"${{function:Get-Process}} = {{ .\\deploy.ps1 }}; {LIST}", id="function-variable"),
    pytest.param(f"Set-Item function:Get-Process {{ .\\deploy.ps1 }}; {LIST}", id="set-item-function"),
    pytest.param(f"Set-Alias Get-Process .\\deploy.ps1; {LIST}", id="set-alias-get-process"),
    pytest.param(f"Set-Alias -Name gps -Value .\\deploy.ps1; {NAMED}", id="set-alias-gps"),
    pytest.param(f"New-Alias where .\\deploy.ps1 -Force; {NAMED}", id="new-alias-where"),
    pytest.param(f"sal select iex; {NAMED}", id="sal-select"),
    pytest.param(f"{LIST}; Set-Alias Get-Process .\\deploy.ps1", id="redefined-after"),
])
def test_a_redefinition_on_the_same_line_is_refused(tmp_path, command):
    assert decision(tmp_path, command) != "allow"


# The listing alone was refused before the allowance, so "as before" for a line with more on it is still a refusal.
@pytest.mark.parametrize("command", [
    pytest.param(f"{LIST} # a trailing comment", id="trailing-comment"),
])
def test_anything_beside_the_listing_is_judged_as_before(tmp_path, command):
    assert decision(tmp_path, command) != "allow"
