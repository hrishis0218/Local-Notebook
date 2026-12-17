@echo off
rem Start Local Notebook (Windows). The first run sets everything up; after that it just starts.
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 goto nopython
python -c "import sys; sys.exit(sys.version_info < (3, 10))"
if errorlevel 1 goto nopython

if not exist ".venv\Scripts\activate.bat" (
  echo First run: creating a private Python environment...
  python -m venv .venv
  if errorlevel 1 goto failed
)
call ".venv\Scripts\activate.bat"

python -c "import sys; sys.exit(sys.version_info < (3, 10))"
if errorlevel 1 goto nopython
if exist ".venv\.installed" goto quickcheck
echo Installing dependencies - this takes a few minutes the first time...
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo ok> ".venv\.installed"
goto run

:quickcheck
rem picks up new dependencies after an update; harmless (and silent) if nothing changed or if you are offline
python -m pip install -q -r requirements.txt >nul 2>nul

:run
rem The browser opens by itself; choose your AI model and paste your API key there (gear icon).
python run.py
pause
exit /b 0

:nopython
echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then run this again.
pause
exit /b 1

:failed
echo Something went wrong during setup. Scroll up for the error message.
pause
exit /b 1
