@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
if not "%~1"=="" goto cli
"%PY%" -X utf8 toolkit.py --sample-joint
set "rc=%errorlevel%"
pause
exit /b %rc%
:cli
"%PY%" -X utf8 toolkit.py %*
exit /b %errorlevel%
