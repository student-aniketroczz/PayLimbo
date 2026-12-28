@echo off
rem Double-click this file on Windows to install and open PayLimbo.
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)
if not exist .venv\Scripts\python.exe (
  echo Setting up PayLimbo. This happens only once.
  %PY% -m venv .venv
  if errorlevel 1 goto nopython
)
.venv\Scripts\python.exe -m pip install -q -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m paylimbo
pause
exit /b
:nopython
echo Python was not found. Install Python 3.10 or newer from python.org and tick "Add Python to PATH".
pause
exit /b 1
:failed
echo The setup could not download the libraries. Check your internet connection and try again.
pause
