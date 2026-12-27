#Requires -Version 5.1
<#
localgpu bootstrap (Windows side). Twin of bootstrap.sh - same six steps, same order,
same flag names and meanings. Idempotent: every step detects before it acts and reports
"already installed" rather than reinstalling.

What it stands up:
  * an Ollama server on http://127.0.0.1:11434
  * a Python venv at $LOCALGPU_HOME\venv with numpy (plus mcp\requirements.txt)
  * the embedding model nomic-embed-text and the chat model
    qwen2.5-coder:7b-instruct-q4_K_M
  * OLLAMA_MAX_LOADED_MODELS=1, persistently, so two models never share the VRAM

The six steps, in this order:
  1. NVIDIA driver present, and report the compute capability
  2. Ollama installed
  3. venv + numpy
  4. both models pulled
  5. VRAM discipline env var
  6. VERIFY - a real embed request, then 'ollama ps' proving GPU and not CPU offload

Step 6 is the point of the whole script. On a Blackwell card (sm_120: the RTX 50xx
series) an Ollama built against a CUDA runtime older than 12.8 has no kernel for the
architecture and silently runs the model on the CPU instead. Everything still "works" -
it is just an order of magnitude slower - so this script fails loudly on that rather
than printing a green tick.

Usage: .\bootstrap.ps1 [options]
    -Yes                  assume yes to every prompt (unattended)
    -DryRun               print what each step would do, change nothing
    -SkipModels           skip step 4 (and the chat-model half of step 6)
    -VerifyOnly           run steps 1 and 6 only - no installing, no writing
    -InstallRoot <dir>    override $LOCALGPU_HOME
    -Help                 print this usage and exit

Install root: $env:LOCALGPU_HOME, defaulting to %LOCALAPPDATA%\localgpu. Index artifacts
live under $LOCALGPU_HOME\index, the venv under $LOCALGPU_HOME\venv.

Elevation is not required. winget installs Ollama per-user, and the VRAM setting is
written to the User environment scope, not Machine.
#>

[CmdletBinding()]
param(
    [switch]$Yes,             # assume yes to every prompt (unattended)
    [switch]$DryRun,          # print what each step would do, change nothing
    [switch]$SkipModels,      # skip step 4, and the chat-model half of step 6
    [switch]$VerifyOnly,      # run steps 1 and 6 only
    # Named -InstallRoot rather than -Home because $HOME is read-only: it cannot be bound.
    [string]$InstallRoot,     # override $LOCALGPU_HOME
    [switch]$Help             # print the usage banner and exit
)

# The steps themselves are in bootstrap.py, beside this file, for both launchers. This finds
# that file and a python, and says so when either is missing.

# A throw, not an exit: piped into Invoke-Expression, an exit closes the caller's window.
# There is no file then, and a bootstrap.py in the current directory is somebody else's.
if (-not $PSCommandPath) {
    throw 'bootstrap.ps1 has to be run as a file, from an installed copy of the localgpu plugin.'
}

function Stop-Launch {
    param([string]$Message, [string[]]$Detail)
    $host.UI.WriteErrorLine('')
    $host.UI.WriteErrorLine("FAIL: $Message")
    foreach ($line in $Detail) { [Console]::Error.WriteLine("      $line") }
    $host.UI.WriteErrorLine('')
}

# A preference inherited from the caller must not turn a python's stderr into an error.
$ErrorActionPreference = 'Continue'

$bootstrap = Join-Path (Split-Path -Parent $PSCommandPath) 'bootstrap.py'
if (-not (Test-Path -LiteralPath $bootstrap -PathType Leaf)) {
    Stop-Launch "bootstrap.py is not beside this script (looked for '$bootstrap'), so nothing was done." @(
        'Reinstall the localgpu plugin.'
    )
    exit 1
}

# Started, not only found: 'python3' is often the App Execution Alias stub that opens the
# Store. -I on every run: without it python imports modules from the current directory.
# A relative PATH entry names that directory too, and Get-Command hides that it did, so
# those are left out.
$python = $null
$path = $env:PATH
$env:PATH = @($path -split [IO.Path]::PathSeparator -match '^"?([A-Za-z]:[\\/]|\\\\|/)') -join [IO.Path]::PathSeparator
foreach ($name in 'python3', 'python', 'py') {
    foreach ($found in @(Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $probe = $null
        try {
            $probe = & $found.Source -I -c 'import sys; print(sys.version_info >= (3, 6))' 2>$null
        } catch { continue }
        if ($LASTEXITCODE -eq 0 -and "$probe".Trim() -eq 'True') { $python = $found.Source; break }
    }
    if ($python) { break }
}
$env:PATH = $path
if (-not $python) {
    Stop-Launch 'No usable Python found: tried python3, then python, then py.' @(
        'Nothing was done. The steps are written in Python, and step 3 needs 3.9 or newer.'
        'If the only "python3" here is the Microsoft Store App Execution Alias, it answers'
        'no version query.'
        ''
        'Install Python 3.9+ from https://www.python.org/downloads/ (tick "Add python.exe'
        'to PATH") or "winget install --id Python.Python.3.13 -e", then re-run.'
    )
    exit 1
}

# The bootstrap.py this launcher was released with, by its sha256 (scripts/bootstrap-digests.py
# writes it), as in bootstrap.sh: nothing is run on the strength of its name and place. python
# runs the very bytes it checked, compared with LF line endings, whatever the checkout has.
$released = '47c6f7cb091873444328f4c9c509f410dedc8c62243e78892dcba5b8536dd9ec'
$run = "import hashlib, sys; path, want = sys.argv[1:3]; data = open(path, 'rb').read().replace(b'\r\n', b'\n'); hashlib.sha256(data).hexdigest() == want or (sys.stderr.write('\nFAIL: ' + ascii(path) + ' is not the bootstrap.py this launcher was released with, so it was not run.\n      Reinstall the localgpu plugin. After a change in a clone, run scripts/bootstrap-digests.py.\n\n'), sys.exit(1)); sys.argv[:3] = [path]; __file__ = path; exec(compile(data, path, 'exec'))"
$options = @('-I', '-c', $run, $bootstrap, $released, '--shell', 'powershell')
if (-not [Console]::IsInputRedirected) { $options += '--tty' }
$options += '--'
if ($Help)        { $options += '--help' }
if ($Yes)         { $options += '--yes' }
if ($DryRun)      { $options += '--dry-run' }
if ($SkipModels)  { $options += '--skip-models' }
if ($VerifyOnly)  { $options += '--verify-only' }
# A trailing backslash would escape the quote Windows PowerShell puts after a spaced path.
if ($InstallRoot) { $options += '--install-root', ($InstallRoot -replace '(?<=[^:\\/])[\\/]+$', '') }

& $python @options
exit $LASTEXITCODE
