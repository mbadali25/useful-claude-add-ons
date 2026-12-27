# bootstrap.ps1 - install Nuclei plus the eight other gizmoduck scanners on
# Windows.
#
# Each tool installs independently: a failure in one does not stop the rest
# (ACME multi-scanner routine work, 2026-09-10 plan Task 20). The ONE
# exception is the Nuclei template download, which still aborts the script -
# see update_nuclei_templates in bootstrap.py for why.
#
# Run in PowerShell from the plugin folder:
#   powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1
#
# The steps are in bootstrap.py, beside this file; this finds it and a Python and starts it.

# A throw, not an exit: piped into Invoke-Expression, an exit closes the caller's window.
# There is no file then, and a bootstrap.py in the current directory is somebody else's.
if (-not $PSCommandPath) {
  throw 'bootstrap.ps1 has to be run as a file, from an installed copy of the gizmoduck plugin.'
}

# A preference inherited from the caller must not turn a python's stderr into an error.
$ErrorActionPreference = 'Continue'

$bootstrap = Join-Path (Split-Path -Parent $PSCommandPath) 'bootstrap.py'
if (-not (Test-Path -LiteralPath $bootstrap -PathType Leaf)) {
  [Console]::Error.WriteLine("!! bootstrap.py is not beside this script (looked for '$bootstrap'), so nothing was installed.")
  [Console]::Error.WriteLine('!! Reinstall the gizmoduck plugin.')
  exit 1
}

# Started, not only found: 'python3' is often the alias stub that opens the Store. -I on
# every run: without it python imports modules from the current directory. A relative PATH
# entry names that directory too, and Get-Command hides that it did, so those are left out.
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
  [Console]::Error.WriteLine('!! no working Python 3.6 or later found (tried python3, python, py), so no tool was installed.')
  [Console]::Error.WriteLine('!! Install it (winget install Python.Python.3.12), open a new terminal and re-run.')
  exit 1
}

# The PowerShell this is running in, for the Defender preview. By name in its own folder: the
# running process can be an editor's host.
$shell = $null
foreach ($name in 'pwsh.exe', 'powershell.exe', 'pwsh') {
  $candidate = Join-Path $PSHOME $name
  if (Test-Path -LiteralPath $candidate -PathType Leaf) { $shell = $candidate; break }
}
# The bootstrap.py this launcher was released with, by its sha256 (scripts/bootstrap-digests.py
# writes it), as in bootstrap.sh: nothing is run on the strength of its name and place. python
# runs the very bytes it checked, compared with LF line endings, whatever the checkout has.
$released = '7368de90e3acb1ef761bd03d0089244f4f69c51f53e47267349a229a905575e3'
$run = "import hashlib, sys; path, want = sys.argv[1:3]; data = open(path, 'rb').read().replace(b'\r\n', b'\n'); hashlib.sha256(data).hexdigest() == want or (sys.stderr.write('!! ' + ascii(path) + ' is not the bootstrap.py this launcher was released with, so it was not run.\n!! Reinstall the gizmoduck plugin. After a change in a clone, run scripts/bootstrap-digests.py.\n'), sys.exit(1)); sys.argv[:3] = [path]; __file__ = path; exec(compile(data, path, 'exec'))"
$options = @('-I', '-c', $run, $bootstrap, $released, '--shell', 'powershell')
if ($shell) { $options += '--host', $shell }

& $python @options --
exit $LASTEXITCODE
