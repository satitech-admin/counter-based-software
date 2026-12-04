@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv\Scripts\python.exe"
if exist "Runtime\python.exe" set "PYTHON=Runtime\python.exe"
if not exist "%PYTHON%" (
  echo Run Start-Sai-Mart.cmd once before taking a backup.
  pause
  exit /b 1
)
"%PYTHON%" -X utf8 app.py local-backup
set "result=%ERRORLEVEL%"
echo.
if "%result%"=="0" echo Copy the backup to a restricted, encrypted location on a separate drive.
pause
exit /b %result%
