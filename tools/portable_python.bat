@echo off
REM Make the bundled .venv work on THIS PC: point it at a local Python 3.11.
REM A .venv remembers the Python it was made with ("home" in .venv\pyvenv.cfg). After copying the folder to
REM another PC that path does not exist and Python silently fails to start. Every package and model is
REM inside this folder, so all that is needed is ANY Python 3.11 (64-bit) on the PC.
REM Order: a bundled .\runtime folder, the per-user install, the all-users install, the py launcher.
setlocal
cd /d "%~dp0.."
set "HOMEPY="
if exist "%CD%\runtime\python.exe" set "HOMEPY=%CD%\runtime"
if not defined HOMEPY if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "HOMEPY=%LOCALAPPDATA%\Programs\Python\Python311"
if not defined HOMEPY if exist "%ProgramFiles%\Python311\python.exe" set "HOMEPY=%ProgramFiles%\Python311"
if not defined HOMEPY for /f "delims=" %%P in ('py -3.11 -c "import sys,os;print(os.path.dirname(sys.executable))" 2^>nul') do set "HOMEPY=%%P"
if not defined HOMEPY (
  echo.
  echo  Python 3.11 is not installed on this PC.
  echo  Install it once - in PowerShell or cmd:
  echo      winget install -e --id Python.Python.3.11 --scope user
  echo  or download "Windows installer (64-bit)" from https://www.python.org/downloads/release/python-3119/
  echo  Then start this again. Nothing else needs to be downloaded.
  echo.
  exit /b 1
)
>  ".venv\pyvenv.cfg" echo home = %HOMEPY%
>> ".venv\pyvenv.cfg" echo include-system-site-packages = false
>> ".venv\pyvenv.cfg" echo version = 3.11
".venv\Scripts\python.exe" -c "import PySide6, ctranslate2, faster_whisper" 2>nul
if errorlevel 1 (
  echo.
  echo  Python found at %HOMEPY%, but the app's packages do not load with it.
  echo  It must be Python 3.11, 64-bit. Run:  .venv\Scripts\python.exe app.py --diagnostic
  echo.
  exit /b 1
)
exit /b 0
