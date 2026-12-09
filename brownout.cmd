@echo off
rem Brownout terminal: .\brownout  (or add this folder to PATH and type: brownout)
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=py"
"%PY%" "%~dp0tools\cli.py" %*
