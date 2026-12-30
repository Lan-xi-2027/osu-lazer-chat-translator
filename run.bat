@echo off
setlocal
cd /d "%~dp0"

where pyw >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 lazer_translator.py
    exit /b 0
)

where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw lazer_translator.py
    exit /b 0
)

where python >nul 2>nul
if not errorlevel 1 (
    start "" python lazer_translator.py
    exit /b 0
)

echo Python 3 not found. Install it from https://www.python.org/downloads/ and enable "Add python.exe to PATH".
pause
exit /b 1
