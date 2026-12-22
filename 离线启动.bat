@echo off
setlocal
cd /d "%~dp0"
if not defined MIDWAY_RECIPE_PROFILE set "MIDWAY_RECIPE_PROFILE=%~dp0midway\engine\profiles\7.42a.json"
if exist ".\.venv\Scripts\python.exe" (
  ".\.venv\Scripts\python.exe" -B app.py --offline %*
  if errorlevel 1 pause
  exit /b
)
for %%P in (python3.11 python3.12 python3.13 python3.14 py python) do (
  where %%P >nul 2>nul && (
    %%P -c "import sys;sys.exit(sys.version_info[:2] < (3,11))" >nul 2>nul && (
      %%P -B app.py --offline %*
      if errorlevel 1 pause
      exit /b
    )
  )
)
echo Python 3.11+ required.
pause
