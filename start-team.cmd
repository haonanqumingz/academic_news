@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Please install requirements-bot.txt first. See README.md.
  pause
  exit /b 1
)
.venv\Scripts\python.exe team.py --include-group
if errorlevel 1 pause
