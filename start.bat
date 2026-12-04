@echo off
REM Spotvervanger starten.
REM In de zip onder Releases staat het programma met Python in app\<versie>; app\current.txt zegt welke.
REM Bijwerken vanuit de app zet current.txt om en stopt met code 75: dan start hier de nieuwe versie.
REM Zonder map app (broncode van GitHub) maakt hij de eerste keer een eigen omgeving (.venv).
setlocal
cd /d "%~dp0"
:opnieuw
if not exist app\current.txt goto zonder_app
set "SPOTAPP_V="
set /p SPOTAPP_V=<app\current.txt
if not exist "app\%SPOTAPP_V%\python\python.exe" goto kwijt
"app\%SPOTAPP_V%\python\python.exe" -m spotapp %*
if errorlevel 75 if not errorlevel 76 goto opnieuw
goto einde

:kwijt
echo De map app\%SPOTAPP_V% ontbreekt (zie app\current.txt). / Folder app\%SPOTAPP_V% is missing (see app\current.txt).
goto einde

:zonder_app
if exist python\python.exe (
    python\python.exe -m spotapp %*
    goto einde
)
if not exist .venv (
    echo Eerste keer: virtuele omgeving aanmaken... / First run: creating a virtual environment...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip >nul
    .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python -m spotapp %*
:einde
pause
