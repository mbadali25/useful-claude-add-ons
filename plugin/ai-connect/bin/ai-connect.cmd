@echo off
rem ai-connect: the console entry point on Windows (cmd and PowerShell). See ai_connect_cli.py.
rem Put this directory on PATH to type `ai-connect` anywhere.
rem The Python: the per-user venv first (install.cmd makes it; a plugin update keeps it;
rem AI_CONNECT_VENV / AI_CONNECT_HOME move it, as for the installer), else
rem the plugin's own venv (where it used to be), else py -3, else python. When none works
rem this says so on stderr and exits 127.
rem The CLI runs outside any ( ) block: cmd expands %ERRORLEVEL% in a block when it
rem reads the block, before the CLI has run, so `exit /b %ERRORLEVEL%` there exits 0.
setlocal
set "PLUGIN=%~dp0.."
set "CLI=%PLUGIN%\ai_connect_cli.py"
set "CHECK=import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"

set "STALE=import hashlib,pathlib,sys; d=pathlib.Path(sys.argv[1])/'.ai-connect-requirements.sha256'; w=hashlib.sha256(pathlib.Path(sys.argv[2]).read_bytes().replace(bytes([13]),bytes())).hexdigest(); sys.exit(0 if d.is_file() and d.read_text().strip()==w else 1)"

set "STABLE_VENV="
if defined USERPROFILE set "STABLE_VENV=%USERPROFILE%\AppData\Local\ai-connect\venv"
if defined AI_CONNECT_HOME set "STABLE_VENV=%AI_CONNECT_HOME%\venv"
if defined AI_CONNECT_VENV set "STABLE_VENV=%AI_CONNECT_VENV%"
set "STABLE=%STABLE_VENV%\Scripts\python.exe"
if defined STABLE_VENV if exist "%STABLE%" (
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
rem No ( ) block here: a ")" in a path would end it. Warns only; pip is never run from here
if not exist "%STABLE_VENV%\.ai-connect-installer" goto run_stable_cli
"%STABLE%" -I -c "%STALE%" "%STABLE_VENV%" "%PLUGIN%\requirements.txt" >nul 2>&1 && goto run_stable_cli
echo ai-connect: the venv's dependencies are stale - re-run the installer: "%PLUGIN%\install.cmd" -Update 1>&2
:run_stable_cli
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
