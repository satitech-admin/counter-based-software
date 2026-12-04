@echo off
setlocal
cd /d "%~dp0"
if exist "Runtime\python.exe" (
  "Runtime\python.exe" -X utf8 app.py local-start || goto failed
  exit /b 0
)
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
echo Could not start Sai Mart. Extract the full ZIP to a writable folder and review the error above.
echo The bundled runtime requires Windows x64. The source-only package needs Python 3.11 or newer.
pause
exit /b 1
