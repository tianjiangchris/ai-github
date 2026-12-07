@echo off
setlocal
set "HERE=%~dp0"
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -I -B -X utf8 "%HERE%install_all.py" --check
if errorlevel 1 pause