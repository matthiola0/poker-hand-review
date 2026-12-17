@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
if not exist ".venv\Scripts\poker-hand-review.exe" (
  ".venv\Scripts\python.exe" -m pip install -e .
  if errorlevel 1 goto failed
)
".venv\Scripts\poker-hand-review.exe" web --host 127.0.0.1 --port 8775
if not errorlevel 1 exit /b 0
:failed
echo Check Python 3.11+, network access for first install and port 8775.
pause
exit /b 1
