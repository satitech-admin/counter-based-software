@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv\Scripts\python.exe"
if exist "Runtime\python.exe" set "PYTHON=Runtime\python.exe"
if not exist "%PYTHON%" (
  echo Extract the entire Sai Mart Windows ZIP first.
  pause
  exit /b 1
)
"%PYTHON%" -X utf8 app.py local-check
set "result=%ERRORLEVEL%"
pause
exit /b %result%
