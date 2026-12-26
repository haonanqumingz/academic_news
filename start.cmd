@echo off
setlocal
cd /d "%~dp0"
set "LAB_MODE=demo"
set "LAB_JOBS=0"
if /i "%~1"=="daily" set "LAB_JOBS=1"
set "LAB_SEND=0"
set "LAB_BOT=0"
set "LAB_MODEL="
set "LAB_HOME=%~dp0runtime"
set "LAB_HTTPS=0"
if not exist .venv\Scripts\python.exe (
  echo Please install requirements first. See README.md.
  pause
  exit /b 1
)
echo Lab Brief   http://127.0.0.1:18763/
.venv\Scripts\python.exe manage.py serve
if errorlevel 1 pause

