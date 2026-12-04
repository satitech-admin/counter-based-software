@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run Start-Sai-Mart.cmd once before taking a backup.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" app.py local-backup
set "result=%ERRORLEVEL%"
echo.
if "%result%"=="0" echo Copy the backup to a restricted, encrypted location on a separate drive.
pause
exit /b %result%
