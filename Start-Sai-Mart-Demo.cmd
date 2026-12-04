@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv\Scripts\python.exe"
if exist "Runtime\python.exe" set "PYTHON=Runtime\python.exe"
if not exist "%PYTHON%" (
  echo Extract the whole Windows package or set up the Python environment first.
  pause
  exit /b 1
)
"%PYTHON%" -X utf8 demo_start.py
if errorlevel 1 (
  echo The demo could not start. Check the error above.
  pause
  exit /b 1
)
