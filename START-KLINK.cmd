@echo off
setlocal
set "PYTHONUTF8=1"
py -3.11 "%~dp0apps\hr-assistant\scripts\setup_team_windows.py" %*
set "result=%errorlevel%"
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
