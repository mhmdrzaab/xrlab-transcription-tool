@echo off
REM Start the app (offline). Works from any folder or PC: the Python environment is repaired first.
REM   start.bat                 the app, no console window
REM   start.bat --diagnostic    any arguments: runs in this window and waits, so you can read the output
setlocal
cd /d "%~dp0"
title XR+LAB Transcription Tool
if not exist ".venv\Scripts\python.exe" (
  echo .venv is missing - this folder is incomplete. Copy the whole folder again.
  pause
  exit /b 1
)
call "%~dp0tools\portable_python.bat" || (pause & exit /b 1)
set HF_HUB_OFFLINE=1
set TRANSFORMERS_OFFLINE=1
set HF_DATASETS_OFFLINE=1
set HF_HUB_DISABLE_TELEMETRY=1
if "%~1"=="" (
  start "" ".venv\Scripts\pythonw.exe" app.py
  exit /b 0
)
".venv\Scripts\python.exe" app.py %*
pause
exit /b %ERRORLEVEL%
