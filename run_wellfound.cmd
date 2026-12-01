@echo off
rem Manual launcher for the Wellfound agent. Not a scheduled task.
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if "%~1"=="" (
  python run_wellfound.py status
  echo.
  echo Usage: run_wellfound.cmd [dry-run^|run^|login^|status^|clear-history^|selftest]
  exit /b 0
)
python run_wellfound.py %*
