@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Create .venv and install the desktop,raw extras as described in README.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m photorecipelab.desktop
