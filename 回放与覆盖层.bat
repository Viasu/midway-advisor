@echo off
setlocal
cd /d "%~dp0"
if not defined MIDWAY_RECIPE_PROFILE set "MIDWAY_RECIPE_PROFILE=%~dp0midway\engine\profiles\7.42a.json"
if not exist ".\.venv\Scripts\python.exe" (
  echo Please install desktop dependencies as described in README.md.
  pause
  exit /b 1
)
".\.venv\Scripts\python.exe" -B desktop.py
if errorlevel 1 pause
