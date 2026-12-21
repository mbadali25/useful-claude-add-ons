@echo off
rem ai-connect: the console entry point on Windows (cmd and PowerShell). See ai_connect_cli.py.
rem Put this directory on PATH to type `ai-connect` anywhere.
rem The Python: the per-user venv first (install.cmd makes it; a plugin update keeps it), else
rem the plugin's own venv (where it used to be), else py -3, else python. When none works
rem this says so on stderr and exits 127.
rem The CLI runs outside any ( ) block: cmd expands %ERRORLEVEL% in a block when it
rem reads the block, before the CLI has run, so `exit /b %ERRORLEVEL%` there exits 0.
setlocal
set "PLUGIN=%~dp0.."
set "CLI=%PLUGIN%\ai_connect_cli.py"
set "CHECK=import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"

set "STABLE=%USERPROFILE%\AppData\Local\ai-connect\venv\Scripts\python.exe"
if defined USERPROFILE if exist "%STABLE%" (
    "%STABLE%" -c "%CHECK%" >nul 2>&1 && goto run_stable
)
if exist "%PLUGIN%\venv\Scripts\python.exe" (
    "%PLUGIN%\venv\Scripts\python.exe" -c "%CHECK%" >nul 2>&1 && goto run_venv
)
where py >nul 2>&1 && (
    py -3 -c "%CHECK%" >nul 2>&1 && goto run_py
)
where python >nul 2>&1 && (
    python -c "%CHECK%" >nul 2>&1 && goto run_python
)
echo ai-connect: no Python 3.10 or newer found (tried the per-user venv, %PLUGIN%\venv, py -3, python). 1>&2
echo ai-connect: install Python 3.10+, or run the plugin's install.cmd to make its venv. 1>&2
exit /b 127

:run_stable
"%STABLE%" "%CLI%" %*
exit /b %ERRORLEVEL%

:run_venv
"%PLUGIN%\venv\Scripts\python.exe" "%CLI%" %*
exit /b %ERRORLEVEL%

:run_py
py -3 "%CLI%" %*
exit /b %ERRORLEVEL%

:run_python
python "%CLI%" %*
exit /b %ERRORLEVEL%
