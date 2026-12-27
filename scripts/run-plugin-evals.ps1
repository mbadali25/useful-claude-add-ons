# Runs the crew plugin's `claude plugin eval` suite under plugin/crew/evals/.
# Matched pair of scripts/run-plugin-evals.sh. The runner itself, and what it
# promises, is run_plugin_evals.py beside this file. This finds that file and a
# python, says so when either is missing, and answers what only PowerShell can:
# which `claude` it would run.

$ErrorActionPreference = "Continue"

$Runner = Join-Path $PSScriptRoot "run_plugin_evals.py"
if (-not (Test-Path -LiteralPath $Runner -PathType Leaf)) {
    Write-Error "run-plugin-evals: $Runner is missing - no case was run"
    exit 1
}

# Asked a question, not only found: `python3` can be a stub that offers the
# Store, and it can sit in front of a python that works.
$Python = $null
foreach ($Candidate in @(Get-Command python3, python, py -CommandType Application -All -ErrorAction SilentlyContinue)) {
    try {
        $Answer = & $Candidate.Source -I -c "import sys; print('works' if sys.version_info >= (3, 6) else 'old')" 2>$null
    } catch {
        $Answer = $null
    }
    if ("$Answer" -eq "works") { $Python = $Candidate.Source; break }
}
if (-not $Python) {
    Write-Error "run-plugin-evals: no working python 3.6 or later found (tried python3, python, py) - no case was run"
    exit 1
}

$Claude = Get-Command claude -CommandType Application, ExternalScript -ErrorAction SilentlyContinue |
    Select-Object -First 1
$PowerShellExe = (Get-Process -Id $PID).Path
# "=value", or empty when unset: python may change its own.
$LcCtype = if ($null -ne $env:LC_CTYPE) { "=$env:LC_CTYPE" } else { "" }

& $Python -I $Runner powershell "--parent=$PID" "--lc-ctype=$LcCtype" "--claude=$($Claude.Source)" "--powershell=$PowerShellExe"
exit $LASTEXITCODE
