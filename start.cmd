@echo off
cd /d "%~dp0"
set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -X utf8 toolkit.py --sample-joint %*
if errorlevel 1 echo Check Python 3.11+ and the README.
pause
