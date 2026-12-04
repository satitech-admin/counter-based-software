@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv\Scripts\python.exe"
if exist "Runtime\python.exe" set "PYTHON=Runtime\python.exe"
if not exist "%PYTHON%" (
  echo Extract the full Windows package or set up the Python environment first.
  pause
  exit /b 1
)
if "%~1"=="" (
  "%PYTHON%" -X utf8 recovery_start.py
) else (
  "%PYTHON%" -X utf8 recovery_start.py "%~1"
)
set "result=%ERRORLEVEL%"
pause
exit /b %result%
