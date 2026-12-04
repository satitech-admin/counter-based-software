@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -c "import openpyxl, reportlab, defusedxml; from zoneinfo import ZoneInfo; ZoneInfo('Asia/Kolkata')" >nul 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
)
".venv\Scripts\python.exe" app.py local-start || goto failed
exit /b 0
:failed
echo.
echo Could not start Sai Mart. Install Python 3.11 or newer with the Windows py launcher, then retry.
echo First-time setup also needs an internet connection. Read any error printed above.
pause
exit /b 1
