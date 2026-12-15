@echo off
REM Setup on a PC.
REM  - Copied folder (packages + models already inside): connects it to this PC's Python 3.11 and puts a
REM    shortcut with the app icon on the Desktop. No download.
REM  - Empty checkout: ONLINE setup - venv, dependencies, models (into .\models), font.
REM After this, the app runs fully offline (start.bat or the Desktop shortcut).
setlocal
cd /d "%~dp0"
title XR+LAB Transcription Tool - setup

if exist ".venv\Lib\site-packages\PySide6" if exist "models\manifest.json" goto :copied

set "PY="
where py >nul 2>nul && (py -3.11 --version >nul 2>nul && set "PY=py -3.11")
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not defined PY (
  echo [setup] Python 3.11 not found. Install it once:  winget install -e --id Python.Python.3.11 --scope user
  goto :fail
)

if not exist ".venv\Scripts\python.exe" (
  echo [setup] creating .venv with %PY%
  "%PY%" -m venv .venv 2>nul || %PY% -m venv .venv || goto :fail
)
set "VPY=.venv\Scripts\python.exe"

echo [setup] installing dependencies
"%VPY%" -m pip install --upgrade pip || goto :fail
"%VPY%" -m pip install -r requirements.txt -r requirements-convert.txt || goto :fail
"%VPY%" -m pip freeze > requirements.lock.txt

echo [setup] generating synthetic smoke-test audio (offline SAPI voices)
powershell -NoProfile -ExecutionPolicy Bypass -File tools\make_smoke_audio.ps1 || echo [setup] WARNING: smoke audio not generated

echo [setup] downloading and converting models into .\models
"%VPY%" -m tools.setup_models || goto :fail
goto :check

:copied
echo [setup] complete copy found (packages and models are inside) - connecting it to this PC's Python
call "%~dp0tools\portable_python.bat" || goto :fail
echo [setup] creating the Desktop shortcut
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=(Get-Location).Path; $s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\XR+LAB Transcription Tool.lnk'); $s.TargetPath=$d+'\.venv\Scripts\pythonw.exe'; $s.Arguments='app.py'; $s.WorkingDirectory=$d; $s.IconLocation=$d+'\assets\icon\app.ico,0'; $s.Description='XR+LAB Transcription Tool'; $s.Save()" ^
  || echo [setup] WARNING: shortcut not created - use start.bat

:check
echo [setup] running diagnostic (offline, network guarded)
".venv\Scripts\python.exe" app.py --diagnostic
echo.
echo [setup] done. Start the app with the Desktop shortcut or start.bat.
pause
exit /b 0

:fail
echo [setup] FAILED (see messages above)
pause
exit /b 1
